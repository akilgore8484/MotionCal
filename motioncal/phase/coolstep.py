# MotionCal phase correction and CoolStep (0.40.3)
#
# A phase table is measured at one driver setup and is held back when that
# setup changes. `semin` is the setting that configures CoolStep, the driver
# function that lowers the motor current when it sees little load. Up to
# 0.40.2 a table was tied to semin's raw number. But semin only configures
# CoolStep: whether it acts depends on the driver type and its speed
# thresholds (drivercalc.coolstep_state, with the datasheet places). On a
# TMC2209 in SpreadCycle it cannot act at all, so changing semin there
# changes nothing in the motor, and holding a table back for it has no
# physical reason. From 0.40.3 semin is judged by whether CoolStep can act:
#
#   table side      live side       semin differs     the table is
#   cannot act      cannot act      yes or no         used (not a change),
#                                                     but see (b)
#   acting          cannot act      yes or no         held back
#   cannot act      acting          yes or no         held back
#   acting          acting          yes               held back
#   acting          acting          no                used, unless another
#                                                     CoolStep setting
#                                                     differs, see (a)
#   not certain     anything        yes               held back (as 0.40.2)
#   anything        not certain     yes               held back (as 0.40.2)
#   not certain on either side      no                used (as 0.40.2),
#                                                     but see (a)
#
# "cannot act": drivercalc.coolstep_state says "off" or "idle".
# "not certain": everything else, above all a table stored by 0.40.2 or
# earlier, which kept semin but not the thresholds. For such a table the
# state is taken as certain in two cases only: semin 0 (off on every
# driver), and en_spreadcycle 1 next to semin (only Klipper's [tmc2209]
# driver has both fields, and it is then in SpreadCycle, where its CoolStep
# cannot act). When in doubt the raw numbers decide, exactly as in 0.40.2.
#
# Added after the review of 0.40.3; both only ever hold a table back:
#
# (a) CoolStep takes the motor load from StallGuard. Where that is
#     StallGuard2 (every driver here but the TMC2209, and a TMC2240 whose
#     whole CoolStep range lies in StealthChop), its settings sgt and sfilt
#     are kept in the record and have to be the same while CoolStep is
#     acting on both sides, and also while it may be acting (state not
#     certain) where both sides have a record.
# (b) tcoolthrs and thigh do more than CoolStep: on a driver with
#     en_pwm_mode the first ends StealthChop above its speed (TMC5160A
#     datasheet rev. 1.18, TCOOLTHRS register) and the second switches the
#     chopper or full stepping with vhighchm / vhighfs. So with en_pwm_mode,
#     vhighfs or vhighchm set on either side, "cannot act on both sides"
#     releases a different semin only when both sides have a record and
#     their tcoolthrs and thigh are the same. A table without a record (0.40.2
#     and earlier) is then compared by semin's number, exactly as 0.40.2 did.
#
# Values read from a stored table or record count only as exact integers
# (0.4 is not 0): anything else is "not certain".
#
# Pure functions, no Klipper imports.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

from .. import drivercalc

OFF, IDLE = drivercalc.COOL_OFF, drivercalc.COOL_IDLE
ACTIVE, UNKNOWN = drivercalc.COOL_ACTIVE, drivercalc.COOL_UNKNOWN

# what decides whether CoolStep acts (drivercalc.coolstep_state reads these)
STATE_FIELDS = ("semin", "tcoolthrs", "thigh", "tpwmthrs", "en_spreadcycle",
                "en_pwm_mode")
