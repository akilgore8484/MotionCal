"""Driver arithmetic: what a TMC driver can do, what its settings mean, where
they break a rule of Trinamic's own documents, and what MotionCal would set.

Pure functions, no Klipper imports. Every rule and formula here was read in
the document named next to it (SOURCES); nothing is taken from another
project. Where a document for a chip was not read, the check is left out
for that chip and reported as "not checked" rather than guessed.

Current: Klipper's run_current is an RMS value; Trinamic's chopper formulas
use the coil's peak current (RMS * sqrt(2)).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import math

# ------------------------------------------------------------------ sources
SOURCES = {
    "ds2209": "TMC2209 datasheet rev. 1.09",
    "ds2225": "TMC2225 datasheet rev. 1.15 (the TMC2208/TMC2224/TMC2225 family)",
    "ds2160": "TMC2160A datasheet rev. 1.10 (the TMC5160's driver stage)",
    "ds2240": "TMC2240 datasheet",
    "ds2660": "TMC2660 datasheet",
    "ds5262": "TMC5262 datasheet",
    "an001": "Trinamic application note AN-001, Parameterization of spreadCycle",
    "klipper": "Klipper's driver modules (klippy/extras/tmc*.py, v0.14.0-17)",
    # read on 2026-12-22 in stock Klipper 9ef7a5b and Kalico fb4e09b: same
    # statements in both copies
    "klipper_docs": "Klipper's documentation, TMC drivers page "
                    "(docs/TMC_Drivers.md: \"Setting spreadCycle vs stealthChop "
                    "Mode\", and the question on stealthChop with an extruder; "
                    "Kalico's copy says the same)",
}

# Clock each driver runs on when Klipper uses its internal oscillator:
# the TMC_FREQUENCY constant of Klipper's module for that driver. The
# TMC2660 module has none (the chip is clocked from outside).
CLOCK = {"tmc2130": 13200000., "tmc2208": 12000000., "tmc2209": 12000000.,
         "tmc2240": 12500000., "tmc5160": 12000000., "tmc5262": 16000000.}

# Chopper facts per driver section, each from the document in "src":
#   off_base  slow decay lasts off_base + 32*TOFF clocks
#   tbl       comparator blank time in clocks for TBL 0..3
#   toff1_tbl smallest TBL that TOFF=1 may be used with
#   band      chopper frequency Trinamic recommends for SpreadCycle (Hz)
#   tbl_rec   TBL values the datasheet recommends "for most applications"
CHOPPER = {
    "tmc2209": {"off_base": 24, "tbl": (16, 24, 32, 40), "toff1_tbl": 2,
                "band": (16000., 30000.), "tbl_rec": (0, 1),
                "src": "ds2209", "where": "section 5.5.1 (CHOPCONF) and chapter 7"},
    "tmc2208": {"off_base": 24, "tbl": (16, 24, 32, 40), "toff1_tbl": 2,
                "band": None, "tbl_rec": (0, 1),
                "src": "ds2225", "where": "section 5.4.1 (CHOPCONF)"},
    "tmc5160": {"off_base": 24, "tbl": (16, 24, 36, 54), "toff1_tbl": 2,
                "band": (16000., 30000.), "tbl_rec": (1, 2),
                "src": "ds2160", "where": "section 5.3.2 (CHOPCONF) and chapter 7"},
    # TMC2240: the datasheet gives two answers for TOFF 1 (table 13: a blank
    # time of at least 24 clocks, TBL >= 1; CHOPCONF register table: TBL >= 2).
    # The stricter one decides "OK"; TBL 1 gets a note. Its off time is
    # 24 + 32*TOFF in table 13 and the register table, while its own worked
    # example uses (tOFF*fCLK - 12)/32; the tables' figure is used here (with
    # 12, stock toff 3 would estimate 28.9 kHz instead of 26.0 kHz).
    "tmc2240": {"off_base": 24, "tbl": (16, 24, 36, 54), "toff1_tbl": 2,
                "toff1_both": 1,
                "band": (25000., 40000.), "tbl_rec": (1, 2), "tbl0_external": True,
                "src": "ds2240", "where": "SpreadCycle chapter, tables 13 and 14"},
    "tmc2660": {"off_base": 12, "tbl": (16, 24, 36, 54), "toff1_tbl": 1,
                "band": None, "tbl_rec": None, "max_sum": 15,
                # Klipper's own start-up check (tmc2660.py, chm 0)
                "max_raw_sum": 15,
                "src": "ds2660", "where": "sections 6.6 and 9"},
}
# Share of a chopper cycle the two slow decay phases take, by the datasheets'
# own rule of thumb ("about 30%-70% ... in standstill", worked example 50%):
# TMC2209 chapter 7, TMC2160A chapter 7, TMC2240 SpreadCycle chapter.
SLOW_SHARE = (0.30, 0.50, 0.70)

# StealthChop PWM frequency as a fraction of the clock for PWM_FREQ 0..3
# (TMC2209 table 6.1, TMC2160A section 5.3.4, TMC2240 StealthChop2 chapter)
PWM_FREQ = (2. / 1024, 2. / 683, 2. / 512, 2. / 410)
PWM_BAND = (20000., 50000.)     # "good for most applications", same places

# Driver options Klipper's module reads for each section (the names of its
# set_config_field calls). Used when the running printer cannot be asked.
KLIPPER_OPTIONS = {
    "tmc2130": ("toff", "hstrt", "hend", "tbl", "vhighfs", "vhighchm", "semin",
                "seup", "semax", "sedn", "seimin", "sgt", "sfilt", "iholddelay",
                "pwm_ampl", "pwm_grad", "pwm_freq", "pwm_autoscale", "freewheel",
                "tpowerdown"),
    "tmc2208": ("multistep_filt", "toff", "hstrt", "hend", "tbl", "iholddelay",
                "pwm_ofs", "pwm_grad", "pwm_freq", "pwm_autoscale",
                "pwm_autograd", "freewheel", "pwm_reg", "pwm_lim", "tpowerdown"),
    "tmc2209": ("multistep_filt", "toff", "hstrt", "hend", "tbl", "semin",
                "seup", "semax", "sedn", "seimin", "iholddelay", "pwm_ofs",
                "pwm_grad", "pwm_freq", "pwm_autoscale", "pwm_autograd",
                "freewheel", "pwm_reg", "pwm_lim", "tpowerdown", "sgthrs"),
    "tmc2240": ("offset_sin90", "multistep_filt", "toff", "hstrt", "hend", "fd3",
                "disfdcc", "chm", "tbl", "vhighfs", "vhighchm", "tpfd", "diss2g",
                "diss2vs", "semin", "seup", "semax", "sedn", "seimin", "sgt",
                "sfilt", "iholddelay", "irundelay", "pwm_ofs", "pwm_grad",
                "pwm_freq", "pwm_autoscale", "pwm_autograd", "freewheel",
                "pwm_reg", "pwm_lim", "tpowerdown", "sg4_thrs",
                "sg4_angle_offset", "slope_control"),
    "tmc2660": ("tbl", "rndtf", "hdec", "chm", "hend", "hstrt", "toff", "seimin",
                "sedn", "semax", "seup", "semin", "sfilt", "sgt", "slph", "slpl",
                "diss2g", "ts2g"),
    "tmc5160": ("multistep_filt", "toff", "hstrt", "hend", "fd3", "disfdcc",
                "chm", "tbl", "vhighfs", "vhighchm", "tpfd", "diss2g", "diss2vs",
                "semin", "seup", "semax", "sedn", "seimin", "sgt", "sfilt",
                "drvstrength", "bbmclks", "bbmtime", "filt_isense", "iholddelay",
                "pwm_ofs", "pwm_grad", "pwm_freq", "pwm_autoscale",
                "pwm_autograd", "freewheel", "pwm_reg", "pwm_lim", "tpowerdown"),
    "tmc5262": ("offset_sin90", "multistep_filt", "toff", "hstrt", "hend", "fd3",
                "disfdcc", "chm", "tbl", "tpfd", "iholddelay", "irundelay",
                "tpowerdown", "slope_control"),
}
# Fields another tool may set in the driver that Klipper has no printer.cfg
# option for: they can be set until the next restart, never saved.
NOT_SAVEABLE = ("faststandstill", "small_hysteresis", "sg4_filt_en",
                "overvoltage_vth")

CHIPS = {"tmc2130": "TMC2130", "tmc2208": "TMC2208, TMC2224, TMC2225",
         "tmc2209": "TMC2209, TMC2226", "tmc2240": "TMC2240",
         "tmc2660": "TMC2660", "tmc5160": "TMC5160, TMC2160",
         "tmc5262": "TMC5262"}

# Kept for results stored by 0.40.2 and earlier and for code that reads them:
# the label is empty for every driver type.
TESTED = {}
UNTESTED = ""


def tested_label(dtype):
    return ""


# ------------------------------------------------------------------ what it can do
def capabilities(dtype, options=None):
    """[{"what", "yes", "why"}] for a driver section name such as "tmc2209".
    options: the driver_* fields the running Klipper reads for it (without
    the prefix); Klipper v0.14's list is used when not given."""
    opts = set(options if options is not None else KLIPPER_OPTIONS.get(dtype, ()))
    out = []

    def row(what, yes, why=""):
        out.append({"what": what, "yes": bool(yes), "why": why})

    row("SpreadCycle chopper settings (toff, hstrt, hend, tbl)",
        {"toff", "hstrt", "hend", "tbl"} <= opts)
    row("Passive fast decay (tpfd)", "tpfd" in opts,
        "" if "tpfd" in opts else "Klipper's [%s] section has no tpfd option" % dtype)
    stealth = "pwm_freq" in opts
    if dtype == "tmc5262":
        why = ("the chip has StealthChop+, but Klipper's [tmc5262] section has no "
               "option to switch it on or tune it")
    elif dtype == "tmc2660":
        why = "Klipper's [tmc2660] section has no StealthChop option"
    else:
        why = ""
    row("StealthChop (quiet mode)", stealth, why)
    readback = dtype in ("tmc2208", "tmc2209", "tmc2240", "tmc5160")
    row("StealthChop self-tuning read-back (what the driver learned)",
        stealth and readback,
        "" if stealth and readback else
        ("no StealthChop here" if not stealth else
         "Klipper's [%s] module has no register to read the learned values from"
         % dtype))
    sg = {"tmc2130": "StallGuard2", "tmc5160": "StallGuard2",
          "tmc2209": "StallGuard4, which only works while the driver is in "
                     "StealthChop",
          "tmc2240": "StallGuard2 in SpreadCycle and StallGuard4 in StealthChop"}
    if dtype in sg:
        row("Stall detection for sensorless homing", True, sg[dtype])
    elif dtype == "tmc2660":
        row("Stall detection for sensorless homing", False,
            "the chip has StallGuard2, but Klipper's [tmc2660] section offers no "
            "virtual endstop")
    elif dtype == "tmc5262":
        row("Stall detection for sensorless homing", False,
            "the chip has StallGuard, but Klipper's [tmc5262] section offers no "
            "virtual endstop")
    else:
        row("Stall detection for sensorless homing", False,
            "this driver family has no StallGuard")
    cool = "semin" in opts
    if cool and dtype == "tmc2660":
        row("CoolStep (current follows the load)", True,
            "Klipper offers no coolstep_threshold for it; it follows the chip's "
            "own settings")
    else:
        row("CoolStep (current follows the load)", cool,
            "" if cool else ("this driver family has no CoolStep"
                             if dtype == "tmc2208" else
                             "Klipper's [%s] section has no CoolStep options" % dtype))
    high = "vhighfs" in opts
    row("High-speed mode (high_velocity_threshold)", high,
        "" if high else ("this driver has no high-speed threshold"
                         if dtype in ("tmc2209", "tmc2208") else
                         "Klipper's [%s] section has no option for it" % dtype))
    row("Measured supply voltage and chip temperature", dtype == "tmc2240",
        "" if dtype == "tmc2240" else "only the TMC2240 measures them")
    if dtype == "tmc2660":
        row("Microstep interpolation at any microstep setting", False,
            "the TMC2660 interpolates only at 16 microsteps")
    row("Phase correction", True)
    return out


