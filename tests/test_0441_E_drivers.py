"""0.44.1 (helper E, audit S2 S1/S2): chopper values Klipper or the
datasheet would refuse are refused before anything is written.

S1: on a TMC2660 in SpreadCycle Klipper refuses to start when the raw
    driver_HSTRT + driver_HEND is above 15 (klippy/extras/tmc2660.py), so
    nothing MotionCal proposes, tries or writes may go above it.
S2: TOFF 1 only with the blank time (TBL) the datasheet asks for, on the X/Y
    paths too (the extruder path already did this).

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import types
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from motioncal import drivercalc as dc, exp_tests, exp_extruder   # noqa: E402
import test_driver_report as TDR                                   # noqa: E402


def gcmd(**params):
    p = dict((k.upper(), str(v)) for k, v in params.items())

    def get(k, default=None):
        return p.get(k, default)

    def get_int(k, default=None, **kw):
        return int(p[k]) if k in p else default
    return types.SimpleNamespace(get=get, get_int=get_int)


class Rules(unittest.TestCase):
    def test_tmc2660_raw_sum(self):
        self.assertIsNone(dc.chopper_problem("tmc2660", 4, 2, 13))   # 15
        why = dc.chopper_problem("tmc2660", 4, 3, 13)                 # 16
        self.assertIn("Klipper refuses to start", why)
        self.assertIn("above 15", why)
        self.assertIn("refuses", dc.chopper_problem("tmc2660", 4, 3, 14))
        # constant off-time chopper: Klipper does not check the sum
        self.assertIsNone(dc.chopper_problem("tmc2660", 4, 3, 13, chm=1))
        # other drivers: the start hysteresis rule only
        self.assertIsNone(dc.chopper_problem("tmc2209", 4, 3, 14))    # eff 15
        self.assertIn("TMC limit", dc.chopper_problem("tmc2209", 4, 7, 13))

    def test_field_widths(self):
        for args in ((0, 3, 3), (16, 3, 3), (3, 8, 3), (3, -1, 3), (3, 3, 16)):
            self.assertTrue(dc.chopper_problem("tmc5160", *args), args)
        self.assertTrue(dc.chopper_problem("tmc5160", "x", 3, 3))

    def test_toff_1_needs_the_blank_time(self):
        for dtype in ("tmc2209", "tmc2208", "tmc5160", "tmc2240"):
            self.assertIn("toff 1 needs tbl 2",
                          dc.chopper_problem(dtype, 1, 3, 3, tbl=1), dtype)
            self.assertIsNone(dc.chopper_problem(dtype, 1, 3, 3, tbl=2))
            self.assertIsNone(dc.chopper_problem(dtype, 1, 3, 3))  # tbl unknown
        self.assertIsNone(dc.chopper_problem("tmc2660", 1, 3, 3, tbl=1))

    def test_what_motioncal_asks_for_on_a_tmc2660_stays_inside(self):
        lim = dc.hysteresis_limit("tmc2660")
        self.assertEqual(lim, 13)
        for want in range(-2, 20):
            hs, he = dc.split_hysteresis(min(want, lim), lim)
            self.assertLessEqual(hs + he, 15, want)
            self.assertIsNone(dc.chopper_problem("tmc2660", 4, hs, he))

    def test_finding_for_a_raw_sum_klipper_refuses(self):
        f, _ = dc.findings({"type": "tmc2660",
                            "fields": dict(toff=4, tbl=2, hstrt=3, hend=13, cs=20)})
        self.assertTrue(any("Klipper accepts" in x["title"] for x in f
                            if x["level"] == dc.WARN))
        f, _ = dc.findings({"type": "tmc2660",
                            "fields": dict(toff=4, tbl=2, hstrt=2, hend=13, cs=20)})
        self.assertFalse(any("Klipper accepts" in x["title"] for x in f))


class DriverTest(unittest.TestCase):
    CUR = {"toff": 3, "hstrt": 4, "hend": 1}

    def test_candidates_on_a_tmc2660(self):
        with self.assertRaises(exp_tests.ExpError) as c:
            exp_tests.tune_candidates(gcmd(candidates="3:5:12"), self.CUR,
                                      "tmc2660", 2, 0)
        self.assertIn("3:5:12", str(c.exception))
        self.assertIn("Klipper refuses to start", str(c.exception))
        out, cur = exp_tests.tune_candidates(gcmd(candidates="3:3:12"),
                                             self.CUR, "tmc2660", 2, 0)
        self.assertEqual(len(out), 2)
        # the default grid passes everywhere
        for dtype in ("tmc2660", "tmc2209", "tmc5160"):
            exp_tests.tune_candidates(gcmd(), self.CUR, dtype, 1, 0)

    def test_toff_1_with_a_short_blank_time(self):
        with self.assertRaises(exp_tests.ExpError) as c:
            exp_tests.tune_candidates(gcmd(candidates="1:3:3"), self.CUR,
                                      "tmc2209", 1, 0)
        self.assertIn("toff 1 needs tbl 2", str(c.exception))
        exp_tests.tune_candidates(gcmd(candidates="1:3:3"), self.CUR,
                                  "tmc2209", 2, 0)

    def test_old_callers_still_work(self):
        out, cur = exp_tests.tune_candidates(gcmd(candidates="3:5:2"), self.CUR)
        self.assertEqual(cur, self.CUR)


class Extruder(unittest.TestCase):
    def test_raw_sum_on_a_tmc2660_extruder(self):
        ok, why = exp_extruder.chop_ok(
            "tmc2660", {"toff": 4, "tbl": 2, "hstrt": 3, "hend": 13}, None)
        self.assertFalse(ok)
        self.assertIn("above 15", why)
        ok, why = exp_extruder.chop_ok(
            "tmc2660", {"toff": 4, "tbl": 2, "hstrt": 2, "hend": 13}, None)
        self.assertTrue(ok, why)


class CurrentWriteOrder(unittest.TestCase):
    """The current never goes above both the one before and the one asked
    for while the fields are written one by one."""

    @staticmethod
    def level(f):
        # a stand-in for the current: irun scaled by vsense and globalscaler
        gs = f.get("globalscaler", 256) or 256
        return (f.get("irun", 0) + 1) * (0.55 if f.get("vsense") else 1.0) * gs

    def walk(self, have, target):
        cur = dict(have)
        top = max(self.level(have), self.level(target))
        for f in exp_extruder.current_write_order(have, target):
            cur[f] = target[f]
            self.assertLessEqual(self.level(cur), top + 1e-9, (f, cur))
        self.assertEqual(cur, dict(have, **target))

    def test_lower_current_with_vsense_off(self):
        # vsense 1 -> 0 raises the scale, irun 31 -> 16 lowers it: irun first
        have, target = {"vsense": 1, "irun": 31, "ihold": 31}, \
            {"vsense": 0, "irun": 16, "ihold": 16}
        order = exp_extruder.current_write_order(have, target)
        self.assertLess(order.index("irun"), order.index("vsense"))
        self.walk(have, target)

    def test_every_combination(self):
        for v0 in (0, 1):
            for v1 in (0, 1):
                for i0 in (5, 20, 31):
                    for i1 in (5, 20, 31):
                        for g0, g1 in ((0, 128), (128, 0), (200, 200)):
                            self.walk({"vsense": v0, "irun": i0, "globalscaler": g0},
                                      {"vsense": v1, "irun": i1, "globalscaler": g1})


class ExtruderChopOrder(unittest.TestCase):
    """0.44.1 (review R2-6): no mix on the way breaks HSTRT+HEND or TOFF 1's
    blank time, where neither end does."""

    def test_every_pair_of_states(self):
        import itertools
        states = [dict(toff=t, tbl=b, hstrt=h, hend=e, intpol=1)
                  for t in (1, 3) for b in (0, 1, 2, 3)
                  for h in (0, 3, 7) for e in (0, 8, 15)]
        for now, want in itertools.product(states, states):
            order = exp_extruder.chop_write_order(now, want)
            self.assertEqual(sorted(order), sorted(["toff", "hstrt", "hend", "tbl", "intpol"]))
            cur = dict(now)
            top = max(now["hstrt"] + now["hend"], want["hstrt"] + want["hend"])
            bad_ends = any(x["toff"] == 1 and x["tbl"] < 2 for x in (now, want))
            for f in order:
                cur[f] = want[f]
                self.assertLessEqual(cur["hstrt"] + cur["hend"], top, (now, want, order))
                if not bad_ends:
                    self.assertFalse(cur["toff"] == 1 and cur["tbl"] < 2,
                                     (now, want, order))


class DriverSet(TDR.Base):
    def test_a_tmc2660_sum_klipper_refuses_is_not_written(self):
        self.ml.info["steppers"]["stepper_x"]["driver"]["type"] = "tmc2660"
        self.fields("stepper_x").update(toff=4, tbl=2, hstrt=3, hend=13, cs=31)
        with self.assertRaises(TDR.CmdError) as e:
            TDR.dr.cmd_set(self.ml, TDR.Gcmd(stepper="stepper_x", confirm=1))
        self.assertIn("nothing changed", str(e.exception))
        self.assertIn("Klipper refuses to start", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])


if __name__ == "__main__":
    unittest.main()
