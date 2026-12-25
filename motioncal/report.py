"""Self-contained HTML report (inline SVG charts, no external files)."""

import datetime
import html
import math

GRAVITY = 9806.65
SERIES = ["--s1", "--s2", "--s3", "--s4"]

CSS = """
.ml{color-scheme:light;--bg:#ffffff;--ink:#171a1f;--ink2:#586170;--grid:#e3e7ed;
--axis:#b4bcc8;--s1:#1f6fd6;--s2:#d9542b;--s3:#0e9f8e;--s4:#b47a00;--s5:#8a5bd6;--ok:#177a3c;
--warn:#8f5a05;--bad:#c22f2e;--card:#f5f7fa;
font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--ink);
background:var(--bg);max-width:1040px;margin:0 auto;padding:24px}
@media (prefers-color-scheme:dark){.ml{color-scheme:dark;--bg:#14171c;--ink:#f2f4f7;
--ink2:#9aa3af;--grid:#272d37;--axis:#4b5462;--s1:#4c9aff;--s2:#e8683d;--s3:#2bb5a3;
--s4:#c49216;--s5:#a783ea;--ok:#3dbb6c;--warn:#dba13a;--bad:#f0706d;--card:#1b2028}}
body{margin:0;background:var(--bg)}
.ml h1{font-size:22px;margin:0 0 4px}.ml h2{font-size:18px;margin:32px 0 8px;
border-bottom:1px solid var(--grid);padding-bottom:4px}.ml h3{font-size:15px;margin:18px 0 6px}
.ml .sub{color:var(--ink2)}.ml table{border-collapse:collapse;margin:8px 0 12px;font-size:13px}
.ml td,.ml th{padding:3px 10px 3px 0;text-align:right;border-bottom:1px solid var(--grid);
white-space:nowrap}.ml th{color:var(--ink2);font-weight:600}
.ml td:first-child,.ml th:first-child{text-align:left}
.ml .card{background:var(--card);border-radius:8px;padding:10px 14px;margin:8px 0}
.ml .ok{color:var(--ok)}.ml .warn{color:var(--warn)}.ml .bad{color:var(--bad)}
.ml .hints{border-left:3px solid var(--warn);padding:4px 10px;margin:8px 0 12px}.ml .hints ul{margin:4px 0 2px 18px;padding:0}.ml .hints li{margin:2px 0}
.ml svg text{fill:var(--ink2);font-size:11px}.ml svg .lbl{fill:var(--ink);font-size:12px}
.ml details{margin:6px 0}.ml summary{cursor:pointer;color:var(--ink2)}
.ml .legend span{display:inline-block;margin-right:14px;font-size:12px}
.ml .legend i{display:inline-block;width:14px;height:3px;border-radius:2px;
vertical-align:middle;margin-right:5px}
.ml .wrap{overflow-x:auto}
"""


def esc(x):
    return html.escape(str(x))


def spd(v):
    return "-" if v is None else "%g" % round(float(v), 1)


def fmt(v, nd=2):
    if v is None:
        return "-"
    if isinstance(v, float):
        if math.isnan(v):
            return "-"
        if abs(v) >= 100:
            return "%.0f" % v
        return ("%." + str(nd) + "f") % v
    return esc(v)


# -- charts ---------------------------------------------------------------------
def _nice_ticks(lo, hi, n=6):
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw),
               default=10 * mag)
    start = math.floor(lo / step) * step
    ticks = []
    v = start
    while v <= hi + 1e-9 * step:
        if v >= lo - 1e-9 * step:
            ticks.append(round(v, 10))
        v += step
    return ticks


