"""The driver report and MOTIONCAL_DRIVER_SET / MOTIONCAL_DRIVER_MOTOR, run
through the real Klipper module (klippy_extras/motioncal.py) with stand-ins
for Klipper's objects: what is sent to the driver, what goes on the waiting
list, and what is handed to SAVE_CONFIG."""
import importlib.util
import os
import shutil
import tempfile
import types
import unittest

from motioncal import cfgsave, driver_report as dr, drivercalc as dc, motors

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_drv", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)

LIST_MOTOR = {"name": "test-42-0.9", "maker": "Test", "resistance": 1.4,
              "inductance": 0.002, "holding_torque": 0.44, "max_current": 2.0,
              "steps_per_rev": 400, "source": "https://example.invalid/ds.pdf",
              "note": ""}


class CmdError(Exception):
    pass


class Gcmd:
    error = CmdError

    def __init__(self, **kw):
        self.p = {k.upper(): str(v) for k, v in kw.items()}
        self.out = []

    def get(self, k, default=CmdError):
        if k in self.p:
            return self.p[k]
        if default is CmdError:
            raise CmdError("missing " + k)
        return default

    def get_int(self, k, default=CmdError, **kw):
        v = self.get(k, default)
        return v if v is default else int(v)

    def respond_info(self, m):
        self.out.append(m)


class Fields:
    def __init__(self, vals):
        self.v = dict(vals)

    def lookup_register(self, f, default=None):
        return "REG" if f in self.v else default

    def get_field(self, f, *a):
        return self.v[f]


class Tmc:
    def __init__(self, vals, run, hold=None, temp=None):
        self.fields = Fields(vals)
        self.run, self.hold, self.temp = run, hold, temp

    def get_status(self, t=None):
        return {"run_current": self.run, "hold_current": self.hold,
                "temperature": self.temp}


class Cfg:
    def __init__(self, settings):
        self.settings, self.sets = settings, []

    def get_status(self, t):
        return {"settings": self.settings}

    def set(self, section, option, value):
        self.sets.append((section, option, value))


class Printer:
    def __init__(self, objs, cfgfile):
        self.objs, self.cfgfile = objs, cfgfile
        self.command_error = CmdError

    def lookup_object(self, name, default=CmdError):
        if name in self.objs:
            return self.objs[name]
        if default is CmdError:
            raise CmdError("no " + name)
        return default

    def get_start_args(self):
        return {"config_file": self.cfgfile}


class Gcode:
    def __init__(self, printer):
        self.printer, self.sent = printer, []
        self.refuse = None

    def run_script_from_command(self, s):
        self.sent.append(s)
        if s.startswith("SET_TMC_FIELD"):
            kv = dict(x.split("=") for x in s.split()[1:])
            if self.refuse == kv["FIELD"]:
                raise CmdError("field refused")
            tmc = [o for n, o in self.printer.objs.items()
                   if n.endswith(" " + kv["STEPPER"]) and n.startswith("tmc")][0]
            tmc.fields.v[kv["FIELD"]] = int(kv["VALUE"])


V02_FIELDS = {"mres": 3, "toff": 1, "hstrt": 7, "hend": 7, "tbl": 1,
              "en_spreadcycle": 1, "tpwmthrs": 1048575, "tcoolthrs": 500,
              "irun": 22, "ihold": 22, "semin": 2, "seimin": 1, "semax": 4,
              "sgthrs": 0, "pwm_freq": 2, "multistep_filt": 1}
# the same driver with a CoolStep that really acts: StealthChop and a threshold
COOL_FIELDS = dict(V02_FIELDS, en_spreadcycle=0, tpwmthrs=0)
OPTS_2209 = {"driver_" + f: 0 for f in dc.KLIPPER_OPTIONS["tmc2209"]}
OPTS_2209.update({"driver_toff": 3, "driver_hstrt": 5, "driver_hend": 0,
                  "driver_tbl": 2, "driver_multistep_filt": 1,
                  "driver_pwm_freq": 2, "run_current": 0.7})


class Base(unittest.TestCase):
    """A CoreXY printer shaped like the Voron 0.2 of 21 Dec 2026: TMC2209 on
    X and Y, both under TMC Autotune (toff 1, tbl 1, semin 2 in SpreadCycle,
    where CoolStep cannot act). FIELDS = COOL_FIELDS gives the same printer
    in StealthChop, where CoolStep is active."""
    AUTOTUNE = True
    FIELDS = V02_FIELDS

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cfgfile = os.path.join(self.tmp, "printer.cfg")
        with open(self.cfgfile, "w") as f:
            f.write("[tmc2209 stepper_x]\nrun_current: 0.7\n\n"
                    "[tmc2209 stepper_y]\nrun_current: 0.7\n\n" + (
                        "[autotune_tmc stepper_x]\nmotor: some-motor\n\n"
                        "[autotune_tmc stepper_y]\nmotor: some-motor\n"
                        if self.AUTOTUNE else ""))
        settings = {"tmc2209 stepper_x": dict(OPTS_2209),
                    "tmc2209 stepper_y": dict(OPTS_2209)}
        if self.AUTOTUNE:
            settings["autotune_tmc stepper_x"] = {"motor": "some-motor"}
            settings["autotune_tmc stepper_y"] = {"motor": "some-motor"}
        self.cfg = Cfg(settings)
        objs = {"configfile": self.cfg,
                "tmc2209 stepper_x": Tmc(self.FIELDS, 0.7),
                "tmc2209 stepper_y": Tmc(self.FIELDS, 0.7)}
        self.printer = Printer(objs, self.cfgfile)
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.printer = self.printer
        ml.gcode = Gcode(self.printer)
        ml.reactor = types.SimpleNamespace(monotonic=lambda: 0.)
        ml.data_dir = os.path.join(self.tmp, "MotionCal")
        ml.settings = {}
        ml.changes = None
        self.notes = []
        ml.web = types.SimpleNamespace(task=None, note=self.notes.append, stage="",
                                       _busy_reason=lambda: None)
        st = {"rotation_distance": 40., "full_steps_per_rotation": 400,
              "microsteps": 32, "gear_ratio": 1.}
        ml.info = {"kinematics": "corexy", "axes": {"x": {}, "y": {}},
                   "steppers": {
                       "stepper_x": dict(st, driver={"section": "tmc2209 stepper_x",
                                                     "type": "tmc2209",
                                                     "run_current": 0.7}),
                       "stepper_y": dict(st, driver={"section": "tmc2209 stepper_y",
                                                     "type": "tmc2209",
                                                     "run_current": 0.7}),
                       "stepper_z": dict(st, driver=None)}}
        self.ml = ml
        self._get = motors.get
        motors.get = lambda n: dict(LIST_MOTOR) if str(n).lower() == LIST_MOTOR[
            "name"] else self._get(n)

    def tearDown(self):
        motors.get = self._get
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fields(self, name):
        return self.printer.objs["tmc2209 " + name].fields.v

    def pending(self):
        return cfgsave.pending_load(self.ml.data_dir)


