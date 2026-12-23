"""Phase calibration gates, the scatter figure and the second set of strokes
(0.41.0). development notes 0.41.0, PHASE has the reasons and the real-run
figures.

tests/data/phase_ident_20261219.json: identification strokes of calibration
20261219-092330 (the Kalico printer), MotionCal's own lock-in of the
recording; derived numbers only.
tests/data/phase_truth_20261219.json: the response and the wanted correction
per speed fitted to the same calibration, used as a known printer for the
closed loop.
"""
import cmath
import json
import math
import os
import unittest

import numpy as np

from motioncal.analysis import orders
from motioncal.phase import calibrate as cal

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "data", "phase_ident_20261219.json")) as f:
    IDENT = json.load(f)
with open(os.path.join(HERE, "data", "phase_truth_20261219.json")) as f:
    TRUTH = json.load(f)

P = 0.01
W = cmath.exp(2j * math.pi / 3)
SET = [0j, P, P * W, P * W * W]          # baseline + three probes, one harmonic


def rule_0403(cs, zs, noises, h):
    """The identification gates exactly as 0.40.3 had them (written out
    here from its release, for comparison)."""
    d, G, res = cal.identify(cs, zs)
    noise = float(np.median(noises))
    if abs(d) < 3.0 * noise:
        return "below noise"
    if abs(G) * P < 3.0 * noise:
        return "weak probe response"
    if res > max(0.30 * abs(G) * P, 0.10 * abs(d)):
        return "inconsistent probes"
    if abs(d / G) > cal.LIMIT_RAD[h]:
        return "correction too large"
    return "trying"


def point(h=4, speed=8.0, period=0.64, remeasure=True):
    return cal.Point(speed, "pos", [h], period, remeasure=remeasure)


def feed(pt, h, reading):
    """Drive a Point: reading(c, n) -> (a, noise, scatter) or (a, noise)."""
    n = 0
    while True:
        c = pt.next_correction()
        if c is None:
            return n
        pt.add(c, {h: reading(c[h], n)})
        n += 1
        if n > 20:
            raise AssertionError("the point does not finish")


class ScatterFigure(unittest.TestCase):
    def test_it_grows_with_the_harmonic_and_with_frequency(self):
        self.assertAlmostEqual(cal.stroke_scatter(5., 0., 100.), 5.)
        low = cal.stroke_scatter(0., 1000., 10.)
        high = cal.stroke_scatter(0., 1000., 600.)
        # 2 % of the size at low frequency; the timing part takes over above
        self.assertAlmostEqual(low, 20., delta=0.5)
        self.assertAlmostEqual(
            high, 1000. * math.hypot(0.02, 2 * math.pi * 600. * 30e-6), places=6)
        self.assertGreater(high, 5 * low)

    def test_the_constants_are_the_documented_ones(self):
        self.assertEqual(cal.SCATTER_GAIN, 0.02)
        self.assertEqual(cal.SCATTER_TIME, 30e-6)

    def _stroke(self, line_order=None, seed=3):
        """A cruise with harmonics at orders 1, 2, 4 and, optionally, a line
        that is not the motor's next to the 2nd harmonic."""
        rng = np.random.default_rng(seed)
        fs, v, period, steps = 3200., 40., 0.8, 128
        t = np.arange(0, 1.6, 1 / fs)
        pos = v * t
        mcu = np.round(pos / (period / steps)).astype(np.int64)
        th = 2 * math.pi * pos / period
        acc = (300 * np.cos(th + .3) + 200 * np.cos(2 * th - 1.) +
               80 * np.cos(4 * th + 2.) + 20 * rng.standard_normal(len(t)))
        if line_order:
            acc = acc + 150 * np.cos(line_order * th + 0.5)
        xyz = np.column_stack([acc, np.zeros_like(acc), np.zeros_like(acc)])
        return dict(t=t, xyz=xyz, mcu_pos=mcu, step_dist=period / steps,
                    period_steps=steps, u_xy=(1., 0.), speed=v, sign=1,
                    harmonics=(1, 2, 4))

    def test_the_noise_next_to_a_harmonic(self):
        kw = self._stroke()
        plain = orders.analyze_stroke(kw.pop("t"), kw.pop("xyz"),
                                      kw.pop("mcu_pos"), near_noise=True, **kw)
        kw = self._stroke(line_order=2.25)
        line = orders.analyze_stroke(kw.pop("t"), kw.pop("xyz"),
                                     kw.pop("mcu_pos"), near_noise=True, **kw)
        self.assertEqual(sorted(plain["noise_near"]), ["1", "2", "4"])
        # white noise: about the same next to every harmonic and equal to
        # the one figure between the harmonics
        for h in "124":
            self.assertAlmostEqual(plain["noise_near"][h] /
                                   plain["noise_accel"]["along"], 1.0, delta=0.6)
        # A steady line on ONE order next to the 2nd harmonic (2.25) does not
        # disturb the harmonic and is left out of its figure. As first built
        # the figure took it in and read 20 times higher, which switched the
        # residual gate off there (0.41.0 review; orders.near_level and
        # tests/test_phase_tighten_041.py).
        self.assertLess(line["noise_near"]["2"], 2 * plain["noise_near"]["2"])
        self.assertLess(line["noise_near"]["4"], 2 * plain["noise_near"]["4"])
        self.assertLess(line["noise_accel"]["along"],
                        1.5 * plain["noise_accel"]["along"])

    def test_without_the_option_the_result_is_as_before(self):
        kw = self._stroke()
        t, xyz, mcu = kw.pop("t"), kw.pop("xyz"), kw.pop("mcu_pos")
        a = orders.analyze_stroke(t, xyz, mcu, **kw)
        b = orders.analyze_stroke(t, xyz, mcu, near_noise=True, **kw)
        self.assertNotIn("noise_near", a)
        b.pop("noise_near")
        self.assertEqual(a, b)

    def test_near_orders_stay_in_the_band_and_off_the_harmonic(self):
        qs = orders.near_orders(4, 50., 3200., 40., 1200.)
        self.assertEqual(sorted(qs), [3.5, 3.625, 3.75, 4.25, 4.375, 4.5])
        # 4.375 * 270 Hz is above a 1200 Hz band: those orders are left out
        self.assertTrue(all(q * 270. <= 1200.
                            for q in orders.near_orders(4, 270., 3200., 40., 1200.)))


