# MotionCal phase verification statistics
#
# Independent of the calibration: interleaved correction OFF/ON passes at a
# set of speeds, in random order, repeated. Per speed and repeat the two
# directions are averaged; the change is the geometric mean of the paired
# ON/OFF ratios with a 95 % confidence interval over the repeats.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math
import random

import numpy as np

# two-sided 95 % Student t quantiles by degrees of freedom
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
       7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


def default_speeds(period_mm, n=10, f_lo=12.5, f_hi=350.):
    r = (f_hi / f_lo) ** (1. / (n - 1))
    return [round(period_mm * f_lo * r ** i, 1) for i in range(n)]


def schedule(speeds, repeats, seed=None):
    """[(speed, repeat, arm)] with each (speed, repeat) block holding OFF and
    ON in random order, and the blocks in random order."""
    rng = random.Random(seed)
    blocks = [(v, k) for k in range(repeats) for v in speeds]
    rng.shuffle(blocks)
    out = []
    for v, k in blocks:
        arms = ["off", "on"]
        rng.shuffle(arms)
        out += [(v, k, a) for a in arms]
    return out


def ratio_ci(ratios):
    """Geometric mean of ratios with 95 % CI (as fractional change)."""
    lr = [math.log(r) for r in ratios if r and r > 0 and math.isfinite(r)]
    if not lr:
        return None, (None, None)
    m = float(np.mean(lr))
    if len(lr) < 2:
        return math.exp(m) - 1., (None, None)
    s = float(np.std(lr, ddof=1)) / math.sqrt(len(lr))
    t = T95.get(len(lr) - 1, 1.96)
    return math.exp(m) - 1., (math.exp(m - t * s) - 1., math.exp(m + t * s) - 1.)


FLOOR = 2.0     # "at the noise floor": off and on both under FLOOR x noise


def summarize(rows, metric, noise_metric=None):
    """rows: [{speed, repeat, arm, dirs: {"pos": {metric: x}, "neg": ...}}].
    Returns per-speed results and the log-speed area headline.

    With noise_metric, each speed also carries the measurement's own noise
    and "floor": True where the level with the correction off and on are both
    within FLOOR x that noise. A change between two readings of noise says
    nothing about the correction, so such a speed is not named the weakest."""
    by, nz = {}, {}
    for r in rows:
        vals = [r["dirs"][d][metric] for d in r["dirs"]
                if r["dirs"][d].get(metric) is not None]
        if not vals:
            continue
        by.setdefault(r["speed"], {}).setdefault(r["repeat"], {})[r["arm"]] = \
            float(np.mean(vals))
        if noise_metric:
            nz.setdefault(r["speed"], []).extend(
                r["dirs"][d][noise_metric] for d in r["dirs"]
                if r["dirs"][d].get(noise_metric) is not None)
    speeds = []
    for v in sorted(by):
        reps = by[v]
        pairs = [(x["off"], x["on"]) for x in reps.values()
                 if "off" in x and "on" in x and x["off"] > 0]
        if not pairs:
            continue
        change, ci = ratio_ci([on / off for off, on in pairs])
        row = {"speed": v, "off": float(np.mean([p[0] for p in pairs])),
               "on": float(np.mean([p[1] for p in pairs])),
               "change": change, "ci": list(ci), "repeats": len(pairs)}
        if nz.get(v):
            row["noise"] = float(np.mean(nz[v]))
            row["floor"] = bool(row["off"] <= FLOOR * row["noise"]
                                and row["on"] <= FLOOR * row["noise"])
        speeds.append(row)
    head = None
    if len(speeds) >= 2:
        x = [math.log(s["speed"]) for s in speeds]
        area = lambda key: float(np.trapezoid([s[key] for s in speeds], x)) \
            if hasattr(np, "trapezoid") else float(np.trapz(
                [s[key] for s in speeds], x))
        off, on = area("off"), area("on")
        head = (on / off - 1.) if off > 0 else None
    judged = [s for s in speeds if not s.get("floor")]
    worst = max(judged, key=lambda s: s["change"] if s["change"] is not None
                else -1e9) if judged else None
    return {"speeds": speeds, "total": head,
            "worst": {"speed": worst["speed"], "change": worst["change"]}
            if worst else None}


def broadband_um(t, along, f_lo, f_hi):
    """RMS displacement (um) of the along-travel acceleration between f_lo
    and f_hi (Hz): Hann-windowed spectrum divided by (2 pi f)^2."""
    a = np.asarray(along, float)
    n = len(a)
    if n < 64:
        return None
    fs = (n - 1) / (t[-1] - t[0])
    w = np.hanning(n)
    spec = np.fft.rfft((a - a.mean()) * w)
    f = np.fft.rfftfreq(n, 1. / fs)
    sel = (f >= f_lo) & (f <= f_hi)
    if not sel.any():
        return None
    # amplitude spectrum -> displacement; Parseval with window power
    disp = np.abs(spec[sel]) / (2 * math.pi * f[sel]) ** 2
    power = 2. * np.sum(disp ** 2) / (np.sum(w ** 2) * n)
    return 1000. * math.sqrt(power)
