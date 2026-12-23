"""Experimental analyses (0.30.0) on synthetic recordings with known answers."""
import json
import math
import os
import shutil
import tempfile
import unittest

import numpy as np

from motioncal import runs, trends
from motioncal.analysis import experimental as ex

FS = 3200.0


def mode_response(acc, f0, zeta, fs=FS):
    """Toolhead acceleration for a commanded acceleration through one lightly
    damped mode (second-order low-pass), bilinear transform, numpy loop."""
    w = 2 * fs * math.tan(math.pi * f0 / fs)
    k = 2 * fs
    a0 = k * k + 2 * zeta * w * k + w * w
    b = np.array([w * w, 2 * w * w, w * w]) / a0
    a = np.array([1.0, (2 * w * w - 2 * k * k) / a0, (k * k - 2 * zeta * w * k + w * w) / a0])
    y = np.zeros_like(acc)
    x1 = x2 = y1 = y2 = 0.0
    for i, x in enumerate(acc):
        v = b[0] * x + b[1] * x1 + b[2] * x2 - a[1] * y1 - a[2] * y2
        x2, x1, y2, y1 = x1, x, y1, v
        y[i] = v
    return y


def zv(freq, zeta):
    K = math.exp(-zeta * math.pi / math.sqrt(1 - zeta * zeta))
    td = 1 / (freq * math.sqrt(1 - zeta * zeta))
    return [1 / (1 + K), K / (1 + K)], [0.0, 0.5 * td]


def zv_residual(fset, zset, f0, z0):
    """Analytic remaining vibration of mode (f0, z0) under a ZV shaper."""
    A, T = zv(fset, zset)
    w = 2 * math.pi * f0
    wd = w * math.sqrt(1 - z0 * z0)
    tn = T[-1]
    c = sum(a * math.exp(-z0 * w * (tn - t)) * math.cos(wd * t) for a, t in zip(A, T))
    s = sum(a * math.exp(-z0 * w * (tn - t)) * math.sin(wd * t) for a, t in zip(A, T))
    return math.hypot(c, s)


def shape(acc, A, T, fs=FS):
    k = np.zeros(int(round(T[-1] * fs)) + 1)
    for a, t in zip(A, T):
        k[int(round(t * fs))] += a
    return np.convolve(acc, k)[:len(acc)]


class Ringing(unittest.TestCase):
    F0, Z0 = 70.0, 0.08

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.tmp, runs.RAW))

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _record(self, idx, cfg, rnd, rng):
        # 10 strokes: 20 mm at 10000 mm/s^2 and 200 mm/s, 0.25 s still after each
        acc = [np.zeros(int(0.4 * FS))]
        ends = []
        t = 0.4
        for i in range(10):
            sgn = 1 if i % 2 == 0 else -1
            na, nc = int(0.02 * FS), int(0.08 * FS)
            s = np.concatenate([np.full(na, sgn * 1e4), np.zeros(nc), np.full(na, -sgn * 1e4)])
            acc.append(s)
            t += len(s) / FS
            ends.append(t)
            acc.append(np.zeros(int(0.25 * FS)))
            t += 0.25
        acc = np.concatenate(acc)
        if cfg["type"]:
            acc = shape(acc, *zv(cfg["freq"], 0.08))
        y = mode_response(acc, self.F0, self.Z0) + rng.normal(0, 100.0, len(acc))
        tt = np.arange(len(acc)) / FS
        xyz = np.stack([y, rng.normal(0, 100, len(y)), 9806 + rng.normal(0, 100, len(y))], 1)
        runs.save_npz(os.path.join(self.tmp, runs.RAW, "ring_x_%02d_r%d_chip.npz" % (idx, rnd)),
                      {"t": tt, "xyz": xyz.astype(np.float32)},
                      {"axis": "x", "config": cfg, "index": idx, "round": rnd,
                       "ends": ends, "quiet": [0.0, 0.4], "chip": "chip"})

    def test_measured_ringing_matches_the_shaper_maths(self):
        rng = np.random.default_rng(3)
        cfgs = [{"name": "off", "type": None, "freq": 0.0},
                {"name": "zv 70", "type": "zv", "freq": 70.0},
                {"name": "zv 80", "type": "zv", "freq": 80.0}]
        for rnd in (1, 2):
            for i, c in enumerate(cfgs):
                self._record(i, c, rnd, rng)
        r = ex.ringing(self.tmp, {})["x"]["chip"]
        rows = {row["config"]["name"]: row for row in r["rows"]}
        self.assertAlmostEqual(rows["off"]["left_pct"], 100.0, places=6)
        self.assertLess(rows["zv 70"]["left_pct"], 6.0)
        want = 100 * zv_residual(80.0, 0.08, self.F0, self.Z0)
        self.assertAlmostEqual(rows["zv 80"]["left_pct"], want, delta=0.25 * want)
        self.assertEqual(r["best"]["name"], "zv 70")
        self.assertAlmostEqual(r["ringing_freq"], self.F0, delta=4.0)
        # ringing amplitude in micrometres: plausible size
        self.assertTrue(1.0 < rows["off"]["ringing_um"] < 100.0)


