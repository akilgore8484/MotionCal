"""0.41.0, after the review of the phase gates (development notes 0.41.0, PHASE2).

1. A point that only the scatter rule lets through the residual gate is kept
   only if a measured pass with its correction halves the harmonic
   (calibrate.IMPROVE_SCATTER); a point 0.40.3 would have admitted is judged
   exactly as 0.40.3 judged it.
2. The noise next to a harmonic leaves out its largest neighbour reading
   (orders.near_level), so a steady tone on one neighbouring order does not
   inflate it.
3. A second set of strokes that could not be read is not called "measured
   twice"; the console says "once more" once per speed.
4. The "made worse" sentence gives the range of its own rule; the advice
   names ACTION=REBUILD only for a table from before the last change to the
   table rules (calibrate.TABLE_RULES_SINCE).
"""
import cmath
import math
import unittest

import numpy as np

import test_phase_runs_041 as runs041
import test_phase_coolstep as rig
from motioncal.analysis import orders
from motioncal.phase import calibrate as cal
from motioncal.phase import report
from motioncal.phase import tables
from motioncal.phase import verify as ver

P = 0.01
W = cmath.exp(2j * math.pi / 3)
SET = [0j, P, P * W, P * W * W]
H, PERIOD = 2, 0.8


def strokes(G=1000., d=30., off=12.):
    """Four identification strokes of a linear point with the baseline read
    `off` too high: residual beyond both of 0.40.3's limits for off=12."""
    zs = [d + G * c for c in SET]
    zs[0] += off
    return zs


def drive(pt, after, zs=None, noise=0.5, scatter=None):
    """Feed a Point: the four strokes zs, then every pass with a correction
    reads after(k) (k = 0, 1, 2: the tried passes in turn). -> passes."""
    zs = zs or strokes()
    n = 0
    while True:
        c = pt.next_correction()
        if c is None:
            return n
        a = zs[n] if n < 4 else after(n - 4)
        pt.add(c, {H: (a, noise) if scatter is None else (a, noise, scatter)})
        n += 1
        assert n <= 11


def point(remeasure=False, speed=40.):
    return cal.Point(speed, "pos", [H], PERIOD, remeasure=remeasure)


