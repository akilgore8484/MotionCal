# Sensorless homing tuning: build notes for MotionCal 0.40.0

What the feature does is described in the README. These notes record what it was checked against, how it was tested and what was not tested.

**Not run on a real printer.** Checked against Klipper's and Kalico's source,
in Klipper's batch mode (stock v0.14.0-17, Kalico bleeding-edge-v2 and Kalico
main) and against a simulated axis. In batch mode a homing move never
"triggers", so the part that reads a real trigger position has only ever run
against stand-ins.

An independent review (/tmp/build040/review_motion.md) found faults in the
first version; what changed because of it is listed in "After the independent
review" below, and the text here describes the module as it is now.

## Commands and options

`MOTIONCAL_TUNE_HOMING AXIS=X|Y [REPEATS=3] [DIST=] [SPEED=] [ACCEL=]
[CURRENT=] [MARGIN=] [PAUSE=2] [TAG=] CONFIRM=1`

| option | default | meaning |
|---|---|---|
| AXIS | (required) | the axis to tune |
| REPEATS | 3 (1-8) | how often each edge and the recommended value must behave the same |
| DIST | 60 mm, or half the axis | start this far from the end |
| SPEED | the axis' `homing_speed` | speed of the trial moves, 0.5x to 2x `homing_speed` and at most 150 mm/s; another speed than `homing_speed` makes the result "shown, not offered" |
| ACCEL | Kalico's `homing_accel` if set, else `max_accel` | acceleration the trial moves start with; "shown, not offered" when it differs from what real homing uses |
| CURRENT | as it is (Kalico: `home_current` if set) | motor current during the trials, at most the configured `run_current`, put back afterwards; "shown, not offered" as for ACCEL |
| MARGIN | 3 mm or 4 electrical periods (1-10) | how far past the true end a trial may push |
| PAUSE | 2 s (0.5-10) | standstill before each trial (Klipper's documentation: the stall flag needs it) |

Without `CONFIRM=1` the command only explains what it would do. `AT_END=1`
(the first version's first-time setup) is refused: "first-time setup is not
part of this version; the axis must already home". The command is also
refused while another MotionCal test runs.

`MOTIONCAL_HOMING_APPLY AXIS= VALUE= [QUEUE=1 | SAVE=1] [REQ=]`: sets the
value (read back from the driver); QUEUE=1 puts it on the waiting list
(kind `homing`), SAVE=1 saves at once. Refused when the option lives in an
included file. Web commands `tune_homing`, `homing_apply`; endpoint
`motioncal/homing_info`. No new printer.cfg options.

## The design, and where it departs from the brief

* Trial = Klipper's own `HomingMove.homing_move(pos, speed, probe_pos=True,
  check_triggered=False)` on the rail's endstops. That sends the
  `homing:homing_move_begin/_end` events, so tmc.py switches the driver into
  the mode its StallGuard needs exactly as for a real G28. The limited length
  is done the way Klipper's homing shifts its start: the toolhead position is
  set `margin` further from the end than it is, the move targets
  `position_endstop`, so it may run `margin` past the true end and still pass
  the axis limit check.
* After every trial the position is made true again: a stop on the way keeps
  its position (shift undone); anything that reached the end sets the axis to
  `position_endstop`, as homing does. Between the shift and that, Klipper's
  idea of the axis is off on purpose; if anything fails in between, the axis
  is marked as not homed (`kin.clear_homing_state`, or M84 where a firmware
  has no such call) and nothing is guessed. The homing move object is built
  before the shift, so a failure to build it leaves the position true.
* **Changed: the classification needs a reference stop.** A motor resting
  against the frame keeps what is left of its push (modulo one electrical
  period) and takes it along when it moves away, so "how far past the end"
  can only be read relative to the previous stop. "Stopped at the end" against
  "stopped late" is therefore judged against a stop at the upper edge (the
  most sensitive value that does not trigger falsely), refreshed after every
  late or missing trigger and after three judged stops. Late = more than half
  an electrical period past the reference; false trigger = more than
  max(1.5 periods, 1 mm) short of the end. `SimAxis` in exp_homing.py states
  this model; it is my reading of the physics, not something measured.
* **Changed: not "low acceleration" for the trial itself.** The trial move
  uses the acceleration G28 will use (max_accel, or ACCEL=), because a hard
  start is where a too-sensitive value triggers falsely, and a test at a
  softer start would recommend values that then fail in real homing. The
  moves back to the start point are gentle (at most 100 mm/s, 3000 mm/s²).
* Search: most sensitive value first (must stop early, else "stall signal is
  not reaching Klipper" after one push); coarse steps down, then bisect, to
  the highest value that reaches the end; repeats there; then gallop and
  bisect downward to the lowest clean value; repeats; recommended value =
  lowest + (highest - lowest)/3 as Klipper's documentation says, repeated too.
  About 40 trial moves. From the simulated axis (600 randomized searches per
  register direction): SGTHRS median 42 trials (60 at most), 10 early, 32
  reaching the end, 5 of them late or without a trigger (9 at most), 2
  without a trigger; SGT median 40, 10 early, 29 reaching the end, 4 late or
  without a trigger (10 at most), 1 without. The first version of this note
  said "a handful press against the frame", which was wrong: every move that
  is not a false trigger runs into the end at homing speed.
* Outcomes of the search (wiring fault, no window, unsteady reference) are
  recorded as the run's result with the reason, not raised as errors, so the
  dashboard shows a card for them.
* Stopping from the dashboard restores the sensitivity and current and makes
  no further move (no re-homing: the user asked for a stop). On CoreXY both
  axes are then marked as not homed; on a Cartesian printer the message says
  to move the carriage away from the end and home again.
* Closing: back to the trial start point, the pause, the endstop asked (as
  before a trial), then `G28 <axis>`, to mid-travel; on CoreXY then the pause
  again and `G28 <other axis>`. If a G28 fails, the axes are marked as not
  homed and the result says so.
* Offered or not: `offer_blocks()` lists why a result is not offered (speed,
  current, acceleration differ from real homing; a homing macro changes
  current or acceleration and the test was not given the value). Real homing
  current = the configured `run_current`, or Kalico's `home_current`.
  `macro_changes()` reads `[homing_override]`, a `[gcode_macro G28]` and the
  macros they call (four levels) for SET_TMC_CURRENT, SET_VELOCITY_LIMIT …
  ACCEL and M204. It sees the command, not a value passed through a variable.
* The directive said to extend the fake Klippy for the browser test. I did
  not touch test/web/fake_klippy.py: it is the API-socket stand-in for the
  service and plays no part in how a result reaches the page. The simulation
  of trigger distances is `SimAxis`; test/web/mock_homing.py (new file) uses
  it with the real search and the real analysis to write the run the browser
  test looks at.

## Klipper / Kalico internals relied on

* `printer.lookup_object("homing")` and the `HomingMove` class of its module
  (found through `sys.modules`), constructor `(printer, endstops, toolhead)`
  on stock Klipper and Kalico bleeding-edge-v2, `(…, gcmd)` on Kalico main;
  `homing_move(movepos, speed, probe_pos, triggered, check_triggered)` and
  its return value (the trigger position).
* `toolhead.get_kinematics().rails[i]` with `get_steppers()`,
  `get_endstops()`, `get_homing_info()` (speed, position_endstop,
  retract_dist, positive_dir; Kalico: accel), `get_range()`.
* `toolhead.set_position(pos)`, `get_position`, `dwell`, `wait_moves`,
  `get_last_move_time`, `get_status()["homed_axes"]`.
* `kinematics.clear_homing_state("xy")` (a string of axis letters in stock
  Klipper v0.14.0-17 and in both Kalico trees, read in their source); M84 as
  the fallback where it is missing or does not clear the axis.
* Kalico: `get_homing_info().use_sensorless_homing` (true by default for a
  virtual endstop): such a rail retracts by `homing_retract_dist` without a
  second homing move (klippy/extras/homing.py), so the "must be 0" finding
  is not raised there.
* MotionCal's own `web._moving()`: while it is true `homing_info` reads no
  file and serves the last answer for the two parts that need one.
* The TMC object's `fields` (`lookup_register`, `get_field`), `get_status()`
  (`run_current`, `hold_current`), `mcu_tmc.get_tmc_frequency()`; the
  commands `SET_TMC_FIELD`, `SET_TMC_CURRENT`, `G28 <axis>`, `M84`,
  `SAVE_CONFIG`; `configfile.set`.
* For the CoolStep note: Trinamic application note AN-002 (CoolStep scales
  the current from the StallGuard2 load reading, which depends on SGT), and
  TMC autotune's source read for research (it sets `semin` 2 by default,
  which switches CoolStep on).
* Kalico only: `toolhead.get_active_rails_for_axis`,
  `rail.get_tmc_current_helpers()`, `helper.set_current_for_homing`.
* `endstop.query_endstop(print_time)` before each trial (Kalico does this to
  clear a stale stall state); failures are ignored.
* TMC autotune (the plugin, not its code): the option names `sg4_thrs` and
  `sgt` in `[autotune_tmc …]`, from its README.

Sources for ranges and directions: Klipper docs/TMC_Drivers.md ("255 is most
sensitive value, 0 is least sensitive" for SGTHRS; "-64 is most sensitive
value, 63 is least sensitive" for SGT) and Config_Reference.md; Klipper's
field tables (tmc2209.py sgthrs 8 bit; tmc2130/5160/2240.py sgt signed 7 bit;
tmc2240.py sg4_thrs 8 bit; tmc.py TMCVirtualPinHelper: SG4 on a TMC2240 only
when sg4_thrs is non-zero); TMC2209 datasheet rev. 1.08 ("a stall is signaled
with SG_RESULT <= SGTHRS*2", TCOOLTHRS enables the stall output); TMC2240
datasheet (SGT "a lower value gives a higher sensitivity"; SG4_THRS "a higher
value makes StallGuard4 more sensitive"; "set TCOOLTHRS before using this
feature"). The TMC5160 and TMC2130 datasheets were not fetched; their SGT
direction is taken from Klipper's documentation and field tables.

## After the independent review

By the review's finding numbers. "Tested" means a unit test in
tests/test_homing.py (class AfterReview, test names start with the number)
or a browser check, never a printer.

1. **First-time setup (AT_END) does not ship.** The checkbox, its help text
   and the web argument are gone; the command and the run refuse `AT_END=1`;
   the code behind it (`_assume_at_end`) is deleted. Tested.
2. **The closing home** now starts as a trial does: away from the end, the
   pause, the endstop asked. If G28 raises, the axis (CoreXY: both) is marked
   as not homed, and the card and the console say so. Tested.
3. **A trial that breaks** (anything but Stop) no longer guesses a position:
   the axis (CoreXY: both) is marked as not homed through
   `clear_homing_state`, or M84 where that is missing, and the result says
   the printer must be homed again. The homing move is built before the
   position is shifted. Tested, including the M84 fallback.
4. **A current change that fails half way** is put back: `_Current()` changes
   nothing, `apply()` runs inside the `try`, `restore()` undoes whatever
   `apply()` got to. Tested.
5. **Inputs are bounded**: SPEED 0.5x to 2x `homing_speed` and at most
   150 mm/s (an axis that homes faster than 150 mm/s is not tested at all);
   CURRENT at most the lowest configured `run_current` of the motors that
   turn. Refused by the command (with and without CONFIRM), by the run, and
   in the dialog (Start greyed out, reason under the form; a forced start is
   not sent). Tested in all three places.
6. **CoreXY**: after the tuned axis is homed and at mid-travel, the pause and
   `G28` of the other axis. Stop or an error clears both axes. Tested; ran
   through real G28 in batch mode on stock Klipper and both Kalico trees
   (`rehomed: X and Y`).
7. **Use… is greyed out** with the reason for another current or
   acceleration as well as another speed, and when a homing macro changes
   current or acceleration and the test was not told the value. The
   `homing_retract_dist` finding knows the firmware: on Kalico with
   `use_sensorless_homing` it is not a fault (verified in Kalico's
   extras/homing.py and by a batch run on both Kalico trees with
   `homing_retract_dist: 5`; stock Klipper with the same config still
   warns). SGT + TMC autotune carries the CoolStep note in the start dialog,
   on the card, in the help and in the Use… dialog. Tested.
8. **Frame contact**: the tile, the start dialog, the help, the console text
   and this file now say about 40 trial moves, about 30 of them into the end
   at homing speed, with the figures marked as from simulation. The card
   counts them for the run. The figures are mine from `SimAxis` (above); the
   reviewer's were median 41 trials, about 30 reaching the end, 4 late or
   without trigger.
10. **Small things**: a window of one value reads "is the only value that
    works (narrow)" and Use… carries the narrow warning; the console command
    is refused while another MotionCal test runs; after a Stop the message
    says to move away from the end and home again; `homing_info` reads no
    file while the printer moves (it serves the last answer, marked `stale`).
    Tested.

Not changed, and why:

* Finding 9 and the StealthChop parts belong to the StealthChop test and were handled there.
* A false trigger within max(1.5 periods, 1 mm) of the end is still booked as
  "at the end" (the review noted it; left as it is). The
  step count cannot tell the two apart at that distance; a value that only
  just works this way would show as a late stop or a narrow window, not
  certainly. Open.
* Kalico main's endstop without a diag pin (stall read over SPI) ignores the
  stall flag for the first 150 ms of a move. Not handled: the test uses
  whatever endstop the rail has. Open.
* A stop that is booked "early" and a trial that ends normally still set the
  position from the step count, as homing does; only failures unhome.
* One addition beyond the list: the axis is only marked as not homed when a
  trial has actually shifted the position. A failure before the first trial
  (for example the current change in 4) leaves the printer homed, because
  its position is still true.

## Tested

* `python3 -m pytest -q tests/test_homing.py`: 64 pass. The search against the
  simulated axis (known windows on both register directions, every stretch of
  the scale, narrow, empty, one value, noisy edges, a value that clicks once,
  wiring faults, window at the top of the scale, runaway cut-off, most trials
  reaching the end); tolerances; configurations in the style of the Voron 0.2
  and 2.4, drivers without a usable stall signal, TMC2240 SG4, other
  kinematics; the findings; the analysis, headline and bar; the
  Klipper-facing part against a stand-in toolhead with a wall (window found,
  sensitivity and current restored, position true to half a period
  afterwards, no ordinary move ever runs into the wall, Z never moves,
  limited moves from the same start, homing toward maximum and minimum,
  CoreXY and Cartesian, Kalico's constructor, stop from the dashboard, a
  driver that refuses the restore, apply / queue / save / refusals, the
  page's info); and the review fixes listed above.
* Full `python3 -m pytest -q tests`: 506 pass, 2 skipped.
* Klipper batch mode, real code, no tracebacks, exit 0: explain-only, G28, a
  normal test, a test with SPEED / CURRENT / DIST / MARGIN / REPEATS / PAUSE /
  TAG, apply with QUEUE, put back (register read back with DUMP_TMC), apply
  again, M84, save of the waiting list (`save_config: set [tmc5160
  stepper_x] driver_sgt = 7`, `[tmc2209 stepper_x] driver_sgthrs = 7`), on:
  stock Klipper with TMC5160 (X sensorless, Y on a switch) and with TMC2209
  (both sensorless, 0.9° motors); Kalico bleeding-edge-v2 and Kalico main
  with both (the TMC2209 one with `home_current`). Every run recorded
  `rehomed: X and Y`. Refusals checked in separate runs, since an error ends
  a batch run: Y on a switch; not homed; AT_END=1 (stock and both Kalicos);
  SPEED=100 and CURRENT=3 (stock and Kalico bleeding-edge-v2). Files in
  /tmp/hombatch.
* `python3 test/web/run_all.py --only homing_view --jobs 1`: three units pass
  (85 checks; 12 for a TMC5160 with TMC autotune; 6 in the greyed-out case):
  tile and label, the tile needs a homed printer, start dialog with the
  contact figures and without a first-time box, speed and current refused in
  the dialog, report card and bar to scale, all three themes, Use… with
  range check and both config sections, waiting list, one save, put back,
  390 px, another speed / current / acceleration greyed out, a one-value
  window, a stopped test, a wiring fault, the commands sent; SGT counted the
  other way with the CoolStep note; the greyed-out tile when no axis can be
  tuned. Screenshots in /tmp/homing_shots.

## NOT tested

* Anything on a real printer. In particular: whether a real stall stops where
  the model says; whether "late" can be told from "clean" by half an
  electrical period in practice (driver mode switches at the end of a homing
  move may move the rotor); how sharp the upper edge is; TMC autotune's
  effect on thresholds beyond reading TCOOLTHRS; how many trial moves really
  reach the end, and how hard.
* In batch mode every homing move runs its full length and never fails, so
  the real-code paths for an early stop, for a failed trial
  (`clear_homing_state` on a real kinematics object) and for a failed closing
  G28 ran only against stand-ins. That `clear_homing_state` takes a string
  of axis letters was read in the three source trees, not executed.
* A homing macro on a real printer: `macro_changes()` is unit-tested on
  made-up macro text only.
* TMC2240 with SG4, TMC2130, AWD (two motors on a rail), dual carriage,
  hybrid CoreXY (refused: only cartesian and corexy families are accepted).
* That Kalico's `home_current` really is in the driver during the trial (the
  calls succeed; the current is not read back in batch mode).
* The page's "set in an included file" case (the Python side is
  unit-tested). The not-homed tile is checked by changing the page's own
  state, not by a mock printer that is not homed.
* Fluidd, Safari, phone browsers other than Chromium at 390 px.

## Design note: Prusa-style "precise home" (later add-on, not built)

Goal: after the normal sensorless home, refine the position so that it
repeats to a motor's electrical period instead of to where the stall happened
to be noticed.

* Trigger: `homing:home_rails_end` (sent with the Homing object and the
  rails), which lets a module adjust the homed position through
  `homing_state.set_stepper_adjustment()`; Klipper's own `[endstop_phase]`
  does exactly this for switches. So it can be added without taking over
  G28, as an optional `[motioncal] precise_home: True`, or as a command
  `MOTIONCAL_PRECISE_HOME` to call from a homing macro.
* Method (after Prusa's firmware, re-thought for Klipper): back off a few
  millimetres; bump each motor's direction separately (on CoreXY a single
  motor moves the toolhead along a diagonal, so the two motors are separated
  in a corner) with limited homing moves like this test's, twice per
  direction; if the two bumps of a motor disagree by more than a fraction of
  a period, retry; then snap the stepper's position to the nearest whole
  electrical period of its stall position, using the driver's microstep
  counter (MSCNT) to know the phase.
* What this build already provides for it: the limited homing move, the
  position bookkeeping, the reference-stop idea and the simulated axis.
* Known obstacles: single-motor (diagonal) bumps on CoreXY need the corner to
  be free in both axes and hit both end stops at once; Kalico has an open
  pull request doing this natively (#1049, `[homing_precise_corexy]`), which
  needs a kinematics change MotionCal cannot make from outside; reading MSCNT
  costs a register read per bump (UART drivers are slow).
* It should come after this test has run on real printers: it stands on the
  same assumptions about what a stopped motor does.
