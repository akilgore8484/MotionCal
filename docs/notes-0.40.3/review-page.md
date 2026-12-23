# REV-PAGE review notes, MotionCal 0.40.3

Independent review of PAGEEXP's part (web/index.html outside the homing
blocks, test/web/*). No source or test file was edited. Scratch work and
screenshots: /tmp/build0403/revpage/.

## Checkpoints

* 0: contract, PAGEEXP.md, EXTPY.md, PAGEHOM.md read. Next: state of the tree
  (node --check, grep), then PAGEEXP's own tests.
* 1: tree state. Both script blocks of web/index.html pass `node --check`;
  `grep -i "real printer" web/index.html` finds nothing. PAGEEXP's last
  interrupted run is in /tmp/build0403/pageexp/logs_final (stopped at
  buttons.log, 22:12; shaper_save, flows, everything, options had passed).
* 2: PAGEEXP's own tests, instrument: cam_exp, extruder_speed, label_sweep,
  drivers_view all PASS.
* 3: whole browser suite, theme instrument: 48 passed, 0 failed, 0 skipped
  (450 s, 3 at a time). Logs /tmp/build0403/revpage/logs/all_instrument.
  Next: machined, clean; meanwhile reading the code.
* 4: whole browser suite, theme machined: 48 passed, 0 failed, 0 skipped
  (484 s). Logs /tmp/build0403/revpage/logs/all_machined. Own exploration so
  far (scripts in /tmp/build0403/revpage/scripts, mock on a copy of
  /tmp/mock4): 40 quick switches Overview/Experimental plus trips through
  every other tab: one #st, one #cam, right slot each time, camera not
  restarted between the two tabs; status live on Experimental while a test
  runs, after a lost connection and after it returns. Next: clean theme,
  screenshots, old-plugin run.
* 5: whole browser suite, theme clean: 47 passed, 1 failed (help_view@service:
  "status help stays open across redraws"), 0 skipped (440 s). My own browser
  exploration was running beside it. Next: that test alone, several times.
* 6: help_view (both variants) alone in clean, four times: 8 of 8 pass. The
  failed check samples the Status help box once; the box is missing for 1 to
  5 ms after every redraw of the card (measured, same in the 0.40.2 page), so
  the failure is a timing flake of that test under load, not new.
* 7: sweep for "real printer" done (page clean; python hits are module
  docstrings; test/web hits are assertions, old-data fixtures and mocks).
* 8: page against the 0.40.2 plugin code (repo.before's mock + new page, old
  label/tested texts confirmed in its answers): every tab, all nine reports,
  all eight start dialogs, driver and include-save dialogs: no label, no
  empty pill, no console error. Edge data through extSpeedTable/extBand done.
  Next: remaining screenshots (dialogs, 390 px drivers), then the report.
* 9: screenshots looked at in three themes and at 390 px; help entries
  checked on every tab and report; unit suite once (1205 passed, 4 skipped,
  22:53). Then found that other helpers are editing the tree while I review:
  web/index.html changed at 22:37 (one help line) and again at 23:19 (homing
  block, the shared confirm dialog). Suite rerun on the 22:37 page. Finished.

## Report

### State of PAGEEXP's work

Finished. All four items of its contract section are in the page and its
notes describe what is there. Its accidental stop cost nothing but the last
confirmation run (four tests had passed in /tmp/build0403/pageexp/logs_final
when it was stopped). Both script blocks pass `node --check`; its new and
changed tests pass in all three themes; the whole browser suite passed on its
final page (md5 d872e098…) apart from one timing flake that is not its
doing. No must-fix fault found in its part. One thing it added beyond the
contract: `expLive()` greys the test tiles from the live status.

### Findings

1. should fix. "Mainly at" in the table "By wall speed" names the wrong
   frequency for the movement beside it. Place: `extSpeedTable()` and
   `HELP.ex_extspeed` in web/index.html; data from `speed_rows()` in
   motioncal/exp_extruder.py (`worst_order`/`hz` = strongest line in mm/s2).
   Seen: fixture row 255 mm/s reads "0.36 µm | 373 Hz (4×)", row 430 mm/s
   "0.95 µm | 628 Hz (4×)". From the fixture's own lines the 373 Hz line is
   0.086 µm (24 % of the 0.36) and the 186 Hz (2×) line 0.276 µm; the 628 Hz
   line is 0.107 µm (11 % of the 0.95), the 157 Hz (1×) line 0.548 µm. Should
   be: the frequency that carries most of the movement, or a heading that
   says it is the strongest shaking in mm/s2. Fix: pick the row's line by µm
   in speed_rows (EXTPY), or rename the column "Strongest shaking at" and say
   in the help that it is ranked by mm/s2, not by movement.
2. should fix (small). test/web/help_view.py "status help stays open across
   redraws" is a timing flake. It failed once (help_view@service, clean, whole
   suite) and passed 8 of 8 alone. Measured: with the help open the box is
   gone for 1 to 5 ms after every redraw of the Status card (once a second),
   in the 0.40.2 page too; the test looks once. Fix: call `decorateHelp()` at
   the end of `renderStatus()` so the box never drops out, or let the test
   wait for the selector.
3. note. "Quietest seen" claims a little more than the data holds. Place:
   `extSpeedTable()`, `quietest` of exp_extruder.py. Seen: 117 mm/s "0.14 µm
   · quietest seen"; that row's own floor_um is 0.76 µm (two of its three
   lines were not seen), 90 mm/s has 0.19 µm with floor 0.97 µm, while 197
   mm/s has 0.37 µm with floor 0.29. The table shows the floor only for rows
   where nothing was seen. It does what the contract asks. Suggested: for a
   seen row whose floor_um is above its um, add "(lines not seen could add up
   to N µm)", or one sentence in `quietest.note`.
4. note. Two figures for one speed: verdict "about 3.4 µm", table "3.5 µm"
   at 152 mm/s ("Where it is worst": 3.39 µm). Only the help says why (the
   table adds all seen lines). Suggested: "(all lines together)" in the
   column heading. PAGEEXP's notes name this too.
5. note. `extUm()` prints two decimals: made-up data with um 0.004 shows
   "0.00 µm", floor 0.004 "below about 0.00 µm" (a single 4× line of 60
   mm/s2 at 628 Hz is 0.004 µm, so it can happen). Fix: two significant
   digits below 0.1. Also made-up only: a `wall_speeds` entry without `what`
   and `order` prints "undefined×".
6. note, older than 0.40.3. With MotionCal not loaded in Klipper (status
   without `motioncal`) the Status card is an empty box with only the info
   icon, now on both tabs, and the eight tiles stay clickable
   (`renderStatus()` returns at `if(!S)return` before `expLive()`). Same on
   the Overview in 0.40.2. Suggested: one line "MotionCal is not loaded in
   Klipper" and grey tiles.
7. note. Not homed on Experimental: all tiles grey, the card says "Not
   homed: run Home first.", but Home is a button of the Overview only.
   Suggested: name the Overview in that sentence on this tab.
8. note. With a report open the top row stays above it: at 390 px the Status
   card ends at y = 571 with the camera off, about 250 px more with it on, so
   the report starts below the first screen after the jump to the top.
9. note. test/web/cam_exp.py has no case for a printer without a webcam.
   Checked by hand (webcam list emptied): camera hidden, Status takes the
   row, the Camera button shows "No webcam is set up…" on the tab, no error.
10. note. test/web/incsave_view.py failed once of nine runs (clean, 23:13,
    two at a time): 30 s timeout waiting for `#incWarn:not(.hidden)` in its
    step 7. Six later runs passed, alone and four at a time. That step, the
    mock and `incWarn()` are unchanged from 0.40.2. Cause not established.
11. note for the lead. The tree is being edited by others during this review:
    page 22:37 (help line of `be_result`), fixture note, label_sweep.py,
    belts_view.py 22:43 to 22:45, mock_moonraker.py 22:57, exp_homing.py
    23:15, page again 23:19 (homing block; Cancel of the shared `#confirm`
    dialog got `id="cfNo" autofocus`). At 23:16 to 23:20 homing_view failed 8
    checks in 3 of 3 runs (texts of `expect`, thermal, CoolStep): the homing
    fix round was mid-edit. Not PAGEEXP's part and not looked into. The whole
    suite must be run again in three themes when that round has ended.

### Browser suite, counts (test/web/run_all.py, 3 at a time)

| when, page | theme | passed | failed | skipped |
|---|---|---|---|---|
| 22:18, md5 d872e098… (PAGEEXP's final page) | instrument | 48 | 0 | 0 |
| 22:26, same | machined | 48 | 0 | 0 |
| 22:35, same until 22:37, then 1e0a3151… | clean | 47 | 1 (help_view@service, finding 2) | 0 |
| 22:57, md5 1e0a3151… | instrument | 48 | 0 | 0 |
| 23:05, same, 11 names (21 runs) | machined | 21 | 0 | 0 |
| 23:10, same, 11 names (21 runs) | clean | 20 | 1 (incsave_view, finding 10) | 0 |

The 11 names: belts_view, label_sweep, extruder_speed, extruder_tests,
help_view, cam_exp, themes, drivers_view, stealth_view, incsave_view,
extruder_drivers. No failure was a wrong page or an out-of-date test; no test
still expects homing or nine buttons on Experimental. Unit suite once at
22:53: 1205 passed, 4 skipped.

### Checked and found correct

* Layout: Status first, camera to its right (520 px each at 1300 px), "Run an
  experimental test" full width below, then Reports; one `#st`, `#stopBtn`,
  `#log`, `#cam` in the page at every step of 40 quick switches, 15 trips
  through the other tabs and 30 double clicks in one tick; Overview complete
  afterwards (10 buttons, motors, 7 result cards). Camera not restarted
  between the two tabs; hidden camera starts nothing; report stays open over
  a redraw and a theme change.
* Status live on Experimental: Running with progress and Stop, then on the
  Overview without a second Stop button; Connection lost on both tabs and
  back; printing, not homed, Klipper not ready grey the tiles.
* Label: no "real printer" in the page source; none shown on any tab, in the
  nine reports, eight start dialogs, driver, StealthChop and include-save
  dialogs, in three themes and at 390 px. Same with the 0.40.2 plugin code
  behind the new page (its answers carry `label` and three `tested` texts)
  and with results stored by 0.40.2: no empty pill, separator, colon or
  "undefined", no console error. Safety sentences kept.
* Extruder result with the fixture: 152 mm/s first, 12 mm³/s, 0.45 × 0.2
  line, 1.11 turns, 6574 mm/s² at 222 Hz, about 3.4 µm, 0.68 mm; band 222 to
  242 Hz with 152 to 166, 304 to 331, 607 to 663 (marked outside); 12 rows,
  117 mm/s marked quietest (0.14 µm), 152 and 331 in the band; five rows
  "nothing detected (below about 16 … 2.2 µm)". The 0.40.2 form of the same
  run reads as before. tests/test_extruder_tests.py pins that the verdict
  ends with the band's text (the page relies on it).
* Help: every card and section heading on all ten tabs and nine reports has
  an entry and a button; "By wall speed" and the band box have theirs;
  help_view passes (8 of 8 alone, and in five of six suite runs).
* Sweep: page clean; motioncal/ hits are six module docstring lines
  (exp_homing.py 3, tower_print.py 3, exp_extruder.py 13, 23, 60,
  tower/__init__.py 5), none user-visible; klippy_extras/ none; test/web/
  hits are assertions, mocks' old-data constants and three fixtures.

### Not checked

A real printer, a real MJPEG stream, a real older plugin on a printer (the
0.40.2 python code behind the mock stood in), Mainsail/Fluidd around the
page, browsers other than headless Chrome, the packaged zip, README and docs,
the stored HTML report files, and the tree as it is after the edits still
going on at 23:20.

Scratch: /tmp/build0403/revpage/ (scripts/, shots/, logs/).