# ------------------------------------------------------------------ chopper
def effective_hysteresis(hstrt, hend):
    """Hysteresis at the start of a chopper cycle, in the driver's units:
    HEND stands for -3..12 and HSTRT adds 1..8 (CHOPCONF tables of every
    datasheet in SOURCES)."""
    return (int(hstrt) + 1) + (int(hend) - 3)


def split_hysteresis(total, limit=16):
    """(hstrt, hend) register values for an effective start hysteresis.
    About a quarter of it goes to the start part (AN-001: "20%-30% of the
    hysteresis value to hysteresis start setting"); the sum stays within
    the limit (16; 15 on the TMC2660)."""
    total = max(-2, min(int(limit), int(total)))
    add = max(1, min(8, int(round(0.25 * total))))
    end = total - add
    if end > 12:
        add, end = total - 12, 12
    if end < -3:
        add, end = total + 3, -3
    return add - 1, end + 3


def slow_decay_time(dtype, toff, clock=None):
    """Seconds one slow decay phase lasts, or None when not known."""
    ch = CHOPPER.get(dtype)
    clock = clock or CLOCK.get(dtype)
    if not ch or not clock or not toff:
        return None
    return (ch["off_base"] + 32 * int(toff)) / clock


def blank_time(dtype, tbl, clock=None):
    ch = CHOPPER.get(dtype)
    clock = clock or CLOCK.get(dtype)
    if not ch or not clock or tbl is None or not 0 <= int(tbl) <= 3:
        return None
    return ch["tbl"][int(tbl)] / clock


def chopper_frequency(dtype, toff, clock=None):
    """Estimated SpreadCycle chopper frequency (low, typical, high) in Hz
    for a TOFF, from the datasheets' rule that the two slow decay phases
    make up 30 to 70 % of a cycle (50 % in their worked example). An
    estimate: the real frequency depends on motor, current and hysteresis."""
    tsd = slow_decay_time(dtype, toff, clock)
    if not tsd:
        return None
    hi, mid, lo = (s / (2. * tsd) for s in SLOW_SHARE[::-1])
    return lo, mid, hi


def toff_for(dtype, target_hz, clock=None, share=0.5):
    """TOFF whose slow decay gives the target chopper frequency, by the
    datasheets' worked example: tOFF = 1/f * share * 1/2 and
    TOFF = (tOFF * fCLK - off_base) / 32."""
    ch = CHOPPER.get(dtype)
    clock = clock or CLOCK.get(dtype)
    if not ch or not clock:
        return None
    toff = (share / (2. * target_hz) * clock - ch["off_base"]) / 32.
    return max(2, min(15, int(round(toff))))


def hysteresis_floor(voltage, inductance, resistance, peak_current, t_blank,
                     t_slow, full_scale_peak):
    """Lower limit for the start hysteresis (driver units), TMC2660
    datasheet section 9.1:
        dI_blank = V * t_blank / L
        dI_slow  = R * I_peak * 2 * t_slow / L
        hysteresis start >= (dI_blank + dI_slow) * 2 * 248 * (CS+1)/32 / I_peak
    (CS+1)/32 / I_peak is one over the peak current the driver gives at its
    largest current setting, passed here as full_scale_peak. Its worked
    example (7.5 mH, 4.5 ohm, 1.41 A peak at CS=31, 24 V, 2 us, 5 us) gives
    5.2, and it adds: "A value in the range 6 to 10 can be used"."""
    if min(voltage, inductance, resistance, peak_current, t_blank, t_slow,
           full_scale_peak) <= 0:
        return None
    d_blank = voltage * t_blank / inductance
    d_slow = resistance * peak_current * 2. * t_slow / inductance
    return (d_blank + d_slow) * 2. * 248. / full_scale_peak


