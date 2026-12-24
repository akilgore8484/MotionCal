# MotionCal phase calibration / verification report (self-contained HTML)
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math

from ..report import CSS, chart, esc, fmt, table, _when
from .calibrate import KEPT, outcome

HCOLOR = {1: "--s1", 2: "--s2", 4: "--s3", 8: "--s4"}
DIRNAME = {"pos": "forward (+)", "neg": "reverse (-)"}


def _pct(x):
    return "-" if x is None else "%+.0f %%" % (100. * x)


def _cls(x):
    if x is None:
        return ""
    return "ok" if x < -0.1 else ("bad" if x > 0.1 else "warn")


def _ci(ci):
    if not ci or ci[0] is None:
        return "-"
    return "%+.0f..%+.0f %%" % (100 * ci[0], 100 * ci[1])


# -- calibration ---------------------------------------------------------------
def _cal_motor(name, r):
    out = ["<h2>%s</h2>" % esc(name)]
    hs = r["harmonics"]
    rows = []
    for d in ("pos", "neg"):
        exp = r["expected"].get(d, {})
        for h in hs:
            e = exp.get(str(h))
            if e:
                rows.append([DIRNAME[d], "H%d" % h, fmt(e["before_um"]),
                             fmt(e["after_um"]),
                             "<span class='%s'>%s</span>" % (
                                 _cls(e["change"]), _pct(e["change"]))])
    acc = sum(1 for d in ("pos", "neg") for p in r["points"][d]
              for x in p["harmonics"].values() if x["status"] == "accepted")
    tot = sum(len(p["harmonics"]) for d in ("pos", "neg") for p in r["points"][d])
    filled = r.get("kept_neighbours") or []
    out.append("<div class='card'>%s%d speeds %s-%s mm/s, accel %.0f mm/s². "
               "%d of %d points accepted%s. Electrical period %.3f mm. The "
               "numbers below are measured in this run, with each point tuned "
               "for its own speed, so they show the best case. Run "
               "MOTIONCAL_PHASE_VERIFY for an independent check.</div>" % (
                   ("Sensor: %s. " % esc(r["chip"])) if r.get("chip") else "",
                   len(r["speeds"]), fmt(r["speeds"][0], 1),
                   fmt(r["speeds"][-1], 1), r["accel"], acc, tot,
                   "; at %d more the value filled in from the neighbouring "
                   "speeds was kept" % len(filled) if filled else "",
                   r["period_mm"]))
    out.append(_remeasured(r))
    out.append(_by_scatter(r))
    out.append(_kept_neighbours(r))
    out.append(_single_value(r.get("profile")))
    out.append("<h3>Motor harmonics before and after (RMS over speeds, µm)</h3>")
    out.append(table(["Direction", "Harmonic", "Before", "After", "Change"], rows))
    if filled:
        out.append("<p class='sub'>At the points where the value filled in "
                   "from the neighbouring speeds was kept, \"after\" is what "
                   "that value leaves, worked out from the point's own "
                   "readings (here and in the charts below).</p>")
    for d in ("pos", "neg"):
        series = []
        for h in hs:
            pts = [(p["speed"], p["harmonics"][str(h)]) for p in r["points"][d]
                   if "before_um" in p["harmonics"][str(h)]]
            if not pts:
                continue
            series.append({"name": "H%d before" % h, "color": HCOLOR.get(h, "--s5"),
                           "dash": True, "x": [v for v, _ in pts],
                           "y": [x["before_um"] for _, x in pts]})
            series.append({"name": "H%d after" % h, "color": HCOLOR.get(h, "--s5"),
                           "x": [v for v, _ in pts],
                           "y": [x["after_um"] for _, x in pts],
                           "tips": ["H%d %g mm/s: %.3f µm (%s)" % (
                               h, v, x["after_um"], x["status"])
                               for v, x in pts]})
        out.append("<h3>Vibration per harmonic, %s</h3>" % DIRNAME[d])
        out.append(chart(series, xlabel="motor speed (mm/s)",
                         ylabel="toolhead displacement (µm)", logy=True))
    # stored correction, new vs previous
    prof, prev = r.get("profile"), r.get("previous")
    if prof:
        series = []
        for h in prof["harmonics"]:
            for d, dash in (("pos", False), ("neg", True)):
                pts = prof["series"][d].get(str(h), [])
                if pts:
                    series.append({"name": "H%d %s" % (h, d), "color":
                                   HCOLOR.get(h, "--s5"), "dash": dash,
                                   "x": [p[0] for p in pts],
                                   "y": [1000. * math.hypot(p[1], p[2])
                                         for p in pts]})
        out.append("<h3>Stored correction (mrad of electrical angle; dashed: "
                   "reverse)</h3>")
        out.append(chart(series, xlabel="motor speed (mm/s)",
                         ylabel="correction (mrad)"))
        if prev:
            series = []
            for h in sorted(set(prof["harmonics"]) | set(prev["harmonics"])):
                for lab, pr, dash in (("new", prof, False), ("previous", prev, True)):
                    pts = pr["series"]["pos"].get(str(h), [])
                    if pts:
                        series.append({"name": "H%d %s" % (h, lab), "color":
                                       HCOLOR.get(h, "--s5"), "dash": dash,
                                       "x": [p[0] for p in pts],
                                       "y": [1000. * math.hypot(p[1], p[2])
                                             for p in pts]})
            out.append("<h3>New vs previous correction, forward (dashed: "
                       "previous)</h3>")
            out.append(chart(series, xlabel="motor speed (mm/s)",
                             ylabel="correction (mrad)"))
    if r.get("intervals"):
        new = any("expected_um" in i for i in r["intervals"])
        rows = [[DIRNAME[i["dir"]], "H%d" % i["h"], "%g-%g" % (i["from"], i["to"]),
                 "%.0f°" % i["turn_deg"], "×%.1f" % i["size_ratio"]] +
                ([fmt(i.get("expected_um"), 2)] if new else []) +
                ["%g" % i["suggest"]] for i in r["intervals"]]
        out.append("<h3>Where the correction changes fast between speeds</h3>"
                   "<p class='sub'>Interpolation between these speeds is a guess. "
                   "Adding the suggested speed to SPEEDS= measures it.%s</p>" % (
                       " Could leave: what the table may leave halfway "
                       "between the two speeds if the correction wanted "
                       "there is nearer to one end than to the middle "
                       "(half the change, times the printer's response); "
                       "an interval is listed from 1 µm (MotionCal's own "
                       "limit), or when the correction turns or changes "
                       "size too much." if new else ""))
        out.append(table(["Direction", "Harmonic", "Speeds", "Turn", "Size"] +
                         (["Could leave µm"] if new else []) + ["Suggested"],
                         rows))
    rows = []
    for d in ("pos", "neg"):
        for p in r["points"][d]:
            cells = []
            for h in hs:
                x = p["harmonics"][str(h)]
                if "before_um" in x:
                    why = _tried(x)
                    cells.append("%.2f→%.2f %s%s" % (
                        x["before_um"], x["after_um"],
                        "" if x["status"] == "accepted"
                        else "(measured, but the value filled in from the "
                        "neighbouring speeds was kept%s)" % (
                            "; its own left %.2f" % x["own_after_um"]
                            if x.get("own_after_um") is not None else "")
                        if x["status"] == KEPT
                        else "(%s%s)" % (x["status"], ": " + why if why else ""),
                        " (measured twice)" if x.get("remeasured")
                        else " (second set of passes could not be read)"
                        if x.get("second_unread") else ""))
                else:
                    cells.append("(%s)" % x["status"])
            rows.append([fmt(p["speed"], 1), "+" if d == "pos" else "-",
                         str(p["passes"])] + [esc(c) for c in cells])
    out.append("<details><summary>Every point</summary>%s</details>" % table(
        ["mm/s", "Dir", "Passes"] + ["H%d µm" % h for h in hs], rows))
    if r.get("speed_note"):
        out.append("<p class='sub'>%s.</p>" % esc(r["speed_note"]))
    if r.get("skipped"):
        out.append("<p class='sub'>Skipped speeds: %s</p>" % esc(", ".join(
            "%g (%s)" % (v, why) for v, why in r["skipped"])))
    return "".join(out)


