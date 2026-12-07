#!/usr/bin/env python3
"""Work out a week's cafe rota from a text file and print it.

    python3 rota.py                     next week, read from cafe.txt
    python3 rota.py other.txt           read a different file
    python3 rota.py --week 2026-12-21   the week that date falls in
    python3 rota.py --variant 2         a different arrangement of the same week
    python3 rota.py --sheet             also write rota.html to print for the wall
    python3 rota.py --given-out         remember this rota as the one people have

The rules:
  * every shift gets the people it needs, each doing a job they can do
  * nobody works when they are off, twice in one day, or more than their max
    (except where [fixed shifts] puts them, which may be on two shifts of a day)
  * nobody opens the morning after they closed, unless the week can't be
    covered as well any other way
  * anyone listed under [fixed shifts] is on that shift, and it changes as
    little as possible of the rota the week would otherwise have had
  * shifts are shared out so everyone gets a similar fraction of their max
  * if there aren't enough people, the shifts and jobs listed under
    [if short] go short first, then the shifts that need the fewest people,
    and the gaps are spread out rather than piled onto one shift

The same file and week always give the same rota. Different weeks are
shuffled differently, so the same people don't get the same days every week.

Once a week's rota is remembered as given out, the rota for that week is no
longer worked out from nothing: it is the one given out, changed as little
as the file now needs. Anyone it has opening the morning after they closed
stays on both: only a change that would add another is steered away from it.

It prints the rota with a row for each person, then the same week by day
with who is on each shift. If a shift can't be covered, that is followed by
why each gap is a gap and whose extra shift would cover it.
"""

import argparse
import difflib
import html
import math
import random
import string
import sys
import textwrap
from collections import Counter, deque, namedtuple
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

DEFAULT_FILE = "cafe.txt"
SHEET_FILE = "rota.html"
GIVEN_OUT_FOLDER = "given-out"  # beside the cafe file
DEFAULT_MAX_SHIFTS = 5  # for staff whose line has no "max"
SEARCH_LIMIT = 3000  # see keep_what_we_can
DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SECTIONS = ["shifts", "needs", "staff", "time off", "fixed shifts", "if short"]

# One person needed on one shift. `role` is None when anyone will do;
# `number` tells apart two people needed for the same job on the same shift.
Slot = namedtuple("Slot", "day shift role number")


@dataclass
class ShortNights:
    """What a short night is: a close, then the open of the next morning."""
    close: str  # the last shift of the day
    open: str  # the first
    monday: date  # the first day of the week
    already: set  # the names of those who closed the day before it
    # Set by make_rota if it had to stop before trying every way of avoiding them.
    cut_short: bool = False


@dataclass
class Person:
    name: str
    roles: list
    max_shifts: int = DEFAULT_MAX_SHIFTS
    off: set = field(default_factory=set)  # (date, shift) pairs they can't work
    slots: list = field(default_factory=list)  # what the rota gives them
    # The most slots they may hold while the rota is being worked out. It is
    # their max, except for moments when make_rota is trying something.
    limit: int = 0
    # {date: {shift: job, or None for any of theirs}} they have been put on by
    # hand, whatever their days off and max say. Only this can put someone
    # on more than one shift in a day.
    fixed: dict = field(default_factory=dict)


class Problem(Exception):
    """Something in the cafe file that needs fixing."""


# ---------------------------------------------------------------- dates

def next_monday(today):
    return today + timedelta(days=7 - today.weekday())


def week_containing(day):
    monday = day - timedelta(days=day.weekday())
    return [monday + timedelta(days=n) for n in range(7)]


def short(day):
    return f"{day:%a} {day.day}"


def dates_of(week):
    first, last = week[0], week[-1]
    return f"{short(first)} {first:%b} to {short(last)} {last:%b %Y}"


# ---------------------------------------------------------------- reading the file