def full_scale_peak(run_current, irun):
    """Peak coil current at the driver's largest current setting, from the
    run current (RMS) and the IRUN the driver holds for it (0..31)."""
    if not run_current or irun is None:
        return None
    return run_current * math.sqrt(2.) * 32. / (int(irun) + 1)


# ------------------------------------------------------------------ StealthChop
def stealth_low_limit(dtype, tbl, pwm_freq, voltage, resistance):
    """Lowest motor current StealthChop can regulate (A):
    I = t_blank * f_PWM * V / R_coil (TMC2209 6.3.1, TMC2160A 6.3.1, TMC2225
    6.3.1, TMC2240 StealthChop2 chapter). The clock cancels out."""
    ch = CHOPPER.get(dtype)
    if (not ch or tbl is None or pwm_freq is None or not voltage
            or not resistance or not 0 <= int(pwm_freq) <= 3
            or not 0 <= int(tbl) <= 3):
        return None
    return ch["tbl"][int(tbl)] * PWM_FREQ[int(pwm_freq)] * voltage / resistance


def pwm_frequency(dtype, pwm_freq, clock=None):
    clock = clock or CLOCK.get(dtype)
    if not clock or pwm_freq is None or not 0 <= int(pwm_freq) <= 3:
        return None
    return clock * PWM_FREQ[int(pwm_freq)]


# ------------------------------------------------------------------ speeds
def step_distance(rotation_distance, full_steps, microsteps, gear_ratio=1.):
    """mm the axis moves per microstep, gear ratio included (as Klipper's
    own stepper code works it out)."""
    if not rotation_distance or not full_steps or not microsteps:
        return None
    return rotation_distance / (full_steps * microsteps * (gear_ratio or 1.))


def threshold_speed(dtype, tstep, step_dist, microsteps, clock=None):
    """Axis speed (mm/s) at which the driver's step timer equals a TSTEP
    threshold: TSTEP = fCLK / (1/256-microstep rate) (TMC2160A section 5.2).
    None for "never" (0 or the largest value)."""
    clock = clock or CLOCK.get(dtype)
    if not clock or not step_dist or not microsteps or not tstep:
        return None
    if int(tstep) >= 0xfffff:
        return None
    return clock * (step_dist * microsteps / 256.) / int(tstep)


# ------------------------------------------------------------------ findings
OK, NOTE, WARN = "ok", "note", "warn"


def _f(level, title, text, source=None):
    return {"level": level, "title": title, "text": text,
            "source": SOURCES.get(source, source) if source else None}


def _khz(hz):
    return "%.0f" % (hz / 1000.)


def stealth_in_use(dtype, fields):
    """True when the driver runs in StealthChop while the motor moves.
    Klipper switches the mode with en_pwm_mode (en_spreadcycle on the
    TMC2208/2209) and sets TPWMTHRS to its largest value when no
    stealthchop_threshold is given: StealthChop is then used at standstill
    only (StealthChop while TSTEP >= TPWMTHRS, TMC2160A section 5.2)."""
    if "en_spreadcycle" in fields:
        on = not fields.get("en_spreadcycle")
    else:
        on = bool(fields.get("en_pwm_mode"))
    t = fields.get("tpwmthrs")
    return on and (t is None or int(t) < 0xfffff)


def stealth_enabled(fields):
    if "en_spreadcycle" in fields:
        return not fields.get("en_spreadcycle")
    return bool(fields.get("en_pwm_mode"))


def current_setting(fl):
    """The driver's current setting 0..31 (irun; cs on the TMC2660), or None."""
    v = fl.get("irun")
    if v is None:
        v = fl.get("cs")
    return None if v is None else int(v)


def hysteresis_limit(dtype):
    """Largest start hysteresis (hstrt part plus hend part) MotionCal will
    ask for: 16, the datasheets' limit at the largest current setting. On
    the TMC2660 Klipper refuses to start when the raw driver_HSTRT +
    driver_HEND is above 15 (klippy/extras/tmc2660.py, SpreadCycle), and
    the start hysteresis is that raw sum less 2, so 13 there (0.44.1)."""
    ch = CHOPPER.get(dtype) or {}
    lim = ch.get("max_sum", 16)
    raw = ch.get("max_raw_sum")
    if raw is not None:
        lim = min(lim, raw - 2)
    return lim


def chopper_problem(dtype, toff, hstrt, hend, tbl=None, chm=None):
    """Why a SpreadCycle chopper setting may not be used on this driver,
    or None (0.44.1). Every rule that would make Klipper refuse to start
    after a save, or that the datasheet forbids:
      toff 1-15 (0 switches the driver off), hstrt 0-7, hend 0-15 (the
      field widths Klipper's tmc*.py hold driver_TOFF/HSTRT/HEND to);
      start hysteresis (hstrt+1)+(hend-3) at most 16 (datasheets);
      TMC2660 in SpreadCycle (chm 0): raw hstrt + hend at most 15
      (Klipper's start-up check in tmc2660.py);
      toff 1 only with the blank time the datasheet asks for (tbl known)."""
    try:
        toff, hstrt, hend = int(toff), int(hstrt), int(hend)
    except (TypeError, ValueError):
        return "toff, hstrt and hend must be whole numbers"
    if not 1 <= toff <= 15:
        return "toff must be 1 to 15 (0 would switch the driver off)"
    if not 0 <= hstrt <= 7 or not 0 <= hend <= 15:
        return "hstrt must be 0-7 and hend 0-15"
    if effective_hysteresis(hstrt, hend) > 16:
        return "hstrt + hend too large (TMC limit)"
    ch = CHOPPER.get(str(dtype or "").lower()) or {}
    raw = ch.get("max_raw_sum")
    if raw is not None and not chm and hstrt + hend > raw:
        return ("hstrt %d + hend %d is %d; on the %s Klipper refuses to start "
                "when driver_HSTRT + driver_HEND is above %d"
                % (hstrt, hend, hstrt + hend, CHIPS.get(dtype, dtype), raw))
    if tbl is not None and toff == 1:
        try:
            tbl = int(tbl)
        except (TypeError, ValueError):
            tbl = None
        need = ch.get("toff1_tbl")
        if tbl is not None and need is not None and tbl < need:
            return ("toff 1 needs tbl %d or more on the %s (the driver has "
                    "tbl %d); its datasheet does not allow toff 1 with a "
                    "shorter blank time" % (need, CHIPS.get(dtype, dtype), tbl))
    return None


# -- CoolStep: configured is not the same as acting
COOL_OFF, COOL_ACTIVE, COOL_IDLE, COOL_UNKNOWN = "off", "active", "idle", "unknown"
_COOL_SRC = {
    "tmc2209": "TMC2209 datasheet rev. 1.09, TCOOLTHRS register (section 5.2) and "
               "section 12.2",
    "tmc5160": "TMC2160A datasheet rev. 1.10 (the TMC5160's driver stage), "
               "section 5.2",
    "tmc2240": "TMC2240 datasheet, TCOOLTHRS register",
    "tmc2660": "TMC2660 datasheet, sections 5 and 6.7",
}


