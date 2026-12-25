"""MotionCal 0.41.0: the vibrations test's analysis.

Speeds to avoid come from each measured direction's own curve, must lie
inside the tested range and stand clear of the pass-to-pass scatter; a curve
still rising at the top is reported on its own; the motor resonance uses a
long window with the window's own width removed.

After the review of 0.41.0 (development notes 0.41.0, review-vib, VIB2.md): one
yardstick for the speeds to avoid and the quiet ranges, a peak measured
against the level just around it, a steady out/back difference taken out of
the scatter, "still rising" only for a curve that still climbs, and the
wording of the card. Those tests are the classes from OneYardstick on.

All signals here are synthetic and built in this file (numpy only): white
noise through second-order resonators, each pass scaled so that its energy,
as the analysis measures it, follows a known energy-against-speed curve times
a known scatter. "15 % scatter" means the median difference between the two
passes at one speed is 15 % of their mean, the figure the analysis reports
as `scatter` (the real runs of 0.41.0's cross-check: 6 to 13 %).

tests/data/vib_pass_energies.json holds the energy of every pass of the two
real vibrations tests of that cross-check (derived numbers, no recordings;
see its "about").
"""
import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from motioncal.analysis import vibrations as V  # noqa: E402

FS = 3155.0
SPEEDS = list(range(100, 301, 10))
MOTORS = {45.: [(120., 0.03, 1.0), (40., 0.10, 0.3)],     # motor A
          135.: [(150., 0.05, 1.0), (40., 0.10, 0.3)]}    # motor B
MEDIAN_OF_DIFF = 0.954      # median |a - b| / mean of two passes = 0.954 sigma


def resonant_noise(rng, n, modes, floor=0.05, fs=FS):
    """n x 3 samples of white noise through resonators [(f0, zeta, gain)]
    plus a broadband floor (filtered in the frequency domain on a longer
    buffer, the middle cut out)."""
    big = 1 << int(math.ceil(math.log2(n + 4096)))
    spec = np.fft.rfft(rng.normal(0, 1, (big, 3)), axis=0)
    f = np.fft.rfftfreq(big, 1 / fs)
    h = np.full(len(f), floor, complex)
    for f0, z, g in modes:
        h = h + g / (1 - (f / f0) ** 2 + 2j * z * f / f0)
    x = np.fft.irfft(spec * h[:, None], n=big, axis=0)
    a = (big - n) // 2
    return x[a:a + n]


def passes_for(rng, level, scatter=0.0, speeds=SPEEDS, angles=(45., 135.),
               n=1420, modes=MOTORS, npass=2):
    """Two passes per angle and speed whose energy is level(angle, speed)
    times a lognormal factor giving the wanted median pass-to-pass
    difference."""
    sigma = scatter / MEDIAN_OF_DIFF
    out = []
    for ang in angles:
        for v in speeds:
            for _ in range(npass):
                x = resonant_noise(rng, n, modes[ang])
                t = 500.0 + np.arange(n) / FS
                fr, ps = V.psd(t, x)
                e = V.energy(fr, ps, 1000.)[0]
                want = level(ang, v) * math.exp(rng.normal(0, sigma))
                out.append({"angle": ang, "speed": float(v), "t": t,
                            "xyz": x * math.sqrt(want / e)})
    return out


def bump(centre, height, width=12.):
    return lambda ang, v: 1.0 + (height - 1.) * math.exp(
        -((v - centre) / width) ** 2)


def rising(ang, v):
    return 1.0 + 1.5 * ((v - 100.) / 200.) ** 2


def flat(ang, v):
    return 1.0


class Acceptance(unittest.TestCase):
    """Item 7 of the 0.41.0 contract, on synthetic passes."""

    def test_a_smooth_rise_is_not_a_speed_to_avoid(self):
        seen = []
        for seed in range(6):
            r = V.analyze("corexy", passes_for(np.random.default_rng(seed),
                                               rising, 0.15))
            seen.append(r["scatter"])
            self.assertEqual(r["avoid"], [], "seed %d" % seed)
            top = r["rising"]["top"]
            self.assertIsNotNone(top, "seed %d" % seed)
            self.assertEqual(top["speed"], 300.)
            self.assertTrue(set(top["angles"]) <= {45., 135.})
            self.assertIsNone(r["rising"]["bottom"])
            self.assertIn("Still rising at the top of the tested range "
                          "(300 mm/s)", V.rising_text(r)[0])
            self.assertIn("test higher", V.rising_text(r)[0])
        # the scatter the analysis reports is the 15 % that was put in (one
        # recording's own figure wanders by about a quarter: 42 pairs)
        self.assertAlmostEqual(float(np.mean(seen)), 0.15, delta=0.03)
        self.assertTrue(all(0.07 < x < 0.24 for x in seen))

    def test_b_bump_on_the_motor_directions_names_the_xy_speed(self):
        for seed, sc in ((1, 0.10), (2, 0.15)):
            r = V.analyze("corexy", passes_for(np.random.default_rng(seed),
                                               bump(180., 4.), sc))
            self.assertEqual(len(r["avoid"]), 1, "seed %d" % seed)
            e = r["avoid"][0]
            self.assertLessEqual(abs(e["speed"] - 180.), 10.)
            self.assertEqual(e["angles"], [45., 135.])
            self.assertEqual(sorted(e["motor_speeds"]), ["a", "b"])
            self.assertAlmostEqual(e["motor_speeds"]["a"],
                                   e["speed"] * math.sqrt(2), places=3)
            self.assertGreater(e["ratio"], 2.5)
            same = e["same_motor_speed"]
            self.assertEqual(len(same), 1)
            self.assertEqual(same[0]["angles"], [0., 90.])
            self.assertAlmostEqual(same[0]["speed"], e["speed"] * math.sqrt(2),
                                   places=2)
            self.assertTrue(same[0]["in_range"])
            if e["speed"] == 180.:
                self.assertAlmostEqual(same[0]["speed"], 254.6, delta=0.1)
                self.assertIn("The same motor speed along X and Y: 255 mm/s",
                              V.avoid_text(e, 100., 300.))
            self.assertIsNone(r["rising"]["top"])
            # item 5: no recommended range holds a speed to avoid
            for q in r["speed_ranges"]:
                self.assertFalse(q["from"] <= e["speed"] <= q["to"])

    def test_c_five_times_bump_at_200(self):
        r = V.analyze("corexy", passes_for(np.random.default_rng(3),
                                           bump(200., 5.), 0.12))
        self.assertEqual([e["speed"] for e in r["avoid"]], [200.])
        # 200 x sqrt 2 = 283 mm/s along X and Y is inside 100..300
        q = r["avoid"][0]["same_motor_speed"][0]
        self.assertAlmostEqual(q["speed"], 282.8, delta=0.1)
        self.assertTrue(q["in_range"])

    def test_d_flat_with_18_percent_scatter_gives_nothing(self):
        clean = 0
        for seed in range(20):
            r = V.analyze("corexy", passes_for(np.random.default_rng(100 + seed),
                                               flat, 0.18))
            clean += (r["avoid"] == [])
        self.assertGreaterEqual(clean, 19)

    def test_e_bump_at_the_second_highest_speed_is_a_peak_not_a_rise(self):
        for seed in range(3):
            r = V.analyze("corexy", passes_for(np.random.default_rng(seed),
                                               bump(290., 4.), 0.05))
            self.assertEqual([e["speed"] for e in r["avoid"]], [290.],
                             "seed %d" % seed)
            self.assertEqual(r["avoid"][0]["angles"], [45., 135.])
            self.assertIsNone(r["rising"]["top"], "seed %d" % seed)
            # 290 x sqrt 2 = 410 mm/s is above the tested range
            q = r["avoid"][0]["same_motor_speed"][0]
            self.assertFalse(q["in_range"])
            self.assertIn("above the tested range",
                          V.avoid_text(r["avoid"][0], 100., 300.))

    def test_bump_on_one_motor_only_names_that_motor(self):
        def level(ang, v):
            return bump(180., 4.)(ang, v) if ang == 135. else 1.0
        r = V.analyze("corexy", passes_for(np.random.default_rng(5), level,
                                           0.10))
        self.assertEqual(len(r["avoid"]), 1)
        e = r["avoid"][0]
        self.assertEqual((e["speed"], e["angles"]), (180., [135.]))
        self.assertEqual(list(e["motor_speeds"]), ["b"])
        self.assertTrue(V.avoid_text(e, 100., 300.).startswith(
            "180 mm/s on the 135° diagonal: motor A (stepper_y) at 255 mm/s, "))


class PeakRule(unittest.TestCase):
    """speed_peaks on energies given directly."""
    S = list(range(100, 301, 10))

    def both(self, y):
        return [[v * 0.97, v * 1.03] for v in y]

    def test_interior_peak(self):
        y = [1.] * 21
        y[8] = 2.0
        r = V.speed_peaks(self.S, self.both(y), 0.10)
        self.assertEqual([p["speed"] for p in r["peaks"]], [180.])
        self.assertAlmostEqual(r["peaks"][0]["ratio"], 2.0, places=6)
        self.assertIsNone(r["top"])
        self.assertIsNone(r["bottom"])

    def test_the_highest_speed_is_never_a_peak(self):
        # 0.40.3 called the last point a peak ("avoid 300")
        y = [1. + 0.1 * i for i in range(21)]
        r = V.speed_peaks(self.S, self.both(y), 0.10)
        self.assertEqual(r["peaks"], [])
        self.assertEqual(r["top"]["speed"], 300.)
        y = y[::-1]
        r = V.speed_peaks(self.S, self.both(y), 0.10)
        self.assertEqual(r["peaks"], [])
        self.assertIsNone(r["top"])
        self.assertEqual(r["bottom"]["speed"], 100.)

    def test_a_plateau_reached_early_is_not_rising(self):
        y = [1.] * 6 + [3.] * 15
        y[9] = 3.2                      # the plateau's highest point, mid-way
        r = V.speed_peaks(self.S, self.both(y), 0.10)
        self.assertEqual(r["peaks"], [])
        self.assertIsNone(r["top"])

    def test_small_bump_is_not_listed(self):
        y = [1.] * 21
        y[8] = 1.4                      # under 1.5 times its surroundings
        self.assertEqual(V.speed_peaks(self.S, self.both(y), 0.05)["peaks"], [])

    def test_threshold_follows_the_scatter(self):
        y = [1.] * 21
        y[8] = 1.7
        self.assertEqual(len(V.speed_peaks(self.S, self.both(y), 0.10)["peaks"]), 1)
        # 1 + 4 x 0.20 = 1.8: the same bump is inside the scatter
        self.assertEqual(V.speed_peaks(self.S, self.both(y), 0.20)["peaks"], [])

    def test_a_disturbance_in_one_pass_does_not_count(self):
        p = [[1., 1.]] * 21
        p = [list(x) for x in p]
        p[8] = [3.2, 1.05]              # mean 2.1, one pass sees nothing
        r = V.speed_peaks(self.S, p, 0.10)
        self.assertEqual(r["peaks"], [])
        self.assertEqual([q["speed"] for q in r["one_pass"]], [180.])
        p[8] = [2.4, 1.8]               # both passes see it
        r = V.speed_peaks(self.S, p, 0.10)
        self.assertEqual([q["speed"] for q in r["peaks"]], [180.])
        self.assertEqual(r["one_pass"], [])

    def test_single_pass_needs_a_larger_margin(self):
        p = [[1., 1.] for _ in range(21)]
        p[8] = [1.8]                    # one pass only at this speed
        # two passes: 1 + 4 x 0.15 = 1.6; one pass: 1 + 4 x 0.15 x 1.41 = 1.85
        self.assertEqual(V.speed_peaks(self.S, p, 0.15)["peaks"], [])
        p[8] = [1.8, 1.8]
        self.assertEqual(len(V.speed_peaks(self.S, p, 0.15)["peaks"]), 1)

    def test_no_scatter_known_uses_the_stated_fallback(self):
        y = [1.] * 21
        y[8] = 1.7
        p = [[v] for v in y]            # single passes everywhere
        self.assertIsNone(V.pass_scatter(p))
        # 1 + 4 x 0.15 x 1.41 = 1.85 > 1.7
        self.assertEqual(V.speed_peaks(self.S, p, None)["peaks"], [])
        y[8] = 2.0
        self.assertEqual(len(V.speed_peaks(self.S, [[v] for v in y], None)["peaks"]), 1)

    def test_fine_steps_give_one_peak_per_bump(self):
        rng = np.random.default_rng(4)
        s = list(range(100, 301, 2))
        y = [1. + 3. * math.exp(-((v - 180.) / 12.) ** 2) for v in s]
        p = [[v * math.exp(rng.normal(0, 0.08)) for _ in range(2)] for v in y]
        r = V.speed_peaks(s, p, V.pass_scatter(p))
        self.assertEqual(len(r["peaks"]), 1)
        self.assertLessEqual(abs(r["peaks"][0]["speed"] - 180.), 6.)

    def test_same_result_at_step_5_and_10(self):
        for step in (5, 10):
            s = list(range(20, 301, step))
            y = [1 + 5 * math.exp(-((v - 150) / 12.) ** 2) for v in s]
            r = V.speed_peaks(s, self.both(y), 0.10)
            self.assertEqual([p["speed"] for p in r["peaks"]], [150.])

    def test_too_few_speeds(self):
        r = V.speed_peaks([100, 200], [[1., 1.], [5., 5.]], 0.1)
        self.assertEqual((r["peaks"], r["top"], r["bottom"]), ([], None, None))

    def test_pass_scatter(self):
        self.assertAlmostEqual(V.pass_scatter([[0.9, 1.1], [1.0, 1.0],
                                               [0.8, 1.2], [5.0]]), 0.2)
        self.assertIsNone(V.pass_scatter([[1.0], [2.0]]))


