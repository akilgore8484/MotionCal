"""0.40.1: the extruder's driver and motor on the Drivers tab.

What is checked here:
* discovery finds [extruder] and its TMC section, also in an included file,
  and keeps it apart from the motion motors;
* nothing that lists motion motors, and nothing a calibration result depends
  on (the fingerprint), sees the extruder;
* the driver report shows the extruder with filament speeds and flow, leaves
  out the rules that belong to a motion axis and says so;
* the motor picker's command, MOTIONCAL_DRIVER_SET and the take-over from
  TMC Autotune work with STEPPER=extruder through the same waiting list.

The stand-ins for Klipper's objects are those of tests/test_driver_report.py.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import importlib.util
import math
import os
import re
import shutil
import tempfile
import types
import unittest

from motioncal import cfgsave, discovery, driver_report as dr, drivercalc as dc, motors

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
_spec = importlib.util.spec_from_file_location(
    "mc_test_driver_report_for_extruder", os.path.join(HERE, "test_driver_report.py"))
base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(base)
ext, Gcmd, Tmc, Cfg, Printer, Gcode, CmdError = (
    base.ext, base.Gcmd, base.Tmc, base.Cfg, base.Printer, base.Gcode, base.CmdError)

ORBITER = "ldo-36sth20-1004ahg(xh)"
# A small direct-drive extruder on a toolhead board's TMC2209, set as its
# maker's sheet says: SpreadCycle, toff 4, tbl 0, hstrt 7, hend 6, 0.85 A
EXT_FIELDS = {"mres": 4, "toff": 4, "hstrt": 7, "hend": 6, "tbl": 0,
              "en_spreadcycle": 1, "tpwmthrs": 1048575, "tcoolthrs": 0,
              "irun": 25, "ihold": 2, "semin": 0, "seimin": 0, "semax": 0,
              "sgthrs": 0, "pwm_freq": 1, "pwm_autoscale": 1, "intpol": 1,
              "multistep_filt": 1}
OPTS_EXT = {"driver_" + f: 0 for f in dc.KLIPPER_OPTIONS["tmc2209"]}
OPTS_EXT.update({"driver_toff": 4, "driver_hstrt": 7, "driver_hend": 6,
                 "driver_tbl": 0, "run_current": 0.85, "sense_resistor": 0.1})

PRINTER_CFG = """\
[include nitehawk-36.cfg]

[printer]
kinematics: corexy
max_velocity: 300
max_accel: 5000

[stepper_x]
step_pin: PB0
rotation_distance: 40
microsteps: 32
full_steps_per_rotation: 400
position_max: 120

[tmc2209 stepper_x]
uart_pin: PB1
run_current: 0.7

[stepper_y]
step_pin: PB2
rotation_distance: 40
microsteps: 32
full_steps_per_rotation: 400
position_max: 120

[tmc2209 stepper_y]
uart_pin: PB3
run_current: 0.7

[stepper_z]
step_pin: PB4
rotation_distance: 8
microsteps: 16
position_max: 120

[motioncal_driver stepper_x]
motor: some-motor

[motioncal_driver stepper_y]
motor: some-motor
"""
TOOLBOARD_CFG = """\
[mcu nhk]
serial: /dev/serial/by-id/usb-Klipper_rp2040_nhk

[extruder]
step_pin: nhk:gpio23
dir_pin: nhk:gpio24
enable_pin: !nhk:gpio25
heater_pin: nhk:gpio9
sensor_pin: nhk:gpio29
sensor_type: Generic 3950
rotation_distance: 4.69
microsteps: 16
full_steps_per_rotation: 200
nozzle_diameter: 0.400
filament_diameter: 1.75
min_temp: 0
max_temp: 290
control: pid
pid_Kp: 26
pid_Ki: 1.3
pid_Kd: 131

