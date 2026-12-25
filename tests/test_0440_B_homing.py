"""0.44.0 helper B, sensorless homing tune (finding 18): braking distance
against MARGIN, an unsteady recommended value gets its own grade and is not
offered, an early stop below the upper edge lowers the edge, a rail with two
endstops is refused."""
import unittest

from motioncal import exp_homing as H


class G:
    def __init__(self, **kw):
        self.kw = {k: str(v) for k, v in kw.items()}

    def get_float(self, k, default=None, **kw):
        return float(self.kw[k]) if k in self.kw else default


def plan(speed=80., accel=500.):
    return {"period_mm": 0.8, "homing_speed": speed, "default_accel": accel,
            "position_endstop": 300., "position_min": 0., "position_max": 300.,
            "positive_dir": True, "homing_retract_dist": 5., "axis": "x",
            "run_current": 0.8, "current_max": 0.8, "other_min": 0.,
            "other_max": 300.}


class Braking(unittest.TestCase):
    def test_margin_widened_when_not_given(self):
        o = H._options(G(), plan(80., 500.), 5000.)
        # 80^2 / (2 x 500) = 6.4 mm, plus one period 0.8 mm
        self.assertAlmostEqual(o["margin"], 7.2)
        self.assertTrue(o["margin_widened"])

    def test_refused_when_margin_given(self):
        with self.assertRaises(H.HomingError) as cm:
            H._options(G(MARGIN=1, ACCEL=600), plan(80., 3000.), 5000.)
        text = str(cm.exception)
        self.assertIn("ACCEL", text)
        self.assertIn("MARGIN", text)

    def test_refused_beyond_ten_mm(self):
        with self.assertRaises(H.HomingError):
            H._options(G(), plan(120., 500.), 5000.)

    def test_refusal_names_the_accel_that_works_with_ten_mm(self):
        # R1 finding 11: MARGIN not given could go up to 10 mm, so the ACCEL
        # named is the one that works with 10 mm: 120^2 / (2 x 9.2) = 783
        with self.assertRaises(H.HomingError) as cm:
            H._options(G(), plan(120., 500.), 5000.)
        self.assertIn("ACCEL=783", str(cm.exception))

    def test_ordinary_case_unchanged(self):
        o = H._options(G(), plan(40., 3000.), 5000.)
        self.assertFalse(o.get("margin_widened"))
        self.assertAlmostEqual(o["margin"], 3.2)


class Grades(unittest.TestCase):
    def test_unsteady(self):
        r = {"status": "ok", "width": 50, "lower": 70, "upper": 120,
             "recommended": 87, "unsteady": True, "unsteady_fails": 3,
             "unsteady_of": 3, "axis": "x", "field_name": "SGTHRS"}
        word, text = H.grade(r)
        self.assertEqual(word, "unsteady")
        self.assertIn("not offered", H._headline(r))
        self.assertIn("3 of its own 3", text)

    def test_early_stop_lowers_the_upper_edge(self):
        sc = H.scale_of(H.SGTHRS)
        bad = 0
        for seed in range(40):
            ax = H.SimAxis(sc, 120, 70, 55, jitter=3.0, seed=seed)
            r = H.Session(sc, 0.8, 3.2, ax.trial, repeats=3, name="SGTHRS").run()
            if r.get("status") in ("ok", "narrow") and r["lower"] == r["upper"] \
                    and r["upper"] >= 110:
                bad += 1            # 0.43.1: a one-value window at the top
        self.assertEqual(bad, 0)

    def test_seed_4_finds_the_window(self):
        sc = H.scale_of(H.SGTHRS)
        ax = H.SimAxis(sc, 120, 70, 55, jitter=3.0, seed=4)
        r = H.Session(sc, 0.8, 3.2, ax.trial, repeats=3, name="SGTHRS").run()
        self.assertGreater(r["upper"] - r["lower"], 20)


class Rail(unittest.TestCase):
    def test_two_endstops_refused(self):
        class R:
            def get_steppers(self):
                class S:
                    def get_name(self):
                        return "stepper_x"
                return [S()]

            def get_endstops(self):
                return [("a", "stepper_x"), ("b", "stepper_x1")]

        class Kin:
            rails = [R(), R(), R()]

        class TH:
            def get_kinematics(self):
                return Kin()

        class ML:
            def _toolhead(self):
                return TH()
        rail = H._rail(ML(), "x")
        with self.assertRaises(H.HomingError) as cm:
            H.check_one_endstop(rail, "x")
        self.assertIn("2 endstops", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
