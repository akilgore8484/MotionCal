"""Which input shaper types MotionCal recommends, and in which order (0.40.2).

The rule: the first of MZV, EI, 2HUMP_EI, 3HUMP_EI that is good enough, which
means its fit leaves GOOD_PCT (5 %) of the vibration or less. Where Kalico
has a smooth and a classic version of a type, the one with less smoothing of
those that are good enough. ZV is never recommended.

The order follows Klipper's documentation (docs/Resonance_Compensation.md,
"Choosing input shaper"): MZV or EI for most printers, EI only when it is
noticeably better than MZV, 2HUMP_EI and 3HUMP_EI for several resonances at
once; ZV only for very low resonances, and "more sensitive to errors". The
5 % is the tolerance of that document's shaper table ("Vibration reduction
20x (5% vibration tolerance)"), the level it says EI, 2HUMP_EI and 3HUMP_EI
are tuned to; using it as the line for "good enough" is MotionCal's choice.
Kalico's smooth versions go with their classic type; of its two further
smooth types its documentation says that documentation and use cases are
limited. Community experience, as collected by Reth for the Voron community
(github.com/The-Original-Reth/Resonance-Stuff, "How to read input shaper
graphs"), says the same of ZV in practice: it is narrow, mainly cancels the
main resonance, and the test only sees part of the machine.

The firmware's own comparison of shapers is not part of this rule; its pick
is still shown. Every type the firmware fitted stays listed; this only
decides which ones are put forward. The choosing itself is in
analysis/shaper_fit.py (choose).

Pure functions; no numpy and no Klipper imports, so the Klipper module, the
report and the analysis can all use it.
"""

GOOD_PCT = 5.0

# -- 0.41.0: the line is softened, and the main peak counts ---------------------
# All four figures are MotionCal's own choice (development notes 0.41.0, SHAPER
# has the recordings and test signals they were picked from).
#
# TIE_PCT: a fit within this many points of the line (4.5 to 5.5 %) is "on
# the line": a small change in the measured damping moves it across. Such a
# fit is neither taken nor passed over for that alone; it is compared with
# the next type that is clearly under the line on what each leaves at the
# main peak.
TIE_PCT = 0.5
# PEAK_BAND_PCT: "left at the main peak" is the shaper's own response to a
# resonance at the main peak with the measured damping, averaged over the
# peak's frequency -+ this many percent. The spectrum places a peak only to
# about one bin (1.5 Hz), and two sensors on one printer differed by 0.3 to
# 1.1 Hz; the band keeps such a difference from deciding anything.
PEAK_BAND_PCT = 2.0
# PEAK_TIE_BY: among fits on the line, a later type is preferred only when
# it leaves at least this many points less at the main peak.
PEAK_TIE_BY = 1.0
# PEAK_LOT: more than this at the main peak is "a lot". EI-type shapers are
# built to leave up to 5 % across their band (an EI or SMOOTH_EI sitting on
# the peak reads 4.8 to 5.1), so the level is above that, with a margin. On
# the eight real recordings of the 0.41.0 cross-check the rows MotionCal
# 0.40.3 would recommend read 0.9, 1.6, 3.5, 3.8, 4.0 | 7.3, 10.8, 15.4.
PEAK_LOT = 6.0
# PEAK_MUCH_LESS: "much less" at the main peak is this share or less of
# what the other row leaves (half).
PEAK_MUCH_LESS = 0.5


def default_policy():
    """The figures the recommendation works with, as one dict so that a
    firmware-specific set can be put in its place (see shaper_fit.policy_for).

    peak_cap: None, or a percentage; a fit that leaves more than this at the
    main peak is then never "good enough", whatever the firmware's own
    figure says. Off (None) in 0.41.0. It must stay off for stock Klipper:
    EI-type fits read 5 to 7.6 % by design when the peak is at the edge of
    their band (0.41.0 Kalico investigation, risk 3).

    recommended, robust, max_accel: None, or a function that takes the place
    of shaper_fit.choose_recommended / choose_robust / choose_max_accel
    (same arguments, same return values): how the three main rows are
    chosen and worded."""
    return {"tie_pct": TIE_PCT, "peak_tie_by": PEAK_TIE_BY,
            "peak_lot": PEAK_LOT, "peak_much_less": PEAK_MUCH_LESS,
            "peak_cap": None, "recommended": None, "robust": None,
            "max_accel": None, "figure": "share", "rule": None}