[tmc2209 extruder]
uart_pin: nhk:gpio0
tx_pin: nhk:gpio1
interpolate: true
run_current: 0.85
sense_resistor: 0.100
stealthchop_threshold: 0
"""


def settings_from(tmp, printer_cfg=PRINTER_CFG, toolboard=TOOLBOARD_CFG):
    with open(os.path.join(tmp, "printer.cfg"), "w") as f:
        f.write(printer_cfg)
    if toolboard is not None:
        with open(os.path.join(tmp, "nitehawk-36.cfg"), "w") as f:
            f.write(toolboard)
    return discovery.load_config(os.path.join(tmp, "printer.cfg"))[0]


class Found(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_extruder_and_its_driver_in_an_included_file_are_found(self):
        info = discovery.discover(settings_from(self.tmp))
        e = info["extruders"]["extruder"]
        self.assertEqual(e["kind"], "extruder")
        self.assertEqual(e["driver"]["section"], "tmc2209 extruder")
        self.assertEqual(e["driver"]["type"], "tmc2209")
        self.assertAlmostEqual(e["driver"]["run_current"], 0.85)
        # read from the config, never assumed
        self.assertAlmostEqual(e["driver"]["sense_resistor"], 0.100)
        self.assertAlmostEqual(e["mm_per_rev"], 4.69)
        self.assertAlmostEqual(e["filament_diameter"], 1.75)
        self.assertAlmostEqual(e["nozzle_diameter"], 0.4)
        self.assertEqual(info["extruders_not_covered"], [])

    def test_gear_ratio_gives_filament_per_motor_turn(self):
        tb = TOOLBOARD_CFG.replace("rotation_distance: 4.69",
                                   "rotation_distance: 35.5\ngear_ratio: 7.5:1")
        e = discovery.discover(settings_from(self.tmp, toolboard=tb))["extruders"]["extruder"]
        self.assertAlmostEqual(e["gear_ratio"], 7.5)
        self.assertAlmostEqual(e["mm_per_rev"], 35.5 / 7.5)
        self.assertAlmostEqual(e["electrical_period_mm"], 4 * 35.5 / (200 * 7.5))

    def test_what_is_not_covered_is_listed_with_the_reason(self):
        extra = ("\n[extruder1]\nstep_pin: PC1\nrotation_distance: 22\n"
                 "\n[extruder_stepper feeder]\nstep_pin: PC2\nrotation_distance: 22\n")
        info = discovery.discover(settings_from(self.tmp, PRINTER_CFG + extra))
        self.assertEqual(sorted(info["extruders"]), ["extruder"])
        names = {x["name"]: x["why"] for x in info["extruders_not_covered"]}
        self.assertEqual(sorted(names), ["extruder1", "extruder_stepper feeder"])
        self.assertIn("first extruder only", names["extruder1"])
        self.assertIn("extra extruder motor", names["extruder_stepper feeder"])

    def test_extruder_without_a_motor_of_its_own(self):
        tb = TOOLBOARD_CFG.replace("step_pin: nhk:gpio23\n", "")
        info = discovery.discover(settings_from(self.tmp, toolboard=tb))
        self.assertEqual(info["extruders"], {})
        self.assertIn("no step_pin", info["extruders_not_covered"][0]["why"])

    def test_extruder_without_a_tmc_driver(self):
        tb = TOOLBOARD_CFG.split("[tmc2209 extruder]")[0]
        info = discovery.discover(settings_from(self.tmp, toolboard=tb))
        self.assertIsNone(info["extruders"]["extruder"]["driver"])

    def test_no_extruder_at_all(self):
        info = discovery.discover(settings_from(self.tmp, PRINTER_CFG.replace(
            "[include nitehawk-36.cfg]\n", ""), toolboard=None))
        self.assertEqual(info["extruders"], {})
        self.assertEqual(info["extruders_not_covered"], [])

    def test_names(self):
        for n in ("extruder", "extruder1", "extruder12", "extruder_stepper feeder"):
            self.assertTrue(discovery.is_extruder_name(n), n)
        for n in ("stepper_x", "stepper_z1", "extruders", "my_extruder"):
            self.assertFalse(discovery.is_extruder_name(n), n)


class NotAMotionMotor(unittest.TestCase):
    """The extruder must not turn up where MotionCal lists motion motors, and
    nothing about it may make a calibration result stale."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def info(self, **kw):
        return discovery.discover(settings_from(self.tmp, **kw))

    def test_every_list_of_motion_motors_is_without_it(self):
        info = self.info()
        self.assertEqual(sorted(info["steppers"]), ["stepper_x", "stepper_y", "stepper_z"])
        self.assertEqual(sorted(info["axes"]), ["x", "y", "z"])
        self.assertNotIn("extruder", info["motors"])
        fp = discovery.fingerprint(info)
        for group in ("mechanics", "drivers", "motors"):
            self.assertNotIn("extruder", repr(fp["detail"][group]), group)

    def test_warnings_and_missing_are_the_same_with_and_without_an_extruder(self):
        a = self.info()
        b = self.info(printer_cfg=PRINTER_CFG.replace("[include nitehawk-36.cfg]\n", ""),
                      toolboard=None)
        self.assertEqual(a["warnings"], b["warnings"])
        self.assertEqual(a["missing"], b["missing"])

    def test_nothing_about_the_extruder_makes_a_result_stale(self):
        plain = PRINTER_CFG.replace("[include nitehawk-36.cfg]\n", "")
        fp0 = discovery.fingerprint(self.info(printer_cfg=plain, toolboard=None))
        variants = {
            "an extruder appears": {},
            "its motor is chosen": {"printer_cfg": PRINTER_CFG + (
                "\n[motioncal_driver extruder]\nmotor: %s\n" % ORBITER)},
            "its driver is set differently": {"toolboard": TOOLBOARD_CFG.replace(
                "run_current: 0.85", "run_current: 0.6\ndriver_TOFF: 3\n"
                "stealthchop_threshold: 999999")},
            "its gearing changes": {"toolboard": TOOLBOARD_CFG.replace(
                "rotation_distance: 4.69", "rotation_distance: 7.71")},
        }
        for what, kw in variants.items():
            ch = discovery.detect_changes(fp0, discovery.fingerprint(self.info(**kw)))
            self.assertEqual((ch["changed"], ch["stale"], ch["disable_phase_correction"]),
                             ([], [], False), what)

    def test_the_extruders_motor_is_kept_apart_from_the_motion_motors(self):
        info = self.info(printer_cfg=PRINTER_CFG + (
            "\n[motioncal_driver extruder]\nmotor: %s\n" % ORBITER))
        self.assertEqual(info["extruder_motors"], {"extruder": ORBITER})
        self.assertEqual(sorted(info["motors"]), ["stepper_x", "stepper_y"])

    def test_only_the_drivers_tab_code_reads_the_extruder_entry(self):
        """Every other feature builds its motor list from info["steppers"] or
        from the kinematics' own steppers (Klipper never puts an extruder
        there). This guards against a later edit that starts reading
        info["extruders"] somewhere that lists motion motors."""
        allowed = {"discovery.py", "driver_report.py",
                   "exp_extruder.py"}      # the extruder's own tests (Experimental)
        key = re.compile(r"""["']extruders["']""")
        hits = []
        for root, _, files in os.walk(os.path.join(REPO, "motioncal")):
            for fn in files:
                if fn.endswith(".py") and fn not in allowed:
                    with open(os.path.join(root, fn)) as f:
                        if key.search(f.read()):
                            hits.append(fn)
        self.assertEqual(hits, [])
        with open(os.path.join(REPO, "klippy_extras", "motioncal.py")) as f:
            src = f.read()
        body = src[src.index("    def _driver_of(self, name):"):]
        body = body[:body.index("\n    def ", 10)]
        self.assertEqual(len(key.findall(src)), len(key.findall(body)),
                         "klippy_extras/motioncal.py reads info['extruders'] "
                         "outside _driver_of")
        self.assertEqual(len(key.findall(body)), 1)