class FitQuality(unittest.TestCase):
    def test_one_set_keeps_the_meaning_of_the_limits(self):
        g, d, s = cal.fit_quality(SET, P, 7.0)
        self.assertAlmostEqual(g, 7.0, places=3)
        self.assertAlmostEqual(d, 7.0, places=6)
        self.assertAlmostEqual(s, 7.0 * math.sqrt(2), places=6)

    def test_two_sets_pin_the_fit_down_better(self):
        g, d, s = cal.fit_quality(SET + SET, P, 7.0)
        self.assertAlmostEqual(g, 7.0 / math.sqrt(3), places=3)
        self.assertAlmostEqual(d, 7.0 / math.sqrt(3), places=6)
        self.assertAlmostEqual(s, 7.0 * math.sqrt(8. / 6.), places=6)

    def test_too_few_strokes_never_pass(self):
        self.assertEqual(cal.fit_quality(SET[:2], P, 1.0)[0], float("inf"))
        self.assertEqual(cal.fit_quality([0j, 0j, 0j, 0j], P, 1.0)[0],
                         float("inf"))


class SizeGatesAreThoseOf0403(unittest.TestCase):
    """Readings without a scatter figure are judged exactly as 0.40.3 did."""

    def test_random_points(self):
        rng = np.random.default_rng(11)
        seen = set()
        for _ in range(600):
            G = (10 ** rng.uniform(2.5, 4.5)) * cmath.exp(1j * rng.uniform(0, 6.28))
            d = (10 ** rng.uniform(0, 3)) * cmath.exp(1j * rng.uniform(0, 6.28))
            s = 10 ** rng.uniform(-0.5, 1.5)
            zs = [d + G * c + s * complex(rng.standard_normal(),
                                          rng.standard_normal()) for c in SET]
            nz = [s * rng.uniform(0.5, 1.0) for _ in SET]
            pt = cal.Point(40., "pos", [2], 0.8, remeasure=False)
            for c, z, n in zip(SET, zs, nz):
                pt.add({2: c}, {2: (z, n)})
            want = rule_0403(SET, zs, nz, 2)
            self.assertEqual(pt.state[2]["status"], want)
            seen.add(want)
        self.assertEqual(seen, {"below noise", "weak probe response",
                                "inconsistent probes", "trying",
                                "correction too large"})

    def test_the_real_strokes(self):
        for c in IDENT["cells"]:
            cs = [complex(*x) for x in c["c"]][:4]
            zs = [complex(*x) for x in c["z"]][:4]
            got = rule_0403(cs, zs, c["noise"][:4], c["h"])
            self.assertEqual(got if got != "trying" else "accepted",
                             c["status_0403"], (c["stepper"], c["speed"]))
            pt = cal.Point(c["speed"], c["dir"], [c["h"]], IDENT["period_mm"],
                           remeasure=False)
            for k in range(4):
                pt.add({c["h"]: cs[k]}, {c["h"]: (zs[k], c["noise"][k])})
            self.assertEqual(pt.state[c["h"]]["status"], got)


