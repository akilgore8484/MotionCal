"""Tips from more than one test (0.42.0): what the input shaper and the belt
test say together, and what changed since the last run; and one plain text
with a run's figures that a user can paste into an AI chat.

One graph alone rarely has one cause. A wide X peak can come from the belts,
the rail or the toolhead; a belt test that matches takes the belts out of it.
Everything here is worked out from stored results; nothing changes a result
or a recommendation, and nothing is sent anywhere. The causes named are the
rules of thumb of analysis/hints.py (from the Voron community's experience as
collected by Reth), worded as what "often" is behind something. The limits
are MotionCal's own choice.

results["tips"]: [{"kind": "together" | "change", "where": "shaper" |
"belts", "axis": "x" | "y" | None, "text": one or two sentences}]
results["ai_text"]: the text."""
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
WEAK = 8.               # one axis answers with 1/8 of the other's power or less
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
def newest(run_dir, test, load=True):
    """The newest run before this one with `test` ("shaper", "belts",
    "vibrations", "phase_verification"): (run id, its results) or None.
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
            with open(os.path.join(d, "phase.json" if test.startswith("phase")
                                   else "results.json")) as f:
                r = json.load(f)
            got = r if test.startswith("phase") else r.get(test)
            if test == "shaper":
                got = (got or {}).get("tests")
            if got:
                return n, r
        except Exception:
            continue
    return None


# -- the belts in one word ------------------------------------------------------------
def belt_state(belts):
    """{"state": "match" | "differ" | "unclear", "apart": Hz, "lower": "A" /
    "B" / None, "verdict"} over every sensor of a belt result, or None."""
    rs = [r for r in (belts or {}).values() if r and r.get("pairs")]
    if not rs:
        return None
    if any(r.get("verdict") == "Runs disagree" for r in rs):
        return {"state": "unclear", "apart": 0., "lower": None,
                "verdict": "Runs disagree"}
    worst, lower, fine = 0., None, True
    for r in rs:
        fine = fine and r.get("verdict") in ("Excellent", "Good")
        for p in r["pairs"]:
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
        return (" The belts are up to %.1f Hz apart (%s; belt %s is the lower "
                "one): even them out first, then run this test again."
                % (b["apart"], when, b["lower"]))
    return ""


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
    if weak:
        out.append((weak[0], "%s answers the test much more weakly than %s: "
                    "allowing for the damping, about 1/%d of the power. Its "
                    "peaks are small in themselves, so the shape of its curve "
                    "says less, and it has less ringing for a shaper to "
                    "remove." % (weak[0].upper(),
                                 "Y" if weak[0] == "x" else "X", weak[1])))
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


def shaper_changes(shaper, before, run_id):
    """What moved on each axis since the last input shaper run, sensor by
    sensor; one tip per axis (the sensor that shows it most)."""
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


def belt_changes(belts, before, run_id):
    """Both belts' main peak against the last belt run."""
    for chip, r in sorted((belts or {}).items()):
        o = (before or {}).get(chip)
        if not r or not o or not r.get("pairs") or not o.get("pairs"):
            continue
        top = lambda x: max(x["pairs"], key=lambda p: p.get("a_psd") or 0.)
        a, b = top(r), top(o)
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
    """{"tips": [...], "ai_text": text} for a run being analysed."""
    me = str(meta.get("run_id") or os.path.basename(run_dir.rstrip("/")))
    shaper, belts = results.get("shaper"), results.get("belts")
    has_shaper = bool((shaper or {}).get("tests"))
    prev = results.get("previous") or {}
    out, others = [], {}
    if not has_shaper and not belts and not results.get("vibrations"):
        return {"tips": [], "ai_text": None}
    for key, have in (("shaper", has_shaper), ("belts", bool(belts)),
                      ("vibrations", bool(results.get("vibrations"))),
                      ("phase_verification", False)):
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
                              prev["shaper"].get("run_id"))
    if belts and prev.get("belts"):
        out += belt_changes(belts, prev["belts"].get("data"),
                            prev["belts"].get("run_id"))
    try:
        text = ai_text(me, meta, results, others, out)
    except Exception:
        text = None         # the text is a convenience: never lose a run for it
    return {"tips": out, "ai_text": text}


