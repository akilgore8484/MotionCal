"""Axes map and capture health, Wobblescope standard (docs/behaviour-spec.md,
B5 and B6).

Axes map: one move along printer X, one along Y, one along Z, each with a
rest before and after. The samples arrive already transformed by the
configured axes_map, so what is found is relative to it, and the suggestion
is composed with the current map.

* The resting reading is measured before and after the move separately and
  removed as a straight line across the move (the toolhead settles at a
  slightly different tilt).
* The acceleration is integrated to velocity; each measured axis' peak is
  capped at what the move could reach (1.5x its commanded peak speed), so a
  segment without motion counts for no more than that.
* Each printer axis maps to the measured axis with the largest peak velocity,
  signed by its direction. Confidence = 1 - second / first, averaged over the
  axes that were measured (not the computed one).
* Two printer axes on the same measured axis: "unable to determine", no
  suggestion. Every move looks like noise: "no motion seen". A Z move much
  weaker than the X/Y moves (bed moves in Z) takes Z from gravity when X and Y
  agree with it. A mirror image (determinant -1) is reported, with the same
  map, as a wiring/mounting warning.
* Noise verdict: resting noise RMS against the test acceleration, Fine up to
  30 %, High up to 60 %, Too high above.

Capture health per recording: sample rate and gaps, gravity within 20 % of
9.81 m/s^2 at rest, magnitude stability (0.5 s means vary < 1 % of their mean,
healthy chips stay under 0.25 %), saturation.
"""


import numpy as np

G = 9806.65
AX = "xyz"
FULL_SCALE = 16 * G          # ADXL345 / LIS2DW at their widest range


def _baseline(t, a, t0, t1, rest=0.3):
    before = (t >= t0 - rest) & (t < t0)
    after = (t > t1) & (t <= t1 + rest)
    if before.sum() < 5:
        b0 = a[after].mean(axis=0) if after.sum() >= 5 else a.mean(axis=0)
    else:
        b0 = a[before].mean(axis=0)
    b1 = a[after].mean(axis=0) if after.sum() >= 5 else b0
    sel = (t >= t0) & (t <= t1)
    u = (t[sel] - t0) / max(t1 - t0, 1e-9)
    return sel, b0 + np.outer(u, b1 - b0)


