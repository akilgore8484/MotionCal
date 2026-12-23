"""Mock printer side of the Drivers tab (not shipped with the printer code's
logic: it feeds the real motioncal/driver_report.py and drivercalc.py with a
made-up printer, and keeps the same records as the real commands).

Motors of the mock printer:
  stepper_x, stepper_y  TMC2240, chopper values shared with the mock's DRIVER
                        table (the measured driver tune uses the same ones);
                        stepper_x has TMC Autotune unless MOCK_AUTOTUNE=0
  stepper_z             TMC2209 as the Voron 0.2 of 21 Dec 2026 was found:
                        toff 1 with tbl 1, semin 2 but in SpreadCycle (so
                        CoolStep cannot act); stepper_x has an active CoolStep
  stepper_z1            TMC2208: shows what a driver without StallGuard and
                        CoolStep looks like
  extruder              TMC2660: the one driver whose own datasheet prints a
                        hysteresis formula. Klipper has no clock frequency
                        for this chip, so like a real one it shows "needs
                        the driver's clock" until a test gives it one
                        (/mock/drv?clock2660=15000000)
  "stepper_z2" has no TMC driver ("others")

The driver temperature goes the way it goes on a real printer (0.40.1): the
firmware's status only has it while the motor is switched on, and after a
restart no motor is, so the report has to read the driver's ADC_TEMP register
itself (the real driver_report._measured_temperature does that here too).
0.40.0's mock handed over a temperature directly, which hid that the real
Drivers tab showed none. /mock/drv?enable=stepper_x|all|none switches motors
on and off; /mock/drv?busy=1|0 makes the printer busy.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import os
import threading
import time
import types

from motioncal import cfgsave, driver_report, drivercalc

BASE = {
    "stepper_x": {"type": "tmc2240", "run_current": 1.4, "hold_current": 0.5,
                  "rotation_distance": 32., "full_steps": 200, "microsteps": 16,
                  "gear_ratio": 1., "adc_temp": 2356, "measured": 24.3,
                  "fields": {"tbl": 2, "tpfd": 4, "semin": 2, "seimin": 1, "sgt": 1,
                             "pwm_freq": 0, "en_pwm_mode": 0, "tpwmthrs": 0xfffff,
                             "tcoolthrs": 1953, "thigh": 96, "irun": 31, "mres": 4,
                             "multistep_filt": 1, "faststandstill": 1}},
    "stepper_y": {"type": "tmc2240", "run_current": 1.4, "hold_current": 0.5,
                  "rotation_distance": 32., "full_steps": 200, "microsteps": 16,
                  "gear_ratio": 1., "adc_temp": 2347, "measured": 24.3,
                  "fields": {"tbl": 2, "tpfd": 4, "semin": 0, "seimin": 0, "sgt": 1,
                             "pwm_freq": 0, "en_pwm_mode": 0, "tpwmthrs": 0xfffff,
                             "tcoolthrs": 0, "thigh": 0, "irun": 31, "mres": 4,
                             "multistep_filt": 1}},
    "stepper_z": {"type": "tmc2209", "run_current": 0.7, "hold_current": None,
                  "rotation_distance": 40., "full_steps": 400, "microsteps": 32,
                  "gear_ratio": 1., "adc_temp": None, "measured": None,
                  "fields": {"toff": 1, "hstrt": 7, "hend": 7, "tbl": 1, "semin": 2,
                             "seimin": 1, "sgthrs": 0, "pwm_freq": 2,
                             "en_spreadcycle": 1, "tpwmthrs": 0xfffff,
                             "tcoolthrs": 500, "irun": 22, "mres": 3,
                             "multistep_filt": 1}},
    "stepper_z1": {"type": "tmc2208", "run_current": 0.8, "hold_current": None,
                   "rotation_distance": 8., "full_steps": 200, "microsteps": 16,
                   "gear_ratio": 80. / 16., "adc_temp": None, "measured": None,
                   "fields": {"toff": 3, "hstrt": 5, "hend": 0, "tbl": 2,
                              "pwm_freq": 1, "en_spreadcycle": 0, "tpwmthrs": 0,
                              "irun": 20, "mres": 4, "multistep_filt": 1}},
    "extruder": {"type": "tmc2660", "run_current": 1.0, "hold_current": None,
                 "rotation_distance": 22.6789511, "full_steps": 200, "microsteps": 16,
                 "gear_ratio": 50. / 17., "adc_temp": None, "measured": None,
                 "fields": {"toff": 4, "hstrt": 3, "hend": 3, "tbl": 2, "chm": 0,
                            "cs": 31, "semin": 0, "seimin": 0, "sgt": 0, "mres": 4}},
}
# 0.40.1: the real report marks the extruder's motor (kind "extruder": its
# distances are mm of filament) and lists the extruder motors it has no card
# for. MOCK_EXTRUDER picks what the mock's extruder is:
#   (unset)  the TMC2660 above
#   orbiter  a TMC2209 on a toolhead board as a small direct-drive extruder is
#            set up from its maker's sheet (0.85 A, SpreadCycle, toff 4, tbl 0,
#            hstrt 7, hend 6; rotation_distance 4.69 is this mock's own value),
#            plus a second extruder and an [extruder_stepper] without a card
#   stealth  the same in StealthChop, with a CoolStep threshold (to show that
#            neither is treated as a fault on an extruder)
#   none     an extruder without a TMC driver
# MOCK_EXT_AUTOTUNE=1 puts [autotune_tmc extruder] on it.
BASE["extruder"].update(kind="extruder", filament_diameter=1.75, nozzle_diameter=0.4)
EXTRUDER = os.environ.get("MOCK_EXTRUDER", "")
NOT_COVERED = []
if EXTRUDER in ("orbiter", "stealth"):
    BASE["extruder"] = {
        "type": "tmc2209", "run_current": 0.85, "hold_current": 0.1,
        "rotation_distance": 4.69, "full_steps": 200, "microsteps": 16,
        "gear_ratio": 1., "adc_temp": None, "measured": None,
        "kind": "extruder", "filament_diameter": 1.75, "nozzle_diameter": 0.4,
        "fields": {"toff": 4, "hstrt": 7, "hend": 6, "tbl": 0, "semin": 0,
                   "seimin": 0, "sgthrs": 0, "pwm_freq": 1, "pwm_autoscale": 1,
                   "en_spreadcycle": 1, "tpwmthrs": 0xfffff, "tcoolthrs": 0,
                   "irun": 25, "ihold": 2, "mres": 4, "intpol": 1,
                   "multistep_filt": 1}}
    if EXTRUDER == "stealth":
        BASE["extruder"]["fields"].update(en_spreadcycle=0, tpwmthrs=0, semin=5,
                                          tcoolthrs=4000)
    NOT_COVERED = [{"name": "extruder1", "why": "MotionCal shows the first extruder only"},
                   {"name": "extruder_stepper feeder", "why": "an extra extruder motor"}]
elif EXTRUDER == "none":
    del BASE["extruder"]
    NOT_COVERED = [{"name": "extruder", "why": "it has no TMC driver that MotionCal can read"}]
EXT_AUTOTUNE = os.environ.get("MOCK_EXT_AUTOTUNE") == "1" and "extruder" in BASE
OTHERS = ["stepper_z2"]
FIELDS = {n: dict(b["fields"]) for n, b in BASE.items()}
MOTOR_CFG = {}          # stepper -> options saved "in printer.cfg"
ENABLE_PIN = {}         # stepper -> False to act like a driver without one
ENABLED = set()         # motors switched on; none after a restart, as on a printer
BUSY = [None]           # a reason while "a print is active"
CLOCK_2660 = [None]     # Klipper has none for the TMC2660; a test may give one


class _Fields:
    """The two ADC fields of a TMC2240, as Klipper's FieldHelper answers."""
    def __init__(self, has_temp):
        self.has_temp = has_temp

    def lookup_register(self, field, default=None):
        return "ADC_TEMP" if field == "adc_temp" and self.has_temp else default

    def get_field(self, field, value=None, *a):
        return value & 0x1fff


