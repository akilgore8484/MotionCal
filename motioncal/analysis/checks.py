"""Accelerometer check and belt comparison."""


import numpy as np

from . import spectrum

GRAVITY = 9806.65
AXIS_NAMES = ("x", "y", "z")
SEEN_LO, SEEN_HI = 0.6, 1.6   # a move counts as clearly seen in this gain range


def sample_rate_stats(t):
    t = np.asarray(t, dtype=float)
    if len(t) < 3:
        return {"rate": None}
    dt = np.diff(t)
    return {"rate": float((len(t) - 1) / (t[-1] - t[0])),
            "max_gap_ms": float(dt.max() * 1000.0),
            "samples": int(len(t)), "duration_s": float(t[-1] - t[0])}


# -- lost samples (0.41.0) --------------------------------------------------------
# Klipper's and Kalico's spectrum code, and MotionCal's own, take the sample
# rate as "samples / time between the first and the last". When samples are
# missing in between, that rate is too low by the share that is missing, and
# every frequency reads low by the same share (3 s missing of 65 s: 4.6 %, a
# 76 Hz resonance read 72.5 Hz).
#
# How samples go missing, and what the time stamps then show (measured with
# the firmware's own time-stamping code, development notes 0.41.0, GAPS):
#   * messages from the board that never arrive (ADXL345 and the other chips
#     Klipper reads in blocks; a Beacon's packets): one step in the time
#     stamps, exactly as long as what is missing;
#   * the chip's own buffer running over: no step. The samples after it are
#     stamped early and drift back to the clock over some seconds; the
#     recording is short by count against its own clock.
# `timing` reads both off the time stamps; `fill_gaps` gives a recording in
# which a gap no longer moves the frequency axis.
GAP_FACTOR = 1.5        # a step of more than this many sample periods = a sample missing
SERIOUS_LOSS = 0.001    # more than 1 sample in 1000 missing = a fault, not a blip
RATE_BLOCK = 1024       # samples per block when the typical rate is read
SLOW_BLOCK = 0.01       # a block this much under the typical rate lost samples
MAX_STRETCHES = 12      # stretches with losses that are listed one by one
JOIN_S = 1.0            # losses closer together than this are one stretch
# One step lacking this much or more is filled in even when the loss as a
# whole is not serious. MotionCal's own choice, between two measured things:
# a Beacon drops single samples (0.31 ms; 9 to 18 per sweep on the real
# recordings), which every version has analysed as they are and which move
# a peak by 0.07 Hz at most; a board's lost message is 10 samples (3.1 ms),
# and one of those within 2 Hz of a resonance moved the peak read from a
# test signal by up to 0.75 Hz and its damping from 0.055 to 0.052 ... 0.061.
FILL_STEP_S = 0.0005