class GatesAgree(unittest.TestCase):
    """A linear point that passes the size gates is not rejected by the
    residual gate through noise alone: under 5 % at every signal level.
    Monte Carlo of 4 strokes; the 0.40.3 noise figure reads 1.55 x low on
    average (as measured), the scatter figure is off by a factor 1.65 one
    sigma (as measured)."""

    def rates(self, scatter_rule, n=4000, seed=5):
        rng = np.random.default_rng(seed)
        cs = np.array(SET)
        A = np.c_[np.ones(4), cs]
        pinv = np.linalg.pinv(A)
        out = {}
        for ratio in (1.0, 3.0, 6.0):
            for snr in (1.5, 2.0, 3.0, 4.0, 6.0):
                G = snr / P                         # true scatter = 1
                d = ratio * G * P * cmath.exp(0.7j)
                noise = (rng.standard_normal((n, 4)) +
                         1j * rng.standard_normal((n, 4))) / math.sqrt(2)
                b = d + G * cs[None, :] + noise
                sol = b @ pinv.T
                rms = np.sqrt(np.mean(np.abs(b - sol @ A.T) ** 2, axis=1))
                dh, Gh = np.abs(sol[:, 0]), np.abs(sol[:, 1])
                between = np.exp(0.3 * rng.standard_normal(n)) / 1.55
                expect = np.exp(0.5 * rng.standard_normal(n))
                passed = ((dh >= cal.MIN_SNR * between) &
                          (Gh * P >= cal.MIN_PROBE_SNR * between))
                bad = ((rms > cal.MAX_RESIDUAL * Gh * P) &
                       (rms > cal.MAX_RESIDUAL_D * dh))
                if scatter_rule:
                    bad &= rms * math.sqrt(2) > cal.MAX_RESIDUAL_SCATTER * expect
                if passed.sum() >= 100:
                    out[(ratio, snr)] = float((bad & passed).sum()) / passed.sum()
        return out

    def test_under_five_percent_with_the_scatter_rule(self):
        r = self.rates(True)
        self.assertGreaterEqual(len(r), 12)
        self.assertLess(max(r.values()), 0.05, r)

    def test_0403_fought_itself(self):
        r = self.rates(False)
        self.assertGreater(r[(1.0, 2.0)], 0.35)     # half of them, by noise
        self.assertGreater(r[(1.0, 3.0)], 0.10)

    def test_the_constant(self):
        self.assertEqual(cal.MAX_RESIDUAL_SCATTER, 2.5)
        self.assertEqual((cal.MIN_SNR, cal.MIN_PROBE_SNR, cal.MAX_RESIDUAL,
                          cal.MAX_RESIDUAL_D), (3.0, 3.0, 0.30, 0.10))

    def test_the_point_does_what_the_monte_carlo_assumes(self):
        # residual 0.5 of the probe response: rejected by the limits alone,
        # kept when the strokes' own scatter explains it
        G, d = 1000., 30.
        zs = [d + G * c for c in SET]
        zs[0] += 12.                                # one stroke off
        dd, GG, res = cal.identify(SET, zs)
        self.assertGreater(res, 0.30 * abs(GG) * P)
        self.assertGreater(res, 0.10 * abs(dd))
        for scatter, want in ((None, "inconsistent probes"),
                              (res * math.sqrt(2) / 2.4, "trying"),
                              (res * math.sqrt(2) / 2.6, "inconsistent probes")):
            pt = point(h=2, remeasure=False)
            for c, z in zip(SET, zs):
                pt.add({2: c}, {2: (z, 0.5) if scatter is None
                                else (z, 0.5, scatter)})
            self.assertEqual(pt.state[2]["status"], want, scatter)


