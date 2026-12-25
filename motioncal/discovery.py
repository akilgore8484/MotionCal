"""Printer discovery and change detection.

Inside Klipper, MotionCal reads the merged config from the `configfile`
object's `settings` status (every include and the SAVE_CONFIG block already
applied). Outside Klipper (simulation, tests, offline review) the same merged
view is built by `load_config()`, which follows includes and applies the
SAVE_CONFIG block the way Klipper does: later values override earlier ones.
"""

import glob
import hashlib
import json
import os
import re

from . import drivers

SAVE_CONFIG_MARK = "#*# <---------------------- SAVE_CONFIG ---------------------->"
_SECTION_RE = re.compile(r"^\[([^\]]+)\]\s*$")
_OPTION_RE = re.compile(r"^([^:=\s][^:=]*?)\s*[:=]\s*(.*)$")

ACCEL_SECTIONS = ("adxl345", "lis2dw", "lis3dh", "mpu9250", "mpu6050",
                  "icm20948", "bmi160", "beacon", "cartographer")
# Objects that record through the same interface but are not accelerometers.
NOT_ACCEL = ("angle", "load_cell", "load_cell_probe", "probe_eddy_current",
             "ldc1612", "hx711", "hx717", "ads1220", "temperature_probe")
LEVELING_SECTIONS = ("quad_gantry_level", "z_tilt", "z_tilt_ng", "safe_z_home",
                     "bed_mesh")
FAN_PREFIXES = ("fan", "heater_fan", "controller_fan", "fan_generic",
                "temperature_fan")
HEATER_PREFIXES = ("extruder", "heater_bed", "heater_generic")
CONFLICT_SECTIONS = {"autotune_tmc": "driver", "phase_correction": "phase"}


class ConfigError(Exception):
    pass


# ---------------------------------------------------------------------------
# Reading the config outside Klipper
# ---------------------------------------------------------------------------

def _strip_comment(line):
    # Inline comments start with '#' or ';' preceded by whitespace.
    m = re.search(r"(^|\s)[#;]", line)
    return line[:m.start()].rstrip() if m else line.rstrip()


def _parse_lines(lines, base_dir, out, seen, depth, prov=None, fname=None):
    section = None
    last_key = None
    for lineno, raw in enumerate(lines, 1):
        if not raw.strip():
            last_key = None
            continue
        if raw[0] in " \t" and section is not None and last_key is not None:
            cont = _strip_comment(raw).strip()
            if cont:
                out[section][last_key] += "\n" + cont
            continue
        line = _strip_comment(raw).strip()
        if not line:
            continue
        m = _SECTION_RE.match(line)
        if m:
            name = " ".join(m.group(1).split()).lower()
            last_key = None
            if name.startswith("include "):
                pattern = name.split(None, 1)[1]
                _include(pattern, base_dir, out, seen, depth, prov)
                section = None
                continue
            section = name
            out.setdefault(section, {})
            continue
        m = _OPTION_RE.match(line)
        if m and section is not None:
            key = m.group(1).strip().lower()
            out[section][key] = m.group(2).strip()
            last_key = key
            if prov is not None:
                prov[(section, key)] = (fname, lineno)
        elif section is None:
            raise ConfigError("Option outside a section: %r" % line)


def _include(pattern, base_dir, out, seen, depth, prov=None):
    if depth > 20:
        raise ConfigError("Include depth exceeded at %s" % pattern)
    full = os.path.join(base_dir, os.path.expanduser(pattern))
    matches = sorted(glob.glob(full))
    if not matches and not glob.has_magic(full):
        raise ConfigError("Include file not found: %s" % full)
    for path in matches:
        _parse_file(path, out, seen, depth + 1, prov)


def _parse_file(path, out, seen, depth=0, prov=None):
    path = os.path.abspath(path)
    if path in seen:
        raise ConfigError("Recursive include of %s" % path)
    seen = seen | {path}
    with open(path) as f:
        text = f.read()
    body, _, _ = text.partition(SAVE_CONFIG_MARK)
    _parse_lines(body.splitlines(), os.path.dirname(path), out, seen, depth,
                 prov, path)
    return text


