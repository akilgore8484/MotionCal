"""A whole calibration and a whole verification through PhaseRunner with a
stand-in printer (0.41.0): the second set of strokes as the run does it
(console lines, the bound on extra passes, the result's fields), the table's
record of the version that built it, and the verification's new fields.

The stand-in motor is the one of tests/test_phase_coolstep.py.
"""
import cmath
import json
import math
import os
import shutil
import tempfile
import types
import unittest

import numpy as np

import test_phase_coolstep as rig
from motioncal import __version__
from motioncal.phase import calibrate as cal
from motioncal.phase import runner as runner_mod
from motioncal.phase import tables


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        helper = rig.TheTableStoresTheRecord(
            "test_a_calibration_stores_the_record_in_the_table_it_saves")
        helper.tmp = self.tmp
        self.r, self.m, self.c, self.loaded = helper.rig()
        self.period = self.m.reference()[1]
        self.passes = []            # (speed, {dir: {h: c}}) of every pass
        self.r._pass = self.one_pass
        self.r._lockin = self.lockin
        self.offloaded = []
        self.r.ml.offload = self.offload

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def offload(self, func, *args):
        self.offloaded.append(getattr(func, "__name__", str(func)))
        return func(*args)

    def applied(self, d, h):
        pts = self.m.profile.series(d, h) if self.m.profile else []
        return cal.from_table(pts[0][1], pts[0][2]) if pts else 0j

    def one_pass(self, geo, center, v, accel, chip):
        self.passes.append((v, {d: {h: self.applied(d, h) for h in (1, 2, 4)}
                                for d in tables.DIRS}))
        return np.zeros((4, 4)), np.zeros(4, dtype=np.int64)