class MotorSpeeds(unittest.TestCase):
    def test_corexy_diagonal_to_x_and_y(self):
        q = V.same_motor_speed("corexy", 45., 180., 100., 300.)
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["angles"], [0., 90.])
        self.assertAlmostEqual(q[0]["speed"], 180. * math.sqrt(2), places=2)
        self.assertTrue(q[0]["in_range"])
        self.assertFalse(V.same_motor_speed("corexy", 135., 250., 100., 300.)
                         [0]["in_range"])

    def test_corexy_x_to_the_diagonals_and_y(self):
        q = V.same_motor_speed("limited_corexy", 0., 250., 100., 300.)
        by = {tuple(x["angles"]): x["speed"] for x in q}
        self.assertAlmostEqual(by[(45., 135.)], 250. / math.sqrt(2), places=2)
        self.assertAlmostEqual(by[(90.,)], 250., places=6)

    def test_cartesian_axis_to_the_diagonals(self):
        q = V.same_motor_speed("cartesian", 0., 100., 50., 300.)
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0]["angles"], [45., 135.])
        self.assertAlmostEqual(q[0]["speed"], 100. * math.sqrt(2), places=2)

    def test_other_angles_have_no_equivalent(self):
        self.assertEqual(V.same_motor_speed("corexy", 22.5, 180., 100., 300.), [])

    def _found(self, **peaks):
        out = {}
        for ang, speeds in peaks.items():
            out[float(ang[1:])] = {"peaks": [
                {"speed": float(s), "energy": 4., "base": 1., "ratio": r,
                 "passes": 2} for s, r in speeds], "one_pass": [],
                "top": None, "bottom": None}
        return out

    def test_same_speed_on_two_directions_is_one_entry(self):
        av = V.avoid_list("corexy", self._found(a45=[(220, 1.8)],
                                                a135=[(220, 2.2), (120, 3.)]),
                          100., 300., 10.)
        self.assertEqual([e["speed"] for e in av], [120., 220.])
        self.assertEqual(av[1]["angles"], [45., 135.])
        self.assertAlmostEqual(av[1]["ratio"], 2.2)
        self.assertEqual(av[0]["angles"], [135.])
        self.assertEqual(list(av[0]["motor_speeds"]), ["b"])

    def test_neighbouring_speeds_stay_apart(self):
        av = V.avoid_list("corexy", self._found(a45=[(130, 1.8)],
                                                a135=[(120, 3.)]),
                          100., 300., 10.)
        self.assertEqual([(e["speed"], e["angles"]) for e in av],
                         [(120., [135.]), (130., [45.])])

    def test_the_xy_twin_of_a_motor_peak_is_not_listed_twice(self):
        # measured along X too: the 180 mm/s motor peak shows at 250 there
        av = V.avoid_list("corexy", self._found(a45=[(180, 4.)],
                                                a135=[(180, 4.)],
                                                a0=[(250, 3.)]),
                          100., 300., 10.)
        self.assertEqual([e["speed"] for e in av], [180.])
        self.assertTrue(av[0]["same_motor_speed"][0]["seen"])
        self.assertIn("(seen there too)", V.avoid_text(av[0], 100., 300.))
        # a peak along X that no motor peak explains is its own entry
        av = V.avoid_list("corexy", self._found(a45=[(180, 4.)],
                                                a0=[(150, 3.)]),
                          100., 300., 10.)
        self.assertEqual([e["speed"] for e in av], [150., 180.])
        self.assertEqual(sorted(av[0]["motor_speeds"]), ["a", "b"])
        self.assertIn("150 mm/s along X: motor A (stepper_y) and motor B (stepper_x) at 150 mm/s",
                      V.avoid_text(av[0], 100., 300.))

    def test_no_motor_speed_is_named_that_only_some_directions_have(self):
        """0.41.0 review. With more directions than the principal ones, two
        peaks at one tested speed can turn the same motor at different
        speeds (Cartesian, 180 mm/s: the X motor runs at 180 along X and at
        174 at 15 degrees). The one entry they share must not give one
        direction's motor speeds as if they held for all of them."""
        av = V.avoid_list("cartesian", self._found(a15=[(180, 4.9)],
                                                   a30=[(180, 4.5)]),
                          100., 300., 10.)
        self.assertEqual([(e["speed"], e["angles"]) for e in av],
                         [(180., [15., 30.])])
        self.assertEqual(av[0]["motor_speeds"], {})
        text = V.avoid_text(av[0], 100., 300.)
        self.assertTrue(text.startswith(
            "180 mm/s at 15° and 30°, 4.9 times the level around it."), text)
        self.assertNotIn("174", text)
        self.assertNotIn("47 mm/s", text)
        # (the review's own example had X in place of 30 degrees. Since the
        # peaks are grouped by motor speed, a peak at 15 degrees with the X
        # motor at 174 mm/s is noted under the entry found along X, 180
        # mm/s, one speed step away; no motor speed of 15 degrees is named)
        av = V.avoid_list("cartesian", self._found(a0=[(180, 4.9)],
                                                   a15=[(180, 4.5)]),
                          100., 300., 10.)
        self.assertEqual([(e["speed"], e["angles"]) for e in av],
                         [(180., [0.])])
        self.assertEqual(av[0]["motor_speeds"], {"x": 180.})
        self.assertEqual(av[0]["seen_at"], [{"angle": 15., "speed": 180.}])
        text = V.avoid_text(av[0], 100., 300.)
        self.assertTrue(text.startswith(
            "180 mm/s along X: the X motor at 180 mm/s, 4.9 times the level "
            "around it."), text)
        self.assertTrue(text.endswith(
            "Seen again at 15°, at the same motor speed."), text)
        self.assertNotIn("174", text)
        self.assertNotIn("47 mm/s", text)
        # CoreXY: X and 22.5 degrees at one speed do not agree either
        av = V.avoid_list("corexy", self._found(a0=[(200, 2.4)],
                                                **{"a22.5": [(200, 2.3)]}),
                          100., 300., 10.)
        self.assertEqual(av[0]["motor_speeds"], {})
        # directions that do agree keep their motors: both diagonals (one
        # motor each), X with Y, and two directions mirrored about an axis
        av = V.avoid_list("corexy", self._found(a45=[(220, 1.8)],
                                                a135=[(220, 2.2)]),
                          100., 300., 10.)
        self.assertEqual(sorted(av[0]["motor_speeds"]), ["a", "b"])
        av = V.avoid_list("corexy", self._found(a0=[(200, 2.)],
                                                a90=[(200, 2.)]),
                          100., 300., 10.)
        self.assertEqual(av[0]["motor_speeds"], {"a": 200., "b": 200.})
        av = V.avoid_list("cartesian", self._found(**{"a22.5": [(200, 2.)],
                                                      "a157.5": [(200, 2.)]}),
                          100., 300., 10.)
        self.assertIn("the X motor at 185 mm/s and the Y motor at 77 mm/s",
                      V.avoid_text(av[0], 100., 300.))

    def test_words(self):
        self.assertEqual(V.where_text([45., 135.]), "on both diagonals")
        self.assertEqual(V.where_text([225.]), "on the 45° diagonal")
        self.assertEqual(V.where_text([22.5]), "at 22.5°")
        self.assertEqual(V.motors_text({"x": 100., "y": 100.}),
                         "the X and Y motors at 100 mm/s")
        self.assertEqual(V.motors_text({"a": 277.2, "b": 114.8}),
                         "motor A (stepper_y) at 115 mm/s and motor B (stepper_x) at 277 mm/s")
        # an entry stored by 0.40.3 has a speed and nothing else to say
        self.assertEqual(V.avoid_text({"speed": 270., "energy": 1.,
                                       "x_median": 1.7}), "270 mm/s")


