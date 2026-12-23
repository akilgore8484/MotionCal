"""CoreXY belt comparison, scored by Wobblescope's rules
(docs/behaviour-spec.md, B3).

Input: the two belt sweeps, labelled as Wobblescope and Shake&Tune do
(A = +X-Y, B = +X+Y), each as the summed X+Y+Z PSD.

* Common axis: both curves are read up to 200 Hz and laid on one axis of 500
  evenly spaced points from 0. Similarity, levels and heights are read there.
* Peaks: found on each measured curve up to 200 Hz, not only inside the
  sweep, so a peak at the edge of the sweep keeps its far slope. A peak is a
  local maximum of the curve smoothed over five bins, higher than 10 % of the
  curve's maximum inside the sweep and standing at least 10 % of its own
  height above the surrounding dips. It is placed at the highest measured
  point within four bins. Only peaks inside the sweep are kept.
* Pairing: closest first; two peaks pair when no farther apart than the
  median + 1.5 x the interquartile range of all cross distances, at most 10 Hz.
* Similarity: Pearson correlation of the two curves inside the sweep, 0..1.
* Level difference: 10 Hz windows counted from the sweep's first frequency
  (5-15, 15-25, ...). A window counts when its stronger curve exceeds 5 % of
  the median window. Three counting windows in a row with the same stronger
  curve make a run; the run with the lowest median weak/strong ratio is the
  figure (1 when there is none).
* Health score: similarity (%) x min(1, figure / 0.8); with two or more peak
  pairs it is scaled by 2 / pairs; each unpaired peak takes off up to 30
  points in proportion to its height. Above 70 Excellent, 55 Good,
  45 Acceptable, 30 Potential issue, 15 Likely issue, else Issue detected.
* A flat (dead) curve is a failed test.

Beyond Wobblescope's rules, MotionCal runs each belt more than once
(`repeatability`, `combine`): where two runs of one belt disagree, no rating
is given, because a single run would be right or wrong by chance.

A level difference is a difference in how strongly the two diagonals respond.
It is not a belt tension measurement: tension shows in the peak frequencies.
Two things are shown beside the rating for that reason, and neither changes it
(0.41.0):

* `without_level`: the same score with the level factor left out. A second
  figure to compare with; nothing here says which of the two is right.
* `a_fine_hz`, `b_fine_hz` of each pair: the peak read between the spectrum's
  points (`_fine`), which has a point every 1.5 to 1.6 Hz. The Level sentence
  (`level_text`) says "the peaks line up" only when no pair is more than
  LINED_UP_HZ apart in that reading and no peak is without a partner. On two
  real pairs of repeat runs 17 of 19 peaks repeated within 0.31 Hz and the
  worst within 0.90 Hz, so less than 1 Hz cannot be told from none. On a flat
  top the reading takes the middle.
"""

import math

import numpy as np

# The rating rule (since 0.22.0). Change it whenever the rule changes: page and
# report warn when two compared results differ in it.
SCORING = "wobblescope-2"
AXIS_TOP_HZ = 200.0
AXIS_POINTS = 500
SMOOTH_BINS = 5.0
REFINE_BINS = 4.0
PEAK_REL = 0.10
PEAK_PROMINENCE = 0.10
PAIR_HZ = 10.0
WINDOW_HZ = 10.0
RUN = 3
FLOOR = 0.05
TOLERANCE = 0.8
NOTE_APART_HZ = 3.0     # a pair farther apart than this is called out
LINED_UP_HZ = 1.0       # up to here (read finer) the peaks are said to line up
MAX_PAIRS = 2
UNPAIRED_PENALTY = 30.0
BANDS = ((70., "Excellent"), (55., "Good"), (45., "Acceptable"),
         (30., "Potential issue"), (15., "Likely issue"))
# Two runs of one belt, same point, nothing changed between them
STABLE_R = 0.93         # their curves must correlate at least this well
UNSTABLE = "Runs disagree"
DIFFER = 1.5            # a window differs when one run has this much more power
SPREAD_POINTS = 15.0    # repeat scores this far apart: the rating is borderline


