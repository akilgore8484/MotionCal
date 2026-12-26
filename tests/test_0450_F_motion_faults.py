"""0.45.0 checker F: fault injection for the motion rules of 0.45.0 (M1-M5,
D6) and the 0.44.1 safety principle. After any fault that makes the position
uncertain MotionCal issues no further move of its own; X and Y end not homed
(or noted as "position may be lost"); every refusal a user sees is a command
error; M84 is never sent. A Stop from the dashboard is not a fault: the way
back to the centre is allowed after it.

Every move MotionCal asks for is logged (also one that is refused or raises),
so a failure names the exact moves issued after the fault.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import os
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
from motioncal import mech                                # noqa: E402
from motioncal.mech import drag                           # noqa: E402
import test_mech_drag as T                                # noqa: E402
import test_0441_B_safety as B                            # noqa: E402

CENTRE = [150., 152.5]
OFF = ("M84", "M18")


class Injected(Exception):
    """An error injected by these tests."""


def fmt(recs):
    return "; ".join("X%.1f Y%.1f @%g mm/s%s" % (r["b"][0], r["b"][1], r["v"],
                                                 " (%s)" % r["err"] if r.get("err") else "")
                     for r in recs) or "none"


# ---------------------------------------------------------------- the drag rig
class Rig:
    """The pretend printer of test_mech_drag with a log of every move asked
    for, hooks to make a move, a wait or a dwell fail, a Klipper shutdown,
    and a load that stalls the motors in one move.
    Klipper schedules SET_TMC_FIELD / SET_TMC_CURRENT after the queued motion
    (tmc.py), so a driver write while moves are queued is allowed here."""

    def __init__(self, kind="tmc2209", can_clear=True, slow_reading=None,
                 stall=None, **kw):
        self.stall = stall              # (index in th.moves, from_pos or None)
        sim = T.Sim(kind=kind, load=self._load, **kw)
        B.homing(sim, can_clear)
        self.sim = sim
        self.attempts, self.events, self.lost = [], [], []
        self.down = False
        self.after_down = []            # scripts asked for in a shutdown
        self.move_hook = self.wait_hook = self.dwell_hook = None
        self.waits = self.dwells = 0
        self.dirs = []
        sim.is_shutdown = lambda: self.down
        sim.position_lost_set = self._lost_set
        sim.position_lost = lambda: ({"axes": "".join(
            a for a in "xyz" if any(a in x[0] for x in self.lost))} if self.lost else None)
        # moves
        real_mm = sim.th.manual_move

        def manual_move(xyz, speed):
            rec = {"b": [float(x) for x in xyz[:3]], "v": float(speed),
                   "n": len(sim.th.moves), "down": self.down,
                   "sgt": {n: d.fields.values.get("sgt") for n, d in sim.drivers.items()}}
            self.attempts.append(rec)
            k = len(self.attempts) - 1
            self.events.append(("move", k))
            if self.down:
                # Klipper's toolhead still takes the move after a shutdown
                # (nothing turns: the MCU is shut down)
                rec["err"] = "in a shutdown"
                real_mm(xyz, speed)
                return
            if self.move_hook:
                self.move_hook(k, "before")
            try:
                real_mm(xyz, speed)
            except Exception as e:
                rec["err"] = "refused: %s" % e
                raise
            rec["queued"] = len(sim.th.moves) > rec["n"]
            if self.move_hook:
                self.move_hook(k, "after")
        sim.th.manual_move = manual_move
        real_wait, real_dwell = sim.th.wait_moves, sim.th.dwell

        def wait_moves():
            n = self.waits
            self.waits += 1
            self.events.append(("wait", n))
            if self.down:
                return                  # Klipper: returns at once in a shutdown
            if self.wait_hook:
                self.wait_hook(n)
            if self.down:
                return
            real_wait()

        def dwell(s):
            n = self.dwells
            self.dwells += 1
            self.events.append(("dwell", n))
            if self.dwell_hook:
                self.dwell_hook(n)
            real_dwell(s)
        sim.th.wait_moves, sim.th.dwell = wait_moves, dwell
        real_run = sim.run_script_from_command

        def run_script(script):
            self.events.append(("script", script))
            if self.down:
                self.after_down.append(script)
                raise Exception("Printer is shutdown")
            if script.split()[0] in OFF:
                sim.scripts.append(script)
                return
            saved = sim.now
            sim.now = max(sim.now, sim.th.print_time)
            try:
                real_run(script)
            finally:
                sim.now = saved
        sim.run_script_from_command = sim.run_script = run_script
        for d in sim.drivers.values():
            real_reg = d.get_register

            def get_register(reg, real_reg=real_reg):
                if self.down:
                    raise Exception("Printer is shutdown")
                return real_reg(reg)
            d.get_register = get_register
            if slow_reading is not None:
                d.value = types.MethodType(self._slow_value(slow_reading), d)

    def _lost_set(self, axes, why=None, cleared=False):
        self.lost.append((str(axes), why, cleared))
        return {"axes": axes}

    def _load(self, axis, pos, d, t):
        if self.stall is None:
            return 0.
        k, from_pos = self.stall
        if len(self.sim.th.moves) - 1 != k:
            return 0.
        if from_pos is None:
            return 3.
        return 3. if (pos - from_pos) * d >= 0 else 0.

    @staticmethod
    def _slow_value(slope):
        """StallGuard2 reading that sinks with speed: at the printer's SGT 0
        it is 400 - slope x speed (at the bottom at the test speed, readable
        slowly); each SGT step lifts it by 60."""
        def value(drv):
            pos, vel, axis, dd = drv.sim.th.state(drv.sim.now)
            if vel <= 0:
                return 0
            f = drv.load(axis, pos, dd, drv.sim.now) * drv.amps0 / drv.amps()
            base = 400. - slope * vel + drv.sgt_gain * drv.fields.values.get("sgt", 0)
            base = max(0., base)
            return int(max(0, min(1023, round(base * (1.0 - f) + drv.rng.gauss(0, drv.noise)))))
        return value

    def run(self, **kv):
        d = tempfile.mkdtemp()
        self.dirs.append(d)
        os.makedirs(os.path.join(d, "raw"))
        self.dir = d
        self.meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        kv = dict({"CONFIRM": 1, "CURRENT_CUT": 0}, **kv)
        self.before = T.snapshot(self.sim)
        self.err = None
        try:
            drag.run(self.sim, T.Gcmd(**kv), d, list(self.sim.th.pos), self.meta)
        except BaseException as e:
            self.err = e
        return self

    def cleanup(self):
        for d in self.dirs:
            shutil.rmtree(d, ignore_errors=True)

    # what was done
    def kind(self, rec):
        v = rec["v"]
        if abs(v - self.sim.travel_speed) < 1e-6:
            return "travel"
        if abs(v - drag.NUDGE_SPEED) < 1e-6:
            return "nudge"
        return "stroke"

    def kinds(self):
        return [self.kind(r) for r in self.attempts]

    def axes_run(self):
        return sorted((self.meta.get("drag") or {}).get("axes") or {})

    def fault(self):
        return (self.meta.get("drag") or {}).get("fault")

    def raw_saved(self):
        try:
            return os.path.exists(drag._raw_path(self.dir))
        except Exception:
            return any(os.listdir(os.path.join(self.dir, "raw")))

    def offs(self):
        return [s for s in self.sim.scripts if s.split()[0] in OFF]


class DragBase(unittest.TestCase):
    def setUp(self):
        import logging
        logging.disable(logging.CRITICAL)
        self.rigs = []

    def tearDown(self):
        import logging
        logging.disable(logging.NOTSET)
        for r in self.rigs:
            r.cleanup()

    def rig(self, **kw):
        r = Rig(**kw)
        self.rigs.append(r)
        return r

    def ref(self, run=None, **kw):
        """A clean run: where the strokes, waits and stops are."""
        r = self.rig(**kw).run(**(run or {}))
        self.assertIsNone(r.err, "the clean reference run failed: %r" % (r.err,))
        return r

    def no_motion_after(self, r, k, what):
        after = r.attempts[k + 1:]
        if after:
            self.fail("%s: moves issued after the fault: %s" % (what, fmt(after)))

    def unhomed(self, r, what):
        noted = any("x" in a and "y" in a for a, _, _ in r.lost)
        self.assertTrue(r.sim.cleared == ["xy"] or noted,
                        "%s: X/Y not marked unhomed (cleared %s, lost %s)"
                        % (what, r.sim.cleared, r.lost))

    def never_off(self, r, what):
        self.assertEqual(r.offs(), [], "%s: motors switched off" % what)


# configurations: SpreadCycle 2209 switched for the reading (with the tuning
# nudges), StallGuard2 (SGT search), StealthChop 2209 with a current cut
CONFIGS = (
    ("2209", {}, {}),
    ("5160", {"kind": "tmc5160"}, {}),
    ("2209 stealth cut", {"en_spreadcycle": 0}, {"CURRENT_CUT": 25}),
    # D6: StallGuard2 reading at the bottom at the test speed: slow SGT search
    ("5160 slow 100", {"kind": "tmc5160", "slow_reading": 4.2}, {"SPEED": 100}),
    ("5160 slow 200", {"kind": "tmc5160", "slow_reading": 2.0}, {"SPEED": 200}),
)


class M1QueuedThenRaises(DragBase):
    """M1: the stroke move is accepted by Klipper (queued), then manual_move
    raises: the stroke runs unchecked. No further move, X/Y unhomed."""

    def test_every_stroke(self):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 2}, **runkw)
            ref = self.ref(run, **simkw)
            strokes = [k for k, kd in enumerate(ref.kinds()) if kd == "stroke"]
            self.assertTrue(strokes)
            for k in strokes:
                with self.subTest(config=name, attempt=k, to=ref.attempts[k]["b"][:2]):
                    r = self.rig(**simkw)

                    def hook(i, when, k=k):
                        if i == k and when == "after":
                            raise Injected("raised after the move was queued")
                    r.move_hook = hook
                    r.run(**run)
                    what = "%s stroke attempt %d" % (name, k)
                    self.assertIsNotNone(r.err, what + ": no error reached the caller")
                    self.no_motion_after(r, k, what)
                    self.unhomed(r, what)
                    self.never_off(r, what)
                    self.assertEqual(T.snapshot(r.sim), r.before, what + ": not put back")
                    self.assertTrue(r.fault(), what + ": no fault recorded")

    def any_kind(self, travel_in):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 1}, **runkw)
            ref = self.ref(run, **simkw)
            for k in range(len(ref.attempts)):
                is_in = ref.kind(ref.attempts[k]) == "travel" and \
                    [round(v, 3) for v in ref.attempts[k]["b"][:2]] != CENTRE
                if is_in != travel_in:
                    continue
                with self.subTest(config=name, attempt=k, kind=ref.kind(ref.attempts[k])):
                    r = self.rig(**simkw)

                    def hook(i, when, k=k):
                        if i == k and when == "after":
                            raise Injected("raised after the move was queued")
                    r.move_hook = hook
                    r.run(**run)
                    what = "%s %s attempt %d (%s)" % (name, ref.kind(ref.attempts[k]), k,
                                                      fmt(ref.attempts[k:k + 1]))
                    self.assertIsNotNone(r.err, what + ": no error reached the caller")
                    self.no_motion_after(r, k, what)
                    self.never_off(r, what)
                    self.assertEqual(T.snapshot(r.sim), r.before, what + ": not put back")

    def test_every_move_of_any_kind_queued_then_raises(self):
        # strokes, nudges and the way back (the travel to a stroke start: below)
        self.any_kind(False)

    def test_the_travel_to_the_stroke_start_queued_then_raises(self):
        # the travel at normal current to the first stroke's start, before
        # any driver is changed, accepted and then raising: no move after
        self.any_kind(True)

    def test_a_refusal_with_the_position_unchanged_may_still_return(self):
        # Klipper refused the stroke (check_move): nothing ran unchecked, the
        # way back to the centre is allowed (and nothing marked unhomed)
        ref = self.ref({"AXIS": "X", "PASSES": 2})
        k = [k for k, kd in enumerate(ref.kinds()) if kd == "stroke"][3]
        r = self.rig()

        def hook(i, when):
            if i == k and when == "before":
                raise Injected("Move out of range")
        r.move_hook = hook
        r.run(AXIS="X", PASSES=2)
        self.assertIsInstance(r.err, Injected)
        after = r.attempts[k + 1:]
        self.assertTrue(all(r.kind(a) in ("travel", "nudge") for a in after), fmt(after))
        self.assertEqual(r.sim.cleared, [])
        self.never_off(r, "refusal")


class M2FailedWait(DragBase):
    """M2: an exception from wait_moves / dwell, in a stroke or in the
    clean-up, is a fault: no further motion, put-backs still attempted."""

    def sweep(self, attr, name, simkw, run):
        ref = self.ref(run, **simkw)
        total = ref.waits if attr == "wait" else ref.dwells
        self.assertGreater(total, 3)
        for n in range(total):
            with self.subTest(config=name, call=attr, n=n):
                r = self.rig(**simkw)
                box = {}

                def hook(i, n=n, r=r, box=box):
                    if i == n:
                        box["k"] = len(r.attempts) - 1
                        box["last"] = [e for e in r.events if e[0] == "move"][-1:] \
                            and r.kind(r.attempts[-1])
                        box["prev"] = r.events[-2] if len(r.events) > 1 else None
                        raise Injected("%s failed" % attr)
                setattr(r, attr + "_hook", hook)
                r.run(**run)
                what = "%s: %s %d failed (after %s)" % (
                    name, attr, n, fmt(r.attempts[box["k"]:box["k"] + 1]) if "k" in box else "?")
                self.assertIn("k", box, what + ": the call was never reached")
                self.assertIsNotNone(r.err, what + ": the run ended without an error")
                self.no_motion_after(r, box["k"], what)
                self.never_off(r, what)
                self.assertEqual(T.snapshot(r.sim), r.before, what + ": not put back")
                # a wait right after a stroke move: that stroke is unchecked
                if attr == "wait" and box["prev"] and box["prev"][0] == "move" and \
                        r.kind(r.attempts[box["prev"][1]]) == "stroke":
                    self.unhomed(r, what)

    def test_every_wait(self):
        for name, simkw, runkw in CONFIGS:
            self.sweep("wait", name, simkw, dict({"AXIS": "XY", "PASSES": 2}, **runkw))

    def test_every_dwell(self):
        for name, simkw, runkw in CONFIGS:
            self.sweep("dwell", name, simkw, dict({"AXIS": "XY", "PASSES": 2}, **runkw))

    def test_stop_then_the_clean_up_wait_fails(self):
        # a Stop alone may return; a failed wait after it may not
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 2}, **runkw)
            ref = self.ref(run, **simkw)
            for stop_after in range(ref.sim.stops):
                with self.subTest(config=name, stop_after=stop_after):
                    r = self.rig(**simkw)
                    r.sim.stop_after = stop_after
                    real_stop = r.sim._stop_point
                    box = {}

                    def stop_point(r=r, box=box, real_stop=real_stop):
                        try:
                            real_stop()
                        except T.Stopped:
                            box["stopped"] = True
                            raise

                    def hook(i, r=r, box=box):
                        if box.get("stopped") and "k" not in box:
                            box["k"] = len(r.attempts) - 1
                            raise Injected("wait failed after the stop")
                    r.sim._stop_point = stop_point
                    r.wait_hook = hook
                    r.run(**run)
                    what = "%s: stop after %d, then the wait failed" % (name, stop_after)
                    self.assertIn("k", box, what + ": no wait after the stop")
                    self.assertIsNotNone(r.err)
                    self.no_motion_after(r, box["k"], what)
                    self.never_off(r, what)


class M3ReturnAndNudge(DragBase):
    """M3: a failed return move or nudge ends the sequence: a fault, no next
    axis, raised after the run is saved, the original error kept."""

    def check(self, r, k, what, text):
        self.assertIsNotNone(r.err, what + ": the run ended without an error")
        self.no_motion_after(r, k, what)
        self.assertEqual(r.axes_run(), ["x"], what + ": next axis run (%s)" % r.axes_run())
        self.assertIn(text, str(r.err) + repr(getattr(r.err, "__cause__", None))
                      + repr(getattr(r.err, "__context__", None)),
                      what + ": the original error is lost: %r" % (r.err,))
        self.assertTrue(r.fault(), what + ": no fault recorded")
        self.assertTrue(r.raw_saved(), what + ": readings not saved")
        self.never_off(r, what)

    def return_index(self, ref):
        # the first travel to the centre after the strokes of X
        ks = ref.kinds()
        first_stroke = ks.index("stroke")
        for k in range(first_stroke, len(ks)):
            if ks[k] == "travel" and [round(v, 3) for v in ref.attempts[k]["b"][:2]] == CENTRE:
                return k
        self.fail("no return move in the reference run: %s" % fmt(ref.attempts))

    def test_return_move(self):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 1}, **runkw)
            ref = self.ref(run, **simkw)
            k = self.return_index(ref)
            for when in ("before", "after"):
                with self.subTest(config=name, when=when):
                    r = self.rig(**simkw)

                    def hook(i, w, k=k, when=when):
                        if i == k and w == when:
                            raise Injected("return move failed %s queuing" % when)
                    r.move_hook = hook
                    r.run(**run)
                    self.check(r, k, "%s: return move fails %s queuing" % (name, when),
                               "return move failed")

    def test_nudges(self):
        # StealthChop 2209 with a cut: the nudges before the strokes and after
        name, simkw, runkw = CONFIGS[2]
        run = dict({"AXIS": "XY", "PASSES": 1}, **runkw)
        ref = self.ref(run, **simkw)
        ks = ref.kinds()
        ret = self.return_index(ref)
        nudges = [k for k in range(ret) if ks[k] == "nudge"]
        self.assertTrue(nudges, "no nudge in the reference run: %s" % fmt(ref.attempts))
        for k in nudges:
            for when in ("before", "after"):
                with self.subTest(nudge=k, when=when):
                    r = self.rig(**simkw)

                    def hook(i, w, k=k, when=when):
                        if i == k and w == when:
                            raise Injected("nudge failed %s queuing" % when)
                    r.move_hook = hook
                    r.run(**run)
                    self.check(r, k, "nudge %d fails %s queuing" % (k, when), "nudge failed")


class D6SlowSearch(DragBase):
    """D6: a StallGuard2 reading at the bottom at the printer's SGT: the SGT
    search runs on slow strokes, each checked, then the warm-up at test
    speed with the found SGT, checked."""
    SIM = {"kind": "tmc5160", "slow_reading": 4.2}
    RUN = {"AXIS": "X", "PASSES": 2, "SPEED": 100}

    def strokes(self, r):
        return [k for k, kd in enumerate(r.kinds()) if kd == "stroke"]

    def test_reference(self):
        r = self.ref(self.RUN, **self.SIM)
        st = self.strokes(r)
        speeds = [r.attempts[k]["v"] for k in st]
        slow = [k for k in st if r.attempts[k]["v"] < 100. - 1e-6]
        self.assertTrue(slow, "no slow SGT-search stroke: %s" % speeds)
        first_fast = min(k for k in st if r.attempts[k]["v"] >= 100. - 1e-6)
        self.assertTrue(all(k < first_fast for k in slow), speeds)
        # no stroke at the test speed while the reading there is at the
        # bottom (such a stroke cannot show a stall)
        for k in st:
            if r.attempts[k]["v"] >= 100. - 1e-6:
                sgt = r.attempts[k]["sgt"]["stepper_x"] or 0
                self.assertGreater(400. - 4.2 * 100. + 60. * sgt, 60.,
                                   "test-speed stroke %d at SGT %s reads at the bottom" % (k, sgt))
        self.assertEqual(T.snapshot(r.sim), r.before)

    def stall_check(self, k, ref, what):
        r = self.rig(stall=(ref.attempts[k]["n"], 150.), **self.SIM)
        r.run(**self.RUN)
        self.assertIsNotNone(r.err, what + ": no error")
        self.assertIn("stall", str(r.err), what + ": %s" % r.err)
        self.no_motion_after(r, k, what)
        self.unhomed(r, what)
        self.never_off(r, what)
        self.assertEqual(T.snapshot(r.sim), r.before, what + ": not put back")

    def test_stall_in_each_slow_stroke(self):
        ref = self.ref(self.RUN, **self.SIM)
        slow = [k for k in self.strokes(ref) if ref.attempts[k]["v"] < 100. - 1e-6]
        self.assertTrue(slow)
        for k in slow:
            with self.subTest(attempt=k):
                self.stall_check(k, ref, "stall in slow stroke %d" % k)

    def test_stall_in_the_test_speed_warm_up(self):
        ref = self.ref(self.RUN, **self.SIM)
        fast = [k for k in self.strokes(ref) if ref.attempts[k]["v"] >= 100. - 1e-6]
        n_measured = 2 * self.RUN["PASSES"]
        warm = fast[:-n_measured]
        self.assertTrue(warm, "no test-speed warm-up stroke")
        for k in warm + fast[-n_measured:][:1]:
            with self.subTest(attempt=k):
                self.stall_check(k, ref, "stall in test-speed stroke %d" % k)

    def test_unreadable_at_test_speed_stops_without_cfg_advice(self):
        # the reading cannot be lifted off the bottom at 100 mm/s
        r = self.rig(kind="tmc5160", slow_reading=40.)
        r.run(**self.RUN)
        self.assertIsNotNone(r.err)
        text = str(r.err)
        self.assertNotIn("driver_SGT", text)
        self.assertNotRegex(text, r"(?i)set\b.*\bin printer\.cfg")
        self.assertRegex(text, r"(?i)speed|current")
        ks = r.kinds()
        measured = [k for k in range(len(ks)) if ks[k] == "stroke"
                    and r.attempts[k]["v"] >= 100. - 1e-6]
        self.assertLessEqual(len(measured), 4, fmt(r.attempts))
        self.never_off(r, "unreadable")


class D6SlowSearch200(D6SlowSearch):
    """The same at 200 mm/s (Alan's Mercury run): a ladder of slow speeds."""
    SIM = {"kind": "tmc5160", "slow_reading": 2.0}
    RUN = {"AXIS": "X", "PASSES": 2, "SPEED": 200}

    def test_reference(self):
        r = self.ref(self.RUN, **self.SIM)
        st = self.strokes(r)
        speeds = [r.attempts[k]["v"] for k in st]
        self.assertTrue([v for v in speeds if v < 200. - 1e-6], speeds)
        for k in st:
            if r.attempts[k]["v"] >= 200. - 1e-6:
                sgt = r.attempts[k]["sgt"]["stepper_x"] or 0
                self.assertGreater(400. - 2.0 * 200. + 60. * sgt, 60., (k, sgt, speeds))
        self.assertEqual(T.snapshot(r.sim), r.before)

    def test_stall_in_each_slow_stroke(self):
        ref = self.ref(self.RUN, **self.SIM)
        slow = [k for k in self.strokes(ref) if ref.attempts[k]["v"] < 200. - 1e-6]
        self.assertTrue(slow)
        for k in slow:
            with self.subTest(attempt=k, v=ref.attempts[k]["v"]):
                self.stall_check(k, ref, "stall in slow stroke %d (%g mm/s)"
                                 % (k, ref.attempts[k]["v"]))

    def test_stall_in_the_test_speed_warm_up(self):
        ref = self.ref(self.RUN, **self.SIM)
        fast = [k for k in self.strokes(ref) if ref.attempts[k]["v"] >= 200. - 1e-6]
        warm = fast[:-2 * self.RUN["PASSES"]]
        self.assertTrue(warm)
        for k in warm:
            with self.subTest(attempt=k):
                self.stall_check(k, ref, "stall in test-speed warm-up %d" % k)

    def test_unreadable_at_test_speed_stops_without_cfg_advice(self):
        r = self.rig(kind="tmc5160", slow_reading=40.)
        r.run(**self.RUN)
        self.assertIsNotNone(r.err)
        self.assertNotIn("driver_SGT", str(r.err))
        self.never_off(r, "unreadable")


class Shutdown(DragBase):
    """Klipper shuts down at each stage: nothing is moved or written after."""

    def check(self, r, k, what, last=False):
        if not last:        # (after the very last move nothing is left to notice it)
            self.assertIsNotNone(r.err, what + ": no error")
        if r.err is not None:
            self.assertRegex(str(r.err), r"(?i)shut ?down", what + ": %s" % r.err)
        self.no_motion_after(r, k, what)
        self.assertEqual(r.after_down, [], what + ": written into a shutdown")
        self.never_off(r, what)

    def test_after_each_move(self):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 1}, **runkw)
            ref = self.ref(run, **simkw)
            for k in range(len(ref.attempts)):
                with self.subTest(config=name, attempt=k):
                    r = self.rig(**simkw)

                    def hook(i, w, k=k, r=r):
                        if i == k and w == "after":
                            r.down = True
                    r.move_hook = hook
                    r.run(**run)
                    self.check(r, k, "%s: shutdown after move %d (%s)"
                               % (name, k, fmt(ref.attempts[k:k + 1])),
                               last=k == len(ref.attempts) - 1)

    def test_during_each_wait(self):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 1}, **runkw)
            ref = self.ref(run, **simkw)
            for n in range(ref.waits):
                with self.subTest(config=name, wait=n):
                    r = self.rig(**simkw)
                    box = {}

                    def hook(i, n=n, r=r, box=box):
                        if i == n:
                            box["k"] = len(r.attempts) - 1
                            r.down = True
                    r.wait_hook = hook
                    r.run(**run)
                    self.check(r, box["k"], "%s: shutdown in wait %d" % (name, n),
                               last=box["k"] == len(ref.attempts) - 1)