def sweep_xyz(tilt_deg=0.0, couple=0.0, couple_f=88.0, seconds=40.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    fi = 15 + 3 * t
    ph = 2 * np.pi * np.cumsum(fi) / FS
    a_cmd = 75 * fi * np.sign(np.sin(ph))
    X = mode_response(a_cmd, 72, 0.09) + 0.3 * mode_response(a_cmd, 88, 0.06)
    Y = couple * mode_response(a_cmd, couple_f, 0.05)
    th = math.radians(tilt_deg)
    xs = X * math.cos(th) - Y * math.sin(th)
    ys = X * math.sin(th) + Y * math.cos(th)
    z = np.full_like(t, 9806.0)
    return t, np.stack([xs, ys, z], 1) + rng.normal(0, 100, (len(t), 3))


class Coupling(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _run(self, tilt, couple):
        raw = os.path.join(self.tmp, runs.RAW)
        shutil.rmtree(raw, ignore_errors=True)
        os.makedirs(raw)
        t, xyz = sweep_xyz(tilt, couple)
        runs.save_npz(os.path.join(raw, "shaper_x_chip.npz"),
                      {"t": t, "xyz": xyz.astype(np.float32)},
                      {"axis": "x", "chip": "chip", "fmin": 15, "fmax": 135})
        return ex.coupling(self.tmp)[0]["to"]["y"]

    def test_a_tilted_sensor_is_not_coupling(self):
        y = self._run(3.0, 0.0)
        self.assertAlmostEqual(y["flat_deg"], 3.0, delta=0.5)
        self.assertLess(y["peak"]["excess"], 0.05)
        self.assertIn(y["verdict"], ("small", "tilt-like"))

    def test_a_coupled_mode_stands_out_at_its_frequency(self):
        y = self._run(0.0, 0.15)
        self.assertAlmostEqual(y["peak"]["freq"], 88.0, delta=4.0)
        self.assertGreater(y["peak"]["excess"], 0.15)
        self.assertIn(y["verdict"], ("noticeable", "strong"))
        # and still found with a tilted sensor on top
        y2 = self._run(4.0, 0.15)
        self.assertAlmostEqual(y2["peak"]["freq"], 88.0, delta=4.0)
        self.assertGreater(y2["peak"]["excess"], 0.15)

    def test_tilt_from_gravity(self):
        g = np.array([[0.0, 9806 * math.sin(math.radians(5)), 9806 * math.cos(math.radians(5))]] * 10)
        self.assertAlmostEqual(ex.tilt(g)["toward_y_deg"], 5.0, places=3)


class Sources(unittest.TestCase):
    def test_speed_locked_lines_are_named_by_their_spacing(self):
        rng = np.random.default_rng(1)
        tmp = tempfile.mkdtemp()
        try:
            segs, t_all, x_all = [], [], []
            t0 = 0.0
            for v in range(100, 301, 20):
                for rep in range(2):
                    n = int(0.45 * FS)
                    t = t0 + np.arange(n) / FS
                    vb = v * math.sqrt(2)                  # one CoreXY motor at 45 deg
                    x = rng.normal(0, 100, (n, 3))
                    for p, um in ((0.32, 0.05), (2.0, 0.2), (0.64, 0.05)):
                        f = vb / p
                        x[:, 0] += um * 1e-3 * (2 * math.pi * f) ** 2 * np.sin(2 * math.pi * f * t)
                    x[:, 2] += 9806
                    segs.append({"speed": float(v), "cruise": [t[0], t[-1]]})
                    t_all.append(t)
                    x_all.append(x)
                    t0 = t[-1] + 0.2
            os.makedirs(os.path.join(tmp, runs.RAW))
            runs.save_npz(os.path.join(tmp, runs.RAW, "vib_00_chip.npz"),
                          {"t": np.concatenate(t_all), "xyz": np.concatenate(x_all).astype(np.float32)},
                          {"chip": "chip", "angle": 45.0, "arm": "off", "segs": segs})
            meta = {"discovery": {"kinematics": "corexy", "steppers": {"stepper_x": {
                "electrical_period_mm": 0.64, "rotation_distance": 32.0}}}}
            g = ex.sources(tmp, meta)[0]
            named = {x["source"] for x in g["found"][:5]}
            self.assertIn("motor pattern 2x", named)
            self.assertIn("belt/pulley teeth", named)
            self.assertIn("motor pattern 1x", named)
        finally:
            shutil.rmtree(tmp)


class TuneAndLimits(unittest.TestCase):
    def test_driver_settings_ranked_and_scatter_respected(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, runs.RAW))
            levels = {0: 2.0, 1: 1.0, 2: 1.9}       # candidate 1 is twice as quiet
            cands = {0: {"toff": 3, "hstrt": 5, "hend": 2}, 1: {"toff": 4, "hstrt": 2, "hend": 1},
                     2: {"toff": 3, "hstrt": 0, "hend": 3}}
            for k in levels:
                for r in (1, 2):
                    open(os.path.join(tmp, runs.RAW, "tune%02d_r%d_stepper_x_chip.npz" % (k, r)), "w").close()
            real = runs.motor_file

            def fake(path, min_um=None):
                name = os.path.basename(path)
                k, r = int(name[4:6]), int(name[8])
                lvl = levels[k] * (1.05 if r == 1 else 0.95)
                rows = [{"tag": "grid", "speed": s, "along_um": lvl} for s in (30, 60, 100)]
                return {"rows": rows}, {"stepper": "stepper_x", "chip": "chip",
                                        "index": k, "candidate": cands[k]}
            runs.motor_file = fake
            try:
                meta = {"tune": {"stepper_x": {"current": cands[0]}}}
                r = ex.tune(tmp, meta)["stepper_x"]["chip"]
            finally:
                runs.motor_file = real
            self.assertEqual(r["best"], cands[1])
            self.assertAlmostEqual(r["gain_pct"], 50.0, delta=1.0)
            self.assertTrue(r["clear"])
        finally:
            shutil.rmtree(tmp)

    def test_limits_outcome_per_speed(self):
        meta = {"limits": {"tolerance_mm": 0.08, "baseline": [], "stages": [
            {"speed": 200, "accel": 5000, "lost": False, "error_mm": {}},
            {"speed": 200, "accel": 6250, "lost": False, "error_mm": {}},
            {"speed": 200, "accel": 7800, "lost": True, "error_mm": {}},
            {"speed": 400, "accel": 5000, "lost": True, "error_mm": {}}]}}
        r = {b["speed"]: b for b in ex.limits(meta)["speeds"]}
        self.assertEqual((r[200]["passed"], r[200]["failed"]), (6250, 7800))
        self.assertEqual((r[400]["passed"], r[400]["failed"]), (None, 5000))
        self.assertTrue(any("6250" in ln for ln in runs.experimental_lines(
            {"limits": ex.limits(meta)})))


class Trends(unittest.TestCase):
    def test_a_steady_drop_is_found_and_scatter_is_not(self):
        rng = np.random.default_rng(2)
        pts = [{"value": 72 - 0.4 * i + rng.normal(0, 0.2)} for i in range(8)]
        c = trends.change(pts)
        self.assertTrue(c["significant"])
        self.assertLess(c["total"], -2.0)
        flat = [{"value": 72 + rng.normal(0, 0.4)} for i in range(8)]
        self.assertFalse(trends.change(flat)["significant"])
        self.assertFalse(trends.change(flat[:3])["enough"])

    def test_points_from_saved_runs(self):
        tmp = tempfile.mkdtemp()
        try:
            d = os.path.join(tmp, "20261221-010101")
            os.makedirs(d)
            json.dump({"created": 1000.0, "temps": {"chamber": 45.0}, "tag": "hot"},
                      open(os.path.join(d, "meta.json"), "w"))
            json.dump({"shaper": {"tests": [{"axis": "x", "chip": "c",
                                             "peaks": [{"freq": 71.5}], "damping": 0.05}]},
                       "belts": {"c": {"similarity": 0.97, "pairs": [{"diff_hz": -1.5}]}}},
                      open(os.path.join(d, "results.json"), "w"))
            t, pts = trends.points_for(d)
            got = {p["series"]: p for p in pts}
            self.assertEqual(got["shaper_x_freq"]["value"], 71.5)
            self.assertAlmostEqual(got["belt_similarity"]["value"], 97.0)
            self.assertEqual(got["belt_pair_diff"]["value"], 1.5)
            self.assertEqual(got["shaper_x_freq"]["tag"], "hot")
            self.assertEqual(got["shaper_x_freq"]["temps"]["chamber"], 45.0)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
