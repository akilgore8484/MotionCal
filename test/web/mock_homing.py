"""Test-only: the sensorless homing side of the mock printer (0.40.0).

Used by mock_moonraker.py, which calls `info`, `handle`, `saved` and
`put_back`; and by homing_view.py, which calls `make_run` to put a finished
homing test into the mock's data folder. The result in that run is not made
up by hand: it comes from MotionCal's own search (exp_homing.Session) against
its simulated axis, through its own analysis.

0.40.3: `make_fixture_run` writes one of the four runs made on real printers
(test/web/fixtures/homing_0402_*.json) into the data folder, either analysed
again by this version (exp_homing.analyze, which adds grade, margins, beside,
thermal, coolstep and expect) or exactly as 0.40.2 stored it (old=True: none
of the new fields, and for the SGT runs the old `label` text).

Which printer the mock pretends to be:
  MOCK_HOMING=none   no axis can be tuned;
  MOCK_HOMING=sgt    X homes on a TMC5160 (SGT, counted the other way) with
                     TMC autotune, CoolStep acting;
  v02                X and Y sensorless on TMC2209 in SpreadCycle with TMC
                     autotune (the Voron 0.2 of the fixtures): CoolStep is
                     set but cannot act;
  v24                X and Y sensorless on TMC5160 with TMC autotune, SGT 0
                     (the Voron 2.4 of the fixtures): CoolStep acting;
  v24off             the same with semin 0: CoolStep off.
A mode followed by "+old" answers as MotionCal 0.40.2 did: no `coolstep` and
no `expect` in homing_info.
The mode comes from the environment and can be changed while the mock runs:
`set_mode(data, mode)` writes it into the data folder, where the mock reads
it on every request (homing_view.py does that for the fixture printers).

This file may be distributed under the terms of the GNU GPLv3 license."""
import json
import os
import sys
import threading
import time
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from motioncal import cfgsave               # noqa: E402
from motioncal import exp_homing as hm      # noqa: E402

MODE = os.environ.get("MOCK_HOMING", "")
MODE_FILE = "mock_homing_mode.txt"
SGT = MODE == "sgt"
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
# SGT / SGTHRS in the pretend driver, per printer
NOW = {"": {"x": 90}, "sgt": {"x": 1}, "none": {}, "v02": {"x": 110, "y": 130},
       "v24": {"x": 0, "y": 0}, "v24off": {"x": 0, "y": 0}}
MODEL = (70, 62, 58) if SGT else (120, 70, 55)      # see exp_homing.SimAxis
# the driver fields CoolStep is judged from (drivercalc.coolstep_state), as
# TMC autotune leaves them; the v02 / v24 values are the fixtures' own
F2209 = {"semin": 2, "seimin": 1, "tcoolthrs": 156, "tpwmthrs": 1048575,
         "en_spreadcycle": 1, "toff": 1, "hstrt": 7, "hend": 7, "tbl": 1,
         "mres": 3, "irun": 22}
F5160 = {"semin": 2, "seimin": 1, "tcoolthrs": 156, "tpwmthrs": 1048575,
         "thigh": 7, "en_pwm_mode": 0, "toff": 4, "hstrt": 7, "hend": 9,
         "tbl": 1, "mres": 4, "irun": 31}
_last = [MODE]      # the printer of the latest request, for put_back


def mode_of(data):
    """(printer, old): the mode file in the data folder, else the environment."""
    mode = MODE
    try:
        with open(os.path.join(data, MODE_FILE)) as f:
            mode = f.read().strip()
    except (OSError, TypeError):
        pass
    old = mode.endswith("+old")
    mode = mode[:-4] if old else mode
    return (mode if mode in NOW else ""), old


def set_mode(data, mode):
    """Make the running mock another printer (None: back to the environment)."""
    path = os.path.join(data, MODE_FILE)
    if mode is None:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    with open(path, "w") as f:
        f.write(mode)


def _info():
    st = {"rotation_distance": 40.0, "full_steps_per_rotation": 400,
          "microsteps": 32, "gear_ratio": 1.0, "electrical_period_mm": 0.4}
    return {"kinematics": "corexy",
            "steppers": {"stepper_x": dict(st), "stepper_y": dict(st)}}