class StopPressed(DragBase):
    """Stop at each stage: not a fault. No stroke after it, the way back to
    the centre allowed, nothing unhomed, no next axis."""

    def test_each_stop_point(self):
        for name, simkw, runkw in CONFIGS:
            run = dict({"AXIS": "XY", "PASSES": 2}, **runkw)
            ref = self.ref(run, **simkw)
            x_ret = M3ReturnAndNudge.return_index(self, ref)
            for n in range(ref.sim.stops):
                with self.subTest(config=name, stop_after=n):
                    r = self.rig(**simkw)
                    r.sim.stop_after = n
                    box = {}
                    real_stop = r.sim._stop_point

                    def stop_point(r=r, box=box, real_stop=real_stop):
                        try:
                            real_stop()
                        except T.Stopped:
                            box["k"] = len(r.attempts) - 1
                            raise
                    r.sim._stop_point = stop_point
                    r.run(**run)
                    what = "%s: stop after %d" % (name, n)
                    self.assertIsInstance(r.err, T.Stopped, what + ": %r" % (r.err,))
                    after = r.attempts[box["k"] + 1:]
                    self.assertTrue(all(r.kind(a) in ("travel", "nudge") for a in after),
                                    what + ": moved after the stop: %s" % fmt(after))
                    self.assertEqual([round(v, 3) for v in r.sim.th.pos[:2]], CENTRE, what)
                    self.assertEqual(r.sim.cleared, [], what)
                    self.assertEqual(r.lost, [], what)
                    if box["k"] < x_ret:            # stopped during X: no Y
                        self.assertEqual(r.axes_run(), ["x"], what + ": next axis run")
                    self.assertEqual(T.snapshot(r.sim), r.before, what)
                    self.never_off(r, what)