def similarity(a, b):
    """Pearson correlation of the two curves, clipped to 0..1; 0 when a
    curve is flat."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 2 or a.std() == 0 or b.std() == 0:
        return 0.0
    r = float(np.corrcoef(a, b)[0, 1])
    return 0.0 if math.isnan(r) else max(0.0, min(1.0, r))


def _axis():
    return np.linspace(0., AXIS_TOP_HZ, AXIS_POINTS)


def _smooth(p, n):
    """Centred mean over n bins, the ends held at the first and last value.
    An even n takes half of each outermost bin."""
    if n <= 1:
        return np.array(p, float)
    half = n // 2
    w = np.ones(2 * half + 1)
    if n % 2 == 0:
        w[0] = w[-1] = 0.5
    return np.convolve(np.pad(p, half, mode="edge"), w / n, mode="valid")


def _prominence(s, k):
    top = s[k]
    low = []
    for seq in (s[:k][::-1], s[k + 1:]):
        m = top
        for v in seq:
            if v > top:
                break
            m = min(m, v)
        low.append(m)
    return top - max(low)


def _fine(f, p, hz):
    """The frequency of the peak whose highest measured point is at `hz` (a
    value of f), read between the points: the top of the parabola through the
    logarithm of that point and its two neighbours. `hz` itself where the
    point is not the highest of the three."""
    j = int(np.searchsorted(f, hz))
    if j < 1 or j > len(p) - 2:
        return float(f[j])
    y0, y1, y2 = float(p[j - 1]), float(p[j]), float(p[j + 1])
    if min(y0, y1, y2) <= 0. or y1 < y0 or y1 < y2:
        return float(f[j])
    l0, l1, l2 = math.log(y0), math.log(y1), math.log(y2)
    bend = l0 - 2. * l1 + l2
    if bend >= 0.:
        return float(f[j])
    shift = max(-.5, min(.5, .5 * (l0 - l2) / bend))
    return float(f[j] + shift * .5 * (f[j + 1] - f[j - 1]))


def _peaks(f, p, bin_hz, fmin, fmax):
    """Peak frequencies of one measured curve (already cut at the axis top),
    inside fmin..fmax. `bin_hz` is the wider bin of the two curves, so both
    are smoothed over the same span."""
    inside = (f >= fmin) & (f <= fmax)
    if len(p) < 3 or not inside.any():
        return []
    least = PEAK_REL * float(p[inside].max())
    own = float(np.median(np.diff(f)))
    bins = lambda n: max(1, int(round(n * bin_hz / own)))
    s = _smooth(p, bins(SMOOTH_BINS))
    reach = bins(REFINE_BINS)
    at = []
    for k in range(1, len(s) - 1):
        if not (s[k - 1] < s[k] >= s[k + 1]) or s[k] <= least:
            continue
        if _prominence(s, k) <= PEAK_PROMINENCE * s[k]:
            continue
        lo = max(0, k - reach)
        j = lo + int(np.argmax(p[lo:k + reach + 1]))
        if j not in at:
            at.append(j)
    return sorted(float(f[j]) for j in at if inside[j])


def _on_axis(axis, hz):
    step = axis[1] - axis[0]
    return min(int(round((hz - axis[0]) / step)), len(axis) - 1)


def _place(axis, peaks):
    """[(axis index, frequency)], one peak per axis point."""
    out = []
    for hz in peaks:
        i = _on_axis(axis, hz)
        if not out or out[-1][0] != i:
            out.append((i, hz))
    return out


def _pair(pa, pb):
    dist = sorted(abs(a[1] - b[1]) for a in pa for b in pb)
    if dist:
        q1, med, q3 = np.percentile(dist, [25, 50, 75])
        limit = min(PAIR_HZ, float(med + 1.5 * (q3 - q1)))
    else:
        limit = PAIR_HZ
    cand = sorted((abs(a[1] - b[1]), i, j) for i, a in enumerate(pa)
                  for j, b in enumerate(pb) if abs(a[1] - b[1]) <= limit)
    used_a, used_b, pairs = set(), set(), []
    for _, i, j in cand:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((pa[i], pb[j]))
    pairs.sort(key=lambda x: (x[0][0], x[1][0]))
    return (pairs, [pa[i] for i in range(len(pa)) if i not in used_a],
            [pb[j] for j in range(len(pb)) if j not in used_b])


def _windows(axis, a, b, fmin, fmax):
    """10 Hz windows from the sweep's first frequency: power of each curve."""
    start, end = max(fmin, axis[0]), min(fmax, axis[-1])
    out = []
    for k in range(int(math.floor((end - start) / WINDOW_HZ))):
        lo = start + k * WINDOW_HZ
        m = (axis >= lo) & (axis < lo + WINDOW_HZ)
        out.append((lo, float(a[m].sum()), float(b[m].sum())))
    return out


