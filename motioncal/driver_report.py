"""The driver report and MotionCal's own driver settings.

report(): for each motor with a TMC driver, what the driver can and cannot
do, what it is set to now, where that breaks a rule of Trinamic's documents,
and what MotionCal would set instead (drivercalc.py does the arithmetic).
Reading it changes nothing.

cmd_set(): puts the proposed settings into the driver and onto MotionCal's
waiting list, through the same path as the measured driver tune
(MOTIONCAL_DRIVER_APPLY): checked against Klipper's record of what it last
sent to the driver, saved with SAVE_CONFIG
on request, TMC autotune switched off only when asked. MotionCal sets
nothing at Klipper's start by itself.

cmd_motor(): records which motor a driver runs, as a
[motioncal_driver <stepper>] section, also through the waiting list.

build() is pure (plain dicts in, plain dicts out); gather() and the cmd_*
functions are the only parts that touch Klipper.

pair_differences() (0.41.0, pure): on CoreXY the X and Y motors (and their
AWD partners) both drive both axes, so their drivers should be set alike.
Where they are not, the report carries one warning that lists what differs.
On any other kinematics a difference is normal and nothing is said.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging
import math
import time

from . import cfgsave, drivercalc, kinematics, motors

DEFAULT_VOLTAGE = 24.
KIND_MOTOR = "motor"
READ = ("toff", "hstrt", "hend", "tbl", "tpfd", "chm", "semin", "semax", "seup",
        "sedn", "seimin", "sgt", "sgthrs", "sg4_thrs", "pwm_freq", "pwm_ofs",
        "pwm_grad", "pwm_autoscale", "pwm_autograd", "en_pwm_mode",
        "en_spreadcycle", "tpwmthrs", "tcoolthrs", "thigh", "irun", "ihold",
        "mres", "intpol", "vhighfs", "vhighchm", "multistep_filt",
        "globalscaler", "slope_control", "cs") + drivercalc.NOT_SAVEABLE
PLAIN = {
    "toff": "off time of the chopper (slow decay)", "tbl": "blank time",
    "hstrt": "hysteresis start", "hend": "hysteresis end",
    "tpfd": "passive fast decay", "semin": "CoolStep (0 = off)",
    "seimin": "CoolStep's lowest current (0 = half, 1 = a quarter)",
    "semax": "CoolStep upper threshold", "seup": "CoolStep step up",
    "sedn": "CoolStep step down", "sgt": "StallGuard2 threshold",
    "sgthrs": "StallGuard4 threshold", "sg4_thrs": "StallGuard4 threshold",
    "pwm_freq": "StealthChop PWM frequency", "pwm_ofs": "StealthChop offset",
    "pwm_grad": "StealthChop gradient",
    "pwm_autoscale": "StealthChop automatic current scaling",
    "pwm_autograd": "StealthChop automatic gradient",
    "multistep_filt": "step pulse filter",
    "vhighfs": "full steps at high speed", "vhighchm": "chopper mode at high speed",
    "slope_control": "output slope",
}
SHOW = ("toff", "tbl", "hstrt", "hend", "tpfd", "semin", "seimin", "sgt",
        "sgthrs", "sg4_thrs", "pwm_freq", "pwm_ofs", "pwm_grad", "multistep_filt")

# -- the extruder (0.40.1). Its card is the same as a motion motor's, less
#    the rules that belong to a motion axis. Each line says what is left out
#    and why, and is shown on the card.
EXTRUDER_UNTESTED = drivercalc.UNTESTED     # "" from 0.40.3 on (the name stays)
EXTRUDER_NOT_APPLIED = (
    {"what": "Phase correction",
     "why": "MotionCal corrects the X and Y motors only, so nothing here is "
            "judged by what a phase correction table needs"},
    # 0.40.2: StealthChop while the motor turns gets a hint (drivercalc.
    # extruder_stealth_hint); what is left out is the demand for one mode
    {"what": "A required chopper mode",
     "why": "X and Y need SpreadCycle for phase correction; an extruder has "
            "no such need, and both modes are in use on extruders. The mode "
            "is shown and MotionCal's proposal never changes it. StealthChop "
            "while the motor turns gets a hint with what Klipper's "
            "documentation says about it, not a warning"},
    {"what": "Sensorless homing and stall detection",
     "why": "an extruder has no home position"},
    {"what": "CoolStep",
     "why": "no advice for or against it on an extruder; MotionCal's proposal "
            "never changes it"},
    {"what": "Speeds",
     "why": "an extruder moves filament, not the toolhead: every speed on "
            "this card is millimetres of filament per second, with the flow "
            "next to it"},
)
# capability rows that describe a motion axis
_EXTRUDER_NO_CAPS = ("Phase correction", "Stall detection for sensorless homing")


# ------------------------------------------------------------------ pure part
def custom_record(o):
    """A motor record from the SI values of a [motioncal_driver] section."""
    return {"name": "custom", "maker": "custom",
            "resistance": o.get("resistance"), "inductance": o.get("inductance"),
            "holding_torque": o.get("holding_torque"),
            "max_current": o.get("max_current"),
            "steps_per_rev": o.get("steps_per_revolution"),
            "source": None, "note": "typed in"}


def resolve_motor(o, lookup=None):
    """(record or None, problem or None) for a section's options."""
    lookup = lookup or motors.get
    name = (o or {}).get("motor")
    if not o or (not name and not o.get("resistance") and not o.get("inductance")):
        return None, None
    if name and str(name).strip().lower() != "custom":
        rec = lookup(str(name).strip())
        if rec is None:
            return None, ("%s is not in MotionCal's motor list" % name)
        return dict(rec), None
    return custom_record(o), None


