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


def points_for(run_dir):
    """Trend points of one run: a list of {series, value, unit, ...}."""
    out = []
    try:
        meta = rundata.read_json(os.path.join(run_dir, "meta.json"))
    except Exception:
        return None, out
    t = _f(meta.get("created"))
    temps = meta.get("temps") or {}
    tag = meta.get("tag")
    rp = os.path.join(run_dir, "results.json")
    if os.path.exists(rp):
        try:
            res = rundata.read_json(rp)
        except Exception:
            res = {}
        for e in ((res.get("shaper") or {}).get("tests") or []):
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
            if _f(b.get("similarity")) is not None:
                out.append({"series": "belt_similarity", "chip": chip,
                            "value": 100 * _f(b["similarity"]), "unit": "%",
                            "label": "Belt shape similarity"})
            for p in (b.get("pairs") or [])[:1]:
                if _f(p.get("diff_hz")) is not None:
                    out.append({"series": "belt_pair_diff", "chip": chip,
                                "value": abs(_f(p["diff_hz"])), "unit": "Hz",
                                "label": "Belt main peak difference"})
    pp = os.path.join(run_dir, "phase.json")
    if os.path.exists(pp):
        try:
            ph = rundata.read_json(pp)
        except Exception:
            ph = {}
        if ph.get("kind") == "verification":
            for motor, r in (ph.get("results") or {}).items():
                tot = _f(((r or {}).get("harm") or {}).get("total"))
                if tot is not None:
                    out.append({"series": "phase_removed", "chip": motor,
                                "value": -100 * tot, "unit": "%",
                                "label": "Phase correction: share removed"})
    for p in out:
        p["t"] = t
        if temps:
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
                    hit = (sig, points_for(d)[1])
                    self.cache[rid] = hit
                for p in hit[1]:
                    key = "%s|%s|%s" % (p["series"], p.get("chip"), p.get("mode"))
                    s = series.setdefault(key, {"series": p["series"], "chip": p.get("chip"),
                                                "mode": p.get("mode"),
                                                "label": p["label"], "unit": p["unit"],
                                                "points": []})
                    s["points"].append(dict(p, run=rid))
            for s in series.values():
                s["points"].sort(key=lambda p: p.get("t") or 0)
                s["change"] = change(s["points"])
            return {"series": sorted(series.values(), key=lambda s: (
                s["series"], s["chip"] or "", s.get("mode") or ""))}


def change(points, min_runs=4):
    """Straight-line trend of the values: slope per run and whether it stands
    out from the run-to-run scatter (t-value beyond 2.5)."""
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
    tval = b / se if se > 0 else 0.0
    return {"runs": n, "enough": True, "per_run": b, "total": b * (n - 1),
            "t": tval, "significant": abs(tval) > 2.5}
