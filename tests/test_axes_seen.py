"""Axes map: when a move counts as seen (0.41.0). Up to 0.40.3 a tenth of the
commanded speed was enough, and a sensor's noise alone, added up over the
move, reads more than that: a sensor that moved with X only, or not at all,
could be given a map.

The recordings are test signals: the moves of the axes map test (20 mm along
X and Y, 10 mm along Z at 8 mm/s, out and back, 0.6 s rests) with white
noise per axis as large as in the owner's one real recording (20261218-072517,
ADXL345: 162, 286 and 201 mm/s^2)."""
import unittest

import numpy as np

from motioncal.analysis import axesmap

NOISE = (162., 286., 201.)
RATE = 3155.
SEEDS = range(20)
TURNED = ((1, 1), (0, 1), (2, -1))       # chip x reads y, y reads x, z upside down


def recording(speed=60., accel=1500., rate=RATE, noise=1., seed=0, turn=None,
              moves_with="xyz", ring=0.):
    """moves_with: the printer axes that move the sensor. ring: this share of
    every push shows on the two other axes as a decaying 45 Hz oscillation."""
    a, moves, t0 = [], {}, 0.6
    plan = []
    for i, ax in enumerate("xyz"):
        dist, v = (10., 8.) if ax == "z" else (20., speed)
        ramp, dur = v / accel, dist / v + v / accel
        moves[ax] = (t0, t0 + dur, v, 1)
        for sign in (1., -1.):
            for edge, step in ((t0, sign), (t0 + ramp, -sign),
                               (t0 + dur - ramp, -sign), (t0 + dur, sign)):
                plan.append((i, edge, step * accel))
            t0 += dur + 0.6
    t = np.arange(int(t0 * rate)) / rate
    a = np.zeros((len(t), 3))
    for i, edge, step in plan:
        if "xyz"[i] not in moves_with:
            continue
        a[:, i] += step * np.clip((t - edge) * rate + 1., 0., 1.)
        if ring and i < 2:
            dt = np.maximum(t - edge, 0.)
            wave = step * ring * np.exp(-12. * dt) * np.sin(2 * np.pi * 45. * dt)
            for other in range(3):
                if other != i:
                    a[:, other] += wave
    a[:, 2] += 9806.65
    a += np.random.default_rng(seed).normal(0., 1., a.shape) * NOISE * np.array(noise)
    if turn:
        a = np.stack([s * a[:, i] for i, s in turn], axis=1)
    return 100. + t, a.astype(np.float32), {
        k: (100. + v[0], 100. + v[1], v[2], v[3]) for k, v in moves.items()}


def result(accel=1500., current="x,y,z", **kw):
    t, a, moves = recording(accel=accel, **kw)
    return axesmap.analyze(t, a, moves, accel, current)


