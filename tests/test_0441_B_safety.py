"""0.44.1 helper B, RDM-07: the drag map after a suspected stall, a failed
put-back, a stroke whose readings could not be checked, and a Klipper
shutdown. The rule: once the position may be off or a driver is not as it
was, MotionCal moves nothing more (no short tuning move, no return to the
centre, no next axis), tries every put-back on its own, marks X and Y as
not homed after a suspected stall and says what is left.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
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

CENTRE = [150., 152.5]


def homing(sim, can_clear=True):
    """Give the pretend printer the homed state Klipper keeps."""
    sim.homed_axes = "xyz"
    sim.cleared = []
    if can_clear:
        def clear(axes):
            sim.cleared.append(axes)
            sim.homed_axes = "".join(a for a in sim.homed_axes if a not in axes)
        sim.th.clear_homing_state = clear
    sim.th.get_status = lambda t=None: {"homed_axes": sim.homed_axes}
    sim._now = lambda: sim.now
    return sim


def stall_at(sim_box, move_no, from_pos=None, recover_after=None, extra=3.0):
    """A load that stalls a motor in move number move_no (counted in the
    toolhead's list of moves): the reading goes to zero from from_pos on
    (to the end of the stroke, or for recover_after mm)."""
    def load(axis, pos, d, t):
        sim = sim_box[0]
        if len(sim.th.moves) - 1 != move_no:
            return 0.0
        if from_pos is None:
            return 3.0
        past = (pos - from_pos) * d
        if past < 0:
            return 0.0
        if recover_after is not None and past > recover_after:
            return 0.0
        return extra
    return load


def stroke_moves(sim, speed=100.):
    return [k for k, m in enumerate(sim.th.moves) if abs(m["v"] - speed) < 1e-6]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "raw"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def make(self, move_no=None, from_pos=100., recover_after=None, can_clear=True, extra=3.0,
             **kw):
        box = [None]
        load = stall_at(box, move_no, from_pos, recover_after, extra) \
            if move_no is not None else None
        sim = T.Sim(load=load, **kw)
        box[0] = sim
        return homing(sim, can_clear)

    def run_drag(self, sim, **kv):
        self.meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        kv = dict({"CONFIRM": 1, "CURRENT_CUT": 0}, **kv)
        drag.run(sim, T.Gcmd(**kv), self.dir, list(sim.th.pos), self.meta)

    def first_strokes(self, run=None, **simkw):
        """The move numbers of the strokes at test speed, from a clean run."""
        sim = self.last_sim = self.make(**simkw)
        self.run_drag(sim, **dict({"AXIS": "X"}, **(run or {})))
        return stroke_moves(sim)


class StallStopsEverything(Base):
    def check_stopped(self, sim, before, k, cm, at=100.):
        # nothing queued after the stroke the stall happened in
        self.assertEqual(len(sim.th.moves), k + 1, [m["b"] for m in sim.th.moves[k:]])
        self.assertNotEqual(sim.th.pos[:2], CENTRE)
        # every driver value put back all the same, at a standstill (Sim checks that)
        self.assertEqual(T.snapshot(sim), before)
        self.assertIs(self.meta["drag"]["restored"], True)
        # X and Y no longer homed, and the message says so
        self.assertEqual(sim.cleared, ["xy"])
        self.assertNotIn("x", sim.homed_axes)
        self.assertNotIn("y", sim.homed_axes)
        text = str(cm.exception)
        self.assertIn("possible stall", text)
        self.assertIn("Nothing else was moved", text)
        self.assertIn("X and Y are no longer marked as homed", text)
        self.assertIn("Home the printer (G28)", text)
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["motor"], f["moved_after"]), ("stall", "stepper_x", False))
        if at is not None:
            self.assertAlmostEqual(f["at"], at, delta=5.)
        return text

    def test_stall_in_a_measured_stroke_2209_switched(self):
        k = self.first_strokes()[2]               # the first measured stroke
        sim = self.make(move_no=k)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        text = self.check_stopped(sim, before, k, cm)
        self.assertIn("in pass 1 of 3, there", text)
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])      # no Y axis after it

    def test_stall_in_the_first_warm_up_stroke(self):
        k = self.first_strokes()[0]
        sim = self.make(move_no=k)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = self.check_stopped(sim, before, k, cm)
        self.assertIn("during the warm-up", text)

    def test_stall_in_warm_up_native_stealthchop_with_a_cut_has_no_tuning_move_after(self):
        # 0.44.0 made two 2 mm moves and the move to the centre after the stall
        k = self.first_strokes(run={"CURRENT_CUT": 25}, en_spreadcycle=0)[1]
        sim = self.make(move_no=k, en_spreadcycle=0)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X", CURRENT_CUT=25)
        self.check_stopped(sim, before, k, cm)
        self.assertFalse([m for m in sim.th.moves[k:] if m["v"] == drag.NUDGE_SPEED])
        self.assertEqual([d.amps() for d in sim.drivers.values()], [0.8, 0.8])

    def test_stallguard2_warm_up_stall_is_not_taken_for_a_low_reading(self):
        # 0.44.0 read the zeros of a stalled warm-up stroke as "reading at the
        # bottom of its scale", raised SGT and drove the warm-up again
        k = self.first_strokes(kind="tmc5160")[0]
        sim = self.make(move_no=k, kind="tmc5160")
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.check_stopped(sim, before, k, cm)
        self.assertFalse([s for s in sim.scripts if "FIELD=sgt" in s])

    def test_a_short_stall_that_recovers_also_stops(self):
        # zeros for 20 mm, then the reading comes back: steps may be lost all the
        # same, and the next stroke would end that much beyond its end
        k = self.first_strokes()[3]
        sim = self.make(move_no=k, from_pos=200., recover_after=20.)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = self.check_stopped(sim, before, k, cm, at=200.)
        self.assertIn("readings in a row", text)

    def test_a_whole_stroke_at_zero_after_good_strokes_is_a_stall(self):
        k = self.first_strokes()[4]
        sim = self.make(move_no=k, from_pos=None)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = self.check_stopped(sim, before, k, cm, at=None)
        self.assertIn("for the whole stroke", text)

    def test_without_clear_homing_state_no_motor_is_switched_off(self):
        # exp_homing's helper would send M84: with the motors off some Z axes sink
        k = self.first_strokes()[2]
        sim = self.make(move_no=k, can_clear=False)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertFalse([s for s in sim.scripts if s.startswith(("M84", "M18"))])
        # (0.45.0: exp_homing's helper is called all the same; it says so and notes
        # the lost position for MotionCal)
        self.assertIn("X and Y still show as homed", str(cm.exception))
        self.assertEqual(len(sim.th.moves), k + 1)

    def test_the_stall_and_a_failed_put_back_are_both_said(self):
        k = self.first_strokes()[2]
        sim = self.make(move_no=k, semin=5, tcoolthrs=80)
        sim.refuse = ("stepper_x", "en_spreadcycle", 1)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = str(cm.exception)
        self.assertIn("possible stall", text)
        self.assertIn("Not put back: stepper_x: en_spreadcycle", text)
        self.assertIn("FIRMWARE_RESTART", text)
        # what could be put back was, after the one that failed too
        self.assertEqual(sim.drivers["stepper_x"].fields.values["semin"], 5)
        self.assertEqual(T.snapshot(sim)["stepper_y"]["en_spreadcycle"], 1)
        self.assertEqual(len(sim.th.moves), k + 1)

    def test_the_stored_run_shows_the_stall_also_when_it_was_in_the_warm_up(self):
        k = self.first_strokes()[1]
        sim = self.make(move_no=k)
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X")
        res = drag.analyze(self.dir, self.meta)
        r = res["axes"]["x"]
        self.assertEqual(r["verdict"], "stall")
        self.assertIn("possible stall at about X = ", r["headline"])
        self.assertTrue(r["findings"][0]["while_running"])
        self.assertEqual(res["fault"]["kind"], "stall")
        self.assertIn("no longer marked as homed", res["unhomed"])
        self.assertTrue(any("moved nothing after that" in t for t in r["text"]))
        self.assertTrue(drag.summary_lines(res)[0].startswith("Rail drag X: possible stall"))


class NoUsableReadingStops(Base):
    """0.44.1 (R1-1): a reading at or near zero from the start of a stroke cannot be told
    from a motor that stalled in the first acceleration: the test stops after that
    stroke, nothing more moves, X and Y are marked as not homed. Not called a stall."""
    def check(self, sim, **kv):
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X", **kv)
        text = str(cm.exception)
        self.assertIn("cannot be told apart", text)
        self.assertIn("X and Y are no longer marked as homed", text)
        # one stroke (0.45.0: at the test speed, or the first slow one of the SGT search)
        self.assertEqual(len([m for m in sim.th.moves if abs(m["b"][0] - m["a"][0]) > 200.]), 1)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertNotEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        self.assertNotEqual(r["verdict"], "stall")
        return text

    def test_a_reading_at_zero_from_the_start(self):
        self.check(homing(T.Sim(base=0., noise=0.)))

    def test_a_low_noisy_reading(self):
        drag.AUTO_SGT = False
        try:
            self.check(homing(T.Sim(kind="tmc5160", corexy=False, base=15., noise=10.,
                                    tcoolthrs=40)))
        finally:
            drag.AUTO_SGT = True

    def test_stallguard2_at_the_bottom_gets_advice_not_a_search(self):
        # 0.45.1: at the bottom on a slow stroke of the SGT search: SGT is raised,
        # X and Y are homed again, and the map is made (test_0451_B_rehome); at the
        # test speed (no slow strokes) it still stops with advice
        sim = homing(T.Sim(kind="tmc5160", corexy=False, base=10., noise=4., tcoolthrs=40))
        text = self.check(sim, SPEED=45)
        # 0.45.0 (D6): never driver_SGT in printer.cfg (sensorless homing uses it)
        self.assertNotIn("driver_SGT", text)
        self.assertIn("at a lower speed or with a smaller current reduction", text)
        self.assertFalse([s for s in sim.scripts if "FIELD=sgt" in s])


class FailedPutBack(Base):
    def test_every_put_back_is_tried_then_a_clear_error_and_no_motion(self):
        sim = self.make(semin=5, tcoolthrs=80)
        before = T.snapshot(sim)
        sim.refuse = ("stepper_y", "semin", 5)      # the first put-back of the reverse order
        n_before = None
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        text = str(cm.exception)
        self.assertIn("not everything could be put back", text)
        self.assertIn("stepper_y: semin was not put back to 5", text)
        self.assertIn("FIRMWARE_RESTART", text)
        now = T.snapshot(sim)
        self.assertEqual(now["stepper_x"], before["stepper_x"])         # all the others
        self.assertEqual(now["stepper_y"]["en_spreadcycle"], 1)
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])      # no Y axis
        self.assertNotEqual(sim.th.pos[:2], CENTRE)                     # not moved back
        self.assertEqual(sim.cleared, [])                               # position not in doubt
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "restore")
        del n_before

    def test_every_current_field_is_tried(self):
        sim = self.make()
        sim.refuse = ("stepper_x", "current", "back")
        real = sim.run_script_from_command
        tried = []

        def run_script(script):
            if script.startswith("SET_TMC_FIELD STEPPER=stepper_x FIELD="):
                tried.append(script.split()[2])
                if "FIELD=irun" in script:
                    raise Exception("Unable to write tmc uart 'stepper_x' register IHOLD_IRUN")
            real(script)
        sim.run_script_from_command = run_script
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X", CURRENT_CUT=25)
        self.assertIn("FIELD=irun", tried)
        self.assertIn("FIELD=ihold", tried)                 # tried after irun failed
        self.assertEqual(sim.drivers["stepper_x"].fields.values["ihold"], 15)


class Unchecked(Base):
    def test_a_stroke_whose_readings_cannot_be_placed_ends_without_motion(self):
        sim = self.make()
        calls = [0]
        real = sim.th.extract_trapq

        def extract(a, b):
            calls[0] += 1
            if calls[0] > 3:              # in the 4th stroke
                raise RuntimeError("motion report broke")
            return real(a, b)
        sim.th.extract_trapq = extract
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        text = str(cm.exception)
        self.assertIn("before its readings were checked for a stall", text)
        self.assertIn("motion report broke", text)
        self.assertIn("X and Y are no longer marked as homed", text)
        self.assertEqual(T.snapshot(sim), before)
        self.assertNotEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")

    def test_a_motor_that_stops_answering_leaves_the_stroke_unchecked(self):
        # it read well before; in the 4th stroke it gives no reading at all
        sim = self.make()
        drv = sim.drivers["stepper_x"]
        real = drv.get_register
        calls = {"n": 0}

        def get_register(reg):
            if len(sim.th.moves) - 1 == stroke_k[0]:
                calls["n"] += 1
                raise Exception("Unable to read tmc uart 'stepper_x' register SG_RESULT")
            return real(reg)
        stroke_k = [self.first_strokes()[3]]
        drv.get_register = get_register
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertGreater(calls["n"], 10)
        self.assertIn("stepper_x gave no reading in this stroke", str(cm.exception))
        self.assertEqual(len(sim.th.moves), stroke_k[0] + 1)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")

    def test_a_move_refused_before_it_runs_still_returns_to_the_centre(self):
        # Klipper refuses a move when it is queued: nothing ran unchecked
        sim = self.make(semin=3)
        sim.th.fail_at = 4
        asked = []
        real = sim._move
        sim._move = lambda xyz, v: (asked.append(list(xyz[:2])), real(xyz, v))
        # (0.45.0, M3: the move back is refused too: the run ends with both errors)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertEqual(asked[-1], CENTRE)             # the way back was asked for
        self.assertEqual(sim.cleared, [])
        self.assertIn("Move out of range", str(cm.exception))
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "return")

    def test_stop_from_the_dashboard_returns_to_the_centre(self):
        sim = self.make()
        sim.stop_after = 4
        with self.assertRaises(T.Stopped):
            self.run_drag(sim, AXIS="X")
        self.assertEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(sim.cleared, [])
        self.assertNotIn("fault", self.meta["drag"])


class Shutdown(Base):
    def test_klipper_shut_down_mid_test(self):
        sim = self.make(semin=5, tcoolthrs=80)
        state = {"down": False}
        sim.is_shutdown = lambda: state["down"]
        real = sim.th.wait_moves
        waits = [0]

        def wait_moves():
            real()
            waits[0] += 1
            if waits[0] == 4:
                state["down"] = True
        sim.th.wait_moves = wait_moves
        n_scripts = []
        real_run = sim.run_script_from_command

        def run_script(script):
            if state["down"]:
                n_scripts.append(script)
                raise Exception("Printer is shutdown")
            real_run(script)
        sim.run_script_from_command = run_script
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="XY")
        text = str(cm.exception)
        self.assertIn("Klipper shut down during the drag map of X", text)
        self.assertIn("FIRMWARE_RESTART", text)
        n = len(sim.th.moves)
        self.assertEqual(n_scripts, [])                     # nothing written into a shutdown
        self.assertNotEqual(sim.th.pos[:2], CENTRE)
        self.assertEqual(sorted(self.meta["drag"]["axes"]), ["x"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "shutdown")
        self.assertIs(self.meta["drag"]["restored"], False)
        self.assertEqual(n, len(sim.th.moves))


class StrokeCheck(unittest.TestCase):
    V = [50.] * 3 + [100.] * 40 + [50.] * 3

    def pos(self):
        return [10. + 2.5 * k for k in range(len(self.V))]

    def test_tail_on_a_good_reading(self):
        raw = [300] * 25 + [0] * 21
        ev = drag.stroke_stall(raw, self.V, self.pos())
        self.assertTrue(ev["persists"])
        self.assertEqual(ev["at"], self.pos()[25])

    def test_zeros_in_the_ramps_do_not_count(self):
        raw = [0] * 3 + [300] * 40 + [0] * 3
        self.assertIsNone(drag.stroke_stall(raw, self.V, self.pos()))

    def test_two_zeros_are_not_enough(self):
        raw = [300] * 20 + [0, 0] + [300] * 24
        self.assertIsNone(drag.stroke_stall(raw, self.V, self.pos()))
        raw = [300] * 20 + [0, 0, 0] + [300] * 23
        ev = drag.stroke_stall(raw, self.V, self.pos())
        self.assertEqual((ev["persists"], ev["readings"]), (False, 3))

    def test_noise_level_decides(self):
        import random
        rng = random.Random(3)
        low = [max(0, int(round(rng.gauss(12, 9)))) for _ in self.V]
        low[20:24] = [0, 0, 0, 0]
        self.assertIsNone(drag.stroke_stall(low, self.V, self.pos()))
        good = [int(round(rng.gauss(150, 9))) for _ in self.V]
        good[20:24] = [0, 0, 0, 0]
        self.assertIsNotNone(drag.stroke_stall(good, self.V, self.pos()))

    def test_whole_stroke_at_zero_needs_an_earlier_reading(self):
        raw = [0] * len(self.V)
        self.assertIsNone(drag.stroke_stall(raw, self.V, self.pos()))
        ev = drag.stroke_stall(raw, self.V, self.pos(), seen=210.)
        self.assertTrue(ev["whole"] and ev["persists"])

    def test_nothing_read(self):
        self.assertIsNone(drag.stroke_stall([], [], []))
        self.assertIsNone(drag.stroke_stall([0, 0, 0], [0., 0., 0.], None))


if __name__ == "__main__":
    unittest.main()


class AnalysisAgreesWithTheCheck(unittest.TestCase):
    def rec(self, raw_fn, strokes=6, n=60):
        m = {"stroke": [], "pos": [], "v": [], "raw": [], "driver": "tmc5160",
             "source": "SpreadCycle", "top": 1023, "ok": True, "stepper": "stepper_x"}
        k = 0
        for s in range(strokes):
            for i in range(n):
                m["stroke"].append(s)
                m["pos"].append(20. + 4. * i if s % 2 == 0 else 256. - 4. * i)
                m["v"].append(100.)
                m["raw"].append(raw_fn(k))
                k += 1
        return {"lo": 10., "hi": 290., "speed": 100., "passes": strokes // 2,
                "current_cut": 0., "motors": {"stepper_x": m}}

    def test_zeros_in_a_row_on_a_reading_near_zero_are_no_stall_in_the_result(self):
        import random
        rng = random.Random(4)
        out = drag.analyze_axis("x", self.rec(lambda k: 0 if k in (100, 101, 102, 103)
                                              else max(0, int(rng.gauss(12, 9)))))
        self.assertNotEqual(out["verdict"], "stall")
        self.assertFalse([f for f in out["findings"] if f["kind"] == "stall"])

    def test_on_a_good_reading_they_are(self):
        out = drag.analyze_axis("x", self.rec(lambda k: 0 if 100 <= k < 104 else 300 + k % 7))
        self.assertEqual(out["verdict"], "stall")


class NearZero(Base):
    """A TMC2209 near a stall falls to a low level of its own, not always to 0."""
    def test_a_reading_that_falls_to_near_zero_stops_the_test(self):
        k = self.first_strokes()[2]
        sim = self.make(move_no=k, extra=0.93, noise=1.)      # 200 -> about 14 (7 %)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertIn("fell to near zero (under 15 % of its usual reading)", str(cm.exception))
        self.assertEqual(len(sim.th.moves), k + 1)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertTrue(self.meta["drag"]["fault"]["low"])

    def test_a_big_but_healthy_load_does_not(self):
        k = self.first_strokes()[2]
        sim = self.make(move_no=k, extra=0.75, noise=1.)      # 200 -> 50 (25 %)
        self.run_drag(sim, AXIS="X")
        self.assertEqual(sim.cleared, [])
        self.assertEqual(sim.th.pos[:2], CENTRE)

    def test_rule_by_rule(self):
        v = [100.] * 60
        pos = [20. + 4 * k for k in range(60)]
        good = [200 + (k % 5) for k in range(60)]
        r = list(good)
        r[30:34] = [12, 15, 9, 14]
        ev = drag.stroke_stall(r, v, pos)
        self.assertTrue(ev["low"] and not ev["persists"])
        self.assertEqual(ev["at"], pos[30])
        r = list(good)
        r[30:32] = [12, 15]
        self.assertIsNone(drag.stroke_stall(r, v, pos))         # two are not enough
        r = list(good)
        r[30:34] = [40, 38, 42, 41]                              # 20 %: a load, not a stall
        self.assertIsNone(drag.stroke_stall(r, v, pos))
        r = list(good)
        r[2:6] = [10, 12, 9, 11]                                 # before the median is set
        self.assertIsNone(drag.stroke_stall(r, v, pos))
        self.assertTrue(drag.stroke_stall(r, v, pos, seen=200.)["low"])
        self.assertTrue(drag.stroke_stall([12] * 60, v, pos, seen=200.)["whole"])
        self.assertIsNone(drag.stroke_stall([12] * 60, v, pos))  # low from the start: no reading
        out = drag.analyze_axis("x", {"lo": 10., "hi": 270., "speed": 100., "passes": 1,
                                      "current_cut": 0., "motors": {"stepper_x": {
                                          "stroke": [0] * 60 + [1] * 60, "pos": pos + pos[::-1],
                                          "v": v + v, "raw": good + r, "driver": "tmc2209",
                                          "source": "StealthChop", "top": 510, "ok": True}}})
        self.assertEqual(out["verdict"], "stall")
        self.assertIn("near zero", out["text"][0])


class StrokeCap(Base):
    def moves_along(self, sim, i):
        return [m for m in sim.th.moves if abs(m["b"][i] - m["a"][i]) > 50.]

    def test_reach_per_kinematics(self):
        sd = 40. / 3200
        cxy = {"a": (1., 1., 0.), "b": (1., -1., 0.), "z": (0., 0., 1.)}
        self.assertEqual([round(x, 3) for x in drag.stall_reach(cxy, 0)], [0.5, 0.5, 0.])
        cart = {"a": (1., 0., 0.), "b": (0., 1., 0.), "z": (0., 0., 1.)}
        self.assertEqual(list(drag.stall_reach(cart, 0)), [0., 0., 0.])
        awd = dict(cxy, a1=(1., 1., 0.), b1=(1., -1., 0.))           # two motors per belt
        self.assertEqual([round(x, 3) for x in drag.stall_reach(awd, 1)], [0.5, 0.5, 0.])
        cxz = {"x": (1., 0., 1.), "y": (0., 1., 0.), "z": (1., 0., -1.)}
        self.assertEqual([round(x, 3) for x in drag.stall_reach(cxz, 0)], [0.5, 0., 0.5])
        del sd

    def test_a_long_x_on_a_corexy_is_shortened_and_said(self):
        sim = self.make(x=(0., 400.), y=(0., 300.))
        self.run_drag(sim, AXIS="XY")
        res = drag.analyze(self.dir, self.meta)
        x = res["axes"]["x"]
        self.assertEqual(x["shortened"]["by_mm"], 100.)           # 380 -> 2 x (150 - 10)
        self.assertEqual(x["range"], [60., 340.])
        self.assertEqual(x["shortened"]["full"], [10., 390.])
        self.assertTrue(any("100 mm shorter" in n and "10 mm inside the Y travel" in n
                            for n in x["notes"]))
        self.assertIsNone(res["axes"]["y"]["shortened"])
        for m in self.moves_along(sim, 0):
            L = abs(m["b"][0] - m["a"][0])
            # one motor standing for the whole stroke: half of it along Y
            self.assertLessEqual(150. + L / 2., 300. - 10. + 1e-6)
            self.assertGreaterEqual(min(m["a"][0], m["b"][0]), 60. - 1e-6)

    def test_square_corexy_and_cartesian(self):
        sim = self.make()                                          # 300 x 305
        self.run_drag(sim, AXIS="XY")
        res = drag.analyze(self.dir, self.meta)
        self.assertIsNone(res["axes"]["x"]["shortened"])
        self.assertEqual(res["axes"]["y"]["shortened"]["by_mm"], 5.)   # 285 -> 280
        sim = self.make(corexy=False, x=(0., 400.), y=(0., 200.))
        self.run_drag(sim, AXIS="XY")
        res = drag.analyze(self.dir, self.meta)
        self.assertIsNone(res["axes"]["x"]["shortened"])
        self.assertEqual(res["axes"]["x"]["range"], [10., 390.])

    def test_corexz_x_is_held_to_the_room_below_the_nozzle(self):
        sim = self.make()
        sd = 40. / 3200
        sim.steppers = {"stepper_x": T.Stepper("stepper_x", (1., 0., 1.), sd),
                        "stepper_y": T.Stepper("stepper_y", (0., 1., 0.), sd),
                        "stepper_z": T.Stepper("stepper_z", (1., 0., -1.), sd)}
        sim.info["kinematics"] = "corexz"
        out = drag.axis_plan(sim, "x", z=20.)                       # 10 mm above the room
        self.assertFalse(out["ok"])
        self.assertIn("too short", out["why"])
        out = drag.axis_plan(sim, "x", z=125.)
        self.assertEqual((out["shortened"]["axis"], out["shortened"]["by_mm"]), ("Z", 50.))


class ReviewR1(Base):
    """The independent review's proofs (R1-1, R1-2, R1-4), as tests."""
    def whole_stroke(self, nth, near=False, corexy=True, kind="tmc2209", **kw):
        k = self.first_strokes(corexy=corexy, kind=kind, **kw)[nth]
        sim = homing(T.Sim(corexy=corexy, kind=kind, **kw))
        sim.drivers["stepper_x"].load = (
            lambda ax, pos, d, t: (0.97 if near else 1.0) if len(sim.th.moves) - 1 == k else 0.0)
        with self.assertRaises(mech.MechError):
            self.run_drag(sim, AXIS="X")
        self.assertEqual(len(sim.th.moves), k + 1)          # nothing after that stroke
        self.assertEqual(sim.cleared, ["xy"])
        self.assertFalse([s for s in sim.scripts if "FIELD=sgt" in s])
        return self.meta["drag"]["fault"]

    def test_r1_1_a_stall_from_the_first_acceleration_of_the_first_stroke(self):
        for kw in ({}, {"near": True}, {"corexy": False}):
            self.assertEqual(self.whole_stroke(0, **kw)["kind"], "unchecked", kw)
        # 0.45.0 (D6): a StallGuard2 axis reads slow strokes first, so its first
        # stroke at the test speed has a level read before: a stall
        self.assertEqual(self.whole_stroke(0, kind="tmc5160")["kind"], "stall")
        for nth in (1, 2, 3):
            self.assertEqual(self.whole_stroke(nth)["kind"], "stall")

    def test_r1_1_the_stroke_after_an_sgt_change(self):
        # 60 -> SGT raised after warm-up stroke 1; the next stroke has no level at the
        # new SGT yet: zero all stroke there is not taken as "no reading". 0.45.1: on
        # a slow stroke SGT is raised again, and X and Y are homed again (with the
        # printer's own settings) before anything faster
        clean = Base()
        clean.setUp()
        clean.first_strokes(kind="tmc5160", corexy=False, base=60., tcoolthrs=40)
        k = [n for n, mv in enumerate(clean.last_sim.th.moves)
             if abs(mv["b"][0] - mv["a"][0]) > 200.][1]     # (0.45.0: the 2nd slow stroke)
        sim = homing(T.Sim(kind="tmc5160", corexy=False, base=60., tcoolthrs=40))
        sim.drivers["stepper_x"].load = lambda ax, pos, d, t: 1.0 if len(sim.th.moves) - 1 == k else 0.0
        self.run_drag(sim, AXIS="X")
        self.assertEqual(len(sim.homings), 1)
        # homed with the printer's own SGT, after the stroke that read zero and before
        # the next speed; everything put back at the end
        self.assertEqual(sim.homings[0][1]["stepper_x"]["sgt"], 0)
        later = [mv["v"] for mv in sim.th.moves[k + 1:] if abs(mv["b"][0] - mv["a"][0]) > 200.]
        self.assertTrue(later)
        self.assertEqual(sim.drivers["stepper_x"].fields.values["sgt"], 0)     # put back
        self.assertTrue(self.meta["drag"]["axes"]["x"]["rehomed"])

    def test_r1_2_every_motor_that_turns_must_be_read(self):
        sim = homing(T.Sim())
        sim.drivers["stepper_y"] = T.Driver("tmc2208", sim)
        sim.info["steppers"]["stepper_y"]["driver"]["section"] = "tmc2208 stepper_y"
        for a in "xy":
            p = drag.axis_plan(sim, a)
            self.assertFalse(p["ok"])
            self.assertIn("stepper_y turns for a move along %s but cannot be read" % a.upper(), p["why"])
            self.assertIn("no StallGuard", p["why"])
        with self.assertRaises(mech.MechError):
            self.run_drag(sim)
        self.assertEqual(sim.th.moves, [])
        self.assertFalse(drag.info(sim)["available"])

    def test_r1_4_corexz_room_is_counted_to_the_bed_not_position_min(self):
        class ML:
            pass
        grads = {"stepper_x": (1., 0., 1.), "stepper_y": (0., 1., 0.), "stepper_z": (1., 0., -1.)}
        for zmin, z in ((0., 30.), (-5., 30.), (-15., 30.), (-15., 25.), (-15., 80.)):
            ml = ML()
            ml.info = {"axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.},
                                "z": {"min": zmin, "max": 250.}}}
            lo, hi, short = drag._stall_cap(ml, 0, 10., 290., grads, z)
            nozzle = z - drag.stall_reach(grads, 0)[2] * (hi - lo)
            self.assertGreaterEqual(nozzle, drag.STALL_ROOM - 1e-6, (zmin, z))


