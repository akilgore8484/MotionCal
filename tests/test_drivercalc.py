"""Driver arithmetic against the numbers printed in Trinamic's documents and
the three printers of 21 Dec 2026 (Voron 0.2, Mercury One.1, Voron 2.4)."""
import math
import unittest

from motioncal import cfgsave, drivercalc as dc

# What the drivers held on 21 Dec 2026 (the phase tables' fingerprints and the
# run reports), all with TMC Autotune active.
V02 = {"type": "tmc2209", "run_current": 0.70, "voltage": 24.,
       "rotation_distance": 40., "full_steps": 400, "microsteps": 32,
       "gear_ratio": 1.,
       "fields": {"mres": 3, "intpol": 1, "toff": 1, "hstrt": 7, "hend": 7,
                  "tbl": 1, "en_spreadcycle": 1, "tpwmthrs": 1048575, "irun": 22,
                  "semin": 2, "multistep_filt": 1}}
MERC = {"type": "tmc5160", "run_current": 0.90, "voltage": 24.,
        "rotation_distance": 40., "full_steps": 200, "microsteps": 32,
        "gear_ratio": 1.,
        "fields": {"toff": 4, "hstrt": 7, "hend": 9, "tbl": 1, "tpfd": 3,
                   "en_pwm_mode": 0, "tpwmthrs": 1048575, "irun": 31, "semin": 0}}
V24 = {"type": "tmc5160", "run_current": 0.90, "hold_current": 0.5, "voltage": 24.,
       "rotation_distance": 40.06, "full_steps": 400, "microsteps": 16,
       "gear_ratio": 1.,
       "fields": {"mres": 4, "intpol": 1, "toff": 4, "hstrt": 7, "hend": 9,
                  "tbl": 1, "tpfd": 3, "chm": 0, "vhighchm": 0, "vhighfs": 0,
                  "en_pwm_mode": 0, "tpwmthrs": 1048575, "irun": 31,
                  "globalscaler": 75, "semin": 2, "multistep_filt": 1}}
MOTOR_09 = {"name": "test-0.9", "resistance": 1.4, "inductance": 0.002,
            "holding_torque": 0.44, "max_current": 2.0, "steps_per_rev": 400}
# the 0.9 degree pancake of the independent review's first worked case
PANCAKE = {"name": "ldo-42sth25-1404mac(tim)", "resistance": 2.4,
           "inductance": 0.0055, "steps_per_rev": 400}
# The one driver whose own datasheet prints the hysteresis formula. Klipper
# has no clock for it (the chip is clocked from outside), so the fixture
# brings one.
T2660 = {"type": "tmc2660", "run_current": 1.0, "voltage": 24.,
         "clock": 15000000.,
         "fields": {"toff": 4, "hstrt": 3, "hend": 3, "tbl": 2, "cs": 31,
                    "chm": 0, "semin": 0}}
# the datasheet's own example motor (section 9.1): 7.5 mH, 4.5 ohm
MOTOR_2660 = {"name": "ds-example", "resistance": 4.5, "inductance": 0.0075,
              "steps_per_rev": 200}
# a TMC2209 whose CoolStep really acts: StealthChop, with a threshold
COOL_2209 = dict(V02, fields=dict(V02["fields"], en_spreadcycle=0, tpwmthrs=0,
                                  tcoolthrs=500, seimin=1, sgthrs=0))


def titles(found, level=None):
    return [f["title"] for f in found if level is None or f["level"] == level]


