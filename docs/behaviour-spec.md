# MotionCal behaviour spec (notes on the projects it follows)

This file describes **what** klipper-phase-correction 0.16.0 (tetsu97, GPLv3)
and Wobblescope (mjonuschat, commit 020f07c of 2026-12-17, GPL-3.0-or-later)
do: their inputs, outputs, limits and failure cases. It was written from
reading their source and documentation. MotionCal's code is written from
this file, not from their code. MotionCal is distributed under GPLv3.

Every number below that came from them is marked "(ref)". The places where
MotionCal deliberately does something different are marked "MotionCal:".

---

## Part A: Phase correction

### A1. What it corrects

A stepper motor does not sit exactly where its microstep counter says. The
error repeats every electrical cycle (4 full steps; 0.8 mm on a 40 mm / 200-step
motor). It is a sum of harmonics of the electrical angle θ: mainly H1, H2 and H4,
with a little H8. At constant speed v, harmonic h shakes the toolhead at
f = h·v / P, where P is the electrical period in mm. That shows up as VFAs.

The correction changes **when** each step is issued. It does not change the
step count or the driver. The motor is commanded to

    x_cmd(t) = x(t) + g(|v|) · Σ_h  A_h,dir(|v|) · sin(h·θ(x) + φ_h,dir(|v|))

where:
- x(t) is the planned motor position (after input shaping);
- θ(x) = θ0 + 2π·(x − x0)/P is the electrical angle at that position;
- A and φ come from per-direction, per-harmonic tables over speed;
- g is a gain that goes to 0 at standstill and fades out above the
  calibrated speeds.

A is expressed as an electrical-angle shift in radians and converted to mm
with P/2π. Typical size: up to ≈0.06 rad, which is ≈7.6 µm at P = 0.8 mm (ref),
smaller than a 1/16 microstep (12.5 µm).

### A2. Where it sits in Klipper (v0.14+, Kalico 2026.11+)

- Each MCU stepper owns a *syncemitter*, which holds a `stepper_kinematics`
  (sk). A background thread per stepper runs `itersolve_generate_steps(sk, …)`.
  The motion_queuing flush waits for every thread to finish before it returns.
  Between flushes the main thread may safely change C state.
- The correction is a second `stepper_kinematics` whose position callback calls
  the original ("inner") sk and adds the shift. It is installed only in the
  syncemitter, so Python, input shaper and homing keep seeing the inner sk.
- Fields that itersolve reads or writes on the installed sk must mirror the
  inner sk before every generation pass: step_dist, commanded_pos, tq,
  active_flags, gen_steps_pre/post_active and, on Kalico only, sc. After a pass,
  last_flush_time and last_move_time must flow back to the inner sk.
  commanded_pos flows back after every step through the post callback, which
  also chains the inner post callback (input shaper uses one).
- Speed comes from a backward finite difference of the inner position over a
  short window (20 µs, ref). The window crosses move boundaries by walking back
  through the trapq move list. A forward or mixed difference at move junctions
  made the position jump and put two steps on one clock tick. This was
  upstream's "Invalid sequence" MCU shutdown (ref issue #9).
- The installed sk must announce a post-active window that is longer by the
  difference window. Otherwise motion_queuing frees moves the difference still
  reads. motion_queuing takes kin_flush_delay from the sk installed in each
  syncemitter (minimum 1 ms).
- When Klipper calls `stepper.set_stepper_kinematics()` (input shaper changes,
  some homing paths), the syncemitter gets the new inner sk and the wrapper is
  evicted. Upstream detects this at each flush.
  MotionCal: it wraps the stepper object's `set_stepper_kinematics`, so each
  new inner sk is wrapped right away.
- Attaching or detaching mid-move would jump the motor by the current shift.
  Upstream measures the pending shift and defers.
  MotionCal: it attaches and detaches only after the toolhead queue is empty
  and step generation is flushed (speed 0 means shift 0). It refuses
  otherwise.
- Homing and probing moves run with the shift muted.

### A3. Electrical angle reference

- Klipper's TMC helper tracks `mcu_phase_offset` (moff) and `phases`
  (microsteps × 4). It reads MSCNT at enable/homing and normalises the
  direction-pin inversion. Phase index = (mcu_pos + moff) mod phases.
