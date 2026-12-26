"""0.45.1 checker F2: fault injection for the slow SGT search of the rail
drag map (SPEC 0.45.1, items 1-5), written from the spec alone.

A StallGuard2 reading that is low or zero on the slow strokes of the SGT
search no longer stops the test: SGT is raised (only on slow strokes) and
the slow stroke repeated. A slow stroke that could not be checked for a
stall leaves the position in doubt: once every motor reads clear of zero,
X and Y are homed again (G28 X Y through the G-code path) with the
printer's own driver settings, and the measurement settings are applied
again after it. A motor that stays at zero at every SGT tried stops the
test as before: no further motion, position-lost set, settings back.

The pretend printer is the one of test_0450_F_motion_faults (every move
and every driver write is logged) with a StallGuard2 reading modelled on
Alan's Voron 2.4 runs of 25 Dec (TMC5160 SpreadCycle, printer SGT
stepper_x 0, stepper_y -1, 40 mm/s warm-up):
    reading = L0 + K x (SGT - printer SGT) + gaussian noise, held to 0..1023,
and zero while the motor is loaded into a stall. L0 and the noise are the
medians and spreads of the runs' first warm-up stroke (stepper_x 39 with a
spread of about 6, no zeros; stepper_y 8 with a spread of about 7, about 15 %
zeros; at a 50 % cut stepper_x 17 and stepper_y 0 the whole stroke). K = 20
counts per SGT step: a plausible StallGuard2 slope (the 0.45.0 fakes used
60), small enough that several raises are needed. The reading is taken as
flat in speed between 40 and 100 mm/s.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import os
import re
import sys
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
from motioncal import mech                                # noqa: E402
from motioncal.mech import drag                           # noqa: E402
import test_mech_drag as T                                # noqa: E402
import test_0450_F_motion_faults as F                     # noqa: E402

fmt = F.fmt
Injected = F.Injected


class HomingFailed(Exception):
    """What Klipper's G28 raises when homing fails (a command error)."""


def P(L0, sgt0, k=20., noise=6.):
    return {"L0": float(L0), "sgt0": int(sgt0), "k": float(k), "noise": float(noise)}


# the Voron runs (see the module text)
VORON = {"stepper_x": P(39, 0), "stepper_y": P(8, -1, noise=7.)}
VORON_CUT50 = {"stepper_x": P(17, 0, noise=5.), "stepper_y": P(-30, -1, noise=7.)}
# low but steady on both motors: "alive", checked, no re-home
ALIVE_LOW = {"stepper_x": P(39, 0), "stepper_y": P(17, -1, noise=4.5)}
# a motor stalled from the start: zero at every SGT
DEAD_Y = {"stepper_x": P(39, 0), "stepper_y": P(0, -1, k=0., noise=0.)}
DEAD_Y_TOP = {"stepper_x": P(39, 0), "stepper_y": P(0, 58, k=0., noise=0.)}
DEAD_X = {"stepper_x": P(0, 0, k=0., noise=0.), "stepper_y": P(8, -1, noise=7.)}

TEST_SPEED = 100.


