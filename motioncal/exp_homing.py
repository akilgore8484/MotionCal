"""Sensorless homing tuning (0.40.0; reworked after real runs in 0.40.3).

Drivers: the SGTHRS path (TMC2209) and the SGT path (TMC5160, TMC2130,
TMC2240; the last also with SG4_THRS), after Klipper's and Kalico's source.

What it replaces: Klipper's manual procedure (docs/TMC_Drivers.md, "Sensorless
Homing"): set a StallGuard sensitivity with SET_TMC_FIELD, home, push the
carriage back to the middle, repeat, until the highest sensitivity that still
reaches the end of the rail and the lowest that still stops there with one
touch are known, then take a value one third of the way up from the lowest.

How it is done here:

* The axis must already home (by whatever works today), so that the true
  distance to the end of travel is known. Tuning an axis that cannot home yet
  is not part of this version.
* A trial is one homing move toward the end with the trial sensitivity, made
  with Klipper's own homing move (extras/homing.py HomingMove, which also lets
  tmc.py switch the driver into the mode its StallGuard needs), but of
  LIMITED length: the true distance plus a few millimetres. A value that never
  triggers therefore pushes against the frame for those few millimetres
  instead of grinding along the rest of a full homing move.
* Where the move stopped tells what happened:
    early   stopped well before the end: a false trigger, too sensitive
    end     stopped at the end
    late    stopped only after the motor had been pushed past the end by more
            than half an electrical period (four full steps make one period;
            a stalled motor falls back by whole periods, the "click")
    none    no trigger within the move: not sensitive enough
* How far past the end the motor was commanded can only be read relative to
  the stop before it (a motor resting against the frame keeps the lag it
  stopped with and takes it along when it moves away). So "end" against
  "late" is judged against a reference stop: the highest sensitivity that
  does not trigger falsely, which notices the stall first. MotionCal cannot
  hear the axis; that the reference itself stops with one touch is an
  assumption, checked only by its stops agreeing with each other.
* Where the trials are made (0.42.0): the other axis stands at the run's test
  point (mid-travel) unless PARK= puts it elsewhere, and the tuned axis
  starts DIST= before its end, or at the coordinate START=. On a CoreXY both
  motors carry the load of either axis, so the sensitivity that works can
  differ with the place of the other axis; the result says where it was
  found (`place`). Before the closing homing both axes go back to where they
  stand without these options.
* How much the frame is touched, from the real runs (test/web/fixtures/
  homing_0402_*.json; a fifth run, on the Voron 2.4, took 20 like the other
  two there): a search took 20, 20, 50 and 84 trial moves. 9 to 16
  of them stopped early and touched nothing; the others ran into the end of
  travel at homing speed, as an ordinary sensorless home does (every stop
  that is judged needs one, and so does every reference stop). 1 to 18 of
  those stopped late, that is, pushed the motor on by a period or more; none
  failed to trigger. The search gives up after MAX_TRIALS moves (see
  `expect`), which is its only hard bound.
* A late stop is not always a failing value. On the Voron 2.4 the value in
  use (SGT 0) stopped one electrical period late in every try and has homed
  that printer reliably by its owner's report, while the one value that
  stopped cleanly (SGT -1) sat one count from false triggers. A one-value
  window is therefore reported with the value beside it (`beside`).
* A move that fails for any other reason than a Stop ends with the axis
  marked as not homed: no position is guessed. At the end the axis is homed
  again from away from the end, after a pause; on CoreXY the other axis too,
  because motors that skipped against the end shift it.

The search, the classification and the report text are pure functions; the
part that talks to Klipper is `tune`, `command`, `apply` and `info`.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging
import math
import re
import sys

from . import cfgsave

EARLY, WALL, END, LATE, NONE = "early", "wall", "end", "late", "none"
DOC = "Klipper documentation, TMC drivers, \"Sensorless Homing\""


def label_for(field):
    """Always "": the test carries no label from 0.40.3 on. Kept because
    other code imports it, and the key `label` stays in every payload."""
    return ""


class HomingError(Exception):
    pass


# ------------------------------------------------------------------ drivers
# Which register field sets the homing sensitivity, its range, and which way
# is more sensitive. Checked against Klipper's own field tables
# (klippy/extras/tmc2209.py sgthrs 8 bit; tmc2130.py, tmc5160.py, tmc2240.py
# sgt signed 7 bit; tmc2240.py sg4_thrs 8 bit), Klipper's documentation
# ("255 is most sensitive value, 0 is least sensitive" for SGTHRS; "-64 is
# most sensitive value, 63 is least sensitive" for SGT) and the datasheets
# (TMC2209 rev. 1.08: "a stall is signaled with SG_RESULT <= SGTHRS*2";
# TMC2240: SGT "a lower value gives a higher sensitivity", SG4_THRS "a higher
# value makes StallGuard4 more sensitive").
SGT = {"field": "sgt", "name": "SGT", "lo": -64, "hi": 63, "more": -1,
       "engine": "StallGuard2, measured in SpreadCycle"}
SGTHRS = {"field": "sgthrs", "name": "SGTHRS", "lo": 0, "hi": 255, "more": 1,
          "engine": "StallGuard4, measured in StealthChop (Klipper switches "
                    "the driver to it for the homing move)"}
# 0 is left out: Klipper homes a TMC2240 with SGT whenever SG4_THRS is 0
SG4 = {"field": "sg4_thrs", "name": "SG4_THRS", "lo": 1, "hi": 255, "more": 1,
       "engine": "StallGuard4, measured in StealthChop (Klipper switches "
                 "the driver to it for the homing move)"}
STALL = {"tmc2209": SGTHRS, "tmc2130": SGT, "tmc5160": SGT, "tmc2240": SGT}
NO_STALL = {
    "tmc2208": "the TMC2208 family (TMC2208, TMC2224, TMC2225) has no "
               "StallGuard, so it cannot home without a switch",
    "tmc2660": "Klipper has no sensorless-homing endstop for the TMC2660 "
               "(its stall signal is wired as an ordinary endstop pin), so "
               "MotionCal cannot tell the stall from a switch",
    "tmc5262": "Klipper's tmc5262 section has no sensorless-homing endstop",
}
# what TMC autotune calls the same values in its own [autotune_tmc ...]
# sections (its README: with autotune active the driver section's values and
# SET_TMC_FIELD are overridden at every start, so they must be set there)
AUTOTUNE_OPTION = {"sgthrs": "sg4_thrs", "sg4_thrs": "sg4_thrs", "sgt": "sgt"}
KINEMATICS = ("cartesian", "corexy", "limited_cartesian", "limited_corexy")
COREXY = ("corexy", "limited_corexy")
VIRTUAL = re.compile(r"^\s*[\^~!]*\s*(tmc\d+)_(\S+?)\s*:\s*virtual_endstop\s*$",
                     re.I)
NARROW = 5      # Klipper's documentation: a range under about 5 may be unstable
# MotionCal's own choice (0.40.3), not from any document: a window that is not
# narrow is still only "moderate" while the recommended value has fewer than
# this many counts of room to its nearer edge
ROOM = 5
# MotionCal's own choice (0.40.3), not from any document: a stop judged late
# by ONE_PERIOD[0] up to (not including) ONE_PERIOD[1] electrical periods is
# called "one motor step period" late. A stalled motor falls back by whole
# periods (the click), and what is measured on top of a whole number is lag,
# so the clicks of a late stop are counted as the lateness in periods rounded
# to the nearest whole number: one up to 1.5, two or more from there.
ONE_PERIOD = (0.8, 1.5)
# The search's hard bound: Session refuses the move after this many trials and
# the run ends with "gave up". The five real runs took 20, 20, 20, 50 and 84.
MAX_TRIALS = 160
# What the real runs took (REPEATS=3), for the "expect" text; not a limit
MOVES_SEEN = (20, 84)
# The fewest trial moves that stopped early in a real run (9, 11, 11 and 16
# were seen). An early stop is a few millimetres from the start, so it costs
# the pause but next to no travel; the time estimate counts this many so.
EARLY_SEEN = 9
# Seconds per trial move on top of the planned motion and pause. MotionCal's
# own figure from the two timed real runs (Voron 0.2, 2026-12-22): 84 moves in
# 7.7 min and 50 moves in 4.4 min are 5.5 and 5.3 s a move, where the planned
# motion and pause come to 3.8 and 3.7 s. It also carries the homing at the
# end of the run. An estimate, not a specification.
MOVE_OVERHEAD_S = 1.6
# MotionCal's own thresholds for calling a run cold: the bed below BED_COLD
# and no chamber or enclosure sensor at CHAMBER_WARM or more (degrees C)
BED_COLD, CHAMBER_WARM = 40., 35.
# the live driver fields kept with a run (what drivercalc.coolstep_state reads,
# and mres for the speed of the CoolStep threshold)
DRIVER_FIELDS = ("semin", "semax", "seimin", "tcoolthrs", "tpwmthrs", "thigh",
                 "en_pwm_mode", "en_spreadcycle", "mres")
AN002 = ("Trinamic application note AN-002: CoolStep scales the current from "
         "the StallGuard2 load reading, which depends on SGT")
# The error given to a stored result that holds trial moves but neither a
# window nor a reason (see analyze)
BROKE_OFF = ("the test broke off before it finished (Klipper was stopped or "
             "lost power while it ran), so there is no result; run the test "
             "again")
# The shortest start before the end of travel (see least_start): MotionCal's
# own choice of how much travel at homing speed a trial needs before the
# stretch in which a stop counts as "at the end", in electrical periods (four
# full steps each). The cap is the fixed minimum of 0.40.0 to 0.41.0: nothing
# that was accepted then is refused.
RUN_PERIODS = 4.
START_CAP = 10.
SPEED_TOP = 150.        # mm/s: no trial move runs into the end faster than this
SPEED_SPAN = (0.5, 2.)  # times the configured homing_speed


class Scale:
    """A sensitivity field as steps from the least sensitive value (0) to
    the most sensitive (n), whichever way the register counts."""

    def __init__(self, lo, hi, more):
        self.lo, self.hi, self.more = int(lo), int(hi), int(more)
        self.n = self.hi - self.lo

    def value(self, s):
        return self.lo + s if self.more > 0 else self.hi - s

    def index(self, v):
        return int(v) - self.lo if self.more > 0 else self.hi - int(v)


def scale_of(spec):
    return Scale(spec["lo"], spec["hi"], spec["more"])


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ the axis
def axis_plan(settings, info, axis):
    """What tuning an axis involves, from the configuration alone.

    settings: every config section as Klipper parsed it ({section: {option:
    value}}, names in lower case); info: MotionCal's discovery. Returns a
    dict; "tunable" False comes with "reason" in plain words."""
    axis = str(axis).lower()
    name = "stepper_" + axis
    out = {"axis": axis, "stepper": name, "tunable": False, "reason": None,
           "switch": False}
    if axis not in ("x", "y"):
        out["reason"] = "only X and Y can be tuned (homing Z by pushing the " \
                        "nozzle into the bed is not accurate enough)"
        return out
    kin = str((info or {}).get("kinematics") or "").lower()
    out["corexy"] = kin in COREXY
    if kin not in KINEMATICS:
        out["reason"] = "not available for %s kinematics yet" % (kin or "this")
        return out
    sec = (settings or {}).get(name)
    if not sec:
        out["reason"] = "there is no [%s] section" % name
        return out
    pin = str(sec.get("endstop_pin") or "")
    m = VIRTUAL.match(pin)
    if not m:
        out["switch"] = True
        out["reason"] = "this axis homes on a switch (endstop_pin: %s), so " \
                        "there is no sensitivity to tune" % (pin.strip() or "?")
        return out
    driver, on = m.group(1).lower(), m.group(2)
    out["driver"] = driver
    out["section"] = "%s %s" % (driver, on)
    out["driver_stepper"] = on
    if driver in NO_STALL:
        out["reason"] = NO_STALL[driver]
        return out
    spec = STALL.get(driver)
    if spec is None:
        out["reason"] = "MotionCal does not know the %s driver's stall " \
                        "detection" % driver
        return out
    tsec = (settings or {}).get(out["section"]) or {}
    if driver == "tmc2240" and (_num(tsec.get("driver_sg4_thrs")) or 0) > 0:
        spec = SG4
    _fill_spec(out, spec)
    out["configured"] = _num(tsec.get(out["option"]))
    st = ((info or {}).get("steppers") or {}).get(on) or {}
    out["period_mm"] = st.get("electrical_period_mm")
    out["rotation_distance"] = _num(sec.get("rotation_distance"))
    out["homing_speed"] = _num(sec.get("homing_speed"))
    out["homing_retract_dist"] = _num(sec.get("homing_retract_dist"))
    out["position_endstop"] = _num(sec.get("position_endstop"))
    out["position_min"] = _num(sec.get("position_min")) or 0.0
    out["position_max"] = _num(sec.get("position_max"))
    out["run_current"] = _num(tsec.get("run_current"))
    out["run_current_cfg"] = out["run_current"]
    out["current_max"] = out["run_current"]
    out["hold_current"] = _num(tsec.get("hold_current"))
    out["home_current"] = _num(tsec.get("home_current"))
    # Kalico: a sensorless rail only moves off the end by homing_retract_dist,
    # without the second homing move stock Klipper would make
    out["retract_only"] = str(sec.get("use_sensorless_homing")).strip().lower() \
        in ("true", "1", "yes")
    out["macro"] = macro_changes(settings)
    hs = out["homing_speed"]
    if hs:
        out["speed_min"] = SPEED_SPAN[0] * hs
        out["speed_max"] = min(SPEED_SPAN[1] * hs, SPEED_TOP)
    at = "autotune_tmc " + on
    out["autotune"] = at in (settings or {})
    out["autotune_section"] = at if out["autotune"] else None
    out["homing_override"] = "homing_override" in (settings or {})
    out["tunable"] = True
    return out


_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def macro_changes(settings):
    """What the printer's homing macros change before homing, as far as their
    text shows: {"override": bool, "current": [macro names], "accel": [...]}.
    Looks at [homing_override], a [gcode_macro G28] and every macro they call
    (by name, a few levels deep) for SET_TMC_CURRENT and for an acceleration
    change (SET_VELOCITY_LIMIT ... ACCEL, M204). A value set through a
    variable cannot be read; only that the command is there."""
    settings = settings or {}
    macros = {k.split(None, 1)[1].strip().lower(): str(v.get("gcode") or "")
              for k, v in settings.items()
              if k.lower().startswith("gcode_macro ") and isinstance(v, dict)}
    todo = []
    if "homing_override" in settings:
        todo.append(("homing_override",
                     str((settings["homing_override"] or {}).get("gcode") or "")))
    if "g28" in macros:
        todo.append(("gcode_macro G28", macros["g28"]))
    out = {"override": bool(todo), "current": [], "accel": []}
    seen = set()
    depth = 0
    while todo and depth < 4:
        nxt = []
        for name, text in todo:
            up = text.upper()
            if "SET_TMC_CURRENT" in up and name not in out["current"]:
                out["current"].append(name)
            if (re.search(r"SET_VELOCITY_LIMIT[^\n]*ACCEL", up) or
                    re.search(r"(^|\s)M204(\s|$)", up)) and name not in out["accel"]:
                out["accel"].append(name)
            for w in set(_WORD.findall(text.lower())):
                if w in macros and w not in seen and w != "g28":
                    seen.add(w)
                    nxt.append(("gcode_macro " + w, macros[w]))
        todo = nxt
        depth += 1
    return out


def check_inputs(plan, speed=None, current=None):
    """Refuse a test speed or current that could hurt the printer. Raises
    HomingError with the reason in plain words."""
    hs = plan.get("homing_speed")
    if hs and hs > SPEED_TOP:
        raise HomingError(
            "this axis homes at %g mm/s; the test does not drive a carriage "
            "into the end of travel faster than %g mm/s. Lower homing_speed "
            "first" % (hs, SPEED_TOP))
    if speed is not None and hs:
        lo, hi = SPEED_SPAN[0] * hs, min(SPEED_SPAN[1] * hs, SPEED_TOP)
        if not lo - 1e-9 <= speed <= hi + 1e-9:
            raise HomingError(
                "SPEED must be from %g to %g mm/s: half to twice this axis' "
                "homing_speed (%g mm/s), and never above %g mm/s, because "
                "many trial moves run into the end of travel at that speed"
                % (lo, hi, hs, SPEED_TOP))
    top = plan.get("current_max")
    if current is not None and top and current > top * 1.001:
        raise HomingError(
            "CURRENT may not be above the run_current in printer.cfg "
            "(%.2f A): a homing macro lowers the current, it does not raise "
            "it, and a typing slip here would overheat the motors" % top)


def offer_blocks(plan, speed, current, accel, default_accel):
    """Why a result measured under these conditions is not offered for use:
    a list of reasons (empty: it is offered). speed, current and accel are
    what the test used; current and accel None when they were left alone."""
    out = []
    mac = plan.get("macro") or {}
    hs = plan.get("homing_speed")
    if hs and speed is not None and abs(speed - hs) > 0.01:
        out.append("tested at %g mm/s, but the printer homes at %g mm/s: the "
                   "sensitivity that works changes with speed. Set "
                   "homing_speed in printer.cfg, then test again" % (speed, hs))
    real = plan.get("run_current_cfg") or plan.get("run_current")
    hc = plan.get("home_current")
    if hc and real and abs(hc - real) > 0.02 * real:
        real = hc
    if current is None:
        if mac.get("current"):
            out.append("the homing macro changes the motor current (%s), and "
                       "the test ran at the current as it was. Test again "
                       "with the current the macro sets (CURRENT=)"
                       % ", ".join(mac["current"]))
    elif real and abs(current - real) > 0.02 * real and not mac.get("current"):
        out.append("tested at %.2f A, but nothing in printer.cfg shows this "
                   "axis homing at another current than %.2f A" % (current, real))
    if accel is None:
        if mac.get("accel"):
            out.append("the homing macro changes the acceleration (%s), and "
                       "the test ran at %g mm/s². Test again with the "
                       "acceleration the macro sets (ACCEL=)"
                       % (", ".join(mac["accel"]), default_accel))
    elif default_accel and abs(accel - default_accel) > 0.02 * default_accel \
            and not mac.get("accel"):
        out.append("tested at %g mm/s², but nothing in printer.cfg shows this "
                   "axis homing at another acceleration than %g mm/s²"
                   % (accel, default_accel))
    return out


def _fill_spec(out, spec):
    out["field"] = spec["field"]
    out["field_name"] = spec["name"]
    out["option"] = "driver_" + spec["field"]
    out["lo"], out["hi"], out["more"] = spec["lo"], spec["hi"], spec["more"]
    out["engine"] = spec["engine"]
    out["autotune_option"] = AUTOTUNE_OPTION[spec["field"]]
    out["most_sensitive"] = spec["hi"] if spec["more"] > 0 else spec["lo"]
    out["least_sensitive"] = spec["lo"] if spec["more"] > 0 else spec["hi"]


def findings(plan, speed=None, coolstep_speed=None):
    """Settings that Klipper's documentation asks for around sensorless
    homing, as a list of {"level": "ok"|"note"|"warn", "text", "source"}.

    speed: the homing speed of the test (default the configured one);
    coolstep_speed: the speed (mm/s) below which the driver keeps its stall
    signal off (from TCOOLTHRS as read from the driver), when known.
    The CoolStep line (it also carries "topic": "coolstep") follows
    plan["coolstep"], which only a live plan has: acting -> a note, with the
    warning about saving where the homing value is SGT; off or set but unable
    to act -> one "ok" line and no warning. A plan made from the
    configuration alone gets no CoolStep line: what the driver holds is not
    known there."""
    out = []
    if not plan.get("tunable"):
        return out
    name, sec = plan["stepper"], plan["section"]

    def add(level, text, source=DOC):
        out.append({"level": level, "text": text, "source": source})
    retract = plan.get("homing_retract_dist")
    if plan.get("retract_only"):
        if retract:
            add("ok", "[%s] homing_retract_dist is %g: on Kalico a sensorless "
                "axis only moves that far off the end after homing, without "
                "a second homing move, which is what you want." % (name, retract),
                "Kalico source, extras/homing.py (use_sensorless_homing)")
    elif retract:
        add("warn", "[%s] homing_retract_dist is %g; it must be 0 for "
            "sensorless homing. The second homing move it asks for does not "
            "work reliably without a switch and confuses the tuning."
            % (name, retract))
    elif retract is not None:
        add("ok", "[%s] homing_retract_dist is 0, as it should be." % name)
    run, hold = plan.get("run_current"), plan.get("hold_current")
    if run and hold and hold < run - 1e-6:
        add("warn", "[%s] hold_current (%.2f A) is below run_current (%.2f A). "
            "After the stop the current drops while the carriage is pressed "
            "against the end, which lets it move; do not set hold_current on "
            "a motor that homes sensorless." % (sec, hold, run))
    hs, rd = speed or plan.get("homing_speed"), plan.get("rotation_distance")
    if hs and rd:
        want = rd / 2.0
        if hs < want * 0.5:
            add("warn", "The homing speed is %g mm/s. Klipper's starting "
                "point is one motor turn every two seconds, %g mm/s here "
                "(rotation_distance / 2); much slower than that the driver "
                "cannot sense a stall reliably." % (hs, want))
        elif hs > want * 3.0:
            add("note", "The homing speed is %g mm/s, well above Klipper's "
                "starting point of %g mm/s (rotation_distance / 2). Klipper's "
                "documentation says a faster homing speed may widen the "
                "working window; it also hits the frame harder." % (hs, want))
        elif hs > want * 1.5:
            add("ok", "The homing speed (%g mm/s) is %.1f times Klipper's "
                "starting point of %g mm/s (rotation_distance / 2). Klipper's "
                "documentation says a faster homing speed may widen the "
                "working window." % (hs, hs / want, want))
        else:
            add("ok", "The homing speed (%g mm/s) is near Klipper's starting "
                "point of %g mm/s (rotation_distance / 2)." % (hs, want))
    if coolstep_speed and hs and hs < coolstep_speed * 1.05:
        add("warn", "The driver keeps its stall signal switched off below "
            "about %.0f mm/s (its CoolStep threshold, TCOOLTHRS%s), and the "
            "homing speed is %g mm/s: homing this slowly cannot trigger. "
            "Home faster than that or remove the threshold."
            % (coolstep_speed, ", set by TMC autotune" if plan.get("autotune")
               else "", hs),
            "TMC2209 / TMC2240 datasheets: the stall output is enabled above "
            "the TCOOLTHRS velocity")
    if plan.get("autotune"):
        add("note", "TMC autotune is set up for %s. It sets the homing "
            "sensitivity again every time Klipper starts, from %s in "
            "[%s]; a value in [%s] alone would be lost. Use… writes both."
            % (plan["driver_stepper"], plan["autotune_option"],
               plan["autotune_section"], sec), "TMC autotune's own README")
    cool = coolstep_finding(plan.get("coolstep"), plan.get("field"))
    if cool:
        out.append(cool)
    mac = plan.get("macro") or {}
    if mac.get("current"):
        add("warn", "The homing macro changes the motor current "
            "(SET_TMC_CURRENT in %s). Give the test that current (CURRENT=): "
            "a result measured at another current is shown but not offered "
            "for use." % ", ".join(mac["current"]), "printer.cfg")
    if mac.get("accel"):
        add("warn", "The homing macro changes the acceleration (%s). Give "
            "the test that acceleration (ACCEL=): a result measured at "
            "another one is shown but not offered for use."
            % ", ".join(mac["accel"]), "printer.cfg")
    if mac.get("override") and not (mac.get("current") or mac.get("accel")):
        add("note", "This printer homes through a macro ([homing_override] "
            "or a G28 macro). MotionCal found no change of current or "
            "acceleration in it; if it changes the speed or anything else "
            "about the homing move, the result only holds for the conditions "
            "it was measured in.", "printer.cfg")
    if plan.get("corexy"):
        add("note", "CoreXY: both motors move the toolhead on either axis, "
            "so X and Y are tuned one at a time with the other axis parked, "
            "and a change of current or speed on one motor means tuning both "
            "axes again.")
        add("note", "A value fits the place the other axis was parked at: "
            "if your homing moves {a} while {o} is near an end, tune {a} with "
            "{o} parked there, or let your homing move {o} to the middle "
            "first.".format(a=plan["axis"].upper(),
                            o=_other(plan["axis"]).upper()),
            "MotionCal's own advice")
    return out


# ------------------------------------------------------------ where it is tried
def _other(axis):
    return "y" if axis == "x" else "x"


def _mm(v):
    """A position or length for a sentence: at most two decimals."""
    return "%g" % (round(float(v), 2) + 0.)


def least_start(period, speed, accel, margin):
    """The shortest start before the end of travel (mm) that still tells an
    early stop from the end.

    A stop within tolerances()[0] of the end counts as "at the end", so an
    early stop can only be seen on the travel before that. That stretch has
    to hold the acceleration to homing speed and RUN_PERIODS electrical
    periods at that speed. The move ends `margin` past the end and slows down
    before it stops; where the margin is shorter than that, the start is
    moved back by the difference, so that the homing speed is reached at all.
    0.4 mm period, 50 mm/s, 10000 mm/s2: 1 + 1.6 + 0.13 = 2.8 mm. Rounded up
    to a tenth, and never more than START_CAP."""
    ramp = float(speed) ** 2 / (2. * float(accel))
    need = tolerances(period)[0] + RUN_PERIODS * float(period) + max(
        ramp, 2. * ramp - float(margin))
    return min(START_CAP, math.ceil(need * 10. - 1e-6) / 10.)


def default_start(plan):
    """How far from the end a trial starts when nothing is entered (mm)."""
    return min(60., (plan["position_max"] - plan["position_min"]) / 2.)


def check_start(plan, speed, accel, margin, dist=None, start=None):
    """(distance, coordinate) of the start of every trial move, from DIST or
    START (or neither: the default). Raises HomingError in plain words."""
    a = plan["axis"].upper()
    end = plan["position_endstop"]
    sign = 1. if plan["positive_dir"] else -1.
    lo, hi = plan["position_min"], plan["position_max"]
    if dist is not None and start is not None:
        raise HomingError("DIST and START both say where the %s trials begin; "
                          "give one of them" % a)
    if dist is None and start is None:
        dist = default_start(plan)
    else:
        if start is not None:
            if not lo - 1e-6 <= start <= hi + 1e-6:
                raise HomingError("START must be a position on %s from %s to "
                                  "%s" % (a, _mm(lo), _mm(hi)))
            dist = (end - start) * sign
        least = least_start(plan["period_mm"], speed, accel, margin)
        most = max(START_CAP, hi - lo - 5.)
        if not dist >= least - 1e-6:
            raise HomingError(
                "the %s trials would start %s mm before the end of travel; "
                "at least %s mm is needed here (%s %s). A stop within %s mm "
                "of the end counts as reaching it, and before that the "
                "carriage has to get up to %g mm/s and run a little at that "
                "speed, or a value that triggers falsely would not show"
                % (a, _mm(dist), _mm(least), a, _mm(end - sign * least),
                   _mm(tolerances(plan["period_mm"])[0]), speed))
        if not dist <= most + 1e-6:
            raise HomingError(
                "the %s trials would start %s mm before the end of travel; "
                "at most %s mm is possible here (%s %s)"
                % (a, _mm(dist), _mm(most), a, _mm(end - sign * most)))
    at = end - sign * dist
    if not lo - 1e-6 <= at <= hi + 1e-6:
        raise HomingError("the start point %.1f is outside the %s axis" % (at, a))
    return dist, at


def check_park(plan, park):
    """Refuse a parking position the other axis cannot go to."""
    if park is None:
        return
    o, a = _other(plan["axis"]).upper(), plan["axis"].upper()
    lo, hi = plan.get("other_min"), plan.get("other_max")
    if lo is None or hi is None:
        raise HomingError("PARK cannot be used: the limits of the %s axis are "
                          "not known" % o)
    if not lo - 1e-6 <= park <= hi + 1e-6:
        raise HomingError("PARK must be a position on %s from %s to %s: it is "
                          "where %s stands while %s is tuned"
                          % (o, _mm(lo), _mm(hi), o, a))


def place(h):
    """Where a result was measured: {"text", "short", "near" (mm from the
    other axis' nearer end), "advice", "short_run"}, the last two None when
    they do not apply. None for a result stored before 0.42.0."""
    if h.get("park") is None or h.get("start") is None or not h.get("park_axis"):
        return None
    a, o = h["axis"].upper(), h["park_axis"].upper()
    found = not h.get("error") and h.get("recommended") is not None
    lo, hi, near = _num(h.get("park_min")), _num(h.get("park_max")), None
    spot = ""
    if lo is not None and hi is not None:
        near = round(min(h["park"] - lo, hi - h["park"]), 3)
        spot = " (the middle of its travel)" \
            if abs(h["park"] - (lo + hi) / 2.) < 1. else \
            " (%s mm from the nearer end of its travel)" % _mm(near)
    out = {"near": near, "advice": None, "short_run": None,
           "short": "%s at %s, %s from %s" % (o, _mm(h["park"]), a, _mm(h["start"])),
           "text": "%s with %s parked at %s%s; every trial move started at %s "
                   "%s, %s mm before the end." % (
                       "Found" if found else "Tested", o, _mm(h["park"]), spot,
                       a, _mm(h["start"]), _mm(h["distance"]))}
    if found and h.get("corexy"):
        out["advice"] = (
            "The value fits homing %s with %s about there. If your homing "
            "leaves %s somewhere else, tune with %s at that position, or let "
            "your homing move %s here first." % (a, o, o, o, o))
    usual = _num(h.get("usual_distance"))
    if found and usual and h["distance"] < usual - 1e-6:
        out["short_run"] = (
            "Each trial move was only %s mm long, so a value that triggers "
            "falsely further away from the end was not caught. If %s can also "
            "be homed from further away, repeat the test with the usual start "
            "(%s mm before the end) and use a value that worked in both."
            % (_mm(h["distance"]), a, _mm(usual)))
    return out


# ------------------------------------------------------------------ search
def tolerances(period, margin=None):
    """(early, late) in mm: a stop more than `early` short of the end is a
    false trigger; a stop more than `late` past the reference stop means the
    motor was pushed through at least one click."""
    period = float(period)
    return max(1.5 * period, 1.0), 0.5 * period


class Session:
    """The search over sensitivity values.

    trial(value) makes one limited homing move with that register value and
    returns (triggered, delta_mm): whether the endstop triggered within the
    move, and how far from the true end the move stopped (negative: short of
    it; without a trigger: the margin). It must leave the axis ready for the
    next trial. log(dict) is told about every trial."""

    def __init__(self, scale, period, margin, trial, repeats=3, log=None,
                 max_trials=MAX_TRIALS, name="value"):
        self.sc, self.period, self.margin = scale, float(period), float(margin)
        self.trial, self.repeats, self.log = trial, int(repeats), log
        self.max_trials, self.name = max_trials, name
        self.early_tol, self.late_tol = tolerances(period, margin)
        self.trials = []
        self.notes = []
        self.off = None         # lag of the last stop at the end, relative
        self.chain = 0          # to the reference stop; None = unknown
        self.upper = None
        self.top_unsteady = False

    # one move ------------------------------------------------------------
    def _move(self, s, why, mode="plain"):
        """mode "plain": only early / reached the end / no trigger is read;
        "reference": a stop at the end becomes the reference; "judge": a stop
        at the end is told clean (END) from late against the reference."""
        if len(self.trials) >= self.max_trials:
            raise HomingError("gave up after %d trial moves without a clear "
                              "result" % self.max_trials)
        value = self.sc.value(s)
        triggered, delta = self.trial(value)
        delta = float(delta)
        rel = None
        if not triggered:
            kind, self.off = NONE, None
        elif delta < -self.early_tol:
            kind = EARLY                    # no contact: the lag is unchanged
        elif mode == "plain":
            kind, self.off = WALL, None
        elif mode == "reference" or self.off is None:
            kind, rel, mode = END, 0.0, "reference"
            self.off, self.chain = 0.0, 0
        else:
            rel = delta + self.off
            if rel < -self.late_tol:
                # 0.42.0: this stop is short of the last one at the end, so
                # the carriage did not get there. A false trigger close to
                # the end looks like the end by itself, and every move after
                # it then starts further back.
                raise HomingError(
                    "at %s %d the axis stopped %.1f mm short of where it "
                    "stopped the time before, so it triggers before it "
                    "reaches the end. The start is probably too close: start "
                    "further from the end (DIST) and run the test again"
                    % (self.name, value, -rel))
            if rel > self.late_tol:
                kind, self.off = LATE, None
            else:
                kind, self.off = END, rel
                self.chain += 1
        t = {"n": len(self.trials) + 1, "value": value, "kind": kind,
             "delta_mm": round(delta, 4), "why": why,
             "rel_mm": None if rel is None else round(rel, 4),
             "reference": mode == "reference" and kind == END}
        self.trials.append(t)
        if self.log:
            self.log(t)
        return t

    def _reference(self):
        """A stop at the reference value (the upper edge), so that the next
        stop can be told clean from late. The edge is never perfectly sharp:
        when the reference triggers falsely twice, it is lowered by one."""
        early = 0
        for _ in range(8):
            t = self._move(self.upper, "reference", "reference")
            if t["kind"] == END:
                return
            if t["kind"] != EARLY:
                break
            early += 1
            if early >= 2 and self.upper > 0:
                self.upper -= 1
                early = 0
                self.notes.append(
                    "The upper edge was lowered to %s %d during the search: "
                    "the value above it triggered falsely again."
                    % (self.name, self.sc.value(self.upper)))
        raise HomingError(
            "the reference value (%s %d) stopped behaving the same from one "
            "move to the next, so the results cannot be trusted. Check that "
            "nothing binds on the axis and that the motor current and the "
            "homing speed are not too low" % (self.name, self.sc.value(self.upper)))

    def _judge(self, s, why, retry=True):
        """One classified move at s: END, LATE, NONE or EARLY. retry: a
        single false trigger is tried once more (the search); without it
        (0.44.0: the repeats) an early stop counts as it is."""
        kind = None
        for attempt in range(2 if retry else 1):
            if self.off is None or self.chain >= 3:
                self._reference()
            if s > self.upper:
                return EARLY            # the reference was lowered below s
            kind = self._move(s, why, "judge")["kind"]
            if kind != EARLY:
                break                   # a single false trigger: once more
        return kind

    # the phases ----------------------------------------------------------
    def _find_upper(self):
        n = self.sc.n
        top = self._move(n, "most sensitive value")
        if top["kind"] == NONE:
            raise HomingError(
                "the axis did not stop even at the most sensitive value "
                "(%s %d). The driver's stall signal is not reaching Klipper: "
                "check the diag pin wiring and configuration before going on"
                % (self.name, self.sc.value(n)))
        if top["kind"] != EARLY:
            self.notes.append("Even the most sensitive value reached the end "
                              "of travel, so the upper edge of the window is "
                              "the end of the scale.")
            return n
        step = max(1, n // 16)
        hi, lo, s = n, None, n - step
        while lo is None:
            s = max(s, 0)
            if self._move(s, "upper edge, coarse")["kind"] == EARLY:
                hi = s
                if s == 0:
                    raise HomingError(
                        "the axis stops at once at every value, down to the "
                        "least sensitive (%s %d). Something is wrong with the "
                        "diag pin wiring or configuration, or the stall "
                        "signal is inverted" % (self.name, self.sc.value(0)))
                s -= step
            else:
                lo = s
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self._move(mid, "upper edge")["kind"] == EARLY:
                hi = mid
            else:
                lo = mid
        return lo

    def _confirm_upper(self):
        """The upper edge must reach the end `repeats` times in a row; its
        stops become the reference. False when no value works at all."""
        self.off = None
        good = 0
        while good < self.repeats:
            t = self._move(self.upper, "upper edge, repeat",
                           "reference" if self.off is None else "judge")
            if t["kind"] == EARLY:
                self.upper -= 1
                good, self.off = 0, None
                if self.upper < 0:
                    return False
            elif t["kind"] == NONE:
                return False
            else:
                if t["kind"] == LATE:
                    self.top_unsteady = True
                good += 1
        return True

    class _Lowered(Exception):
        """An early stop below the upper edge: the edge is lower."""

    def _lower_upper(self, s):
        """0.44.0 (finding 18): a false trigger at s, below the upper edge,
        means the edge itself lies below s; it is lowered and confirmed
        again, and the lower edge searched from there."""
        if s <= self.upper:
            self.upper = s - 1
            self.notes.append(
                "%s %d triggered falsely during the search for the lower edge, "
                "so the upper edge was lowered below it."
                % (self.name, self.sc.value(s)))
        raise self._Lowered()

    def _find_lower(self):
        while True:
            if self.upper < 0:
                return None
            try:
                return self._find_lower_once()
            except self._Lowered:
                if self.upper < 0 or not self._confirm_upper():
                    return None

    def _find_lower_once(self):
        good, bad, step, s = self.upper, None, 1, self.upper - 1
        while s >= 0:
            k = self._judge(s, "lower edge, coarse")
            if k == END:
                good = s
                step *= 2
                s -= step
            elif k == EARLY:
                self._lower_upper(s)
            else:
                bad = s
                break
        if bad is None and good > 0:
            k = self._judge(0, "lower edge, coarse")
            if k == END:
                good = 0
            elif k == EARLY:
                self._lower_upper(0)
            else:
                bad = 0
        if bad is not None:
            while good - bad > 1:
                mid = (good + bad) // 2
                k = self._judge(mid, "lower edge")
                if k == END:
                    good = mid
                elif k == EARLY:
                    self._lower_upper(mid)
                else:
                    bad = mid
        streak = 0
        while streak < self.repeats:
            if good > self.upper:
                return None
            # an early stop counts here (0.44.0): "every time" means every time
            k = self._judge(good, "lower edge, repeat", retry=False)
            if k == END:
                streak += 1
            elif k == EARLY:
                self._lower_upper(good)
            else:
                good += 1
                streak = 0
        return good

    def run(self):
        self.upper = self._find_upper()
        res = {"upper": None, "lower": None, "recommended": None, "width": None}
        lower = self._find_lower() if self._confirm_upper() else None
        if lower is None or lower > self.upper:
            res["status"] = "empty"
        else:
            rec = lower + int(round((self.upper - lower) / 3.0))
            stops = []
            if rec not in (lower, self.upper):
                fails = 0
                for _ in range(self.repeats):
                    if self._judge(rec, "recommended value, repeat",
                                   retry=False) == END:
                        stops.append(self.trials[-1]["rel_mm"])
                    else:
                        fails += 1
                if fails:
                    self.notes.append(
                        "The recommended value failed %d of %d repeats although "
                        "both edges of the window passed: the stall signal is "
                        "not steady on this axis." % (fails, self.repeats))
                    res["unsteady"] = True
                    res["unsteady_fails"] = fails
                    res["unsteady_of"] = self.repeats
            width = self.upper - lower
            res.update(upper=self.sc.value(self.upper), lower=self.sc.value(lower),
                       recommended=self.sc.value(rec), width=width,
                       values=width + 1,
                       status="narrow" if width < NARROW else "ok")
            if len(stops) > 1:
                m = sum(stops) / len(stops)
                res["repeat_mm"] = round(math.sqrt(sum(
                    (x - m) ** 2 for x in stops) / (len(stops) - 1)), 4)
        if self.top_unsteady:
            self.notes.append(
                "Stops at the most sensitive working value did not agree with "
                "each other (more than half an electrical period apart): the "
                "motor may be clicking there too. Klipper's documentation: if "
                "there is banging or clicking even at the highest working "
                "sensitivity, the homing speed or the motor current may be "
                "too low, or sensorless homing may not suit this axis.")
        res["trials"] = self.trials
        res["notes"] = self.notes
        res["counts"] = counts(self.trials)
        return res


def counts(trials):
    return {k: sum(1 for t in trials if t["kind"] == k)
            for k in (EARLY, WALL, END, LATE, NONE)}


class SimAxis:
    """A model axis for checking the search, and a statement of what the
    search assumes about a real one.

    The model, in steps of sensitivity (see Scale): above `false_above` the
    driver triggers falsely on the way; from `false_above` down to
    `touch_from` it notices the stall on first contact, `lag` electrical
    periods late; below that every step of sensitivity adds `per_step`
    periods of pushing, and below `none_below` it never triggers. A motor
    pushed more than half a period past the point of contact falls back by a
    whole period (a click). A motor that stopped against the frame keeps
    what is left of that push when it moves away, which shifts where the
    next move first makes contact. `jitter` (steps, standard deviation)
    blurs every edge, from a seeded generator."""

    def __init__(self, scale, false_above, touch_from, none_below, period=0.8,
                 margin=3.2, lag=0.2, per_step=0.35, jitter=0.0, seed=1,
                 distance=50.0):
        import random
        self.sc, self.period, self.margin = scale, period, margin
        self.false_above, self.touch_from = false_above, touch_from
        self.none_below = none_below
        self.lag, self.per_step, self.jitter = lag, per_step, jitter
        self.distance = distance
        self.rng = random.Random(seed)
        self.resid = (self.rng.random() - 0.5) * period   # unknown at the start
        self.pushes = 0             # moves that pressed against the frame
        self.clicks = 0
        self.moves = 0

    def _rest(self, over):
        self.clicks += int(over / self.period + 0.5)
        self.resid = (over + self.period / 2.) % self.period - self.period / 2.

    def trial(self, value):
        self.moves += 1
        s = self.sc.index(value) + (self.rng.gauss(0., self.jitter)
                                    if self.jitter else 0.)
        if s > self.false_above:
            return True, -self.distance * (0.4 + 0.6 * self.rng.random())
        self.pushes += 1
        room = self.margin + self.resid
        over = None
        if s >= self.none_below:
            over = (self.lag + max(0., self.touch_from - s) * self.per_step) \
                * self.period
            if over > room:
                over = None
        if over is None:
            self._rest(room)
            return False, self.margin
        delta = over - self.resid
        self._rest(over)
        return True, delta


# ------------------------------------------------------------------ results
def _plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _times(n):
    return {1: "once", 2: "twice"}.get(n, "%d times" % n)


def _value_text(res, value):
    name = res.get("field_name")
    return "%s %d" % (name, value) if name else "%d" % value


def margins(res):
    """{"less", "more"}: how many counts lie between the recommended value
    and the least sensitive working value, and between it and the most
    sensitive one. None when no window was found."""
    rec, lo, up = res.get("recommended"), res.get("lower"), res.get("upper")
    if rec is None or lo is None or up is None:
        return None
    return {"less": abs(int(rec) - int(lo)), "more": abs(int(up) - int(rec))}


def _more_sign(res):
    """+1 when a larger register value is more sensitive, -1 when a smaller
    one is; from the result itself, else from its window, else from its first
    trial (the search starts at the most sensitive value). None: not known."""
    m = res.get("more")
    if m:
        return 1 if m > 0 else -1
    lo, up = res.get("lower"), res.get("upper")
    if lo is not None and up is not None and lo != up:
        return 1 if up > lo else -1
    for t in res.get("trials") or []:
        if lo is not None and t.get("value") != lo:
            return 1 if t["value"] > lo else -1
        break
    return None


def clicks(periods):
    """How many whole electrical periods a late stop was pushed through: the
    lateness in periods rounded to the nearest whole number (a half counts
    up). None when the period is not known. See ONE_PERIOD: the rounding is
    MotionCal's own choice."""
    return None if periods is None else int(periods + 0.5)


def _one_period(periods):
    """A lateness MotionCal calls "one motor step period" (ONE_PERIOD)."""
    return periods is not None and ONE_PERIOD[0] <= periods < ONE_PERIOD[1]


def _late_words(mm, periods, paren=False):
    """"0.40 mm late, one motor step period," or, with paren, "0.40 mm late
    (one motor step period)"; the lateness alone when the period is not
    known. "One" from 0.8 to under 1.5 periods (ONE_PERIOD, MotionCal's own
    choice), and "about one" unless it is within a tenth; "about N motor
    step periods" only from 1.5 up."""
    if periods is None:
        return "%.2f mm late" % mm
    if _one_period(periods):
        what = "%sone motor step period" % ("" if 0.9 <= periods <= 1.1 else "about ")
    elif periods < ONE_PERIOD[0]:
        what = "%.2f of a motor step period" % periods
    else:
        whole = int(periods + 0.5)
        what = "about %s motor step periods" % (
            "%d" % whole if abs(periods - whole) <= 0.1 else "%.1f" % periods)
    return ("%.2f mm late (%s)" if paren else "%.2f mm late, %s,") % (mm, what)


def beside(res):
    """For a narrow window: what the nearest value tried on its less
    sensitive side did, or None.

    A one-value window does not mean every other value fails. The values
    above it trigger falsely; the one below it reached the end but was judged
    late, and a value that stops one step period late every time can be a
    sound setting (it was on the Voron 2.4 this was written after). So that
    value is reported next to the recommended one, with what was measured:
    {"value", "counts" (distance from the window), "trials", "kinds" (one per
    try, in order), "judged" (how many of the tries were told on time from
    late, or triggered early or not at all), "late_mm" (largest lateness
    against the reference stop, None when it never stopped late), "periods"
    (late_mm in electrical periods), "clicks" (periods rounded to a whole
    number), "is_original" (it is the value that was set before the test),
    "alternative", "text"}.

    A stop of kind "wall" was made in plain mode: it reached the end, but was
    never compared with a reference stop, so it is neither on time nor late.
    It is reported as "reached the end (not judged)" and takes no part in
    `alternative`, which is true when every judged try stopped one motor step
    period late (ONE_PERIOD, MotionCal's own band), none triggered early or
    not at all, and the value is next to the window: the case in which the
    text puts it forward as a setting that can be kept.

    The text is stored with the result, so it speaks of "the value set when
    the test ran", never of "now"."""
    if res.get("status") != "narrow" or res.get("lower") is None:
        return None
    more = _more_sign(res)
    trials = res.get("trials") or []
    if more is None or not trials:
        return None
    lower = int(res["lower"])
    below = [t["value"] for t in trials if (t["value"] - lower) * more < 0]
    if not below:
        return None
    value = min(below, key=lambda v: abs(v - lower))
    mine = [t for t in trials if t["value"] == value]
    kinds = [t.get("kind") for t in mine]
    n = len(mine)
    lates = [abs(t["rel_mm"]) for t in mine
             if t.get("kind") == LATE and t.get("rel_mm") is not None]
    late_mm = round(max(lates), 4) if lates else None
    period = _num(res.get("period_mm"))
    periods = round(late_mm / period, 2) if late_mm is not None and period else None
    orig = res.get("original")
    is_original = orig is not None and int(orig) == value
    gap = abs(value - lower)
    rec = int(res["recommended"])
    who = "%d%s" % (value, " (the value set when the test ran)" if is_original else "")
    n_late, n_none, n_early = kinds.count(LATE), kinds.count(NONE), kinds.count(EARLY)
    n_end, n_wall = kinds.count(END), kinds.count(WALL)
    judged = n - n_wall
    all_late = judged > 0 and n_late == judged and len(lates) == n_late
    text = []
    if gap > 1:
        text.append("The nearest less sensitive value that was tried is %d, %d "
                    "counts from the window." % (value, gap))
    if all_late and not n_wall:
        spread = ("%.2f to " % min(lates)) if max(lates) - min(lates) > 0.02 else ""
        text.append("%s reached the end and stopped %s%s in %d of %d tries." % (
            who, spread, _late_words(late_mm, periods), n, n))
    else:
        def often(c):       # "once" is left out when there was one try only
            return "" if n == 1 else " " + _times(c)
        parts = []
        if n_wall:
            parts.append("reached the end%s (not judged: that move only "
                         "checked whether the value triggers before the end)"
                         % often(n_wall))
        if n_end:
            parts.append("stopped at the end on time%s" % often(n_end))
        if n_late and late_mm is not None:
            parts.append("stopped %s%s" % (_late_words(late_mm, periods, True),
                                           often(n_late)))
        elif n_late:
            parts.append("stopped late%s" % often(n_late))
        if n_none:
            parts.append("did not trigger at all%s%s" % (
                often(n_none), (" (the motor pushed against the end for the "
                                "%.1f mm the test allows)" % res["margin"])
                if _num(res.get("margin")) else ""))
        if n_early:
            parts.append("triggered falsely before the end%s" % often(n_early))
        text.append("%s was tried %s: it %s." % (
            who, _times(n), " and ".join(
                [", ".join(parts[:-1]), parts[-1]] if len(parts) > 1 else parts)))
    if not n_early:
        text.append("It did not trigger falsely in this test.")
    # (each lateness rounded as `periods` is, so that the words and the
    # rule cannot disagree at the edge of the band)
    one_period = bool(all_late and period and gap == 1 and all(
        _one_period(round(x / period, 2)) for x in lates))
    if one_period:
        up = int(res["upper"])
        above = [t.get("kind") for t in trials if t["value"] == up + more]
        tried_above = [t.get("kind") for t in trials
                       if (t["value"] - up) * more > 0]
        room = abs(up - rec)
        clean = "%d homes with a single clean touch" % rec
        if room == 0 and EARLY in above:
            edge = "but sits one count from values that trigger falsely"
        elif EARLY in tried_above:
            edge = "but has %s of room before the values that triggered " \
                "falsely" % _plural(room + 1, "count")
        else:
            edge = None     # nothing above the window triggered falsely
        if edge and is_original:
            text.append("If it has been homing reliably for you it is the safer "
                        "of the two: %s %s." % (clean, edge))
        elif edge:
            text.append("Neither value has much room: %s %s, and %d stops one "
                        "step period late." % (clean, edge, value))
        else:
            # (the search starts at the most sensitive value, so with no
            # false trigger above the window the window ends at that value)
            free = "no value triggered falsely in this test" \
                if EARLY not in [t.get("kind") for t in trials] else \
                "no more sensitive value triggered falsely in this test"
            text.append("%s, and %s%s." % (
                clean, free, ". If %d has been homing reliably for you, a stop "
                "one step period late is no reason by itself to change it"
                % value if is_original else
                "; %d stops one step period late" % value))
    elif all_late and periods is not None and periods >= ONE_PERIOD[1]:
        text.append("That is more than one step period: the motor was pushed "
                    "through more than one click, and Klipper's documentation "
                    "asks for a stop with a single touch.")
    return {"value": value, "counts": gap, "trials": n, "kinds": kinds,
            "judged": judged, "late_mm": late_mm, "periods": periods,
            "clicks": clicks(periods), "is_original": is_original,
            "alternative": one_period, "text": " ".join(text)}


def _repeat_stops(res):
    """Where the repeated stops at the recommended value ended, against the
    reference stop (mm): the END stops there whose `why` ends in "repeat"."""
    rec = res.get("recommended")
    if rec is None:
        return []
    return [float(t["rel_mm"]) for t in res.get("trials") or []
            if t.get("value") == rec and t.get("kind") == END
            and t.get("rel_mm") is not None
            and str(t.get("why") or "").endswith("repeat")]


def repeat_range(res):
    """How far apart the repeated stops at the recommended value lie: the
    largest minus the smallest (mm). None with fewer than two stops. This is
    the number behind "lay within ... of each other"; repeat_mm is their
    standard deviation, which is smaller."""
    stops = _repeat_stops(res)
    return round(max(stops) - min(stops), 4) if len(stops) > 1 else None


def repeat_spread(res):
    """(mm, n): how closely the repeated stops at the recommended value agree
    (sample standard deviation of where they stopped against the reference
    stop), and how many stops went into it. (None, n) with fewer than two.

    The search itself only fills repeat_mm when the recommended value lies
    inside the window; on a window of one or two values the repeats were made
    at an edge and are counted here. A reference stop among them counts as 0,
    which is what it is measured as."""
    stops = _repeat_stops(res)
    if len(stops) < 2:
        return None, len(stops)
    m = sum(stops) / len(stops)
    return round(math.sqrt(sum((x - m) ** 2 for x in stops)
                           / (len(stops) - 1)), 4), len(stops)


def thermal(temps):
    """Whether a run was made cold or warm, from the temperatures MotionCal
    stores at the start of every run: {"bed", "chamber", "state", "text",
    "rule", "source"}. The thresholds are MotionCal's own choice."""
    temps = temps if isinstance(temps, dict) else {}
    bed = _num(temps.get("heater_bed"))
    ch = [_num(v) for k, v in temps.items()
          if "chamber" in str(k).lower() or "enclosure" in str(k).lower()]
    ch = [c for c in ch if c is not None]
    chamber = max(ch) if ch else None
    def deg(v, limit):
        # whole degrees, unless rounding would put the reading on the other
        # side of the limit it is judged by (39.9 is not "40")
        text = "%.0f" % v
        return text if (float(text) >= limit) == (v >= limit) else "%.1f" % v
    read = ", ".join(x for x in (
        None if bed is None else "bed %s \u00b0C" % deg(bed, BED_COLD),
        None if chamber is None else "chamber %s \u00b0C"
        % deg(chamber, CHAMBER_WARM)) if x)
    why = ("Stall detection can shift as the motors and the frame warm up")
    if bed is None and chamber is None:
        state = "unknown"
        text = ("No bed or chamber temperature was stored with this run, so "
                "MotionCal cannot tell whether the printer was cold or warm. "
                "%s; make one run cold and one after a long print before you "
                "rely on a narrow or moderate window." % why)
    elif (bed is not None and bed >= BED_COLD) or \
            (chamber is not None and chamber >= CHAMBER_WARM):
        state = "warm"
        text = ("This run was made with the printer warm (%s). %s; make a run "
                "with the printer cold as well and compare the two before you "
                "rely on a narrow or moderate window." % (read, why))
    else:
        state = "cold"
        text = ("This run was made with the printer cold (%s). %s; repeat it "
                "after a long print and tag that run hot before you rely on a "
                "narrow or moderate window." % (read, why))
    return {"bed": bed, "chamber": chamber, "state": state, "text": text,
            "rule": "cold: bed below %g \u00b0C and no chamber or enclosure "
                    "sensor at %g \u00b0C or more (MotionCal's own thresholds)"
                    % (BED_COLD, CHAMBER_WARM),
            "source": "Klipper documentation, TMC drivers, \"Sensorless "
                      "Homing\": stall detection depends on the mechanical "
                      "load, the motor current and the motor temperature"}


def driver_fields_of(h, drivers=None):
    """The live driver fields of a run's motor: as stored with the result
    (0.40.3 on), else from the driver snapshot every run starts with (meta
    "drivers", which runs made by earlier versions have too). None: neither."""
    fl = h.get("driver_fields")
    if isinstance(fl, dict) and fl:
        return fl
    snap = (drivers or {}).get(h.get("driver_stepper")) if isinstance(
        drivers, dict) else None
    out = {}
    for reg in ((snap or {}).get("registers") or {}).values():
        for f, v in ((reg or {}).get("fields") or {}).items():
            if f in DRIVER_FIELDS and isinstance(v, (int, float)):
                out[f] = int(v)
    return out or None


def coolstep_info(h, drivers=None):
    """What CoolStep does on the motor that is being homed: {"state": "off" |
    "idle" | "active" | "unknown", "why", "speed" (mm/s of the motor from
    which it acts; only when active and the threshold is a speed), "speed_to",
    "by" ("TMC autotune" | "printer.cfg" | None), "semin", "affects_saving"
    (a saved homing value changes what CoolStep does: only when it acts and
    the homing value is SGT), "text", "source"}.

    h: a plan or a result (driver, field, period_mm, autotune and the live
    driver_fields). Whether CoolStep can act is drivercalc.coolstep_state's
    answer; nothing is judged here."""
    from . import drivercalc
    dtype = h.get("driver")
    fl = driver_fields_of(h, drivers)
    sgt = h.get("field") == "sgt"
    name = h.get("field_name") or "the homing value"
    out = {"state": "unknown", "why": None, "speed": None, "speed_to": None,
           "by": None, "semin": None, "affects_saving": False}
    src = getattr(drivercalc, "_COOL_SRC", {}).get(dtype) or \
        "MotionCal's reading of the driver's CoolStep settings"
    if not fl:
        out["why"] = "the driver's settings were not stored with this run"
    else:
        state, why = drivercalc.coolstep_state(dtype, fl)
        if state is None:
            why = "the driver reports no CoolStep setting (semin)"
        else:
            out["state"] = state
            out["semin"] = int(fl["semin"])
        out["why"] = why
    state = out["state"]
    if state in ("active", "idle"):
        out["by"] = "TMC autotune" if h.get("autotune") else "printer.cfg"
    if state == "active":
        period = _num(h.get("period_mm"))
        mres = fl.get("mres")
        ms = (256 >> int(mres)) if mres is not None and 0 <= int(mres) <= 8 else 16

        def speed_of(field):
            if not period or fl.get(field) is None:
                return None
            v = drivercalc.threshold_speed(dtype, fl[field], period / 4. / ms, ms,
                                           h.get("driver_clock"))
            return None if v is None else round(v, 2)
        out["speed"] = speed_of("tcoolthrs")
        out["speed_to"] = speed_of("tpwmthrs" if dtype == "tmc2209" else "thigh")
        out["affects_saving"] = sgt
        text = "CoolStep is on for this motor (set by %s) and acts %s." % (
            out["by"], ("from a motor speed of about %.0f mm/s" % out["speed"])
            if out["speed"] else "while the motor turns")
        if sgt:
            text += (" It reads the motor load through SGT, the same value that "
                     "sets the homing sensitivity, so saving a homing value "
                     "changes how far the current is lowered while printing.")
            src = AN002
        else:
            text += (" On this driver the homing value (%s) only sets when a "
                     "stall is reported, so saving it does not change what "
                     "CoolStep does." % name)
    elif state == "off":
        text = "CoolStep is off for this motor (semin 0)."
    elif state == "idle":
        text = "CoolStep is set for this motor (semin %d, by %s) but cannot " \
               "act: %s." % (out["semin"], out["by"], out["why"])
    else:
        # (every state's text begins with "CoolStep": the page tells the
        # CoolStep line from the other findings by that and by "topic")
        text = "CoolStep may or may not act on this motor; MotionCal cannot " \
               "tell: %s." % out["why"]
        if sgt:
            text += (" If it does, it reads the motor load through SGT, the "
                     "same value that sets the homing sensitivity, and saving "
                     "a homing value would change how far the current is "
                     "lowered while printing.")
            src = AN002
    out["text"], out["source"] = text, src
    return out


def coolstep_finding(cool, field=None):
    """The findings line for a CoolStep state (see `findings`), or None."""
    if not cool:
        return None
    state = cool.get("state")
    if state == "unknown" and field != "sgt":
        return None             # nothing to say, and nothing rides on it
    return {"level": "ok" if state in ("off", "idle") else "note",
            "text": cool["text"], "source": cool.get("source"),
            "topic": "coolstep"}


def _move_time(dist, speed, accel):
    """Seconds for a move of dist mm from standstill to standstill."""
    if not dist or not speed or not accel or dist <= 0 or speed <= 0 or accel <= 0:
        return 0.
    if dist >= speed * speed / accel:
        return dist / speed + speed / accel
    return 2. * math.sqrt(dist / accel)


def expect(speed, accel, dist, pause=2.0, back_speed=100., back_accel=3000.,
           repeats=3):
    """How many trial moves and how long: {"moves_typical": [lo, hi],
    "moves_max", "minutes": [lo, hi], "minutes_max", "seconds_per_move",
    "repeats", "text"}.

    moves_typical is what the real runs took (20, 20, 20, 50 and 84, all
    with REPEATS=3),
    not a calculation. moves_max is the search's hard bound, MAX_TRIALS: the
    phases of Session have no smaller bound of their own (the upper edge can
    be lowered one count at a time, and so can the lower edge be raised, at
    up to `repeats` moves and a reference stop each), so the worst case is
    the move at which Session gives up. minutes come from the planned move
    times: back to the start, the pause, the homing move, plus
    MOVE_OVERHEAD_S per move; EARLY_SEEN of the moves are counted without
    travel (they stop a few millimetres from the start). minutes_max counts
    every one of MAX_TRIALS moves in full."""
    lo, hi = MOVES_SEEN
    out = {"moves_typical": [lo, hi], "moves_max": MAX_TRIALS, "minutes": None,
           "minutes_max": None, "seconds_per_move": None, "repeats": int(repeats)}
    text = "Expect %d to %d trial moves (what the real runs so far took)" % (lo, hi)
    if speed and dist:
        per = (_move_time(dist, back_speed, back_accel) + (pause or 0.)
               + _move_time(dist, speed, accel or back_accel) + MOVE_OVERHEAD_S)
        short = (pause or 0.) + MOVE_OVERHEAD_S     # a move that stops early
        out["seconds_per_move"] = round(per, 1)
        out["minutes"] = [
            max(1, int(round(((lo - EARLY_SEEN) * per + EARLY_SEEN * short) / 60.))),
            int(math.ceil(((hi - EARLY_SEEN) * per + EARLY_SEEN * short) / 60.))]
        out["minutes_max"] = int(math.ceil(MAX_TRIALS * per / 60.))
        text += ", about %d to %d minutes with these settings" % tuple(out["minutes"])
    text += "."
    if int(repeats) != 3:
        text += " Those runs made 3 repeats; with %d expect %s moves." % (
            repeats, "more" if repeats > 3 else "fewer")
    text += " The test gives up after %d moves%s if no clear result comes out." % (
        MAX_TRIALS, (" (about %d minutes)" % out["minutes_max"])
        if out["minutes_max"] else "")
    out["text"] = text
    return out


def grade(res):
    """(word, sentence) for a finished search: "none", "narrow" (Klipper's
    rule: a range under about NARROW), "moderate" (MotionCal's own middle
    grade: not narrow, but the recommended value has fewer than ROOM counts
    to its nearer edge) or "comfortable"."""
    st = res.get("status")
    if st == "empty":
        return "none", ("No value both avoids false triggers and stops at the "
                        "end with a single touch. Klipper's documentation: a "
                        "faster homing speed may open a window; a motor "
                        "current that is too low closes it.")
    if res.get("width") is None or res.get("recommended") is None:
        # no window and no reason stored: the search never came to its end
        return "none", _cap(BROKE_OFF) + "."
    n = res["width"] + 1            # how many values work
    lo, up, rec = res.get("lower"), res.get("upper"), res.get("recommended")
    if res.get("unsteady"):
        # 0.44.0 (finding 18): its own grade; such a value is not offered
        return "unsteady", (
            "%d values seemed to work (%d to %d), but the recommended value, "
            "%d, failed %s of its own %s repeats. The stall signal is not "
            "steady on this axis, so no value is offered. Test again; "
            "Klipper's documentation says a faster homing speed may widen "
            "the window." % (n, lo, up, rec,
                             res.get("unsteady_fails", "some"),
                             res.get("unsteady_of", "")))
    m = margins(res)
    doc = ("That is a narrow window: Klipper's documentation says a range "
           "under about %d may give unstable homing, and that a faster homing "
           "speed may widen it." % NARROW)
    if st == "narrow":
        if n > 1:
            return "narrow", ("Only %d values in a row (%d to %d) stopped at "
                              "the end with a single clean touch. %s"
                              % (n, lo, up, doc))
        mine = [t.get("kind") for t in res.get("trials") or []
                if t.get("value") == rec]
        clean = sum(1 for k in mine if k in (END, WALL))
        tries = ""
        if mine:
            # (a "wall" stop reached the end without being judged on time or
            # late, so the count is of tries that reached the end)
            tries = " (it reached the end in %d of %d tries)" % (
                clean, len(mine)) if clean == len(mine) else \
                " (%d of its %d tries reached the end and were not judged " \
                "late)" % (clean, len(mine))
        text = "%s is the one value that stopped at the end with a single " \
               "clean touch every time in this test%s. %s" % (
                   _value_text(res, rec), tries, doc)
        b = res.get("beside") or beside(res)
        # only where the value beside it is put forward as one that can be
        # kept (`alternative`: one step period late in every judged try);
        # after "pushed through more than one click" it would contradict
        if b and b.get("alternative") and b.get("late_mm") is not None:
            text += " The value beside it, %d%s, stopped %.2f mm late: that " \
                    "is not always a failing value." % (
                        b["value"], " (the value set when the test ran)"
                        if b["is_original"] else "", b["late_mm"])
        return "narrow", text
    room = ("%s of room on the less sensitive side and %s on the more "
            "sensitive side" % (_plural(m["less"], "count"),
                                _plural(m["more"], "count"))) if m else None
    # the two ends of the window were found by search and repeated; of the
    # values between them only the recommended one was tried again
    span = "%d to %d: both ends were found by search, the values between " \
        "them were not each tried" % (lo, up)
    if m and min(m["less"], m["more"]) < ROOM:
        return "moderate", (
            "%d values work (%s). The recommended value, %d, has %s. "
            "MotionCal calls that moderate: fewer than %d counts to the "
            "nearer edge (MotionCal's own choice; Klipper's documentation "
            "only gives the rule that a range under about %d may be "
            "unstable). A shift with temperature, motor current or homing "
            "speed could reach that edge, so repeat the test with the printer "
            "hot before you rely on it." % (n, span, rec, room, ROOM, NARROW))
    return "comfortable", (
        "%d values work (%s); the recommended one sits a third of the way up "
        "from the least sensitive of them, as Klipper's documentation "
        "advises.%s" % (n, span, (" It has %s." % room) if room else ""))


def bar(h):
    """The scale as three stretches for drawing, least sensitive first:
    [{"kind", "from", "to"}] in steps (see Scale), plus the marks."""
    sc = Scale(h["lo"], h["hi"], h["more"])
    out = {"n": sc.n, "segments": [], "least": sc.value(0), "most": sc.value(sc.n)}
    if h.get("upper") is None:
        ups = [sc.index(t["value"]) for t in h.get("trials") or []
               if t["kind"] != EARLY]
        edge = max(ups) if ups else 0
        out["segments"] = [{"kind": NONE, "from": 0, "to": edge},
                           {"kind": EARLY, "from": edge, "to": sc.n}]
        return out
    lo, up = sc.index(h["lower"]), sc.index(h["upper"])
    out["segments"] = [{"kind": NONE, "from": 0, "to": lo},
                       {"kind": END, "from": lo, "to": up},
                       {"kind": EARLY, "from": up, "to": sc.n}]
    out["recommended"] = sc.index(h["recommended"])
    if h.get("original") is not None and sc.lo <= h["original"] <= sc.hi:
        out["original"] = sc.index(h["original"])
    return out


def headline(h):
    """The result in one line. The place of the other axis and the start are
    named when they were not the usual ones; otherwise the line is as it
    always was."""
    line = _headline(h)
    if h.get("error"):
        return line
    if h.get("park_set") and h.get("park") is not None:
        line += ", with %s at %s" % (h["park_axis"].upper(), _mm(h["park"]))
    usual = _num(h.get("usual_distance"))
    if usual and abs(h["distance"] - usual) > 0.01:
        line += ", starting %s mm before the end" % _mm(h["distance"])
    return line


def _headline(h):
    ax = h["axis"].upper()
    if h.get("error"):
        return "%s: stopped: %s" % (ax, h["error"])
    if h.get("status") == "empty":
        return "%s: no working value found at %g mm/s" % (ax, h["speed"])
    if h["lower"] == h["upper"]:
        b = h.get("beside") or beside(h)
        did = None
        # judged tries only: a "wall" stop was never told on time from late
        judged = [k for k in b["kinds"] if k != WALL] if b else []
        if judged and judged.count(LATE) == len(judged) \
                and b.get("late_mm") is not None:
            did = "stops %.2f mm late" % b["late_mm"]
        elif b and b["trials"] and b["kinds"].count(NONE) == b["trials"]:
            did = "does not trigger"
        if did:
            return "%s: %s %d homes cleanly; %d%s %s (narrow)" % (
                ax, h["field_name"], h["recommended"], b["value"],
                " (set at test time)" if b["is_original"] else "", did)
        return "%s: %s %d is the one value that homed cleanly every time (narrow)" % (
            ax, h["field_name"], h["recommended"])
    if h.get("unsteady"):
        return ("%s: %s %d not offered (window %d to %d, unsteady: the "
                "recommended value failed %s of %s repeats)" % (
                    ax, h["field_name"], h["recommended"], h["lower"],
                    h["upper"], h.get("unsteady_fails", "some"),
                    h.get("unsteady_of", "its")))
    return "%s: %s %d recommended (works from %d to %d, %s)" % (
        ax, h["field_name"], h["recommended"], h["lower"], h["upper"],
        grade(h)[0])


_OLD_SPEED_WORDS = (
    ("Faster usually widens the working window but hits the frame harder.",
     "Klipper's documentation says a faster homing speed may widen the "
     "working window; it also hits the frame harder."),
    ("; faster than the starting point usually widens the working window.",
     ". Klipper's documentation says a faster homing speed may widen the "
     "working window."))


def _fresh_findings(found, cool, field):
    """A stored findings list with its CoolStep line brought up to what is
    known now: the fixed sentence of 0.40.2 and earlier ("CoolStep, which TMC
    autotune switches on, ...") goes, the line for the state takes its
    place; and the stored speed line no longer says "usually widens"."""
    if found is None:
        return None
    line = coolstep_finding(cool, field)
    out, at = [], None
    for f in found:
        text = str((f or {}).get("text") or "")
        if (f or {}).get("topic") == "coolstep" or \
                "CoolStep, which TMC autotune switches on" in text:
            at = len(out) if at is None else at
            continue
        for was, now in _OLD_SPEED_WORDS:
            # the speed line as stored until 0.40.3 said "usually widens";
            # Klipper's documentation says "may", and on the Voron 2.4 a
            # faster speed did not widen the window
            if was in text:
                f = dict(f, text=text.replace(was, now))
        out.append(f)
    if line:
        if at is None:      # after the TMC autotune note, else at the end
            at = len(out)
            for i, f in enumerate(out):
                if "TMC autotune is set up for" in str(f.get("text") or ""):
                    at = i + 1
        out.insert(at, line)
    return out


def analyze(meta):
    """The homing part of results.json: {axis: result}.

    Everything a result says beyond the trials is worked out here, from the
    trials and the run's meta, so that a run stored by an earlier version
    gets the same fields when it is analysed again: label (always ""),
    thermal, coolstep, findings (CoolStep line refreshed), moves, and for a
    finished search grade, verdict, margins, beside, repeat_mm, repeat_n,
    repeat_range_mm, expect, bar, headline, and `place` where the result
    says where it was measured (0.42.0 on; see place). A result that holds trials but
    neither a status nor an error (the test never came to its end) is given
    the error BROKE_OFF and `broke_off` true."""
    out = {}
    temps = meta.get("temps")
    for axis, h in sorted((meta.get("homing") or {}).items()):
        r = dict(h)
        r["label"] = ""
        r["thermal"] = thermal(temps)
        if place(h):
            r["place"] = place(h)
        r["coolstep"] = coolstep_info(h, meta.get("drivers")) \
            if h.get("field") else None
        if h.get("findings") is not None:
            r["findings"] = _fresh_findings(h["findings"], r["coolstep"],
                                            h.get("field"))
        if h.get("trials") is not None:
            r["moves"] = len(h["trials"])
        if not h.get("error") and h.get("status") is None:
            # finding 11: trials were stored (the run's meta is saved every
            # five trial moves) but neither a result nor a reason: Klipper
            # was stopped or the power went while the test ran
            r["error"] = BROKE_OFF
            r["broke_off"] = True
        if h.get("expect") is None and h.get("speed") and h.get("distance"):
            # a run stored before 0.40.3: the same estimate, with the usual
            # speed and acceleration of the moves back to the start
            r["expect"] = expect(h["speed"], h.get("accel"), h["distance"],
                                 h.get("pause") or 2.0,
                                 repeats=h.get("repeats") or 3)
        if not r.get("error"):
            r["margins"] = margins(h)
            r["beside"] = beside(h)
            if h.get("repeat_mm") is None:
                r["repeat_mm"], r["repeat_n"] = repeat_spread(h)
            else:
                r["repeat_n"] = repeat_spread(h)[1]
            r["repeat_range_mm"] = repeat_range(h)
            r["grade"], r["verdict"] = grade(r)
        if h.get("lo") is not None and h.get("trials") is not None \
                and not r.get("error"):
            r["bar"] = bar(h)
        r["headline"] = headline(r) if h.get("field_name") else (
            "%s: %s" % (axis.upper(), r.get("error")))
        out[axis] = r
    return out or None


SUMMARY = "Sensorless homing "


def summary_lines(exp):
    return [SUMMARY + r["headline"]
            for _, r in sorted(((exp or {}).get("homing") or {}).items())]


def is_current(h):
    """True when a stored homing result carries the fields 0.40.3 added
    (`thermal` on every result, `margins` on every finished one)."""
    return isinstance(h, dict) and "thermal" in h and (
        bool(h.get("error")) or "margins" in h)


def refresh(meta, results):
    """For reading a stored run (the page, History): when the homing part of
    its results was worked out by an earlier version, work it out again from
    the run's meta, which holds every trial move, the temperatures and the
    driver snapshot. Returns a copy of `results` with `experimental.homing`
    and the homing lines of `summary` replaced, or None when there is nothing
    to do or it cannot be done; the stored result is then shown as it is.

    Also covers a run whose homing part is missing because its analysis
    failed (an interrupted run gave "homing: 'width'" until 0.40.2).
    Pure: nothing is written, neither argument is changed."""
    try:
        if not isinstance(meta, dict) or not isinstance(results, dict) \
                or not isinstance(meta.get("homing"), dict) or not meta["homing"]:
            return None
        exp = results.get("experimental")
        exp = exp if isinstance(exp, dict) else {}
        old = exp.get("homing")
        failed = [e for e in exp.get("errors") or []
                  if str(e).startswith("homing:")]
        if isinstance(old, dict) and old:
            if all(is_current(h) for h in old.values()):
                return None
        elif not failed:
            return None
        new = analyze(meta)
        if not new:
            return None
        exp = dict(exp, homing=new)
        if failed:
            left = [e for e in exp.get("errors") or [] if e not in failed]
            if left:
                exp["errors"] = left
            else:
                exp.pop("errors", None)
        out = dict(results, experimental=exp)
        lines, at = [], None
        for i, line in enumerate(results.get("summary") or []):
            if str(line).startswith(SUMMARY):
                at = len(lines) if at is None else at
            else:
                lines.append(line)
        at = len(lines) if at is None else at
        out["summary"] = lines[:at] + summary_lines(exp) + lines[at:]
        out["homing_refreshed"] = True
        return out
    except Exception:
        logging.exception("MotionCal: a stored homing result could not be "
                          "worked out again; it is shown as stored")
        return None


# ------------------------------------------------------------------ Klipper
def _rail(ml, axis):
    kin = ml._toolhead().get_kinematics()
    rails = getattr(kin, "rails", None)
    i = "xyz".index(axis)
    try:
        rail = rails[i]
        first = rail.get_steppers()[0].get_name()
    except Exception:
        raise HomingError("this printer's kinematics do not expose the %s rail "
                          "the way Cartesian and CoreXY do" % axis.upper())
    if first != "stepper_" + axis:
        raise HomingError("the %s rail's motor is %s, not stepper_%s; this "
                          "layout is not supported yet" % (axis.upper(), first, axis))
    return rail


def check_one_endstop(rail, axis):
    """0.44.0: a rail whose second motor has its own (virtual) endstop is
    refused: that motor stops by its own unchanged threshold, and varying
    the first motor's driver alone would mean little."""
    try:
        n = len(rail.get_endstops())
    except Exception:
        n = 1
    if n > 1:
        raise HomingError(
            "the %s rail has %d endstops (a second motor with its own "
            "endstop); MotionCal varies one driver only, so the result would "
            "mean little. This layout is not supported" % (axis.upper(), n))


def _tmc(ml, plan):
    tmc = ml.printer.lookup_object(plan["section"], None)
    fields = getattr(tmc, "fields", None)
    if fields is None:
        raise HomingError("no [%s] driver found" % plan["section"])
    return tmc, fields


def live_plan(ml, axis):
    """axis_plan with what only the running printer knows: the register the
    driver really homes with, its value now, and the homing move's figures."""
    settings = dict(ml.settings or {})
    try:
        settings.update(ml._settings_now())
    except Exception:
        pass
    plan = axis_plan(settings, ml.info, axis)
    if not plan["tunable"]:
        return plan
    try:
        tmc, fields = _tmc(ml, plan)
    except HomingError as e:
        plan.update(tunable=False, reason=str(e))
        return plan
    if plan["driver"] == "tmc2240":
        sg4 = 0
        if fields.lookup_register("sg4_thrs", None) is not None:
            sg4 = int(fields.get_field("sg4_thrs"))
        _fill_spec(plan, SG4 if sg4 else SGT)
    if fields.lookup_register(plan["field"], None) is None:
        plan.update(tunable=False, reason="the [%s] driver has no %s field"
                    % (plan["section"], plan["field_name"]))
        return plan
    plan["now"] = int(fields.get_field(plan["field"]))
    try:
        st = tmc.get_status(ml._now())
        plan["run_current"] = float(st.get("run_current") or plan["run_current"])
        if st.get("hold_current") is not None:
            plan["hold_current"] = float(st["hold_current"])
    except Exception:
        pass
    try:
        rail = _rail(ml, plan["axis"])
        check_one_endstop(rail, plan["axis"])
        hi = rail.get_homing_info()
        lo, up = rail.get_range()
        plan.update(homing_speed=float(hi.speed),
                    homing_retract_dist=float(hi.retract_dist),
                    position_endstop=float(hi.position_endstop),
                    position_min=float(lo), position_max=float(up),
                    positive_dir=bool(hi.positive_dir))
        accel = getattr(hi, "accel", None)      # Kalico: homing_accel
        if accel:
            plan["homing_accel"] = float(accel)
        if getattr(hi, "use_sensorless_homing", None):
            plan["retract_only"] = True
    except HomingError as e:
        plan.update(tunable=False, reason=str(e))
        return plan
    plan["coolstep_speed"] = _coolstep_speed(ml, tmc, fields, plan)
    plan["driver_fields"] = _live_fields(fields)
    try:
        plan["driver_clock"] = float(tmc.mcu_tmc.get_tmc_frequency())
    except Exception:
        plan["driver_clock"] = None
    plan["coolstep"] = coolstep_info(plan)
    # the current may not go above what printer.cfg gives any motor that turns
    tops = [plan.get("run_current_cfg")]
    try:
        for n in _moving_steppers(ml, plan["axis"]):
            drv = (ml.info["steppers"].get(n) or {}).get("driver") or {}
            tops.append(_num((settings.get((drv.get("section") or "").lower())
                              or {}).get("run_current")))
    except Exception:
        pass
    tops = [t for t in tops if t]
    plan["current_max"] = min(tops) if tops else None
    hs = plan["homing_speed"]
    plan["speed_min"] = SPEED_SPAN[0] * hs
    plan["speed_max"] = min(SPEED_SPAN[1] * hs, SPEED_TOP)
    amax = ml._cfg_limits()[1]
    plan["default_accel"] = plan.get("homing_accel") or amax
    # what a run with the default options takes (tune() works it out again
    # from the options it is given)
    plan["usual_distance"] = default_start(plan)
    plan["expect"] = expect(hs, plan["default_accel"], plan["usual_distance"], 2.0,
                            *_back(ml, amax))
    _live_place(ml, plan)
    return plan


def _live_place(ml, plan):
    """What the form and the checks need to know about where the trials are
    made: the other axis, its limits and where it stands by default, and the
    figures of least_start that do not depend on the options."""
    o = _other(plan["axis"])
    lim = ((ml.info or {}).get("axes") or {}).get(o) or {}
    lo, hi = _num(lim.get("min")), _num(lim.get("max"))
    try:
        lo, hi = [float(v) for v in _rail(ml, o).get_range()]
    except Exception:
        pass            # another layout on that axis: discovery's limits stand
    plan.update(other=o, other_min=lo, other_max=hi, park_default=None)
    try:
        plan["park_default"] = float(ml._default_point()["xyz".index(o)])
    except Exception:
        pass
    period = plan.get("period_mm") or 0.
    if period > 0:
        plan["usual_margin"] = min(10., max(3., 4. * period))
        plan["start_base"] = tolerances(period)[0] + RUN_PERIODS * period
        plan["start_cap"] = START_CAP


def _back(ml, amax):
    """(speed, acceleration) of the gentle moves back to the start point."""
    return min(getattr(ml, "travel_speed", None) or 100., 100.), min(amax, 3000.)


def _live_fields(fields):
    """The driver fields kept with a run, as the driver holds them now."""
    out = {}
    for f in DRIVER_FIELDS:
        try:
            if fields.lookup_register(f, None) is not None:
                out[f] = int(fields.get_field(f))
        except Exception:
            pass
    return out


def _coolstep_speed(ml, tmc, fields, plan):
    """The speed (mm/s of this motor) below which the driver keeps its stall
    signal off, from TCOOLTHRS as it is in the driver now; None when there is
    no such limit. The reverse of Klipper's own conversion (tmc.py
    TMCtstepHelper): threshold = clock * step_distance_at_256 / velocity."""
    try:
        if fields.lookup_register("tcoolthrs", None) is None:
            return None
        t = int(fields.get_field("tcoolthrs"))
        if t <= 0 or t >= 0xfffff:
            return None         # 0: Klipper opens it fully for the homing move
        freq = tmc.mcu_tmc.get_tmc_frequency()
        st = ml.info["steppers"][plan["driver_stepper"]]
        step = st["rotation_distance"] / (st["full_steps_per_rotation"]
                                          * st["microsteps"] * st.get("gear_ratio", 1.))
        mres = int(fields.get_field("mres"))
        return float(freq) * (step / (1 << mres)) / t
    except Exception:
        return None


def info(ml):
    """For the dashboard: which axes can be tuned and why not.

    While the printer prints or a test moves it, no file is read (the config
    files for the "set in an included file" check, the waiting list): the
    last answer for those is served, marked stale."""
    if ml.info is None:
        raise ValueError("MotionCal has no printer information yet")
    try:
        moving = bool(ml.web._moving())
    except Exception:
        moving = False
    last = getattr(ml, "_homing_info_last", None) or {}
    out = {"label": "", "axes": {}, "stale": moving,
           "speed_top": SPEED_TOP}
    for axis in ("x", "y"):
        p = live_plan(ml, axis)
        p["findings"] = findings(p, coolstep_speed=p.get("coolstep_speed"))
        p["label"] = ""         # the key stays; there is no label any more
        if p.get("tunable"):
            old = (last.get("axes") or {}).get(axis) or {}
            if moving:
                p["include_conflicts"] = old.get("include_conflicts") or []
                p["queued"] = old.get("queued")
            else:
                try:
                    files = ml._config_files()
                    p["include_conflicts"] = ml._in_includes(
                        files, p["section"], [p["option"]]) + (
                            ml._in_includes(files, p["autotune_section"],
                                            [p["autotune_option"]])
                            if p.get("autotune") else [])
                except Exception:
                    p["include_conflicts"] = []
                queued = [i for i in cfgsave.pending_load(ml.data_dir)
                          if i.get("key") == "homing:" + p["stepper"]]
                p["queued"] = queued[0].get("value") if queued else None
        out["axes"][axis] = p
    if not moving:
        ml._homing_info_last = out
    return out


def _homing_move_class(ml):
    phoming = ml.printer.lookup_object("homing", None)
    mod = sys.modules.get(type(phoming).__module__) if phoming else None
    cls = getattr(mod, "HomingMove", None)
    if cls is None:
        raise HomingError("this Klipper has no homing move MotionCal can use")
    return cls


def _new_homing_move(cls, printer, endstops, toolhead, gcmd):
    try:
        return cls(printer, endstops, toolhead)
    except TypeError:
        return cls(printer, endstops, toolhead, gcmd)   # Kalico (main)


def _set_field(ml, plan, value):
    ml.gcode.run_script_from_command("SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                                     % (plan["driver_stepper"], plan["field"], value))


def _moving_steppers(ml, axis):
    """Names of the motors that turn when this axis moves."""
    kin = ml._toolhead().get_kinematics()
    probe = [0., 0., 0.]
    step = list(probe)
    step["xyz".index(axis)] = 1.
    return [s.get_name() for s in kin.get_steppers()
            if abs(s.calc_position_from_coord(step)
                   - s.calc_position_from_coord(probe)) > 1e-9]


class _Current:
    """The homing current for the trials: Kalico's own home_current where the
    driver section has one, otherwise CURRENT= (as a homing macro would set
    it with SET_TMC_CURRENT), otherwise the run current as it is.

    Making one changes nothing; apply() does, and restore() puts back
    whatever apply() got to before it finished or failed."""

    def __init__(self, ml, axis, rail, plan, want=None):
        self.ml, self.axis, self.rail, self.plan = ml, axis, rail, plan
        self.want = want
        self.before, self.helpers = {}, []
        self.used = None

    def apply(self):
        ml, plan, th = self.ml, self.plan, self.ml._toolhead()
        if self.want is None:
            rails = []
            try:
                rails = list(th.get_active_rails_for_axis(self.axis))
            except Exception:
                rails = [self.rail] if hasattr(self.rail,
                                               "get_tmc_current_helpers") else []
            found = []
            for r in rails:
                try:
                    found += [h for h in r.get_tmc_current_helpers() if h]
                except Exception:
                    pass
            dwell = 0.
            for h in found:
                self.helpers.append(h)      # noted first: restored even if it fails
                dwell = max(dwell, h.set_current_for_homing(
                    th.get_last_move_time(), True) or 0.)
            if dwell:
                th.dwell(dwell)
            hc, rc = plan.get("home_current"), plan.get("run_current")
            if self.helpers and hc and rc and abs(hc - rc) > 0.02 * rc:
                self.used = "%.2f A (home_current)" % hc
            return
        for n in _moving_steppers(ml, self.axis):
            drv = (ml.info["steppers"].get(n) or {}).get("driver") or {}
            tmc = ml.printer.lookup_object(drv.get("section") or "", None)
            if tmc is None:
                continue
            now = float(tmc.get_status(ml._now())["run_current"])
            # put back what printer.cfg asks for when the driver is at it (the
            # driver reports the nearest current it can set, and handing that
            # back can land one step lower); otherwise what it reports
            cfg = None
            try:
                cfg = _num((ml._settings_now().get(drv["section"].lower())
                            or {}).get("run_current"))
            except Exception:
                pass
            self.before[n] = cfg if cfg and abs(cfg - now) <= 0.03 * cfg else now
            ml.gcode.run_script_from_command(
                "SET_TMC_CURRENT STEPPER=%s CURRENT=%.4f" % (n, self.want))
        th.dwell(0.2)
        self.used = "%.2f A (CURRENT=)" % self.want

    def restore(self, meta):
        """Put every current back; each one is tried whatever happened to
        the others. True when all were put back (0.44.1: the caller does not
        home again with a current it could not put back)."""
        th = self.ml._toolhead()
        ok = True
        for h in self.helpers:
            try:
                d = h.set_current_for_homing(th.get_last_move_time(), False)
                if d:
                    th.dwell(d)
            except Exception:
                logging.exception("MotionCal: restoring the run current failed")
                meta["errors"].append("run current not restored; restart Klipper")
                ok = False
        for n, c in self.before.items():
            try:
                self.ml.gcode.run_script_from_command(
                    "SET_TMC_CURRENT STEPPER=%s CURRENT=%.4f" % (n, c))
            except Exception:
                logging.exception("MotionCal: restoring %s current failed", n)
                meta["errors"].append("%s: run current not restored; restart "
                                      "Klipper" % n)
                ok = False
        self.helpers, self.before = [], {}
        return ok


def _options(gcmd, plan, amax):
    """The options of a run, read and checked; the same for the command
    (before anything starts) and the test. Raises HomingError."""
    period = plan.get("period_mm") or 0.
    if not period or period <= 0:
        raise HomingError("the motor's electrical period is unknown")
    o = {"period": period,
         "speed_in": gcmd.get_float("SPEED", None, above=0.),
         "current_in": gcmd.get_float("CURRENT", None, above=0.),
         "accel_in": gcmd.get_float("ACCEL", None, above=50., maxval=amax)}
    check_inputs(plan, o["speed_in"], o["current_in"])
    o["speed"] = plan["homing_speed"] if o["speed_in"] is None else o["speed_in"]
    o["accel"] = plan["default_accel"] if o["accel_in"] is None else o["accel_in"]
    margin_in = gcmd.get_float("MARGIN", None, minval=1., maxval=10.)
    o["margin"] = margin_in if margin_in is not None else \
        min(10., max(3., 4. * period))
    # 0.44.0 (finding 18): a trial move ends MARGIN past the end, from
    # standstill to standstill, so it starts braking speed^2 / (2 accel)
    # before that point. With more braking than MARGIN (less one electrical
    # period) the carriage would meet the end slower than the homing speed
    # it is said to have been measured at.
    brake = o["speed"] ** 2 / (2. * o["accel"]) if o["accel"] > 0 else 0.
    need = brake + period
    o["brake_mm"] = round(brake, 2)
    if need > o["margin"] + 1e-9:
        if margin_in is None and need <= 10.:
            o["margin"] = math.ceil(need * 10.) / 10.
            o["margin_widened"] = True
        else:
            # with MARGIN not given it could have been raised to 10 mm:
            # the ACCEL named is the one that works with that
            m_used = o["margin"] if margin_in is not None else 10.
            least = (o["speed"] ** 2 / (2. * (m_used - period))
                     if m_used > period else None)
            raise HomingError(
                "at %g mm/s with ACCEL=%g mm/s^2 a trial move needs %.1f mm to "
                "brake, plus one electrical period (%.2f mm): more than "
                "MARGIN=%g mm, so the carriage would meet the end of travel "
                "already slowing down and the result would not be the one at "
                "homing speed. %s"
                % (o["speed"], o["accel"], brake, period, o["margin"],
                   ("Give ACCEL=%d or more" % int(math.ceil(least)) if least
                    else "Give a higher ACCEL") +
                   (" or a larger MARGIN (at most 10 mm)" if o["margin"] < 10.
                    else "") + ", or a lower SPEED"))
    o["dist"], o["start"] = check_start(
        plan, o["speed"], o["accel"], o["margin"],
        gcmd.get_float("DIST", None), gcmd.get_float("START", None))
    o["park"] = gcmd.get_float("PARK", None)
    check_park(plan, o["park"])
    return o


def _cap(text):
    return text[:1].upper() + text[1:]


# 0.45.0 (M4): why the position may be lost, for MotionCal's note
LOST_STOP = ("the sensorless homing test was stopped after a trial move")
LOST_BROKE = ("the sensorless homing test broke off")
LOST_FIELD = (
    "the sensorless homing test could not put the stall threshold back")
LOST_CURRENT = (
    "the sensorless homing test could not put the motor current back")
LOST_REHOME = ("homing again after the sensorless homing test failed")
LOST_NO_STOP = ("the stall signal never stopped the axis at the end of travel")


def _unhome(ml, axes, why=None):
    """Mark axes ("x", "xy") as not homed: their position is no longer known
    for certain. Klipper's and Kalico's kinematics have clear_homing_state.
    Where it is missing or fails, NOTHING else is done (0.44.1, review
    R1-8): switching the motors off (M84) would let a belted Z (Voron 2.4)
    sink. The words then say that the axes still show as homed although
    their position is lost; the callers make no further move either way.
    0.45.0 (M4): in both cases MotionCal also notes that the position may
    be lost (mark_position_lost), so that every MotionCal command that moves
    refuses until the axes are homed again, even where Klipper still shows
    them as homed. why: a short reason in words for that note ("a possible
    stall in the rail drag map"). Returns what was done, in words."""
    th = ml._toolhead()
    try:
        th.wait_moves()
    except Exception:
        pass
    names = " and ".join(axes.upper())
    one = len(axes) == 1
    cleared = False
    try:
        kin = th.get_kinematics()
        fn = getattr(kin, "clear_homing_state", None)
        if fn is None:
            raise AttributeError("no clear_homing_state")
        fn(axes)
        left = th.get_status(ml._now()).get("homed_axes", "")
        if any(c in left for c in axes):
            raise ValueError("still homed")
        cleared = True
        return "%s %s no longer marked as homed" % (names, "is" if one else "are")
    except Exception:
        logging.exception("MotionCal: clearing the homed state failed")
        return ("%s still %s as homed, because this Klipper cannot clear that, "
                "but %s position is lost: home %s (G28) before anything moves"
                % (names, "shows" if one else "show", "its" if one else "their",
                   "it" if one else "them"))
    finally:
        mark_position_lost(ml, axes, why, cleared)


def mark_position_lost(ml, axes, why=None, cleared=False):
    """0.45.0 (M4): note on MotionCal (ml.position_lost_set) that the
    position of `axes` may be lost; every MotionCal command that moves then
    refuses until Klipper reports those axes homed or restarts. Use it
    where the position is lost but _unhome is not called (cleared: whether
    Klipper's homed state was cleared). Never raises; True when noted."""
    fn = getattr(ml, "position_lost_set", None)
    if not callable(fn):
        return False
    try:
        fn(axes, why, cleared=cleared)
        return True
    except Exception:
        logging.exception("MotionCal: noting the lost position failed")
        return False


def tune(ml, gcmd, run_dir, center, meta):
    """The test itself, called from MotionCal's run (the toolhead is at
    `center`, the limits are saved and put back by the caller)."""
    from . import webapi
    axis = gcmd.get("AXIS", "").lower()
    plan = live_plan(ml, axis)
    if not plan["tunable"]:
        raise HomingError("%s: %s" % (axis.upper() or "AXIS", plan["reason"]))
    if gcmd.get_int("AT_END", 0):
        raise HomingError(NO_FIRST_TIME)
    th = ml._toolhead()
    a = "xyz".index(axis)
    other = "y" if axis == "x" else "x"
    both = axis + other if plan.get("corexy") else axis
    rail = _rail(ml, axis)
    tmc, fields = _tmc(ml, plan)
    hm_cls = _homing_move_class(ml)
    vmax, amax = ml._cfg_limits()
    end = plan["position_endstop"]
    sign = 1. if plan["positive_dir"] else -1.
    opt = _options(gcmd, plan, amax)
    period, margin = opt["period"], opt["margin"]
    if opt.get("margin_widened"):
        ml._msg(gcmd, "MARGIN raised to %.1f mm: at %g mm/s and %g mm/s^2 a "
                "trial move needs %.1f mm to brake, plus one electrical period, "
                "to meet the end of travel at full speed" % (
                    margin, opt["speed"], opt["accel"], opt["brake_mm"]))
    current_in, accel_in = opt["current_in"], opt["accel_in"]
    speed, accel, default_accel = opt["speed"], opt["accel"], plan["default_accel"]
    dist, start = opt["dist"], opt["start"]
    usual = default_start(plan)
    # where the other axis stands during the trials: PARK, else where the run
    # put it (center), and then it is never moved
    o, park = "xyz".index(other), opt["park"]
    repeats = gcmd.get_int("REPEATS", 3, minval=1, maxval=8)
    pause = gcmd.get_float("PAUSE", 2.0, minval=0.5, maxval=10.)
    original = int(fields.get_field(plan["field"]))
    sc = scale_of(plan)
    back_speed, back_accel = _back(ml, amax)
    exp = expect(speed, accel, dist, pause, back_speed, back_accel, repeats)
    endstops = rail.get_endstops()
    blocks = offer_blocks(plan, speed, current_in, accel_in, default_accel)
    res = dict((k, plan.get(k)) for k in (
        "axis", "stepper", "section", "driver", "driver_stepper", "field",
        "field_name", "option", "lo", "hi", "more", "engine", "autotune",
        "autotune_section", "autotune_option", "corexy"))
    res.update(original=original, speed=speed, accel=accel, distance=dist,
               start=start, usual_distance=usual, park_axis=other,
               park=float(center[o]) if park is None else park,
               park_set=park is not None, park_min=plan.get("other_min"),
               park_max=plan.get("other_max"),
               margin=margin, repeats=repeats, pause=pause, period_mm=period,
               margin_widened=bool(opt.get("margin_widened")),
               brake_mm=opt.get("brake_mm"),
               label="", expect=exp,
               driver_fields=plan.get("driver_fields"),
               driver_clock=plan.get("driver_clock"),
               coolstep=plan.get("coolstep"),
               configured_speed=plan["homing_speed"],
               speed_differs=abs(speed - plan["homing_speed"]) > 0.01,
               not_offered=blocks,
               run_current=plan.get("run_current"), trials=[], notes=[],
               findings=findings(plan, speed, plan.get("coolstep_speed")))
    meta.setdefault("homing", {})[axis] = res
    ml._msg(gcmd, "sensorless homing %s (%s): %s searched from %d (most "
            "sensitive) toward %d, homing at %g mm/s from %g mm before the end%s. "
            "%s Many trial moves run into the end of travel at that speed as a "
            "normal sensorless home does; a value that never triggers pushes "
            "against the frame for %.1f mm. Keep the emergency stop in reach" % (
                axis.upper(), plan["section"], plan["field_name"],
                plan["most_sensitive"], plan["least_sensitive"], speed, dist,
                "" if park is None else ", with %s parked at %s" % (
                    other.upper(), _mm(park)),
                exp["text"], margin))
    for f in res["findings"]:
        if f["level"] == "warn":
            ml._msg(gcmd, "check: " + f["text"])

    def go(i, where):
        """One axis to a coordinate, gently."""
        ml._set_limits(None, back_accel)
        pos = list(th.get_position())
        pos[i] = where
        ml._move(pos[:3], back_speed)
        th.wait_moves()

    parked = [False]

    def to_start():
        """To the start point; before the first trial the other axis goes to
        its parking position, while the tuned one is still away from its end."""
        if park is not None and not parked[0]:
            go(o, park)
            parked[0] = True
        go(a, start)

    def back_out():
        """After the last trial: the tuned axis off its end, at least as far
        as the usual start, then the other axis back to where the run had it.
        The closing homes thus start where they do without PARK, DIST and
        START. Homing from beside the end is also what Kalico answers with a
        second homing move (min_home_dist). And it matters on CoreXY: a motor that skipped has shifted the
        other axis by up to a few millimetres, and beside its end that would
        be too close for its own homing."""
        go(a, end - sign * max(dist, usual))
        if parked[0]:
            go(o, center[o])

    def back_off():
        """0.44.1: the tuned axis alone off its end, as far as the usual
        start, and only when that is not toward the end from where Klipper
        has it (after a trial: resting against the end, or a step-counted
        early stop). The other axis does not move. Returns what was done."""
        here = float(th.get_position()[a])
        target = end - sign * max(dist, usual)
        lim = (ml.info.get("axes") or {}).get(axis) or {}
        lo, hi = lim.get("min"), lim.get("max")
        if sign * (end - target) < sign * (end - here) - 1e-6:
            return "not moved (it stands farther from the end than %s)" % _mm(target)
        if (lo is not None and target < float(lo) - 1e-6) or (
                hi is not None and target > float(hi) + 1e-6):
            return "not moved (%s is outside the axis limits)" % _mm(target)
        go(a, target)
        return "moved off the end to %s" % _mm(target)

    def settle(stops):
        """Stand still for the pause (Klipper's documentation: the driver's
        stall flag needs a couple of seconds) and ask the endstop, which on
        Kalico clears a stale stall state."""
        th.dwell(pause)
        th.wait_moves()
        try:
            pt = th.get_last_move_time()
            for es, _ in stops:
                es.query_endstop(pt)
        except Exception:
            pass

    estimate = [40.]        # for the progress bar only; it grows with the run
    touched = [False]       # a trial has shifted Klipper's idea of the axis

    def trial(value):
        ml._stop_point()
        to_start()
        _set_field(ml, plan, value)
        settle(endstops)
        ml._set_limits(None, accel)
        hmove = _new_homing_move(hm_cls, ml.printer, endstops, th, gcmd)
        pos = list(th.get_position())
        # pretend to stand `margin` further from the end than we do, so the
        # move may run `margin` past the true end and still end inside the
        # axis limits (Klipper's own homing shifts the start the same way).
        # From here until the position is set again below, Klipper's idea of
        # the axis is off on purpose: any failure in between ends with the
        # axis marked as not homed (see the caller), never with a guess.
        shifted = list(pos)
        shifted[a] = pos[a] - sign * margin
        touched[0] = True
        th.set_position(shifted)
        target = list(shifted)
        target[a] = end
        trig = hmove.homing_move(target, speed, probe_pos=True,
                                 triggered=True, check_triggered=False)
        th.wait_moves()
        travel = abs(trig[a] - shifted[a])
        full = abs(end - shifted[a])        # the whole move: distance + margin
        triggered = travel < full - 0.02
        delta = travel - (full - margin)    # against the true end of travel
        now = list(th.get_position())
        if triggered and delta < -tolerances(period)[0]:
            now[a] += sign * margin         # stopped on the way: undo the shift
        else:
            now[a] = end                    # resting against the end of travel
        th.set_position(now)
        return triggered, delta if triggered else margin

    def log(t):
        res["trials"].append(t)
        n = len(res["trials"])
        estimate[0] = max(estimate[0], n + 6.)
        ml.web.progress(min(.98, n / estimate[0]), "%s %s %d: %s" % (
            axis.upper(), plan["field_name"], t["value"], {
                EARLY: "stopped %.1f mm early" % -t["delta_mm"],
                WALL: "reached the end",
                END: "stopped at the end",
                LATE: "stopped %.2f mm late" % (t["rel_mm"] or 0.),
                NONE: "no trigger"}[t["kind"]]))
        if n % 5 == 0:
            ml._save_meta(run_dir, meta)

    current = _Current(ml, axis, rail, plan, current_in)
    done = False
    try:
        current.apply()
        res["current"] = current.used or (
            "%.2f A (run current)" % plan["run_current"]
            if plan.get("run_current") else "the run current")
        sess = Session(sc, period, margin, trial, repeats, log,
                       name=plan["field_name"])
        try:
            out = sess.run()
            out.pop("trials", None)
            res.update(out)
            if out.get("unsteady"):
                blocks.append("the recommended value failed %s of %s repeats"
                              % (out.get("unsteady_fails"),
                                 out.get("unsteady_of")))
        except HomingError as e:
            # an outcome of the search (wiring, no steady reference): it is
            # reported like a result, with the reason
            res.update(error=str(e), notes=sess.notes)
        res["counts"] = counts(res["trials"])
        done = True
    except webapi.Stopped:
        res["counts"] = counts(res["trials"])
        res["error"] = "stopped from the dashboard before it finished"
        if not touched[0]:
            res["after"] = ("No trial move had been made yet, so the printer "
                            "is where it was and still homed")
        elif plan.get("corexy"):
            # the motors may have skipped against the end, which on CoreXY
            # shifts the other axis too: neither position is certain
            res["unhomed"] = _unhome(ml, both, LOST_STOP)
            by_hand = "away from the end by hand" if park is None else \
                "to the middle of both axes by hand"
            res["after"] = (
                "%s (on a CoreXY printer a motor that skipped against the end "
                "shifts the other axis as well). The carriage may be resting "
                "against the end of travel with the motors on: switch the "
                "motors off, move it %s, then home again"
                % (_cap(res["unhomed"]), by_hand))
        else:
            # 0.44.1 (audit S2 S4): the position was inferred from the last
            # stop, never measured by a home: not kept as homed
            res["unhomed"] = _unhome(ml, both, LOST_STOP)
            res["after"] = (
                "%s. The carriage may be resting against the end of travel "
                "with the motors on: move it away from the end, wait a few "
                "seconds, then home again before printing" % _cap(res["unhomed"]))
        ml._msg(gcmd, "sensorless homing %s stopped. %s. %s is put back now"
                % (axis.upper(), res["after"], plan["field_name"]))
        raise
    except Exception as e:
        res["counts"] = counts(res["trials"])
        res["error"] = "the test broke off: %s" % e
        if touched[0]:
            # no guessing where the axis is after a failed move
            res["unhomed"] = _unhome(ml, both, LOST_BROKE)
            res["after"] = ("%s: the printer must be homed again before "
                            "anything else moves" % _cap(res["unhomed"]))
        else:
            res["after"] = ("No trial move had been made yet, so the printer "
                            "is where it was and still homed")
        ml._msg(gcmd, "sensorless homing %s broke off (%s). %s" % (
            axis.upper(), e, res["after"]))
        raise
    finally:
        restored = False
        for attempt in range(2):
            # 0.44.0 (finding 18): one more try when the write fails.
            # 0.45.0: a failed wait no longer skips the write itself
            try:
                th.wait_moves()
            except Exception:
                logging.exception("MotionCal: waiting before restoring %s "
                                  "failed", plan["field_name"])
            try:
                _set_field(ml, plan, original)
                if int(fields.get_field(plan["field"])) != original:
                    raise HomingError("read back another value")
                restored = True
                break
            except Exception:
                logging.exception("MotionCal: restoring %s failed (try %d)",
                                  plan["field_name"], attempt + 1)
        if not restored:
            # on every way out (normal end, Stop, error): homing with the
            # value left in the driver could push the carriage into the
            # frame, so the axes are marked not homed and it is said
            res["restored"] = False
            meta["errors"].append("%s %s NOT restored to %d; restart Klipper"
                                  % (plan["section"], plan["field_name"], original))
            unhomed = None
            if touched[0]:
                try:
                    unhomed = res["unhomed"] = _unhome(ml, both, LOST_FIELD)
                except Exception:
                    logging.exception("MotionCal: marking the axes not homed failed")
            res["after"] = (
                "%s %s could NOT be put back to %d, so the closing home was not "
                "made.%s Restart Klipper (FIRMWARE_RESTART) to load the driver "
                "settings from printer.cfg before homing" % (
                    plan["section"], plan["field_name"], original,
                    (" " + _cap(unhomed) + ".") if unhomed else ""))
            try:
                ml._msg(gcmd, "sensorless homing %s: %s NOT restored to %d. %s"
                        % (axis.upper(), plan["field_name"], original,
                           res["after"]))
            except Exception:
                logging.exception("MotionCal: message not sent")
        current_ok = current.restore(meta)
    if not restored:
        res["rehomed"] = False
        meta["warnings"].append(res["after"])
        return res
    if not current_ok:
        # 0.44.1: homing with a motor current that could not be put back
        # (a lower test current stalls sooner) could stop short and take
        # the wrong place for the end: no closing home, no move
        res["rehomed"] = False
        res["restored_current"] = False
        unhomed = _unhome(ml, both, LOST_CURRENT) if touched[0] else None
        if unhomed:
            res["unhomed"] = unhomed
        res["after"] = (
            "The motor current could not be put back, so the closing home "
            "was not made.%s Restart Klipper (FIRMWARE_RESTART) to load the "
            "currents from printer.cfg before homing" % (
                (" " + _cap(unhomed) + ".") if unhomed else ""))
        meta["warnings"].append(res["after"])
        ml._msg(gcmd, "sensorless homing %s: %s" % (axis.upper(), res["after"]))
        return res
    kinds = [t.get("kind") for t in res["trials"]]
    if touched[0] and not any(k in (WALL, END, LATE) for k in kinds):
        # 0.44.1 (audit S2 D1): no trial ever stopped at the end of travel
        # on the stall signal. Either it never came (a home would run into
        # the frame for its whole length) or it came at once every time (a
        # home would stop where it starts and take that for the end). Either
        # way the closing home would be the fault this test just found, so
        # it is not made.
        return _no_closing_home(ml, gcmd, res, meta, kinds, both, plan,
                                original, lambda: back_off(), axis)
    # Leave the printer with a true position: home the way that worked
    # before. As a trial does first: away from the end, a pause, the endstop
    # asked, so that homing neither starts pressed against the frame nor
    # trips over a stall flag left by the last trial. On CoreXY the other
    # axis is homed too: motors that skipped against the end shift it.
    try:
        back_out()
        settle(endstops)
        ml._set_limits(None, accel)
        ml.gcode.run_script_from_command("G28 %s" % axis.upper())
        ml._set_limits(None, back_accel)
        pos = list(th.get_position())
        pos[a] = center[a]
        ml._move(pos[:3], back_speed)
        th.wait_moves()
        res["rehomed"] = axis.upper()
        if plan.get("corexy"):
            try:
                stops = _rail(ml, other).get_endstops()
            except HomingError:
                stops = []
            settle(stops)
            ml._set_limits(None, accel)
            ml.gcode.run_script_from_command("G28 %s" % other.upper())
            ml._set_limits(None, back_accel)
            pos = list(th.get_position())
            pos[o] = center[o]
            ml._move(pos[:3], back_speed)
            th.wait_moves()
            res["rehomed"] = "%s and %s" % (axis.upper(), other.upper())
    except webapi.Stopped:
        raise
    except Exception as e:
        res["rehomed"] = False
        res["unhomed"] = _unhome(ml, both, LOST_REHOME)
        res["after"] = ("Homing again after the test failed (%s). %s: move the "
                        "carriage away from the end and home before anything "
                        "else moves" % (e, _cap(res["unhomed"])))
        meta["warnings"].append(res["after"])
        ml._msg(gcmd, "warning: " + res["after"])
    if res.get("error"):
        ml._msg(gcmd, "sensorless homing %s: no result: %s. %s restored to %d; "
                "nothing was changed in printer.cfg" % (
                    axis.upper(), res["error"], plan["field_name"], original))
    else:
        ml._msg(gcmd, "sensorless homing %s. %s %s restored to %d; nothing was "
                "changed in printer.cfg" % (headline(res), grade(res)[1],
                                            plan["field_name"], original))
        spot = place(res)
        if spot and (park is not None or dist < usual - 1e-6):
            ml._msg(gcmd, " ".join(x for x in (
                spot["text"], spot["advice"], spot["short_run"]) if x))
        near = beside(res)
        if near:
            ml._msg(gcmd, "the value beside it: " + near["text"])
        for b in blocks:
            ml._msg(gcmd, "not offered for use: " + b)
    return res


NO_STALL_STOP = (
    "No trial stopped at the end of travel on the stall signal (%s), so "
    "MotionCal did not home again: %s. %s The %s was %s. Check the wiring "
    "from the driver's diag pin to the board, the diag pin and "
    "virtual_endstop in the driver and stepper sections, the jumper for "
    "the diag pin and the driver itself, then home")
NO_TRIGGER_WHY = ("the signal never came, so a normal home would run into "
                  "the frame for its whole length without stopping")
AT_ONCE_WHY = ("the signal came at once every time, so a normal home would "
               "stop where it starts and take that place for the end of "
               "travel")


def _no_closing_home(ml, gcmd, res, meta, kinds, both, plan, original,
                     back_off, axis):
    """The end of tune() when the stall signal never stopped the axis at the
    end in any trial (0.44.1, audit S2 D1): no closing home; the tuned axis
    backs off only where that moves away from the end; the axes are marked
    not homed; what to check is said."""
    if kinds and all(k == EARLY for k in kinds):
        what, why = "it stopped at once every time", AT_ONCE_WHY
    elif kinds and all(k == NONE for k in kinds):
        what, why = "no trigger at all", NO_TRIGGER_WHY
    else:
        what = "it came at once at some values and never at the others"
        why = ("a normal home could stop where it starts or run into the "
               "frame without stopping")
    try:
        moved = back_off()
    except Exception as e:
        logging.exception("MotionCal: backing off after the search failed")
        moved = "not moved (%s)" % e
    res["rehomed"] = False
    res["unhomed"] = _unhome(ml, both, LOST_NO_STOP)
    res["no_stall_stop"] = True
    res["after"] = NO_STALL_STOP % (what, why, _cap(res["unhomed"]) + ".",
                                    "carriage", moved)
    meta["warnings"].append(res["after"])
    ml._msg(gcmd, "sensorless homing %s: %s. %s restored to %d; nothing was "
            "changed in printer.cfg. %s" % (
                axis.upper(), ("no result: " + res["error"]) if res.get("error")
                else headline(res), plan["field_name"], original, res["after"]))
    return res


NO_FIRST_TIME = ("first-time setup is not part of this version; the axis must "
                 "already home")


def command(ml, gcmd):
    """MOTIONCAL_TUNE_HOMING AXIS=X|Y [REPEATS=3] [PARK=] [DIST= | START=]
    [SPEED=] [ACCEL=] [CURRENT=] [MARGIN=] [PAUSE=] CONFIRM=1

    PARK: where the other axis stands during the trials (its coordinate).
    DIST or START: where every trial move begins, as a distance from the end
    of travel or as a coordinate of the tuned axis."""
    ml._need_info(gcmd)
    axis = gcmd.get("AXIS", "").lower()
    if axis not in ("x", "y"):
        raise gcmd.error("MotionCal: AXIS must be X or Y")
    if gcmd.get_int("AT_END", 0):
        raise gcmd.error("MotionCal: " + NO_FIRST_TIME)
    plan = live_plan(ml, axis)
    if not plan["tunable"]:
        raise gcmd.error("MotionCal: %s cannot be tuned: %s" % (axis.upper(),
                                                                plan["reason"]))
    try:
        opt = _options(gcmd, plan, ml._cfg_limits()[1])
    except HomingError as e:
        raise gcmd.error("MotionCal: %s; nothing was started" % e)
    if not gcmd.get_int("CONFIRM", 0):
        ml._guard(gcmd, moves=False)
        ml._msg(gcmd, "this test drives the %s carriage into the end of its "
                "travel on purpose: %d to %d trial moves in the real runs so "
                "far (it gives up after %d), many of which reach "
                "the end at homing speed as a normal sensorless home does, to "
                "find the %s value at which the driver notices. A value that "
                "is not sensitive enough pushes against the frame for a few "
                "millimetres, and the motor may click. Stay at the printer "
                "with the emergency "
                "stop in reach, make sure the carriage can reach its end "
                "freely, then repeat the command with CONFIRM=1 (the printer "
                "must be homed, by the homing that works today)%s"
                % (axis.upper(), MOVES_SEEN[0], MOVES_SEEN[1], MAX_TRIALS,
                   plan["field_name"], "" if opt["park"] is None else
                   ". %s is moved to %s first and stays there during the trials"
                   % (_other(axis).upper(), _mm(opt["park"]))))
        return
    # 0.44.1 (audit S2 S3): also refused when the command waited behind
    # another test (typed while it ran, started minutes later)
    from . import exp_stealth
    exp_stealth.refuse_if_busy(ml, gcmd)
    th = ml._toolhead()
    if not all(c in th.get_status(ml._now())["homed_axes"] for c in "xyz"):
        raise gcmd.error("MotionCal: home all axes first (G28). This test "
                         "tunes an axis whose sensorless homing already works")
    if ml._guard(gcmd):
        ml._execute(gcmd, ["drivers", "homing"])


# ------------------------------------------------------------------ saving
def _targets(ml, plan, value):
    """{section: {option: value}} a saved value has to go to."""
    want = {plan["section"]: {plan["option"]: int(value)}}
    if plan.get("autotune") and _autotune_live(ml, plan["autotune_section"]):
        want[plan["autotune_section"]] = {plan["autotune_option"]: int(value)}
    return want


def _autotune_live(ml, section):
    """0.44.0 (finding 5, helper A): False when [section] is no longer in the
    config files (switched off, waiting for the restart): a value saved for it
    would bring the section back in the SAVE_CONFIG block with only that
    option, and autotune then stops Klipper from starting."""
    try:
        import os
        from . import cfgsave
        files = [f for f in ml._config_files() if os.path.isfile(f)]
        return not files or bool(cfgsave.find_section(files, section))
    except Exception:
        return True


def apply(ml, gcmd):
    """MOTIONCAL_HOMING_APPLY AXIS= VALUE= [TESTED_AT=] [QUEUE=1 | SAVE=1]
    [REQ=]

    TESTED_AT: the homing speed (mm/s) the value was measured at. The
    dashboard sends it with a value from a test result; the command then
    refuses when the axis homes at another speed now (homing_speed changed
    since the test), for the reason a result measured at another speed is
    not offered: the sensitivity that works changes with speed."""
    ml._apply_guard(gcmd)
    axis = gcmd.get("AXIS", "").lower()
    plan = live_plan(ml, axis) if axis in ("x", "y") else {"tunable": False,
                                                           "reason": "AXIS must be X or Y"}
    if not plan["tunable"]:
        raise gcmd.error("MotionCal: %s; nothing changed" % plan["reason"])
    value = gcmd.get_int("VALUE", minval=plan["lo"], maxval=plan["hi"])
    tested = gcmd.get_float("TESTED_AT", None, above=0.)
    hs = plan.get("homing_speed")
    if tested is not None and hs and abs(tested - hs) > 0.01:
        raise gcmd.error(
            "MotionCal: tested at %g mm/s, but the printer homes at %g mm/s: "
            "the sensitivity that works changes with speed. Set homing_speed "
            "in printer.cfg, then test again; nothing changed" % (tested, hs))
    save = bool(gcmd.get_int("SAVE", 0))
    queue = bool(gcmd.get_int("QUEUE", 0)) and not save
    want = _targets(ml, plan, value)
    if save or queue:
        files = ml._config_files()
        clash = []
        for sec, opts in want.items():
            clash += ml._in_includes(files, sec, list(opts))
        if clash:
            raise gcmd.error("MotionCal: %s set in an included file; SAVE_CONFIG "
                             "cannot override that; nothing changed" % ", ".join(clash))
    title = "%s homing sensitivity: %s %d" % (axis.upper(), plan["field_name"], value)
    notes = ["also written to [%s] %s, because TMC autotune sets the driver at "
             "every start" % (plan["autotune_section"], plan["autotune_option"])
             ] if plan.get("autotune") else []
    rec = cfgsave.begin(ml.data_dir, "homing", gcmd.get("REQ", ""), want, save,
                        title, notes)

    def fail(message):
        cfgsave.finish(ml.data_dir, rec, cfgsave.FAILED, (), message)
        ml._cfg_cache = None
        return gcmd.error("MotionCal: %s NOT %s. %s" % (
            title, "saved" if save else "changed", message))
    tmc, fields = _tmc(ml, plan)
    before = int(fields.get_field(plan["field"]))

    def undo(message):
        # 0.44.1 (review R2-5): the earlier value goes back; if it cannot,
        # it is kept in the recovery list and said
        try:
            _set_field(ml, plan, before)
            return fail(message + " The earlier value %d was put back." % before)
        except Exception as e:
            logging.exception("MotionCal: putting %s back failed", plan["field_name"])
            from . import exp_stealth
            t = "%s homing sensitivity %s" % (axis.upper(), plan["field_name"])
            return fail(message + exp_stealth.note_undo_failed(
                ml, "homing:" + plan["stepper"], "homing", t,
                {"key": "homing:" + plan["stepper"], "kind": "homing",
                 "axis": axis, "stepper": plan["stepper"], "before": before,
                 "driver_stepper": plan["driver_stepper"], "field": plan["field"],
                 "title": t}, "could not put back %d (%s)" % (before, e)))
    try:
        _set_field(ml, plan, value)
    except Exception as e:
        raise undo("Klipper refused the setting: %s." % e)
    got = int(fields.get_field(plan["field"]))
    if got != value:
        raise undo("The driver reports %s %d after the change." % (plan["field_name"], got))
    # 0.44.1 (audit S2 W1): fields.get_field is Klipper's record of the
    # value it last sent to the driver, not a register read
    ml._msg(gcmd, "%s now (as Klipper last sent it to the driver)" % title)
    from . import exp_stealth
    exp_stealth.note_driver_change(ml, plan["driver_stepper"], {plan["field"]: before},
                                   {plan["field"]: got}, [plan["field"]], save or queue)
    now = {plan["section"]: {plan["option"]: got}}
    if not save:
        if queue:
            cfgsave.pending_add(ml.data_dir, {
                "key": "homing:" + plan["stepper"], "kind": "homing",
                "axis": axis, "stepper": plan["stepper"], "value": value,
                "before": before, "driver_stepper": plan["driver_stepper"],
                "field": plan["field"], "want": want, "title": title})
            ml._pending_cache = None
        cfgsave.finish(ml.data_dir, rec, cfgsave.APPLIED, now=now, queued=queue)
        ml._cfg_cache = None
        ml._msg(gcmd, "in use now and waiting to be saved" if queue
                else "applied until the next restart (not saved)")
        return
    from . import incsave           # an included file's value is written there
    cfg = incsave.stage(ml)
    for sec, opts in want.items():
        for opt, v in opts.items():
            cfg.set(sec, opt, str(v))
    cfgsave.finish(ml.data_dir, rec, cfgsave.SAVING)
    ml._cfg_cache = None
    ml._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts" % title)
    try:
        incsave.commit(ml, gcmd)
    except Exception as e:
        raise fail("SAVE_CONFIG refused: %s. The setting is in use until the "
                   "next restart." % e)


def pending_commit(ml, item):
    """One waiting 'homing' item at the common save: hands its values to
    SAVE_CONFIG and returns {section: {option: value}} for the read-back."""
    from . import incsave
    cfg = incsave.stage(ml)
    want = item.get("want") or {}
    for sec, opts in want.items():
        for opt, v in opts.items():
            cfg.set(sec, opt, str(v))
    return want


def pending_discard(ml, item):
    """Put a waiting 'homing' item back as it was."""
    if item.get("before") is None:
        raise ValueError("the earlier value is unknown")
    ml.gcode.run_script_from_command(
        "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
        % (item["driver_stepper"], item["field"], int(item["before"])))
