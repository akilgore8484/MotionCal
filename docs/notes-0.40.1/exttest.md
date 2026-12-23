# Extruder tests: build notes for MotionCal 0.40.1 (helper `exttest`)

Both tests are experimental and carry the label "not run on a real printer
yet" on their tiles, dialogs, cards and console lines. Nothing in these notes
was measured on a printer.

The first version was reviewed independently (`docs/notes-0.40.1/review-ext.md`).
The review found five blockers and four should-fix items. Everything below
describes the code after that rework; the section "After the independent
review" lists each finding and what was done about it.

## What the feature does (plain words, for the README)

**Extruder vibration test** (Experimental tab, "Extruder vibration").
With the filament out and the hotend cold, MotionCal moves the toolhead to
the middle of the bed, leaves it standing, and turns the extruder motor alone
at the speeds it runs at while printing: twelve flow rates from 2 to 35 mm³/s
by default, worked out from your `[extruder]` section (rotation_distance,
gear_ratio, microsteps, full_steps_per_rotation, filament_diameter). At each
flow the motor turns one way and back, so the filament position ends where it
started. The toolhead's accelerometer records, and the result shows:

* how much the toolhead shakes in time with the motor's rotation at each flow
  (once, twice and four times per electrical cycle; four times is the
  full-step rate), against what sensor noise alone reads and against the
  level a line has to pass to count as seen (three times that noise);
* how strong a vibration would have to be for this sensor to see it at all
  ("above about N mm/s²"), taken from the recording's own noise reference;
* the flow rates where it is worst, with the wall speed that flow belongs to
  at your line width and the frequency. Only lines that were seen are named;
* arithmetic, labelled as such: how much wall is laid down while the motor
  passes one electrical cycle, half a cycle and one full step. For an
  Orbiter-like extruder (4.69 mm of filament per motor turn) and a
  0.45 x 0.2 mm line that is 2.77, 1.39 and 0.69 mm. These distances do not
  change with print speed and do change with line width, which is the test to
  make on a print;
* the plain statement that this shows how much the motor shakes the toolhead
  with no filament, and cannot prove that this is what is seen on a print.

The result is one of three: lines were seen (worst flow, frequency, spacing);
the sensor reads more overall while the motor turns but nothing in time with
the motor was found (said so, no flow, no spacing); or "not measurable here".

**The test may well report "not measurable" on a real printer.** An ADXL345
at 3200 samples per second has about 160 mm/s² rms of its own noise on X and
Y and 240 on Z (its datasheet: 0.75 and 1.1 LSB rms at 100 Hz output rate,
3.9 mg per LSB, growing with the square root of the rate; checked in the
datasheet for this rework). With the default 1.5 s at speed a line has to be
above about 45 mm/s² to be seen. A small geared extruder motor may shake the
toolhead less than that. The card then says so, with the number, and that
this does not show the motor is quiet. "Long, more sensitive" (four times as
long at each speed, about 3 minutes instead of 1) halves that number.

It takes about a minute, changes nothing in the driver, and needs no Trinamic
driver.

**Extruder driver tuning** (Experimental tab, "Extruder driver tuning").
Same conditions. Driver settings are tried in stages at a few flow rates (the
ones at which the latest vibration test saw the motor most, else 4, 9 and
18 mm³/s) and ranked by the same measurement:

0. the settings the driver has are measured twice. The vibration lines seen
   in both are the reference lines. When there is none, the test ends here:
   "the motor's shaking is not measurable with this sensor; nothing can be
   ranked". On a real printer that may well happen;
1. StealthChop against SpreadCycle, each at the run current and at 85 % and
   70 % of it (never above the run current);
