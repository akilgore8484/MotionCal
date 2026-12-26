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
run without a reduction may be the better one; the dashboard says so. So
the run current of every motor that turns is lowered for the measurement by
CURRENT_CUT percent (0 to 50). The default (0.44.0, cut_default): 0 when a
motor is read in StealthChop (TMC2209/2226, and a TMC2240 in StealthChop),
25 otherwise. The current is set the way SET_TMC_CURRENT does it, and put
back in the same `finally`: with SET_TMC_CURRENT, and then field by field where the driver's current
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
     (0.45.0: for StallGuard2 drivers it starts on slow strokes and climbs to
     the test speed, search_speeds; the warm-up strokes are kept in the raw
     readings, marked as such, and left out of the map)
  4. the measured strokes
Put back in reverse: SGT, the current, then the fields of step 1.
MotionCal's phase correction mutes itself while a driver's current or mode
differs from what its table was made with (phase/engine.py compares irun,
globalscaler, vsense and the mode at every flush) and comes back by itself
once they are as before.

The limits used in the verdict (LIMITS below) are rules of thumb of
MotionCal's own, and the texts say so. 0.45.0: the limit of a run is 4 times
its scatter between passes, at least 3 % (from 3 passes on); a finding under
8 % is called small, from 8 % on clear; the difference between the two
motors of a two-motor axis is told as information (_differential).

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
STALL_ROOM = 10.0       # 0.44.1: mm the toolhead must stay inside every other
                        # axis's travel if one motor stalled for a whole stroke
LOW_SHARE = 0.15        # 0.44.1: a reading below this share of the stroke's own
LOW_AFTER = 8           # running median (after this many readings) is "near zero"
STALL_SIGMAS = 4.0      # 0.44.1: zeros count as a stall only on a reading that
                        # stands this many times its own noise clear of zero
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
SGT_TRIES = 10          # changes of SGT per axis at most (0.45.0: the slow
                        # strokes before the test speed included; 6 before)
# 0.45.0 (D6): the reading of a StallGuard2 driver falls as the speed rises
# (Alan's Mercury and SecKit runs: about 500 at 20-50 mm/s, 250 at 50-80,
# 165 at 100 with the same SGT; at 200 mm/s it sat at zero). So the SGT
# search starts on slow strokes, where the reading is clear of zero, and
# climbs to the test speed in steps of at most LADDER_RATIO: a reading kept
# clear of zero at one step is still clear at the next. Each stroke is
# checked for a stall as every other.
SEARCH_TURNS = 1.0      # turns per second of the motors for the first slow stroke
SEARCH_MIN = 30.0       # mm/s: ... but not slower than this
SEARCH_MAX = 50.0       # ... and not faster than this
LADDER_RATIO = 1.6      # from one speed of the search to the next, at most
STROKE_SHARE = 2.0 / 3.0    # 0.45.0 (D4): share of its strokes in which a feature
                            # must reach the limit on its own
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
    # 0.45.0 (D4): the limit of a run is "noise" x its scatter, at least
    # "floor" (from 3 passes on; "rise" stays the floor with 2 passes, of the
    # single motors' lines and of narrow spots, and is where a finding's size
    # is called "clear" instead of "small")
    "floor": 3.0,
    "diff_floor": 1.5,  # D5: the least limit for the difference between the motors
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


