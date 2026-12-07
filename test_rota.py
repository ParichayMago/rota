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
from datetime import date, timedelta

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
        if not person.fixed:  # a fixed shift can be an extra one
            test.assertLessEqual(len(person.slots), person.max_shifts, person.name)
        on = {}
        for slot in person.slots:
            on.setdefault(slot.day, []).append(slot.shift)
        for day, shifts in on.items():
            if day in person.fixed:  # the only way to be on two shifts in a day
                test.assertEqual(sorted(shifts), sorted(person.fixed[day]),
                                 f"{person.name} is not on just their fixed shifts")
            else:
                test.assertEqual(len(shifts), 1, f"{person.name} works twice in a day")
        test.assertLessEqual(set(person.fixed), set(on), f"{person.name} is not on a fixed shift")
        for slot in person.slots:
            if slot.day in person.fixed:
                job = person.fixed[slot.day][slot.shift]
                test.assertIn(slot.role, (None, job or slot.role), person.name)
            else:
                test.assertNotIn((slot.day, slot.shift), person.off, person.name)
            if slot.role:
                test.assertIn(slot.role, person.roles, person.name)
            test.assertNotIn(slot, filled, "slot given to two people")
            filled[slot] = person
    wanted = sum(count for need in needs.values() for count in need.values())
    test.assertEqual(len(filled) + len(gaps), wanted)
    test.assertFalse(set(filled) & set(gaps))


def days_changed(before, after):
    """The (name, day) pairs where someone's shifts or jobs differ between two rotas of the same staff."""
    was, now = by_person_and_day(cells_of(before)), by_person_and_day(cells_of(after))
    return {cell for cell in set(was) | set(now) if was.get(cell) != now.get(cell)}


def slot_days(person):
    return {slot.day for slot in person.slots}


def cells_of(staff):
    """A rota as {name: {date: {shift: job}}}, the way a rota that has been given out is kept."""
    cells = {name: {} for name in staff}
    for person in staff.values():
        for slot in person.slots:
            cells[person.name].setdefault(slot.day, {})[slot.shift] = slot.role
    return cells


def by_person_and_day(cells):
    """The same rota as {(name, date): {shift: job}}."""
    return {(name, day): on for name, days in cells.items() for day, on in days.items()}


def how_many_short_nights(cells, nights, given_out=None):
    """Counted from {(name, date): {shift: job}}, without using anything of rota's.

    `given_out` is the rota given out, if there is one, written the same
    way: the short nights it has aren't counted, only new ones.
    """
    def short_night(cells, name, day):
        return nights.open in cells.get((name, day), {}) and (
            nights.close in cells.get((name, day - timedelta(days=1)), {})
            or (day == nights.monday and name in nights.already))

    return sum(short_night(cells, name, day) and not short_night(given_out or {}, name, day)
               for name, day in cells if nights)


