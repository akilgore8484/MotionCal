"""Extruder tests (experimental; 0.40.1, driver tune reworked in 0.40.2).

Two tests that turn the extruder motor alone, cold and WITHOUT FILAMENT,
while the toolhead stands still and its accelerometer records:

* MOTIONCAL_TEST_EXTRUDER   the motor is run across the speeds printing
  uses (from the flow range and the extruder's own config) and the shaking
  it causes at the toolhead is measured at each: overall, and at the motor's
  electrical frequency and its harmonics. The result says at which wall
  speed it is worst, what spacing a vibration at that rate leaves on a
  wall, how much the toolhead moved at every tested speed, and whether
  two different speeds excited the same frequency band (a sign of a part
  resonating). First run on a real printer on 2026-12-22 (0.40.2, a
  TMC2209 extruder driver on a toolhead board, ADXL345, LONG=1, 12 flow
  rates): worst at 222 Hz, 4 times the electrical rate, at 12.36 mm3/s,
  and again at 242 Hz, 2 times the electrical rate, at 26.98 mm3/s. That
  run is test/web/fixtures/exttest_0402_seckit.json.
* MOTIONCAL_TUNE_EXTRUDER   driver settings are compared by the same
  measurement at a few flow rates, lever by lever, each against the
  settings at test time: chopper timing, off time and blank time,
  interpolation; and, only when asked for, StealthChop against SpreadCycle
  and the run current one step (10 %) below and above the configured one.
  First run on a real printer on 2026-12-22 (0.40.1, a TMC2209 extruder
  driver on a toolhead board, ADXL345): the motor was 13 times above the
  detection floor, every setting was put back and read back from the chip.

What they can show: that the extruder motor shakes the toolhead, at which
flow rates, and what each driver setting does to that. What they cannot
show: that this is what is seen on a print. Only a print can.

What counts as measured. A toolhead accelerometer is a noisy sensor (an
ADXL345 at 3200 samples per second: about 160 mm/s2 rms per axis, 240 on
Z, from its datasheet's 0.75 / 1.1 LSB rms at 100 Hz and the square-root
growth with the data rate), and a small geared extruder motor shakes
little. A vibration line counts as seen only above SEEN times what the
recording's own noise reference reads, and everything said about a flow
rate, a frequency, a spacing or a quieter driver setting rests on lines
that were seen. When none is, both tests say "not measurable" with the
level a line would have needed, and conclude nothing.

The vibration result by wall speed (0.40.3). For every tested point the
result gives how far the toolhead moved (the seen lines' amplitudes, added)
and, where lines were not seen, the smallest movement that could have been
seen there: an accelerometer reads acceleration, and the same acceleration
is far more movement at a low frequency, so at slow speeds "nothing seen"
can still hide several micrometres. The quietest speed is therefore only
picked among speeds where the motor was seen. When lines of two different
test points stand out as peaks (PEAK_FACTOR times the movement of the same
line at the neighbouring points) at frequencies within BAND of each other,
the result says that this band was excited at two speeds, which is what a
resonating part does. Both figures are own choices; the band's true edges
lie between tested points and are not claimed.

How a driver setting is judged. The starting settings are measured twice;
the lines seen in both are the reference lines, and with none the tune
ends there. A state's score is the level of those lines plus any line it
adds. Every lever's settings are measured against the starting settings
directly, every other setting as at the start, and the starting settings
are measured again after each lever. Nothing is chained and no single
winner is looked for: 0.40.1 did both, and on the first real printer it
measured the chopper timing only at a lowered current and named the
lowest current in the quietest mode as the winner, which without filament
says nothing about whether the motor still feeds. A lever's quietest
setting that read quieter than the start by more than PICK_MARGIN standard
errors is measured CLOSING_ROUNDS more times, longer at speed, in turn
with the starting settings. Only those rounds decide: "quieter" needs
every round to agree and the mean gain to exceed T_CLEAR times its
uncertainty; anything else is "no useful difference". The headline
reports the result at the set current and never names a change of the run
current as the gain.

The run current. Until 0.40.2 nothing in MotionCal raised a motor current
above the configured value. The current lever tries one current below and
one above the run_current of printer.cfg and nothing else, and CURRENT_STEP
(10 %) is a ceiling, not a target: a driver sets its current in steps, so
the step down is the lowest current the driver can hold that is not more
than 10 % below what it holds for the configured value, the step up the
highest that is not more than 10 % above it. What the driver would hold
for a request is worked out BEFORE anything is written, with the firmware's
own current arithmetic (the current helper's _calc_current, called on a
copy that cannot reach the driver or shut Klipper down): a step that would
pass the 10 %, the rated current of the motor chosen in
[motioncal_driver extruder], or what the firmware accepts is never
written. The step up is tried on TMC2208 and TMC2209 drivers only
(UP_DRIVERS): there the limit is the plain sense-resistor arithmetic, the
same in stock Klipper and Kalico. On the TMC5160 and TMC2240 Kalico works
the current out differently (driver_CS, GLOBALSCALER) and shuts Klipper
down when a request does not fit, so nothing above the set current is
asked there. The hold current is not touched by MotionCal:
SET_TMC_CURRENT CURRENT= keeps the hold current that was asked for in the
config. The current is put back by what was asked for at the start
(Kalico keeps that; a read-back current asked for again can land one step
lower there) and the driver's current fields (IRUN, IHOLD, vsense,
GLOBALSCALER, current_range) are compared bit for bit, and written
directly if they differ. With no motor chosen the step up is tried and
its row says that the motor's rating was not checked.

How the motor is run. Klipper's force_move object moves one stepper
directly (manual_move), the way STEPPER_BUZZ does: for the length of the
move the stepper is taken off the extruder's motion queue and its
kinematics (so pressure advance plays no part, and the cold-extrusion
check, which lives in the extruder's move check, is not on that path),
then put back. Read in stock Klipper 9ef7a5b (klippy/extras/force_move.py,
kinematics/extruder.py, stepper.py) and Kalico fb4e09b on 2026-12-22: the
function is the same in both, and it is usable without enable_force_move
(that option only registers the FORCE_MOVE command). manual_move returns
when the move is queued, not when it has finished. Only the motor of
[extruder] turns: an [extruder_stepper] synced to it has its own stepper
and stays still.

MotionCal's own choices, not from a datasheet or from Klipper, are marked
"own choice".

The arithmetic, the planning and the judging are pure functions (unit
tested); the part that talks to the printer is at the end.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import glob
import logging
import math
import os

LABEL = ""                          # the key stays in results, meta and info so
                                    # that readers of older data keep working;
                                    # from 0.40.3 on it is always empty
NAME = "extruder"                   # first extruder only


# ---- own choices
FLOW_RANGE = (2.0, 35.0)            # mm3/s: slow outer walls to a fast hotend
FLOW_POINTS = 12
HOLD = 1.5                          # s at speed per direction (vibration test)
TUNE_HOLD = 1.0                     # s at speed per direction (driver tune)
HOLD_MAX = 10.0                     # s: the longest an option may ask for
LONG_FACTOR = 4.0                   # LONG=1: this much longer at speed. The noise
                                    # in a line falls with the square root of the
                                    # time, so 4x the time halves it
TUNE_LONG_FACTOR = 2.0              # LONG=1 on the driver tune
MIN_HOLD = 0.6                      # shorter than this is no clean spectrum
MIN_CYCLES = 8.                     # electrical cycles at speed, at least
ACCEL = 500.0                       # mm/s2 of filament, gentle on purpose
LAYER = 0.2                         # mm, for the wall arithmetic
LINE_FACTOR = 1.125                 # line width = this x nozzle diameter
LEAD = 0.15                         # s still before / after the two strokes
GAP = 0.30                          # s still between the two strokes
TRIM = 0.06                         # s cut from each end of a stroke at speed
GRID = 0.002                        # s between looked-up motor positions
FLOOR_TIME = 1.0                    # s of standstill recorded for the floor
ORDERS = (1, 2, 4)                  # of the electrical frequency; 4 = full steps
DETUNE = (0.81, 1.23)               # off-line orders: what noise alone reads
SEEN = 3.0                          # a line counts above this x its noise
ABOVE_FLOOR = 1.15                  # overall counts above this x the floor
NYQUIST_SHARE = 0.45                # no line above this share of the sample rate
BAND = 0.12                         # own choice: two lines count as "the same
                                    # frequency" when the higher one is at most
                                    # this share above the lower one
PEAK_FACTOR = 4.0                   # own choice: a line counts as a peak when the
                                    # toolhead moved at least this many times as
                                    # far as at the same line of the tested points
                                    # next to it on both sides
TUNE_FLOWS = (4.0, 9.0, 18.0)       # mm3/s, when no vibration test names any
CURRENT_STEP = 0.10                 # the run-current lever: at most this share
                                    # of the configured run current below it,
                                    # and above it, and nothing else (the owner,
                                    # 2026-12-22: "only a +/- 10% change in
                                    # current from the baseline. Don't want to
                                    # stray too far."). A ceiling: the driver's
                                    # nearest step INSIDE it is taken
UP_DRIVERS = ("tmc2208", "tmc2209") # a current above the set one only here
UP_ONLY = ("the step above the set current is only tried on TMC2208 and TMC2209 "
           "drivers for now: on this driver MotionCal cannot be sure of the limit")
CUR_FIELDS = ("irun", "ihold", "vsense", "globalscaler", "current_range")
CUR_GRID = 0.001                    # A: requests are whole milliamperes, so
                                    # that what is saved is what was asked
ORIGIN_FILE = "extruder_current.json"   # the run current before MotionCal
                                    # first saved a higher one
WARM_FULLSTEPS = 400                # StealthChop: steps turned before measuring
STANDSTILL = 0.25                   # s still before a driver setting changes
MIN_SCATTER = 0.05                  # in log: run-to-run spread is at least this
CLOSING_ROUNDS = 3                  # a claimed setting against the start, this often
CLOSING_HOLD = 2.0                  # ... each this much longer at speed
PICK_MARGIN = 2.0                   # "within the spread": this many standard
                                    # errors of the difference between two rows
T_CLEAR = 4.0                       # a gain counts when it is this many times
                                    # its own uncertainty in the closing rounds
SPREAD_MAX = 0xfffff                # TPWMTHRS for stealthchop_threshold: 0
STEALTH_ALWAYS = 999999             # stealthchop_threshold meaning "always"
OVERHEAD = 1.2                      # s per recording besides the strokes

CHOP = ("toff", "hstrt", "hend", "tbl")
MODE_REGS = ("en_spreadcycle", "en_pwm_mode", "tpwmthrs")
# the levers of the driver tune, in the order they are tried. Each is
# measured against the starting settings by itself. The first two are only
# tried when asked for (STAGES): neither can be judged without filament.
LEVERS = ("mode", "current", "chopper", "toff", "interpolate")
DEFAULT_STAGES = ("chopper", "toff", "interpolate")
LEVER_NAME = {"mode": "Mode, at your set current", "current": "Run current",
              "chopper": "Chopper timing", "toff": "Off time and blank time",
              "interpolate": "Interpolation"}
# which settings a lever changes (for reading runs made before 0.40.2)
LEVER_KEYS = {"mode": ("mode",), "current": ("current",),
              "chopper": ("hstrt", "hend"), "toff": ("toff", "tbl"),
              "interpolate": ("intpol",)}
# what each driver family can be tuned on here. The TMC2209 is the target;
# the others follow from the register fields Klipper's modules have.
SUPPORTED = ("tmc2209", "tmc2208", "tmc2130", "tmc5160", "tmc2240")
UNSUPPORTED = {
    "tmc2660": "the TMC2660 has no StealthChop and other chopper fields; its "
               "extruder tuning is not supported",
    "tmc5262": "Klipper's tmc5262 section is not covered by this test yet",
}


class ExtruderError(Exception):
    pass


class Unmeasurable(ExtruderError):
    """The starting settings show no line above the sensor's noise."""


# ====================================================================== arithmetic
def gear_ratio(value):
    """The gear_ratio option as one number (motor turns per turn of the
    drive gear). Takes Klipper's text ("7.5:1", "80:20, 57:11"), the parsed
    list of pairs, a number, or nothing (1)."""
    if value in (None, "", (), []):
        return 1.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        pairs = [p.split(":") for p in value.split(",") if p.strip()]
    else:
        pairs = list(value)
        if pairs and not isinstance(pairs[0], (list, tuple)):
            pairs = [pairs]
    g = 1.0
    for p in pairs:
        if len(p) != 2:
            raise ValueError("gear_ratio takes pairs such as 7.5:1")
        g *= float(p[0]) / float(p[1])
    if not g > 0.:
        raise ValueError("gear_ratio must be positive")
    return g


def step_dist(rotation_distance, gear, full_steps, microsteps):
    """mm of filament per microstep, the way Klipper computes it."""
    return float(rotation_distance) / (int(full_steps) * int(microsteps) * float(gear))


def geometry(step, microsteps, full_steps, filament_diameter):
    """Everything that follows from the extruder's config, in filament mm."""
    step, ms, fs = float(step), int(microsteps), int(full_steps)
    if not step > 0 or ms < 1 or fs < 4 or not float(filament_diameter) > 0:
        raise ExtruderError("the extruder's rotation_distance, microsteps, "
                            "full_steps_per_rotation or filament_diameter could "
                            "not be read")
    return {"step_dist": step, "microsteps": ms, "full_steps": fs,
            "rev_mm": step * ms * fs,          # filament per motor revolution
            "cycle_mm": step * ms * 4,         # filament per electrical cycle
            "cycles_per_rev": fs / 4.,
            "filament_diameter": float(filament_diameter),
            "filament_area": math.pi * (float(filament_diameter) / 2.) ** 2}


def line_area(width, height):
    """Cross-section of an extruded line the way slicers model it: a
    rectangle with rounded ends."""
    w, h = float(width), float(height)
    if not h > 0 or w < h:
        raise ExtruderError("the line width must be at least the layer height")
    return h * (w - h) + math.pi * (h / 2.) ** 2


def at_flow(flow, geo):
    """What the motor does at a flow (mm3/s)."""
    v = float(flow) / geo["filament_area"]             # filament mm/s
    return {"flow": float(flow), "speed": v, "rev_s": v / geo["rev_mm"],
            "el_hz": v / geo["cycle_mm"], "fullsteps_s": 4. * v / geo["cycle_mm"]}


def wall_speed(flow, area):
    return float(flow) / float(area)


def wall_spacing(geo, area, order=1):
    """mm of wall laid down while the motor passes 1/order of an electrical
    cycle. It does not depend on the print speed: a faster wall takes
    filament faster by the same factor."""
    return geo["cycle_mm"] * geo["filament_area"] / float(area) / float(order)


SPACING_WHAT = {1: "one electrical cycle (4 full steps)", 2: "half a cycle (2 full steps)",
                4: "one full step"}


def spacing_table(geo, area):
    return [{"order": k, "what": SPACING_WHAT[k], "mm": wall_spacing(geo, area, k)}
            for k in ORDERS]


def flow_list(lo, hi, n):
    lo, hi, n = float(lo), float(hi), int(n)
    if not 0 < lo < hi:
        raise ExtruderError("the flow range must run from a smaller to a larger "
                            "value above 0")
    if n < 2:
        raise ExtruderError("at least 2 flow rates are needed")
    r = (hi / lo) ** (1. / (n - 1))
    return [round(lo * r ** i, 2) for i in range(n)]



def stroke(v, hold, accel, max_dist, need=0.):
    """One direction at filament speed v: (distance, seconds at speed,
    seconds per ramp), or None when the extruder's max_extrude_only_distance
    leaves less at speed than MIN_HOLD or than `need`. max_dist None: no
    limit."""
    ramp = v * v / accel                    # up and down together
    dist = v * hold + ramp
    if max_dist is not None and dist > max_dist:
        hold = (max_dist - ramp) / v
        dist = max_dist
    if hold < max(MIN_HOLD, need) - 1e-9:
        return None
    return dist, hold, v / accel


def plan_points(geo, limits, flows, hold, accel):
    """The recordings of a test: one per flow, both directions. limits:
    max_velocity / max_accel / max_dist of the extruder's own config
    (max_extrude_only_*). Returns (points, skipped, notes)."""
    vmax, amax = float(limits["max_velocity"]), float(limits["max_accel"])
    dmax = limits.get("max_dist")
    if dmax is not None:
        dmax = float(dmax)
        if dmax <= 0.:
            raise ExtruderError(
                "max_extrude_only_distance is 0 in the extruder's config: that allows "
                "no extrude-only move, so MotionCal does not turn the motor")
    if accel > amax + 1e-9:
        raise ExtruderError("ACCEL may not be above the extruder's "
                            "max_extrude_only_accel (%g mm/s2)" % amax)
    points, skipped, notes = [], [], []
    cap_flow = vmax * geo["filament_area"]
    capped = False

    def point(f, mark=None):
        p = at_flow(f, geo)
        need = MIN_CYCLES / p["el_hz"]
        if need > 2. * hold:
            return "%d electrical cycles of the motor take %.1f s at this flow; with " \
                   "%.1f s at speed MotionCal goes to %.1f s at most. Give a longer HOLD " \
                   "or start at a higher flow" % (MIN_CYCLES, need, hold, 2. * hold)
        s = stroke(p["speed"], max(hold, need), accel, dmax, need)
        if s is None:
            return "max_extrude_only_distance (%g mm) leaves too little time at speed" \
                % dmax
        p.update(dist=s[0], hold=s[1], ramp_t=s[2], accel=accel,
                 seconds=2. * (s[1] + 2. * s[2]) + GAP + 2. * LEAD + OVERHEAD)
        if mark:
            p[mark] = True
        return p

    for f in flows:
        if f > cap_flow * (1 + 1e-9):
            skipped.append({"flow": f, "why": "needs %.1f mm/s of filament, above the "
                            "extruder's max_extrude_only_velocity (%g mm/s)"
                            % (f / geo["filament_area"], vmax)})
            capped = True
            continue
        p = point(f)
        if isinstance(p, str):
            skipped.append({"flow": f, "why": p})
        else:
            points.append(p)
    if capped and cap_flow >= min(flows) and (
            not points or points[-1]["flow"] < cap_flow * 0.97):
        p = point(round(cap_flow * 0.999, 2), "capped")
        if not isinstance(p, str):
            points.append(p)
            notes.append("the highest flow tested is %.1f mm3/s: the extruder's "
                         "max_extrude_only_velocity allows no more" % p["flow"])
    return points, skipped, notes


def plan_test(geo, limits, flow_min=None, flow_max=None, steps=None, hold=None,
              accel=None, long=False):
    lo = FLOW_RANGE[0] if flow_min is None else float(flow_min)
    hi = FLOW_RANGE[1] if flow_max is None else float(flow_max)
    n = FLOW_POINTS if steps is None else int(steps)
    hold = HOLD if hold is None else float(hold)
    if long:
        hold = min(hold * LONG_FACTOR, HOLD_MAX)
    accel = min(ACCEL, float(limits["max_accel"])) if accel is None else float(accel)
    points, skipped, notes = plan_points(geo, limits, flow_list(lo, hi, n), hold, accel)
    if not points:
        raise ExtruderError("no flow rate in the range can be run within the "
                            "extruder's own limits: " + "; ".join(
                                "%g mm3/s %s" % (s["flow"], s["why"]) for s in skipped))
    return {"points": points, "skipped": skipped, "notes": notes, "accel": accel,
            "hold": hold, "long": bool(long),
            "seconds": sum(p["seconds"] for p in points) + 2. * (FLOOR_TIME + 0.5)}


# ====================================================================== driver states
def gate_field(fields):
    """The register field that lets StealthChop in: en_pwm_mode (TMC2130,
    5160, 2240) or en_spreadcycle (TMC2208, 2209; inverted)."""
    if "en_pwm_mode" in fields:
        return "en_pwm_mode", 1
    if "en_spreadcycle" in fields:
        return "en_spreadcycle", 0
    return None, None


def mode_of(fields):
    """"stealth", "spread" or "mixed" from the fields Klipper holds, the way
    Klipper sets them from stealthchop_threshold (tmc.TMCStealthchopHelper):
    no option -> the gate is closed; 0 -> gate open, TPWMTHRS at its
    maximum (StealthChop only while standing); a large value -> TPWMTHRS 0
    (StealthChop at every speed)."""
    g, on = gate_field(fields)
    if g is None or int(fields.get(g, 1 - on)) != on:
        return "spread"
    t = int(fields.get("tpwmthrs", 0) or 0)
    if t >= SPREAD_MAX:
        return "spread"
    return "stealth" if t == 0 else "mixed"


def mode_fields(fields, mode):
    """Register fields for a mode, as saving it would leave them:
    stealthchop_threshold 0 (StealthChop only while standing, SpreadCycle
    while turning) or 999999 (StealthChop always)."""
    g, on = gate_field(fields)
    if g is None:
        raise ExtruderError("this driver has no StealthChop switch")
    return {g: on, "tpwmthrs": 0 if mode == "stealth" else SPREAD_MAX}


def stands_in_stealth(fields):
    """True when the driver holds the motor in StealthChop while it stands
    (the gate is open, whatever the speed threshold)."""
    g, on = gate_field(fields)
    return g is not None and int(fields.get(g, 1 - on)) == on


MODE_NAME = {"stealth": "StealthChop", "spread": "SpreadCycle",
             "mixed": "StealthChop at low speed, SpreadCycle above"}


def plain(st):
    """A state without the exact mode registers of the starting settings."""
    return {k: v for k, v in st.items() if k != "raw_mode"}


def state_key(st):
    return "%s|%.3f|%s|%s" % (st.get("mode"), float(st.get("current") or 0.),
                              "/".join(str(st.get(f)) for f in CHOP),
                              st.get("intpol"))


def state_label(st):
    parts = [MODE_NAME.get(st.get("mode"), "?")]
    if st.get("current") is not None:
        parts.append("%.2f A" % st["current"])
    parts.append("toff %s hstrt %s hend %s tbl %s" % tuple(st.get(f) for f in CHOP))
    if st.get("intpol") is not None:
        parts.append("interpolation %s" % ("on" if st["intpol"] else "off"))
    return " · ".join(parts)


def changes(base, st):
    """What a state changes against the baseline: {key: value}."""
    out = {}
    for k in ("mode", "current", "intpol") + CHOP:
        a, b = base.get(k), st.get(k)
        if k == "current":
            if a is not None and b is not None and abs(a - b) > 5e-4:
                out[k] = b
        elif a != b and b is not None:
            out[k] = b
    return out


