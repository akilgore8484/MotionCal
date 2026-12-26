"""Report sections for the Wobblescope-standard tests, with before/after.

"Before" is the newest earlier run that has the same test (results
["previous"]), or a second arm of the same run (vibrations with phase
correction off and on).
"""


from .report import chart, esc, fmt, table
from . import shaper_pick
from .analysis import vibrations as _vib
from .analysis.hints import belt_hints_shown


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


def capture_lines(r):
    """0.41.0: the plain lines of an input shaper or belt result about lost
    samples (a sweep recorded twice; a recording that still has a gap).
    Results from earlier versions have none: nothing is written."""
    out = []
    for n in r.get("capture_notes") or []:
        # a warning when the recording that was used lost samples itself;
        # plain information when the second recording was complete
        lost = "read the result with care" in str(n)
        out.append("<p class='%s' data-capture>%s.</p>" % (
            "warn" if lost else "sub", esc(str(n).rstrip("."))))
    return "".join(out)


# -- axes map ------------------------------------------------------------------------
def sec_axes(res):
    ax = res.get("axes")
    if not ax:
        return ""
    p = ["<h2>Axes map</h2>"]
    for chip, a in ax.items():
        if a.get("result") != "ok":
            p.append("<p><b class='warn'>%s</b>: %s %s</p>" % (
                esc(chip), esc(a.get("result")), esc(a.get("reason", ""))
                if not a.get("advice") else       # 0.41.0 and later
                "(%s). %s" % (esc(a.get("reason")), esc(a["advice"]))))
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
        tl = a.get("tilt")              # 0.41.0 and later, information only
        if tl and tl.get("text"):
            p.append("<p class='sub' data-tilt>Mounting %s. %s Read from the X "
                     "and Y moves (speeding up against braking, out and "
                     "back); gravity is not used, because a chip's own "
                     "resting offset looks like tilt. The ± is the least the "
                     "reading can be off (a toolhead that rocks while it "
                     "speeds up and brakes reads as tilt), not a promise. "
                     "This does not change the axes_map.</p>" % (
                         esc(tl["text"]),
                         "Every reading is within its ±: square as far as "
                         "this test can tell." if tl.get("square") else
                         "At most %.0f %% of one axis' motion shows on "
                         "another." % (100 * (tl.get("share") or 0))))
            if tl.get("note"):
                p.append("<p class='warn'>%s.</p>" % esc(
                    tl["note"][:1].upper() + tl["note"][1:]))
        p.append("<p class='sub'>Capture: %s</p>" % health_notes(a.get("health")))
    return "".join(p)


# -- input shaper ----------------------------------------------------------------------
def _shaper_peak(t, rows=None):
    """0.41.0: whether a shaper result carries what each row leaves at the
    main peak (results analysed earlier do not; the column is left out)."""
    rows = t.get("options") if rows is None else rows
    return bool(t.get("at_peak")) and any(
        r.get("at_peak_pct") is not None for r in rows or [])


def _shaper_damping(t):
    """The damping sentence of one shaper result, for any version's result."""
    d = t.get("damping_detail") or {}
    z = fmt(t.get("damping"), 3)
    if d.get("resolved") is True and t.get("damping_raw") is not None:
        how = ("from the peak's half-height width with the spectrum's own "
               "line width taken out; read straight off the spectrum: %s"
               % fmt(t["damping_raw"], 3))
    elif d.get("resolved") is False:
        return ("Damping ratio %s or less (the peak is too narrow to measure "
                "well: narrower than the spectrum's own line)" % z)
    else:
        how = "half-height width"
    return "Damping ratio %s (%s)" % (z, how)


def _shaper_corner(t):
    """0.41.0: what the column "left after a corner" is, with the resonances
    it was worked out from; "" for a result without it."""
    ac = t.get("after_corner")
    if not ac:
        return ""

    def peaks(ps):
        return ", ".join("%.1f Hz %.0f %%" % (p["freq"], 100. * p["weight"])
                         for p in ps)
    if ac.get("sensors"):
        listed = "; ".join("%s: %s" % (q["chip"], peaks(q["peaks"]))
                           for q in ac["sensors"])
    else:
        listed = peaks(ac.get("peaks") or [])
    return (
        " &ldquo;Left after a corner&rdquo; is MotionCal's own too: what a "
        "shaper leaves of all the resonances the sweep passed through "
        "together, each counted by how much of the ringing after a corner it "
        "makes (worked out from the peak's height, frequency and damping). "
        "Here: %s. It cannot see a broad resonance hidden under a sharp one, "
        "a low one too small to be a peak in the graph, anything outside the "
        "sweep, or resonances that act on each other." % esc(listed))


def _shaper_extra(t):
    """0.41.0: the lines beside a recommendation (another resonance the row
    leaves, the setting the printer had, ...), any firmware."""
    out = ["<p class='sub' data-shextra>%s</p>" % esc(n)
           for n in shaper_pick.extra_lines(t)]
    if (t.get("recommend") or {}).get("other_peak"):
        out.append("<p class='sub'>A resonance is named here when more than "
                   "%g %% of it is left (MotionCal's own limit); that changes "
                   "no recommendation.</p>" % shaper_pick.OTHER_PEAK_PCT)
    if t.get("figure_unknown"):
        out.append("<p class='warn'>%s</p>" % esc(shaper_pick.UNKNOWN_FIGURE))
    return "".join(out)


