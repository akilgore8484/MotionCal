# MotionCal phase calibration / verification report (self-contained HTML)
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math

from ..report import CSS, chart, esc, fmt, table, _when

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
    out.append("<div class='card'>%s%d speeds %s-%s mm/s, accel %.0f mm/s². "
               "%d of %d points accepted. Electrical period %.3f mm. The "
               "numbers below are measured in this run, with each point tuned "
               "for its own speed, so they show the best case. Run "
               "MOTIONCAL_PHASE_VERIFY for an independent check.</div>" % (
                   ("Sensor: %s. " % esc(r["chip"])) if r.get("chip") else "",
                   len(r["speeds"]), fmt(r["speeds"][0], 1),
                   fmt(r["speeds"][-1], 1), r["accel"], acc, tot,
                   r["period_mm"]))
    out.append(_single_value(r.get("profile")))
    out.append("<h3>Motor harmonics before and after (RMS over speeds, µm)</h3>")
    out.append(table(["Direction", "Harmonic", "Before", "After", "Change"], rows))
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
        rows = [[DIRNAME[i["dir"]], "H%d" % i["h"], "%g-%g" % (i["from"], i["to"]),
                 "%.0f°" % i["turn_deg"], "×%.1f" % i["size_ratio"],
                 "%g" % i["suggest"]] for i in r["intervals"]]
        out.append("<h3>Where the correction changes fast between speeds</h3>"
                   "<p class='sub'>Interpolation between these speeds is a guess. "
                   "Adding the suggested speed to SPEEDS= measures it.</p>")
        out.append(table(["Direction", "Harmonic", "Speeds", "Turn", "Size",
                          "Suggested"], rows))
    rows = []
    for d in ("pos", "neg"):
        for p in r["points"][d]:
            cells = []
            for h in hs:
                x = p["harmonics"][str(h)]
                if "before_um" in x:
                    cells.append("%.2f→%.2f %s" % (x["before_um"], x["after_um"],
                                                   "" if x["status"] == "accepted"
                                                   else "(%s)" % x["status"]))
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
    out.append("<div class='card'><b>Motor harmonics: <span class='%s'>%s</span>"
               "</b> (area under the curve on a log speed axis). All vibration "
               "from 20 Hz up: <span class='%s'>%s</span>. %d speeds × %d "
               "repeats, OFF/ON interleaved in random order.%s%s</div>" % (
                   _cls(h["total"]), _pct(h["total"]), _cls(b["total"]),
                   _pct(b["total"]), len(r["speeds"]), r["repeats"],
                   (" Weakest speed: %g mm/s (%s)." % (
                       h["worst"]["speed"], _pct(h["worst"]["change"])))
                   if h.get("worst") else "", sensor))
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
