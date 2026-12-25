"""Shaper comparison tower: everything around the print generator (0.40.1).

First printed on a real printer on 2026-12-22 (a CoreXY on Kalico, twice):
the setup, the file, the four shaper switches incl. Kalico's smoothers and
the way back all worked. Everything else was checked against Klipper's and
Kalico's source and in their batch mode (real code, simulated controller).

After an input shaper run the dashboard lets the user tick up to three
candidates per axis and writes ONE print: the standard ringing tower from
Klipper's documentation, in vase mode with a brim, whose bands each use a
different pair of shapers. The print itself is made by motioncal.tower.build
(another module). This module is everything around it:

* what the setup dialog needs from the printer's config (klipper_info);
* start and end of the print: the user's own PRINT_START / PRINT_END macros
  with the parameters they read, or a plain fallback (propose_*);
* the checks on what the user typed (check_request);
* the band plan and the lines that switch the shaper (band_plan, shaper_line);
* writing the file into the printer's G-code folder (write_file) and keeping
  the plan for the result card (plan_*);
* MOTIONCAL_TOWER_BEGIN / MOTIONCAL_TOWER_END, written into the file: they
  remember the shaper, pressure advance and velocity limits in force, set
  what the test needs, and put everything back at the end, on cancel and on
  error (Guard).

Who runs what: klipper_info and Guard run inside Klipper (light, no file
work beyond one small state file). The slicing and the file writing run in
the MotionCal service (service_handle), never on Klipper's main loop. The
top part of this file is plain Python with no Klipper imports.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import hashlib
import json
import logging
import math
import os
import re
import sys
import threading
import time
from urllib.parse import urlparse

from . import __version__

FILE_NAME = "MotionCal_shaper_tower.gcode"
OBJECT_NAME = "MotionCal_shaper_tower"
SETTINGS_FILE = "tower_settings.json"   # confirmed start/end lines, model location
PLAN_FILE = "tower_plan.json"           # the last file written, for the result card
STATE_FILE = "tower_state.json"         # written by the Klipper part: began / ended
MODEL_FILE = os.path.join("docs", "prints", "ringing_tower.stl")

# Agreed with the owner on 2026-12-22: nozzle / bed temperature; the fan values
# are MotionCal's suggested defaults and can be changed in the dialog.
PRESETS = (
    {"id": "pla", "name": "PLA", "nozzle": 220, "bed": 60, "fan": 100},
    {"id": "petg", "name": "PETG", "nozzle": 250, "bed": 70, "fan": 50},
    {"id": "abs", "name": "ASA / ABS", "nozzle": 265, "bed": 100, "fan": 30},
)
REF_HEIGHT = 6.0            # mm, band with the shaper off (agreed)
MODEL_HEIGHT = 60.0         # mm, the ringing tower
MODEL_XY = 120.0            # mm
DEFAULTS = {"speed": 100.0,          # Klipper's guide: 80-100 mm/s outer walls
            "layer_height": 0.2, "line_ratio": 1.125, "brim": 5.0,
            "first_speed": 30.0, "travel_speed": 150.0}
# While the start lines run (0.42.2): a start macro's own moves can ask for
# the printer's full speed (a purge macro that reads max_velocity did, over
# most of the bed). Not more than this until the test begins, and again while
# the end lines run. "About 200 and 3000" to the user; whole odd numbers here:
# a start line that asks for exactly 200 or 3000 is told apart from this, and
# a macro that stores the limits rounded puts back what was held.
START_VELOCITY, START_ACCEL = 199.0, 2999.0
MAX_BANDS = 3
ROMAN = ("", "I", "II", "III")
MAX_LINES = 30
MAX_LINE = 200
# Klipper's default when a config gives no damping ratio (shaper_defs.py)
DEFAULT_DAMPING = 0.1
CHAMBER_CEILING = 100.0     # only when the config names no chamber limit
# 0.44.1 (audit S3 C2): a target at max_temp makes Klipper shut down as soon
# as the reading passes it (heaters.py: the sensor's min/max check), which
# ordinary overshoot does. Targets are held this many degrees below it.
TEMP_MARGIN = 5.0
# 0.44.1 (audit S3 C5): the nozzle and filament diameter must be the ones in
# [extruder]; a typed value that differs by more than this is refused
NOZZLE_SAME, FILAMENT_SAME = 0.005, 0.01


def temp_tops(lim):
    """The highest nozzle, bed and chamber temperature MotionCal writes:
    max_temp less TEMP_MARGIN (None where the config gives no max_temp; the
    chamber falls back to CHAMBER_CEILING). For the page's presets too."""
    lim = lim or {}

    def top(v):
        return None if v is None else float(v) - TEMP_MARGIN
    cmax = lim.get("chamber_max")
    return {"nozzle_top": top(lim.get("nozzle_max")),
            "bed_top": top(lim.get("bed_max")),
            "chamber_top": top(cmax) if cmax is not None else CHAMBER_CEILING,
            "temp_margin": TEMP_MARGIN}

MARK_PURGE = "; MOTIONCAL_PURGE_LINE_HERE"
MARK_DEFINE = "; MOTIONCAL_OBJECT_DEFINE_HERE"
MARK_OBJECT = "; MOTIONCAL_OBJECT_HERE"

START_NAMES = ("PRINT_START", "START_PRINT")
END_NAMES = ("PRINT_END", "END_PRINT")
# parameter names print-start macros commonly read, by what they mean
ROLES = (
    ("bed", ("BED", "BED_TEMP", "BED_TEMPERATURE", "BEDTEMP", "TEMP_BED",
             "T_BED", "TBED", "HEATER_BED", "BED_TARGET")),
    ("nozzle", ("EXTRUDER", "EXTRUDER_TEMP", "EXTRUDER_TEMPERATURE",
                "EXTRUDERTEMP", "HOTEND", "HOTEND_TEMP", "HOTEND_TEMPERATURE",
                "HOTENDTEMP", "NOZZLE", "NOZZLE_TEMP", "NOZZLE_TEMPERATURE",
                "TOOL_TEMP", "TEMP_EXTRUDER", "T_EXTRUDER", "TEXTRUDER",
                "EXTRUDER_TARGET", "TOOL_TARGET")),
    ("chamber", ("CHAMBER", "CHAMBER_TEMP", "CHAMBER_TEMPERATURE",
                 "CHAMBERTEMP", "TEMP_CHAMBER", "T_CHAMBER", "CHAMBER_TARGET")),
)
_PARAM = re.compile(
    r"params\s*\.\s*get\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"
    r"|params\s*\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]"
    r"|params\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)")
_DICT_METHODS = {"get", "items", "keys", "values", "update", "pop", "copy",
                 "setdefault", "clear", "popitem", "fromkeys"}
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_BLOCK_COMMENT = re.compile(r"\{#.*?#\}", re.S)
# G-code that sets a temperature, as it stands in a macro's text
_HEAT_CMD = re.compile(
    r"(?:^|[\s}])(M104|M109|M140|M190|SET_HEATER_TEMPERATURE|TEMPERATURE_WAIT)\b", re.I)
# a name that is none of ROLES but may still be a temperature
_TEMP_LIKE = re.compile(r"TEMP|BED|EXTRUDER|HOTEND|NOZZLE|CHAMBER|TOOL|HEAT|TARGET")
_TEMP_SHORT = {"T", "E", "B", "S", "H"}
ROLE_WORDS = {"bed": "a bed temperature", "nozzle": "a nozzle temperature",
              "chamber": "a chamber temperature"}
# what is left in a line after {nozzle}, {bed}, {chamber} are filled in
_LEFT = re.compile(r"[{}]|\[[A-Za-z_][A-Za-z0-9_ ]*\]")
# the range MOTIONCAL_SHAPER_APPLY takes for a damping ratio
SAVE_DAMPING = (0.01, 0.3)


_MAKING = threading.Lock()         # one tower file at a time


class Refused(ValueError):
    """A plain-words reason the tower cannot be made as asked. ValueError,
    so the service answers it as a request that needs changing."""


# =========================================================== macros
def strip_comments(gcode):
    """A macro's text without its comments: {# ... #}, and what follows a
    # or a ; on a line. A name that only stands in a comment is not read
    by the macro and must not get into the proposed call."""
    out = []
    for line in _BLOCK_COMMENT.sub("", gcode or "").splitlines():
        cut = len(line)
        for ch in "#;":
            i = line.find(ch)
            if i >= 0:
                cut = min(cut, i)
        out.append(line[:cut])
    return "\n".join(out)


def macro_params(gcode):
    """Names a macro reads from its call, in the order they first appear
    (comments left out)."""
    out, seen = [], set()
    for m in _PARAM.finditer(strip_comments(gcode)):
        name = m.group(1) or m.group(2)
        if name is None:
            name = m.group(3)
            if name.lower() in _DICT_METHODS:
                continue
        name = name.upper()
        if name not in seen:
            seen.add(name)
            out.append(name)
    return out


def macros(config):
    """{NAME: gcode text} of every [gcode_macro NAME] in the raw config."""
    out = {}
    for sec, opts in (config or {}).items():
        parts = str(sec).split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "gcode_macro":
            text = opts.get("gcode", "") if isinstance(opts, dict) else ""
            out[parts[1].strip().upper()] = text or ""
    return out


def macros_digest(all_macros):
    """One value for the text of every macro: the start macro usually calls
    others, so a change in any of them asks for the confirmation again."""
    h = hashlib.sha256()
    for name in sorted(all_macros or {}):
        h.update(name.encode("utf-8", "replace") + b"\0"
                 + (all_macros[name] or "").encode("utf-8", "replace") + b"\0")
    return h.hexdigest()[:12]


def describe_macro(name, gcode, digest=""):
    """What a macro takes from its call. roles: for each of bed / nozzle /
    chamber EVERY name of that kind the macro reads (a macro may read two,
    one of them for something else); like: names that look like a
    temperature without being a name MotionCal knows; other: the rest;
    heats: the temperature commands in the macro's own text."""
    text = strip_comments(gcode)
    params = macro_params(gcode)
    roles, other, like = {}, [], []
    for p in params:
        for role, names in ROLES:
            if p in names:
                roles.setdefault(role, []).append(p)
                break
        else:
            (like if (_TEMP_LIKE.search(p) or p in _TEMP_SHORT) else other).append(p)
    heats = []
    for m in _HEAT_CMD.finditer(text):
        cmd = m.group(1).upper()
        if cmd not in heats:
            heats.append(cmd)
    return {"name": name, "params": params, "roles": roles, "other": other,
            "like": like, "heats": heats,
            "rawparams": "rawparams" in text.lower(),
            "hash": hashlib.sha256(((gcode or "") + "\0" + digest).encode(
                "utf-8", "replace")).hexdigest()[:12]}


def find_macro(all_macros, names, asked=None):
    """The macro to use: the one the user named, else the first of `names`
    the config has. Returns (description or None, note)."""
    digest = macros_digest(all_macros)
    if asked:
        key = str(asked).strip().upper()
        if not _NAME.match(key):
            return None, "%r is not a macro name" % (asked,)
        if key in all_macros:
            return describe_macro(key, all_macros[key], digest), ""
        return None, "the config has no [gcode_macro %s]" % key
    for key in names:
        if key in all_macros:
            return describe_macro(key, all_macros[key], digest), ""
    return None, ""


def start_lift(z_max):
    """Millimetres the plain start lifts the nozzle after homing, so that it
    does not sit on the bed through the heat-up."""
    lift = 10.0
    if z_max:
        lift = min(lift, float(z_max))
    return lift