- From that: θ0 = 2π·moff/phases at mcu_pos 0, x0 = the commanded position of
  mcu_pos 0, and P = phases · step_dist.
- Failure cases (ref): MSCNT not readable (no reference, so no correction);
  MSCNT that counts against the steps or does not move (seen on some
  drivers/firmware), so the reference is refused; a driver whose MSCNT sits
  between grid points (a fine offset in counts); a reference that changes
  after homing (re-read).
- The table is only valid for the driver setup it was calibrated on. Upstream
  fingerprints microsteps, interpolation, chopper fields (toff, hstrt, hend,
  tbl, tpfd, chm…), spreadCycle/stealthChop, current scaling (irun,
  globalscaler, current_range), the wave table (MSLUT) and CoolStep (semin).
  The correction stays off when the fingerprint differs. MotionCal since
  0.40.3: semin is judged by whether CoolStep can act (see
  motioncal/phase/coolstep.py); a different semin number alone does not hold
  a table back when CoolStep could not act at calibration time and cannot act
  now.

### A4. Calibration (measurement model)

- One motor runs alone (on CoreXY, a 45° diagonal) at constant speed. Strokes
  run up to ~300 mm of motor travel, within margins of the axis limits (ref).
  Default speeds: electrical 12.5–350 Hz in 14 points (10–280 mm/s at
  P = 0.8 mm, ref). Motor accel 4000 mm/s² (ref), capped so the toolhead stays
  within max_accel.
- Lock-in: every accelerometer sample gets the electrical angle from the
  stepper's step history. For each harmonic, the complex amplitude
  a = mean(acc_along · e^(−i·h·θ)) is taken over the detrended cruise.
  Below 45 Hz a Hann window is used (ref). Displacement = acc/(2πf)².
