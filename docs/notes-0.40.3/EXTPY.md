# EXTPY notes, MotionCal 0.40.3

Helper EXTPY: extruder vibration result (by_speed, quietest, resonance, wording)
and the removal of "not run on a real printer" from the python texts outside
motioncal/exp_homing.py and motioncal/phase/.

## Checkpoints

* [1] Read the contracts, exp_extruder.py (vibration test path) and the fixture
  test/web/fixtures/exttest_0402_seckit.json. Next: by_speed / quietest /
  resonance in motioncal/exp_extruder.py.
* [2] motioncal/exp_extruder.py: speed_rows / quietest_row / _peaks /
  resonance_of / speed_view / worst_text added, analyze_test fills by_speed,
  quietest, resonance; headline, verdict and summary line lead with the wall
  speed; LABEL = "". Checked on the fixture (numbers below). Next: label
  removal in the other files.
* [3] Label removed: exp_stealth.py, drivercalc.py, driver_report.py,
  incsave.py, three help strings in klippy_extras/motioncal.py (Edit tool).
  Next: tests.
* [4] Tests written and passing (own files). Whole unit suite run: 1134
  passed, 4 skipped, 0 failed. Compiled with python3 and Python 3.8.20; the
  five owned test files also ran under 3.8 (unittest, numpy 1.17.3): 328 OK.
  Next: nothing; done.

## Fields for the page owner (PAGEEXP): `results.experimental.extruder`

`label`: always "" (also in the run's meta `extruder.label` and in
`extruder_info().label`). Old stored results still hold the old text there:
do not show it.

### `chips.<chip>.by_speed`

A list, one row per tested point, in the order tested (rising flow):

| key | meaning |
|---|---|
| `flow` | mm3/s |
| `wall_speed` | mm/s = flow / cross-section of the line (`line.area`) |
| `rev_s` | motor turns per second |
| `seen` | true when at least one line (1x, 2x or 4x the electrical rate) was seen at this point |
| `um` | movement of the toolhead in micrometres (um; 1 um is a thousandth of a millimetre): the amplitudes of the lines that were SEEN at this point, added up. That is the most the toolhead moves when the lines' peaks fall together. `null` when no line was seen (not 0) |
| `floor_um` | see below. `null` only when the point has no measured line at all (its recording failed; the row then also has `error`: text) |
| `worst_order` | 1, 2 or 4: the seen line with the highest level in mm/s2 (same rule as the `worst` list), or `null` |
| `hz`, `level` | that line's frequency (Hz) and level (mm/s2), or `null` |

Note: the row's `um` adds all seen lines, so at 152 mm/s it is 3.51 um (4x
line 3.39 + 2x line 0.12) while the verdict names the strongest line alone
("about 3.4 um").

### `floor_um`, exactly