def build(d):
    """The report for one motor.

    d: {"stepper", "section", "type", "fields", "options" (saveable driver
        fields), "run_current", "hold_current", "rotation_distance",
        "full_steps", "microsteps", "gear_ratio", "motor", "motor_problem",
        "motor_source", "voltage", "voltage_source", "temperature",
        "temperature_note", "autotune", "enable_pin", "coolstep", "hysteresis", "interface",
        "clock"}
    coolstep: keep an active CoolStep; hysteresis: also set hstrt/hend from
    the datasheet's formula, which exists for the TMC2660 only (both off
    unless the user asks; hysteresis is ignored on every other driver)."""
    dtype = d.get("type")
    fl = d.get("fields") or {}
    ext = drivercalc.is_extruder(d)
    found, skipped = drivercalc.findings(d)
    prop = drivercalc.propose(d, coolstep=bool(d.get("coolstep")),
                              hysteresis=bool(d.get("hysteresis")))
    caps = drivercalc.capabilities(dtype, d.get("options"))
    if ext:
        caps = [c for c in caps if c["what"] not in _EXTRUDER_NO_CAPS]
    cool, cool_why = drivercalc.coolstep_state(dtype, fl)
    cannot_save = [r["field"] for r in prop["rows"] if r["change"] and not r["saveable"]]
    extra = [f for f in drivercalc.NOT_SAVEABLE if fl.get(f)]
    now = [{"field": f, "value": fl[f], "what": PLAIN.get(f, "")}
           for f in SHOW if f in fl and fl[f] is not None]
    mode = chopper_mode(dtype, fl)
    counts = {k: sum(1 for f in found if f["level"] == k)
              for k in (drivercalc.WARN, drivercalc.NOTE, drivercalc.OK)}
    return {
        "stepper": d.get("stepper"), "section": d.get("section"), "type": dtype,
        "chips": drivercalc.CHIPS.get(dtype, (dtype or "").upper()),
        "kind": "extruder" if ext else "motion",
        # always "" from 0.40.3 on; the key stays for readers of the report
        "tested": drivercalc.tested_label(dtype),
        "tested_ok": (not ext) and dtype in ("tmc2240", "tmc5160"),
        "capabilities": caps,
        # what is deliberately not applied to an extruder, with the reason
        "not_applied": [dict(x) for x in EXTRUDER_NOT_APPLIED] if ext else [],
        "extruder": extruder_facts(d) if ext else None,
        "now": now, "mode": mode,
        "run_current": d.get("run_current"), "hold_current": d.get("hold_current"),
        "irun": fl.get("irun"),
        "speeds": drivercalc.speeds(d),
        "voltage": d.get("voltage"), "voltage_source": d.get("voltage_source"),
        "temperature": d.get("temperature"),
        # why a driver that has the sensor shows no value (0.40.1)
        "temperature_note": d.get("temperature_note"),
        "findings": found, "skipped": skipped, "counts": counts,
        "motor": d.get("motor"), "motor_problem": d.get("motor_problem"),
        "motor_source": d.get("motor_source"),
        "coolstep": bool(d.get("coolstep")),
        "coolstep_state": cool, "coolstep_why": cool_why,
        "hysteresis": bool(d.get("hysteresis")) and prop["hysteresis_formula"],
        # 0.40.1: the tick box exists only where the driver's own datasheet
        # has the formula (the TMC2660)
        "hysteresis_formula": prop["hysteresis_formula"],
        "autotune": bool(d.get("autotune")),
        "enable_pin": d.get("enable_pin", True),
        "gear_ratio": d.get("gear_ratio") or 1.,
        "proposal": {"rows": prop["rows"], "fields": prop["fields"],
                     "missing": prop["missing"], "notes": prop["notes"],
                     "hysteresis": prop["hysteresis"],
                     "cannot_save": cannot_save,
                     "set_by_others": extra},
    }


def chopper_mode(dtype, fl):
    """'StealthChop', 'SpreadCycle' or 'SpreadCycle, StealthChop at
    standstill'; None when the driver's mode fields could not be read."""
    if "en_spreadcycle" in fl or "en_pwm_mode" in fl:
        return ("StealthChop" if drivercalc.stealth_in_use(dtype, fl) else
                "SpreadCycle" + (", StealthChop at standstill"
                                 if drivercalc.stealth_enabled(fl) else ""))
    return None


# -- the two CoreXY motors against each other (0.41.0) -------------------------
PAIR_CURRENT_A = 0.01       # run currents closer than this count as the same
# chopper timing fields, in plain words
PAIR_TIMING = (("toff", "chopper off time (toff)"),
               ("tbl", "chopper blank time (tbl)"),
               ("hstrt", "hysteresis start (hstrt)"),
               ("hend", "hysteresis end (hend)"),
               ("tpfd", "passive fast decay (tpfd)"))
PAIR_WHY = ("On CoreXY both motors drive both axes: a move along X or Y "
            "turns the two together, and a diagonal move turns one alone. "
            "Motors that are driven differently pull and vibrate "
            "differently, so the two diagonals stop behaving alike, and a "
            "difference between the two belts in the belt test can come "
            "from the drivers instead of the belts. Unless this is "
            "intended, give these motors the same driver settings.")


PAIR_STEALTH = "where StealthChop is used (tpwmthrs)"
PAIR_CORE = ("type", "run_current", "microsteps", "interpolate", "mode")