class Base(unittest.TestCase):
    """The CoreXY printer of tests/test_driver_report.py (TMC2209 on X and Y)
    with an extruder on a toolhead board's TMC2209, both extruder sections in
    an included file."""
    AUTOTUNE = False
    FIELDS = EXT_FIELDS
    EXTRA_INFO = ()

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfgfile = os.path.join(self.tmp, "printer.cfg")
        raw = settings_from(self.tmp, PRINTER_CFG + (
            "\n[autotune_tmc extruder]\nmotor: %s\n" % ORBITER if self.AUTOTUNE else ""))
        settings = {"tmc2209 stepper_x": dict(base.OPTS_2209),
                    "tmc2209 stepper_y": dict(base.OPTS_2209),
                    "tmc2209 extruder": dict(OPTS_EXT)}
        if self.AUTOTUNE:
            settings["autotune_tmc extruder"] = {"motor": ORBITER}
        self.cfg = Cfg(settings)
        objs = {"configfile": self.cfg,
                "tmc2209 stepper_x": Tmc(base.V02_FIELDS, 0.7),
                "tmc2209 stepper_y": Tmc(base.V02_FIELDS, 0.7),
                "tmc2209 extruder": Tmc(self.FIELDS, 0.85, 0.1)}
        self.printer = Printer(objs, self.cfgfile)
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.printer = self.printer
        ml.gcode = Gcode(self.printer)
        ml.reactor = types.SimpleNamespace(monotonic=lambda: 0.)
        ml.data_dir = os.path.join(self.tmp, "MotionCal")
        ml.settings = raw
        ml.changes = None
        ml.web = types.SimpleNamespace(task=None, note=lambda *a: None, stage="",
                                       _busy_reason=lambda: None)
        ml.info = discovery.discover(raw)
        for x in self.EXTRA_INFO:
            ml.info["extruders_not_covered"].append(dict(x))
        self.ml = ml

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fields(self):
        return self.printer.objs["tmc2209 extruder"].fields.v

    def pending(self):
        return cfgsave.pending_load(self.ml.data_dir)

    def card(self, **kw):
        return dr.report(self.ml, **kw)["motors"]["extruder"]


