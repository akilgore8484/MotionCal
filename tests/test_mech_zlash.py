"""Z backlash with the probe (0.43.0, motioncal/mech/zlash.py).

A simulated Z axis with play (class Axis), and probes shaped after the ones
read in Klipper, Kalico and Beacon's module:

  SwitchProbe        Klipper's [probe]: comes down until it switches
  OldSwitchProbe     the same, asked the older way (run_probe gives a list)
  BeaconProbeWrapper Beacon on Klipper: reads where it stands when it is
                     within its dive threshold of its trigger distance, comes
                     down to that distance from higher up
  PrinterEddyProbe   Klipper's [probe_eddy_current]: comes down to its height,
                     or reads where it stands with METHOD=scan
  KalicoProbe        Kalico: run_probe gives a list, and the probe's
                     begin_collect_distance() gives distance samples

What is shown:
  * the physics: on an axis with play a switching probe switches at the same
    commanded height after an approach from above and from below, and its
    travel from switching to letting go is play plus its own switching
    distance, so neither can tell the play;
  * a probe that reads a distance standing still shows the play, and the test
    finds it through each of the three ways of asking;
  * a steady drift is not taken for lost motion; no play is reported as
    "none measurable" with the smallest figure the run could have shown;
  * nothing moves lower than the reference probe stopped, nothing faster
    than the probe's own speed, and Z and the toolhead are put back, also
    after a failure and after a Stop.

This file may be distributed under the terms of the GNU GPLv3 license."""
import collections
import json
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from motioncal import mech, webapi                    # noqa: E402
from motioncal.mech import zlash                      # noqa: E402

Q = 0.00125             # one Z microstep (mm)
ProbeResult = collections.namedtuple("probe_result", [
    "bed_x", "bed_y", "bed_z", "test_x", "test_y", "test_z"])


class Err(Exception):
    pass


class Gcmd:
    error = Err

    def __init__(self, line, params=None):
        self.line = line
        parts = line.split()
        self.cmd = parts[0]
        self.params = dict(p.split("=", 1) for p in parts[1:])
        if params is not None:
            self.params = dict(params)
        self.said = []

    def get(self, k, default=Err):
        if k in self.params:
            return self.params[k]
        if default is Err:
            raise Err("missing " + k)
        return default

    def get_int(self, k, default=Err, minval=None, maxval=None):
        v = self.get(k, default)
        return None if v is None else int(v)

    def get_float(self, k, default=Err, minval=None, maxval=None, above=None,
                  below=None):
        v = self.get(k, default)
        return None if v is None else float(v)

    def get_commandline(self): return self.line
    def get_command(self): return self.cmd
    def respond_info(self, m): self.said.append(m)


# ------------------------------------------------------------- the simulation
class Axis:
    """A Z axis with play: the bed or gantry follows the drive only after
    the drive has turned through the play. `c` is the commanded height, `x`
    the real one; x always lies within play/2 of c, and it only moves when
    the drive pushes it."""

    def __init__(self, play=0.0, start=20.0):
        self.play = float(play)
        self.c = float(start)
        self.x = self.c + self.play / 2.        # as after coming down

    def to(self, c):
        self.c = float(c)
        self.x = min(max(self.x, self.c - self.play / 2.),
                     self.c + self.play / 2.)
        return self.x


class Toolhead:
    def __init__(self, axis, xy=(100.0, 100.0), zmax=250.0):
        self.axis = axis
        self.pos = [xy[0], xy[1], axis.c, 0.0]
        self.print_time = 100.0
        self.moves = []                 # (x, y, z, speed) of every manual move
        self.homed = "xyz"
        self.fail_moves = False
        self.zmax = zmax

    def get_position(self): return list(self.pos)

    def manual_move(self, coord, speed):
        if self.fail_moves:
            raise Err("Printer is shut down")
        new = [self.pos[i] if coord[i] is None else float(coord[i])
               for i in range(3)]
        if new[2] > self.zmax + 1e-9:
            raise Err("Move out of range")
        dist = math.sqrt(sum((a - b) ** 2 for a, b in zip(new, self.pos[:3])))
        self.print_time += dist / float(speed)
        self.moves.append(tuple(new) + (float(speed),))
        self.pos[:3] = new
        self.axis.to(new[2])

    def probing_step(self, z):
        """A step of a probing move (made by the probe itself)."""
        self.pos[2] = z
        self.axis.to(z)

    def wait_moves(self): pass
    def dwell(self, t): self.print_time += float(t)
    def get_last_move_time(self): return self.print_time

    def get_status(self, eventtime):
        return {"homed_axes": self.homed}


class Bed:
    """What a distance sensor sees: the real height above the bed, a little
    noise, and a slow drift with time."""

    def __init__(self, axis, th, noise=0.0005, drift=0.0, seed=1):
        self.axis, self.th = axis, th
        self.noise, self.drift = noise, drift
        self.rng = random.Random(seed)
        self.t0 = th.print_time

    def dist(self, t=None, samples=10):
        t = self.th.print_time if t is None else t
        n = self.rng.gauss(0, self.noise / math.sqrt(samples))
        return self.axis.x + n + self.drift * (t - self.t0)


class SwitchProbe:
    """Klipper's [probe]: a switch that closes at a real height `at` and
    opens again `own` higher (its own switching distance)."""
    speed, lift_speed = 5.0, 10.0

    def __init__(self, th, at=1.0, own=0.08, offsets=(0.0, 25.0, 1.0)):
        self.th, self.at, self.own = th, at, own
        self.offsets = offsets
        self.closed = False
        self.results = []
        self.lowest = None

    def get_offsets(self, gcmd=None): return self.offsets

    def get_probe_params(self, gcmd=None):
        return {"probe_speed": self.speed, "lift_speed": self.lift_speed,
                "samples": 1, "sample_retract_dist": 2.0}

    def _state(self):
        x = self.th.axis.x
        if x <= self.at:
            self.closed = True
        elif x >= self.at + self.own:
            self.closed = False
        return self.closed

    def descend(self):
        if self._state():
            raise Err("Probe triggered prior to movement")
        z = self.th.pos[2]
        while not self._state():
            z -= Q
            if z < -5:
                raise Err("No trigger on probe after full movement")
            self.th.probing_step(z)
        self.lowest = z if self.lowest is None else min(self.lowest, z)
        return z

    def start_probe_session(self, gcmd):
        self.results = []
        return self

    def run_probe(self, gcmd):
        z = self.descend()
        self.results.append(ProbeResult(
            self.th.pos[0] + self.offsets[0], self.th.pos[1] + self.offsets[1],
            z - self.offsets[2], self.th.pos[0], self.th.pos[1], z))

    def pull_probed_results(self):
        r, self.results = self.results, []
        return r

    def end_probe_session(self): pass