def stealth_range(d):
    """Where a driver with StealthChop switched on uses it, in words: 'at
    every speed', 'at standstill only', 'below 52 mm/s'. The register
    (TPWMTHRS) holds a step time, not a speed: 0 is every speed, 1048575
    standstill only. Where the speed cannot be worked out the register
    value is named as what it is."""
    v = int((d.get("fields") or {})["tpwmthrs"])
    if v <= 0:
        return "at every speed"
    if v >= 0xfffff:
        return "at standstill only"
    try:
        row = [x for x in drivercalc.speeds(d) if x["field"] == "tpwmthrs"]
    except Exception:
        row = []
    if row and row[0].get("speed") is not None:
        return "below " + row[0]["text"]
    return "below a speed that could not be worked out (register value %d)" % v


def is_xy_motor(name):
    """stepper_x, stepper_y and their AWD partners (stepper_x1, ...)."""
    n = str(name or "")
    return n.startswith(("stepper_x", "stepper_y")) and (
        n[9:] == "" or n[9:].isdigit())


def _pair_facts(d):
    """What is compared, as [(key, what, value shown)]; a value None is
    left out of the comparison (the driver has no such field, or it could
    not be read)."""
    fl = d.get("fields") or {}
    dtype = d.get("type")
    run = d.get("run_current")
    # one Klipper driver type stands for several chips ("TMC2209, TMC2226"):
    # "or" here, so that a line naming two motors has one list, not two
    out = [("type", "driver type",
            (drivercalc.CHIPS.get(dtype, (dtype or "").upper())
             or "").replace(", ", " or ") or None),
           ("run_current", "run current",
            "%.2f A" % run if isinstance(run, (int, float)) else None),
           ("microsteps", "microsteps",
            str(int(d["microsteps"])) if d.get("microsteps") else None),
           ("interpolate", "interpolation to 256 microsteps",
            None if fl.get("intpol") is None else
            ("on" if fl["intpol"] else "off")),
           ("mode", "chopper mode", chopper_mode(dtype, fl))]
    # the speed limit of StealthChop only means something where it is on
    out.append(("tpwmthrs", PAIR_STEALTH,
                stealth_range(d) if drivercalc.stealth_enabled(fl)
                and fl.get("tpwmthrs") is not None else None))
    for f, what in PAIR_TIMING:
        out.append((f, what, None if fl.get(f) is None else str(int(fl[f]))))
    return out


def pair_differences(kin, gathered, unread=()):
    """The CoreXY motors' drivers against each other.

    kin: the [printer] kinematics; gathered: {stepper: what gather() gives}
    for the X/Y motors whose driver could be read; unread: X/Y motors
    without a readable TMC driver. Returns None when there is nothing to
    compare (not CoreXY, or fewer than two readable X/Y motors), else
    {"motors", "differences": [{"key", "what", "values": {stepper: text},
    "text"}], "level": "warn" or "ok", "title", "text", "why",
    "not_compared"}. Run currents within PAIR_CURRENT_A count as equal;
    a field that one of the drivers does not have is not compared (a
    different driver type is itself listed)."""
    if not kinematics.is_corexy(kin):
        return None
    names = sorted(n for n in gathered if is_xy_motor(n))
    if len(names) < 2:
        return None
    facts = {n: _pair_facts(gathered[n]) for n in names}
    diffs, compared, skipped = [], [], []
    for i, (key, what, _) in enumerate(facts[names[0]]):
        vals = {n: facts[n][i][2] for n in names}
        if any(v is None for v in vals.values()):
            # worth saying when some of the drivers have it and others do
            # not, or when one of the main facts could not be read at all
            if key in PAIR_CORE or any(v is not None for v in vals.values()):
                skipped.append({"key": key, "what": what})
            continue
        compared.append((key, what))
        if key == "run_current":
            amps = [float(gathered[n]["run_current"]) for n in names]
            same = max(amps) - min(amps) < PAIR_CURRENT_A
        elif key == "tpwmthrs":     # the register itself, not its wording
            same = len(set(int(gathered[n]["fields"]["tpwmthrs"])
                           for n in names)) == 1
        else:
            same = len(set(vals.values())) == 1
        if not same:
            diffs.append({"key": key, "what": what, "values": vals,
                          "text": "%s: %s" % (what, ", ".join(
                              "%s %s" % (n, vals[n]) for n in names))})
    who = " and ".join([", ".join(names[:-1]), names[-1]])
    out = {"motors": names, "differences": diffs,
           "not_compared": sorted(unread), "why": PAIR_WHY,
           "compared": [k for k, _ in compared], "skipped": skipped}
    left_out = (" Not compared, because not every one of these drivers has "
                "it or it could not be read: %s." % ", ".join(
                    x["what"] for x in skipped)) if skipped else ""
    if diffs:
        out.update(level=drivercalc.WARN,
                   title="The CoreXY motors' drivers are set differently",
                   text="%s differ in %s. %s" % (
                       who, "; ".join(x["text"] for x in diffs), PAIR_WHY))
    else:
        timing = [k for k, _ in compared if k in dict(PAIR_TIMING)]
        same = [w for k, w in compared if k not in dict(PAIR_TIMING)] + (
            ["chopper timing (%s)" % ", ".join(timing)] if timing else [])
        out.update(level=drivercalc.OK,
                   title="The CoreXY motors' drivers are set alike"
                         + (" as far as they could be compared" if skipped
                            else ""),
                   text="%s have the same %s.%s" % (
                       who, " and ".join([", ".join(same[:-1]), same[-1]])
                       if len(same) > 1 else "".join(same) or "settings",
                       left_out))
    return out


def pair_text(pair):
    """Lines for the console (nothing when the drivers are alike)."""
    if not pair or pair.get("level") != drivercalc.WARN:
        return []
    return ["[warn] %s. %s" % (pair["title"], pair["text"])]


