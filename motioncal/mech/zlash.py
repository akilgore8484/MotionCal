# MotionCal - Mechanics tab: Z backlash
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Z backlash, measured with the printer's own probe (0.43.0).

What is measured. Play in the Z drive (a loose coupler, a worn lead-screw
nut, a slack belt, a gearbox) lets the drive turn a little before the bed or
the gantry follows when Z changes direction. The toolhead then stands at a
slightly different real height after Z came DOWN to a commanded height than
after it came UP to the same commanded height. The difference is the lost
motion.

How. The probe is brought to its own measuring height with one ordinary
probe (the reference). From there Z goes to one fixed commanded height
again and again, by turns from above (a) and from below (b), always with the
same short move of STEP millimetres at the probe's own speed, and each time
the probe reads its distance to the bed WHILE Z STANDS STILL. Nothing goes
lower than where the reference probe itself stopped. The lost motion is the
difference between the two groups of readings; a steady drift over the run
(a warm bed, a warming sensor) is fitted and taken out, and the scatter that
is left says what the smallest visible difference was.

Which probes. Only a probe that reads a distance standing still can show
lost motion: Beacon, Cartographer and its relatives, [probe_eddy_current].
A probe that switches (a microswitch, an inductive probe, BLTouch, Klicky,
Tap, a load cell) cannot, and this is not a matter of how it is asked: it
only answers while the nozzle and the bed close in, and on that way the play
is taken up before it switches, the same way whatever Z did before. The
height it switches at is the same after an approach from above and from
below (tests/test_mech_zlash.py works it through for an axis with play). The
way back up does not help either: the travel from switching to letting go
is the play plus the switch's own, unknown, switching distance. So for
those probes info() says that the check cannot run, and why.

How a reading is taken, by what the probe object offers (read from Klipper's
klippy/extras/probe.py and probe_eddy_current.py, Kalico's, and Beacon's
beacon.py; no code of theirs is used):

  collector  Kalico: the probe's begin_collect_distance() gives distance
             samples with their times; the ones of a short standstill are
             averaged.
  session    Klipper: start_probe_session() / run_probe() /
             pull_probed_results(), asked with METHOD=scan ([probe_eddy_current]
             reads where it stands) and PROBE_METHOD=proximity (Beacon reads
             where it stands when it is within its dive threshold of its
             trigger distance, which is why STEP is kept below that).
  call       older Klipper: run_probe() returning the position.

A play longer than the approach move. The approach move can only take up
play that is shorter than itself. So one more reading is taken right where
the reference probe stopped (Z came down a long way to it: the play is taken
up downward). At the measuring height, reached from above, the probe must
then read STEP farther from the bed. If it reads clearly less (RISE_LEAST),
the drive turned without the toolhead following all the way: the play is
longer than the approach move, the difference between the two groups is too
small, and the result is given as "at least" (twice the approach move less
the rise that was seen), with the advice to repeat with a longer STEP.

After a session or call reading the commanded Z must be what it was. If the
probe moved Z by itself, the run ends with that as its result, because the
reading then says nothing about lost motion.