class Documents(unittest.TestCase):
    def test_hysteresis_worked_example(self):
        # TMC2660 datasheet 9.1: 7.5 mH, 4.5 ohm, 1 A RMS at CS=31 (1.41 A
        # peak), 24 V, 2 us blank, 5 us slow decay -> 6.4 mA, 8.5 mA, 5.2
        self.assertAlmostEqual(24 * 2e-6 / 7.5e-3 * 1000, 6.4, places=2)
        self.assertAlmostEqual(4.5 * 1.41 * 2 * 5e-6 / 7.5e-3 * 1000, 8.5, places=1)
        self.assertAlmostEqual(
            dc.hysteresis_floor(24., 7.5e-3, 4.5, 1.41, 2e-6, 5e-6, 1.41), 5.2, places=1)

    def test_full_scale_peak(self):
        self.assertAlmostEqual(dc.full_scale_peak(1.0, 31), math.sqrt(2.), places=6)
        self.assertAlmostEqual(dc.full_scale_peak(0.5, 15), math.sqrt(2.), places=6)
        self.assertIsNone(dc.full_scale_peak(None, 31))

    def test_toff_worked_example(self):
        # TMC2209 chapter 7 / TMC2160A chapter 7: 25 kHz, 50 % slow decay ->
        # tOFF 10 us -> TOFF 3 at 12 MHz
        self.assertEqual(dc.toff_for("tmc2209", 25000.), 3)
        self.assertEqual(dc.toff_for("tmc5160", 25000.), 3)
        self.assertAlmostEqual(dc.slow_decay_time("tmc2209", 3) * 1e6, 10.0, places=3)
        lo, mid, hi = dc.chopper_frequency("tmc2209", 3)
        self.assertAlmostEqual(mid, 25000., delta=1.)
        self.assertLess(lo, mid)
        self.assertLess(mid, hi)

    def test_blank_times(self):
        self.assertEqual(dc.CHOPPER["tmc2209"]["tbl"], (16, 24, 32, 40))
        self.assertEqual(dc.CHOPPER["tmc5160"]["tbl"], (16, 24, 36, 54))
        self.assertAlmostEqual(dc.blank_time("tmc2209", 1) * 1e6, 2.0, places=3)
        self.assertIsNone(dc.blank_time("tmc2130", 1))      # datasheet not read

    def test_stealthchop_lower_limit_example(self):
        # TMC2209 6.3.1: 5 ohm, 24 V, TBL 1 (24 clocks), PWM_FREQ 0 -> 225 mA
        self.assertAlmostEqual(dc.stealth_low_limit("tmc2209", 1, 0, 24., 5.), 0.225,
                               places=3)
        self.assertIsNone(dc.stealth_low_limit("tmc2209", 1, 0, 24., None))

    def test_pwm_frequency_table(self):
        # TMC2209 table 6.1 at 12 MHz: 23.4, 35.1, 46.9, 58.5 kHz
        got = [round(dc.pwm_frequency("tmc2209", i) / 1000., 1) for i in range(4)]
        self.assertEqual(got, [23.4, 35.1, 46.9, 58.5])
        # TMC2240 at 12.5 MHz: 24.4, 36.6, 48.8, 61.0
        got = [round(dc.pwm_frequency("tmc2240", i) / 1000., 1) for i in range(4)]
        self.assertEqual(got, [24.4, 36.6, 48.8, 61.0])

    def test_threshold_speed_is_klippers_inverse(self):
        # Klipper: threshold = fclk * step_dist_256 / velocity
        for dtype, rd, fs, ms, gr in (("tmc2209", 40., 400, 32, 1.),
                                      ("tmc5160", 32., 200, 16, 1.),
                                      ("tmc2240", 22.68, 200, 16, 5.)):
            sd = dc.step_distance(rd, fs, ms, gr)
            for v in (5., 80., 350.):
                tstep = int(dc.CLOCK[dtype] * (sd * ms / 256.) / v + .5)
                # the register is a whole number: half a count of rounding
                self.assertAlmostEqual(dc.threshold_speed(dtype, tstep, sd, ms), v,
                                       delta=v * (0.6 / tstep + 0.001))
        self.assertIsNone(dc.threshold_speed("tmc2209", 0xfffff, 0.003, 32))
        self.assertIsNone(dc.threshold_speed("tmc2209", 0, 0.003, 32))

    def test_gear_ratio_is_in_the_step_distance(self):
        self.assertAlmostEqual(dc.step_distance(40., 200, 16, 5.) * 5,
                               dc.step_distance(40., 200, 16, 1.))


class Hysteresis(unittest.TestCase):
    def test_split_keeps_the_total_and_is_legal(self):
        for total in range(-2, 17):
            hs, he = dc.split_hysteresis(total)
            self.assertEqual(dc.effective_hysteresis(hs, he), total)
            self.assertTrue(0 <= hs <= 7 and 0 <= he <= 15, (total, hs, he))
            cfgsave.check_chopper(3, hs, he)

    def test_effective(self):
        self.assertEqual(dc.effective_hysteresis(0, 6), 4)      # datasheet example
        self.assertEqual(dc.effective_hysteresis(6, 0), 4)      # its alternative
        self.assertEqual(dc.effective_hysteresis(7, 7), 12)     # Voron 0.2
        self.assertEqual(dc.effective_hysteresis(7, 9), 14)     # Mercury, Voron 2.4