class Report(Base):
    def test_report_reads_and_changes_nothing(self):
        before = dict(self.fields("stepper_x"))
        rep = dr.report(self.ml)
        self.assertEqual(rep["order"], ["stepper_x", "stepper_y"])
        self.assertEqual(rep["others"], ["stepper_z"])
        r = rep["motors"]["stepper_x"]
        self.assertEqual(r["type"], "tmc2209")
        self.assertTrue(r["autotune"])
        self.assertEqual(r["counts"]["warn"], 2)
        self.assertEqual(r["coolstep_state"], "idle")
        self.assertIn("SpreadCycle", r["coolstep_why"])
        self.assertEqual(r["proposal"]["fields"], {"toff": 3})
        self.assertEqual(r["voltage_source"], "assumed")
        self.assertEqual(r["mode"], "SpreadCycle")
        self.assertEqual(r["tested"], "")          # 0.40.3: key stays, always empty
        self.assertNotIn("real printer", "\n".join(dr.text(r)))
        self.assertEqual(self.fields("stepper_x"), before)
        self.assertEqual(self.ml.gcode.sent, [])
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.cfg.sets, [])

    def test_console_text(self):
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        t = g.out[0]
        self.assertIn("stepper_x: tmc2209", t)
        self.assertIn("[warn] toff 1 is used with too short a blank time", t)
        self.assertIn("Source: TMC2209 datasheet rev. 1.09", t)
        self.assertIn("MotionCal would set: toff 1 -> 3\n", t)
        self.assertIn("[note] semin is set but CoolStep cannot act", t)
        self.assertIn("cannot: High-speed mode", t)
        with self.assertRaises(CmdError):
            dr.cmd_report(self.ml, Gcmd(stepper="stepper_z"))

    def test_no_hysteresis_formula_on_a_driver_that_is_not_a_tmc2660(self):
        # 0.40.1: the TMC2660 formula is for TMC2660 drivers only. With a
        # motor chosen and even when asked for, a TMC2209 gets no figure, no
        # hint, no tick box and no hysteresis in the proposal.
        self.printer.objs["motioncal_driver stepper_x"] = types.SimpleNamespace(
            get_status=lambda: {"motor": LIST_MOTOR["name"]})
        for hy in (False, True):
            r = dr.report(self.ml, "stepper_x", hysteresis=hy)["motors"]["stepper_x"]
            self.assertEqual(r["proposal"]["fields"], {"toff": 3}, hy)
            self.assertFalse(r["hysteresis"])
            self.assertFalse(r["hysteresis_formula"])
            self.assertIsNone(r["proposal"]["hysteresis"])
            self.assertEqual([f for f in r["findings"] if "ysteresis" in f["title"]], [])
            h = [s for s in r["skipped"] if s["what"] == "Hysteresis"]
            self.assertEqual(len(h), 1, r["skipped"])
            self.assertIn("no hysteresis formula for this driver", h[0]["why"])
            self.assertIn("around 4 normally fits", h[0]["why"])
            self.assertIn("Yours is 12 now", h[0]["why"])
            everything = str(r["findings"]) + str(r["skipped"]) + str(r["proposal"])
            self.assertNotIn("2660", everything)
        # the badge counts findings only: the same with and without a motor
        del self.printer.objs["motioncal_driver stepper_x"]
        bare = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(bare["counts"], r["counts"])
        t = "\n".join(dr.text(bare))
        self.assertNotIn("2660", t)
        self.assertIn("no hysteresis formula for this driver", t)

    def test_a_tmc2660_keeps_the_formula_and_its_tick_box(self):
        self.ml.info["steppers"]["stepper_x"]["driver"]["type"] = "tmc2660"
        self.fields("stepper_x").update(toff=4, tbl=2, hstrt=3, hend=3, cs=31)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertTrue(r["hysteresis_formula"])
        # Klipper has no clock for this chip, so the figure cannot be worked
        # out on a real one: the card says so instead of guessing
        self.assertTrue(any("lower-limit formula" in s["what"] and "clock" in s["why"]
                            for s in r["skipped"]), r["skipped"])
        self.assertFalse([s for s in r["skipped"] if s["what"] == "Hysteresis"])

    def test_set_by_others_is_named(self):
        self.fields("stepper_x")["faststandstill"] = 1
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["proposal"]["set_by_others"], ["faststandstill"])

    def test_motor_from_section_and_unknown_name(self):
        self.printer.objs["motioncal_driver stepper_x"] = types.SimpleNamespace(
            get_status=lambda: {"motor": LIST_MOTOR["name"], "voltage": 24.,
                                "coolstep": False})
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["motor"]["name"], LIST_MOTOR["name"])
        self.assertEqual(r["motor_source"], "printer.cfg")
        self.assertEqual(r["voltage_source"], "printer.cfg")
        # the hysteresis line does not depend on the motor (0.40.1)
        h = [s for s in r["skipped"] if "ysteresis" in s["what"]]
        self.assertEqual(len(h), 1, r["skipped"])
        self.assertNotIn("choose the motor", h[0]["why"])
        self.printer.objs["motioncal_driver stepper_x"] = types.SimpleNamespace(
            get_status=lambda: {"motor": "no-such-motor"})
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNone(r["motor"])
        self.assertIn("not in MotionCal's motor list", r["motor_problem"])

    def test_measured_voltage_of_a_tmc2240(self):
        tmc = self.printer.objs["tmc2209 stepper_x"]
        tmc.fields.v["adc_vsupply"] = 0
        tmc.fields.get_field = lambda f, *a: (a[0] if a else tmc.fields.v[f])
        tmc.mcu_tmc = types.SimpleNamespace(get_register=lambda n: 2497)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["voltage_source"], "measured")
        self.assertAlmostEqual(r["voltage"], 2497 * 0.009732, places=3)

    # -- driver temperature (0.40.1) ---------------------------------------
    # What Klipper v0.14 and Kalico bleeding-edge-v2 answer for a TMC2240
    # (tmc.py, TMCCommandHelper.get_status + TMCErrorCheck.get_status; the
    # two are the same in both): the temperature is there only while the
    # periodic driver check runs, that is while the motor is switched on.
    STATUS_MOTOR_OFF = {"mcu_phase_offset": None, "phase_offset_position": None,
                        "run_current": 1.4, "hold_current": 0.52,
                        "drv_status": None, "temperature": None}
    STATUS_MOTOR_ON = {"mcu_phase_offset": 12, "phase_offset_position": 0.1,
                       "run_current": 1.4, "hold_current": 0.52,
                       "drv_status": {"cs_actual": 31}, "temperature": 41.37}

    def _as_2240(self, status, raw=None, fail=False):
        tmc = self.printer.objs["tmc2209 stepper_x"]
        self.ml.info["steppers"]["stepper_x"]["driver"]["type"] = "tmc2240"
        tmc.fields.v["adc_vsupply"] = 0
        tmc.fields.v["adc_temp"] = 0
        tmc.fields.get_field = lambda f, *a: (a[0] if a else tmc.fields.v[f])
        tmc.get_status = lambda t=None: dict(status)
        asked = []

        def get_register(name):
            asked.append(name)
            if fail and name == "ADC_TEMP":
                raise CmdError("Unable to read tmc spi 'stepper_x' register ADC_TEMP")
            return {"ADC_VSUPPLY_AIN": 2487, "ADC_TEMP": raw}[name]
        tmc.mcu_tmc = types.SimpleNamespace(get_register=get_register)
        return asked

    def test_temperature_from_the_firmware_while_the_motor_is_on(self):
        asked = self._as_2240(self.STATUS_MOTOR_ON, raw=2353)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertAlmostEqual(r["temperature"], 41.37)
        self.assertIsNone(r["temperature_note"])
        self.assertNotIn("ADC_TEMP", asked)             # no extra read needed

    def test_temperature_read_from_the_driver_while_the_motor_is_off(self):
        # the SecKit on 21 Dec 2026: supply voltage shown, no temperature
        asked = self._as_2240(self.STATUS_MOTOR_OFF, raw=2353)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["voltage_source"], "measured")
        # both firmwares' own conversion: (adc - 2038) / 7.7
        self.assertAlmostEqual(r["temperature"], (2353 - 2038) / 7.7, places=1)
        self.assertIsNone(r["temperature_note"])
        self.assertEqual(asked, ["ADC_VSUPPLY_AIN", "ADC_TEMP"])
        self.assertIn("driver temperature 41 C", "\n".join(dr.text(r)))
        # kept for 30 s: the page asks again every few seconds
        dr.report(self.ml, "stepper_x")
        self.assertEqual(asked, ["ADC_VSUPPLY_AIN", "ADC_TEMP"])

    def test_temperature_is_not_read_while_something_runs(self):
        asked = self._as_2240(self.STATUS_MOTOR_OFF, raw=2353)
        self.ml.web._busy_reason = lambda: "a print is active"
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(asked, [])
        self.assertIsNone(r["temperature"])
        self.assertEqual(r["temperature_note"], "not read while the printer is busy")
        self.assertIn("driver temperature: not read while the printer is busy",
                      "\n".join(dr.text(r)))
        # a reading taken before the print started is still shown during it
        self.ml.web._busy_reason = lambda: None
        self.ml.__dict__.pop("_drv_volt", None)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNotNone(r["temperature"])
        self.ml.web._busy_reason = lambda: "a print is active"
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNotNone(r["temperature"])
        self.assertEqual(asked.count("ADC_TEMP"), 1)

    def test_temperature_says_why_it_is_missing(self):
        self._as_2240(self.STATUS_MOTOR_OFF, fail=True)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNone(r["temperature"])
        self.assertEqual(r["temperature_note"], "the driver did not answer")
        # a TMC2240 module without the register: the firmware does not offer it
        self.ml.__dict__.pop("_drv_temp", None)
        del self.printer.objs["tmc2209 stepper_x"].fields.v["adc_temp"]
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["temperature_note"], "not reported by this firmware")
        # a nonsense reading is not shown as a temperature
        self.ml.__dict__.pop("_drv_temp", None)
        self._as_2240(self.STATUS_MOTOR_OFF, raw=0)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNone(r["temperature"])
        self.assertIn("cannot be right", r["temperature_note"])

    def test_a_nonsense_value_from_the_firmware_is_not_shown_either(self):
        # Klipper's batch mode answers every register with 0: -264.68 C
        self._as_2240(dict(self.STATUS_MOTOR_ON, temperature=-264.68), raw=2353)
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertIsNone(r["temperature"])
        self.assertIn("cannot be right", r["temperature_note"])

    def test_console_report_reads_although_its_own_command_holds_the_mutex(self):
        # 0.40.0's console report never showed a supply voltage: the busy
        # check saw the report's own G-code command
        asked = self._as_2240(self.STATUS_MOTOR_OFF, raw=2353)
        self.ml.web._busy_reason = lambda: "another G-code command is running"
        g = Gcmd(stepper="stepper_x")
        dr.cmd_report(self.ml, g)
        t = "\n".join(g.out)
        self.assertEqual(asked, ["ADC_VSUPPLY_AIN", "ADC_TEMP"])
        self.assertIn("supply voltage 24.2 V (measured by the driver)", t)
        self.assertIn("driver temperature 41 C", t)
        self.assertNotIn("_drv_console", self.ml.__dict__)      # only for the command
        # the dashboard's own request still does not read while a command runs
        self.ml.__dict__.pop("_drv_volt", None)
        self.ml.__dict__.pop("_drv_temp", None)
        del asked[:]
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(asked, [])
        self.assertEqual(r["temperature_note"], "not read while the printer is busy")

    def test_console_report_does_not_read_while_moving_or_printing(self):
        for setup in ("moving", "printing", "task"):
            self.tearDown()
            self.setUp()
            asked = self._as_2240(self.STATUS_MOTOR_OFF, raw=2353)
            self.ml.web._busy_reason = lambda: "another G-code command is running"
            if setup == "moving":
                self.ml.web._moving = lambda: True
            elif setup == "printing":
                self.printer.objs["print_stats"] = types.SimpleNamespace(
                    get_status=lambda t: {"state": "printing"})
            else:
                self.ml.web.task = "phase calibration"
            g = Gcmd(stepper="stepper_x")
            dr.cmd_report(self.ml, g)
            self.assertEqual(asked, [], setup)
            self.assertIn("driver temperature: not read while the printer is busy",
                          "\n".join(g.out), setup)

    def test_drivers_without_the_sensor_show_nothing(self):
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]     # a TMC2209
        self.assertIsNone(r["temperature"])
        self.assertIsNone(r["temperature_note"])

    def test_no_register_read_while_something_runs(self):
        tmc = self.printer.objs["tmc2209 stepper_x"]
        tmc.fields.v["adc_vsupply"] = 0
        asked = []
        tmc.mcu_tmc = types.SimpleNamespace(
            get_register=lambda n: asked.append(n) or 2497)
        self.ml.web._busy_reason = lambda: "a print is active"
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(asked, [])
        self.assertEqual(r["voltage_source"], "assumed")