class RealDisagreementIsStillRejected(unittest.TestCase):
    def status(self, zs, noise=1.0, scatter=1.5):
        pt = point(h=2, remeasure=False)
        for c, z in zip(SET, zs):
            pt.add({2: c}, {2: (z, noise, scatter)})
        return pt.state[2]["status"]

    def test_a_disturbed_stroke(self):
        G, d = 3000., 60.                           # probe response 30
        clean = [d + G * c for c in SET]
        self.assertEqual(self.status(clean), "trying")
        for k in range(4):
            zs = list(clean)
            zs[k] += 45j                            # 1.5 x the probe response
            self.assertEqual(self.status(zs), "inconsistent probes", k)

    def test_probes_that_follow_another_law(self):
        # the response turns the wrong way round: a = d + G conj(c)
        G, d = 3000., 60.
        zs = [d + G * c.conjugate() for c in SET]
        self.assertIn(self.status(zs), ("inconsistent probes",
                                        "weak probe response"))
        # a response that is not linear in the correction
        zs = [d + G * c + 4e5 * c * c for c in SET]
        self.assertEqual(self.status(zs), "inconsistent probes")

    def test_never_a_correction_from_such_a_point(self):
        G, d = 3000., 60.
        zs = [d + G * c for c in SET]
        zs[2] += 60.
        pt = point(h=2, remeasure=False)
        for c, z in zip(SET, zs):
            pt.add({2: c}, {2: (z, 1.0, 1.5)})
        self.assertIsNone(pt.next_correction())
        row = pt.summary()["harmonics"]["2"]
        self.assertNotIn("c", row)
        self.assertEqual(row["after_um"], row["before_um"])


