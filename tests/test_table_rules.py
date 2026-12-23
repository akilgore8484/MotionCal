"""How the calibration turns its measured points into a table (0.21.0).

The real points of two printers' calibrations on 2026-12-19 are kept in
tests/data (numbers only), so the rules are tested on what motors really gave.
"""
import cmath
import json
import math
import os
import types
import unittest

from motioncal.phase import calibrate as cal
from motioncal.phase import runner, tables, verify

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "calibration_points_20261219.json")) as f:
    REAL = json.load(f)


def point(speed, c=None, status="accepted", h=1, g=1000., period=0.8):
    f = h * speed / period
    row = {"status": status, "freq": f}
    if c is not None:
        row.update(c=cal.to_table(c), response=[g, 0.], before_um=1.,
                   after_um=.1, noise_um=.05)
    return {"speed": speed, "dir": "pos", "passes": 6,
            "harmonics": {str(h): row}}


class RobustCentre(unittest.TestCase):
    def test_one_wild_value_barely_moves_it(self):
        good = [0.008 * cmath.exp(1j * a) for a in (1.0, 1.05, 0.95, 1.02)]
        m = cal.robust_centre(good + [0.030 * cmath.exp(-2j)])
        self.assertLess(abs(m - 0.008 * cmath.exp(1j)), 0.001)

    def test_single_and_empty(self):
        self.assertEqual(cal.robust_centre([]), 0j)
        self.assertAlmostEqual(cal.robust_centre([0.01 + 0.02j]), 0.01 + 0.02j)