def read_cafe_file(path, week):
    """Return (shifts, needs, staff, short_first) for the given week.

    shifts: {shift name: hours as written}, in file order
    needs:  {(date, shift name): {role or None: how many}}
    staff:  {name: Person}, in file order
    short_first: [(set of (date, shift name), role or None for any)], the
            [if short] lines in file order
    """
    lines = split_into_sections(path)
    shifts, needs, staff, short_first = {}, {}, {}, []
    role_first_needed = {}  # role -> line number, for error messages
    jobs_named = set()  # every job [needs] mentions, whatever the week
    listed_on = {}  # staff name -> line number
    away = {}  # (staff name, date, shift) -> line number of their [time off]
    fixed_on = {}  # (staff name, date, shift) -> line number of their fixed shift

    def for_each_line(section, handle):
        for number, key, rest in lines[section]:
            try:
                handle(number, key, rest)
            except Problem as problem:
                raise Problem(f"{path}, line {number}: {problem}") from None

    def shift_line(number, key, rest):
        shifts[key.lower()] = rest

    def needs_line(number, key, rest):
        *day_words, shift = words_of(key)
        if shift not in shifts:
            raise Problem(f"'{shift}' is not one of the [shifts]")
        if not day_words:
            raise Problem(f"say which days need this, e.g. 'mon-fri {shift}: ...'")
        wanted = {}
        for part in rest.split(","):
            count, *role = part.lower().split() or [""]
            if len(role) > 1:
                raise Problem(f"expected a number and one job, like '2 floor', not '{part.strip()}'")
            role = role[0] if role else None
            wanted[role] = wanted.get(role, 0) + whole_number(count)
            if role:
                jobs_named.add(role)
                if wanted[role]:
                    role_first_needed.setdefault(role, number)
        for word in day_words:
            for day in days_meant(word, week):
                needs[day, shift] = wanted  # a later line replaces an earlier one

    def staff_line(number, key, rest):
        if key in staff:
            raise Problem(f"{key} is listed twice")
        roles, *extras = rest.split(",")
        person = staff[key] = Person(key, roles.lower().split())
        listed_on[key] = number
        for extra in extras:
            first, _, others = extra.strip().partition(" ")
            if first.lower() == "max":
                person.max_shifts = whole_number(others)
            elif first.lower() == "off":
                person.off |= off_times(others, week, shifts)
            else:
                raise Problem(f"expected 'max 4' or 'off mon', not '{extra.strip()}'")

    def time_off_line(number, key, rest):
        if key not in staff:
            raise Problem(f"nobody called '{key}' in [staff]")
        for part in rest.split(","):
            times = off_times(part, week, shifts)
            staff[key].off |= times
            away.update({(key, day, shift): number for day, shift in times})

    def fixed_line(number, key, rest):
        if key not in staff:
            raise Problem(f"nobody called '{key}' in [staff]")
        person = staff[key]
        example = f"'{week[0]} {next(iter(shifts))}'"
        for part in rest.split(","):
            words = words_of(part)
            at = next((n for n, word in enumerate(words) if word in shifts), None)
            if at is None or len(words) > at + 2:
                raise Problem(f"expected a date, a shift and perhaps a job, like {example}, "
                              f"not '{part.strip()}'")
            day_words, shift, job = words[:at], words[at], (words[at + 1:] or [None])[0]
            if not day_words:
                raise Problem(f"say which date, like {example}")
            if job and job not in person.roles:
                raise Problem(f"{key} doesn't do '{job}'")
            for word in day_words:
                days = dates_meant(word, week)
                if days is None:
                    raise Problem(f"'{word}' is not a date. A fixed shift is a one-off, "
                                  f"so give its date, like {example}")
                for day in days:
                    fix(number, person, day, shift, job)

    def fix(number, person, day, shift, job):
        name, when = person.name, f"{short(day)} {shift}"
        if (name, day, shift) in away:
            raise Problem(f"{name} is away on {when} (line {away[name, day, shift]})")
        if shift in person.fixed.get(day, {}):
            raise Problem(f"{name} is already fixed on {when} (line {fixed_on[name, day, shift]})")
        wanted = {role: count for role, count in needs.get((day, shift), {}).items() if count}
        asks_for = ", ".join(f"{count} {role}" if role else str(count)
                             for role, count in wanted.items())
        if not wanted:
            raise Problem(f"nobody is needed on {when}")
        could_do = [job] if job else person.roles
        if not room_for([could_do], wanted):
            raise Problem(f"{when} needs {asks_for}, "
                          + (f"so no {job}" if job else f"none of which {name} does"))
        others = [other for other in staff.values() if shift in other.fixed.get(day, {})]
        if not room_for([[other.fixed[day][shift]] if other.fixed[day][shift] else other.roles
                         for other in others] + [could_do], wanted):
            together = " and ".join(other.name for other in others)
            raise Problem(f"{when} needs {asks_for}, which leaves no place for {name} "
                          f"as well as {together}, who {'is' if len(others) == 1 else 'are'} "
                          "fixed on it too")
        person.fixed.setdefault(day, {})[shift] = job
        fixed_on[name, day, shift] = number

    def if_short_line(number, key, rest):
        example = " ".join(["mon-fri", next(iter(shifts)), *sorted(jobs_named)[:1]])
        if rest:
            raise Problem(f"no colon here, just days, a shift and a job, like '{example}'")
        words = words_of(key)
        role = words.pop() if words and words[-1] in jobs_named else None
        try:
            if any(word in shifts for word in words[:-1]):  # something follows the shift
                raise Problem(f"'{words[-1]}' is not one of the jobs in [needs]")
            if words or not role:
                times = off_times(" ".join(words), week, shifts)
            else:  # only a job: that job on any shift
                times = {(day, shift) for day in week for shift in shifts}
        except Problem as problem:
            raise Problem(f"{problem}. A line here is days, then a shift, then a job, like "
                          f"'{example}'; any of the three can be left out") from None
        short_first.append((times, role))

    for_each_line("shifts", shift_line)
    for_each_line("needs", needs_line)
    for_each_line("staff", staff_line)
    for_each_line("time off", time_off_line)
    for_each_line("fixed shifts", fixed_line)
    for_each_line("if short", if_short_line)

    for section, found in [("shifts", shifts), ("needs", needs), ("staff", staff)]:
        if not found:
            raise Problem(f"{path}: nothing under [{section}]")

    # Jobs that [needs] and [staff] don't agree on are almost always misspelt.
    # A misspelt staff job would otherwise just leave that person with no
    # shifts. Staff jobs aren't checked when [needs] only gives head counts.
    nobody_does = {role: number for role, number in role_first_needed.items()
                   if not any(role in person.roles for person in staff.values())}
    known = sorted(jobs_named)
    for person in staff.values():
        for role in person.roles:
            if known and role not in known:
                where = f"{path}, line {listed_on[person.name]}: {person.name} does '{role}'"
                close = difflib.get_close_matches(role, known, 1)
                if close and close[0] in nobody_does:
                    raise Problem(f"{where}, but line {nobody_does[close[0]]} asks for "
                                  f"'{close[0]}', which nobody does. One of them is misspelt.")
                hint = f"Did you mean '{close[0]}'?" if close else f"The jobs there are: {', '.join(known)}."
                raise Problem(f"{where}, but nothing in [needs] asks for that. {hint}")
    staff_jobs = sorted({role for person in staff.values() for role in person.roles})
    for role, number in nobody_does.items():
        close = difflib.get_close_matches(role, staff_jobs, 1)
        hint = f". Did you mean '{close[0]}'?" if close else ""
        raise Problem(f"{path}, line {number}: nobody in [staff] can do '{role}'{hint}")
    return shifts, needs, staff, short_first


def split_into_sections(path):
    """Return {section: [(line number, text before the colon, text after it)]}."""
    lines = {section: [] for section in SECTIONS}
    section = None
    try:
        file = open(path, encoding="utf-8")
    except OSError as error:
        raise Problem(f"can't read {path}: {error.strerror}") from None
    with file:
        for number, line in enumerate(file, 1):
            line = line.split("#")[0].strip()
            if not line:
                continue
            if line.startswith("["):
                section = line.strip("[] ").lower()
                if section not in lines:
                    known = ", ".join(f"[{name}]" for name in SECTIONS)
                    raise Problem(f"{path}, line {number}: [{section}] should be one of {known}")
            elif section is None:
                raise Problem(f"{path}, line {number}: this comes before any [section] heading")
            elif section == "if short" and ":" not in line:
                lines[section].append((number, line, ""))
            elif ":" not in line:
                raise Problem(f"{path}, line {number}: expected 'something: something'")
            else:
                key, _, rest = line.partition(":")
                lines[section].append((number, key.strip(), rest.strip()))
    return lines


def words_of(text):
    """Lower-case words, with '2026-12-24 to 2026-12-28' joined into one word."""
    return " ".join(text.lower().split()).replace(" to ", "..").split()


def whole_number(text):
    if not text.strip().isdecimal():
        raise Problem(f"expected a number, not '{text.strip()}'")
    return int(text)


def dates_meant(word, week):
    """The dates in this week covered by a date or 'date..date'; None if the word is neither."""
    first, _, last = word.partition("..")
    try:
        start, end = date.fromisoformat(first), date.fromisoformat(last or first)
    except ValueError:
        return None
    return [day for day in week if start <= day <= end]


def days_meant(word, week):
    """The dates in this week covered by 'mon', 'sat-sun', a date, or 'date..date'."""
    days = dates_meant(word, week)
    if days is not None:
        return days
    first, _, last = word.partition("-")
    numbers = []
    for name in (first, last or first):
        matches = [n for n, full in enumerate(DAY_NAMES) if len(name) >= 3 and full.startswith(name)]
        if not matches:
            raise Problem(
                f"'{word}' is not a day; use mon, sat-sun, 2026-12-24 or 2026-12-24 to 2026-12-28"
            )
        numbers.append(matches[0])
    start, end = numbers
    return [week[(start + n) % 7] for n in range((end - start) % 7 + 1)]


def off_times(text, week, shifts):
    """Turn 'mon tue', 'mon-fri open' or '2026-12-24 to 2026-12-28' into (date, shift) pairs."""
    words = words_of(text)
    only_shift = words.pop() if words and words[-1] in shifts else None
    if not words and not only_shift:
        raise Problem(f"say which days, e.g. 'mon' or 'mon-fri {next(iter(shifts))}'")
    days = [day for word in words for day in days_meant(word, week)] if words else week
    return {(day, shift) for day in days for shift in ([only_shift] if only_shift else shifts)}


def room_for(people, wanted):
    """Whether a shift wanting {job or None: how many} has a place for all these people at once.

    Each of `people` is the list of jobs that person could be given there.
    """
    if not people:
        return True
    jobs, *others = people
    return any(count and (role is None or role in jobs)
               and room_for(others, {**wanted, role: count - 1})
               for role, count in wanted.items())


# ---------------------------------------------------------------- the rota given out

def given_out_file(cafe_file, week):
    """Where a week's given-out rota is kept: in a folder beside the cafe file, named after it and the Monday."""
    cafe_file = Path(cafe_file)
    return cafe_file.with_name(GIVEN_OUT_FOLDER) / f"{cafe_file.stem}-{week[0]}.txt"