class Ranges(unittest.TestCase):
    def test_a_speed_to_avoid_splits_a_range(self):
        s = [100, 110, 120, 130, 140, 150, 160]
        e = [1., 1., 1.2, 1., 1., 1., 10.]
        self.assertEqual([(r["from"], r["to"]) for r in V.ranges(s, e)],
                         [(100., 150.)])
        self.assertEqual([(r["from"], r["to"])
                          for r in V.ranges(s, e, skip=[120.])],
                         [(100., 110.), (130., 150.)])

    def test_ranges_use_the_worst_measured_direction(self):
        def level(ang, v):              # quiet on 45, rough above 200 on 135
            return 1.0 if ang == 45. or v < 200 else 6.0
        r = V.analyze("corexy", passes_for(np.random.default_rng(8), level,
                                           0.08))
        self.assertEqual(r["speed_ranges_basis"], "worst measured direction")
        self.assertEqual(len(r["energy_vs_speed_worst"]), len(r["speeds"]))
        self.assertTrue(all(q["to"] < 200. for q in r["speed_ranges"]))
        self.assertTrue(r["speed_ranges"])
        worst = np.maximum(r["measured"]["45.0"], r["measured"]["135.0"])
        np.testing.assert_allclose(r["energy_vs_speed_worst"], worst)

    def test_a_peak_seen_again_along_x_and_y_is_not_inside_a_range(self):
        """0.41.0 review. Motor A is rough at 180 mm/s on its diagonal; along
        X and Y the same motor speed shows as a peak at 250 mm/s, which the
        list notes as "(seen there too)" instead of repeating it. It is
        still a peak of a measured direction, so no range may hold it, even
        when a much larger peak elsewhere (120 mm/s on 135 degrees) puts it
        under the 30 % line."""
        def level(ang, v):
            if ang == 45.:
                return 4.0 if v == 180 else 1.0
            if ang == 135.:
                return 25.0 if v == 120 else 1.0
            return 2.5 if v == 250 else 1.0
        modes = {a: MOTORS[45.] for a in (0., 45., 90., 135.)}
        r = V.analyze("corexy", passes_for(np.random.default_rng(11), level,
                                           0.05, angles=(0., 45., 90., 135.),
                                           modes=modes))
        self.assertEqual([e["speed"] for e in r["avoid"]], [120., 180.])
        self.assertTrue(r["avoid"][1]["same_motor_speed"][0]["seen"])
        self.assertTrue(r["speed_ranges"])
        for q in r["speed_ranges"]:
            for s in (120., 180., 250.):
                self.assertFalse(q["from"] <= s <= q["to"],
                                 "range %g-%g holds the peak at %g mm/s"
                                 % (q["from"], q["to"], s))


class MotorResonance(unittest.TestCase):
    def test_known_resonances_within_tolerance(self):
        """120 Hz, damping 0.03 and 150 Hz, damping 0.05: frequency within
        1.5 Hz, damping within 25 % (the contract's target). One recording
        is 42 passes, so the damping figure scatters: over 40 seeds it is
        right on average and spreads by 13 % (120 Hz) and 9 % (150 Hz), so
        about one recording in twenty lands outside 25 % at 120 Hz
        (development notes 0.41.0, VIB). Here: 12 recordings, the frequency
        always inside, the damping inside in at least 11, right on
        average within 10 %."""
        truth = {"a": (120., 0.03), "b": (150., 0.05)}
        got = {"a": [], "b": []}
        for seed in range(12):
            r = V.analyze("corexy", passes_for(np.random.default_rng(seed),
                                               flat, 0.10))
            for m, (f0, z) in truth.items():
                p = r["motor_profiles"][m]
                self.assertEqual(p["window_samples"], 1420)
                self.assertAlmostEqual(p["resonance_hz"], f0, delta=1.5,
                                       msg="seed %d" % seed)
                self.assertFalse(p["too_narrow"])
                got[m].append(p["damping"])
                self.assertEqual(V.motor_text(p), "%.1f Hz, damping %.3f"
                                 % (p["resonance_hz"], p["damping"]))
                self.assertEqual(V.motor_label(m, p),
                                 "M%s resonance" % V.motor_name(m)[1:])
        for m, (f0, z) in truth.items():
            d = np.asarray(got[m])
            self.assertGreaterEqual(int((np.abs(d / z - 1.) <= 0.25).sum()), 11,
                                    "motor %s: %s" % (m, d))
            self.assertAlmostEqual(float(d.mean()), z, delta=0.10 * z)

    def test_short_cruise_says_too_narrow(self):
        # 300 samples: one bin is 10.5 Hz, the 120 Hz peak is 7.2 Hz wide
        r = V.analyze("corexy", passes_for(np.random.default_rng(1), flat,
                                           0.10, n=300))
        a = r["motor_profiles"]["a"]
        self.assertEqual(a["window_samples"], 300)
        self.assertAlmostEqual(a["resonance_hz"], 120., delta=6.)
        self.assertTrue(a["too_narrow"])
        self.assertIsNone(a["damping"])
        self.assertGreater(a["damping_floor"], 0.03)
        self.assertEqual(V.motor_text(a), "%.1f Hz (a narrow tone, too narrow "
                         "to measure as a resonance)" % a["resonance_hz"])
        self.assertEqual(V.motor_label("a", a), "Motor B (stepper_x) strongest tone")

    def test_a_tone_from_one_speed_is_too_narrow_and_named(self):
        rng = np.random.default_rng(2)
        ps = passes_for(rng, flat, 0.05, angles=(45.,),
                        modes={45.: [(400., 0.3, 0.2)]})
        for p in ps:
            if p["speed"] == 180.:
                k = np.arange(len(p["t"])) / FS
                p["xyz"] = p["xyz"] + 4. * p["xyz"].std() * np.sin(
                    2 * math.pi * 636.4 * k)[:, None]
        r = V.analyze("corexy", ps)
        a = r["motor_profiles"]["a"]
        self.assertAlmostEqual(a["resonance_hz"], 636.4, delta=1.5)
        self.assertTrue(a["too_narrow"])
        self.assertIsNone(a["damping"])
        self.assertEqual(a["peak_speed"], 180.)
        self.assertGreater(a["peak_speed_share"], 0.5)
        self.assertEqual(V.motor_text(a), "%.1f Hz, from 180 mm/s (a tone at "
                         "one speed, not a resonance: no damping)"
                         % a["resonance_hz"])
        self.assertEqual(V.motor_label("a", a), "Motor B (stepper_x) strongest tone")

    def test_window_as_long_as_the_passes_allow(self):
        self.assertEqual(V.motor_window([1420] * 40 + [1419]), 1419)
        self.assertEqual(V.motor_window([1386, 1387, 1400]), 1386)
        # the default plan below 100 mm/s has shorter passes: left out
        self.assertEqual(V.motor_window([710, 710, 811, 947, 1136] + [1420] * 21),
                         1136)
        self.assertEqual(V.motor_window([700] * 10 + [1500] * 2), 700)
        self.assertEqual(V.motor_window([9000] * 4), 4096)
        self.assertEqual(V.motor_window([40, 50]), 0)

    def test_the_window_width_table(self):
        true, meas = V.window_widths()
        self.assertTrue(np.all(np.diff(meas) >= 0))
        # a line with no width of its own measures about 1.6 bins
        self.assertAlmostEqual(meas[0], 1.6, delta=0.1)
        self.assertEqual(V.true_width_bins(1.2), 0.)
        self.assertAlmostEqual(V.true_width_bins(meas[6]), true[6], places=6)
        self.assertAlmostEqual(V.true_width_bins(40.), 40. - (meas[-1] - true[-1]),
                               places=6)
        # quadrature would leave a 2-bin line reading 2.5 bins
        self.assertGreater(math.sqrt(meas[6] ** 2 - 1.44 ** 2), 1.2 * true[6])

    def test_symmetry_is_unchanged_by_the_long_window(self):
        r = V.analyze("corexy", passes_for(np.random.default_rng(1), flat,
                                           0.10, modes={45.: MOTORS[45.],
                                                        135.: MOTORS[45.]}))
        self.assertGreater(r["symmetry_pct"], 95.)
        r = V.analyze("corexy", passes_for(np.random.default_rng(1), flat, 0.10))
        self.assertLess(r["symmetry_pct"], 60.)


class OtherPlans(unittest.TestCase):
    """More directions than the two motors', another kinematics, gaps."""

    def test_four_directions_one_motor_speed_one_entry(self):
        # each motor is rough at a motor speed of 255 mm/s: that is 180 mm/s
        # on its diagonal and 255 mm/s along X and Y, where both motors turn
        def rough(w):
            return 0.5 * (1. + 3. * math.exp(-((w - 254.6) / 17.) ** 2))

        def level(ang, v):
            return sum(rough(v * V.motor_speed_factor("corexy", ang, m)) + 0.02
                       for m in "ab")
        modes = {a: MOTORS[45.] for a in (0., 45., 90., 135.)}
        r = V.analyze("corexy", passes_for(np.random.default_rng(6), level,
                                           0.08, angles=(0., 45., 90., 135.),
                                           modes=modes))
        self.assertEqual([e["speed"] for e in r["avoid"]], [180.])
        e = r["avoid"][0]
        self.assertEqual(e["angles"], [45., 135.])
        self.assertEqual(len(e["same_motor_speed"]), 1)
        self.assertTrue(e["same_motor_speed"][0]["seen"])
        self.assertIn("along X and Y: 255 mm/s (seen there too)",
                      V.avoid_text(e, 100., 300.))
        self.assertEqual(sorted(r["measured"], key=float),
                         ["0.0", "45.0", "90.0", "135.0"])

    def test_cartesian_names_its_own_motors(self):
        def level(ang, v):
            return bump(180., 4.)(ang, v) if ang == 0. else 1.0
        modes = {0.: MOTORS[45.], 90.: MOTORS[135.]}
        r = V.analyze("cartesian", passes_for(np.random.default_rng(7), level,
                                              0.08, angles=(0., 90.),
                                              modes=modes))
        self.assertEqual(sorted(r["motor_profiles"]), ["x", "y"])
        self.assertEqual([e["speed"] for e in r["avoid"]], [180.])
        text = V.avoid_text(r["avoid"][0], 100., 300.)
        self.assertTrue(text.startswith(
            "180 mm/s along X: the X motor at 180 mm/s, "), text)
        self.assertIn("The same motor speed on both diagonals: 255 mm/s "
                      "(not measured).", text)

    def test_a_speed_missing_on_one_direction(self):
        ps = [p for p in passes_for(np.random.default_rng(9), bump(200., 5.),
                                    0.08)
              if not (p["angle"] == 135. and p["speed"] in (150., 200.))]
        r = V.analyze("corexy", ps)
        # 135 degrees has no 200 mm/s: the filled-in point is never a peak
        # there; the bump is found at a tested speed beside the gap
        got = {tuple(e["angles"]): e["speed"] for e in r["avoid"]}
        self.assertEqual(sorted(got), [(45.,), (135.,)])
        self.assertEqual(got[(45.,)], 200.)
        self.assertIn(got[(135.,)], (190., 210.))
        self.assertEqual(len(r["measured"]["135.0"]), len(r["speeds"]))

    def test_single_passes_use_the_assumed_scatter(self):
        ps = passes_for(np.random.default_rng(10), bump(180., 4.), 0.0,
                        npass=1)
        r = V.analyze("corexy", ps)
        self.assertIsNone(r["scatter"])
        self.assertTrue(r["scatter_assumed"])
        self.assertEqual([e["speed"] for e in r["avoid"]], [180.])