class FirstHarmonicIsOneValue(unittest.TestCase):
    def test_real_tables_hold_one_value_from_the_lowest_speed(self):
        for printer, motors in REAL.items():
            for name, r in motors.items():
                prof = cal.build_profile(name, r["period_mm"], r["harmonics"],
                                         r["points"])
                for d in tables.DIRS:
                    pts = prof.series(d, 1)
                    self.assertTrue(pts, (printer, name, d))
                    live = [p for p in pts if p[1] or p[2]]
                    self.assertEqual({(round(p[1], 9), round(p[2], 9))
                                      for p in live}.__len__(), 1,
                                     (printer, name, d))
                    # held below the first measurable speed: at the slowest
                    # speed of the run the table gives the full value
                    slow = min(p["speed"] for p in r["points"][d])
                    re, im = prof.value(d, 1, slow)
                    self.assertAlmostEqual(re, live[0][1])
                    self.assertAlmostEqual(im, live[0][2])
                    self.assertIn("1", prof.meta["single_value"][d])

    def test_the_outlier_that_spoiled_the_seckit_y_table_is_gone(self):
        # 2026-12-19: the first measurable point (28.8 mm/s, near a resonance)
        # read 16.0 and 14.4 mrad; the others 3-11. Holding it doubled the
        # 1st harmonic at 24 mm/s. The stored value must sit with the others.
        r = REAL["seckit"]["stepper_y"]
        prof = cal.build_profile("stepper_y", r["period_mm"], r["harmonics"],
                                 r["points"])
        for d in tables.DIRS:
            mag = math.hypot(*prof.value(d, 1, 10.))
            self.assertLess(1000. * mag, 11.0, d)
            self.assertGreater(1000. * mag, 4.0, d)

    def test_other_harmonics_keep_one_point_per_speed(self):
        r = REAL["mercury"]["stepper_x"]
        prof = cal.build_profile("stepper_x", r["period_mm"], r["harmonics"],
                                 r["points"])
        for d in tables.DIRS:
            for h in (2, 4):
                acc = [p for p in r["points"][d]
                       if p["harmonics"][str(h)]["status"] == "accepted"]
                live = [p for p in prof.series(d, h) if p[1] or p[2]]
                self.assertEqual(len(live), len(acc))
                for p, a in zip(live, acc):
                    self.assertAlmostEqual(p[1], a["harmonics"][str(h)]["c"][0])
            self.assertNotIn("2", prof.meta["single_value"][d])

    def test_tapers_to_zero_above_the_highest_accepted_speed(self):
        pts = [point(20, .01), point(40, .011), point(80, .009),
               point(160, status="below noise")]
        c = cal.constant_value(pts, 1)
        s = cal.build_series(pts, 1, constant=c[0])
        self.assertEqual([p[0] for p in s], [20, 80, 160])
        self.assertEqual(s[-1][1:], [0., 0.])

    def test_readings_that_disagree_still_get_the_one_value(self):
        # 0.21.0-0.21.2 fell back to the per-speed table here; see below
        pts = [point(v, .01 * cmath.exp(1j * a)) for v, a in
               ((20, 0.), (40, math.pi / 2), (80, math.pi), (160, -math.pi / 2))]
        self.assertIsNotNone(cal.constant_value(pts, 1))
        prof = cal.build_profile("m", .8, [1], {"pos": pts, "neg": []})
        live = [p for p in prof.series("pos", 1) if p[1] or p[2]]
        self.assertEqual(len({(round(p[1], 9), round(p[2], 9)) for p in live}), 1)
        self.assertIn("1", prof.meta["single_value"]["pos"])

    def test_seckit_x_forward_of_the_first_run_on_a_printer(self):
        # 2026-12-19 23:26: seven readings, two pointing the other way (12.4
        # mrad at -177 deg, 9.2 at 62 deg). 0.21.2 refused the one value and
        # held the 12.4 mrad reading below 28.8 mm/s: the 1st harmonic went
        # from 0.99 to 2.67 um at 24 mm/s. The verification's own ideal there
        # was 5.2-5.7 mrad at -57..-64 deg.
        with open(os.path.join(HERE, "data",
                               "calibration_points_20261219_2326.json")) as f:
            r = json.load(f)["stepper_x"]
        prof = cal.build_profile("stepper_x", r["period_mm"], r["harmonics"],
                                 r["points"])
        for d in tables.DIRS:
            self.assertIn("1", prof.meta["single_value"][d], d)
        c = cal.from_table(*prof.value("pos", 1, 24.3))
        self.assertLess(1000. * abs(c), 7.0)
        self.assertGreater(1000. * abs(c), 3.5)
        self.assertLess(abs(math.degrees(cmath.phase(c)) + 58.), 25.)
        self.assertEqual(prof.value("pos", 1, 8.), prof.value("pos", 1, 100.))

    def test_single_value_harmonics_reads_a_profile_dict(self):
        r = REAL["mercury"]["stepper_y"]
        d = cal.build_profile("stepper_y", r["period_mm"], r["harmonics"],
                              r["points"]).to_dict()
        self.assertEqual(cal.single_value_harmonics(d, "pos"), {1})
        self.assertEqual(cal.single_value_harmonics({"meta": None}, "pos"),
                         set())
        again = tables.MotorProfile.from_dict(json.loads(json.dumps(d)))
        self.assertEqual(again.meta["single_value"], d["meta"]["single_value"])


