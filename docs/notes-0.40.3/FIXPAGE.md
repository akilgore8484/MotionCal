# FIX-PAGE notes, MotionCal 0.40.3

Fixes after the review in docs/notes-0.40.3/review-page.md (findings 1 to 11).

## Checkpoints

* 0: contract, review, builders' notes and the code read. Next: finding 1 (python), then the page.
* 1 (python) done: `speed_rows` picks the row's line by movement; `quietest.note` gains the sentence about unseen
  lines (finding 3, python half). tests/test_extruder_tests.py 148 passed (145 before). Next: the page.
* 2 done in web/index.html (Edit tool): decorateHelp() at both ends of renderStatus (finding 2); the not-homed
  sentence on the Experimental tab (7); extUm, the heading, the last column, the remark about unseen lines, the
  help text, the range without a multiple (1, 3, 4, 5). node --check passes. Next: browser tests.
* 3 done: browser tests updated (extruder_speed, extruder_tests, help_view) and the no-webcam and not-homed cases
  added to cam_exp (finding 9, 7). Instrument theme: 11 of 11 runs pass (extruder_speed, extruder_tests x6,
  cam_exp, help_view x2, label_sweep). The new help_view check fails on a copy of the page without the two
  decorateHelp() calls (3 redraws watched, box missing 3 times) and passes with them. Next: machined, clean,
  help_view ten times in clean, unit suite once, Python 3.8 compile, final notes.
* 4 done: machined 11 of 11 runs, clean 11 of 11 runs; help_view ten times in clean: 20 of 20 runs pass (both
  variants each time), the box never missing. Unit suite: first run 1 failed (tests/test_install_rev.py looked
  for the old last line of renderStatus in the page's source; anchor updated), second run 1269 passed, 4
  skipped. exp_extruder.py compiles with python3 and Python 3.8.20; tests/test_extruder_tests.py also ran
  under 3.8 (148 OK). node --check passes for both script blocks. Nothing is next: finished.

## What changed, per finding

### 1. "By wall speed" named the wrong frequency (should fix)

* motioncal/exp_extruder.py `speed_rows`: the row's line is now the seen line with the largest movement (um),
  not the one with the highest level in mm/s2. One line changed (`max(seen, key=...)`), docstring rewritten.
* What the row's fields mean now: `worst_order`, `hz` and `level` all belong to that one line: its multiple
  (1, 2 or 4), its frequency, and ITS OWN level in mm/s2. So `level` is no longer "the highest level of the
  row"; it is the level of the line that carries the most movement. (At 430 mm/s: 532 mm/s2, the 1x line,
  while the 4x line reads 1666 mm/s2.) The key names are unchanged.
* Nothing else depends on the old meaning: `quietest_row` copies a row and goes by `um`; `resonance_of` works
  from the points (`_peaks`), not from the rows; the verdict, the headline and "Where it is worst" use the
  `worst` list, which still goes by mm/s2. No other python file reads these three keys (grep). The two hits
  of the fixture's band are the rows' own lines (pinned in a test).
* Page, `extSpeedTable`: column heading "Mainly at" -> "Most of the movement at". `HELP.ex_extspeed`: says it
  is the line that moved the toolhead furthest, that it is the largest single part of the figure beside it
  (with three seen lines it can be less than half), that it is not always the line that shakes hardest in
  mm/s2, and that "Where it is worst" can therefore name another frequency for the same speed.
* With the fixture: 255 mm/s -> 186 Hz (2x); 430 mm/s -> 157 Hz (1x). The other rows keep their line.

### 2. Status help box dropped out after each redraw (should fix, small)

* `renderStatus()` calls `decorateHelp()` as its last step, in both branches that redraw the card (connection
  lost, and the normal one). decorateHelp is safe to repeat (its own comment; it only adds what is missing)
  and cheap: one pass over the tabs, the cards and the headings of `main`, once a second on two tabs. It was
  already run one frame after every redraw by the observer; that run now finds nothing to do.
* test/web/help_view.py: besides the single look, an observer on the card counts the redraws and how often
  the help box or its button was missing afterwards; must be 0 over at least 2 redraws.