class ResultShape(unittest.TestCase):
    def test_fields_and_json(self):
        import json
        from motioncal import runs
        r = V.analyze("corexy", passes_for(np.random.default_rng(3),
                                           bump(200., 5.), 0.12))
        for k in ("speeds", "measured", "angles", "surface", "kind",
                  "energy_vs_speed", "energy_vs_speed_worst", "energy_vs_angle",
                  "avoid", "avoid_basis", "rising", "one_pass", "scatter",
                  "scatter_assumed", "speed_step", "speed_ranges",
                  "speed_ranges_basis", "angle_ranges", "motor_profiles",
                  "symmetry_pct", "f_range", "energy_above_range", "warnings",
                  "rules", "small_peaks", "travel_ratio", "quiet_level",
                  "energy_above_by_speed", "notes"):
            self.assertIn(k, r)
        self.assertNotIn("energy_vs_speed_smooth", r)     # nothing is smoothed
        self.assertEqual(r["avoid_basis"], "measured directions")
        self.assertEqual(r["speed_step"], 10.)
        self.assertEqual(r["rules"], 2)
        self.assertEqual(sorted(r["travel_ratio"]), ["135.0", "45.0"])
        self.assertEqual(len(r["energy_above_by_speed"]), len(r["speeds"]))
        self.assertEqual(sorted(r["measured"]), ["135.0", "45.0"])
        back = json.loads(json.dumps(runs.clean(r)))
        self.assertEqual(back["avoid"][0]["speed"], 200.)
        self.assertEqual(set(back["rising"]), {"top", "bottom"})

    def test_no_usable_pass(self):
        self.assertIn("error", V.analyze("corexy", []))


def stored_by_0403():
    """A vibrations result with the fields 0.40.3 stored and no others (made
    up here, three speeds; not a measurement)."""
    return {"speeds": [100., 110., 120.],
            "measured": {"45.0": [1., 2., 3.], "135.0": [1., 2., 2.]},
            "angles": [0, 45, 90, 135],
            "surface": [[1., 2., 2.5], [1., 2., 3.], [1., 2., 2.5], [1., 2., 2.]],
            "kind": ["computed", "measured", "computed", "measured"],
            "energy_vs_speed": [1., 2., 2.5],
            "energy_vs_speed_smooth": [1., 2., 2.5],
            "energy_vs_angle": [1.8, 2., 1.8, 1.7],
            "avoid": [{"speed": 120., "energy": 2.5, "x_median": 1.25}],
            "speed_ranges": [], "angle_ranges": [{"from": 90., "to": 135., "mean": 1.75}],
            "motor_profiles": {"a": {"freqs": [0., 6.2], "psd": [1., 2.],
                                     "resonance_hz": 184.9, "damping": 0.111,
                                     "warning": None},
                               "b": {"freqs": [0., 6.2], "psd": [1., 2.],
                                     "resonance_hz": 425.3, "damping": None,
                                     "warning": None}},
            "symmetry_pct": 69., "f_range": 1000., "energy_above_range": 0.1,
            "warnings": []}


SMOOTHED = "</i>smoothed</span>"       # the old chart's second series


class ReportAndSummary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from motioncal import runs
        cls.runs = runs
        mk = lambda seed, level, sc: runs.clean(V.analyze("corexy", passes_for(
            np.random.default_rng(seed), level, sc)))
        cls.rise = mk(0, rising, 0.15)
        cls.bump = mk(1, bump(180., 4.), 0.10)

    def html(self, res):
        from motioncal import report_sections
        h = report_sections.sec_vibrations(res)
        for bad in ("undefined", "NaN", ">None<", " None", "nan "):
            self.has_not(h, bad)
        return h

    def has(self, h, text):
        self.assertTrue(text in h, "not in the report: %r" % (text,))

    def has_not(self, h, text):
        self.assertFalse(text in h, "in the report but should not be: %r"
                         % (text,))

    def test_report_of_a_rising_result(self):
        h = self.html({"vibrations": {"adxl345": {"single": self.rise}}})
        self.has(h, "none found")
        self.has(h, "Still rising at the top of the tested range (300 mm/s) "
                    "on both diagonals; test higher to see where it peaks.")
        self.has(h, "45° (motor B, stepper_x)")
        self.has(h, "135° (motor A, stepper_y)")
        self.has(h, "Pass-to-pass scatter")
        self.has(h, "MotionCal's own choice")
        self.has(h, "Quiet speed ranges (worst measured direction)")
        self.has(h, "Good angle ranges (angles not measured are computed)")
        self.has_not(h, SMOOTHED)
        self.has_not(h, "Dashed vertical lines")
        self.has(h, V.motor_text(self.rise["motor_profiles"]["a"]))

    def test_report_of_a_bump_with_both_arms(self):
        h = self.html({"vibrations": {"adxl345": {"off": self.bump,
                                                  "on": self.rise}}})
        e = self.bump["avoid"][0]
        self.has(h, V.avoid_text(e, 100., 300.))
        self.has(h, "Dashed vertical lines: the speeds to avoid.")
        self.has(h, "45°, before (phase correction off)")
        self.has(h, "Change against phase correction off")

    def test_report_of_a_result_stored_by_0403(self):
        old = stored_by_0403()
        h = self.html({"vibrations": {"adxl345": {"single": old}}})
        self.has(h, "120 mm/s")
        self.has(h, "avoid 120")                    # the line in the chart
        self.has(h, SMOOTHED)
        self.has(h, "energy (mean over angles)")
        self.has(h, "185 Hz, damping 0.111")       # as 0.40.3 wrote it
        self.has(h, "425 Hz, damping -")
        self.has_not(h, "Still rising")
        self.has_not(h, "Pass-to-pass scatter")
        self.has_not(h, "MotionCal's own choice")
        self.has_not(h, "too narrow")
        # a result that never had the smoothed curve is drawn without it
        del old["energy_vs_speed_smooth"]
        self.has_not(self.html({"vibrations": {"adxl345": {"single": old}}}),
                     SMOOTHED)

    def test_report_new_result_against_an_older_run(self):
        res = {"vibrations": {"adxl345": {"single": self.rise}},
               "previous": {"vibrations": {"run_id": "20261218-072517",
                                           "data": {"adxl345": {
                                               "on": stored_by_0403()}}}}}
        h = self.html(res)
        self.has(h, "Change against run 20261218-072517")
        self.has(h, "45°, before (run 20261218-072517)")

    def real(self, name):
        """A real group's advice as a stored result (the charts get the
        measured curves; the rest of a result is taken from a synthetic
        one, since only the pass energies are kept in the fixture)."""
        kin, by, above = real_groups()[name]
        r = dict(self.rise)
        adv = V.speed_advice(kin, by, above)
        adv["measured"] = {str(a): v for a, v in adv["measured"].items()}
        r.update(adv)
        return self.runs.clean(r)

    def test_report_after_the_review(self):
        off, on = self.real("072517 adxl345 off"), self.real("072517 adxl345 on")
        h = self.html({"vibrations": {"adxl345": {"off": off, "on": on}}})
        for e in off["avoid"] + on["avoid"]:
            self.has(h, V.avoid_text(e, 100., 300.))
        self.has(h, "250 mm/s on both diagonals: motor A (stepper_y) and motor B (stepper_x) at 354 mm/s")
        self.has(h, "Rough from 250 to 270 mm/s.")
        self.has(h, "170 mm/s (not measured).")
        self.has_not(h, "one pass only")
        self.has_not(h, "One pass only")
        self.has(h, "<td>Pass-to-pass scatter</td><td>6 %</td>")
        self.has(h, "<td>Out and back</td><td>back pass 0.90 times the out "
                    "pass on the 45° diagonal and 0.92 times on the 135° "
                    "diagonal</td>")
        self.has(h, "<td>Out and back</td><td>no steady difference</td>")
        self.has(h, "180-190 mm/s<br>290 mm/s is not called quiet: a third or "
                    "more of the vibration there lies above 1000 Hz")
        self.has(h, "150-170 mm/s")
        self.has_not(h, "150 and 160 mm/s are not called quiet")
        self.has(h, "One yardstick decides what a peak is called: the quiet "
                    "level")
        self.has(h, "MotionCal's own choice")
        self.has_not(h, "the typical level on both sides")   # the first text

    def test_report_small_peaks_single_passes_and_the_motor_row(self):
        r = self.runs.clean(V.analyze("corexy", passes_for(
            np.random.default_rng(10), bump(180., 4.), 0.0, npass=1)))
        r["small_peaks"] = [{"speed": 130., "angles": [45.], "ratio": 1.8}]
        r["one_pass"] = [{"speed": 220., "angle": 45., "ratio": 1.7}]
        r["motor_profiles"]["a"].update(damping=None, too_narrow=True,
                                        resonance_hz=459.6, peak_speed=130.,
                                        peak_speed_share=0.95)
        h = self.html({"vibrations": {"adxl345": {"single": r}}})
        self.has(h, "No speed has two usable passes, so no pass could be "
                    "checked against a repeat")
        self.has(h, "<td>Pass-to-pass scatter</td><td>15 % assumed (no speed "
                    "has two passes)</td>")
        self.has(h, "<td>Small peaks</td><td>Small peaks inside the quiet "
                    "level, not speeds to avoid: 130 mm/s on the 45° diagonal "
                    "(1.8 times the level around it).</td>")
        self.has(h, "<td>Not clear</td><td>Not clear in every pass, so not "
                    "counted: 220 mm/s on the 45° diagonal.</td>")
        self.has(h, "<td>Motor B (stepper_x) strongest tone</td><td>459.6 Hz, from 130 "
                    "mm/s (a tone at one speed, not a resonance: no damping)")
        self.has(h, "<td>Motor A (stepper_y) resonance</td>")
        self.has_not(h, "Out and back")       # no speed has two passes

    def test_report_of_a_result_of_the_first_0410_rules(self):
        """A result stored before the review's rules has no "rules", "notes",
        "travel_ratio", ...: shown with what it has, under the text that
        describes the rules it was made by."""
        r = dict(self.bump)
        for k in ("rules", "small_peaks", "travel_ratio", "quiet_level",
                  "notes", "energy_above_by_speed"):
            r.pop(k)
        r["avoid"] = [{k: v for k, v in e.items()
                       if k not in ("from", "to", "seen_at")}
                      for e in r["avoid"]]
        r["one_pass"] = [{"speed": 250., "angle": 45., "ratio": 1.6}]
        r["speed_ranges"] = []
        h = self.html({"vibrations": {"adxl345": {"single": r}}})
        self.has(h, "the typical level on both sides")
        self.has_not(h, "One yardstick")
        self.has(h, "Not clear in every pass, so not counted: 250 mm/s on the "
                    "45° diagonal.")
        self.has(h, "<td>Quiet speed ranges (worst measured direction)</td>"
                    "<td>none</td>")
        self.has_not(h, "Out and back")
        self.has(h, "Pass-to-pass scatter")

    def lines(self, vib):
        return [x for x in self.runs.summary_lines({}, {"vibrations": vib})
                if x.startswith("Vibrations")]

    def test_summary_line(self):
        got = self.lines({"adxl345": {"single": self.rise}})
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0].startswith(
            "Vibrations (adxl345): avoid none; still rising at the top speed "
            "tested (300 mm/s); quiet "), got[0])
        self.assertIn(" mm/s; symmetry ", got[0])
        got = self.lines({"adxl345": {"on": self.bump}})
        self.assertTrue(got[0].startswith(
            "Vibrations (adxl345, phase on): avoid %g mm/s; quiet "
            % self.bump["avoid"][0]["speed"]), got[0])
        self.assertNotIn("rising", got[0])
        got = self.lines({"adxl345": {"single": stored_by_0403()}})
        self.assertEqual(got[0], "Vibrations (adxl345): avoid 120 mm/s; "
                                 "quiet none; symmetry 69 %")


