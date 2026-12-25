# MotionCal - Mechanics tab: lost-steps check
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""lost-steps check (0.43.0). See motioncal/mech/__init__.py for the outside every
module of the Mechanics tab has.

What it does: notes where the X and Y motors stand (the step count the board
keeps for each motor), homes X and Y, returns to the same place and compares.
Homing finds the real position again, so the difference is how far the
toolhead really was from where Klipper thought it was. Then it homes once
more: that second difference shows how well homing itself repeats on this
printer. A shift counts only when it is clearly larger than that and than
TOLERANCE.

At the end of a print (IN_PRINT=1, in the end G-code) nothing here raises an
error while the print is active: an error from a line of the print file ends
the print, and a check must never cost a print. A refusal is a message.
"""
import logging
import os
import re
import time

import numpy as np

from . import MechError
from .. import kinematics, runs

TEST = "stepcheck"
STORE = "mech_steps.json"       # in MotionCal's data folder: the last checks
KEEP = 40                       # checks kept in the store
SHOWN = 10                      # checks handed to the dashboard
TOLERANCE = 0.1                 # mm
Z_HOP = 5.                      # mm
Z_ROOM = 2.                     # mm kept below the top of Z when lifting
Z_SPEED = 10.                   # mm/s (Klipper lowers it to max_z_velocity)
SCATTER_PAST = 5                # earlier checks whose homing scatter counts
CLEAR = 3.                      # "clearly larger": this many times the scatter
SCAN_BYTES = 1 << 20            # of the print file after the command
GT2_MM = 2.                     # tooth pitch of a GT2 belt
END_LINE = "MOTIONCAL_STEP_CHECK IN_PRINT=1"
HOMING = "G28 X Y"

help_STEP_CHECK = ("Lost-steps check: home X and Y again and compare with where "
                   "the motors stood. [IN_PRINT=1] [TOLERANCE=0.1] [Z_HOP=5] "
                   "CONFIRM=1")


# ------------------------------------------------------------------ arithmetic
def to_xy(gradients, deltas):
    """Motor differences (mm of each motor's own travel) as an X and Y
    difference of the toolhead. gradients: {motor: (d motor/dx, d motor/dy)}.
    Cartesian: X is the X motor. CoreXY: the motors are X+Y and X-Y, so
    X = (A + B) / 2 and Y = (A - B) / 2. Solved in general, which also covers
    two motors on one belt."""
    names = sorted(deltas)
    G = np.array([[gradients[n][0], gradients[n][1]] for n in names], dtype=float)
    d = np.array([deltas[n] for n in names], dtype=float)
    xy, _, rank, _ = np.linalg.lstsq(G, d, rcond=None)
    if rank < 2:
        raise MechError("the X and Y motors do not tell X and Y apart on this "
                        "printer")
    return float(xy[0]), float(xy[1])


def fit(size, unit, window):
    """How many whole `unit`s the size is, within `window`; 0 when it is not
    a whole number of them (or less than one)."""
    if not unit or unit <= 0:
        return 0
    n = int(round(abs(size) / unit))
    if n < 1 or abs(abs(size) - n * unit) > window:
        return 0
    return n


def belt_pitch(rotation_distance):
    """2 mm when the rotation distance is a whole number of GT2 teeth (a
    pulley of 10 to 80 teeth), which is what nearly every belt-driven axis
    has. None otherwise (a lead screw, another belt)."""
    try:
        teeth = float(rotation_distance) / GT2_MM
    except (TypeError, ValueError):
        return None
    if 10 <= teeth <= 80 and abs(teeth - round(teeth)) < 1e-6:
        return GT2_MM
    return None


def _mm(v, signed=True):
    v = round(float(v), 2)
    return ("%+.2f" if signed and v else "%.2f") % (v or 0.)


def _plural(n, word, many=None):
    return "%d %s" % (n, word if n == 1 else (many or word + "s"))


DIAGONAL = ("On this printer one motor moves the toolhead along a diagonal, so "
            "one motor's shift shows in X and in Y alike.")


def _jumps(n):
    return ("one jump of four full steps" if n == 1 else
            "%d jumps of four full steps" % n)


def _cause(name, m):
    """What the size of one motor's shift points at, as a rule of thumb."""
    size = abs(m["shift"])
    head = "%s is off by %.2f mm" % (name, size)
    teeth, periods = m.get("teeth") or 0, m.get("periods") or 0
    tail = ""
    steps = ("the motor lost steps. Usual reasons: too much acceleration or "
             "speed, too little motor current, or the toolhead ran into "
             "something (a curled-up part of the print, a clip)")
    belt = ("the belt jumped on a pulley. Check the belt's tension and that "
            "nothing blocked the toolhead")
    if teeth and periods:
        return ("%s. That fits %s (%g mm each on a GT2 belt) and also %s "
                "of the motor (%.2f mm each), so the size does not "
                "tell a jumped belt from lost steps. Rule of thumb: either %s; "
                "or %s.%s" % (head, _plural(teeth, "belt tooth", "belt teeth"),
                              m["tooth_mm"], _jumps(periods), m["full4_mm"], belt,
                              steps, tail))
    if teeth:
        return ("%s, about %s (%g mm each on a GT2 belt). Rule of thumb: %s.%s"
                % (head, _plural(teeth, "belt tooth", "belt teeth"),
                   m["tooth_mm"], belt, tail))
    if periods:
        return ("%s, %s of the motor (four full steps "
                "are %.2f mm here; a motor that loses its place jumps by that "
                "or a multiple). Rule of thumb: %s.%s"
                % (head, _jumps(periods), m["full4_mm"], steps, tail))
    if not m.get("fine"):
        return ("%s. Homing on this printer repeats too coarsely to tell "
                "whether that is a whole number of belt teeth or of four full "
                "steps of the motor.%s" % (head, tail))
    return ("%s. That is neither a whole number of belt teeth nor of four full "
            "steps of the motor. Rule of thumb: something slipped by a free "
            "amount, for example a pulley with a loose set screw, or more than "
            "one thing happened.%s" % (head, tail))


def judge(raw):
    """The result from what a check recorded (meta["stepcheck"]). Plain
    arithmetic, so the analysis of a stored run gives the same answer."""
    motors = raw.get("motors") or {}
    counts = raw.get("counts") or []
    tol = float(raw.get("tolerance") or TOLERANCE)
    out = {"time": raw.get("time"), "in_print": bool(raw.get("in_print")),
           "tolerance": tol, "lift": raw.get("lift"), "state": raw.get("state"),
           "kinematics": raw.get("kinematics"), "notes": list(raw.get("notes") or []),
           "sensorless": raw.get("sensorless") or {}}
    if len(counts) < 2 or not motors:
        out.update(verdict="incomplete", headline="The check did not get as "
                   "far as comparing: %s." % (raw.get("why") or "it was stopped "
                                              "before X and Y were homed again"),
                   cause=[], axes={}, motors={})
        return out
    names = sorted(motors)
    grads = {n: motors[n]["gradient"] for n in names}

    def diff(a, b):
        return {n: (counts[a][n] - counts[b][n]) * motors[n]["step_dist"]
                for n in names}
    m_shift = diff(0, 1)
    shift = dict(zip("xy", to_xy(grads, m_shift)))
    repeated = len(counts) >= 3
    m_scatter = diff(1, 2) if repeated else None
    scatter = dict(zip("xy", (abs(v) for v in to_xy(grads, m_scatter)))) \
        if repeated else None
    past = raw.get("scatter_before") or {}
    axes = {}
    for a in "xy":
        seen = [abs(float(v)) for v in (past.get(a) or [])[-SCATTER_PAST:]]
        if repeated:
            seen.append(scatter[a])
        eff = max(seen) if seen else None
        limit = max(tol, CLEAR * eff) if eff is not None else tol
        size = abs(shift[a])
        state = ("none" if size <= max(tol, eff or 0.) else
                 "shift" if size > limit else "unclear")
        axes[a] = {"shift": round(shift[a], 4), "limit": round(limit, 4),
                   "scatter": round(scatter[a], 4) if repeated else None,
                   "repeat": round(eff, 4) if eff is not None else None,
                   "state": state}
    states = [axes[a]["state"] for a in "xy"]
    verdict = ("shift" if "shift" in states else
               "unclear" if "unclear" in states else "none")
    corexy = kinematics.is_corexy(raw.get("kinematics"))
    mres = {}
    for n in names:
        m = motors[n]
        sc = abs(m_scatter[n]) if repeated else 0.
        # how much of this motor's reading can be homing scatter: the axes'
        # own, through the motor's share of each axis
        noise = sum(abs(grads[n][i]) * (axes[a]["repeat"] or 0.)
                    for i, a in enumerate("xy"))
        noise = max(noise, sc)
        entry = {"shift": round(m_shift[n], 4), "scatter": round(sc, 4),
                 "full4_mm": m.get("full4_mm"), "tooth_mm": m.get("tooth_mm"),
                 "moved": abs(m_shift[n]) > max(tol, CLEAR * noise)}
        units = [u for u in (m.get("full4_mm"), m.get("tooth_mm")) if u]
        fine = True
        for key, unit in (("periods", m.get("full4_mm")), ("teeth", m.get("tooth_mm"))):
            if not unit:
                continue
            window = max(tol, 2 * noise)
            if window > 0.3 * unit:     # homing too coarse for this unit
                window, fine = 0.3 * unit, False
            entry[key] = fit(m_shift[n], unit, window)
        entry["fine"] = fine and bool(units)
        mres[n] = entry
    rep = max(axes[a]["scatter"] for a in "xy") if repeated else None
    sizes = "X %s mm, Y %s mm" % (_mm(axes["x"]["shift"]), _mm(axes["y"]["shift"]))
    how = ("homing repeats to %.2f mm" % rep if rep is not None else
           "homing was not repeated, so how well it repeats is not known")
    cause, nxt = [], []
    if verdict == "none":
        # 0.44.0 (E.md 6): name the repeat the verdict was judged against
        # when it is an earlier check's, larger than this check's own
        judged = max((axes[a]["repeat"] or 0.) for a in "xy")
        if judged > (rep or 0.) + 1e-9 and judged > tol:
            headline = ("Nothing larger than %.2f mm could be seen: homing has "
                        "varied by up to %.2f mm in the last checks, and the "
                        "toolhead was within that of where Klipper thought it "
                        "was (%s; %s this time)." % (judged, judged, sizes, how))
        else:
            headline = ("Nothing lost: the toolhead was where Klipper thought it "
                        "was (%s; %s)." % (sizes, how))
        nxt.append("If the print still shows a shifted layer, the motors and "
                   "belts did not lose their place since the printer was last "
                   "homed: look at whether the part came loose from the bed, "
                   "and at the print file itself.")
    elif verdict == "shift":
        headline = ("Position was lost: the toolhead stood %s away from where "
                    "Klipper thought it was (%s)." % (sizes, how))
        for n in names:
            if mres[n]["moved"]:
                cause.append(_cause(n, mres[n]))
        if corexy and len(cause) == 1:
            cause.append(DIAGONAL)
        if not cause:
            cause.append("The shift is spread over the motors in a way that "
                         "points at no single one.")
        nxt.append("These are rules of thumb: the size of a shift fits a "
                   "cause, it does not prove it. Homing has put the position "
                   "right again, so the next print starts correct.")
    else:
        worst = max(axes[a]["limit"] for a in "xy")
        headline = ("Unclear: %s is more than the tolerance (%.2f mm), but not "
                    "clearly more than homing itself varies on this printer "
                    "(a shift counts above %.2f mm here; %s)."
                    % (sizes, tol, worst, how))
        nxt.append("Run the check again without printing in between: if it "
                   "then reads near zero, the first reading was a small real "
                   "shift; if it keeps reading like this, it is homing scatter.")
    if raw.get("state") == "stopped":
        out["notes"].append("The check was stopped before homing was repeated.")
    elif raw.get("state") == "failed" and raw.get("why"):
        out["notes"].append("The check ended early: %s." % raw["why"])
    out.update(verdict=verdict, headline=headline, cause=cause, next=nxt,
               shift={a: axes[a]["shift"] for a in "xy"},
               scatter={a: axes[a]["scatter"] for a in "xy"} if repeated else None,
               repeat=round(rep, 4) if rep is not None else None,
               axes=axes, motors=mres)
    return out


def summary_lines(res):
    if not res:
        return []
    v = res.get("verdict")
    if v == "incomplete" or not res.get("shift"):
        return ["Lost-steps check: not finished"]
    s = res["shift"]
    signed = v != "none"
    word = {"none": "none", "shift": "position lost", "unclear": "unclear"}[v]
    rep = res.get("repeat")
    return ["Lost-steps check: %s (X %s mm, Y %s mm; %s)" % (
        word, _mm(s["x"] if signed else abs(s["x"]), signed),
        _mm(s["y"] if signed else abs(s["y"]), signed),
        "homing repeats to %.2f mm" % rep if rep is not None else
        "homing not repeated")]


def analyze(run_dir, meta):
    raw = (meta or {}).get(TEST)
    return judge(raw) if raw else None


# ------------------------------------------------------------------ the store
def _store_path(data_dir):
    return os.path.join(data_dir, STORE)


def load(data_dir):
    """The stored checks, oldest first ([] when there are none)."""
    try:
        d = runs.read_json(_store_path(data_dir))
        return [e for e in d.get("checks", []) if isinstance(e, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def entry_of(res, run_id=None):
    """One line of the card's table."""
    s = res.get("shift") or {}
    sc = res.get("scatter") or {}
    return {"time": res.get("time"), "run": run_id, "in_print": res.get("in_print"),
            "verdict": res.get("verdict"), "x": s.get("x"), "y": s.get("y"),
            "scatter_x": sc.get("x"), "scatter_y": sc.get("y"),
            "repeat": res.get("repeat"), "tolerance": res.get("tolerance"),
            "headline": res.get("headline"), "cause": res.get("cause") or [],
            "next": res.get("next") or [], "notes": res.get("notes") or []}


def add(data_dir, entry):
    checks = load(data_dir)
    checks.append(entry)
    runs.write_json(_store_path(data_dir), {"checks": checks[-KEEP:]})
    return checks[-KEEP:]


def _history(ml, force=False):
    """The stored checks, read from the file once and kept in memory. For the
    dashboard no file is read while the printer prints or a test moves it:
    (checks, True) then says that the list is not there yet."""
    got = getattr(ml, "_mech_steps_checks", None)
    if got is None:
        try:
            if not force and ml.web._moving():
                return [], True
        except Exception:
            pass
        got = ml._mech_steps_checks = load(ml.data_dir)
    return got, False


# ------------------------------------------------------------------ the print file
_CLASSIC = re.compile(r"^(?:N\d+\s*)?([GM])\s*0*(\d+)(?:\.\d+)?")
_WORD = re.compile(r"([XYZEF])\s*([-+]?(?:\d+\.?\d*|\.\d+))")


def printing_moves(text, absolute_e=True, last_e=0., enough=3):
    """How many moves in this G-code lay down plastic (a move in X or Y that
    also feeds filament), counted up to `enough`. Retractions and the
    un-retract in place do not count."""
    n = 0
    for line in text.splitlines():
        line = line.split(";", 1)[0].strip().upper()
        m = _CLASSIC.match(line) if line else None
        if not m:
            continue
        code = m.group(1) + m.group(2)
        words = dict(_WORD.findall(line[m.end():]))
        if code == "M82":
            absolute_e = True
        elif code == "M83":
            absolute_e = False
        elif code == "G92":
            if "E" in words:
                last_e = float(words["E"])
            elif not words:
                last_e = 0.
        elif code in ("G0", "G1", "G2", "G3") and "E" in words:
            e = float(words["E"])
            fed = e > last_e + 1e-9 if absolute_e else e > 0.
            if absolute_e:
                last_e = e
            if fed and ("X" in words or "Y" in words):
                n += 1
                if n >= enough:
                    break
    return n


def print_state(ml):
    """"idle", "paused" or "printing", as Klipper's print_stats counts it."""
    stats = ml.printer.lookup_object("print_stats", None)
    state = stats.get_status(ml._now()).get("state") if stats is not None else None
    return state if state in ("printing", "paused") else "idle"


def _file_left(ml):
    """Why this is not the end of the print file ("" when it is): the command
    must come from the file itself, and no printing move may follow it."""
    vsd = ml.printer.lookup_object("virtual_sdcard", None)
    if vsd is None:
        return "Klipper counts a print as active, but there is no print file to look at"
    from_file = getattr(vsd, "is_cmd_from_sd", None)
    if from_file is None or not from_file():
        return ("a print is running and this command did not come from the "
                "print file. During a print the check runs only from the end "
                "G-code")
    try:
        # 0.44.0: Kalico's bleeding edge keeps the print file's path and
        # position in the virtual SD card's G-code provider
        src = vsd
        get = getattr(vsd, "get_gcode_provider", None)
        if get is not None:
            prov = get()
            if prov is not None and hasattr(prov, "file_path"):
                src = prov
        path = src.file_path()
        pos, size = int(src.file_position), int(src.file_size)
    except Exception:
        path = None
    if not path:
        return "MotionCal could not see how much of the print file is left"
    if size - pos > SCAN_BYTES:
        return ("this is the middle of a print (%.0f MB of the print file are "
                "still to come). The line belongs in the end G-code"
                % ((size - pos) / 1e6))
    try:
        with open(path, "rb") as f:
            f.seek(pos)
            text = f.read(SCAN_BYTES + 1).decode("utf-8", "replace")
    except OSError as e:
        return "MotionCal could not read the rest of the print file (%s)" % (e,)
    absolute_e, last_e = True, 0.
    try:
        st = ml.printer.lookup_object("gcode_move").get_status(ml._now())
        absolute_e = bool(st.get("absolute_extrude", True))
        last_e = float(st["gcode_position"][3])
    except Exception:
        pass
    if printing_moves(text, absolute_e, last_e, enough=1):
        return ("this looks like the middle of a print: moves that lay down "
                "plastic follow this line in the print file. The line belongs "
                "in the end G-code, after the last of them")
    return ""


# ------------------------------------------------------------------ what homing does
_Z_NAMES = ("PROBE", "Z_TILT", "QUAD_GANTRY", "MESH", "LEVEL", "SCREWS", "BEACON",
            "CARTOGRAPHER", "TOUCH", "Z_OFFSET", "Z_ENDSTOP", "CALIBRATE",
            "DOCK", "ATTACH")
_PARAM = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(\S*)")


def touches_z(lines, resolve, homing=("G28",), depth=0):
    """Why this G-code may move Z or change where Klipper thinks Z is ("" when
    nothing in it does). resolve(command, params) gives the lines of a macro,
    None for a command that is not a macro."""
    if depth > 6:
        return "macros that call each other too deeply to follow"
    for line in lines:
        line = line.split(";", 1)[0].strip()
        if not line:
            continue
        cmd = line.split()[0].upper()
        rest = line[len(cmd):]
        m = _CLASSIC.match(line.upper())
        code = (m.group(1) + m.group(2)) if m and not re.match(
            r"^[A-Z_]{2,}", cmd) else None
        if cmd in homing or cmd.split(".")[0] == "G28" or code == "G28":
            axes = set(re.findall(r"\b([XYZ])", rest.upper()))
            if "Z" in axes or not axes:
                return "it homes Z (%s)" % line
            continue
        if code in ("G0", "G1", "G2", "G3"):
            if "Z" in dict(_WORD.findall(line.upper()[m.end():])):
                return "it moves Z (%s)" % line
            continue
        params = {k.upper(): v for k, v in _PARAM.findall(rest)}
        if cmd == "SET_KINEMATIC_POSITION":
            if "Z" in params or not ("X" in params or "Y" in params):
                return "it sets the Z position (%s)" % line
            continue
        if cmd == "RESTORE_GCODE_STATE":
            if params.get("MOVE", "0") not in ("0", ""):
                return "it moves back to a saved position (%s)" % line
            continue
        if cmd in ("FORCE_MOVE", "MANUAL_STEPPER", "STEPPER_BUZZ"):
            if "z" in params.get("STEPPER", "z").lower():
                return "it moves a Z motor (%s)" % line
            continue
        try:
            inner = resolve(cmd, params)
        except Exception as e:
            return "the macro %s could not be read (%s)" % (cmd, e)
        if inner is not None:
            why = touches_z(inner, resolve, homing, depth + 1)
            if why:
                return why
            continue
        if code is None and any(w in cmd for w in _Z_NAMES):
            return "it runs %s, which may move Z" % cmd
    return ""


def _quiet(*args, **kwargs):
    return ""


def _render(template, variables, params):
    """The text a G-code template gives for these parameters. Nothing is run:
    the template's actions (messages, errors) are made silent."""
    ctx = dict(variables or {})
    ctx.update(template.create_template_context())
    ctx["params"] = dict(params)
    ctx["rawparams"] = " ".join("%s=%s" % kv if kv[1] else kv[0]
                                for kv in params.items())
    for k in list(ctx):
        if k.startswith("action_"):
            ctx[k] = _quiet
    return template.render(ctx).splitlines()


def homing_plan(ml):
    """What "G28 X Y" does on this printer besides homing X and Y.
    {"macro": homing goes through a macro, "z": why it may touch Z or ""}."""
    printer = ml.printer
    macros = {}
    try:
        for name, obj in printer.lookup_objects("gcode_macro"):
            parts = name.split(None, 1)
            if len(parts) == 2 and hasattr(obj, "template"):
                macros[parts[1].upper()] = obj
    except Exception:
        macros = {}
    override = printer.lookup_object("homing_override", None)
    names = ["G28"] + [str(getattr(m, "rename_existing", None) or "").upper()
                       for m in macros.values()]
    names = tuple(n for n in names if n)

    def resolve(cmd, params):
        m = macros.get(cmd)
        if m is None:
            return None
        return _render(m.template, getattr(m, "variables", None), params)
    asked = {"X": "", "Y": ""}
    out = {"macro": False, "z": ""}
    try:
        if "G28" in macros:
            out["macro"] = True
            lines = resolve("G28", asked)
        elif override is not None and any(
                a in str(getattr(override, "axes", "XYZ")).upper() for a in "XY"):
            out["macro"] = True
            start = list(getattr(override, "start_pos", None) or [None] * 3)
            if len(start) > 2 and start[2] is not None:
                out["z"] = ("it sets the Z position before homing "
                            "(set_position_z in [homing_override])")
                return out
            lines = _render(override.template, None, asked)
        else:
            return out
        out["z"] = touches_z(lines, resolve, names)
    except Exception as e:
        logging.exception("MotionCal: reading the homing macro failed")
        out["z"] = "MotionCal could not read what the homing macro does (%s)" % (e,)
    return out


# ------------------------------------------------------------------ the printer
def _xy_motors(ml, at=None):
    """The motors that move X and Y: {name: (stepper, record)}."""
    th = ml._toolhead()
    pos = list(at if at is not None else th.get_position())[:3]
    steppers = list(th.get_kinematics().get_steppers())
    try:
        grads = kinematics.gradients_from(steppers, pos)
    except kinematics.KinematicsError as e:
        raise MechError("this printer's kinematics are not covered (%s)" % (e,))
    info = (ml.info or {}).get("steppers") or {}
    out = {}
    for s in steppers:
        n = s.get_name()
        g = grads[n]
        if abs(g[0]) < 1e-9 and abs(g[1]) < 1e-9:
            continue
        if abs(g[2]) > 1e-9:
            raise MechError("on this printer %s moves Z as well; the check "
                            "covers printers whose X and Y motors move only "
                            "X and Y" % n)
        st = info.get(n) or info.get(re.sub(r"\d+$", "", n)) or {}
        sd = float(s.get_step_dist())
        ms = st.get("microsteps")
        rd = st.get("rotation_distance")
        out[n] = (s, {"step_dist": sd, "gradient": [g[0], g[1]],
                      "rotation_distance": rd,
                      "full4_mm": round(4. * sd * ms, 6) if ms else
                      st.get("electrical_period_mm"),
                      "tooth_mm": belt_pitch(rd)})
    if len(out) < 2:
        raise MechError("MotionCal found no X and Y motors to compare")
    return out


def _counts(motors):
    return {n: int(s.get_mcu_position()) for n, (s, _) in motors.items()}


def _cannot(ml):
    """Why the check cannot run on this printer ("" when it can)."""
    if ml.info is None:
        return "MotionCal has no printer information yet"
    kin = str(ml.info.get("kinematics") or "").lower()
    if kin in ml.UNSUPPORTED_KIN or "x" not in (ml.info.get("axes") or {}):
        return ("%s printers are not covered: the check needs separate X and "
                "Y axes (Cartesian, CoreXY and similar)" % (kin or "this kind of"))
    if "dual_carriage" in (ml.settings or {}):
        return "printers with two X carriages (IDEX) are not covered"
    try:
        _xy_motors(ml)
    except MechError as e:
        return str(e)
    except Exception as e:
        return "the X and Y motors could not be read (%s)" % (e,)
    return ""


def _sensorless(ml):
    out = {}
    for a in "xy":
        pin = str(((ml.settings or {}).get("stepper_" + a) or {}).get(
            "endstop_pin") or "")
        out[a] = "virtual_endstop" in pin
    return out


def info(ml):
    if ml.info is None:
        raise ValueError("MotionCal has no printer information yet")
    why = _cannot(ml)
    checks, stale = _history(ml)
    out = {"available": not why, "why": why, "end_line": END_LINE,
           "tolerance": TOLERANCE, "z_hop": Z_HOP, "sensorless": _sensorless(ml),
           "history": list(reversed(checks[-SHOWN:])), "stale": stale,
           "motors": {}, "homing_macro": False, "in_print_why": "",
           "homing_z": ""}
    if why:
        return out
    try:
        out["motors"] = {n: rec for n, (_, rec) in _xy_motors(ml).items()}
        plan = homing_plan(ml)
        out["homing_macro"] = plan["macro"]
        if plan["z"]:
            out["homing_z"] = plan["z"]
            out["in_print_why"] = _macro_why(plan["z"])
    except Exception as e:
        logging.exception("MotionCal: lost-steps check info failed")
        out["in_print_why"] = "%s" % (e,)
    return out


def _macro_why(z):
    return ("on this printer homing X and Y goes through a macro, and %s. "
            "With a print on the bed that could drive the nozzle into it, so "
            "the check is not made during a print. Run it from the dashboard "
            "instead, once the print is off the bed and before the motors are "
            "switched off" % z)


def _flag(gcmd, name):
    return str(gcmd.get(name, "0")).strip().lower() not in ("0", "", "false", "no")


def _options(gcmd):
    return {"tolerance": gcmd.get_float("TOLERANCE", TOLERANCE, minval=0.01, maxval=5.),
            "z_hop": gcmd.get_float("Z_HOP", Z_HOP, minval=0., maxval=50.)}


def _homed(ml):
    return ml._toolhead().get_status(ml._now())["homed_axes"]


def _print_refusal(ml, gcmd, state):
    """Why the check is not made now, with a print active ("" = go)."""
    if state == "paused":
        return ("the print is paused. A paused print is the middle of a "
                "print; the check runs from the end G-code")
    if ml.web.task is not None:
        return "MotionCal is running something else (%s)" % ml.web.task
    why = _cannot(ml)
    if why:
        return why
    homed = _homed(ml)
    if not ("x" in homed and "y" in homed):
        return ("X and Y are not homed, so Klipper no longer knows where the "
                "motors should be. Put the line before the motors are "
                "switched off")
    why = _file_left(ml)
    if why:
        return why
    plan = homing_plan(ml)
    if plan["z"]:
        return _macro_why(plan["z"])
    return ""


def command(ml, gcmd):
    """MOTIONCAL_STEP_CHECK [IN_PRINT=1] [TOLERANCE=0.1] [Z_HOP=5] [CONFIRM=1]

    From the dashboard or the console: like every test that moves (homed,
    no print, CONFIRM=1). IN_PRINT=1 is for the end G-code of a print: there
    it runs without CONFIRM, leaves Z lifted, and never raises an error
    while the print is active."""
    in_print = _flag(gcmd, "IN_PRINT")
    try:
        state = print_state(ml)
    except Exception:
        if not in_print:
            raise
        logging.exception("MotionCal: print state not read")
        state = "idle"
    if state == "idle" and in_print:
        # 0.44.0 (finding 16): IN_PRINT=1 stands in an end macro, which may
        # run with no print active (by hand, after a cancel). The line must
        # never stop the macro: every refusal is a message.
        try:
            _idle(ml, gcmd)
        except Exception as e:
            if ml.printer.is_shutdown():
                raise
            ml._msg(gcmd, "lost-steps check not made: %s. The rest of the "
                    "macro goes on." % str(e).replace("MotionCal: ", ""))
        return
    if state == "idle":
        _idle(ml, gcmd)
        return
    # A print is active. From here nothing may raise: an error in a line of
    # the print file ends the print.
    if not in_print:
        ml._msg(gcmd, "lost-steps check not made: a print is active. For the "
                "end G-code of a print the line is: %s" % END_LINE)
        return
    try:
        ml._need_info(gcmd)     # (raises; said as a message below)
        _options(gcmd)
        why = _print_refusal(ml, gcmd, state)
        if why:
            ml._msg(gcmd, "lost-steps check not made: %s. Nothing was moved "
                    "and the print goes on." % why)
            return
        ml._execute(gcmd, [TEST])
    except Exception as e:
        if ml.printer.is_shutdown():
            raise
        logging.exception("MotionCal: lost-steps check in a print")
        try:
            homed = _homed(ml)
            lost = not ("x" in homed and "y" in homed)
        except Exception:
            lost = False
        ml._msg(gcmd, "lost-steps check not made: %s. %s" % (
            str(e).replace("MotionCal: ", ""), NOT_HOMED_AFTER if lost else
            "The rest of the end G-code goes on."))


def _idle(ml, gcmd):
    """No print active: like every test that moves (homed, CONFIRM=1)."""
    ml._need_info(gcmd)
    _options(gcmd)
    why = _cannot(ml)
    if why:
        raise gcmd.error("MotionCal: " + why)
    if ml.web.task is not None:
        raise gcmd.error("MotionCal: refused while %s is running" % ml.web.task)
    if ml._guard(gcmd):
        ml._execute(gcmd, ["drivers", TEST])


# Klipper and Kalico switch every motor off when a home fails, so the printer
# is no longer homed and the next move of the end G-code is refused.
NOT_HOMED_AFTER = ("X and Y are not homed now (Klipper switches the motors off "
                   "after a failed home), so your end G-code will stop with an "
                   "error at its next move, and what comes after that move in "
                   "it does not run. Check that the heaters are off")


COMMANDS = (("STEP_CHECK", command, help_STEP_CHECK),)


def _travel(ml, xyz, speed):
    ml._move([float(v) for v in xyz], float(speed))
    ml._toolhead().wait_moves()


def _home_and_return(ml, start, top, in_print):
    """Home X and Y and come back above the starting point. Returns the Z
    the toolhead is at afterwards."""
    th = ml._toolhead()
    ml.gcode.run_script_from_command(HOMING)
    th.wait_moves()
    homed = _homed(ml)
    if not ("x" in homed and "y" in homed):
        raise MechError("X and Y are not homed after %s" % HOMING)
    z = float(th.get_position()[2])
    if in_print and ("z" not in homed or z < top - 0.01):
        raise _ZMoved("homing moved Z (it is at %.2f mm, the check had lifted "
                      "to %.2f mm). The toolhead was left where homing put it"
                      % (z, top))
    _travel(ml, [start[0], start[1], z], ml.travel_speed)
    return z


class _ZMoved(MechError):
    pass


def run(ml, gcmd, run_dir, center, meta):
    from .. import webapi
    opts = _options(gcmd)
    in_print = _flag(gcmd, "IN_PRINT")
    th = ml._toolhead()
    th.wait_moves()
    start = [float(v) for v in th.get_position()[:3]]
    motors = _xy_motors(ml, start)
    homed = _homed(ml)
    checks, _ = _history(ml, force=True)
    raw = {"time": time.time(), "in_print": in_print, "tolerance": opts["tolerance"],
           "z_hop": opts["z_hop"], "lift": 0., "start": start,
           "kinematics": (ml.info or {}).get("kinematics"),
           "motors": {n: rec for n, (_, rec) in motors.items()},
           "sensorless": _sensorless(ml), "counts": [], "notes": [],
           "scatter_before": {a: [c.get("scatter_" + a) for c in checks
                                  if c.get("scatter_" + a) is not None
                                  ][-SCATTER_PAST:] for a in "xy"},
           "state": "running"}
    meta[TEST] = raw
    zmax = ((ml.info or {}).get("axes") or {}).get("z", {}).get("max")
    lift = 0.
    if "z" in homed and zmax is not None:
        lift = max(0., min(opts["z_hop"], float(zmax) - Z_ROOM - start[2]))
    if lift < 0.05:
        lift = 0.
    top = start[2] + lift
    raw["lift"] = round(lift, 3)
    if lift < opts["z_hop"] - 0.05:
        raw["notes"].append(
            "Z was lifted by %.1f mm instead of %.1f mm: %s."
            % (lift, opts["z_hop"], "Z is not homed" if "z" not in homed else
               "there is no more room below the top of Z"))
    left_alone = False
    try:
        if lift:
            ml._msg(gcmd, "lost-steps check: lifting Z by %.1f mm, then homing "
                    "X and Y twice" % lift)
            _travel(ml, [start[0], start[1], top], Z_SPEED)
        th.wait_moves()
        raw["counts"].append(_counts(motors))
        for k in range(2):
            if k:
                ml._stop_point()
            ml.web.progress(k / 2., "lost-steps check: homing X and Y (%d of 2)"
                            % (k + 1))
            _home_and_return(ml, start, top, in_print)
            raw["counts"].append(_counts(motors))
        raw["state"] = "done"
        if in_print and lift:
            raw["notes"].append("Z was left lifted by %.1f mm, above the print."
                                % lift)
    except webapi.Stopped:
        raw["state"] = "stopped"
        raise
    except _ZMoved as e:
        left_alone = True
        raw["state"], raw["why"] = "failed", str(e)
        raise
    except Exception as e:
        raw["state"], raw["why"] = "failed", "%s" % (e,)
        raise
    finally:
        if not left_alone:
            _put_back(ml, start, top, in_print, raw)
        if len(raw["counts"]) >= 2:
            _report(ml, gcmd, raw, meta)
    return raw


def _put_back(ml, start, top, in_print, raw):
    """Back to where the check began. During a print Z stays lifted: the
    nozzle is not put back onto the print."""
    try:
        th = ml._toolhead()
        th.wait_moves()
        homed = _homed(ml)
        pos = [float(v) for v in th.get_position()[:3]]
        if "x" in homed and "y" in homed:
            if abs(pos[0] - start[0]) > 1e-6 or abs(pos[1] - start[1]) > 1e-6:
                if in_print and pos[2] < top - 0.01:
                    raw["notes"].append("The toolhead was not moved back: Z "
                                        "is lower than the check had lifted it.")
                    return
                _travel(ml, [start[0], start[1], pos[2]], ml.travel_speed)
        else:
            raw["notes"].append("X and Y are not homed, so the toolhead was "
                                "not moved back. Home the printer.")
            return
        if in_print:
            return
        if "z" in homed:
            if abs(pos[2] - top) > 0.01:
                # homing moved Z, or changed what Klipper takes Z to be: the
                # start height no longer means the same place
                raw["notes"].append(
                    "Homing X and Y also changed Z (it is at %.2f mm, the "
                    "check had left it at %.2f mm), so Z was not moved back "
                    "down." % (pos[2], top))
            elif abs(pos[2] - start[2]) > 1e-6:
                _travel(ml, [start[0], start[1], start[2]], Z_SPEED)
        else:
            raw["notes"].append("Z is not homed after homing X and Y, so Z "
                                "was not moved back.")
    except Exception as e:
        logging.exception("MotionCal: lost-steps check: moving back failed")
        raw["notes"].append("Moving back to the starting point failed (%s)." % (e,))


def _report(ml, gcmd, raw, meta):
    """Say the result and keep it for the card's table."""
    try:
        res = judge(raw)
        ml._mech_steps_checks = add(ml.data_dir, entry_of(res, meta.get("run_id")))
        for line in summary_lines(res) + [res["headline"]] + res["cause"] \
                + res["next"] + res["notes"]:
            ml._msg(gcmd, line)
    except Exception:
        logging.exception("MotionCal: lost-steps check: the result was not kept")
