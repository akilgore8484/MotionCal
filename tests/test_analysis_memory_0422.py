"""0.42.2: the analysis needs far less memory and gives the same numbers.

What is checked: the results of a shaper search share one array of frequency
bins, the cache of response curves has a limit and drops the least recently
used ones, recordings are loaded one at a time, and none of it changes a
number (compared with the plain way of working everything out, bit for bit).
"""
import collections
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import weakref

import numpy as np

from motioncal import runs
from motioncal.analysis import (axesmap, belts, experimental, shaper_fit,
                                spectrum, sweepmap, vibrations)

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECKOUTS = [p for p in (os.environ.get("KLIPPER", "/home/claude/ref/klipper"),
                         os.environ.get("KALICO", "/tmp/kalico_src/be"))
             if os.path.exists(os.path.join(p, "klippy", "extras",
                                            "shaper_calibrate.py"))]
FS = 3200.


def sweep(f0, seed, seconds=16., rate=FS):
    """A short sweep through a resonance at f0 (and one at 1.5 x f0)."""
    rng = np.random.default_rng(seed)
    t = 100. + np.arange(int(seconds * rate)) / rate
    f = 5. + 8. * (t - 100.)
    ph = 2 * np.pi * np.cumsum(f) / rate
    x = np.sin(ph) * 9000. * (np.exp(-(f - f0) ** 2 / 60.)
                              + .4 * np.exp(-(f - 1.5 * f0) ** 2 / 90.))
    n = rng.normal(0, 40., (len(t), 3))
    return t, (np.column_stack([x, .5 * x, .1 * x + 9806.]) + n).astype(np.float32)


def info(axis, chip="chip", rep=1, **kw):
    return dict({"chip": chip, "axis": axis, "repeat": rep, "fmin": 5.,
                 "fmax": 133., "accel_per_hz": 75., "hz_per_sec": 8.}, **kw)


def new_run(meta=None):
    d = os.path.join(tempfile.mkdtemp(), "runs", "20261224-080000")
    os.makedirs(os.path.join(d, runs.RAW))
    runs.write_json(os.path.join(d, "meta.json"), dict(
        {"run_id": "20261224-080000", "tests": [], "done": [], "warnings": [],
         "errors": []}, **(meta or {})))
    return d


def drop_run(d):
    shutil.rmtree(os.path.dirname(os.path.dirname(d)))


def save(d, name, t, xyz, inf, **more):
    runs.save_npz(os.path.join(d, runs.RAW, name),
                  dict({"t": t, "xyz": xyz}, **more), inf)


def stored(o):
    """As it goes into results.json."""
    return json.dumps(runs.clean(o), default=runs._json_default)


# ---------------------------------------------------------------- the cache
class Cache(unittest.TestCase):
    def setUp(self):
        self.kept = shaper_fit.CURVES_HELD, shaper_fit.CACHE_CURVES
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shaper_fit.CURVES_HELD, shaper_fit.CACHE_CURVES = self.kept
        shutil.rmtree(self.dir)

    def test_the_file_never_wants_more_than_memory_holds(self):
        self.assertGreaterEqual(shaper_fit.CURVES_HELD, 2 * shaper_fit.CACHE_CURVES)

    def test_limit_and_order(self):
        shaper_fit.CURVES_HELD = 4
        c = shaper_fit.FitCache(None, "x" * 40)
        for i in range(4):
            c.put("k%d" % i, np.full(3, float(i)))
        self.assertEqual(list(c.curves), ["k0", "k1", "k2", "k3"])
        got = c.get("k0", True)                 # used again: now the newest
        self.assertEqual(got.tolist(), [0., 0., 0.])
        c.put("k4", np.full(3, 4.))
        self.assertEqual(list(c.curves), ["k2", "k3", "k0", "k4"])
        self.assertIs(c.get("k1", True), shaper_fit._MISSING)
        # putting one that is there does not push another one out
        c.put("k3", np.full(3, 3.))
        self.assertEqual(len(c.curves), 4)
        # what comes out is a copy: writing to it changes nothing
        c.get("k2", True)[:] = 9.
        self.assertEqual(c.get("k2", True).tolist(), [2., 2., 2.])

    def test_single_numbers_have_no_limit(self):
        shaper_fit.CURVES_HELD = 4
        c = shaper_fit.FitCache(None, "x" * 40)
        for i in range(50):
            c.put("s%d" % i, float(i))
        self.assertEqual(len(c.scalars), 50)

    def test_the_file_is_the_same_as_without_a_limit(self):
        shaper_fit.CACHE_CURVES = 6
        rng = np.random.default_rng(1)
        asked = [int(x) for x in rng.integers(0, 25, 400)]
        files = []
        for held in (6, 9, 10 ** 9):
            shaper_fit.CURVES_HELD = held
            c = shaper_fit.FitCache(os.path.join(self.dir, str(held)), "y" * 40)
            for k in asked:
                if c.get("c%d" % k, True) is shaper_fit._MISSING:
                    c.put("c%d" % k, np.arange(5) * float(k))
            c.save()
            with np.load(c.path, allow_pickle=False) as z:
                files.append((z["ck"].tolist(), [z["c%d" % i].tolist()
                                                 for i in range(6)]))
        self.assertEqual(files[0], files[2])
        self.assertEqual(files[1], files[2])