class Unseen(unittest.TestCase):
    def no_map(self, r, result_, *words):
        self.assertEqual(r["result"], result_)
        self.assertIsNone(r["suggested"])
        self.assertNotIn("change_needed", r)
        for w in words:
            self.assertIn(w, r["reason"] + ". " + r["advice"])

    def test_a_sensor_that_moves_with_one_axis_only(self):
        # 0.40.3: 38 of 40 such recordings (X only) ended in "ok", 9 right
        for ax, other in (("x", "Y"), ("y", "X")):
            for seed in SEEDS:
                with self.subTest(moves_with=ax, seed=seed):
                    r = result(moves_with=ax, seed=seed)
                    self.no_map(r, "unable to determine",
                                "only the %s move was seen, not the %s move"
                                % (ax.upper(), other),
                                "moves with one axis only cannot give the map "
                                "for both", "one on the bed", "not checked")
                    self.assertEqual(r["seen"], [ax])
                    self.assertNotIn("too slow", r["advice"])

    def test_a_move_too_slow_to_read(self):
        # AXES_SPEED=10 AXES_ACCEL=200; 0.40.3: 7 of 40 "ok", 5 of them wrong
        for seed in SEEDS:
            with self.subTest(seed=seed):
                self.no_map(result(speed=10., accel=200., seed=seed),
                            "no motion seen", "The 10 mm/s move is too slow",
                            "AXES_SPEED, usually 60",
                            "AXES_ACCEL, now 200 mm/s², usually 1500")

    def test_slow_moves_never_give_a_wrong_map(self):
        right = {}
        for speed, accel in ((15., 200.), (20., 500.), (30., 500.), (40., 1500.)):
            for seed in SEEDS:
                r = result(speed=speed, accel=accel, seed=seed)
                if r["result"] == "ok":
                    self.assertEqual(r["suggested"], "x,y,z", (speed, seed))
                    right[speed] = right.get(speed, 0) + 1
                else:        # seen or not by chance: never blamed on the mount
                    self.assertIn("too slow", r["advice"], (speed, seed))
        self.assertEqual((right[30.], right[40.]), (20, 20))

    def test_moves_that_do_not_fit_gravity_give_no_map(self):
        """0.42.0. One of X and Y read the wrong way round: until 0.41.0 the
        map turned Z over to match and said nothing."""
        for turn, wrong in ((((0, 1), (1, -1), (2, 1)), "y"),
                            (((0, -1), (1, 1), (2, 1)), "x"),
                            (((1, 1), (0, 1), (2, 1)), "swapped")):
            with self.subTest(wrong=wrong):
                r = result(turn=turn, moves_with="xy")
                self.no_map(r, "unable to determine",
                            "do not fit the direction of gravity",
                            "mirror image", "motor directions")
                self.assertNotIn("too slow", r["advice"])
        r = result(turn=((0, 1), (1, -1), (2, 1)), moves_with="xy",
                   speed=40., accel=1000.)
        self.no_map(r, "unable to determine", "gravity", "too slow")
        # mounted another way round, but a real mounting: a map as before
        r = result(turn=TURNED, moves_with="xy")
        self.assertEqual((r["result"], r["found"]["z"]), ("ok", "-z"))

    def test_no_motion_at_all(self):
        # 0.40.3: 8 of 40 "ok" with a random map
        for seed in SEEDS:
            with self.subTest(seed=seed):
                r = result(moves_with="", seed=seed)
                self.no_map(r, "no motion seen",
                            "neither the X nor the Y move was seen",
                            "did not see the toolhead move",
                            "mounted on the part that moves", "right sensor",
                            "it counts as seen from 30")
                self.assertEqual(r["seen"], [])
                self.assertNotIn("too slow", r["advice"])
                self.assertNotIn("AXES_SPEED", r["advice"])

    def test_only_the_z_move_seen_is_no_motion(self):
        r = result(moves_with="z", noise=0.05)
        self.assertEqual(r["seen"], ["z"])
        self.no_map(r, "no motion seen", "did not see the toolhead move")

    def test_the_limit(self):
        r = result()
        self.assertEqual((r["seen_from"]["x"], r["seen_from"]["y"]), (30., 30.))
        # the noise of the axis the move reads on: 3 x what it adds up to
        r = result(noise=8.)
        want = 3. * axesmap.noise_speed(8. * 286., 20. / 60. + .04, 1. / RATE)
        self.assertAlmostEqual(r["seen_from"]["y"], want, delta=0.06 * want)

    def test_what_noise_adds_up_to(self):
        # against the readings of move_signature on noise alone
        rng = np.random.default_rng(1)
        for dur in (0.37, 1.25, 2.05):
            t = np.arange(int((dur + .7) * RATE)) / RATE
            reads = []
            for _ in range(60):
                s = axesmap.move_signature(t, rng.normal(0., 200., (len(t), 3)),
                                           .35, .35 + dur, 1e9)
                reads += [abs(v) for v in s]
            one = axesmap.noise_speed(200., dur, 1. / RATE)
            self.assertTrue(0.6 < np.median(reads) / one < 1.3, (dur, one))
            self.assertLess(np.mean(np.array(reads) > 3. * one), 0.03)


