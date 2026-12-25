"""0.44.0 helper B, phase correction: Off and Clear survive a restart
(finding 8), a damaged previous table is a refusal (B8), a table the helper
cannot hold leaves nothing half loaded (B5), SPEEDS=/HARMONICS= are checked
(B6), a constant sensor is "not measured" (B9), the "worse" rule needs +10 %
above the noise (finding 40)."""
import math
import os
import shutil
import tempfile
import unittest

from motioncal.phase import calibrate as cal
from motioncal.phase import control as ctl
from motioncal.phase import engine as eng
from motioncal.phase import runner as rn
from motioncal.phase import tables
from motioncal.phase import verify as ver


def profile(name="stepper_x", npts=3, harm=(1, 2)):
    series = {d: {h: [[10. * (i + 1), 0.01, 0.0] for i in range(npts)]
                  for h in harm} for d in tables.DIRS}
    return tables.MotorProfile(name, list(harm), 0.8, series,
                               source="test table")


class CmdError(Exception):
    pass


class GCmd:
    def __init__(self, **kw):
        self.kw = {k: str(v) for k, v in kw.items()}
        self.said = []

    def get(self, k, default=None):
        return self.kw.get(k, default)

    def get_int(self, k, default=None, **kw):
        return int(self.kw[k]) if k in self.kw else default

    def respond_info(self, text):
        self.said.append(text)

    def error(self, text):
        return CmdError(text)


class Motor:
    def __init__(self, name, prof):
        self.name = name
        self.profile = prof
        self.attached = False
        self.wanted = False
        self.mute_reason = None

    def status(self):
        return {"active": self.attached, "attached": self.attached,
                "muted": None, "harmonics": list(self.profile.harmonics)
                if self.profile else [], "points": 0, "source": None,
                "kept_off": bool(getattr(self, "kept_off", False))}


class Engine:
    def __init__(self, motors):
        self.motors = motors
        self.enabled_calls = []

    def set_enabled(self, names, on):
        self.enabled_calls.append((tuple(names), on))
        for n in names:
            self.motors[n].attached = on

    def load(self, name, prof):
        self.motors[name].profile = prof

    def status(self):
        return {n: m.status() for n, m in self.motors.items()}


def control(root, motors):
    c = ctl.PhaseControl.__new__(ctl.PhaseControl)
    c.engine = Engine(motors)
    c.store = tables.ProfileStore(os.path.join(root, "phase"))
    c.autostart_wanted = True
    c.autostart_error = None
    c.data_dir = root
    c.overrides = {}
    c.error = None
    return c


class KeptOff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_off_is_remembered_and_skipped_at_start(self):
        m = Motor("stepper_x", profile())
        c = control(self.tmp, {"stepper_x": m})
        c.store.save(m.profile)
        g = GCmd(ACTION="OFF", STEPPER="stepper_x")
        c.cmd_PHASE(g)
        self.assertTrue(c.store.is_off("stepper_x"))
        self.assertIn("off (kept off after restart)", g.said[-1])
        # a restart: a new control on the same folder
        m2 = Motor("stepper_x", c.store.load_active("stepper_x"))
        m2.kept_off = c.store.is_off("stepper_x")
        c2 = control(self.tmp, {"stepper_x": m2})
        c2._ready()
        self.assertFalse(m2.attached)
        self.assertTrue(c2.autostart())
        self.assertFalse(m2.attached)
        # ON forgets it
        c2.cmd_PHASE(GCmd(ACTION="ON", STEPPER="stepper_x"))
        self.assertTrue(m2.attached)
        self.assertFalse(c2.store.is_off("stepper_x"))

    def test_clear_moves_the_table_aside(self):
        m = Motor("stepper_x", profile())
        c = control(self.tmp, {"stepper_x": m})
        c.store.save(m.profile)
        c.store.save(profile(npts=4))         # a previous one exists too
        c.cmd_PHASE(GCmd(ACTION="CLEAR", STEPPER="stepper_x"))
        self.assertIsNone(m.profile)
        self.assertFalse(os.path.exists(c.store.path("stepper_x")))
        self.assertTrue(os.path.exists(c.store.cleared_path("stepper_x")))
        self.assertTrue(c.store.is_off("stepper_x"))
        # at the next start nothing is loaded, not even the previous table
        self.assertIsNone(c.store.load_active("stepper_x"))
        # Restore previous still works
        c.cmd_PHASE(GCmd(ACTION="RESTORE", STEPPER="stepper_x"))
        self.assertIsNotNone(m.profile)

    def test_new_calibration_releases(self):
        m = Motor("stepper_x", profile())
        c = control(self.tmp, {"stepper_x": m})
        c.store.mark_off("stepper_x")
        m.kept_off = True
        c.released("stepper_x")
        self.assertFalse(c.store.is_off("stepper_x"))
        self.assertFalse(m.kept_off)

    def test_damaged_previous_is_refused(self):
        m = Motor("stepper_x", profile())
        c = control(self.tmp, {"stepper_x": m})
        c.store.save(m.profile)
        with open(c.store.path("stepper_x", prev=True), "w") as f:
            f.write('{"schema": 1, "stepp')
        with self.assertRaises(CmdError) as cm:
            c.cmd_PHASE(GCmd(ACTION="RESTORE", STEPPER="stepper_x"))
        self.assertIn("cannot be read", str(cm.exception))
        self.assertIsNotNone(c.store.load("stepper_x"))


