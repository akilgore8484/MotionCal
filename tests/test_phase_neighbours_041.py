"""0.41.0: a newly admitted point between two good neighbours gives way to the
value filled in from them (development notes 0.41.0, PHASE3).

For a harmonic stored per speed: a point that only the rules of 0.41.0 let in
(the scatter rule, or a second set of strokes), between two speeds whose
points 0.40.3 would have accepted, is left out of the table, which then runs
across it as 0.40.3's did. It is used where 0.40.3 had nothing to fill in with.
"""
import cmath
import copy
import json
import math
import os
import re
import unittest

import test_phase_coolstep as rig
import test_phase_runs_041 as runs041
from motioncal.phase import calibrate as cal
from motioncal.phase import report
from motioncal.phase import tables

HERE = os.path.dirname(os.path.abspath(__file__))
SAID = "measured, but the value filled in from the neighbouring speeds was kept"


def pt(v, status, c=None, new=None, h=2, um=1.0, own=None):
    """One speed's Point.summary() row. new: None = as 0.40.3 stored it."""
    row = {"status": status, "freq": h * v / 0.8, "response": [2e4, 30.]}
    if status not in cal.WEAK:
        row.update(before_um=um, after_um=um)
    if c is not None:
        row.update(c=cal.to_table(c), after_um=0.1 * um)
    if new is not None:
        row["old_gates"] = not new
    if own is not None:
        row["own_vec_um"], row["after_um"] = [own.real, own.imag], abs(own)
    return {"speed": float(v), "dir": "pos", "harmonics": {str(h): row}}


def at(series, v):
    p = tables.MotorProfile("m", [2], 0.8, {"pos": {2: series}, "neg": {}})
    return p.value("pos", 2, v)


A, B, N, M = 0.02 + 0.01j, 0.03 - 0.01j, 0.05 + 0.04j, -0.02 + 0.03j


class TheRealCalibrations(unittest.TestCase):
    """Five replayed motor runs. In the range 0.40.3 accepted, the table is the
    one 0.40.3's own code built from 0.40.3's own points."""
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "data", "phase_neighbours_20261219.json")) as f:
            cls.fx = json.load(f)

    def points(self, m):
        out = {}
        for d in tables.DIRS:
            out[d] = []
            for i, v in enumerate(m["speeds"][d]):
                hs = {}
                for h, rows in m["points"][d].items():
                    r = rows[i]
                    x = {"status": self.fx["status"][r[0]],
                         "freq": int(h) * v / m["period_mm"],
                         "response": [2e4, 0.]}
                    if r[0] == 0:
                        x.update(c=r[1:3], old_gates=not r[3],
                                 before_um=1., after_um=.1)
                    hs[h] = x
                out[d].append({"speed": v, "dir": d, "harmonics": hs})
        return out

    def test_the_table_is_0403s_wherever_0403_could_fill_in(self):
        compared = left = used = 0
        for name, m in self.fx["motors"].items():
            pts = self.points(m)
            old = tables.MotorProfile("m", [1, 2, 4], m["period_mm"], m["table_0403"])
            new = cal.build_profile("m", m["period_mm"], [1, 2, 4], pts)
            new.validate()
            for d in tables.DIRS:
                for h in (2, 4):
                    rows = [(v, r) for v, r in zip(m["speeds"][d], m["points"][d][str(h)]) if r[0] == 0]
                    good = [v for v, r in rows if not r[3]]
                    skip = cal.left_out(pts[d], h)
                    left += len(skip)
                    used += sum(1 for v, r in rows if r[3] and v not in skip)
                    lo, hi = min(good), max(good)
                    for k in range(201):
                        v = lo + (hi - lo) * k / 200.
                        a, b = old.value(d, h, v), new.value(d, h, v)
                        self.assertLess(math.dist(a, b), 1e-9, (name, d, h, v))
                        compared += 1
                    # and the new points outside that range are in the table
                    for v, r in rows:
                        if r[3] and not lo < v < hi:
                            self.assertLess(math.dist(new.value(d, h, v), r[1:3]), 1e-12)
            # nothing here changes when the choice is written into the rows,
            # and none of it touches the harmonic stored as one value
            kept = cal.keep_neighbours(pts, [1, 2, 4])
            self.assertEqual(sorted({x["h"] for x in kept} - {2, 4}), [])
            again = cal.build_profile("m", m["period_mm"], [1, 2, 4], pts)
            self.assertEqual(again.to_dict()["series"], new.to_dict()["series"])
        self.assertEqual(compared, 5 * 2 * 2 * 201)
        self.assertEqual((left, used), (17, 18))

    def test_the_kalico_point_is_used(self):
        # 4th harmonic, 8 mm/s, + direction: the slowest speed, so there is
        # nothing to fill in from
        m = self.fx["motors"]["20261219-092330 stepper_x"]
        pts = self.points(m)
        self.assertEqual(m["speeds"]["pos"][0], 8.0)
        self.assertEqual(m["points"]["pos"]["4"][0][3], 1)
        self.assertNotIn(8.0, cal.left_out(pts["pos"], 4))
        s = cal.build_series(pts["pos"], 4)
        self.assertEqual(s[0][0], 8.0)
        self.assertAlmostEqual(1e3 * math.hypot(*s[0][1:]), 51.1, delta=0.1)