class Report(Base):
    def test_the_extruder_has_a_card_after_the_motion_motors(self):
        rep = dr.report(self.ml)
        self.assertEqual(rep["order"], ["stepper_x", "stepper_y", "extruder"])
        self.assertEqual(rep["others"], ["stepper_z"])      # motion motors only
        self.assertEqual(rep["not_covered"], [])
        self.assertEqual(rep["motors"]["extruder"]["kind"], "extruder")
        self.assertEqual(rep["motors"]["stepper_x"]["kind"], "motion")
        self.assertEqual(self.ml.gcode.sent, [])            # reading changes nothing
        self.assertEqual(self.cfg.sets, [])

    def test_card_holds_what_the_driver_has(self):
        r = self.card()
        self.assertEqual(r["section"], "tmc2209 extruder")
        self.assertEqual(r["mode"], "SpreadCycle")
        self.assertAlmostEqual(r["run_current"], 0.85)
        self.assertAlmostEqual(r["hold_current"], 0.1)      # as it is, no advice
        self.assertEqual({n["field"]: n["value"] for n in r["now"]}["toff"], 4)
        self.assertEqual(r["tested"], "")          # 0.40.3: key stays, always empty
        self.assertFalse(r["tested_ok"])
        self.assertNotIn("hold", " ".join(f["title"].lower() for f in r["findings"]))

    def test_feed_per_motor_turn_is_arithmetic_from_the_config(self):
        x = self.card()["extruder"]
        self.assertAlmostEqual(x["mm_per_rev"], 4.69)
        self.assertAlmostEqual(x["mm3_per_rev"], 4.69 * math.pi * 1.75 ** 2 / 4.)
        self.assertAlmostEqual(x["steps_per_mm"], 200 * 16 / 4.69)
        self.assertAlmostEqual(x["mm_per_full_step"], 4.69 / 200)
        self.assertIsNone(dr.report(self.ml)["motors"]["stepper_x"]["extruder"])

    def test_rules_of_a_motion_axis_are_left_out_and_named(self):
        r = self.card()
        caps = [c["what"] for c in r["capabilities"]]
        self.assertNotIn("Phase correction", caps)
        self.assertNotIn("Stall detection for sensorless homing", caps)
        self.assertIn("StealthChop (quiet mode)", caps)
        what = [x["what"] for x in r["not_applied"]]
        for w in ("Phase correction", "A required chopper mode",
                  "Sensorless homing and stall detection", "CoolStep", "Speeds"):
            self.assertIn(w, what)
        x = dr.report(self.ml)["motors"]["stepper_x"]
        self.assertEqual(x["not_applied"], [])
        self.assertIn("Phase correction", [c["what"] for c in x["capabilities"]])
        text = " ".join(f["title"] + f["text"] for f in r["findings"])
        self.assertNotIn("phase correction", text.lower())
        self.assertNotIn("homing", text.lower())

    def test_the_makers_settings_break_no_rule(self):
        r = self.card()
        self.assertEqual(r["counts"]["warn"], 0, r["findings"])
        self.assertEqual(r["proposal"]["fields"], {})
        hyst = [s for s in r["skipped"] if s["what"] == "Hysteresis"][0]
        self.assertIn("extruder driver tune", hyst["why"])
        self.assertNotIn("measured driver test", hyst["why"])

    def test_console_report(self):
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        out = g.out[0]
        self.assertIn("extruder: tmc2209", out)
        self.assertIn("4.69 mm of filament per motor turn", out)
        self.assertIn("speeds below are filament speeds", out)
        self.assertIn("not applied to an extruder: Phase correction; A required "
                      "chopper mode; Sensorless homing and stall detection; CoolStep "
                      "(the Drivers tab says why)", out)
        # SpreadCycle: no StealthChop hint (0.40.2)
        self.assertNotIn("StealthChop is on for the extruder", out)
        self.assertIn("run current 0.85 A", out)
        g = Gcmd(stepper="extruder")
        dr.cmd_report(self.ml, g)
        self.assertTrue(g.out[0].startswith("extruder: tmc2209"))
        self.assertNotIn("stepper_x", g.out[0])

    def test_driver_info_for_the_dialogs(self):
        di = self.ml.driver_info("extruder")
        self.assertEqual(di["section"], "tmc2209 extruder")
        self.assertEqual(di["live"], {"toff": 4, "hstrt": 7, "hend": 6})
        # the motors a measured X/Y tune is offered for stay X and Y
        self.assertEqual(self.ml._tunable_motors(), ["stepper_x", "stepper_y"])
        self.assertEqual(self.ml.driver_info("stepper_x")["others"], ["stepper_y"])


class NotCovered(Base):
    EXTRA_INFO = ({"name": "extruder1", "why": "MotionCal shows the first extruder only"},)

    def test_listed_in_the_report_and_on_the_console(self):
        rep = dr.report(self.ml)
        self.assertEqual([x["name"] for x in rep["not_covered"]], ["extruder1"])
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        self.assertIn("extruder1: not covered (MotionCal shows the first extruder only)",
                      g.out[0])

    def test_an_extruder_whose_driver_cannot_be_read(self):
        del self.printer.objs["tmc2209 extruder"]
        rep = dr.report(self.ml)
        self.assertEqual(rep["order"], ["stepper_x", "stepper_y"])
        self.assertEqual(rep["others"], ["stepper_z"])
        why = {x["name"]: x["why"] for x in rep["not_covered"]}
        self.assertIn("no TMC driver", why["extruder"])
        with self.assertRaises(CmdError):
            dr.cmd_motor(self.ml, Gcmd(stepper="extruder", motor=ORBITER))
        with self.assertRaises(CmdError):
            dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1))