def _both(driver, option, values, speeds, current, top):
    """X and Y sensorless on the same kind of driver, with TMC autotune."""
    s = {}
    for a in ("x", "y"):
        s["stepper_" + a] = {
            "endstop_pin": "%s_stepper_%s:virtual_endstop" % (driver, a),
            "rotation_distance": 40.0, "homing_speed": speeds[a],
            "homing_retract_dist": 0.0, "position_endstop": top,
            "position_min": 0.0, "position_max": top}
        s["%s stepper_%s" % (driver, a)] = {"run_current": current,
                                           option: values[a]}
        s["autotune_tmc stepper_" + a] = {"motor": "a-motor"}
    return s


def _settings(mode=None):
    """X sensorless on a TMC2209 with TMC autotune; Y on a switch."""
    mode = MODE if mode is None else mode
    if mode == "v02":
        return _both("tmc2209", "driver_sgthrs", {"x": 110, "y": 130},
                     {"x": 50.0, "y": 55.0}, 0.7037, 120.0)
    if mode in ("v24", "v24off"):
        return _both("tmc5160", "driver_sgt", {"x": 0, "y": 0},
                     {"x": 50.0, "y": 50.0}, 0.8977, 350.0)
    s = {"stepper_x": {"endstop_pin": "tmc2209_stepper_x:virtual_endstop",
                       "rotation_distance": 40.0, "homing_speed": 40.0,
                       "homing_retract_dist": 5.0, "position_endstop": 120.0,
                       "position_min": 0.0, "position_max": 120.0},
         "tmc2209 stepper_x": {"run_current": 0.7, "hold_current": 2.0,
                               "driver_sgthrs": 90},
         "autotune_tmc stepper_x": {"motor": "a-motor"},
         "stepper_y": {"endstop_pin": "^PG9", "rotation_distance": 40.0,
                       "homing_speed": 40.0, "position_endstop": 120.0,
                       "position_max": 120.0}}
    if mode == "none":
        s["stepper_x"]["endstop_pin"] = "tmc2208_stepper_x:virtual_endstop"
    if mode == "sgt":
        s["stepper_x"]["endstop_pin"] = "tmc5160_stepper_x:virtual_endstop"
        s["stepper_x"]["homing_retract_dist"] = 0.0
        del s["tmc2209 stepper_x"]
        s["tmc5160 stepper_x"] = {"run_current": 0.7, "driver_sgt": 1}
    return s


def _fields(mode, plan, now):
    """The live driver fields of this axis' motor on such a printer."""
    fl = dict(F5160 if plan.get("driver") == "tmc5160" else F2209)
    if mode == "v24off":
        fl["semin"] = 0
    fl[plan["field"]] = now
    return fl


def info(data):
    """What exp_homing.info() reports on such a printer."""
    mode, old = mode_of(data)
    _last[0] = mode
    now = NOW[mode]
    out = {"label": "", "axes": {}, "stale": False,
           "speed_top": hm.SPEED_TOP}
    for a in ("x", "y"):
        p = hm.axis_plan(_settings(mode), _info(), a)
        # as exp_homing.info(): the key stays and is always "" (0.40.3)
        p["label"] = hm.label_for(p.get("field")) if p["tunable"] else ""
        out["label"] = out["label"] or p["label"]
        if p["tunable"]:
            queued = [i for i in cfgsave.pending_load(data)
                      if i.get("key") == "homing:" + p["stepper"]]
            p.update(now=now[a], positive_dir=True, coolstep_speed=None,
                     queued=queued[0]["value"] if queued else None,
                     include_conflicts=[], default_accel=10000.0)
            if not old:
                # as exp_homing.live_plan(): the fields CoolStep is judged
                # from, its state, and what a run with the defaults takes
                p["driver_fields"] = _fields(mode, p, now[a])
                p["driver_clock"] = 12000000.0
                p["coolstep"] = hm.coolstep_info(p)
                span = p["position_max"] - p["position_min"]
                p["expect"] = hm.expect(p["homing_speed"], 10000.0,
                                        min(60.0, span / 2.0), 2.0)
                # 0.42.0: where the trials are made (positions of the form)
                p["usual_distance"] = hm.default_start(p)
                lim = {"min": p["position_min"], "max": p["position_max"]}
                mid = (lim["min"] + lim["max"]) / 2.0
                hm._live_place(types.SimpleNamespace(
                    info={"axes": {"x": lim, "y": lim}},
                    _default_point=lambda mid=mid: [mid, mid, 20.0]), p)
        p["findings"] = hm.findings(p)
        if old and p["tunable"] and p.get("autotune") and p.get("field") == "sgt":
            # the fixed sentence 0.40.2 had in place of the CoolStep line
            p["findings"].append({
                "level": "note", "source": "Trinamic application note AN-002",
                "text": "On this driver SGT is not only the homing "
                        "sensitivity: CoolStep, which TMC autotune switches "
                        "on, reads the motor load through the same value. "
                        "Saving a homing value can therefore change how far "
                        "the current is lowered while printing."})
        out["axes"][a] = p
    return out