_ML = types.SimpleNamespace(
    web=types.SimpleNamespace(_busy_reason=lambda: BUSY[0]))
_TMC = {}
READS = []              # register reads the report made: (stepper, register)


def _temperature(name):
    """(temperature, note) the way the real report gets it."""
    b = BASE[name]
    raw = b.get("adc_temp")
    if name not in _TMC:
        def get_register(reg, name=name):
            READS.append((name, reg))
            return BASE[name]["adc_temp"]
        _TMC[name] = types.SimpleNamespace(
            fields=_Fields(raw is not None),
            mcu_tmc=types.SimpleNamespace(get_register=get_register))
    # tmc.py, TMCErrorCheck.get_status: a value only while the periodic check
    # runs, which is from stepper enable to stepper disable
    status = (round((raw - 2038) / 7.7, 2)
              if raw is not None and name in ENABLED else None)
    return driver_report._measured_temperature(
        _ML, _TMC[name], _TMC[name].fields, status, b["type"])


KINEMATICS = ["corexy"]     # /mock/drv?kin=cartesian makes it another printer


def control(q):
    """/mock/drv?enable=NAME|all|none&busy=1|0&clock2660=HZ&kin=NAME
    &set=NAME:field=value,...&current=NAME:amps&microsteps=NAME:n"""
    if q.get("kin"):
        KINEMATICS[0] = q["kin"]
    for key, cast in (("current", float), ("microsteps", int)):
        if q.get(key):                  # current=stepper_y:1.2
            name, _, v = q[key].partition(":")
            BASE[name]["run_current" if key == "current" else key] = cast(v)
    if "enable" in q:
        v = q["enable"]
        ENABLED.clear()
        ENABLED.update(BASE if v == "all" else () if v in ("none", "") else [v])
    if "busy" in q:
        BUSY[0] = "a print is active" if q["busy"] == "1" else None
    if "clock2660" in q:
        CLOCK_2660[0] = float(q["clock2660"]) if q["clock2660"] else None
    if q.get("set"):                    # set=NAME:field=value,field=value
        name, _, vals = q["set"].partition(":")
        FIELDS[name].update({k: int(v) for k, v in
                             (x.split("=") for x in vals.split(",") if x)})
    if q.get("forget") == "1":          # as after 30 s: the kept readings are gone
        _ML.__dict__.pop("_drv_temp", None)
    return {"enabled": sorted(ENABLED), "busy": BUSY[0], "clock2660": CLOCK_2660[0],
            "reads": [list(r) for r in READS]}