def level_difference(axis, a, b, fmin, fmax):
    """The most lopsided run of three 10 Hz windows. figure = weak/strong
    power (1 = none found)."""
    out = {"state": "unavailable", "figure": 1.0, "stronger": None,
           "from_hz": None, "to_hz": None, "ratio": 1.0}
    wins = []
    for lo, pa, pb in _windows(axis, a, b, fmin, fmax):
        strong, weak = max(pa, pb), min(pa, pb)
        wins.append({"lo": lo, "stronger": "A" if pa > pb else "B" if pb > pa
                     else None, "strong": strong,
                     "ratio": weak / strong if strong > 0 else 1.0})
    if len(wins) < RUN:
        return out
    floor = FLOOR * float(np.median([w["strong"] for w in wins]))
    for w in wins:
        w["ok"] = w["strong"] > floor
    if sum(1 for w in wins if w["ok"]) < RUN:
        return out
    out["state"] = "none"
    best = None
    for k in range(len(wins) - RUN + 1):
        run = wins[k:k + RUN]
        who = run[0]["stronger"]
        if who is None or not all(w["ok"] and w["stronger"] == who for w in run):
            continue
        fig = float(np.median([w["ratio"] for w in run]))
        if best is None or fig < best[0]:
            best = (fig, k, who)
    if best is not None:
        fig, k, who = best
        out.update(state="found", figure=fig, stronger=who,
                   from_hz=wins[k]["lo"], to_hz=wins[k]["lo"] + RUN * WINDOW_HZ,
                   ratio=1. / fig if fig > 0 else float("inf"))
    return out


def verdict_for(score):
    for limit, name in BANDS:
        if score > limit:
            return name
    return "Issue detected"


def _cut(f, p):
    f, p = np.asarray(f, float), np.asarray(p, float)
    m = f <= AXIS_TOP_HZ
    return f[m], p[m]