def _tried(x):
    """What the best pass with a correction read and what it had to reach,
    for a point that was tried and not kept ("" for anything else and for
    results from before 0.41.0)."""
    if (x.get("status") != "no improvement" or x.get("tried_um") is None
            or x.get("need_um") is None):
        return ""
    return "%.2f µm with the correction, needed %.2f or less" % (
        x["tried_um"], x["need_um"])


def _result(x):
    """What became of a point, in the lists below."""
    if x["status"] == "accepted":
        return "corrected"
    if x["status"] == KEPT:
        return "passed, but the neighbours' filled-in value was kept"
    return "left uncorrected (%s)" % esc(x["status"])


def _kept_neighbours(r):
    """Points that were measured and passed but are not in the table, because
    the value filled in from both neighbours was kept (0.41.0). Nothing for
    a result without them."""
    pts = r.get("kept_neighbours") or []
    if not pts:
        return ""
    rows = [[fmt(x["speed"], 1), DIRNAME[x["dir"]], "H%d" % x["h"]] +
            [fmt(x[k], 2) if x.get(k) is not None else "-"
             for k in ("before_um", "own_after_um", "after_um")] for x in pts]
    return ("<h3>Points where the filled-in value was kept</h3><p class='sub'>"
            "These points were measured, but the value filled in from the "
            "neighbouring speeds was kept. They are points that MotionCal up "
            "to 0.40.3 would have thrown out, usually because their test "
            "passes disagreed, or points whose own correction stopped at "
            "MotionCal's limit and leaves more than the filled-in value, "
            "and they lie between two speeds with a good point of "
            "that harmonic. There the table can fill in a value from both "
            "sides, and on recorded calibrations that value left less "
            "vibration than such a point's first answer (before fine "
            "tuning) in 28 of 35 cases, mostly by a little. So a point of the first kind is used only below the slowest "
            "or above the fastest good point, where there is nothing to fill "
            "in from. Own correction: measured. Filled-in value: worked out "
            "from the point's own readings, not measured. At a speed where "
            "the frame resonates it can leave clearly more than the point's "
            "own correction did.</p>"
            + table(["mm/s", "Direction", "Harmonic", "Uncorrected µm",
                     "Own correction left µm", "Filled-in value leaves µm"],
                    rows))