class VRig(F.Rig):
    """F.Rig with the modelled StallGuard2 reading, a G28 that homes (or
    fails, or shuts Klipper down) and a full record of the driver state at
    every move, write and home."""

    def __init__(self, model, home_hook=None, **kw):
        kw.setdefault("kind", "tmc5160")
        F.Rig.__init__(self, **kw)
        self.model = model
        self.home_hook = home_hook
        self.g28 = []
        sim = self.sim
        for n, d in sim.drivers.items():
            d.fields.values["sgt"] = model[n]["sgt0"]
            d.value = types.MethodType(self._value(model[n]), d)
        # every move: the driver state and where it started
        inner_mm = sim.th.manual_move

        def manual_move(xyz, speed):
            snap, frm = T.snapshot(sim), list(sim.th.pos)
            try:
                inner_mm(xyz, speed)
            finally:
                self.attempts[-1]["snap"] = snap
                self.attempts[-1]["from"] = frm
        sim.th.manual_move = manual_move
        # every script: G28 handled here, the rest as F.Rig does
        inner_rs = sim.run_script_from_command

        def run_script(script):
            tok = script.split()
            if tok and tok[0].upper() == "G28":
                return self._home(script)
            return inner_rs(script)
        sim.run_script_from_command = sim.run_script = run_script
        real_stop = sim._stop_point

        def stop_point():
            self.events.append(("stop", sim.stops))
            real_stop()
        sim._stop_point = stop_point

    def _value(self, p):
        def value(drv):
            pos, vel, axis, dd = drv.sim.th.state(drv.sim.now)
            if vel <= 0:
                return 0
            f = drv.load(axis, pos, dd, drv.sim.now) * drv.amps0 / drv.amps()
            base = p["L0"] + p["k"] * (drv.fields.values.get("sgt", 0) - p["sgt0"])
            x = base * (1.0 - f) + (drv.rng.gauss(0, p["noise"]) if p["noise"] else 0.)
            return int(max(0, min(1023, round(x))))
        return value

    def _home(self, script):
        sim = self.sim
        moves = [i for i, e in enumerate(self.events) if e[0] == "move"]
        last = moves[-1] if moves else -1
        rec = {"script": script, "snap": T.snapshot(sim), "after": len(self.attempts) - 1,
               "waited": any(e[0] == "wait" for e in self.events[last + 1:]),
               "down": self.down, "ok": False}
        self.g28.append(rec)
        self.events.append(("g28", len(self.g28) - 1))
        if self.down:
            self.after_down.append(script)
            raise Exception("Printer is shutdown")
        if self.home_hook:
            self.home_hook(self)
        if self.down:
            raise HomingFailed("Homing failed due to printer shutdown")
        sim.now = max(sim.now, sim.th.print_time) + 3.
        sim.th.print_time = sim.now
        ax = sim.info["axes"]
        sim.th.pos = [ax["x"]["max"], ax["y"]["max"], sim.th.pos[2]]
        sim.homed_axes = "xyz"
        rec["ok"] = True

    # what was done
    def strokes(self):
        return [k for k, kd in enumerate(self.kinds()) if kd == "stroke"]

    def slow(self, k):
        return self.attempts[k]["v"] < TEST_SPEED - 1e-6

    def stroke_axis(self, k):
        a = self.attempts[k]
        return 0 if abs(a["b"][0] - a["from"][0]) >= abs(a["b"][1] - a["from"][1]) else 1

    def g28_index(self, j):
        """The position in the events of G28 number j."""
        return [i for i, e in enumerate(self.events) if e == ("g28", j)][0]

    def move_event(self, k):
        return [i for i, e in enumerate(self.events) if e == ("move", k)][0]

    def moves_after_event(self, i):
        return [self.attempts[e[1]] for e in self.events[i + 1:] if e[0] == "move"]

    def sgt_writes(self):
        """(event index, stepper, value) of every SGT write."""
        out = []
        for i, e in enumerate(self.events):
            if e[0] != "script" or not e[1].startswith("SET_TMC_FIELD"):
                continue
            kv = dict(p.split("=") for p in e[1].split()[1:])
            if kv.get("FIELD", "").lower() == "sgt":
                out.append((i, kv["STEPPER"], int(kv["VALUE"])))
        return out

    def driver_writes(self):
        return [(i, e[1]) for i, e in enumerate(self.events) if e[0] == "script"
                and e[1].split()[0] in ("SET_TMC_FIELD", "SET_TMC_CURRENT")]

    def level(self, k, n):
        """The modelled level of motor n in move k."""
        p = self.model[n]
        return p["L0"] + p["k"] * ((self.attempts[k]["snap"][n].get("sgt") or 0) - p["sgt0"])

    def drag_text(self):
        return json.dumps(self.meta.get("drag") or {}, default=str)


def fmt_writes(r, i0, i1=None):
    ev = r.events[i0:i1]
    return "; ".join(e[1] if e[0] == "script" else
                     ("move %s" % fmt([r.attempts[e[1]]])) if e[0] == "move" else
                     "G28" if e[0] == "g28" else e[0] for e in ev) or "none"


