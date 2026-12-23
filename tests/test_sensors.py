import os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import numpy as np
from motioncal import sensors


def still(rate=3082., seconds=1.5, noise=30., seed=1):
    n = int(rate * seconds); rng = np.random.default_rng(seed)
    t = 100. + np.arange(n) / rate
    xyz = rng.normal(0, noise, (n, 3)) + np.array([190., -40., 9700.])
    return t, xyz


class Judge(unittest.TestCase):
    def test_working_adxl(self):
        r = sensors.judge(*still(), 1.5)
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["rate"], 3082., delta=3.)
        self.assertAlmostEqual(r["usable_hz"], 0.375 * 3082., delta=2.)
        self.assertFalse(r["gaps"]); self.assertTrue(r["gravity_ok"])
        self.assertEqual(r["vertical_axis"], "z")

    def test_silent_sensor(self):
        r = sensors.judge(np.zeros(0), np.zeros((0, 3)), 1.5)
        self.assertFalse(r["ok"]); self.assertIn("0 samples", r["error"])
        self.assertIn("NOT WORKING", sensors.sentence(dict(r, chip="adxl345")))

    def test_stuck_readings(self):
        t, xyz = still(); xyz[:] = xyz[0]
        r = sensors.judge(t, xyz, 1.5)
        self.assertFalse(r["ok"]); self.assertIn("same value", r["error"])

    def test_lost_data_is_flagged(self):
        t, xyz = still()
        t = np.concatenate([t[:2000], t[2100:]]); xyz = np.concatenate([xyz[:2000], xyz[2100:]])
        r = sensors.judge(t, xyz, 1.5)
        self.assertTrue(r["ok"]); self.assertTrue(r["gaps"])
        self.assertEqual(r["lost"], {"missing": 100})
        self.assertIn("DATA LOST", sensors.sentence(dict(r, chip="adxl345")))

    def test_slow_sensor_and_wrong_gravity(self):
        t, xyz = still(rate=400.); xyz[:, 2] -= 5000.
        r = sensors.judge(t, xyz, 1.5)
        self.assertAlmostEqual(r["usable_hz"], 150., delta=1.)
        self.assertEqual(r["gravity_state"], "bad"); self.assertFalse(r["gravity_ok"])

    def test_harmonic_speeds(self):
        # 3082 samples/s, 0.64 mm motor period: the 4th harmonic leaves the band at 185 mm/s
        v = sensors.harmonic_speeds(0.375 * 3082., 0.64)
        self.assertAlmostEqual(v[4], 184.9, delta=0.2)
        self.assertAlmostEqual(v[1], 739.7, delta=0.5)
        self.assertEqual(sensors.harmonic_speeds(None, 0.64), {})