class WhichPointsAreLeftOut(unittest.TestCase):
    def test_between_two_good_points(self):
        pts = [pt(10, "accepted", A, False), pt(20, "accepted", N, True),
               pt(30, "accepted", B, False)]
        self.assertEqual(cal.left_out(pts, 2), {20.})
        self.assertEqual(cal.build_series(pts, 2),
                         cal.build_series([pts[0], pts[2]], 2))
        self.assertAlmostEqual(math.dist(
            at(cal.build_series(pts, 2), 20.), cal.to_table((A + B) / 2)), 0.)

    def test_several_in_a_row_and_a_rejected_one_among_them(self):
        pts = [pt(10, "accepted", A, False), pt(20, "accepted", N, True),
               pt(30, "accepted", M, True), pt(40, "inconsistent probes"),
               pt(50, "accepted", N, True), pt(60, "accepted", B, False)]
        self.assertEqual(cal.left_out(pts, 2), {20., 30., 50.})
        self.assertEqual([p[0] for p in cal.build_series(pts, 2)], [10., 60.])

    def test_beyond_the_last_good_point_every_new_one_is_used(self):
        pts = [pt(10, "accepted", A, False), pt(20, "accepted", N, True),
               pt(30, "accepted", B, False), pt(40, "accepted", N, True),
               pt(50, "accepted", M, True), pt(60, "weak probe response")]
        self.assertEqual(cal.left_out(pts, 2), {20.})
        s = cal.build_series(pts, 2)
        self.assertEqual([p[0] for p in s], [10., 30., 40., 50., 60.])
        # the taper starts at the highest point that is used
        self.assertEqual(s[-1], [60., 0., 0.])

    def test_below_the_first_good_point_every_new_one_is_used(self):
        pts = [pt(5, "inconsistent probes"), pt(10, "accepted", N, True),
               pt(20, "accepted", M, True), pt(30, "accepted", A, False)]
        self.assertEqual(cal.left_out(pts, 2), set())
        s = cal.build_series(pts, 2)
        # ramped in from the failed speed below, as for any other point
        self.assertEqual([p[0] for p in s], [5., 10., 20., 30.])
        self.assertEqual(s[0][1:], [0., 0.])
        pts[0] = pt(5, "below noise")
        self.assertEqual(cal.build_series(pts, 2)[0][0], 10.)

    def test_one_good_point_or_none(self):
        pts = [pt(10, "accepted", N, True), pt(20, "accepted", A, False),
               pt(30, "accepted", M, True)]
        self.assertEqual(cal.left_out(pts, 2), set())
        pts = [pt(v, "accepted", N, True) for v in (10, 20, 30)]
        self.assertEqual(cal.left_out(pts, 2), set())
        self.assertEqual(len(cal.build_series(pts, 2)), 3)
        self.assertEqual(cal.left_out([], 2), set())

    def test_the_harmonic_with_one_value_uses_every_point(self):
        pts = [pt(v, "accepted", c, new, h=1) for v, c, new in (
            (10, A, False), (20, N, True), (30, B, False))]
        self.assertEqual(cal.left_out(pts, 1), set())
        self.assertEqual(cal.constant_value(pts, 1)[1], 3)
        self.assertEqual(cal.keep_neighbours({"pos": pts, "neg": []}, [1]), [])

    def test_what_counts_as_new_without_the_field(self):
        # a result from before 0.41.0: no field at all, nothing is new
        old = [pt(10, "accepted", A), pt(20, "accepted", N), pt(30, "accepted", B)]
        self.assertEqual(cal.left_out(old, 2), set())
        self.assertEqual(len(cal.build_series(old, 2)), 3)
        for key, val in (("admitted_by", "scatter"), ("remeasured", True)):
            pts = copy.deepcopy(old)
            pts[1]["harmonics"]["2"][key] = val
            self.assertEqual(cal.left_out(pts, 2), {20.}, key)
        pts = copy.deepcopy(old)
        pts[1]["harmonics"]["2"]["admitted_by"] = "limits"
        self.assertEqual(cal.left_out(pts, 2), set())

    def test_the_interval_check_sees_the_table_as_built(self):
        pts = [pt(10, "accepted", A, False), pt(20, "accepted", N, True),
               pt(30, "accepted", B, False)]
        want = cal.interval_checks([pts[0], pts[2]], 2)
        self.assertEqual(cal.interval_checks(pts, 2), want)
        self.assertEqual([(i["from"], i["to"]) for i in want], [(10., 30.)])
        cal.keep_neighbours({"pos": pts, "neg": []}, [2])
        self.assertEqual(cal.interval_checks(pts, 2), want)