class APointLetInByTheScatterRule(unittest.TestCase):
    """The baseline stroke is 12 off on a harmonic of 30 with a probe
    response of 10: residual 0.5 of the probe response and 0.13 of the
    harmonic, beyond both limits."""

    def setUp(self):
        dd, GG, res = cal.identify(SET, strokes())
        self.d, self.res = abs(dd), res
        self.assertGreater(res, cal.MAX_RESIDUAL * abs(GG) * P)
        self.assertGreater(res, cal.MAX_RESIDUAL_D * abs(dd))
        # a scatter figure that explains the residual, and one that does not
        self.explains = res * math.sqrt(2) / 2.4
        self.too_small = res * math.sqrt(2) / 2.6

    def test_the_constants(self):
        self.assertEqual(cal.IMPROVE_SCATTER, 0.5)
        self.assertEqual(cal.IMPROVE, 0.8)
        self.assertEqual(cal.need_share("scatter"), 0.5)
        self.assertEqual(cal.need_share("limits"), 0.8)
        self.assertEqual(cal.need_share(None), 0.8)

    def test_it_is_marked_and_needs_half(self):
        pt = point()
        for c, z in zip(SET, strokes()):
            pt.add({H: c}, {H: (z, 0.5, self.explains)})
        st = pt.state[H]
        self.assertEqual(st["status"], "trying")
        self.assertEqual(st["admitted_by"], "scatter")
        # the same strokes without that excuse: rejected, nothing recorded
        pt = point()
        for c, z in zip(SET, strokes()):
            pt.add({H: c}, {H: (z, 0.5, self.too_small)})
        self.assertEqual(pt.state[H]["status"], "inconsistent probes")
        self.assertNotIn("admitted_by", pt.state[H])
        self.assertNotIn("admitted_by", pt.summary()["harmonics"]["2"])

    def test_kept_when_a_measured_pass_halves_the_harmonic(self):
        pt = point()
        n = drive(pt, lambda k: 0.45 * self.d, scatter=self.explains)
        row = pt.summary()["harmonics"]["2"]
        self.assertEqual(row["status"], "accepted")
        self.assertEqual((row["admitted_by"], row["need"]), ("scatter", 0.5))
        self.assertAlmostEqual(row["after_um"], cal.um(0.45 * self.d, 100.))
        self.assertAlmostEqual(row["need_um"], cal.um(0.5 * self.d, 100.))
        self.assertAlmostEqual(row["tried_um"], row["after_um"])
        self.assertLessEqual(n, 4 + 3)

    def test_not_kept_at_sixty_percent(self):
        # 0.40.3's rule (and 0.41.0 before the review) kept this
        pt = point()
        drive(pt, lambda k: 0.6 * self.d, scatter=self.explains)
        row = pt.summary()["harmonics"]["2"]
        self.assertEqual(row["status"], "no improvement")
        self.assertNotIn("c", row)
        self.assertEqual(row["after_um"], row["before_um"])
        self.assertEqual((row["admitted_by"], row["need"]), ("scatter", 0.5))
        self.assertAlmostEqual(row["tried_um"], cal.um(0.6 * self.d, 100.))
        self.assertGreater(row["tried_um"], row["need_um"])
        self.assertEqual(
            cal.tried_note(row), "%.2f um with the correction, needed %.2f or "
            "less (half: let in by the scatter rule)" % (row["tried_um"],
                                                         row["need_um"]))

    def test_the_best_of_the_tried_passes_counts(self):
        seq = [0.7, 0.9, 0.48]
        pt = point()
        drive(pt, lambda k: seq[k] * self.d, scatter=self.explains)
        row = pt.summary()["harmonics"]["2"]
        # the second try was worse than the first, so there is no third: the
        # first, at 0.7, is not enough
        self.assertEqual(row["status"], "no improvement")
        self.assertAlmostEqual(row["tried_um"], cal.um(0.7 * self.d, 100.))

    def test_down_to_the_noise_does_not_count_for_it(self):
        # a weak harmonic, 3.2 x the noise figure; the pass with the
        # correction reads 1.9 x the noise, which is 0.59 of the harmonic
        odd = strokes(G=4000., d=30., off=30.)
        dd, GG, res = cal.identify(SET, odd)
        self.assertGreater(res, cal.MAX_RESIDUAL * abs(GG) * P)
        self.assertGreater(res, cal.MAX_RESIDUAL_D * abs(dd))
        noise = abs(dd) / 3.2
        pt = point()
        drive(pt, lambda k: 1.9 * noise, zs=odd, noise=noise,
              scatter=res * math.sqrt(2) / 2.4)
        row = pt.summary()["harmonics"]["2"]
        self.assertEqual((row["status"], row["admitted_by"]),
                         ("no improvement", "scatter"))
        # a point within the limits with such readings is kept, as in
        # 0.40.3 (at most twice the noise)
        clean = strokes(G=4000., d=30., off=0.)
        noise = 30. / 3.2
        pt = point()
        drive(pt, lambda k: 1.9 * noise, zs=clean, noise=noise, scatter=1.0)
        row = pt.summary()["harmonics"]["2"]
        self.assertEqual((row["status"], row["admitted_by"], row["need"]),
                         ("accepted", "limits", 0.8))
        # (what it needed: 80 % of the harmonic; twice the noise is the
        # smaller of the two for every point that passes the size gates)
        self.assertAlmostEqual(row["need_um"], cal.um(0.8 * 30., 100.))

    def test_the_list_for_the_result_and_the_report(self):
        a, b = point(), point(speed=80.)
        drive(a, lambda k: 0.45 * self.d, scatter=self.explains)
        drive(b, lambda k: 0.6 * self.d, scatter=self.explains)
        c = point(speed=20.)
        drive(c, lambda k: 0.1 * self.d, zs=strokes(off=0.), scatter=1.0)
        pts = {"pos": [c.summary(), a.summary(), b.summary()], "neg": []}
        got = cal.scatter_points(pts)
        self.assertEqual([(x["speed"], x["dir"], x["h"], x["status"]) for x in got],
                         [(40., "pos", 2, "accepted"),
                          (80., "pos", 2, "no improvement")])
        for x in got:
            self.assertEqual(sorted(x), ["before_um", "dir", "h", "need_um",
                                         "speed", "status", "tried_um"])
        self.assertEqual(cal.scatter_points({"pos": [], "neg": []}), [])
        html = report._by_scatter({"by_scatter": got})
        for s in ("Points let in by the scatter rule", "at most half of the "
                  "harmonic", "MotionCal's own choice", "Kept: 1 of 2.", "left uncorrected (no improvement)"):
            self.assertIn(s, html)
        self.assertEqual(report._by_scatter({}), "")
        self.assertEqual(report._by_scatter({"by_scatter": []}), "")
        for bad in ("None", "nan"):
            self.assertNotIn(bad, html)