def _shaper_least(t, rr, why):
    """0.41.0: the paragraph under the table of a result whose firmware
    figure is a score (Kalico bleeding edge): what the two columns are and
    the rule MotionCal uses there, with its own figures named as such."""
    who = shaper_pick.figure_who(t)
    pk = rr.get("peak") or {}
    at = (t.get("at_peak") or {}).get("freq")
    there = shaper_pick.left_words(t)
    return (
        "<p class='sub'>&ldquo;%s score&rdquo; is %s's own figure for "
        "comparing shapers. Its code says it is not the vibration that is "
        "left, so MotionCal does not hold it against the %g %% line. "
        "&ldquo;Left at main peak&rdquo; is MotionCal's own: how much of the "
        "largest resonance alone%s each shaper leaves, from the shaper's "
        "definition in the installed firmware and the measured damping, "
        "averaged over the peak's frequency &plusmn;%g %%.%s On this firmware "
        "MotionCal recommends, of the fits of MZV, EI, 2HUMP_EI, 3HUMP_EI "
        "and their smooth versions that leave %g %% or less %s, the one "
        "with the least smoothing; a fit within %g points of the line gives "
        "way to the next one clearly under it only when that leaves %g "
        "point less. A pick that is needlessly soft gives way to one that "
        "rounds corners far less and leaves a few points more. "
        "ZV is listed but never recommended. &ldquo;More "
        "robust&rdquo; is %s's own pick, when it leaves no more than the "
        "recommended row plus %g point. &ldquo;Reaches your "
        "max_accel&rdquo; is offered only when a fit of the recommended "
        "type that reaches it leaves %g %% or less %s. The "
        "%g %% is the tolerance of the shaper table in Klipper's "
        "documentation; taking it as the line, the %g points, the points a "
        "row may leave more, which peaks count, the "
        "&plusmn;%g %% and the %g %% are MotionCal's own choices. "
        "%s%s%s</p>" % (
            who, who, shaper_pick.GOOD_PCT,
            " (%s Hz)" % fmt(float(at), 1) if at else "",
            shaper_pick.PEAK_BAND_PCT, _shaper_corner(t), shaper_pick.GOOD_PCT,
            "there" if there == "at the main peak" else there,
            shaper_pick.TIE_PCT, shaper_pick.PEAK_TIE_BY, who,
            shaper_pick.OWN_PICK_BY,
            shaper_pick.ACCEL_PEAK_MAX, there, shaper_pick.GOOD_PCT,
            shaper_pick.TIE_PCT, shaper_pick.PEAK_BAND_PCT,
            shaper_pick.ACCEL_PEAK_MAX, " ".join(why),
            " " + esc(rr["text"]) if rr.get("text") else "",
            " " + esc(pk["text"]) if pk.get("text") else ""))