class Findings(unittest.TestCase):
    def test_voron_02_as_found(self):
        found, skipped = dc.findings(V02)
        w = titles(found, dc.WARN)
        self.assertEqual(len(w), 2, w)
        self.assertTrue(any("toff 1" in t and "tbl 1" in t for t in w), w)
        self.assertTrue(any("above the recommended band" in t for t in w), w)
        # semin 2, but the motor runs in SpreadCycle: CoolStep cannot act on
        # a TMC2209 there, so no warning
        n = [f for f in found if f["title"] == "semin is set but CoolStep cannot act"]
        self.assertEqual(len(n), 1, titles(found))
        self.assertEqual(n[0]["level"], dc.NOTE)
        self.assertIn("only in StealthChop", n[0]["text"])
        self.assertIn("TMC2209", n[0]["source"])
        # 0.40.1: no hysteresis formula for this driver, so nothing is judged
        h = [s for s in skipped if s["what"] == "Hysteresis"]
        self.assertEqual(len(h), 1, skipped)
        self.assertIn("no hysteresis formula for this driver", h[0]["why"])
        self.assertIn("around 4 normally fits", h[0]["why"])
        self.assertIn("TMC2209 datasheet rev. 1.09, section 7.1", h[0]["why"])
        self.assertIn("Yours is 12 now", h[0]["why"])
        self.assertNotIn("2660", h[0]["why"])
        self.assertNotIn("motor", h[0]["why"].replace("in the motor", ""))
        for f in found:
            if f["level"] == dc.WARN:
                self.assertTrue(f["source"], f)         # every warning names its source
        src = [f["source"] for f in found if "toff 1" in f["title"]][0]
        self.assertIn("TMC2209 datasheet", src)
        self.assertIn("5.5.1", src)

    def test_voron_02_with_a_motor(self):
        # choosing a motor changes nothing about the hysteresis on a driver
        # that has no formula: still no finding, the same "not checked" line
        bare, bare_skipped = dc.findings(V02)
        found, skipped = dc.findings(dict(V02, motor=MOTOR_09))
        self.assertEqual([f for f in found if "ysteresis" in f["title"]], [])
        self.assertEqual([s for s in skipped if s["what"] == "Hysteresis"],
                         [s for s in bare_skipped if s["what"] == "Hysteresis"])
        self.assertFalse([f for f in found if "2660" in f["title"] + f["text"]
                          + (f.get("source") or "")])

    def test_no_2660_formula_on_any_other_driver(self):
        # the SecKit's TMC2240 of 21 Dec 2026: 0.40.0 said "30.6, more than
        # the driver can be set to" from the TMC2660 formula
        seckit = {"type": "tmc2240", "run_current": 1.4, "voltage": 24.2,
                  "motor": {"resistance": 0.7, "inductance": 0.0006},
                  "fields": {"toff": 3, "tbl": 1, "hstrt": 2, "hend": 2, "tpfd": 2,
                             "semin": 0, "seimin": 1, "irun": 31, "en_pwm_mode": 1}}
        for d in (seckit, dict(V02, motor=MOTOR_09), dict(MERC, motor=MOTOR_09),
                  dict(V24, motor=MOTOR_09),
                  {"type": "tmc2208", "fields": {"toff": 3, "tbl": 2, "hstrt": 5,
                                                 "hend": 0, "irun": 20}},
                  {"type": "tmc2130", "fields": {"toff": 4, "tbl": 1, "hstrt": 0,
                                                 "hend": 7, "irun": 20}}):
            found, skipped = dc.findings(d)
            self.assertEqual([f for f in found if "ysteresis" in f["title"]], [],
                             d["type"])
            text = " ".join(f["title"] + f["text"] + (f.get("source") or "")
                            for f in found)
            text += " ".join(x["what"] + x["why"] for x in skipped)
            self.assertNotIn("2660", text, d["type"])
            h = [x for x in skipped if x["what"] == "Hysteresis"]
            self.assertEqual(len(h), 1, (d["type"], skipped))
            self.assertIn("no hysteresis formula for this driver", h[0]["why"])
            # "around 4" only where that sentence was read in the datasheet
            self.assertEqual("around 4" in h[0]["why"],
                             d["type"] in ("tmc2209", "tmc5160", "tmc2240"), d["type"])
        _, skipped = dc.findings(seckit)
        h = [x for x in skipped if x["what"] == "Hysteresis"][0]["why"]
        self.assertIn("TMC2240 datasheet", h)
        self.assertIn("table 14", h)
        self.assertIn("Yours is 2 now", h)
        self.assertIn("TMC2160A datasheet rev. 1.10", [
            x for x in dc.findings(MERC)[1] if x["what"] == "Hysteresis"][0]["why"])

    def test_the_formula_on_a_tmc2660(self):
        found, skipped = dc.findings(dict(T2660, motor=MOTOR_2660))
        h = [f for f in found if "ysteresis" in f["title"]]
        self.assertEqual(len(h), 1, titles(found))
        self.assertEqual(h[0]["level"], dc.NOTE)
        self.assertIn("TMC2660 datasheet, section 9.1", h[0]["source"])
        self.assertIn("this driver's datasheet", h[0]["text"])
        self.assertFalse([x for x in skipped if x["what"] == "Hysteresis"])
        # without the motor: listed as not checked, with what is missing
        found, skipped = dc.findings(T2660)
        self.assertEqual([f for f in found if "ysteresis" in f["title"]], [])
        self.assertTrue(any("lower-limit formula" in x["what"] and "motor" in x["why"]
                            for x in skipped), skipped)

    def test_mercury_as_found(self):
        found, _ = dc.findings(MERC)
        self.assertIn("toff and tbl fit together", titles(found, dc.OK))
        self.assertIn("Chopper frequency is inside the recommended band",
                      titles(found, dc.OK))
        self.assertIn("CoolStep is off", titles(found, dc.OK))
        self.assertEqual(titles(found, dc.WARN), [])

    def test_voron_24_as_found(self):
        # the table's fingerprint has semin 2 but not the CoolStep threshold:
        # without it nothing is claimed either way
        found, _ = dc.findings(V24)
        self.assertEqual(titles(found, dc.WARN), [])
        self.assertIn("semin is set; whether CoolStep acts is not known",
                      titles(found, dc.NOTE))

    def cool(self, base, **fields):
        d = dict(base, fields=dict(base["fields"], **fields))
        found, _ = dc.findings(d)
        return d, found

    def test_coolstep_needs_a_threshold(self):
        # semin alone does not switch CoolStep on: Klipper writes tcoolthrs 0
        # unless coolstep_threshold is set
        d, found = self.cool(V24, tcoolthrs=0, thigh=0)
        self.assertEqual(dc.coolstep_state("tmc5160", d["fields"])[0], dc.COOL_IDLE)
        self.assertEqual(titles(found, dc.WARN), [])
        self.assertIn("semin is set but CoolStep cannot act", titles(found, dc.NOTE))
        # ... and the same card never says "off" next to a warning
        sp = {s["field"]: s["text"] for s in dc.speeds(d)}
        self.assertEqual(sp["tcoolthrs"], "off")

    def test_coolstep_active_in_its_window(self):
        d, found = self.cool(V24, tcoolthrs=1000, thigh=50)
        self.assertEqual(titles(found, dc.WARN), ["CoolStep is active"])
        f = [x for x in found if x["title"] == "CoolStep is active"][0]
        self.assertIn("TMC2160A", f["source"])
        self.assertIn("should be tuned first", f["text"])
        self.assertIn("above about", f["text"])
        self.assertNotIn("Measured once", f["text"])
        sp = {s["field"]: s["text"] for s in dc.speeds(d)}
        self.assertNotEqual(sp["tcoolthrs"], "off")
        # an empty window: the high-speed threshold below the CoolStep one
        d, found = self.cool(V24, tcoolthrs=100, thigh=400)
        self.assertEqual(titles(found, dc.WARN), [])

    def test_coolstep_on_a_tmc2209_only_in_stealthchop(self):
        self.assertEqual(dc.coolstep_state("tmc2209", V02["fields"])[0], dc.COOL_IDLE)
        self.assertEqual(dc.coolstep_state(
            "tmc2209", dict(V02["fields"], tcoolthrs=500))[0], dc.COOL_IDLE)
        found, _ = dc.findings(COOL_2209)
        f = [x for x in found if x["title"] == "CoolStep is active"]
        self.assertEqual(len(f), 1, titles(found))
        # what that datasheet really says: SEMIN is derived from a tuned SGTHRS
        self.assertIn("SEMIN from SGTHRS", f[0]["text"])
        self.assertNotIn("must be tuned", f[0]["text"])
        self.assertIn("12.2", f[0]["source"])
        self.assertIn("sgthrs 0", f[0]["text"])
        # StealthChop ends before the CoolStep threshold: empty window
        idle = dict(COOL_2209["fields"], tpwmthrs=800)
        self.assertEqual(dc.coolstep_state("tmc2209", idle)[0], dc.COOL_IDLE)
        # seimin 1 (a quarter) needs irun 20 or more on this driver
        low = dict(COOL_2209, fields=dict(COOL_2209["fields"], irun=12))
        f = [x for x in dc.findings(low)[0] if x["title"] == "CoolStep is active"][0]
        self.assertIn("only with a current setting of 20 or more", f["text"])

    def test_coolstep_names_the_right_stallguard(self):
        base = {"type": "tmc2240", "run_current": 1.0, "voltage": 24.,
                "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 2, "irun": 31,
                           "semin": 2, "seimin": 0, "tcoolthrs": 900, "thigh": 0,
                           "sgt": 3, "sg4_thrs": 77, "en_pwm_mode": 0,
                           "tpwmthrs": 0xfffff}}
        f = [x for x in dc.findings(base)[0] if x["title"] == "CoolStep is active"][0]
        self.assertIn("(sgt 3)", f["text"])
        self.assertIn("requires that StallGuard be tuned", f["text"])
        st = dict(base, fields=dict(base["fields"], en_pwm_mode=1, tpwmthrs=0))
        f = [x for x in dc.findings(st)[0] if x["title"] == "CoolStep is active"][0]
        self.assertIn("(sg4_thrs 77)", f["text"])
        self.assertIn("StallGuard4", f["text"])

    def test_coolstep_unknown_on_a_driver_not_read(self):
        found, _ = dc.findings({"type": "tmc2130", "fields": {"semin": 3,
                                                              "tcoolthrs": 500}})
        self.assertEqual(titles(found, dc.WARN), [])
        self.assertIn("semin is set; whether CoolStep acts is not known",
                      titles(found, dc.NOTE))

    def test_tmc2240_toff_one_has_two_answers(self):
        def lv(tbl):
            f, _ = dc.findings({"type": "tmc2240", "fields": {"toff": 1, "tbl": tbl}})
            return [(x["level"], x["title"]) for x in f if "toff" in x["title"]]
        self.assertEqual(lv(2)[0][0], dc.OK)
        self.assertEqual(lv(1)[0][0], dc.NOTE)
        self.assertIn("two answers", lv(1)[0][1])
        self.assertEqual(lv(0)[0][0], dc.WARN)

    def test_sum_limit_only_at_the_largest_current_setting(self):
        def warn(dtype, **fl):
            f, _ = dc.findings({"type": dtype, "fields": dict(toff=3, tbl=2, **fl)})
            return [t for t in titles(f, dc.WARN) if "add up" in t]
        self.assertFalse(warn("tmc2209", hstrt=7, hend=15, irun=22))
        self.assertTrue(warn("tmc2209", hstrt=7, hend=15, irun=31))
        self.assertFalse(warn("tmc2209", hstrt=7, hend=11, irun=31))    # exactly 16
        self.assertFalse(warn("tmc2209", hstrt=7, hend=15))             # not known
        # TMC2660: 15, and its current setting is called cs
        self.assertTrue(warn("tmc2660", hstrt=7, hend=11, cs=31))
        self.assertFalse(warn("tmc2660", hstrt=7, hend=10, cs=31))
        # 0.44.1 (audit S2 S1): what MotionCal asks for on a TMC2660 is held
        # to Klipper's raw driver_HSTRT + driver_HEND <= 15, start hysteresis 13
        self.assertEqual(dc.hysteresis_limit("tmc2660"), 13)
        self.assertEqual(dc.hysteresis_limit("tmc5160"), 16)
        for total in range(-2, 16):
            hs, he = dc.split_hysteresis(total, 15)
            self.assertEqual(dc.effective_hysteresis(hs, he), total)
        self.assertEqual(dc.effective_hysteresis(*dc.split_hysteresis(16, 15)), 15)

    def test_constant_off_time_chopper_has_no_hysteresis(self):
        d = dict(MERC, motor=MOTOR_09, fields=dict(MERC["fields"], chm=1))
        found, skipped = dc.findings(d)
        self.assertFalse([t for t in titles(found) if "ysteresis" in t or "add up" in t])
        self.assertTrue(any(s["what"] == "Hysteresis" and "chm 1" in s["why"]
                            for s in skipped), skipped)
        p = dc.propose(d, hysteresis=True)
        self.assertNotIn("hstrt", [r["field"] for r in p["rows"]])

    def test_hysteresis_two_readings(self):
        # the review's case 1: 4.59 as read here, 3.30 the other way (irun 22)
        info, _ = dc.hysteresis_info(dict(V02, motor=PANCAKE))
        self.assertAlmostEqual(info["floor"], 4.595, places=2)
        self.assertAlmostEqual(info["floor_other"], 3.30, places=2)
        # the finding (TMC2660 only) states both figures below CS 31
        d = dict(T2660, motor=MOTOR_2660, fields=dict(T2660["fields"], cs=22))
        info, _ = dc.hysteresis_info(d)
        found, _ = dc.findings(d)
        h = [f for f in found if "ysteresis" in f["title"]][0]
        self.assertIn("can also be read", h["text"])
        self.assertIn("%.1f" % info["floor_other"], h["text"])
        # at the largest current setting both readings agree: one figure
        info, _ = dc.hysteresis_info(dict(MERC, motor=MOTOR_09))
        self.assertIsNone(info["floor_other"])

    def test_toff_one_rules_per_driver(self):
        def warn(dtype, toff, tbl):
            f, _ = dc.findings({"type": dtype, "fields": {"toff": toff, "tbl": tbl}})
            return [t for t in titles(f, dc.WARN) if "toff 1" in t or "tbl 0" in t]
        self.assertTrue(warn("tmc2209", 1, 1))
        self.assertFalse(warn("tmc2209", 1, 2))
        self.assertTrue(warn("tmc2208", 1, 0))
        self.assertTrue(warn("tmc5160", 1, 1))
        self.assertFalse(warn("tmc5160", 2, 0))
        self.assertTrue(warn("tmc2240", 1, 0))          # both rules
        self.assertTrue(warn("tmc2240", 3, 0))          # tbl 0 needs a slow clock
        self.assertFalse(warn("tmc2240", 1, 1))
        self.assertTrue(warn("tmc2660", 1, 0))
        self.assertFalse(warn("tmc2660", 1, 1))

    def test_driver_whose_datasheet_was_not_read(self):
        for dtype in ("tmc2130", "tmc5262"):
            found, skipped = dc.findings({"type": dtype,
                                          "fields": {"toff": 1, "tbl": 0}})
            self.assertFalse(titles(found, dc.WARN))
            self.assertTrue(any("Chopper timing" in s["what"] for s in skipped))

    def test_no_band_no_verdict(self):
        found, _ = dc.findings({"type": "tmc2208", "fields": {"toff": 1, "tbl": 2}})
        t = [f for f in found if "Chopper frequency" in f["title"]]
        self.assertEqual(t[0]["level"], dc.NOTE)
        self.assertIn("not judged", t[0]["text"])

    def test_driver_switched_off(self):
        found, _ = dc.findings({"type": "tmc2209", "fields": {"toff": 0, "tbl": 1}})
        self.assertIn("switched off", found[0]["title"])
        self.assertEqual(dc.propose({"type": "tmc2209",
                                     "fields": {"toff": 0, "tbl": 1}})["fields"], {})

    def test_stealthchop_current_floor(self):
        d = {"type": "tmc2209", "run_current": 0.3, "hold_current": 0.1,
             "voltage": 24., "motor": {"resistance": 1.2, "inductance": 0.0015},
             "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 0, "pwm_freq": 2,
                        "en_spreadcycle": 0, "tpwmthrs": 0, "irun": 12,
                        "pwm_autoscale": 1}}
        found, _ = dc.findings(d)
        # 32 clocks * 2/512 * 24 V / 1.2 ohm = 2.5 A
        self.assertAlmostEqual(dc.stealth_low_limit("tmc2209", 2, 2, 24., 1.2), 2.5)
        w = [f for f in found if f["level"] == dc.WARN and "StealthChop" in f["title"]]
        self.assertEqual([f["title"] for f in w],
                         ["StealthChop's automatic tuning cannot work at this run "
                          "current"])
        # what the source says, and nothing it does not say
        self.assertIn("tunes itself at standstill", w[0]["text"])
        self.assertNotIn("hotter", w[0]["text"])
        self.assertIn("6.1 and 6.3.1", w[0]["source"])
        self.assertFalse([t for t in titles(found) if "Hold current" in t])
        # a run current above the floor, hold below: allowed after tuning
        ok = dict(d, run_current=2.6)
        self.assertFalse([t for t in titles(dc.findings(ok)[0], dc.NOTE)
                          if "StealthChop" in t and "PWM frequency" not in t])
        # automatic tuning switched off: the floor does not apply
        off = dict(d, fields=dict(d["fields"], pwm_autoscale=0))
        found, skipped = dc.findings(off)
        self.assertFalse([t for t in titles(found, dc.WARN) if "StealthChop" in t])
        self.assertTrue(any("pwm_autoscale 0" in s["why"] for s in skipped))
        d["fields"]["en_spreadcycle"] = 1               # SpreadCycle: not judged
        found, _ = dc.findings(d)
        self.assertFalse([t for t in titles(found) if "StealthChop" in t])

    def test_stealthchop_mode_logic(self):
        self.assertFalse(dc.stealth_in_use("tmc2209", {"en_spreadcycle": 1,
                                                       "tpwmthrs": 0}))
        self.assertTrue(dc.stealth_in_use("tmc2209", {"en_spreadcycle": 0,
                                                      "tpwmthrs": 0}))
        # Klipper's "stealthchop_threshold: 0": enabled, largest threshold
        self.assertFalse(dc.stealth_in_use("tmc5160", {"en_pwm_mode": 1,
                                                       "tpwmthrs": 0xfffff}))
        self.assertTrue(dc.stealth_in_use("tmc5160", {"en_pwm_mode": 1,
                                                      "tpwmthrs": 200}))

    def test_geared_motor(self):
        found, _ = dc.findings(dict(MERC, gear_ratio=5.))
        self.assertTrue(any("Geared motor" in t for t in titles(found, dc.NOTE)))

    def test_speeds(self):
        d = dict(V02, fields=dict(V02["fields"], tcoolthrs=500))
        sp = {s["field"]: s for s in dc.speeds(d)}
        self.assertIn("switched off", sp["tpwmthrs"]["text"])
        # 12 MHz * (40/(400*32)) * 32/256 / 500 = 9.4 mm/s
        self.assertAlmostEqual(sp["tcoolthrs"]["speed"], 9.375, places=3)
        self.assertEqual(sp["tcoolthrs"]["text"], "9.4 mm/s")


