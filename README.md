# rota

Works out next week's cafe rota from a text file and prints it.
Needs Python 3 and nothing else.

    python3 rota.py                     next week (Monday to Sunday), from cafe.txt
    python3 rota.py --week 2026-12-21   the week that date falls in
    python3 rota.py --variant 2         a different arrangement of the same week
    python3 rota.py --sheet             also write rota.html, the sheet for the wall
    python3 rota.py --given-out         remember this rota as the one people have

## The weekly routine

1. Add anyone's days off under `[time off]` in `cafe.txt`.
2. Run `python3 rota.py`.
3. If you don't like how it fell, try `--variant 2`, `--variant 3`, ...
4. Run it once more with `--sheet --given-out` added, open `rota.html` in
   your browser and print it. `--given-out` remembers this as the rota people
   have, so that anything you change afterwards leaves everyone else's shifts
   alone (see "After the rota has gone out").

Under the rota it prints the same week by day: each shift with who is on it
in which job, so you can see a whole shift at a glance.

The same file and week always give the same rota, so you can reprint it.
Each week is shuffled differently, so the same people don't get the same days
every week. Once a week has been given out, its rota is the one you gave out,
changed only as far as the file has changed since.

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

Six sections; `cafe.txt` has comments explaining each.

| Section | Each line | Example |
| --- | --- | --- |
| `[shifts]` | name: hours | `open: 07:00-12:30` |
| `[needs]` | days shift: how many of each job | `sat-sun open: 2 barista, 1 kitchen, 2 floor` |
| `[staff]` | name: jobs, max shifts a week, regular days off | `Niamh: barista floor, max 3, off mon-fri open` |
| `[time off]` | name: dates away | `Priya: 2026-12-10 to 2026-12-14` |
| `[fixed shifts]` | name: a date and the shift they're doing | `Seun: 2026-12-14 close` |
| `[if short]` | days, shift and job that go short first | `mon-fri close floor` |

In `[needs]`, a later line replaces an earlier one for the same day and shift,
and a date works as a day, so a one-off is one more line:

    mon-fri open: 1 barista, 1 kitchen, 1 floor
    2026-12-25 open: 0

## What it guarantees

- Every shift gets the people it needs, each in a job they can do.
- Nobody works when they're off, twice in one day, or more than their max
  (unless you fix them on a shift, or on two shifts of a day, that says
  otherwise).