def _shaper_both(ax, b):
    """0.41.0: one answer for an axis that was recorded with two sensors
    (analysis/shaper_fit.combine): the sensors' rows judged on both
    recordings, the worse figure, the same rule. "" when there is none."""
    rr = b.get("recommend") or {}
    opts = b.get("options") or []
    if not rr.get("id") or not opts:
        return ""
    sens = b.get("sensors") or []
    chips = b.get("chips") or [s["chip"] for s in sens]
    fig = shaper_pick.figure_head(b)
    nd = 2 if shaper_pick.is_score(b) else 1
    who = (rr.get("firmware_pick") or {}).get("who") or "Klipper"
    p = ["<h3>%s axis, %s</h3>" % (esc(str(ax).upper()), esc(shaper_pick.both_label(chips))),
         "<p class='sub'>One answer for this axis from the sensors above. "
         "Every row is a fit of one sensor's recording, worked out again on "
         "each recording by the installed firmware's own code and at each "
         "sensor's main peak; its figures are the worse of the sensors'. "
         "Nothing is fitted anew and no further spectrum is made. The "
         "recommendation is made by the same rule as for one sensor.%s</p>" % (
             " The shapers here are built with damping %s, the mean of the "
             "sensors'." % shaper_pick.damping_words(b)
             if b.get("design_damping") else "")]
    if b.get("untrusted"):                 # 0.42.1
        p.append("<p class='warn'>%s</p>" % esc(b["untrusted"]))
    for n in b.get("notes") or []:
        p.append("<p class='warn'>%s</p>" % esc(n))

    corner = bool(b.get("after_corner"))   # third round, a score firmware

    def cells(label, r):
        return ([label, esc(r["shaper"].upper()), fmt(r["freq"], 1),
                 fmt(r["vibrations_pct"], nd)]
                + ([fmt(r.get("after_corner_pct"), 1)] if corner else [])
                + [fmt(r.get("at_peak_pct"), 1),
                   fmt(r["smoothing"], 3), fmt(r["max_accel"]),
                   esc(" + ".join(r.get("from") or [])) or "-"])
    rows = [cells("<b>%s</b>" % esc(r["label"]), r) for r in opts
            if r.get("tier") == "main"]
    for r in opts:
        if r.get("tier") != "main":
            rows.append(cells(esc(r["label"]) + (" (not recommended)"
                                                 if r.get("caution") else ""), r))
    if b.get("current"):
        rows.append(cells("Current", b["current"]))
    p.append(table(["", "Shaper", "Hz", fig]
                   + (["left after a corner %"] if corner else [])
                   + ["left at main peak %",
                      "smoothing mm", "max_accel", "fit of"], rows))
    why = [esc(r["why"]) for r in opts
           if r.get("tier") == "main" and r.get("why")]
    pk = rr.get("peak") or {}
    picks = ", ".join("%s %s %.1f Hz" % (q["chip"], str(q["shaper"]).upper(),
                                         q["freq"])
                      for q in rr.get("firmware_picks") or [])
    p.append("<p class='sub'>%s%s%s%s</p>" % (
        " ".join(why), " " + esc(rr["text"]) if rr.get("text") else "",
        " " + esc(pk["text"]) if pk.get("text") else "",
        " %s's own picks: %s." % (esc(who), esc(picks)) if picks else ""))
    if corner:
        p.append("<p class='sub'>%s</p>" % _shaper_corner(b).strip())
    p.append(_shaper_extra(b))
    if sens:
        p.append("<p class='sub'>Main peak: %s%s.</p>" % (
            esc(", ".join("%s %.1f Hz (damping %s%s)" % (
                s["chip"], s["main_peak"], fmt(s.get("damping"), 3),
                " or less" if s.get("damping_bound") else "")
                for s in sens)),
            "; %.1f Hz apart" % b["spread_hz"]
            if b.get("spread_hz") is not None else ""))
    if b.get("snippet") and not b.get("untrusted"):
        p.append("<pre>%s</pre>" % esc(b["snippet"]))
    head = (["Shaper", "Hz"] + ["%s, %s" % (fig, c) for c in chips]
            + (["left after a corner %%, %s" % c for c in chips]
               if corner else [])
            + ["left at main peak %%, %s" % c for c in chips]
            + ["smoothing mm", "max_accel", "fit of"])
    every = []
    for r in b.get("shapers") or []:
        figs, pks = r.get("figs") or [], r.get("at_peaks") or []
        cos = r.get("after_corners") or []
        every.append(
            [esc(str(r["shaper"]).upper()), fmt(r["freq"], 1)]
            + [fmt(figs[i] if i < len(figs) else None, nd)
               for i in range(len(chips))]
            + ([fmt(cos[i] if i < len(cos) else None, 1)
                for i in range(len(chips))] if corner else [])
            + [fmt(pks[i] if i < len(pks) else None, 1)
               for i in range(len(chips))]
            + [fmt(r["smoothing"], 3), fmt(r["max_accel"]),
               esc(" + ".join(r.get("from") or [])) or "-"])
    p.append("<details><summary>Every row on each sensor</summary>%s</details>"
             % table(head, every))
    return "".join(p)


def _shaper_fig(t, r):
    """The firmware's figure of one row as a table cell: one decimal for a
    share of the vibration, two for a score (0.41.0, Kalico bleeding edge)."""
    return fmt(r["vibrations_pct"], 2 if shaper_pick.is_score(t) else 1)


