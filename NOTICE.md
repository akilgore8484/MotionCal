# MotionCal: notices and provenance

MotionCal was called MotionLab up to version 0.6.20; where an older note or
file name says MotionLab, it is this project. An unrelated motion-sensor
(IMU) calibration tool is also named MotionCal; this project has nothing to
do with it and shares no code with it.

MotionCal is free software under the GNU General Public License, version 3
(see `LICENSE`). Copyright (C) 2026 MotionCal contributors.

## Projects MotionCal learned from

MotionCal was written to do what two existing projects do, in one plugin.
Neither project's files are part of MotionCal, and MotionCal is not a fork of
either. Their source was read to learn how they behave; that behaviour is
written down in `docs/behaviour-spec.md`, and MotionCal's code was written
from it, in its own structure.

* **klipper-phase-correction**, by tetsu97, GPL-3.0.
  <https://github.com/tetsu97/klipper-phase-correction>
  Taken as ideas: correcting motor harmonics by wrapping a stepper's
  kinematics in Klipper's step generation, and calibrating that correction
  with an accelerometer.
* **Wobblescope**, by mjonuschat, GPL-3.0-or-later.
  <https://github.com/mjonuschat/wobblescope>
  Taken as rules: the measurement procedures and analysis rules for input
  shaper, belts, vibrations and the axes map. MotionCal's belt scoring
  (windows, tolerance, health bands and their names) follows Wobblescope's on
  purpose, so both tools give the same verdict from the same recording.
* **Shake&Tune** (Klippain), GPL-3.0: the origin of the cross-belt "good
  zone" curve, by way of Wobblescope.

## Software MotionCal uses at run time

* **Klipper** (GPL-3.0) or **Kalico** (GPL-3.0): MotionCal runs inside the
  installed Klipper, calls its own input shaper calculation, and compiles its
  step-timing helper against the installed Klipper's headers. Text that has
  to match Klipper exactly (protocol message formats, option names, the
  resonance CSV header) is Klipper's.
* **NumPy** (BSD-3-Clause), from Klipper's Python environment.

* **Instrument Sans** (SIL Open Font License 1.1) and **JetBrains Mono** (SIL
  Open Font License 1.1), Latin subsets, embedded in the dashboard page since
  0.32.0. Licence texts: `docs/fonts/`.

Nothing else is bundled: the dashboard is one HTML file that loads no outside
scripts, fonts or images (the two fonts above are inside the file).

## How the "no copied code" claim can be checked

`tools/similarity_scan.py <checkout of the other project>` compares every
source file of MotionCal with every source file of the other project, in all
the languages either uses, three ways: identical lines, lines identical after
renaming every identifier, and shared literals (colour values and quoted
text). The last pass is the one that works across languages.

Result for MotionCal 0.42.2 against klipper-phase-correction cb6f06d
(2026-12-18), Wobblescope 1875ecc (2026-12-22) and Shake&Tune 354ee4b
(2026-01-16):

| | identical runs (3+ lines) | renamed runs (5+ lines, 120+ chars) | shared colours | shared quoted texts |
|---|---|---|---|---|
| klipper-phase-correction | 0 | 33 | 0 | 16 |
| Wobblescope | 0 | 3 | 0 | 5 |
| Shake&Tune | 0 | 2 | 0 | 2 |

(The shaper tower, the extruder parts and the included-file save added three
renamed runs and three shared texts; all are named below.)

What the remaining matches are:

* The renamed runs are 5 to 13 lines each: import lists (the longest, 13
  lines, is the alphabetical list of standard-library imports at the top of
  `test/web/run_all.py`, and 0.40.0 added one more of the same kind
  at the top of `tests/test_stealth.py`; the next two are
  standard-library imports at the top of a module and a test; another is a
  test file's list of standard-library imports; 0.40.1 added three more
  lists of standard-library imports, at the top of `motioncal/tower_print.py`,
  `tests/test_cfgsave_includes.py` and `tests/test_extruder_tests.py`, and
  0.40.2 one at the top of `test/web/shaper_view.py`, and 0.40.3 one at
  the top of `test/web/install_notice.py`, 0.41.0 nine at the top of
  new test files, and 0.42.2 three, in `motioncal/rundata.py` and two tests), a list of field assignments in `motioncal/analysis/shaper_fit.py`,
  a six-line stand-in for Klipper's
  driver field helper in `tests/test_phase_coolstep.py` (0.40.3: two one-line
  methods, `lookup_register` and `get_field`, with the names and arguments
  Klipper's own helper has, so any stand-in for it has this shape), the
  opening lines of a
  unittest test class, constructor field
  assignments, and the few lines every Klipper kinematics wrapper must
  contain (assigning the callbacks of `struct stepper_kinematics`,
  returning it, freeing it).
* The shared texts are Klipper's own strings (`queue_step oid=%c ...`,
  `set_next_step_dir ...`, `homing:homing_move_begin`, `struct
  stepper_kinematics *`, Kalico's `_high_precision_stepcompr...` attribute,
  the resonance CSV header, Klipper's shutdown message), one CSS property,
  the phrase "Calibrate phase correction", the standard HTTP header names
  `Access-Control-Allow-Origin/-Methods/-Headers` (the service), Klipper's own
  commands `SET_VELOCITY_LIMIT ACCEL=%d` and `SET_TMC_CURRENT STEPPER=%s
  CURRENT=%.4f`, Klipper's pin name `tmc5160_stepper_x:virtual_endstop` and
  the message "home all axes first (G28)" (both in tests since 0.40.0), the
  config heading `[autotune_tmc stepper_x]` (a test), a regular expression
  for Klipper's `struct stepcompress *sc;`, the HTML of a "Not now" button,
  Klipper's own command for switching the input shaper off
  (`SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0`, in the tower file) and
  `SET_VELOCITY_LIMIT ACCEL=6000` in a test, and the belt verdict "Mechanical
  issue detected", which is one of the band names kept identical to
  Wobblescope's on purpose (see above).

This is not a claim of a clean-room process: the same author read the other
projects and wrote MotionCal. It is a claim that no code was copied, with the
means to check it.

## The dashboard's colours and logo

Up to 0.6.19 the charts used the default palette of a general data
visualisation guide; klipper-phase-correction's dashboard uses the same
default, so the two looked alike without either copying the other. Since
0.6.20 MotionCal has its own palette, built around the logo's blue and
checked for colour-vision-deficiency separation and contrast in light and
dark mode. The logo (one vibration ringing down to rest) was drawn for
MotionCal.

## Resonance-Stuff (Reth)

The dashboard's help texts and the reports' "Worth checking" notes use
troubleshooting observations from Reth's Resonance-Stuff repository
(github.com/The-Original-Reth/Resonance-Stuff, commit 5846107), which has no
licence. Nothing from it is copied: the observations are retold in
MotionCal's own words, and a check of every 7-word run in MotionCal's page,
hints module and README (the text that is now `docs/release-notes.md`)
against the repository's documents found none in common (0.23.0).

## Motor data and driver rules (0.40.0)

The motor list (`motioncal/data/motors.json`) holds values read from the
makers' own public datasheets and product pages; each entry carries the
address it was read from, and `docs/motors-sources.md` lists them all with
the date read. Nothing in it comes from another project's motor database.

The rules the Drivers tab checks, and the formulas behind the settings
MotionCal proposes, come from Trinamic's (Analog Devices') own datasheets
and application notes; each check names its document and section on the
page, and `docs/notes-0.40.0/drivers.md` lists what was verified against which
document. The code that applies them is MotionCal's own; TMC Autotune's code
and tables were read for research and not used.


## The shaper tower (0.40.1)

The model printed by the shaper comparison tower is the ringing tower from
Klipper's documentation (`docs/prints/ringing_tower.stl`, part of Klipper,
GPLv3; Kalico carries the same file). MotionCal does not ship it or any data
taken from it: the file is read from the printer's own Klipper folder when a
tower print is set up. The code that reads the model, cuts it into layers,
adds the band marks and writes the print file (`motioncal/tower/`) is
MotionCal's own; no slicer's code was used. The print settings (vase mode,
80 to 100 mm/s walls, pressure advance off, minimum cruise ratio 0) follow
Klipper's "Resonance Compensation" guide.

## The input shaper recommendation (0.40.2)

MotionCal's own recommendation (MZV first, then EI, then the hump shapers;
never ZV) chooses among the fits that the firmware's own `shaper_calibrate`
produced; it fits nothing itself. The order follows the advice in Klipper's
documentation (`docs/Resonance_Compensation.md`) and Kalico's
(`docs/Bleeding_Edge.md`), and the 5 % "good enough" line is the vibration
tolerance used in the shaper table of Klipper's documentation; choosing that
figure as the threshold is MotionCal's decision. The observation that ZV
mainly cancels the main peak is retold from Reth's "How to read input shaper
graphs" (Resonance-Stuff, see above; no licence, nothing copied).