def extruder_facts(d):
    """What the config says about how the extruder's motor feeds filament
    (arithmetic from rotation_distance, gear_ratio, full_steps_per_rotation
    and filament_diameter; nothing measured)."""
    rd, gr = d.get("rotation_distance"), d.get("gear_ratio") or 1.
    fs, ms = d.get("full_steps"), d.get("microsteps")
    fil = d.get("filament_diameter")
    per_rev = (rd / gr) if rd else None
    area = (math.pi * fil ** 2 / 4.) if fil else None
    return {
        "mm_per_rev": per_rev,
        "mm_per_full_step": (per_rev / fs) if per_rev and fs else None,
        "steps_per_mm": (fs * ms / per_rev) if per_rev and fs and ms else None,
        "filament_diameter": fil,
        "nozzle_diameter": d.get("nozzle_diameter"),
        "mm3_per_rev": (per_rev * area) if per_rev and area else None,
    }


def text(rep):
    """Lines for the console."""
    out = ["%s: %s (%s)" % (rep["stepper"], rep["type"], rep["chips"])]
    ex = rep.get("extruder")
    if ex:
        bits = []
        if ex.get("mm_per_rev"):
            bits.append("%.3g mm of filament per motor turn" % ex["mm_per_rev"])
        if ex.get("mm3_per_rev"):
            bits.append("%.3g mm³ per turn with %g mm filament"
                        % (ex["mm3_per_rev"], ex["filament_diameter"]))
        out.append("  extruder: %s; speeds below are filament speeds"
                   % (", ".join(bits) or "feed per turn not known"))
    out.append("  now: " + ", ".join("%s %s" % (n["field"], n["value"])
                                     for n in rep["now"]))
    if rep.get("mode"):
        run = rep["run_current"]
        out.append("  mode: %s; run current %s A" % (
            rep["mode"], ("%.2f" % run) if isinstance(run, float) else run))
    for s in rep["speeds"]:
        out.append("  %s: %s" % (s["what"], s["text"]))
    if rep.get("voltage_source") == "measured":
        out.append("  supply voltage %.1f V (measured by the driver)" % rep["voltage"])
    if rep.get("temperature") is not None:
        out.append("  driver temperature %.0f C" % rep["temperature"])
    elif rep.get("temperature_note"):
        out.append("  driver temperature: %s" % rep["temperature_note"])
    for c in rep["capabilities"]:
        if not c["yes"]:
            out.append("  cannot: %s (%s)" % (c["what"], c["why"]))
    for f in rep["findings"]:
        out.append("  [%s] %s. %s%s" % (f["level"], f["title"], f["text"],
                                        (" Source: %s." % f["source"])
                                        if f.get("source") else ""))
    for s in rep["skipped"]:
        out.append("  not checked: %s (%s)" % (s["what"], s["why"]))
    if rep.get("not_applied"):
        # one line on the console; the Drivers tab gives the reason for each
        out.append("  not applied to an extruder: %s (the Drivers tab says why)"
                   % "; ".join(x["what"] for x in rep["not_applied"]
                               if x["what"] != "Speeds"))
    ch = [r for r in rep["proposal"]["rows"] if r["change"]]
    if ch:
        out.append("  MotionCal would set: " + ", ".join(
            "%s %s -> %s" % (r["field"], r["now"], r["proposed"]) for r in ch))
    else:
        out.append("  MotionCal would change nothing here")
    for n in rep["proposal"]["notes"]:
        out.append("  note: " + n)
    return out


def set_title(name, tuned, at_off):
    return "%s: MotionCal driver settings (%s)%s" % (
        name, ", ".join("%s %d" % (f, tuned[f]) for f in tuned),
        "; TMC autotune off" if at_off else "")


def motor_options(args, lookup=None):
    """printer.cfg options for a [motioncal_driver] section from command
    arguments (upper-case keys, text values). Raises ValueError."""
    lookup = lookup or motors.get
    o = {}
    name = (args.get("MOTOR") or "").strip()
    custom = {k: args.get(k) for k in ("RESISTANCE", "INDUCTANCE", "HOLDING_TORQUE",
                                       "MAX_CURRENT", "STEPS")
              if args.get(k) not in (None, "")}
    if name and name.lower() != "custom":
        if custom:
            raise ValueError("give MOTOR=<a name from the list> or the custom "
                             "values, not both")
        rec = lookup(name)
        if rec is None:
            raise ValueError("%s is not in MotionCal's motor list" % name)
        o["motor"] = rec["name"]
    elif custom:
        o["motor"] = "custom"
        limits = {"RESISTANCE": ("resistance", 0.05, 100.),
                  "INDUCTANCE": ("inductance", 1e-5, 0.2),
                  "HOLDING_TORQUE": ("holding_torque", 0.005, 30.),
                  "MAX_CURRENT": ("max_current", 0.1, 20.)}
        for k, (opt, lo, hi) in limits.items():
            if k not in custom:
                continue
            try:
                v = float(custom[k])
            except ValueError:
                raise ValueError("%s=%s is not a number" % (k, custom[k]))
            if not lo <= v <= hi:
                raise ValueError(
                    "%s=%s is outside %g to %g (%s)" % (k, custom[k], lo, hi, {
                        "RESISTANCE": "ohm", "INDUCTANCE": "henry: 1.5 mH is 0.0015",
                        "HOLDING_TORQUE": "N*m: 45 N*cm is 0.45",
                        "MAX_CURRENT": "A"}[k]))
            o[opt] = v
        if "STEPS" in custom:
            try:
                st = int(float(custom["STEPS"]))
            except ValueError:
                raise ValueError("STEPS=%s is not a number" % custom["STEPS"])
            if st not in (200, 400):
                raise ValueError("STEPS must be 200 (1.8 degree motor) or 400 "
                                 "(0.9 degree)")
            o["steps_per_revolution"] = st
    elif name.lower() == "custom":
        raise ValueError("MOTOR=custom needs at least one of RESISTANCE, "
                         "INDUCTANCE, HOLDING_TORQUE, MAX_CURRENT")
    if args.get("VOLTAGE") not in (None, ""):
        try:
            v = float(args["VOLTAGE"])
        except ValueError:
            raise ValueError("VOLTAGE=%s is not a number" % args["VOLTAGE"])
        if not 5. <= v <= 60.:
            raise ValueError("VOLTAGE must be 5 to 60")
        o["voltage"] = v
    if args.get("COOLSTEP") not in (None, ""):
        o["coolstep"] = 1 if str(args["COOLSTEP"]).strip().lower() in (
            "1", "true", "yes", "on") else 0
    if not o:
        raise ValueError("give MOTOR=, the custom values, VOLTAGE= or COOLSTEP=")
    return o