class Base(F.DragBase):
    RUN = {"AXIS": "X", "PASSES": 1, "SPEED": 100}

    def vrig(self, model, **kw):
        r = VRig(model, **kw)
        self.rigs.append(r)
        return r

    def vref(self, model, run=None, simkw=None):
        r = self.vrig(model, **(simkw or {})).run(**(run or self.RUN))
        self.assertIsNone(r.err, "the reference run failed: %r" % (r.err,))
        return r

    def off_line(self, r, what):
        """Every stroke runs along its axis, on the middle of the other axis,
        from where the toolhead stands (not from where G28 left it)."""
        mid = [(r.sim.info["axes"][a]["min"] + r.sim.info["axes"][a]["max"]) / 2.
               for a in "xy"]
        for k in r.strokes():
            a = r.attempts[k]
            i = r.stroke_axis(k)
            j = 1 - i
            ok = abs(a["from"][j] - mid[j]) < 1e-6 and abs(a["b"][j] - mid[j]) < 1e-6
            self.assertTrue(ok, "%s: stroke %d is not on the line %s = %.1f: from %s to %s"
                            % (what, k, "XY"[j], mid[j], a["from"][:2], a["b"][:2]))

    def put_back(self, r, what):
        self.assertEqual(T.snapshot(r.sim), r.before, what + ": settings not put back")


# ------------------------------------------------------------- the Voron runs
class VoronGetsPast(Base):
    """SPEC 1, 2, 6: the Voron readings get past the slow strokes, X and Y
    are homed again once, with the printer's own settings, the measurement
    settings re-applied after it, then the axis is measured."""
    CASES = (
        ("voron cut 0", VORON, {}, {}),
        ("voron cut 0 run 2 passes", VORON, {}, {"PASSES": 2}),
        ("voron cut 25", VORON, {}, {"CURRENT_CUT": 25}),
        ("voron cut 50, stepper_y at zero", VORON_CUT50, {}, {"CURRENT_CUT": 50}),
        ("voron CoolStep on", VORON, {"semin": 5}, {}),
        ("voron StealthChop configured", VORON, {"en_pwm_mode": 1}, {}),
    )

    def check(self, r, what, axes="X"):
        self.assertIsNone(r.err, "%s: the run failed: %s\nmoves: %s" % (what, r.err, fmt(r.attempts)))
        st = r.strokes()
        n_axes = len(axes)
        # measured at the test speed
        fast = [k for k in st if not r.slow(k)]
        passes = int(self.run_kw.get("PASSES", 1))
        self.assertGreaterEqual(len(fast), n_axes * (2 * passes + 2),
                                "%s: not measured: %s" % (what, fmt([r.attempts[k] for k in st])))
        self.assertEqual(len(r.g28), n_axes, "%s: homed %d times (%s)"
                         % (what, len(r.g28), [g["script"] for g in r.g28]))
        for j, g in enumerate(r.g28):
            tok = g["script"].upper().split()
            self.assertEqual(tok[0], "G28")
            rest = "".join(tok[1:])
            self.assertTrue("X" in rest and "Y" in rest and "Z" not in rest,
                            "%s: not G28 X Y: %r" % (what, g["script"]))
            # the printer's own settings while it homes
            self.assertEqual(g["snap"], r.before,
                             "%s: G28 %d ran with MotionCal's settings: %s, printer's %s"
                             % (what, j, g["snap"], r.before))
            self.assertTrue(g["ok"])
            gi = r.g28_index(j)
            # strokes before it (of this axis): only at the speed where the
            # doubt arose, never faster
            # (the strokes of the axis this home belongs to: those after the
            # previous home, along the axis of the first stroke after this one)
            nxt_axis = [r.stroke_axis(k) for k in st if r.move_event(k) > gi][:1]
            before = [k for k in st if r.move_event(k) < gi and
                      (j == 0 or r.move_event(k) > r.g28_index(j - 1)) and
                      [r.stroke_axis(k)] == nxt_axis]
            self.assertTrue(before, "%s: G28 %d before any stroke" % (what, j))
            v0 = r.attempts[before[0]]["v"]
            faster = [k for k in before if r.attempts[k]["v"] > v0 + 1e-6]
            self.assertEqual(faster, [], "%s: strokes faster than %g mm/s before G28 %d: %s"
                             % (what, v0, j, fmt([r.attempts[k] for k in faster])))
            # the measurement settings and the SGT found, applied again after
            # it, before the next stroke
            after = [k for k in st if r.move_event(k) > gi]
            self.assertTrue(after, "%s: nothing after G28 %d" % (what, j))
            self.assertEqual(r.attempts[after[0]]["snap"], r.attempts[before[-1]]["snap"],
                             "%s: after G28 %d the stroke runs with %s, before it %s; "
                             "writes: %s" % (what, j, r.attempts[after[0]]["snap"],
                                             r.attempts[before[-1]]["snap"],
                                             fmt_writes(r, gi, r.move_event(after[0]) + 1)))
        self.off_line(r, what)
        self.put_back(r, what)
        self.assertEqual(r.sim.cleared, [], what + ": X/Y unhomed")
        self.assertEqual(r.lost, [], what + ": position-lost set")
        self.assertEqual([round(v, 3) for v in r.sim.th.pos[:2]], F.CENTRE,
                         what + ": not back at the centre")
        self.never_off(r, what)
        self.assertRegex(r.drag_text(), r"(?i)hom(ed|ing)[^\"]{0,40}again|re-?home",
                         what + ": the result does not say X and Y were homed again")

    def test_each_case(self):
        for name, model, simkw, runkw in self.CASES:
            with self.subTest(case=name):
                self.run_kw = dict(self.RUN, **runkw)
                r = self.vrig(model, **simkw).run(**self.run_kw)
                self.check(r, name)

    def test_both_axes(self):
        self.run_kw = dict(self.RUN, AXIS="XY")
        r = self.vrig(VORON).run(**self.run_kw)
        self.check(r, "voron XY", axes="XY")

    def test_cut50_stepper_y_handled_by_raising(self):
        # SPEC 6: stepper_y reads 0 the whole first stroke: SGT raised, not a stop
        r = self.vrig(VORON_CUT50).run(**dict(self.RUN, CURRENT_CUT=50))
        self.assertIsNone(r.err, str(r.err))
        ys = [v for _, n, v in r.sgt_writes() if n == "stepper_y"]
        self.assertTrue(ys and max(ys) > -1, "stepper_y's SGT never raised: %s" % ys)