class Calibration(Rig):
    """The motor answers a = d + G c. At 20 mm/s the very first stroke reads
    the 4th harmonic of the + direction 30 % off (as the first stroke of a
    real run did)."""
    G = {1: 4e4 * cmath.exp(0.5j), 2: 5e4 * cmath.exp(-1j), 4: 6e4 * cmath.exp(2j)}

    def d(self, h, v):
        # 1.5 um of each harmonic at every speed
        f = h * v / self.period
        return 1.5e-3 * (2 * math.pi * f) ** 2 * cmath.exp(0.4j * h)

    def lockin(self, geo, s, mcu, v, harmonics):
        n = sum(1 for p in self.passes if p[0] == v)        # passes at v so far
        out = {}
        for d in tables.DIRS:
            out[d] = {}
            for h in harmonics:
                a = self.d(h, v) + self.G[h] * self.applied(d, h)
                if self.odd and v == 20. and n == 1 and d == "pos" and h == 4:
                    a += 0.3j * self.d(h, v)
                out[d][h] = (a, abs(self.d(h, v)) / 50.,
                             abs(self.d(h, v)) / 30.)
        return out, {}

    def calibrate(self, odd=True):
        self.odd = odd
        gcmd = rig.Gcmd(SPEEDS="20,40")
        meta = {"run_id": "20270102-100000", "warnings": []}
        res = self.r.calibrate(gcmd, os.path.join(self.tmp, "run"), meta,
                               [150., 150., 20.])
        return res["stepper_x"], gcmd, self.r.ml.said

    def test_the_speed_is_measured_once_more_and_the_point_kept(self):
        res, gcmd, said = self.calibrate()
        self.assertEqual(res["remeasured"], [{
            "speed": 20., "dir": "pos", "h": 4,
            "before_um": res["remeasured"][0]["before_um"],
            "first_residual": res["remeasured"][0]["first_residual"],
            "residual": res["remeasured"][0]["residual"],
            "status": "accepted"}])
        self.assertGreater(res["remeasured"][0]["first_residual"], 0.30)
        self.assertEqual(res["extra_passes"], 4)
        row = res["points"]["pos"][0]["harmonics"]["4"]
        self.assertEqual((row["status"], row["strokes"], row["remeasured"]),
                         ("accepted", 8, True))
        self.assertLess(row["after_um"], 0.1)
        # the other direction and the other speed: four strokes, no mark
        self.assertEqual(res["points"]["neg"][0]["harmonics"]["4"]["strokes"], 4)
        self.assertNotIn("remeasured", res["points"]["pos"][1]["harmonics"]["4"])
        self.assertNotIn("remeasured", res["points"]["neg"][0]["harmonics"]["4"])
        json.dumps(res)

    def test_what_the_console_says(self):
        res, gcmd, said = self.calibrate()
        est = [t for t in said if "passes per speed" in t]
        self.assertEqual(len(est), 1)
        self.assertRegex(est[0], r"^stepper_x: about \d+ min \(4-7 passes per "
                         r"speed\)\. A speed where the test passes disagree on "
                         r"a harmonic of 0\.5 um or more is measured once more "
                         r"\(4 passes\); if that happened at every speed it "
                         r"would add \d+ min$")
        again = [t for t in gcmd.said if "once more" in t]
        self.assertEqual(len(again), 1)
        self.assertRegex(again[0], r"^MotionCal: stepper_x 20 mm/s: the test "
                         r"passes disagree on \+ H4 \(1\.[4-9]\d um\); "
                         r"measuring this speed once more \(4 passes\)$")
        line = [t for t in gcmd.said if "[1/2] 20 mm/s" in t][0]
        plus = [x for x in line.split(": ", 2)[2].split(" | ")
                if x.startswith("+")][0]
        minus = [x for x in line.split(": ", 2)[2].split(" | ")
                 if x.startswith("-")][0]
        self.assertRegex(plus, r"H4 1\.\d\d->0\.\d\d\(measured twice\)")
        self.assertNotIn("(measured twice)", minus)
        self.assertIn("stepper_x: 1 point measured twice (4 extra passes), "
                      "1 of them corrected", said)

    def test_the_extra_passes_are_bounded(self):
        self.calibrate()
        at20 = [p for p in self.passes if p[0] == 20.]
        at40 = [p for p in self.passes if p[0] == 40.]
        self.assertLessEqual(len(at40), 7)
        self.assertLessEqual(len(at20), 7 + 4)
        self.assertEqual(len(at20) - len(at40), 4)
        # passes 5 to 8 repeat passes 1 to 4 in the + direction; the -
        # direction goes on with its own corrections meanwhile
        for k in range(4):
            self.assertEqual(at20[k][1]["pos"], at20[4 + k][1]["pos"])
        self.assertEqual(at20[4][1]["pos"], {1: 0j, 2: 0j, 4: 0j})
        self.assertTrue(any(abs(c) > 0.012 for c in at20[4][1]["neg"].values()))

    def test_without_an_odd_stroke_nothing_changes(self):
        res, gcmd, said = self.calibrate(odd=False)
        self.assertEqual(res["remeasured"], [])
        self.assertEqual(res["extra_passes"], 0)
        self.assertFalse([t for t in gcmd.said if "once more" in t])
        self.assertFalse([t for t in said if "measured twice" in t])
        self.assertLessEqual(len(self.passes), 14)

    def test_the_table_records_who_built_it(self):
        res, _, _ = self.calibrate()
        self.assertEqual(res["profile"]["meta"]["built_by"], __version__)
        with open(self.c.store.path("stepper_x")) as f:
            stored = json.load(f)
        self.assertEqual(stored["meta"]["built_by"], __version__)
        self.assertEqual(stored["schema"], tables.SCHEMA)
        # the table file is one an older MotionCal reads: same keys as before
        self.assertEqual(sorted(stored), sorted(
            ["schema", "stepper", "harmonics", "period_mm", "gain",
             "fingerprint", "source", "created", "meta", "series"]))
        self.assertEqual(runner_mod.built_by(self.loaded[-1], "/nonexistent"),
                         __version__)

    def test_lock_in_and_write_up_stay_off_klippers_loop(self):
        self.calibrate()
        self.assertEqual(self.offloaded.count("lockin"), len(self.passes))
        self.assertIn("work_out", self.offloaded)