class ReportActive(Base):
    FIELDS = COOL_FIELDS

    def test_active_coolstep_is_a_warning_and_is_switched_off(self):
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["coolstep_state"], "active")
        self.assertIn("CoolStep is active", [f["title"] for f in r["findings"]
                                             if f["level"] == "warn"])
        self.assertEqual(r["proposal"]["fields"], {"toff": 3, "semin": 0})
        sp = {x["field"]: x["text"] for x in r["speeds"]}
        self.assertEqual(sp["tcoolthrs"], "9.4 mm/s")

    def test_only_what_klipper_can_save_is_proposed(self):
        del self.cfg.settings["tmc2209 stepper_x"]["driver_semin"]
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["proposal"]["fields"], {"toff": 3})

    def test_coolstep_override(self):
        r = dr.report(self.ml, "stepper_x", coolstep=True)["motors"]["stepper_x"]
        self.assertNotIn("semin", r["proposal"]["fields"])
        self.assertEqual(r["proposal"]["fields"].get("seimin"), 0)


class Motor(Base):
    def test_options(self):
        o = dr.motor_options({"MOTOR": "TEST-42-0.9"})
        self.assertEqual(o, {"motor": LIST_MOTOR["name"]})
        o = dr.motor_options({"RESISTANCE": "1.5", "INDUCTANCE": "0.0028",
                              "STEPS": "200", "VOLTAGE": "48", "COOLSTEP": "0"})
        self.assertEqual(o, {"motor": "custom", "resistance": 1.5,
                             "inductance": 0.0028, "steps_per_revolution": 200,
                             "voltage": 48.0, "coolstep": 0})
        for bad in ({"MOTOR": "nope"}, {"INDUCTANCE": "2.8"},          # mH typed as H
                    {"RESISTANCE": "abc"}, {"STEPS": "48", "RESISTANCE": "1"},
                    {"MOTOR": "test-42-0.9", "RESISTANCE": "1"}, {"VOLTAGE": "240"},
                    {"MOTOR": "custom"}, {}):
            with self.assertRaises(ValueError, msg=str(bad)):
                dr.motor_options(bad)

    def test_resolve(self):
        self.assertEqual(dr.resolve_motor({}), (None, None))
        rec, why = dr.resolve_motor({"motor": "custom", "resistance": 2.0})
        self.assertEqual(rec["resistance"], 2.0)
        self.assertIsNone(rec["inductance"])
        rec, why = dr.resolve_motor({"resistance": 2.0, "inductance": 0.003})
        self.assertEqual(rec["name"], "custom")

    def test_motor_goes_on_the_waiting_list_and_is_used_at_once(self):
        g = Gcmd(stepper="stepper_x", motor="test-42-0.9", voltage="24", queue=1)
        dr.cmd_motor(self.ml, g)
        p = self.pending()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["kind"], "motor")
        self.assertEqual(p[0]["section"], "motioncal_driver stepper_x")
        self.assertEqual(p[0]["options"], {"motor": "test-42-0.9", "voltage": 24.0})
        self.assertEqual(self.ml.gcode.sent, [])                # nothing in the driver
        r = dr.report(self.ml, "stepper_x")["motors"]["stepper_x"]
        self.assertEqual(r["motor_source"], "waiting to be saved")
        self.assertIn("hstrt", [x["field"] for x in r["proposal"]["rows"]])
        rec = cfgsave.load(self.ml.data_dir)
        self.assertEqual(rec["state"], cfgsave.APPLIED)
        self.assertTrue(rec["queued"])

    def test_voltage_alone_keeps_the_motor(self):
        dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", motor="test-42-0.9"))
        dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", voltage="48"))
        self.assertEqual(self.pending()[0]["options"],
                         {"motor": "test-42-0.9", "voltage": 48.0})
        dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", resistance="2.0"))
        self.assertEqual(self.pending()[0]["options"],
                         {"motor": "custom", "resistance": 2.0, "voltage": 48.0})

    def test_motor_is_saved_with_the_list(self):
        dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", resistance="1.4",
                                   inductance="0.002", steps="400"))
        self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(req="r1"))
        self.assertIn(("motioncal_driver stepper_x", "motor", "custom"), self.cfg.sets)
        self.assertIn(("motioncal_driver stepper_x", "inductance", "0.002"),
                      self.cfg.sets)
        self.assertEqual(self.ml.gcode.sent, ["SAVE_CONFIG"])
        rec = cfgsave.load(self.ml.data_dir)
        self.assertEqual(rec["state"], cfgsave.SAVING)
        self.assertEqual(rec["want"]["motioncal_driver stepper_x"]["resistance"], 1.4)
        # what Klipper reports after the restart matches what was asked
        have = {"motioncal_driver stepper_x": {"motor": "custom", "resistance": 1.4,
                                               "inductance": 0.002,
                                               "steps_per_revolution": 400}}
        self.assertEqual(cfgsave.differences(rec["want"], have), [])

    def test_coolstep_choice_reads_back_as_klipper_reports_it(self):
        want = {"motioncal_driver stepper_x": dr.motor_options({"COOLSTEP": "1"})}
        have = {"motioncal_driver stepper_x": {"coolstep": True}}
        self.assertEqual(cfgsave.differences(want, have), [])

    def test_refusals(self):
        for kw in ({"stepper": "stepper_z", "motor": "test-42-0.9"},
                   {"stepper": "stepper_x", "motor": "nope"},
                   {"stepper": "stepper_x"}):
            with self.assertRaises(CmdError):
                dr.cmd_motor(self.ml, Gcmd(**kw))
        self.assertEqual(self.pending(), [])

    def test_section_in_an_included_file_is_refused(self):
        # 0.40.1 (incsave): one included file setting the option is no longer
        # a refusal (the line is commented out at the save, after asking);
        # two included files setting it still is, because MotionCal does not
        # pick one. tests/test_cfgsave_includes.py covers the new path.
        for name in ("motors.cfg", "motors2.cfg"):
            with open(os.path.join(self.tmp, name), "w") as f:
                f.write("[motioncal_driver stepper_x]\nmotor: something\n")
        with open(self.cfgfile, "a") as f:
            f.write("\n[include motors.cfg]\n[include motors2.cfg]\n")
        with self.assertRaises(CmdError) as e:
            dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", motor="test-42-0.9"))
        self.assertIn("included file", str(e.exception))