class M4FromDrag(DragBase):
    """M4 use: drag's unhome goes through exp_homing._unhome, which notes the
    lost position, also where Klipper cannot clear the homed state."""

    def test_stall_without_clear_homing_state(self):
        ref = self.ref({"AXIS": "X", "PASSES": 2})
        k = [k for k, kd in enumerate(ref.kinds()) if kd == "stroke"][3]
        r = self.rig(can_clear=False, stall=(ref.attempts[k]["n"], 150.))
        r.run(AXIS="X", PASSES=2)
        self.assertIsNotNone(r.err)
        self.no_motion_after(r, k, "stall, no clear_homing_state")
        self.never_off(r, "stall, no clear_homing_state")
        self.assertTrue(any("x" in a and "y" in a and not c for a, _, c in r.lost),
                        "position-lost not noted: %s" % r.lost)
        self.assertIn("G28", str(r.err))

    def test_stall_with_clear_homing_state(self):
        ref = self.ref({"AXIS": "X", "PASSES": 2})
        k = [k for k, kd in enumerate(ref.kinds()) if kd == "stroke"][3]
        r = self.rig(stall=(ref.attempts[k]["n"], 150.))
        r.run(AXIS="X", PASSES=2)
        self.no_motion_after(r, k, "stall")
        self.assertEqual(r.sim.cleared, ["xy"])
        self.never_off(r, "stall")


