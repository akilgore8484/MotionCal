# Shaper comparison tower: the print generator (helper `towergen`)

Not run on a real printer yet. Everything below was checked with unit tests,
with pictures of the generated path, and by feeding the generated files to
real Klipper and Kalico code with a simulated controller board.

## What it does for the user (README text)

MotionCal can now write the print file for the shaper comparison tower
itself. It reads the standard ringing tower from Klipper's documentation
folder on the printer (`docs/prints/ringing_tower.stl`; MotionCal ships no
copy of it), cuts it into layers, and writes one print:

* a brim and a solid base 1 mm thick, so the thin wall stands firmly;
* above the base, one unbroken wall that climbs steadily ("vase mode"), the
  way the ringing test is meant to be printed;
* the wall is split into bands by height: a short reference band at the
  bottom and up to three bands above it. The file switches settings at the
  start of each band;
* small upright ticks mark the bands so they can still be told apart with
  the print in the hand: one tick for band 1, two for band 2, three for
  band 3. They sit on the two back faces (the ones with the model's X and Y
  letters), near the ends of the legs. The front faces, where ringing is
  judged, are printed exactly as the model has them;
* on a bed too small for the 120 mm tower plus brim, the tower is made
  smaller in X and Y only (height stays 60 mm) and the dialog says by how
  much. Below 60 % of full size MotionCal refuses and says how big the bed
  would have to be.

Numbers for the default settings (0.4 mm nozzle, 0.2 mm layers, 0.45 mm
lines, 100 mm/s, 5 mm brim), all arithmetic from the written path, not
measurements:

| | full size | 120 mm bed (Voron 0.2) |
|---|---|---|
| size printed | 120 x 120 x 60 mm | 106.2 x 106.2 x 60 mm (88.5 %) |
| filament | 6.21 m | 5.43 m |
| time, path length / speed only | 34.8 min | 30.3 min |
| time with acceleration 5000 mm/s2 counted | 38.9 min | 34.2 min |
| lines in the file / size | 26,300 / 0.9 MB | 25,800 |

This is longer than the "about 27 minutes, about 6 m" I gave the owner earlier:
that figure had no base and no brim.

## Interface (as fixed in the contract)

`from motioncal.tower import build, TowerError`

`build(stl_path, opts) -> {"gcode": str, "summary": dict}`; raises
`TowerError(plain words)`. No Klipper imports, no file writes, standard
library + numpy only.

All contract settings are supported with the contract's defaults: `bed`,
`nozzle`, `filament` (required), `layer_height` 0.2, `line_width`
1.125 x nozzle, `speed` 100, `first_speed` 30, `travel_speed` 150, `brim` 5,
`ref_height` 6, `bands` (required, 1..3), `ticks` True, `flow` 1.0, `fan`
(default 1.0), `start`, `end`, `band_start` (bands + 1 lists; default empty),
`after_first_layer`.

Optional extras I added (all have safe defaults; `tower` need not pass them):

| setting | default | what |
|---|---|---|
| `base_height` | 1.0 mm | solid base; 0 = none (first layer is then brim + wall only) |
| `margin` | 2.0 mm | distance kept from the bed limits |
| `retract` / `retract_speed` | 0.5 mm / 30 mm/s | used only for the few long hops in the base and before the end lines; 0 = none |
| `z_max` | none | when given, the 2 mm lift after the last lap is skipped if it would pass it, and a tower taller than the travel is refused |
| `accel` / `corner_speed` | none / 5 | only for the time estimate (see below) |

An unknown setting name is refused by name (catches typing mistakes). A
setting given as `None` takes its default. Supplied lines are split at every
kind of line end; a line with a control character (NUL, escape, ...) or one
that looks like the file's own `; MOTIONCAL band N` mark is refused.

Limits checked: nozzle 0.2-1.2, filament 1.0-3.5, layer height 0.08 mm to
0.8 x nozzle, line width 0.9-1.75 x nozzle, speeds, brim 0-20, flow 0.5-1.5,
fan 0-1, reference band at least 1 mm taller than the base and leaving at
least 6 mm per band.

`summary` keys: `size`, `scale`, `layers`, `band_z` (reference band first),
`filament_mm`, `time_s`, `min_xy`, `max_xy` (printed plastic including the
brim and half a line width), `ticks` (per tick: `band`, `letter` of the face
it is on, `model_xy`, `xy` on the bed, `z` range, `depth`, `width`),
`warnings` (plain sentences). Extras: `origin` (where the model's corner
lands on the bed), `base_layers`, `brim_lines`, `path_mm`, `line_width`,
`layer_height`, `bead_area_mm2`, `loops_left_out`, `time_counts_acceleration`,
`flow_mm3_s` (bead area x wall speed x flow), `end_lift` (mm the nozzle is
raised after the last lap).

