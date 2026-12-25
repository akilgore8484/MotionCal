"""Vibrations profile (docs/behaviour-spec.md, B4).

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
* the pass-to-pass scatter, after a steady difference between the out and the
  back pass has been taken out per measured direction (travel_ratio);
* peaks of each MEASURED direction's own energy-against-speed curve (not of
  the average over all angles, most of which are computed). Nothing is
  smoothed. A speed is a peak when it lies inside the tested range, stands at
  least RATIO times above the level around it (the speeds beside it up to the
  next higher one, or the nearest three on a curve that rises anyway), stands
  clear of the scatter, and shows in every pass (see speed_peaks);
* one yardstick for what the card advises (speed_advice): the quiet level of
  the WORST measured direction, which is its lowest value + 30 % of its span,
  the span taken without the peaks (quiet_level). A peak above the quiet
  level is a speed to avoid: it names its direction, the motor that turns
  there and the motor speed, and the toolhead speed at which the same motor
  speed is reached in the other principal directions. A peak at or under the
  quiet level is a small peak inside the quiet level, not a speed to avoid;
* "still rising": a curve that is highest at an end of the tested range and
  still climbing there is not a speed to avoid; it is reported on its own;
* quiet speed ranges: stretches of at least two tested speeds at or under the
  quiet level. A range never holds, begins or ends on a speed to avoid, a
  neighbour as high as one within the scatter, a speed not clear in every
  pass, a rising end, or a speed that has a third or more of its energy above
  the counted frequency range and is over the quiet level once that part is
  counted too (speed_ranges). When that last rule alone leaves no range, the
  stretches that are quiet up to the end of the counted frequency range are
  given apart (speed_ranges_counted), with a remark about the part above it;
* good angle ranges: the 30 % rule on the surface, so angles other than the
  measured ones are computed, not measured. Ranges wrap around 0 degrees;
* per motor, the strongest line of its direction's mean spectrum that falls
  away on both sides inside the range. The spectrum uses a window as long as
  the constant-speed parts allow, with no averaging over frequency. A line
  wide enough to measure (RESOLVED_BINS bins of its own) is a resonance: its
  damping comes from its width at half power, with the window's own width
  removed. A narrower one is a tone, most often the one the motor makes at a
  single speed: no damping is given, and the speed is named;
* symmetry: how alike the two motor profiles are, 0..100 %;
* a warning when more than half of the energy lies above the selected range.

All thresholds here are MotionCal's own choice (development notes 0.41.0, VIB and
VIB2.md have the numbers they were chosen from).
"""

import math

import numpy as np

from ..kinematics import is_corexy

QUIET = 0.30
DEFAULT_RANGE_HZ = 1000.0

# Speeds to avoid (MotionCal's own choice)
RATIO = 1.5           # a peak is at least this many times the level around it
CLEAR = 4.0           # ... and 1 + CLEAR x the typical pass-to-pass difference
PASS_SHARE = 0.5      # each single pass shows at least this share of the margin
SCATTER_ASSUMED = 0.15  # used when no speed has two passes to compare
FOOT_SPEEDS = 3       # the level just beside a peak: its nearest three speeds
CLEAR_NEAR = 5.0      # ... which must be cleared by this many times the scatter
FRONT = 2.0           # a steep front: this many times the three speeds beside it
TRAVEL_MIN_SPEEDS = 8   # speeds with two passes needed for the out/back ratio
TRAVEL_SHARE = 0.75   # ... and the share of them that must differ the same way
EDGE_SPEEDS = 4       # "the top of the range" is the highest of the last four
LOW_QUARTILE = 25.    # "the low level before it", for a curve still rising
RISE_CLEAR = 2.0      # the second half climbs by 1 + RISE_CLEAR x the scatter
RISE_LAST = 1.0       # ... and the last third by 1 + RISE_LAST x the scatter
ABOVE_RANGE = 1. / 3.   # share of a speed's energy above the counted range
RULES = 2             # 1: 0.41.0 as first built; 2: after its review

# Motor resonance (MotionCal's own choice)
MOTOR_WINDOW = 1024   # samples aimed for; longer when every pass allows
MOTOR_WINDOW_MAX = 4096
MOTOR_WINDOW_MIN = 64
RESOLVED_BINS = 2.0   # a peak under two bins wide is too narrow to measure
PRINCIPAL = (0., 45., 90., 135.)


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


def ranges(xs, vals, wrap=None, skip=()):
    """Quiet stretches: vals <= min + QUIET * span, at least two samples.
    wrap: period (e.g. 360) to join a stretch that crosses the end.
    skip: values of xs that can never be part of a stretch (speeds to
    avoid); a stretch ends before one and a new one may start after it."""
    v = np.asarray(vals, float)
    if not len(v):
        return []
    lo, hi = v.min(), v.max()
    if hi <= lo:
        return []
    quiet = v <= lo + QUIET * (hi - lo)
    for i, x in enumerate(xs):
        if any(abs(float(x) - float(s)) < 1e-6 for s in skip):
            quiet[i] = False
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


# -- speeds to avoid ----------------------------------------------------------------------
def pass_scatter(per_pass):
    """The typical difference between repeated passes at one speed: the
    median, over every speed and direction that has two passes or more, of
    (highest - lowest) / mean. A fraction (0.10 = 10 %), or None when no
    speed was measured twice.
    per_pass: iterable of lists of pass energies (one list per point)."""
    r = []
    for p in per_pass:
        p = [float(x) for x in p]
        if len(p) >= 2:
            m = sum(p) / len(p)
            if m > 0:
                r.append((max(p) - min(p)) / m)
    return float(np.median(r)) if r else None


def travel_ratio(passes):
    """The steady difference between the two directions of travel on ONE
    measured direction. Each speed is run out and back, so the passes at a
    speed alternate: out, back (, out, ...). Returns the median, over the
    speeds with two passes or more, of (mean of the back passes) / (mean of
    the out passes) when the difference is steady: the back pass lies on
    the same side of the out pass at TRAVEL_SHARE (three quarters) or more
    of those speeds. None otherwise (the passes differ now one way, now the
    other: that is scatter), and None with fewer than TRAVEL_MIN_SPEEDS
    such speeds (too few to tell a steady difference from chance).
    passes: per speed, the energies of its passes in the order they ran."""
    r = []
    for p in passes:
        out = [float(x) for x in p[0::2]]
        back = [float(x) for x in p[1::2]]
        if out and back and min(out) > 0 and min(back) > 0:
            r.append((sum(back) / len(back)) / (sum(out) / len(out)))
    if len(r) < TRAVEL_MIN_SPEEDS:
        return None
    same = max(sum(1 for x in r if x > 1.), sum(1 for x in r if x < 1.))
    if same < TRAVEL_SHARE * len(r):
        return None
    return float(np.median(r))


def level_passes(p, ratio):
    """The passes at one speed with the steady out/back difference taken
    out: out passes x sqrt(ratio), back passes / sqrt(ratio), so that a
    pair differing by exactly `ratio` comes out equal. A single pass is left
    as it is (which way it ran is not known)."""
    p = [float(x) for x in p]
    if not ratio or ratio <= 0 or len(p) < 2:
        return p
    g = math.sqrt(ratio)
    return [x * g if k % 2 == 0 else x / g for k, x in enumerate(p)]


