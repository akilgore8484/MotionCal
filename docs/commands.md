# MotionCal console commands

Everything the dashboard does goes through these commands, and each can be
typed in the console of Mainsail or Fluidd. Options in `[brackets]` can be
left out. The one-line description of every command is also in Klipper's own
`HELP` list.

Rules for all of them:

* **A command that moves the printer needs `CONFIRM=1`** and homed axes, and
  is refused during a print. Without `CONFIRM=1` it only asks you to clear
  the bed and to repeat the command with `CONFIRM=1`.
* **After a fault that may have cost steps** (a possible stall in the rail
  drag map, a sensorless homing test that broke off), MotionCal marks the
  axes as not homed where Klipper allows it, and every MotionCal command
  that moves is refused ("the position of X and Y may be lost ... Home the
  printer (G28) first") until those axes have been homed again, also on a
  Klipper that still shows them as homed. A restart of Klipper clears it
  too. The dashboard shows the same.
* **Every test accepts `TAG=`** (letters, digits, `_.-`), stored with the
  run, for example `TAG=hot` and `TAG=cold` to compare a warm printer with a
  cold one.
* **Nothing is saved unless you ask.** The commands that set something take
  `QUEUE=1` (put it on the waiting list for one later save) or `SAVE=1` (save
  now with `SAVE_CONFIG`, which restarts Klipper). Without either, the
  setting lasts until the next restart.

More about each test (how it measures, what its rules are) is in
[release-notes.md](release-notes.md).

## Status and checks

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_STATUS` | What MotionCal found in printer.cfg: kinematics, motors and drivers, accelerometers, what is missing, the data folder. |
| `MOTIONCAL_SENSOR_CHECK` | No movement, no homing needed: each accelerometer connected or not, sample rate, usable bandwidth, lost data, noise, gravity. `CHIP=` picks one. |
| `MOTIONCAL_ACCEL_CHECK` | Sample rate, noise, gravity and a motion check. |
| `MOTIONCAL_AXES_MAP` | Finds the accelerometer's `axes_map` from X, Y and Z moves. `CHIP=`. |
| `MOTIONCAL_DRIVER_SNAPSHOT` | Records every TMC driver's settings. No motion. |

## The main tests

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_COLLECT` | Every measurement in one run: drivers, accelerometer, axes map, shaper X and Y, belts, vibrations, motor survey. `PHASE=1` (the dashboard's default) also calibrates and verifies phase correction first; `HARMONICS=`, `REPEATS=`, `PHASE_CHIP=` belong to that part. `SKIP=accel,axes,shaper_x,shaper_y,belts,vibrations,motors,drivers` leaves tests out. |
| `MOTIONCAL_PHASE_CALIBRATE` | Calibrates phase correction. `STEPPER=`, `CHIP=`, `SPEEDS=`, `MAX_SPEED=` (toolhead speed), `HARMONICS=1,2,4`, `ACCEL=`. A speed where the test passes disagree on a harmonic of 0.5 µm or more is measured once more (four passes; the console says so). |
| `MOTIONCAL_PHASE_VERIFY` | Verifies phase correction, off and on interleaved in random order. `STEPPER=`, `CHIP=` (default: the sensor the table was calibrated with), `SPEEDS=`, `REPEATS=3`. The result gives the reduction with its 95 % range over the repeats (more repeats narrow it) and names a harmonic that is larger with the correction on. |
| `MOTIONCAL_PHASE` | Without options: the state of every motor. `ACTION=ON` or `OFF` switches the correction (`STEPPER=` for one motor); `ACTION=RESTORE STEPPER=` goes back to the previous profile; `ACTION=REBUILD` builds the table again from the calibration's stored readings; `ACTION=CLEAR STEPPER=` removes the profile. `ACTION=SET` and `ACTION=REF` are for testing. |
| `MOTIONCAL_TEST_SHAPER` | Input shaper test. `AXIS=X`, `Y` or `XY`; `CHIP=`; `MODE=SWEEP` (the default) or `PULSE`. Sweep moves the toolhead slowly while it shakes and is the mode to choose a shaper from; Pulse shakes on the spot and is for troubleshooting. A sweep whose recording loses more than 1 sample in 1000 is recorded once more, once only (the console says what was lost and about how long the repeat takes); a second recording that is complete for every sensor is used for all of them, otherwise each sensor keeps the one that lost less. Many buffer overflows counted by the sensor's driver are said in one console line as a caution and do not repeat the sweep. |
| `MOTIONCAL_TEST_BELTS` | CoreXY only: compares the two belt paths. `BELT_REPEATS=1`, `2` or `3` (default 2: each belt swept twice, in the order A, B, A, B). `MODE=`, `X=`, `Y=` override the mode and the place of the test. A sweep whose recording loses more than 1 sample in 1000 is recorded once more, once only, as in the input shaper test. |
| `MOTIONCAL_TEST_VIBRATIONS` | Vibration across speeds and directions. `VIB_MAX_SPEED=` (default: the lower of max_velocity and 300), `VIB_SPEED_STEP=10`, `VIB_ACCEL=3000`, `VIB_ANGLES=8` (4 directions, every 45°), `16` (8, every 22.5°) or `24` (12, every 15°; default: the motor directions only; `4` is still accepted and measures X, Y and the motor directions), `PHASE_COMPARE=1` (measure with phase correction off and on). |
| `MOTIONCAL_MOTOR_SURVEY` | Each motor's own vibration across speeds, phase correction off. `STEPPER=`, `SPEEDS=`, `MAX_SPEED=`, `ACCEL=`. |

## Runs and reports

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_ANALYZE` | Runs the analysis of a stored run again. `RUN=` (default: the latest). Refused while a print runs. |
| `MOTIONCAL_COMPARE` | Reports one run against an earlier one. `BEFORE=`, `AFTER=` (default: the two latest analysed runs). Refused while a print runs. |
| `MOTIONCAL_DELETE_RUN` | Deletes one stored run: its folder, its report and its zip. `RUN=` (a run id, required), `CONFIRM=1`. The run of a test in progress cannot be deleted. The dashboard's History tab has a Delete button for the same. |

A run's zip can also be analysed on another computer:
`python3 tools/motioncal_report.py MotionCal-<run>.zip --klipper ~/klipper`.

## Input shaper: applying and the tower

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_SHAPER_APPLY` | Puts input shaper settings to use now. Per axis: `X_TYPE=`, `X_FREQ=`, `X_DAMPING=` (and the same with `Y_`). `QUEUE=1` or `SAVE=1`. |
| `MOTIONCAL_TOWER_USE` | Uses the shapers of the tower bands that looked best: `X=` and `Y=`, each a band number 1 to 3. Goes onto the waiting list; `SAVE=1` saves now. |
| `MOTIONCAL_TOWER_PREPARE`, `MOTIONCAL_TOWER_BEGIN`, `MOTIONCAL_TOWER_END`, `MOTIONCAL_TOWER_FINISH` | Written into the shaper tower's print file by MotionCal. Not meant to be typed. PREPARE holds moves to 200 mm/s and 3000 mm/s² while the start lines run (unless they set limits themselves); END does the same for the end lines and FINISH, the last line, ends it. BEGIN remembers the input shaper, pressure advance and limits and sets the test conditions; END puts them back (also when the print is cancelled or fails). |

## Drivers

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_DRIVER_REPORT` | What each TMC driver can do, what it is set to, where that goes against Trinamic's rules and what MotionCal would set. `STEPPER=`. Reads only; allowed while printing. |
| `MOTIONCAL_DRIVER_MOTOR` | Records the motor of `STEPPER=`: `MOTOR=<name from the list>`, or from the datasheet `RESISTANCE=` (ohm), `INDUCTANCE=` (H), `HOLDING_TORQUE=` (N·m), `MAX_CURRENT=` (A), `STEPS=200` or `400`; `[VOLTAGE=]`, `[COOLSTEP=0|1]`, `[SAVE=1]`. Always goes on the waiting list. |
| `MOTIONCAL_DRIVER_SET` | Experimental. Sets the driver(s) of `STEPPER=` (one or several, comma separated) as MotionCal proposes. `[COOLSTEP=0|1]`, `[HYSTERESIS=0|1]` (TMC2660 only), `[QUEUE=1` or `SAVE=1]`, `[AUTOTUNE_OFF=1]`, `CONFIRM=1`. With TMC Autotune on that motor, saving needs `AUTOTUNE_OFF=1`. |
| `MOTIONCAL_DRIVER_APPLY` | Sets chopper values for `STEPPER=` (one or several): `TOFF=`, `HSTRT=`, `HEND=`. `QUEUE=1` or `SAVE=1`. `AUTOTUNE_OFF=1` (with either) comments out `[autotune_tmc <stepper>]` at the save, after a dated backup in `MotionCal/backups`. |
| `MOTIONCAL_STEALTH_APPLY` | Sets StealthChop starting values for `STEPPER=`: `PWM_OFS=`, `PWM_GRAD=`. `QUEUE=1` or `SAVE=1`. |
| `MOTIONCAL_LIMITS_APPLY` | Sets `[printer] max_accel`: `ACCEL=`. `QUEUE=1` or `SAVE=1`. |

`STEPPER=extruder` is accepted by the `MOTIONCAL_DRIVER_...` commands.

## Sensorless homing

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_TUNE_HOMING` | Finds the stall sensitivity for `AXIS=X` or `Y` by limited homing moves into the end of travel. The axis must already home. Options below. `CONFIRM=1`. |
| `MOTIONCAL_HOMING_APPLY` | Sets the value found: `AXIS=`, `VALUE=`. `QUEUE=1` or `SAVE=1`. |

Options of `MOTIONCAL_TUNE_HOMING`:

| Option | Default | Meaning |
| --- | --- | --- |
| `REPEATS` | 3 (1 to 8) | How often each edge and the recommended value must behave the same. |
| `PARK` | the middle of its travel, or the test point | Where the other axis stands during the trials, as a coordinate: `AXIS=Y PARK=115` tunes Y with X at 115. It goes there first and goes back before the printer homes again. |
| `DIST` | 60 mm, or half the axis | Start this far from the end. The least is about 3 mm on most printers (1 mm or 1.5 electrical periods, whichever is more, plus 4 periods, plus the way to get up to speed); a shorter start is refused with the figure. |
| `START` | from `DIST` | The same as a coordinate of the tuned axis. Give one of the two. |
| `SPEED` | the axis' `homing_speed` | Speed of the trial moves: 0.5 to 2 times `homing_speed`, at most 150 mm/s. With another speed than `homing_speed` the result is shown but not offered for saving. |
| `ACCEL` | Kalico's `homing_accel` if set, else `max_accel` | Acceleration of the trial moves. Shown, not offered, when it differs from what real homing uses. |
| `CURRENT` | as it is (Kalico: `home_current` if set) | Motor current during the trials, at most the configured `run_current`; put back afterwards. Shown, not offered, as for `ACCEL`. |
| `MARGIN` | 3 mm or 4 electrical periods (1 to 10) | How far past the true end a trial may push. |
| `PAUSE` | 2 s (0.5 to 10) | Standstill before each trial. |

The value found fits the position it was tuned at; the result names it. If
your homing homes Y while X is near an end, tune Y with X there (`PARK=`), or
let your homing move X to the middle first. A short start only shows false
triggers on that short way: if the axis is also homed from further away,
repeat the test with the usual start and use a value that worked in both.

## Mechanics

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_SQUARE_FILE` | Skew and size: writes `MotionCal_square.gcode` into the G-code folder, the print file for a flat square frame (100 mm unless the bed is smaller, 2 mm high, with cut corners for the calipers, two diagonal bars, and dashes on top that number the corners A to D). `NOZZLE_TEMP=`, `BED_TEMP=`, `FAN=` in percent (default 100), `MATERIAL=pla`, `petg`, `abs` or `custom`, `SIZE=` 50 to 250 mm, `CHAMBER_TEMP=` where the start lines use it. The start and end lines are those of the shaper tower's setup; `CONFIRMED=1` says you compared them with your slicer's (needed once per printer). `CHECK=1` writes a check print that leaves skew correction on; its start lines have to load the profile themselves (`SKEW_PROFILE LOAD=...`, in a line or in a macro they call), and the command warns when they do not. Heats and moves nothing. |
| `MOTIONCAL_SQUARE_BEGIN`, `MOTIONCAL_SQUARE_END` | Written into that file. BEGIN remembers Klipper's skew correction and the acceleration limit, switches the skew off for the print (`KEEP=1`, in a check print: leaves it on) and holds the acceleration to 3000 mm/s² (less if `max_accel` is lower); END puts both back. MotionCal also puts them back when the print is cancelled, fails or is reset. |
| `MOTIONCAL_SQUARE_MEASURE` | Takes the caliper measurements of the printed square, in mm: `AC=` and `BD=` (the diagonals, between the flat faces of the cut corners) and `AD=` (the outside of the piece from corner A to corner D). For the sizes, optional: `OX=`, `IX=`, `OY=`, `IY=` (outer and inner width along X and along Y). Numbers that do not fit the piece are refused with the reason. Reports the skew in degrees and in mm over 100 mm with its direction and how sure it is, and the size error along X and Y. Changes nothing. `SIZE=` when the piece is not the last file written. |
| `MOTIONCAL_SQUARE_APPLY` | Sets Klipper's skew correction from the latest measurement (`SET_SKEW XY=...`) and stores it as a skew profile: `PROFILE=` (default: the profile a macro of your config loads, else `motioncal`). XZ and YZ of a profile stored under that name are kept. `QUEUE=1` or `SAVE=1`. Needs a `[skew_correction]` section in printer.cfg; MotionCal does not add it. Klipper applies a stored profile only when this line runs: `SKEW_PROFILE LOAD=<profile>`, best as the last line of the start G-code or PRINT_START, after homing, gantry levelling and mesh probing. The result of a check print is refused. |
| `MOTIONCAL_TEST_DRAG` | Rail drag map: moves X and Y at one constant speed across nearly the whole travel, there and back, and reads each motor's load from its Trinamic driver (TMC2209/2226, TMC2130, TMC5160/2160, TMC2240) on the way. Shows a tight spot, a rail that binds toward one end, or a difference between the two directions. `AXIS=X`, `Y` or `XY` (default `XY`); `SPEED=` in mm/s (default 100; at most `max_velocity`; below about one motor turn per second the reading says little); `PASSES=` 1 to 8 (default 3; one stroke there and back before them is not measured); `CURRENT_CUT=` 0 to 50 (default 0 when a motor of the chosen axes gives its load reading in StealthChop, that is a TMC2209/2226 or a TMC2240 in StealthChop, where Trinamic says the reading gets steadier with more current; 25 for the others): the run current of the motors that turn is lowered by that many percent while it measures, so that rail friction is a larger share of what the motor can do, and put back afterwards. `CURRENT_CUT=0` leaves the current alone. A cut that would set less than 45 % of the configured run current or less than 0.25 A is refused. Every stroke, the warm-up strokes too, is checked when it ends, before the next one is sent. If a reading falls to zero, or suddenly to a small part of its level, the motor may have stalled: the stroke under way still runs to its end (a check cannot stop a move that has already been sent), but no further stroke and no return travel follow (no return to the middle, no next axis); every driver setting is put back, X and Y are marked as not homed and the result says so. Every MotionCal test that moves is then refused until you home (`G28`). The same happens when a driver setting cannot be put back. A reading that is zero or near zero from the start stops the test the same way (a dead reading and a stall look alike). Every motor that turns for an axis must give a load reading, or that axis is refused before anything moves. With 1 or 2 `PASSES` what is seen is reported as not confirmed. A stroke is shortened where needed so that, if one motor stood still for a whole stroke, the toolhead would still stay at least 10 mm inside the other axis; the result says so. The result says how small a change the run could have seen, how finely the travel was read, and what each motor showed on its own. Compare only runs made at the same speed and the same current. A driver that gives its load reading only in the other mode is switched for the measurement and put back, and CoolStep is off while it measures. On a StallGuard2 driver (TMC2130, TMC5160/2160, TMC2240 in SpreadCycle) the warm-up starts on slow strokes (one motor turn per second, 30 to 50 mm/s) and rises to the test speed in steps, shifting SGT where the reading sits at the end of its scale; SGT is raised there until the reading stands clear of zero; a slow stroke that could not be fully checked is followed by homing X and Y again (`G28 X Y`, with the printer's own driver settings) before anything faster, and the result says so. If that homing fails, Klipper switches the motors off as after any failed G28 and MotionCal moves nothing more. SGT is put back afterwards and the result says so (about 20 s more per axis). The limit for a finding follows the run's own noise (4 times the scatter between passes, at least 3 % with 3 or more passes); a finding is called small below 8 % and clear from 8 %, and says in how many strokes it was seen. Where the two motors of an axis share the load unevenly, the result says where, as information. `CONFIRM=1`. |
| `MOTIONCAL_STEP_CHECK` | Lost-steps check: lifts Z a little, notes where the X and Y motors stand, homes X and Y, comes back and compares; then homes once more to see how well homing itself repeats. Reports how far the toolhead was from where Klipper thought it was, for X and Y in mm, and what the size points at (a jumped belt tooth, lost motor steps) as a rule of thumb. `TOLERANCE=0.1` (mm, 0.01 to 5): a shift counts when it is larger than this and at least three times larger than homing varied. `Z_HOP=5` (mm, 0 to 50; less when there is no room). `CONFIRM=1`. Run it before anything homes the printer or switches the motors off. For the end G-code of a print: `MOTIONCAL_STEP_CHECK IN_PRINT=1`, after the last retraction, before the park move and before `M84`. There it needs no `CONFIRM`, leaves Z lifted, and runs only when the line comes from the print file and no printing move follows it; otherwise (middle of a print, paused print, a homing macro that also moves or homes Z) it says why and does nothing. There it also needs Z homed, a known top of Z and room to lift the nozzle at least 1 mm; otherwise it says why, moves nothing and the print goes on. A homing macro that may move Z (a `G28` with Z, `SET_GCODE_OFFSET ... MOVE=1`, `G92 Z`, a command MotionCal cannot read into) also stops it. Do not use it in prints made one object after the other (sequential printing): an earlier, taller object can stand above the lifted nozzle. The check itself never raises an error during a print. Put `TURN_OFF_HEATERS` before the line: if homing fails there, Klipper switches the motors off and the end G-code stops at its next move. From the dashboard, Z is put back down only when homing left it where the check had lifted it. When Klipper does not count a print as active (a print streamed over USB), add `CONFIRM=1` to the line. |
| `MOTIONCAL_TEST_Z_BACKLASH` | Z backlash: how much Z movement is lost when Z changes direction, measured with the printer's probe. Needs a probe that reads its distance to the bed while Z stands still (Beacon, Cartographer, an eddy current probe); a probe that switches (microswitch, inductive, BLTouch, Klicky, Tap) cannot show lost motion, and the command says so. One ordinary probe brings the probe to its measuring height; then Z goes to one height by turns from above and from below and the probe reads each time. Nothing goes lower than that first probe went; Z and the toolhead go back at the end. `X=`, `Y=` where the toolhead stands (default: the probe over the middle of the bed mesh area); a place where the probe (nozzle plus probe offset) would stand outside the `[bed_mesh]` area, or outside the travel when there is no `[bed_mesh]`, is refused; `REPEATS=` readings from each side, 3 to 20 (default 6); `STEP=` the Z move before each reading in mm, 0.1 to 1 (default 0.4; it must be longer than the play). The result is "none measurable (below N µm)", "about N µm lost on reversal", or "at least N µm" when the play is longer than `STEP` can take up (repeat with a longer `STEP`). Nothing is changed: Klipper has no setting that compensates Z backlash. `CONFIRM=1`. |

A test command typed while another MotionCal test runs is refused, also when Klipper held it back until that test ended (it would otherwise start minutes after it was typed): send it again when the printer is free. To run several measurements in one go, use `MOTIONCAL_COLLECT` or the dashboard; a macro of your own that runs several MotionCal tests one after the other needs `G4 P2500` and `M400` between them.

## The waiting list

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_SAVE_PENDING` | Saves everything on the waiting list with one `SAVE_CONFIG` (one restart of Klipper). A value that an included file sets is written into that file: the first try shows the lines, `INCLUDES=1` then allows exactly those. Refused while a value could not be put back, and while the printer runs another value than a waiting one (it says both); `KEEP_QUEUED=1` then saves the waiting values. |
| `MOTIONCAL_DISCARD_PENDING` | Puts everything on the waiting list back as it was. Nothing is saved. A value that cannot be put back stays listed as still in use; Save is refused until it is back (press Discard again, or restart Klipper). |
| `MOTIONCAL_INCLUDES_SEEN` | Stops showing the note about a line MotionCal wrote into an included file and that is gone. |

`INCLUDES=1` is also accepted on every command with `SAVE=1`.

## Live view

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_EXCITE` | Shakes the toolhead at one frequency for the live view. `AXIS=X` or `Y`, `FREQ=`, `ACCEL_PER_HZ=`, `SECONDS=` (at most 60), `SHAPING=0` or `1`. |

## Experimental tests

| Command | What it does and its options |
| --- | --- |
| `MOTIONCAL_TEST_RINGING` | Measures the ringing left after real stops, input shaper off and on. `AXIS=X`, `Y` or `XY`, `ACCEL=` (default max_accel), `SPEED=200`, `DIST=20`, `STROKES=10`, `ROUNDS=2`, `SHAPERS=type:freq,...` (default: the last recommendation), `FINE=1`. |
| `MOTIONCAL_TEST_BEDMAP` | The input shaper test at 5 or 9 points of the bed. `POINTS=5` or `9`, `AXIS=XY`, and the sweep options of the shaper test. |
| `MOTIONCAL_TUNE_DRIVER` | Tries driver chopper settings and measures the motor's vibration for each. `STEPPER=`, `QUICK=1`, `CANDIDATES=toff:hstrt:hend/...` (entries separated by `/`: Klipper cuts a command line at `;`), `SPEEDS=30,60,100,150`, `ROUNDS=2`. Your settings are put back; nothing is saved. |
| `MOTIONCAL_TEST_LIMITS` | Raises acceleration until steps are lost, checked by homing again. `SPEEDS=`, `START_ACCEL=`, `MAX_ACCEL=` (at most 2 × max_accel), `STEP=0.25`, `STROKES=20`, `LENGTH=60`, `TOLERANCE=0.08`. Homes again after as few strokes as needed so that, even if every stroke one way lost all its steps, the carriage would stay inside the travel (on a 300 mm axis about every 3 strokes), counting on CoreXY the sideways drift when one motor loses steps; a stroke that cannot be shown to fit is refused before anything moves. |
| `MOTIONCAL_TUNE_STEALTHCHOP` | Lets a StealthChop driver tune itself and reads the result back. `STEPPER=` (default: every motor in StealthChop), `ROUNDS=3` (1 to 6), `RPM=`, `X=`, `Y=`, `Z=`. |
| `MOTIONCAL_TEST_EXTRUDER` | Turns the extruder motor alone, cold and without filament, across printing flow rates and measures how much it shakes the toolhead. `FLOW_MIN=`, `FLOW_MAX=`, `STEPS=`, `HOLD=`, `ACCEL=`, `LINE_WIDTH=`, `LAYER_HEIGHT=`; needs `NO_FILAMENT=1 CONFIRM=1`. |
| `MOTIONCAL_TUNE_EXTRUDER` | Compares extruder driver settings (StealthChop or SpreadCycle, run current, chopper timing, interpolation) by measured vibration, without filament. `FLOWS=`, `STAGES=`, `QUICK=1`, `CANDIDATES=toff:hstrt:hend[:tbl]/...` (entries separated by `/`), `HOLD=`, `ACCEL=`; needs `NO_FILAMENT=1 CONFIRM=1`. |
| `MOTIONCAL_EXTRUDER_APPLY` | Sets extruder driver settings found by the tune: any of `TOFF=`, `HSTRT=`, `HEND=`, `TBL=`, `MODE=spreadcycle` or `stealthchop`, `CURRENT=`, `INTERPOLATE=0` or `1`. `QUEUE=1` or `SAVE=1`; `AUTOTUNE_OFF=1` also switches TMC Autotune off for it. |

## Options in printer.cfg

`[motioncal]` and the optional `[motioncal_driver <stepper>]` sections are
described in [config/motioncal.cfg](../config/motioncal.cfg).