class TheRowsSaySo(unittest.TestCase):
    def rows(self):
        own = 0.10 - 0.05j
        return [pt(10, "accepted", A, False), pt(20, "accepted", N, True, own=own),
                pt(30, "accepted", B, False)], own

    def test_the_fields(self):
        pts, own = self.rows()
        got = cal.keep_neighbours({"pos": pts, "neg": []}, [2])
        r = pts[1]["harmonics"]["2"]
        self.assertEqual(r["status"], cal.KEPT)
        self.assertEqual(r["c"], cal.to_table(N))           # its own, measured
        self.assertAlmostEqual(r["own_after_um"], abs(own))
        self.assertAlmostEqual(math.dist(r["table_c"], cal.to_table((A + B) / 2)), 0.)
        # what the filled-in value leaves: the reading with its own value,
        # moved along the response
        G = cal.um(2e4, 50.) * cmath.exp(1j * math.radians(30.))
        self.assertAlmostEqual(r["after_um"], abs(own + G * ((A + B) / 2 - N)))
        self.assertEqual(got, [{"speed": 20., "dir": "pos", "h": 2, "before_um": 1.0,
                                "own_after_um": r["own_after_um"],
                                "after_um": r["after_um"]}])
        # the figure for the run counts what the table leaves
        e = cal.expected_reduction(pts)["2"]
        self.assertAlmostEqual(e["after_um"], math.sqrt(
            (0.01 + r["after_um"] ** 2 + 0.01) / 3))
        json.dumps(pts)

    def test_doing_it_again_changes_nothing(self):
        pts, _ = self.rows()
        one = cal.keep_neighbours({"pos": pts, "neg": []}, [2])
        was = copy.deepcopy(pts)
        self.assertEqual(cal.keep_neighbours({"pos": pts, "neg": []}, [2]), one)
        self.assertEqual(pts, was)
        # and it is taken back when a neighbour is gone
        pts[2]["harmonics"]["2"]["status"] = "no improvement"
        self.assertEqual(cal.keep_neighbours({"pos": pts, "neg": []}, [2]), [])
        r = pts[1]["harmonics"]["2"]
        self.assertEqual(r["status"], "accepted")
        self.assertNotIn("table_c", r)
        self.assertAlmostEqual(r["after_um"], was[1]["harmonics"]["2"]["own_after_um"])

    def test_without_the_complex_reading_its_size_is_used(self):
        pts, own = self.rows()
        del pts[1]["harmonics"]["2"]["own_vec_um"]
        cal.keep_neighbours({"pos": pts, "neg": []}, [2])
        r = pts[1]["harmonics"]["2"]
        self.assertAlmostEqual(r["after_um"], math.hypot(
            abs(own), cal.um(2e4, 50.) * abs((A + B) / 2 - N)))

    def test_rebuild_gives_the_same_table_marked_or_not(self):
        pts, _ = self.rows()
        res = {"period_mm": 0.8, "harmonics": [2], "points": {"pos": pts, "neg": []}}
        first = cal.build_profile("m", 0.8, [2], res["points"],
                                  source="MotionCal calibration x")
        a = cal.rebuild(first, res)
        cal.keep_neighbours(res["points"], [2])
        b = cal.rebuild(first, json.loads(json.dumps(res)))
        want = {"2": [[10.] + cal.to_table(A), [30.] + cal.to_table(B)]}
        for p in (first, a, b):
            self.assertEqual(p.to_dict()["series"]["pos"], want)
        # MotionCal 0.40.3 reads only "accepted": it builds the same table
        only = [p for p in pts if p["harmonics"]["2"]["status"] == "accepted"]
        self.assertEqual([p["speed"] for p in only], [10., 30.])