def compare(freqs, psd_a, psd_b, fmin=5.0, fmax=None, freqs_b=None):
    """Compare the two belts. `freqs` belongs to psd_a, and to psd_b too
    unless `freqs_b` is given."""
    fa, a_raw = _cut(freqs, psd_a)
    fb, b_raw = _cut(freqs if freqs_b is None else freqs_b, psd_b)
    hi = min(float(fmax) if fmax else AXIS_TOP_HZ, AXIS_TOP_HZ)
    axis = _axis()
    band = (axis >= fmin) & (axis <= hi)
    ok = len(fa) >= 3 and len(fb) >= 3
    a = np.interp(axis, fa, a_raw) if ok else np.zeros(len(axis))
    b = np.interp(axis, fb, b_raw) if ok else np.zeros(len(axis))
    out = {"freqs": axis[band], "psd_a": a[band], "psd_b": b[band],
           "range": [fmin, hi], "scoring": SCORING}
    if (not ok or a[band].max() <= 0 or b[band].max() <= 0
            or a[band].std() == 0 or b[band].std() == 0):
        out.update(similarity=0.0, health=0, verdict="Mechanical issue detected",
                   notes=["one curve is flat: dead or disconnected sensor, or "
                          "no motion"], pairs=[], imbalance=[],
                   level={"state": "unavailable", "figure": 1.0})
        return out
    sim = similarity(a[band], b[band])
    bin_hz = max(float(np.median(np.diff(fa))), float(np.median(np.diff(fb))))
    pa = _place(axis, _peaks(fa, a_raw, bin_hz, fmin, hi))
    pb = _place(axis, _peaks(fb, b_raw, bin_hz, fmin, hi))
    pairs, lone_a, lone_b = _pair(pa, pb)
    highest = float(max(a[band].max(), b[band].max()))
    rows = []
    for n, (x, y) in enumerate(pairs):
        rows.append({"label": str(n + 1), "a_hz": x[1], "b_hz": y[1],
                     "diff_hz": y[1] - x[1], "a_psd": float(a[x[0]]),
                     "b_psd": float(b[y[0]]),
                     "height_diff_pct": 100. * (b[y[0]] - a[x[0]]) / highest,
                     # read between the spectrum's points (0.41.0): shown,
                     # not scored
                     "a_fine_hz": _fine(fa, a_raw, x[1]),
                     "b_fine_hz": _fine(fb, b_raw, y[1])})
    lev = level_difference(axis, a, b, fmin, hi)
    # The score, kept step by step so a report can show how it came about
    level_factor = min(1., lev["figure"] / TOLERANCE)
    pair_factor = (MAX_PAIRS / float(len(pairs))
                   if len(pairs) >= MAX_PAIRS else 1.)
    taken = ([{"belt": "A", "hz": x[1],
               "points": UNPAIRED_PENALTY * float(a[x[0]]) / highest}
              for x in lone_a] +
             [{"belt": "B", "hz": y[1],
               "points": UNPAIRED_PENALTY * float(b[y[0]]) / highest}
              for y in lone_b])
    off = sum(t["points"] for t in taken)
    health = max(0., min(100., 100. * sim * level_factor * pair_factor - off))
    plain = max(0., min(100., 100. * sim * pair_factor - off))
    lowered = level_factor < 1. and plain > health
    lev["text"] = level_text(lev, rows, taken, lowered)
    beside = without_level_text(plain, health) if lowered else None
    if beside:
        out["without_level"] = {"health": plain, "verdict": verdict_for(plain),
                                "text": beside}
    notes, imb = [], []
    if lev["state"] == "found" and lev["figure"] < TOLERANCE:
        imb.append({"stronger": lev["stronger"], "from_hz": lev["from_hz"],
                    "to_hz": lev["to_hz"], "median_ratio": lev["ratio"]})
    for r in rows:
        if abs(r["diff_hz"]) > NOTE_APART_HZ:
            notes.append("peak pair %s differs by %.1f Hz: check that both "
                         "belts have the same tension" % (r["label"],
                                                          abs(r["diff_hz"])))
    if lone_a or lone_b:
        notes.append("%d peak(s) without a partner on the other belt"
                     % (len(lone_a) + len(lone_b)))
    out.update(similarity=sim, health=health, verdict=verdict_for(health),
               pairs=rows, unpaired_a=[(x[1], float(a[x[0]])) for x in lone_a],
               unpaired_b=[(y[1], float(b[y[0]])) for y in lone_b],
               imbalance=imb, level=lev, notes=notes,
               arithmetic={"similarity_pct": 100. * sim,
                           "level_factor": level_factor,
                           "pairs": len(pairs), "pair_factor": pair_factor,
                           "unpaired": taken, "result": health})
    return out


def without_level_text(plain, health):
    """The line shown beside the rating when the level difference lowered the
    score: the same score with the level factor left out. None when the two
    read the same (same whole number, same rating)."""
    say = lambda s: "%.0f (%s)" % (s, verdict_for(s))
    if say(plain) == say(health):
        return None
    return ("Without the level difference: %s. This is for comparison only; "
            "the rating is %s. A level difference by itself is not a tension "
            "reading; tension shows in how far apart the paired peaks are in "
            "frequency" % (say(plain), say(health)))