def section(name):
    return "%s %s" % (BASE[name]["type"], name) if name in BASE else "tmc2240 " + name


def _fields(driver, name):
    fl = dict(FIELDS[name])
    if name in driver:                      # chopper values of the X/Y mock
        fl.update({f: driver[name][f] for f in cfgsave.CHOPPER if f in driver[name]})
    return fl


def _options(data_dir, name):
    o = dict(MOTOR_CFG.get(name) or {})
    src = "printer.cfg" if o.get("motor") or o.get("resistance") else None
    for i in cfgsave.pending_load(data_dir):
        if i.get("kind") == "motor" and i.get("stepper") == name:
            o.update(i.get("options") or {})
            if (i.get("options") or {}).get("motor") or (i.get("options") or {}).get("resistance"):
                src = "waiting to be saved"
    return o, src


def _seed(autotune):
    """[autotune_tmc extruder] of MOCK_EXT_AUTOTUNE, put into the mock
    server's own record once (a save with "switch off" clears it there)."""
    if EXT_AUTOTUNE and "extruder" not in autotune:
        autotune["extruder"] = True
    return autotune


def gather(driver, autotune, data_dir, name, coolstep=None):
    _seed(autotune)
    b = BASE[name]
    o, src = _options(data_dir, name)
    motor, problem = driver_report.resolve_motor(o)
    volt, vsrc = (o.get("voltage"), "printer.cfg") if o.get("voltage") else (24., "assumed")
    if b["measured"]:
        volt, vsrc = b["measured"], "measured"
    cool = bool(o.get("coolstep")) if coolstep is None else bool(coolstep)
    temp, temp_note = _temperature(name)
    return {"stepper": name, "section": section(name), "type": b["type"],
            "clock": CLOCK_2660[0] if b["type"] == "tmc2660" else None,
            "fields": _fields(driver, name),
            "options": list(drivercalc.KLIPPER_OPTIONS[b["type"]]),
            "run_current": b["run_current"], "hold_current": b["hold_current"],
            "rotation_distance": b["rotation_distance"], "full_steps": b["full_steps"],
            "microsteps": b["microsteps"], "gear_ratio": b["gear_ratio"],
            "motor": motor, "motor_problem": problem,
            "motor_source": src if motor else None,
            "voltage": float(volt), "voltage_source": vsrc,
            "temperature": temp, "temperature_note": temp_note,
            "autotune": bool(autotune.get(name)),
            "enable_pin": ENABLE_PIN.get(name, True), "coolstep": cool,
            "kind": b.get("kind") or "motion",
            "filament_diameter": b.get("filament_diameter"),
            "nozzle_diameter": b.get("nozzle_diameter")}