class OldSwitchProbe:
    """The same switch asked the older way."""
    speed, lift_speed = 5.0, 5.0

    def __init__(self, th, at=1.0):
        self.inner = SwitchProbe(th, at)
        self.th = th

    def get_offsets(self): return (0.0, 0.0, 1.0)
    def get_lift_speed(self, gcmd=None): return self.lift_speed

    def run_probe(self, gcmd):
        return [self.th.pos[0], self.th.pos[1], self.inner.descend()]


class BLTouchProbe(SwitchProbe):
    pass


BLTouchProbe.__module__ = "extras.bltouch"


class BeaconDevice:
    """What Beacon's own object holds that the test reads."""
    trigger_distance = 2.0
    trigger_dive_threshold = 1.0
    backlash_comp = 0.5
    speed, lift_speed = 5.0, 10.0
    registered_probe_proximity = None


class BeaconProbeWrapper:
    """Beacon as Klipper's probe object: reads where it stands near its
    trigger distance, comes down to it from higher up, and goes up and
    comes back down when it stands too low."""

    def __init__(self, th, bed, device=None, offsets=(0.0, 20.0)):
        self.th, self.bed = th, bed
        self.beacon = device or BeaconDevice()
        self.offsets = offsets
        self.results = None
        self.methods = []
        self.lowest = None
        self.no_model = False

    def get_offsets(self, gcmd=None):
        return (self.offsets[0], self.offsets[1], self.beacon.trigger_distance)

    def get_probe_params(self, gcmd=None):
        return {"lift_speed": self.beacon.lift_speed}

    def get_lift_speed(self, gcmd=None): return self.beacon.lift_speed

    def start_probe_session(self, gcmd):
        self.results = []
        return self

    def end_probe_session(self): self.results = None

    def pull_probed_results(self):
        r, self.results = self.results, []
        return r

    def run_probe(self, gcmd):
        if self.no_model:
            raise Err("No Beacon model loaded")
        self.methods.append(gcmd.get("PROBE_METHOD", "contact"))
        if self.methods[-1] != "proximity":
            raise Err("the touching method must not be used here")
        b, th = self.beacon, self.th
        dist = self.bed.dist()
        if dist > b.trigger_distance + b.trigger_dive_threshold:
            z = th.pos[2]
            while self.bed.axis.x > b.trigger_distance:
                z -= Q
                th.probing_step(z)
            dist = self.bed.dist()
        elif th.pos[2] < b.trigger_distance - b.trigger_dive_threshold:
            th.probing_step(b.trigger_distance + b.backlash_comp)
            th.probing_step(b.trigger_distance)
            dist = self.bed.dist()
        z = th.pos[2]
        self.lowest = z if self.lowest is None else min(self.lowest, z)
        res = [th.pos[0], th.pos[1], z + b.trigger_distance - dist]
        self.results.append(res)
        return res


class PrinterEddyProbe:
    """Klipper's [probe_eddy_current]: comes down to descend_z, or with
    METHOD=scan reads where it stands. The results come from the session."""

    def __init__(self, th, bed, descend_z=1.5):
        self.th, self.bed, self.descend_z = th, bed, descend_z
        self.results, self.methods = [], []
        self.lowest = None

    def get_offsets(self, gcmd=None): return (-20.0, 0.0, 0.0)

    def get_probe_params(self, gcmd=None):
        return {"probe_speed": 4.0, "lift_speed": 8.0}

    def start_probe_session(self, gcmd):
        self.scan = gcmd.get("METHOD", "automatic").lower() == "scan"
        self.methods.append("scan" if self.scan else "descend")
        self.results = []
        return self

    def run_probe(self, gcmd):
        th = self.th
        if not self.scan:
            z = th.pos[2]
            while self.bed.axis.x > self.descend_z:
                z -= Q
                th.probing_step(z)
        else:
            th.dwell(0.15)
        z = th.pos[2]
        self.lowest = z if self.lowest is None else min(self.lowest, z)
        sensor_z = self.bed.dist()
        if sensor_z > 5.0:
            raise Err("probe_eddy_current sensor not in valid range")
        self.results.append(ProbeResult(th.pos[0] - 20.0, th.pos[1],
                                        z - sensor_z, th.pos[0], th.pos[1], z))

    def pull_probed_results(self):
        r, self.results = self.results, []
        return r

    def end_probe_session(self): pass


class EddyEndstopWrapper:
    """Kalico's eddy probe: the part that gives distance samples."""

    def __init__(self, th, bed):
        self.th, self.bed = th, bed
        self.collections = 0
        self.streaming = 0          # data streams open (as Beacon keeps one)
        self.finished_at = []
        self.bad = lambda i: False  # which samples are "out of range"

    def begin_collect_distance(self):
        outer = self
        outer.collections += 1
        outer.streaming += 1
        begin = self.th.print_time

        class Collector:
            done = False

            def finish(self, before_time):
                if self.done:
                    return []
                self.done = True
                outer.streaming -= 1
                outer.finished_at.append(before_time)
                out, t, i = [], begin, 0
                while t < before_time:
                    # Beacon's collector gives 99.0 where it has no distance
                    out.append((t, 99.0 if outer.bad(i)
                                else outer.bed.dist(t, samples=1)))
                    t += 1 / 400.
                    i += 1
                return out
        return Collector()


