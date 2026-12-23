# Extruder driver tune: changes in 0.40.2 (helper `exttest`)

The extruder driver tune ran on a real printer for the first time on
2026-12-22 with 0.40.1 (a TMC2209 extruder driver on a toolhead board,
ADXL345). The changes below come from that run. They were checked with unit
tests, in the browser against the mock printer, in batch mode on stock Klipper
and Kalico, and with null experiments. None of the 0.40.2 changes has run on a
real printer yet.

This work was started by one helper, which a server restart stopped without a
report, and finished by a second. What the second found and did is at the end.

## What changed for the user (README text)

**The extruder driver tune compares lever by lever and names no winner.**
0.40.1 searched for one quietest setting, each stage on top of the last. On
the first real printer that ended with "StealthChop at 0.50 A, 68 % quieter":
the lowest current tried in the quietest mode, which without filament says
nothing about whether the extruder still feeds. It also measured the chopper
timing only at that lowered current. From 0.40.2:

* **Every lever is measured by itself against the settings the driver has**,
  every other setting and the run current as they are, and the starting
  settings are measured again after each lever. The card has one line per
  lever:
  - Mode, at your set current (StealthChop against SpreadCycle);
  - Run current (10 % lower and 10 % higher);
  - Chopper timing; Off time and blank time; Interpolation.
  Each line says how much quieter or louder, or "no useful difference" when
  it is within the run-to-run spread, which the card states (about 5 % on the
  first real run).
* **"Quieter" still needs the closing rounds.** A lever's quietest setting
  that read quieter by more than the spread is measured three more times,
  longer, in turn with the starting settings; only if all three rounds agree
  is it called quieter, and the percentage comes from those rounds.
* **The headline is the result at your set current** and never names a
  change of the run current as the gain, for example: "StealthChop at 0.70 A:
  32 % quieter than SpreadCycle; chopper timing, off time and interpolation:
  no useful difference; the two run-current steps are on the card".
* **StealthChop against SpreadCycle is only tried when you tick it.** Off by
  default: the test can show StealthChop is quieter, not whether it feeds
  reliably.
* **The run current is only tried when you tick it, and then only 10 % below
  and 10 % above your configured run_current**, nothing else. The dialog
  names the two currents in amperes before the start.
  - The step up is left out, with the reason shown in the dialog and on the
    card, when it would be more than Klipper sets on that driver, or more
    than the rated current of the motor chosen for the extruder on the
    Drivers tab.
  - With no motor chosen, the step up is tried, and its row and its Use…
    dialog say that the motor's rated current was not checked and that more
    current means more heat.
  - A driver sets its current in 32 steps. What it really held is shown, and
    is held against the motor's rating again; a step that lands above it is
    taken back and left out.
* **By default the tune therefore compares chopper timing, off time and
  blank time, and interpolation**, at your current and in the mode the driver
  is in. On the first real printer none of those three made a useful
  difference; that is a result too.
* **Use… on a StealthChop row shows what Klipper's documentation says**:
  "Klipper's documentation says SpreadCycle generally gives more torque and
  better positional accuracy than StealthChop, and that StealthChop may or
  may not be adequate for an extruder. If the extruder clicks or
  under-extrudes, switch back to SpreadCycle."