# -- one text for an AI chat ------------------------------------------------------------------
ASK = ("I ran motion calibration tests on my 3D printer with MotionCal, a "
       "Klipper plugin. Below are the measured figures. Please tell me in "
       "plain words what stands out, what the likely causes are and how sure "
       "you are, what I should check on the printer first, and whether the "
       "recommended input shapers make sense for how I print. Do not invent "
       "figures that are not here.")


def _curve(freqs, psd, lo=5., hi=140., step=3.):
    """The curve as "Hz:percent of its highest point", every few Hz."""
    top = max([float(p) for f, p in zip(freqs, psd) if lo <= f <= hi] or [0.])
    if top <= 0:
        return None
    out, edge = [], lo
    while edge < hi:
        v = [float(p) for f, p in zip(freqs, psd) if edge <= f < edge + step]
        if v:
            out.append("%d:%d" % (round(edge + step / 2.),
                                  round(100. * max(v) / top)))
        edge += step
    return " ".join(out)


def _shaper_text(s):
    from . import shaper_pick
    out = []
    for t in (s or {}).get("tests") or []:
        if not t.get("peaks"):
            continue
        out.append("%s axis, sensor %s: damping ratio %s; peaks %s" % (
            t["axis"].upper(), t.get("chip"),
            "%.3f" % t["damping"] if t.get("damping") else "not measured",
            ", ".join("%.1f Hz (%d %%)" % (p["freq"], round(100. * p["psd"] / max(
                q["psd"] for q in t["peaks"]))) for p in _in_sweep(t["peaks"]))))
        out.append("  strongest response %.3g; curve (Hz:%% of the highest "
                   "point) %s" % (max(t["psd"]) if len(_l(t.get("psd"))) else 0.,
                                  _curve(_l(t.get("freqs")), _l(t.get("psd")))))
        r = shaper_pick.recommended_row(t)
        if r:
            out.append("  MotionCal recommends %s %.1f Hz: %s, smoothing %.3f "
                       "mm, suggested max_accel %d" % (
                           r["shaper"].upper(), r["freq"],
                           shaper_pick.figure_words(t, r), r["smoothing"],
                           r["max_accel"]))
        c = t.get("current")
        if c and c.get("shaper"):
            out.append("  set in the printer during the test: %s %.1f Hz%s" % (
                c["shaper"].upper(), c["freq"],
                ", " + shaper_pick.figure_words(t, c)
                if c.get("vibrations_pct") is not None else ""))
    for a, b in sorted(((s or {}).get("both") or {}).items()):
        r = shaper_pick.recommended_row(b)
        if r:
            out.append("%s axis, all sensors together: %s %.1f Hz, smoothing "
                       "%.3f mm, suggested max_accel %d" % (
                           a.upper(), r["shaper"].upper(), r["freq"],
                           r["smoothing"], r["max_accel"]))
    return out


def _belts_text(bs):
    out = []
    for chip, r in sorted((bs or {}).items()):
        if not r:
            continue
        sim = r.get("similarity")
        out.append("sensor %s: rating %s%s; peak pairs (belt A / belt B) %s%s" % (
            chip, r.get("verdict"),
            ", similarity %.0f %%" % (100. * sim) if sim is not None else "",
            ", ".join("%.1f / %.1f Hz" % (p["a_hz"], p["b_hz"])
                      for p in r.get("pairs") or []) or "none",
            "; peaks on one belt only" if (r.get("unpaired_a")
                                           or r.get("unpaired_b")) else ""))
    return out