Nothing is changed by this test: Klipper has no setting that compensates Z
backlash. Z and the toolhead go back to where they were, also when the test
fails or is stopped.
"""
import logging
import math
import re

from . import MechError

NAME = "Z backlash"
REPEATS, REPEATS_MIN, REPEATS_MAX = 6, 3, 20
# the approach move (mm): long enough to take up any plausible play, short
# enough to stay within the height a Beacon reads at without diving
STEP, STEP_MIN, STEP_MAX = 0.4, 0.1, 1.0
SETTLE_S = 0.3          # standstill before a reading
SAMPLE_S = 0.2          # how long distance samples are averaged (collector)
FLOOR_UM = 1.0          # nothing smaller is ever called measurable
OUT_OF_RANGE = 50.      # mm: a distance sample from here on is no reading
# MotionCal's own choices, not from any document:
NEAR_STEP = 0.6         # lost motion above this part of STEP: STEP was too short
COARSE_UM = 20.0        # a run that could not have shown this much is coarse
# The probe must see the toolhead about STEP higher at the measuring height
# (reached from above) than where the reference probe stopped. Less than
# this part of STEP: the play is longer than the approach move takes up.
# Generous, because an eddy probe's own scale can be a few percent off.
RISE_LEAST = 0.75
# the reference probe must have come down at least this far (mm) for its
# stop to count as "play taken up downward"
REF_DROP = 2.0
# ... and a rise above this part of STEP, or the other way by more than
# RISE_BACK of it, means the probe's distance does not follow the Z moves
RISE_MOST, RISE_BACK = 1.5, 0.25
# two-sided 99 % points of Student's t by degrees of freedom: how many
# standard errors a difference has to be before it counts as seen
T99 = {1: 63.66, 2: 9.92, 3: 5.84, 4: 4.60, 5: 4.03, 6: 3.71, 7: 3.50, 8: 3.36,
       9: 3.25, 10: 3.17, 12: 3.05, 15: 2.95, 20: 2.85, 30: 2.75, 40: 2.70}
ABOVE, BELOW = "above", "below"

NO_PROBE = ("This printer has no probe that Klipper knows of, and this check "
            "measures with the probe.")
SWITCH_WHY = (
    "The probe here (%s) only tells the moment it switches, while the nozzle "
    "and the bed close in. On that way any play in Z is taken up before it "
    "switches, the same way every time, so it switches at the same height "
    "whether Z turned around just before or not. A switching probe cannot "
    "show lost motion. The check needs a probe that reads its distance to "
    "the bed while Z stands still: Beacon, Cartographer or an eddy current "
    "probe.")
NO_XY = ("This check needs separate X and Y axes to put the probe over a place "
         "on the bed (Cartesian, CoreXY and similar printers).")
UNKNOWN_WHY = ("MotionCal does not know how to ask this probe (%s) for a "
               "reading in this version of Klipper.")
MOVED = ("the probe moved Z by itself during a reading (from %.3f to %.3f "
         "mm). The test asks for a reading where Z stands; a reading after "
         "a move of the probe's own says nothing about lost motion. ")
MOVED_STEP = ("With STEP=%g the measuring height may be outside the range "
              "this probe reads at without coming down; try a smaller STEP")
MOVED_ALWAYS = ("This probe's software goes to a height of its own for every "
                "reading, so this check cannot be made with it")
NOT_FOLLOWING = (
    "the probe's readings do not follow the Z moves: at the measuring "
    "height, %d µm above where the first probe stopped, it read %d µm %s "
    "the bed than there. Its distance cannot be trusted at this height, so "
    "nothing is said about lost motion")
NOTHING_CHANGED = ("Nothing was changed: Klipper has no setting that "
                   "compensates Z backlash.")
CHECK = ("the couplers between the Z motors and the lead screws, the "
         "lead-screw nuts, on a belted Z the belt tension and the gearboxes")
# words in a probe's module or class name -> what it is called
FAMILIES = (("beacon", "Beacon"), ("cartographer", "Cartographer"),
            ("scanner", "Cartographer"), ("idm", "IDM"),
            ("eddy", "eddy current probe"))
SWITCHES = (("bltouch", "BLTouch"), ("smart_effector", "Smart Effector"),
            ("load_cell", "load cell probe"))


# ------------------------------------------------------------------ the numbers
def t99(dof):
    """How many standard errors count as seen, for `dof` degrees of freedom."""
    dof = int(dof)
    if dof < 1:
        return float("inf")
    keys = sorted(T99)
    for k in keys:
        if dof <= k:
            return T99[k]
    return T99[keys[-1]]


def estimate(readings):
    """The lost motion from the readings, in the order they were taken.

    readings: [{"from": "above" | "below", "gap": distance to the bed as the
    probe read it (mm; only differences matter)}, ...].

    A least-squares fit of  gap = level + drift * k + lost * (+1/2 from
    above, -1/2 from below): the drift term takes out a steady change over
    the run, which would otherwise look like lost motion when the two kinds
    alternate. Returns None when there are not at least two readings of
    each kind, else a dict in micrometres: lost_um (positive: Z stands
    higher after coming down than after coming up, as play in the drive
    does), se_um (its standard error), limit_um (the smallest difference
    this run could have shown), scatter_um (one reading's scatter),
    drift_um (per reading), dof, n_above, n_below, and `um`: every reading
    with the level and the drift taken out."""
    import numpy as np
    rows = [r for r in (readings or [])
            if r.get("from") in (ABOVE, BELOW) and r.get("gap") is not None]
    n_a = sum(1 for r in rows if r["from"] == ABOVE)
    n_b = len(rows) - n_a
    if n_a < 2 or n_b < 2:
        return None
    n = len(rows)
    k = np.arange(n, dtype=float) - (n - 1) / 2.
    s = np.array([.5 if r["from"] == ABOVE else -.5 for r in rows])
    y = np.array([float(r["gap"]) for r in rows]) * 1000.
    x = np.column_stack([np.ones(n), k, s])
    coef = np.linalg.lstsq(x, y, rcond=None)[0]
    resid = y - x.dot(coef)
    dof = n - 3
    sigma = math.sqrt(float(resid.dot(resid)) / dof)
    cov = np.linalg.inv(x.T.dot(x))
    se = sigma * math.sqrt(float(cov[2, 2]))
    flat = y - coef[0] - coef[1] * k
    return {"lost_um": float(coef[2]), "se_um": se,
            "limit_um": max(t99(dof) * se, FLOOR_UM), "scatter_um": sigma,
            "drift_um": float(coef[1]), "dof": dof, "n_above": n_a,
            "n_below": n_b, "um": [float(v) for v in flat]}


def _whole(um):
    """A figure for a sentence: whole micrometres, tens above 100."""
    um = abs(float(um))
    return int(round(um / 10.) * 10) if um >= 100 else int(round(um))


def judge(est, step, rise_um=None):
    """(status, headline, verdict, notes) for an estimate.

    status: "none" (smaller than this run could show), "lost" (seen),
    "more" (the play is longer than the approach move: at least so much),
    "reverse" (the two groups differ the other way, which play in the drive
    cannot do). rise_um: how much farther from the bed the probe read at the
    measuring height, reached from above, than where the reference probe
    stopped (None: not known)."""
    lost, limit = est["lost_um"], est["limit_um"]
    top = int(math.ceil(limit - 1e-9))
    notes = []
    step_um = float(step) * 1000.
    if rise_um is not None and rise_um < RISE_LEAST * step_um:
        least = _whole(2. * step_um - max(0., rise_um))
        return "more", "at least %d µm lost on reversal" % least, (
            "Before each reading from above, Z went up by %g mm and came "
            "back down by %g mm. The toolhead should then have stood %d µm "
            "higher than where the first probe stopped; the probe saw only "
            "%d µm. So the Z drive turned without the toolhead following all "
            "the way: its play is longer than the approach move of this "
            "test (STEP), and the lost motion is at least about %d µm. That "
            "is a lot: check %s, and the probe mount."
            % (2. * step, step, _whole(step_um), _whole(max(0., rise_um)),
               least, CHECK)), [
            "The two groups of readings differ by %d µm, but with play this "
            "long that figure is too small. Run the test again with a "
            "longer approach move (STEP) to measure it." % _whole(lost)]
    sure = ("The figure is the average difference between %d readings from "
            "above and %d from below, with a steady drift taken out. One "
            "reading scattered by about %.1f µm; a difference below %d µm "
            "would not have shown in this run."
            % (est["n_above"], est["n_below"], est["scatter_um"], top))
    if abs(lost) <= limit:
        status = "none"
        headline = "none measurable (below %d µm)" % top
        verdict = ("Z stood at the same height whether it came down or up to "
                   "it: no lost motion that this probe could show. Where the "
                   "weight of the bed or the gantry keeps the drive pressed "
                   "one way, play rarely shows, and that is good.")
        if limit > COARSE_UM:
            notes.append(
                "This run was coarse: the readings scattered so much that "
                "less than %d µm could not be seen. Check that the probe is "
                "mounted firmly and that nothing shakes the printer, or run "
                "it with more repeats." % top)
    elif lost > 0:
        status = "lost"
        headline = "about %d µm lost on reversal" % _whole(lost)
        verdict = ("After Z came up to the measuring height the toolhead "
                   "stood about %d µm nearer to the bed than after it came "
                   "down to the same height. That much movement is lost each "
                   "time Z changes direction. It matters for Z hops and for "
                   "the first layers after Z turned around. Check %s. A "
                   "probe mount that rocks looks the same, so check that "
                   "too." % (_whole(lost), CHECK))
        if lost > NEAR_STEP * float(step) * 1000.:
            notes.append(
                "The lost motion is close to the approach move of the test "
                "(STEP, %g mm), so the real figure may be larger. Run it "
                "again with a larger STEP." % step)
    else:
        status = "reverse"
        headline = ("unclear: the readings differ the other way, by %d µm"
                    % _whole(lost))
        verdict = ("After Z came up to the measuring height the toolhead "
                   "stood about %d µm FARTHER from the bed than after it "
                   "came down. Play in the Z drive cannot do that. Something "
                   "else moves between the readings: a probe or toolhead "
                   "that rocks, a bed that settles. Run the test again; if "
                   "it stays, look there first." % _whole(lost))
    return status, headline, verdict, [sure] + notes


def rise_um(z):
    """How much farther from the bed the probe read at the measuring height
    (reached from above) than where the reference probe stopped, in µm, or
    None when the run has no such reading."""
    ref = z.get("ref_gap")
    above = [float(x["gap"]) for x in (z.get("readings") or [])
             if x.get("from") == ABOVE and x.get("gap") is not None]
    if ref is None or not above:
        return None
    return round((sum(above) / len(above) - float(ref)) * 1000., 2)


def analyze(run_dir, meta):
    """The result for results.json (experimental -> zlash), from what the
    run stored in its meta. Everything a result says beyond the readings is
    worked out here, so a stored run can be analysed again."""
    z = (meta or {}).get("zlash")
    if not z:
        return None
    r = dict(z)
    r["name"] = NAME
    r["changed"] = NOTHING_CHANGED
    est = estimate(z.get("readings"))
    readings = [dict(x) for x in (z.get("readings") or [])]
    if est:
        for x, um in zip([x for x in readings if x.get("from") in (ABOVE, BELOW)
                          and x.get("gap") is not None], est.pop("um")):
            x["um"] = round(um, 2)
        r.update((k, round(v, 3) if isinstance(v, float) else v)
                 for k, v in est.items())
    r["readings"] = readings
    if z.get("error"):
        r["status"] = "error"
        r["headline"] = "no result: %s" % z["error"]
        r["verdict"], r["notes"] = "", []
    elif not est:
        r["status"] = "error"
        r["error"] = ("the test ended before there were two readings from "
                      "each side" + (" (it was stopped)" if z.get("stopped")
                                     else ""))
        r["headline"] = "no result: %s" % r["error"]
        r["verdict"], r["notes"] = "", []
    else:
        step = float(z.get("step") or STEP)
        rise = r["rise_um"] = rise_um(z)
        if rise is not None and not (-RISE_BACK * step * 1000. <= rise
                                     <= RISE_MOST * step * 1000.):
            r["status"] = "error"
            r["error"] = NOT_FOLLOWING % (
                _whole(step * 1000.), _whole(rise),
                "farther from" if rise > 0 else "nearer to")
            r["headline"] = "no result: %s" % r["error"]
            r["verdict"], r["notes"] = "", []
        else:
            r["status"], r["headline"], r["verdict"], r["notes"] = judge(
                est, step, rise)
        if z.get("stopped"):
            r["notes"].append("The test was stopped early; the result is "
                              "from the readings taken until then.")
    if z.get("restored") is False:
        r.setdefault("notes", []).append(
            "Z could not be moved back to where it was. Look at the printer "
            "before anything else moves.")
    return r


def summary_lines(res):
    if not res or not res.get("headline"):
        return []
    return ["%s: %s" % (NAME, res["headline"])]


# ------------------------------------------------------------------ the probe
class _Probe(object):
    """The printer's probe and how this test can ask it."""

    def __init__(self):
        self.obj = None             # the object asked for readings
        self.name = None            # what the user calls it
        self.kind = None            # "distance", "switch", "unknown"
        self.reader = None          # "collector", "session", "call"
        self.offsets = (0., 0.)
        self.offsets_known = False  # read from the probe (else unknown)
        self.speed = 5.             # the probe's own probing speed
        self.lift_speed = 5.
        self.step_max = STEP_MAX
        self.dive = None            # a Beacon's dive threshold (mm), if any


def _words(*objs):
    out = []
    for o in objs:
        if o is not None:
            out.append("%s.%s" % (type(o).__module__, type(o).__name__))
    return " ".join(out).lower()


def _has(obj, name):
    try:
        return callable(getattr(obj, name, None))
    except Exception:
        return False


def _float(v, default=None):
    try:
        v = float(v)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def find_probe(printer):
    """The printer's probe as a _Probe, or None when there is none."""
    device = None
    for n in ("beacon", "cartographer", "scanner", "idm"):
        device = printer.lookup_object(n, None)
        if device is not None:
            break
    obj = None
    if device is not None:
        # where the probes are objects of their own (Kalico), the one that
        # reads the distance, also when the touching one is the default
        obj = getattr(device, "registered_probe_proximity", None)
    if obj is None:
        obj = printer.lookup_object("probe", None)
    if obj is None:
        # Kalico keeps its probes in a list; one of them may be the default
        plist = printer.lookup_object("probe_list", None)
        if plist is not None and _has(plist, "get_default_probe"):
            obj = plist.get_default_probe()
        if obj is None and plist is not None and _has(plist, "get_all"):
            # no default: a probe that reads a distance, if one is listed
            for cand in (plist.get_all() or {}).values():
                if any(w in _words(cand, getattr(cand, "mcu_probe", None))
                       for w, _ in FAMILIES):
                    obj = cand
                    break
    if obj is None or getattr(obj, "probe_name", None) == "manual":
        return None
    p = _Probe()
    p.obj = obj
    mcu_probe = getattr(obj, "mcu_probe", None)
    words = _words(obj, mcu_probe, device)
    family = next((label for w, label in FAMILIES if w in words), None)
    collector = mcu_probe is not None and _has(mcu_probe,
                                               "begin_collect_distance")
    if _has(obj, "start_probe_session"):
        p.reader = "session"
    elif _has(obj, "run_probe"):
        p.reader = "call"
    if collector and p.reader:
        p.kind, p.reader = "distance", "collector"
    elif family and p.reader:
        p.kind = "distance"
    elif p.reader:
        p.kind = "switch"
    else:
        p.kind = "unknown"
    p.name = family or next((label for w, label in SWITCHES if w in words),
                            None) or "[probe]"
    try:
        off = obj.get_offsets()
        ox, oy = _float(off[0]), _float(off[1])
        if ox is not None and oy is not None:
            p.offsets, p.offsets_known = (ox, oy), True
    except Exception:
        logging.exception("MotionCal: Z backlash: reading the probe offsets")
    speed = lift = None
    if _has(obj, "get_probe_params"):
        try:
            params = obj.get_probe_params() or {}
            speed = _float(params.get("probe_speed"))
            lift = _float(params.get("lift_speed"))
        except Exception:
            pass
    if lift is None and _has(obj, "get_lift_speed"):
        try:
            lift = _float(obj.get_lift_speed())
        except Exception:
            pass
    if speed is None:
        speed = _float(getattr(obj, "speed", None)) or _float(
            getattr(device, "speed", None))
    p.speed = speed or lift or 5.
    p.lift_speed = lift or p.speed
    # a Beacon reads where it stands only within its dive threshold of its
    # trigger distance; above that it would come down by itself
    dive = _float(getattr(device, "trigger_dive_threshold", None))
    if dive is not None:
        p.dive = dive
        p.step_max = max(STEP_MIN, min(STEP_MAX, round(dive - 0.1, 3)))
    return p


def _why(p):
    if p is None:
        return NO_PROBE
    if p.kind == "switch":
        return SWITCH_WHY % p.name
    if p.kind != "distance":
        return UNKNOWN_WHY % p.name
    return ""


def _pair(v):
    """Two numbers from a config value: a list or tuple as Klipper parsed
    it, or the text "30, 30" as it stands in printer.cfg. None otherwise."""
    if isinstance(v, str):
        v = [x for x in re.split(r"[,\s]+", v.strip()) if x]
    try:
        if len(v) != 2:
            return None
        a, b = _float(v[0]), _float(v[1])
    except TypeError:
        return None
    return None if a is None or b is None else (a, b)


def _section(settings, name):
    for k, v in (settings or {}).items():
        if str(k).strip().lower() == name and isinstance(v, dict):
            return dict((str(o).lower(), x) for o, x in v.items())
    return None


def mesh_area(ml):
    """Where [bed_mesh] probes, in probe coordinates (Klipper's bed_mesh
    takes mesh_min/mesh_max, or mesh_radius around mesh_origin, as places
    of the probe, and the user chose them over the bed):
    {"kind": "rect", "x_min", "x_max", "y_min", "y_max"} or
    {"kind": "round", "x", "y", "radius"}; None without a readable
    [bed_mesh]. Klipper's parsed settings first, printer.cfg's text second."""
    sources = []
    now = getattr(ml, "_settings_now", None)
    if callable(now):
        try:
            sources.append(now())
        except Exception:
            logging.exception("MotionCal: Z backlash: reading the settings")
    sources.append(getattr(ml, "settings", None))
    for settings in sources:
        sec = _section(settings, "bed_mesh")
        if sec is None:
            continue
        radius = _float(sec.get("mesh_radius"))
        if radius is not None and radius > 0:
            origin = _pair(sec.get("mesh_origin")) if sec.get(
                "mesh_origin") is not None else (0., 0.)
            if origin is not None:
                return {"kind": "round", "x": origin[0], "y": origin[1],
                        "radius": radius}
            continue
        lo, hi = _pair(sec.get("mesh_min")), _pair(sec.get("mesh_max"))
        if lo is not None and hi is not None and lo[0] < hi[0] \
                and lo[1] < hi[1]:
            return {"kind": "rect", "x_min": lo[0], "x_max": hi[0],
                    "y_min": lo[1], "y_max": hi[1]}
    return None


def probe_area(ml):
    """Where the probe may stand for this test: inside the bed mesh area
    when [bed_mesh] gives one (those places are known to be over the bed),
    else inside the X and Y travel. Same shape as mesh_area() plus "from":
    "bed_mesh" or "travel"."""
    area = mesh_area(ml)
    if area is not None:
        area["from"] = "bed_mesh"
        return area
    ax = (ml.info or {}).get("axes") or {}
    return {"kind": "rect", "from": "travel",
            "x_min": float(ax["x"]["min"]), "x_max": float(ax["x"]["max"]),
            "y_min": float(ax["y"]["min"]), "y_max": float(ax["y"]["max"])}


def _inside(area, px, py):
    if area["kind"] == "round":
        return math.hypot(px - area["x"], py - area["y"]) \
            <= area["radius"] + 1e-6
    return (area["x_min"] - 1e-6 <= px <= area["x_max"] + 1e-6
            and area["y_min"] - 1e-6 <= py <= area["y_max"] + 1e-6)


def _area_text(area):
    if area["kind"] == "round":
        where = ("within %g mm of X%g Y%g" % (area["radius"], area["x"],
                                             area["y"]))
    else:
        where = "X %g to %g, Y %g to %g" % (area["x_min"], area["x_max"],
                                            area["y_min"], area["y_max"])
    if area["from"] == "bed_mesh":
        return "the bed mesh area of [bed_mesh] (%s)" % where
    return "the travel of the X and Y axes (%s)" % where


def place(info, offsets, area=None):
    """Where the toolhead stands when nothing is entered: the probe over the
    middle of `area` (the bed mesh area) when given, else over the middle of
    the travel, the toolhead kept inside the axis limits. (x, y)."""
    ax = (info or {}).get("axes") or {}
    out = []
    for a, off in zip("xy", offsets):
        lo, hi = float(ax[a]["min"]), float(ax[a]["max"])
        if area is None:
            mid = (lo + hi) / 2.
        elif area["kind"] == "round":
            mid = area[a]
        else:
            mid = (area[a + "_min"] + area[a + "_max"]) / 2.
        out.append(min(hi, max(lo, mid - off)))
    return out[0], out[1]


def seconds(repeats, step, speed):
    """About how long the test takes (s): the way there and the reference
    probe, then two readings per repeat."""
    return 12. + 2. * repeats * (2. * step / max(speed, .1) + SETTLE_S
                                 + SAMPLE_S + .5)


def info(ml):
    """For the dashboard: can the test run here, and what its dialog needs."""
    p = find_probe(ml.printer)
    why = _why(p)
    if why:
        return {"available": False, "why": why, "probe": p.name if p else None,
                "kind": p.kind if p else None}
    ax = (ml.info or {}).get("axes") or {}
    if not all(a in ax for a in "xy"):
        return {"available": False, "why": NO_XY, "probe": p.name,
                "kind": p.kind}
    area = probe_area(ml)
    x, y = place(ml.info, p.offsets, area)
    step = min(STEP, p.step_max)
    speed = _speed(ml, p)
    return {"available": True, "probe": p.name, "kind": p.kind,
            "probe_area": area,
            "x_offset": p.offsets[0], "y_offset": p.offsets[1],
            "x": round(x, 3), "y": round(y, 3),
            "x_min": ax["x"]["min"], "x_max": ax["x"]["max"],
            "y_min": ax["y"]["min"], "y_max": ax["y"]["max"],
            "repeats": REPEATS, "repeats_min": REPEATS_MIN,
            "repeats_max": REPEATS_MAX, "step": step, "step_min": STEP_MIN,
            "step_max": p.step_max, "speed": speed,
            "seconds": round(seconds(REPEATS, step, speed))}


def _speed(ml, p, lift=False):
    """The speed of the approach moves: the probe's own probing speed (its
    lift speed for the way back up at the end), never above what the printer
    allows for Z or at all."""
    lim = (ml.info or {}).get("limits") or {}
    tops = [_float(lim.get("max_z_velocity")), _float(lim.get("max_velocity"))]
    return min([p.lift_speed if lift else p.speed] + [t for t in tops if t])


def options(ml, gcmd, p):
    """REPEATS, STEP, X, Y as the test will use them. Raises MechError."""
    repeats = gcmd.get_int("REPEATS", REPEATS)
    if not REPEATS_MIN <= repeats <= REPEATS_MAX:
        raise MechError("REPEATS must be from %d to %d"
                        % (REPEATS_MIN, REPEATS_MAX))
    step = gcmd.get_float("STEP", min(STEP, p.step_max))
    if not STEP_MIN - 1e-9 <= step <= p.step_max + 1e-9:
        raise MechError(
            "STEP must be from %g to %g mm%s" % (
                STEP_MIN, p.step_max, "" if p.step_max >= STEP_MAX else
                " (this probe comes down by itself when it stands higher "
                "above its own measuring height)"))
    area = probe_area(ml)
    dx, dy = place(ml.info, p.offsets, area)
    x, y = gcmd.get_float("X", dx), gcmd.get_float("Y", dy)
    ax = ml.info["axes"]
    for a, v in (("x", x), ("y", y)):
        lo, hi = float(ax[a]["min"]), float(ax[a]["max"])
        if not (math.isfinite(v) and lo - 1e-6 <= v <= hi + 1e-6):
            raise MechError("%s=%g is outside the travel of the axis (%g to "
                            "%g)" % (a.upper(), v, lo, hi))
    # The reference probe is an ordinary probe: Z comes down until the probe
    # sees the bed. A probe that is not over the bed (past its edge, over
    # the frame) may never see it, and Z then keeps coming down with the
    # nozzle over the bed. So the PROBE's place is checked, not only the
    # toolhead's.
    if not getattr(p, "offsets_known", False):
        raise MechError(
            "MotionCal could not read the X and Y offset of the probe from "
            "Klipper, so it cannot check that the probe will stand over the "
            "bed")
    px, py = x + p.offsets[0], y + p.offsets[1]
    if not _inside(area, px, py):
        raise MechError(
            "with the toolhead at X%g Y%g the probe would stand at X%g Y%g "
            "(probe offset X%g Y%g), outside %s. A probe that is not over the "
            "bed may never see it, and Z would keep coming down with the "
            "nozzle over the bed. Choose X and Y so that the probe stands "
            "inside that area" % (x, y, round(px, 3), round(py, 3),
                                  p.offsets[0], p.offsets[1],
                                  _area_text(area)))
    return {"repeats": repeats, "step": step, "x": x, "y": y}


# ------------------------------------------------------------------ readings
def _gcmd(ml, params):
    name = "MOTIONCAL_TEST_Z_BACKLASH"
    return ml.gcode.create_gcode_command(name, name, dict(params))


# one probe, one sample, the distance-reading method of a Beacon
REF_PARAMS = {"SAMPLES": "1", "SAMPLES_TOLERANCE_RETRIES": "0",
              "PROBE_METHOD": "proximity"}
# and for a reading: [probe_eddy_current] reads where it stands
READ_PARAMS = dict(REF_PARAMS, METHOD="scan")


def _probe_once(p, gcmd):
    """One probe through the probe's own interface; the Z it reports."""
    obj = p.obj
    if _has(obj, "start_probe_session"):
        session = obj.start_probe_session(gcmd)
        try:
            session.run_probe(gcmd)
            res = session.pull_probed_results()
        except Exception:
            try:
                session.end_probe_session()
            except Exception:
                logging.exception("MotionCal: ending the probe session")
            raise
        session.end_probe_session()
        if not res:
            raise MechError("the probe gave no result")
        res = res[0]
    else:
        res = obj.run_probe(gcmd)
    # a position [x, y, z], or Klipper's result whose third field is the
    # bed's Z: both grow by what the probe stands nearer to the bed
    return float(res[2])


def _read(ml, p, gcmd, z_here, step):
    """The probe's distance to the bed while Z stands still (mm; only
    differences between readings matter)."""
    th = ml._toolhead()
    th.wait_moves()
    if p.reader == "collector":
        # The collector keeps the probe's data stream open until finish()
        # is called, so it is called whatever happens in between.
        collector = p.obj.mcu_probe.begin_collect_distance()
        end, finished = 0., False
        try:
            start = th.get_last_move_time() + SETTLE_S
            end = start + SAMPLE_S
            th.dwell(SETTLE_S + SAMPLE_S)
            finished = True
            samples = collector.finish(end)
        finally:
            if not finished:
                try:
                    collector.finish(end)
                except Exception:
                    logging.exception("MotionCal: Z backlash: closing the "
                                      "probe's distance samples")
        seen = [float(s[1]) for s in samples if start <= float(s[0]) < end]
        if not seen:
            raise MechError("the probe sent no distance while Z stood still")
        # a sample the probe could not turn into a distance comes as a
        # placeholder far out of range (Beacon: 99.0) or as no number
        vals = [v for v in seen if math.isfinite(v) and 0. < v < OUT_OF_RANGE]
        if not vals:
            raise MechError("the probe is outside the range it can read at "
                            "the measuring height")
        return sum(vals) / len(vals)
    th.dwell(SETTLE_S)
    z = _probe_once(p, gcmd)
    now = th.get_position()[2]
    if abs(now - z_here) > 1e-4:
        raise MechError(MOVED % (z_here, now) + (
            MOVED_STEP % step if p.dive is not None else MOVED_ALWAYS))
    return z_here - z


def _plain(e):
    text = str(e).strip().split("\n")[0]
    return text[:-1] if text.endswith(".") else text


def run(ml, gcmd, run_dir, center, meta):
    """The test, as one test of a run (the toolhead is at `center`)."""
    from .. import webapi
    p = find_probe(ml.printer)
    why = _why(p)
    if why:
        raise MechError(why)
    opt = options(ml, gcmd, p)
    repeats, step, x, y = opt["repeats"], opt["step"], opt["x"], opt["y"]
    speed = _speed(ml, p)
    th = ml._toolhead()
    start = [float(v) for v in th.get_position()[:3]]
    res = {"probe": p.name, "reader": p.reader, "x": x, "y": y,
           "probe_x": x + p.offsets[0], "probe_y": y + p.offsets[1],
           "repeats": repeats, "step": step, "speed": speed,
           "start_z": start[2], "readings": [], "error": None,
           "stopped": False, "restored": None}
    meta["zlash"] = res
    ml._msg(gcmd, "Z backlash with the %s at X%.1f Y%.1f: one probe to find "
            "its height, then %d readings from above and %d from below at one "
            "height, each after a move of %g mm at %g mm/s. Nothing goes "
            "lower than the probe's own probing does. About %d s"
            % (p.name, x, y, repeats, repeats, step, speed,
               round(seconds(repeats, step, speed))))
    ref, read = _gcmd(ml, REF_PARAMS), _gcmd(ml, READ_PARAMS)
    total = 2 * repeats
    try:
        try:
            ml._move([x, y, start[2]], ml.travel_speed)
            th.wait_moves()
            ml._stop_point()
            ml.web.progress(.03, "Z backlash: the probe finds its height")
            _probe_once(p, ref)
            th.wait_moves()
            z_ref = float(th.get_position()[2])
            z_m = z_ref + step
            zmax = _float(((ml.info["axes"].get("z") or {}).get("max")))
            if zmax is not None and z_m + step > zmax:
                raise MechError("there is no room above the probe's height "
                                "(Z %.2f) for the approach from above"
                                % z_ref)
            res["z_ref"], res["z_measure"] = round(z_ref, 5), round(z_m, 5)
            if start[2] - z_ref >= REF_DROP:
                # where the probe stopped after its long way down: the
                # height every later reading is compared with
                res["ref_gap"] = round(_read(ml, p, read, z_ref, step), 6)
            for i in range(total):
                ml._stop_point()
                side = ABOVE if i % 2 == 0 else BELOW
                ml.web.progress(.06 + .9 * i / total,
                                "Z backlash: reading %d of %d (from %s)"
                                % (i + 1, total, side))
                # from above: up past the height, then down to it; from
                # below: down to where the reference probe stopped, then up
                ml._move([x, y, z_m + step if side == ABOVE else z_ref], speed)
                ml._move([x, y, z_m], speed)
                gap = _read(ml, p, read, z_m, step)
                res["readings"].append({"from": side, "gap": round(gap, 6)})
        except webapi.Stopped:
            res["stopped"] = True
            raise
        except MechError as e:
            res["error"] = _plain(e)
        except ml.printer.command_error as e:
            res["error"] = "the probe reported: %s" % _plain(e)
    finally:
        # Z back first, then the toolhead: also after a failure or a Stop
        try:
            th.wait_moves()
            here = th.get_position()
            ml._move([here[0], here[1], max(start[2], here[2])],
                     _speed(ml, p, lift=True))
            ml._move(start, ml.travel_speed)
            th.wait_moves()
            res["restored"] = True
        except Exception:
            logging.exception("MotionCal: Z backlash: moving back failed")
            res["restored"] = False
    out = analyze(run_dir, meta)
    ml._msg(gcmd, "%s: %s. %s" % (NAME, out["headline"], " ".join(
        [x for x in [out.get("verdict")] + list(out.get("notes") or []) if x]
        + [NOTHING_CHANGED])))
    return res


HELP = ("How much Z movement is lost when Z changes direction, measured with "
        "a probe that reads its distance to the bed (Beacon, Cartographer, "
        "eddy current) [X= Y= REPEATS=6 STEP=0.4] CONFIRM=1")


def command(ml, gcmd):
    """MOTIONCAL_TEST_Z_BACKLASH [X= Y=] [REPEATS=6] [STEP=0.4] CONFIRM=1

    X, Y: where the toolhead stands (default: the probe over the middle of
    the bed). REPEATS: readings from each side. STEP: the length of the move
    Z makes to the measuring height before each reading (mm)."""
    ml._need_info(gcmd)
    p = find_probe(ml.printer)
    why = _why(p)
    if why:
        raise gcmd.error("MotionCal: Z backlash cannot run here. %s" % why)
    try:
        opt = options(ml, gcmd, p)
    except MechError as e:
        raise gcmd.error("MotionCal: %s; nothing was started" % e)
    if not gcmd.get_int("CONFIRM", 0):
        ml._guard(gcmd, moves=False)
        ml._msg(gcmd, "this test moves the toolhead to X%.1f Y%.1f and "
                "brings the %s down to its measuring height above the bed, "
                "as an ordinary probe does. Then Z moves up and down by %g mm "
                "%d times and the probe reads its distance each time. Clear "
                "the bed under the probe, then repeat the command with "
                "CONFIRM=1" % (opt["x"], opt["y"], p.name, opt["step"],
                               2 * opt["repeats"]))
        return
    # 0.44.1: also refused when the command waited behind another test
    from .. import exp_stealth
    exp_stealth.refuse_if_busy(ml, gcmd)
    if ml._guard(gcmd):
        ml._execute(gcmd, ["drivers", "zlash"])


COMMANDS = (("TEST_Z_BACKLASH", command, HELP),)