class StealthAndCoolStep(Base):
    """In StealthChop with a CoolStep threshold: neither is a fault on an
    extruder, and the proposal leaves CoolStep alone."""
    FIELDS = dict(EXT_FIELDS, en_spreadcycle=0, tpwmthrs=0, semin=5, tcoolthrs=4000)

    def test_no_warning_and_nothing_proposed(self):
        r = self.card()
        self.assertEqual(r["mode"], "StealthChop")
        self.assertEqual(r["counts"]["warn"], 0, r["findings"])
        cool = [f for f in r["findings"] if f["title"] == "CoolStep is active"][0]
        self.assertEqual(cool["level"], dc.NOTE)
        self.assertIn("mm/s of filament", cool["text"])
        self.assertIn("mm³/s of flow", cool["text"])
        self.assertIn("gives no advice for or against CoolStep", cool["text"])
        self.assertNotIn("phase correction", cool["text"].lower())
        self.assertNotIn("semin", r["proposal"]["fields"])
        row = [x for x in r["proposal"]["rows"] if x["field"] == "semin"][0]
        self.assertFalse(row["change"])
        self.assertIn("no advice", row["reason"])

    def test_the_same_settings_on_a_motion_motor_stay_a_warning(self):
        self.printer.objs["tmc2209 stepper_x"].fields.v.update(
            en_spreadcycle=0, tpwmthrs=0, semin=5, tcoolthrs=4000)
        x = dr.report(self.ml)["motors"]["stepper_x"]
        cool = [f for f in x["findings"] if f["title"] == "CoolStep is active"][0]
        self.assertEqual(cool["level"], dc.WARN)
        self.assertIn("phase correction", cool["text"])
        self.assertEqual(x["proposal"]["fields"].get("semin"), 0)

    def test_speeds_are_filament_speeds_with_the_flow(self):
        r = self.card()
        sp = {s["field"]: s for s in r["speeds"]}
        self.assertEqual(sp["tpwmthrs"]["text"], "at every speed")
        cool = sp["tcoolthrs"]
        self.assertEqual(cool["what"], "CoolStep above")        # no "stall detection"
        # TSTEP = fCLK / (1/256-microstep rate): 12 MHz, 4.69 mm per turn
        want = 12e6 * (4.69 / (200 * 16)) * (16 / 256.) / 4000
        self.assertAlmostEqual(cool["speed"], want, places=6)
        flow = want * math.pi * 1.75 ** 2 / 4.
        self.assertEqual(cool["text"], "%.1f mm/s of filament (%.1f mm³/s of flow "
                         "with 1.75 mm filament)" % (want, flow))

    def test_stealthchop_current_check_runs_with_the_motor_at_085_a(self):
        self.assertIsNotNone(motors.get(ORBITER), "the motor is in MotionCal's list")
        before = [s["what"] for s in self.card()["skipped"]]
        self.assertTrue(any("lowest current" in w for w in before))
        dr.cmd_motor(self.ml, Gcmd(stepper="extruder", motor=ORBITER))
        r = self.card()
        self.assertEqual(r["motor"]["name"], ORBITER)
        self.assertEqual(r["motor_source"], "waiting to be saved")
        f = [x for x in r["findings"] if "automatic tuning" in x["title"]]
        self.assertEqual(len(f), 1)
        self.assertIn("%.2f ohm" % motors.get(ORBITER)["resistance"], f[0]["text"])
        self.assertFalse(any("lowest current" in s["what"] for s in r["skipped"]))


HINT_TEXT = ("Klipper's documentation says SpreadCycle generally gives more torque "
             "and better positional accuracy, and that StealthChop may or may not be "
             "adequate for an extruder. If the extruder clicks or under-extrudes, "
             "switch to SpreadCycle.")


def stealth_hints(rep):
    return [f for f in rep["findings"]
            if f["title"].startswith("StealthChop is on for the extruder")]