def motor_plan(section, f, f_clk, step_dist, v_motor, v_min=None):
    """What to read from one motor's driver at this motor speed, and what
    has to change in the driver for the measurement. v_min (0.45.0, R1-1):
    the lowest motor speed the test runs this driver at (the slow strokes of
    the SGT search); where StealthChop would be on there, a reading made in
    SpreadCycle needs StealthChop switched off for the whole test.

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
    lowest = min(v_motor, v_min) if v_min is not None else v_motor
    if spec["stealth"] and spec["spread"]:
        use = "stealth" if stealth_now else "spread"
        if use == "spread" and stealth_on and thr < TPWMTHRS_MAX and lowest < 1.25 * v_thr:
            # (0.45.0, R1-1: the slow strokes would run in StealthChop, where
            # this reading is not given)
            out["changes"].append(["en_pwm_mode", 0])
            out["switch"] = ("switched to SpreadCycle for the measurement and "
                             "back afterwards (the slower strokes of the test would "
                             "otherwise run in StealthChop, where this reading is not "
                             "given)")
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
        if stealth_on and thr < TPWMTHRS_MAX and lowest < 1.25 * v_thr:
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


def sgt_step(raw, v, sgt, top=1023, low=SG_LOW):
    """StallGuard2 only. From the readings of one warm-up stroke: the SGT to
    try next, or None when the reading is in range (or SGT is at its end).
    A higher SGT lifts the reading. Steps of 4 while the reading is right at
    an end of its scale, of 2 when it is only close to it. low: the least
    median reading taken as in range (0.45.0: higher on the slow strokes of
    the search, because the reading falls as the speed rises)."""
    vmax = max(v) if v else 0.
    vals = [r for r, vv in zip(raw, v) if vv >= 0.995 * vmax and vmax > 0]
    if len(vals) < 8:
        return None
    med = _median(vals)
    if med <= 0:
        step = 4
    elif med < low:
        step = 2
    elif med >= top:
        step = -4
    elif med > SG_HIGH:
        step = -2
    else:
        return None
    new = max(SGT_RANGE[0], min(SGT_RANGE[1], int(sgt) + step))
    return None if new == int(sgt) else new


def sgt_note(name, was, used, at=None, speed=None):
    """at: the speed of the stroke after which SGT was last changed; below
    the test speed (the slow strokes of the search) the note says so."""
    if at is not None and speed is not None and float(at) < float(speed) - 1e-6:
        why = ("at %.0f mm/s, on the way up to the test speed of %.0f mm/s, the "
               "reading was too close to the bottom of its scale to stay clear of it "
               "at the next speed (it falls as the speed rises)" % (at, speed))
    else:
        why = ("at the test speed the reading sat at or near the %s of its scale"
               % ("bottom" if used > was else "top"))
    return ("%s: SGT was set from %d to %d for the measurement and put back "
            "afterwards, because with the printer's own setting %s. Compare this run "
            "only with runs that used the same SGT" % (name, was, used, why))


def search_speeds(speed, motors):
    """0.45.0 (D6): the speeds of the slow strokes that come before the
    test speed in the SGT search, slowest first ([] when the test speed is
    slow already). The first: SEARCH_TURNS turns per second of the motor
    that turns slowest (below about one turn per second the reading says
    little), held to SEARCH_MIN..SEARCH_MAX mm/s; then up by at most
    LADDER_RATIO each. motors: the axis plan's motors (turns_per_s at the
    test speed)."""
    speed = float(speed)
    tps = [float(m.get("turns_per_s") or 0.0) for m in motors]
    tps = [t for t in tps if t > 0]
    v1 = speed * SEARCH_TURNS / min(tps) if tps else SEARCH_MAX
    v1 = max(SEARCH_MIN, min(SEARCH_MAX, v1))
    if v1 * 1.25 >= speed:
        return []
    n = int(math.ceil(math.log(speed / v1) / math.log(LADDER_RATIO) - 1e-9))
    return [round(v1 * (speed / v1) ** (j / float(n)), 1) for j in range(n)]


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
        # placed where the first zero was read. 0.44.1: only on a reading
        # that stands clear of zero (_credible), as the check while the test
        # runs: zeros on a reading that hovers near zero are no stall
        credible = False
        if len(raw) and len(v) == len(raw) and float(np.max(v)) > 0:
            lv, nz = _level(raw[v >= 0.995 * float(np.max(v))])
            credible = _credible(lv, nz)
        tail = stall_tail(raw, v, pos) if credible else None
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
        if best is not None and credible:
            n0 = int(np.sum(keep & (raw <= 0)))
            stalls.append({"motor": name, "readings": best[0],
                           "share": round(n0 / float(max(1, int(np.sum(keep)))), 3),
                           "at": round(float(np.median(best[1])), 1)})
            continue
        # 0.44.1: the check made while the test runs, stroke by stroke (it
        # also finds a reading that fell to near zero, not to zero)
        seen_lv = None
        for sk in sorted(set(strokes.tolist())):
            sel = strokes == sk
            ev = stroke_stall(raw[sel].tolist(), v[sel].tolist(),
                              pos[sel].tolist() if len(pos) == len(raw) else None, seen_lv)
            if ev is not None:
                stalls.append({"motor": name, "readings": ev["readings"],
                               "share": round(ev["readings"] / float(max(1, int(np.sum(keep)))), 3),
                               "at": None if ev["at"] is None or ev.get("whole")
                               else round(ev["at"], 1),
                               "persists": bool(ev["persists"]), "low": bool(ev.get("low"))})
                break
            vs = v[sel]
            lv, nz = _level(raw[sel][vs >= 0.995 * float(np.max(vs))]) if len(vs) else (None, None)
            if _credible(lv, nz):
                seen_lv = lv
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
                "The load reading of %s fell to %s %s%s. Zero is where the driver "
                "sees a stalled motor, so the motor may have lost steps and the "
                "printer's position may be off. Home the printer again before you "
                "print.%s" % (who, "near zero (under %.0f %% of its usual reading)"
                              % (100 * LOW_SHARE) if st.get("low") else "zero", where,
                              " and stayed there" if st.get("persists") else "", less)))
            out["verdict"] = "stall"
            out["headline"] = "possible stall %s: home again" % where
            out["check"] = ["Home the printer again (G28) before you print."] + (
                ["Run the test again with a smaller current reduction."] if cut else []) + \
                CHECK["tight"][:2] + [c for c in out["check"] if c not in CHECK["tight"][:2]]
    fault = rec.get("fault") or {}
    if fault.get("kind") == "stall" and out["verdict"] != "stall":
        # 0.44.1: seen while the test ran (also in a warm-up stroke, whose
        # readings are not kept), not in the stored readings
        where = ("at about %s = %s mm" % (A, _fmt_mm(fault["at"]))
                 if fault.get("at") is not None and not fault.get("whole") else "")
        out["findings"].insert(0, {"kind": "stall", "motor": fault.get("motor"),
                                   "at": fault.get("at"), "readings": fault.get("readings"),
                                   "persists": bool(fault.get("persists")),
                                   "during": fault.get("during"), "wide": False,
                                   "share": None, "while_running": True})
        # (R3-5: the words of the fault's own kind, as the console said them)
        zero = ("near zero (under %.0f %% of its usual reading)" % (100 * LOW_SHARE)
                if fault.get("low") else "zero")
        if fault.get("whole"):
            zero += " for the whole stroke"
        out["text"].insert(0, (
            "The load reading of %s fell to %s%s%s while the test ran. Zero is "
            "where the driver sees a stalled motor, so the motor may have lost "
            "steps; the test was stopped there.%s%s" % (
                fault.get("motor") or "a motor", zero, " " + where if where else "",
                " (%s)" % fault["during"] if fault.get("during") else "",
                # (0.45.0, D6: the reading fell away as the speed rose)
                " If the axis ran freely, the reading at %.0f mm/s and this motor "
                "current is too low to show a stall (it read about %d at %.0f mm/s): "
                "use a lower speed or a smaller current reduction." % (
                    float(fault.get("speed") or 0.0), int(fault.get("level") or 0),
                    float(fault["seen_speed"])) if fault.get("seen_speed") else "",
                less)))
        out["verdict"] = "stall"
        out["headline"] = "possible stall%s: home again" % (" " + where if where else "")
        out["check"] = ["Home the printer again (G28) before you print."] + (
            ["Run the test again with a smaller current reduction."] if cut else []) + \
            CHECK["tight"][:2]
    if fault:
        out["fault"] = dict(fault)
        if rec.get("unhomed"):
            out["fault"]["unhomed"] = rec["unhomed"]
            out["text"].append("After it: %s." % str(rec["unhomed"]).rstrip("."))
        if fault.get("kind") == "return":
            # 0.45.0 (M3)
            out["text"].append(
                "After the test %s. MotionCal moved nothing more and ran no further "
                "axis.%s" % (str(fault.get("during") or "the move back failed").rstrip("."),
                             "" if fault.get("lost") else
                             " The position is known: the move was refused before "
                             "anything ran."))
        elif fault.get("kind") == "nudge":
            out["text"].append(
                "%s. MotionCal moved nothing more and ran no further axis. The position is "
                "known: the move was refused before anything ran." % (
                    str(fault.get("during") or "The short tuning move failed").rstrip(".")
                    [:1].upper() + str(fault.get("during") or "the short tuning move "
                                       "failed").rstrip(".")[1:]))
        elif fault.get("kind") == "rehome":
            out["text"].insert(0, (
                "Homing X and Y again during the warm-up failed (%s). MotionCal moved "
                "nothing more, and the printer's position is not known. Home the printer "
                "(G28) and check that homing works before you move or print; after a failed "
                "homing Klipper switches the motors off, so the toolhead may have been moved."
                % str(fault.get("error") or "").rstrip(".")))
        elif fault.get("kind") == "wait":
            out["text"].append(
                "Waiting for the moves to finish failed (%s), so what the printer did "
                "since is not known for certain." % str(fault.get("during") or "").rstrip("."))
        if fault.get("kind") in ("stall", "unchecked", "restore", "shutdown", "wait") and \
                not fault.get("moved_after", True):
            out["text"].append(
                "MotionCal moved nothing after that: the toolhead was left where "
                "the test stopped.")
        for f_ in fault.get("failed") or []:
            out["text"].append("Not put back: %s. Restart Klipper (FIRMWARE_RESTART) "
                               "to get the driver back to its printer.cfg values."
                               % str(f_).rstrip("."))
    if rec.get("broke_off") and fault.get("kind") not in ("stall", "rehome"):
        bo = str(rec["broke_off"]).rstrip(".")
        # (0.45.0, R2-9: a run stored by 0.44.1 carries advice that is gone)
        k = bo.find(". For a StallGuard2 driver a higher SGT lifts the reading")
        if k >= 0:
            bo = bo[:k]
        old_why = "either the driver gives no usable reading here, or the motor stalled"
        if old_why in bo:
            bo = bo.replace(old_why, "either the reading at this speed and motor current is "
                            "too low to show a stall, or the motor stalled")
            k = -1 if "Run the test again" in bo else 0
        if k >= 0:
            bo += ". Run the test again at a lower speed or with a smaller current " \
                "reduction (CURRENT_CUT)"
        out["text"].insert(0, (
            "The test broke off during a stroke (%s). If a motor skipped, the "
            "printer's position is off: home the printer again before you "
            "print.%s" % (bo, less)))
    return out


def _no_reading_why(name, rec):
    """Why a motor has no stored reading (0.45.0, D8: a test that stopped in
    the warm-up is not a driver that gave no reading; say what it read)."""
    last = None
    for w in rec.get("warmup_strokes") or []:
        r = (w.get("motors") or {}).get(name)
        if r is not None:
            last = (w, r)
    if last is not None:
        w, r = last
        return ("no measured stroke was made: the test stopped in the warm-up; in "
                "its last warm-up stroke (%.0f mm/s) %s" % (
                    float(w.get("speed") or 0.0), _read_words(name, r)))
    if rec.get("fault") or rec.get("broke_off") or rec.get("ended"):
        return "no measured stroke was made before the test stopped"
    return "the driver gave no reading during the move"


def _pairs(usable, rec):
    """0.45.0 (D1, MC-441-01): passes are complete there-and-back pairs.
    -> (P, complete, counts): P the passes the arrays hold (partial ones
    included, so their readings still show on the chart), complete the
    passes p whose strokes 2p and 2p+1 both have enough readings at
    constant speed on every usable motor, counts {"requested", "completed"
    (both strokes ran and were stored), "usable" (len(complete))}."""
    import collections
    P, good, ran = 1, [], []
    for name, u in usable.items():
        st = [int(s) for s in u["st"].tolist()]
        if st:
            P = max(P, max(st) // 2 + 1)
        cnt = collections.Counter(st)
        medc = _median(list(cnt.values())) or 0
        # (0.45.0, R2-6: a stroke that is short of readings next to the others
        # is cut short; at high speed on a short axis every stroke has few)
        good.append(set(s for s, c in cnt.items() if c >= max(4, 0.4 * medc)))
    for name, m in (rec.get("motors") or {}).items():
        st = m.get("stroke") or []
        if len(m.get("raw") or []):
            ran.append(set(int(s) for s in st))
    complete = [p for p in range(P) if all(2 * p in g and 2 * p + 1 in g for g in good)]
    done = 0
    if ran:
        top = max([max(r) for r in ran if r] or [-1])
        done = sum(1 for p in range(top // 2 + 1)
                   if all(2 * p in r and 2 * p + 1 in r for r in ran))
    req = rec.get("passes")
    return P, complete, {"requested": int(req) if isinstance(req, (int, float)) else None,
                         "completed": int(done), "usable": len(complete)}


def _fmt_lim(v):
    """A limit as the texts print it (0.45.0, R2-8): one decimal under 10 %,
    so that the number printed is the one used."""
    v = float(v)
    return ("%.1f" % v) if v < 10.0 else ("%.0f" % v)


def _npass(k):
    return "%d pass%s" % (k, "" if k == 1 else "es")


def _periodic(findings, rec, A):
    """0.45.0 (R2-10): three or more spots on one line (the motors' average,
    or one motor's) at about equal spacing, 25-80 mm, are one thing that
    repeats along the travel, as a pulley or idler that runs out of round
    does once per turn. Every gap must be within 20 % of a whole multiple
    (1 to 4) of the spacing (a turn whose spot stayed under the limit leaves
    a double gap). -> [(finding of kind "periodic", the spots it replaces)]."""
    revs = [float(m.get("rev_mm")) for m in (rec.get("motors") or {}).values()
            if isinstance(m.get("rev_mm"), (int, float)) and m.get("rev_mm")]
    rev = revs[0] if revs else None
    out = []
    lines = {}
    for f in findings:
        if f["kind"] in ("tight", "one_way") and not f.get("wide"):
            lines.setdefault(f.get("motor"), []).append(f)
    for motor, sp in lines.items():
        sp = sorted(sp, key=lambda f: f["at"])
        if len(sp) < 3:
            continue
        gaps = [b_["at"] - a_["at"] for a_, b_ in zip(sp, sp[1:])]
        small = [g for g in gaps if g <= 1.5 * min(gaps)]
        g = _median(small)
        if not g or not (25.0 <= g <= 80.0):
            continue
        ks = [x / g for x in gaps]
        if any(round(k) < 1 or round(k) > 4 or abs(k - round(k)) > 0.2 for k in ks):
            continue
        if sum(1 for k in ks if round(k) == 1) * 2 < len(ks):
            continue
        f = {"kind": "periodic", "period": round(g, 1), "count": len(sp),
             "at": [x["at"] for x in sp], "rise": round(max(x["rise"] for x in sp), 1),
             "from": sp[0]["from"], "to": sp[-1]["to"], "motor": motor,
             "pulley_turn": bool(rev and abs(g - rev) <= 0.2 * rev), "rev_mm": rev,
             "confirmed": all(x.get("confirmed", True) for x in sp)}
        if motor is None:
            f.pop("motor")
        out.append((f, sp))
    return out


def _size_word(rise):
    """0.45.0 (D4): "small" below 8 %, "clear" from 8 % on."""
    return "small" if float(rise) < LIMITS["rise"] else "clear"


def _pct(v):
    """A size for the text: whole per cent, but one decimal where rounding
    would carry a small one up to 8 % ("about 7.6 %", never a small 8 %)."""
    v = float(v)
    if LIMITS["rise"] - 0.5 <= v < LIMITS["rise"]:
        return "%.1f" % (math.floor(v * 10.0) / 10.0)
    return "%.0f" % v


def _map_axis(axis, rec):
    """The map for one axis from its stored readings.

    rec: {"lo", "hi", "speed", "passes", "motors": {name: {"driver",
    "source", "top", "stroke" [...], "pos" [...], "v" [...], "raw" [...],
    "failed"}}}. stroke: 0, 1, 2, ...; even strokes run toward the high end
    of the axis ("fwd"), odd ones back. 0.45.0: a pass is a complete pair of
    strokes there and back, read on every motor (D1); the limit comes from
    the noise of the run (D4: 4 x the scatter between passes, at least 3 %
    from 3 passes on); a place needs 3 passes with a reading in both
    directions to be confirmed (D2); the difference between the two motors
    of a two-motor axis is looked at on its own (D5, information only)."""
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
            mo["why"] = m.get("why") or _no_reading_why(name, rec)
            continue
        # the constant-speed part, without its first and last moments
        keep = (v >= 0.995 * top_v) & (pos >= lo + trim) & (pos <= hi - trim)
        raw, pos, st = raw[keep], pos[keep], st[keep]
        n = len(raw)
        mo["samples"] = int(n)
        n_strokes = len(set(st.tolist()))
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
    P, cp, out["pass_counts"] = _pairs(usable, rec)
    passes = len(cp)
    out["passes"] = passes
    span = (hi - lo) - 2 * trim
    n_st = len(set(int(s) for u in usable.values() for s in u["st"].tolist())) or 1
    per_stroke = min(len(u["raw"]) for u in usable.values()) / float(n_st)
    nb = int(max(6, min(40, round(span / 10.0))))
    nb = int(max(4, min(nb, per_stroke // 3)))
    edges = np.linspace(lo + trim, hi - trim, nb + 1)
    centers = (edges[:-1] + edges[1:]) / 2.0
    out["bins"] = [round(float(c), 1) for c in centers]
    dirs = ("fwd", "back")
    import warnings
    # per motor: [direction][pass][bin] the median load of each stroke in
    # each bin (the line), its median raw reading, and (0.44.1, RDM-01) the
    # hardest reading of each stroke in each bin, for features narrower
    # than a bin; K: readings per stroke and bin. Every pass that has
    # readings is held (a pass cut short shows on the chart); only the
    # complete passes (cp) are judged.
    per, hard, counts = {}, {}, {}
    for name, u in usable.items():
        idx = np.clip(np.digitize(u["pos"], edges) - 1, 0, nb - 1)
        L = np.full((2, P, nb), np.nan)
        R = np.full((2, P, nb), np.nan)
        N = np.full((2, P, nb), np.nan)
        NPos = np.full((2, P, nb), np.nan)
        K = np.zeros((2, P, nb), dtype=int)
        half_bin = (edges[1] - edges[0]) / 2.0
        for d in (0, 1):
            for p in range(P):
                sel = (u["st"] == 2 * p + d)
                if not np.any(sel):
                    continue
                for b in range(nb):
                    s2 = sel & (idx == b)
                    if np.any(s2):
                        L[d, p, b] = np.median(u["load"][s2])
                        R[d, p, b] = np.median(u["raw"][s2])
                        K[d, p, b] = int(np.sum(s2))
                    # the hardest reading over the bin and half a bin on each
                    # side: a narrow feature on a bin edge falls into one bin
                    # in one stroke and the next in another
                    sw = sel & (u["pos"] >= edges[b] - half_bin) & \
                        (u["pos"] < edges[b + 1] + half_bin)
                    if np.any(sw):
                        k = int(np.argmax(np.where(sw, u["load"], -np.inf)))
                        N[d, p, b], NPos[d, p, b] = u["load"][k], u["pos"][k]
        per[name], hard[name], counts[name] = (L, R), (N, NPos), K
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out["motors"][name]["load"] = {
                dn: _list(np.nanmedian(L[d], axis=0)) for d, dn in enumerate(dirs)}
            out["motors"][name]["raw"] = {
                dn: _list(np.nanmedian(R[d], axis=0), 0) for d, dn in enumerate(dirs)}
    out["resolution"] = _resolution(usable, counts, edges, lo, hi, trim, passes)
    names = sorted(usable)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        C_all = np.mean(np.array([per[n][0] for n in names]), axis=0)  # [dir][pass][bin]
        chart = np.nanmedian(C_all, axis=1)
        C = C_all[:, cp, :]
        NC = np.mean(np.array([hard[n][0][:, cp, :] for n in names]), axis=0)
        # where the hardest reading was, from the motor that read it hardest
        NA = np.array([hard[n][0][:, cp, :] for n in names])
        PA = np.array([hard[n][1][:, cp, :] for n in names])
        pick = np.argmax(np.where(np.isfinite(NA), NA, -np.inf), axis=0)
        NP = np.take_along_axis(PA, pick[None], axis=0)[0]
        line = np.nanmedian(C, axis=1) if passes else chart              # [dir][bin]
        # 0.44.1 (RDM-06): each stroke's own median is taken off first, so
        # that a reading that drifts from one pass to the next as a whole
        # does not count as scatter
        scatter, Cl = _scatter(C)
    out["load"] = {dn: _list(chart[d]) for d, dn in enumerate(dirs)}
    out["scatter"] = None if scatter is None else round(scatter, 2)
    thr = _threshold(scatter, passes)
    out["threshold"] = round(thr, 1)
    out["status"] = "ok"
    left = [n for n in sorted(out["motors"]) if n not in usable]
    for n in left:
        out["notes"].append("%s is left out: %s" % (n, out["motors"][n]["why"]))
    sc_text = ("scatter %.0f %%" % scatter) if scatter is not None else "one pass"
    have = [int(np.sum(np.isfinite(line[d]))) for d in (0, 1)]
    if not passes or min(have) < max(2, nb // 2):
        # (a test that was stopped during its first pass)
        out.update(status="unsure", verdict="no_verdict", headline="no verdict (not finished)")
        out["text"] = [
            "The test ended before one whole pass of %s, there and back, was measured "
            "on every motor, so there is no verdict. The chart shows what was read." % A]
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
    # the trend along the travel, and what stands out from it. (A trend is
    # told from 8 % on, whatever the limit for spots: a rail that reads a
    # little higher at one end is common and says little.)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        both = np.nanmean(line, axis=0)
    width = float(centers[-1] - centers[0]) or 1.0
    slope = _theil_sen(centers, both)
    rise = slope * width
    rise_d = [_theil_sen(centers, line[d]) * width for d in (0, 1)]
    thr_t = max(thr, LIMITS["rise"])
    trend = abs(rise) >= thr_t and all(
        r * rise > 0 and abs(r) >= thr_t / 2.0 for r in rise_d)
    tilt = slope * (centers - float(np.median(centers))) if trend else np.zeros(nb)
    base, base0 = _base(line, tilt)
    findings = _spots(line, Cl, base, base0, thr, centers, edges, hi - lo)
    if len(names) > 1 and passes >= 3:
        # 0.45.0 (R2-7): the same motor (or both) must carry a spot of the
        # average stroke after stroke: at least one motor reaches the limit on
        # its own in all strokes of a one-way spot, in STROKE_SHARE of those of a
        # two-way one. Short load bursts land on one motor in one stroke and on
        # the other in the next.
        E_n = {}
        for n in names:
            with np.errstate(all="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                E_n[n] = _scatter(per[n][0][:, cp, :])[1] - base0[:, None, :]
        keep = []
        for f in findings:
            a, b = f["bins"]
            ds = [dirs.index(f["dir"])] if f["kind"] == "one_way" else \
                [d for d in (0, 1) if (f.get("rise_dir") or {}).get(dirs[d], thr) >= thr] or [0, 1]
            best = 0.0
            for n in names:
                with np.errstate(all="ignore"), warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    g = np.nanmax(E_n[n][ds][:, :, a:b + 1], axis=2)
                m_ = int(np.sum(np.isfinite(g)))
                k_ = int(np.sum(np.where(np.isfinite(g), g, -1e9) >= thr))
                if m_:
                    best = max(best, k_ / float(m_))
            if best >= (5.0 / 6.0 if f["kind"] == "one_way" else STROKE_SHARE) - 1e-9:
                keep.append(f)
        findings = keep
    for f in findings:
        f["limit"] = round(thr, 2)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        own_lines = {n: np.nanmedian(per[n][0][:, cp, :], axis=1) for n in names}
    for f in findings:
        if f["kind"] not in ("tight", "one_way") or len(names) < 2:
            continue
        a, b = f["bins"]
        rows = [dirs.index(f["dir"])] if f["kind"] == "one_way" else [0, 1]
        shares = {}
        for n in names:
            ln = own_lines[n]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                own = ln - np.nanmedian(ln, axis=1)[:, None]
                shares[n] = float(np.nanmean(own[rows, a:b + 1]))
        f["motors"] = {n: round(v, 1) for n, v in shares.items()}
        hi_n = max(shares, key=lambda n: shares[n])
        if all(shares[n] < 0.3 * shares[hi_n] for n in names if n != hi_n):
            f["mainly"] = hi_n
            # 0.45.0 (R2-1): a spot carried by one motor is told with that
            # motor's own size (the average halves it); what the average shows
            # and the limit it passed are kept for the text
            with np.errstate(all="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                ownr = own_lines[hi_n] - _base(own_lines[hi_n], tilt)[0]
                rd_o = [float(np.nanmax(ownr[d, a:b + 1])) for d in (0, 1)]
                # (a tight spot: the mean of its two sides' peaks where the bin
                # edges cut it differently in the two directions)
                r_o = (rd_o[rows[0]] if f["kind"] == "one_way" else
                       max(float(np.nanmax(np.nanmean(ownr[:, a:b + 1], axis=0))),
                           (rd_o[0] + rd_o[1]) / 2.0))
            if math.isfinite(r_o) and r_o > f["rise"]:
                f["detect"] = {"rise": f["rise"], "limit": round(thr, 2), "line": "average"}
                f["mean_rise"] = f["rise"]
                f["rise"] = round(r_o, 1)
                if f["kind"] == "tight" and all(math.isfinite(x) for x in rd_o):
                    f["rise_dir"] = {"fwd": round(rd_o[0], 1), "back": round(rd_o[1], 1)}
                    f.pop("weaker", None)
    # 0.44.1 (RDM-02): the same test on each motor's own line. On CoreXY both
    # motors turn for every move, so a fault in one belt path is halved in
    # their average; a feature that repeats on one motor alone is a finding
    # of that motor. Its limit keeps the 8 % floor: each motor's own line
    # also carries how the two motors share the load (D5 below), which is
    # real but no fault.
    taken = np.zeros(nb, dtype=bool)
    for f in findings:
        taken[f["bins"][0]:f["bins"][1] + 1] = True
    common = taken.copy()
    n_common = len(findings)
    # (from 3 passes on: with one or two the scatter of a single motor is too
    # poorly known for a test of its own, and more lines tested means more
    # chances for noise to pass)
    per_motor = len(names) > 1 and passes >= 3
    # 0.45.0 (D5): where the two motors swap the load with the direction
    dif = _differential(per, names, cp, centers, edges, None, A)
    swap = np.zeros(nb, dtype=bool)
    for r in dif.get("regions") or []:
        if r.get("kind") == "swap":
            swap[max(0, r["bins"][0] - 1):r["bins"][1] + 2] = True
    if per_motor:
        res_n = {}
        for n in names:
            line_n = own_lines[n]
            tilt_n = (_theil_sen(centers, np.nanmean(line_n, axis=0)) *
                      (centers - float(np.median(centers)))) if trend else np.zeros(nb)
            res_n[n] = (line_n, tilt_n) + _base(line_n, tilt_n)
        for n in names:
            Ln = per[n][0][:, cp, :]
            with np.errstate(all="ignore"), warnings.catch_warnings():
                warnings.simplefilter("ignore")
                sc_n, Cl_n = _scatter(Ln)
            # (0.45.0, helper D / lead: the same rule as the average, 4 x the
            # motor's own scatter and at least 3 %, with the same stroke gate)
            thr_n = _threshold(sc_n, passes)
            mo = out["motors"][n]
            mo["scatter"] = None if sc_n is None else round(sc_n, 2)
            mo["threshold"] = round(thr_n, 1)
            if sc_n is not None and sc_n > LIMITS["scatter"]:
                continue
            line_n, tilt_n, base_n, base0_n = res_n[n]
            # 0.45.0 (D3, MC-441-04): the bins taken by the motors' average are
            # left out bin by bin (what is left of a candidate stays), and one
            # motor's finding does not hide the other's
            for f in _spots(line_n, Cl_n, base_n, base0_n, thr_n, centers, edges, hi - lo,
                            skip=common):
                a, b = f["bins"]
                # the edge of a spot the average found, carried by this motor:
                # the same place, not a second finding (the spot is widened)
                edge = [g for g in findings[:n_common] if g.get("mainly") == n
                        and (g["bins"][1] + 1 == a or b + 1 == g["bins"][0])]
                if edge:
                    g = edge[0]
                    g["bins"] = [min(g["bins"][0], a), max(g["bins"][1], b)]
                    g["from"] = round(float(edges[g["bins"][0]]), 1)
                    g["to"] = round(float(edges[g["bins"][1] + 1]), 1)
                    taken[a:b + 1] = True
                    continue
                rows = [dirs.index(f["dir"])] if f["kind"] == "one_way" else [0, 1]
                with np.errstate(all="ignore"), warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    oth = [float(np.nanmean((res_n[k][0] - res_n[k][2])[rows, a:b + 1]))
                           for k in names if k != n]
                    mine_ = float(np.nanmean((line_n - base_n)[rows, a:b + 1]))
                    avg_ = float(np.nanmean((line - base)[rows, a:b + 1]))
                # a piece next to a spot of the average that the other motor
                # carries as well: the same spot, a little wider on this motor
                near_c = [g for g in findings[:n_common]
                          if g["bins"][1] + 1 == a or b + 1 == g["bins"][0]]
                if near_c and oth and all(math.isfinite(o) and o >= 0.4 * mine_ for o in oth):
                    g = near_c[0]
                    g["bins"] = [min(g["bins"][0], a), max(g["bins"][1], b)]
                    g["from"] = round(float(edges[g["bins"][0]]), 1)
                    g["to"] = round(float(edges[g["bins"][1] + 1]), 1)
                    taken[a:b + 1] = True
                    continue
                k_, m_ = f.get("strokes") or [0, 0]
                if f["rise"] < LIMITS["rise"] and k_ < (m_ if f["kind"] == "one_way" else
                                                        math.ceil(5.0 * m_ / 6.0 - 1e-9)):
                    # (a small spot on one motor alone: in every stroke, all but one
                    # of a two-way one; slow drifts leave such bits at the ends)
                    continue
                if oth and all(math.isfinite(o) and o >= 0.5 * mine_ for o in oth):
                    # the other motor shows it as well: not one motor's (the
                    # average's test, with its own rules, decides about it)
                    continue
                if f["rise"] < LIMITS["rise"] and not (
                        math.isfinite(avg_) and avg_ >= max(0.3 * mine_, thr / 2.0)):
                    # a small change on one motor that leaves the average flat is
                    # how the two share the load (D5), not a drag of that motor:
                    # one belt path that drags lifts the average by about half
                    # (asked: at least half the average's limit there)
                    continue
                if f["kind"] == "one_way" and bool(np.all(swap[a:b + 1])):
                    # one motor harder one way and the other motor harder the
                    # other way: the load shared unevenly (D5, information),
                    # not a fault of this motor
                    continue
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    f["mean_rise"] = round(float(np.nanmax(np.nanmean(
                        (line - base)[:, a:b + 1], axis=0))), 1)
                same = [g for g in findings[n_common:] if g.get("motor") == n
                        and g["kind"] == f["kind"] and g.get("dir") == f.get("dir")
                        and g["bins"][0] <= b + 1 and a <= g["bins"][1] + 1]
                if same:
                    # (one place of one motor is one finding: touching pieces
                    # are joined, the larger size kept)
                    g = same[0]
                    g["bins"] = [min(g["bins"][0], a), max(g["bins"][1], b)]
                    g["from"] = round(float(edges[g["bins"][0]]), 1)
                    g["to"] = round(float(edges[g["bins"][1] + 1]), 1)
                    if f["rise"] > g["rise"]:
                        g.update(rise=f["rise"], at=f["at"])
                    taken[a:b + 1] = True
                    continue
                f["motor"] = n
                f["limit"] = round(thr_n, 2)
                findings.append(f)
                taken[a:b + 1] = True
    # 0.44.1 (RDM-01): narrow features, from the hardest reading of each
    # stroke in each bin; promoted only when it repeats in every pass and
    # in both directions, and not where a finding above already is
    out["narrow"], out["narrow_threshold"] = None, None
    sp = (out["resolution"].get("spacing_mm") or {}).get("median") or 2.5
    tol = max(3.0, 1.2 * float(sp))
    if passes >= 3:                     # (R3-1: with 2, stray readings pass)
        chans = [(None, NC, NP, line - base)]
        for k in (names if per_motor else []):
            ln_k = own_lines[k]
            chans.append((k, hard[k][0][:, cp, :], hard[k][1][:, cp, :],
                          ln_k - _base(ln_k, tilt)[0]))
        for n, M, MP, lres in chans:
            # (one motor's own line: a stray reading is not halved by the other
            # motor's there, so 5 of 6 strokes are asked instead of 2 of 3)
            nar, nline, nthr = _narrow(M, MP, lres, tilt, centers, edges, taken, tol,
                                       2.0 / 3.0 if n is None else 5.0 / 6.0)
            if n is None:
                out["narrow"] = {dn: _list(nline[d]) for d, dn in enumerate(dirs)}
                out["narrow_threshold"] = None if nthr is None else round(nthr, 1)
            else:
                out["motors"][n]["narrow"] = {dn: _list(nline[d]) for d, dn in enumerate(dirs)}
            for f in nar:
                f["limit"] = None if nthr is None else round(nthr, 2)
                if n is not None:
                    f["motor"] = n
                elif len(names) > 1:
                    # which motor carries it: each one's own hardest-reading
                    # line there (as "mainly" of a tight spot)
                    a, b = max(0, f["bins"][0] - 1), min(nb - 1, f["bins"][1] + 1)
                    own = {}
                    for k in names:
                        _f, ln_k, _t = _narrow(hard[k][0][:, cp, :], hard[k][1][:, cp, :],
                                               np.zeros((2, nb)), tilt, centers, edges,
                                               np.ones(nb, dtype=bool))
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            own[k] = float(np.nanmax(ln_k[:, a:b + 1]))
                    f["motors"] = {k: round(v, 1) for k, v in own.items()}
                    top_k = max(own, key=lambda k: own[k])
                    if all(own[k] < 0.3 * own[top_k] for k in names if k != top_k):
                        f["mainly"] = top_k
                findings.append(f)
                taken[f["bins"][0]:f["bins"][1] + 1] = True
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
    for f in findings:
        if "bins" in f:
            f["bins"] = [int(f["bins"][0]), int(f["bins"][1])]
        if f["kind"] in ("tight", "narrow", "one_way"):
            f["size"] = _size_word(f["rise"])
    # 0.44.1 (R3): with one or two passes nothing is confirmed: what stands
    # out is told as seen, never as a verdict ("even" or a tight spot).
    # 0.45.0 (D2): from 3 passes on, a place is confirmed only where 3 of
    # them read both directions there; a side not read is "not read"
    confirmed = passes >= 3
    lim = _fmt_lim(thr)                 # (0.45.0, R2-8: printed as used, everywhere)
    out.update(limit_pct=float(lim), confirmed=confirmed, motor_lines_judged=bool(per_motor))
    for f in findings:
        here = f.get("passes_here")
        f["confirmed"] = bool(confirmed and (here is None or here >= 3)
                              and f.get("other_read", True))
    # 0.45.0 (R2-10): spots at about equal spacing are one thing that repeats
    for pf, gone in _periodic(findings, rec, A):
        findings = [f for f in findings if not any(f is g for g in gone)] + [pf]
    out["findings"] = findings
    # (R2-6: a run made with 3 passes whose strokes were too short of readings)
    pc = out.get("pass_counts") or {}
    few = bool((pc.get("completed") or 0) >= 3 and passes < 3)
    few_text = (" Only %s of the %d had enough readings in every stroke: at this speed the "
                "driver is read too few times per stroke; a lower speed gives more readings."
                % (_npass(passes), int(pc.get("completed") or 0))) if few else ""
    if confirmed:
        unconf = ""
    elif few:
        unconf = " Not confirmed." + few_text
    else:
        unconf = (" Seen in %s, not confirmed: run 3 or more passes."
                  % ("1 pass" if passes == 1 else "2 passes"))
    text, check = [], []

    def seen_in(f):
        # (R2-4: every count said is true)
        if not confirmed:
            return "in the one pass made" if passes == 1 else "in both passes"
        got = f.get("passes_hit")
        if got is not None and got < passes:
            return "in %d of %s" % (got, _npass(passes))
        return "in all %d passes" % passes

    def read_both(f):
        here = f.get("passes_here")
        if f.get("other_read") is False or here is None or here >= passes or not confirmed:
            return ""
        return " Both directions were read there in only %d of %s." % (here, _npass(passes))

    def strokes_said(f):
        k = f.get("strokes")
        return (" Seen in %d of %d strokes." % (k[0], k[1])) if k and f["kind"] != "narrow" else ""

    def sure(f):
        if not confirmed:
            return unconf
        if not f.get("confirmed"):
            if f.get("other_read") is False:
                return (" Not confirmed: the other direction has no reading there, "
                        "so whether it shows both ways is not known.")
            return (" Not confirmed: both directions were read there in only %s; it "
                    "takes 3." % _npass(int(f.get("passes_here") or 0)))
        # (R2-5: against the limit of the line that found it)
        det = f.get("detect") or {}
        v = float(det.get("rise", f["rise"]))
        limit = det.get("limit", f.get("limit"))
        limit = thr if limit is None else float(limit)
        if v >= 2 * limit:
            return ""
        ls = _fmt_lim(limit)
        who = ("The average of the motors is" if det.get("line") == "average" else "This is")
        return (" %s %s the limit of %s %% there: run the test again to see whether "
                "it comes back." % (who, "only just above" if _fmt_lim(v) != ls
                                    else "right at", ls))

    def add_check(kind):
        for c in CHECK[kind]:
            if c not in check:
                check.append(c)

    def sign(dn):
        return ("+" if dn == "fwd" else "-") + A
    if not confirmed:
        check.append("Use a lower speed, so that every stroke is read often enough."
                     if few else
                     "Run the test again with 3 passes or more (PASSES=3): only then "
                     "is a place that stands out confirmed.")
    tight = [f for f in findings if f["kind"] == "tight"]
    for f in tight:
        who = f.get("motor")
        mainly = f.get("mainly") if not who else None
        rdv = f.get("rise_dir") or {}
        uneven = bool(rdv) and (min(rdv.values()) < float(f.get("limit") or thr)
                                or bool(f.get("weaker")))
        seen = seen_in(f)
        load = (" of %s alone" % who if who else " of %s" % mainly if mainly else "")
        if f["wide"]:
            s = ("Between %s = %s and %s mm the load%s is about %s %% above the "
                 "rest of the travel (%s)" % (A, _fmt_mm(f["from"]), _fmt_mm(f["to"]),
                                              load, _pct(f["rise"]),
                                              "a small rise" if f["size"] == "small"
                                              else "a clear rise"))
        else:
            s = ("A %s tight spot at about %s = %s mm (from %s to %s mm)%s: the load%s is "
                 "about %s %% above the rest of the travel there" % (
                     f["size"], A, _fmt_mm(f["at"]), _fmt_mm(f["from"]), _fmt_mm(f["to"]),
                     " on %s only" % who if who else " on %s" % mainly if mainly else "",
                     " of %s" % mainly if mainly else "", _pct(f["rise"])))
        if uneven:
            # (R3-4: the size quoted is the stronger side's, both are named)
            strong = "fwd" if rdv["fwd"] >= rdv["back"] else "back"
            weak = "back" if strong == "fwd" else "fwd"
            s += (" while moving toward %s and about %s %% while moving toward %s, %s."
                  % (sign(strong), _pct(rdv[weak]), sign(weak), seen))
            if f.get("weaker"):
                s += " It shows in both directions but much less toward %s." % sign(weak)
        elif read_both(f):
            # (V-1: not "in all N passes and in both directions" when both
            # directions were read in fewer passes)
            s += ", %s; both directions were read there in only %d of %s." % (
                seen, int(f.get("passes_here") or 0), _npass(passes))
        else:
            s += ", %s and in both directions." % seen
        if not (not uneven and read_both(f)):
            s += read_both(f)
        s += strokes_said(f)
        if who:
            mr = int(round(max(0.0, f.get("mean_rise") or 0.0)))
            s += (" The average of the motors shows %s there: look at that motor's "
                  "belt path first (idlers, pulley, the belt itself)." % (
                      "only about %d %%" % mr if mr >= 1 else "nothing"))
        elif mainly:
            mr = f.get("mean_rise")
            s += (" %sThe other motor shows next to nothing there: look at %s's belt "
                  "path first (idlers, pulley, the belt itself)." % (
                      "The average of the motors shows about %s %%. " % _pct(mr)
                      if mr is not None else "", mainly))
        text.append(s + sure(f))
        add_check("tight")
        if f.get("weaker"):
            add_check("one_way")
    narrow = [f for f in findings if f["kind"] == "narrow"]
    for f in narrow:
        who = f.get("motor")
        text.append(
            "A narrow tight spot at about %s = %s mm%s: the hardest reading there is "
            "about %s %% above the usual in %d of %d strokes, in both directions. It "
            "is narrower than one point of the chart (%.0f mm), so the line shows it "
            "smaller or not at all. A dent, a flat spot or dirt on the rail, or a "
            "damaged belt tooth fit that.%s%s" % (
                A, _fmt_mm(f["at"]), " on %s only" % who if who else "",
                _pct(f["rise"]), f["strokes"][0], f["strokes"][1], out["resolution"]["bin_mm"],
                " It shows mainly on %s: look at that motor's belt first." % f["mainly"]
                if f.get("mainly") else "", sure(f)))
        add_check("tight")
    for f in [f for f in findings if f["kind"] == "one_way"]:
        who = f.get("motor")
        mainly = f.get("mainly") if not who else None
        load = (" of %s alone" % who if who else " of %s" % mainly if mainly else "")
        if f.get("other_read") is False:
            text.append(
                "At about %s = %s mm the load%s is about %s %% higher (%s) while moving "
                "toward %s, %s; moving toward %s was not read there.%s%s" % (
                    A, _fmt_mm(f["at"]), load, _pct(f["rise"]),
                    f["size"], sign(f["dir"]), seen_in(f),
                    sign("back" if f["dir"] == "fwd" else "fwd"), strokes_said(f), sure(f)))
        else:
            text.append(
                "At about %s = %s mm the load%s is about %s %% higher (%s) only while "
                "moving toward %s, %s. Something that pushes one way fits that "
                "better than the rail itself.%s%s%s%s"
                % (A, _fmt_mm(f["at"]), load, _pct(f["rise"]),
                   f["size"], sign(f["dir"]), seen_in(f), read_both(f), strokes_said(f),
                   " The average of the motors shows about %s %% there." % _pct(f["mean_rise"])
                   if mainly and f.get("mean_rise") is not None else "",
                   sure(f)))
        add_check("one_way")
    for f in [f for f in findings if f["kind"] == "periodic"]:
        text.append(
            "The load%s rises and falls again every %s mm or so (%d places from %s = %s to "
            "%s mm, up to about %s %%)%s. Something that turns once in that distance, a "
            "pulley or an idler that runs a little out of round, fits that better than "
            "the rail.%s" % (
                " of %s" % f["motor"] if f.get("motor") else "",
                _fmt_mm(f["period"]), f["count"], A, _fmt_mm(f["at"][0]), _fmt_mm(f["at"][-1]),
                _pct(f["rise"]), ": one turn of the motor pulley (%s mm)" % _fmt_mm(f["rev_mm"])
                if f.get("pulley_turn") else "", unconf))
        for c in ("Check the motor pulleys' grub screws and look at each pulley and idler "
                  "for wobble while the motor turns slowly.",):
            if c not in check:
                check.append(c)
    for f in [f for f in findings if f["kind"] == "rises"]:
        end = "high" if f["toward"] == "max" else "low"
        text.append(
            "The load rises toward the %s end of %s: about %.0f %% more at %s = "
            "%s mm than at %s mm, in both directions.%s"
            % (end, A, f["rise"], A,
               _fmt_mm(f["to"] if f["toward"] == "max" else f["from"]),
               _fmt_mm(f["from"] if f["toward"] == "max" else f["to"]),
               sure(dict(f, limit=max(thr, LIMITS["rise"])))))
        add_check("rises")
    for f in [f for f in findings if f["kind"] == "directions"]:
        text.append(
            "The two directions differ: moving toward %s takes about %.0f %% "
            "more than moving back, over the whole travel. A driver's reading "
            "can also differ a little between a motor's two turning directions "
            "for electrical reasons, so take this as a hint to look, not as a "
            "fault found.%s" % (sign(f["harder"]), f["diff"], unconf))
        add_check("directions")
    out["low_sensitivity"] = False

    def pick(fs):
        """(verdict, headline) from findings fs, or (None, None)."""
        t_n = [f for f in fs if f["kind"] in ("tight", "narrow")]
        if t_n:
            f = max(t_n, key=lambda t: t["rise"])
            if f["kind"] == "narrow":
                h = "a narrow tight spot at about %s = %s mm" % (A, _fmt_mm(f["at"]))
            elif f["wide"]:
                h = "%s higher between %s and %s mm" % (
                    "slightly" if f["size"] == "small" else "clearly",
                    _fmt_mm(f["from"]), _fmt_mm(f["to"]))
            else:
                h = "a %s tight spot at about %s = %s mm" % (f["size"], A, _fmt_mm(f["at"]))
            if f.get("motor") or f.get("mainly"):
                h += " on %s" % (f.get("motor") or f.get("mainly"))
            if len(t_n) > 1:
                h += " and %d more" % (len(t_n) - 1)
            return "tight_spot", h
        if any(f["kind"] == "periodic" for f in fs):
            f = [f for f in fs if f["kind"] == "periodic"][0]
            return "periodic", "repeats every %s mm%s%s" % (
                _fmt_mm(f["period"]), " (one pulley turn)" if f.get("pulley_turn") else "",
                " on %s" % f["motor"] if f.get("motor") else "")
        if any(f["kind"] == "rises" for f in fs):
            f = [f for f in fs if f["kind"] == "rises"][0]
            return "rises", "rises toward the %s end" % ("high" if f["toward"] == "max" else "low")
        if any(f["kind"] == "one_way" for f in fs):
            f = [f for f in fs if f["kind"] == "one_way"][0]
            h = "higher in one direction at about %s = %s mm" % (A, _fmt_mm(f["at"]))
            if f.get("motor") or f.get("mainly"):
                h += " on %s" % (f.get("motor") or f.get("mainly"))
            return "one_way", h
        if any(f["kind"] == "directions" for f in fs):
            return "directions_differ", "the two directions differ"
        return None, None
    verdict, head = pick([f for f in findings if f.get("confirmed")] if confirmed else findings)
    seen_only = None
    if verdict is None and confirmed:
        seen_only = pick(findings)
        if seen_only[0] is not None:
            verdict, head = seen_only
    if verdict is not None:
        out["verdict"] = verdict
    elif not confirmed:
        out["verdict"] = "nothing_found"
        out["low_sensitivity"] = True
        head = "nothing seen above %s %%, not confirmed" % lim
        text.append(
            "Nothing above %s %% was seen %s; that is not confirmed%s Smaller changes "
            "cannot be seen in this run." % (
                lim, "in the one pass made" if passes == 1 else "in both passes",
                "." + few_text if few else ": run 3 or more passes."))
        if not few:                     # (V-2: "a higher speed" / "add passes" would contradict)
            add_check("unsure")
    elif thr > LIMITS["rise"] + 0.05:
        # 0.44.1 (RDM-06): the limit of this run is above the usual 8 %:
        # nothing found is not the same as even
        out["verdict"] = "nothing_found"
        out["low_sensitivity"] = True
        head = "nothing found above %s %%" % lim
        text.append(
            "No repeatable variation above %s %%; smaller changes cannot be "
            "seen in this run. The passes agree only to about %.1f %%, and "
            "MotionCal's limit (a rule of thumb) is 4 times the scatter."
            % (lim, scatter))
        add_check("unsure")
    else:
        out["verdict"] = "even"
        head = "even"
        text.append(
            "The load is even along %s: no part of the travel stands out by "
            "%s %% of the usual reading or more, and the passes agree to about "
            "%.1f %%. (MotionCal's limit for this run, a rule of thumb: 4 times "
            "that scatter, and never under %.0f %%.)"
            % (A, lim, scatter, LIMITS["floor"]))
        add_check("even")
    if not confirmed and out["verdict"] != "nothing_found":
        out["verdict_seen"] = out["verdict"]
        out["verdict"] = "unconfirmed"
        head = "seen in %s, not confirmed: %s" % (_npass(max(1, passes)), head)
    elif seen_only is not None and seen_only[0] is not None:
        out["verdict_seen"] = out["verdict"]
        out["verdict"] = "unconfirmed"
        head = "seen, not confirmed: %s" % head
    if len(names) > 1 and not per_motor:
        text.append("The lines of the single motors are drawn but not judged: that "
                    "needs 3 complete passes or more.")
    if scatter is None:
        text.append("Only one pass was made, so there is nothing to compare it "
                    "with: take this as a first look, and use 3 passes for a "
                    "result to rely on.")
    # 0.45.0 (D5): how the two motors share the load, as information (not
    # where a finding above already covers the place)
    out["differential"] = _diff_keep(dif, taken, A, len(cp), line - base, thr)
    if out["differential"].get("text"):
        text.append(out["differential"]["text"])
    out["headline"] = "%s (%s)" % (head, sc_text)
    out["text"] = text
    out["check"] = check
    return out


def _differential(per, names, cp, centers, edges, taken, A):
    """0.45.0 (D5, MC-441-05): the difference between the two motors of a
    two-motor axis, (A - B) / 2 per bin, direction and pass, each stroke's
    own level taken off. What is told: places where one motor works harder
    than the other while moving one way and the other motor while moving
    back, in every pass (the load shared unevenly; the average of the two
    does not change). Own scatter (of that swap between the directions,
    pass to pass) and own limit: LIMITS["noise"] x scatter, at least
    LIMITS["diff_floor"]. Information only, never a finding or a verdict;
    places a finding already covers are left out. Needs exactly two read
    motors ("unavailable" otherwise) and 3 complete passes ("not_judged")."""
    import numpy as np
    import warnings
    out = {"status": "unavailable", "why": "", "motors": None, "line": None,
           "scatter": None, "threshold": None, "regions": [], "repeatable": False,
           "text": "", "label": "difference between the motors"}
    if len(names) != 2:
        out["why"] = ("it needs two motors that turn for this axis, both read" if
                      len(names) < 2 else "it is made for axes with two motors")
        return out
    a, b = names
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        D = (per[a][0][:, cp, :] - per[b][0][:, cp, :]) / 2.0
        D = D - np.nanmedian(D, axis=2)[:, :, None]
        line = np.nanmedian(D, axis=1)                   # [dir][bin]
    # (0.45.0, R2-2: what is given out is the difference A - B itself; the
    # tests below work on half of it, the same both ways)
    out.update(motors=[a, b], line={"fwd": _list(2.0 * line[0]), "back": _list(2.0 * line[1])})
    if len(cp) < 3:
        out.update(status="not_judged", why="it needs 3 passes or more")
        return out
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        Rv = (D[0] - D[1]) / 2.0                         # [pass][bin]
        half, cnt = _half_range(Rv, 0)
        half = half[cnt >= 2]
        sc = float(np.median(half)) if half.size else None
        lineR = np.nanmedian(Rv, axis=0)
        weakest = np.where(lineR >= 0, np.nanmin(Rv, axis=0), -np.nanmax(Rv, axis=0))
    if sc is None:
        out.update(status="not_judged", why="too few readings in both directions")
        return out
    thr = max(LIMITS["noise"] * sc, LIMITS["diff_floor"])
    out.update(status="ok", scatter=round(2.0 * sc, 2), threshold=round(2.0 * thr, 1))
    sg = np.sign(np.where(np.isfinite(lineR), lineR, 0.0))
    f0 = np.where(np.isfinite(line[0]), line[0], 0.0)
    f1 = np.where(np.isfinite(line[1]), line[1], 0.0)
    rep = (np.abs(np.where(np.isfinite(lineR), lineR, 0.0)) >= thr) & \
        (np.where(np.isfinite(weakest), weakest, -1.0) >= thr / 2.0) & (cnt >= 3) & \
        (f0 * sg >= thr / 2.0) & (-f1 * sg >= thr / 2.0)
    regions = []
    for sgn in (1.0, -1.0):
        for g0, g1 in _groups((rep & (sg == sgn)).tolist()):
            seg = np.abs(lineR[g0:g1 + 1])
            at = float(np.sum(seg * centers[g0:g1 + 1]) / np.sum(seg))
            regions.append({
                "kind": "swap",
                "from": round(float(edges[g0]), 1), "to": round(float(edges[g1 + 1]), 1),
                "at": round(at, 1), "near": [round(float(centers[g0]), 1),
                                              round(float(centers[g1]), 1)],
                # (V-5: the median over the place's bins, not its largest bin)
                "fwd": round(2.0 * float(np.nanmedian(np.abs(line[0, g0:g1 + 1]))), 1),
                "back": round(2.0 * float(np.nanmedian(np.abs(line[1, g0:g1 + 1]))), 1),
                "size": round(2.0 * max(float(np.nanmedian(np.abs(line[0, g0:g1 + 1]))),
                                        float(np.nanmedian(np.abs(line[1, g0:g1 + 1])))), 1),
                "harder_fwd": a if sgn > 0 else b, "harder_back": b if sgn > 0 else a,
                "passes": int(np.min(cnt[g0:g1 + 1])), "bins": [int(g0), int(g1)]})
    # one motor harder than the other in one direction or in both (not a
    # swap): from the difference of each direction on its own, its own
    # scatter and limit, in every pass with the same sign
    in_swap = np.zeros(len(centers), dtype=bool)
    for r in regions:
        in_swap[r["bins"][0]:r["bins"][1] + 1] = True
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sc_d, _Dl = _scatter(D)
        cnt_d = np.sum(np.isfinite(D), axis=1)                     # [dir][bin]
        wk = np.where(line >= 0, np.nanmin(D, axis=1), -np.nanmax(D, axis=1))
    if sc_d is not None:
        thr_d = max(LIMITS["noise"] * sc_d, LIMITS["diff_floor"])
        out["one_way_threshold"] = round(2.0 * thr_d, 1)
        ln = np.where(np.isfinite(line), line, 0.0)
        rd = (np.abs(ln) >= thr_d) & (np.where(np.isfinite(wk), wk, -1.0) >= thr_d / 2.0) & \
            (cnt_d >= 3)
        for g0, g1 in _groups(((rd[0] | rd[1]) & ~in_swap).tolist()):
            sl = slice(g0, g1 + 1)
            has = [bool(np.any(rd[d, sl])) for d in (0, 1)]
            sgn = [float(np.sign(np.sum(ln[d, sl][rd[d, sl]]))) if has[d] else 0.0
                   for d in (0, 1)]
            if has[0] and has[1] and sgn[0] != sgn[1]:
                kind = "swap"
            elif has[0] and has[1]:
                kind = "both_ways"
            else:
                kind = "one_direction"
            mag = np.max(np.abs(ln[:, sl]) * rd[:, sl], axis=0)
            at = float(np.sum(mag * centers[sl]) / np.sum(mag)) if np.sum(mag) > 0 else \
                float(np.mean(centers[sl]))
            regions.append({
                "kind": kind,
                "from": round(float(edges[g0]), 1), "to": round(float(edges[g1 + 1]), 1),
                "at": round(at, 1), "near": [round(float(centers[g0]), 1),
                                              round(float(centers[g1]), 1)],
                "size": round(2.0 * max(float(np.median(np.abs(ln[d, sl][rd[d, sl]])))
                                        for d in (0, 1) if has[d]), 1),
                "fwd": round(2.0 * float(np.median(np.abs(ln[0, sl][rd[0, sl]]))), 1)
                if has[0] else round(2.0 * float(np.median(np.abs(ln[0, sl]))), 1),
                "back": round(2.0 * float(np.median(np.abs(ln[1, sl][rd[1, sl]]))), 1)
                if has[1] else round(2.0 * float(np.median(np.abs(ln[1, sl]))), 1),
                "harder_fwd": (a if sgn[0] > 0 else b) if has[0] else None,
                "harder_back": (a if sgn[1] > 0 else b) if has[1] else None,
                "passes": int(np.min(cnt_d[:, sl][np.array(has)])), "bins": [int(g0), int(g1)]})
    out["regions"] = regions
    return _diff_keep(out, taken, A, len(cp))


def _diff_keep(out, taken, A, passes, mres=None, thr=None):
    """The regions of _differential, largest first, each marked "covered"
    where a finding covers the place (kept in the data, not told again), and
    at most two sentences for the rest (0.45.0, lead + R2-2/R2-3): the
    numbers are the real difference between the motors (A - B); a swap is
    information, not counted as a finding; a one-motor difference is
    "smaller than a finding", never reassurance; "the average stays level"
    only where checked (mres: the average's residual line, thr its limit)."""
    import numpy as np
    out = dict(out)
    allr = []
    for r in out.get("regions") or []:
        r = dict(r)
        r["covered"] = bool(taken is not None and any(taken[r["bins"][0]:r["bins"][1] + 1]))
        allr.append(r)
    allr.sort(key=lambda r: -r["size"])
    out["regions"] = allr
    out["repeatable"] = bool(allr)
    out["text"] = ""
    regions = [r for r in allr if not r["covered"]]
    if not regions:
        return out

    def where(r):
        lo_, hi_ = r["near"]
        return ("%s" % _fmt_mm(lo_) if abs(hi_ - lo_) < 1.0 else
                "%s-%s" % (_fmt_mm(lo_), _fmt_mm(hi_)))

    def places(rs):
        ps = [where(r) for r in sorted(rs[:3], key=lambda r: r["near"][0])]
        t = "%s %s" % (A, ps[0] if len(ps) == 1 else ", ".join(ps[:-1]) + " and " + ps[-1])
        return t + (" (and %d more)" % (len(rs) - 3) if len(rs) > 3 else "")

    def sizes(rs):
        v = sorted(set(int(round(max(r["size"], 1.0))) for r in rs[:3]))
        return ("%d" % v[0]) if len(v) == 1 else ("%d-%d" % (v[0], v[-1]))
    swaps = [r for r in regions if r.get("kind", "swap") == "swap"]
    rest = [r for r in regions if r.get("kind", "swap") != "swap"]
    parts = []
    if swaps:
        level = ""
        if mres is not None and thr is not None:
            idx = [k for r in swaps for k in range(r["bins"][0], r["bins"][1] + 1)]
            with np.errstate(all="ignore"):
                m = np.asarray(mres)[:, idx]
            if np.all(np.isfinite(m)) and float(np.max(np.abs(m))) < thr / 2.0:
                level = "; the average of the motors stays level there"
        # (V-4: the passes that read those places, not more)
        np_ = min([int(r.get("passes") or passes) for r in swaps[:3]] + [passes])
        parts.append(
            "The two motors share the load unevenly near %s: there one of %s works about "
            "%s %% harder than the other while moving one way, and the other way round "
            "while moving back, %s (information on how the load is shared, not counted as "
            "a finding%s)." % (
                places(swaps), " and ".join(out.get("motors") or ["the motors"]),
                sizes(swaps), "in all %d passes" % passes if np_ >= passes else
                "in the %d of %d passes that read %s" % (
                    np_, passes, "it" if len(swaps) == 1 else "them"), level))
    if rest:
        # (V-3: which motor, and which way where it is one way only)
        bits = []
        for r in sorted(rest[:3], key=lambda r: r["near"][0]):
            m = r.get("harder_fwd") or r.get("harder_back")
            way = ("" if r.get("kind") == "both_ways" else " while moving toward %s%s" % (
                "+" if r.get("harder_fwd") else "-", A))
            bits.append("near %s %s %s reads about %d %% more than the other motor%s" % (
                A, where(r), m, int(round(max(r["size"], 1.0))), way))
        parts.append("Smaller than a finding: %s%s." % (
            "; ".join(bits), " (and %d more places)" % (len(rest) - 3) if len(rest) > 3 else ""))
    out["text"] = " ".join(parts)
    return out


# 0.45.0: the mean range of n normal values in units of their standard
# deviation (d2 of the statistics tables). Half the range between n passes
# grows with n; scaled by D2[3] / D2[n] it is what 3 passes would give, so
# more passes never make the limit higher (Alan: more passes must never make
# the test less sensitive).
D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534, 7: 2.704, 8: 2.847}


def _half_range(X, axis):
    """Per cell, half the range of X along axis (the passes), scaled to 3
    passes (D2); NaN where fewer than 2 passes read. -> (half, count)."""
    import numpy as np
    cnt = np.sum(np.isfinite(X), axis=axis)
    half = (np.nanmax(X, axis=axis) - np.nanmin(X, axis=axis)) / 2.0
    scale = np.array([D2[3] / D2.get(int(c), D2[8]) if c >= 2 else np.nan
                      for c in np.ravel(cnt)]).reshape(np.shape(cnt))
    return half * scale, cnt


def _scatter(C):
    """(scatter, C with each stroke's own median taken off). The scatter:
    per bin half the range between the passes (0.45.0: scaled to what 3
    passes give, _half_range), the median of that over the bins; None with one pass (0.44.1, RDM-06: after the level of each
    stroke is taken off, so a pass that reads higher or lower as a whole
    does not raise the limit)."""
    import numpy as np
    import warnings
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        Cl = C - np.nanmedian(C, axis=2)[:, :, None]
        if C.shape[1] < 2:
            return None, Cl
        half, cnt = _half_range(Cl, 1)
        half = half[cnt >= 2]
        return (float(np.median(half)) if half.size else None), Cl


def _threshold(scatter, passes=3, floor=None):
    """The limit of a run (0.45.0, D4): LIMITS["noise"] (4) x the scatter
    between passes, and never under the floor: LIMITS["floor"] (3 %) from 3
    passes on, the old 8 % with 2 (a scatter from two passes is poorly
    known), 12 % with one pass (no scatter at all). floor: another floor
    (the single motors' lines and the narrow test keep 8 %)."""
    if scatter is None:
        return 1.5 * LIMITS["rise"]
    if floor is None:
        floor = LIMITS["floor"] if passes >= 3 else LIMITS["rise"]
    return max(float(floor), LIMITS["noise"] * float(scatter))


def _base(line, tilt):
    """(base, tilt) per direction: the line's own median plus the trend."""
    import numpy as np
    import warnings
    base = np.zeros(line.shape)
    for d in range(line.shape[0]):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            med = float(np.nanmedian(line[d])) if np.any(np.isfinite(line[d])) else 0.0
        base[d] = med + tilt
    return base, np.array([tilt] * line.shape[0])


def _spots(line, Cl, base, base0, thr, centers, edges, travel, skip=None, gate=True):
    """Places that stand out on one line (the motors' average or one motor):
    "tight" where both directions reach the limit, or one does and the other
    reaches half of it (0.44.1, RDM-03: "weaker" names that side); "one_way"
    where one reaches it and the other stays under half, or (0.45.0, D2) has
    no reading there at all ("other_read": False, never "tight"). The side
    that reaches the limit must do so in every pass (each pass against its
    own level, half the limit at least); 0.45.0 (D4): and in STROKE_SHARE
    of its strokes on their own (the gate below). A bin counts only where 3 passes (or all, when fewer were made)
    read that direction (D2). skip: bins left out (D3: taken already).
    gate: the stroke-by-stroke check of D4 (STROKE_SHARE of the strokes of
    a side reach the limit on their own), on for every line.
    Each finding carries "bins" [a, b], "strokes" [k, m] (k of the m
    strokes over it reach the limit) and "passes_here" (passes that read
    both directions there)."""
    import numpy as np
    import warnings
    dirs = ("fwd", "back")
    nb = len(centers)
    resid = line - base
    E = Cl - base0[:, None, :]                              # [dir][pass][bin]
    P = E.shape[1]
    ok = np.isfinite(E)
    n_ok = np.sum(ok, axis=1)                               # [dir][bin]
    paired = np.sum(ok[0] & ok[1], axis=0)                  # [bin]
    need = max(1, min(3, P))
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        every = np.nanmin(E, axis=1)                        # the weakest pass
        Ep = np.full((2, P, nb + 2), np.nan)
        Ep[:, :, 1:-1] = E
        if skip is not None:            # (no play into bins taken already)
            Ep[:, :, 1:-1][:, :, np.asarray(skip, dtype=bool)] = np.nan
        Sm = np.nanmax(np.stack([Ep[:, :, :-2], Ep[:, :, 1:-1], Ep[:, :, 2:]]), axis=0)
        s_med = np.nanmedian(Sm, axis=1)
    every = np.where(np.isfinite(every), every, -1e9)
    r_ok = np.where(np.isfinite(resid), resid, -1e9)
    s_ok = np.where(np.isfinite(Sm), Sm, -1e9)
    s_med = np.where(np.isfinite(s_med), s_med, -1e9)
    s_k = np.sum(s_ok >= thr, axis=1)
    s_m = np.sum(np.isfinite(Sm), axis=1)
    by_line = (r_ok >= thr) & (every >= thr / 2.0)
    # (0.45.0, R2-7: the one bin of play lined up unrelated bursts of
    # single strokes; the line test and the stroke gate stay)
    strong = by_line & (n_ok >= need)
    if skip is not None:
        strong &= ~np.asarray(skip, dtype=bool)[None, :]
    found = []
    # a group of neighbouring bins where either direction reaches the limit
    # in every pass, judged as a whole: the bin edges cut a feature
    # differently in the two directions
    for a, b in _groups((strong[0] | strong[1]).tolist()):
        with np.errstate(all="ignore"), warnings.catch_warnings():
            warnings.simplefilter("ignore")
            seg = np.nanmean(resid[:, a:b + 1], axis=0)
            rd = [float(np.nanmax(resid[d, a:b + 1])) for d in (0, 1)]
            gmax = np.nanmax(E[:, :, a:b + 1], axis=2)      # [dir][pass]
        has = [bool(np.any(strong[d, a:b + 1])) for d in (0, 1)]
        read = [bool(np.any(n_ok[d, a:b + 1] > 0)) and math.isfinite(rd[d]) for d in (0, 1)]
        for d in (0, 1):
            if has[d] and rd[d] < thr:
                # (strong stroke by stroke: the typical stroke's size)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    rd[d] = max(rd[d], float(np.nanmedian(gmax[d])))
                if not rd[d] >= thr:
                    has[d] = False      # (a side under the limit is not strong)
        sb = [k for k in range(a, b + 1) if strong[0, k] or strong[1, k]]

        def strokes(ds):
            m = k = 0
            for d in ds:
                for p in range(P):
                    if math.isfinite(gmax[d, p]):
                        m += 1
                        k += int(gmax[d, p] >= thr)
            return [k, m]

        def hit(ds):
            # passes in which a stroke of those directions reaches the limit
            return int(sum(1 for p in range(P) if any(
                math.isfinite(gmax[d, p]) and gmax[d, p] >= thr for d in ds)))
        # 0.45.0 (D4): judged stroke by stroke as well: a side counts only
        # where at least two thirds of its strokes reach the limit on their
        # own (a median line lifted by one stroke and a drift is no feature)
        for d in (0, 1):
            k_, m_ = strokes([d])
            if gate and has[d] and k_ < max(1, int(math.ceil(STROKE_SHARE * m_ - 1e-9))):
                has[d] = False
        if not (has[0] or has[1]):
            continue
        if not (has[0] and has[1]):
            d = 0 if has[0] else 1
            if not read[1 - d] or rd[1 - d] < thr / 2.0:
                sub = resid[d, a:b + 1]
                f = {"kind": "one_way", "dir": dirs[d],
                     "at": round(float(centers[a:b + 1][int(np.nanargmax(sub))]), 1),
                     "from": round(float(edges[a]), 1), "to": round(float(edges[b + 1]), 1),
                     "rise": round(rd[d], 1), "bins": [a, b], "strokes": strokes([d]),
                     "passes_here": int(max(paired[k] for k in sb)), "passes_hit": hit([d])}
                if not read[1 - d]:
                    f["other_read"] = False
                    f["passes_here"] = 0
                found.append(f)
                continue
        w = np.clip(np.where(np.isfinite(seg), seg, 0.0), 0, None)
        at = float(np.sum(w * centers[a:b + 1]) / np.sum(w)) if np.sum(w) > 0 else float(
            np.mean(centers[a:b + 1]))
        rise = float(np.nanmax(seg)) if np.any(np.isfinite(seg)) else max(rd)
        if min(rd) < thr or rise < thr:
            rise = max(rd)              # (R3-4: never a size under the limit)
        f = {"kind": "tight", "at": round(at, 1), "from": round(float(edges[a]), 1),
             "to": round(float(edges[b + 1]), 1), "rise": round(rise, 1),
             "wide": bool((edges[b + 1] - edges[a]) > LIMITS["wide"] * travel),
             "rise_dir": {"fwd": round(rd[0], 1), "back": round(rd[1], 1)},
             "bins": [a, b], "strokes": strokes([0, 1]),
             "passes_here": int(max(paired[k] for k in sb)), "passes_hit": hit([0, 1])}
        if (min(rd) < thr and max(rd) - min(rd) >= thr / 2.0 and
                int(round(min(rd))) < int(round(max(rd)))) or min(rd) < 0.5 * max(rd):
            # (0.45.0: also where one side is under half of the other, as
            # +30 % / +7 %, now that the limit can be low)
            # one side under the limit (but at half of it at least) and
            # clearly below the other: two-way, with the weaker side named.
            # Two sides close to each other (8 % and 8 %) are told plainly.
            f["weaker"] = dirs[0 if rd[0] < rd[1] else 1]
            f["rise"] = round(max(rd), 1)   # (R3-4: the stronger side's size is told)
        found.append(f)
    return found


def _narrow(N, NP, lres, tilt, centers, edges, taken, tol=3.0, share=2.0 / 3.0):
    """Narrow features (0.44.1, RDM-01; R3-2) from N [dir][pass][bin], the
    hardest reading of each stroke over each bin and half a bin on each side,
    and NP, where that reading was. The line (for the chart): the median over
    the passes, less its own median along the travel (the hardest of a few
    readings lies above the usual by itself) and less the trend.

    A place counts when, in at least `share` of the strokes that ran over it
    (two thirds; five sixths on one motor's own line) and at least 2, the hardest reading stands out from that stroke's
    own usual by the limit (8 %, or 4 x the pass-to-pass scatter of this
    statistic) AT THE SAME PLACE (within `tol` mm of the median place): a
    dip narrower than the reading spacing is caught only in the strokes
    where a reading lands in it, while a stray reading lands anywhere. Both
    directions must show it (each in at least half of its strokes), it must
    stand out by half the limit more than
    the bin's median does (a wide feature lifts both alike), and no finding
    above may cover it. Run only from 3 passes (the caller).
    -> (findings, line [dir][bin], limit)."""
    import numpy as np
    import warnings
    nb = len(centers)
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sc, Nl = _scatter(N)
        nline = np.nanmedian(N, axis=1)
        nline = nline - np.nanmedian(nline, axis=1)[:, None] - tilt[None, :]
        E = Nl - tilt[None, None, :]                        # [dir][pass][bin]
    if sc is None:
        return [], nline, None
    thr = _threshold(sc, floor=LIMITS["rise"])
    need = max(1, min(3, E.shape[1]))
    if sc > LIMITS["scatter"]:
        return [], nline, thr
    lr = np.where(np.isfinite(lres), lres, 0.0)
    blocked = taken.copy()
    blocked[1:] |= taken[:-1]
    blocked[:-1] |= taken[1:]
    cand = {}
    for b in range(nb):
        if blocked[b]:
            continue
        e, pz = E[:, :, b], NP[:, :, b]
        m = int(np.sum(np.isfinite(e)))
        if m < 2:
            continue
        if min(int(np.sum(np.isfinite(e[d]))) for d in (0, 1)) < need:
            continue                    # (0.45.0, D2: 3 strokes each way read here)
        hits = [(d, float(e[d, p]), float(pz[d, p])) for d in (0, 1)
                for p in range(e.shape[1]) if np.isfinite(e[d, p]) and np.isfinite(pz[d, p])
                and e[d, p] >= thr]
        if not hits:
            continue
        at = float(np.median([h[2] for h in hits]))
        close = [h for h in hits if abs(h[2] - at) <= tol]
        k = len(close)
        if k < max(2, int(math.ceil(share * m - 1e-9))):
            continue
        rd = []
        for d in (0, 1):
            vals = [h[1] for h in close if h[0] == d]
            m_d = int(np.sum(np.isfinite(e[d])))
            # both directions, each in at least half of its own strokes
            rd.append(float(np.median(vals)) if vals and len(vals) >= max(1, int(math.ceil(m_d / 2.0)))
                      else None)
        if rd[0] is None or rd[1] is None:
            continue
        if max(rd) - float(np.max(lr[:, b])) < thr / 2.0:
            continue                    # a wide feature, not a narrow one
        cand[b] = (k, m, at, rd)
    found = []
    for a, b in _groups([i in cand for i in range(nb)]):
        best = max(range(a, b + 1), key=lambda i: (cand[i][0] / float(cand[i][1]), max(cand[i][3])))
        k, m, at, rd = cand[best]
        found.append({"kind": "narrow", "at": round(at, 1),
                      "from": round(float(edges[a]), 1), "to": round(float(edges[b + 1]), 1),
                      "rise": round(max(rd), 1),
                      "rise_dir": {"fwd": round(rd[0], 1), "back": round(rd[1], 1)},
                      "strokes": [k, m], "wide": False, "bins": [a, b]})
    return found, nline, thr


def _resolution(usable, counts, edges, lo, hi, trim, passes):
    """What the map can resolve (0.44.1): per stroke the spacing of the
    readings used (median and largest gap, the ends of the used part
    included), the bin width, readings per stroke and bin, the share of
    stroke-and-bin cells with at least one reading, and the ends left out."""
    import numpy as np
    dirs = ("fwd", "back")
    a, b = lo + trim, hi - trim
    strokes = sorted(set(int(s) for u in usable.values() for s in u["st"].tolist()))
    rows = []
    for s in strokes:
        meds, worst, ns = [], [], []
        for u in usable.values():
            ps = np.sort(u["pos"][u["st"] == s])
            if len(ps) < 2:
                continue
            g = np.diff(ps)
            meds.append(float(np.median(g)))
            worst.append(float(max(np.max(g), ps[0] - a, b - ps[-1])))
            ns.append(len(ps))
        if meds:
            rows.append({"stroke": s, "dir": dirs[s % 2], "readings": int(min(ns)),
                         "median_mm": round(float(np.median(meds)), 2),
                         "worst_mm": round(max(worst), 1)})
    cover, per_bin = [], []
    for K in counts.values():
        cells = K[np.any(K > 0, axis=2)]                    # [stroke that ran][bin]
        if cells.size:
            cover.append(float(np.mean(cells > 0)))
            per_bin.append(float(np.median(cells[cells > 0])))
    # (R3-12: what is left out at the ends is where the readings used begin
    # and end: the time trim, or the speeding up where that is longer)
    used = [u["pos"] for u in usable.values() if len(u["pos"])]
    if used:
        first = min(float(np.min(x)) for x in used)
        last = max(float(np.max(x)) for x in used)
        a, b = first, last
        trim = max(trim, first - lo, hi - last)
    bin_mm = float(edges[1] - edges[0]) if len(edges) > 1 else 0.0
    med = float(np.median([r["median_mm"] for r in rows])) if rows else None
    worst = max([r["worst_mm"] for r in rows]) if rows else None
    out = {"bin_mm": round(bin_mm, 1), "bins": int(len(edges) - 1),
           "spacing_mm": {"median": None if med is None else round(med, 2),
                          "worst": worst},
           "per_bin": None if not per_bin else int(round(min(per_bin))),
           "coverage": None if not cover else round(min(cover), 3),
           "ends_mm": round(float(trim), 1), "from": round(a, 1), "to": round(b, 1),
           "strokes": rows}
    cap = ("Each point: the median of about %d readings per stroke over %.0f mm"
           % (out["per_bin"] or 0, bin_mm))
    if med is not None:
        cap += " (a reading every %.1f mm, largest gap %.1f mm)" % (med, worst)
    cap += "; the first and last %.0f mm of each stroke are left out. " % trim
    if passes >= 3:
        cap += ("Anything narrower than a point shows only as a narrow tight spot, and "
                "a dip narrower than the reading spacing (about %.1f mm) can be missed."
                % (med or 0.0))
    else:
        cap += "Narrow tight spots are looked for from 3 passes on."
    if out["coverage"] is not None and out["coverage"] < 0.999:
        cap += " %.0f %% of the points lack a reading in some stroke." % (
            100.0 * (1.0 - out["coverage"]))
    out["caption"] = cap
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
           # 0.44.1 (RDM-07): what stopped the test and what was done after it
           "fault": dm.get("fault"), "unhomed": dm.get("unhomed"),
           "scale": "load = (median reading - reading) / median reading x 100, "
                    "per motor, with the median over the whole axis; the "
                    "lines are the average of the motors that turn"}
    for axis in sorted(dm.get("axes") or {}):
        plan = dm["axes"][axis]
        rec = dict(plan)
        rec.setdefault("passes", dm.get("passes"))
        got = (data.get(axis) or {}).get("motors") or {}
        rec["motors"] = {}
        # 0.45.0 (D7): the warm-up strokes, kept apart; the map does not use them
        rec["warmup_strokes"] = (data.get(axis) or {}).get("warmup") or []
        for m in plan.get("motors") or []:
            if not m.get("ok"):
                continue
            r = dict(m)
            r.update(got.get(m["stepper"]) or {})
            rec["motors"][m["stepper"]] = r
        a = analyze_axis(axis, rec)
        a["other"] = plan.get("other")
        a["warmup"] = plan.get("warmup")
        a["shortened"] = plan.get("shortened")
        a["warmup_strokes"] = warmup_summary(rec["warmup_strokes"])
        a["slow_unchecked"] = list(plan.get("slow_unchecked") or [])
        a["rehome_attempts"] = list(plan.get("rehome_attempts") or [])
        if plan.get("rehomed"):
            # 0.45.1: X and Y homed again during the warm-up
            a["rehomed"] = list(plan["rehomed"])
            a["text"].append(
                "X and Y were homed again during the warm-up, with the printer's own "
                "settings, because %s on a slow stroke before SGT was raised, so that stroke "
                "could not be checked for a stall. Every stroke after it was checked." % (
                    _rehome_words(plan["rehomed"][0].get("why") or [])))
        if plan.get("search_speeds"):
            a["search_speeds"] = list(plan["search_speeds"])
        for m in plan.get("motors") or []:
            if not m.get("ok"):
                a["motors"][m["stepper"]] = {"driver": m.get("driver"), "ok": False,
                                             "why": m.get("why"), "samples": 0}
                a["notes"].append("%s is not part of the map: %s"
                                  % (m["stepper"], m.get("why")))
        res["axes"][axis] = a
    return res


