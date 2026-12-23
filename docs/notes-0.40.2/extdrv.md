# 0.40.2, helper `extdrv`: the StealthChop hint on the extruder's card, and the homing label

Two small changes, both wording and display only. No driver setting, no
motion and no threshold logic was touched.

## What changed for the user (README text)

**A hint when the extruder runs in StealthChop.** When StealthChop is active
while the extruder motor turns, the extruder's card on the Drivers tab and
`MOTIONCAL_DRIVER_REPORT` now say:

> StealthChop is on for the extruder. Klipper's documentation says
> SpreadCycle generally gives more torque and better positional accuracy, and
> that StealthChop may or may not be adequate for an extruder. If the
> extruder clicks or under-extrudes, switch to SpreadCycle.

- It is a **hint**, not a warning: it has the blue "Hint" pill and counts as
  "1 hint" at the top of the card, never as a warning.
- MotionCal changes nothing because of it. "What MotionCal would set" never
  switches an extruder's mode.
- Three cases are told apart from what the driver holds:
  - **SpreadCycle always**: no hint.
  - **StealthChop only while the motor stands still** (what
    `stealthchop_threshold: 0` gives on a TMC2209; the card's mode line reads
    "SpreadCycle, StealthChop at standstill"): no hint.
  - **StealthChop while the motor turns**: the hint. With a speed threshold
    the heading names where it applies, in the card's own filament figures,
    for example "StealthChop is on for the extruder below 5.0 mm/s of
    filament (12 mm³/s of flow with 1.75 mm filament)", and the text starts
    "Above that speed the driver runs SpreadCycle."
- The source is named under the hint and in the card's help: Klipper's
  documentation, TMC drivers page (`docs/TMC_Drivers.md`, the section
  "Setting spreadCycle vs stealthChop Mode" and the question "Can I use
  stealthChop mode on an extruder with pressure advance?").
- Motion motors (X, Y, Z) are unchanged, word for word.

0.40.1 deliberately showed no note for StealthChop on an extruder. The entry
in "Not applied to an extruder" that said so now reads **"A required chopper
mode"**: X and Y need SpreadCycle for phase correction, an extruder does not,
the mode is shown and never changed, and StealthChop while the motor turns
gets the hint. The card's help and the list's help were reworded to match.

**The "not run on a real printer yet" label of sensorless homing tuning now
follows the driver.** The test has run on a real printer with SGTHRS on a
TMC2209 (a Voron 0.2; reported by its owner, no report file seen), so that
path no longer carries the label. With SGT (TMC5160, TMC2130, TMC2240) and
SG4_THRS it has not run on a real printer, and the label stays.

What shows where:

| place | TMC2209 axis (SGTHRS) | SGT axis (TMC5160 / 2130 / 2240) |
|---|---|---|
| Experimental tile | "~3–6 min per axis · about 40 homing moves into the end of its travel" | the same, then " · X (SGT): not run on a real printer yet" (each such axis is named) |
| start dialog, red box | no such sentence; "Stay at the printer with the emergency stop in reach…" stays | "**With SGT (TMC5160) it has not been run on a real printer yet.**", changing with the axis chosen in the dialog |
| start dialog, the axis' own line | no tag | the tag "Not run on a real printer yet" after the axis letter |
| result card heading | no tag | the tag |
| Use… dialog | "After using a value, home the axis several times and watch it before you rely on it." (grey) | "Not run on a real printer yet: after using a value, …" (amber) |
| console, without CONFIRM=1 | "… the motor may click. Stay at the printer with the emergency stop in reach, …" | "… With SGT it has NOT been run on a real printer yet. Stay at the printer …" |
| console, at the start of a run | "… Keep the emergency stop in reach" | "… With SGT this test has not run on a real printer yet: keep the emergency stop in reach" |
| help of the result card | one paragraph for both: "What has run on a real printer. With SGTHRS on a TMC2209 the test has run on a real printer … With SGT (TMC5160, TMC2130, TMC2240) and SG4_THRS it has not run on a real printer yet …" | same |

A printer with one of each (the owner's Voron 2.4: X sensorless on a TMC5160, Y
on a switch): Y is listed as "cannot be tuned: this axis homes on a switch"
as before and carries no label; X is on the SGT path, so the tile reads
"… · X (SGT): not run on a real printer yet", the dialog's red box has the
sentence, X's line and its result card carry the tag. On the Voron 0.2 (X
and Y on TMC2209) nothing carries the label.

For the first moment after the page loads, before the printer has said which
drivers it has, the tile reads "… · with SGT drivers not run on a real
printer yet"; it settles as above once the answer is in.

