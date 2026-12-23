"""Test-motion planning.

The shaper test is a chirp of square-wave acceleration: each move accelerates
for a quarter period and decelerates for a quarter period (a triangular speed
profile that ends at rest), and consecutive moves reverse direction. The drive
frequency rises at `hz_per_sec`. Peak acceleration is accel_per_hz * f, so the
peak speed (accel_per_hz / 4) is the same at every frequency.

The plan is a pure function so the Klipper module and the simulator run the
same moves.
"""


import math

import numpy as np


class PlanError(Exception):
    pass


def plan_sweep(fmin=5.0, fmax=135.0, accel_per_hz=60.0, hz_per_sec=1.0):
    moves = []
    t = 0.0
    f = fmin
    sign = 1
    while f <= fmax:
        tau = 0.25 / f
        accel = accel_per_hz * f
        dist = accel * tau * tau
        moves.append({"t0": t, "dur": 2 * tau, "sign": sign, "accel": accel,
                      "dist": dist, "peak_speed": accel * tau, "freq": f})
        t += 2 * tau
        f += hz_per_sec * 2 * tau
        sign = -sign
    return moves


def plan_summary(moves):
    accel = max(m["accel"] for m in moves)
    speed = max(m["peak_speed"] for m in moves)
    excursion = max(m["dist"] for m in moves)
    return {"moves": len(moves), "duration_s": moves[-1]["t0"] + moves[-1]["dur"],
            "max_accel": accel, "max_speed": speed, "max_excursion_mm": excursion,
            "fmin": moves[0]["freq"], "fmax": moves[-1]["freq"]}


def check_plan(moves, center, direction, axes_limits, max_velocity):
    """Raise PlanError if the plan leaves the configured axis limits."""
    s = plan_summary(moves)
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    for i, axis in enumerate(("x", "y")):
        lim = axes_limits.get(axis)
        if lim is None or abs(d[i]) < 1e-9:
            continue
        lo = center[i] - s["max_excursion_mm"] * abs(d[i])
        hi = center[i] + s["max_excursion_mm"] * abs(d[i])
        if lo < lim["min"] or (lim["max"] is not None and hi > lim["max"]):
            raise PlanError("Test around %s=%.1f leaves the %s limits %s..%s"
                            % (axis, center[i], axis, lim["min"], lim["max"]))
    if max_velocity is not None and s["max_speed"] > max_velocity:
        raise PlanError("Test speed %.1f mm/s exceeds max_velocity %.1f"
                        % (s["max_speed"], max_velocity))
    return s


def commanded_acceleration(moves, rate):
    """Sample the commanded acceleration (along the test direction) at `rate`."""
    total = moves[-1]["t0"] + moves[-1]["dur"]
    t = np.arange(0.0, total, 1.0 / rate)
    a = np.zeros_like(t)
    starts = np.array([m["t0"] for m in moves])
    idx = np.searchsorted(starts, t, side="right") - 1
    for k in np.unique(idx):
        m = moves[k]
        sel = idx == k
        local = t[sel] - m["t0"]
        half = m["dur"] / 2
        a[sel] = np.where(local < half, 1.0, -1.0) * m["accel"] * m["sign"]
    return t, a


# -- sweep with a slow carrier motion (Klipper v0.13+ behaviour) -------------------
#
# Klipper's resonance test adds a slow back-and-forth motion to the vibration:
# a square-wave acceleration of +-sweeping_accel with period sweeping_period.
# The toolhead then keeps travelling a few centimetres while it vibrates, so
# the belts and bearings are measured moving, not stuck at one spot.
#
# Phasing, so that the slow motion stays centred on the start point: with
# P the period and A the slow acceleration, the slow velocity is a triangle
# wave between -A*P/4 and +A*P/4. Starting from rest at the centre, the first
# stretch lasts s*P and the second (s + 1/4)*P with s = sqrt(2)/8: after them
# the velocity is -A*P/4 and the position is A*P^2*(s^2 - 1/32) = 0. From then
# on the sign flips every P/2. The slow excursion is +-A*P^2/32.

def _carrier_flips(period, duration):
    s = math.sqrt(2.) / 8.
    t = s * period
    out = [t]
    t += (s + .25) * period
    while t < duration:
        out.append(t)
        t += .5 * period
    return out


def plan_profile(fmin=5.0, fmax=135.0, accel_per_hz=60.0, hz_per_sec=1.0,
                 sweeping_accel=400.0, sweeping_period=1.2):
    """Piecewise-constant acceleration along the test direction:
    [(duration, accel, freq)]. The vibration is the same square wave as
    plan_sweep; the carrier is added when sweeping_period > 0."""
    pulses = []                      # (t_end, accel, freq)
    t, f, sign = 0., fmin, 1.
    while f <= fmax + 1e-6:
        q = .25 / f
        a = accel_per_hz * f
        t += q
        pulses.append((t, sign * a, f))
        t += q
        pulses.append((t, -sign * a, f))
        f += 2. * q * hz_per_sec
        sign = -sign
    total = t
    carrier = bool(sweeping_period and sweeping_accel)
    flips = _carrier_flips(sweeping_period, total) if carrier else []
    segs = []
    t0, csign, k = 0., 1., 0
    for t_end, a, f in pulses:
        while k < len(flips) and flips[k] < t_end - 1e-9:
            if flips[k] > t0 + 1e-9:
                segs.append((flips[k] - t0, a + csign * sweeping_accel
                             if carrier else a, f))
                t0 = flips[k]
            csign = -csign
            k += 1
        if t_end > t0 + 1e-9:
            segs.append((t_end - t0, a + (csign * sweeping_accel if carrier
                                          else 0.), f))
            t0 = t_end
    return segs