def warmup_summary(warm, points=60):
    """0.45.0 (D7): per warm-up stroke {"n", "warmup": True, "dir", "speed",
    "label", "sgt", "motors": {name: {"readings", "median", "lowest",
    "highest", "zeros", "failed", "trace": [[pos, raw], ...]}}}; trace: the
    readings at constant speed, at most `points` of them (evenly picked)."""
    out = []
    for w in warm or []:
        mo = {}
        for name, r in sorted((w.get("motors") or {}).items()):
            sm = _warm_summary(name, r)
            raw, v, pos = r.get("raw") or [], r.get("v") or [], r.get("pos") or []
            vm = max([float(x) for x in v] or [0.0])
            pts = [[round(float(p_), 1), int(x)] for p_, x, vv in zip(pos, raw, v)
                   if vm > 0 and float(vv) >= 0.995 * vm]
            if len(pts) > points:
                step = len(pts) / float(points)
                pts = [pts[int(k * step)] for k in range(points)]
            sm["trace"] = pts
            mo[name] = sm
        out.append({"n": w.get("n"), "warmup": True, "dir": w.get("dir"),
                    "speed": w.get("speed"), "label": w.get("label"),
                    "sgt": dict(w.get("sgt") or {}), "motors": mo})
    return out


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


def stall_reach(grads, i):
    """Per mm of stroke along axis i (0 x, 1 y): how far the toolhead goes
    along x, y and z when one motor (or motors that share one belt: same
    gradient) stands still for the whole stroke and the others turn on, the
    worst over the motors that turn. From the kinematics' own gradients, so
    it holds for Cartesian (nothing), CoreXY and limited_corexy (half the
    stroke on the other axis) and CoreXZ (half the stroke on Z) alike."""
    import numpy as np
    rows = []
    for n in sorted(grads):
        key = tuple(round(float(g), 9) for g in grads[n])
        if key not in rows and any(abs(g) > 1e-12 for g in key):
            rows.append(key)
    worst = np.zeros(3)
    if not rows:
        return worst
    G = np.array(rows, dtype=float)
    cmd = G[:, i].copy()
    for k in range(len(rows)):
        if abs(cmd[k]) < 1e-9:
            continue
        dm = cmd.copy()
        dm[k] = 0.0
        d = np.linalg.lstsq(G, dm, rcond=None)[0]
        worst = np.maximum(worst, np.abs(d))
    return worst