def load_config(path, provenance=False):
    """Return the merged config as {section: {option: str}} plus metadata.

    With provenance=True, metadata["provenance"] maps (section, option) to the
    (file, line) that set the final value; "SAVE_CONFIG" marks the autosave
    block.
    """
    out = {}
    prov = {} if provenance else None
    text = _parse_file(path, out, frozenset(), 0, prov)
    autosave = {}
    if SAVE_CONFIG_MARK in text:
        saved = text.split(SAVE_CONFIG_MARK, 1)[1].splitlines()
        lines = [l[4:] if l.startswith("#*# ") else l[3:] if l.startswith("#*#") else ""
                 for l in saved]
        # Skip the block's notice text before its first section.
        first = next((i for i, l in enumerate(lines) if l.strip().startswith("[")),
                     len(lines))
        lines = lines[first:]
        _parse_lines(lines, os.path.dirname(os.path.abspath(path)), autosave,
                     frozenset(), 0)
        for sec, opts in autosave.items():
            out.setdefault(sec, {}).update(opts)
            if prov is not None:
                for k in opts:
                    prov[(sec, k)] = ("SAVE_CONFIG", None)
    meta = {"autosave_sections": sorted(autosave)}
    if prov is not None:
        meta["provenance"] = prov
    return out, meta


# ---------------------------------------------------------------------------
# Typed getters (settings may be strings from a file or typed from Klipper)
# ---------------------------------------------------------------------------

def _get(sec, key, conv=str, default=None):
    if sec is None or key not in sec:
        return default
    val = sec[key]
    try:
        if conv is bool:
            if isinstance(val, bool):
                return val
            return str(val).strip().lower() in ("1", "true", "yes", "on")
        return conv(val)
    except (TypeError, ValueError):
        return default