def _by_scatter(r):
    """Points that only the scatter rule let through (0.41.0). Nothing for
    a result without them."""
    pts = r.get("by_scatter") or []
    if not pts:
        return ""
    rows = []
    for x in pts:
        tried = x.get("tried_um")
        rows.append([fmt(x["speed"], 1), DIRNAME[x["dir"]], "H%d" % x["h"],
                     fmt(x.get("before_um"), 2),
                     fmt(tried, 2) if tried is not None else "-",
                     fmt(x.get("need_um"), 2)
                     if x.get("need_um") is not None else "-",
                     _result(x)])
    kept, left = outcome(pts)
    return ("<h3>Points let in by the scatter rule</h3><p class='sub'>At "
            "these points the four test passes disagreed by more than the "
            "two fixed limits allow (0.30 of the probes' effect and a tenth "
            "of the harmonic), but by no more than 2.5 times the scatter "
            "expected of single passes there, so the point was not thrown "
            "out for it. Such a point is less sure than the others, and its "
            "correction is kept only if a measured pass with it leaves at "
            "most half of the harmonic; every other point needs 80 %% or "
            "less, or a reading down at the noise. Both figures are "
            "MotionCal's own choice. Kept: %d of %d%s. Best "
            "pass: the smallest reading taken with a correction applied."
            "</p>" % (kept, len(pts), "; at %d the correction passed, but "
                      "the value filled in from the neighbouring speeds was "
                      "kept" % left if left else "")
            + table(["mm/s", "Direction", "Harmonic", "Uncorrected µm",
                     "Best pass µm", "Needed µm or less", "Result"], rows))


def _remeasured(r):
    """Points measured twice (0.41.0). Nothing for a result without them."""
    pts = r.get("remeasured") or []
    if not pts:
        return ""
    rows = []
    for x in pts:
        rows.append([fmt(x["speed"], 1), DIRNAME[x["dir"]], "H%d" % x["h"],
                     fmt(x.get("before_um"), 2),
                     fmt(x.get("first_residual"), 2),
                     fmt(x.get("residual"), 2),
                     _result(x)])
    return ("<h3>Points measured twice</h3><p class='sub'>At these points the "
            "first four test passes disagreed with each other on a harmonic "
            "of 0.5 µm or more (MotionCal's own limit), so the baseline and "
            "the three probes were run once more and the point was judged on "
            "all eight passes together (%d extra passes in this run). "
            "Disagreement: how far the passes are from one straight-line "
            "answer, as a share of the probes' effect and brought to the "
            "scale of four passes; 0.30 is the limit, unless the miss is "
            "under a tenth of the harmonic itself, or within 2.5 times the "
            "scatter expected of single passes (a point that passes by "
            "that last rule alone is kept only if a measured pass halves "
            "the harmonic).</p>" % (
                r.get("extra_passes") or 0) + table(
                ["mm/s", "Direction", "Harmonic", "Uncorrected µm",
                 "Disagreement, first four", "Disagreement, all eight",
                 "Result"], rows))