def move_signature(t, xyz, t0, t1, peak_speed):
    """Peak velocity (mm/s) per measured axis during [t0, t1], signed."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    sel, base = _baseline(t, a, t0, t1)
    if sel.sum() < 5:
        return None
    acc = a[sel] - base
    dt = np.diff(t[sel], prepend=t[sel][0])
    vel = np.cumsum(acc * dt[:, None], axis=0)
    cap = 1.5 * peak_speed
    out = []
    for i in range(3):
        k = int(np.argmax(np.abs(vel[:, i])))
        v = float(vel[k, i])
        out.append(max(-cap, min(cap, v)))
    return out


def analyze(t, xyz, moves, test_accel, current_map="x,y,z", bed_z=None):
    """moves: {"x"/"y"/"z": (t_start, t_end, peak_speed, sign)} forward moves.
    Returns the map found and a suggested axes_map (or the reason there is
    none)."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    sig = {}
    for ax, (t0, t1, vpk, sgn) in moves.items():
        s = move_signature(t, a, t0, t1, vpk)
        if s is not None:
            sig[ax] = [sgn * v for v in s]
    # resting noise and gravity from the first rest
    first = min(m[0] for m in moves.values())
    rest = a[t < first]
    rest = rest if len(rest) > 20 else a[:max(20, len(a) // 20)]
    noise = float(np.sqrt(np.mean(np.sum((rest - rest.mean(axis=0)) ** 2,
                                         axis=1))))
    grav = rest.mean(axis=0)
    ratio = noise / test_accel if test_accel else None
    noise_verdict = ("Fine" if ratio is not None and ratio <= .30 else
                     "High" if ratio is not None and ratio <= .60 else
                     "Too high")
    out = {"signatures": sig, "noise_rms": noise, "noise_ratio": ratio,
           "noise_verdict": noise_verdict, "gravity": grav.tolist(),
           "warnings": []}
    peaks = {ax: max(abs(v) for v in s) for ax, s in sig.items()}
    moved = {ax: p for ax, p in peaks.items()
             if p > max(2.0, 0.1 * moves[ax][2])}   # real motion, not drift
    if not moved:
        out.update(result="no motion seen", suggested=None)
        return out
    found, conf = {}, {}
    for ax in ("x", "y", "z"):
        if ax not in moved:
            continue
        s = np.abs(sig[ax])
        order = np.argsort(s)[::-1]
        i = int(order[0])
        found[ax] = (AX[i], 1 if sig[ax][i] > 0 else -1)
        conf[ax] = float(1. - s[order[1]] / s[i]) if s[i] > 0 else 0.
    computed = []
    # Z on a bed-Z printer: much weaker than X/Y -> from gravity
    xy_peak = max(moved.get("x", 0.), moved.get("y", 0.))
    if ("z" not in found or bed_z or moved.get("z", 0.) < 0.2 * xy_peak) \
            and "x" in found and "y" in found:
        gi = int(np.argmax(np.abs(grav)))
        if abs(abs(grav[gi]) / G - 1.) < .2 and \
                AX[gi] not in (found["x"][0], found["y"][0]):
            found["z"] = (AX[gi], 1 if grav[gi] > 0 else -1)
            conf.pop("z", None)
            computed.append("z")
    used = [f[0] for f in found.values()]
    if len(set(used)) < len(used):
        out.update(result="unable to determine", suggested=None,
                   found={k: "%s%s" % ("-" if v[1] < 0 else "", v[0])
                          for k, v in found.items()},
                   reason="two printer axes read on the same measured axis")
        return out
    if len(found) == 2:      # complete the third from the other two
        missing = next(x for x in AX if x not in found)
        free = next(x for x in AX if x not in used)
        sign = 1
        found[missing] = (free, sign)
        computed.append(missing)
    M = np.zeros((3, 3))
    for p_ax, (m_ax, sgn) in found.items():
        M[AX.index(p_ax), AX.index(m_ax)] = sgn
    det = float(np.linalg.det(M))
    if det < 0 and computed:
        # a computed axis takes the sign that makes a proper rotation
        c = computed[0]
        m_ax, sgn = found[c]
        found[c] = (m_ax, -sgn)
        M[AX.index(c), AX.index(m_ax)] *= -1
        det = -det
    if det < 0:
        out["warnings"].append("the chip reads as a mirror image of itself; "
                               "check its wiring and how it is mounted")
    cur = [s.strip() for s in current_map.split(",")]

    def neg(term):
        return term[1:] if term.startswith("-") else "-" + term
    new = []
    for p_ax in AX:
        m_ax, sgn = found[p_ax]
        src = cur[AX.index(m_ax)]
        new.append(src if sgn > 0 else neg(src))
    measured_conf = [conf[a] for a in conf if a not in computed]
    mean_conf = float(np.mean(measured_conf)) if measured_conf else 0.
    if mean_conf < .5:
        out["warnings"].append("low detection confidence (%.0f %%)"
                               % (100 * mean_conf))
    identity = all(found[a] == (a, 1) for a in AX)
    out.update(result="ok", found={k: "%s%s" % ("-" if v[1] < 0 else "", v[0])
                                   for k, v in found.items()},
               computed=computed, confidence=conf, mean_confidence=mean_conf,
               current=current_map, suggested=",".join(new),
               change_needed=not identity)
    return out


def health(t, xyz, still=False):
    """Capture health of one recording. still: the toolhead did not move
    (gravity and stability are judged only then)."""
    t = np.asarray(t, float)
    a = np.asarray(xyz, float)
    out = {"notes": [], "degraded": False}
    if len(t) < 10:
        out.update(degraded=True, notes=["no samples"])
        return out
    dt = np.diff(t)
    med = float(np.median(dt))
    out["rate"] = 1. / med if med > 0 else None
    gaps = int(np.sum(dt > 2.5 * med))
    out["gaps"] = gaps
    out["max_gap_ms"] = float(dt.max() * 1000.)
    if gaps:
        out["notes"].append("%d gap(s) in the data, longest %.1f ms"
                            % (gaps, out["max_gap_ms"]))
    sat = int(np.sum(np.abs(a) > 0.98 * FULL_SCALE))
    out["saturated"] = sat
    if sat:
        out["notes"].append("%d sample(s) at the chip's full scale" % sat)
        out["degraded"] = True
    if still:
        mag = np.linalg.norm(a, axis=1)
        g = float(mag.mean())
        out["gravity"] = g
        if abs(g / G - 1.) > .2:
            out["notes"].append("gravity reads %.2f m/s^2 (expected 9.81 "
                                "within 20 %%)" % (g / 1000.))
            out["degraded"] = True
        n = int(round(0.5 / med)) if med > 0 else 0
        if n and len(mag) >= 2 * n:
            means = [mag[i:i + n].mean() for i in range(0, len(mag) - n + 1, n)]
            var = (max(means) - min(means)) / np.mean(means)
            out["stability_pct"] = float(100. * var)
            if var > .01:
                out["notes"].append("reading rises and falls by %.2f %% of "
                                    "its mean (healthy < 0.25 %%): unstable "
                                    "supply, wiring or chip" % (100. * var))
                out["degraded"] = True
    return out