def _gear_ratio(text):
    """gear_ratio "80:16, 3:1" as one number; 1.0 for what cannot be read
    (0.44.0, finding 30: a trailing comma, which Klipper accepts, stopped
    discovery). Empty parts are skipped as Klipper's own list reader does."""
    if not text:
        return 1.0
    ratio = 1.0
    try:
        for pair in str(text).split(","):
            if not pair.strip():
                continue
            a, b = pair.split(":")
            ratio *= float(a) / float(b)
    except (ValueError, ZeroDivisionError):
        return 1.0
    return ratio


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def discover(settings, live=None, coolstep=None):
    """Build a PrinterInfo dict from merged config settings.

    settings: {section: {option: value}} with lower-case keys.
    live: optional {stepper_name: {"chip": str, "registers": {...}}} read from
          the drivers at startup (inside Klipper only).
    coolstep: optional {stepper_name: {"state", "speed", "speed_to", "by"}}:
          what CoolStep is doing in the drivers now (see apply_coolstep).
    """
    s = {k.lower(): v for k, v in settings.items()}
    missing, warnings = [], []
    printer = s.get("printer")
    if printer is None:
        raise ConfigError("No [printer] section")
    kin = _get(printer, "kinematics", str, "unknown").lower()

    info = {
        "kinematics": kin,
        "limits": {
            "max_velocity": _get(printer, "max_velocity", float),
            "max_accel": _get(printer, "max_accel", float),
            "minimum_cruise_ratio": _get(printer, "minimum_cruise_ratio", float, 0.5),
            "square_corner_velocity": _get(printer, "square_corner_velocity", float, 5.0),
            "max_z_velocity": _get(printer, "max_z_velocity", float),
        },
        "axes": {},
        "steppers": {},
        "accelerometers": [],
        "input_shaper": None,
        "resonance_tester": None,
        "leveling": sorted(n for n in s if n.split()[0] in LEVELING_SECTIONS),
        "fans": sorted(n for n in s if n.split()[0] in FAN_PREFIXES),
        "heaters": sorted(n for n in s if n.split()[0] in HEATER_PREFIXES),
        "conflicts": [],
        "motors": {},
        "extruders": {},
        "extruders_not_covered": [],
        "extruder_motors": {},
        "missing": missing,
        "warnings": warnings,
    }
    for key in ("max_velocity", "max_accel"):
        if info["limits"][key] is None:
            missing.append("[printer] %s" % key)

    # Steppers and their drivers
    tmc_sections = {}
    for name in s:
        caps = drivers.caps_for(name)
        if caps and len(name.split()) == 2:
            tmc_sections[name.split()[1]] = (name, caps)

    for name in sorted(s):
        if not name.startswith("stepper_"):
            continue
        sec = s[name]
        rd = _get(sec, "rotation_distance", float)
        fs = _get(sec, "full_steps_per_rotation", int, 200)
        ms = _get(sec, "microsteps", int)
        gr = _gear_ratio(_get(sec, "gear_ratio", str))
        st = {
            "rotation_distance": rd,
            "full_steps_per_rotation": fs,
            "microsteps": ms,
            "gear_ratio": gr,
            "position_min": _get(sec, "position_min", float, 0.0),
            "position_max": _get(sec, "position_max", float),
            "electrical_period_mm": (4.0 * rd / (fs * gr)) if rd and fs else None,
            "driver": None,
        }
        if rd is None:
            missing.append("[%s] rotation_distance" % name)
        if name in tmc_sections:
            tname, caps = tmc_sections[name]
            tsec = s[tname]
            drv = {
                "section": tname,
                "type": caps.section,
                "caps": caps.as_dict(),
                "run_current": _get(tsec, "run_current", float),
                "hold_current": _get(tsec, "hold_current", float),
                "sense_resistor": _get(tsec, "sense_resistor", float),
                "rref": _get(tsec, "rref", float),
                "interpolate": _get(tsec, "interpolate", bool, True),
                "stealthchop_threshold": _get(tsec, "stealthchop_threshold", float, 0.0),
                "fields": {k: tsec[k] for k in sorted(tsec) if k.startswith("driver_")},
                # not part of fingerprint(): kept for apply_coolstep
                "coolstep_threshold": _get(tsec, "coolstep_threshold", float),
            }
            if drv["run_current"] is None:
                missing.append("[%s] run_current" % tname)
            # only for the motors MotionCal measures and corrects: Z motors
            # and extruders in stealthChop are normal and no concern here
            if drv["stealthchop_threshold"] and \
                    name.startswith(("stepper_x", "stepper_y")):
                warnings.append("%s: stealthChop is enabled (threshold %s); "
                                "spreadCycle is the baseline for X/Y."
                                % (name, drv["stealthchop_threshold"]))
            w = coolstep_warning(name, drv)
            if w:
                warnings.append(w)
            if caps.interpolate == "16_only" and ms not in (None, 16) \
                    and drv["interpolate"]:
                warnings.append("%s: %s interpolates only at 16 microsteps."
                                % (name, caps.section.upper()))
            if live and name in live:
                drv["live"] = live[name]
                chip = live[name].get("chip")
                if chip and chip.upper() not in caps.chips:
                    warnings.append("%s: driver reports %s but is configured as "
                                    "[%s]." % (name, chip, caps.section))
            st["driver"] = drv
        info["steppers"][name] = st

    info["extruders"], info["extruders_not_covered"] = _extruders(s, tmc_sections)

    for axis in ("x", "y", "z"):
        st = info["steppers"].get("stepper_" + axis)
        if st:
            info["axes"][axis] = {"min": st["position_min"], "max": st["position_max"]}
            if st["position_max"] is None:
                missing.append("[stepper_%s] position_max" % axis)

    # Accelerometers
    for name in sorted(s):
        parts = name.split()
        kind = parts[0]
        # [beacon model default], [cartographer scan_model x] etc. are
        # probe models, not accelerometers; only the bare section is
        if kind in ("beacon", "cartographer") and len(parts) > 1:
            continue
        if kind in ACCEL_SECTIONS and len(parts) <= 2:
            info["accelerometers"].append({
                "name": name, "type": kind,
                "axes_map": _get(s[name], "axes_map", str, "x,y,z"),
            })
    if not info["accelerometers"]:
        missing.append("accelerometer (no measurements possible)")

    if "input_shaper" in s:
        sec = s["input_shaper"]
        info["input_shaper"] = {
            k: _get(sec, k, float if "freq" in k or "damping" in k else str)
            for k in sorted(sec)
        }
    if "resonance_tester" in s:
        rt = s["resonance_tester"]
        info["resonance_tester"] = {
            "accel_chip": _get(rt, "accel_chip", str),
            "probe_points": _get(rt, "probe_points", str),
            # 0.44.0: the "What SHAPER_CALIBRATE would pick" row uses it
            "max_smoothing": _get(rt, "max_smoothing", float),
        }

    for name in s:
        kind = name.split()[0]
        if kind in CONFLICT_SECTIONS:
            info["conflicts"].append({"section": name, "blocks": CONFLICT_SECTIONS[kind]})
        if kind == "motioncal_driver" and len(name.split()) == 2:
            # an extruder's motor is kept apart (0.40.1): "motors" is part of
            # the fingerprint that calibration results depend on, and choosing
            # the extruder's motor must not make a phase correction stale
            key = "extruder_motors" if is_extruder_name(name.split()[1]) else "motors"
            info[key][name.split()[1]] = _get(s[name], "motor", str)

    for st_name in ("stepper_x", "stepper_y"):
        if st_name in info["steppers"] and st_name not in info["motors"]:
            missing.append("motor model for %s ([motioncal_driver %s] motor:)"
                           % (st_name, st_name))
    if coolstep:
        apply_coolstep(info, coolstep)
    return info