* tests/test_install_rev.py: its anchor for the end of renderStatus in the page's source follows the new last
  line (one string).

### 3. Quietest: what the unseen lines could add

* Page: a seen row whose `floor_um` is above its `um` adds, in small muted text, "(a line not seen could add
  up to N µm)" (`data-ext="unseen"`). Fixture: 90 mm/s (0.97 µm) and 117 mm/s (0.76 µm).
* Python `quietest_row`: `note` gains a first sentence when the quietest row's floor is above its figure:
  "That figure holds only the lines that were seen: at that speed a line that was not seen could add up to
  about 0.76 um." The sentence about the speeds where nothing was seen follows as before. `note` is None when
  neither applies.
* Wording, on purpose not "lines not seen could add up to N": `floor_um` is the LARGEST single figure among
  the unseen lines, not their sum. At 117 mm/s the 1x line could hide 0.76 µm and the 2x line 0.18 µm, so
  together they could add more than 0.76. "A line not seen could add up to N" is true as it stands.
* Why the condition is safe: when every measured line was seen, floor_um is below um (each seen line is
  above its own limit), so floor above um can only come from a line that was measured and not seen.
* Help: new paragraph "A line not seen could add up to N µm." in `HELP.ex_extspeed`.

### 4. Two figures for one speed

* Column heading: "Movement of the toolhead (all seen lines together)". Not "(all lines together)" as the
  review suggested: the figure holds only the lines that were seen, which is the point of finding 3.
* Help: "The sentence above the table gives the movement of the strongest line alone, so for the same speed
  its figure can be a little smaller than this column's." No figures in the help text: 3.4 and 3.5 µm are
  this one printer's.

### 5. `extUm()` and "undefined×"

* `extUm()`: below 0.1 µm two significant digits (0.004 µm, 0.044 µm); unchanged from 0.1 up; 0 still reads
  0.00 µm. Also used for the size in "Where it is worst" when a line's movement is below 0.1 µm (it printed
  with two decimals too); figures from 0.1 up read there as before (3.39 µm).
* `extBand()`: a `wall_speeds` entry with neither `what` nor `order` is left out (a range that names no
  multiple says nothing). Nothing prints "undefined×".

### 7. Not homed on the Experimental tab

* `renderStatus()`: on the Experimental tab "Not homed: press Home on the Overview first."; on the Overview
  "Not homed: run Home first." as before.

### 9. No webcam

* test/web/cam_exp.py: a second page with an empty webcam list: no camera card on either tab, the Status
  card takes the whole row, the Camera button's tooltip, the button opens the card on the tab with "No webcam
  is set up. Add one in Mainsail's or Fluidd's webcam settings.", the message stays over redraws and follows
  to the Overview, × hides it, no page error and no console error. Also the not-homed sentence on both tabs.

### Known and not changed (the lead's decision)

* 6: MotionCal not loaded in Klipper: the Status card is an empty box and the tiles stay clickable.
* 8: with a report open the top row stays above it (long way down at 390 px).
* 10: test/web/incsave_view.py failed once of nine runs for the reviewer; cause not established, not looked
  into here.
* 11: other helpers were editing the tree during the review; the whole browser suite has to be run again in
  three themes when all rounds have ended.

## The fixture's table as the page shows it now

| Wall speed | Flow | Movement of the toolhead (all seen lines together) | Most of the movement at |
|---|---|---|---|
| 25 mm/s | 2.0 mm³/s | nothing detected (below about 16 µm) | – |
| 32 mm/s | 2.6 mm³/s | nothing detected (below about 12 µm) | – |
| 41 mm/s | 3.4 mm³/s | nothing detected (below about 7.8 µm) | – |
| 54 mm/s | 4.4 mm³/s | nothing detected (below about 4.7 µm) | – |
| 70 mm/s | 5.7 mm³/s | nothing detected (below about 2.2 µm) | – |
| 90 mm/s | 7.3 mm³/s | 0.19 µm (a line not seen could add up to 0.97 µm) | 132 Hz (4×, the full-step rate) |
| 117 mm/s | 9.5 mm³/s | 0.14 µm · quietest seen (a line not seen could add up to 0.76 µm) | 171 Hz (4×, the full-step rate) |
| 152 mm/s | 12.4 mm³/s | 3.5 µm | 222 Hz (4×, the full-step rate) · in the band |
| 197 mm/s | 16.0 mm³/s | 0.37 µm | 287 Hz (4×, the full-step rate) |
| 255 mm/s | 20.8 mm³/s | 0.36 µm | 186 Hz (2×) |
| 331 mm/s | 27.0 mm³/s | 1.9 µm | 242 Hz (2×) · in the band |
| 430 mm/s | 35.0 mm³/s | 0.95 µm | 157 Hz (1× the electrical frequency) |

