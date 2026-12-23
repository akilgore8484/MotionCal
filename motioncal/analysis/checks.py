"""Accelerometer check and belt comparison."""


import numpy as np

from . import spectrum

GRAVITY = 9806.65
AXIS_NAMES = ("x", "y", "z")


def sample_rate_stats(t):
    t = np.asarray(t, dtype=float)
    if len(t) < 3:
        return {"rate": None}
    dt = np.diff(t)
    return {"rate": float((len(t) - 1) / (t[-1] - t[0])),
            "max_gap_ms": float(dt.max() * 1000.0),
            "samples": int(len(t)), "duration_s": float(t[-1] - t[0])}


def stationary(t, xyz):
    xyz = np.asarray(xyz, dtype=float)
    out = sample_rate_stats(t)
    mean = xyz.mean(axis=0)
    out["mean"] = [float(v) for v in mean]
    out["noise_rms"] = [float(v) for v in xyz.std(axis=0)]
    g = float(np.linalg.norm(mean))
    out["gravity"] = g
    out["gravity_ok"] = abs(g / GRAVITY - 1.0) < 0.1
    k = int(np.argmax(np.abs(mean)))
    out["vertical_axis"] = ("-" if mean[k] < 0 else "") + AXIS_NAMES[k]
    return out


def commanded(t, moves):
    """Commanded toolhead acceleration (x, y) at times t from trapq moves
    [{print_time, move_t, accel, x_r, y_r}]."""
    t = np.asarray(t, dtype=float)
    ax = np.zeros_like(t)
    ay = np.zeros_like(t)
    for m in moves:
        sel = (t >= m["print_time"]) & (t < m["print_time"] + m["move_t"])
        ax[sel] = m["accel"] * m["x_r"]
        ay[sel] = m["accel"] * m["y_r"]
    return ax, ay


def _smooth(x, n):
    if n <= 1:
        return x
    k = np.ones(n) / n
    return np.convolve(x, k, mode="same")


def motion(t, xyz, moves, current_map=None):
    """How the measured axes follow the commanded X and Y acceleration.

    Returns the gain of each measured axis on commanded X and on commanded Y
    (1.0 = follows exactly, -1.0 = mirrored) and a suggested axes_map when the
    current one looks wrong."""
    t = np.asarray(t, dtype=float)
    xyz = np.asarray(xyz, dtype=float)
    rate = (len(t) - 1) / (t[-1] - t[0])
    n = max(1, int(0.02 * rate))          # 20 ms: ignore ringing, keep the steps
    cx, cy = commanded(t, moves)
    X = np.column_stack([_smooth(cx, n), _smooth(cy, n), np.ones_like(t)])
    gains = []
    for i in range(3):
        coef, *_ = np.linalg.lstsq(X, _smooth(xyz[:, i] - xyz[:, i].mean(), n),
                                   rcond=None)
        gains.append([float(coef[0]), float(coef[1])])
    gains = np.array(gains)              # rows: measured x,y,z; cols: cmd x,y
    found = {}
    for j, name in enumerate(("x", "y")):
        i = int(np.argmax(np.abs(gains[:, j])))
        found[name] = {"axis": AXIS_NAMES[i], "sign": 1 if gains[i, j] > 0 else -1,
                       "gain": float(gains[i, j])}
    ok = (found["x"]["axis"] == "x" and found["x"]["sign"] > 0 and
          found["y"]["axis"] == "y" and found["y"]["sign"] > 0 and
          all(0.6 < abs(found[a]["gain"]) < 1.6 for a in ("x", "y")))
    out = {"gains": gains.tolist(), "found": found, "ok": bool(ok)}
    if not ok and current_map:
        out["suggested_axes_map"] = suggest_map(current_map, found)
    return out


def suggest_map(current_map, found, vertical=None):
    """New axes_map from the current one and what the motion check found."""
    cur = [s.strip() for s in current_map.split(",")]

    def neg(term):
        return term[1:] if term.startswith("-") else "-" + term

    new = [None, None, None]
    for printer_axis, f in found.items():
        src = cur["xyz".index(f["axis"])]
        new["xyz".index(printer_axis)] = src if f["sign"] > 0 else neg(src)
    used = {s.lstrip("-") for s in new if s}
    rest = [c for c in cur if c.lstrip("-") not in used]
    new[2] = rest[0] if rest else cur[2]
    return ",".join(new)


def belts(t_a, xyz_a, t_b, xyz_b, fmin=5.0, fmax=135.0):
    """Compare the response along the two CoreXY belt paths (A = +X+Y,
    B = +X-Y). Matched tension gives near-identical curves."""
    def psd(t, xyz, d):
        t = np.asarray(t, dtype=float)
        rate = (len(t) - 1) / (t[-1] - t[0])
        return spectrum.welch_psd(spectrum.project(np.asarray(xyz, float), d), rate)
    f, pa = psd(t_a, xyz_a, (1.0, 1.0))
    _, pb = psd(t_b, xyz_b, (1.0, -1.0))
    sel = (f >= fmin) & (f <= fmax)
    fa, a, b = f[sel], pa[sel], pb[sel]
    sim = float(np.corrcoef(a, b)[0, 1]) if a.std() and b.std() else None
    peaks_a = spectrum.find_peaks(f, pa, fmin=fmin, fmax=fmax)
    peaks_b = spectrum.find_peaks(f, pb, fmin=fmin, fmax=fmax)
    main = None
    if peaks_a and peaks_b:
        main = {"a_hz": peaks_a[0]["freq"], "b_hz": peaks_b[0]["freq"],
                "diff_hz": peaks_a[0]["freq"] - peaks_b[0]["freq"]}
    area = float(a.sum() / b.sum()) if b.sum() else None
    return {"freqs": fa, "psd_a": a, "psd_b": b, "similarity": sim,
            "main_peak": main, "energy_ratio_a_over_b": area,
            "peaks_a": peaks_a[:3], "peaks_b": peaks_b[:3]}


def belt_verdict(res):
    sim = res.get("similarity")
    mp = res.get("main_peak")
    if sim is None or mp is None:
        return "not enough signal"
    if sim > 0.9 and abs(mp["diff_hz"]) < 2.0:
        return "matched"
    if sim > 0.75 and abs(mp["diff_hz"]) < 5.0:
        return "close"
    return "check tension"