class MeasuredOnceMore(unittest.TestCase):
    """REMEASURE_MIN_UM, Point stage "remeasure"."""
    H, SPEED, PERIOD = 4, 8.0, 0.64
    G = 8600. * cmath.exp(0.78j)
    D = 449. * cmath.exp(2.2j)                      # 4.5 um at 50 Hz

    def reading(self, odd_first=0.27, noise=2.0, seed=1, always=0.0):
        rng = np.random.default_rng(seed)
        G, D = self.G, self.D

        def f(c, n):
            a = D + G * c + noise * complex(rng.standard_normal(),
                                            rng.standard_normal())
            if n == 0:
                a += odd_first * D * 1j
            if always:
                a += always * abs(D) * complex(rng.standard_normal(),
                                               rng.standard_normal())
            return a, 4.5, 11.0
        return f

    def test_an_odd_first_stroke_no_longer_costs_the_point(self):
        pt = point(self.H, self.SPEED, self.PERIOD)
        n = feed(pt, self.H, self.reading())
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "accepted")
        self.assertTrue(row["remeasured"])
        self.assertEqual(row["strokes"], 8)
        self.assertGreater(row["first_residual"], 0.30)
        self.assertLess(row["after_um"], 0.1 * row["before_um"])
        self.assertAlmostEqual(row["c_mag_rad"], abs(self.D / self.G), delta=0.004)
        self.assertLessEqual(n, 4 + 4 + 3)
        # without the second set, as 0.40.3: left uncorrected
        pt = point(self.H, self.SPEED, self.PERIOD, remeasure=False)
        self.assertEqual(feed(pt, self.H, self.reading()), 4)
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "inconsistent probes")
        self.assertNotIn("remeasured", row)

    def test_the_second_set_is_the_first_again(self):
        pt = point(self.H, self.SPEED, self.PERIOD)
        asked = []
        f = self.reading()
        for n in range(8):
            c = pt.next_correction()
            asked.append(c[self.H])
            self.assertEqual(pt.remeasuring(), [self.H] if n >= 4 else [])
            pt.add(c, {self.H: f(c[self.H], n)})
        self.assertEqual(asked[:4], asked[4:])
        self.assertEqual(asked[0], 0j)
        self.assertEqual(pt.stage, "verify")
        self.assertEqual(pt.remeasuring(), [])

    def test_only_once(self):
        # strokes that keep disagreeing: one second set, then left alone
        pt = point(self.H, self.SPEED, self.PERIOD)
        n = feed(pt, self.H, self.reading(odd_first=0., always=0.4, seed=4))
        self.assertEqual(n, 8)
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "inconsistent probes")
        self.assertTrue(row["remeasured"])
        self.assertNotIn("c", row)
        self.assertEqual(row["after_um"], row["before_um"])

    def test_not_below_half_a_micrometre(self):
        self.assertEqual(cal.REMEASURE_MIN_UM, 0.5)
        pt = point(self.H, 80.0, self.PERIOD)       # 500 Hz: 0.05 um
        n = feed(pt, self.H, self.reading())
        self.assertEqual(n, 4)
        self.assertEqual(pt.summary()["harmonics"]["4"]["status"],
                         "inconsistent probes")

    def test_a_second_set_that_cannot_be_read_changes_nothing(self):
        pt = point(self.H, self.SPEED, self.PERIOD)
        f = self.reading()
        for n in range(8):
            c = pt.next_correction()
            pt.add(c, {self.H: f(c[self.H], n)} if n != 6 else {})
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "inconsistent probes")
        self.assertEqual(row["strokes"], 4)
        self.assertIsNone(pt.next_correction())
        # judged on four strokes: not marked as measured twice
        self.assertNotIn("remeasured", row)
        self.assertTrue(row["second_unread"])

    def test_both_directions_share_the_passes(self):
        # the other direction waits with what it has while one is measured
        # again: at most 4 passes more for the speed
        a = point(self.H, self.SPEED, self.PERIOD)
        b = cal.Point(self.SPEED, "neg", [self.H], self.PERIOD)
        fa, fb = self.reading(), self.reading(odd_first=0., seed=9)
        passes = 0
        while True:
            ca, cb = a.next_correction(), b.next_correction()
            if ca is None and cb is None:
                break
            if ca is not None:
                a.add(ca, {self.H: fa(ca[self.H], passes)})
            if cb is not None:
                b.add(cb, {self.H: fb(cb[self.H], passes)})
            passes += 1
        self.assertLessEqual(passes, 4 + 4 + 3)
        self.assertEqual(a.summary()["harmonics"]["4"]["status"], "accepted")
        self.assertEqual(b.summary()["harmonics"]["4"]["status"], "accepted")
        self.assertNotIn("remeasured", b.summary()["harmonics"]["4"])

    def test_the_list_for_the_result(self):
        pt = point(self.H, self.SPEED, self.PERIOD)
        feed(pt, self.H, self.reading())
        pts = cal.remeasured_points({"pos": [pt.summary()], "neg": []})
        self.assertEqual(len(pts), 1)
        self.assertEqual((pts[0]["speed"], pts[0]["dir"], pts[0]["h"],
                          pts[0]["status"]), (8.0, "pos", 4, "accepted"))
        self.assertGreater(pts[0]["first_residual"], pts[0]["residual"])
        self.assertEqual(cal.remeasured_points({"pos": [], "neg": []}), [])