def timing(t):
    """What the time stamps of one recording say about lost samples; None
    when there are too few to say anything.

      samples    how many there are
      span_s     last time stamp - first
      period_s   mean step between neighbours where nothing is missing
      rate       1 / period_s: the sample rate inside the unbroken stretches
      steps      steps longer than GAP_FACTOR periods
      missing    samples missing by those steps
      short      samples short by count against the recording's own clock
                 (span x typical rate of RATE_BLOCK-sample blocks - count);
                 None for a recording under 8 blocks. It also sees a loss
                 that left no step (the chip's buffer ran over). Good to a
                 few samples on an ADXL345 and to about 1 in 10 000 on a
                 Beacon (measured on the real recordings)
      typical_rate   the rate that count was made with
      gaps       [(index of the sample before the step, samples missing)]
      stretches  [[from_s, to_s, samples]] after the first time stamp:
                 steps less than JOIN_S apart taken together, the
                 MAX_STRETCHES largest, in time order
      slow       [[from_s, to_s]] where blocks run more than SLOW_BLOCK
                 under the typical rate without a step (where a hidden loss
                 sits), or []
    """
    t = np.asarray(t, dtype=float).ravel()
    n = len(t)
    if n < 16:
        return None
    dt = np.diff(t)
    med = float(np.median(dt))
    if not med > 0. or not np.all(np.isfinite(dt)):
        return None
    big = dt > GAP_FACTOR * med
    ok = ~big
    period = float(dt[ok].sum() / ok.sum())
    idx = np.nonzero(big)[0]
    add = np.maximum(np.rint(dt[idx] / period).astype(int) - 1, 0)
    span = float(t[-1] - t[0])
    out = {"samples": int(n), "span_s": span, "period_s": period,
           "rate": 1. / period, "steps": int(len(idx)),
           "missing": int(add.sum()), "short": None, "typical_rate": None,
           "gaps": [(int(i), int(k)) for i, k in zip(idx, add) if k > 0],
           "longest_s": float(dt[idx].max()) if len(idx) else 0.,
           "stretches": [], "slow": []}
    # steps close together are one stretch with losses
    groups = []
    for i, k in zip(idx, add):
        a, b = float(t[i] - t[0]), float(t[i + 1] - t[0])
        if groups and a - groups[-1][1] < JOIN_S:
            groups[-1][1] = b
            groups[-1][2] += int(k)
        else:
            groups.append([a, b, int(k)])
    groups = [g for g in groups if g[2] > 0]
    if len(groups) > MAX_STRETCHES:
        keep = sorted(sorted(groups, key=lambda g: -g[2])[:MAX_STRETCHES])
        out["stretches_more"] = len(groups) - len(keep)
        groups = keep
    out["stretches"] = groups
    if n >= 8 * RATE_BLOCK:
        at = np.arange(0, n - RATE_BLOCK, RATE_BLOCK)
        took = t[at + RATE_BLOCK - 1] - t[at]
        rates = (RATE_BLOCK - 1.) / took
        typ = float(np.median(rates))
        out["typical_rate"] = typ
        out["short"] = float(span * typ - (n - 1))
        # blocks that run slow although no step lies in them
        stepped = np.zeros(len(at), bool)
        if len(idx):
            stepped[np.minimum(idx // RATE_BLOCK, len(at) - 1)] = True
        low = (rates < typ * (1. - SLOW_BLOCK)) & ~stepped
        for k in np.nonzero(low)[0]:
            a = float(t[at[k]] - t[0])
            b = float(t[at[k] + RATE_BLOCK - 1] - t[0])
            if out["slow"] and a - out["slow"][-1][1] < JOIN_S:
                out["slow"][-1][1] = b
            else:
                out["slow"].append([a, b])
    return out


def lost(tm):
    """(samples lost, of them without a step in the time stamps) from
    `timing`. The count against the clock adds to the steps only when it
    says more than they do by over 1 in 1000 of the recording (its own
    error is a tenth of that on the real recordings) and some blocks do run
    slow: a chip whose buffer ran over leaves both signs, a clock that
    merely wanders leaves no slow block."""
    if not tm:
        return 0, 0
    missing = int(tm["missing"])
    short = tm.get("short")
    hidden = 0
    if short is not None and tm.get("slow") \
            and short - missing > SERIOUS_LOSS * tm["samples"]:
        hidden = int(round(short - missing))
    return missing + hidden, hidden


def serious(tm):
    """More than 1 sample in 1000 lost."""
    n_lost, _ = lost(tm)
    return bool(tm) and n_lost > SERIOUS_LOSS * (tm["samples"] + n_lost)


def worth_filling(tm):
    """True when `fill_gaps` changes the recording: the loss is serious, or
    one step alone lacks FILL_STEP_S or more."""
    if not tm:
        return False
    if serious(tm):
        return True
    return any(k * tm["period_s"] >= FILL_STEP_S for _, k in tm["gaps"])


def fill_gaps(t, xyz, tm=None):
    """A recording in which lost samples no longer move the frequency axis.

    Returns (t, xyz, facts). When there is nothing to do (`worth_filling`),
    the very same t and xyz come back and facts is None: such a recording is
    analysed exactly as before 0.41.0.

    Otherwise every sample keeps its place and each gap gets the samples it
    lacks, on the straight line between its two ends: no vibration is made
    up there, the level does not jump, and the rest of the recording stays
    where the clock says it was. The time axis is even: first and last time
    stamp as recorded, so "samples / time span" is the true rate again. For
    a loss that left no step (the chip's buffer ran over) the place is not
    known; nothing is put in, and the time axis is given the rate of the
    undisturbed blocks instead.

    Why this and not the samples simply joined at the true rate, or each
    unbroken stretch on its own: on a test sweep through a 76 Hz resonance
    with 5 % of the board's messages lost, joining read 77.6 Hz and damping
    0.040 where the truth was 76.0 and 0.055, and stretches cannot be
    analysed at all (each is shorter than one window); filling read 76.1
    and 0.056. With 3 s lost in one piece all three read 76.05 Hz; only
    filling kept the peak's height (x 1.000; the others x 1.05).

    What it cannot do: the frequencies that were being excited during a gap
    were not measured. A resonance inside a gap is lost or misread whatever
    is done with the numbers; that is why the test records the sweep again.
    """
    t = np.asarray(t, dtype=float).ravel()
    if tm is None:
        tm = timing(t)
    if not worth_filling(tm):
        return t, xyz, None
    a = np.asarray(xyz, dtype=float)
    n = len(t)
    n_lost, hidden = lost(tm)
    gaps = tm["gaps"]
    if gaps:
        idx = np.array([g[0] for g in gaps])
        add = np.array([g[1] for g in gaps])
        shift = np.zeros(n, dtype=np.int64)
        np.add.at(shift, idx + 1, add)
        pos = np.arange(n) + np.cumsum(shift)       # where each sample goes
        m = int(pos[-1]) + 1
        grid = np.arange(m)
        a = np.column_stack([np.interp(grid, pos, a[:, k])
                             for k in range(a.shape[1])])
    else:
        m = n
    if hidden and tm.get("typical_rate"):
        period = 1. / tm["typical_rate"]
    else:
        period = float(t[-1] - t[0]) / (m - 1)
    even = t[0] + np.arange(m) * period
    facts = {"filled": int(m - n), "hidden": int(hidden),
             "rate": float((m - 1) / (even[-1] - even[0])),
             "rate_before": float((n - 1) / (t[-1] - t[0]))}
    return even, a, facts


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
    seen = {a: bool(SEEN_LO < abs(found[a]["gain"]) < SEEN_HI)
            for a in ("x", "y")}
    ok = (found["x"]["axis"] == "x" and found["x"]["sign"] > 0 and
          found["y"]["axis"] == "y" and found["y"]["sign"] > 0 and
          all(seen.values()))
    out = {"gains": gains.tolist(), "found": found, "ok": bool(ok),
           "seen": seen}
    if ok:
        return out
    # 0.44.0 (0.43.1 review, finding 20): a map is suggested only when both
    # moves are clearly seen, on two different chip axes. A move the sensor
    # does not feel (a bed-moving printer, a sensor on the bed) gives no
    # suggestion: the axes map test finds the map from a dedicated motion.
    clear = all(seen.values()) and found["x"]["axis"] != found["y"]["axis"]
    if clear and current_map:
        sug = suggest_map(current_map, found)
        if sug:
            out["suggested_axes_map"] = sug
            return out
    missing = [a.upper() for a in ("x", "y") if not seen[a]]
    out["advice"] = (
        "%s. No axes_map is suggested from this check; run "
        "MOTIONCAL_AXES_MAP to find it" % (
            "the sensor did not clearly feel the %s move%s (a sensor that does "
            "not ride with that axis, e.g. on a bed-moving printer, cannot)"
            % (" and ".join(missing), "s" if len(missing) > 1 else "")
            if missing else "both moves showed on the same chip axis"))
    return out


def suggest_map(current_map, found, vertical=None):
    """New axes_map from the current one and what the motion check found
    (X and Y), or None when no proper map follows. 0.44.0: never a map that
    names one chip axis twice, and Z takes the sign that makes the map a
    turn of the chip, not a mirror image (a mount cannot mirror the chip)."""
    cur = [s.strip().lower() for s in str(current_map).split(",")]
    if len(cur) != 3:
        return None

    def neg(term):
        return term[1:] if term.startswith("-") else "-" + term

    new = [None, None]
    for printer_axis, f in found.items():
        if printer_axis not in ("x", "y"):
            continue
        src = cur["xyz".index(f["axis"])]
        new["xy".index(printer_axis)] = src if f["sign"] > 0 else neg(src)
    if None in new:
        return None
    letters = [t.lstrip("-") for t in new]
    if len(set(letters)) < 2 or not set(letters) <= set("xyz"):
        return None
    rest = [c for c in "xyz" if c not in letters][0]

    def vec(term):
        v = [0., 0., 0.]
        v["xyz".index(term.lstrip("-"))] = -1. if term.startswith("-") else 1.
        return v
    m = np.array([vec(new[0]), vec(new[1]), vec(rest)])
    third = rest if np.linalg.det(m) > 0 else "-" + rest
    return ",".join(new + [third])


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