def result(speed=None, current=None, accel=None, model=None):
    """A finished test of X as tune() records it: the real search against
    the model axis (by default it works from SGTHRS 70 to 120). speed,
    current and accel as given to the command (None: left alone)."""
    plan = info("/nonexistent")["axes"]["x"]
    sc = hm.scale_of(plan)
    axis = hm.SimAxis(sc, *(model or MODEL), period=0.4, margin=3.0, distance=60.0)
    res = dict((k, plan.get(k)) for k in (
        "axis", "stepper", "section", "driver", "driver_stepper", "field",
        "field_name", "option", "lo", "hi", "more", "engine", "autotune",
        "autotune_section", "autotune_option", "corexy"))
    res.update(hm.Session(sc, 0.4, 3.0, axis.trial, 3, name=plan["field_name"]).run())
    v = speed or 40.0
    res.update(original=NOW[MODE if MODE in NOW else ""]["x"] if SGT else 90,
               speed=v, accel=accel or 10000.0,
               distance=60.0, margin=3.0, start=60.0, usual_distance=60.0,
               park_axis="y", park=60.0, park_set=False, park_min=0.0,
               park_max=120.0,
               repeats=3, pause=2.0, period_mm=0.4,
               label=hm.label_for(plan["field"]),
               expect=hm.expect(v, accel or 10000.0, 60.0, 2.0),
               driver_fields=plan.get("driver_fields"),
               driver_clock=plan.get("driver_clock"),
               coolstep=plan.get("coolstep"),
               configured_speed=40.0, speed_differs=abs(v - 40.0) > 0.01,
               not_offered=hm.offer_blocks(plan, v, current, accel, 10000.0),
               run_current=0.7, rehomed="X and Y",
               current="%.2f A (CURRENT=)" % current if current
               else "0.70 A (run current)",
               findings=hm.findings(plan, v))
    return res


def _write(data, run_id, meta, res):
    d = os.path.join(data, "runs", run_id)
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    for name, obj in (("meta.json", meta), ("results.json", res)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f)
    return res


def make_run(data, run_id, speed=None, error=None, current=None, accel=None,
             model=None, after=None, temps=None):
    """Write a homing run (meta.json and results.json) into the data folder."""
    h = result(speed, current, accel, model)
    if error:
        h = dict(h, error=error, status=None, upper=None, lower=None,
                 recommended=None, width=None, rehomed=False)
    if after:
        h["after"] = after
    meta = {"run_id": run_id, "version": "0.40.3", "created": time.time(),
            "tests": ["drivers", "homing"], "done": ["drivers", "homing"],
            "command": "MOTIONCAL_TUNE_HOMING AXIS=X CONFIRM=1", "warnings": [],
            "errors": [], "homing": {"x": h}, "finished": time.time(),
            "temps": {"heater_bed": 24.0, "extruder": 25.0} if temps is None else temps}
    exp = {"homing": hm.analyze(meta)}
    res = {"run_id": run_id, "analysis_version": "0.40.3", "experimental": exp,
           "errors": [], "summary": hm.summary_lines(exp)}
    return _write(data, run_id, meta, res)


def fixture(name):
    with open(os.path.join(FIXTURES, "homing_0402_%s.json" % name)) as f:
        return json.load(f)


