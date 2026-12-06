"""Run with:  python3 -m unittest"""

import collections
import fractions
import html.parser
import io
import os
import random
import subprocess
import sys
import tempfile
import unittest
from datetime import date

import rota

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, "test_example.txt")  # a made-up cafe; cafe.txt is the real one
WEEK = rota.week_containing(date(2026, 12, 7))
MON, TUE, WED, THU, FRI, SAT, SUN = WEEK


def read_all(text, week=WEEK):
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as file:
        file.write(text)
    try:
        return rota.read_cafe_file(file.name, week)
    finally:
        os.unlink(file.name)


def read(text, week=WEEK):
    """Just the shifts, needs and staff."""
    return read_all(text, week)[:3]


def check_rules(test, needs, staff, gaps):
    """Every rule the rota promises, checked from scratch."""
    filled = {}
    for person in staff.values():
        test.assertLessEqual(len(person.slots), person.max_shifts, person.name)
        days = [slot.day for slot in person.slots]
        test.assertEqual(len(days), len(set(days)), f"{person.name} works twice in a day")
        for slot in person.slots:
            test.assertNotIn((slot.day, slot.shift), person.off, person.name)
            if slot.role:
                test.assertIn(slot.role, person.roles, person.name)
            test.assertNotIn(slot, filled, "slot given to two people")
            filled[slot] = person
    wanted = sum(count for need in needs.values() for count in need.values())
    test.assertEqual(len(filled) + len(gaps), wanted)
    test.assertFalse(set(filled) & set(gaps))


def most_coverable(needs, staff):
    """The most slots any rota could fill, worked out a different way (max flow)."""
    capacity = {}

    def edge(a, b, amount):
        capacity.setdefault(a, {})[b] = amount
        capacity.setdefault(b, {}).setdefault(a, 0)

    for (day, shift), need in needs.items():
        for role, count in need.items():
            slot = ("slot", day, shift, role)
            edge(slot, "end", count)
            for person in staff.values():
                if (role is None or role in person.roles) and (day, shift) not in person.off:
                    edge("start", person.name, person.max_shifts)
                    edge(person.name, (person.name, day), 1)
                    edge((person.name, day), slot, 1)

    def push(node, seen):
        if node == "end":
            return True
        seen.add(node)
        for other, amount in capacity.get(node, {}).items():
            if amount > 0 and other not in seen and push(other, seen):
                capacity[node][other] -= 1
                capacity[other][node] += 1
                return True
        return False

    total = 0
    while push("start", set()):
        total += 1
    return total


class Dates(unittest.TestCase):
    def test_next_week_starts_on_the_coming_monday(self):
        self.assertEqual(rota.next_monday(date(2026, 12, 6)), date(2026, 12, 7))  # Sunday
        self.assertEqual(rota.next_monday(date(2026, 12, 7)), date(2026, 12, 14))  # Monday
        self.assertEqual(rota.next_monday(date(2026, 12, 10)), date(2026, 12, 14))  # Thursday
        self.assertEqual(rota.next_monday(date(2026, 12, 29)), date(2027, 1, 4))

    def test_week_runs_monday_to_sunday(self):
        week = rota.week_containing(date(2026, 12, 10))
        self.assertEqual((week[0], week[-1], len(week)), (date(2026, 12, 7), date(2026, 12, 13), 7))

    def test_days_meant(self):
        self.assertEqual(rota.days_meant("tue", WEEK), [TUE])
        self.assertEqual(rota.days_meant("thursday", WEEK), [THU])
        self.assertEqual(rota.days_meant("sat-sun", WEEK), [SAT, SUN])
        self.assertEqual(rota.days_meant("sun-tue", WEEK), [SUN, MON, TUE])
        self.assertEqual(rota.days_meant("mon-sun", WEEK), WEEK)
        self.assertEqual(rota.days_meant("2026-12-09", WEEK), [WED])
        self.assertEqual(rota.days_meant("2026-12-01", WEEK), [])
        self.assertEqual(rota.days_meant("2026-12-12..2026-12-20", WEEK), [SAT, SUN])
        for wrong in ("mo", "sunny", "2026-13-01", "mon-xyz"):
            with self.assertRaises(rota.Problem):
                rota.days_meant(wrong, WEEK)


