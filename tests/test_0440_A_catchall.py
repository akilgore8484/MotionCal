"""0.44.0, helper A: the catch-all around every command and endpoint
(findings 2, 3), list and number checks, the ";" -> "/" separator, the
fork start method (finding 7), COMPARE/ANALYZE during a print (finding 25)."""
import importlib.util
import multiprocessing
import os
import tempfile
import types
import unittest

from motioncal import incsave, webapi

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_a", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class CmdError(Exception):
    pass


class Gcmd:
    error = CmdError

    def __init__(self, cmd="MOTIONCAL_TEST", **params):
        self.cmd = cmd
        self.params = {k.upper(): str(v) for k, v in params.items()}
        self.said = []

    def get_command(self):
        return self.cmd

    def get_command_parameters(self):
        return dict(self.params)

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_int(self, name, default=None, **kw):
        v = self.params.get(name)
        return default if v is None else int(v)

    def respond_info(self, text):
        self.said.append(text)


def saver():
    ml = types.SimpleNamespace(printer=types.SimpleNamespace(
        command_error=CmdError))
    return incsave.IncludeSaver(ml)


class CommandCatchAll(unittest.TestCase):
    def run_cmd(self, func, gcmd=None):
        return saver().wrap(func)(gcmd or Gcmd("MOTIONCAL_MOTOR_SURVEY"))

    def test_unexpected_error_becomes_a_command_error(self):
        def boom(gcmd):
            raise OSError(28, "No space left on device")
        with self.assertLogs(level="ERROR"):
            with self.assertRaises(CmdError) as cm:
                self.run_cmd(boom)
        self.assertEqual(str(cm.exception),
                         "MotionCal: internal error in MOTIONCAL_MOTOR_SURVEY: "
                         "[Errno 28] No space left on device (details in "
                         "klippy.log)")

    def test_value_error_and_zero_division_too(self):
        for exc in (ValueError("could not convert string to float: ''"),
                    ZeroDivisionError("float division by zero"),
                    AttributeError("Can't get local object")):
            def f(gcmd, exc=exc):
                raise exc
            with self.assertLogs(level="ERROR"):
                with self.assertRaises(CmdError) as cm:
                    self.run_cmd(f)
            self.assertIn("internal error in MOTIONCAL_MOTOR_SURVEY", str(cm.exception))

    def test_command_error_passes_unchanged(self):
        def f(gcmd):
            raise gcmd.error("MotionCal: home all axes first (G28)")
        with self.assertRaises(CmdError) as cm:
            self.run_cmd(f)
        self.assertEqual(str(cm.exception), "MotionCal: home all axes first (G28)")

    def test_motioncal_error_keeps_its_own_sentence(self):
        def f(gcmd):
            raise ext.MotionCalError("analysis timed out")
        with self.assertRaises(CmdError) as cm:
            self.run_cmd(f)
        self.assertEqual(str(cm.exception), "MotionCal: analysis timed out")

    def test_keyboard_interrupt_and_exit_are_not_caught(self):
        for exc in (KeyboardInterrupt, SystemExit):
            def f(gcmd, exc=exc):
                raise exc()
            with self.assertRaises(exc):
                self.run_cmd(f)

    def test_staged_values_are_emptied_after_a_failure(self):
        s = saver()

        def f(gcmd):
            s.put("printer", "max_accel", 1)
            s.remove("autotune_tmc stepper_x")
            raise RuntimeError("x")
        with self.assertLogs(level="ERROR"):
            with self.assertRaises(CmdError):
                s.wrap(f)(Gcmd())
        self.assertEqual((s.staged, s.removals, s.depth), ({}, [], 0))

    def test_nan_and_inf_parameters_are_refused_before_the_command(self):
        ran = []
        for name, value in (("FREQ_START", "nan"), ("X", "inf"),
                            ("HZ_PER_SEC", "-Infinity"), ("SPEEDS", "20,nan"),
                            ("ACCEL", "1e999")):
            with self.assertRaises(CmdError) as cm:
                self.run_cmd(lambda g: ran.append(1), Gcmd(**{name: value}))
            self.assertEqual(str(cm.exception), "MotionCal: %s=%s is not a usable "
                             "number" % (name, value))
        self.assertEqual(ran, [])
        # words are not numbers: a tag or a stepper named so is left alone
        self.run_cmd(lambda g: ran.append(1), Gcmd(TAG="inf", STEPPER="nan"))
        self.run_cmd(lambda g: ran.append(1), Gcmd(FREQ_START="5", SPEEDS="20,60"))
        self.assertEqual(ran, [1, 1])


class Req:
    error = CmdError            # as in Klipper: the class of the error

    def __init__(self, **p):
        self.params, self.result = p, None

    def get_str(self, k, default=None):
        return str(self.params.get(k, default))

    def send(self, d):
        self.result = d