class AliveIsChecked(Base):
    """SPEC 3: a low but steady reading counts as checked: no re-home."""

    def test_low_steady_no_rehome(self):
        for runkw in ({}, {"CURRENT_CUT": 25}, {"AXIS": "XY"}):
            with self.subTest(**runkw):
                r = self.vrig(ALIVE_LOW).run(**dict(self.RUN, **runkw))
                self.assertIsNone(r.err, str(r.err))
                self.assertEqual(r.g28, [], "homed again although every slow stroke "
                                 "read low but steady: %s" % [g["script"] for g in r.g28])
                self.put_back(r, "alive")
                self.assertEqual(r.lost, [])
                self.never_off(r, "alive")


# ---------------------------------------------------- a stall from the start
class StalledFromTheStart(Base):
    """SPEC 3, 4: zeros the whole stroke at every SGT are never "alive": the
    search raises SGT until SGT_TRIES or the register's top, then stops; no
    faster stroke, no G28, no motion after the stop, position lost, settings
    back."""
    CASES = (("stepper_y dead", DEAD_Y, {}),
             ("stepper_y dead, SGT near its top", DEAD_Y_TOP, {}),
             ("stepper_x dead", DEAD_X, {}),
             ("stepper_y dead, cut 50", DEAD_Y, {"CURRENT_CUT": 50}))

    def test_each(self):
        for name, model, runkw in self.CASES:
            with self.subTest(case=name):
                r = self.vrig(model).run(**dict(self.RUN, **runkw))
                what = name
                self.assertIsNotNone(r.err, what + ": the run went on")
                self.assertIsInstance(r.err, mech.MechError, what + ": %r" % (r.err,))
                st = r.strokes()
                self.assertTrue(st)
                v0 = r.attempts[st[0]]["v"]
                self.assertTrue(all(abs(r.attempts[k]["v"] - v0) < 1e-6 for k in st),
                                what + ": a faster stroke ran: %s" % fmt([r.attempts[k] for k in st]))
                self.assertLessEqual(len(st), drag.SGT_TRIES + 1, what + ": %d strokes" % len(st))
                self.assertEqual(r.g28, [], what + ": homed into an unknown position")
                self.no_motion_after(r, st[-1], what)
                self.unhomed(r, what)
                self.put_back(r, what)
                self.never_off(r, what)
                dead = [n for n in model if model[n]["k"] == 0][0]
                ws = [v for _, n, v in r.sgt_writes() if n == dead]
                self.assertTrue(ws and max(ws) > model[dead]["sgt0"],
                                what + ": SGT of %s never raised: %s" % (dead, ws))
                text = str(r.err)
                self.assertRegex(text, r"(?i)zero", what + ": " + text)
                self.assertRegex(text, r"(?i)current", what + ": no advice on the cut: " + text)
                self.assertRegex(text, r"(?i)highest|most sensitive|sensitivity|top|limit",
                                 what + ": does not say SGT was used up: " + text)
                self.assertNotIn("driver_SGT", text)