def report(driver, autotune, data_dir, stepper=None, coolstep=None, hysteresis=False):
    names = [n for n in sorted(BASE, key=lambda n: (not n.startswith("stepper_"), n))
             if not stepper or n == stepper]
    if stepper and not names:
        raise ValueError("%s has no TMC driver MotionCal can read" % stepper)
    from motioncal import motors
    # 0.41.0: the X and Y motors' drivers against each other, as the real
    # report() does (driver_report._pair)
    xy = [n for n in sorted(BASE) if driver_report.is_xy_motor(n)]
    pair = None
    if not stepper or driver_report.is_xy_motor(stepper):
        pair = driver_report.pair_differences(
            KINEMATICS[0], {n: gather(driver, autotune, data_dir, n, coolstep)
                            for n in xy})
    return {"order": names, "others": list(OTHERS), "pair": pair,
            "not_covered": [dict(x) for x in NOT_COVERED],
            "motors": {n: driver_report.build(dict(gather(driver, autotune, data_dir, n, coolstep),
                                                       hysteresis=bool(hysteresis)))
                       for n in names},
            "list_size": len(motors.names())}


def _set_fields(driver, name, vals):
    FIELDS[name].update(vals)
    if name in driver:
        driver[name].update({f: v for f, v in vals.items() if f in cfgsave.CHOPPER})


def put_back(driver, item):
    """MOTIONCAL_DISCARD_PENDING for a driver item."""
    _set_fields(driver, item["stepper"], {k: v for k, v in (item.get("before") or {}).items()
                                          if v is not None})


def saved(items):
    """MOTIONCAL_SAVE_PENDING: what the "restart" leaves in printer.cfg."""
    for i in items:
        if i.get("kind") == "motor":
            MOTOR_CFG.setdefault(i["stepper"], {}).update(i.get("options") or {})


