# The extruder on the Drivers tab (0.40.1, helper `extdrv`)

Not run on a real printer yet. Everything below was checked with unit tests,
the browser tests against the mock printer, and batch mode on stock Klipper
v0.14 and Kalico (real Klipper code, simulated MCU).

## What it does for the user (README text)

**The extruder's driver and motor are on the Drivers tab.** Until now
MotionCal only looked at the motion motors (`[stepper_…]`), so the extruder
and its driver were not shown anywhere. The extruder now has the same card as
X and Y, after the motion motors: what its driver can do, what it is set to
right now, the checks against Trinamic's documents, the motor picker, and what
MotionCal would set.

- **Found by itself.** The extruder's driver usually sits on the toolhead
  board and in an included file such as `nitehawk-36.cfg`. MotionCal reads the
  config Klipper loaded, with every included file already merged in, so there
  is nothing to point it to.
- **Speeds are filament speeds.** An extruder moves filament, not the
  toolhead. Every speed on its card is millimetres of filament per second,
  with the flow in mm³/s next to it. The card also says how much filament one
  turn of the motor feeds. These figures are arithmetic from
  `rotation_distance`, `gear_ratio`, `full_steps_per_rotation` and
  `filament_diameter` in the config; nothing is measured.
- **Rules that belong to a motion axis are left out, and the card says
  which.** Phase correction, a preferred chopper mode (StealthChop is a
  choice on an extruder, not a fault), sensorless homing, and advice about
  CoolStep are not applied. An active CoolStep is a hint on the extruder's
  card, not a warning, and MotionCal's proposal never changes it there.
  The rules that hold for any motor stay: chopper timing, chopper frequency,
  and the current StealthChop needs to tune itself.
- **Run and hold current are shown as configured.** No advice is given on an
  extruder's hold current.
- **The motor picker works for it.** The small extruder motor
  `ldo-36sth20-1004ahg(xh)` (LDO Orbiter and others) is in the list. The
  choice is stored as `[motioncal_driver extruder]` through the waiting list.
- **"Use these settings…" works for it, always by itself.** The extruder is
  never offered together with motion motors, and they are never offered with
  it. Its driver has no part in phase correction, so changing it makes no
  calibration result stale and holds no table back.
- **TMC Autotune on the extruder** (`[autotune_tmc extruder]`) is named on the
  card, and a save asks to switch it off first, exactly as for X and Y.
- **Only the first extruder has a card.** Further extruders (`[extruder1]`),
  extra extruder motors (`[extruder_stepper …]`), an `[extruder]` without a
  motor of its own, and an extruder whose driver is not a TMC that Klipper can
  read are listed on the tab under "Extruder motors without a card", each with
  the reason.

With the settings from the Orbiter v2.0 maker's sheet (0.85 A, SpreadCycle,
toff 4, tbl 0, hstrt 7, hend 6) on a TMC2209 the card shows "nothing against
the rules" and "MotionCal would change nothing here". That is the outcome of
the datasheet checks only; it says nothing about how quiet the motor runs.

## Commands and options

No new command. These now take the extruder:

- `MOTIONCAL_DRIVER_REPORT [STEPPER=extruder]`: the console report lists the
  extruder after the motion motors, with one extra line for the feed per
  motor turn and one line naming what is not applied to an extruder. Without
  `STEPPER=` it ends with the extruder motors that are not covered.
- `MOTIONCAL_DRIVER_MOTOR STEPPER=extruder MOTOR=<name>` (or the custom
  values, `VOLTAGE=`): writes `[motioncal_driver extruder]` through the
  waiting list.
- `MOTIONCAL_DRIVER_SET STEPPER=extruder [QUEUE=1|SAVE=1] [AUTOTUNE_OFF=1]
  CONFIRM=1`: as for the other motors. `COOLSTEP=` has no effect on an
  extruder (its CoolStep is never changed). `HYSTERESIS=1` is refused off a
  TMC2660 as before; for the extruder the refusal now names
  `MOTIONCAL_TUNE_EXTRUDER`.
