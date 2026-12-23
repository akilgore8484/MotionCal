"""Test-only: the extruder tests' side of the mock printer (0.40.1, 0.40.2).

Used by mock_moonraker.py (`info`, `handle`, `put_back`) and by
extruder_tests.py, which calls `make_runs` to put a finished vibration test
and a finished driver tune into the mock's data folder. Those results are not
typed in: the vibration test's recordings are synthetic (a known resonance at
120 Hz) and go through MotionCal's own analysis; the driver tune is MotionCal's
own run_tune against the pretend printer of tests/test_extruder_tests.py, made
to behave like the first real run (a SecKit, December 2026): StealthChop about
a third quieter than SpreadCycle at the same current, the level falling with
the run current, and chopper timing, off time and interpolation making no
useful difference. All five levers are tried in it, so the card shows each.
`make_old_run` adds a result as MotionCal 0.40.1 stored it (the real one of
that first run, fixtures/exttune_0401_seckit.json), which the page has to
open without a winner and without an error.

The sensor noise in both is an ADXL345's (160 / 160 / 240 mm/s2 rms at 3200
samples per second), so the cards show what a real sensor's would.

MOCK_EXTTEST: "" an Orbiter on a TMC2209 (SpreadCycle, 0.85 A);
"filament" the same with a filament switch sensor that reports filament;
"autotune" with TMC autotune set up for the extruder (it runs the driver in
StealthChop and sets CoolStep); "nodriver" an extruder without a driver
Klipper can talk to; "none" a printer without an extruder motor of its own;
"quiet" a motor whose vibration is below the sensor's noise (the vibration
test says "not measurable", the tune compares nothing).

The driver sets its current in steps (0.0306 A here, as a TMC2209 with
0.110 ohm does): for the 0.85 A of the pretend printer.cfg it holds 0.857 A,
and the two steps the tune may try are 0.796 A (-7.1 %) and 0.918 A (+7.1 %),
the furthest that stay within 10 %. The motor chosen for the extruder on the
Drivers tab decides whether the step up may be tried: "" none chosen (it is
tried, with a caution); "autotune" an LDO-36STH20-1004AHG, rated 1.0 A
(tried); "quiet" a motor typed in with 0.87 A (left out, with the reason:
the next step, 0.887 A, is above it).

This file may be distributed under the terms of the GNU GPLv3 license."""
import json
import os
import shutil
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tests"))
from motioncal import cfgsave, runs             # noqa: E402
from motioncal import exp_extruder as ex        # noqa: E402

MODE = os.environ.get("MOCK_EXTTEST", "")
SECTION = "tmc2209 extruder"
START = {"mode": "spread", "current": 0.857, "intpol": 1, "toff": 3, "hstrt": 5,
         "hend": 0, "tbl": 2}
NOW = dict(START)
SD = ex.step_dist(4.69, 1.0, 200, 16)
GEO = ex.geometry(SD, 16, 200, 1.75)
LIM = {"max_velocity": 120., "max_accel": 800., "max_dist": 50.}
RUN_CURRENT = 0.85              # run_current of the pretend printer.cfg
DRIVER_MAX = 2.0                # what Klipper sets on a TMC2209 at most
MOTOR = {"autotune": (1.0, "ldo-36sth20-1004ahg(xh)"),
         "quiet": (0.87, "typed in on the Drivers tab")}.get(MODE, (None, None))
STEP = 0.857 / 28.              # one current step of the pretend driver
# What MotionCal 0.40.2 and earlier wrote into results about where a test had
# run. 0.40.3 writes it nowhere and the page shows it nowhere; results stored
# earlier still hold it, so the browser tests keep it to check exactly that.
OLD_NOTE = "not run on a real printer yet"


def held_of(req):
    """What the pretend driver holds for a requested current (the nearest
    of its 32 steps, as Klipper's TMC2209 arithmetic gives it)."""
    return (max(0, min(31, int(req / STEP + .5) - 1)) + 1) * STEP