# --------------------------------------------------------- the Klipper module
import test_driver_report as DR                           # noqa: E402

ext = DR.ext


class CmdError(Exception):
    pass


class Gcmd:
    error = CmdError

    def __init__(self, **kw):
        self.p = {k.upper(): str(v) for k, v in kw.items()}
        self.out = []

    def get(self, k, default=None):
        return self.p.get(k, default)

    def get_int(self, k, default=None, minval=None, maxval=None):
        return int(self.p[k]) if k in self.p else default

    def get_float(self, k, default=None, minval=None, maxval=None, above=None, below=None):
        return float(self.p[k]) if k in self.p else default

    def get_commandline(self):
        return " ".join("%s=%s" % kv for kv in self.p.items())

    def respond_info(self, m):
        self.out.append(m)


class Th:
    def __init__(self, ml):
        self.ml, self.pos, self.moves = ml, [150., 150., 20., 0.], []
        self.homed = "xyz"
        self.fail_move = None
        self.wait_fail = None
        self.waits = 0

    def get_position(self):
        return list(self.pos)

    def manual_move(self, coord, speed):
        self.moves.append(([None if c is None else float(c) for c in coord[:3]], speed))
        if self.fail_move is not None and len(self.moves) - 1 == self.fail_move:
            raise Injected("move %d failed" % self.fail_move)
        self.pos[:3] = [p if c is None else float(c) for p, c in zip(self.pos, coord[:3])]

    def move(self, coord, speed):
        self.manual_move(coord, speed)

    def wait_moves(self):
        self.waits += 1
        if self.wait_fail is not None and self.wait_fail(self.waits):
            raise Injected("wait failed")

    def dwell(self, s):
        pass

    def get_last_move_time(self):
        return 1.

    def get_status(self, t=None):
        return {"homed_axes": self.homed}

    def get_kinematics(self):
        return self.kin

    def flush_step_generation(self):
        pass