# ---------------------------------------------------------------------------
# CoolStep warning (0.40.3: follows the drivers where they can be read)
# ---------------------------------------------------------------------------

COOLSTEP_WHY = ("it varies the motor current with the load, which can make "
                "phase correction less accurate.")


def _mm_s(v):
    return "%.0f" % v if v >= 10. else "%.1f" % v


def coolstep_warning(name, drv, live=None):
    """The CoolStep warning for one stepper, or None.

    From printer.cfg alone, discovery only knows whether the driver section
    has a coolstep_threshold: that is the warning up to 0.40.2, kept word
    for word. But CoolStep can be switched on elsewhere (TMC autotune does
    it after Klipper has started) and a threshold alone does not make it
    act. So where the driver itself was read (`live`: state "off", "idle"
    or "active", worked out by drivercalc.coolstep_state from what the
    driver holds), that decides: a warning only while CoolStep is acting,
    with the motor speed it acts from and who set it. Any other state, or
    no `live`, leaves the printer.cfg answer."""
    state = (live or {}).get("state")
    if state in ("off", "idle"):
        return None
    if state == "active":
        v, top = live.get("speed"), live.get("speed_to")
        where = ""
        if v is not None:
            where = " above about %s mm/s of motor speed" % _mm_s(v)
            if top is not None:
                where += " (up to about %s mm/s)" % _mm_s(top)
        who = {"TMC autotune": ", set by TMC autotune",
               "printer.cfg": ", set in printer.cfg"}.get(live.get("by"), "")
        return "%s: CoolStep is acting%s%s; %s" % (name, where, who,
                                                   COOLSTEP_WHY)
    caps = (drv or {}).get("caps") or {}
    if caps.get("coolstep") and (drv or {}).get("coolstep_threshold"):
        return ("%s: CoolStep is enabled; it varies current with load, which "
                "can make phase correction less accurate." % name)
    return None


def apply_coolstep(info, live):
    """Make info["warnings"] follow what the drivers hold now.

    live: {stepper_name: {"state", "speed", "speed_to", "by"}}, as
    motioncal.phase.control.PhaseControl.coolstep_all() gives it. For every
    stepper named there the CoolStep warning is worked out again
    (coolstep_warning) and takes the place of the one in the list; steppers
    not named keep theirs. The warnings are not part of fingerprint(), so
    this never makes stored results look out of date."""
    warnings = info.get("warnings")
    if warnings is None or not live:
        return info
    for name in sorted(live):
        st = (info.get("steppers") or {}).get(name)
        if st is None or not isinstance(live[name], dict):
            continue
        head = "%s: CoolStep " % name
        keep = [w for w in warnings if not w.startswith(head)]
        w = coolstep_warning(name, st.get("driver"), live[name])
        if w:
            keep.append(w)
        if keep != warnings:
            warnings[:] = keep
    return info


# ---------------------------------------------------------------------------
# Extruders (0.40.1): shown on the Drivers tab only
# ---------------------------------------------------------------------------

def is_extruder_name(name):
    """True for the names Klipper gives extruder motors: extruder, extruder1,
    ... and the [extruder_stepper <name>] sections."""
    n = str(name).strip().lower()
    return bool(re.match(r"^extruder\d*$", n)) or n.split()[0] == "extruder_stepper"


