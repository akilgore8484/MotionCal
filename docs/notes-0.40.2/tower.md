# Shaper tower: changes in 0.40.2 (helper `tower`)

The tower printed on a real printer for the first time on 2026-12-22 (a
CoreXY on Kalico, twice). These six changes come from what that showed.
The changes themselves were checked with unit tests, in the browser against
the mock printer and the real MotionCal service, and in batch mode on stock
Klipper and Kalico. None of them has run on a real printer yet.

## What changed for the user (README text)

* **Writing the file leads straight to the question.** After "The tower file
  is written", **Close** (or Esc) also closes the "Change the input shaper"
  dialog and shows the Input shaper tab with the card "Shaper tower: which
  band looks best?" in view, marked for a moment. In 0.40.1 Close dropped you
  back into the shaper dialog and the card had to be found. The written
  dialog now says in a line of its own where the choice appears. Closing
  sends nothing to the printer; the shaper dialog is closed the way "Not
  now" closes it.
* **Your ticks come back.** The rows ticked in the Tower column are kept per
  run, so "Print another tower" (or opening the dialog again) starts with the
  same ticks. They are kept in the page only, until it is reloaded.
* **The card stands out once the print has finished**: an accent frame and a
  first line "The tower print has finished. Choose the bands that look
  best." Before the print, while it prints and after a cancelled print the
  card is calm.
* **A warning when the print is probably too gentle.** In the setup dialog,
  under "The print": "At N mm/s² this printer may not ring visibly even
  without a shaper, so the bands may all look the same. To see differences,
  use the acceleration you want to test (for example ...)". It appears while
  a rough estimate of the ripple without a shaper is under about 0.03 mm on
  every axis, follows the acceleration field as you type, and never stops
  you. The default acceleration is unchanged (the lowest "max accel" among
  the ticked rows).
* **No "not run on a real printer yet" label** on the tower any more: the box
  in the shaper dialog, the setup dialog, the written dialog, the card, the
  card's help text and the comment at the top of the print file.
* **No pills on the card.** The status pill ("not printed yet" / "the print
  ended; your settings were put back") and the label pill are gone. A way
  back that failed is still said in the console at the end of the print, with
  what could not be put back.
* **The console names the minimum cruise ratio**, which the tower sets to 0
  for the print: what was remembered, what the print uses, and what was put
  back and read back. Example from batch mode:

      MotionCal: tower print started. Remembered: X MZV 48 Hz, Y off, pressure advance 0.055 (extruder), max_accel 9000, minimum cruise ratio 0.4. For this print: pressure advance 0 on extruder, acceleration 6000, minimum cruise ratio 0. MOTIONCAL_TOWER_END puts everything back.
      MotionCal: the tower print ended. Back as they were (read back from the printer): X MZV 48 Hz, Y off, pressure advance 0.055 (extruder), max_accel 9000, minimum cruise ratio 0.4.

  On an old Klipper without a cruise ratio the same places name
  `max_accel_to_decel` instead.

## The low-acceleration estimate: what it is

ripple ≈ acceleration ÷ (2π × f)², per axis, where f is **the strongest
resonance peak this shaper run measured on that axis**: `main_peak.freq` of
the run's shaper test when the results carry it, otherwise the peak with the
highest power in the test's `peaks` list (stored runs, also the mock's, have
`peaks` but often no `main_peak`). It is not the frequency of any recommended
shaper. Axes without a figure are left out; with no figure at all there is no
warning.

* Warned when every axis with a figure is under 0.03 mm (`TWR_FAINT`).
* The example acceleration is the one that gives 0.05 mm (`TWR_CLEAR`) on the
  stiffer axis, rounded up to 500 mm/s², and never above `max_accel` (then the
  sentence says that `max_accel` is the most the printer allows and may still
  show little).
* Both thresholds are mine, set from the one printer that has printed the
  tower: with resonances near 59 and 71 Hz, 3000 mm/s² gives 0.015 to
  0.022 mm (nothing visible on the print) and 10000 gives 0.05 to 0.07 mm
  (clear ringing in the reference band). One printer is thin evidence; the
  text says "rough estimate", "arithmetic, not a measurement".