class Printer:
    def __init__(self, objs):
        self.objs = objs
        self.down = False
        self.command_error = CmdError

    def lookup_object(self, name, default=None):
        return self.objs.get(name, default)

    def is_shutdown(self):
        return self.down

    def get_start_args(self):
        return {}


def make_ml(tmp):
    ml = ext.MotionCal.__new__(ext.MotionCal)
    th = Th(ml)
    th.kin = types.SimpleNamespace()        # no clear_homing_state
    ml.printer = Printer({"toolhead": th})
    ml.th = th
    ml.sent = []
    ml.gcode = types.SimpleNamespace(run_script_from_command=ml.sent.append,
                                     run_script=ml.sent.append,
                                     respond_info=lambda m: None)
    ml.reactor = types.SimpleNamespace(monotonic=lambda: 0.)
    ml.data_dir = tmp
    ml.settings = {}
    ml.changes = None
    ml._lost = None
    ml.travel_speed = 150.
    ml.test_z = 20.
    ml.notes = []
    ml.web = types.SimpleNamespace(task=None, seq=None, last=None, note=ml.notes.append,
                                   stage="", dashboard_script=None,
                                   _busy_reason=lambda: None,
                                   progress=lambda *a, **k: None,
                                   set_span=lambda *a, **k: None)
    st = {"rotation_distance": 40., "full_steps_per_rotation": 200, "microsteps": 16,
          "gear_ratio": 1., "electrical_period_mm": 0.8}
    ml.info = {"kinematics": "corexy",
               "axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.},
                        "z": {"min": 0., "max": 250.}},
               "limits": {"max_velocity": 300., "max_accel": 5000.},
               "steppers": {"stepper_x": dict(st, driver=None),
                            "stepper_y": dict(st, driver=None),
                            "stepper_z": dict(st, driver=None)},
               "accelerometers": [], "conflicts": [], "missing": [], "warnings": []}
    ml.phase = types.SimpleNamespace(engine=None, error="off")
    ml.accel_per_hz = 60.
    ml.executed = []
    ml._execute = lambda gcmd, tests, *a, **k: ml.executed.append(list(tests))
    ml._msg = lambda gcmd, text: gcmd.respond_info(text)
    return ml