* **The "not run on a real printer yet" label is off the extruder driver
  tune** (tile, start dialog, card, console, the report's summary line). It
  stays on the extruder vibration test, which has not run on a real printer.
* **A result made by 0.40.1 still opens.** It shows the rows it measured,
  without a winner. Typing `MOTIONCAL_ANALYZE RUN=<run>` reads such a run
  lever by lever as far as its order allows; where a lever was not measured
  at the settings at test time, its line says what it was compared with.
* The result table fits the card: Use… is in view without scrolling
  sideways.

Time: with the default boxes at most 34 sets of recordings, about 8 minutes;
fewer when no setting reads quieter (the closing rounds are then skipped).

## Commands and options

* `MOTIONCAL_TUNE_EXTRUDER`: `STAGES` now defaults to
  `chopper,toff,interpolate`. `mode` and `current` must be named
  (`STAGES=mode,current,chopper,toff,interpolate`). Everything else as before
  (`FLOWS`, `QUICK`, `LONG`, `HOLD`, `ACCEL`, `CANDIDATES`, `CHIP`, `TAG`,
  `NO_FILAMENT=1 CONFIRM=1`).
* `MOTIONCAL_EXTRUDER_APPLY CURRENT=`: accepted only from 10 % below to 10 %
  above the `run_current` of printer.cfg, and a higher one never above
  Klipper's limit for the driver or the chosen motor's rated current. The old
  bounds ("never above", "not below 70 %") are gone. Going back to the
  configured current carries no caution.
* Web endpoint `motioncal/extruder_info`, `tune`: new `currents` (`ref`,
  `lo`, `hi`, `left_out`, `motor`, `motor_max`, `driver_max`),
  `stages_default`, `stage_sets`, `base_sets`, `set_seconds` (so the dialog
  shows the time for what is ticked).
* Stored result (`experimental.exttune`): `format: 2`, `levers` (per lever:
  `status` quieter / same / louder / unconfirmed, `text`, `best`, `tried`,
  `rows`, `at`), per row `lever`, `status`, `gain_pct`, `confirmed`;
  `scatter_pct`. `best`, `leader`, `twin`, `gain_pct`, `agree` are gone. A
  result without `levers` is shown the 0.40.1 way, without a winner.

## How it is built (for the next person)

* `motioncal/exp_extruder.py`: `LEVERS`, `DEFAULT_STAGES`; `current_steps()`
  (the two steps and why one is left out), `driver_max_current()` (asks
  Klipper's current helper: the fourth value of `get_current()`, the limit
  `SET_TMC_CURRENT` refuses above; checked in stock Klipper, 4 values, and
  Kalico, 5 values; MotionCal does not work the limit out itself),
  `motor_rating()` (`[motioncal_driver extruder]`: the list motor's
  `max_current`, or the typed-in one), `current_plan()`; `stage_mode()`,
  `stage_current()`; `tune_sequence()` without a leader chain; `claims()`
  (enough to earn closing rounds), `confirms()` and `judge_row()` (the
  verdict); `_legacy_levers()` (reading 0.40.1 runs); `lever_text()`,
  `tune_headline()`; `tune_times()`.
* The hold current is not sent by MotionCal. With no `hold_current` in the
  config Klipper's own rule makes the hold current follow the run current
  (seen in batch: IHOLD 24 / 27 / 30 with IRUN), and it comes back with it.
* Everything the 0.40.1 review fixed is still in place and still tested:
  restore field by field on every exit path, exact baseline registers,
  mode switches at standstill, options checked before anything moves, the
  noise gate ("not measurable with this sensor; nothing can be compared"),
  the honest read-back wording.

## Edits to shared files

* `web/index.html`: CSS above `/* [css:exttest] */` and JS above
  `/* [js:exttest] */` only. No edit outside those two blocks.
* No edit to `klippy_extras/motioncal.py`, `motioncal/webapi.py`,
  `motioncal/runs.py`, `motioncal/analysis/experimental.py`,
  `test/web/run_all.py`, `test/web/mock_moonraker.py`, `tests/test_webapi.py`.
* Mine, changed: `motioncal/exp_extruder.py`, `tests/test_extruder_tests.py`,
  `test/web/extruder_tests.py`, `test/web/mock_exttest.py`.

## Tested

* `python3 -m pytest -q tests/test_extruder_tests.py`: 106 passed. Whole
  suite `python3 -m pytest -q tests`: 971 passed, 4 skipped.
* Browser, `python3 test/web/run_all.py --only extruder_tests,service_view,exp_apply --jobs 2`
  in the default theme, `--theme machined` and `--theme clean`: 8 of 8 units
  each (extruder_tests has six variants). Checks include: both optional
  boxes unticked, the STAGES sent, the two currents named in the dialog, a
  step left out with its reason, the per-lever card and headline, no label on
  the tune and the label still on the vibration test, the Use… dialog's note
  for a StealthChop row and cautions for a +10 % row, a 0.40.1 result
  opening, the table fitting the card.
* Screenshots looked at: `/tmp/build0402/exttest/shots_instrument/`,
  `shots_machined/`, `shots_clean/` (`dialog_tune_<theme>.png`,
  `card_tune_<theme>.png`, `dialog_use_stealth_<theme>.png`,
  `dialog_use_current_up.png`, `card_tune_old_result.png`,
  `card_tune_quiet.png`).
* Batch mode, stock Klipper and Kalico, rigs in
  `/tmp/build0402/exttest/batch/` (`run.sh s|k|sm <gcode> <log>`):
  - `t1.gcode`: vibration test, then the tune with default stages: 0
    tracebacks, driver put back, `MC_JSONCHECK ok`, on both.
  - `t2.gcode`: the tune with all five levers (run current 0.85 A: 0.77 and
    0.94 A tried, "MotionCal does not know this extruder's motor…"), then
    `MOTIONCAL_EXTRUDER_APPLY CURRENT=` at 0.7565 (0.89x) and 0.9435 (1.11x):
    refused; 0.765 (0.9x) and 0.935 (1.1x): taken (IRUN 24 and 30); back to
    0.85; a queued StealthChop row with the Klipper note, put back. 0
    tracebacks on both; the driver's registers after every step are in the
    logs (`MC_EXTSTATE`).
  - `t3.gcode` (stock, `sm`: run_current 0.95 A and the list motor rated
    1.00 A): "+10 % (1.04 A) is left out: it is above the rated current of
    the motor …", only 0.85 A tried; `CURRENT=1.045` refused, `CURRENT=1.0`
    taken (the driver holds 0.979 A).
  - `t4.gcode` (stock): `MOTIONCAL_ANALYZE RUN=20261222-141233` on a copy of
    the real 0.40.1 run: read lever by lever, 0 tracebacks.
* The real run (`/tmp/exttune_seckit/y/20261222-141233`, 110 recordings)
  re-analysed with the new code (`reanalyse_real.py`):
  - Mode: StealthChop at 0.70 A, **27 % quieter** than SpreadCycle in all 3
    closing rounds (0.40.1's card showed 32 % for that row, the mean of all
    four readings; the new figure is from the closing rounds alone);
  - Run current: −14 % (0.60 A) read 32 % quieter, −29 % (0.50 A) read 50 %
    quieter, each one reading, not confirmed;
  - Chopper timing (12 settings) and off / blank time (3): no useful
    difference, compared with SpreadCycle at 0.50 A, because that is where
    0.40.1 measured them; interpolation: no useful difference, compared with
    StealthChop at 0.50 A.
* A synthetic run shaped like that printer (`seckit_like.py`, also a unit
  test): baseline 1164 mm/s², spread 5 %; headline "StealthChop at 0.70 A:
  32 % quieter than SpreadCycle; chopper timing, off time and interpolation:
  no useful difference; the two run-current steps are on the card"; Run
  current line "−10 % (0.63 A): 22 % quieter in all 3 closing rounds; +10 %
  (0.77 A): read 25 % louder". The −10 % level is ASSUMED (a power law
  through the measured 0.60 and 0.50 A levels); no real printer has measured
  ±10 %. With the default stages the headline is "chopper timing, off time
  and interpolation: no useful difference".