Below it: "Least movement among the speeds where the motor was seen: about 0.14 µm at a wall speed of about
117 mm/s (9.5 mm³/s). That figure holds only the lines that were seen: at that speed a line that was not seen
could add up to about 0.76 µm. At the speeds where nothing was seen the sensor could not have shown a movement
smaller than about 2.2 to 16 µm, so those are not known to be quieter."

Share of the row's figure carried by the named line, from the fixture's lines: 90 and 117 mm/s all of it,
152: 97 %, 197: 66 %, 255: 76 %, 331: 74 %, 430: 58 %.

## Files and functions

* motioncal/exp_extruder.py: `speed_rows` (choice of the row's line, docstring), `quietest_row` (note).
* web/index.html (Edit tool only, ten small replacements, none in the homing blocks or the shared dialog):
  `renderStatus` (two decorateHelp calls, the not-homed sentence), `extUm`, `extSpeedTable` (heading, remark,
  comment), `extBand` (filter), `extTestCard` (small figures in "Where it is worst"), `HELP.ex_extspeed`.
* tests/test_extruder_tests.py: +3 tests (the row's line by movement on the real run; the same on made-up
  points; the note about unseen lines), two tests extended.
* tests/test_install_rev.py: one anchor string.
* test/web/extruder_speed.py: table and heading updated; +12 checks.
* test/web/extruder_tests.py: the movement cell and the last column compared in full; `um_text` follows
  `extUm`; +1 check.
* test/web/cam_exp.py: +14 checks (3 not homed, 11 no webcam).
* test/web/help_view.py: +1 check.

## Tests, exact counts

* tests/test_extruder_tests.py: 148 passed (145 before); under Python 3.8.20 with unittest: 148 OK.
* Whole unit suite, final run: 1269 passed, 4 skipped, 15 subtests passed, 0 failed.
* Browser, `run_all.py --only extruder_speed,cam_exp,help_view,extruder_tests,label_sweep --theme T`:
  instrument 11 of 11 runs, machined 11 of 11, clean 11 of 11. Checks per run, the same in each theme:
  extruder_speed 68, cam_exp 67, extruder_tests 92 (and its variants autotune 79, quiet 43, filament 20,
  none 5, nodriver 3), label_sweep 10, help_view 84, help_view@service 84. No failed check.
* help_view ten times in clean: 20 of 20 runs; 3 or 4 redraws watched each time, box missing 0 times.
* The new help_view check on a copy of the page without the two decorateHelp() calls
  (/tmp/build0403/fixpage/page_without_fix2.html): fails, "3 redraws watched, missing 3 times".

## Not verified

* Nothing here ran on a printer; the table is the one real run (the fixture) through `speed_view`.
* The page was being edited by FIX-HOM while these tests ran. The theme runs were made after my last edit to
  the page; the page's md5 at my last check was 0cfcbeb2…, which may not be the final one.
* "Most of the movement at": the named line was more than half of the row's figure on every row of the one
  real run. With three seen lines of similar size it can be less than half; the help says so, the heading
  does not.
* A result stored by a first 0.40.3 build (before this fix) would keep the old line in its rows; no such
  result exists outside the test machines, since 0.40.3 has not been released.
* The stored HTML report files and README/docs were not looked at (not in this task).
* Logs: /tmp/build0403/fixpage/logs/ (i2 = instrument, machined, clean, hv1..hv10, nofix2).
