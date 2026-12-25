"""0.44.0: motor names (finding 41), no advice to pick a frequency range that
no setting changes, and a warning for a sensor whose readings never change
(I.md also-noticed)."""
import unittest

import numpy as np

from motioncal.analysis import vibrations as V

FS = 3200.


def passes(signal, speeds=(50., 100., 150., 200.), angles=(45., 135.)):
    out = []
    for a in angles:
        for v in speeds:
            for _ in range(2):
                t = 500. + np.arange(1420) / FS
                out.append({"angle": a, "speed": v, "t": t, "xyz": signal(t)})
    return out


class Names(unittest.TestCase):
    def test_voron_letters_with_the_stepper(self):
        self.assertEqual(V.motor_name("a"), "motor B (stepper_x)")
        self.assertEqual(V.motor_name("b"), "motor A (stepper_y)")
        self.assertEqual(V.motors_text({"a": 150., "b": 150.}),
                         "motor A (stepper_y) and motor B (stepper_x) at 150 mm/s")
        self.assertEqual(V.motor_label("a", {"too_narrow": False}),
                         "Motor B (stepper_x) resonance")
        # cartesian printers keep theirs
        self.assertEqual(V.motor_label("x", {}), "Motor X resonance")

    def test_corexy_result_carries_the_names(self):
        rng = np.random.default_rng(1)
        r = V.analyze("corexy", passes(lambda t: rng.normal(0, 50., (len(t), 3))))
        self.assertEqual(r["motor_names"], {"a": "motor B (stepper_x)",
                                            "b": "motor A (stepper_y)"})
        r = V.analyze("cartesian", passes(
            lambda t: rng.normal(0, 50., (len(t), 3)), angles=(0., 90.)))
        self.assertNotIn("motor_names", r)


class Warnings(unittest.TestCase):
    def test_a_sensor_that_never_changes(self):
        r = V.analyze("corexy", passes(lambda t: np.full((len(t), 3), 100.)))
        self.assertTrue([w for w in r.get("warnings", [])
                         if "did not change" in w], r.get("warnings"))

    def test_no_advice_to_pick_a_range_no_setting_changes(self):
        def high(t):
            x = np.zeros((len(t), 3))
            x[:, 0] = 2000. * np.sin(2 * np.pi * 1400. * t)
            return x
        r = V.analyze("corexy", passes(high))
        ws = " ".join(r.get("warnings", []))
        self.assertIn("lies above", ws)
        self.assertNotIn("pick a higher frequency range", ws)


if __name__ == "__main__":
    unittest.main()