* Null experiments (every driver state identical):
  - the tune's real order and verdict replayed on made-up scores, 20 000
    tunes per spread (`null_replay.py`, `null_replay.txt`): a lever called
    quieter in 0.000 to 0.100 % of tunes, any lever in 0.000 to 0.175 %
    (spreads 3 to 15 %). Closing rounds are started in up to 41 % of such
    tunes (that costs time, not truth). With a real 32 % gain in the mode
    only: mode confirmed in 99.96 %, no other lever named;
  - the whole pipeline (`nulltune.py`, the 0.40.1 reviewer's rig adapted:
    real `run_tune` and `analyze_tune`, ADXL345-like noise, the same
    300 mm/s² motor signal in every state, all five levers): 60 tunes, every
    lever "no useful difference" in all 60, everything put back in all 60.

## Not tested

* Any of this on a real printer. In particular the +10 % step on a real
  TMC2209 (what the driver really sets, the heat), and whether ±10 % of
  current is measurable there at all (the real run saw 32 % at −14 %, so
  −10 % should be).
* The driver limit on drivers other than the TMC2209 in Klipper itself (the
  call is the same; read in tmc2130.py and tmc2209.py of both firmwares, run
  only with the TMC2209).
* A typed-in ("custom") motor in batch mode (unit tests only).
* An independent review of the reworked tune. The 0.40.1 version had one;
  this rework has not.

## For the lead

1. **27 % against 32 %.** The owner was told "StealthChop at 0.70 A: 32 %
   quieter". Read the new way, his run says 27 % (closing rounds only). Both
   are from the same recordings; the card now shows the closing-round figure.
2. **Use… on old rows.** On a 0.40.1 result, Use… on a row at 0.50 or 0.60 A
   is refused by the command with the plain reason (outside ±10 %). The
   buttons are still drawn.
3. **Rows that read quieter but had no closing rounds** (only a lever's
   quietest setting gets them) are shown in amber as "read N % quieter: one
   reading, not confirmed". They are not a verdict and the lever line does
   not count them.
4. **The −10 % step can be called "quieter"** on the Run current line (it
   has closing rounds like any lever). The headline never names it. Its Use…
   dialog carries the lower-current caution.