# ============================================================================
# After the review of 0.41.0 (development notes 0.41.0, review-vib, VIB2.md)
# ============================================================================
def energies(rng, level, scatter, speeds=SPEEDS, angles=(45., 135.), npass=2,
             out_back=0.0):
    """Pass energies for V.speed_advice, without signals: level(angle, speed)
    times a lognormal factor per pass giving the wanted median pass-to-pass
    difference; out_back: a steady difference, out passes x (1 + out_back),
    back passes x (1 - out_back)."""
    sigma = scatter / MEDIAN_OF_DIFF
    return {a: {float(v): [level(a, v) * math.exp(rng.normal(0, sigma))
                           * (1. + out_back if k % 2 == 0 else 1. - out_back)
                           for k in range(npass)] for v in speeds}
            for a in angles}


def exact(curve, speeds=SPEEDS):
    """One direction's passes for a curve given exactly: the two passes
    differ by 4 %, now one way, now the other (scatter 0.04)."""
    return {float(v): [e * 0.98, e * 1.02] if i % 2 else [e * 1.02, e * 0.98]
            for i, (v, e) in enumerate(zip(speeds, curve))}


def real_groups():
    """The six real groups' pass energies as speed_advice takes them."""
    import json
    with open(os.path.join(ROOT, "tests", "data",
                           "vib_pass_energies.json")) as f:
        d = json.load(f)
    out = {}
    for name, g in d["groups"].items():
        by = {float(a): {float(v): p for v, p in x.items()}
              for a, x in g["passes"].items()}
        above = {(float(a), float(v)): [f] for a, x in g["above"].items()
                 for v, f in x.items()}
        out[name] = (g["kinematics"], by, above)
    return out


def v_squared(ang, v):
    return 0.2 + (v / 100.) ** 2


def with_bump(level, centre, height, only=None):
    return lambda ang, v: level(ang, v) * (
        height if v == centre and only in (None, ang) else 1.0)


def card_faults(r):
    """What a card must never say (the coordinator's point 1): a list of
    sentences, empty when the result is consistent.

    * a speed to avoid (and the stretch named with it) is above the quiet
      level on the worst measured direction, and so above every speed inside
      a quiet range;
    * a quiet range holds no speed to avoid, no neighbour of one that is as
      high within the scatter, no speed set aside as not clear in every
      pass, no end that is reported as still rising, and no speed with a
      third of its energy above the counted range;
    * no range is two tested speeds wide with a speed to avoid on both
      sides."""
    out = []
    s = r["speeds"]
    worst = dict(zip(s, r["energy_vs_speed_worst"]))
    level = r["quiet_level"]
    in_range = [v for v in s for q in r["speed_ranges"]
                if q["from"] <= v <= q["to"]]
    top = max([worst[v] for v in in_range] or [0.])
    if top > level:
        out.append("a range speed is above the quiet level")
    d = r["scatter"] if r["scatter"] is not None else V.SCATTER_ASSUMED
    listed = set()
    for e in r["avoid"]:
        for v in s:
            if e["from"] <= v <= e["to"]:
                listed.add(v)
                if not worst[v] > level or not worst[v] > top:
                    out.append("%g mm/s is listed but not above the quiet "
                               "level or a range speed" % v)
        for m in e["members"]:          # as high within the scatter
            y = r["measured"][m["angle"]] if m["angle"] in r["measured"] \
                else r["measured"][str(m["angle"])]
            i = s.index(m["speed"])
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(s) and y[i] / (1 + V.CLEAR * d) <= y[j] <= y[i]:
                    listed.add(s[j])
                    j += step
    for v in in_range:
        if v in listed:
            out.append("%g mm/s is in a range and listed (or as high as a "
                       "listed speed within the scatter)" % v)
        if any(p["speed"] == v for p in r["one_pass"]):
            out.append("%g mm/s is in a range and not clear in every pass" % v)
        if (r["energy_above_by_speed"][s.index(v)] >= V.ABOVE_RANGE
                and r["energy_vs_speed_full"][s.index(v)] > r["quiet_level"]):
            out.append("%g mm/s is in a range and over the quiet level with "
                       "every frequency counted" % v)
    if r["rising"]["top"] and s[-1] in in_range:
        out.append("a range ends on the rising top end")
    if r["rising"]["bottom"] and s[0] in in_range:
        out.append("a range begins on the rising bottom end")
    for q in r.get("speed_ranges_counted") or []:       # 0.42.0
        inside = [v for v in s if q["from"] <= v <= q["to"]]
        if r["speed_ranges"]:
            out.append("ranges of both kinds at once")
        if max(worst[v] for v in inside) > level or listed & set(inside) \
                or any(p["speed"] in inside for p in r["one_pass"]):
            out.append("%g-%g is not quiet as far as counted"
                       % (q["from"], q["to"]))
    for q in r["speed_ranges"]:
        a, b = s.index(q["from"]), s.index(q["to"])
        if b - a < 1:
            out.append("a range of one speed")
        if b - a == 1 and a > 0 and b < len(s) - 1 and s[a - 1] in listed \
                and s[b + 1] in listed:
            out.append("%g-%g is one step wide between two listed speeds"
                       % (q["from"], q["to"]))
    return out


class OneYardstick(unittest.TestCase):
    """Point 1 (review N2, N3): the list and the quiet ranges agree."""

    def test_the_six_real_groups_are_consistent(self):
        for name, (kin, by, above) in real_groups().items():
            r = V.speed_advice(kin, by, above)
            self.assertEqual(card_faults(r), [], name)

    def test_the_owners_stock_printer(self):
        # 0.41.0 as first built: "avoid 200 and 220" beside "quiet 140-190",
        # with 170 mm/s (1.09e7 on the worst direction) rougher than both
        kin, by, above = real_groups()["072517 adxl345 off"]
        r = V.speed_advice(kin, by, above)
        self.assertEqual([e["speed"] for e in r["avoid"]],
                         [120., 130., 200., 220., 250.])
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(180., 190.)])
        worst = dict(zip(r["speeds"], r["energy_vs_speed_worst"]))
        self.assertGreater(worst[170.], r["quiet_level"])
        for e in r["avoid"]:
            self.assertGreater(worst[e["speed"]], worst[180.])
            self.assertGreater(worst[e["speed"]], worst[190.])
        # the one-step stretch 230-240 between 220 and 250 is not offered
        self.assertLessEqual(max(worst[230.], worst[240.]), r["quiet_level"])
        self.assertEqual(r["small_peaks"], [])

    def test_random_curves_never_contradict_themselves(self):
        rng = np.random.default_rng(42)
        seen = {"avoid": 0, "small": 0, "ranges": 0, "rising": 0}
        for k in range(300):
            walk = np.exp(np.cumsum(rng.normal(0.03 * rng.normal(), 0.25,
                                               (2, len(SPEEDS))), axis=1))
            for row in walk:                # a few narrow peaks on top
                for _ in range(rng.integers(0, 4)):
                    row[rng.integers(0, len(SPEEDS))] *= rng.uniform(1.5, 4.)
            def level(ang, v):
                return walk[0 if ang == 45. else 1][SPEEDS.index(int(v))]
            r = V.speed_advice("corexy", energies(rng, level,
                                                  rng.uniform(0.04, 0.2)))
            self.assertEqual(card_faults(r), [], "curve %d" % k)
            seen["avoid"] += bool(r["avoid"])
            seen["small"] += bool(r["small_peaks"])
            seen["ranges"] += bool(r["speed_ranges"])
            seen["rising"] += bool(r["rising"]["top"] or r["rising"]["bottom"])
        # the check is not empty: every kind of line occurs often
        self.assertTrue(all(n > 40 for n in seen.values()), seen)

    def test_a_peak_under_the_quiet_level_is_a_small_peak(self):
        # a 3x bump at 60 mm/s on a curve that rises to forty times that
        s = list(range(20, 301, 10))
        by = energies(np.random.default_rng(3), with_bump(v_squared, 60., 3.),
                      0.08, speeds=s)
        r = V.speed_advice("corexy", by)
        self.assertEqual(r["avoid"], [])
        self.assertEqual([(p["speed"], p["angles"]) for p in r["small_peaks"]],
                         [(60., [45., 135.])])
        self.assertGreater(r["small_peaks"][0]["ratio"], 1.5)
        self.assertTrue(any(q["from"] <= 60. <= q["to"]
                            for q in r["speed_ranges"]))
        self.assertTrue(V.small_text(r).startswith(
            "Small peaks inside the quiet level, not speeds to avoid: "
            "60 mm/s on both diagonals ("), V.small_text(r))
        self.assertEqual(card_faults(r), [])

    def test_one_large_peak_does_not_make_the_rest_quiet(self):
        # 25x at 120 and 2x at 200 on a level curve: both are speeds to
        # avoid, and the 2x one is not inside a range (0.41.0 as first
        # built put its span on the 25x peak and called 200 quiet)
        y = [25. if v == 120 else 2. if v == 200 else 1. for v in SPEEDS]
        r = V.speed_advice("corexy", {45.: exact(y), 135.: exact(y)})
        self.assertEqual([e["speed"] for e in r["avoid"]], [120., 200.])
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(100., 110.), (130., 190.), (210., 300.)])
        self.assertAlmostEqual(r["quiet_level"], 1.16)   # 1 + 4 x 0.04

    def test_a_level_curve_is_quiet_all_along(self):
        # 0.41.0 as first built gave no range for a third of level curves
        none = 0
        for seed in range(100):
            r = V.speed_advice("corexy", energies(np.random.default_rng(seed),
                                                  flat, 0.15))
            none += not r["speed_ranges"]
        self.assertLessEqual(none, 2)

    def test_the_neighbour_as_high_as_a_peak_is_not_in_a_range(self):
        y = [1.] * 21
        y[10], y[11] = 2.2, 2.19                # 200 listed, 210 as high
        r = V.speed_advice("corexy", {45.: exact(y)})
        self.assertEqual([(e["speed"], e["from"], e["to"]) for e in r["avoid"]],
                         [(200., 200., 210.)])
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(100., 190.), (220., 300.)])
        self.assertIn("Rough from 200 to 210 mm/s.",
                      V.avoid_text(r["avoid"][0], 100., 300.))

    def test_a_one_step_range_between_two_listed_speeds_is_not_offered(self):
        y = [3.] * 21
        for i, e in ((9, 6.), (10, 1.), (11, 1.), (12, 6.)):
            y[i] = e
        r = V.speed_advice("corexy", {45.: exact(y)})
        self.assertEqual([e["speed"] for e in r["avoid"]], [190., 220.])
        self.assertEqual(r["speed_ranges"], [])
        self.assertEqual(r["notes"]["ranges"],
                         "None: the only quiet stretch found (200 to 210 mm/s) "
                         "is one step wide, between two speeds to avoid.")
        # three speeds wide: offered
        y[12], y[13] = 1., 6.
        r = V.speed_advice("corexy", {45.: exact(y)})
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(200., 220.)])
        self.assertNotIn("ranges", r["notes"])

    def test_no_range_says_why(self):
        # quiet speeds that each stand alone (review N13)
        y = [1. if i % 4 == 0 else 3. + 0.2 * (i % 3) for i in range(21)]
        r = V.speed_advice("corexy", {45.: exact(y)})
        self.assertEqual(r["speed_ranges"], [])
        self.assertEqual(r["notes"]["ranges"],
                         "None: the quiet tested speeds (100, 140, 180, 220, "
                         "260 and 300 mm/s) each stand alone, with no quiet "
                         "speed next to them; a range needs two neighbouring "
                         "tested speeds.")
        # one alone
        y = [1.] + [3. + 0.2 * (i % 3) for i in range(20)]
        r = V.speed_advice("corexy", {45.: exact(y)})
        self.assertEqual(r["notes"]["ranges"],
                         "None: only 100 mm/s is quiet, and no speed next to "
                         "it; a range needs two neighbouring tested speeds.")

    def test_quiet_level(self):
        self.assertAlmostEqual(V.quiet_level([1., 2., 3., 11.], (), 0.0), 4.0)
        # without the peak the span is 1..3
        self.assertAlmostEqual(V.quiet_level([1., 2., 3., 11.], {3}, 0.0), 1.6)
        # never under (1 + 4 x scatter) x the lowest value
        self.assertAlmostEqual(V.quiet_level([1., 1.1, 1.05], (), 0.10), 1.4)
        self.assertAlmostEqual(V.quiet_level([2.], (), None), 2. * 1.6)