# how it changes the current once it acts
SHAPE_FIELDS = ("seimin", "semax", "seup", "sedn")
# the StallGuard2 settings CoolStep takes the motor load through: sgt shifts
# the load reading that semin and semax are compared with (Trinamic AN-002;
# MotionCal's own homing text says the same), sfilt filters it. A driver
# without these fields (TMC2209: StallGuard4) simply has none in its record.
SG_FIELDS = ("sgt", "sfilt")
FIELDS = STATE_FIELDS + SHAPE_FIELDS + SG_FIELDS
# fields of the record that the table's compared driver setup (its
# "fingerprint") holds too: the two must agree or the record is not believed
SHARED_FIELDS = ("semin", "tpwmthrs", "en_spreadcycle", "en_pwm_mode")
# With CoolStep acting at calibration and now, these have to be the same as
# well: they move the speed range it acts in, how far and how fast it
# changes the current, and the load reading it works from. MotionCal's own
# choice, beyond the three rows of the rule; it can only hold a table back,
# never release one. An empty tuple switches it off.
ACTING_FIELDS = ("tcoolthrs", "thigh") + SHAPE_FIELDS + SG_FIELDS
# named in the CoolStep sentence when they differ; the other state fields
# are compared fields of their own and are listed after the sentence
NAMED_FIELDS = ("semin", "tcoolthrs", "thigh")
# compared fields (engine.FINGERPRINT_FIELDS) that give tcoolthrs and thigh
# a second job, see (b) at the top, and the two thresholds themselves
MODE_FIELDS = ("en_pwm_mode", "vhighfs", "vhighchm")
THRESHOLD_FIELDS = ("tcoolthrs", "thigh")

CANNOT, ACTING, MAYBE = "cannot", "acting", "maybe"
# what a side's record is worth: none (or unusable); sound and fitting the
# compared fields but its state not certain; believed
NO_RECORD, FITS, BELIEVED = 0, 1, 2
TSTEP_MAX = 0xfffff


def _is_int(v):
    """True for an exact integer: not 0.4, not "0", not True."""
    return type(v) is int


def state_of(driver, fl):
    """(state, why) by drivercalc.coolstep_state, with one guard: a TMC2209
    whose mode field is missing is "unknown", not "idle"."""
    semin = fl.get("semin")
    if semin is None:
        return None, None
    if int(semin) != 0 and driver == "tmc2209" \
            and fl.get("en_spreadcycle") is None:
        return UNKNOWN, "the driver's mode (en_spreadcycle) could not be read"
    return drivercalc.coolstep_state(driver, fl)


def record(driver, fields):
    """What a table keeps about CoolStep (its meta "coolstep"): the state and
    the fields it was derived from. None for a driver without semin.

    driver: Klipper's section prefix ("tmc5160"); fields: {name: value}."""
    fl = {}
    for k in FIELDS:
        v = (fields or {}).get(k)
        if v is not None:
            fl[k] = int(v)
    if "semin" not in fl:
        return None
    state, why = state_of(driver, fl)
    return {"state": state, "why": why, "driver": driver, "fields": fl}


def _fits(rec, fingerprint):
    """The record's fields, when the record is sound and fits the setup it
    is stored with: a driver name, every value an exact integer, and the
    shared fields equal to the compared ones. Else None."""
    try:
        fl = rec["fields"]
        if not isinstance(rec.get("driver"), str) or not isinstance(fl, dict):
            return None
        for k, v in fl.items():
            if not isinstance(k, str) or not _is_int(v):
                return None
        for k in SHARED_FIELDS:
            v = fingerprint.get(k)
            if (v is not None and not _is_int(v)) or fl.get(k) != v:
                return None
        return dict(fl)
    except Exception:
        return None


def _believed(rec, fl):
    """The state a fitting record claims, when its own fields (fl, from
    _fits) still give that state and the state is a certain one; else
    None."""
    try:
        state = state_of(rec["driver"], fl)[0]
    except Exception:
        return None
    if state != rec.get("state") or state not in (OFF, IDLE, ACTIVE):
        return None
    return state