# ---------------------------------------------- a stall after a level was seen
class StallAfterLevel(Base):
    """A stall in a slow stroke that comes after a credible level (both
    motors well clear of zero) stops as a stall (0.44.1 rule)."""

    def test_each_credible_slow_stroke(self):
        for name, model, runkw in (("voron", VORON, {}),
                                   ("voron cut 50", VORON_CUT50, {"CURRENT_CUT": 50})):
            run = dict(self.RUN, **runkw)
            ref = self.vref(model, run)
            cand = [k for k in ref.strokes() if ref.slow(k) and
                    all(ref.level(k, n) >= 80 for n in model)]
            self.assertTrue(cand, name + ": no slow stroke with a credible level")
            for k in cand:
                with self.subTest(case=name, attempt=k, v=ref.attempts[k]["v"]):
                    r = self.vrig(model, stall=(ref.attempts[k]["n"], 150.)).run(**run)
                    what = "%s: stall in slow stroke %d" % (name, k)
                    self.assertIsNotNone(r.err, what + ": no error")
                    self.assertIn("stall", str(r.err), what + ": %s" % r.err)
                    self.no_motion_after(r, k, what)
                    self.unhomed(r, what)
                    self.put_back(r, what)
                    self.never_off(r, what)
                    later = [g for g in r.g28 if g["after"] >= k]
                    self.assertEqual(later, [], what + ": homed after the stall")


