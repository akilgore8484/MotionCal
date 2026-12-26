# MotionCal release notes

Every version's changes, newest first, followed by the description that was
MotionCal's README up to 0.40.2. For what MotionCal is and how to install it
see [README.md](../README.md), [install.md](install.md) and
[commands.md](commands.md).

# MotionCal 0.45.1

* **Rail drag map on printers whose load reading is low at slow speed**
  (seen on a Voron 2.4 with TMC5160 drivers and sensorless-homing SGT
  values): the test stopped on its first slow warm-up stroke every time. It
  now raises SGT on the slow strokes until the reading is clear of zero,
  homes X and Y again with the printer's own settings when a slow stroke
  could not be fully checked, and then measures. The printer's SGT in
  printer.cfg is never changed. If that homing fails, Klipper itself switches
  the motors off, as after any failed G28; MotionCal moves nothing more.

# MotionCal 0.45.0

0.45.0 makes the rail drag map see much smaller changes, adds a check for
uneven load between the two motors, and closes the last paths where
MotionCal could move after a fault. Belt ratings do not change. Update from
the update manager in Mainsail or Fluidd, then reload the dashboard page.

## Rail drag map

* **The limit follows the run's own noise** (4 times the scatter between
  passes, at least 3 %) instead of a fixed 8 %. A run whose passes agree
  closely now shows tight spots of a few percent. Each finding is called
  small (under 8 %) or clear, and says in how many strokes it was seen; a
  small one must show in the strokes themselves, not only in their average.
* **A tight spot on one motor** gets that motor's own size and limit, and is
  named with that motor.
* **The two motors compared:** where the two motors of an axis share the load
  unevenly, and the other way round when travelling back, the report says
  where and by how much, in one or two sentences.
* A pattern that repeats every pulley turn (40 mm on a 20-tooth pulley) is
  reported once as such, not as a row of tight spots.
* More passes never make the test less sensitive.
* **Faster test speeds work on StallGuard2 drivers** (TMC5160, TMC2130,
  TMC2240 in SpreadCycle): the test starts on slow strokes and raises the
  sensitivity on the way up to the test speed, so a run at 200 mm/s gives a
  readable signal instead of stopping. Every stroke is still checked. This
  adds about 20 s per axis.
* Passes are counted as complete there-and-back pairs; a place is confirmed
  only where 3 passes read both directions there.
* A tight spot on one motor next to another finding is no longer hidden.
* A stopped run keeps its warm-up readings, and the report says what was
  read. It no longer suggests changing driver_SGT in printer.cfg.

## Safety

* **Position may be lost:** after a test that may have lost the position,
  every MotionCal command that moves refuses until the axis is homed again,
  also on Klipper versions that cannot clear the homed state. Homing an axis
  clears it for that axis.
* Rail drag map: each stroke is checked when it ends; a suspected stall
  prevents the next stroke and any return travel (the stroke already under
  way finishes). A failed wait, return move or tuning move now also ends the
  run with nothing more moved, and after a Klipper shutdown nothing more is
  written or moved.
* Ringing and vibration tests: no return travel after an error; every
  setting is put back on its own, so one that fails cannot skip the others
  (until now a failed put-back in the limits test could leave input shaping
  off).

## Belts

No rating changes. Inside "How this rating is worked out":

* What the curve alignment rests on (how far, from how many peak pairs),
  marked less sure when it rests on one pair or on pairs that disagree.
* With repeat runs, the largest change at one peak names the runs and the
  band, and says when it makes the level there less sure.
* The diagonal belt comparison uses the same runs as the rating, on one
  shared frequency grid.

# MotionCal 0.44.1

0.44.1 is a safety release. It closes every path found where MotionCal could
keep moving after a fault or move where it should not, from an outside
engineering review and from our own review of every part of MotionCal that
moves the printer. Update from the update manager in Mainsail or Fluidd, then
reload the dashboard page.

## Safety

* **Rail drag map stops at once on a possible stall.** Every stroke, the
  warm-up stroke too, is checked before the next one is sent. A reading that
  falls to zero, or suddenly to a small part of its level, stops the test:
  no return to the middle, no next axis, every driver setting put back, X and
  Y marked as not homed. The same when a driver setting cannot be put back or
  Klipper shuts down. Until now a stall still led to a return move at travel
  speed, and a stall in the warm-up stroke went unnoticed. A stroke counts
  as checked only when every motor shows a usable level and its readings
  cover the stroke; otherwise the test stops the same way (a dead reading
  and a stall cannot be told apart).
* **Rail drag map needs every motor of the axis read.** On CoreXY with one
  driver that gives no load reading, the axis is refused before anything
  moves. A StallGuard2 driver that reads zero is refused with "set
  driver_SGT higher in printer.cfg" instead of being searched.
* **Rail drag map strokes stay clear of the other axis.** On CoreXY (and
  other printers where two motors share a move) a stroke is shortened where
  needed so that, if one motor stood still for a whole stroke, the toolhead
  would stay at least 10 mm inside the other axis. On CoreXZ the nozzle stays
  at least 10 mm above Z 0, and the X test is refused when Z is too low.
* **Lost-steps check in the end G-code** (`IN_PRINT=1`) runs only when Z is
  homed, the top of Z is known and the nozzle can be lifted at least 1 mm.
  Otherwise it says why, moves nothing and the print goes on. Near the top of
  Z it used to home X and Y and travel back at print height across the print.
  A homing macro that may move Z, or that calls a command MotionCal cannot
  read into, also stops it. A bad number in its options gets a message too;
  it never ends the print. Not for prints made one object after the other.
* **Travel to a test point raises Z first** and lowers it only after the
  move, so the nozzle never crosses the bed low on a printer that homes Z at
  a corner without a Z hop.
* **Z backlash checks where the probe lands.** A place where the probe (not
  only the nozzle) would stand outside the bed mesh area is refused; the
  default place puts the probe over the middle of the mesh. Unreadable probe
  offsets are refused instead of taken as zero.
* **Sensorless homing tune:** when no trial stopped at the end on the stall
  signal (dead or stuck signal), there is no closing home any more: the axes
  are marked as not homed and the message says what to check. Stop on a
  Cartesian printer also marks the axis as not homed. MotionCal never
  switches the motors off to clear the homed state (a gantry could sink).
* **Limits test** homes again often enough that, even if every stroke one
  way lost all its steps, the carriage stays at least 5 mm inside the travel
  on every axis, including the sideways drift on CoreXY when one motor loses
  steps, and never below Z 0. If a stroke cannot be shown to fit, the test is
  refused before moving. On a 300 mm axis it homes about every 3 strokes, so
  the test takes longer.
* **StealthChop test** makes no move after a fault (a setting not put back,
  an error, a shutdown); it says where the toolhead was left.
* **Driver values Klipper would refuse are never applied or saved:** the
  TMC2660 limit on HSTRT plus HEND, and TOFF 1 with a too short blank time.
  Chopper fields are written in an order that never breaks the chip's limit
  in between.
* **A test command typed while another test runs is refused**, also when
  Klipper held it back until that test (or a long command such as an
  analysis) ended; it used to start minutes later. Dashboard buttons are not
  affected.
  `MOTIONCAL_COLLECT` and the dashboard run several measurements in one go; a macro of your own that runs several MotionCal tests one after the other needs `G4 P2500` and `M400` between them.
* **Shaper tower and square print:** a nozzle or bed temperature within 5 °C
  of max_temp is refused (Klipper shuts down when the reading passes it); a
  nozzle or filament diameter that differs from printer.cfg is refused; the
  final lift comes after the object ends, so excluding the object keeps it.
* After a test that ends in a sweep, Klipper's G-code position is brought up
  to date, so the next relative jog lands where it should.

## Waiting list

* A value Discard cannot put back stays listed as still in use, and Save is
  refused until it is back (press Discard again, or restart Klipper). The
  same for a driver tune or an apply that could not put a setting back: the
  test stops and the setting is listed.
* Save compares every waiting value with what the printer runs now. When
  they differ (a value tried after it was queued), both are shown and Save
  waits for your choice.
* With TMC autotune switched off, a value that was only tried is never
  saved as part of the driver settings.
* A refused StealthChop, homing or extruder apply puts back what it had
  already written.
* StealthChop values are refused while PWM autoscale is off (pwm_ofs would
  then set the standstill current directly).

## Rail drag map results

* A tight spot on one motor alone is found and named with that motor; both
  motor lines are drawn on the chart.
* Narrow tight spots (a few mm wide) that the 10 mm steps used to average
  away are found when they repeat.
* High one way and smaller but clear the other way now reads as both ways
  with the weaker side named; it used to read "even".
* When the run could only see large changes, the result says "nothing found
  above N %" and that smaller changes cannot be seen, never "even, nothing to
  do". A slow drift between passes no longer raises that limit.
* The result says how finely the travel was read.
* With 1 or 2 passes nothing is confirmed: what is seen is reported as "not
  confirmed, run 3 or more passes". Checks per motor and for narrow spots
  need 3 passes.
* The help gives the real default current cut (0 % on TMC2209/2226 and
  TMC2240 in StealthChop, 25 % on the others).

## Belts

No rating changes.

* At rating 100 the sentence says the belts match; a cause is named only
  when it costs at least half a point. The breakdown adds up to the number.
* A gap that cost little says why (small peaks, the end of the sweep,
  reading uncertainty) instead of calling it small.
* Tips and hints no longer give tension advice that contradicts the rating.
* Repeat runs are paired by their own numbers; a missing partner is named,
  and with no complete pair there is no rating.
* The largest change of a single peak between runs is shown.
* Trends follow the same main peak as the rating and start a new line when
  the main resonance changes (not when a retension moves every peak
  together).
* A rating worked out from stored curves says so in the report and console,
  with the version that worked it out.

## Smaller fixes

* The ⓘ on the Overview's Phase correction card sits in its heading again.
* Sensor connections are always closed when a later sensor fails to start.
* A temperature above max_temp is called "above", not "too close to".

# MotionCal 0.44.0

0.44.0 fixes everything a full code review of 0.43.1 found, and changes the
belt rating. Update MotionCal from the update manager in Mainsail or Fluidd,
then reload the dashboard page.

## Fixed: things that changed the printer or stopped Klipper

* **The Ringing check on the Experimental tab puts the input shaper back.**
  Until now it left the shaper switched off until Klipper restarted. It now
  puts back exactly what was set, reads it back and warns if it differs. A
  custom shaper on Kalico bleeding edge (no single frequency) is refused
  before anything changes.
* **No more Klipper shutdowns from MotionCal errors.** An unexpected error in
  a MotionCal command or a dashboard request (a typing slip in a list, a full
  SD card, a damaged file, phase calibration on a CoreXZ printer) is now a
  one-line error in the console. Klipper stays ready. Typing slips in
  `SPEEDS=`, `HARMONICS=`, `CANDIDATES=` or `SHAPERS=` are refused with the
  option named.
* **Klipper starts after a save that switches TMC autotune off.** Every copy
  of the autotune section is switched off, also one an earlier homing save left
  in the SAVE_CONFIG block. When nothing else is left for Klipper to save,
  MotionCal takes that leftover out of the block itself (with a dated backup,
  checked with Klipper's own reader, put back if anything fails) and restarts.
  A refused save with autotune off for two motors now really puts printer.cfg
  back. `driver_toff = 0` is never saved.
* **Python 3.14 and newer:** every test ended in a Klipper shutdown at the
  analysing step. Fixed.
* **The vibrations test keeps all its speeds.** On printers with a top test
  speed above about 230 mm/s it silently dropped 20 to 90 mm/s. A speed that
  gets no steady stretch is now said in the console.
* **Phase correction Off and Clear last across a restart**, until you press On
  or calibrate again. Clear moves the stored table aside
  (`phase-<motor>.cleared.json`) instead of deleting it.
* **The emergency stop is always in view**: at the top on a wide screen,
  bottom right on a phone, and in every dialog. The belt report no longer
  opens over a test that is running.

## New

* **Belt rating.** The headline rating is now built from four things: how
  alike the two curves are, the frequency gap between matching peaks, a
  lasting level difference measured at each belt's own peaks (no fixed
  windows), and peaks that only one belt shows. It starts at 100 and loses
  points for each. 85 and up is Excellent, 70 Good, 55 Acceptable; below
  that "Check tension" or "Check the belts".
  * The gap is judged against the frequency it sits at, because tension
    goes with the square of the frequency: 3 Hz at 30 Hz counts more than
    3 Hz at 150 Hz. At a 60 Hz peak a gap up to 1 Hz costs nothing, 2 Hz
    about 5 points, 3 Hz 15, 4 Hz 30, 5 Hz 50. Half a hertz never counts.
  * The number of resonances is shown, not scored. Identical belts score
    100 whether they show one resonance or five (until now three cost a
    third of the score), and the rating no longer jumps when both peaks
    move together.
  * The rating reads its own peaks from the curves and counts each by how
    far it stands out. A peak that is close to a taller one, or much weaker
    than its partner, no longer drops out all at once, so a growing fault
    never reads better, and two peaks of nearly the same height no longer
    flip the rating.
  * A gap in a smaller peak, while the tallest peaks line up, counts for
    less and points to the belt paths, not to tension. A peak cut off by
    the end of the sweep is not scored.
  * A large level difference has no ceiling any more: from about 4x it
    reads "Check the belts" by itself. A tall peak that the other belt
    lacks costs as much as a pair moved fully apart.
  * With two runs per belt, the level must hold from run to run as well as
    the shape (within 1.5x). Otherwise there is no rating and the card says
    the runs disagree. A run without a partner is left out and named.
    Curves with no peak at all read "No usable signal".
  * The card shows the rating and one sentence; how it is worked out is
    behind "How this rating is worked out". The table, the chart's markers
    and the sentence name the same peaks. The old score is no longer shown.
  * Earlier runs show the new rating too, worked out from the curves stored
    with them. Runs made before 0.22.0 keep their stored score until analysed
    again: `MOTIONCAL_ANALYZE RUN=<id>`.
* **Delete runs.** The History tab has a Delete button per run (its folder,
  report and zip), and the console has `MOTIONCAL_DELETE_RUN RUN=<id>
  CONFIRM=1`. The Overview shows how much space MotionCal's data takes and
  how much is free. A test is refused when less than 300 MB are free.
* **Input shaper: "What SHAPER_CALIBRATE would pick".** A new row worked out
  exactly as Klipper's own command does from the same recording, so you can
  compare. The row once labelled "Klipper's choice" is named for what it is.
* **Two sensors on one axis:** a small peak that only one sensor shows is
  still left out of the combined figure, but it is now listed, and each
  sensor's own figure is shown beside the combined one.

## Changed

* **A shaper change is recommended only when it is worth it**: at least half
  a percentage point less ringing, or at least 10 % less smoothing with no
  more ringing. Otherwise the result says the setting in use is as good.
* **Two resonances on one axis:** the rules that adjust the recommended
  shaper may now only move it to a shaper that leaves no more ringing across
  all resonances. One exception stays, as since 0.42.0: a shaper with half
  the smoothing or less may be chosen when it leaves up to 5 points more.
* **A resonance above the top of the sweep** no longer gets a recommended
  shaper (it was offered at about half the real frequency with several times
  the smoothing needed). The result says to run the test with a higher top
  frequency. A recording with no usable signal gets no recommendation either.
* **Drag map current:** no reduction by default on a TMC2209/2226 and a
  TMC2240 in StealthChop, where Trinamic says the load reading gets steadier
  with more current; 25 % less on the other drivers. The dialog says which
  applies and why. A motor that stalls and stays stalled now stops the test.
* **Lists of driver settings use `/`**: `CANDIDATES=3:5:2/4:3:1` (driver
  tuning and extruder tuning). Klipper cuts a command at `;`, so lists with
  `;` never worked.
* **CoreXY motor names** are the same everywhere, with Voron's letters and the
  stepper: motor A (`stepper_y`), motor B (`stepper_x`).
* **Each printer keeps its data beside its own printer.cfg**, so two printers
  on one Pi no longer share a waiting list. A printer whose printer.cfg is not
  in `~/printer_data/config` and that already used
  `~/printer_data/config/MotionCal` keeps using that folder; MotionCal says
  once how to give it its own (`data_dir:` in `[motioncal]`).
* **The MotionCal service (port 7150)** needs the dashboard's key for anything
  that changes something, and only the dashboard's own page may read its
  answers. Failed live-view starts no longer leave connections to Klipper
  open; idle connections are dropped after 30 s; oversized or malformed
  requests are refused.
* **Limits test:** checks for lost steps at the far end of each direction, so
  a motor that falls short the same way out and back is caught. A speed that
  lost steps already at the lowest acceleration is named, and then no
  max_accel is offered. It takes about twice as long as before.
* **Phase verify** refuses, with the reason, when the table is held back (for
  example after a driver setting changed). It calls a harmonic "larger with the
  correction on" only when it is at least 10 % larger and above the noise.
* **Sensorless homing tune:** trial moves meet the end of travel at full
  homing speed (the margin is widened, or the test says which acceleration is
  needed); a recommended value that failed its own repeats is graded unsteady
  and not offered; if the original sensitivity cannot be put back, the closing
  home is skipped and the message says so.
* **Lost-steps check:** `MOTIONCAL_STEP_CHECK IN_PRINT=1` never stops the
  macro it stands in, also when no print is active, and works on Kalico
  bleeding edge.
* **Trends:** the belt series follows the main peak pair and keeps Pulse and
  Sweep apart; "moving" needs a real trend for the number of runs.
* `MOTIONCAL_COMPARE` and `MOTIONCAL_ANALYZE` are refused while a print runs.
* A second change queued for the same motor no longer drops the first.
* Applying or saving a shaper without a measured damping sets damping 0.1
  instead of keeping an older value.

## Smaller fixes

* Extruder tune: a failed write while putting the current back is repaired and
  reported; Use works where the extruder driver shares its enable pin; the
  worst speed is ranked by movement; `min_extrude_temp: 0` no longer blocks the
  tests (50 °C is then the cold limit).
* Bed map: Pulse mode travels between points at the printer's acceleration;
  the default sweep rate is the 2 Hz/s the dialog shows (a `hz_per_sec` in
  printer.cfg wins); shapers are scored as on the Input shaper tab.
* Ringing tower: `{purge_line}` is refused in the end lines; on Kalico
  per-axis acceleration limits are respected.
* Dashboard: the Mechanics buttons follow the printer's state; a results tab
  is no longer drawn twice; "Stop after this pass" no longer misses clicks;
  Cancel always closes a start dialog; the skew report no longer claims a
  profile that was put back; the belt dialog sends its sweep settings.
* The accelerometer check no longer suggests an axes_map from noise; clipping
  is detected on every sensor; accelerometer sections with capital letters
  and probe sections without an accelerometer no longer block tests; a
  damaged fingerprint.json no longer stops MotionCal.
* install.sh refuses to run as root (run it as the user Klipper runs as).
  Switching autotune off is refused, with the reason, when its section is in a
  linked file outside the config folder.
* Clearer messages throughout; values from run files are escaped in the page
  and in reports.

# MotionCal 0.43.1

## Changes in 0.43.1

* **The Mechanics tab is laid out like the Overview and the Experimental
  tab.** The Status card and the camera are at the top. Below them one card
  holds the buttons that start the four checks, and one card holds the
  reports: a tile per check with its latest result in a line. Click a tile to
  open that report.
  * What you need to read before a check starts is in its start dialog and
    behind its ⓘ: what it does, what to do first, and what it changes for its
    own run.
  * A check that cannot run on your printer keeps its button, greyed out, with
    the reason under its name.
  * The skew and size report holds the drawing of the test piece, the fields
    for your caliper numbers and the result. The lost-steps report holds the
    line for your end G-code and the last checks.
  * The lost-steps check, skew and size, and Z backlash measure and judge
    exactly as in 0.43.0.
* **Rail drag map: 100 mm/s by default.** It was 1.5 motor turns per second
  (60 mm/s on most printers). Still never above `max_velocity`; `SPEED=`
  and the Speed field in the start dialog are unchanged.