def side(fingerprint, rec=None):
    """(kind, state, fields, record) of one side: kind None (no semin at
    all), CANNOT, ACTING or MAYBE; fields: every CoolStep field known for
    it; record: NO_RECORD, FITS or BELIEVED."""
    if not fingerprint or fingerprint.get("semin") is None:
        return None, None, {}, NO_RECORD
    known = {k: fingerprint[k] for k in FIELDS
             if fingerprint.get(k) is not None}
    level = NO_RECORD
    fl = _fits(rec, fingerprint) if isinstance(rec, dict) else None
    if fl is not None:
        known.update(fl)
        level = FITS
        state = _believed(rec, fl)
        if state is not None:
            return (ACTING if state == ACTIVE else CANNOT), state, known, \
                BELIEVED
    # certain from the compared fields alone (tables of 0.40.2 and earlier):
    # exact integers only
    semin, spread = fingerprint["semin"], fingerprint.get("en_spreadcycle")
    if _is_int(semin) and semin == 0:
        return CANNOT, OFF, known, level
    if _is_int(semin) and _is_int(spread) and spread == 1:
        return CANNOT, IDLE, known, level       # a TMC2209 in SpreadCycle
    return MAYBE, None, known, level


def _mode_set(fingerprint):
    """True unless en_pwm_mode, vhighfs and vhighchm are all exactly 0 or
    absent: tcoolthrs and thigh then switch the driver's mode with speed,
    CoolStep or not."""
    for k in MODE_FIELDS:
        v = fingerprint.get(k)
        if v is not None and not (_is_int(v) and v == 0):
            return True
    return False


def reads_stallguard2(driver, fl):
    """Whether CoolStep takes the load from StallGuard2 (sgt, sfilt) on
    this driver. False only where that is certain: a TMC2209 (StallGuard4
    only), and a TMC2240 whose whole CoolStep range lies in StealthChop
    (en_pwm_mode 1 and StealthChop's upper limit, tpwmthrs, not below
    CoolStep's, thigh), where it reads StallGuard4."""
    if driver == "tmc2209":
        return False
    if driver == "tmc2240":
        tp, th = fl.get("tpwmthrs"), fl.get("thigh")
        if fl.get("en_pwm_mode") == 1 and _is_int(tp) and _is_int(th) \
                and tp <= th:
            return False
    return True


def _sg_names(want_rec, tf, have_rec, lf):
    """The StallGuard2 fields to compare: none when neither side reads the
    load through them."""
    for rec, fl in ((want_rec, tf), (have_rec, lf)):
        driver = rec.get("driver") if isinstance(rec, dict) else None
        if reads_stallguard2(driver, fl):
            return SG_FIELDS
    return ()


def _differ(a, b, names, strict=()):
    """['name: a -> b'] for the fields in `names` that differ. A field one
    side lacks is skipped, unless it is in `strict`: there a value that
    only one side has cannot be shown to be the same, so it counts."""
    out = []
    for k in names:
        if k in a and k in b:
            if a[k] != b[k]:
                out.append("%s: %s -> %s" % (k, a[k], b[k]))
        elif k in strict and (k in a or k in b):
            out.append("%s: %s -> %s" % (k, a.get(k, "not recorded"),
                                         b.get(k, "not read")))
    return out


def _changes(a, b, names, limit=3, strict=()):
    out = _differ(a, b, names, strict)
    return (" (%s)" % ", ".join(out[:limit])) if out else ""


