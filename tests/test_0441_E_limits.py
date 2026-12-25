"""0.44.1 (helper E, audit S1 #3, #4, #2): the speed and acceleration limits
test keeps the worst case drift of a block of strokes inside the travel;
TUNE_DRIVER writes the chopper fields in an order that keeps HSTRT+HEND
within its limit in between; EXCITE puts G-code's position right.

The fake printer here loses whole strokes (the carriage stays where it was
while the motors are commanded on), the worst a stall can do.

This file may be distributed under the terms of the GNU GPLv3 license."""
import itertools
import math
import os
import random
import sys
import types
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import exp_tests as et                    # noqa: E402

SD = 0.0125                     # mm per step
AXES = {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.},
        "z": {"min": 0., "max": 250.}}
CART = ((1., 0.), (0., 1.))
COREXY = ((1., 1.), (1., -1.))


class Stepper:
    def __init__(self, th, i, name):
        self.th, self.i, self.name = th, i, name

    def get_name(self): return self.name
    def get_mcu_position(self): return int(round(self.th.mcu[self.i]))
    def get_step_dist(self): return SD

    def calc_position_from_coord(self, c):
        r = self.th.M[self.i]
        return r[0] * c[0] + r[1] * c[1]


class Kin:
    def __init__(self, th):
        self.steppers = [Stepper(th, 0, "stepper_x"), Stepper(th, 1, "stepper_y")]

    def get_steppers(self): return self.steppers


class Toolhead:
    """Commanded position, the motors' real positions and the step counts,
    for Cartesian or CoreXY (M: motor mm per toolhead mm). lose(n, motor,
    frm, to) gives the share of its motion a motor loses on stroke n
    (0: none, 1: the whole stroke)."""

    def __init__(self, at, lose, M):
        self.M = [list(r) for r in M]
        self.pos = list(at) + [0.]
        self.mot = [self._m(at, 0), self._m(at, 1)]
        self.mcu = [self.mot[0] / SD, self.mot[1] / SD]
        self.lose = lose
        self.lo = list(at[:2])
        self.hi = list(at[:2])
        self.strokes = 0
        self.kin = Kin(self)

    def _m(self, p, i):
        return self.M[i][0] * p[0] + self.M[i][1] * p[1]

    def real(self):
        (a, b), (c, d) = self.M
        det = a * d - b * c
        m0, m1 = self.mot
        return [(d * m0 - b * m1) / det, (a * m1 - c * m0) / det]

    def get_position(self): return list(self.pos)
    def get_kinematics(self): return self.kin
    def wait_moves(self): pass

    def _go(self, new, lose=None):
        for i in (0, 1):
            cmd = self._m(new, i) - self._m(self.pos, i)
            self.mcu[i] += cmd / SD
            f = lose(i) if lose else 0.
            self.mot[i] += cmd * (1. - f)
        r = self.real()
        for i in (0, 1):
            self.lo[i] = min(self.lo[i], r[i])
            self.hi[i] = max(self.hi[i], r[i])
        self.pos[:len(new)] = list(new)

    def move(self, new, speed):
        n, frm = self.strokes, list(self.pos[:2])
        self.strokes += 1
        self._go(new, lambda i: self.lose(n, i, frm, new[:2]))

    def manual_move(self, new, speed):
        new = [self.pos[i] if v is None else v for i, v in enumerate(new)]
        self._go(new)

    def home(self):
        # homing finds the true place: the step count follows the real move
        for i in (0, 1):
            self.mcu[i] += (0. - self.mot[i]) / SD
            self.mot[i] = 0.
        self.pos[0] = self.pos[1] = 0.


