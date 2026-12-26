"""Test-only: the rail drag map on the mock printer (0.43.0).

`info(data)` is what motioncal/mech/drag.py's own info() says for a made-up
printer: CoreXY, 300 x 300, both motors on TMC2209 in SpreadCycle with
CoolStep set (so the test switches them to StealthChop and CoolStep off).
MOCK_DRAG=none: TMC2208 drivers, which have no load reading. MOCK_DRAG=half:
Cartesian, X on a TMC5160 in StealthChop, Y on a TMC2208.

`handle()` takes MOTIONCAL_TEST_DRAG and writes a run. The result in it is
not typed in: made-up readings (a load that depends on the position, with
noise, a lower number for a higher load) go through drag.py's own analysis.
`make_run(data, run_id, kind)` writes one directly, for the browser test:

  even     both axes even
  tight    X: a tight spot at 180 mm; Y even
  rises    Y rises toward its high end; X even
  oneway   X: higher at 100 mm while moving toward -X only
  dirs     X: moving toward +X is harder over the whole travel
  unsure   X: the passes do not agree
  nomap    X: the reading sits at zero
  belt     X: a tight spot that only stepper_x shows
  stall    X: a spot so tight that the reading falls to zero there at a
           current cut by 50 %
  asym     X: a spot +30 % toward +X, +7 % toward -X (two-way, the weaker side named)
  periodic X: six small spots 40 mm apart, one pulley turn (0.45.0)
  motoronly X: a spot of 14 % on stepper_x alone (7 % on the average of the two)
  narrow   X: a dip 4 mm wide at 200 mm (one or two readings per stroke)
  lowsens  X: passes that wobble against each other: nothing found, the limit above 8 %
`fault` (0.44.1): a dict stored as what stopped the test on the first axis; such a run has no
results.json (as the plugin leaves it) unless `analysed=True`
(kind stall / unchecked / restore / shutdown), with "X and Y are no longer
marked as homed" except for restore.

`cut` is the current reduction in percent (0.43.1; 25 unless given): the
motors run at 0.80 A and are measured at (100 - cut) % of it.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import json
import math
import os
import random
import zlib
import time

from motioncal.mech import drag

MODE = os.environ.get("MOCK_DRAG", "")
_n = [0]


class _Fields:
    def __init__(self, values):
        self.values = values

    def lookup_register(self, name, default=None):
        return "REG" if name in self.values else default

    def get_field(self, name, *a):
        return self.values[name]


class _Driver:
    def __init__(self, kind, values):
        self.kind, self.fields, self.mcu_tmc = kind, _Fields(values), self

    def get_tmc_frequency(self):
        return 12000000.

    def get_status(self, eventtime=None):
        return {"run_current": 0.8, "hold_current": 0.8}


class _Stepper:
    def __init__(self, name, grad):
        self.name, self.grad = name, grad

    def get_name(self):
        return self.name

    def get_step_dist(self):
        return 40. / 3200

    def calc_position_from_coord(self, p):
        return sum(g * x for g, x in zip(self.grad, p))


class _Printer:
    """The few things drag.info() asks of MotionCal's Klipper part."""
    UNSUPPORTED_KIN = ()

    def __init__(self, mode):
        s2209 = {"en_spreadcycle": 1, "tpwmthrs": 0, "tcoolthrs": 80, "mres": 4, "semin": 5,
                 "sg_result": 0, "irun": 20}
        s2208 = {"en_spreadcycle": 1, "tpwmthrs": 0, "mres": 4, "irun": 20}
        s5160 = {"en_pwm_mode": 1, "tpwmthrs": 0, "tcoolthrs": 0, "thigh": 0, "mres": 4,
                 "semin": 0, "sg_result": 0, "irun": 20}
        if mode == "none":
            kinds = {"stepper_x": ("tmc2208", s2208), "stepper_y": ("tmc2208", s2208)}
        elif mode == "half":
            kinds = {"stepper_x": ("tmc5160", s5160), "stepper_y": ("tmc2208", s2208)}
        else:
            kinds = {"stepper_x": ("tmc2209", s2209), "stepper_y": ("tmc2209", s2209)}
        corexy = mode != "half"
        self.steppers = [_Stepper("stepper_x", (1., 1., 0.) if corexy else (1., 0., 0.)),
                         _Stepper("stepper_y", (1., -1., 0.) if corexy else (0., 1., 0.)),
                         _Stepper("stepper_z", (0., 0., 1.))]
        self.drivers = {"%s %s" % (k, n): _Driver(k, dict(v)) for n, (k, v) in kinds.items()}
        self.info = {
            "kinematics": "corexy" if corexy else "cartesian",
            "steppers": {n: {"microsteps": 16, "full_steps_per_rotation": 200,
                             "rotation_distance": 40.,
                             "driver": {"section": "%s %s" % (kinds[n][0], n),
                                        "run_current": 0.8}}
                         for n in kinds},
            "axes": {"x": {"min": 0., "max": 300.}, "y": {"min": 0., "max": 300.},
                     "z": {"min": 0., "max": 250.}},
            "limits": {"max_velocity": 300., "max_accel": 5000.}}
        self.settings = {"autotune_tmc stepper_y": {}} if not mode else {}
        self.printer = self

    def lookup_object(self, name, default=None):
        return self.drivers.get(name, default)

    def _toolhead(self):
        return self

    def get_kinematics(self):
        return self

    def get_steppers(self):
        return list(self.steppers)

    def _settings_now(self):
        return self.settings