5. `CURRENT_SLACK = 0.035`: a step whose nearest driver value lies more than
   13.5 % from the set current is left out. My predecessor's choice, kept.
6. The module docstring and help say the tune "first ran on a real printer
   on 2026-12-22 (0.40.1)". That is from the owner's report file, which I read.

## What the second helper found and did

Found on disk, already written by the first helper and passing: the whole
Python side of items 7 and 8, the page blocks, the mock, the browser test
(6 of 6 variants), 105 unit tests, screenshots, the score-level null replay.

Completed by the second helper:
* the result table was wider than the card (Use… out of view): short lever
  names in the table, wrapping in three columns, and a browser check;
* three console wording flaws: "0.85 A are tried" for one step (and the
  reason for the step left out was not said in the console), "the two
  run-current steps" in the headline when one was tried, and the
  lower-current caution when going back to the configured current; a unit
  test for each (106 unit tests);
* all of the verification listed under "Tested" was run again on the final
  code: three themes, batch on both firmwares incl. the bounds and the
  known-motor case, the re-analysis of the real run, `MOTIONCAL_ANALYZE` on
  it, both null experiments.

## After the independent review of 0.40.2

Status log (replaced by the finished text at the end):

* started: reading docs/notes-0.40.2/review-ext.md and the current-handling code.
* read both firmwares' current helpers (tmc2130.py, tmc5160.py, tmc2240.py,
  tmc.py SET_TMC_CURRENT). Written so far in exp_extruder.py: new
  current_steps() (10 % as a ceiling, steps found by asking a held_of()
  function, whole-mA requests), stage_current() with cur_held; CURRENT_SLACK
  removed; UP_DRIVERS. Next: predict_current(), restore, apply bounds.
- 16:01 exp_extruder.py now has predict_current(), requested_current(), _current_to(), request_for(), current_check(), the origin note, _gfloat; apply_state/restore/current_step/_apply/_save_precheck/cautions rewired; page label, Use request and help texts edited. Module parses; tests and mocks NOT updated yet (next).
- 16:08 tests/test_extruder_tests.py updated (fake driver now does the firmware's arithmetic incl. a Kalico-like variant); all its tests pass again. Still to do: tests against the REAL firmware helpers, NaN for the other options, Stop at the steps, autotune config; browser mock + web tests; batch runs on both firmwares.
- 16:13 tests: tests/test_extruder_tests.py 113 pass; new tests/test_extruder_firmware.py + tests/fw_current_probe.py run the code against the REAL helpers of stock Klipper and Kalico (139 + 167 checks, 0 failed; Kalico driver_CS: every request the firmware would shut down on is refused first). Next: browser mock and web tests, then batch on both firmwares.
- 16:25 browser tests pass in all three themes (extruder_tests + variants, service_view, exp_apply). Batch rig /tmp/build0402/exttest/rig2 (mk.sh, run.sh, check.py, check.out): 18 of 20 cases OK on stock + Kalico (TMC2209 x4 configs, TMC5160, TMC2240, Kalico driver_CS x2, autotune, motor near rating; after-save case separately); the 2 not OK are TMC2130, where the firmware's own periodic check shuts batch mode down (pretend chip answers CS_ACTUAL 0) after the tune had finished and restored. Next: full unit suite, notes, report.

### Outcome (review of 0.40.2, docs/notes-0.40.2/review-ext.md), finding by finding

How it works now: before any run current is written, MotionCal asks the
firmware's own current arithmetic (the helper's `_calc_current`, on a copy of
the helper whose printer cannot be shut down and whose fields cannot be
written) what the driver would hold for the request. `predict_current()`.

