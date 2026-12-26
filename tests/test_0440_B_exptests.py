"""0.44.0 helper B: the Ringing check puts the input shaper back exactly
(finding 1), list options are checked (findings 2, 10), CANDIDATES use "/"."""
import unittest

from motioncal import exp_tests as et


class Params:
    def __init__(self, status):
        self.status = dict(status)

    def get_status(self):
        return dict(self.status)


class Shaper:
    def __init__(self, axis, status):
        self.axis = axis
        self.params = Params(status)

    def get_name(self):
        return "shaper_" + self.axis


class InputShaper:
    def __init__(self, x, y):
        self.shapers = [Shaper("x", x), Shaper("y", y)]
        self.disabled = 0

    def get_shapers(self):
        return self.shapers

    def enable_shaping(self):
        pass

    def disable_shaping(self):
        pass


class GCode:
    """Runs SET_INPUT_SHAPER on the fake shaper; with broken=True the
    restore is ignored (a failing firmware)."""
    def __init__(self, shaper, broken=False):
        self.shaper = shaper
        self.sent = []
        self.broken = broken

    def run_script_from_command(self, cmd):
        self.sent.append(cmd)
        parts = dict(p.split("=", 1) for p in cmd.split()[1:])
        for sh in self.shaper.shapers:
            a = sh.axis.upper()
            st = sh.params.status
            if "SHAPER_TYPE_" + a in parts:
                st["shaper_type"] = parts["SHAPER_TYPE_" + a]
            if "SHAPER_FREQ_" + a in parts:
                st["shaper_freq"] = "%.3f" % float(parts["SHAPER_FREQ_" + a])
            if "DAMPING_RATIO_" + a in parts:
                st["damping_ratio"] = "%.6f" % float(parts["DAMPING_RATIO_" + a])
        if self.broken and len(self.sent) > 2:
            for sh in self.shaper.shapers:
                sh.params.status["shaper_freq"] = "0.000"


class Printer:
    def __init__(self, objs):
        self.objs = objs

    def lookup_object(self, name, default=None):
        return self.objs.get(name, default)


class Toolhead:
    def __init__(self):
        self.pos = [150., 150., 20., 0.]

    def wait_moves(self):
        pass

    def dwell(self, t):
        pass

    def get_position(self):
        return list(self.pos)

    def move(self, pos, speed):
        self.pos = list(pos)

    def get_last_move_time(self):
        return 1.0


class Web:
    def progress(self, *a):
        pass


class GCmd:
    def __init__(self, **kw):
        self.kw = {k.upper(): str(v) for k, v in kw.items()}
        self.said = []

    def get(self, k, default=None):
        return self.kw.get(k, default)

    def get_int(self, k, default=None, **kw):
        return int(self.kw[k]) if k in self.kw else default

    def get_float(self, k, default=None, **kw):
        return float(self.kw[k]) if k in self.kw else default

    def respond_info(self, text):
        self.said.append(text)


class ML:
    SHAPER_NAMES = ("zv", "mzv", "ei")

    def __init__(self, broken=False):
        self.shaper = InputShaper(
            {"shaper_type": "mzv", "shaper_freq": "48.000", "damping_ratio": "0.100000"},
            {"shaper_type": "ei", "shaper_freq": "0.000", "damping_ratio": "0.100000"})
        self.gcode = GCode(self.shaper, broken)
        self.printer = Printer({"input_shaper": self.shaper})
        self.th = Toolhead()
        self.web = Web()
        self.travel_speed = 100.
        self.moves = []

    def _toolhead(self):
        return self.th

    def _cfg_limits(self):
        return 500., 10000.

    def shaper_now(self):
        out = {}
        for sh in self.shaper.shapers:
            st = sh.params.get_status()
            f = float(st["shaper_freq"])
            out[sh.axis] = None if f <= 0 else {
                "type": st["shaper_type"], "freq": f,
                "damping": float(st["damping_ratio"])}
        return out

    def _shaper_types(self):
        return set(self.SHAPER_NAMES), set()

    def last_recommendation(self, axis):
        return None

    def _chips(self, gcmd):
        return []

    def _stop_point(self):
        pass

    def _set_limits(self, v, a):
        pass

    def _move(self, pos, speed):
        self.moves.append(list(pos))

    def _msg(self, gcmd, text):
        gcmd.respond_info(text)