def check_chop(c):
    """Raise ExtruderError unless toff/hstrt/hend/tbl are legal TMC values
    (the same limits the X/Y driver test uses, plus TBL 0-3)."""
    from . import cfgsave
    try:
        cfgsave.check_chopper(int(c["toff"]), int(c["hstrt"]), int(c["hend"]))
    except ValueError as e:
        raise ExtruderError(str(e))
    if not 0 <= int(c["tbl"]) <= 3:
        raise ExtruderError("tbl must be 0 to 3")


def chop_ok(dtype, c, clock):
    """(True, "") when a chopper timing may be used on this driver type:
    TOFF 1 only with the blank time its datasheet asks for, and the chopper
    frequency inside the band the datasheet gives, where MotionCal's driver
    rules (drivercalc.py) know one."""
    try:
        from . import drivercalc
        ch = drivercalc.CHOPPER.get(dtype) or {}
    except Exception:
        return True, ""
    if int(c["toff"]) == 1 and int(c["tbl"]) < int(ch.get("toff1_tbl", 0)):
        return False, "toff 1 needs tbl %d or more on this driver" % ch["toff1_tbl"]
    # 0.44.1 (audit S2 S1): the TMC2660's raw hstrt + hend limit, which
    # Klipper checks at start-up
    raw = ch.get("max_raw_sum")
    if raw is not None and "hstrt" in c and "hend" in c and \
            int(c["hstrt"]) + int(c["hend"]) > raw:
        return False, ("hstrt + hend is above %d, which Klipper refuses on "
                       "this driver" % raw)
    band = ch.get("band")
    try:
        f = drivercalc.chopper_frequency(dtype, int(c["toff"]), clock)
    except Exception:
        f = None
    mid = f[1] if isinstance(f, (tuple, list)) else f
    if band and mid and not band[0] <= mid <= band[1]:
        return False, "toff %d gives an estimated chopper frequency of %.0f kHz, " \
            "outside the %g-%g kHz its datasheet recommends" % (
                int(c["toff"]), mid / 1e3, band[0] / 1e3, band[1] / 1e3)
    return True, ""


def finite(x):
    """True for a real, finite number (not nan, not inf, not a bool)."""
    return (isinstance(x, (int, float)) and not isinstance(x, bool)
            and math.isfinite(x))


def _amps(a):
    """A current as it is written into a command: whole milliamperes when it
    is one, and otherwise every digit, so that Klipper reads back exactly
    the number that was meant."""
    a = float(a)
    short = ("%.6f" % a).rstrip("0").rstrip(".")
    return short if float(short) == a else repr(a)


def _show(a):
    """A current in a sentence: 0.85, 1.00, 0.705."""
    t = "%.3f" % float(a)
    return t[:-1] if t.endswith("0") else t


def current_steps(ref, held_of=None, up_ok=True, driver_max=None, motor_max=None,
                  motor=None, live=None, up_bound=None, up_bound_why=""):
    """The run-current lever: one current below and one above the configured
    run current, nothing else, and never more than CURRENT_STEP away from
    what the driver holds for the configured value.

    held_of(request in A) gives the current the driver would hold for a
    request (it has steps), or raises ExtruderError when the firmware would
    not take it; without it nothing is tried. The step down is the LOWEST
    holdable current that is not more than CURRENT_STEP below, the step up
    the HIGHEST that is not more than CURRENT_STEP above (and not above the
    motor's rated current, the firmware's limit, or up_bound). A direction
    with no step inside the bound is left out with the reason; so is the
    step up where up_ok is False (the driver type), and both when the
    driver does not hold what the configured current gives (live).

    Returns {"ref" (configured), "ref_held", "lo", "lo_held", "lo_pct",
    "hi", "hi_held", "hi_pct" (requests in whole mA, what the driver would
    hold, and the real percentage; None when left out), "left_out":
    [reasons], "motor", "motor_max", "driver_max"}."""
    out = {"ref": None, "ref_held": None, "lo": None, "lo_held": None,
           "lo_pct": None, "hi": None, "hi_held": None, "hi_pct": None,
           "left_out": [], "motor": motor, "motor_max": motor_max,
           "driver_max": driver_max}
    if not finite(ref) or ref <= 0.:
        out["left_out"].append("the run current could not be read, so no other "
                               "current is tried")
        return out
    ref = float(ref)
    out["ref"] = ref
    if held_of is None:
        out["left_out"].append("the run-current steps are left out: MotionCal "
                               "cannot work out what this driver would hold for "
                               "another current")
        return out
    try:
        ref_held = float(held_of(ref))
    except ExtruderError as e:
        out["left_out"].append("the run-current steps are left out: %s" % e)
        return out
    out["ref_held"] = ref_held
    if live is not None and abs(float(live) - ref_held) > 1e-4:
        out["left_out"].append(
            "the run-current steps are left out: the driver holds %.3f A now, not "
            "the %.3f A that the run_current of printer.cfg (%s A) gives; a current "
            "is in use that is not saved, and the steps are only tried from the "
            "configured one" % (float(live), ref_held, _show(ref)))
        return out
    pct = 100. * CURRENT_STEP

    def scan(direction):
        """{held: request nearest to it} for every holdable current strictly
        between the present one and the bound (bound included)."""
        bound = ref_held * (1. + direction * CURRENT_STEP)
        lo_a, hi_a = sorted((ref_held, bound))
        found = {}
        k0, k1 = int(math.floor(lo_a / CUR_GRID)), int(math.ceil(hi_a / CUR_GRID))
        for k in range(k0, k1 + 1):
            req = round(k * CUR_GRID, 3)
            if req <= 0.:
                continue
            try:
                held = float(held_of(req))
            except ExtruderError:
                continue
            if not finite(held):
                continue
            if direction > 0 and not ref_held + 1e-6 < held <= bound * (1. + 1e-9):
                continue
            if direction < 0 and not bound * (1. - 1e-9) <= held < ref_held - 1e-6:
                continue
            # one entry per driver step, under its exact current, with the
            # whole-mA request nearest to it
            key = next((h for h in found if abs(h - held) <= 1e-6), held)
            if key not in found or abs(req - key) < abs(found[key] - key):
                found[key] = req
        return found

    down = scan(-1)
    if down:
        held = min(down)
        out.update(lo=down[held], lo_held=held,
                   lo_pct=round(100. * (held / ref_held - 1.), 1))
    else:
        out["left_out"].append(
            "the step down is left out: the driver has no current step between "
            "%.3f A and %.0f %% below it (%.3f A)"
            % (ref_held, pct, ref_held * (1. - CURRENT_STEP)))
    if not up_ok:
        out["left_out"].append(UP_ONLY)
        return out
    up = scan(+1)
    if not up:
        top = ref_held * (1. + CURRENT_STEP)
        if driver_max is not None and float(driver_max) < top:
            out["left_out"].append(
                "the step up is left out: Klipper sets no more than %.2f A on this "
                "driver, and the driver has no current step between %.3f A and that"
                % (driver_max, ref_held))
        else:
            out["left_out"].append(
                "the step up is left out: the driver has no current step between "
                "%.3f A and %.0f %% above it (%.3f A)" % (ref_held, pct, top))
        return out
    ok = dict(up)
    why = None
    if driver_max is not None:
        ok = {h: r for h, r in ok.items() if r <= float(driver_max) + 1e-9
              and h <= float(driver_max) + 1e-9}
        if not ok:
            why = ("the step up (%.2f A) is left out: Klipper sets no more than "
                   "%.2f A on this driver" % (min(up), driver_max))
    if ok and motor_max is not None:
        ok2 = {h: r for h, r in ok.items() if h <= float(motor_max) + 1e-9}
        if not ok2:
            why = ("the step up is left out: the next current the driver can hold, "
                   "%.2f A, is above the rated current of the motor%s (%.2f A)"
                   % (min(ok), " " + motor if motor else "", motor_max))
        ok = ok2
    if ok and up_bound is not None:
        ok2 = {h: r for h, r in ok.items() if h <= float(up_bound) + 1e-9}
        if not ok2:
            why = "the step up is left out: %s" % up_bound_why
        ok = ok2
    if not ok:
        out["left_out"].append(why)
        return out
    held = max(ok)
    out.update(hi=ok[held], hi_held=held,
               hi_pct=round(100. * (held / ref_held - 1.), 1))
    return out


def steps_text(cp):
    """"0.63 A (-9.5 %) and 0.76 A (+9.5 %)" for a current_steps() record."""
    parts = []
    for k in ("lo", "hi"):
        if cp.get(k) is not None:
            parts.append("%.2f A (%+.1f %%)" % (cp[k + "_held"], cp[k + "_pct"]))
    return " and ".join(parts)


def stage_mode(base, can_stealth):
    """The mode lever: the other mode (both, from a speed threshold), every
    other setting and the run current as they are."""
    if not can_stealth:
        return []
    return [dict(plain(base), mode=m) for m in ("spread", "stealth")
            if m != base["mode"]]


def stage_current(base, steps):
    """The run-current lever: the same settings (and the exact mode
    registers) at the step below and the step above the configured current.
    A state carries the request ("current", whole mA), what the driver will
    hold for it ("cur_held") and the real percentage ("cur_pct")."""
    out = []
    if not base.get("current") or not steps:
        return out
    for k in ("lo", "hi"):
        amps, held = steps.get(k), steps.get(k + "_held")
        if amps and held and abs(held - base["current"]) > 5e-4:
            st = dict(base, current=round(float(amps), 3),
                      cur_held=float(held), cur_pct=steps.get(k + "_pct"))
            st.pop("cur_req", None)
            st.pop("cur_raw", None)
            out.append(st)
    return out


def stage_chopper(lead, quick=False):
    """The chopper-timing lever: hysteresis start and end around the
    starting settings, toff and tbl as they are (the X/Y driver test's grid)."""
    out = []
    for hstrt in (0, 2, 4, 6):
        for hend in ((2,) if quick else (1, 3, 5)):
            st = dict(lead, hstrt=hstrt, hend=hend)
            if state_key(st) != state_key(lead) and (hstrt + 1) + (hend - 3) <= 16:
                out.append(st)
    return out


def stage_toff(lead, dtype, clock, toff_ok=True):
    """The off-time lever: the off time and the blank time around the
    starting settings. toff_ok False: Klipper switches this driver with
    toff, so toff cannot be tried."""
    out, why = [], []
    try:
        from . import drivercalc
        rec = (drivercalc.CHOPPER.get(dtype) or {}).get("tbl_rec") or ()
    except Exception:
        rec = ()
    tries = ([dict(lead, toff=t) for t in (3, 4, 5) if t != lead["toff"]]
             if toff_ok else [])
    tries += [dict(lead, tbl=t) for t in rec if t != lead["tbl"]]
    for st in tries:
        ok, w = chop_ok(dtype, st, clock)
        if ok:
            out.append(st)
        else:
            why.append("toff %d tbl %d left out: %s" % (st["toff"], st["tbl"], w))
    return out[:4], why


def stage_interpolate(lead):
    if lead.get("intpol") is None:
        return []
    return [dict(lead, intpol=0 if lead["intpol"] else 1)]


def parse_candidates(text, tbl):
    """CANDIDATES=toff:hstrt:hend[:tbl]/...  ->  [{toff, hstrt, hend, tbl}].
    tbl: the driver's present blank time, for entries that give none.
    0.44.0: "/" between the settings (Klipper cuts a command line at ";",
    so the ";" of 0.43.1 never got here); ";" or an empty entry is refused."""
    out = []
    raw = str(text).strip()
    usage = ("CANDIDATES takes toff:hstrt:hend or toff:hstrt:hend:tbl, "
             "separated by /, such as CANDIDATES=3:5:2/4:3:1:2")
    if ";" in raw:
        raise ExtruderError("CANDIDATES: use / between the settings, not ; "
                            "(Klipper cuts a command at ;). " + usage)
    for part in raw.split("/"):
        if not part.strip():
            raise ExtruderError("CANDIDATES=%s has an empty entry. %s" % (raw, usage))
        try:
            v = [int(x.strip()) for x in part.split(":")]
        except ValueError:
            v = []
        if len(v) not in (3, 4):
            raise ExtruderError("CANDIDATES=%s: %r is not toff:hstrt:hend[:tbl]. %s"
                                % (raw, part.strip(), usage))
        c = {"toff": v[0], "hstrt": v[1], "hend": v[2], "tbl": v[3] if len(v) == 4 else tbl}
        check_chop(c)
        out.append(c)
    if not out:
        raise ExtruderError("CANDIDATES is empty")
    return out


NOT_SPREAD = ("chopper timing and off time were not tried: they act in SpreadCycle, "
              "and with the settings at test time the driver %s")


def sets_planned(base, can_stealth, stages, quick, has_intpol=True, user=0,
                 currents=2):
    """(ordinary sets, closing sets) of recordings a tune makes at most, for
    the time estimate: the starting settings twice, every lever's settings
    followed by the starting settings again, and the closing rounds when
    every lever claims a gain (each claimed setting and the starting
    settings, CLOSING_ROUNDS times)."""
    n, levers = 2, 0

    def lever(k):
        return (k + 1, 1) if k else (0, 0)
    counts = []
    if "mode" in stages:
        counts.append(len(stage_mode(base, can_stealth)))
    if "current" in stages and base.get("current"):
        counts.append(int(currents))
    if base.get("mode") == "spread":
        if user:
            counts.append(int(user))
        else:
            if "chopper" in stages:
                counts.append(len(stage_chopper(base, quick)))
            if "toff" in stages and not quick:
                counts.append(4)
    if "interpolate" in stages and has_intpol:
        counts.append(1)
    for k in counts:
        a, b = lever(k)
        n, levers = n + a, levers + b
    return n, (levers + 1) * CLOSING_ROUNDS if levers else 0


def tune_seconds(sets, points, closing_points=None):
    """Seconds for (ordinary sets, closing sets) of recordings."""
    n, nc = sets if isinstance(sets, (tuple, list)) else (sets, 0)
    per = sum(p["seconds"] for p in points) + 2. * STANDSTILL + 0.3
    perc = sum(p["seconds"] for p in (closing_points or points)) + 2. * STANDSTILL + 0.3
    return n * per + nc * perc + 2. * (FLOOR_TIME + 0.5) + 10.


def _mean(v):
    return sum(v) / float(len(v))


def scatter_of(logs):
    """Run-to-run spread from repeats of one state (log units)."""
    if len(logs) < 2:
        return None
    m = _mean(logs)
    return math.sqrt(sum((x - m) ** 2 for x in logs) / (len(logs) - 1))


def claims(cand_logs, base_logs, sigma):
    """True when a setting read quieter than the starting settings by more
    than PICK_MARGIN standard errors of that difference: enough to measure
    it again in the closing rounds, never enough for a verdict."""
    if not cand_logs or not base_logs:
        return False
    se = sigma * math.sqrt(1. / len(cand_logs) + 1. / len(base_logs))
    return _mean(cand_logs) - _mean(base_logs) < -PICK_MARGIN * se


def tune_sequence(base, plan, begin, meas):
    """The order of a driver tune, apart from how a state is measured (so
    the same code runs on the printer and in a replay with made-up scores).

    Every lever is measured against the starting settings directly: its
    settings one after another, every other setting as at the start, then
    the starting settings again. Nothing is chained: no lever is tried on
    top of another lever's result (0.40.1 did that, and on the first real
    printer measured the chopper timing only at a lowered current).

    plan: stages, quick, can_stealth, toff_ok, dtype, clock, user (chopper
    candidates or None), currents (current_steps()).
    begin() -> the first two readings of the starting settings (raises
    Unmeasurable). meas(state, stage, role) -> a log score, or None when
    the state was left out; stage is the lever's name, "baseline" or
    "closing"; role is None, or in the closing rounds the lever's name or
    "base".

    Returns {"levers": [{"lever", "cands": [keys], "claimed": key or None}],
    "notes", "closing": {"base": [...], <lever>: [...]}}. A lever's quietest
    setting is "claimed" when it read quieter than the starting settings by
    more than the spread; each claimed setting is then measured
    CLOSING_ROUNDS more times, longer at speed, in turn with the starting
    settings, and only those rounds decide what is said about it."""
    bk = state_key(base)
    scores = {bk: list(begin())}
    states = {bk: base}
    notes, levers = [], []
    stages, quick = plan["stages"], bool(plan.get("quick"))

    def take(st, stage):
        s = meas(st, stage, None)
        if s is None:
            return None
        k = state_key(st)
        scores.setdefault(k, []).append(s)
        states.setdefault(k, st)
        return k

    def sigma():
        sc = scatter_of(scores[bk])
        return max(sc if sc is not None else 0.18, MIN_SCATTER)

    def run_lever(name, cands):
        keys = []
        for st in cands:
            k = take(st, name)
            if k and k != bk and k not in keys:
                keys.append(k)
        if keys:
            take(base, "baseline")
        levers.append({"lever": name, "cands": keys, "claimed": None})

    if "mode" in stages:
        c = stage_mode(base, plan["can_stealth"])
        if c:
            run_lever("mode", c)
    if "current" in stages:
        c = stage_current(base, plan.get("currents") or {})
        if c:
            run_lever("current", c)
    user = plan.get("user")
    if "chopper" in stages or "toff" in stages or user:
        if base["mode"] != "spread":
            # hysteresis and the off time act in SpreadCycle, and every lever
            # is compared with the starting settings as they are
            notes.append(NOT_SPREAD % (
                "runs in StealthChop" if base["mode"] == "stealth" else
                "switches between StealthChop and SpreadCycle by speed"))
        elif user:
            keep = []
            for c in user:
                st = dict(base, **c)
                ok, w = chop_ok(plan["dtype"], st, plan["clock"])
                if not plan["toff_ok"] and st["toff"] != base["toff"]:
                    ok, w = False, "toff cannot be tried on this driver"
                if ok:
                    keep.append(st)
                else:
                    notes.append("toff %d hstrt %d hend %d tbl %d left out: %s" % (
                        st["toff"], st["hstrt"], st["hend"], st["tbl"], w))
            run_lever("chopper", keep)
        else:
            if "chopper" in stages:
                run_lever("chopper", stage_chopper(base, quick))
            if "toff" in stages and not quick:
                cs, w = stage_toff(base, plan["dtype"], plan["clock"], plan["toff_ok"])
                notes.extend(w)
                if cs:
                    run_lever("toff", cs)
    if "interpolate" in stages:
        c = stage_interpolate(base)
        if c:
            run_lever("interpolate", c)
    out = {"levers": levers, "notes": notes, "closing": {"base": []}}
    order = []
    for lv in levers:
        ks = [k for k in lv["cands"] if scores.get(k)]
        if not ks:
            continue
        lo = min(ks, key=lambda k: _mean(scores[k]))
        if claims(scores[lo], scores[bk], sigma()):
            lv["claimed"] = lo
            out["closing"][lv["lever"]] = []
            order.append((lv["lever"], states[lo]))
    if order:
        order.append(("base", base))
        for r in range(CLOSING_ROUNDS):
            k = r % len(order)
            for name, st in order[k:] + order[:k]:
                s = meas(st, "closing", name)
                if s is not None:
                    out["closing"][name].append(s)
    return out


def pooled_scatter(groups):
    """Run-to-run spread pooled over groups of repeats (log units), never
    taken below MIN_SCATTER."""
    groups = [g for g in groups if len(g) >= 2]
    df = sum(len(g) - 1 for g in groups)
    ss = sum(sum((x - _mean(g)) ** 2 for x in g) for g in groups)
    return max(math.sqrt(ss / df) if df else 0.18, MIN_SCATTER)


def confirms(cand, base, sigma):
    """True when, in the closing rounds, a setting was quieter than the
    starting settings in every round and by more than T_CLEAR times the
    uncertainty of that difference. Fewer than CLOSING_ROUNDS rounds of
    either never confirm."""
    n = min(len(cand), len(base))
    if n < CLOSING_ROUNDS:
        return False
    t = (_mean(cand) - _mean(base)) / (sigma * math.sqrt(1. / len(cand) + 1. / len(base)))
    return t < -T_CLEAR and all(cand[i] < base[i] for i in range(n))


def judge_row(logs, ref_logs, sigma, closing=None, closing_base=None):
    """What one setting did against the settings it is compared with, for
    one sensor. logs / ref_logs: the readings while searching (log units).
    closing / closing_base: the closing rounds, when it had them.

    Returns {"status", "d", "gain_pct", "confirmed", "rounds", "why"}.
    status: "quieter" only when the closing rounds confirm it (the gain is
    then taken from those rounds alone: they were measured after the setting
    was picked, so the picking cannot flatter them); "louder" when it read
    louder by more than PICK_MARGIN standard errors; "unconfirmed" when it
    read quieter by more than that but had no closing rounds (only a
    lever's quietest setting gets them): a reading, not a result; otherwise
    "same": no useful difference. gain_pct is positive for quieter."""
    out = {"status": "same", "d": None, "gain_pct": None, "confirmed": False,
           "rounds": len(logs or []) + len(closing or []), "why": ""}
    c, cb = list(closing or []), list(closing_base or [])
    if c and cb:
        d = _mean(c) - _mean(cb)
        out.update(d=d, gain_pct=100. * (1. - math.exp(d)))
        if confirms(c, cb, sigma):
            out.update(status="quieter", confirmed=True)
        elif min(len(c), len(cb)) < CLOSING_ROUNDS:
            out["why"] = "the closing rounds were not completed"
        else:
            out["why"] = ("it read quieter at first, but the closing rounds did not "
                          "show a gain beyond the run-to-run spread")
        return out
    if not logs or not ref_logs:
        return out
    d = _mean(logs) - _mean(ref_logs)
    se = sigma * math.sqrt(1. / len(logs) + 1. / len(ref_logs))
    out.update(d=d, gain_pct=100. * (1. - math.exp(d)))
    if d > PICK_MARGIN * se:
        out["status"] = "louder"
    elif d < -PICK_MARGIN * se:
        out.update(status="unconfirmed",
                   why="read quieter, but it was not measured in closing rounds")
    return out


# ====================================================================== analysis
def cruise_windows(pt, pos, ramp_t, trim=TRIM):
    """The stretches at constant speed in one recording, from the motor's
    own step positions (pos, in microsteps, looked up at times pt): out and
    back. Returns [(t0, t1, direction)]."""
    import numpy as np
    p = np.asarray(pos, dtype=float) - float(pos[0])
    if len(p) < 20:
        return []
    k = int(np.argmax(np.abs(p)))
    ext = p[k]
    if abs(ext) < 8.:
        return []
    sign = 1 if ext > 0 else -1
    q = p * sign
    top = q[k] - 0.5
    reach = int(np.argmax(q >= top))                    # first sample at the far end
    low = np.nonzero(q[:reach + 1] <= 0.5)[0]
    start = int(low[-1]) if len(low) else 0
    leave = int(len(q) - 1 - np.argmax(q[::-1] >= top))  # last sample at the far end
    end = q[-1] + 0.5
    back = np.nonzero(q[leave:] <= end)[0]
    back = leave + int(back[0]) if len(back) else len(q) - 1
    out = []
    for a, b, d in ((start, reach, sign), (leave, back, -sign)):
        t0, t1 = pt[a] + ramp_t + trim, pt[b] - ramp_t - trim
        if t1 - t0 >= 0.25:
            out.append((float(t0), float(t1), d))
    return out