class ReviewR5(Base):
    """R5-1: a stroke whose readings stop part-way is not checked."""
    def test_a_driver_that_stops_answering_mid_stroke_stops_the_test(self):
        k = self.first_strokes()[3]
        sim = self.make()
        drv = sim.drivers["stepper_x"]
        real = drv.get_register

        def get_register(reg):
            mv = sim.th.moves[-1] if sim.th.moves else None
            if len(sim.th.moves) - 1 == k and sim.now > mv["t0"] + (mv["t1"] - mv["t0"]) / 2:
                raise Exception("Unable to read tmc uart 'stepper_x' register SG_RESULT")
            if len(sim.th.moves) - 1 > k:
                raise Exception("Unable to read tmc uart 'stepper_x' register SG_RESULT")
            return real(reg)
        drv.get_register = get_register
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, AXIS="X")
        self.assertRegex(str(cm.exception), r"stepper_x: (\d+ of \d+ reads failed|its readings stop)")
        self.assertEqual(len(sim.th.moves), k + 1)          # no stroke queued after it
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")

    def test_occasional_failed_reads_do_not_stop(self):
        import random
        for seed in range(6):
            sim = self.make()
            rng = random.Random(seed)
            for d in sim.drivers.values():
                real = d.get_register

                def gr(reg, real=real):
                    if rng.random() < 0.05:
                        raise Exception("Unable to read tmc uart")
                    return real(reg)
                d.get_register = gr
            self.run_drag(sim, AXIS="XY")
            self.assertEqual(sim.cleared, [])
            self.assertEqual(sim.th.pos[:2], CENTRE)

    def test_stroke_gaps(self):
        segs = [(0., .1, 0., 1000., (10., 0., 0.), (1., 0., 0.)),
                (.1, 2.7, 100., 0., (15., 0., 0.), (1., 0., 0.)),
                (2.8, .1, 100., -1000., (285., 0., 0.), (1., 0., 0.))]
        pos = [15.5 + 2.5 * k for k in range(108)]
        v = [100.] * len(pos)
        self.assertIsNone(drag.stroke_gaps(pos, v, segs, 0, failed=3))
        self.assertIn("reads failed", drag.stroke_gaps(pos, v, segs, 0, failed=60))
        half = [p for p in pos if p < 150.]
        self.assertIn("stop 13", drag.stroke_gaps(half, [100.] * len(half), segs, 0) or "")
        hole = [p for p in pos if not 100. < p < 130.]
        self.assertIn("gap of 3", drag.stroke_gaps(hole, [100.] * len(hole), segs, 0))
        self.assertIn("next to no reading", drag.stroke_gaps([], [], segs, 0))
