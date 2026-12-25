"""0.44.0: the input shaper part of a run, whole: one bad recording keeps
the others (H.md 6), a half-written recording is skipped (J.md 9), and a
recording without a recommendation gives no config lines (finding 12)."""
import os
import shutil
import tempfile
import unittest

import numpy as np

from motioncal import runs

from test_0440_C_shaper_end import HAVE, KLIPPER, recording


def put(run_dir, axis, chip, t, xyz, name=None):
    info = {"chip": chip, "axis": axis, "repeat": 1, "accel_per_hz": 60.,
            "hz_per_sec": 1., "fmin": 5., "fmax": 135.,
            "plan": {"mode": "pulse", "carrier": False,
                     "window": [float(t[0]), float(t[-1])],
                     "duration_s": float(t[-1] - t[0])},
            "point": [150., 150., 20.]}
    path = os.path.join(run_dir, runs.RAW, name or "shaper_%s_%s.npz" % (axis, chip))
    runs.save_npz(path, {"t": np.asarray(t), "xyz": np.asarray(xyz, np.float32)},
                  info)
    return path


META = {"run_id": "20261225-010101",
        "discovery": {"limits": {"square_corner_velocity": 5., "max_accel": 10000.},
                      "kinematics": "corexy"}}


@unittest.skipUnless(HAVE, "stock Klipper not here")
class Recordings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mc0440c-run-")
        self.run = os.path.join(self.tmp, "runs", META["run_id"])
        os.makedirs(os.path.join(self.run, runs.RAW))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_one_bad_recording_keeps_the_others(self):
        t, xyz = recording([(48., .05, .5)])
        put(self.run, "y", "adxl345", t, xyz)
        # one sample with all time stamps equal: the firmware's code fails
        put(self.run, "x", "adxl345", np.full(3000, 1000.), np.zeros((3000, 3)))
        # a save cut short leaves this behind; it is not a recording
        with open(os.path.join(self.run, runs.RAW,
                               "shaper_x_beacon.npz.tmp.npz"), "wb") as f:
            f.write(b"PK\x03\x04 half")
        out = runs.analyze_shapers(self.run, META, KLIPPER)
        by = {(e["axis"], e["chip"]): e for e in out["tests"]}
        self.assertIn(("y", "adxl345"), by)
        self.assertTrue(by[("y", "adxl345")].get("recommended"))
        self.assertIn("error", by[("x", "adxl345")])
        self.assertNotIn(("x", "beacon"), by)
        self.assertEqual(len(out["tests"]), 2)

    def test_no_config_lines_without_a_recommendation(self):
        t, xyz = recording([(180., .05, .5)])
        put(self.run, "x", "adxl345", t, xyz)
        out = runs.analyze_shapers(self.run, META, KLIPPER)
        e = out["tests"][0]
        self.assertEqual(e["recommend"]["no_recommendation"], "above_sweep")
        self.assertIsNone(e["snippet"])
        self.assertTrue(e["untrusted"])


if __name__ == "__main__":
    unittest.main()
