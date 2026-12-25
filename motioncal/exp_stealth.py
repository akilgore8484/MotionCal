"""StealthChop self-tuning (experimental, 0.40.0).

A Trinamic driver in StealthChop tunes itself: an offset while the motor
stands still at run current ("AT#1") and a gradient while it turns at a
medium speed ("AT#2"). After every power-up it starts again from the two
starting values PWM_OFS and PWM_GRAD and has to learn both anew. This test
lets the driver do that tuning under the conditions its datasheet states,
reads back what it learned (PWM_OFS_AUTO, PWM_GRAD_AUTO), repeats it, and
offers the result as the starting values for printer.cfg
(driver_PWM_OFS / driver_PWM_GRAD), so the driver starts tuned.

Every number below was read in these documents on 2026-12-21:

* TMC2209 datasheet rev. 1.09: section 6.1 "Automatic Tuning" (AT#1, AT#2),
  6.3.1 (lower current limit, IRUN range), 5.2 (TPOWERDOWN), 5.5 (registers)
* TMC2225 datasheet rev. 1.15 (Klipper's tmc2208 section covers TMC2208,
  TMC2224 and TMC2225): sections 6.1, 6.3.1, 5.2, 5.4
* TMC2160A datasheet rev. 1.10 (Klipper's tmc5160 section covers TMC5160
  and TMC2160): sections 6.1, 6.3.1, 5.3. The TMC5160's own sheet could not
  be read past its register chapter in this session; its TPOWERDOWN note
  (rev. 1.03) is the same.
* TMC2240 datasheet: "Automatic Tuning" with Table 10, the lower current
  limit, and the PWMCONF / PWM_SCALE / PWM_AUTO register descriptions

What they say, all four alike unless noted:

* AT#1: motor at standstill with the actual current equal to the run
  current; with standstill current reduction an initial step pulse brings
  the driver back to run current. Duration at most 2^20 + 2*2^18 clock
  cycles (at most 130 ms on the internal clock). TPOWERDOWN must be 2 or
  more for it.
* AT#2: move at a speed where back EMF is significant and the full run
  current is still reached:
      1.5 * PWM_OFS_AUTO * (IRUN+1)/32 < PWM_SCALE_SUM
                                       < 4 * PWM_OFS_AUTO * (IRUN+1)/32
  and PWM_SCALE_SUM < 255. "A typical range is 60-300 RPM." The gradient
  changes by 1 per 8 full steps; "up to 400 fullsteps" for a typical motor
  from the default starting value. PWM_SCALE_AUTO going down to zero during
  the constant-speed part shows the tuning has settled.
* The results "can be read out in order to determine a default / power up
  setting for PWM_GRAD and PWM_OFS" (PWM_AUTO register description).
* Changing the supply voltage (and VREF on TMC22xx, GLOBALSCALER on
  TMC5160/TMC2240) invalidates the result.
* The current must not be too low for the regulator: IRUN 8 or more
  (TMC2209: "in the range 8 to 31"; TMC2160A and TMC2240: below 8 does not
  work with automatic tuning; TMC2225: not below 6), and the run current
  must be at least  tBLANK * fPWM * VM / R_coil  (5 ohm, 24 V, TBL=1,
  PWM_FREQ=0 gives 225 mA).

MotionCal's own choices, not from a datasheet, are marked "own choice".

The planning and judging functions are pure (unit tested); the part that
moves the printer and talks to the driver is at the end.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging
import math

LABEL = ""           # the key stays in results, meta and info so that readers of
                     # older data keep working; from 0.40.3 on it is always empty

AT1_CLOCKS = 2 ** 20 + 2 * 2 ** 18      # longest AT#1, in driver clock cycles
RPM_BAND = (60.0, 300.0)                # "typical range" for AT#2
FULLSTEPS_PER_COUNT = 8                 # full steps per change of 1 of the gradient
FULLSTEPS_TYPICAL = 400                 # "up to 400 fullsteps" from the default
TPOWERDOWN_MIN = 2

# own choices
RPM_TARGET = math.sqrt(RPM_BAND[0] * RPM_BAND[1])   # middle of the band (134 RPM)
CRUISE_FULLSTEPS = 600      # per round at least: 1.5 x the datasheets' 400
MIN_PASS_FULLSTEPS = 48     # a pass shorter than this tunes too little to count
MAX_PASSES = 10
THRESHOLD_MARGIN = 0.8      # stay this far below the StealthChop speed threshold
RPM_FLOOR = 15.0            # below a quarter of the band's low end: not attempted
# Gentle acceleration for the tuning passes. Each round puts the gradient
# back to the printer.cfg value, so its first pass starts like the first move
# after power-up, before the driver has learned anything. The TMC2209 sheet
# (section 6.1) names no other way to restart the learning than power-up or
# pwm_autograd, and says high acceleration during AT#2 asks for a faster
# regulator (PWM_REG): so the passes accelerate slowly instead.
XY_ACCEL = 1000.0
Z_ACCEL = 50.0
TPWMTHRS_MAX = 0xfffff      # what Klipper writes for stealthchop_threshold: 0
QUEUED_WINDOW = 2.0         # s: a command starting this soon after a test waited behind it
XY_MARGIN = 10.0            # mm kept free at each end of X/Y travel
Z_MARGIN = 5.0
OFS_SPREAD = (3, 0.08)      # rounds agree when max-min <= max(counts, share of median)
GRAD_SPREAD = (3, 0.15)

# Klipper config section -> what its datasheet says
DRIVERS = {
    "tmc2208": {"chips": "TMC2208, TMC2224, TMC2225", "irun_min": 6,
                "source": "TMC2225 datasheet rev. 1.15, sections 6.1 and 6.3.1"},
    "tmc2209": {"chips": "TMC2209, TMC2226", "irun_min": 8,
                "source": "TMC2209 datasheet rev. 1.09, sections 6.1 and 6.3.1"},
    "tmc5160": {"chips": "TMC5160, TMC2160", "irun_min": 8,
                "source": "TMC2160A datasheet rev. 1.10, sections 6.1 and 6.3.1"},
    "tmc2240": {"chips": "TMC2240", "irun_min": 8,
                "source": "TMC2240 datasheet, Automatic Tuning (Table 10)"},
}
# drivers the test cannot serve, with the reason shown next to the greyed-out
# entry. From Klipper's own driver modules (which registers and options they
# have), checked in stock Klipper 9ef7a5b and Kalico.
UNSUPPORTED = {
    "tmc2130": "the TMC2130 has the first StealthChop, without the registers "
               "(PWM_OFS_AUTO, PWM_GRAD_AUTO) the tuning result is read from",
    "tmc5262": "Klipper's tmc5262 section has no StealthChop options and keeps "
               "the driver in SpreadCycle",
    "tmc2660": "the TMC2660 has no StealthChop",
}
NEEDED_FIELDS = ("pwm_ofs_auto", "pwm_grad_auto", "pwm_ofs", "pwm_grad",
                 "pwm_autoscale", "pwm_autograd")

# blank time in clock cycles and PWM frequency as a share of the clock, only
# the combinations read in a datasheet: TBL=1 and PWM_FREQ=0 are the worked
# example of all four sheets; the full tables are from the TMC2160A sheet
# (section 6.3.1 and Table 6.1) and are used for the tmc5160 section only.
TBL_CLOCKS = {"tmc5160": {0: 16, 1: 24, 2: 36, 3: 54}}
TBL_CLOCKS_COMMON = {1: 24}
PWM_FREQ_DIV = {"tmc5160": {0: 1024, 1: 683, 2: 512, 3: 410}}
PWM_FREQ_DIV_COMMON = {0: 1024}


class StealthError(Exception):
    pass


# ------------------------------------------------------------------ pure parts
def prefix(section):
    return str(section or "").split()[0].lower() if section else ""


def support(section, field_names):
    """(True, source) when the driver of this config section can be tuned
    and read back, else (False, reason). field_names: the register fields
    Klipper's module for the driver knows."""
    p = prefix(section)
    if not p:
        return False, "no Trinamic driver section for this motor"
    if p in UNSUPPORTED:
        return False, UNSUPPORTED[p]
    missing = [f for f in NEEDED_FIELDS if f not in field_names]
    if p not in DRIVERS or missing:
        return False, ("Klipper's %s section lacks %s, which this test reads or "
                       "sets" % (p, ", ".join(missing) or "the StealthChop tuning registers"))
    return True, DRIVERS[p]["source"]