class KalicoProbe:
    """Kalico's probe object: run_probe gives [x, y, z] after coming down."""
    speed, lift_speed = 5.0, 5.0

    def __init__(self, th, bed, z_offset=1.2):
        self.th, self.bed, self.z_offset = th, bed, z_offset
        self.mcu_probe = EddyEndstopWrapper(th, bed)
        self.probe_name = "eddy"
        self.lowest = None
        self.calls = 0

    def get_offsets(self): return (0.0, 30.0, self.z_offset)
    def get_lift_speed(self, gcmd=None): return self.lift_speed

    def run_probe(self, gcmd):
        self.calls += 1
        th, z = self.th, self.th.pos[2]
        while self.bed.axis.x > self.z_offset:
            z -= Q
            th.probing_step(z)
        self.lowest = z if self.lowest is None else min(self.lowest, z)
        return [th.pos[0], th.pos[1], z + self.z_offset - self.bed.dist()]


class DivingProbe(BeaconProbeWrapper):
    """A probe of the Beacon family that comes down on every reading."""

    def run_probe(self, gcmd):
        th, z = self.th, self.th.pos[2]
        while self.bed.axis.x > 2.0:
            z -= Q
            th.probing_step(z)
        self.results.append([th.pos[0], th.pos[1], z])
        return self.results[-1]


class Web:
    def __init__(self):
        self.task = None
        self.stages = []

    def progress(self, f, stage=None): self.stages.append((f, stage))
    def note(self, m): pass


class Printer:
    command_error = Err

    def __init__(self, objects): self.objects = objects
    def lookup_object(self, name, default=Err):
        o = self.objects.get(name, default)
        if o is Err:
            raise Err("no " + name)
        return o


class GcodeSide:
    def create_gcode_command(self, command, commandline, params):
        return Gcmd(commandline, params)


class ML:
    """The parts of the MotionCal Klipper object that the test uses."""

    def __init__(self, play=0.0, probe="beacon", noise=0.0005, drift=0.0,
                 seed=1, start_z=20.0):
        self.axis = Axis(play, start_z)
        self.th = Toolhead(self.axis)
        self.bed = Bed(self.axis, self.th, noise, drift, seed)
        self.info = {"axes": {"x": {"min": 0.0, "max": 300.0},
                              "y": {"min": -5.0, "max": 305.0},
                              "z": {"min": -2.0, "max": 250.0}},
                     "limits": {"max_velocity": 300.0, "max_accel": 5000.0,
                                "max_z_velocity": 15.0},
                     "kinematics": "corexy"}
        objects = {}
        if probe == "beacon":
            self.probe = BeaconProbeWrapper(self.th, self.bed)
            objects["beacon"] = self.probe.beacon
        elif probe == "eddy":
            self.probe = PrinterEddyProbe(self.th, self.bed)
        elif probe == "kalico":
            self.probe = KalicoProbe(self.th, self.bed)
        elif probe == "switch":
            self.probe = SwitchProbe(self.th)
        elif probe == "old":
            self.probe = OldSwitchProbe(self.th)
        elif probe == "bltouch":
            self.probe = BLTouchProbe(self.th)
        elif probe == "diving":
            self.probe = DivingProbe(self.th, self.bed)
            objects["beacon"] = self.probe.beacon
        else:
            self.probe = None
        if self.probe is not None:
            objects["probe"] = self.probe
        self.printer = Printer(objects)
        self.gcode = GcodeSide()
        self.web = Web()
        self.travel_speed = 150.0
        self.msgs = []
        self.stop_after = None          # readings before a Stop
        self.executed = None
        self.printing = False
        self.meta = None

    def _toolhead(self): return self.th
    def _move(self, xyz, speed): self.th.manual_move(xyz, speed)
    def _msg(self, gcmd, text): self.msgs.append(text)
    def _need_info(self, gcmd): pass

    def _stop_point(self):
        done = len(((self.meta or {}).get("zlash") or {}).get("readings") or [])
        if self.stop_after is not None and done >= self.stop_after:
            raise webapi.Stopped("stopped from the dashboard")

    def _guard(self, gcmd, moves=True):
        if self.printing:
            raise gcmd.error("MotionCal: refused while a print is active")
        if not moves:
            return True
        if not all(c in self.th.homed for c in "xyz"):
            raise gcmd.error("MotionCal: home all axes first (G28)")
        return bool(gcmd.get_int("CONFIRM", 0))

    def _execute(self, gcmd, tests):
        self.executed = (gcmd, list(tests))


def run(ml, line="MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"):
    ml.meta = {"tests": ["drivers", "zlash"], "errors": [], "warnings": []}
    center = ml.th.get_position()[:3]
    zlash.run(ml, Gcmd(line), "/nowhere", center, ml.meta)
    return zlash.analyze("/nowhere", json.loads(json.dumps(ml.meta)))


def series(lost_um, n=6, noise_um=0.0, drift_um=0.0, seed=1):
    """Readings as a run stores them: n from above and n from below by
    turns, with the given lost motion, noise and drift per reading."""
    rng = random.Random(seed)
    out = []
    for i in range(2 * n):
        side = zlash.ABOVE if i % 2 == 0 else zlash.BELOW
        um = (lost_um / 2. if side == zlash.ABOVE else -lost_um / 2.) \
            + drift_um * i + rng.gauss(0, noise_um)
        out.append({"from": side, "gap": 2.4 + um / 1000.})
    return out