class APoint0403WouldHaveAdmitted(unittest.TestCase):
    """Judged exactly as in 0.40.3, whatever scatter figure comes with it."""

    def keep_0403(self, best, d, noise, base):
        return best < base and (best <= 0.8 * d or best <= 2.0 * noise)

    def test_seventy_percent_is_still_enough(self):
        clean = strokes(off=0.)
        d0 = abs(cal.identify(SET, clean)[0])
        for scatter in (None, 0.01, 1.0, 100.):
            pt = point()
            drive(pt, lambda k: 0.7 * d0, zs=clean, scatter=scatter)
            row = pt.summary()["harmonics"]["2"]
            self.assertEqual(row["status"], "accepted", scatter)
            self.assertEqual((row["admitted_by"], row["need"]), ("limits", 0.8))

    def test_random_points_within_the_limits(self):
        rng = np.random.default_rng(4)
        seen = {"accepted": 0, "no improvement": 0}
        for trial in range(400):
            G = 10 ** rng.uniform(2.6, 3.6) * cmath.exp(1j * rng.uniform(0, 6.28))
            d = 10 ** rng.uniform(1.0, 2.0) * cmath.exp(1j * rng.uniform(0, 6.28))
            noise = abs(d) / rng.uniform(3.5, 30.)
            zs = [d + G * c + 0.02 * abs(G) * P * complex(
                rng.standard_normal(), rng.standard_normal()) for c in SET]
            reads = [abs(d) * rng.uniform(0.05, 1.1) for _ in range(3)]
            pt = point()
            drive(pt, lambda k: reads[k], zs=zs, noise=noise,
                  scatter=abs(d) * rng.uniform(0.001, 1.0))
            st = pt.state[H]
            if st.get("admitted_by") != "limits" or st["status"] not in seen:
                continue
            tried = [r for r in reads[:st["steps"]]]
            best = min(tried + [st["base"]])
            want = self.keep_0403(best, abs(st["d"]), noise, st["base"])
            self.assertEqual(st["status"] == "accepted", want, trial)
            seen[st["status"]] += 1
        self.assertGreater(seen["accepted"], 100)
        self.assertGreater(seen["no improvement"], 20)

    def test_readings_without_a_scatter_figure_never_use_the_new_rule(self):
        pt = point()
        for c, z in zip(SET, strokes()):
            pt.add({H: c}, {H: (z, 0.5)})
        self.assertEqual(pt.state[H]["status"], "inconsistent probes")

    def test_a_point_admitted_on_eight_strokes_within_the_limits(self):
        # the odd first stroke of tests/test_phase_gates.py: second set,
        # then within the limits on the four-stroke scale: 0.8 applies
        G, D = 8600. * cmath.exp(0.78j), 449. * cmath.exp(2.2j)
        pt = cal.Point(8.0, "pos", [4], 0.64)
        n = 0
        while True:
            c = pt.next_correction()
            if c is None:
                break
            a = D + G * c[4]
            if n == 0:
                a += 0.27j * D
            pt.add(c, {4: (a, 4.5, 11.0)})
            n += 1
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual((row["status"], row["strokes"], row["remeasured"]),
                         ("accepted", 8, True))
        self.assertEqual((row["admitted_by"], row["need"]), ("limits", 0.8))