| # | Finding | Status |
|---|---|---|
| 1 | BLOCKER, Kalico TMC5160/2240 with `driver_CS`: the +10 % step shuts the printer down | Fixed. A request the firmware would shut down on raises inside the copy and is never sent. The step up is also only tried on TMC2208/2209 for now (`UP_DRIVERS`); other drivers get the step down and the reason. |
| 2 | BLOCKER, Kalico TMC5160/2240: the restore re-asks the read-back, which lands lower | Fixed. The start is put back by what was ASKED for (Kalico's `actual_current`), then compared field for field (IRUN, IHOLD, vsense, GLOBALSCALER, current_range); a field that differs is written by itself. Nothing is written when the current was not changed. The same is used between the rows of a tune. |
| 3 | BLOCKER: `MOTIONCAL_EXTRUDER_APPLY CURRENT=nan` shuts stock Klipper down | Fixed. nan/inf are refused for CURRENT and for every float option of both tests (HOLD, ACCEL, FLOW_MIN/MAX, LINE_WIDTH, LAYER_HEIGHT, FLOWS) before anything moves or is written. `_set_current` refuses them too. |
| 4 | "+10 %" was the nearest step, up to 13.5 %; APPLY had no limit on what is held | Fixed. 10 % is a ceiling on what the driver HOLDS, for the tune and for Use…. The steps are the furthest holdable currents inside it; console, dialog, rows and result show the real current and the real percentage. |
| 5 | The motor-rating guard acted after the write | Fixed. Decided from the worked-out held current before the write; the after-the-write check is gone. |
| 6 | Cautions compared with the live state, not printer.cfg | Fixed. Use… compares what the driver holds with what it holds for the run_current of printer.cfg. |
| 7 | NOTE: repeated saves walk the current up 10 % at a time | Changed differently from "require a motor": when a current above the configured one is saved, the earlier value is kept in `extruder_current.json` in the data folder; while printer.cfg still holds the saved value, the step up and Use… stay within 10 % of the earlier one, with the reason shown. A value typed into printer.cfg by hand starts fresh. |
| 8 | NOTE: a tune started while another current is in use labelled its steps against the live current | Fixed. While the driver does not hold what the configured current gives, no current step is tried, and the reason is said. |
| – | `analyze_tune` AttributeError with no "exttune" | Not a fault in MotionCal: it returns None there (the callers handle that); the error was in the review script, which called `.get` on the None. `meta=None` no longer raises either. |
| – | Dialog: "0.98 A is within the rated current" then left out | Gone with finding 5: the dialog now names the held current that was worked out. |

### What was run after the fixes

- `python3 -m pytest -q tests`: 1018 passed, 4 skipped (whole suite, other helpers' work included). `tests/test_extruder_tests.py`: 113 tests.
- New `tests/test_extruder_firmware.py` + `tests/fw_current_probe.py`: the code against the REAL current helpers of stock Klipper (9ef7a5b) and Kalico (fb4e09b): 139 + 167 checks, 0 failed. Per driver and config: worked out = what SET_TMC_CURRENT then does (43 to 179 requests each); nothing written and no shutdown while working it out; nan/inf/0/negative never sent; steps inside 10 % as really held; start back bit for bit incl. what the helper remembers; restore with nothing changed writes nothing. On Kalico with `driver_CS` 31 to 40 of the requests would shut the firmware down, and each was refused first. Skipped where the trees are absent.
- Browser: `extruder_tests` (6 variants), `service_view`, `exp_apply` pass in the default, machined and clean themes.
- Batch (rig `/tmp/build0402/exttest/rig2`, `check.out`): all five stages + nan/inf + out-of-bound + down/up/back, on stock and Kalico: TMC2209 at 0.70 and 0.85 A with 0.110 and 0.100 ohm, TMC5160, TMC2240, Kalico TMC5160 `driver_CS: 7` and TMC2240 `driver_CS: 25`, a config with `[autotune_tmc extruder]`, a motor near its rating. 18 cases: 0 tracebacks, 0 shutdowns, fields and helper record identical before and after the tune and after going back. Default stages: no current command at all. After a saved step up: the next tune tries only the step down, Use… above is refused.

### Not done / limits

- TMC2130 cannot be run end to end in batch mode on either firmware: the firmware's own periodic driver check shuts down on the pretend chip (CS_ACTUAL 0) about a second after the motor is enabled. The tune had finished and restored by then; its arithmetic is covered by the probe.
- Nothing here ran on a real printer. A real TMC5160/TMC2240 extruder has not been tried at all.
- The null replay (false-claim rate) was not rerun: the verdict code was not touched.
- The 0.40.1 review's findings 4 and 8 to 14 were not re-reviewed; their code is untouched apart from the option parsing, and their tests pass.
- The step up on TMC5160/TMC2240/TMC2130 is left out, not solved.
- README.md still says nothing of this (the lead's file). Words for it: the two currents are the driver's steps nearest to 10 % that stay within 10 %; the higher one only on TMC2208/2209.

Files changed in this round: `motioncal/exp_extruder.py`, `web/index.html` (ext blocks only: tick-box label, Use… request, help texts), `tests/test_extruder_tests.py`, `tests/test_extruder_firmware.py` (new), `tests/fw_current_probe.py` (new), `test/web/mock_exttest.py`, `test/web/extruder_tests.py`, `test/klipper/mc_ext_call.py` (rig only). Copies from before: `/tmp/build0402/exttest/*.before_review2.py`.