def coolstep_state(dtype, fl):
    """(state, reason) for the CoolStep settings a driver holds.

    semin > 0 only configures CoolStep. It acts in a speed window:
      TMC2209  TCOOLTHRS >= TSTEP > TPWMTHRS, "only with StealthChop"; going
               to SpreadCycle "also disables CoolStep and StallGuard"
               (datasheet rev. 1.09, TCOOLTHRS register and section 12.2)
      TMC5160  TCOOLTHRS >= TSTEP >= THIGH (TMC2160A rev. 1.10, section 5.2)
      TMC2240  the same window (its TCOOLTHRS register)
    TSTEP is a time, so "TCOOLTHRS >= TSTEP" is never true with TCOOLTHRS 0,
    which is what Klipper writes unless coolstep_threshold is set.
    The TMC2660 has no such threshold in Klipper: semin alone decides there.
    Other drivers: the conditions were not read, so the answer is "unknown"."""
    semin = fl.get("semin")
    if semin is None:
        return None, None
    if int(semin) == 0:
        return COOL_OFF, None
    if dtype == "tmc2660":
        return COOL_ACTIVE, None
    if dtype not in ("tmc2209", "tmc5160", "tmc2240"):
        return COOL_UNKNOWN, ("when CoolStep acts on this driver was not read for "
                              "this version of MotionCal")
    if dtype == "tmc2209" and not stealth_in_use(dtype, fl):
        return COOL_IDLE, ("on this driver CoolStep works only in StealthChop, "
                           "and this motor runs in SpreadCycle")
    tcool = fl.get("tcoolthrs")
    if tcool is None:
        return COOL_UNKNOWN, "its speed threshold (tcoolthrs) could not be read"
    tcool = int(tcool)
    if tcool == 0:
        return COOL_IDLE, ("no CoolStep threshold is set (tcoolthrs 0; printer.cfg "
                           "has no coolstep_threshold), so there is no speed at "
                           "which it switches on")
    if dtype == "tmc2209":
        tp = fl.get("tpwmthrs")
        if tp is not None and int(tp) >= tcool:
            return COOL_IDLE, ("its speed window is empty (the driver leaves "
                               "StealthChop before the CoolStep threshold is "
                               "reached)")
    else:
        th = fl.get("thigh")
        if th is not None and int(th) > tcool:
            return COOL_IDLE, ("its speed window is empty (the high-speed "
                               "threshold lies below the CoolStep threshold)")
    return COOL_ACTIVE, None


def stall_field(dtype, fl):
    """(field name, what it is) of the StallGuard threshold CoolStep reads."""
    if dtype == "tmc2209":
        return "sgthrs", "StallGuard4"
    if dtype == "tmc2240" and stealth_in_use(dtype, fl):
        return "sg4_thrs", "StallGuard4"
    return "sgt", "StallGuard2"


def hysteresis_info(d, toff=None, tbl=None):
    """What the TMC2660 formula says for this motor, or (None, why not).
    Returns ({"floor", "floor_other", "now", "limit", "can_meet"}, None)."""
    dtype = d.get("type")
    fl = d.get("fields") or {}
    motor = d.get("motor") or {}
    toff = fl.get("toff") if toff is None else toff
    tbl = fl.get("tbl") if tbl is None else tbl
    cs = current_setting(fl)
    need = [k for k, v in (("the motor's resistance", motor.get("resistance")),
                           ("the motor's inductance", motor.get("inductance")),
                           ("the supply voltage", d.get("voltage")),
                           ("the run current", d.get("run_current")))
            if not v]
    if cs is None:
        need.append("the driver's current setting (irun)")
    tsd = slow_decay_time(dtype, toff, d.get("clock"))
    tb = blank_time(dtype, tbl, d.get("clock"))
    if tsd is None or tb is None:
        need.append("the driver's clock and chopper timing")
    if need:
        return None, "needs " + ", ".join(need)
    peak = d["run_current"] * math.sqrt(2.)
    fsp = full_scale_peak(d["run_current"], cs)
    floor = hysteresis_floor(d["voltage"], motor["inductance"], motor["resistance"],
                             peak, tb, tsd, fsp)
    # A doubt that is not settled: the datasheet defines I_COIL as the peak
    # coil current "at the maximum motor current setting CS", which can be
    # read two ways. Read here as the peak at the setting in use (the worked
    # example, at CS 31, fits both). Read as the peak at CS 31, the factor
    # (CS+1)/32 stays in the result, which is then lower by that factor. At
    # CS 31 both agree; the finding states both figures below it.
    other = floor * (cs + 1) / 32.
    lim = hysteresis_limit(dtype)
    return {"floor": floor, "floor_other": other if cs != 31 else None,
            "now": effective_hysteresis(fl["hstrt"], fl["hend"]),
            "limit": lim, "can_meet": floor <= lim}, None


# The lower-limit formula is printed in one datasheet only, the TMC2660's.
# 0.40.0 showed its result on every driver (as a hint, with the source
# named); on a real TMC2240 it asked for 30.6 where the driver takes 16 at
# most. A formula from another chip's datasheet has no place on a card for
# this one, so since 0.40.1 it is applied to the TMC2660 alone.
HYST_FORMULA = ("tmc2660",)

# What the other drivers' own datasheets say instead, where that sentence
# was read ("a low to medium default value for the hysteresis (for example,
# effective hysteresis = 4)" which "normally fits most applications"; none
# of them prints a formula). A driver that is not listed gets the line
# without that half.
HYST_TYPICAL = {
    "tmc2209": ("ds2209", "section 7.1"),
    "tmc5160": ("ds2160", "section 7.1"),
    "tmc2240": ("ds2240", "SpreadCycle chopper chapter, at table 14"),
}


def hysteresis_formula(dtype):
    """True where Trinamic's lower-limit formula for the hysteresis belongs
    to the driver's own datasheet (the TMC2660)."""
    return dtype in HYST_FORMULA


def hysteresis_not_checked(dtype, eff, extruder=False):
    """The "not checked" line for a driver whose datasheet has no formula."""
    why = "Trinamic gives no hysteresis formula for this driver"
    typ = HYST_TYPICAL.get(dtype)
    if typ:
        why += ("; its datasheet says a start hysteresis of around 4 normally "
                "fits (%s, %s)" % (SOURCES[typ[0]], typ[1]))
    why += (". Yours is %d now. The %s (Experimental) is the "
            "way to find the quietest setting on this printer"
            % (eff, "extruder driver tune" if extruder else "measured driver test"))
    return {"what": "Hysteresis", "why": why}