def at1_seconds(f_clk):
    """Longest AT#1 at this driver clock (131 ms at 12 MHz)."""
    return AT1_CLOCKS / float(f_clk or 12e6)


def at1_hold(f_clk):
    """How long the motor is left standing for AT#1: twice the longest
    duration plus 0.1 s for the last steps to arrive (own choice)."""
    return 2. * at1_seconds(f_clk) + 0.1


def threshold_speed(tpwmthrs, f_clk, step_dist, mres):
    """Motor speed (mm/s of the stepper's own travel) below which the driver
    is in StealthChop, from the TPWMTHRS register the way Klipper computes
    it (tmc.TMCtstepHelper). inf: StealthChop at every speed."""
    if not tpwmthrs:
        return float("inf")
    return float(f_clk or 12e6) * step_dist / (1 << int(mres)) / float(tpwmthrs)


def mode(fields, f_clk, step_dist):
    """fields: register field -> value as Klipper holds them. Returns
    {"stealthchop": bool, "below": speed limit of StealthChop or None, "why"}"""
    if "en_pwm_mode" in fields:
        on = bool(fields.get("en_pwm_mode"))
    elif "en_spreadcycle" in fields:
        on = not fields.get("en_spreadcycle")
    else:
        return {"stealthchop": False, "below": None,
                "why": "the driver has no StealthChop switch"}
    if not on:
        return {"stealthchop": False, "below": None,
                "why": "this motor runs SpreadCycle; nothing to tune"}
    if int(fields.get("tpwmthrs", 0) or 0) >= TPWMTHRS_MAX:
        # stealthchop_threshold: 0. The StealthChop switch is on, but the
        # speed up to which it applies is zero: the motor only stands in
        # StealthChop and turns in SpreadCycle.
        return {"stealthchop": False, "below": None,
                "why": "this motor runs SpreadCycle (stealthchop_threshold is 0, so "
                       "StealthChop only holds it at standstill); nothing to tune"}
    v = threshold_speed(fields.get("tpwmthrs", 0), f_clk, step_dist,
                        fields.get("mres", 0))
    return {"stealthchop": True, "below": None if math.isinf(v) else v, "why": ""}


def geometry(step_dist, microsteps, full_steps_per_rotation):
    """mm of the stepper's own travel per full step and per motor turn."""
    fs = float(step_dist) * int(microsteps)
    return {"fullstep_mm": fs, "rev_mm": fs * int(full_steps_per_rotation)}


def plan(step_dist, microsteps, full_steps_per_rotation, speed_cap, room_mm,
         accel, f_clk=12e6, below=None, rpm=None):
    """The AT#2 move for one stepper, everything in the stepper's own mm.

    speed_cap  fastest the stepper may go (axis limits already applied)
    room_mm    travel available for the stroke
    below      StealthChop ends at this speed (None: never)
    rpm        asked for by the user (None: the middle of the typical band)
    Raises StealthError when no usable move exists."""
    g = geometry(step_dist, microsteps, full_steps_per_rotation)
    rev, fs = g["rev_mm"], g["fullstep_mm"]
    notes = []
    want = float(rpm) if rpm else RPM_TARGET
    v = want / 60. * rev
    cap = float(speed_cap)
    if below is not None and below * THRESHOLD_MARGIN < cap:
        cap = below * THRESHOLD_MARGIN
        if v > cap:
            notes.append("StealthChop ends at %.1f mm/s on this motor (the "
                         "stealthchop_threshold), so the tuning move stays at %.1f mm/s"
                         % (below, cap))
    if v > cap:
        if not notes:
            notes.append("the axis speed limit allows %.1f mm/s, less than the "
                         "%.0f RPM aimed at" % (cap, want))
        v = cap
    if v <= 0:
        raise StealthError("no speed is allowed for this motor")
    got = v / rev * 60.
    if got < RPM_FLOOR:
        raise StealthError(
            "this motor can only turn at %.1f RPM here (%.2f mm/s%s); the datasheet's "
            "typical range for the tuning move is 60-300 RPM"
            % (got, v, ", where StealthChop ends" if below is not None
               and below * THRESHOLD_MARGIN <= float(speed_cap) else ""))
    if got < RPM_BAND[0] - 1e-6:
        notes.append("%.0f RPM is below the 60-300 RPM the datasheet calls "
                     "typical; whether the driver could tune there is judged "
                     "from its own readings" % got)
    elif got > RPM_BAND[1] + 1e-6:
        notes.append("%.0f RPM is above the 60-300 RPM the datasheet calls "
                     "typical" % got)
    ramp = v * v / float(accel)              # speeding up plus slowing down
    cruise = CRUISE_FULLSTEPS * fs
    if cruise + ramp > room_mm:
        cruise = room_mm - ramp
    cruise_fs = cruise / fs
    if cruise_fs < MIN_PASS_FULLSTEPS:
        raise StealthError(
            "not enough travel: %.0f mm are free, and a pass at %.1f mm/s needs "
            "%.0f mm to speed up and stop plus at least %.0f mm at speed"
            % (room_mm, v, ramp, MIN_PASS_FULLSTEPS * fs))
    passes = int(math.ceil(CRUISE_FULLSTEPS / cruise_fs - 1e-9))
    return {"rpm": got, "speed": v, "cruise_mm": cruise, "cruise_fullsteps": cruise_fs,
            "stroke_mm": cruise + ramp, "ramp_mm": ramp, "accel": float(accel),
            "passes_min": max(2, passes), "at1_hold": at1_hold(f_clk),
            "seconds_per_pass": cruise / v + 2. * v / float(accel),
            "fullstep_mm": fs, "rev_mm": rev, "notes": notes}