def _plan(ml, axis):
    return {"tunable": True, "reason": "", "field_name": "sgthrs", "section": "x",
            "option": "o"}


# commands that move the toolhead: (name, handler(ml, gcmd), params)
def moving_commands():
    from motioncal.mech import steps, zlash
    out = []
    for c, p in (("ACCEL_CHECK", {}), ("TEST_SHAPER", {"AXIS": "X"}),
                 ("TEST_RINGING", {}), ("TEST_BEDMAP", {}), ("TUNE_DRIVER", {}),
                 ("TEST_LIMITS", {}), ("TUNE_STEALTHCHOP", {"STEPPER": "stepper_x"}),
                 ("EXCITE", {"AXIS": "X", "FREQ": 50}), ("TUNE_HOMING", {"AXIS": "X"}),
                 ("TEST_EXTRUDER", {"NO_FILAMENT": 1}),
                 ("TUNE_EXTRUDER", {"NO_FILAMENT": 1}), ("TEST_BELTS", {}),
                 ("MOTOR_SURVEY", {}), ("TEST_VIBRATIONS", {}), ("AXES_MAP", {}),
                 ("PHASE_CALIBRATE", {}), ("PHASE_VERIFY", {})):
        out.append((c, (lambda ml, g, c=c: getattr(ml, "cmd_MOTIONCAL_" + c)(g)), p))
    out.append(("TEST_DRAG", drag.cmd_test_drag, {"AXIS": "X", "CURRENT_CUT": 0}))
    out.append(("STEP_CHECK", steps.command, {}))
    out.append(("TEST_Z_BACKLASH", zlash.command, {}))
    return out


def stubs():
    """Module checks that would refuse on this bare printer for reasons of
    their own, so that each command reaches its guard."""
    from motioncal import exp_stealth, exp_extruder, exp_homing
    from motioncal.mech import zlash, steps
    probe = types.SimpleNamespace(name="probe")
    return [mock.patch.object(exp_stealth, "precheck", lambda ml, g: None),
            mock.patch.object(exp_extruder, "precheck", lambda ml, g, tune=False: True),
            mock.patch.object(exp_homing, "live_plan", _plan),
            mock.patch.object(exp_homing, "_options", lambda g, p, a: {"park": None}),
            mock.patch.object(zlash, "find_probe", lambda printer: probe),
            mock.patch.object(steps, "_cannot", lambda ml: None),
            mock.patch.object(zlash, "_why", lambda p: None),
            mock.patch.object(zlash, "options", lambda ml, g, p: {
                "x": 150., "y": 150., "step": .4, "repeats": 6}),
            mock.patch.object(ext.MotionCal, "_check_disk", lambda self, g: None,
                              create=True),
            mock.patch.object(ext.MotionCal, "_check_memory", lambda self, g, t: None,
                              create=True)]