def _stall_cap(ml, i, lo, hi, grads, z):
    """(lo, hi, shortened or None): the stroke, shortened about its middle
    where a motor stalled for the whole of it would take the toolhead closer
    than STALL_ROOM to an end of another axis (from where the stroke runs:
    the middle of the other axis, at height z)."""
    reach = stall_reach(grads, i)
    axes = ml.info.get("axes") or {}
    mid = _mid(ml)
    full = hi - lo
    cap, by = full, None
    for j, name in enumerate("xyz"):
        if j == i or reach[j] < 1e-6:
            continue
        a = axes.get(name) or {}
        if "min" not in a or "max" not in a:
            continue
        at = mid[j] if j < 2 else z
        if at is None:
            continue
        # (Z: down to the bed, never below Z = 0, whatever position_min says)
        bottom = max(float(a["min"]), 0.0) if name == "z" else float(a["min"])
        room = min(at - bottom, float(a["max"]) - at) - STALL_ROOM
        c = max(0.0, room) / float(reach[j])
        if c < cap - 1e-9:
            cap, by = c, name
    if by is not None and full - cap < 0.5:
        by = None                       # (less than half a millimetre: not worth saying)
    if by is None:
        return lo, hi, None
    c0 = (lo + hi) / 2.0
    lo2, hi2 = c0 - cap / 2.0, c0 + cap / 2.0
    return lo2, hi2, {"by_mm": round(full - cap, 1), "full": [round(lo, 1), round(hi, 1)],
                      "axis": by.upper(), "reach": round(float(reach["xyz".index(by)]), 3),
                      "room_mm": STALL_ROOM}