- Nobody opens the morning after they closed, unless the week can't be
  covered as well any other way. Then the rota says who (see "Opening the
  day after closing").
- Anyone you list under `[fixed shifts]` is on that shift, and it changes as
  little as possible of the rota you'd have had without that line.
- Shifts are shared so everyone works as near as possible to the same
  fraction of their max, short of having someone open after a close to do
  it. When that leaves someone a shift up or down, who it is changes from
  week to week.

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

When nobody's extra shift would cover a gap, `Ask` names anyone who is on
another shift that day and could do this one too:

      Ask:  Only Hannah, as well as their other shift that day: list both
            shifts under [fixed shifts].

That is the one thing the rota never does by itself (see "Putting someone on
a particular shift").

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

Each extra shift covers one gap. Once someone agrees to one, there are two
ways to put it in:

- If it's the gap itself they'll do, list it under `[fixed shifts]` (next
  section) and leave their max alone. They are put on it and nobody else is
  moved, so a rota you've already shown people stays as it was.
- If they'll do an extra shift anywhere, add 1 to their max and run again.
  Their extra shift may land on any day. Before the rota has been given out
  that works the whole week out afresh, so other people's shifts move too.

## Opening the day after closing

Nobody is given the last shift of one day and the first shift of the next.
Which those are comes from the order under `[shifts]`: the first one listed
is the open and the last is the close.

It gives way to one thing only: covering the week. If a shift would go
short, or a gap would fall somewhere worse by the order above, then someone
does open after closing, as few times in the week as it takes, and the rota
says so under the table:

    Seun: Mon 14 close then Tue 15 open. No other way covers the week as well.

- A fixed shift counts as part of what has to be covered. Fix someone on a
  close and their open the next morning goes to someone else if anyone can
  take it. Fix them on both and they do both.
- If last week's rota was given out, whoever closed its Sunday is kept off
  this Monday's open in the same way.
- A week that has already been given out stays as it is. Anyone it has
  opening after a close keeps both shifts, and the line under the table
  ends "That is how the rota was given out." Only later changes to that
  week are kept from adding new ones. To be rid of one that is there, put
  that person on a different shift on one of the two days, under
  `[fixed shifts]`.
- In a week with a great many of these to untangle it stops looking after a
  while, and the line under the table then ends "No way round it was found,
  but there wasn't time to try them all."

## Putting someone on a particular shift

Under `[fixed shifts]`, write the person, the date and the shift:

    [fixed shifts]
    Seun: 2026-12-14 close

The rota is first worked out as if that line weren't there, exactly as it
would have printed without it. Then the fixed shift is put in, changing as
few people's days as it can:

- If they were free that day and nobody was on the shift, they are added and
  nothing else changes.
- If someone else had the shift, that person comes off it. If the fixed
  person was on another shift that day, they take that one over if they can
  do it.
- The fixed person keeps every other shift they had. A shift you fix is
  never paid for with one of their others, even when that takes them over
  their max and someone else could have taken one.
- Other people are moved only when a shift would otherwise be left uncovered
  that needn't be, or someone would be opening the morning after a close.
  Where the gaps fall still follows the order in "When you're short".
- Shifts are not shared out again afterwards, so the week may be slightly
  less even than it was.

That is how a fixed shift behaves in a rota you haven't given out: any other
change to the file still works the week out afresh. Once it has been given
out, every change is treated this carefully (next section).

The details:

- A fixed shift never takes anyone else over their max. The person themself
  goes over when it's an extra shift for them and they were already on their
  max: they keep the others, and the rota says so under the table:
  `Seun is on 6 shifts, 1 over max, ...`.
- One thing can still move one of their other shifts: opening the morning
  after a close. Fix someone on a close and their open the next morning is
  swapped with someone else's shift that day if it can be, and otherwise
  goes to whoever can take it. To keep them on that open, fix it too.
- If they do more than one job, they get whichever covers the shift best. To
  choose it yourself, add it: `Marta: 2026-12-19 open floor`.
- To have someone work two shifts in one day, list both:
  `Hannah: 2026-12-19 open, 2026-12-19 close`. Listing only the close moves
  her from the open to the close. Nobody is given two shifts in a day any
  other way. Her cell in the rota shows both, the sheet for the wall has a
  line for each, and `--given-out` remembers both.
- A second shift is an extra one like any other: they keep the rest of
  their week, and the rota says if that puts them over their max.
- It can be a day they're normally off in `[staff]`: listing it here is how
  you say they agreed to come in. A date they're away under `[time off]` is
  reported as a mistake.
- It needs the date, not `mon`, so it applies to that week only. Old dates
  can stay in the file.
- The shift has to need them. To have someone there on top of the usual
  number, raise that date's line in `[needs]` first.

## After the rota has gone out

When you give a rota out, run it with `--given-out`:

    python3 rota.py --sheet --given-out

That saves the rota in a `given-out` folder beside the cafe file, as
`given-out/cafe-2026-12-14.txt` for the week starting Monday 14 December.
From then on, whatever you change in `cafe.txt` for that week (time off, a
max, `[needs]`, a fixed shift), the rota is the one you gave out with as few
people's days changed as possible, not a new one worked out from nothing.
Under the rota it lists exactly who is affected:

    CHANGES to the rota given out

      Niamh  Sat 19  close barista  ->  open barista
      Lucy   Sat 19  open barista   ->  off

- Running it to look changes nothing that is remembered. Once you've told
  those people, run it with `--given-out` again, so the next change starts
  from the rota they now have.
- Other people are moved only when a shift would otherwise be left uncovered
  that needn't be, or the change would have someone opening the morning
  after a close who wasn't given both. Any the rota went out with stay.
  Where the gaps fall still follows the order in "When you're short". Above,
  nobody was free to take Lucy's Saturday open, so one of the two baristas on
  the quieter close covers it and the close goes short.
- Someone who was given an extra shift by fixing it keeps it.
- Shifts are not shared out again, and `--variant` no longer rearranges the
  week.
- The saved file is a plain list, a line for each person. If what people were
  told differs from it, say two of them swapped, edit it to match.
- To work the week out from nothing again, delete the file.
- The files are your record of what went out, so keep the ones for weeks
  gone by. Git doesn't ignore the folder: commit it along with `cafe.txt`
  (`git add given-out`, then commit) and each week's rota is kept with its
  history. Only last week's and this week's are ever read.
- Files saved by an earlier version sit beside `cafe.txt`, named like
  `cafe-given-out-2026-12-14.txt`. The next run moves them into the folder
  and says so.
- Without `--week` you get next week. For a week that has already started,
  say which: `python3 rota.py --week 2026-12-14`.

Mistakes in the file are reported with the line number. That includes a
misspelt job: one on a staff line that nothing in `[needs]` asks for.

## Changing it

It's one file, `rota.py`: reading the file, working out the rota, printing.
After a change, check nothing broke with:

    python3 -m unittest

The tests use the made-up cafe in `test_example.txt`, not `cafe.txt`, so
editing your own file never breaks them.
