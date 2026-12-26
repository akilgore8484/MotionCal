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
    if (not ok or not np.all(np.isfinite(a[band]))     # 0.44.0 (R3 4)
            or not np.all(np.isfinite(b[band]))
            or a[band].max() <= 0 or b[band].max() <= 0
            or a[band].std() == 0 or b[band].std() == 0):
        out.update(similarity=0.0, health=0, verdict="Mechanical issue detected",
                   notes=["one curve is flat: dead or disconnected sensor, or "
                          "no motion"], pairs=[], imbalance=[],
                   level={"state": "unavailable", "figure": 1.0},
                   rating=unrated(NO_SIGNAL, "One curve is flat: a dead or "
                                  "disconnected sensor, or no motion. There "
                                  "is nothing to rate; check the sensor and "
                                  "run the test again."))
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
    lone = ([{"belt": "A", "hz": x[1], "fine_hz": _fine(fa, a_raw, x[1]),
              "height": float(a[x[0]]),
              "rel": float(a[x[0]]) / highest} for x in lone_a] +
            [{"belt": "B", "hz": y[1], "fine_hz": _fine(fb, b_raw, y[1]),
              "height": float(b[y[0]]),
              "rel": float(b[y[0]]) / highest} for y in lone_b])
    if (not pa and not pb) or max(
            float(c[band].max()) / max(float(np.median(c[band])), 1e-300)
            for c in (a, b)) < SIGNAL_OVER:
        # no resonance on either belt (noise only): nothing to compare
        out["rating"] = unrated(NO_SIGNAL, NO_PEAK_TEXT)
    else:
        out["rating"] = rating(axis, a, b, band, sim, rows, lone,
                               raw=(fa, a_raw, fb, b_raw))
    out.update(similarity=sim, health=health, verdict=verdict_for(health),
               pairs=rows, unpaired_a=[(x[1], float(a[x[0]])) for x in lone_a],
               unpaired_b=[(y[1], float(b[y[0]])) for y in lone_b],
               imbalance=imb, level=lev, notes=notes,
               arithmetic={"similarity_pct": 100. * sim,
                           "level_factor": level_factor,
                           "pairs": len(pairs), "pair_factor": pair_factor,
                           "unpaired": taken, "result": health})
    return out


# -- the belt rating (0.44.0) ---------------------------------------------------------
# The headline since 0.44.0. The score above ("health", "verdict") stays as the
# old compatibility score; it penalises the number of resonances and depends on
# where a peak falls against its fixed 10 Hz windows (0.43.1 review, finding 38).
#
# The rating starts at 100 and loses points for four things that reflect the
# belts themselves. Each penalty only grows with its own measure, so a larger
# gap, level difference or lone peak never raises the rating, and moving both
# belts' peaks together leaves it alone (no fixed window edges):
#
# * similarity: how well the two curves match in shape (Pearson, as above);
# * frequency gap: the largest gap within a matched peak pair, read between
#   the spectrum's points (_fine). Repeat runs of one belt put a peak within
#   1 Hz of itself (see LINED_UP_HZ), so up to GAP_FREE_HZ costs nothing;
# * level: at each matched pair, the power of each belt's own peak (a band
#   around its own frequency, so a shifted peak is not read as a level
#   difference), strong against weak; and the same over the whole sweep;
# * lone peaks: a peak on one belt only, by its height.
#
# A pair whose peaks are small against the tallest pair counts in proportion
# (FULL_REL): its frequency and level are read less surely.
# The number of resonances and the run-to-run agreement are shown, not scored.
#
# RULE (0.44.1): any change to a constant or a step below that can move a
# rating (score or verdict) raises RATING_VERSION. Results carry it as
# rating["version"], so a rating made by other rules can always be told
# apart. Words, fields and the way points are shown do not count as changes.
RATING_VERSION = 2
RATING_BANDS = ((85., "Excellent"), (70., "Good"), (55., "Acceptable"))
TENSION = "Check tension"
CHECK = "Check the belts"
NO_SIGNAL = "No usable signal"
SIM_FREE_PCT = 98.        # a curve match from here up costs nothing
SIM_POINTS = ((98., 0.), (90., 4.), (80., 10.), (60., 25.), (0., 50.))
GAP_FREE_HZ = 1.0
GAP_POINTS = ((1.0, 0.), (2.0, 5.), (3.0, 15.), (4.0, 30.), (5.0, 50.),
              (7.0, 72.), (10.0, 85.))
LEVEL_FREE = 1.25         # strong/weak power up to this costs nothing
# (version 2: no ceiling at 45; a severe level difference alone reads under 55)
LEVEL_POINTS = ((1.25, 0.), (1.5, 5.), (2.0, 15.), (3.0, 30.), (4.0, 46.),
                (5.0, 55.), (10.0, 70.), (30.0, 85.))
GAP_REF_HZ = 60.          # GAP_POINTS is read at the gap a 60 Hz peak would have
GAP_FACTOR_MIN, GAP_FACTOR_MAX = 0.5, 2.0
READ_FREE_HZ = 0.5        # a gap up to here is the reading's own uncertainty
READ_FULL_HZ = 1.0        # from here a gap counts in full
RANK_FULL_REL = 0.8       # a pair this tall against the tallest counts in full
RANK_LOW_REL = 0.5        # from here down it counts SECOND_GAP
LONE_OVER = 1.0           # a peak with no partner against a pair fully apart
LACK_RATIO = 2.0          # the other belt lacks a peak: this much less power there
OWN_BAND = 1.0            # the band of a peak's own U, of the usual width
SIM_SHARE = 0.35          # see rating(): the shape term beyond this share of the others
PROM_FROM = 0.04          # a peak counts from this prominence / height ...
PROM_FULL = 0.28          # ... and in full from this
PROM_CLEAR = 0.60         # a peak stands clear of its surroundings from here
FAR_HEIGHT_NOT = 3.0      # lone peaks this unlike in height are not one resonance
FADE_FROM = 0.15          # (a peak is found from about 0.10 to 0.13 of the tallest)
FADE_REL = 0.50           # a pair counts fully as a pair from this height
OWN_FULL = 0.65           # a peak's own U counts in full from this height
ALIGN_REL = 0.5           # pairs from this height steer the alignment
LEVEL_RUNS = 1.5          # a belt's level may change this much between its runs
LEVEL_BAND_HZ = 3.0       # half width of a peak's band, at least ...
LEVEL_BAND_REL = 0.05     # ... or this share of its frequency
LONE_POINTS = 40.         # a lone peak as tall as the tallest peak
LONE_MAX = 85.
# From Alan's own printers (24 belt recordings, notes/C-real-belts.md):
# * a tension difference moves every peak, the tallest one too. A gap in a
#   smaller pair while the tallest pair lines up is a difference in the
#   belts' paths, not in their tension: it counts SECOND_GAP of its points,
#   and the verdict is then "Check the belts".
# * a peak in the last hertz of the sweep is cut off by the sweep's end: its
#   place and height are not to be trusted. It counts in full up to
#   EDGE_FULL_HZ under the top, not at all from EDGE_ZERO_HZ under it.
SECOND_GAP = 0.6
EDGE_FULL_HZ = 6.0
EDGE_ZERO_HZ = 2.0
FAR_HEIGHT = 2.0          # two lone peaks this close in height can be one shifted pair