def _extruders(s, tmc_sections):
    """({name: entry}, [{"name", "why"}]) for the extruder motors of a config.

    Kept out of info["steppers"] on purpose: everything that lists motion
    motors (phase correction, belts, input shaper, homing, the fingerprint
    that makes results stale) reads that dict, and none of it is about an
    extruder. An entry has the keys of a stepper entry; its distances are
    millimetres of FILAMENT, not of toolhead travel. Only the first extruder
    is covered; the rest are listed with the reason."""
    out, others = {}, []
    for name in sorted(s):
        parts = name.split()
        if parts[0] == "extruder_stepper":
            others.append({"name": name, "why": "an extra extruder motor"})
            continue
        if not re.match(r"^extruder\d*$", name):
            continue
        sec = s[name]
        if name != "extruder":
            others.append({"name": name, "why": "MotionCal shows the first "
                           "extruder only"})
            continue
        if not _get(sec, "step_pin", str):
            others.append({"name": name, "why": "it has no motor of its own in "
                           "the config (no step_pin)"})
            continue
        rd = _get(sec, "rotation_distance", float)
        fs = _get(sec, "full_steps_per_rotation", int, 200)
        ms = _get(sec, "microsteps", int)
        try:
            gr = _gear_ratio(_get(sec, "gear_ratio", str))
        except (ValueError, ZeroDivisionError):
            gr = 1.0
        fil = _get(sec, "filament_diameter", float)
        st = {
            "kind": "extruder",
            "rotation_distance": rd,
            "full_steps_per_rotation": fs,
            "microsteps": ms,
            "gear_ratio": gr,
            # mm of filament per motor revolution and per electrical period
            "mm_per_rev": (rd / gr) if rd and gr else None,
            "electrical_period_mm": (4.0 * rd / (fs * gr)) if rd and fs else None,
            "filament_diameter": fil,
            "nozzle_diameter": _get(sec, "nozzle_diameter", float),
            "max_extrude_only_velocity": _get(sec, "max_extrude_only_velocity", float),
            "max_extrude_only_accel": _get(sec, "max_extrude_only_accel", float),
            "driver": None,
        }
        if name in tmc_sections:
            tname, caps = tmc_sections[name]
            tsec = s[tname]
            st["driver"] = {
                "section": tname,
                "type": caps.section,
                "caps": caps.as_dict(),
                "run_current": _get(tsec, "run_current", float),
                "hold_current": _get(tsec, "hold_current", float),
                "sense_resistor": _get(tsec, "sense_resistor", float),
                "rref": _get(tsec, "rref", float),
                "interpolate": _get(tsec, "interpolate", bool, True),
                "stealthchop_threshold": _get(tsec, "stealthchop_threshold", float, 0.0),
                "fields": {k: tsec[k] for k in sorted(tsec) if k.startswith("driver_")},
            }
        out[name] = st
    return out, others


# ---------------------------------------------------------------------------
# Fingerprint and change detection
# ---------------------------------------------------------------------------

def _hash(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str)
                          .encode()).hexdigest()[:16]


def fingerprint(info):
    """Group-wise fingerprint of everything calibration results depend on."""
    mech = {
        "kinematics": info["kinematics"],
        "limits": info["limits"],
        "axes": info["axes"],
        "steppers": {n: {k: v for k, v in st.items() if k != "driver"}
                     for n, st in info["steppers"].items()},
    }
    drv = {}
    for n, st in info["steppers"].items():
        d = st.get("driver")
        if d:
            drv[n] = {k: d.get(k) for k in ("type", "run_current", "sense_resistor",
                                            "rref", "interpolate",
                                            "stealthchop_threshold", "fields")}
            drv[n]["microsteps"] = st["microsteps"]
            if "live" in d:
                drv[n]["live"] = d["live"]
    groups = {
        "mechanics": mech,
        "drivers": drv,
        "accelerometers": info["accelerometers"],
        "motors": info["motors"],
        "input_shaper": info["input_shaper"],
    }
    return {"groups": {k: _hash(v) for k, v in groups.items()}, "detail": groups}