class TheWorstCaseOfTheReview(unittest.TestCase):
    """Every stroke of a large harmonic at 700 Hz scattered by 0.4 of the
    harmonic, three times what the scatter model expects: the case in which
    the scatter rule kept most corrections that truly made things worse
    (1.2 to 1.3 % of all points with 0.8 for every point)."""

    def kept_and_worse(self, n=2500, seed=1):
        rng = np.random.default_rng(seed)
        f, kept, worse = 700., 0, 0
        for _ in range(n):
            d = 12000. * cmath.exp(1j * rng.uniform(0, 6.28))
            G = 1200. / P * cmath.exp(1j * rng.uniform(0, 6.28))
            pt = cal.Point(f * PERIOD / H, "pos", [H], PERIOD)
            while True:
                c = pt.next_correction()
                if c is None:
                    break
                a = d + G * c[H]
                a *= (1 + 0.02 * rng.standard_normal()) * cmath.exp(
                    2j * math.pi * f * 30e-6 * rng.standard_normal())
                a += 40. * complex(rng.standard_normal(),
                                   rng.standard_normal()) / math.sqrt(2)
                a += 0.4 * abs(d) * cmath.exp(1j * rng.uniform(0, 6.28))
                near = orders.near_level(40. * np.abs(
                    rng.standard_normal(6) + 1j * rng.standard_normal(6))
                    / math.sqrt(2))
                pt.add(c, {H: (a, 40. / 1.55, cal.stroke_scatter(near, abs(a), f))})
            st = pt.state[H]
            if st["status"] == "accepted":
                kept += 1
                worse += abs(d + G * st["best_c"]) > abs(d)
        return kept, worse

    def test_halving_takes_most_of_them_out(self):
        kept, worse = self.kept_and_worse()
        self.assertGreater(kept, 100)               # the rule still admits
        self.assertLessEqual(worse, 6)              # 0.24 % of 2500
        old = cal.IMPROVE_SCATTER
        cal.IMPROVE_SCATTER = cal.IMPROVE           # as before the review
        try:
            kept0, worse0 = self.kept_and_worse()
        finally:
            cal.IMPROVE_SCATTER = old
        self.assertGreater(kept0, kept)
        self.assertGreaterEqual(worse0, 4 * max(worse, 1))
        self.assertGreater(worse0, 15)