# ------------------------------------------------------- faults in the re-home
class RehomeFaults(Base):
    def first(self, model=VORON, run=None):
        ref = self.vref(model, run)
        self.assertEqual(len(ref.g28), 1)
        return ref

    def test_homing_raises(self):
        for name, model, runkw in (("voron", VORON, {}),
                                   ("voron cut 50", VORON_CUT50, {"CURRENT_CUT": 50}),
                                   ("voron CoolStep", VORON, {})):
            for exc in (HomingFailed("No trigger on x after full movement"),
                        Injected("homing raised")):
                with self.subTest(case=name, exc=type(exc).__name__):
                    def hook(r, exc=exc):
                        raise exc
                    simkw = {"semin": 5} if "CoolStep" in name else {}
                    r = self.vrig(model, home_hook=hook, **simkw).run(**dict(self.RUN, **runkw))
                    what = "%s: G28 raised %s" % (name, type(exc).__name__)
                    self.assertIsNotNone(r.err, what + ": no error")
                    self.assertEqual(len(r.g28), 1)
                    after = r.moves_after_event(r.g28_index(0))
                    self.assertEqual(after, [], what + ": moves after the failed home: %s"
                                     % fmt(after))
                    self.unhomed(r, what)
                    self.put_back(r, what)
                    self.never_off(r, what)
                    self.assertIsInstance(r.err, (mech.MechError, HomingFailed),
                                          what + ": not a command error: %r" % (r.err,))
                    self.assertRegex(str(r.err) + r.drag_text(), r"(?i)hom",
                                     what + ": the message does not say homing failed: %s" % r.err)
                    self.assertTrue(r.fault(), what + ": no fault recorded")

    def test_homing_returns_with_xy_not_homed(self):
        # G28 came back but Klipper does not show X and Y homed: nothing moves
        def hook(r):
            r.sim.homed_axes = "z"
            r.sim.now = max(r.sim.now, r.sim.th.print_time) + 1.
            r.sim.th.print_time = r.sim.now
            raise HomingFailed("Must home axis first")
        r = self.vrig(VORON, home_hook=hook).run(**self.RUN)
        self.assertIsNotNone(r.err)
        self.assertEqual(r.moves_after_event(r.g28_index(0)), [])
        self.put_back(r, "homed state lost")

    def test_shutdown_in_the_rehome(self):
        def hook(r):
            r.down = True
        r = self.vrig(VORON, home_hook=hook).run(**self.RUN)
        what = "shutdown during G28"
        self.assertIsNotNone(r.err, what + ": no error")
        self.assertRegex(str(r.err), r"(?i)shut ?down", what + ": %s" % r.err)
        gi = r.g28_index(0)
        self.assertEqual(r.moves_after_event(gi), [], what + ": moved after")
        self.assertEqual(r.after_down, [], what + ": written into a shutdown: %s" % r.after_down)
        self.never_off(r, what)

    def test_shutdown_right_before_the_rehome(self):
        # Klipper shuts down while the printer's own settings are being put
        # back for the home: no G28 into a shutdown, nothing written after
        ref = self.first()
        gi = ref.g28_index(0)
        last_move = max(i for i, e in enumerate(ref.events[:gi]) if e[0] == "move")
        writes = [i for i, e in enumerate(ref.events) if last_move < i < gi and e[0] == "script"]
        self.assertTrue(writes, "no put-back before G28: %s" % fmt_writes(ref, last_move, gi + 1))
        for w in range(len(writes)):
            with self.subTest(write=w):
                r = self.vrig(VORON)
                inner = r.sim.run_script_from_command
                box = {"n": 0}

                def rs(script, r=r, inner=inner, box=box, w=w):
                    if script.split()[0].startswith("SET_TMC") and r.g28 == [] and \
                            any(e[0] == "move" for e in r.events) and box.get("armed"):
                        if box["n"] == w:
                            r.down = True
                        box["n"] += 1
                    return inner(script)
                r.sim.run_script_from_command = r.sim.run_script = rs

                # arm after the last stroke before the home in the reference
                k_last = ref.events[last_move][1]

                def mh(i, when, box=box, k_last=k_last):
                    if i == k_last and when == "after":
                        box["armed"] = True
                r.move_hook = mh
                r.run(**self.RUN)
                what = "shutdown at put-back %d before G28" % w
                self.assertIsNotNone(r.err, what)
                self.assertEqual([g for g in r.g28 if not g["down"]], [],
                                 what + ": homed after the shutdown")
                self.assertEqual(r.attempts[k_last + 1:], [], what + ": moved: %s"
                                 % fmt(r.attempts[k_last + 1:]))
                self.never_off(r, what)

    def test_reapply_fails_after_the_home(self):
        # a measurement setting that cannot be written again after the home:
        # nothing is measured with half the settings; settings back
        ref = self.first()
        gi = ref.g28_index(0)
        nxt = min(i for i, e in enumerate(ref.events) if i > gi and e[0] == "move")
        writes = [e[1] for e in ref.events[gi + 1:nxt] if e[0] == "script"]
        sgt = [s for s in writes if "FIELD=sgt" in s]
        self.assertTrue(sgt, "SGT not applied again after G28: %s" % writes)
        r = self.vrig(VORON)
        kv = dict(p.split("=") for p in sgt[0].split()[1:])
        state = {"homed": False}
        inner = r.sim.run_script_from_command

        def rs(script):
            if script.split()[0] == "G28":
                state["homed"] = True
            elif state["homed"] and script == sgt[0] and not state.get("done"):
                state["done"] = True
                r.events.append(("script", script + " (refused)"))
                raise Exception("Unable to write tmc spi '%s' register COOLCONF" % kv["STEPPER"])
            return inner(script)
        r.sim.run_script_from_command = r.sim.run_script = rs
        r.run(**self.RUN)
        what = "SGT write after G28 refused"
        self.assertIsNotNone(r.err, what + ": the run went on")
        st = [k for k in r.strokes() if r.move_event(k) > r.g28_index(0)]
        self.assertEqual(st, [], what + ": strokes after it: %s" % fmt([r.attempts[k] for k in st]))
        self.put_back(r, what)
        self.never_off(r, what)