def _side(y, i, step):
    """Indices between point i and the next higher point on one side (or
    the end of the tested range), nearest first."""
    out = []
    j = i + step
    while 0 <= j < len(y) and y[j] <= y[i]:
        out.append(j)
        j += step
    return out


def _stretch(y, i, floor):
    """The speeds around point i that are as high as it within the scatter
    (at least `floor`), without passing a speed higher than i itself:
    (first index, last index)."""
    a = b = i
    while a > 0 and floor <= y[a - 1] <= y[i]:
        a -= 1
    while b < len(y) - 1 and floor <= y[b + 1] <= y[i]:
        b += 1
    return a, b


def _foot(y, side, own):
    """The level on one side of a peak: (level of the whole side, level of
    the nearest speeds or None, how many speeds the first rests on).
    side: the indices on that side, nearest first, up to the next higher
      speed (or the end of the range);
    own: how many of them, at the near end, belong to the peak's own
      stretch (as high as the peak within the scatter).
    The first is the middle value (median) of the speeds beyond the
    stretch. When a stretch ends with fewer than FOOT_SPEEDS (three) speeds
    beyond it, its outermost speeds make up the three: the one speed at
    which a stretch happens to end must not decide alone (it is low by the
    way it was picked).
    The second, for a peak with no stretch on that side: the median of the
    nearest three speeds when that is lower. The nearest three follow a
    curve that rises or falls anyway, where the median of the whole side
    is dragged upward.
    The single lowest speed is never used: it sits below the typical level
    by chance. (None, None, 0) when no speed lies beyond the stretch."""
    beyond = [y[k] for k in side[own:]]
    if not beyond:
        return None, None, 0
    if own and len(beyond) < FOOT_SPEEDS:
        fill = [y[k] for k in side[:own]][::-1][:FOOT_SPEEDS - len(beyond)]
        return float(np.median(beyond + fill)), None, FOOT_SPEEDS
    whole = float(np.median(beyond))
    near = float(np.median(beyond[:FOOT_SPEEDS]))
    return whole, (near if not own and near < whole else None), len(beyond)


def _climb(y):
    """How much a straight line through these points (in the order given)
    rises from the first to the last, as a factor: the median of the slopes
    between every two of them (on a log scale), so one odd point does not
    decide it."""
    v = [math.log(x) for x in y if x > 0]
    if len(v) < 3 or len(v) != len(y):
        return 1.
    sl = [(v[b] - v[a]) / (b - a) for a in range(len(v))
          for b in range(a + 1, len(v))]
    return math.exp(float(np.median(sl)) * (len(v) - 1))