class SetAsFound(Base):
    def test_only_the_off_time_changes_on_the_voron_02(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1))
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=3"])
        self.assertEqual(self.fields("stepper_x")["semin"], 2)

    def test_hysteresis_parameter_is_refused_on_other_drivers(self):
        # 0.40.1: HYSTERESIS=1 is for the TMC2660 only
        dr.cmd_motor(self.ml, Gcmd(stepper="stepper_x", motor="test-42-0.9"))
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1))
        self.assertEqual((self.fields("stepper_x")["hstrt"],
                          self.fields("stepper_x")["hend"]), (7, 7))
        self.fields("stepper_x")["toff"] = 1            # as found again
        self.ml.gcode.sent[:] = []
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, hysteresis=1))
        self.assertIn("HYSTERESIS=1 is for TMC2660 drivers only", str(e.exception))
        self.assertIn("measured driver test", str(e.exception))
        self.assertIn("nothing changed", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])
        f = self.fields("stepper_x")
        self.assertEqual((f["toff"], f["hstrt"], f["hend"]), (1, 7, 7))
        # a list with one such motor in it is refused as a whole
        with self.assertRaises(CmdError):
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x,stepper_y", confirm=1,
                                     hysteresis=1))
        self.assertEqual(self.ml.gcode.sent, [])
        # HYSTERESIS=0 is the same as leaving it out
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, hysteresis=0))
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=3"])

    def test_hysteresis_parameter_is_taken_on_a_tmc2660(self):
        self.ml.info["steppers"]["stepper_x"]["driver"]["type"] = "tmc2660"
        self.fields("stepper_x").update(toff=4, tbl=2, hstrt=3, hend=3, cs=31)
        try:
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, hysteresis=1))
        except CmdError as e:                   # other refusals are not this test's
            self.assertNotIn("TMC2660 drivers only", str(e))


