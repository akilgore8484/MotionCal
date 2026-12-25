"""Tips from more than one test (0.42.0): what the input shaper and the belt
test say together, and what changed since the last run; and whether a
Pulse recording can be trusted at all (0.42.1).

One graph alone rarely has one cause. A wide X peak can come from the belts,
the rail or the toolhead; a belt test that matches takes the belts out of it.
Everything here is worked out from stored results. The tips change no result;
mark_untrusted() does: it takes the recommendation off an axis that barely
moved in a Pulse test. The causes named are the
rules of thumb of analysis/hints.py (from the Voron community's experience as
collected by Reth), worded as what "often" is behind something. The limits
are MotionCal's own choice.

results["tips"]: [{"kind": "together" | "change", "where": "shaper" |
"belts", "axis": "x" | "y" | None, "text": one or two sentences}]
An axis without a recommendation: "untrusted" (the sentence that says why) in
each of its shaper tests and in its result for both sensors."""
import json
import os
import time

from .analysis import hints

WIDE = 0.07             # damping: clearly above the usual 0.03 to 0.06
WIDER_THAN = 1.3        # ... and one axis clearly wider than the other
MATCH_HZ = 1.6          # belts: every peak pair this close or closer
DIFFER_HZ = 3.0         # ... and clearly apart from here on
MOVED_HZ = 3.0          # a main peak has moved: by this much ...
MOVED_SHARE = 0.04      # ... and by this share of its frequency
# One axis answers with 1/8 of the other's power or less. Over the stored
# recordings of four CoreXY printers: 12, 54 and 67 times in the three Pulse
# runs whose axis was sticking (up to 118 on a second sensor), 5.3 at most in
# the six others.
WEAK = 8.
# What the sensor reads when the toolhead just follows the test: the stored
# power per accel_per_hz squared and per Hz, for a test over 130 Hz. The
# firmware's spectrum is divided by the frequency, so it rises with the
# frequency and not with its square (0.42.2; 0.42.1 took the square, which was
# too strict above about 70 Hz). At a resonance the axis moves more than that:
# 11 times and up in power on every Pulse recording that was right, 0.3 to 1.5
# times on the axis that stuck. A damping of 0.3 still gives about 3.8.
FOLLOWS = 6.2e-3
STUCK = 3.
STRONGER = 8.           # Sweep against Pulse at the same peak: drag
WIDER = 1.4             # its width has changed: by this factor or more
LOOK_BACK = 40          # runs that are looked through for another test
KEEP_DAYS = 60.         # an older test says little about the printer today


# -- small helpers ---------------------------------------------------------------
def _l(x):
    """A curve as a plain list (an array while a run is being analysed)."""
    return [] if x is None else [float(v) for v in x]


def _day(run_id):
    """"20261223-182219" -> "2026-12-23"."""
    d = str(run_id or "")[:8]
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:]) if len(d) == 8 and \
        d.isdigit() else str(run_id)


def _days(run_id):
    try:
        return time.mktime(time.strptime(str(run_id)[:15], "%Y%m%d-%H%M%S")) \
            / 86400.
    except (ValueError, OverflowError):
        return None


def _in_sweep(peaks):
    return [p for p in peaks or [] if not p.get("above_sweep")
            and not p.get("at_sweep_end")]


def width(freqs, psd, f0):
    """Full width (Hz) of the peak at f0 at half its height, or None. The
    plain width of the curve, the same for results of every version."""
    if not len(freqs) or not f0:
        return None
    i = min(range(len(freqs)), key=lambda k: abs(freqs[k] - f0))
    half = float(psd[i]) / 2.
    if half <= 0:
        return None
    out = []
    for step in (-1, 1):
        k = i
        while 0 <= k + step < len(freqs) and psd[k] > half:
            k += step
        if psd[k] > half:
            return None                 # runs out of the sweep
        a, b = k, k - step              # a at or under half, b above it
        out.append(freqs[a] + (half - psd[a]) / (psd[b] - psd[a])
                   * (freqs[b] - freqs[a]))
    return float(out[1] - out[0])


def is_corexy(meta):
    return "corexy" in str(((meta.get("discovery") or {})
                            .get("kinematics")) or "").lower()


def _made(ex):
    """How a sweep was made, as far as two results can be compared."""
    ex = ex or {}
    return (ex.get("mode"), ex.get("accel_per_hz"), ex.get("hz_per_sec"),
            tuple(round(float(v) / 10.) for v in (ex.get("point") or [])[:2]))