# ------------------------------------------------------------------ the tests
class Physics(unittest.TestCase):
    """Why the test needs a probe that reads a distance."""

    def switch_heights(self, play):
        """The commanded height a switch probe switches at, after Z came
        down to the start height and after it came up to it."""
        out = {}
        for side in ("above", "below"):
            axis = Axis(play, 20.0)
            th = Toolhead(axis)
            probe = SwitchProbe(th, at=1.0)
            first = 3.0 + 0.5 if side == "above" else 3.0 - 0.5
            th.manual_move([None, None, first], 5.0)
            th.manual_move([None, None, 3.0], 5.0)
            out[side] = probe.descend()
        return out

    def test_a_switch_probe_switches_at_the_same_height_either_way(self):
        for play in (0.0, 0.02, 0.1, 0.3):
            h = self.switch_heights(play)
            self.assertAlmostEqual(h["above"], h["below"], delta=Q / 2,
                                   msg="play %g" % play)
            # ... and the play only shifts both together
            self.assertAlmostEqual(h["above"], 1.0 - play / 2., delta=2 * Q)

    def test_switch_to_release_travel_is_play_plus_the_switch(self):
        def travel(play, own):
            axis = Axis(play, 5.0)
            th = Toolhead(axis)
            probe = SwitchProbe(th, at=1.0, own=own)
            z = probe.descend()
            up = z
            while probe._state():
                up += Q
                th.probing_step(up)
            return up - z
        # two machines, one with play and a crisp switch, one without play
        # and a lazy switch: the same travel
        a, b = travel(0.10, 0.02), travel(0.0, 0.12)
        self.assertAlmostEqual(a, b, delta=2 * Q)
        self.assertAlmostEqual(a, 0.12, delta=3 * Q)

    def test_a_distance_reading_shows_the_play(self):
        for play in (0.0, 0.02, 0.1):
            got = {}
            for side in ("above", "below"):
                axis = Axis(play, 20.0)
                th = Toolhead(axis)
                bed = Bed(axis, th, noise=0.0)
                first = 2.4 + 0.4 if side == "above" else 2.0
                th.manual_move([None, None, first], 5.0)
                th.manual_move([None, None, 2.4], 5.0)
                got[side] = bed.dist()
            self.assertAlmostEqual(got["above"] - got["below"], play, places=9)


class Numbers(unittest.TestCase):
    def test_known_lost_motion_is_found(self):
        for lost in (8.0, 25.0, 120.0):
            est = zlash.estimate(series(lost, noise_um=1.0, seed=3))
            self.assertAlmostEqual(est["lost_um"], lost, delta=est["limit_um"])
            self.assertLess(est["limit_um"], 4.0)
            self.assertEqual((est["n_above"], est["n_below"]), (6, 6))
            status, headline, verdict, notes = zlash.judge(est, 0.4)
            self.assertEqual(status, "lost")
            self.assertRegex(headline, r"^about \d+ µm lost on reversal$")

    def test_no_play_is_none_measurable_with_its_number(self):
        est = zlash.estimate(series(0.0, noise_um=1.0, seed=7))
        status, headline, verdict, notes = zlash.judge(est, 0.4)
        self.assertEqual(status, "none")
        top = int(math.ceil(est["limit_um"]))
        self.assertEqual(headline, "none measurable (below %d µm)" % top)
        self.assertTrue(1 <= top <= 5, top)
        self.assertIn("below %d µm would not have shown" % top, notes[0])
        self.assertIn("that is good", verdict)

    def test_a_perfect_sensor_still_has_a_floor(self):
        est = zlash.estimate(series(0.0))
        self.assertEqual(est["limit_um"], zlash.FLOOR_UM)
        self.assertEqual(zlash.judge(est, 0.4)[1],
                         "none measurable (below 1 µm)")

    def test_a_steady_drift_is_not_lost_motion(self):
        # 3 µm per reading: the readings from below are each taken one
        # reading later, so their plain average is 3 µm off
        rows = series(0.0, noise_um=0.3, drift_um=3.0, seed=2)
        a = [r["gap"] for r in rows if r["from"] == zlash.ABOVE]
        b = [r["gap"] for r in rows if r["from"] == zlash.BELOW]
        naive = (sum(a) / len(a) - sum(b) / len(b)) * 1000.
        self.assertAlmostEqual(naive, -3.0, delta=0.5)
        est = zlash.estimate(rows)
        self.assertAlmostEqual(est["drift_um"], 3.0, delta=0.2)
        self.assertEqual(zlash.judge(est, 0.4)[0], "none")
        # and real lost motion under the same drift is still found
        est = zlash.estimate(series(15.0, noise_um=0.3, drift_um=3.0, seed=2))
        self.assertAlmostEqual(est["lost_um"], 15.0, delta=1.0)

    def test_how_often_noise_alone_is_called_lost_motion(self):
        wrong = found = 0
        for seed in range(400):
            if zlash.judge(zlash.estimate(
                    series(0.0, noise_um=2.0, seed=seed)), 0.4)[0] != "none":
                wrong += 1
            if zlash.judge(zlash.estimate(
                    series(20.0, noise_um=2.0, seed=seed)), 0.4)[0] == "lost":
                found += 1
        self.assertLessEqual(wrong, 12)         # 1 % is the design, 3 % the bar
        self.assertEqual(found, 400)

    def test_the_other_way_round_is_called_unclear(self):
        est = zlash.estimate(series(-30.0, noise_um=1.0))
        status, headline, verdict, notes = zlash.judge(est, 0.4)
        self.assertEqual(status, "reverse")
        self.assertIn("unclear", headline)
        self.assertIn("Play in the Z drive cannot do that", verdict)

    def test_lost_motion_near_the_step_asks_for_a_longer_step(self):
        est = zlash.estimate(series(150.0, noise_um=1.0))
        notes = zlash.judge(est, 0.2)[3]
        self.assertTrue(any("larger STEP" in n for n in notes), notes)
        notes = zlash.judge(est, 0.4)[3]
        self.assertFalse(any("larger STEP" in n for n in notes), notes)

    def test_a_coarse_run_says_so(self):
        est = zlash.estimate(series(0.0, noise_um=30.0, seed=4))
        status, headline, verdict, notes = zlash.judge(est, 0.4)
        if status == "none":
            self.assertTrue(any("coarse" in n for n in notes), notes)
        self.assertGreater(est["limit_um"], zlash.COARSE_UM)

    def test_too_few_readings(self):
        self.assertIsNone(zlash.estimate(series(10.0, n=1)))
        self.assertIsNone(zlash.estimate([]))
        self.assertIsNotNone(zlash.estimate(series(10.0, n=2)))
        self.assertEqual(zlash.t99(1), 63.66)
        self.assertEqual(zlash.t99(9), 3.25)
        self.assertEqual(zlash.t99(11), 3.05)
        self.assertEqual(zlash.t99(500), 2.70)