def scale_sum8(value, mask):
    """PWM_SCALE_SUM as the 8-bit figure the tuning conditions use. The
    TMC2240 reports 10 bits; its bits 9..2 are the 8-bit value."""
    width = int(mask).bit_length() if mask else 8
    while mask and not mask & 1:
        mask >>= 1
        width -= 1
    return int(value) >> max(0, width - 8)


def at2_condition(ofs_auto, irun, sum8):
    """Where PWM_SCALE_SUM sits against the datasheets' AT#2 conditions:
    "ok", "low" (too slow: too little back EMF), "high" (too fast: the full
    current is not reached) or None when it cannot be judged."""
    if ofs_auto is None or irun is None or sum8 is None or not ofs_auto:
        return None
    base = ofs_auto * (irun + 1) / 32.
    if sum8 >= 255 or sum8 >= 4. * base:
        return "high"
    if sum8 <= 1.5 * base:
        return "low"
    return "ok"


def lower_limit(section, tbl, pwm_freq, volts, r_coil):
    """Lowest current StealthChop's regulator can hold, A:
    tBLANK * fPWM * VM / R_coil. None when the TBL / PWM_FREQ setting is not
    one whose figures were read in the driver's datasheet."""
    p = prefix(section)
    clocks = TBL_CLOCKS.get(p, TBL_CLOCKS_COMMON).get(tbl)
    div = PWM_FREQ_DIV.get(p, PWM_FREQ_DIV_COMMON).get(pwm_freq)
    if clocks is None or div is None or not volts or not r_coil:
        return None
    return clocks * 2. / div * float(volts) / float(r_coil)


def current_checks(section, irun, run_current=None, tbl=None, pwm_freq=None,
                   volts=None, r_coil=None, tpowerdown=None):
    """Sentences for everything about the current setting that the driver's
    datasheet says stands in the way of automatic tuning."""
    p = prefix(section)
    d = DRIVERS.get(p) or {}
    out = []
    if irun is not None and d and irun < d["irun_min"]:
        out.append("the run current setting IRUN is %d; the datasheet says %s "
                   "automatic tuning needs %d or more. Lower currents need another "
                   "current range (sense resistor, vsense, rref or globalscaler), "
                   "not a lower IRUN" % (irun, "for these chips" if p == "tmc2208"
                                         else "that", d["irun_min"]))
    lim = lower_limit(section, tbl, pwm_freq, volts, r_coil)
    if lim is not None and run_current is not None and run_current * math.sqrt(2.) < lim:
        out.append("the run current (%.2f A, %.2f A at the peak) is below the %.2f A "
                   "StealthChop can regulate with this motor at %.0f V "
                   "(tBLANK x fPWM x VM / R_coil)" % (run_current, run_current
                                                     * math.sqrt(2.), lim, volts))
    if tpowerdown is not None and tpowerdown < TPOWERDOWN_MIN:
        out.append("TPOWERDOWN is %d; automatic tuning of the offset needs 2 or "
                   "more" % tpowerdown)
    return out


def _median(vals):
    s = sorted(vals)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.


def judge(rounds):
    """rounds: [{"ofs": PWM_OFS_AUTO, "grad": PWM_GRAD_AUTO, "settled": bool,
    "condition": "ok"|"low"|"high"|None, ...}], one per round.
    Returns {"ok", "pwm_ofs", "pwm_grad", "ofs_spread", "grad_spread",
    "problems": [sentences]}; pwm_ofs / pwm_grad are only set when ok."""
    good = [r for r in rounds if r.get("ofs") is not None and r.get("grad") is not None]
    out = {"ok": False, "pwm_ofs": None, "pwm_grad": None, "ofs_spread": None,
           "grad_spread": None, "rounds": len(rounds), "problems": []}
    if not good:
        out["problems"].append("the driver gave no reading")
        return out
    ofs = [r["ofs"] for r in good]
    grad = [r["grad"] for r in good]
    m_ofs, m_grad = _median(ofs), _median(grad)
    out["ofs_spread"], out["grad_spread"] = max(ofs) - min(ofs), max(grad) - min(grad)
    if len(good) < len(rounds):
        out["problems"].append("%d of %d rounds gave no reading"
                               % (len(rounds) - len(good), len(rounds)))
    if all(o == 0 for o in ofs):
        out["problems"].append("PWM_OFS_AUTO read 0 every time: the driver did not "
                               "tune its offset (or did not answer)")
    if out["ofs_spread"] > max(OFS_SPREAD[0], OFS_SPREAD[1] * m_ofs):
        out["problems"].append("the rounds disagree on the offset (%s)"
                               % ", ".join(str(v) for v in ofs))
    if out["grad_spread"] > max(GRAD_SPREAD[0], GRAD_SPREAD[1] * m_grad):
        out["problems"].append("the rounds disagree on the gradient (%s)"
                               % ", ".join(str(v) for v in grad))
    unsettled = [i + 1 for i, r in enumerate(rounds) if r.get("settled") is False]
    if unsettled:
        out["problems"].append("the gradient was still changing at the end of round %s"
                               % ", ".join(str(i) for i in unsettled))
    conds = [r.get("condition") for r in good]
    if any(c == "low" for c in conds):
        out["problems"].append("the move was too slow for the driver to tune the "
                               "gradient (too little back EMF by the datasheet's "
                               "condition); try a higher RPM")
    if any(c == "high" for c in conds):
        out["problems"].append("the move was too fast: the driver could not reach "
                               "the full run current (the datasheet's condition); "
                               "try a lower RPM")
    if len(good) < 2:
        out["problems"].append("one round only: nothing shows that the result repeats")
    if not out["problems"]:
        out["ok"] = True
        out["pwm_ofs"] = int(round(m_ofs))
        out["pwm_grad"] = int(round(m_grad))
    return out


def analyze(meta):
    """For results.json: one entry per motor of a stealth run."""
    st = meta.get("stealth")
    if not st:
        return None
    out = {"label": LABEL, "motors": {}, "skipped": st.get("skipped") or {}}
    for name, m in (st.get("motors") or {}).items():
        j = judge(m.get("rounds") or [])
        j["problems"] = list(m.get("problems") or []) + j["problems"]
        if m.get("problems"):
            j["ok"] = False
            j["pwm_ofs"] = j["pwm_grad"] = None
        out["motors"][name] = dict(
            {k: m.get(k) for k in ("section", "source", "plan", "rounds", "config",
                                   "irun", "run_current", "reset_works", "moved_with",
                                   "notes", "autotune", "can_save", "save_why", "after")},
            result=j)
    return out