def _single_value(prof):
    """Which harmonics the table holds as one value per direction, and why."""
    sv = ((prof or {}).get("meta") or {}).get("single_value") or {}
    rows = []
    for d in ("pos", "neg"):
        for h, x in sorted(sv.get(d, {}).items(), key=lambda kv: int(kv[0])):
            rows.append([DIRNAME[d], "H%s" % h, "%.1f mrad at %.0f°" % (
                x["mrad"], x["deg"]), str(x["points"]),
                fmt(x["uncorrected_um"], 2), fmt(x["predicted_um"], 2)])
    if not rows:
        return ""
    return ("<h3>Harmonics stored as one value</h3><p class='sub'>The 1st "
            "harmonic comes from a steady offset between the motor's two coil "
            "currents, so its correction does not depend on speed, and it is "
            "small enough that each speed's own reading of it is rough. The "
            "table therefore holds the middle of all accepted readings (the "
            "geometric median) at every speed, also below the slowest speed "
            "where it could be measured. Predicted: what the readings of this "
            "run say is left with that one value.</p>" + table(
                ["Direction", "Harmonic", "Stored", "Readings used",
                 "Uncorrected µm", "Predicted µm"], rows))


# -- verification ----------------------------------------------------------------
def _floor_note(speeds):
    n = sum(1 for s in speeds if s.get("floor"))
    return n


def _ver_motor(name, r):
    out = ["<h2>%s</h2>" % esc(name)]
    h, b = r["harm"], r["broad"]
    sensor = ""
    if r.get("chip"):
        made = r.get("calibrated_with")
        sensor = " Sensor: %s%s." % (esc(r["chip"]), (
            "" if not made or made == r["chip"] else
            "; the table was calibrated with %s, so part of any difference "
            "from the calibration's own figures is the sensor" % esc(made)))
    ci = h.get("total_ci")
    rng = ("; 95 %% interval %s, from the scatter between the %d repeats"
           % (_ci(ci), h.get("total_repeats") or r["repeats"])) if ci else ""
    out.append("<div class='card'><b>Motor harmonics: <span class='%s'>%s</span>"
               "</b> (area under the curve on a log speed axis%s). All vibration "
               "from 20 Hz up: <span class='%s'>%s</span>. %d speeds × %d "
               "repeats, OFF/ON interleaved in random order.%s%s</div>" % (
                   _cls(h["total"]), _pct(h["total"]), rng, _cls(b["total"]),
                   _pct(b["total"]), len(r["speeds"]), r["repeats"],
                   (" Weakest speed: %g mm/s (%s)." % (
                       h["worst"]["speed"], _pct(h["worst"]["change"])))
                   if h.get("worst") else "", sensor))
    out.append(_findings(r))
    sp = h["speeds"]
    out.append("<h3>Motor harmonics (RSS), correction off vs on</h3>")
    out.append(chart([
        {"name": "off", "color": "--s2", "dash": True,
         "x": [s["speed"] for s in sp], "y": [s["off"] for s in sp]},
        {"name": "on", "color": "--s1", "x": [s["speed"] for s in sp],
         "y": [s["on"] for s in sp],
         "tips": ["%g mm/s: %.3f µm (off %.3f), %s" % (
             s["speed"], s["on"], s["off"], _pct(s["change"])) for s in sp]}],
        xlabel="motor speed (mm/s)", ylabel="displacement (µm)", logy=True))
    series = []
    for hh, res in sorted(r["per_h"].items(), key=lambda x: int(x[0])):
        s2 = res["speeds"]
        c = HCOLOR.get(int(hh), "--s5")
        series.append({"name": "H%s off" % hh, "color": c, "dash": True,
                       "x": [s["speed"] for s in s2], "y": [s["off"] for s in s2]})
        series.append({"name": "H%s on" % hh, "color": c,
                       "x": [s["speed"] for s in s2], "y": [s["on"] for s in s2]})
    out.append("<h3>Per harmonic</h3>")
    out.append(chart(series, xlabel="motor speed (mm/s)",
                     ylabel="displacement (µm)", logy=True))
    bs = b["speeds"]
    out.append("<h3>All vibration from 20 Hz up</h3>")
    out.append(chart([
        {"name": "off", "color": "--s2", "dash": True,
         "x": [s["speed"] for s in bs], "y": [s["off"] for s in bs]},
        {"name": "on", "color": "--s1", "x": [s["speed"] for s in bs],
         "y": [s["on"] for s in bs]}],
        xlabel="motor speed (mm/s)", ylabel="RMS displacement (µm)"))
    rows = []
    bmap = {s["speed"]: s for s in bs}
    for s in sp:
        bb = bmap.get(s["speed"], {})
        change = ("<span class='sub'>at the noise floor</span>"
                  if s.get("floor") else "<span class='%s'>%s</span>" % (
                      _cls(s["change"]), _pct(s["change"])))
        rows.append([fmt(s["speed"], 1), fmt(s["off"], 3), fmt(s["on"], 3),
                     fmt(s["noise"], 3) if s.get("noise") is not None else "-",
                     change, "-" if s.get("floor") else _ci(s["ci"]),
                     _pct(bb.get("change"))])
    out.append(table(["mm/s", "Off µm", "On µm", "Noise µm", "Change",
                      "95 % CI", "All vibration"], rows))
    if _floor_note(sp):
        out.append("<p class='sub'>At the noise floor: with the correction "
                   "off and on the motor harmonics are both within twice the "
                   "measurement's own noise at that speed, so the difference "
                   "between them says nothing about the correction.</p>")
    # per harmonic, where a harmonic is clearly worse with the correction on
    bad = []
    for hh, res in sorted(r["per_h"].items(), key=lambda x: int(x[0])):
        for s in res["speeds"]:
            if s.get("floor") or s.get("change") is None:
                continue
            if s["change"] > 0.25 and s["on"] - s["off"] > 2. * s.get(
                    "noise", 0.):
                bad.append(["H%s" % hh, fmt(s["speed"], 1), fmt(s["off"], 2),
                            fmt(s["on"], 2), _pct(s["change"])])
    if bad:
        out.append("<h3>Where a harmonic is worse with the correction on</h3>"
                   "<p class='sub'>Clear of the noise. A recalibration usually "
                   "settles these.</p>" + table(
                       ["Harmonic", "mm/s", "Off µm", "On µm", "Change"], bad))
    return "".join(out)