def how_good_and_how_good_it_could_be(needs, staff, short_first, had, given_out, nights=None):
    """Score the rota in `staff`, and the best rota there could be, found by trying them all.

    A score is something to compare, higher is better, in keep_what_we_can's
    order: best covered, then fewest short nights, then fewest days changed
    from `had` for anybody (a day with two shifts counting for as many of
    them as changed), then everyone's number of shifts nearest to what it
    was. Someone with a fixed shift may have that and as many others as
    they had, whatever their max, and that is the number theirs should be
    nearest to. `given_out` says
    whether `had` was given out, or only worked out as if nothing were fixed.
    If it was given out, the short nights it has don't count.
    """
    people = list(staff.values())
    slots = [rota.Slot(day, shift, role, number) for (day, shift), need in needs.items()
             for role, count in need.items() for number in range(count)]
    matters = rota.how_much_each_matters(slots, short_first,
                                         rota.short_in(had, slots) if given_out else ())
    was = by_person_and_day({name: days for name, days in had.items() if name in staff})
    expected = {person.name: sum(len(on) for on in person.fixed.values()) + sum(
                    day not in person.fixed for day in had.get(person.name, {})) if person.fixed
                else sum(len(on) for on in had.get(person.name, {}).values()) for person in people}
    most = {person.name: max(person.max_shifts, expected[person.name]) if person.fixed
            else person.max_shifts for person in people}

    def score(given):
        cells = {}
        for slot, person in given.items():
            cells.setdefault((person.name, slot.day), {})[slot.shift] = slot.role
        count = collections.Counter(person.name for person in given.values())

        def changed(cell):
            before, after = set(was.get(cell, {}).items()), set(cells.get(cell, {}).items())
            return max(len(before - after), len(after - before))

        return ([sum(matters[slot] == each for slot in given)
                 for each in sorted(set(matters.values()), reverse=True)],
                -how_many_short_nights(cells, nights, was if given_out else None),
                -sum(changed(cell) for cell in set(was) | set(cells)),
                -sum(abs(count[person.name] - expected[person.name]) for person in people))

    def best(n, given):
        if n == len(slots):
            held = {(who.name, slot.day, slot.shift) for slot, who in given.items()}
            if any((person.name, day, shift) not in held
                   for person in people for day, on in person.fixed.items() for shift in on):
                return None
            return score(given)
        slot, found = slots[n], best(n + 1, given)
        for person in people:
            mine = [held for held, who in given.items() if who is person]
            # Two shifts in a day only where both are fixed, which can_work has checked.
            if (rota.can_work(person, slot) and len(mine) < most[person.name]
                    and all(held.day != slot.day or (slot.day in person.fixed and held.shift != slot.shift)
                            for held in mine)):
                given[slot] = person
                other = best(n + 1, given)
                del given[slot]
                found = max(filter(None, (found, other)), default=None)
        return found

    return score({slot: person for person in people for slot in person.slots}), best(0, {})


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

    def test_fixed_shifts_are_a_date_a_shift_and_perhaps_a_job(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon-sun open: 1 barista, 1 floor
            mon-sun close: 1 floor
            [staff]
            Ann: barista floor
            Bo: floor, max 2, off mon-fri
            [time off]
            Ann: 2026-12-10 open
            [fixed shifts]
            Ann: 2026-12-07 open Floor, 2026-12-10 close
            Bo: 2026-12-08 to 2026-12-09 close, 2026-12-21 open   # one is in another week
        """
        _, _, staff = read(text)
        self.assertEqual(staff["Ann"].fixed, {MON: {"open": "floor"}, THU: {"close": None}})
        self.assertEqual(staff["Bo"].fixed, {TUE: {"close": None}, WED: {"close": None}})
        self.assertEqual(staff["Bo"].off, {(day, shift) for day in WEEK[:5] for shift in ("open", "close")})
        _, _, staff = read(text, rota.week_containing(date(2026, 12, 21)))
        self.assertEqual(staff["Ann"].fixed, {})
        self.assertEqual(staff["Bo"].fixed, {date(2026, 12, 21): {"open": None}})
        # Both shifts of a day, on one line or two.
        for both in ("Ann: 2026-12-11 open barista, 2026-12-11 close",
                     "Ann: 2026-12-11 close\nAnn: 2026-12-11 open barista"):
            _, _, staff = read(text + both + "\n")
            self.assertEqual(staff["Ann"].fixed[FRI], {"open": "barista", "close": None})

    def test_fixed_shifts_that_cannot_be_are_reported_with_the_line_number(self):
        good = ("[shifts]\nopen: 9-5\nclose: 5-9\n[needs]\nmon-tue open: 1 floor, 1 barista\n"
                "mon close: 1 barista\n[staff]\nAnn: floor barista\nBo: floor, max 1\n"
                "Cy: barista floor\n[time off]\nBo: 2026-12-08 close\n[fixed shifts]\n")
        for fine in ("", "Ann: 2026-12-07 open\nCy: 2026-12-07 open\n",
                     "Ann: 2026-12-07 open floor\nCy: 2026-12-07 open\nBo: 2026-12-08 open\n",
                     "Bo: 2026-12-07 open, 2026-12-08 open\n",  # more than Bo's max
                     "Ann: 2026-12-07 open, 2026-12-07 close\n"):  # both shifts of a day
            read(good + fine)
        mistakes = {
            "Dee: 2026-12-07 open\n": "line 14: nobody called 'Dee'",
            "Ann: 2026-12-07\n": "line 14: expected a date, a shift and perhaps a job, "
                                 "like '2026-12-07 open', not '2026-12-07'",
            "Ann: 2026-12-07 open floor today\n": "line 14: expected a date, a shift and perhaps a job",
            "Ann: open\n": "line 14: say which date, like '2026-12-07 open'",
            "Ann: mon open\n": "line 14: 'mon' is not a date. A fixed shift is a one-off, so give "
                               "its date, like '2026-12-07 open'",
            "Bo: 2026-12-07 open barista\n": "line 14: Bo doesn't do 'barista'",
            "Bo: 2026-12-08 close\n": "line 14: Bo is away on Tue 8 close (line 12)",
            "Ann: 2026-12-07 open, 2026-12-07 open\n":
                "line 14: Ann is already fixed on Mon 7 open (line 14)",
            "Ann: 2026-12-07 open\nAnn: 2026-12-07 close\nAnn: 2026-12-07 open floor\n":
                "line 16: Ann is already fixed on Mon 7 open (line 14)",
            "Ann: 2026-12-09 open\n": "line 14: nobody is needed on Wed 9 open",
            "Bo: 2026-12-07 close\n": "line 14: Mon 7 close needs 1 barista, none of which Bo does",
            "Ann: 2026-12-07 close floor\n": "line 14: Mon 7 close needs 1 barista, so no floor",
            "Ann: 2026-12-07 open floor\nBo: 2026-12-07 open\n":
                "line 15: Mon 7 open needs 1 floor, 1 barista, which leaves no place for Bo "
                "as well as Ann, who is fixed on it too",
            "Ann: 2026-12-07 open\nCy: 2026-12-07 open\nBo: 2026-12-07 open\n":
                "line 16: Mon 7 open needs 1 floor, 1 barista, which leaves no place for Bo "
                "as well as Ann and Cy, who are fixed on it too",
        }
        for text, expected in mistakes.items():
            with self.subTest(expected):
                with self.assertRaises(rota.Problem) as caught:
                    read(good + text)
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
            self.assertIn("list it under [fixed shifts]", printed)
            self.assertIn("Otherwise add 1 to their max", printed)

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
        # Ann is on the open. Nobody can be on it twice, but she could do the close as well.
        self.assertIn("Sat 12 open: 1 floor Why: Ann is already working that day. Bo is off. Ask: Nobody. "
                      "One extra shift from anyone would not cover it. Sat 12 close: 1 floor", printed)
        self.assertIn("Sat 12 close: 1 floor Why: Ann is already working that day. Bo is off. Ask: Only Ann, "
                      "as well as their other shift that day: list both shifts under [fixed shifts].", printed)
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


class FixedShifts(unittest.TestCase):
    # Three people short every week: enough for the opens and none of the closes.
    CAFE = """
        [shifts]
        open: 7-12
        close: 12-5
        [needs]
        mon-wed open: 1 floor
        mon-wed close: 1 floor
        [staff]
        Ann: floor, max 1
        Bo: floor, max 2
        [if short]
        close
    """

    def rotas(self, text, fixed, seeds=30):
        """For each seed: the staff as rota'd without the fixed shifts, then with them, and the gaps then."""
        for seed in range(seeds):
            _, needs, before, short_first = read_all(text)
            rota.make_rota(needs, before, random.Random(seed), short_first)
            _, needs, staff, short_first = read_all(text + "\n[fixed shifts]\n" + fixed)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first)
            check_rules(self, needs, staff, gaps)
            yield before, staff, gaps

    def on(self, staff, name, day):
        return [(slot.shift, slot.role) for slot in staff[name].slots if slot.day == day]

    def printed(self, staff, gaps):
        shifts, needs, _ = read(self.CAFE)
        out = io.StringIO()
        rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
        return out.getvalue()

    def test_an_agreed_extra_shift_changes_nobody_else(self):
        extra = moved = 0
        for before, staff, gaps in self.rotas(self.CAFE, "Bo: 2026-12-07 close\n"):
            self.assertEqual(self.on(staff, "Bo", MON), [("close", "floor")])
            self.assertEqual(days_changed(before, staff), {("Bo", MON)})
            if self.on(before, "Bo", MON):
                # Bo was on the Monday open, which now has nobody: Ann is not
                # moved onto it, because another open would only go short instead.
                moved += 1
                self.assertEqual((len(staff["Bo"].slots), len(gaps)), (2, 3))
                self.assertNotIn("over max", self.printed(staff, gaps))
            else:
                # Bo was free on Monday, so this is a shift more than Bo's max.
                extra += 1
                self.assertEqual((len(staff["Bo"].slots), len(gaps)), (3, 2))
                self.assertTrue(all(gap.shift == "close" for gap in gaps))
                self.assertIn("Bo is on 3 shifts, 1 over max, counting what is under [fixed shifts].",
                              self.printed(staff, gaps))
        self.assertGreater(min(extra, moved), 3)

    def test_raising_the_max_instead_moves_other_people(self):
        # What a fixed shift is for: the same extra shift asked for through
        # Bo's max lands anywhere, and takes others with it.
        raised = self.CAFE.replace("Bo: floor, max 2", "Bo: floor, max 3")
        others_moved = 0
        for seed in range(30):
            _, needs, before, short_first = read_all(self.CAFE)
            rota.make_rota(needs, before, random.Random(seed), short_first)
            _, needs, after, short_first = read_all(raised)
            rota.make_rota(needs, after, random.Random(seed), short_first)
            others_moved += any(name == "Ann" for name, _ in days_changed(before, after))
        self.assertGreater(others_moved, 3)

    def test_a_fixed_shift_never_costs_them_one_of_their_others(self):
        text = """
            [shifts]
            open: 7-12
            [needs]
            mon-tue open: 1
            [staff]
            Ann: , max 1
            Bo: , max 1
        """
        # Ann and Bo have a day each. If Tuesday was Bo's, fixing Ann on it
        # takes Bo off it. Bo could do Ann's Monday in exchange, which would
        # keep Ann to her max, but Monday is Ann's and she wasn't asked.
        extra = 0
        for before, staff, gaps in self.rotas(text, "Ann: 2026-12-08 open\n"):
            self.assertEqual(gaps, {})
            self.assertEqual(self.on(staff, "Ann", TUE), [("open", None)])
            self.assertLessEqual(slot_days(before["Ann"]), slot_days(staff["Ann"]))
            if self.on(before, "Ann", MON):
                extra += 1
                self.assertEqual(days_changed(before, staff), {("Ann", TUE), ("Bo", TUE)})
                self.assertEqual([len(person.slots) for person in staff.values()], [2, 0])
                shifts, needs, _ = read(text)
                out = io.StringIO()
                rota.print_rota(WEEK, shifts, needs, staff, gaps, out)
                self.assertIn("\nAnn is on 2 shifts, 1 over max, counting what is under [fixed shifts].\n",
                              out.getvalue())
            else:
                self.assertEqual(days_changed(before, staff), set())
        self.assertGreater(extra, 3)
        # Every shift Ann has is fixed, however many that is.
        for _, staff, gaps in self.rotas(text, "Ann: 2026-12-07 to 2026-12-08 open\n"):
            self.assertEqual([len(person.slots) for person in staff.values()], [2, 0])

    def test_a_fixed_shift_can_be_on_a_regular_day_off(self):
        text = self.CAFE.replace("Bo: floor, max 2", "Bo: floor, max 2, off mon-tue")
        for before, staff, gaps in self.rotas(text, "Bo: 2026-12-08 open\n"):
            self.assertEqual(self.on(before, "Bo", TUE), [])
            self.assertEqual(self.on(staff, "Bo", TUE), [("open", "floor")])
            self.assertEqual(self.on(staff, "Bo", MON), [])
            self.assertEqual(sorted(gap.shift for gap in gaps), ["close"] * 3)
            # If Tuesday was Ann's, she moves to Monday, which had nobody.
            was_anns = bool(self.on(before, "Ann", TUE))
            self.assertEqual(days_changed(before, staff),
                             {("Bo", TUE), ("Ann", TUE), ("Ann", MON)} if was_anns else {("Bo", TUE)})
            # Bo is not called off on a day Bo is working.
            gap = next(gap for gap in gaps if gap.day == TUE)
            self.assertNotIn("off", rota.explain_gap(gap, gaps[gap], staff)[0])

    def test_the_job_is_whichever_covers_the_shift_unless_one_is_named(self):
        text = """
            [shifts]
            open: 7-12
            [needs]
            mon open: 1 floor, 1 barista
            [staff]
            Ann: floor barista
            Bo: floor
        """
        for fixed in ("Ann: 2026-12-07 open\nBo: 2026-12-07 open\n", "Ann: 2026-12-07 open\n"):
            for before, staff, gaps in self.rotas(text, fixed):
                self.assertEqual(gaps, {})
                self.assertEqual(self.on(staff, "Ann", MON), [("open", "barista")])
                self.assertEqual(days_changed(before, staff), set())
        for before, staff, gaps in self.rotas(text, "Ann: 2026-12-07 open floor\n"):
            self.assertEqual(self.on(staff, "Ann", MON), [("open", "floor")])
            self.assertEqual(staff["Bo"].slots, [])
            (gap, helpers), = gaps.items()
            self.assertEqual((gap.role, helpers), ("barista", []))
            why, _ = rota.explain_gap(gap, helpers, staff)
            self.assertEqual(why, "Ann is already working that day.")

    def test_whoever_comes_off_the_fixed_shift_takes_the_one_left_free_that_day(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1
            mon close: 1
            [staff]
            Ann: , max 1
            Bo: , max 1
            Cy: , max 1
        """
        swaps = 0
        for before, staff, gaps in self.rotas(text, "Ann: 2026-12-07 close\n", seeds=60):
            self.assertEqual(gaps, {})
            self.assertEqual(self.on(staff, "Ann", MON), [("close", None)])
            if self.on(before, "Ann", MON) == [("open", None)]:
                # Ann leaves the open for whoever had the close, not for the one with no shift.
                swaps += 1
                for name in ("Bo", "Cy"):
                    self.assertEqual(len(staff[name].slots), len(before[name].slots))
        self.assertGreater(swaps, 5)

    def test_nobody_is_asked_to_do_an_extra_shift_that_would_take_over_a_fixed_one(self):
        # Bo could cover the gap by handing Monday to Ann, if Monday weren't fixed.
        text = """
            [shifts]
            open: 7-12
            [needs]
            mon-wed open: 1
            [staff]
            Ann: , max 1, off tue-wed
            Bo: , max 1
        """
        for _, staff, gaps in self.rotas(text, "Bo: 2026-12-07 open\n"):
            self.assertEqual([len(person.slots) for person in staff.values()], [0, 2])
            (gap, helpers), = gaps.items()
            self.assertEqual([person.name for person in helpers], ["Bo"])
            self.assertEqual(rota.explain_gap(gap, helpers, staff),
                             ("Bo is free that day but at their max. Ann is off.",
                              "Bo to do it as an extra shift."))

    def test_nobody_is_asked_to_take_one_of_two_fixed_shifts_in_a_day(self):
        # The close wants a second person. Bo could only do the open, and
        # Ann giving that up for the close would put her on the close twice.
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            sat open: 1
            sat close: 2
            [staff]
            Ann: , max 2
            Bo: , max 1, off sat close
        """
        for _, staff, gaps in self.rotas(text, "Ann: 2026-12-12 open, 2026-12-12 close\n", seeds=10):
            self.assertEqual(sorted(self.on(staff, "Ann", SAT)), [("close", None), ("open", None)])
            self.assertEqual(staff["Bo"].slots, [])
            (gap, helpers), = gaps.items()
            self.assertEqual(((gap.day, gap.shift), helpers), ((SAT, "close"), []))
            self.assertEqual(rota.explain_gap(gap, helpers, staff),
                             ("Ann is already working that day. Bo is off.",
                              "Nobody. One extra shift from anyone would not cover it."))

    def test_someone_with_no_shifts_of_their_own_can_have_a_fixed_one(self):
        text = self.CAFE.replace("[if short]", "Di: floor, max 0\n[if short]")
        for before, staff, gaps in self.rotas(text, "Di: 2026-12-09 close\n"):
            self.assertEqual(self.on(staff, "Di", WED), [("close", "floor")])
            self.assertEqual(days_changed(before, staff), {("Di", WED)})
            self.assertEqual(len(gaps), 2)

    def test_example_file_changes_only_where_the_fixed_shifts_are(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            text = file.read()
        # Jo is on the max already and off on Wednesdays, so it is a third
        # shift and whoever had it comes off; Asha may need to swap with
        # whoever had Saturday's.
        for fixed, name, day, most in (("Jo: 2026-12-09 late\n", "Jo", WED, 2),
                                       ("Asha: 2026-12-12 early floor\n", "Asha", SAT, 3)):
            for before, staff, gaps in self.rotas(text, fixed, seeds=20):
                self.assertEqual(gaps, {})
                self.assertEqual(self.on(staff, name, day)[0][1], "floor")
                self.assertEqual([len(person.slots) for person in staff.values()].count(0), 0)
                self.assertLessEqual(slot_days(before[name]) - {day}, slot_days(staff[name]))
                self.assertLessEqual(len(days_changed(before, staff)), most)
                for other in staff.values():
                    if other.name != name:
                        self.assertLessEqual(len(other.slots), other.max_shifts)
                if name == "Jo":
                    self.assertEqual(len(staff["Jo"].slots), 3)

    def test_both_shifts_of_a_day_when_both_are_listed(self):
        already_on_one = 0
        for before, staff, gaps in self.rotas(self.CAFE, "Bo: 2026-12-07 open, 2026-12-07 close\n"):
            self.assertEqual(sorted(self.on(staff, "Bo", MON)), [("close", "floor"), ("open", "floor")])
            self.assertLessEqual({(gap.day, gap.shift) for gap in gaps}, {(TUE, "close"), (WED, "close")})
            printed = self.printed(staff, gaps)
            # Bo's Monday in the table: both shifts, one under the other.
            at = printed.splitlines()[2].index("Mon 7")
            rows = ("\nBo " + printed.split("\nBo ")[1].split("\n\n")[0]).splitlines()[1:]
            self.assertEqual([row[at:at + 5].strip() for row in rows], ["open", "floor", "close", "floor"])
            self.assertIn("Mon 7  open   Bo\n       close  Bo\n", printed)
            if self.on(before, "Bo", MON):
                # Bo had the open and one other, which nobody is free to take: it is kept, as an extra.
                already_on_one += 1
                self.assertEqual(days_changed(before, staff), {("Bo", MON)})
                self.assertEqual(len(gaps), 2)
                self.assertIn("\nBo is on 3 shifts, 1 over max, counting what is under [fixed shifts].\n", printed)
        self.assertGreater(already_on_one, 5)

        # Listing one of them is still a move to that shift, not a second one.
        for before, staff, gaps in self.rotas(self.CAFE, "Bo: 2026-12-07 close\n", seeds=5):
            self.assertEqual(self.on(staff, "Bo", MON), [("close", "floor")])

    def test_no_rota_with_the_fixed_shifts_is_better_covered_or_changes_less(self):
        # Small random cafes, each tried every possible way. The rota must be
        # the best by keep_what_we_can's own order.
        roles = ["barista", "floor", None]
        dice = random.Random(21)
        over_max = moved_others = short = short_nights = both_shifts = 0
        for attempt in range(400):
            needs = {}
            while not 2 <= sum(count for need in needs.values() for count in need.values()) <= 7:
                # One job a shift, so that which slot a shift gives up first isn't down to the shuffle.
                needs = {(day, shift): {dice.choice(roles): dice.randint(1, 2)}
                         for day in WEEK[:3] for shift in ("early", "late") if dice.random() < 0.6}
            short_first = [({(day, "late") for day in WEEK[:3]}, None)] * dice.randint(0, 1)
            staff = {}
            for n in range(dice.randint(2, 4)):
                off = {time for time in needs if dice.random() < 0.2}
                staff[f"P{n}"] = rota.Person(f"P{n}", dice.sample(roles[:2], dice.randint(1, 2)),
                                             dice.randint(1, 3), off)
            before = {name: rota.Person(name, person.roles, person.max_shifts, person.off)
                      for name, person in staff.items()}
            # Half the time nobody should start early the morning after finishing late.
            nights = dice.choice([None, rota.ShortNights("late", "early", MON, set(dice.sample(list(staff), 1)))])
            rota.make_rota(needs, before, random.Random(attempt), short_first, nights=nights)
            for _ in range(dice.randint(1, 2)):
                person, (day, shift) = dice.choice(list(staff.values())), dice.choice(list(needs))
                job = dice.choice(person.roles) if dice.random() < 0.3 else None
                # A fifth of the time it is both shifts of the day, where both need someone.
                for shift in sorted({shift, *(["early", "late"] if dice.random() < 0.2 else [])}):
                    there = [[other.fixed[day][shift]] if other.fixed[day][shift] else other.roles
                             for other in staff.values() if shift in other.fixed.get(day, {})]
                    if (shift not in person.fixed.get(day, {}) and (day, shift) in needs
                            and rota.room_for(there + [[job] if job else person.roles], needs[day, shift])):
                        person.fixed.setdefault(day, {})[shift] = job
            gaps = rota.make_rota(needs, staff, random.Random(attempt), short_first, nights=nights)
            check_rules(self, needs, staff, gaps)

            got, best = how_good_and_how_good_it_could_be(
                needs, staff, short_first, cells_of(before), given_out=False, nights=nights)
            self.assertEqual(got, best, f"attempt {attempt}")
            self.assertFalse(nights and nights.cut_short)
            short_nights += got[1] < 0
            over_max += any(len(person.slots) > person.max_shifts for person in staff.values())
            moved_others += any(day not in staff[name].fixed for name, day in days_changed(before, staff))
            short += bool(gaps)
            both_shifts += any(len(on) > 1 for person in staff.values() for on in person.fixed.values())
        self.assertGreater(min(over_max, moved_others, short, short_nights, both_shifts), 20)

    def test_everyone_else_is_covered_as_well_as_they_could_be(self):
        # Bigger random cafes. Each fixed shift must be kept, and the rota
        # must still cover as much as any rota keeping them could: that is
        # worked out separately, by swapping each fixed shift for a stand-in
        # who can only work that shift.
        roles = ["barista", "kitchen", "floor"]
        dice = random.Random(14)
        fixed_shifts = short_weeks = short_nights = both_shifts = 0
        for attempt in range(150):
            shifts = ["early", "late"][: dice.randint(1, 2)]
            needs = {}
            for day in WEEK:
                for shift in shifts:
                    need = {role: dice.randint(0, 2) for role in dice.sample(roles, dice.randint(1, 3))}
                    if dice.random() < 0.2:
                        need[None] = dice.randint(0, 2)
                    needs[day, shift] = need
            staff = {}
            for n in range(dice.randint(2, 10)):
                off = {(day, shift) for day in WEEK for shift in shifts if dice.random() < 0.25}
                person = staff[f"P{n}"] = rota.Person(
                    f"P{n}", dice.sample(roles, dice.randint(0, 3)), dice.randint(0, 6), off)
            before = {name: rota.Person(name, person.roles, person.max_shifts, person.off)
                      for name, person in staff.items()}
            # Minding who opens after a close must never cost a covered shift.
            nights = rota.short_nights_of(dict.fromkeys(shifts), WEEK) if attempt % 2 else None
            rota.make_rota(needs, before, random.Random(attempt), nights=nights)
            stand_ins = {}
            for person in staff.values():
                for day in dice.sample(WEEK, dice.randint(0, 3) * (dice.random() < 0.4)):
                    # One shift of the day, or a quarter of the time every shift of it.
                    for shift in shifts if dice.random() < 0.25 else [dice.choice(shifts)]:
                        job = dice.choice(person.roles) if person.roles and dice.random() < 0.4 else None
                        there = [[other.fixed[day][shift]] if other.fixed[day][shift] else other.roles
                                 for other in staff.values() if shift in other.fixed.get(day, {})]
                        if rota.room_for(there + [[job] if job else person.roles], needs[day, shift]):
                            person.fixed.setdefault(day, {})[shift] = job
                            stand_ins[f"{person.name} on {day} {shift}"] = rota.Person(
                                f"{person.name} on {day} {shift}", [job] if job else person.roles, 1,
                                {time for time in needs if time != (day, shift)})
                            fixed_shifts += 1
                            both_shifts += len(person.fixed[day]) > 1
                staying = sum(slot.day not in person.fixed for slot in before[person.name].slots)
                fixed_count = sum(len(on) for on in person.fixed.values())
                stand_ins[person.name] = rota.Person(
                    person.name, person.roles, max(person.max_shifts - fixed_count, staying),
                    person.off | {(day, shift) for day in person.fixed for shift in shifts})
            wanted = sum(count for need in needs.values() for count in need.values())
            best = most_coverable(needs, stand_ins)
            gaps = rota.make_rota(needs, staff, random.Random(attempt), nights=nights)
            check_rules(self, needs, staff, gaps)
            self.assertEqual(wanted - len(gaps), best, f"attempt {attempt}")
            if not any(person.fixed for person in staff.values()):
                self.assertEqual(days_changed(before, staff), set())
            short_weeks += bool(gaps)
            short_nights += bool(rota.short_nights_in(staff, nights))
        self.assertGreater(fixed_shifts, 100)
        self.assertGreater(both_shifts, 15)
        self.assertGreater(short_weeks, 40)
        self.assertGreater(short_nights, 10)


class GivenOut(unittest.TestCase):
    def given_out(self, text, seed):
        _, needs, staff, short_first = read_all(text)
        rota.make_rota(needs, staff, random.Random(seed), short_first)
        return staff

    def later(self, text, before, seed):
        """The rota for a week that was given out as `before`, with the file now saying `text`."""
        shifts, needs, staff, short_first = read_all(text)
        gaps = rota.make_rota(needs, staff, random.Random(seed), short_first, cells_of(before))
        check_rules(self, needs, staff, gaps)
        return staff, gaps

    def test_what_was_given_out_is_kept_in_a_folder_beside_the_cafe_file(self):
        shifts, needs, staff = read("""
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1 floor, 1
            tue close: 1 floor
            [staff]
            Ann Lee: floor
            Bo: floor, max 1
            Cy: floor, max 0
        """)
        rota.make_rota(needs, staff, random.Random(1))
        with tempfile.TemporaryDirectory() as folder:
            kept_in = rota.given_out_file(os.path.join(folder, "cafe.txt"), WEEK)
            self.assertEqual(str(kept_in), os.path.join(folder, "given-out", "cafe-2026-12-07.txt"))
            self.assertIsNone(rota.read_given_out(kept_in, WEEK))
            self.assertEqual(os.listdir(folder), [])
            rota.write_given_out(kept_in, WEEK, shifts, staff)
            self.assertEqual(rota.read_given_out(kept_in, WEEK),
                             {name: days for name, days in cells_of(staff).items() if days})
            self.assertEqual(len(rota.read_given_out(kept_in, WEEK)), 2)
            with open(kept_in, encoding="utf-8") as file:
                self.assertIn("# The rota given out for Mon 7 Dec to Sun 13 Dec 2026.", file.read())

            # It can be edited by hand. Other weeks' dates are ignored.
            kept_in.write_text("Ann Lee: 2026-12-07 Open Floor, 2026-12-14 open  # she swapped\nBo:\n"
                               "\nCy: 2026-12-08 close\n", encoding="utf-8")
            self.assertEqual(rota.read_given_out(kept_in, WEEK),
                             {"Ann Lee": {MON: {"open": "floor"}}, "Bo": {}, "Cy": {TUE: {"close": None}}})
            for mistake in ("Ann Lee 2026-12-07 open\n", "Ann Lee: monday open\n",
                            "Ann Lee: 2026-12-07\n", "Ann Lee: 2026-12-07 open floor bar\n"):
                kept_in.write_text("Bo: 2026-12-07 open\n" + mistake, encoding="utf-8")
                with self.assertRaises(rota.Problem) as caught:
                    rota.read_given_out(kept_in, WEEK)
                self.assertIn("cafe-2026-12-07.txt, line 2: expected 'name: date shift job, ...'",
                              str(caught.exception))

    def test_ones_kept_beside_the_cafe_file_are_moved_into_the_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            def write(name, text):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as file:
                    file.write(text)

            def files():
                return sorted(os.path.relpath(os.path.join(where, name), folder)
                              for where, _, names in os.walk(folder) for name in names)

            cafe = os.path.join(folder, "cafe.txt")
            others = ["cafe.txt", "cafe-given-out-notes.txt", "other-given-out-2026-12-07.txt", "rota.html"]
            for name in others:
                write(name, "")
            self.assertEqual(rota.move_into_folder(cafe), [])
            self.assertEqual(files(), sorted(others))  # and no empty folder is made

            write("cafe-given-out-2026-12-07.txt", "Ann: 2026-12-07 open\n")
            write("cafe-given-out-2026-11-30.txt", "Bo: 2026-12-06 close\n")
            self.assertEqual(rota.move_into_folder(cafe),
                             ["Moved cafe-given-out-2026-11-30.txt to given-out/cafe-2026-11-30.txt",
                              "Moved cafe-given-out-2026-12-07.txt to given-out/cafe-2026-12-07.txt"])
            kept = [os.path.join("given-out", "cafe-2026-11-30.txt"), os.path.join("given-out", "cafe-2026-12-07.txt")]
            self.assertEqual(files(), sorted(others + kept))
            self.assertEqual(rota.read_given_out(rota.given_out_file(cafe, WEEK), WEEK), {"Ann": {MON: {"open": None}}})
            self.assertEqual(rota.move_into_folder(cafe), [])

            # One for a week that has one in the folder already is not put in its place.
            write("cafe-given-out-2026-12-07.txt", "Cy: 2026-12-07 open\n")
            told, = rota.move_into_folder(cafe)
            self.assertIn("Not using cafe-given-out-2026-12-07.txt: given-out/cafe-2026-12-07.txt is the one", told)
            self.assertEqual(files(), sorted(others + kept + ["cafe-given-out-2026-12-07.txt"]))
            self.assertEqual(rota.read_given_out(rota.given_out_file(cafe, WEEK), WEEK), {"Ann": {MON: {"open": None}}})

    def test_a_week_that_was_given_out_stays_as_it_was(self):
        # Ann can do one job of the two each day, so every day is short and
        # which job it is short of was down to that week's shuffle.
        short = """
            [shifts]
            open: 7-12
            [needs]
            mon-wed open: 1 floor, 1 barista
            [staff]
            Ann: floor barista, max 3
        """
        with open(EXAMPLE, encoding="utf-8") as file:
            example = file.read()
        jobs = set()
        for text in (short, example, FixedShifts.CAFE + "[fixed shifts]\nBo: 2026-12-07 close\n"):
            for seed in range(12):
                before = self.given_out(text, seed)
                if text is short:
                    jobs.update(slot.role for slot in before["Ann"].slots)
                for other_shuffle in (seed, seed + 1, 99):
                    staff, gaps = self.later(text, before, other_shuffle)
                    self.assertEqual(days_changed(before, staff), set())
                    self.assertEqual([len(person.slots) for person in staff.values()],
                                     [len(person.slots) for person in before.values()])
        self.assertEqual(jobs, {"floor", "barista"})

    def test_time_off_after_it_was_given_out_changes_only_that_shift(self):
        text = """
            [shifts]
            open: 7-12
            [needs]
            mon-fri open: 1
            [staff]
            Ann: , max 3
            Bo: , max 3
            Cy: , max 1
        """
        more_from_nothing = 0
        for seed in range(30):
            before = self.given_out(text, seed)
            away = next(name for name, person in before.items() if slot_days(person) & {WED})
            now = text + f"[time off]\n{away}: 2026-12-09\n"
            staff, gaps = self.later(now, before, seed)
            self.assertEqual(gaps, {})
            changed = days_changed(before, staff)
            self.assertEqual({day for _, day in changed}, {WED})
            self.assertEqual(len(changed), 2)
            # Without the rota given out to go on, the week is worked out again from nothing.
            more_from_nothing += len(days_changed(before, self.given_out(now, seed))) > 2
        self.assertGreater(more_from_nothing, 5)

    def test_a_raised_max_after_it_was_given_out_only_fills_a_gap(self):
        for seed in range(30):
            before = self.given_out(FixedShifts.CAFE, seed)
            staff, gaps = self.later(FixedShifts.CAFE.replace("Ann: floor, max 1", "Ann: floor, max 2"),
                                     before, seed)
            (name, day), = days_changed(before, staff)
            self.assertEqual((name, len(staff["Ann"].slots), len(gaps)), ("Ann", 2, 2))

    def test_someone_given_an_extra_shift_keeps_it(self):
        # Fixing Bo on Monday made it a third shift, over Bo's max. Now Ann
        # could do Tuesday, which would put Bo back on two, but the rota has
        # gone out and nobody asked.
        text = """
            [shifts]
            open: 7-12
            [needs]
            mon-wed open: 1
            [staff]
            Ann: , max 1, off tue-wed
            Bo: , max 2
            [fixed shifts]
            Bo: 2026-12-07 open
        """
        now = text.replace("off tue-wed", "off wed")
        for seed in range(20):
            before = self.given_out(text, seed)
            self.assertEqual([len(person.slots) for person in before.values()], [0, 3])
            staff, gaps = self.later(now, before, seed)
            self.assertEqual(days_changed(before, staff), set())

    def test_a_shift_fixed_after_it_was_given_out_costs_them_none_of_their_others(self):
        # Lucy can't do her Saturday close after all, so Hana, who has the
        # open, is fixed on both. That is one over Hana's max, and Lucy is
        # now free to take Hana's Wednesday, but both have been told their
        # weeks: Wednesday stays Hana's.
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            wed open: 1 barista
            sat open: 1 barista
            sat close: 1 barista
            [staff]
            Hana: barista, max 2
            Lucy: barista, max 1
            [time off]
            Lucy: 2026-12-12
            [fixed shifts]
            Hana: 2026-12-12 open, 2026-12-12 close
        """
        given_out = {"Hana": {WED: {"open": "barista"}, SAT: {"open": "barista"}},
                     "Lucy": {SAT: {"close": "barista"}}}
        for seed in range(10):
            shifts, needs, staff, short_first = read_all(text)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first, given_out)
            check_rules(self, needs, staff, gaps)
            self.assertEqual(gaps, {})
            self.assertEqual(cells_of(staff), {
                "Hana": {WED: {"open": "barista"}, SAT: {"open": "barista", "close": "barista"}}, "Lucy": {}})
            out = io.StringIO()
            rota.print_rota(WEEK, shifts, needs, staff, gaps, out, given_out)
            self.assertIn("\nHana is on 3 shifts, 1 over max, counting what is under [fixed shifts].\n",
                          out.getvalue())
            self.assertIn("CHANGES to the rota given out\n\n"
                          "  Hana  Sat 12  open barista   ->  open barista + close barista\n"
                          "  Lucy  Sat 12  close barista  ->  off\n\n", out.getvalue())

    def test_a_fixed_close_swaps_their_open_the_next_morning_before_it_takes_it_away(self):
        # Hana had the Saturday and Sunday opens and is now fixed on the
        # Saturday close as well. Two ways keep her from opening on Sunday
        # after it, each changing two people's Sunday: Pat, on the Sunday
        # close, swaps with her, or Nia, who has no shift, takes the open.
        # She swaps: the shift she was fixed on doesn't cost her the Sunday.
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            sat-sun open: 1
            sat-sun close: 1
            [staff]
            Hana: , max 2
            Pat: , max 1, off sat
            Nia: , max 1, off sat
            [fixed shifts]
            Hana: 2026-12-12 open, 2026-12-12 close
        """
        given_out = {"Hana": {SAT: {"open": None}, SUN: {"open": None}}, "Pat": {SUN: {"close": None}}}
        for seed in range(20):
            for names in (["Hana", "Pat", "Nia"], ["Nia", "Pat", "Hana"]):
                shifts, needs, staff, short_first = read_all(text)
                staff = {name: staff[name] for name in names}
                nights = rota.short_nights_of(shifts, WEEK)
                gaps = rota.make_rota(needs, staff, random.Random(seed), short_first, given_out, nights)
                check_rules(self, needs, staff, gaps)
                self.assertEqual(gaps, {})
                self.assertEqual(cells_of(staff), {
                    "Hana": {SAT: {"open": None, "close": None}, SUN: {"close": None}},
                    "Pat": {SUN: {"open": None}}, "Nia": {}})
                self.assertEqual(rota.short_nights_in(staff, nights), [])

    def test_someone_fixed_who_has_to_lose_a_shift_is_first_to_the_one_that_comes_free(self):
        # Cy closed on Monday and is now fixed on Tuesday's open, so Monday's
        # close goes to Ann, who had that open. Di is fixed on Wednesday's
        # open in place of the close, which Ann or Cy could take: it is Cy's,
        # who then has as many shifts as before besides the fixed one.
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon close: 1 barista
            tue open: 1 barista
            wed open: 1 floor
            wed close: 1 floor
            [staff]
            Ann: floor barista, max 2
            Bo: floor, max 3, off mon-tue, off wed close
            Cy: barista floor, max 2, off tue open
            Di: floor barista, max 2, off wed open
            [fixed shifts]
            Cy: 2026-12-08 open barista
            Di: 2026-12-09 open
        """
        given_out = {"Ann": {TUE: {"open": "barista"}}, "Bo": {WED: {"open": "floor"}},
                     "Cy": {MON: {"close": "barista"}}, "Di": {WED: {"close": "floor"}}}
        for seed in range(20):
            shifts, needs, staff, short_first = read_all(text)
            nights = rota.short_nights_of(shifts, WEEK)
            gaps = rota.make_rota(needs, staff, random.Random(seed), short_first, given_out, nights)
            check_rules(self, needs, staff, gaps)
            self.assertEqual(gaps, {})
            self.assertEqual(cells_of(staff), {
                "Ann": {MON: {"close": "barista"}}, "Bo": {},
                "Cy": {TUE: {"open": "barista"}, WED: {"close": "floor"}}, "Di": {WED: {"open": "floor"}}})

    def test_someone_can_be_fixed_on_both_shifts_of_a_day_after_it_was_given_out(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            sat open: 1 barista
            sat close: 2 barista
            sun open: 1 barista
            [staff]
            Hana: barista, max 2
            Lucy: barista, max 1, off sat open, off sun
            Mo: barista, max 1, off sat open, off sun
            [time off]
            Lucy: 2026-12-12
        """
        both = "[fixed shifts]\nHana: 2026-12-12 open, 2026-12-12 close\n"
        given_out = {"Hana": {SAT: {"open": "barista"}, SUN: {"open": "barista"}},
                     "Lucy": {SAT: {"close": "barista"}}, "Mo": {SAT: {"close": "barista"}}}

        def later(text, given_out):
            shifts, needs, staff, short_first = read_all(text)
            nights = rota.short_nights_of(shifts, WEEK)
            gaps = rota.make_rota(needs, staff, random.Random(1), short_first, given_out, nights)
            check_rules(self, needs, staff, gaps)
            out = io.StringIO()
            rota.print_rota(WEEK, shifts, needs, staff, gaps, out, given_out, nights)
            return shifts, staff, gaps, out.getvalue()

        # Lucy can't do Saturday after all, and nobody who is free that day does the job.
        shifts, staff, gaps, printed = later(text, given_out)
        self.assertEqual(len(gaps), 1)
        self.assertIn("Ask:  Only Hana, as well as their other shift that day: list both shifts", printed)

        # Hana will do both. It is one more shift than her max and a close
        # before her Sunday open, which nobody else can take.
        shifts, staff, gaps, printed = later(text + both, given_out)
        self.assertEqual(gaps, {})
        self.assertEqual(cells_of(staff), {
            "Hana": {SAT: {"open": "barista", "close": "barista"}, SUN: {"open": "barista"}},
            "Lucy": {}, "Mo": {SAT: {"close": "barista"}}})
        self.assertIn("  Hana  Sat 12  open barista   ->  open barista + close barista\n"
                      "  Lucy  Sat 12  close barista  ->  off\n\n", printed)
        self.assertIn("\nHana is on 3 shifts, 1 over max, counting what is under [fixed shifts].\n", printed)
        self.assertIn("\nHana: Sat 12 close then Sun 13 open. No other way covers the week as well.\n", printed)

        # Given out like that, it is remembered like that.
        with tempfile.TemporaryDirectory() as folder:
            kept_in = rota.given_out_file(os.path.join(folder, "cafe.txt"), WEEK)
            rota.write_given_out(kept_in, WEEK, shifts, staff)
            self.assertIn("\nHana: 2026-12-12 open barista, 2026-12-12 close barista, 2026-12-13 open barista\n",
                          kept_in.read_text(encoding="utf-8"))
            given_out = rota.read_given_out(kept_in, WEEK)
        self.assertEqual(given_out, {name: days for name, days in cells_of(staff).items() if days})
        before = staff
        shifts, staff, gaps, printed = later(text + both, given_out)
        self.assertEqual((gaps, days_changed(before, staff)), ({}, set()))
        self.assertIn("\nNo changes to the rota given out.\n", printed)
        self.assertIn("\nHana: Sat 12 close then Sun 13 open. That is how the rota was given out.\n", printed)

        # Someone new who could take her Sunday doesn't: it went out as hers,
        # one over her max and the morning after a close.
        with_nia = text.replace("[time off]", "Nia: barista, max 1, off sat\n[time off]") + both
        self.assertNotEqual(with_nia, text + both)
        shifts, staff, gaps, printed = later(with_nia, given_out)
        self.assertEqual((gaps, staff["Nia"].slots), ({}, []))
        self.assertIn("\nNo changes to the rota given out.\n", printed)

        # Take the lines out again and she is back to one shift that day.
        shifts, staff, gaps, printed = later(text, given_out)
        self.assertEqual(len(gaps), 1)
        self.assertEqual(len(cells_of(staff)["Hana"][SAT]), 1)
        self.assertIn("  Hana  Sat 12  open barista + close barista  ->  ", printed)

    def test_changes_are_listed_under_the_rota(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1 floor
            tue close: 1
            [staff]
            Ann: floor, max 1, off tue
            Barnaby: floor, max 2, off mon
            Cy: floor, max 1
        """
        before = {"Ann": {MON: {"open": "floor"}}, "Barnaby": {TUE: {"close": None}}, "Cy": {}}

        def printed(text, given_out):
            shifts, needs, staff, short_first = read_all(text)
            gaps = rota.make_rota(needs, staff, random.Random(1), short_first, given_out)
            out = io.StringIO()
            rota.print_rota(WEEK, shifts, needs, staff, gaps, out, given_out)
            return out.getvalue()

        self.assertNotIn("given out", printed(text, None))
        self.assertIn("\nNo changes to the rota given out.\n", printed(text, before))
        gone = dict(before, Zed={WED: {"open": "floor"}})  # Zed has since left
        self.assertIn("\n".join([
            "CHANGES to the rota given out",
            "",
            "  Ann      Mon 7  open floor  ->  off",
            "  Barnaby  Tue 8  close       ->  off",
            "  Cy       Mon 7  off         ->  open floor",
            "  Cy       Tue 8  off         ->  close",
            "  Zed      Wed 9  open floor  ->  off",
            "",
            "  Nobody else's week is different. Once you have told these people, run again",
            "  with --given-out so that later changes start from this rota.",
            "",
        ]), printed(text.replace("Cy: floor, max 1", "Cy: floor, max 2")
                    + "[time off]\nAnn: 2026-12-07\nBarnaby: 2026-12-08\n", gone))

    def test_no_rota_fitting_the_file_now_is_better_covered_or_changes_less(self):
        # Small random cafes, given out, then changed in random ways: time
        # off, a max up or down, a shift needing more or fewer, someone
        # fixed or no longer fixed, someone gone. Every possible rota for the
        # changed file is tried; none may beat the one worked out, by
        # keep_what_we_can's order.
        roles = ["barista", "floor", None]
        dice = random.Random(8)
        kept_everyone = moved_someone = short = new_short_nights = old_short_nights = 0
        moved_to_avoid_one = both_shifts = had_both_shifts = lost_both_shifts = 0
        for attempt in range(600):
            def few(needs):
                return 2 <= sum(count for need in needs.values() for count in need.values()) <= 7

            needs = {}
            while not few(needs):
                needs = {(day, shift): {dice.choice(roles): dice.randint(1, 2)}
                         for day in WEEK[:3] for shift in ("early", "late") if dice.random() < 0.6}
            short_first = [({(day, "late") for day in WEEK[:3]}, None)] * dice.randint(0, 1)
            before = {}
            for n in range(dice.randint(2, 4)):
                off = {time for time in needs if dice.random() < 0.2}
                before[f"P{n}"] = rota.Person(f"P{n}", dice.sample(roles[:2], dice.randint(1, 2)),
                                              dice.randint(1, 3), off)
            # A third of the time it went out before anyone minded a late then
            # an early, so it may have some, which are to stay. A third it
            # went out after, and a third nobody minds at all.
            nights = rota.ShortNights("late", "early", MON, set(dice.sample(list(before), 1)))
            minded = dice.choice(["never", "since", "always"])
            # A quarter of the time someone was fixed on both shifts of a day when it went out.
            person = dice.choice(list(before.values()))
            for day in WEEK[:3] if dice.random() < 0.25 else ():
                if all(time in needs and rota.room_for([person.roles], needs[time])
                       for time in ((day, "early"), (day, "late"))):
                    person.fixed[day] = {"early": None, "late": None}
                    break
            rota.make_rota(needs, before, random.Random(attempt), short_first,
                           nights=nights if minded == "always" else None)
            nights = None if minded == "never" else nights

            staff = {name: rota.Person(name, person.roles, person.max_shifts, set(person.off),
                                       fixed={day: dict(on) for day, on in person.fixed.items()})
                     for name, person in before.items()}
            for _ in range(dice.randint(1, 3)):
                person = dice.choice(list(staff.values()))
                (day, shift), = dice.sample(list(needs), 1)
                what = dice.choice(["off", "max", "need", "fix", "unfix", "gone"])
                if what == "off":
                    person.off.add((day, shift))
                elif what == "max":
                    person.max_shifts = max(0, person.max_shifts + dice.choice([-1, 1]))
                elif what == "need":
                    (role, count), = needs[day, shift].items()
                    changed = {**needs, (day, shift): {role: max(0, count + dice.choice([-1, 1]))}}
                    if few(changed) and not any(shift in other.fixed.get(day, {}) for other in staff.values()):
                        needs = changed
                elif what == "fix":  # half the time on both shifts of the day, where both need someone
                    for shift in sorted({shift, *(["early", "late"] if dice.random() < 0.5 else [])}):
                        there = [other.roles for other in staff.values() if shift in other.fixed.get(day, {})]
                        if (shift not in person.fixed.get(day, {}) and (day, shift) in needs
                                and (day, shift) not in person.off
                                and rota.room_for(there + [person.roles], needs[day, shift])):
                            person.fixed.setdefault(day, {})[shift] = None
                elif what == "unfix":
                    person.fixed.clear()
                elif len(staff) > 1 and not person.fixed:
                    del staff[person.name]
            had = cells_of(before)
            gaps = rota.make_rota(needs, staff, random.Random(attempt + 1000), short_first, had, nights)
            check_rules(self, needs, staff, gaps)
            got, best = how_good_and_how_good_it_could_be(needs, staff, short_first, had, True, nights)
            self.assertEqual(got, best, f"attempt {attempt}")
            self.assertFalse(nights and nights.cut_short)
            kept_everyone += got[2] == 0
            moved_someone += got[2] < -1
            short += bool(gaps)
            new_short_nights += got[1] < 0
            old_short_nights += how_many_short_nights(by_person_and_day(cells_of(staff)), nights) > -got[1]
            both_shifts += any(len(on) > 1 for person in staff.values() for on in person.fixed.values())
            had_both = {(name, day) for name, days in had.items() for day, on in days.items() if len(on) > 1}
            had_both_shifts += bool(had_both)
            lost_both_shifts += any(name in staff and day not in staff[name].fixed for name, day in had_both)
            if nights:  # what the best would be if nobody minded: did keeping a new one out move anyone?
                unminded = how_good_and_how_good_it_could_be(needs, staff, short_first, had, True)[1]
                moved_to_avoid_one += got[1] == 0 and got[2:] < unminded[2:]
        self.assertGreater(min(kept_everyone, moved_someone, short, old_short_nights), 25)
        self.assertGreater(new_short_nights, 15)
        self.assertGreater(moved_to_avoid_one, 2)
        self.assertGreater(min(both_shifts, had_both_shifts), 15)
        self.assertGreater(lost_both_shifts, 5)


class OpeningAfterClosing(unittest.TestCase):
    NIGHTS = dict(close="close", open="open", monday=MON, already=set())

    def rota(self, text, seed, given_out=None, minded=True, already=()):
        shifts, needs, staff, short_first = read_all(text)
        nights = rota.ShortNights(**dict(self.NIGHTS, already=set(already))) if minded else None
        gaps = rota.make_rota(needs, staff, random.Random(seed), short_first, given_out, nights)
        check_rules(self, needs, staff, gaps)
        out = io.StringIO()
        rota.print_rota(WEEK, shifts, needs, staff, gaps, out, given_out, nights)
        short_nights = [(person.name, day) for person, day in rota.short_nights_in(staff, nights or
                                                                                  rota.ShortNights(**self.NIGHTS))]
        return staff, gaps, short_nights, out.getvalue()

    def test_the_first_and_last_shifts_listed_are_the_open_and_the_close(self):
        shifts = {"early": "7-12", "mid": "10-3", "late": "12-5"}
        self.assertEqual(rota.short_nights_of(shifts, WEEK),
                         rota.ShortNights(close="late", open="early", monday=MON, already=set()))
        self.assertIsNone(rota.short_nights_of({"day": "9-5"}, WEEK))
        # Whoever closed on the Sunday of the week given out before has had a late night too.
        sunday = MON - timedelta(days=1)
        before = {"Ann": {sunday: {"late": "floor"}}, "Bo": {sunday: {"early": None}},
                  "Cy": {sunday - timedelta(days=1): {"late": None}}, "Di": {}}
        self.assertEqual(rota.short_nights_of(shifts, WEEK, before).already, {"Ann"})

    # Plenty of people for a shift each way every weekday.
    EASY = """
        [shifts]
        open: 7-12
        close: 12-5
        [needs]
        mon-fri open: 1
        mon-fri close: 1
        [staff]
        Ann: , max 4
        Bo: , max 4
        Cy: , max 4
    """

    def test_nobody_does_when_the_week_can_be_covered_without(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            example = file.read().replace("early", "open").replace("late", "close")
        for text in (self.EASY, example):
            would_have = 0
            for seed in range(20):
                staff, gaps, short_nights, printed = self.rota(text, seed)
                self.assertEqual((gaps, short_nights), ({}, []))
                self.assertNotIn("No other way", printed)
                would_have += bool(self.rota(text, seed, minded=False)[2])
                if text is self.EASY:  # and the shifts are still shared as evenly as before
                    self.assertEqual(sorted(len(person.slots) for person in staff.values()), [3, 3, 4])
            self.assertGreater(would_have, 15)

    def test_someone_does_when_there_is_no_other_way_to_cover_it(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon close: 1
            tue open: 1
            [staff]
            Ann: , max 2
            Bo: , max 1, off tue
        """
        for seed in range(20):
            # Bo can take the Monday, so Ann needn't do both.
            staff, gaps, short_nights, printed = self.rota(text, seed)
            self.assertEqual((gaps, short_nights), ({}, []))
            self.assertEqual([slot_days(person) for person in staff.values()], [{TUE}, {MON}])
            # Bo can't, so Ann does, and the rota says why.
            staff, gaps, short_nights, printed = self.rota(text.replace("off tue", "off mon-tue"), seed)
            self.assertEqual((gaps, short_nights), ({}, [("Ann", MON)]))
            self.assertIn("\nAnn: Mon 7 close then Tue 8 open. No other way covers the week as well.\n",
                          printed)

    def test_a_close_on_the_sunday_before_counts(self):
        text = """
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1
            mon close: 1
            [staff]
            Ann: , max 1
            Bo: , max 1
        """
        for seed in range(20):
            staff, gaps, short_nights, printed = self.rota(text, seed, already=["Ann"])
            self.assertEqual((gaps, short_nights), ({}, []))
            self.assertEqual([slot.shift for slot in staff["Ann"].slots], ["close"])
            staff, gaps, short_nights, printed = self.rota(text, seed, already=["Ann", "Bo"])
            self.assertEqual(gaps, {})
            self.assertEqual(len(short_nights), 1)
            self.assertIn(": Sun 6 close then Mon 7 open. No other way covers the week as well.\n", printed)

    def test_a_fixed_close_moves_their_open_the_next_morning_to_someone_else(self):
        was_open = 0
        for seed in range(30):
            before, _, _, _ = self.rota(self.EASY, seed)
            for name in before:
                if TUE in slot_days(before[name]) and MON not in slot_days(before[name]):
                    break
            fixed = self.EASY + f"[fixed shifts]\n{name}: 2026-12-07 close\n"
            staff, gaps, short_nights, printed = self.rota(fixed, seed)
            self.assertEqual((gaps, short_nights), ({}, []))
            on = {slot.day: slot.shift for slot in staff[name].slots}
            self.assertEqual((on[MON], on.get(TUE) == "open"), ("close", False))
            was_open += {slot.day: slot.shift for slot in before[name].slots}[TUE] == "open"
            # Fixing both makes it their choice, and the rota still says so.
            staff, gaps, short_nights, printed = self.rota(fixed + f"{name}: 2026-12-08 open\n", seed)
            self.assertEqual((gaps, short_nights), ({}, [(name, MON)]))
            self.assertIn(f"\n{name}: Mon 7 close then Tue 8 open. No other way", printed)
        self.assertGreater(was_open, 5)

    def test_a_rota_given_out_keeps_the_ones_it_has(self):
        most = 0
        for seed in range(30):
            before, _, was_short, _ = self.rota(self.EASY, seed, minded=False)
            staff, gaps, short_nights, printed = self.rota(self.EASY, seed, cells_of(before))
            self.assertEqual((gaps, short_nights), ({}, was_short))
            self.assertEqual(days_changed(before, staff), set())
            self.assertIn("\nNo changes to the rota given out.\n", printed)
            self.assertNotIn("No other way", printed)
            for name, day in was_short:
                self.assertIn(f"\n{name}: {day:%a} {day.day} close then {day + timedelta(days=1):%a} "
                              f"{day.day + 1} open. That is how the rota was given out.\n", printed)
            most = max(most, len(was_short))
        self.assertGreater(most, 1)

    # Given out with Cy closing on Thursday and opening on Friday.
    GIVEN_OUT = {"Ann": {MON: {"close": None}},
                 "Bo": {MON: {"open": None}, TUE: {"close": None}},
                 "Cy": {TUE: {"open": None}, THU: {"close": None}, FRI: {"open": None}}}
    AS_GIVEN_OUT = """
        [shifts]
        open: 7-12
        close: 12-5
        [needs]
        mon-tue open: 1
        mon-tue close: 1
        thu close: 1
        fri open: 1
        [staff]
        Ann: , max 3
        Bo: , max 3
        Cy: , max 3
    """

    def shifts_after(self, text, already=()):
        staff, gaps, short_nights, printed = self.rota(text, 1, self.GIVEN_OUT, already=already)
        self.assertEqual(gaps, {})
        on = {name: {f"{slot.day:%a}": slot.shift for slot in person.slots} for name, person in staff.items()}
        return on, short_nights, " ".join(printed.split())

    def test_a_change_to_a_rota_given_out_adds_no_new_one(self):
        on, short_nights, printed = self.shifts_after(self.AS_GIVEN_OUT)
        self.assertEqual(short_nights, [("Cy", THU)])
        self.assertIn("No changes to the rota given out.", printed)

        # Cy can't open on Tuesday after all. Ann is free to, and that would
        # move nobody else, but she closes on Monday: so Bo opens and Ann
        # takes Bo's close. Cy's Thursday and Friday are none of its business.
        cy_off = self.AS_GIVEN_OUT.replace("Cy: , max 3", "Cy: , max 3, off tue")
        on, short_nights, printed = self.shifts_after(cy_off)
        self.assertEqual(on, {"Ann": {"Mon": "close", "Tue": "close"}, "Bo": {"Mon": "open", "Tue": "open"},
                              "Cy": {"Thu": "close", "Fri": "open"}})
        self.assertEqual(short_nights, [("Cy", THU)])
        self.assertIn("Cy: Thu 10 close then Fri 11 open. That is how the rota was given out.", printed)
        self.assertNotIn("No other way", printed)

    def test_a_change_to_a_rota_given_out_adds_one_if_there_is_no_other_way_to_cover_it(self):
        text = (self.AS_GIVEN_OUT.replace("Cy: , max 3", "Cy: , max 3, off mon-tue")
                .replace("Bo: , max 3", "Bo: , max 3, off tue open")
                .replace("Ann: , max 3", "Ann: , max 3, off mon open"))
        on, short_nights, printed = self.shifts_after(text)
        self.assertEqual(on, {"Ann": {"Mon": "close", "Tue": "open"}, "Bo": {"Mon": "open", "Tue": "close"},
                              "Cy": {"Thu": "close", "Fri": "open"}})
        self.assertEqual(short_nights, [("Ann", MON), ("Cy", THU)])
        self.assertIn("Ann: Mon 7 close then Tue 8 open. No other way covers the week as well.", printed)
        self.assertIn("Cy: Thu 10 close then Fri 11 open. That is how the rota was given out.", printed)

    def test_a_monday_open_given_out_after_a_sunday_close_is_kept_too(self):
        # Bo closed last Sunday and was given this Monday's open all the same.
        on, short_nights, printed = self.shifts_after(self.AS_GIVEN_OUT, already=["Bo"])
        self.assertEqual(short_nights, [("Bo", MON - timedelta(days=1)), ("Cy", THU)])
        self.assertIn("Bo: Sun 6 close then Mon 7 open. That is how the rota was given out.", printed)
        self.assertIn("No changes to the rota given out.", printed)
        # Ann closed it as well, and isn't moved onto the open in Bo's place or anyone else's.
        late = self.AS_GIVEN_OUT.replace("Bo: , max 3", "Bo: , max 3, off mon").replace("Cy: , max 3", "Cy: , max 4")
        on, short_nights, printed = self.shifts_after(late, already=["Ann", "Bo"])
        self.assertEqual((on["Ann"], on["Cy"]["Mon"]), ({"Mon": "close"}, "open"))
        self.assertEqual(short_nights, [("Cy", THU)])

    def test_never_more_than_there_have_to_be(self):
        # Small random cafes worked out from nothing, each tried every
        # possible way: none covers the week as well with fewer short nights.
        roles = ["barista", "floor", None]
        dice = random.Random(3)
        some = none = 0
        for attempt in range(300):
            needs = {}
            while not 3 <= sum(count for need in needs.values() for count in need.values()) <= 7:
                needs = {(day, shift): {dice.choice(roles): dice.randint(1, 2)}
                         for day in WEEK[:3] for shift in ("open", "close") if dice.random() < 0.7}
            short_first = [({(day, "close") for day in WEEK[:3]}, None)] * dice.randint(0, 1)
            staff = {}
            for n in range(dice.randint(2, 3)):
                off = {time for time in needs if dice.random() < 0.15}
                staff[f"P{n}"] = rota.Person(f"P{n}", dice.sample(roles[:2], dice.randint(1, 2)),
                                             dice.randint(1, 3), off)
            nights = rota.ShortNights(**dict(self.NIGHTS, already=set(dice.sample(list(staff), 1))))
            gaps = rota.make_rota(needs, staff, random.Random(attempt), short_first, nights=nights)
            check_rules(self, needs, staff, gaps)
            got, best = how_good_and_how_good_it_could_be(needs, staff, short_first, {}, False, nights)
            self.assertEqual(got[:2], best[:2], f"attempt {attempt}")
            self.assertFalse(nights.cut_short)
            some += got[1] < 0
            none += got[1] == 0
        self.assertGreater(min(some, none), 40)

    def test_says_so_if_it_had_to_stop_looking(self):
        text = self.AS_GIVEN_OUT.replace("Cy: , max 3", "Cy: , max 3, off tue")
        self.addCleanup(setattr, rota, "SEARCH_LIMIT", rota.SEARCH_LIMIT)
        rota.SEARCH_LIMIT = 0
        on, short_nights, printed = self.shifts_after(text)
        self.assertEqual(short_nights, [("Ann", MON), ("Cy", THU)])
        self.assertIn("Ann: Mon 7 close then Tue 8 open. No way round it was found, "
                      "but there wasn't time to try them all.", printed)
        self.assertIn("Cy: Thu 10 close then Fri 11 open. That is how the rota was given out.", printed)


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

    def test_someone_on_two_shifts_in_a_day_has_a_line_for_each_in_that_cell(self):
        page, staff = self.sheet("""
            [shifts]
            open: 7-12
            close: 12-5
            [needs]
            mon open: 1 floor
            mon close: 1
            tue open: 1 floor
            [staff]
            Ann: floor, max 3
            Bo: floor, max 0
            [fixed shifts]
            Ann: 2026-12-07 close, 2026-12-07 open
        """)
        Tags(page)
        tags = Tags(page.split('<div class="by-day">')[0] + "</body></html>")
        self.assertEqual([tags.count["td", "parts"], tags.count["div", "part s0"], tags.count["div", "part s1"]],
                         [1, 1, 1])
        self.assertEqual([tags.count["td", "s0"], tags.count["td", "s1"], tags.count["td", None]], [1, 0, 12])
        self.assertIn('<tr><th>Ann</th><td class="parts"><div class="part s0"><b>open</b> floor</div>'
                      '<div class="part s1"><b>close</b></div></td><td class="s0">', page)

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
                for gap_lines, most in ((0, 1), (3, 1), (0, 2), (3, 3)):
                    staff = {f"{word}{n}": rota.Person(f"{word}{n}", [word]) for n in range(count)}
                    # The first of them is on `most` shifts on the Monday.
                    staff[f"{word}0"].slots = [rota.Slot(MON, word, word, n) for n in range(most)]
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
                    # a cell with a line for each of several shifts fits too, the shift and job side by side
                    lines = max(most, 2)
                    self.assertLess(lines * size["part_height"] + (lines - 1) * 0.25, size["row_height"])
                    self.assertLessEqual(size["part_size"] * 1.2, size["part_height"])
                    self.assertLess((2 * len(word) + 2) * rota.LETTER * size["part_size"] + 2, day_width)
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

    def test_fixed_shifts_go_into_the_rota_that_was_printed_without_them(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            text = file.read()
        with tempfile.TemporaryDirectory() as folder:
            cafe = os.path.join(folder, "cafe.txt")

            def printed(extra, hashseed):
                with open(cafe, "w", encoding="utf-8") as file:
                    file.write(text + extra)
                result = subprocess.run(
                    [sys.executable, os.path.join(HERE, "rota.py"), cafe, "--week", "2026-12-07"],
                    capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": hashseed})
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.splitlines()

            before = printed("", "1")
            after = printed("[fixed shifts]\nHamza: 2026-12-10 late\n", "1")
            self.assertEqual(after, printed("[fixed shifts]\nHamza: 2026-12-10 late\n", "2"))
        # It is a fourth shift for Hamza, who keeps his other three. That line aside,
        # the two print the same but for his row and that of whoever had the shift.
        over = "Hamza is on 4 shifts, 1 over max, counting what is under [fixed shifts]."
        self.assertNotIn(over, before)
        after.remove(over)
        thursday = next(n for n, line in enumerate(after) if line.startswith("Thu 10"))
        self.assertNotIn("Hamza", before[thursday + 1])
        self.assertIn("Hamza", after[thursday + 1])
        self.assertEqual(len(before), len(after))
        self.assertLessEqual(sum(a != b for a, b in zip(before, after)), 5)

    def test_given_out_remembers_the_rota_and_later_runs_start_from_it(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            text = file.read()
        with tempfile.TemporaryDirectory() as folder, tempfile.TemporaryDirectory() as elsewhere:
            cafe = os.path.join(folder, "cafe.txt")

            def run(*args):
                return subprocess.run(
                    [sys.executable, os.path.join(HERE, "rota.py"), cafe, "--week", "2026-12-07", *args],
                    capture_output=True, text=True, cwd=elsewhere)

            with open(cafe, "w", encoding="utf-8") as file:
                file.write(text)
            plain = run()
            self.assertEqual(os.listdir(folder), ["cafe.txt"])
            given_out = run("--given-out")
            self.assertEqual(sorted(os.listdir(folder)), ["cafe.txt", "given-out"])
            self.assertEqual(os.listdir(os.path.join(folder, "given-out")), ["cafe-2026-12-07.txt"])
            self.assertEqual(os.listdir(elsewhere), [])
            self.assertEqual(given_out.stdout, plain.stdout)
            self.assertIn("Remembered as given out, in given-out/cafe-2026-12-07.txt", given_out.stderr)
            self.assertEqual(run().stdout, plain.stdout + "\nNo changes to the rota given out.\n")
            self.assertEqual(run("--variant", "2").stdout, run().stdout)

            # One saved beside the cafe file, as they used to be, is moved into the folder and used.
            os.rename(os.path.join(folder, "given-out", "cafe-2026-12-07.txt"),
                      os.path.join(folder, "cafe-given-out-2026-12-07.txt"))
            os.rmdir(os.path.join(folder, "given-out"))
            moved = run()
            self.assertEqual(moved.stdout, plain.stdout + "\nNo changes to the rota given out.\n")
            self.assertEqual(moved.stderr, "Moved cafe-given-out-2026-12-07.txt to given-out/cafe-2026-12-07.txt\n")
            self.assertEqual(sorted(os.listdir(folder)), ["cafe.txt", "given-out"])
            self.assertEqual(run().stderr, "")

            # Hamza was on the Monday late. Now he can't do it.
            with open(cafe, "w", encoding="utf-8") as file:
                file.write(text + "[time off]\nHamza: 2026-12-07\n")
            later = run()
            self.assertEqual(later.returncode, 0, later.stderr)
            changes = later.stdout.split("CHANGES to the rota given out\n\n")[1].split("\n\n")[0]
            self.assertEqual([line.endswith("->  off") for line in changes.splitlines()
                              if line.startswith("  Hamza  Mon 7  ")], [True])
            self.assertLessEqual(len(changes.splitlines()), 4)
            self.assertEqual(run().stdout, later.stdout)  # looking doesn't give it out again
            self.assertEqual(run("--given-out").stdout, later.stdout)
            self.assertTrue(run().stdout.endswith("\nNo changes to the rota given out.\n"))

            # Another week is none the wiser.
            other = subprocess.run([sys.executable, os.path.join(HERE, "rota.py"), cafe, "--week", "2026-12-14"],
                                   capture_output=True, text=True, cwd=elsewhere)
            self.assertNotIn("given out", other.stdout)

    def test_nobody_opens_after_closing_even_from_one_week_into_the_next(self):
        with open(EXAMPLE, encoding="utf-8") as file:
            text = file.read()
        with tempfile.TemporaryDirectory() as folder:
            cafe = os.path.join(folder, "cafe.txt")
            with open(cafe, "w", encoding="utf-8") as file:
                file.write(text)

            def who_is_on(*args):
                """For each shift of the week in turn, the names on it."""
                result = subprocess.run([sys.executable, os.path.join(HERE, "rota.py"), cafe, *args],
                                        capture_output=True, text=True, cwd=folder)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("No other way", result.stdout)
                lines = result.stdout.split("BY DAY\n")[1].splitlines()
                return [set(line.replace(",", " ").split()) - {"early", "late"}
                        for line in lines if " early " in line or " late " in line]

            for monday in ("2026-12-07", "2026-12-14", "2026-12-21"):
                week = who_is_on("--week", monday)
                self.assertEqual(len(week), 14)
                for late, early in zip(week[1::2], week[2::2]):
                    self.assertEqual(late & early, set(), monday)

            # Femi is on the late on Sunday 13th. Left to itself the next week
            # starts with Femi on the early, but not once the 13th's has gone out.
            monday_early = who_is_on("--week", "2026-12-14")[0]
            sunday_late = who_is_on("--week", "2026-12-07", "--given-out")[-1]
            self.assertEqual(sunday_late & monday_early, {"Femi"})
            self.assertEqual(sunday_late & who_is_on("--week", "2026-12-14")[0], set())

    def test_bad_file_gives_a_plain_message(self):
        result = subprocess.run([sys.executable, os.path.join(HERE, "rota.py"), "no-such-file.txt"],
                                capture_output=True, text=True, cwd=HERE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rota: can't read no-such-file.txt", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
