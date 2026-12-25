# MotionCal - the motor list and typed-in motors
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import motors                                  # noqa: E402

KEYS = {"name", "maker", "resistance", "inductance", "holding_torque",
        "max_current", "steps_per_rev", "source", "note"}
MAKERS = {"LDO", "StepperOnline", "Moons", "Motech"}


class ListTest(unittest.TestCase):
    def test_interface(self):
        names = motors.names()
        self.assertEqual(names, sorted(names))
        self.assertGreaterEqual(len(names), 40)
        for n in names:
            rec = motors.get(n)
            self.assertIsNotNone(rec, n)
            self.assertEqual(rec["name"], n)
        self.assertIsNone(motors.get("no-such-motor"))
        self.assertIsNone(motors.get(None))
        self.assertIsNone(motors.get(""))

    def test_every_record_is_complete(self):
        for rec in motors.records():
            n = rec["name"]
            self.assertEqual(set(rec), KEYS, n)
            self.assertEqual(n, n.lower(), n)
            self.assertIn(rec["maker"], MAKERS, n)
            for k in ("resistance", "inductance", "holding_torque",
                      "max_current"):
                self.assertIsInstance(rec[k], float, "%s %s" % (n, k))
                self.assertGreater(rec[k], 0., "%s %s" % (n, k))
            self.assertIn(rec["steps_per_rev"], (200, 400), n)
            self.assertTrue(rec["source"].startswith("https://"), n)
            self.assertNotIn(" ", rec["source"], n)
            self.assertIsInstance(rec["note"], str, n)

    def test_values_are_in_si_units_and_plausible(self):
        # the list itself must pass the checks typed-in motors get. The two
        # LDO-36STH17-1004 entries (10 ohm, 1 A, 0.1 N*m: 100 W per N*m) are
        # as LDO's datasheet has them, so the check's limit sits above that.
        for rec in motors.records():
            self.assertEqual(motors.check(rec), [], rec["name"])
            self.assertLess(rec["inductance"], 0.1, rec["name"])   # H, not mH
            self.assertLess(rec["holding_torque"], 2.0, rec["name"])  # N*m

    def test_no_duplicate_names(self):
        with open(motors.DATA_FILE) as f:
            raw = json.load(f)["motors"]
        keys = [motors._key(r["name"]) for r in raw]
        self.assertEqual(len(keys), len(set(keys)))
        # an alias never hides another motor
        for r in raw:
            for a in r.get("aliases", ()):
                self.assertNotIn(motors._key(a), keys, a)
                self.assertEqual(motors.get(a)["name"], r["name"])

    def test_sources_are_makers_or_marked(self):
        own = {"LDO": ("https://github.com/LDOMotors/",),
               "StepperOnline": ("https://files.omc-stepperonline.com/",
                                 "https://www.omc-stepperonline.com/"),
               "Moons": ("https://www.moonsindustries.com/",),
               "Motech": ("https://www.motechmotor.com/",)}
        for rec in motors.records():
            if rec["source"].startswith(own[rec["maker"]]):
                continue
            # not on the maker's own site: the note must say who hosts it
            self.assertIn("hosted by the reseller", rec["note"], rec["name"])

    def test_name_matching(self):
        a = motors.get("ldo-42sth48-2804ah")
        self.assertEqual(a["max_current"], 2.8)
        self.assertEqual(a["resistance"], 0.7)
        self.assertAlmostEqual(a["inductance"], 0.0006)
        self.assertAlmostEqual(a["holding_torque"], 0.42)
        for spelling in ("LDO-42STH48-2804AH", "ldo_42sth48_2804ah",
                         "LDO 42STH48 2804AH", " ldo-42sth48-2804ah "):
            self.assertEqual(motors.get(spelling), a, spelling)
        self.assertEqual(motors.get("LDO-42STH48-2504MAC (S46) (TIM)")["name"],
                         "ldo-42sth48-2504mac(s46)(tim)")
        # two names the maker itself uses for one part
        self.assertEqual(motors.get("LDO-42STH47-2504AC")["name"],
                         "ldo-42sth48-2504ac")
        # close is not the same
        self.assertIsNone(motors.get("ldo-42sth48-2804"))
        self.assertNotEqual(motors.get("ldo-42sth40-1684a(c2.0)")["name"],
                            motors.get("ldo-42sth40-1684ac")["name"])

    def test_known_values(self):
        s = motors.get("17hs19-2004s1")
        self.assertEqual((s["maker"], s["max_current"], s["resistance"],
                          s["steps_per_rev"]), ("StepperOnline", 2.0, 1.6, 200))
        self.assertAlmostEqual(s["inductance"], 0.003)
        self.assertAlmostEqual(s["holding_torque"], 0.59)
        m = motors.get("MS17HA6P4200")
        self.assertEqual((m["steps_per_rev"], m["resistance"]), (400, 1.31))
        t = motors.get("mt-1704hs168a")          # 5.5 kg.cm on Motech's page
        self.assertAlmostEqual(t["holding_torque"], 5.5 * 0.0980665, places=4)

    def test_get_returns_a_copy(self):
        a = motors.get("17hs19-2004s1")
        a["resistance"] = 99.
        self.assertEqual(motors.get("17hs19-2004s1")["resistance"], 1.6)

    def test_web_list(self):
        w = motors.web_list()
        self.assertEqual(len(w["motors"]), len(motors.names()))
        self.assertEqual(w["read_on"], "2026-12-21")
        json.dumps(w)                               # plain data only
        self.assertTrue(any(m["aliases"] for m in w["motors"]))
        self.assertEqual([u[0] for u in w["torque_units"]],
                         ["ncm", "nm", "mnm", "kgcm", "ozin"])