What the body does around the lines it is given:

1. `; MotionCal shaper comparison tower`, then `start`;
2. `G21`, `G90`, `M83`, `G92 E0`;
3. `; MOTIONCAL band 0`, then `band_start[0]` (so the reference settings
   already apply to the brim and base);
4. the print. `after_first_layer` is written once, right before layer 2.
   `M106 S<n>` is written right before layer 3 when `fan` > 0.
   `; MOTIONCAL band N` + `band_start[N]` are written right before the first
   lap of band N, with the nozzle standing at the inside corner of the L;
5. a retraction, a 2 mm lift, `M107` (when `fan` > 0), then `end`.

After every block of supplied lines inside the body (`band_start[N]`,
`after_first_layer`) the file writes `G90` and `M83` again, and the next
move states its speed again, so a supplied line cannot leave another
positioning mode or feedrate behind for the rest of the print. Nothing is
added for an empty block. The start lines are followed by the body's own
`G21 G90 M83 G92 E0`.

The lift at the end is 2 mm, or as much as `z_max` leaves. With less than
0.5 mm (or none) the summary carries a warning that the end lines must move
the nozzle straight away from the print.

After the body the extruder is in relative mode (`M83`), positions are
absolute (`G90`), and the filament is pulled back by `retract` mm. The end
lines should allow for that.

For `[exclude_object]`: `tower` can put `EXCLUDE_OBJECT_DEFINE` and
`EXCLUDE_OBJECT_START` at the end of `start` (or in `band_start[0]`) and
`EXCLUDE_OBJECT_END` at the beginning of `end`; `min_xy` / `max_xy` give the
box. The generator itself writes no such commands.

## Decisions I made, with reasons

**What the slices contain.** Every one of the 300 layers is a single closed
outline; there are no separate holes. The triangle on each outer face is not
a hole: it is a pocket joined to the outside by a slit 0.15 mm wide. The
print line runs half a line width inside the model surface (as slicers do),
which makes the slit 0.6 mm wide for the line's middle, so the wall goes
into the pocket and out again. I kept that: it is what the model does in any
slicer. If a model ever had real holes or islands, only the largest outline
is used and `loops_left_out` counts the rest. Corners that stand out by less
than 0.03 mm are dropped before offsetting (one layer has a 0.028 mm bump
where the X strokes cross).

**Which face is which.** The leg along X has the Y letter on its back face,
the leg along Y has the X letter (ringing from the X axis shows on walls
that run along Y). `summary["ticks"]` names the letter of the face.

**Ticks.** A V-shaped groove cut into the back face, 1.5 mm deep (the same
depth as the model's letters) and 3 mm wide, 12 mm tall, centred in its band
(3 mm clear above and below in an 18 mm band). The two ends taper at 45
degrees, so no layer overhangs the one below by more than a layer height.
The first tick is 6 mm from the end of the leg, the next ones 4.5 mm apart.
On the real model the flat part of each back face is at least 34 mm long on
every layer, so three ticks (16.5 mm) are well clear of the letters. Tick
size and spacing do not shrink with the tower. If a face is too short for
them (not the case from 60 % up), spacing is reduced to 3.5 mm, and below
that the ticks are left off that face with a warning. A tick is a detour of
3 mm on a back face; the wall then passes two right-angle corners at the end
of the leg before it reaches a judged face.

**Start of each lap and band switches.** Each lap starts at the inside
corner of the L, at least 120 mm of wall away from either judged face. The
band lines are written there, so the short stop a shaper change causes lands
on a corner at the back.

**Base.** Klipper's guide suggests vase mode with a 1-2 mm base. I print
five level layers (1 mm): wall plus straight-line fill at 45 degrees,
alternating direction, with the brim around the first one. The first
climbing lap starts on top of the base with its flow growing from nothing to
full along the lap (cut into pieces of at most 5 mm so it grows smoothly).

**Brim.** Twelve lines 0.407 mm apart, laid outward from the first layer's
outline, outermost first. Brim inside the keyhole pockets is left out.

**Scaling.** scale = (bed - 2 x margin - 2 x brim) / 120, never above 1,
rounded down to 0.1 %. Refused below 60 %: at 60 % with 0.45 mm lines the two
walls of a leg touch at the model's narrowest place (1.5 mm of solid between
the notch and a letter stroke), and the straight run after the notch is
down to 20 mm. Smallest bed with the default brim: 86 mm.