def chart(series, *, xlabel, ylabel, logy=False, width=760, height=300,
          xlim=None, ylim=None, vlines=(), hlines=(), markers=True):
    """series: [{name, x[], y[], color var, dash, tips[]}] -> SVG string."""
    L, R, T, B = 64, 16, 12, 42
    W, H = width - L - R, height - T - B
    xs = [x for s in series for x, y in zip(s["x"], s["y"]) if y is not None]
    ys = [y for s in series for y in s["y"] if y is not None and (not logy or y > 0)]
    if not xs or not ys:
        return "<p class='sub'>No data to plot.</p>"
    x0, x1 = xlim or (min(xs), max(xs))
    if logy:
        y0 = ylim[0] if ylim else 10 ** math.floor(math.log10(min(ys)))
        y1 = ylim[1] if ylim else 10 ** math.ceil(math.log10(max(ys)))
        f0, f1 = math.log10(y0), math.log10(y1)

        def sy(v):
            v = max(v, y0)
            return T + H - (math.log10(v) - f0) / (f1 - f0) * H
        yt = [10 ** e for e in range(int(f0), int(f1) + 1)]
    else:
        y0, y1 = ylim or (0.0, max(ys) * 1.08)
        yt = _nice_ticks(y0, y1, 5)
        y1 = max(y1, yt[-1])

        def sy(v):
            return T + H - (v - y0) / (y1 - y0) * H

    def sx(v):
        return L + (v - x0) / ((x1 - x0) or 1) * W
    out = ["<svg viewBox='0 0 %d %d' width='100%%' role='img' "
           "style='max-width:%dpx'>" % (width, height, width)]
    for v in yt:
        y = sy(v)
        out.append("<line x1='%d' x2='%d' y1='%.1f' y2='%.1f' stroke='var(--grid)'/>"
                   % (L, L + W, y, y))
        lab = ("%g" % v) if not logy else (("%g" % v) if v >= 0.001 else "%.0e" % v)
        out.append("<text x='%d' y='%.1f' text-anchor='end' dy='4'>%s</text>"
                   % (L - 6, y, lab))
    for v in _nice_ticks(x0, x1, 8):
        x = sx(v)
        out.append("<line x1='%.1f' x2='%.1f' y1='%d' y2='%d' stroke='var(--axis)'/>"
                   % (x, x, T + H, T + H + 4))
        out.append("<text x='%.1f' y='%d' text-anchor='middle'>%g</text>"
                   % (x, T + H + 16, v))
    out.append("<line x1='%d' x2='%d' y1='%d' y2='%d' stroke='var(--axis)'/>"
               % (L, L + W, T + H, T + H))
    out.append("<text class='lbl' x='%.1f' y='%d' text-anchor='middle'>%s</text>"
               % (L + W / 2, height - 6, esc(xlabel)))
    out.append("<text class='lbl' transform='translate(14 %.1f) rotate(-90)' "
               "text-anchor='middle'>%s</text>" % (T + H / 2, esc(ylabel)))
    for v, label in hlines:
        if (logy and v <= 0) or not (y0 <= v <= y1):
            continue
        y = sy(v)
        out.append("<line x1='%d' x2='%d' y1='%.1f' y2='%.1f' stroke='var(--ink2)' "
                   "stroke-dasharray='2 4'/><text x='%d' y='%.1f' dy='-4' "
                   "text-anchor='end'>%s</text>" % (L, L + W, y, y, L + W, y, esc(label)))
    for v, label in vlines:
        if v is None or not (x0 <= v <= x1):
            continue
        x = sx(v)
        right = x > L + W - 90
        out.append("<line x1='%.1f' x2='%.1f' y1='%d' y2='%d' stroke='var(--ink)' "
                   "stroke-dasharray='5 4'/><text x='%.1f' y='%d' dx='%d' "
                   "text-anchor='%s' class='lbl'>%s</text>" % (
                       x, x, T, T + H, x, T + 12, -4 if right else 4,
                       "end" if right else "start", esc(label)))
    for s in series:
        pts = [(sx(x), sy(y), x, y, tip) for x, y, tip in
               zip(s["x"], s["y"], s.get("tips") or [None] * len(s["x"]))
               if y is not None and (not logy or y > 0) and x0 <= x <= x1]
        if not pts:
            continue
        d = "M" + " L".join("%.1f %.1f" % (p[0], p[1]) for p in pts)
        out.append("<path d='%s' fill='none' stroke='var(%s)' stroke-width='2' "
                   "stroke-linejoin='round'%s/>" % (
                       d, s["color"], " stroke-dasharray='6 4'" if s.get("dash") else ""))
        if markers and len(pts) <= 60:
            for px, py, x, y, tip in pts:
                t = tip or "%s: %g, %.3g" % (s["name"], x, y)
                out.append("<circle cx='%.1f' cy='%.1f' r='4' fill='var(%s)' "
                           "stroke='var(--bg)' stroke-width='2'><title>%s</title>"
                           "</circle><circle cx='%.1f' cy='%.1f' r='10' "
                           "fill='transparent'><title>%s</title></circle>"
                           % (px, py, s["color"], esc(t), px, py, esc(t)))
    out.append("</svg>")
    leg = "".join("<span><i style='background:var(%s)%s'></i>%s</span>" % (
        s["color"], ";opacity:.6" if s.get("dash") else "", esc(s["name"]))
        for s in series if len(series) > 1)
    return ("<div class='wrap'>%s</div>" % "".join(out)
            + ("<div class='legend'>%s</div>" % leg if leg else ""))