def _along(points, x):
    """Piecewise linear through `points` ((x, y), x rising or falling),
    held flat beyond the ends."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    if xs[0] > xs[-1]:
        xs, ys = xs[::-1], ys[::-1]
    return float(np.interp(x, xs, ys))


def rating_verdict(score, main=None):
    if score is None:
        return None
    for limit, name in RATING_BANDS:
        if score >= limit:
            return name
    return TENSION if main == "frequency_gap" else CHECK


def _band_power(axis, curve, hz, k=1.):
    """The power in a band around hz, its ends read between the axis'
    points so that it moves smoothly with hz. k: of the usual width."""
    w = k * max(LEVEL_BAND_HZ, LEVEL_BAND_REL * hz)
    lo, hi = max(hz - w, axis[0]), min(hz + w, axis[-1])
    if hi <= lo:
        return 0.
    x = np.concatenate(([lo], axis[(axis > lo) & (axis < hi)], [hi]))
    y = np.interp(x, axis, curve)
    return float(np.sum(0.5 * (y[1:] + y[:-1]) * np.diff(x)))


def _term(name, label, value, unit, effect, text, shown_only=False):
    return {"name": name, "label": label, "value": value, "unit": unit,
            "effect": -round(float(effect), 1) if effect else 0.0,
            "shown_only": bool(shown_only), "text": text}


def _shifted(axis, curve, hz):
    """The curve moved down by hz (its value at f + hz at f)."""
    return np.interp(axis + hz, axis, curve, left=curve[0], right=curve[-1])


def _ramp(x, lo, hi):
    """0 up to lo, 1 from hi, a straight line between."""
    return float(min(1., max(0., (x - lo) / (hi - lo))))


def gap_equivalent(gap_hz, mean_hz):
    """Version 2, rule 1: a frequency gap as the gap at GAP_REF_HZ that means
    the same share of the frequency (a belt's tension goes with the square
    of its frequency, so 3 Hz at 30 Hz is a far larger difference than 3 Hz
    at 150 Hz). The factor is held between GAP_FACTOR_MIN and _MAX. A gap up
    to READ_FREE_HZ is the reading's own uncertainty and counts nothing at
    any frequency; it counts in full from READ_FULL_HZ, with a smooth
    change between (no step)."""
    g = abs(float(gap_hz))
    x = _ramp(g, READ_FREE_HZ, READ_FULL_HZ)
    read = x * x * (3. - 2. * x)
    factor = min(GAP_FACTOR_MAX, max(GAP_FACTOR_MIN,
                                     GAP_REF_HZ / max(float(mean_hz), 1e-9)))
    return g * factor * read


def rank_weight(rel):
    """Rule 2: how much a pair's gap counts by its height against the
    tallest pair: in full from RANK_FULL_REL, SECOND_GAP up to RANK_LOW_REL,
    a straight line between; and less again for a small peak (small_weight).
    Continuous."""
    return ((SECOND_GAP + (1. - SECOND_GAP)
             * _ramp(rel, RANK_LOW_REL, RANK_FULL_REL))
            * small_weight(rel))


def small_weight(rel):
    """How much a peak counts by its height against the tallest: nothing up
    to FADE_FROM (about where a peak is first told from the floor), in
    full from FADE_REL, a straight line between. The line is this gentle
    on purpose: a peak on one belt only costs up to 85 points, and one
    hundredth more of height must not move the rating by more than about
    two points."""
    return _ramp(rel, FADE_FROM, FADE_REL)


def _weighted_median(values, weights):
    """The weighted median, read between the values so that it moves
    smoothly when a weight changes (two equal weights: the middle)."""
    order = np.argsort(values)
    v = np.asarray(values, float)[order]
    w = np.asarray(weights, float)[order]
    total = float(w.sum())
    if total <= 0.:
        return 0.
    mid = (np.cumsum(w) - 0.5 * w) / total
    return float(np.interp(0.5, mid, v))


def _stands_out(p, k):
    """How far the peak at k stands out of the curve: the dip between it and
    its neighbours, as a share of its height (0..1). Like a prominence, but
    one that does not jump when a neighbour grows past the peak: a
    neighbouring peak counts as a limit the more, the nearer it comes to
    this peak's height (a lower neighbour adds its shortfall, against how
    far it rises out of the dip, to the dip; a mere ripple does not count)."""
    top = float(p[k])
    out = 1.
    for seq in (p[:k][::-1], p[k + 1:]):
        low = top
        best = None
        n = len(seq)
        for i in range(n):
            v = float(seq[i])
            if v < low:
                low = v
                continue
            if v >= top:
                best = (top - low) / top if best is None \
                    else min(best, (top - low) / top)
                break
            nxt = float(seq[i + 1]) if i + 1 < n else -1.
            prv = float(seq[i - 1]) if i > 0 else top
            if v > low and v >= nxt and v >= prv:       # a neighbouring peak
                # (a neighbour that hardly rises out of the dip is a ripple
                # on this peak's own top or flank, not a limit)
                c = (top - low) / top + (top - v) / (v - low) + 1. - _ramp(
                    (v - low) / top, PROM_FROM, PROM_FULL)
                best = c if best is None else min(best, c)
        # with no peak beside it as tall as itself: the whole dip, unless a
        # lower neighbour limits it sooner
        whole = (top - low) / top
        side = whole if best is None else min(best, whole)
        out = min(out, max(0., min(1., side)))
    return out


def _top(f, p, k, step=None):
    """A peak's height read between the measured points (the top of the
    parabola through the logarithms of the point and its neighbours), so
    that it does not rise and fall as the peak moves across the points."""
    if step is None:
        y0, y1, y2 = float(p[k - 1]), float(p[k]), float(p[k + 1])
    else:
        y0, y1, y2 = [float(np.interp(x, f, p)) for x in
                      (f[k] - step, f[k], f[k] + step)]
    if min(y0, y1, y2) <= 0. or y1 < y0 or y1 < y2:
        return float(y1)
    l0, l1, l2 = math.log(y0), math.log(y1), math.log(y2)
    bend = l0 - 2. * l1 + l2
    if bend >= 0.:
        return float(y1)
    d = max(-.5, min(.5, .5 * (l0 - l2) / bend))
    return float(min(1.25 * y1, math.exp(l1 - .25 * (l0 - l2) * d)))


def _rating_peaks(f, p, lo, hi, step=None):
    """The peaks the rating works with: every local maximum of the measured
    curve inside lo..hi, with its height, its place read between the points
    and how far it stands out (rho = prominence / height). A peak comes into
    being with rho 0 and counts by `phi`, which rises with rho from
    PROM_FROM to PROM_FULL: so no peak switches on or off, and a peak
    beside a taller one, which the peak finder for the old score smooths
    away, is still there. step: for a curve stored on a finer axis, the
    spacing of the measured points behind it."""
    out = []
    if len(p) < 3:
        return out
    for k in range(1, len(p) - 1):
        if not (p[k - 1] < p[k] >= p[k + 1]) or not lo <= f[k] <= hi \
                or p[k] <= 0:
            continue
        rho = _stands_out(p, k)
        phi = _ramp(rho, PROM_FROM, PROM_FULL)
        if phi <= 0.:
            continue
        fine = _fine(f, p, f[k]) if step is None \
            else _fine_stored(f, p, float(f[k]), step)
        out.append({"hz": float(f[k]), "fine": float(fine),
                    "h": _top(f, p, k, step), "rho": float(rho), "phi": phi})
    return out


# -- 0.45.0: what the shape term's alignment rests on (words and fields only:
# nothing here feeds a number of the rating)
ALIGN_CONFLICT_HZ = READ_FREE_HZ    # gaps this far either way point different ways
ALIGN_SAY_HZ = 0.05     # a shift under this reads as 0.0 Hz: not worth naming


def _align_evidence(gaps, used, weights=None, shift=None):
    """The pairs behind the common shift: gaps = their signed gaps (belt B
    minus belt A, Hz) of the pairs that steer it; used = the aligned match
    was credited; weights = those pairs' weights and shift = the shift the
    rating used (when given: the shift's median also reads between pairs of
    no weight, so it can lie off the middle of the counted pairs; more than
    the reading's own uncertainty off is flagged). Fields for the similarity
    term."""
    gaps = [float(g) for g in gaps]
    reason = None
    if len(gaps) == 1:
        reason = "one_pair"
    elif any(g >= ALIGN_CONFLICT_HZ for g in gaps) \
            and any(g <= -ALIGN_CONFLICT_HZ for g in gaps):
        reason = "conflicting"
    elif gaps and weights is not None and shift is not None \
            and abs(_weighted_median(gaps, weights) - float(shift)) \
            > READ_FREE_HZ:
        reason = "small_pairs"
    return {"align_pairs": len(gaps),
            "align_gaps_hz": [round(min(gaps), 2), round(max(gaps), 2)]
            if gaps else None,
            "align_spread_hz": round(max(gaps) - min(gaps), 2)
            if gaps else None,
            "align_low_confidence": reason is not None,
            "align_reason": reason,
            "align_used": bool(used and gaps)}


def _align_words(shift, ev):
    """The evidence for the shape term's text: '' when there is none."""
    n = ev.get("align_pairs") or 0
    gaps = ev.get("align_gaps_hz")
    # (a move that reads 0.0 Hz is no move worth naming)
    if not n or abs(shift) < ALIGN_SAY_HZ \
            or not isinstance(gaps, (list, tuple)) or len(gaps) != 2:
        return ""
    lo, hi = float(gaps[0]), float(gaps[1])
    if n == 1:
        txt = ("; the curves were moved %.1f Hz onto each other, as one peak "
               "pair shows (%+.1f Hz); one pair only, so the second figure is "
               "less sure" % (abs(shift), lo))
    else:
        txt = ("; the curves were moved %.1f Hz onto each other, as %d peak "
               "pairs show (%s)" % (
                   abs(shift), n, "each %+.1f Hz" % lo
                   if "%+.1f" % lo == "%+.1f" % hi else
                   "gaps from %+.1f to %+.1f Hz" % (lo, hi)))
        if ev.get("align_reason") == "conflicting":
            txt += ("; the pairs disagree in direction, so the second figure "
                    "is less sure")
        elif ev.get("align_reason") == "small_pairs":
            txt += ("; the move also leans on smaller peak pairs, so the "
                    "second figure is less sure")
    return txt


def _term_named(rt, name):
    for t in (rt or {}).get("terms") or []:
        if isinstance(t, dict) and t.get("name") == name:
            return t
    return None


def alignment_note(rt):
    """0.45.0: the alignment evidence as one sentence (console), or None when
    the aligned match was not credited (or not by a whole percent), or the
    result predates 0.45.0."""
    t = _term_named(rt, "similarity")
    if not t or not t.get("align_used") or not t.get("align_pairs"):
        return None
    if round(float(t.get("aligned") or 0.)) <= round(float(t.get("raw") or 0.)):
        return None     # the same whole percent: nothing worth a line
    words = _align_words(float(t.get("shift_hz") or 0.), t)
    if not words:
        return None
    return ("%.0f %% as measured, %.0f %% with the gap taken out%s" % (
        float(t.get("raw") or 0.), float(t.get("aligned") or 0.), words))


PEAK_UNSURE_RATIO = 1.5   # a single peak changing this much between a belt's
                          # runs: the level read there is less sure (shown only)


def peak_unsure(ratio):
    """From the ratio as it is shown (two decimals): "1.50x" is less sure."""
    return bool(round(float(ratio), 2) >= PEAK_UNSURE_RATIO)


def _peak_words(p, belt):
    """'1.65x between its runs (belt A at 61 Hz, 58-64 Hz: run 2 the
    stronger, run 1 the weaker)' from a stored peak_ratio."""
    where = ["belt %s at %.0f Hz" % (belt, float(p.get("hz") or 0.))]
    band = p.get("band_hz")
    runs = p.get("runs")
    extra = []
    if isinstance(band, (list, tuple)) and len(band) == 2:
        extra.append("%.0f-%.0f Hz" % (float(band[0]), float(band[1])))
    if isinstance(runs, (list, tuple)) and len(runs) == 2 \
            and runs[0] != runs[1]:
        extra.append("run %s the stronger, run %s the weaker" % (
            runs[0], runs[1]))
    if extra:
        where[0] += ", " + extra[0]
        if len(extra) > 1:
            where[0] += ": " + extra[1]
    return "%.2fx between its runs (%s)" % (float(p["ratio"]), where[0])


def peak_stability_note(rt):
    """0.45.0: the largest single-peak change between a belt's own runs as
    one sentence (console), or None (one run per belt, or not stored)."""
    t = _term_named(rt, "repeatability")
    if not t or not t.get("peak_ratio"):
        return None
    if round(float(t["peak_ratio"]), 2) <= 1.:
        return None     # no change at any peak: nothing worth a line
    p = {"ratio": t["peak_ratio"], "hz": t.get("peak_hz"),
         "band_hz": t.get("peak_band_hz"), "runs": t.get("peak_runs")}
    # (a rating stored by 0.44.1 has no flag: worked out from the ratio)
    unsure = t.get("peak_unsure")
    if unsure is None:
        unsure = peak_unsure(t["peak_ratio"])
    return ("a belt's level changed at most %s%s" % (
        _peak_words(p, t.get("peak_belt") or "?"),
        "; a change that large at one place makes the level read there less "
        "sure" if unsure else ""))


def rating(axis, a, b, band, sim, rows, lone, raw=None):
    """The belt rating (version 2) of two curves on the common axis: band =
    the part inside the sweep, sim = their raw similarity (0..1). rows and
    lone (the peak finder's pairs and lone peaks, as the old score uses
    them) only choose words here; raw = (freqs A, curve A, freqs B, curve
    B) as measured, when at hand.

    100 minus the points of four terms. The rating is worked out from the
    curves so that it changes smoothly with them: a peak counts by how far
    it stands out (_rating_peaks), by its height (small_weight,
    rank_weight) and by its distance from the sweep's end, never all or
    nothing, and losing sight of a peak never makes anything cheaper.

    * Every peak P of either belt: U = what LEVEL_POINTS gives for the two
      belts' power in one band around P's own frequency. A peak the other
      belt lacks, one that is much weaker there, and one that sits
      elsewhere there all show in it.
    * Peaks are paired across the belts, nearest first, up to PAIR_HZ.
      A pair's frequency gap, as a share of the frequency
      (gap_equivalent), read on GAP_POINTS: G. Its level, each belt read
      around its own peak: L. Peaks left over, of comparable height, one
      on each belt, are one resonance moved far apart: a pair as well.
    * Frequency term: the largest G. Level term: the largest of L, of the
      whole sweep's level, and of what a peak's U costs beyond its own
      pair's G (so a gap is not charged twice). Peaks without a partner:
      their U where it leads, and the lone-peak points beyond it.
    * Shape: Pearson's match, raw and with the curves moved onto each
      other by the pairs' common shift; the better counts."""
    eps = 1e-30
    lo, f_top = float(axis[band][0]), float(axis[band][-1])

    def edge(*hz):
        """How much a peak this near the sweep's top counts (0..1)."""
        return _ramp(f_top - max(hz), EDGE_ZERO_HZ, EDGE_FULL_HZ)

    if raw is not None:
        pa = _rating_peaks(raw[0], raw[1], lo, f_top)
        pb = _rating_peaks(raw[2], raw[3], lo, f_top)
    else:
        pa = _rating_peaks(axis, a, lo, f_top, _knot_step(axis, a))
        pb = _rating_peaks(axis, b, lo, f_top, _knot_step(axis, b))
        # stored curves are coarser than the recording: where the analysis
        # stored its own finer reading of a peak, that is the better one
        for ps, key, belt, step in ((pa, "a_fine_hz", "A", _knot_step(axis, a)),
                                    (pb, "b_fine_hz", "B", _knot_step(axis, b))):
            read = [float(r[key]) for r in rows if r.get(key) is not None] \
                + [float(x["fine_hz"]) for x in lone
                   if x.get("belt") == belt and x.get("fine_hz") is not None]
            for x in ps:
                near = [v for v in read if abs(v - x["fine"]) <= step]
                if near:
                    x["fine"] = min(near, key=lambda v: abs(v - x["fine"]))
    top_a = max([float(a[band].max()), eps] + [x["h"] for x in pa])
    top_b = max([float(b[band].max()), eps] + [x["h"] for x in pb])
    top_any = max(top_a, top_b)
    for belt, ps, own, other, top in (("A", pa, a, b, top_a),
                                      ("B", pb, b, a, top_b)):
        for x in ps:
            x["belt"] = belt
            x["sigma"] = min(1., x["h"] / top)
            x["edge"] = edge(x["fine"])
            mine = _band_power(axis, own, x["fine"], OWN_BAND)
            theirs = _band_power(axis, other, x["fine"], OWN_BAND)
            x["ratio"] = mine / theirs if theirs > 0 else 1e9
            x["u"] = (_along(LEVEL_POINTS, max(1., x["ratio"]))
                      * _ramp(x["sigma"], FADE_FROM, OWN_FULL)
                      * x["edge"] * x["phi"])
            have = float(np.interp(x["fine"], axis, other))
            x["lone"] = (LONE_POINTS * x["sigma"]
                         * max(0., 1. - have / x["h"]) * x["edge"]
                         * _ramp(x["sigma"], FADE_FROM, FADE_REL) * x["phi"])
            # a peak the other belt lacks (under a third of its power
            # there) costs a little more than a pair moved fully apart,
            # so that losing sight of a partner never makes it cheaper
            x["floor"] = (LONE_OVER * GAP_POINTS[-1][1]
                          * rank_weight(x["sigma"])
                          * _ramp(x["ratio"], LEVEL_FREE, LACK_RATIO)
                          * x["edge"]
                          * _ramp(x["rho"], PROM_FROM, PROM_CLEAR))
            x["pair"] = None

    # -- pairs: nearest first (a peak that hardly stands out is a poor
    # partner: it counts as PAIR_HZ farther away, less what it stands out)
    cand = sorted((abs(y["fine"] - x["fine"])
                   + PAIR_HZ * (1. - min(x["phi"], y["phi"])), i, j)
                  for i, x in enumerate(pa) for j, y in enumerate(pb)
                  if abs(y["fine"] - x["fine"]) <= PAIR_HZ)
    pairs = []

    def join(x, y, far):
        q = {"a": x, "b": y, "far": far, "fa": x["fine"], "fb": y["fine"],
             "phi": min(x["phi"], y["phi"]) * far,
             "label": "the peaks at %.0f Hz (belt A) and %.0f Hz (belt B)"
                      % (x["fine"], y["fine"])}
        x["pair"] = y["pair"] = q
        pairs.append(q)
    for _d, i, j in cand:
        if pa[i]["pair"] is None and pb[j]["pair"] is None:
            join(pa[i], pb[j], 1.)
    # far pairs: what is left, of comparable height (in full within
    # FAR_HEIGHT x, not at all from FAR_HEIGHT_NOT x)
    left_a = [x for x in pa if x["pair"] is None]
    left_b = [y for y in pb if y["pair"] is None]

    def alike(x, y):
        r = max(x["sigma"], y["sigma"]) / max(min(x["sigma"], y["sigma"]), eps)
        return 1. - _ramp(r, FAR_HEIGHT, FAR_HEIGHT_NOT)
    cand = sorted((abs(y["fine"] - x["fine"]), i, j)
                  for i, x in enumerate(left_a) for j, y in enumerate(left_b)
                  if alike(x, y) > 0.)
    for _d, i, j in cand:
        if left_a[i]["pair"] is None and left_b[j]["pair"] is None:
            join(left_a[i], left_b[j], alike(left_a[i], left_b[j]))

    def known(q):
        """The peak finder (whose pairs the page lists) has this pair too,
        or has both its peaks as lone peaks."""
        for r in rows:
            if abs(r["a_fine_hz"] - q["fa"]) <= 1. \
                    and abs(r["b_fine_hz"] - q["fb"]) <= 1.:
                return "peak pair %s" % r["label"]
        if any(x["belt"] == "A" and abs(x["hz"] - q["a"]["hz"]) <= 1.
               for x in lone) and \
                any(x["belt"] == "B" and abs(x["hz"] - q["b"]["hz"]) <= 1.
                    for x in lone):
            return q["label"]
        return None

    for q in pairs:
        x, y = q["a"], q["b"]
        # a pair is as tall as the smaller of its two peaks, each against
        # its own belt's tallest (a partner riding up a neighbour's skirt
        # does not make the pair count more)
        q["rel"] = min(x["sigma"], y["sigma"])
        q["relmax"] = max(x["h"], y["h"]) / top_any
        q["edge"] = edge(q["fa"], q["fb"])
        q["gap"] = abs(q["fb"] - q["fa"])
        q["eq"] = gap_equivalent(q["gap"], 0.5 * (q["fa"] + q["fb"]))
        q["raw"] = _along(GAP_POINTS, q["eq"])        # before the weights
        full = rank_weight(q["rel"]) * q["edge"] * q["raw"]
        if q["far"] < 1.:
            q["pts"] = full * q["phi"]
        else:
            # as one of the two stops standing out as a peak, the other
            # becomes a peak without a partner, step by step
            fa_, fb_ = x["phi"], y["phi"]
            k = min(fa_, fb_) / max(fa_, fb_, eps)
            keep = x if fa_ >= fb_ else y
            q["pts"] = (max(fa_, fb_) * k * full + (1. - k) * keep["floor"]) \
                if k < 1. else full * q["phi"]
            if k < 1.:
                # the part that is the keeper standing alone
                q["alone"] = ((1. - k) * keep["floor"], keep)
        q["known"] = known(q)
        if q["known"] and not q["far"] < 1.:
            q["label"] = q["known"]
        # level, each belt read around its own peak
        ba = _band_power(axis, a, q["fa"])
        bb = _band_power(axis, b, q["fb"])
        q["lev"] = max(ba, bb) / min(ba, bb) if min(ba, bb) > 0 else None
        q["strong"] = "A" if ba > bb else "B"
        q["lpts"] = 0. if q["lev"] is None else (
            _along(LEVEL_POINTS, q["lev"]) * small_weight(q["rel"])
            * q["edge"] * q["phi"])
    counts = [q for q in pairs if q["phi"] * q["edge"] > 0.]
    # (the largest gap is only worth naming for a pair that counts for
    # something: not for two bumps in the noise)
    named = [q for q in counts
             if rank_weight(q["rel"]) * q["edge"] * q["phi"] >= NAME_WEIGHT]
    # 0.44.1: the pair the frequency term shows is the one that costs most.
    # When none costs anything, it is the widest pair that counts (named),
    # not a pair that costs nothing because of its weights; ties go to the
    # lower frequency, so the same curves always name the same pair. (When
    # no pair costs, which pair is shown changes no number: its cost is 0.)
    tie = lambda q: (round(q["gap"], 2), -(q["fa"] + q["fb"]))
    costing = [q for q in counts if q["pts"] > 0.]
    if costing:
        worst = max(costing, key=lambda q: (q["pts"],) + tie(q))
    elif counts:
        worst = max(named or counts, key=tie)
    else:
        worst = None
    widest = max(named, key=tie) if named else worst
    # the largest gap measured: any pair whose two peaks the peak finder
    # would see (each at least PEAK_REL of its belt's tallest, standing out
    # as a peak), whether it counts or not
    measured = [q for q in pairs
                if q["rel"] >= MEASURED_REL and q["phi"] >= MEASURED_PHI]
    m_widest = max(measured, key=tie) if measured else None
    p_gap = worst["pts"] if worst else 0.

    # rule 3. A pair is among the tallest by its height against the tallest
    # peaks, read both ways (the two belts' heights together, and the
    # taller of the two). "Check tension" needs a counted gap in a pair
    # that is among the tallest both ways; "the tallest peaks line up" may
    # be said only when every pair among them either way is within the
    # free gap (and within READ_FULL_HZ).
    def tall(q, both):
        t = (q["rel"] >= RANK_FULL_REL, q["relmax"] >= RANK_FULL_REL)
        return all(t) if both else any(t)
    gap_on_top = any(q["raw"] > 0. and q["phi"] >= 0.5 and q["known"]
                     for q in counts if tall(q, True))
    lined_up = bool(counts) and all(
        q["raw"] <= 0. and q["gap"] <= READ_FULL_HZ
        for q in counts if tall(q, False))
    for r in rows:      # and the pairs the page lists say the same
        if max(r["a_psd"], r["b_psd"]) >= RANK_FULL_REL * max(
                [max(x["a_psd"], x["b_psd"]) for x in rows]) \
                and abs(r["b_fine_hz"] - r["a_fine_hz"]) > READ_FULL_HZ:
            lined_up = False

    # -- shape: raw, and with the pairs' common shift taken out
    raw_pct = 100. * float(sim)
    wts = [math.sqrt(q["a"]["h"] * q["b"]["h"])
           * _ramp(q["rel"], ALIGN_REL - 0.1, ALIGN_REL) * q["edge"] * q["phi"]
           for q in pairs]
    shift = _weighted_median([q["fb"] - q["fa"] for q in pairs], wts) \
        if pairs and sum(wts) > 0. else 0.
    aligned_pct = raw_pct
    if abs(shift) > 1e-9:
        aligned_pct = 100. * similarity(_shifted(axis, a, -0.5 * shift)[band],
                                        _shifted(axis, b, 0.5 * shift)[band])
    sim_pct = max(raw_pct, aligned_pct)
    p_sim = _along(SIM_POINTS, sim_pct)
    # 0.45.0 (words and fields only): what the shift above rests on
    align = _align_evidence(
        [q["fb"] - q["fa"] for q, w in zip(pairs, wts) if w > 0.],
        aligned_pct > raw_pct + 0.05, [w for w in wts if w > 0.], shift)

    # -- level: the whole sweep, each pair around its own peaks, and each
    # peak's own band beyond what its pair's gap already costs
    items = []          # (points, ratio, where, stronger belt, lone peak)
    sa, sb = float(a[band].sum()), float(b[band].sum())
    if min(sa, sb) > 0:
        ratio = max(sa, sb) / min(sa, sb)
        items.append((_along(LEVEL_POINTS, ratio), ratio, "the whole sweep",
                      "A" if sa > sb else "B", None))
    for q in pairs:
        if q["lev"] is not None:
            items.append((max(0., q["lpts"] - q["pts"]), q["lev"],
                          q["label"].replace("peak pair", "pair"),
                          q["strong"], None))
    for x in pa + pb:
        q = x["pair"]
        mine = max(x["u"], x["floor"]) if q is None else x["u"]
        items.append((max(0., mine - (q["pts"] if q else 0.)), x["ratio"],
                      "%.0f Hz" % x["fine"], x["belt"],
                      x if q is None else None))
    lead = max(items, key=lambda t: (t[0], t[1])) if items else None
    p_all = lead[0] if lead else 0.
    paired_part = max([t[0] for t in items if t[4] is None] or [0.])
    # a peak without a partner that leads: what it costs beyond the rest
    # is shown as a peak on one belt only; the sum stays the same
    p_lev = paired_part
    p_lone = p_all - paired_part
    alone = [x for x in pa + pb if x["pair"] is None]
    # a far pair that does not fully count as one leaves its peaks partly lone
    for q in pairs:
        if q["far"] < 1.:
            for x in (q["a"], q["b"]):
                p_lone += (1. - q["far"]) * max(0., x["lone"] - x["u"])
    p_lone += sum(max(0., x["lone"] - x["u"]) for x in alone)
    p_lone = min(LONE_MAX, p_lone)
    lev_item = max([t for t in items if t[4] is None] or [None],
                   key=lambda t: (t[0], t[1]) if t else (0., 0.))
    shown_lone = [x for x in alone if max(x["lone"], x["u"]) > 0.5]
    faint = None
    # a pair whose one peak hardly stands out any more: what its other
    # peak costs for standing alone is shown with the peaks on one belt
    # only, not as a frequency gap. The sum stays the same.
    move = 0.
    if worst is not None and worst.get("alone") and worst["alone"][0] > 0.:
        move = min(p_gap, worst["alone"][0])
        p_gap, p_lone = p_gap - move, p_lone + move
        if move > 0.5:
            faint = worst["alone"][1]
            shown_lone.append(faint)
    big = max([x["sigma"] for x in shown_lone or alone] or [0.]) \
        if p_lone > 0.05 else 0.
    # 0.44.1 (words only): where the lone-peak points come from, peak by
    # peak, so that the term's words name what costs (R3-6). Each entry:
    # [points, peak, kind, its far partner]. The points above stay as they
    # are; this only follows them.
    whence = {}

    def came(x, pts, kind, other=None):
        if pts > 0.:
            e = whence.setdefault(id(x), [0., x, kind, other])
            e[0] += pts
    if lead is not None and lead[4] is not None:
        came(lead[4], p_all - paired_part, "alone")
    for q in pairs:
        if q["far"] < 1.:
            for x, y in ((q["a"], q["b"]), (q["b"], q["a"])):
                came(x, (1. - q["far"]) * max(0., x["lone"] - x["u"]), "far", y)
    for x in alone:
        came(x, max(0., x["lone"] - x["u"]), "alone")
    if move > 0.:
        came(worst["alone"][1], move, "faint")

    def why_less(q, freq=True):
        """0.44.1: why a pair's gap costs less than the gap alone would (its
        actual weights), in words; [] when nothing takes from it. freq: say
        so when its frequency makes it count less."""
        out = []
        if freq and q["eq"] < q["gap"] - 0.15 and q["gap"] >= READ_FULL_HZ:
            out.append("at %.0f Hz it counts like %.1f Hz at %g Hz"
                       % (0.5 * (q["fa"] + q["fb"]), q["eq"], GAP_REF_HZ))
        if q["gap"] <= READ_FREE_HZ:
            out.append("up to %g Hz is the reading's own uncertainty"
                       % READ_FREE_HZ)
        elif q["gap"] < READ_FULL_HZ:
            out.append("a gap under %g Hz counts only in part (up to %g Hz "
                       "is the reading's own uncertainty)"
                       % (READ_FULL_HZ, READ_FREE_HZ))
        if small_weight(q["rel"]) <= 0.:
            out.append("the smaller of its two peaks is only %.0f %% of its "
                       "belt's tallest, too small to read a gap from"
                       % (100. * q["rel"]))
        elif rank_weight(q["rel"]) < 0.95:
            out.append("the smaller of its two peaks is %.0f %% of its "
                       "belt's tallest, and a smaller pair counts less"
                       % (100. * q["rel"]))
        if q["edge"] <= 0.:
            out.append("it is within %g Hz of the sweep's end, which cuts a "
                       "peak off, so it is not counted" % EDGE_ZERO_HZ)
        elif q["edge"] < 0.95:
            out.append("it is near the sweep's end (%.0f Hz), where a peak "
                       "is read less surely" % f_top)
        if q["far"] < 0.95:
            out.append("its two peaks are far apart and unlike in height, so "
                       "they may not be one resonance")
        if min(q["a"]["phi"], q["b"]["phi"]) < 0.95:
            out.append("one of its peaks hardly stands out of the curve")
        return out

    def said_gap(q):
        return "%s %s %.1f Hz apart" % (
            q["label"], "is" if q["label"].startswith("peak pair") else "are",
            q["gap"])

    if worst is None:
        gap_text = "no peak pair to compare"
    else:
        gap_text = said_gap(worst)
        why = why_less(worst, freq=not p_gap)
        if not p_gap:
            if worst["pts"] > 0.:
                # its cost is shown with the peaks on one belt only
                gap_text += (" (counted with the peaks on one belt only, as "
                             "one of the two hardly stands out)")
            elif worst["raw"] <= 0.:
                gap_text += " (a gap this small costs nothing)"
            else:
                gap_text += " (this costs nothing: %s)" % "; ".join(why)
        else:
            if abs(worst["eq"] - worst["gap"]) > 0.15:
                gap_text += (", which at %.0f Hz counts like %.1f Hz at %g Hz"
                             % (0.5 * (worst["fa"] + worst["fb"]), worst["eq"],
                                GAP_REF_HZ))
            if why and worst["pts"] < worst["raw"] - 0.05:
                gap_text += " (it costs less: %s)" % "; ".join(why)
        other = m_widest if m_widest is not None and (
            widest is None or m_widest["gap"] >= widest["gap"]) else widest
        if other is not None and other is not worst \
                and other["gap"] > worst["gap"] + 0.05:
            ow = why_less(other)
            gap_text += ("; the largest gap measured is %.1f Hz, at %s, which "
                         "%s" % (other["gap"], other["label"],
                                 "%s: %s" % ("costs nothing"
                                             if other["pts"] <= 0. else
                                             "counts less", "; ".join(ow))
                                 if ow else "counts less (a smaller peak, a "
                                 "higher frequency or the sweep's end)"))
    if lev_item is None:
        lev_val, lev_text = None, "no level to compare"
    else:
        lev_val = lev_item[1]
        lev_text = ("belt %s responds %.2fx as strongly at %s%s" % (
            lev_item[3], lev_item[1], lev_item[2],
            " (up to %.2fx costs nothing)" % LEVEL_FREE if not p_lev else "")
            if lev_item[1] < 99.5 else
            "belt %s responds more than 100x as strongly at %s"
            % (lev_item[3], lev_item[2]))
    terms = [
        dict(_term("similarity", "Curve similarity", round(sim_pct, 1), "%",
                   p_sim, "the two curves match %.0f %% in shape%s%s" % (
                       sim_pct, " (%.0f %% as measured; %.0f %% with the "
                       "frequency gap between them taken out, which is scored "
                       "on its own)" % (raw_pct, aligned_pct)
                       if aligned_pct > raw_pct + 0.05 else "",
                       "" if p_sim else " (from %.0f %% up costs nothing)"
                       % SIM_FREE_PCT)),
             raw=round(raw_pct, 1), aligned=round(aligned_pct, 1),
             shift_hz=round(shift, 2), **align),
        dict(_term("frequency_gap", "Frequency gap in a peak pair",
                   None if worst is None else round(worst["gap"], 2), "Hz",
                   p_gap, gap_text),
             largest_hz=None if widest is None else round(widest["gap"], 2),
             equivalent_hz=None if worst is None else round(worst["eq"], 2),
             # 0.44.1: the three gaps apart. largest_measured_hz: any pair
             # the peak finder would see; largest_hz (as before): the widest
             # pair that counts; costliest_hz: the pair that costs most
             # (None when no pair costs anything)
             largest_measured_hz=None if m_widest is None
             else round(m_widest["gap"], 2),
             costliest_hz=round(worst["gap"], 2)
             if worst is not None and p_gap > 0. else None),
        _term("level", "Level difference",
              None if lev_val is None else round(min(lev_val, 999.), 2), "x",
              p_lev, lev_text),
        _term("unpaired", "Peaks without a partner", round(100. * big, 0), "%",
              p_lone, "every peak has a partner on the other belt"
              if p_lone <= 0.05 or not shown_lone else "%s" % "; ".join(
                  "the peak at %.0f Hz %s on belt %s only (%.0f %% of that "
                  "belt's tallest peak)" % (
                      x["fine"], "stands out" if x is faint else "shows",
                      x["belt"], 100. * x["sigma"])
                  for x in shown_lone)),
        _term("resonances", "Resonances", len(rows), "", 0.,
              "%d matched peak pair%s; shown, not scored" % (
                  len(rows), "" if len(rows) == 1 else "s"), True),
        _term("repeatability", "Run-to-run agreement", None, "%", 0.,
              "one run per belt: agreement not measured", True)]
    # What the three other terms cost lowers the curves' match as well: the
    # shape term counts what goes beyond SIM_SHARE of them, so that one
    # difference is not charged in full twice.
    p_sim = max(0., p_sim - SIM_SHARE * (p_gap + p_lev + p_lone))
    exact = max(0., min(100., 100. - p_sim - p_gap - p_lev - p_lone))
    # rule 11: one rounding. The whole number is the score, and the verdict
    # is taken from that same number.
    score = int(math.floor(exact + 0.5))
    # 0.44.1: the points each term shows, to one decimal, so that they add
    # up to a total that rounds to the score (_shown_tenths). Shown only:
    # the score above is worked out from the exact points.
    exact_pts = (p_sim, p_gap, p_lev, p_lone)
    shown, total = _shown_tenths(exact_pts, score)
    for t, k, v in zip(terms[:4], shown, exact_pts):
        t["effect"] = -k / 10. if k else 0.0
        # 0.44.1: the exact points (to 3 decimals), which decide whether a
        # cause is named (_lead); the score is worked out from these too
        t["points_exact"] = round(float(v), 3)
    if terms[3]["effect"] and not shown_lone:
        # the term shows points, yet no peak stands as "on one belt only":
        # say where they come from (R3-6)
        said = sorted(whence.values(), key=lambda e: -e[0])
        said = [e for e in said if e[0] >= 0.05 * said[0][0]][:3] \
            if said else []
        words = []
        for pts, x, kind, other in said:
            if kind == "far":
                words.append("the peak at %.0f Hz on belt %s has its nearest "
                             "partner far off (%.0f Hz on belt %s, of a "
                             "different height), so it counts partly as on "
                             "one belt only" % (x["fine"], x["belt"],
                                                other["fine"], other["belt"]))
            elif kind == "faint":
                words.append("the peak at %.0f Hz stands out on belt %s, "
                             "while its partner on the other belt hardly "
                             "stands out" % (x["fine"], x["belt"]))
            else:
                words.append("the peak at %.0f Hz on belt %s is much weaker "
                             "or missing on the other belt (%.0f %% of that "
                             "belt's tallest peak)" % (x["fine"], x["belt"],
                                                       100. * x["sigma"]))
        terms[3]["text"] = "; ".join(words) if words else (
            "a peak's partner on the other belt is weak or missing")
        if said:
            terms[3]["value"] = round(100. * max(e[1]["sigma"] for e in said), 0)
    elif not terms[3]["effect"] and not shown_lone:
        terms[3]["text"] = "every peak has a partner on the other belt"
    taken = [(v, t) for v, t in zip((p_sim, p_gap, p_lev, p_lone), terms) if v]
    main = max(taken, key=lambda x: x[0])[1]["name"] if taken else None
    # a counted gap that costs a good part of what the shape costs is named
    # as the cause: a frequency gap also changes the shape
    if main == "similarity" and p_gap > 0. and p_gap >= 0.5 * p_sim:
        main = "frequency_gap"
    verdict = rating_verdict(score, "frequency_gap" if main == "frequency_gap"
                             and gap_on_top else "other")
    # what the rating went by, for the page's table and chart: the pairs
    # that count for something (and the one that costs), the peaks that
    # show on one belt only; named as the sentences name them
    used = sorted([q for q in counts if q is worst and q["pts"] > 0.5
                   or rank_weight(q["rel"]) * q["edge"] * q["phi"]
                   >= NAME_WEIGHT], key=lambda q: q["fa"] + q["fb"])
    # (a pair shown as "stands out on one belt only" is listed as that)
    used = [q for q in used if not (q is worst and faint is not None)]
    out_pairs = [{"label": q["label"],
                  "short": q["label"].replace("peak pair ", "")
                  if q["label"].startswith("peak pair ")
                  else "%.0f / %.0f Hz" % (q["fa"], q["fb"]),
                  "a_hz": round(float(q["fa"]), 1),
                  "b_hz": round(float(q["fb"]), 1),
                  "gap_hz": round(float(q["fb"] - q["fa"]), 1),
                  "a_rel": round(float(q["a"]["sigma"]), 3),
                  "b_rel": round(float(q["b"]["sigma"]), 3),
                  "costs": bool(q is worst and q["pts"] > 0.5)} for q in used]
    out_lone = [{"belt": x["belt"], "hz": round(float(x["fine"]), 1),
                 "rel": round(float(x["sigma"]), 3),
                 "faint_partner": x is faint}
                for x in sorted(shown_lone, key=lambda x: x["fine"])] \
        if p_lone > 0.05 else []
    marks = sorted(
        [{"hz": round(0.5 * (q["fa"] + q["fb"]), 1), "text": e["short"]}
         for q, e in zip(used, out_pairs)]
        + [{"hz": x["hz"], "text": "%s only" % x["belt"]} for x in out_lone],
        key=lambda m: m["hz"])
    out = {"version": RATING_VERSION, "score": score,
           "pairs": out_pairs, "lone": out_lone, "marks": marks,
           "verdict": verdict, "main": main, "terms": terms,
           "sum": _rating_sum(score, terms, total),
           "gap_on_main_pair": bool(gap_on_top),
           "tallest_line_up": bool(lined_up)}
    out["lead"] = _lead(out)
    out["text"] = _rating_text(out)
    # 0.45.0: the alignment's evidence goes into the shape term's own text
    # (the breakdown) only, after the card's sentence above was made from it
    words = _align_words(shift, align)
    if words and aligned_pct > raw_pct + 0.05:
        terms[0]["text"] = terms[0]["text"].replace(
            "scored on its own)", "scored on its own%s)" % words, 1)
    return out


LEAD_POINTS = 0.5       # a cause is named first only from this many points


def _shown_tenths(points, score):
    """0.44.1: the points of the four terms as whole tenths, and the total
    they leave (in tenths of a point, 1000 = 100): each term is its points
    rounded to one decimal, except that where those do not add up to a
    total that rounds to the score (possible when several terms were
    rounded the same way), the fewest terms are moved by 0.1 (the one
    rounded furthest first). So 100 minus what the terms show is a
    number that rounds to the score shown, and the table, the sum line and
    the score agree. A total under 0 (the score is held at 0) is shown as
    it is."""
    pts = [max(0., float(p)) for p in points]
    plain = [int(math.floor(10. * p + 0.5)) for p in pts]
    raw = 100. - sum(pts)
    if raw < 0. or not any(p > 0. for p in pts):
        return plain, 1000 - sum(plain)
    # the total must round (half up) to the score; where the plain
    # roundings already give such a total, they stand
    have = 1000 - sum(plain)
    want = min(max(have, 10 * score - 5), 10 * score + 4)
    need = (1000 - want) - sum(plain)
    shown = list(plain)
    rem = [10. * p - k for p, k in zip(pts, plain)]     # -0.5 .. 0.5
    while need:
        if need > 0:
            # the term that was rounded down the most gets 0.1 more
            # (a term is not pushed up to half a point when another can
            # take the 0.1: half a point is where a cause is named)
            cand = [i for i in range(4) if pts[i] > 0.]
            i = max(cand, key=lambda i: (shown[i] != 4, rem[i], pts[i]))
            shown[i] += 1
            rem[i] -= 1.
            need -= 1
        else:
            cand = [i for i in range(4) if shown[i] > 0]
            if not cand:
                break
            i = min(cand, key=lambda i: (shown[i] == 5, rem[i], -pts[i]))
            shown[i] -= 1
            rem[i] += 1.
            need += 1
    return shown, 1000 - sum(shown)


def _rating_sum(score, terms, total=None):
    """The arithmetic line: 100, less each term's points as shown, = the
    total, rounded to the score. total: in tenths (1000 = 100); worked out
    from the terms when not given."""
    words = {"similarity": "curves %.0f %% alike",
             "frequency_gap": "%.1f Hz gap", "level": "level %.2fx",
             "unpaired": "lone peak %.0f %%"}
    s = "100"
    off = 0
    for t in terms:
        if t["effect"] and not t["shown_only"]:
            k = int(round(-10. * t["effect"]))
            off += k
            s += " - %.1f (%s)" % (k / 10., words[t["name"]] % t["value"])
    if total is None:
        total = 1000 - off
    if total < 0:
        return "%s = %.1f, which counts as %d" % (s, total / 10., score)
    if total % 10 == 0 and total // 10 == score:
        return "%s = %d" % (s, score)
    return "%s = %.1f, rounded to %d" % (s, total / 10., score)


def _lead(r):
    """0.44.1: the term the sentence names first, or None when the belts
    are said to match: a cause is named only below 100 and only when it
    costs at least LEAD_POINTS (as shown). The rating's own cause ("main",
    which also decides the verdict under 55) is named when it qualifies,
    else the term that costs most."""
    if r.get("score") is None or r["score"] >= 100:
        return None
    # (the exact points where the rating has them, R3-7: a term shown as
    # 0.5 only so that the sum adds up is not a cause; results of 0.44.0
    # have only the shown points)
    pts = {t["name"]: float(t["points_exact"])
           if isinstance(t.get("points_exact"), (int, float))
           else -float(t.get("effect") or 0.) for t in r["terms"]
           if not t.get("shown_only")}
    if r.get("main") and pts.get(r["main"], 0.) >= LEAD_POINTS:
        return r["main"]
    best = max(pts, key=lambda k: pts[k]) if pts else None
    return best if best is not None and pts[best] >= LEAD_POINTS else None


def _rating_text(r):
    """One or two sentences: why this rating."""
    if r["score"] is None:
        return r.get("text") or ""
    t = {x["name"]: x for x in r["terms"]}
    lead_name = r.get("lead", _lead(r))
    if not lead_name:
        if not r["main"]:
            return ("The two belts match: the curves are alike, the paired "
                    "peaks line up in frequency and level, and no peak is on "
                    "one belt only.")
        if r["score"] >= 100:
            return ("The two belts match: the small differences measured "
                    "between them are too small to cost a point.")
        lost = 100 - r["score"]
        return ("The two belts match: the small differences measured between "
                "them cost %d point%s in all, none of them more than half a "
                "point." % (lost, "" if lost == 1 else "s"))
    lead = t[lead_name]
    why = {"similarity": "The curves differ in shape (%s)." % lead["text"],
           "frequency_gap": ("The belts differ in frequency: %s. A gap like "
                             "this usually means the two belts are not "
                             "equally tight; check that both have the same "
                             "tension." % lead["text"])
           if r.get("gap_on_main_pair", True) else
           ("One resonance differs between the belts: %s. The tallest peaks "
            "line up, and a tension difference would move them apart too, so "
            "look at what differs between the two belt paths (an idler, a "
            "pulley, a loose part) before changing the tension."
            % lead["text"])
           if r.get("tallest_line_up") else
           ("One resonance differs between the belts: %s. Look at what "
            "differs between the two belt paths (an idler, a pulley, a loose "
            "part) as well as at the tension." % lead["text"]),
           "level": "One belt's path responds more strongly: %s. That is not "
                    "a tension reading; look for a part that rubs or binds on "
                    "that path, and check how the sensor is mounted."
                    % lead["text"],
           "unpaired": "Some peaks show on one belt only: %s. Look for a "
                       "loose part on that belt's path." % lead["text"]}
    s = why[lead_name]
    if r["verdict"] in ("Excellent", "Good"):
        s += " It is small: the belts still read %s." % r["verdict"].lower()
    return s


def unrated(verdict, text, terms=None):
    """A rating with no score (runs disagree, flat curve)."""
    return {"version": RATING_VERSION, "score": None, "verdict": verdict,
            "main": None, "terms": terms or [], "sum": None, "text": text}


def set_repeatability(rat, ra, rb, n):
    """Put the worst run-to-run match of the two belts into the shown-only
    term (in place)."""
    worst = min(ra["r"], rb["r"])
    for t in rat.get("terms") or []:
        if t["name"] == "repeatability":
            t["value"] = round(100. * max(0., worst), 1)
            lvl = max([float(x.get("level_ratio") or 1.) for x in (ra, rb)])
            t["level_ratio"] = round(lvl, 2)
            t["text"] = ("%d runs per belt; the least alike two runs of one "
                         "belt match %.0f %% (%.0f %% is needed for a rating)"
                         "%s; shown, not scored" % (
                             n, 100. * max(0., worst), 100. * STABLE_R,
                             ", and a belt's level changed at most %.2fx "
                             "between its runs (under %gx is needed)"
                             % (lvl, LEVEL_RUNS)
                             if ra.get("level_ratio") else ""))
            # 0.44.1 (BELT-01): the largest change at a single peak, shown
            # only (results before 0.44.1 do not have it)
            pk = [(x["peak_ratio"], name) for name, x in (("A", ra), ("B", rb))
                  if isinstance(x.get("peak_ratio"), dict)
                  and x["peak_ratio"].get("ratio")]
            if pk:
                (p, name) = max(pk, key=lambda v: float(v[0]["ratio"]))
                t["peak_ratio"] = round(float(p["ratio"]), 2)
                t["peak_hz"] = p.get("hz")
                t["peak_belt"] = name
                # 0.45.0 (shown only): which runs, which band, and whether
                # the change is large enough to make that peak's level less
                # sure. Within one belt; the scored level term (between the
                # belts) is left as it is.
                runs = p.get("runs")
                if isinstance(runs, (list, tuple)) and len(runs) == 2 \
                        and runs[0] != runs[1]:
                    t["peak_runs"] = list(runs)
                band = p.get("band_hz")
                if isinstance(band, (list, tuple)) and len(band) == 2:
                    t["peak_band_hz"] = [float(band[0]), float(band[1])]
                t["peak_unsure"] = peak_unsure(p["ratio"])
                t["text"] = t["text"].replace(
                    "; shown, not scored",
                    "; at a single peak a belt's level changed at most %s%s; "
                    "shown, not scored" % (
                        _peak_words(p, name),
                        "; a change that large at one place makes the level "
                        "read there less sure" if t["peak_unsure"] else ""))


def without_level_text(plain, health):
    """The line shown beside the rating when the level difference lowered the
    score: the same score with the level factor left out. None when the two
    read the same (same whole number, same rating)."""
    say = lambda s: "%.0f (%s)" % (s, verdict_for(s))
    if say(plain) == say(health):
        return None
    # 0.44.0: this belongs to the old compatibility score, not to the rating
    return ("Without the level difference: %s. This is for comparison only; "
            "the old compatibility score is %s. A level difference by itself "
            "is not a tension "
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


PEAK_RUNS_REL = 0.25      # BELT-01: peaks this tall against the tallest ...
PEAK_RUNS_PHI = 0.5       # ... standing out this well get their own ratio


def _peak_ratio(axis, curves, lo, hi, label):
    """0.44.1 (BELT-01, shown only): the largest change of one peak's power
    between a belt's runs: each clear peak of the runs' mean curve, its band
    power run against run. {"ratio", "hz", "runs": [stronger, weaker],
    "band_hz": [lo, hi], "unsure"} or None. The whole-sweep level and Pearson's match can both miss a
    smaller peak that changes while the tallest stays put."""
    if len(curves) < 2:
        return None
    mean = np.mean(curves, axis=0)
    pk = [x for x in _rating_peaks(axis, mean, lo, hi)
          if x["fine"] <= hi - EDGE_ZERO_HZ]
    if not pk:
        return None
    top = max(x["h"] for x in pk)
    best = None
    for x in pk:
        if x["h"] < PEAK_RUNS_REL * top or x["phi"] < PEAK_RUNS_PHI:
            continue
        pw = [_band_power(axis, c, x["fine"]) for c in curves]
        if min(pw) <= 0.:
            continue
        r = max(pw) / min(pw)
        if best is None or r > best["ratio"]:
            # 0.45.0: the band compared (as _band_power reads it), and
            # whether a change this large makes the peak's level less sure
            w = max(LEVEL_BAND_HZ, LEVEL_BAND_REL * x["fine"])
            best = {"ratio": float(r), "hz": round(float(x["fine"]), 1),
                    "runs": [label(int(np.argmax(pw))),
                             label(int(np.argmin(pw)))],
                    "band_hz": [round(max(x["fine"] - w, float(axis[0])), 1),
                                round(min(x["fine"] + w, float(axis[-1])), 1)],
                    "unsure": peak_unsure(r)}
    return best


def repeatability(runs, fmin=5.0, fmax=None, ids=None):
    """How well several runs of ONE belt agree. `runs` is [(freqs, psd)].
    Returns the weakest pair: its correlation inside the sweep, whether that
    counts as stable, and the stretch of 10 Hz windows where the two differ
    most (None when no window differs by DIFFER or more). ids: the runs'
    own numbers, for the run numbers given back (else 1, 2, ...)."""
    label = (lambda k: int(ids[k])) if ids else (lambda k: k + 1)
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
    # version 2, rule 7: the level must hold from run to run too. Pearson's
    # match does not see a curve that keeps its shape and changes its size.
    sums = [float(c[band].sum()) for c in curves]
    lv = (1., 1, 1)
    for x in range(len(sums)):
        for y in range(len(sums)):
            if x != y and sums[y] > 0 and sums[x] / sums[y] > lv[0]:
                lv = (sums[x] / sums[y], label(x), label(y))
    if lv[0] <= 1.:
        lv = (1., label(0), label(0))
    out = {"r": r, "stable": r >= STABLE_R, "runs": [label(i), label(j)],
           "differs": None, "level_ratio": float(lv[0]),
           "level_runs": [lv[1], lv[2]],
           "level_stable": bool(lv[0] < LEVEL_RUNS)}
    pr = _peak_ratio(axis, curves, fmin, hi, label)
    if pr is not None:
        out["peak_ratio"] = pr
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
                        label(i) if p > q else label(j))
            k = e + 1
        if best is not None:
            out["differs"] = {"from_hz": best[2], "to_hz": best[3],
                              "ratio": best[1], "stronger_run": best[4]}
    return out


def _flat_run(runs_a, runs_b, fmin, fmax):
    """(index, belt) of the first run whose curve is flat inside the sweep,
    or None."""
    hi = min(float(fmax) if fmax else AXIS_TOP_HZ, AXIS_TOP_HZ)
    axis = _axis()
    band = (axis >= fmin) & (axis <= hi)
    for name, runs in (("A", runs_a), ("B", runs_b)):
        for k, (f, p) in enumerate(runs):
            ff, pp = _cut(f, p)
            if len(ff) < 3:
                return k, name
            c = np.interp(axis, ff, pp)[band]
            if not np.all(np.isfinite(c)) or c.max() <= 0 or c.std() == 0:
                return k, name
    return None


def _mean(runs):
    f0 = np.asarray(runs[0][0], float)
    return f0, np.mean([np.asarray(runs[0][1], float)] +
                       [np.interp(f0, np.asarray(f, float), np.asarray(p, float))
                        for f, p in runs[1:]], axis=0)


NAME_WEIGHT = 0.3         # a pair counting less is not named as the largest gap
# 0.44.1, words only: a pair whose two peaks the peak finder would see (each
# at least PEAK_REL of its belt's tallest, and standing out by about
# PEAK_PROMINENCE of its height) is a "measured" gap, counted or not
MEASURED_REL = PEAK_REL
MEASURED_PHI = 0.25
SIGNAL_OVER = 2.0         # a resonance rises this far over the sweep's median
NO_PEAK_TEXT = ("Neither belt's curve shows a resonance, only noise: the "
                "sensor did not feel the sweep. There is nothing to rate; "
                "check that the sensor is the one on the toolhead and fixed "
                "firmly, and run the test again.")
FLAT_TEXT = ("Run %d of belt %s is flat: a dead or disconnected sensor, or no "
             "motion. There is nothing to rate; check the sensor and run the "
             "test again.")


def _join_runs(runs_a, runs_b, ids_a=None, ids_b=None, dropped=None):
    """0.44.1 (BELT-03): which runs of the two belts belong together.
    ids_a, ids_b: each recording's own repeat number (from runs.py); without
    them the runs are numbered in the order given (as before). Runs pair by
    number; a number found twice on one belt is not used at all (which of
    the two belongs to the other belt's run cannot be told); a run without
    a partner is left out. dropped: {"A"/"B": {number: why}} for recordings
    the caller left out (so the note says left out and why, not missing).
    Returns (runs_a, runs_b, numbers, note or None), the runs in number
    order."""
    dropped = dropped or {}
    given = ids_a is not None and ids_b is not None
    if not given:
        ids_a = list(range(1, len(runs_a) + 1))
        ids_b = list(range(1, len(runs_b) + 1))
    ids_a, ids_b = [int(k) for k in ids_a], [int(k) for k in ids_b]
    if len(ids_a) != len(runs_a) or len(ids_b) != len(runs_b):
        raise ValueError("one repeat number per run is needed")
    dup = {name: sorted(set(k for k in ids if ids.count(k) > 1))
           for name, ids in (("A", ids_a), ("B", ids_b))}
    ok_a = [k for k in ids_a if k not in dup["A"]]
    ok_b = [k for k in ids_b if k not in dup["B"]]
    both = sorted(set(ok_a) & set(ok_b))
    said = []
    for name, ids in (("A", dup["A"]), ("B", dup["B"])):
        for k in ids:
            said.append("belt %s has more than one recording marked run %d, "
                        "so none of them was used" % (name, k))
    plural = lambda ks: ("run%s %s" % ("s" if len(ks) > 1 else "",
                                       ", ".join(str(k) for k in ks)))
    for name, mine, theirs, other in (("A", ok_a, ids_b, "B"),
                                      ("B", ok_b, ids_a, "A")):
        extra = sorted(k for k in mine if k not in both)
        if not extra:
            continue
        txt = ("%s of belt %s had no partner run of the other belt and %s "
               "left out" % (plural(extra), name,
                             "were" if len(extra) > 1 else "was"))
        gone = dropped.get(other) or {}
        missing = [k for k in extra if k not in theirs and k not in gone]
        why = []
        if given and missing:
            why.append("%s of belt %s %s missing" % (
                plural(missing), other, "are" if len(missing) > 1 else "is"))
        for k in extra:
            if k in gone and k not in theirs:
                why.append("run %d of belt %s was left out: %s"
                           % (k, other, gone[k]))
        if why:
            txt += " (%s)" % "; ".join(why)
        said.append(txt)
    at_a = {k: i for i, k in enumerate(ids_a) if k in both}
    at_b = {k: i for i, k in enumerate(ids_b) if k in both}
    return ([runs_a[at_a[k]] for k in both], [runs_b[at_b[k]] for k in both],
            both, "; ".join(said) if said else None)


INCOMPLETE = "No complete pair"


def incomplete(run_a, run_b, fmin, fmax, text):
    """0.44.1: a belt result that is shown and not rated, because its runs
    cannot be compared like for like (no run of one belt has a partner run
    of the other, or the belts were swept differently). run_a, run_b:
    (freqs, psd) of a recording of each belt, for the curves on the page.
    Verdict INCOMPLETE, rated False, no score and no old score."""
    out = compare(run_a[0], run_a[1], run_b[1], fmin=fmin, fmax=fmax,
                  freqs_b=run_b[0])
    out.update(verdict=INCOMPLETE, health=None, arithmetic=None, repeats=0,
               rated=False, notes=[], pairs=[], unpaired_a=[],
               unpaired_b=[], imbalance=[])
    out.pop("without_level", None)
    if isinstance(out.get("level"), dict):
        out["level"].pop("text", None)
    out["rating"] = unrated(INCOMPLETE, text)
    return out


def combine(runs_a, runs_b, fmin=5.0, fmax=None, ids_a=None, ids_b=None,
            dropped=None):
    """The belt result from one or more runs of each belt, [(freqs, psd)]
    in the order they were recorded.

    Each pair of runs is compared by itself, and each belt's runs are
    checked against each other: their curves must match in shape
    (STABLE_R) and the belt's level must not change between its runs
    (LEVEL_RUNS). Where they agree the rating comes from the belts' mean
    curves. Where they do not, no rating is given (verdict "Runs disagree",
    health None): the response itself changes from run to run, so one
    run's score would be chance. A flat run is a failed test ("No usable
    signal"), with one run as with several. A run of one belt without a
    partner run of the other is left out, and a note says so.

    ids_a, ids_b (0.44.1): the recordings' own repeat numbers. Runs are then
    paired by number, not by position (_join_runs); with no complete pair
    there is no rating (verdict INCOMPLETE)."""
    if not runs_a or not runs_b:
        raise ValueError("each belt needs at least one run")
    first_a, first_b = runs_a[0], runs_b[0]
    runs_a, runs_b, ids, left_out = _join_runs(runs_a, runs_b, ids_a, ids_b,
                                               dropped)
    n = len(ids)

    def done(out):
        if left_out:
            out["left_out"] = left_out
            out["notes"] = [left_out] + list(out.get("notes") or [])
        out["repeat_ids"] = list(ids)
        return out
    if n == 0:
        # no run of one belt has a partner run of the other
        runs = lambda ks: "run%s %s" % ("s" if len(ks) > 1 else "",
                                         ", ".join(str(int(k)) for k in ks))
        return done(incomplete(
            first_a, first_b, fmin, fmax,
            "No rating: no run of belt A has a partner run of belt B (belt A "
            "has %s, belt B %s), so the two belts cannot be compared like for "
            "like. Run the test again." % (runs(sorted(set(ids_a or []))),
                                           runs(sorted(set(ids_b or []))))))
    # a flat run (dead sensor, no motion) is a failed test, not runs that
    # disagree; the same with one run per belt (version 2, rule 9)
    dead = _flat_run(runs_a, runs_b, fmin, fmax)
    if dead is not None:
        k, name = dead
        out = compare(runs_a[k][0], runs_a[k][1], runs_b[k][1], fmin=fmin,
                      fmax=fmax, freqs_b=runs_b[k][0])
        out.update(repeats=n, rated=False)
        out["flat_run"] = ids[k]        # 0.45.0: the run this result is from
        out["notes"] = ["run %d of belt %s is flat: dead or disconnected "
                        "sensor, or no motion" % (ids[k], name)]
        if out["rating"].get("score") is not None \
                or out["rating"].get("verdict") != NO_SIGNAL:
            out["rating"] = unrated(NO_SIGNAL, "")
        out["rating"]["text"] = FLAT_TEXT % (ids[k], name)
        return done(out)
    each = [compare(runs_a[k][0], runs_a[k][1], runs_b[k][1], fmin=fmin,
                    fmax=fmax, freqs_b=runs_b[k][0]) for k in range(n)]
    if n == 1:
        each[0].update(repeats=1, rated=each[0]["rating"].get("verdict")
                       != NO_SIGNAL)
        return done(each[0])
    keep_terms = each[0]["rating"].get("terms")
    ra = repeatability(runs_a, fmin, fmax, ids)
    rb = repeatability(runs_b, fmin, fmax, ids)
    shape_ok = bool(ra["stable"] and rb["stable"])
    level_ok = bool(ra["level_stable"] and rb["level_stable"])
    stable = shape_ok and level_ok
    if stable:
        (fa, pa), (fb, pb) = _mean(runs_a), _mean(runs_b)
        out = compare(fa, pa, pb, fmin=fmin, fmax=fmax, freqs_b=fb)
    else:
        out = each[0]
    hi = out["range"][1]
    axis = _axis()
    band = (axis >= fmin) & (axis <= hi)
    out["repeats"] = n
    out["repeat_scores"] = [{"run": ids[k], "health": e["health"],
                             "verdict": e["verdict"],
                             "similarity": e["similarity"],
                             "arithmetic": arithmetic_text(e),
                             "score": e["rating"].get("score"),
                             "rating_verdict": e["rating"].get("verdict")}
                            for k, e in enumerate(each)]
    out["runs"] = {"a": [_curve(axis, f, p)[band] for f, p in runs_a],
                   "b": [_curve(axis, f, p)[band] for f, p in runs_b]}
    out["stability"] = {"stable": stable, "a": ra, "b": rb,
                        "threshold": STABLE_R, "level_limit": LEVEL_RUNS,
                        "shape_stable": shape_ok, "level_stable": level_ok}
    out["rated"] = stable and out["rating"].get("verdict") != NO_SIGNAL
    notes = list(out.get("notes") or [])
    ratings = [e["rating"].get("score") for e in each]
    if not stable:
        first, said = [], []
        for name, rep in (("A", ra), ("B", rb)):
            if not rep["stable"]:
                d = rep["differs"]
                first.append(
                    "the %d runs of belt %s disagree (their curves match "
                    "%.0f %%, at least %.0f %% is expected)%s. Something "
                    "responds differently from one run to the next: look for "
                    "a loose part or play on the toolhead, the sensor's mount "
                    "or the gantry"
                    % (n, name, 100. * max(0., rep["r"]), 100. * STABLE_R,
                       ": from %.0f to %.0f Hz run %d has %.1fx the power of "
                       "the other" % (d["from_hz"], d["to_hz"],
                                      d["stronger_run"], d["ratio"])
                       if d else ""))
            if not rep["level_stable"]:
                txt = ("belt %s responded %.1fx as strongly in run %d as in "
                       "run %d (under %gx is expected)" % (
                           name, rep["level_ratio"], rep["level_runs"][0],
                           rep["level_runs"][1], LEVEL_RUNS))
                said.append(txt)
                first.append(
                    "the level of %s. The response itself changed between "
                    "the runs: look for a loose part or play, a sensor that "
                    "moved, or something that changed between the runs"
                    % txt)
        if all(v is not None for v in ratings):
            first.append("no rating is given: run by run this test rated %s"
                         % ", ".join("%d" % v for v in ratings))
        # the notes of run 1 alone would read as findings; they are not
        notes = first
        out.update(verdict=UNSTABLE, health=None, arithmetic=None)
        out.pop("without_level", None)
        if said and shape_ok:
            text = ("No rating: the level changed from run to run (%s), so "
                    "one run's rating would be chance. Look for a loose part "
                    "or play on the toolhead, the sensor's mount or the "
                    "gantry, then run the test again." % "; ".join(said))
        else:
            text = ("No rating: the runs of one belt disagree with each "
                    "other%s, so the response changes from run to run and "
                    "one run's rating would be chance. Look for a loose part "
                    "or play on the toolhead, the sensor's mount or the "
                    "gantry, then run the test again." % (
                        " (and the level changed: %s)" % "; ".join(said)
                        if said else ""))
        rat = unrated(UNSTABLE, text,
                      [dict(t, effect=0.0) for t in (keep_terms or [])])
        set_repeatability(rat, ra, rb, n)
        out["rating"] = rat
    else:
        set_repeatability(out["rating"], ra, rb, n)
        # version 2: borderline by the runs' own ratings, not the old score
        got = [v for v in ratings if v is not None]
        out["borderline"] = bool(len(got) > 1
                                 and max(got) - min(got) > SPREAD_POINTS)
        if out["borderline"]:
            notes.insert(0, "the runs agree, yet rated %s one by one: read "
                         "the rating as borderline"
                         % " and ".join("%d" % v for v in got))
    out["notes"] = notes
    return done(out)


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
             "score": (r.get("rating") or {}).get("score"),
             "rating_verdict": (r.get("rating") or {}).get("verdict"),
             "similarity": r.get("similarity"),
             "rated": r.get("rated", True)} for c, r in by_chip.items()]
    # 0.44.0: the sensors are set side by side by the rating where every
    # one has it (v, h: the verdict and number that are shown)
    new = all(x.get("rating_verdict") for x in rows)
    for x in rows:
        x["v"] = x["rating_verdict"] if new else x["verdict"]
        x["h"] = x["score"] if new else x["health"]
    rated = [x for x in rows if x["rated"] and x["h"] is not None]
    out = {"rows": rows, "agree": None, "note": None}
    different = any(r.get("different_sweeps") for r in by_chip.values())
    if different:
        out["different_sweeps"] = True
    # version 2, rule 10: a sensor with no usable signal is said to be that,
    # never one whose runs disagree
    # 0.44.1: a sensor whose runs do not pair (no complete pair) says
    # nothing about the belts either; said as that, not as runs that
    # disagree
    lacking = [x["chip"] for x in rows if x.get("rating_verdict") == INCOMPLETE
               or x["verdict"] == INCOMPLETE]
    if lacking:
        out["agree"] = False if rated else None
        out["no_pair"] = lacking
        out["note"] = ("%s had no complete pair of runs (a recording of one "
                       "belt is missing or was left out), so %s" % (
                           " and ".join(lacking),
                           "the rating comes from the other sensor alone"
                           if rated else "there is nothing to rate; run the "
                           "test again"))
        return out
    dead = [x["chip"] for x in rows
            if x.get("rating_verdict") == NO_SIGNAL
            or x["verdict"] == "Mechanical issue detected"]
    if dead:
        out["agree"] = False if rated else None
        out["no_signal"] = dead
        out["note"] = (
            "%s gave no usable signal (a flat reading: a dead or "
            "disconnected sensor, or it did not feel the motion), so %s"
            % (" and ".join(dead),
               "the rating comes from the other sensor alone; check that "
               "sensor and its wiring" if rated else
               "there is nothing to rate; check the sensor and its wiring"
               if len(dead) == len(rows) else
               "it says nothing about the belts; check that sensor and its "
               "wiring"))
        return out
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
    names = set(x["v"] for x in rated)
    spread = max(x["h"] for x in rated) - min(x["h"] for x in rated)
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
                "%s says %s" % (x["chip"], x["v"]) for x in rated)))
    else:
        out["note"] = ("the sensors give different ratings for the same "
                       "motion (%.0f points apart). Each sensor colours the "
                       "curve through where and how it is mounted; neither is "
                       "the true one. Read the result as borderline: %s"
                       % (spread, ", ".join("%s says %s" % (
                           x["chip"], x["v"]) for x in rated)))
    return out