- Identification per speed, direction and harmonic is linear:
  a = d + G·c. Here c is the complex correction applied, d is the motor's own
  error, and G is the system response.
  - Strokes (ref): one baseline (c = 0) and three probes of 0.01 rad on all
    harmonics at once. Probe phases step 0/120/240° for H1 and H4 and
    0/240/120° for H2 and H8, so coupling between neighbouring harmonics
    averages out.
  - Least squares for d and G. Then c* = −d/G.
  - Measure c*. Refine c(k+1) = c(k) − r(k)/G while the residual is
    > 0.05 µm and > 3 % of uncorrected, up to 3 steps. Keep a step only if
    the point as a whole measured better.
  - Skip reasons (ref): below noise; weak probe response; inconsistent probes;
    correction too large (> 0.06 rad for H1/H2/H4, > 0.015 for H8); no
    improvement; little improvement (> 3 µm and > half left: a frame
    resonance). Retry once around already-accepted harmonics. A weak H1 at
    low speed is retried with a 2.5× larger probe on a ~3 s cruise.
  - MotionCal from 0.41.0 takes over one behaviour from this list, from
    klipper-phase-correction: **a rejected point that matters is measured
    once more.** Only the behaviour is taken; the rule is MotionCal's own
    and differs: it applies to "inconsistent probes" alone, at 0.5 µm of
    uncorrected harmonic or more (MotionCal's own choice); the second set is
    a plain repeat of the baseline and the three probes, taken before any
    correction is tried (not around accepted harmonics); and the point is
    judged on all eight strokes in one fit, with the residual brought to
    the scale of four strokes. Not taken over: the 0.06 rad limit, the
    larger-probe retry for a weak H1, the per-speed H1 table. Evidence:
    development notes 0.41.0, PHASE.
  - MotionCal from 0.41.0, its own: probes are not called inconsistent
    while the scatter their fit measures is within 2.5× the scatter
    expected of single strokes (calibrate.stroke_scatter), so that the
    residual gate does not reject what the size gates let in by noise
    alone. A point that passes by that rule alone (its residual is beyond
    both fixed limits) is kept only if a measured pass with its correction
    leaves at most half of the harmonic (0.5 where the other points need
    0.8, or a reading at the noise; MotionCal's own choice). The noise next
    to a harmonic, which the expected scatter rests on, leaves out the
    largest of its neighbour-order readings, so that a steady tone on one
    neighbouring order does not inflate it. Evidence:
    development notes 0.41.0, PHASE2.
  - MotionCal from 0.41.0, its own: a point that only the two rules above let
    in, at a speed between two points that the gates of 0.40.3 let through as
    well (same harmonic and direction, harmonics stored per speed only), stays
    out of the table; the value interpolated between those two is kept. Such
    a point enters the table only below the lowest or above the highest of
    them. The calibration still measures and reports it. Evidence:
    development notes 0.41.0, PHASE3.
- Table building (ref): one point per accepted speed, interpolated between.
  Held below the lowest accepted speed only where lower speeds were
  unmeasurable (weak or below noise). Ramp in from zero where a lower speed
  failed for another reason. Taper to zero above the last accepted point.
  Fade out the whole correction above 1.05–1.25× the highest stored speed.
  MotionCal from 0.21.0 differs for H1: one value per direction (geometric
  median of the accepted points) at every speed up to the highest accepted
  one. Reason and evidence: docs/release-notes.md, 0.21.0 and 0.21.3.
- Gap check (ref): between neighbouring speeds, flag a change too large to
  interpolate safely (H1/H2 turn > 45°, H4 > 75°, any > 120°; size ×2 for H1,
  ×2.5 for H2/H4; or > 2 µm expected midpoint error). Measure up to 3
  midpoints per motor.
- Axes check: the motor harmonics should be strongest along the motor's
  direction. Warn if they are stronger across it or in Z.
- Output: a per-motor profile (tables plus driver fingerprint) and a report.

### A5. Verification

- An independent run with interleaved, randomised correction ON/OFF strokes.
  Repeats 2–10 (default 3). Default speeds are 10 log-spaced points over
  12.5–350 Hz electrical (ref).
- Per speed: RSS displacement at the corrected harmonics; and broadband RMS
  displacement along the motor direction from 20 Hz to the accelerometer
  band (0.375 × sample rate, ≤ 1400 Hz).
- Change = geometric mean of paired ON/OFF ratios, with a 95 % CI over the
  repeats. Headline = the area between the OFF and ON curves on a log speed
  axis. Harmonics below 2× noise when OFF are listed as unmeasurable.
  MotionCal from 0.41.0, its own: the headline carries a 95 % interval
  (the headline of each repeat on its own, Student's t on a log scale,
  centred on the headline of the averaged curves, which is unchanged); and
  each harmonic is judged per direction over all speeds: "made worse" when
  larger with the correction on by more than twice the standard error of
  the repeats, "not reduced" when less than a tenth went away. With three
  repeats the "made worse" rule names an unchanged harmonic about once in
  eleven. Its advice names MOTIONCAL_PHASE ACTION=REBUILD only for a table
  built before 0.21.3, the last change to the table rules.
- Speeds far outside the calibrated range are reported as testing
  held/faded values.

### A6. MotionCal changes to the phase model

- Tables are stored as **complex coefficients** (re, im) per speed point, not
  as magnitude and phase. Interpolating re and im linearly needs no phase
  unwrapping and cannot spin through 360° between two points.
- Harmonics are evaluated from a single sin/cos of θ by the angle-addition
  recurrence. This is exact, so no lookup table is needed.
- Speed points per table: 48 (ref 32).
- The ordering decided with the owner: TMC snapshot, then phase correction, then
  input shaping.

---

## Part B: Wobblescope

### B1. Scope

Wobblescope is a Rust service with a browser UI on port 7140, working through
Moonraker, on Klipper or Kalico. It supports ADXL345, LIS2DW and Beacon
accelerometers, and several chips at once. Its analysis is checked against
Shake&Tune (commit 354ee4b, 2026-01-16) and against Klipper's own shaper
fitting, with documented deliberate differences.

Tests: input shaper, belt comparison, vibrations profile (speed × angle), axes
map, live spectrum / hold one frequency, history with raw re-analysis, and
import of Klipper CSV files.

### B2. Input shaper

- The PSD is Welch, matching Klipper's `shaper_calibrate`. The shaper search
  uses Klipper's shaper set and scoring (residual vibration, smoothing, max
  accel), with these differences:
  - The analysis range follows the tested range, not a fixed 200 Hz.
  - The shaper search goes up to the end of the swept range when that is above
    150 Hz. It warns when the best shaper is at the top frequency tried.
  - Damping ratio comes from the width of the main peak where the power
    spectrum has fallen to 50 % of the peak (half power; on an amplitude
    scale that is 70.7 %). Shake&Tune's level was noted here as "70 %"
    without saying of what; that comparison is not verified. The width stops where the spectrum rises again by ≥ 10 % of the
    main peak. A longer window is used when the sweep rate is known and slow
    enough.
  - A shaper whose formula is invalid at the estimated damping
    (3hump_ei > 0.2, 2hump_ei > 0.3) is listed with a warning and left out.
  - Peak markers at 5 % of max and "matters" at 12 % (the same as
    Shake&Tune). Less smoothing, so more weak peaks.
  - Spectrogram: zero-safe (silent stretches) and "flat" for no signal.
- Output: [input_shaper] lines per chip, the shaper table, and warnings.
- MotionCal (0.41.0), after the cross-check against Shake&Tune and
  Wobblescope on the same recordings. All of it is MotionCal's own design;
  nothing below is taken from either project
  (development notes 0.41.0, SHAPER has the numbers):
  - Damping: the −50 % width is still read on the firmware's own spectrum,
    but the spectrum's own line width is taken out before the width becomes
    a damping ratio. MotionCal measures that line by giving the installed
    spectrum code a pure tone; it does not use a longer window (the list
    above) and it does not use the level noted above as Shake&Tune's. A peak narrower than the line
    keeps the plain value and is reported as too narrow to measure well.
  - "Left at main peak": for every row, the share of the main resonance the
    shaper leaves, from the shaper as the installed firmware defines it and
    the measured damping, averaged over the peak's frequency ±2 %. A second
    figure beside the firmware's own; it is not a pass/fail gate.
  - The recommendation (MotionCal's own since 0.40.2: the first of MZV, EI,
    2HUMP_EI, 3HUMP_EI that leaves 5 % or less) treats a fit within half a
    point of the line as on the line and weighs it by that figure, and a fit
    that leaves more than 6 % at the main peak gives way to the listed type
    that leaves 6 % or less there and smooths least (never more than the
    fit it replaces), when another row shows that half or less is possible
    without more smoothing.
  - The pick must not be needlessly soft (0.42.0, every firmware). One that
    smooths more than 0.10 mm gives way to a fit of a listed type that
    leaves 6 % or less at the main peak and either has half the smoothing or
    less and at most 5 points more left, or is another type's own fit with
    5 % or less left and three quarters of the smoothing or less. Repeated
    while it gains; never above 15 %. On a firmware with a score, not one it scores above 5.
    MotionCal's own rule and figures.
  - A row outside the recommendation that leaves more than 10 % is labelled
    "not recommended" (0.42.0; a label only).
  - Peaks above the swept range, and a bump in the last bin and a half under
    its top, are marked as such and are never the main peak while another
    exists (the analysis range itself is unchanged).
  - A firmware whose own figure is a score (0.41.0; today Kalico's
    bleeding-edge branch, read off the installed code: `fit_shaper` takes the
    estimate to use, or the module has `step_response_min_velocity`; and,
    whatever things are called, the firmware's own estimate for an EI with a
    resonance at 1.2 times its frequency is far from the textbook figure).
    When neither can be told the figure is treated as a score and the card
    says so. There "left after a corner" decides, because the firmware's
    figure is not the vibration left (Kalico's code says so;
    development notes 0.41.0, KALICO2 and the investigation it names have the
    numbers) and one peak is not enough to judge by
    (development notes 0.41.0, review-shaper): what a shaper leaves at every peak
    of 5 % or more the sweep passed through, each weighted by the ringing
    that resonance makes after a corner, damping x sqrt(height) x
    frequency^-1.5 (development notes 0.41.0, SHAPER3 has the derivation and the
    proof). Since 0.42.0 a peak from 5 to 8 % of the main peak counts
    gradually, and with two sensors one under 12 % counts only when both
    sensors mark it. The rows stay the firmware's own fits. The firmware's column is
    named "Kalico score" and is never held against the 5 % line.
    Recommended: of the fits of MZV, EI, 2HUMP_EI, 3HUMP_EI and their smooth
    versions that leave 5 % or less after a corner, the one with the least
    smoothing (the owner's decision: Kalico works like stock Klipper, least
    smoothing). "More robust": the firmware's own pick, unless it leaves
    more than a point more than that. "Reaches your max_accel": only when a
    fit of the recommended type that reaches it leaves 10 % or less after a
    corner. MotionCal's own design and figures; not taken from another
    project. Stock Klipper and Kalico's main branch keep the rule above.
  - Every firmware: when the recommended row leaves more than 10 % of another
    resonance of the sweep, a line names it, and the offered row that covers
    it better; and when the setting the printer had is at least as good as
    the recommended row, a line says so. Information only.
  - One answer from two sensors (0.41.0). The behaviour, giving one result
    for an axis that was recorded with more than one sensor, is seen in
    Wobblescope (a fit across sensors). How MotionCal does it is its own
    design, made without looking at that project's source: no further
    spectrum is made and nothing is fitted anew. Every row the sensors' own
    results offer is worked out again, with one damping (the mean of the
    sensors'), on each recording by the installed firmware's own code and
    at each sensor's main peak; a row's figures are the worse of the
    sensors'; a type's fits from the two sensors count as versions of the
    type; then the same choosing as for one sensor. Where the firmware's
    figure is a score, a fit scored above 5 on either recording is no
    candidate (MotionCal's own choice). The sensors "agree"
    when their main peaks are within 1.5 frequency steps of the spectrum
    (MotionCal's own choice); otherwise, and when no row is good enough on
    both, a plain sentence says so. The firmware's own way of combining
    recordings (`CalibrationData.add_data`) is not used: it does three
    different things in stock Klipper, Kalico main and Kalico bleeding edge
    (development notes 0.41.0, KALICO2 has the comparison). One sensor per axis:
    nothing changes.

### B3. Belts (CoreXY)

- Test (as Wobblescope runs it): Sweep mode at the centre of travel by
  default. Each recording is cut to the sweep's time window (first to last
  vibration step) before the PSD, so travel into position does not count.
- Labels: belt A is the +X-Y sweep, belt B the +X+Y sweep. Each curve is the
  summed X+Y+Z PSD, read up to 200 Hz and laid on a common axis of 500
  evenly spaced points from 0. Similarity, levels and peak heights are read
  on that axis, inside the swept range (from 5 Hz when the sweep is unknown).
- Similarity: Pearson correlation of the two curves, clipped to 0..100 %.
- Peaks: found on each measured curve up to 200 Hz (not only inside the
  sweep, so a peak at the sweep's edge keeps its far slope), smoothed over
  five PSD bins; higher than 10 % of the curve's maximum inside the sweep
  and 10 % prominence; placed at the highest measured point within four
  bins; kept when inside the sweep.
- Pairing: closest first, within median + 1.5 IQR of all cross distances,
  capped at 10 Hz. Each peak is read from its own belt.
- Level difference: 10 Hz windows counted from the sweep's first frequency
  (5-15, 15-25, ...); a window counts above 5 % of the median
  window power; three counting windows in a row with the same stronger belt
  make a run; the lowest median weak/strong ratio is the figure. Belts within
  25 % (figure 0.8) count as matched.
- Health: similarity x min(1, figure / 0.8); x 2 / pairs from two pairs up;
  minus up to 30 points per unpaired peak by height. Bands: > 70 Excellent,
  > 55 Good, > 45 Acceptable, > 30 Potential issue, > 15 Likely issue, else
  Issue detected. A dead sensor is "Mechanical issue detected".
- The rating is the Wobblescope standard, unchanged since 0.22.0: results
  carry `scoring: "wobblescope-2"`. `scoring` changes whenever the rating
  rule does; page and report warn when two compared results differ in it.
- MotionCal addition (0.41.0), a second figure: where the level difference
  lowered the score, the same score with the level factor left out (factor 1)
  is shown beside it (`without_level`), for comparison only. It never changes
  the rating, and nothing says that it is the better of the two.
- Tried and not taken while 0.41.0 was built: letting the level difference
  count only as far as the belts' peak frequencies also differ. The same
  belts could still score up to 7 points apart with where their peaks fell,
  and the rating of a real run hung on a limit chosen after trying eleven
  settings on the real results.
- MotionCal addition (0.41.0), peaks read finer: each paired peak is also
  placed between the spectrum's points, which are 1.5 to 1.6 Hz apart (the
  top of a parabola through the logarithm of the peak's highest point and its
  two neighbours; right within 0.06 Hz on test signals with peaks up to 6 Hz
  apart; on a flat top it takes the middle). It is shown in the pair table
  and never scored. The Level sentence says that the peaks line up only when
  every pair is within 1 Hz in this reading and no peak is without a partner.
  1 Hz is MotionCal's own choice: on two real pairs of repeat runs 17 of 19
  peaks repeated within 0.31 Hz and the worst within 0.90 Hz.
- MotionCal addition, repeats: each belt is swept `belt_repeats` times
  (default 2; order A, B, A, B). The runs of one belt are correlated with
  each other inside the sweep. All pairs at 0.93 or more: the result is
  scored from each belt's mean curve, and every run's own score is listed;
  runs agreeing but scoring more than 15 points apart are called borderline.
  Any pair below 0.93: verdict "Runs disagree", no health figure, the belt
  and the 10 Hz windows where one run has 1.5x the other's power are named,
  and every run is drawn. One run each: Wobblescope's comparison as it is.
- MotionCal addition, sensors: with two or more accelerometers the results
  are listed together; different rating bands, or only one sensor seeing the
  runs disagree, is stated.
- MotionCal addition: every score carries its arithmetic.
- MotionCal addition: the same similarity for the vibration along each
  sweep's own diagonal only.
- MotionCal addition: the rating and the similarity are what is shown;
  the health figure appears only in the score's arithmetic.
- MotionCal addition, hints (rules of thumb from the Voron community, not
  verdicts): damping ratio above 0.06; a peak level below 1e3 or above 1e9;
  a peak in 115-135 Hz; peaks below 25 Hz.

### B4. Vibrations profile

- The toolhead runs at speeds up to the max (the max is always included) and at
  angles. The default is the two motor directions, with others computed.
  Optionally it measures every 45 / 22.5 / 15°.
- Only the constant-speed part of each pass is analysed. From 100 mm/s up, the
  stroke is lengthened to fit one full analysis window, as far as the bed
  allows. Speeds that are too short are listed.
- Outputs: energy versus speed and angle, a speed × angle surface (never below
  zero), speeds to avoid (peaks found over a fixed mm/s width), recommended
  speed ranges and good angle ranges (a range ends at its last quiet sample;
  single-step ranges are dropped; ranges wrap at 0°), motor resonance (the
  strongest peak that falls on both sides inside the range, with a warning at
  the range top), damping, symmetry (0–100 %), and a warning when more than
  half the energy is above the selected frequency range (default 1000 Hz).
- MotionCal (0.41.0), after the cross-check against Shake&Tune and
  Wobblescope on the same recordings. All of this is MotionCal's own design
  and every limit below is MotionCal's own choice
  (development notes 0.41.0, VIB has the numbers):
  - Speeds to avoid are peaks of each *measured* direction's own
    energy-against-speed curve, not of the average over all angles (most of
    which are computed). Nothing is smoothed. A speed is a peak when it lies
    inside the tested range, stands at least 1.5 times above the level around
    it (on each side the median of the speeds up to the next higher one, or
    of the nearest three on a curve that rises anyway), by more than 1 + 4 ×
    the pass-to-pass scatter (5 × where three speeds or fewer decide), and
    when every pass shows at least half of that margin. After a steep front
    (2 times the three speeds before it) the side after it only has to come
    down clear of the scatter. Wobblescope's detector takes any peak 4 %
    above its neighbourhood; MotionCal does not, because on the real runs
    the two passes at one speed differ by 6 to 13 % (median).
  - One yardstick (development notes 0.41.0, VIB2): the quiet level, the lowest
    value of the worst measured direction + 30 % of its span, the span taken
    without the peaks. A peak above it is a speed to avoid; a peak at or
    under it is named as a small peak. So a speed to avoid is always rougher,
    on the worst direction, than any speed inside a quiet range.
  - A steady difference between the out and the back pass (same sign at three
    quarters or more of a direction's speeds) is reported and taken out
    before the scatter is worked out.
  - Each speed to avoid names its direction, the motor that turns there and
    the motor speed, and the toolhead speed at which the same motor speed is
    reached in the other principal directions (CoreXY: a peak at v on a
    diagonal is the same motor speed as v × √2 along X or Y). Where
    directions that share a tested speed turn one motor at different speeds
    (plans with more than the principal directions), no motor speed is given
    for that entry. A peak on another direction that is the same motor at the
    same motor speed is noted in the entry, not listed again, and a direction
    that was not measured is marked "(not measured)".
  - A curve that is highest at an end of the tested range and still climbing
    there is "still rising": reported on its own, never as a speed to avoid.
    A level stretch reached earlier is not.
  - Quiet speed ranges are stretches at or under the quiet level. None holds,
    begins or ends on a speed to avoid, a neighbour as high as one within the
    scatter, a speed not clear in every pass, a rising end, or a speed that has a
    third or more of its energy above the counted frequency range and is over
    the quiet level with that part counted too; a stretch
    of two speeds between two speeds to avoid is not offered; when there is
    no range the result says why. When that high-frequency part is the only reason
    for having none (0.42.0), the stretches that are quiet below the counted
    limit are given with "below 1000 Hz only" and the speeds concerned are
    named; the dashboard, the report and the summary line say the same.
    Good angle ranges keep the surface model, so
    angles that were not measured are computed.
  - Motor resonance: one Hann window as long as the constant-speed parts
    allow (the whole part when it has 1024 samples or more), no averaging
    over frequency, width at half power (0.5), and the window's own widening
    removed with a table worked out from the window. A line narrower than two
    bins is labelled the "strongest tone" with the speed it comes from, not a
    resonance, and gets no damping. Symmetry still uses
    the short-window spectra.

### B5. Axes map

- Three moves (X, Y, Z) at a set accel. The rest reading is taken before and
  after each move.
- Result: the chip axis and sign per printer axis, with confidence (averaged
  over measured axes only) and noise verdict (Fine ≤ 30 % of the test accel,
  High ≤ 60 %, Too high above).
- It reports "unable to determine" rather than a guess when two moves map to
  the same axis, and "no motion seen" for noise. Z comes from gravity when
  X/Y agree and the Z move doesn't contradict (bed-Z printers). Bed-mounted
  chips get Y flipped. Mirrored readings get a warning. Gravity within 20 % of
  9.81. Chip magnitude stability over 0.5 s must vary < 1 %, otherwise the
  chip is marked degraded.
- Mounting tilt, in degrees per axis (0.41.0). The behaviour (reporting the
  tilt with the axes map) is seen in Shake&Tune and Wobblescope; the method
  is MotionCal's own: for X and Y the direction of the move is the mean
  acceleration while it speeds up minus the mean while it brakes, out and,
  where recorded, back; the tilt is the angle to the mapped chip axis; Z is
  the normal of the X-Y plane; gravity is not used (a chip's resting offset
  reads as tilt). An uncertainty from the resting noise and the out/back
  spread is given, and never less than 2.5 degrees (MotionCal's own choice):
  a toolhead that rocks while it speeds up and brakes reads as tilt, the
  same out and back (2.0 to 2.4 degrees on average on a square mount in test
  signals with a quarter of the ringing on the other axes; more rocking
  reads more). A note is added when the tilt less its uncertainty is
  above 5.7 degrees (10 % of one axis' motion on another, MotionCal's own
  choice). Information only: the suggested axes_map never depends on it.
- A move counts as seen only when it reads at least half its commanded speed
  and at least three times what the resting noise adds up to over a move that
  long (0.41.0; MotionCal's own choice). With neither X nor Y seen the answer
  is "no motion seen", with only one of them "unable to determine", both
  without a map and with a sentence that says what to do.

### B6. Capture health (all tests)

Sample rate and gaps, gravity magnitude, magnitude stability, and saturation.
Every recording keeps its raw samples so it can be re-analysed later.

Lost samples in a sweep recording (0.41.0; MotionCal's own design, not taken
from another project; details and numbers in development notes 0.41.0, GAPS):

- Klipper's and Kalico's `shaper_calibrate` take the sample rate as samples /
  time between the first and the last sample, and MotionCal's own spectrum
  did the same. A recording with samples missing in the middle therefore
  read every frequency low by the share of the time that is missing.
- The time stamps tell what is missing: a step longer than 1.5 sample
  periods (lost messages from the board, lost Beacon packets, ADXL345 read
  errors), and the count of samples against the recording's own clock (a
  chip whose buffer ran over leaves no step).
- "Serious" is more than 1 sample in 1000, the rule of the sensor check. The
  driver's error and overflow counters are stated but do not make a sweep
  serious by themselves: Klipper's "overflows" counts *possible* overflows.
- The input shaper and belt tests record a sweep with a serious loss once
  more in the same run, once only. A second recording that is complete for
  every sensor is used for all of them, so that two sensors are analysed
  from the same sweep; otherwise each sensor keeps the recording that lost
  less, and the belt results then carry `different_sweeps` so that the
  comparison between the sensors does not speak of the same motion. The
  first recording's facts go into meta.json
  (`sweep_repeats`) and into the kept recording's own info (`capture`).
- The analysis fills a gap in place (the straight line between its two ends,
  no vibration made up) so that the time axis is even again and the
  frequency axis is right; a loss without a step gets the rate of the
  undisturbed stretches. This is done when the loss is serious or one step
  lacks 0.5 ms or more (MotionCal's own choice); single samples dropped now
  and then are analysed as they always were.
- A result says in plain words when a sweep was recorded twice, and warns
  when the recording that was used still lost samples, naming the
  frequencies that were being swept meanwhile: those were not measured,
  whatever is done with the numbers.
- A recording that starts late or ends early lost the part of the sweep it
  does not cover, down to a sensor that stopped sending right after the
  sweep began (under 1000 samples inside the sweep and less than half of
  what it should hold: nearly all of it is missing).
- Not found: a chip buffer that runs over again and again through the whole
  sweep. The time stamps then follow the samples that did arrive, so
  neither the steps nor the count against the clock show it; only the
  driver's counter does (development notes 0.41.0, review-gaps).
- So a large overflow count gets a caution line of its own (card, report,
  summary, one console line) and never a second recording. The rule is
  MotionCal's own choice, not measured on a real overflowing sensor: the
  count taken as 16 samples each is more than 1 sample in 1000 of the
  recording (27 counts or more in a 131 s sweep at 3200 samples a second),
  and more than the 2 that a single overrun counts. The count is of
  possible overflows (development notes 0.41.0, GAPS2).
- The warning about a band that was not recorded adds that a peak listed
  next to it may be the edge of the gap; a loss that names no band (many
  short gaps, a loss without a step) says that a peak can read lower or at
  another frequency and that a small extra peak can be the edge of a gap.
- With two sensors, when one gives no samples the run stops as before, and
  what the sensors read before it recorded is stored first (as up to
  0.40.3, which stored each sensor's recording as it was read).
- The bed map records through the same sweep code and its analysis fills
  gaps the same way.

---

## Part C: Reports MotionCal must produce (before/after)

1. **Phase correction**: per motor and direction, displacement per harmonic
   against speed, OFF versus ON (and previous calibration versus new). A
   speed × harmonic heat map before and after. Verification change with CI.
   The stored correction (magnitude and phase against speed).
2. **Input shaper**: per axis PSD with the current shaper's response and the
   new one. A table of shapers (frequency, vibrations %, smoothing, max accel)
   comparing current and recommended. A spectrogram.
3. **Belts**: both PSDs overlaid with paired peaks, similarity and imbalance.
   Before and after for a re-tension.
4. **Vibrations**: a speed × angle heat map and energy against speed, before
   and after (phase correction off/on, or an earlier run).
5. **Axes map and capture health**.
6. **Run comparison**: any two saved runs side by side.