def table(head, rows):
    h = "".join("<th>%s</th>" % esc(x) for x in head)
    b = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
    return "<div class='wrap'><table><tr>%s</tr>%s</table></div>" % (h, b)


# -- sections -------------------------------------------------------------------
def _when(ts):
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "-"


def sec_summary(meta, res):
    p = ["<h2>Summary</h2><div class='card'>"]
    lines = res.get("summary") or []
    p.append("<br>".join(esc(x) for x in lines) or "No results.")
    p.append("</div>")
    if meta.get("errors"):
        p.append("<p class='bad'>The run stopped early: %s. Everything recorded "
                 "before that is analysed below.</p>"
                 % esc("; ".join(meta["errors"])))
    for w in meta.get("warnings", []):
        p.append("<p class='warn'>Warning: %s</p>" % esc(w))
    not_done = [t for t in meta.get("tests", []) if t not in meta.get("done", [])]
    if not_done:
        p.append("<p class='sub'>Not completed: %s</p>" % esc(", ".join(not_done)))
    return "".join(p)


def sec_printer(meta):
    d = meta.get("discovery") or {}
    lim = d.get("limits", {})
    p = ["<h2>Printer</h2>",
         "<p>%s kinematics, max_velocity %s, max_accel %s. Klipper %s.</p>" % (
             esc(d.get("kinematics")), fmt(lim.get("max_velocity")),
             fmt(lim.get("max_accel")), esc(meta.get("software_version")))]
    rows = []
    drivers = meta.get("drivers") or {}
    for name, st in sorted((d.get("steppers") or {}).items()):
        drv = st.get("driver") or {}
        snap = drivers.get(name, {})
        chop = (snap.get("registers") or {}).get("CHOPCONF", {}).get("fields", {})
        rows.append([esc(name), fmt(st.get("rotation_distance")),
                     fmt(st.get("microsteps")),
                     fmt(st.get("electrical_period_mm"), 3),
                     esc(drv.get("type", "-")), fmt(drv.get("run_current")),
                     "spreadCycle" if not drv.get("stealthchop_threshold")
                     else "stealthChop&lt;%s" % esc(drv.get("stealthchop_threshold")),
                     esc(", ".join("%s %s" % (k, chop[k]) for k in
                                   ("toff", "hstrt", "hend", "tbl", "tpfd")
                                   if k in chop)) or "-"])
    p.append(table(["Stepper", "rotation_distance", "microsteps", "period mm",
                    "driver", "run_current", "mode", "chopper"], rows))
    return "".join(p)


