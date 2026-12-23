"""Start-up switch-on of the phase tables (0.21.2).

2026-12-19, SecKit on Kalico: at both restarts after a calibration the log had
"motioncal: phase autostart failed ... Internal error - reactor pause disabled"
and the printer ran without its tables. Klipper and Kalico forbid waiting in
the handlers of klippy:ready; switching on waits for the toolhead. Batch mode
never waits, so no batch test could show it. These tests use Klipper's own
reactor (and Kalico's, when a checkout is there) with waiting forbidden the
way Klipper forbids it.
"""
import importlib.util
import os
import sys
import types
import unittest

from motioncal.phase import control

CHECKOUTS = [p for p in (os.environ.get("KLIPPER_PATH"),
                         "/home/claude/ref/klipper", "/tmp/kalico_src/be",
                         os.path.expanduser("~/klipper")) if p]


def load_reactor(path):
    """The reactor module of a Klipper or Kalico checkout. Klipper's is a
    plain module; Kalico's is part of the klippy package (relative imports),
    so it is imported as klippy.reactor from the checkout."""
    f = os.path.join(path, "klippy", "reactor.py")
    if not os.path.exists(f):
        return None
    klippy = os.path.dirname(f)
    name = "mc_test_reactor_%d" % abs(hash(path))
    for where, load in ((klippy, lambda: _from_file(name, f)),
                        (path, lambda: _as_package(name, klippy))):
        sys.path.insert(0, where)
        try:
            return load()
        except Exception:
            pass
        finally:
            sys.path.remove(where)
    return None


def _from_file(name, f):
    spec = importlib.util.spec_from_file_location(name, f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _as_package(name, klippy):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(klippy, "__init__.py"),
        submodule_search_locations=[klippy])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[name] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module(name + ".reactor")


class Gcode:
    def __init__(self):
        self.said = []

    def respond_info(self, m):
        self.said.append(m)


class Motor:
    def __init__(self, table=True):
        self.profile = object() if table else None
        self.attached = False


class Engine:
    """set_enabled waits for the toolhead the way the real one does."""

    def __init__(self, reactor, clock_started=True, fail=0):
        self.reactor, self.clock_started, self.fail = reactor, clock_started, fail
        self.motors = {"stepper_x": Motor(), "stepper_y": Motor()}
        self.calls = 0

    def set_enabled(self, names, on):
        self.calls += 1
        if self.clock_started:                 # toolhead.wait_moves()
            self.reactor.pause(self.reactor.monotonic() + 0.001)
        if self.fail:
            self.fail -= 1
            raise RuntimeError("boom")
        for n in names:
            self.motors[n].attached = on


def make(reactor, **kw):
    pc = control.PhaseControl.__new__(control.PhaseControl)
    pc.engine = Engine(reactor, **kw)
    pc.autostart_wanted = True
    pc.autostart_error = None
    pc.gcode = Gcode()
    pc.printer = types.SimpleNamespace(get_reactor=lambda: reactor)
    return pc