class TheNoiseNextToAHarmonic(unittest.TestCase):
    def test_even_noise_reads_its_rms(self):
        rng = np.random.default_rng(2)
        for n in (3, 4, 5, 6):
            z = np.abs(rng.standard_normal((40000, n)) +
                       1j * rng.standard_normal((40000, n))) * 3. / math.sqrt(2)
            got = np.array([orders.near_level(row) for row in z])
            self.assertAlmostEqual(float(np.mean(got ** 2)), 9.0, delta=0.2, msg=n)

    def test_few_readings_are_all_used(self):
        self.assertEqual(orders.near_level([]), 0.0)
        self.assertAlmostEqual(orders.near_level([3.]), 3.)
        self.assertAlmostEqual(orders.near_level([3., 4.]), math.sqrt(12.5))
        self.assertEqual(orders.NEAR_DROP, 1)

    def test_one_loud_reading_is_left_out(self):
        quiet = [1.0, 1.1, 0.9, 1.0, 1.05]
        a = orders.near_level(quiet + [1.0])
        b = orders.near_level(quiet + [150.])
        self.assertLess(b, 1.3 * a)
        # two of them are not
        self.assertGreater(orders.near_level(quiet[:4] + [150., 150.]), 50.)
        # and never more than the largest reading kept allows
        self.assertLessEqual(b, 1.19 * max(quiet))

    def _stroke(self, tones=(), broad=0., seed=3, dur=1.6):
        rng = np.random.default_rng(seed)
        fs, v, period, steps = 3200., 40., 0.8, 128
        t = np.arange(0, dur, 1 / fs)
        pos = v * t
        mcu = np.round(pos / (period / steps)).astype(np.int64)
        th = 2 * math.pi * pos / period
        acc = (300 * np.cos(th + .3) + 200 * np.cos(2 * th - 1.) +
               80 * np.cos(4 * th + 2.) + 20 * rng.standard_normal(len(t)))
        for q in tones:
            acc = acc + 150 * np.cos(q * th + rng.uniform(0, 6.28))
        if broad:                       # noise between 80 and 120 Hz
            n = len(t)
            F = np.fft.rfft(rng.standard_normal(n))
            fr = np.fft.rfftfreq(n, 1 / fs)
            F[(fr < 80) | (fr > 120)] = 0
            acc = acc + broad * np.fft.irfft(F, n) * math.sqrt(fs / 80.)
        xyz = np.column_stack([acc, np.zeros_like(acc), np.zeros_like(acc)])
        r = orders.analyze_stroke(
            t, xyz, mcu, step_dist=period / steps, period_steps=steps,
            u_xy=(1., 0.), speed=v, sign=1, harmonics=(1, 2, 4), near_noise=True)
        return r["noise_near"]

    def test_a_tone_on_one_neighbouring_order_does_not_inflate_it(self):
        plain = self._stroke()
        for q in (1.5, 1.625, 1.75, 2.25, 2.375, 2.5):
            near = self._stroke(tones=(q,))
            # with every reading in the figure this was 60 times the plain one
            self.assertLess(near["2"], 2.0 * plain["2"], q)
            self.assertLess(near["4"], 1.5 * plain["4"], q)

    def test_two_tones_or_noise_all_around_stay_in(self):
        plain = self._stroke()
        self.assertGreater(self._stroke(tones=(1.75, 2.25))["2"], 20 * plain["2"])
        broad = self._stroke(broad=60.)
        self.assertGreater(broad["2"], 5 * plain["2"])
        self.assertLess(broad["4"], 2 * plain["4"])


class ASecondSetThatCouldNotBeRead(unittest.TestCase):
    G, D = 8600. * cmath.exp(0.78j), 449. * cmath.exp(2.2j)

    def run_point(self, unread):
        pt = cal.Point(8.0, "pos", [4], 0.64)
        for n in range(8):
            c = pt.next_correction()
            a = self.D + self.G * c[4] + (0.27j * self.D if n == 0 else 0)
            pt.add(c, {4: (a, 4.5, 11.0)} if n != unread else {})
        return pt

    def test_it_is_not_called_measured_twice(self):
        pt = self.run_point(unread=6)
        row = pt.summary()["harmonics"]["4"]
        self.assertEqual((row["status"], row["strokes"]),
                         ("inconsistent probes", 4))
        self.assertNotIn("remeasured", row)
        self.assertNotIn("first_residual", row)
        self.assertTrue(row["second_unread"])
        self.assertEqual(cal.remeasured_points({"pos": [pt.summary()],
                                                "neg": []}), [])

    def test_a_second_set_that_was_read_is(self):
        pt = self.run_point(unread=None)
        row = pt.summary()["harmonics"]["4"]
        self.assertTrue(row["remeasured"])
        self.assertEqual(row["strokes"], 8)
        self.assertNotIn("second_unread", row)

    def test_the_report_says_so(self):
        pt = self.run_point(unread=6)
        r = {"harmonics": [4], "expected": {}, "speeds": [8.0], "accel": 5000.,
             "period_mm": 0.64, "points": {"pos": [pt.summary()], "neg": []}}
        html = report._cal_motor("stepper_x", r)
        self.assertIn("second set of passes could not be read", html)
        self.assertNotIn("measured twice", html)