def _lockin(x, theta, w, order):
    import numpy as np
    return 2. * abs(np.sum(w * x * np.exp(-1j * order * theta))) / np.sum(w)


def measure(arrays, info):
    """One recording -> levels. arrays: t, xyz (mm/s2), pt, pos. Returns
    {"rms", "lines": {order: {"hz", "amp", "noise", "seen", "um"}}, "locked",
    "detect", "sample_hz", "seconds", "steps_s"} or {"error"}.

    A line is the vibration at 1, 2 or 4 times the motor's electrical
    frequency, taken with the motor's own step positions as the reference.
    Its noise is what the same sum reads a little off that frequency
    (DETUNE): what the sensor's own noise and anything not in time with the
    motor put there. A line counts as seen above SEEN times that. A line
    above NYQUIST_SHARE of the sensor's sample rate is left out ("out"): up
    there the sensor would show some other vibration in its place."""
    import numpy as np
    t, xyz = np.asarray(arrays["t"], float), np.asarray(arrays["xyz"], float)
    pt, pos = np.asarray(arrays["pt"], float), np.asarray(arrays["pos"], float)
    wins = cruise_windows(pt, pos, float(info.get("ramp_t") or 0.))
    if not wins:
        return {"error": "the motor's step positions show no stroke at speed"}
    if len(t) < 64 or not t[-1] > t[0]:
        return {"error": "too few samples"}
    rate = (len(t) - 1) / float(t[-1] - t[0])
    phases = float(info["phases"])
    acc = {"rms2": [], "sps": [], "sec": 0.}
    lines = {k: {"a2": [], "n2": []} for k in ORDERS}
    for t0, t1, d in wins:
        sel = (t >= t0) & (t <= t1)
        g = (pt >= t0) & (pt <= t1)
        if sel.sum() < 64 or g.sum() < 8:
            continue
        slope, icpt = np.polyfit(pt[g] - t0, pos[g], 1)
        tt = t[sel] - t0
        theta = 2. * math.pi * (icpt + slope * tt) / phases
        x = xyz[sel] - xyz[sel].mean(axis=0)
        w = np.hanning(len(tt))
        acc["rms2"].append(float(np.sum(np.var(x, axis=0))))
        acc["sps"].append(abs(float(slope)))
        acc["sec"] += float(t1 - t0)
        for k in ORDERS:
            lines[k]["a2"].append(sum(_lockin(x[:, a], theta, w, k) ** 2
                                      for a in range(x.shape[1])))
            lines[k]["n2"].append(max(sum(_lockin(x[:, a], theta, w, k * dt) ** 2
                                          for a in range(x.shape[1]))
                                      for dt in DETUNE))
    if not acc["rms2"]:
        return {"error": "too few samples at speed"}
    sps = float(np.mean(acc["sps"]))
    el = sps / phases
    cycles = el * acc["sec"] / len(acc["rms2"])
    out = {"rms": math.sqrt(float(np.mean(acc["rms2"]))), "seconds": acc["sec"],
           "steps_s": sps, "el_hz": el, "sample_hz": rate, "lines": {}}
    tot, noises = 0., []
    for k in ORDERS:
        hz = k * el
        if hz > NYQUIST_SHARE * rate:
            out["lines"][str(k)] = {"hz": hz, "out": True, "amp": None, "noise": None,
                                    "seen": False, "um": None}
            continue
        a = math.sqrt(float(np.mean(lines[k]["a2"])))
        n = math.sqrt(float(np.mean(lines[k]["n2"])))
        # with too few cycles in the window the line and its noise reference
        # cannot be told apart: such a line is never called seen
        ok = k * cycles >= 0.75 * MIN_CYCLES
        out["lines"][str(k)] = {
            "hz": hz, "amp": a, "noise": n, "seen": bool(ok and a > SEEN * n),
            "um": (a / (2. * math.pi * hz) ** 2 * 1000.) if hz > 0 else None}
        noises.append(n)
        tot += a * a
    out["locked"] = math.sqrt(tot)
    out["detect"] = SEEN * sorted(noises)[len(noises) // 2] if noises else None
    want = info.get("steps_s")
    if want and abs(sps - want) > 0.03 * want:
        out["speed_off"] = True
    return out


def floor_level(arrays):
    """Overall vibration with the motor on but standing still."""
    import numpy as np
    x = np.asarray(arrays["xyz"], float)
    if len(x) < 64:
        return None
    x = x - x.mean(axis=0)
    return math.sqrt(float(np.sum(np.var(x, axis=0))))


def seen_lines(levels):
    """{(point index, order)} of the lines seen in a set of recordings."""
    return set((int(m["index"]), int(k)) for m in levels if m and "error" not in m
               for k, ln in m["lines"].items() if ln.get("seen"))


def line_score(levels, ref):
    """One number for a set of recordings of one driver state: the log of
    the combined level of the reference lines (those seen with the starting
    settings) and of any other line seen now. Lines that are only noise
    stay out of it, so noise is not what gets ranked. None when a recording
    that holds a reference line is missing."""
    by = {int(m["index"]): m for m in levels if m and "error" not in m}
    if any(i not in by for i, _ in ref):
        return None
    tot = 0.
    for i, m in by.items():
        for k, ln in m["lines"].items():
            if not ln.get("out") and ((i, int(k)) in ref or ln["seen"]):
                tot += float(ln["amp"]) ** 2
    return 0.5 * math.log(tot) if tot > 0. else None


def _median(v):
    v = sorted(x for x in v if x is not None)
    return v[len(v) // 2] if v else None


def _load(path):
    from . import runs
    return runs.load_npz(path)


def _raw(run_dir, pattern):
    from . import runs
    return sorted(glob.glob(os.path.join(run_dir, runs.RAW, pattern)))


CAUTION_CURRENT = ("A lower run current also means less pushing force. This test "
                   "runs without filament, so it cannot tell whether the motor still "
                   "feeds reliably at that current: check with a print, and go back "
                   "if the extruder clicks or under-extrudes.")
CAUTION_CURRENT_UP = ("A higher run current means more heat in the motor and in the "
                      "driver. This test runs for seconds, so it cannot tell how warm "
                      "the motor gets in a long print: feel the motor after printing "
                      "for a while. Klipper's documentation says a stepper motor may "
                      "feel warm, but should not become so hot that it is painful to "
                      "touch.")
CAUTION_MOTOR_UNKNOWN = ("MotionCal does not know this extruder's motor (none is "
                         "chosen for the extruder on the Drivers tab), so it could not "
                         "check this current against the motor's rated current: look "
                         "that up before using a higher current.")
CAUTION_STEALTH = ("StealthChop regulates the motor current more slowly than "
                   "SpreadCycle. This test only measures vibration with no filament; "
                   "it cannot tell whether StealthChop keeps up with the quick speed "
                   "changes of retraction and pressure advance while printing.")
# shown where a row switches the extruder to StealthChop. Source: Klipper's
# documentation, docs/TMC_Drivers.md, 'Setting "spreadCycle" vs "stealthChop"
# Mode' ("In general, spreadCycle mode provides greater torque and greater
# positional accuracy than stealthChop mode") and its FAQ "Can I use
# stealthChop mode on an extruder with pressure advance?" ("It may or may not
# be an adequate mode for your particular printer"); read 2026-12-22.
NOTE_STEALTH_KLIPPER = ("Klipper's documentation says SpreadCycle generally gives more "
                        "torque and better positional accuracy than StealthChop, and "
                        "that StealthChop may or may not be adequate for an extruder. "
                        "If the extruder clicks or under-extrudes, switch back to "
                        "SpreadCycle.")
SPREAD_SAVED = ("Saved as stealthchop_threshold: 0, which is what was measured: the "
                "driver uses SpreadCycle while the motor turns and StealthChop only "
                "while it stands still. SpreadCycle while standing too needs the "
                "stealthchop_threshold line removed from the config by hand.")


def cautions(ch, base=None, motor_known=True):
    """What a result row cannot promise, from what it changes. base: what
    the current is held against, {"current": A}: the starting settings of a
    tune (which only tries currents from the configured one), and for
    Use... what the driver holds for the run_current of printer.cfg. A
    current above it gets the heat caution, one below it the force caution,
    the same current none."""
    out = []
    cur = ch.get("current")
    if cur is not None:
        was = (base or {}).get("current")
        if was is None or cur < was - 5e-4:
            out.append(CAUTION_CURRENT)
        elif cur > was + 5e-4:
            out.append(CAUTION_CURRENT_UP)
            if not motor_known:
                out.append(CAUTION_MOTOR_UNKNOWN)
    if ch.get("mode") == "stealth":
        out.append(CAUTION_STEALTH)
    if ch.get("mode") == "spread":
        out.append(SPREAD_SAVED)
    return out


NOTE_PROOF = ("This shows how much the extruder motor shakes the toolhead with no "
              "filament in it. It cannot prove that this shaking is what you see on "
              "a print; only a print before and after a change can.")
NOT_MEASURABLE = ("the motor's shaking is not measurable with this sensor; nothing "
                  "can be compared")


# ---- the vibration result by wall speed (0.40.3)
# Everything here is worked out from the stored points of a result (their
# lines: hz, amp, noise, seen, um), so it needs no recording.
RATE_NAME = {4: "full-step rate", 2: "rate of two full steps",
             1: "electrical rate (four full steps)"}


def _um_of(level, hz):
    """How far the toolhead moves (um, amplitude) when it vibrates with
    `level` mm/s2 at `hz`: a sine of amplitude x has the acceleration
    x * (2 pi f)^2."""
    return float(level) / (2. * math.pi * float(hz)) ** 2 * 1000.


def _measured(ln):
    """A line that was measured: not left out above the sensor's range, and
    with a level, a noise reference and a frequency."""
    return (bool(ln) and not ln.get("out") and finite(ln.get("amp"))
            and finite(ln.get("noise")) and finite(ln.get("hz")) and ln["hz"] > 0.)


def _text_um(x):
    return ("%.0f" if x >= 99.5 else "%.2g" if x >= 0.001 else "%.4f") % x


def _text_flow(f):
    return ("%.0f" if f >= 9.95 else "%.1f") % f


def _text_line(line):
    """'0.45 x 0.2 mm', or '' when the line's size is not in the result."""
    w, h = (line or {}).get("width"), (line or {}).get("height")
    return "%g x %g mm" % (w, h) if finite(w) and finite(h) else ""


def speed_rows(points, area=None):
    """by_speed: one row per tested point, in the order tested.

    um        the amplitudes of the lines that were SEEN at that point, added
              up (the most the toolhead moves when their peaks fall together);
              None when no line was seen.
    floor_um  the smallest movement in time with the motor that this point
              could have shown. Every line needs SEEN (3) times its own
              noise reference to count as seen; that level, turned into a
              movement at the line's frequency, is what the line could hide.
              floor_um is the largest such figure among the lines that were
              measured and NOT seen (when all were seen: among all measured
              lines). In practice it comes from the lowest-frequency line
              that was not seen, because the same acceleration is far more
              movement at a low frequency. None when the point has no
              measured line (the recording failed).
    worst_order / hz / level
              the seen line that MOVES the toolhead furthest at this point
              (the largest um, so the largest single part of the row's um),
              or None: its multiple, its frequency, and its own level in
              mm/s2. The row is about movement, so its line is chosen by
              movement. That is not always the line with the highest level
              in mm/s2 (the rule of the "worst" list, which the verdict
              uses): a line at twice the frequency needs four times the
              level for the same movement."""
    rows = []
    for p in points:
        ws = p.get("wall_speed")
        if ws is None and area:
            ws = wall_speed(p["flow"], area)
        row = {"flow": p["flow"], "wall_speed": ws, "rev_s": p.get("rev_s"),
               "um": None, "floor_um": None, "seen": False, "worst_order": None,
               "hz": None, "level": None}
        if "error" in p:
            row["error"] = p["error"]
            rows.append(row)
            continue
        ms = [(int(k), ln) for k, ln in (p.get("lines") or {}).items() if _measured(ln)]
        seen = [(k, ln) for k, ln in ms if ln.get("seen")]
        hidden = [ln for k, ln in ms if not ln.get("seen")] or [ln for k, ln in ms]
        if hidden:
            row["floor_um"] = max(_um_of(SEEN * ln["noise"], ln["hz"]) for ln in hidden)
        if seen:
            k, ln = max(seen, key=lambda kl: _um_of(kl[1]["amp"], kl[1]["hz"]))
            row.update(seen=True, worst_order=k, hz=ln["hz"], level=ln["amp"],
                       um=sum(_um_of(l["amp"], l["hz"]) for _, l in seen))
        rows.append(row)
    return rows


def quietest_row(rows):
    """The row with the least movement among the rows where a line was seen,
    or None. Rows where nothing was seen cannot be it: there the sensor only
    says "below floor_um", which at slow speeds is a large figure. With
    fewer than two such rows there is nothing to compare, so None.

    The row is handed out with two ready sentences: "text" (the speed and
    the movement) and "note", which is None or up to two sentences:
    * what the quietest row's own figure leaves open, when its floor_um is
      above its um. Its um holds only the lines that were seen; floor_um
      above um can only come from a line that was measured and not seen
      (when every line was seen, floor_um is below um), and such a line
      could have moved the toolhead up to floor_um without showing;
    * what the sensor could not have shown at the speeds where nothing was
      seen (left out when there is no such speed)."""
    seen = [r for r in rows if r.get("seen") and r.get("um") is not None]
    if len(seen) < 2:
        return None
    q = dict(min(seen, key=lambda r: r["um"]))
    q["text"] = ("Least movement among the speeds where the motor was seen: about %s "
                 "um at a wall speed of about %.0f mm/s (%s mm3/s)."
                 % (_text_um(q["um"]), q["wall_speed"], _text_flow(q["flow"])))
    said = []
    if q.get("floor_um") is not None and q["floor_um"] > q["um"]:
        said.append("That figure holds only the lines that were seen: at that speed a "
                    "line that was not seen could add up to about %s um."
                    % _text_um(q["floor_um"]))
    blind = [r["floor_um"] for r in rows
             if not r.get("seen") and r.get("floor_um") is not None]
    if blind:
        lo, hi = _text_um(min(blind)), _text_um(max(blind))
        said.append("At the speeds where nothing was seen the sensor could not have "
                    "shown a movement smaller than about %s um, so those are not "
                    "known to be quieter." % (lo if lo == hi else "%s to %s" % (lo, hi)))
    q["note"] = " ".join(said) or None
    return q


def _peaks(points):
    """The seen lines that stand out as peaks: [{"pos", "order", "flow",
    "wall_speed", "hz", "level", "um"}].

    A seen line of order k at a tested point is a peak when
    * no line of the same order within BAND of its frequency moved the
      toolhead further (it is the top of its own neighbourhood), and
    * on each side, at the nearest tested point whose line of that order
      lies more than BAND away in frequency, the toolhead moved at most
      1 / PEAK_FACTOR as far. Where one side has no such point (the end of
      the tested range, or lines left out above the sensor's range) only the
      other side is used; with neither, the line is no peak.
    With the test's usual spacing (neighbouring flow rates about 30 % apart)
    that is: at least PEAK_FACTOR times the same-order line at both
    neighbouring points.

    Movement (um), not the level in mm/s2, is compared: the same movement
    reads (f2/f1)^2 times the acceleration at a higher frequency, so levels
    of neighbouring points, which differ in frequency, are not like for
    like. Both thresholds are MotionCal's own choice."""
    per = {}
    for pos, p in enumerate(points):
        if "error" in p:
            continue
        for k, ln in (p.get("lines") or {}).items():
            if _measured(ln):
                per.setdefault(int(k), []).append(
                    {"pos": pos, "order": int(k), "flow": p["flow"],
                     "wall_speed": p.get("wall_speed"), "hz": ln["hz"],
                     "level": ln["amp"], "um": _um_of(ln["amp"], ln["hz"]),
                     "seen": bool(ln.get("seen"))})
    out = []
    for k, ls in per.items():
        for i, a in enumerate(ls):
            if not a["seen"]:
                continue
            near = [b for b in ls if b is not a
                    and max(a["hz"], b["hz"]) <= (1. + BAND) * min(a["hz"], b["hz"])]
            if any(b["um"] > a["um"] for b in near):
                continue
            below = [b for b in ls[:i] if b["hz"] * (1. + BAND) < a["hz"]]
            above = [b for b in ls[i + 1:] if b["hz"] > a["hz"] * (1. + BAND)]
            sides = ([below[-1]] if below else []) + ([above[0]] if above else [])
            if sides and all(a["um"] >= PEAK_FACTOR * b["um"] for b in sides):
                out.append({x: a[x] for x in ("pos", "order", "flow", "wall_speed",
                                              "hz", "level", "um")})
    return sorted(out, key=lambda h: h["hz"])


def resonance_of(points, geo, line):
    """None, or the frequency band that two or more different test points
    excited: peaks (see _peaks) from different points whose frequencies lie
    within BAND of each other. Different points can only meet in frequency
    through different multiples of the motor's electrical rate, so the same
    band answered at different motor speeds: that is what a resonating part
    does, and what the motor alone does not. When several such groups
    exist, the one with the most movement is given.

    wall_speeds: for each multiple, the wall speeds at which its rate is
    between the lowest and the highest frequency of the hits (arithmetic
    from the extruder's config and the line). The band's true edges are not
    measured: they lie between tested points."""
    peaks = _peaks(points)
    best = None
    for i, a in enumerate(peaks):
        grp = [b for b in peaks[i:] if b["hz"] <= (1. + BAND) * a["hz"]]
        if len(set(b["pos"] for b in grp)) < 2:
            continue
        if best is None or sum(b["um"] for b in grp) > sum(b["um"] for b in best):
            best = grp
    if not best:
        return None
    area = float(line["area"])
    lo, hi = best[0]["hz"], best[-1]["hz"]
    flows = [p["flow"] for p in points if "error" not in p]
    per_hz = geo["cycle_mm"] * geo["filament_area"]     # mm3 per electrical cycle
    ranges = []
    for k in sorted(ORDERS, reverse=True):
        f0, f1 = lo / k * per_hz, hi / k * per_hz       # flow where k x el = lo, hi
        ranges.append({"order": k, "what": SPACING_WHAT[k], "from": f0 / area,
                       "to": f1 / area, "flow_from": f0, "flow_to": f1,
                       "in_range": bool(flows and f1 >= min(flows)
                                        and f0 <= max(flows))})
    hits = [{x: b[x] for x in ("flow", "wall_speed", "order", "hz", "level", "um")}
            for b in best]
    for h in hits:
        if h["wall_speed"] is None:
            h["wall_speed"] = wall_speed(h["flow"], area)
    n = len(set(b["pos"] for b in best))
    band = ("about %.0f Hz" % lo if round(lo) == round(hi)
            else "about %.0f to %.0f Hz" % (lo, hi))
    said = [r for r in ranges if r["in_range"]]
    at = ["its %s at about %.0f to %.0f mm/s" % (RATE_NAME[r["order"]], r["from"],
                                                 r["to"]) for r in said]
    size = _text_line(line)
    speeds = sorted(set(round(h["wall_speed"]) for h in hits))
    text = ("The same frequency band, %s, was excited at %s different speeds (wall "
            "speeds of about %s mm/s), which points to a part of the toolhead "
            "resonating there."
            % (band, {2: "two", 3: "three"}.get(n, "%d" % n),
               ", ".join("%d" % v for v in speeds[:-1]) + " and %d" % speeds[-1]))
    if at:
        text += (" With this line%s the motor's %s is in that band at wall speeds "
                 "of about %.0f to %.0f mm/s%s."
                 % (" (%s)" % size if size else "", RATE_NAME[said[0]["order"]],
                    said[0]["from"], said[0]["to"],
                    "".join(", %s" % a for a in at[1:-1])
                    + ((" and " + at[-1]) if len(at) > 1 else "")))
    text += (" Only %d speeds were tested, so where the band really begins and ends "
             "is not known: its edges lie between tested points." % len(flows))
    return {"hz": [lo, hi], "hits": hits, "wall_speeds": ranges, "text": text}


def speed_view(points, geo, line):
    """The three 0.40.3 fields of one sensor's result."""
    rows = speed_rows(points, float(line["area"]))
    return {"by_speed": rows, "quietest": quietest_row(rows),
            "resonance": resonance_of(points, geo, line)}


def worst_text(w, line):
    """(headline, verdict) for the strongest seen line w of the "worst"
    list. The wall speed leads: it is what a user sets in the slicer."""
    size = _text_line(line)
    head = "shakes the toolhead most at a wall speed of about %.0f mm/s" % w["wall_speed"]
    verdict = ("In time with its electrical cycle the extruder motor shakes the "
               "toolhead most at a wall speed of about %.0f mm/s (%s mm3/s%s, %.2f "
               "motor turns per second): %.0f mm/s2 at %.0f Hz%s. A vibration at "
               "that rate repeats every %.2f mm along a wall."
               % (w["wall_speed"], _text_flow(w["flow"]),
                  " with a %s line" % size if size else "", w["rev_s"], w["level"],
                  w["hz"], ", about %s um" % _text_um(w["um"])
                  if finite(w.get("um")) else "", w["spacing_mm"]))
    return head, verdict


def analyze_test(run_dir, meta):
    ex = meta.get("extruder")
    if not ex:
        return None
    files = _raw(run_dir, "ext_*.npz")
    if not files:
        return None
    by = {}
    for path in files:
        arrays, info = _load(path)
        c = by.setdefault(info["chip"], {"points": [], "floors": []})
        if info.get("kind") == "floor":
            f = floor_level(arrays)
            if f is not None:
                c["floors"].append(f)
            continue
        m = measure(arrays, info)
        m.update(flow=info["flow"], speed=info["speed"], rev_s=info["rev_s"],
                 index=info["index"])
        c["points"].append(m)
    area = float(ex["line"]["area"])
    chips = {}
    for chip, c in by.items():
        floor = (sum(c["floors"]) / len(c["floors"])) if c["floors"] else None
        pts = sorted(c["points"], key=lambda p: p["index"])
        for p in pts:
            p["wall_speed"] = wall_speed(p["flow"], area)
            if "error" in p:
                continue
            p["above_floor"] = bool(floor is not None and p["rms"] > ABOVE_FLOOR * floor)
            p["any_line"] = any(v["seen"] for v in p["lines"].values())
        good = [p for p in pts if "error" not in p]
        # a flow, a frequency and a spacing are named from lines that were
        # seen, and from nothing else
        found = []
        for p in good:
            sl = [(int(k), ln) for k, ln in p["lines"].items() if ln["seen"]]
            if sl:
                # 0.44.0 (finding 22): by movement, the figure the by-speed
                # rows and the quietest sentence use (an accelerometer reads
                # acceleration; the same acceleration is far less movement at
                # a high frequency)
                k, ln = max(sl, key=lambda kl: (kl[1].get("um") or 0., kl[1]["amp"]))
                found.append({"flow": p["flow"], "wall_speed": p["wall_speed"],
                              "rev_s": p["rev_s"], "level": ln["amp"], "order": k,
                              "hz": ln["hz"], "um": ln["um"],
                              "spacing_mm": wall_spacing(ex["geo"], area, k)})
        worst = sorted(found, key=lambda w: (-(w.get("um") or 0.), -w["level"]))[:3]
        over = sorted([p for p in good if p["above_floor"]], key=lambda p: -p["rms"])
        detect = _median([p.get("detect") for p in good])
        left = sorted(set(int(k) for p in good for k, ln in p["lines"].items()
                          if ln.get("out")))
        rate = _median([p.get("sample_hz") for p in good])
        dtext = ("A line in time with the motor would have to be above about %.0f "
                 "mm/s2 to be seen here." % detect) if detect else ""
        view = speed_view(pts, ex["geo"], ex["line"])
        if not good:
            case, head = "failed", "no flow rate could be measured"
            verdict = "No flow rate could be measured."
        elif worst:
            case = "lines"
            head, verdict = worst_text(worst[0], ex["line"])
            if view["resonance"]:
                verdict += " " + view["resonance"]["text"]
        elif over:
            p = over[0]
            case = "overall"
            head = "more vibration with the motor turning, but nothing in time with it"
            verdict = ("With the motor turning the sensor reads more overall than "
                       "with it standing still (most at %.0f mm3/s: %.0f against %.0f "
                       "mm/s2), but nothing in time with the motor's electrical cycle "
                       "was found. So no flow rate is named as the worst and no "
                       "spacing on a wall can be given. %s"
                       % (p["flow"], p["rms"], floor, dtext)).strip()
        else:
            case = "none"
            head = "not measurable with this sensor"
            verdict = ("Not measurable here: at no flow rate did anything rise above "
                       "what this sensor reads with the motor standing still. %s That "
                       "does not show the motor is quiet, only that this sensor "
                       "cannot tell." % dtext)
        notes = []
        if left:
            notes.append("lines above %.0f Hz (0.45 x this sensor's %.0f samples per "
                         "second) were left out at the higher flows: %s"
                         % (NYQUIST_SHARE * rate, rate, ", ".join(
                             "%dx" % k for k in left)))
        chips[chip] = {"points": pts, "floor": floor, "floors": c["floors"],
                       "worst": worst, "shakes": case == "lines", "case": case,
                       "detect": detect, "sample_hz": rate, "notes": notes,
                       "headline": head, "verdict": verdict,
                       "by_speed": view["by_speed"], "quietest": view["quietest"],
                       "resonance": view["resonance"]}
    first = next(iter(chips.values())) if chips else None
    _note_worst(run_dir, chips)
    return {"label": LABEL, "chips": chips, "geo": ex["geo"], "line": ex["line"],
            "config": ex.get("config"), "spacing": spacing_table(ex["geo"], area),
            "plan": {k: ex["plan"].get(k) for k in ("skipped", "notes", "accel",
                                                    "hold", "long")},
            "driver": ex.get("driver"), "note": NOTE_PROOF,
            "headline": first["headline"] if first else "nothing measured",
            "after": ex.get("after")}


WORST_FILE = "extruder_worst.json"


def _note_worst(run_dir, chips):
    """Keep the latest vibration test's worst flow rates in one small file
    next to the runs, so the driver tune (and the dashboard) need not open
    run results on Klipper's main loop to find them. Only flows where a
    line was seen are written; a test that saw none writes an empty list,
    and the tune then uses its defaults. Best effort."""
    from . import runs
    try:
        root = os.path.dirname(os.path.abspath(run_dir))
        if os.path.basename(root) != "runs":
            return
        rid = os.path.basename(os.path.abspath(run_dir))
        flows = sorted(set(round(w["flow"], 2) for c in chips.values()
                           for w in c.get("worst") or []))
        path = os.path.join(os.path.dirname(root), WORST_FILE)
        try:
            old = runs.read_json(path)
        except Exception:
            old = None
        if old and str(old.get("run", "")) > rid:
            return                      # an older run analysed again
        runs.write_json(path, {"run": rid, "flows": flows})
    except Exception:
        logging.exception("MotionCal: noting the extruder's worst flow rates failed")


def setting_text(lever, base, st):
    """What a row of a lever sets, in a few words."""
    if lever == "mode":
        return MODE_NAME.get(st.get("mode"), "?")
    if lever == "current":
        # the current the driver really held and the real percentage
        cur, was = st.get("current") or st.get("asked_current"), base.get("current")
        pct = st.get("cur_pct")
        if pct is None and cur and was:
            pct = 100. * (cur / was - 1.)
        if cur is None:
            return "another run current"
        pct = pct or 0.
        return "%s%s %% (%.2f A)" % (
            "+" if pct > 0 else "−",
            "%.0f" % abs(pct) if abs(abs(pct) - round(abs(pct))) < 0.05
            else "%.1f" % abs(pct), cur)
    if lever == "chopper":
        return "hstrt %s hend %s" % (st.get("hstrt"), st.get("hend"))
    if lever == "toff":
        parts = ["%s %s" % (f, st.get(f)) for f in ("toff", "tbl")
                 if st.get(f) != base.get(f)]
        return " ".join(parts) or "toff %s tbl %s" % (st.get("toff"), st.get("tbl"))
    if lever == "interpolate":
        return "interpolation %s" % ("on" if st.get("intpol") else "off")
    return state_label(st)


def _same_but(base, a, b, keys):
    """True when two states differ in nothing but `keys` (run currents
    within a driver step of each other count as the same)."""
    for k in ("mode", "current", "intpol") + CHOP:
        if k in keys:
            continue
        x, y = a.get(k), b.get(k)
        if k == "current":
            if x is not None and y is not None and abs(x - y) > 0.02:
                return False
        elif x != y:
            return False
    return True


def _legacy_levers(base, base_key, per):
    """Runs made before 0.40.2 searched for one winner, each stage on top of
    the last. Read them per lever as far as their order allows: a row that
    differs from the starting settings in one lever only is that lever's
    row; a row that differs in more is compared with the measured row that
    is the same but for that lever (and the card says where that was)."""
    out = {}
    for key, r in per.items():
        if key == base_key:
            continue
        ch = changes(base, r["state"])
        kinds = [lv for lv in LEVERS if any(k in ch for k in LEVER_KEYS[lv])]
        if len(kinds) == 1:
            out.setdefault(kinds[0], []).append((key, base_key))
            continue
        for lv in ("chopper", "toff", "interpolate"):
            if lv not in kinds:
                continue
            want = dict(r["state"], **{k: base.get(k) for k in LEVER_KEYS[lv]})
            ref = next((k2 for k2, r2 in per.items() if k2 not in (key, base_key)
                        and _same_but(base, r2["state"], want, ())), None)
            if ref:
                out.setdefault(lv, []).append((key, ref))
            break
    return [{"lever": lv, "pairs": out[lv]} for lv in LEVERS if lv in out]


def _combine(js):
    """One verdict from every sensor's: quieter (or louder) only when all
    of them say so."""
    js = [j for j in js if j]
    if not js:
        return None
    kinds = set(j["status"] for j in js)
    st = js[0]["status"] if len(kinds) == 1 else (
        "unconfirmed" if kinds <= set(("quieter", "unconfirmed")) else "same")
    ds = [j["d"] for j in js if j["d"] is not None]
    gs = [j["gain_pct"] for j in js if j["gain_pct"] is not None]
    why = "; ".join(sorted(set(j["why"] for j in js if j["why"])))
    if st == "same" and len(set(j["status"] for j in js)) > 1:
        why = "the sensors do not agree" + ("; " + why if why else "")
    return {"status": st, "d": sum(ds) / len(ds) if ds else None,
            "gain_pct": sum(gs) / len(gs) if gs else None,
            "confirmed": all(j["confirmed"] for j in js),
            "rounds": max(j["rounds"] for j in js), "why": why}


def _pct(g):
    """'12 % quieter' / '8 % louder' for a gain in per cent (positive = quieter)."""
    if g is None:
        return "no different"
    if g >= 0.:
        return "%.0f %% quieter" % g
    return "%.0f %% louder" % -g


def lever_text(lever, base, rows, legacy_at=None):
    """(status, best row, plain sentence) for one lever from its judged rows."""
    def name(r):
        return setting_text(lever, base, r["state"])
    was = {"mode": MODE_NAME.get(base.get("mode"), "?"),
           "current": "%.2f A" % base["current"] if base.get("current") else "the set current",
           "chopper": "hstrt %s hend %s" % (base.get("hstrt"), base.get("hend")),
           "toff": "toff %s tbl %s" % (base.get("toff"), base.get("tbl")),
           "interpolate": "interpolation %s" % ("on" if base.get("intpol") else "off")
           }[lever]
    at = " at %.2f A" % base["current"] if lever == "mode" and base.get("current") else ""
    won = sorted([r for r in rows if r["status"] == "quieter"],
                 key=lambda r: -(r["gain_pct"] or 0.))

    def dref(r):
        d = r.get("d_ref", r["d"])
        return 9. if d is None else d
    quietest = min(rows, key=dref)
    unconf = [r for r in rows if r["status"] == "unconfirmed"]
    once = " (one reading, not confirmed)"
    if lever == "current":
        parts = []
        for r in rows:
            if r["status"] == "quieter":
                parts.append("%s: %s in all %d closing rounds" % (
                    name(r), _pct(r["gain_pct"]), CLOSING_ROUNDS))
            elif r["status"] == "louder":
                parts.append("%s: read %s" % (name(r), _pct(r["gain_pct"])))
            elif r["status"] == "unconfirmed":
                parts.append("%s: read %s%s" % (name(r), _pct(r["gain_pct"]), once))
            else:
                parts.append("%s: no useful difference" % name(r))
        status = "quieter" if won else "unconfirmed" if unconf else (
            "louder" if all(r["status"] == "louder" for r in rows) else "same")
        return status, (won[0] if won else quietest), "; ".join(parts)
    if not won and unconf:
        r = min(unconf, key=dref)
        return "unconfirmed", r, "%s%s: read %s than %s%s" % (
            name(r), at, _pct(r["gain_pct"]), was, once)
    if won:
        r = won[0]
        return "quieter", r, "%s%s: %s than %s, in all %d closing rounds" % (
            name(r), at, _pct(r["gain_pct"]), was, CLOSING_ROUNDS)
    if all(r["status"] == "louder" for r in rows):
        r = quietest
        if len(rows) == 1:
            return "louder", r, "%s%s: read %s than %s" % (name(r), at,
                                                           _pct(r["gain_pct"]), was)
        return "louder", r, ("every one of the %d settings tried read louder than %s "
                             "(the least: %s, %s)" % (len(rows), was, name(r),
                                                      _pct(r["gain_pct"])))
    r = quietest
    if len(rows) == 1:
        text = "%s%s: no useful difference from %s (it read %s)" % (
            name(r), at, was, _pct(r["gain_pct"]))
    else:
        text = ("no useful difference (%d settings tried; the quietest, %s, read %s)"
                % (len(rows), name(r), _pct(r["gain_pct"])))
    if r.get("why"):
        text += "; " + r["why"]
    return "same", r, text


HEAD_NAME = {"mode": "mode", "chopper": "chopper timing", "toff": "off time",
             "interpolate": "interpolation"}


def _join(names):
    names = list(names)
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def tune_headline(levers):
    """The result at the set current. A change of the run current is never
    named as the gain; when its two steps were tried, the line says where
    they are."""
    said, none = [], []
    for lv in levers:
        if lv["lever"] == "current":
            continue
        if lv["status"] in ("same", "unconfirmed"):
            none.append(HEAD_NAME[lv["lever"]])
        elif lv["lever"] == "mode":
            said.append(lv["text"].replace(", in all %d closing rounds" % CLOSING_ROUNDS, ""))
        else:
            said.append("%s: %s" % (HEAD_NAME[lv["lever"]],
                                    lv["text"].replace(", in all %d closing rounds"
                                                       % CLOSING_ROUNDS, "")))
    if none:
        said.append("%s: no useful difference" % _join(none))
    cur = next((lv for lv in levers if lv["lever"] == "current"), None)
    if cur:
        said.append("the two run-current steps are on the card"
                    if (cur.get("tried") or 2) >= 2 else
                    "the one run-current step tried is on the card")
    return "; ".join(said) if said else "nothing could be compared"


def analyze_tune(run_dir, meta):
    """The extruder driver tune, lever by lever: what each lever did against
    the starting settings, with no single winner. Runs made by 0.40.1 (one
    winner, each stage on top of the last) are read the same way as far as
    their order allows, and say so."""
    tn = (meta or {}).get("exttune")
    if not tn:
        return None
    base = tn.get("baseline")
    made = int(tn.get("format") or 1)
    cur = tn.get("currents") or {}
    common = {"label": None, "format": 2, "made_with": made, "note": NOTE_PROOF,
              "flows": tn.get("flows"), "flows_from": tn.get("flows_from"),
              "stages": tn.get("stages"), "notes": list(tn.get("notes") or []),
              "section": tn.get("section"), "driver": tn.get("driver"),
              "after": tn.get("after"), "restored": tn.get("restored"),
              "baseline": base, "baseline_label": state_label(base) if base else None,
              "detect": tn.get("detect"), "long": tn.get("long"), "currents": cur,
              "rows": [], "levers": [], "chips": {}, "clear": False, "why": "",
              "unmeasurable": False, "closing_rounds": CLOSING_ROUNDS}
    if tn.get("unmeasurable"):
        d = _median(list((tn.get("detect") or {}).values()))
        return dict(common, unmeasurable=True, headline=NOT_MEASURABLE, why=(
            "with the settings at test time no vibration in time with the motor "
            "rose above the sensor's noise in both of two measurements%s"
            % (" (a line would have to be above about %.0f mm/s2 to be seen)" % d
               if d else "")))
    order = tn.get("measurements") or []
    files = _raw(run_dir, "exttune_m*.npz") if order else []
    if not order or not files or not base:
        return dict(common, stopped_early=True,
                    headline="ended before anything was measured",
                    why="the tune ended before the first measurement was complete")
    by = {}                     # chip -> measurement index -> [levels]
    for path in files:
        arrays, info = _load(path)
        m = measure(arrays, info)
        m["index"] = int(info["index"])
        by.setdefault(info["chip"], {}).setdefault(int(info["meas"]), []).append(m)
    base_key = state_key(base)
    refs = tn.get("ref") or {}
    motor_known = bool(cur.get("motor_max")) if cur else True
    chips, rows, judged, plans = {}, {}, {}, None
    for chip, ms in sorted(by.items()):
        ref = set((int(i), int(k)) for i, k in refs.get(chip) or [])
        if not ref:
            chips[chip] = {"measurable": False}
            continue
        per, closing_base = {}, []
        for m in order:
            s = line_score(ms.get(int(m["index"]), []), ref)
            if s is None:
                continue
            r = per.setdefault(m["key"], {"state": m["state"], "stage": m["stage"],
                                          "logs": [], "closing": []})
            if m.get("closing"):
                if m["key"] == base_key:
                    closing_base.append(s)
                else:
                    r["closing"].append(s)
            else:
                r["logs"].append(s)
        if base_key not in per or not per[base_key]["logs"]:
            chips[chip] = {"measurable": False}
            continue
        sigma = pooled_scatter([per[base_key]["logs"], closing_base]
                               + [r["closing"] for r in per.values()])
        if made >= 2:
            plan = [{"lever": lv["lever"],
                     "pairs": [(k, base_key) for k in lv.get("cands") or [] if k in per]}
                    for lv in tn.get("levers") or []]
        else:
            plan = _legacy_levers(base, base_key, per)
        plans = plans or plan
        chips[chip] = {"measurable": True, "scatter": sigma, "lines": len(ref)}
        bm = _mean(per[base_key]["logs"])
        in_lever = {}
        for lv in plan:
            for key, rk in lv["pairs"]:
                in_lever[key] = (lv["lever"], rk)
                r, rr = per[key], per[rk]
                judged.setdefault(key, {})[chip] = judge_row(
                    r["logs"], rr["logs"], sigma,
                    r["closing"] if rk == base_key else None, closing_base)
        for key, r in per.items():
            logs = r["logs"] or r["closing"]
            if not logs:
                continue
            lever, rk = in_lever.get(key, (None, None))
            st = r["state"]
            row = rows.setdefault(key, {
                "key": key, "state": st, "label": state_label(st), "stage": r["stage"],
                "baseline": key == base_key, "per": {}, "lever": lever,
                "ref": rk if rk and rk != base_key else None,
                "changes": changes(base, st)})
            if st.get("asked_current") is not None and "current" in row["changes"]:
                # Use… asks for the step that was asked of the driver, not
                # for the nearest value the driver could set
                row["changes"]["current"] = st["asked_current"]
            row["cautions"] = cautions(row["changes"], base, motor_known)
            m = _mean(logs)
            row["per"][chip] = {
                "level": math.exp(m), "rounds": len(r["logs"]) + len(r["closing"]) + (
                    len(closing_base) if key == base_key else 0),
                "d": m - (bm if r["logs"] else (_mean(closing_base) if closing_base
                                                else bm))}
    out = list(rows.values())
    for r in out:
        ds = [v["d"] for v in r["per"].values() if v["d"] is not None]
        r["d"] = sum(ds) / len(ds) if ds else None
        j = _combine([judged.get(r["key"], {}).get(c) for c in r["per"]]) \
            if r["key"] in judged else None
        r.update(status=None, gain_pct=None, confirmed=False, why="")
        if j:
            r.update(status=j["status"], gain_pct=j["gain_pct"],
                     confirmed=j["confirmed"], why=j["why"])
            if j["d"] is not None:
                r["d_ref"] = j["d"]
        if r.get("ref") and r["ref"] in rows:
            r["ref_label"] = rows[r["ref"]]["label"]
    out.sort(key=lambda r: (9. if r["d"] is None else r["d"]))
    levers, notes = [], common["notes"]
    for lv in plans or []:
        lrows = [rows[k] for k, _ in lv["pairs"] if k in rows and rows[k]["status"]]
        if not lrows:
            continue
        status, best, text = lever_text(lv["lever"], base, lrows)
        at = sorted(set(r["ref_label"] for r in lrows if r.get("ref_label")))
        levers.append({"lever": lv["lever"], "name": LEVER_NAME[lv["lever"]],
                       "status": status, "best": best["key"],
                       "gain_pct": best["gain_pct"], "confirmed": best["confirmed"],
                       "text": text, "tried": len(lrows),
                       "rows": [r["key"] for r in lrows], "at": at})
    if made < 2:
        notes.append(
            "this run was made with MotionCal 0.40.1, which looked for one winner and "
            "tried each stage on top of the one before. It is shown lever by lever as "
            "far as that order allows; where a lever was not measured at the settings "
            "at test time, its line says what it was compared with")
    live = [c for c in chips.values() if c.get("measurable")]
    spread = max([c["scatter"] for c in live] or [0.])
    clear = any(lv["status"] == "quieter" for lv in levers)
    if not live:
        headline = "no sensor gave a usable reading"
    else:
        headline = tune_headline(levers)
    return dict(common, rows=out, levers=levers, chips=chips, clear=clear,
                scatter_pct=100. * (math.exp(spread) - 1.) if live else None,
                notes=notes, headline=headline)


def summary_lines(exp):
    out = []
    t = (exp or {}).get("extruder")
    if t:
        for chip, c in sorted((t.get("chips") or {}).items()):
            q = c.get("quietest") or {}         # absent in results before 0.40.3
            out.append("Extruder vibration (%s): %s%s" % (
                chip, c["verdict"], (" " + q["text"]) if q.get("text") else ""))
    u = (exp or {}).get("exttune")
    if u:
        out.append("Extruder driver tuning: %s%s" % (
            u["headline"], (" [" + u["why"] + "]") if u.get("why") else ""))
    return out


# ====================================================================== on the printer
def _settings(ml):
    return (ml._settings_now() or {}).get(NAME) or {}


def _extruder(ml):
    """([extruder] object, its own stepper). The stepper is taken by name:
    on Kalico an [extruder] without a motor of its own answers with the
    first [extruder_stepper] synced to it, which is not what these tests
    turn."""
    ex = ml.printer.lookup_object(NAME, None)
    fm = ml.printer.lookup_object("force_move", None)
    st = None
    if ex is not None and fm is not None:
        try:
            st = fm.lookup_stepper(NAME)
        except Exception:
            st = None
    if st is None or st.get_name() != NAME:
        raise ExtruderError("this printer has no [extruder] with a motor of its own")
    return ex, st


def _driver(ml):
    """(section, object) of the extruder's Trinamic driver, or (None, None)."""
    from . import drivers
    for p in list(drivers.DRIVERS) + ["tmc2225", "tmc2226"]:
        obj = ml.printer.lookup_object("%s %s" % (p, NAME), None)
        if obj is not None and getattr(obj, "fields", None) is not None:
            return "%s %s" % (p, NAME), obj
    return None, None


def _clock(obj):
    try:
        return float(obj.mcu_tmc.get_tmc_frequency() or 12e6)
    except Exception:
        return 12e6


def _fields(obj, names):
    f = obj.fields
    return {n: int(f.get_field(n)) for n in names
            if f.lookup_register(n, None) is not None}


def _now(ml):
    return ml.reactor.monotonic()


def _current(ml, obj):
    try:
        st = obj.get_status(_now(ml))
        return float(st["run_current"]) if st.get("run_current") else None
    except Exception:
        return None


def _helper(obj):
    """Klipper's current helper of a TMC object, or None."""
    try:
        return getattr(getattr(obj.get_status, "__self__", None),
                       "current_helper", None)
    except Exception:
        return None


def requested_current(obj):
    """The run current that was asked for and is in force, where the
    firmware keeps it (Kalico: the helper's actual_current), else None
    (stock Klipper keeps only the driver's fields)."""
    v = getattr(_helper(obj), "actual_current", None)
    return float(v) if finite(v) and v > 0. else None


class _NoPrinter:
    """Stands in for the printer while the firmware's own current arithmetic
    is asked what a request would give. Kalico's TMC5160 / TMC2240 helpers
    shut Klipper down from inside that arithmetic when GLOBALSCALER does not
    fit; here that only raises."""

    def invoke_shutdown(self, msg, *a, **k):
        raise ExtruderError("the firmware would refuse this current (%s)"
                            % " ".join(str(msg).split())[:160])

    def __getattr__(self, name):
        raise AttributeError(name)


class _FieldView:
    """The driver's fields, read-only, with some of them replaced."""

    def __init__(self, real, over):
        self._real, self._over = real, dict(over)

    def get_field(self, name, *a, **k):
        if name in self._over:
            return self._over[name]
        return self._real.get_field(name, *a, **k)

    def lookup_register(self, name, default=None):
        return self._real.lookup_register(name, default)

    def set_field(self, *a, **k):
        raise ExtruderError("nothing is written while a current is worked out")


def predict_current(obj, amps):
    """What the driver would hold for a requested run current, by the
    firmware's own arithmetic and without touching the driver or Klipper:
    the current helper's _calc_current() (stock Klipper and Kalico, the
    TMC2130 family incl. TMC2208/2209, the TMC5160 and the TMC2240) is
    called on a copy of the helper whose printer cannot be shut down and
    whose fields cannot be written.

    Returns {"held": A, "raw": {field: value}} (irun, ihold and vsense or
    globalscaler as they would be written). Raises ExtruderError when the
    request is not a finite positive number, when the firmware would refuse
    it, or when this helper cannot be asked."""
    import copy
    if not finite(amps) or amps <= 0.:
        raise ExtruderError("a run current must be a positive number (got %s)"
                            % (amps,))
    h = _helper(obj)
    if h is None or not hasattr(h, "_calc_current"):
        raise ExtruderError("MotionCal cannot work out what this driver would hold "
                            "for another current")
    hold = getattr(h, "req_hold_current", None)
    if not finite(hold) or hold <= 0.:
        hold = float(amps)
    try:
        top = h.get_current()[3]            # what SET_TMC_CURRENT refuses above
    except Exception:
        top = None
    if finite(top) and amps > top:
        raise ExtruderError("%s A is more than Klipper sets on this driver (%.3f A)"
                            % (_show(amps), top))
    try:
        q = copy.copy(h)
        q.printer = _NoPrinter()
        q.mcu_tmc = None
        q.fields = _FieldView(h.fields, {})
        res = q._calc_current(float(amps), float(hold))
        if hasattr(q, "_calc_current_from_bits"):       # TMC2130 family
            vsense, irun, ihold = res
            raw = {"vsense": int(bool(vsense)), "irun": int(irun), "ihold": int(ihold)}
            held = q._calc_current_from_bits(int(irun), bool(vsense))
        elif hasattr(q, "_calc_current_from_field"):    # TMC5160, TMC2240
            gscaler, irun, ihold = res
            raw = {"globalscaler": int(gscaler), "irun": int(irun), "ihold": int(ihold)}
            q.fields = _FieldView(h.fields, raw)
            held = q._calc_current_from_field("irun")
        else:
            raise ExtruderError("MotionCal cannot work out what this driver would "
                                "hold for another current")
    except ExtruderError:
        raise
    except Exception as e:
        raise ExtruderError("the firmware's current arithmetic failed for %s A "
                            "(%s: %s)" % (_amps(amps), type(e).__name__, e))
    if not finite(held) or held <= 0.:
        raise ExtruderError("the firmware's current arithmetic gave no current "
                            "for %s A" % _amps(amps))
    return {"held": float(held), "raw": raw}


def driver_state(ml, obj):
    """The driver's state as this test sees it (what Klipper holds). The
    current is the one the driver really has (it sets it in 32 steps), not
    the one that was asked for."""
    f = _fields(obj, CHOP + ("intpol",) + MODE_REGS + CUR_FIELDS + ("mres",))
    st = {k: f.get(k) for k in CHOP}
    st["intpol"] = f.get("intpol")
    st["mode"] = mode_of(f)
    st["current"] = _current(ml, obj)
    st["raw"] = f
    # what was ASKED for (Kalico keeps it; stock Klipper does not): the
    # current is put back by this, not by its read-back
    st["cur_req"] = requested_current(obj)
    return st


def _state_of(full):
    """driver_state() as a tune state: with the exact mode registers."""
    st = {k: full.get(k) for k in ("mode", "current", "intpol") + CHOP}
    st["raw_mode"] = {k: full["raw"][k] for k in MODE_REGS if k in full["raw"]}
    st["cur_req"] = full.get("cur_req")
    st["cur_raw"] = {k: full["raw"][k] for k in CUR_FIELDS if k in full["raw"]}
    return st


def geometry_of(ml):
    s = _settings(ml)
    _, st = _extruder(ml)
    ms = int(s.get("microsteps") or 16)
    fs = int(s.get("full_steps_per_rotation") or 200)
    fil = s.get("filament_diameter")
    if not fil:
        raise ExtruderError("filament_diameter could not be read from [extruder]")
    return geometry(st.get_step_dist(), ms, fs, float(fil))


def limits_of(ml):
    ex, _ = _extruder(ml)
    s = _settings(ml)

    def val(attr, opt):
        v = getattr(ex, attr, None)
        v = s.get(opt) if v is None else v
        return None if v is None else float(v)
    out = {"max_velocity": val("max_e_velocity", "max_extrude_only_velocity"),
           "max_accel": val("max_e_accel", "max_extrude_only_accel"),
           "max_dist": val("max_e_dist", "max_extrude_only_distance")}
    if not (out["max_velocity"] or 0.) > 0 or not (out["max_accel"] or 0.) > 0:
        raise ExtruderError("the extruder's max_extrude_only_velocity / "
                            "max_extrude_only_accel could not be read")
    if out["max_dist"] is not None and out["max_dist"] <= 0.:
        raise ExtruderError(
            "max_extrude_only_distance is 0 in the extruder's config: that allows no "
            "extrude-only move, so MotionCal does not turn the motor")
    return out


def line_of(ml, width=None, height=None):
    s = _settings(ml)
    nozzle = s.get("nozzle_diameter")
    if width is None:
        if not nozzle:
            raise ExtruderError("nozzle_diameter could not be read from [extruder]; "
                                "give LINE_WIDTH=")
        width = LINE_FACTOR * float(nozzle)
    height = LAYER if height is None else float(height)
    return {"width": float(width), "height": height, "area": line_area(width, height),
            "nozzle": float(nozzle) if nozzle else None,
            "from_nozzle": bool(nozzle)}


def sensors(ml):
    """Filament sensors: [{"name", "short", "kind", "detected", "enabled"}].
    A switch sensor says whether filament is in it. A motion (encoder)
    sensor only says whether the extruder has moved further than its
    detection length since the last pulse, so at standstill it cannot tell,
    and it is not used to refuse. Any other section that looks like a
    filament sensor (a width sensor, a third-party one) is listed as kind
    "other": MotionCal does not know how to ask it, and says so. "short" is
    the name Klipper's SET_FILAMENT_SENSOR takes: the last word."""
    out = []
    for name, obj in ml.printer.lookup_objects():
        words = str(name).split()
        if not words:
            continue
        kind = words[0]
        if kind in ("filament_switch_sensor", "filament_motion_sensor"):
            try:
                st = obj.get_status(_now(ml))
            except Exception:
                out.append({"name": name, "short": words[-1], "kind": "other",
                            "detected": None, "enabled": None})
                continue
            out.append({"name": name, "short": words[-1],
                        "kind": "switch" if kind.endswith("switch_sensor") else "motion",
                        "detected": bool(st.get("filament_detected")),
                        "enabled": bool(st.get("enabled"))})
        elif "filament" in kind and ("sensor" in kind or "width" in kind
                                     or "runout" in kind):
            out.append({"name": name, "short": words[-1], "kind": "other",
                        "detected": None, "enabled": None})
    return sorted(out, key=lambda s: s["name"])


def hot(ml):
    """(temperature, target, limit) of the hotend; temperature None when the
    heater could not be read. The limit is the extruder's own
    min_extrude_temp: at or above it Klipper itself takes the filament to be
    soft enough to push, and a motor turning back and forth would push and
    pull whatever is in the nozzle."""
    ex, _ = _extruder(ml)
    temp = target = None
    try:
        st = ex.get_heater().get_status(_now(ml))
        temp, target = float(st["temperature"]), float(st.get("target") or 0.)
    except Exception:
        temp = target = None
    lim = None
    try:
        lim = float(getattr(ex.get_heater(), "min_extrude_temp", None))
    except Exception:
        lim = _settings(ml).get("min_extrude_temp")
        lim = float(lim) if lim is not None else None
    return temp, target, lim


def refusals(ml):
    """Reasons the motor may not be turned now (apart from the printer being
    busy, which the caller checks)."""
    out = []
    for s in sensors(ml):
        if s["kind"] == "switch" and s["detected"]:
            out.append("the filament sensor [%s] reports filament: take the "
                       "filament out of the extruder first" % s["name"])
    temp, target, lim = hot(ml)
    if temp is None:
        out.append("the hotend's temperature could not be read, so MotionCal "
                   "cannot tell that it is cold; this test runs cold and without "
                   "filament")
    elif target and target > 0.:
        out.append("the hotend is heating (target %.0f C): switch the heater off; "
                   "this test runs cold and without filament" % target)
    elif lim is not None and lim > COLD_LIMIT and temp >= lim:
        out.append("the hotend is at %.0f C, hot enough to extrude "
                   "(min_extrude_temp %.0f C): let it cool; this test runs cold and "
                   "without filament" % (temp, lim))
    elif (lim is None or lim <= COLD_LIMIT) and temp >= COLD_LIMIT:
        # 0.44.0 (finding 22): a min_extrude_temp at room temperature or
        # below (0 on test benches) cannot tell cold from hot; MotionCal's
        # own fixed limit stands in for it
        out.append("the hotend is at %.0f C: let it cool below %.0f C; this test "
                   "runs cold and without filament (min_extrude_temp is %s, too "
                   "low to tell cold from hot, so MotionCal uses %.0f C)"
                   % (temp, COLD_LIMIT, "not set" if lim is None else "%.0f C" % lim,
                      COLD_LIMIT))
    return out


COLD_LIMIT = 50.0       # C: "cold" when min_extrude_temp cannot say


def tune_support(ml):
    """(ok, why, section, object) for the driver tune."""
    section, obj = _driver(ml)
    if obj is None:
        return False, ("the extruder has no Trinamic driver section Klipper can "
                       "talk to (UART or SPI)"), None, None
    p = section.split()[0]
    if p in UNSUPPORTED:
        return False, UNSUPPORTED[p], section, obj
    if p not in SUPPORTED:
        return False, "the %s driver is not supported by this test" % p, section, obj
    missing = [f for f in ("toff", "hstrt", "hend") if obj.fields.lookup_register(
        f, None) is None]
    if missing:
        return False, "Klipper's %s section lacks %s" % (p, ", ".join(missing)), section, obj
    return True, "", section, obj


def _autotune(ml):
    key = "autotune_tmc " + NAME
    return key in (ml.settings or {}) or key in (ml._settings_now() or {})


def worst_flows(ml):
    """(flows, where from): the flow rates at which the latest vibration
    test saw the motor, else MotionCal's defaults."""
    from . import runs
    try:
        d = runs.read_json(os.path.join(ml.data_dir, WORST_FILE))
        fl = [float(f) for f in d.get("flows") or []]
        if fl:
            return fl, "the vibration test of run %s" % d.get("run")
        return list(TUNE_FLOWS), ("MotionCal's defaults (the vibration test of run "
                                  "%s saw the motor at no flow rate)" % d.get("run"))
    except Exception:
        pass
    return list(TUNE_FLOWS), "MotionCal's defaults (no vibration test names any)"


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def s_tmc(ml, section):
    return (ml._settings_now() or {}).get(section.lower()) or {}


def driver_max_current(obj):
    """The limit SET_TMC_CURRENT refuses above on this driver: what its own
    current helper reports (stock Klipper and Kalico: tmc.py,
    cmd_SET_TMC_CURRENT, the fourth value of get_current()). None when it
    cannot be asked. It is NOT what the driver can reach: on Kalico a
    TMC5160 / TMC2240 can shut Klipper down far below it (see
    predict_current), which is why a request is always worked out first."""
    try:
        helper = _helper(obj)
        if helper is None:
            return None
        v = float(helper.get_current()[3])
        return v if finite(v) and v > 0. else None
    except Exception:
        return None


def motor_rating(ml):
    """(rated current, name) of the motor chosen for the extruder in
    [motioncal_driver extruder], or (None, None). The rating is the motor
    record's max_current: the rated current per phase as its datasheet
    states it."""
    obj = ml.printer.lookup_object("motioncal_driver " + NAME, None)
    if obj is None:
        return None, None
    try:
        name = getattr(obj, "motor", None)
        if name and str(name).strip().lower() != "custom":
            from . import motors
            rec = motors.get(str(name).strip())
            if rec and rec.get("max_current"):
                return float(rec["max_current"]), str(name).strip()
            return None, None
        v = getattr(obj, "max_current", None)
        return (float(v), "typed in on the Drivers tab") if v else (None, None)
    except Exception:
        logging.exception("MotionCal: reading the extruder's motor failed")
        return None, None


def _origin_path(ml):
    return os.path.join(ml.data_dir, ORIGIN_FILE)


def _origin(ml, section, cfg):
    """The run_current printer.cfg had before MotionCal first saved a higher
    one, while printer.cfg still holds the value MotionCal saved; else None.
    It keeps repeated tune-and-save from walking the current up 10 % at a
    time: the step up stays within CURRENT_STEP of this value."""
    import json
    try:
        with open(_origin_path(ml)) as f:
            rec = (json.load(f) or {}).get(section.lower()) or {}
        was, saved = rec.get("was"), rec.get("saved")
        if finite(was) and finite(saved) and finite(cfg) \
                and abs(saved - cfg) <= 1e-4 and was < cfg - 1e-4:
            return float(was)
    except Exception:
        pass
    return None


def _note_origin(ml, section, cfg, saved):
    """Called when a run current above the configured one is saved."""
    import json
    try:
        was = _origin(ml, section, cfg)
        try:
            with open(_origin_path(ml)) as f:
                data = json.load(f) or {}
        except Exception:
            data = {}
        data[section.lower()] = {"was": float(was if was is not None else cfg),
                                 "saved": float(saved)}
        tmp = _origin_path(ml) + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, _origin_path(ml))
    except Exception:
        logging.exception("MotionCal: noting the extruder's first run current failed")


def _held_of(obj):
    return lambda a: predict_current(obj, a)["held"]


def _up_bound(ml, section, obj, cfg):
    """(the most the driver may hold, why) from an earlier saved step up, or
    (None, "")."""
    was = _origin(ml, section, cfg)
    if was is None:
        return None, ""
    try:
        top = predict_current(obj, was)["held"] * (1. + CURRENT_STEP)
    except ExtruderError:
        return None, ""
    return top, ("the run_current of printer.cfg was already raised by MotionCal "
                 "(from %s A); this test stays within %.0f %% of that, %.3f A"
                 % (_show(was), 100. * CURRENT_STEP, top))


def current_plan(ml, section, obj, held=None):
    """current_steps() for this printer: around the run_current of
    printer.cfg, with what the firmware's own arithmetic says the driver
    would hold for each request (predict_current), the step up only on
    UP_DRIVERS, Klipper's limit for the driver and the rated current of the
    motor chosen for the extruder. `held`: what the driver holds now; when
    that is not what the configured current gives, no step is tried."""
    ref = _num(s_tmc(ml, section).get("run_current"))
    if held is None:
        held = _current(ml, obj)
    mmax, motor = motor_rating(ml)
    up, why = (None, "")
    if ref:
        up, why = _up_bound(ml, section, obj, ref)
    return current_steps(ref, _held_of(obj), section.split()[0] in UP_DRIVERS,
                         driver_max_current(obj), mmax, motor, held, up, why)


def current_check(ml, section, obj, amps):
    """For MOTIONCAL_EXTRUDER_APPLY: is this run current allowed? Decided by
    what the driver would HOLD for it, against what it holds for the
    run_current of printer.cfg. Returns {"held", "ref", "ref_held"}; raises
    ValueError with the plain reason. Nothing is written."""
    if not finite(amps) or amps <= 0.:
        raise ValueError("CURRENT must be a positive number")
    ref = _num(s_tmc(ml, section).get("run_current"))
    if not finite(ref) or ref <= 0.:
        raise ValueError("the run_current of printer.cfg could not be read, so no "
                         "other current is set")
    try:
        ref_held = predict_current(obj, ref)["held"]
        held = predict_current(obj, amps)["held"]
    except ExtruderError as e:
        raise ValueError(str(e))
    lo, hi = ref_held * (1. - CURRENT_STEP), ref_held * (1. + CURRENT_STEP)
    if not lo * (1. - 1e-9) <= held <= hi * (1. + 1e-9):
        raise ValueError(
            "for CURRENT %s A the driver would hold %.3f A, which is %.1f %% %s "
            "the %.3f A it holds for the run_current of printer.cfg (%s A); this "
            "test stays within %.0f %% (%.3f to %.3f A held)"
            % (_show(amps), held, 100. * abs(held / ref_held - 1.),
               "above" if held > ref_held else "below", ref_held, _show(ref),
               100. * CURRENT_STEP, lo, hi))
    if held > ref_held + 1e-6:
        if section.split()[0] not in UP_DRIVERS:
            raise ValueError("%s, so a current above the run_current of printer.cfg "
                             "is not set here" % UP_ONLY)
        dmax = driver_max_current(obj)
        if dmax is not None and (amps > dmax + 1e-9 or held > dmax + 1e-9):
            raise ValueError("CURRENT %s A is more than Klipper sets on this "
                             "driver (%.2f A)" % (_show(amps), dmax))
        mmax, motor = motor_rating(ml)
        if mmax is not None and held > mmax + 1e-9:
            raise ValueError("for CURRENT %s A the driver would hold %.3f A, above "
                             "the rated current of the motor%s (%.2f A)"
                             % (_show(amps), held, " " + motor if motor else "", mmax))
        top, why = _up_bound(ml, section, obj, ref)
        if top is not None and held > top + 1e-9:
            raise ValueError(why)
    return {"held": held, "ref": ref, "ref_held": ref_held}


def _thresholds(obj):
    """The speed-threshold registers as Klipper holds them."""
    from . import cfgsave
    return _fields(obj, tuple(f for f, _, _ in cfgsave.THRESHOLDS))


def threshold_speed(obj, stepper, tpwmthrs):
    """The stealthchop_threshold (mm/s) that makes Klipper write this
    TPWMTHRS: the inverse of Klipper's TMCtstepHelper (tmc.py: threshold =
    int(clock * step_dist / 2**mres / velocity + .5)), checked by computing
    it forwards again. None when it cannot be found."""
    try:
        mres = int(obj.fields.get_field("mres"))
        k = _clock(obj) * float(stepper.get_step_dist()) / (1 << mres)
        for digits in (3, 4, 5, 6):
            v = round(k / float(tpwmthrs), digits)
            if v > 0 and int(k / v + .5) == int(tpwmthrs):
                return v
    except Exception:
        logging.exception("MotionCal: working out the StealthChop threshold failed")
    return None


def mode_keep(ml, obj, section):
    """What has to be saved so that the driver keeps the mode it has now
    once [autotune_tmc extruder] no longer sets it: {"option", "value",
    "text"}, or None when printer.cfg already gives this mode (or the mode
    cannot be written as an option)."""
    raw = _fields(obj, MODE_REGS)
    g, on = gate_field(raw)
    if g is None:
        return None
    cfg = _num(s_tmc(ml, section).get("stealthchop_threshold"))
    opened = int(raw.get(g, 1 - on)) == on
    t = int(raw.get("tpwmthrs", 0) or 0)
    # what Klipper sets from the option as it stands (TMCStealthchopHelper)
    if cfg is None:
        cfg_open, cfg_t = False, SPREAD_MAX
    else:
        cfg_open, cfg_t = True, None
        try:
            _, st = _extruder(ml)
            k = _clock(obj) * float(st.get_step_dist()) / (1 << int(
                obj.fields.get_field("mres")))
            cfg_t = SPREAD_MAX if cfg <= 0. else max(0, min(SPREAD_MAX,
                                                            int(k / cfg + .5)))
        except Exception:
            cfg_t = None
    if opened == cfg_open and (not opened or t == cfg_t):
        return None
    mode = mode_of(raw)
    if mode == "stealth":
        return {"option": "stealthchop_threshold", "value": STEALTH_ALWAYS,
                "text": "StealthChop at every speed, as the driver runs now"}
    if mode == "spread":
        return {"option": "stealthchop_threshold", "value": 0,
                "text": "SpreadCycle while turning, as the driver runs now "
                        "(StealthChop only while standing still)"}
    try:
        v = threshold_speed(obj, _extruder(ml)[1], t)
    except ExtruderError:
        v = None
    if v is None:
        return None
    return {"option": "stealthchop_threshold", "value": v,
            "text": "StealthChop below %g mm/s of filament, as the driver runs now" % v}


def tune_times(st, can_stealth, has_ip, cp, geo, lim, flows, accel):
    """For the start dialog: how many sets of recordings a tune with the
    default boxes makes and how long it takes, and what each box adds, so
    that the dialog can show the time for what is ticked. stage_sets:
    {lever: {"normal" | "quick": [sets while searching (with the repeat of
    the starting settings), closing sets when the lever claims a gain]}};
    base_sets: the same for the starting settings alone; set_seconds:
    [one ordinary set, one closing set, the fixed part]. "times_why" is set
    when the flow rates cannot be run at all."""
    ncur = len(stage_current(st, cp))
    sets = sets_planned(st, can_stealth, DEFAULT_STAGES, False, has_ip)
    base_sets = sets_planned(st, can_stealth, (), False, has_ip)

    def adds(stage, quick):
        a = sets_planned(st, can_stealth, (stage,), quick, has_ip, currents=ncur)
        return [a[0] - base_sets[0], CLOSING_ROUNDS if a[1] else 0]
    out = {"stages_default": list(DEFAULT_STAGES), "measurements": sum(sets),
           "stage_sets": {s: {"normal": adds(s, False), "quick": adds(s, True)}
                          for s in STAGES},
           "base_sets": [base_sets[0], CLOSING_ROUNDS]}
    for key, long in (("seconds", False), ("seconds_long", True)):
        try:
            pts, cpts, _ = tune_points(geo, lim, flows, None, accel, long)
            zero = tune_seconds((0, 0), pts, cpts)
            out[key] = tune_seconds(sets, pts, cpts)
            out["set_" + key] = [tune_seconds((1, 0), pts, cpts) - zero,
                                 tune_seconds((0, 1), pts, cpts) - zero, zero]
        except ExtruderError as e:
            out[key] = None
            if not long:
                out["times_why"] = str(e)
    return out


def info(ml):
    """For the dashboard: can the two tests run, with what, and what stands
    in the way. Reads files (whether a result could be saved) only while the
    printer is idle; while busy the last answer is served again."""
    from . import exp_stealth, cfgsave
    busy = exp_stealth._busy(ml)
    last = getattr(ml, "_extruder_info", None)
    if busy and last is not None:
        return dict(last, held=True)
    out = {"label": LABEL, "held": False, "ok": False, "why": "",
           "tune": {"ok": False, "why": ""}, "refuse": [], "sensors": []}
    try:
        geo = geometry_of(ml)
        lim = limits_of(ml)
        line = line_of(ml)
    except ExtruderError as e:
        out["why"] = out["tune"]["why"] = str(e)
        return out
    s = _settings(ml)
    accel = min(ACCEL, lim["max_accel"])
    out.update(ok=True, geo=geo, limits=lim, line=line,
               spacing=spacing_table(geo, line["area"]),
               config={"rotation_distance": s.get("rotation_distance"),
                       "gear_ratio": gear_ratio(s.get("gear_ratio")),
                       "microsteps": geo["microsteps"],
                       "full_steps_per_rotation": geo["full_steps"],
                       "nozzle_diameter": s.get("nozzle_diameter"),
                       "filament_diameter": geo["filament_diameter"]},
               sensors=sensors(ml), refuse=refusals(ml),
               defaults={"flow_min": FLOW_RANGE[0], "flow_max": FLOW_RANGE[1],
                         "steps": FLOW_POINTS, "hold": HOLD, "tune_hold": TUNE_HOLD,
                         "hold_max": HOLD_MAX, "accel": accel, "layer": LAYER,
                         "long_factor": LONG_FACTOR,
                         "tune_long_factor": TUNE_LONG_FACTOR})
    temp, target, hlim = hot(ml)
    out["hotend"] = {"temperature": temp, "target": target, "limit": hlim}
    try:
        pl = plan_test(geo, lim)
        out["plan"] = {"points": len(pl["points"]), "seconds": pl["seconds"],
                       "flows": [p["flow"] for p in pl["points"]],
                       "rev_s": [pl["points"][0]["rev_s"], pl["points"][-1]["rev_s"]],
                       "skipped": pl["skipped"], "notes": pl["notes"]}
        try:
            out["plan"]["seconds_long"] = plan_test(geo, lim, long=True)["seconds"]
        except ExtruderError:
            out["plan"]["seconds_long"] = None
    except ExtruderError as e:
        out["ok"], out["why"] = False, str(e)
    ok, why, section, obj = tune_support(ml)
    tn = out["tune"] = {"ok": ok, "why": why, "section": section}
    if obj is not None:
        st = driver_state(ml, obj)
        raw = st.pop("raw")
        g, _ = gate_field(raw)
        tn.update(state=st, label=state_label(st), type=section.split()[0],
                  can_stealth=g is not None, can_interpolate=st["intpol"] is not None,
                  stands_in_stealth=stands_in_stealth(raw),
                  enable_pin=ml.has_enable_pin(NAME), autotune=_autotune(ml),
                  run_current_config=_num(s_tmc(ml, section).get("run_current")))
        tn["currents"] = current_plan(ml, section, obj, st["current"])
        tn["stages_default"] = list(DEFAULT_STAGES)
        if ok:
            flows, src = worst_flows(ml)
            tn.update(flows=flows, flows_from=src)
            tn.update(tune_times(st, g is not None, st["intpol"] is not None,
                                 tn["currents"], geo, lim, flows, accel))
            why = tn.pop("times_why", None)
            if why:
                tn.update(ok=False, why=why)
        tn["queued"] = next((i.get("values") for i in cfgsave.pending_load(ml.data_dir)
                             if i.get("key") == "extruder"), None)
        if not busy:
            tn.update(save_state(ml, section, obj))
    if not busy:
        ml._extruder_info = out
    return out


# options of [tmc.... extruder] a result can be saved to
def options_for(values):
    """{config option: value} for the values of a Use… request."""
    out = {}
    for f in CHOP:
        if values.get(f) is not None:
            out["driver_" + f] = int(values[f])
    if values.get("mode") in ("spread", "stealth"):
        out["stealthchop_threshold"] = STEALTH_ALWAYS if values["mode"] == "stealth" else 0
    if values.get("current") is not None:
        out["run_current"] = round(float(values["current"]), 3)
    if values.get("intpol") is not None:
        out["interpolate"] = "True" if int(values["intpol"]) else "False"
    return out


def save_state(ml, section, obj=None):
    """Whether a result could be saved, and what switching autotune off
    would change besides what is asked for."""
    from . import cfgsave
    out = {"can_save": True, "save_why": ""}
    if _autotune(ml):
        out["autotune_section"] = "autotune_tmc " + NAME
        if obj is not None:
            try:
                keep = mode_keep(ml, obj, section)
                th = cfgsave.threshold_changes(s_tmc(ml, section), _thresholds(obj))
                out["autotune_mode"] = keep
                # the StealthChop threshold is kept through the mode that is
                # saved; the others go back to what printer.cfg says
                out["autotune_thresholds"] = [t for t in th if t["field"] != "tpwmthrs"
                                              or keep is None]
            except Exception:
                logging.exception("MotionCal: reading what autotune set failed")
    return out


# ---------------------------------------------------------------------- commands
STAGES = LEVERS


def tune_points(geo, limits, flows, hold, accel, long=False):
    """(points, closing points, notes) of a tune. The closing rounds stay longer
    at speed (CLOSING_HOLD): the noise in a line falls with the time."""
    hold = TUNE_HOLD if hold is None else float(hold)
    if long:
        hold = min(hold * TUNE_LONG_FACTOR, HOLD_MAX)
    pts, skipped, notes = plan_points(geo, limits, list(flows)[:5], hold, accel)
    if not pts:
        raise ExtruderError("none of the flow rates can be run within the extruder's "
                            "own limits: " + "; ".join(
                                "%g mm3/s %s" % (s["flow"], s["why"]) for s in skipped))
    cpts = plan_points(geo, limits, [p["flow"] for p in pts],
                       min(hold * CLOSING_HOLD, HOLD_MAX), accel)[0]
    if len(cpts) != len(pts):
        cpts = pts
    return pts, cpts, notes


def _gfloat(gcmd, name, default=None, **kw):
    """gcmd.get_float that does not let nan or inf through (Klipper's own
    range checks pass nan; a nan that reaches a driver command ends in a
    shutdown instead of an error message)."""
    v = gcmd.get_float(name, default, **kw)
    if v is not None and not finite(float(v)):
        raise ExtruderError("%s takes a number (got %s)" % (name, gcmd.get(name, v)))
    return v


def parse_test(ml, gcmd, geo, limits):
    """Every option of MOTIONCAL_TEST_EXTRUDER, read and planned. Called
    before anything moves and again by the run."""
    lw = _gfloat(gcmd, "LINE_WIDTH", None, above=0.05, maxval=3.)
    lh = _gfloat(gcmd, "LAYER_HEIGHT", None, above=0.02, maxval=2.)
    plan = plan_test(
        geo, limits,
        _gfloat(gcmd, "FLOW_MIN", None, above=0.1, maxval=200.),
        _gfloat(gcmd, "FLOW_MAX", None, above=0.2, maxval=400.),
        gcmd.get_int("STEPS", None, minval=2, maxval=40),
        _gfloat(gcmd, "HOLD", None, minval=MIN_HOLD, maxval=HOLD_MAX),
        _gfloat(gcmd, "ACCEL", None, above=10.),
        bool(gcmd.get_int("LONG", 0, minval=0, maxval=1)))
    return {"plan": plan, "line": line_of(ml, lw, lh), "chips": ml._chips(gcmd)}


def parse_tune(ml, gcmd, geo, limits, section, obj):
    """Every option of MOTIONCAL_TUNE_EXTRUDER, read and planned."""
    quick = bool(gcmd.get_int("QUICK", 0, minval=0, maxval=1))
    long = bool(gcmd.get_int("LONG", 0, minval=0, maxval=1))
    # the mode and the run current are only tried when asked for
    stages = [s.strip().lower()
              for s in gcmd.get("STAGES", ",".join(DEFAULT_STAGES)).split(",")
              if s.strip()]
    if not stages or [s for s in stages if s not in STAGES]:
        raise ExtruderError("STAGES takes %s (without STAGES: %s)" % (
            ", ".join(STAGES), ", ".join(DEFAULT_STAGES)))
    stages = [s for s in STAGES if s in stages]
    req = gcmd.get("FLOWS", None)
    if req:
        try:
            flows, src = sorted(set(float(x) for x in req.split(","))), "FLOWS="
        except ValueError:
            flows = []
        if not flows or not all(finite(f) and f > 0. for f in flows):
            raise ExtruderError("FLOWS takes flow rates in mm3/s, such as 4,9,18")
    else:
        flows, src = worst_flows(ml)
    hold = _gfloat(gcmd, "HOLD", TUNE_HOLD, minval=MIN_HOLD, maxval=HOLD_MAX)
    accel = _gfloat(gcmd, "ACCEL", min(ACCEL, limits["max_accel"]), above=10.)
    pts, cpts, pnotes = tune_points(geo, limits, flows, hold, accel, long)
    user = gcmd.get("CANDIDATES", None)
    if user:
        now = _fields(obj, CHOP)
        user = parse_candidates(user, now.get("tbl", 2))
        # a candidate the tune would leave out is left out there with its
        # reason; when none is left, that is said before anything starts
        why = []
        for cnd in user:
            okc, w = chop_ok(section.split()[0], cnd, _clock(obj))
            if okc and not ml.has_enable_pin(NAME) and cnd["toff"] != now.get("toff"):
                okc, w = False, "toff cannot be tried on this driver (no enable pin)"
            if not okc:
                why.append("%d:%d:%d:%d %s" % (cnd["toff"], cnd["hstrt"], cnd["hend"],
                                               cnd["tbl"], w))
        if len(why) == len(user):
            raise ExtruderError("none of the CANDIDATES can be tried: " + "; ".join(why))
    currents = current_plan(ml, section, obj) if "current" in stages else None
    return {"quick": quick, "long": long, "stages": stages, "flows": flows,
            "flows_from": src, "hold": hold, "accel": accel, "points": pts,
            "closing_points": cpts, "user": user, "chips": ml._chips(gcmd),
            "notes": list(pnotes), "currents": currents}


def _passes(gcmd, e):
    """True for the errors a command may end with: Klipper prints those and
    carries on. Anything else would shut Klipper down."""
    from . import webapi
    return isinstance(e, (ExtruderError, webapi.Stopped, gcmd.error))


def precheck(ml, gcmd, tune=False):
    """Everything that refuses, before anything moves and before a run is
    started: the printer, the options and the plan. Returns True when the
    command may go on, False when it only printed what to confirm."""
    from . import exp_stealth
    exp_stealth.refuse_if_busy(ml, gcmd)
    try:
        _extruder(ml)
        geo, lim = geometry_of(ml), limits_of(ml)
        if tune:
            ok, why, section, obj = tune_support(ml)
            if not ok:
                raise ExtruderError(why)
            parse_tune(ml, gcmd, geo, lim, section, obj)
        else:
            parse_test(ml, gcmd, geo, lim)
        why = refusals(ml)
    except ExtruderError as e:
        raise gcmd.error("MotionCal: %s. Nothing moved" % e)
    except Exception as e:
        if isinstance(e, gcmd.error):
            raise
        logging.exception("MotionCal: checking the extruder test failed")
        raise gcmd.error("MotionCal: the extruder test could not be checked (%s: %s). "
                         "Nothing moved" % (type(e).__name__, e))
    if why:
        raise gcmd.error("MotionCal: refused: %s. Nothing moved" % "; ".join(why))
    if not gcmd.get_int("NO_FILAMENT", 0) or not gcmd.get_int("CONFIRM", 0):
        ml._msg(gcmd, "this test turns the extruder motor back and forth with the "
                "toolhead standing still at the middle of the bed. It runs cold and "
                "WITHOUT FILAMENT: take the filament out of the extruder, clear the "
                "bed, then repeat the command with NO_FILAMENT=1 CONFIRM=1")
        return False
    return True


class _Ctx:
    pass


def _enable(ml, on):
    """Switch the extruder motor on or off the way STEPPER_BUZZ does.
    Returns True when the state changed."""
    se = ml.printer.lookup_object("stepper_enable")
    if hasattr(se, "set_motors_enable"):
        return bool(se.set_motors_enable([NAME], on))
    th = ml._toolhead()
    el = se.lookup_enable(NAME)
    if el.is_motor_enabled() == on:
        return False
    th.dwell(0.1)
    t = th.get_last_move_time()
    (el.motor_enable if on else el.motor_disable)(t)
    th.dwell(0.1)
    return True


def _motion_sensors_off(ml, off):
    """A filament motion sensor follows the extruder's position and calls
    its runout action (usually PAUSE) when the motor turns and no filament
    moves, which is exactly what these tests do. Such sensors are switched
    off for the test and back on after it. `off` collects them as they are
    switched, so a failure half way still puts the first ones back."""
    for s in sensors(ml):
        if s["kind"] == "motion" and s["enabled"]:
            ml.gcode.run_script_from_command(
                "SET_FILAMENT_SENSOR SENSOR=%s ENABLE=0" % s["short"])
            off.append((s["name"], s["short"]))


def _motion_sensors_on(ml, names, meta):
    for n, short in names:
        try:
            ml.gcode.run_script_from_command(
                "SET_FILAMENT_SENSOR SENSOR=%s ENABLE=1" % short)
        except Exception:
            logging.exception("MotionCal: switching [%s] back on failed", n)
            meta["errors"].append("[%s] was not switched back on; send "
                                  "SET_FILAMENT_SENSOR SENSOR=%s ENABLE=1" % (n, short))


def _begin(ml, gcmd, meta, chips):
    """Checks repeated at the start of the run. Changes nothing."""
    why = refusals(ml)
    if why:
        raise ExtruderError("refused: " + "; ".join(why))
    c = _Ctx()
    c.th = ml._toolhead()
    c.ex, c.stepper = _extruder(ml)
    c.fm = ml.printer.lookup_object("force_move")
    c.chips = chips
    c.geo = geometry_of(ml)
    c.limits = limits_of(ml)
    c.phases = 4 * c.geo["microsteps"]
    c.th.wait_moves()
    sn = sensors(ml)
    c.motion = [x["name"] for x in sn if x["kind"] == "motion" and x["enabled"]]
    c.unchecked = [x["name"] for x in sn if x["kind"] == "other"]
    c.sensors_off = []
    c.did_enable = False
    return c


def _motor_on(ml, c):
    """The first thing a test changes; always called inside its try, whose
    end puts everything back."""
    _motion_sensors_off(ml, c.sensors_off)
    try:
        c.did_enable = _enable(ml, True)
    except Exception as e:
        if isinstance(e, ml.gcode.error if hasattr(ml.gcode, "error") else ()):
            raise
        logging.exception("MotionCal: switching the extruder motor on failed")
        raise ExtruderError("the extruder motor could not be switched on (%s: %s)"
                            % (type(e).__name__, e))
    c.th.dwell(0.2)
    c.th.wait_moves()
    # the driver's enable handler runs on Klipper's loop: give it its turn
    try:
        ml.reactor.pause(ml.reactor.monotonic() + 0.05)
    except Exception:
        pass


def _end(ml, c, meta):
    """Motor and sensors back as they were. Never raises."""
    try:
        c.th.wait_moves()
    except Exception:
        logging.exception("MotionCal: waiting for the extruder moves failed")
    if c.did_enable:
        try:
            _enable(ml, False)
        except Exception:
            logging.exception("MotionCal: switching the extruder motor off failed")
            meta["errors"].append("the extruder motor was left switched on; M84 "
                                  "switches the motors off")
    _motion_sensors_on(ml, c.sensors_off, meta)


def _positions(ml, stepper, t0, t1):
    """The motor's step position every GRID seconds between two print
    times, read from Klipper's step history a batch at a time."""
    import numpy as np
    pt = np.arange(t0, t1, GRID)
    pos = np.empty(len(pt), dtype=np.int64)
    for i0 in range(0, len(pt), 1000):
        for j in range(i0, min(i0 + 1000, len(pt))):
            pos[j] = stepper.get_past_mcu_position(pt[j])
        ml.settle(0.05)
    return pt, pos


def _record(ml, c, run_dir, name_fmt, info, p=None, seconds=None, save=True):
    """One recording: both strokes at point p (retract first, so the
    filament position never goes past where it started), or `seconds` of
    standstill. Returns {chip: arrays}."""
    import numpy as np
    from . import runs
    from .sensors import start_client
    th = c.th
    clients = []
    try:
        for n, o in c.chips:
            clients.append((n, start_client(o)))
        th.dwell(LEAD)
        if p is None:
            th.dwell(seconds)
        else:
            c.fm.manual_move(c.stepper, -p["dist"], p["speed"], p["accel"])
            th.dwell(GAP)
            c.fm.manual_move(c.stepper, p["dist"], p["speed"], p["accel"])
        th.dwell(LEAD)
    except BaseException:
        for _, cl in clients:           # do not leave a sensor recording
            try:
                cl.finish_measurements()
            except Exception:
                logging.exception("MotionCal: ending a recording failed")
        raise
    for _, cl in clients:
        cl.finish_measurements()
    th.wait_moves()
    if hasattr(th, "flush_step_generation"):
        th.flush_step_generation()
    out = {}
    for n, cl in clients:
        s = ml.offload(ml.samples_of, cl)
        if len(s) < 100:
            raise ExtruderError("no samples from [%s]" % n)
        arrays = {"t": s[:, 0], "xyz": s[:, 1:4].astype(np.float32)}
        if p is not None:
            arrays["pt"], arrays["pos"] = _positions(ml, c.stepper, s[0, 0], s[-1, 0])
        inf = dict(info, chip=n, phases=c.phases)
        if save:
            ml.offload(lambda a=arrays, n=n, inf=inf: runs.save_npz(
                os.path.join(run_dir, runs.RAW, name_fmt % n.replace(" ", "_")),
                a, inf))
        out[n] = (arrays, inf)
    return out


def _point_info(p, k):
    return {"kind": "point", "index": k, "flow": p["flow"], "speed": p["speed"],
            "rev_s": p["rev_s"], "ramp_t": p["ramp_t"], "hold": p["hold"],
            "steps_s": None}


def _unexpected(what, e):
    logging.exception("MotionCal: %s failed", what)
    return ExtruderError(
        "%s ended on an unexpected error (%s: %s). The motor and the sensors were "
        "put back as they were; the details are in klippy.log"
        % (what, type(e).__name__, e))


def _sensor_notes(ml, gcmd, c):
    for n in c.motion:
        ml._msg(gcmd, "[%s] is switched off for the test and back on after it (a "
                "motion sensor would report a runout while the motor turns without "
                "filament)" % n)
    for n in c.unchecked:
        ml._msg(gcmd, "[%s] is not checked by MotionCal: it cannot ask this kind of "
                "sensor whether filament is loaded" % n)


def run_test(ml, gcmd, run_dir, center, meta):
    """MOTIONCAL_TEST_EXTRUDER: vibration against flow. Changes nothing in
    the driver. Ends on nothing but a command error."""
    try:
        _run_test(ml, gcmd, run_dir, meta)
    except Exception as e:
        if _passes(gcmd, e):
            raise
        raise _unexpected("the extruder vibration test", e)


def _run_test(ml, gcmd, run_dir, meta):
    geo, lim = geometry_of(ml), limits_of(ml)
    o = parse_test(ml, gcmd, geo, lim)
    c = _begin(ml, gcmd, meta, o["chips"])
    plan, line = o["plan"], o["line"]
    section, obj = _driver(ml)
    ex = meta["extruder"] = {
        "label": LABEL, "geo": c.geo, "line": line, "limits": c.limits,
        "plan": plan, "config": {k: _settings(ml).get(k) for k in (
            "rotation_distance", "microsteps", "full_steps_per_rotation",
            "nozzle_diameter", "filament_diameter")},
        "driver": None, "sensors_off": c.motion, "sensors_unchecked": c.unchecked}
    if obj is not None:
        st = driver_state(ml, obj)
        st.pop("raw", None)
        ex["driver"] = dict(st, section=section, label=state_label(st))
    pts = plan["points"]
    ml._msg(gcmd, "extruder vibration test: %d flow rates from %.1f to %.1f "
            "mm3/s (%.2f to %.2f motor turns per second), %.1f s at speed each way, "
            "about %.0f s. One motor turn moves %.2f mm of filament; one electrical "
            "cycle is %.3f mm. No filament, no heating"
            % (len(pts), pts[0]["flow"], pts[-1]["flow"], pts[0]["rev_s"],
               pts[-1]["rev_s"], plan["hold"], plan["seconds"], c.geo["rev_mm"],
               c.geo["cycle_mm"]))
    for s in plan["skipped"]:
        ml._msg(gcmd, "%g mm3/s left out: %s" % (s["flow"], s["why"]))
    _sensor_notes(ml, gcmd, c)
    try:
        _motor_on(ml, c)
        _record(ml, c, run_dir, "ext_floor0_%s.npz", {"kind": "floor"},
                seconds=FLOOR_TIME)
        for k, p in enumerate(pts):
            ml._stop_point()
            ml.web.progress(k / float(len(pts)), "extruder at %.1f mm3/s" % p["flow"])
            inf = _point_info(p, k)
            inf["steps_s"] = p["speed"] / c.geo["step_dist"]
            _record(ml, c, run_dir, "ext_p%02d_%%s.npz" % k, inf, p=p)
            gcmd.respond_info("MotionCal: extruder %.1f mm3/s done (%d/%d)"
                              % (p["flow"], k + 1, len(pts)))
        _record(ml, c, run_dir, "ext_floor1_%s.npz", {"kind": "floor"},
                seconds=FLOOR_TIME)
    finally:
        _end(ml, c, meta)
        ex["after"] = ("the extruder motor was switched off again" if c.did_enable
                       else "the extruder motor was left on, as it was")


# ---- driver tune
def _set_field(ml, field, value):
    ml.gcode.run_script_from_command("SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                                     % (NAME, field, int(value)))


def _set_current(ml, amps, obj=None):
    """SET_TMC_CURRENT for the extruder. With `obj` the request is worked
    out first (predict_current): one the firmware would refuse, or shut
    Klipper down on, raises ExtruderError here and is never sent."""
    if not finite(amps) or amps <= 0.:
        raise ExtruderError("a run current must be a positive number (got %s)"
                            % (amps,))
    if obj is not None:
        predict_current(obj, amps)
    ml.gcode.run_script_from_command("SET_TMC_CURRENT STEPPER=%s CURRENT=%s"
                                     % (NAME, _amps(amps)))


def request_for(obj, held):
    """A request that gives exactly this held current, for a remembered
    state whose request is not known: the held value itself where the
    firmware's arithmetic returns it unchanged (stock Klipper), else the
    nearest whole-mA request above it that does (Kalico rounds down). The
    held value when none is found."""
    try:
        if abs(predict_current(obj, held)["held"] - held) <= 1e-6:
            return held
        k0 = int(math.ceil(held / CUR_GRID))
        for k in range(k0, int(math.ceil(held * 1.06 / CUR_GRID)) + 2):
            req = round(k * CUR_GRID, 3)
            try:
                if abs(predict_current(obj, req)["held"] - held) <= 1e-6:
                    return req
            except ExtruderError:
                continue
    except ExtruderError:
        pass
    return held


def _same_fields(have, want):
    return all(have.get(f) == int(v) for f, v in want.items())


def _current_to(ml, obj, want, force=False, rewrite=False):
    """Bring the run current to what a state asks for. Returns the driver
    fields (of CUR_FIELDS) it must then hold, or {} when the state says
    nothing about the current.

    A state the test remembered from the driver ("cur_raw", the starting
    settings and everything derived from them) goes back by what was
    ASKED for then, where the firmware keeps that ("cur_req", Kalico), and
    otherwise by what the driver held; a request made of a read-back can
    land one step lower (Kalico rounds GLOBALSCALER down). A step ("current"
    with or without "cur_held") is asked for as it is, after working out
    what the firmware makes of it. Either way the fields are compared and
    one that differs is written by itself."""
    cur = want.get("current")
    if cur is None:
        return {}
    have = _fields(obj, CUR_FIELDS)
    remembered = "cur_raw" in want
    if remembered:
        target = {f: int(v) for f, v in (want["cur_raw"] or {}).items()}
        ask = want.get("cur_req") or request_for(obj, cur)
        same_req = (want.get("cur_req") is None
                    or requested_current(obj) == want["cur_req"]) and (
            bool(target) or abs((_current(ml, obj) or 0.) - cur) <= 1e-6)
    else:
        target = predict_current(obj, cur)["raw"]
        ask, now_req = cur, requested_current(obj)
        same_req = now_req is None or abs(now_req - cur) <= 1e-9
    if force or rewrite or not (same_req and _same_fields(have, target)):
        try:
            _set_current(ml, ask, obj)
        except Exception:
            # a remembered state can still be written field by field; a
            # step cannot (nothing says what its fields would be)
            if not (remembered and target):
                raise
            logging.exception("MotionCal: the remembered run current could not "
                              "be asked for; its fields are written instead")
            # 0.44.0 (finding 22): both firmwares note the new value in
            # their record before sending it, so after a failed write the
            # record already "matches": every field is written regardless,
            # and a failure there is raised
            rewrite = True
        have = _fields(obj, CUR_FIELDS)
        for f in current_write_order(have, target):
            if f in target and f in have and (rewrite or have[f] != target[f]):
                _set_field(ml, f, target[f])
    return target


CUR_ORDER = ("current_range", "vsense", "globalscaler", "ihold", "irun")


def _current_weight(f, v):
    """A number that grows with the current a current field gives: vsense 1
    is the low range; GLOBALSCALER 0 means full scale (256)."""
    v = int(v)
    if f == "vsense":
        return -v
    if f == "globalscaler" and v == 0:
        return 256
    return v


def current_write_order(have, target):
    """The order to write the current fields in so that the current never
    goes above both the one before and the one asked for (0.44.1, audit S2
    "watch" item): first every field whose change lowers the current, then
    the ones that raise it."""
    down, up = [], []
    for f in CUR_ORDER:
        if f not in have or f not in target:
            continue
        if _current_weight(f, target[f]) > _current_weight(f, have[f]):
            up.append(f)
        else:
            down.append(f)
    return down + up


def _still(c):
    c.th.wait_moves()
    c.th.dwell(STANDSTILL)
    c.th.wait_moves()


def _mode_target(raw, want):
    """The mode registers a wanted state asks for, or {} when it says
    nothing about the mode. The starting state carries its own registers
    (raw_mode) and gets exactly those back."""
    if want.get("raw_mode"):
        return dict(want["raw_mode"])
    m = want.get("mode")
    if m in ("spread", "stealth"):
        return mode_fields(raw, m)
    if m is not None:
        raise ExtruderError("a speed threshold between StealthChop and SpreadCycle "
                            "can only be set back to the one that was there")
    return {}


def chop_write_order(now, want):
    """The order to write toff, hstrt, hend, tbl and intpol in (0.44.1,
    review R2-6): each SET_TMC_FIELD sends the whole CHOPCONF register, so
    the driver holds every mix on the way. hstrt and hend as in
    exp_tests.write_order (the one going down first: HSTRT+HEND stays within
    both ends); tbl before toff when toff goes to 1 (TOFF 1 needs its blank
    time first), after it otherwise (a shorter blank time only once toff has
    left 1)."""
    from .exp_tests import write_order
    now = now or {}
    pair = [f for f in write_order(now, {"hstrt": want.get("hstrt", now.get("hstrt", 0)),
                                         "hend": want.get("hend", now.get("hend", 0))})
            if f != "toff"]
    toff1 = want.get("toff") is not None and int(want["toff"]) == 1
    head = ["tbl", "toff"] if toff1 else ["toff"]
    tail = [] if toff1 else ["tbl"]
    return head + pair + tail + ["intpol"]


def apply_state(ml, c, obj, want, toff_ok=True, force=False):
    """Bring the driver to `want`, at standstill. What Klipper holds is read
    first and only what differs is written (everything with force). The
    result is read back and compared: when the driver does not hold what
    was asked, this raises instead of letting a measurement go on under a
    wrong name. The run current is compared field for field with what was
    worked out beforehand (_current_to). Returns the state as Klipper holds
    it afterwards."""
    _still(c)
    now = driver_state(ml, obj)
    raw = now["raw"]
    for f in chop_write_order(now, want):
        if want.get(f) is None or (f == "toff" and not toff_ok):
            continue
        if force or int(want[f]) != now.get(f):
            _set_field(ml, f, want[f])
    target = _mode_target(raw, want)
    # the speed threshold first, then the switch
    for f in sorted(target, key=lambda f: f != "tpwmthrs"):
        if f in raw and (force or raw[f] != int(target[f])):
            _set_field(ml, f, target[f])
    cur = want.get("current")
    cur_target = _current_to(ml, obj, want, force)
    c.th.dwell(STANDSTILL)
    c.th.wait_moves()
    st = driver_state(ml, obj)
    wrong = []
    for f in CHOP + ("intpol",):
        if want.get(f) is None or (f == "toff" and not toff_ok):
            continue
        if st.get(f) != int(want[f]):
            wrong.append("%s is %s, asked for %s" % (f, st.get(f), want[f]))
    for f, v in target.items():
        if f in st["raw"] and st["raw"][f] != int(v):
            wrong.append("%s is %s, asked for %s" % (f, st["raw"][f], v))
    if want.get("mode") is not None and st["mode"] != want["mode"]:
        wrong.append("the driver is in %s, asked for %s" % (
            MODE_NAME.get(st["mode"], st["mode"]), MODE_NAME.get(want["mode"])))
    for f, v in cur_target.items():
        if f in st["raw"] and st["raw"][f] != v:
            wrong.append("%s is %s, asked for %s" % (f, st["raw"][f], v))
    if cur is not None:
        got = st.get("current")
        # what the driver must hold was worked out before it was asked for
        held = want.get("cur_held")
        if held is None and "cur_raw" not in want:
            held = predict_current(obj, cur)["held"]
        if got is None or (held is not None and abs(got - held) > 1e-4):
            wrong.append("the run current is %s A, expected %.3f A for the request "
                         "%s A" % (got, held if held is not None else cur, _show(cur)))
    if wrong:
        raise ExtruderError("the extruder driver did not take a setting (%s)"
                            % "; ".join(wrong))
    st.pop("raw", None)
    return st


def _chip_asked(ml):
    try:
        return ml.printer.get_start_args().get("debugoutput") is None
    except Exception:
        return False


def chip_state(ml, obj):
    """The chopper and mode fields as the driver chip itself answers
    (CHOPCONF, GCONF), or None when it was not asked (Klipper's batch mode
    has no chip) or did not answer."""
    if not _chip_asked(ml):
        return None
    out, f = {}, obj.fields
    for reg, names in (("CHOPCONF", CHOP + ("intpol", "vsense")),
                       ("GCONF", ("en_spreadcycle", "en_pwm_mode"))):
        try:
            v = obj.mcu_tmc.get_register(reg)
        except Exception as e:
            logging.info("MotionCal: reading %s of the extruder driver failed: %s", reg, e)
            continue
        for n in names:
            if f.lookup_register(n, None) == reg:
                out[n] = int(f.get_field(n, v, reg))
    return out or None


def chip_status(ml, obj):
    """What the driver chip reports about itself at standstill (DRV_STATUS):
    {"stealth", "cs_actual"} as far as the driver has them, or None."""
    if not _chip_asked(ml):
        return None
    f, out = obj.fields, {}
    try:
        v = obj.mcu_tmc.get_register("DRV_STATUS")
    except Exception as e:
        logging.info("MotionCal: reading DRV_STATUS of the extruder driver failed: %s", e)
        return None
    for n in ("stealth", "cs_actual"):
        if f.lookup_register(n, None) == "DRV_STATUS":
            out[n] = int(f.get_field(n, v, "DRV_STATUS"))
    return out or None


def restore(ml, c, obj, base, raw, toff_ok):
    """Put every driver setting back and read it back. Each setting is
    written by itself, the run current and the mode first, and tried a
    second time when Klipper refuses; one that fails does not stop the
    others. Never raises. Returns (what could not be confirmed, how it was
    read back, what the chip reports at standstill)."""
    bad, steps = [], []
    # the fields the run current is made of, as they were
    craw = dict(base.get("cur_raw") or {f: raw[f] for f in CUR_FIELDS if f in raw})
    if base.get("current") is not None:
        # by what was asked for at the start (Kalico) or what the driver
        # held (stock Klipper), then field for field; nothing is written
        # when the driver already holds it
        back = dict(base, cur_raw=craw)
        # (0.44.0: a failed write of the current makes _current_to write
        # every field of it regardless of Klipper's record, finding 22)
        steps.append(("the run current", lambda: _current_to(ml, obj, back)))
    for f in sorted([f for f in MODE_REGS if f in raw], key=lambda f: f != "tpwmthrs"):
        steps.append((f, lambda f=f: _set_field(ml, f, raw[f])))
    try:
        held = _fields(obj, CHOP)
    except Exception:
        held = {}
    for f in chop_write_order(held, base):
        if base.get(f) is not None and (f != "toff" or toff_ok):
            steps.append((f, lambda f=f: _set_field(ml, f, base[f])))
    try:
        _still(c)
    except Exception:
        logging.exception("MotionCal: waiting before the restore failed")
    for name, write in steps:
        for attempt in (1, 2):
            try:
                write()
                break
            except Exception as e:
                logging.exception("MotionCal: putting %s back failed (try %d)",
                                  name, attempt)
                if attempt == 2:
                    bad.append("%s could not be written (%s)" % (name, e))
                else:
                    try:
                        c.th.dwell(STANDSTILL)
                    except Exception:
                        pass
    how, status = "Klipper's record of what it sent to the driver", None
    try:
        try:
            c.th.dwell(STANDSTILL)
            c.th.wait_moves()
        except Exception:
            logging.exception("MotionCal: waiting after the restore failed")
        now = driver_state(ml, obj)
        nraw = now.pop("raw")
        for f in CHOP + ("intpol",):
            if f == "toff" and not toff_ok:
                continue
            if base.get(f) is not None and now.get(f) != base[f]:
                bad.append("%s is %s, was %s" % (f, now.get(f), base[f]))
        was = dict(craw, **{f: raw[f] for f in MODE_REGS + CUR_FIELDS if f in raw})
        for f in MODE_REGS + CUR_FIELDS:
            if f in was and nraw.get(f) != was[f]:
                bad.append("%s is %s, was %s" % (f, nraw.get(f), was[f]))
        if base.get("current") is not None and (
                now.get("current") is None
                or abs(now["current"] - base["current"]) > 1e-6):
            bad.append("run current is %s A, was %.4f A" % (
                "%.4f" % now["current"] if now.get("current") is not None else None,
                base["current"]))
        if base.get("cur_req") is not None and now.get("cur_req") != base["cur_req"]:
            bad.append("Klipper's record of the requested run current is %s A, was "
                       "%s A" % (now.get("cur_req"), _amps(base["cur_req"])))
        chip = chip_state(ml, obj)
        if chip:
            how = ("the driver chip for the chopper settings and the mode switch "
                   "(CHOPCONF, GCONF); the run current and the speed threshold from "
                   "Klipper's record of what it sent, since the chip does not give "
                   "them back")
        for f, v in (chip or {}).items():
            want = raw.get(f) if f in ("en_spreadcycle", "en_pwm_mode", "vsense") \
                else base.get(f)
            if f == "toff" and not toff_ok:
                continue
            if want is not None and v != want:
                bad.append("the driver chip answers %s %s, it was %s" % (f, v, want))
        ds = chip_status(ml, obj)
        if ds:
            # information only: what DRV_STATUS shows at standstill has not
            # been compared with a real driver by MotionCal yet
            parts, odd = [], []
            if "stealth" in ds:
                parts.append("StealthChop" if ds["stealth"] else "SpreadCycle")
                if bool(ds["stealth"]) != stands_in_stealth(raw):
                    odd.append("the settings put back would have it stand in %s"
                               % ("StealthChop" if stands_in_stealth(raw)
                                  else "SpreadCycle"))
            if "cs_actual" in ds:
                parts.append("current scale %d" % ds["cs_actual"])
                lo, hi = sorted((raw.get("ihold", 0), raw.get("irun", 31)))
                if not lo <= ds["cs_actual"] <= hi:
                    odd.append("the settings put back are IHOLD %s and IRUN %s"
                               % (raw.get("ihold"), raw.get("irun")))
            status = "standing still, the driver chip reports %s%s" % (
                " and ".join(parts), ("; " + "; ".join(odd) + " (information "
                                      "only)") if odd else "")
    except Exception as e:
        logging.exception("MotionCal: reading the extruder driver back failed")
        bad.append("the driver could not be read back (%s)" % e)
    return bad, how, status


def _warm_up(ml, c, p):
    """StealthChop tunes itself while the motor turns (the driver
    datasheets' AT#2): after switching to it, turn WARM_FULLSTEPS full steps
    out and back before measuring, so the first recording is not taken
    while the driver is still learning."""
    d = WARM_FULLSTEPS * c.geo["step_dist"] * c.geo["microsteps"]
    if c.limits.get("max_dist"):
        d = min(d, c.limits["max_dist"])
    # at least one motor turn per second (60 RPM, the low end of the
    # datasheets' "typical" range for that tuning), within the extruder's limit
    v = min(c.limits["max_velocity"], max(p["speed"], c.geo["rev_mm"]))
    c.th.dwell(STANDSTILL)
    c.fm.manual_move(c.stepper, -d, v, p["accel"])
    c.th.dwell(0.25)        # standing at run current: the driver's AT#1
    c.fm.manual_move(c.stepper, d, v, p["accel"])
    c.th.dwell(0.25)


def _irun_min(dtype):
    from . import exp_stealth
    return (exp_stealth.DRIVERS.get(dtype) or {}).get("irun_min")


def run_tune(ml, gcmd, run_dir, center, meta):
    """MOTIONCAL_TUNE_EXTRUDER: driver settings compared by measurement.
    Every setting is put back at the end, on Stop and on failure, and the
    outcome of that is printed whatever happened. Ends on nothing but a
    command error."""
    try:
        _run_tune(ml, gcmd, run_dir, meta)
    except Exception as e:
        if _passes(gcmd, e):
            raise
        raise _unexpected("extruder driver tuning", e)


def _run_tune(ml, gcmd, run_dir, meta):
    ok, why, section, obj = tune_support(ml)
    if not ok:
        raise ExtruderError(why)
    geo, lim = geometry_of(ml), limits_of(ml)
    o = parse_tune(ml, gcmd, geo, lim, section, obj)
    c = _begin(ml, gcmd, meta, o["chips"])
    dtype = section.split()[0]
    pts, cpts, stages = o["points"], o["closing_points"], list(o["stages"])
    toff_ok = ml.has_enable_pin(NAME)
    notes = list(o["notes"])
    tn = meta["exttune"] = {
        "format": 2, "section": section, "driver": dtype, "flows":
        [p["flow"] for p in pts], "flows_from": o["flows_from"], "stages": stages,
        "measurements": [], "notes": notes, "geo": c.geo, "long": o["long"],
        "hold": pts[0]["hold"], "closing_hold": cpts[0]["hold"],
        "sensors_off": c.motion, "sensors_unchecked": c.unchecked, "levers": [],
        "currents": None, "ref": {}, "detect": {}, "unmeasurable": False,
        "restored": None}
    base = raw = None
    ref = {}
    box = {"k": 0, "total": 1}
    err = None

    def record_set(st, stage, role=None):
        """Apply a state and record every flow. {chip: [levels]} or None when
        the state is left out."""
        ml._stop_point()
        is_base = state_key(st) == state_key(base)
        if st.get("cur_pct") is None:
            now = apply_state(ml, c, obj, st, toff_ok)
        else:
            now = current_step(st)
            if now is None:
                return None
        if now["mode"] != "spread":
            irun = _fields(obj, ("irun",)).get("irun")
            low = _irun_min(dtype)
            if (not is_base and now["mode"] == "stealth" and irun is not None
                    and low and irun < low):
                notes.append("%s left out: StealthChop needs IRUN %d or more for its "
                             "own tuning, this current gives %d" % (
                                 state_label(dict(st, current=now["current"])),
                                 low, irun))
                return None
            _warm_up(ml, c, pts[-1])
        idx = box["k"]
        box["k"] += 1
        shown = {k: st.get(k) for k in ("mode", "intpol") + CHOP}
        shown["current"] = now.get("current")       # what the driver really has
        if st.get("cur_pct") is not None:
            shown.update(cur_pct=st["cur_pct"], asked_current=st["current"])
        tn["measurements"].append({"index": idx, "key": state_key(st), "stage": stage,
                                   "closing": role is not None, "role": role,
                                   "state": shown})
        ml.web.progress(min(.99, idx / float(box["total"])),
                        "extruder: " + state_label(shown))
        lv = {}
        for i, p in enumerate(cpts if role else pts):
            inf = _point_info(p, i)
            inf.update(steps_s=p["speed"] / c.geo["step_dist"], meas=idx,
                       key=state_key(st))
            got = _record(ml, c, run_dir, "exttune_m%03d_s%d_%%s.npz" % (idx, i),
                          inf, p=p)
            for chip, (arrays, ainf) in got.items():
                m = ml.offload(measure, arrays, ainf)
                m["index"] = i
                lv.setdefault(chip, []).append(m)
        return lv

    def current_step(st):
        """A step of the run-current lever. What the driver will hold for it
        was worked out before anything was written (current_plan) and lies
        inside the bounds; that is checked once more here, and apply_state
        compares the driver's fields with it afterwards. A step the driver
        does not take is left out with the reason, with the starting current
        back in the driver first. Returns the state as held, or None."""
        cp = tn["currents"] or {}
        held, rh, mmax = st["cur_held"], cp.get("ref_held"), cp.get("motor_max")
        name = "%+.1f %% (%.2f A)" % (st["cur_pct"], held)
        if not rh or abs(held / rh - 1.) > CURRENT_STEP + 1e-9 or (
                held > rh and mmax is not None and held > mmax + 1e-9):
            notes.append("run current %s left out: it is outside what this test "
                         "allows; nothing was written" % name)
            return None
        try:
            return apply_state(ml, c, obj, st, toff_ok)
        except ExtruderError as e:
            why = "the driver did not take it (%s)" % e
        apply_state(ml, c, obj, base, toff_ok)      # raises: the tune then ends
        notes.append("run current %s left out: %s" % (name, why))
        return None

    def score(lv, what):
        v = [line_score(lv.get(chip) or [], r) for chip, r in ref.items() if r]
        v = [x for x in v if x is not None]
        if not v:
            raise ExtruderError("no usable recording for %s" % what)
        return _mean(v)

    def begin():
        a = record_set(base, "baseline")
        b = record_set(base, "baseline")
        for chip in a:
            ref[chip] = seen_lines(a[chip]) & seen_lines(b.get(chip) or [])
            tn["ref"][chip] = sorted([i, k] for i, k in ref[chip])
            tn["detect"][chip] = _median([m.get("detect") for m in a[chip] + b[chip]
                                          if "error" not in m])
        if not any(ref.values()):
            raise Unmeasurable(NOT_MEASURABLE)
        return [score(a, "the settings at test time"),
                score(b, "the settings at test time")]

    def meas(st, stage, role):
        lv = record_set(st, stage, role)
        return None if lv is None else score(lv, state_label(st))

    try:
        _sensor_notes(ml, gcmd, c)
        _motor_on(ml, c)
        full = driver_state(ml, obj)
        raw = dict(full["raw"])
        base = _state_of(full)
        cp = None
        if "current" in stages:
            cp = tn["currents"] = current_plan(ml, section, obj, base["current"])
            notes.extend(w if w.startswith("the run") else "run current: " + w
                         for w in cp["left_out"])
            if base["current"] is None or not stage_current(base, cp):
                stages.remove("current")
        tn["baseline"] = plain(base)
        tn["baseline_raw"] = raw
        g, _ = gate_field(raw)
        if g is None and "mode" in stages:
            stages.remove("mode")
            notes.append("this driver has no StealthChop switch Klipper can set")
        if base["intpol"] is None and "interpolate" in stages:
            stages.remove("interpolate")
        if not toff_ok:
            notes.append("no enable pin (Klipper switches the driver with toff), so "
                         "toff stays as it is")
        sets = sets_planned(base, g is not None, stages, o["quick"],
                            base["intpol"] is not None, len(o["user"] or ()),
                            len(stage_current(base, cp or {})))
        box["total"] = sum(sets)
        tn["seconds"] = tune_seconds(sets, pts, cpts)
        ml._msg(gcmd, "extruder driver tuning: %s, each against the settings at test "
                "time. At most %d sets of recordings at %s mm3/s (%s), %.1f s at "
                "speed each way (%.1f s in the closing rounds), at most about %.0f "
                "min. At test time: %s. No filament, no heating; every setting is "
                "put back at the end"
                % (", ".join(LEVER_NAME[s].split(",")[0].lower() for s in stages)
                   or "nothing", sum(sets),
                   ", ".join("%g" % p["flow"] for p in pts), o["flows_from"],
                   pts[0]["hold"], cpts[0]["hold"], tn["seconds"] / 60.,
                   state_label(base)))
        if cp and "current" in stages:
            n = len(stage_current(base, cp))
            ml._msg(gcmd, "run current: %s %s tried, against the %.3f A the driver "
                    "holds for the set %s A (the driver has steps; never more than "
                    "%.0f %% away)%s%s"
                    % (steps_text(cp), "are" if n > 1 else "is", cp["ref_held"],
                       _show(cp["ref"]), 100. * CURRENT_STEP,
                       "" if cp.get("motor_max") or not cp.get("hi") else
                       ". MotionCal does not know this extruder's motor, so the "
                       "higher one is not checked against its rated current",
                       "".join(". " + w[0].upper() + w[1:] for w in cp["left_out"])))
        if base["mode"] == "mixed" and "mode" in stages:
            notes.append("at test time the driver switches from StealthChop to "
                         "SpreadCycle at a speed threshold; the test compares that "
                         "with StealthChop always and SpreadCycle always")
        _record(ml, c, run_dir, "exttune_floor0_%s.npz", {"kind": "floor"},
                seconds=FLOOR_TIME)
        res = tune_sequence(base, {
            "stages": stages, "quick": o["quick"], "can_stealth": g is not None,
            "toff_ok": toff_ok, "dtype": dtype, "clock": _clock(obj),
            "user": o["user"], "currents": cp},
            begin, meas)
        notes.extend(res["notes"])
        tn["levers"] = res["levers"]
        _record(ml, c, run_dir, "exttune_floor1_%s.npz", {"kind": "floor"},
                seconds=FLOOR_TIME)
    except Unmeasurable:
        tn["unmeasurable"] = True
    except BaseException as e:      # put back first, then pass it on
        err = e
    left = []
    try:
        if base is not None and raw is not None:
            left, how, status = restore(ml, c, obj, base, raw, toff_ok)
            tn["restored"] = not left
            tn["read_back"] = how
            tn["chip_status"] = status
            tn["after"] = (
                "every driver setting was put back: %s. Read back from %s%s"
                % (state_label(base), how, (". " + status[:1].upper() + status[1:])
                   if status else "") if not left else
                "NOT everything could be put back: %s. Restart Klipper to return "
                "to printer.cfg" % "; ".join(left))
            for b in left:
                meta["errors"].append("extruder driver not restored: %s; restart "
                                      "Klipper to return to printer.cfg" % b)
            if left:
                # 0.44.1: kept in the recovery list (Save refused, Discard
                # tries again), as the Use… path does
                from . import exp_stealth
                exp_stealth.note_undo_failed(
                    ml, "extruder", "extruder", "extruder driver settings",
                    {"key": "extruder", "kind": "extruder", "before": dict(base),
                     "title": "extruder driver settings"}, "; ".join(left))
        else:
            tn["after"] = "no driver setting had been changed"
        _end(ml, c, meta)
        ml._msg(gcmd, "extruder driver: %s" % tn["after"])
    except Exception:
        logging.exception("MotionCal: ending extruder driver tuning failed")
        left = left or ["the end of the test failed (see klippy.log)"]
    if left:
        raise ExtruderError(
            "the extruder driver was NOT put back completely: %s. Restart Klipper to "
            "return to printer.cfg%s" % ("; ".join(left), (
                " (the test had ended on: %s)" % err) if err is not None else ""))
    if err is not None:
        raise err
    if tn["unmeasurable"]:
        d = _median(list(tn["detect"].values()))
        ml._msg(gcmd, "extruder driver tuning: %s. With the settings at test time no "
                "vibration in time with the motor rose above the sensor's noise%s"
                % (NOT_MEASURABLE, " (about %.0f mm/s2 would be needed)" % d
                   if d else ""))


# ---------------------------------------------------------------------- Use…
def _apply_values(gcmd):
    v = {}
    for f in CHOP:
        x = gcmd.get_int(f.upper(), None, minval=0, maxval=15)
        if x is not None:
            v[f] = x
    m = gcmd.get("MODE", None)
    if m:
        m = m.strip().lower()
        m = {"spreadcycle": "spread", "stealthchop": "stealth"}.get(m, m)
        if m not in ("spread", "stealth"):
            raise ValueError("MODE takes spreadcycle or stealthchop")
        v["mode"] = m
    cur = gcmd.get_float("CURRENT", None, above=0., maxval=10.)
    if cur is not None:
        # nan passes Klipper's range checks; in a driver command it would
        # end in a shutdown
        if not finite(float(cur)) or cur <= 0.:
            raise ValueError("CURRENT takes a run current in A (got %s)"
                             % gcmd.get("CURRENT", cur))
        v["current"] = round(float(cur), 3)
    ip = gcmd.get_int("INTERPOLATE", None, minval=0, maxval=1)
    if ip is not None:
        v["intpol"] = ip
    if not v:
        raise ValueError("give at least one of TOFF= HSTRT= HEND= TBL= MODE= "
                         "CURRENT= INTERPOLATE=")
    return v


def _title(v):
    parts = []
    if "mode" in v:
        parts.append(MODE_NAME[v["mode"]])
    if "current" in v:
        parts.append("run current %.2f A" % v["current"])
    ch = ["%s %d" % (f, v[f]) for f in CHOP if f in v]
    if ch:
        parts.append(", ".join(ch))
    if "intpol" in v:
        parts.append("interpolation %s" % ("on" if v["intpol"] else "off"))
    return "extruder driver: " + "; ".join(parts)


def _waiting(ml):
    from . import cfgsave
    return next((i for i in cfgsave.pending_load(ml.data_dir)
                 if i.get("key") == "extruder"), None)


def _save_precheck(ml, values, will_save, at_off, before=None):
    """(section, object, autotune hits, at_off, mode to keep). `before`: the
    state the values will be laid on, when it is not the driver's present
    one (a waiting row is put back first). Raises ValueError."""
    from . import cfgsave
    ok, why, section, obj = tune_support(ml)
    if not ok:
        raise ValueError(why)
    full = driver_state(ml, obj)
    start = dict(full, **{k: v for k, v in (before or {}).items()
                          if k in CHOP + ("mode", "current", "intpol")})
    merged = dict(start, **{k: values[k] for k in CHOP if k in values})
    if "toff" not in values and not ml.has_enable_pin(NAME):
        # 0.44.0 (finding 22): on a driver without its own enable pin Klipper
        # switches the motor off by toff 0; a toff the request does not touch
        # is not judged by that live value but by the one printer.cfg gives
        # (Klipper's default 3)
        try:
            sect = (ml._settings_now() or {}).get(section.lower()) or {}
            cfg_toff = int(float(sect.get("driver_toff", 3)))
        except Exception:
            cfg_toff = 3
        if not 1 <= int(merged.get("toff") or 0) <= 15:
            merged["toff"] = cfg_toff if 1 <= cfg_toff <= 15 else 3
    try:
        check_chop(merged)
    except ExtruderError as e:
        raise ValueError(str(e))
    if any(k in values for k in CHOP):
        # the same rule the tune itself leaves rows out by
        okc, w = chop_ok(section.split()[0], merged, _clock(obj))
        if not okc:
            raise ValueError(w)
    if "mode" in values and gate_field(full["raw"])[0] is None:
        raise ValueError("this driver has no StealthChop switch")
    if "intpol" in values and full["intpol"] is None:
        raise ValueError("this driver has no interpolation switch")
    if "current" in values:
        # decided by what the driver would hold for it, before anything is
        # written: within CURRENT_STEP of what it holds for the run_current
        # of printer.cfg, and upwards with the limits of the tune itself
        current_check(ml, section, obj, values["current"])
    at = _autotune(ml)
    if at_off and not at:
        at_off = False
    if will_save and at and not at_off:
        raise ValueError("[autotune_tmc %s] would set the driver again at the next "
                         "start, so a saved tune would be lost. Add AUTOTUNE_OFF=1 to "
                         "switch it off for the extruder, or remove that section "
                         "yourself" % NAME)
    hits = (cfgsave.find_section(ml._config_files(), "autotune_tmc " + NAME)
            if at_off else [])
    if at_off and not hits:
        raise ValueError("[autotune_tmc %s] is loaded but MotionCal could not find it "
                         "in printer.cfg or its included files" % NAME)
    keep = mode_keep(ml, obj, section) if at_off and "mode" not in values else None
    if will_save:
        # a line in an included file that MotionCal cannot (or may not yet)
        # move out of the way: the shared check says where and why
        opts = sorted(set(options_for(values)) | set([keep["option"]] if keep else []))
        clash = ml._in_includes(ml._config_files(), section, opts)
        if clash:
            raise ValueError("cannot be saved as it stands: %s" % "; ".join(clash))
    return section, obj, hits, at_off, keep


def _put(ml, obj, before, toff_ok):
    """Set the driver to a remembered state, every part of it, and read it
    back. Raises ValueError naming what is not as it was."""
    c = _Ctx()
    c.th = ml._toolhead()
    raw = dict(before.get("raw_mode") or {})
    if not raw and before.get("mode") in ("spread", "stealth"):
        raw = mode_fields(_fields(obj, MODE_REGS), before["mode"])
    bad, _, _ = restore(ml, c, obj, before, raw, toff_ok)
    if bad:
        raise ValueError("the extruder driver is not back to what it was: %s"
                         % "; ".join(bad))


def apply(ml, gcmd):
    """MOTIONCAL_EXTRUDER_APPLY [TOFF= HSTRT= HEND= TBL=] [MODE=spreadcycle|
    stealthchop] [CURRENT=] [INTERPOLATE=0|1] [QUEUE=1|SAVE=1]
    [AUTOTUNE_OFF=1]. Sets what is given in the driver now and reads it
    back; QUEUE=1 puts it on the waiting list, SAVE=1 saves now. A row
    already waiting is put back first, so the driver holds the starting
    settings plus this request and nothing left over from the earlier one."""
    try:
        _apply(ml, gcmd)
    except Exception as e:
        if isinstance(e, gcmd.error):
            raise
        logging.exception("MotionCal: MOTIONCAL_EXTRUDER_APPLY failed")
        raise gcmd.error("MotionCal: the extruder driver settings could not be "
                         "handled (%s: %s); a Klipper restart returns the driver to "
                         "printer.cfg" % (type(e).__name__, e))


def _apply(ml, gcmd):
    from . import cfgsave
    ml._apply_guard(gcmd)
    save = bool(gcmd.get_int("SAVE", 0))
    queue = bool(gcmd.get_int("QUEUE", 0)) and not save
    at_off = bool(gcmd.get_int("AUTOTUNE_OFF", 0))
    if at_off and not (save or queue):
        raise gcmd.error("MotionCal: AUTOTUNE_OFF=1 needs SAVE=1 or QUEUE=1 "
                         "(Klipper has to restart without autotune)")
    old = _waiting(ml)
    try:
        values = _apply_values(gcmd)
        section, obj, hits, at_off, keep = _save_precheck(
            ml, values, save or queue, at_off, (old or {}).get("before"))
    except ValueError as e:
        raise gcmd.error("MotionCal: %s; nothing changed" % e)
    title = _title(values) + ("; TMC autotune off" if at_off else "")
    rec = cfgsave.begin(ml.data_dir, "extruder", gcmd.get("REQ", ""), {}, save, title,
                        ["TMC autotune switched off for the extruder"]
                        if save and at_off else [])

    def fail(message):
        cfgsave.finish(ml.data_dir, rec, cfgsave.FAILED, (), message)
        ml._cfg_cache = None
        return gcmd.error("MotionCal: extruder driver settings NOT %s. %s" % (
            "saved" if save else "changed", message))

    c = _Ctx()
    c.th = ml._toolhead()
    toff_ok = ml.has_enable_pin(NAME)
    if old:
        # the row that is waiting goes back completely first
        try:
            _put(ml, obj, old.get("before") or {}, toff_ok)
        except ValueError as e:
            raise fail("The setting that was waiting (%s) could not be put back "
                       "first: %s. Nothing else was changed; a Klipper restart "
                       "returns the driver to printer.cfg." % (old.get("title"), e))
        ml._msg(gcmd, "put back first: %s" % (old.get("title") or "the waiting "
                                              "extruder setting"))
        # 0.44.0: taken off the list in every case (the waiting list now
        # merges two entries of one key, finding 26; this one is no longer
        # in the driver, so it must not be merged into the new one)
        cfgsave.pending_store(ml.data_dir, [
            i for i in cfgsave.pending_load(ml.data_dir)
            if i.get("key") != "extruder"])
        ml._pending_cache = None
        if not queue:
            ml._msg(gcmd, "it was taken off the waiting list")
    full = driver_state(ml, obj)
    before = _state_of(full)
    if "toff" in values and not toff_ok and not (save or queue) \
            and values["toff"] != before.get("toff"):
        raise fail("The extruder driver has no enable pin (Klipper switches it with "
                   "toff), so a new toff can only be saved, not tried until restart.")

    def undo(why):
        try:
            _put(ml, obj, before, toff_ok)
            return fail("%s The driver was set back to what it was." % why)
        except Exception as e:
            # 0.44.1 (review R2-5): kept in the recovery list (Save refused,
            # Discard tries again, the dashboard shows it)
            from . import exp_stealth
            t = "extruder driver settings"
            return fail("%s Setting the driver back failed too.%s" % (
                why, exp_stealth.note_undo_failed(
                    ml, "extruder", "extruder", t,
                    {"key": "extruder", "kind": "extruder", "before": dict(before),
                     "title": t}, str(e))))

    try:
        now = apply_state(ml, c, obj, dict(values), toff_ok)
    except ExtruderError as e:
        raise undo("%s." % (str(e)[:1].upper() + str(e)[1:]))
    except Exception as e:
        raise undo("Klipper refused the setting: %s." % e)
    low = _irun_min(section.split()[0])
    irun = _fields(obj, ("irun",)).get("irun")
    if now["mode"] == "stealth" and low and irun is not None and irun < low and (
            "mode" in values or "current" in values):
        raise undo("StealthChop needs IRUN %d or more for its own tuning; this run "
                   "current gives %d." % (low, irun))
    live = {section: options_for(values)}
    # 0.44.1 (review R2-2): what was tried and what is kept, for a later
    # save with TMC autotune switched off (motioncal.py _autotune_base)
    try:
        from . import exp_stealth
        chop = [f for f in CHOP if f in values]
        exp_stealth.note_driver_change(
            ml, NAME, {f: before.get(f) for f in chop},
            ml._live_driver(obj.fields, s_tmc(ml, section)) if (save or queue)
            else {}, chop, save or queue)
    except Exception:
        logging.exception("MotionCal: noting the extruder driver change failed")
    ml._msg(gcmd, "%s now (as Klipper holds it for the driver)" % title)
    # a current is held against what printer.cfg gives, not against what
    # happened to be in the driver: back at the configured one warns of nothing
    seen, ref_held = dict(values), None
    if "current" in values:
        try:
            ref_held = current_check(ml, section, obj, values["current"])["ref_held"]
        except ValueError:
            pass
        if now.get("current") is not None:
            seen["current"] = now["current"]
    for w in cautions(seen, {"current": ref_held}, motor_rating(ml)[0] is not None):
        if w == SPREAD_SAVED:
            continue
        ml._msg(gcmd, w)
    if values.get("mode") == "stealth":
        ml._msg(gcmd, NOTE_STEALTH_KLIPPER)
    if "current" in values and now.get("current") is not None \
            and abs(now["current"] - values["current"]) > 2e-3:
        ml._msg(gcmd, "the driver sets the current in steps: it holds %.3f A for "
                "the %.3f A asked" % (now["current"], values["current"]))
    if values.get("mode") == "spread":
        ml._msg(gcmd, SPREAD_SAVED)
    if at_off:
        # what switching autotune off does besides what was asked
        if keep:
            ml._msg(gcmd, "kept with autotune off: %s (%s: %s)"
                    % (keep["text"], keep["option"], keep["value"]))
        for t in save_state(ml, section, obj).get("autotune_thresholds") or []:
            ml._msg(gcmd, "NOT kept with autotune off: %s (%s is %s now). It comes "
                    "from printer.cfg again, where %s is not set, so it switches off"
                    % (t["what"], t["field"].upper(), t["live"], t["option"]))
    if not save:
        if queue:
            cfgsave.pending_add(ml.data_dir, {
                "key": "extruder", "kind": "extruder", "stepper": NAME,
                "section": section, "values": values, "before": before,
                "want": dict(live, **({section: dict(live[section], **{
                    keep["option"]: keep["value"]})} if keep else {})),
                "autotune_off": at_off, "title": title})
            ml._pending_cache = None
        cfgsave.finish(ml.data_dir, rec, cfgsave.APPLIED, now=live, queued=queue)
        ml._cfg_cache = None
        ml._msg(gcmd, "in use now and waiting to be saved" if queue
                else "applied until the next restart (not saved)")
        return
    try:
        sec, want, backup = commit(ml, {"values": values, "autotune_off": at_off})
    except ValueError as e:
        raise fail("%s. Nothing was saved." % (str(e)[:1].upper() + str(e)[1:]))
    if backup:
        ml._msg(gcmd, "[autotune_tmc %s] commented out in %s (copy kept in %s)"
                % (NAME, os.path.basename(backup[1]), backup[0]))
    cfgsave.finish(ml.data_dir, rec, cfgsave.SAVING, want={sec: want},
                   backup=backup[0] if backup else None,
                   backups=[backup[0]] if backup else [])
    ml._cfg_cache = None
    ml._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts" % title)
    try:
        from . import incsave       # an included file's value is written there
        incsave.commit(ml, gcmd)
    except Exception as e:
        raise fail("SAVE_CONFIG refused: %s.%s The setting is in use until the next "
                   "restart." % (e, _put_back_text(ml, backup)))


def _put_back_text(ml, backup):
    """Put the commented-out autotune section back (ml._restore, which
    returns the files it could not put back as (path, copy) pairs) and say
    truthfully how it went, in the words the Klipper part uses: "" without a
    backup."""
    if not backup:
        return ""
    try:
        failed = ml._restore([backup]) or []
    except Exception:
        logging.exception("MotionCal: putting autotune back failed")
        failed = [(backup[1], backup[0])]
    if not failed:
        return " Autotune was put back as it was."
    return (" Autotune could NOT be put back in %s. Before restarting Klipper, "
            "copy %s." % (", ".join(os.path.basename(p) for p, _ in failed),
                          "; ".join("%s over %s" % (b, p) for p, b in failed)))


def commit(ml, item):
    """Hand one waiting item's values to SAVE_CONFIG. Returns (section,
    {option: value}, (backup, path) or None); raises ValueError.

    When [autotune_tmc extruder] is switched off with it, what autotune had
    set is kept as far as printer.cfg can say it: every driver_* field, and
    the mode the driver runs in now (stealthchop_threshold). Its other speed
    thresholds (CoolStep, high-speed mode) are not kept; the dashboard
    lists them before the save."""
    from . import cfgsave
    values = item["values"]
    section, obj, hits, at_off, keep = _save_precheck(ml, values, True,
                                                      item.get("autotune_off"))
    want = {}
    if hits:
        sec = s_tmc(ml, section)
        live = ml._live_driver(obj.fields, sec)
        tuned = {f: values[f] for f in CHOP if f in values}
        # 0.44.1 (review R2-2, as motioncal.py _driver_commit): the other
        # driver fields are saved as they were before any try, and the save
        # is refused when a try changed them since
        stale = getattr(ml, "_autotune_stale", None)
        if callable(stale):
            why = stale({"kind": "driver", "autotune_off": True, "stepper": NAME,
                         "tuned": tuned})
            if why:
                raise ValueError("%s: %s. Restart Klipper to undo the tries (or put "
                                 "them back by hand), then save again"
                                 % (NAME, why[0]))
        base = getattr(ml, "_autotune_base", None)
        if callable(base):
            live = dict(live, **base(NAME, tuned))
        want.update(cfgsave.driver_plan(sec, live, tuned, True))
        if keep:
            want[keep["option"]] = keep["value"]
    want.update(options_for(values))
    backup = None
    if hits:
        # 0.44.0 (findings 5, 6; helper A): every copy is commented out and the
        # section leaves the SAVE_CONFIG block too (motioncal.py _autotune_off)
        off = getattr(ml, "_autotune_off", None)
        if off is not None:
            backup = off("autotune_tmc " + NAME, hits)
        else:                       # a stand-in without it (tests)
            path, first, end = hits[0]
            backup = (cfgsave.comment_out(path, first, end, os.path.join(
                ml.data_dir, cfgsave.BACKUPS)), path)
    from . import incsave
    cfg = incsave.stage(ml)
    for opt, v in want.items():
        cfg.set(section, opt, str(v))
    if "current" in values:
        # a current saved above the configured one is remembered, so that the
        # next tune does not go another step up from it
        was = _num(s_tmc(ml, section).get("run_current"))
        try:
            if was and predict_current(obj, values["current"])["held"] > \
                    predict_current(obj, was)["held"] + 1e-6:
                _note_origin(ml, section, was, values["current"])
        except ExtruderError:
            pass
    return section, want, backup


def put_back(ml, item):
    """Undo a waiting item: the driver goes back, in every setting, to what
    it held before the first Use…, and that is read back. Raises ValueError
    when it is not confirmed."""
    ok, why, section, obj = tune_support(ml)
    if not ok:
        raise ValueError(why)
    b = dict(item.get("before") or {})
    if not b:
        raise ValueError("the earlier settings are unknown")
    try:
        _put(ml, obj, b, ml.has_enable_pin(NAME))
    except ValueError:
        raise
    except Exception as e:
        logging.exception("MotionCal: putting the extruder driver back failed")
        raise ValueError("%s: %s" % (type(e).__name__, e))