2. chopper timing (hstrt x hend, the X/Y driver test's grid) around the best
   SpreadCycle state, because hysteresis acts in SpreadCycle;
3. off time and blank time (toff 3/4/5, the TBL values the driver's datasheet
   recommends), only where MotionCal's driver rules put the estimated chopper
   frequency inside the datasheet's band;
4. interpolation on and off at the leader;
5. closing rounds: the leading row, the settings at test time and, when the
   leader lowers the current, the same settings at the full current, three
   times each, in turn, twice as long at speed.

The starting settings are measured again after every stage. While searching,
a row that changes fewer settings is carried on whenever it is within the
spread of the quietest (1.5 standard errors of the difference). Only the
closing rounds decide the verdict: a clear win needs the row to be quieter in
every one of the three rounds and by more than four times the uncertainty of
the difference, on every sensor; the percentage in the verdict comes from
those rounds. A lower current is named only when it clearly beats the same
settings at the full current; otherwise the full-current row is named.
Otherwise the card says "not a clear win" and that nothing in it is a reason
to change the driver.

Every setting is put back when the test ends, is stopped or fails, each one
by itself and with one retry, and the outcome is printed whatever happened.
"Use…" on a row sets only what that row changes and puts it on the waiting
list; a row already waiting is put back completely first. Saving writes
`driver_toff/hstrt/hend/tbl`, `stealthchop_threshold`, `run_current`,
`interpolate` to the extruder's driver section, only those that change.
"SpreadCycle" saves `stealthchop_threshold: 0`, which is what was measured:
SpreadCycle while the motor turns, StealthChop only while it stands (said in
the dialog, the help and on the console). Where TMC Autotune manages the
extruder the dialog offers to switch it off; the `driver_*` values it had set
and the mode the driver runs in are kept, other speed thresholds (CoolStep,
high-speed mode) are not, and the dialog lists them.

About 9 minutes estimated with everything ticked (at most 37 sets of
recordings at three flow rates; the pretend printer needed under 7); each
stage can be unticked, "Quick" roughly halves it, "Long, more sensitive"
doubles the time at speed.

Rows that lower the current or use StealthChop carry a caution, on the card
and in the Use… dialog: less current also pushes less, and StealthChop
regulates the current more slowly; with no filament the test cannot tell
whether either still feeds reliably while printing.

**Safety, both tests.** The start dialog's Start button stays greyed out until
"The filament is out of the extruder" is ticked (console: `NO_FILAMENT=1`
together with `CONFIRM=1`). MotionCal refuses, before anything moves and
before a run is started, and again at the start of the run: when a filament
switch sensor reports filament; when the hotend heater has a target, the
hotend is at or above the extruder's own `min_extrude_temp`, or its
temperature cannot be read; while printing; while another test runs; when
`[extruder]` has no motor of its own; and for every option that cannot be
run. Filament sensors of other kinds (width sensors, third-party ones) are
named as "not checked by MotionCal". Speed, acceleration and distance stay
within `max_extrude_only_velocity`, `max_extrude_only_accel` and
`max_extrude_only_distance` (0 there is a refusal). Nothing is heated.

### Proposed README wording (the README is the lead's file; not touched)

> **Extruder vibration and extruder driver tuning (experimental, not run on
> a real printer yet).** Both turn the extruder motor alone, cold and with
> the filament out, and measure with the toolhead's accelerometer how much
> that shakes the toolhead. Be prepared for the answer "not measurable": an
> accelerometer on the toolhead is a noisy sensor and an extruder motor is a
> small source of vibration, so on a real printer the motor's vibration may
> well lie below what the sensor can see. The result then says so, with how
> strong a vibration would have had to be, and concludes nothing; it does
> not mean the motor is quiet. "Long, more sensitive" halves what the sensor
> needs. A driver setting is only called a clear win when it was quieter in
> three closing rounds against the settings you had, and a lower run current
> is never credited by itself. Neither test can prove that what it measures
> is what you see on a print: only a print before and after can.

## Commands and options

* `MOTIONCAL_TEST_EXTRUDER [FLOW_MIN=2] [FLOW_MAX=35] [STEPS=12] [HOLD=1.5]
  [LONG=1] [ACCEL=500] [LINE_WIDTH=] [LAYER_HEIGHT=0.2] [CHIP=] [X= Y= Z=]
  [TAG=] NO_FILAMENT=1 CONFIRM=1`
  Run tests `drivers`, `extruder`; raw files `raw/ext_*.npz`; result in
  results.json under `experimental.extruder`; summary line in the report.
  HOLD up to 10 s; LONG=1 is four times HOLD (10 s at most). A flow that needs
  more than max_extrude_only_velocity, or that cannot get 8 electrical cycles
  at speed within twice HOLD, is left out with the reason.
* `MOTIONCAL_TUNE_EXTRUDER [FLOWS=a,b,c] [STAGES=mode,current,chopper,toff,
  interpolate] [QUICK=1] [LONG=1] [CANDIDATES=toff:hstrt:hend[:tbl];...]
  [HOLD=1.0] [ACCEL=500] [CHIP=] [TAG=] NO_FILAMENT=1 CONFIRM=1`
  Run tests `drivers`, `exttune`; raw files `raw/exttune_*.npz`; result under
  `experimental.exttune`. LONG=1 is twice HOLD. Supported by Klipper's
  tmc2209 (the target), tmc2208, tmc2130, tmc5160, tmc2240 sections; tmc2660
  and tmc5262 are refused with the reason; no driver section: refused.
* `MOTIONCAL_EXTRUDER_APPLY [TOFF= HSTRT= HEND= TBL=]
  [MODE=spreadcycle|stealthchop] [CURRENT=] [INTERPOLATE=0|1]
  [QUEUE=1|SAVE=1] [AUTOTUNE_OFF=1] [INCLUDES=1] [REQ=]`
  Waiting-list item: kind `extruder`, key `extruder`, with `want`
  ({section: {option: value}}, including the mode kept when autotune goes
  off) so the include-file helper can show the lines in the way beforehand.
  Refused: CURRENT above the configured run_current or below 70 % of it, a
  chopper timing the tune itself leaves out (TOFF 1 with a short TBL, a
  chopper frequency outside the datasheet's band), StealthChop at a current
  below the driver's IRUN minimum (set back, then refused).
* Web: commands `test_extruder`, `tune_extruder` (both accept `LONG`),
  `extruder_apply`; endpoint `motioncal/extruder_info`.
* Small file `<data_dir>/extruder_worst.json`: run id and the flows at which
  the latest vibration test saw the motor (empty when it saw none).
* No new printer.cfg options.

## How the motor is run (read in the source, then proved in batch mode)

`force_move.manual_move(stepper, dist, speed, accel)`, the function behind
STEPPER_BUZZ. Read on 2026-12-22 in stock Klipper 9ef7a5b and Kalico fb4e09b:
identical function in both. The reviewer read the same code and found the
motion correct (step counts from the MCU command stream, both trees).

* The stepper is taken by name, `force_move.lookup_stepper("extruder")`. On
  Kalico an `[extruder]` without a motor answers `extruder_stepper` with the
  first synced `[extruder_stepper]`; that is refused, not used.
* For the length of the move the stepper is on force_move's own motion queue
  with a plain one-axis kinematics, then put back. Pressure advance plays no
  part, and the cold-extrusion check is not on this path.
* It returns when the move is queued, not when it is finished. The tests
  wait with `wait_moves()` before reading samples or changing a setting.
* The motor is switched on as STEPPER_BUZZ does and off again only if the
  test switched it on.
* Per recording the step history shows the motor going out by exactly the
  planned distance and back to 0; an extrusion move after either test lands
  on the exact step (-682 for 1 mm, -1365 for 2 mm) on both trees.

**Filament motion sensors.** `filament_motion_sensor` reports a runout when
the motor turns without encoder pulses. The tests retract first and return,
and every enabled motion sensor is switched off with `SET_FILAMENT_SENSOR
SENSOR=<last word of its section> ENABLE=0` for the test and back on in the
same clean-up that restores everything else.

**`stealthchop_threshold` as Klipper reads it** (tmc.TMCStealthchopHelper,
same in Kalico): no option = StealthChop gate closed; `0` = gate open with
TPWMTHRS at its maximum (StealthChop only while standing, SpreadCycle while
turning); a large value = TPWMTHRS 0 (StealthChop at every speed); a value in
between = a speed threshold. The starting state carries its exact register
values; every re-measurement of it and the restore write exactly those.

## After the independent review (2026-12-22)

Rigs and logs for all of this: `/tmp/build0401/exttest/rev/` (the reviewer's
`go.sh`, `run.sh`, sequences and `sim/` scripts copied there; `case.sh`
resets a rig and runs it). Module and tests as they were before:
`rev/exp_extruder.before_review.py`, `rev/test_extruder_tests.before_review.py`.

| # | Finding | Done | How it was proved |
|---|---------|------|-------------------|
| 1 | Use… twice then put back left StealthChop at reduced current | **Fixed**, reviewer's fix: a waiting row is put back completely before the next is applied; `put_back` restores every setting of `before` (current and exact mode registers included), reads back, and raises when it does not agree. Added: trying a row "until restart" while one waits takes the waiting one off the list (it is no longer in use) | `t12.gcode` on both trees: after the second Use… the driver is the start plus hstrt 2 / hend 3; after Put back: spread, 0.857 A, irun 27, tpwmthrs 1048575. Unit tests `UseIt.test_use_twice…`, `…even_what_the_last_row_did_not_name`, `…not_confirmed_is_an_error`, `…takes_the_waiting_one_off_the_list`. Browser: second Use… |
| 2 | Kalico, `[extruder]` without its own stepper: shutdown | **Fixed**, reviewer's fix: stepper by name, refusal when missing. Every command of mine now ends on a command error only; anything unexpected is logged and turned into one after the clean-up | `t6.gcode` on `nostep_k` and `nostep_s`: "this printer has no [extruder] with a motor of its own. Nothing moved", 0 shutdowns. Unit tests `Safety.test_an_extruder_without_a_motor…`, `Hardening.test_nothing_but_a_command_error_ever_leaves_a_test` (KeyError from enable, a failing move, no samples, a crash in the analysis; both tests) |
| 3 | Threshold baseline measured as another state | **Fixed**, reviewer's fix: the baseline carries `raw_mode`; `apply_state` reads what Klipper holds, writes the difference, reads back and raises when mode, fields or current are not what was asked; with a threshold baseline a real SpreadCycle state is measured before the chopper stage | `t3.gcode` (`stealthchop_threshold: 5`): TPWMTHRS 220 is written back before each re-measurement of the start (5 writes of 220 in the log on each tree, the last being the final restore), chopper rows run with 1048575. `t4.gcode` (no option): re-measured with en_spreadcycle 1. Unit tests `WholeTune.test_a_speed_threshold_baseline…` (every recording's registers match the state it is filed under), `…without_a_threshold_option…`, `…did_not_take_stops_the_tune` |
| 4 | Verdict from noise | **Fixed**, reviewer's fix: flow, frequency and spacing only from seen lines, ranked by them; overall-only and nothing-at-all are separate verdicts; no worst flows written without seen lines | Reviewer's `sim/t_verdict.py`: A "Not measurable here…", B and C "…nothing in time with the motor's electrical cycle was found… no spacing". Unit tests `Analysis.test_vibration_that_is_not_in_time…`, `…only_lines_that_were_seen_are_ranked` |
| 5 | Noise called a clear win; named row not the confirmed one | **Fixed**; (a) and (b) as suggested, (c) as suggested with one addition. (a) reference lines must be seen in both of two baseline measurements, else "not measurable"; (b) clear only for the row measured in the closing rounds, on those rounds alone, three rounds, every round agreeing and t > 4; (c) the search carries on the row with fewer changes within 1.5 standard errors, and a lower current is measured against its full-current twin in the closing rounds | Score-level replay (`rev/sim/fastjudge.py`, real `tune_sequence` and `judge_closing`), 20 000 tunes each, every state identical: clear wins 0.000 % (spread 0.03), 0.000 % (0.05), 0.065 % (0.075), 0.110 % (0.10), 0.195 % (0.15), quick 0.075 %. Before: 2.1 to 2.9 %. Full pipeline (`rev/sim/nulltune.py`, real `run_tune` + `analyze_tune`, ADXL noise, identical states): 260 tunes at line sizes 0, 45, 60, 80, 150 mm/s²: 0 clear, driver restored every time, 89 of them ended as "not measurable". With StealthChop truly 30 % quieter and nothing else: clear in 99.96 % (spread 0.05) and 92.7 % (0.075); a lower current named in 0 and 2 of those (before: together with interpolation, 76 %) |
| 6 | One failed write stopped the restore; nothing on the console | **Fixed**, reviewer's fix: one write per setting, current and mode first, one retry each; the outcome is printed before anything is raised; not restored raises "NOT put back completely… Restart Klipper", naming what and the error the test had ended on | Reviewer's `sim/t_restore.py` (restored: True after one failed write) and `t_restore2.py` (console line "extruder driver: NOT everything could be put back…", raised with the list). Unit tests `WholeTune.test_one_write_that_fails_once…`, `…cannot_be_put_back_does_not_stop_the_others_and_is_said` |
| 7 | APPLY accepted what the tune rules out | **Fixed**; one part differently: `chop_ok` on the merged state and CURRENT below 70 % of the configured run_current are refused before anything changes; StealthChop under the IRUN minimum is found after the write and undone (the IRUN a current gives is Klipper's arithmetic per driver; I did not copy it) | `t10.gcode` both trees: "toff 1 needs tbl 2 or more", "CURRENT may not be below 0.59 A", nothing written for either. Unit tests `UseIt.test_what_is_refused`, `…below_the_drivers_irun_minimum_is_undone` |
| 8 | Autotune off did not keep the mode; dialog said it kept everything | **Changed differently**: the mode is saved (`stealthchop_threshold` 999999, 0, or the speed that gives the live TPWMTHRS by Klipper's own formula) when printer.cfg does not already give that mode. Saving it "always", as suggested, would rewrite an option that already says the same, and would run into an included file for nothing. Other thresholds are listed in the dialog as "not kept" like the X/Y dialog, printed on the console at Use…, and the sentence is corrected | `t13b.gcode` + `t14.gcode` both trees: driver put in StealthChop as autotune would, save with AUTOTUNE_OFF=1 writes `stealthchop_threshold = 999999`, after the restart mode "stealth", tpwmthrs 0; console "NOT kept… TCOOLTHRS is 120 now". Unit tests `UseIt.test_switching_autotune_off…`, `…speed_threshold_saves_that_speed`, `…already_gives_the_mode`. Browser: autotune variant |
| 9 | Options checked after the run had started | **Fixed**, reviewer's fix: `precheck` parses and plans everything (`parse_test`, `parse_tune`, the sensor names, CANDIDATES); the run parses again. Added: CANDIDATES of which none can be tried is refused there too | `forbid.gcode` (reviewer's t8) and `cand.gcode` (t9), both trees: every refusal ends "Nothing moved", no "run …" line, no run folder. Unit test `Safety.test_every_option_is_checked_before_anything_starts` (13 options) |
| 10 | Read-back wording; DRV_STATUS | **Fixed** for the wording: the text says the chopper settings and the mode switch come from the chip, the current and the speed threshold from Klipper's record. `vsense` is compared. **Changed differently** for DRV_STATUS: it is read at standstill and reported (mode and current scale), and a disagreement is said, but it does not make the restore "failed": what DRV_STATUS shows at standstill has not been compared with a real driver | Unit tests `Hardening.test_the_chip_itself_is_asked…`, `…at_standstill_is_information_not_a_failure` |
| 11 | Sensitivity far below what the rigs assumed | **Fixed**: unit fakes, the batch accelerometer and the browser mock use 160 / 160 / 240 mm/s² with whole-LSB readings; the card states the detection floor; HOLD up to 10 s, LONG=1 and the tick box with its time; the closing rounds hold twice as long; README wording above | Reviewer's `sim/t_measure.py` unchanged in its figures (50 mm/s² seen 18 to 19 of 20, 20 mm/s² never). Unit test `Measuring.test_what_an_adxl345_can_and_cannot_see` (4 x the time: floor below 0.65 x). Browser: quiet variant |
| 12 | No Nyquist check | **Fixed**, reviewer's fix: a line above 0.45 x the measured sample rate is left out and said | Reviewer's `sim/t_edge.py` (my copy prints "LEFT OUT"): both cases. Unit tests `Measuring.test_a_line_above_the_sensors_range…`, `Analysis.test_lines_out_of_the_sensors_reach_are_said` |
| 13 | 8-cycle rule capped at 2 x HOLD | **Fixed**, reviewer's first option: such flows are skipped with the reason (and how to get them back); `measure` also never calls a line seen with fewer than 6 cycles in the window | Unit tests `Planning.test_a_flow_that_cannot_get_eight_cycles…`, `Measuring.test_too_few_cycles_never_count_as_seen` |
| 14 | Smaller points | **Fixed**, all six: max_extrude_only_distance 0 refuses; a Stop before the first measurement gives "ended before anything was measured"; an unreadable hotend refuses; other sensor kinds are named "not checked by MotionCal", and the sensor's last word is used; the SpreadCycle wording; the current is not sent again when the driver already holds it (12 current writes in the full tune on Kalico, where the review counted 21 of 0.600 alone), and rows carry the driver's real current (0.61 A) | Reviewer's `sim/t_stop0.py`; unit tests in `Planning`, `Safety`, `WholeTune`, `UseIt` |

### Still open

* Nothing here has run on a real printer. In particular: whether an ADXL345
  on a real toolhead sees an Orbiter's motor at all; real UART writes and
  their timing; the StealthChop warm-up; what DRV_STATUS shows at standstill
  (which is why it is information only).
* The real klipper_tmc_autotune was not run; the rig's stand-in sets chopper
  fields and TCOOLTHRS. That the real one also sets TPWMTHRS and the
  StealthChop switch is the reviewer's knowledge; the mode-keeping was proved
  by setting TPWMTHRS by hand before the save.
* With a real gain present, about 4 to 5 % of the clear wins still name a row
  that also has interpolation switched off although that does nothing (700 of
  19 992 and 919 of 18 534 in the replay). The gain named is real; the extra
  setting is not. Widening the margin further costs real secondary gains
  (measured in `rev/sim/margin.py`), so I stopped at 1.5 standard errors.
* The full-pipeline null experiment is 260 tunes; the figure "under 0.2 %"
  rests on the score-level replay, which assumes normally distributed scores.
* `MOTIONCAL_EXTRUDER_APPLY CURRENT=0.8505` is accepted (within 1 mA of the
  configured 0.85; same IRUN).
* When the waiting list is saved with autotune going off, the "not kept"
  thresholds are printed at Use… time and shown in the dialog, not again at
  the save: that would be a line in `cmd_MOTIONCAL_SAVE_PENDING`, which is
  the include-save helper's region.
* Drivers other than the TMC2209 inside Klipper, dual carriage, printers
  `_guard` refuses: as before, not tested.

### What the Use… path needs from the include-save code

Nothing new. It calls `ml._in_includes(files, section, options)` with the
options it will write (now including `stealthchop_threshold` when the mode is
kept with autotune off), hands `want` with the waiting item, and uses
`cfgsave.pending_load / pending_add / pending_store / begin / finish /
find_section / comment_out / driver_plan / threshold_changes` as they are.
`cfgsave.py`, `incsave.py` and the save-pending region were not edited.
Checked against the helper's current code with `t15.gcode` on both trees
(save with INCLUDES=1, five lines commented out in nitehawk-36.cfg, values
saved).

## Decisions I took (the lead may overrule)

* **Hot nozzle.** Refused when the heater has a target above 0, the hotend is
  at or above `min_extrude_temp`, or the temperature cannot be read.
* **What is ranked.** Vibration in time with the motor's rotation (lock-in at
  1x, 2x, 4x of the electrical frequency), and only lines seen above the
  sensor's noise. Overall vibration and the standstill floor are recorded and
  shown.
* **Own choices in the judging** (constants in `exp_extruder.py`): SEEN 3,
  PICK_MARGIN 1.5, CLOSING_ROUNDS 3, CLOSING_HOLD 2, T_CLEAR 4, MIN_SCATTER
  0.05, CURRENT_FLOOR 0.70, NYQUIST_SHARE 0.45, HOLD_MAX 10 s, LONG_FACTOR 4.
  None is from a datasheet.
* **Online scoring.** Computed in a worker thread from the recording just
  taken; the result card comes from the analysis process, from the raw
  files, with the same functions and the reference lines stored in the run.
* **StealthChop warm-up.** After switching to a state that is not SpreadCycle
  the motor stands 0.25 s and turns 400 full steps out and back before the
  recordings. A StealthChop row under the driver's IRUN minimum is left out.
* **Motor afterwards:** left as found.

## Edits to shared files

First pass, unchanged since: `klippy_extras/motioncal.py` (command names, one
`elif` in `_execute_tests`, three commands and `extruder_info()`, one loop in
`cmd_MOTIONCAL_SAVE_PENDING`, one `elif` in `cmd_MOTIONCAL_DISCARD_PENDING`),
`motioncal/analysis/experimental.py`, `motioncal/runs.py`,
`test/web/mock_moonraker.py`, `test/web/service_view.py`,
`tests/test_webapi.py`.

In the rework, all with small edits:

* `motioncal/webapi.py`: `LONG` added to the allowed arguments of
  `test_extruder` and `tune_extruder`.
* `web/index.html`, only inside my block above `/* [js:exttest] */`: help
  texts; the "Long, more sensitive" box; sensors "not checked"; the chart
  (three lines, the noise reference and the level a line must pass); the
  detection floor; the four outcomes of the tune card; the Use… dialog (what
  "SpreadCycle" saves, a waiting row, what autotune off keeps and does not).
* `test/web/run_all.py`: one more unit, `extruder_tests@quiet`.

Mine: `motioncal/exp_extruder.py`, `tests/test_extruder_tests.py`,
`test/web/extruder_tests.py`, `test/web/mock_exttest.py`,
`test/klipper/mc_ext_accel.py`, `test/klipper/mc_ext_call.py` (test rig, not
shipped).

## Tested (after the rework)

* `python3 -m pytest -q tests/test_extruder_tests.py`: 93 passed (54 before).
  Whole unit suite: 876 passed, 4 skipped.
* `python3 test/web/run_all.py --only extruder_tests --jobs 1`: 6 of 6
  variants, 171 checks (normal 59, autotune 55, quiet 31, filament 18, none
  5, nodriver 3); `service_view` and `exp_apply` pass. Screenshots looked at
  (both cards, the two quiet cards, the start dialog with the Long box, the
  Use… dialog with autotune): `/tmp/build0401/exttest/shots`.
* Klipper batch mode, stock 9ef7a5b and Kalico fb4e09b: the reviewer's
  sequences t1, t2, t3, t4, t6, t8, t9, t10, t12, t13 (as t13b), t14, t15 and
  my earlier a, b, c, d. 0 tracebacks, 0 shutdowns, 0 internal errors in every
  fresh log. Full tune and vibration test: same step counts as the reviewer
  found; an extrusion after them lands on the exact step.
* The reviewer's scripts `t_verdict`, `t_restore`, `t_restore2`, `t_measure`,
  `t_edge`, `t_stop0`, and the two null experiments (above).

One thing seen and not from this code: in one stock batch run the last move
of the sequence (`G1 E-1`) was not in the MCU stream because the input ended
before Klipper flushed it; with `M400` after it the count is exact.

## Not tested

* Anything on a real printer (see "Still open").
* Whether less vibration without filament means anything for a print: by
  design the tests cannot say, and say so.