class TheKalicoPoint(unittest.TestCase):
    """H4 at 8 mm/s, + direction, calibration 20261219-092330: 0.40.3 left
    4 um there on both motors (verification 20261219-093634). The recording
    holds, besides the four identification strokes, three later strokes at
    that speed with the 4th harmonic uncorrected."""

    def cell(self, stepper):
        return next(c for c in IDENT["cells"] if c["stepper"] == stepper
                    and c["speed"] == 8.0 and c["dir"] == "pos" and c["h"] == 4)

    def test_first_look_rejects_and_asks_for_the_second_set(self):
        for st in ("stepper_x", "stepper_y"):
            c = self.cell(st)
            self.assertEqual(c["status_0403"], "inconsistent probes")
            pt = point(4, 8.0, IDENT["period_mm"])
            for k in range(4):
                pt.add({4: complex(*c["c"][k])},
                       {4: (complex(*c["z"][k]), c["noise"][k], c["scatter"][k])})
            self.assertEqual(pt.state[4]["status"], "inconsistent probes")
            self.assertEqual(pt.stage, "remeasure")
            self.assertEqual(pt.remeasuring(), [4])
            # far beyond what the strokes' scatter explains
            self.assertGreater(pt.state[4]["fit_scatter"],
                               4 * pt.state[4]["scatter"])

    def test_all_recorded_strokes_together_pass(self):
        want = {"stepper_x": 0.0511, "stepper_y": 0.0402}
        for st in ("stepper_x", "stepper_y"):
            c = self.cell(st)
            self.assertEqual(len(c["z"]), 7)
            pt = point(4, 8.0, IDENT["period_mm"])
            rows = [(complex(*c["c"][k]), (complex(*c["z"][k]), c["noise"][k],
                                           c["scatter"][k])) for k in range(7)]
            self.assertFalse(pt._fit(4, rows, first=False))
            self.assertEqual(pt.state[4]["status"], "trying")
            self.assertAlmostEqual(abs(pt.state[4]["candidate"]), want[st],
                                   delta=0.0005)
            self.assertLess(abs(pt.state[4]["candidate"]), cal.LIMIT_RAD[4])

    def test_what_the_new_rules_do_with_the_other_rejected_points(self):
        # of the 11 points of this calibration that 0.40.3 called
        # inconsistent, the first four strokes now pass where the fit's
        # scatter is within 2.5 x the expected scatter; none of the points
        # 0.40.3 kept or dropped for size changes
        changed = 0
        for c in IDENT["cells"]:
            pt = cal.Point(c["speed"], c["dir"], [c["h"]], IDENT["period_mm"],
                           remeasure=False)
            for k in range(4):
                pt.add({c["h"]: complex(*c["c"][k])},
                       {c["h"]: (complex(*c["z"][k]), c["noise"][k],
                                 c["scatter"][k])})
            st = pt.state[c["h"]]
            was = c["status_0403"]
            now = "accepted" if st["status"] == "trying" else st["status"]
            if was != "inconsistent probes":
                self.assertEqual(now, was, (c["stepper"], c["speed"], c["h"]))
            elif now != was:
                changed += 1
                self.assertEqual(now, "accepted")
                self.assertLessEqual(st["fit_scatter"], 2.5 * st["scatter"])
            else:
                self.assertGreater(st["fit_scatter"], 2.5 * st["scatter"])
        self.assertEqual(changed, 7)


class ClosedLoop(unittest.TestCase):
    """The whole point procedure against a printer whose error and response
    are known (from the real calibration): readings scatter as real ones do
    (noise, 2 % in size, a timing offset per stroke)."""
    HS = (1, 2, 4)

    def setUp(self):
        self.period = TRUTH["period_mm"]
        self.tab = {int(h): {row[0]: (complex(row[1], row[2]),
                                      complex(row[3], row[4]), row[5], row[6])
                             for row in rows} for h, rows in TRUTH["h"].items()}

    def run_speed(self, v, rng, remeasure=True, odd_first=0.0):
        hs = [h for h in self.HS if v in self.tab[h]]
        pt = cal.Point(v, "pos", hs, self.period, remeasure=remeasure)
        n = 0
        while True:
            c = pt.next_correction()
            if c is None:
                break
            tau = 30e-6 * rng.standard_normal()
            meas = {}
            for h in hs:
                G, want, between, near = self.tab[h][v]
                f = h * v / self.period
                a = G * (c[h] - want)
                if n == 0 and odd_first:
                    a += odd_first * abs(G * want) * cmath.exp(
                        1j * rng.uniform(0, 6.28))
                a *= (1 + 0.02 * rng.standard_normal()) * cmath.exp(
                    2j * math.pi * f * tau)
                a += near * complex(rng.standard_normal(),
                                    rng.standard_normal()) / math.sqrt(2)
                meas[h] = (a, between, cal.stroke_scatter(near, abs(a), f))
            pt.add(c, meas)
            n += 1
        return pt.summary(), n

    def left(self, points):
        """True RMS left at the calibration speeds (um), all harmonics."""
        tot = []
        for p in points:
            s = 0.
            for h in self.HS:
                if p["speed"] not in self.tab[h]:
                    continue
                G, want, _, _ = self.tab[h][p["speed"]]
                row = p["harmonics"][str(h)]
                c = cal.from_table(*row["c"]) if row["status"] == "accepted" else 0j
                s += cal.um(abs(G * (c - want)), h * p["speed"] / self.period) ** 2
            tot.append(s)
        return math.sqrt(np.mean(tot))

    def test_accepted_corrections_are_right(self):
        rng = np.random.default_rng(21)
        points, errs = [], []
        for v in TRUTH["speeds"]:
            sm, n = self.run_speed(v, rng)
            self.assertLessEqual(n, 4 + 4 + 3)
            points.append(sm)
            for h in self.HS:
                row = sm["harmonics"].get(str(h), {})
                if row.get("status") == "accepted" and v in self.tab[h]:
                    want = self.tab[h][v][1]
                    errs.append(abs(cal.from_table(*row["c"]) - want) / abs(want))
        self.assertGreater(len(errs), 20)
        self.assertLess(float(np.median(errs)), 0.10)
        self.assertLess(max(errs), 0.60)
        none = self.left([{"speed": v, "harmonics": {str(h): {"status": "x"}
                                                     for h in self.HS}}
                          for v in TRUTH["speeds"]])
        self.assertLess(self.left(points), 0.25 * none)

    def test_an_odd_first_stroke_with_and_without_the_second_set(self):
        # the first stroke at every speed off by 25 % of the harmonic: the
        # second set brings back what it cost, in no seed the other way
        gain = []
        for seed in range(6):
            a = [self.run_speed(v, np.random.default_rng(100 + seed),
                                remeasure=False, odd_first=0.25)[0]
                 for v in TRUTH["speeds"]]
            b = [self.run_speed(v, np.random.default_rng(100 + seed),
                                remeasure=True, odd_first=0.25)[0]
                 for v in TRUTH["speeds"]]
            self.assertLessEqual(self.left(b), self.left(a) + 0.05)
            gain.append(self.left(a) - self.left(b))
        self.assertGreater(float(np.mean(gain)), 0.3)


