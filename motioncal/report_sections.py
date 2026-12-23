"""Report sections for the Wobblescope-standard tests, with before/after.

"Before" is the newest earlier run that has the same test (results
["previous"]), or a second arm of the same run (vibrations with phase
correction off and on).
"""


from .report import chart, esc, fmt, table
from . import shaper_pick


def _pct(x, nd=0):
    return "-" if x is None else ("%+." + str(nd) + "f %%") % (100. * x)


# -- heatmap (sequential, one hue light -> dark) -------------------------------
def _mix(t):
    """Light -> dark blue (s1) by t in 0..1, as an rgb string."""
    lo, hi = (231, 240, 252), (16, 72, 140)
    c = [int(round(a + (b - a) * t)) for a, b in zip(lo, hi)]
    return "rgb(%d,%d,%d)" % tuple(c)


def heatmap(xs, ys, z, *, xlabel, ylabel, unit, width=760, height=320,
            kinds=None):
    """z[y][x]. kinds[y] 'computed' rows get a hatched look in the tooltip."""
    L, R, T, B = 64, 96, 12, 42
    W, H = width - L - R, height - T - B
    flat = [v for row in z for v in row if v is not None]
    if not flat:
        return "<p class='sub'>No data to plot.</p>"
    lo, hi = min(flat), max(flat)
    span = (hi - lo) or 1.
    nx, ny = len(xs), len(ys)
    cw, ch = W / nx, H / ny
    out = ["<svg viewBox='0 0 %d %d' width='100%%' role='img' style='max-width:"
           "%dpx'>" % (width, height, width)]
    for j, row in enumerate(z):
        for i, v in enumerate(row):
            if v is None:
                continue
            t = (v - lo) / span
            tip = "%s %g, %s %g: %.3g %s%s" % (
                xlabel, xs[i], ylabel, ys[j], v, unit,
                " (computed)" if kinds and kinds[j] == "computed" else "")
            out.append("<rect x='%.1f' y='%.1f' width='%.1f' height='%.1f' "
                       "fill='%s'><title>%s</title></rect>" % (
                           L + i * cw, T + (ny - 1 - j) * ch, cw + .5, ch + .5,
                           _mix(t), esc(tip)))
    for i in range(0, nx, max(1, nx // 8)):
        out.append("<text x='%.1f' y='%d' text-anchor='middle'>%g</text>"
                   % (L + (i + .5) * cw, T + H + 16, xs[i]))
    for j in range(0, ny, max(1, ny // 8)):
        out.append("<text x='%d' y='%.1f' text-anchor='end' dy='4'>%g</text>"
                   % (L - 6, T + (ny - 1 - j + .5) * ch, ys[j]))
    out.append("<text class='lbl' x='%.1f' y='%d' text-anchor='middle'>%s</text>"
               % (L + W / 2, height - 6, esc(xlabel)))
    out.append("<text class='lbl' transform='translate(14 %.1f) rotate(-90)' "
               "text-anchor='middle'>%s</text>" % (T + H / 2, esc(ylabel)))
    # colour key
    kx = L + W + 18
    for k in range(20):
        out.append("<rect x='%d' y='%.1f' width='12' height='%.1f' fill='%s'/>"
                   % (kx, T + H - (k + 1) * H / 20, H / 20 + .5, _mix(k / 19.)))
    out.append("<text x='%d' y='%d' dy='4'>%.2g</text>" % (kx + 16, T + 4, hi))
    out.append("<text x='%d' y='%d' dy='4'>%.2g</text>" % (kx + 16, T + H, lo))
    out.append("<text x='%d' y='%.1f' dy='4'>%s</text>" % (kx + 16, T + H / 2,
                                                          esc(unit)))
    out.append("</svg>")
    return "<div class='wrap'>%s</div>" % "".join(out)


# -- capture health ---------------------------------------------------------------
def health_notes(h):
    if not h:
        return ""
    if not h.get("notes"):
        return "<span class='ok'>healthy</span>"
    cls = "bad" if h.get("degraded") else "warn"
    return "<span class='%s'>%s</span>" % (cls, esc("; ".join(h["notes"])))


# -- axes map ------------------------------------------------------------------------
def sec_axes(res):
    ax = res.get("axes")
    if not ax:
        return ""
    p = ["<h2>Axes map</h2>"]
    for chip, a in ax.items():
        if a.get("result") != "ok":
            p.append("<p><b class='warn'>%s</b>: %s %s</p>" % (
                esc(chip), esc(a.get("result")), esc(a.get("reason", ""))))
        else:
            ok = not a.get("change_needed")
            p.append("<p><b class='%s'>%s</b>: %s</p>" % (
                "ok" if ok else "bad", esc(chip),
                "current axes_map (%s) is right" % esc(a["current"]) if ok else
                "set <code>axes_map: %s</code> (now %s)" % (esc(a["suggested"]),
                                                          esc(a["current"]))))
        rows = []
        for pa in "xyz":
            sig = (a.get("signatures") or {}).get(pa)
            rows.append([pa.upper(), esc((a.get("found") or {}).get(pa, "-")),
                         "computed" if pa in (a.get("computed") or []) else
                         ("%.0f %%" % (100 * a["confidence"][pa])
                          if pa in (a.get("confidence") or {}) else "-"),
                         " / ".join("%.1f" % v for v in sig) if sig else "-"])
        p.append(table(["Printer axis", "reads on", "confidence",
                        "peak velocity x/y/z mm/s"], rows))
        p.append("<p class='sub'>Noise %s (%.0f mm/s², %.0f %% of the test "
                 "acceleration). %s</p>" % (
                     esc(a.get("noise_verdict")), a.get("noise_rms") or 0,
                     100 * (a.get("noise_ratio") or 0),
                     " ".join(esc(w) for w in a.get("warnings", []))))
        p.append("<p class='sub'>Capture: %s</p>" % health_notes(a.get("health")))
    return "".join(p)


# -- input shaper ----------------------------------------------------------------------
def _shaper_table(rows, highlight=None):
    out = []
    for r in rows:
        name = r["shaper"].upper()
        if highlight and r["shaper"] == highlight[0] and \
                abs(r["freq"] - highlight[1]) < .05:
            name = "<b>%s</b>" % name
        out.append([name, fmt(r["freq"], 1), fmt(r["vibrations_pct"], 1),
                    fmt(r["smoothing"], 3), fmt(r["max_accel"])])
    return table(["Shaper", "Hz", "vibrations %", "smoothing mm", "max_accel"],
                 out)


def sec_shaper(meta, res):
    sh = res.get("shaper") or {}
    tests = sh.get("tests") or []
    if not tests:
        return ""
    prev = ((res.get("previous") or {}).get("shaper") or {})
    prev_tests = {(t["axis"], t["chip"]): t for t in
                  (prev.get("data") or {}).get("tests", [])}
    p = ["<h2>Input shaper</h2><p class='sub'>Klipper's own fit (the installed "
         "shaper_calibrate), with Wobblescope's documented differences: the "
         "search follows the swept range, damping from the half-height width, "
         "shapers invalid at that damping left out.</p>"]
    if sh.get("error"):
        p.append("<p class='warn'>%s</p>" % esc(sh["error"]))
    for t in tests:
        ax = t["axis"]
        p.append("<h3>%s axis, %s</h3>" % (ax.upper(), esc(t["chip"])))
        if "freqs" not in t:
            p.append("<p class='warn'>%s</p>" % esc(t.get("error", "no data")))
            continue
        fwpick = t["recommended"]          # the firmware's own pick
        rr = t.get("recommend") or {}
        new = bool(rr.get("id"))           # 0.40.2: MotionCal's recommendation
        rec = shaper_pick.recommended_row(t)
        who = (rr.get("firmware_pick") or {}).get("who") or "Klipper"
        cur = t.get("current")
        series = [{"name": "measured", "x": t["freqs"], "y": t["psd"],
                   "color": "--s1"}]
        # the curve of the recommended row; where a new result has none stored
        # for it, the firmware's pick is drawn and named as such
        resp = rec.get("response") if new else t["recommended_response"]
        drawn, tag = rec, "recommended"
        if not resp:
            resp, drawn = t["recommended_response"], fwpick
            tag = "%s's own pick" % who
        series.append({"name": "with %s %.1f Hz (%s)" % (
            drawn["shaper"].upper(), drawn["freq"], tag), "x": t["freqs"],
            "y": [a * b for a, b in zip(t["psd"], resp)],
            "color": "--s3"})
        if cur and cur.get("response"):
            series.append({"name": "with %s %.1f Hz (current)" % (
                cur["shaper"].upper(), cur["freq"]), "x": t["freqs"],
                "y": [a * b for a, b in zip(t["psd"], cur["response"])],
                "color": "--s2", "dash": True})
        old = prev_tests.get((ax, t["chip"]))
        if old and old.get("freqs"):
            series.append({"name": "before (run %s)" % prev["run_id"],
                           "x": old["freqs"], "y": old["psd"], "color": "--s4",
                           "dash": True})
        vl = [(pk["freq"], "%.1f Hz" % pk["freq"]) for pk in t.get("peaks", [])
              if pk.get("significant")][:3]
        p.append(chart(series, xlabel="Frequency (Hz)",
                       ylabel="Power (normalized)", xlim=(0, t["max_freq"]),
                       vlines=vl, markers=False))
        def cells(label, r):
            return [label, esc(r["shaper"].upper()), fmt(r["freq"], 1),
                    fmt(r["vibrations_pct"], 1), fmt(r["smoothing"], 3),
                    fmt(r["max_accel"])]
        opts = t.get("options") or []
        rows = []
        if new:
            # MotionCal's recommendation first (at most three rows), then
            # what is in use, then the firmware's own pick, then all the rest
            fw_label = "%s's own pick (lowest vibration by its scoring)" % who
            for r in opts:
                if r.get("tier") == "main":
                    lab = "<b>%s</b>" % esc(r["label"])
                    if any(a.startswith("Lowest vibration (")
                           for a in r.get("also") or []):
                        lab += " (also %s's own pick)" % esc(who)
                    rows.append(cells(lab, r))
            if cur and "vibrations_pct" in cur:
                rows.append(cells("Current", cur))
            for r in opts:
                if r.get("tier") == "main":
                    continue
                lab = fw_label if r["group"] == "klipper" else r["label"]
                if r.get("caution"):
                    lab += " (not recommended)"
                rows.append(cells(esc(lab), r))
        else:
            rows.append(cells("Lowest vibration (Klipper's choice)", rec))
            if cur and "vibrations_pct" in cur:
                rows.append(cells("Current", cur))
            for r in opts:
                if r["group"] == "klipper":
                    continue
                rows.append(cells(esc(r["label"]), r))
        if not opts:
            for prof, r in (t.get("profiles") or {}).items():
                rows.append(["MotionCal %s" % prof, esc(r["shaper"].upper()),
                             fmt(r["freq"], 1), fmt(r["vibrations_pct"], 1),
                             fmt(r["smoothing"], 3), fmt(r["max_accel"])])
        if old and old.get("recommended"):
            o = shaper_pick.recommended_row(old)
            # an older run stored the firmware's own pick as its recommendation
            rows.append(cells(
                "Recommended before" if (old.get("recommend") or {}).get("id")
                or not new else "Firmware's own pick before", o))
        p.append(table(["", "Shaper", "Hz", "vibrations %", "smoothing mm",
                        "max_accel"], rows))
        if new:
            why = [esc(r["why"]) for r in opts
                   if r.get("tier") == "main" and r.get("why")]
            p.append("<p class='sub'>MotionCal recommends the first of MZV, "
                     "EI, 2HUMP_EI and 3HUMP_EI that leaves %g %% of the "
                     "vibration or less (the tolerance of the shaper table in "
                     "Klipper's documentation); ZV is listed but never "
                     "recommended. %s%s</p>" % (
                         shaper_pick.GOOD_PCT, " ".join(why),
                         " " + esc(rr["text"]) if rr.get("text") else ""))
            notes = []
            for r in opts:
                c = r.get("caution")
                if c and c not in notes:
                    notes.append(c)
            if notes:
                p.append("<p class='sub'>%s</p>" % esc(" ".join(notes)))
        p.append("<p class='sub'>Damping ratio %s (half-height width)%s. "
                 "Peaks: %s.</p>" % (
                     fmt(t.get("damping"), 3),
                     ", used as the shapers' design damping"
                     if t.get("design_damping") else "",
                     esc(", ".join("%.1f Hz%s" % (pk["freq"], "" if
                                                  pk["significant"] else
                                                  " (minor)")
                                   for pk in t.get("peaks", [])) or "none")))
        p.append("<pre>%s</pre>" % esc(t["snippet"]))
        p.append(_hints(t.get("hints")))
        for w in t.get("warnings") or []:
            p.append("<p class='warn'>%s</p>" % esc(w))
        for e in t.get("excluded") or []:
            p.append("<p class='warn'>%s left out: %s</p>" % (
                esc(e["shaper"].upper()), esc(e["reason"])))
        p.append("<details><summary>Every shaper</summary>%s</details>"
                 % _shaper_table(t.get("shapers") or [],
                                 (rec["shaper"], rec["freq"])))
        p.append("<p class='sub'>Capture: %s</p>" % health_notes(t.get("health")))
    for ax, spread in (sh.get("agreement") or {}).items():
        p.append("<p class='sub'>%s main peak differs by %.1f Hz between chips."
                 "</p>" % (ax.upper(), spread))
    return "".join(p)


# -- belts ------------------------------------------------------------------------------
def _belt_cls(verdict):
    return {"Excellent": "ok", "Good": "ok", "Acceptable": "warn",
            "Runs disagree": "warn"}.get(verdict, "bad")


def _hints(items):
    """'Worth checking': rules of thumb next to a result (analysis/hints)."""
    if not items:
        return ""
    return ("<div class='hints'><b>Worth checking</b><ul>%s</ul><p class='sub'>"
            "Rules of thumb from the Voron community's experience, not "
            "measurements.</p></div>"
            % "".join("<li>%s.</li>" % esc(h) for h in items))


def _belt_point(ex):
    pt = (ex or {}).get("point")
    return ("X %g, Y %g" % (pt[0], pt[1])) if pt else None


def _belt_setup_differs(a, b):
    """How two belt tests were made differently (mode, point), or None."""
    a, b = a or {}, b or {}
    out = []
    ma, mb = a.get("mode"), b.get("mode")
    if ma and mb and ma != mb:
        out.append("%s against %s mode" % (mb.capitalize(), ma.capitalize()))
    pa, pb = a.get("point"), b.get("point")
    if pa and pb and max(abs(pa[0] - pb[0]), abs(pa[1] - pb[1])) > 5.:
        out.append("at %s against %s" % (_belt_point(b), _belt_point(a)))
    return ", ".join(out) or None


def sec_belts(res):
    from .analysis import belts as rules
    b = res.get("belts")
    if not b:
        return ""
    prev = ((res.get("previous") or {}).get("belts") or {})
    p = ["<h2>Belts (CoreXY paths)</h2>"]
    bs = res.get("belts_sensors")
    if bs and bs.get("rows"):
        p.append("<h3>The sensors side by side</h3>")
        p.append(table(["Sensor", "Rating", "Shape similarity"],
                       [[esc(x["chip"]),
                         "<b class='%s'>%s</b>" % (_belt_cls(x["verdict"]),
                                                   esc(x["verdict"])),
                         "%.0f %%" % (100 * (x.get("similarity") or 0))]
                        for x in bs["rows"]]))
        if bs.get("note"):
            p.append("<p class='%s'>%s.</p>" % (
                "muted" if bs.get("agree") else "warn",
                esc(bs["note"][:1].upper() + bs["note"][1:])))
    for chip, r in b.items():
        cls = _belt_cls(r["verdict"])
        reps = r.get("repeats") or 1
        if r.get("health") is None:
            line = ("<p><b class='%s'>%s</b>: no rating (%s)"
                    % (cls, esc(r["verdict"]), esc(chip)))
        else:
            line = ("<p><b class='%s'>%s</b>: shape similarity "
                    "%.0f %% (%s%s)" % (
                        cls, esc(r["verdict"]),
                        100 * (r.get("similarity") or 0), esc(chip),
                        ", mean of %d runs of each belt" % reps
                        if reps > 1 else ""))
        old = (prev.get("data") or {}).get(chip)
        lab = r.get("labels") or {"a": "+X+Y", "b": "+X-Y"}
        stale = None
        if old and (old.get("labels") or {}) != (r.get("labels") or {}):
            stale, old = prev.get("run_id"), None
        if old:
            line += "; before (run %s): %s" % (
                esc(prev["run_id"]), esc(old["verdict"]))
        p.append(line + "</p>")
        if old:
            diff = _belt_setup_differs(old.get("sweep"), r.get("sweep"))
            if diff:
                p.append("<p class='warn'>This test and run %s were made "
                         "differently (%s). The mode and the test point both "
                         "change the result, so the two ratings are not like "
                         "for like.</p>" % (esc(prev["run_id"]), esc(diff)))
        how = rules.arithmetic_text(r)
        if how:
            p.append("<p class='muted'>How the score comes about: %s.</p>"
                     % esc(how))
        if old and old.get("scoring") != r.get("scoring"):
            p.append("<p class='muted'>Run %s was scored by an earlier version "
                     "of the rules. Re-analyse it with MOTIONCAL_ANALYZE "
                     "RUN=%s for like-for-like numbers.</p>" % (
                         esc(prev["run_id"]), esc(prev["run_id"])))
        dr = r.get("directional")
        ex = r.get("sweep") or {}
        if ex.get("accel_per_hz"):
            p.append("<p class='muted'>Test: %s%s, %.0f-%.0f Hz at %g Hz/s, %g "
                     "mm/s² per Hz%s%s.</p>" % (
                         esc(ex.get("mode") or "pulse"),
                         (" at " + esc(_belt_point(ex))) if _belt_point(ex)
                         else "", ex.get("fmin") or 0,
                         ex.get("fmax") or 0, ex.get("hz_per_sec") or 0,
                         ex["accel_per_hz"],
                         ", travelling with %g mm/s² over %g s" % (
                             ex["sweeping_accel"], ex["sweeping_period"])
                         if ex.get("carrier") else "",
                         "; each belt swept %d times (A, B, A, B)" % reps
                         if reps > 1 else ""))
        st = r.get("stability")
        if st:
            p.append("<p class='%s'>Run against run: belt A's curves match "
                     "%.1f %%, belt B's %.1f %% (%.0f %% or more counts as "
                     "agreeing).</p>" % (
                         "muted" if st["stable"] else "warn",
                         100 * max(0., st["a"]["r"]),
                         100 * max(0., st["b"]["r"]), 100 * st["threshold"]))
            p.append(table(["Run", "Rating by itself", "Similarity",
                            "How the score comes about"],
                           [[str(x["run"]), esc(x["verdict"]),
                             "%.0f %%" % (100 * x["similarity"]),
                             esc(x.get("arithmetic") or "")]
                            for x in r.get("repeat_scores") or []]))
        rated = r.get("health") is not None
        lev = r.get("level")
        if rated and lev and lev.get("state") == "found" and lev["figure"] < 0.8:
            p.append("<p class='muted'>Level: the belt %s sweep has a median of "
                     "%.1fx the other's power from %.0f to %.0f Hz (matched "
                     "means up to 1.25x). A level difference lowers the score; "
                     "it is not a tension reading.</p>" % (
                         esc(lev["stronger"]), lev["ratio"], lev["from_hz"],
                         lev["to_hz"]))
        if dr and rated:
            p.append("<p class='muted'>Similarity is Pearson correlation of the "
                     "summed X+Y+Z spectra, as in Wobblescope. Along each "
                     "sweep's own diagonal only: %.0f %%.%s</p>" % (
                         100 * dr["similarity"],
                         " The diagonal view differs clearly from the summed "
                         "one: one path excites something the other does not."
                         if dr["similarity"] < (r.get("similarity") or 0) - .05
                         else ""))
        if stale:
            p.append("<p class='muted'>Run %s was analysed with the older belt "
                     "method and labels, so it is not overlaid. Re-analyse it "
                     "with MOTIONCAL_ANALYZE RUN=%s.</p>" % (esc(stale), esc(stale)))
        runs = r.get("runs") or {}
        if not rated and runs.get("a"):
            # no mean curve to show: every run by itself, later runs dashed
            series = []
            for key, col in (("a", "--s1"), ("b", "--s2")):
                for n, y in enumerate(runs[key]):
                    series.append({"name": "belt %s (%s), run %d" % (
                        key.upper(), lab[key], n + 1), "x": r["freqs"], "y": y,
                        "color": col, "dash": n > 0})
            vl = []
        else:
            series = [{"name": "belt A (%s)" % lab["a"], "x": r["freqs"],
                       "y": r["psd_a"], "color": "--s1"},
                      {"name": "belt B (%s)" % lab["b"], "x": r["freqs"],
                       "y": r["psd_b"], "color": "--s2"}]
            if old and old.get("freqs"):
                series += [{"name": "A before", "x": old["freqs"],
                            "y": old["psd_a"], "color": "--s1", "dash": True},
                           {"name": "B before", "x": old["freqs"],
                            "y": old["psd_b"], "color": "--s2", "dash": True}]
            vl = [(0.5 * (x["a_hz"] + x["b_hz"]), x["label"]) for x in r["pairs"]]
        p.append(chart(series, xlabel="Frequency (Hz)",
                       ylabel="Power (mm²/s⁴/Hz)", markers=False, vlines=vl))
        if r["pairs"] and rated:
            p.append(table(["Peak pair", "A Hz", "B Hz", "Δ Hz", "height Δ (of highest)"],
                           [[esc(x["label"]), fmt(x["a_hz"], 1), fmt(x["b_hz"], 1),
                             fmt(x["diff_hz"], 1),
                             "%+.0f %%" % x["height_diff_pct"]]
                            for x in r["pairs"]]))
        for n in r.get("notes", []):
            p.append("<p class='warn'>%s</p>" % esc(n))
        p.append(_hints(r.get("hints")))
    return "".join(p)


# -- vibrations ---------------------------------------------------------------------------
def _vib_block(chip, label, v, before=None, before_label=None):
    p = ["<h3>%s%s</h3>" % (esc(chip), " · " + esc(label) if label else "")]
    if v.get("error"):
        return p[0] + "<p class='warn'>%s</p>" % esc(v["error"])
    p.append(heatmap(v["speeds"], v["angles"], v["surface"],
                     xlabel="speed (mm/s)", ylabel="angle (°)",
                     unit="mm²/s⁴", kinds=v.get("kind")))
    measured = sorted({a for a, k in zip(v["angles"], v["kind"])
                       if k == "measured"})
    p.append("<p class='sub'>Measured angles: %s; the rest computed from the "
             "motor profiles. Hover a cell for its value.</p>"
             % esc(", ".join("%g°" % a for a in measured)))
    series = [{"name": "energy (mean over angles)", "x": v["speeds"],
               "y": v["energy_vs_speed"], "color": "--s1"},
              {"name": "smoothed", "x": v["speeds"],
               "y": v["energy_vs_speed_smooth"], "color": "--s1", "dash": True}]
    if before and not before.get("error"):
        series.append({"name": "before (%s)" % before_label,
                       "x": before["speeds"], "y": before["energy_vs_speed"],
                       "color": "--s2"})
    vl = [(a["speed"], "avoid %g" % a["speed"]) for a in v["avoid"][:4]]
    ys = [y for sr in series for y in sr["y"] if y and y > 0]
    logy = bool(ys) and max(ys) / min(ys) > 30.
    p.append(chart(series, xlabel="speed (mm/s)", ylabel="vibration energy",
                   vlines=vl, logy=logy))
    series = [{"name": "energy (mean over speeds)", "x": v["angles"],
               "y": v["energy_vs_angle"], "color": "--s1"}]
    if before and not before.get("error"):
        series.append({"name": "before (%s)" % before_label,
                       "x": before["angles"], "y": before["energy_vs_angle"],
                       "color": "--s2"})
    ys = [y for sr in series for y in sr["y"] if y and y > 0]
    p.append(chart(series, xlabel="angle (°)", ylabel="vibration energy",
                   markers=False,
                   logy=bool(ys) and max(ys) / min(ys) > 30.))
    rows = [["Speeds to avoid", esc(", ".join("%g mm/s" % a["speed"]
                                               for a in v["avoid"]) or "none")],
            ["Quiet speed ranges", esc(", ".join(
                "%g-%g mm/s" % (r["from"], r["to"]) for r in v["speed_ranges"])
                or "none")],
            ["Good angle ranges", esc(", ".join(
                "%g-%g°" % (r["from"], r["to"]) for r in v["angle_ranges"])
                or "none")],
            ["Symmetry", "%.0f %%" % v["symmetry_pct"]
             if v.get("symmetry_pct") is not None else "-"]]
    for m, prof in (v.get("motor_profiles") or {}).items():
        rows.append(["Motor %s resonance" % m.upper(), "%s Hz, damping %s" % (
            fmt(prof.get("resonance_hz"), 1), fmt(prof.get("damping"), 3))])
    if before and not before.get("error"):
        b, a = sum(before["energy_vs_speed"]), sum(v["energy_vs_speed"])
        if b:
            rows.append(["Change against %s" % before_label,
                         _pct(a / b - 1., 1)])
    p.append(table(["", ""], rows))
    for w in v.get("warnings") or []:
        p.append("<p class='warn'>%s</p>" % esc(w))
    return "".join(p)


def sec_vibrations(res):
    vb = res.get("vibrations")
    if not vb:
        return ""
    prev = ((res.get("previous") or {}).get("vibrations") or {})
    p = ["<h2>Vibrations profile</h2><p class='sub'>Constant-speed parts only. "
         "Energy is the PSD of all three axes integrated up to the frequency "
         "range.</p>"]
    for chip, arms in vb.items():
        if "off" in arms and "on" in arms:
            p.append(_vib_block(chip, "phase correction off", arms["off"]))
            p.append(_vib_block(chip, "phase correction on", arms["on"],
                                arms["off"], "phase correction off"))
            continue
        for arm, v in arms.items():
            old = ((prev.get("data") or {}).get(chip) or {})
            old = old.get(arm) or old.get("single") or old.get("on")
            p.append(_vib_block(chip, "" if arm == "single" else arm, v, old,
                                "run %s" % prev.get("run_id") if old else None))
    return "".join(p)