def summary_lines(exp):
    """Lines for the run's summary."""
    lines = []
    st = (exp or {}).get("stealth") or {}
    for name, m in sorted((st.get("motors") or {}).items()):
        r = m.get("result") or {}
        cfg = m.get("config") or {}
        if r.get("ok"):
            lines.append("StealthChop tuning %s: the driver settled on pwm_ofs %d, "
                         "pwm_grad %d (printer.cfg starts from %s / %s)"
                         % (name, r["pwm_ofs"], r["pwm_grad"],
                            cfg.get("pwm_ofs"), cfg.get("pwm_grad")))
        else:
            lines.append("StealthChop tuning %s: no value offered (%s)"
                         % (name, "; ".join(r.get("problems") or ["no result"])))
    for name, why in sorted((st.get("skipped") or {}).items()):
        lines.append("StealthChop tuning %s: skipped (%s)" % (name, why))
    after = sorted({m["after"] for m in (st.get("motors") or {}).values() if m.get("after")})
    for a in after:
        lines.append("After StealthChop tuning: " + a[0].lower() + a[1:])
    return lines


def direction(gradients, target):
    """Toolhead displacement u (mm per mm of the target stepper) that moves
    the target and every stepper tied to it (same gradient: several Z
    motors, AWD partners) while all others stand still. Z is allowed.
    Returns (u, [tied stepper names])."""
    import numpy as np
    names = [n for n, g in gradients.items() if max(abs(x) for x in g) > 1e-12]
    if target not in names:
        raise StealthError("%s does not move the toolhead" % target)
    G = np.array([gradients[n] for n in names], dtype=float)
    tg = G[names.index(target)]
    tied = [n for i, n in enumerate(names) if np.allclose(G[i], tg)]
    e = np.array([1.0 if n in tied else 0.0 for n in names])
    u, *_ = np.linalg.lstsq(G, e, rcond=None)
    if float(np.max(np.abs(G @ u - e))) > 1e-6:
        raise StealthError("%s cannot move on its own" % target)
    return tuple(float(x) for x in u), tied


def stroke(center, u, axes, want_mm):
    """Where a stroke of want_mm (stepper mm) along u fits: (start, room),
    as offsets s with position = center + u*s. X/Y keep XY_MARGIN from the
    ends of travel; with any Z in the move the toolhead never goes below
    where it is. room: the longest stroke that fits."""
    lo, hi = -float("inf"), float("inf")
    for i, ax in enumerate(("x", "y", "z")):
        if abs(u[i]) < 1e-9:
            continue
        lim = axes.get(ax) or {}
        margin = Z_MARGIN if ax == "z" else XY_MARGIN
        a = (lim.get("min", -1e9) + margin - center[i]) / u[i]
        b = (lim.get("max", 1e9) - margin - center[i]) / u[i]
        a, b = min(a, b), max(a, b)
        if ax == "z":           # only away from the bed
            if u[i] > 0:
                a = max(a, 0.)
            else:
                b = min(b, 0.)
        lo, hi = max(lo, a), min(hi, b)
    room = max(0., hi - lo)
    length = min(want_mm, room)
    start = max(lo, min(-length / 2., hi - length))
    return start, room


# ------------------------------------------------------------------ on the printer
def _tmc(ml, name):
    st = ((ml.info or {}).get("steppers") or {}).get(name) or {}
    drv = st.get("driver") or {}
    obj = ml.printer.lookup_object(drv["section"], None) if drv.get("section") else None
    return drv.get("section"), obj


def _fields_now(obj, names):
    f = obj.fields
    return {n: int(f.get_field(n)) for n in names if f.lookup_register(n, None) is not None}


def _clock(obj):
    try:
        return float(obj.mcu_tmc.get_tmc_frequency() or 12e6)
    except Exception:
        return 12e6


def _read(obj, reg):
    """One register read from the chip; None when it does not answer."""
    try:
        return int(obj.mcu_tmc.get_register(reg))
    except Exception as e:
        logging.info("MotionCal: reading %s failed: %s", reg, e)
        return None


def _read_auto(obj):
    v = _read(obj, "PWM_AUTO")
    if v is None:
        return None, None
    f = obj.fields
    return (int(f.get_field("pwm_ofs_auto", v, "PWM_AUTO")),
            int(f.get_field("pwm_grad_auto", v, "PWM_AUTO")))


def _read_scale(obj):
    v = _read(obj, "PWM_SCALE")
    if v is None:
        return None, None
    f = obj.fields
    mask = f.all_fields["PWM_SCALE"]["pwm_scale_sum"]
    return (scale_sum8(f.get_field("pwm_scale_sum", v, "PWM_SCALE"), mask),
            int(f.get_field("pwm_scale_auto", v, "PWM_SCALE")))


def _motor_data(ml, name):
    """(coil resistance, supply voltage) when a motor is set for this
    stepper in [motioncal_driver ...]; (None, None) otherwise."""
    obj = ml.printer.lookup_object("motioncal_driver " + name, None)
    if obj is None:
        return None, None
    volts = getattr(obj, "voltage", None) or 24.
    rec = None
    try:
        if getattr(obj, "record", None):
            rec = obj.record
        elif getattr(obj, "motor", None):
            from . import motors
            rec = motors.get(obj.motor)
    except Exception:
        rec = None
    return (rec or {}).get("resistance"), volts


def _autotune(ml, name):
    key = "autotune_tmc " + name
    return key in (ml.settings or {}) or key in ml._settings_now()


def _autotune_going(ml, name):
    """True when a change on the waiting list switches TMC Autotune off for
    this motor at the next save."""
    from . import cfgsave
    return any(i.get("stepper") == name and i.get("autotune_off")
               for i in cfgsave.pending_load(ml.data_dir))


