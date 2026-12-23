# Independent review: motioncal/tower (print generator), 0.40.1

Reviewer's scripts and outputs are in `/tmp/build0401/review_gen/` (nothing under
`/home/claude/motionlab` was changed). All numbers below come from my own G-code
interpreter (`interp.py`), my own audit (`audit.py`) and my own STL slicer
(`myslice.py`, `geomcheck.py`), not from the author's tests.

Short verdict: for 0.4 and 0.6 mm nozzles at their default line widths, on every
bed from 86 mm up, I found no defect that would crash a nozzle or ruin the print.
There is one real print-ruining defect, but it needs a wide line on a small bed
(finding 1). The rest are hardening items.

## Findings, most serious first

### 1. BLOCKER (only for wide lines on small beds): the spiral silently drops part of the tower

When the line is wider than the model's narrowest solid (1.5 mm x scale: between
the notch/pocket and a letter stroke), the wall's centreline splits into two
closed loops. The base layers print all loops (`plan.py:336`), but the spiral
takes only the largest one (`plan.py:366`, `lp = _start_at(inner[0], corner)`).
Whole stretches of a leg are then missing on some layers, and later layers print
over the gap in mid-air. The only message is the "rough spot ... the rest of the
face is not affected" warning (`plan.py:267-275`), which is wrong here.

Evidence (`python3 split.py BED OPTS`; "missing" = share of my STL outline with
no wall within line width + 1 mm):

| settings (all accepted by `build`) | scale | spiral layers affected | worst layer |
|---|---|---|---|
| 1.2 nozzle, default width 1.35, 120 mm bed | 0.880 | 52 of 197 | lap 221 mm instead of 380 mm, 51 % of outline missing, gap up to 67 mm |
| 1.2 nozzle, default width, 122 mm bed | 0.897 | 51 of 197 | 51 % missing |
| 1.0 nozzle, default width 1.125, 100 / 104 mm bed | 0.711 / 0.744 | 54 / 51 of 197 | 50 % missing |
| 0.8 nozzle, default width 0.9, 86.3 mm bed | 0.600 | 76 of 295 | 50 % missing |
| 0.8 nozzle, width 1.4, 120 mm bed | 0.876 | 83 of 295 | 51 % missing |
| 0.6 nozzle, width 1.05, 87 mm bed | 0.607 | 89 of 295 | 50 % missing |
| 1.2 nozzle, width 2.1, 350 mm bed (full size) | 1.000 | 31 of 98 | 51 % missing |

Not affected at the points I ran (0 layers): 0.4 nozzle, default width, every
0.5 % from 60 % to 100 %, and width 0.7 at 60.4 % and 87.9 %; 0.6 nozzle default
width at 60.7 % and every 1 % above; 0.8 default at 61.4 % and 100 %; 1.0 default
at 79.4 %; 1.2 default at 96.4 % and 100 %. Rule of thumb from these runs: it
breaks when line width > about 1.5 mm x scale. The setup dialog
(`tower_print.py:659-673`) allows 0.2-1.2 mm nozzles, so this is reachable.