def judge(want, want_rec, have, have_rec):
    """Compare the CoolStep part of a table's driver setup with the live one.

    want / have: the compared driver fields of the table and of the driver
    now; want_rec / have_rec: their CoolStep records (None when there is
    none: a table of 0.40.2 or earlier).
    Returns (judged, reason). judged False: semin is compared as a raw
    number by the caller, like every other field. reason: None, or the
    sentence for the user when the table must be held back."""
    tk, ts, tf, tr = side(want, want_rec)
    lk, ls, lf, lr = side(have, have_rec)
    if tk is None or lk is None:
        return False, None
    a, b = want.get("semin"), have.get("semin")
    if MAYBE in (tk, lk):
        if a == b:
            # as 0.40.2, but for (a): CoolStep may be acting on both sides,
            # so where both recorded the StallGuard2 settings they count
            if tr and lr:
                names = [k for k in _sg_names(want_rec, tf, have_rec, lf)
                         if k in ACTING_FIELDS]
                diff = _changes(tf, lf, names, strict=SG_FIELDS)
                if diff:
                    return True, ("CoolStep may be acting, and its "
                                  "StallGuard setting differs from when "
                                  "this table was calibrated%s" % diff)
            return True, None
        if tk == MAYBE and not isinstance(want_rec, dict):
            doubt = ("whether CoolStep was acting when this table was "
                     "calibrated was not recorded")
        elif tk == MAYBE:
            doubt = ("whether CoolStep was acting when this table was "
                     "calibrated is not known")
        else:
            doubt = "whether CoolStep is acting now is not known"
        return True, ("CoolStep setting changed (semin: %s -> %s); %s"
                      % (a, b, doubt))
    if tk == CANNOT and lk == CANNOT:
        if not (_mode_set(want) or _mode_set(have)):
            return True, None
        # (b): tcoolthrs and thigh switch the driver's mode here
        if tr == BELIEVED and lr == BELIEVED:
            diff = _changes(tf, lf, THRESHOLD_FIELDS, strict=THRESHOLD_FIELDS)
            if diff:
                return True, ("a speed threshold that switches the driver's "
                              "mode differs from when this table was "
                              "calibrated%s" % diff)
            return True, None
        # a side without a record: its thresholds are not known, so semin
        # is compared as a number, as 0.40.2 did
        if a == b:
            return True, None
        if tr != BELIEVED:
            doubt = ("the driver's speed thresholds were not recorded when "
                     "this table was calibrated")
        else:
            doubt = "the driver's speed thresholds are not known now"
        return True, ("CoolStep setting changed (semin: %s -> %s); %s"
                      % (a, b, doubt))
    if tk == ACTING and lk == CANNOT:
        return True, ("CoolStep was acting when this table was calibrated "
                      "and %s now%s" % ("is off" if ls == OFF else
                                        "cannot act",
                                        _changes(tf, lf, NAMED_FIELDS)))
    if tk == CANNOT and lk == ACTING:
        return True, ("CoolStep %s when this table was calibrated and is "
                      "acting now%s" % ("was off" if ts == OFF else
                                        "could not act",
                                        _changes(tf, lf, NAMED_FIELDS)))
    # acting on both sides
    if a != b:
        names = ("semin",)
    else:
        sg = _sg_names(want_rec, tf, have_rec, lf)
        names = [k for k in ACTING_FIELDS if k not in SG_FIELDS or k in sg]
    diff = _changes(tf, lf, names, strict=SG_FIELDS)
    if a != b or diff:
        return True, ("CoolStep is acting with a different setting than "
                      "when this table was calibrated%s" % diff)
    return True, None


# -- for the calibration's warning and the run record -------------------------
def describe(stepper, rec, step_dist=None, microsteps=None, clock=None,
             autotune=False, section=None):
    """A record as the run keeps it (meta["phase"]["coolstep"][stepper]):
    {"state", "why", "speed", "speed_to", "by", "driver", "section",
     "fields", "speeds_in", "text"}.

    speed / speed_to: the motor speeds (mm/s) between which CoolStep acts;
    None when there is no such limit or it cannot be worked out. by: who
    set it, "TMC autotune" when [autotune_tmc <stepper>] is configured,
    else "printer.cfg"; None unless it acts. speeds_in and text are filled
    by warn()."""
    if rec is None:
        return None
    fl = rec.get("fields") or {}
    out = {"state": rec.get("state"), "why": rec.get("why"), "speed": None,
           "speed_to": None, "by": None, "driver": rec.get("driver"),
           "section": section, "fields": dict(fl), "speeds_in": None,
           "text": None}
    if out["state"] != ACTIVE:
        return out
    out["by"] = "TMC autotune" if autotune else "printer.cfg"

    def speed(tstep):
        if not tstep or int(tstep) >= TSTEP_MAX:
            return None
        v = drivercalc.threshold_speed(out["driver"], tstep, step_dist,
                                       microsteps, clock)
        return None if v is None else round(v, 1)
    out["speed"] = speed(fl.get("tcoolthrs"))
    # the upper end: the high-speed threshold; on a TMC2209 the speed at
    # which the driver leaves StealthChop (drivercalc.coolstep_state)
    out["speed_to"] = speed(fl.get("tpwmthrs") if out["driver"] == "tmc2209"
                            else fl.get("thigh"))
    return out