class EndpointCatchAll(unittest.TestCase):
    def test_unexpected_error_becomes_an_error_answer(self):
        def ep(wr):
            raise TypeError("'list' object has no attribute 'get'")
        f = incsave.wrap_endpoint(types.SimpleNamespace(command_error=CmdError),
                                  "motioncal/run_data", ep)
        with self.assertLogs(level="ERROR"):
            with self.assertRaises(CmdError) as cm:
                f(Req())
        self.assertEqual(str(cm.exception),
                         "MotionCal: internal error in motioncal/run_data: 'list' "
                         "object has no attribute 'get' (details in klippy.log)")

    def test_error_answer_passes_unchanged(self):
        def ep(wr):
            raise wr.error("bad run id")
        f = incsave.wrap_endpoint(types.SimpleNamespace(command_error=CmdError),
                                  "motioncal/run_data", ep)
        with self.assertRaises(CmdError) as cm:
            f(Req())
        self.assertEqual(str(cm.exception), "bad run id")

    def test_every_endpoint_is_wrapped(self):
        tmp = tempfile.mkdtemp()

        class Printer:
            eps = {}
            command_error = CmdError

            def lookup_object(self, n, default=None):
                return self if n == "webhooks" else default

            def register_endpoint(self, p, cb):
                self.eps[p] = cb

            def register_event_handler(self, *a):
                pass

            def get_start_args(self):
                return {"config_file": os.path.join(tmp, "printer.cfg")}
        cfg = types.SimpleNamespace(getlist=lambda k, d: [],
                                    getboolean=lambda k, d: True)
        ml = types.SimpleNamespace(printer=Printer(), reactor=None,
                                   data_dir=os.path.join(tmp, "MotionCal"))
        w = webapi.WebAPI(ml, cfg)
        # a settings.json that is valid JSON but no object is ignored
        os.makedirs(ml.data_dir)
        with open(w.settings_path(), "w") as f:
            f.write("[1, 2]")
        self.assertEqual(w.load_settings(), dict(webapi.DEFAULT_SETTINGS))
        for name, cb in ml.printer.eps.items():
            self.assertEqual(cb.__module__, "motioncal.incsave", name)
        # a full disk while the page saves its settings: an error answer
        orig = webapi.runs.write_json

        def full(*a):
            raise OSError(28, "No space left on device")
        webapi.runs.write_json = full
        try:
            with self.assertLogs(level="ERROR"):
                with self.assertRaises(CmdError) as cm:
                    ml.printer.eps["motioncal/settings"](
                        types.SimpleNamespace(error=CmdError, get_dict=lambda k, d=None:
                                              {"harmonics": "1,2"}, send=None))
        finally:
            webapi.runs.write_json = orig
        self.assertIn("internal error in motioncal/settings", str(cm.exception))