def findings(d):
    """Checks of the settings a driver holds now.

    d: {"type", "fields" {name: value read from the driver}, "run_current",
        "hold_current", "voltage", "motor" (record or None),
        "rotation_distance", "full_steps", "microsteps", "gear_ratio"}
    Returns (findings, skipped): findings as [{"level", "title", "text",
    "source"}], skipped as [{"what", "why"}] for checks that could not be
    made."""
    dtype = d.get("type")
    fl = d.get("fields") or {}
    motor = d.get("motor") or {}
    out, skipped = [], []
    ch = CHOPPER.get(dtype)
    toff, tbl = fl.get("toff"), fl.get("tbl")
    hstrt, hend = fl.get("hstrt"), fl.get("hend")
    src = ch["src"] if ch else None
    where = (", " + ch["where"]) if ch else ""

    def cite(extra=""):
        return (SOURCES[src] + where + extra) if src else None

    # -- TOFF / TBL
    if not ch:
        skipped.append({"what": "Chopper timing rules (toff, tbl, chopper frequency)",
                        "why": "Trinamic's datasheet for this driver was not read "
                               "for this version of MotionCal"})
    elif toff is None or tbl is None:
        skipped.append({"what": "Chopper timing rules",
                        "why": "toff or tbl could not be read from the driver"})
    elif int(toff) == 0:
        out.append(_f(NOTE, "The driver is switched off right now (toff 0)",
                      "A driver without an enable pin is switched off by Klipper "
                      "with toff while its motor is disabled. The chopper checks "
                      "need the motor enabled: home the printer and open this "
                      "page again."))
    else:
        toff, tbl = int(toff), int(tbl)
        both = ch.get("toff1_both")         # a second, lower figure in the datasheet
        if toff == 1 and both is not None and both <= tbl < ch["toff1_tbl"]:
            out.append(_f(NOTE, "toff 1 with tbl %d: the datasheet gives two answers" % tbl,
                          "For toff 1 this driver's datasheet asks for a blank time "
                          "of at least 24 clock cycles (tbl 1) in one place and for "
                          "tbl 2 or higher in another. Here tbl is %d (%d clock "
                          "cycles): allowed by the first, not by the second."
                          % (tbl, ch["tbl"][tbl]),
                          SOURCES[src] + ", table 13 and the CHOPCONF register"))
        elif toff == 1 and tbl < ch["toff1_tbl"]:
            out.append(_f(WARN, "toff 1 is used with too short a blank time (tbl %d)" % tbl,
                          "Trinamic allows toff 1 only together with tbl %d or higher "
                          "on this driver; here tbl is %d (%d clock cycles). With a "
                          "shorter blank time the driver can misread the coil current "
                          "right after it switches."
                          % (ch["toff1_tbl"], tbl, ch["tbl"][tbl]),
                          cite()))
        else:
            out.append(_f(OK, "toff and tbl fit together",
                          "toff %d with tbl %d (%d clock cycles) is a combination "
                          "Trinamic allows." % (toff, tbl, ch["tbl"][tbl]), cite()))
        if ch.get("tbl0_external") and tbl == 0:
            out.append(_f(WARN, "tbl 0 needs a slow external clock",
                          "On this driver the shortest blank time (16 clock cycles) "
                          "is only for an external clock of 8 MHz or less. Klipper "
                          "runs it on its internal 12.5 MHz clock, where tbl must "
                          "be 1 or higher.", cite()))
        est = chopper_frequency(dtype, toff, d.get("clock"))
        if est is None:
            skipped.append({"what": "Chopper frequency",
                            "why": "the clock this driver runs on is not known to "
                                   "MotionCal"})
        else:
            lo, mid, hi = est
            tsd = slow_decay_time(dtype, toff, d.get("clock"))
            txt = ("toff %d gives slow decay phases of %.1f µs. By Trinamic's rule "
                   "of thumb (the two slow decay phases take 30 to 70 %% of a "
                   "cycle) the chopper then runs at roughly %s to %s kHz, about "
                   "%s kHz in the middle. This is an estimate from toff alone, "
                   "not a measurement." % (toff, tsd * 1e6, _khz(lo), _khz(hi),
                                          _khz(mid)))
            band = ch["band"]
            if band is None:
                out.append(_f(NOTE, "Chopper frequency: about %s kHz (estimate)" % _khz(mid),
                              txt + " The band Trinamic recommends for this driver "
                              "was not looked up, so it is not judged here.", cite()))
            else:
                bt = "Trinamic recommends %s to %s kHz for SpreadCycle on this driver." % (
                    _khz(band[0]), _khz(band[1]))
                if lo > band[1] or hi < band[0]:
                    side = "above" if lo > band[1] else "below"
                    out.append(_f(WARN, "Chopper frequency is %s the recommended band" % side,
                                  txt + " " + bt + (
                                      " Too high a frequency means more switching "
                                      "losses and heat in the driver."
                                      if side == "above" else
                                      " Too low a frequency can become audible."),
                                  cite()))
                elif not band[0] <= mid <= band[1]:
                    side = "upper" if mid > band[1] else "lower"
                    out.append(_f(NOTE, "Chopper frequency is at the %s edge of the "
                                  "recommended band" % side, txt + " " + bt, cite()))
                else:
                    out.append(_f(OK, "Chopper frequency is inside the recommended band",
                                  txt + " " + bt, cite()))

    # -- hysteresis
    if hstrt is not None and hend is not None and toff:
        eff = effective_hysteresis(hstrt, hend)
        # the datasheet's limit (not Klipper's raw TMC2660 rule, below)
        lim = (CHOPPER.get(dtype) or {}).get("max_sum", 16)
        cs = current_setting(fl)
        if int(fl.get("chm") or 0) == 1:
            skipped.append({"what": "Hysteresis",
                            "why": "the driver runs the constant off-time chopper "
                                   "(chm 1), where hstrt and hend set the fast "
                                   "decay time and a sine offset instead"})
        else:
            # the datasheets limit the sum only at the largest current
            # setting: "At a current setting of max. 30 ... the sum is not
            # limited" (TMC2209 table 7.1; the same in TMC2160A chapter 7,
            # TMC2240 table 14, TMC2660 section 9.1)
            if eff > lim and cs == 31:
                out.append(_f(WARN, "hstrt and hend add up to more than the driver allows",
                              "hstrt %d and hend %d give a start hysteresis of %d. "
                              "At the largest current setting (irun 31), which this "
                              "driver is at, the limit is %d."
                              % (hstrt, hend, eff, lim), cite()))
            raw = (CHOPPER.get(dtype) or {}).get("max_raw_sum")
            if raw is not None and int(hstrt) + int(hend) > raw:
                # 0.44.1 (audit S2 S1): Klipper's own start-up check
                out.append(_f(WARN, "hstrt and hend are above what Klipper "
                              "accepts at start-up",
                              "hstrt %d + hend %d is %d. Klipper refuses to "
                              "start when driver_HSTRT + driver_HEND is above "
                              "%d on this driver (klippy/extras/tmc2660.py), "
                              "so these values must not go into printer.cfg."
                              % (hstrt, hend, int(hstrt) + int(hend), raw),
                              cite()))
            formula = hysteresis_formula(dtype)
            info, why = hysteresis_info(d) if formula else (None, None)
            if not formula:
                # 0.40.1: no formula in this driver's own datasheet, so
                # nothing is judged and nothing counts against the driver
                skipped.append(hysteresis_not_checked(dtype, eff, is_extruder(d)))
            elif info is None:
                skipped.append({"what": "What Trinamic's lower-limit formula says "
                                        "about the hysteresis (start hysteresis is "
                                        "%d now)" % eff,
                                "why": why + (": choose the motor below"
                                              if not motor else "")})
            else:
                floor = info["floor"]
                base = ("Start hysteresis is %d now (hstrt %d, hend %d). The "
                        "lower-limit formula of this driver's datasheet gives "
                        "%.1f for this motor at %.0f V and %.2f A."
                        % (eff, hstrt, hend, floor, d["voltage"], d["run_current"]))
                if info["floor_other"] is not None:
                    base += (" The datasheet's wording can also be read so that "
                             "the result is %.1f." % info["floor_other"])
                cit = SOURCES["ds2660"] + ", section 9.1"
                if eff >= floor:
                    out.append(_f(OK, "Hysteresis is above the formula's lower limit",
                                  base, cit))
                else:
                    more = ("" if info["can_meet"] else
                            " That is more than the driver can be set to (%d): the "
                            "formula cannot be met with this motor and voltage."
                            % lim)
                    out.append(_f(NOTE, "Hysteresis is below what the datasheet's formula gives",
                                  base + more + " This is information, not a fault: "
                                  "the datasheet's own worked example ends with a "
                                  "range to try, not one value. The measured driver "
                                  "test (Experimental) is the way to find the "
                                  "quietest setting on this printer.", cit))

    # -- CoolStep
    state, why = coolstep_state(dtype, fl)
    semin = fl.get("semin")
    csrc = _COOL_SRC.get(dtype)
    if state == COOL_OFF:
        out.append(_f(OK, "CoolStep is off", "semin is 0, so the motor current "
                      "does not change with the load."))
    elif state == COOL_IDLE:
        out.append(_f(NOTE, "semin is set but CoolStep cannot act",
                      "semin is %d, which configures CoolStep, but %s. As the "
                      "driver is set now, the motor current does not change with "
                      "the load." % (int(semin), why), csrc))
    elif state == COOL_UNKNOWN:
        out.append(_f(NOTE, "semin is set; whether CoolStep acts is not known",
                      "semin is %d, which configures CoolStep, but %s."
                      % (int(semin), why)))
    elif state == COOL_ACTIVE:
        sgf, sgname = stall_field(dtype, fl)
        sgv = fl.get(sgf)
        floor_txt = "a quarter" if fl.get("seimin") else "half"
        sd = step_distance(d.get("rotation_distance"), d.get("full_steps"),
                           d.get("microsteps"), d.get("gear_ratio") or 1.)
        sp = threshold_speed(dtype, fl.get("tcoolthrs"), sd, d.get("microsteps"),
                             d.get("clock"))
        above = (" above about %s" % speed_text(d, sp)) if sp else ""
        txt = ("CoolStep is active%s (semin %d): the driver lowers the motor "
               "current when it sees little load, down to %s of the run current "
               "(seimin %d). It reads the load from %s."
               % (above, int(semin), floor_txt, int(fl.get("seimin") or 0), sgname))
        if dtype == "tmc2240":
            txt += (" Trinamic: CoolStep requires that StallGuard be tuned before "
                    "it is used.")
            cite_cool = "TMC2240 datasheet, CoolStep chapter and TCOOLTHRS register"
        elif dtype == "tmc5160":
            txt += (" Trinamic: the StallGuard threshold should be tuned first, "
                    "because it sets the range CoolStep works in.")
            cite_cool = ("TMC2160A datasheet rev. 1.10 (the TMC5160's driver "
                         "stage), sections 5.2 and 12.3")
        elif dtype == "tmc2209":
            txt += (" Trinamic's datasheet derives CoolStep's settings from a "
                    "StallGuard threshold that was tuned on the motor (SEMIN from "
                    "SGTHRS).")
            cite_cool = ("TMC2209 datasheet rev. 1.09, TCOOLTHRS register and "
                         "sections 12.2 and 12.3")
        else:
            cite_cool = csrc
        txt += (" MotionCal cannot see whether the StallGuard setting (%s %s) was "
                "tuned on this printer." % (sgf, "unknown" if sgv is None else int(sgv)))
        if is_extruder(d):
            txt += (" On an extruder MotionCal gives no advice for or against "
                    "CoolStep and its proposal leaves it as it is.")
        else:
            txt += (" A current that changes with load also "
                    "changes the motor's vibration pattern, so a phase correction "
                    "table can lose accuracy when the load differs from the load it "
                    "was calibrated at.")
        cs = current_setting(fl)
        if dtype == "tmc2209" and cs is not None:
            need = 20 if fl.get("seimin") else 10
            if cs < need:
                txt += (" The datasheet allows seimin %d only with a current "
                        "setting of %d or more; irun is %d."
                        % (int(fl.get("seimin") or 0), need, cs))
        elif dtype == "tmc2240" and cs is not None and stealth_in_use(dtype, fl):
            need = 28 if fl.get("seimin") else 16
            if cs < need:
                txt += (" With StealthChop the datasheet allows seimin %d only "
                        "with a current setting of %d or more; irun is %d."
                        % (int(fl.get("seimin") or 0), need, cs))
        # a warning for a motion motor (it works against phase correction);
        # for an extruder a hint, since that reason does not apply
        out.append(_f(NOTE if is_extruder(d) else WARN, "CoolStep is active",
                      txt, cite_cool))

    # -- StealthChop on an extruder (0.40.2): a hint, never a warning
    hint = extruder_stealth_hint(d)
    if hint:
        out.append(hint)

    # -- StealthChop: automatic tuning needs the run current above a floor
    if "pwm_freq" in fl and stealth_in_use(dtype, fl):
        R, V = motor.get("resistance"), d.get("voltage")
        lim = stealth_low_limit(dtype, tbl, fl.get("pwm_freq"), V, R)
        fp = pwm_frequency(dtype, fl.get("pwm_freq"), d.get("clock"))
        ssrc = {"tmc2209": "ds2209", "tmc2208": "ds2225",
                "tmc2240": "ds2240"}.get(dtype, "ds2160")
        auto = fl.get("pwm_autoscale")
        if auto is not None and not int(auto):
            skipped.append({"what": "StealthChop's lowest current against the run "
                                    "current",
                            "why": "automatic tuning is switched off "
                                   "(pwm_autoscale 0), so its current floor does "
                                   "not apply"})
        elif lim is None:
            skipped.append({"what": "StealthChop's lowest current against the run "
                                    "current",
                            "why": "needs the motor's resistance and the supply "
                                   "voltage" + ("" if CHOPPER.get(dtype) else
                                                " (and this driver's datasheet "
                                                "was not read)")})
        else:
            scite = SOURCES[ssrc] + (", StealthChop2 chapter" if dtype == "tmc2240"
                                     else ", sections 6.1 and 6.3.1")
            base = ("StealthChop is in use. With tbl %d and pwm_freq %d%s the lowest "
                    "current its regulator can reach on this motor (%.2f ohm at "
                    "%.0f V) is about %.2f A. The driver tunes itself at "
                    "standstill with the run current, and that current must be "
                    "above this figure."
                    % (int(tbl), int(fl["pwm_freq"]),
                       (" (%s kHz)" % _khz(fp)) if fp else "", R, V, lim))
            run = d.get("run_current")
            if run and run < lim:
                out.append(_f(WARN, "StealthChop's automatic tuning cannot work at "
                              "this run current",
                              base + " The run current is %.2f A. A lower pwm_freq "
                              "or a shorter blank time lowers the figure." % run,
                              scite))
            else:
                out.append(_f(OK, "Run current is high enough for StealthChop's "
                              "automatic tuning", base, scite))
        if fp and not PWM_BAND[0] <= fp <= PWM_BAND[1]:
            out.append(_f(NOTE, "StealthChop PWM frequency is outside 20 to 50 kHz",
                          "pwm_freq %d is %s kHz on this driver's clock. Trinamic: "
                          "a setting in the range of 20 to 50 kHz is good for most "
                          "applications." % (int(fl["pwm_freq"]), _khz(fp)),
                          SOURCES[ssrc]))

    # -- geared motor
    gr = d.get("gear_ratio") or 1.
    if abs(gr - 1.) > 1e-6:
        out.append(_f(NOTE, "Geared motor: check its speed thresholds",
                      "This motor drives %s through a %.3g:1 gear. A speed "
                      "threshold only means what it says when it was worked out "
                      "with the gear ratio; a tool that uses rotation_distance "
                      "alone puts it at a motor speed %.3g times off. The switching "
                      "speeds shown here include the gear ratio, as Klipper's own "
                      "threshold options do."
                      % ("the filament" if is_extruder(d) else "its axis", gr, gr),
                      SOURCES["klipper"]))
    return out, skipped