def axis_plan(ml, axis, speed=None, grads=None, steppers=None, cut=0.0, z=None):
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
    # 0.44.1: a stroke a stalled motor could not turn into a crash on
    # another axis (one motor of a CoreXY standing while the other turns
    # moves the toolhead along the other axis by half the stroke)
    if z is None:
        try:
            z = float(ml._toolhead().get_position()[2])
        except Exception:
            z = None
    lo, hi, short = _stall_cap(ml, i, lo, hi, grads, z)
    if short:
        out.update(lo=round(lo, 3), hi=round(hi, 3), shortened=short)
        out["notes"].append(
            "the %s stroke is %.0f mm shorter than the travel allows (%s %.0f to %.0f "
            "instead of %.0f to %.0f): if one motor stalled for a whole stroke while "
            "the other turned on, the toolhead would move along %s by %.0f %% of the "
            "stroke, and it must stay %.0f mm inside the %s travel" % (
                A, short["by_mm"], A, lo, hi, short["full"][0], short["full"][1],
                short["axis"], 100 * short["reach"], STALL_ROOM, short["axis"]))
    vmax = float((ml.info.get("limits") or {}).get("max_velocity") or 0.0) or 100.0
    geo = {}
    for n in turning:
        st = (ml.info.get("steppers") or {}).get(n) or {}
        sd = steppers[n].get_step_dist()
        rev = sd * int(st.get("microsteps") or 16) * int(
            st.get("full_steps_per_rotation") or 200)
        geo[n] = (sd, rev, abs(grads[n][i]))
    out["current_cut"] = float(cut)
    v_low = None                # set below, once the speed is known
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
    # 0.45.0 (R1-1): the lowest speed the axis will run at. A StallGuard2
    # reading with an SGT to search starts on slow strokes (search_speeds),
    # and the mode switch must hold there too.
    sg2 = False
    for n in turning:
        section, obj = _tmc(ml, n)
        if not AUTO_SGT or obj is None or getattr(obj, "fields", None) is None:
            continue
        f0 = _fields_now(obj)
        p0 = motor_plan(section, f0, _clock(obj), geo[n][0], v * geo[n][2])
        sg2 = sg2 or (p0["ok"] and p0["reg"] == "DRV_STATUS" and f0.get("sgt") is not None)
    if sg2:
        ladder = search_speeds(v, [{"turns_per_s": v * geo[n][2] / geo[n][1]
                                    if geo[n][1] else 0.0} for n in turning])
        v_low = ladder[0] if ladder else None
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
            p = motor_plan(section, f, _clock(obj), sd, v_motor,
                           None if v_low is None else v_low * share)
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
    # 0.44.1 (R1-2): every motor that turns for the stroke must be read, or a
    # stall of the one that is not would go unseen
    unread = [m for m in out["motors"] if not m["ok"]]
    if unread:
        out["why"] = ("%s turn%s for a move along %s but cannot be read (%s), so a "
                      "stall of %s could not be seen" % (
                          " and ".join(m["stepper"] for m in unread),
                          "s" if len(unread) == 1 else "", A, _whys(unread),
                          "it" if len(unread) == 1 else "them"))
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


