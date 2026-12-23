"""Vibrations profile, Wobblescope standard (docs/behaviour-spec.md, B4).

The toolhead runs back and forth at a series of speeds along a set of angles
(by default the motor directions only). Only the constant-speed part of
each pass is analysed. Results:

* energy per measured angle and speed (PSD of all three axes, integrated up to
  the selected frequency range);
* a speed x angle surface. Angles that were not measured are computed from
  the motor-direction profiles: a move at angle th and speed v turns each motor
  at its own speed, and the energies of the motors at those speeds add up.
  Below the lowest measured speed a motor's energy falls linearly to zero at
  standstill, and the total is never below zero;
* speeds to avoid: peaks of the angle-averaged energy, found after smoothing
  over a fixed width in mm/s (so the speed step only sets the sampling);
* recommended speed ranges and good angle ranges: stretches at or below
  min + 30 % of the span. A range ends at its last quiet sample and must
  cover at least two steps. Angle ranges wrap around 0 degrees;
* motor resonance: the strongest peak of each motor's mean spectrum that falls
  away on both sides inside the range, with damping; a warning when the
  strongest point is at the top of the range;
* symmetry: how alike the two motor profiles are, 0..100 %;
* a warning when more than half of the energy lies above the selected range.
"""

import math

import numpy as np

from . import shaper_fit
from ..kinematics import is_corexy

SMOOTH_MM_S = 15.0
QUIET = 0.30
DEFAULT_RANGE_HZ = 1000.0