def _findings(r):
    """A harmonic made worse, or not reduced, per direction (0.41.0).
    Nothing for a result without the field."""
    fs = r.get("findings") or []
    if not fs:
        return ""
    worse = [f for f in fs if f["kind"] == "worse"]
    rest = [f for f in fs if f["kind"] != "worse"]
    out = []
    if worse:
        out.append("<h3>A harmonic is larger with the correction on</h3>"
                   "<ul>%s</ul><p class='warn'>%s</p>" % (
                       "".join("<li class='bad'>%s</li>" % esc(f["text"])
                               for f in worse), esc(r.get("advice") or "")))
    if rest:
        out.append("<h3>Not reduced</h3><ul>%s</ul>" % "".join(
            "<li>%s</li>" % esc(f["text"]) for f in rest))
    out.append("<p class='sub'>Each harmonic is looked at on its own in each "
               "direction, over all speeds together. Larger: above zero by "
               "more than twice the scatter between the repeats (MotionCal's "
               "own limit); the range given with it is the change with "
               "that much scatter allowed either way. With three repeats "
               "this rule names a harmonic that did not change at all about "
               "once in eleven, which is why the advice starts with "
               "verifying again. Not reduced: the table corrects it, and "
               "less than a tenth went away; its range is the 95 % interval "
               "from the repeats, which is wide with three repeats.</p>")
    return "".join(out)


def render(meta, kind, results):
    title = "MotionCal phase %s %s" % (kind, meta.get("run_id", ""))
    body = ["<h1>%s</h1><div class='sub'>%s · MotionCal %s</div>" % (
        esc(title), _when(meta.get("created")), esc(meta.get("version")))]
    for w in meta.get("warnings", []):
        body.append("<p class='warn'>%s</p>" % esc(w))
    for e in meta.get("errors", []):
        body.append("<p class='bad'>Stopped: %s</p>" % esc(e))
    for name, r in results.items():
        body.append(_cal_motor(name, r) if kind == "calibration"
                    else _ver_motor(name, r))
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>%s</title><style>%s</style></head><body><main class='ml'>%s"
            "</main></body></html>" % (esc(title), CSS, "".join(body)))