def currents():
    """The run-current lever on this printer (exp_extruder.current_plan):
    worked out from what the driver would hold, and left out while the
    driver holds a current that is not the configured one."""
    return ex.current_steps(RUN_CURRENT, held_of, True, DRIVER_MAX, MOTOR[0],
                            MOTOR[1], NOW["current"])


def info(data):
    """What exp_extruder.info() reports on such a printer."""
    out = {"label": ex.LABEL, "held": False, "ok": False, "why": "",
           "tune": {"ok": False, "why": ""}, "refuse": [], "sensors": []}
    if MODE == "none":
        out["why"] = out["tune"]["why"] = ("this printer has no [extruder] with a "
                                           "motor of its own")
        return out
    line = {"width": 0.45, "height": ex.LAYER, "area": ex.line_area(0.45, ex.LAYER),
            "nozzle": 0.4, "from_nozzle": True}
    pl = ex.plan_test(GEO, LIM)
    out.update(ok=True, geo=GEO, limits=LIM, line=line,
               spacing=ex.spacing_table(GEO, line["area"]),
               config={"rotation_distance": 4.69, "gear_ratio": 1.0, "microsteps": 16,
                       "full_steps_per_rotation": 200, "nozzle_diameter": 0.4,
                       "filament_diameter": 1.75},
               defaults={"flow_min": ex.FLOW_RANGE[0], "flow_max": ex.FLOW_RANGE[1],
                         "steps": ex.FLOW_POINTS, "hold": ex.HOLD,
                         "tune_hold": ex.TUNE_HOLD, "accel": ex.ACCEL, "layer": ex.LAYER,
                         "hold_max": ex.HOLD_MAX, "long_factor": ex.LONG_FACTOR,
                         "tune_long_factor": ex.TUNE_LONG_FACTOR},
               hotend={"temperature": 24.0, "target": 0.0, "limit": 170.0},
               plan={"points": len(pl["points"]), "seconds": pl["seconds"],
                     "flows": [p["flow"] for p in pl["points"]],
                     "rev_s": [pl["points"][0]["rev_s"], pl["points"][-1]["rev_s"]],
                     "skipped": pl["skipped"], "notes": pl["notes"],
                     "seconds_long": ex.plan_test(GEO, LIM, long=True)["seconds"]})
    out["sensors"] = [{"name": "filament_motion_sensor sfs", "short": "sfs",
                       "kind": "motion", "detected": True, "enabled": True},
                      {"name": "hall_filament_width_sensor",
                       "short": "hall_filament_width_sensor", "kind": "other",
                       "detected": None, "enabled": None}]
    if MODE == "filament":
        out["sensors"].append({"name": "filament_switch_sensor toolhead",
                               "short": "toolhead", "kind": "switch",
                               "detected": True, "enabled": True})
        out["refuse"] = ["the filament sensor [filament_switch_sensor toolhead] "
                         "reports filament: take the filament out of the extruder first"]
    if MODE == "nodriver":
        out["tune"] = {"ok": False, "section": None,
                       "why": "the extruder has no Trinamic driver section Klipper can "
                              "talk to (UART or SPI)"}
        return out
    cp = currents()
    times = ex.tune_times(NOW, True, True, cp, GEO, LIM, list(ex.TUNE_FLOWS), ex.ACCEL)
    out["tune"] = {
        "ok": True, "why": "", "section": SECTION, "type": "tmc2209",
        "state": dict(NOW), "label": ex.state_label(NOW), "can_stealth": True,
        "can_interpolate": True, "enable_pin": True, "autotune": MODE == "autotune",
        "run_current_config": 0.85, "flows": list(ex.TUNE_FLOWS),
        "flows_from": "MotionCal's defaults (no vibration test names any)",
        "currents": cp, "stands_in_stealth": True,
        "queued": next((i.get("values") for i in cfgsave.pending_load(data)
                        if i.get("key") == "extruder"), None),
        "can_save": True, "save_why": ""}
    out["tune"].update(times)
    if MODE == "autotune":
        out["tune"].update(
            autotune_section="autotune_tmc extruder",
            autotune_mode={"option": "stealthchop_threshold", "value": ex.STEALTH_ALWAYS,
                           "text": "StealthChop at every speed, as the driver runs now"},
            autotune_thresholds=[{"field": "tcoolthrs", "option": "coolstep_threshold",
                                  "what": "CoolStep above this speed", "live": 120,
                                  "config": None}])
    return out