def handle(script, driver, autotune, data_dir, applied, save_pending):
    """MOTIONCAL_DRIVER_SET / MOTIONCAL_DRIVER_MOTOR with the record keeping
    of the real commands. save_pending(req) runs the mock's own save."""
    applied.append(script)
    kv = {k: v.strip('"') for k, v in (x.split("=", 1) for x in script.split()[1:])}
    save = kv.get("SAVE") == "1"
    queue = kv.get("QUEUE") == "1" and not save
    req = kv.get("REQ", "")
    if script.startswith("MOTIONCAL_DRIVER_MOTOR"):
        name = kv.get("STEPPER", "")
        if name not in BASE:
            raise Exception("MotionCal: %s has no TMC driver MotionCal can read; nothing changed" % name)
        try:
            opts = driver_report.motor_options(kv)
        except ValueError as e:
            raise Exception("MotionCal: %s; nothing changed" % e)
        old = next((i.get("options") or {} for i in cfgsave.pending_load(data_dir)
                    if i.get("key") == "motor:" + name), {})
        if "motor" in opts:
            old = {k: v for k, v in old.items() if k in ("voltage", "coolstep")}
        merged = dict(old, **opts)
        title = driver_report.motor_title(name, merged)
        sec = "motioncal_driver " + name
        rec = cfgsave.begin(data_dir, "motor", req, {}, save, title)
        cfgsave.pending_add(data_dir, {"key": "motor:" + name, "kind": "motor", "stepper": name,
                                       "section": sec, "options": merged, "title": title})
        cfgsave.finish(data_dir, rec, cfgsave.APPLIED, now={sec: merged}, queued=True)
        if save:
            save_pending(req)
        return
    if kv.get("CONFIRM") != "1":
        raise Exception("MotionCal: this changes driver settings; add CONFIRM=1")
    names = [n for n in kv.get("STEPPER", "").split(",") if n]
    at_off = kv.get("AUTOTUNE_OFF") == "1"
    cool = kv.get("COOLSTEP")
    tuned = {}
    for n in names:
        if n not in BASE:
            raise Exception("MotionCal: no stepper named %s; nothing changed" % n)
        d = gather(driver, autotune, data_dir, n, None if cool is None else cool == "1")
        if kv.get("HYSTERESIS") == "1" and not drivercalc.hysteresis_formula(d["type"]):
            raise Exception("MotionCal: HYSTERESIS=1 is for TMC2660 drivers only: Trinamic "
                            "gives no hysteresis formula for the %s on %s. The measured "
                            "driver test (MOTIONCAL_TUNE_DRIVER, Experimental) is the way "
                            "to change the hysteresis; nothing changed"
                            % (drivercalc.CHIPS.get(d["type"], d["type"]), n))
        t = drivercalc.propose(d, coolstep=d["coolstep"],
                               hysteresis=kv.get("HYSTERESIS") == "1")["fields"]
        if t:
            tuned[n] = t
            if (save or queue) and autotune.get(n) and not at_off:
                raise Exception("MotionCal: [autotune_tmc %s] would set the driver again at the next "
                                "start; nothing changed" % n)
    if not tuned:
        return
    title = "; ".join(driver_report.set_title(n, tuned[n], False) for n in tuned)
    rec = cfgsave.begin(data_dir, "driver", req, {}, save, title)
    now = {}
    for n, t in tuned.items():
        before = {f: _fields(driver, n).get(f) for f in t}
        _set_fields(driver, n, t)
        now[section(n)] = {"driver_" + f: v for f, v in t.items()}
        if save or queue:
            items = cfgsave.pending_load(data_dir)
            old = [i for i in items if i.get("key") == "driver:" + n]
            if old:
                before.update({k: v for k, v in (old[0].get("before") or {}).items() if v is not None})
                cfgsave.pending_store(data_dir, [i for i in items if i.get("key") != "driver:" + n])
            off = bool(at_off and autotune.get(n))
            cfgsave.pending_add(data_dir, {
                "key": "driver:" + n, "kind": "driver", "stepper": n, "tuned": t,
                "autotune_off": off, "before": before,
                "title": driver_report.set_title(n, t, off)})
    cfgsave.finish(data_dir, rec, cfgsave.APPLIED, now=now, queued=save or queue)
    if save:
        save_pending(req)