# -- the rating of a result stored by an earlier version (0.44.0) -------------------
# Every version stored the two curves, the peak pairs and the lone peaks. From
# those the rating is worked out when such a result is shown, in memory only:
# the file is not rewritten. What the stored result lacks is said in the text.
def _knot_step(f, p):
    """The spacing of the measured points behind a stored curve. Since 0.22.0
    the curves are stored on a finer axis, laid through the measured points
    in straight lines: the bends tell where those points were."""
    df = float(np.median(np.diff(f)))
    if len(p) < 8:
        return df
    d2 = np.abs(np.diff(p, 2))
    k = np.nonzero(d2 > 1e-9 * float(np.max(np.abs(p))))[0]
    if len(k) < 4 or len(k) > 0.6 * len(d2):
        return df
    return max(df, float(np.median(np.diff(f[k + 1]))))


def _fine_stored(f, p, hz, step):
    """_fine() on a stored curve: the top of the parabola through the peak's
    point and the measured points beside it."""
    if hz - step < f[0] or hz + step > f[-1]:
        return float(hz)
    y0, y1, y2 = [float(np.interp(x, f, p)) for x in (hz - step, hz, hz + step)]
    if min(y0, y1, y2) <= 0. or y1 < y0 or y1 < y2:
        return float(hz)
    l0, l1, l2 = math.log(y0), math.log(y1), math.log(y2)
    bend = l0 - 2. * l1 + l2
    if bend >= 0.:
        return float(hz)
    return float(hz + max(-.5, min(.5, .5 * (l0 - l2) / bend)) * step)