def mode_of(data):
    return MODE


def info(data):
    return drag.info(_Printer(mode_of(data)))


def _spot(at, extra, width=30.):
    return lambda pos: extra * math.exp(-0.5 * ((pos - at) / (width / 2.355)) ** 2)


# kind -> axis -> load(position, direction, pass number, motor) as a share
KINDS = {
    "even": {},
    "tight": {"x": lambda pos, d, p, m: _spot(180., 0.30)(pos)},
    "rises": {"y": lambda pos, d, p, m: 0.25 * (pos - 10.) / 280.},
    "oneway": {"x": lambda pos, d, p, m: _spot(100., 0.35)(pos) if d < 0 else 0.},
    "dirs": {"x": lambda pos, d, p, m: 0.2 if d > 0 else 0.},
    "unsure": {"x": lambda pos, d, p, m: 0.3 * math.sin(1.7 * p + pos / 60.)},
    "nomap": {"x": lambda pos, d, p, m: 0.745},
    "belt": {"x": lambda pos, d, p, m: _spot(180., 0.5)(pos) if m == "stepper_x" else 0.},
    "stall": {"x": lambda pos, d, p, m: _spot(180., 0.6)(pos)},
    # 0.44.1 (interfaces-B): a spot much stronger one way (RDM-03), a spot on one motor's line alone, too small to pass
    # on the average of the two (RDM-02), a dip about one reading wide (RDM-01), passes that wobble against each other
    # so that the limit for a finding rises above 8 % (RDM-06)
    "asym": {"x": lambda pos, d, p, m: _spot(150., 0.30 if d > 0 else 0.05)(pos)},
    # 0.45.0 (interfaces-B 9): six equal spots 40 mm apart (one turn of the mock's 40 mm pulley)
    "periodic": {"x": lambda pos, d, p, m: sum(_spot(c, 0.08, width=15.)(pos) for c in range(30, 260, 40))},
    "motoronly": {"x": lambda pos, d, p, m: _spot(150., 0.10)(pos) if m == "stepper_x" else 0.},
    "narrow": {"x": lambda pos, d, p, m: 0.375 if abs(pos - 200.) < 2. else 0.},
    "lowsens": {"x": lambda pos, d, p, m: 0.08 * math.sin(pos / 9. + 2.3 * p + (0.7 if m == "stepper_y" else 0.))},
}