class Lists(unittest.TestCase):
    def test_speed_lists(self):
        self.assertEqual(ext.number_list("20, 60,100", "SPEEDS"), [20., 60., 100.])
        self.assertIsNone(ext.number_list("", "SPEEDS", empty_ok=True))
        for bad, word in (("20,60,", "empty entry"), ("30,,60", "empty entry"),
                          ("30;60", "not a number"), ("abc", "not a number"),
                          ("0,60", "above 0"), ("-20", "above 0"),
                          ("20,nan", "not a usable number"),
                          ("inf", "not a usable number")):
            with self.assertRaises(ext.MotionCalError) as cm:
                ext.number_list(bad, "SPEEDS")
            self.assertIn(word, str(cm.exception), bad)
            self.assertIn("SPEEDS", str(cm.exception))

    def test_survey_refuses_a_bad_list_before_anything_moves(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        moved = []
        ml._guard = lambda gcmd, moves=True: moved.append("guard") or True
        ml._execute = lambda gcmd, tests: moved.append("run")
        with self.assertRaises(CmdError) as cm:
            ml.cmd_MOTIONCAL_MOTOR_SURVEY(Gcmd(SPEEDS="20,60,"))
        self.assertIn("SPEEDS=20,60, has an empty entry", str(cm.exception))
        self.assertEqual(moved, [])
        ml.cmd_MOTIONCAL_MOTOR_SURVEY(Gcmd(SPEEDS="20,60"))
        self.assertEqual(moved, ["guard", "run"])

    def test_list_separator_is_slash(self):
        self.assertTrue(webapi.safe_value("CANDIDATES", "3:5:2/4:3:1"))
        self.assertFalse(webapi.safe_value("CANDIDATES", "3:5:2;4:3:1"))
        self.assertFalse(webapi.safe_value("SPEEDS", "30;60"))


class ForkStart(unittest.TestCase):
    def test_analysis_process_starts_with_forkserver_as_default(self):
        """Python 3.14 makes "forkserver" the default on Linux; the nested
        wrapper of _background must still start (finding 7)."""
        ctx = multiprocessing.get_context("forkserver")
        orig = multiprocessing.Pipe, multiprocessing.Process
        multiprocessing.Pipe, multiprocessing.Process = ctx.Pipe, ctx.Process
        try:
            ml = ext.MotionCal.__new__(ext.MotionCal)
            ml.reactor = types.SimpleNamespace(pause=lambda t: t + .05)
            ml._now = lambda: 0.
            self.assertEqual(ml._background(sum, [1, 2, 3]), 6)
        finally:
            multiprocessing.Pipe, multiprocessing.Process = orig


class Printing(unittest.TestCase):
    def ml(self, state):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        stats = types.SimpleNamespace(get_status=lambda t: {"state": state})
        ml.printer = types.SimpleNamespace(
            lookup_object=lambda n, d=None: stats if n == "print_stats" else d)
        ml.reactor = types.SimpleNamespace(monotonic=lambda: 0.)
        ml.data_dir = tempfile.mkdtemp()
        ml.info = None                  # works on saved runs without it
        return ml

    def test_compare_and_analyze_refused_during_a_print(self):
        for state in ("printing", "paused"):
            ml = self.ml(state)
            for cmd in (ml.cmd_MOTIONCAL_COMPARE, ml.cmd_MOTIONCAL_ANALYZE):
                with self.assertRaises(CmdError) as cm:
                    cmd(Gcmd())
                self.assertEqual(str(cm.exception),
                                 "MotionCal: refused while a print is active")

    def test_analyze_without_run_ignores_names_that_are_no_run(self):
        ml = self.ml("standby")
        root = os.path.join(ml.data_dir, "runs")
        os.makedirs(os.path.join(root, "20261201-100000"))
        open(os.path.join(root, "20261201-100000", "meta.json"), "w").write("{}")
        open(os.path.join(root, "stray.txt"), "w").write("x")
        os.makedirs(os.path.join(root, "zz-notes"))
        seen = []
        ml._analyze = lambda gcmd, run_dir: seen.append(os.path.basename(run_dir))
        ml.web = types.SimpleNamespace(live_runs=set(), recount=lambda: None)
        ml.cmd_MOTIONCAL_ANALYZE(Gcmd())
        self.assertEqual(seen, ["20261201-100000"])

    def test_compare_report_is_built_off_the_main_loop(self):
        ml = self.ml("standby")
        root = os.path.join(ml.data_dir, "runs")
        for r in ("20261201-100000", "20261202-100000"):
            os.makedirs(os.path.join(root, r))
            open(os.path.join(root, r, "results.json"), "w").write("{")   # damaged
        used = []
        ml.offload = lambda f, *a: used.append(f.__name__) or f(*a)
        ml._msg = lambda gcmd, text: None
        with self.assertLogs(level="ERROR"):
            with self.assertRaises(CmdError) as cm:
                ml.cmd_MOTIONCAL_COMPARE(Gcmd())
        self.assertEqual(used, ["compare_runs"])
        self.assertIn("the comparison of 20261201-100000 and 20261202-100000 "
                      "failed", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class SaveAfterUse(unittest.TestCase):
    """M1 server side: a save sent while the "Use" command is still starting."""

    def web(self, fail_first=False):
        w = webapi.WebAPI.__new__(webapi.WebAPI)
        w.log, w.task, w.pending, w.after = [], None, None, None
        ran = []

        def run_script(script):
            ran.append(script)
            if fail_first and len(ran) == 1:
                raise CmdError("refused")
        w.ml = types.SimpleNamespace(gcode=types.SimpleNamespace(
            run_script=run_script, respond_info=lambda m: None,
            get_mutex=lambda: types.SimpleNamespace(test=lambda: False)))
        w.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d)
        w.reactor = types.SimpleNamespace(monotonic=lambda: 0.)
        later = []
        w.reactor.register_callback = lambda cb: later.append(cb)
        return w, ran, later

    def req(self, command, args=None):
        return types.SimpleNamespace(
            get_str=lambda k: command, get_dict=lambda k, d=None: args or {},
            error=CmdError, send=lambda d: setattr(self, "answer", d))

    def test_save_follows_the_command(self):
        w, ran, later = self.web()
        w._ep_run(self.req("driver_apply", {"STEPPER": "stepper_x", "TOFF": "3",
                                            "HSTRT": "0", "HEND": "2", "QUEUE": "1"}))
        w._ep_run(self.req("save_pending"))
        self.assertEqual(self.answer["queued"], "MOTIONCAL_SAVE_PENDING")
        for cb in later:
            cb(0)
        self.assertEqual(len(ran), 2)
        self.assertTrue(ran[1].startswith("MOTIONCAL_SAVE_PENDING"))
        self.assertIsNone(w.pending)

    def test_save_dropped_when_the_command_failed(self):
        w, ran, later = self.web(fail_first=True)
        w._ep_run(self.req("driver_apply", {"STEPPER": "stepper_x", "TOFF": "3",
                                            "HSTRT": "0", "HEND": "2", "QUEUE": "1"}))
        w._ep_run(self.req("save_pending"))
        for cb in later:
            cb(0)
        self.assertEqual(len(ran), 1)
        self.assertIn("not saved: the command before the save failed",
                      w.log[-1][1])