class IntervalCheck(unittest.TestCase):
    """The expected-error rule (GAP_ERR_UM)."""

    def pt(self, v, c, g=20000., before=5.0):
        return {"speed": v, "harmonics": {"2": {
            "status": "accepted", "c": cal.to_table(c), "freq": 2 * v / 0.8,
            "response": [g, 0.], "before_um": before}}}

    def test_a_change_that_could_leave_a_micrometre_is_flagged(self):
        # 60 -> 46 mrad between 12.9 and 16.7 mm/s, hardly any turn: the
        # turn and size rules say nothing
        pts = [self.pt(12.9, 0.060 * cmath.exp(1j)),
               self.pt(16.7, 0.046 * cmath.exp(1.05j))]
        out = cal.interval_checks(pts, 2)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["why"], ["expected error"])
        self.assertGreaterEqual(out[0]["expected_um"], cal.GAP_ERR_UM)
        self.assertAlmostEqual(out[0]["suggest"], 14.7, places=1)
        self.assertLess(out[0]["turn_deg"], 45)
        # by hand: half the change times the response, as displacement
        f = 2 * math.sqrt(12.9 * 16.7) / 0.8
        dc = abs(0.060 * cmath.exp(1j) - 0.046 * cmath.exp(1.05j))
        self.assertAlmostEqual(out[0]["expected_um"],
                               cal.um(20000. * dc / 2, f), places=2)

    def test_a_small_change_is_not(self):
        pts = [self.pt(12.9, 0.060 * cmath.exp(1j)),
               self.pt(16.7, 0.058 * cmath.exp(1.02j))]
        self.assertEqual(cal.interval_checks(pts, 2), [])

    def test_the_turn_rule_still_fires_and_says_why(self):
        pts = [self.pt(100., 0.010, g=2000.),
               self.pt(130., 0.010 * cmath.exp(2j), g=2000.)]
        out = cal.interval_checks(pts, 2)
        self.assertEqual(out[0]["why"], ["turn"])
        self.assertIn("expected_um", out[0])

    def test_old_points_without_a_response_do_not_break_it(self):
        a, b = self.pt(12.9, 0.06), self.pt(16.7, 0.02)
        for p in (a, b):
            del p["harmonics"]["2"]["response"]
        out = cal.interval_checks([a, b], 2)
        self.assertEqual([x["why"] for x in out], [["size"]])


if __name__ == "__main__":
    unittest.main()
