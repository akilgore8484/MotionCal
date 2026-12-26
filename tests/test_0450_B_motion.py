"""0.45.0 helper B: the rail drag map's moves after a fault, and the SGT
search on slow strokes.

M1: a stroke counts as unchecked from before its move is asked for; only a
    move Klipper refused with the commanded position unchanged clears it.
M2: a wait for the moves that fails is a fault: nothing more moves, every
    put-back is still tried, X and Y are marked as not homed.
M3: a move back (or the short tuning move) that fails ends the run: no next
    axis, the error is raised once the readings are saved, with the error
    that came before it.
M4: X and Y are always marked through exp_homing._unhome, which notes the
    lost position for MotionCal also where Klipper cannot clear it.
D6: StallGuard2 readings that fall as the speed rises: the SGT search starts
    on slow strokes and climbs to the test speed.
D7: the warm-up strokes are kept in the raw readings, marked as such.
D8: a reading at zero is said as what was read, not as "no reading".

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import mech                                # noqa: E402
from motioncal.mech import drag                           # noqa: E402
import test_mech_drag as T                                # noqa: E402
from test_0441_B_safety import homing, CENTRE              # noqa: E402


def long_strokes(sim):
    return [k for k, m in enumerate(sim.th.moves) if abs(m["b"][0] - m["a"][0]) > 200.]


class SpeedDriver(T.Driver):
    """A StallGuard2 driver whose reading falls as the speed rises, as on
    Alan's Mercury (TMC5160) and SecKit (TMC2240): about C / v, lifted by
    `gain` per SGT step. With C 17000 and SGT 1: about 325 at 40 mm/s, 70 at
    100 mm/s and 0 at 200 mm/s."""
    C, OFFSET = 17000., 100.

    def __init__(self, *a, **kw):
        self.gain = kw.pop("gain", 15.)
        self.C = kw.pop("C", SpeedDriver.C)
        self.OFFSET = kw.pop("offset", SpeedDriver.OFFSET)
        T.Driver.__init__(self, *a, **kw)

    def stealth_now(self):
        # StealthChop below the driver's own threshold speed (hybrid mode)
        f = self.fields.values
        if not f.get("en_pwm_mode"):
            return False
        thr = f.get("tpwmthrs", 0)
        if thr >= drag.TPWMTHRS_MAX:
            return False
        vel = self.sim.th.state(self.sim.now)[1]
        return vel < drag.threshold_speed(thr, 12e6, 40. / 3200, f.get("mres", 4))

    def value(self):
        pos, vel, axis, d = self.sim.th.state(self.sim.now)
        if vel <= 0:
            return 0
        f = self.load(axis, pos, d, self.sim.now)
        v = self.C / vel - self.OFFSET + self.gain * (self.fields.values.get("sgt", 0) - 1)
        return int(max(0, min(1023, round(v * (1.0 - f) + self.rng.gauss(0, self.noise)))))


def tstep(v_thr):
    """TPWMTHRS for a threshold speed, as Klipper works it out (mres 4)."""
    return int(12e6 * (40. / 3200) / 16 / v_thr)


def mercury(gain=15., load=None, kind="tmc5160", **fields):
    """CoreXY with two such TMC5160 at SGT 1, 400 mm of X travel."""
    sim = T.Sim(kind=kind, x=(0., 390.), y=(0., 395.), drivers={})
    kw = dict({"sgt": 1, "tcoolthrs": 40}, **fields)
    dk = {k: kw.pop(k) for k in ("C", "offset") if k in kw}
    sim.drivers = {n: SpeedDriver(kind, sim, load, gain=gain, **dict(kw, **dk))
                   for n in ("stepper_x", "stepper_y")}
    for n, d in sim.drivers.items():
        sim.info["steppers"][n]["driver"] = {"section": "%s %s" % (kind, n), "run_current": 0.8}
    return homing(sim)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "raw"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_drag(self, sim, **kv):
        self.meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        kv = dict({"CONFIRM": 1, "CURRENT_CUT": 0}, **kv)
        drag.run(sim, T.Gcmd(**kv), self.dir, list(sim.th.pos), self.meta)

    def raw(self):
        with open(os.path.join(self.dir, "raw", "drag.json")) as fh:
            return json.load(fh)

    def make(self, **kw):
        return homing(T.Sim(**kw))


class M1Unchecked(Base):
    def test_a_stroke_queued_and_then_raising_is_unchecked(self):
        # Klipper took the move (commanded position changed), then something
        # raised: 0.44.1 set the marker after _move and returned to the centre
        sim = self.make(semin=3)
        real = sim.th.manual_move
        n = [0]

        def manual_move(xyz, speed):
            real(xyz, speed)
            if abs(speed - 100.) < 1e-6:
                n[0] += 1
                if n[0] == 3:
                    raise RuntimeError("toolhead:manual_move handler failed")
        sim.th.manual_move = manual_move
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)             # nothing after it
        self.assertNotEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(T.snapshot(sim), before)              # put back all the same
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["moved_after"]), ("unchecked", False))
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        text = str(cm.exception)
        self.assertIn("before its readings were checked for a stall", text)
        self.assertIn("Home the printer (G28)", text)

    def test_a_refused_stroke_is_not_unchecked(self):
        # refused before anything was queued: the position is known, the run
        # may go back to the centre
        sim = self.make()
        real = sim.th.manual_move
        n = [0]

        def manual_move(xyz, speed):
            if abs(speed - 100.) < 1e-6:
                n[0] += 1
                if n[0] == 3:
                    raise RuntimeError("Move out of range")
            real(xyz, speed)
        sim.th.manual_move = manual_move
        with self.assertRaises(RuntimeError):
            self.run_drag(sim, AXIS="X")
        self.assertEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(sim.cleared, [])
        self.assertNotIn("fault", self.meta["drag"])

    def test_the_short_tuning_move_queued_and_raising_is_unchecked(self):
        sim = self.make(en_spreadcycle=0)
        real = sim.th.manual_move

        def manual_move(xyz, speed):
            real(xyz, speed)
            if abs(speed - drag.NUDGE_SPEED) < 1e-6:
                raise RuntimeError("handler failed")
        sim.th.manual_move = manual_move
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X", CURRENT_CUT=25)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        self.assertEqual(sim.cleared, ["xy"])
        self.assertFalse(long_strokes(sim))
        self.assertEqual([d.amps() for d in sim.drivers.values()], [0.8, 0.8])


class M2Waits(Base):
    def failing_wait(self, sim, at):
        real = sim.th.wait_moves
        n = [0]

        def wait_moves():
            n[0] += 1
            if n[0] == at:
                raise RuntimeError("step generation failed")
            real()
        sim.th.wait_moves = wait_moves

    def test_a_wait_that_fails_before_the_strokes_moves_nothing_more(self):
        sim = self.make(semin=5, tcoolthrs=80)
        before = T.snapshot(sim)
        self.failing_wait(sim, 2)           # the standstill after the driver changes
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        self.assertFalse(long_strokes(sim))
        self.assertEqual(len(sim.th.moves), 1)                 # the travel to the start only
        self.assertEqual(T.snapshot(sim), before)              # every put-back tried
        self.assertEqual(sim.cleared, ["xy"])
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["moved_after"]), ("wait", False))
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        text = str(cm.exception)
        self.assertIn("waiting for the moves to finish failed", text)
        self.assertIn("step generation failed", text)
        self.assertIn("Nothing else was moved", text)
        self.assertIn("Home the printer (G28)", text)

    def test_a_wait_that_fails_in_a_stroke_leaves_it_unchecked(self):
        sim = self.make()
        self.failing_wait(sim, 4)           # the first warm-up stroke
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X")
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        self.assertEqual(sim.cleared, ["xy"])

    def test_the_wait_after_the_strokes_failing_stops_the_way_back(self):
        sim = self.make(semin=5, tcoolthrs=80)
        before = T.snapshot(sim)
        n_waits = [0]
        real = sim.th.wait_moves

        def count():
            n_waits[0] += 1
            real()
        sim.th.wait_moves = count
        self.run_drag(sim, AXIS="X")
        total = n_waits[0]
        # the same run, with the wait right after the last stroke failing
        sim = self.make(semin=5, tcoolthrs=80)
        self.failing_wait(sim, total - 1)    # (the last: the wait for the way back)
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X")
        self.assertEqual(T.snapshot(sim), before)
        # the move back was queued and its wait failed: position not certain
        f = self.meta["drag"]["fault"]
        self.assertIn(f["kind"], ("wait", "return"))
        self.assertEqual(sim.cleared, ["xy"])


class M3WayBack(Base):
    def test_a_failing_move_back_ends_the_run_with_no_next_axis(self):
        sim = self.make()
        real = sim._move

        def move(xyz, v):
            if list(xyz[:2]) == CENTRE:
                raise RuntimeError("Move out of range")      # refused, nothing queued
            real(xyz, v)
        sim._move = move
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["lost"], f["axis"]), ("return", False, "x"))
        text = str(cm.exception)
        self.assertIn("the move back to the centre failed (Move out of range)", text)
        self.assertIn("no further axis was run", text)
        self.assertIn("The position is known", text)
        self.assertEqual(sim.cleared, [])
        # raised after the readings were saved, and the stored run says so
        self.assertGreater(len(self.raw()["x"]["motors"]["stepper_x"]["raw"]), 300)
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        self.assertTrue(any("move back to the centre failed" in t for t in r["text"]), r["text"])
        self.assertNotEqual(r["verdict"], "none")

    def test_a_move_back_queued_and_raising_marks_the_axes(self):
        sim = self.make()
        real = sim._move

        def move(xyz, v):
            real(xyz, v)
            if list(xyz[:2]) == CENTRE:
                raise RuntimeError("handler failed")
        sim._move = move
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertEqual(self.meta["drag"]["fault"]["lost"], True)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertIn("Home the printer (G28)", str(cm.exception))

    def test_a_stop_and_then_a_failing_move_back_keeps_both(self):
        sim = self.make()
        sim.stop_after = 4
        real = sim._move

        def move(xyz, v):
            if list(xyz[:2]) == CENTRE:
                raise RuntimeError("Move out of range")
            real(xyz, v)
        sim._move = move
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = str(cm.exception)
        self.assertIn("was stopped", text)
        self.assertIn("Move out of range", text)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "return")

    def test_a_failing_tuning_move_after_the_test_ends_the_run(self):
        # a motor that runs StealthChop anyway gets a short move at its own
        # current after the test; 0.44.1 logged its failure and went on to Y
        sim = self.make(en_spreadcycle=0)
        real = sim._move
        state = {"after": False}

        def move(xyz, v):
            if state["after"] and abs(v - drag.NUDGE_SPEED) < 1e-6:
                raise RuntimeError("Move out of range")
            real(xyz, v)
        sim._move = move
        real_restore = drag._restore_current

        def restore(*a, **kw):
            state["after"] = True
            return real_restore(*a, **kw)
        drag._restore_current = restore
        try:
            with self.assertRaises(mech.MechError) as cm:
                self.run_drag(sim, AXIS="XY", CURRENT_CUT=25)
        finally:
            drag._restore_current = real_restore
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        self.assertIn("the short tuning move after the test failed", str(cm.exception))
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "return")


class M4PositionLost(Base):
    def test_unhome_is_called_also_without_clear_homing_state(self):
        noted = []
        sim = self.make()
        sim.th.get_status = lambda t=None: {"homed_axes": "xyz"}
        sim._now = lambda: sim.now
        sim.position_lost_set = lambda axes, why=None, cleared=False: noted.append(
            (axes, why, cleared))
        sim.drivers["stepper_x"].load = lambda ax, pos, d, t: 1.0 if len(long_strokes(sim)) == 4 else 0.0
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "stall")
        self.assertEqual(noted, [("xy", "a possible stall in the rail drag map", False)])
        self.assertIn("X and Y still show as homed", str(cm.exception))
        self.assertFalse([s for s in sim.scripts if s.startswith(("M84", "M18"))])

    def test_the_docstring_no_longer_speaks_of_m84_as_done(self):
        self.assertNotIn("switches the motors off (M84) where", drag._mark_unhomed.__doc__)


class D6SlowSearch(Base):
    def test_search_speeds(self):
        m = [{"turns_per_s": 5.0}]                 # 200 mm/s, 40 mm a turn
        self.assertEqual(drag.search_speeds(200., m), [40.0, 59.8, 89.4, 133.7])
        self.assertEqual(drag.search_speeds(100., [{"turns_per_s": 2.5}]), [40.0, 63.2])
        self.assertEqual(drag.search_speeds(45., [{"turns_per_s": 1.1}]), [])
        self.assertEqual(drag.search_speeds(300., [{"turns_per_s": 20.}]), [30.0, 47.5, 75.4, 119.4, 189.3])
        for sp in (60., 100., 200., 400.):
            v = drag.search_speeds(sp, [{"turns_per_s": sp / 40.}]) + [sp]
            self.assertTrue(all(b / a <= drag.LADDER_RATIO + 1e-6 for a, b in zip(v, v[1:])), v)

    def test_alans_200_mm_s_mercury_run_now_measures(self):
        # 0.44.1: the first warm-up stroke at 200 mm/s read zero on both motors at
        # SGT 1 and the test stopped
        sim = mercury()
        self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        strokes = [round(sim.th.moves[k]["v"]) for k in long_strokes(sim)]
        self.assertEqual(sorted(set(strokes))[0], 40)
        self.assertEqual(strokes[-6:], [200] * 6)
        self.assertTrue(all(a <= b for a, b in zip(strokes, strokes[1:])))  # climbs, never back
        pm = {m["stepper"]: m for m in self.meta["drag"]["axes"]["x"]["motors"]}
        used = pm["stepper_x"]["sgt_used"]
        self.assertGreater(used, 1)
        self.assertEqual(sim.drivers["stepper_x"].fields.values["sgt"], 1)   # put back
        res = drag.analyze(self.dir, self.meta)
        r = res["axes"]["x"]
        self.assertEqual(r["status"], "ok", r["text"])
        self.assertGreaterEqual(r["motors"]["stepper_x"]["median_raw"], drag.SG_LOW)
        self.assertEqual(self.meta["drag"]["axes"]["x"]["search_speeds"], [40.0, 59.8, 89.4, 133.7])
        self.assertTrue(any("SGT was set from 1 to %d" % used in n for n in r["notes"]))
        # the old way (no slow strokes) on the same printer stops in the first stroke
        sim = mercury()
        real = drag.search_speeds
        drag.search_speeds = lambda *a: []
        try:
            with self.assertRaises(mech.MechError) as cm:
                self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        finally:
            drag.search_speeds = real
        self.assertEqual(len(long_strokes(sim)), 1)
        self.assertIn("read 0 in all", str(cm.exception))

    def test_still_zero_at_the_test_speed_stops_with_advice(self):
        # SGT hardly lifts the reading: the climb reads clear at the slow speeds,
        # zero at 200 mm/s: that is stopped (the motor may have stalled) with what
        # to change, never driver_SGT in printer.cfg
        sim = mercury(gain=0.5)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        text = str(cm.exception)
        self.assertNotIn("driver_SGT", text)
        self.assertIn("lower speed or a smaller current reduction", text)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertNotEqual(sim.th.pos[:2], [195., 197.5])
        self.assertEqual(sim.drivers["stepper_x"].fields.values["sgt"], 1)
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)
        self.assertIn(self.meta["drag"]["fault"]["kind"], ("stall", "unchecked"))

    def test_no_slow_strokes_for_stallguard4_or_a_slow_test(self):
        sim = self.make()                          # TMC2209
        self.run_drag(sim, AXIS="X")
        self.assertEqual({round(sim.th.moves[k]["v"]) for k in long_strokes(sim)}, {100})
        sim = self.make(kind="tmc5160", tcoolthrs=40)
        self.run_drag(sim, AXIS="X", SPEED=45)
        self.assertEqual({round(sim.th.moves[k]["v"]) for k in long_strokes(sim)}, {45})

    def test_a_stall_in_a_slow_stroke_stops_everything(self):
        sim = mercury()
        sim.drivers["stepper_x"].load = lambda ax, pos, d, t: (
            1.0 if len(long_strokes(sim)) == 2 and pos > 150. else 0.0)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        self.assertIn("possible stall during the warm-up", str(cm.exception))
        self.assertEqual(len(long_strokes(sim)), 2)
        self.assertEqual(len(sim.th.moves), long_strokes(sim)[-1] + 1)
        self.assertEqual(sim.cleared, ["xy"])


class D7WarmupKept(Base):
    def test_warm_up_strokes_are_kept_and_not_mapped(self):
        sim = mercury()
        self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        warm = self.raw()["x"]["warmup"]
        self.assertGreaterEqual(len(warm), 6)
        self.assertEqual([w["n"] for w in warm], list(range(len(warm))))
        self.assertEqual(warm[0]["speed"], 40.0)
        self.assertEqual(warm[-1]["speed"], 200.0)
        self.assertEqual(warm[0]["dir"], "fwd")
        self.assertEqual(warm[0]["sgt"], {"stepper_x": 1, "stepper_y": 1})
        self.assertGreater(len(warm[0]["motors"]["stepper_x"]["raw"]), 100)
        res = drag.analyze(self.dir, self.meta)
        r = res["axes"]["x"]
        ws = r["warmup_strokes"]
        self.assertEqual(len(ws), len(warm))
        self.assertTrue(all(w["warmup"] for w in ws))
        m0 = ws[0]["motors"]["stepper_x"]
        self.assertGreater(m0["median"], 250)
        self.assertLessEqual(len(m0["trace"]), 80)
        # the map is made from the measured strokes alone
        self.assertEqual(r["passes"], 3)
        self.assertEqual(r["pass_counts"], {"requested": 3, "completed": 3, "usable": 3})

    def test_the_stroke_that_stopped_the_test_is_kept(self):
        sim = mercury(gain=0.5)
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        warm = self.raw()["x"]["warmup"]
        self.assertEqual(warm[-1]["speed"], 200.0)
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        last = r["warmup_strokes"][-1]["motors"]["stepper_x"]
        self.assertEqual(last["median"], 0)


class D8Words(Base):
    def test_a_run_stopped_in_the_warm_up_says_what_was_read(self):
        sim = mercury(gain=0.5)
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        t = " ".join(r["text"])
        self.assertNotIn("the driver gave no reading", t)
        self.assertIn("the test stopped in the warm-up", t)
        self.assertIn("(200 mm/s) stepper_x read a median of 0", t)
        self.assertIn("lower speed or a smaller current reduction", t)
        self.assertNotIn("driver_SGT", t)

    def test_read_words(self):
        self.assertEqual(drag._read_words("stepper_x", {"raw": [0] * 5, "v": [100.] * 5}),
                         "stepper_x read 0 in all 5 readings")
        self.assertEqual(drag._read_words("stepper_x", {"raw": [], "v": [], "failed": 7}),
                         "stepper_x gave no reading (7 reads failed)")
        self.assertEqual(drag._read_words("stepper_x", {"raw": [0, 3, 12, 0], "v": [100.] * 4}),
                         "stepper_x read a median of 2 (from 0 to 12), 2 of 4 readings at 0")


if __name__ == "__main__":
    unittest.main()


class M3WaitAfterNudge(Base):
    def test_a_failed_wait_after_the_tuning_moves_marks_the_axes(self):
        # the nudges end where they began, but they were queued and never seen to end
        sim = self.make(en_spreadcycle=0)
        real_wait = sim.th.wait_moves
        state = {"on": False}

        def wait_moves():
            if state["on"] and any(abs(m["v"] - drag.NUDGE_SPEED) < 1e-6
                                   for m in sim.th.moves[-2:]):
                raise RuntimeError("step generation failed")
            real_wait()
        sim.th.wait_moves = wait_moves
        real_restore = drag._restore_current

        def restore(*a, **kw):
            state["on"] = True
            return real_restore(*a, **kw)
        drag._restore_current = restore
        try:
            with self.assertRaises(mech.MechError) as cm:
                self.run_drag(sim, AXIS="XY", CURRENT_CUT=25)
        finally:
            drag._restore_current = real_restore
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["lost"]), ("return", True))
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        self.assertIn("Home the printer (G28)", str(cm.exception))


class R1Review(Base):
    """Review R1 of 0.45.0 rc1."""
    def test_r1_1_hybrid_stealthchop_is_switched_off_for_the_slow_strokes(self):
        # stealthchop_threshold 80 mm/s, test at 200: the strokes at 40-60 mm/s would
        # run in StealthChop, where StallGuard2 gives nothing (rc1 stopped there)
        for kind in ("tmc5160", "tmc2240"):
            sim = mercury(kind=kind, en_pwm_mode=1, tpwmthrs=tstep(80.))
            before = T.snapshot(sim)
            self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
            pm = {m["stepper"]: m for m in self.meta["drag"]["axes"]["x"]["motors"]}
            self.assertIn(["en_pwm_mode", 0], pm["stepper_x"]["changes"], kind)
            self.assertEqual(pm["stepper_x"]["source"], "SpreadCycle")
            self.assertEqual(T.snapshot(sim), before)                  # put back
            self.assertNotIn("fault", self.meta["drag"])
            r = drag.analyze(self.dir, self.meta)["axes"]["x"]
            self.assertEqual(r["status"], "ok", (kind, r["text"]))

    def test_r1_1_the_plan_holds_for_the_lowest_speed(self):
        f = {"en_pwm_mode": 1, "tpwmthrs": tstep(80.), "mres": 4, "tcoolthrs": 40, "sgt": 1}
        sd = 40. / 3200
        for kind in ("tmc5160", "tmc2240"):
            p = drag.motor_plan("%s stepper_x" % kind, f, 12e6, sd, 200.)
            self.assertNotIn(["en_pwm_mode", 0], p["changes"], kind)
            p = drag.motor_plan("%s stepper_x" % kind, f, 12e6, sd, 200., v_min=40.)
            self.assertIn(["en_pwm_mode", 0], p["changes"], kind)
            self.assertEqual(p["reg"], "DRV_STATUS")
        # a 2240 read in StealthChop at the test speed is left as it is
        p = drag.motor_plan("tmc2240 stepper_x", dict(f, tpwmthrs=tstep(300.)), 12e6, sd,
                            200., v_min=40.)
        self.assertEqual(p["source"], "StealthChop")
        self.assertNotIn(["en_pwm_mode", 0], p["changes"])

    def test_r1_2_slow_strokes_never_lower_sgt(self):
        # the reading is at the top at 40 mm/s and about 450 at 200 mm/s: SGT stays
        sim = mercury(C=90000., offset=0.)
        self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        self.assertFalse([s for s in sim.scripts if "FIELD=sgt" in s])
        pm = {m["stepper"]: m for m in self.meta["drag"]["axes"]["x"]["motors"]}
        self.assertEqual((pm["stepper_x"]["sgt_was"], pm["stepper_x"]["sgt_used"]), (1, 1))

    def test_r1_2_the_note_says_where_sgt_was_decided(self):
        sim = mercury()
        self.run_drag(sim, AXIS="X", SPEED=200, CURRENT_CUT=50)
        notes = " ".join(self.meta["drag"]["axes"]["x"]["notes"])
        self.assertRegex(notes, r"at \d+ mm/s, on the way up to the test speed of 200 mm/s")
        self.assertIn("same SGT", notes)
        self.assertNotIn("at the test speed the reading", notes)