def psd(t, xyz, window_s=0.25):
    """Welch PSD (Hann, 50 % overlap) of the three axes summed."""
    t = np.asarray(t, float)
    x = np.asarray(xyz, float)
    n = len(t)
    if n < 32:
        return None, None
    fs = (n - 1) / (t[-1] - t[0])
    m = 1 << max(5, int(min(window_s * fs, n)).bit_length() - 1)
    if m > n:
        m >>= 1
    w = np.hanning(m)
    scale = 1.0 / (fs * (w ** 2).sum())
    step = m // 2
    acc = np.zeros(m // 2 + 1)
    k = 0
    for s in range(0, n - m + 1, step):
        seg = x[s:s + m] - x[s:s + m].mean(axis=0)
        sp = np.fft.rfft(seg * w[:, None], axis=0)
        acc += (np.abs(sp) ** 2).sum(axis=1)
        k += 1
    p = acc * scale / max(k, 1)
    p[1:-1] *= 2.
    return np.fft.rfftfreq(m, 1. / fs), p


def segment(t, xyz, t0, t1):
    sel = (t >= t0) & (t <= t1)
    return t[sel], xyz[sel]


def energy(freqs, p, f_range):
    sel = freqs <= f_range
    df = freqs[1] - freqs[0]
    return float(p[sel].sum() * df), float(p.sum() * df)


def _smooth_speed(speeds, vals, width):
    s = np.asarray(speeds, float)
    v = np.asarray(vals, float)
    out = np.empty_like(v)
    for i, x in enumerate(s):
        sel = np.abs(s - x) <= width / 2.
        out[i] = v[sel].mean()
    return out


def ranges(xs, vals, wrap=None):
    """Quiet stretches: vals <= min + QUIET * span, at least two samples.
    wrap: period (e.g. 360) to join a stretch that crosses the end."""
    v = np.asarray(vals, float)
    lo, hi = v.min(), v.max()
    if hi <= lo:
        return []
    quiet = v <= lo + QUIET * (hi - lo)
    runs = []
    k = 0
    while k < len(v):
        if not quiet[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(v) and quiet[j + 1]:
            j += 1
        runs.append([k, j])
        k = j + 1
    if wrap and len(runs) > 1 and runs[0][0] == 0 and runs[-1][1] == len(v) - 1:
        last = runs.pop()
        runs[0] = [last[0], runs[0][1] + len(v)]
    out = []
    for a, b in runs:
        idx = [i % len(v) for i in range(a, b + 1)]
        if len(idx) < 2:
            continue
        out.append({"from": float(xs[idx[0]]), "to": float(xs[idx[-1]]),
                    "mean": float(np.mean(v[idx]))})
    return out


def avoid(speeds, vals, width=SMOOTH_MM_S):
    """Peaks of the smoothed energy curve, standing out from the median."""
    s = np.asarray(speeds, float)
    sm = _smooth_speed(s, vals, width)
    med = float(np.median(sm))
    out = []
    for i in range(len(sm)):
        left = sm[i - 1] if i > 0 else -1
        right = sm[i + 1] if i + 1 < len(sm) else -1
        if sm[i] >= left and sm[i] > right and sm[i] > 1.5 * med:
            out.append({"speed": float(s[i]), "energy": float(sm[i]),
                        "x_median": float(sm[i] / med) if med else None})
    return out, sm


def motor_speed_factor(kin, angle_deg, motor):
    """Motor mm per toolhead mm along angle for 'a'/'b' (CoreXY) or 'x'/'y'."""
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    if is_corexy(kin):
        return abs(c + s) if motor == "a" else abs(c - s)
    return abs(c) if motor == "x" else abs(s)


def motor_angles(kin):
    return {"a": 45.0, "b": 135.0} if is_corexy(kin) else {"x": 0.0, "y": 90.0}


def surface(kin, measured, speeds, angles=None):
    """measured: {angle: [energy per speed]}. Returns (angles, E[a][s], kind
    per angle: 'measured' or 'computed')."""
    angles = list(angles if angles is not None else range(0, 360, 5))
    ma = motor_angles(kin)
    prof = {}
    for m, ang in ma.items():
        e = measured.get(ang)
        if e is None:
            e = measured.get(ang + 180.)
        if e is not None:
            f = motor_speed_factor(kin, ang, m)
            prof[m] = (np.concatenate([[0.], np.asarray(speeds) * f]),
                       np.concatenate([[0.], np.asarray(e, float)]))
    out, kind = [], []
    for a in angles:
        # a back-and-forth pass measures both a and a + 180
        key = next((k for k in measured if abs(((k - a) + 90.) % 180. - 90.)
                    < 1e-6), None)
        if key is not None:
            out.append(list(map(float, measured[key])))
            kind.append("measured")
            continue
        row = []
        for v in speeds:
            tot = 0.
            for m, (ms, me) in prof.items():
                ms_v = v * motor_speed_factor(kin, a, m)
                tot += float(np.interp(ms_v, ms, me))
            row.append(max(0., tot))
        out.append(row)
        kind.append("computed")
    return angles, out, kind


def motor_profile(freqs, psds, f_range):
    """Mean spectrum over speeds for one motor direction, its resonance and
    damping (less smoothing than Shake&Tune: 3-bin moving average)."""
    p = np.mean(np.asarray(psds, float), axis=0)
    sel = freqs <= f_range
    f, p = freqs[sel], p[sel]
    ps = np.convolve(p, np.ones(3) / 3, mode="same")
    warn = None
    peaks = shaper_fit.find_peaks(f, ps, 5.0, f[-1])
    inside = [pk for pk in peaks if pk["freq"] < f[-1] - 2 * (f[1] - f[0])]
    res = max(inside, key=lambda x: x["psd"]) if inside else None
    if int(np.argmax(ps)) >= len(ps) - 3:
        warn = ("the strongest motor vibration is at the top of the range; "
                "pick a higher range")
    if res is None and len(ps):
        k = int(np.argmax(ps))
        res = {"freq": float(f[k]), "psd": float(ps[k])}
    z = shaper_fit.damping_ratio(f, ps, res["freq"]) if res else None
    return {"freqs": f, "psd": ps, "resonance_hz": res["freq"] if res else None,
            "damping": z, "warning": warn}


def symmetry(pa, pb):
    a, b = np.asarray(pa, float), np.asarray(pb, float)
    if not a.any() or not b.any():
        return 0.
    c = float(np.dot(a, b) / math.sqrt(np.dot(a, a) * np.dot(b, b)))
    return max(0., min(1., c)) * 100.


def analyze(kin, passes, f_range=DEFAULT_RANGE_HZ):
    """passes: [{angle, speed, t, xyz}] cruise-only recordings (one or more
    per angle and speed). Returns everything the report needs."""
    by = {}
    spectra = {}
    above = []
    freqs = None
    for p in passes:
        f, ps = psd(p["t"], p["xyz"])
        if f is None:
            continue
        freqs = f if freqs is None or len(f) < len(freqs) else freqs
        e_in, e_all = energy(f, ps, f_range)
        if e_all > 0:
            above.append(1. - e_in / e_all)
        by.setdefault(p["angle"], {}).setdefault(p["speed"], []).append(e_in)
        spectra.setdefault(p["angle"], []).append((f, ps))
    if not by:
        return {"error": "no usable constant-speed segment"}
    speeds = sorted({s for a in by.values() for s in a})
    measured = {a: [float(np.mean(by[a][s])) if s in by[a] else float("nan")
                    for s in speeds] for a in by}
    for a, row in measured.items():       # fill gaps (skipped speeds)
        r = np.asarray(row)
        ok = ~np.isnan(r)
        if ok.any():
            measured[a] = list(np.interp(speeds, np.asarray(speeds)[ok], r[ok]))
    angles, surf, kind = surface(kin, measured, speeds)
    S = np.asarray(surf)
    mean_speed = S.mean(axis=0)
    mean_angle = S.mean(axis=1)
    av, smooth = avoid(speeds, mean_speed)
    profiles = {}
    for m, ang in motor_angles(kin).items():
        sp = spectra.get(ang) or spectra.get(ang + 180.)
        if sp:
            n = min(len(x[0]) for x in sp)
            profiles[m] = motor_profile(sp[0][0][:n], [x[1][:n] for x in sp],
                                        f_range)
    sym = None
    if len(profiles) == 2:
        a, b = list(profiles.values())
        n = min(len(a["psd"]), len(b["psd"]))
        sym = symmetry(a["psd"][:n], b["psd"][:n])
    warnings = []
    frac_above = float(np.mean(above)) if above else 0.
    if frac_above > 0.5:
        warnings.append("%.0f %% of the vibration lies above %.0f Hz; pick a "
                        "higher frequency range" % (100 * frac_above, f_range))
    for m, p in profiles.items():
        if p.get("warning"):
            warnings.append("motor %s: %s" % (m, p["warning"]))
    return {"speeds": speeds, "measured": {str(a): v for a, v in
                                           measured.items()},
            "angles": angles, "surface": surf, "kind": kind,
            "energy_vs_speed": list(map(float, mean_speed)),
            "energy_vs_speed_smooth": list(map(float, smooth)),
            "energy_vs_angle": list(map(float, mean_angle)),
            "avoid": av, "speed_ranges": ranges(speeds, smooth),
            "angle_ranges": ranges(angles, mean_angle, wrap=360.),
            "motor_profiles": profiles, "symmetry_pct": sym,
            "f_range": f_range, "energy_above_range": frac_above,
            "warnings": warnings}
