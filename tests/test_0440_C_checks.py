"""0.44.0, findings 20 and 21: the accelerometer check suggests an axes_map
only when both moves are clearly seen on two different chip axes (never a
map naming one chip axis twice, never a mirror image), and clipping is read
from a flat top in the data instead of a fixed 16 g."""
import unittest

import numpy as np

from motioncal.analysis import axesmap, checks

FS = 3200.
G = 9806.65


def moves():
    out, t0 = [], 1.0
    for xr, yr in ((1, 0), (-1, 0), (0, 1), (0, -1)) * 3:
        for sign in (1, -1):              # accelerate, then brake
            out.append({"print_time": t0, "move_t": 0.1, "accel": 3000. * sign,
                        "x_r": xr, "y_r": yr})
            t0 += 0.15
    return out, t0 + 0.5


def record(gx, gy, seed=0):
    """gx, gy: chip axis rows (3) that each commanded axis appears on."""
    mv, end = moves()
    t = np.arange(0., end, 1. / FS)
    ax, ay = checks.commanded(t, mv)
    xyz = np.outer(ax, gx) + np.outer(ay, gy)
    xyz[:, 2] += 9810.
    xyz += np.random.default_rng(seed).normal(0., 150., xyz.shape)
    return t, xyz, mv


class AxesMap(unittest.TestCase):
    def test_a_move_not_felt_gets_no_suggestion(self):
        for seed in range(8):
            t, xyz, mv = record([1, 0, 0], [0, 0, 0], seed)   # Y not felt
            r = checks.motion(t, xyz, mv, "x,y,z")
            self.assertFalse(r["ok"])
            self.assertNotIn("suggested_axes_map", r, seed)
            self.assertIn("MOTIONCAL_AXES_MAP", r["advice"])
            self.assertIn("Y", r["advice"])

    def test_nothing_felt(self):
        t, xyz, mv = record([0, 0, 0], [0, 0, 0])
        r = checks.motion(t, xyz, mv, "x,y,z")
        self.assertNotIn("suggested_axes_map", r)

    def test_a_real_turned_mount_gets_a_proper_map(self):
        # chip turned 180 degrees about Y: X reads -x, Y reads y (Z is -z)
        t, xyz, mv = record([-1, 0, 0], [0, 1, 0])
        r = checks.motion(t, xyz, mv, "x,y,z")
        self.assertEqual(r["suggested_axes_map"], "-x,y,-z")
        # swapped X and Y
        t, xyz, mv = record([0, 1, 0], [1, 0, 0])
        r = checks.motion(t, xyz, mv, "x,y,z")
        self.assertEqual(r["suggested_axes_map"], "y,x,-z")

    def test_never_one_chip_axis_twice(self):
        self.assertIsNone(checks.suggest_map("x,y,z", {
            "x": {"axis": "x", "sign": 1, "gain": 1.}, "y": {"axis": "x", "sign": -1, "gain": -1.}}))


class Clipping(unittest.TestCase):
    def wave(self, amp_g, clip_g=None, n=32000):
        t = np.arange(n) / FS
        v = amp_g * G * np.sin(2 * np.pi * 60. * t)
        if clip_g:
            v = np.clip(v, -clip_g * G, clip_g * G)
        return np.round(v / (0.0039 * G)) * (0.0039 * G)       # chip counts

    def test_flat_top_on_any_range(self):
        for clip in (15.45, 8., 4., 2.5):            # ADXL345 X/Y, MPU 8 g, ...
            v = self.wave(3 * clip, clip)
            self.assertGreater(axesmap.flat_top(v), 1000, clip)

    def test_no_false_flag(self):
        self.assertEqual(axesmap.flat_top(self.wave(10.)), 0)
        rest = np.round((1000. + np.random.default_rng(1).normal(0, 2, 5000)))
        self.assertEqual(axesmap.flat_top(rest * 0.0039 * G), 0)    # 1 g at rest
        self.assertEqual(axesmap.flat_top(np.full(100, 3. * G)), 0)

    def test_health_reports_it(self):
        v = self.wave(9., 4.)
        xyz = np.column_stack([v, np.zeros_like(v), np.full_like(v, G)])
        h = axesmap.health(np.arange(len(v)) / FS, xyz)
        self.assertTrue(h["degraded"])
        self.assertGreater(h["saturated"], 0)


if __name__ == "__main__":
    unittest.main()