class Rebuild(unittest.TestCase):
    """ACTION=REBUILD: new rules on the readings already taken."""

    def old(self, source="MotionCal calibration 20261219-232642"):
        return tables.MotorProfile(
            "stepper_x", [1, 2, 4], 0.64,
            {"pos": {1: [[28.8, .012, 0.], [173.4, .006, 0.]]}, "neg": {}},
            fingerprint={"irun": 20}, source=source, meta={"chip": "beacon"})

    def result(self):
        with open(os.path.join(HERE, "data",
                               "calibration_points_20261219_2326.json")) as f:
            return json.load(f)["stepper_x"]

    def test_run_id_comes_from_the_table(self):
        self.assertEqual(cal.calibration_run_of(self.old()), "20261219-232642")
        self.assertIsNone(cal.calibration_run_of(self.old("set by hand")))
        self.assertIsNone(cal.calibration_run_of(None))

    def test_rebuild_carries_the_drivers_source_and_sensor_over(self):
        old = self.old()
        new = cal.rebuild(old, self.result())
        self.assertEqual(new.fingerprint, old.fingerprint)
        self.assertEqual(new.source, old.source)
        self.assertEqual(new.meta["chip"], "beacon")
        self.assertTrue(new.meta["rebuilt"])
        self.assertEqual(new.harmonics, [1, 2, 4])
        self.assertIn("1", new.meta["single_value"]["pos"])
        # and is the same table a calibration of this version would store
        r = self.result()
        fresh = cal.build_profile("stepper_x", r["period_mm"], r["harmonics"],
                                  r["points"])
        self.assertEqual(new.to_dict()["series"], fresh.to_dict()["series"])

    def test_rebuild_survives_the_store(self):
        import tempfile
        new = cal.rebuild(self.old(), self.result())
        with tempfile.TemporaryDirectory() as d:
            store = tables.ProfileStore(d)
            store.save(self.old())
            store.save(new)
            back = store.load("stepper_x")
            self.assertEqual(back.to_dict()["series"], new.to_dict()["series"])
            self.assertTrue(store.restore_previous("stepper_x"))
            self.assertNotIn("rebuilt", store.load("stepper_x").meta)


class NoiseFloor(unittest.TestCase):
    def rows(self, off, on, noise, speed=10.):
        out = []
        for rep in range(3):
            for arm, x in (("off", off), ("on", on)):
                out.append({"speed": speed, "repeat": rep, "arm": arm,
                            "dirs": {"pos": {"m": x, "n": noise},
                                     "neg": {"m": x, "n": noise}}})
        return out

    def test_two_readings_of_noise_are_marked(self):
        r = verify.summarize(self.rows(1.0, 1.6, 0.9), "m", "n")
        self.assertTrue(r["speeds"][0]["floor"])
        self.assertIsNone(r["worst"])           # nothing to call the weakest

    def test_a_real_worsening_is_not_hidden(self):
        r = verify.summarize(self.rows(1.0, 2.5, 0.3), "m", "n")
        self.assertFalse(r["speeds"][0]["floor"])
        self.assertEqual(r["worst"]["speed"], 10.)

    def test_weakest_speed_skips_the_floor(self):
        rows = self.rows(1.0, 1.7, 0.9, 10.) + self.rows(5.0, 1.0, 0.2, 30.)
        r = verify.summarize(rows, "m", "n")
        self.assertEqual(r["worst"]["speed"], 30.)

    def test_without_noise_it_is_as_before(self):
        r = verify.summarize(self.rows(1.0, 0.5, 0.1), "m")
        self.assertNotIn("floor", r["speeds"][0])
        self.assertAlmostEqual(r["speeds"][0]["change"], -0.5)


class Gcmd:
    def __init__(self, **kw):
        self.kw = kw

    def get(self, name, default=None):
        return self.kw.get(name, default)