# What Klipper's documentation says about the two modes, in MotionCal's
# words (0.40.2, at the owner's request). The page: "In general, spreadCycle mode
# provides greater torque and greater positional accuracy than stealthChop
# mode", and, on an extruder, that stealthChop "may or may not be an adequate
# mode for your particular printer".
EXTRUDER_STEALTH = (
    "Klipper's documentation says SpreadCycle generally gives more torque and "
    "better positional accuracy, and that StealthChop may or may not be "
    "adequate for an extruder. If the extruder clicks or under-extrudes, "
    "switch to SpreadCycle.")
EXTRUDER_STEALTH_TITLE = "StealthChop is on for the extruder"


def extruder_stealth_hint(d):
    """The hint for an extruder whose driver runs StealthChop while the
    motor turns, or None. Three cases, told apart from the registers as the
    card reads them:
      SpreadCycle always                       -> None
      StealthChop at standstill only           -> None (what Klipper sets up
        for `stealthchop_threshold: 0`: the gate is open and TPWMTHRS is at
        its largest value; the card's mode line already says so)
      StealthChop while turning                -> the hint; with a speed
        threshold it names the filament speed (and flow) below which it
        applies.
    A hint (NOTE), never a warning: both modes are in use on extruders, and
    MotionCal's proposal does not change the mode."""
    if not is_extruder(d):
        return None
    fl = d.get("fields") or {}
    if not stealth_in_use(d.get("type"), fl):
        return None
    title, lead = EXTRUDER_STEALTH_TITLE, ""
    t = fl.get("tpwmthrs")
    if t is not None and 0 < int(t) < 0xfffff:
        row = [s for s in speeds(d) if s["field"] == "tpwmthrs"]
        if row and row[0].get("speed") is not None:
            title += " below " + row[0]["text"]
            lead = "Above that speed the driver runs SpreadCycle. "
        else:
            title += " below a speed threshold"
            lead = ("The threshold is register value %d (TPWMTHRS); the speed "
                    "it stands for could not be worked out here. Above it the "
                    "driver runs SpreadCycle. " % int(t))
    return _f(NOTE, title, lead + EXTRUDER_STEALTH, "klipper_docs")