def _readings(plan, load, passes, rng, base=200., noise=3., gain=1.):
    """What a run stores for one axis: per motor the stroke, position, speed
    and raw reading of every sample, the ramps included."""
    lo, hi, v, acc = plan["lo"], plan["hi"], plan["speed"], plan["accel"]
    ramp = v * v / (2. * acc)
    step = v * drag.PERIOD
    out = {}
    for m in plan["motors"]:
        if not m["ok"]:
            continue
        r = out[m["stepper"]] = {"stroke": [], "pos": [], "v": [], "raw": [],
                                 "failed": 0, "stealth_seen": 0}
        for s in range(2 * passes):
            d = 1 if s % 2 == 0 else -1
            n = int((hi - lo) / step)
            for k in range(n):
                along = (k + rng.random()) * step
                pos = lo + along if d > 0 else hi - along
                edge = min(along, (hi - lo) - along)
                vel = v if edge >= ramp else math.sqrt(max(0., 2. * acc * edge))
                # (friction is a fixed load: a larger share at a lower current)
                f = gain * load(pos, d, s // 2, m["stepper"]) if load else 0.
                raw = int(max(0, min(1023, round(base * (1. - f) + rng.gauss(0, noise)))))
                r["stroke"].append(s)
                r["pos"].append(round(pos, 3))
                r["v"].append(round(vel, 3))
                r["raw"].append(raw if vel > 0 else 0)
    return out


def _warmup(plan, strokes, rng):
    """0.45.0 (interfaces-B 5): warm-up strokes as raw/drag.json keeps them: each {dir, speed, level (the driver's usual
    reading), noise, sgt, label} gives one stroke at constant speed over the stroke's length."""
    out = []
    lo, hi = plan["lo"], plan["hi"]
    for n, w in enumerate(strokes):
        d, v = w.get("dir", "fwd"), float(w.get("speed") or plan["speed"])
        step = v * drag.PERIOD
        motors = {}
        for m in plan["motors"]:
            if not m["ok"]:
                continue
            pos, vel, raw = [], [], []
            for k in range(int((hi - lo) / step)):
                along = (k + rng.random()) * step
                pos.append(round(lo + along if d == "fwd" else hi - along, 3))
                vel.append(round(v, 3))
                raw.append(int(max(0, min(1023, round(w.get("level", 200.) + rng.gauss(0, w.get("noise", 3.)))))))
            motors[m["stepper"]] = {"pos": pos, "v": vel, "raw": raw, "failed": 0}
        out.append({"n": n, "dir": d, "speed": v, "label": w.get("label") or "warm-up at %g mm/s" % v,
                    "sgt": dict(w.get("sgt") or {}), "motors": motors})
    return out


def make_run(data, run_id, kind="even", axes="xy", speed=None, passes=3, tag=None,
             mode=None, restored=True, sgt=None, cut=25., fault=None, analysed=None,
             warmup=None, search=None, measured=True, drop_strokes=0, unhomed=None):
    """Write a drag map run (meta.json, raw/drag.json, results.json).
    0.45.0: `warmup` (list, see _warmup) stores warm-up strokes for the first axis; `search` the slow strokes' speeds of the
    SGT search; measured=False: the test stopped before a measured stroke (no readings); drop_strokes: the last strokes
    of the first axis are missing (a pass not completed); `unhomed`: the sentence stored with a fault."""
    pr = _Printer(mode_of(data) if mode is None else mode)
    # 0.44.1: a seed that is the same in every process (hash() of a string changes from run to run), so that a
    # made-up run reads the same each time the test runs
    rng = random.Random(zlib.crc32(("%s|%s" % (run_id, kind)).encode()) & 0xffff)
    meta = {"run_id": run_id, "version": "0.43.0", "created": time.time(),
            "tests": ["drivers", "drag"], "done": ["drivers", "drag"],
            "command": "MOTIONCAL_TEST_DRAG AXIS=%s CURRENT_CUT=%g CONFIRM=1" % (axes.upper(), cut),
            "warnings": [], "errors": [], "finished": time.time(),
            "drag": {"label": "", "axes": {}, "skipped": {}, "passes": passes,
                     "speed_asked": speed, "notes": [], "restored": restored,
                     "current_cut": float(cut)}}
    if tag:
        meta["tag"] = tag
    raw = {}
    for a in axes:
        p = drag.axis_plan(pr, a, speed, cut=cut)
        for m in p["motors"]:       # as after the test set the current: the nearest step
            if m.get("ok") and (m.get("current") or {}).get("can") and cut:
                m["current"]["used"] = round(int(m["current"]["target"] * 20 + .5) / 20., 3)
        if not p["ok"]:
            meta["drag"]["skipped"][a] = p["why"]
            continue
        for m in p["motors"]:
            m.pop("fields", None)
        p["warmup"] = True
        if sgt:         # as when the test had to shift SGT to get a reading
            for m in p["motors"]:
                if m["ok"] and m["reg"] == "DRV_STATUS":
                    m.update(sgt_was=sgt[0], sgt_used=sgt[1])
                    p["notes"].append(drag.sgt_note(m["stepper"], sgt[0], sgt[1]))
        if fault and a == axes[0]:      # 0.44.1 (RDM-07): what stopped the test, as the run stores it for X
            p["fault"] = dict(fault)
            p["unhomed"] = (unhomed or "X and Y are no longer marked as homed") if fault.get("kind") not in ("restore", "return") or fault.get("lost") else None
            meta["drag"]["fault"] = dict(fault, axis=a)
            meta["drag"]["unhomed"] = p["unhomed"]
        if search and a == axes[0]:
            p["search_speeds"] = list(search)
        meta["drag"]["axes"][a] = p
        raw[a] = {"motors": _readings(p, KINDS[kind].get(a), passes, rng,
                                      gain=100. / (100. - cut))}
        if a == axes[0] and not measured:
            raw[a]["motors"] = {n: {"stroke": [], "pos": [], "v": [], "raw": [], "failed": 0, "stealth_seen": 0}
                                for n in raw[a]["motors"]}
        if a == axes[0] and drop_strokes:
            for r in raw[a]["motors"].values():
                last = 2 * passes - drop_strokes
                keep = [i for i, s in enumerate(r["stroke"]) if s < last]
                for k in ("stroke", "pos", "v", "raw"):
                    r[k] = [r[k][i] for i in keep]
        if a == axes[0] and warmup:
            raw[a]["warmup"] = _warmup(p, warmup, rng)
    d = os.path.join(data, "runs", run_id)
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    with open(os.path.join(d, "raw", drag.RAW_FILE), "w") as f:
        json.dump(raw, f)
    exp = {"drag": drag.analyze(d, meta)}
    res = {"run_id": run_id, "analysis_version": "0.43.0", "experimental": exp,
           "errors": [], "summary": drag.summary_lines(exp["drag"])}
    # 0.44.1 (R4-1): a run stopped on a fault is left by the plugin with meta.json (meta.drag.fault) and its raw readings
    # but, unless the plugin analysed it before raising, no results.json; analysed=True writes one anyway
    if analysed is None:
        analysed = not fault
    for name, obj in (("meta.json", meta), ("results.json", res)):
        if name == "results.json" and not analysed:
            try:
                os.remove(os.path.join(d, name))
            except OSError:
                pass
            continue
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f)
    return res