class ML:
    def __init__(self, lose, M=CART, at=(150., 150., 20.), axes=AXES):
        self.th = Toolhead(list(at), lose, M)
        self.info = {"axes": axes}
        self.travel_speed = 150.
        self.msgs = []
        self.web = types.SimpleNamespace(progress=lambda *a: None)
        self.gcode = types.SimpleNamespace(run_script_from_command=self._script)
        self.stops = 0

    def _script(self, s):
        if s.startswith("G28"):
            self.th.home()

    def _toolhead(self): return self.th
    def _cfg_limits(self): return 300., 5000.
    def _set_limits(self, v, a): pass
    def _move(self, xyz, speed): self.th.manual_move(list(xyz), speed)
    def _msg(self, gcmd, m): self.msgs.append(m)
    def _stop_point(self): self.stops += 1


class G:
    def __init__(self, **p):
        self.p = dict((k, str(v)) for k, v in p.items())

    def get(self, k, default=None): return self.p.get(k, default)

    def get_int(self, k, default=None, **kw):
        return int(self.p[k]) if k in self.p else default

    def get_float(self, k, default=None, **kw):
        return float(self.p[k]) if k in self.p else default


def run(lose, M=CART, at=(150., 150., 20.), axes=AXES, **p):
    ml = ML(lose, M, at, axes)
    p.setdefault("SPEEDS", "300")
    meta = {}
    et.limits(ml, G(**p), "/x", list(at), meta)
    return ml, meta["limits"]


def inside(test, ml, axes=AXES):
    for i, a in enumerate("xy"):
        test.assertGreaterEqual(ml.th.lo[i], axes[a]["min"] + et.DRIFT_MARGIN - 1e-6,
                                (a, ml.th.lo))
        test.assertLessEqual(ml.th.hi[i], axes[a]["max"] - et.DRIFT_MARGIN + 1e-6,
                             (a, ml.th.hi))


def one_way(sign):
    """Every motor loses every stroke whose X (or, along Y, Y) goes the
    `sign` way."""
    def lose(n, i, frm, to):
        dx, dy = to[0] - frm[0], to[1] - frm[1]
        d = dx if abs(dx) > 1e-9 else dy
        return 1. if d * sign > 0 else 0.
    return lose


def corexy_a_out_b_back(n, i, frm, to):
    """The reviewer's pattern: motor A loses on the way out (toward +X or
    +Y), motor B on the way back: on an X stroke both push Y down."""
    dx, dy = to[0] - frm[0], to[1] - frm[1]
    out = (dx if abs(dx) > 1e-9 else dy) > 0
    return 1. if (i == 0) == out else 0.


def corexy_a_only(n, i, frm, to):
    dx, dy = to[0] - frm[0], to[1] - frm[1]
    out = (dx if abs(dx) > 1e-9 else dy) > 0
    return 1. if i == 0 and out else 0.


class Reach(unittest.TestCase):
    def grads(self, M):
        return {"stepper_x": (M[0][0], M[0][1], 0.), "stepper_y": (M[1][0], M[1][1], 0.),
                "stepper_z": (0., 0., 1.)}

    def test_cartesian(self):
        lo, hi = et.stroke_reach(self.grads(CART), (1., 0.), 60.)
        self.assertEqual([round(v, 6) for v in lo], [0., 0., 0.])
        self.assertEqual([round(v, 6) for v in hi], [60., 0., 0.])

    def test_corexy_x_stroke_goes_sideways(self):
        lo, hi = et.stroke_reach(self.grads(COREXY), (1., 0.), 60.)
        self.assertEqual([round(v, 6) for v in lo], [0., -30., 0.])
        self.assertEqual([round(v, 6) for v in hi], [60., 30., 0.])
        # a diagonal turns one motor only: nothing sideways
        r = math.sqrt(.5)
        lo, hi = et.stroke_reach(self.grads(COREXY), (r, r), 60.)
        self.assertAlmostEqual(lo[1], 0.)
        self.assertAlmostEqual(hi[0], 60. * r)

    def test_corexz_reaches_z(self):
        g = {"stepper_x": (1., 0., 1.), "stepper_z": (1., 0., -1.),
             "stepper_y": (0., 1., 0.)}
        lo, hi = et.stroke_reach(g, (1., 0.), 60.)
        self.assertAlmostEqual(lo[2], -30.)
        self.assertAlmostEqual(hi[2], 30.)

    def test_reach_against_every_pattern_by_simulation(self):
        L = 60.
        for M in (CART, COREXY):
            g = self.grads(M)
            for d in ((1., 0.), (0., 1.), (math.sqrt(.5), math.sqrt(.5)),
                      (math.sqrt(.5), -math.sqrt(.5))):
                lo, hi = et.stroke_reach(g, d, L)
                for fa in (0., 0.3, 1.):
                    for fb in (0., 0.6, 1.):
                        th = Toolhead([0., 0., 0.], lambda n, i, a, b: (fa, fb)[i], M)
                        th.move([d[0] * L, d[1] * L, 0., 0.], 100.)
                        r = th.real()
                        for j in (0, 1):
                            self.assertGreaterEqual(r[j], lo[j] - 1e-9)
                            self.assertLessEqual(r[j], hi[j] + 1e-9)