class Set(Base):
    FIELDS = COOL_FIELDS

    def test_needs_confirm_and_autotune_choice(self):
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", queue=1))
        self.assertIn("CONFIRM=1", str(e.exception))
        self.assertIn("this changes driver settings. Read MOTIONCAL_DRIVER_REPORT first",
                      str(e.exception))
        self.assertNotIn("real printer", str(e.exception))      # 0.40.3
        with self.assertRaises(CmdError) as e:      # autotune would undo a save
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", queue=1, confirm=1))
        self.assertIn("AUTOTUNE_OFF=1", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])
        self.assertEqual(self.fields("stepper_x")["toff"], 1)

    def test_until_restart(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, req="t1"))
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=3",
                          "SET_TMC_FIELD STEPPER=stepper_x FIELD=semin VALUE=0"])
        self.assertEqual(self.fields("stepper_x")["toff"], 3)
        self.assertEqual(self.fields("stepper_y")["toff"], 1)   # not asked for
        self.assertEqual(self.pending(), [])
        rec = cfgsave.load(self.ml.data_dir)
        self.assertEqual((rec["state"], rec["queued"], rec["req"]),
                         (cfgsave.APPLIED, False, "t1"))
        # now nothing is left to change
        g = Gcmd(stepper="stepper_x", confirm=1)
        dr.cmd_set(self.ml, g)
        self.assertIn("already as MotionCal would set it", g.out[-1])

    def test_queue_both_then_put_back(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x,stepper_y", confirm=1, queue=1,
                                 autotune_off=1))
        p = self.pending()
        self.assertEqual([i["key"] for i in p], ["driver:stepper_x", "driver:stepper_y"])
        self.assertEqual(p[0]["tuned"], {"toff": 3, "semin": 0})
        self.assertEqual(p[0]["before"], {"toff": 1, "semin": 2})
        self.assertTrue(p[0]["autotune_off"])
        self.assertIn("TMC autotune off", p[0]["title"])
        # nothing written to any file yet
        self.assertIn("[autotune_tmc stepper_x]", open(self.cfgfile).read())
        self.assertEqual(self.cfg.sets, [])
        self.ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        self.assertEqual(self.fields("stepper_x")["toff"], 1)
        self.assertEqual(self.fields("stepper_x")["semin"], 2)
        self.assertEqual(self.fields("stepper_y")["toff"], 1)
        self.assertEqual(self.pending(), [])

    def test_save_switches_autotune_off_and_keeps_its_other_values(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, save=1,
                                 autotune_off=1, req="s1"))
        sets = {(s, o): v for s, o, v in self.cfg.sets}
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_toff")], "3")
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_semin")], "0")
        # what autotune had set and MotionCal does not change stays as it is
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_hstrt")], "7")
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_hend")], "7")
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_tbl")], "1")
        self.assertEqual(sets[("tmc2209 stepper_x", "driver_seimin")], "1")
        self.assertEqual(self.ml.gcode.sent[-1], "SAVE_CONFIG")
        text = open(self.cfgfile).read()
        self.assertIn(cfgsave.OFF_MARK + "[autotune_tmc stepper_x]", text)
        self.assertIn("\n[autotune_tmc stepper_y]", text)       # untouched
        self.assertEqual(len(os.listdir(os.path.join(self.ml.data_dir,
                                                     cfgsave.BACKUPS))), 1)
        rec = cfgsave.load(self.ml.data_dir)
        self.assertEqual((rec["state"], rec["req"]), (cfgsave.SAVING, "s1"))
        self.assertEqual(rec["want"]["tmc2209 stepper_x"]["driver_toff"], 3)
        self.assertEqual(self.pending(), [])

    def test_driver_that_does_not_take_a_field(self):
        self.ml.gcode.refuse = "semin"
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1))
        self.assertIn("NOT changed", str(e.exception))
        self.assertEqual(cfgsave.load(self.ml.data_dir)["state"], cfgsave.FAILED)
        self.assertEqual(self.pending(), [])

    def test_after_a_measured_tune_the_first_before_is_kept(self):
        # (0.44.1: toff 4, as toff 1 with this driver's tbl 1 is now refused)
        self.ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=4, hstrt=4,
                                                hend=3, queue=1, autotune_off=1))
        self.assertEqual(self.pending()[0]["before"], {"toff": 1, "hstrt": 7, "hend": 7})
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, queue=1,
                                 autotune_off=1))
        p = self.pending()
        self.assertEqual(len(p), 1)
        self.assertEqual(p[0]["before"], {"toff": 1, "hstrt": 7, "hend": 7,
                                          "semin": 2})
        # 0.44.0 (finding 26): both changes are kept (0.44.1: with toff 4 the
        # proposal leaves toff alone, so the applied toff stays)
        self.assertEqual(p[0]["tuned"], {"toff": 4, "hstrt": 4, "hend": 3,
                                         "semin": 0})

    def test_included_file_blocks_a_save(self):
        # 0.40.1 (incsave): only a setting that two included files set still
        # blocks; one included file is handled at the save (see
        # tests/test_cfgsave_includes.py)
        for name in ("drv.cfg", "drv2.cfg"):
            with open(os.path.join(self.tmp, name), "w") as f:
                f.write("[tmc2209 stepper_x]\ndriver_SEMIN: 2\n")
        with open(self.cfgfile, "a") as f:
            f.write("\n[include drv.cfg]\n[include drv2.cfg]\n")
        with self.assertRaises(CmdError) as e:
            dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, queue=1,
                                     autotune_off=1))
        self.assertIn("included file", str(e.exception))
        self.assertEqual(self.ml.gcode.sent, [])