class WhichProbe(unittest.TestCase):
    def test_no_probe(self):
        i = zlash.info(ML(probe=None))
        self.assertFalse(i["available"])
        self.assertEqual(i["why"], zlash.NO_PROBE)

    def test_a_switching_probe_cannot_and_says_why(self):
        for kind, name in (("switch", "[probe]"), ("old", "[probe]"),
                           ("bltouch", "BLTouch")):
            i = zlash.info(ML(probe=kind))
            self.assertFalse(i["available"], kind)
            self.assertEqual(i["kind"], "switch")
            self.assertEqual(i["probe"], name)
            self.assertIn("cannot show lost motion", i["why"])
            self.assertIn(name, i["why"])
            self.assertIn("Beacon, Cartographer or an eddy current probe",
                          i["why"])

    def test_distance_probes(self):
        for kind, name, reader in (("beacon", "Beacon", "session"),
                                   ("eddy", "eddy current probe", "session"),
                                   ("kalico", "eddy current probe",
                                    "collector")):
            ml = ML(probe=kind)
            i = zlash.info(ml)
            self.assertTrue(i["available"], kind)
            self.assertEqual(i["probe"], name)
            self.assertEqual(zlash.find_probe(ml.printer).reader, reader)
            json.dumps(i)

    def test_what_the_dialog_gets(self):
        i = zlash.info(ML(probe="beacon"))
        # the probe (20 mm behind the nozzle in Y) over the middle of travel
        self.assertEqual((i["x"], i["y"]), (150.0, 130.0))
        self.assertEqual((i["x_offset"], i["y_offset"]), (0.0, 20.0))
        self.assertEqual((i["repeats"], i["repeats_min"], i["repeats_max"]),
                         (6, 3, 20))
        self.assertEqual((i["step"], i["step_min"], i["step_max"]),
                         (0.4, 0.1, 0.9))       # the dive threshold less 0.1
        self.assertEqual(i["speed"], 5.0)
        self.assertTrue(10 < i["seconds"] < 60, i["seconds"])
        self.assertEqual(zlash.info(ML(probe="eddy"))["step_max"], 1.0)
        self.assertEqual(zlash.info(ML(probe="eddy"))["speed"], 4.0)

    def test_speed_is_capped_by_the_z_limit(self):
        ml = ML(probe="beacon")
        ml.info["limits"]["max_z_velocity"] = 3.0
        self.assertEqual(zlash.info(ml)["speed"], 3.0)
        res = run(ml)
        self.assertEqual(res["status"], "none")
        # no Z move faster than that, the way back up at the end included
        z_moves = [b for a, b in zip([(100.0, 100.0, 20.0, 0)] + ml.th.moves,
                                     ml.th.moves) if abs(b[2] - a[2]) > 1e-9]
        self.assertTrue(z_moves)
        self.assertLessEqual(max(m[3] for m in z_moves), 3.0)

    def test_a_printer_without_x_and_y_axes(self):
        ml = ML(probe="beacon")
        ml.info["axes"] = {"z": {"min": 0.0, "max": 250.0}}
        i = zlash.info(ml)
        self.assertFalse(i["available"])
        self.assertEqual(i["why"], zlash.NO_XY)

    def test_the_place_stays_inside_the_travel(self):
        self.assertEqual(zlash.place({"axes": {"x": {"min": 0, "max": 120},
                                               "y": {"min": 0, "max": 120}}},
                                     (0.0, 80.0)), (60.0, 0.0))

    def test_kalico_beacon_uses_the_distance_probe_not_the_touching_one(self):
        ml = ML(probe="switch")                 # the default probe: touching
        device = BeaconDevice()
        device.registered_probe_proximity = KalicoProbe(ml.th, ml.bed)
        ml.printer.objects["beacon"] = device
        p = zlash.find_probe(ml.printer)
        self.assertIs(p.obj, device.registered_probe_proximity)
        self.assertEqual((p.kind, p.reader, p.name),
                         ("distance", "collector", "Beacon"))
        self.assertEqual(p.step_max, 0.9)

    def test_kalico_default_probe_from_the_probe_list(self):
        ml = ML(probe=None)
        probe = KalicoProbe(ml.th, ml.bed)

        class ProbeList:
            def get_default_probe(self): return probe
        ml.printer.objects["probe_list"] = ProbeList()
        self.assertIs(zlash.find_probe(ml.printer).obj, probe)
        probe.probe_name = "manual"             # Kalico's stand-in: no probe
        self.assertIsNone(zlash.find_probe(ml.printer))

    def test_kalico_without_a_default_probe_takes_a_listed_distance_probe(self):
        ml = ML(probe=None)
        switch, eddy = SwitchProbe(ml.th), KalicoProbe(ml.th, ml.bed)

        class ProbeList:
            def get_default_probe(self): return None
            def get_all(self): return {"klicky": switch, "eddy": eddy}
        ml.printer.objects["probe_list"] = ProbeList()
        self.assertIs(zlash.find_probe(ml.printer).obj, eddy)