class WhichSensor(unittest.TestCase):
    def runner(self, have=("adxl345", "beacon"), default="adxl345"):
        objs = {n: types.SimpleNamespace(start_internal_client=lambda: None)
                for n in have}
        ml = types.SimpleNamespace(
            printer=types.SimpleNamespace(
                lookup_object=lambda n, d=None: objs.get(n, d)))

        def chips(gcmd):
            names = gcmd.get("CHIP", None)
            names = names.split(",") if names else [default]
            return [(n, objs[n]) for n in names]
        ml._chips = chips
        return runner.PhaseRunner(ml, None)

    def table(self, chip):
        return types.SimpleNamespace(meta={"chip": chip} if chip else {})

    def test_verification_follows_the_table(self):
        r = self.runner()
        self.assertEqual(r._chip(Gcmd(), self.table("beacon"))[0], "beacon")

    def test_asked_for_wins(self):
        r = self.runner()
        self.assertEqual(r._chip(Gcmd(CHIP="adxl345"), self.table("beacon"))[0],
                         "adxl345")
        self.assertEqual(r._chip(Gcmd(PHASE_CHIP="beacon", CHIP="adxl345"),
                                 self.table("adxl345"))[0], "beacon")

    def test_several_listed_says_only_one_is_used(self):
        name, _, why = self.runner()._chip(Gcmd(CHIP="adxl345,beacon"))
        self.assertEqual(name, "adxl345")
        self.assertIn("records one", why)

    def test_in_the_sequence_chip_is_for_the_other_tests(self):
        r = self.runner()
        r.direct = False
        self.assertEqual(r._chip(Gcmd(CHIP="adxl345"), self.table("beacon"))[0],
                         "beacon")
        self.assertEqual(r._chip(Gcmd(CHIP="beacon,adxl345"))[0], "beacon")

    def test_table_sensor_gone(self):
        name, _, why = self.runner(have=("adxl345",))._chip(
            Gcmd(), self.table("beacon"))
        self.assertEqual(name, "adxl345")
        self.assertIn("not available", why)

    def test_old_table_without_a_sensor_uses_the_default(self):
        self.assertEqual(self.runner()._chip(Gcmd(), self.table(None))[0],
                         "adxl345")

    def test_unknown_sensor_is_an_error(self):
        with self.assertRaises(runner.RunError):
            self.runner()._chip(Gcmd(PHASE_CHIP="lis2dw"))


class RunIds(unittest.TestCase):
    def test_only_time_stamps(self):
        from motioncal import runs
        for good in ("20261219-181704", "20261219-181704-2"):
            self.assertTrue(runs.is_run_id(good))
        for bad in ("..", "../x", "", None, "20261219", "a/b", ".",
                    "20261219-181704/..", "20261219-181704.json"):
            self.assertFalse(runs.is_run_id(bad), bad)


class SensorNamesAndSettings(unittest.TestCase):
    def test_a_name_with_a_space_is_allowed_and_quoted(self):
        from motioncal import webapi
        self.assertTrue(webapi.safe_value("CHIP", "adxl345 hotend"))
        self.assertTrue(webapi.safe_value("CHIP", "adxl345 hotend,beacon"))
        self.assertTrue(webapi.safe_value("phase_chip", "lis2dw bed"))
        self.assertEqual(webapi.quoted("CHIP", "adxl345 hotend"),
                         'CHIP="adxl345 hotend"')
        self.assertEqual(webapi.quoted("CHIP", "beacon"), "CHIP=beacon")

    def test_nothing_else_gets_a_space_or_a_quote(self):
        from motioncal import webapi
        for key, bad in (("STEPPER", "stepper x"), ("CHIP", 'a" G28 X="'),
                         ("CHIP", "a  b"), ("CHIP", "a b c"), ("CHIP", " a"),
                         ("CHIP", "a;b"), ("CHIP", "a\nG28"), ("AXIS", "X Y"),
                         ("CHIP", ""), ("PHASE_CHIP", "a,,b")):
            self.assertFalse(webapi.safe_value(key, bad), (key, bad))

    def test_klipper_reads_the_quoted_form(self):
        # Klipper and Kalico split parameters the way a shell does
        import shlex
        from motioncal import webapi
        line = " ".join([webapi.quoted("CHIP", "adxl345 hotend"),
                         webapi.quoted("REPEATS", "3")])
        lex = shlex.shlex(line, posix=True)
        lex.whitespace_split = True
        got = dict(part.split("=", 1) for part in lex)
        self.assertEqual(got, {"CHIP": "adxl345 hotend", "REPEATS": "3"})

    def test_harmonics_setting(self):
        from motioncal import webapi
        for good in ("1,2,4", "2,4", "1,2,4,8", "16"):
            self.assertTrue(webapi.HARMONICS_OK.match(good), good)
        for bad in ("0", "17", "1,,2", "1,2,", "a", "1 2", "1,2,4,8,3,5,6,7,9"):
            self.assertFalse(webapi.HARMONICS_OK.match(bad), bad)