def motor_title(name, o):
    bits = []
    if o.get("motor") == "custom":
        vals = []
        if "resistance" in o:
            vals.append("%g ohm" % o["resistance"])
        if "inductance" in o:
            vals.append("%g mH" % (o["inductance"] * 1000.))
        if "holding_torque" in o:
            vals.append("%g N*m" % o["holding_torque"])
        if "max_current" in o:
            vals.append("%g A" % o["max_current"])
        bits.append("custom motor (%s)" % ", ".join(vals))
    elif o.get("motor"):
        bits.append("motor %s" % o["motor"])
    if "voltage" in o:
        bits.append("%g V" % o["voltage"])
    if "coolstep" in o:
        bits.append("CoolStep %s" % ("kept" if o["coolstep"] else "off"))
    return "%s: %s" % (name, ", ".join(bits))


def motor_commit(cfg, item):
    """Hand a waiting motor choice to Klipper's SAVE_CONFIG. Returns the
    options, as the read-back after the restart expects them."""
    want = {}
    for opt, v in sorted((item.get("options") or {}).items()):
        cfg.set(item["section"], opt, str(v))
        want[opt] = v
    return want


# ------------------------------------------------------------------ Klipper part
def _pending_motor(ml, name):
    for i in cfgsave.pending_load(ml.data_dir):
        if i.get("kind") == KIND_MOTOR and i.get("stepper") == name:
            return i.get("options") or {}
    return None


def _section_options(ml, name):
    obj = ml.printer.lookup_object("motioncal_driver " + name, None)
    return dict(obj.get_status()) if obj is not None else {}


def _blocked(ml):
    """Why a driver register must not be read right now, or None.

    From the dashboard: whenever anything at all is going on (the web side's
    own busy check). From the console the report's own command holds the
    G-code mutex, so that check would always say busy and the console report
    never showed a supply voltage (0.40.0). There the read is allowed, as
    for Klipper's own DUMP_TMC, unless a print is active, a MotionCal test
    runs or the printer is still moving."""
    web = ml.web
    if not ml.__dict__.get("_drv_console"):
        return web._busy_reason()
    if getattr(web, "task", None) is not None:
        return "MotionCal is running: %s" % web.task
    stats = ml.printer.lookup_object("print_stats", None)
    try:
        if stats is not None and stats.get_status(ml.reactor.monotonic()).get(
                "state") in ("printing", "paused"):
            return "a print is active"
    except Exception:
        return "the print state could not be read"
    moving = getattr(web, "_moving", None)
    if moving is not None and moving():
        return "the printer is moving"
    return None


def _measured_voltage(ml, tmc, fields):
    """Supply voltage a TMC2240 measures, or None. One register read, kept
    for 30 s, and not asked for while anything is running."""
    cache = ml.__dict__.setdefault("_drv_volt", {})
    key = id(tmc)
    now = time.monotonic()
    if key in cache and now - cache[key][0] < 30.:
        return cache[key][1]
    if fields.lookup_register("adc_vsupply", None) is None:
        return None
    try:
        if _blocked(ml) is not None:
            return cache[key][1] if key in cache else None
        mcu_tmc = getattr(tmc, "mcu_tmc", None)
        raw = mcu_tmc.get_register("ADC_VSUPPLY_AIN")
        # Klipper's own conversion (tmc2240.py): 9.732 mV per count
        volt = fields.get_field("adc_vsupply", raw) * 0.009732
        volt = volt if 4. < volt < 70. else None
    except Exception:
        logging.exception("MotionCal: reading the supply voltage failed")
        volt = None
    cache[key] = (now, volt)
    return volt


def _measured_temperature(ml, tmc, fields, from_status, dtype):
    """(temperature in C or None, why not or None) for a driver.

    Klipper and Kalico only report a TMC2240's temperature while the motor
    is switched on: their periodic driver check (tmc.py, TMCErrorCheck)
    reads ADC_TEMP once a second, runs from stepper enable to stepper
    disable, and get_status() answers temperature None whenever it is not
    running. 0.40.0 took that answer as it came, so a printer whose motors
    were off (after a restart, after the idle timeout) showed no temperature
    at all, while the supply voltage, which MotionCal reads itself, was
    there. Since 0.40.1 the register is read here when the status has no
    value: one read, kept for 30 s, and not asked for while anything runs,
    exactly as for the supply voltage."""
    if from_status is not None:
        t = float(from_status)
        if not -50. < t < 200.:
            return None, "the driver gave a reading that cannot be right"
        return t, None
    if fields.lookup_register("adc_temp", None) is None:
        # only the TMC2240 has the sensor; a TMC2240 without the register
        # means this firmware's module does not offer it
        return None, ("not reported by this firmware"
                      if dtype == "tmc2240" else None)
    cache = ml.__dict__.setdefault("_drv_temp", {})
    key = id(tmc)
    now = time.monotonic()
    if key in cache and now - cache[key][0] < 30.:
        return cache[key][1], cache[key][2]
    try:
        if _blocked(ml) is not None:
            if key in cache:
                return cache[key][1], cache[key][2]
            return None, "not read while the printer is busy"
        mcu_tmc = getattr(tmc, "mcu_tmc", None)
        raw = mcu_tmc.get_register("ADC_TEMP")
        # Klipper's and Kalico's own conversion (tmc2240.py):
        # (adc - 2038) / 7.7
        temp = (fields.get_field("adc_temp", raw) - 2038.) / 7.7
        if -50. < temp < 200.:
            temp, why = round(temp, 1), None
        else:
            temp, why = None, "the driver gave a reading that cannot be right"
    except Exception:
        logging.exception("MotionCal: reading the driver temperature failed")
        temp, why = None, "the driver did not answer"
    cache[key] = (now, temp, why)
    return temp, why