class Run(unittest.TestCase):
    def check_safe(self, ml, res):
        """Nothing lower than the probe's own stop, nothing faster than the
        probe's speed on Z, everything back where it was."""
        zs = [m[2] for m in ml.th.moves]
        self.assertGreaterEqual(min(zs), ml.probe.lowest - 1e-12)
        self.assertAlmostEqual(ml.probe.lowest, res["z_ref"], delta=1e-5)
        for a, b in zip(ml.th.moves, ml.th.moves[1:]):
            if abs(b[2] - a[2]) > 1e-9 and b[2] < 19.0:
                self.assertLessEqual(b[3], res["speed"] + 1e-9)
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])
        self.assertTrue(res["restored"])
        self.assertLessEqual(max(m[3] for m in ml.th.moves), 150.0)

    def test_play_is_found_with_every_way_of_asking(self):
        for kind in ("beacon", "eddy", "kalico"):
            for play in (0.03, 0.12):
                ml = ML(play, kind)
                res = run(ml)
                self.assertEqual(res["status"], "lost", (kind, play))
                self.assertAlmostEqual(res["lost_um"], play * 1000.,
                                       delta=max(2.0, res["limit_um"]))
                self.assertEqual(len(res["readings"]), 12)
                self.assertEqual([r["from"] for r in res["readings"][:4]],
                                 ["above", "below", "above", "below"])
                self.check_safe(ml, res)
                self.assertIn("about %d µm lost on reversal"
                              % round(res["lost_um"]), ml.msgs[-1])
                self.assertIn("Nothing was changed", ml.msgs[-1])

    def test_no_play_is_none_measurable(self):
        for kind in ("beacon", "eddy", "kalico"):
            ml = ML(0.0, kind)
            res = run(ml)
            self.assertEqual(res["status"], "none", kind)
            self.assertRegex(res["headline"],
                             r"^none measurable \(below [1-3] µm\)$")
            self.check_safe(ml, res)
            self.assertEqual(zlash.summary_lines(res),
                             ["Z backlash: " + res["headline"]])

    def test_a_drifting_sensor_does_not_show_play(self):
        ml = ML(0.0, "beacon", drift=0.005)     # 5 µm a second
        res = run(ml)
        self.assertEqual(res["status"], "none")
        self.assertGreater(abs(res["drift_um"]), 1.0)

    def test_the_readings_are_taken_where_asked(self):
        ml = ML(0.05, "beacon")
        res = run(ml, "MOTIONCAL_TEST_Z_BACKLASH X=40 Y=60 REPEATS=4 "
                      "STEP=0.3 CONFIRM=1")
        self.assertEqual((res["x"], res["y"]), (40.0, 60.0))
        self.assertEqual((res["probe_x"], res["probe_y"]), (40.0, 80.0))
        self.assertEqual(len(res["readings"]), 8)
        self.assertEqual(res["step"], 0.3)
        self.assertAlmostEqual(res["z_measure"] - res["z_ref"], 0.3, places=3)
        at = [m for m in ml.th.moves if m[2] < 19.0]
        self.assertTrue(all(m[:2] == (40.0, 60.0) for m in at))
        heights = sorted(set(round(m[2] - res["z_ref"], 3) for m in at))
        self.assertEqual(heights, [0.0, 0.3, 0.6])

    def test_beacon_is_asked_for_its_distance_method(self):
        ml = ML(0.0, "beacon")
        run(ml)
        self.assertEqual(set(ml.probe.methods), {"proximity"})
        # the reference probe, one reading where it stopped, 12 readings
        self.assertEqual(len(ml.probe.methods), 14)

    def test_eddy_comes_down_once_and_then_reads_standing(self):
        ml = ML(0.0, "eddy")
        run(ml)
        self.assertEqual(ml.probe.methods, ["descend"] + ["scan"] * 13)

    def test_kalico_probes_once_and_collects_the_rest(self):
        ml = ML(0.0, "kalico")
        run(ml)
        self.assertEqual((ml.probe.calls, ml.probe.mcu_probe.collections),
                         (1, 13))

    def test_play_longer_than_the_approach_move_is_not_called_small(self):
        # STEP 0.4 mm can only take up play shorter than itself. With more,
        # the two groups differ by too little (or not at all); the reading
        # where the reference probe stopped shows it.
        for kind in ("beacon", "eddy", "kalico"):
            for play in (0.5, 0.62, 0.79, 0.9, 1.5):
                ml = ML(play, kind)
                res = run(ml)
                seen = res["lost_um"]
                self.assertLess(seen, play * 1000. - 50., (kind, play))
                self.assertEqual(res["status"], "more", (kind, play, seen))
                m = __import__("re").match(r"^at least (\d+) µm lost on reversal$",
                                           res["headline"])
                self.assertTrue(m, res["headline"])
                least = int(m.group(1))
                # never more than there is, and the truth while the play is
                # shorter than twice the approach move
                self.assertLessEqual(least, play * 1000. + 10.)
                if play < 0.8:
                    self.assertAlmostEqual(least, play * 1000., delta=10.)
                else:
                    self.assertAlmostEqual(least, 800., delta=10.)
                self.assertIn("longer approach move (STEP)", res["notes"][0])
                self.assertIn("at least about", res["verdict"])
                self.check_safe(ml, res)
        # with a longer approach move the same play is measured
        ml = ML(0.62, "eddy")
        res = run(ml, "MOTIONCAL_TEST_Z_BACKLASH STEP=0.9 CONFIRM=1")
        self.assertEqual(res["status"], "lost")
        self.assertAlmostEqual(res["lost_um"], 620., delta=3.)

    def test_play_up_to_the_approach_move_is_measured_in_full(self):
        for play in (0.2, 0.3, 0.39):
            res = run(ML(play, "beacon"))
            self.assertEqual(res["status"], "lost", play)
            self.assertAlmostEqual(res["lost_um"], play * 1000., delta=3.)
            self.assertAlmostEqual(res["rise_um"], 400., delta=3.)
        # close to the approach move: measured, and a longer one is advised
        res = run(ML(0.3, "beacon"))
        self.assertTrue(any("larger STEP" in n for n in res["notes"]))

    def test_a_probe_whose_scale_is_a_little_off_is_not_called_long_play(self):
        ml = ML(0.03, "eddy")
        true = ml.bed.dist
        ml.bed.dist = lambda t=None, samples=10: 0.85 * true(t, samples)
        res = run(ml)
        self.assertEqual(res["status"], "lost")
        self.assertAlmostEqual(res["rise_um"], 340., delta=3.)

    def test_no_reference_reading_when_the_probe_hardly_came_down(self):
        # started within the Beacon's own window: it reads where it stands,
        # so nothing says which way the play is taken up there
        ml = ML(0.03, "beacon", start_z=2.3)
        res = run(ml)
        self.assertNotIn("ref_gap", ml.meta["zlash"])
        self.assertIsNone(res["rise_um"])
        self.assertEqual(res["status"], "lost")
        self.assertAlmostEqual(res["lost_um"], 30., delta=2.)
        self.assertEqual(ml.th.get_position()[2], 2.3)
        # and never below where it stood at the start
        self.assertGreaterEqual(min(m[2] for m in ml.th.moves), 2.3)

    def test_the_sample_stream_is_closed_when_the_standstill_fails(self):
        # Kalico with Beacon: the collector holds the probe's data stream
        # open until finish() is called
        ml = ML(0.03, "kalico")
        dwell, n = ml.th.dwell, []

        def failing(t):
            n.append(t)
            if len(n) == 4:
                raise Err("Timer too close")
            dwell(t)
        ml.th.dwell = failing
        res = run(ml)
        self.assertEqual(res["error"], "the probe reported: Timer too close")
        self.assertEqual(ml.probe.mcu_probe.collections, 4)
        self.assertEqual(ml.probe.mcu_probe.streaming, 0)
        self.assertEqual(len(ml.probe.mcu_probe.finished_at), 4)
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])
        # ... also when the failure comes before the times are known, and
        # when closing fails as well: the first failure is the one reported
        ml = ML(0.03, "kalico")
        ml.meta = {}
        p = zlash.find_probe(ml.printer)
        ml.th.get_last_move_time = lambda: (_ for _ in ()).throw(Err("lost"))
        with self.assertRaises(Err) as c:
            zlash._read(ml, p, None, 2.4, 0.4)
        self.assertEqual(str(c.exception), "lost")
        self.assertEqual(ml.probe.mcu_probe.streaming, 0)
        # a reading that went well closes its stream once
        ml = ML(0.03, "kalico")
        run(ml)
        self.assertEqual(ml.probe.mcu_probe.streaming, 0)
        self.assertEqual(len(ml.probe.mcu_probe.finished_at), 13)

    def test_out_of_range_samples_are_not_averaged_in(self):
        clean = run(ML(0.03, "kalico", seed=4))
        ml = ML(0.03, "kalico", seed=4)
        ml.probe.mcu_probe.bad = lambda i: i % 7 == 3     # some samples 99.0
        res = run(ml)
        self.assertEqual(res["status"], "lost")
        self.assertAlmostEqual(res["lost_um"], 30., delta=2.)
        self.assertAlmostEqual(res["lost_um"], clean["lost_um"], delta=1.)
        # the probe stands 1.6 mm above the bed (its own 1.2 mm + 0.4 mm)
        self.assertTrue(all(1.5 < r["gap"] < 1.7 for r in res["readings"]),
                        [r["gap"] for r in res["readings"]])
        self.assertAlmostEqual(res["rise_um"], 400., delta=3.)
        # nothing but placeholders: no result, and it says why
        ml = ML(0.03, "kalico")
        ml.probe.mcu_probe.bad = lambda i: True
        res = run(ml)
        self.assertEqual(res["status"], "error")
        self.assertIn("outside the range it can read", res["error"])
        self.assertEqual(res["readings"], [])
        self.assertEqual(ml.probe.mcu_probe.streaming, 0)
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])

    def test_every_reading_has_its_own_approach_move(self):
        ml = ML(0.0, "beacon")
        res = run(ml)
        z = [m[2] for m in ml.th.moves if m[2] < 19.0]
        zr, zm, top = res["z_ref"], res["z_measure"], res["z_measure"] + 0.4
        self.assertEqual(len(res["readings"]), 12)      # the reference reading is not one of them
        want = []
        for i in range(12):
            want += [top if i % 2 == 0 else zr, zm]
        self.assertEqual([round(v, 4) for v in z], [round(v, 4) for v in want])

    def test_readings_that_do_not_follow_the_z_moves_give_no_result(self):
        # a probe whose "distance" is something else (twice the truth, or
        # running the wrong way): no figure is made from it
        for factor, word in ((2.0, "farther from"), (-1.0, "nearer to")):
            ml = ML(0.03, "eddy")
            true = ml.bed.dist
            ml.bed.dist = lambda t=None, samples=10, f=factor: 2.0 + f * (
                true(t, samples) - 2.0)
            ml.probe.descend_z = 2.0
            res = run(ml)
            self.assertEqual(res["status"], "error", factor)
            self.assertIn("do not follow the Z moves", res["headline"])
            self.assertIn(word, res["error"])
            self.assertNotIn("lost on reversal", res["headline"])
            self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])

    def test_a_probe_that_moves_z_while_reading_ends_the_run(self):
        ml = ML(0.05, "diving")
        res = run(ml)
        self.assertEqual(res["status"], "error")
        self.assertIn("moved Z by itself", res["error"])
        self.assertIn("try a smaller STEP", res["error"])
        # a probe without a dive threshold: it always goes to its own height
        class ScannerProbe(DivingProbe):
            pass
        ml = ML(0.05, "diving")
        del ml.printer.objects["beacon"]
        ml.probe = ml.printer.objects["probe"] = ScannerProbe(ml.th, ml.bed)
        self.assertEqual(zlash.find_probe(ml.printer).name, "Cartographer")
        res = run(ml)
        self.assertIn("moved Z by itself", res["error"])
        self.assertIn("cannot be made with it", res["error"])
        self.assertNotIn("smaller STEP", res["error"])
        ml = ML(0.05, "diving")
        res = run(ml)
        self.assertIn("no result", res["headline"])
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])
        self.assertTrue(res["restored"])
        self.assertEqual(zlash.summary_lines(res),
                         ["Z backlash: " + res["headline"]])

    def test_a_probe_that_fails_is_reported_and_z_goes_back(self):
        ml = ML(0.0, "beacon")
        ml.probe.no_model = True
        res = run(ml)
        self.assertEqual(res["error"],
                         "the probe reported: No Beacon model loaded")
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])
        self.assertIn("no result", ml.msgs[-1])

    def test_stop_puts_z_back_and_keeps_what_was_read(self):
        ml = ML(0.08, "beacon")
        ml.stop_after = 7
        with self.assertRaises(webapi.Stopped):
            run(ml)
        self.assertEqual(ml.th.get_position()[:3], [100.0, 100.0, 20.0])
        res = zlash.analyze("/nowhere", ml.meta)
        self.assertTrue(res["stopped"])
        self.assertEqual(len(res["readings"]), 7)
        self.assertEqual(res["status"], "lost")
        self.assertTrue(any("stopped early" in n for n in res["notes"]))
        # stopped before there was anything to compare
        ml = ML(0.08, "beacon")
        ml.stop_after = 2
        with self.assertRaises(webapi.Stopped):
            run(ml)
        res = zlash.analyze("/nowhere", ml.meta)
        self.assertEqual(res["status"], "error")
        self.assertIn("before there were two readings from each side",
                      res["headline"])

    def test_a_printer_that_cannot_move_back_says_so(self):
        ml = ML(0.0, "beacon")
        ml.probe.no_model = True
        orig = ml.th.manual_move
        calls = []

        def move(coord, speed):
            calls.append(coord)
            if len(calls) > 1:
                raise Err("Printer is shut down")
            orig(coord, speed)
        ml.th.manual_move = move
        res = run(ml)
        self.assertFalse(res["restored"])
        self.assertTrue(any("could not be moved back" in n
                            for n in res["notes"]))

    def test_no_room_above(self):
        ml = ML(0.0, "beacon")
        ml.info["axes"]["z"]["max"] = 2.5
        res = run(ml)
        self.assertIn("no room above", res["error"])

    def test_a_switching_probe_is_refused_by_the_run_too(self):
        ml = ML(0.1, "switch")
        with self.assertRaises(mech.MechError) as c:
            run(ml)
        self.assertIn("cannot show lost motion", str(c.exception))
        self.assertEqual(ml.th.moves, [])


