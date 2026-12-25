"""0.44.0, helper A: fixes after the independent check (R2)."""
import importlib.util
import os
import shutil
import tempfile
import types
import unittest

from motioncal import cfgsave, incsave, migrate
import test_cfgsave_includes as T
import test_driver_report as D
from test_0440_A_save import Configfile, Ml

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_r2", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)

REGULAR = """[include steppers.cfg]

[printer]
kinematics: corexy

#MotionCal-off# [autotune_tmc stepper_x]
#MotionCal-off# motor: ldo-42sth48-2004mah

[autotune_tmc stepper_y]
motor: ldo-42sth48-2004mah
"""
BLOCK = """
#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [autotune_tmc stepper_x]
#*# sgt = 2
"""


class OnlyAutotuneInTheBlock(unittest.TestCase):
    """R2 1: nothing else for SAVE_CONFIG, the block holds only the section
    being switched off: Klipper would write nothing, so MotionCal takes the
    block out itself and restarts."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.main = os.path.join(self.tmp, "printer.cfg")
        with open(self.main, "w") as f:
            f.write(REGULAR + BLOCK)
        with open(os.path.join(self.tmp, "steppers.cfg"), "w") as f:
            f.write("[tmc5160 stepper_x]\nrun_current: 1.4\n")
        self.data = os.path.join(self.tmp, "MotionCal")
        os.makedirs(self.data)
        self.ml = Ml(self.main, self.data)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def body(self, gcmd):
        self.ml.inc.remove("autotune_tmc stepper_x")
        incsave.commit(self.ml, gcmd)

    def test_block_taken_out_and_restart(self):
        self.ml.command(self.body)
        self.assertEqual(open(self.main).read(), REGULAR)
        self.assertEqual(self.ml.gcode.restarts, ["restart"])
        self.assertEqual(self.ml.cfg.saves, 0)
        self.assertTrue(any("taken out of the SAVE_CONFIG block" in s for s in self.ml.said))
        self.assertEqual(len(os.listdir(os.path.join(self.data, cfgsave.BACKUPS))), 1)

    def test_put_back_when_the_read_back_differs(self):
        calls = []

        def reader(path):               # reads differently the second time
            calls.append(path)
            return {"printer": {"x": str(len(calls))}}
        self.ml.inc._reader = lambda: reader
        with self.assertRaises(T.CmdError) as cm:
            self.ml.command(self.body)
        self.assertIn("printer.cfg was put back", str(cm.exception))
        self.assertEqual(open(self.main).read(), REGULAR + BLOCK)
        self.assertEqual(self.ml.gcode.restarts, [])
        self.assertTrue(self.ml.cfg.fileconfig.has_section("autotune_tmc stepper_x"))

    def test_block_with_more_is_left_to_klippers_save(self):
        with open(self.main, "a") as f:
            f.write("#*#\n#*# [printer]\n#*# max_accel = 3000\n")
        ml = Ml(self.main, self.data)
        self.ml = ml
        ml.command(self.body)
        text = open(self.main).read()
        self.assertEqual(ml.cfg.saves, 1)
        self.assertNotIn("autotune_tmc stepper_x]\n#*# sgt", text)
        self.assertIn("#*# max_accel = 3000", text)


class StorageErrorBeforeTheSave(D.Base):
    """R2 4: a storage error after autotune was commented out puts it back."""

    def test_autotune_put_back(self):
        orig = cfgsave.finish

        def finish(data_dir, rec, state, *a, **k):
            if state == cfgsave.SAVING:
                raise OSError(28, "No space left on device")
            return orig(data_dir, rec, state, *a, **k)
        before = open(self.cfgfile).read()
        cfgsave.finish = finish
        try:
            with self.assertRaises(D.CmdError) as cm:
                self.ml.cmd_MOTIONCAL_DRIVER_APPLY(D.Gcmd(
                    stepper="stepper_x", toff=3, hstrt=4, hend=2, save=1,
                    autotune_off=1))
        finally:
            cfgsave.finish = orig
        self.assertIn("NOT saved", str(cm.exception))
        self.assertEqual(open(self.cfgfile).read(), before)


class LiveRuns(unittest.TestCase):
    """R2 5: a run id never stays "running" after a failure."""

    def test_new_run_failing_after_the_add(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.data_dir = tempfile.mkdtemp()
        ml.web = types.SimpleNamespace(live_runs=set())
        ml.printer = types.SimpleNamespace(get_start_args=lambda: (_ for _ in ()).throw(
            OSError("x")))
        with self.assertRaises(OSError):
            ml._new_run(["shaper_x"], types.SimpleNamespace(get=lambda k, d=None: d))
        self.assertEqual(ml.web.live_runs, set())

    def test_phase_run_failing_early(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.web = types.SimpleNamespace(live_runs=set(), recount=lambda: None)
        ml._guard = lambda g: True
        ml.phase = types.SimpleNamespace(engine=object())
        ml._check_disk = ml._check_memory = lambda *a: None

        def new_run(tests, gcmd):
            ml.web.live_runs.add("20261225-010101")
            return "/x", {"run_id": "20261225-010101", "warnings": []}
        ml._new_run = new_run

        def boom(*a):
            raise RuntimeError("web.begin failed")
        ml._phase_run_in = boom
        with self.assertRaises(RuntimeError):
            ml._phase_run(types.SimpleNamespace(), "calibration")
        self.assertEqual(ml.web.live_runs, set())


class UnknownBefore(unittest.TestCase):
    def test_unreadable_first_value_stays_unknown(self):
        m = cfgsave.pending_merge(
            {"key": "driver:x", "kind": "driver", "before": {"toff": None, "hstrt": 5},
             "tuned": {"toff": 4, "hstrt": 3}},
            {"key": "driver:x", "kind": "driver", "before": {"toff": 4, "hstrt": 3},
             "tuned": {"toff": 5}})
        self.assertEqual(m["before"], {"toff": None, "hstrt": 5})


class KnownErrors(unittest.TestCase):
    def test_own_messages_show(self):
        saver = incsave.IncludeSaver(types.SimpleNamespace(
            printer=types.SimpleNamespace(command_error=T.CmdError)))
        for exc in (cfgsave.IncludeError("an included file changed meanwhile"),):
            def f(gcmd, exc=exc):
                raise exc
            with self.assertRaises(T.CmdError) as cm:
                saver.wrap(f)(T.Gcmd())
            self.assertEqual(str(cm.exception),
                             "MotionCal: an included file changed meanwhile")


class MigrateAfterService(unittest.TestCase):
    """R2 2: the service or the installer made the new folder first."""

    def test_takes_over_a_folder_with_only_the_service_files(self):
        cfg = tempfile.mkdtemp()
        old, new = os.path.join(cfg, "MotionLab"), os.path.join(cfg, "MotionCal")
        os.makedirs(os.path.join(old, "phase"))
        os.makedirs(new)
        for n in ("service_port.json", "install.json"):
            with open(os.path.join(new, n), "w") as f:
                f.write("{}")
        self.assertIsNotNone(migrate.data_dir(new))
        self.assertEqual(sorted(os.listdir(new)),
                         ["install.json", "phase", "service_port.json"])
        self.assertFalse(os.path.exists(old))

    def test_a_folder_with_real_data_is_left_alone(self):
        cfg = tempfile.mkdtemp()
        old, new = os.path.join(cfg, "MotionLab"), os.path.join(cfg, "MotionCal")
        os.makedirs(old)
        os.makedirs(os.path.join(new, "runs"))
        self.assertIsNone(migrate.data_dir(new))
        self.assertTrue(os.path.isdir(old))


class DataFolderChoice(unittest.TestCase):
    """R2 3 / R5 5 (lead's decisions)."""

    CFG = {"printer": {"kinematics": "corexy", "max_velocity": "300",
                       "max_accel": "3000"},
           "stepper_x": {"position_max": "300", "rotation_distance": "40",
                         "microsteps": "16"},
           "stepper_y": {"position_max": "300", "rotation_distance": "40",
                         "microsteps": "16"}}

    def config(self, cfg=None):
        import configparser
        fc = configparser.RawConfigParser()
        for s, opts in (cfg or self.CFG).items():
            fc.add_section(s)
            for o, v in opts.items():
                fc.set(s, o, v)
        return types.SimpleNamespace(fileconfig=fc)

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.legacy = os.path.join(self.home, "printer_data", "config", "MotionCal")
        self.p2 = os.path.join(self.home, "printer_2_data", "config")
        self.own = os.path.join(self.p2, "MotionCal")
        os.makedirs(self.p2)
        self.printer = types.SimpleNamespace(get_start_args=lambda: {
            "config_file": os.path.join(self.p2, "printer.cfg")})

    def legacy_with(self, cfg=None, runs=True):
        os.makedirs(self.legacy, exist_ok=True)
        if runs:
            os.makedirs(os.path.join(self.legacy, "runs"), exist_ok=True)
        if cfg is not None:
            from motioncal import discovery
            fp = discovery.fingerprint(discovery.discover(
                {s: dict(o) for s, o in cfg.items()}))
            import json
            with open(os.path.join(self.legacy, "fingerprint.json"), "w") as f:
                json.dump(fp, f)

    def choose(self, cfg=None):
        return ext._choose_data_dir(self.printer, self.legacy, self.config(cfg))

    def test_keeps_the_earlier_folder_of_this_printer(self):
        self.legacy_with(self.CFG)
        d, note = self.choose()
        self.assertEqual(d, self.legacy)
        self.assertIn("data_dir: %s" % self.own, note)
        self.assertIn("serves %s only" % self.legacy, note)

    def test_earlier_folder_without_fingerprint_is_kept(self):
        self.legacy_with(None)
        self.assertEqual(self.choose()[0], self.legacy)

    def test_another_printers_folder_is_not_taken(self):
        other = dict(self.CFG, printer={"kinematics": "cartesian",
                                        "max_velocity": "300", "max_accel": "3000"})
        self.legacy_with(other)
        d, note = self.choose()
        self.assertEqual(d, self.own)
        self.assertIn("keeps this printer's data in %s" % self.own, note)
        self.assertIn("serves %s only" % self.legacy, note)

    def test_a_folder_with_only_the_service_file_is_not_earlier_data(self):
        os.makedirs(self.legacy)
        with open(os.path.join(self.legacy, "service_port.json"), "w") as f:
            f.write("{}")
        self.assertEqual(self.choose()[0], self.own)

    def test_own_folder_when_it_exists(self):
        self.legacy_with(self.CFG)
        os.makedirs(self.own)
        self.assertEqual(self.choose()[0], self.own)

    def test_standard_install_is_unchanged(self):
        self.legacy_with(self.CFG)
        p = types.SimpleNamespace(get_start_args=lambda: {
            "config_file": os.path.join(os.path.dirname(self.legacy), "printer.cfg")})
        self.assertEqual(ext._choose_data_dir(p, self.legacy, self.config()),
                         (self.legacy, None))

    def test_note_said_once(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.data_dir = tempfile.mkdtemp()
        ml.data_dir_note = "this printer keeps using X"
        said = []
        ml.web = types.SimpleNamespace(note=said.append)
        ml.gcode = types.SimpleNamespace(respond_info=said.append)
        ml._say_data_dir_note()
        ml._say_data_dir_note()
        self.assertEqual(len(said), 2)          # status log + console, once


class DampingDefault(unittest.TestCase):
    """A shaper row without measured damping is applied and saved with 0.1."""

    def test_save_writes_damping_0_1(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        staged = []
        ml.__dict__["_inc_obj"] = types.SimpleNamespace(cfg=types.SimpleNamespace(
            set=lambda s, o, v: staged.append((s, o, v))))
        ml.settings = {"input_shaper": {"damping_ratio_x": "0.042"}}
        ml._shaper_types = lambda: (set(ext.MotionCal.SHAPER_NAMES), set())
        ml._shaper_cfg_set({"X": ("mzv", 52.4, None)})
        self.assertIn(("input_shaper", "damping_ratio_x", "0.100"), staged)

    def test_apply_sends_damping_0_1(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        sent = []

        class G:
            error = T.CmdError
            p = {"X_TYPE": "mzv", "X_FREQ": "52.4"}

            def get(self, k, d=None):
                return self.p.get(k, d)

            def get_float(self, k, d=None, **kw):
                return float(self.p[k]) if k in self.p else d

            def get_int(self, k, d=0, **kw):
                return int(self.p.get(k, d))

            def respond_info(self, m):
                pass
        state = {"x": {"type": "zv", "freq": 40.0, "damping": 0.042}}

        def run(script):
            sent.append(script)
            state["x"] = {"type": "mzv", "freq": 52.4, "damping": 0.1}
        ml.gcode = types.SimpleNamespace(run_script_from_command=run)
        ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: object()
                                           if n == "input_shaper" else d)
        ml._apply_guard = lambda g: None
        ml._guard = lambda g, moves=True: True
        ml._shaper_types = lambda: (set(ext.MotionCal.SHAPER_NAMES), set())
        ml.shaper_now = lambda: dict(state)
        ml.data_dir = tempfile.mkdtemp()
        ml.web = types.SimpleNamespace(task=None, note=lambda t: None, stage="")
        ml._msg = lambda g, t: None
        ml.cmd_MOTIONCAL_SHAPER_APPLY(G())
        self.assertIn("DAMPING_RATIO_X=0.100", sent[0])