def move_into_folder(cafe_file):
    """Move given-out rotas from beside the cafe file, where they used to be kept, into the folder.

    Returns a line to tell the user for each one found. One whose week
    already has a file in the folder is left where it is.
    """
    cafe_file = Path(cafe_file)
    start = f"{cafe_file.stem}-given-out-"
    told = []
    for old in sorted(cafe_file.parent.glob("*.txt")):
        try:
            monday = date.fromisoformat(old.stem[len(start):]) if old.name.startswith(start) else None
        except ValueError:
            monday = None
        if monday is None or not old.is_file():
            continue
        new = given_out_file(cafe_file, [monday])
        if new.exists():
            told.append(f"Not using {old.name}: {GIVEN_OUT_FOLDER}/{new.name} is the one for that week. "
                        "Delete whichever is not what went out.")
            continue
        try:
            new.parent.mkdir(exist_ok=True)
            old.rename(new)
        except OSError as error:
            raise Problem(f"can't move {old.name} into the {GIVEN_OUT_FOLDER} folder: {error.strerror}") from None
        told.append(f"Moved {old.name} to {GIVEN_OUT_FOLDER}/{new.name}")
    return told


def read_given_out(path, week):
    """Return {name: {date: {shift: job or None}}}, or None if this week's rota hasn't been given out."""
    try:
        file = open(path, encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Problem(f"can't read {path}: {error.strerror}") from None
    given_out = {}
    with file:
        for number, line in enumerate(file, 1):
            name, colon, rest = line.split("#")[0].strip().partition(":")
            if not name.strip():
                continue
            days = given_out.setdefault(name.strip(), {})
            for part in rest.split(","):
                words = part.lower().split()
                try:
                    day = date.fromisoformat(words[0]) if 2 <= len(words) <= 3 else None
                except ValueError:
                    day = None
                if not colon or (words and not day):
                    raise Problem(f"{path}, line {number}: expected 'name: date shift job, ...', "
                                  f"like 'Ann: {week[0]} open floor'")
                if day in week:
                    days.setdefault(day, {})[words[1]] = words[2] if len(words) == 3 else None
    return given_out


def write_given_out(path, week, shifts, staff):
    lines = [f"# The rota given out for {dates_of(week)}.",
             "# While this file is here, that week's rota is this one, changed as little",
             "# as the cafe file needs. To work the week out from nothing, delete it.",
             "# If what people were told differs from this, edit it to match."]
    for person in staff.values():
        theirs = ", ".join(" ".join(filter(None, [str(slot.day), slot.shift, slot.role]))
                           for day in week for slot in slots_on(day, person, shifts))
        if theirs:
            lines.append(f"{person.name}: {theirs}")
    try:
        Path(path).parent.mkdir(exist_ok=True)
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as error:
        raise Problem(f"can't save {path}: {error.strerror}") from None


def changes_since(given_out, week, staff):
    """[(name, date, what they had, what they have now)] for each day that differs.

    What they had or have is {shift: job}, which is empty for a day off.
    """
    changes = []
    now = had_by(staff.values())
    for name in list(staff) + [name for name in given_out if name not in staff]:
        had, has = given_out.get(name, {}), now.get(name, {})
        changes += [(name, day, had.get(day, {}), has.get(day, {}))
                    for day in week if had.get(day, {}) != has.get(day, {})]
    return changes


# ---------------------------------------------------------------- working out the rota

def make_rota(needs, staff, shuffle, short_first=(), given_out=None, nights=None):
    """Fill each person's .slots and return the gaps.

    The gaps are {slot nobody could cover: the people whose doing one shift
    over their max would get it covered}. `short_first` says where gaps
    should go if there have to be some: see how_much_each_matters.

    `given_out` is the rota people already have for this week, if there is
    one, as {name: {date: {shift: job}}}. Then the rota is that one, changed
    as little as possible to fit the needs and staff as they are now.
    Otherwise it is worked out from nothing, and any fixed shifts are put
    into it, again changing as little as possible. See keep_what_we_can.

    `nights` is a ShortNights if nobody should open the morning after they
    closed. That gives way only to covering the week as well as it can be.
    A rota given out is left with the short nights it has: only new ones
    are kept out of it.
    """
    people = [person for person in staff.values() if person.max_shifts > 0]
    shuffle.shuffle(people)
    slots = [
        Slot(day, shift, role, number)
        for (day, shift), wanted in needs.items()
        for role, count in wanted.items()
        for number in range(count)
    ]
    shuffle.shuffle(slots)
    before = given_out
    already_short = short_in(given_out, slots) if given_out is not None else ()
    matters = how_much_each_matters(slots, short_first, already_short)
    slots.sort(key=matters.get, reverse=True)  # slots that tie stay in their shuffled order
    if before is None and any(person.fixed for person in staff.values()):
        unfixed = [replace(person, fixed={}, slots=[]) for person in people]
        share_out(unfixed, slots, matters, nights)
        before = had_by(unfixed)
    if before is None:
        share_out(people, slots, matters, nights)
    else:
        only_fixed = [person for person in staff.values() if person.fixed and person not in people]
        keep_what_we_can(people + only_fixed, slots, matters, before, nights,
                         short_nights_given_out(given_out, nights))
        for person in people:
            person.limit = max(person.max_shifts, len(person.slots))
    can_do = {slot: [person for person in people if can_work(person, slot)] for slot in slots}
    taken = {slot for person in staff.values() for slot in person.slots}
    return {gap: extra_shift_would_cover(gap, people, can_do) for gap in slots if gap not in taken}


def short_nights_of(shifts, week, given_out_before=None):
    """The ShortNights for a week, or None if there is only one shift a day.

    The first shift listed is taken to be the first of the day and the last
    the last. `given_out_before` is the rota given out for the week before,
    if there was one: whoever closed its Sunday shouldn't open this Monday.
    """
    if len(shifts) < 2:
        return None
    first, *_, last = shifts
    sunday = week[0] - timedelta(days=1)
    already = {name for name, days in (given_out_before or {}).items() if last in days.get(sunday, {})}
    return ShortNights(last, first, week[0], already)


def had_by(people):
    """A rota as {name: {date: {shift: job}}}."""
    rota = {}
    for person in people:
        days = rota[person.name] = {}
        for slot in person.slots:
            days.setdefault(slot.day, {})[slot.shift] = slot.role
    return rota


def short_night(person, slot, nights, without=None):
    """Whether taking this slot would have them open the morning after closing.

    `without` is a slot of theirs to leave out, because they'd be giving it up.
    """
    if nights is None:
        return False
    if slot.shift == nights.open:
        if slot.day == nights.monday and person.name in nights.already:
            return True
        other = (slot.day - timedelta(days=1), nights.close)
    elif slot.shift == nights.close:
        other = (slot.day + timedelta(days=1), nights.open)
    else:
        return False
    return any((held.day, held.shift) == other for held in person.slots if held is not without)


def short_nights_given_out(given_out, nights):
    """{(name, the date they close before opening the next morning)} in a rota given out, if there is one."""
    if given_out is None or nights is None:
        return set()
    found = set()
    for name, days in given_out.items():
        for day, on in days.items():
            eve = day - timedelta(days=1)
            if nights.open in on and (nights.close in days.get(eve, {})
                                      or (day == nights.monday and name in nights.already)):
                found.add((name, eve))
    return found


def short_nights_in(staff, nights):
    """[(person, the date they close before opening the next morning)], in staff and date order."""
    if nights is None:
        return []
    return [(person, slot.day - timedelta(days=1))
            for person in staff.values() for slot in sorted(person.slots)
            if slot.shift == nights.open and short_night(person, slot, nights)]


def can_work(person, slot):
    if slot.role is not None and slot.role not in person.roles:
        return False
    if slot.day in person.fixed:  # that day they can only be where they were put
        on = person.fixed[slot.day]
        return slot.shift in on and (on[slot.shift] is None or slot.role in (None, on[slot.shift]))
    return (slot.day, slot.shift) not in person.off


def short_in(given_out, slots):
    """The slots nobody was on in the rota given out."""
    on = Counter((day, shift, role) for days in given_out.values()
                 for day, shifts in days.items() for shift, role in shifts.items())
    return {slot for slot in slots if slot.number >= on[slot.day, slot.shift, slot.role]}


def how_much_each_matters(slots, short_first, already_short=()):
    """{slot: a score, higher the more it matters that the slot is covered}.

    A slot is only left as a gap when it can't be filled without emptying one
    that matters as much or more, so any gaps are among the slots that matter
    least. From the lowest score, that is from first to go short:

      1. slots matching the earliest [if short] line, then the next line,
         and so on, then the slots matching none of them
      2. within those, the shifts that need the fewest people that day
      3. within those, one slot from each shift before a second from any of
         them, and on each shift a job with two people before a job with one

    Which of a shift's slots it gives up first is otherwise down to the order
    they come in, which is shuffled. The slots in `already_short` come ahead
    of that: where a rota that has been given out is short, it stays short
    there, not somewhere else on the same shift.
    """
    same_shift = {}
    for slot in slots:
        same_shift.setdefault((slot.day, slot.shift), []).append(slot)
    turn = {}  # 0 for the slot its shift would give up first, 1 for the next, ...
    for shift_slots in same_shift.values():
        in_turn = sorted(shift_slots, key=lambda slot: (slot not in already_short, -slot.number))
        for n, slot in enumerate(in_turn):
            turn[slot] = n

    def give_up(slot):
        time = (slot.day, slot.shift)
        line = next((n for n, (times, role) in enumerate(short_first)
                     if time in times and role in (None, slot.role)), len(short_first))
        return (line, len(same_shift[time]), turn[slot])

    return {slot: give_up(slot) for slot in slots}


def share_out(people, slots, matters, nights=None):
    """Give the slots out from nothing, those that matter most first, then share them fairly.

    In between, short nights are taken out wherever the week can be covered
    as well without them, and the sharing out doesn't bring any back.
    """
    for person in people:
        person.limit = person.max_shifts
    can_do = {slot: [person for person in people if can_work(person, slot)] for slot in slots}
    for slot in slots:
        place(slot, can_do, set(), nights) or place(slot, can_do, set())
    if short_nights_in({person.name: person for person in people}, nights):
        keep_what_we_can(people, slots, matters, had_by(people), nights)
    even_out(people, can_do, nights)


def busyness(person):
    return len(person.slots) / person.max_shifts


def free_for(person, slot):
    return len(person.slots) < person.limit and all(held.day != slot.day for held in person.slots)


def in_the_way(person, slot):
    """The slots a person who isn't free for this one could give up to take it (any one would do).

    A fixed shift is only given up for another place on that same shift.
    """
    return ([held for held in person.slots if held.day == slot.day
             and (held.shift == slot.shift or slot.day not in person.fixed)]
            or [held for held in person.slots if held.day not in person.fixed])


def place(slot, can_do, tried, nights=None):
    """Give the slot to someone, reshuffling other people's slots if that's what it takes.

    Reshuffling means: someone who could do this slot hands one of theirs to
    somebody else, who may in turn hand one on, and so on. Following every
    such chain is what guarantees a gap is only reported when no arrangement
    could fill it. `tried` stops the chain going round in circles.

    Given `nights`, nobody is handed a slot that would make a short night for them.
    """
    tried.add(slot)
    choices = sorted(can_do[slot], key=busyness)
    for person in choices:
        if free_for(person, slot) and not short_night(person, slot, nights):
            person.slots.append(slot)
            return True
    for person in choices:
        for other in in_the_way(person, slot):
            if other in tried or short_night(person, slot, nights, without=other):
                continue
            person.slots.remove(other)
            person.slots.append(slot)
            if place(other, can_do, tried, nights):
                return True
            person.slots.remove(slot)
            person.slots.append(other)
    return False


def even_out(people, can_do, nights=None):
    """Move shifts between people until nobody's share can be made fairer.

    Fair means everyone working as near as possible to the same fraction of
    their max. A shift moves only when that makes the week fairer, or leaves
    it as fair and favours whoever is earlier in this week's shuffle, so it
    always finishes. That tie-break is what changes, week to week, who gets
    the odd shift more or less.

    Given `nights`, no move may make a short night for anyone, so the week
    is as fair as it can be made without one.
    """
    luck = {person.name: -n for n, person in enumerate(people)}
    moved = True
    while moved:
        moved = False
        for giver in people:
            for taker in people:
                # Unfairness is measured as the sum of everyone's shifts
                # squared over their max; this is how much one move lowers it.
                gain = ((2 * len(giver.slots) - 1) * taker.max_shifts
                        - (2 * len(taker.slots) + 1) * giver.max_shifts)
                if (giver is not taker and len(taker.slots) < taker.max_shifts
                        and (gain > 0 or gain == 0 and luck[taker.name] > luck[giver.name])
                        and move_a_shift(giver, taker, people, can_do, nights)):
                    moved = True


def move_a_shift(giver, taker, people, can_do, nights=None):
    """Leave the giver with one shift fewer and the taker with one more; say whether it could be done.

    The taker need not be able to do any of the giver's shifts: others may
    each take one and hand one on in between, ending with the same number.
    """
    for person in people:
        person.limit = len(person.slots)
    giver.limit -= 1
    taker.limit += 1
    done = False
    for slot in list(giver.slots):
        giver.slots.remove(slot)
        done = place(slot, can_do, set(), nights)
        if done:
            break
        giver.slots.append(slot)
    for person in people:
        person.limit = person.max_shifts
    return done


def extra_shift_would_cover(gap, people, can_do):
    """The people who would get this gap covered by working one shift over their max.

    Not only those who could do the gap itself: someone's extra shift
    elsewhere can free a colleague to do it.
    """
    helpers = []
    for person in people:
        before = [list(other.slots) for other in people]
        person.limit += 1
        if place(gap, can_do, set()):
            helpers.append(person)
        person.limit -= 1
        for other, slots in zip(people, before):
            other.slots = slots
    return helpers


def keep_what_we_can(people, slots, matters, before, nights=None, left_alone=()):
    """Give everyone their .slots, changing the rota `before` as little as possible.

    `before` is {name: {date: {shift: job}}}: the rota given out, or else
    the one worked out as if nothing were fixed. The new rota is, in this
    order:

      1. within today's rules: everyone on their fixed shifts, nobody on a
         shift they are now off for or on a job that is no longer needed
      2. covered as well as it can then be, by the same measure as ever:
         no slot is a gap that could be filled without emptying one that
         matters as much or more
      3. with as few short nights as possible, if `nights` says what one is.
         Those in `left_alone`, as (name, date of the close), don't count:
         they are the ones in a rota given out, which is not changed to be
         rid of them
      4. of all the rotas like that, the one where the fewest days change
         for anybody: a day counts as changed if they work a different
         shift or job on it, or work it instead of being off, or the other
         way round. On a day someone is fixed on two shifts, each of the
         two counts
      5. if that still leaves a choice, with people's numbers of shifts as
         near as possible to what they were, so that someone who loses a
         shift is the one to pick up a shift that comes free. For someone
         with a fixed shift that number is their fixed shifts and as many
         others as they had, so that they are the last to lose one

    Nobody goes over their max except someone with a fixed shift, who may
    have that and as many others as they had: a fixed shift doesn't cost
    them one of the shifts they were on, even if somebody else could take
    it and bring them back to their max.

    Shifts are not evened out again afterwards: that would move people.

    Leaving short nights aside, this is a cheapest-flow problem. A unit
    flows from START through a person, one of their days and a slot to END
    when that person takes that slot. (A day they are fixed on is a day for
    each shift they are fixed on, which is how they come to work two.) Each
    thing in the list is worth more than everything below it put together:
    a fixed shift, then covering a slot (more the more the slot matters),
    then a changed day, then a shift more or fewer than someone had. The
    cheapest flow is found a unit at a time, each along the cheapest route
    left, which may undo part of an earlier one.

    A short night is two slots going to one person, which a flow can't
    price. So the cheapest flow is found without them, and if someone in it
    has a short night there are three things to try: they can't have the
    open, or they can't have the close, or the short night is allowed and
    counted. Each is the same problem again with one arc fewer or one short
    night more, so everything is tried that way, giving up on a line as soon
    as it costs more than the best rota found so far. That can take a very
    long time in a week with a great many of them, so after SEARCH_LIMIT
    tries it stops, says so in nights.cut_short, and the rota is the best of
    those tried, which may not be the best there is.
    """
    START, END = 0, 1
    arcs = [[], []]  # per node, its arcs: [to, room left, cost, where the arc back is]

    def node():
        arcs.append([])
        return len(arcs) - 1

    def arc(a, b, cost, room=1):
        arcs[a].append([b, room, cost, len(arcs[b])])
        arcs[b].append([a, 0, -cost, len(arcs[a]) - 1])

    # No more than len(slots) units flow, so each of these outweighs all the
    # ones before it. Covering a slot is worth `step` to a higher power the
    # more the slot matters.
    scores = sorted(set(matters.values()))
    step = len(slots) + 1
    shift_more_or_fewer = 1
    changed_day = 2 * len(slots) + 1
    a_short_night = changed_day * (2 * len(slots) + 1)
    worth = {score: a_short_night * step ** (n + 1) for n, score in enumerate(scores)}
    fixed_worth = a_short_night * step ** (len(scores) + 1)

    slot_nodes = {}
    for slot in slots:
        slot_nodes[slot] = node()
        arc(slot_nodes[slot], END, -worth[matters[slot]])
    taking = []  # (person, slot, where the arc is that is used up if they take it)
    for person in people:
        had = before.get(person.name, {})
        expected = sum(len(on) for on in had.values())
        most = person.max_shifts
        if person.fixed:  # they keep what they had on their other days as well, whatever their max
            expected = (sum(len(on) for on in person.fixed.values())
                        + sum(day not in person.fixed for day in had))
            most = max(most, expected)
        me = node()
        for n in range(most):  # their 1st shift, their 2nd, ...
            arc(START, me, shift_more_or_fewer if n >= expected else -shift_more_or_fewer)
        days = {}
        for slot in slots:
            if not can_work(person, slot):
                continue
            day = (slot.day, slot.shift) if slot.day in person.fixed else slot.day
            if day not in days:
                days[day] = node()
                arc(me, days[day], 0)
            had_that_day = had.get(slot.day, {})
            if slot.shift in had_that_day and had_that_day[slot.shift] == slot.role:
                cost = -changed_day
            else:
                cost = 0 if had_that_day else changed_day
            if slot.day in person.fixed:
                cost -= fixed_worth
            if (nights and (slot.day, slot.shift) == (nights.monday, nights.open)
                    and person.name in nights.already
                    and (person.name, slot.day - timedelta(days=1)) not in left_alone):
                cost += a_short_night  # they closed the night before the week starts
            arc(days[day], slot_nodes[slot], cost)
            taking.append((person, slot, days[day], len(arcs[days[day]]) - 1))

    def cheapest_way(arcs, start, end):
        """(what sending a unit from start to end costs, the arcs to send it along), cheapest there is."""
        cost, came_by = {start: 0}, {}
        waiting, is_waiting = deque([start]), {start}
        while waiting:
            a = waiting.popleft()
            is_waiting.discard(a)
            for this in arcs[a]:
                b, room, price, _ = this
                if room and (b not in cost or cost[a] + price < cost[b]):
                    cost[b], came_by[b] = cost[a] + price, (a, this)
                    if b not in is_waiting:
                        waiting.append(b)
                        is_waiting.add(b)
        way, b = [], end
        while b != start and b in came_by:
            b, this = came_by[b]
            way.append(this)
        return cost.get(end, 0), way

    def send(arcs, way):
        for this in way:
            this[1] -= 1
            arcs[this[0]][this[3]][1] += 1

    total = units = 0
    while True:
        cost, way = cheapest_way(arcs, START, END)
        if cost >= 0:
            break
        send(arcs, way)
        total += cost
        units += 1

    if nights:
        # From here on a unit taken off one slot must be able to go anywhere
        # or nowhere. These arcs let it: round from END to START to start
        # again, or back from START to END if it is better not sent at all.
        arc(END, START, 0, room=len(slots))
        send(arcs, [arcs[END][-1]] * units)
        theirs = {}  # (name, date, shift) -> where the arcs are for them taking a slot on it
        for person, slot, a, n in taking:
            theirs.setdefault((person.name, slot.day, slot.shift), []).append((a, n))

        def short_nights(arcs):
            """[(name, date of the close)] for each short night in a flow that isn't one to leave alone."""
            on = {(person.name, slot.day, slot.shift): True
                  for person, slot, a, n in taking if taken(arcs, a, n)}
            return [(name, day) for name, day, shift in on
                    if shift == nights.close and (name, day + timedelta(days=1), nights.open) in on
                    and (name, day) not in left_alone]

        def without(arcs, total, name, day, shift):
            """(a copy of a flow, what it costs) once they can't have that shift and it is the cheapest again."""
            arcs = [[list(this) for this in node] for node in arcs]
            for a, n in theirs.get((name, day, shift), []):
                this = arcs[a][n]
                back = arcs[this[0]][this[3]]
                was_taken = taken(arcs, a, n)
                this[1] = back[1] = 0
                if was_taken:  # the unit that went along it goes the cheapest other way
                    cost, way = cheapest_way(arcs, a, this[0])
                    send(arcs, way)
                    total += cost - this[2]
            return arcs, total

        best = [total + a_short_night * len(short_nights(arcs)), arcs]  # allowing every one there is
        tried = set()

        def search(arcs, total, barred, allowed):
            if total + a_short_night * len(allowed) >= best[0] or (barred, allowed) in tried:
                return
            tried.add((barred, allowed))
            left = [night for night in short_nights(arcs) if night not in allowed]
            if not left:
                best[:] = total + a_short_night * len(allowed), arcs
            elif len(tried) > SEARCH_LIMIT:
                nights.cut_short = True
            else:
                name, day = left[0]
                for bar in ((name, day + timedelta(days=1), nights.open), (name, day, nights.close)):
                    search(*without(arcs, total, *bar), barred | {bar}, allowed)
                search(arcs, total, barred, allowed | {(name, day)})

        search(arcs, total, frozenset(), frozenset())
        arcs = best[1]

    for person in people:
        person.slots = []
    for person, slot, a, n in taking:
        if taken(arcs, a, n):
            person.slots.append(slot)


def taken(arcs, a, n):
    """Whether the arc at arcs[a][n] has its unit going along it (and hasn't been taken away)."""
    b, room, _, back = arcs[a][n]
    return not room and arcs[b][back][1] == 1


# ---------------------------------------------------------------- printing

def slots_on(day, person, shifts):
    """Their slots that day, in the order the shifts come: more than one only if they were fixed on them."""
    order = list(shifts)
    return sorted((slot for slot in person.slots if slot.day == day), key=lambda slot: order.index(slot.shift))


def gaps_by_job(gaps, shifts):
    """{(day, shift, role): [gaps]} in day and shift order, so each job on a shift is listed once."""
    order = list(shifts)
    alike = {}
    for gap in sorted(gaps, key=lambda g: (g.day, order.index(g.shift), g.role or "")):
        alike.setdefault((gap.day, gap.shift, gap.role), []).append(gap)
    return alike


def by_day(week, shifts, needs, staff, gaps):
    """The week turned round: who is on each shift of each day, by job.

    Returns (jobs, rows). jobs are the columns, in the order [needs] first
    mentions them, with None for "anyone". Each row is (day, shift, [who is
    doing each job]), where who is the names, then "(1 short)" for a gap.
    """
    times = [(day, shift) for day in week for shift in shifts if sum(needs.get((day, shift), {}).values())]
    jobs = []
    for time in times:
        jobs += [role for role, count in needs[time].items() if count and role not in jobs]
    short_of = {key: len(same) for key, same in gaps_by_job(gaps, shifts).items()}
    rows = []
    for day, shift in times:
        cells = []
        for role in jobs:
            who = [person.name for person in staff.values()
                   if any(slot[:3] == (day, shift, role) for slot in person.slots)]
            if (day, shift, role) in short_of:
                who.append(f"({short_of[day, shift, role]} short)")
            cells.append(", ".join(who))
        rows.append((day, shift, cells))
    return jobs, rows


def print_rota(week, shifts, needs, staff, gaps, out=sys.stdout, given_out=None, nights=None):
    # Each cell is a list of lines: the shift, then the job if the need named one.
    headers = [""] + [short(day) for day in week] + ["Shifts"]
    rows = []
    for person in staff.values():
        cells = [[person.name]]
        for day in week:
            cells.append([line for slot in slots_on(day, person, shifts)
                          for line in [slot.shift] + ([slot.role] if slot.role else [])] or ["-"])
        cells.append([str(len(person.slots))])
        rows.append(cells)

    widths = [
        max([len(header)] + [len(line) for row in rows for line in row[column]])
        for column, header in enumerate(headers)
    ]

    def print_line(texts):
        print("  ".join(text.ljust(width) for text, width in zip(texts, widths)).rstrip(), file=out)

    print(f"ROTA  {dates_of(week)}", file=out)
    print(file=out)
    print_line(headers)
    print_line(["-" * width for width in widths])
    tall = any(len(cell) > 1 for row in rows for cell in row)
    for row in rows:
        for n in range(max(len(cell) for cell in row)):
            print_line([cell[n] if n < len(cell) else "" for cell in row])
        if tall:
            print(file=out)
    if not tall:
        print(file=out)
    print("   ".join(f"{name} = {hours}" for name, hours in shifts.items()), file=out)
    for person in staff.values():
        over = len(person.slots) - person.max_shifts
        if over > 0:
            print(textwrap.fill(f"{person.name} is on {len(person.slots)} shifts, {over} over max, "
                                "counting what is under [fixed shifts].", 78), file=out)
    left_alone = short_nights_given_out(given_out, nights)
    for person, day in short_nights_in(staff, nights):
        if (person.name, day) in left_alone:
            why = "That is how the rota was given out."
        elif nights.cut_short:
            why = "No way round it was found, but there wasn't time to try them all."
        else:
            why = "No other way covers the week as well."
        print(textwrap.fill(f"{person.name}: {short(day)} {nights.close} then "
                            f"{short(day + timedelta(days=1))} {nights.open}. {why}", 78), file=out)

    jobs, day_rows = by_day(week, shifts, needs, staff, gaps)
    table = [["", ""] + [role or "anyone" for role in jobs]]
    for n, (day, shift, cells) in enumerate(day_rows):
        new_day = n == 0 or day != day_rows[n - 1][0]
        if new_day and n:
            table.append([])
        table.append([short(day) if new_day else "", shift] + cells)
    widths = [max(len(row[column]) for row in table if row) for column in range(len(jobs) + 2)]
    print(file=out)
    print("BY DAY", file=out)
    print(file=out)
    for row in table:
        print_line(row)

    if given_out is not None:
        def said(on):
            in_order = sorted(on, key=lambda shift: list(shifts).index(shift) if shift in shifts else 0)
            return " + ".join(" ".join(filter(None, [shift, on[shift]])) for shift in in_order) or "off"

        changes = [("  " + name, short(day), said(had), "->", said(has))
                   for name, day, had, has in changes_since(given_out, week, staff)]
        print(file=out)
        if changes:
            print("CHANGES to the rota given out", file=out)
            print(file=out)
            widths = [max(len(row[column]) for row in changes) for column in range(5)]
            for row in changes:
                print_line(row)
            print(file=out)
            print(textwrap.fill(
                "Nobody else's week is different. Once you have told these people, run "
                "again with --given-out so that later changes start from this rota.", 78,
                initial_indent="  ", subsequent_indent="  "), file=out)
        else:
            print("No changes to the rota given out.", file=out)

    if gaps:
        print(file=out)
        print("NOT COVERED", file=out)
        for (day, shift, role), same in gaps_by_job(gaps, shifts).items():
            print(file=out)
            print(f"  {short(day)} {shift}: {len(same)} {role or 'more'}", file=out)
            why, ask = explain_gap(same[0], gaps[same[0]], staff)
            for label, text in (("Why:  ", why), ("Ask:  ", ask)):
                print(textwrap.fill(text, 78, initial_indent="    " + label,
                                    subsequent_indent=" " * 10), file=out)
        if any(gaps.values()):
            print(file=out)
            print(textwrap.fill(
                "Each extra shift covers one gap. If it is the gap itself they will do, "
                "list it under [fixed shifts] and run again: they are put on it and "
                "nobody else is moved. Otherwise add 1 to their max in the file and run "
                "again: their extra shift may land on any day, and other people's "
                "shifts may move to make use of it.", 78, initial_indent="  ",
                subsequent_indent="  "), file=out)


def explain_gap(gap, helpers, staff):
    """Two sentences: why nobody is on this slot, and whose extra shift would cover it."""
    able = [person for person in staff.values()
            if person.max_shifts > 0 and (gap.role is None or gap.role in person.roles)]
    off = [person for person in able
           if (gap.day, gap.shift) in person.off and gap.day not in person.fixed]
    working = [person for person in able
               if person not in off and any(held.day == gap.day for held in person.slots)]
    # Anyone left is free that day, so it can only be their max keeping them off it.
    at_max = [person for person in able if person not in off and person not in working]
    elsewhere = [person for person in staff.values() if person in helpers and person not in at_max]
    # Those on another shift that day, who could be fixed on this one as
    # well. Only said when nobody's one extra shift would cover the gap.
    as_well = [person for person in working if (gap.day, gap.shift) not in person.off
               and all(held.shift != gap.shift for held in person.slots if held.day == gap.day)]

    def names(people, last):
        *rest, final = [person.name for person in people]
        return f"{', '.join(rest)} {last} {final}" if rest else final

    def are(people):
        return f"{names(people, 'and')} {'are' if len(people) > 1 else 'is'}"

    why = []
    if at_max:
        why.append(f"{are(at_max)} free that day but at their max.")
    if working:
        why.append(f"{are(working)} already working that day.")
    if off:
        why.append(f"{are(off)} off.")
    if not why:
        why.append("Nobody with shifts this week does this job.")

    ask = []
    if at_max:
        ask.append(f"{names(at_max, 'or')} to do it as an extra shift.")
    if elsewhere:
        ask.append(f"{'Or ' if at_max else ''}{names(elsewhere, 'or')} to do an extra shift "
                   "elsewhere, which lets the week be rearranged to cover this one.")
    if not ask and as_well:
        ask.append(f"Only {names(as_well, 'or')}, as well as their other shift that day: "
                   "list both shifts under [fixed shifts].")
    if not ask:
        ask.append("Nobody. One extra shift from anyone would not cover it.")
    return " ".join(why), " ".join(ask)


# ---------------------------------------------------------------- the sheet for the wall

# Two landscape A4 pages: the grid of people and days, then the week by day.
# All sizes are millimetres on the printed page.
#
# On each page the table is the last thing and everything else sits above it,
# so nothing small can be pushed onto a page by itself. A browser
# doesn't say how much of the page it will print on: Safari, with its own
# margins and its header and footer, was seen to fit 172mm of this and not
# 180mm. PAGE_HEIGHT stays under that. If the bottom rows ever spill onto a
# second page, make it smaller.
PAGE_WIDTH = 277  # A4 landscape (297 x 210) less a 10mm margin each side
PAGE_HEIGHT = 165
TITLE_HEIGHT = 13  # the title, with the shift hours beside it
TITLE_WIDTH = 150  # room kept for the title; the shift hours get the rest
DAYS_HEIGHT = 12  # the row of day names
TALLEST_ROW = 20
LETTER = 0.7
GAP_LINE = 6  # one line of the "Not covered" box
GAP_EXTRA = 6  # its padding, border and the space under it
GAP_LETTERS = 100  # roughly how many letters fit on one of its lines
# Background for the 1st, 2nd, ... shift, so the shifts can be told apart from
# a distance. Greys print the same on any printer; any CSS colours will do.
SHIFT_SHADES = ["#ffffff", "#d0d0d0", "#ececec", "#b8b8b8"]

SHEET = string.Template("""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Rota $dates</title>
<style>
  @page { size: A4 landscape; margin: 10mm; }
  html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { margin: 0 auto; max-width: ${page_width}mm; color: #000;
         font-family: Arial, Helvetica, sans-serif; }
  .hint { margin: 0; padding: 4mm 0; font-size: 4mm; color: #555; }
  @media print { .hint { display: none; } }
  .top { display: flex; justify-content: space-between; align-items: center;
         height: ${title_height}mm; white-space: nowrap; overflow: hidden; }
  h1 { margin: 0; font-size: 8mm; }
  h1 span { margin-left: 5mm; font-weight: normal; }
  .key { margin: 0; font-size: ${key_size}mm; }
  .key b { margin-left: 6mm; padding: 0.6mm 2mm; border: 0.25mm solid #777; }
  .gaps { margin: 0 0 2mm; padding: 1mm 2mm; border: 0.6mm solid #000;
          font-size: 4.2mm; line-height: ${gap_line}mm; font-weight: bold; }
  table { width: 100%; table-layout: fixed; border-collapse: collapse;
          border: 0.6mm solid #000; }
  /* Heavy lines under each person, light lines between days, so the eye runs along a row. */
  th, td { padding: 0 1mm; text-align: center; vertical-align: middle;
           white-space: nowrap; overflow: hidden;
           border-top: 0.6mm solid #000; border-bottom: 0.6mm solid #000;
           border-left: 0.25mm solid #777; }
  col.name { width: ${name_width}mm; }
  thead th { height: ${days_height}mm; font-size: 6mm; line-height: 1; }
  thead small { display: block; margin-top: 0.6mm; font-size: 3.4mm; font-weight: normal; }
  .grid tbody tr { height: ${row_height}mm; }
  .grid tbody th { padding-left: 2mm; text-align: left; font-size: ${name_size}mm; }
  .shift { font-size: ${shift_size}mm; line-height: 1.05; font-weight: bold; }
  .job { font-size: ${job_size}mm; line-height: 1.15; }
  /* Someone on more than one shift in a day: a line for each, one above the other. */
  td.parts { padding: 0; }
  .part { height: ${part_height}mm; line-height: ${part_height}mm; font-size: ${part_size}mm;
          overflow: hidden; }
  .part + .part { border-top: 0.25mm solid #777; }
$shades
  /* The second page: a heavy line above each day, light lines between its shifts. */
  .by-day { page-break-before: always; break-before: page; }
  @media screen { .by-day { margin-top: 12mm; } }
  col.day { width: ${day_width}mm; }
  col.when { width: ${when_width}mm; }
  .days tbody tr { height: ${day_row}mm; }
  .days th, .days td { padding-left: 2mm; text-align: left; }
  .days tbody th, .days td { font-size: ${day_size}mm; font-weight: bold; }
  .days tbody th { background: #fff; }
  .days td { border-top: 0.25mm solid #777; border-bottom: 0.25mm solid #777; }
  .days tr.first td { border-top: 0.6mm solid #000; }
  .days td.who { font-size: ${who_size}mm; }
</style>
</head>
<body>
<p class="hint">Print this page (Ctrl+P, or Cmd+P on a Mac). It is laid out for two
landscape A4 sheets: the rota for the wall, then the same week by day.</p>
<div class="top"><h1>Rota<span>$dates</span></h1><p class="key">$key</p></div>
$gaps
<table class="grid">
<colgroup><col class="name"><col span="7"></colgroup>
<thead>
<tr><th></th>$days</tr>
</thead>
<tbody>
$rows
</tbody>
</table>
<div class="by-day">
<div class="top"><h1>By day<span>$dates</span></h1><p class="key">$key</p></div>
<table class="days">
<colgroup><col class="day"><col class="when"><col span="$job_count"></colgroup>
<thead>
<tr><th></th><th></th>$jobs</tr>
</thead>
<tbody>
$day_rows
</tbody>
</table>
</div>
</body>
</html>
""")


def sheet_sizes(staff, shifts, gap_lines):
    """Type and row sizes that fill the page without running onto a second one."""
    gaps_height = gap_lines * GAP_LINE + GAP_EXTRA if gap_lines else 0
    room = PAGE_HEIGHT - TITLE_HEIGHT - DAYS_HEIGHT - gaps_height
    row_height = min(TALLEST_ROW, room / len(staff))
    # A cell holds two lines, the shift and the job, inside the row height.
    name_size = shift_size = row_height * 0.5
    job_size = row_height * 0.3
    # Narrow the type if the longest name, shift or job wouldn't fit its
    # column. LETTER is how wide a letter is, as a share of the type size, in
    # a wide typeface; the 5 and 3 are room for the padding at each side.
    longest_name = max(len(person.name) for person in staff.values())
    name_width = min(longest_name * LETTER * name_size + 5, PAGE_WIDTH / 4)
    name_size = min(name_size, (name_width - 5) / (LETTER * longest_name))
    day_width = (PAGE_WIDTH - name_width) / 7 - 3
    longest_shift = max(len(shift) for shift in shifts)
    longest_job = max([len(role) for person in staff.values() for role in person.roles] + [1])
    shift_size = min(shift_size, day_width / (LETTER * longest_shift))
    job_size = min(job_size, day_width / (LETTER * longest_job))
    key_letters = sum(len(shift) + len(hours) + 6 for shift, hours in shifts.items())
    key_size = min(4.5, (PAGE_WIDTH - TITLE_WIDTH) / (LETTER * key_letters))
    # Someone on several shifts in a day has a line for each in that cell,
    # the shift and the job side by side, with a hairline between the lines.
    most = max([2] + [count for person in staff.values()
                      for count in Counter(slot.day for slot in person.slots).values()])
    part_height = (row_height * 0.9 - (most - 1) * 0.25) / most
    part_size = min(part_height * 0.75, day_width / (LETTER * (longest_shift + 1 + longest_job)))
    return {"row_height": row_height, "name_width": name_width, "name_size": name_size,
            "shift_size": shift_size, "job_size": job_size, "key_size": key_size,
            "part_height": part_height, "part_size": part_size}


def day_sizes(jobs, day_rows, shifts):
    """Type and row sizes that fill the second page: one line for each shift of each day."""
    row_height = min(TALLEST_ROW, (PAGE_HEIGHT - TITLE_HEIGHT - DAYS_HEIGHT) / len(day_rows))
    size = row_height * 0.55
    day_width = len("Wed 30") * LETTER * size + 4
    when_width = max(len(shift) for shift in shifts) * LETTER * size + 4
    # The names share what's left equally; narrow their type if the fullest cell wouldn't fit.
    job_width = (PAGE_WIDTH - day_width - when_width) / len(jobs) - 3
    fullest = max([len(cell) for _, _, cells in day_rows for cell in cells] + [1])
    return {"day_row": row_height, "day_size": size, "day_width": day_width,
            "when_width": when_width, "who_size": min(size, job_width / (LETTER * fullest))}


def sheet_html(week, shifts, needs, staff, gaps):
    text = html.escape
    shade = {shift: f"s{n % len(SHIFT_SHADES)}" for n, shift in enumerate(shifts)}

    rows = []
    for person in staff.values():
        cells = []
        for day in week:
            slots = slots_on(day, person, shifts)
            if len(slots) > 1:
                parts = "".join(f'<div class="part {shade[slot.shift]}"><b>{text(slot.shift)}</b>'
                                f'{" " + text(slot.role) if slot.role else ""}</div>' for slot in slots)
                cells.append(f'<td class="parts">{parts}</td>')
            elif slots:
                slot, = slots
                job = f'<div class="job">{text(slot.role)}</div>' if slot.role else ""
                cells.append(f'<td class="{shade[slot.shift]}">'
                             f'<div class="shift">{text(slot.shift)}</div>{job}</td>')
            else:
                cells.append("<td></td>")
        rows.append(f"<tr><th>{text(person.name)}</th>{''.join(cells)}</tr>")

    missing = ", ".join(f"{short(day)} {shift} ({len(same)} {role or 'more'})"
                        for (day, shift, role), same in gaps_by_job(gaps, shifts).items())
    not_covered = f"Not covered: {missing}"
    sizes = sheet_sizes(staff, shifts, math.ceil(len(not_covered) / GAP_LETTERS) if gaps else 0)

    jobs, by_day_rows = by_day(week, shifts, needs, staff, gaps)
    day_rows = []
    for n, (day, shift, cells) in enumerate(by_day_rows):
        new_day = n == 0 or day != by_day_rows[n - 1][0]
        shifts_that_day = sum(row[0] == day for row in by_day_rows)
        day_rows.append(
            f'<tr class="{"first " * new_day}{shade[shift]}">'
            + f'<th rowspan="{shifts_that_day}">{short(day)}</th>' * new_day
            + f"<td>{text(shift)}</td>"
            + "".join(f'<td class="who">{text(cell)}</td>' for cell in cells) + "</tr>")
    sizes.update(day_sizes(jobs, by_day_rows, shifts))

    return SHEET.substitute(
        {name: f"{size:.2f}" for name, size in sizes.items()},
        job_count=len(jobs),
        jobs="".join(f"<th>{text(role or 'anyone')}</th>" for role in jobs),
        day_rows="\n".join(day_rows),
        dates=text(dates_of(week)),
        page_width=PAGE_WIDTH, title_height=TITLE_HEIGHT, days_height=DAYS_HEIGHT,
        gap_line=GAP_LINE,
        shades="\n".join(f"  .s{n} {{ background: {colour}; }}" for n, colour in enumerate(SHIFT_SHADES)),
        days="".join(f"<th>{day:%a}<small>{day.day} {day:%b}</small></th>" for day in week),
        rows="\n".join(rows),
        key="".join(f'<b class="{shade[shift]}">{text(shift)}</b> {text(hours)}'
                    for shift, hours in shifts.items()),
        gaps=f'<p class="gaps">{text(not_covered)}</p>' if gaps else "",
    )


# ---------------------------------------------------------------- command line

def main():
    parser = argparse.ArgumentParser(description="Work out a week's cafe rota and print it.")
    parser.add_argument("file", nargs="?", default=DEFAULT_FILE,
                        help=f"staff and needs (default: {DEFAULT_FILE})")
    parser.add_argument("--week", type=date.fromisoformat, metavar="YYYY-MM-DD",
                        help="any date in the week you want (default: next week)")
    parser.add_argument("--variant", type=int, default=1, metavar="N",
                        help="try 2, 3, ... for a different arrangement of the same week")
    parser.add_argument("--given-out", action="store_true",
                        help="remember this rota as the one people have, so that later "
                             "changes to this week leave everyone else's shifts alone")
    parser.add_argument("--sheet", action="store_true",
                        help=f"also write {SHEET_FILE} to print: the rota for the wall, then the week by day")
    args = parser.parse_args()

    week = week_containing(args.week or next_monday(date.today()))
    kept_in = given_out_file(args.file, week)
    week_before = week_containing(week[0] - timedelta(days=1))
    try:
        shifts, needs, staff, short_first = read_cafe_file(args.file, week)
        for line in move_into_folder(args.file):
            print(line, file=sys.stderr)
        given_out = read_given_out(kept_in, week)
        before_that = read_given_out(given_out_file(args.file, week_before), week_before)
    except Problem as problem:
        sys.exit(f"rota: {problem}")
    nights = short_nights_of(shifts, week, before_that)
    gaps = make_rota(needs, staff, random.Random(f"{week[0]} {args.variant}"), short_first, given_out, nights)
    print_rota(week, shifts, needs, staff, gaps, given_out=given_out, nights=nights)
    if args.given_out:
        try:
            write_given_out(kept_in, week, shifts, staff)
        except Problem as problem:
            sys.exit(f"rota: {problem}")
        print(f"\nRemembered as given out, in {GIVEN_OUT_FOLDER}/{kept_in.name}", file=sys.stderr)
    if args.sheet:
        sheet = Path(SHEET_FILE)
        sheet.write_text(sheet_html(week, shifts, needs, staff, gaps), encoding="utf-8")
        print(f"\nSheet for the wall: {sheet.resolve().as_uri()}", file=sys.stderr)
    return 1 if gaps else 0


if __name__ == "__main__":
    sys.exit(main())