def _frequency_text(pairs, unpaired):
    """Do the two belts' peaks sit at the same frequencies? In one sentence,
    from the finer reading of each pair."""
    if not pairs and not unpaired:
        return "No peaks were found to compare in frequency"
    apart, label = max([(abs(r["b_fine_hz"] - r["a_fine_hz"]), r["label"])
                        for r in pairs] or [(0., None)])
    found = []
    if apart > LINED_UP_HZ:
        found.append("peak pair %s is %.1f Hz apart" % (label, apart))
    if len(unpaired) == 1:
        found.append("the peak at %.0f Hz shows on belt %s only" % (
            unpaired[0]["hz"], unpaired[0]["belt"]))
    elif unpaired:
        found.append("%d peaks show on one belt only" % len(unpaired))
    if found:
        return "The two belts also differ in frequency (%s)" % ", and ".join(found)
    return ("The two belts' peaks line up in frequency (no pair is more than "
            "%.1f Hz apart, read between the points of the spectrum, and no "
            "peak is without a partner; up to %g Hz apart counts as lined up)"
            % (apart, LINED_UP_HZ))


def level_text(lev, pairs=(), unpaired=(), lowered=True):
    """The level difference in plain words, for the page and the report: what
    was measured, whether it lowered the score, and whether the peaks line up.
    `pairs` are the peak pair rows, `unpaired` the lone peaks as kept for the
    score. None when the level could not be compared."""
    if not lev or lev.get("state") in (None, "unavailable"):
        return None
    if lev["state"] != "found":
        return ("the two sweeps match in level: in no 30 Hz stretch is one "
                "belt the stronger throughout")
    who = lev["stronger"]
    other = "B" if who == "A" else "A"
    span = "from %.0f to %.0f Hz" % (lev["from_hz"], lev["to_hz"])
    if lev["figure"] >= TOLERANCE:
        return ("the two sweeps match in level: where they differ most, belt "
                "%s has a median of %.2fx belt %s's power (%s); up to %.2fx "
                "counts as matched" % (who, lev["ratio"], other, span,
                                       1. / TOLERANCE))
    return ("belt %s's path responds more strongly: a median of %.1fx belt "
            "%s's power %s (up to %.2fx counts as matched). %s. %s"
            % (who, lev["ratio"], other, span, 1. / TOLERANCE,
               "This lowers the score" if lowered else
               "The score is 0 with or without it",
               _frequency_text(pairs, unpaired)))


def level_note(r):
    """The level difference as one clause for the console's summary line,
    where the page and the report have `level.text`. None when the two sweeps
    count as matched, and for results stored before 0.41.0, which carry the
    sentence among their notes."""
    if not (r.get("level") or {}).get("text") or not r.get("imbalance"):
        return None
    m = r["imbalance"][0]
    return ("the belt %s sweep responds with a median of %.1fx the power of "
            "belt %s from %.0f to %.0f Hz. This is a level difference between "
            "the two diagonals, not a tension reading (tension shows in the "
            "peak frequencies)" % (m["stronger"], m["median_ratio"],
                                   "B" if m["stronger"] == "A" else "A",
                                   m["from_hz"], m["to_hz"]))


def arithmetic_text(r):
    """One line showing how a score came about, e.g.
    '96.0 % similarity x 0.49 (level) x 2/3 (3 peak pairs) - 4.1 = 27'."""
    a = r.get("arithmetic")
    if not a:
        return ""
    parts = ["%.1f %% similarity" % a["similarity_pct"]]
    if a["level_factor"] < 1.:
        parts.append("%.2f (level difference)" % a["level_factor"])
    if a["pair_factor"] < 1.:
        parts.append("2/%d (%d peak pairs)" % (a["pairs"], a["pairs"]))
    text = " x ".join(parts)
    for t in a["unpaired"]:
        text += " - %.1f (lone peak, belt %s, %.0f Hz)" % (
            t["points"], t["belt"], t["hz"])
    return "%s = %.0f" % (text, a["result"])


# -- more than one run of each belt ------------------------------------------------
def _curve(axis, f, p):
    f, p = _cut(f, p)
    return np.interp(axis, f, p)