class LiveAccelerometers(unittest.TestCase):
    def test_unknown_chip_is_found_and_others_are_not(self):
        from motioncal import discovery
        rec = types.SimpleNamespace(start_internal_client=lambda: None)
        info = {"accelerometers": [{"name": "adxl345", "type": "adxl345",
                                    "axes_map": "x,y,z"}],
                "missing": []}
        added = discovery.add_live_accelerometers(info, [
            ("adxl345", rec), ("newchip toolhead", rec), ("angle x", rec),
            ("load_cell", rec), ("beacon model default", rec),
            ("toolhead", object())], {"newchip toolhead": {"axes_map": "z,y,x"}})
        self.assertEqual(added, ["newchip toolhead"])
        self.assertEqual(info["accelerometers"][-1],
                         {"name": "newchip toolhead", "type": "newchip",
                          "axes_map": "z,y,x"})

    def test_found_live_clears_the_missing_note(self):
        from motioncal import discovery
        rec = types.SimpleNamespace(start_internal_client=lambda: None)
        info = {"accelerometers": [],
                "missing": ["accelerometer (no measurements possible)", "x"]}
        discovery.add_live_accelerometers(info, [("newchip", rec)])
        self.assertEqual(info["missing"], ["x"])


class SweepHeldBack(unittest.TestCase):
    """0.21.1: the SecKit's sweeps were all called slow, wrongly."""

    def test_old_runs_over_by_the_clock_gap_are_not_reported(self):
        from motioncal import runs
        for took in (130.059, 130.062, 130.067):       # the SecKit's four sweeps
            self.assertIsNone(runs.slow_sweep({"fmin": 5., "fmax": 135., "plan": {
                "duration_s": 130.0024, "took_s": took, "slow": True}}), took)

    def test_old_runs_really_over_still_are(self):
        from motioncal import runs
        w = runs.slow_sweep({"fmin": 5., "fmax": 135., "plan": {
            "duration_s": 130.0, "took_s": 130.17, "slow": True}})
        self.assertIn("130.17 s", w)

    def test_new_check_names_the_accelerations(self):
        from motioncal import runs
        w = runs.slow_sweep({"fmin": 5., "fmax": 135., "plan": {
            "duration_s": 130., "took_s": 130.2, "slow": True,
            "check": "planned moves", "tail_low": 9428., "tail_floor": 9825.}})
        self.assertIn("9428 mm/s^2 where the sweep asked for 9825", w)

    def test_tail_floor_is_the_lowest_planned_at_the_top(self):
        from motioncal import motion
        segs = motion.plan_profile(5., 135., 75., 1., 0., 0.)
        f = motion.tail_floor(segs)
        self.assertAlmostEqual(f, 75. * 131., delta=75.)   # 4 s before the end
        segs = motion.plan_profile(5., 135., 75., 1., 400., 1.2)
        self.assertAlmostEqual(motion.tail_floor(segs), 75. * 131. - 400.,
                               delta=80.)
        self.assertIsNone(motion.tail_floor([]))

    def test_held_back(self):
        from motioncal import motion
        floor = 75. * 131.
        on_plan = [s * a for a in (9825., 9900., 10050., 10125.) for s in (1, -1)]
        self.assertIsNone(motion.held_back(on_plan + [0., 0.], floor))
        # the per-axis limit of 2026-12-19: 9428 mm/s^2 on the diagonal
        self.assertEqual(motion.held_back(on_plan + [9428., -9428.], floor), 9428.)
        self.assertIsNone(motion.held_back([], floor))
        self.assertIsNone(motion.held_back([0.], floor))


if __name__ == "__main__":
    unittest.main()