Fix: in the climbing loop, if `geom.offset(loop, -half)` returns more than one
loop of real area, raise `TowerError` ("at this size the line can be at most
X mm wide; use a narrower line or a larger bed") instead of printing `inner[0]`.
Cheaper still: refuse in `layout()`/`build_print()` when the existing neck test,
run with `-half` instead of `-(w - 0.05)`, gives more than one part. Treat
`loops_left_out > 0` the same way (the real tower never has any).

### 2. SHOULD-FIX: feedrate and modes are never restated after inserted lines

`Writer.raw()` (`gcode.py:54-57`) inserts the caller's lines but keeps the cached
feedrate (`gcode.py:62-67`), and `G90`/`M83` are written once only
(`plan.py:306`). In the spiral no move carries an F word, so whatever feedrate
or mode a `band_start` / `after_first_layer` line leaves behind stays for the
rest of the print.

Evidence (`python3 stalef.py`): with `band_start[1] = ["G1 F1200"]` my
interpreter sees every print move of bands 1 and 2 (12,802 moves) at F1200
instead of F6000; with `["M82", "G91"]` in a band block the following moves are
read as relative (final position X830777 Y936814). Today's caller only inserts
`SET_INPUT_SHAPER`, `M117` and comments (`tower_print.py:793-801`), so nothing
triggers it now; one macro call added later would.

Fix: in `raw()`, when lines are not empty, set `self.f = None` so the next move
restates F; after every inserted block inside the body re-emit `G90` and `M83`
(two short lines per band).

### 3. SHOULD-FIX: no lift at all at the end when Z travel is short

`plan.py:397-399` skips the whole 2 mm lift when `top + 2 > z_max`.
Evidence (`python3 edge.py`, `z_max=60`): the file ends `G1 E-0.50000 F1800`,
`M107`, end lines, with the nozzle still at Z60.000 on the wall's inside
corner. By the same line, any `z_max` below 62 gets no lift (61 builds without
complaint in `fuzz.py`). A PRINT_END that parks in XY first drags the hot nozzle
along the top rim. Fix: `wr.lift(min(top + 2, z_max))`, and add a summary
warning when less than about 0.5 mm of lift is left.

### 4. NOTE: speed is borderline for the 10 s target on a Raspberry Pi 4

`python3 perf.py` (Xeon 2.3 GHz, one core, best of 3): default full-size tower
1.30 s (Python 3.13, numpy 2.5) and 1.73 s (Python 3.8, numpy 1.17); 0.12 mm
layers 2.1-3.0 s; 0.08 mm layers 4.1-5.6 s; 3 mm base 2.3-2.6 s. Peak memory
44-64 MB including numpy. At 5-10x slower that is roughly 7-19 s on a Pi 4 for
the default and 20-56 s for 0.08 mm layers. Time grows in step with the number
of layers; nothing grows faster than that. 54 % of the time is `geom.offset`
(393 calls: 300 walls, 76 neck checks at `plan.py:267`, brim and fill). Easy
saving: skip the 76 neck checks when `1.5 * scale - w` is clearly positive. The
call blocks for its whole run, so the caller must keep it off any event loop.

### 5. NOTE: warnings under old numpy

Under numpy 1.17.3 every build prints `RuntimeWarning: invalid value encountered
in greater/less` from `geom.py:146` (5,190 times per comparison in six builds)
and `geom.py:88`: the divisions are inside `np.errstate`, the comparisons with
the resulting NaN are outside it (`geom.py:142-146`, `geom.py:86-88`). Results
are right; it is log noise. Fix: move the comparison lines inside the `with`
blocks. numpy 2.x is silent.

### 6. NOTE: unbounded read of a non-regular file

`stl.py:54-62` trusts `os.path.getsize`, then reads everything.
`build("/dev/zero", o)` (getsize = 0) ends in `MemoryError` at `stl.py:62`, not
`TowerError` (`python3 devzero.py`; without a memory limit the process was
killed). The dialog's own check (`tower_print.py:1068-1078`) wants a regular
`.stl` file, so users cannot reach this. Fix: refuse when not
`os.path.isfile(path)` and read with `f.read(MAX_BYTES + 1)`.

### 7. NOTE: options that do not end in a clean TowerError or sensible result

`python3 fuzz.py`: 414 option sets; 311 clean `TowerError`, 84 valid builds,
19 other exceptions, all of one kind: an integer too big for a float
(`10**400`) gives `OverflowError` at `options.py:47` (any numeric setting) and
`options.py:82` (bed). Also: a bed of `[0, 1e308]` "succeeds" with 0 mm of
filament and `inf` in the summary; `[0, 1e15]` builds with coordinates that have
lost their decimals. Fix: catch `OverflowError`, and refuse bed coordinates
beyond, say, 10,000 mm.

### 8. NOTE: supplied lines are passed through with odd characters

`options.py:57-72` splits on `\n` and strips a trailing `\r`. A lone `\r` inside
a line, a NUL byte, and a line that looks like `; MOTIONCAL band 2` all reach
the file unchanged (`python3 nl.py`, `fuzz.py`). Fix: split with
`str.splitlines()` and refuse or strip control characters.

### 9. NOTE: smaller things

* `stl.py:20`: the `vertex` pattern is case-sensitive; an STL with upper-case
  keywords is refused as "not an STL model". Klipper's file is lower-case.
* The notes say "binary STL = text STL". Output is not byte-identical: 472 of
  26,289 lines differ and spiral coordinates differ by up to 0.032 mm, because
  `simplify(tol=0.03)` (`geom.py:32-49`) keeps or drops near-threshold corners
  depending on float32 rounding. Filament is the same (6211.011 vs 6211.015 mm).
  Harmless.
* No volumetric-flow figure or warning: 0.6 nozzle, 0.3 mm layers, default
  width at 100 mm/s is 18 mm3/s, more than a standard hotend melts. A summary
  value and a warning above about 12 mm3/s would help.
* Base layers: 3-5 travels per layer (90-167 mm in total) cross the outline at
  print height, retracted, at travel speed, including over the fresh first
  layer (`python3 basecheck.py`). Slicers without z-hop do the same.
* `options.py:45-52`: `what.capitalize()` lower-cases the rest of the text
  ("The highest z position"). An explicit `None` for a numeric setting is
  refused, while `None` means "default" for line lists, `z_max` and `accel`.
* Layer heights with more than 3 decimals (0.1125): base Z is written to 3
  decimals (0.113), 0.5 micron off; summary `size` z says 59.962 for 59.9625.

## Checked and found correct

Interpreter audit, 120 builds (`python3 matrix.py`: beds 120, 180, 235, 350 and
x/y -150..150; bands 1, 2, 3; nozzle 0.4 and 0.6; ticks on/off; brim 0 and 5),
plus 32 edge option sets (`edge.py`) and 162 builds sweeping the scale from
60 % to 100 % in 0.5 % steps (`sweep.py`):

* Bounds: every X/Y inside the bed; smallest distance from bead edge to bed
  limit 2.015 mm (margin 2). Tower centred on every bed.
* Z: never decreases while printing. The only descents are the five hop
  landings (one per base layer, hop 0.6 mm above the new layer). Largest Z step
  in a spiral move 0.0198 mm. Final lift 2 mm.
* First layer: Z 0.200, all print moves F1800 (30 mm/s). First moves of the
  body: retract 0.5, `G1 Z0.800 F600`, travel at Z0.8 to the brim start, down
  to 0.2, unretract, outermost brim line first. No travel at first-layer height
  before the brim has primed the nozzle.
* No extrusion on any travel; no travel inside the spiral (0 in every build);
  no print move while retracted; no travel over 2 mm unretracted.
* Extrusion: my formula (rectangle (w - h) x h plus two half circles, over
  pi d^2 / 4) gives 0.081416 mm2 and 0.0338488 mm per mm for 0.45 x 0.2 on
  1.75 mm. Every move matches within E rounding; overall ratio 0.999997 to
  1.000006. This is the bead model of the Slic3r family (PrusaSlicer,
  SuperSlicer, OrcaSlicer); Cura's plain w x h would be 10.5 % more. Sensible,
  not an error. Base layers hold 100.9 % (0.4 nozzle) to 102.3 % (0.6) of the
  model volume: no over-filling.
* Filament: 6211.0 mm full size, 5427.2 mm on a 120 mm bed; summary agrees
  with my sum to 0.05 mm. Net E = filament minus the last 0.5 mm retraction.
  Retractions and unretractions pair up exactly.
* Feedrates: print F = speed x 60, layer 1 F = first_speed x 60, travel, retract
  and lift (F600) all as requested; `time_s` 2089 vs my arithmetic 2088.9.
* Spiral: each lap rises exactly one layer, Z linear along the lap within
  0.00005 mm, laps close with 0 gap, the next lap starts where the last ended
  (0 jump), no seam move. The first lap starts on the base top with flow
  growing linearly from 0 to 100 % (total exactly half a lap's filament, pieces
  under 5 mm). That is what PrusaSlicer's spiral vase does. Sound.
* Bands: each `; MOTIONCAL band N` once, in order, block lines right after it,
  nozzle at the inside corner at exactly `band_z[N][0]`.
* Summary: size, scale, layers, band_z, min_xy/max_xy, filament_mm, path_mm
  agree with what the interpreter measures.
* End state: G90, M83, retracted 0.5 mm, nozzle 2 mm above the inside corner,
  fan off, heaters untouched. The body sets G21, G90, M83, G92 E0 itself after
  the start lines, so a PRINT_START that leaves M82 or G91 does no harm.

Geometry against my own slice (`geomcheck.py`, `front.py`, `ticks.py`,
`tickclear.py`; full size all 295 spiral laps, 88.5 % and 60.1 % every second lap):

* No wall point outside the model; wall centreline 0.2245-0.225 mm inside the
  surface (w/2 = 0.225). With ticks off every outline point has wall within
  w/2 + 0.094 mm; the 0.094 is corner rounding.
* Front faces: 98.5 % of samples exactly w/2 from the wall; the rest are within
  about 1 mm of corners and the pocket slit, at most 0.0935 mm off. Identical
  with ticks on and off (0 differing samples at all three scales).
* Letters: Y on the back of the leg along X, X on the back of the leg along Y
  (my depth map, `backfaces.png`). Summary letters are right.
* Ticks: only on the two back faces, 6.0 / 10.5 / 15.0 mm from the leg ends;
  1, 2, 3 per face in bands 1, 2, 3; none in the reference band; 12 mm tall
  centred in the band, 1.5 mm deep, 3 mm wide, 45 degree taper (0.2 mm shift
  per layer). Same at 100 %, 88.5 % and 60.1 %.
* Clearance: a tick never comes closer to another part of the wall than
  1.35 mm (3 line widths) at 60 % with 0.45 lines, 1.14 mm (1.6 widths) at 61 %
  with 0.7 lines. Smallest wall-to-wall distance anywhere: 0.60 mm at full size
  (the model's own slit), 0.451 mm at 60 % (walls just touching at the neck).

Robustness: binary STL, CRLF, CR-only, BOM accepted; truncated text or binary,
random bytes, NaN, bad numbers, 1 % of triangles missing, box, thick L,
mirrored / rotated / on-its-side tower, inches, another Klipper model: all clean
`TowerError` (`stlvar.py`). Moved and inside-out towers accepted and correct.

Compatibility: `vermin` reports minimum Python 3.5 (`math.inf` at `gcode.py:52`
is the newest thing used); pyflakes clean; no numpy call newer than 1.10. Run
for real under Python 3.8.20 + numpy 1.17.3: identical G-code in 5 of 6 builds,
the sixth differs in 36 lines by 0.001 mm (rounding ties). Only the warnings
of finding 5.

Licence: no STL data, coordinate tables or model-derived numbers in the package
or its tests (tests build their own shapes); no third-party geometry library or
slicer identifiers; no copy of the STL or generated tower file in the repo.

## Not checked

* A real print, and real firmware behaviour at the band switch (short stop at
  the inside corner). I did not repeat the author's Klipper batch runs.
* Python 3.7 and numpy 1.16 themselves: the oldest pair I could run was
  Python 3.8.20 + numpy 1.17.3. Neither was on the machine; I installed both
  with `uv` into `/tmp/build0401/review_gen/` (downloads from the usual package
  sources). The local 3.11 and 3.12 have no numpy.
* Timing on ARM; the Pi figures are the 5-10x rule applied to this machine.
* Round or delta beds, and the caller (`tower_print.py`) beyond reading what it
  passes to `build`.