# -- another test of the same printer ----------------------------------------------
def newest(run_dir, test):
    """The newest run before this one with `test` ("shaper" or "belts"):
    (run id, its results) or None.
    meta.json, which is small, says which tests a run has; only the one
    that is used is read whole."""
    root = os.path.dirname(os.path.abspath(run_dir.rstrip("/")))
    me = os.path.basename(run_dir.rstrip("/"))
    try:
        names = sorted((n for n in os.listdir(root) if n < me), reverse=True)
    except OSError:
        return None
    now = _days(me)
    for n in names[:LOOK_BACK]:
        then = _days(n)
        if now is not None and then is not None and now - then > KEEP_DAYS:
            break
        d = os.path.join(root, n)
        try:
            with open(os.path.join(d, "meta.json")) as f:
                done = json.load(f)
            done = done.get("done") or done.get("tests") or []
            if not any(str(x).startswith(test) for x in done):
                continue
            with open(os.path.join(d, "results.json")) as f:
                r = json.load(f)
            got = r.get(test)
            if test == "shaper":
                got = (got or {}).get("tests")
            if got:
                if test == "belts":     # 0.44.0: rated from its stored curves
                    try:
                        from .analysis import belts as _belts
                        _belts.add_stored_ratings(r)
                    except Exception:
                        pass
                return n, r
        except Exception:
            continue
    return None


# -- the belts in one word ------------------------------------------------------------
def _rated_state(r):
    """0.44.1: the belts in one word by a result's rating, so that a tip
    never says the opposite of the rating beside it: "match" for a rating
    of Excellent or Good; "differ" where the rating itself names a tension
    gap (its cause is the frequency gap, in the tallest pair, and it reads
    under Good); "unclear" otherwise. (state, Hz apart, lower belt), or
    None for a result without a score (no signal, no complete pair)."""
    rt = r["rating"]
    if rt.get("score") is None:
        return None
    gap = next((p for p in rt.get("pairs") or []
                if isinstance(p, dict) and p.get("costs")), None)
    apart, lower = 0., None
    if gap is not None and isinstance(gap.get("gap_hz"), (int, float)):
        apart = abs(float(gap["gap_hz"]))
        lower = "A" if gap["gap_hz"] > 0 else "B" if gap["gap_hz"] < 0 \
            else None
    else:
        t = next((t for t in rt.get("terms") or []
                  if isinstance(t, dict) and t.get("name") == "frequency_gap"),
                 None)
        if t and isinstance(t.get("value"), (int, float)):
            apart = float(t["value"])
    if rt.get("verdict") in ("Excellent", "Good"):
        return "match", apart, lower
    if rt.get("main") == "frequency_gap" and rt.get("gap_on_main_pair"):
        return "differ", apart, lower
    return "unclear", apart, lower


def belt_state(belts):
    """{"state": "match" | "differ" | "unclear", "apart": Hz, "lower": "A" /
    "B" / None, "verdict"} over every sensor of a belt result, or None.
    0.44.1: a result with a rating goes by the rating (_rated_state), every
    sensor alike; where the sensors do not agree, "unclear"."""
    rs = [r for r in (belts or {}).values()
          if isinstance(r, dict) and (r.get("pairs")
                                      or isinstance(r.get("rating"), dict))]
    if not rs:
        return None
    if any(r.get("verdict") == "Runs disagree"
           or (r.get("rating") or {}).get("verdict") == "Runs disagree"
           for r in rs):
        return {"state": "unclear", "apart": 0., "lower": None,
                "verdict": "Runs disagree"}
    rated = [r for r in rs if isinstance(r.get("rating"), dict)]
    if rated:
        got = [x for x in (_rated_state(r) for r in rated) if x is not None]
        names = set(x[0] for x in got)
        state = names.pop() if len(names) == 1 else "unclear"
        same = [x for x in got if x[0] == state]
        top = max(same, key=lambda x: x[1]) if same else ("unclear", 0., None)
        return {"state": state, "apart": top[1], "lower": top[2],
                "verdict": rated[0]["rating"].get("verdict")}
    worst, lower, fine = 0., None, True
    for r in rs:
        v = r.get("verdict")
        fine = fine and v in ("Excellent", "Good")
        for p in r.get("pairs") or []:
            a, b = p.get("a_fine_hz"), p.get("b_fine_hz")
            if a is None or b is None:
                a, b = p.get("a_hz"), p.get("b_hz")
            if a is None or b is None:
                continue
            if abs(a - b) > worst:
                worst, lower = abs(a - b), "A" if a < b else "B"
        fine = fine and not (r.get("unpaired_a") or r.get("unpaired_b"))
    state = "match" if fine and worst <= MATCH_HZ else \
        "differ" if worst > DIFFER_HZ else "unclear"
    return {"state": state, "apart": worst, "lower": lower,
            "verdict": rs[0].get("verdict")}


