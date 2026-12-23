"""What a calibration did to each motor's table, and what to say about it.

A calibration that accepts no point for a motor keeps the table that was
already stored. Everything said afterwards (in the sequence result, in a
warning after verification) has to follow from what really happened to that
motor, not from the fact that a calibration ran. Pure functions.
"""

INSTALLED = "installed"      # this run's calibration wrote a new table
KEPT = "kept"                # nothing accepted; the stored table stays in use
NONE = "none"                # nothing accepted and nothing stored

PASSED, FAILED, INCONCLUSIVE = "passed", "failed", "inconclusive"


def calibration(results, had_profile):
    """results: {motor: calibration result}; had_profile: {motor: bool}, whether
    a table was in use before this calibration. -> {motor: outcome}"""
    out = {}
    for motor, r in (results or {}).items():
        if (r or {}).get("profile"):
            out[motor] = INSTALLED
        else:
            out[motor] = KEPT if had_profile.get(motor) else NONE
    return out


def calibration_notes(outcomes):
    """Sentences for the motors whose calibration changed nothing."""
    notes = []
    for motor in sorted(outcomes):
        if outcomes[motor] == KEPT:
            notes.append("%s: the calibration accepted no point, so the phase "
                         "table that was already stored stays in use" % motor)
        elif outcomes[motor] == NONE:
            notes.append("%s: the calibration accepted no point and no table "
                         "is stored, so this motor runs without phase "
                         "correction" % motor)
    return notes


def verdict(total, min_reduction):
    if total is None:
        return INCONCLUSIVE
    return PASSED if total <= -min_reduction else FAILED


def verification_warning(motor, total, outcome, has_previous, min_reduction):
    """None when the motor's correction verified; otherwise what is wrong and
    what can be done. "Restore the previous tables" is offered only where it
    would undo this run: the run installed a table and an earlier one exists."""
    v = verdict(total, min_reduction)
    if v == PASSED:
        return None
    if v == INCONCLUSIVE:
        return ("%s: the verification could not measure the motor harmonics, "
                "so whether the phase correction works is not known. Run "
                "\"Phase: verify\" again" % motor)
    figure = "motor harmonics %+.0f %% with it on" % (100. * total)
    off = ("switch it off for this motor on the dashboard's Phase tab (or "
           "MOTIONCAL_PHASE ACTION=OFF STEPPER=%s)" % motor)
    if outcome == INSTALLED and has_previous:
        return ("%s: the new phase correction is not working (%s). Restore the "
                "previous tables on the dashboard's Phase tab or with "
                "MOTIONCAL_PHASE ACTION=RESTORE STEPPER=%s"
                % (motor, figure, motor))
    if outcome == INSTALLED:
        return ("%s: the new phase correction is not working (%s). There is no "
                "earlier table to go back to: %s, or calibrate again"
                % (motor, figure, off))
    # kept (or unknown): the table in use was not made by this run
    return ("%s: the phase correction in use is not working (%s). This run's "
            "calibration did not replace it, so \"Restore previous\" would not "
            "undo anything from this run: %s, or calibrate again"
            % (motor, figure, off))


def tables_sentence(outcomes, verified):
    """For a stopped sequence: which tables are in use."""
    if not outcomes:
        return ""
    parts = []
    for motor in sorted(outcomes):
        parts.append("%s %s" % (motor, {
            INSTALLED: "has the new table from this run",
            KEPT: "kept the table it had (nothing was accepted)",
            NONE: "has no table"}[outcomes[motor]]))
    text = "phase tables: " + ", ".join(parts)
    if any(o == INSTALLED for o in outcomes.values()) and not verified:
        text += "; the new ones were not verified"
    return text