- Side effect of the same change: `MOTIONCAL_DRIVER_APPLY STEPPER=extruder
  TOFF= HSTRT= HEND=` (the measured tune's apply command) also works for the
  extruder now, through the same checks, waiting list and read-back.

New config section: `[motioncal_driver extruder]` (same options as for a
stepper).

## How it is built

- `motioncal/discovery.py`: the extruder is NOT put into `info["steppers"]`.
  It gets its own keys: `info["extruders"]` (`{"extruder": entry}`; the entry
  has the keys of a stepper entry plus `kind: "extruder"`, `mm_per_rev`,
  `filament_diameter`, `nozzle_diameter`, `max_extrude_only_velocity`,
  `max_extrude_only_accel`), `info["extruders_not_covered"]`
  (`[{"name", "why"}]`) and `info["extruder_motors"]`. A
  `[motioncal_driver extruder]` section goes to `extruder_motors`, not to
  `motors`. Reason: `steppers` and `motors` are part of the fingerprint that
  makes calibration results stale and switches phase correction off, and
  every feature that lists motion motors reads `steppers`. New helper
  `discovery.is_extruder_name()`.
- `klippy_extras/motioncal.py`, `_driver_of()`: falls back to
  `info["extruders"]`. That one lookup is what lets the report, DRIVER_SET,
  DRIVER_APPLY, the waiting list's commit and the read-back after a restart
  work for the extruder. `_tunable_motors()` (the X/Y list of the measured
  driver tune) is unchanged and still X/Y only.
- `motioncal/drivercalc.py`: `is_extruder(d)`, `flow()`, `speed_text()`.
  For `kind == "extruder"`: switching speeds in filament mm/s with the flow;
  the CoolStep row is "CoolStep above" (no "stall detection"); an active
  CoolStep is a hint without the phase correction sentence and the proposal
  keeps `semin`; the geared-motor hint speaks of filament; the hysteresis
  lines name the extruder driver tune instead of the measured X/Y test.
  Nothing changes for a motion motor.
- `motioncal/driver_report.py`: `steppers()` returns the motion motors, then
  the extruder; `stepper_info()`, `not_covered()`, `extruder_facts()`. The
  report of an extruder has `kind: "extruder"`, `not_applied` (the list shown
  on the card), `extruder` (feed per turn, steps per mm, mm³ per turn), no
  "Phase correction" and no "Stall detection for sensorless homing" row in
  the capabilities, and the plain label "not run on a real printer yet"
  whatever the driver type. The report as a whole has a new key
  `not_covered`. `others` is still motion motors without a TMC driver only.
- The page: the extruder uses the existing card (`drvCard`). Four small
  hooks call new functions (`exdFacts`, `exdNot`, `exdIntro`, `exdSame`);
  three help texts (`exd_card`, `exd_not`, `exd_cover`).

### Checked in Klipper's and Kalico's source

- The extruder's stepper is created by `ExtruderStepper` with
  `stepper.PrinterStepper(config)` and is named after its section:
  `extruder`, `extruder1`, …; an `[extruder_stepper <name>]` is named
  `extruder_stepper <name>` (stock `klippy/kinematics/extruder.py` lines
  9-18 and 265-267; Kalico the same file, lines 199-221 and 653-655).
- A TMC section finds its motor by the rest of its own name
  (`stepper_name = ' '.join(name.split()[1:])`, `tmc.py`), so
  `[tmc2209 extruder]` belongs to `extruder`, and `SET_TMC_FIELD
  STEPPER=extruder`, `stepper_enable.lookup_enable("extruder")` and
  `force_move.lookup_stepper("extruder")` work as for a motion motor. Same in
  Kalico.
- `[extruder]` may have no `step_pin` (the motor is then an
  `[extruder_stepper]`): MotionCal lists that as not covered.
- MotionCal reads a driver through the TMC object's `fields` and, for the
  two TMC2240 ADC values, `mcu_tmc.get_register`. Neither call knows which
  MCU the driver is on, so a driver on a toolhead board goes through the
  same calls. (Read in the source; batch mode has one simulated MCU, see
  "not tested".)
- Stock Klipper: an explicit `stealthchop_threshold: 0` on a TMC2209 does
  not switch StealthChop off entirely; `TMCStealthchopHelper` then enables
  it with the largest TPWMTHRS, which means StealthChop at standstill only.
  The card shows exactly that ("SpreadCycle, StealthChop at standstill").
  This is Klipper's behaviour, not a MotionCal finding.

## Edits to shared files

- `web/index.html`
  - CSS: two lines above `/* [css:extdrv] */` (`.exd-not`, `.exd-cover`,
    `.exd-h`).
  - JS: one block above `/* [js:extdrv] */` (help texts, `HELP_MATCH`,
    `exdSame`, `exdFacts`, `exdNot`, `exdIntro`).
  - In the drivers block (mine for this build): `drvCard` gets `exdFacts(r)`
    in the facts, `${exdNot(r)}` after the "Not checked" list, and
    `data-help` "exd_card" for an extruder; `renderDrivers` gets
    `${exdIntro(d)}` in the intro and ignores extruders when deciding whether
    to show the "Keep CoolStep" box; `drvUse` filters `others` with
    `exdSame()`, and for an extruder changes one sentence of the dialog body
    and the note about phase correction; `drv_about` help gets one paragraph.
- `klippy_extras/motioncal.py`: `_driver_of()` only (four lines).
- `test/web/mock_drivers.py`: the mock's extruder is marked
  `kind: "extruder"`; `MOCK_EXTRUDER=orbiter|stealth|none` and
  `MOCK_EXT_AUTOTUNE=1`; `gather()` passes `kind`, `filament_diameter`,
  `nozzle_diameter`; `report()` returns `not_covered`; `/mock/drv?set=
  NAME:field=value,…` sets driver fields.
- `test/web/run_all.py`: three units (`extruder_drivers`,
  `extruder_drivers@autotune`, `extruder_drivers@none`).
- Not shared, but changed: `motioncal/discovery.py`,
  `motioncal/drivercalc.py`, `motioncal/driver_report.py`,
  `klippy_extras/motioncal_driver.py` (comment only).

## Existing tests

None needed a changed expectation. `test/web/drivers_view.py` and
`motor_form.py` pass unchanged. The mock's default extruder (a TMC2660, there
to show the hysteresis formula) is now of kind "extruder", so its card has
the "Not applied to an extruder" list; the existing test does not look at
that.