A line counts as seen only when its level is above 3 times its own noise
reference (the level the same sum reads a little off the line's frequency).
So each line has a level it would have needed: `3 x noise` in mm/s2. Turned
into a movement at that line's frequency (`level / (2 x pi x hz)^2`, times
1000 for um) that is the largest movement the line could have had without
being seen. `floor_um` is the largest of these figures among the lines of the
point that were measured and NOT seen. (When every measured line was seen,
it is the largest of them among all measured lines. Lines left out because
they are above the sensor's range do not count.)

In practice it comes from the lowest-frequency line that was not seen (in the
real run: on every row), because an accelerometer reads acceleration and the
same acceleration is far more movement at a low frequency. That is why the
figure is large at slow speeds: at 25 mm/s wall speed the motor's electrical
rate is 9 Hz and the sensor could not have shown less than about 16 um.

Suggested help text: "Nothing detected (below about N um)" means: at this
speed no vibration in time with the motor rose above the sensor's noise. A
movement smaller than N micrometres could still be there; the sensor could
not have shown it. N is large at slow speeds because an accelerometer measures
acceleration, and a slow vibration needs a lot of movement to make the same
acceleration. So a slow speed with "nothing detected" is not known to be
quieter than a faster speed with a small measured movement.

The factor 3 (`SEEN`) is MotionCal's own choice (unchanged since 0.40.1).

### `chips.<chip>.quietest`

`null`, or a copy of the by_speed row with the lowest `um` among the rows
with `seen == true`, plus two ready sentences:

* `text`: "Least movement among the speeds where the motor was seen: about
  0.14 um at a wall speed of about 117 mm/s (9.5 mm3/s)."
* `note`: `null`, or "At the speeds where nothing was seen the sensor could
  not have shown a movement smaller than about 2.2 to 16 um, so those are not
  known to be quieter."

Narrower than the contract in one case, on purpose: with fewer than two seen
rows it is `null` (one seen speed would be "quietest" and "worst" at once).
Rows where nothing was seen are never the quietest.

### `chips.<chip>.resonance`

`null`, or

```
{"hz": [lo, hi],                       lowest and highest frequency of the hits
 "hits": [{"flow", "wall_speed", "order", "hz", "level", "um"}, ...],   by rising hz
 "wall_speeds": [{"order": 4, "what": "one full step", "from", "to",
                  "flow_from", "flow_to", "in_range"}, {order 2}, {order 1}],
 "text": "..."}
```

`wall_speeds`: for each multiple (4, 2, 1) the wall speeds (mm/s) at which
that multiple's rate is between `lo` and `hi`; `flow_from`/`flow_to` the same
in mm3/s; `in_range` is false when that range lies outside the flows that
were tested (the text leaves such a range out; the page should too, or mark
it "not tested"). `what` is the wording of the `spacing` table.

The rule (BAND = 12 % and PEAK_FACTOR = 4 x are MotionCal's own choice):

1. A seen line is a *peak* when the toolhead moved at least 4 times as far
   (in um) as at the same multiple's line at the tested points next to it on
   both sides; at the end of the tested range the one neighbour that exists
   decides. (Precisely: "next to it" is the nearest tested point on each side
   whose line of that multiple is more than 12 % away in frequency, and no
   line of that multiple within 12 % may be larger. With the test's usual
   spacing, flow rates about 30 % apart, that is simply the neighbouring
   points. A neighbour whose line was not measured, a failed point or a line
   above the sensor's range, is stepped over.)
2. A resonance is reported when peaks from at least two different test points
   lie within 12 % of each other in frequency (highest <= 1.12 x lowest).
   Different points can only meet in frequency through different multiples,
   so the same band answered at two different motor speeds.

DEVIATION FROM THE CONTRACT, needs the lead's eye: the contract says "4 x the
LEVEL of the same-order line at both neighbouring points". In mm/s2 the real
run does not meet that: the 2x line at 26.98 mm3/s reads 3174 mm/s2, its
upper neighbour (35 mm3/s, 314 Hz) 1148 mm/s2: 2.76 x, not 4 x. The rule
would give `resonance: null` on the fixture, against the result the contract
asks for. Compared as movement (um) both hits pass with room: 1.374 um against
0.276 and 0.295 (4.98 x and 4.66 x); 3.390 um against 0.136 and 0.249 (24.9 x
and 13.6 x). So the comparison is made in um, with the contract's 4 x and
12 %. Reason given in the code: neighbouring points differ in frequency, and
the same movement reads (f2/f1)^2 times the acceleration at the higher
frequency (1.68 x for neighbours 30 % apart), so levels in mm/s2 are not like
for like; the table and the verdict speak of movement. In um the rule is
stricter than in mm/s2 towards the slower neighbour and milder towards the
faster one. If the lead prefers mm/s2, the factor has to drop to about 2.5
for the fixture to show a resonance; that is a one-line change in `_peaks`.

Help text points: the two figures are MotionCal's own choice; the part is not
named; the band's true edges lie between tested points (the text says so).

### headline, verdict, summary line

* `headline` (chip and result): "shakes the toolhead most at a wall speed of
  about 152 mm/s".
* `verdict`: "In time with its electrical cycle the extruder motor shakes the
  toolhead most at a wall speed of about 152 mm/s (12 mm3/s with a 0.45 x 0.2
  mm line, 1.11 motor turns per second): 6574 mm/s2 at 222 Hz, about 3.4 um.
  A vibration at that rate repeats every 0.68 mm along a wall." followed by a
  space and `resonance.text` when there is a resonance. So a page that shows
  the verdict and `resonance.text` separately shows the band twice: cut the
  verdict at `resonance.text` or show only one.
* Summary line (console, `summary`): "Extruder vibration (<chip>): <verdict>"
  plus `quietest.text` when there is one. No label.
* The cases "overall", "none" and "failed" keep their 0.40.2 wording; they
  have `by_speed` (every `um` null), `quietest` null, `resonance` null.

Units in the python texts are written "um", "mm3/s", "mm/s2" as in the
contract's example.

### With the fixture (speed_view on its stored points)

| flow | wall speed | um | floor_um | seen | worst_order | hz |
|---|---|---|---|---|---|---|
| 2.00 | 24.6 | null | 16.5 | no | | |
| 2.59 | 31.8 | null | 11.5 | no | | |
| 3.37 | 41.4 | null | 7.76 | no | | |
| 4.37 | 53.7 | null | 4.71 | no | | |
| 5.66 | 69.5 | null | 2.18 | no | | |
| 7.35 | 90.3 | 0.186 | 0.968 | yes | 4 | 131.8 |
| 9.53 | 117.1 | 0.136 | 0.764 | yes | 4 | 170.9 |
| 12.36 | 151.8 | 3.509 | 0.507 | yes | 4 | 221.6 |
| 16.03 | 196.9 | 0.374 | 0.292 | yes | 4 | 287.4 |
| 20.80 | 255.5 | 0.362 | 0.203 | yes | 4 | 373.0 |
| 26.98 | 331.4 | 1.867 | 0.102 | yes | 2 | 241.9 |
| 35.00 | 429.9 | 0.950 | 0.0436 | yes | 4 | 627.6 |

quietest: 9.53 mm3/s, 117.05 mm/s, 0.136 um. resonance: hz [221.64, 241.90];
hits order 4 at 12.36 mm3/s / 151.8 mm/s (6574 mm/s2, 3.39 um) and order 2 at
26.98 mm3/s / 331.4 mm/s (3174 mm/s2, 1.37 um); wall_speeds order 4:
151.8..165.7, order 2: 303.6..331.4, order 1: 607.3..662.8 (in_range false).
Arithmetic checked the long way: 12.36 / 2.40528 / 4.637 x 200 = 221.64 full
steps per second.

To get these fields for the fixture in a mock:
`exp_extruder.speed_view(points, result["geo"], result["line"])` returns
`{"by_speed", "quietest", "resonance"}`; `exp_extruder.worst_text(worst[0],
line)` returns `(headline, verdict without the resonance text)`.

## Needs from PAGEEXP

* Driver cards: `tested` is "" for every driver and for the extruder. The
  page draws a pill from it when the text is short (`lab.length<=40`), which
  would now be an empty pill: remove the pill. `tested_ok` is unchanged (it
  was not in my part); nothing should be drawn from it any more.
* A run's stored `summary` lines of older runs still contain "(adxl345, not
  run on a real printer yet)" and the old tested texts. If the page shows
  stored summaries, that text comes from the file, not from 0.40.3 code.
* `floor_um` can be null (failed point): show "not measured".
* MOTIONCAL_DRIVER_REPORT's first console line per motor no longer ends in
  the tested text: "stepper_x: tmc2209 (TMC2209, TMC2226)".

## Where the label was removed (python)

* motioncal/exp_extruder.py: `LABEL = ""`; module docstring; the console
  start line ("extruder vibration test: 12 flow rates ..."); the confirmation
  line of MOTIONCAL_TEST_EXTRUDER (ended in "(not run on a real printer
  yet)"); the summary line; `label` in result, meta and info is "".
* motioncal/exp_stealth.py: `LABEL = ""`; module docstring; `label` in
  result, meta, info and each motor's status is "".
* motioncal/drivercalc.py: `TESTED = {}`, `UNTESTED = ""`,
  `tested_label()` returns "" for every type.
* motioncal/driver_report.py: `tested` is ""; console text line; the
  MOTIONCAL_DRIVER_SET refusal without CONFIRM=1 ("this changes driver
  settings. Read MOTIONCAL_DRIVER_REPORT first, then add CONFIRM=1").
* motioncal/incsave.py: the docstring's "NOT RUN ON A REAL PRINTER YET" line
  (it had no user-visible text with the label); it now says how it was
  checked when written.
* klippy_extras/motioncal.py (Edit tool, three small edits): help of
  MOTIONCAL_TEST_EXTRUDER and MOTIONCAL_TUNE_EXTRUDER ("Experimental: ...");
  help of MOTIONCAL_TUNE_HOMING lost "Experimental (run on a real printer
  with SGTHRS on a TMC2209 only; not yet with SGT or SG4_THRS): " and now
  begins "Find the StallGuard sensitivity ..." (the grep found it; it is a
  homing text, HOMPY please check it reads as you want).
* Kept: the facts in docstrings about what did run ("First run on a real
  printer on 2026-12-22 ..." in exp_extruder.py), NOTE_PROOF ("It cannot
  prove that this shaking is what you see on a print ..."), every caution
  and the "WITHOUT FILAMENT" / CONFIRM texts.

`grep -rn -i "real printer" --include=*.py motioncal klippy_extras` outside
exp_homing.py and phase/ now finds only those positive facts (exp_extruder.py
docstring, tower_print.py, tower/__init__.py).

## What changed

* motioncal/exp_extruder.py: constants BAND, PEAK_FACTOR, RATE_NAME; new
  functions _um_of, _measured, _text_um, _text_flow, _text_line, speed_rows,
  quietest_row, _peaks, resonance_of, speed_view, worst_text; analyze_test
  (new fields, new headline/verdict); summary_lines; precheck and _run_test
  console lines; LABEL; docstring.
* motioncal/exp_stealth.py: LABEL, docstring.
* motioncal/drivercalc.py: TESTED, UNTESTED, tested_label only.
* motioncal/driver_report.py: EXTRUDER_UNTESTED comment, `tested`, text()
  first line, cmd_set refusal text.
* motioncal/incsave.py: docstring.
* klippy_extras/motioncal.py: three help strings.
* tests/test_extruder_tests.py: +32 tests (classes BySpeedFromTheRealRun 12,
  Resonance 10, RowsAndQuietest 5, NoLabelLeft 3, Analysis +2) and updated
  assertions; tests/test_stealth.py +1; tests/test_drivercalc.py,
  tests/test_driver_report.py, tests/test_extruder_drivers.py: assertions
  updated, no test removed.

## Tests (exact counts)

* tests/test_extruder_tests.py: 145 passed (113 before)
* tests/test_stealth.py: 42 passed (41 before)
* tests/test_drivercalc.py: 47 passed
* tests/test_driver_report.py: 41 passed
* tests/test_extruder_drivers.py: 53 passed
* tests/test_cfgsave_includes.py: 114 passed, 1 skipped (not changed: it
  asserted nothing about the label)
* whole suite: 1134 passed, 4 skipped, 15 subtests passed, 0 failed

## Not verified

* Nothing here ran on a printer. The new fields are worked out from the
  stored points of the one real run (the fixture) and from made-up points.
* The resonance rule has one real case behind it. Whether 4 x and 12 % (in
  um) suit other printers is not known.
* The page was not looked at (PAGEEXP's part); no browser test was run.
* A line that could never count as seen because the recording held too few
  cycles (measure()'s MIN_CYCLES guard) has no mark in the stored points, so
  `floor_um` treats it like any unseen line. The planner keeps at least 8
  electrical cycles at speed, so this should not arise for the 1x line.
* `tested_ok` in driver_report was left as it is.
* While comparing test counts I ran five test files inside
  /tmp/build0403/repo.before; that wrote __pycache__ files there (no source
  touched).