* **Rail drag map: a lower motor current for the measurement**, 25 % less by
  default. Choose it in the start dialog under **Motor current during the
  test**: no reduction, 10, 25, 40 or 50 % less (`CURRENT_CUT=` from the
  console; `CURRENT_CUT=0` leaves the current alone).
  * Why: rail friction is a fixed load, so with less current it is a larger
    share of what the motor can do. For drivers read in SpreadCycle (TMC5160,
    TMC2130, TMC2240 in SpreadCycle), Trinamic's application note AN-002 adds
    that the losses which disturb the reading rise with the square of the
    current. It is a rule of thumb: a run at two settings shows whether it
    helps on your printer.
  * On a TMC2209/2226, and a TMC2240 in StealthChop, the same note says the
    reading gets steadier with more current. There a run with **no
    reduction** is worth comparing and may be the better one; the dialog says
    so when it applies.
  * The current is put back when the test ends, fails or is stopped, together
    with everything else the test changes. Nothing below 45 % of the
    configured run current or below 0.25 A is set; such a reduction is refused
    before anything moves.
  * If the readings show a stall (three or more readings in a row at zero),
    the result says "possible stall", names the place, and asks you to home
    again and choose a smaller reduction.
  * The report and the list of earlier results show the speed and the current
    of each run. Compare only runs made at the same speed and current.

# MotionCal 0.43.0

## New in 0.43.0: the Mechanics tab

A new tab under Tools, with four checks of the printer's mechanics. Each card
has its own ⓘ with how it measures, how to read the result and what to do
next, and a check that cannot run on your printer says why.

* **Rail drag map.** Shows how hard the motors work along the travel of X and
  of Y, so a tight spot, a rail that binds toward one end, or something that
  pushes one way (a cable chain, a rubbing belt) shows as a rise in a chart.
  It reads each motor's load from its Trinamic driver (TMC2209/2226, TMC2130,
  TMC5160/2160, TMC2240) while the toolhead crosses the axis at one steady
  speed, there and back. No accelerometer needed. About a minute per axis.
  * For its own run the test can change these driver values, and it puts every
    one back when it ends, fails or is stopped: StealthChop or SpreadCycle
    (a TMC2209 reports load in StealthChop only, a TMC2130 or TMC5160 in
    SpreadCycle only), TPWMTHRS, CoolStep, and on TMC2130, TMC5160 and
    TMC2240 in SpreadCycle the StallGuard values SGT and TCOOLTHRS.
  * What it can show: the driver's load reading was made to detect a stall. A
    clearly tight spot shows; a slightly dry rail may not. The reading changes
    with speed, current and temperature, so compare runs made the same way.
    The limits in its verdict are rules of thumb.
  * `MOTIONCAL_TEST_DRAG AXIS=XY CONFIRM=1`
* **Lost-steps check.** Answers "did that layer shift come from lost steps?".
  MotionCal notes where the X and Y motors stand, homes X and Y, comes back
  and compares; then it homes once more to see how well homing itself repeats
  on your printer. A shift counts only when it is clearly larger than that.
  The size of a shift is read as a rule of thumb: whole belt teeth point at a
  belt that jumped on a pulley, a multiple of four full motor steps at lost
  steps.
  * From the card after a print, before anything homes the printer or
    switches the motors off. Or after every print: put
    `MOTIONCAL_STEP_CHECK IN_PRINT=1` into your end G-code, after the last
    retraction and before the park move and `M84`. Put `TURN_OFF_HEATERS`
    before it. The card has the line and what it does.
  * In a print the line never stops the print with an error. It does nothing,
    and says why in the console, in the middle of a print, while paused, and
    when homing X and Y on your printer also moves or homes Z.
* **Skew and size.** MotionCal writes a print file for a flat square frame
  (100 mm unless the bed is smaller). You print it, let it cool on the bed,
  measure two diagonals and one side with calipers and type them in. MotionCal
  says how far X and Y are out of square, and **Use this skew…** sets
  Klipper's own skew correction and puts it on the waiting list.
  * It needs a `[skew_correction]` section in `printer.cfg`; the card says
    what to add when it is missing. Klipper does not load a stored skew by
    itself: the start G-code has to run `SKEW_PROFILE LOAD=...`, and the card
    shows the exact line. With skew correction on, keep parts away from the
    edges of the bed (Klipper's own caveat).
  * Size is reported, never changed: the outer and inner width of the frame
    along X and Y give the error in percent. Equal on both axes usually means
    filament shrinkage, which belongs in the slicer. Klipper's documentation
    advises against trimming `rotation_distance` from a measured print.
  * A **check print** with the correction left on shows what is left.
* **Z backlash.** How much Z movement is lost when Z changes direction, in
  micrometres. It needs a probe that reads its distance to the bed while Z
  stands still: Beacon, Cartographer or another eddy current probe. A probe
  that only switches (microswitch, inductive, BLTouch, Klicky, Tap) cannot
  show it, because the play is taken up before the probe switches; on such a
  printer the card says so and offers no test. Nothing is changed or saved:
  Klipper has no setting for Z backlash. (Beacon's own console command
  `BEACON_ESTIMATE_BACKLASH` measures the same thing; the card shows every
  single reading, takes a steady drift out and keeps the results.)
  * `MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1`

## Changes in 0.43.0

* **The belt report opens by itself when a belt test is over**, in a box over
  the page, whatever tab is open. Close or Escape dismisses it. It opens once
  per run. After **Everything** it opens when the offer to save the input
  shaper has been closed.

# MotionCal 0.42.5

## Changes in 0.42.5

All three are in the **Trends over time** card (Experimental tab). Nothing
changes in a test or in its result, and saved runs need nothing done to them:
the card works its numbers out from them anew.

* **Corrected: "Main resonance" followed the lowest peak, not the strongest.**
  Where a small peak lay below the main one, the card showed the small one,
  for example 25.6 Hz in place of 44.7 Hz, and could call a trend moving that
  was not.
* **Sweep and pulse tests are followed separately.** The two modes give
  different numbers on the same printer, and in one line they looked like a
  change. Each chart's heading names its mode.
* **Corrected: a chart could cut off its highest or lowest point.** The scale
  now covers every point.

# MotionCal 0.42.4

## Changes in 0.42.4

* **A whole input shaper test takes about 100 MB**, with two sensors on
  Kalico; it was about 370 MB in 0.42.1 and 140 MB in 0.42.3. Measured for
  Klipper, the MotionCal service and the analysis together, with one recording
  of 131 seconds played through each version. The results are the same to the
  last digit.
* **The live drawing of a running test keeps no samples any more.** It held the
  whole recording a second time and went through all of it every 2 seconds.
  The curve is the same.
* **The free-memory check counts what Linux has set aside.** Memory that a
  program has given back can wait in a list per processor for a while. The
  system's own figure leaves it out, although it is free.

# MotionCal 0.42.3

**After updating:** reload the dashboard once with Ctrl+F5 (Cmd+Shift+R on a
Mac), in every browser you use it with. From this version on the page looks
after that by itself.

## Changes in 0.42.3

* **The dashboard notices when the browser shows an old page.** After an update
  a browser could go on showing the page it had kept, with the new version
  number at the top. The page now compares its own version with the printer's
  and loads the new one by itself. With something typed in it shows a notice
  with a button instead, so nothing is lost. The window behind the version
  number names both versions.
* **Corrected: recordings from a Beacon took as much memory as before 0.42.2.**
  A sweep from a real Beacon now holds 13 MB instead of 86. The samples are
  the same.

# MotionCal 0.42.2

**After updating:** set the shaper tower up once more before you print one. The
file an earlier version left on the printer is renamed at the first start, so
that it cannot be printed by mistake. Do not print copies of it that you saved
under another name.

## Changes in 0.42.2

* **Corrected: the shaper tower could send the nozzle into the front left
  corner at full speed.** The file named the place of the tower only after the
  start lines. An adaptive purge macro in PRINT_START (KAMP's LINE_PURGE, for
  example) then took X0 Y0 as its place and went there at the highest speed
  in the config. The place now stands before the start lines, as slicers write it, so
  the purge line lies next to the tower and an adaptive bed mesh covers just
  its area.
* **The start and end lines of the tower print are held to 200 mm/s and
  3000 mm/s²**, unless your macros set limits of their own. Your limits come
  back when the test begins and at the end of the file, and also when the
  print is cancelled or fails.
* **Tests use less than half the memory.** With two sensors, recording a sweep
  takes about 50 MB instead of 220, and working out an input shaper run about
  80 MB instead of 170 (100 instead of 130 with Kalico's smooth shapers).
  Memory that a test has used goes back to the system when it ends, and the
  MotionCal service needs 20 MB instead of 36 when idle. The results are the
  same to the last digit: 34 stored runs were worked out again with both
  versions, on stock Klipper and on Kalico.
* **Free memory is checked before a test starts.** With too little, the test is
  refused before anything moves, and the message says what helps.
* **Corrected: a vibrations test stopped halfway left the sensors recording**,
  for up to a quarter of an hour, which could fill the memory of a small
  computer.
* **The tower's setup button says why it is grey**: a box in the Tower column
  has to be ticked first. The column stays in view when the table is wider
  than the dialog.
* **An axis that barely moved in a Pulse test** is told apart more exactly
  above about 70 Hz. A strongly damped resonance up there could be taken for a
  stuck axis.
* The hardware that is needed is described more clearly in the README and the
  install guide.

# MotionCal 0.42.1

**After updating:** if you chose a shaper from a Pulse test, run the input
shaper test once with Sweep and compare. To have an old Pulse run checked by
the new rule, send `MOTIONCAL_ANALYZE RUN=<id>` in the console.

## Changes in 0.42.1

* **The input shaper test now uses Sweep by default**, even when
  `[resonance_tester]` has `sweeping_period: 0`. Pulse shakes the toolhead on
  the spot, and an axis with drag can barely move in it: on one printer the
  main resonance of an axis read 140 times as much in Sweep as in Pulse, where
  it was missing from the graph. Pulse stays available in the test's Mode
  field, with `MODE=PULSE`, or as `shaper_mode: pulse` in `[motioncal]`.
* **No recommendation from a Pulse test that barely moved an axis.** MotionCal
  shows the graph and the fits, says why it recommends none of them, and asks
  for a Sweep run. The save dialog leaves that axis unticked.
* **Pulse compared with Sweep.** When Sweep is much stronger than the last
  Pulse run (or the other way round), a tip points to drag in the rails,
  bearings or belt path. A difference between the two modes is no longer read
  as a belt that lost tension.
* **Corrected:** the tip for an axis that answers weakly said it had less
  ringing for a shaper to remove. It now says what a weak answer often means.
* **The help explains Sweep and Pulse**: Sweep for choosing a shaper and for
  regular calibration, Pulse for troubleshooting (loose parts, drag).
* **Room for Sweep.** Sweep travels about 20 mm each way. A default test point
  closer than that to the end of an axis is moved inward, and the console says
  so; a point you give yourself is never moved. The bed map keeps the same
  distance on small beds.
* **"Copy for AI" is gone.** The report of a run holds the same figures.
* Small: easier to read small text and EMERGENCY STOP button in the Bench
  instrument look, and two sentences in the console summary put right.

# MotionCal 0.42.0

**After updating:** results made by earlier versions keep showing as they
were. To see an old run worked out by the new rules, send
`MOTIONCAL_ANALYZE RUN=<id>` in the console. Saved shapers and phase tables
stay as they are until you change them.

## Changes in 0.42.0

**Input shaper**

* **The recommendation is no longer needlessly soft.** On an axis that hardly
  rings, the 5 % rule could pick a shaper that rounds corners two or three
  times as much for a few points less vibration. The pick is now checked once
  more. When another one has half the smoothing or less and leaves only
  about 5 points more (never above 15 %), that one is recommended, and the row says
  what it replaced and what the difference is.
* **Two sensors:** a small peak that only one of them sees no longer steers
  the answer for both. A line under the card names it.
* **Kalico bleeding edge:** a peak right at the 5 % mark could count for
  nothing in one test and in full in the next, and turn the recommendation
  over. Small peaks now count gradually, from 5 to 8 % of the main peak.
* **Rows that leave more than 10 % are marked "Not recommended"** in the full
  list and in the dialog.

**Tips and Copy for AI** (Input shaper and Belts tabs)

* **Tips from the tests together.** On a CoreXY printer the shaper and belt
  results are read side by side: a wide peak with belts that match points to
  the rail or the toolhead, the same peak with belts that are apart says to
  even the belts first.
* **Changes since the last test:** a main peak that has moved, or become much
  wider or narrower.
* **"Worth checking" knows three more patterns:** two similar peaks close
  together, a gap between peaks that drops to nothing, and a ragged curve.
* **Copy for AI** copies a run's figures as plain text with a question on top,
  to paste into an AI chat of your choice. MotionCal itself sends nothing and
  needs no account.
* **"Copy for printer.cfg" now works on a plain http page**, which is how most
  printers are opened.

**Sensorless homing tuning**

* **You choose where it is tuned.** "X position while Y is tuned" (and the
  reverse), or `PARK=` on the command. If your homing stops X near its end and
  then homes Y, tune Y with X there. Left empty it is the middle, as before.
* **The start no longer has a 10 mm minimum.** The least distance is worked
  out from your settings (about 3 mm on a typical printer) and the form names
  it. The start can also be given as a position (`START=`).
* The result says where the value was found, and warns that a short start only
  shows false triggers on that short way.

**Phase correction**

* When a refinement step comes out larger than MotionCal allows, the value is
  worked out again from all passes of that point. If it is still too large,
  the neighbouring speeds' value is measured and the better one kept.

**Vibrations and sensors**

* **The printer no longer pauses after each direction.** Reading a long
  recording held up Klipper for up to two seconds. It is now read a piece at a
  time, off Klipper's main loop.
* **"Quiet: none" was sometimes misleading.** When only vibration above
  1000 Hz spoke against a speed range, it is now shown, for example
  "100-160 mm/s (below 1000 Hz only)".
* **Axes map:** when the X and Y moves do not fit the direction of gravity, no
  map is given instead of a wrong one.

**Dashboard**

* **Three new looks:** Slate, Titanium and Two-tone, between Bench instrument
  (still the default) and Machined aluminum.
* **Overview:** long lines stay inside their cards, each shaper line names its
  sensor, and the card shows what MotionCal recommends. With two sensors the
  answer from both comes first.

# MotionCal 0.41.0

MotionCal's analysis was compared with three other tools (Shake&Tune,
Wobblescope and klipper-phase-correction) on 41 recorded runs from four real
printers, and with test signals whose right answer is known. Most results
agreed. This version changes what did not hold up.

**After updating:** results made by earlier versions keep showing as they
were. To see an old run worked out by the new rules, send
`MOTIONCAL_ANALYZE RUN=<id>` in the console. Saved shapers and phase tables
stay as they are until you change them.

## Changes in 0.41.0

**Input shaper**

* **Damping no longer includes the spectrum's own width.** The figure was too
  high on narrow peaks. On eight real recordings it is now 1 to 17 % lower. It
  is also what is written as `damping_ratio_x` and `damping_ratio_y`. A peak
  too narrow to measure well says "or less".
* **A new column, "left at main peak %"**: how much of the main resonance each
  shaper leaves.
* **Fits close to the 5 % line are weighed against each other** instead of
  one tenth of a percent deciding.
* **Peaks the sweep never reached are labelled**, and so is a rise at the very
  end of the sweep, which may not be a peak at all.
* **One line names another resonance** when the recommended shaper leaves more
  than about 10 % of it.
* **Kalico bleeding edge: a different way of judging.** That firmware's
  "vibrations" figure is a score for comparing shapers, not a share of
  vibration left. MotionCal read it as a percentage and could recommend a
  poor shaper because of it. It is now shown as "Kalico score", and MotionCal
  judges by its own figure over all resonances it measured, "left after a
  corner %". The recommendation is still the one with the least smoothing
  among those that are good enough. Kalico's own choice is shown as "More
  robust" when it does at least about as well. "Reaches your max_accel" is
  left out when no such shaper covers the resonances. Stock Klipper and
  Kalico main keep their way of judging.
* **Two sensors, one answer.** When a run recorded an axis with two sensors, a
  third card gives the shaper that is good on both. The dialog lets you choose
  "both sensors" or either one, and sends what it shows.
* **The setting in use is read correctly for Kalico's smooth shapers.** A
  leftover `shaper_freq` line could be shown in place of `smoother_freq`.
* **A false alarm is gone.** After "Use now, save later" and then Save, the page
  could say that the printer received something different although it had not.

**Vibrations**

* **Speeds to avoid come from the directions that were measured**, each with
  its motor. Before, an average over all angles could hide a real one.
* **The highest speed tested is no longer called a speed to avoid** because
  the curve was still rising there. The card says it is still rising.
* **One yardstick** decides both the speeds to avoid and the quiet ranges. A
  difference between the two passes at one speed no longer counts as a peak,
  and a steady difference between going out and coming back is taken out and
  shown.
* **"Strongest tone" and "resonance" are kept apart.** A single tone from one
  speed has no damping, and the card no longer gives it one.
* The "Angular resolution" choices say what is really measured: 4 directions
  every 45°, or 8 every 22.5°. The old labels promised finer steps.

**Phase correction**

* **Fewer good points are thrown away.** A point is no longer rejected for a
  difference between strokes that is normal for that printer. A rejected
  point of 0.5 µm or more is measured once more in the same run (at most 4
  more passes at a speed).
* **It stays careful.** Every point must still show a measured improvement. A
  point only the new rule let in must halve the vibration. Where the table
  used to be filled in between two good speeds, that value is kept, so the 2nd
  and 4th harmonic are the same as with 0.40.3 there.
* **The verification result has a range**, for example "-86 % (likely between
  -88 % and -82 %)", and a harmonic that became worse is named.
* A new table records which version built it. The file format is unchanged, and
  0.40.3 can read it.

**Belts**

* **The rating is unchanged.** Below it, one line gives the score without the
  difference in level between the two belts, which by itself says nothing
  about tension.
* The pair table shows the frequency difference more finely.

**Recordings that lose samples**

* **The sweep is recorded again, once,** when a sensor loses more than 1 in
  1000 samples during a shaper or belt sweep. If the second recording also
  loses some, the better one is used, with a warning that names the missing
  frequencies.
* **A gap no longer shifts the frequencies.** Before, 3 seconds missing from a
  65-second sweep made a 76 Hz resonance read 72.5 Hz.
* A chip that overruns its buffer again and again in short bursts cannot be
  seen in the recording. If the driver counts many overflows, the card says
  so.

**Also new**

* **Sweep map:** a picture of frequency over time under each shaper and belt
  result, closed until you open it.
* **Axes map:** it gives no map when the sensor did not clearly move, instead
  of guessing, and says why. It also shows how far the sensor is tilted. **On a
  bed-slinger, a sensor on the toolhead no longer gets a map**, because it
  feels only two of the three axes.
* **Drivers tab:** a warning when the two motors of a CoreXY are set
  differently.

## How it was tested

* The unit tests (1821, 4 of them skipped on the build machine) and the
  dashboard tests in the three themes.
* A full run of every test in the simulated Klipper and Kalico: collection,
  phase calibration and verification, vibrations with correction off and on,
  the comparison and the reports, with no errors.
* Every motor step of a shaper and a belt sweep, compared with 0.40.3 on both
  firmwares: the same.
* The recordings of four printers, worked out by 0.40.3 and by this version
  side by side.
* Independent reviews of each part. They found faults that had to be fixed in
  the Kalico shaper recommendation, the vibrations advice and the phase
  gates, and a new belt rating that was not good enough and was taken out.
* The similarity scan (NOTICE.md) and a compile under Python 3.8.

# MotionCal 0.40.3

Follows an evening of runs with 0.40.2 on four real printers. Sensorless
homing tuning leaves the Experimental tab for a tab of its own, and its result
is reworded for what those runs showed. Phase correction now looks at whether
CoolStep is really acting, not at one number. The extruder vibration result
speaks in wall speeds. The Experimental tab is laid out like the Overview.

## What ran on real printers with 0.40.2 (22 December 2026)