class M4Sticky(unittest.TestCase):
    def setUp(self):
        import logging
        logging.disable(logging.CRITICAL)
        self.tmp = tempfile.mkdtemp()
        self.patches = stubs()
        for p in self.patches:
            p.start()

    def tearDown(self):
        import logging
        logging.disable(logging.NOTSET)
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def call(self, ml, fn, params):
        """(error, acted, gcmd, passed): acted = a run started, a move or a
        script sent; passed = _guard(moves=True) let it through."""
        g = Gcmd(CONFIRM=1, **params)
        before = (len(ml.executed), len(ml.th.moves), len(ml.sent))
        passed = []
        real = ml._guard

        def guard(gcmd, moves=True):
            ok = real(gcmd, moves=moves)
            if moves and ok:
                passed.append(True)
            return ok
        ml._guard = guard
        err = None
        try:
            fn(ml, g)
        except Exception as e:
            err = e
        acted = (len(ml.executed), len(ml.th.moves), len(ml.sent)) != before
        return err, acted, g, bool(passed)

    def lose(self, ml):
        from motioncal import exp_homing
        exp_homing._unhome(ml, "xy", "a possible stall in the rail drag map")

    def test_unhome_without_clear_homing_state_sets_it(self):
        ml = make_ml(self.tmp)
        self.lose(ml)
        lost = ml.position_lost()
        self.assertTrue(lost)
        self.assertEqual(lost["axes"], "xy")
        st = ml.position_lost_status()
        self.assertEqual(st["axes"], "XY")
        self.assertTrue(st["homed_shown"])
        with self.assertRaises(CmdError) as cm:
            ml._guard(Gcmd(CONFIRM=1))
        self.assertIn("G28", str(cm.exception))
        self.assertEqual(ml.th.moves, [])

    def test_a_clear_that_does_not_take_sets_it(self):
        ml = make_ml(self.tmp)
        ml.th.kin = types.SimpleNamespace(clear_homing_state=lambda axes: None)
        self.lose(ml)
        self.assertTrue(ml.position_lost())
        with self.assertRaises(CmdError):
            ml._guard(Gcmd(CONFIRM=1))

    def test_every_moving_command_refuses(self):
        unreached, bad = [], []
        for name, fn, params in moving_commands():
            ml = make_ml(self.tmp)
            err0, acted0, _, passed0 = self.call(ml, fn, params)
            ml = make_ml(self.tmp)
            self.lose(ml)
            err, acted, g, passed = self.call(ml, fn, params)
            if acted:
                bad.append("%s acted while the position was lost (executed %s, moves %s, "
                           "sent %s)" % (name, ml.executed, ml.th.moves, ml.sent))
                continue
            if not isinstance(err, CmdError):
                bad.append("%s: refusal is not a command error: %r (said %s)"
                           % (name, err, g.out))
                continue
            if acted0 or passed0:
                if "may be lost" not in str(err):
                    bad.append("%s: refused for another reason: %s" % (name, err))
            else:
                unreached.append("%s (%r)" % (name, err0))
        self.assertEqual(bad, [])
        # every command must be reachable on this printer, or the check above
        # proves nothing for it
        self.assertEqual(unreached, [])

    def test_square_file_moves_nothing(self):
        from motioncal.mech import square
        ml = make_ml(self.tmp)
        self.lose(ml)
        for cmd, fn, _ in square.COMMANDS:
            try:
                fn(ml, Gcmd(CONFIRM=1))
            except Exception:
                pass
        self.assertEqual(ml.th.moves, [])
        self.assertEqual(ml.executed, [])

    def rail(self, name):
        return types.SimpleNamespace(get_name=lambda: name)

    def test_cleared_by_homing(self):
        ml = make_ml(self.tmp)
        self.lose(ml)
        hs = types.SimpleNamespace(get_axes=lambda: [0, 1])
        ml._homed_rails(hs, [self.rail("stepper_x"), self.rail("stepper_y")])
        self.assertIsNone(ml.position_lost())
        err, acted, _, _ = self.call(ml, lambda m, g: m.cmd_MOTIONCAL_TEST_SHAPER(g), {"AXIS": "X"})
        self.assertIsNone(err)
        self.assertTrue(acted)

    def test_homing_x_alone_keeps_y(self):
        ml = make_ml(self.tmp)
        self.lose(ml)
        ml._homed_rails(types.SimpleNamespace(get_axes=lambda: [0]), [self.rail("stepper_x")])
        self.assertEqual(ml.position_lost()["axes"], "y")
        err, acted, _, _ = self.call(ml, lambda m, g: m.cmd_MOTIONCAL_TEST_SHAPER(g), {"AXIS": "X"})
        self.assertIsInstance(err, CmdError)
        self.assertFalse(acted)

    def test_a_failed_homing_keeps_it(self):
        ml = make_ml(self.tmp)
        self.lose(ml)
        hs = types.SimpleNamespace(get_axes=lambda: [0, 1], homing_successful=False)
        ml._homed_rails(hs, [self.rail("stepper_x"), self.rail("stepper_y")])
        self.assertTrue(ml.position_lost())

    def test_the_handler_is_registered_for_klippers_event(self):
        src = open(os.path.join(HERE, "..", "klippy_extras", "motioncal.py")).read()
        i = src.index("    def __init__(self, config):")
        j = src.index("\n    def ", i + 10)
        self.assertRegex(src[i:j], r'register_event_handler\(\s*"homing:home_rails_end"')
        # Klipper and Kalico send it as (homing_state, rails)
        for p in ("/home/claude/ref/klipper/klippy/extras/homing.py",
                  "/tmp/kalico_src/main/klippy/extras/homing.py",
                  "/tmp/kalico_src/be/klippy/extras/homing.py"):
            if os.path.exists(p):
                self.assertIn('send_event("homing:home_rails_end", self, rails)', open(p).read(), p)

    def test_everything_sequence_stops_after_a_test_that_lost_the_position(self):
        ml = make_ml(self.tmp)
        order = []

        def vib(gcmd, run_dir, center):
            order.append("vibrations")
            ml.position_lost_set("xy", "a test lost it", cleared=False)

        def axes(gcmd, run_dir, center):
            order.append("axes")
            ml.th.manual_move([10., 10., 20.], 100.)
        ml._test_vibrations = vib
        ml._test_axes = axes
        ml._save_limits = lambda: None
        ml._restore_limits = lambda s: None
        ml._driver_snapshot = lambda: {}
        ml._center = lambda g: [150., 150., 20.]
        ml._save_meta = lambda d, m: None
        ml._phase_state = lambda: None
        ml._stop_point = lambda: None
        ml._as_error = lambda g, e: g.error("MotionCal: %s" % e)
        meta = {"errors": [], "warnings": [], "done": []}
        try:
            ml._execute_tests(Gcmd(CONFIRM=1), ["drivers", "vibrations", "axes"],
                              self.tmp, meta)
        except Exception:
            pass
        self.assertEqual(order, ["vibrations"])
        self.assertNotIn([10., 10., 20.], [m[0] for m in ml.th.moves])


# ------------------------------------------------------------- M5: ringing
import test_0440_B_exptests as EX                         # noqa: E402
from motioncal import exp_tests as et                     # noqa: E402