* The real run on that printer may have had a main peak other than 59 / 71 Hz
  (those are its MZV frequencies, which is what the lead's arithmetic used);
  I have not seen that run's `peaks`.

## Commands and options

No new command or option. Changed:

* `MOTIONCAL_TOWER_BEGIN`, `MOTIONCAL_TOWER_END` and the restore after a
  cancel: console wording as above (`tower_print.limits_text`).
* Service `GET /api/tower/info`: the key `label` is gone
  (`tower_print.LABEL` too).
* The print file's header no longer has the line `; NOT RUN ON A REAL
  PRINTER YET: watch the first print`.

## Edits to shared files

* `web/index.html`, CSS above `/* [css:tower] */`: `.twr-next`, `.twr-fin`,
  `.twr-low`, `.twr-card` (scroll margin, `.twr-done`, `.twr-flash`).
* `web/index.html`, JS above `/* [js:tower] */` only: `TWR_LABEL` removed
  with its four uses; `TWR_FAINT`, `TWR_CLEAR`, `twrKeep`, `twrShowAt`;
  `twrMainHz`, `twrRipple`, `twrLowText`; `twrAttach` / `twrToggle` keep the
  ticks per run; `twrBuild` has `#twrLow` and `show()` fills it; `twrMake`
  drops the form after a successful write (the next setup starts from what
  the service remembers); `twrDone` has the `#twrNext` line and a one-time
  `close` listener; new `twrAfter`; `twrCard` scrolls and marks the card
  when asked; `twrCardDraw` without the pill row, with the finished state;
  help texts `twr_print` and `twr_card`.
  No edit outside my two marker blocks (no change to `offerShaper`).
* No edit to `klippy_extras/motioncal.py`, `motioncal/service.py`,
  `motioncal/webapi.py` or `test/web/run_all.py`.
* Mine, not shared: `motioncal/tower_print.py`, `tests/test_tower_print.py`,
  `test/web/tower_view.py`. `test/web/mock_tower.py` did not need a change.

## Tested

* `python3 -m pytest -q tests/test_tower_print.py`: 100 passed, 1 skipped
  (the read-only-folder case, as root). New or changed: no `label` key and no
  `LABEL`; no "real printer" line in the file header; the cruise ratio in the
  BEGIN and END messages; old Klipper (`max_accel_to_decel` named, no "cruise
  ratio"); `limits_text`; a cruise ratio that does not come back is reported
  as "NOT everything is back … minimum_cruise_ratio is 0, was 0.5".
* `python3 test/web/run_all.py --only tower_view --jobs 1`, default theme and
  `--theme machined`, `--theme clean`: 4 of 4 units pass in each
  (`tower_view` 100 checks). New checks: no label and no pill in the box, the
  setup dialog, the written dialog and the card; the warning's text for
  3000 mm/s² at 59 / 71 Hz (0.015 and 0.022 mm, example 10000), none at
  10000, only while both axes are under 0.03 mm, never above `max_accel`,
  none without a figure; in the dialog the warning appears at 3000, goes at
  10000, and Write stays enabled; the written dialog's own line; Close: both
  dialogs closed, tab is Input shaper, card inside the window, the mock
  printer received nothing new (no `MOTIONCAL_SHAPER_APPLY`,
  `SET_INPUT_SHAPER`, `SAVE_CONFIG`), ticks kept; the card calm before the
  print, while printing and after a cancel, standing out after "ended"; the
  ticks back in "Print another tower"; a second file written and the dialog
  left with Esc: card again, calm (new file not printed).
* Neighbouring units rerun after my page edits: `shaper_save`, `help_view`,
  `help_view@service`, `themes`, `reliability`: pass.
* Batch mode, stock Klipper and Kalico, rig copied to
  `/tmp/build0402/tower/batch/` (`p_s.cfg`, `p_k.cfg`, `t1.gcode`: BEGIN,
  bands, BEGIN twice, END, END again, BEGIN + `SDCARD_RESET_FILE`):
  exit 0, 0 tracebacks, `MC_JSONCHECK ok` on both; the messages above, also
  for "was reset". Logs `t1.s.log`, `t1.k.log`.
* One full `python3 -m pytest -q tests` at the end: all pass (a first run
  showed 7 failures in `tests/test_extruder_tests.py` while that helper was
  mid-edit; gone on the next run).
* Screenshots looked at, three themes:
  `/tmp/build0402/tower/shots_{instrument,machined,clean}/`
  (`tower_setup_low.png`, `tower_written.png`, `tower_after_close.png`,
  `tower_result.png`, `tower_result_finished.png`, `tower_dialog.png`).

## Not tested

* Anything of this on a real printer.
* Whether 0.03 mm is the right line on other printers.
* The finished state from a real print's note (the browser test writes
  `tower_state.json` itself; the note's writing was tested in 0.40.1 and is
  unchanged).

## For the lead

1. **A failed way back is no longer on the card at all** (the owner's instruction: "drop
   both."). It is in the console and in `tower_state.json`. I added nothing
   in its place. If you want it back as a plain sentence in the card's notes
   list, it is one line in `twrCardDraw` (`p.restored===false`).
2. **"Finished" means the print ran to its `MOTIONCAL_TOWER_END`**
   (`how === "ended"`). A cancelled or failed print leaves the card calm and
   says nothing.
3. **The ticks are kept after "Not now" too**, not only after writing a
   file, because that is one mechanism. They never send anything.
4. **`motioncal/tower/__init__.py`** (the generator, not mine) still says
   "Not run on a real printer yet." in its docstring; no user sees it. The
   file header's label line came from `tower_print.header_lines`, not from
   the generator, and is removed there.
5. The README's 0.40.1 section says the tower carries the label and that the
   result card has a status; both sentences need the 0.40.2 wording.
6. The low-acceleration example for the printer that showed this (71.4 Hz on
   X) comes out as 10500, not 10000, because of rounding up to 500.