def sec_accel(res):
    acc = res.get("accel")
    if not acc:
        return ""
    p = ["<h2>Accelerometer check</h2>"]
    rows = []
    for chip, a in acc.items():
        st = a["stationary"]
        mv = a.get("motion") or {}
        if mv:
            axes = ("<span class='ok'>OK</span>" if mv.get("ok") else
                    "<span class='bad'>wrong: try axes_map %s</span>"
                    % esc(mv["suggested_axes_map"])
                    if mv.get("suggested_axes_map") else
                    "<span class='warn'>not confirmed: %s</span>"
                    % esc(mv.get("advice") or "run MOTIONCAL_AXES_MAP"))
            gx = mv["found"]["x"]
            gy = mv["found"]["y"]
            follow = "X on %s%s (%.2f), Y on %s%s (%.2f)" % (
                "" if gx["sign"] > 0 else "-", esc(gx["axis"]), gx["gain"],
                "" if gy["sign"] > 0 else "-", esc(gy["axis"]), gy["gain"])
        else:
            axes, follow = "-", "-"
        from .report_sections import health_notes
        rows.append([esc(chip), fmt(st.get("rate"), 0), fmt(st.get("max_gap_ms"), 1),
                     "%.2f g" % (st["gravity"] / GRAVITY), esc(st["vertical_axis"]),
                     " / ".join("%.0f" % v for v in st["noise_rms"]), follow, axes,
                     health_notes(a.get("health"))])
    p.append(table(["Chip", "samples/s", "max gap ms", "gravity", "vertical",
                    "noise x/y/z mm/s²", "commanded motion seen as", "axes_map",
                    "capture health"], rows))
    return "".join(p)


def sec_motors(meta, res):
    mo = res.get("motors")
    if not mo:
        return ""
    p = ["<h2>Motor survey (phase correction off)</h2>",
         "<p class='sub'>Motor vibration at the toolhead, along the motor's direction "
         "of travel, from the motor's own harmonics (H1, H2, H4, H8 of the electrical "
         "period). Speeds are motor speeds; on CoreXY one motor alone moves the "
         "toolhead diagonally at 0.71x that speed. A harmonic is plotted only where "
         "the accelerometer can measure it. Weak signal at high speed means little "
         "vibration left there, not a failed test.</p>"]
    for stepper, by_chip in sorted(mo.items()):
        for chip, s in sorted(by_chip.items(), key=lambda kv: not kv[1].get("primary")):
            if not s.get("primary"):
                p.append("<details><summary>%s on %s (secondary chip)</summary>"
                         % (esc(stepper), esc(chip)))
            p.append(_motor_block(stepper, chip, s))
            if not s.get("primary"):
                p.append("</details>")
    return "".join(p)


