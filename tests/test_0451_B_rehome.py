"""0.45.1 helper B: the slow SGT search when a StallGuard2 reading sits at or
near zero (Alan's Voron 2.4: TMC5160 SpreadCycle, printer SGT stepper_x 0,
stepper_y -1; four runs of 25 Dec 2026 in tests/data/real_0450 all stopped on
the first 40 mm/s stroke).

1. On the slow strokes a motor reading at or near zero does not stop the
   test: its SGT is raised and the stroke made again.
2. Such a stroke was not checked for a stall: X and Y are homed again (G28 X
   Y, with the printer's own driver settings) before anything faster, then
   the measurement settings and the SGT found go back on.
3. A low but steady reading ("alive") counts as checked.
4. Still at zero when SGT can rise no further: stop, nothing more moves.
5. At the test speed the rules are as before.

The replay model (SGT per step): StallGuard2 counts rise by about K_SGT = 32
per SGT step. The Voron's two motors differ by one SGT step (0 against -1)
and read 39 against 8 (no cut), 55 against 16.5 (1.2 A), 37 against about 0
(25 % cut), 17 against 0 (50 % cut): 31-39 counts apart, which is one step;
the Mercury search (SGT 3 under 150, SGT 5 at 165 at 100 mm/s) gives at
least 7.5 per step, consistent. The reading falls about as 1/speed (Mercury
and SecKit: ~500 at 20-50 mm/s, 165 at 100 mm/s): reading = A x 40 / v +
K_SGT x (SGT - printer's SGT) + noise, A and the noise from what each motor
read at 40 mm/s in that run (median, 1.48 x MAD; stepper_y at 25 and 50 %
cut, all or nearly all zero: 2 and -15, noise 6).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import os
import random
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

DATA = os.path.join(os.path.dirname(__file__), "data", "real_0450")
RUNS = {  # run: (cut %, run current A, {motor: (A at 40 mm/s, noise)}) from the runs'
    # warm-up stroke: median and 1.48 x MAD (stepper_y at 25/50 % cut: all or most zero)
    "20261225-201905": (50, 0.9, {"stepper_x": (17., 4.4), "stepper_y": (-15., 6.)}),
    "20261225-202121": (25, 0.9, {"stepper_x": (37., 3.0), "stepper_y": (2., 6.)}),
    "20261225-202232": (0, 0.9, {"stepper_x": (39., 10.4), "stepper_y": (8., 7.4)}),
    "20261225-202939": (0, 1.2, {"stepper_x": (55., 8.9), "stepper_y": (17., 10.4)}),
}
K_SGT = 32.
SGT0 = {"stepper_x": 0, "stepper_y": -1}


class VoronDriver(T.Driver):
    def __init__(self, sim, name, A, k=K_SGT, **kw):
        T.Driver.__init__(self, "tmc5160", sim, sgt=SGT0[name], tcoolthrs=40, **kw)
        A, self.sd = A if isinstance(A, tuple) else (A, 6.)
        self.A, self.k, self.name = A, k, name
        self.rng = random.Random(hash(name) & 0xffff)

    def value(self):
        pos, vel, axis, d = self.sim.th.state(self.sim.now)
        if vel <= 0:
            return 0
        f = self.load(axis, pos, d, self.sim.now)
        v = self.A * 40. / vel + self.k * (self.fields.values["sgt"] - SGT0[self.name])
        return int(max(0, min(1023, round(v * (1.0 - f) + self.rng.gauss(0, self.sd)))))


def voron(A, k=K_SGT, load=None):
    sim = T.Sim(kind="tmc5160", drivers={})
    sim.drivers = {n: VoronDriver(sim, n, A[n], k, load=load) for n in ("stepper_x", "stepper_y")}
    for n in sim.drivers:
        sim.info["steppers"][n]["driver"] = {"section": "tmc5160 %s" % n, "run_current": 0.8}
    return homing(sim)


def long_strokes(sim):
    return [k for k, m in enumerate(sim.th.moves) if abs(m["b"][0] - m["a"][0]) > 200.]


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "raw"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_drag(self, sim, **kv):
        self.meta = {"errors": [], "warnings": [], "tests": ["drivers", "drag"]}
        kv = dict({"CONFIRM": 1, "CURRENT_CUT": 0, "AXIS": "X"}, **kv)
        drag.run(sim, T.Gcmd(**kv), self.dir, list(sim.th.pos), self.meta)


class Alive(unittest.TestCase):
    def warm(self, run, motor):
        with open(os.path.join(DATA, run, "raw", "drag.json")) as fh:
            w = json.load(fh)["x"]["warmup"][0]["motors"][motor]
        return w["raw"], w["v"]

    def test_alans_steady_low_readings_are_alive_the_zeros_are_not(self):
        for run in RUNS:
            ok, med = drag.alive(*self.warm(run, "stepper_x"))
            self.assertTrue(ok, (run, med))              # 17 (4-34) ... 55, no zeros
            ok, med = drag.alive(*self.warm(run, "stepper_y"))
            self.assertFalse(ok, (run, med))             # all zero ... 6 zeros of 272

    def test_a_stall_is_never_alive(self):
        # a motor that stalls reads zero from the stall on (StallGuard2's stall
        # end); whatever the level before it, a run of zeros is never alive
        rng = random.Random(4)
        v = [40.] * 270
        n_alive = 0
        for k in range(3000):
            level = rng.uniform(10., 600.)
            noise = rng.uniform(0., 0.4) * level
            start = rng.randint(0, 270 - drag.STALL_READINGS)
            raw = [max(1, int(rng.gauss(level, noise))) if j < start else 0 for j in range(270)]
            n_alive += drag.alive(raw, v)[0]
        self.assertEqual(n_alive, 0)
        self.assertFalse(drag.alive([0] * 270, v)[0])                     # from the start
        self.assertFalse(drag.alive([30] * 100 + [0, 0, 0] + [30] * 100, [40.] * 203)[0])
        self.assertTrue(drag.alive([30] * 100 + [0] + [30] * 100, [40.] * 201)[0])
        self.assertFalse(drag.alive([9] * 100, [40.] * 100)[0])          # under 10 counts

    def test_the_old_check_called_them_blind(self):
        for run in ("20261225-201905",):
            raw, v = self.warm(run, "stepper_x")
            lv, nz = drag._level([x for x, vv in zip(raw, v) if vv >= 0.995 * max(v)])
            self.assertFalse(drag._credible(lv, nz))


class VoronReplay(Base):
    def test_every_run_gets_past_the_slow_strokes_homes_once_and_measures(self):
        for run, (cut, amps, A) in sorted(RUNS.items()):
            with self.subTest(run=run):
                sim = voron(A)
                before = T.snapshot(sim)
                self.run_drag(sim, CURRENT_CUT=cut)
                self.assertEqual([h[0] for h in sim.homings], ["G28 X Y"], run)
                # homed with the printer's own driver values (SGT 0 / -1, current)
                self.assertEqual(sim.homings[0][1], before)
                st = [round(sim.th.moves[k]["v"]) for k in long_strokes(sim)]
                self.assertEqual(st[-6:], [100] * 6)
                self.assertEqual(st[0], 40)
                self.assertEqual(T.snapshot(sim), before)            # all put back
                self.assertNotIn("fault", self.meta["drag"])
                pm = {m["stepper"]: m for m in self.meta["drag"]["axes"]["x"]["motors"]}
                self.assertGreater(pm["stepper_y"]["sgt_used"], SGT0["stepper_y"])
                rh = self.meta["drag"]["axes"]["x"]["rehomed"]
                self.assertEqual(len(rh), 1)
                self.assertIn("stepper_y", rh[0]["why"][0]["motors"])
                res = drag.analyze(self.dir, self.meta)["axes"]["x"]
                self.assertEqual(res["status"], "ok", res["text"])
                t = " ".join(res["text"])
                self.assertIn("X and Y were homed again during the warm-up, with the "
                              "printer's own settings, because the reading of stepper_y", t)
                self.assertIn("Every stroke after it was checked", t)
                self.assertEqual(res["rehomed"], rh)
                self.assertEqual([x["outcome"] for x in res["rehome_attempts"]], ["done"])
                self.assertTrue(res["slow_unchecked"])

    def test_after_homing_the_found_sgt_and_current_go_back_on(self):
        cut, amps, A = RUNS["20261225-201905"]
        sim = voron(A)
        self.run_drag(sim, CURRENT_CUT=cut)
        d = sim.drivers["stepper_y"]
        # the history: SGT raised, back to -1 for homing, the found one again
        sg = [h[2] for h in d.history if h[1] == "sgt"]
        self.assertEqual(sg[-1], -1)
        k = sg.index(-1)
        self.assertGreater(sg[k + 1], -1)
        # the current: cut for the search, back for homing, cut again
        cur = [h[2] for h in d.history if h[1] == "@current"]
        self.assertEqual(len(cur), 4)
        self.assertLess(cur[0], cur[1])
        self.assertLess(cur[2], cur[1])

    def test_strokes_after_homing_start_from_where_they_should(self):
        cut, amps, A = RUNS["20261225-202232"]
        sim = voron(A)
        self.run_drag(sim, CURRENT_CUT=cut)
        # no stroke ever runs from or to anything but the two stroke ends
        for k in long_strokes(sim):
            mv = sim.th.moves[k]
            self.assertIn(round(mv["a"][0]), (10, 290))
            self.assertIn(round(mv["b"][0]), (10, 290))

    def test_no_homing_when_every_reading_is_alive(self):
        sim = voron({"stepper_x": 60., "stepper_y": 60.})
        self.run_drag(sim)
        self.assertEqual(sim.homings, [])
        self.assertNotIn("rehomed", self.meta["drag"]["axes"]["x"])


class DeadReading(Base):
    def test_still_zero_at_the_highest_sgt_stops(self):
        sim = voron({"stepper_x": 40., "stepper_y": -30.}, k=0.5)
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim)
        text = str(cm.exception)
        self.assertIn("stayed at or near zero (or too unsteady to show a stall) on the slow "
                      "strokes at 40 mm/s, even at the highest SGT tried", text)
        self.assertIn("smaller current reduction", text)
        self.assertNotIn("driver_SGT", text)
        self.assertEqual(sim.homings, [])
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)               # nothing after it
        self.assertEqual(T.snapshot(sim), before)
        self.assertEqual(sim.cleared, ["xy"])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        self.assertEqual(sum(1 for s in sim.scripts if "FIELD=sgt" in s and "stepper_y" in s),
                         drag.SGT_TRIES + 1)

    def test_at_the_test_speed_the_old_rule_stays(self):
        sim = voron({"stepper_x": 40., "stepper_y": -30.})
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, SPEED=45)                          # no slow strokes
        self.assertIn("cannot be told apart", str(cm.exception))
        self.assertEqual(sim.homings, [])
        self.assertEqual(len(long_strokes(sim)), 1)


class HomingFaults(Base):
    def test_homing_that_fails_ends_everything(self):
        cut, amps, A = RUNS["20261225-202232"]
        sim = voron(A)
        sim.home_fail = "No trigger on x after full movement"
        before = T.snapshot(sim)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, CURRENT_CUT=cut)
        text = str(cm.exception)
        self.assertIn("homing X and Y again failed (No trigger on x after full movement)", text)
        self.assertIn("Home the printer (G28)", text)
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)               # no move after
        self.assertEqual(T.snapshot(sim), before)
        self.assertEqual(sim.cleared, ["xy"])
        f = self.meta["drag"]["fault"]
        self.assertEqual((f["kind"], f["moved_after"]), ("rehome", False))
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        t = " ".join(r["text"])
        self.assertIn("Homing X and Y again during the warm-up failed", t)
        self.assertIn("check that homing works", t)
        self.assertNotIn("broke off during a stroke", t)
        self.assertNotIn("smaller reduction", t)
        self.assertEqual(r["rehome_attempts"][0]["outcome"], "failed")
        self.assertIn("No trigger", r["rehome_attempts"][0]["error"])
        self.assertEqual(r["slow_unchecked"][0]["motors"], ["stepper_y"])
        self.assertEqual(r["slow_unchecked"][0]["warmup_n"], 0)

    def test_a_put_back_that_fails_before_homing_homes_nothing(self):
        cut, amps, A = RUNS["20261225-202232"]
        sim = voron(A)
        sim.refuse = ("stepper_y", "sgt", -1)
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim, CURRENT_CUT=cut)
        self.assertEqual(sim.homings, [])
        k = long_strokes(sim)[-1]
        self.assertEqual(len(sim.th.moves), k + 1)
        self.assertIn("not everything could be put back", str(cm.exception))
        # (the slow stroke before was unchecked and X and Y were not homed again:
        # the position is in doubt, and marked so)
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        self.assertEqual(sim.cleared, ["xy"])
        self.assertIn("Not put back: stepper_y: sgt", str(cm.exception))

    def test_a_stall_on_a_credible_slow_reading_still_stops(self):
        cut, amps, A = RUNS["20261225-202232"]
        box = [None]
        sim = voron({"stepper_x": 300., "stepper_y": 300.},
                    load=lambda ax, pos, d, t: 1.0 if len(long_strokes(box[0])) == 2 and pos > 150.
                    else 0.0)
        box[0] = sim
        with self.assertRaises(mech.MechError) as cm:
            self.run_drag(sim)
        self.assertIn("possible stall", str(cm.exception))
        self.assertEqual(sim.homings, [])
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "stall")


class StopBeforeHoming(Base):
    def test_a_stop_after_an_unchecked_slow_stroke_marks_the_position_lost(self):
        cut, amps, A = RUNS["20261225-202232"]
        sim = voron(A)
        sim.stop_after = 2              # the stroke after the first slow one
        with self.assertRaises(T.Stopped):
            self.run_drag(sim, CURRENT_CUT=cut)
        self.assertEqual(sim.homings, [])
        self.assertEqual(sim.cleared, ["xy"])
        self.assertNotEqual(sim.th.pos[:2], [150., 152.5])         # no way back
        self.assertEqual(self.meta["drag"]["fault"]["kind"], "unchecked")
        r = drag.analyze(self.dir, self.meta)["axes"]["x"]
        self.assertEqual(r["rehome_attempts"], [{"before": None, "outcome": "not_reached"}])
        self.assertTrue(r["slow_unchecked"])


class StoredRuns(unittest.TestCase):
    def test_the_four_stored_runs_analyse(self):
        for run in RUNS:
            d = os.path.join(DATA, run)
            with open(os.path.join(d, "meta.json")) as fh:
                meta = json.load(fh)
            r = drag.analyze(d, meta)["axes"]["x"]
            self.assertEqual(r["headline"], "no map")
            self.assertEqual(r["fault"]["kind"], "unchecked")
            self.assertEqual(len(r["warmup_strokes"]), 1)
            self.assertNotIn("driver_SGT", " ".join(r["text"]))


if __name__ == "__main__":
    unittest.main()
