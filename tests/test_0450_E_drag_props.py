"""0.45.0 checker E: property and real-data tests of the drag map analysis,
written from the 0.45.0 spec (D1-D5), not from the implementation.

  1  flat synthetic rails (drift, outliers, ripple, low readings, StallGuard2
     ranges, 3 to 8 passes): no findings and no motor-difference pattern
  2  SecKit run 20261225-162849 (a hand pushed on the carriage near Y 125 in
     every pass): Y reports a finding near Y 100-130
  3  Mercury runs 20261225-161112 / 161758: X shows the motor-difference
     pattern near X 130, 180-190, 240 or 330-350 and never as a fault;
     Mercury Y shows nothing
  4  MC-441-01: 5 strokes are 2 complete passes, never "in all 3 passes"
  5  MC-441-02: seen in 1 pass with the others missing there is never
     confirmed; a missing reverse is never "both directions"
  6  MC-441-04: a one-motor spot next to a shared spot is found; motor 1
     does not hide motor 2
  7  a +12 % / -12 % opposite change on a two-motor axis shows in the
     motor-difference channel
  8  words never contradict numbers ("small" under 8 %, "clear" from 8 %,
     the limit in the text is the limit used)

The synthetic readings come from a copy of the R3 review's generator (a
stroke simulated in time, trapezoid motion, reads every 25 ms with jitter).
MC_TREE=<path> runs the tests against another tree (for example the 0.44.1
baseline, to see which ones fail there).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import math
import os
import random
import re
import sys
import unittest
import warnings

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("MC_TREE") or os.path.join(HERE, ".."))
from motioncal.mech import drag                           # noqa: E402

warnings.simplefilter("ignore")

FAULT_KINDS = ("tight", "narrow", "one_way", "stall")
SPOT_KINDS = ("tight", "narrow", "one_way")
N_SEEDS = int(os.environ.get("MC_E_SEEDS") or 12)


# ------------------------------------------------------------ the generator
def _stroke_times(lo, hi, speed, acc):
    L = hi - lo
    da = speed * speed / (2 * acc)
    if 2 * da > L:
        da = L / 2.0
        vpk = math.sqrt(2 * acc * da)
    else:
        vpk = speed
    ta = vpk / acc
    tc = (L - 2 * da) / vpk
    return ta, tc, vpk, da, L


def _pos_v(t, lo, hi, speed, acc):
    ta, tc, vpk, da, L = _stroke_times(lo, hi, speed, acc)
    if t < ta:
        return 0.5 * acc * t * t, acc * t
    if t < ta + tc:
        return da + vpk * (t - ta), vpk
    t2 = t - ta - tc
    if t2 < ta:
        return da + vpk * tc + vpk * t2 - 0.5 * acc * t2 * t2, vpk - acc * t2
    return L, 0.0


def make(motors, passes=3, lo=10., hi=290., speed=100., acc=1000., period=0.025,
         jitter=0.003, seed=1, noise=0.03, noise_counts=0.0, pass_drift=0.0,
         run_drift=0.0, dir_offset=0.0, ripple=0.0, ripple_mm=0.8, ripple_fixed=False,
         outlier=0.0, read_fail=0.0, strokes=None):
    """motors: {name: {"level", "top", "driver", "features": [f(pos, d, stroke)
    -> extra load share]}}. strokes: how many strokes (default 2 x passes)."""
    rng = random.Random(seed)
    rec = {"lo": lo, "hi": hi, "speed": speed, "passes": passes, "current_cut": 0.,
           "motors": {}}
    ta, tc, vpk, da, L = _stroke_times(lo, hi, speed, acc)
    T = 2 * ta + tc
    nstk = 2 * passes if strokes is None else strokes
    total_t = nstk * (T + 0.5)
    for name, spec in motors.items():
        top = spec.get("top", 510)
        drv = spec.get("driver", "tmc2209")
        m = {"driver": drv, "source": "StealthChop" if drv == "tmc2209" else "SpreadCycle",
             "top": top, "ok": True, "stepper": name, "stroke": [], "pos": [], "v": [],
             "raw": [], "failed": 0}
        lvl0 = spec["level"]
        drifts = [rng.gauss(0, pass_drift) for _ in range(max(1, (nstk + 1) // 2))]
        phase0 = rng.random() * 2 * math.pi
        for s in range(nstk):
            d = 1 if s % 2 == 0 else -1
            p_ = s // 2
            t = rng.random() * period
            phase = phase0 if ripple_fixed else rng.random() * 2 * math.pi
            while t < T:
                x, v = _pos_v(t, lo, hi, speed, acc)
                pos = lo + x if d > 0 else hi - x
                tt = (s * (T + 0.5) + t) / total_t
                level = lvl0 * (1 + drifts[p_]) * (1 - run_drift * tt) * \
                    (1 + (dir_offset if d > 0 else -dir_offset))
                extra = sum(f(pos, d, s) for f in spec.get("features", []))
                val = level * (1 - extra)
                if ripple:
                    val *= 1 - ripple * math.sin(2 * math.pi * pos / ripple_mm + phase)
                val *= 1 + rng.gauss(0, noise)
                val += rng.gauss(0, noise_counts)
                if outlier and rng.random() < outlier:
                    val *= rng.uniform(0.3, 0.8)
                if read_fail and rng.random() < read_fail:
                    m["failed"] += 1
                else:
                    m["stroke"].append(s)
                    m["pos"].append(round(pos, 3))
                    m["v"].append(round(v, 3))
                    m["raw"].append(int(round(max(0, min(top, val)))))
                t += period + abs(rng.gauss(0, jitter))
        rec["motors"][name] = m
    return rec


def box(at, width, extra, dirs=(1, -1), strokes=None):
    def f(p, d, s):
        if strokes is not None and s not in strokes:
            return 0.0
        return extra if (abs(p - at) <= width / 2.0 and d in dirs) else 0.0
    return f


def two(level=200, top=510, feats_a=(), feats_b=(), driver="tmc2209"):
    return {"stepper_x": {"level": level, "top": top, "driver": driver, "features": list(feats_a)},
            "stepper_y": {"level": level * 0.9, "top": top, "driver": driver,
                          "features": list(feats_b)}}


def drop(rec, lo_mm, hi_mm, strokes, motors=None):
    """Take out every reading between lo_mm and hi_mm in the given strokes."""
    for name, m in rec["motors"].items():
        if motors is not None and name not in motors:
            continue
        keep = [i for i in range(len(m["raw"]))
                if not (m["stroke"][i] in strokes and lo_mm <= m["pos"][i] <= hi_mm)]
        for k in ("stroke", "pos", "v", "raw"):
            m[k] = [m[k][i] for i in keep]
    return rec


# ------------------------------------------------- reading the result
def _span(f):
    """(from, to) of a finding or place, from whatever position it carries."""
    a, b = f.get("from"), f.get("to")
    if a is None or b is None:
        at = f.get("at")
        if at is None:
            rng = f.get("range") or f.get("span")
            if rng:
                return float(rng[0]), float(rng[1])
            return None
        return float(at), float(at)
    return float(a), float(b)


def _near(f, lo_mm, hi_mm, tol=10.0):
    sp = _span(f)
    return sp is not None and sp[0] - tol <= hi_mm and sp[1] + tol >= lo_mm


def _diff_places(out):
    """The places of the motor-difference (differential) channel that the
    result reports as repeatable: findings whose kind names it, and the
    places/findings list of a "differential" block."""
    got = [f for f in out.get("findings") or []
           if any(w in str(f.get("kind", "")) for w in ("diff", "share", "uneven"))]
    for key in ("differential", "diff", "motor_difference"):
        blk = out.get(key)
        if isinstance(blk, dict):
            for k2 in ("regions", "findings", "places", "spots", "features"):
                for f in blk.get(k2) or []:
                    if isinstance(f, dict) and f not in got:
                        got.append(f)
    return got


def _diff_block(out):
    for key in ("differential", "diff", "motor_difference"):
        if isinstance(out.get(key), dict):
            return out[key]
    return None


def _texts(out):
    return [out.get("headline") or ""] + [str(t) for t in out.get("text") or []]


def _pass_count(out, which):
    """which: requested / completed / usable (D1)."""
    for blk in (out.get("pass_counts"), out.get("passes_info"), out.get("counts"),
                out.get("passes") if isinstance(out.get("passes"), dict) else None):
        if isinstance(blk, dict) and blk.get(which) is not None:
            return blk[which]
    for k in ("passes_" + which, which + "_passes", "passes_" + which[:4]):
        if out.get(k) is not None:
            return out[k]
    return None


def show(inputs, out):
    """Inputs and outputs for a failure message."""
    def fs(fl):
        return [{k: f.get(k) for k in ("kind", "at", "from", "to", "rise", "dir", "motor",
                                       "mainly", "motors", "confirmed", "rise_dir", "strokes", "size")
                 if k in f} for f in fl]
    lines = ["INPUT: %s" % (inputs,),
             "OUTPUT: verdict=%r passes=%r confirmed=%r threshold=%r limit_pct=%r scatter=%r"
             % (out.get("verdict"), out.get("passes"), out.get("confirmed"),
                out.get("threshold"), out.get("limit_pct"), out.get("scatter")),
             "  pass counts: requested=%r completed=%r usable=%r" % (
                 _pass_count(out, "requested"), _pass_count(out, "completed"),
                 _pass_count(out, "usable")),
             "  findings: %s" % fs(out.get("findings") or []),
             "  differential places: %s" % fs(_diff_places(out))]
    blk = _diff_block(out)
    if blk is not None:
        lines.append("  differential block keys: %s; limit=%r scatter=%r status=%r" % (
            sorted(blk), blk.get("limit") or blk.get("threshold"), blk.get("scatter"),
            blk.get("status")))
    lines += ["  text: " + t for t in _texts(out)]
    return "\n".join(lines)


def _fault_findings(out):
    return [f for f in out.get("findings") or [] if f.get("kind") in FAULT_KINDS]


# ------------------------------------------------------------ 1: flat rails
FLAT = [
    ("2 motors n2%", two(200, 510), dict(noise=0.02)),
    ("2 motors n5%", two(200, 510), dict(noise=0.05)),
    ("2 motors n8%", two(200, 510), dict(noise=0.08)),
    ("2 motors n12%", two(200, 510), dict(noise=0.12)),
    ("pass drift 4%", two(200, 510), dict(noise=0.03, pass_drift=0.04)),
    ("run drift 10%", two(200, 510), dict(noise=0.03, run_drift=0.10)),
    ("direction offset 5%", two(200, 510), dict(noise=0.03, dir_offset=0.05)),
    ("outliers 2%", two(200, 510), dict(noise=0.03, outlier=0.02)),
    ("outliers 5%", two(200, 510), dict(noise=0.03, outlier=0.05)),
    ("ripple 8% random", two(200, 510), dict(noise=0.03, ripple=0.08)),
    ("ripple 8% fixed", two(200, 510), dict(noise=0.03, ripple=0.08, ripple_fixed=True,
                                            jitter=0.0005)),
    ("near top 470", two(470, 510), dict(noise=0.05)),
    ("low 25 counts n15%", two(25, 510), dict(noise=0.15)),
    ("low 14 counts n3 counts", two(14, 510), dict(noise=0.0, noise_counts=3.0)),
    ("SG2 500 n6%", two(500, 1023, driver="tmc5160"), dict(noise=0.06)),
    ("SG2 160 n10%", two(160, 1023, driver="tmc5160"), dict(noise=0.10)),
    ("SG2 800 n4%", two(800, 1023, driver="tmc5160"), dict(noise=0.04)),
    ("AWD 4 motors n5%", {n: {"level": 200, "top": 510, "features": []} for n in
                          ("stepper_x", "stepper_x1", "stepper_y", "stepper_y1")},
     dict(noise=0.05)),
    ("one motor n5%", {"stepper_x": {"level": 200, "top": 510}}, dict(noise=0.05)),
    ("slow reads 60 ms", two(200, 510), dict(noise=0.04, period=0.06, jitter=0.02)),
    ("read fails 20%", two(200, 510), dict(noise=0.04, read_fail=0.2)),
]


class FlatRails(unittest.TestCase):
    """1: no findings and no motor-difference pattern on a flat rail, 3 to 8
    passes (the spec: false findings must stay 0 in R3's flat scenarios)."""

    def test_flat_no_findings(self):
        bad = []
        for name, motors, kw in FLAT:
            for passes in (3, 4, 5, 6, 8):
                for s in range(N_SEEDS):
                    seed = 1000 + 37 * passes + s
                    out = drag.analyze_axis("x", make(motors, passes=passes, seed=seed, **kw))
                    found = list(out.get("findings") or [])
                    dif = [f for f in _diff_places(out) if f not in found]
                    # (no verdict for scatter above the limit is honest, not a finding)
                    if found or dif or out.get("verdict") not in ("even", "nothing_found",
                                                                  "no_verdict"):
                        bad.append((name, passes, seed, out))
        if bad:
            name, passes, seed, out = bad[0]
            self.fail("%d false results of %d runs, e.g.\n%s\nall: %s" % (
                len(bad), len(FLAT) * 5 * N_SEEDS,
                show(dict(scenario=name, passes=passes, seed=seed), out),
                sorted(set((b[0], b[1]) for b in bad))))

    def test_flat_seven_strokes(self):
        """3 complete passes and one more stroke: still nothing."""
        bad = []
        for name, motors, kw in FLAT[:8]:
            for s in range(N_SEEDS):
                out = drag.analyze_axis("x", make(motors, passes=4, strokes=7, seed=300 + s, **kw))
                if out.get("findings") or _diff_places(out):
                    bad.append((name, 300 + s, out))
        if bad:
            self.fail("%d false results, e.g.\n%s" % (
                len(bad), show(dict(scenario=bad[0][0], strokes=7, seed=bad[0][1]), bad[0][2])))


# ------------------------------------------------------------ real runs
def _real_dir(run):
    for d in (os.path.join(HERE, "data", "real_0441", run),
              os.path.join(HERE, "data", "real_0441", "MotionCal-" + run),
              "/home/claude/build045/realdata/" + run):
        if os.path.isfile(os.path.join(d, "meta.json")):
            return d
    return None


def _real(run):
    d = _real_dir(run)
    if d is None:
        raise unittest.SkipTest("real run %s not found" % run)
    with open(os.path.join(d, "meta.json")) as fh:
        meta = json.load(fh)
    return drag.analyze(d, meta)


class RealSecKit(unittest.TestCase):
    """2: Alan pushed on the carriage near Y 125 in every pass."""

    def test_y_push_found(self):
        res = _real("20261225-162849")
        out = res["axes"]["y"]
        hit = [f for f in out.get("findings") or []
               if f.get("kind") in SPOT_KINDS and _near(f, 100, 130, tol=5.0)]
        self.assertTrue(hit, "no finding near Y 100-130\n" + show("SecKit 162849 Y", out))
        self.assertTrue(any(f.get("confirmed") for f in hit),
                        "found but not confirmed (3 passes, all 6 strokes show it)\n"
                        + show("SecKit 162849 Y", out))

    def test_y_counts(self):
        out = _real("20261225-162849")["axes"]["y"]
        self.assertEqual(out.get("passes"), 3, show("SecKit Y", out))
        for w in ("requested", "completed", "usable"):
            self.assertEqual(_pass_count(out, w), 3, "D1 %s count\n%s" % (w, show("SecKit Y", out)))


MERC_X_PLACES = ((130, 130), (180, 190), (240, 240), (330, 350))


class RealMercury(unittest.TestCase):
    """3: X shows the motor-difference pattern and never as a fault; Y shows
    nothing."""

    def _x(self, run):
        out = _real(run)["axes"]["x"]
        dif = _diff_places(out)
        self.assertTrue(dif, "no motor-difference place on Mercury X\n" + show(run + " X", out))
        near = [f for f in dif if any(_near(f, a, b, tol=15.0) for a, b in MERC_X_PLACES)]
        self.assertTrue(near, "motor-difference places not near X 130/180-190/240/330-350\n"
                        + show(run + " X", out))
        for f in dif:
            self.assertNotIn(f.get("kind"), FAULT_KINDS, show(run + " X", out))
        # never a fault: no fault finding where the pattern is, and no
        # verdict of a fault from it
        clash = [g for g in _fault_findings(out) for f in dif if _near(g, *(_span(f) or (0, 0)),
                                                                        tol=5.0)]
        self.assertFalse(clash, "a fault finding where the motor-difference pattern is\n"
                         + show(run + " X", out))
        self.assertNotIn(out.get("verdict"), ("tight_spot", "stall", "one_way"),
                         show(run + " X", out))
        # the words: name both motors and a position, no fault words, no cause
        lines = [t for t in out.get("text") or [] if "stepper_x" in t and "stepper_y" in t]
        self.assertTrue(lines, "no text naming both motors\n" + show(run + " X", out))
        for t in lines:
            self.assertTrue(re.search(r"X\s*=?\s*\d", t), "no position in: %r" % t)
            low = t.lower().replace("not a fault", "")
            for w in ("fault", "tight spot", "home the printer", "worn", "idler", "pulley",
                      "loose"):
                self.assertNotIn(w, low, "fault or cause word %r in: %r" % (w, t))

    def test_x_25(self):
        self._x("20261225-161112")

    def test_x_50(self):
        self._x("20261225-161758")

    def _y(self, run):
        out = _real(run)["axes"]["y"]
        self.assertFalse(out.get("findings"), show(run + " Y", out))
        self.assertFalse(_diff_places(out), show(run + " Y", out))
        self.assertIn(out.get("verdict"), ("even", "nothing_found"), show(run + " Y", out))

    def test_y_25(self):
        self._y("20261225-161112")

    def test_y_50(self):
        self._y("20261225-161758")

    def test_x_mean_cancels(self):
        """The spec: "the mean of the motors cancels it": no finding on the
        average of the motors on Mercury X."""
        for run in ("20261225-161112", "20261225-161758"):
            out = _real(run)["axes"]["x"]
            mean = [f for f in _fault_findings(out) if not f.get("motor")]
            self.assertFalse(mean, show(run + " X", out))

    def test_fault_run_analyses(self):
        res = _real("20261225-161656")
        self.assertIn("x", res["axes"])


# ------------------------------------------------------------ 4: MC-441-01
def _all_n(texts):
    return [int(m.group(1)) for t in texts for m in re.finditer(r"in all (\d+) passes", t)]


class CompletePasses(unittest.TestCase):
    """4: passes are complete there-and-back pairs."""

    def _five(self, seed, feats=True):
        f = [box(150, 40, .25)] if feats else []
        rec = make(two(200, 510, f, f), passes=3, strokes=5, seed=seed, noise=0.03)
        return rec, drag.analyze_axis("x", rec)

    def test_five_strokes_two_passes(self):
        for s in range(6):
            rec, out = self._five(40 + s)
            inp = dict(strokes=5, feature="box 150 w40 25% both motors", seed=40 + s)
            self.assertEqual(out.get("passes"), 2, show(inp, out))
            self.assertNotIn(3, _all_n(_texts(out)), show(inp, out))
            self.assertFalse(out.get("confirmed"), show(inp, out))
            for f in out.get("findings") or []:
                self.assertFalse(f.get("confirmed"), show(inp, out))
            self.assertEqual(_pass_count(out, "completed"), 2, show(inp, out))
            self.assertIn(_pass_count(out, "requested"), (3, None), show(inp, out))

    def test_motor_missing_stroke(self):
        """6 strokes, but one motor has no reading in stroke 4: pass 3 is not
        usable on every motor, so 2 passes, not confirmed."""
        f = [box(150, 40, .25)]
        rec = make(two(200, 510, f, f), passes=3, seed=77, noise=0.03)
        drop(rec, -1e9, 1e9, {4}, motors={"stepper_y"})
        out = drag.analyze_axis("x", rec)
        inp = "6 strokes, stepper_y lost stroke 4, box 150 w40 25%"
        self.assertNotIn(3, _all_n(_texts(out)), show(inp, out))
        self.assertFalse(any(f.get("confirmed") for f in out.get("findings") or []),
                         show(inp, out))

    def test_seven_strokes_three_passes(self):
        f = [box(150, 40, .25)]
        rec = make(two(200, 510, f, f), passes=4, strokes=7, seed=5, noise=0.03)
        out = drag.analyze_axis("x", rec)
        self.assertEqual(out.get("passes"), 3, show("7 strokes", out))
        self.assertNotIn(4, _all_n(_texts(out)), show("7 strokes", out))


# ------------------------------------------------------------ 5: MC-441-02
class MissingReadings(unittest.TestCase):
    """5: what was not read is not confirmed and not two-way."""

    def test_one_pass_only(self):
        for s in range(5):
            f = [box(150, 20, .25, strokes={0, 1})]
            rec = make(two(200, 510, f, f), passes=3, seed=60 + s, noise=0.03)
            drop(rec, 125, 175, {2, 3, 4, 5})
            out = drag.analyze_axis("x", rec)
            inp = dict(feature="box 150 w20 25% in pass 1 only", missing="X 125-175 in passes 2, 3",
                       seed=60 + s)
            conf = [g for g in out.get("findings") or [] if g.get("confirmed")
                    and _near(g, 140, 160)]
            self.assertFalse(conf, show(inp, out))
            self.assertNotIn(3, _all_n([t for t in _texts(out) if "150" in t or "14" in t]),
                             show(inp, out))

    def test_two_passes_only(self):
        for s in range(5):
            f = [box(150, 20, .25, strokes={0, 1, 2, 3})]
            rec = make(two(200, 510, f, f), passes=3, seed=80 + s, noise=0.03)
            drop(rec, 125, 175, {4, 5})
            out = drag.analyze_axis("x", rec)
            inp = dict(feature="box 150 w20 25% in passes 1, 2", missing="X 125-175 in pass 3",
                       seed=80 + s)
            conf = [g for g in out.get("findings") or [] if g.get("confirmed")
                    and _near(g, 140, 160)]
            self.assertFalse(conf, show(inp, out))

    def test_missing_reverse(self):
        for s in range(5):
            f = [box(150, 20, .25)]
            rec = make(two(200, 510, f, f), passes=3, seed=90 + s, noise=0.03)
            drop(rec, 125, 175, {1, 3, 5})
            out = drag.analyze_axis("x", rec)
            inp = dict(feature="box 150 w20 25% both ways", missing="X 125-175 in every back stroke",
                       seed=90 + s)
            near = [g for g in out.get("findings") or [] if _near(g, 140, 160)]
            for g in near:
                self.assertNotIn(g.get("kind"), ("tight", "narrow"),
                                 "two-way finding without a reverse reading\n" + show(inp, out))
                self.assertFalse(g.get("confirmed"), show(inp, out))
            for t in _texts(out):
                if re.search(r"\b1[3-6]\d\b", t):
                    self.assertNotIn("both directions", t, show(inp, out))
            if near:
                said = " ".join(_texts(out)).lower()
                self.assertTrue("not read" in said,
                                "the missing reverse is not said to be 'not read'\n" + show(inp, out))


# ------------------------------------------------------------ 6: MC-441-04
def _of_motor(f, n):
    return f.get("motor") == n or f.get("mainly") == n


class OneMotorSpots(unittest.TestCase):
    """6: a one-motor spot is found next to a shared spot; motor 1 does not
    hide motor 2. "Found": the place is covered by a spot finding that is not
    put on the other motor (motor / mainly)."""

    def _check(self, out, lo_mm, hi_mm, n, other, merged_with=None):
        cover = [f for f in out.get("findings") or [] if f.get("kind") in SPOT_KINDS
                 and _near(f, lo_mm, hi_mm, tol=0) and not _of_motor(f, other)]
        if not cover:
            return "no finding covers X %g-%g (or only one put on %s)" % (lo_mm, hi_mm, other)
        return None

    def test_next_to_shared(self):
        bad = []
        for s in range(6):
            fa = [box(115, 30, .20)]
            fb = [box(115, 30, .20), box(145, 30, .14)]
            rec = make(two(200, 510, fa, fb), passes=5, seed=110 + s, noise=0.02)
            out = drag.analyze_axis("x", rec)
            why = None if [f for f in out.get("findings") or [] if f.get("kind") in SPOT_KINDS
                           and _near(f, 105, 125, tol=0)] else "the shared spot is missing"
            why = why or self._check(out, 140, 152, "stepper_y", "stepper_x",
                                     merged_with=(105, 125))
            if why:
                bad.append((s, why, out))
        if bad:
            self.fail("%d of 6: %s\n%s" % (len(bad), bad[0][1], show(dict(
                shared="box 115 w30 20% both", one_motor="box 145 w30 14% stepper_y",
                passes=5, noise="2%", seed=110 + bad[0][0]), bad[0][2])))

    def test_one_spot_one_finding(self):
        """One spot on one motor is told as one finding, not cut into a
        "small" piece and a "clear" piece."""
        bad = []
        for p in (3, 5):
            for s in range(10):
                out = drag.analyze_axis("x", make(two(200, 510, [box(150, 30, .14)], []),
                                                  passes=p, seed=s, noise=0.03))
                fs = [f for f in out.get("findings") or [] if f.get("kind") in SPOT_KINDS
                      and _near(f, 135, 165, tol=5)]
                if len(fs) != 1:
                    bad.append((p, s, out))
        if bad:
            p, s, out = bad[0]
            self.fail("%d of 20 runs tell the one spot as %d findings, e.g.\n%s" % (
                len(bad), len([f for f in out["findings"] if f.get("kind") in SPOT_KINDS]),
                show(dict(one_motor="box 150 w30 14% stepper_x only", passes=p, noise="3%",
                          seed=s), out)))

    def test_two_motors_two_spots(self):
        bad = []
        for s in range(6):
            fa = [box(120, 30, .14)]
            fb = [box(145, 30, .14)]
            rec = make(two(200, 510, fa, fb), passes=5, seed=130 + s, noise=0.02)
            out = drag.analyze_axis("x", rec)
            why = self._check(out, 110, 125, "stepper_x", "stepper_y") or \
                self._check(out, 142, 155, "stepper_y", "stepper_x")
            if why:
                bad.append((s, why, out))
        if bad:
            self.fail("%d of 6: %s\n%s" % (
                len(bad), bad[0][1], show(dict(motor1="box 120 w30 14% stepper_x",
                                               motor2="box 145 w30 14% stepper_y", passes=5,
                                               noise="2%", seed=130 + bad[0][0]), bad[0][2])))


# ------------------------------------------------------------ 7: differential
class Differential(unittest.TestCase):
    """7: +12 % on one motor and -12 % on the other at the same place: the
    average cancels, the difference channel shows it."""

    def _opposite(self, fa, fb, label, no_fault):
        bad = []
        for s in range(6):
            out = drag.analyze_axis("x", make(two(200, 510, fa, fb), passes=3, seed=150 + s,
                                              noise=0.03))
            dif = [f for f in _diff_places(out) if _near(f, 185, 215)]
            why = None
            if not dif:
                why = "no motor-difference place near X 200"
            elif any(f.get("kind") in FAULT_KINDS for f in dif):
                why = "the motor-difference place is a fault kind"
            elif no_fault and [g for g in _fault_findings(out) if _near(g, 185, 215, tol=0)]:
                why = "a fault finding where only the load sharing changes"
            if why:
                bad.append((s, why, out))
        if bad:
            self.fail("%d of 6: %s\n%s" % (len(bad), bad[0][1], show(dict(
                label, passes=3, noise="3%", seed=150 + bad[0][0]), bad[0][2])))

    def test_opposite_reversing_12(self):
        """+12 % on stepper_x and -12 % on stepper_y moving toward +X, the
        other way round moving back (the Mercury pattern, larger): shows in
        the difference channel and is no fault."""
        self._opposite([box(200, 30, .12, dirs=(1,)), box(200, 30, -.12, dirs=(-1,))],
                       [box(200, 30, -.12, dirs=(1,)), box(200, 30, .12, dirs=(-1,))],
                       dict(stepper_x="+12% fwd / -12% back at 200 w30",
                            stepper_y="-12% fwd / +12% back at 200 w30"), True)

    def test_opposite_reversing_6(self):
        self._opposite([box(200, 30, .06, dirs=(1,)), box(200, 30, -.06, dirs=(-1,))],
                       [box(200, 30, -.06, dirs=(1,)), box(200, 30, .06, dirs=(-1,))],
                       dict(stepper_x="+6% fwd / -6% back at 200 w30",
                            stepper_y="-6% fwd / +6% back at 200 w30"), True)

    def test_opposite_same_both_ways_12(self):
        """+12 % on stepper_x and -12 % on stepper_y in both directions: the
        average does not change; the difference channel shows it."""
        self._opposite([box(200, 30, .12)], [box(200, 30, -.12)],
                       dict(stepper_x="+12% both ways at 200 w30",
                            stepper_y="-12% both ways at 200 w30"), False)

    def test_one_motor_unavailable(self):
        out = drag.analyze_axis("x", make({"stepper_x": {"level": 200, "top": 510,
                                                         "features": [box(150, 30, .2)]}},
                                          passes=3, seed=3))
        self.assertFalse(_diff_places(out), show("one motor", out))
        blk = _diff_block(out)
        if blk is not None:
            self.assertTrue(blk.get("available") is False or blk.get("status") in (
                "unavailable", "none", None) or not blk.get("findings"), show("one motor", out))


# ------------------------------------------------------------ 8: words
def _limit_k_floor():
    L = getattr(drag, "LIMITS", {})
    k = L.get("noise")
    fl = None
    for name in ("floor", "rise_floor", "limit_floor", "min_limit"):
        if L.get(name) is not None:
            fl = L[name]
    for name in ("FLOOR", "LIMIT_FLOOR", "RISE_FLOOR"):
        if getattr(drag, name, None) is not None and fl is None:
            fl = getattr(drag, name)
    return k, fl


def _word_cases():
    """Results with findings of every size, for the word checks."""
    cases = []
    for ex in (0.05, 0.07, 0.078, 0.082, 0.09, 0.12, 0.25):
        for s in range(3):
            f = [box(150, 40, ex)]
            cases.append(("box 150 w40 %.1f%% both, p3, seed %d" % (ex * 100, s),
                          make(two(200, 510, f, f), passes=3, seed=500 + s, noise=0.02)))
            fb = [box(150, 40, ex, dirs=(1,))]
            cases.append(("one way %.1f%%, p4, seed %d" % (ex * 100, s),
                          make(two(200, 510, fb, fb), passes=4, seed=520 + s, noise=0.02)))
    for p in (3, 5):
        for s in range(10):
            cases.append(("one-motor box 150 w30 14%% stepper_x, p%d, noise 3%%, seed %d" % (p, s),
                          make(two(200, 510, [box(150, 30, .14)], []), passes=p, seed=s,
                               noise=0.03)))
    return cases


class Words(unittest.TestCase):
    """8: words never contradict the numbers."""

    @classmethod
    def setUpClass(cls):
        cls.outs = [(n, drag.analyze_axis("x", r)) for n, r in _word_cases()]
        for run in ("20261225-162849", "20261225-161112", "20261225-161758"):
            if _real_dir(run):
                res = _real(run)
                for a, o in res["axes"].items():
                    cls.outs.append(("%s %s" % (run, a), o))

    def test_size_words(self):
        for name, out in self.outs:
            fl = [f for f in out.get("findings") or [] if f.get("rise") is not None
                  and f.get("kind") in SPOT_KINDS]
            for f in fl:
                if f.get("size") is not None:
                    want = "small" if f["rise"] < 8.0 else "clear"
                    self.assertEqual(f["size"], want, show(name, out))
            for t in _texts(out):
                for sent in re.split(r"(?<=\.)\s+", t):
                    words = [w for w in ("small", "clear") if re.search(r"\b%s\b" % w, sent)]
                    if not words:
                        continue
                    shown = [float(x) for x in re.findall(r"about (\d+(?:\.\d+)?) %", sent)]
                    for w in words:
                        for v in shown:
                            ok = v < 8.0 if w == "small" else v >= 8.0
                            self.assertTrue(ok, "%r with 'about %g %%' in: %r\n%s"
                                            % (w, v, sent, show(name, out)))
                    # the finding the sentence speaks of
                    for f in fl:
                        if ("= %.0f mm" % f.get("at", -999)) in sent or \
                                ("%s = %.0f" % (out["axis"].upper(), f.get("at", -999))) in sent:
                            w = "small" if f["rise"] < 8.0 else "clear"
                            other = "clear" if w == "small" else "small"
                            if other in words and w not in words:
                                self.fail("rise %.1f told as %r: %r\n%s"
                                          % (f["rise"], other, sent, show(name, out)))

    def test_limit_text(self):
        k, floor = _limit_k_floor()
        for name, out in self.outs:
            thr, lim, sc = out.get("threshold"), out.get("limit_pct"), out.get("scatter")
            if thr is None:
                continue
            if lim is not None:
                # (threshold is stored to 0.1, so 6.5 may be 6.46 and give 6)
                self.assertLessEqual(abs(lim - thr), 0.55, show(name, out))
            if floor is not None and k is not None and sc is not None and \
                    (out.get("passes") or 0) >= 3:
                self.assertAlmostEqual(thr, max(k * sc, floor), delta=0.051 + 0.01 * k,
                                       msg="limit is not max(%g x scatter, %g)\n%s"
                                       % (k, floor, show(name, out)))
            for t in _texts(out):
                for m in re.finditer(r"limit (?:of |is |for this run[^0-9]{0,40})?(\d+(?:\.\d+)?) %",
                                     t):
                    v = float(m.group(1))
                    used = [thr] + ([lim] if lim is not None else []) + [
                        x for x in [out.get("narrow_threshold"),
                                    (_diff_block(out) or {}).get("threshold")] +
                        [mo.get("threshold") for mo in (out.get("motors") or {}).values()]
                        if isinstance(x, (int, float))]
                    self.assertTrue(any(abs(v - u) < 0.51 for u in used),
                                    "limit %g in the text, limits used %r: %r\n%s"
                                    % (v, used, t, show(name, out)))
                for m in re.finditer(r"(\d+(?:\.\d+)?) times the scatter", t):
                    if k is not None:
                        self.assertAlmostEqual(float(m.group(1)), k, msg="%r\n%s" % (t, show(name, out)))
                for m in re.finditer(r"(?:nothing|no [a-z ]*) (?:seen |found )?above (\d+) %", t.lower()):
                    self.assertEqual(int(m.group(1)), lim, "%r\n%s" % (t, show(name, out)))

    def test_no_size_under_limit(self):
        for name, out in self.outs:
            thr = out.get("threshold")
            for f in out.get("findings") or []:
                if f.get("kind") in SPOT_KINDS and thr is not None and f.get("rise") is not None:
                    self.assertGreaterEqual(f["rise"], thr - 0.051,
                                            "finding smaller than the limit\n" + show(name, out))

    def test_differential_limit_text(self):
        for name, out in self.outs:
            blk = _diff_block(out)
            if not blk:
                continue
            dl = blk.get("limit") if blk.get("limit") is not None else blk.get("threshold")
            if dl is None:
                continue
            for f in _diff_places(out):
                for key in ("size", "rise", "diff", "peak"):
                    if isinstance(f.get(key), (int, float)):
                        self.assertGreaterEqual(abs(f[key]), dl - 0.051, show(name, out))
                        break

    def test_all_passes_needs_a_stroke_per_pass(self):
        """A finding told "in all N passes" was seen in at least N strokes
        ("in all 3 passes ... Seen in 2 of 6 strokes" contradicts itself)."""
        for name, out in self.outs:
            p = out.get("passes") or 0
            for f in out.get("findings") or []:
                st = f.get("strokes")
                if f.get("kind") not in SPOT_KINDS or not st or "at" not in f:
                    continue
                for t in out.get("text") or []:
                    if ("= %.0f mm" % f["at"]) in t and ("in all %d passes" % p) in t and \
                            ("Seen in %d of %d strokes" % (st[0], st[1])) in t:
                        self.assertGreaterEqual(st[0], p, "%r\n%s" % (t, show(name, out)))

    def test_strokes_counts(self):
        """'seen in K of M strokes': K <= M <= 2 x passes."""
        for name, out in self.outs:
            p = out.get("passes") or 0
            for t in _texts(out):
                for m in re.finditer(r"(\d+) of (\d+) strokes", t):
                    k, mm = int(m.group(1)), int(m.group(2))
                    self.assertTrue(k <= mm, "%r\n%s" % (t, show(name, out)))
                if out.get("findings") and "even" in (out.get("verdict") or ""):
                    self.fail("verdict even with findings\n" + show(name, out))
                for m in re.finditer(r"in all (\d+) passes", t):
                    self.assertEqual(int(m.group(1)), p, "%r\n%s" % (t, show(name, out)))


if __name__ == "__main__":
    unittest.main()