class Blocks(unittest.TestCase):
    def blocks(self, M, d, at=(150., 150., 20.), L=60., n=21, axes=AXES):
        g = {"stepper_x": (M[0][0], M[0][1], 0.), "stepper_y": (M[1][0], M[1][1], 0.)}
        p0 = [at[0] - d[0] * L / 2, at[1] - d[1] * L / 2, at[2]]
        p1 = [at[0] + d[0] * L / 2, at[1] + d[1] * L / 2, at[2]]
        return et.stroke_blocks(n, p0, p1, et.stroke_reach(g, d, L),
                                et.drift_box(axes))

    def test_cartesian_300(self):
        r = math.sqrt(.5)
        self.assertEqual(self.blocks(CART, (1., 0.)), [3] * 7)
        self.assertEqual(self.blocks(CART, (r, r)), [5, 5, 5, 5, 1])

    def test_corexy_300(self):
        r = math.sqrt(.5)
        # X: 145 mm to the Y ends, 30 mm sideways per stroke: 3 strokes
        self.assertEqual(self.blocks(COREXY, (1., 0.)), [3] * 7)
        self.assertEqual(self.blocks(COREXY, (r, r)), [5, 5, 5, 5, 1])
        # off centre in Y (the reviewer's Y=70): sideways decides
        b = self.blocks(COREXY, (1., 0.), at=(175., 70., 20.),
                        axes={"x": {"min": 0., "max": 350.}, "y": {"min": 0., "max": 350.}})
        # 65 mm to Y min, 30 mm sideways per stroke: two strokes at most
        # (odd blocks where the strokes allow it)
        self.assertEqual(b, [1] * 19 + [2])

    def test_always_adds_up(self):
        for M in (CART, COREXY):
            for n in (3, 21, 201):
                b = self.blocks(M, (1., 0.), n=n)
                self.assertEqual(sum(b), n)
                self.assertTrue(all(k >= 1 for k in b))

    def test_one_stroke_that_does_not_fit_is_refused(self):
        self.assertIsNone(self.blocks(COREXY, (1., 0.), at=(150., 30., 20.)))