class Integrity(unittest.TestCase):
    """The eight cases of the outside review (ML-006), on 3200 samples/s data."""
    def setUp(self):
        self.t, self.x = still(rate=3200.)

    def test_clean(self):
        r = sensors.judge(self.t, self.x, 1.5)
        self.assertTrue(r["ok"]); self.assertIsNone(r["lost"]); self.assertFalse(r["gaps"])

    def test_one_two_three_missing_samples(self):
        for k in (1, 2, 3):
            t = np.delete(self.t, range(2000, 2000 + k)); x = np.delete(self.x, range(2000, 2000 + k), 0)
            r = sensors.judge(t, x, 1.5)
            self.assertTrue(r["ok"]); self.assertEqual(r["lost"], {"missing": k}, k)
            # found and stated, but 1-3 in 4800 is not a failing link
            self.assertTrue(r["lost_minor"]); self.assertFalse(r["gaps"])
            self.assertIn("too few to affect", sensors.sentence(dict(r, chip="a")))

    def test_real_loss_is_a_fault(self):
        t = np.delete(self.t, range(2000, 2010)); x = np.delete(self.x, range(2000, 2010), 0)
        r = sensors.judge(t, x, 1.5)
        self.assertTrue(r["gaps"]); self.assertFalse(r["lost_minor"])
        self.assertIn("DATA LOST", sensors.sentence(dict(r, chip="a")))

    def test_duplicate_and_reversed_timestamps(self):
        t = self.t.copy(); t[2000] = t[1999]
        r = sensors.judge(t, self.x, 1.5); self.assertFalse(r["ok"]); self.assertIn("repeat or run backwards", r["error"])
        t = self.t.copy(); t[2000], t[2001] = self.t[2001], self.t[2000]
        self.assertFalse(sensors.judge(t, self.x, 1.5)["ok"])

    def test_nan_and_inf(self):
        x = self.x.copy(); x[2000, 1] = np.nan
        r = sensors.judge(self.t, x, 1.5); self.assertFalse(r["ok"]); self.assertIn("not numbers", r["error"])
        t = self.t.copy(); t[5] = np.inf
        self.assertFalse(sensors.judge(t, self.x, 1.5)["ok"])

    def test_short_recording(self):
        r = sensors.judge(self.t[:160], self.x[:160], 1.5)
        self.assertFalse(r["ok"]); self.assertIn("0.05 s of the 1.5 s", r["error"])

    def test_clock_jitter_is_not_a_missing_sample(self):
        rng = np.random.default_rng(5)
        t = self.t + rng.uniform(-0.2, 0.2, len(self.t)) / 3200.
        self.assertIsNone(sensors.judge(np.sort(t), self.x, 1.5)["lost"])

    def test_chip_counters(self):
        class Client: msgs = [{"data": [], "errors": 0, "overflows": 0}, {"data": [], "errors": 2, "overflows": 5}]
        self.assertEqual(sensors.counters(Client()), (2, 5))
        self.assertEqual(sensors.counters(object()), (None, None))
        r = sensors.judge(self.t, self.x, 1.5, errors=2, overflows=5)
        self.assertTrue(r["ok"]); self.assertEqual(r["lost"], {"errors": 2, "overflows": 5}); self.assertTrue(r["counters"])
        self.assertIn("5 buffer overflows", sensors.sentence(dict(r, chip="a")))
        r = sensors.judge(self.t, self.x, 1.5, errors=0, overflows=0)
        self.assertIsNone(r["lost"]); self.assertTrue(r["counters"])
        self.assertFalse(sensors.judge(self.t, self.x, 1.5)["counters"])


class Gravity(unittest.TestCase):
    def reading(self, g):
        t, x = still(); x[:, 2] += g - 9700.
        return sensors.judge(t, x, 1.5)

    def test_tiers(self):
        self.assertEqual(self.reading(9800.)["gravity_state"], "ok")
        self.assertIsNone(sensors.gravity_text(self.reading(9800.)))
        r = self.reading(10900.)                       # the Beacon on the test printer
        self.assertEqual(r["gravity_state"], "off"); self.assertTrue(r["gravity_ok"])
        txt = sensors.gravity_text(r)
        self.assertIn("11 % high", txt); self.assertIn("does not change frequencies", txt)
        self.assertNotIn("wrong", txt)
        r = self.reading(19600.)
        self.assertEqual(r["gravity_state"], "bad"); self.assertIn("readings are wrong", sensors.gravity_text(r))
        self.assertEqual(self.reading(4000.)["gravity_state"], "bad")


# -- axes map: mounting tilt (0.41.0) ------------------------------------------
def rot(axis, deg):
    c, s_ = np.cos(np.radians(deg)), np.sin(np.radians(deg))
    i, j = [(1, 2), (2, 0), (0, 1)]["xyz".index(axis)]
    m = np.eye(3)
    m[i, i] = m[j, j] = c
    m[i, j], m[j, i] = -s_, s_
    return m