def _belt_words(b, when, later=False):
    """later: the belts were tested after the input shaper."""
    if b is None:
        return ""
    if later and b["state"] == "match":
        return (" The belts match now (%s). The input shaper test is older: "
                "run it again before looking further." % when)
    if b["state"] == "match":
        return (" The belts match (%s), so uneven belt tension is not the "
                "likely cause." % when)
    if b["state"] == "differ":
        return (" The belts are up to %.1f Hz apart (%s%s): even them out "
                "first, then run this test again."
                % (b["apart"], when, "; belt %s is the lower one" % b["lower"]
                   if b.get("lower") else ""))
    return ""


def mode_of(test):
    """"pulse" or "sweep" of a shaper test (a result that does not say was
    made by a version that knew only Pulse, unless it has a carrier)."""
    ex = (test or {}).get("excitation") or {}
    return ex.get("mode") or ("sweep" if ex.get("carrier") else "pulse")


def moved(t):
    """How much an axis moved at its main peak against what the test asked
    for (power, see FOLLOWS), or None when it cannot be told."""
    f0, ex = t.get("main_peak"), t.get("excitation") or {}
    aph, sweep = ex.get("accel_per_hz"), t.get("sweep") or []
    if not f0 or not aph or len(sweep) != 2 or None in sweep \
            or sweep[1] <= sweep[0]:
        return None
    top = max([p for f, p in zip(_l(t.get("freqs")), _l(t.get("psd")))
               if abs(f - f0) <= 0.05 * f0] or [0.])
    if top <= 0.:
        return None
    return top * (sweep[1] - sweep[0]) / 130. / (aph ** 2 * f0) / FOLLOWS


def is_stuck(t):
    """True when even the main peak of this test is hardly more than the
    toolhead following the test, or less."""
    m = moved(t)
    return m is not None and m < STUCK


STICKS = ("An axis that sticks can barely move in a Pulse test, and its real "
          "resonance can be missing from the graph")


def untrusted_axes(shaper, corexy):
    """{axis: sentence} of the axes that barely moved in a Pulse test. A
    shaper chosen from such a recording can miss the real resonance."""
    tests = [t for t in (shaper or {}).get("tests") or [] if t.get("peaks")]
    pulse = {a: [t for t in tests if t.get("axis") == a] for a in "xy"}
    pulse = {a: ts for a, ts in pulse.items()
             if ts and all(mode_of(t) == "pulse" for t in ts)}
    out = {}
    weak = weak_axis(shaper) if corexy and len(pulse) == 2 else None
    for a, ts in sorted(pulse.items()):
        if weak and weak[0] == a:
            why = "it answered this Pulse test with only about 1/%d of %s's " \
                "power, allowing for the damping" % (
                    weak[1], "Y" if a == "x" else "X")
        elif all(is_stuck(t) for t in ts):
            why = "even at its strongest peak it moved hardly more than " \
                "this Pulse test asked for, so no resonance shows"
        else:
            continue
        out[a] = "No recommendation for %s: %s. %s. Run the test again with " \
            "Sweep and choose from that one." % (a.upper(), why, STICKS)
    return out


def mark_untrusted(shaper, corexy):
    """0.42.1: take the recommendation off those axes. The sentence is stored
    as "untrusted" in each of the axis' tests and in its result for both
    sensors; the recommended row becomes the best fit of the recording."""
    from . import shaper_pick
    out = untrusted_axes(shaper, corexy)
    for a, text in out.items():
        both = ((shaper.get("both") or {}).get(a),)
        for t in [t for t in shaper["tests"] if t.get("axis") == a
                  and t.get("peaks")] + [b for b in both if b]:
            t["untrusted"] = text
            shaper_pick.withdraw(t)
    return out