class M5Ringing(unittest.TestCase):
    def setUp(self):
        import logging
        logging.disable(logging.CRITICAL)
        self._save = et._save_clients
        et._save_clients = lambda *a, **k: None

    def tearDown(self):
        import logging
        logging.disable(logging.NOTSET)
        et._save_clients = self._save

    def ring(self, ml):
        gcmd = EX.GCmd(AXIS="XY", SHAPERS="ei:55", ROUNDS=1, STROKES=3)
        meta = {"errors": []}
        err = None
        try:
            et.ringing(ml, gcmd, "/nonexistent", [150., 150., 20.], meta)
        except Exception as e:
            err = e
        return err, meta

    def counted(self, ml):
        th = ml.th
        th.n_waits, th.n_moves, th.log = 0, 0, []
        real_move = th.move

        def wait():
            th.n_waits += 1
            th.log.append(("wait", th.n_waits))
            if getattr(th, "fail_wait", None) and th.fail_wait(th.n_waits):
                raise Injected("wait failed")

        def move(pos, speed):
            th.n_moves += 1
            th.log.append(("move", th.n_moves))
            if getattr(th, "fail_move", None) == th.n_moves:
                raise Injected("stroke failed")
            real_move(pos, speed)
        th.wait_moves, th.move = wait, move
        real_m = ml._move

        def m(pos, speed):
            th.log.append(("_move", list(pos)))
            real_m(pos, speed)
        ml._move = m
        return ml

    def put_back(self, ml, before):
        self.assertEqual(et._shaper_state(ml), before)

    def test_put_back_when_the_first_wait_of_the_clean_up_raises(self):
        ref = self.counted(EX.ML())
        before = et._shaper_state(ref)
        self.assertIsNone(self.ring(ref)[0])
        last = ref.th.n_waits
        ml = self.counted(EX.ML())
        ml.th.fail_wait = lambda n: n == last
        err, meta = self.ring(ml)
        self.put_back(ml, before)

    def test_after_a_failed_stroke_no_move_and_put_back_even_if_waits_fail(self):
        before = et._shaper_state(EX.ML())
        for k in (1, 2, 4):
            with self.subTest(stroke=k):
                ml = self.counted(EX.ML())
                ml.th.fail_move = k
                box = {}
                orig = ml.th.move

                def move(pos, speed, box=box, orig=orig, ml=ml):
                    try:
                        orig(pos, speed)
                    except Injected:
                        box["at"] = len(ml.th.log)
                        ml.th.fail_wait = lambda n: True
                        raise
                ml.th.move = move
                err, meta = self.ring(ml)
                self.assertIsInstance(err, Injected)
                after = [e for e in ml.th.log[box["at"]:] if e[0] in ("move", "_move")]
                self.assertEqual(after, [], "moved after the failed stroke: %s" % after)
                self.put_back(ml, before)


# ---------------------------------------------------------- M5: vibrations
class M5Vibrations(unittest.TestCase):
    def setUp(self):
        import logging
        logging.disable(logging.CRITICAL)
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        import logging
        logging.disable(logging.NOTSET)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ml(self):
        ml = make_ml(self.tmp)
        ml._cfg_limits = lambda: (300., 5000.)
        ml._chips = lambda g: []
        ml._set_limits = lambda v=None, a=None: None
        ml.offload = lambda f, *a, **k: f(*a, **k)
        ml._find_cruise = lambda segs: []
        ml.stops = 0
        ml.stop_after = None

        def stop_point():
            from motioncal import webapi
            ml.stops += 1
            if ml.stop_after is not None and ml.stops > ml.stop_after:
                raise webapi.Stopped("stop asked")
        ml._stop_point = stop_point
        return ml

    def vib(self, ml):
        g = Gcmd(VIB_MAX_SPEED=60, VIB_SPEED_STEP=20)
        try:
            ml._test_vibrations(g, self.tmp, [150., 150., 20.])
        except BaseException as e:
            return e
        return None

    def test_reference_returns_to_the_centre(self):
        ml = self.ml()
        self.assertIsNone(self.vib(ml))
        self.assertEqual(ml.th.moves[-1][0][:2], [150., 150.])

    def test_no_return_after_an_error_at_each_move(self):
        ref = self.ml()
        self.vib(ref)
        for k in range(len(ref.th.moves) - 1):
            with self.subTest(move=k):
                ml = self.ml()
                ml.th.fail_move = k
                err = self.vib(ml)
                self.assertIsInstance(err, Injected)
                self.assertEqual(len(ml.th.moves), k + 1,
                                 "moves after the error: %s" % ml.th.moves[k + 1:])

    def test_no_return_after_a_failed_wait(self):
        ref = self.ml()
        self.vib(ref)
        for n in range(1, ref.th.waits + 1):
            with self.subTest(wait=n):
                ml = self.ml()
                box = {}

                def fail(i, n=n, ml=ml, box=box):
                    if i == n:
                        box["k"] = len(ml.th.moves)
                        return True
                    return False
                ml.th.wait_fail = fail
                err = self.vib(ml)
                if "k" in box:
                    self.assertIsNotNone(err)
                    self.assertEqual(ml.th.moves[box["k"]:], [])

    def test_stop_may_return(self):
        ref = self.ml()
        self.vib(ref)
        for n in range(ref.stops):
            with self.subTest(stop_after=n):
                ml = self.ml()
                ml.stop_after = n
                err = self.vib(ml)
                self.assertEqual(type(err).__name__, "Stopped")
                self.assertEqual(ml.th.moves[-1][0][:2], [150., 150.])

    def test_no_return_in_a_shutdown_or_with_the_position_lost(self):
        for how in ("shutdown", "lost"):
            with self.subTest(how=how):
                ml = self.ml()
                ml.stop_after = 2

                def stop_point(ml=ml, how=how):
                    # a Stop (may return) that comes after a shutdown or
                    # after the position was noted lost: no return then
                    from motioncal import webapi
                    ml.stops += 1
                    if ml.stops == 3:
                        if how == "shutdown":
                            ml.printer.down = True
                        else:
                            ml.position_lost_set("xy", "test", cleared=False)
                        raise webapi.Stopped("stop asked")
                ml._stop_point = stop_point
                n0 = []
                orig = ml.th.manual_move

                def mm(c, v, ml=ml, orig=orig):
                    if ml.printer.down or ml._lost:
                        n0.append(c)
                    orig(c, v)
                ml.th.manual_move = mm
                self.vib(ml)
                self.assertEqual(n0, [])


class NeverMotorsOff(unittest.TestCase):
    """No MotionCal code sends M84 / M18 or switches X/Y motors off: on a
    belted Z (Voron 2.4) the bed or gantry sinks."""

    def test_source(self):
        import re
        bad = []
        root = os.path.join(HERE, "..")
        for sub in ("motioncal", "klippy_extras"):
            for dp, _, fns in os.walk(os.path.join(root, sub)):
                for fn in fns:
                    if not fn.endswith(".py"):
                        continue
                    path = os.path.join(dp, fn)
                    for no, line in enumerate(open(path, encoding="utf-8"), 1):
                        code = line.split("#")[0]
                        if re.search(r"""run_script\w*\(\s*[rbuf]?["']\s*(M84|M18)\b""", code) \
                                or "motor_off(" in code:
                            bad.append("%s:%d: %s" % (os.path.relpath(path, root), no, line.strip()))
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
