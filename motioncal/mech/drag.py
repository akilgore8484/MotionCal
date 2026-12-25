# MotionCal - Mechanics tab: rail drag map
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Rail drag map (0.43.0): how hard each motor works along the travel of X
and of Y.

How it measures. For each axis the toolhead is moved at one constant speed
across nearly the whole travel, there and back, several times, with the other
axis in the middle. While it moves, the load value of every motor that turns
is read from its Trinamic driver many times a second, and each reading is
stored with the time of the read. When the stroke is over, each reading gets
the position the toolhead had at that time, from Klipper's own record of the
move. Only the constant-speed part of each stroke is used.

The load value is the driver's StallGuard reading:

  TMC2209 / TMC2226   SG_RESULT. The driver gives it in StealthChop only, so
                      a motor that runs SpreadCycle is switched to StealthChop
                      for the measurement and back afterwards.
  TMC2130, TMC5160,   sg_result in DRV_STATUS (StallGuard2). SpreadCycle
  TMC2160             only, so a motor in StealthChop is switched to
                      SpreadCycle for the measurement and back afterwards.
  TMC2240             both exist: SG4_RESULT in StealthChop, sg_result in
                      SpreadCycle. The one for the mode the motor is in at
                      the test speed is read; nothing is switched.
  TMC2208 / 2224 / 2225 and motors without a Trinamic section: no reading.

A higher load gives a LOWER StallGuard number. The result therefore shows
"load" so that up means harder: load = (median - reading) / median * 100,
with the median of that motor's readings over the whole axis. It is the
driver's own number, relative to the axis's usual value, not a force.

CoolStep would change the motor current during the move and with it the
reading, so it is switched off (semin 0) for the measurement and back on.

Every driver value the test can change for its own run, all put back in a
`finally` (also when the test fails or is stopped), in reverse order:

  en_spreadcycle / en_pwm_mode   the mode, where the reading needs the other
  tpwmthrs                       TMC2209: 0, so StealthChop holds at the test speed
  semin                          0: CoolStep off
  tcoolthrs                      StallGuard2 drivers with 0 there: opened, as
                                 Klipper does for a sensorless homing move
  sgt                            StallGuard2 drivers: shifted when the reading
                                 sits at an end of its scale (AUTO_SGT)