def motor_state(ml, name, files=True):
    """Everything the test and the dashboard need to know about one motor
    before anything moves: can it be tuned, is it in StealthChop, what
    stands in the way. files=False leaves out what needs reading files
    (whether the values could be saved): for a status call while the
    printer moves."""
    info = ((ml.info or {}).get("steppers") or {}).get(name)
    out = {"stepper": name, "ok": False, "why": "", "label": LABEL}
    if info is None:
        out["why"] = "no stepper named %s" % name
        return out
    section, obj = _tmc(ml, name)
    out["section"] = section
    if obj is None or getattr(obj, "fields", None) is None:
        out["why"] = ("no Trinamic driver section for this motor" if not section
                      else support(section, ())[1])
        return out
    ok, src = support(section, obj.fields.field_to_register)
    f = _fields_now(obj, ("en_pwm_mode", "en_spreadcycle", "tpwmthrs", "mres", "irun",
                          "tbl", "pwm_freq", "tpowerdown", "pwm_ofs", "pwm_grad",
                          "pwm_autoscale", "pwm_autograd"))
    kin = ml._toolhead().get_kinematics()
    stp = next((s for s in kin.get_steppers() if s.get_name() == name), None)
    if stp is None:
        out["why"] = ("%s is not one of the motors that move the toolhead (an "
                      "extruder cannot be tuned here: turning it needs a hot nozzle "
                      "and filament)" % name)
        return out
    step_dist = stp.get_step_dist()
    clk = _clock(obj)
    md = mode(f, clk, step_dist)
    # said for every driver, so that a motor in StealthChop whose driver
    # cannot be read back is shown with that reason, not as "SpreadCycle"
    out.update(stealthchop=md["stealthchop"], below=md["below"])
    if not ok:
        out["why"] = src
        return out
    out["source"] = src
    out.update(config={"pwm_ofs": f.get("pwm_ofs"), "pwm_grad": f.get("pwm_grad")},
               irun=f.get("irun"), run_current=(info.get("driver") or {}).get("run_current"),
               autotune=_autotune(ml, name))
    if not md["stealthchop"]:
        out["why"] = md["why"]
        return out
    if md["below"] is not None:
        g = geometry(step_dist, 256 >> int(f.get("mres", 0)),
                     int(info.get("full_steps_per_rotation") or 200))
        top = md["below"] * THRESHOLD_MARGIN / g["rev_mm"] * 60.
        if top < RPM_FLOOR:
            out["why"] = ("this motor is in StealthChop only below %.3g mm/s (%.2g RPM, "
                          "its stealthchop_threshold) and in SpreadCycle above: too slow "
                          "for the tuning move, which the datasheet puts at 60-300 RPM"
                          % (md["below"], md["below"] / g["rev_mm"] * 60.))
            return out
    if not f.get("pwm_autoscale") or not f.get("pwm_autograd"):
        out["why"] = ("automatic tuning is switched off for this driver in printer.cfg "
                      "(driver_PWM_AUTOSCALE / driver_PWM_AUTOGRAD)")
        return out
    r_coil, volts = _motor_data(ml, name)
    blockers = current_checks(section, f.get("irun"), out["run_current"], f.get("tbl"),
                              f.get("pwm_freq"), volts, r_coil, f.get("tpowerdown"))
    out["notes"] = []
    if r_coil is None:
        out["notes"].append("the lowest current StealthChop can regulate was not "
                            "checked: the motor's coil resistance is not known")
    if blockers:
        out["why"] = "; ".join(blockers)
        return out
    out["ok"] = True
    if not files:
        out["can_save"] = None
        out["save_why"] = "not checked while the printer is moving"
        return out
    clash = ml._in_includes(ml._config_files(), section,
                            ["driver_pwm_ofs", "driver_pwm_grad"])
    out["can_save"], out["save_why"] = True, ""
    if out["autotune"] and not _autotune_going(ml, name):
        out["can_save"] = False
        out["save_why"] = ("TMC Autotune is set up for %s and sets pwm_ofs and pwm_grad "
                           "itself every time Klipper starts, so a saved value would be "
                           "lost. Switch it off for this motor first" % name)
    elif clash:
        out["can_save"] = False
        out["save_why"] = ("%s set in an included file; SAVE_CONFIG cannot override "
                           "that" % ", ".join(clash))
    return out


def _busy(ml):
    """True while a MotionCal test runs or the printer is printing or
    otherwise moving: no time for reading files on Klipper's main loop."""
    web = getattr(ml, "web", None)
    if getattr(web, "task", None) is not None:
        return True
    moving = getattr(web, "_moving", None)
    try:
        return bool(moving()) if moving else False
    except Exception:
        return True


def info(ml):
    """For the dashboard: every motor that moves the toolhead.

    Whether a value could be saved needs printer.cfg and its included files
    read. That is only done while the printer is idle; while a test runs or
    the printer moves the last answer is served again (marked "held"), or,
    if there is none yet, one without that part."""
    busy = _busy(ml)
    last = getattr(ml, "_stealth_info", None)
    if busy and last is not None:
        return dict(last, held=True)
    kin = ml._toolhead().get_kinematics()
    names = [s.get_name() for s in kin.get_steppers()]
    motors = [motor_state(ml, n, files=not busy) for n in names]
    out = {"label": LABEL, "motors": motors, "held": False,
           "any": any(m["ok"] for m in motors),
           "rpm_band": list(RPM_BAND), "rpm_target": round(RPM_TARGET)}
    if not busy:
        ml._stealth_info = out
    return out


def _wanted(ml, gcmd):
    """(names to tune, {name: why not}) from STEPPER= or, without it, every
    motor that is in StealthChop."""
    kin = ml._toolhead().get_kinematics()
    names = [s.get_name() for s in kin.get_steppers()]
    req = gcmd.get("STEPPER", None)
    if req:
        want = [n.strip() for n in req.split(",") if n.strip()]
    else:
        want = names
    ok, skipped = [], {}
    for n in want:
        st = motor_state(ml, n)
        if st["ok"]:
            ok.append(n)
        elif req or st.get("stealthchop"):
            skipped[n] = st["why"]
    return ok, skipped


def from_dashboard(ml, gcmd):
    """True for the command line the dashboard is running right now (0.44.1,
    R1-6): the dashboard starts nothing while anything runs, so its command
    never waited behind a test. Only that exact line counts, and only while
    the dashboard runs it, so a console command cannot pass for one."""
    script = getattr(getattr(ml, "web", None), "dashboard_script", None)
    if not script:
        return False
    try:
        line = gcmd.get_commandline()
    except Exception:
        return False
    return str(line).strip() == str(script).strip()


def refuse_if_busy(ml, gcmd, now=None):
    """The dashboard refuses to start a test while another one runs. From
    the console Klipper itself holds a new command back until the running
    one ends, and would then start it, perhaps minutes after it was typed.
    So: refuse while a MotionCal test runs, and refuse a command that starts
    within QUEUED_WINDOW of the end of one (it waited behind it). Klipper's
    batch mode never waits, so there only the first check applies."""
    import time
    web = ml.web
    if getattr(web, "task", None) is not None:
        raise gcmd.error("MotionCal: refused while %s is running" % web.task)
    last = getattr(web, "last", None) or {}
    try:
        batch = ml.printer.get_start_args().get("debugoutput") is not None
    except Exception:
        batch = False
    t = last.get("finished")
    # (0.44.1, R5-3) any MotionCal command that ran a second or more counts too
    long_ = getattr(web, "last_long", None) or {}
    if long_.get("finished") is not None and (t is None or long_["finished"] > t):
        t, last = long_["finished"], long_
    now = time.time() if now is None else now
    if from_dashboard(ml, gcmd):
        return
    if not batch and t is not None and 0. <= now - t < QUEUED_WINDOW:
        raise gcmd.error(
            "MotionCal: refused: this command was sent while %s was still running "
            "and waited behind it. Nothing moved. Send it again now that the printer "
            "is free" % (last.get("task") or "another MotionCal test"))


def precheck(ml, gcmd):
    """Refuse before anything moves: while another test runs (or right
    behind one), and when no motor can be tuned."""
    refuse_if_busy(ml, gcmd)
    ok, skipped = _wanted(ml, gcmd)
    if not ok:
        if skipped:
            raise gcmd.error("MotionCal: nothing to tune: %s" % "; ".join(
                "%s: %s" % kv for kv in sorted(skipped.items())))
        raise gcmd.error("MotionCal: no motor runs in StealthChop, so there is "
                         "nothing to tune (StealthChop is switched on with "
                         "stealthchop_threshold in the driver's section)")