class Seen(unittest.TestCase):
    def all_right(self, **kw):
        for seed in SEEDS:
            for turn, want in ((None, "x,y,z"), (TURNED, "y,x,-z")):
                with self.subTest(seed=seed, turned=bool(turn), **kw):
                    r = result(seed=seed, turn=turn, **kw)
                    self.assertEqual((r["result"], r["suggested"]), ("ok", want))
                    self.assertEqual(r["change_needed"], bool(turn))
                    self.assertEqual(r["computed"], ["z"])      # gravity
                    self.assertNotIn("advice", r)

    def test_the_usual_test(self):
        self.all_right()

    def test_three_times_the_noise(self):
        self.all_right(noise=3.)

    def test_a_low_rate_sensor(self):
        self.all_right(rate=400.)

    def test_a_toolhead_that_rings_on_the_other_axes(self):
        self.all_right(ring=0.5)

    def test_eight_times_the_noise(self):
        # 0.40.3 gave a map from this, 4 of 40 wrong; now none, and the way out
        for seed in SEEDS:
            r = result(noise=8., seed=seed)
            if r["result"] == "ok":
                self.assertEqual(r["suggested"], "x,y,z", seed)
            else:
                self.assertIn("The 60 mm/s move is too slow", r["advice"])
                self.assertNotIn("usually", r["advice"])
            r = result(noise=8., seed=seed, speed=200., accel=4000.)
            self.assertEqual((r["result"], r["suggested"]), ("ok", "x,y,z"), seed)

    def test_noise_in_the_z_move_does_not_spoil_the_map(self):
        # 0.40.3: the Z move's reading, noise up to its cap of 12 mm/s, was
        # taken over gravity when X and Y read 60 or less (12 against 12)
        for seed in SEEDS:
            r = result(noise=(1.4, 0.8, 1.1), seed=seed)
            self.assertEqual((r["result"], r["suggested"]), ("ok", "x,y,z"), seed)
            self.assertNotIn("z", r["seen"])

    def test_the_real_recordings_figures(self):
        # derived from 20261218-072517 (readings in mm/s, noise and gravity
        # as measured; axes_map of that printer: -x, -z, -y)
        reads = {"x": (72.77, -4.38, 7.11), "y": (14.03, 70.05, 3.18),
                 "z": (12.0, 3.92, 4.39)}
        gravity = np.array([18.3, 913.8, 9754.2])
        t, a, moves = recording()
        a = np.random.default_rng(4).normal(0., 1., a.shape) * (161.9, 286.5, 200.5)
        a = a - a.mean(axis=0) + gravity
        for ax, (t0, t1, _, _) in moves.items():
            half = (t1 - t0) / 2.
            push = np.where((t >= t0) & (t < t0 + half), 1.,
                            np.where((t >= t0 + half) & (t < t1), -1., 0.))
            a += np.outer(push, np.array(reads[ax]) / half)
        r = axesmap.analyze(t, a, moves, 1500., "-x, -z, -y")
        self.assertEqual((r["result"], r["suggested"]), ("ok", "-x,-z,-y"))
        self.assertFalse(r["change_needed"])
        self.assertEqual(r["computed"], ["z"])


class MirroredMap(unittest.TestCase):
    """0.42.0: the readings come through the configured axes_map. One that is
    a mirror image must not make a right reading look wrong."""
    def test_the_map_that_puts_it_right_is_given(self):
        for cur in ("x,y,z", "x,y,-z", "-x,y,z", "x, -y, z", "y,x,z"):
            t, a, moves = recording()
            rng = np.random.default_rng(3)
            a = np.zeros_like(a) + (0., 0., 9806.65)
            for i, ax in enumerate("xy"):
                t0, t1 = moves[ax][:2]
                push = np.where((t >= t0) & (t < (t0 + t1) / 2.), 1., 0.) \
                    - np.where((t >= (t0 + t1) / 2.) & (t < t1), 1., 0.)
                a[:, i] += push * 200. / (t1 - t0)
            a = a + rng.normal(0., 40., a.shape)
            seen = np.stack([(-1. if s.strip()[0] == "-" else 1.)
                             * a[:, "xyz".index(s.strip()[-1])]
                             for s in cur.split(",")], axis=1)
            r = axesmap.analyze(t, seen, moves, 1500., cur)
            self.assertEqual((r["result"], r["suggested"]), ("ok", "x,y,z"),
                             (cur, r.get("reason")))


class Shown(unittest.TestCase):
    """The console line and the report."""
    def lines(self, r):
        from motioncal import runs
        return [x for x in runs.summary_lines({}, {"axes": {"adxl345": r}})
                if x.startswith("Axes map")]

    def test_a_result_without_a_map_says_what_to_do(self):
        from motioncal import report_sections, runs
        r = runs.clean(result(moves_with=""))
        self.assertIn("Axes map (adxl345): no motion seen: neither the X nor "
                      "the Y move was seen. The sensor did not see the "
                      "toolhead move.", self.lines(r)[0])
        html = report_sections.sec_axes({"axes": {"adxl345": r}})
        self.assertIn("no motion seen (neither the X nor the Y move was "
                      "seen). The sensor did not see", html)
        self.assertNotIn("None", html)

    def test_old_results_read_as_before(self):
        from motioncal import report_sections
        r = {"result": "unable to determine", "suggested": None,
             "reason": "two printer axes read on the same measured axis",
             "noise_verdict": "Fine"}
        self.assertEqual(self.lines(r),
                         ["Axes map (adxl345): unable to determine"])
        self.assertIn("unable to determine two printer axes read on the same "
                      "measured axis</p>",
                      report_sections.sec_axes({"axes": {"adxl345": r}}))


if __name__ == "__main__":
    unittest.main()