W = cmath.exp(2j * math.pi / 3)
SET = [0j, .01, .01 * W, .01 * W * W]


class WhatAPointRemembers(unittest.TestCase):
    """old_gates: whether the first four strokes alone pass 0.40.3's gates."""
    def drive(self, zs, scatter, noise=0.5, left=0.2):
        """zs: the strokes in turn (each {h: a}); then every pass with a
        correction reads `left` x 30."""
        hs = sorted(zs[0])
        p, n = cal.Point(40., "pos", hs, 0.8), 0
        while True:
            c = p.next_correction()
            if c is None:
                return p.summary()["harmonics"]
            sets = 8 if p.stage == "remeasure" else 4
            p.add(c, {h: ((zs[n][h] if n < sets and n < len(zs)
                           else left * 30. * 1j), noise, scatter) for h in hs})
            n += 1
            self.assertLessEqual(n, 11)

    def strokes(self, h, d=30000., G=1e6, off=0.):
        """(large enough in um for the second set)"""
        probes = [p.get(h, 0j) for p in [{h: 0j}] + cal.probe_set([2, 4])]
        zs = [d + G * c for c in probes]
        zs[0] += off
        return zs

    def test_an_ordinary_point(self):
        r = self.drive([{2: z} for z in [30. + 1000. * c for c in SET]], 1.0)["2"]
        self.assertEqual((r["status"], r["old_gates"]), ("accepted", True))
        self.assertNotIn("own_vec_um", r)
        self.assertFalse(cal.new_point(r))

    def test_a_point_let_in_by_the_scatter_rule(self):
        zs = [30. + 1000. * c for c in SET]
        zs[0] += 12.
        r = self.drive([{2: z} for z in zs], 20.)["2"]
        self.assertEqual((r["status"], r["admitted_by"], r["old_gates"]),
                         ("accepted", "scatter", False))
        self.assertAlmostEqual(math.hypot(*r["own_vec_um"]), r["after_um"])
        self.assertTrue(cal.new_point(r))

    def test_after_a_second_set_the_first_four_decide(self):
        # H4 asks for the second set. H2 passed on the first four and stays
        # one of 0.40.3's points, though it is judged on all eight as well.
        good2 = self.strokes(2)
        bad4, good4 = self.strokes(4, off=9000.), self.strokes(4)
        zs = [{2: good2[k % 4], 4: (bad4 if k < 4 else good4)[k % 4]}
              for k in range(8)]
        r = self.drive(zs, 100., noise=100., left=100.)
        self.assertEqual((r["4"]["status"], r["4"]["remeasured"], r["4"]["old_gates"]),
                         ("accepted", True, False))
        self.assertEqual((r["2"]["status"], r["2"]["strokes"], r["2"]["old_gates"]),
                         ("accepted", 8, True))

    def test_a_point_let_in_by_strokes_another_harmonic_asked_for(self):
        # H2 is below the noise on the first four (0.40.3: no point) and above
        # it on all eight, without having asked for the second set itself
        weak = [250. + 1e6 * c for c in [p[2] for p in [{2: 0j}] + cal.probe_set([2, 4])]]
        more = [420. + 1e6 * c for c in [p[2] for p in [{2: 0j}] + cal.probe_set([2, 4])]]
        bad4, good4 = self.strokes(4, off=9000.), self.strokes(4)
        zs = [{2: (weak if k < 4 else more)[k % 4],
               4: (bad4 if k < 4 else good4)[k % 4]} for k in range(8)]
        r = self.drive(zs, 100., noise=100., left=1.)
        self.assertNotIn("remeasured", r["2"])
        self.assertEqual((r["2"]["status"], r["2"]["admitted_by"], r["2"]["old_gates"]),
                         ("accepted", "limits", False))
        self.assertTrue(cal.new_point(r["2"]))


