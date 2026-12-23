"""Motor-harmonic measurement (order tracking) for one constant-speed stroke.

A stepper's position error repeats once per electrical period (4 full steps).
Its harmonics H1, H2, H4, H8 therefore sit at fixed *orders* of the motor's
electrical angle, not at fixed frequencies. MotionCal computes the electrical
angle of every accelerometer sample from the stepper's own step position at
that sample's time, and demodulates the acceleration against that angle
(a lock-in amplifier in the angle domain). Small speed errors then do not smear
the result, and components that are not locked to the motor (resonances,
fans, aliases of other sources) average out.

Written for MotionCal; the method is standard order tracking.
"""

import math

import numpy as np

HARMONICS = (1, 2, 4, 8)
# Orders between the motor harmonics: the motor puts nothing there, so their
# level is the noise floor of the same measurement.
NOISE_ORDERS = (1.25, 1.5, 1.75, 2.25, 2.5, 2.75, 3.25, 3.5, 3.75, 4.5, 5.5,
                6.5, 7.5)
# Noise is taken as the median over the noise orders (robust to one order
# carrying an alias), scaled to RMS: for Gaussian noise |lock-in| is
# Rayleigh distributed and RMS / median = 1 / sqrt(ln 2) = 1.2011.
RAYLEIGH_RMS_OVER_MEDIAN = 1.2011
# Orders next to a harmonic (h - 0.5 .. h + 0.5, the harmonic itself left
# out): the noise the measurement carries right where that harmonic is read
# (0.41.0, for phase calibration; see motioncal/phase/calibrate.py). The noise
# of a real printer is not the same at every frequency: a frame resonance or
# a fan next to one harmonic disturbs that harmonic and not the others, and
# the one figure above (a median over orders 1.25 to 7.5) cannot show it.
NEAR_OFFSETS = (0.25, 0.375, 0.5)
# The largest of those readings is left out before they are combined (see
# near_level). A steady tone that is not the motor's (a fan, a ringing frame
# mode) sitting on ONE of the orders next to a harmonic does not disturb the
# harmonic, but with all readings in the figure it made the figure 60 to 95
# times the real scatter of the harmonic (0.41.0 review, time-domain test),
# and a figure that large switches the calibration's residual gate off.
# Broad noise (a resonance that raises all the neighbours) stays in.
NEAR_DROP = 1
FMAX_FRACTION = 0.375     # usable band of a 3.2 kHz accelerometer (~1.2 kHz)
SPEED_TOLERANCE = 0.02    # cruise = within 2 % of the target speed
TRIM = 0.1                # drop 10 % of the cruise at each end
ALIAS_ORDERS = range(1, 17)
DIRECTIONS = ("along", "across", "z")


def electrical_angle(mcu_pos, period_steps, offset=0):
    """Unwrapped electrical angle (rad) from MCU step positions.

    Not reduced modulo 2*pi: the noise orders (1.5, 2.5, ...) are not integer
    and would see a jump at every wrap."""
    p = np.asarray(mcu_pos, dtype=float) + (offset % period_steps)
    return 2.0 * math.pi * p / period_steps


def speed_from_position(t, pos_mm, half_window):
    """Speed (mm/s) at every sample from the step position, averaged over
    +/- half_window seconds (one step is coarse at low speed)."""
    t = np.asarray(t, dtype=float)
    pos = np.asarray(pos_mm, dtype=float)
    lo = np.interp(t - half_window, t, pos)
    hi = np.interp(t + half_window, t, pos)
    span = np.minimum(t + half_window, t[-1]) - np.maximum(t - half_window, t[0])
    span = np.where(span > 0, span, np.nan)
    return (hi - lo) / span