# ---------------------------------------------------------------- the search
def figures(r):
    return (r.name, float(r.freq), float(r.vibrs), float(r.smoothing),
            float(r.score), float(r.max_accel))


def check_scan(path):
    """In a process of its own: both firmwares have modules of one name."""
    k = shaper_fit.KlipperFit(path)
    real = k.cal_mod.CalibrationResult
    t, xyz = sweep(52., 1)
    cd = k.psd(t, xyz)
    old = k.cal.calc_freq_response(*(["data"] if k._psd_named else []) + [
        np.column_stack([np.asarray(t, float), np.asarray(xyz, float)])])
    assert old.psd_sum.tobytes() == cd.psd_sum.tobytes()
    assert old.freq_bins.tobytes() == cd.freq_bins.tobytes()
    cd.normalize_to_frequencies()
    names = [n for n in ("mzv", "ei", "smooth_mzv") if k.has(n)]
    args = dict(shapers=names, damping_ratio=.07, scv=5.,
                shaper_freqs=(None, 90., .5), max_freq=180.)
    # what the firmware makes of it on its own, every result noted
    made = []

    def note(*a, **kw):
        made.append(real(*a, **kw))
        return made[-1]
    k.cal_mod.CalibrationResult = note
    try:
        best, picks = k.cal.find_best_shaper(cd, **args)
    finally:
        k.cal_mod.CalibrationResult = real
    b2, p2, curves = k.scan(cd, names, .07, 5., (None, 90., .5), 180.)
    assert k.cal_mod.CalibrationResult is real
    assert "fit_shaper" not in vars(k.cal)
    assert figures(best) == figures(b2)
    assert [figures(p) for p in picks] == [figures(p) for p in p2]
    # the picks are results of the search, not copies beside them
    for p in p2:
        assert any(p is r for r in curves[p.name])
    want = collections.OrderedDict()
    for r in made:
        want.setdefault(r.name, []).append(r)
    assert sorted(want) == sorted(curves)
    for n, rs in want.items():
        assert [figures(r) for r in rs] == [figures(r) for r in curves[n]]
        assert all(r.vals is None for r in curves[n])
    if "freq_bins" in real._fields:
        flat = [r for rs in curves.values() for r in rs]
        one = flat[0].freq_bins
        assert all(r.freq_bins is one for r in flat)
        assert not one.flags.writeable
        for r in made:
            assert r.freq_bins.tobytes() == one.tobytes()
            assert r.freq_bins.dtype == one.dtype
    # one shaper on its own still has its curve (the shaper in use)
    s = shaper_fit.score_shaper(k, cd, "mzv", 50., .07, 5., 180.)
    assert len(s["response"]) == len(s["response_freqs"]) > 50
    return names


def plain_run(path, d):
    """analyze_run without the limits: every curve kept, everywhere."""
    kept = shaper_fit.CURVES_HELD, shaper_fit._without_curve
    try:
        shaper_fit.CURVES_HELD = 10 ** 9
        shaper_fit._without_curve = lambda r: r
        return runs.analyze_run(d, path)
    finally:
        shaper_fit.CURVES_HELD, shaper_fit._without_curve = kept