class StealthHintAlways(Base):
    """0.40.2: StealthChop at every speed (stealthchop_threshold: 999999)."""
    FIELDS = dict(EXT_FIELDS, en_spreadcycle=0, tpwmthrs=0)

    def test_a_hint_with_the_agreed_words_and_its_source(self):
        r = self.card()
        self.assertEqual(r["mode"], "StealthChop")
        h = stealth_hints(r)
        self.assertEqual(len(h), 1)
        self.assertEqual(h[0]["title"], "StealthChop is on for the extruder")
        self.assertEqual(h[0]["text"], HINT_TEXT)
        self.assertIn("Klipper's documentation, TMC drivers page", h[0]["source"])
        self.assertIn("docs/TMC_Drivers.md", h[0]["source"])

    def test_it_is_a_hint_not_a_warning(self):
        r = self.card()
        self.assertEqual(stealth_hints(r)[0]["level"], dc.NOTE)
        self.assertEqual(r["counts"]["warn"], 0, r["findings"])
        self.assertGreaterEqual(r["counts"]["note"], 1)

    def test_the_proposal_does_not_touch_the_mode(self):
        r = self.card()
        prop = r["proposal"]
        for f in ("en_spreadcycle", "en_pwm_mode", "tpwmthrs"):
            self.assertNotIn(f, prop["fields"])
            self.assertFalse([x for x in prop["rows"] if x["field"] == f])
        g = Gcmd(stepper="extruder", confirm=1)
        dr.cmd_set(self.ml, g)
        self.assertEqual((self.fields()["en_spreadcycle"], self.fields()["tpwmthrs"]), (0, 0))
        self.assertFalse(any("en_spreadcycle" in c or "tpwmthrs" in c.lower()
                             for c in getattr(self.ml.gcode, "ran", [])))

    def test_on_the_console(self):
        g = Gcmd(stepper="extruder")
        dr.cmd_report(self.ml, g)
        out = g.out[0]
        self.assertIn("[note] StealthChop is on for the extruder. " + HINT_TEXT, out)
        self.assertIn("Source: Klipper's documentation, TMC drivers page", out)
        self.assertIn("mode: StealthChop", out)

    def test_motion_motors_are_untouched(self):
        self.printer.objs["tmc2209 stepper_x"].fields.v.update(en_spreadcycle=0, tpwmthrs=0)
        rep = dr.report(self.ml)
        x = rep["motors"]["stepper_x"]
        self.assertEqual(x["mode"], "StealthChop")
        text = " ".join(f["title"] + " " + f["text"] for f in x["findings"])
        self.assertNotIn("for the extruder", text)
        self.assertNotIn("Klipper's documentation says", text)
        self.assertFalse(any(f.get("source") == dc.SOURCES["klipper_docs"]
                             for f in x["findings"]))
        self.assertEqual(stealth_hints(rep["motors"]["stepper_y"]), [])


class StealthHintBelowAThreshold(Base):
    """StealthChop below a speed threshold (stealthchop_threshold: a few mm/s)."""
    FIELDS = dict(EXT_FIELDS, en_spreadcycle=0, tpwmthrs=200)

    def test_the_hint_names_the_filament_speed_and_the_flow(self):
        r = self.card()
        h = stealth_hints(r)
        self.assertEqual(len(h), 1)
        # TSTEP = fCLK / (1/256-microstep rate): 12 MHz, 4.69 mm per turn
        want = 12e6 * (4.69 / (200 * 16)) * (16 / 256.) / 200
        flow = want * math.pi * 1.75 ** 2 / 4.
        self.assertEqual(h[0]["title"], "StealthChop is on for the extruder below %.1f "
                         "mm/s of filament (%.0f mm³/s of flow with 1.75 mm filament)"
                         % (want, flow))
        self.assertEqual(h[0]["text"], "Above that speed the driver runs SpreadCycle. "
                         + HINT_TEXT)
        self.assertEqual(h[0]["level"], dc.NOTE)
        row = [s for s in r["speeds"] if s["field"] == "tpwmthrs"][0]
        self.assertIn(row["text"], h[0]["title"])      # the card's own figure
        self.assertEqual(r["counts"]["warn"], 0, r["findings"])


class StealthAtStandstillOnly(Base):
    """What Klipper sets up for `stealthchop_threshold: 0` on a TMC2209: the
    gate is open, TPWMTHRS at its largest value. No hint."""
    FIELDS = dict(EXT_FIELDS, en_spreadcycle=0, tpwmthrs=0xfffff)

    def test_no_hint(self):
        r = self.card()
        self.assertEqual(r["mode"], "SpreadCycle, StealthChop at standstill")
        self.assertEqual(stealth_hints(r), [])
        self.assertEqual((r["counts"]["warn"], r["counts"]["note"]), (0, 0), r["findings"])
        g = Gcmd(stepper="extruder")
        dr.cmd_report(self.ml, g)
        self.assertNotIn("StealthChop is on for the extruder", g.out[0])


class SpreadCycleAlways(Base):
    def test_no_hint(self):
        r = self.card()
        self.assertEqual(r["mode"], "SpreadCycle")
        self.assertEqual(stealth_hints(r), [])
        self.assertEqual((r["counts"]["warn"], r["counts"]["note"]), (0, 0), r["findings"])