**Lines too wide for the model (fixed after review).** The wall has to
follow the whole outline in one piece on every layer. When the line is
wider than the narrowest solid place (about 1.5 mm x scale), the wall's
middle line splits in two or loses a stretch; the first version then printed
only the larger piece and later layers would have gone over air. Now the
build stops with a TowerError that names the line width, nozzle and size,
says how wide a line this size takes (found by trying, in 0.05 mm steps),
and what bed a tower for this line would need, or that the line is too wide
even at full size. Example, 1.2 mm nozzle on a 120 mm bed: "... At this size
the line can be at most 1.30 mm wide. With this line the tower has to be
printed at 92 % or more, which takes a bed of at least 125 mm ...". Both
remedies were tried and build. A model with separate parts or holes is
refused too. When the walls only touch or overlap (line nearly as wide as
the narrow place) the print is made and the summary carries a warning.

**Flow hint.** `flow_mm3_s` is in the summary. Above 12 mm3/s a warning says
that many standard hotends melt less; 12 is a rule of thumb taken from the
review, not a measured limit, and it never refuses a print.

**Extrusion.** bead area = h (w - h) + pi (h/2)^2; E per mm of line = area x
flow / (pi d^2 / 4). For 0.45 x 0.2 and 1.75 mm filament: 0.08142 mm2 and
0.033849 mm of filament per mm. Lengths are measured between the rounded
coordinates actually written. Klipper's limit `max_extrude_cross_section`
defaults to 4 x nozzle^2 (0.64 mm2 for 0.4): the bead is 13 % of it, and the
widest line this generator allows stays under a third of it.

**Line placement.** The middle of the line is half a line width inside the
model surface, so the outside of the print is the model's size.

**Never outside the bed.** Every written X/Y is checked against the bed
limits minus the margin; a violation raises TowerError and nothing is
returned.

**Time estimate.** Without `accel` it is path length / speed (plus lifts and
retractions). With `accel` (and `corner_speed` = square_corner_velocity) each
move speeds up, cruises and slows down and corners are slowed, worked out
from the description in Klipper's documentation. Checked against Klipper's
own planner in batch mode (accel 5000, corner speed 8, full-size tower):
Klipper 2334 s for the body, estimate 2332 s; the plain estimate is 2089 s
(10 % low). I recommend `tower` passes `accel` and the printer's
`square_corner_velocity`. Lines handed in (heating, homing) are not counted.

## Edits to shared files

None. New files only: `motioncal/tower/__init__.py` (replaces the lead's
stub, same interface), `errors.py`, `stl.py`, `slicing.py`, `geom.py`,
`options.py`, `gcode.py`, `plan.py`; `tests/test_tower_gen.py`; this note.

## What I tested, and how

* `python3 -m pytest -q tests/test_tower_gen.py`: 76 passed (44 s), also
  with numpy warnings turned into errors. The same file under the reviewer's
  old environment (Python 3.8.20 + numpy 1.17.3,
  `/tmp/build0401/review_gen/venv38/bin/python -W error -m unittest tests.test_tower_gen`):
  76 tests OK, no warning. Covers
  the interface, every setting's check, exact slicing of a box, a plane
  through corner points, holes, an open mesh, all 300 layers of the real
  model closing, the offset (areas exact on squares and Ls, a neck that
  splits, a keyhole slit, kept distance), the extrusion formula, filament
  books (sum of E = filament - last retraction), E per written mm on every
  move, the flow ramp, one layer per lap, level base layers, speeds, bounds
  on six beds (120, 235, 350, origin-centred, uneven, offset), scaling and
  refusal, band lines once / in order / at the right height, band counts,
  `after_first_layer` and fan lines, base and brim switches, the time
  estimate, the Z lift, layer heights, ticks (count per band and face, none
  in the reference band or between tick ranges, only on the back faces near
  the leg ends, front faces identical with ticks on and off, size kept when
  scaled, left off with a warning when there is no room), wrong models
  refused, the model sitting anywhere, binary STL giving the same print as
  text STL (byte for byte on a test shape with round coordinates; for the
  real tower, whose binary copy holds single-precision numbers, the same
  filament to 0.01 mm and coordinates within 0.03 mm, as the reviewer
  measured), no Klipper or matplotlib loaded. Added after the review: the
  seven wide-line cases refused with a usable message and the stated
  remedies building, every lap of accepted prints being a whole lap (length
  and distance to the outline), speed and modes restated after supplied
  lines (read back the way a printer reads the file), the end lift for
  seven Z limits, non-regular and oversized files, upper-case STL text,
  huge numbers, `None` as default, control characters and band-mark
  look-alikes in supplied lines, the flow figure. Tests needing the real model skip with a reason when it
  is not found (`MOTIONCAL_RINGING_TOWER` can point to it).
* Offset checked on every layer at three sizes and eight distances (7,200
  runs, no failure) and against an independent grid count of the area
  (within 1 %).