def axes_recording(mount=None, noise=220., offset=(0., 0., 0.), back=True,
                   ring=0., seed=5, rate=3155., rock=0., rock_hz=45.):
    """The axes map test as MotionCal runs it: 20 mm along X, Y and Z and
    back, 1500 mm/s^2, 60 mm/s (Z at 8 mm/s), 0.6 s rests. `mount` turns the
    printer's axes into the chip's (rows = chip axes); `offset` is the
    chip's own resting offset in mm/s^2; `ring` adds a decaying 45 Hz
    oscillation after every change of acceleration (a fraction of it);
    `rock` puts such an oscillation (at `rock_hz`) on the two OTHER axes
    after every change of acceleration along X or Y: a toolhead that nods
    and twists when it is pushed."""
    accel = 1500.
    mount = np.eye(3) if mount is None else np.asarray(mount, float)
    t = 2600. + np.arange(int(8.3 * rate)) / rate
    rng = np.random.default_rng(seed)
    printer = np.zeros((len(t), 3))
    moves, t0 = {}, t[0] + 0.6
    for i, (ax, speed) in enumerate((("x", 60.), ("y", 60.), ("z", 8.))):
        ramp = speed / accel
        dur = 20. / speed + ramp if ax != "z" else 10. / speed + ramp
        for start, sign in ((t0, 1.), (t0 + dur + 0.6, -1.)):
            if sign < 0 and not back:
                continue
            for edge, step in ((start, sign), (start + ramp, -sign),
                               (start + dur - ramp, -sign), (start + dur, sign)):
                on = t >= edge
                printer[on, i] += step * accel
                if ring:
                    dt = t[on] - edge
                    printer[on, i] += (step * accel * ring * np.exp(-12. * dt)
                                       * np.sin(2 * np.pi * 45. * dt))
                if rock and ax != "z":
                    dt = t[on] - edge
                    wave = (step * accel * rock * np.exp(-12. * dt)
                            * np.sin(2 * np.pi * rock_hz * dt))
                    for other in range(3):
                        if other != i:
                            printer[on, other] += wave
        moves[ax] = (t0, t0 + dur, speed, 1)
        t0 += 2 * dur + 1.2
    printer[:, 2] += 9806.65
    xyz = printer @ mount.T + np.asarray(offset) + rng.normal(0, noise, (len(t), 3))
    return t, xyz.astype(np.float32), moves, accel