class NoAutotune(Base):
    AUTOTUNE = False
    FIELDS = COOL_FIELDS

    def test_save_without_autotune(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x", confirm=1, save=1))
        sets = {(s, o): v for s, o, v in self.cfg.sets}
        self.assertEqual(sets, {("tmc2209 stepper_x", "driver_toff"): "3",
                                ("tmc2209 stepper_x", "driver_semin"): "0"})
        self.assertEqual(self.ml.gcode.sent[-1], "SAVE_CONFIG")

    def test_measured_tune_still_works_as_before(self):
        self.ml.cmd_MOTIONCAL_DRIVER_APPLY(Gcmd(stepper="stepper_x", toff=3, hstrt=4,
                                                hend=3, queue=1))
        self.assertEqual(self.ml.gcode.sent,
                         ["SET_TMC_FIELD STEPPER=stepper_x FIELD=toff VALUE=3",
                          "SET_TMC_FIELD STEPPER=stepper_x FIELD=hstrt VALUE=4",
                          "SET_TMC_FIELD STEPPER=stepper_x FIELD=hend VALUE=3"])
        self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        sets = {(s, o): v for s, o, v in self.cfg.sets}
        self.assertEqual(sets, {("tmc2209 stepper_x", "driver_toff"): "3",
                                ("tmc2209 stepper_x", "driver_hstrt"): "4",
                                ("tmc2209 stepper_x", "driver_hend"): "3"})


class CoreXYPair(Base):
    """0.41.0: on CoreXY the X and Y motors both drive both axes, so their
    drivers should be set alike; one warning lists what differs."""

    def test_alike_is_no_warning(self):
        rep = dr.report(self.ml)
        pair = rep["pair"]
        self.assertEqual(pair["level"], dc.OK)
        self.assertEqual(pair["motors"], ["stepper_x", "stepper_y"])
        self.assertEqual(pair["differences"], [])
        self.assertEqual(pair["not_compared"], [])
        self.assertEqual(dr.pair_text(pair), [])
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        self.assertNotIn("set differently", g.out[0])

    def test_one_warning_lists_every_difference_in_plain_words(self):
        y = self.fields("stepper_y")
        y.update(toff=3, hend=2, mres=4, intpol=1, en_spreadcycle=0, tpwmthrs=0)
        self.fields("stepper_x")["intpol"] = 0
        self.printer.objs["tmc2209 stepper_y"].run = 0.9
        self.ml.info["steppers"]["stepper_y"]["microsteps"] = 16
        before = dict(y)
        pair = dr.report(self.ml)["pair"]
        self.assertEqual(pair["level"], dc.WARN)
        self.assertEqual(pair["title"],
                         "The CoreXY motors' drivers are set differently")
        self.assertEqual([x["key"] for x in pair["differences"]],
                         ["run_current", "microsteps", "interpolate", "mode",
                          "toff", "hend"])
        text = pair["text"]
        self.assertIn("stepper_x and stepper_y differ in run current: "
                      "stepper_x 0.70 A, stepper_y 0.90 A; microsteps: "
                      "stepper_x 32, stepper_y 16; interpolation to 256 "
                      "microsteps: stepper_x off, stepper_y on; chopper mode: "
                      "stepper_x SpreadCycle, stepper_y StealthChop; chopper "
                      "off time (toff): stepper_x 1, stepper_y 3; hysteresis "
                      "end (hend): stepper_x 7, stepper_y 2.", text)
        self.assertIn("On CoreXY both motors drive both axes", text)
        self.assertIn("can come from the drivers instead of the belts", text)
        self.assertEqual(text.count("differ in"), 1)       # one warning
        # reading it changed nothing
        self.assertEqual(self.fields("stepper_y"), before)
        self.assertEqual(self.ml.gcode.sent, [])
        # and the console says it once, after the motors
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        self.assertEqual(g.out[0].count("[warn] The CoreXY motors' drivers "
                                        "are set differently."), 1)

    def test_a_cartesian_printer_gets_no_comparison(self):
        self.fields("stepper_y")["toff"] = 5
        self.printer.objs["tmc2209 stepper_y"].run = 1.2
        for kin in ("cartesian", "limited_cartesian", "hybrid_corexy",
                    "corexz", "delta", None):
            self.ml.info["kinematics"] = kin
            self.assertIsNone(dr.report(self.ml)["pair"], kin)
        g = Gcmd()
        dr.cmd_report(self.ml, g)
        self.assertNotIn("set differently", g.out[0])
        # Kalico's limited_corexy is CoreXY
        self.ml.info["kinematics"] = "limited_corexy"
        self.assertEqual(dr.report(self.ml)["pair"]["level"], dc.WARN)

    def test_asked_for_one_motor(self):
        self.fields("stepper_y")["tbl"] = 2
        pair = dr.report(self.ml, "stepper_x")["pair"]
        self.assertEqual([x["key"] for x in pair["differences"]], ["tbl"])
        self.assertEqual(pair["differences"][0]["values"],
                         {"stepper_x": "1", "stepper_y": "2"})

    def test_currents_a_hundredth_apart_count_as_the_same(self):
        self.printer.objs["tmc2209 stepper_y"].run = 0.705
        self.assertEqual(dr.report(self.ml)["pair"]["level"], dc.OK)
        self.printer.objs["tmc2209 stepper_y"].run = 0.72
        self.assertEqual([x["key"] for x in
                          dr.report(self.ml)["pair"]["differences"]],
                         ["run_current"])

    def test_the_stealthchop_limit_counts_only_where_stealthchop_is_on(self):
        # SpreadCycle on both: tpwmthrs is not in use, so it is not compared
        self.fields("stepper_y")["tpwmthrs"] = 400
        self.assertEqual(dr.report(self.ml)["pair"]["level"], dc.OK)
        for n in ("stepper_x", "stepper_y"):
            self.fields(n)["en_spreadcycle"] = 0
        self.fields("stepper_x")["tpwmthrs"] = 200
        pair = dr.report(self.ml)["pair"]
        self.assertEqual([x["key"] for x in pair["differences"]], ["tpwmthrs"])
        # review of 0.41.0 (D2): the register's raw value was shown. It is
        # a step time; the user gets the speed it stands for
        vals = pair["differences"][0]["values"]
        self.assertRegex(vals["stepper_x"], r"^below \d+(\.\d)? mm/s$")
        self.assertRegex(vals["stepper_y"], r"^below \d+(\.\d)? mm/s$")
        slow = lambda v: float(v.split()[1])
        self.assertAlmostEqual(slow(vals["stepper_x"]) / slow(vals["stepper_y"]),
                               2., delta=0.15)      # half the step time
        self.assertIn("differ in where StealthChop is used (tpwmthrs): "
                      "stepper_x %s, stepper_y %s." % (vals["stepper_x"],
                                                       vals["stepper_y"]),
                      pair["text"])
        self.assertNotIn("200", pair["text"])
        self.assertNotIn("400", pair["text"])
        # always against standstill only: in words, never 0 and 1048575
        self.fields("stepper_x")["tpwmthrs"] = 0
        self.fields("stepper_y")["tpwmthrs"] = 1048575
        pair = dr.report(self.ml)["pair"]
        by = {x["key"]: x["values"] for x in pair["differences"]}
        self.assertEqual(by["tpwmthrs"], {"stepper_x": "at every speed",
                                          "stepper_y": "at standstill only"})
        self.assertEqual(by["mode"]["stepper_y"],
                         "SpreadCycle, StealthChop at standstill")
        self.assertNotIn("1048575", pair["text"])
        # the same register value on both is no difference, whatever the words
        self.fields("stepper_x")["tpwmthrs"] = 1048575
        self.assertEqual(dr.report(self.ml)["pair"]["level"], dc.OK)

    def test_a_threshold_whose_speed_is_not_known(self):
        d = {"type": "tmc2209", "fields": {"tpwmthrs": 300, "en_spreadcycle": 0}}
        self.assertEqual(dr.stealth_range(d), "below a speed that could not "
                         "be worked out (register value 300)")

    def test_a_motor_without_a_readable_driver_is_named_not_compared(self):
        st = self.ml.info["steppers"]
        st["stepper_x1"] = dict(st["stepper_x"], driver=None)
        pair = dr.report(self.ml)["pair"]
        self.assertEqual(pair["motors"], ["stepper_x", "stepper_y"])
        self.assertEqual(pair["not_compared"], ["stepper_x1"])
        # one readable X/Y motor alone: nothing to compare
        st["stepper_y"]["driver"] = None
        self.ml._driver_of = lambda n: (_ for _ in ()).throw(ValueError("no")) \
            if n != "stepper_x" else ("tmc2209 stepper_x",
                                      self.printer.objs["tmc2209 stepper_x"].fields)
        self.assertIsNone(dr.report(self.ml)["pair"])


class PairPure(unittest.TestCase):
    def d(self, **kw):
        base = {"type": "tmc5160", "run_current": 1.2, "microsteps": 16,
                "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 3, "tpfd": 4,
                           "intpol": 1, "en_pwm_mode": 0, "tpwmthrs": 0}}
        fields = dict(base["fields"], **kw.pop("fields", {}))
        return dict(base, fields=fields, **kw)

    def test_four_motors_all_against_each_other(self):
        got = {"stepper_x": self.d(), "stepper_x1": self.d(),
               "stepper_y": self.d(), "stepper_y1": self.d(fields={"tpfd": 0})}
        pair = dr.pair_differences("corexy", got)
        self.assertEqual(pair["motors"], ["stepper_x", "stepper_x1",
                                          "stepper_y", "stepper_y1"])
        self.assertEqual(len(pair["differences"]), 1)
        self.assertIn("stepper_x, stepper_x1, stepper_y and stepper_y1 differ "
                      "in passive fast decay (tpfd): stepper_x 4, stepper_x1 4, "
                      "stepper_y 4, stepper_y1 0.", pair["text"])

    def test_another_driver_type_is_named_and_only_shared_fields_compared(self):
        other = {"type": "tmc2209", "run_current": 1.2, "microsteps": 16,
                 "fields": {"toff": 3, "tbl": 2, "hstrt": 5, "hend": 3,
                            "intpol": 1, "en_spreadcycle": 1,
                            "tpwmthrs": 1048575}}
        pair = dr.pair_differences("corexy", {"stepper_x": self.d(),
                                              "stepper_y": other})
        self.assertEqual([x["key"] for x in pair["differences"]], ["type"])
        # review of 0.41.0 (D1): one list in the line, not two with the
        # same comma ("stepper_x TMC5160, TMC2160, stepper_y TMC2209, ...")
        self.assertIn("driver type: stepper_x TMC5160 or TMC2160, stepper_y "
                      "TMC2209 or TMC2226.", pair["text"])
        self.assertEqual(pair["differences"][0]["values"],
                         {"stepper_x": "TMC5160 or TMC2160",
                          "stepper_y": "TMC2209 or TMC2226"})
        # tpfd is on one of the two only: left out, and said so
        self.assertEqual([x["key"] for x in pair["skipped"]], ["tpfd"])

    def test_alike_says_what_was_compared_and_what_was_not(self):
        # review of 0.41.0 (D3): "have the same ... chopper timing" was said
        # also when a field could not be read on one of the drivers
        pair = dr.pair_differences("corexy", {"stepper_x": self.d(),
                                              "stepper_y": self.d()})
        self.assertEqual(pair["level"], dc.OK)
        self.assertEqual(pair["skipped"], [])
        self.assertEqual(pair["title"], "The CoreXY motors' drivers are set alike")
        self.assertEqual(pair["text"], "stepper_x and stepper_y have the same "
                         "driver type, run current, microsteps, interpolation "
                         "to 256 microsteps, chopper mode and chopper timing "
                         "(toff, tbl, hstrt, hend, tpfd).")
        short = self.d()
        del short["fields"]["hend"]             # could not be read
        del short["fields"]["intpol"]
        pair = dr.pair_differences("corexy", {"stepper_x": self.d(),
                                              "stepper_y": short})
        self.assertEqual(pair["level"], dc.OK)
        self.assertEqual([x["key"] for x in pair["skipped"]],
                         ["interpolate", "hend"])
        self.assertEqual(pair["title"], "The CoreXY motors' drivers are set "
                         "alike as far as they could be compared")
        self.assertIn("chopper mode and chopper timing (toff, tbl, hstrt, "
                      "tpfd).", pair["text"])
        self.assertNotIn("interpolation to 256 microsteps, chopper",
                         pair["text"])
        self.assertIn("Not compared, because not every one of these drivers "
                      "has it or it could not be read: interpolation to 256 "
                      "microsteps, hysteresis end (hend).", pair["text"])
        self.assertNotIn("hend", pair["compared"])
        # a field no driver of the pair has is simply not part of it
        a, b = self.d(), self.d()
        del a["fields"]["tpfd"], b["fields"]["tpfd"]
        pair = dr.pair_differences("corexy", {"stepper_x": a, "stepper_y": b})
        self.assertEqual(pair["skipped"], [])
        self.assertIn("chopper timing (toff, tbl, hstrt, hend).", pair["text"])

    def test_only_x_and_y_motors_count(self):
        for name, yes in (("stepper_x", True), ("stepper_y1", True),
                          ("stepper_x12", True), ("stepper_z", False),
                          ("stepper_xy", False), ("extruder", False),
                          ("stepper_x_left", False), (None, False)):
            self.assertEqual(dr.is_xy_motor(name), yes, name)
        got = {"stepper_x": self.d(), "stepper_y": self.d(),
               "stepper_z": self.d(run_current=0.4), "extruder": self.d(type="tmc2209")}
        self.assertEqual(dr.pair_differences("corexy", got)["level"], dc.OK)

    def test_unread_values_are_left_out_not_reported(self):
        a, b = self.d(), self.d(run_current=None, microsteps=None)
        del b["fields"]["intpol"], b["fields"]["hend"]
        pair = dr.pair_differences("corexy", {"stepper_x": a, "stepper_y": b})
        self.assertEqual(pair["level"], dc.OK)
        self.assertNotIn("None", pair["text"])