def cruise_indices(t, pos_mm, speed, sign, period_mm, tolerance=SPEED_TOLERANCE,
                   trim=TRIM):
    """Sample indices where the motor runs at +/-speed in direction `sign`.

    Returns the longest contiguous run, trimmed at both ends."""
    # Average over a whole number of electrical periods (at least 10 ms).
    # Phase correction makes the commanded speed wobble once or more per
    # period; over a window that is not a whole number of periods part of
    # that wobble survives (up to 2.3 % seen at 92 mm/s) and the 2 % test
    # below would cut the cruise into pieces.
    periods = max(1, int(math.ceil(0.010 * speed / period_mm - 1e-9)))
    half = 0.5 * periods * period_mm / speed
    v = speed_from_position(t, pos_mm, half)
    ok = np.abs(sign * v - speed) <= tolerance * speed
    idx = np.flatnonzero(ok)
    if len(idx) == 0:
        return idx
    breaks = np.flatnonzero(np.diff(idx) > 1)
    starts = np.concatenate([[0], breaks + 1])
    ends = np.concatenate([breaks, [len(idx) - 1]])
    k = int(np.argmax(ends - starts))
    run = idx[starts[k]:ends[k] + 1]
    cut = int(trim * len(run))
    return run[cut:len(run) - cut] if cut else run


def lockin(signal, theta, orders):
    """Complex amplitude of each order of `theta` in `signal`.

    Hann-weighted to suppress leakage from the cruise not spanning a whole
    number of periods. |result| is the amplitude of a sinusoid at that order.
    """
    a = np.asarray(signal, dtype=float)
    th = np.asarray(theta, dtype=float)
    n = len(a)
    w = 0.5 - 0.5 * np.cos(2.0 * math.pi * (np.arange(n) + 0.5) / n)
    sw = w.sum()
    a = a - (w * a).sum() / sw
    return {q: 2.0 * (w * a * np.exp(-1j * q * th)).sum() / sw for q in orders}


def disp_um(accel_amp, freq):
    """Displacement amplitude (um) of a sinusoid with acceleration amplitude
    accel_amp (mm/s^2) at freq (Hz)."""
    if freq <= 0:
        return float("nan")
    return 1000.0 * accel_amp / (2.0 * math.pi * freq) ** 2


def alias_hits(h, fe, fs, periods):
    """Higher motor orders whose alias (sampling at fs) lands on order h within
    the lock-in resolution. Reported, not excluded: the lock-in against the
    true step angle rejects most of them, but the cell is flagged."""
    tol = max(2.0 / max(periods, 1.0), 0.01)
    hits = []
    for k in ALIAS_ORDERS:
        f = k * fe
        if f <= fs / 2.0:
            continue
        fa = abs(f - round(f / fs) * fs)
        if abs(fa / fe - h) < tol:
            hits.append(k)
    return hits


def near_orders(h, fe, fs, periods, fmax):
    """The orders next to harmonic h used for its own noise figure: inside
    the usable band, and not one an aliased motor harmonic lands on (unless
    that leaves fewer than three)."""
    qs = [h + s * o for o in NEAR_OFFSETS for s in (-1., 1.)]
    qs = [q for q in qs if q > 0 and q * fe <= fmax]
    clean = [q for q in qs if not alias_hits(q, fe, fs, periods)]
    return clean if len(clean) >= 3 else qs


def near_level(readings):
    """One noise figure (RMS scale) from the lock-in sizes |c| at the orders
    next to a harmonic: the largest is left out (NEAR_DROP), and the RMS of
    the rest is scaled so that even noise still reads its true RMS.

    The scale is exact for Gaussian noise: |c|^2 is then exponentially
    distributed, and the mean of the n - 1 smallest of n such values is
    (n - H_n) / (n - 1) of their common mean, H_n = 1 + 1/2 + ... + 1/n
    (six orders: 0.71, scale 1.187). With fewer than three readings nothing
    is left out. One tone on one neighbouring order is taken out whole; two
    tones, or noise that is high on all the neighbours, stay in."""
    v = sorted(float(x) for x in readings)
    n = len(v)
    if n == 0:
        return 0.0
    if n < 3 or not NEAR_DROP:
        return math.sqrt(sum(x * x for x in v) / n)
    kept = v[:n - 1]
    h_n = sum(1.0 / k for k in range(1, n + 1))
    return math.sqrt(sum(x * x for x in kept) / (n - h_n))