class MountingTilt(unittest.TestCase):
    """How far the chip sits tilted from the printer's axes. The real
    recording this was checked on (20261218-072517, ADXL345) reads X 2.0,
    Y 1.5, Z 2.1 degrees; the X and Y input shaper sweeps of the same run,
    read below 25 Hz, point 1.6 to 2.1 degrees off the same axes."""

    def tilt(self, **kw):
        from motioncal.analysis import axesmap
        t, xyz, moves, accel = axes_recording(**kw)
        return axesmap.analyze(t, xyz, moves, accel)

    def test_a_square_mount_reads_under_a_degree(self):
        r = self.tilt()
        self.assertEqual(r["result"], "ok")
        tl = r["tilt"]
        for ax in "xyz":       # the sensor's noise alone reads about 0.5
            self.assertLess(tl["axes"][ax]["deg"], 1.3, ax)
        self.assertFalse(tl["matters"])
        self.assertIsNone(tl["note"])
        self.assertEqual(tl["axes"]["x"]["readings"], 2)       # out and back
        self.assertTrue(tl["axes"]["z"]["computed"])
        self.assertFalse(tl["axes"]["x"]["computed"])
        self.assertIn("tilt against the printer's axes: X 0.", tl["text"])
        self.assertIn("° (± 2.5°), Y 0.", tl["text"])
        self.assertTrue(tl["square"])
        self.assertIn("Z 0.", tl["text"])
        self.assertIn("worked out from X and Y", tl["text"])

    def test_known_tilts_are_read_within_their_uncertainty(self):
        for axis, deg, want in (("z", 3., (3., 3., 0.)), ("x", 5., (0., 5., 5.)),
                                ("y", 2., (2., 0., 2.)), ("z", 8., (8., 8., 0.))):
            with self.subTest(axis=axis, deg=deg):
                tl = self.tilt(mount=rot(axis, deg))["tilt"]
                for ax, w in zip("xyz", want):
                    got = tl["axes"][ax]
                    self.assertAlmostEqual(got["deg"], w, delta=1.2, msg=ax)
                    # what the noise shows, and what is stated
                    if ax != "z":
                        self.assertTrue(0.4 < got["noise_deg"] < 1.1)
                    self.assertEqual(got["uncertainty_deg"], 2.5)
                self.assertAlmostEqual(tl["max_deg"], deg, delta=1.2)

    def test_the_reading_is_not_biased(self):
        # 12 recordings that differ only in their noise, turned 3 degrees
        from motioncal.analysis import axesmap
        got = []
        for seed in range(12):
            t, xyz, moves, accel = axes_recording(mount=rot("z", 3.), seed=seed)
            got.append(axesmap.analyze(t, xyz, moves, accel)["tilt"]["axes"]["x"])
        self.assertAlmostEqual(np.mean([g["deg"] for g in got]), 3., delta=0.3)
        # and the stated uncertainty is not smaller than the real scatter
        self.assertGreaterEqual(min(g["uncertainty_deg"] for g in got),
                                np.std([g["deg"] for g in got]))

    def test_where_the_motion_goes(self):
        # turned 5 degrees about Z: sin 5 = 8.7 % of X's motion reads on Y
        tl = self.tilt(mount=rot("z", 5.))["tilt"]
        self.assertAlmostEqual(tl["axes"]["x"]["onto"]["y"], 0.087, delta=0.012)
        self.assertLess(tl["axes"]["x"]["onto"]["z"], 0.02)
        self.assertAlmostEqual(tl["share"], 0.087, delta=0.012)
        self.assertFalse(tl["matters"])            # under 10 %

    def test_a_large_tilt_gets_a_note_and_the_map_stays(self):
        square, tilted = self.tilt(), self.tilt(mount=rot("x", 9.))
        tl = tilted["tilt"]
        self.assertTrue(tl["matters"])
        self.assertAlmostEqual(tl["limit_deg"], 5.74, delta=0.01)
        self.assertEqual(tl["limit_share"], 0.10)
        self.assertIn("tilted about 9°", tl["note"])
        self.assertRegex(tl["note"], r"up to 1[5-7] % of the motion along one "
                         "axis shows up on another")
        self.assertIn("the axes_map is not affected", tl["note"])
        for key in ("result", "found", "suggested", "change_needed", "computed"):
            self.assertEqual(tilted[key], square[key], key)
        self.assertEqual(tilted["warnings"], square["warnings"])

    def test_the_note_waits_until_the_tilt_reads_well_over_the_limit(self):
        # read as about 7 degrees: over the 5.74 limit, by less than the 2.5
        tl = self.tilt(mount=rot("x", 7.))["tilt"]
        self.assertGreater(tl["max_deg"], tl["limit_deg"])
        self.assertLess(tl["max_deg"] - tl["axes"]["y"]["uncertainty_deg"],
                        tl["limit_deg"])
        self.assertFalse(tl["matters"])
        self.assertIsNone(tl["note"])
        self.assertFalse(tl["square"])
        # a quiet sensor changes nothing in that: the floor is not noise
        self.assertFalse(self.tilt(mount=rot("x", 7.5), noise=20.)["tilt"]["matters"])
        tl = self.tilt(mount=rot("x", 9.), noise=20.)["tilt"]
        self.assertTrue(tl["matters"])
        self.assertIn("reads as tilted about 9°", tl["note"])
        self.assertNotIn("surely", tl["note"])
        self.assertNotIn("sits tilted", tl["note"])

    def test_a_rocking_toolhead_stays_inside_the_stated_uncertainty(self):
        # review of 0.41.0 (T1): motion on the other axes that is the same
        # out and back reads as tilt, and the stated +- 0.6 did not show
        # it. Here a quarter of every push shows on the other axes as a
        # decaying 45 Hz oscillation; the sensor is mounted square. (Six
        # recordings each at 30, 45, 60 and 90 Hz read 1.4 to 2.4 degrees
        # on average, 2.8 at most; with half of every push, 2.7 to 4.4.)
        quiet = self.tilt()["tilt"]
        tl = self.tilt(rock=0.25)["tilt"]
        self.assertGreater(tl["max_deg"], quiet["max_deg"] + 0.8)   # it does read
        self.assertEqual(tl["floor_deg"], 2.5)
        for ax in "xyz":
            a = tl["axes"][ax]
            self.assertGreaterEqual(a["uncertainty_deg"], 2.5, ax)
            self.assertLessEqual(a["deg"], a["uncertainty_deg"], ax)
        self.assertLess(tl["axes"]["x"]["noise_deg"], 1.1)      # noise cannot see it
        self.assertTrue(tl["square"])
        self.assertFalse(tl["matters"])
        self.assertIn("X %.1f° (± 2.5°)" % tl["axes"]["x"]["deg"], tl["text"])
        # a true 5 degrees with the same rocking: no note
        tl = self.tilt(mount=rot("x", 5.), rock=0.25)["tilt"]
        self.assertFalse(tl["matters"])
        self.assertFalse(tl["square"])
        # the reading itself is what it was (the floor changes what is
        # stated, not what is read)
        self.assertAlmostEqual(self.tilt(mount=rot("z", 3.))["tilt"]["axes"]["x"]["deg"],
                               3., delta=1.2)

    def test_the_chips_own_offset_is_not_read_as_tilt(self):
        # 914 mm/s^2 on Y at rest, as the ADXL345 of the first printer shows
        # (gravity alone would read 5.4 degrees)
        r = self.tilt(mount=rot("z", 2.), offset=(18., 914., -50.))
        tl = r["tilt"]
        self.assertAlmostEqual(tl["axes"]["x"]["deg"], 2., delta=1.2)
        self.assertLess(tl["axes"]["z"]["deg"], 1.3)
        self.assertFalse(tl["matters"])
        # the same recording without the offset reads the same tilt
        same = self.tilt(mount=rot("z", 2.))["tilt"]
        for ax in "xyz":
            self.assertAlmostEqual(tl["axes"][ax]["deg"], same["axes"][ax]["deg"],
                                   delta=0.02)

    def test_ringing_after_each_ramp_does_not_fake_a_tilt(self):
        tl = self.tilt(ring=0.5)["tilt"]
        self.assertLess(tl["max_deg"], 1.5)

    def test_a_turned_and_tilted_chip(self):
        # chip X reads printer -Y, chip Y reads printer X, plus 4 degrees
        turned = np.array([[0., -1., 0.], [1., 0., 0.], [0., 0., 1.]])
        r = self.tilt(mount=rot("z", 4.) @ turned)
        self.assertEqual((r["found"]["x"], r["found"]["y"]), ("y", "-x"))
        self.assertTrue(r["change_needed"])
        self.assertAlmostEqual(r["tilt"]["axes"]["x"]["deg"], 4., delta=1.2)
        self.assertAlmostEqual(r["tilt"]["axes"]["y"]["deg"], 4., delta=1.2)
        self.assertLess(r["tilt"]["axes"]["z"]["deg"], 1.3)

    def test_one_reading_when_the_way_back_is_not_recorded(self):
        tl = self.tilt(mount=rot("z", 3.), back=False)["tilt"]
        self.assertEqual(tl["axes"]["x"]["readings"], 1)
        self.assertIsNone(tl["axes"]["x"]["spread_deg"])
        self.assertAlmostEqual(tl["axes"]["x"]["deg"], 3., delta=1.5)

    def test_no_tilt_without_a_readable_move(self):
        from motioncal.analysis import axesmap
        t, xyz, moves, accel = axes_recording()
        xyz = np.random.default_rng(1).normal(0, 30, xyz.shape) + [0, 0, 9806.65]
        r = axesmap.analyze(t, xyz, moves, accel)
        # up to 0.40.3 this case (only the slow Z "move" clears the bar, by
        # drift) ended in a KeyError and the run had no axes result at all
        self.assertEqual(r["result"], "no motion seen")
        self.assertEqual(r["reason"], "neither the X nor the Y move was seen")
        self.assertIsNone(r["suggested"])
        self.assertNotIn("tilt", r)
        self.assertIsNone(axesmap.tilt(t, xyz, moves, accel,
                                       {"x": ("x", 1), "y": ("y", 1)}))

    def test_the_result_is_plain_json(self):
        import json
        from motioncal import runs
        text = json.dumps(runs.clean(self.tilt(mount=rot("x", 9.))))
        self.assertNotIn("NaN", text)


if __name__ == "__main__":
    unittest.main()