def make_fixture_run(data, name, run_id=None, old=False, tag=None, temps=None,
                     change=None, no_trials=False, cut=None):
    """Write one of the real runs into the data folder and return its homing
    results ({axis: result}).

    name: v24_sgt_narrow, v24_sgt_narrow_accel2000, v02_x or v02_y.
    old=False: meta.json as 0.40.2 stored it (the trials, the temperatures,
    and the driver snapshot every run starts with), analysed by this version.
    old=True: results.json exactly as 0.40.2 wrote it. The run store works
    such a result out again when it is read (motioncal/rundata.py), so the
    page shows it like a new one; no_trials=True leaves the homing part out
    of meta.json, which makes that impossible: the page then shows the stored
    result as it is.
    change: values put over the stored result before it is analysed (for
    example a run made at another speed, which was the homing_speed then).
    cut=N (with old=True): a test that broke off after N trial moves, as
    0.40.2 left it: no window in meta.json, and in results.json no homing
    part but the error its analysis ended with."""
    fx = fixture(name)
    run_id = run_id or fx["run_id"]
    axis = sorted(fx["meta_homing"])[0]
    stepper = fx["meta_homing"][axis]["driver_stepper"]
    meta = {"run_id": run_id, "version": "0.40.2", "created": time.time(),
            "tests": ["drivers", "homing"], "done": ["drivers", "homing"],
            "command": fx["command"], "warnings": [], "errors": [],
            "homing": json.loads(json.dumps(fx["meta_homing"])),
            "temps": dict(fx["temps"]) if temps is None else temps,
            "drivers": {stepper: {"section": fx["driver_section"], "registers": {
                "ALL": {"raw": 0, "fields": dict(fx["driver_fields"])}}}},
            "finished": time.time()}
    if tag:
        meta["tag"] = tag
    for h in meta["homing"].values():
        h.update(change or {})
    if cut is not None:
        for h in meta["homing"].values():
            for k in ("status", "upper", "lower", "recommended", "width",
                      "values", "counts", "repeat_mm"):
                h.pop(k, None)
            h["trials"] = h["trials"][:cut]
    if old:
        homing = json.loads(json.dumps(fx["result"]))
        for h in homing.values():
            h.update(change or {})
    else:
        homing = hm.analyze(meta)
    exp = {"homing": homing}
    res = {"run_id": run_id, "analysis_version": "0.40.2" if old else "0.40.3",
           "experimental": exp, "errors": [], "summary": hm.summary_lines(exp)}
    if cut is not None:
        res["experimental"] = {"errors": ["homing: 'width'"]}
        res["summary"] = []
    if no_trials:
        del meta["homing"]
    _write(data, run_id, meta, res)
    return homing


def handle(script, data, applied):
    """MOTIONCAL_HOMING_APPLY with the record keeping of the real command."""
    applied.append(script)
    kv = dict(x.split("=") for x in script.split()[1:])
    save = kv.get("SAVE") == "1"
    queue = kv.get("QUEUE") == "1" and not save
    a = kv["AXIS"].lower()
    plan = info(data)["axes"].get(a) or {"tunable": False, "reason": "no such axis"}
    now = NOW[_last[0]]
    if not plan["tunable"]:
        raise Exception("%s; nothing changed" % plan["reason"])
    value = int(kv["VALUE"])
    if not plan["lo"] <= value <= plan["hi"]:
        raise Exception("VALUE out of range")
    # as exp_homing.apply(): a value measured at another speed than the axis
    # homes at now is refused
    if kv.get("TESTED_AT") and abs(float(kv["TESTED_AT"]) - plan["homing_speed"]) > 0.01:
        raise Exception("tested at %g mm/s, but the printer homes at %g mm/s: the "
                        "sensitivity that works changes with speed. Set "
                        "homing_speed in printer.cfg, then test again; nothing "
                        "changed" % (float(kv["TESTED_AT"]), plan["homing_speed"]))
    want = {plan["section"]: {plan["option"]: value},
            plan["autotune_section"]: {plan["autotune_option"]: value}}
    title = "%s homing sensitivity: %s %d" % (a.upper(), plan["field_name"], value)
    before = now[a]
    now[a] = value
    rec = cfgsave.begin(data, "homing", kv.get("REQ", ""), want, save, title,
                        ["also written to [%s] %s" % (plan["autotune_section"],
                                                     plan["autotune_option"])])
    if queue:
        cfgsave.pending_add(data, {
            "key": "homing:" + plan["stepper"], "kind": "homing", "axis": a,
            "stepper": plan["stepper"], "value": value, "before": before,
            "driver_stepper": plan["driver_stepper"], "field": plan["field"],
            "want": want, "title": title})
    if not save:
        cfgsave.finish(data, rec, cfgsave.APPLIED, now=want, queued=queue)
        return
    cfgsave.finish(data, rec, cfgsave.SAVING)

    def restart():
        time.sleep(2.5)
        cfgsave.finish(data, cfgsave.load(data), cfgsave.SAVED, now=want)
    threading.Thread(target=restart, daemon=True).start()


def put_back(item):
    NOW[_last[0]][item["axis"]] = item["before"]