class TheConsoleDuringACalibration(runs041.Calibration):
    """The stand-in printer of test_phase_runs_041: at 20 mm/s the first
    stroke is odd in BOTH directions, and at 40 mm/s the 2nd harmonic of the
    + direction is let in by the scatter rule and does not halve."""

    def lockin(self, geo, s, mcu, v, harmonics):
        n = sum(1 for p in self.passes if p[0] == v)
        out = {}
        for d in tables.DIRS:
            out[d] = {}
            for h in harmonics:
                dd = self.d(h, v)
                a = dd + self.G[h] * self.applied(d, h)
                scatter = abs(dd) / 30.
                if v == 20. and n == 1 and h == 4:
                    a += 0.3j * dd
                if v == 40. and d == "pos" and h == 2:
                    # one odd stroke that the expected scatter explains;
                    # whatever correction is then tried takes a third off
                    scatter = abs(dd) / 3.
                    if n == 1:
                        a += 0.3j * dd
                    if n > 4:
                        a = 0.65 * dd
                out[d][h] = (a, abs(dd) / 50., scatter)
        return out, {}

    def test_what_the_console_says(self):
        res, gcmd, said = self.calibrate(odd=False)
        again = [t for t in gcmd.said if "once more" in t]
        # both directions ask at 20 mm/s: one line for the four passes
        self.assertEqual(len(again), 1, again)
        self.assertRegex(again[0], r"^MotionCal: stepper_x 20 mm/s: the test "
                         r"passes disagree on \+ H4 \(1\.\d\d um\), - H4 "
                         r"\(1\.\d\d um\); measuring this speed once more "
                         r"\(4 passes\)$")
        self.assertEqual(res["extra_passes"], 4)
        self.assertEqual(len(res["remeasured"]), 2)
        # the point let in by the scatter rule
        self.assertEqual([(x["speed"], x["dir"], x["h"], x["status"])
                          for x in res["by_scatter"]],
                         [(40., "pos", 2, "no improvement")])
        row = res["points"]["pos"][1]["harmonics"]["2"]
        self.assertEqual((row["admitted_by"], row["need"]), ("scatter", 0.5))
        self.assertGreater(row["tried_um"], row["need_um"])
        self.assertLess(row["tried_um"], 0.8 * 1.5)     # 0.8 would have kept it
        line = [t for t in gcmd.said if "[2/2] 40 mm/s" in t][0]
        self.assertRegex(line, r"H2 1\.\d\d->1\.\d\d\(no improvement: 0\.\d\d um "
                         r"with the correction, needed 0\.\d\d or less \(half: "
                         r"let in by the scatter rule\)\)")
        self.assertIn("stepper_x: 1 point whose test passes disagreed by no "
                      "more than their expected scatter explains; such a point "
                      "is corrected only if a measured pass halves the "
                      "harmonic: 0 corrected", said)
        # the table has no correction of its own there
        series = res["profile"]["series"]["pos"]["2"]
        self.assertTrue(all(p[1] == 0 and p[2] == 0
                            for p in series if p[0] == 40.), series)
        self.assertTrue(any(p[1] or p[2] for p in series if p[0] == 20.))
        import json
        json.dumps(res)

    def test_the_report_names_the_rule(self):
        res, gcmd, said = self.calibrate(odd=False)
        meta = {"run_id": "20270102-100000", "created": 1798884000.0,
                "version": "0.41.0", "warnings": [], "errors": []}
        html = report.render(meta, "calibration", {"stepper_x": res})
        self.assertTrue("Points let in by the scatter rule" in html)
        self.assertTrue("with the correction, needed" in html)
        self.assertTrue("left uncorrected (no improvement)" in html)
        for bad in ("None", "nan", "undefined"):
            self.assertFalse(bad in html, bad)


# the stand-in's own tests are run where they are written
for _name in dir(runs041.Calibration):
    if _name.startswith("test_") and _name not in TheConsoleDuringACalibration.__dict__:
        setattr(TheConsoleDuringACalibration, _name, None)