def _set_field(ml, name, field, value):
    ml.gcode.run_script_from_command("SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                                     % (name, field, int(value)))


def _sample_midway(ml, th, seconds, objs):
    """Read PWM_SCALE of every driver about halfway through the move that
    was just queued. Returns {name: (sum8, scale_auto)}."""
    out = {}
    try:
        end = th.get_last_move_time()
        mcu = ml.printer.lookup_object("mcu")
        est = mcu.estimated_print_time(ml.reactor.monotonic())
        wait = (end - seconds / 2.) - est
        if 0. < wait < seconds + 5.:
            ml.reactor.pause(ml.reactor.monotonic() + wait)
        for n, o in objs.items():
            out[n] = _read_scale(o)
    except Exception:
        logging.exception("MotionCal: sampling PWM_SCALE during the move failed")
    return out


def run(ml, gcmd, run_dir, center, meta):
    """The test itself; see the module text. Changes nothing for good: the
    one field it touches (pwm_autograd, to start a round from the
    configured gradient) is put back."""
    from . import kinematics
    names, skipped = _wanted(ml, gcmd)
    rounds = gcmd.get_int("ROUNDS", 3, minval=1, maxval=6)
    rpm = gcmd.get_float("RPM", None, above=1., maxval=1000.)
    th = ml._toolhead()
    kin = th.get_kinematics()
    steppers = {s.get_name(): s for s in kin.get_steppers()}
    try:
        grads = kinematics.gradients_from(list(steppers.values()), center)
    except kinematics.KinematicsError as e:
        raise StealthError(str(e))
    vmax, amax = ml._cfg_limits()
    lim = ml.info.get("limits") or {}
    zv = float(lim.get("max_z_velocity") or getattr(kin, "max_z_velocity", 5.) or 5.)
    za = float(getattr(kin, "max_z_accel", None) or lim.get("max_z_accel") or 100.)
    res = meta["stealth"] = {"motors": {}, "skipped": dict(skipped), "rounds": rounds,
                             "label": LABEL}
    done = set()
    groups = []
    for name in names:
        if name in done:
            continue
        try:
            u, tied = direction(grads, name)
        except StealthError as e:
            res["skipped"][name] = str(e)
            continue
        group = [n for n in tied if n in names]
        done.update(tied)
        groups.append((name, u, group, tied))
    for gi, (lead, u, group, tied) in enumerate(groups):
        un = math.sqrt(sum(x * x for x in u))
        has_z = abs(u[2]) > 1e-9
        cap = vmax / un
        accel = min(amax, XY_ACCEL) / un
        if has_z:
            cap = min(cap, zv / abs(u[2]))
            accel = min(accel, za / abs(u[2]), Z_ACCEL / abs(u[2]))
        states = {n: motor_state(ml, n) for n in group}
        objs = {n: _tmc(ml, n)[1] for n in group}
        below = [s["below"] for s in states.values() if s.get("below") is not None]
        info0 = ml.info["steppers"][lead]
        stp = steppers[lead]
        _, room = stroke(center, u, ml.info["axes"], float("inf"))
        try:
            p = plan(stp.get_step_dist(), int(info0.get("microsteps") or 16),
                     int(info0.get("full_steps_per_rotation") or 200), cap, room, accel,
                     _clock(objs[lead]), min(below) if below else None, rpm)
        except StealthError as e:
            for n in group:
                res["skipped"][n] = str(e)
            continue
        start, _ = stroke(center, u, ml.info["axes"], p["stroke_mm"])
        a = [center[i] + u[i] * start for i in range(3)]
        b = [center[i] + u[i] * (start + p["stroke_mm"]) for i in range(3)]
        speed = p["speed"] * un                         # toolhead mm/s
        after = None
        if has_z:
            after = ("Home Z and level the gantry again (for example QUAD_GANTRY_LEVEL "
                     "or Z_TILT_ADJUST) before printing: each round started the "
                     "drivers from their printer.cfg values, as after power-up, and "
                     "one of several Z motors could have lost a step"
                     if len(tied) > 1 else
                     "Home Z again before printing: each round started the driver from "
                     "its printer.cfg values, as after power-up, and it could have lost "
                     "a step")
        for n in group:
            s = states[n]
            res["motors"][n] = {
                "section": s.get("section"), "source": s.get("source"), "plan": p,
                "config": s.get("config"), "irun": s.get("irun"),
                "run_current": s.get("run_current"), "notes": list(s.get("notes") or [])
                + list(p["notes"]), "autotune": s.get("autotune"),
                "can_save": s.get("can_save"), "save_why": s.get("save_why"),
                "moved_with": [t for t in tied if t != n], "rounds": [], "problems": [],
                "reset_works": None, "after": after}
        ml._msg(gcmd, "%s: StealthChop tuning at %.0f RPM (%.1f mm/s), %.0f full steps "
                "per pass, %d rounds" % (" and ".join(group), p["rpm"], p["speed"],
                                         p["cruise_fullsteps"], rounds))
        # the planned (gentle) acceleration, as a toolhead limit; the limits
        # the printer had are put back by the run when the test ends
        ml._set_limits(vmax, p["accel"] * un)
        fault, stop_why = [None], [None]
        try:
            ml._move(a, ml.travel_speed)
            th.wait_moves()
            for r in range(rounds):
                ml._stop_point()
                # a fresh start for the gradient: with pwm_autograd off the
                # driver holds PWM_GRAD_AUTO at the configured PWM_GRAD
                # (TMC2240 PWMCONF description); whether it did is read back
                for n in group:
                    _set_field(ml, n, "pwm_autograd", 0)
                th.dwell(0.05)
                th.wait_moves()
                for n in group:
                    _, g0 = _read_auto(objs[n])
                    want = (states[n].get("config") or {}).get("pwm_grad")
                    m = res["motors"][n]
                    if g0 is not None and want is not None:
                        works = (g0 == want)
                        m["reset_works"] = works if m["reset_works"] in (None, True) else False
                    _set_field(ml, n, "pwm_autograd", 1)
                # AT#1: the motor stands at run current after its last steps
                th.dwell(p["at1_hold"])
                th.wait_moves()
                last = {n: None for n in group}
                rec = {n: {"passes": 0, "fullsteps": 0., "samples": [], "settled": False}
                       for n in group}
                k = 0
                while k < MAX_PASSES:
                    ml._stop_point()
                    ml.web.progress((gi + (r + min(1., k / float(p["passes_min"] + 1)))
                                     / rounds) / len(groups),
                                    "%s: round %d of %d, pass %d" % (lead, r + 1, rounds, k + 1))
                    _stroke_move(th, b if k % 2 == 0 else a, speed)
                    mid = _sample_midway(ml, th, p["seconds_per_pass"], objs)
                    th.wait_moves()
                    th.dwell(p["at1_hold"])
                    th.wait_moves()
                    k += 1
                    waiting = False
                    for n in group:
                        ofs, grad = _read_auto(objs[n])
                        s8, sa = mid.get(n, (None, None))
                        rec[n]["passes"] = k
                        rec[n]["fullsteps"] += p["cruise_fullsteps"]
                        rec[n]["samples"].append({"ofs": ofs, "grad": grad,
                                                  "scale_sum": s8, "scale_auto": sa})
                        # settled: the gradient moved by 1 at most since the
                        # pass before. A driver that does not answer is not
                        # waited for; its round stays "not settled".
                        rec[n]["settled"] = (last[n] is not None and grad is not None
                                             and abs(grad - last[n]) <= 1)
                        if grad is not None and not rec[n]["settled"]:
                            waiting = True
                        last[n] = grad
                    if not waiting and k >= p["passes_min"]:
                        break
                if k % 2:                       # back to the start of the stroke
                    _stroke_move(th, a, ml.travel_speed)
                    th.wait_moves()
                    th.dwell(p["at1_hold"])
                    th.wait_moves()
                for n in group:
                    ofs, grad = _read_auto(objs[n])
                    sm = [s for s in rec[n]["samples"] if s["scale_sum"] is not None]
                    cond = at2_condition(ofs, states[n].get("irun"),
                                         sm[-1]["scale_sum"] if sm else None)
                    res["motors"][n]["rounds"].append(dict(
                        rec[n], ofs=ofs, grad=grad, condition=cond,
                        scale_auto_end=sm[-1]["scale_auto"] if sm else None))
                    ml._msg(gcmd, "%s round %d: PWM_OFS_AUTO %s, PWM_GRAD_AUTO %s after "
                            "%d passes" % (n, r + 1, ofs, grad, rec[n]["passes"]))
        except Exception as e:
            from . import webapi
            if not isinstance(e, webapi.Stopped):
                fault[0] = str(e) or type(e).__name__
            raise
        finally:
            # 0.44.1 (audit R1-5): every put-back is tried; the travel back
            # to the centre is made only when nothing went wrong (a Stop is
            # not a fault: the position is known)
            try:
                th.wait_moves()
            except Exception as e:
                fault[0] = fault[0] or (str(e) or type(e).__name__)
            failed = []
            for n in group:
                try:
                    _set_field(ml, n, "pwm_autograd", 1)
                except Exception:
                    logging.exception("MotionCal: restoring pwm_autograd of %s failed", n)
                    meta["errors"].append("%s: pwm_autograd not restored; restart "
                                          "Klipper" % n)
                    failed.append(n)
                    # 0.44.1 (verifier V): kept in the recovery list (Save
                    # refused, Discard writes pwm_autograd 1 again)
                    t = "%s pwm_autograd" % n
                    note_undo_failed(ml, "driver:" + n, "driver", t,
                                     {"key": "driver:" + n, "kind": "driver",
                                      "stepper": n, "tuned": {"pwm_autograd": 1},
                                      "before": {"pwm_autograd": 1}, "title": t},
                                     "could not put back pwm_autograd 1")
            shut = _is_shutdown(ml)
            if fault[0] is None and not failed and not shut:
                ml._move(center, ml.travel_speed)
                th.wait_moves()
            else:
                why = ("Klipper is shut down" if shut else
                       "pwm_autograd could not be put back on %s" % ", ".join(failed)
                       if failed else "the test broke off (%s)" % fault[0])
                left = ("MotionCal made no further move: %s. The toolhead was "
                        "left where it is" % why)
                stop_why[0] = left
                res.setdefault("left_alone", left)
                meta.setdefault("warnings", []).append(left)
                try:
                    ml._msg(gcmd, left)
                except Exception:
                    logging.exception("MotionCal: message not sent")
        if stop_why[0]:
            # 0.44.1 (verifier V): no further group runs after a fault found
            # in the put-back (the body itself ended cleanly)
            if after:
                ml._msg(gcmd, after)
            raise StealthError(stop_why[0])
        if after:
            ml._msg(gcmd, after)
    if not res["motors"]:
        raise StealthError("nothing could be tuned: %s" % "; ".join(
            "%s: %s" % kv for kv in sorted(res["skipped"].items())))


def note_undo_failed(ml, key, kind, title, item, reason):
    """Keep a change that could not be put back in MotionCal's recovery list
    (0.44.1, review R2-5; the list helper A added for Discard, MC-04): Save
    is refused while it is there, Discard tries `item` again (through the
    put-back of its kind), the dashboard shows it. An entry of the same key
    takes the new item's `before` on top of the old one, so an earlier
    failure is not forgotten. Returns the sentence for the user."""
    import time
    try:
        lst = getattr(ml, "_undo_failed", None)
        if lst is None:
            lst = ml._undo_failed = []
        old = next((e for e in lst if e.get("key") == key), None)
        if old is not None and isinstance(old.get("before"), dict) \
                and isinstance(item.get("before"), dict):
            merged = dict(item["before"], **old["before"])
            item = dict(item, before=merged)
        lst[:] = [e for e in lst if e.get("key") != key]
        lst.append({"key": key, "kind": kind, "title": title,
                    "before": item.get("before"), "reason": reason,
                    "time": time.time(), "item": item})
        ml._pending_cache = None
    except Exception:
        logging.exception("MotionCal: noting a failed put-back failed")
    return (" %s could not be put back (%s), so it is still in use; Save is "
            "refused until it is: press Discard to try again, or restart "
            "Klipper" % (title, reason))


def note_driver_change(ml, name, before, now, fields, kept):
    """Tell MotionCal's Klipper object about a driver change (0.44.1, review
    R2-2), so that a save with TMC autotune switched off does not take a
    value that was only tried for one autotune set: kept (QUEUE/SAVE) ->
    the driver as it stands now (_driver_queued); a try -> the value each
    field had before (_driver_tried). A stand-in without these does
    nothing."""
    fn = getattr(ml, "_driver_queued" if kept else "_driver_tried", None)
    if not callable(fn):
        return
    try:
        fn(name, dict(now if kept else before), list(fields))
    except Exception:
        logging.exception("MotionCal: noting a driver change failed")


def _stroke_move(th, target, speed):
    """A measuring stroke as ONE move (0.44.1, audit R1-9): MotionCal's own
    travel splits a move that changes Z (up first, down last), which would
    turn a stroke along a CoreXZ motor into a Z move and an X move. The
    strokes stay inside the box of their two ends, so one straight move is
    what is wanted here."""
    th.manual_move([float(v) for v in target], float(speed))


def _is_shutdown(ml):
    fn = getattr(getattr(ml, "printer", None), "is_shutdown", None)
    try:
        return bool(fn()) if callable(fn) else False
    except Exception:
        return False


# ------------------------------------------------------------------ saving
FIELDS = ("pwm_ofs", "pwm_grad")


def _save_precheck(ml, name, will_save):
    """(section, driver object); raises ValueError with a sentence."""
    section, obj = _tmc(ml, name)
    if obj is None or any(obj.fields.lookup_register(f, None) is None for f in FIELDS):
        raise ValueError("%s has no driver with pwm_ofs / pwm_grad" % name)
    ok, why = support(section, obj.fields.field_to_register)
    if not ok:
        raise ValueError("%s: %s" % (name, why))
    # 0.44.1 (review R2-8): with PWM_AUTOSCALE or PWM_AUTOGRAD off,
    # pwm_ofs / pwm_grad are not starting values but the drive itself (a
    # high pwm_ofs gives a standstill current set only by the coil
    # resistance), as the tune also refuses
    auto = _fields_now(obj, ("pwm_autoscale", "pwm_autograd"))
    off = [f for f in ("pwm_autoscale", "pwm_autograd") if auto.get(f) == 0]
    if off:
        raise ValueError(
            "%s: %s is off for this driver, so pwm_ofs and pwm_grad set the "
            "drive directly instead of being starting values; MotionCal does "
            "not set them then" % (name, " and ".join("driver_" + f.upper()
                                                       for f in off)))
    if will_save:
        st = motor_state(ml, name)
        if st.get("autotune") and not _autotune_going(ml, name):
            raise ValueError(st.get("save_why") or
                             "TMC Autotune would set the values again for %s" % name)
        clash = ml._in_includes(ml._config_files(), section,
                                ["driver_" + f for f in FIELDS])
        if clash:
            raise ValueError("%s set in an included file; SAVE_CONFIG cannot override "
                             "that. Change it there by hand" % ", ".join(clash))
    return section, obj


def _title(name, vals):
    return "%s: StealthChop start values pwm_ofs %d, pwm_grad %d" % (
        name, vals["pwm_ofs"], vals["pwm_grad"])


def apply(ml, gcmd):
    """MOTIONCAL_STEALTH_APPLY STEPPER= PWM_OFS= PWM_GRAD= [QUEUE=1|SAVE=1].
    The values are starting values: the driver uses them from power-up until
    its own tuning has run, so setting them now changes nothing that can be
    heard. QUEUE=1 puts them on the waiting list, SAVE=1 saves now."""
    from . import cfgsave
    ml._apply_guard(gcmd)
    names = [n.strip() for n in gcmd.get("STEPPER").split(",") if n.strip()]
    vals = {"pwm_ofs": gcmd.get_int("PWM_OFS", minval=0, maxval=255),
            "pwm_grad": gcmd.get_int("PWM_GRAD", minval=0, maxval=255)}
    save = bool(gcmd.get_int("SAVE", 0))
    queue = bool(gcmd.get_int("QUEUE", 0)) and not save
    found = {}
    try:
        if not names:
            raise ValueError("give STEPPER=")
        for n in names:
            found[n] = _save_precheck(ml, n, save or queue)
    except ValueError as e:
        raise gcmd.error("MotionCal: %s; nothing changed" % e)
    title = "; ".join(_title(n, vals) for n in names)
    rec = cfgsave.begin(ml.data_dir, "stealth", gcmd.get("REQ", ""), {}, save, title)

    def fail(message):
        cfgsave.finish(ml.data_dir, rec, cfgsave.FAILED, (), message)
        ml._cfg_cache = None
        return gcmd.error("MotionCal: StealthChop start values NOT %s. %s" % (
            "saved" if save else "changed", message))

    now, before, written = {}, {}, []

    def undo(message):
        # 0.44.1 (review R2-5): every motor written so far goes back; what
        # cannot is kept in the recovery list and said
        tail = ""
        for n in written:
            b = before.get(n) or {}
            bad = []
            # the fields Klipper's record shows changed (it notes a value
            # before sending it, so a refused write counts as changed)
            held = _fields_now(found[n][1], FIELDS)
            for f in FIELDS:
                if b.get(f) is not None and held.get(f) == b[f]:
                    continue
                if b.get(f) is None:
                    bad.append("%s (earlier value unknown)" % f)
                    continue
                try:
                    _set_field(ml, n, f, b[f])
                except Exception as e:
                    logging.exception("MotionCal: putting %s %s back failed", n, f)
                    bad.append("%s (%s)" % (f, e))
            if bad:
                t = "%s StealthChop start values" % n
                tail += note_undo_failed(
                    ml, "stealth:" + n, "stealth", t,
                    {"key": "stealth:" + n, "kind": "stealth", "stepper": n,
                     "before": dict(b), "title": t},
                    "could not put back %s" % ", ".join(bad))
        if written and not tail:
            tail = " What was written was put back."
        return fail(message + tail)

    for n in names:
        section, obj = found[n]
        before[n] = _fields_now(obj, FIELDS)
        written.append(n)
        try:
            for f in FIELDS:
                _set_field(ml, n, f, vals[f])
        except Exception as e:
            raise undo("Klipper refused the setting for %s: %s." % (n, e))
        got = _fields_now(obj, FIELDS)
        if any(got.get(f) != vals[f] for f in FIELDS):
            raise undo("The %s driver did not take the setting (it holds pwm_ofs %s, "
                       "pwm_grad %s)." % (n, got.get("pwm_ofs"), got.get("pwm_grad")))
        now[section] = {"driver_" + f: got[f] for f in FIELDS}
    for n in names:
        note_driver_change(ml, n, before[n], _fields_now(found[n][1], FIELDS),
                           FIELDS, save or queue)
    ml._msg(gcmd, "%s now (as Klipper holds them for the driver)" % title)
    if not save:
        if queue:
            for n in names:
                cfgsave.pending_add(ml.data_dir, {
                    "key": "stealth:" + n, "kind": "stealth", "stepper": n,
                    "values": vals, "before": before[n], "title": _title(n, vals)})
            ml._pending_cache = None
        cfgsave.finish(ml.data_dir, rec, cfgsave.APPLIED, now=now, queued=queue)
        ml._cfg_cache = None
        ml._msg(gcmd, "in use now and waiting to be saved" if queue
                else "applied until the next restart (not saved)")
        return
    want = {}
    for n in names:
        sec, w = commit(ml, {"stepper": n, "values": vals})
        want[sec] = w
    cfgsave.finish(ml.data_dir, rec, cfgsave.SAVING, want=want)
    ml._cfg_cache = None
    ml._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts" % title)
    try:
        from . import incsave       # an included file's value is written there
        incsave.commit(ml, gcmd)
    except Exception as e:
        raise fail("SAVE_CONFIG refused: %s. The setting is in use until the next "
                   "restart." % e)


def commit(ml, item):
    """Hand one waiting item's values to SAVE_CONFIG. Returns (section,
    {option: value}); raises ValueError with a sentence."""
    section, _ = _save_precheck(ml, item["stepper"], True)
    from . import incsave
    cfg = incsave.stage(ml)
    want = {"driver_" + f: int(item["values"][f]) for f in FIELDS}
    for opt, v in want.items():
        cfg.set(section, opt, str(v))
    return section, want


def put_back(ml, item):
    """Undo a waiting item: the earlier starting values go back."""
    b = item.get("before") or {}
    for f in FIELDS:
        if b.get(f) is None:
            raise ValueError("the earlier %s is unknown" % f)
        _set_field(ml, item["stepper"], f, b[f])