# 0.45.0: Alan's own drag map runs of 25 Dec 2026 (helper B keeps them as test data in tests/data/real_0441/ and real_0450/): run id -> what it
# was. load_real() copies one into the mock's data folder and puts its stored readings through drag.py's analysis as it is
# now, so the page shows real readings with the current analysis.
REAL = {
    "20261225-161112": "Mercury One.1 (limited_corexy, TMC5160), X and Y at 100 mm/s, 25 % less current",
    "20261225-161758": "Mercury One.1, X and Y at 100 mm/s, 50 % less current",
    "20261225-161656": "Mercury One.1, X and Y at 200 mm/s, 50 % less current: stopped in the first warm-up stroke",
    "20261225-162849": "SecKit (CoreXY, TMC2240), X and Y at 100 mm/s, 50 % less current, a hand pressing on the carriage near Y 125",
    # 0.45.1: Alan's Voron 2.4 (CoreXY, TMC5160 in SpreadCycle, the printer's SGT stepper_x 0, stepper_y -1), all four stopped
    # by 0.45.0 in the first slow warm-up stroke (40 mm/s) before the SGT search could raise SGT (tests/data/real_0450)
    "20261225-201905": "Voron 2.4 (TMC5160), X at 100 mm/s, 50 % less current: stopped at 40 mm/s, stepper_y read 0 throughout",
    "20261225-202121": "Voron 2.4, X at 100 mm/s, 25 % less current: stopped at 40 mm/s, stepper_y mostly at 0",
    "20261225-202232": "Voron 2.4, X at 100 mm/s, current as usual: stopped at 40 mm/s, stepper_y low (median 8)",
    "20261225-202939": "Voron 2.4, X at 100 mm/s, current as usual with run current 1.2 A: stopped at 40 mm/s, stepper_y low (median 16.5)",
}
_TESTS_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "tests", "data")
REAL_DIRS = (os.environ.get("MOCK_REALDATA", ""), os.path.join(_TESTS_DATA, "real_0441"), os.path.join(_TESTS_DATA, "real_0450"))


def real_dir(src):
    for root in REAL_DIRS:
        if root and os.path.isfile(os.path.join(root, src, "meta.json")):
            return os.path.join(root, src)
    return None