## What I tested

- `python3 -m pytest -q tests/test_extruder_drivers.py`: 43 tests. Discovery
  with `[extruder]` and `[tmc2209 extruder]` in an included file; gear ratio;
  the not-covered cases; the fingerprint stays identical when an extruder
  appears, its motor is chosen, its driver settings change or its gearing
  changes (`changed == []`, `stale == []`, phase correction not switched
  off); warnings and missing items identical with and without an extruder;
  the report, console text, motor command, DRIVER_SET until restart / queue /
  put back, the TMC Autotune take-over, CoolStep and StealthChop on an
  extruder against the same settings on X; filament speed and flow arithmetic
  checked against the formula; a guard that only `discovery.py`,
  `driver_report.py`, `exp_extruder.py` and `_driver_of()` read
  `info["extruders"]`.
- `python3 test/web/run_all.py --only extruder_drivers,extruder_drivers@autotune,extruder_drivers@none,drivers_view,motor_form`:
  5 of 5 pass. Screenshots of the card, the intro and the dialog in the
  three themes and at 390 px are in `/tmp/build0401/extdrv/shots/`; I looked
  at them.
- Batch mode, configs in `/tmp/build0401/extdrv/batch/` (`toolboard.cfg` is
  included and holds `[extruder]`, `[tmc2209 extruder]` with a 0.100 ohm
  sense resistor and an `[extruder_stepper feeder]`):
  - stock Klipper (`p_s.cfg`, `run.gcode`) and Kalico (`p_k.cfg`): 0
    tracebacks; `MOTIONCAL_DRIVER_REPORT` lists the extruder and
    "extruder_stepper feeder: not covered"; `MOTIONCAL_DRIVER_MOTOR
    STEPPER=extruder MOTOR=ldo-36sth20-1004ahg(xh)` queues the section;
    `MOTIONCAL_DRIVER_SET STEPPER=extruder CONFIRM=1` says "already as
    MotionCal would set it" with the maker's settings and sets toff 3 after
    toff 1 / tbl 1 was put into the driver; `HYSTERESIS=1` refused;
    `MOTIONCAL_DRIVER_APPLY STEPPER=extruder` works; `MOTIONCAL_STATUS` and
    `MOTIONCAL_PHASE ACTION=STATUS` list the motion motors only (no extruder); `discovery.json`
    shows `changes.changed == []`; `MC_JSONCHECK ok`.
  - with `[autotune_tmc extruder]` (the test rig's stand-in for the plugin;
    `p_sa.cfg`, `p_ka.cfg`, `run2.gcode`), both firmwares: a queued save
    without `AUTOTUNE_OFF=1` is refused with the plain reason, with it the
    change is queued, `MOTIONCAL_DISCARD_PENDING` puts the driver back; 0
    tracebacks.