class Proposal(unittest.TestCase):
    def test_voron_02(self):
        p = dc.propose(V02)
        # CoolStep cannot act there (SpreadCycle), so semin is left alone
        self.assertEqual(p["fields"], {"toff": 3})
        rows = {r["field"]: r for r in p["rows"]}
        self.assertFalse(rows["tbl"]["change"])
        self.assertFalse(rows["semin"]["change"])
        self.assertIn("CoolStep cannot act", rows["semin"]["reason"])
        self.assertTrue(all(r["saveable"] for r in p["rows"]))
        self.assertEqual(p["missing"], [])
        self.assertIn("nearest", rows["toff"]["reason"])
        # what it leaves is legal and inside the band
        lo, mid, hi = dc.chopper_frequency("tmc2209", 3)
        self.assertTrue(16000. <= mid <= 30000.)

    def test_coolstep_is_the_users_choice(self):
        d = COOL_2209
        self.assertEqual(dc.propose(d)["fields"].get("semin"), 0)
        keep = dc.propose(d, coolstep=True)
        self.assertNotIn("semin", keep["fields"])
        self.assertEqual(keep["fields"].get("seimin"), 0)       # never a quarter
        self.assertTrue(any("StallGuard" in n for n in keep["notes"]))
        off = dc.propose(MERC, coolstep=True)                   # it is off: stays off
        self.assertNotIn("semin", off["fields"])

    def test_hysteresis_is_never_proposed_without_a_formula(self):
        # 0.40.1: on every driver but the TMC2660 the hysteresis is left to
        # the measured driver test, with or without a motor, asked or not
        for d in (V02, dict(V02, motor=MOTOR_09)):
            for hy in (False, True):
                p = dc.propose(d, hysteresis=hy)
                self.assertEqual(p["fields"], {"toff": 3}, hy)
                self.assertFalse(p["hysteresis_formula"])
                self.assertIsNone(p["hysteresis"])
                self.assertEqual(p["missing"], [])
                r = {x["field"]: x for x in p["rows"]}
                self.assertFalse(r["hstrt"]["change"])
                self.assertEqual(r["hstrt"]["reason"], "kept: MotionCal leaves the "
                                 "hysteresis to the measured driver test")
                self.assertEqual(r["hend"]["reason"], "kept (see hstrt)")
                self.assertNotIn("2660", " ".join(x["reason"] for x in p["rows"])
                                 + " ".join(p["notes"]))

    def test_hysteresis_from_the_motor_on_a_tmc2660(self):
        d = dict(T2660, motor=MOTOR_2660)
        # information by default: the hysteresis is not part of the proposal
        p = dc.propose(d)
        self.assertTrue(p["hysteresis_formula"])
        self.assertNotIn("hstrt", p["fields"])
        r = {x["field"]: x for x in p["rows"]}["hstrt"]
        self.assertFalse(r["change"])
        self.assertIn("lower limit of", r["reason"])
        self.assertIn("tick the hysteresis box", r["reason"])
        tsd = dc.slow_decay_time("tmc2660", 4, 15e6)
        floor = dc.hysteresis_floor(24., 0.0075, 4.5, 1.0 * math.sqrt(2.),
                                    dc.blank_time("tmc2660", 2, 15e6), tsd,
                                    dc.full_scale_peak(1.0, 31))
        self.assertAlmostEqual(p["hysteresis"]["floor"], floor, places=6)
        self.assertTrue(p["hysteresis"]["can_meet"])
        # only when asked for
        p = dc.propose(d, hysteresis=True)
        want = int(math.ceil(floor)) + 1
        got = dc.effective_hysteresis(p["fields"]["hstrt"], p["fields"]["hend"])
        self.assertEqual(got, min(15, want))
        self.assertLessEqual(got, 15)                   # the TMC2660's own limit
        cfgsave.check_chopper(4, p["fields"]["hstrt"], p["fields"]["hend"])
        self.assertEqual(p["missing"], [])
        self.assertTrue(any("starting point" in n for n in p["notes"]))
        r = {x["field"]: x for x in p["rows"]}["hstrt"]
        self.assertIn("your choice", r["reason"])
        # asked for, but no motor: says what is missing, changes nothing
        p = dc.propose(T2660, hysteresis=True)
        self.assertNotIn("hstrt", p["fields"])
        self.assertIn("the motor (resistance and inductance)", p["missing"])

    def test_low_inductance_motor_cannot_meet_the_formula(self):
        # on the TMC2660 itself: the formula asks for far more than 15 and
        # is never answered with "15"
        d = dict(T2660, run_current=1.4,
                 motor={"resistance": 0.7, "inductance": 0.0006})
        for hy in (False, True):
            p = dc.propose(d, hysteresis=hy)
            self.assertNotIn("hstrt", p["fields"], hy)
            self.assertNotIn("hend", p["fields"], hy)
            r = {x["field"]: x for x in p["rows"]}["hstrt"]
            self.assertIn("cannot be met with this motor and voltage", r["reason"])
            self.assertIn("measured driver test", r["reason"])
        self.assertGreater(p["hysteresis"]["floor"], 15.)
        found, _ = dc.findings(d)
        h = [f for f in found if "ysteresis" in f["title"]][0]
        self.assertEqual(h["level"], dc.NOTE)           # information, never a warning
        self.assertIn("cannot be met", h["text"])
        # the same motor on a TMC2240 (the SecKit): no figure at all
        d = {"type": "tmc2240", "run_current": 1.4, "voltage": 24.,
             "motor": {"resistance": 0.7, "inductance": 0.0006},
             "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 2, "irun": 31,
                        "semin": 0}}
        for hy in (False, True):
            p = dc.propose(d, hysteresis=hy)
            self.assertEqual(p["fields"], {}, hy)
            self.assertIsNone(p["hysteresis"])
        found, skipped = dc.findings(d)
        self.assertEqual([f for f in found if "ysteresis" in f["title"]], [])
        self.assertEqual(len([f for f in found if f["level"] == dc.NOTE]), 0)

    def test_stock_klipper_settings_are_left_alone(self):
        for dtype in ("tmc2209", "tmc5160", "tmc2240"):
            fl = dict(dc.KLIPPER_DEFAULTS[dtype], semin=0, irun=20)
            p = dc.propose({"type": dtype, "run_current": 1.0, "voltage": 24.,
                            "fields": fl})
            self.assertEqual(p["fields"], {}, dtype)

    def test_unknown_datasheet_changes_no_chopper_timing(self):
        p = dc.propose({"type": "tmc2130", "fields": {"toff": 1, "tbl": 0,
                                                      "hstrt": 0, "hend": 7}})
        self.assertNotIn("toff", p["fields"])
        self.assertTrue(any("datasheet" in n for n in p["notes"]))

    def test_no_crash_where_the_stealthchop_floor_is_unknown(self):
        # a driver without chopper data, in StealthChop, with a motor chosen
        d = {"type": "tmc2130", "run_current": 1.0, "voltage": 24.,
             "motor": MOTOR_09,
             "fields": {"toff": 4, "tbl": 1, "hstrt": 0, "hend": 7, "pwm_freq": 1,
                        "en_pwm_mode": 1, "tpwmthrs": 200, "pwm_autoscale": 1,
                        "irun": 20}}
        p = dc.propose(d)
        r = {x["field"]: x for x in p["rows"]}["pwm_freq"]
        self.assertFalse(r["change"])
        self.assertIn("not judged", r["reason"])
        # ... and a tbl that could not be read on a driver that has the data
        d = {"type": "tmc2209", "run_current": 0.8, "voltage": 24.,
             "motor": MOTOR_09,
             "fields": {"pwm_freq": 1, "en_spreadcycle": 0, "tpwmthrs": 0,
                        "pwm_autoscale": 1}}
        self.assertIn("not judged", dc.propose(d)["rows"][-1]["reason"])
        dc.findings(d)

    def test_toff_changes_only_where_the_rule_is_broken(self):
        def new(dtype, toff, tbl=2):
            return dc.propose({"type": dtype, "fields": {
                "toff": toff, "tbl": tbl, "hstrt": 5, "hend": 2}})["fields"].get("toff")
        # at the edge of the band (a note in the findings): left alone
        for dtype, toffs in (("tmc2209", (2, 6, 7)), ("tmc5160", (2, 7)),
                             ("tmc2240", (1, 2, 4))):
            for t in toffs:
                f, _ = dc.findings({"type": dtype, "fields": {"toff": t, "tbl": 2}})
                self.assertFalse([x for x in f if x["level"] == dc.WARN], (dtype, t))
                self.assertIsNone(new(dtype, t), (dtype, t))
        # plainly outside (a warning): the nearest value inside, not mid-band
        self.assertEqual(new("tmc2209", 1), 3)
        self.assertEqual(new("tmc5160", 1), 3)
        self.assertEqual(dc.nearest_toff("tmc2209", 1, (16000., 30000.)), 3)
        self.assertEqual(dc.nearest_toff("tmc2209", 14, (16000., 30000.)), 5)
        # slow decay so long that the whole estimate lies below the band
        self.assertEqual(new("tmc2209", 10), 5)
        self.assertEqual(new("tmc2240", 9), 3)

    def test_only_saveable_options(self):
        d = dict(V02, options=["toff", "hstrt", "hend", "tbl"])     # no semin
        p = dc.propose(d)
        self.assertNotIn("semin", [r["field"] for r in p["rows"]])

    def test_stealthchop_pwm_frequency(self):
        d = {"type": "tmc2209", "run_current": 0.8, "voltage": 24.,
             "motor": {"resistance": 2.4, "inductance": 0.004},
             "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 0, "pwm_freq": 3,
                        "en_spreadcycle": 0, "tpwmthrs": 0, "irun": 20}}
        d["fields"]["pwm_autoscale"] = 1
        p = dc.propose(d)
        # 58.5 kHz is outside 20-50 kHz; the highest inside whose floor is
        # below 0.8 A: pwm_freq 0 (0.63 A), 1 would be 0.94 A
        self.assertEqual(p["fields"].get("pwm_freq"), 0)
        self.assertIn("automatic tuning", [r for r in p["rows"]
                                           if r["field"] == "pwm_freq"][0]["reason"])
        d["fields"]["pwm_autoscale"] = 0
        self.assertNotIn("pwm_freq", dc.propose(d)["fields"])
        self.assertLess(dc.stealth_low_limit("tmc2209", 2, 0, 24., 2.4), 0.8)
        self.assertGreater(dc.stealth_low_limit("tmc2209", 2, 1, 24., 2.4), 0.8)