class ReadingTheFile(unittest.TestCase):
    def test_needs_staff_and_time_off(self):
        shifts, needs, staff = read("""
            [shifts]
            early: 07:00-12:30   # with a comment
            late: 12:00-17:30
            [needs]
            mon-sun early: 1 barista, 2 floor
            sat-sun early: 3
            2026-12-08 early: 0
            wed late: 1 Barista
            [staff]
            Ann: barista floor
            Bob Smith: floor, max 2, off mon thu, off sat-sun late
            Cy: Floor, off early
            [time off]
            Ann: 2026-12-09 to 2026-12-10, 2026-12-13 late
            Cy: 2026-11-01 to 2026-11-30
        """)
        self.assertEqual(shifts, {"early": "07:00-12:30", "late": "12:00-17:30"})
        self.assertEqual(needs[MON, "early"], {"barista": 1, "floor": 2})
        self.assertEqual(needs[TUE, "early"], {None: 0})
        self.assertEqual(needs[SAT, "early"], {None: 3})
        self.assertEqual(needs[WED, "late"], {"barista": 1})
        self.assertNotIn((MON, "late"), needs)

        ann, bob, cy = staff["Ann"], staff["Bob Smith"], staff["Cy"]
        self.assertEqual((ann.roles, ann.max_shifts), (["barista", "floor"], rota.DEFAULT_MAX_SHIFTS))
        self.assertEqual(ann.off, {(WED, "early"), (WED, "late"), (THU, "early"), (THU, "late"),
                                   (SUN, "late")})
        self.assertEqual(bob.max_shifts, 2)
        self.assertEqual(bob.off, {(MON, "early"), (MON, "late"), (THU, "early"), (THU, "late"),
                                   (SAT, "late"), (SUN, "late")})
        self.assertEqual(cy.roles, ["floor"])
        self.assertEqual(cy.off, {(day, "early") for day in WEEK})

    def test_sections_can_come_in_any_order(self):
        _, needs, staff = read("[staff]\nAnn: floor\n[needs]\nmon open: 1 floor\n[shifts]\nopen: 9-5\n")
        self.assertEqual((needs, list(staff)), ({(MON, "open"): {"floor": 1}}, ["Ann"]))

    def test_mistakes_are_reported_with_the_line_number(self):
        good = "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 floor\n[staff]\nAnn: floor\n"
        read(good)
        mistakes = {
            "[shifts]\nopen: 9-5\n[needs]\nmon close: 1 floor\n[staff]\nAnn: floor\n": "line 4: 'close'",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 floor, 1 chef\n[staff]\nAnn: floor\n":
                "line 4: nobody in [staff] can do 'chef'",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 floor\ntue open: 1 flor\n[staff]\nAnn: floor\n":
                "line 5: nobody in [staff] can do 'flor'. Did you mean 'floor'?",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 flor\n[staff]\nAnn: floor\n":
                "line 6: Ann does 'floor', but line 4 asks for 'flor', which nobody does. "
                "One of them is misspelt.",
            "[shifts]\nopen: 9-5\n[needs]\nmno open: 1 floor\n[staff]\nAnn: floor\n": "line 4: 'mno'",
            "[shifts]\nopen: 9-5\n[needs]\nopen: 1 floor\n[staff]\nAnn: floor\n": "line 4: say which days",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: two floor\n[staff]\nAnn: floor\n": "line 4: expected a number",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 front of house\n[staff]\nAnn: floor\n": "line 4: expected a number and one job",
            "[shifts]\nopen: 9-5\n[needs]\nmon open: 1 floor,\n[staff]\nAnn: floor\n": "line 4: expected a number",
            good + "Ann: floor\n": "line 7: Ann is listed twice",
            good + "Bo: Flor, max 2\n":
                "line 7: Bo does 'flor', but nothing in [needs] asks for that. Did you mean 'floor'?",
            good + "Bo: floor keyholder\n":
                "line 7: Bo does 'keyholder', but nothing in [needs] asks for that. "
                "The jobs there are: floor.",
            good + "Bo: floor, 4\n": "line 7: expected 'max 4'",
            good + "Bo: floor, max lots\n": "line 7: expected a number",
            good + "Bo: floor, off\n": "line 7: say which days",
            good + "[if short]\nmno open\n": "line 8: 'mno' is not a day",
            good + "[if short]\nmon open: 1 floor\n":
                "line 8: no colon here, just days, a shift and a job, like 'mon-fri open floor'",
            good + "[if short]\nmon open flor\n":
                "line 8: 'flor' is not one of the jobs in [needs]. A line here is days, then a "
                "shift, then a job, like 'mon-fri open floor'; any of the three can be left out",
            good + "[if short]\nmon flor\n": "line 8: 'flor' is not a day",
            good + "[if short]\nfloor mon\n": "line 8: 'floor' is not a day",
            good + "Bo: floor, off mon, tue\n": "line 7: expected 'max 4'",
            good + "[time off]\nann: 2026-12-09\n": "line 8: nobody called 'ann'",
            good + "[time off]\nAnn: 9/12\n": "line 8: '9/12' is not a day",
            good + "[holidays]\n": "line 7: [holidays] should be one of",
            good + "Bo floor\n": "line 7: expected 'something: something'",
            "Ann: floor\n" + good: "line 1: this comes before",
            "[shifts]\nopen: 9-5\n[staff]\nAnn: floor\n": "nothing under [needs]",
        }
        for text, expected in mistakes.items():
            with self.subTest(expected):
                with self.assertRaises(rota.Problem) as caught:
                    read(text)
                self.assertIn(expected, str(caught.exception))

    def test_a_job_counts_as_asked_for_whichever_week_or_number_asks_for_it(self):
        _, _, staff = read("""
            [shifts]
            open: 9-5
            [needs]
            mon open: 1 floor, 0 kitchen
            2027-01-01 open: 1 santa
            [staff]
            Ann: floor kitchen santa
        """)
        self.assertEqual(staff["Ann"].roles, ["floor", "kitchen", "santa"])

    def test_staff_jobs_are_not_checked_when_needs_are_only_head_counts(self):
        _, _, staff = read("[shifts]\nopen: 9-5\n[needs]\nmon open: 2\n[staff]\nAnn: floor\n")
        self.assertEqual(staff["Ann"].roles, ["floor"])

    def test_missing_file(self):
        with self.assertRaises(rota.Problem) as caught:
            rota.read_cafe_file(os.path.join(HERE, "no-such-file.txt"), WEEK)
        self.assertIn("can't read", str(caught.exception))