def repeatability(runs, fmin=5.0, fmax=None):
    """How well several runs of ONE belt agree. `runs` is [(freqs, psd)].
    Returns the weakest pair: its correlation inside the sweep, whether that
    counts as stable, and the stretch of 10 Hz windows where the two differ
    most (None when no window differs by DIFFER or more)."""
    hi = min(float(fmax) if fmax else AXIS_TOP_HZ, AXIS_TOP_HZ)
    axis = _axis()
    band = (axis >= fmin) & (axis <= hi)
    curves = [_curve(axis, f, p) for f, p in runs]
    worst = None
    for i in range(len(curves)):
        for j in range(i + 1, len(curves)):
            x, y = curves[i][band], curves[j][band]
            if x.std() == 0 or y.std() == 0:
                r = 0.0
            else:
                r = float(np.corrcoef(x, y)[0, 1])
                r = 0.0 if math.isnan(r) else r
            if worst is None or r < worst[0]:
                worst = (r, i, j)
    if worst is None:
        return None
    r, i, j = worst
    out = {"r": r, "stable": r >= STABLE_R, "runs": [i + 1, j + 1],
           "differs": None}
    wins = _windows(axis, curves[i], curves[j], fmin, hi)
    if wins:
        floor = FLOOR * float(np.median([max(p, q) for _, p, q in wins]))
        flag = [max(p, q) > floor and min(p, q) > 0
                and max(p, q) / min(p, q) >= DIFFER for _, p, q in wins]
        best, k = None, 0
        while k < len(wins):
            if not flag[k]:
                k += 1
                continue
            e = k
            while e + 1 < len(wins) and flag[e + 1]:
                e += 1
            part = wins[k:e + 1]
            p, q = sum(w[1] for w in part), sum(w[2] for w in part)
            ratio = max(p, q) / min(p, q)
            if best is None or (e - k + 1, ratio) > (best[0], best[1]):
                best = (e - k + 1, ratio, part[0][0], part[-1][0] + WINDOW_HZ,
                        i + 1 if p > q else j + 1)
            k = e + 1
        if best is not None:
            out["differs"] = {"from_hz": best[2], "to_hz": best[3],
                              "ratio": best[1], "stronger_run": best[4]}
    return out


def _mean(runs):
    f0 = np.asarray(runs[0][0], float)
    return f0, np.mean([np.asarray(runs[0][1], float)] +
                       [np.interp(f0, np.asarray(f, float), np.asarray(p, float))
                        for f, p in runs[1:]], axis=0)


def combine(runs_a, runs_b, fmin=5.0, fmax=None):
    """The belt result from one or more runs of each belt, [(freqs, psd)]
    in the order they were recorded.

    One run each: Wobblescope's comparison, as it is. More: each pair of runs
    is scored by itself (`repeat_scores`), and each belt's runs are checked
    against each other. Where they agree the rating comes from the belts'
    mean curves. Where they do not, no rating is given (verdict "Runs
    disagree", health None): the response itself changes from run to run,
    so one run's score would be chance."""
    n = min(len(runs_a), len(runs_b))
    runs_a, runs_b = list(runs_a[:n]), list(runs_b[:n])
    each = [compare(runs_a[k][0], runs_a[k][1], runs_b[k][1], fmin=fmin,
                    fmax=fmax, freqs_b=runs_b[k][0]) for k in range(n)]
    if n == 1:
        each[0].update(repeats=1, rated=True)
        return each[0]
    ra, rb = repeatability(runs_a, fmin, fmax), repeatability(runs_b, fmin, fmax)
    stable = bool(ra["stable"] and rb["stable"])
    if stable:
        (fa, pa), (fb, pb) = _mean(runs_a), _mean(runs_b)
        out = compare(fa, pa, pb, fmin=fmin, fmax=fmax, freqs_b=fb)
    else:
        out = each[0]
    hi = out["range"][1]
    axis = _axis()
    band = (axis >= fmin) & (axis <= hi)
    out["repeats"] = n
    out["repeat_scores"] = [{"run": k + 1, "health": e["health"],
                             "verdict": e["verdict"],
                             "similarity": e["similarity"],
                             "arithmetic": arithmetic_text(e)}
                            for k, e in enumerate(each)]
    out["runs"] = {"a": [_curve(axis, f, p)[band] for f, p in runs_a],
                   "b": [_curve(axis, f, p)[band] for f, p in runs_b]}
    out["stability"] = {"stable": stable, "a": ra, "b": rb,
                        "threshold": STABLE_R}
    out["rated"] = stable
    notes = list(out.get("notes") or [])
    if not stable:
        first = []
        for name, rep in (("A", ra), ("B", rb)):
            if rep["stable"]:
                continue
            d = rep["differs"]
            first.append(
                "the %d runs of belt %s disagree (their curves match %.0f %%, "
                "at least %.0f %% is expected)%s. Something responds "
                "differently from one run to the next: look for a loose part "
                "or play on the toolhead, the sensor's mount or the gantry"
                % (n, name, 100. * max(0., rep["r"]), 100. * STABLE_R,
                   ": from %.0f to %.0f Hz run %d has %.1fx the power of the "
                   "other" % (d["from_hz"], d["to_hz"], d["stronger_run"],
                              d["ratio"]) if d else ""))
        first.append("no rating is given: run by run this test scored %s"
                     % ", ".join("%.0f" % e["health"] for e in each))
        # the notes of run 1 alone would read as findings; they are not
        notes = first
        out.update(verdict=UNSTABLE, health=None, arithmetic=None)
        out.pop("without_level", None)
    else:
        scores = [e["health"] for e in each]
        out["borderline"] = bool(max(scores) - min(scores) > SPREAD_POINTS)
        if out["borderline"]:
            notes.insert(0, "the runs agree, yet scored %s one by one: the "
                         "score sits near one of its steps (a peak just over "
                         "or under a limit), so read the rating as borderline"
                         % " and ".join("%.0f" % s for s in scores))
    out["notes"] = notes
    return out


