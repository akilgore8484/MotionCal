"""Test-only: the Z backlash check on the mock printer (0.43.0).

`info(data)` is what motioncal/mech/zlash.py's own info() says for a made-up
printer with a Beacon (300 x 300, the probe 20 mm behind the nozzle).
MOCK_ZLASH=switch: an ordinary switching [probe], which cannot show lost
motion. MOCK_ZLASH=none: no probe at all.

`handle()` takes MOTIONCAL_TEST_Z_BACKLASH and writes a run. The result in it
is not typed in: readings from a made-up Z axis with play (the real height
follows the commanded one only after the play is taken up), a little sensor
noise and a slow drift go through zlash.py's own analysis.
`make_run(data, run_id, kind)` writes one directly, for the browser test:

  lost     30 µm of play
  none     no play
  coarse   no play, a probe that scatters by 30 µm
  near     150 µm of play with an approach move of 0.2 mm
  more     620 µm of play, more than the 0.4 mm approach move takes up
  reverse  the two groups differ the other way round
  error    the probe failed (no model loaded)
  stopped  stopped after seven readings

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import os
import random
import time

from motioncal.mech import zlash

MODE = os.environ.get("MOCK_ZLASH", "")
_n = [0]


class BeaconDevice:
    trigger_distance = 2.0
    trigger_dive_threshold = 1.0
    registered_probe_proximity = None


class BeaconProbeWrapper:
    def get_offsets(self, gcmd=None): return (0.0, 20.0, 2.0)
    def get_probe_params(self, gcmd=None): return {"lift_speed": 10.0}
    def get_lift_speed(self, gcmd=None): return 10.0
    def start_probe_session(self, gcmd): return self
    def run_probe(self, gcmd): return None


class SwitchProbe:
    def get_offsets(self, gcmd=None): return (0.0, 25.0, 1.2)
    def get_probe_params(self, gcmd=None): return {"probe_speed": 5.0, "lift_speed": 10.0}
    def start_probe_session(self, gcmd): return self
    def run_probe(self, gcmd): return None


class _Printer:
    """The few things zlash.info() asks of MotionCal's Klipper part."""

    def __init__(self, mode):
        self.objects = {}
        if mode == "switch":
            self.objects["probe"] = SwitchProbe()
        elif mode != "none":
            self.objects["probe"] = BeaconProbeWrapper()
            dev = BeaconDevice()
            dev.speed = 5.0
            self.objects["beacon"] = dev
        self.printer = self
        self.info = {"kinematics": "corexy",
                     "axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.},
                              "z": {"min": 0., "max": 250.}},
                     "limits": {"max_velocity": 300., "max_accel": 5000.,
                                "max_z_velocity": 15.}}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)


def mode_of(data):
    return MODE


def info(data):
    return zlash.info(_Printer(mode_of(data)))


# kind -> (play mm, noise mm, step mm or None, drift mm per reading)
KINDS = {"lost": (0.030, 0.0006, None, 0.0004), "none": (0.0, 0.0006, None, 0.0004),
         "coarse": (0.0, 0.030, None, 0.0), "near": (0.150, 0.0006, 0.2, 0.0),
         "reverse": (-0.025, 0.0006, None, 0.0), "error": (0.03, 0.0006, None, 0.0),
         "stopped": (0.030, 0.0006, None, 0.0), "more": (0.620, 0.0006, None, 0.0)}


def _readings(play, noise, step, drift, repeats, rng, z_m):
    """What a run stores: the distance the probe read after Z came down to
    the measuring height and after it came up to it, by turns."""
    # the reference probe came down a long way to z_m - step and stopped
    real, out = z_m - step + abs(play) / 2., []
    ref = None if play < 0 else round(real + rng.gauss(0, noise), 6)
    for i in range(2 * repeats):
        above = i % 2 == 0
        for c in ((z_m + step) if above else (z_m - step), z_m):
            real = min(max(real, c - abs(play) / 2.), c + abs(play) / 2.)
        gap = real if play >= 0 else 2 * z_m - real
        out.append({"from": zlash.ABOVE if above else zlash.BELOW,
                    "gap": round(gap + rng.gauss(0, noise) + drift * i, 6)})
    return out, ref


def make_run(data, run_id, kind="lost", repeats=6, step=None, x=None, y=None,
             tag=None, seed=7):
    """Write a Z backlash run (meta.json and results.json) into the data
    folder. Returns the zlash part of its results."""
    play, noise, kstep, drift = KINDS[kind]
    inf = info(data) if not MODE else zlash.info(_Printer(""))
    step = step or kstep or inf["step"]
    x = inf["x"] if x is None else x
    y = inf["y"] if y is None else y
    z_ref = 1.99875
    z_m = z_ref + step
    rows, ref = _readings(play, noise, step, drift, repeats, random.Random(seed), z_m)
    res = {"probe": "Beacon", "reader": "session", "x": x, "y": y,
           "probe_x": x + inf["x_offset"], "probe_y": y + inf["y_offset"],
           "repeats": repeats, "step": step, "speed": inf["speed"], "start_z": 20.0,
           "readings": rows, "error": None, "stopped": False, "restored": True,
           "z_ref": z_ref, "z_measure": round(z_m, 5)}
    if ref is not None:
        res["ref_gap"] = ref
    if kind == "error":
        res.update(readings=[], error="the probe reported: No Beacon model loaded")
        res.pop("z_ref"), res.pop("z_measure"), res.pop("ref_gap")
    if kind == "stopped":
        res.update(readings=rows[:7], stopped=True)
    meta = {"run_id": run_id, "version": "0.43.0", "created": time.time(),
            "tests": ["drivers", "zlash"], "done": ["drivers", "zlash"],
            "command": "MOTIONCAL_TEST_Z_BACKLASH CONFIRM=1", "warnings": [],
            "errors": ["stopped: stopped from the dashboard"] if kind == "stopped" else [],
            "zlash": res, "finished": time.time(),
            "temps": {"heater_bed": 24.0, "extruder": 25.0}}
    if tag:
        meta["tag"] = tag
    d = os.path.join(data, "runs", run_id)
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    exp = {"zlash": zlash.analyze(d, meta)}
    out = {"run_id": run_id, "analysis_version": "0.43.0", "experimental": exp,
           "errors": [], "summary": zlash.summary_lines(exp["zlash"])}
    for name, obj in (("meta.json", meta), ("results.json", out)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f)
    return exp["zlash"]


def handle(script, data, applied):
    if not script.startswith("MOTIONCAL_TEST_Z_BACKLASH"):
        return None
    applied.append(script)
    kv = dict(x.split("=") for x in script.split()[1:])
    if kv.get("CONFIRM") != "1":
        raise Exception("repeat the command with CONFIRM=1")
    why = info(data).get("why")
    if why:
        raise Exception("Z backlash cannot run here. " + why)
    _n[0] += 1
    make_run(data, time.strftime("20270202-%H%M%S") + "-%d" % _n[0], "lost",
             repeats=int(kv.get("REPEATS", 6)),
             step=float(kv["STEP"]) if kv.get("STEP") else None,
             x=float(kv["X"]) if kv.get("X") else None,
             y=float(kv["Y"]) if kv.get("Y") else None)
    return True