def gather(ml, name):
    """Everything build() needs for one motor, read from Klipper. Raises
    ValueError when the motor has no TMC driver."""
    section, fields = ml._driver_of(name)
    st = stepper_info(ml, name)
    drv = st.get("driver") or {}
    tmc = ml.printer.lookup_object(section, None)
    settings = ml._settings_now().get(section.lower()) or {}
    fl = {}
    for f in READ:
        try:
            if fields.lookup_register(f, None) is not None:
                fl[f] = int(fields.get_field(f))
        except Exception:
            pass
    run, hold, temp = drv.get("run_current"), drv.get("hold_current"), None
    try:
        s = tmc.get_status(ml.reactor.monotonic())
        run = s.get("run_current") or run
        hold = s.get("hold_current") or hold
        temp = s.get("temperature")
    except Exception:
        pass
    pend = _pending_motor(ml, name)
    opts = _section_options(ml, name)
    source = "printer.cfg" if opts.get("motor") or opts.get("resistance") else None
    if pend:
        opts = dict(opts, **{k: v for k, v in pend.items()})
        if pend.get("motor") or pend.get("resistance"):
            source = "waiting to be saved"
    motor, problem = resolve_motor(opts)
    volt, vsrc = opts.get("voltage"), "printer.cfg"
    if not volt:
        volt, vsrc = DEFAULT_VOLTAGE, "assumed"
    measured = _measured_voltage(ml, tmc, fields) if tmc is not None else None
    if measured:
        volt, vsrc = measured, "measured"
    temp_why = None
    if tmc is not None:
        temp, temp_why = _measured_temperature(ml, tmc, fields, temp,
                                               drv.get("type"))
    cool = opts.get("coolstep")
    cool = cool if isinstance(cool, bool) else str(cool).lower() in ("true", "1")
    return {
        "stepper": name, "section": section, "type": drv.get("type"),
        "fields": fl,
        "options": sorted(cfgsave.driver_fields(settings).values()),
        "run_current": run, "hold_current": hold,
        "rotation_distance": st.get("rotation_distance"),
        "full_steps": st.get("full_steps_per_rotation"),
        "microsteps": st.get("microsteps"),
        "gear_ratio": st.get("gear_ratio") or 1.,
        "motor": motor, "motor_problem": problem,
        "motor_source": source if motor else None,
        "voltage": float(volt), "voltage_source": vsrc, "temperature": temp,
        "temperature_note": temp_why,
        "autotune": ("autotune_tmc " + name) in (ml._settings_now() or {}),
        "enable_pin": ml.has_enable_pin(name), "coolstep": cool,
        # an extruder's motor (0.40.1): distances are mm of filament
        "kind": st.get("kind") or "motion",
        "filament_diameter": st.get("filament_diameter"),
        "nozzle_diameter": st.get("nozzle_diameter"),
    }


def stepper_info(ml, name):
    """The discovery entry of a motion motor or of the extruder."""
    info = ml.info or {}
    st = (info.get("steppers") or {}).get(name)
    if st is None:
        st = (info.get("extruders") or {}).get(name)
    if st is None:
        raise ValueError("no stepper named %s" % name)
    return st


def _readable(ml, names):
    out = []
    for name in names:
        try:
            ml._driver_of(name)
            out.append(name)
        except ValueError:
            pass
    return out


def steppers(ml):
    """The motors the Drivers tab shows a card for: every motion motor with
    a TMC driver MotionCal can read, then the extruder if it has one."""
    info = ml.info or {}
    return (_readable(ml, sorted(info.get("steppers") or {}))
            + _readable(ml, sorted(info.get("extruders") or {})))


def not_covered(ml):
    """[{"name", "why"}]: extruder motors the Drivers tab has no card for."""
    info = ml.info or {}
    out = [dict(x) for x in info.get("extruders_not_covered") or []]
    have = set(_readable(ml, sorted(info.get("extruders") or {})))
    for name in sorted(info.get("extruders") or {}):
        if name not in have:
            out.append({"name": name, "why": "it has no TMC driver that "
                        "MotionCal can read"})
    return out