OLD_METHOD_NOTE = ("This run's stored curves were made the older way; "
                   "MOTIONCAL_ANALYZE RUN=%s gives the new rating.")


def stored_rating(r):
    """The rating of a stored belt result, or None when it cannot be worked
    out (no curves). A result that has one keeps it."""
    if not isinstance(r, dict):
        return None
    if isinstance(r.get("rating"), dict):
        return r["rating"]
    if not r.get("scoring"):
        # before 0.22.0 the curves themselves were made another way: a
        # rating of those curves can contradict the recording (one of the
        # owner's runs: 34 against 88 re-analysed). No headline is better
        # than a wrong one; add_stored_ratings() leaves a note instead.
        return None
    lacks = []
    try:
        if r.get("verdict") == UNSTABLE:
            out = unrated(UNSTABLE, "No rating: the runs of one belt disagree "
                          "with each other, so one run's rating would be "
                          "chance.")
        else:
            f = np.asarray(r.get("freqs"), float)
            a = np.asarray(r.get("psd_a"), float)
            b = np.asarray(r.get("psd_b"), float)
            if f.ndim != 1 or len(f) < 8 or a.shape != f.shape \
                    or b.shape != f.shape or np.any(np.diff(f) <= 0):
                return None
            if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))) \
                    or a.max() <= 0 or b.max() <= 0 or a.std() == 0 \
                    or b.std() == 0:
                out = unrated(NO_SIGNAL, "One curve is flat: a dead or "
                              "disconnected sensor, or no motion. There is "
                              "nothing to rate.")
            else:
                highest = float(max(a.max(), b.max()))
                step = _knot_step(f, a)
                rows, refined = [], False
                for n, q in enumerate(r.get("pairs") or []):
                    if not isinstance(q, dict) or q.get("a_hz") is None \
                            or q.get("b_hz") is None:
                        continue
                    ah, bh = float(q["a_hz"]), float(q["b_hz"])
                    row = {"label": str(n + 1), "a_hz": ah, "b_hz": bh,
                           "a_psd": float(np.interp(ah, f, a)),
                           "b_psd": float(np.interp(bh, f, b))}
                    if q.get("a_fine_hz") is not None \
                            and q.get("b_fine_hz") is not None:
                        row["a_fine_hz"] = float(q["a_fine_hz"])
                        row["b_fine_hz"] = float(q["b_fine_hz"])
                    else:
                        refined = True
                        row["a_fine_hz"] = _fine_stored(f, a, ah, step)
                        row["b_fine_hz"] = _fine_stored(f, b, bh, step)
                    rows.append(row)
                if refined:
                    lacks.append("the finer peak reading was not stored and "
                                 "was read again from the stored curves")
                lone = []
                for belt, c, key in (("A", a, "unpaired_a"),
                                     ("B", b, "unpaired_b")):
                    for u in r.get(key) or []:
                        hz = float(u[0] if isinstance(u, (list, tuple))
                                   else u.get("hz"))
                        h = float(np.interp(hz, f, c))
                        lone.append({"belt": belt, "hz": hz,
                                     "fine_hz": _fine_stored(f, c, hz, step),
                                     "height": h, "rel": h / highest})
                if max(float(c.max()) / max(float(np.median(c)), 1e-300)
                       for c in (a, b)) < SIGNAL_OVER:
                    out = unrated(NO_SIGNAL, NO_PEAK_TEXT)
                else:
                    out = rating(f, a, b, np.ones(len(f), bool),
                                 similarity(a, b), rows, lone)
                st = r.get("stability")
                if isinstance(st, dict) and isinstance(st.get("a"), dict) \
                        and isinstance(st.get("b"), dict):
                    set_repeatability(out, st["a"], st["b"],
                                      int(r.get("repeats") or 2))
                elif (r.get("repeats") or 1) > 1:
                    lacks.append("the run-to-run agreement was not stored")
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        return None
    # version 2, rule 12: the plain sentence only; "from_stored" says where
    # the rating comes from, and "stored_lacks" what was read again
    out["from_stored"] = True
    out["stored_lacks"] = lacks
    # 0.44.1: which MotionCal worked it out (by rating rules "version");
    # the run's own analysis_version says which one analysed it
    out["computed_by"] = _plugin_version()
    return out