class Options(unittest.TestCase):
    def opts(self, line, probe="beacon"):
        ml = ML(probe=probe)
        return zlash.options(ml, Gcmd(line), zlash.find_probe(ml.printer))

    def test_defaults(self):
        self.assertEqual(self.opts("X"), {"repeats": 6, "step": 0.4,
                                          "x": 150.0, "y": 130.0})

    def test_refusals(self):
        for line, word in (("X REPEATS=2", "REPEATS must be from 3 to 20"),
                           ("X REPEATS=21", "REPEATS"),
                           ("X STEP=0.05", "STEP must be from 0.1 to 0.9 mm"),
                           ("X STEP=0.95", "comes down by itself"),
                           ("X X=301", "X=301 is outside the travel"),
                           ("X Y=-6", "Y=-6 is outside the travel")):
            with self.assertRaises(mech.MechError) as c:
                self.opts(line)
            self.assertIn(word, str(c.exception), line)
        self.assertEqual(self.opts("X STEP=0.95", "eddy")["step"], 0.95)


class Command(unittest.TestCase):
    def test_registered(self):
        names = [c[0] for c in mech.commands()]
        self.assertIn("TEST_Z_BACKLASH", names)
        name, args, moves = webapi.COMMANDS["test_z_backlash"]
        self.assertEqual(name, "MOTIONCAL_TEST_Z_BACKLASH")
        self.assertTrue(moves)
        for a in ("X", "Y", "REPEATS", "STEP"):
            self.assertIn(a, args)
        self.assertEqual(mech.TESTS["zlash"], "zlash")

    def test_asks_first(self):
        ml = ML(probe="beacon")
        g = Gcmd("MOTIONCAL_TEST_Z_BACKLASH")
        zlash.command(ml, g)
        self.assertIsNone(ml.executed)
        self.assertIn("CONFIRM=1", ml.msgs[-1])
        self.assertIn("Clear the bed under the probe", ml.msgs[-1])
        self.assertEqual(ml.th.moves, [])

    def test_runs_as_a_test_of_a_run(self):
        ml = ML(probe="beacon")
        zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        self.assertEqual(ml.executed[1], ["drivers", "zlash"])

    def test_refusals(self):
        ml = ML(probe="switch")
        with self.assertRaises(Err) as c:
            zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        self.assertIn("cannot run here", str(c.exception))
        ml = ML(probe="beacon")
        with self.assertRaises(Err) as c:
            zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH STEP=5 CONFIRM=1"))
        self.assertIn("nothing was started", str(c.exception))
        ml.printing = True
        with self.assertRaises(Err):
            zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        ml.printing = False
        ml.th.homed = "xy"
        with self.assertRaises(Err):
            zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        ml.th.homed = "xyz"
        ml.web.task = "run 1"
        with self.assertRaises(Err) as c:
            zlash.command(ml, Gcmd("MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1"))
        self.assertIn("refused while run 1 is running", str(c.exception))
        self.assertIsNone(ml.executed)