def report(ml, stepper=None, coolstep=None, hysteresis=False):
    """For the dashboard and the console: {"order", "motors", "list_size"}.
    coolstep: True/False overrides the sections' own coolstep choice;
    hysteresis: show the proposal with the formula's hysteresis in it."""
    if ml.info is None:
        raise ValueError("MotionCal has no printer information yet")
    names = steppers(ml)
    if stepper:
        if stepper not in names:
            raise ValueError("%s has no TMC driver MotionCal can read" % stepper)
        names = [stepper]
    out, got = {}, {}
    for n in names:
        try:
            d = gather(ml, n)
            got[n] = d
            if coolstep is not None:
                d["coolstep"] = bool(coolstep)
            d["hysteresis"] = bool(hysteresis)
            out[n] = build(d)
        except Exception as e:
            logging.exception("MotionCal: driver report for %s failed", n)
            out[n] = {"stepper": n, "error": str(e)}
    try:
        size = len(motors.names())
    except Exception:
        size = 0
    shown = steppers(ml)
    return {"order": names, "motors": out, "list_size": size,
            # CoreXY: the X and Y motors' drivers against each other (0.41.0)
            "pair": _pair(ml, got, stepper),
            "others": [n for n in sorted(((ml.info or {}).get("steppers") or {}))
                       if n not in shown],
            # extruder motors without a card, each with the reason (0.40.1)
            "not_covered": not_covered(ml)}


def _pair(ml, got, stepper=None):
    """pair_differences() for this printer, or None. Asked for one motor,
    the comparison is still made when that motor is an X/Y motor."""
    try:
        info = ml.info or {}
        if not kinematics.is_corexy(info.get("kinematics")):
            return None
        if stepper and not is_xy_motor(stepper):
            return None
        xy = [n for n in sorted(info.get("steppers") or {}) if is_xy_motor(n)]
        facts = {}
        for n in _readable(ml, xy):
            try:
                facts[n] = got[n] if n in got else gather(ml, n)
            except Exception:       # that motor's own card says what failed
                pass
        return pair_differences(info.get("kinematics"), facts,
                                [n for n in xy if n not in facts])
    except Exception:
        logging.exception("MotionCal: comparing the CoreXY drivers failed")
        return None


def cmd_report(ml, gcmd):
    ml._need_info(gcmd)
    ml.__dict__["_drv_console"] = True          # see _blocked()
    try:
        rep = report(ml, gcmd.get("STEPPER", None))
    except ValueError as e:
        raise gcmd.error("MotionCal: %s" % e)
    finally:
        ml.__dict__.pop("_drv_console", None)
    lines = []
    for n in rep["order"]:
        r = rep["motors"][n]
        lines += ["%s: %s" % (n, r["error"])] if r.get("error") else text(r)
    if not lines:
        lines = ["no motor with a TMC driver was found"]
    lines += pair_text(rep.get("pair"))
    if not gcmd.get("STEPPER", None):
        for x in rep.get("not_covered") or []:
            lines.append("%s: not covered (%s)" % (x["name"], x["why"]))
    gcmd.respond_info("\n".join(lines))