def is_extruder(d):
    """True when the motor is an extruder's (0.40.1): its distances are
    millimetres of filament, and the rules that belong to a motion axis
    (phase correction, sensorless homing) are not applied to it."""
    return (d or {}).get("kind") == "extruder"


def flow(speed, filament_diameter):
    """mm³/s of plastic for a filament speed in mm/s, or None."""
    if speed is None or not filament_diameter:
        return None
    return speed * math.pi * filament_diameter ** 2 / 4.


def speed_text(d, sp):
    """A switching speed in words: mm/s of toolhead travel for a motion
    motor; for an extruder mm/s of filament, and the flow that is when the
    filament diameter is known."""
    num = "%.0f" % sp if sp >= 10 else "%.1f" % sp
    if not is_extruder(d):
        return num + " mm/s"
    q = flow(sp, d.get("filament_diameter"))
    if q is None:
        return num + " mm/s of filament"
    return "%s mm/s of filament (%s mm³/s of flow with %g mm filament)" % (
        num, "%.0f" % q if q >= 10 else "%.1f" % q, d["filament_diameter"])


def speeds(d):
    """The speed thresholds the driver holds now: as axis speeds, or for an
    extruder as filament speeds and flow."""
    fl = d.get("fields") or {}
    sd = step_distance(d.get("rotation_distance"), d.get("full_steps"),
                       d.get("microsteps"), d.get("gear_ratio") or 1.)
    out = []
    for field, what, never in (
            ("tpwmthrs", "StealthChop below", "never (SpreadCycle at every speed)"),
            ("tcoolthrs", "CoolStep and stall detection above", "off"),
            ("thigh", "High-speed mode above", "off")):
        if field not in fl or fl[field] is None:
            continue
        v = int(fl[field])
        sp = threshold_speed(d.get("type"), v, sd, d.get("microsteps"), d.get("clock"))
        if field == "tpwmthrs" and not stealth_enabled(fl):
            text = "never (StealthChop is switched off)"
        elif field == "tpwmthrs" and v >= 0xfffff:
            text = "at standstill only"
        elif field == "tpwmthrs" and v == 0:
            text = "at every speed"
        elif v == 0 or v >= 0xfffff:
            text = never
        elif sp is None:
            text = "register value %d (speed not known)" % v
        else:
            text = speed_text(d, sp)
        if is_extruder(d) and field == "tcoolthrs":
            what = "CoolStep above"         # an extruder is never homed
        out.append({"field": field, "what": what, "value": v, "speed": sp,
                    "text": text})
    return out


# ------------------------------------------------------------------ take-over
KLIPPER_DEFAULTS = {     # stock values of Klipper's modules (same source)
    "tmc2130": {"toff": 4, "hstrt": 0, "hend": 7, "tbl": 1},
    "tmc2208": {"toff": 3, "hstrt": 5, "hend": 0, "tbl": 2},
    "tmc2209": {"toff": 3, "hstrt": 5, "hend": 0, "tbl": 2},
    "tmc2240": {"toff": 3, "hstrt": 5, "hend": 2, "tbl": 2},
    "tmc2660": {"toff": 4, "hstrt": 3, "hend": 3, "tbl": 2},
    "tmc5160": {"toff": 3, "hstrt": 5, "hend": 2, "tbl": 2},
    "tmc5262": {"toff": 3, "hstrt": 5, "hend": 2, "tbl": 2},
}


def nearest_toff(dtype, toff, band, clock=None):
    """The TOFF nearest to the one in use whose estimated chopper frequency
    (middle of the estimate) lies inside the band; the larger one on a tie.
    TOFF 1 is never chosen."""
    best = None
    for t in range(2, 16):
        est = chopper_frequency(dtype, t, clock)
        if est and band[0] <= est[1] <= band[1]:
            key = (abs(t - toff), -t)
            if best is None or key < best[0]:
                best = (key, t)
    return best[1] if best else None