class Verification(Rig):
    """Correction on: the 2nd harmonic is cut to a tenth, the 1st is half
    again as large in the + direction and unchanged in the - direction."""
    ON = {("pos", 1): 1.5, ("neg", 1): 1.0, ("pos", 2): 0.1, ("neg", 2): 0.1}

    def setUp(self):
        Rig.setUp(self)
        self.table = tables.MotorProfile(
            "stepper_x", [1, 2], self.period,
            {d: {1: [[10., .01, 0.]], 2: [[10., .02, 0.]]} for d in tables.DIRS},
            source="MotionCal calibration 20261219-232642", meta={"chip": "adxl345"})
        self.m.profile = self.table
        self.m.attached = True
        self.on = True
        self.c.engine.set_enabled = lambda names, on: setattr(self, "on", bool(on))
        self.r._broadband = lambda geo, s, mcu, v, sign: 3.0 if self.on else 4.0
        self.rng = np.random.default_rng(8)
        # The run draws its order of passes from the clock. With that, the
        # unchanged 1st harmonic of the - direction came out as "made worse"
        # in 25 of 200 orders tried (the rule names a harmonic that did not
        # change about once in eleven with three repeats, see the help of
        # the verification card) and this class failed one run in eight.
        # The order is fixed here; the rate itself is tested in
        # tests/test_phase_tighten_041.py.
        self._schedule = runner_mod.ver.schedule
        runner_mod.ver.schedule = lambda speeds, repeats, seed=None: \
            self._schedule(speeds, repeats, seed=1)
        os.makedirs(os.path.join(self.tmp, "runs", "20261219-232642"))
        with open(os.path.join(self.tmp, "runs", "20261219-232642", "meta.json"), "w") as f:
            json.dump({"version": "0.21.2"}, f)

    def tearDown(self):
        runner_mod.ver.schedule = self._schedule
        Rig.tearDown(self)

    def lockin(self, geo, s, mcu, v, harmonics):
        out, info = {}, {}
        for d in tables.DIRS:
            out[d] = {}
            info[d] = {"ok": True}
            for h in harmonics:
                f = h * v / self.period
                um = 1.0 * (self.ON[(d, h)] if self.on else 1.0)
                um *= 1 + 0.03 * self.rng.standard_normal()
                a = um * 1e-3 * (2 * math.pi * f) ** 2
                out[d][h] = (complex(a, 0), a / 100., a / 30.)
        return out, info

    def verify(self, **kw):
        gcmd = rig.Gcmd(SPEEDS="20,40,80", **kw)
        meta = {"run_id": "20270102-110000", "warnings": []}
        run_dir = os.path.join(self.tmp, "runs", "20270102-110000")
        os.makedirs(os.path.join(run_dir, "raw"))
        res = self.r.verify(gcmd, run_dir, meta, [150., 150., 20.])
        return res["stepper_x"], self.r.ml.said

    def test_the_result_carries_the_new_fields(self):
        res, said = self.verify()
        h = res["harm"]
        self.assertLess(h["total_ci"][0], h["total"])
        self.assertLess(h["total"], h["total_ci"][1])
        self.assertEqual(h["total_repeats"], 3)
        self.assertEqual(sorted(res["per_h_dir"]), ["1", "2"])
        self.assertEqual(sorted(res["per_h_dir"]["1"]), ["neg", "pos"])
        self.assertAlmostEqual(res["per_h_dir"]["1"]["pos"]["total"], 0.5, delta=0.1)
        self.assertEqual([(f["h"], f["dir"], f["kind"]) for f in res["findings"]],
                         [(1, "pos", "worse"), (1, "neg", "no gain")])
        self.assertEqual(res["built_by"], "0.21.2")
        self.assertIn("built by MotionCal 0.21.2", res["advice"])
        self.assertIn("ACTION=REBUILD", res["advice"])
        # everything 0.40.3 stored is still there
        for k in ("speeds", "skipped", "repeats", "harmonics", "rows", "chip",
                  "calibrated_with", "profile", "harm", "broad", "per_h"):
            self.assertIn(k, res)
        self.assertEqual(sorted(res["rows"][0]["dirs"]["pos"]),
                         ["broad_um", "harm_noise_um", "harm_um", "noise_um", "per_h"])
        json.dumps(res)

    def test_what_the_console_says(self):
        res, said = self.verify()
        head = [t for t in said if "motor harmonics" in t][0]
        self.assertRegex(head, r"^stepper_x: motor harmonics [+-]\d+ % \(likely "
                         r"between [+-]\d+ % and [+-]\d+ %\) \(log-speed area\), "
                         r"all vibration -25 %$")
        self.assertIn("stepper_x: 1st harmonic, forward: larger with the "
                      "correction on than off, " + res["findings"][0]["text"]
                      .split("off, ")[1], said)
        self.assertFalse([t for t in said if "not reduced" in t])
        self.assertIn("stepper_x: " + res["advice"], said)

    def test_a_good_table_says_nothing_more(self):
        self.ON = {k: 0.1 for k in self.ON}
        res, said = self.verify()
        self.assertEqual(res["findings"], [])
        self.assertEqual(res["advice"], "")
        self.assertEqual(len([t for t in said if t.startswith("stepper_x: ")
                              and "harmonic" in t and "motor harmonics" not in t]), 0)

    def test_the_noise_of_a_verification_row_is_the_one_between_harmonics(self):
        # the floor mark and the page's dots keep their 0.40.3 meaning: the
        # stored noise is the second figure of a reading, not its scatter
        res, _ = self.verify()
        x = res["rows"][0]["dirs"]["pos"]
        self.assertAlmostEqual(x["noise_um"]["1"] / x["per_h"]["1"], 0.01, places=6)

    def test_statistics_stay_off_klippers_loop(self):
        self.verify()
        self.assertIn("work_out", self.offloaded)
        self.assertIn("save", self.offloaded)


if __name__ == "__main__":
    unittest.main()