class FakeFFI:
    def new(self, kind, init):
        return list(init) if isinstance(init, (list, tuple)) else [0] * init


class FakeLib:
    def __init__(self, fail_series_after=None):
        self.harmonics = None
        self.series = 0
        self.fail_after = fail_series_after

    def mc_phase_set_harmonics(self, w, n, arr):
        self.harmonics = n
        return 0

    def mc_phase_set_series(self, w, d, slot, n, v, re, im):
        self.series += 1
        if self.fail_after is not None and self.series > self.fail_after:
            return -1
        return 0

    def mc_phase_set_gain(self, w, *g):
        pass


class FakeNative:
    max_pts, max_harm, max_order = 48, 8, 16

    def __init__(self, lib):
        self.lib = lib
        self.ffi = FakeFFI()


class AtomicLoad(unittest.TestCase):
    def motor(self, lib):
        m = eng.PhaseMotor.__new__(eng.PhaseMotor)
        m.name = "stepper_x"
        m.native = FakeNative(lib)
        m.lib = lib
        m.wrapper = None
        m.profile = None

        class E:
            def motor_accel(self):
                return 3000.
        m.engine = E()
        return m

    def test_too_many_points_touches_nothing(self):
        lib = FakeLib()
        m = self.motor(lib)
        with self.assertRaises(eng.PhaseError):
            m.load(profile(npts=50))
        self.assertIsNone(m.profile)
        self.assertIsNone(lib.harmonics)      # the helper was not touched
        self.assertEqual(lib.series, 0)

    def test_failure_half_way_leaves_no_profile(self):
        lib = FakeLib(fail_series_after=1)
        m = self.motor(lib)
        with self.assertRaises(eng.PhaseError):
            m.load(profile())
        self.assertIsNone(m.profile)
        self.assertEqual(lib.harmonics, 0)

    def test_good_load(self):
        lib = FakeLib()
        m = self.motor(lib)
        p = profile()
        m.load(p)
        self.assertIs(m.profile, p)


class Lists(unittest.TestCase):
    def test_harmonics(self):
        self.assertEqual(rn.parse_harmonics("4,1,2"), [1, 2, 4])
        for bad in ("1,2,4,", "1,2,32", "0", "a", "1;2", "1,2,3,4,5,6,7,8,9"):
            with self.assertRaises(rn.RunError) as cm:
                rn.parse_harmonics(bad)
            self.assertIn("HARMONICS", str(cm.exception))

    def test_speeds(self):
        self.assertEqual(rn.parse_speeds("60,30"), [30., 60.])
        for bad in ("0,60", "30,,60", "fast", "-5", "nan"):
            with self.assertRaises(rn.RunError) as cm:
                rn.parse_speeds(bad)
            self.assertIn("SPEEDS", str(cm.exception))
        with self.assertRaises(rn.RunError):
            rn.parse_speeds(",".join(str(v) for v in range(20, 120, 2)), most=46)


class ConstantSensor(unittest.TestCase):
    def test_zero_readings_are_not_measured(self):
        pt = cal.Point(60., "pos", [1, 2, 4], 0.8)
        n = 0
        while True:
            c = pt.next_correction()
            if c is None:
                break
            pt.add(c, {h: (0j, 0.0, 0.0) for h in (1, 2, 4)})
            n += 1
        self.assertTrue(all(s["status"] == "below noise" for s in pt.state.values()))


class WorseRule(unittest.TestCase):
    def summary(self, per_rep, noise=0.01):
        rows = []
        for k, per_speed in per_rep.items():
            for v, (off, on) in per_speed.items():
                for arm, x in (("off", off), ("on", on)):
                    rows.append({"speed": v, "repeat": k, "arm": arm,
                                 "dirs": {"pos": {"m": x, "n": noise}}})
        return ver.summarize(rows, "m", "n")

    def test_small_steady_increase_is_not_worse(self):
        # +3 %, very steady: 0.43.1 called it "larger with the correction on"
        s = self.summary({k: {20.: (1., 1.03 + 0.001 * k), 40.: (1., 1.03)}
                          for k in range(3)})
        f = ver.harmonic_findings({"2": {"pos": s}})
        self.assertEqual([x["kind"] for x in f], ["no gain"])
        self.assertEqual(ver.findings_advice(f), "")

    def test_increase_inside_the_noise_is_not_worse(self):
        s = self.summary({k: {20.: (1., 1.2 + 0.01 * k), 40.: (1., 1.2)}
                          for k in range(3)}, noise=0.5)
        f = ver.harmonic_findings({"2": {"pos": s}})
        self.assertEqual([x["kind"] for x in f], ["no gain"])

    def test_clear_increase_is_worse(self):
        s = self.summary({k: {20.: (1., 1.3 + 0.01 * k), 40.: (1., 1.3)}
                          for k in range(3)})
        f = ver.harmonic_findings({"2": {"pos": s}})
        self.assertEqual([x["kind"] for x in f], ["worse"])
        self.assertIn("calibrate again", ver.findings_advice(f))


if __name__ == "__main__":
    unittest.main()