class SteepFrontSlowFall(unittest.TestCase):
    """Point 2 (review N1): 250 mm/s on the 45 degree direction of the stock
    printer. Both passes are 2.4 to 2.8 times the level before them; 0.41.0
    as first built wrote "Seen in one pass only, so not counted"."""

    def test_the_real_hump_is_a_peak_on_both_arms(self):
        g = real_groups()
        for arm, stretch in (("off", (250., 250.)), ("on", (250., 270.))):
            kin, by, above = g["072517 adxl345 " + arm]
            r = V.speed_advice(kin, by, above)
            e = [e for e in r["avoid"] if e["speed"] == 250.]
            self.assertEqual(len(e), 1, arm)
            self.assertEqual(e[0]["angles"], [45., 135.], arm)
            m45 = [m for m in e[0]["members"] if m["angle"] == 45.][0]
            self.assertGreater(m45["ratio"], 1.6, arm)
            self.assertEqual((e[0]["from"], e[0]["to"]), stretch, arm)
            self.assertFalse([p for p in r["one_pass"] if p["speed"] == 250.],
                             arm)
            # the lower of its two passes against the level before it
            before = np.mean(by[45.][230.] + by[45.][240.])
            self.assertGreater(min(by[45.][250.]) / before, 2.3, arm)

    def front(self, shape, scatter, n=200):
        """How often a peak is found on the hump, and how often it is only
        "not clear in every pass", in percent. shape: the levels at 250,
        260 ... 300 mm/s as multiples of the level before."""
        found = unclear = 0
        for seed in range(n):
            by = energies(np.random.default_rng(seed), lambda a, v:
                          shape[int(v - 250) // 10] if v >= 250 else 1.,
                          scatter, angles=(45.,))
            r = V.speed_peaks(SPEEDS, [by[45.][float(v)] for v in SPEEDS],
                              V.pass_scatter(by[45.].values()))
            found += any(240. <= p["speed"] <= 280. for p in r["peaks"])
            unclear += any(240. <= p["speed"] <= 280. for p in r["one_pass"])
        return 100. * found / n, 100. * unclear / n

    def test_a_steep_front_with_a_slow_fall_is_found(self):
        # the real hump's shape, correction off (multiples of the level at
        # 230 and 240 mm/s), at 10 % scatter and at the 6 % it was seen with
        real = (3.27, 2.58, 2.56, 1.99, 1.45, 1.83)
        for scatter, least in ((0.06, 98.), (0.10, 95.)):
            found, unclear = self.front(real, scatter)
            self.assertGreaterEqual(found, least)
            self.assertLessEqual(unclear, 2.)
        self.assertGreaterEqual(self.front((3., 2.7, 2.4, 2.1, 1.8, 1.5),
                                           0.10)[0], 90.)

    def test_a_fall_must_still_be_clear_of_the_scatter(self):
        # 3x falling only to 2.1x by the end of the range: 1.4 times is what
        # 10 % scatter asks for, so about 60 % of recordings show it; at
        # 6 % nearly all do (0.41.0 before this rule: 14 to 20 %)
        slow = (3., 2.6, 2.56, 2.2, 1.9, 2.1)
        self.assertGreaterEqual(self.front(slow, 0.06)[0], 92.)
        self.assertGreaterEqual(self.front(slow, 0.10)[0], 50.)
        # a front with no fall at all is a rough stretch, not a peak: it
        # shows in the chart and the ranges, not in the list
        self.assertLessEqual(self.front((3.,) * 6, 0.10)[0], 5.)

    def test_the_passes_are_judged_by_the_margin_of_each_side(self):
        y = [1.] * 15 + [3., 2.6, 2.5, 2.2, 2.1, 2.1]
        p = [[e, e] for e in y]
        p[15] = [3.3, 2.7]      # 2.7 is 1.24 times the 2.2 the fall ends at
        r = V.speed_peaks(SPEEDS, p, 0.05)
        self.assertEqual([q["speed"] for q in r["peaks"]], [250.])
        self.assertEqual(r["one_pass"], [])
        p[15] = [4.6, 1.4]      # one pass hardly sees the front
        r = V.speed_peaks(SPEEDS, p, 0.05)
        self.assertEqual(r["peaks"], [])
        self.assertEqual([q["speed"] for q in r["one_pass"]], [250.])

    def test_two_passes_that_agree_are_not_called_unclear(self):
        # beside an end of the range the mean has to be clear of the scatter
        # only, and so has each pass (it was asked for more than the mean)
        y = [1.] * 21
        y[0], y[1] = 1.0, 1.3
        y[2:] = [0.7] * 19
        r = V.speed_peaks(SPEEDS, [[e, e] for e in y], 0.06)
        self.assertEqual([p["speed"] for p in r["peaks"]], [110.])
        self.assertEqual(r["one_pass"], [])
        # the one speed beyond has a single pass: its scatter is larger
        r = V.speed_peaks(SPEEDS, [[y[0]]] + [[e, e] for e in y[1:]], 0.06)
        self.assertEqual((r["peaks"], r["one_pass"]), ([], []))
        # the real case: 110 mm/s on 45 degrees, 072517 off, passes within
        # 4 % of each other and 100 mm/s measured once
        kin, by, above = real_groups()["072517 adxl345 off"]
        self.assertEqual(V.speed_advice(kin, by, above)["one_pass"], [])

    def test_the_sentence_says_what_the_rule_tests(self):
        p = [[1., 1.] for _ in range(21)]
        p[8] = [3.2, 1.05]
        r = {"one_pass": [dict(q, angle=45.) for q in
                          V.speed_peaks(SPEEDS, p, 0.10)["one_pass"]]}
        self.assertEqual(V.one_pass_text(r), "Not clear in every pass, so not "
                         "counted: 180 mm/s on the 45° diagonal.")
        self.assertEqual(V.one_pass_text({}), "")


class OutAndBack(unittest.TestCase):
    """Point 3 (review N4): a steady difference between the out and the back
    pass is not scatter."""

    def test_travel_ratio(self):
        p = [[1.2 * e, 0.8 * e] for e in (1., 2., 3., 2., 1., 1., 4., 2., 1.)]
        self.assertAlmostEqual(V.travel_ratio(p), 0.8 / 1.2)
        self.assertEqual(V.level_passes([1.2, 0.8], 0.8 / 1.2),
                         [1.2 * math.sqrt(0.8 / 1.2), 0.8 / math.sqrt(0.8 / 1.2)])
        a, b = V.level_passes([1.2, 0.8], 0.8 / 1.2)
        self.assertAlmostEqual(a, b)
        self.assertEqual(V.level_passes([1.2], 0.5), [1.2])     # which way?
        # too few speeds with two passes to tell
        self.assertIsNone(V.travel_ratio(p[:V.TRAVEL_MIN_SPEEDS - 1]))
        # now one way, now the other: scatter, not a steady difference
        q = [[1.2, 0.8] if k % 2 else [0.8, 1.2] for k in range(12)]
        self.assertIsNone(V.travel_ratio(q))
        # three passes: out, back, out
        self.assertAlmostEqual(V.travel_ratio([[2., 1., 2.]] * 9), 0.5)

    def test_a_2x_bump_is_found_with_20_percent_out_and_back(self):
        # 0.41.0 as first built: scatter 40 %, limit 2.6x, found in 0 %
        found, scat, ratio = 0, [], []
        for seed in range(100):
            by = energies(np.random.default_rng(seed),
                          with_bump(flat, 200., 2.), 0.05, out_back=0.20)
            r = V.speed_advice("corexy", by)
            found += [e["speed"] for e in r["avoid"]] == [200.]
            scat.append(r["scatter"])
            ratio.append(r["travel_ratio"]["45.0"])
        self.assertGreaterEqual(found, 98)
        self.assertLess(max(scat), 0.10)            # not 0.40
        self.assertAlmostEqual(float(np.median(scat)), 0.05, delta=0.015)
        self.assertAlmostEqual(float(np.median(ratio)), 0.8 / 1.2, delta=0.02)

    def test_no_steady_difference_changes_nothing(self):
        took = 0
        for seed in range(200):
            by = energies(np.random.default_rng(seed), flat, 0.12)
            r = V.speed_advice("corexy", by)
            took += sum(x is not None for x in r["travel_ratio"].values())
            if all(x is None for x in r["travel_ratio"].values()):
                self.assertAlmostEqual(
                    r["scatter"], V.pass_scatter(
                        p for a in by.values() for p in a.values()))
        self.assertLessEqual(took, 20)              # of 400 directions

    def test_the_real_groups(self):
        got = {}
        for name, (kin, by, above) in real_groups().items():
            r = V.speed_advice(kin, by, above)
            got[name] = (r["travel_ratio"], r["scatter"])
        tr, sc = got["072517 adxl345 off"]
        self.assertAlmostEqual(tr["45.0"], 0.90, delta=0.01)
        self.assertAlmostEqual(tr["135.0"], 0.92, delta=0.01)
        self.assertAlmostEqual(sc, 0.060, delta=0.003)      # was 0.097
        tr, sc = got["193528 adxl345 off"]
        self.assertAlmostEqual(tr["45.0"], 1.19, delta=0.01)
        self.assertIsNone(tr["135.0"])
        self.assertAlmostEqual(sc, 0.133, delta=0.003)      # was 0.157
        self.assertEqual(V.travel_text({"travel_ratio": tr}),
                         "back pass 1.19 times the out pass on the 45° "
                         "diagonal; no steady difference on the other")
        tr, _ = got["072517 adxl345 on"]
        self.assertEqual(V.travel_text({"travel_ratio": tr}),
                         "no steady difference")
        self.assertEqual(V.travel_text({}), "")


class BumpOnARisingCurve(unittest.TestCase):
    """Point 4 (review N5): a bump is measured against the level just around
    it, not against a median that a rising curve drags upward."""

    def rate(self, level, scatter, n, want=None, angles=(45., 135.)):
        hit = 0
        for seed in range(n):
            r = V.speed_advice("corexy", energies(np.random.default_rng(seed),
                                                  level, scatter,
                                                  angles=angles))
            got = [e["speed"] for e in r["avoid"] + r["small_peaks"]]
            hit += (want in got) if want else bool(got)
        return 100. * hit / n

    def test_a_2x_bump_on_a_speed_squared_curve_is_found(self):
        # one measured direction, 10 % scatter. 0.41.0 as first built: 13 to
        # 16 % (with two directions); here 80 % or more on one alone
        self.assertGreaterEqual(self.rate(with_bump(v_squared, 200., 2.), 0.10,
                                          300, 200., angles=(45.,)), 80.)
        # with both motor directions measured (the default plan)
        self.assertGreaterEqual(self.rate(with_bump(v_squared, 200., 2.), 0.10,
                                          300, 200.), 90.)
        # where the curve itself climbs faster (a quarter in two steps at
        # 150 mm/s) the same bump is found less often on one direction
        self.assertGreaterEqual(self.rate(with_bump(v_squared, 150., 2.), 0.10,
                                          300, 150., angles=(45.,)), 50.)
        self.assertGreaterEqual(self.rate(with_bump(v_squared, 150., 2.5), 0.10,
                                          300, 150., angles=(45.,)), 95.)

    def test_the_ratio_is_to_the_level_around_it(self):
        y = [v_squared(0, v) for v in SPEEDS]
        y[10] *= 2.
        r = V.speed_peaks(SPEEDS, [[e, e] for e in y], 0.10)
        self.assertEqual([p["speed"] for p in r["peaks"]], [200.])
        # the middle one of 210, 220, 230 mm/s is 1.2 times the curve at 200
        self.assertAlmostEqual(r["peaks"][0]["ratio"],
                               2. * v_squared(0, 200) / v_squared(0, 220),
                               places=6)
        self.assertGreater(r["peaks"][0]["ratio"], 1.6)

    def test_false_entries_stay_rare(self):
        # well-behaved scatter, two passes, two directions (measured over
        # 1000 recordings each, scratch exp1.py: 0.0, 0.2, 1.0, 2.0 %)
        self.assertLessEqual(self.rate(flat, 0.10, 300), 1.)
        self.assertLessEqual(self.rate(flat, 0.18, 300), 2.)
        self.assertLessEqual(self.rate(rising, 0.10, 300), 1.)
        self.assertLessEqual(self.rate(rising, 0.18, 300), 3.)
        self.assertLessEqual(self.rate(v_squared, 0.10, 300), 2.)

    def test_three_speeds_need_a_larger_margin(self):
        # the nearest three speeds decide: 5 x the scatter, not 4 x
        y = [1. + 0.1 * i for i in range(21)]
        y[10] = y[12] * 1.75
        self.assertEqual(len(V.speed_peaks(SPEEDS, [[e, e] for e in y], 0.10)
                             ["peaks"]), 1)
        # 1 + 4 x 0.16 = 1.64 would let it through; 1 + 5 x 0.16 = 1.8 not
        self.assertEqual(V.speed_peaks(SPEEDS, [[e, e] for e in y], 0.16)
                         ["peaks"], [])


class StillRising(unittest.TestCase):
    """Point 5 (review N7): "still rising" means rising."""

    def rate(self, level, scatter, n=300):
        hit = 0
        for seed in range(n):
            r = V.speed_advice("corexy", energies(np.random.default_rng(seed),
                                                  level, scatter))
            hit += r["rising"]["top"] is not None
        return 100. * hit / n

    def test_a_plateau_is_not_rising(self):
        # a step up at 200 mm/s that stays level to 300: 0.41.0 as first
        # built said "still rising" in 54 to 61 % of recordings
        for height, scatter in ((3., 0.10), (3., 0.18), (1.6, 0.10)):
            self.assertLessEqual(
                self.rate(lambda a, v: height if v >= 200 else 1., scatter),
                5., (height, scatter))

    def test_a_smooth_rise_still_is(self):
        self.assertGreaterEqual(self.rate(rising, 0.10), 99.)
        self.assertGreaterEqual(self.rate(rising, 0.18), 95.)
        self.assertGreaterEqual(self.rate(v_squared, 0.10), 99.)

    def test_a_jump_at_the_last_speed_is_reported(self):
        self.assertGreaterEqual(
            self.rate(lambda a, v: 3. if v == 300 else 1., 0.10, 100), 99.)

    def test_a_rising_end_is_not_in_a_range(self):
        # the real Kalico group: 100 mm/s is 1.8 times the next speed
        kin, by, above = real_groups()["193528 adxl345 off"]
        r = V.speed_advice(kin, by, above)
        self.assertEqual(r["rising"]["bottom"]["angles"], [45.])
        self.assertEqual(r["rising"]["top"]["angles"], [45., 135.])
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(110., 190.), (240., 250.)])
        self.assertEqual(r["avoid"], [])

    def test_climb(self):
        self.assertAlmostEqual(V._climb([1., 2., 4., 8.]), 8.)
        self.assertAlmostEqual(V._climb([3., 3., 3., 3., 3.]), 1.)
        # one odd point does not decide it
        self.assertAlmostEqual(V._climb([1., 1., 1., 1., 1., 1., 9.]), 1.)