def propose_start(macro, has_bed, z_max=None):
    """Template lines for the start of the print, and notes for the user.
    {nozzle}, {bed}, {chamber} stand for the temperatures chosen in the
    dialog; {purge_line} for MotionCal's own purge line.

    Nothing is chosen silently: when a macro reads two names of one kind,
    both go into the line and a note says so; a name that looks like a
    temperature but is none MotionCal knows is named; and a macro that
    heats by itself without taking the temperature from its call is
    pointed out."""
    notes = []
    if macro is None:
        lines = (["M140 S{bed}"] if has_bed else []) + [
            "G28", "G90", "G1 Z%s F600" % _g(start_lift(z_max))]
        if has_bed:
            lines.append("M190 S{bed}")
        lines += ["M109 S{nozzle}", "{purge_line}"]
        notes.append("No PRINT_START or START_PRINT macro was found, so this "
                     "is a plain start: home, lift the nozzle, heat, wait, "
                     "purge line. It does not level a gantry or load a bed "
                     "mesh; add the lines your printer needs.")
        return lines, notes
    r, name = macro["roles"], macro["name"]
    lines, call = [], [name]
    if has_bed and "bed" not in r:
        lines.append("M140 S{bed}")
    if "nozzle" not in r:
        lines.append("M104 S{nozzle}")
    if has_bed and "bed" not in r:
        lines.append("M190 S{bed}")
    if "nozzle" not in r:
        lines.append("M109 S{nozzle}")
    for role in ("bed", "nozzle", "chamber"):
        if role == "bed" and not has_bed:
            continue
        for pname in r.get(role, ()):
            call.append("%s={%s}" % (pname, role))
    lines.append(" ".join(call))
    for role in ("bed", "nozzle", "chamber"):
        many = r.get(role, ())
        if len(many) > 1 and not (role == "bed" and not has_bed):
            notes.append("%s reads more than one name that looks like %s: %s. "
                         "All of them are in the line with the same value. "
                         "One may mean something else in your macro (a probing, "
                         "standby or soak temperature): delete it from the line "
                         "or give it its own number." % (
                             name, ROLE_WORDS[role], ", ".join(many)))
    if "NOZZLE" in r.get("nozzle", ()):
        notes.append("NOZZLE is taken to be the nozzle temperature. In some "
                     "macros it is the nozzle diameter: check, and take it out "
                     "of the line if so.")
    missing = [ROLE_WORDS[x] for x, miss in (
        ("nozzle", "nozzle" not in r), ("bed", has_bed and "bed" not in r)) if miss]
    if missing:
        notes.append("%s does not read %s from its call under a name "
                     "MotionCal knows, so the heating lines come before it."
                     % (name, " or ".join(missing)))
        heats = macro.get("heats") or []
        own = [c for c in heats if c in ("SET_HEATER_TEMPERATURE", "TEMPERATURE_WAIT")
               or ("nozzle" not in r and c in ("M104", "M109"))
               or (has_bed and "bed" not in r and c in ("M140", "M190"))]
        if own:
            notes.append("%s sets temperatures itself (it contains %s). Unless "
                         "its names are added to the line, the macro will heat "
                         "to its OWN values after MotionCal's heating lines, "
                         "whatever is chosen above." % (name, ", ".join(own)))
    if macro.get("like"):
        notes.append("%s also reads %s, which may be temperatures under names "
                     "MotionCal does not know. If one is, put it into the line "
                     "yourself, for example %s={nozzle}." % (
                         name, ", ".join(macro["like"]), macro["like"][0]))
    if macro["other"]:
        notes.append("%s also reads %s. MotionCal leaves that at the macro's "
                     "own defaults; add it to the line if your slicer sends "
                     "it." % (name, ", ".join(macro["other"])))
    if macro["rawparams"]:
        notes.append("%s passes its call on to another macro (rawparams), so "
                     "MotionCal cannot see every name it takes: compare the "
                     "line with your slicer's." % name)
    return lines, notes


def propose_end(macro, bed, z_max):
    if macro is not None:
        return [macro["name"]], []
    lines = ["G91", "G1 E-2 F1800"]
    lift = 10.0
    if z_max:
        # room above the tower, less what the generator's own final lift
        # may already have used
        lift = max(0.0, min(10.0, float(z_max) - MODEL_HEIGHT - 5.0))
    if lift >= 0.5:
        lines.append("G1 Z%s F600" % _g(lift))
    lines.append("G90")
    if bed:
        lines.append("G1 X%s Y%s F6000" % (_g(bed["x"][0] + 5.0),
                                           _g(bed["y"][1] - 5.0)))
    lines += ["M104 S0", "M140 S0", "M107"]
    return lines, ["No PRINT_END or END_PRINT macro was found, so this is a "
                   "plain end: retract, lift, park at the back, heaters and "
                   "fan off. The motors stay on."]


def check_lines(lines, what):
    """The user's start or end lines, cleaned; Refused if they cannot go
    into a G-code file as they are."""
    if isinstance(lines, str):
        lines = lines.splitlines()
    if not isinstance(lines, (list, tuple)):
        raise Refused("the %s lines are missing" % what)
    out = []
    for raw in lines:
        if not isinstance(raw, str):
            raise Refused("the %s lines must be text" % what)
        line = raw.rstrip()
        if not line.strip():
            continue
        if len(line) > MAX_LINE:
            raise Refused("a %s line is longer than %d characters" % (what, MAX_LINE))
        if any(ord(c) < 32 or ord(c) > 126 for c in line):
            raise Refused("the %s lines may only hold plain letters, digits "
                          "and signs (no accents, tabs or control characters): "
                          "%r" % (what, line[:40]))
        out.append(line.strip())
    if len(out) > MAX_LINES:
        raise Refused("more than %d %s lines" % (MAX_LINES, what))
    return out


def fill(lines, nozzle, bed, chamber):
    """Template lines with the temperatures put in. {purge_line} becomes the
    marker that is replaced once the print's footprint is known."""
    vals = {"{nozzle}": _g(nozzle), "{bed}": _g(bed), "{chamber}": _g(chamber)}
    out = []
    for line in lines:
        if line.strip() == "{purge_line}":
            out.append(MARK_PURGE)
            continue
        if "{purge_line}" in line:
            raise Refused("{purge_line} must stand on a line of its own")
        for k, v in vals.items():
            line = line.replace(k, v)
        out.append(line)
    return out


def check_filled(lines, what):
    """Lines as they will stand in the file: nothing that looks like a
    placeholder may be left. A slicer's own ([first_layer_temperature],
    {first_layer_bed_temperature[0]}) or a slip such as {BED} would reach
    the macro as text, and the print would start cold."""
    for line in lines:
        if line == MARK_PURGE or line.lstrip().startswith(";"):
            continue
        m = _LEFT.search(line)
        if m:
            left = line[m.start():].split()[0][:40] if m.group(0) in "{}" else m.group(0)
            raise Refused(
                "a %s line still holds %s, which MotionCal does not fill in. "
                "It knows {nozzle}, {bed} and {chamber} (and {purge_line} on a "
                "line of its own); a slicer's own placeholders are not filled "
                "in. Put one of those three, or a number, there: %s"
                % (what, left, line[:80]))


def uses(lines, placeholder):
    return any(placeholder in line for line in lines)


# =========================================================== bands
def _pick(p, types, now, axis, max_damping=None, notes=None):
    if not isinstance(p, dict):
        raise Refused("%s: a ticked row is not readable" % axis.upper())
    t = str(p.get("type", "")).strip().lower()
    if t not in types:
        raise Refused("%s: this Klipper has no shaper type %s%s" % (
            axis.upper(), t or "(none)",
            " (smooth shapers need Kalico's bleeding edge)"
            if t.startswith("smooth_") else ""))
    f = _num(p.get("freq"), "%s shaper frequency" % axis.upper())
    if not 5.0 <= f <= 300.0:
        raise Refused("%s: shaper frequency %s Hz is outside 5 to 300 Hz"
                      % (axis.upper(), _g(f)))
    d = p.get("damping")
    if d in (None, ""):
        # what "Use..." would leave in force: the damping ratio the printer
        # has now, or Klipper's default
        d = (now or {}).get("damping") or DEFAULT_DAMPING
        own = False
    else:
        d = _num(d, "%s damping ratio" % axis.upper())
        own = True
    if not 0.0 < d < 1.0:
        # 0.44.0: 1.0 divides by zero inside Kalico's SET_INPUT_SHAPER
        raise Refused("%s: damping ratio %s is not possible (it must be above "
                      "0 and below 1)" % (axis.upper(), _g(d)))
    # Firmware that limits the damping ratio per type (stock Klipper since
    # 2025: ei 0.4, 2hump_ei 0.3, 3hump_ei 0.2) refuses a higher one, which
    # in a print would stop it at that band.
    top = (max_damping or {}).get(t)
    if top is not None and d > float(top) + 1e-9:
        if notes is not None:
            notes.append("%s %s: a damping ratio of %s is more than this "
                         "firmware takes for that type (%s), so the band is "
                         "printed with %s." % (axis.upper(), t.upper(), _g(d),
                                               _g(top), _g(top)))
        d = float(top)
    return {"type": t, "freq": round(f, 1), "damping": round(d, 4),
            "damping_from_run": own, "label": str(p.get("label", ""))[:80],
            "max_accel": p.get("max_accel")}


def band_plan(picks_x, picks_y, types, now, max_damping=None):
    """Bands from the bottom: band N = X pick N + Y pick N. An axis with
    fewer picks repeats its last one; an axis with none keeps what the
    printer uses now. Returns (bands, notes)."""
    types = {str(t).lower() for t in types}
    now = now or {}
    notes, bands = [], []
    for picks in (picks_x, picks_y):
        if picks is not None and not isinstance(picks, (list, tuple)):
            raise Refused("the ticked rows are not readable")
    if len(picks_x or ()) > MAX_BANDS or len(picks_y or ()) > MAX_BANDS:
        raise Refused("three rows per axis at most")
    px = [_pick(p, types, now.get("x"), "x", max_damping, notes) for p in (picks_x or [])]
    py = [_pick(p, types, now.get("y"), "y", max_damping, notes) for p in (picks_y or [])]
    n = max(len(px), len(py))
    if n < 1:
        raise Refused("tick at least one row in the Tower column")
    for axis, picks in (("x", px), ("y", py)):
        if not picks:
            cur = now.get(axis)
            if cur and cur.get("freq"):
                notes.append("%s has no ticked row, so every band keeps the %s "
                             "shaper in use now (%s %s Hz)." % (
                                 axis.upper(), axis.upper(),
                                 str(cur["type"]).upper(), _g(cur["freq"])))
            else:
                notes.append("%s has no ticked row and no shaper in use now, "
                             "so %s stays without a shaper in every band."
                             % (axis.upper(), axis.upper()))
        elif len(picks) < n:
            notes.append("%s has %d ticked row%s for %d bands, so its last one "
                         "(%s %s Hz) repeats." % (
                             axis.upper(), len(picks), "" if len(picks) == 1 else "s",
                             n, picks[-1]["type"].upper(), _g(picks[-1]["freq"])))
    for i in range(n):
        band = {"n": i + 1, "name": ROMAN[i + 1]}
        for axis, picks in (("x", px), ("y", py)):
            if picks:
                band[axis] = dict(picks[min(i, len(picks) - 1)],
                                  repeat=i >= len(picks))
            else:
                cur = now.get(axis)
                band[axis] = (dict(type=str(cur["type"]).lower(),
                                   freq=float(cur["freq"]),
                                   damping=float(cur.get("damping") or DEFAULT_DAMPING),
                                   kept=True)
                              if cur and cur.get("freq") else None)
        bands.append(band)
    return bands, notes


def shaper_off_line():
    """Both axes without a shaper: a frequency of 0 switches an axis off in
    stock Klipper (InputShaperParams.get_shaper) and in Kalico (shapers and
    smoothers alike); the type and damping ratio stay as they are."""
    return "SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0"


def shaper_line(band):
    """One plain Klipper command for a band. Type, frequency and damping
    ratio are always all given for an axis, so nothing is carried over from
    the band before. Per-axis parameters only, so a Z shaper is untouched."""
    parts = ["SET_INPUT_SHAPER"]
    for axis in ("x", "y"):
        s, a = band.get(axis), axis.upper()
        if s is None:
            parts.append("SHAPER_FREQ_%s=0" % a)
        else:
            parts += ["SHAPER_TYPE_%s=%s" % (a, s["type"]),
                      "SHAPER_FREQ_%s=%.1f" % (a, s["freq"]),
                      "DAMPING_RATIO_%s=%.4f" % (a, s["damping"])]
    return " ".join(parts)


def band_text(band):
    def one(axis):
        s = band.get(axis)
        return "%s %s" % (axis.upper(), "%s %s Hz" % (s["type"].upper(), _g(s["freq"]))
                          if s else "no shaper")
    return "%s, %s" % (one("x"), one("y"))


def band_heights(n_bands, ref=REF_HEIGHT, total=MODEL_HEIGHT):
    """[[z0, z1], ...] with the reference band first: the plan before the
    generator rounds it to whole layers (its summary has the real ones)."""
    each = (total - ref) / n_bands
    out = [[0.0, ref]]
    for i in range(n_bands):
        out.append([round(ref + i * each, 3), round(ref + (i + 1) * each, 3)])
    return out


def default_accel(bands, max_accel):
    """The lowest "max accel" among the ticked candidates, never above the
    printer's max_accel; None when no candidate carries one."""
    vals = []
    for b in bands:
        for axis in ("x", "y"):
            s = b.get(axis)
            if s and not s.get("kept") and s.get("max_accel"):
                try:
                    vals.append(float(s["max_accel"]))
                except (TypeError, ValueError):
                    pass
    if not vals:
        return None
    a = min(vals)
    if max_accel:
        a = min(a, float(max_accel))
    return float(int(a / 100.0) * 100) if a >= 200 else a


# =========================================================== the request
def _num(v, what):
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        # (0.44.0: an integer beyond float range gave an internal error)
        raise Refused("%s is not a number" % what)
    if math.isnan(f) or math.isinf(f):
        raise Refused("%s is not a number" % what)
    return f