# -- 0.41.0, second round: a firmware whose own figure is a score ---------------
# Kalico bleeding edge scores shapers with an estimate of its own (the
# largest backward speed after a position step) and a weighting of its own.
# Its code says of the result: "these are not true remaining vibrations, but
# rather just a score to compare different shapers". The 0.41.0 investigation
# confirmed it on test signals with a known answer (rows scored 0.00 left 3
# to 6 %, rows scored 3.4 to 4.9 left 13 to 20 %), and found that Kalico's
# own overall pick is sound while its fits of the classic types can sit far
# from the main resonance. So on such a firmware (shaper_fit.policy_for
# reads it off the installed code):
#
# * the firmware's figure is called a score and is never held against the
#   5 % line or worded as "leaves N %" (a policy with "figure": "score");
# * good enough = GOOD_PCT or less left after a corner, MotionCal's own
#   figure over all the resonances the sweep passed through (third round,
#   below; the second round judged by the main peak alone). Fits up to
#   TIE_PCT above the line count only when none is at it or under it;
# * recommended = of the good-enough fits of the listed types, the one with
#   the least smoothing (the owner's decision: "keep kalico working the same
#   as stock klipper - least smoothing");
# * "More robust" = the firmware's own pick, unless it leaves clearly more
#   than the recommended row;
# * "Reaches your max_accel" is chosen by the same figure and is offered
#   only when it leaves ACCEL_PEAK_MAX or less.
#
# ACCEL_PEAK_MAX: twice the line. MotionCal's own choice; the investigation
# only saw the four rows 0.40.3 offered on the owner's printer, which leave
# 11 to 56 % at the main peak.
ACCEL_PEAK_MAX = 10.0
RULE_LEAST_SMOOTHING = "least_smoothing"
ZV_FAMILY = frozenset(("zv", "smooth_zv"))
LIMITED = frozenset(("smooth_zvd_ei", "smooth_si"))

# -- 0.41.0, third round: every resonance counts ("left after a corner") --------
# An independent review of the second round showed that one peak is not
# enough to judge by: with a second resonance, above all one BELOW the main
# peak, a fit can leave 2 % at the main peak and 25 to 48 % of the ringing.
# So on a firmware whose figure is a score each fit is judged at every peak
# the sweep passed through, each weighted by how much of the ringing after a
# corner that resonance makes (analysis/shaper_fit.py, ringing_peaks, where
# the weight is derived). The figures below are MotionCal's own choices
# (development notes 0.41.0, SHAPER3).
#
# OWN_PICK_BY: the firmware's own pick takes the place of the fit with the
#   least smoothing only when it leaves no more than that one plus this many
#   points, and it is "More robust" only within the same margin.
OWN_PICK_BY = 1.0
# OUT_OF_REACH: a resonance of which every fit leaves more than this many
#   percent (the printer rocking on its table at 10 Hz, say) says nothing
#   about which shaper to take. It is left out of the figure and named.
OUT_OF_REACH = 66.7
# BOTH_SCORE_MAX: with two sensors on one axis, a fit that the firmware
#   itself scores above this on either recording is not a candidate.
BOTH_SCORE_MAX = 5.0
# OTHER_PEAK_PCT: when the recommended row leaves more than this at another
#   resonance of the sweep, one line says so (every firmware; it changes no
#   recommendation). OTHER_PEAK_SHARE: "another resonance" is a significant
#   peak, or a smaller one that makes at least this share of the ringing.
OTHER_PEAK_PCT = 10.0
OTHER_PEAK_SHARE = 0.10