class Base:
    PATH = None

    def setUp(self):
        if not self.PATH or not os.path.exists(
                os.path.join(self.PATH, "klippy", "reactor.py")):
            self.skipTest("no checkout at %s" % self.PATH)
        mod = load_reactor(self.PATH)
        if mod is None:
            self.skipTest("the reactor of %s could not be loaded here"
                          % self.PATH)
        self.mod = mod
        self.reactor = mod.Reactor()

    def run_ready(self, pc):
        """Send klippy:ready the way Klipper does (no waiting inside), then
        let the reactor run what was handed to it."""
        errors = []
        self.after_handler = None

        def boot(eventtime):
            try:
                with self.reactor.assert_no_pause():
                    pc._ready()
            except Exception as e:           # a handler that raises
                errors.append(e)
            self.after_handler = (
                [m.attached for m in pc.engine.motors.values()],
                pc.autostart_error, list(pc.gcode.said))
            # leave time for what the handler handed to the reactor
            self.reactor.register_callback(
                lambda e: self.reactor.end(), self.reactor.monotonic() + 0.05)
        self.reactor.register_callback(boot)
        self.reactor.run()
        return errors

    def test_the_old_way_fails_exactly_as_in_the_log(self):
        pc = make(self.reactor)
        seen = []

        def boot(eventtime):
            try:
                with self.reactor.assert_no_pause():
                    pc.engine.set_enabled(["stepper_x"], True)   # 0.20.1 did this
            except Exception as e:
                seen.append(str(e))
            self.reactor.end()
        self.reactor.register_callback(boot)
        self.reactor.run()
        self.assertEqual(len(seen), 1)
        self.assertIn("pause disabled", seen[0])

    def test_tables_come_on_with_the_toolhead_clock_already_started(self):
        pc = make(self.reactor, clock_started=True)
        self.assertEqual(self.run_ready(pc), [])
        self.assertTrue(all(m.attached for m in pc.engine.motors.values()))
        self.assertIsNone(pc.autostart_error)
        self.assertEqual(pc.gcode.said, [])

    def test_and_with_it_not_started(self):
        pc = make(self.reactor, clock_started=False)
        self.run_ready(pc)
        self.assertTrue(all(m.attached for m in pc.engine.motors.values()))

    def test_a_refusal_inside_the_handler_changes_nothing_and_is_not_an_error(self):
        pc = make(self.reactor, clock_started=True)
        self.run_ready(pc)
        on, err, said = self.after_handler   # as the handler left things
        self.assertEqual(on, [False, False])
        self.assertIsNone(err)
        self.assertEqual(said, [])
        self.assertTrue(all(m.attached for m in pc.engine.motors.values()))

    def test_done_at_once_when_nothing_needs_waiting_for(self):
        # Klipper's batch mode runs its input before anything handed to the
        # reactor, so there the tables must be on when the handler returns
        pc = make(self.reactor, clock_started=False)
        self.run_ready(pc)
        self.assertEqual(self.after_handler[0], [True, True])


class StockKlipper(Base, unittest.TestCase):
    PATH = "/home/claude/ref/klipper" if os.path.exists(
        "/home/claude/ref/klipper") else (CHECKOUTS[0] if CHECKOUTS else None)


class Kalico(Base, unittest.TestCase):
    PATH = "/tmp/kalico_src/be"


class Failures(unittest.TestCase):
    """What is said and done when the switch-on fails (no Klipper needed)."""

    def make(self, **kw):
        reactor = types.SimpleNamespace(pause=lambda t: None, monotonic=lambda: 0.,
                                        register_callback=lambda cb: cb(0.))
        return make(reactor, **kw)

    def test_a_failure_is_kept_and_said(self):
        pc = self.make(fail=2)
        pc._ready()
        self.assertIn("WITHOUT phase correction", pc.autostart_error)
        self.assertIn("RuntimeError: boom", pc.autostart_error)
        self.assertIn("stepper_x and stepper_y", pc.autostart_error)
        self.assertEqual(len(pc.gcode.said), 1)

    def test_homing_tries_again_and_says_so(self):
        pc = self.make(fail=2)
        pc._ready()
        self.assertTrue(pc.autostart(retry=True))
        self.assertIsNone(pc.autostart_error)
        self.assertTrue(all(m.attached for m in pc.engine.motors.values()))
        self.assertIn("is on for", pc.gcode.said[-1])

    def test_homing_leaves_a_motor_alone_that_the_user_switched_off(self):
        pc = self.make()
        pc._ready()
        pc.engine.motors["stepper_x"].attached = False     # Off on the dashboard
        calls = pc.engine.calls
        self.assertFalse(pc.autostart(retry=True))
        self.assertEqual(pc.engine.calls, calls)
        self.assertFalse(pc.engine.motors["stepper_x"].attached)

    def test_no_tables_nothing_to_do(self):
        pc = self.make()
        for m in pc.engine.motors.values():
            m.profile = None
        pc._ready()
        self.assertEqual(pc.engine.calls, 0)

    def test_autostart_off_in_the_config(self):
        pc = self.make()
        pc.autostart_wanted = False
        pc._ready()
        self.assertEqual(pc.engine.calls, 0)

    def test_a_motor_without_a_table_is_not_named(self):
        pc = self.make(fail=2)
        pc.engine.motors["stepper_y"].profile = None
        pc._ready()
        self.assertIn("stepper_x run", pc.autostart_error)
        self.assertNotIn("stepper_y", pc.autostart_error)


if __name__ == "__main__":
    unittest.main()