def _plugin_version():
    try:
        from .. import __version__
        return str(__version__)
    except Exception:
        return None


def main_pair(b):
    """0.44.1: the main peak pair of a belt result, one rule for the trend
    chart and the tips. From the rating's own pairs where the result has
    them (rating.pairs: the pair standing tallest on both belts, by the
    smaller of its two heights), else from the stored peak pairs (the pair
    whose smaller power of the two belts is the largest; a result that
    stored no heights: its lowest pair). Ties go to the lower frequency.

    Returns {"a_hz", "b_hz", "gap_hz" (B - A, the finer reading where there
    is one), "hz" (the pair's middle), "source": "rating" | "pairs",
    "others": [the middle frequency of every pair of the same source]} or
    None."""
    if not isinstance(b, dict):
        return None
    num = lambda v: float(v) if isinstance(v, (int, float)) \
        and not isinstance(v, bool) and v == v else None
    rt = b.get("rating")
    rows = []
    if isinstance(rt, dict) and isinstance(rt.get("pairs"), list):
        for p in rt["pairs"]:
            if not isinstance(p, dict):
                continue
            a, c = num(p.get("a_hz")), num(p.get("b_hz"))
            if a is None or c is None:
                continue
            ar, br = num(p.get("a_rel")), num(p.get("b_rel"))
            g = num(p.get("gap_hz"))
            rows.append((min(ar, br) if ar is not None and br is not None
                         else None, a, c, c - a if g is None else g))
        source = "rating"
    if not rows:
        source = "pairs"
        for p in b.get("pairs") or []:
            if not isinstance(p, dict):
                continue
            a, c = num(p.get("a_hz")), num(p.get("b_hz"))
            fa, fb = num(p.get("a_fine_hz")), num(p.get("b_fine_hz"))
            pa, pb = num(p.get("a_psd")), num(p.get("b_psd"))
            if fa is not None and fb is not None:
                g = fb - fa
            else:
                g = num(p.get("diff_hz"))
                if g is None and a is not None and c is not None:
                    g = c - a
            if g is None:
                continue
            # (a very old or odd result may store a gap without the peaks'
            # frequencies: its gap still counts, its place is unknown)
            rows.append((min(pa, pb) if pa is not None and pb is not None
                         else None, a, c, g))
    if not rows:
        return None
    mid = lambda r: None if r[1] is None or r[2] is None \
        else 0.5 * (r[1] + r[2])
    order = lambda r: mid(r) if mid(r) is not None else float("inf")
    sized = [r for r in rows if r[0] is not None]
    best = max(sized, key=lambda r: (r[0], -order(r))) if sized \
        else min(rows, key=order)      # (min keeps the first of equals)
    return {"a_hz": best[1], "b_hz": best[2], "gap_hz": best[3],
            "hz": mid(best), "source": source,
            "others": [mid(r) for r in rows if mid(r) is not None]}