class Ringing(unittest.TestCase):
    def run_ring(self, ml, **kw):
        gcmd = GCmd(AXIS="XY", SHAPERS="ei:55", ROUNDS=1, STROKES=3, **kw)
        meta = {"errors": []}
        orig = et._save_clients
        et._save_clients = lambda *a, **k: None
        try:
            et.ringing(ml, gcmd, "/nonexistent", [150., 150., 20.], meta)
        finally:
            et._save_clients = orig
        return gcmd, meta

    def test_shaper_put_back_exactly(self):
        ml = ML()
        before = et._shaper_state(ml)
        gcmd, meta = self.run_ring(ml)
        after = et._shaper_state(ml)
        self.assertEqual(before, after)
        self.assertEqual(after["x"]["type"], "mzv")
        self.assertAlmostEqual(after["x"]["freq"], 48.0)
        # an axis that was off keeps its type and stays off
        self.assertEqual(after["y"]["type"], "ei")
        self.assertEqual(after["y"]["freq"], 0.0)
        self.assertEqual(meta["errors"], [])

    def test_now_is_compared(self):
        ml = ML()
        cfgs = et._shaper_cfgs(ml, GCmd(SHAPERS="ei:55"), "x")
        self.assertIn("now", [c["name"] for c in cfgs])

    def test_restore_checked(self):
        ml = ML(broken=True)
        gcmd = GCmd(AXIS="XY", SHAPERS="ei:55", ROUNDS=1, STROKES=3)
        meta = {"errors": []}
        orig = et._save_clients
        et._save_clients = lambda *a, **k: None
        try:
            # 0.45.0: a shaper that is not put back also ends the run (a
            # setting that changes motion: no next test)
            with self.assertRaises(et.ExpError) as cm:
                et.ringing(ml, gcmd, "/nonexistent", [150., 150., 20.], meta)
        finally:
            et._save_clients = orig
        self.assertIn("NOT put back", str(cm.exception))
        self.assertTrue(any("NOT put back" in e for e in meta["errors"]))
        self.assertTrue(any("WARNING" in s and "NOT put back" in s for s in gcmd.said))

    def test_odd_strokes_end_at_start(self):
        ml = ML()
        self.run_ring(ml)
        # the last manual move goes back to the start point of the strokes
        self.assertTrue(ml.moves)
        self.assertEqual([round(v, 3) for v in ml.moves[-1][:2]], [150., 140.])

    def test_bad_shapers(self):
        ml = ML()
        for bad in ("mzv:abc", "mzv:nan", "mzv:"):
            with self.assertRaises(et.ExpError):
                et._shaper_cfgs(ml, GCmd(SHAPERS=bad), "x")


class Lists(unittest.TestCase):
    def test_candidates_slash(self):
        c = et.parse_candidates("3:5:2/4:3:1")
        self.assertEqual(c, [{"toff": 3, "hstrt": 5, "hend": 2},
                             {"toff": 4, "hstrt": 3, "hend": 1}])

    def test_candidates_refused(self):
        for bad in ("3:5:2;4:3:1", "3:5:x", "3:5", "3:5:2/", "3:5:2//4:3:1",
                    "3,5,2"):
            with self.assertRaises(et.ExpError) as cm:
                et.parse_candidates(bad)
            self.assertIn("CANDIDATES", str(cm.exception))

    def test_tune_candidates_default_and_user(self):
        cur = {"toff": 3, "hstrt": 5, "hend": 2}
        out, cur_t = et.tune_candidates(GCmd(CANDIDATES="4:3:1/4:2:3"), cur)
        self.assertEqual(out[0], cur_t)
        self.assertEqual(len(out), 3)
        out, _ = et.tune_candidates(GCmd(), cur)
        self.assertGreater(len(out), 10)

    def test_numbers(self):
        self.assertEqual(et.parse_numbers("30,60", "SPEEDS", above=0.), [30., 60.])
        for bad in ("30,", "30,abc", "0", "-50", "30;60", "inf", ""):
            with self.assertRaises(et.ExpError) as cm:
                et.parse_numbers(bad, "SPEEDS", above=0.)
            self.assertIn("SPEEDS", str(cm.exception))


class ExtruderCandidates(unittest.TestCase):
    def test_slash(self):
        from motioncal import exp_extruder as ee
        c = ee.parse_candidates("3:5:2/4:3:1:2", 1)
        self.assertEqual([(x["toff"], x["tbl"]) for x in c], [(3, 1), (4, 2)])
        for bad in ("3:5:2;4:3:1", "3:5:2/", "3:x:2", "3:5"):
            with self.assertRaises(ee.ExtruderError) as cm:
                ee.parse_candidates(bad, 1)
            self.assertIn("CANDIDATES", str(cm.exception))