class AboveTheCountedRange(unittest.TestCase):
    """Point 6 (review N11): a speed where a third or more of its own energy
    lies above the counted frequency range is not called quiet when it is over
    the quiet level with that part counted too."""

    def test_such_a_speed_is_kept_out_and_the_card_says_why(self):
        by = energies(np.random.default_rng(2),
                      lambda a, v: 1. + 3. * (v >= 200), 0.08)
        above = {(a, float(v)): [0.62 if v in (150, 160) else 0.30
                                 if v == 120 else 0.05]
                 for a in by for v in SPEEDS}
        r = V.speed_advice("corexy", by, above)
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(100., 140.), (170., 190.)])
        self.assertEqual(r["notes"]["above_range"],
                         "150 and 160 mm/s are not called quiet: a third or "
                         "more of the vibration there lies above 1000 Hz, "
                         "which this test does not count, and with that part "
                         "counted too they are above the quiet level.")
        self.assertAlmostEqual(r["energy_above_by_speed"][5], 0.62)
        self.assertEqual(card_faults(r), [])
        # still under the quiet level with every frequency counted: quiet
        few = {k: [0.36] if x == [0.62] else x for k, x in above.items()}
        r = V.speed_advice("corexy", by, few)
        self.assertGreater(r["energy_above_by_speed"][5], V.ABOVE_RANGE)
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(100., 190.)])
        self.assertNotIn("above_range", r["notes"])
        self.assertEqual(card_faults(r), [])
        # nothing is said when no quiet speed is concerned
        above = {k: [0.9 if k[1] >= 250 else 0.05] for k in above}
        r = V.speed_advice("corexy", by, above)
        self.assertNotIn("above_range", r["notes"])

    def test_no_range_at_all_names_what_is_quiet_as_far_as_counted(self):
        # 0.42.0 (Voron 2.4, run 20261223-204334, Beacon): every quiet speed
        # has a third or more of its energy above 1000 Hz. A bare "none"
        # hid that they are quiet below it
        by = energies(np.random.default_rng(2),
                      lambda a, v: 1. + 3. * (v >= 200), 0.08)
        above = {(a, float(v)): [0.75 if v < 200 else 0.05]
                 for a in by for v in SPEEDS}
        r = V.speed_advice("corexy", by, above)
        self.assertEqual(r["speed_ranges"], [])
        self.assertEqual([(q["from"], q["to"])
                          for q in r["speed_ranges_counted"]], [(100., 190.)])
        self.assertNotIn("ranges", r["notes"])
        self.assertRegex(r["notes"]["above_range"],
                         r"^At 100, 110, .* and 190 mm/s a third or more of "
                         r"the vibration lies above 1000 Hz, which this test "
                         r"does not count\. With that part counted too, they "
                         r"are above the quiet level\.$")
        self.assertEqual(card_faults(r), [])
        self.assertEqual(V.counted_text(r),
                         "100-190 mm/s (below 1000 Hz only)")
        # the remark names the speeds it is about, not the whole range
        some = {k: [0.75 if k[1] in (120., 150., 180.) else 0.05]
                for k in above}
        r = V.speed_advice("corexy", by, some)
        self.assertTrue(r["speed_ranges"])          # 100-110, 130-140, ...
        self.assertNotIn("speed_ranges_counted", r)
        self.assertEqual(V.counted_text(r), "")
        # no quiet stretch below 1000 Hz either: the reason, as before
        steep = energies(np.random.default_rng(2),
                         lambda a, v: 1. if v == 100 else 4., 0.02)
        r = V.speed_advice("corexy", steep, above)
        self.assertNotIn("speed_ranges_counted", r)
        self.assertTrue(r["notes"]["ranges"].startswith("None: "))
        # a result with a quiet range, or stored without the field: nothing
        self.assertEqual(V.counted_text({"speed_ranges": []}), "")

    def test_report_and_summary_say_the_same(self):
        from motioncal import report_sections, runs
        r = V.analyze("corexy", passes_for(np.random.default_rng(4), flat,
                                           0.06))
        r["speed_ranges"] = []
        r["speed_ranges_counted"] = [{"from": 100., "to": 160., "mean": 1.}]
        r["notes"] = {"above_range": "At 100 mm/s a third or more."}
        vib = {"vibrations": {"beacon": {"on": r}}}
        self.assertIn("100-160 mm/s (below 1000 Hz only)<br>At 100 mm/s a "
                      "third or more.", report_sections.sec_vibrations(vib))
        line = [x for x in runs.summary_lines({}, vib)
                if x.startswith("Vibrations")][0]
        self.assertIn("; quiet 100-160 mm/s (below 1000 Hz only); symmetry",
                      line)

    def test_through_the_whole_analysis(self):
        ps = passes_for(np.random.default_rng(4), flat, 0.06)
        for p in ps:                    # a strong tone at 1300 Hz at two speeds
            if p["speed"] in (290., 300.):
                k = np.arange(len(p["t"])) / FS
                p["xyz"] = p["xyz"] + 1.5 * p["xyz"].std() * np.sin(
                    2 * math.pi * 1300. * k)[:, None]
        r = V.analyze("corexy", ps)
        self.assertGreater(min(r["energy_above_by_speed"][-2:]), 1. / 3.)
        self.assertLess(max(r["energy_above_by_speed"][:-2]), 0.1)
        self.assertEqual(r["speed_ranges"][-1]["to"], 280.)
        self.assertEqual(card_faults(r), [])
        self.assertTrue(r["notes"]["above_range"].startswith(
            "290 and 300 mm/s are not called quiet: a third or more"))

    def test_the_real_top_speed(self):
        # 072517: the motor tone passes 1000 Hz at 283 mm/s; at 290 mm/s
        # 44 % of the energy is above the range
        kin, by, above = real_groups()["072517 adxl345 off"]
        r = V.speed_advice(kin, by, above)
        self.assertAlmostEqual(r["energy_above_by_speed"][19], 0.44, delta=0.01)
        self.assertFalse(any(q["to"] >= 290. for q in r["speed_ranges"]))

    def test_real_speeds_quiet_at_every_frequency_stay_quiet(self):
        # 072517 with correction on: 150 and 160 mm/s have over a third of
        # their energy above 1000 Hz and are under the quiet level even so
        kin, by, above = real_groups()["072517 adxl345 on"]
        r = V.speed_advice(kin, by, above)
        self.assertEqual([(q["from"], q["to"]) for q in r["speed_ranges"]],
                         [(150., 170.)])