def weak_axis(shaper):
    """(axis, how many times less power) when one axis answers with a small
    part of the other's power on every sensor, else None. A resonance's
    power in the sweep also falls with its damping, squared, while the
    ringing after a corner does not: that part is taken out first."""
    top = {}
    for t in (shaper or {}).get("tests") or []:
        v = _l(t.get("psd"))
        if v and max(v) > 0:
            if not t.get("damping"):
                return None
            top.setdefault(t.get("chip"), {})[t["axis"]] = \
                max(v) * float(t["damping"]) ** 2
    r = [d["y"] / d["x"] for d in top.values() if "x" in d and "y" in d]
    if not r:
        return None
    if max(r) <= 1. / WEAK:
        return "y", int(round(1. / max(r)))
    if min(r) >= WEAK:
        return "x", int(round(min(r)))
    return None


# -- the tips -----------------------------------------------------------------------------
def together(meta, shaper, belts, when, later=False):
    """Input shaper and belts read side by side. shaper: results["shaper"]
    (this run's or an earlier one's); belts: results["belts"] or None;
    when: words for where the belt result is from."""
    if not is_corexy(meta):
        return []           # only there do both belts share both axes
    by = {}
    for t in (shaper or {}).get("tests") or []:
        if t.get("damping") and t.get("main_peak"):
            by.setdefault(t["axis"], []).append(t)
    b = belt_state(belts)
    out = []
    # an axis counts as wide when every sensor says so
    wide = {a: min(t["damping"] for t in ts) for a, ts in by.items()
            if min(t["damping"] for t in ts) > WIDE}
    said = _belt_words(b, when, later)
    weak = weak_axis(shaper)
    pulse = weak and all(mode_of(t) == "pulse" for ts in by.values()
                         for t in ts)
    if weak:
        a, o = weak[0].upper(), "Y" if weak[0] == "x" else "X"
        if pulse:
            out.append((weak[0], "%s answered this Pulse test with only about "
                        "1/%d of %s's power, allowing for the damping. %s. Run the test with Sweep at "
                        "the same spot and compare: if Sweep is much "
                        "stronger, look for drag in the rails, bearings and "
                        "belt path." % (a, weak[1], o, STICKS)))
        else:
            out.append((weak[0], "%s answers the test much more weakly than "
                        "%s, with Sweep too: about 1/%d of the power, "
                        "allowing for the damping. With "
                        "the motors off, slide the toolhead along %s by hand "
                        "and feel for drag or rough spots."
                        % (a, o, weak[1], a)))
    if pulse:
        wide = {}           # the weak axis' width says nothing here
    if len(wide) == 2:
        out.append((None, "Both main peaks are wide (damping %.3f on X, %.3f "
                    "on Y). What both directions share is worth checking "
                    "first: the toolhead's screws, how the sensor is fixed, "
                    "and whether the printer rocks on its table.%s"
                    % (wide["x"], wide["y"], said)))
    elif wide and len(by) == 2 and list(wide.values())[0] >= WIDER_THAN * min(
            t["damping"] for a, ts in by.items() if a not in wide for t in ts):
        a = list(wide)[0]
        out.append((a, "Only the %s peak is wide (damping %.3f). That often "
                    "comes from %s.%s" % (
                        a.upper(), wide[a],
                        "what moves in X alone: the carriage, its rail or "
                        "bearings, and the toolhead on it" if a == "x" else
                        "what moves in Y alone: the gantry, its joints and "
                        "the Y rails", said)))
    for a in sorted(by):
        for t in by[a]:
            tw = hints.twins(_l(t.get("freqs")), _l(t.get("psd")),
                             _in_sweep(t.get("peaks")))
            if not tw or b is None or b["state"] == "unclear" or (
                    weak and weak[0] == a):
                continue
            out.append((a, "%s shows two peaks close together (%.0f and %.0f "
                        "Hz).%s" % ((a.upper(),) + tuple(tw["freqs"]) + (
                            said + (" Look at the toolhead's screws and the "
                                    "rail first." if b["state"] == "match"
                                    and not later
                                    else ""),))))
            break
    return [{"kind": "together", "where": "shaper", "axis": a, "text": x}
            for a, x in out]


def _strong(t, f, near):
    """Does this curve have a peak near f with half its main peak's power?"""
    ps = _in_sweep(t.get("peaks"))
    top = max([p["psd"] for p in ps] or [0.])
    return any(abs(p["freq"] - f) <= near and p["psd"] >= 0.5 * top
               for p in ps)