class Pure(unittest.TestCase):
    def test_build_shape_for_every_driver(self):
        for dtype in dc.KLIPPER_OPTIONS:
            fl = dict(dc.KLIPPER_DEFAULTS[dtype], semin=0, irun=20, mres=4)
            r = dr.build({"stepper": "stepper_x", "section": dtype + " stepper_x",
                          "type": dtype, "fields": fl, "run_current": 1.0,
                          "voltage": 24., "voltage_source": "assumed",
                          "rotation_distance": 40., "full_steps": 200,
                          "microsteps": 16, "gear_ratio": 1.})
            self.assertEqual(r["type"], dtype)
            self.assertTrue(r["capabilities"])
            self.assertEqual(r["tested_ok"], dtype in ("tmc2240", "tmc5160"))
            self.assertEqual(r["tested"], "", dtype)
            t = dr.text(r)
            self.assertTrue(t)
            # the first line names the motor and the driver and ends there
            self.assertEqual(t[0], "stepper_x: %s (%s)" % (dtype, dc.CHIPS[dtype]))
            self.assertNotIn("real printer", "\n".join(t))
            self.assertEqual(r["proposal"]["fields"], {}, dtype)

    def test_titles(self):
        self.assertEqual(dr.set_title("stepper_x", {"toff": 3, "semin": 0}, True),
                         "stepper_x: MotionCal driver settings (toff 3, semin 0); "
                         "TMC autotune off")
        self.assertEqual(dr.motor_title("stepper_x", {"motor": "custom",
                                                      "resistance": 1.5,
                                                      "inductance": 0.0028}),
                         "stepper_x: custom motor (1.5 ohm, 2.8 mH)")
        self.assertEqual(dr.motor_title("stepper_y", {"voltage": 48.0, "coolstep": 0}),
                         "stepper_y: 48 V, CoolStep off")


if __name__ == "__main__":
    unittest.main()