def add_stored_ratings(results):
    """Give every belt result of `results` (a run's results, as read from
    its file) its rating, in place and in memory only. Also the earlier run
    a comparison carries ("previous")."""
    if not isinstance(results, dict):
        return results
    sets = [results.get("belts")]
    prev = results.get("previous")
    if isinstance(prev, dict) and isinstance(prev.get("belts"), dict):
        sets.append(prev["belts"].get("data"))
    for bs in sets:
        if not isinstance(bs, dict):
            continue
        for chip, b in bs.items():
            if isinstance(b, dict) and "rating" not in b:
                rt = stored_rating(b)
                if rt is not None:
                    b["rating"] = rt
                elif not b.get("scoring"):
                    b["rating_note"] = OLD_METHOD_NOTE % (
                        results.get("run_id") or "<id>"
                        if bs is results.get("belts") else
                        (prev["belts"].get("run_id") or "<id>"))
    rows = (results.get("belts_sensors") or {}).get("rows") \
        if isinstance(results.get("belts_sensors"), dict) else None
    for x in rows or []:
        b = (results.get("belts") or {}).get(x.get("chip")) \
            if isinstance(x, dict) else None
        if isinstance(b, dict) and isinstance(b.get("rating"), dict) \
                and "score" not in x:
            x["score"] = b["rating"].get("score")
            x["rating_verdict"] = b["rating"].get("verdict")
    return results