# -- 0.42.0: small peaks count gradually, and a pick must not be needlessly soft --
# PEAK_FULL: a peak is marked from 5 % of the main peak's height on
#   (shaper_fit.PEAK_MARK). Until 0.41.0 it then counted in full at once. On
#   the owner's printer a bump at 25.6 Hz read 4.9 % in one run and 5.3 % in
#   the next, two hours later: it counted for nothing, then for a third of
#   the ringing, and the recommendation went from SMOOTH_2HUMP_EI 44.9 Hz
#   (smoothing 0.123 mm) to SMOOTH_MZV 27.4 Hz (0.281 mm). Now it counts for
#   nothing at the mark and in full from this share on, and in proportion in
#   between. MotionCal's own choice; 12 % was tried and gave real low
#   resonances of 6 to 10 % too little weight on test signals.
PEAK_FULL = 0.08
# SMALL_PEAK: with two sensors on one axis, a peak smaller than this counts
#   only when every sensor marks one within AGREE_BINS steps of it: one
#   sensor's small bump must not swing the answer for both.
SMALL_PEAK = 0.12
#
# "Needlessly soft": the rules above ask for 5 % or less and take what gets
# there, whatever it costs in corner rounding. On an axis that hardly rings
# (a low, broad spectrum) that is a poor bargain: 2HUMP_EI 57.4 Hz left 4.1 %
# with 0.171 mm of smoothing where 3HUMP_EI 121.4 Hz left 8.0 % with 0.066.
# So the pick is held against the listed types once more (shaper_fit.
# less_soft): another fit takes its place when it leaves PEAK_LOT or less at
# the main peak, the pick smooths more than SOFT_FROM (mm), and either
#   * the other one (a fit of a listed type at any frequency the firmware
#     tried) has SOFT_HALF of the smoothing or less and leaves at most
#     SOFT_PTS points more, and never more than SOFT_MAX; or
#   * (another listed type's own fit) is good enough itself (GOOD_PCT) with
#     SOFT_SAME of the smoothing or less.
# This is repeated until nothing changes, so that the end can lie more than
# SOFT_PTS above the start (SOFT_MAX is the hard limit). On a firmware whose figure is a
# score, a fit that it scores above BOTH_SCORE_MAX is never taken this way.
# The owner's decision ("keep the 5 % rule first, then this check"); the
# figures are MotionCal's own choice, set on his printers' recordings and on
# test signals with a known answer.
SOFT_FROM = 0.10
SOFT_HALF = 0.5
SOFT_PTS = 5.0
SOFT_MAX = 15.0
SOFT_SAME = 0.75
# LOTS_LEFT: a row outside the recommendation that leaves more than this (by
# the figure that decides on the firmware) is labelled "not recommended", in
# the full list and the dialog, unless the recommended row itself leaves as
# much. A label only; the same 10 % as ACCEL_PEAK_MAX.
LOTS_LEFT = 10.0
LOTS_LEFT_TEXT = "Not recommended: leaves more than %g %% of the vibration."


def left_words(entry):
    """What the deciding figure of this stored result is called in a
    sentence: "after a corner" (third round) or "at the main peak"."""
    return "after a corner" if (entry or {}).get("after_corner") \
        else "at the main peak"


def is_score(entry):
    """True when the firmware's figure in this stored shaper result (or
    policy) is a score and not a share of the vibration. Results made before
    0.41.0 do not say; they are read as before."""
    return bool(entry) and entry.get("figure") == "score"


def mark_lots_left(options, rec, by_corner):
    """0.42.0: label the rows that leave more than LOTS_LEFT. Called when
    everything is chosen: it changes no choice. by_corner: the firmware's
    figure is a score, so what is left after a corner decides (at the main
    peak where that is not known)."""
    def left(o):
        if not by_corner:
            return o.get("vibrations_pct")
        v = o.get("after_corner_pct")
        return o.get("at_peak_pct") if v is None else v
    mine = [left(o) for o in options if o.get("id") == (rec or {}).get("id")]
    line = max([LOTS_LEFT] + [v for v in mine if v is not None])
    for o in options:
        v = left(o)
        if o.get("tier") != "main" and not o.get("caution") \
                and v is not None and v > line + 1e-9:
            o["caution"] = LOTS_LEFT_TEXT % LOTS_LEFT


FIT_LABEL = "Best fit of this recording"
FIT_CAUTION = "Not recommended: this Pulse recording cannot be trusted."


def withdraw(entry):
    """0.42.1: this result keeps its rows and figures, but none of them is a
    recommendation any more (tips.mark_untrusted): the recommended row is
    named the best fit of the recording, the two others beside it go to the
    full list."""
    rid = (entry.get("recommend") or {}).get("id")
    if entry.get("notes"):      # both sensors: a note on the recommended row
        entry["notes"] = [n for n in entry["notes"]
                          if not n.startswith("No row is good enough")]
    for o in entry.get("options") or []:
        if o.get("id") == rid:
            o.update(role=None, label=FIT_LABEL, group="fit",
                     caution=FIT_CAUTION)
        elif o.get("tier") == "main":
            o["tier"] = "all"
            if o.get("group") == "recommended":
                o["group"] = "fit"
            o["role"] = None


def figure_who(entry):
    return ("Kalico" if str((entry or {}).get("fitted_by") or "")
            .startswith("kalico") else "Firmware")


def figure_head(entry):
    """The heading of the firmware's column for one stored result."""
    return ("%s score" % figure_who(entry)) if is_score(entry) \
        else "vibrations %"


def limited_note(name):
    """For a main row of a type Kalico's documentation says little about
    (it can be Kalico's own pick): the caution, without "not recommended"."""
    n = base_type(name)
    if n in LIMITED:
        return ("Kalico's documentation says documentation and use cases "
                "for %s are currently limited." % n.upper())
    return None