def _values(kv):
    v = {}
    for f in ex.CHOP:
        if f.upper() in kv:
            v[f] = int(kv[f.upper()])
    if "MODE" in kv:
        v["mode"] = {"spreadcycle": "spread", "stealthchop": "stealth"}[kv["MODE"]]
    if "CURRENT" in kv:
        v["current"] = round(float(kv["CURRENT"]), 3)
    if "INTERPOLATE" in kv:
        v["intpol"] = int(kv["INTERPOLATE"])
    return v


def handle(script, data, applied):
    """MOTIONCAL_EXTRUDER_APPLY with the record keeping of the real command."""
    applied.append(script)
    kv = dict(x.split("=") for x in script.split()[1:])
    save = kv.get("SAVE") == "1"
    queue = kv.get("QUEUE") == "1" and not save
    at_off = kv.get("AUTOTUNE_OFF") == "1"
    if MODE in ("none", "nodriver"):
        raise Exception("the extruder has no driver this can set; nothing changed")
    values = _values(kv)
    if not values:
        raise Exception("give at least one of TOFF= HSTRT= HEND= TBL= MODE= CURRENT= "
                        "INTERPOLATE=; nothing changed")
    if "current" in values:
        # the bounds of the real command (exp_extruder.current_check): decided
        # by what the driver would hold, before anything is written
        cur = values["current"]
        ref_held, held = held_of(RUN_CURRENT), held_of(cur)
        lo, hi = ref_held * (1. - ex.CURRENT_STEP), ref_held * (1. + ex.CURRENT_STEP)
        if not lo * (1. - 1e-9) <= held <= hi * (1. + 1e-9):
            raise Exception(
                "for CURRENT %s A the driver would hold %.3f A, which is %.1f %% %s "
                "the %.3f A it holds for the run_current of printer.cfg (%s A); this "
                "test stays within %.0f %% (%.3f to %.3f A held); nothing changed"
                % (ex._show(cur), held, 100. * abs(held / ref_held - 1.),
                   "above" if held > ref_held else "below", ref_held,
                   ex._show(RUN_CURRENT), 100. * ex.CURRENT_STEP, lo, hi))
        if held > ref_held + 1e-6 and MOTOR[0] is not None and held > MOTOR[0] + 1e-9:
            raise Exception("for CURRENT %s A the driver would hold %.3f A, above "
                            "the rated current of the motor %s (%.2f A); nothing "
                            "changed" % (ex._show(cur), held, MOTOR[1], MOTOR[0]))
    if (save or queue) and MODE == "autotune" and not at_off:
        raise Exception("[autotune_tmc extruder] would set the driver again at the "
                        "next start, so a saved tune would be lost; nothing changed")
    title = ex._title(values) + ("; TMC autotune off" if at_off else "")
    want = {SECTION: ex.options_for(values)}
    # a row that is waiting goes back completely first, as the real command does
    old = next((i for i in cfgsave.pending_load(data) if i.get("key") == "extruder"), None)
    if old:
        put_back(old)
        if not queue:
            cfgsave.pending_store(data, [i for i in cfgsave.pending_load(data)
                                         if i.get("key") != "extruder"])
    before = dict(NOW)
    NOW.update(values)
    if "current" in values:             # the driver holds its nearest step
        NOW["current"] = held_of(values["current"])
    rec = cfgsave.begin(data, "extruder", kv.get("REQ", ""), {}, save, title,
                        ["TMC autotune switched off for the extruder"]
                        if save and at_off else [])
    if queue:
        cfgsave.pending_add(data, {
            "key": "extruder", "kind": "extruder", "stepper": "extruder",
            "section": SECTION, "values": values, "before": before, "want": want,
            "autotune_off": at_off, "title": title})
    if not save:
        cfgsave.finish(data, rec, cfgsave.APPLIED, now=want, queued=queue)
        return
    cfgsave.finish(data, rec, cfgsave.SAVING, want=want)

    def restart():
        time.sleep(2.5)
        cfgsave.finish(data, cfgsave.load(data), cfgsave.SAVED, now=want)
    threading.Thread(target=restart, daemon=True).start()