A result recorded by 0.40.0 or 0.40.1 has the old label stored in it for
every driver. The page goes by the result's driver setting (`field`), so an
old TMC2209 result also shows without the tag.

## Commands and options

None new or changed. `MOTIONCAL_DRIVER_REPORT` prints the hint as
`[note] StealthChop is on for the extruder. Klipper's documentation says …
Source: Klipper's documentation, TMC drivers page (…)`. The console's list
"not applied to an extruder" now names "A required chopper mode" in place of
"StealthChop or SpreadCycle". The help line of `MOTIONCAL_TUNE_HOMING` says
"run on a real printer with SGTHRS on a TMC2209 only; not yet with SGT or
SG4_THRS".

`homing_info` (web): each axis now has `label` ("" or the label text); the
top-level `label` is the label when any axis that can be tuned carries it,
else "". A homing result's `label` follows the same rule.

## How it is built

- `motioncal/drivercalc.py`: `extruder_stealth_hint(d)` (returns the finding
  or None), `EXTRUDER_STEALTH`, `EXTRUDER_STEALTH_TITLE`, source
  `SOURCES["klipper_docs"]`; one call in `findings()`. Level `NOTE`, which
  the page shows as "Hint". It uses the existing `stealth_in_use()` (gate
  open and TPWMTHRS below its largest value) and the existing `speeds()` row
  for the threshold text, so the hint and the card's "StealthChop below" row
  cannot disagree. Only for `kind == "extruder"`.
- `motioncal/driver_report.py`: the `EXTRUDER_NOT_APPLIED` entry reworded.
- `motioncal/exp_homing.py`: `RUN_ON_PRINTER = ("sgthrs",)` and
  `label_for(field)`; used in `info()`, in the result record and in the two
  console messages; the module docstring says what has run where.
- Page: `homNot(o)` (by the driver setting; falls back to the stored label
  when a record has no `field`), `homD()` for the tile's line, `#homNotYet`
  in the start dialog.

Checked in the documentation (read 2026-12-22): stock Klipper
`docs/TMC_Drivers.md` lines 61-69 and 471-480, Kalico's copy lines 61-69 and
457-466: both say that SpreadCycle in general provides greater torque and
greater positional accuracy than StealthChop, and, on an extruder, that
StealthChop may produce lower torque or more heat and "may or may not be an
adequate mode for your particular printer". The hint is MotionCal's own
sentence; nothing longer than that short phrase is quoted.

## Edits to shared files

