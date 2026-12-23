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


if __name__ == "__main__":
    unittest.main()