def speed_peaks(speeds, passes, scatter, ratio=None):
    """Peaks of ONE measured direction's energy-against-speed curve.

    speeds: the speeds measured on this direction, rising.
    passes: per speed, the energies of its passes (one or more), in the
            order they ran.
    scatter: pass_scatter() of the whole recording (a fraction) or None.
    ratio: travel_ratio() of this direction or None; single passes are
           judged with it taken out (level_passes).

    The curve is the mean over the passes at each speed; nothing is
    smoothed. A speed is a peak when all of this holds:

    1. it lies inside the tested range and is higher than its neighbours;
    2. it stands at least R times above the level around it, with
       R = max(RATIO, 1 + CLEAR x scatter). The first term asks that the
       peak matters, the second that it is clear of the scatter (with a
       single pass at that speed the second term is taken sqrt(2) larger).
       "The level around it" is taken on each side from the speeds between
       the peak and the next higher speed or the end of the range (_foot:
       their median; or the median of the nearest three, so that a bump on
       a curve that rises anyway is measured against the speeds just beside
       it). Where three speeds or fewer decide, the scatter term is
       1 + CLEAR_NEAR x scatter. The HIGHER of the two sides is the level
       that the ratio is given to.
       Next to an end of the range there is only one speed on that side;
       there the drop only has to be clear of the scatter (1 + CLEAR x
       scatter; sqrt(2) larger when that speed has a single pass). Being
       clear of the scatter is also enough on the upper side after a steep front:
       a peak at least FRONT times (and 1 + CLEAR_NEAR x scatter) above the
       nearest three speeds before it, followed by a slow fall;
    3. every pass at that speed shows it: each pass on its own (with the
       steady out/back difference taken out) reaches, against each side,
       1 + PASS_SHARE x (the margin asked of that side - 1) times its level
       (1.25 times where the margin is 1.5), so a disturbance in one pass
       does not count. Such a speed is returned in "one_pass" (not clear in
       every pass) instead.

    Each peak carries "from" and "to": the neighbouring speeds that are as
    high as the peak within the scatter (at least peak / (1 + CLEAR x
    scatter)) belong to the same rough stretch.

    "Still rising at the top": the highest of the last EDGE_SPEEDS speeds
    is not a peak, stands R times above the low level before it (the lower
    quartile of the speeds since the last higher one) in every pass (rule
    3), nothing after it comes down clearly, AND the curve is still
    climbing at the end: a straight line (_climb) through the second half of
    the tested speeds rises by 1 + RISE_CLEAR x scatter and through the last
    third (at least EDGE_SPEEDS speeds each) by 1 + RISE_LAST x scatter, or
    the last speed alone stands clear (1 + CLEAR x scatter) of the three
    before it, in every pass. A level stretch reached earlier is
    not "rising". The same, mirrored, at the bottom end.

    Returns {"peaks": [...], "one_pass": [...], "top": {...} or None,
    "bottom": {...} or None}.
    """
    s = [float(v) for v in speeds]
    y = [float(np.mean(p)) for p in passes]
    lev = [level_passes(p, ratio) for p in passes]
    n = len(y)
    d = SCATTER_ASSUMED if scatter is None else float(scatter)
    out = {"peaks": [], "one_pass": [], "top": None, "bottom": None}
    if n < 3:
        return out

    def few(i):                      # sqrt(2) with a single pass there
        return math.sqrt(2. / max(1, min(2, len(passes[i]))))

    def clear(i):
        return 1. + CLEAR * d * few(i)

    def near_clear(i):
        return 1. + CLEAR_NEAR * d * few(i)

    def stretch(i):
        return _stretch(y, i, y[i] / clear(i))

    listed = set()
    for i in range(1, n - 1):
        if not (y[i] > y[i - 1] and y[i] >= y[i + 1]):
            continue
        a, b = stretch(i)
        need = max(RATIO, clear(i))
        few_there = max(need, near_clear(i))        # three speeds or fewer
        lower, upper = _side(y, i, -1), _side(y, i, +1)
        sides = []                      # (level, margin asked of it)
        for side, own, at_end in ((lower, i - a, i == 1),
                                  (upper, b - i, i == n - 2)):
            whole, near, count = _foot(y, side, own)
            if whole is None or whole <= 0:
                break
            if at_end:
                # one speed only: the scatter of that speed counts too
                edge = max(clear(i), clear(side[0]))
                if y[i] < edge * whole:
                    break
                sides.append((whole, edge))
            elif y[i] >= (need if count > FOOT_SPEEDS else few_there) * whole:
                sides.append((whole, need))
            elif near is not None and y[i] >= few_there * near:
                sides.append((near, need))
            elif side is upper and sides and y[i] >= clear(i) * whole:
                # a steep front, then a slow fall
                front = [y[k] for k in lower[i - a:i - a + FOOT_SPEEDS]]
                if len(front) < FOOT_SPEEDS or y[i] < max(
                        FRONT, few_there) * float(np.median(front)):
                    break
                sides.append((whole, clear(i)))
            else:
                break
        if len(sides) < 2:
            continue
        base = max(level for level, _ in sides)
        item = {"speed": s[i], "energy": y[i], "base": base,
                "ratio": y[i] / base, "passes": len(passes[i]),
                "from": s[a], "to": s[b]}
        # rule 3: every pass on its own, against each side
        if any(min(lev[i]) < (1. + PASS_SHARE * (ask - 1.)) * level
               for level, ask in sides):
            out["one_pass"].append(item)
            continue
        listed.add(i)
        out["peaks"].append(item)

    def end(side):
        w = min(EDGE_SPEEDS, max(1, n // 3))
        idx = list(range(n - w, n)) if side > 0 else list(range(0, w))
        m = max(idx, key=lambda j: y[j])
        if m in listed:
            return None
        inner = [y[k] for k in _side(y, m, -side)]
        if not inner:
            return None
        low = float(np.percentile(inner, LOW_QUARTILE))
        need = max(RATIO, clear(m))
        if low <= 0 or y[m] < need * low:
            return None
        if min(lev[m]) < (1. + PASS_SHARE * (need - 1.)) * low:
            return None
        after = y[m + 1:] if side > 0 else y[:m]
        if after and y[m] >= clear(m) * min(after):
            return None             # it came down again before the end
        # still climbing at the end, not a level stretch reached earlier
        def tail(w):
            w = min(n, max(EDGE_SPEEDS, w))
            return y[n - w:] if side > 0 else y[:w][::-1]
        e = n - 1 if side > 0 else 0
        before = y[max(0, n - 4):n - 1] if side > 0 else y[1:4]
        ref = float(np.median(before)) if before else 0.
        jump = (ref > 0 and y[e] >= clear(e) * ref and min(lev[e])
                >= (1. + PASS_SHARE * (clear(e) - 1.)) * ref)
        climbing = (_climb(tail(n // 2)) >= 1. + RISE_CLEAR * d * few(m)
                    and _climb(tail(n // 3)) >= 1. + RISE_LAST * d * few(m))
        if not jump and not climbing:
            return None
        a, b = stretch(m)
        a, b = (a, n - 1) if side > 0 else (0, b)
        return {"speed": s[-1] if side > 0 else s[0], "ratio": y[m] / low,
                "from": s[a], "to": s[b]}

    out["top"], out["bottom"] = end(+1), end(-1)
    return out


def motor_speed_factor(kin, angle_deg, motor):
    """Motor mm per toolhead mm along angle for 'a'/'b' (CoreXY) or 'x'/'y'."""
    th = math.radians(angle_deg)
    c, s = math.cos(th), math.sin(th)
    if is_corexy(kin):
        return abs(c + s) if motor == "a" else abs(c - s)
    return abs(c) if motor == "x" else abs(s)


def motor_angles(kin):
    return {"a": 45.0, "b": 135.0} if is_corexy(kin) else {"x": 0.0, "y": 90.0}


def _motors_at(kin, angle):
    """{motor: mm of motor travel per mm of toolhead travel} for the motors
    that turn on a move along this angle."""
    out = {}
    for m in motor_angles(kin):
        f = motor_speed_factor(kin, angle, m)
        if f > 1e-6:
            out[m] = f
    return out


def _principal(angle):
    a = float(angle) % 180.
    return next((p for p in PRINCIPAL if abs(a - p) < 1e-6), None)


def same_motor_speed(kin, angle, speed, lo, hi):
    """Where else the motor speed of a peak is reached: for a peak at `speed`
    on the principal direction `angle`, the toolhead speed in each other
    principal direction (0, 45, 90, 135 degrees) at which a motor that turns
    at the peak turns just as fast. [{"angles", "speed", "in_range"}], one
    entry per speed; empty for a direction that is not a principal one."""
    if _principal(angle) is None:
        return []
    here = _motors_at(kin, angle)
    by = {}
    for p in PRINCIPAL:
        if abs(p - _principal(angle)) < 1e-6:
            continue
        there = _motors_at(kin, p)
        v = {round(speed * here[m] / there[m], 3) for m in here if m in there}
        if len(v) == 1:
            by.setdefault(v.pop(), []).append(p)
    return [{"angles": a, "speed": float(v),
             "in_range": bool(lo - 1e-6 <= v <= hi + 1e-6)}
            for v, a in sorted(by.items())]


def _measured(angles, measured):
    """Whether every one of these directions is among the measured ones
    (a back-and-forth pass measures a and a + 180)."""
    have = {round(float(m) % 180., 3) for m in measured}
    return all(round(float(a) % 180., 3) in have for a in angles)


def avoid_list(kin, found, lo, hi, step, measured=None, also=None):
    """One short list from the peaks of every measured direction.
    found: {angle: speed_peaks(...)} (its "peaks" are used).

    * Peaks of different directions at the same tested speed become one
      entry.
    * One rough motor speed gives one entry: a peak on another direction
      whose motor turns just as fast as the motor of an entry found on that
      motor's own direction (where it alone turns), within one speed step,
      is noted in that entry ("seen": the same motor speed along X and Y;
      "seen_at": any other direction) and not repeated.
    * The same for the principal directions of an entry found elsewhere
      (a peak along X and its twin on the diagonals).
    measured: the measured directions; with it each "same motor speed"
      note says whether that direction was measured at all.
    also: peaks not listed here ({angle: [peak, ...]}, the small ones) that
      still count as "seen" at a twin speed.
    Sorted by speed."""
    flat = []
    for ang, r in found.items():
        for p in r["peaks"]:
            flat.append(dict(p, angle=float(ang)))
    motor_dirs = set(motor_angles(kin).values())
    flat.sort(key=lambda p: (0 if p["angle"] % 180. in motor_dirs else 1,
                             -p["ratio"]))
    entries = []
    for p in flat:
        here = _motors_at(kin, p["angle"])
        pure = len(here) == 1 and p["angle"] % 180. in motor_dirs
        # the same motor at the same motor speed as an entry found on that
        # motor's own direction
        hit = False
        for e in ([] if pure else entries):
            for m, ms in e["own"].items():
                f = here.get(m)
                if f is None or abs(p["speed"] * f - ms) > step * f * 1.01:
                    continue
                hit = True
                twin = [q for q in e["same_motor_speed"]
                        if _principal(p["angle"]) in q["angles"]]
                for q in twin:
                    q["seen"] = True
                at = {"angle": p["angle"], "speed": p["speed"]}
                if not twin and at not in e["seen_at"]:
                    e["seen_at"].append(at)
        if hit:
            continue
        e = next((e for e in entries
                  if abs(e["speed"] - p["speed"]) < 1e-6
                  and p["angle"] not in [m["angle"] for m in e["members"]]),
                 None)
        if e is not None:
            e["members"].append(p)
            if pure:
                e["own"].update({m: p["speed"] * f for m, f in here.items()})
            continue
        twin = None
        for e in entries:
            for q in e["same_motor_speed"]:
                if (_principal(p["angle"]) in q["angles"]
                        and abs(q["speed"] - p["speed"]) <= step * 1.01):
                    twin = q
        if twin is not None:
            twin["seen"] = True
            continue
        entries.append({"speed": p["speed"], "members": [p], "seen_at": [],
                        "own": ({m: p["speed"] * f for m, f in here.items()}
                                if pure else {}),
                        "same_motor_speed": same_motor_speed(
                            kin, p["angle"], p["speed"], lo, hi)})
    out = []
    for e in sorted(entries, key=lambda e: e["speed"]):
        top = max(e["members"], key=lambda m: m["ratio"])
        mem = sorted(e["members"], key=lambda m: m["angle"])
        # the motors turning there and how fast. Directions that share a
        # tested speed can turn one motor at different speeds (with more
        # directions than the principal ones: X and 15 degrees, say); then
        # no motor speed holds for the whole entry and none is given
        motors = {}
        for m in mem:
            for name, f in _motors_at(kin, m["angle"]).items():
                v = float(m["speed"] * f)
                if abs(motors.setdefault(name, v) - v) >= 0.5:
                    motors = None
                    break
            if motors is None:
                motors = {}
                break
        for q in e["same_motor_speed"]:
            q.setdefault("seen", False)
            for ang, peaks in (also or {}).items():
                if _principal(ang) in q["angles"] and any(
                        abs(x["speed"] - q["speed"]) <= step * 1.01
                        for x in peaks):
                    q["seen"] = True
            if measured is not None:
                q["measured"] = bool(_measured(q["angles"], measured))
        item = {"speed": top["speed"], "energy": top["energy"],
                "ratio": top["ratio"],
                "angles": [m["angle"] for m in mem],
                "motor_speeds": motors,
                "same_motor_speed": e["same_motor_speed"],
                "seen_at": sorted(e["seen_at"],
                                  key=lambda x: (x["angle"], x["speed"])),
                "members": [{"angle": m["angle"], "speed": m["speed"],
                             "energy": m["energy"], "base": m["base"],
                             "ratio": m["ratio"]} for m in mem]}
        if all("from" in m for m in mem):
            item["from"] = float(min(m["from"] for m in mem))
            item["to"] = float(max(m["to"] for m in mem))
        out.append(item)
    return out


# -- the quiet level and the quiet speed ranges --------------------------------------------
def quiet_level(worst, leave_out=(), scatter=None):
    """The level at or under which a tested speed counts as quiet, on the
    worst measured direction's curve: the lowest value + QUIET (30 %) of
    the span of that curve. The span is taken WITHOUT the speeds of the
    peaks (leave_out: their indices), so that one large peak does not
    stretch it until every other speed looks quiet. It is never under
    1 + CLEAR x scatter times the lowest value: speeds that cannot be told
    from the quietest one are quiet too (a level curve is quiet all
    along)."""
    v = np.asarray(worst, float)
    keep = [float(x) for i, x in enumerate(v) if i not in set(leave_out)]
    if not keep:
        keep = [float(x) for x in v]
    lo, hi = min(keep), max(keep)
    d = SCATTER_ASSUMED if scatter is None else float(scatter)
    return float(max(lo + QUIET * (hi - lo), lo * (1. + CLEAR * d)))


def _speeds_text(speeds):
    return _join(_num(v) for v in speeds) + " mm/s"


def speed_ranges(speeds, worst, level, listed=(), aside=()):
    """Quiet speed ranges: stretches of at least two tested speeds at or
    under the quiet level on the worst measured direction.
    listed: indices that belong to a speed to avoid (the peak and the
      neighbours as high as it within the scatter);
    aside: indices kept out for another stated reason (not clear in every
      pass, a rising end, too much of the vibration above the counted
      frequency range).
    Neither can lie in a range or be its first or last speed. A stretch of
    just two tested speeds with a speed to avoid directly on both sides is
    not offered. Returns (ranges, reason): reason is a sentence when there
    is no range, else None."""
    v = np.asarray(worst, float)
    n = len(v)
    listed, aside = set(listed), set(aside)
    quiet = [bool(v[i] <= level) and i not in listed and i not in aside
             for i in range(n)]
    runs, k = [], 0
    while k < n:
        if not quiet[k]:
            k += 1
            continue
        j = k
        while j + 1 < n and quiet[j + 1]:
            j += 1
        runs.append((k, j))
        k = j + 1
    out, squeezed = [], []
    for a, b in runs:
        if b == a:
            continue
        if b == a + 1 and (a - 1) in listed and (b + 1) in listed:
            squeezed.append((a, b))
            continue
        out.append({"from": float(speeds[a]), "to": float(speeds[b]),
                    "mean": float(np.mean(v[a:b + 1]))})
    if out:
        return out, None
    if squeezed:
        return out, ("None: the only quiet stretch found (%s) is one step "
                     "wide, between two speeds to avoid."
                     % _join("%s to %s mm/s" % (_num(speeds[a]),
                                                _num(speeds[b]))
                             for a, b in squeezed))
    single = [speeds[a] for a, b in runs if a == b]
    if single:
        if len(single) == 1:
            return out, ("None: only %s is quiet, and no speed next to it; a "
                         "range needs two neighbouring tested speeds."
                         % _speeds_text(single))
        return out, ("None: the quiet tested speeds (%s) each stand alone, "
                     "with no quiet speed next to them; a range needs two "
                     "neighbouring tested speeds." % _speeds_text(single))
    return out, ("None: no tested speed that could be recommended is at "
                 "the quiet level.")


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


# -- motor resonance ----------------------------------------------------------------------
def motor_window(lengths):
    """The window for a motor's mean spectrum: as long as the constant-speed
    parts allow. With L the largest of 1024, 512, ... 64 samples that at
    least half of the passes reach, the window is the shortest pass of at
    least L samples (at most 4096); shorter passes are left out of the
    spectrum. Returns 0 when no pass has 64 samples."""
    n = sorted(int(x) for x in lengths)
    tier = MOTOR_WINDOW
    while tier >= MOTOR_WINDOW_MIN:
        ok = [x for x in n if x >= tier]
        if ok and 2 * len(ok) >= len(n):
            return min(ok[0], MOTOR_WINDOW_MAX)
        tier //= 2
    return 0


def motor_spectrum(passes):
    """Mean spectrum (three axes summed) of one direction's passes with one
    long Hann window per stretch (50 % overlap where a pass holds more than
    one). Returns (freqs, psd per pass used [k][f], speeds of those passes,
    window length) or (None, None, None, 0)."""
    rates = [(len(p["t"]) - 1) / (p["t"][-1] - p["t"][0]) for p in passes
             if len(p["t"]) > 1 and p["t"][-1] > p["t"][0]]
    m = motor_window([len(p["t"]) for p in passes])
    if not m or not rates:
        return None, None, None, 0
    fs = float(np.median(rates))
    w = np.hanning(m)
    scale = 1.0 / (fs * (w ** 2).sum())
    rows, speeds = [], []
    for p in passes:
        x = np.asarray(p["xyz"], float)
        n = len(x)
        if n < m:
            continue
        step = max(1, m // 2)
        k = 1 + (n - m) // step
        first = (n - (m + (k - 1) * step)) // 2     # centred in the pass
        acc = np.zeros(m // 2 + 1)
        for j in range(k):
            seg = x[first + j * step:first + j * step + m]
            seg = seg - seg.mean(axis=0)
            acc += (np.abs(np.fft.rfft(seg * w[:, None], axis=0)) ** 2
                    ).sum(axis=1)
        acc *= scale / k
        acc[1:-1] *= 2.
        rows.append(acc)
        speeds.append(float(p["speed"]))
    return np.fft.rfftfreq(m, 1. / fs), np.asarray(rows), speeds, m


def _spectrum_peaks(p):
    """Indices of local maxima of p that fall away on both sides, merged
    when the dip between two of them is under 10 % of the smaller."""
    out = []
    for k in range(1, len(p) - 1):
        if p[k] >= p[k - 1] and p[k] > p[k + 1]:
            if out and p[out[-1]:k + 1].min() > 0.9 * min(p[out[-1]], p[k]):
                if p[k] > p[out[-1]]:
                    out[-1] = k
                continue
            out.append(k)
    return out


def half_power_band(freqs, p, k):
    """Where the peak at index k falls to half of its height on each side
    (linear interpolation between bins): (f1, f2), or None when a side
    never falls to half inside the spectrum."""
    half = p[k] / 2.

    def side(step):
        i = k
        while 0 <= i + step < len(p):
            j = i + step
            if p[j] <= half:
                t = (p[i] - half) / (p[i] - p[j])
                return freqs[i] + t * (freqs[j] - freqs[i])
            i = j
        return None

    f1, f2 = side(-1), side(+1)
    if f1 is None or f2 is None:
        return None
    return float(f1), float(f2)


def half_power_width(freqs, p, k):
    """Width in Hz of the peak at index k at half of its height, or None."""
    band = half_power_band(freqs, p, k)
    return None if band is None else band[1] - band[0]


_WIDTHS = {}


def window_widths():
    """What a Hann window does to the width of a peak, worked out once from
    the window itself: (true widths, measured widths), both in bins of the
    spectrum, at half power.

    A line of a given true width (the half-power width of a lightly damped
    resonance, a Lorentzian) is spread by the window's own response (for a
    Hann window, in bins x: (sin(pi x) / (pi x) / (1 - x^2))^2, 1.44 bins
    wide at half power), sampled once per bin, and measured the way
    half_power_width does; the result is averaged over where the line falls
    between two bins. The widths do not add in quadrature (that reads 10 to
    35 % high on peaks two to three bins wide), hence the table."""
    if _WIDTHS:
        return _WIDTHS["true"], _WIDTHS["measured"]
    h = 0.05
    u = np.arange(-8., 8. + h / 2, h)
    with np.errstate(divide="ignore", invalid="ignore"):
        w = np.sinc(u) / (1. - u * u)
    w[np.abs(np.abs(u) - 1.) < 1e-9] = 0.5
    kern = w * w * h
    true = np.array([0., .25, .5, .75, 1., 1.5, 2., 2.5, 3., 4., 5., 6., 8.,
                     10., 12., 16., 24.])
    meas = []
    for b in true:
        reach = int(6 + 4 * b)
        j = np.arange(-reach, reach + 1.)
        got = []
        for off in np.arange(8) / 8.:
            x = j + off
            if b > 0:
                line = 1. / (1. + (2. * (x[:, None] - u[None, :]) / b) ** 2)
                sp = (line * kern[None, :]).sum(axis=1)
            else:
                with np.errstate(divide="ignore", invalid="ignore"):
                    sp = (np.sinc(x) / (1. - x * x)) ** 2
                sp[np.abs(np.abs(x) - 1.) < 1e-9] = 0.25
            got.append(half_power_width(x, sp, int(np.argmax(sp))))
        meas.append(float(np.mean(got)))
    _WIDTHS["true"], _WIDTHS["measured"] = true, np.maximum.accumulate(meas)
    return _WIDTHS["true"], _WIDTHS["measured"]


def true_width_bins(measured_bins):
    """The peak's own width in bins from the width measured on a
    Hann-windowed spectrum (see window_widths); 0 when the peak is no wider
    than the window makes a single line."""
    true, meas = window_widths()
    m = float(measured_bins)
    if m <= meas[0]:
        return 0.
    if m >= meas[-1]:
        return float(true[-1] + (m - meas[-1]))
    return float(np.interp(m, meas, true))


def motor_profile(freqs, psds, f_range, speeds=None):
    """Mean spectrum over the passes of one motor direction, its resonance
    and damping.

    The resonance is the strongest peak that falls away on both sides inside
    the range (two bins clear of its top). No averaging over frequency is
    done. The damping is half of the peak's own width at half power over its
    frequency; the peak's own width is the measured width with the window's
    width removed (true_width_bins). A peak whose own width is under
    RESOLVED_BINS bins is "too narrow to measure": damping None and
    too_narrow True, with the smallest damping this window can measure at
    that frequency in damping_floor. The frequency is the middle of the
    half-power band for a peak that is wide enough to measure (steadier
    than its highest bin, which noise moves about on a broad top), and a
    parabola through the three highest bins for a narrow one."""
    rows = np.asarray(psds, float)
    p = rows.mean(axis=0)
    sel = freqs <= f_range
    f, p, rows = freqs[sel], p[sel], rows[:, sel]
    out = {"freqs": f, "psd": p, "resonance_hz": None, "damping": None,
           "too_narrow": False, "warning": None}
    if len(p) < 5 or p.max() <= 0:
        return out
    df = float(f[1] - f[0])
    out["resolution_hz"] = df
    lo = int(np.searchsorted(f, 5.0))
    cand = [k for k in _spectrum_peaks(p) if lo <= k < len(p) - 2]
    if int(np.argmax(p)) >= len(p) - 3:
        out["warning"] = ("the strongest motor vibration is at the top of the "
                          "range; pick a higher range")
    if not cand:
        k = int(np.argmax(p))
        out["resonance_hz"] = float(f[k])
        return out
    k = max(cand, key=lambda i: p[i])
    f0 = float(f[k])
    if min(p[k - 1], p[k], p[k + 1]) > 0:
        a, b, c = np.log(p[k - 1:k + 2])
        den = a - 2. * b + c
        if den < 0:
            f0 += 0.5 * (a - c) / den * df
    out["resonance_hz"] = f0
    out["damping_floor"] = float(RESOLVED_BINS * df / (2. * f0))
    band = half_power_band(f, p, k)
    if band is not None:            # else a side never falls to half
        own = true_width_bins((band[1] - band[0]) / df)
        out["width_bins"] = own
        if own < RESOLVED_BINS:
            out["too_narrow"] = True
        else:
            f0 = 0.5 * (band[0] + band[1])
            out["resonance_hz"] = f0
            out["damping"] = float(own * df / (2. * f0))
            out["damping_floor"] = float(RESOLVED_BINS * df / (2. * f0))
    if speeds is not None and len(speeds) == len(rows):
        # which speed the peak comes from: the share of the peak's power
        # (its bin and the two beside it) that each speed's passes hold
        band = rows[:, max(0, k - 1):k + 2].sum(axis=1)
        by = {}
        for v, e in zip(speeds, band):
            by.setdefault(v, []).append(float(e))
        tot = sum(float(np.mean(e)) for e in by.values())
        if tot > 0 and len(by) > 1:
            v = max(by, key=lambda q: np.mean(by[q]))
            out["peak_speed"] = float(v)
            out["peak_speed_share"] = float(np.mean(by[v]) / tot)
    return out


def coarse_profile(freqs, psds, f_range):
    """A motor direction's mean spectrum from the short windows of the
    energy figures, with a 3-bin moving average. Only the symmetry figure
    uses it: there the comparison of two broad shapes is wanted, not the
    single lines a long window resolves."""
    p = np.mean(np.asarray(psds, float), axis=0)
    p = p[freqs <= f_range]
    return np.convolve(p, np.ones(3) / 3, mode="same")


def symmetry(pa, pb):
    a, b = np.asarray(pa, float), np.asarray(pb, float)
    if not a.any() or not b.any():
        return 0.
    c = float(np.dot(a, b) / math.sqrt(np.dot(a, a) * np.dot(b, b)))
    return max(0., min(1., c)) * 100.


def _step(speeds):
    d = np.diff(sorted(speeds))
    return float(np.median(d)) if len(d) else 0.


def speed_advice(kin, by, above_at=None, f_range=DEFAULT_RANGE_HZ):
    """Everything the result says about speeds, from the pass energies alone.

    by: {angle: {speed: [energy of each pass, in the order they ran]}}.
    above_at: {(angle, speed): [share of each pass's energy above the
      counted frequency range]} or None.
    Returns the fields of the result that deal with speeds (see analyze),
    plus "measured" as {angle: [energy per speed]} with gaps filled."""
    speeds = sorted({s for a in by.values() for s in a})
    index = {s: i for i, s in enumerate(speeds)}
    measured = {a: [float(np.mean(by[a][s])) if s in by[a] else float("nan")
                    for s in speeds] for a in by}
    for a, row in measured.items():       # fill gaps (skipped speeds)
        r = np.asarray(row)
        ok = ~np.isnan(r)
        if ok.any():
            measured[a] = list(np.interp(speeds, np.asarray(speeds)[ok], r[ok]))
    worst = np.max(np.asarray([measured[a] for a in measured]), axis=0)

    # a steady difference between the out and the back pass is not scatter:
    # it is worked out per measured direction and taken out first
    travel = {a: travel_ratio([by[a][s] for s in sorted(by[a])]) for a in by}
    scatter = pass_scatter(level_passes(e, travel[a])
                           for a in by for e in by[a].values())
    step = _step(speeds)

    # peaks: each measured direction's own curve, real passes only
    found = {}
    for a in sorted(by):
        own = sorted(by[a])
        found[a] = speed_peaks(own, [by[a][s] for s in own], scatter,
                               travel[a])

    def span(p):                    # indices of a peak's own stretch
        return range(index[p["from"]], index[p["to"]] + 1)

    # one yardstick: the quiet level of the worst measured direction, its
    # span taken without the peaks. A peak above it is a speed to avoid; a
    # peak at or under it is a small peak inside the quiet level
    every = [p for r in found.values() for p in r["peaks"]]
    level = quiet_level(worst, {i for p in every for i in span(p)}, scatter)
    for p in every:
        p["quiet"] = bool(worst[index[p["speed"]]] <= level)
    loud = {a: {"peaks": [p for p in r["peaks"] if not p["quiet"]]}
            for a, r in found.items()}
    small = {a: [p for p in r["peaks"] if p["quiet"]]
             for a, r in found.items()}
    av = avoid_list(kin, loud, speeds[0], speeds[-1], step,
                    measured=list(by), also=small)
    for e in av:                    # the stretch named with a speed to avoid
        a = b = index[e["speed"]]   # is above the quiet level all along
        while a > index[e["from"]] and worst[a - 1] > level:
            a -= 1
        while b < index[e["to"]] and worst[b + 1] > level:
            b += 1
        e["from"], e["to"] = float(speeds[a]), float(speeds[b])
    small_peaks = {}
    for a, ps in small.items():
        for p in ps:
            q = small_peaks.setdefault(p["speed"], {
                "speed": p["speed"], "angles": [], "ratio": 0.})
            q["angles"].append(float(a))
            q["ratio"] = float(max(q["ratio"], p["ratio"]))
    small_peaks = [dict(q, angles=sorted(q["angles"]))
                   for _, q in sorted(small_peaks.items())]

    rising = {}
    rising_idx = set()
    for end, key in (("top", speeds[-1]), ("bottom", speeds[0])):
        hit = [(a, r[end]) for a, r in found.items()
               if r[end] and abs(r[end]["speed"] - key) < 1e-6]
        rising[end] = ({"speed": float(key),
                        "angles": [float(a) for a, _ in hit],
                        "ratio": float(max(r["ratio"] for _, r in hit))}
                       if hit else None)
        for _, r in hit:
            rising_idx.update(range(index[r["from"]], index[r["to"]] + 1))
    one_pass = sorted(({"speed": p["speed"], "angle": float(a),
                        "ratio": p["ratio"]}
                       for a, r in found.items() for p in r["one_pass"]),
                      key=lambda p: (p["speed"], p["angle"]))

    # a speed where a third or more of its own energy lies above the counted
    # frequency range looks quieter here than it is. It is not called quiet
    # when it is over the quiet level with that part counted too
    above_speed = [0.] * len(speeds)
    full = list(map(float, worst))      # worst direction, all frequencies
    for (a, sp), fr in (above_at or {}).items():
        i, share = index[sp], float(np.mean(fr))
        above_speed[i] = max(above_speed[i], share)
        full[i] = max(full[i], measured[a][i] / max(1. - share, 1e-9))
    high = {i for i, x in enumerate(above_speed)
            if x >= ABOVE_RANGE and full[i] > level}
    listed = {i for ps in loud.values() for p in ps["peaks"] for i in span(p)}
    single_idx = {index[p["speed"]] for p in one_pass}
    aside = high | rising_idx | single_idx
    quiet_ranges, why_none = speed_ranges(speeds, worst, level, listed, aside)
    # no range at all because of that part: the stretches that are quiet as
    # far as this test counts are named, with the remark, not a bare "none"
    counted = []
    if not quiet_ranges and high:
        counted, _ = speed_ranges(speeds, worst, level, listed,
                                  rising_idx | single_idx)
    notes = {}
    if why_none and not counted:
        notes["ranges"] = why_none
    cut = [speeds[i] for i in sorted(high)
           if worst[i] <= level and i not in listed]
    if counted:
        there = [s for s in cut
                 if any(r["from"] <= s <= r["to"] for r in counted)]
        notes["above_range"] = (
            "At %s a third or more of the vibration lies above %s Hz, which "
            "this test does not count. With that part counted too, %s above "
            "the quiet level."
            % (_speeds_text(there), _num(f_range),
               "it is" if len(there) == 1 else "they are"))
    elif cut:
        notes["above_range"] = (
            "%s %s not called quiet: a third or more of the vibration there "
            "lies above %s Hz, which this test does not count, and with that "
            "part counted too %s above the quiet level."
            % (_speeds_text(cut), "is" if len(cut) == 1 else "are",
               _num(f_range), "it is" if len(cut) == 1 else "they are"))
    if scatter is None:
        notes["passes"] = (
            "No speed has two usable passes, so no pass could be checked "
            "against a repeat and the scatter is assumed (%s %%): the "
            "speeds listed here are less certain."
            % _num(100. * SCATTER_ASSUMED))
    out = {"speeds": speeds, "measured": measured,
           "energy_vs_speed_worst": list(map(float, worst)),
           "avoid": av, "avoid_basis": "measured directions",
           "rules": RULES, "small_peaks": small_peaks,
           "rising": rising, "one_pass": one_pass,
           "scatter": scatter, "scatter_assumed": scatter is None,
           "travel_ratio": {str(a): travel[a] for a in sorted(travel)},
           "speed_step": step, "quiet_level": level,
           "speed_ranges": quiet_ranges,
           "speed_ranges_basis": "worst measured direction",
           "energy_above_by_speed": above_speed,
           "energy_vs_speed_full": full, "notes": notes}
    if counted:
        out["speed_ranges_counted"] = counted
    return out


def analyze(kin, passes, f_range=DEFAULT_RANGE_HZ):
    """passes: [{angle, speed, t, xyz}] cruise-only recordings (one or more
    per angle and speed, in the order they ran). Returns everything the
    report needs."""
    by = {}
    kept = {}
    spectra = {}
    above = []
    above_at = {}
    for p in passes:
        f, ps = psd(p["t"], p["xyz"])
        if f is None:
            continue
        e_in, e_all = energy(f, ps, f_range)
        if e_all > 0:
            above.append(1. - e_in / e_all)
            above_at.setdefault((p["angle"], p["speed"]), []).append(
                1. - e_in / e_all)
        by.setdefault(p["angle"], {}).setdefault(p["speed"], []).append(e_in)
        kept.setdefault(p["angle"], []).append(p)
        spectra.setdefault(p["angle"], []).append((f, ps))
    if not by:
        return {"error": "no usable constant-speed segment"}
    advice = speed_advice(kin, by, above_at, f_range)
    speeds, measured = advice["speeds"], advice.pop("measured")
    angles, surf, kind = surface(kin, measured, speeds)
    S = np.asarray(surf)
    mean_speed = S.mean(axis=0)
    mean_angle = S.mean(axis=1)

    profiles = {}
    coarse = {}
    for m, ang in motor_angles(kin).items():
        ps = kept.get(ang) or kept.get(ang + 180.)
        if not ps:
            continue
        fr, rows, sp, win = motor_spectrum(ps)
        if fr is None or not len(rows):
            continue
        profiles[m] = motor_profile(fr, rows, f_range, sp)
        profiles[m]["window_samples"] = int(win)
        profiles[m]["passes_used"] = int(len(rows))
        profiles[m]["passes"] = int(len(ps))
        sp = spectra.get(ang) or spectra.get(ang + 180.)
        n = min(len(x[0]) for x in sp)
        coarse[m] = coarse_profile(sp[0][0][:n], [x[1][:n] for x in sp],
                                   f_range)
    sym = None
    if len(coarse) == 2:
        a, b = list(coarse.values())
        n = min(len(a), len(b))
        sym = symmetry(a[:n], b[:n])
    warnings = []
    frac_above = float(np.mean(above)) if above else 0.
    if frac_above > 0.5:
        # 0.44.0 (I.md also-noticed): no setting changes the range, so no
        # advice to pick another one
        warnings.append("%.0f %% of the vibration lies above %.0f Hz, the top "
                        "of the range this test measures, so the figures here "
                        "show only part of it" % (100 * frac_above, f_range))
    try:
        flat = np.asarray(surf, float)
        dead = bool(flat.size) and not np.any(flat > 0)
    except (TypeError, ValueError):
        dead = False
    if dead:
        # 0.44.0 (I.md also-noticed): a sensor whose readings never changed
        warnings.append("the sensor's readings did not change during the "
                        "test (no vibration at any speed): check that it is "
                        "connected and is the one on the toolhead, then run "
                        "the test again")
    for m, p in profiles.items():
        if p.get("warning"):
            warnings.append("%s: %s" % (motor_name(m), p["warning"]))
    out = {"kinematics": kin, "speeds": speeds,
           "measured": {str(a): v for a, v in measured.items()},
           "angles": angles, "surface": surf, "kind": kind,
           "energy_vs_speed": list(map(float, mean_speed)),
           "energy_vs_angle": list(map(float, mean_angle))}
    out.update(advice)
    out.update({"angle_ranges": ranges(angles, mean_angle, wrap=360.),
                "motor_profiles": profiles, "symmetry_pct": sym,
                "f_range": f_range, "energy_above_range": frac_above,
                "warnings": warnings})
    if is_corexy(kin):
        out["motor_names"] = dict(COREXY_MOTOR_NAMES)       # 0.44.0
    return out


# -- plain words for the report and the summary line --------------------------------------
# (the dashboard says the same in web/index.html: viWhere, viAvoidLine, ...)
# 0.44.0 (0.43.1 review, finding 41; the owner's decision): Voron's letters
# with the stepper beside them. The stored keys keep their meaning in every
# version: "a" is the motor that turns alone on the 45 degree (+X+Y)
# diagonal, which is Klipper's stepper_x (Voron's B motor); "b" is stepper_y
# (Voron's A motor). Belt A (the +X-Y sweep) is driven by stepper_y.
MOTOR_NAMES = {"a": "motor B (stepper_x)", "b": "motor A (stepper_y)",
               "x": "the X motor", "y": "the Y motor"}
COREXY_MOTOR_NAMES = {"a": MOTOR_NAMES["a"], "b": MOTOR_NAMES["b"]}


def motor_name(m):
    return MOTOR_NAMES.get(m, "motor " + str(m).upper())


def _num(v):
    return "%d" % math.floor(float(v) + 0.5)      # as the dashboard rounds


def _join(parts):
    parts = list(parts)
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def where_text(angles):
    """'along X', 'on the 45° diagonal', 'on both diagonals', 'at 22.5°'."""
    a = sorted({round(float(x) % 180., 3) for x in angles})
    if a == [45., 135.]:
        return "on both diagonals"
    if a == [0., 90.]:
        return "along X and Y"
    names = {0.: "along X", 90.: "along Y", 45.: "on the 45° diagonal",
             135.: "on the 135° diagonal"}
    if len(a) == 1:
        return names.get(a[0], "at %g°" % a[0])
    return "at " + _join("%g°" % x for x in a)


def motors_text(motor_speeds):
    """'motor B at 170 mm/s', 'motors A and B at 311 mm/s'."""
    ms = sorted((motor_speeds or {}).items())
    if not ms:
        return ""
    # Voron's A motor first
    ms = sorted(ms, key=lambda x: {"b": 0, "a": 1}.get(x[0], 2))
    names = [motor_name(m) for m, _ in ms]
    if len({_num(v) for _, v in ms}) == 1:
        if len(ms) == 1:
            who = names[0]
        elif all(n.startswith("motor ") for n in names):
            who = _join(names)
        else:
            who = "the " + _join(n[4:-6] for n in names) + " motors"
        return "%s at %s mm/s" % (who, _num(ms[0][1]))
    return _join("%s at %s mm/s" % (n, _num(v)) for n, (_, v) in
                 zip(names, ms))


def avoid_text(e, lo=None, hi=None):
    """One speed to avoid in a sentence or two. Works on a stored entry;
    an entry of an older result (speed only) gives just the speed."""
    s = "%s mm/s" % _num(e["speed"])
    if not e.get("angles"):
        return s
    s += " " + where_text(e["angles"])
    mt = motors_text(e.get("motor_speeds"))
    if mt:
        s += ": " + mt
    if e.get("ratio"):
        s += ", %.1f times the level around it" % e["ratio"]
    s += "."
    if e.get("from") is not None and e.get("to") is not None \
            and e["to"] > e["from"]:
        s += " Rough from %s to %s mm/s." % (_num(e["from"]), _num(e["to"]))
    for q in e.get("same_motor_speed") or []:
        w = where_text(q["angles"])
        if q.get("in_range"):
            s += " The same motor speed %s: %s mm/s%s." % (
                w, _num(q["speed"]), twin_text(q))
        else:
            side = ("above" if hi is None or q["speed"] > hi else "below")
            s += (" The same motor speed %s would be %s mm/s, %s the tested "
                  "range." % (w, _num(q["speed"]), side))
    if e.get("seen_at"):
        s += " Seen again %s, at the same motor speed." % where_text(
            [x["angle"] for x in e["seen_at"]])
    return s


def twin_text(q):
    """What is known about the other direction with the same motor speed:
    a peak was seen there, it was measured without one, or it was not
    measured at all (then the speed is arithmetic, not a finding). Nothing
    for a result that does not say (0.41.0 as first built)."""
    if q.get("seen"):
        return " (seen there too)"
    if q.get("measured") is False:
        return " (not measured)"
    if q.get("measured"):
        return " (measured: no peak there)"
    return ""


def counted_text(v):
    """The ranges that are quiet only as far as this test counts, or "" (a
    result with ordinary quiet ranges, or none of either kind, has none)."""
    r = v.get("speed_ranges_counted") or []
    if v.get("speed_ranges") or not r:
        return ""
    return "%s mm/s (below %s Hz only)" % (
        ", ".join("%g-%g" % (q["from"], q["to"]) for q in r),
        _num(v.get("f_range") or DEFAULT_RANGE_HZ))


def small_text(v):
    """The narrow peaks that lie inside the quiet level, one sentence."""
    sp = v.get("small_peaks") or []
    if not sp:
        return ""
    return ("Small peaks inside the quiet level, not speeds to avoid: "
            + _join("%s mm/s %s (%.1f times the level around it)"
                    % (_num(p["speed"]), where_text(p["angles"]), p["ratio"])
                    for p in sp) + ".")


def rising_text(v):
    """The 'still rising' notes of a result, a list of sentences."""
    r = v.get("rising") or {}
    out = []
    if r.get("top"):
        out.append("Still rising at the top of the tested range (%s mm/s) "
                   "%s; test higher to see where it peaks."
                   % (_num(r["top"]["speed"]), where_text(r["top"]["angles"])))
    if r.get("bottom"):
        out.append("Rising toward the bottom of the tested range (%s mm/s) "
                   "%s; test lower to see where it peaks."
                   % (_num(r["bottom"]["speed"]),
                      where_text(r["bottom"]["angles"])))
    return out


def one_pass_text(v):
    """The speeds set aside by rule 3 of speed_peaks. Worded as what the
    rule tests: not every pass stands clear by the margin asked."""
    op = v.get("one_pass") or []
    if not op:
        return ""
    return ("Not clear in every pass, so not counted: "
            + _join("%s mm/s %s" % (_num(p["speed"]), where_text([p["angle"]]))
                    for p in op) + ".")


def scatter_text(v):
    """'10 %', or '15 % assumed (no speed has two passes)'."""
    if v.get("scatter") is not None:
        return "%s %%" % _num(100. * v["scatter"])
    if v.get("scatter_assumed"):
        return "%s %% assumed (no speed has two passes)" % _num(
            100. * SCATTER_ASSUMED)
    return ""


def travel_text(v):
    """The steady difference between the out and the back pass, per
    measured direction: 'back pass 0.90 times the out pass on the 45°
    diagonal, 0.92 times on the 135° diagonal', 'no steady difference', or
    '' for a result that does not say or has no speed with two passes."""
    tr = v.get("travel_ratio")
    if tr is None or v.get("scatter_assumed"):
        return ""
    got = sorted((float(a), r) for a, r in tr.items() if r)
    if not got:
        return "no steady difference"
    if len(got) > 4:
        return ("back pass %.2f to %.2f times the out pass on %d of %d "
                "directions" % (min(r for _, r in got), max(r for _, r in got),
                                len(got), len(tr)))
    s = _join("%.2f times %s" % (r, where_text([a])) for a, r in got)
    s = "back pass " + s.replace(" times ", " times the out pass ", 1)
    if len(got) < len(tr):
        s += "; no steady difference on the other" + (
            "s" if len(tr) - len(got) > 1 else "")
    return s


def motor_label(m, prof):
    """'Motor A (stepper_y) resonance' for a peak wide enough to measure,
    'Motor B (stepper_x) strongest tone' for a single narrow line (most
    often the tone the motor makes at one speed)."""
    n = COREXY_MOTOR_NAMES.get(m)
    n = "M" + n[1:] if n else "Motor %s" % str(m).upper()
    return "%s %s" % (n, "strongest tone" if prof.get("too_narrow")
                      else "resonance")


def motor_text(prof):
    """'184.2 Hz, damping 0.107', or for a line too narrow to measure
    '459.6 Hz, from 130 mm/s (a tone at one speed, not a resonance: no
    damping)'."""
    f = prof.get("resonance_hz")
    if f is None:
        return "-"
    s = "%.1f Hz" % f
    if prof.get("damping") is not None:
        return s + ", damping %.3f" % prof["damping"]
    if prof.get("too_narrow"):
        if (prof.get("peak_speed_share") or 0) >= 0.5:
            return s + (", from %s mm/s (a tone at one speed, not a "
                        "resonance: no damping)" % _num(prof["peak_speed"]))
        return s + " (a narrow tone, too narrow to measure as a resonance)"
    return s + (", width not clear" if "too_narrow" in prof else ", damping -")