def _mm_s(v):
    return ("%.0f" % v) if v >= 10. else ("%.1f" % v)


def _every_speed(d):
    """True when CoolStep has no lower speed limit on this driver: its
    threshold is wide open (tcoolthrs at its largest value), or the driver
    has no such threshold at all (TMC2660: semin alone decides there, see
    drivercalc.coolstep_state). A threshold that is there but could not be
    turned into a speed (step distance not read) is not this case."""
    fl = d.get("fields") or {}
    tcool = fl.get("tcoolthrs")
    if tcool is None:
        return d.get("state") == ACTIVE and "semin" in fl
    return int(tcool) >= TSTEP_MAX


def speed_words(d):
    """Where CoolStep acts, in words."""
    lo, hi = d.get("speed"), d.get("speed_to")
    if lo is None and _every_speed(d):
        text = "at every speed"
    elif lo is None:
        return "(from what speed could not be worked out)"
    else:
        text = "above about %s mm/s of motor speed" % _mm_s(lo)
    if hi is not None:
        text += " (up to about %s mm/s)" % _mm_s(hi)
    return text


def how_to_switch_off(stepper, d):
    """The sentence that says where CoolStep is switched off."""
    if d.get("by") == "TMC autotune":
        return ("To switch CoolStep off, add 'semin: 0' to [autotune_tmc %s] "
                "(TMC autotune's README: with semin 0 CoolStep is disabled), "
                "restart Klipper and calibrate again." % stepper)
    sec = d.get("section") or ("%s %s" % (d.get("driver") or "tmc...", stepper))
    if d.get("driver") == "tmc2660":
        return ("To switch CoolStep off, set 'driver_SEMIN: 0' in [%s], "
                "restart Klipper and calibrate again." % sec)
    return ("To switch CoolStep off, set 'driver_SEMIN: 0' in [%s] or remove "
            "coolstep_threshold from that section, restart Klipper and "
            "calibrate again." % sec)


WHY = ("CoolStep changes the motor current with the load, which can make "
       "phase correction less accurate.")
TIED = ("The table from this run is used only while CoolStep stays as it is "
        "now: after a change to it MotionCal holds the table back until the "
        "motor is calibrated again.")


def in_range(d, speeds):
    """[how many of `speeds` (motor speeds, mm/s) lie where CoolStep acts,
    how many there are], or None when the range is not known."""
    lo, hi = d.get("speed"), d.get("speed_to")
    if lo is None and not _every_speed(d):
        return None
    n = sum(1 for v in speeds if (lo is None or v >= lo)
            and (hi is None or v <= hi))
    return [n, len(speeds)]


def warn(stepper, d, speeds=None):
    """(console line, report sentence) for a motor whose CoolStep is acting
    while it is calibrated; (None, None) otherwise. Fills d["speeds_in"]
    and d["text"] (the report sentence). A warning, not a refusal."""
    if not d or d.get("state") != ACTIVE:
        return None, None
    who = ("set by TMC autotune" if d.get("by") == "TMC autotune"
           else "set in printer.cfg")
    where = speed_words(d)
    count = in_range(d, speeds) if speeds else None
    d["speeds_in"] = count
    off = how_to_switch_off(stepper, d)
    now = ("%s: CoolStep is acting on this motor %s, %s%s. %s The calibration "
           "goes ahead all the same. %s %s" % (
               stepper, where, who,
               ("; %d of the %d speeds of this calibration %s in that range"
                % (count[0], count[1], "is" if count[0] == 1 else "are"))
               if count else "", WHY, TIED, off))
    after = ("%s: CoolStep was acting on this motor during the calibration, "
             "%s, %s%s. %s %s %s" % (
                 stepper, where, who,
                 ("; %d of the %d calibrated speeds %s in that range"
                  % (count[0], count[1], "was" if count[0] == 1 else "were"))
                 if count else "", WHY, TIED, off))
    d["text"] = after
    return now, after