class PureArithmetic(unittest.TestCase):
    D = {"type": "tmc2209", "kind": "extruder", "microsteps": 16, "full_steps": 200,
         "fields": {"tpwmthrs": 200, "en_spreadcycle": 0, "tcoolthrs": 0}}

    def test_gear_ratio_and_plain_rotation_distance_agree(self):
        a = dc.speeds(dict(self.D, rotation_distance=35.5, gear_ratio=7.5,
                           filament_diameter=1.75))
        b = dc.speeds(dict(self.D, rotation_distance=35.5 / 7.5, gear_ratio=1.,
                           filament_diameter=1.75))
        self.assertAlmostEqual(a[0]["speed"], b[0]["speed"], places=9)
        self.assertEqual(a[0]["text"], b[0]["text"])

    def test_no_flow_without_a_filament_diameter(self):
        s = dc.speeds(dict(self.D, rotation_distance=4.69, gear_ratio=1.))[0]
        self.assertTrue(s["text"].endswith("mm/s of filament"), s["text"])

    def test_flow(self):
        self.assertAlmostEqual(dc.flow(10., 1.75), 10 * math.pi * 1.75 ** 2 / 4.)
        self.assertIsNone(dc.flow(None, 1.75))
        self.assertIsNone(dc.flow(10., None))

    def test_a_motion_motor_keeps_axis_speeds(self):
        d = dict(self.D, kind="motion", rotation_distance=40., gear_ratio=1.)
        s = dc.speeds(d)[0]
        self.assertRegex(s["text"], r"^[\d.]+ mm/s$")
        self.assertNotIn("filament", s["text"])

    def test_stealth_hint_cases(self):
        d = dict(self.D, rotation_distance=4.69, gear_ratio=1., filament_diameter=1.75)
        cases = {"every speed": ({"en_spreadcycle": 0, "tpwmthrs": 0}, True),
                 "no threshold register read": ({"en_spreadcycle": 0}, True),
                 "below a threshold": ({"en_spreadcycle": 0, "tpwmthrs": 200}, True),
                 "standstill only": ({"en_spreadcycle": 0, "tpwmthrs": 0xfffff}, False),
                 "SpreadCycle": ({"en_spreadcycle": 1, "tpwmthrs": 0xfffff}, False),
                 "SPI driver, StealthChop": ({"en_pwm_mode": 1, "tpwmthrs": 0}, True),
                 "SPI driver, standstill": ({"en_pwm_mode": 1, "tpwmthrs": 0xfffff}, False),
                 "SPI driver, SpreadCycle": ({"en_pwm_mode": 0, "tpwmthrs": 0}, False)}
        for what, (fields, want) in cases.items():
            h = dc.extruder_stealth_hint(dict(d, fields=fields))
            self.assertEqual(h is not None, want, what)
            if h:
                self.assertEqual(h["level"], dc.NOTE, what)
            # never for a motion motor
            self.assertIsNone(dc.extruder_stealth_hint(dict(d, kind="motion",
                                                            fields=fields)), what)

    def test_stealth_hint_when_the_speed_cannot_be_worked_out(self):
        d = dict(self.D, gear_ratio=1., filament_diameter=1.75,
                 fields={"en_spreadcycle": 0, "tpwmthrs": 200})     # no rotation_distance
        h = dc.extruder_stealth_hint(d)
        self.assertEqual(h["title"], "StealthChop is on for the extruder below a "
                         "speed threshold")
        self.assertIn("register value 200 (TPWMTHRS)", h["text"])
        self.assertTrue(h["text"].endswith(HINT_TEXT))

    def test_geared_extruder_hint_speaks_of_filament(self):
        d = dict(self.D, rotation_distance=35.5, gear_ratio=7.5,
                 fields={"toff": 4, "tbl": 2, "hstrt": 5, "hend": 3})
        found, _ = dc.findings(d)
        g = [f for f in found if f["title"].startswith("Geared motor")][0]
        self.assertIn("drives the filament through a 7.5:1 gear", g["text"])
        g = [f for f in dc.findings(dict(d, kind="motion"))[0]
             if f["title"].startswith("Geared motor")][0]
        self.assertIn("drives its axis through", g["text"])

    def test_sense_resistor_plays_no_part_in_the_checks(self):
        """0.100 ohm (the toolhead board) or 0.110 ohm: the current the driver
        regulates to is what Klipper reports and the chip holds (irun); the
        report takes both from there, so the same card comes out."""
        d = dict(self.D, rotation_distance=4.69, gear_ratio=1., run_current=0.85,
                 voltage=24., motor=motors.get(ORBITER), options=None,
                 fields=dict(EXT_FIELDS, en_spreadcycle=0, tpwmthrs=0))
        a = dr.build(dict(d, sense_resistor=0.100))
        b = dr.build(dict(d, sense_resistor=0.110))
        self.assertEqual(a["findings"], b["findings"])
        self.assertTrue(any("0.85" in f["text"] or "automatic tuning" in f["title"]
                            for f in a["findings"]))