def profile_summary(segs):
    v = x = t = 0.
    vmax = xmax = amax = 0.
    xmin = 0.
    for dt, a, _ in segs:
        if abs(a) > 1e-9 and v * (v + a * dt) < 0:      # turning point inside
            xt = x - v * v / (2. * a)
            xmax, xmin = max(xmax, xt), min(xmin, xt)
        x += v * dt + .5 * a * dt * dt
        v += a * dt
        t += dt
        vmax = max(vmax, abs(v))
        amax = max(amax, abs(a))
        xmax, xmin = max(xmax, x), min(xmin, x)
    return {"moves": len(segs), "duration_s": t, "max_accel": amax,
            "max_speed": vmax, "max_excursion_mm": max(xmax, -xmin),
            "end_speed": v, "end_offset_mm": x,
            "fmin": segs[0][2], "fmax": segs[-1][2]}


def check_profile(segs, center, direction, axes_limits, max_velocity,
                  margin=2.0):
    """Raise PlanError if the profile leaves the axis limits or max_velocity."""
    s = profile_summary(segs)
    d = np.asarray(direction, dtype=float)
    d = d / np.linalg.norm(d)
    reach = s["max_excursion_mm"] + margin
    for i, axis in enumerate(("x", "y")):
        lim = axes_limits.get(axis)
        if lim is None or abs(d[i]) < 1e-9:
            continue
        lo, hi = center[i] - reach * abs(d[i]), center[i] + reach * abs(d[i])
        if lo < lim["min"] or (lim["max"] is not None and hi > lim["max"]):
            raise PlanError("Test around %s=%.1f needs %.0f mm each way and "
                            "leaves the %s limits %s..%s"
                            % (axis, center[i], reach * abs(d[i]), axis,
                               lim["min"], lim["max"]))
    if max_velocity is not None and s["max_speed"] > max_velocity:
        raise PlanError("Test speed %.1f mm/s exceeds max_velocity %.1f"
                        % (s["max_speed"], max_velocity))
    return s


def profile_moves(segs, stop_accel=1000.0):
    """Turn the profile into straight moves along the test direction:
    [(offset_mm, start_speed, top_speed, accel)], offset measured from the
    start point. A segment that reverses is split at its turning point, and a
    final move brings the toolhead to rest."""
    out = []
    v = x = 0.
    for dt, a, _ in segs:
        if abs(a) < 1e-9:
            if abs(v) > 1e-9:
                x += v * dt
                out.append((x, abs(v), abs(v), stop_accel))
            continue
        v1 = v + a * dt
        if abs(v1) < 1e-9:
            v1 = 0.
        if v * v1 < 0:
            x += -v * v / (2. * a)
            out.append((x, abs(v), abs(v), abs(a)))
            x += v1 * v1 / (2. * a)
            out.append((x, 0., abs(v1), abs(a)))
        else:
            x += (v1 * v1 - v * v) / (2. * a)
            out.append((x, abs(v), max(abs(v), abs(v1)), abs(a)))
        v = v1
    if abs(v) > 1e-9:
        x += math.copysign(v * v / (2. * stop_accel), v)
        out.append((x, abs(v), abs(v), stop_accel))
    return out


# -- did the printer run the sweep as planned? ------------------------------------
TAIL_S = 4.0          # seconds at the end of the sweep that are checked
TAIL_RATIO = 0.97     # a planned acceleration counts as held back below this


def tail_floor(segs, seconds=TAIL_S):
    """Smallest acceleration (mm/s^2, magnitude) planned in the last `seconds`
    of the profile, where the sweep is at its highest frequencies and so at
    its highest accelerations. None when there is nothing to compare."""
    left, vals = seconds, []
    for dt, a, _ in reversed(segs):
        if left <= 0.:
            break
        left -= dt
        if abs(a) > 1e-6:
            vals.append(abs(a))
    return min(vals) if vals else None


def held_back(accels, floor, ratio=TAIL_RATIO):
    """accels: the accelerations Klipper actually planned at the end of the
    sweep. Returns the lowest one when it is clearly under what the sweep
    asked for (the printer limited it), else None."""
    mags = [abs(a) for a in accels if abs(a) > 1e-6]
    if not mags or not floor:
        return None
    low = min(mags)
    return low if low < ratio * floor else None