def _same_as_config(typed, config, what, option, tol):
    """The nozzle or filament diameter for the print: the config's value
    ([extruder] `option`). A typed value that differs from it by more than
    `tol` is refused with both named; nothing typed takes the config's. When
    the config's value is not known, the typed one is used as before."""
    cfg = None
    if config is not None:
        try:
            cfg = float(config)
        except (TypeError, ValueError):
            cfg = None
        if cfg is not None and not (math.isfinite(cfg) and cfg > 0):
            cfg = None
    if typed in (None, ""):
        if cfg is None:
            raise Refused("the %s is missing" % what)
        return cfg
    v = _num(typed, what)
    if cfg is not None and abs(v - cfg) > tol:
        raise Refused(
            "the %s %s mm is not the one in your config ([extruder] %s: %s "
            "mm). Klipper works out extrusion limits with the config's value, "
            "so the print must use it. If the printer really has %s mm now, "
            "change %s in printer.cfg first and restart Klipper"
            % (what, _g(v), option, _g(cfg), _g(v), option))
    return cfg if cfg is not None else v


def _g(v):
    """A number for G-code: no exponent, no trailing zeros."""
    s = "%.4f" % float(v)
    s = s.rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def check_bed(bed, limit=None):
    """The bed the user confirmed. `limit` is what Klipper's stepper limits
    allow (when it gave them): a bed outside it would only fail at the
    first move, after the heat-up."""
    if not isinstance(bed, dict):
        raise Refused("the bed size is missing: type the area the nozzle can reach")
    out = {}
    for axis in ("x", "y"):
        v = bed.get(axis)
        if not isinstance(v, (list, tuple)) or len(v) != 2:
            raise Refused("the bed's %s range is missing" % axis.upper())
        lo, hi = _num(v[0], "bed %s min" % axis.upper()), _num(v[1], "bed %s max" % axis.upper())
        if hi - lo < 30.0:
            raise Refused("the bed's %s range (%s to %s mm) is too small to "
                          "print on" % (axis.upper(), _g(lo), _g(hi)))
        if hi - lo > 3000.0 or abs(lo) > 3000.0:
            raise Refused("the bed's %s range does not look right" % axis.upper())
        lim = (limit or {}).get(axis) if isinstance(limit, dict) else None
        if isinstance(lim, (list, tuple)) and len(lim) == 2:
            if lo < float(lim[0]) - 1e-6 or hi > float(lim[1]) + 1e-6:
                raise Refused(
                    "the bed's %s range (%s to %s mm) reaches outside what the "
                    "printer can move to (%s to %s mm in your config)" % (
                        axis.upper(), _g(lo), _g(hi), _g(lim[0]), _g(lim[1])))
        out[axis] = [lo, hi]
    return out


def check_temps(nozzle, bed, chamber, fan, info, wants_chamber):
    """Temperatures against what the config allows. Returns the four values."""
    lim = info.get("limits") or {}
    nozzle = _num(nozzle, "nozzle temperature")
    bed = _num(bed, "bed temperature")
    fan = _num(fan, "part fan")
    chamber = _num(chamber or 0, "chamber temperature") if wants_chamber else 0.0
    nmax, nmin = lim.get("nozzle_max"), lim.get("nozzle_min_extrude")
    if nozzle <= 0:
        raise Refused("the nozzle temperature must be above 0")
    if nmax is None:
        raise Refused("the config gives no max_temp for the extruder, so "
                      "MotionCal will not write a nozzle temperature")
    if nozzle > nmax - TEMP_MARGIN + 1e-9:
        raise Refused("nozzle %s C is %s the extruder's max_temp of "
                      "%s C in your config: Klipper shuts down when the measured "
                      "temperature passes max_temp, and a heater overshoots its "
                      "target a little. At most %s C (%s below max_temp)"
                      % (_g(nozzle), "above" if nozzle > nmax else "too close to",
                         _g(nmax), _g(nmax - TEMP_MARGIN),
                         _g(TEMP_MARGIN)))
    if nmin is not None and nozzle < nmin:
        raise Refused("nozzle %s C is below min_extrude_temp (%s C): Klipper "
                      "would refuse to extrude" % (_g(nozzle), _g(nmin)))
    bmax = lim.get("bed_max")
    if bed < 0:
        raise Refused("the bed temperature cannot be below 0")
    if bed > 0 and bmax is None:
        raise Refused("the config has no [heater_bed], so the bed temperature "
                      "must be 0")
    if bmax is not None and bed > 0 and bed > bmax - TEMP_MARGIN + 1e-9:
        raise Refused("bed %s C is %s the bed's max_temp of %s C in "
                      "your config: Klipper shuts down when the measured "
                      "temperature passes max_temp, and a heater overshoots its "
                      "target a little. At most %s C (%s below max_temp)"
                      % (_g(bed), "above" if bed > bmax else "too close to",
                         _g(bmax), _g(max(0., bmax - TEMP_MARGIN)),
                         _g(TEMP_MARGIN)))
    if not 0 <= fan <= 100:
        raise Refused("the part fan is a percentage from 0 to 100")
    if wants_chamber:
        cmax = lim.get("chamber_max")
        top = cmax - TEMP_MARGIN if cmax is not None else CHAMBER_CEILING
        if not 0 <= chamber <= top + 1e-9:
            raise Refused("chamber %s C is outside 0 to %s C%s" % (
                _g(chamber), _g(max(0., top)),
                " (%s below the chamber's max_temp of %s C in your config: "
                "Klipper shuts down when the measured temperature passes it)"
                % (_g(TEMP_MARGIN), _g(cmax)) if cmax is not None else
                " (the config names no chamber limit; MotionCal stops at %s)"
                % _g(CHAMBER_CEILING)))
    return nozzle, bed, chamber, fan


def check_request(req, info):
    """What the page sent, checked against what the printer's config says
    (info = klipper_info's answer, fetched by the service itself and never
    taken from the page). Returns the cleaned settings; raises Refused."""
    if not isinstance(req, dict):
        raise Refused("the request is not readable")
    if info.get("printing"):
        raise Refused("a print is active: make the tower file when it has ended")
    if not info.get("restorable", True):
        raise Refused(info.get("restorable_why") or "MotionCal could not put "
                      "this printer's input shaper back after the print")
    if not info.get("shaper"):
        raise Refused("the config has no [input_shaper] section, so there is "
                      "no shaper to switch during the print")
    lim = info.get("limits") or {}
    picks = req.get("picks") or {}
    if not isinstance(picks, dict):
        raise Refused("the ticked rows are not readable")
    bands, notes = band_plan(picks.get("x"), picks.get("y"),
                             info.get("shaper_types") or (), info.get("shaper_now"),
                             info.get("shaper_max_damping"))
    # 0.44.1 (audit S3 C4): the same limits as the generator
    # (tower/options.py), so that what passes here is never refused there
    from .tower import options as gen
    gl = gen.limits()
    # 0.44.1 (audit S3 C5): the nozzle and filament diameter are the ones
    # in [extruder]. Klipper checks extrusion against the config's
    # filament_diameter, so a different typed value would over- or
    # under-extrude without Klipper noticing. A different value is refused
    # with the config's named (not silently replaced: the printer may have
    # a new nozzle that printer.cfg does not know of yet).
    nozzle_d = _same_as_config(req.get("nozzle"), info.get("nozzle"),
                               "nozzle diameter", "nozzle_diameter",
                               NOZZLE_SAME)
    lo, hi = gl["nozzle"]
    if not lo <= nozzle_d <= hi:      # the generator's own limits
        raise Refused("a nozzle diameter of %s mm is outside %s to %s mm"
                      % (_g(nozzle_d), _g(lo), _g(hi)))
    filament = _same_as_config(req.get("filament"), info.get("filament"),
                               "filament diameter", "filament_diameter",
                               FILAMENT_SAME)
    lo, hi = gl["filament"]
    if not lo <= filament <= hi:
        raise Refused("a filament diameter of %s mm is outside %s to %s mm"
                      % (_g(filament), _g(lo), _g(hi)))
    layer = _num(req.get("layer_height") or DEFAULTS["layer_height"], "layer height")
    lo, hi = gl["layer_height"]
    top = min(hi, gl["layer_per_nozzle"] * nozzle_d)
    if not lo - 1e-9 <= layer <= top + 1e-9:
        raise Refused("a layer height of %s mm does not work with a %s mm "
                      "nozzle (%s mm up to %s mm: at most %d %% of the nozzle "
                      "and %s mm)" % (_g(layer), _g(nozzle_d), _g(lo), _g(top),
                                      round(100 * gl["layer_per_nozzle"]),
                                      _g(hi)))
    width = _num(req.get("line_width") or round(nozzle_d * DEFAULTS["line_ratio"], 3),
                 "line width")
    r0, r1 = gl["line_ratio"]
    if not r0 * nozzle_d - 1e-9 <= width <= r1 * nozzle_d + 1e-9:
        raise Refused("a line width of %s mm does not work with a %s mm nozzle "
                      "(%d %% to %d %% of the nozzle)" % (
                          _g(width), _g(nozzle_d), round(100 * r0), round(100 * r1)))
    if width < gl["line_per_layer"] * layer - 1e-9:
        raise Refused("a line width of %s mm is too narrow for a layer height "
                      "of %s mm (at least %s times the layer height)"
                      % (_g(width), _g(layer), _g(gl["line_per_layer"])))
    xsec = lim.get("max_extrude_cross_section")
    if xsec and width * layer > xsec:
        raise Refused("line width x layer height (%s mm2) is above the "
                      "extruder's max_extrude_cross_section (%s mm2)"
                      % (_g(width * layer), _g(xsec)))
    speed = _num(req.get("speed") or DEFAULTS["speed"], "wall speed")
    vmax = lim.get("max_velocity")
    s0, s1 = gl["speed"]
    if speed < s0 or speed > s1 or (vmax and speed > vmax):
        top = min(s1, vmax) if vmax else s1
        raise Refused("a wall speed of %s mm/s is outside %s to %s mm/s%s" % (
            _g(speed), _g(s0), _g(top),
            " (your max_velocity)" if vmax and vmax < s1 else ""))
    amax = lim.get("max_accel")
    accel = req.get("accel")
    if accel in (None, ""):
        accel = default_accel(bands, amax)
        if accel is None:
            raise Refused("give the acceleration for the print")
    accel = _num(accel, "acceleration")
    if accel < 100 or (amax and accel > amax + 0.5):
        raise Refused("an acceleration of %s mm/s2 is outside 100 to %s mm/s2 "
                      "(your max_accel)" % (_g(accel), _g(amax or 0)))
    # 0.44.0 (finding 23): Kalico's limited_corexy / limited_cartesian hold
    # each axis to its own max_x_accel / max_y_accel, which SET_VELOCITY_LIMIT
    # does not lift; lines along that axis would print slower than the file
    # says. The acceleration is capped at the lowest, with a note.
    per = {a: float(v) for a, v in (info.get("axis_accel") or {}).items()
           if v is not None and float(v) > 0}
    if per:
        low = min(sorted(per), key=lambda a: per[a])
        if accel > per[low] + 0.5:
            notes.append("The acceleration was lowered from %s to %s mm/s2: this "
                         "printer holds %s to max_%s_accel %s mm/s2, so lines "
                         "along %s could not print faster." % (
                             _g(accel), _g(per[low]), low.upper(), low,
                             _g(per[low]), low.upper()))
            accel = per[low]
            if accel < 100:
                raise Refused("max_%s_accel (%s mm/s2) is below the 100 mm/s2 the "
                              "tower needs" % (low, _g(accel)))
    bed = check_bed(req.get("bed"), info.get("bed_limit"))
    start = check_lines(req.get("start"), "start")
    end = check_lines(req.get("end"), "end")
    if uses(end, "{purge_line}"):
        # 0.44.0 (finding 24): in the end lines it would drive the nozzle
        # from the top of the tower down to the bed through the print
        raise Refused("{purge_line} belongs in the start lines only; take it "
                      "out of the end lines")
    if not start:
        raise Refused("the start of the print is empty: it must at least home "
                      "and heat")
    wants_chamber = uses(start, "{chamber}")
    nozzle_t, bed_t, chamber_t, fan = check_temps(
        req.get("nozzle_temp"), req.get("bed_temp"), req.get("chamber_temp"),
        req.get("fan"), info, wants_chamber)
    start_filled = fill(start, nozzle_t, bed_t, chamber_t)
    end_filled = fill(end, nozzle_t, bed_t, chamber_t)
    check_filled(start_filled, "start")
    check_filled(end_filled, "end")
    # only a run id may go into the file's first line
    from . import runs as _runs
    run = str(req.get("run") or "")
    if not _runs.is_run_id(run):
        run = ""
    pa = [str(x)[:60] for x in (info.get("pa_names") or [])]
    pa_left = [str(x)[:200] for x in (info.get("pa_left") or [])]
    if pa_left:
        notes.append("Pressure advance stays ON in this print: %s. The bands "
                     "still differ only in the shaper, but corners will show "
                     "pressure advance as in your normal prints." % "; ".join(pa_left))
    heats = uses(start, "{nozzle}") or any(
        re.match(r"\s*(M104|M109|SET_HEATER_TEMPERATURE)\b", s, re.I) for s in start)
    if not heats:
        notes.append("The start lines do not name the nozzle temperature. "
                     "Unless your start macro heats by itself, the print "
                     "would start cold and Klipper would stop it.")
    material = str(req.get("material") or "custom").lower()
    if material not in [p["id"] for p in PRESETS] + ["custom"]:
        material = "custom"
    return {"bands": bands, "notes": notes, "nozzle": nozzle_d,
            "filament": filament, "layer_height": layer, "line_width": width,
            "speed": speed, "accel": accel, "bed": bed, "start": start,
            "end": end, "start_filled": start_filled, "end_filled": end_filled,
            "pa": pa, "pa_left": pa_left,
            "material": material, "nozzle_temp": nozzle_t,
            "bed_temp": bed_t, "chamber_temp": chamber_t, "fan": fan,
            "wants_chamber": wants_chamber,
            "start_macro": str(req.get("start_macro") or "").upper()[:60],
            "end_macro": str(req.get("end_macro") or "").upper()[:60],
            "confirmed": bool(req.get("confirmed")),
            "run": run}