def check_run(path):
    """A small run with every kind of sweep: the same results and report."""
    meta = {"discovery": {
        "limits": {"square_corner_velocity": 5., "max_accel": 9000.},
        "input_shaper": {"shaper_type_x": "mzv", "shaper_freq_x": 50.}},
        "bedmap": {"points": [[10, 10], [90, 90]], "axes": ["x"]}}
    out = []
    for f in (lambda d: runs.analyze_run(d, path), lambda d: plain_run(path, d)):
        d = new_run(meta)
        try:
            for i, chip in enumerate(("one", "two")):
                save(d, "shaper_x_%s.npz" % chip, *sweep(50. + i, i),
                     inf=info("x", chip))
            for i, a in enumerate("ab"):
                save(d, "shaper_%s_one.npz" % a, *sweep(60. + i, 5 + i),
                     inf=info(a, "one"))
            for i in range(2):
                save(d, "bedmap%d_x_one.npz" % i, *sweep(50. + i, 7 + i),
                     inf=info("x", "one"))
            r = f(d)
            assert not r["errors"], r["errors"]
            assert not r["experimental"].get("errors"), r["experimental"]
            assert len(r["shaper"]["tests"]) == 2 and r["shaper"].get("both")
            assert r["belts"]["one"]["spectrum"] == "klipper"
            assert r["experimental"]["bedmap"]["axes"]["x"]["one"]["pick"]
            res = runs.read_json(os.path.join(d, "results.json"))
            res.pop("analyzed")
            with open(os.path.join(d, "report.html"), encoding="utf-8") as g:
                out.append((json.dumps(res), g.read()))
        finally:
            drop_run(d)
    assert out[0][0] == out[1][0]
    assert out[0][1] == out[1][1]
    return "same"


@unittest.skipUnless(CHECKOUTS, "no Klipper checkout")
class Search(unittest.TestCase):
    def in_its_own_process(self, what):
        for path in CHECKOUTS:
            p = subprocess.run(
                [sys.executable, "-c", "import sys; from tests."
                 "test_analysis_memory_0422 import %s as f; "
                 "print(f(sys.argv[1]))" % what, path],
                cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=900)
            self.assertEqual(p.returncode, 0,
                             "%s: %s" % (path, p.stderr.decode()[-2500:]))

    def test_one_copy_of_the_bins_and_the_same_figures(self):
        self.in_its_own_process("check_scan")

    def test_a_whole_run_gives_the_same_numbers(self):
        self.in_its_own_process("check_run")