A motor switched to StealthChop has never tuned itself in that mode on this
printer. The datasheets' automatic tuning (see exp_stealth.py) wants a
standstill at run current of 130 ms on the internal clock (AT#1) and then a
move at 60-300 RPM (AT#2, up to about 400 full steps). So after the switch
the motors stand for exp_stealth.at1_hold(), make a short slow move that
brings the driver to run current, stand again, and stand once more after
each warm-up stroke; the warm-up strokes themselves run at the test speed
(100 mm/s by default: 150 RPM with a rotation_distance of 40) with a moderate
acceleration.

The motor current (0.43.1). Rail friction is a fixed load. With less current
it is a larger share of what the motor can do, so it should stand out more in
the load reading (a rule of thumb). Trinamic's application note AN-002 says,
in its part on StallGuard2 and choosing a motor, that resistive losses, which
disturb the reading, rise with the square of the current while torque rises
in proportion: that holds for the drivers read in SpreadCycle. Of StallGuard4
(the reading of a TMC2209, and of a TMC2240 in StealthChop) the same note
says the value becomes more consistent as the current increases, so there a
run without a reduction may be the better one; the dashboard says so. The
default is the same for all (the owner's choice). So the run current of every motor that turns is
lowered for the measurement by CURRENT_CUT percent (25 by default, 0 to 50),
the way SET_TMC_CURRENT does it, and put back in the same `finally`: with
SET_TMC_CURRENT, and then field by field where the driver's current
registers are not exactly as they were (a current handed back can land one
step beside the old one). The catch is lost steps: with too little current a
tight spot stalls the motor. A current below FLOOR_SHARE of the configured
run current or below FLOOR_AMPS is refused, and a reading that falls to zero
(the stall end of the scale) is reported with the advice to home again.

The order at each axis, all at a standstill at the start of the stroke:
  1. mode, thresholds, CoolStep (the fields above)
  2. the current: before the StealthChop standstill and the short move,
     because the driver tunes its StealthChop regulation for the current it
     has (AT#1 wants the run current of the measurement), and before the
     warm-up, so that the SGT search of StallGuard2 drivers sees the reading
     as it will be measured
  3. standstill, short move, standstill; warm-up strokes with the SGT search
  4. the measured strokes
Put back in reverse: SGT, the current, then the fields of step 1.
MotionCal's phase correction mutes itself while a driver's current or mode
differs from what its table was made with (phase/engine.py compares irun,
globalscaler, vsense and the mode at every flush) and comes back by itself
once they are as before.

The limits used in the verdict (LIMITS below) are rules of thumb of
MotionCal's own, and the texts say so.

See motioncal/mech/__init__.py for the outside every module of the Mechanics
tab has.
"""
import json
import logging
import math
import os

from . import MechError

LABEL = ""
RAW_FILE = "drag.json"

MARGIN = 10.0           # mm kept free at each end of travel (as exp_stealth)
DEFAULT_SPEED = 100.0   # mm/s (0.43.1; before: 1.5 motor turns per second)
CUT_DEFAULT = 25.0      # % less run current for the measurement
CUT_MAX = 50.0
CUTS = (0, 10, 25, 40, 50)      # what the dashboard offers
FLOOR_SHARE = 0.45      # of the configured run current: nothing lower is set
FLOOR_AMPS = 0.25       # A: ... and nothing below this
STEALTH_IRUN_MIN = 8    # the datasheets' least current setting for StealthChop tuning
CUR_FIELDS = ("vsense", "globalscaler", "current_range", "irun", "ihold")
STALL_READINGS = 3      # readings at zero one after the other in one stroke, at
                        # constant speed: a stall is possible (single zeros
                        # here and there are noise on a low reading)
GOOD_REV_S = 1.0        # below this the reading says little (rule of thumb)
MIN_SPEED = 5.0         # mm/s: nothing slower is attempted
ACCEL = 1000.0          # mm/s^2 for the strokes (or max_accel if lower): gentle,
                        # as exp_stealth's own moves in StealthChop
NUDGE_MM = 2.0          # the short move that brings a driver to run current
NUDGE_SPEED = 5.0       # mm/s
PERIOD = 0.025          # s between two rounds of readings
SETTLE_S = 0.10         # s of constant speed left out at the start of a stroke
SETTLE_MM = 2.0
MIN_TRAVEL = 40.0       # mm of constant speed needed for a map
MAX_PASSES = 8
MODE_HOLD = 0.4         # s the motors stand after a mode switch, at least
TPWMTHRS_MAX = 0xfffff
TCOOL_OPEN = 0xfffff
# StallGuard2 only: where the zero of the reading lies is set by the driver's
# SGT. When the reading sits at an end of its scale during the warm-up, SGT
# is shifted for the measurement (and put back), so that there is something
# to read. AUTO_SGT = False leaves SGT alone.
AUTO_SGT = True
SGT_RANGE = (-64, 63)
SGT_TRIES = 6           # changes of SGT per axis at most
SG_LOW = 150            # a median reading below this is too close to zero: with
                        # the usual noise single readings would touch it
SG_HIGH = 980           # ... above this too close to the top (of 1023)

# rules of thumb (all in % of the axis's median reading)
LIMITS = {
    "rise": 8.0,        # a feature must stand out by at least this much
    "noise": 4.0,       # ... and by this many times the scatter between passes
    "scatter": 10.0,    # more scatter between passes than this: no verdict
    "directions": 12.0,  # the two directions must differ by at least this much
    "min_median": 10,   # counts: a median reading below this is too low to map
    "pinned": 0.3,      # share of readings at the end of the scale
    "wide": 0.4,        # a "spot" wider than this share of the travel is a region
}

# what is read per driver type: (register, field, top of the scale)
SG4_2209 = ("SG_RESULT", "sg_result", 510)
SG4_2240 = ("SG4_RESULT", "sg4_result", 1023)
SG2 = ("DRV_STATUS", "sg_result", 1023)
READ = {
    "tmc2209": {"stealth": SG4_2209, "spread": None},
    "tmc2130": {"stealth": None, "spread": SG2},
    "tmc5160": {"stealth": None, "spread": SG2},
    "tmc2240": {"stealth": SG4_2240, "spread": SG2},
}
NO_READING = {
    "tmc2208": "the TMC2208, TMC2224 and TMC2225 have no load reading "
               "(no StallGuard)",
    "tmc2660": "the TMC2660 reports its load reading in a different way that "
               "MotionCal does not read",
    "tmc5262": "MotionCal does not read the load value of the TMC5262",
}
CHECK = {
    "tight": ["Move the toolhead by hand through that place with the motors off "
              "(M84) and feel for a rough or stiff spot.",
              "Look at the rail there: dirt, a dent, a dry or damaged carriage, "
              "a rail screw that sits proud.",
              "Check that the rail is straight and, where two rails carry one "
              "axis, that they are parallel: loosen, move the axis end to end, "
              "tighten again.",
              "Look for a belt that rubs a pulley flange or a printed part at "
              "that position, and for debris in the belt path."],
    "one_way": ["Look for something that pushes or pulls one way at that place: "
                "the cable chain or wiring loom, the filament tube, a wire tie.",
                "Look for a belt that climbs a pulley flange in that direction."],
    "rises": ["Two rails that are not parallel bind more and more toward one "
              "end: loosen one rail's screws, move the axis end to end, tighten "
              "again.",
              "Look at the cable chain and the filament tube: do they pull "
              "harder toward that end?",
              "Check the belt path at that end: an idler that is out of line "
              "makes the belt rub there."],
    "directions": ["A small difference between the two directions is normal. "
                   "A large one fits something that pushes one way: the cable "
                   "chain, the wiring, a printer that does not stand level.",
                   "Look for a belt that rides against a flange in one "
                   "direction only."],
    "unsure": ["Run the test again once the printer has warmed up, with "
               "nothing touching the toolhead.",
               "Try a higher speed: the reading is steadier when the motor "
               "turns faster.",
               "Add passes (PASSES=5), so that more readings stand behind "
               "each point."],
    "even": ["Nothing to do. Keep this run: a later run made the same way "
             "(same speed, same current, printer about as warm) shows whether "
             "something changed."],
}


# ------------------------------------------------------------------ pure parts
def prefix(section):
    return str(section or "").split()[0].lower() if section else ""


def threshold_speed(tstep, f_clk, step_dist, mres):
    """The motor speed (mm/s of its own travel) that belongs to a driver
    speed threshold (TPWMTHRS, THIGH): the reverse of how Klipper turns a
    speed into such a value. inf for 0 (no threshold)."""
    if not tstep:
        return float("inf")
    return float(f_clk or 12e6) * float(step_dist) / (1 << int(mres or 0)) / float(tstep)


def motor_plan(section, f, f_clk, step_dist, v_motor):
    """What to read from one motor's driver at this motor speed, and what
    has to change in the driver for the measurement.

    f: register field -> value as Klipper holds them. Returns {"ok", "why",
    "driver", "mode_now", "source", "reg", "field", "top", "changes" [[field,
    value for the test], ...], "switch", "coolstep_off", "notes"}."""
    p = prefix(section)
    out = {"ok": False, "why": "", "driver": p or None, "mode_now": None,
           "source": None, "reg": None, "field": None, "top": None,
           "changes": [], "switch": "", "coolstep_off": False, "notes": []}
    if not p:
        out["why"] = ("no Trinamic driver section for this motor, so there is "
                      "no load reading")
        return out
    if p in NO_READING:
        out["why"] = NO_READING[p]
        return out
    if p not in READ:
        out["why"] = "MotionCal does not read the load value of a %s driver" % p
        return out
    spec = READ[p]
    if "en_spreadcycle" in f:
        stealth_on = not f.get("en_spreadcycle")
    elif "en_pwm_mode" in f:
        stealth_on = bool(f.get("en_pwm_mode"))
    else:
        out["why"] = "Klipper's %s section has no StealthChop switch to read" % p
        return out
    thr = int(f.get("tpwmthrs", 0) or 0)
    v_thr = threshold_speed(thr, f_clk, step_dist, f.get("mres", 0))
    stealth_now = bool(stealth_on and thr < TPWMTHRS_MAX and v_motor < v_thr)
    out["mode_now"] = "StealthChop" if stealth_now else "SpreadCycle"
    if spec["stealth"] and spec["spread"]:
        use = "stealth" if stealth_now else "spread"
        if stealth_on and thr and thr < TPWMTHRS_MAX and 0.8 * v_thr < v_motor < 1.25 * v_thr:
            out["notes"].append(
                "the test speed is close to the speed at which this driver "
                "changes between StealthChop and SpreadCycle (%.0f mm/s); a "
                "speed well away from it gives a steadier reading" % v_thr)
    elif spec["stealth"]:
        use = "stealth"
        if not stealth_on:
            out["changes"].append(["en_spreadcycle", 0])
        if thr and v_motor > 0.8 * v_thr:
            out["changes"].append(["tpwmthrs", 0])
        if not stealth_now:
            out["switch"] = ("switched to StealthChop for the measurement and "
                             "back afterwards (this driver gives its load "
                             "reading only in StealthChop)")
    else:
        use = "spread"
        if stealth_on and thr < TPWMTHRS_MAX and v_motor < 1.25 * v_thr:
            out["changes"].append(["en_pwm_mode", 0])
            out["switch"] = ("switched to SpreadCycle for the measurement and "
                             "back afterwards (this driver gives its load "
                             "reading only in SpreadCycle)")
    reg, field, top = spec[use]
    if reg == "DRV_STATUS":
        thigh = int(f.get("thigh", 0) or 0)
        if thigh and v_motor > threshold_speed(thigh, f_clk, step_dist, f.get("mres", 0)):
            out["why"] = ("at this speed the motor turns above the driver's "
                          "high-speed threshold (THIGH), where it gives no load "
                          "reading; use a lower speed")
            return out
        if "tcoolthrs" in f and not int(f.get("tcoolthrs") or 0):
            out["changes"].append(["tcoolthrs", TCOOL_OPEN])
    if int(f.get("semin", 0) or 0):
        out["changes"].append(["semin", 0])
        out["coolstep_off"] = True
        out["notes"].append("CoolStep is set for this motor; it is switched off "
                            "for the measurement and back on afterwards, because "
                            "it changes the motor current while the motor turns")
    out.update(ok=True, source="StealthChop" if use == "stealth" else "SpreadCycle",
               reg=reg, field=field, top=top)
    return out


def sgt_step(raw, v, sgt, top=1023):
    """StallGuard2 only. From the readings of one warm-up stroke: the SGT to
    try next, or None when the reading is in range (or SGT is at its end).
    A higher SGT lifts the reading. Steps of 4 while the reading is right at
    an end of its scale, of 2 when it is only close to it."""
    vmax = max(v) if v else 0.
    vals = [r for r, vv in zip(raw, v) if vv >= 0.995 * vmax and vmax > 0]
    if len(vals) < 8:
        return None
    med = _median(vals)
    if med <= 0:
        step = 4
    elif med < SG_LOW:
        step = 2
    elif med >= top:
        step = -4
    elif med > SG_HIGH:
        step = -2
    else:
        return None
    new = max(SGT_RANGE[0], min(SGT_RANGE[1], int(sgt) + step))
    return None if new == int(sgt) else new


def sgt_note(name, was, used):
    return ("%s: SGT was set from %d to %d for the measurement and put back "
            "afterwards, because with the printer's own setting the reading sat "
            "at the %s of its scale. Compare this run only with runs that used "
            "the same SGT" % (name, was, used, "bottom" if used > was else "top"))


def default_speed(motors, vmax):
    """100 mm/s, held below max_velocity. (motors is kept for callers of
    0.43.0, which chose the speed from the motor's turns per second.)"""
    return max(MIN_SPEED, min(float(vmax), DEFAULT_SPEED))


def current_plan(now, cfg, cut, facts=None):
    """The run current for the measurement. now: the driver's run current
    as it is (A); cfg: run_current in printer.cfg or None; cut: percent.
    Returns {"can", "ok", "why", "now", "cfg", "cut", "target", "floor",
    "back"}. back: what is handed to SET_TMC_CURRENT afterwards: the
    printer.cfg value when the driver is at it (the driver reports the
    nearest current it can set, and handing that back can land one step
    lower), otherwise what it reports; on Kalico its own remembered run
    current, so that the current after the next homing is what the user had
    set; never above what the helper accepts (facts: helper_facts())."""
    facts = facts or {}
    now = float(now)
    ref = float(cfg) if cfg else now
    floor = max(FLOOR_SHARE * ref, FLOOR_AMPS)
    target = now * (1.0 - float(cut) / 100.0)
    out = {"can": True, "ok": True, "why": "", "now": round(now, 3),
           "cfg": round(float(cfg), 3) if cfg else None, "cut": float(cut),
           "target": round(target, 3), "floor": round(floor, 3),
           "back": float(cfg) if cfg and abs(float(cfg) - now) <= 0.03 * float(cfg) else now}
    out["req"] = facts.get("req")
    if facts.get("req"):
        out["back"] = facts["req"]
    if facts.get("max") and out["back"] > facts["max"]:
        out["back"] = facts["max"]
    if cut and facts.get("scaler_risk") and facts.get("scaler"):
        # Kalico works the scaler out as a share of the current and stops
        # Klipper when it comes out between 1 and 31. From the scaler the
        # driver has now, the least it can come to for the lower current:
        least = facts["scaler"] * target / (facts.get("ref") or now)
        if least < 32:
            out.update(ok=False, why=(
                "a reduction by %.0f %% would ask this driver for a GLOBALSCALER of "
                "about %d, and Kalico shuts Klipper down below 32 (%s). Use a "
                "smaller reduction, or none" % (
                    cut, int(least), "driver_CS is fixed in printer.cfg"
                    if facts.get("fixed_cs") else "the driver's current range")))
            return out
    if cut and target < floor - 1e-9:
        out.update(ok=False, why=(
            "a reduction by %.0f %% would set %.2f A, below the least MotionCal "
            "sets for this motor (%.2f A: %.0f %% of its run current of %.2f A, "
            "and never under %.2f A). Use a smaller reduction"
            % (cut, target, floor, 100 * FLOOR_SHARE, ref, FLOOR_AMPS)))
    return out


def _median(vals):
    s = sorted(vals)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def _theil_sen(x, y):
    """The median of the slopes between every two points: a straight-line
    trend that one tight spot does not pull up."""
    import numpy as np
    ok = np.isfinite(y)
    xs, ys = x[ok], y[ok]
    if len(xs) < 4:
        return 0.0
    sl = [(ys[j] - ys[i]) / (xs[j] - xs[i])
          for i in range(len(xs)) for j in range(i + 1, len(xs))]
    return float(np.median(sl))


def _groups(flags):
    """Runs of True in a list, as (first, last) index pairs."""
    out, start = [], None
    for i, f in enumerate(list(flags) + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            out.append((start, i - 1))
            start = None
    return out


def _fmt_mm(v):
    return "%.0f" % v


def stall_tail(raw, v, pos=None, stroke=None):
    """A stall that persists (0.44.0, finding 17): readings at constant speed
    that were not zero, then zero to the end, STALL_READINGS or more of them.
    -> (index into the constant-speed readings of the first zero, position of
    that reading or None) or None. stroke: only that stroke's readings are
    looked at for the tail (the check after each stroke), the earlier ones
    only for "was not zero before"."""
    import numpy as np
    raw = np.asarray(raw if raw is not None else [], dtype=float)
    v = np.asarray(v if v is not None else [], dtype=float)
    if not len(raw) or len(v) != len(raw):
        return None
    keep = v >= 0.995 * float(np.max(v))
    idx = np.nonzero(keep)[0]
    if stroke is not None:
        st = np.asarray(stroke[-len(raw):] if len(stroke) >= len(raw) else stroke)
        if len(st) == len(raw):
            last = st[idx][-1] if len(idx) else None
            tail_idx = idx[st[idx] == last] if last is not None else idx
        else:
            tail_idx = idx
    else:
        tail_idx = idx
    if len(tail_idx) < STALL_READINGS:
        return None
    z = raw[tail_idx] <= 0
    if not z[-1]:
        return None
    k = len(z)
    while k > 0 and z[k - 1]:
        k -= 1
    run = len(z) - k
    if run < STALL_READINGS:
        return None
    first = tail_idx[k]
    if not np.any(raw[idx[idx < first]] > 0):
        return None                     # never read anything but zero
    p = None
    if pos is not None and len(pos) == len(raw):
        p = float(np.asarray(pos, dtype=float)[first])
    return int(first), p


def analyze_axis(axis, rec):
    """The result for one axis: the map (_map_axis), then what the motor
    current of the test adds to it: the currents used, and a reading that
    fell to zero, which is where the driver sees a stalled motor."""
    import numpy as np
    out = _map_axis(axis, rec)
    A = axis.upper()
    cut = float(rec.get("current_cut") or 0.0)
    out["current_cut"] = cut
    stalls = []
    for name, m in sorted((rec.get("motors") or {}).items()):
        c = m.get("current") or {}
        mo = out["motors"].setdefault(name, {})
        if c.get("can") and c.get("now") is not None:
            used = c.get("used") if cut else c.get("now")
            mo["current"] = {"run": c.get("now"), "cut": cut,
                             "test": used if used is not None else c.get("target")}
        raw = np.asarray(m.get("raw") or [], dtype=float)
        v = np.asarray(m.get("v") or [], dtype=float)
        pos = np.asarray(m.get("pos") or [], dtype=float)
        # 0.44.0: checked before the "reports no load" skip below: normal
        # readings, then zero to the end, is a stall whatever its share,
        # placed where the first zero was read
        tail = stall_tail(raw, v, pos) if len(raw) and len(v) == len(raw) else None
        if tail is not None:
            keep = v >= 0.995 * float(np.max(v))
            n0 = int(np.sum(keep & (raw <= 0)))
            stalls.append({"motor": name, "readings": n0, "persists": True,
                           "share": round(n0 / float(max(1, int(np.sum(keep)))), 3),
                           "at": round(tail[1], 1) if tail[1] is not None else None})
            continue
        if len(raw) and float(np.max(raw)) <= 0 and len(v) == len(raw):
            # zero for the whole axis: a driver that reports nothing here,
            # or a motor stalled since the warm-up
            stalls.append({"motor": name, "readings": len(raw), "share": 1.0,
                           "at": None, "all_zero": True})
            continue
        if not len(raw) or float(np.min(raw)) == float(np.max(raw)):
            continue                    # nothing read, or a driver that reports no load
        keep = v >= 0.995 * float(np.max(v))
        strokes = np.asarray(m.get("stroke") or [], dtype=int)
        best = None                     # the longest run of zeros: (length, positions)
        for sk in sorted(set(strokes[keep].tolist())):
            sel = keep & (strokes == sk)
            z, p_ = (raw[sel] <= 0), pos[sel]
            for a_, b_ in _groups(z.tolist()):
                if b_ - a_ + 1 >= STALL_READINGS and (best is None or b_ - a_ + 1 > best[0]):
                    best = (b_ - a_ + 1, p_[a_:b_ + 1])
        if best is not None:
            n0 = int(np.sum(keep & (raw <= 0)))
            stalls.append({"motor": name, "readings": best[0],
                           "share": round(n0 / float(max(1, int(np.sum(keep)))), 3),
                           "at": round(float(np.median(best[1])), 1)})
    less = (" The motor current was %.0f %% lower than usual for this test: run "
            "it again with a smaller reduction." % cut) if cut else ""
    if stalls:
        lasting = [x for x in stalls if x.get("persists") and x.get("at") is not None]
        st = max(lasting or stalls, key=lambda x: x["readings"])
        who = " and ".join(sorted(x["motor"] for x in (lasting or stalls)))
        if not lasting and (st["share"] > LIMITS["pinned"] or out["status"] == "no_data"
                            or st.get("at") is None):
            # at zero for much of the travel, or no map at all (said above):
            # no place to name; a stall cannot be told from a reading out of range
            out["text"].append(
                "A reading of zero is also what a stalled motor gives. If the "
                "axis did not run freely during the test, home the printer "
                "again before you print.%s" % less)
        else:
            where = "at about %s = %s mm" % (A, _fmt_mm(st["at"]))
            out["findings"].insert(0, dict(st, kind="stall", wide=False))
            out["text"].insert(0, (
                "The load reading of %s fell to zero %s%s. Zero is where the driver "
                "sees a stalled motor, so the motor may have lost steps and the "
                "printer's position may be off. Home the printer again before you "
                "print.%s" % (who, where, " and stayed there" if st.get("persists")
                              else "", less)))
            out["verdict"] = "stall"
            out["headline"] = "possible stall %s: home again" % where
            out["check"] = ["Home the printer again (G28) before you print."] + (
                ["Run the test again with a smaller current reduction."] if cut else []) + \
                CHECK["tight"][:2] + [c for c in out["check"] if c not in CHECK["tight"][:2]]
    if rec.get("broke_off"):
        out["text"].insert(0, (
            "The test broke off during a stroke (%s). If a motor skipped, the "
            "printer's position is off: home the printer again before you "
            "print.%s" % (str(rec["broke_off"]).rstrip("."), less)))
    return out


def _map_axis(axis, rec):
    """The map for one axis from its stored readings.

    rec: {"lo", "hi", "speed", "passes", "motors": {name: {"driver",
    "source", "top", "stroke" [...], "pos" [...], "v" [...], "raw" [...],
    "failed"}}}. stroke: 0, 1, 2, ...; even strokes run toward the high end
    of the axis ("fwd"), odd ones back."""
    import numpy as np
    A = axis.upper()
    out = {"axis": axis, "status": "no_data", "verdict": "none", "headline": "",
           "text": [], "findings": [], "check": [], "scatter": None,
           "threshold": None, "bins": [], "load": {}, "motors": {},
           "speed": rec.get("speed"), "range": [rec.get("lo"), rec.get("hi")],
           "passes": 0, "notes": list(rec.get("notes") or []), "label": LABEL}
    lo, hi = float(rec["lo"]), float(rec["hi"])
    usable = {}
    top_v = 0.0
    for name, m in sorted((rec.get("motors") or {}).items()):
        v = np.asarray(m.get("v") or [], dtype=float)
        if len(v):
            top_v = max(top_v, float(np.max(v)))
    trim = max(SETTLE_MM, SETTLE_S * (top_v or float(rec.get("speed") or 0.)))
    asked = float(rec.get("speed") or 0.)
    if top_v and asked and top_v < 0.98 * asked:
        # (a limit of the printer's own, for example a per-axis speed limit)
        out["speed"] = round(top_v, 2)
        out["notes"].append("the printer held the speed at %.0f mm/s (%.0f mm/s "
                            "was asked for)" % (top_v, asked))
    strokes_seen = 0
    for name, m in sorted((rec.get("motors") or {}).items()):
        mo = out["motors"][name] = {
            "driver": m.get("driver"), "source": m.get("source"),
            "reading": m.get("reading"), "switch": m.get("switch") or "",
            "samples": 0, "failed": int(m.get("failed") or 0), "ok": False,
            "why": "", "median_raw": None, "min_raw": None, "max_raw": None,
            "sgt": m.get("sgt_used"), "sgt_was": m.get("sgt_was")}
        raw = np.asarray(m.get("raw") or [], dtype=float)
        pos = np.asarray(m.get("pos") or [], dtype=float)
        v = np.asarray(m.get("v") or [], dtype=float)
        st = np.asarray(m.get("stroke") or [], dtype=int)
        if not len(raw):
            mo["why"] = m.get("why") or "the driver gave no reading during the move"
            continue
        # the constant-speed part, without its first and last moments
        keep = (v >= 0.995 * top_v) & (pos >= lo + trim) & (pos <= hi - trim)
        raw, pos, st = raw[keep], pos[keep], st[keep]
        n = len(raw)
        mo["samples"] = int(n)
        n_strokes = len(set(st.tolist()))
        strokes_seen = max(strokes_seen, n_strokes)
        if n < 8 * max(1, n_strokes):
            mo["why"] = ("too few readings at constant speed (%d): the travel "
                         "is short for this speed, or the driver answers slowly"
                         % n)
            continue
        med = float(np.median(raw))
        mo.update(median_raw=med, min_raw=float(np.min(raw)), max_raw=float(np.max(raw)))
        top = float(m.get("top") or 1023)
        if float(np.min(raw)) == float(np.max(raw)):
            mo["why"] = ("the reading did not change during the move (always "
                         "%d): the driver does not report a load here" % med)
            continue
        if float(np.mean(raw <= 0)) > LIMITS["pinned"]:
            mo["why"] = ("the reading sits at zero for much of the travel, so "
                         "a rise in load cannot show. A higher speed usually "
                         "lifts the reading")
            continue
        peak = float(np.max(raw))
        # at the top: at the end of the scale, or stuck at one highest value
        if float(np.mean(raw >= top)) > LIMITS["pinned"] or (
                peak >= 500 and float(np.mean(raw == peak)) > 0.5):
            mo["why"] = ("the reading sits at the top of its scale for much of "
                         "the travel, so a rise in load would not show. A "
                         "lower speed usually lowers the reading")
            continue
        if med < LIMITS["min_median"]:
            mo["why"] = ("the reading is close to zero (median %d), too low to "
                         "tell places apart. A higher speed usually lifts the "
                         "reading" % med)
            continue
        mo["ok"] = True
        usable[name] = {"load": (med - raw) / med * 100.0, "raw": raw, "pos": pos,
                        "st": st}
    if not usable:
        by = {}
        for n, m in sorted(out["motors"].items()):
            if m["why"]:
                by.setdefault(m["why"], []).append(n)
        why = "; ".join("%s: %s" % (" and ".join(ns), w) for w, ns in by.items()) \
            or "nothing was recorded"
        out["headline"] = "no map"
        out["text"] = ["No drag map for %s: %s." % (A, why.rstrip("."))]
        return out
    passes = max(1, (strokes_seen + 1) // 2)
    out["passes"] = passes
    span = (hi - lo) - 2 * trim
    per_stroke = min(len(u["raw"]) for u in usable.values()) / float(max(1, strokes_seen))
    nb = int(max(6, min(40, round(span / 10.0))))
    nb = int(max(4, min(nb, per_stroke // 3)))
    edges = np.linspace(lo + trim, hi - trim, nb + 1)
    centers = (edges[:-1] + edges[1:]) / 2.0
    out["bins"] = [round(float(c), 1) for c in centers]
    dirs = ("fwd", "back")
    # per motor: [direction][pass][bin] median load and raw reading
    per = {}
    for name, u in usable.items():
        idx = np.clip(np.digitize(u["pos"], edges) - 1, 0, nb - 1)
        L = np.full((2, passes, nb), np.nan)
        R = np.full((2, passes, nb), np.nan)
        for d in (0, 1):
            for p in range(passes):
                sel = (u["st"] == 2 * p + d)
                if not np.any(sel):
                    continue
                for b in range(nb):
                    s2 = sel & (idx == b)
                    if np.any(s2):
                        L[d, p, b] = np.median(u["load"][s2])
                        R[d, p, b] = np.median(u["raw"][s2])
        per[name] = (L, R)
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                out["motors"][name]["load"] = {
                    dn: _list(np.nanmedian(L[d], axis=0)) for d, dn in enumerate(dirs)}
                out["motors"][name]["raw"] = {
                    dn: _list(np.nanmedian(R[d], axis=0), 0) for d, dn in enumerate(dirs)}
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        C = np.mean(np.array([per[n][0] for n in sorted(per)]), axis=0)  # [dir][pass][bin]
        line = np.nanmedian(C, axis=1)                                    # [dir][bin]
        if passes >= 2:
            half = (np.nanmax(C, axis=1) - np.nanmin(C, axis=1)) / 2.0
            cnt = np.sum(np.isfinite(C), axis=1)
            half = half[cnt >= 2]
            scatter = float(np.median(half)) if half.size else None
        else:
            scatter = None
    out["load"] = {dn: _list(line[d]) for d, dn in enumerate(dirs)}
    out["scatter"] = None if scatter is None else round(scatter, 2)
    thr = max(LIMITS["rise"], LIMITS["noise"] * (scatter or 0.0))
    if scatter is None:
        thr = max(thr, 1.5 * LIMITS["rise"])
    out["threshold"] = round(thr, 1)
    out["status"] = "ok"
    names = sorted(usable)
    left = [n for n in sorted(out["motors"]) if n not in usable]
    for n in left:
        out["notes"].append("%s is left out: %s" % (n, out["motors"][n]["why"]))
    sc_text = ("scatter %.0f %%" % scatter) if scatter is not None else "one pass"
    have = [int(np.sum(np.isfinite(line[d]))) for d in (0, 1)]
    if min(have) < max(2, nb // 2):
        # (a test that was stopped during its first pass)
        out.update(status="unsure", verdict="no_verdict", headline="no verdict (not finished)")
        out["text"] = [
            "The test ended before %s was measured in both directions, so there "
            "is no verdict. The chart shows what was read." % A]
        return out
    if scatter is not None and scatter > LIMITS["scatter"]:
        out.update(status="unsure", verdict="no_verdict",
                   headline="no verdict (%s)" % sc_text)
        out["text"] = [
            "The passes do not agree with each other: the same place read "
            "about %.0f %% differently from one pass to the next (more than "
            "the %.0f %% MotionCal accepts, a rule of thumb). So there is no "
            "verdict for %s." % (scatter, LIMITS["scatter"], A)]
        out["check"] = list(CHECK["unsure"])
        return out
    # the trend along the travel, and what stands out from it
    both = np.nanmean(line, axis=0)
    width = float(centers[-1] - centers[0]) or 1.0
    slope = _theil_sen(centers, both)
    rise = slope * width
    rise_d = [_theil_sen(centers, line[d]) * width for d in (0, 1)]
    trend = abs(rise) >= thr and all(
        r * rise > 0 and abs(r) >= thr / 2.0 for r in rise_d)
    base = np.zeros((2, nb))
    for d in (0, 1):
        med_d = float(np.nanmedian(line[d])) if np.any(np.isfinite(line[d])) else 0.0
        if trend:
            base[d] = med_d + slope * (centers - float(np.median(centers)))
        else:
            base[d] = med_d
    resid = line - base                                    # [dir][bin]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        every = np.nanmin(C - base[:, None, :], axis=1)    # the weakest pass
    every = np.where(np.isfinite(every), every, -1e9)
    r_ok = np.where(np.isfinite(resid), resid, -1e9)
    two = (r_ok[0] >= thr) & (r_ok[1] >= thr) & (every[0] >= thr / 2) & (every[1] >= thr / 2)
    findings = []
    for a, b in _groups(two):
        seg = np.nanmean(resid[:, a:b + 1], axis=0)
        w = np.clip(seg, 0, None)
        at = float(np.sum(w * centers[a:b + 1]) / np.sum(w)) if np.sum(w) > 0 else float(
            np.mean(centers[a:b + 1]))
        f = {"kind": "tight", "at": round(at, 1), "from": round(float(edges[a]), 1),
             "to": round(float(edges[b + 1]), 1), "rise": round(float(np.max(seg)), 1),
             "wide": bool((edges[b + 1] - edges[a]) > LIMITS["wide"] * (hi - lo))}
        if len(names) > 1:
            shares = {}
            for n in names:
                ln = np.array([out["motors"][n]["load"][dn] for dn in dirs], dtype=float)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    own = ln - np.nanmedian(ln, axis=1)[:, None]
                    shares[n] = float(np.nanmean(own[:, a:b + 1]))
            f["motors"] = {n: round(v, 1) for n, v in shares.items()}
            hi_n = max(shares, key=lambda n: shares[n])
            if all(shares[n] < 0.3 * shares[hi_n] for n in names if n != hi_n):
                f["mainly"] = hi_n
        findings.append(f)
    for d, dn in enumerate(dirs):
        one = (r_ok[d] >= thr) & (every[d] >= thr / 2) & ~two & (r_ok[1 - d] < thr / 2)
        for a, b in _groups(one):
            seg = resid[d, a:b + 1]
            findings.append({
                "kind": "one_way", "dir": dn,
                "at": round(float(centers[a:b + 1][int(np.nanargmax(seg))]), 1),
                "from": round(float(edges[a]), 1), "to": round(float(edges[b + 1]), 1),
                "rise": round(float(np.nanmax(seg)), 1)})
    if trend:
        findings.append({"kind": "rises", "toward": "max" if rise > 0 else "min",
                         "rise": round(abs(rise), 1),
                         "from": round(float(centers[0]), 1),
                         "to": round(float(centers[-1]), 1)})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        diff = float(np.nanmedian(line[0] - line[1]))
    if math.isfinite(diff) and abs(diff) >= max(thr, LIMITS["directions"]):
        findings.append({"kind": "directions", "harder": "fwd" if diff > 0 else "back",
                         "diff": round(abs(diff), 1)})
    out["findings"] = findings
    seen = ("in all %d passes" % passes) if passes > 1 else "in the one pass made"
    text, check = [], []

    def sure(v):
        return ("" if v >= 2 * thr else " This is only just above the limit of "
                "%.0f %%: run the test again to see whether it comes back." % thr)

    def add_check(kind):
        for c in CHECK[kind]:
            if c not in check:
                check.append(c)
    tight = [f for f in findings if f["kind"] == "tight"]
    for f in tight:
        if f["wide"]:
            s = ("Between %s = %s and %s mm the load is about %.0f %% above the "
                 "rest of the travel, %s and in both directions."
                 % (A, _fmt_mm(f["from"]), _fmt_mm(f["to"]), f["rise"], seen))
        else:
            s = ("A tight spot at about %s = %s mm (from %s to %s mm): the load "
                 "is about %.0f %% above the rest of the travel there, %s and in "
                 "both directions." % (A, _fmt_mm(f["at"]), _fmt_mm(f["from"]),
                                       _fmt_mm(f["to"]), f["rise"], seen))
        if f.get("mainly"):
            s += (" It shows mainly on %s: look at that motor's belt path "
                  "first (idlers, pulley, the belt itself)." % f["mainly"])
        text.append(s + sure(f["rise"]))
        add_check("tight")
    for f in [f for f in findings if f["kind"] == "one_way"]:
        text.append(
            "At about %s = %s mm the load is about %.0f %% higher only while "
            "moving toward %s%s, %s. Something that pushes one way fits that "
            "better than the rail itself.%s"
            % (A, _fmt_mm(f["at"]), f["rise"], "+" if f["dir"] == "fwd" else "-", A,
               seen, sure(f["rise"])))
        add_check("one_way")
    for f in [f for f in findings if f["kind"] == "rises"]:
        end = "high" if f["toward"] == "max" else "low"
        text.append(
            "The load rises toward the %s end of %s: about %.0f %% more at %s = "
            "%s mm than at %s mm, in both directions.%s"
            % (end, A, f["rise"], A,
               _fmt_mm(f["to"] if f["toward"] == "max" else f["from"]),
               _fmt_mm(f["from"] if f["toward"] == "max" else f["to"]),
               sure(f["rise"])))
        add_check("rises")
    for f in [f for f in findings if f["kind"] == "directions"]:
        text.append(
            "The two directions differ: moving toward %s%s takes about %.0f %% "
            "more than moving back, over the whole travel. A driver's reading "
            "can also differ a little between a motor's two turning directions "
            "for electrical reasons, so take this as a hint to look, not as a "
            "fault found." % ("+" if f["harder"] == "fwd" else "-", A, f["diff"]))
        add_check("directions")
    if tight:
        f = max(tight, key=lambda t: t["rise"])
        out["verdict"] = "tight_spot"
        head = ("higher between %s and %s mm" % (_fmt_mm(f["from"]), _fmt_mm(f["to"]))
                if f["wide"] else "a tight spot at about %s = %s mm" % (A, _fmt_mm(f["at"])))
        if len(tight) > 1:
            head += " and %d more" % (len(tight) - 1)
    elif any(f["kind"] == "rises" for f in findings):
        f = [f for f in findings if f["kind"] == "rises"][0]
        out["verdict"] = "rises"
        head = "rises toward the %s end" % ("high" if f["toward"] == "max" else "low")
    elif any(f["kind"] == "one_way" for f in findings):
        f = [f for f in findings if f["kind"] == "one_way"][0]
        out["verdict"] = "one_way"
        head = "higher in one direction at about %s = %s mm" % (A, _fmt_mm(f["at"]))
    elif any(f["kind"] == "directions" for f in findings):
        out["verdict"] = "directions_differ"
        head = "the two directions differ"
    else:
        out["verdict"] = "even"
        head = "even"
        text.append(
            "The load is even along %s: no part of the travel stands out by "
            "%.0f %% of the usual reading or more (MotionCal's limit for this "
            "run, a rule of thumb)%s." % (
                A, thr, "" if scatter is None else
                ", and the passes agree to about %.0f %%" % scatter))
        add_check("even")
    if scatter is None:
        text.append("Only one pass was made, so there is nothing to compare it "
                    "with: take this as a first look, and use 3 passes for a "
                    "result to rely on.")
    out["headline"] = "%s (%s)" % (head, sc_text)
    out["text"] = text
    out["check"] = check
    return out


def _list(arr, digits=2):
    return [None if not math.isfinite(float(v)) else
            (int(round(float(v))) if digits == 0 else round(float(v), digits))
            for v in arr]


def _raw_path(run_dir):
    return os.path.join(run_dir, "raw", RAW_FILE)


def analyze(run_dir, meta):
    """The result for results.json (experimental -> drag)."""
    dm = (meta or {}).get("drag")
    if not dm:
        return None
    data = {}
    try:
        with open(_raw_path(run_dir)) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    res = {"label": LABEL, "speed_asked": dm.get("speed_asked"),
           "current_cut": float(dm.get("current_cut") or 0.0),
           "passes_asked": dm.get("passes"), "axes": {},
           "skipped": dict(dm.get("skipped") or {}),
           "notes": list(dm.get("notes") or []),
           "restored": dm.get("restored"), "limits": dict(LIMITS),
           "scale": "load = (median reading - reading) / median reading x 100, "
                    "per motor, with the median over the whole axis; the "
                    "lines are the average of the motors that turn"}
    for axis in sorted(dm.get("axes") or {}):
        plan = dm["axes"][axis]
        rec = dict(plan)
        got = (data.get(axis) or {}).get("motors") or {}
        rec["motors"] = {}
        for m in plan.get("motors") or []:
            if not m.get("ok"):
                continue
            r = dict(m)
            r.update(got.get(m["stepper"]) or {})
            rec["motors"][m["stepper"]] = r
        a = analyze_axis(axis, rec)
        a["other"] = plan.get("other")
        a["warmup"] = plan.get("warmup")
        for m in plan.get("motors") or []:
            if not m.get("ok"):
                a["motors"][m["stepper"]] = {"driver": m.get("driver"), "ok": False,
                                             "why": m.get("why"), "samples": 0}
                a["notes"].append("%s is not part of the map: %s"
                                  % (m["stepper"], m.get("why")))
        res["axes"][axis] = a
    return res


def summary_lines(res):
    lines = []
    for axis in sorted((res or {}).get("axes") or {}):
        a = res["axes"][axis]
        lines.append("Rail drag %s: %s" % (axis.upper(), a.get("headline") or "no map"))
    for axis, why in sorted(((res or {}).get("skipped") or {}).items()):
        lines.append("Rail drag %s: not measured (%s)" % (axis.upper(), why))
    return lines


# ------------------------------------------------------------------ on the printer
def _tmc(ml, name):
    st = ((ml.info or {}).get("steppers") or {}).get(name) or {}
    drv = st.get("driver") or {}
    obj = ml.printer.lookup_object(drv["section"], None) if drv.get("section") else None
    return drv.get("section"), obj


FIELDS = ("en_pwm_mode", "en_spreadcycle", "tpwmthrs", "tcoolthrs", "thigh", "mres",
          "semin", "sgt", "sfilt", "irun", "globalscaler")


def _fields_now(obj):
    f = obj.fields
    out = {}
    for n in FIELDS:
        try:
            if f.lookup_register(n, None) is not None:
                out[n] = int(f.get_field(n))
        except Exception:
            pass
    return out


def _clock(obj):
    try:
        return float(obj.mcu_tmc.get_tmc_frequency() or 12e6)
    except Exception:
        return 12e6


def _autotune(ml, name):
    key = "autotune_tmc " + name
    try:
        return key in (ml.settings or {}) or key in ml._settings_now()
    except Exception:
        return key in (ml.settings or {})


def _gradients(ml, center):
    from .. import kinematics
    kin = ml._toolhead().get_kinematics()
    steppers = {s.get_name(): s for s in kin.get_steppers()}
    try:
        return steppers, kinematics.gradients_from(list(steppers.values()), center)
    except kinematics.KinematicsError as e:
        raise MechError(str(e))


def _mid(ml):
    ax = ml.info["axes"]
    return [(ax[a]["min"] + ax[a]["max"]) / 2.0 for a in ("x", "y")]


def _current_helper(ml, name, stepper=None):
    """Klipper's own object that sets this stepper's current, or None.
    Kalico hands it out per stepper; in Klipper it is the one behind this
    stepper's SET_TMC_CURRENT command."""
    try:
        h = stepper.get_tmc_current_helper()
        if h is not None:
            return h
    except Exception:
        pass
    try:
        _key, handlers = ml.gcode.mux_commands["SET_TMC_CURRENT"]
        return handlers[name].__self__.current_helper
    except Exception:
        return None


def helper_facts(helper, f, section):
    """What the test needs to know from the current helper: {"max": the
    most it accepts (A) or None, "req": Kalico's remembered run current or
    None, "scaler_risk": True when Kalico would shut down on a GLOBALSCALER
    below 32 (TMC2240; TMC5160 with driver_CS set), "scaler": the driver's
    scaler now, "ref": the current that scaler was worked out for}."""
    out = {"max": None, "req": None, "scaler_risk": False, "scaler": None, "ref": None}
    if helper is None:
        return out
    try:
        out["max"] = float(helper.get_current()[3])
    except Exception:
        pass
    req = getattr(helper, "req_run_current", None)
    if isinstance(req, (int, float)):
        out["req"] = float(req)
    if hasattr(helper, "cs") and "globalscaler" in f:      # Kalico's helpers only
        p = prefix(section)
        if p == "tmc2240" or (p == "tmc5160" and getattr(helper, "cs", None) is not None):
            act = getattr(helper, "actual_current", None)
            out.update(scaler_risk=True, scaler=int(f["globalscaler"]) or 256,
                       ref=float(act) if isinstance(act, (int, float)) else None,
                       fixed_cs=getattr(helper, "cs", None) is not None)
    return out


def _run_current(ml, obj):
    """The driver's run current as Klipper reports it (A), or None when
    Klipper has no current to report or set for this driver."""
    try:
        now = getattr(ml, "_now", None)
        return float(obj.get_status(now() if now else None)["run_current"])
    except Exception:
        return None


def axis_plan(ml, axis, speed=None, grads=None, steppers=None, cut=0.0):
    """Everything about one axis before anything moves: the stroke, the
    speed, and per motor that turns what is read and what is switched."""
    i = "xy".index(axis)
    A = axis.upper()
    ax = (ml.info.get("axes") or {}).get(axis) or {}
    out = {"axis": axis, "ok": False, "why": "", "motors": [], "notes": [],
           "speed": None, "speed_asked": speed, "lo": None, "hi": None}
    if "min" not in ax or "max" not in ax:
        out["why"] = "this printer has no %s axis that MotionCal knows" % A
        return out
    lo, hi = float(ax["min"]) + MARGIN, float(ax["max"]) - MARGIN
    out.update(lo=lo, hi=hi)
    mid = _mid(ml)
    out["other"] = round(mid[1 - i], 3)
    if grads is None:
        steppers, grads = _gradients(ml, [mid[0], mid[1], 0.0])
    turning = [n for n in sorted(grads) if abs(grads[n][i]) > 1e-9]
    if not turning:
        out["why"] = "no motor turns for a move along %s" % A
        return out
    vmax = float((ml.info.get("limits") or {}).get("max_velocity") or 0.0) or 100.0
    geo = {}
    for n in turning:
        st = (ml.info.get("steppers") or {}).get(n) or {}
        sd = steppers[n].get_step_dist()
        rev = sd * int(st.get("microsteps") or 16) * int(
            st.get("full_steps_per_rotation") or 200)
        geo[n] = (sd, rev, abs(grads[n][i]))
    out["current_cut"] = float(cut)
    if speed is None:
        v = default_speed([(g[1], g[2]) for g in geo.values()], vmax)
        if v >= vmax - 1e-9 and v < DEFAULT_SPEED:
            out["notes"].append("the speed is held at the printer's max_velocity "
                                "(%.0f mm/s)" % vmax)
    else:
        v = float(speed)
        if v > vmax + 1e-9:
            out["why"] = ("SPEED=%.0f is above the printer's max_velocity (%.0f "
                          "mm/s)" % (v, vmax))
            return out
        if v < MIN_SPEED:
            out["why"] = "SPEED must be at least %.0f mm/s" % MIN_SPEED
            return out
    out["speed"] = round(v, 2)
    amax = float((ml.info.get("limits") or {}).get("max_accel") or ACCEL)
    accel = min(ACCEL, amax)
    out["accel"] = accel
    ramp = v * v / (2.0 * accel)
    cruise = (hi - lo) - 2 * ramp - max(SETTLE_MM, SETTLE_S * v)
    out["cruise_mm"] = round(cruise, 1)
    out["seconds_per_stroke"] = round((hi - lo - 2 * ramp) / v + 2 * v / accel, 2) \
        if hi - lo > 2 * ramp else None
    any_ok = False
    slow = []
    for n in turning:
        sd, rev, share = geo[n]
        section, obj = _tmc(ml, n)
        st = (ml.info.get("steppers") or {}).get(n) or {}
        v_motor = v * share
        rps = v_motor / rev if rev else 0.0
        m = {"stepper": n, "section": section, "rev_mm": round(rev, 4),
             "turns_per_s": round(rps, 2), "autotune": _autotune(ml, n)}
        if obj is None or getattr(obj, "fields", None) is None:
            p = motor_plan(None, {}, 12e6, sd, v_motor)
            if section:
                p["driver"] = prefix(section)
                p["why"] = NO_READING.get(prefix(section)) or (
                    "no [%s] driver found in Klipper" % section)
        else:
            f = _fields_now(obj)
            p = motor_plan(section, f, _clock(obj), sd, v_motor)
            if p["ok"] and obj.fields.lookup_register(p["field"], None) is None:
                p.update(ok=False, why="Klipper's %s section does not know the "
                         "%s register, which holds the load reading"
                         % (prefix(section), p["reg"]))
            m["fields"] = f
            m["original"] = {c[0]: f.get(c[0]) for c in p["changes"]}
            now = _run_current(ml, obj) if p["ok"] else None
            if p["ok"] and now is None:
                m["current"] = {"can": False, "ok": True, "cut": 0.0, "why": (
                    "Klipper cannot set this driver's current while it runs, so "
                    "it stays as it is")}
            elif p["ok"]:
                cfg = ((st.get("driver") or {}).get("run_current")
                       if isinstance((st.get("driver") or {}).get("run_current"),
                                     (int, float)) else None)
                m["current"] = current_plan(now, cfg, cut, helper_facts(
                    _current_helper(ml, n, steppers.get(n)), f, section))
        m.update(p)
        if m["ok"]:
            m["reading"] = "%s (%s)" % (m["reg"] if m["reg"] != "DRV_STATUS"
                                        else "sg_result", m["source"])
            any_ok = True
            if rps < GOOD_REV_S:
                slow.append(n)
            if m["autotune"]:
                m["notes"].append(
                    "TMC Autotune is set up for this motor. The test reads the "
                    "driver as Autotune has left it and puts back what it "
                    "changes; a run made after Autotune's values changed is not "
                    "comparable with one made before")
        out["motors"].append(m)
    if slow:
        out["notes"].append(
            "at %.0f mm/s %s only %.1f turns per second. Below about one turn "
            "per second the driver's load reading says little (a rule of "
            "thumb): use a higher speed if the printer allows it"
            % (v, " and ".join(slow) + (" make" if len(slow) > 1 else " makes"),
               min(m["turns_per_s"] for m in out["motors"] if m["stepper"] in slow)))
    if cruise < MIN_TRAVEL:
        out["why"] = ("the %s travel is too short for a map at %.0f mm/s: only "
                      "%.0f mm at constant speed" % (A, v, max(0.0, cruise)))
        return out
    if not any_ok:
        out["why"] = _whys(out["motors"])
        return out
    low = [m for m in out["motors"] if m["ok"] and not (m.get("current") or {}).get("ok", True)]
    if low:
        out["current_refused"] = out["why"] = "; ".join(
            "%s: %s" % (m["stepper"], m["current"]["why"]) for m in low)
        return out
    if cut:
        for m in out["motors"]:
            if m["ok"] and not m["current"].get("can"):
                out["notes"].append("%s: %s" % (m["stepper"], m["current"]["why"]))
    out["ok"] = True
    return out


def cut_default(plans):
    """(per cent, sentence): the current reduction a drag map uses when none
    is asked for (0.44.0, Alan's decision on finding 44). None (0 %) when any
    motor read for these axes is read in StealthChop (TMC2209/2226, and a
    TMC2240 in StealthChop): Trinamic says that reading gets steadier with
    more current. 25 % less on the others. plans: axis_plan results."""
    stealth, other = [], []
    for p in plans:
        for m in p.get("motors") or []:
            if not m.get("ok"):
                continue
            name = "%s (%s)" % (m["stepper"], (m.get("driver") or "?").upper())
            if m.get("source") == "StealthChop":
                if name not in stealth:
                    stealth.append(name)
            elif name not in other:
                other.append(name)
    if stealth:
        return 0.0, ("No current reduction: %s %s read in StealthChop, where "
                     "Trinamic says the load reading is steadier with more "
                     "current." % (" and ".join(stealth),
                                   "is" if len(stealth) == 1 else "are"))
    if other:
        return CUT_DEFAULT, ("%.0f %% less current: the load reading of %s "
                             "shows the load more clearly at a lower current "
                             "(a rule of thumb)." % (CUT_DEFAULT, " and ".join(other)))
    return CUT_DEFAULT, ""


def _stop_on_stall(rec, A):
    """After a measured stroke (0.44.0, finding 17): a motor whose reading
    fell to zero and stayed there to the end of the stroke has most likely
    stalled; the strokes stop here (the caller's finally puts everything
    back) instead of driving on with a lost position."""
    for n, m in sorted(rec.items()):
        if not m.get("raw"):
            continue
        hit = stall_tail(m["raw"], m["v"], m.get("pos"), m.get("stroke"))
        if hit is not None:
            where = (" at about %s = %s mm" % (A, _fmt_mm(hit[1]))
                     if hit[1] is not None else "")
            raise MechError(
                "possible stall: the load reading of %s fell to zero%s and "
                "stayed there, so the motor may have lost steps. The test was "
                "stopped; home the printer again (G28) before you print" % (n, where))


def _whys(motors):
    """"stepper_x and stepper_y: <reason>", one part per reason."""
    by = {}
    for m in motors:
        by.setdefault(m.get("why") or "no load reading", []).append(m["stepper"])
    return "; ".join("%s: %s" % (" and ".join(names), why) for why, names in by.items())


def info(ml):
    """For the dashboard: per axis the motors, their driver, whether the load
    can be read, whether the mode is switched for the test, and why not."""
    if ml.info is None:
        return {"available": False, "why": "MotionCal has no printer information yet"}
    kin = str(ml.info.get("kinematics") or "").lower()
    out = {"available": False, "why": "", "label": LABEL, "axes": {},
           "passes_default": 3, "passes_max": MAX_PASSES, "speed_min": MIN_SPEED,
           "speed_default": DEFAULT_SPEED, "current_cuts": list(CUTS),
           "current_cut_default": CUT_DEFAULT, "current_cut_max": CUT_MAX,
           "speed_max": float((ml.info.get("limits") or {}).get("max_velocity") or 0.0),
           "good_turns_per_s": GOOD_REV_S, "margin": MARGIN, "kinematics": kin}
    if kin in getattr(ml, "UNSUPPORTED_KIN", ()) or "x" not in (ml.info.get("axes") or {}):
        out["why"] = ("%s printers are not supported: the test needs separate X "
                      "and Y axes" % (kin or "this kind of"))
        return out
    try:
        mid = _mid(ml)
        steppers, grads = _gradients(ml, [mid[0], mid[1], 0.0])
    except Exception as e:
        out["why"] = "%s" % (e,)
        return out
    for axis in ("x", "y"):
        p = axis_plan(ml, axis, None, grads, steppers)
        for m in p["motors"]:
            m.pop("fields", None)
        out["axes"][axis] = p
    ok = [a for a in ("x", "y") if out["axes"][a]["ok"]]
    out["available"] = bool(ok)
    # 0.44.0 (finding 44): the default reduction per choice the dialog offers
    out["cut_defaults"], out["cut_why"] = {}, {}
    for key, axes in (("X", ("x",)), ("Y", ("y",)), ("XY", ("x", "y"))):
        c, why = cut_default([out["axes"][a] for a in axes])
        out["cut_defaults"][key] = int(round(c))
        out["cut_why"][key] = why
    if not ok:
        wx, wy = out["axes"]["x"]["why"], out["axes"]["y"]["why"]
        out["why"] = ("no motor of X or Y has a driver whose load reading "
                      "MotionCal can use. " + (
                          "%s." % wx if wx == wy else "X: %s. Y: %s." % (wx, wy)))
    return out


def _axes_asked(gcmd):
    a = str(gcmd.get("AXIS", "XY") or "XY").strip().lower()
    if a not in ("x", "y", "xy"):
        raise gcmd.error("MotionCal: AXIS must be X, Y or XY")
    return list(a)


def _options(ml, gcmd):
    vmax = float((ml.info.get("limits") or {}).get("max_velocity") or 0.0) or 100.0
    speed = gcmd.get_float("SPEED", None, above=0.)
    passes = gcmd.get_int("PASSES", 3, minval=1, maxval=MAX_PASSES)
    if speed is not None and speed > vmax:
        raise gcmd.error("MotionCal: SPEED=%.0f is above the printer's max_velocity "
                         "(%.0f mm/s)" % (speed, vmax))
    if speed is not None and speed < MIN_SPEED:
        raise gcmd.error("MotionCal: SPEED must be at least %.0f mm/s" % MIN_SPEED)
    cut = gcmd.get_float("CURRENT_CUT", None, minval=0., maxval=CUT_MAX)
    return speed, passes, cut


def _default_cut(ml, axes, speed):
    """CURRENT_CUT not given: the rule of cut_default for the asked axes."""
    try:
        plans = [axis_plan(ml, a, speed) for a in axes]
    except Exception:
        logging.exception("MotionCal: drag map default current not worked out")
        return CUT_DEFAULT, ""
    return cut_default(plans)


def cmd_test_drag(ml, gcmd):
    """MOTIONCAL_TEST_DRAG [AXIS=X|Y|XY] [SPEED=100] [PASSES=3]
    [CURRENT_CUT=25] CONFIRM=1"""
    from .. import exp_stealth
    ml._need_info(gcmd)
    exp_stealth.refuse_if_busy(ml, gcmd)
    axes = _axes_asked(gcmd)
    speed, _passes, cut = _options(ml, gcmd)
    if cut is None:
        cut, why = _default_cut(ml, axes, speed)
        if why:
            gcmd.respond_info("MotionCal: drag map: %s" % why)
    if not ml._guard(gcmd):
        return
    # refused before a run is made when nothing could be measured
    try:
        plans = {a: axis_plan(ml, a, speed, cut=cut) for a in axes}
    except MechError as e:
        raise gcmd.error("MotionCal: %s" % e)
    low = [(a, plans[a]["current_refused"]) for a in axes if plans[a].get("current_refused")]
    if low:
        # a current too low to move the axis is refused for the whole
        # command, not only for that axis
        raise gcmd.error("MotionCal: CURRENT_CUT=%.0f refused. %s. Nothing moved"
                         % (cut, " ".join("%s: %s." % (a.upper(), w) for a, w in low)))
    if not any(p["ok"] for p in plans.values()):
        raise gcmd.error("MotionCal: no drag map possible. " + " ".join(
            "%s: %s." % (a.upper(), plans[a]["why"]) for a in axes))
    ml._execute(gcmd, ["drivers", "drag"])


COMMANDS = (("TEST_DRAG", cmd_test_drag,
             "Rail drag map: the motor load along X and Y at one constant speed "
             "[AXIS=X|Y|XY] [SPEED=100] [PASSES=3] [CURRENT_CUT=25] CONFIRM=1"),)


def _set_field(ml, name, field, value):
    ml.gcode.run_script_from_command("SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                                     % (name, field, int(value)))


CURRENT = "@current"    # in the list of what a test changed: the run current


def _set_current(ml, name, amps):
    """The run current, the way a user or a macro sets it while Klipper
    runs. HOLDCURRENT is not given: Klipper keeps the hold current that was
    asked for (and never lets it be above the run current)."""
    ml.gcode.run_script_from_command("SET_TMC_CURRENT STEPPER=%s CURRENT=%.6f"
                                     % (name, amps))


def _restore_current(ml, name, obj, was):
    """Put the run current back, then every current field of the driver
    that is not exactly as it was before the test. The fields are put back
    also when Klipper refuses the current: the driver must not stay at the
    lower one."""
    refused = None
    try:
        _set_current(ml, name, was["back"])
    except Exception as e:
        refused = e
        logging.exception("MotionCal: SET_TMC_CURRENT for %s refused", name)
    f = obj.fields
    for k, v in was["fields"].items():
        if int(f.get_field(k)) != v:
            _set_field(ml, name, k, v)
    if refused is not None:
        # the driver is as it was. That is all there is in Klipper; Kalico
        # also remembers a run current of its own, which is now the lower one
        got = _run_current(ml, obj)
        if was.get("req") is not None or got is None or \
                abs(got - was["now"]) > 0.03 * was["now"]:
            raise refused


def _print_time(ml):
    mcu = ml.printer.lookup_object("mcu")
    return mcu.estimated_print_time(ml.reactor.monotonic())


def locate(segs, t, i):
    """(position along axis i, speed) at print time t, from the pieces of a
    move as Klipper recorded them: (start time, duration, start speed,
    acceleration, start position, direction). (None, None) when t lies in
    none of them."""
    for pt, mt, sv, acc, start, r in segs:
        if pt <= t <= pt + mt:
            dt = t - pt
            return start[i] + r[i] * (sv + 0.5 * acc * dt) * dt, abs(sv + acc * dt)
    return None, None


def _segments(ml, th, t0, t1):
    """The pieces of the move queued between print times t0 and t1, from
    Klipper's own record of the toolhead's moves. It is read once the move
    is over: Kalico and older Klipper keep a move there only from then on.
    If the record does not hold the whole move yet, Klipper is asked to
    finish its step generation and the record is read again."""
    dtq = ml.motion_report.dtrapqs.get("toolhead")
    if dtq is None:
        raise MechError("Klipper's record of the toolhead's moves (motion_report) "
                        "is not there, so a reading cannot be given a position")
    segs = []
    for attempt in range(6):
        moves, _keep = dtq.extract_trapq(t0 - 0.5, t1 + 0.5)
        segs = [(m.print_time, m.move_t, m.start_v, m.accel,
                 (m.start_x, m.start_y, m.start_z), (m.x_r, m.y_r, m.z_r)) for m in moves]
        covered = sum(mt for pt, mt, sv, acc, st, r in segs
                      if pt >= t0 - 0.05 and pt + mt <= t1 + 0.05 and (sv or acc))
        if covered >= (t1 - t0) - 0.3:
            break
        try:
            if attempt and not ml._inline_work():
                ml.reactor.pause(ml.reactor.monotonic() + 0.05)
            th.flush_step_generation()
        except Exception:
            logging.exception("MotionCal: drag map: flushing the moves failed")
    return segs


def _read_one(obj, m):
    """One load reading: (value, None) or (None, why it is not one)."""
    try:
        val = int(obj.mcu_tmc.get_register(m["reg"]))
    except Exception as e:
        return None, "%s" % (e,)
    f = obj.fields
    if m["reg"] == "DRV_STATUS":
        try:
            if f.lookup_register("stealth", None) == "DRV_STATUS" and \
                    f.get_field("stealth", val, "DRV_STATUS"):
                return None, "stealth"
        except Exception:
            pass
    return int(f.get_field(m["field"], val, m["reg"])), None


def _sample_stroke(ml, motors, objs, t0, t1):
    """Read every motor's load again and again until the move that was just
    queued (print time t0..t1) has ended. Returns {stepper: {"t": [print
    time in the middle of each read], "raw": [...], "failed", "stealth_seen"}}."""
    reactor = ml.reactor
    got = {m["stepper"]: {"t": [], "raw": [], "failed": 0, "stealth_seen": 0}
           for m in motors}
    inline = bool(ml._inline_work())
    if inline:
        # Klipper's batch mode: time does not pass, so the readings are taken
        # at evenly spaced times of the move
        n = int(min(400, max(0, (t1 - t0) / PERIOD)))
        times = [t0 + (k + 0.5) * PERIOD for k in range(n)]
    deadline = reactor.monotonic() + (t1 - t0) + 10.0
    k = 0
    while True:
        if inline:
            if k >= len(times):
                break
            now = times[k]
        else:
            now = _print_time(ml)
            if now >= t1 or reactor.monotonic() > deadline:
                break
            if now < t0:
                reactor.pause(reactor.monotonic() + min(0.05, t0 - now))
                continue
        k += 1
        began = reactor.monotonic()
        for m in motors:
            r = got[m["stepper"]]
            ta = now if inline else _print_time(ml)
            val, why = _read_one(objs[m["stepper"]], m)
            tb = now if inline else _print_time(ml)
            if val is None:
                r["failed"] += 1
                if why == "stealth":
                    r["stealth_seen"] += 1
                continue
            r["t"].append((ta + tb) / 2.0)
            r["raw"].append(val)
        if not inline:
            reactor.pause(max(began + PERIOD, reactor.monotonic() + 0.001))
    return got


def _place(got, segs, i, stroke, into):
    """Give every reading of a stroke its position and speed and add it to
    what the run keeps."""
    for name, g in got.items():
        r = into[name]
        r["failed"] += g["failed"]
        r["stealth_seen"] += g["stealth_seen"]
        for t, val in zip(g["t"], g["raw"]):
            pos, vel = locate(segs, t, i)
            if pos is None:
                continue
            r["stroke"].append(stroke)
            r["pos"].append(round(pos, 3))
            r["v"].append(round(vel, 3))
            r["raw"].append(val)


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, separators=(",", ":"))
    os.replace(tmp, path)


def run(ml, gcmd, run_dir, center, meta):
    """The test itself, as test "drag" of a run. Whatever it changes in a
    driver is put back when it ends, also when it fails or is stopped."""
    axes = _axes_asked(gcmd)
    speed, passes, cut = _options(ml, gcmd)
    cut_why = None
    if cut is None:
        cut, cut_why = _default_cut(ml, axes, speed)
    th = ml._toolhead()
    vmax, amax = ml._cfg_limits()
    mid = _mid(ml)
    z = center[2]
    steppers, grads = _gradients(ml, [mid[0], mid[1], z])
    res = meta["drag"] = {"label": LABEL, "axes": {}, "skipped": {}, "passes": passes,
                          "speed_asked": speed, "notes": [], "restored": None,
                          "current_cut": cut}
    if cut_why is not None:
        res["current_cut_default"] = True
        res["current_cut_why"] = cut_why
    plans = []
    for a in axes:
        p = axis_plan(ml, a, speed, grads, steppers, cut=cut)
        if p.get("current_refused"):
            raise MechError("CURRENT_CUT=%.0f refused. %s: %s. Nothing moved"
                            % (cut, a.upper(), p["current_refused"]))
        if p["ok"]:
            plans.append(p)
        else:
            res["skipped"][a] = p["why"]
            ml._msg(gcmd, "drag map %s skipped: %s" % (a.upper(), p["why"]))
    if not plans:
        raise MechError("no drag map possible. " + " ".join(
            "%s: %s." % (a.upper(), w) for a, w in sorted(res["skipped"].items())))
    data = {}
    n_strokes = sum(2 * passes + 2 for _ in plans)
    done = [0]
    for p in plans:
        axis = p["axis"]
        i = "xy".index(axis)
        A = axis.upper()
        motors = [m for m in p["motors"] if m["ok"]]
        objs = {m["stepper"]: _tmc(ml, m["stepper"])[1] for m in motors}
        rec = {m["stepper"]: {"stroke": [], "pos": [], "v": [], "raw": [],
                              "failed": 0, "stealth_seen": 0} for m in motors}
        data[axis] = {"motors": rec}
        plan_meta = dict(p)
        plan_meta["notes"] = list(p["notes"])
        plan_meta["motors"] = [{k: v for k, v in m.items() if k != "fields"}
                               for m in p["motors"]]
        plan_meta["warmup"] = True
        res["axes"][axis] = plan_meta
        for note in p["notes"]:
            ml._msg(gcmd, "drag map %s: %s" % (A, note))
        for m in motors:
            for note in m["notes"]:
                ml._msg(gcmd, "%s: %s" % (m["stepper"], note))
            if m["switch"]:
                ml._msg(gcmd, "%s is %s" % (m["stepper"], m["switch"]))
        ml._msg(gcmd, "drag map %s: %.0f mm/s from %s %.0f to %.0f, %d pass%s, "
                "reading %s" % (A, p["speed"], A, p["lo"], p["hi"], passes,
                                "" if passes == 1 else "es",
                                ", ".join("%s %s" % (m["stepper"], m["reading"])
                                          for m in motors)))
        a_pt = [mid[0], mid[1], z]
        b_pt = [mid[0], mid[1], z]
        a_pt[i], b_pt[i] = p["lo"], p["hi"]
        changed = []            # (stepper, field, original value), in order
        ended = None            # how the strokes ended: None, "stopped" or "failed"
        cut_done = []           # motors whose current was lowered
        from .. import exp_stealth
        hold = max([MODE_HOLD] + [exp_stealth.at1_hold(_clock(objs[m["stepper"]]))
                                  for m in motors])
        try:
            ml._move(a_pt, ml.travel_speed)
            th.wait_moves()
            for m in motors:
                for field, value in m["changes"]:
                    orig = m["original"].get(field)
                    if orig is None:
                        continue
                    changed.append((m["stepper"], field, orig))
                    _set_field(ml, m["stepper"], field, value)
            # The current, after the fields and before anything turns in the
            # measuring state: a StealthChop driver tunes itself for the
            # current it has, and the SGT search below must see the reading
            # as it will be measured (see the module text).
            for m in motors:
                c = m.get("current") or {}
                n = m["stepper"]
                if not cut or not c.get("can"):
                    continue
                f = objs[n].fields
                snap = {k: int(f.get_field(k)) for k in CUR_FIELDS
                        if f.lookup_register(k, None) is not None}
                changed.append((n, CURRENT, {"back": c["back"], "now": c["now"],
                                             "fields": snap, "req": c.get("req")}))
                _set_current(ml, n, c["target"])
                used = _run_current(ml, objs[n])
                cut_done.append(n)
                for pm in plan_meta["motors"]:
                    if pm["stepper"] == n:
                        pm["current"] = dict(c, used=None if used is None else round(used, 3))
                ml._msg(gcmd, "%s: run current %.2f A, %s for the measurement "
                        "(%.0f %% less)" % (n, c["now"], "%.2f A" % used if used is not None
                                             else "about %.2f A" % c["target"], cut))
                if m["source"] == "StealthChop" and f.lookup_register("irun", None) \
                        is not None and int(f.get_field("irun")) < STEALTH_IRUN_MIN:
                    plan_meta["notes"].append(
                        "%s: at this current the driver's setting is %d of 31; "
                        "the datasheets put the least for StealthChop's own "
                        "regulation at %d. A smaller reduction gives a steadier "
                        "reading" % (n, int(f.get_field("irun")), STEALTH_IRUN_MIN))
            if changed:
                th.dwell(hold)
                th.wait_moves()
            ml._set_limits(vmax, p["accel"])
            # motors now in a StealthChop that has not tuned itself yet
            fresh = [m["stepper"] for m in motors if m["source"] == "StealthChop"
                     and (any(c[0] in ("en_spreadcycle", "tpwmthrs") for c in m["changes"])
                          or m["stepper"] in cut_done)]
            if fresh:
                # a few slow steps bring the driver to run current, and the
                # standstill right after them is what it tunes its offset in
                near = list(a_pt)
                near[i] += NUDGE_MM
                ml._move(near, NUDGE_SPEED)
                ml._move(a_pt, NUDGE_SPEED)
                th.dwell(hold)
                th.wait_moves()
                plan_meta["stealth_tuned_first"] = fresh

            def stroke(s, forward, into, text):
                ml._stop_point()
                ml.web.progress(min(1., done[0] / float(n_strokes)),
                                "drag map %s: %s" % (A, text))
                t0 = th.get_last_move_time()
                ml._move(b_pt if forward else a_pt, p["speed"])
                t1 = th.get_last_move_time()
                got = _sample_stroke(ml, motors, objs, t0, t1) if into is not None else None
                th.wait_moves()
                if got is not None:
                    _place(got, _segments(ml, th, t0, t1), i, s, into)
                    if into is rec:
                        _stop_on_stall(rec, A)
                done[0] += 1
            # The warm-up: there and back once at least, not measured, so that
            # drivers and belts have settled. Where a StallGuard2 reading
            # sits at an end of its scale, SGT is shifted between these
            # strokes until it does not (SGT_TRIES times at most).
            shift = [m for m in motors if AUTO_SGT and m["reg"] == "DRV_STATUS"
                     and (m.get("fields") or {}).get("sgt") is not None]
            sgt = {m["stepper"]: int(m["fields"]["sgt"]) for m in shift}
            w = tries = 0
            while True:
                tmp = {m["stepper"]: {"stroke": [], "pos": [], "v": [], "raw": [],
                                      "failed": 0, "stealth_seen": 0} for m in motors}
                stroke(0, w % 2 == 0, tmp if shift else None, "warm-up")
                w += 1
                if fresh:
                    th.dwell(hold)
                    th.wait_moves()
                moved = False
                for m in shift:
                    n = m["stepper"]
                    new = sgt_step(tmp[n]["raw"], tmp[n]["v"], sgt[n], m["top"]) \
                        if tries < SGT_TRIES else None
                    if new is None:
                        continue
                    if not any(c[0] == n and c[1] == "sgt" for c in changed):
                        changed.append((n, "sgt", int(m["fields"]["sgt"])))
                    _set_field(ml, n, "sgt", new)
                    sgt[n] = new
                    moved = True
                if moved:
                    tries += 1
                if w >= 2 and w % 2 == 0 and not moved:
                    break
            for m in shift:
                n = m["stepper"]
                was = int(m["fields"]["sgt"])
                for pm in plan_meta["motors"]:
                    if pm["stepper"] == n:
                        pm.update(sgt_was=was, sgt_used=sgt[n])
                if sgt[n] != was:
                    note = sgt_note(n, was, sgt[n])
                    plan_meta["notes"].append(note)
                    ml._msg(gcmd, note)
            for s in range(2 * passes):
                stroke(s, s % 2 == 0, rec, "pass %d of %d, %s" % (
                    s // 2 + 1, passes, "there" if s % 2 == 0 else "back"))
        except BaseException as e:
            ended = "stopped" if type(e).__name__ == "Stopped" else "failed"
            if ended == "failed":
                plan_meta["broke_off"] = "%s" % (e,)
            plan_meta["ended"] = ended
            raise
        finally:
            try:
                th.wait_moves()
            except Exception:
                logging.exception("MotionCal: drag map: waiting for the moves failed")
            ok = True
            back_ok = []
            for name, field, orig in reversed(changed):
                try:
                    if field == CURRENT:
                        _restore_current(ml, name, objs[name], orig)
                        back_ok.append(name)
                    else:
                        _set_field(ml, name, field, orig)
                except Exception:
                    ok = False
                    logging.exception("MotionCal: restoring %s of %s failed", field, name)
                    meta["errors"].append(
                        "%s: %s was not put back to %s; restart Klipper to get the "
                        "driver back to its printer.cfg values" % (
                            name, "the run current" if field == CURRENT else field,
                            "%.2f A" % orig["now"] if field == CURRENT else orig))
            res["restored"] = ok if res["restored"] in (None, True) else False
            # A motor that runs StealthChop anyway and stays in it has tuned
            # itself for the lower current. It gets the standstill and the
            # short move again at its own current, so that its next move does
            # not start with what it learned during the test. (A motor that
            # was switched back to SpreadCycle needs none.)
            again = [m["stepper"] for m in motors if m["stepper"] in back_ok
                     and m["source"] == "StealthChop"
                     and not any(c[0] == "en_spreadcycle" for c in m["changes"])
                     and (m.get("fields") or {}).get("tpwmthrs", 0) < TPWMTHRS_MAX]
            try:
                if changed:
                    th.dwell(hold if again else MODE_HOLD)
                if again:
                    th.wait_moves()
                    here = list(th.get_position())[:3]
                    near = list(here)
                    near[i] += NUDGE_MM if here[i] + NUDGE_MM <= p["hi"] else -NUDGE_MM
                    ml._move(near, NUDGE_SPEED)
                    ml._move(here, NUDGE_SPEED)
                    th.dwell(hold)
                    th.wait_moves()
                    plan_meta["stealth_tuned_after"] = again
                ml._move([center[0], center[1], z], ml.travel_speed)
                th.wait_moves()
            except Exception:
                logging.exception("MotionCal: drag map: moving back failed")
            try:
                payload = json.loads(json.dumps(data))
                off = getattr(ml, "offload", None)
                if off is not None:
                    off(_write, _raw_path(run_dir), payload)
                else:
                    _write(_raw_path(run_dir), payload)
            except Exception:
                logging.exception("MotionCal: drag map: saving the readings failed")
                meta["errors"].append("drag map: the readings could not be saved")
        for m in motors:
            r = rec[m["stepper"]]
            got = len(r["raw"])
            if r["stealth_seen"] > max(5, got):
                res["notes"].append(
                    "%s: the driver said it was in StealthChop during most of the "
                    "move, where it gives no load reading of this kind" % m["stepper"])
            elif r["failed"] > max(5, got // 5):
                res["notes"].append("%s: %d of %d readings failed (the driver did "
                                    "not answer)" % (m["stepper"], r["failed"],
                                                     r["failed"] + got))
        ml._msg(gcmd, "drag map %s: %s readings" % (A, ", ".join(
            "%s %d" % (m["stepper"], len(rec[m["stepper"]]["raw"])) for m in motors)))
