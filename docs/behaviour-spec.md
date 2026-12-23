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
  - Damping ratio comes from the −50 % width of the main peak (Shake&Tune uses
    70 %). The width stops where the spectrum rises again by ≥ 10 % of the
    main peak. A longer window is used when the sweep rate is known and slow
    enough.
  - A shaper whose formula is invalid at the estimated damping
    (3hump_ei > 0.2, 2hump_ei > 0.3) is listed with a warning and left out.
  - Peak markers at 5 % of max and "matters" at 12 % (the same as
    Shake&Tune). Less smoothing, so more weak peaks.
  - Spectrogram: zero-safe (silent stretches) and "flat" for no signal.
- Output: [input_shaper] lines per chip, the shaper table, and warnings.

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

### B6. Capture health (all tests)

Sample rate and gaps, gravity magnitude, magnitude stability, and saturation.
Every recording keeps its raw samples so it can be re-analysed later.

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