def material_name(s):
    for p in PRESETS:
        if p["id"] == s["material"]:
            return p["name"]
    return "Custom"


def _ascii(text):
    return "".join(c if 32 <= ord(c) < 127 else "?" for c in str(text))


def pa_words(s):
    """What the file and the dialog say about pressure advance."""
    if s.get("pa_left"):
        return "pressure advance stays ON (%s)" % _ascii("; ".join(s["pa_left"]))
    if s.get("pa"):
        return "pressure advance off for this print"
    return "no pressure advance to switch off"


def header_lines(s, when=None):
    t = time.strftime("%Y-%m-%d %H:%M", time.localtime(when or time.time()))
    out = ["; MotionCal %s shaper comparison tower, made %s%s" % (
        __version__, t, (" from run " + s["run"]) if s["run"] else ""),
        "; reference band (bottom %s mm): input shaper off" % _g(REF_HEIGHT)]
    for b in s["bands"]:
        out.append("; band %s: %s" % (b["name"], band_text(b)))
    out.append("; %s, nozzle %s C, bed %s C, part fan %s %%" % (
        material_name(s), _g(s["nozzle_temp"]), _g(s["bed_temp"]), _g(s["fan"])))
    out.append("; walls %s mm/s, acceleration %s mm/s2 in every band, %s" % (
        _g(s["speed"]), _g(s["accel"]), pa_words(s)))
    out.append("; the shaper, pressure advance and limits in force before the "
               "print are put back by MOTIONCAL_TOWER_END, and on cancel")
    return out


def gen_opts(s, info):
    """The options for motioncal.tower.build (interface fixed for 0.40.1)."""
    start = header_lines(s) + ["MOTIONCAL_TOWER_PREPARE"]
    # 0.42.2: the object is defined BEFORE the start lines, as slicers do.
    # Adaptive mesh and purge macros in the user's start macro read it; with
    # nothing defined yet, a purge macro went to X0 Y0 at full speed.
    if info.get("exclude_object"):
        start.append(MARK_DEFINE)
    start += list(s["start_filled"])
    start += ["G90", "M83", "MOTIONCAL_TOWER_BEGIN ACCEL=%s" % _g(s["accel"])]
    if info.get("exclude_object"):
        start.append(MARK_OBJECT)
    # 0.44.1 (audit S3 C3): EXCLUDE_OBJECT_END goes before the final retract
    # and lift (object_end), not with the end lines after them
    object_end = (["EXCLUDE_OBJECT_END NAME=%s" % OBJECT_NAME]
                  if info.get("exclude_object") else [])
    end = ["MOTIONCAL_TOWER_END HOLD=1"]
    end += list(s["end_filled"])
    end.append("MOTIONCAL_TOWER_FINISH")
    msg = bool(info.get("display_status"))
    # The first layer and the brim keep the shaper the printer had; the
    # reference band's "shaper off" starts with layer 2.
    band_start = [["; reference band: the input shaper goes off when layer 2 starts"]]
    for b in s["bands"]:
        lines = [shaper_line(b)]
        if msg:
            lines.append("M117 Tower band %s" % b["name"])
        band_start.append(lines)
    after = [shaper_off_line()]
    if msg:
        after.append("M117 Tower reference band")
    lim = info.get("limits") or {}
    extra = {"accel": s["accel"],        # for the time estimate only
             "corner_speed": lim.get("square_corner_velocity") or 5.0}
    if info.get("z_max"):
        # the generator skips its final lift, or refuses, on a short Z axis
        extra["z_max"] = float(info["z_max"])
    return {"bed": s["bed"], "nozzle": s["nozzle"], "filament": s["filament"],
            "layer_height": s["layer_height"], "line_width": s["line_width"],
            "speed": s["speed"], "first_speed": min(DEFAULTS["first_speed"], s["speed"]),
            "travel_speed": min(DEFAULTS["travel_speed"],
                                lim.get("max_velocity") or DEFAULTS["travel_speed"]),
            "brim": DEFAULTS["brim"], "ref_height": REF_HEIGHT,
            "bands": len(s["bands"]), "ticks": True, "flow": 1.0,
            "fan": s["fan"] / 100.0, "start": start, "end": end,
            "object_end": object_end,
            "band_start": band_start, "after_first_layer": after, **extra}


def purge_lines(bed, pmin, pmax, nozzle, filament, clear=5.0):
    """A purge line at the front edge of the bed, or along the left edge,
    wherever it stays `clear` mm away from everything printed. Returns
    (lines, note); no lines when there is no room."""
    h, w = 0.3, 1.5 * nozzle
    area = math.pi * (filament / 2.0) ** 2

    def run(x0, y0, x1, y1):
        length = math.hypot(x1 - x0, y1 - y0)
        e = length * w * h / area
        return ["G90", "M83", "G1 Z2 F600",
                "G1 X%s Y%s F6000" % (_g(x0), _g(y0)), "G1 Z%s F600" % _g(h),
                "G1 X%s Y%s E%s F1200" % (_g(x1), _g(y1), _g(round(e, 3))),
                "G1 Z1 F600"]
    (x0, x1), (y0, y1) = bed["x"], bed["y"]
    edge = 4.0
    if pmin[1] - (y0 + edge) >= clear:
        length = min(80.0, (x1 - x0) - 20.0)
        if length >= 20.0:
            return run(x0 + 10.0, y0 + edge, x0 + 10.0 + length, y0 + edge), \
                "Purge line at the front edge of the bed."
    if pmin[0] - (x0 + edge) >= clear:
        length = min(80.0, (y1 - y0) - 20.0)
        if length >= 20.0:
            return run(x0 + edge, y0 + 10.0, x0 + edge, y0 + 10.0 + length), \
                "Purge line along the left edge of the bed."
    return [], ("There is no room for a purge line beside the tower; the brim "
                "takes the first plastic.")


def finish_gcode(gcode, summary, s, info):
    """Put in what needs the print's footprint: the purge line and the
    object definition. Returns (gcode, notes)."""
    notes = []
    pmin, pmax = summary.get("min_xy"), summary.get("max_xy")
    ok = (isinstance(pmin, (list, tuple)) and isinstance(pmax, (list, tuple))
          and len(pmin) == 2 and len(pmax) == 2)
    if MARK_PURGE in gcode:
        lines, note = (purge_lines(s["bed"], pmin, pmax, s["nozzle"], s["filament"])
                       if ok else ([], "The print's footprint is not known, "
                                   "so no purge line was written."))
        notes.append(note)
        gcode = gcode.replace(MARK_PURGE, "\n".join(
            ["; purge line"] + lines) if lines else "; no purge line: no room beside the tower")
    elif MARK_PURGE in s["start_filled"]:
        notes.append("The purge line could not be placed in the file.")
    if MARK_OBJECT in gcode:
        if ok:
            cx, cy = (pmin[0] + pmax[0]) / 2.0, (pmin[1] + pmax[1]) / 2.0
            poly = "[[%s,%s],[%s,%s],[%s,%s],[%s,%s]]" % tuple(_g(v) for v in (
                pmin[0], pmin[1], pmax[0], pmin[1], pmax[0], pmax[1], pmin[0], pmax[1]))
            gcode = gcode.replace(
                MARK_DEFINE, "EXCLUDE_OBJECT_DEFINE NAME=%s CENTER=%s,%s POLYGON=%s" % (
                    OBJECT_NAME, _g(cx), _g(cy), poly))
            gcode = gcode.replace(MARK_OBJECT,
                                  "EXCLUDE_OBJECT_START NAME=%s" % OBJECT_NAME)
        else:
            gcode = gcode.replace(MARK_DEFINE, "; no object definition")
            gcode = gcode.replace(MARK_OBJECT + "\n", "")
            gcode = gcode.replace("EXCLUDE_OBJECT_END NAME=%s\n" % OBJECT_NAME, "")
    return gcode, notes


def set_aside_old_file(folder, data_dir):
    """0.42.2: a tower file made by 0.40.1 to 0.42.1 can send the nozzle into
    the corner at full speed (see gen_opts). It is MotionCal's own file, so it
    is renamed: the web interfaces do not offer the new name for printing.
    Returns the sentence for the user, or None when there is nothing to do."""
    if not folder:
        return None
    path = os.path.join(folder, FILE_NAME)
    try:
        with open(path, errors="replace") as f:
            head = f.read(20000)
    except OSError:
        return None
    if "shaper comparison tower" not in head[:400] \
            or "MOTIONCAL_TOWER_BEGIN" not in head \
            or "MOTIONCAL_TOWER_PREPARE" in head:
        return None
    os.replace(path, path + ".old")
    text = ("The shaper tower file on the printer was made by an earlier version, "
            "whose purge line could go to the front left corner at full speed. It "
            "was renamed to %s.old so that it is not printed again. Set the tower "
            "print up once more to get a new one." % FILE_NAME)
    plan = _read(os.path.join(data_dir, PLAN_FILE))
    if isinstance(plan, dict) and isinstance(plan.get("notes", []), list):
        plan["notes"] = [text] + list(plan.get("notes") or [])
        _store(os.path.join(data_dir, PLAN_FILE), plan)
    return text


def check_footprint(summary, bed):
    """The generator's own footprint against the bed the user confirmed."""
    pmin, pmax = summary.get("min_xy"), summary.get("max_xy")
    if not (isinstance(pmin, (list, tuple)) and isinstance(pmax, (list, tuple))):
        return
    if (pmin[0] < bed["x"][0] - 1e-6 or pmax[0] > bed["x"][1] + 1e-6
            or pmin[1] < bed["y"][0] - 1e-6 or pmax[1] > bed["y"][1] + 1e-6):
        raise Refused("the print would reach outside the bed (X %s to %s, Y %s "
                      "to %s mm): nothing was written" % (
                          _g(pmin[0]), _g(pmax[0]), _g(pmin[1]), _g(pmax[1])))


# =========================================================== files
def write_file(folder, text, name=FILE_NAME):
    """Write the print file into the printer's G-code folder, all or
    nothing. Returns the path; Refused with a plain reason otherwise.

    The text is written as plain ASCII (a character outside it becomes "?";
    there should be none: the lines were checked). The temporary file is
    made new each time and never through a link, and is removed again
    whatever goes wrong."""
    if not folder:
        raise Refused("the config has no [virtual_sdcard] section, so MotionCal "
                      "does not know the printer's G-code folder")
    folder = os.path.expanduser(folder)
    if not os.path.isdir(folder):
        raise Refused("the G-code folder %s does not exist" % folder)
    if not os.access(folder, os.W_OK | os.X_OK):
        raise Refused("MotionCal may not write into the G-code folder %s" % folder)
    path = os.path.join(folder, name)
    if os.path.islink(path) or (os.path.exists(path) and not os.path.isfile(path)):
        raise Refused("%s exists and is not an ordinary file; MotionCal left "
                      "it alone" % path)
    tmp = os.path.join(folder, "." + name + ".part")
    data = text.encode("ascii", "replace")
    fd = None
    try:
        try:
            os.unlink(tmp)                  # a left-over, or somebody's link
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                     | getattr(os, "O_NOFOLLOW", 0), 0o644)
        with os.fdopen(fd, "wb") as f:
            fd = None
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException as e:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        if not isinstance(e, Exception):
            raise
        why = e.strerror if isinstance(e, OSError) and e.strerror else str(e)
        raise Refused("the file could not be written to %s: %s" % (folder, why))
    return path


def _read(path, default=None):
    try:
        with open(path) as f:
            v = json.load(f)
        return v if isinstance(v, dict) else default
    except (OSError, ValueError):
        return default