def load_real(data, src, run_id=None, analyse=True):
    """Copy Alan's run `src` (a key of REAL) into data/runs/<run_id or src>; with `analyse`, results.json is worked out again
    from its raw readings by drag.py as it is now (a run without readings keeps the stored results.json). Returns the
    results' experimental.drag, or None when the run is not there."""
    import shutil
    s = real_dir(src)
    if s is None:
        return None
    run_id = run_id or src
    d = os.path.join(data, "runs", run_id)
    if os.path.isdir(d):
        shutil.rmtree(d)
    shutil.copytree(s, d, ignore=shutil.ignore_patterns("report.html"))
    with open(os.path.join(d, "meta.json")) as f:
        meta = json.load(f)
    if run_id != src:
        meta["run_id"] = run_id
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump(meta, f)
    rp = os.path.join(d, "results.json")
    if analyse and os.path.isfile(os.path.join(d, "raw", drag.RAW_FILE)):
        exp = {"drag": drag.analyze(d, meta)}
        res = {"run_id": run_id, "analysis_version": meta.get("version", ""), "experimental": exp,
               "errors": [], "summary": drag.summary_lines(exp["drag"])}
        with open(rp, "w") as f:
            json.dump(res, f)
        return exp["drag"]
    try:
        with open(rp) as f:
            return json.load(f)["experimental"]["drag"]
    except (OSError, ValueError, KeyError):
        return None


# 0.45.1: what the plugin as it is now (drag.run) does on Alan's Voron, through helper B's replay of those runs
# (tests/test_0451_B_rehome.py: a reading that rises by about 32 counts per SGT step and falls as 1/speed, from what each
# motor read at 40 mm/s in that run). kind:
#   ok        the slow strokes raise SGT, X and Y are homed again before the faster strokes, the axis is measured
#   dead      stepper_y stays at zero even at the highest SGT tried: the test stops (unchecked)
#   homefail  homing X and Y again fails: fault "rehome"
#   stop      a Stop after the unchecked slow stroke, before the homing: fault "unchecked", position lost
#   alive     every reading is alive from the start: no homing
REPLAY_KINDS = ("ok", "dead", "homefail", "stop", "alive")


def voron_replay(data, run_id, src="20261225-201905", kind="ok"):
    """Write run `run_id` (meta.json, raw/drag.json, results.json) as drag.run writes it on helper B's replay of Alan's
    Voron run `src`. Returns the results' experimental.drag, or None when B's replay is not there."""
    import sys
    tests = os.path.join(os.path.dirname(_TESTS_DATA))
    if tests not in sys.path:
        sys.path.insert(0, tests)
    try:
        import test_0451_B_rehome as B
        import test_mech_drag as T
    except ImportError:
        return None
    from motioncal import mech
    cut, amps, A = B.RUNS[src]
    sim = B.voron(A if kind not in ("dead", "alive") else
                  {"stepper_x": 40., "stepper_y": -30.} if kind == "dead" else {"stepper_x": 60., "stepper_y": 60.},
                  k=0.5 if kind == "dead" else B.K_SGT)
    if kind == "homefail":
        sim.home_fail = "No trigger on x after full movement"
    if kind == "stop":
        sim.stop_after = 2
    d = os.path.join(data, "runs", run_id)
    if os.path.isdir(d):
        import shutil
        shutil.rmtree(d)
    os.makedirs(os.path.join(d, "raw"))
    meta = {"run_id": run_id, "version": "0.45.1", "created": time.time(), "tests": ["drivers", "drag"],
            "command": "MOTIONCAL_TEST_DRAG AXIS=X CURRENT_CUT=%g CONFIRM=1" % (0 if kind in ("dead", "alive") else cut),
            "errors": [], "warnings": []}
    err = None
    try:
        drag.run(sim, T.Gcmd(CONFIRM=1, CURRENT_CUT=0 if kind in ("dead", "alive") else cut, AXIS="X"), d,
                 list(sim.th.pos), meta)
    except (mech.MechError, T.Stopped) as e:
        err = str(e)
    if err:
        meta["errors"].append(err)
    meta["done"], meta["finished"] = ["drivers", "drag"], time.time()
    exp = {"drag": drag.analyze(d, meta)}
    res = {"run_id": run_id, "analysis_version": "0.45.1", "experimental": exp, "errors": [], "summary": drag.summary_lines(exp["drag"])}
    for name, obj in (("meta.json", meta), ("results.json", res)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f)
    return exp["drag"]


def handle(script, data, applied):
    if not script.startswith("MOTIONCAL_TEST_DRAG"):
        return None
    applied.append(script)
    kv = dict(x.split("=") for x in script.split()[1:])
    if kv.get("CONFIRM") != "1":
        raise Exception("repeat the command with CONFIRM=1")
    _n[0] += 1
    make_run(data, time.strftime("20270201-%H%M%S") + "-%d" % _n[0], "tight",
             axes=kv.get("AXIS", "XY").lower(),
             speed=float(kv["SPEED"]) if kv.get("SPEED") else None,
             passes=int(kv.get("PASSES", 3)), cut=float(kv.get("CURRENT_CUT", 25)))
    return True