class CustomTest(unittest.TestCase):
    def test_units(self):
        rec, warn = motors.custom(1.4, 3.0, 59, 2.0, 200, "N·cm", "mH")
        self.assertEqual(warn, [])
        self.assertEqual(rec["maker"], "custom")
        self.assertEqual(set(rec), KEYS)
        self.assertAlmostEqual(rec["holding_torque"], 0.59)
        self.assertAlmostEqual(rec["inductance"], 0.003)
        for value, unit, nm in ((0.59, "N·m", 0.59), (0.59, "Nm", 0.59),
                                (590, "mN·m", 0.59), (59, "Ncm", 0.59),
                                (59, "N-cm", 0.59),
                                (6.0, "kg·cm", 0.588399), (6.0, "Kgf-cm", 0.588399),
                                (84, "oz·in", 0.593168), (84, "oz-in", 0.593168)):
            rec, _ = motors.custom(1.4, 3.0, value, 2.0, 200, unit)
            self.assertAlmostEqual(rec["holding_torque"], nm, places=5,
                                   msg="%s %s" % (value, unit))
        rec, _ = motors.custom(1.4, 0.003, 59, 2.0, 200, "Ncm", "H")
        self.assertAlmostEqual(rec["inductance"], 0.003)
        # numbers typed as text, with a decimal comma
        rec, warn = motors.custom("1,4", " 3.0 ", "59", "2", "400")
        self.assertEqual((rec["resistance"], rec["steps_per_rev"]), (1.4, 400))
        self.assertEqual(warn, [])

    def test_blanks_stay_blank(self):
        rec, warn = motors.custom(None, "", None, 1.5, 200)
        self.assertIsNone(rec["resistance"])
        self.assertIsNone(rec["inductance"])
        self.assertIsNone(rec["holding_torque"])
        self.assertEqual(rec["max_current"], 1.5)
        self.assertEqual(len(warn), 1)
        self.assertIn("Left blank: resistance, inductance, holding torque",
                      warn[0])
        rec, warn = motors.custom(None, None, None, None, None)
        self.assertIsNone(rec["steps_per_rev"])
        self.assertIn("steps per revolution", warn[-1])

    def test_unlikely_values_warn(self):
        # ohm x A far from a few volts
        _, w = motors.custom(14.0, 30.0, 45, 2.0)
        self.assertTrue(any("Resistance times rated current is 28 V" in x
                            for x in w), w)
        # torque in the wrong unit (59 typed as N·m)
        _, w = motors.custom(1.4, 3.0, 59, 2.0, torque_unit="Nm")
        self.assertTrue(any("holding torque" in x and "unit" in x for x in w), w)
        # inductance typed in henry but declared mH, and the other way round
        _, w = motors.custom(1.4, 0.003, 59, 2.0, inductance_unit="mH")
        self.assertTrue(any("inductance" in x.lower() and "unit" in x
                            for x in w), w)
        _, w = motors.custom(1.4, 3.0, 59, 2.0, inductance_unit="H")
        self.assertTrue(any("inductance" in x.lower() and "unit" in x
                            for x in w), w)
        # current in mA
        _, w = motors.custom(1.4, 3.0, 59, 2000)
        self.assertTrue(any("rated current" in x for x in w), w)
        # inductance that does not fit the resistance
        _, w = motors.custom(1.0, 40.0, 59, 2.0)
        self.assertTrue(any("do not fit each other" in x for x in w), w)

    def test_impossible_values_fail(self):
        for args in ((0, 3.0, 59, 2.0), (1.4, -3.0, 59, 2.0),
                     (1.4, 3.0, 0, 2.0), (1.4, 3.0, 59, -1),
                     (1.4, 3.0, 59, "abc"), (float("nan"), 3.0, 59, 2.0)):
            with self.assertRaises(motors.MotorError, msg=str(args)):
                motors.custom(*args)
        for steps in (0, 100, 201, 48, "x"):
            with self.assertRaises(motors.MotorError, msg=str(steps)):
                motors.custom(1.4, 3.0, 59, 2.0, steps)
        with self.assertRaises(motors.MotorError):
            motors.custom(1.4, 3.0, 59, 2.0, torque_unit="lb·ft")
        with self.assertRaises(motors.MotorError):
            motors.custom(1.4, 3.0, 59, 2.0, inductance_unit="uH")


    def test_web_entry(self):
        self.assertEqual(motors.web(), motors.web_list())
        self.assertEqual(motors.web({}), motors.web_list())
        ok = motors.web({"resistance": "1.4", "inductance": "3", "holding_torque":
                         "59", "torque_unit": "ncm", "inductance_unit": "mh",
                         "max_current": "2", "steps_per_rev": 400})
        self.assertEqual(ok["warnings"], [])
        self.assertAlmostEqual(ok["record"]["holding_torque"], 0.59)
        self.assertEqual(ok["record"]["steps_per_rev"], 400)
        bad = motors.web({"resistance": "-1", "max_current": "2"})
        self.assertIn("resistance must be above zero", bad["error"])
        json.dumps(ok)


class DocsTest(unittest.TestCase):
    def test_sources_file_lists_every_motor(self):
        path = os.path.join(os.path.dirname(__file__), "..", "docs",
                            "motors-sources.md")
        with open(path) as f:
            text = f.read()
        for rec in motors.records():
            self.assertIn("`%s`" % rec["name"], text, rec["name"])
            self.assertIn(rec["source"], text, rec["name"])


if __name__ == "__main__":
    unittest.main()