class BedMap(unittest.TestCase):
    def test_pick_is_recommendable(self):
        from motioncal.analysis import experimental as ex
        rows = [{"shaper": "zv", "worst_pct": 2.0, "max_accel": 9000},
                {"shaper": "mzv", "worst_pct": 0.5, "max_accel": 6000},
                {"shaper": "ei", "worst_pct": 0.4, "max_accel": 4000}]
        rows.sort(key=lambda r: r["worst_pct"])
        self.assertEqual(ex.bed_pick(rows)["shaper"], "mzv")

    def test_default_sweep_rate(self):
        g = et._WithDefaults(GCmd(), {"HZ_PER_SEC": 2.0})
        self.assertEqual(g.get_float("HZ_PER_SEC", 1.0), 2.0)
        self.assertEqual(g.get_float("ACCEL_PER_HZ", 75.0), 75.0)
        g = et._WithDefaults(GCmd(HZ_PER_SEC=1.5), {"HZ_PER_SEC": 2.0})
        self.assertEqual(g.get_float("HZ_PER_SEC", 1.0), 1.5)


class Sources(unittest.TestCase):
    """I.md 8: a pulley turn can be named, a cartesian Y motor is judged by
    its own figures."""
    def make(self, kin, spacings_by_angle):
        import math
        import os
        import shutil
        import tempfile
        import numpy as np
        from motioncal import runs
        from motioncal.analysis import experimental as X
        rate = 3200.
        d = tempfile.mkdtemp()
        rng = np.random.default_rng(0)
        for ang, spacings in spacings_by_angle.items():
            c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
            bf = max(abs(c + s), abs(c - s)) if "corexy" in kin else max(abs(c), abs(s))
            t0, ts, xs, segs = 100., [], [], []
            for v in np.arange(20., 300.1, 20.):
                n = int(max(0.25 * v, 20.) / v * rate)
                tt = t0 + np.arange(n) / rate
                y = rng.normal(0, 30., (n, 3))
                for sp, amp in spacings:
                    f = v * bf / sp
                    if f < 1400:
                        y[:, 0] += amp * np.sin(2 * np.pi * f * (tt - t0))
                ts.append(tt)
                xs.append(y)
                segs.append({"speed": float(v), "t0": t0, "t1": tt[-1],
                             "cruise": [t0 + 0.05 * n / rate, t0 + 0.95 * n / rate]})
                t0 = tt[-1] + 0.2
            runs.save_npz(os.path.join(d, runs.RAW, "vib_%d_adxl.npz" % ang),
                          {"t": np.concatenate(ts), "xyz": np.concatenate(xs).astype(np.float32)},
                          {"chip": "adxl345", "angle": ang, "kinematics": kin, "segs": segs})
        meta = {"discovery": {"kinematics": kin, "steppers": {
            "stepper_x": {"electrical_period_mm": 0.8, "rotation_distance": 40.},
            "stepper_y": {"electrical_period_mm": 0.64, "rotation_distance": 32.}}}}
        try:
            return X.sources(d, meta)
        finally:
            shutil.rmtree(d)

    def test_pulley_turn_named(self):
        out = self.make("corexy", {45.: [(0.8, 150.), (40.0, 400.)]})
        names = [f["source"] for f in out[0]["found"]]
        self.assertIn("pulley turn", names)

    def test_cartesian_y_motor(self):
        out = self.make("cartesian", {90.: [(0.64, 150.)]})
        self.assertEqual(out[0]["found"][0]["source"], "motor pattern 1x")


class LimitsResult(unittest.TestCase):
    def stages(self, rows):
        return {"limits": {"stages": [{"speed": v, "accel": a, "lost": lost}
                                      for v, a, lost in rows],
                           "tolerance_mm": 0.08, "checked": "each direction"}}

    def test_failed_at_start_is_the_headline(self):
        from motioncal.analysis import experimental as ex
        r = ex.limits(self.stages([(100, 4000, False), (100, 5000, False),
                                   (300, 4000, True)]))
        by = {b["speed"]: b for b in r["speeds"]}
        self.assertTrue(by[300]["failed_at_start"])
        self.assertFalse(by[100]["failed_at_start"])
        self.assertIsNone(r["max_accel_ok"])
        self.assertIn("300 mm/s already at 4000", r["headline"])

    def test_every_speed_counts(self):
        from motioncal.analysis import experimental as ex
        r = ex.limits(self.stages([(100, 4000, False), (100, 5000, False),
                                   (300, 4000, False), (300, 5000, True)]))
        self.assertEqual(r["max_accel_ok"], 4000)
        self.assertIn("up to 4000", r["headline"])

    def test_old_run_without_new_keys(self):
        from motioncal.analysis import experimental as ex
        r = ex.limits({"limits": {"stages": [{"speed": 100, "accel": 4000,
                                              "lost": False}]}})
        self.assertEqual(r["speeds"][0]["passed"], 4000)
        self.assertNotIn("checked", r)


if __name__ == "__main__":
    unittest.main()
