"""Trends over time: the headline numbers of every saved run in time order,
so that slow changes show (a belt losing tension moves the ringing frequency
down run by run; a loosening part widens the peak).

Collected from the runs' saved results; nothing is measured here.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import os
import threading

from . import rundata


def _f(x):
    try:
        x = float(x)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def main_freq(test):
    """The main resonance of one input shaper test in Hz: the peak the
    analysis named as the main one, else the strongest peak. (Up to 0.42.4
    the first peak in the list was taken, which is the lowest in frequency:
    a small peak below the main one was followed in its place.)"""
    mp = test.get("main_peak")
    f0 = _f(mp.get("freq")) if isinstance(mp, dict) else _f(mp)
    if f0:
        return f0
    best, size = None, None
    for p in (test.get("peaks") or []):
        if not isinstance(p, dict) or not _f(p.get("freq")):
            continue
        s = _f(p.get("psd"))
        if s is None:
            s = _f(p.get("rel"))
        if best is None or (s is not None and (size is None or s > size)):
            best, size = _f(p["freq"]), s if s is not None else size
    return best


def test_mode(test):
    """How the test shook the printer ("sweep", "pulse"), or None when the
    run does not say. A sweep and a pulse test of the same printer give
    different numbers, so each mode is followed as a series of its own."""
    ex = test.get("excitation")
    m = ex.get("mode") if isinstance(ex, dict) else None
    return str(m).lower() if m else None


def belt_mode(b):
    """How a belt test shook the printer ("pulse", "sweep"), or None."""
    sw = b.get("sweep")
    m = sw.get("mode") if isinstance(sw, dict) else None
    return str(m).lower() if m else None


def belt_main_pair(b):
    """The main peak pair of a belt result (0.44.1: the one rule shared with
    the tips, analysis/belts.main_pair: from the rating's own pairs where the
    result has them, else from the stored pairs across both belts), or
    None. (Up to 0.43.1 the first pair was taken, which is the lowest in
    frequency; 0.44.0 took belt A's tallest.)"""
    from .analysis import belts as _belts
    return _belts.main_pair(b)


def belt_gap(p):
    """The frequency gap of a pair in Hz: from main_pair() its gap_hz (the
    finer reading where stored); for a stored pair row the finer reading
    between the spectrum's points where stored (0.41.0), else the plain
    one."""
    if not isinstance(p, dict):
        return None
    if "gap_hz" in p:
        g = _f(p.get("gap_hz"))
        return None if g is None else abs(g)
    a, b = _f(p.get("a_fine_hz")), _f(p.get("b_fine_hz"))
    if a is not None and b is not None:
        return abs(b - a)
    d = _f(p.get("diff_hz"))
    return None if d is None else abs(d)


PAIR_MOVED = 0.25       # one pair only: moved this share: another resonance
TOGETHER = 0.03         # pairs moving by ratios this close move together


def pair_changed(prev, cur):
    """0.44.1: is this run's main pair another resonance than the previous
    run's (then the trend line is not drawn from one to the other)?
    A retension moves every peak by about the same ratio and keeps their
    order, so it is never a change (R3-8). With the same number of pairs in
    both runs: the main pair's place in the order by frequency changed
    (two peaks swapped rank). With different numbers: the other pairs do
    not move by the main pair's ratio and the previous run's pair nearest
    this main pair is not its main pair. With one pair on either side: it
    moved by more than PAIR_MOVED of its frequency."""
    try:
        ph, ch = float(prev["pair_hz"]), float(cur["pair_hz"])
    except (KeyError, TypeError, ValueError):
        return False
    if ph <= 0. or ch <= 0.:
        return False
    nums = lambda d, own: sorted(set(
        [float(x) for x in d.get("pair_others") or []
         if isinstance(x, (int, float)) and x > 0] + [own]))
    po, co = nums(prev, ph), nums(cur, ch)
    if len(po) == 1 or len(co) == 1:
        return abs(ch - ph) > PAIR_MOVED * ph
    rank = lambda xs, v: min(range(len(xs)), key=lambda i: abs(xs[i] - v))
    if len(po) == len(co):
        return rank(po, ph) != rank(co, ch)
    k = ch / ph
    together = sum(1 for x in co if x != ch and any(
        abs(x / (y * k) - 1.) <= TOGETHER for y in po if y != ph))
    if together >= 1:
        return False
    near = min(po, key=lambda x: (abs(x - ch), x))
    return abs(near - ph) > 0.05


def _points(res, out):
    for e in ((res.get("shaper") or {}).get("tests") or []):
        if not isinstance(e, dict):
            continue
        ax, chip = e.get("axis"), e.get("chip")
        mode = test_mode(e)
        f0 = main_freq(e)
        if f0:
            out.append({"series": "shaper_%s_freq" % ax, "chip": chip,
                        "mode": mode, "value": f0, "unit": "Hz",
                        "label": "Main resonance %s" % str(ax).upper()})
        if _f(e.get("damping")):
            out.append({"series": "shaper_%s_damping" % ax, "chip": chip,
                        "mode": mode,
                        "value": _f(e["damping"]), "unit": "",
                        "label": "Damping ratio %s" % str(ax).upper()})
    for chip, b in (res.get("belts") or {}).items():
        if not isinstance(b, dict):
            continue
        # 0.44.0 (finding 13): a result whose runs disagree has no rating
        # and no figures that stand for the belts; each mode is a series
        # of its own
        if b.get("verdict") == "Runs disagree" or b.get("rated") is False:
            continue
        mode = belt_mode(b)
        if _f(b.get("similarity")) is not None:
            out.append({"series": "belt_similarity", "chip": chip,
                        "mode": mode,
                        "value": 100 * _f(b["similarity"]), "unit": "%",
                        "label": "Belt shape similarity"})
        rt = b.get("rating")
        if not isinstance(rt, dict):
            # a result stored before 0.44.0: from its stored curves
            try:
                from .analysis import belts as _belts
                rt = _belts.stored_rating(b)
            except Exception:
                rt = None
        if isinstance(rt, dict) and _f(rt.get("score")) is not None:
            pt = {"series": "belt_rating", "chip": chip, "mode": mode,
                  "value": _f(rt["score"]), "unit": "",
                  "label": "Belt rating"}
            if rt.get("from_stored"):
                # 0.44.1: worked out now from the run's stored curves
                pt["from_stored"] = True
            out.append(pt)
        p = belt_main_pair(dict(b, rating=rt) if isinstance(rt, dict) else b)
        g = belt_gap(p) if p else None
        if g is not None:
            pt = {"series": "belt_pair_diff", "chip": chip,
                  "mode": mode, "value": g, "unit": "Hz",
                  "label": "Belt main peak difference"}
            if p.get("hz") is not None:     # (where the pair's place is known)
                pt["pair_hz"] = round(p["hz"], 1)
                pt["pair_others"] = [round(x, 1) for x in p["others"]]
            out.append(pt)


def points_for(run_dir):
    """Trend points of one run: a list of {series, value, unit, ...}.
    0.44.0 (I.md 9, J.md 8): a results file of an unexpected shape gives no
    points for that run instead of taking the whole card away."""
    out = []
    try:
        meta = rundata.read_json(os.path.join(run_dir, "meta.json"))
    except Exception:
        return None, out
    if not isinstance(meta, dict):
        return None, out
    t = _f(meta.get("created"))
    temps = meta.get("temps") or {}
    tag = meta.get("tag")
    rp = os.path.join(run_dir, "results.json")
    if os.path.exists(rp):
        try:
            res = rundata.read_json(rp)
            if isinstance(res, dict):
                _points(res, out)
        except Exception:
            pass
    pp = os.path.join(run_dir, "phase.json")
    if os.path.exists(pp):
        try:
            ph = rundata.read_json(pp)
            if isinstance(ph, dict) and ph.get("kind") == "verification":
                for motor, r in (ph.get("results") or {}).items():
                    tot = _f(((r or {}).get("harm") or {}).get("total"))
                    if tot is not None:
                        out.append({"series": "phase_removed", "chip": motor,
                                    "value": -100 * tot, "unit": "%",
                                    "label": "Phase correction: share removed"})
        except Exception:
            pass
    for p in out:
        p["t"] = t
        if temps and isinstance(temps, dict):
            p["temps"] = temps
        if tag:
            p["tag"] = tag
    return t, out


class TrendCache:
    def __init__(self):
        self.cache = {}
        self.lock = threading.Lock()

    def get(self, store):
        with self.lock:
            try:
                ids = sorted(os.listdir(store.root))
            except OSError:
                ids = []
            series = {}
            for rid in ids:
                d = os.path.join(store.root, rid)
                try:
                    sig = tuple(os.stat(os.path.join(d, n)).st_mtime_ns
                                if os.path.exists(os.path.join(d, n)) else 0
                                for n in ("meta.json", "results.json", "phase.json"))
                except OSError:
                    continue
                hit = self.cache.get(rid)
                if hit is None or hit[0] != sig:
                    try:
                        pts = points_for(d)[1]
                    except Exception:
                        pts = []
                    hit = (sig, pts)
                    self.cache[rid] = hit
                for p in hit[1]:
                    key = "%s|%s|%s" % (p["series"], p.get("chip"), p.get("mode"))
                    s = series.setdefault(key, {"series": p["series"], "chip": p.get("chip"),
                                                "mode": p.get("mode"),
                                                "label": p["label"], "unit": p["unit"],
                                                "points": []})
                    s["points"].append(dict(p, run=rid))
            for rid in [r for r in self.cache if r not in ids]:
                del self.cache[rid]          # a run deleted since (0.44.0)
            for s in series.values():
                s["points"].sort(key=lambda p: p.get("t") or 0)
                if s["series"] == "belt_pair_diff":
                    mark_pair_changes(s)
                s["change"] = change(s["points"][s.get("segment_from", 0):])
            return {"series": sorted(series.values(), key=lambda s: (
                s["series"], s["chip"] or "", s.get("mode") or ""))}


def mark_pair_changes(s):
    """0.44.1: in the belt main peak difference series, a point whose main
    pair is another resonance than the previous point's gets
    "pair_changed": True (the page does not draw the line into it), and
    the trend is worked out from the last such point on ("segment_from",
    an index into the sorted points)."""
    s["segment_from"] = 0
    pts = s["points"]
    for k in range(1, len(pts)):
        # (points are copies made for this answer: the cached ones stay as
        # they are)
        if pair_changed(pts[k - 1], pts[k]):
            pts[k]["pair_changed"] = True
            s["segment_from"] = k
        else:
            pts[k].pop("pair_changed", None)


# Two-sided 5 % limits of Student's t for n - 2 degrees of freedom (n runs);
# a fixed 2.5 called a trend in about 1 series in 8 with 4 runs and none
# (0.43.1 review, finding 13). From 12 runs on, 2.2 is close enough.
T_LIMIT = {2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365,
           8: 2.306, 9: 2.262, 10: 2.228}
T_LIMIT_MANY = 2.2


def t_limit(n):
    return T_LIMIT.get(n - 2, T_LIMIT_MANY)


def change(points, min_runs=4):
    """Straight-line trend of the values: slope per run and whether it stands
    out from the run-to-run scatter: |t| beyond the two-sided 5 % limit for
    n - 2 degrees of freedom; a perfectly straight drift (no scatter at all)
    counts too (0.44.0)."""
    v = [p["value"] for p in points if p.get("value") is not None]
    n = len(v)
    if n < min_runs:
        return {"runs": n, "enough": False}
    xs = list(range(n))
    mx, my = (n - 1) / 2.0, sum(v) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in zip(xs, v)) / sxx
    a = my - b * mx
    res = [y - (a + b * x) for x, y in zip(xs, v)]
    s2 = sum(r * r for r in res) / max(n - 2, 1)
    se = (s2 / sxx) ** 0.5 if sxx else 0.0
    lim = t_limit(n)
    scale = max(abs(y) for y in v) or 1.0
    if se > 1e-12 * scale:
        tval = b / se
        sig = abs(tval) > lim
    else:
        # no scatter: any slope at all is a steady change
        tval = 0.0 if abs(b) <= 1e-12 * scale else float("inf") * (1 if b > 0 else -1)
        sig = abs(b) > 1e-12 * scale
    return {"runs": n, "enough": True, "per_run": b, "total": b * (n - 1),
            "t": tval if abs(tval) != float("inf") else (1e9 if tval > 0 else -1e9),
            "t_limit": lim, "significant": bool(sig)}