FAMILIES =(("MZV", ("mzv", "smooth_mzv")),
            ("EI", ("ei", "smooth_ei")),
            ("2HUMP_EI", ("2hump_ei", "smooth_2hump_ei")),
            ("3HUMP_EI", ("3hump_ei",)))
RECOMMENDABLE = frozenset(n for _title, members in FAMILIES for n in members)

ROLE_ORDER = {"recommended": 0, "robust": 1, "max_accel": 2}
ROLE_LABEL = {"recommended": "Recommended", "robust": "More robust",
              "max_accel": "Reaches your max_accel"}


def base_type(name):
    """'mzv(n=5, t=1.0)' -> 'mzv' (mainline Klipper's parameterised names)."""
    return str(name).split("(")[0].strip().lower()


def recommendable(name):
    return base_type(name) in RECOMMENDABLE


def caution_for(name):
    """One plain sentence for a type MotionCal never recommends, else None."""
    n = base_type(name)
    if n in RECOMMENDABLE:
        return None
    up = n.upper()
    if n == "zv":
        return ("Not recommended: ZV is a narrow shaper. It mainly cancels "
                "the one main resonance and is sensitive to the frequency "
                "being a little off.")
    if n == "smooth_zv":
        return ("Not recommended: SMOOTH_ZV is the smooth version of ZV, a "
                "narrow shaper. It mainly cancels the one main resonance and "
                "is sensitive to the frequency being a little off.")
    if n in ("smooth_zvd_ei", "smooth_si"):
        return ("Not recommended: Kalico's documentation says documentation "
                "and use cases for %s are currently limited." % up)
    if n == "zvd":
        return ("Not one of the recommended types: Klipper's documentation "
                "names MZV or EI for most printers.")
    return ("Not recommended: MotionCal does not know the shaper type %s."
            % up)


def recommended_row(entry):
    """MotionCal's recommended option of one shaper test entry (as stored in
    results.json). For a result made before 0.40.2, or one without a
    recommendation, the firmware's own pick, as before."""
    rid = (entry.get("recommend") or {}).get("id")
    if rid:
        for o in entry.get("options") or []:
            if o.get("id") == rid:
                return o
    return entry.get("recommended")


def firmware_differs(entry):
    """The firmware's own pick, when MotionCal recommends something else:
    {"shaper", "freq", "who"}; otherwise None."""
    fp = (entry.get("recommend") or {}).get("firmware_pick")
    if fp and not fp.get("same") and (entry.get("recommend") or {}).get("id"):
        return fp
    return None


# -- 0.41.0, second round: one answer from two sensors on one axis --------------
# AGREE_BINS: two sensors on one toolhead "agree" on the main peak when their
# peak frequencies differ by this many frequency steps of the spectrum or
# less (the coarser of the two; about 1.5 Hz a step at 3.2 kHz, so about
# 2.3 Hz). A spectrum places a peak to the nearest step, so the same
# resonance can read a whole step apart on two sensors for that reason
# alone; half a step more is the margin. On the owner's printer the two
# sensors read 0.3 Hz (X) and 1.1 Hz (Y) apart. MotionCal's own choice.
AGREE_BINS = 1.5


def both_label(chips):
    """"both sensors (adxl345 + beacon)"; more than two: "all 3 sensors"."""
    chips = list(chips or [])
    return "%s (%s)" % ("both sensors" if len(chips) == 2
                        else "all %d sensors" % len(chips), " + ".join(chips))


# -- words for the firmware's figure (summary lines, report) -------------------
def figure_words(entry, row):
    """One row's figures in words: "1.0% vibration (4.0% left at the main
    peak)", or, where the firmware's figure is a score, "4.0% left at the
    main peak (Kalico score 0.97)"."""
    v, p = row.get("vibrations_pct"), row.get("at_peak_pct")
    if is_score(entry):
        s = "%s %.2f" % (figure_head(entry), v) if v is not None else ""
        c = row.get("after_corner_pct")
        if c is not None:
            return "%.1f%% left after a corner%s%s" % (
                c, ", %.1f%% at the main peak" % p if p is not None else "",
                " (%s)" % s if s else "")
        if p is None:
            return s or "no figure"
        return "%.1f%% left at the main peak%s" % (p, " (%s)" % s if s else "")
    return "%.1f%% vibration%s" % (
        v, " (%.1f%% left at the main peak)" % p if p is not None else "")


def figure_short(entry, value):
    """The firmware's figure alone: "1.0%", or "Kalico score 0.97"."""
    if is_score(entry):
        return "%s %.2f" % (figure_head(entry), value)
    return "%.1f%%" % value