def _shaper_table(rows, highlight=None, peak=False, t=None):
    out = []
    for r in rows:
        name = esc(str(r["shaper"]).upper())
        if highlight and r["shaper"] == highlight[0] and \
                abs(r["freq"] - highlight[1]) < .05:
            name = "<b>%s</b>" % name
        out.append([name, fmt(r["freq"], 1), _shaper_fig(t, r)]
                   + ([fmt(r.get("after_corner_pct"), 1)]
                      if (t or {}).get("after_corner") else [])
                   + ([fmt(r.get("at_peak_pct"), 1)] if peak else [])
                   + [fmt(r["smoothing"], 3), fmt(r["max_accel"])])
    return table(["Shaper", "Hz", shaper_pick.figure_head(t)]
                 + (["left after a corner %"]
                    if (t or {}).get("after_corner") else [])
                 + (["left at main peak %"] if peak else [])
                 + ["smoothing mm", "max_accel"], out)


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
         "search follows the swept range, damping from the half-height width "
         "(with the spectrum's own line width taken out), shapers invalid at "
         "that damping left out.</p>"]
    if sh.get("error"):
        p.append("<p class='warn'>%s</p>" % esc(sh["error"]))
    for t in tests:
        ax = t["axis"]
        p.append("<h3>%s axis, %s</h3>" % (esc(str(ax).upper()), esc(t["chip"])))
        if "freqs" not in t:
            p.append("<p class='warn'>%s</p>" % esc(t.get("error", "no data")))
            continue
        fwpick = t["recommended"]          # the firmware's own pick
        rr = t.get("recommend") or {}
        new = bool(rr.get("id"))           # 0.40.2: MotionCal's recommendation
        rec = shaper_pick.recommended_row(t)
        who = (rr.get("firmware_pick") or {}).get("who") or "Klipper"
        cur = t.get("current")
        if t.get("untrusted"):             # 0.42.1
            p.append("<p class='warn'>%s</p>" % esc(t["untrusted"]))
        series = [{"name": "measured", "x": t["freqs"], "y": t["psd"],
                   "color": "--s1"}]
        # the curve of the recommended row; where a new result has none stored
        # for it, the firmware's pick is drawn and named as such
        resp = rec.get("response") if new else t["recommended_response"]
        drawn, tag = rec, ("best fit" if t.get("untrusted")
                           else "recommended")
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
              if pk.get("significant") and not pk.get("above_sweep")
              and not pk.get("at_sweep_end")][:3]
        p.append(chart(series, xlabel="Frequency (Hz)",
                       ylabel="Power (normalized)", xlim=(0, t["max_freq"]),
                       vlines=vl, markers=False))
        pkc = _shaper_peak(t)      # 0.41.0: "left at main peak" column
        # 0.41.0: the firmware's figure is a score (Kalico bleeding edge)
        score = shaper_pick.is_score(t)
        fig = shaper_pick.figure_head(t)

        def cells(label, r):
            return ([label, esc(r["shaper"].upper()), fmt(r["freq"], 1),
                     _shaper_fig(t, r)]
                    + ([fmt(r.get("after_corner_pct"), 1)]
                       if t.get("after_corner") else [])
                    + ([fmt(r.get("at_peak_pct"), 1)] if pkc else [])
                    + [fmt(r["smoothing"], 3), fmt(r["max_accel"])])
        opts = t.get("options") or []
        rows = []
        if new:
            # MotionCal's recommendation first (at most three rows), then
            # what is in use, then the firmware's own pick, then all the rest
            # 0.44.0 (H.md 4, finding 45): that pick is made with the
            # measured damping, so it is not what the firmware's own command
            # picks; results of 0.44.0 and later carry that row separately
            fw_label = ("%s's figure, best score with the measured damping"
                        if score else "%s's figure, lowest vibration with the "
                        "measured damping") % who
            for r in opts:
                if r.get("tier") == "main":
                    lab = "<b>%s</b>" % esc(
                    "Best alternative (no need to change)"
                    if rr.get("keep") and r.get("role") == "recommended"
                    else r["label"])
                    if any(a.startswith(("Lowest vibration (", "Best score ("))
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
                rows.append(cells("MotionCal %s" % prof, r))
        if old and old.get("recommended"):
            o = shaper_pick.recommended_row(old)
            # an older run stored the firmware's own pick as its recommendation
            rows.append(cells(
                "Best fit before (not recommended)" if old.get("untrusted")
                else "Recommended before" if (old.get("recommend") or {}).get("id")
                or not new else "Firmware's own pick before", o))
        p.append(table(["", "Shaper", "Hz", fig]
                       + (["left after a corner %"]
                          if t.get("after_corner") else [])
                       + (["left at main peak %"] if pkc else [])
                       + ["smoothing mm", "max_accel"], rows))
        if new:
            why = [esc(r["why"]) for r in opts
                   if r.get("tier") == "main" and r.get("why")]
            least = rr.get("rule") == shaper_pick.RULE_LEAST_SMOOTHING
            p.append(_shaper_least(t, rr, why) if least else
                     "<p class='sub'>MotionCal recommends the first of MZV, "
                     "EI, 2HUMP_EI and 3HUMP_EI that leaves %g %% of the "
                     "vibration or less (the tolerance of the shaper table in "
                     "Klipper's documentation); ZV is listed but never "
                     "recommended. %s%s</p>" % (
                         shaper_pick.GOOD_PCT, " ".join(why),
                         " " + esc(rr["text"]) if rr.get("text") else ""))
            pk = rr.get("peak") or {}
            if pkc and not least:
                # 0.41.0: what the extra column is, the rule that uses it
                # (MotionCal's own figures), and the note when the
                # recommended row leaves a lot at the main peak
                p.append(
                    "<p class='sub'>&ldquo;vibrations %%&rdquo; is the "
                    "firmware's figure for the whole spectrum. &ldquo;Left at "
                    "main peak&rdquo; is MotionCal's own: how much of the "
                    "largest resonance alone (%s Hz) each shaper leaves, from "
                    "the shaper's definition in the installed firmware and "
                    "the measured damping, averaged over the peak's frequency "
                    "&plusmn;%g %%. MotionCal uses it in two ways, both its "
                    "own choice: a fit within %g points of the %g %% line is "
                    "taken only when it leaves %g %% or less there; and a fit "
                    "that leaves more than %g %% there, while another row "
                    "leaves half of that or less with no more smoothing, "
                    "gives way to the listed type that leaves %g %% or less "
                    "there and smooths least (never more).%s</p>" % (
                        fmt(float(t["at_peak"]["freq"]), 1),
                        shaper_pick.PEAK_BAND_PCT, shaper_pick.TIE_PCT,
                        shaper_pick.GOOD_PCT, shaper_pick.PEAK_LOT,
                        shaper_pick.PEAK_LOT, shaper_pick.PEAK_LOT,
                        " " + esc(pk["text"]) if pk.get("text") else ""))
            p.append(_shaper_extra(t))
            notes = []
            for r in opts:
                c = r.get("caution")
                if c and c not in notes:
                    notes.append(c)
            # a main row's caution (Kalico's own pick of a type its
            # documentation says little about) is not said twice
            notes = [n for n in notes if "Not recommended: " + n not in notes]
            if notes:
                p.append("<p class='sub'>%s</p>" % esc(" ".join(notes)))
        p.append("<p class='sub'>%s%s. Peaks: %s.</p>" % (
                     esc(_shaper_damping(t)),
                     ", used as the shapers' design damping"
                     if t.get("design_damping") else "",
                     esc(", ".join("%.1f Hz%s" % (
                         pk["freq"],
                         " (above the swept range, not shaken)"
                         if pk.get("above_sweep") else
                         " (at the end of the swept range, may still be "
                         "rising)" if pk.get("at_sweep_end") else
                         "" if pk["significant"] else " (minor)")
                         for pk in t.get("peaks", [])) or "none")))
        if not t.get("untrusted"):
            p.append("<pre>%s</pre>" % esc(t["snippet"]))
        p.append(_hints(t.get("hints")))
        p.append(capture_lines(t))
        for w in t.get("warnings") or []:
            p.append("<p class='warn'>%s</p>" % esc(w))
        for e in t.get("excluded") or []:
            p.append("<p class='warn'>%s left out: %s</p>" % (
                esc(e["shaper"].upper()), esc(e["reason"])))
        p.append("<details><summary>Every shaper</summary>%s</details>"
                 % _shaper_table(t.get("shapers") or [],
                                 (rec["shaper"], rec["freq"]),
                                 _shaper_peak(t, t.get("shapers")), t))
        p.append("<p class='sub'>Capture: %s</p>" % health_notes(t.get("health")))
    for ax, b in sorted((sh.get("both") or {}).items()):   # 0.41.0, two sensors
        p.append(_shaper_both(ax, b))
    for ax, spread in (sh.get("agreement") or {}).items():
        p.append("<p class='sub'>%s main peak differs by %.1f Hz between chips."
                 "</p>" % (esc(str(ax).upper()), spread))
    return "".join(p)


# -- belts ------------------------------------------------------------------------------
def _belt_cls(verdict):
    return {"Excellent": "ok", "Good": "ok", "Acceptable": "warn",
            "Runs disagree": "warn"}.get(verdict, "bad")


def _belt_rating_html(r):
    """0.44.0: the new belt rating (finding 38): its sentence, and its terms
    folded away. The old score is not shown beside a rating. "" for results
    without one."""
    rt = r.get("rating")
    if not rt:
        return ""
    out = ["<p class='sub'>%s</p>" % esc(rt.get("text") or "")]
    if rt.get("from_stored"):
        # 0.44.1: as the page says it, with what was read again and who
        # worked it out
        lacks = [str(x) for x in rt.get("stored_lacks") or []]
        out.append("<p class='muted' data-rating-stored>Rated from the curves "
                   "stored with this run%s%s.</p>" % (
                       " (by MotionCal %s, rating rules version %s)" % (
                           esc(rt["computed_by"]), esc(rt.get("version")))
                       if rt.get("computed_by") else "",
                       "; " + esc("; ".join(lacks)) if lacks else ""))
    rows = []
    for t in rt.get("terms") or []:
        v = t.get("value")
        val = "-" if v is None else ("%g %s" % (round(v, 2), t.get("unit") or "")).strip()
        # 0.44.1: one decimal, as on the page and in the sum line
        eff = ("shown, not scored" if t.get("shown_only")
               else "-%.1f" % -t["effect"] if t.get("effect") else "0")
        rows.append([esc(t.get("label")), esc(val), esc(eff), esc(t.get("text"))])
    if rows:
        # the owner: users need the rating, not how it is made; the terms
        # stay available, folded away
        out.append("<details><summary>How this rating is worked out</summary>"
                   "%s%s</details>" % (
                       table(["Term", "Value", "Points", "What it says"], rows),
                       "<p class='muted' data-rating-sum>%s</p>"
                       % esc(rt["sum"]) if rt.get("sum") else ""))
    return "".join(out)


def _hints(items):
    """'Worth checking': rules of thumb next to a result (analysis/hints)."""
    if not items:
        return ""
    return ("<div class='hints'><b>Worth checking</b><ul>%s</ul><p class='sub'>"
            "Rules of thumb from the Voron community's experience, not "
            "measurements.</p></div>"
            % "".join("<li>%s.</li>" % esc(h) for h in items))


def sec_tips(res):
    """0.42.0: tips from this test and others together (motioncal/tips.py)."""
    tips = res.get("tips") or []
    if not tips:
        return ""
    out = ["<h2>Tips</h2><div class='hints'>"]
    for kind, head in (("together", "From the tests together"),
                       ("change", "Changed since the last test")):
        rows = [t["text"] for t in tips if t.get("kind") == kind]
        if rows:
            out.append("<b>%s</b><ul>%s</ul>" % (head, "".join(
                "<li>%s</li>" % esc(x) for x in rows)))
    out.append("<p class='sub'>Rules of thumb from measured figures: a place "
               "to start looking, not a diagnosis.</p></div>")
    return "".join(out)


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
                         "<b class='%s'>%s</b>" % (
                             _belt_cls(x.get("v") or x["verdict"]),
                             esc(x.get("v") or x["verdict"])),
                         "%.0f %%" % (100 * (x.get("similarity") or 0))]
                        for x in bs["rows"]]))
        if bs.get("note"):
            p.append("<p class='%s'>%s.</p>" % (
                "muted" if bs.get("agree") else "warn",
                esc(bs["note"][:1].upper() + bs["note"][1:])))
    for chip, r in b.items():
        cls = _belt_cls(r["verdict"])
        reps = r.get("repeats") or 1
        rt = r.get("rating")
        if rt:
            ok = rt.get("score") is not None
            line = ("<p><b class='%s'>%s</b>%s (%s%s)" % (
                _belt_cls(rt.get("verdict")) if ok else
                ("warn" if rt.get("verdict") == rules.UNSTABLE else "bad"),
                esc(rt.get("verdict")),
                ": rating %.0f of 100" % rt["score"] if ok else ": no rating",
                esc(chip), ", mean of %d runs of each belt" % reps
                if reps > 1 and ok else ""))
        elif r.get("health") is None:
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
            orat = old.get("rating") or {}
            if rt and orat.get("verdict"):
                line += "; before (run %s): %s" % (
                    esc(prev["run_id"]), esc(orat["verdict"]))
            elif not rt:
                line += "; before (run %s): %s" % (
                    esc(prev["run_id"]), esc(old["verdict"]))
            else:       # the earlier run has no rating to set beside this one
                line += "; run %s has no rating to compare with" % esc(
                    prev["run_id"])
        p.append(line + "</p>")
        if rt:
            p.append(_belt_rating_html(r))
        elif r.get("health") is not None or r.get("rating_note"):
            p.append("<p class='muted'>%s</p>" % esc(
                r.get("rating_note") or "This run was analysed before 0.44.0; "
                "MOTIONCAL_ANALYZE RUN=%s gives the new rating."
                % (res.get("run_id") or "<run>")))
        if old:
            diff = _belt_setup_differs(old.get("sweep"), r.get("sweep"))
            if diff:
                p.append("<p class='warn'>This test and run %s were made "
                         "differently (%s). The mode and the test point both "
                         "change the result, so the two ratings are not like "
                         "for like.</p>" % (esc(prev["run_id"]), esc(diff)))
        # the stored score's own lines only where there is no rating
        how = "" if rt else rules.arithmetic_text(r)
        if how:
            p.append("<p class='muted'>How the score comes about: %s.</p>"
                     % esc(how))
        beside = None if rt else (r.get("without_level") or {}).get("text")
        if beside:      # 0.41.0: a second figure to compare with
            p.append("<p class='muted' data-belt-without>%s.</p>" % esc(beside))
        if not rt and old and old.get("scoring") != r.get("scoring"):
            p.append("<p class='warn' data-belt-rules>Run %s was scored by an "
                     "earlier version of the rules, so its rating and this "
                     "one are not like for like: a different rating need "
                     "not be a change in the belts. Re-analyse it with "
                     "MOTIONCAL_ANALYZE RUN=%s, then compare.</p>" % (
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
            if not rt:
                p.append(table(["Run", "Rating by itself", "Similarity",
                                "How the score comes about"],
                               [[str(x["run"]), esc(x["verdict"]),
                                 "%.0f %%" % (100 * x["similarity"]),
                                 esc(x.get("arithmetic") or "")]
                                for x in r.get("repeat_scores") or []]))
        rated = r.get("health") is not None
        plain = rated and not rt        # the stored score's lines: no rating
        lev = r.get("level")
        if plain and lev and lev.get("text"):       # 0.41.0 and later
            p.append("<p class='muted' data-belt-level>Level: %s.</p>"
                     % esc(lev["text"]))
        elif plain and lev and lev.get("state") == "found" and lev["figure"] < 0.8:
            p.append("<p class='muted'>Level: the belt %s sweep has a median of "
                     "%.1fx the other's power from %.0f to %.0f Hz (matched "
                     "means up to 1.25x). A level difference lowers the score; "
                     "it is not a tension reading.</p>" % (
                         esc(lev["stronger"]), lev["ratio"], lev["from_hz"],
                         lev["to_hz"]))
        if dr and plain and dr.get("similarity") is not None:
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
            if rt and isinstance(rt.get("marks"), list):
                # the peaks the rating went by, as its sentence names them
                vl = [(m["hz"], m["text"]) for m in rt["marks"]]
        p.append(chart(series, xlabel="Frequency (Hz)",
                       ylabel="Power (mm²/s⁴/Hz)", markers=False, vlines=vl))
        used = rt.get("pairs") if rt and rated else None
        if isinstance(used, list):
            # the table shows what the rating went by, so that the table
            # and the rating's sentence never name different peaks
            rows_ = [[esc(x["short"]), "A %s, B %s" % (
                          fmt(x["a_hz"], 1), fmt(x["b_hz"], 1)),
                      "%+.1f" % x["gap_hz"],
                      "A %.0f %%, B %.0f %%" % (100 * x["a_rel"],
                                               100 * x["b_rel"])]
                     for x in used]
            rows_ += [["on belt %s only" % x["belt"], "%s %s" % (
                           x["belt"], fmt(x["hz"], 1)), "",
                       "%s %.0f %%" % (x["belt"], 100 * x["rel"])]
                      for x in rt.get("lone") or []]
            if rows_:
                p.append(table(["Peak pair", "Hz", "Δ Hz (B - A)",
                                "height (of that belt's tallest)"], rows_))
                p.append("<p class='muted' data-belt-finer>Each peak is read "
                         "between the spectrum's points (one about every "
                         "1.5 Hz). These are the peaks the rating goes by."
                         "</p>")
        elif r["pairs"] and rated:
            # 0.41.0: each pair's distance read between the spectrum's points
            finer = all(x.get("a_fine_hz") is not None
                        and x.get("b_fine_hz") is not None for x in r["pairs"])
            p.append(table(["Peak pair", "A Hz", "B Hz", "Δ Hz"]
                           + (["Δ Hz read finer"] if finer else [])
                           + ["height Δ (of highest)"],
                           [[esc(x["label"]), fmt(x["a_hz"], 1), fmt(x["b_hz"], 1),
                             fmt(x["diff_hz"], 1)]
                            + (["%+.1f" % (x["b_fine_hz"] - x["a_fine_hz"])]
                               if finer else [])
                            + ["%+.0f %%" % x["height_diff_pct"]]
                            for x in r["pairs"]]))
            if finer:
                p.append("<p class='muted' data-belt-finer>A Hz, B Hz and Δ Hz "
                         "are each peak's highest measured point (the "
                         "spectrum has a point about every 1.5 Hz). Read "
                         "finer places each peak between the points%s</p>"
                         % (". The rating goes by the finer reading." if rt
                            else ". It is shown only and does not enter the "
                            "score."))
        p.append(capture_lines(r))
        for n in r.get("notes", []):
            if rt and (n.startswith(("peak pair ", "the runs agree, yet scored",
                                     "no rating is given"))
                       or "without a partner" in n):
                continue        # the old score's remarks; the rating has its own
            p.append("<p class='warn'>%s</p>" % esc(n))
        # 0.44.1: beside a rating, the stored hints that follow it
        p.append(_hints(belt_hints_shown(r)))
    return "".join(p)


# -- vibrations ---------------------------------------------------------------------------
def _vib_directions(v):
    """The measured directions of a result as chart series:
    [(name, key in v["measured"] or None, energies, colour)]. One per
    direction up to four; beyond that the worst measured direction alone."""
    meas = v.get("measured") or {}
    try:
        keys = sorted(meas, key=float)
    except (TypeError, ValueError):
        return []
    if not keys:
        return []
    if len(keys) > 4:
        worst = v.get("energy_vs_speed_worst")
        return [("worst measured direction", None, worst, "--s1")] if worst \
            else []
    motor = {a: m for m, a in _vib.motor_angles(v.get("kinematics")).items()}
    out = []
    for key, color in zip(keys, ("--s1", "--s3", "--s4", "--s5")):
        a = float(key)
        name = "%g°" % a
        if a % 180. in motor:
            # 0.44.0: "45° (motor B, stepper_x)"
            name += " (%s)" % esc(_vib.motor_name(motor[a % 180.]).replace(
                " (", ", ").rstrip(")"))
        out.append((name, key, meas[key], color))
    return out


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
    new = "avoid_basis" in v          # analysed by 0.41.0 or later
    ok_before = bool(before) and not before.get("error")
    dirs = _vib_directions(v) if new else []
    if dirs:
        # the curves the speeds to avoid were found on: one per measured
        # direction (the worst of them when there are too many to read)
        series = [{"name": name, "x": v["speeds"], "y": y, "color": color}
                  for name, _, y, color in dirs]
        if ok_before:
            for name, key, _, color in dirs:
                y = (before.get("measured") or {}).get(key) \
                    if len(dirs) <= 2 and key else None
                if y and len(y) == len(before["speeds"]):
                    series.append({"name": "%s, before (%s)"
                                   % (name.split(" (")[0], before_label),
                                   "x": before["speeds"], "y": y,
                                   "color": color, "dash": True})
    else:
        series = [{"name": "energy (mean over angles)", "x": v["speeds"],
                   "y": v["energy_vs_speed"], "color": "--s1"}]
        if v.get("energy_vs_speed_smooth"):       # results before 0.41.0
            series.append({"name": "smoothed", "x": v["speeds"],
                           "y": v["energy_vs_speed_smooth"], "color": "--s1",
                           "dash": True})
        if ok_before:
            series.append({"name": "before (%s)" % before_label,
                           "x": before["speeds"],
                           "y": before["energy_vs_speed"], "color": "--s2"})
    vl = [(a["speed"], ("%g" if new else "avoid %g") % a["speed"])
          for a in v["avoid"][:8 if new else 4]]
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
    if new:
        if vl:
            p.append("<p class='sub'>Dashed vertical lines: the speeds to "
                     "avoid.</p>")
        rows = [["Speeds to avoid", "<br>".join(
            esc(_vib.avoid_text(a, v["speeds"][0], v["speeds"][-1]))
            for a in v["avoid"]) or "none found"]]
        notes = v.get("notes") or {}      # absent before the review's rules
        if notes.get("passes"):
            rows[0][1] += "<br>" + esc(notes["passes"])
        if v.get("small_peaks"):
            rows.append(["Small peaks", esc(_vib.small_text(v))])
        rise = _vib.rising_text(v)
        if rise:
            rows.append(["Still rising", "<br>".join(esc(x) for x in rise)])
        if v.get("one_pass"):
            rows.append(["Not clear", esc(_vib.one_pass_text(v))])
        if _vib.scatter_text(v):
            rows.append(["Pass-to-pass scatter", esc(_vib.scatter_text(v))])
        if _vib.travel_text(v):
            rows.append(["Out and back", esc(_vib.travel_text(v))])
    else:
        rows = [["Speeds to avoid", esc(", ".join(
            "%g mm/s" % a["speed"] for a in v["avoid"]) or "none")]]
    rows += [["Quiet speed ranges" + (" (worst measured direction)"
                                      if v.get("speed_ranges_basis") else ""),
              "<br>".join(esc(x) for x in [", ".join(
                  "%g-%g mm/s" % (r["from"], r["to"])
                  for r in v["speed_ranges"])
                  or _vib.counted_text(v)
                  or (v.get("notes") or {}).get("ranges") or "none",
                  (v.get("notes") or {}).get("above_range")] if x)],
             ["Good angle ranges" + (" (angles not measured are computed)"
                                     if new else ""),
              esc(", ".join("%g-%g°" % (r["from"], r["to"])
                            for r in v["angle_ranges"]) or "none")],
             ["Symmetry", "%.0f %%" % v["symmetry_pct"]
              if v.get("symmetry_pct") is not None else "-"]]
    for m, prof in (v.get("motor_profiles") or {}).items():
        rows.append([_vib.motor_label(m, prof),
                     esc(_vib.motor_text(prof)) if "too_narrow" in prof
                     else "%s Hz, damping %s" % (
                         fmt(prof.get("resonance_hz"), 1),
                         fmt(prof.get("damping"), 3))])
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
    if any(v.get("rules", 0) >= 2 for arms in vb.values()
           for v in arms.values()):
        p.append(
            "<p class='sub'>Peaks are looked for on each measured direction's "
            "own curve, inside the tested range; nothing is smoothed. A speed "
            "is a peak when it stands at least %g times above the level "
            "around it (the speeds beside it up to the next higher one, or "
            "the nearest three on a curve that rises anyway), by more than %g "
            "times the pass-to-pass scatter (%g times where three speeds or "
            "fewer decide), and in every pass; after a steep front (%g times "
            "the three speeds before it) the side after it only has to come "
            "down clear of the scatter. One yardstick decides what a "
            "peak is called: the quiet level, which is the lowest value of "
            "the worst measured direction plus %g %% of its span, the span "
            "taken without the peaks. A peak above the quiet level is a speed "
            "to avoid; a peak at or under it is a small peak. Quiet ranges "
            "are stretches at or under the quiet level. A curve that is "
            "highest at an end of the tested range and still climbing there "
            "is reported as still rising, not as a speed to avoid. A steady "
            "difference between the out and the back pass is taken out "
            "before the scatter is worked out. These limits are MotionCal's "
            "own choice. A line of the motor spectrum narrower than %g steps "
            "of that spectrum is a tone, not a resonance wide enough to "
            "measure: no damping is given for it.</p>"
            % (_vib.RATIO, _vib.CLEAR, _vib.CLEAR_NEAR, _vib.FRONT,
               100. * _vib.QUIET,
               _vib.RESOLVED_BINS))
    elif any("avoid_basis" in v for arms in vb.values() for v in arms.values()):
        p.append(
            "<p class='sub'>Speeds to avoid are peaks of each measured "
            "direction's own curve, inside the tested range. A speed is "
            "listed when it stands at least %g times above the typical level "
            "on both sides (the median of the speeds up to the next higher "
            "one), by more than %g times the pass-to-pass scatter, and in "
            "every pass. Nothing is smoothed. These limits are MotionCal's "
            "own choice. A curve that is highest at an end of the tested "
            "range is reported as still rising, not as a speed to avoid. A "
            "motor resonance narrower than %g steps of the spectrum is too "
            "narrow to measure: no damping is given for it.</p>"
            % (_vib.RATIO, _vib.CLEAR, _vib.RESOLVED_BINS))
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