# ----------------------------------------------------------------- Stop
class StopInTheSearch(Base):
    """Stop pressed during the search is not a fault: no stroke after it.
    Where a slow stroke so far could not be checked and X/Y were not homed
    again yet, the position is in doubt: it must not be left as known
    (X/Y homed again, or marked as position lost), and nothing is moved
    on a doubtful position (the 0.44.1 principle)."""

    def runs(self):
        for name, model, runkw in (("voron", VORON, {}),
                                   ("voron cut 50", VORON_CUT50, {"CURRENT_CUT": 50})):
            run = dict(self.RUN, **runkw)
            ref = self.vref(model, run)
            gi = ref.g28_index(0)
            first_fast = min(ref.move_event(k) for k in ref.strokes() if not ref.slow(k))
            stops = [e[1] for i, e in enumerate(ref.events) if e[0] == "stop" and i < first_fast]
            for n in stops:
                si = [i for i, e in enumerate(ref.events) if e == ("stop", n)][0]
                doubt = any(ref.move_event(k) < si for k in ref.strokes()) and si < gi
                r = self.vrig(model)
                r.sim.stop_after = n
                r.run(**run)
                yield name, n, doubt, r

    def test_stop_ends_strokes_and_puts_back(self):
        for name, n, doubt, r in self.runs():
            with self.subTest(case=name, stop_after=n):
                what = "%s: stop at %d" % (name, n)
                self.assertIsInstance(r.err, T.Stopped, what + ": %r" % (r.err,))
                si = [i for i, e in enumerate(r.events) if e == ("stop", n)][0]
                st = [a for a in r.moves_after_event(si) if r.kind(a) == "stroke"]
                self.assertEqual(st, [], what + ": strokes after the stop: %s" % fmt(st))
                self.put_back(r, what)
                self.never_off(r, what)
                if not doubt:
                    self.assertEqual(r.lost, [], what)
                    self.assertEqual(r.sim.cleared, [], what)

    def test_stop_with_the_position_in_doubt(self):
        seen = 0
        for name, n, doubt, r in self.runs():
            if not doubt:
                continue
            seen += 1
            with self.subTest(case=name, stop_after=n):
                what = "%s: stop at %d after an unchecked slow stroke, before the re-home" \
                    % (name, n)
                si = [i for i, e in enumerate(r.events) if e == ("stop", n)][0]
                homed = [j for j, g in enumerate(r.g28) if r.g28_index(j) > si and g["ok"]]
                lost = bool(r.lost) or r.sim.cleared == ["xy"]
                self.assertTrue(homed or lost, what + ": the position is left as known "
                                "(not homed again, not marked lost)")
                if not homed:
                    after = r.moves_after_event(si)
                    self.assertEqual(after, [], what + ": moved on a doubtful position: %s"
                                     % fmt(after))
                else:
                    gi = r.g28_index(homed[0])
                    pre = [a for a in r.moves_after_event(si)
                           if r.move_event(r.attempts.index(a)) < gi]
                    self.assertEqual(pre, [], what + ": moved before homing: %s" % fmt(pre))
        self.assertTrue(seen, "no stop point between an unchecked stroke and the re-home")


# ------------------------------------------------------------ stroke caps
class StrokeCaps(Base):
    """0.44.1 caps on the slow strokes: if one motor stood still for a whole
    stroke the toolhead still stays STALL_ROOM inside every other axis
    (CoreXY: half the stroke on the other axis)."""

    def test_every_slow_stroke_is_capped(self):
        for y in ((0., 305.), (0., 200.), (0., 120.)):
            for axis in ("X", "XY"):
                with self.subTest(y=y, axis=axis):
                    r = self.vrig(VORON, y=y).run(**dict(self.RUN, AXIS=axis))
                    self.assertIsNone(r.err, "%s %s: %s" % (y, axis, r.err))
                    ax = r.sim.info["axes"]
                    lim = [(ax[a]["min"], ax[a]["max"]) for a in "xy"]
                    for k in r.strokes():
                        a = r.attempts[k]
                        i = r.stroke_axis(k)
                        j = 1 - i
                        L = abs(a["b"][i] - a["from"][i])
                        lo, hi = a["from"][j] - L / 2., a["from"][j] + L / 2.
                        self.assertGreaterEqual(lo, lim[j][0] + drag.STALL_ROOM - 1e-6,
                                                "stroke %d (%s, %g mm/s) %.1f mm long: a "
                                                "stalled motor reaches %s = %.1f"
                                                % (k, "XY"[i], a["v"], L, "XY"[j], lo))
                        self.assertLessEqual(hi, lim[j][1] - drag.STALL_ROOM + 1e-6,
                                             "stroke %d (%s, %g mm/s) %.1f mm long: a "
                                             "stalled motor reaches %s = %.1f"
                                             % (k, "XY"[i], a["v"], L, "XY"[j], hi))
                    self.off_line(r, "caps %s" % (y,))
                    self.assertEqual(len(r.g28), len(axis))

    def test_capped_when_stalled_from_the_start(self):
        r = self.vrig(DEAD_Y, y=(0., 120.)).run(**self.RUN)
        self.assertIsNotNone(r.err)
        for k in r.strokes():
            a = r.attempts[k]
            L = abs(a["b"][0] - a["from"][0])
            self.assertLessEqual(L / 2., 60. - drag.STALL_ROOM + 1e-6, fmt([a]))