class Capabilities(unittest.TestCase):
    def cap(self, dtype, word):
        return [c for c in dc.capabilities(dtype) if word in c["what"]][0]

    def test_limits_are_named(self):
        self.assertFalse(self.cap("tmc2208", "Stall detection")["yes"])
        self.assertFalse(self.cap("tmc2208", "CoolStep")["yes"])
        self.assertTrue(self.cap("tmc2209", "Stall detection")["yes"])
        self.assertIn("StealthChop", self.cap("tmc2209", "Stall detection")["why"])
        self.assertFalse(self.cap("tmc2209", "High-speed")["yes"])
        self.assertFalse(self.cap("tmc2130", "read-back")["yes"])
        self.assertTrue(self.cap("tmc2130", "StealthChop (quiet")["yes"])
        self.assertFalse(self.cap("tmc5262", "StealthChop (quiet")["yes"])
        self.assertFalse(self.cap("tmc2660", "StealthChop (quiet")["yes"])
        self.assertFalse(self.cap("tmc2660", "Stall detection")["yes"])
        self.assertTrue(self.cap("tmc2240", "supply voltage")["yes"])
        self.assertFalse(self.cap("tmc5160", "supply voltage")["yes"])
        self.assertTrue(self.cap("tmc5160", "tpfd")["yes"])
        for dtype in dc.KLIPPER_OPTIONS:
            for c in dc.capabilities(dtype):
                if not c["yes"]:
                    self.assertTrue(c["why"], (dtype, c))      # never without a reason

    def test_every_klipper_driver_is_covered(self):
        from motioncal import drivers
        self.assertEqual(sorted(dc.KLIPPER_OPTIONS), sorted(drivers.DRIVERS))
        self.assertEqual(sorted(dc.CHIPS), sorted(drivers.DRIVERS))

    def test_labels(self):
        # 0.40.3: no "run / not run on a real printer" label for any driver
        # type, known or not; the function and the names stay importable
        for dtype in sorted(dc.CHIPS) + ["tmc9999", None, ""]:
            self.assertEqual(dc.tested_label(dtype), "", dtype)
        self.assertEqual(dc.UNTESTED, "")
        self.assertEqual(dc.TESTED, {})


if __name__ == "__main__":
    unittest.main()