WORSE = [{"h": 1, "dir": "pos", "kind": "worse", "change": 0.5, "ci": None,
          "off_um": 1.0, "on_um": 1.5, "text": "1st harmonic, forward: ..."}]


class RebuildIsNamedOnlyWhereItChangesTheTable(unittest.TestCase):
    def test_the_version(self):
        self.assertEqual(cal.TABLE_RULES_SINCE, "0.21.3")

    def test_the_advice(self):
        say = lambda built: ver.findings_advice(
            WORSE, built, "0.41.0", rules_since=cal.TABLE_RULES_SINCE)
        for old in ("0.5.1", "0.6.16", "0.20.1", "0.21.0", "0.21.2"):
            text = say(old)
            self.assertIn("ACTION=REBUILD", text, old)
            self.assertIn("built by MotionCal %s, older than the 0.41.0" % old, text)
        for same in ("0.21.3", "0.23.0", "0.32.0", "0.40.3"):
            text = say(same)
            self.assertNotIn("REBUILD", text, same)
            self.assertIn("built by MotionCal %s, by the same table rules as "
                          "the 0.41.0 running now" % same, text)
            self.assertIn("would change nothing", text)
            self.assertIn("calibrate again", text)
        # the table of the running version, or one whose builder is unknown
        for v in ("0.41.0", None):
            self.assertNotIn("built by", say(v))
        # a table the command cannot rebuild is never sent there
        self.assertNotIn("REBUILD", ver.findings_advice(
            WORSE, "0.6.16", "0.41.0", rebuild=False,
            rules_since=cal.TABLE_RULES_SINCE))
        self.assertEqual(ver.findings_advice([], "0.5.1", "0.41.0",
                                             rules_since="0.21.3"), "")

    def test_the_table_rules_this_version_stands_for(self):
        # If this fails because the table rules were changed on purpose, set
        # calibrate.TABLE_RULES_SINCE to the version that changes them: a
        # verification then names ACTION=REBUILD for every older table.
        def pt(v, st, c=None, h="2"):
            row = {"status": st, "freq": 2 * v / 0.8, "response": [2e4, 0.]}
            if c is not None:
                row["c"] = cal.to_table(c)
            return {"speed": v, "harmonics": {h: row}}
        pts = [pt(10., "below noise"), pt(20., "inconsistent probes"),
               pt(30., "accepted", 0.02 + 0.01j), pt(40., "no improvement"),
               pt(50., "accepted", 0.03 - 0.01j), pt(60., "weak probe response")]
        self.assertEqual(cal.build_series(pts, 2), [
            [20., 0., 0.], [30., 0.02, -0.01], [50., 0.03, 0.01], [60., 0., 0.]])
        one = [pt(v, "accepted", c, h="1") for v, c in (
            (10., 0.004 - 0.003j), (20., 0.005 - 0.004j), (30., 0.0045 - 0.0035j),
            (40., -0.012 + 0.001j))] + [pt(50., "below noise", h="1")]
        c, n, _, _ = cal.constant_value(one, 1)
        self.assertEqual(n, 4)
        self.assertAlmostEqual(c.real, 0.0045, delta=0.0004)
        self.assertAlmostEqual(c.imag, -0.0035, delta=0.0004)
        prof = cal.build_profile("stepper_x", 0.8, [1], {"pos": one, "neg": []})
        s = prof.to_dict()["series"]["pos"]["1"]
        self.assertEqual([p[0] for p in s], [10., 40., 50.])
        self.assertEqual(s[0][1:], s[1][1:])
        self.assertEqual(s[2][1:], [0., 0.])
        self.assertEqual(cal.CONSTANT_HARMONICS, (1,))