class Stored(unittest.TestCase):
    def test_nothing_stored_nothing_said(self):
        self.assertIsNone(zlash.analyze("/nowhere", {"tests": ["zlash"]}))
        self.assertEqual(zlash.summary_lines(None), [])
        self.assertEqual(mech.summary_lines({}), [])

    def test_the_result_as_the_page_gets_it(self):
        ml = ML(0.04, "beacon")
        res = run(ml)
        json.dumps(res)
        for key in ("probe", "x", "y", "probe_x", "probe_y", "z_ref",
                    "z_measure", "step", "repeats", "speed", "readings",
                    "lost_um", "se_um", "limit_um", "scatter_um", "drift_um",
                    "n_above", "n_below", "status", "headline", "verdict",
                    "notes", "changed", "name"):
            self.assertIn(key, res)
        self.assertEqual(res["changed"], zlash.NOTHING_CHANGED)
        above = [r["um"] for r in res["readings"] if r["from"] == "above"]
        below = [r["um"] for r in res["readings"] if r["from"] == "below"]
        # the single readings, level and drift taken out: two groups that
        # stand apart by the lost motion
        self.assertAlmostEqual(sum(above) / 6 - sum(below) / 6, res["lost_um"],
                               delta=0.01)
        self.assertGreater(min(above), max(below))
        self.assertEqual(mech.summary_lines({"zlash": res}),
                         ["Z backlash: " + res["headline"]])
        self.assertEqual(mech.analyze("zlash", "/nowhere", ml.meta)["headline"],
                         res["headline"])

    def test_the_words(self):
        res = run(ML(0.04, "beacon"))
        text = " ".join([res["verdict"]] + res["notes"])
        for word in ("couplers", "lead-screw nuts", "belt tension",
                     "gearboxes", "probe mount that rocks", "Z hops",
                     "first layers"):
            self.assertIn(word, text)
        self.assertIn("no setting that compensates Z backlash", res["changed"])


if __name__ == "__main__":
    unittest.main()