- One full `python3 -m pytest -q tests` at the end: every failure was in
  another helper's files while they were still editing (tower generator,
  include saving, the web endpoint list); none in mine.

## What I could not test

- Anything on a real printer. No extruder driver has been read or set
  through MotionCal on hardware.
- A driver on a second MCU: batch mode here has one simulated MCU. That the
  calls are the same was read in the source, not run.
- The real klipper_tmc_autotune plugin with an extruder: the stand-in only
  sets a few fields at connect.
- `SAVE_CONFIG` for the extruder end to end in batch mode (it rewrites the
  config and restarts). The hand-over to `configfile.set` and the comment-out
  of `[autotune_tmc extruder]` are covered by the unit tests.

## For the lead to decide or know

1. **Saving into included files.** `driver_report.cmd_set` and `cmd_motor`
   still call `ml._in_includes(...)` and raise the old "set in an included
   file" refusal when it returns something. I left that alone as told. While
   I worked, `tests/test_driver_report.py::…included_file…` (two tests)
   started failing because `incsave` changed what `_in_includes` returns; if
   `incsave` needs those two call sites in `driver_report.py` changed, that
   is fine by me.
2. **The guard test** (`test_only_the_drivers_tab_code_reads_the_extruder_entry`)
   fails if another module starts reading `info["extruders"]`. Allowed today:
   `discovery.py`, `driver_report.py`, `exp_extruder.py`, and `_driver_of()`
   in the Klipper module. Add to the list in the test if that is intended.
3. **Console format.** The driver report's "run current" is now printed with
   two decimals for every motor (it was `1.4004028830530453 A`).
4. **The "Keep CoolStep" box** no longer appears because of the extruder
   alone, since the proposal never changes an extruder's CoolStep.
5. **Sense resistor** is read from the config and stored in discovery, but
   not shown on the card (it is not shown for X and Y either). The checks
   use the current Klipper reports and the current setting the chip holds,
   so 0.100 and 0.110 ohm give the same card for the same current.
6. **`MOTIONCAL_STATUS`** still lists the motion motors only. I did not add
   the extruder there because that list prints features such as shaper and
   belts.
7. The Orbiter v2.5's own sheet was not found (only v2.0's); nothing in the
   code depends on either.