class WorkingOutTheRota(unittest.TestCase):
    def test_example_file_is_fully_covered_every_week(self):
        for monday in (date(2026, 12, 7), date(2026, 12, 14), date(2026, 12, 21), date(2026, 12, 28)):
            for variant in range(1, 6):
                week = rota.week_containing(monday)
                _, needs, staff, _ = rota.read_cafe_file(EXAMPLE, week)
                gaps = rota.make_rota(needs, staff, random.Random(f"{monday} {variant}"))
                check_rules(self, needs, staff, gaps)
                self.assertEqual(gaps, {}, f"{monday} variant {variant}")

    def test_reshuffles_to_fill_a_slot(self):
        # Three days, three people who can each do one shift on two of them.
        # Giving the first two days to the wrong pair leaves the third day
        # with nobody unless someone is moved.
        for seed in range(30):
            _, needs, staff = read("""
                [shifts]
                open: 9-5
                [needs]
                mon-wed open: 1
                [staff]
                Ann: , max 1, off wed
                Bo: , max 1, off tue
                Cy: , max 1, off mon
            """)
            gaps = rota.make_rota(needs, staff, random.Random(seed))
            check_rules(self, needs, staff, gaps)
            self.assertEqual(gaps, {}, f"seed {seed}")

    def test_gaps_are_reported_and_printed(self):
        shifts, needs, staff = read("""
            [shifts]
            early: 7-12
            late: 12-5
            [needs]
            mon-wed early: 1 barista
            mon late: 2 floor
            [staff]
            Ann: barista floor, max 2
        """)
        gaps = rota.make_rota(needs, staff, random.Random(1))
        check_rules(self, needs, staff, gaps)
        self.assertEqual(len(staff["Ann"].slots), 2)
        self.assertEqual(len(gaps), 3)
        out = io.StringIO()
        rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
        self.assertIn("NOT COVERED", out.getvalue())

    def test_never_leaves_a_gap_that_could_have_been_filled(self):
        roles = ["barista", "kitchen", "floor"]
        dice = random.Random(2026)
        for attempt in range(400):
            shifts = ["early", "late"][: dice.randint(1, 2)]
            needs = {}
            for day in WEEK:
                for shift in shifts:
                    need = {role: dice.randint(0, 2) for role in dice.sample(roles, dice.randint(1, 3))}
                    if dice.random() < 0.2:
                        need[None] = dice.randint(0, 2)
                    needs[day, shift] = need
            staff = {}
            for n in range(dice.randint(2, 12)):
                off = {(day, shift) for day in WEEK for shift in shifts if dice.random() < 0.25}
                staff[f"P{n}"] = rota.Person(
                    f"P{n}", dice.sample(roles, dice.randint(0, 3)), dice.randint(0, 6), off)
            wanted = sum(count for need in needs.values() for count in need.values())
            best = most_coverable(needs, staff)
            gaps = rota.make_rota(needs, staff, random.Random(attempt))
            check_rules(self, needs, staff, gaps)
            self.assertEqual(wanted - len(gaps), best, f"attempt {attempt}")

    def test_says_why_a_gap_is_a_gap_and_who_to_ask(self):
        # Saturday open is the one that can't be covered. Bo and Di are free
        # then but each already has their one shift, Ann is on the close, and
        # Cy is off - but Cy could take Monday from Bo, freeing Bo for Saturday.
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon-tue open: 1 floor
            wed open: 1 kitchen
            sat open: 1 floor
            sat close: 1 floor
            [staff]
            Ann: floor, max 1, off mon-fri
            Bo: floor, max 1, off tue, off sat close
            Cy: floor, max 1, off sat
            Di: floor kitchen, max 1, off mon-tue, off sat close
            Ed: kitchen, max 0
            [if short]
            sat open
        """
        for seed in range(10):
            shifts, needs, staff, short_first = read_all(text)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
            check_rules(self, needs, staff, gaps)
            self.assertEqual([(gap.day, gap.shift, gap.role) for gap in gaps], [(SAT, "open", "floor")])
            (helpers,) = gaps.values()
            self.assertEqual(sorted(person.name for person in helpers), ["Bo", "Cy", "Di"])

            out = io.StringIO()
            rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
            printed = " ".join(out.getvalue().split())
            self.assertIn("NOT COVERED Sat 12 open: 1 floor", printed)
            self.assertIn("Why: Bo and Di are free that day but at their max. Ann is already "
                          "working that day. Cy is off. Ask:", printed)
            self.assertIn("Ask: Bo or Di to do it as an extra shift. Or Cy to do an extra shift "
                          "elsewhere", printed)
            self.assertIn("add 1 to that person's max", printed)

    def test_says_so_when_no_extra_shift_would_help(self):
        shifts, needs, staff = read("""
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            sat open: 2 floor
            sat close: 1 floor
            [staff]
            Ann: floor
            Bo: floor, off sat
        """)
        gaps = rota.make_rota(needs, staff, random.Random(1))
        self.assertEqual([len(helpers) for helpers in gaps.values()], [0, 0])
        out = io.StringIO()
        rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
        printed = " ".join(out.getvalue().split())
        self.assertIn("Why: Ann is already working that day. Bo is off. Ask: Nobody.", printed)
        self.assertNotIn("add 1 to", printed)

    def test_extra_shift_suggestions_are_exactly_the_people_who_would_help(self):
        roles = ["barista", "kitchen", "floor"]
        dice = random.Random(7)
        with_gaps = 0
        for attempt in range(300):
            needs = {(day, "open"): {role: dice.randint(0, 2) for role in roles} for day in WEEK}
            staff = {}
            for n in range(dice.randint(3, 9)):
                off = {(day, "open") for day in WEEK if dice.random() < 0.25}
                staff[f"P{n}"] = rota.Person(
                    f"P{n}", dice.sample(roles, dice.randint(1, 3)), dice.randint(1, 5), off)
            best = most_coverable(needs, staff)
            gaps = rota.make_rota(needs, staff, random.Random(attempt))
            check_rules(self, needs, staff, gaps)
            with_gaps += bool(gaps)
            suggested = {person.name for helpers in gaps.values() for person in helpers}
            would_help = set()
            for person in staff.values():
                person.max_shifts += 1
                if most_coverable(needs, staff) > best:
                    would_help.add(person.name)
                person.max_shifts -= 1
            self.assertEqual(suggested, would_help, f"attempt {attempt}")
        self.assertGreater(with_gaps, 100)

    def test_if_short_lines_are_read_in_order(self):
        *_, short_first = read_all("""
            [if short]
            mon-tue close Floor
            sat
            2026-12-09 open
            sun barista
            close floor
            barista
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1, 1 floor, 1 barista
            [staff]
            Ann: floor barista
        """)
        everything = {(day, shift) for day in WEEK for shift in ("open", "close")}
        self.assertEqual(short_first, [({(MON, "close"), (TUE, "close")}, "floor"),
                                       ({(SAT, "open"), (SAT, "close")}, None),
                                       ({(WED, "open")}, None),
                                       ({(SUN, "open"), (SUN, "close")}, "barista"),
                                       ({(day, "close") for day in WEEK}, "floor"),
                                       (everything, "barista")])
        self.assertEqual(read_all("[shifts]\nopen: 9-5\n[needs]\nmon open: 1\n[staff]\nAnn:\n")[3], [])

    # A cafe that is two people short every week: 9 shifts to fill and 7 on offer.
    SHORT_CAFE = """
        [shifts]
        open: 7-12
        close: 12-5
        [needs]
        mon-wed open: 1 floor
        mon-wed close: 1 floor
        sat open: 2 floor, 1 barista
        [staff]
        Ann: floor barista, max 3
        Bo: floor barista, max 2
        Cy: floor barista, max 2
    """

    def short_weeks(self, extra=""):
        for seed in range(25):
            shifts, needs, staff, short_first = read_all(self.SHORT_CAFE + extra)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
            check_rules(self, needs, staff, gaps)
            self.assertEqual(len(gaps), 2)
            yield sorted((gap.day, gap.shift) for gap in gaps)

    def test_busiest_shift_is_the_last_to_go_short(self):
        seen = set()
        for gaps in self.short_weeks():
            self.assertNotIn((SAT, "open"), gaps)
            self.assertEqual(len(set(gaps)), 2)
            seen.update(gaps)
        self.assertEqual(len(seen), 6, "which quiet shift goes short should vary")

    def test_shifts_listed_under_if_short_go_short_first(self):
        for gaps in self.short_weeks("[if short]\nmon-wed close\n"):
            self.assertTrue(all(shift == "close" for _, shift in gaps), gaps)
        for gaps in self.short_weeks("[if short]\ntue\nmon-wed close\n"):
            self.assertEqual(gaps, [(TUE, "close"), (TUE, "open")])
        for gaps in self.short_weeks("[if short]\nwed close\nmon open\nsat\n"):
            self.assertEqual(gaps, [(MON, "open"), (WED, "close")])

    def test_a_job_listed_under_if_short_goes_short_before_the_others_on_its_shift(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon-fri open: 1 barista, 1 floor
            mon-fri close: 1 barista, 1 floor
            sat open: 2 barista, 2 floor
            [staff]
            Ann: barista floor
            Bo: barista floor
            Cy: barista floor
            Di: barista floor, max 4
            Ed: barista, max 3
            [if short]
        """
        # 24 wanted and 22 on offer. Either job could go short: everyone can make coffee.
        for seed in range(25):
            for lines, expected in [
                ("mon-fri close floor\nmon-fri close", {("close", "floor")}),
                ("mon-fri close barista", {("close", "barista")}),
                ("floor", {("open", "floor"), ("close", "floor")}),
                ("mon-fri close", {("close", "floor"), ("close", "barista")}),
            ]:
                shifts, needs, staff, short_first = read_all(text + lines)
                gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
                check_rules(self, needs, staff, gaps)
                self.assertEqual(len(gaps), 2)
                self.assertLessEqual({(gap.shift, gap.role) for gap in gaps}, expected, lines)
                self.assertNotIn(SAT, [gap.day for gap in gaps])
                self.assertEqual(len({(gap.day, gap.shift) for gap in gaps}), 2, "both on one shift")

    def test_a_listed_shift_is_still_covered_when_going_short_there_would_not_help(self):
        # Ann is the only one free on Monday, and Monday is all Ann can do,
        # so leaving Monday short would free nobody for Saturday.
        for seed in range(10):
            _, needs, staff, short_first = read_all("""
                [shifts]
                open: 7-12
                [needs]
                mon open: 1 floor
                sat open: 2 floor
                [staff]
                Ann: floor, off sat
                Bo: floor, off mon
                [if short]
                mon open
            """)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
            self.assertEqual([gap.day for gap in gaps], [SAT])
            self.assertEqual([slot.day for slot in staff["Ann"].slots], [MON])

    def test_gaps_are_spread_rather_than_emptying_one_shift_of_a_job(self):
        for seed in range(25):
            _, needs, staff = read("""
                [shifts]
                open: 7-12
                close: 12-5
                [needs]
                sat-sun open: 2 floor, 1 barista
                [staff]
                Ann: floor barista, max 2
                Bo: floor barista, max 2
            """)
            gaps = rota.make_rota(needs, staff, random.Random(seed))
            # 6 wanted, 4 on offer: each day goes one floor short and keeps its barista
            self.assertEqual(sorted((gap.day, gap.role) for gap in gaps), [(SAT, "floor"), (SUN, "floor")])

    def test_shifts_that_matter_more_are_covered_as_well_as_they_could_ever_be(self):
        # Take the shifts from the most protected down: however far down you
        # stop, as many of those are covered as if they were the only needs.
        roles = ["barista", "kitchen", "floor"]
        dice = random.Random(11)
        short_weeks = 0
        for attempt in range(200):
            shifts = ["open", "close"]
            needs = {(day, shift): {role: dice.randint(0, 2) for role in roles}
                     for day in WEEK for shift in shifts}
            staff = {}
            for n in range(dice.randint(3, 9)):
                off = {(day, shift) for day in WEEK for shift in shifts if dice.random() < 0.2}
                staff[f"P{n}"] = rota.Person(
                    f"P{n}", dice.sample(roles, dice.randint(1, 3)), dice.randint(1, 5), off)
            times = list(needs)
            dice.shuffle(times)
            short_first = [(set(times[:6]), "floor"), (set(times[4:9]), None), (set(times), "kitchen")]
            gaps = rota.make_rota(needs, staff, random.Random(attempt), short_first)
            check_rules(self, needs, staff, gaps)
            short_weeks += bool(gaps)

            def protection(time, role):
                line = next((n for n, (listed, job) in enumerate(short_first)
                             if time in listed and job in (None, role)), 3)
                return (line, sum(needs[time].values()))

            jobs = [(time, role) for time in times for role in roles]
            for level in sorted({protection(*job) for job in jobs}):
                kept = [job for job in jobs if protection(*job) >= level]
                wanted = sum(needs[time][role] for time, role in kept)
                missing = sum(((gap.day, gap.shift), gap.role) in kept for gap in gaps)
                best = most_coverable({time: {role: needs[time][role] for role in roles
                                              if (time, role) in kept} for time in times}, staff)
                self.assertEqual(wanted - missing, best, f"attempt {attempt}, level {level}")
        self.assertGreater(short_weeks, 100)

    def test_prints_the_week_by_day(self):
        shifts, needs, staff, short_first = read_all(BY_DAY_CAFE)
        gaps = rota.make_rota(needs, staff, random.Random(1), short_first)
        check_rules(self, needs, staff, gaps)
        out = io.StringIO()
        rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
        printed = out.getvalue()
        by_day = printed[printed.index("BY DAY"):printed.index("NOT COVERED")]
        self.assertEqual(by_day.splitlines(), [
            "BY DAY",
            "",
            "               floor    barista        anyone",
            "Mon 7   open   Ann      Bo",
            "",
            "Tue 8   close  Ann",
            "",
            "Sat 12  open   Ann, Cy  Bo, (1 short)",
            "",
            "Sun 13  open                           Bo, Cy",
            "        close  Ann      (1 short)",
            "",
        ])
        self.assertEqual(rota.by_day(WEEK, shifts, needs, staff, gaps)[0], ["floor", "barista", None])

    def test_shares_shifts_in_proportion_to_max(self):
        _, needs, staff = read("""
            [shifts]
            open: 9-5
            [needs]
            mon-sun open: 2
            [staff]
            Ann: , max 6
            Bo: , max 6
            Cy: , max 6
            Di: , max 3
        """)
        self.assertEqual(rota.make_rota(needs, staff, random.Random(3)), {})
        self.assertEqual([len(person.slots) for person in staff.values()], [4, 4, 4, 2])

    def test_weekend_only_person_gets_both_days_when_others_are_on_their_max(self):
        # Bea can only take weekend floor shifts, which are filled first, while
        # everyone else still looks just as free as she does.
        for seed in range(30):
            _, needs, staff, short_first = read_all("""
                [shifts]
                open: 7-12
                close: 12-5
                [needs]
                mon-fri open: 1 floor
                mon-fri close: 1 floor
                sat-sun open: 2 floor
                [staff]
                Ann: floor
                Bo: floor
                Cy: floor
                Bea: floor, max 2, off mon-fri
                [if short]
                mon-fri close
            """)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
            self.assertEqual(gaps, {})
            self.assertEqual(sorted(len(person.slots) for person in staff.values()), [2, 4, 4, 4])
            self.assertEqual(len(staff["Bea"].slots), 2, f"seed {seed}")

    def test_shares_fairly_even_when_a_shift_has_to_pass_through_someone_else(self):
        # Gil can't do Tam's job, so if Gil ends up with both floor shifts the
        # only way to even up is Gil -> Mo -> Tam.
        for seed in range(30):
            _, needs, staff = read("""
                [shifts]
                open: 7-12
                [needs]
                mon-tue open: 1 floor
                wed open: 1 kitchen
                [staff]
                Gil: floor, max 2
                Mo: floor kitchen, max 2
                Tam: kitchen, max 2
            """)
            self.assertEqual(rota.make_rota(needs, staff, random.Random(seed)), {})
            self.assertEqual([len(person.slots) for person in staff.values()], [1, 1, 1], f"seed {seed}")

    def test_who_gets_the_odd_shift_changes_from_week_to_week(self):
        had_the_extra = collections.Counter()
        for seed in range(60):
            _, needs, staff = read("""
                [shifts]
                open: 7-12
                [needs]
                mon-fri open: 2
                [staff]
                Ann: , max 4
                Bo: , max 4
                Cy: , max 4
            """)
            self.assertEqual(rota.make_rota(needs, staff, random.Random(seed)), {})
            self.assertEqual(sorted(len(person.slots) for person in staff.values()), [3, 3, 4])
            had_the_extra.update(person.name for person in staff.values() if len(person.slots) == 4)
        self.assertEqual(sorted(had_the_extra), ["Ann", "Bo", "Cy"])
        self.assertGreater(min(had_the_extra.values()), 10)

    def test_an_equally_fair_swap_goes_to_whoever_is_earlier_in_the_weeks_shuffle(self):
        # Without this the same people got the odd shift less every week:
        # whoever the filling order happened to leave short stayed short.
        ann, bo, cy = (rota.Person(name, [], 4, limit=4) for name in ("Ann", "Bo", "Cy"))
        slots = [rota.Slot(day, "open", None, n) for day in WEEK[:5] for n in range(2)]
        mon0, mon1, tue0, tue1, wed0, wed1, thu0, thu1, fri0, fri1 = slots
        ann.slots, bo.slots, cy.slots = [mon0, tue0, wed0, thu0], [mon1, tue1, fri0], [wed1, thu1, fri1]
        people = [cy, bo, ann]  # this week's shuffle: Cy first
        rota.even_out(people, {slot: people for slot in slots})
        self.assertEqual([len(person.slots) for person in (ann, bo, cy)], [3, 3, 4])
        self.assertEqual(sorted(ann.slots + bo.slots + cy.slots), sorted(slots))
        for person in people:
            self.assertEqual(len({slot.day for slot in person.slots}), len(person.slots))

    def test_no_other_way_of_covering_the_same_shifts_is_fairer(self):
        roles = ["barista", "floor"]
        dice = random.Random(5)
        uneven_starts = 0
        for attempt in range(250):
            needs = {(day, "open"): {role: dice.randint(0, 1) for role in roles} for day in WEEK[:4]}
            staff = {}
            for n in range(dice.randint(2, 4)):
                off = {(day, "open") for day in WEEK[:4] if dice.random() < 0.2}
                staff[f"P{n}"] = rota.Person(
                    f"P{n}", dice.sample(roles, dice.randint(1, 2)), dice.randint(1, 4), off)
            gaps = rota.make_rota(needs, staff, random.Random(attempt))
            check_rules(self, needs, staff, gaps)
            people = list(staff.values())
            covered = [slot for person in people for slot in person.slots]

            def unfairness(counts):
                return sum(fractions.Fraction(count * count, person.max_shifts)
                           for count, person in zip(counts, people))

            def fairest(n, days_worked):
                """The least unfairness of any way of giving out covered[n:]."""
                if n == len(covered):
                    return unfairness([len(days) for days in days_worked])
                slot, best = covered[n], None
                for person, days in zip(people, days_worked):
                    if (slot.role in person.roles and (slot.day, slot.shift) not in person.off
                            and slot.day not in days and len(days) < person.max_shifts):
                        days.add(slot.day)
                        found = fairest(n + 1, days_worked)
                        days.remove(slot.day)
                        best = found if best is None else min(best, found)
                return best if best is not None else float("inf")

            got = unfairness([len(person.slots) for person in people])
            self.assertEqual(got, fairest(0, [set() for _ in people]), f"attempt {attempt}")
            uneven_starts += len({len(person.slots) * 60 // person.max_shifts for person in people}) > 1
        self.assertGreater(uneven_starts, 50)


# Short on Saturday and Sunday; no need at all on Tue open or Wed to Fri.
BY_DAY_CAFE = """
    [shifts]
    open: 7-12
    close: 12-5
    [needs]
    mon open: 1 floor, 1 barista
    tue close: 1 floor
    sat open: 2 barista, 2 floor
    sun open: 2
    sun close: 1 barista, 1 floor
    [staff]
    Ann: floor, max 4
    Bo: barista, max 3, off sun close
    Cy: floor, max 2, off mon-tue
    [if short]
    sat barista
"""


class Tags(html.parser.HTMLParser):
    """Counts the tags in a page, and fails on anything left unclosed."""

    def __init__(self, page):
        super().__init__()
        self.count, self.open_tags, self.words = collections.Counter(), [], []
        self.feed(page)
        self.close()
        assert not self.open_tags, self.open_tags

    def handle_starttag(self, tag, attrs):
        self.count[tag, dict(attrs).get("class")] += 1
        if tag not in ("meta", "col"):
            self.open_tags.append(tag)

    def handle_endtag(self, tag):
        assert self.open_tags.pop() == tag, tag

    def handle_data(self, data):
        self.words.append(data.strip())


class SheetForTheWall(unittest.TestCase):
    def sheet(self, text):
        shifts, needs, staff, short_first = read_all(text)
        gaps = rota.make_rota(needs, staff, random.Random(1), short_first)
        return rota.sheet_html(WEEK, shifts, needs, staff, gaps), staff

    def test_has_a_row_for_everyone_and_a_cell_for_every_shift_they_work(self):
        with open(EXAMPLE) as file:
            page, staff = self.sheet(file.read())
        Tags(page)
        tags = Tags(page.split('<div class="by-day">')[0] + "</body></html>")
        worked = sum(len(person.slots) for person in staff.values())
        self.assertEqual(tags.count["tr", None], len(staff) + 1)
        self.assertEqual(tags.count["td", None] + tags.count["td", "s0"] + tags.count["td", "s1"],
                         len(staff) * 7)
        self.assertEqual(tags.count["div", "shift"], worked)
        self.assertEqual(tags.count["div", "job"], worked)
        self.assertEqual(tags.count["td", "s0"],
                         sum(slot.shift == "early" for person in staff.values() for slot in person.slots))
        for expected in ["Mon 7 Dec to Sun 13 Dec 2026", "Asha", "Lena", "Sat", "12 Dec", "07:00-12:30"]:
            self.assertIn(expected, tags.words)
        self.assertNotIn("Not covered", page)
        self.assertIn("size: A4 landscape", page)

    def test_grid_is_the_last_thing_on_the_page(self):
        # Anything after it gets pushed onto a second page by itself when the
        # browser prints on less of the page than expected.
        for needs in ("mon open: 1 floor", "mon open: 5 floor"):
            page, _ = self.sheet(f"[shifts]\nopen: 7-12\n[needs]\n{needs}\n[staff]\nAnn: floor\n")
            first, second, after = page.split("</table>")
            self.assertEqual(second.split()[0], '<div')  # the second page starts straight after
            self.assertEqual(after.split(), ["</div>", "</body>", "</html>"])
            self.assertIn('<p class="key">', first.split("<table")[0])
            self.assertEqual("5 floor" in needs, '<p class="gaps">' in first.split("<table")[0])
            self.assertIn('<p class="key">', second.split("<table")[0])
            self.assertIn("break-before: page", page)

    def test_shows_what_is_not_covered(self):
        page, _ = self.sheet("""
            [shifts]
            open: 7-12
            [needs]
            sat open: 3 floor
            sun open: 2
            [staff]
            Ann: floor
        """)
        self.assertIn("Not covered: Sat 12 open (2 floor), Sun 13 open (1 more)", Tags(page).words)

    def test_second_page_lists_each_shift_of_each_day_with_who_is_on_it(self):
        page, _ = self.sheet(BY_DAY_CAFE)
        second = page.split('<div class="by-day">')[1]
        tags = Tags("<html><body><div>" + second)
        self.assertEqual(tags.count["tr", None], 1)  # the job names
        self.assertEqual(tags.count["tr", "first s0"], 3)  # Mon, Sat and Sun open
        self.assertEqual(tags.count["tr", "first s1"], 1)  # Tue has only a close
        self.assertEqual(tags.count["tr", "s1"], 1)  # Sunday's close, under its open
        self.assertEqual(tags.count["td", "who"], 5 * 3)
        words = [word for word in tags.words if word]
        self.assertEqual(words[words.index("By day"):], [
            "By day", "Mon 7 Dec to Sun 13 Dec 2026", "open", "7-12", "close", "12-5",
            "floor", "barista", "anyone",
            "Mon 7", "open", "Ann", "Bo",
            "Tue 8", "close", "Ann",
            "Sat 12", "open", "Ann, Cy", "Bo, (1 short)",
            "Sun 13", "open", "Bo, Cy",
            "close", "Ann", "(1 short)",
        ])
        self.assertIn('<th rowspan="2">Sun 13</th>', second)
        self.assertIn('<th rowspan="1">Tue 8</th>', second)

    def test_second_page_fits_however_many_shifts_and_names(self):
        for shift_count in (1, 2, 5):
            for job_count in (1, 3, 6):
                for cell in ("Ann", "Ana-Maria, Callum, Hannah, Seun, (2 short)"):
                    shifts = {f"shift{n}": "" for n in range(shift_count)}
                    rows = [(day, shift, [cell] * job_count) for day in WEEK for shift in shifts]
                    size = rota.day_sizes(list(range(job_count)), rows, shifts)
                    height = rota.TITLE_HEIGHT + rota.DAYS_HEIGHT + len(rows) * size["day_row"]
                    self.assertLessEqual(height, rota.PAGE_HEIGHT + 0.001)
                    self.assertLess(size["day_size"] * 1.2, size["day_row"])
                    job_width = (rota.PAGE_WIDTH - size["day_width"] - size["when_width"]) / job_count
                    self.assertLess(len(cell) * rota.LETTER * size["who_size"] + 2, job_width)
                    self.assertLess(len("shift0") * rota.LETTER * size["day_size"] + 3,
                                    size["when_width"] + 0.001)
                    self.assertGreater(min(size.values()), 0)

    def test_names_cannot_break_the_page(self):
        page, _ = self.sheet("""
            [shifts]
            a&b: <7>
            [needs]
            mon a&b: 1
            [staff]
            Ann <b> & Co:
        """)
        self.assertIn("<th>Ann &lt;b&gt; &amp; Co</th>", page)
        self.assertIn('<div class="shift">a&amp;b</div>', page)
        self.assertIn("&lt;7&gt;", page)
        Tags(page)

    def test_fits_the_page_however_many_staff_and_however_long_the_words(self):
        for count in (1, 5, 12, 20, 40):
            for word in ("ab", "a-very-long-word-indeed"):
                for gap_lines in (0, 3):
                    staff = {f"{word}{n}": rota.Person(f"{word}{n}", [word]) for n in range(count)}
                    size = rota.sheet_sizes(staff, {word: "07:00-12:30", word + "2": word}, gap_lines)
                    height = (rota.TITLE_HEIGHT + rota.DAYS_HEIGHT + count * size["row_height"]
                              + (gap_lines * rota.GAP_LINE + rota.GAP_EXTRA) * bool(gap_lines))
                    self.assertLessEqual(height, rota.PAGE_HEIGHT + 0.001)
                    # the two lines of a cell fit in the row
                    self.assertLess(size["shift_size"] * 1.05 + size["job_size"] * 1.15, size["row_height"])
                    self.assertLessEqual(size["name_size"] * 1.2, size["row_height"])
                    # and the words fit across their columns
                    day_width = (rota.PAGE_WIDTH - size["name_width"]) / 7
                    self.assertLess((len(word) + 1) * rota.LETTER * size["shift_size"] + 2, day_width)
                    key_letters = len(word) * 3 + 1 + len("07:00-12:30") + 12
                    self.assertLessEqual(key_letters * rota.LETTER * size["key_size"] + rota.TITLE_WIDTH,
                                         rota.PAGE_WIDTH + 0.001)
                    self.assertLess(len(word) * rota.LETTER * size["job_size"] + 2, day_width)
                    self.assertLess(max(map(len, staff)) * rota.LETTER * size["name_size"] + 3,
                                    size["name_width"] + 0.001)
                    self.assertGreater(min(size.values()), 0)


class CommandLine(unittest.TestCase):
    def run_rota(self, *args, hashseed="0", cwd=HERE):
        return subprocess.run(
            [sys.executable, os.path.join(HERE, "rota.py"), EXAMPLE, *args],
            capture_output=True, text=True, cwd=cwd, env={**os.environ, "PYTHONHASHSEED": hashseed},
        )

    def test_sheet_is_written_only_when_asked_for(self):
        with tempfile.TemporaryDirectory() as folder:
            plain = self.run_rota("--week", "2026-12-07", cwd=folder)
            self.assertEqual(os.listdir(folder), [])
            with_sheet = self.run_rota("--week", "2026-12-07", "--sheet", cwd=folder)
            self.assertEqual(os.listdir(folder), ["rota.html"])
            self.assertEqual(with_sheet.stdout, plain.stdout)
            self.assertIn("rota.html", with_sheet.stderr)
            with open(os.path.join(folder, "rota.html"), encoding="utf-8") as file:
                self.assertIn("Mon 7 Dec to Sun 13 Dec 2026", file.read())

    def test_same_week_always_prints_the_same_rota(self):
        first = self.run_rota("--week", "2026-12-07", hashseed="1")
        again = self.run_rota("--week", "2026-12-10", hashseed="2")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, again.stdout)
        self.assertIn("ROTA  Mon 7 Dec to Sun 13 Dec 2026", first.stdout)
        self.assertLessEqual(max(len(line) for line in first.stdout.splitlines()), 80)

    def test_variant_and_week_change_the_rota(self):
        first = self.run_rota("--week", "2026-12-07").stdout
        self.assertNotEqual(first, self.run_rota("--week", "2026-12-07", "--variant", "2").stdout)
        other_week = self.run_rota("--week", "2026-12-14").stdout
        self.assertIn("ROTA  Mon 14 Dec to Sun 20 Dec 2026", other_week)

    def test_bad_file_gives_a_plain_message(self):
        result = subprocess.run([sys.executable, os.path.join(HERE, "rota.py"), "no-such-file.txt"],
                                capture_output=True, text=True, cwd=HERE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rota: can't read no-such-file.txt", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