class Motor(Base):
    def test_motor_goes_on_the_waiting_list_as_its_own_section(self):
        dr.cmd_motor(self.ml, Gcmd(stepper="extruder", motor=ORBITER, req="m1"))
        p = self.pending()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["key"], "motor:extruder")
        self.assertEqual(p[0]["section"], "motioncal_driver extruder")
        self.assertEqual(p[0]["options"], {"motor": ORBITER})
        self.assertEqual(self.ml.gcode.sent, [])        # nothing in the driver changes

    def test_saved_with_the_list(self):
        dr.cmd_motor(self.ml, Gcmd(stepper="extruder", motor=ORBITER))
        self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(req="s1"))
        self.assertIn(("motioncal_driver extruder", "motor", ORBITER), self.cfg.sets)
        self.assertEqual(self.ml.gcode.sent[-1], "SAVE_CONFIG")

    def test_custom_motor_and_voltage(self):
        dr.cmd_motor(self.ml, Gcmd(stepper="extruder", resistance=2.1, inductance=0.0016,
                                   max_current=1.0, steps=200, voltage=24))
        r = self.card()
        self.assertEqual(r["motor"]["name"], "custom")
        self.assertEqual((r["voltage"], r["voltage_source"]), (24.0, "printer.cfg"))


class Set(Base):
    """A setting that breaks a rule of Trinamic's (toff 1 with tbl 1, as TMC
    Autotune left the Voron 0.2's motors): the proposal and its way into the
    driver and the waiting list, for the extruder."""
    FIELDS = dict(EXT_FIELDS, toff=1, tbl=1)

    def test_needs_confirm(self):
        with self.assertRaises(CmdError):
            dr.cmd_set(self.ml, Gcmd(stepper="extruder"))
        self.assertEqual(self.ml.gcode.sent, [])

    def test_hysteresis_parameter_points_at_the_extruders_own_test(self):
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1, hysteresis=1))
        self.assertIn("MOTIONCAL_TUNE_EXTRUDER", str(e.exception))
        self.assertNotIn("MOTIONCAL_TUNE_DRIVER", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])

    def test_until_restart(self):
        self.assertEqual(self.card()["proposal"]["fields"], {"toff": 3})
        dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1))
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=extruder FIELD=toff VALUE=3"])
        self.assertEqual(self.fields()["toff"], 3)
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.cfg.sets, [])

    def test_queue_then_put_back(self):
        dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1, queue=1))
        p = self.pending()
        self.assertEqual([(i["key"], i["tuned"], i["before"]) for i in p],
                         [("driver:extruder", {"toff": 3}, {"toff": 1})])
        self.ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        self.assertEqual(self.fields()["toff"], 1)
        self.assertEqual(self.pending(), [])

    def test_motion_motors_are_not_touched(self):
        dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1, queue=1))
        self.assertTrue(all("STEPPER=extruder " in s for s in self.ml.gcode.sent))
        self.assertEqual(self.printer.objs["tmc2209 stepper_x"].fields.v["toff"], 1)

    def test_the_measured_tunes_command_takes_the_extruder_too(self):
        self.ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="extruder", toff=3, hstrt=4,
                                                hend=2))
        self.assertEqual([self.fields()[f] for f in ("toff", "hstrt", "hend")], [3, 4, 2])


class Autotune(Base):
    AUTOTUNE = True
    FIELDS = dict(EXT_FIELDS, toff=1, tbl=1)

    def test_named_on_the_card(self):
        self.assertTrue(self.card()["autotune"])
        self.assertFalse(dr.report(self.ml)["motors"]["stepper_x"]["autotune"])

    def test_a_save_needs_the_switch_off(self):
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1, queue=1))
        self.assertIn("[autotune_tmc extruder]", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])

    def test_take_over(self):
        """The driver options saved are new ones (driver_TOFF is not in the
        toolhead board's file), so SAVE_CONFIG has nothing to refuse here."""
        dr.cmd_set(self.ml, Gcmd(stepper="extruder", confirm=1, save=1,
                                 autotune_off=1, req="s1"))
        sets = {(s, o): v for s, o, v in self.cfg.sets}
        self.assertEqual(sets[("tmc2209 extruder", "driver_toff")], "3")
        # what autotune had set and MotionCal does not change stays as it is
        self.assertEqual(sets[("tmc2209 extruder", "driver_tbl")], "1")
        self.assertEqual(self.ml.gcode.sent[-1], "SAVE_CONFIG")
        text = open(self.cfgfile).read()
        self.assertIn(cfgsave.OFF_MARK + "[autotune_tmc extruder]", text)
        self.assertEqual(len(os.listdir(os.path.join(self.ml.data_dir,
                                                     cfgsave.BACKUPS))), 1)
        # the toolhead board's file is not touched by this
        with open(os.path.join(self.tmp, "nitehawk-36.cfg")) as f:
            self.assertEqual(f.read(), TOOLBOARD_CFG)


if __name__ == "__main__":
    unittest.main()