def sensors(by_chip):
    """Several sensors recorded the same test: do they agree?
    `by_chip` is {sensor: belt result}. Returns the rows to show side by
    side and one sentence, or None with fewer than two sensors.

    A result may carry `different_sweeps` (runs._note_different_sweeps): a
    sweep was recorded twice and the sensors did not all keep the same
    recording. Then a difference between them need not come from the
    sensors, and the sentences do not say so."""
    if len(by_chip) < 2:
        return None
    rows = [{"chip": c, "verdict": r["verdict"], "health": r.get("health"),
             "similarity": r.get("similarity"),
             "rated": r.get("rated", True)} for c, r in by_chip.items()]
    rated = [x for x in rows if x["rated"] and x["health"] is not None]
    out = {"rows": rows, "agree": None, "note": None}
    different = any(r.get("different_sweeps") for r in by_chip.values())
    if different:
        out["different_sweeps"] = True
    if len(rated) < len(rows):
        if rated:
            out["agree"] = False
            out["note"] = (
                "one sensor's runs disagree while another's do not, but the "
                "sensors were not analysed from the same sweeps: a sweep was "
                "recorded twice because samples were lost, and each sensor "
                "kept the recording that lost less. So this does not show "
                "that the sensor's mount is at fault; run the test again"
                if different else
                "one sensor's runs disagree while another's do not: what "
                "changes from run to run is seen by that sensor alone, so "
                "look at its mount first")
        else:
            out["note"] = ("every sensor shows the runs disagreeing, so the "
                           "machine itself responds differently from run to "
                           "run")
        return out
    names = set(x["verdict"] for x in rated)
    spread = max(x["health"] for x in rated) - min(x["health"] for x in rated)
    out["agree"] = len(names) == 1
    out["spread"] = spread
    if out["agree"]:
        out["note"] = ("the sensors give the same rating, %.0f points apart"
                       % spread)
    elif different:
        out["note"] = (
            "the sensors give different ratings (%.0f points apart), but not "
            "for the same sweeps: a sweep was recorded twice because samples "
            "were lost, and each sensor kept the recording that lost less. "
            "The difference can come from the sweeps as well as from where "
            "and how each sensor is mounted; neither is the true one. Read "
            "the result as borderline: %s" % (spread, ", ".join(
                "%s says %s" % (x["chip"], x["verdict"]) for x in rated)))
    else:
        out["note"] = ("the sensors give different ratings for the same "
                       "motion (%.0f points apart). Each sensor colours the "
                       "curve through where and how it is mounted; neither is "
                       "the true one. Read the result as borderline: %s"
                       % (spread, ", ".join("%s says %s" % (
                           x["chip"], x["verdict"]) for x in rated)))
    return out