# ------------------------------------------------------------- SGT writes
class SgtWrites(Base):
    """SGT is written only at standstill (after a finished wait), only
    raised on the slow strokes (apart from the printer's own value put
    back for the home and the found value applied again after it), and put
    back at the end; never M84 / M18."""

    def check(self, r, what):
        writes = r.sgt_writes()
        self.assertTrue(writes, what + ": SGT never written")
        st = r.strokes()
        # the slow phase: up to the first stroke at the test speed, or (when
        # none ran) up to the last stroke; the end-of-run put-back is not in it
        first_fast = min([r.move_event(k) for k in st if not r.slow(k)] or
                         [r.move_event(st[-1]) + 1 if st else 0])
        g28s = [r.g28_index(j) for j in range(len(r.g28))]
        meas = {n: r.model[n]["sgt0"] for n in r.model}
        orig = dict(meas)
        restored = set()
        for i, n, v in writes:
            # standstill: a finished wait since the last move (or no move yet)
            moves = [x for x, e in enumerate(r.events[:i]) if e[0] in ("move", "g28")]
            if moves and r.events[moves[-1]][0] == "move":
                self.assertTrue(any(e[0] == "wait" for e in r.events[moves[-1] + 1:i]),
                                "%s: %s SGT=%d written without a finished wait after %s"
                                % (what, n, v, fmt([r.attempts[r.events[moves[-1]][1]]])))
            if i > first_fast:
                continue
            nxt_move = min([x for x, e in enumerate(r.events) if x > i and e[0] == "move"]
                           or [len(r.events)])
            home_next = any(i < g < nxt_move for g in g28s)
            if home_next and v == orig[n]:
                restored.add(n)             # the printer's own, for the home
                continue
            if n in restored:
                self.assertEqual(v, meas[n], "%s: after the home %s SGT=%d, found %d"
                                 % (what, n, v, meas[n]))
                restored.discard(n)
                continue
            self.assertGreater(v, meas[n], "%s: %s SGT lowered (or kept) on the slow "
                               "strokes: %d -> %d" % (what, n, meas[n], v))
            prev = [x for x, e in enumerate(r.events[:i]) if e[0] == "move"]
            self.assertTrue(prev and r.slow(r.events[prev[-1]][1]) and
                            r.kind(r.attempts[r.events[prev[-1]][1]]) == "stroke",
                            "%s: %s SGT raised to %d not after a slow stroke" % (what, n, v))
            meas[n] = v
        if all(g["ok"] for g in r.g28):
            self.assertEqual(restored, set(), what + ": SGT not applied again after the home")
        else:
            # after a failed home nothing is applied again (and nothing moves)
            fail = r.g28_index([g["ok"] for g in r.g28].index(False))
            again = [(n, v) for i, n, v in writes if i > fail and v != orig[n]]
            self.assertEqual(again, [], what + ": SGT written after the failed home")
        for n in r.model:
            self.assertEqual(r.sim.drivers[n].fields.values["sgt"], orig[n],
                             what + ": %s SGT not put back" % n)
        self.never_off(r, what)

    def test_clean_runs(self):
        for name, model, runkw in (("voron", VORON, {}),
                                   ("voron XY", VORON, {"AXIS": "XY"}),
                                   ("voron cut 50", VORON_CUT50, {"CURRENT_CUT": 50}),
                                   ("alive low", ALIVE_LOW, {})):
            with self.subTest(case=name):
                r = self.vrig(model).run(**dict(self.RUN, **runkw))
                self.assertIsNone(r.err, name + ": %s" % r.err)
                self.check(r, name)

    def test_fault_runs_put_back(self):
        def raise_home(r):
            raise HomingFailed("No trigger")
        for name, model, kw in (("dead y", DEAD_Y, {}),
                                ("homing fails", VORON, {"home_hook": raise_home})):
            with self.subTest(case=name):
                r = self.vrig(model, **kw).run(**self.RUN)
                self.assertIsNotNone(r.err)
                self.check(r, name)


if __name__ == "__main__":
    unittest.main()