class Wording(unittest.TestCase):
    """Points 7, 8 and 10 (review N8, N12, N13, N10, "Smaller")."""

    def test_the_other_direction_says_whether_it_was_measured(self):
        found = {45.: {"peaks": [{"speed": 120., "energy": 4., "base": 1.,
                                  "ratio": 4., "passes": 2}]}}
        e = V.avoid_list("corexy", found, 100., 300., 10.,
                         measured=[45., 135.])[0]
        self.assertFalse(e["same_motor_speed"][0]["measured"])
        self.assertIn("The same motor speed along X and Y: 170 mm/s (not "
                      "measured).", V.avoid_text(e, 100., 300.))
        e = V.avoid_list("corexy", found, 100., 300., 10.,
                         measured=[0., 45., 90., 135.])[0]
        self.assertIn("along X and Y: 170 mm/s (measured: no peak there).",
                      V.avoid_text(e, 100., 300.))
        # one of the two only: not measured
        e = V.avoid_list("corexy", found, 100., 300., 10.,
                         measured=[0., 45.])[0]
        self.assertIn("(not measured)", V.avoid_text(e, 100., 300.))
        # a small peak there counts as seen
        e = V.avoid_list("corexy", found, 100., 300., 10.,
                         measured=[0., 45., 90.],
                         also={0.: [{"speed": 170.}]})[0]
        self.assertIn("(seen there too)", V.avoid_text(e, 100., 300.))
        # a result of 0.41.0 as first built does not say: nothing is added
        e = V.avoid_list("corexy", found, 100., 300., 10.)[0]
        self.assertIn("along X and Y: 170 mm/s.", V.avoid_text(e, 100., 300.))

    def test_single_passes_are_said_plainly(self):
        by = energies(np.random.default_rng(5), with_bump(flat, 180., 4.),
                      0.10, npass=1)
        r = V.speed_advice("corexy", by)
        self.assertTrue(r["scatter_assumed"])
        self.assertEqual(V.scatter_text(r),
                         "15 % assumed (no speed has two passes)")
        self.assertEqual(r["notes"]["passes"],
                         "No speed has two usable passes, so no pass could be "
                         "checked against a repeat and the scatter is assumed "
                         "(15 %): the speeds listed here are less certain.")
        r = V.speed_advice("corexy", energies(np.random.default_rng(5), flat,
                                              0.10))
        self.assertNotIn("passes", r["notes"])
        self.assertEqual(V.scatter_text(r), "%.0f %%" % (100 * r["scatter"]))
        self.assertEqual(V.scatter_text({}), "")

    def test_motor_row(self):
        tone = {"resonance_hz": 459.6, "damping": None, "too_narrow": True,
                "peak_speed": 130., "peak_speed_share": 0.95}
        self.assertEqual(V.motor_label("a", tone), "Motor B (stepper_x) strongest tone")
        self.assertEqual(V.motor_text(tone), "459.6 Hz, from 130 mm/s (a tone "
                         "at one speed, not a resonance: no damping)")
        tone["peak_speed_share"] = 0.3
        self.assertEqual(V.motor_text(tone), "459.6 Hz (a narrow tone, too "
                         "narrow to measure as a resonance)")
        res = {"resonance_hz": 93.4, "damping": 0.113, "too_narrow": False}
        self.assertEqual(V.motor_label("b", res), "Motor A (stepper_y) resonance")
        self.assertEqual(V.motor_text(res), "93.4 Hz, damping 0.113")
        # a result of 0.40.3 has no "too_narrow": a resonance, as it wrote it
        self.assertEqual(V.motor_label("x", {"resonance_hz": 96.3,
                                             "damping": 0.2}),
                         "Motor X resonance")

    def test_docstring_and_help_figures(self):
        # the module text and the page's help state the rules that the code
        # applies, with the figures the code uses
        doc = " ".join(V.__doc__.split())
        for text in ("at least two tested speeds", "out and the back pass",
                     "small peak", "MotionCal's own choice"):
            self.assertIn(text, doc)
        self.assertNotIn("at least two steps", doc)
        with open(os.path.join(ROOT, "web", "index.html"),
                  encoding="utf-8") as f:
            page = f.read()
        a = page.index('vi_chip:{t:"Reading the vibrations map"')
        h = " ".join(page[a:page.index("hi_runs:{", a)].split())
        for text in ("at least %g times above the level" % V.RATIO,
                     "more than %g times the pass-to-pass scatter" % V.CLEAR,
                     "the margin is %g times the scatter" % V.CLEAR_NEAR,
                     "at least %g times above the three speeds before it"
                     % V.FRONT,
                     "plus %g %% of its span" % (100 * V.QUIET),
                     "At least %d speeds with two passes" % V.TRAVEL_MIN_SPEEDS,
                     "%g %% is assumed" % (100 * V.SCATTER_ASSUMED)):
            self.assertTrue(text in h, "not in the help: " + text)
        self.assertEqual((V.TRAVEL_SHARE, V.RISE_CLEAR, V.RISE_LAST,
                          V.PASS_SHARE), (0.75, 2., 1., 0.5))
        self.assertAlmostEqual(V.ABOVE_RANGE, 1. / 3.)
        for text in ("three quarters or more", "more than twice the scatter",
                     "the last third by more than the scatter",
                     "half of the required margin", "a third or more"):
            self.assertTrue(text in h, "not in the help: " + text)
        self.assertFalse("one pass only" in h)


class ManyDirections(unittest.TestCase):
    """Point 9 (review N9): one rough motor speed is one entry, whatever the
    number of measured directions."""

    def result(self, n, rough_at, seed=6):
        def rough(m, w):
            return 0.5 * (1. + 3. * math.exp(-((w - rough_at[m]) / 12.) ** 2)) \
                if m in rough_at else 0.5

        def level(ang, v):
            return sum(rough(m, v * V.motor_speed_factor("corexy", ang, m))
                       + 0.02 for m in "ab")
        angles = (45., 135.) if n == 2 else tuple(i * 180. / n
                                                  for i in range(n))
        return V.speed_advice("corexy", energies(np.random.default_rng(seed),
                                                 level, 0.06, angles=angles))

    def test_one_rough_motor_one_entry(self):
        # motor A rough at a motor speed of 255 mm/s: 180 mm/s on its own
        # diagonal, about 195 at 22.5 and 67.5 degrees, 255 along X and Y
        for n in (2, 4, 8, 12):
            r = self.result(n, {"a": 254.6})
            self.assertEqual([(e["speed"], e["angles"]) for e in r["avoid"]],
                             [(180., [45.])], "%d directions" % n)
            e = r["avoid"][0]
            self.assertAlmostEqual(e["motor_speeds"]["a"], 254.6, delta=0.1)
            q = e["same_motor_speed"][0]
            self.assertEqual(q["seen"], n >= 4, n)
            self.assertEqual(q["measured"], n >= 4, n)
            if n >= 8:
                self.assertTrue(e["seen_at"], n)
                self.assertTrue(all(abs(
                    x["speed"] * V.motor_speed_factor("corexy", x["angle"], "a")
                    - 254.6) <= 10. * 1.42 for x in e["seen_at"]), e["seen_at"])
            self.assertEqual(card_faults(r), [], n)
        text = V.avoid_text(r["avoid"][0], 100., 300.)
        self.assertIn("The same motor speed along X and Y: 255 mm/s (seen "
                      "there too).", text)
        self.assertIn("Seen again at ", text)
        self.assertTrue(text.endswith(", at the same motor speed."), text)

    def test_two_rough_motors_two_entries(self):
        for n in (4, 8):
            r = self.result(n, {"a": 254.6, "b": 198.})
            self.assertEqual([(e["speed"], e["angles"]) for e in r["avoid"]],
                             [(140., [135.]), (180., [45.])], n)

    def test_the_order_of_the_peaks_does_not_matter(self):
        # the review's case (8 directions): "140 ... along X and Y: 198 mm/s"
        # without "seen", and a separate "200 mm/s at 0°, 22.5° and 90°".
        # The X and Y peaks at 200 are motor A at 200 mm/s, one step from
        # the 198 of the entry at 140 on its diagonal: noted there. The peak
        # at 22.5 degrees turns motor A at 261 mm/s: an entry of its own
        f = lambda **k: MotorSpeeds._found(None, **k)
        for strongest in (2.4, 9.):
            a = V.avoid_list("corexy", f(a45=[(140, 3.)],
                                         a0=[(200, strongest)],
                                         a90=[(200, strongest)],
                                         **{"a22.5": [(200, 5.)]}),
                             100., 300., 10.)
            self.assertEqual([(e["speed"], e["angles"]) for e in a],
                             [(140., [45.]), (200., [22.5])])
            self.assertTrue(a[0]["same_motor_speed"][0]["seen"])
            self.assertEqual(a[0]["seen_at"], [])
        # at 67.5 degrees motor A turns at 150 x 1.307 = 196 mm/s: noted
        a = V.avoid_list("corexy", f(a45=[(140, 3.)],
                                     **{"a67.5": [(150, 5.)]}),
                         100., 300., 10.)
        self.assertEqual([e["speed"] for e in a], [140.])
        self.assertEqual(a[0]["seen_at"], [{"angle": 67.5, "speed": 150.}])


class TheKalicoBump(unittest.TestCase):
    """Point 12: the bump at 260 mm/s on the Kalico printer's 45 degree
    direction (1.2 to 1.3 times its neighbours, in 8 of 8 passes, on a curve
    that keeps rising). Recorded here as what the rules do with it; they
    were not tuned to list it or to hide it."""

    def test_what_the_rules_do_with_it(self):
        for name, (kin, by, above) in real_groups().items():
            if not name.startswith("193528"):
                continue
            r = V.speed_advice(kin, by, above)
            # nothing is listed, small or set aside at 260 mm/s
            self.assertEqual(r["avoid"], [], name)
            self.assertEqual(r["small_peaks"], [], name)
            self.assertFalse([p for p in r["one_pass"] if p["speed"] == 260.],
                             name)
            # it is 1.2 to 1.4 times the one speed between it and the next
            # higher one (270 mm/s): under 1.5, and under 1 + 5 x scatter
            y = {v: float(np.mean(p)) for v, p in by[45.].items()}
            self.assertGreater(y[280.], y[260.], name)
            self.assertTrue(1.2 < y[260.] / y[270.] < 1.4, name)
            # it is far above the quiet level and inside the rising end
            worst = dict(zip(r["speeds"], r["energy_vs_speed_worst"]))
            self.assertGreater(worst[260.], 1.3 * r["quiet_level"], name)
            self.assertTrue(all(q["to"] <= 250. for q in r["speed_ranges"]),
                            name)
            self.assertIsNotNone(r["rising"]["top"], name)


if __name__ == "__main__":
    unittest.main()