def figure_cell(entry, value):
    """The firmware's figure for a table cell (no unit; the heading has
    it): one decimal for a share, two for a score."""
    if value is None:
        return None
    return "%.2f" % value if is_score(entry) else "%.1f" % value


def rule_words(entry):
    """What MotionCal recommends on this result's firmware, for one line of
    the summary."""
    rr = (entry or {}).get("recommend") or {}
    if rr.get("traded"):            # 0.42.0
        t = rr["traded"]
        return ("the row below: it leaves %.1f %%; the %g %% rule alone gives %s %.1f "
                "Hz, which leaves %.1f %% but rounds corners %.1f times as "
                "much" % (t["left"], GOOD_PCT, str(t["from"]["shaper"]).upper(),
                          t["from"]["freq"], t["from"]["left"],
                          t["from"]["smoothing"] / t["smoothing"]
                          if t["smoothing"] else 0.))
    if rr.get("rule") == RULE_LEAST_SMOOTHING:
        return ("the fit of MZV, EI, 2HUMP_EI, 3HUMP_EI or a smooth version "
                "that leaves %g %% or less %s with the least "
                "smoothing, and never ZV (%s's figure is a score, not the "
                "vibration left)" % (GOOD_PCT, left_words(entry),
                                     figure_who(entry)))
    return ("the first of MZV, EI, 2HUMP_EI, 3HUMP_EI that leaves 5 % "
            "vibration or less, and never ZV")


def both_lines(axis, b):
    """Summary lines for one axis' result from two sensors
    (results.shaper.both[axis]); [] when it has no recommendation."""
    if not b or not (b.get("recommend") or {}).get("id"):
        return []
    if b.get("untrusted"):              # 0.42.1: each sensor's line says why
        return []
    rec = recommended_row(b)
    if not rec:
        return []
    chips = b.get("chips") or [s["chip"] for s in b.get("sensors") or []]
    head = "Shaper %s (%s: %s)" % (
        str(axis).upper(), "both sensors" if len(chips) == 2
        else "all %d sensors" % len(chips), " + ".join(chips))
    out = ["%s: %s %s %.1f Hz, %s, smoothing %.3f, max_accel %d "
           "(each figure the worse of the sensors'); damping %s" % (
               head, "best alternative (no need to change)"
               if (b.get("recommend") or {}).get("keep") else "recommended",
               str(rec["shaper"]).upper(), rec["freq"],
               figure_words(b, rec), rec["smoothing"], rec["max_accel"],
               damping_words(b))]
    for n in list(b.get("notes") or []) + extra_lines(b):
        low = n[:1].lower() if n[1:2].islower() else n[:1]   # not "mZV"
        out.append("%s: %s" % (head, low + n[1:].rstrip(".")
                               .replace(u"mm/s\u00b2", "mm/s^2")))
    return out


def damping_words(entry):
    """The design damping of a result: "0.066", "0.037 or less" when it is
    only an upper bound (a peak too narrow to measure), "-" without one."""
    z = (entry or {}).get("damping")
    if not z:
        return "-"
    return "%.3f%s" % (z, " or less" if damping_bound(entry) else "")


def damping_bound(entry):
    """True when the damping of this result is an upper bound: the peak it
    was read from is narrower than the spectrum's own line (0.41.0)."""
    e = entry or {}
    if e.get("sensors"):
        return any(s.get("damping_bound") for s in e["sensors"])
    return (e.get("damping_detail") or {}).get("resolved") is False


def extra_lines(entry):
    """0.41.0, third round: the plain sentences beside a recommendation:
    another resonance the row leaves, one no shaper reaches, the setting
    the printer already has, fits left out for their score."""
    rr = (entry or {}).get("recommend") or {}
    out = [(rr.get(k) or {}).get("text") for k in
           ("other_peak", "out_of_reach", "keep", "left_out")]
    one = (entry or {}).get("seen_by_one")
    if (entry or {}).get("seen_by_one_text"):          # 0.44.0 (finding 51)
        out.append(entry["seen_by_one_text"])
    elif one and (entry or {}).get("after_corner"):     # 0.42.0
        out.append("Not counted here: %s." % "; ".join(
            "a small peak at %.1f Hz (%.0f %% of the main peak) that only "
            "the %s shows" % (p["freq"], 100. * p["rel"], p["chip"])
            for p in one))
    return [t for t in out if t]


UNKNOWN_FIGURE = (
    "MotionCal could not tell what this firmware's own figure for a shaper "
    "means. To be on the safe side it is treated as a score, not as the "
    "share of vibration left, and does not decide anything here.")