def propose(d, coolstep=False, hysteresis=False):
    """What MotionCal would set for a driver.

    d as for findings(), plus "options": the driver_* fields this Klipper
    can save (without the prefix). coolstep: keep an active CoolStep.
    hysteresis: also set hstrt/hend from the datasheet's lower-limit
    formula, on a TMC2660 only (off by default; ignored on every other
    driver, see HYST_FORMULA). Returns {"rows", "missing", "notes",
    "fields", "hysteresis", "hysteresis_formula"}: rows are [{"field", "now", "proposed",
    "change", "reason", "source", "saveable"}]; fields is {field: value}
    for the rows that change; missing lists what a better proposal would
    need; hysteresis is what the formula says (or None)."""
    dtype = d.get("type")
    fl = d.get("fields") or {}
    motor = d.get("motor") or {}
    opts = set(d.get("options") if d.get("options") is not None
               else KLIPPER_OPTIONS.get(dtype, ()))
    ch = CHOPPER.get(dtype)
    rows, missing, notes = [], [], []

    def row(field, value, reason, source=None):
        now = fl.get(field)
        rows.append({"field": field, "now": now, "proposed": value,
                     "change": now is None or int(now) != int(value),
                     "reason": reason,
                     "source": SOURCES.get(source, source) if source else None,
                     "saveable": field in opts and field not in NOT_SAVEABLE})

    if fl.get("toff") == 0:
        return {"rows": [], "fields": {}, "missing": [], "hysteresis": None,
                "hysteresis_formula": hysteresis_formula(d.get("type")),
                "notes": ["The driver is switched off right now (toff 0), so its "
                          "settings cannot be judged. Home the printer first."]}
    # -- chopper timing: changed only where a rule is plainly broken
    toff, tbl = fl.get("toff"), fl.get("tbl")
    new_toff, new_tbl = toff, tbl
    if ch and toff is not None and tbl is not None:
        toff, tbl = int(toff), int(tbl)
        new_toff, new_tbl = toff, tbl
        band = ch["band"]
        est = chopper_frequency(dtype, toff, d.get("clock"))
        outside = bool(band and est and (est[0] > band[1] or est[2] < band[0]))
        pick = nearest_toff(dtype, toff, band, d.get("clock")) if outside else None
        if pick is not None:
            new_toff = pick
            e2 = chopper_frequency(dtype, new_toff, d.get("clock"))
            row("toff", new_toff,
                "the nearest off time that brings the chopper inside Trinamic's "
                "%s to %s kHz: about %s kHz (estimate), now about %s kHz" % (
                    _khz(band[0]), _khz(band[1]), _khz(e2[1]), _khz(est[1])),
                ch["src"])
        else:
            edge = bool(band and est and not band[0] <= est[1] <= band[1])
            row("toff", toff, "kept: %s" % (
                "its estimated chopper frequency overlaps Trinamic's band"
                if edge else
                "its chopper frequency is inside Trinamic's band" if band and est
                else "nothing in Trinamic's documents speaks against it"),
                ch["src"])
        if (new_toff == 1 and tbl < ch.get("toff1_both", ch["toff1_tbl"])) or (
                ch.get("tbl0_external") and tbl == 0):
            new_tbl = max(ch["toff1_tbl"] if new_toff == 1 else 0,
                          1 if ch.get("tbl0_external") else 0)
            row("tbl", new_tbl, "the shortest blank time Trinamic allows with "
                "these settings", ch["src"])
        else:
            row("tbl", tbl, "kept: allowed with toff %d" % new_toff, ch["src"])
    elif not ch:
        notes.append("Chopper timing (toff, tbl) is left as it is: Trinamic's "
                     "datasheet for this driver was not read for this version "
                     "of MotionCal.")
    # -- hysteresis: information by default, set only when asked for
    hstrt, hend = fl.get("hstrt"), fl.get("hend")
    hinfo = None
    formula = hysteresis_formula(dtype)
    if hstrt is not None and hend is not None and not formula and \
            int(fl.get("chm") or 0) != 1:
        # no formula in this driver's own datasheet: never proposed
        row("hstrt", int(hstrt), "kept: MotionCal leaves the hysteresis to the "
            + ("extruder driver tune" if is_extruder(d) else "measured driver test"))
        row("hend", int(hend), "kept (see hstrt)")
    elif hstrt is not None and hend is not None and int(fl.get("chm") or 0) != 1:
        eff = effective_hysteresis(hstrt, hend)
        hinfo, why = hysteresis_info(d, new_toff, new_tbl)
        moved = (" (worked out for the new toff %d; with the present toff the "
                 "findings above show another figure)" % new_toff
                 if new_toff != toff else "")
        if hinfo is None:
            if hysteresis:
                for what, v in (("the motor (resistance and inductance)",
                                 motor.get("resistance") and motor.get("inductance")),
                                ("the supply voltage", d.get("voltage")),
                                ("the run current", d.get("run_current"))):
                    if not v:
                        missing.append(what)
                if why and "clock" in why:
                    # Klipper has no clock frequency for a TMC2660 (the chip
                    # is clocked from outside), and the formula needs it
                    missing.append("the driver's clock frequency (Klipper does "
                                   "not know it for this chip)")
            row("hstrt", int(hstrt), "kept: MotionCal leaves the hysteresis to the "
                + ("extruder driver tune" if is_extruder(d) else "measured driver test"))
            row("hend", int(hend), "kept (see hstrt)")
        else:
            floor, lim = hinfo["floor"], hinfo["limit"]
            want = min(lim, int(math.ceil(floor)) + 1)
            says = "the datasheet's formula gives a lower limit of %.1f%s" % (floor, moved)
            if not hinfo["can_meet"]:
                row("hstrt", int(hstrt), "kept: %s, more than the driver can be "
                    "set to (%d). The formula cannot be met with this motor and "
                    "voltage; the measured driver test is the way to find the "
                    "quietest setting" % (says, lim), "ds2660")
                row("hend", int(hend), "kept (see hstrt)", "ds2660")
            elif not hysteresis:
                row("hstrt", int(hstrt), "kept: %s; start hysteresis is %d now. "
                    "Not changed unless you tick the hysteresis box"
                    % (says, eff), "ds2660")
                row("hend", int(hend), "kept (see hstrt)", "ds2660")
            elif floor <= eff <= want + 3:
                row("hstrt", int(hstrt), "kept: start hysteresis %d is above the "
                    "formula's lower limit of %.1f%s and not far over it"
                    % (eff, floor, moved), "ds2660")
                row("hend", int(hend), "kept (see hstrt)", "ds2660")
            else:
                hs, he = split_hysteresis(want, lim)
                row("hstrt", hs, "your choice: start hysteresis %d, one step above "
                    "the datasheet formula's lower limit of %.1f for this motor at "
                    "%.0f V and %.2f A%s (now %d)"
                    % (want, floor, d["voltage"], d["run_current"], moved, eff),
                    "ds2660")
                row("hend", he, "the rest of the start hysteresis; about a quarter "
                    "goes to hstrt", "an001")
                notes.append("The calculated hysteresis is a starting point at "
                             "your request. Run the measured driver test "
                             "(Experimental) afterwards.")
    # -- CoolStep
    state, why = coolstep_state(dtype, fl)
    if state is not None and "semin" in opts:
        semin = int(fl.get("semin") or 0)
        csrc = _COOL_SRC.get(dtype)
        if state == COOL_OFF:
            row("semin", 0, "kept: CoolStep is off", csrc)
        elif state in (COOL_IDLE, COOL_UNKNOWN):
            row("semin", semin,
                "kept: CoolStep cannot act as the driver is set, so there is "
                "nothing to switch off; changing semin would only make a phase "
                "correction table need calibrating again"
                if state == COOL_IDLE else
                "kept: whether CoolStep acts could not be worked out (%s); not "
                "changed on a guess" % why, csrc)
        elif is_extruder(d):
            row("semin", semin, "kept: on an extruder MotionCal gives no advice "
                "for or against CoolStep", csrc)
        elif not coolstep:
            row("semin", 0, "CoolStep off: it is active now, a current that follows "
                "the load changes the motor's vibration pattern, and it relies on "
                "a StallGuard setting MotionCal cannot see was tuned", csrc)
        else:
            row("semin", semin, "kept: you chose to keep CoolStep", csrc)
            if "seimin" in fl and "seimin" in opts:
                row("seimin", 0, "current never drops below half the run current "
                    "(1 would allow a quarter)", csrc)
            notes.append("CoolStep stays on at your choice. It relies on StallGuard "
                         "being tuned for the motor, and a phase correction table "
                         "can lose accuracy while it is active.")
    # -- StealthChop PWM frequency (automatic tuning needs the run current
    #    above the regulator's floor)
    if "pwm_freq" in fl and "pwm_freq" in opts and stealth_in_use(dtype, fl):
        cur = int(fl["pwm_freq"])
        R, V, run = motor.get("resistance"), d.get("voltage"), d.get("run_current")
        ssrc = {"tmc2209": "ds2209", "tmc2208": "ds2225",
                "tmc2240": "ds2240"}.get(dtype, "ds2160")
        auto = fl.get("pwm_autoscale")
        limits = {i: stealth_low_limit(dtype, new_tbl, i, V, R) for i in range(4)}
        freqs = {i: pwm_frequency(dtype, i, d.get("clock")) for i in range(4)}
        ok_f = [i for i in range(4) if freqs[i]
                and PWM_BAND[0] <= freqs[i] <= PWM_BAND[1]]
        if auto is not None and not int(auto):
            row("pwm_freq", cur, "kept: automatic tuning is switched off "
                "(pwm_autoscale 0), so its current floor does not apply")
        elif not run or not ok_f or any(limits[i] is None for i in ok_f):
            row("pwm_freq", cur, "kept: not judged (needs the motor's resistance, "
                "the supply voltage and this driver's datasheet)")
            if not R:
                missing.append("the motor (resistance)")
        else:
            fits = [i for i in ok_f if limits[i] <= run]
            if cur in fits:
                row("pwm_freq", cur, "kept: inside 20 to 50 kHz, and the run "
                    "current is high enough for automatic tuning", ssrc)
            elif fits:
                pick = max(fits)
                row("pwm_freq", pick, "the highest PWM frequency in 20 to 50 kHz "
                    "at which automatic tuning can work at the run current (its "
                    "floor there is %.2f A)" % limits[pick], ssrc)
            else:
                pick = min(ok_f)
                row("pwm_freq", pick, "the lowest PWM frequency in 20 to 50 kHz; "
                    "even so automatic tuning needs more than %.2f A on this "
                    "motor, which is above the run current" % limits[pick], ssrc)
        notes.append("pwm_ofs and pwm_grad are left to the driver's own automatic "
                     "tuning (pwm_autoscale, pwm_autograd).")
    seen, uniq = set(), []
    for m in missing:
        if m not in seen:
            seen.add(m)
            uniq.append(m)
    return {"rows": rows, "missing": uniq, "notes": notes, "hysteresis": hinfo,
            "hysteresis_formula": formula,
            "fields": {r["field"]: int(r["proposed"]) for r in rows if r["change"]}}