def _pulse_and_sweep(t, o, run_id):
    """The same axis and sensor in Pulse and in Sweep: (size, sentence) when
    Sweep is much stronger at its own main peak, else None."""
    sw, pu = (t, o) if mode_of(t) == "sweep" else (o, t)
    f = sw.get("main_peak")
    a, b = ((x.get("excitation") or {}).get("accel_per_hz") for x in (sw, pu))
    if not f or not a or not b:
        return None

    def at(x):
        return max([p for q, p in zip(_l(x.get("freqs")), _l(x.get("psd")))
                    if abs(q - f) <= 0.05 * f] or [0.])
    if at(pu) <= 0.:
        return None
    r = at(sw) / at(pu) * (b / a) ** 2      # the same shaking strength
    if r < STRONGER:
        return None
    return r, ("%s (%s): at its main peak, %.1f Hz, Sweep reads about %d times "
               "as much as Pulse (%s was made with %s). The axis probably "
               "sticks on the very small moves of a Pulse test: look for drag "
               "in the rails, bearings and belt path, and choose a shaper "
               "from the Sweep run." % (
                   t["axis"].upper(), t.get("chip"), f, round(r), _day(run_id),
                   "Pulse" if pu is o else "Sweep"))


def shaper_changes(shaper, before, run_id, corexy=True):
    """What moved on each axis since the last input shaper run, sensor by
    sensor; one tip per axis (the sensor that shows it most)."""
    # a Pulse test that barely moved an axis says nothing about its peak
    no = set(untrusted_axes(shaper, corexy)) | set(
        untrusted_axes(before, corexy))
    old = {(t.get("axis"), t.get("chip")): t
           for t in (before or {}).get("tests") or []}
    best = {}
    for t in (shaper or {}).get("tests") or []:
        o = old.get((t.get("axis"), t.get("chip")))
        if not o:
            continue

        def main(x):
            f = x.get("main_peak")
            if f:
                return float(f)
            ps = _in_sweep(x.get("peaks"))
            return float(max(ps, key=lambda p: p["psd"])["freq"]) if ps else None
        f1, f0 = main(t), main(o)
        if not f1 or not f0:
            continue
        if mode_of(t) != mode_of(o):    # 0.42.1: no cause can be read from
            tip = _pulse_and_sweep(t, o, run_id)            # the difference
            if tip and tip[0] > best.get(t["axis"], (0.,))[0]:
                best[t["axis"]] = tip
            continue
        if t.get("axis") in no:
            continue
        near = max(MOVED_HZ, MOVED_SHARE * f0)
        swapped = abs(f1 - f0) >= near and (
            _strong(t, f0, near) or _strong(o, f1, near))
        w1 = width(_l(t.get("freqs")), _l(t.get("psd")), f1)
        w0 = width(_l(o.get("freqs")), _l(o.get("psd")), f0)
        same = _made(t.get("excitation")) == _made(o.get("excitation"))
        text, size = [], 0.
        if swapped:
            continue        # two peaks of similar height changed places
        if abs(f1 - f0) >= near:
            size = abs(f1 - f0) / f0
            text.append("the main peak is at %.1f Hz; it was at %.1f Hz. %s"
                        % (f1, f0, "A lower frequency often means a belt "
                           "has lost tension, more weight on the toolhead, or "
                           "something that has worked loose" if f1 < f0 else
                           "A higher frequency often means tighter belts or "
                           "less weight on the toolhead"))
        if w1 and w0 and (w1 >= WIDER * w0 or w0 >= WIDER * w1):
            r = w1 / w0
            size = max(size, abs(r - 1.) / 5.)
            text.append("the main peak is %.1f times as wide as it was. %s" % (
                r, "That often means something has worked loose or no longer "
                "runs freely" if r > 1 else
                "A narrower peak usually means the axis is stiffer or runs "
                "more freely now"))
        if text and size > best.get(t["axis"], (0.,))[0]:
            head = "%s (%s), compared with %s: " % (
                t["axis"].upper(), t.get("chip"), _day(run_id))
            tail = "" if same else (" (The two tests were made with different "
                                    "settings, which can change a peak a little.)")
            best[t["axis"]] = (size, head + ". Also, ".join(text) + "." + tail)
    return [{"kind": "change", "where": "shaper", "axis": a, "text": best[a][1]}
            for a in sorted(best)]


def _with_rating(r):
    """A belt result with its rating: a result stored before 0.44.0 gets
    one from its stored curves (in memory), as everywhere else."""
    if isinstance(r.get("rating"), dict):
        return r
    try:
        from .analysis import belts as _belts
        rt = _belts.stored_rating(r)
    except Exception:
        rt = None
    return dict(r, rating=rt) if isinstance(rt, dict) else r