class AWholeCalibration(runs041.Calibration):
    """Three speeds; at the middle one the first stroke of H4 (+) is odd, so
    that point is measured twice, passes, and gives way to its neighbours."""
    ODD_AT = 20.

    def lockin(self, geo, s, mcu, v, harmonics):
        n = sum(1 for p in self.passes if p[0] == v)
        out = {}
        for d in tables.DIRS:
            out[d] = {}
            for h in harmonics:
                a = self.d(h, v) + self.G[h] * self.applied(d, h)
                if v == self.ODD_AT and n == 1 and d == "pos" and h == 4:
                    a += 0.3j * self.d(h, v)
                out[d][h] = (a, abs(self.d(h, v)) / 50., abs(self.d(h, v)) / 30.)
        return out, {}

    def calibrate(self, **kw):
        gcmd = rig.Gcmd(SPEEDS="14,20,26")
        meta = {"run_id": "20270102-100000", "warnings": []}
        res = self.r.calibrate(gcmd, os.path.join(self.tmp, "run"), meta,
                               [150., 150., 20.])
        return res["stepper_x"], gcmd, self.r.ml.said

    def test_the_result_the_table_and_the_console(self):
        res, gcmd, said = self.calibrate()
        x = res["points"]["pos"][1]["harmonics"]["4"]
        self.assertEqual((x["status"], x["remeasured"], x["old_gates"]),
                         (cal.KEPT, True, False))
        self.assertEqual([(k["speed"], k["dir"], k["h"]) for k in res["kept_neighbours"]],
                         [(20., "pos", 4)])
        self.assertEqual([p[0] for p in res["profile"]["series"]["pos"]["4"]], [14., 26.])
        self.assertEqual([p[0] for p in res["profile"]["series"]["neg"]["4"]], [14., 20., 26.])
        self.assertEqual(res["remeasured"][0]["status"], cal.KEPT)
        self.assertEqual(res["extra_passes"], 4)            # it was measured
        # the estimate against the stand-in printer's own law
        c = cal.from_table(*x["table_c"])
        want = cal.um(abs(self.d(4, 20.) + self.G[4] * c), 4 * 20. / self.period)
        self.assertAlmostEqual(x["after_um"], want, delta=1e-6)
        self.assertIn("stepper_x: 1 point measured twice (4 extra passes), 0 of "
                      "them corrected, 1 left to the value filled in from the "
                      "neighbouring speeds", said)
        self.assertIn("stepper_x: 1 point " + SAID + ", because the points on "
                      "both sides are good: + H4 20 mm/s", said)
        with open(self.c.store.path("stepper_x")) as f:
            stored = json.load(f)
        self.assertEqual(sorted(stored), sorted(
            ["schema", "stepper", "harmonics", "period_mm", "gain",
             "fingerprint", "source", "created", "meta", "series"]))
        self.assertEqual(stored["series"], res["profile"]["series"])
        new = cal.rebuild(tables.MotorProfile.from_dict(stored), json.loads(json.dumps(res)))
        self.assertEqual(new.to_dict()["series"], stored["series"])

    def test_the_report(self):
        res, _, _ = self.calibrate()
        meta = {"run_id": "20270102-100000", "created": 1798884000.0,
                "version": "0.41.0", "warnings": [], "errors": []}
        html = report.render(meta, "calibration", {"stepper_x": res})
        text = re.sub(r"<[^>]+>", " ", re.sub(r"<(style|svg).*?</\1>", "", html, flags=re.S))
        text = " ".join(text.split())
        x = res["kept_neighbours"][0]
        self.assertIn("17 of 18 points accepted; at 1 more the value filled in "
                      "from the neighbouring speeds was kept", text)
        self.assertIn("Points where the filled-in value was kept", text)
        self.assertIn("20.0 forward (+) H4 %.2f %.2f %.2f" % (
            x["before_um"], x["own_after_um"], x["after_um"]), text)
        self.assertIn("(%s; its own left %.2f) (measured twice)" % (SAID, x["own_after_um"]), text)
        self.assertIn("passed, but the neighbours' filled-in value was kept",
                      text.replace("&#x27;", "'"))
        self.assertIn("worked out from the point's own readings", text.replace("&#x27;", "'"))
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)
        # a result without the new field has none of it
        old = copy.deepcopy(res)
        old.pop("kept_neighbours")
        old["points"]["pos"][1]["harmonics"]["4"]["status"] = "accepted"
        old["remeasured"], old["by_scatter"] = [], []
        self.assertNotIn("filled", report.render(meta, "calibration", {"stepper_x": old}))


# the stand-in's own tests are run where they are written
for _name in dir(runs041.Calibration):
    if _name.startswith("test_") and _name not in AWholeCalibration.__dict__:
        setattr(AWholeCalibration, _name, None)


if __name__ == "__main__":
    unittest.main()