* **Sensorless homing tuning, TMC2209 (a Voron 0.2).** Both axes, at the
  homing current the printer's macro sets. X: 11 working values (124 to 134),
  recommended 127, 84 trial moves in 7.7 minutes. The value the printer had
  been using (110) lay in a zone where each value stopped on time once and
  0.3 to 1 mm late on a repeat. Y: 33 working values, recommended 125, 50
  moves in 4.4 minutes; three values at the sensitive edge passed at first and
  then began to trigger falsely, and the test moved the edge down by itself.
* **Sensorless homing tuning, TMC5160 (a Voron 2.4, X axis).** Five runs of 20
  moves, about two minutes each, without an error. Only one value homed with a
  single clean touch (-1 at 50 mm/s, -4 at 75 mm/s). A faster homing speed,
  CoolStep off, a longer run-up and a fifth of the acceleration all left the
  window at one value. The value the printer had been using (0) stopped one
  motor step period (0.4 mm) late every time, and its owner has never had a
  homing problem with it, hot or cold. 0.40.2 called -1 "the only value that
  works", which would have steered him off a proven setting onto one that sits
  a single count from false triggers.
* **CoolStep.** TMC autotune switches CoolStep on by default. On the Voron 2.4
  it was acting from about 30 mm/s of motor speed, and the phase tables there
  had been calibrated with it acting, without MotionCal saying a word about
  it. After `semin: 0` MotionCal held those tables back, as it should. On the
  Voron 0.2 (TMC2209 in SpreadCycle) CoolStep is set but cannot act, and the
  same edit would have held a table back for no physical reason.