def _motor_block(stepper, chip, s):
    rows = [r for r in s["rows"] if r["tag"] == "grid"]
    c = s["ceiling"]
    p = ["<h3>%s (%s)</h3>" % (esc(stepper), esc(chip))]
    facts = ["phase ceiling <b>%s mm/s</b>" % (
                 spd(c["speed"]) if c["speed"] else "none (nothing above %.2f µm)"
                 % c["min_um"]),
             "measurable up to %s mm/s" % spd(c["detectable_up_to"])]
    if c["speed"] is not None and rows and c["speed"] >= rows[-1]["speed"]:
        facts[0] += " (the top of the tested range)"
    if s.get("peak"):
        facts.append("largest %.2f µm at %s mm/s" % (s["peak"]["um"],
                                                     spd(s["peak"]["speed"])))
    if s.get("bumps"):
        facts.append("local peaks at %s mm/s" % ", ".join(
            spd(b["speed"]) for b in s["bumps"]))
    dr = s.get("drift")
    if dr and dr.get("change") is not None:
        facts.append("<span class='%s'>repeat at %s mm/s changed %+.0f%%</span>" % (
            "warn" if dr["warn"] else "sub", spd(dr["speed"]), 100 * dr["change"]))
    ax = s.get("axes")
    if ax and ax.get("warn"):
        facts.append("<span class='warn'>more vibration %s than along travel: "
                     "check axes_map or the accelerometer mount</span>"
                     % esc(" and ".join(str(w) for w in ax["warn"])))
    if s.get("phase_correction_active"):
        facts.append("<span class='warn'>another phase-correction plugin was "
                     "configured</span>")
    p.append("<p>%s.</p>" % "; ".join(facts))
    series = [{"name": "total (H1+H2+H4+H8)", "x": [r["speed"] for r in rows],
               "y": [r["along_um"] for r in rows], "color": "--s1",
               "tips": ["%g mm/s: %.3f µm, SNR %.0f" % (r["speed"], r["along_um"] or 0,
                                                       r["snr"] or 0) for r in rows]}]
    for i, h in enumerate(("1", "2", "4", "8")):
        pts = [(r["speed"], r["harmonics"][h]["um"]) for r in rows if h in r["harmonics"]]
        if pts:
            series.append({"name": "H" + h, "x": [a for a, _ in pts],
                           "y": [b for _, b in pts],
                           "color": ("--s2", "--s3", "--s4", "--s5")[i], "dash": True})
    series.append({"name": "noise floor", "x": [r["speed"] for r in rows],
                   "y": [r["along_noise_um"] for r in rows], "color": "--axis",
                   "dash": True})
    p.append(chart(series, xlabel="Motor speed (mm/s)", ylabel="Vibration (µm)",
                   logy=True, vlines=[(c["speed"], "ceiling")],
                   hlines=[(c["min_um"], "worth correcting: %.2f µm" % c["min_um"])]))
    trs = []
    for r in s["rows"]:
        hs = r["harmonics"]
        trs.append([spd(r["speed"]) + {"grid": "", "ref_start": " (first)",
                                       "ref_end": " (repeat)"}.get(r["tag"], ""),
                    fmt(r["fe"], 0), fmt(r["along_um"], 3), fmt(r["along_noise_um"], 4),
                    fmt(r["snr"], 0)]
                   + [fmt(hs[h]["um"], 3) if h in hs else "·" for h in ("1", "2", "4", "8")]
                   + [fmt(r["across_ratio"], 2), fmt(r["z_ratio"], 2),
                      esc(", ".join("H%s" % h for h in hs if hs[h].get("alias_from")))
                      or ""])
    p.append("<details open><summary>Table</summary>%s</details>" % table(
        ["Motor mm/s", "elec. Hz", "total µm", "noise µm", "SNR", "H1 µm", "H2 µm",
         "H4 µm", "H8 µm", "across/along", "Z/along", "alias risk"], trs))
    if s.get("skipped"):
        sk = {}
        for x in s["skipped"]:
            sk.setdefault(x["reason"], []).append(x["speed"])
        p.append("<p class='sub'>Not measured: %s</p>" % "; ".join(
            "%s (%s)" % (", ".join(spd(v) for v in sorted(set(vs))), esc(k))
            for k, vs in sk.items()))
    return "".join(p)


def render(meta, res):
    try:        # 0.44.0: the new belt rating also for a result stored before it
        from .analysis import belts as _belts
        _belts.add_stored_ratings(res)
    except Exception:
        pass
    title = "MotionCal run %s" % meta.get("run_id", "")
    from . import report_sections as rs
    body = ["<h1>%s</h1><div class='sub'>%s · MotionCal %s · this run measured "
            "only; nothing on the printer was changed</div>" % (
                esc(title), _when(meta.get("created")), esc(meta.get("version")))]
    body.append(sec_summary(meta, res))
    prev = res.get("previous") or {}
    if prev:
        body.append("<p class='sub'>Compared with earlier runs: %s.</p>" % esc(
            ", ".join("%s from %s" % (k, v["run_id"]) for k, v in prev.items())))
    body.append(rs.sec_shaper(meta, res))
    body.append(rs.sec_belts(res))
    body.append(rs.sec_tips(res))
    body.append(rs.sec_vibrations(res))
    body.append(sec_motors(meta, res))
    body.append(rs.sec_axes(res))
    body.append(sec_accel(res))
    body.append(sec_printer(meta))
    if res.get("tracebacks"):
        body.append("<details><summary>Analysis errors</summary><pre>%s</pre></details>"
                    % esc("\n".join(res["tracebacks"].values())))
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>%s</title><style>%s</style></head><body><main class='ml'>%s"
            "</main></body></html>" % (esc(title), CSS, "".join(body)))