* Pictures, looked at: `/tmp/build0401/towergen/t300_overview.png` (whole
  path from back and front), `t300_layers.png`, `t300_firstlayer.png`,
  `t300_ticks.png`, `t300_side.png`, and for the 120 mm bed
  `t120_firstlayer.png`, `t120_ticks.png`.
* Real Klipper code, batch mode, stock v0.14 tree and Kalico, 300 mm and
  120 mm beds, with heating, homing, a purge line, `SET_VELOCITY_LIMIT`,
  `SET_PRESSURE_ADVANCE` and four `SET_INPUT_SHAPER` band lines (incl.
  2hump_ei / 3hump_ei): all four runs exit 0, no "Move out of range", no
  "Move exceeds maximum extrusion", no extrude-only error, no unknown
  command; the log shows the four shaper changes in order. A deliberately
  bad file is reported by the same setup, so a clean run means something.
  Files and logs: `/tmp/build0401/towergen/batch/` (`gen.py 300 3`,
  `stock300.cfg`, `tower300.gcode`, `stock300.log`, ...). Command:
  `klippy/klippy.py batch/stock300.cfg -i batch/tower300.gcode -o /dev/null -d out/klipper.dict -l batch/stock300.log`.
* The reviewer's own scripts, rerun against the fixed code: `split.py`
  (0 layers with missing wall on every accepted build I tried, the bad cases
  now refused), `sweep.py 0.4 20` (42 builds from 60 % to 100 %, 0 flagged),
  `stalef.py` (all print moves at F6000 after `G1 F1200` in a band block),
  `devzero.py` (TowerError), `fuzz.py` (414 option sets: 327 TowerError,
  87 builds, 0 other exceptions).
* Speed, measured by the reviewer's `perf.py` on this machine (Xeon 2.3 GHz,
  one core, best of 3) after the fixes: default full-size tower 1.14 s on
  Python 3.13 / numpy 2.5 and 1.68 s on Python 3.8 / numpy 1.17 (the reviewer
  measured 1.30 and 1.73 s before); 0.12 mm layers 1.7 s; 0.08 mm layers
  3.0 s; peak memory 45-63 MB. Not timed on a Raspberry Pi. By the
  reviewer's estimate of 5-10 times slower, a Pi 4 needs roughly 7-19 s for
  the default tower and well over 20 s for 0.08 mm layers, so the 10 s
  target is not certain. The call blocks for its whole run; the caller must
  keep it off any event loop.
* One full `python3 -m pytest -q tests` run: my file passes. One failure
  outside my area at that moment: `tests/test_webapi.py::test_endpoints_registered`
  (another helper adding endpoints).

## Review fixes (independent review, docs/notes-0.40.1/review-gen.md)

1. Wide lines: refused instead of printed in part (see above).
2. Feedrate and `G90` / `M83` restated after supplied lines.
3. End lift: as far as `z_max` allows, with a warning under 0.5 mm.
4. numpy warnings under 1.17: the cause was dividing by zero for parallel
   segments and level edges before masking the result; those divisions now
   use a harmless 1 where the result is not used. No warning filter.
5. Model path: must be a regular file; at most 64 MB is ever read.
6. Huge integers and beds beyond 10,000 mm: TowerError.
7. Supplied lines: all line ends split, control characters and band-mark
   look-alikes refused.
8. Smaller: upper-case STL keywords accepted; `None` = default for numeric
   settings; messages keep their capital letters ("The highest Z position");
   Z written with four decimals everywhere; flow figure and hint.
   Left as it is: travels in the base cross the outline at print height
   without a Z hop (as slicers without Z hop do).

## What I could not test

* A real print. Whether the ticks print as cleanly as they look, whether a
  0.15 mm slit with two lines 0.6 mm apart fuses the way it does from a
  slicer, bed adhesion of brim + base, and the look of the flow ramp on the
  first climbing lap are all untested.
* Timing on a Raspberry Pi.
* Python 3.7 and numpy 1.16 themselves (run on 3.13 / numpy 2.5 and on
  3.8.20 / numpy 1.17.3).
* Nozzles other than 0.4 mm beyond geometry and the Klipper limit check.
* Delta or round beds: the generator takes a rectangle. `tower` should hand
  in the square that fits inside a round bed.

## For the lead / `tower` to decide

1. Pass `accel` and `corner_speed` for a time estimate that matches Klipper.
2. Whether to tell the owner the corrected time and filament (35-39 min, 6.2 m at
   full size).
3. `fan` defaults to 1.0 when not given; `tower` should always pass the
   material's value.
4. The generator refuses any model that is not 120 x 120 x 60 mm and
   L-shaped with flat back faces. If the setup dialog lets the user point to
   a file, a wrong file gives "This file is not the standard ringing tower
   from Klipper's documentation ...: <why>".