class TheMadeWorseSentence(unittest.TestCase):
    def summary(self, levels):
        rows = []
        for k, per_speed in levels.items():
            for v, (off, on) in per_speed.items():
                for arm, x in (("off", off), ("on", on)):
                    rows.append({"speed": v, "repeat": k, "arm": arm,
                                 "dirs": {"pos": {"m": x, "n": 0.01}}})
        return ver.summarize(rows, "m", "n")

    def test_the_range_belongs_to_the_rule(self):
        s = self.summary({0: {20.: (1., 1.5), 40.: (1., 1.5)},
                          1: {20.: (1., 1.3), 40.: (1., 1.3)},
                          2: {20.: (1., 1.7), 40.: (1., 1.7)}})
        f = ver.harmonic_findings({"1": {"pos": s}})
        self.assertEqual([(x["dir"], x["kind"]) for x in f], [("pos", "worse")])
        f = f[0]
        lo, hi = f["range"]
        m, se = math.log(1 + f["change"]), s["total_se"]
        self.assertAlmostEqual(lo, math.exp(m - 2 * se) - 1)
        self.assertAlmostEqual(hi, math.exp(m + 2 * se) - 1)
        self.assertGreater(lo, 0)
        # the 95 % interval of the same finding reaches further out
        self.assertLess(f["ci"][0], lo)
        self.assertGreater(f["ci"][1], hi)
        self.assertIn("(between +%d %% and +%d %% after allowing for twice the "
                      "scatter between the repeats)" % (round(100 * lo),
                                                        round(100 * hi)),
                      f["text"])
        self.assertNotIn("likely between", f["text"])
        self.assertEqual(ver.rule_range(None, 0.1), None)
        self.assertEqual(ver.rule_range(0.5, None), None)

    def test_a_finding_without_its_scatter_has_no_range_in_the_text(self):
        text = ver.finding_text({"h": 2, "dir": "neg", "kind": "worse",
                                 "change": 0.3, "ci": None, "range": None})
        self.assertEqual(text, "2nd harmonic, reverse: larger with the "
                         "correction on than off, +30 %")
        # a result stored without the field (written before this change)
        text = ver.finding_text({"h": 2, "dir": "neg", "kind": "worse",
                                 "change": 0.3, "ci": [-0.1, 0.9]})
        self.assertNotIn("-10 %", text)

    def test_not_reduced_keeps_the_95_percent_interval(self):
        s = self.summary({0: {20.: (1., 2.4), 40.: (1., 2.4)},
                          1: {20.: (1., 0.8), 40.: (1., 0.8)},
                          2: {20.: (1., 1.3), 40.: (1., 1.3)}})
        f = ver.harmonic_findings({"2": {"pos": s}})
        self.assertEqual(f[0]["kind"], "no gain")
        self.assertIn("likely between", f[0]["text"])

    def test_both_directions_named_together_have_a_range_above_zero(self):
        a = self.summary({k: {20.: (1., x), 40.: (1., x)}
                          for k, x in enumerate((1.5, 1.45, 1.55))})
        b = self.summary({k: {20.: (1., x), 40.: (1., x)}
                          for k, x in enumerate((1.3, 1.35, 1.25))})
        f = ver.harmonic_findings({"4": {"pos": a, "neg": b}})
        self.assertEqual((f[0]["dir"], f[0]["kind"]), ("both", "worse"))
        self.assertGreater(f[0]["range"][0], 0)
        self.assertIn("between +", f[0]["text"])

    def test_an_unchanged_harmonic_is_named_about_once_in_eleven(self):
        # three repeats, five speeds, nothing changes, 15 % scatter per
        # reading: what the help of the verification card says
        rng = np.random.default_rng(12)
        named, n = 0, 3000
        for _ in range(n):
            lv = {k: {v: (math.exp(0.15 * rng.standard_normal()),
                          math.exp(0.15 * rng.standard_normal()))
                      for v in (10., 20., 40., 80., 160.)} for k in range(3)}
            f = ver.harmonic_findings({"2": {"pos": self.summary(lv)}})
            named += any(x["kind"] == "worse" for x in f)
        # 0.44.0 (finding 40): "worse" also needs +10 % and an increase
        # above the noise, so pure scatter is named far less often than the
        # once in eleven of 0.41.0
        self.assertLess(named / float(n), 1 / 16.)


if __name__ == "__main__":
    unittest.main()