def analyze_stroke(t, xyz, mcu_pos, *, step_dist, period_steps, u_xy, speed,
                   sign, phase_offset=0, harmonics=HARMONICS,
                   fmax_fraction=FMAX_FRACTION, near_noise=False):
    """Measure the motor harmonics in one direction of one recorded stroke.

    t: sample times (s); xyz: (n,3) acceleration in printer axes (mm/s^2);
    mcu_pos: the measured stepper's MCU position at each sample;
    u_xy: toolhead displacement per mm of this motor (x, y);
    speed: motor speed (mm/s); sign: +1 / -1 motor direction.
    near_noise: also give, per measured harmonic, the noise along the motor
    direction at the orders next to it ("noise_near": {str(h): mm/s^2 RMS},
    see near_level).
    """
    t = np.asarray(t, dtype=float)
    xyz = np.asarray(xyz, dtype=float)
    mcu = np.asarray(mcu_pos, dtype=float)
    period_mm = period_steps * step_dist
    pos = mcu * step_dist
    out = {"speed": float(speed), "sign": int(sign), "ok": False}
    if len(t) < 50:
        out["reason"] = "too few samples"
        return out
    fs = (len(t) - 1) / (t[-1] - t[0])
    out["fs"] = float(fs)
    idx = cruise_indices(t, pos, speed, sign, period_mm)
    fe = speed / period_mm
    periods = (len(idx) / fs * fe) if len(idx) else 0.0
    out.update(fe=float(fe), cruise_s=float(len(idx) / fs), periods=float(periods))
    if periods < 15 or len(idx) < 64:
        out["reason"] = "cruise too short (%.1f electrical periods)" % periods
        return out
    tt = t[idx]
    measured_speed = abs((pos[idx][-1] - pos[idx][0]) / (tt[-1] - tt[0]))
    out["measured_speed"] = float(measured_speed)
    theta = electrical_angle(mcu[idx], period_steps, phase_offset)
    u = np.asarray(u_xy[:2], dtype=float)
    e = u / np.linalg.norm(u)
    acc = xyz[idx]
    sig = {"along": acc[:, 0] * e[0] + acc[:, 1] * e[1],
           "across": -acc[:, 0] * e[1] + acc[:, 1] * e[0],
           "z": acc[:, 2]}
    fmax = fmax_fraction * fs
    meas = [h for h in harmonics if h * fe <= fmax]
    noise_all = [q for q in NOISE_ORDERS if q * fe <= fmax]
    # a noise order that an aliased motor harmonic lands on is not noise
    noise_q = [q for q in noise_all if not alias_hits(q, fe, fs, periods)]
    if len(noise_q) < 3:
        noise_q = noise_all
    out["measured"] = meas
    out["omitted"] = {str(h): "above %.0f Hz usable band" % fmax
                      for h in harmonics if h not in meas}
    hs = {}
    rss = {}
    noise_acc = {}
    for d in DIRECTIONS:
        c = lockin(sig[d], theta, list(meas) + noise_q)
        nz = [abs(c[q]) for q in noise_q]
        noise_acc[d] = (float(np.median(nz)) * RAYLEIGH_RMS_OVER_MEDIAN
                        if nz else 0.0)
        tot = 0.0
        for h in meas:
            f = h * fe
            amp = abs(c[h])
            dd = disp_um(amp, f)
            entry = hs.setdefault(str(h), {"freq": float(f)})
            entry[d] = {"accel": float(amp), "um": float(dd),
                        "phase": float(np.angle(c[h])),
                        "snr": float(amp / noise_acc[d]) if noise_acc[d] else None}
            tot += dd * dd
        rss[d] = float(math.sqrt(tot))
    for h in meas:
        hits = alias_hits(h, fe, fs, periods)
        if hits:
            hs[str(h)]["alias_from"] = hits
    # Noise floor expressed as displacement at each harmonic's frequency, RSS
    # over the measured harmonics (comparable to the 'rss' figures).
    noise_um = {}
    for d in DIRECTIONS:
        noise_um[d] = float(math.sqrt(sum(
            disp_um(noise_acc[d], h * fe) ** 2 for h in meas))) if meas else 0.0
    out.update(ok=True, harmonics=hs, rss_um=rss, noise_um=noise_um,
               noise_accel=noise_acc,
               snr=float(rss["along"] / noise_um["along"])
               if noise_um["along"] else None)
    if near_noise:
        near = {}
        for h in meas:
            qs = near_orders(h, fe, fs, periods, fmax)
            c = lockin(sig["along"], theta, qs) if qs else {}
            # an RMS (noise that is high all around the harmonic belongs
            # in the figure) with the single largest reading left out (a
            # tone on one neighbouring order does not)
            near[str(h)] = (near_level([abs(c[q]) for q in qs]) if qs
                            else noise_acc["along"])
        out["noise_near"] = near
    return out