def _vib_text(vs):
    from .analysis import vibrations
    out = []
    for chip, by in sorted((vs or {}).items()):
        for arm, r in sorted((by or {}).items()):
            if not isinstance(r, dict) or not r.get("speeds"):
                continue
            q = ", ".join("%g-%g" % (x["from"], x["to"])
                          for x in r.get("speed_ranges") or []) \
                or vibrations.counted_text(r) or "none"
            av = ", ".join("%g" % x["speed"] for x in r.get("avoid") or []) \
                or "none"
            out.append("sensor %s%s (mm/s): quiet %s; to avoid %s; tested "
                       "%g-%g" % (
                           chip, ", phase correction %s" % arm
                           if arm in ("on", "off") else "", q, av,
                           min(r["speeds"]), max(r["speeds"])))
    return out


def _phase_text(ph):
    out = []
    for m, r in sorted(((ph or {}).get("results") or {}).items()):
        h = (r.get("harm") or {}).get("total")
        if h is not None:
            out.append("%s: vibration from the motor's own pattern %+.0f %% with "
                       "phase correction on" % (m, 100. * h))
    return out


def ai_text(run_id, meta, results, others, tips):
    """The text behind "Copy for AI": figures only, no file paths, names of
    computers or addresses."""
    d = meta.get("discovery") or {}
    lim, ax = d.get("limits") or {}, d.get("axes") or {}
    head = ["Printer: %s kinematics, travel X %s x Y %s mm, max_velocity %s, "
            "max_accel %s, square_corner_velocity %s" % (
                (d.get("kinematics") or "unknown",) + tuple(
                    "%g" % ax[a]["max"] if (ax.get(a) or {}).get("max")
                    is not None else "?" for a in "xy") + tuple(
                        "%g" % lim[k] if lim.get(k) is not None else "?"
                        for k in ("max_velocity", "max_accel",
                                  "square_corner_velocity"))),
            "Firmware version: %s%s" % (
                meta.get("software_version") or "unknown", " (Kalico)" if any(
                    str(t.get("fitted_by") or "").startswith("kalico")
                    for t in (results.get("shaper") or {}).get("tests") or [])
                else "")]
    for s in ("stepper_x", "stepper_y"):
        q = ((d.get("steppers") or {}).get(s) or {}).get("driver") or {}
        if q.get("type"):
            head.append("%s: %s at %s A" % (s, q["type"], q.get("run_current")))
    parts = [ASK, "\n".join(head)]
    for key, title, fn in (("shaper", "Input shaper test", _shaper_text),
                           ("belts", "Belt comparison", _belts_text),
                           ("vibrations", "Vibrations by speed", _vib_text)):
        r, rid = results.get(key), run_id
        lines = fn(r) if r else []
        if not lines and key in others:
            rid = others[key][0]
            lines = fn(others[key][1].get(key))
        if lines:
            parts.append("%s (%s):\n%s" % (title, _day(rid), "\n".join(lines)))
    if "phase_verification" in others:
        rid, r = others["phase_verification"]
        lines = _phase_text(r)
        if lines:
            parts.append("Phase correction check (%s):\n%s" % (
                _day(rid), "\n".join(lines)))
    notes = [t["text"] for t in tips]
    for t in (results.get("shaper") or {}).get("tests") or []:
        notes += ["%s axis, %s: %s." % (t["axis"].upper(), t.get("chip"), h)
                  for h in t.get("hints") or []]
    for chip, r in sorted((results.get("belts") or {}).items()):
        notes += ["Belts, %s: %s." % (chip, h) for h in (r or {}).get("hints") or []]
    if notes:
        parts.append("MotionCal's own notes (rules of thumb):\n" + "\n".join(
            "- " + n for n in notes))
    parts.append("How to read the figures: \"vibrations\" is the share of the "
                 "vibration that is left with that shaper by the firmware's "
                 "own estimate (on some Kalico versions a score instead); "
                 "\"smoothing\" is how much corners are rounded at 5000 mm/s²; "
                 "\"suggested max_accel\" is where that rounding becomes "
                 "noticeable, not a hard limit.")
    return "\n\n".join(parts)