class _Stall(MechError):
    """A suspected stall seen in the readings of a stroke (0.44.1, RDM-07)."""
    def __init__(self, text, event=None):
        MechError.__init__(self, text)
        self.event = event or {}


class _Shutdown(MechError):
    """Klipper shut down while the drag map ran."""


def _level(vals):
    """(median, robust noise) of the readings above zero, or (None, None)
    when there are fewer than 8 of them. The noise is 1.48 x the median
    distance from the median (the standard deviation for normal noise)."""
    v = sorted(float(x) for x in vals if x > 0)
    if len(v) < 8:
        return None, None
    med = _median(v)
    return med, 1.4826 * _median([abs(x - med) for x in v])


def _credible(level, noise):
    """A reading that sits well clear of zero: a run of zeros on it is a
    stall, not noise (0.44.1). Single readings of a reading that hovers
    near zero touch it by chance; that is an unusable reading, not a stall."""
    return level is not None and level >= LIMITS["min_median"] and \
        level >= STALL_SIGMAS * float(noise or 0.0)


ALIVE_ZEROS = 0.01      # 0.45.1: share of a stroke's readings that may be zero
                        # (single ones) in a reading that is "alive"


def _rehome_words(items):
    """'the reading of stepper_y was at or near zero at 40 mm/s (stepper_y read
    0 in all 271 readings)' for the slow strokes that made X and Y be homed
    again (0.45.1)."""
    first = items[0] if items else {}
    ms = []
    for it in items:
        for n in it.get("motors") or []:
            if n not in ms:
                ms.append(n)
    return "the reading of %s was at or near zero at %.0f mm/s (%s)" % (
        " and ".join(ms) or "a motor", float(first.get("speed") or 0.0), first.get("read") or "")


def alive(raw, v):
    """0.45.1: a low but steady reading at constant speed: at least 8
    readings, their median at least LIMITS["min_median"] counts, at most
    ALIVE_ZEROS of them (and never STALL_READINGS in a row) at zero. Such a
    stroke counts as checked even where the reading is too low against its
    own noise for _credible: a motor that stalls reads zero (StallGuard2's
    stall end), for the whole stroke when it stalls from the start, or from
    the stall on, so neither is ever alive. -> (alive, median) ."""
    if raw is None or v is None or not len(raw) or len(v) != len(raw):
        return False, None
    vm = max(float(x) for x in v)
    if vm <= 0:
        return False, None
    r = [float(x) for x, vv in zip(raw, v) if float(vv) >= 0.995 * vm]
    if len(r) < 8:
        return False, None
    med = _median(r)
    zeros = [x <= 0 for x in r]
    if med < LIMITS["min_median"] or sum(zeros) > max(1, int(ALIVE_ZEROS * len(r))):
        return False, med
    if any(b - a + 1 >= STALL_READINGS for a, b in _groups(zeros)):
        return False, med
    return True, med


def stroke_stall(raw, v, pos=None, seen=None):
    """The stall check of one stroke (0.44.1, RDM-07): run after every
    stroke, the warm-up strokes too, before anything else is queued.

    raw, v, pos: the readings of that stroke with the speed and position
    each was taken at. seen: the level this motor read in an earlier stroke
    (same SGT), when it was clear of zero, or None.

    A suspected stall, at constant speed, on a reading that otherwise stands
    clear of zero (_credible):
      1. STALL_READINGS or more readings at zero one after the other;
      2. STALL_READINGS or more one after the other below LOW_SHARE of the
         running median of the stroke's readings so far that were not low
         (once LOW_AFTER of them set it; before that, of `seen`): near a stall a TMC2209 falls to a low level of its
         own, not always to zero (datasheet, StallGuard4);
      3. a whole stroke at zero, or below LOW_SHARE of `seen`, on a motor
         that read clear of zero before.
    A reading at or near zero from the start, or one that touches zero here
    and there, is an unusable reading (the analysis says "no map" and why),
    not a stall.
    -> None or {"at": position of the first reading of the run or None,
    "persists": the run reaches the end of the stroke, "readings": its
    length, "level": the level it fell from, "low": True for rule 2}."""
    import bisect
    if raw is None or v is None or not len(raw) or len(v) != len(raw):
        return None
    vmax = max(float(x) for x in v)
    if vmax <= 0:
        return None
    keep = [k for k in range(len(raw)) if float(v[k]) >= 0.995 * vmax]
    r = [float(raw[k]) for k in keep]
    p = [float(pos[k]) for k in keep] if pos is not None and len(pos) == len(raw) else None
    if len(r) < STALL_READINGS:
        return None
    if seen is not None and all(x <= LOW_SHARE * float(seen) for x in r):
        return {"at": p[0] if p else None, "persists": True, "readings": len(r),
                "level": round(float(seen), 1), "whole": True,
                "low": any(x > 0 for x in r)}
    if all(x <= 0 for x in r):
        return None                     # never read anything here: no reading
    low, srt = [], []                   # srt: the readings so far not taken as low
    for x in r:
        ref = _median(srt) if len(srt) >= LOW_AFTER else seen
        low.append(x <= 0 or (ref is not None and ref > 0 and x < LOW_SHARE * ref))
        if not low[-1]:
            bisect.insort(srt, x)
    runs = [(a, b) for a, b in _groups(low) if b - a + 1 >= STALL_READINGS]
    if not runs:
        return None
    level, noise = _level([x for x, f in zip(r, low) if not f])
    if level is None:
        level, noise = (seen, 0.0) if seen is not None else (None, None)
    if not _credible(level, noise):
        return None
    a, b = runs[0]
    return {"at": p[a] if p else None, "persists": runs[-1][1] == len(r) - 1,
            "readings": b - a + 1, "level": round(float(level), 1),
            "low": any(r[k] > 0 for k in range(a, b + 1))}


def stall_text(n, A, ev, during=""):
    where = (" at about %s = %s mm" % (A, _fmt_mm(ev["at"]))
             if ev.get("at") is not None else "")
    how = (" and stayed there" if ev.get("persists") else
           " for %d readings in a row" % ev.get("readings", STALL_READINGS))
    if ev.get("whole"):
        how = " for the whole stroke, after reading about %d before" % ev.get("level", 0)
        where = ""
    zero = ("near zero (under %.0f %% of its usual reading)" % (100 * LOW_SHARE)
            if ev.get("low") else "zero")
    return ("possible stall%s: the load reading of %s fell to %s%s%s, so the "
            "motor may have lost steps and the printer's position may be off. "
            "The test was stopped" % (" " + during if during else "", n, zero, where, how))


def _stop_on_stall(rec, A, seen=None, stroke=None, during=""):
    """After every stroke (0.44.0, finding 17; 0.44.1 every stroke and any
    run of zeros on a credible reading): a suspected stall stops the test
    with _Stall before anything else is queued. rec: {stepper: {"stroke",
    "pos", "v", "raw"}}; the last stroke in it is checked (or `stroke`).
    seen: {stepper: level read before at the same SGT}; without it the
    earlier strokes in rec give it."""
    for n, m in sorted(rec.items()):
        raw = m.get("raw") or []
        st = m.get("stroke") or [0] * len(raw)
        last = stroke if stroke is not None else (st[-1] if st else None)
        idx = [k for k, s in enumerate(st) if s == last]
        if not idx:
            if seen is not None and seen.get(n) is not None and stroke is not None:
                raise MechError("%s gave no reading in this stroke, so it could not "
                                "be checked for a stall" % n)
            continue
        v, pos = m.get("v") or [], m.get("pos") or []
        before = None
        if seen is not None:
            before = seen.get(n)
        else:
            earlier = [k for k, s in enumerate(st) if s != last]
            if earlier:
                vm = max(float(v[k]) for k in earlier)
                lv, nz = _level([raw[k] for k in earlier if float(v[k]) >= 0.995 * vm])
                before = lv if _credible(lv, nz) else None
        ev = stroke_stall([raw[k] for k in idx], [v[k] for k in idx],
                          [pos[k] for k in idx] if len(pos) == len(raw) else None, before)
        if ev is None and before is not None:
            vm = max(float(v[k]) for k in idx)
            if sum(1 for k in idx if vm > 0 and float(v[k]) >= 0.995 * vm) < STALL_READINGS:
                # read clear of zero before, next to nothing now: this stroke
                # cannot be checked for a stall (the caller treats it so)
                raise MechError("%s gave next to no reading in this stroke, so it "
                                "could not be checked for a stall" % n)
        if ev is not None:
            ev = dict(ev, motor=n, during=during or None)
            raise _Stall(stall_text(n, A, ev, during), ev)


GAP_END_READS = 4       # 0.44.1 (R5-1): a stroke counts as checked only when its
GAP_IN_READS = 6        # readings cover its constant-speed part: no gap longer than
GAP_END_MM = 12.0       # this many reading spacings (and mm) at its ends or inside,
GAP_IN_MM = 20.0        # and no more than FAIL_SHARE of the reads failed
FAIL_SHARE = 1.0 / 3.0


def stroke_gaps(pos, v, segs, i, failed=0):
    """Why the readings of one motor in one stroke do not cover its constant-
    speed part (0.44.1, R5-1), or None. pos, v: its placed readings of that
    stroke; segs: the pieces of the move (_segments); failed: reads of it that
    failed in that stroke. A stall in a part with no reading would be seen
    only in the next stroke, from a position already lost."""
    cruise = [(st[i], st[i] + r[i] * sv * mt) for pt, mt, sv, acc, st, r in segs
              if not acc and sv > 0 and mt > 0 and abs(r[i]) > 1e-9]
    if not cruise:
        return None
    c0 = min(min(a, b) for a, b in cruise)
    c1 = max(max(a, b) for a, b in cruise)
    vmax = max(sv for pt, mt, sv, acc, st, r in segs if not acc)
    ps = sorted(float(p) for p, vv in zip(pos, v)
                if float(vv) >= 0.995 * vmax and c0 - 1.0 <= float(p) <= c1 + 1.0)
    total = len(pos) + int(failed)
    if total and failed > FAIL_SHARE * total:
        return "%d of %d reads failed in this stroke" % (failed, total)
    if len(ps) < 2:
        return "it gave next to no reading in this stroke"
    gaps = [b - a for a, b in zip(ps, ps[1:])]
    sp = _median(gaps)
    end = max(ps[0] - c0, c1 - ps[-1])
    if end > max(GAP_END_READS * sp, GAP_END_MM):
        return ("its readings stop %.0f mm before an end of the constant-speed part"
                % end)
    if max(gaps) > max(GAP_IN_READS * sp, GAP_IN_MM):
        return "its readings leave a gap of %.0f mm" % max(gaps)
    return None


def _note_levels(rec, stroke, seen):
    """After a stroke without a stall: the level each motor read, where it
    stood clear of zero (the "read before" of stroke_stall)."""
    for n, m in rec.items():
        st = m.get("stroke") or []
        idx = [k for k, s in enumerate(st) if s == stroke]
        if not idx:
            continue
        vm = max(float(m["v"][k]) for k in idx)
        lv, nz = _level([m["raw"][k] for k in idx if float(m["v"][k]) >= 0.995 * vm])
        if _credible(lv, nz):
            seen[n] = lv


def _is_shutdown(ml):
    fn = getattr(getattr(ml, "printer", None), "is_shutdown", None)
    try:
        return bool(fn()) if callable(fn) else False
    except Exception:
        return False