- `web/index.html`
  - `exd` block: the "SpreadCycle or StealthChop" bullet of the `exd_card`
    help rewritten; one paragraph added to the `exd_not` help.
  - `hom` block: the block comment; `HOM_D` without the label, new
    `HOM_D0`, `homNot`, `homD`; the label paragraph of the card's help;
    `homTileApply` uses `homD()`; `homAxisRow` adds the tag for an SGT axis;
    the start dialog's sentence became `<b id="homNotYet">` filled by the
    dialog's `check()`; the card heading's tag and the Use… dialog's last
    line are conditional (`#xsHomAfter`); the tile registers with `HOM_D0`.
  - No CSS added; nothing under the `extdrv` markers (the hint uses the
    card's existing "Hint" row).
- `klippy_extras/motioncal.py`: the help text of `MOTIONCAL_TUNE_HOMING`
  (two lines).
- Test side: `test/web/mock_homing.py` (label by the rule),
  `test/web/homing_view.py`, `test/web/extruder_drivers.py`.
- Not shared, changed: `motioncal/drivercalc.py`, `motioncal/driver_report.py`,
  `motioncal/exp_homing.py`, `tests/test_extruder_drivers.py`,
  `tests/test_homing.py`. `test/web/run_all.py` and `mock_drivers.py` were
  not changed (the hint cases are set through the mock's existing
  `/mock/drv?set=` call inside the `extruder_drivers` unit).

## Expectations that changed, on purpose

- `tests/test_extruder_drivers.py`: "StealthChop or SpreadCycle" became "A
  required chopper mode" in two assertions.
- `tests/test_homing.py`: a TMC2209 run's `label` is "" and its console
  lines no longer say "real printer" (two tests); the info test also checks
  the per-axis labels.
- `test/web/extruder_drivers.py@autotune`: StealthChop with an active
  CoolStep now shows "2 hints" (was 1).
- `test/web/homing_view.py`: the default printer (TMC2209) expects no label
  on tile, dialog, card, help heading and Use… dialog; the `sgt` variant
  expects it in all of them.

## What I tested

- `python3 -m pytest -q tests/test_extruder_drivers.py tests/test_driver_report.py tests/test_drivercalc.py tests/test_homing.py`:
  208 passed. New: the hint's words, level and source; StealthChop at every
  speed, below a threshold (figure checked against the formula and against
  the card's own row), at standstill only, SpreadCycle, the same four on an
  SPI driver's `en_pwm_mode`, a threshold whose speed cannot be worked out;
  never on a motion motor; the proposal and `MOTIONCAL_DRIVER_SET` leave
  `en_spreadcycle` and `tpwmthrs` alone; the console line; `label_for` for
  every driver the homing test can tune; console and result label for a
  TMC2209 and for an SGT printer.
- `python3 -m pytest -q tests` at the end: 970 passed, 4 skipped. (One run
  before that had 10 failures, all in `tests/test_extruder_tests.py` while
  the `exttest` helper was editing.)
- Browser: `python3 test/web/run_all.py --only drivers_view,motor_form,extruder_drivers,extruder_drivers@autotune,extruder_drivers@none,homing_view,homing_view@sgt,homing_view@none`:
  8 of 8. `extruder_drivers`, `extruder_drivers@autotune` and
  `homing_view@sgt` also with `--theme machined` and `--theme clean`: pass.
  The hint's pill is checked to be the "Hint" one; Use… stays greyed out;
  nothing is sent to the printer by looking.
- Screenshots looked at, in `/tmp/build0402/extdrv/shots/`:
  `hint_always_<theme>.png`, `hint_threshold_instrument.png`,
  `hint_standstill_instrument.png`, `sgt_dialog_<theme>.png`,
  `sgt_card_<theme>.png`, `dialog.png` and `card_<theme>.png` (TMC2209).
- Batch mode, stock Klipper and Kalico, configs under
  `/tmp/build0402/extdrv/batch/` (the 0.40.1 rig with `[tmc2209 extruder]`
  in the included `toolboard.cfg`), `run.gcode`:
  - `stealthchop_threshold: 999999` (`sall`, `kall`): mode StealthChop, the
    hint in the report, "MotionCal would change nothing here",
    `MOTIONCAL_DRIVER_SET STEPPER=extruder CONFIRM=1` answers "already as
    MotionCal would set it".
  - `stealthchop_threshold: 5` (`sthr`, `kthr`): "StealthChop is on for the
    extruder below 5.0 mm/s of filament (12 mm³/s of flow with 1.75 mm
    filament). Above that speed the driver runs SpreadCycle. …" The 5.0 is
    worked out from the register Klipper wrote (TPWMTHRS 220) and comes back
    as the configured 5 mm/s.
  - `stealthchop_threshold: 0` (`szero`, `kzero`): "SpreadCycle, StealthChop
    at standstill", no hint.
  - A sensorless X on an SGT driver (`shom`: TMC5160, `khom`: TMC2240) with
    `hom.gcode`: `MOTIONCAL_TUNE_HOMING AXIS=X` prints "With SGT it has NOT
    been run on a real printer yet."; Y on a switch is refused as before.
  All eight runs: 0 tracebacks, `MC_JSONCHECK ok`.

## What I could not test

- Anything on a real printer. The hint has not been seen on a real extruder
  in StealthChop (the owner's extruders run `stealthchop_threshold: 0`, which
  shows no hint).
- A homing run with CONFIRM=1 in batch mode on the SGT path (the unit tests
  cover the run's console line with the pretend axis).
- A TMC2240 homing with SG4_THRS: covered by `label_for` only.

## For the lead

1. **"1 hint" replaces "nothing against the rules"** at the top of the card
   when the hint shows, as for every hint on that card (the CoolStep hint on
   an extruder behaves the same since 0.40.1). The warning count is
   untouched. If the contract's "not counted in the lamp count" meant the
   hint should not appear in the hint count either, that is a two-line
   change in `drvCard` (do not count findings whose source is
   `klipper_docs`); I kept the card consistent instead.
2. The heading above the list is still "Checks against Trinamic's
   documents"; this one hint's source is Klipper's documentation and says so
   on its own line.
3. The extruder card's own label ("not run on a real printer yet" in its
   head, and the last sentence of its help: "no printer has shown this card
   through MotionCal so far") was not in my items and is unchanged. If the
   card was seen on the CoreXY printer with Kalico with 0.40.1 it is out of date.
4. The homing rule lives in two places that must agree:
   `exp_homing.RUN_ON_PRINTER` and `homNot()` in the page (needed there for
   results recorded before 0.40.2). Both carry a comment pointing at the
   other.
5. The Voron 0.2 homing run is on the owner's word; the module docstring
   says so. If its report zip arrives and shows something else, the label is
   one tuple to change.