class LimitsTest(unittest.TestCase):
    def test_nothing_lost_runs_as_before(self):
        ml, res = run(lambda *a: 0., STROKES=21)
        self.assertTrue(all(not s["lost"] for s in res["stages"]))
        self.assertEqual(res["blocks"]["X"], [3] * 7)
        self.assertEqual(res["stages"][0]["dirs"][0]["checks"], 7)
        inside(self, ml)

    def test_strokes_lost_one_way_stay_inside_the_travel(self):
        for M in (CART, COREXY):
            for sign in (1, -1):
                ml, res = run(one_way(sign), M, STROKES=21)
                inside(self, ml)
                self.assertTrue(res["stages"][0]["lost"])
                self.assertEqual(res["stages"][0]["dirs"][-1]["checks"], 1)

    def test_long_strokes_and_many_of_them(self):
        for M in (CART, COREXY):
            for sign in (1, -1):
                ml, res = run(one_way(sign), M, STROKES=201, LENGTH=100)
                inside(self, ml)

    def test_the_reviewers_corexy_cases(self):
        # R1/limits_perp.py: printers and test points where one motor (or
        # one on the way out, the other on the way back) loses whole strokes
        for xt, yt, cy, L in ((300, 300, 150, 60), (300, 300, 70, 60),
                              (350, 350, 70, 60), (300, 300, 80, 80),
                              (500, 300, 90, 100), (600, 400, 140, 200),
                              (300, 300, 100, 120), (300, 300, 70, 40),
                              (400, 300, 150, 60), (600, 300, 150, 60),
                              (1000, 500, 250, 60), (500, 250, 125, 40)):
            axes = {"x": {"min": 0., "max": float(xt)}, "y": {"min": 0., "max": float(yt)},
                    "z": {"min": 0., "max": 250.}}
            at = (xt / 2., float(cy), 20.)
            for lose in (corexy_a_only, corexy_a_out_b_back):
                try:
                    ml, res = run(lose, COREXY, at, axes, STROKES=21, LENGTH=L,
                                  TOLERANCE=1.0)
                except et.ExpError as e:
                    self.assertTrue("room" in str(e) or "closer than" in str(e), e)
                    continue
                inside(self, ml, axes)

    def test_random_losses_on_both_kinds(self):
        rng = random.Random(4)
        for M in (CART, COREXY):
            for seed in range(20):
                rng.seed(seed)
                ml, res = run(lambda n, i, a, b: rng.choice((0., 0., 0.5, 1.)), M,
                              STROKES=41, TOLERANCE=1.0)
                inside(self, ml)

    def test_a_stop_waits_at_most_one_block(self):
        ml, res = run(lambda *a: 0., STROKES=21)
        per_stage = 1 + 4 + sum(len(b) - 1 for b in res["blocks"].values())
        self.assertEqual(ml.stops, per_stage * len(res["stages"]))

    def test_kinematics_that_cannot_be_read_refuse_before_moving(self):
        ml = ML(lambda *a: 0.)
        ml.th.kin.steppers = [object()]
        with self.assertRaises(et.ExpError) as c:
            et.limits(ml, G(SPEEDS="300"), "/x", [150., 150., 20.], {})
        self.assertIn("kinematics", str(c.exception))
        self.assertEqual(ml.th.strokes, 0)


class WriteOrder(unittest.TestCase):
    def test_the_sum_never_passes_both_ends(self):
        vals = range(0, 16)
        for h0, e0, h1, e1 in itertools.product(range(8), vals, range(8), vals):
            now = {"toff": 3, "hstrt": h0, "hend": e0}
            want = {"toff": 4, "hstrt": h1, "hend": e1}
            order = et.write_order(now, want)
            self.assertEqual(sorted(order), ["hend", "hstrt", "toff"])
            cur = dict(now)
            top = max(h0 + e0, h1 + e1)
            for f in order:
                cur[f] = want[f]
                self.assertLessEqual(cur["hstrt"] + cur["hend"], top)

    def test_the_audit_example(self):
        # hstrt 0 / hend 15 (autotune) to 6:1: hend goes down first
        self.assertEqual(et.write_order({"toff": 3, "hstrt": 0, "hend": 15},
                                        {"toff": 3, "hstrt": 6, "hend": 1}),
                         ["toff", "hend", "hstrt"])


class Excite(unittest.TestCase):
    def test_gcode_position_is_put_right(self):
        src = open(os.path.join(HERE, "..", "motioncal", "exp_tests.py")).read()
        body = src[src.index("def excite("):]
        body = body[:body.index("\ndef ", 10)] if "\ndef " in body[10:] else body
        self.assertIn("reset_last_position()", body)


if __name__ == "__main__":
    unittest.main()