def _mark_unhomed(ml, why=None):
    """X and Y marked as not homed after a fault that may have lost the
    position (0.44.1), with exp_homing's helper, so that Klipper refuses a
    move until G28. That helper never switches the motors off (on some
    printers the Z axis sinks with its motors off); where the kinematics
    cannot clear the homed state it says so, and (0.45.0, M4) it notes on
    MotionCal that the position may be lost, so that every MotionCal
    command that moves refuses until the printer is homed. It is always
    called, also where clear_homing_state is missing. Returns what was
    done, in words."""
    from .. import exp_homing
    try:
        return exp_homing._unhome(ml, "xy", why=why)
    except TypeError:
        try:
            return exp_homing._unhome(ml, "xy")
        except Exception:
            logging.exception("MotionCal: drag map: clearing the homed state failed")
    except Exception:
        logging.exception("MotionCal: drag map: clearing the homed state failed")
    return ("the homed state could not be cleared, so X and Y still show as homed, "
            "but their position may be lost")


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
    [CURRENT_CUT=0..50] CONFIRM=1. CURRENT_CUT left out: 0 when a motor is
    read in StealthChop (TMC2209/2226, TMC2240 in StealthChop), else 25."""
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
             "[AXIS=X|Y|XY] [SPEED=100] [PASSES=3] [CURRENT_CUT=0..50, default 0 on "
             "TMC2209/2226 and TMC2240 in StealthChop, else 25] CONFIRM=1"),)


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
    # 0.44.1: every field is tried, also after one that fails
    bad = []
    for k, v in was["fields"].items():
        try:
            if int(f.get_field(k)) != v:
                _set_field(ml, name, k, v)
        except Exception as e:
            logging.exception("MotionCal: %s of %s not put back", k, name)
            bad.append("%s (%s)" % (k, e))
    if bad:
        raise MechError("current fields not put back: %s" % ", ".join(bad))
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


class _WaitFailed(MechError):
    """Waiting for the queued moves to finish failed (0.45.0, M2): what the
    printer did since is not known for certain."""


def _commanded(th):
    """The toolhead's commanded x, y, z, or None when it cannot be read.
    Klipper changes it only once a move has passed its checks, so a move
    that raised with it unchanged was refused before anything ran."""
    try:
        return [float(x) for x in list(th.get_position())[:3]]
    except Exception:
        return None


def _same(a, b):
    return a is not None and b is not None and all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def _warm_summary(name, r):
    """What one motor read in one warm-up stroke, in numbers (0.45.0, D7/D8):
    readings at constant speed, their median, lowest, highest, how many at
    zero, and how many reads failed."""
    raw, v = r.get("raw") or [], r.get("v") or []
    vm = max([float(x) for x in v] or [0.0])
    keep = [float(x) for x, vv in zip(raw, v) if vm > 0 and float(vv) >= 0.995 * vm]
    return {"readings": len(keep), "median": _median(keep),
            "lowest": min(keep) if keep else None, "highest": max(keep) if keep else None,
            "zeros": sum(1 for x in keep if x <= 0), "failed": int(r.get("failed") or 0)}


def _read_words(name, r, speed=None):
    """'stepper_x read 0 in 70 of 75 readings, the highest 14' (0.45.0, D8:
    what was read, not "no reading", when it was zero)."""
    w = _warm_summary(name, r)
    if not w["readings"]:
        return "%s gave no reading%s" % (
            name, " (%d reads failed)" % w["failed"] if w["failed"] else "")
    if w["zeros"] == w["readings"]:
        return "%s read 0 in all %d readings" % (name, w["readings"])
    return "%s read a median of %d (from %d to %d), %d of %d readings at 0" % (
        name, int(round(w["median"])), int(w["lowest"]), int(w["highest"]),
        w["zeros"], w["readings"])


def run(ml, gcmd, run_dir, center, meta):
    """The test itself, as test "drag" of a run. Whatever it changes in a
    driver is put back when it ends, also when it fails or is stopped.

    Safety (0.44.1, RDM-07; 0.45.0). Each stroke is one move from end to end
    of the stroke, queued whole. Klipper puts a move into its motion queue as
    soon as it is asked for it (here: get_last_move_time right after the
    move) and sends its steps to the board up to about 0.7 s ahead; nothing
    short of an emergency stop takes a queued move back. So a stall inside a
    stroke cannot stop that stroke: each stroke is checked when it ends, and
    the worst case after a stall is the rest of that stroke at the test
    speed, at most the stroke length (the axis travel less 2 x MARGIN). A
    stalled motor falls behind, so along the stroke's own axis the toolhead
    ends short of the stroke's end, not beyond it; on CoreXY, where one motor
    can stall while the other turns on, the toolhead can drift along the
    other axis by up to half of what is left of the stroke (the stroke is
    shortened where that could reach an end, _stall_cap). Splitting a stroke
    into short moves would not shorten that much: Klipper and Kalico keep 0.7
    to 2 s of motion queued to hold a constant speed, and a queue that runs
    low brings the toolhead to a stop in the middle of the measurement.
    What comes after a stroke is decided by its readings: every stroke, the
    warm-up too, is read and checked (stroke_stall) before the next move is
    queued. A stroke counts as unchecked from just BEFORE its move is asked
    for (0.45.0, M1) until its checks passed; only a move that Klipper
    refused with the commanded position unchanged clears that. After a
    suspected stall, a stroke that could not be checked, a wait for the
    moves that failed (M2), a driver value that could not be put back, or a
    Klipper shutdown, nothing else is moved: no short tuning move, no return
    to the centre, no next axis. Every put-back is still tried, one by one.
    A return move or tuning move that fails ends the run there too (M3): no
    next axis, the error is raised once the readings are saved. Where the
    position may be lost X and Y are marked as not homed (_mark_unhomed), so
    Klipper and MotionCal refuse the next move until the printer is homed.
    0.45.1: on the slow strokes of the SGT search a StallGuard2 reading at
    or near zero does not stop the test: SGT is raised and the stroke made
    again. That stroke was not checked for a stall, so before anything
    faster X and Y are homed again (G28 X Y, the printer's own homing) with
    every driver value back at the printer's own; then the measurement
    values and the SGT found go back on. The slow strokes keep the full
    (stall-capped, _stall_cap) length: an unseen stall there cannot reach
    another axis's end, the homing removes the doubt, and the SGT found over
    the whole travel is the one the measurement needs. A low but steady
    reading (alive) counts as checked."""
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
        p = axis_plan(ml, a, speed, grads, steppers, cut=cut, z=z)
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
    n_strokes = sum(2 * passes + 2 + len(search_speeds(p["speed"], p["motors"]))
                    for p in plans)
    done = [0]
    for p in plans:
        axis = p["axis"]
        i = "xy".index(axis)
        A = axis.upper()
        motors = [m for m in p["motors"] if m["ok"]]
        objs = {m["stepper"]: _tmc(ml, m["stepper"])[1] for m in motors}
        rec = {m["stepper"]: {"stroke": [], "pos": [], "v": [], "raw": [],
                              "failed": 0, "stealth_seen": 0} for m in motors}
        # 0.45.0 (D7): the warm-up strokes are kept too (marked as such), so
        # that a run stopped in the warm-up can be looked into; the map does
        # not use them
        warm = []
        data[axis] = {"motors": rec, "warmup": warm}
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
        err = None              # what ended the strokes early, if anything
        # "unchecked": a stroke asked for whose readings were not yet checked;
        # "wait": a wait for the moves that failed (what ran is not known)
        state = {"unchecked": None, "wait": None, "nudge": None,
                 "rehome": [], "rehome_err": None}   # (0.45.1)
        seen = {m["stepper"]: None for m in motors}     # see stroke_stall
        seen_v = {m["stepper"]: None for m in motors}   # the speed `seen` was read at
        from .. import exp_stealth
        hold = max([MODE_HOLD] + [exp_stealth.at1_hold(_clock(objs[m["stepper"]]))
                                  for m in motors])

        def down(what=""):
            # 0.45.0: after a shutdown nothing more is written or moved (a
            # wait returns early into a shutdown, it does not raise)
            if _is_shutdown(ml):
                raise _Shutdown("Klipper shut down during the drag map")

        def settle(what, pause=None):
            # 0.45.0 (M2): a wait that fails is a fault, not a log line
            try:
                if pause is not None:
                    th.dwell(pause)
                th.wait_moves()
            except Exception as e:
                state["wait"] = "%s: %s" % (what, e)
                raise _WaitFailed("waiting for the moves to finish failed (%s: %s)"
                                  % (what, e))
            down()
        try:
            down()
            # (M1 for the travel too: unchecked from before it is sent until
            # its wait finished; only a refusal with nothing queued clears it)
            before = _commanded(th)
            state["unchecked"] = "the move to the start of the stroke"
            try:
                ml._move(a_pt, ml.travel_speed)
            except Exception:
                if _same(_commanded(th), before):
                    state["unchecked"] = None
                raise
            settle("the move to the start of the stroke")
            state["unchecked"] = None
            def apply_settings(again=False):
                # the driver values for the measurement; again: after homing
                # X and Y again with the printer's own (0.45.1), then also the
                # SGT the search had found
                for m in motors:
                    for field, value in m["changes"]:
                        orig = m["original"].get(field)
                        if orig is None:
                            continue
                        changed.append((m["stepper"], field, orig))
                        down()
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
                    down()
                    _set_current(ml, n, c["target"])
                    used = _run_current(ml, objs[n])
                    if n not in cut_done:
                        cut_done.append(n)
                    for pm in plan_meta["motors"]:
                        if pm["stepper"] == n:
                            pm["current"] = dict(c, used=None if used is None else round(used, 3))
                    if not again:
                        ml._msg(gcmd, "%s: run current %.2f A, %s for the measurement "
                                "(%.0f %% less)" % (n, c["now"], "%.2f A" % used
                                                     if used is not None
                                                     else "about %.2f A" % c["target"], cut))
                    if not again and m["source"] == "StealthChop" and \
                            f.lookup_register("irun", None) \
                            is not None and int(f.get_field("irun")) < STEALTH_IRUN_MIN:
                        plan_meta["notes"].append(
                            "%s: at this current the driver's setting is %d of 31; "
                            "the datasheets put the least for StealthChop's own "
                            "regulation at %d. A smaller reduction gives a steadier "
                            "reading" % (n, int(f.get_field("irun")), STEALTH_IRUN_MIN))
                if again:
                    for m in shift:
                        n = m["stepper"]
                        was = int(m["fields"]["sgt"])
                        if sgt[n] != was:
                            changed.append((n, "sgt", was))
                            down()
                            _set_field(ml, n, "sgt", sgt[n])

            shift = [m for m in motors if AUTO_SGT and m["reg"] == "DRV_STATUS"
                     and (m.get("fields") or {}).get("sgt") is not None]
            sgt = {m["stepper"]: int(m["fields"]["sgt"]) for m in shift}
            apply_settings()
            if changed:
                settle("the standstill after the driver changes", hold)
            ml._set_limits(vmax, p["accel"])
            # motors now in a StealthChop that has not tuned itself yet
            fresh = [m["stepper"] for m in motors if m["source"] == "StealthChop"
                     and (any(c[0] in ("en_spreadcycle", "tpwmthrs") for c in m["changes"])
                          or m["stepper"] in cut_done)]
            def tune(at_pt):
                # a few slow steps bring the driver to run current, and the
                # standstill right after them is what it tunes its offset in
                near = list(at_pt)
                near[i] += NUDGE_MM if at_pt[i] + NUDGE_MM <= p["hi"] else -NUDGE_MM
                before = _commanded(th)
                state["unchecked"] = "the short tuning move"
                try:
                    down()
                    ml._move(near, NUDGE_SPEED)
                    down()
                    ml._move(at_pt, NUDGE_SPEED)
                except _Shutdown:
                    raise
                except Exception as e:
                    # 0.45.0 (M3): a failed tuning move ends the run, also one
                    # refused before anything was queued
                    state["nudge"] = "the short tuning move before the strokes failed (%s)" % e
                    if _same(_commanded(th), before):
                        state["unchecked"] = None
                    raise
                settle("the short tuning move", hold)
                state["unchecked"] = None
            if fresh:
                tune(a_pt)
                plan_meta["stealth_tuned_first"] = fresh

            def stroke(s, forward, into, text, v_stroke, slow=False):
                # 0.44.1 (RDM-07): every stroke is read and checked for a
                # stall before the next one is queued. A stroke is one move:
                # once queued it runs to its end (see the notes on queuing
                # in run()), so the check decides what comes after it.
                if _is_shutdown(ml):
                    raise _Shutdown("Klipper shut down during the drag map")
                ml._stop_point()
                ml.web.progress(min(1., done[0] / float(n_strokes)),
                                "drag map %s: %s" % (A, text))
                t0 = th.get_last_move_time()
                # 0.45.0 (M1): unchecked from before the move is asked for;
                # only a refusal with the commanded position unchanged
                # (nothing was queued) clears it
                before = _commanded(th)
                state["unchecked"] = text
                try:
                    down()
                    ml._move(b_pt if forward else a_pt, v_stroke)
                except Exception:
                    if _same(_commanded(th), before):
                        state["unchecked"] = None
                    raise
                t1 = th.get_last_move_time()
                got = _sample_stroke(ml, motors, objs, t0, t1)
                try:
                    th.wait_moves()
                except Exception as e:
                    state["wait"] = "%s: %s" % (text, e)
                    raise _WaitFailed("waiting for the stroke to finish failed (%s)" % e)
                down()
                segs = _segments(ml, th, t0, t1)
                _place(got, segs, i, s, into)
                try:
                    _stop_on_stall(into, A, seen=seen, stroke=s, during=(
                        "during the warm-up" if into is not rec else "in %s" % text))
                except _Stall as e:
                    ev = dict(e.event, speed=v_stroke)
                    n = ev.get("motor")
                    if ev.get("whole") and seen_v.get(n) and seen_v[n] < v_stroke - 1e-6:
                        # (0.45.0, D6: the reading fell away as the speed rose)
                        ev["seen_speed"] = seen_v[n]
                        raise _Stall(
                            "%s. If the axis ran freely, the reading at %.0f mm/s and "
                            "this motor current is too low to show a stall (it read about "
                            "%d at %.0f mm/s): use a lower speed or a smaller current "
                            "reduction" % (str(e).rstrip("."), v_stroke,
                                           int(ev.get("level") or 0), seen_v[n]), ev)
                    raise _Stall(str(e), ev)
                # 0.44.1 (R5-1): the readings must cover the stroke, or a stall in
                # the part not read would be seen one stroke late
                for m in motors:
                    n = m["stepper"]
                    st_ = into[n]["stroke"]
                    idx = [k for k, x in enumerate(st_) if x == s]
                    why = stroke_gaps([into[n]["pos"][k] for k in idx],
                                      [into[n]["v"][k] for k in idx],
                                      [g for g in segs if g[0] >= t0 - 1e-3
                                       and g[0] + g[1] <= t1 + 1e-3], i,
                                      got[n]["failed"])
                    if why:
                        raise MechError("%s: %s, so it could not be checked for a stall"
                                        % (n, why))
                had = dict(seen)
                _note_levels(into, s, seen)
                live = {}
                if slow:
                    # 0.45.1: on the slow strokes of the SGT search a low but
                    # steady reading counts as checked (alive): it is never what
                    # a stalled motor gives
                    for m in motors:
                        n = m["stepper"]
                        if seen.get(n) is None:
                            idx = [k for k, x in enumerate(into[n]["stroke"]) if x == s]
                            ok_, med_ = alive([into[n]["raw"][k] for k in idx],
                                              [into[n]["v"][k] for k in idx])
                            if ok_:
                                seen[n] = med_
                                live[n] = med_
                for n in seen:
                    if seen[n] is not None and seen[n] != had.get(n):
                        seen_v[n] = v_stroke
                # 0.44.1 (R1-1): a motor without a level clear of zero (at this
                # SGT) cannot show a stall: a motor that stalled in the first
                # acceleration reads zero for the whole stroke, just like one
                # that gives no usable reading. Such a stroke is unchecked.
                blind = [m["stepper"] for m in motors if seen.get(m["stepper"]) is None]
                if blind:
                    sg2 = [n for n in blind if any(m["stepper"] == n and m["reg"] == "DRV_STATUS"
                                                   for m in motors)]
                    # (0.45.0, D6/D8: what was read, and what to change; never
                    # driver_SGT in printer.cfg, which sensorless homing uses too)
                    sub = {n: {k: [into[n][k][j] for j, x in enumerate(into[n]["stroke"])
                                   if x == s] for k in ("raw", "v")} for n in blind}
                    for n in blind:
                        sub[n]["failed"] = got[n]["failed"]
                    shift_n = set(m["stepper"] for m in shift)
                    if slow and all(n in shift_n for n in blind):
                        # 0.45.1: a slow stroke of the SGT search on which a
                        # StallGuard2 reading sat at or near zero: SGT is raised
                        # and the stroke made again. The stroke could not be
                        # checked for a stall, so X and Y are homed again before
                        # anything faster (rehome)
                        item = {"speed": round(float(v_stroke), 1), "motors": list(blind),
                                "read": "; ".join(_read_words(n, sub[n]) for n in blind),
                                "sgt": {n: sgt[n] for n in blind},
                                "warmup_n": len(warm)}      # (its index in warmup)
                        state["rehome"].append(item)
                        plan_meta.setdefault("slow_unchecked", []).append(dict(item))
                        state["last_blind"] = list(blind)
                        state["unchecked"] = None
                        done[0] += 1
                        return
                    raise MechError(
                        "the load reading of %s was at or near zero (or missing) for the "
                        "whole stroke at %.0f mm/s (%s): either the reading at this speed "
                        "and motor current is too low to show a stall, or the motor "
                        "stalled from the start, and the two cannot be told apart. %s" % (
                            " and ".join(blind), v_stroke,
                            "; ".join(_read_words(n, sub[n]) for n in blind),
                            ("Run the test again at a lower speed or with a smaller "
                             "current reduction (CURRENT_CUT)" if sg2 or cut else
                             "Run the test again at another speed")))
                state["unchecked"] = None
                state["last_blind"] = []
                done[0] += 1

            def warm_stroke(forward, v_stroke, text, slow=False):
                # one warm-up stroke, kept with its speed and SGT (D7), also
                # when its check stops the test
                tmp = {m["stepper"]: {"stroke": [], "pos": [], "v": [], "raw": [],
                                      "failed": 0, "stealth_seen": 0} for m in motors}
                try:
                    stroke(0, forward, tmp, text, v_stroke, slow)
                finally:
                    warm.append({"n": len(warm), "dir": "fwd" if forward else "back",
                                 "speed": round(float(v_stroke), 1), "label": text,
                                 "sgt": {m["stepper"]: sgt[m["stepper"]] for m in shift},
                                 "motors": {n: {k: tmp[n][k] for k in
                                                ("pos", "v", "raw", "failed")}
                                            for n in tmp}})
                return tmp
            # The warm-up: there and back once at least at the test speed, not
            # measured, so that drivers and belts have settled. Where a
            # StallGuard2 reading sits at or near an end of its scale, SGT is
            # shifted between these strokes until it does not (SGT_TRIES
            # times at most). 0.45.0 (D6): for those drivers the search starts
            # on slow strokes (search_speeds) and climbs to the test speed.
            # Every warm-up stroke is read for the stall check (0.44.1).
            tries = [0]

            sgt_at = {}

            def shift_sgt(tmp, low, v_here, up_only=False):
                moved = False
                for m in shift:
                    n = m["stepper"]
                    new = sgt_step(tmp[n]["raw"], tmp[n]["v"], sgt[n], m["top"], low) \
                        if tries[0] < SGT_TRIES else None
                    if new is None or (up_only and new < sgt[n]):
                        # (0.45.0, R1-2: the reading rises as the speed falls, so a
                        # high reading on a slow stroke says nothing of the test speed)
                        continue
                    sgt_at[n] = v_here
                    if not any(c[0] == n and c[1] == "sgt" for c in changed):
                        changed.append((n, "sgt", int(m["fields"]["sgt"])))
                    down()
                    _set_field(ml, n, "sgt", new)
                    sgt[n] = new
                    seen[n] = None      # a level read at another SGT says nothing
                    seen_v[n] = None
                    moved = True
                if moved:
                    tries[0] += 1
                return moved
            ladder = search_speeds(p["speed"], motors) if shift else []
            if ladder:
                plan_meta["search_speeds"] = list(ladder)
            w = 0
            state["last_blind"] = []

            def rehome(where):
                # 0.45.1: X and Y homed again with the printer's own settings,
                # because a slow stroke could not be checked for a stall
                settle("the standstill before homing X and Y again")
                bad = []
                for name, field, orig in reversed(changed):
                    down()
                    try:
                        if field == CURRENT:
                            _restore_current(ml, name, objs[name], orig)
                        else:
                            _set_field(ml, name, field, orig)
                    except Exception as e2:
                        logging.exception("MotionCal: restoring %s of %s failed", field, name)
                        bad.append("%s: %s (%s)" % (name, "the run current"
                                                    if field == CURRENT else field, e2))
                if bad:
                    raise MechError("before homing X and Y again, not everything could be put "
                                    "back to the printer's own settings: %s" % "; ".join(bad))
                del changed[:]
                ml._set_limits(vmax, amax)
                down()
                state["unchecked"] = "homing X and Y again"
                try:
                    ml.gcode.run_script_from_command("G28 X Y")
                    th.wait_moves()
                except Exception as e:
                    state["rehome_err"] = "%s" % (e,)
                    plan_meta.setdefault("rehome_attempts", []).append(
                        {"before": where, "outcome": "failed", "error": "%s" % (e,)})
                    raise MechError("homing X and Y again failed (%s)" % e)
                down()
                state["unchecked"] = None
                apply_settings(again=True)
                settle("the standstill after the driver changes", hold)
                ml._set_limits(vmax, p["accel"])
                start = a_pt if w % 2 == 0 else b_pt
                before = _commanded(th)
                state["unchecked"] = "the move to the start of the stroke"
                try:
                    down()
                    ml._move(start, ml.travel_speed)
                except Exception:
                    if _same(_commanded(th), before):
                        state["unchecked"] = None
                    raise
                settle("the move to the start of the stroke")
                state["unchecked"] = None
                if fresh:
                    tune(start)
                info = {"why": list(state["rehome"]), "before": where}
                plan_meta.setdefault("rehomed", []).append(info)
                plan_meta.setdefault("rehome_attempts", []).append(
                    {"before": where, "outcome": "done"})
                ml._msg(gcmd, "drag map %s: X and Y were homed again (with the printer's own "
                        "settings), because %s on a slow stroke before SGT was raised, so "
                        "that stroke could not be checked for a stall" % (
                            A, _rehome_words(state["rehome"])))
                state["rehome"] = []
            for j, v_k in enumerate(ladder):
                nxt = ladder[j + 1] if j + 1 < len(ladder) else p["speed"]
                # the reading falls as the speed rises: kept higher here
                low = min(SG_HIGH / 2.0, SG_LOW * nxt / v_k)
                while True:
                    tmp = warm_stroke(w % 2 == 0, v_k, "warm-up at %.0f mm/s" % v_k, slow=True)
                    w += 1
                    if fresh:
                        settle("the standstill after a warm-up stroke", hold)
                    blind = state["last_blind"]
                    if not shift_sgt(tmp, low, v_k, up_only=True):
                        if blind:
                            # 0.45.1: SGT can rise no further and the reading is
                            # still at or near zero: stop (that stroke unchecked)
                            state["unchecked"] = "warm-up at %.0f mm/s" % v_k
                            raise MechError(
                                "the load reading of %s stayed at or near zero (or too "
                                "unsteady to show a stall) on the slow strokes at %.0f mm/s, "
                                "even at the highest SGT tried (%s): %s. Run the test again "
                                "with a smaller current reduction (CURRENT_CUT)" % (
                                    " and ".join(blind), v_k,
                                    ", ".join("%s %d" % (n, sgt[n]) for n in blind),
                                    state["rehome"][-1]["read"] if state["rehome"] else ""))
                        break
                if state["rehome"]:
                    rehome("%.0f mm/s" % nxt)
            at_speed = 0
            while True:
                tmp = warm_stroke(w % 2 == 0, p["speed"], "warm-up")
                w += 1
                at_speed += 1
                if fresh:
                    settle("the standstill after a warm-up stroke", hold)
                moved = shift_sgt(tmp, SG_LOW, p["speed"])
                if at_speed >= 2 and w % 2 == 0 and not moved:
                    break
            for m in shift:
                n = m["stepper"]
                was = int(m["fields"]["sgt"])
                for pm in plan_meta["motors"]:
                    if pm["stepper"] == n:
                        pm.update(sgt_was=was, sgt_used=sgt[n])
                if sgt[n] != was:
                    note = sgt_note(n, was, sgt[n], sgt_at.get(n), p["speed"])
                    plan_meta["notes"].append(note)
                    ml._msg(gcmd, note)
            for s in range(2 * passes):
                stroke(s, s % 2 == 0, rec, "pass %d of %d, %s" % (
                    s // 2 + 1, passes, "there" if s % 2 == 0 else "back"), p["speed"])
        except BaseException as e:
            err = e
        # ---- the end of the axis: everything below runs, whatever happened
        stopped = err is not None and type(err).__name__ == "Stopped"
        stall = err if isinstance(err, _Stall) else None
        shut = isinstance(err, _Shutdown) or _is_shutdown(ml)
        unchecked = None if (stall or shut) else state["unchecked"]
        doubt = False
        if state["rehome"] and not state.get("rehome_err"):
            # (D: the result says that the homing never came)
            plan_meta.setdefault("rehome_attempts", []).append(
                {"before": None, "outcome": "not_reached"})
        if not (stall or shut or unchecked) and state["rehome"]:
            doubt = True
            # 0.45.1: ended (also by a Stop) after a slow stroke that could not
            # be checked and before X and Y were homed again: the position is
            # in doubt as after any unchecked stroke
            unchecked = ("a slow stroke at %.0f mm/s whose reading sat at or near zero, "
                         "before X and Y were homed again" % state["rehome"][-1]["speed"])
        if err is not None:
            ended = "stopped" if stopped else "failed"
            if ended == "failed":
                plan_meta["broke_off"] = "%s" % (err,)
            plan_meta["ended"] = ended
        try:
            th.wait_moves()             # (the drivers are written after the queued moves)
        except Exception as e:
            logging.exception("MotionCal: drag map: waiting for the moves failed")
            if not shut and not state["wait"]:
                state["wait"] = "after the strokes: %s" % e
        waited = None if (stall or shut) else state["wait"]
        failed = []                     # what could not be put back, in words
        back_ok = []
        if shut:
            # nothing can be written now; a restart puts every driver back
            failed = ["Klipper shut down during the drag map, so MotionCal "
                      "could not put the drivers back"] if changed else []
        else:
            # every item is tried, also after one that fails (0.44.1). Klipper
            # sends a driver write after the moves already queued, so this
            # holds also when the wait above failed (0.45.0, M2)
            for name, field, orig in reversed(changed):
                if _is_shutdown(ml):
                    shut = True
                    failed = ["Klipper shut down during the drag map, so MotionCal "
                              "could not put the drivers back"]
                    break
                try:
                    if field == CURRENT:
                        _restore_current(ml, name, objs[name], orig)
                        back_ok.append(name)
                    else:
                        _set_field(ml, name, field, orig)
                except Exception as e2:
                    logging.exception("MotionCal: restoring %s of %s failed", field, name)
                    failed.append("%s: %s was not put back to %s (%s)" % (
                        name, "the run current" if field == CURRENT else field,
                        "%.2f A" % orig["now"] if field == CURRENT else orig, e2))
        for f_ in failed:
            meta["errors"].append(
                "%s; restart Klipper (FIRMWARE_RESTART) to get the driver back to "
                "its printer.cfg values" % f_)
        ok = not failed
        res["restored"] = ok if res["restored"] in (None, True) else False
        # 0.44.1, the safety rule: after a suspected stall, a failed put-back,
        # a stroke whose readings could not be checked, a failed wait or a
        # shutdown, MotionCal moves nothing more: no short tuning move, no
        # return to the centre, no next axis.
        nudged = None if (stall or shut or unchecked) else state["nudge"]
        may_move = not (stall or shut or unchecked or failed or waited or nudged)
        back_err = None                 # 0.45.0 (M3): the way back failed
        back_lost = False               # ... after something of it was queued
        if may_move:
            # A motor that runs StealthChop anyway and stays in it has tuned
            # itself for the lower current. It gets the standstill and the
            # short move again at its own current, so that its next move does
            # not start with what it learned during the test. (A motor that
            # was switched back to SpreadCycle needs none.)
            again = [m["stepper"] for m in motors if m["stepper"] in back_ok
                     and m["source"] == "StealthChop"
                     and not any(c[0] == "en_spreadcycle" for c in m["changes"])
                     and (m.get("fields") or {}).get("tpwmthrs", 0) < TPWMTHRS_MAX]
            known = _commanded(th)      # where the toolhead stands, all moves done
            pending = [False]           # a move queued since then

            def go(xyz, v):
                down()
                ml._move(xyz, v)
                pending[0] = True

            def done_waiting():
                th.wait_moves()
                down()
                pending[0] = False
                return _commanded(th)
            step = "the standstill after the test"
            try:
                if changed:
                    th.dwell(hold if again else MODE_HOLD)
                if again:
                    known = done_waiting()
                    here = list(th.get_position())[:3]
                    near = list(here)
                    near[i] += NUDGE_MM if here[i] + NUDGE_MM <= p["hi"] else -NUDGE_MM
                    step = "the short tuning move after the test"
                    go(near, NUDGE_SPEED)
                    go(here, NUDGE_SPEED)
                    th.dwell(hold)
                    known = done_waiting()
                    plan_meta["stealth_tuned_after"] = again
                step = "the move back to the centre"
                go([center[0], center[1], z], ml.travel_speed)
                step = "the wait for the move back to the centre"
                done_waiting()
            except _Shutdown:
                pass
            except Exception as e:
                logging.exception("MotionCal: drag map: moving back failed")
                back_err = "%s failed (%s)" % (step, e)
                # a move refused with nothing queued since the last finished
                # wait leaves the position known; anything else may not
                back_lost = pending[0] or not _same(_commanded(th), known)
        if _is_shutdown(ml):
            shut = True                 # (also when it came during the way back)
            back_err = None
        unhomed = None
        lost_why = ("a possible stall in the rail drag map" if stall is not None else
                    "homing X and Y again in the rail drag map failed" if (
                        unchecked and state.get("rehome_err")) else
                    "a stroke of the rail drag map that could not be checked" if unchecked else
                    "a failed wait in the rail drag map" if waited else
                    "a failed move back in the rail drag map")
        if (stall or unchecked or waited or back_lost) and not shut:
            unhomed = _mark_unhomed(ml, lost_why)
            res["unhomed"] = plan_meta["unhomed"] = unhomed
        fault = None
        if stall is not None:
            fault = dict(stall.event, kind="stall")
        elif shut:
            fault = {"kind": "shutdown"}
        elif unchecked and state.get("rehome_err"):
            fault = {"kind": "rehome", "during": unchecked, "error": state["rehome_err"]}
        elif unchecked:
            fault = {"kind": "unchecked", "during": unchecked}
        elif waited:
            fault = {"kind": "wait", "during": waited}
        elif nudged:
            fault = {"kind": "nudge", "during": nudged, "lost": False}
        elif failed:
            fault = {"kind": "restore"}
        elif back_err:
            fault = {"kind": "return", "during": back_err, "lost": bool(back_lost)}
        if fault is not None:
            fault["failed"] = list(failed)
            fault["moved_after"] = False
            if err is not None and fault["kind"] in ("return", "wait", "restore", "nudge"):
                fault["error"] = "%s" % (err,)
            plan_meta["fault"] = fault
            res["fault"] = dict(fault, axis=axis)
        try:
            payload = json.loads(json.dumps(data))
            off = getattr(ml, "offload", None)
            if off is not None and not shut:
                off(_write, _raw_path(run_dir), payload)
            else:
                _write(_raw_path(run_dir), payload)
        except Exception:
            logging.exception("MotionCal: drag map: saving the readings failed")
            meta["errors"].append("drag map: the readings could not be saved")
        left = ("Nothing else was moved: the toolhead was left where the test "
                "stopped.")
        put = (" Not put back: %s. Restart Klipper (FIRMWARE_RESTART) to get "
               "the drivers back to their printer.cfg values before you move "
               "or print." % "; ".join(failed)) if failed and not shut else ""
        home = (" %s. Home the printer (G28) before you move or print." % (
            unhomed[0].upper() + unhomed[1:]) if unhomed else "")
        if shut:
            raise MechError(
                "Klipper shut down during the drag map of %s.%s Nothing more was "
                "moved or changed by MotionCal. A FIRMWARE_RESTART puts every "
                "driver back to its printer.cfg values; then home the printer "
                "(G28)." % (A, " Before that: %s." % str(stall).rstrip(".")
                            if stall is not None else "")) \
                from (err if not isinstance(err, _Shutdown) else None)
        if stall is not None:
            raise _Stall("%s. %s %s.%s Home the printer (G28) before you move or "
                         "print." % (str(stall).rstrip("."), left,
                                     unhomed[0].upper() + unhomed[1:], put),
                         stall.event)
        if unchecked and err is not None and state.get("rehome_err"):
            raise MechError(
                "the drag map of %s stopped: homing X and Y again failed (%s). %s %s.%s Home "
                "the printer (G28) before you move or print." % (
                    A, state["rehome_err"], left, unhomed[0].upper() + unhomed[1:], put)) from err
        if unchecked and err is not None:
            if not isinstance(err, Exception) or (doubt and stopped):
                # (a Stop stays a Stop; X and Y are marked as not homed all the
                # same and the result says why)
                raise err
            raise MechError(
                "the drag map of %s stopped during a stroke (%s: %s) before its "
                "readings were checked for a stall. %s %s.%s Home the printer "
                "(G28) before you move or print." % (
                    A, unchecked, err, left, unhomed[0].upper() + unhomed[1:], put)) from err
        if waited:
            if err is not None and not isinstance(err, Exception):
                raise err
            raise MechError(
                "the drag map of %s: waiting for the moves to finish failed (%s)%s, so "
                "what the printer did since is not known for certain. %s%s%s" % (
                    A, waited, "" if err is None or isinstance(err, _WaitFailed)
                    else "; before that: %s" % err, left, home, put)) from err
        if nudged:
            raise MechError(
                "the drag map of %s stopped: %s. %s The position is known: the move "
                "was refused before anything ran.%s" % (A, nudged, left, put)) from err
        if failed:
            raise MechError(
                "the drag map of %s %s, and not everything could be put back. %s%s"
                % (A, "was stopped" if stopped else "stopped on an error (%s)" % err
                   if err is not None else "ended", left, put)) from err
        if back_err:
            if err is not None and not isinstance(err, Exception):
                raise err
            raise MechError(
                "the drag map of %s %s, but %s. Nothing else was moved and no "
                "further axis was run.%s" % (
                    A, "was stopped" if stopped else "stopped on an error (%s)" % err
                    if err is not None else "ended", back_err,
                    home or " The position is known: the move was refused before "
                    "anything ran.")) from err
        if err is not None:
            raise err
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