* **The extruder vibration test** (a CoreXY with Kalico, a geared extruder on
  a toolhead board's TMC2209, ADXL345, no filament): the motor shook the
  toolhead about 40 times harder at one of the 12 tested speeds than at the
  one below it: 6574 mm/s² at 222 Hz, about 3.4 µm, at 12.4 mm³/s. With a
  0.45 × 0.2 mm line that is a wall speed of 152 mm/s, the printer's usual
  outer-wall speed. The same band came up again at another speed (242 Hz), so
  a part of the toolhead resonates there. The pattern on that printer's
  prints repeats about every 0.7 mm; one motor full step lays down 0.68 mm of
  such a wall.

## Changes in 0.40.3

**Sensorless homing tuning**

* **Its own tab**, "Sensorless homing", after Drivers. It is no longer on the
  Experimental tab. The confirmation before the test is unchanged.
* **A narrow result shows two values side by side:** the one that homed with a
  clean touch, and the next less sensitive one with what it did (for example
  "stopped 0.40 mm late, one motor step period, in 1 of 1 tries"). If that
  neighbour is the value you have been homing on without trouble, the result
  says that keeping it is the safer choice and needs no change. **Use…** still
  sets the clean value.
* **A middle grade, "moderate":** the window is not narrow, but the
  recommended value has fewer than 5 counts of room to its nearer edge. The 5
  is MotionCal's own choice; Klipper's documentation only gives the rule that
  a range under about 5 may be unstable, which defines "narrow". The Voron 0.2
  X axis above is "moderate", its Y axis "comfortable".
* **Cold or warm.** The result says at what bed temperature the run was made
  and asks for a second run after a long print before you rely on a narrow or
  moderate window. No size for the shift is claimed.
* **CoolStep is read from the driver.** The result says whether CoolStep is
  acting on the motor, from what speed and who set it. The warning that saving
  a homing value changes CoolStep appears only when CoolStep can act.
* **Honest counts.** "About 40 trial moves (60 at most)" was wrong. The text
  now gives what the real runs took (20 to 84 moves), minutes worked out from
  the planned moves, and the true limit of the search (160 moves).
* The repeatability figure is filled in for one-value results too, and the
  card gives the span of the repeated stops beside their typical spread.
* **Results stored by earlier versions are worked out again when they are
  read**, from the run's own trial list, so they show the new wording, grade
  and neighbour without any command. Nothing is written to the run folder.
* A result measured at a homing speed the printer no longer uses is shown but
  cannot be used. A run that broke off (Klipper stopped or power lost) says so
  instead of showing nothing.
* The confirmation box of every test now opens with the focus on Cancel;
  before, pressing Enter at once could trigger the emergency stop.

**Phase correction and CoolStep**

* **A table is tied to whether CoolStep can act.** Where CoolStep cannot act
  when the table was calibrated and cannot act now, a different `semin` number
  no longer holds the table back. Acting on one side and not on the other, or
  acting on both with different settings, holds it back as before, and the
  reason says so in words ("CoolStep was acting when this table was calibrated
  and is off now"). For tables written by earlier versions MotionCal only
  relaxes where the table itself proves that CoolStep could not act; in every
  other case it decides as 0.40.2 did.
* **While CoolStep is acting, its other settings count too.** A table is
  also held back when the StallGuard value CoolStep reads the load from (SGT)
  or CoolStep's speed thresholds differ from calibration time. So on a motor
  where CoolStep is acting, saving a different SGT homing value holds that
  motor's phase table back until phase is calibrated again; the Status card
  gives the reason. The sensorless homing tab does not say this yet before
  you press **Use…**. Where CoolStep cannot act, SGT is free to change.
* **The calibration says when CoolStep is acting** on the motor it is about to
  measure: above what motor speed, how many of the calibration speeds lie in
  that range, who set it and how to switch it off. It is a warning; the
  calibration still runs. The phase report carries the same warning.

**Extruder vibration test**

* The result leads with the **wall speed** (for the line size shown), then the
  flow and motor turns.
* **By wall speed:** a table of every tested speed with the movement measured
  there, or "nothing detected" with the smallest movement the sensor could
  have seen at that speed. The quietest speed among those where the motor was
  seen is marked.
* **Resonance:** when the same frequency band is excited at two different
  speeds, the result says so and gives the wall speeds that put the motor's
  stepping rates in that band. The rule for calling it a band (two lines
  within 12 % in frequency, each at least 4 times the movement at the
  neighbouring speeds) is MotionCal's own choice. Its edges lie between
  tested speeds and are not known more exactly than that.

**Experimental tab**

* Laid out like the Overview: the Status card with the camera to its right,
  "Run an experimental test" below, then the reports.

**Installing and updating: GitHub and Moonraker**

* **MotionCal is now installed with git**, from
  `https://github.com/akilgore8484/MotionCal`, so that Moonraker can update
  it: `git clone` the repository into `~/MotionCal` and run `install.sh`.
  A zip install still works but cannot be updated by Moonraker; the installer
  says so and prints the three commands that move it to git. Data, settings
  and phase tables are outside that folder and are kept.
* **The installer offers to add the update section** to `moonraker.conf`. It
  asks first, makes a dated backup, and adds the section between two marker
  lines; `--uninstall` removes exactly that block. Run without a terminal it
  changes nothing and prints the section. `--moonraker` adds without asking,
  `--no-moonraker` never asks.
* **An update through Moonraker fetches the new files and restarts the
  MotionCal service and Klipper.** Nothing from the repository is run by
  Moonraker. When a later version needs `install.sh` to be run once more,
  MotionCal says so in the console at start and on the Status card.
* **A git install stays clean.** Nothing the installer, the plugin or the
  service writes changes a file Moonraker tracks; a folder with changed files
  is one Moonraker will not update.
* **Documents for the repository.** `README.md` is now the front page (what
  MotionCal is, what it does, how it works, what it is compatible with,
  installing, using, updating, uninstalling). These release notes, the step by
  step install guide (`docs/install.md`), the command list
  (`docs/commands.md`) and the publishing steps (`docs/publishing.md`) are
  separate files.
* **Before publishing**, the tree was searched for the owner's name, local
  network addresses and device serial numbers, and they were replaced by
  neutral wording or placeholders.

## How 0.40.3 was tested

Tested:

* The unit tests (1269 passed, 4 skipped) and the whole browser suite in each
  of the three themes (48 of 48 each time).
* Batch mode on stock Klipper and Kalico: the short and the long regression
  sequence (only the three refusals that are expected in batch), the homing
  tuning command, both extruder tests and the tower file.
* The phase-table rule: 3.4 million pairs of stored table and live driver
  settings without one table applied across a change, and 59 deliberate
  mistakes put into a copy of the rule, each caught by a test. Sensorless
  homing moves with a table in use on TMC2209, TMC2240 and TMC5160 in batch
  mode on both firmwares: the table was back on at the first pass after every
  move.
* The five real homing runs of 22 December, read again by this build from
  the folders as the printers wrote them.
* The installer in a pretend home: git install, zip install, a zip install
  moved to git, with and without `moonraker.conf`, with and without a
  terminal, uninstall. A git clone stayed clean through the installer, a
  Klipper batch run, a start of the service and the unit tests.
* Three independent reviews (sensorless homing, the phase-table rule, the
  dashboard) by reviewers who had not seen the code being written. They found
  one fault that had to be fixed in each of the first two, and smaller ones;
  all are fixed.
* The similarity scan (NOTICE.md) and a compile under Python 3.8.

# MotionCal 0.40.2

A fix build after 0.40.1's first day on real printers. No new features.

## What ran on real printers with 0.40.1 (22 December 2026)

* **The shaper tower**, on a CoreXY with Kalico: set up, written on the Pi
  and printed twice. At 150 mm/s and 3,000 mm/s² no band, not even the
  reference band without a shaper, showed ringing. At 200 mm/s and
  10,000 mm/s² the reference band rang clearly and the three shaped bands
  showed only very faint ghosting. The console showed the four shaper changes
  (two of them Kalico's smoothers) and the shaper, pressure advance and
  `max_accel` put back; the minimum cruise ratio was back at the config's
  value afterwards. The time estimate (25 minutes) matched the print.
* **The extruder driver tune**, on the same printer (TMC2209 on a toolhead
  board, ADXL345): the motor's shaking was 13 times the detection floor.
  StealthChop at the same current measured 32 % quieter than SpreadCycle; 10
  to 30 % less current measured 32 to 50 % quieter; chopper timing, off time,
  blank time and interpolation made no useful difference. Every setting was
  put back and read back from the chip.
* **Sensorless homing tuning** (from 0.40.0), on a Voron 0.2 with TMC2209
  drivers: ran and worked, by its owner's report.

## Changes in 0.40.2

**Input shaper: a recommendation, and a shorter list**

* **MZV first, EI second, the hump shapers last; ZV is never recommended.**
  MotionCal recommends the first of MZV, EI, 2HUMP_EI, 3HUMP_EI whose fit
  leaves 5 % vibration or less. If none does, it recommends the one that
  leaves the least (a type further down the list has to leave at least one
  point less to be taken) and says that a mechanical cause is worth looking
  for.
  The 5 % is MotionCal's choice; it is the vibration tolerance Klipper's
  documentation uses in its table of shapers.
* **On Kalico** each step has a classic and a smooth version (MZV and
  `smooth_mzv`, EI and `smooth_ei`, 2HUMP_EI and `smooth_2hump_ei`); of the
  ones that pass, the one with less smoothing is taken.
* **Three rows at most** on the Input shaper tab and in the "Change the
  input shaper" dialog: **Recommended** (selected for you), **More robust**
  (the next type down: more forgiving if the resonance shifts, more
  smoothing) and, only when the recommended row does not allow your
  `max_accel`, **Reaches your max_accel** (the same type set higher, with
  what that costs). A sentence says so when the recommended row does not
  reach `max_accel`. It never switches to ZV to get there, which 0.40.1 did:
  on the first real printer it preselected "ZV 71.8 Hz, the best that allows
  your max_accel".
* **Show all shapers** opens the full list as it was: the firmware's own
  pick (named in one line when it differs), the choices by acceleration and
  every type. ZV, `smooth_zv`, ZVD, `smooth_zvd_ei` and `smooth_si` are only
  there, each with a line saying why it is not recommended; they can still be
  chosen and put on a tower. The page remembers whether the list is open.
* The console line, the report and the config snippet follow the recommended
  row. Results made before 0.40.2 show as before until analysed again
  (`MOTIONCAL_ANALYZE RUN=…`); they no longer start on a ZV row.
* Why this order: Klipper's documentation recommends MZV or EI for most
  printers and EI only when it is noticeably better, offers ZV only for very
  low resonances and calls it more sensitive to errors, and keeps the hump
  shapers for several resonances at once; Kalico's documentation calls the
  use cases of `smooth_zvd_ei` and `smooth_si` limited; and the experience
  Reth collected for the Voron community is that ZV, being narrow, mainly
  cancels the main peak. On the first real printer a ringing test measured
  the X ringing near 59 Hz where the fit said 71 Hz, the kind of miss a
  narrow shaper handles worst.

**Shaper tower**

* **Writing the file leads straight to the question.** After "The tower file
  is written", Close also closes the shaper dialog and shows the Input shaper
  tab with the card "Shaper tower: which band looks best?" in view. In 0.40.1
  you were dropped back into the shaper dialog and had to find the card.
  Closing sends nothing to the printer. The rows you ticked are kept for
  "Print another tower".
* **The card stands out once the print has finished.**
* **A warning when the print is probably too gentle to show anything.** The
  setup dialog says so when a rough estimate of the ripple without a shaper
  is under about 0.03 mm on every axis, and names an acceleration that should
  show a difference. The estimate is acceleration ÷ (2π × resonance)², with
  the strongest resonance the shaper run measured; the 0.03 mm line comes
  from the one printer that has printed the tower. It never stops you, and
  the default acceleration is unchanged.
* **The two pills on the card are gone.** A restore that failed is still reported in the console at the
  end of the print.
* **The console names the minimum cruise ratio** in the tower's start and end
  messages.

**Extruder driver tune**

* **The run-current stage is opt-in, off by default, and stays within 10 %
  of the configured current.** A driver sets its current in 32 steps, so the
  test takes the largest step that is not more than 10 % above and the
  smallest that is not more than 10 % below, and shows the real currents and
  percentages before the start. The step above is only tried on TMC2208 and
  TMC2209 drivers for now, and is left out, with the reason, when it would
  exceed the rated current of a motor chosen on the Drivers tab.
  `MOTIONCAL_EXTRUDER_APPLY` takes a current only within those bounds.
* **The StealthChop stage is opt-in, off by default.**
* **Results per lever, no single winner.** 0.40.1 ended with one "best" row,
  which on the real printer was the lowest current in the quietest mode, the
  one thing a test without filament cannot judge. The card now shows what
  each lever does against your starting settings (mode, run current, chopper
  timing, off and blank time, interpolation), and the headline reports the
  result at your set current.
* **Every lever is measured at the set current.** In 0.40.1 chopper timing
  was tried only at the lowest current.
* **A note when a row switches the extruder to StealthChop**, in the Use…
  dialog (see the hint below).

**Drivers tab**

* **A hint when the extruder runs in StealthChop while it turns**: "StealthChop
  is on for the extruder. Klipper's documentation says SpreadCycle generally
  gives more torque and better positional accuracy, and that StealthChop may
  or may not be adequate for an extruder. If the extruder clicks or
  under-extrudes, switch to SpreadCycle." It is a hint, not a warning, and
  MotionCal changes nothing because of it. `stealthchop_threshold: 0`
  (StealthChop only while the motor stands still) shows no hint. Source:
  Klipper's documentation, TMC drivers page.

## How 0.40.2 was tested

Tested: the unit tests, the browser suite in all three themes, batch mode on
stock Klipper and Kalico (the regression sequence, the whole tower file, both
extruder tests with every stage, a save into an included toolboard file with
the restart and read-back), the current arithmetic against both firmwares'
own driver code, and an independent review of the reworked extruder tune,
whose findings are fixed.

# MotionCal 0.40.1

0.40.1 follows 0.40.0's first run on a real printer (a TMC2240 machine on
Kalico), where the Drivers tab read the real chips correctly. It fixes what
that run showed and adds three things: a print that compares input shapers
side by side, the extruder's driver and motor, and saving a setting that
lives in an included file.

The shaper tower print and the two extruder tests were simulated, run through Klipper's and Kalico's own code in
batch mode (and, for cancelling a print, against a live Klipper process with
a pretend controller), tested in the browser against a stand-in printer, and
each part that moves a motor, writes driver settings, writes a config file or
writes a print file was reviewed by a separate reviewer who had not seen it
being written. The reviews found real faults; they are fixed.

## Compare input shapers on one print (the shaper tower)

A shaper test recommends a shaper from measurements. What a shaper does to a
print you only see by printing, and until now one shaper at a time.

After a shaper run, the **Change the input shaper** dialog has a **Tower**
column. Tick up to three rows per axis and press **Set up the tower
print…**. MotionCal writes one print file: the standard ringing tower from
Klipper's documentation, in vase mode with a brim and a 1 mm base, whose
bands each use a different pair of shapers. It is optional; the dialog's
other buttons work as before.

* **Bands.** The bottom 6 mm are printed with the input shaper off, as a
  reference. Above come up to three bands of equal height (18 mm each for
  three). Band I uses the first tick of X and of Y, band II the second, band
  III the third. If an axis has fewer ticks, its last one repeats; the dialog
  says so.
* **Telling the bands apart.** Small upright grooves on the two back faces
  (the ones with the model's X and Y letters): one for band I, two for II,
  three for III, none on the reference band. The front faces, where ringing
  is judged, are printed exactly as the model has them.
* **Only the shaper differs.** One acceleration for every band (it starts at
  the lowest "max accel" among the ticked rows, never above your
  `max_accel`), pressure advance off and minimum cruise ratio 0, as Klipper's
  ringing guide asks. Where pressure advance cannot be switched off (a
  non-linear model in Kalico) every message says that it stays on.
* **Your settings come back.** The shaper, pressure advance (of every
  extruder motor concerned, by name), `max_accel` and the minimum cruise
  ratio are put back when the print ends, and when it is cancelled or stops
  with an error, and are read back. The print refuses to start, before
  changing anything, when the shaper in use could not be put back (a custom
  shaper in Kalico, for example).
* **Settings come from your config and are shown.** Nozzle and filament
  diameter from `[extruder]`, the bed from the X and Y limits, temperature
  limits from the heaters' `max_temp`, the G-code folder from
  `[virtual_sdcard]`. Everything can be changed; values above a limit are
  refused. Materials: PLA 220 / 60, PETG 250 / 70, ASA / ABS 265 / 100 (part
  fan 100 / 50 / 30 %), and Custom.
* **Start and end of the print.** MotionCal looks for `PRINT_START` or
  `START_PRINT` (and `PRINT_END` or `END_PRINT`), reads which values the
  macro takes and proposes the line, for example
  `PRINT_START BED=60 EXTRUDER=220`. You can edit it or name another macro.
  The first time (and whenever the lines or the macro change) you tick that
  you compared it with your slicer's start G-code. **Do compare it**: the
  reading is a text search and cannot follow everything a macro does. Without
  such macros a plain start (home, lift, heat, purge line) and end are
  written; the plain start does not level a gantry or load a bed mesh.
* **The model is not part of MotionCal.** It is read from the printer's own
  Klipper folder (`docs/prints/ringing_tower.stl`). If it is not there, the
  dialog asks where it is.
* **Small beds.** The tower is 120 x 120 mm. Where it does not fit with its
  brim it is made smaller in X and Y only (88.5 % on a 120 mm bed) and the
  dialog says so; below 60 % it is refused.
* **The file** `MotionCal_shaper_tower.gcode` goes into your G-code folder;
  you start it from Mainsail or Fluidd. Writing it heats and moves nothing.
  At full size it is about 6.2 m of filament and 35 to 39 minutes after
  heat-up (arithmetic from the path; checked against Klipper's own planner
  in batch mode, not against a print).
* **Afterwards** the Input shaper tab shows "Which band looks best?" with a
  separate choice for X and for Y. **Use these…** sends the chosen shapers
  through the tab's normal path (in use now and on the waiting list).

Expect a small mark on the wall at each band change: Klipper pauses step
generation for a moment when the shaper changes (from the source; not seen
on a print). The first layer and brim keep your own shaper; "shaper off"
starts with layer 2. The MotionCal service must be running, because it makes
the file.

## The extruder: on the Drivers tab, and two tests (Experimental)

Until now MotionCal only looked at the motion motors (`[stepper_…]`).

* **Drivers tab.** The extruder's driver and motor have the same card as X
  and Y: what the driver is set to, the checks against Trinamic's documents,
  the motor picker (the Orbiter's `ldo-36sth20-1004ahg(xh)` is in the list),
  "Use these settings…" and the take-over from TMC Autotune. Speeds on the
  card are filament speeds with the flow in mm³/s. Rules that belong to a
  motion axis (phase correction, sensorless homing, a preferred chopper mode)
  are not applied, and the card says which. Only the first extruder has a
  card; others are listed with the reason. The extruder does not appear in
  phase correction, belts, shaper or homing.
* **Found by itself.** MotionCal reads the config Klipper loaded, with every
  included file merged in, so a driver defined in a toolboard file such as
  `nitehawk-36.cfg` needs no pointing to.
* **Extruder vibration test.** With the filament out and the hotend cold,
  the toolhead stands still and the extruder motor alone is turned at the
  speeds printing uses (2 to 35 mm³/s of flow by default, out and back so the
  position ends where it started) while the accelerometer records. The card
  shows the shaking in time with the motor against flow, the worst flow
  rates, and (arithmetic, labelled) how far apart that vibration would repeat
  on a wall at your line width: for an Orbiter-like extruder and a
  0.45 x 0.2 mm line 2.77, 1.39 and 0.69 mm. Those distances do not change
  with print speed and do change with line width, which is the test to make
  on a print. **It may well report "not measurable"**: an ADXL345's own noise
  hides a line below about 45 mm/s² at the default length; "Long, more
  sensitive" halves that. The card states the figure, and that "not
  measurable" does not show the motor is quiet. It cannot prove that the
  shaking is what you see on a print.
* **Extruder driver tuning.** Same conditions. Compares StealthChop against
  SpreadCycle, run current at and below the configured one (never above),
  chopper timing and interpolation, in stages, by measured vibration. If the
  motor's shaking is not measurable it stops and says that nothing can be
  ranked. A setting is only called a clear win when three closing rounds
  against the starting settings all agree; a lower current is only named
  when it clearly beats the same settings at full current. Everything is put
  back when the test ends, is stopped or fails. "Use…" goes through the
  waiting list. With no filament the test cannot tell whether a lower
  current or StealthChop still feeds reliably; the card says so.
* **Safety, both tests.** Start stays greyed out until "The filament is out
  of the extruder" is ticked (console: `NO_FILAMENT=1 CONFIRM=1`). Refused
  when a filament switch sensor reports filament, when the hotend has a
  target or is at or above `min_extrude_temp`, while printing, and while
  another test runs. Speeds stay within the extruder's own limits. Nothing
  is heated. A filament motion sensor is switched off for the test and back
  on after it, because turning the motor without filament is what it reports
  as a runout.

## Saving a setting that an included file sets

Klipper's SAVE_CONFIG cannot save a setting that an `[include …]`d file
already sets, and a toolboard file usually holds the extruder's driver
settings. Until now MotionCal stopped with a message. From 0.40.1, after
asking, it writes the value where it lives:

1. The waiting list and the save dialog show the file, the line, the old and
   the new text. Nothing changes before "Change the file, save all and
   restart Klipper". If the file changes in between, nothing is done.
2. A dated copy of the file goes into `MotionCal/backups`.
3. The new value is written on the setting's own line; the old line stays
   directly above it as a comment:

       #MotionCal-moved 2026-12-22# run_current: 0.85
       run_current: 0.6

   Every other byte of the file stays as it is. The whole configuration is
   read before and after with the firmware's own reader, and the copy is put
   back if anything but that setting reads differently.
4. Klipper restarts and the value is read back, as with every save.

Because the setting never leaves its file, it is never missing, so a power
cut in the middle cannot leave a config Klipper will not start with. To undo:
delete the new line and the mark in front of the old one, or copy the file
back from `MotionCal/backups`. If you later replace the file with a fresh
copy from its maker, the maker's value is back; MotionCal says so once.

MotionCal refuses, and names the line to edit by hand, for a file outside
the config folder, one it may not write or that has a second name, a setting
set in more than one place, and a few rarer cases. On the console the consent is `INCLUDES=1`. MotionCal does not
sit in front of Klipper's SAVE_CONFIG: a save you type is Klipper's own.

## New commands in 0.40.1

`MOTIONCAL_TEST_EXTRUDER`, `MOTIONCAL_TUNE_EXTRUDER`,
`MOTIONCAL_EXTRUDER_APPLY`; `MOTIONCAL_TOWER_USE X= Y=` (and
`MOTIONCAL_TOWER_BEGIN` / `_END`, written into the print file, not meant to
be typed); `INCLUDES=1` on `MOTIONCAL_SAVE_PENDING` and on every command
with `SAVE=1`; `STEPPER=extruder` on the `MOTIONCAL_DRIVER_*` commands.

## Fixes after 0.40.0's first real run

* **The hysteresis hint is gone, except on a TMC2660.** On a TMC2240 card
  0.40.0 said "Hysteresis is below what the TMC2660 formula gives" and worked
  out a figure the driver cannot even be set to. A formula from another
  chip's datasheet has no place on that card. The formula, its row in "What
  MotionCal would set", the tick box and `HYSTERESIS=1` now exist for TMC2660
  drivers only; `MOTIONCAL_DRIVER_SET ... HYSTERESIS=1` is refused elsewhere
  with the reason. Every other driver has no hysteresis hint and nothing in
  the lamp count; under "Not checked" the card says that Trinamic gives no
  hysteresis formula for this driver, that its datasheet says a start
  hysteresis of around 4 normally fits (TMC2209, TMC5160, TMC2240, with the
  datasheet section), and what yours is now. The measured driver test under
  Experimental remains the way MotionCal changes the hysteresis. (A real
  TMC2660 still gets no figure: the formula needs the chip's clock frequency
  and Klipper has none for that chip; the card says so.)
* **The driver temperature shows on a TMC2240 with the motors off.** Klipper
  and Kalico only report a TMC2240's temperature while the motor is switched
  on; after a restart or the idle timeout their answer is "none", and 0.40.0
  then showed nothing. MotionCal now reads the temperature from the driver
  itself in that case, the way it reads the supply voltage: one read, kept
  for 30 seconds, never while a print or a test runs or the printer is busy.
  With no value the card says why. That the motors were off when this was
  seen is the likely cause, not a logged one.
* **`MOTIONCAL_DRIVER_REPORT` in the console** now shows the measured supply
  voltage and the temperature too (in 0.40.0 the check that keeps reads away
  from a busy printer saw the report's own command and skipped them).
* **The 3D views are removed**: the Flat / 3D switch on the Vibrations tab,
  the Table / 3D pillars on the "Resonance across the bed" report and the
  printer drawing in the Status card. Those three places look as they did in
  0.32.0. The speed-by-angle map on the Vibrations tab is unchanged.

## How 0.40.1 was tested

Tested: the unit tests, the browser suite in all three themes, batch mode on
stock Klipper and Kalico (the whole tower file, both extruder tests, the
saves into included files with the restart and read-back), cancelling a
tower print against a live Klipper process, and the four independent
reviews.

# MotionCal 0.40.0

0.40.0 is a large build. **Everything in it that moves the printer or writes
driver settings in a new way is under Experimental.** The parts that only read (the Drivers tab's report, the motor list)
change nothing on the printer.

## Drivers: a report, and MotionCal's own settings in place of TMC Autotune

**A new Drivers tab** (left navigation, under Tools) shows one card per motor
that has a TMC driver:

* **What this driver can do.** Not every TMC chip has every feature, and
  Klipper does not offer every feature of every chip. What a driver cannot
  do on your printer is struck through with the reason next to it (for
  example: TMC2208, no StallGuard and no CoolStep; TMC2209, stall detection
  only in StealthChop and no high-speed threshold; TMC2130, no read-back of
  what StealthChop learned; TMC5262 and TMC2660, the chip has features
  Klipper's section offers no option for). Motors on other drivers are
  listed as "can still be measured".
* **Set in the driver now.** The values are read from the chip, not from
  printer.cfg, so on a printer with TMC Autotune you see what that plugin
  really set. The speed thresholds are shown as axis speeds in mm/s, gear
  ratio included. A TMC2240 also shows its measured supply voltage and
  temperature.
* **Checks against Trinamic's documents.** Each line is one rule from a
  Trinamic datasheet or application note, with the document and section
  named: toff 1 with too short a blank time; chopper frequency outside the
  recommended band (an estimate from toff, said so); CoolStep; StealthChop's
  automatic tuning against the run current; geared motors. Levels are
  Warning, Hint and OK. What could not be judged is listed as "Not checked"
  with what is missing.
  **CoolStep:** having it configured (semin above 0) is not the same as it
  acting. It also needs a CoolStep speed threshold, and on a TMC2209 it works
  only in StealthChop. Where it cannot act the card says "semin is set but
  CoolStep cannot act" with the reason (a hint); only where it really is
  active is there a warning (it relies on StallGuard being tuned, and a phase
  correction table can lose accuracy while the current follows the load).
  **Hysteresis:** not judged (since 0.40.1). Trinamic prints a lower-limit
  formula in one datasheet only, the TMC2660's, so it is applied to TMC2660
  drivers only; on every other driver the card says under "Not checked" that
  there is no formula for this driver, that its datasheet says a start
  hysteresis around 4 normally fits, and what yours is now.
* **Motor and supply voltage.** The motor picker (motor list / "My motor is
  not in the list") sits in each card. The choice is stored as a
  `[motioncal_driver <stepper>]` section through the waiting list. Choosing
  a motor changes nothing in the driver.
* **What MotionCal would set.** A table "now, MotionCal, why". Chopper
  timing (toff, tbl) is changed only where a rule is plainly broken, and then
  to the nearest value that keeps it. CoolStep is switched off only where it
  is active (unless you tick Keep CoolStep); where it cannot act nothing is
  changed. (Since 0.40.3 a changed semin no longer costs a phase
  recalibration when CoolStep could not act before and cannot act after.)
  Hysteresis (hstrt, hend) is left alone: MotionCal leaves it to the measured
  driver test. (The tick box that set it from the TMC2660 formula exists on
  TMC2660 drivers only since 0.40.1.) For a motor in StealthChop the PWM frequency is
  checked against what the driver's automatic tuning needs. **Use these settings…** opens the
  usual dialog: what exactly is sent, Use now / save later, Save and restart,
  the "switch TMC autotune off for these motors" box with a dated backup,
  EMERGENCY STOP, the phase-correction note. Everything else Autotune set is
  kept as it is, so only the listed settings change. MotionCal sets nothing
  at Klipper's start by itself: saved values are ordinary `driver_…` options
  in printer.cfg.

Looking at the tab changes nothing.

The measured driver test (Experimental) stays the way to find the quietest
chopper setting on a given printer.

## The motor list and the "Custom" motor

**MotionCal now knows motors.** To work out driver settings it needs five facts about a motor: resistance, inductance, holding torque, rated current and step angle. 0.40.0 brings a list of 70 motors with those numbers, each read from the maker's own public datasheet or product page on 2026-12-21, and each with a link to that page so you can check it:

| maker | motors |
|---|---|
| LDO | 43 |
| StepperOnline | 14 |
| Motech | 11 |
| MOONS' | 2 |
| E3D | none: E3D has stopped selling motors and its datasheets are no longer reachable |

In the Drivers view each motor has a picker: type a few characters of the part number printed on the motor's label, and press **Use**. On a printer where two motors move the toolhead together, one tick sets the same motor for the other one too.

**A motor that is not in the list** can be typed in ("My motor is not in the list"): resistance, inductance, holding torque, rated current and step angle, in whatever unit the datasheet uses (torque in N·m, N·cm, mN·m, kg·cm or oz·in; inductance in mH or H). A field the datasheet does not give can stay empty; MotionCal then skips what needs it and says so. While you type it warns about values that look unlikely for a printer motor, most often a wrong unit (for example "Resistance times rated current is 28 V"). Warnings do not stop you. Values that cannot be right (zero, negative, not a number) are refused in words.

Nothing in the list comes from another project's database. `docs/motors-sources.md` lists every entry with its source address, what was left out and why, and what could not be verified.

Choosing a motor changes nothing in the driver by itself: the choice is sent to the printer as `MOTIONCAL_DRIVER_MOTOR … QUEUE=1` (the Drivers part decides what happens with it).

## StealthChop self-tuning (Experimental)

**StealthChop tuning** (Experimental tab).

A Trinamic driver in StealthChop, the silent mode, tunes itself: an offset
while the motor stands still at its run current, and a gradient while it
turns at a medium speed. After every power-up it starts again from two
starting values in printer.cfg and has to learn both anew, which is why a
StealthChop motor can be off on its first moves.

The test lets the driver do that tuning under the conditions its datasheet
states, reads back what it settled on, repeats the whole thing (3 rounds by
default, each starting the gradient again from the printer.cfg value), and
offers the result as the new starting values (`driver_PWM_OFS` and
`driver_PWM_GRAD` in the driver's section), so the driver starts tuned.

* **Which motors:** every motor that moves the toolhead and runs in
  StealthChop. Motors that move together (the Z motors of a Voron 2.4) are
  tuned in one move. X/Y motors in StealthChop on a CoreXY printer are
  moved alone on their diagonal. Extruders are not supported.
* **The move:** slow, gently accelerated (Z at 50 mm/s^2 at most, X/Y at
  1000) and inside the axis limits. Z only moves up from where it stands
  and comes back; it never goes below the current height. By default it
  aims at 134 RPM (the middle of the 60-300 RPM the datasheets call
  typical) or the fastest the axis allows, for 600 full steps per round. A
  Voron 2.4 Z (15 mm/s limit) turns at 112 RPM over about 28 mm.
* **After tuning Z motors: home Z and level the gantry again** (for example
  QUAD_GANTRY_LEVEL or Z_TILT_ADJUST) before printing. Each round starts the
  drivers from their printer.cfg values, as after power-up, so the first
  pass of a round runs before the driver has learned anything, and one of
  several Z motors could lose a step. The result and the console say so.
* **Not while another test runs:** from the dashboard and from the console
  the test is refused while another MotionCal test runs. A console command
  that Klipper held back until a running test ended is refused too ("it was
  sent while ... was still running"), instead of starting on its own
  minutes after it was typed; send it again.
* **A value is only offered when** the rounds agree, the gradient had
  stopped changing, and the driver's own readings say the move was neither
  too slow nor too fast (the condition is the datasheet's). Otherwise the
  report says what stood in the way: "the rounds disagree on the gradient",
  "the move was too slow", "the driver gave no reading", and so on.
* **Limits shown, not hidden:**
  * TMC2208/2224/2225, TMC2209/2226, TMC5160/2160 and TMC2240 can be tuned.
  * TMC2130: greyed out; its first-generation StealthChop has no registers
    to read the result from.
  * TMC5262: greyed out; Klipper keeps it in SpreadCycle.
  * TMC2660: no StealthChop.
  * A motor in SpreadCycle: "this motor runs SpreadCycle; nothing to tune".
    That includes `stealthchop_threshold: 0`, where Klipper switches
    StealthChop on but the motor only stands in it and turns in SpreadCycle.
  * Run current too low for the regulator (IRUN below 8, or below 6 on
    TMC22xx; or below tBLANK x fPWM x VM / R_coil when the motor's coil
    resistance is known from `[motioncal_driver ...]`), automatic tuning
    switched off in printer.cfg, TPOWERDOWN below 2, or a
    stealthchop_threshold so low that the motor could not turn fast enough:
    each is named as the reason.
  * With no motor in StealthChop at all the tile is greyed out and says so.
* **Saving:** "Use as start values…" on a result sets the two values and
  puts them on the waiting list, like the other experimental results; one
  save for the whole list. They are starting values, so nothing audible
  changes at that moment. Saving is refused, with the reason, when TMC
  Autotune is set up for that motor (it sets both values itself at every
  start) unless a change already on the waiting list switches Autotune off
  for it, and when the options are set in an included file.
* **When to run it again:** after changing the supply voltage, the run
  current or the motor. The datasheets say such changes make the result
  invalid.

Where the numbers come from (read on 2026-12-21): TMC2209 datasheet rev.
1.09 (sections 6.1, 6.3.1, 5.2, 5.5), TMC2225 datasheet rev. 1.15 for the
tmc2208 section (6.1, 6.3.1, 5.2, 5.4), TMC2160A datasheet rev. 1.10 for the
tmc5160 section (6.1, 6.3.1, 5.3), TMC2240 datasheet (Automatic Tuning,
Table 10, and the PWMCONF / PWM_SCALE / PWM_AUTO register descriptions).

## Sensorless homing tuning

Setting the stall sensitivity for sensorless homing is a chore today: set a
value, home, push the carriage back to the middle, try the next value. This
test does that search for you on one axis at a time.

* **What it does.** For one sensitivity value after another the carriage makes
  a homing move toward the end of its travel, always from the same starting
  point. Where the move stopped tells what the value does: well before the end
  is a false trigger (too sensitive); at the end is what homing needs; only
  after the motor was pushed past the end, or not at all, is not sensitive
  enough.
* **How often the carriage meets the end.** The real runs so far took 20 to
  85 trial moves and 2 to 8 minutes per axis; the search gives up after 160.
  Some of the moves stop early and touch nothing; the rest run into the end
  of travel at homing speed, as an ordinary sensorless home does, and a few
  of those stop late or not at all, which pushes the motor against the frame.
  (On a Voron 2.4 run of 20 moves: 11 stopped early, 8 stopped at the end, 1
  stopped late.) Each move is cut short a few
  millimetres past the true end, so such a push lasts those few millimetres
  instead of a full homing move.
* **Limits on what you can ask for.** The test speed must be between half and
  twice the axis' `homing_speed` and never above 150 mm/s; the test current
  may not be above the `run_current` in printer.cfg. Anything else is
  refused, in the dialog and by the command, before anything moves.
* **What you get.** The range of values that worked, drawn as a bar (false
  triggers | works | stops late or never), and a recommended value a third of
  the way up from the least sensitive working one, which is what Klipper's
  documentation advises. A range under about 5 values is called narrow, with
  the note that a faster homing speed may widen it; since 0.40.3 a narrow
  result also shows the next less sensitive value and what it did, and a
  window whose recommended value has fewer than 5 counts of room to its
  nearer edge is called moderate. Beside it: the settings Klipper's documentation
  asks for around sensorless homing (`homing_retract_dist: 0`, no lower
  `hold_current`, a sensible homing speed, a CoolStep threshold that switches
  the stall signal off below the homing speed), each with its source.
* **Nothing is changed by the test.** The old value is put back and the axis
  is homed again the way it homed before (on a CoreXY printer both X and Y,
  because a motor that skipped against the end shifts the other axis too).
  If the test is stopped or breaks off after a trial move, MotionCal does not
  guess where the carriage is: the axis (on CoreXY both) is marked as not
  homed and the result says to home again. **Use…** on the result sets the
  value in the driver and puts it on the waiting list; one save writes it to
  printer.cfg. Where TMC autotune is set up for the motor the value is also
  written to that plugin's section (`sg4_thrs` or `sgt` in
  `[autotune_tmc …]`), because the plugin sets the driver again at every
  start and a value in the driver section alone would be lost. On a
  TMC5160, TMC2130 or TMC2240 the same SGT value is also what CoolStep reads
  the motor load from, so where CoolStep is acting, saving a homing value can
  change how far the current is lowered while printing; the dialog says so
  when that is the case.
* **Which axes.** X and Y that home through a TMC virtual endstop on a
  TMC2209 / TMC2226 (SGTHRS), TMC2130, TMC5160 / TMC2160 (SGT) or TMC2240
  (SGT, or SG4_THRS when that is switched on), on Cartesian and CoreXY
  printers. An axis on a switch, a TMC2208-family driver (no StallGuard), a
  TMC2660 or TMC5262 (Klipper has no sensorless endstop for them) is listed
  greyed out with the reason.
* **CoreXY.** Both motors move the toolhead on either axis, so X and Y are
  tuned one at a time with the other axis parked mid-travel, and a change of
  current or speed means tuning both again.
* This version tunes axes whose sensorless homing already works; first-time
  setup, for a printer that cannot home yet, is planned.
* **What it cannot tell.** MotionCal reads where the motor's step count
  stopped; it cannot hear the axis. Whether a stop was one touch or a click
  is judged against the stops at the most sensitive working value. If the
  carriage knocks or clicks at the end even there, the homing speed or the
  motor current is too low for this axis, whatever the bar says.
* **The result holds for the conditions it was measured in**: homing speed,
  motor current, acceleration, and a motor at that temperature. Tested at
  another speed, current or acceleration than the printer really homes with,
  the result is shown but Use… is greyed out with the reason. If a homing
  macro changes the current or the acceleration, MotionCal sees the command
  in the macro and asks for the value (`CURRENT=`, `ACCEL=`); it cannot read
  a value that a macro takes from a variable.
* This test drives the carriage into the frame on purpose. The dialog says so
  before it starts and carries the emergency stop.

## Smaller changes in 0.40.0

* **Phase calibration: `MAX_SPEED` can now raise the top speed.** Until now
  it could only shorten the list of speeds, and a value above the list's end
  did nothing, without saying so. The standard list ends at 350 Hz of motor
  frequency: 140 mm/s of motor speed with 0.9° motors, 280 mm/s with 1.8°
  motors. A higher `MAX_SPEED` (a toolhead speed, as before) now continues
  the list on the same spacing. Up there the 4th harmonic, and further up
  the 2nd, are beyond what the accelerometer can measure and are marked "not
  measured", so the added speeds correct what is left. Speeds that do not fit
  the bed are skipped and listed with the reason, and the result says in one
  sentence what `MAX_SPEED` did: speeds added, some skipped, or nothing
  changed and why. Verification follows the table it checks, so it now
  covers the added speeds too. The dashboard option is still "Top toolhead
  speed"; left empty it means the standard range.
* **No more StealthChop warning for Z motors.** The note "stealthChop is
  enabled ... spreadCycle is the baseline for X/Y" is now raised only for the
  X/Y motors MotionCal measures and corrects.
* **The camera card also shows on the Experimental tab**, to the right of
  "Run an experimental test". It is the same card as on Overview with the
  same Camera button and the same remembered on/off state; from any other
  tab the Camera button still opens Overview.
* **Display fixes.** A marker label at the right edge of a line chart (the
  "avoid" speed on the Vibrations tab) was cut off and is now drawn to the
  left of its line; the results table on the Vibrations tab scrolls inside
  its own box on a phone instead of widening the page.
* The driver capability table said Klipper's tmc5160 section has no `tpfd`
  option; Klipper v0.14 has it. Corrected.
* The CoolStep notes no longer say CoolStep "invalidates" phase correction:
  a current that follows the load can make a table less accurate when the
  load changes, which is a weaker claim and the one the evidence supports.

## New commands in 0.40.0

**Drivers**

* `MOTIONCAL_DRIVER_REPORT [STEPPER=]`: the report as text. Reads only;
  allowed while printing.
* `MOTIONCAL_DRIVER_SET STEPPER=a[,b] [COOLSTEP=0|1] [HYSTERESIS=0|1]
  [QUEUE=1|SAVE=1] [AUTOTUNE_OFF=1] CONFIRM=1`: put MotionCal's proposal into
  the driver(s); HYSTERESIS=1 adds hstrt/hend from the formula (TMC2660
  drivers only since 0.40.1; refused elsewhere)
  (SET_TMC_FIELD, read back). Without QUEUE/SAVE it lasts until the restart;
  QUEUE=1 puts it on the waiting list; SAVE=1 queues it and saves the whole
  list. With TMC Autotune on that motor, QUEUE/SAVE need AUTOTUNE_OFF=1.
* `MOTIONCAL_DRIVER_MOTOR STEPPER= MOTOR=<list name> | RESISTANCE= (ohm)
  INDUCTANCE= (H) HOLDING_TORQUE= (N*m) MAX_CURRENT= (A) STEPS=200|400
  [VOLTAGE=] [COOLSTEP=0|1] [SAVE=1]`: record the motor; always goes on the
  waiting list (QUEUE=1 is accepted and means the same).
* `[motioncal_driver <stepper>]` options (klippy_extras/motioncal_driver.py):
  `motor` (list name or `custom`; now optional), `resistance`, `inductance`,
  `holding_torque`, `max_current`, `steps_per_revolution`, `voltage`
  (default 24 V assumed; a TMC2240's own reading wins), `coolstep` (False).
  Documented in config/motioncal.cfg.
* Web: endpoint **`motioncal/driver_report`** (`stepper`: "" for all;
  `coolstep`: "", "0" or "1"; `hysteresis`: "" or "1"), web commands
  **`driver_set`** (now also takes HYSTERESIS) and
  **`driver_motor`**.

**Motor list**

None of my own. The picker calls the web command `driver_motor` (owned by `drivers`) with:

* a list motor: `STEPPER=<name> MOTOR=<list name> QUEUE=1`
* a typed-in motor: `STEPPER=<name> QUEUE=1` plus those of `RESISTANCE=` (ohm), `INDUCTANCE=` (H), `HOLDING_TORQUE=` (N·m), `MAX_CURRENT=` (A), `STEPS=` (200/400) that were filled in. Blank fields are left out. (I first used `STEPS_PER_REVOLUTION`; changed to `STEPS` to match what `drivers` registered.)

New web call `motioncal/motors`: no argument returns `{motors: [...], read_on, torque_units, inductance_units}`; with `custom: {resistance, inductance, inductance_unit, holding_torque, torque_unit, max_current, steps_per_rev}` it returns `{record, warnings}` or `{error}` (the check runs on the printer side, in `motors.custom()`, so the page and the module cannot disagree).

Python interface (`motioncal/motors.py`), unchanged from the stub: `names()`, `get(name)`, `custom(...) -> (record, warnings)`, `MotorError`. Added: `records()`, `check(record) -> warnings`, `torque_to_nm()`, `inductance_to_h()`, `web_list()`, `web(custom_values)`. `get()` ignores case, `-`, `_`, spaces and brackets, and returns a copy.

**StealthChop tuning**

* `MOTIONCAL_TUNE_STEALTHCHOP [STEPPER=a,b] [ROUNDS=3] [RPM=] [X= Y= Z=] [TAG=] CONFIRM=1`
  STEPPER: default every motor in StealthChop. ROUNDS 1-6. RPM: motor speed
  of the tuning move. Refuses before anything moves when no motor qualifies,
  naming the reason per motor. Records an ordinary run (tests `drivers`,
  `stealth`); the result is in results.json under `experimental.stealth`
  and as summary lines in the report.
* `MOTIONCAL_STEALTH_APPLY STEPPER= PWM_OFS= PWM_GRAD= [QUEUE=1|SAVE=1] [REQ=]`
  Sets the two starting values (SET_TMC_FIELD), then: nothing more (until
  restart), QUEUE=1 (waiting list, kind `stealth`, key `stealth:<stepper>`)
  or SAVE=1 (SAVE_CONFIG now). Read back after the restart by the existing
  cfg_last check.
* Web: commands `tune_stealthchop`, `stealth_apply`; endpoint
  `motioncal/stealth_info` (which motors can be tuned and why not the rest).
* No new printer.cfg options.

**Sensorless homing tuning**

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

# MotionCal 0.32.0

0.32.0: **themes.** The dashboard has three looks, chosen with the **Theme**
button in the header: **Bench instrument** (dark, charts behind glass; the
default), **Machined aluminum** (light, raised panels) and **Clean** (light,
flat). A theme changes looks only: every tab, dialog, chart and the camera
card work the same in all three. The choice is kept in the browser, so each
device remembers its own. The dashboard no longer follows the browser's
light/dark setting. Two fonts (Instrument Sans, JetBrains Mono) are now inside
the dashboard page, which grows it to about 350 kB; nothing is fetched from
outside. `test/web/run_all.py` runs the browser tests side by side, and
`--theme NAME` runs them in a given theme.

0.31.0: **save once, at the end.** Using a result (a shaper, driver chopper
values, max_accel) now sets it in the printer and puts it on a waiting list
shown at the top of every tab. **Save all and restart Klipper** writes the
whole list with one SAVE_CONFIG and one restart, and everything is read back
from the printer afterwards; **Put everything back** undoes the list. A Klipper
restart without saving loses what is on it, and MotionCal says so.

**Driver tuning, reworked.** One table per motor with the sensors as columns
(0.30 showed one table per sensor, which read like one table per motor). A
result is a clear win only when every sensor shows it. The card shows the
latest test of each motor, marks the row that is in the driver now, and the
dialog names the motor, applies to both motors by default, and lists the
speed thresholds that TMC autotune set and that switch off with it. Phase
correction is held back for a motor as soon as its driver settings change;
the page now says so.

**Experimental reports as tiles.** One tile per report with its latest result
in a line; a click opens that report alone.

**Start of the page.** The printer's status and the MotionCal service are now
asked for together. Before, a program on the service's port that accepted the
connection and never answered held the whole page at "no connection" for 3 s
on every load.

0.30.3: **input shaper analysis no longer takes minutes on a Pi with Kalico.**
Fitting Kalico's smooth shapers is slow, and every fit (each sensor, each axis)
recomputed the parts that depend only on the shaper. They are now computed
once per analysis and kept in `MotionCal/cache/` for the next ones (one file
per version of Klipper's fitting code; deleting it only costs time). The first
analysis after installing takes about half as long as before, later ones a
fraction. Results are identical to 0.23.0's on the same data.

0.30.2: **the bed map analysis is about 100 times faster.** It fitted every
shaper at every frequency to every point from scratch, recomputing each time
the parts that depend only on the shaper (its response curve, smoothing and
max_accel). With Kalico's smooth shapers a Pi 4 needed more than the 15
minutes the analysis is allowed, so it stopped with "analysis timed out".
Those parts are now computed once and reused; the results are identical. A bed
map that timed out keeps its raw data: analyse it again with
`MOTIONCAL_ANALYZE RUN=<run id>`.

0.30.1: **the service no longer clashes with Wobblescope.** 0.30.0 used port
7140, which Wobblescope's server also uses, so with both installed the
MotionCal service could not start and the live view stayed off. The service
now uses port 7150, moves on to the next free port if another program has
it, and records the port where the dashboard finds it. The installer now
waits a few seconds before saying the service is running. The ringing check
also pauses briefly after each input-shaper change, and the sidebar has a link
back to Mainsail (or Fluidd).

**Experimental results can now be used and saved.** A shaper from the ringing
check or the bed map, a driver tune, or max_accel from the limits test: each
has a Use… button to try it until the next restart or save it with
SAVE_CONFIG. Every save is read back from the printer after the restart.
Saving a driver tune for a motor that has TMC autotune set up can switch
autotune off for that motor: MotionCal comments out its `[autotune_tmc …]`
section (lines start with `#MotionCal-off#`) after a dated backup of that file
in `MotionCal/backups`, and saves the other driver fields autotune had set, so
only the tuned fields change.

0.30.0: **MotionCal splits in two, the dashboard gets a sidebar, a live view
and an Experimental tab.**

* **The MotionCal service.** The work that is not needed to move the
  printer now runs in its own process beside Klipper (a system service,
  port 7150, or the next free one): the run list and run data for the dashboard, comparisons,
  trends, the live view and the drawing of running tests. Klipper keeps the
  tests, the sensor capture, phase correction and driver settings, and only
  hands sensor batches to the service (the `motioncal/stream` endpoint on its
  API socket). In a simulation of a Klipper-like main loop, the dashboard
  reading a large run held the loop for up to 883 ms with the work in
  Klipper's process and 6 ms with it in the service. `install.sh` sets the
  service up (it asks for your password once, for sudo) and adds it to
  Moonraker's allowed services so it can be restarted from Mainsail or
  Fluidd. Without the service the dashboard still works, minus the live
  view and the test drawing. The service never moves the printer.
* **Navigation on the left**, as in Mainsail and Fluidd, with icons; across
  the top on narrow screens.
* **Live view** (Tools): live spectrum with peak hold, a one-minute
  spectrogram, excitation at one frequency (input shaping on or off) for
  hunting rattles, and belt pluck (the note of a plucked belt read from the
  sensor, with the tension worked out).
* **Test drawing**: while an input shaper or belt sweep runs, the overview
  draws its frequency profile as it is recorded.
* **Experimental tab**, with help on every card and option:
  * Ringing check (`MOTIONCAL_TEST_RINGING`): the input shaper measured with
    real stops, off and on, against the prediction; optional fine-tune of the
    frequency.
  * Bed map (`MOTIONCAL_TEST_BEDMAP`): the shaper test at 5 or 9 points and
    the shaper that keeps the worst point lowest.
  * Driver tuning (`MOTIONCAL_TUNE_DRIVER`): chopper settings tried in
    interleaved rounds and ranked by the motor's own vibration; your settings
    are restored, nothing is saved.
  * Speed and acceleration limits (`MOTIONCAL_TEST_LIMITS`): acceleration
    raised until steps are lost, found by homing again after every stage.
  * Cross-axis coupling (from the input shaper recordings, with the sensor's
    tilt from gravity) and where the vibration comes from (from the
    vibrations recordings, by the spacing along the belt at which it repeats):
    no extra test.
  * Trends over time, and tagged runs (`TAG=hot`, `TAG=cold`) for a warm
    printer against a cold one. Every run now records the temperatures.
* **Printer types.** Bed-slingers: an input shaper test of Y uses
  `[resonance_tester] accel_chip_y` (and X `accel_chip_x`) when set. Delta
  and other printers without separate X and Y axes are refused with a clear
  message (0.23.0 crashed Klipper on a delta). A cartesian printer's skipped
  belt test now says so in the console.
* The help no longer refers to other tools; credits stay in this README.

# MotionCal 0.23.0

0.23.0: **Help everywhere, belt tests made like for like, and fewer pauses.**

* **Help on every tab, card and option.** Each tab has an "About this tab"
  button, every card and section heading an ⓘ, and every option in every
  test dialog its own ⓘ, plus "About this test" at the top of each dialog.
  The texts say what is measured, how to read it and what to do about it,
  written for someone new to this. Open panels stay open while the
  dashboard refreshes. The Phase tab's "What am I looking at?" became its
  "About this tab".
* **Troubleshooting notes in the results.** Input shaper and belt results
  get a "Worth checking" box where a rule of thumb applies: a damping ratio
  above 0.06 (0.03-0.06 is usual on a Voron-style CoreXY), a peak level far
  outside what an accelerometer normally reports (suspect the sensor or its
  mount), a peak in 115-135 Hz (often the toolhead), humps below 25 Hz
  (binding, or the printer rocking on its table). They are hints, not
  verdicts. These and the help texts draw on the experience Reth collected
  in Resonance-Stuff, told in MotionCal's own words.
* **The belt test defaults to Sweep at the centre of travel**, like
  Wobblescope, instead of the input shaper test's mode at the shaper's probe
  point. Sweep moves the toolhead slowly while it shakes, so the result no
  longer depends on where the motors happen to stand. New config option
  `belt_mode` (sweep or pulse) and dashboard fields for the mode and the
  test point. Pulse stays available for fault hunting. The belt report
  says when the "before" run was made another way.
* **Recordings are cut to the sweep before analysis**, as Wobblescope
  does. The few seconds of the toolhead moving into place used to spread
  into the spectrum and could shift a peak; with the cut, MotionCal
  reproduces Wobblescope's belt screens exactly from the same recordings
  (similarity, level difference and peak pairs).
* **No percentage in the belt health messages.** The rating and the shape
  similarity are what is shown; the score itself appears only in "How the
  score comes about".
* **Belt tension calculator** at the bottom of the Belts tab: plucked note
  and span length to tension, or the note to aim for (6 mm and 9 mm GT2, or
  your own belt's weight per metre).
* **Shorter pauses after a sweep.** Turning a recording into numbers was
  one long step that kept Klipper's main loop waiting for up to 1.25 s
  after a 400 000-sample recording (after motion, so harmless, but it
  produced a warning). It is now done in pieces. The main-loop warning is
  given only for a hold while the toolhead was moving, which is when it
  can cause "Timer too close".

0.22.1: **MotionCal could shut the printer down ("Timer too close").** It
did, three times in half an hour on a CoreXY printer running Kalico on 2026-12-20:

| Time | Running | What held Klipper's main loop |
|---|---|---|
| 18:42 | belt sweep, 33 s in | the dashboard asked for the run list; shutdown 0.49 s later |
| 18:44 | belt sweep, 6 s in | the run list, then three runs' data; shutdown about 1 s later |
| 18:5x | phase calibration, between the two motors | 12.9 s of table building and saving, then the next pass |

Klipper runs step generation, the clock synchronisation with each board and
every web request on one loop, and Kalico prepares steps only 0.45-0.7 s
ahead (`BGFLUSH_SG_LOW_TIME`, `BGFLUSH_SG_HIGH_TIME`). MotionCal did slow
work on that loop: the run list read every stored run's whole results file
at each request (slower with every run kept), and recordings, tables,
reports and zips were written there too (5-19 s after every sweep on a Pi 4,
while the console said "Klipper stays responsive"). In all three shutdowns
the board's clock estimate was healthy, unlike the shutdowns this printer
had before MotionCal.

What changed:

* **The dashboard fetches a run's files itself**, through Moonraker's file
  server, so opening a run no longer involves Klipper at all. Klipper is
  asked only where the files cannot be fetched (data folder outside the
  config folder), and then a run larger than 300 kB is refused while the
  printer is printing or a test is moving it.
* **The run list** reads a run's files once and again only when they change,
  in a worker thread. One odd run folder no longer hides the rest.
* **Saving and computing moved off the loop** (`offload`): turning samples
  into arrays, writing recordings, building phase tables, each pass's
  analysis, reports, zips and comparisons run in a worker thread while the
  loop keeps going. Stepper positions, which are Klipper's own data, are
  read on the loop a few thousand at a time.
* **Before every sweep and pass MotionCal lets the loop catch up**
  (`settle`), so nothing held up earlier lands on the first move.
* **Every run now measures the loop** (`main_loop` in the run's meta.json
  and a line in klippy.log): the longest hold, how many were over 0.1 s, and
  for the longest ones what MotionCal was doing and where the main thread
  was. A hold of 0.25 s or more is a warning in the run and the report.
  This is the check that could not be made before: batch mode has no
  running loop to hold up.

What this does not cover: a worker thread does not free the loop from work
that the interpreter does in one go (turning one large file into data), so
such steps are kept small or kept away from motion, not made harmless. The
run measurement is there to show any that were missed. Checked with
Klipper's and Kalico's own reactors (`tests/test_main_loop.py`): reading 60
runs of 2 MB each, which takes over a second on the spot, holds the loop
under 0.15 s; the same for saving a 2.4-million-sample recording.

0.22.0: **the belt test.** On 2026-12-20 MotionCal and Wobblescope gave
different ratings for recordings that looked alike, and six Wobblescope runs
on one printer within two hours scored 47, 0, 96, 0, 97 and 97. Four things
came out of that.

* **Scoring now follows Wobblescope's rules in the two places it had drifted
  from them.** 0.21.3 looked for peaks only inside the swept range, so a peak
  near the top of the sweep (its far slope cut away) was missed, and with it
  the third peak pair that scales the score by 2/3. It also started its 10 Hz
  level windows at the first measured bin and dropped the last one, where
  Wobblescope counts from the sweep's first frequency (5-15, 15-25 ...).
  Peaks are now found on the whole curve up to 200 Hz and then kept if inside
  the sweep; both curves are laid on a common axis of 500 points; the windows
  start at the sweep's first frequency. On thirteen real recordings from two
  printers the figures match what Wobblescope's rules give (similarity,
  pairs, level run, score and rating; `tests/test_belt_rules.py`). The one
  recording also read off Wobblescope's own screen agrees: 96.0 against
  96.1 % similarity, belt A 2.5x against 2.6x at 105-135 Hz, Acceptable.
  Examples of what changes: the Kalico printer, 20 Dec 00:17, Beacon was Acceptable (54)
  and is Potential issue (43); Mercury, 19 Dec 19:07, Beacon was Excellent
  (96) and is Good (60). Earlier runs keep their old figures until
  `MOTIONCAL_ANALYZE RUN=<id>`; the Belts tab says which rules a run used.
* **Each belt is swept twice (A, B, A, B), and runs that disagree get no
  rating.** On the Kalico printer the +X+Y sweep has two states above 95 Hz: in two
  of six runs a sideways vibration three times as strong set in, with nothing
  changed between runs (two of them back to back). Runs in the same state
  match each other 97.6 to 100 %; runs in different states 82 to 85 %. A
  single run is then right or wrong by chance, and a mean of the two would
  mean nothing. So: each belt's runs are compared with each other; at 93 % or
  more the rating comes from the belts' mean curves, and below that the
  result is **Runs disagree**, with the belt, the frequency range, both runs
  drawn, and the advice to look for a loose part. The threshold sits in the
  gap seen on one printer; it is a first value, not a studied one.
  `BELT_REPEATS=1|2|3` on `MOTIONCAL_TEST_BELTS` and `MOTIONCAL_COLLECT`,
  `belt_repeats:` in `[motioncal]`, "Runs of each belt" in the dialog. The
  test now takes about 9 minutes; `BELT_REPEATS=1` is the old test.
* **Several sensors are shown side by side.** On the same sweeps an ADXL345
  and a Beacon gave 74 and 97, and on other runs ratings a band apart. Each
  sensor colours the curve through where and how it is mounted. The report
  and the Belts tab now start with one table of all sensors and say when
  they land in different rating bands (read the result as borderline) or
  when only one of them sees the runs disagree (look at that sensor's mount).
* **The score's arithmetic is shown**, for the result and for each run:
  "92.8 % similarity x 0.70 (level difference) x 2/3 (3 peak pairs) = 43".
  One peak more or less can move a score by 30 points; this shows when it did.

Also in 0.22.0:

* A sweep shorter than about 90 s could be reported as "held back" on a
  Klipper that does not keep a record of planned moves (seen in Kalico's
  batch mode: 20.09 s for a planned 20.00 s). That check now allows the
  clock's start-up gap whatever the sweep's length.
* **For comparing with Wobblescope on Kalico.** Kalico's own
  `TEST_RESONANCES` (which Wobblescope calls) sets both per-axis limits of
  `limited_corexy` to the sweep's top acceleration. That is right along X or
  Y, but a 45 degree move gets only 1/sqrt(2) of two equal limits, so a belt
  sweep asking for 5-135 Hz at 75 mm/s^2 per Hz slows down from about 95 Hz
  and ends near 113 Hz, whatever `max_x_accel` and `max_y_accel` say
  (measured on the Kalico printer: 112.4 Hz, with the Y limit at 10000 and at
  20000). MotionCal lifts the limits by 1.5x and reaches 135 Hz. Curves from
  the two tools therefore differ above about 95 Hz on such a printer; plain
  `corexy` and stock Klipper are not affected.

# MotionCal 0.21.3

0.21.3: the first calibration on a printer with the one-value rule for the
1st harmonic (the Kalico printer, Beacon, 2026-12-19 23:26) showed a mistake in it.

* **The fallback is gone.** 0.21.0 to 0.21.2 kept the per-speed table for a
  motor whose readings "agree on no single value". On the Kalico printer that refused
  the one value for X forward, where two of seven readings pointed the other
  way, and the per-speed table then held one of those two below 28.8 mm/s:
  the 1st harmonic there tripled (0.99 to 2.67 µm at 24 mm/s). Readings that
  disagree are exactly the case the median is for. On the three series where
  the one value was used in that run it did what was predicted (at 24 mm/s:
  Y 1.35 to 0.50 µm forward, 0.80 to 0.23 µm reverse; X reverse 0.75 to
  0.22 µm), and the value the median gives for X forward, 4.2 mrad at −54°,
  is what the verification says was right (5.2 to 5.7 mrad at −57 to −64°).
* **`MOTIONCAL_PHASE ACTION=REBUILD [STEPPER=]`** builds a motor's table
  again from the stored readings of the calibration it came from, by the
  rules of the installed version. No motion and no measuring: after an update
  that changes how tables are built there is no need to calibrate again. The
  table it replaces is kept as the previous one (`ACTION=RESTORE`).

# MotionCal 0.21.2

0.21.2: **after a Klipper restart the stored phase tables could fail to come
on, with nothing on the dashboard to say so.** Seen on a CoreXY printer with Kalico on
2026-12-19 at both restarts after a calibration; a test print then ran
without phase correction. The log had `motioncal: phase autostart failed ...
Internal error - reactor pause disabled`.

* **Cause.** Switching a table on first waits for the toolhead to be at rest.
  MotionCal did that inside the handler of Klipper's `klippy:ready` event,
  where Klipper and Kalico forbid any waiting. The wait is skipped when
  nothing has started the toolhead's clock yet, which is why it had worked
  until then; once something else at start-up starts that clock first, the
  switch-on is refused. Klipper's batch mode never waits, so no batch test
  could show it.
* **Fix.** When the switch-on is refused during start-up it is done right
  after it, where waiting is allowed. Tested with Klipper's own reactor and
  with Kalico's, with waiting forbidden the way they forbid it: the old way
  fails with the message from the log, the new way switches the tables on.
* **A switch-on that fails is now shown**: a red line in the dashboard's Phase
  correction box, the banner at the top, and a console message, each with the
  reason and saying that the motors run without phase correction.
* **It is tried again at the first homing** (`G28`), unless the motor was
  switched off by hand in between.
* Start-up no longer writes a `sweep_defaults failed` traceback to klippy.log
  each time an open dashboard asks for status before the configuration has
  been read.

# MotionCal 0.21.1

0.21.1: **every resonance sweep on the Kalico printer was reported as "ran slow"**,
with a warning that peaks at the top of the range may be artifacts. They were
not slow. The check added in 0.6.18 compared the planned duration with the
toolhead's clock, read before the first move; on a real printer that clock is
older than the first move by the time Klipper takes to start moving, 0.06 s
there, three times the allowance. The recordings of those four sweeps show the
drive frequency on plan to 0.1 Hz from 25 Hz to 134.5 Hz. (Klipper's batch
mode has no real time, so the tests never saw the gap.)

* The check now reads back the accelerations Klipper really planned in the
  last four seconds of the sweep, where the sweep asks for its highest, and
  warns only when one is clearly under what was asked (below 97 %). The
  warning names both figures. Tested by capping the acceleration at the value
  of the per-axis limit that the check was written for (9428 against 9825
  mm/s²): it fires.
* Where that record cannot be read, the total time is used as before, timed
  from a clock fixed by a short dwell before the first move, with an
  allowance of 0.1 % of the sweep.
* Reports of runs made with 0.6.18 to 0.21.0 no longer show the warning when
  the sweep was over by no more than that clock gap can explain (0.13 s).

# MotionCal 0.21.0

0.21.0: a review of the code and the mathematics against four verification
recordings from two printers (a ZeroG Mercury One.1 on Klipper and a CoreXY
printer with Kalico, each with an ADXL345 and a Beacon), and the changes that
came out of it.

* **The 1st harmonic is stored as one value per direction.** Up to 0.20.1
  every harmonic had one table point per calibrated speed, and below the
  slowest measurable speed the first point was held. On the Kalico printer that first
  point (28.8 mm/s, next to a resonance) read two to three times too large,
  and holding it made the 1st harmonic *worse* at low speed (1.2 to 2.1 µm at
  24 mm/s). The recordings were replayed against other ways of building the
  table: one value per direction (the geometric median of all accepted
  readings) left 0.41 µm RMS of 1st harmonic, the per-speed table 0.62 µm, no
  correction 1.06 µm, and the single value was as good or better on each of
  the four recordings. This agrees with where the 1st harmonic comes from: a
  steady offset between the two coil currents, which does not depend on
  speed. The same replay for the 2nd and 4th harmonic favours the per-speed
  table clearly (0.29 against 0.63 µm, 0.18 against 0.80 µm), so those are
  unchanged. If a motor's readings agree on no single value, the per-speed
  table is kept for it. The report lists the stored value and what the run's
  own readings predict it leaves. *Predicted from recordings; the first
  calibration on each printer with this version is the real test.*
* **A phase test asks which sensor to use**, and a verification with nothing
  chosen uses the sensor its table was calibrated with. Before, the phase
  buttons sent every ticked sensor and the test silently used the first.
  Tables now record their sensor; the console says which one a test records
  and why; `PHASE_CHIP=` sets it inside `MOTIONCAL_COLLECT PHASE=1`.
* **Phase test options are in the tests' own start dialogs** (sensor,
  harmonics, top speed for a calibration; sensor and repeats for a
  verification). The Settings tab is gone; where the page is installed is
  behind the version label.
* **Verification marks speeds at the noise floor.** Where the motor harmonics
  with the correction off and on are both within twice the measurement's own
  noise, the difference says nothing: such a speed shows "at the noise
  floor", gets no percentage, and is not named the weakest speed. A harmonic
  that is clearly worse with the correction on (clear of the noise) is now
  listed in the report.
* **Sensors with a space in their name** (`[adxl345 hotend]`, `[lis2dw bed]`)
  could not be chosen on the dashboard: the name was refused as a parameter.
  They are accepted and quoted in the command.
* **Accelerometers Klipper has loaded under a section name MotionCal does not
  know** are found from the running printer (anything that records the way
  Klipper's accelerometers do).
* **Axes map card** under Latest results: correct, or the `axes_map` line to
  set.
* **Link monitor**: says when its figures will appear instead of showing
  nothing before the first calibration.
* **Start ramp** sized for the printer's configured `max_accel`, not for a
  limit a test or `M204` had lowered at the moment a table was loaded.
* **Run ids** given to `MOTIONCAL_ANALYZE`, `MOTIONCAL_COMPARE` and the web
  interface must be run ids (a time stamp); `..` passed the old check, though
  it led to no file.
* Checked and left alone: the damping ratio read from the peak width is 3 to
  5 % high from the spectrum's resolution at the dampings measured on both
  printers (0.04 to 0.06), too little to change a shaper choice; the lock-in
  references the motor's real step positions, which include the correction
  itself, and the resulting mixing between harmonics vanishes at the solution
  the calibration converges on; Klipper master (9ef7a5b) and Kalico
  bleeding-edge-v2 (fb4e09b) and main (d13618c) still have every interface
  MotionCal uses.

0.20.1: one fault of the rename in 0.20.0. The C helper's source had been
renamed to test `MC_HAS_SC`, but the build still passed `-DML_HAS_SC`, so on
Kalico (whose `stepper_kinematics` has an `sc` member) the line that hands
that member on to MotionCal's wrapper was left out. Kalico's bleeding edge
(fb4e09b, checked in its source and in batch mode) generates steps without
reading that member, so nothing went wrong there; a Kalico version that does
read it would have been affected. Fixed, with a test that every define passed
to the compiler is one the source tests, and one that no identifier still
carries the old prefix. Seen in the start-up log of the first real install.

0.20.0: **MotionLab is now MotionCal.** Same plugin, same code, new name
(the version number continues above a separate, earlier plugin of the same
name that ended at 0.19).

What changed for someone who had MotionLab installed:

| | before | now |
|---|---|---|
| printer.cfg section | `[motionlab]` | `[motioncal]` |
| commands | `MOTIONLAB_...` | `MOTIONCAL_...` |
| dashboard | `/motionlab/` | `/motioncal/` |
| data folder | `config/MotionLab` | `config/MotionCal` |
| folder to unzip to | `~/MotionLab` | `~/MotionCal` |

Updating from MotionLab takes three steps: unzip, run `./install.sh` (it
removes the old plugin links and prints the one command that renames the
section in printer.cfg, with a backup), restart Klipper. At that start the
data folder is renamed, so run history, phase tables, settings and reports
all come along; the dashboard moves to its new address and the old page is
removed; the Mainsail menu entry is updated in place, keeping its position.
Nothing is deleted. A `data_dir` set in printer.cfg is left as configured.
Tested: the carry-over on a copy of a real 0.6.20 installation in batch
mode, and the install script on a pretend home folder.

Also in 0.20.0: MotionCal no longer treats a `[motioncal]` section as
another plugin's (it is its own now).

New logo with the new name: one vibration ringing down to rest (the picture
of what the plugin does), in the dashboard corner, the browser tab and the
Mainsail menu. The M-shaped mark of 0.6.20 is replaced wherever MotionCal put
it; an icon you chose yourself is kept.

0.6.20: four faults found by an outside review of 0.6.19 (each checked
against the code and reproduced before it was changed), a logo, MotionCal's
own colours, and a provenance check that covers every language.

* **A phase table can no longer go missing in a power cut (ML-007).** A save
  moved the table in use aside before the new one was written; a failure in
  between left the motor without one, and an empty or half-written file
  stopped phase correction for both motors at the next start. A new table is
  now written beside the old one, forced to disk and read back, and takes
  its place in one rename; "Restore previous" works the same way; a start
  after an interruption finishes or discards what was left. If a table still
  cannot be read, that motor falls back to its previous one, the other motor
  is not affected, and the dashboard says so. Tested by failing every disk
  operation of a save and of a restore in turn (7 points each): what a
  restart loads is always a complete table, the old or the new one.
* **"Everything" reports what calibration really did to each motor
  (ML-008).** When a calibration accepts no point it keeps the stored table.
  The sequence then spoke of "the new phase correction" and, after a poor
  verification, advised restoring the previous tables, which would have put
  back an older table still. Each motor is now tracked as: new table, table
  kept, or no table. Restore is offered only where this run installed a
  table and an earlier one exists; a verification that could not measure is
  called inconclusive, not failed; one motor without a table no longer stops
  the other's verification.
* **No command is sent for a printer whose state is not known (ML-005).**
  After a test was confirmed, its options were saved before the command was
  sent; if the connection was lost in that moment the command still went
  out. The page now looks again at the last moment (connection, Klipper
  ready, not printing, not busy, still homed) and says "Not started" if
  anything changed. The reviewer's scenario is in `test/web/reliability.py`.
* **Sensor check tells a connected sensor from a reliable one (ML-006).**
  It accepted data with values that are not numbers, time stamps running
  backwards, and 50 ms of a 1.5 s recording. Those now fail the check with
  the reason. Lost samples are looked for in two ways: the driver's own
  error and overflow counters where it reports them (the ADXL345 does), and
  steps in the time stamps. A few missing samples are stated but not treated
  as a fault: recordings from two real Beacon probes show about one dropped
  sample in 30,000, which does not disturb a measurement; more than 1 in
  1,000, or any counted error, is reported as losing data. "Trustworthy up
  to" is now "sampling allows up to", since the sample rate says nothing
  about the mount.
* **Gravity reading, in proportion.** 5 to 25 % off (seen: a Beacon reading
  11 % high) is now a note that says what it does and does not affect; only
  a reading that is plainly wrong is a warning.
* **Logo.** An M whose last stroke rings down to rest: in the dashboard's
  top right corner, as the browser tab's icon, and as the Mainsail menu icon
  (`web/logo.svg` is the same mark). A menu entry made by an earlier build
  gets the new icon; one whose icon you changed is left alone.
* **MotionCal's own colours.** The charts used a general-purpose default
  palette, which klipper-phase-correction's dashboard also uses. The palette
  is now MotionCal's, built around the logo's blue; all five chart colours
  pass the colour-vision-deficiency, lightness and contrast checks in light
  and dark mode, and every text colour has at least 4.5:1 contrast.
* **Provenance.** `tools/similarity_scan.py` skipped Rust, TSX, HTML and
  CSS, so it compared almost nothing of Wobblescope; it now reads every
  language either project uses and adds a pass for shared colour values and
  quoted text, the one check that works across languages. `NOTICE.md` (new)
  gives the result against both projects' current source: no identical
  runs, no shared colours, and the few shared strings are Klipper's own or
  deliberate (listed there). One dashboard label that matched Wobblescope's
  wording was reworded.
* The first calibration noted under 0.5.1 was on a ZeroG Mercury One.1, not
  a Voron 2.4.

0.6.19: two things from the first use of 0.6.18 on a printer.

* **Sensor check answers the question it is named for.** The button ran the
  old check, which moves the toolhead and looked like a second axes map, and
  its findings were only in the run report. It now listens to every
  accelerometer for 1.5 s with the printer still (no homing, no dialog) and
  says, on a Sensors card on the Overview and in the console: connected or
  not (and why not), the measured sample rate, the frequency its data can be
  trusted to (0.375 x the rate, the rule the analysis uses), whether that
  covers the sweep range of the shaper and belt tests, up to which motor
  speed each phase harmonic can be measured, whether data was lost, noise
  and the gravity reading. The check with movement is still part of
  "Everything" and is `MOTIONCAL_ACCEL_CHECK` in the console. Run in batch
  mode on mainline and Kalico (a working sensor, a missing one); the card
  was tested in the browser.
* **A save no longer leaves two frequencies for one axis in printer.cfg.**
  Kalico keeps the frequency of a smooth shaper under `smoother_freq_*` and
  of the others under `shaper_freq_*`; SAVE_CONFIG cannot delete a line, so
  after saving one kind and then the other the file held both (seen:
  `shaper_type_y = smooth_mzv`, `shaper_freq_y = 58.6`, `smoother_freq_y =
  43.0`). Kalico used the right one, but the file read as 58.6 Hz. Both
  lines are now written with the same value whenever both exist or a smooth
  type is saved. Mainline Klipper never gets a `smoother_freq_*` line.
  0.6.18's save itself was confirmed on the Kalico test printer: the row
  clicked, the green box, printer.cfg and the read-back after the restart
  agreed.

0.6.18: the input shaper save was rewritten, and five fixes found on a
second test printer (Kalico bleeding edge, limited_corexy, USB).

* **Input shaper save, rewritten.** On two printers the save stored a row
  other than the one picked (0.6.14: 3HUMP_EI 103.8 Hz picked for Y, MZV
  63.8 Hz saved). The cause was never reproduced, so the routine was rebuilt
  to remove every place it could come from and to prove its result:
  - The dialog has no dropdowns and is not a form. Each axis is a list of
    rows; a click picks one. The choice lives in the page's own data, not in
    a control that a scroll wheel or a key press can change.
  - A green box states in words exactly what will be sent. The command is
    built from the same data, at the moment the button is pressed.
  - An open dialog is never rebuilt (before, a second open reset the lists).
  - Klipper writes the request down before acting (`shaper_last.json` in the
    data folder, and a line in klippy.log), sets the shaper, **reads it back**,
    and hands it to SAVE_CONFIG only if the printer reports what was asked.
  - After the restart MotionCal compares what the printer loaded from
    printer.cfg with the request. The dashboard then says "Saved and
    confirmed" with the printer's own values, or "NOT saved as asked" with
    the difference. It also checks that what Klipper received is what the
    page sent. "Saved" is never shown on the strength of a command being sent.
  - A SAVE_CONFIG that refuses (the setting lives in an included file) used to
    show only in the console; it is now reported in the dashboard.
  Checked in the browser against the mock printer: every row of an axis, one
  by one (words in the box = command sent = printer's record); wheel, stray
  keys, status polls and re-open attempts leave the choice alone; a printer
  that comes back with another setting, and one whose SAVE_CONFIG refuses,
  are both reported. Checked in batch mode on mainline Klipper and Kalico
  bleeding edge: apply, save, the restart check, a mismatch, and the
  included-file refusal.
* **The Overview's Input shaper card shows what is in use.** It showed the
  last test's recommendation and the setting stored with that run. It now
  leads with the live setting read from the printer on every status answer
  (so it is right after a change and after a reload), and says so when
  printer.cfg holds something else (a setting in use only until the next
  restart). On the Input shaper tab, "Current setting" is renamed "Setting
  when this was measured", and an "In use now" row is added.
* **Sweeps on limited_corexy / limited_cartesian.** These Kalico kinematics
  keep an acceleration limit per axis that SET_VELOCITY_LIMIT does not
  touch. A sweep that needed more was silently slowed: on the test printer
  (limits 20000/10000) a belt test at 75 mm/s^2 per Hz was held to 9428
  mm/s^2, ran on schedule to 125.6 Hz, never passed 130 of 135 Hz, and the
  time it lingered there showed as a false peak near 128 Hz on both belts
  (health 40 instead of 65). The per-axis limits are now lifted for the
  sweep and put back afterwards, as Kalico's own resonance test does.
  Reproduced and fixed in batch mode on Kalico (130.14 s against 130.00 s
  planned before; on time after).
* **A sweep that runs slow is reported.** The executed time of every sweep is
  compared with the plan; when the printer held acceleration back for any
  reason, the test says so and the result carries a warning that the top of
  the range was not swept as planned.
* **"Connection lost" flashing at the start of a test.** One failed status
  answer was shown as a lost connection. It is now asked again at once and
  "lost" is shown only after 2 s without an answer (the controls keep their
  own 6 s limit). Klipper's status answer can no longer fail as a whole
  because one part of it failed. The cause of the failed answer on the test
  printer is not known.
* **Sensor check button** is back on the Overview (see 0.6.19 for what it
  does now).
* The link fix described under 0.6.17 is in this build; 0.6.17 was never
  installed.

0.6.17: the link type was never read. The link guard judges backlog against
what the link to the main board carries, and reads the port, baud rate and
CAN interface from the MCU. It looked for them on the MCU object; Klipper
and Kalico keep them on the MCU's connection helper. Finding nothing, it fell
back to 25 kB/s for every printer and labelled the link "host". On the first
test printer (UART at 250000 baud) the fallback happened to equal the truth,
which hid the fault; on a USB printer the guard was working with a twentieth
of the real capacity and could switch phase correction to stock step
compression for no reason. Now read from the connection helper: checked in
batch mode against the real MCU object of mainline Klipper (UART 250000 and
500000) and Kalico bleeding edge (USB). The type is logged at start-up
("motioncal: link to mcu taken as USB, about 500 kB/s"), and the dashboard
line says the figure is read from how the board is connected, not measured.
The earlier test stand-in had the attributes in the wrong place, which is
why the tests passed.

0.6.16: one compatibility fix and four fixes from an outside review of
0.6.15 (source inspection and browser testing; each was checked against the
code and reproduced before it was changed).

* **A stopped "Everything" run could report "finished".** A Stop during the
  last stage (input shaper, belts, vibrations, motor survey) was noted by
  that stage, but the sequence as a whole kept its default result. The
  stages now tell the sequence whether they were cut short, and the result
  says which stage it stopped in, what was completed before that, and
  whether this run's new phase tables are in use and verified. A Stop
  pressed only while the final analysis runs still reports "finished":
  every measurement was made.
* **After the connection to the printer was lost the dashboard kept showing
  the last state and left its controls on.** It now shows "Connection lost"
  with the time it last heard from the printer, and switches off test
  starts, homing, phase switches, table restore and shaper apply/save until
  the printer answers again. A status request that hangs counts as lost
  after 6 s; an older answer that arrives after a newer one is ignored; a
  start dialog confirmed after the loss sends nothing. Emergency stop and
  the History stay available. This was a display fault: Klipper's own
  refusals were always in place.
* **Unsaved edits on the Settings tab were lost** when the system theme
  changed (and when a run finished or the tab was left and reopened). A form
  with edits in it is no longer rebuilt; it shows "Not saved yet" and has a
  Discard button.
* **A failed camera showed its error text over the browser's broken-picture
  mark.** The camera area now shows either the picture or one message. A
  picture that failed, or an old one after the camera stopped answering, is
  hidden.

Also in 0.6.16: Kalico's `limited_corexy` kinematics is treated as CoreXY. With
`kinematics: limited_corexy` in `[printer]`, 0.6.15 skipped the belt test
("CoreXY only") and analysed vibrations as if the motors drove X and Y
directly. Both went by the exact name "corexy". Phase correction and the
motor survey were not affected: they work out each motor's direction from
the kinematics itself. Checked in the Kalico bleeding-edge simulator set up
like the second test printer (limited_corexy, TMC2240 on X and Y,
high-precision stepping): the full Everything run finishes with belts and
per-belt vibration profiles, and phase verification reads -98 %. Mainline
results on a real run are unchanged from 0.6.14.

0.6.15: the input shaper analysis works on Kalico as well as mainline
Klipper. Nothing that moves the printer changed.

MotionCal takes its shaper numbers from the shaper code of the Klipper that
is installed, so the result matches what SHAPER_CALIBRATE gives there. That
code has a different interface on Kalico, and on Kalico the analysis stopped
with "calc_freq_response() takes 2 positional arguments but 3 were given".
The calls now go through one adapter that reads the interface off the
installed functions (not off a name or version) and handles three shapes:

| Installed | Fitted | Checked |
|---|---|---|
| Mainline Klipper (9ef7a5b, 2026-11-21) | zv, mzv, ei, 2hump_ei, 3hump_ei | results on a real run identical to 0.6.14; batch Everything run |
| Kalico main (d13618c, 2026-12-05) | the same five, by Kalico's code | real run analysed; batch Everything run |
| Kalico bleeding-edge-v2 (fb4e09b, 2026-11-09) | the five plus the six smooth shapers | real run analysed; batch Everything run; apply and save of a smooth shaper |

* On Kalico's bleeding edge the smooth shapers are fitted, listed as choices
  and can be applied and saved. A smooth shaper's frequency is saved as
  `smoother_freq_x/y`, the name that takes precedence for that type (as
  Kalico's own save does); on mainline a smooth type is refused with a
  message.
* Kalico estimates remaining vibration differently from mainline, so its
  percentages are not comparable with a run analysed on mainline. The Input
  shaper tab says which code did the fit.
* The belt comparison used Klipper's spectrum code through the same call. On
  Kalico it was silently falling back to MotionCal's own spectrum; it now
  uses Kalico's.
* Phase correction on Kalico: checked in batch mode, with
  standard stepping and with `high_precision_step_compress`. All 208000
  steps match and the correction is in the step stream (timing error 1.2 to
  1.3 us typical with standard stepping, 0.1 to 0.6 us with high precision).
* If a future Klipper changes this interface again, the analysis says which
  input it does not know instead of failing with a Python error.

0.6.14: dashboard only; nothing that moves the printer changed.

* **History: "View" showed a blank white panel.** View pointed a frame at
  the report file. Moonraker sends files under `/server/files/` as
  downloads, and a browser will not show a download inside a frame. The page
  now fetches the report like its other data and hands the text to the
  frame. Reproduced and checked against a test server that sends reports as
  downloads; the header Moonraker sends was not read off the test printer.
* **Motor survey card in "Latest results".** Each motor's largest vibration
  and the speed it occurs at, up to what speed its pattern is measurable,
  and a warning if it drifted during the test. "View report" opens that
  run's report in History.

0.6.13: four changes.

* **Stock step timing during homing, Z tilt and bed mesh.** These make the
  fastest travel moves on the printer and print nothing, so fine step timing
  gains nothing there, and with it they are the heaviest traffic an MCU link
  sees (a Z tilt reached 0.23 s of backlog against the 0.25 s limit on a
  250000 baud UART). A link guard trip there would leave the print that
  follows on stock step compression, because the guard does not switch back
  during a print. `G28`, `Z_TILT_ADJUST`, `QUAD_GANTRY_LEVEL` and
  `BED_MESH_CALIBRATE` (those that exist on the printer) now run on
  Klipper's stock step timing and fine timing comes back when they end, also
  when they fail. The list is `phase_stock_timing_commands` in `[motioncal]`;
  an empty value switches this off. The correction itself is untouched: in
  the batch simulation every step has the same position and the same time
  as in 0.6.12, apart from the whole run starting 1.15 ms later.
* **Phase verification lost passes near 92 mm/s with correction on.** The
  steady-speed part of a pass is found by checking that the commanded motor
  speed stays within 2 % of the target, averaged over a short window. With
  correction on the commanded speed wobbles on purpose, and the window
  (10 ms flat above 80 mm/s) was not a whole number of electrical periods,
  so up to 2.3 % of wobble came through at 92 mm/s and the pass was thrown
  away: the 92 mm/s row was missing or built on one stroke. The window is
  now a whole number of periods. On run 20261218-205531 all six strokes at
  92 mm/s return (-92 % stepper_x, -89 % stepper_y) and the other speeds do
  not change. Calibration uses the same check, so it could lose a trial pass
  the same way (one point in run 20261218-203659 reads "not measured" with a
  clean fit). Runs already stored keep the figures they were saved with.
* **Overview shows phase calibrations.** "Latest results" has a Phase
  calibration card (which run, and up to what speed each harmonic is
  corrected). The Phase verification card is marked "Out of date" when the
  tables were recalibrated after it was measured. The Phase correction card
  names the calibration each motor's table comes from.
* **Phase correction tab redrawn** around three questions. 1, Is it working:
  per motor, the share of the motor's vibration removed at each speed (bars,
  with the likely range over the repeats) and how much the motor shakes the
  toolhead without and with correction; an earlier verification can be laid
  beside it. 2, At which speeds is it applied: one bar per harmonic showing
  where the table is at full strength and where it fades. 3, What did
  calibration find: a grid of every harmonic at every speed, kept or not and
  why. The per-harmonic figures, all-vibration chart, table values and raw
  numbers are still there, folded away. The HTML report files are unchanged.

0.6.12: the step-timing helper (`motioncal/native/mc_phase.c`) was rewritten
in its own structure; an earlier version followed klipper-phase-correction's
wrapper too closely. Its output is unchanged: the old and new helper give
identical shifts on 120,000 random cases and byte-identical step timing in
the batch simulation. Adds the Acknowledgements section and
`tools/similarity_scan.py`.

Link guard: it used to switch phase correction to stock step compression
when more than 1500 bytes waited for an MCU on two checks in a row. That
is ordinary burst traffic on a healthy link (a UART at 250000 baud clears
1500 bytes in 60 ms), so it tripped during normal prints. The backlog is now
judged in time, bytes waiting divided by what the link carries per second:
"behind" means more than 0.25 s of data waiting on three checks in a row
(6250 bytes on a 250000 baud UART; far more on USB or CAN). When it trips,
the message and the log say how many bytes, how many seconds and how fast
the link was sending. While printing with fine step timing the log gets a
line a minute with the send rate and the peak backlog, and the Overview
shows the same figures. If it still trips with these numbers, the link
really is too slow for fine step timing: use USB, a higher UART baud rate,
or a larger `phase_compression_error`.

0.6.11: the input shaper result is a list of choices, not one answer.
Klipper's own pick (lowest vibration by its scoring) is still shown first,
but it can be a shaper that only suits low accelerations. The list adds:

* **By acceleration**: the lowest-vibration shaper that still allows your
  `max_accel`, and others up and down a ladder of accelerations (slower
  ones only where they buy at least half a point of vibration);
* **By shaper type**: each type's best fit that allows your `max_accel`.

Click a row to see that shaper on the chart and in the printer.cfg snippet.
The save dialog offers the same choices and starts on Klipper's pick unless
that cannot run at your `max_accel`; then it starts on the best that can.
"max accel" is the acceleration up to which Klipper's smoothing rule holds
for the shaper, not a hard limit.

0.6.10: resonance tests (input shaper, belts) run at Klipper's stock step
compression and put the phase correction's fine step timing back
afterwards. Before, a hard test (for example 100 mm/s² per Hz) could flood
the MCU link, and the correction then stayed at "stock step compression"
until Off/On or a restart. The link guard now also recovers by itself:
after 30 s of a clear link with nothing printing it goes back to fine
timing (at most three times per Klipper session). The Overview shows when
a motor is on coarse step timing. Also: a finished run now shows in its
tab by itself (the tabs go back to the newest run, and the run list is
re-read on every tab change), and the Home button works again when an
accelerometer is saved in the test options.

0.6.9: the belt test runs belt A (+X-Y) first and belt B second, the order
Wobblescope uses. Includes 0.6.8.

0.6.8: every test on the Overview opens a start dialog with its options,
laid out like Wobblescope's setup pages, and remembers them:

* **Axes map**: chips, test point, speed, acceleration, travel speed.
* **Belts** and **Input shaper** (now one button with an X/Y choice): chips,
  mode, test point, frequency range, Hz per second, acceleration per Hz,
  move speed, and for sweep the sweeping acceleration and period.
* **Vibrations**: chips, test point, size, acceleration, travel speed, start
  speed, end speed, speed step, angular resolution, phase off/on.
* **Everything** uses the same saved options.

An empty field uses MotionCal's default, shown in grey. New command
parameters: `X` `Y` `Z` `FREQ_START` `FREQ_END` `TRAVEL_SPEED` `AXES_SPEED`
`AXES_ACCEL` `VIB_MIN_SPEED` `VIB_SIZE`, and `AXIS=XY` for the shaper test.
The Belts tab shows a **cross-belt comparison** (belt A's power against
belt B's with the ideal line and the good zone) in place of the diagonal
view. Not included: several test points for the shaper, and the axes map's
mounting choice (MotionCal assumes the chip is on the toolhead).

0.6.7: the input shaper and belt tests run in **Pulse** or **Sweep** mode,
with adjustable numbers, as in Wobblescope and Klipper's `TEST_RESONANCES`:

* **Pulse**: the vibration alone, on the spot (what MotionCal did up to 0.6.5).
* **Sweep**: the vibration rides on a slow back-and-forth motion
  (`sweeping_accel`, default 400 mm/s², over `sweeping_period`, default
  1.2 s; about +-19 mm of travel). Needs room around the test point.

Settings tab (or command parameters): mode (`MODE=PULSE|SWEEP`), Hz per
second (`HZ_PER_SEC`), acceleration per Hz (`ACCEL_PER_HZ`), move speed to
the test point (`MOVE_SPEED`, default 50 mm/s), and for sweep
`SWEEPING_ACCEL` and `SWEEPING_PERIOD`. A field left empty uses
`[motioncal]`, else the printer's `[resonance_tester]`, else Klipper's
defaults (sweep, 1 Hz/s, 60 mm/s² per Hz). Every result shows how it was
measured. Compare results only between tests made the same way: mode and
acceleration per Hz change the curves. Belt curves are computed with
Klipper's own spectrum code. (0.6.6, not released for installation, had
sweep only.)

0.6.5: the camera is no longer a floating window. It is a card on the
Overview, to the right of Status, and Phase correction is a full-width card
below them. The Camera button in the top bar shows or hides it. The
emergency stop stays in the top bar on every tab.

0.6.4: **Everything** now recalibrates phase correction first (a tickbox in
its start dialog, ticked by default, +~35 min): accelerometer and axes map,
then phase calibration and verification on both motors, then input shaper,
belts, vibrations and the motor survey with the new correction on. It shows
as one task with one progress bar; Stop works between passes. If
verification shows that the new tables cut the motor harmonics by less than
20 %, the run says so plainly and points to **Restore previous** (new on the
Phase tab); it does not switch back by itself. Every test now records each
motor's phase correction state; the Input shaper tab shows it and the save
dialog warns when a shaper was measured without the correction on.
Console: `MOTIONCAL_COLLECT CONFIRM=1 PHASE=1 [HARMONICS=1,2,4] [REPEATS=3]`.
Belts now follow Wobblescope throughout: same A/B labels, summed spectra,
Pearson similarity, its peak, pairing, level-difference and health rules and
its bands (Excellent above 70). A level difference is worded as a difference
between the two diagonals, not as a belt fault. The diagonal-only comparison
is kept as a second figure.

0.6.3: saving input shaper settings. When a run with input shaper results
finishes, the dashboard asks whether to use them: pick the shaper per axis
(the recommendation or a MotionCal profile), then **Save and restart Klipper**
(SAVE_CONFIG), **Apply until restart** (SET_INPUT_SHAPER only), or **Not now**.
It warns when a shaper's max accel is below your `max_accel`, and when
SAVE_CONFIG would also save other pending changes (a bed mesh, for example).
The Input shaper tab has a "Save these settings…" button for any run. From
the console: `MOTIONCAL_SHAPER_APPLY X_TYPE=ei X_FREQ=83 X_DAMPING=0.06
[Y_TYPE=… Y_FREQ=… Y_DAMPING=…] [SAVE=1]`. The dialogs carry their own
emergency stop, since an open dialog blocks the rest of the page.

0.6.2: the dashboard now reloads its results when a run finishes while the
page is open (0.6.0/0.6.1 only did so after a page reload). Includes 0.6.1.

0.6.1: safety additions to the dashboard. An **EMERGENCY STOP** button sits in
the top bar on every tab. It sends Klipper's emergency stop (M112) through
Moonraker, so it works in the middle of a MotionCal test, and it doesn't ask
for confirmation. After a shutdown a **Firmware restart** button appears. A
**Camera** view (a card on the Overview since 0.6.5) uses the webcams set up in Mainsail
or Fluidd (with their flip and rotation). MJPEG cameras stream live; others,
including WebRTC (camera-streamer), show snapshots about 5 times a second.
The "open" link shows the full stream. Smaller fixes: the empty log box is
hidden, and driver-change notes wrap properly.

0.6.0: a dashboard in Mainsail/Fluidd (menu entry **MotionCal**, page
`/motioncal/`). It shows the run status and log with a Stop button, switches
each motor's phase correction on and off, starts every test with a
"clear the bed" confirmation, and charts the results: stored correction,
calibration before/after, verification off/on, input shaper spectrum with
the recommended and current shaper, belts, the vibrations map, and the run
history with reports, zips and comparisons. Test defaults (accelerometer,
vibration speeds, repeats, harmonics) are saved from its Settings tab.
Includes the 0.5.2 fix below.

0.5.2: fixes a shutdown at the start of the input shaper sweep ("json
encoding error: numpy.float64"). Positions and limits handed to Klipper are
now plain numbers; the batch test checks every status the way Moonraker
receives it. Phase verification now keeps its raw data.


0.5.1, after the first real calibration (ZeroG Mercury One.1, TMC5160):

* Larger correction limits: H1 0.10, H2 0.12, H4 0.08, H8 0.03 rad. That
  motor needed 60–76 mrad of H2 at every speed from 10 to 100 mm/s, and the
  old 0.06 rad limit rejected most of it.
* A probe fit counts as consistent when its residual is small compared with
  the probe response *or* with the error itself.
* A point is kept only with a measured, non-zero correction that beat the
  uncorrected stroke.
* Beacon/Cartographer probe models are no longer listed as accelerometers.

Motion calibration for Klipper and Kalico in one plugin, GPLv3. It replaces
klipper-phase-correction and Wobblescope with new code. Their behaviour is
written down in `docs/behaviour-spec.md` and MotionCal was written from those
notes. Klipper itself is the platform: its own shaper definitions and shaper
fit are used at runtime, so shaper numbers match `SHAPER_CALIBRATE`.

| Area | What MotionCal does | Changes the printer? |
| --- | --- | --- |
| Phase correction | Step-timing correction of the motors' microstep error, with its own C engine, calibration, verification and profiles | Yes. Saves a profile per motor and applies it at startup |
| Input shaper | Klipper's fit with Wobblescope's documented differences; current shaper scored against the recommendation | No. Prints the `[input_shaper]` lines |
| Belts (CoreXY) | Shape similarity, strength imbalance, paired peaks, health | No |
| Vibrations profile | Speed × angle map, speeds to avoid, quiet speed and angle ranges, motor resonance, symmetry; phase off/on | No |
| Axes map | `axes_map` from X/Y/Z moves, confidence, noise | No. Suggests a line |
| Capture health | Sample rate, gaps, gravity, stability, saturation, for every recording | No |
| Motor survey | Bare motor vibration per harmonic over speed | No |
| Drivers | Snapshot of every TMC driver's settings | No |

Every test saves its raw data. Every report compares against the previous
run of the same test (before/after), and `MOTIONCAL_COMPARE` compares any two
runs.

## Install

*The current instructions, with the git install and updates through
Moonraker, are in [install.md](install.md). The text below describes the zip
install as it was up to 0.40.2, which still works.*

On the printer (SSH):

```
cd ~ && unzip MotionCal-0.40.3.zip     # creates ~/MotionCal
cd ~/MotionCal && ./install.sh         # links the modules, installs the service
```

`install.sh` also installs the MotionCal service as a system service
(`motioncal`, port 7150; `sudo systemctl status motioncal` shows it). If
another program already uses 7150 the service takes the next free port
(up to 7159) and notes it in `MotionCal/service_port.json`, where the
dashboard looks it up. Use
`./install.sh --no-service` to skip it. The service listens on all network
interfaces by default, like Moonraker's web interface; it only reads
MotionCal's data and the live sensor stream and cannot move the printer. To
keep it to the printer itself, edit the unit's `--bind 127.0.0.1` (the
dashboard then needs a reverse proxy to reach it). A page served over HTTPS
cannot reach the service on plain HTTP; open the dashboard over HTTP, or put
the service behind the same proxy and tell the page where it is with
`localStorage.setItem("motioncal.service", "https://.../")`.

Then:

1. Add `[motioncal]` to printer.cfg. All options are in
   `config/motioncal.cfg`, and the defaults are fine to start with.
2. **Remove `[phase_correction]` (klipper-phase-correction).** Two
   step-timing corrections cannot run together, so MotionCal's stays off
   while it is configured. (A separate, earlier plugin was also called
   MotionCal, versions up to 0.19: it must be uninstalled first, because its
   `[motioncal]` section and this one cannot both exist.) Wobblescope and TMC
   Autotune can stay installed; MotionCal does not need them.
3. Restart Klipper. At startup MotionCal compiles its small C helper against
   your Klipper's headers (once; it is cached).
4. Run `MOTIONCAL_STATUS` and `MOTIONCAL_PHASE` and check there are no
   errors.

Needs Klipper v0.14+ or Kalico 2026.11+ (the motion-queue step generation),
gcc, cffi and numpy, all of which Klipper already uses. `./install.sh
--uninstall` removes the links.

## Dashboard

MotionCal copies its page into `~/mainsail/motioncal/` and `~/fluidd/motioncal/`
at every Klipper start (so it comes back after a web-interface update) and adds
a **MotionCal** entry to the side menu (`config/.theme/navi.json`, a backup is
kept as `navi.json.before-motioncal`). It never overwrites a page there that it
did not write. Turn this off with `dashboard: False`, or set other folders with
`dashboard_web_roots:`. The page talks to Klipper through Moonraker
(`/printer/motioncal/...`). If Moonraker asks for an API key, the page asks for
it once and keeps it in that browser.

Stop finishes the current measurement pass, then ends the run and analyses
what was measured. Console commands still work as before; the options in
each test's start dialog only change what the dashboard's own buttons send.
Where the page is installed is shown behind the version label.

## Recommended order

Phase correction comes before input shaping: it changes the vibration the
shaper is fitted on.

1. `G28`, clear the bed.
2. `MOTIONCAL_AXES_MAP CONFIRM=1`: fix `axes_map` first if it says so.
3. Set the drivers the way you print. A phase profile is tied to the driver
   setup and switches itself off if the setup changes.
4. `MOTIONCAL_PHASE_CALIBRATE CONFIRM=1`, then
   `MOTIONCAL_PHASE_VERIFY CONFIRM=1`.
5. `MOTIONCAL_TEST_SHAPER AXIS=X CONFIRM=1` and `AXIS=Y`, or
   `MOTIONCAL_COLLECT CONFIRM=1` for everything below in one run
   (`PHASE=1`, the dashboard's default, also does steps 2 and 4 first). Put the
   printed `[input_shaper]` lines in printer.cfg.
6. `MOTIONCAL_TEST_BELTS CONFIRM=1` (CoreXY).
7. `MOTIONCAL_TEST_VIBRATIONS CONFIRM=1 PHASE_COMPARE=1`: the speed × angle
   map with phase correction off and on.

Reports and zips are in Machine → MotionCal → reports (in
`~/printer_data/config/MotionCal/reports`).

## Commands

All moving commands need `CONFIRM=1` and homed axes, and refuse during a
print.

| Command | Parameters |
| --- | --- |
| `MOTIONCAL_STATUS` | What MotionCal found in printer.cfg |
| `MOTIONCAL_COLLECT` | All tests below except phase calibration/verification; `SKIP=accel,axes,shaper_x,shaper_y,belts,vibrations,motors,drivers` |
| `MOTIONCAL_AXES_MAP` | `CHIP=` |
| `MOTIONCAL_SENSOR_CHECK` | No movement, no homing: each accelerometer connected or not, sample rate, usable bandwidth, lost data, noise, gravity; `CHIP=` |
| `MOTIONCAL_ACCEL_CHECK` | Sample rate, noise, gravity, motion check |
| `MOTIONCAL_TEST_SHAPER` | `AXIS=X\|Y`, `CHIP=` |
| `MOTIONCAL_TEST_BELTS` | CoreXY only; `BELT_REPEATS=1\|2\|3` (default 2: each belt swept twice, A, B, A, B) |
| `MOTIONCAL_TEST_VIBRATIONS` | `VIB_MAX_SPEED=` (default min(max_velocity, 300)), `VIB_SPEED_STEP=10`, `VIB_ACCEL=3000`, `VIB_ANGLES=4\|8\|16\|24` (default: motor directions only), `PHASE_COMPARE=1` |
| `MOTIONCAL_MOTOR_SURVEY` | `STEPPER=`, `SPEEDS=`, `MAX_SPEED=`, `ACCEL=` |
| `MOTIONCAL_DRIVER_SNAPSHOT` | No motion |
| `MOTIONCAL_PHASE_CALIBRATE` | `STEPPER=`, `SPEEDS=`, `MAX_SPEED=` (toolhead), `HARMONICS=1,2,4`, `ACCEL=`, `CHIP=` |
| `MOTIONCAL_PHASE_VERIFY` | `STEPPER=`, `SPEEDS=`, `REPEATS=3` |
| `MOTIONCAL_PHASE` | `ACTION=STATUS\|ON\|OFF\|RESTORE\|CLEAR\|SET\|REF`, `STEPPER=` |
| `MOTIONCAL_ANALYZE` | `RUN=` re-analyse a stored run |
| `MOTIONCAL_COMPARE` | `BEFORE=`, `AFTER=` (default: the two latest analysed runs) |
| `MOTIONCAL_EXCITE` | Live view: shake at one frequency; `AXIS=X\|Y`, `FREQ=`, `ACCEL_PER_HZ=`, `SECONDS=` (≤ 60), `SHAPING=0\|1` |
| `MOTIONCAL_DRIVER_APPLY` | Set chopper values: `STEPPER=` (one or several, comma separated), `TOFF=`, `HSTRT=`, `HEND=`; `QUEUE=1` puts them on the waiting list; `SAVE=1` writes them with SAVE_CONFIG now; `AUTOTUNE_OFF=1` (with either) comments out `[autotune_tmc <stepper>]` at the save, after a dated backup in MotionCal/backups |
| `MOTIONCAL_LIMITS_APPLY` | Set `[printer] max_accel`: `ACCEL=`; `QUEUE=1` or `SAVE=1` as above |
| `MOTIONCAL_SAVE_PENDING` | Save everything on the waiting list with one SAVE_CONFIG (restarts Klipper) |
| `MOTIONCAL_DISCARD_PENDING` | Put everything on the waiting list back as it was; nothing is saved |
| `MOTIONCAL_TEST_RINGING` | Experimental; `AXIS=X\|Y\|XY`, `ACCEL=` (default max_accel), `SPEED=200`, `DIST=20`, `STROKES=10`, `ROUNDS=2`, `SHAPERS=type:freq,...` (default: the last recommendation), `FINE=1` |
| `MOTIONCAL_TEST_BEDMAP` | Experimental; `POINTS=5\|9`, `AXIS=XY`, sweep options as the shaper test |
| `MOTIONCAL_TUNE_DRIVER` | Experimental; `STEPPER=`, `QUICK=1`, `CANDIDATES=toff:hstrt:hend;...`, `SPEEDS=30,60,100,150`, `ROUNDS=2` |
| `MOTIONCAL_TEST_LIMITS` | Experimental; `SPEEDS=`, `START_ACCEL=`, `MAX_ACCEL=` (≤ 2 × max_accel), `STEP=0.25`, `STROKES=20`, `LENGTH=60`, `TOLERANCE=0.08` |

Every test accepts `TAG=` (letters, digits, `_.-`), stored with the run.

## Phase correction

**Engine.** Before Klipper turns each motor's planned position into steps,
MotionCal adds `shift = Σ re·cos(h·θ) + im·sin(h·θ)`:

* θ is the electrical angle, taken from Klipper's TMC phase tracking (MSCNT).
* re and im are interpolated from per-direction speed tables.

The shift moves *when* steps happen, never how many. A few safety rules
apply:

* It switches on and off only at a standstill.
* It is muted while homing or probing, on FORCE_MOVE, while the angle is
  unknown, and when the driver setup differs from the calibration.
* It follows input-shaper changes on its own.
* While a motor is corrected it uses 3 µs step compression, and falls back
  to stock if an MCU link falls behind.
* A quadratic low-speed ramp stops the motor stepping backwards when it
  starts from rest. The ramp never reaches above the lowest calibrated speed.

**Calibration** measures each motor alone at 14 speeds, from 12.5 to 350 Hz
electrical (10 to 280 mm/s motor speed at a 0.8 mm period). At each speed and
direction it:

1. Runs once uncorrected and three times with small probe corrections.
2. Fits `a = d + G·c` per harmonic (the motor's own error d, the printer's
   response G) and computes the correction −d/G.
3. Measures that correction and refines it up to twice.

A correction is kept only if it beat the uncorrected stroke clearly, and the
console says why a point was left out. The table is then built per harmonic:

* **2nd, 4th (and 8th) harmonic**: one point per accepted speed, interpolated
  in between. Below the lowest accepted speed the correction is held, or
  ramps in from zero if a slower speed failed.
* **1st harmonic**: one value per direction at every speed, the geometric
  median of the accepted readings (see 0.21.0 and 0.21.3 above for why).
* Either way it tapers to zero above the highest accepted speed and fades out
  above 1.1–1.25× the highest speed.

A phase test records one accelerometer. `CHIP=` names it; without it a
calibration uses `accel_chips` (else the first accelerometer found) and a
verification uses the sensor its table was calibrated with.

The previous profile is kept (`ACTION=RESTORE`).

**Verification** is independent of the calibration. It runs correction
OFF/ON pairs in random order at 10 speeds, 3 repeats. For each speed it
reports the motor-harmonic vibration and all vibration from 20 Hz up, the
change with a 95 % confidence interval, and a log-speed-area headline.

## Input shaper

The installed Klipper's `shaper_calibrate` does the PSD, the scan and the
selection, so the numbers are Klipper's. Around it, MotionCal follows
Wobblescope:

* The shaper search continues to the end of the swept range when that is
  above 150 Hz, with a warning when the pick lands on the top frequency.
* Damping comes from the half-height width of the main peak, stopping where
  the spectrum rises toward a neighbouring peak. It is used as the shapers'
  design damping and in the printed `damping_ratio_*` line.
* Shapers not valid at that damping (3hump_ei above 0.2, 2hump_ei above 0.3)
  are listed with a warning and left out.
* Peaks are marked at 5 % of the maximum and called significant at 12 %.

The report plots the spectrum, the spectrum with the recommended shaper, the
spectrum with your current shaper, and the previous run's spectrum. Its
table shows the recommendation, the current shaper scored on the same data,
MotionCal's three profiles (quality, balanced, performance; balanced leans
to less corner rounding), and the previous recommendation.

## Belts, vibrations, axes map

* **Belts.** The test runs in Sweep mode at the centre of travel unless
  told otherwise (`belt_mode`, or MODE=, X=, Y= on the command), and each
  recording is cut to its sweep before analysis, as in Wobblescope.
  Labels and the headline similarity follow Wobblescope and
  Shake&Tune: belt A is the +X−Y sweep, belt B the +X+Y sweep, and similarity
  is the Pearson correlation of the summed X+Y+Z spectra. MotionCal also
  reports the same figure for the vibration along each sweep's own diagonal
  only, which can show a difference the summed curves hide. Runs analysed
  before 0.6.4 used the diagonal spectra and the opposite labels;
  `MOTIONCAL_ANALYZE RUN=<id>` re-analyses them.
  Shape similarity is scored inside the swept range only. A
  30 Hz or wider stretch where one belt is more than 25 % stronger counts as
  an imbalance and lowers the health score ("belt B has 2.0× belt A's power
  from 115 to 145 Hz"). Peaks are paired up to 10 Hz apart, numbered by
  frequency, each read from its own belt. A dead sensor is a failed test.
  Each belt is swept twice by default. Where the two runs of a belt match
  each other at least 93 %, the rating comes from the mean curves and the
  report lists each run's own score beside it. Where they do not, the result
  is "Runs disagree" and no rating is given: the response itself changes
  from run to run, which points at something loose, not at belt tension.
  With more than one accelerometer the report starts with all of them side
  by side; they recorded the same sweeps, so a difference between them comes
  from the sensors and their mounts. Every score comes with its arithmetic.
* **Vibrations.** Only the constant-speed parts are analysed, with longer
  strokes from 100 mm/s up. Angles that were not measured are computed from
  the motor profiles. The report gives:
  * speeds to avoid, found over a fixed mm/s width, so the step size doesn't
    change them;
  * quiet speed ranges and good angle ranges (which wrap at 0°, and must
    span at least two steps);
  * motor resonance and damping;
  * symmetry;
  * a warning when most of the energy is above the range.
* **Axes map.** The resting reading is taken before and after each move.
  Each axis' peak velocity is capped at what the move could reach, and
  confidence is averaged over the measured axes. When it can't tell, it says
  "unable to determine" or "no motion seen" rather than guessing. On bed-Z
  printers Z comes from gravity, and a mirrored chip gets a warning.
* **Capture health** is checked on every recording: sample rate, gaps,
  gravity within 20 %, 0.5 s magnitude stability under 1 %, and saturation.

## Safety

* Refuses during a print and before homing. Every moving test asks for
  `CONFIRM=1` after a "clear the bed" warning.
* Moves stay inside the axis limits with a 10 mm margin, around the bed
  centre or the first `[resonance_tester] probe_points` entry. Speeds never
  exceed `max_velocity`.
* Input shaping is switched off during the measurement tests (not during
  phase calibration). It is always restored, as are the velocity limits,
  even when a test stops with an error.
* The motor survey switches MotionCal's phase correction off and back on
  afterwards, so it always measures the bare motors.
* Analysis runs in a separate process, so Klipper keeps talking to the MCU.
  Data recorded before an error is kept.

## What has been checked, and what hasn't

Everything has been checked in Klipper's batch mode (a real Klipper process,
no MCU) with a simulated printer:

* **Step timing.** Corrected steps land where the formula puts them to
  within the 3 µs compression tolerance, at 100 and 400 mm/s. There were no
  backward steps and no invalid timing, and a zero table equals stock. This
  held through input shaper changes, homing, and a 600-move print-like
  sequence (`test/klipper/phase_sim/run.sh`).
* **Phase calibration.** On a simulated motor with a known error, a
  direction-dependent resonance and noise, the stored correction matched the
  error. Verification gave −98 to −99 % on motor harmonics.
* **Shaper fit.** Identical to Klipper's `find_best_shaper` when given the
  same settings (unit test). The full COLLECT, vibrations with phase off/on,
  and COMPARE runs completed in batch with reports.

**On real printers** (two so far, both CoreXY with TMC drivers over SPI):

| | ZeroG Mercury One.1 | A CoreXY printer with Kalico |
|---|---|---|
| Firmware | Klipper v0.14.0-17 (9ef7a5b) | Kalico bleeding-edge-v2 (fb4e09b) |
| Drivers, link | TMC5160, UART 250000 | TMC2240, USB |
| Motor harmonics, verification (0.20.1, ADXL345) | X −91 %, Y −85 % | X −86 %, Y −73 % |
| Same, earlier build, Beacon | X −92 %, Y −89 % | X −78 %, Y −83 % |

Those figures are the log-speed-area change of the corrected harmonics with
the correction on against off, 10 speeds × 3 repeats, interleaved in random
order. Input shaper save and read-back, the sensor check, the link guard and
the dashboard were also exercised on both.

**Belt scoring** (0.22.0) was checked on recordings, not by new runs on a
printer: thirteen belt tests from the two printers above (nine recorded by
Wobblescope, four by MotionCal), each scored through MotionCal's full
analysis and compared with the figures Wobblescope's rules give. The repeat
check was tried on the Kalico printer's six runs of 2026-12-20 in every pairing. The
A, B, A, B sequence itself has run in batch mode on stock Klipper and on
Kalico, with one, two and three runs per belt.

The vibration-profile
thresholds (quiet = the lowest 30 % of the span, avoid = 1.5× the median) are
MotionCal's own and may need tuning. AWD pairs are not phase-calibrated
jointly.

## Re-analysing a run offline

```
python3 tools/motioncal_report.py MotionCal-<run>.zip --klipper ~/klipper
```

## Tests

```
KLIPPY=~/klipper/klippy KLIPPER=~/klipper python -m pytest tests
KLIPPER=~/klipper PY=python3 test/klipper/phase_sim/run.sh   # batch step timing
```

## Layout

| Path | What it is |
| --- | --- |
| `klippy_extras/motioncal.py` | Klipper module: discovery, safety, test motions, recording, commands |
| `motioncal/native/mc_phase.c` | Step-timing wrapper (C), built on the printer |
| `motioncal/phase/` | Engine, profiles, calibration, verification, runner, phase report |
| `motioncal/analysis/shaper_fit.py` | Input shaper: Klipper's fit + Wobblescope differences |
| `motioncal/analysis/belts.py`, `vibrations.py`, `axesmap.py` | Belts, vibrations profile, axes map and capture health |
| `motioncal/analysis/orders.py`, `survey.py` | Angle-domain lock-in, motor survey |
| `motioncal/runs.py` | Run folders, analysis, previous-run lookup, comparison, zip |
| `motioncal/service.py` | The MotionCal service: dashboard data, live view, test drawing, pluck (own process) |
| `motioncal/stream.py` | Klipper side of the live sensor stream (`motioncal/stream` endpoint) |
| `motioncal/rundata.py`, `trends.py` | Saved runs for the page (service and Klipper fallback), trends |
| `motioncal/exp_tests.py`, `analysis/experimental.py` | Experimental tests (moving part) and their analyses |
| `motioncal/report.py`, `report_sections.py` | Self-contained HTML reports |
| `docs/behaviour-spec.md` | Notes on what klipper-phase-correction and Wobblescope do, which MotionCal was written to match |
| `tools/similarity_scan.py` | Checks MotionCal's source against another project's for matching blocks |
| `tests/`, `test/klipper/` | Unit tests; batch-mode rigs with a simulated accelerometer and printer |

## Acknowledgements and origin of the code

MotionCal was inspired by two projects and is meant to do what they do:

* **klipper-phase-correction** by tetsu97 (GPLv3): the idea of correcting
  motor harmonics by wrapping a stepper's kinematics, and of calibrating the
  correction with an accelerometer.
* **Wobblescope** by mjonuschat (GPL-3.0-or-later): the measurement
  procedures and the analysis rules for input shaper, belts, vibrations and
  the axes map. MotionCal's belt scoring (windows, tolerance, health bands)
  and its cross-belt "good zone" follow Wobblescope's rules on purpose, so
  that the two tools give the same result from the same recording. The good
  zone curve originates in Shake&Tune (GPLv3).

The help texts and the "Worth checking" notes draw on the troubleshooting
experience Reth collected for the Voron community in Resonance-Stuff
(github.com/The-Original-Reth/Resonance-Stuff). That repository has no
licence, so nothing from it is copied: its observations are retold in
MotionCal's own words.

How it was written: both projects' source was read to learn their behaviour
(`docs/behaviour-spec.md`), and MotionCal's code was then written new, in
its own structure. It is not a fork and contains no files from either. It
was not a strict clean-room effort (the same author read and wrote), and
where Klipper's interfaces leave only one way to write something, short
passages look alike. `tools/similarity_scan.py` compares MotionCal with a
checkout of either project (identical lines, lines identical after renaming,
and shared colour values and quoted text); `NOTICE.md` has the current
result and what each remaining match is.

MotionCal uses Klipper (GPLv3) at run time: it loads the installed
Klipper's own input shaper calculation and compiles its step-timing helper
against Klipper's headers. It is distributed under the GNU GPLv3, like the
projects above.