def cmd_set(ml, gcmd):
    """MOTIONCAL_DRIVER_SET: put MotionCal's proposed settings into the
    driver(s); QUEUE=1 keeps them for one common save, SAVE=1 saves now."""
    ml._apply_guard(gcmd)
    names = [n.strip() for n in gcmd.get("STEPPER", "").split(",") if n.strip()]
    save = bool(gcmd.get_int("SAVE", 0))
    queue = bool(gcmd.get_int("QUEUE", 0)) and not save
    at_off = bool(gcmd.get_int("AUTOTUNE_OFF", 0))
    cool = gcmd.get_int("COOLSTEP", None)
    hyst = bool(gcmd.get_int("HYSTERESIS", 0))
    if not gcmd.get_int("CONFIRM", 0):
        raise gcmd.error("MotionCal: this changes driver settings. Read "
                         "MOTIONCAL_DRIVER_REPORT first, then add CONFIRM=1")
    if at_off and not (save or queue):
        raise gcmd.error("MotionCal: AUTOTUNE_OFF=1 needs SAVE=1 or QUEUE=1 "
                         "(Klipper has to restart without autotune)")
    plans, tuned, off = {}, {}, []
    try:
        if not names:
            raise ValueError("give STEPPER=")
        for name in names:
            d = gather(ml, name)
            if not ml.has_enable_pin(name) and (d.get("fields") or {}).get(
                    "toff", 1) == 0:
                # 0.44.0 (K7): switched off (Klipper switches this driver with
                # toff), so its settings cannot be judged now
                off.append(name)
                continue
            if hyst and not drivercalc.hysteresis_formula(d.get("type")):
                raise ValueError(
                    "HYSTERESIS=1 is for TMC2660 drivers only: Trinamic gives "
                    "no hysteresis formula for the %s on %s. The %s, "
                    "Experimental) is the way to change the hysteresis"
                    % (drivercalc.CHIPS.get(d.get("type"), d.get("type")), name,
                       "extruder driver tune (MOTIONCAL_TUNE_EXTRUDER"
                       if drivercalc.is_extruder(d) else
                       "measured driver test (MOTIONCAL_TUNE_DRIVER"))
            prop = drivercalc.propose(
                d, coolstep=bool(d.get("coolstep")) if cool is None else bool(cool),
                hysteresis=hyst)
            t = {f: v for f, v in prop["fields"].items()
                 if f in d["options"] and f not in drivercalc.NOT_SAVEABLE}
            if not t:
                continue
            fl = d["fields"]
            cfgsave.check_chopper(t.get("toff", fl.get("toff")),
                                  t.get("hstrt", fl.get("hstrt")),
                                  t.get("hend", fl.get("hend")))
            # 0.44.1 (audit S2 S1/S2): Klipper's TMC2660 start-up limit and
            # toff 1 with a short blank time
            why = drivercalc.chopper_problem(
                d.get("type"), t.get("toff", fl.get("toff")),
                t.get("hstrt", fl.get("hstrt")), t.get("hend", fl.get("hend")),
                t.get("tbl", fl.get("tbl")), fl.get("chm"))
            if why:
                raise ValueError("%s: %s" % (name, why))
            tuned[name] = t
            plans[name] = ml._driver_precheck(name, t, save or queue, at_off)
            clash = ml._in_includes(ml._config_files(), d["section"],
                                    ["driver_" + f for f in t])
            if (save or queue) and clash:
                raise ValueError("%s set in an included file; SAVE_CONFIG cannot "
                                 "override that. Change it there by hand, or move "
                                 "it to printer.cfg" % ", ".join(clash))
    except ValueError as e:
        raise gcmd.error("MotionCal: %s; nothing changed" % e)
    for name in off:
        ml._msg(gcmd, "%s: its driver is switched off right now (toff reads 0; it "
                "has no enable pin of its own), so MotionCal cannot judge it and "
                "changed nothing there. Switch the motors on (home the printer) "
                "and try again" % name)
    if not tuned:
        rest = [n for n in names if n not in off]
        if rest:
            ml._msg(gcmd, "%s: already as MotionCal would set %s; nothing changed"
                    % (" and ".join(rest), "it" if len(rest) == 1 else "them"))
        return
    title = "; ".join(set_title(n, tuned[n], False) for n in tuned)
    notes = ["TMC autotune switched off for %s" % n for n in tuned if plans[n][2]]
    rec = cfgsave.begin(ml.data_dir, "driver", gcmd.get("REQ", ""), {},
                        save, title, notes if save else [])

    def fail(message):
        cfgsave.finish(ml.data_dir, rec, cfgsave.FAILED, (), message)
        ml._cfg_cache = None
        return gcmd.error("MotionCal: driver settings NOT %s. %s" % (
            "saved" if save else "changed", message))

    now, before = {}, {}
    try:
        for name in tuned:
            section, before[name], live = ml._driver_live(name, tuned[name],
                                                          save or queue)
            now[section] = {"driver_" + f: live.get(f) for f in tuned[name]}
    except ValueError as e:
        # 0.44.0: the motors set before the one that failed go back too
        put_back = getattr(ml, "_driver_put_back", None)
        for done, b in before.items():
            if put_back is not None:
                put_back(done, b, list(tuned[done]))
        raise fail("%s." % (str(e)[:1].upper() + str(e)[1:]))
    ml._msg(gcmd, "%s now (as Klipper last sent it to the driver)" % title)
    for name in tuned:
        if "toff" in tuned[name] and not ml.has_enable_pin(name):
            # (K7) toff is this driver's on/off switch: not written now
            ml._msg(gcmd, "%s: toff %d is saved only and applies after the "
                    "restart (Klipper switches this driver with toff, so it "
                    "is not changed while running)" % (name, tuned[name]["toff"]))
    if save or queue:
        items = cfgsave.pending_load(ml.data_dir)
        for name in tuned:
            key = "driver:" + name
            b = dict(before[name])
            # 0.44.0 (finding 26): pending_add merges this into a waiting item
            # of the same motor (both changes kept, the oldest "before" wins)
            cfgsave.pending_add(ml.data_dir, {
                "key": key, "kind": "driver", "stepper": name,
                "tuned": tuned[name], "autotune_off": plans[name][2],
                "before": b, "title": set_title(name, tuned[name], plans[name][2])})
            items = cfgsave.pending_load(ml.data_dir)
        ml._pending_cache = None
    cfgsave.finish(ml.data_dir, rec, cfgsave.APPLIED, now=now, queued=save or queue)
    ml._cfg_cache = None
    if save:
        ml.cmd_MOTIONCAL_SAVE_PENDING(gcmd)
        return
    ml._msg(gcmd, "in use now and waiting to be saved" if queue
            else "applied until the next restart (not saved)")


def cmd_motor(ml, gcmd):
    """MOTIONCAL_DRIVER_MOTOR: record a driver's motor (and supply voltage,
    CoolStep choice) in [motioncal_driver <stepper>] through the waiting
    list. Nothing in the driver changes."""
    ml._apply_guard(gcmd)
    name = gcmd.get("STEPPER", "").strip()
    save = bool(gcmd.get_int("SAVE", 0))
    args = {k: gcmd.get(k, None) for k in ("MOTOR", "RESISTANCE", "INDUCTANCE",
                                           "HOLDING_TORQUE", "MAX_CURRENT",
                                           "STEPS", "VOLTAGE", "COOLSTEP")}
    section = "motioncal_driver " + name
    try:
        if name not in steppers(ml):
            raise ValueError("%s has no TMC driver MotionCal can read" % (
                name or "STEPPER="))
        opts = motor_options(args)
        clash = ml._in_includes(ml._config_files(), section, list(opts))
        if clash:
            raise ValueError("%s set in an included file; SAVE_CONFIG cannot "
                             "override that. Change it there by hand, or move "
                             "the section to printer.cfg" % ", ".join(clash))
    except ValueError as e:
        raise gcmd.error("MotionCal: %s; nothing changed" % e)
    old = _pending_motor(ml, name) or {}
    if "motor" in opts:
        old = {k: v for k, v in old.items() if k in ("voltage", "coolstep")}
    merged = dict(old, **opts)
    title = motor_title(name, merged)
    rec = cfgsave.begin(ml.data_dir, "motor", gcmd.get("REQ", ""), {}, save, title)
    cfgsave.pending_add(ml.data_dir, {
        "key": "motor:" + name, "kind": KIND_MOTOR, "stepper": name,
        "section": section, "options": merged, "title": title})
    ml._pending_cache = None
    cfgsave.finish(ml.data_dir, rec, cfgsave.APPLIED,
                   now={section: merged}, queued=True)
    ml._cfg_cache = None
    ml._msg(gcmd, "%s: used by MotionCal now and waiting to be saved" % title)
    if save:
        ml.cmd_MOTIONCAL_SAVE_PENDING(gcmd)