NOT_RATED = ("Runs disagree", "No usable signal", "No complete pair")


def belt_changes(belts, before, run_id):
    """Both belts' main peak against the last belt run. 0.44.1: the main
    pair by the same rule as the trend chart (analysis/belts.main_pair)."""
    from .analysis import belts as _belts
    for chip, r in sorted((belts or {}).items()):
        o = (before or {}).get(chip)
        if not isinstance(r, dict) or not isinstance(o, dict):
            continue
        if mode_of({"excitation": r.get("sweep")}) != mode_of(
                {"excitation": o.get("sweep")}):
            continue            # Pulse against Sweep: not like for like
        if any(x.get("verdict") in NOT_RATED or x.get("rated") is False
               or (x.get("rating") or {}).get("verdict") in NOT_RATED
               for x in (r, o)):
            continue
        a = _belts.main_pair(_with_rating(r))
        b = _belts.main_pair(_with_rating(o))
        if not a or not b or a["source"] != b["source"] \
                or a["hz"] is None or b["hz"] is None or not b["others"]:
            continue
        # 0.44.0 (I.md 3): compare like with like. The earlier run's pair
        # nearest this run's main pair in frequency; when the earlier run's
        # main pair is another one (two peaks of similar height swapped
        # rank), there is no tip.
        near = min(b["others"], key=lambda x: (abs(x - a["hz"]), x))
        if abs(near - b["hz"]) > 0.05:
            continue
        d = [(a[k] - b[k]) / b[k] for k in ("a_hz", "b_hz")
             if a.get(k) and b.get(k)]
        if len(d) < 2 or min(abs(x) for x in d) < MOVED_SHARE \
                or d[0] * d[1] < 0:
            continue
        hz = [a["a_hz"] - b["a_hz"], a["b_hz"] - b["b_hz"]]
        if min(abs(x) for x in hz) < MOVED_HZ:
            continue
        down = d[0] < 0
        return [{"kind": "change", "where": "belts", "axis": None, "text":
                 "Both belts' main peak is %s than on %s (belt A %.1f Hz, was "
                 "%.1f; belt B %.1f Hz, was %.1f; %s). %s." % (
                     "lower" if down else "higher", _day(run_id), a["a_hz"],
                     b["a_hz"], a["b_hz"], b["b_hz"], chip,
                     "Both belts losing tension does that, or more weight on "
                     "the toolhead" if down else
                     "Tighter belts do that, or less weight on the toolhead")}]
    return []


def make(run_dir, meta, results):
    """{"tips": [...]} for a run being analysed."""
    shaper, belts = results.get("shaper"), results.get("belts")
    has_shaper = bool((shaper or {}).get("tests"))
    prev = results.get("previous") or {}
    out, others = [], {}
    if not has_shaper and not belts:
        return {"tips": []}
    for key, have in (("shaper", has_shaper), ("belts", bool(belts))):
        if not have:
            got = newest(run_dir, key)
            if got:
                others[key] = got
    if has_shaper or belts:
        s = shaper if has_shaper else (
            others["shaper"][1].get("shaper") if "shaper" in others else None)
        b = belts or (others["belts"][1].get("belts")
                      if "belts" in others else None)
        when = "this run" if belts else (
            "tested on %s" % _day(others["belts"][0])
            if "belts" in others else "")
        tips = together(meta, s, b, when, not has_shaper)
        if not has_shaper and "shaper" in others:
            for t in tips:      # shown with the belts: say where X and Y are from
                t.update(where="belts", text="%s (Input shaper test of %s.)" % (
                    t["text"], _day(others["shaper"][0])))
        out += tips
        weak = weak_axis(shaper) if has_shaper and is_corexy(meta) else None
        for t in (shaper or {}).get("tests") or [] if weak else []:
            if t.get("axis") == weak[0]:    # said better by the tip above
                t["hints"] = [h for h in t.get("hints") or []
                              if not h.startswith(("Two peaks", "A ragged"))]
    if has_shaper and prev.get("shaper"):
        out += shaper_changes(shaper, prev["shaper"].get("data"),
                              prev["shaper"].get("run_id"), is_corexy(meta))
    if belts and prev.get("belts"):
        out += belt_changes(belts, prev["belts"].get("data"),
                            prev["belts"].get("run_id"))
    return {"tips": out}
