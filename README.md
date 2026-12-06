# rota

Works out next week's cafe rota from a text file and prints it.
Needs Python 3 and nothing else.

    python3 rota.py                     next week (Monday to Sunday), from cafe.txt
    python3 rota.py --week 2026-12-21   the week that date falls in
    python3 rota.py --variant 2         a different arrangement of the same week
    python3 rota.py --sheet             also write rota.html, the sheet for the wall

## The weekly routine

1. Add anyone's days off under `[time off]` in `cafe.txt`.
2. Run `python3 rota.py`.
3. If you don't like how it fell, try `--variant 2`, `--variant 3`, ...
4. Run it once more with `--sheet` added, open `rota.html` in your browser
   and print it.

Under the rota it prints the same week by day: each shift with who is on it
in which job, so you can see a whole shift at a glance.

The same file and week always give the same rota, so you can reprint it.
Each week is shuffled differently, so the same people don't get the same days
every week.

## The sheet for the wall

`--sheet` writes `rota.html` in the folder you run it from, replacing last
week's. It is two landscape A4 pages.

The first is the rota for the wall: a row per person with a heavy line under
each, a column per day, the shift in large bold type with the job under it.
The second shift of the day is shaded grey so opens and closes stand apart.
The type grows or shrinks with the number of staff so it always fills one page.

The second is the same week by day: a line for each shift of each day, with a
column per job and the names of who is doing it. A gap shows as `(1 short)`
in the place the person would be. To print only the wall sheet, ask for page 1
in the print window.

If your browser's print window offers them, choose landscape, 100% scale and
"background graphics" (that's what prints the grey).

The shift hours sit beside the title. Anything not covered is listed in a box
under the title on the first page; the reasons and who to ask stay in the
terminal. On each page the table is the last thing, so nothing can end up
alone on a page of its own.

Browsers differ in how much of the page they print on. If the bottom rows of
either table ever spill onto another page, make `PAGE_HEIGHT` in `rota.py`
smaller.

The sizes and shades are at the top of "the sheet for the wall" in `rota.py`.

## cafe.txt

Five sections; `cafe.txt` has comments explaining each.

| Section | Each line | Example |
| --- | --- | --- |
| `[shifts]` | name: hours | `open: 07:00-12:30` |
| `[needs]` | days shift: how many of each job | `sat-sun open: 2 barista, 1 kitchen, 2 floor` |
| `[staff]` | name: jobs, max shifts a week, regular days off | `Niamh: barista floor, max 3, off mon-fri open` |
| `[time off]` | name: dates away | `Priya: 2026-12-10 to 2026-12-14` |
| `[if short]` | days, shift and job that go short first | `mon-fri close floor` |

In `[needs]`, a later line replaces an earlier one for the same day and shift,
and a date works as a day, so a one-off is one more line:

    mon-fri open: 1 barista, 1 kitchen, 1 floor
    2026-12-25 open: 0

## What it guarantees

- Every shift gets the people it needs, each in a job they can do.
- Nobody works when they're off, twice in one day, or more than their max.
- Shifts are shared so everyone works as near as possible to the same
  fraction of their max. When that leaves someone a shift up or down, who it
  is changes from week to week.

## When you're short

If the week can't be covered it still prints the rota, with a `NOT COVERED`
list at the bottom. It only does that when no arrangement would cover it.
Each gap says why nobody is on it and whose extra shift would cover it:

    Sat 12 open: 1 floor
      Why:  Seun and Ana-Maria are free that day but at their max. Marta,
            Callum and Lucy are already working that day.
      Ask:  Seun or Ana-Maria to do it as an extra shift. Or Yusuf to do an
            extra shift elsewhere, which lets the week be rearranged to cover
            this one.

Where the gaps fall is decided in this order:

1. What's listed under `[if short]` goes short first, top line first. A line
   is days, then a shift, then a job, and any of the three can be left out:
   `mon-fri close floor` is the floor person on a weekday close,
   `mon-fri close` is anyone on a weekday close, `floor` is any floor person.
2. Then the shifts that need the fewest people that day. Without an
   `[if short]` section this is the whole rule, so the busiest shifts are
   the last to lose anyone.
3. Gaps are spread: one from each shift before a second from any of them,
   and a job with two people on a shift loses one before a job with one
   person loses its only one.

A shift is only left short when that actually lets a more important one be
covered. Which of several equally good shifts goes short changes week to week.

Once someone agrees, add 1 to their max in the file and run again. Each extra
shift covers one gap. The rota is worked out afresh, so their extra shift may
land on a different day from the gap.

Mistakes in the file are reported with the line number. That includes a
misspelt job: one on a staff line that nothing in `[needs]` asks for.

## Changing it

It's one file, `rota.py`: reading the file, working out the rota, printing.
After a change, check nothing broke with:

    python3 -m unittest

The tests use the made-up cafe in `test_example.txt`, not `cafe.txt`, so
editing your own file never breaks them.