def _store(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def settings_load(data_dir):
    return _read(os.path.join(data_dir, SETTINGS_FILE), {}) or {}


def settings_store(data_dir, obj):
    _store(os.path.join(data_dir, SETTINGS_FILE), obj)


def plan_load(data_dir):
    """The last tower written, with what Klipper noted about its print."""
    plan = _read(os.path.join(data_dir, PLAN_FILE))
    if not plan:
        return None
    st = _read(os.path.join(data_dir, STATE_FILE), {}) or {}
    made = plan.get("made") or 0
    printed = None
    if (st.get("began") or 0) >= made:
        printed = {"began": st.get("began"), "ended": st.get("ended"),
                   "how": st.get("how"), "restored": st.get("restored"),
                   "problems": st.get("problems") or [],
                   "pa_left": st.get("pa_left") or []}
    plan["printed"] = printed
    return plan


def plan_record(s, summary, path, notes):
    zs = summary.get("band_z") or band_heights(len(s["bands"]))
    bands = [{"n": 0, "name": "Reference", "ref": True,
              "z": list(zs[0]) if zs else [0, REF_HEIGHT]}]
    for i, b in enumerate(s["bands"]):
        rec = {"n": b["n"], "name": b["name"],
               "z": list(zs[i + 1]) if len(zs) > i + 1 else None}
        for axis in ("x", "y"):
            v = b.get(axis)
            rec[axis] = None if v is None else {
                "type": v["type"], "freq": v["freq"], "damping": v["damping"],
                "damping_from_run": bool(v.get("damping_from_run")),
                "repeat": bool(v.get("repeat")), "kept": bool(v.get("kept")),
                "label": v.get("label", "")}
        bands.append(rec)
    return {"version": __version__, "made": time.time(), "file": path,
            "run": s["run"], "bands": bands, "material": material_name(s),
            "nozzle_temp": s["nozzle_temp"], "bed_temp": s["bed_temp"],
            "fan": s["fan"], "accel": s["accel"], "speed": s["speed"],
            "nozzle": s["nozzle"], "line_width": s["line_width"],
            "layer_height": s["layer_height"],
            "pa": list(s.get("pa") or ()), "pa_left": list(s.get("pa_left") or ()),
            "summary": summary, "notes": list(notes)}


def result_picks(plan, x_band, y_band):
    """What "Use..." sends for the bands chosen on the result card: the
    arguments of MOTIONCAL_SHAPER_APPLY (the existing save path). The
    reference band (0) cannot be chosen. The damping ratio a band was
    printed with is always sent with it; one the save path does not take
    is refused, never left out."""
    if not plan:
        raise Refused("there is no tower plan: make and print a tower first")
    by = {b.get("n"): b for b in plan.get("bands", [])}
    out = {}
    for axis, n in (("x", x_band), ("y", y_band)):
        if n in (None, "", 0, "0"):
            if n in (0, "0"):
                raise Refused("the reference band has no shaper, so it cannot "
                              "be chosen")
            continue
        try:
            n = int(n)
        except (TypeError, ValueError):
            raise Refused("%s: give the band as 1, 2 or 3" % axis.upper())
        b = by.get(n)
        if b is None or b.get("ref"):
            raise Refused("%s: this tower has no band %s" % (axis.upper(), n))
        v = b.get(axis)
        if not v:
            raise Refused("%s had no shaper in band %s" % (axis.upper(), ROMAN[n]))
        a = axis.upper()
        d = float(v.get("damping") or 0.0)
        if not SAVE_DAMPING[0] <= d <= SAVE_DAMPING[1]:
            raise Refused(
                "%s band %s was printed with a damping ratio of %s, which "
                "MotionCal's save path does not take (%s to %s). Set that "
                "shaper by hand if you want it." % (
                    a, ROMAN[n], _g(d), _g(SAVE_DAMPING[0]), _g(SAVE_DAMPING[1])))
        out[a + "_TYPE"] = v["type"]
        out[a + "_FREQ"] = "%.1f" % v["freq"]
        out[a + "_DAMPING"] = "%.3f" % d
    if not out:
        raise Refused("choose a band for X, for Y or for both")
    return out


# =========================================================== setup info
def model_path(klipper_path, settings):
    """Where the model is read from: the user's own location when one is
    stored, else Klipper's folder. Returns (path, found, source)."""
    own = (settings or {}).get("stl")
    if own:
        return own, os.path.isfile(own), "typed in"
    if not klipper_path:
        return None, False, "Klipper's folder"
    p = os.path.join(klipper_path, MODEL_FILE)
    return p, os.path.isfile(p), "Klipper's folder"


def check_model(path):
    if not path or not isinstance(path, str):
        raise Refused("give the location of ringing_tower.stl")
    path = os.path.expanduser(path.strip())
    if not path.lower().endswith(".stl"):
        raise Refused("the model must be an .stl file")
    if not os.path.isfile(path):
        raise Refused("there is no file at %s" % path)
    if os.path.getsize(path) > 20 * 1024 * 1024:
        raise Refused("%s is too large to be the ringing tower" % path)
    return path


def line_hash(macro, kinfo):
    """What saved start or end lines are tied to: the macro's own hash, or,
    on a printer without such a macro (0.44.0, G.md 3), the bed and the Z
    travel the plain lines were proposed for, so that a changed config asks
    for the confirmation again."""
    if macro:
        return macro.get("hash") or ""
    k = kinfo or {}
    return "plain:" + hashlib.sha256(json.dumps(
        [k.get("bed"), k.get("z_max")], sort_keys=True).encode("utf-8")).hexdigest()[:16]


def setup_info(kinfo, settings, plan=None):
    """Everything the setup dialog shows, from Klipper's answer and what
    was stored earlier. Pure: the caller checks the files."""
    k = dict(kinfo or {})
    lim = k.get("limits") or {}
    has_bed = lim.get("bed_max") is not None
    problems, notes = [], []
    if not k.get("shaper"):
        problems.append("The config has no [input_shaper] section, so there is "
                        "no shaper to switch during the print.")
    if not k.get("restorable", True):
        problems.append(k.get("restorable_why") or "The input shaper in use "
                        "cannot be put back after the print.")
    if k.get("printing"):
        problems.append("A print is active. Make the tower file when it has ended.")
    if lim.get("nozzle_max") is None:
        problems.append("The config gives no max_temp for the extruder.")
    out = {"file": FILE_NAME, "version": __version__,
           "presets": [dict(p) for p in PRESETS], "defaults": dict(DEFAULTS),
           "ref_height": REF_HEIGHT, "model_height": MODEL_HEIGHT,
           "model_xy": MODEL_XY, "nozzle": k.get("nozzle"),
           "filament": k.get("filament"), "bed": k.get("bed"),
           "bed_note": k.get("bed_note") or "",
           # 0.44.1: nozzle_top / bed_top / chamber_top / temp_margin, the
           # highest temperatures the file may ask for (page presets follow)
           "limits": dict(lim, **temp_tops(lim)),
           "shaper_types": k.get("shaper_types") or [],
           "shaper_now": k.get("shaper_now") or {},
           "gcode_dir": k.get("gcode_dir"), "exclude_object": bool(k.get("exclude_object")),
           "macro_names": k.get("macro_names") or [],
           "kinematics": k.get("kinematics"), "has_bed": has_bed,
           "bed_limit": k.get("bed_limit"),
           "shaper_max_damping": k.get("shaper_max_damping") or {},
           "axis_accel": k.get("axis_accel") or {},
           "extruder": k.get("extruder") or "",
           "pa_names": k.get("pa_names") or [], "pa_left": k.get("pa_left") or []}
    out["pa_words"] = pa_words({"pa": out["pa_names"], "pa_left": out["pa_left"]})
    if out["pa_left"]:
        notes.append("Pressure advance cannot be switched off for this print: %s."
                     % "; ".join(out["pa_left"]))
    for which, key in (("start", "start_macro"), ("end", "end_macro")):
        macro = k.get(key)
        if which == "start":
            lines, mnotes = propose_start(macro, has_bed, k.get("z_max"))
        else:
            lines, mnotes = propose_end(macro, k.get("bed"), k.get("z_max"))
        if k.get(key + "_note"):
            mnotes = [k[key + "_note"][:1].upper() + k[key + "_note"][1:] + "."] + mnotes
        saved = (settings or {}).get(which)
        confirmed, source = False, "macro" if macro else "plain"
        same_macro = False
        if isinstance(saved, dict) and isinstance(saved.get("lines"), list):
            same_macro = (saved.get("macro") or "") == ((macro or {}).get("name") or "")
            # R1: plain lines confirmed under 0.43.1 were stored with hash ""
            # and stay confirmed, as they were then
            if same_macro and ((saved.get("hash") or "") == line_hash(macro, k)
                               or (not macro and not saved.get("hash"))):
                lines, confirmed, source = list(saved["lines"]), True, "saved"
            elif same_macro and macro:
                mnotes.insert(0, "Your %s macro changed since you confirmed "
                              "this line. Check it again." % macro["name"])
        if not macro and isinstance(saved, dict) and saved.get("lines") \
                and not confirmed and same_macro:
            mnotes.insert(0, "The bed or the Z travel in printer.cfg changed "
                          "since you confirmed these lines. Check them again.")
        out[which] = {"macro": macro, "lines": lines, "notes": mnotes,
                      "confirmed": confirmed, "source": source,
                      "hash": line_hash(macro, k),
                      "proposal": lines if source != "saved" else (
                          propose_start(macro, has_bed, k.get("z_max"))[0] if which == "start"
                          else propose_end(macro, k.get("bed"), k.get("z_max"))[0])}
    out["chamber"] = uses(out["start"]["lines"], "{chamber}")
    out["problems"], out["notes"] = problems, notes
    out["plan"] = plan
    last = (settings or {}).get("last") or None
    out["last"] = last
    out["bed_last"] = (last.get("bed") if isinstance(last, dict) and last.get("bed")
                       and last.get("bed_config") == k.get("bed") else None)
    return out


# =========================================================== service side
def allowed_origin(origin, host):
    """The Origin that may read the answers of /api/tower/...: a page served
    from this same machine (the dashboard: same host name, another port).
    Returns that origin, or None. These endpoints write a print file, so,
    unlike the service's read-only ones, they are not open to every page a
    browser on the network happens to show."""
    if not origin or not host:
        return None
    try:
        o = urlparse(str(origin))
        h = urlparse("//" + str(host))
        oh, hh = o.hostname, h.hostname
    except ValueError:
        return None
    if o.scheme not in ("http", "https") or not oh or not hh:
        return None
    return str(origin) if oh.lower() == hh.lower() else None


def is_json(content_type):
    """True for Content-Type: application/json. A browser sends that across
    origins only after asking first (a preflight), which a form or a plain
    cross-site request cannot do."""
    return str(content_type or "").split(";")[0].strip().lower() == "application/json"


def _ask_klipper(svc, params):
    """klipper_info, asked over Klipper's API socket by the service itself."""
    from .service import KlippyConnection
    try:
        svc.read_info()
        conn = KlippyConnection(svc.socket_path(), lambda m: None,
                                name="motioncal-tower")
        conn.connect()
    except (OSError, RuntimeError) as e:
        raise Refused("Klipper is not answering (%s). The tower setup needs "
                      "Klipper running." % (e,))
    try:
        return conn.request("motioncal/tower_info", params, timeout=10.0)
    except (OSError, RuntimeError, TimeoutError) as e:
        raise Refused("Klipper did not give its settings: %s" % (e,))
    finally:
        conn.close()


def _build(stl, opts):
    from . import tower
    return tower.build(stl, opts)


def service_handle(svc, method, path, query, body, ask=None, build=None):
    """The /api/tower/... endpoints of the MotionCal service.

    GET  /api/tower/info     what the setup dialog shows (?start=&end= name
                             other macros)
    POST /api/tower/make     check, slice, write the file, keep the plan
    GET  /api/tower/plan     the last tower written (result card)
    POST /api/tower/forget   drop that plan (the file stays)
    POST /api/tower/model    {"path": ...} where ringing_tower.stl is, or
                             {"path": ""} to go back to Klipper's folder
    """
    ask = ask or (lambda params: _ask_klipper(svc, params))
    build = build or _build
    data = svc.data_dir
    if not isinstance(body, dict):
        raise Refused("the request must be a JSON object")
    q = lambda k: (query.get(k) or [""])[0]

    def info(start="", end=""):
        params = {}
        if start:
            params["start"] = start
        if end:
            params["end"] = end
        k = ask(params) or {}
        st = settings_load(data)
        out = setup_info(k, st, plan_load(data))
        mp, found, src = model_path(k.get("klipper_path")
                                    or (getattr(svc, "info", None) or {}).get("klipper_path"), st)
        out["model"] = {"path": mp, "found": found, "source": src}
        folder = k.get("gcode_dir")
        ok = bool(folder) and os.path.isdir(os.path.expanduser(folder)) and os.access(
            os.path.expanduser(folder), os.W_OK | os.X_OK)
        out["gcode_dir_ok"] = ok
        if not folder:
            out["problems"].append("The config has no [virtual_sdcard] section, so "
                                   "MotionCal does not know the printer's G-code folder.")
        elif not ok:
            out["problems"].append("MotionCal cannot write into the G-code folder %s."
                                   % folder)
        return k, st, out

    if path == "/api/tower/info" and method == "GET":
        return info(q("start"), q("end"))[2]
    if path == "/api/tower/plan" and method == "GET":
        return {"plan": plan_load(data)}
    if path == "/api/tower/forget" and method == "POST":
        try:
            os.remove(os.path.join(data, PLAN_FILE))
        except OSError:
            pass
        return {"plan": None}
    if path == "/api/tower/model" and method == "POST":
        st = settings_load(data)
        p = str(body.get("path") or "").strip()
        if p:
            st["stl"] = check_model(p)
        else:
            st.pop("stl", None)
        settings_store(data, st)
        return {"stl": st.get("stl")}
    if path == "/api/tower/make" and method == "POST":
        if not _MAKING.acquire(blocking=False):
            raise Refused("a tower file is being made already")
        try:
            return _make(data, body, info, build)
        finally:
            _MAKING.release()
    raise KeyError("no such endpoint: %s" % path)


def _make(data, body, info, build):
    k, st, shown = info(str(body.get("start_macro") or ""),
                        str(body.get("end_macro") or ""))
    s = check_request(body, k)
    # The start and end lines are the user's to confirm once per printer:
    # lines that were confirmed before (and are unchanged) need no new tick.
    for which in ("start", "end"):
        if s[which] != shown[which]["lines"] or not shown[which]["confirmed"]:
            if not s["confirmed"]:
                raise Refused("Tick the box that you have compared the start "
                              "and end lines with your slicer's.")
    stl = body.get("stl")
    if stl:
        stl = check_model(str(stl))
    else:
        stl, found, _src = model_path(k.get("klipper_path"), st)
        if not found:
            raise Refused("ringing_tower.stl was not found%s. Give its location."
                          % ((" at " + stl) if stl else ""))
    opts = gen_opts(s, k)
    t0 = time.time()
    from . import tower
    try:
        res = build(stl, opts)
    except tower.TowerError as e:           # the generator's plain-words reason
        raise Refused(str(e))
    gcode, summary = res["gcode"], dict(res.get("summary") or {})
    check_footprint(summary, s["bed"])
    gcode, notes = finish_gcode(gcode, summary, s, k)
    if "MOTIONCAL_TOWER_BEGIN" not in gcode or "MOTIONCAL_TOWER_END" not in gcode:
        raise Refused("the generated file lacks its begin or end line; nothing "
                      "was written")
    path = write_file(k.get("gcode_dir"), gcode)
    notes = s["notes"] + notes + list(summary.get("warnings") or [])
    plan = plan_record(s, summary, path, notes)
    plan["build_s"] = round(time.time() - t0, 1)
    plan["model"] = stl
    _store(os.path.join(data, PLAN_FILE), plan)
    macros_now = {"start": shown["start"]["macro"], "end": shown["end"]["macro"]}
    for which in ("start", "end"):
        m = macros_now[which] or {}
        st[which] = {"macro": m.get("name") or "",
                     "hash": shown[which].get("hash") or m.get("hash") or "",
                     "lines": s[which], "time": time.time()}
    if body.get("stl"):
        st["stl"] = stl
    st["last"] = {"material": s["material"], "nozzle_temp": s["nozzle_temp"],
                  "bed_temp": s["bed_temp"], "fan": s["fan"],
                  "chamber_temp": s["chamber_temp"], "nozzle": s["nozzle"],
                  "filament": s["filament"], "line_width": s["line_width"],
                  "layer_height": s["layer_height"], "speed": s["speed"],
                  # a bed the user made smaller than the config's is offered
                  # again only while the config still says the same
                  "bed": s["bed"] if s["bed"] != k.get("bed") else None,
                  "bed_config": k.get("bed")}
    settings_store(data, st)
    return {"file": path, "name": FILE_NAME, "folder": os.path.dirname(path),
            "bytes": len(gcode.encode()), "lines": gcode.count("\n") + 1,
            "summary": summary, "notes": notes, "plan": plan_load(data)}


# =========================================================== Klipper side
def _f(d, key):
    try:
        v = d.get(key)
        return None if v is None else float(v)
    except (TypeError, ValueError, AttributeError):
        return None


def bed_from_config(parsed):
    """(bed, note, z_max, limit): the printable rectangle from the X and Y
    stepper limits, and those limits as they are. A range that starts below
    zero counts from zero, unless it is centred on zero (a bed with its
    origin in the middle). A delta gets the square that fits inside its
    print radius. None with the reason when the config has neither."""
    pr = parsed.get("printer") or {}
    kin = str(pr.get("kinematics", "")).lower()
    sx, sy = parsed.get("stepper_x") or {}, parsed.get("stepper_y") or {}
    z_max = _f(parsed.get("stepper_z") or {}, "position_max")
    out, limit = {}, {}
    for axis, st in (("x", sx), ("y", sy)):
        hi = _f(st, "position_max")
        lo = _f(st, "position_min") or 0.0
        if hi is None:
            r = _f(pr, "print_radius") or _f(pr, "delta_radius")
            if kin == "delta" and r:
                half = math.floor(r / math.sqrt(2.0) * 10.0) / 10.0
                sq = {"x": [-half, half], "y": [-half, half]}
                return sq, ("The square that fits inside the print radius of "
                            "%s mm. Change it if your bed is smaller." % _g(r)), \
                    None, {"x": [-r, r], "y": [-r, r]}
            return None, ("MotionCal cannot work out the bed of a %s printer "
                          "from the config. Type the area the nozzle can reach."
                          % (kin or "this")), z_max, None
        limit[axis] = [lo, hi]
        if lo < 0 and abs(lo + hi) > 0.1 * (hi - lo):
            lo = 0.0
        out[axis] = [lo, hi]
    return out, ("From the X and Y stepper limits. Change it if your bed is "
                 "smaller than the nozzle's reach."), z_max, limit


def shaper_snapshot(printer):
    """{axis: {type, freq, damping}} exactly as the printer has it (freq 0 =
    off), for x and y. Stock Klipper and Kalico (smoothers report
    smoother_freq)."""
    obj = printer.lookup_object("input_shaper", None)
    out = {}
    if obj is None:
        return out
    for sh in obj.get_shapers():
        try:
            axis = sh.get_name()[-1].lower()
            if axis not in ("x", "y"):
                continue
            st = sh.params.get_status()
            out[axis] = {"type": str(st.get("shaper_type", "")),
                         "freq": float(st.get("shaper_freq", st.get("smoother_freq", 0.)) or 0.),
                         "damping": float(st.get("damping_ratio", DEFAULT_DAMPING))}
        except Exception:
            logging.exception("MotionCal tower: reading a shaper failed")
            out[axis] = {"type": "unreadable", "freq": 0., "damping": DEFAULT_DAMPING}
    return out


def unrestorable(shapers, types):
    """"" when every shaper in `shapers` can be put back with a plain
    SET_INPUT_SHAPER (its type is one of the firmware's named types), else
    the plain reason. Not so for Kalico's custom shaper and smoother, which
    are lists of coefficients, and for a type written with settings in
    brackets, such as mzv(n=5, t=1.0) on a recent Klipper."""
    known = {str(t).lower() for t in types}
    bad = [(a, s["type"]) for a, s in sorted((shapers or {}).items())
           if str(s.get("type", "")).lower() not in known]
    if not bad:
        return ""
    return ("the %s axis uses the input shaper type %s, which MotionCal cannot "
            "put back with a plain command after the print" % (
                " and ".join(a.upper() for a, _t in bad),
                " / ".join(sorted({"'%s'" % t for _a, t in bad}))))


def _xsec(ext):
    """max_extrude_cross_section as Klipper uses it: Kalico keeps None when
    the config gives none (0.44.0, G.md 4); Klipper's own default then is
    4 x nozzle_diameter^2."""
    x = _f(ext, "max_extrude_cross_section")
    if x is None:
        n = _f(ext, "nozzle_diameter")
        if n:
            x = round(4. * n * n, 6)
    return x


def axis_accel(toolhead, pr):
    """{"x": mm/s2, "y": mm/s2} on Kalico's limited_* kinematics (each axis'
    own acceleration limit, as the kinematics hold it now: SET_KINEMATICS_LIMIT
    can change it), {} elsewhere."""
    kin_name = str((pr or {}).get("kinematics") or "").lower()
    if not kin_name.startswith("limited_"):
        return {}
    out = {}
    try:
        kin = toolhead.get_kinematics()
        accs = getattr(kin, "max_accels", None)
        if accs is not None:
            out = {"x": float(accs[0]), "y": float(accs[1])}
        else:
            for a in "xy":
                v = getattr(kin, "max_%s_accel" % a, None)
                if v is not None:
                    out[a] = float(v)
    except Exception:
        logging.exception("MotionCal tower: per-axis limits not read")
    if not out:
        for a in "xy":
            v = _f(pr, "max_%s_accel" % a)
            if v is not None:
                out[a] = v
    return out


def shaper_max_damping(printer):
    """{type: highest damping ratio the firmware takes} where it has such a
    limit per type (stock Klipper since 2025); {} otherwise (v0.14, Kalico)."""
    obj = printer.lookup_object("input_shaper", None)
    mod = sys.modules.get(type(obj).__module__) if obj is not None else None
    defs = getattr(mod, "shaper_defs", None)
    out = {}
    try:
        for c in getattr(defs, "INPUT_SHAPERS", ()):
            top = getattr(c, "max_damping_ratio", None)
            if top is not None:
                out[str(c.name)] = float(top)
    except Exception:
        logging.exception("MotionCal tower: reading damping limits failed")
    return out


def extruder_steppers(printer):
    """{name: object} of every extruder motor Klipper has: each [extruder]'s
    own and each [extruder_stepper]. The name is the one SET_PRESSURE_ADVANCE
    EXTRUDER= takes (stock extruder.py and Kalico's alike)."""
    out = {}

    def add(es):
        name = getattr(es, "name", None)
        if es is not None and name and name not in out:
            out[name] = es
    for i in range(99):
        ext = printer.lookup_object("extruder%s" % (i or ""), None)
        if ext is None:
            break
        many = getattr(ext, "get_extruder_steppers", None)      # Kalico
        try:
            for es in (many() if many is not None
                       else [getattr(ext, "extruder_stepper", None)]):
                add(es)
        except Exception:
            logging.exception("MotionCal tower: reading extruder motors failed")
    try:
        for _name, obj in printer.lookup_objects("extruder_stepper"):
            add(getattr(obj, "extruder_stepper", None))
    except Exception:
        logging.exception("MotionCal tower: reading extruder_stepper failed")
    return out


def pa_snapshot(printer, eventtime):
    """(active extruder, [{name, advance, smooth_time}], [why it stays on]).

    Pressure advance belongs to an extruder MOTOR, not to "the" extruder:
    every motor that follows the active extruder is listed by name, so that
    what is changed and what is put back are the same objects whichever
    tool is active later (a cancel macro may switch tools). A motor whose
    pressure advance is not the plain linear kind (Kalico's other models)
    is left alone and named."""
    th = printer.lookup_object("toolhead", None)
    active, ext = "", None
    try:
        ext = th.get_extruder()
        active = ext.get_name() or ""
    except Exception:
        active = ""
    pa, left = [], []
    if not active:
        return active, pa, left

    def follows(es, st):
        # Klipper's own test (cmd_default_SET_PRESSURE_ADVANCE): the motor
        # runs from the extruder's move queue. Stock Klipper leaves
        # motion_queue empty for an [extruder]'s own motor, so the name is
        # only the fallback.
        try:
            tq = es.stepper.get_trapq()
            return tq is not None and tq is ext.get_trapq()
        except Exception:
            return st.get("motion_queue") == active
    for name, es in sorted(extruder_steppers(printer).items()):
        try:
            st = es.get_status(eventtime)
        except Exception:
            logging.exception("MotionCal tower: reading %s failed", name)
            continue
        if not follows(es, st):
            continue
        if st.get("pressure_advance") is None:
            left.append("%s uses the %s pressure advance model, which MotionCal "
                        "does not switch off" % (
                            name, st.get("pressure_advance_model") or "non-linear"))
            continue
        pa.append({"name": name, "advance": float(st["pressure_advance"]),
                   "smooth_time": float(st.get("smooth_time") or 0.04)})
    if not pa and not left:
        left.append("no extruder motor follows %s, so there is no pressure "
                    "advance MotionCal could switch off" % active)
    return active, pa, left


def pa_now(printer, eventtime, names):
    """{name: {advance, smooth_time}} of the named extruder motors, read
    from those same objects."""
    out, all_es = {}, extruder_steppers(printer)
    for name in names:
        es = all_es.get(name)
        if es is None:
            continue
        try:
            st = es.get_status(eventtime)
            if st.get("pressure_advance") is not None:
                out[name] = {"advance": float(st["pressure_advance"]),
                             "smooth_time": float(st.get("smooth_time") or 0.04)}
        except Exception:
            logging.exception("MotionCal tower: reading %s failed", name)
    return out


def klipper_info(ml, start=None, end=None):
    """What the setup dialog needs from the running Klipper: read-only and
    light (dictionary lookups and a few short regular expressions)."""
    printer = ml.printer
    raw = ml.settings or {}
    parsed = ml._settings_now()
    ext = parsed.get("extruder") or {}
    hb = parsed.get("heater_bed")
    pr = parsed.get("printer") or {}
    bed, bed_note, z_max, bed_limit = bed_from_config(parsed)
    chamber_max = None
    for sec, opts in parsed.items():
        if "chamber" in sec and isinstance(opts, dict) and _f(opts, "max_temp") is not None \
                and sec.split()[0] in ("heater_generic", "temperature_fan",
                                       "temperature_sensor"):
            chamber_max = _f(opts, "max_temp")
            break
    names, smooth = ml._shaper_types()
    types = sorted(set(names) | set(smooth))
    snap = shaper_snapshot(printer)
    bad = unrestorable(snap, types)
    extruder, pa, pa_left = pa_snapshot(printer, ml.reactor.monotonic())
    vsd = parsed.get("virtual_sdcard") or {}
    allm = macros(raw)
    sm, s_note = find_macro(allm, START_NAMES, start)
    em, e_note = find_macro(allm, END_NAMES, end)
    stats = printer.lookup_object("print_stats", None)
    state = None
    if stats is not None:
        try:
            state = stats.get_status(ml.reactor.monotonic()).get("state")
        except Exception:
            state = None
    toolhead = printer.lookup_object("toolhead", None)
    now = {}
    for a, s in snap.items():
        now[a] = None if s["freq"] <= 0 else {
            "type": s["type"], "freq": round(s["freq"], 2),
            "damping": round(s["damping"], 4)}
    return {
        "version": __version__, "kinematics": pr.get("kinematics"),
        "nozzle": _f(ext, "nozzle_diameter"),
        "filament": _f(ext, "filament_diameter"),
        "bed": bed, "bed_note": bed_note, "z_max": z_max, "bed_limit": bed_limit,
        "extruder": extruder, "pa": pa, "pa_names": [p["name"] for p in pa],
        "pa_left": pa_left,
        "shaper_max_damping": shaper_max_damping(printer),
        "axis_accel": axis_accel(toolhead, pr),
        "limits": {"nozzle_max": _f(ext, "max_temp"),
                   "nozzle_min_extrude": _f(ext, "min_extrude_temp"),
                   "max_extrude_cross_section": _xsec(ext),
                   "bed_max": _f(hb, "max_temp") if hb else None,
                   "chamber_max": chamber_max,
                   "max_accel": _f(pr, "max_accel"),
                   "max_velocity": _f(pr, "max_velocity"),
                   "square_corner_velocity": _f(pr, "square_corner_velocity")},
        "gcode_dir": (os.path.expanduser(str(vsd["path"])) if vsd.get("path") else None),
        "exclude_object": printer.lookup_object("exclude_object", None) is not None,
        "display_status": printer.lookup_object("display_status", None) is not None,
        "shaper": printer.lookup_object("input_shaper", None) is not None,
        "shaper_types": types, "shaper_now": now, "shaper_raw": snap,
        "restorable": not bad,
        "restorable_why": (bad[:1].upper() + bad[1:] + ".") if bad else "",
        "cruise": ("MINIMUM_CRUISE_RATIO" if hasattr(toolhead, "min_cruise_ratio")
                   else "ACCEL_TO_DECEL"),
        "start_macro": sm, "start_macro_note": s_note,
        "end_macro": em, "end_macro_note": e_note,
        "macro_names": sorted(allm),
        "klipper_path": getattr(ml, "klipper_path", None),
        "printing": state in ("printing", "paused"), "print_state": state,
        "guard": ml.tower.status() if getattr(ml, "tower", None) else None,
    }


def restore_cmds(saved):
    """The commands that put back what snapshot() remembered. One command
    per axis and per extruder motor, so that one refusal costs nothing
    else."""
    cmds = []
    for axis in ("x", "y"):
        s = (saved.get("shaper") or {}).get(axis)
        if not s or not s.get("type"):
            continue
        a = axis.upper()
        cmds.append("SET_INPUT_SHAPER SHAPER_TYPE_%s=%s SHAPER_FREQ_%s=%.3f "
                    "DAMPING_RATIO_%s=%.6f" % (a, s["type"], a, s["freq"],
                                               a, s["damping"]))
    for p in saved.get("pa") or ():
        cmds.append("SET_PRESSURE_ADVANCE EXTRUDER=%s ADVANCE=%.6f SMOOTH_TIME=%.6f" % (
            p["name"], p["advance"], p["smooth_time"]))
    lim = saved.get("limits") or {}
    if lim.get("max_accel"):
        cmd = "SET_VELOCITY_LIMIT"
        if lim.get("max_velocity"):
            cmd += " VELOCITY=%.3f" % lim["max_velocity"]
        cmd += " ACCEL=%.3f" % lim["max_accel"]
        if lim.get("cruise_ratio") is not None:
            cmd += " MINIMUM_CRUISE_RATIO=%.6f" % lim["cruise_ratio"]
        elif lim.get("accel_to_decel") is not None:
            cmd += " ACCEL_TO_DECEL=%.3f" % lim["accel_to_decel"]
        cmds.append(cmd)
    return cmds


def begin_cmds(saved, accel):
    """What the test needs: pressure advance off on every extruder motor
    that follows the active extruder (each by name), no minimum cruise
    ratio, the one acceleration."""
    cmds = []
    for p in saved.get("pa") or ():
        cmds.append("SET_PRESSURE_ADVANCE EXTRUDER=%s ADVANCE=0" % p["name"])
    lim = saved.get("limits") or {}
    cmd = "SET_VELOCITY_LIMIT"
    if lim.get("max_velocity"):         # held down while the start lines ran
        cmd += " VELOCITY=%.3f" % lim["max_velocity"]
    if accel:
        cmd += " ACCEL=%.3f" % accel
    if lim.get("cruise_ratio") is not None:
        cmd += " MINIMUM_CRUISE_RATIO=0"
    elif accel and lim.get("accel_to_decel") is not None:
        cmd += " ACCEL_TO_DECEL=%.3f" % accel
    if cmd != "SET_VELOCITY_LIMIT":
        cmds.append(cmd)
    return cmds


def snapshot_differences(saved, now):
    """Plain sentences for what is not back as it was. `now` is a fresh
    snapshot whose "pa" was read from the SAME extruder motors (by name)."""
    bad = []
    for axis in ("x", "y"):
        a, b = (saved.get("shaper") or {}).get(axis), (now.get("shaper") or {}).get(axis)
        if not a:
            continue
        if not b or a["type"].lower() != b["type"].lower() \
                or abs(a["freq"] - b["freq"]) > 0.01 \
                or abs(a["damping"] - b["damping"]) > 1e-4:
            bad.append("%s input shaper is %s, was %s" % (
                axis.upper(), _shaper_text(b), _shaper_text(a)))
    have = {p["name"]: p for p in now.get("pa") or ()}
    for p in saved.get("pa") or ():
        q = have.get(p["name"])
        if q is None or abs(p["advance"] - q["advance"]) > 1e-6 \
                or abs(p["smooth_time"] - q["smooth_time"]) > 1e-6:
            bad.append("pressure advance of %s is %s, was %s" % (
                p["name"], _g(q["advance"]) if q else "unknown", _g(p["advance"])))
    la, lb = saved.get("limits") or {}, now.get("limits") or {}
    for key, name in (("max_velocity", "max_velocity"),
                      ("max_accel", "max_accel"),
                      ("cruise_ratio", "minimum_cruise_ratio"),
                      ("accel_to_decel", "max_accel_to_decel")):
        if la.get(key) is not None and (lb.get(key) is None
                                        or abs(la[key] - lb[key]) > 1e-3):
            bad.append("%s is %s, was %s" % (
                name, _g(lb[key]) if lb.get(key) is not None else "unknown", _g(la[key])))
    return bad


def limits_text(saved, cruise=True):
    """"max_accel 20000, minimum cruise ratio 0.25" for the messages: the
    limits remembered at BEGIN. The cruise ratio (older firmware: the
    acceleration-to-deceleration limit) is named where the firmware has it."""
    lim = saved.get("limits") or {}
    out = "max_accel %s" % _g(lim.get("max_accel") or 0)
    if not cruise:
        return out
    if lim.get("cruise_ratio") is not None:
        out += ", minimum cruise ratio %s" % _g(round(lim["cruise_ratio"], 4))
    elif lim.get("accel_to_decel") is not None:
        out += ", max_accel_to_decel %s" % _g(lim["accel_to_decel"])
    return out


def pa_text(saved):
    """"pressure advance 0.042 (extruder)" for the messages."""
    pa = saved.get("pa") or ()
    if not pa:
        return "pressure advance: none to switch off"
    return "pressure advance " + ", ".join(
        "%s (%s)" % (_g(p["advance"]), p["name"]) for p in pa)


def _shaper_text(s):
    if not s:
        return "unknown"
    if s["freq"] <= 0:
        return "off"
    return "%s %s Hz" % (s["type"].upper(), _g(round(s["freq"], 2)))


class Guard:
    """MOTIONCAL_TOWER_BEGIN / MOTIONCAL_TOWER_END and the way back.

    BEGIN remembers the input shaper of X and Y, the pressure advance of
    every extruder motor that follows the active extruder (by name),
    max_accel and the minimum cruise ratio; then sets those pressure
    advances to 0, the minimum cruise ratio to 0 and the test's
    acceleration. The band lines in the file change the shaper. BEGIN
    refuses, before anything is changed, when the shaper in force is of a
    kind that a plain command cannot put back.

    Everything is put back by END, and also when:
      * print_stats says cancelled, error or complete after it said
        printing. MotionCal looks once a second while a tower print is on:
        stock Klipper sends no event for these, and the CANCEL_PRINT macros
        of Mainsail and Fluidd end in CANCEL_PRINT_BASE, which sends none
        either. This is the path that works on stock Klipper. Kalico sends
        print_stats events and those are listened to as well;
      * the print is reset (virtual_sdcard:reset_file: SDCARD_RESET_FILE, or
        the next file being loaded);
      * the printer goes idle (idle_timeout:idle), unless the print is
        paused.
    From an event or the timer nothing is sent at once: the commands run
    in their own turn, after the G-code command that is running (a cancel
    macro) has finished. They then overwrite what that macro may have set
    for the same settings. A shutdown or a Klipper restart needs nothing:
    the config's values load again. A second BEGIN while one is on keeps
    the FIRST remembered state, so running the file twice or losing END
    cannot make the test's settings the ones that are "put back".

    MOTIONCAL_TOWER_PREPARE (0.42.2) stands before the start lines: it
    remembers the speed and acceleration limits and holds them down until
    BEGIN, which gives the speed limit back and takes the remembered values
    as the ones to restore. Limits that the start lines set themselves are
    kept: then those count. END HOLD=1 holds them down again for the end
    lines and MOTIONCAL_TOWER_FINISH, the last line, gives them back. A print
    that is cancelled or fails in between gets the limits from before the
    print back in the same ways as above."""
    WATCH = 1.0
    EVENTS = (("virtual_sdcard:reset_file", "was reset"),
              ("print_stats:cancelled_printing", "was cancelled"),
              ("print_stats:error_printing", "stopped with an error"),
              ("print_stats:complete_printing", "ended"),
              ("idle_timeout:idle", "went idle"))

    def __init__(self, ml):
        self.ml = ml
        self.printer = ml.printer
        self.reactor = ml.reactor
        self.gcode = ml.gcode
        self.saved = None
        self.pre = None                 # PREPARE's limits, until BEGIN
        self.timer = None
        self.seen_printing = False
        self.began = None
        self.last = None
        self._note = {}
        self._seq = 0
        self._wlock = threading.Lock()
        self._writer = None
        reg = getattr(self.printer, "register_event_handler", None)
        if reg is None:
            return
        for ev, how in self.EVENTS:
            reg(ev, (lambda *a, how=how: self._later(how)))
        reg("klippy:shutdown", self._drop)

    # -- reading the printer
    def snapshot(self, pa_names=None):
        """What is in force now. With pa_names: the pressure advance of
        exactly those extruder motors (for reading back)."""
        now = self.reactor.monotonic()
        out = {"shaper": shaper_snapshot(self.printer), "pa": [], "pa_left": [],
               "extruder": "", "limits": {}}
        th = self.printer.lookup_object("toolhead", None)
        if th is not None:
            st = th.get_status(now)
            lim = {"max_accel": float(st.get("max_accel") or 0.)}
            if st.get("max_velocity"):
                lim["max_velocity"] = float(st["max_velocity"])
            if st.get("minimum_cruise_ratio") is not None:
                lim["cruise_ratio"] = float(st["minimum_cruise_ratio"])
            elif st.get("max_accel_to_decel") is not None:
                lim["accel_to_decel"] = float(st["max_accel_to_decel"])
            out["limits"] = lim
        if pa_names is None:
            out["extruder"], out["pa"], out["pa_left"] = pa_snapshot(self.printer, now)
        else:
            have = pa_now(self.printer, now, pa_names)
            out["pa"] = [dict(have[n], name=n) for n in pa_names if n in have]
        return out

    def status(self):
        return {"active": self.saved is not None, "began": self.began,
                "last": self.last,
                "extruder": (self.saved or {}).get("extruder"),
                "pa": [p["name"] for p in (self.saved or {}).get("pa") or ()]}

    def _types(self):
        try:
            names, smooth = self.ml._shaper_types()
            return set(names) | set(smooth)
        except Exception:
            logging.exception("MotionCal tower: reading shaper types failed")
            return set()

    def _config_max_accel(self):
        try:
            return float((self.ml._settings_now().get("printer") or {}).get("max_accel"))
        except (TypeError, ValueError):
            return None

    def _state(self, **kw):
        """A small note for the result card (began / ended / put back). It
        is written by a helper thread, so that a slow SD card cannot hold
        Klipper's main loop; the newest note always wins. In batch mode
        (no threads wanted) it is written on the spot."""
        self._note.update(kw)
        snap = dict(self._note)
        self._seq += 1
        seq = self._seq
        path = os.path.join(self.ml.data_dir, STATE_FILE)

        def work():
            with self._wlock:
                if seq != self._seq:
                    return              # a newer note is on its way
                try:
                    _store(path, snap)
                except Exception:
                    logging.exception("MotionCal tower: writing %s failed", STATE_FILE)
        inline = getattr(self.ml, "_inline_work", None)
        try:
            if inline is not None and inline():
                work()
                return
            t = threading.Thread(target=work, name="motioncal-tower-note", daemon=True)
            t.start()
            self._writer = t
        except Exception:
            logging.exception("MotionCal tower: note not written")

    def flush(self):
        """Wait for the note to be on disk (tests)."""
        t = self._writer
        if t is not None:
            t.join(5.0)

    # -- the commands
    def _start_watch(self):
        if self.timer is None:
            self.timer = self.reactor.register_timer(
                self._watch, self.reactor.monotonic() + self.WATCH)

    def _hold(self):
        held = self.pre["held"]
        self.gcode.run_script_from_command(
            "SET_VELOCITY_LIMIT VELOCITY=%.3f ACCEL=%.3f" % (
                held["max_velocity"], held["max_accel"]))

    def prepare(self, gcmd, what="start"):
        """Before the start lines (and again before the end lines): no more
        than START_VELOCITY and START_ACCEL."""
        if self.pre is not None:
            self._hold()        # the file was started again: remembered already
            return
        lim = self.snapshot()["limits"]
        v, a = lim.get("max_velocity"), lim.get("max_accel")
        if not v or not a:
            return
        held = {"max_velocity": min(v, START_VELOCITY),
                "max_accel": min(a, START_ACCEL)}
        if self.saved is not None:
            # a test is still on: its own remembered limits are the ones
            # that go back, so these are not remembered a second time
            self.gcode.run_script_from_command(
                "SET_VELOCITY_LIMIT VELOCITY=%.3f ACCEL=%.3f" % (
                    held["max_velocity"], held["max_accel"]))
            return
        self.pre = {"limits": lim, "held": held}
        self.seen_printing = self._print_state() in ("printing", "paused")
        self._start_watch()
        try:
            self._hold()
        except Exception:
            self._end_prepare(self.gcode.run_script_from_command)
            raise
        gcmd.respond_info(
            "MotionCal: while the %s lines run, moves are held to about %s mm/s "
            "and %s mm/s2.%s" % (
                what, _g(round(held["max_velocity"], -1)),
                _g(round(held["max_accel"], -2)),
                " The test's own settings follow after them."
                if what == "start" else ""))

    def finish(self, gcmd):
        """The last line of the file: the end lines are through."""
        self._end_prepare(self.gcode.run_script_from_command)

    def _own_limits(self, now):
        """The limits to put back later. `now`: those in force at BEGIN."""
        pre, self.pre = self.pre, None
        if pre is None:
            return now
        out = dict(now)
        for k, v in pre["held"].items():
            if abs((now.get(k) or 0.) - v) < 0.01:
                out[k] = pre["limits"][k]       # as PREPARE left it
            # else: the start lines set it themselves
        return out

    def _end_prepare(self, run, broken_off=False):
        """Give back what is held down. broken_off: the print was cancelled
        or failed, so the limits from before it count whatever its lines (or
        a cancel macro that is still at work) have set."""
        if self.pre is None:
            return
        if broken_off:
            pre, self.pre = self.pre, None
            lim = pre["limits"]
        else:
            lim = self._own_limits(self.snapshot()["limits"])
        self._stop_timer()
        for cmd in restore_cmds({"limits": lim}):
            run(cmd)

    def begin(self, gcmd):
        accel = gcmd.get_float("ACCEL", None, above=0.)
        notes = []
        fresh = self.saved is None
        if fresh:
            snap = self.snapshot()
            why = unrestorable(snap["shaper"], self._types())
            if why:
                self._end_prepare(self.gcode.run_script_from_command)
                # before anything is changed: the file may be older than the
                # printer's shaper setting
                raise gcmd.error(
                    "MotionCal: the tower print was NOT started and nothing was "
                    "changed: %s. Change the input shaper to one of the named "
                    "types, or do without the tower print." % why)
            snap["limits"] = self._own_limits(snap["limits"])
            self.saved = snap
            self.began = time.time()
            # a cancel in the first second must count too
            self.seen_printing = self._print_state() in ("printing", "paused")
            self._note = {}
            self._state(began=self.began, ended=None, how=None, restored=None,
                        problems=[], extruder=snap["extruder"],
                        pa_left=list(snap["pa_left"]))
        else:
            notes.append("a tower print was already on: the settings "
                         "remembered then are the ones that will be put back")
        cap = self._config_max_accel()
        if accel and cap and accel > cap:
            notes.append("ACCEL=%s is above max_accel %s: %s is used" % (
                _g(accel), _g(cap), _g(cap)))
            accel = cap
        # the watcher first: whatever happens from here on, somebody looks
        self._start_watch()
        try:
            for cmd in begin_cmds(self.saved, accel):
                self.gcode.run_script_from_command(cmd)
        except Exception as e:
            if not fresh:
                raise gcmd.error("MotionCal: the tower print's settings could "
                                 "not be set again: %s" % (e,))
            saved, self.saved = self.saved, None
            self._stop_timer()
            problems = self._put_back(saved, self.gcode.run_script_from_command)
            self.last = {"time": time.time(), "how": "could not start",
                         "problems": problems}
            self._state(ended=self.last["time"], how="could not start",
                        restored=not problems, problems=problems)
            raise gcmd.error(
                "MotionCal: the tower print was NOT started: %s. %s" % (
                    e, "What had been changed was put back (read back from the "
                    "printer)." if not problems else
                    "NOT everything could be put back: %s. A Klipper restart "
                    "loads the config's values again." % "; ".join(problems)))
        s = self.saved
        left = s.get("pa_left") or []
        gcmd.respond_info(
            "MotionCal: tower print started. Remembered: X %s, Y %s, %s, "
            "%s. For this print: %s%s%s. MOTIONCAL_TOWER_END puts "
            "everything back.%s%s" % (
                _shaper_text(s["shaper"].get("x")), _shaper_text(s["shaper"].get("y")),
                pa_text(s), limits_text(s),
                ("pressure advance 0 on " + ", ".join(p["name"] for p in s["pa"]))
                if s["pa"] else "pressure advance not changed",
                ", acceleration %s" % _g(accel) if accel else "",
                ", minimum cruise ratio 0" if s["limits"].get("cruise_ratio") is not None
                else (", max_accel_to_decel %s" % _g(accel)
                      if accel and s["limits"].get("accel_to_decel") is not None else ""),
                (" Pressure advance stays ON: " + "; ".join(left) + ".") if left else "",
                (" Note: " + "; ".join(notes) + ".") if notes else ""))

    def end(self, gcmd):
        if self.saved is None:
            self._end_prepare(self.gcode.run_script_from_command)
            gcmd.respond_info("MotionCal: no tower print is on; nothing to put back.")
            return
        self._restore("ended", from_command=True, respond=gcmd.respond_info)
        if gcmd.get_int("HOLD", 0):
            self.prepare(gcmd, "end")

    # -- the way back
    def _drop(self, *args):
        """Shutdown: nothing can be sent; the config loads again at restart."""
        if self.saved is not None:
            self._state(ended=time.time(), how="Klipper shut down", restored=False)
        self.saved = self.pre = None
        self._stop_timer()

    def _stop_timer(self):
        t, self.timer = self.timer, None
        if t is not None:
            try:
                self.reactor.unregister_timer(t)
            except Exception:
                pass

    def _print_state(self, eventtime=None):
        stats = self.printer.lookup_object("print_stats", None)
        if stats is None:
            return None
        try:
            return stats.get_status(eventtime or self.reactor.monotonic()).get("state")
        except Exception:
            return None

    def _later(self, how):
        if self.saved is None and self.pre is None:
            return
        if how == "went idle" and self._print_state() == "paused":
            # a long pause: the print may still be resumed; a cancel is seen
            # by _watch
            return
        self.reactor.register_callback(lambda e: self._restore(how))

    def _watch(self, eventtime):
        if self.saved is None and self.pre is None:
            return self.reactor.NEVER
        state = self._print_state(eventtime)
        if state in ("printing", "paused"):
            self.seen_printing = True
        elif self.seen_printing and state in ("cancelled", "error", "complete", "standby"):
            how = {"cancelled": "was cancelled", "error": "stopped with an error",
                   "complete": "ended", "standby": "was reset"}[state]
            # the timer stays registered (asleep) until _restore takes it away
            self._later(how)
            return self.reactor.NEVER
        return eventtime + self.WATCH

    def _put_back(self, saved, run):
        """Send the commands, read back from the same objects, and return
        what is not as it was (plain sentences; empty = all back)."""
        problems = []
        for cmd in restore_cmds(saved):
            try:
                run(cmd)
            except Exception as e:
                problems.append("%s: %s" % (" ".join(cmd.split()[:2]), e))
                logging.exception("MotionCal tower: %s failed", cmd)
        try:
            now = self.snapshot([p["name"] for p in saved.get("pa") or ()])
            for line in snapshot_differences(saved, now):
                if line not in problems:
                    problems.append(line)
        except Exception:
            logging.exception("MotionCal tower: reading back failed")
            problems.append("the settings could not be read back")
        return problems

    def _restore(self, how, from_command=False, respond=None):
        saved = self.saved
        if saved is None:
            if self.pre is not None:    # over before the test began
                try:
                    self._end_prepare(self.gcode.run_script, broken_off=True)
                except Exception:
                    logging.exception("MotionCal tower: the limits could not be "
                                      "put back")
                    self.gcode.respond_info(
                        "MotionCal: the tower print %s, but the speed and "
                        "acceleration limits could not be put back. A Klipper "
                        "restart loads the config's values again." % how)
            return False
        self.saved = None               # first, so nothing runs this twice
        self._stop_timer()
        problems = self._put_back(saved, self.gcode.run_script_from_command
                                  if from_command else self.gcode.run_script)
        left = saved.get("pa_left") or []
        if problems:
            msg = ("MotionCal: the tower print %s, but NOT everything is back as "
                   "it was: %s. A Klipper restart loads the config's values "
                   "again." % (how, "; ".join(problems)))
        else:
            msg = ("MotionCal: the tower print %s. Back as they were (read back "
                   "from the printer): X %s, Y %s, %s, %s.%s" % (
                       how, _shaper_text(saved["shaper"].get("x")),
                       _shaper_text(saved["shaper"].get("y")), pa_text(saved),
                       limits_text(saved),
                       (" Pressure advance was left on during the print: "
                        + "; ".join(left) + ".") if left else ""))
        self.last = {"time": time.time(), "how": how, "problems": problems}
        self._state(ended=self.last["time"], how=how, restored=not problems,
                    problems=problems)
        logging.info(msg)
        try:
            (respond or self.gcode.respond_info)(msg)
        except Exception:
            pass
        return True


def use(ml, gcmd):
    """MOTIONCAL_TOWER_USE X=<band> Y=<band> [SAVE=1]: the console's way to
    the result card's "Use...": the chosen bands' shapers go through
    MOTIONCAL_SHAPER_APPLY (onto the waiting list unless SAVE=1)."""
    plan = plan_load(ml.data_dir)
    try:
        args = result_picks(plan, gcmd.get("X", None), gcmd.get("Y", None))
    except Refused as e:
        raise gcmd.error("MotionCal: %s" % e)
    args["SAVE" if gcmd.get_int("SAVE", 0) else "QUEUE"] = "1"
    ml.gcode.run_script_from_command("MOTIONCAL_SHAPER_APPLY " + " ".join(
        "%s=%s" % kv for kv in sorted(args.items())))