# What each group's change makes stale (spec: "What a later change makes stale").
STALENESS = {
    "drivers": ["driver_baseline", "phase_correction", "input_shaper",
                "phase_verify", "vibrations"],
    "motors": ["driver_baseline", "phase_correction", "input_shaper",
               "phase_verify", "vibrations"],
    "mechanics": ["axes_map", "belts", "input_shaper", "phase_verify", "vibrations"],
    "accelerometers": ["axes_map", "belts", "input_shaper", "vibrations"],
    "input_shaper": ["phase_verify", "vibrations"],
}
ORDER = ["axes_map", "belts", "driver_baseline", "phase_correction",
         "input_shaper", "phase_verify", "vibrations"]


def _diff(a, b, path=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            out += _diff(a.get(k), b.get(k), "%s.%s" % (path, k) if path else k)
    elif a != b:
        out.append({"field": path, "old": a, "new": b})
    return out


def detect_changes(old_fp, new_fp):
    """Compare two fingerprints; return changed groups, field diffs, stale steps
    and whether phase correction must be switched off."""
    if old_fp is None:
        return {"first_run": True, "changed": [], "diffs": [], "stale": list(ORDER),
                "disable_phase_correction": False}
    changed = [g for g in new_fp["groups"]
               if old_fp["groups"].get(g) != new_fp["groups"][g]]
    diffs = []
    for g in changed:
        for d in _diff(old_fp["detail"].get(g), new_fp["detail"].get(g)):
            d["group"] = g
            diffs.append(d)
    stale = set()
    for g in changed:
        stale.update(STALENESS.get(g, []))
    return {
        "first_run": False,
        "changed": changed,
        "diffs": diffs,
        "stale": [s for s in ORDER if s in stale],
        "disable_phase_correction": bool({"drivers", "motors"} & set(changed)),
    }


def loaded_accelerometers(info, objects, settings=None):
    """0.44.0 (finding 29): the accelerometer list as Klipper really loaded
    it. An entry of the section-name list stays only when an object of that
    name records like an accelerometer (start_internal_client), under the
    name Klipper has it ([adxl345 Hotend], not "adxl345 hotend"); a bare
    [beacon] or [cartographer] without that interface leaves the list; loaded
    sensors the list does not know are added. Changes info in place and
    returns the final names."""
    if not info:
        return []
    usable = {}
    for name, obj in objects:
        parts = str(name).split()
        if (not parts or len(parts) > 2 or parts[0] in NOT_ACCEL
                or not hasattr(obj, "start_internal_client")):
            continue
        usable[str(name).lower()] = str(name)
    settings = {str(k).lower(): v for k, v in (settings or {}).items()}
    out, seen = [], set()
    for a in info.get("accelerometers", []):
        real = usable.get(str(a.get("name", "")).lower())
        if real is None or real in seen:
            continue
        out.append(dict(a, name=real))
        seen.add(real)
    for low, real in sorted(usable.items()):
        if real in seen:
            continue
        sec = settings.get(low) or {}
        out.append({"name": real, "type": real.split()[0],
                    "axes_map": str(sec.get("axes_map", "x,y,z"))})
        seen.add(real)
    info["accelerometers"] = out
    missing = [m for m in info.get("missing", []) if not m.startswith("accelerometer")]
    if not out:
        missing.append("accelerometer (no measurements possible)")
    info["missing"] = missing
    return [a["name"] for a in out]


def add_live_accelerometers(info, objects, settings=None):
    """Accelerometers Klipper has loaded that the section-name list above does
    not know (a new chip, a fork's own driver): anything that records the way
    Klipper's accelerometers do. objects: [(name, object)] from the printer.
    Changes info in place and returns the names added."""
    if not info:
        return []
    known = {a["name"] for a in info.get("accelerometers", [])}
    added = []
    for name, obj in objects:
        parts = str(name).split()
        if (name in known or not parts or len(parts) > 2
                or parts[0] in NOT_ACCEL
                or not hasattr(obj, "start_internal_client")):
            continue
        sec = (settings or {}).get(name) or {}
        info.setdefault("accelerometers", []).append({
            "name": name, "type": parts[0],
            "axes_map": str(sec.get("axes_map", "x,y,z"))})
        added.append(name)
    if added:
        info["missing"] = [m for m in info.get("missing", [])
                           if not m.startswith("accelerometer")]
    return added