# ------------------------------------------------------- one recording at a time
class OneAtATime(unittest.TestCase):
    """load_npz is watched: when a recording is loaded, none of the earlier
    ones may still be held."""
    def setUp(self):
        self.d = new_run()
        self.load = runs.load_npz
        self.alive, self.most, self.loads = [], 0, 0

        def watched(path):
            held = sum(1 for r in self.alive if r() is not None)
            data, inf = self.load(path)
            self.alive += [weakref.ref(data["xyz"])]
            self.most = max(self.most, held + 1)
            self.loads += 1
            return data, inf
        runs.load_npz = watched

    def tearDown(self):
        runs.load_npz = self.load
        drop_run(self.d)

    def one_at_a_time(self, loads):
        self.assertEqual(self.loads, loads)
        self.assertEqual(self.most, 1)

    def belt_run(self):
        rec = {}
        for n, (a, rep) in enumerate([("a", 1), ("a", 2), ("b", 1), ("b", 2)]):
            t, xyz = sweep(60. + (a == "b") + .1 * rep, n)
            if (a, rep) == ("b", 2):        # 0.2 s missing: _capture says so
                keep = (t < 107.) | (t > 107.2)
                t, xyz = t[keep], xyz[keep]
            inf = info(a, "chip", rep)
            save(self.d, "shaper_%s_chip%s.npz" % (a, "_r2" if rep > 1 else ""),
                 t, xyz, inf)
            rec[(a, rep)] = (t, xyz, inf)
        # an input shaper recording beside them: not loaded for the belts
        save(self.d, "shaper_x_chip.npz", *sweep(50., 9), inf=info("x"))
        return rec

    def by_hand(self, rec, kfit):
        """The belts worked out the plain way, all recordings held."""
        got = {}
        for (a, rep), (t, xyz, inf) in sorted(rec.items()):
            u = np.array((1., 1., 0.) if a == "a" else (1., -1., 0.)) / math.sqrt(2)
            t, xyz, _ = runs.sweep_capture(t, xyz, dict(inf))
            xyz = np.asarray(xyz, float)
            rate = (len(t) - 1) / (t[-1] - t[0])
            if kfit is not None:
                cd = kfit.psd(t, xyz)
                f, tot = cd.freq_bins, cd.psd_sum
                al = kfit.cal._psd(xyz @ u, rate, 2 * (len(f) - 1))[1]
            else:
                f, al = spectrum.welch_psd(xyz @ u, rate, window_seconds=.6)
                tot = sum(spectrum.welch_psd(xyz[:, i], rate, window_seconds=.6)[1]
                          for i in range(3))
            got.setdefault(a, []).append((f, tot, al))
        a, b = got["b"], got["a"]
        r = belts.combine([x[:2] for x in a], [x[:2] for x in b], fmin=5., fmax=133.)
        n = min(len(a[0][0]), len(b[0][0]))
        sel = (a[0][0][:n] >= 5.) & (a[0][0][:n] <= 133.)
        return r, a[0][2][:n][sel], b[0][2][:n][sel]

    def check_belts(self, path, kfit, method):
        rec = self.belt_run()
        r = runs.analyze_belts(self.d, {}, path)["chip"]
        self.one_at_a_time(4)
        self.assertEqual(r["spectrum"], method)
        self.assertEqual(r["repeats"], 2)
        want, la, lb = self.by_hand(rec, kfit)
        for k, v in want.items():
            if k not in ("notes", "hints"):
                self.assertEqual(stored(r[k]), stored(v), k)
        self.assertEqual(r["directional"]["psd_a"].tobytes(), la.tobytes())
        self.assertEqual(r["directional"]["psd_b"].tobytes(), lb.tobytes())
        # file b = belt A, its second run lost samples
        self.assertEqual([(c["belt"], c["run"]) for c in r["captures"]], [("A", 2)])
        self.assertTrue(r["captures"][0]["lost"])
        self.assertTrue(r["capture_notes"])

    @unittest.skipUnless(CHECKOUTS, "no Klipper checkout")
    def test_belts(self):
        self.check_belts(CHECKOUTS[0], shaper_fit.KlipperFit(CHECKOUTS[0]),
                         "klipper")

    def test_belts_without_the_firmware(self):
        real = shaper_fit.KlipperFit.__init__

        def none(self, path):
            raise FileNotFoundError("none here")
        shaper_fit.KlipperFit.__init__ = none
        try:
            self.check_belts("/nowhere", None, "motioncal")
        finally:
            shaper_fit.KlipperFit.__init__ = real

    def test_sweep_maps_and_coupling(self):
        rec = self.belt_run()
        save(self.d, "shaper_y_chip.npz", *sweep(52., 10), inf=info("y"))
        m = runs.analyze_sweep_maps(self.d, {})
        self.one_at_a_time(6)
        t, xyz, _ = rec[("a", 1)]
        for a in (xyz, np.asarray(xyz, float)):     # stored or double: the same
            self.assertEqual(m["a|chip|1"]["data"],
                             sweepmap.compute(t, a, 133.)["data"])
        self.loads = 0
        self.assertEqual(len(experimental.coupling(self.d)), 2)
        self.one_at_a_time(6)

    def vib_run(self):
        rng = np.random.default_rng(4)
        want = {}
        for i in range(8):
            chip, ang = ("one", "two")[i % 2], (45., 135., 0., 90.)[i // 2]
            t = 10. + np.arange(int(4 * FS)) / FS
            segs, x = [], rng.normal(0, 50., (len(t), 3))
            for k in range(8):
                v = 50. + 25. * k
                on = (t >= 10. + .5 * k) & (t < 10.45 + .5 * k)
                x[on, 0] += 800. * np.sin(2 * np.pi * v * t[on])
                segs.append({"speed": v, "cruise": [10. + .5 * k, 10.45 + .5 * k]})
            x = x.astype(np.float32)
            inf = {"chip": chip, "angle": ang, "kinematics": "corexy", "segs": segs}
            save(self.d, "vib_%02d_%s.npz" % (i, chip), t, x, inf)
            x = np.asarray(x, float)
            for s in segs:
                a, b = vibrations.segment(t, x, *s["cruise"])
                want.setdefault(chip, []).append(
                    {"angle": ang, "speed": s["speed"], "t": a, "xyz": b})
        return want

    def test_vibrations(self):
        want = self.vib_run()
        r = runs.analyze_vibrations(self.d, {})
        self.one_at_a_time(8)
        self.assertEqual(list(r), ["one", "two"])
        for chip, passes in want.items():
            self.assertEqual(stored(r[chip]["single"]),
                             stored(vibrations.analyze("corexy", passes)))

    def test_vibration_sources(self):
        self.vib_run()
        meta = {"discovery": {"kinematics": "corexy", "steppers": {"stepper_x": {
            "electrical_period_mm": .8, "rotation_distance": 40.}}}}
        r = experimental.sources(self.d, meta)
        self.one_at_a_time(8)
        # both sensors, the two directions in which one motor turns
        self.assertEqual([(x["chip"], x["angle"]) for x in r],
                         [("one", 135.), ("one", 45.), ("two", 135.),
                          ("two", 45.)])
        self.assertTrue(all(len(x["speeds"]) == 4 for x in r))

    def test_ringing(self):
        rng = np.random.default_rng(3)
        for i, typ in enumerate((None, "zv", "mzv")):
            for rnd in (1, 2):
                t = np.arange(int(2 * FS)) / FS
                x = rng.normal(0, 20., (len(t), 3))
                for e in (.5, 1., 1.5):
                    on = t >= e
                    x[on, 0] += (3000. / (1 + 3 * i) * np.exp(-30 * (t[on] - e))
                                 * np.sin(2 * np.pi * 60 * (t[on] - e)))
                save(self.d, "ring_x_%02d_r%d_chip.npz" % (i, rnd), t,
                     x.astype(np.float32),
                     {"axis": "x", "chip": "chip", "index": i, "round": rnd,
                      "config": {"name": str(typ), "type": typ,
                                 "freq": 30. * i},
                      "ends": [.5, 1., 1.5], "quiet": [0., .4]})
        r = experimental.ringing(self.d, {})["x"]["chip"]
        self.one_at_a_time(6)
        # the window starts after the longest shaper, as before
        self.assertEqual(r["window"][0], round(1.6 / 30. + .005, 3))
        self.assertEqual(len(r["rows"]), 3)
        self.assertGreater(r["rows"][0]["left_pct"], 2 * r["rows"][1]["left_pct"])


class SmallParts(unittest.TestCase):
    def test_recording_info_alone(self):
        d = new_run()
        try:
            t, xyz = sweep(50., 1, seconds=1.)
            save(d, "shaper_x_chip.npz", t, xyz, info("x", note="a"))
            p = os.path.join(d, runs.RAW, "shaper_x_chip.npz")
            self.assertEqual(runs.load_info(p), runs.load_npz(p)[1])
        finally:
            drop_run(d)

    def test_table_is_what_the_firmware_got_before(self):
        t, xyz = sweep(50., 1, seconds=1.)
        for a in (xyz, np.asarray(xyz, float), xyz.tolist()):
            new = shaper_fit.table(t, a)
            old = np.column_stack([np.asarray(t, float), np.asarray(a, float)])
            self.assertEqual((new.dtype, new.shape, new.strides, new.tobytes()),
                             (old.dtype, old.shape, old.strides, old.tobytes()))
            self.assertFalse(np.shares_memory(new, xyz))

    def test_samples_at_full_scale_are_counted_as_before(self):
        t, xyz = sweep(50., 1, seconds=1.)
        lim = .98 * axesmap.FULL_SCALE
        xyz[5, 0], xyz[9, 1], xyz[9, 2] = 1.01 * lim, -1.01 * lim, .999 * lim
        xyz[20, 2] = lim                # the nearest single-precision number
        want = int(np.sum(np.abs(np.asarray(xyz, float)) > lim))
        self.assertGreaterEqual(want, 2)
        for a in (xyz, np.asarray(xyz, float)):
            self.assertEqual(axesmap.health(t, a)["saturated"], want)
        self.assertEqual(axesmap.health(t, xyz, still=True),
                         axesmap.health(t, np.asarray(xyz, float), still=True))


if __name__ == "__main__":
    unittest.main()