def put_back(item):
    """Every setting back to what it was before the first Use…."""
    b = item.get("before") or {}
    for k in START:
        NOW[k] = b.get(k, START[k])


def _write(data, run_id, tests, meta_part, exp, command):
    d = os.path.join(data, "runs", run_id)
    meta = dict({"run_id": run_id, "version": "0.40.2", "created": time.time(),
                 "tests": ["drivers"] + tests, "done": ["drivers"] + tests,
                 "command": command, "warnings": [], "errors": [],
                 "finished": time.time()}, **meta_part)
    res = {"run_id": run_id, "analysis_version": "0.40.2", "experimental": exp,
           "errors": [], "summary": ex.summary_lines(exp)}
    for name, obj in (("meta.json", meta), ("results.json", res)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(runs.clean(obj), f)
    # the recordings are not needed by the page
    shutil.rmtree(os.path.join(d, runs.RAW), ignore_errors=True)
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    return exp


def make_runs(data, test_id, tune_id, quiet=False):
    """A finished vibration test and a finished driver tune in the data
    folder. Returns (experimental.extruder, experimental.exttune). quiet: a
    motor below the sensor's noise."""
    import test_extruder_tests as tx
    d = os.path.join(data, "runs", test_id)
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    meta, _ = tx.save_test_run(d, {1: 4., 2: 2.} if quiet else {1: 60., 2: 30.},
                               res_hz=None if quiet else 120., noise=tx.ADXL_NOISE)
    meta["extruder"]["driver"] = dict(START, section=SECTION,
                                      label=ex.state_label(START))
    meta["extruder"]["after"] = "the extruder motor was switched off again"
    t = _write(data, test_id, ["extruder"], meta,
               {"extruder": ex.analyze_test(d, meta)},
               "MOTIONCAL_TEST_EXTRUDER NO_FILAMENT=1 CONFIRM=1")["extruder"]
    d = os.path.join(data, "runs", tune_id)
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    ml = seckit_like(tx, d)
    if quiet:
        ml.amp = 12.
    meta = tx.new_meta()
    ex.run_tune(ml, tx.Gcmd(flows="6,14", hold=0.6, stages=",".join(ex.STAGES)),
                d, [0, 0, 0], meta)
    meta["exttune"]["flows_from"] = "FLOWS="
    u = _write(data, tune_id, ["exttune"], {"exttune": meta["exttune"]},
               {"exttune": ex.analyze_tune(d, meta)},
               "MOTIONCAL_TUNE_EXTRUDER NO_FILAMENT=1 STAGES=%s CONFIRM=1"
               % ",".join(ex.STAGES))["exttune"]
    return t, u


def seckit_like(tx, d):
    """The pretend printer of the unit tests with this mock's driver (0.85 A,
    SpreadCycle), shaking like the first real run did: StealthChop about a
    third quieter at the same current, the level falling steeply with the
    current, the other levers within the run-to-run spread."""
    ml = tx.ML(d)
    if MOTOR[0] is not None:
        named = MOTOR[1] if MODE == "autotune" else None
        ml.objects["motioncal_driver extruder"] = tx.Motor(
            named, None if named else MOTOR[0])
    ml.amp = 600.
    c0 = ml.driver.run_current

    def loud(f, cur):
        k = (cur / c0) ** 2.5
        if ex.mode_of(f) == "stealth":
            k *= 0.68
        if (f["hstrt"], f["hend"]) != (5, 0):
            k *= 1.02 + 0.01 * ((f["hstrt"] + f["hend"]) % 4)
        if f["toff"] != 3:
            k *= 1.05
        if f["tbl"] != 2:
            k *= 1.08
        if not f["intpol"]:
            k *= 1.03
        return k
    ml.loud = loud
    return ml


def make_old_run(data, run_id):
    """A driver tune as MotionCal 0.40.1 stored it: the experimental.exttune
    part of the results.json of the first real run, unchanged (one winner,
    each stage on top of the one before, currents down to 0.50 A)."""
    with open(os.path.join(HERE, "fixtures", "exttune_0401_seckit.json")) as f:
        old = json.load(f)
    d = os.path.join(data, "runs", run_id)
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    meta = {"run_id": run_id, "version": "0.40.1", "created": time.time(),
            "tests": ["drivers", "exttune"], "done": ["drivers", "exttune"],
            "command": "MOTIONCAL_TUNE_EXTRUDER NO_FILAMENT=1 CONFIRM=1",
            "warnings": [], "errors": [], "finished": time.time()}
    # the summary line as 0.40.1 stored it, with the old note about where the
    # tune had run: the page takes that note out before it shows the line
    res = {"run_id": run_id, "analysis_version": "0.40.1",
           "experimental": {"exttune": old}, "errors": [],
           "summary": ["Extruder driver tuning (%s): " % OLD_NOTE + old["headline"]]}
    for name, obj in (("meta.json", meta), ("results.json", res)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(obj, f)
    return old


def make_seckit_run(data, run_id, new=True):
    """The extruder vibration test of the first real run (a SecKit on
    2026-12-22, fixtures/exttest_0402_seckit.json; read its "note").

    new=False: exactly as MotionCal 0.40.2 stored it: no by_speed, quietest
    or resonance, the verdict that leads with the flow, and the old note
    about where the test had run in `label` and in the summary line.
    new=True: what MotionCal 0.40.3 makes of the same measured points. The
    fixture holds no recordings, so analyze_test cannot run on it; the three
    new fields, the headline and the verdict come from the functions
    analyze_test itself calls (exp_extruder.speed_view and worst_text), put
    together the way analyze_test does. Returns experimental.extruder."""
    with open(os.path.join(HERE, "fixtures", "exttest_0402_seckit.json")) as f:
        fx = json.load(f)
    res = json.loads(json.dumps(fx["result"]))
    summary, version = list(fx["summary"]), "0.40.2"
    if new:
        version = "0.40.3"
        res["label"] = ex.LABEL
        for c in res["chips"].values():
            view = ex.speed_view(c["points"], res["geo"], res["line"])
            c.update(view)
            if c.get("worst"):
                c["headline"], c["verdict"] = ex.worst_text(c["worst"][0], res["line"])
                if view["resonance"]:
                    c["verdict"] += " " + view["resonance"]["text"]
        res["headline"] = next(iter(res["chips"].values()))["headline"]
        summary = ex.summary_lines({"extruder": res})
    d = os.path.join(data, "runs", run_id)
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    meta = {"run_id": run_id, "version": version, "created": time.time(),
            "tests": ["drivers", "extruder"], "done": ["drivers", "extruder"],
            "command": fx["command"], "warnings": [], "errors": [],
            "finished": time.time(), "extruder": dict(fx["meta_extruder"],
                                                      label=res["label"])}
    out = {"run_id": run_id, "analysis_version": version,
           "experimental": {"extruder": res}, "errors": [], "summary": summary}
    for name, obj in (("meta.json", meta), ("results.json", out)):
        with open(os.path.join(d, name), "w") as f:
            json.dump(runs.clean(obj), f)
    return res
