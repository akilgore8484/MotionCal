# MotionCal phase verification statistics
#
# Independent of the calibration: interleaved correction OFF/ON passes at a
# set of speeds, in random order, repeated. Per speed and repeat the two
# directions are averaged; the change is the geometric mean of the paired
# ON/OFF ratios with a 95 % confidence interval over the repeats.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math
import random

import numpy as np

# two-sided 95 % Student t quantiles by degrees of freedom
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
       7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


def default_speeds(period_mm, n=10, f_lo=12.5, f_hi=350.):
    r = (f_hi / f_lo) ** (1. / (n - 1))
    return [round(period_mm * f_lo * r ** i, 1) for i in range(n)]


def schedule(speeds, repeats, seed=None):
    """[(speed, repeat, arm)] with each (speed, repeat) block holding OFF and
    ON in random order, and the blocks in random order."""
    rng = random.Random(seed)
    blocks = [(v, k) for k in range(repeats) for v in speeds]
    rng.shuffle(blocks)
    out = []
    for v, k in blocks:
        arms = ["off", "on"]
        rng.shuffle(arms)
        out += [(v, k, a) for a in arms]
    return out


def ratio_ci(ratios):
    """Geometric mean of ratios with 95 % CI (as fractional change)."""
    lr = [math.log(r) for r in ratios if r and r > 0 and math.isfinite(r)]
    if not lr:
        return None, (None, None)
    m = float(np.mean(lr))
    if len(lr) < 2:
        return math.exp(m) - 1., (None, None)
    s = float(np.std(lr, ddof=1)) / math.sqrt(len(lr))
    t = T95.get(len(lr) - 1, 1.96)
    return math.exp(m) - 1., (math.exp(m - t * s) - 1., math.exp(m + t * s) - 1.)


FLOOR = 2.0     # "at the noise floor": off and on both under FLOOR x noise


def _area(values, speeds):
    x = [math.log(v) for v in speeds]
    return float(np.trapezoid(values, x)) if hasattr(np, "trapezoid") \
        else float(np.trapz(values, x))


def harmonic_rows(rows, h, direction=None):
    """The verification rows reduced to one harmonic ("x": its size, "n":
    its noise, both um), in both directions or in one."""
    out = []
    for r in rows:
        dirs = {d: {"x": x["per_h"].get(str(h)), "n": x["noise_um"].get(str(h))}
                for d, x in r["dirs"].items()
                if direction is None or d == direction}
        out.append(dict(r, dirs=dirs))
    return out


def repeat_totals(by):
    """The log-speed area change of each repeat on its own.
    by: {speed: {repeat: {"off": x, "on": y}}} -> [change per repeat], over
    the speeds that repeat has both readings of (at least two)."""
    out = []
    for k in sorted({k for reps in by.values() for k in reps}):
        sv = [v for v in sorted(by) if "off" in by[v].get(k, {})
              and "on" in by[v][k]]
        if len(sv) < 2:
            continue
        off = _area([by[v][k]["off"] for v in sv], sv)
        on = _area([by[v][k]["on"] for v in sv], sv)
        if off > 0 and on > 0:
            out.append(on / off - 1.)
    return out


def total_interval(total, per_repeat):
    """95 % interval of a headline change from the scatter between repeats.

    The headline itself is not touched: it stays the ratio of the areas of
    the averaged curves. The same ratio is worked out for every repeat on
    its own; the spread of those (on a log scale, so that -50 % and +100 %
    weigh the same) gives a standard error, and the interval is the headline
    times / divided by exp(t x standard error), t from Student's table for
    that many repeats. Three repeats give t = 4.3, so the interval is wide:
    that is what three repeats can say. -> ([lo, hi] or None, standard
    error on the log scale or None)."""
    lr = [math.log(1. + c) for c in per_repeat
          if c is not None and c > -1. and math.isfinite(c)]
    if total is None or total <= -1. or len(lr) < 2:
        return None, None
    se = float(np.std(lr, ddof=1)) / math.sqrt(len(lr))
    t = T95.get(len(lr) - 1, 1.96)
    m = math.log(1. + total)
    return [math.exp(m - t * se) - 1., math.exp(m + t * se) - 1.], se


def summarize(rows, metric, noise_metric=None):
    """rows: [{speed, repeat, arm, dirs: {"pos": {metric: x}, "neg": ...}}].
    Returns per-speed results and the log-speed area headline.

    With noise_metric, each speed also carries the measurement's own noise
    and "floor": True where the level with the correction off and on are both
    within FLOOR x that noise. A change between two readings of noise says
    nothing about the correction, so such a speed is not named the weakest.

    0.41.0: "total_ci" ([lo, hi], see total_interval), "total_se" and
    "total_repeats" go with the headline "total", which is computed as
    before; "off_mean" / "on_mean" are the levels averaged over the log
    speed axis. All four are left out when they cannot be worked out."""
    by, nz = {}, {}
    for r in rows:
        vals = [r["dirs"][d][metric] for d in r["dirs"]
                if r["dirs"][d].get(metric) is not None]
        if not vals:
            continue
        by.setdefault(r["speed"], {}).setdefault(r["repeat"], {})[r["arm"]] = \
            float(np.mean(vals))
        if noise_metric:
            nz.setdefault(r["speed"], []).extend(
                r["dirs"][d][noise_metric] for d in r["dirs"]
                if r["dirs"][d].get(noise_metric) is not None)
    speeds = []
    for v in sorted(by):
        reps = by[v]
        pairs = [(x["off"], x["on"]) for x in reps.values()
                 if "off" in x and "on" in x and x["off"] > 0]
        if not pairs:
            continue
        change, ci = ratio_ci([on / off for off, on in pairs])
        row = {"speed": v, "off": float(np.mean([p[0] for p in pairs])),
               "on": float(np.mean([p[1] for p in pairs])),
               "change": change, "ci": list(ci), "repeats": len(pairs)}
        if nz.get(v):
            row["noise"] = float(np.mean(nz[v]))
            row["floor"] = bool(row["off"] <= FLOOR * row["noise"]
                                and row["on"] <= FLOOR * row["noise"])
        speeds.append(row)
    head = None
    extra = {}
    if len(speeds) >= 2:
        sv = [s["speed"] for s in speeds]
        off = _area([s["off"] for s in speeds], sv)
        on = _area([s["on"] for s in speeds], sv)
        head = (on / off - 1.) if off > 0 else None
        span = math.log(sv[-1] / sv[0])
        if span > 0:
            extra.update(off_mean=off / span, on_mean=on / span)
        per = repeat_totals(by)
        ci, se = total_interval(head, per)
        if ci is not None:
            extra.update(total_ci=ci, total_se=se, total_repeats=len(per))
    judged = [s for s in speeds if not s.get("floor")]
    worst = max(judged, key=lambda s: s["change"] if s["change"] is not None
                else -1e9) if judged else None
    out = {"speeds": speeds, "total": head,
           "worst": {"speed": worst["speed"], "change": worst["change"]}
           if worst else None}
    out.update(extra)
    return out


# -- a harmonic the correction makes worse (0.41.0) -----------------------------
WORSE_SE = 2.0       # larger with the correction on by this many standard
#                      errors of the repeats: "made worse" (MotionCal's own
#                      choice; with three repeats about 1 case in 11 of pure
#                      scatter would pass it, a 95 % interval would have
#                      missed the clearest real case, +48 % [-3, +125])
NO_GAIN = -0.10      # removes less than a tenth: "not reduced"
WORSE_MIN = 0.10     # 0.44.0 (Alan's decision on finding 40): "larger with
#                      the correction on" only from +10 % (the mirror of
#                      NO_GAIN) and with the increase above the cell's own
#                      noise; anything smaller reads "not reduced"
DIRNAME = {"pos": "forward", "neg": "reverse", "both": "both directions"}
ORDINAL = {1: "1st", 2: "2nd", 4: "4th", 8: "8th"}


def harmonic_findings(per_dir, corrected=None, both=None):
    """per_dir: {h: {"pos": summary, "neg": summary}} (summarize() of one
    harmonic in one direction). corrected(h, d) -> bool: does the table
    correct that harmonic in that direction at all (default: yes). both:
    {h: summary} over the two directions together, whose figures are shown
    when both directions say the same (else the mean of the two).

    -> [{"h", "dir", "kind", "change", "ci", "range", "off_um", "on_um",
         "text"}]; ci: the 95 % interval; range: the change with twice the
    scatter between the repeats either way (rule_range), the range the
    "worse" text gives.
    kind "worse": the harmonic is larger with the correction on than off,
    over all speeds (log-speed area), by more than WORSE_SE standard errors
    of the repeats. kind "no gain": the table corrects it, it is above the
    noise floor somewhere, and less than a tenth of it went away. The two
    directions are named together when both say the same."""
    out = []
    for h in sorted(per_dir, key=int):
        found = {}
        for d in ("pos", "neg"):
            s = (per_dir[h] or {}).get(d) or {}
            t = s.get("total")
            if t is None or (corrected is not None and not corrected(int(h), d)):
                continue
            if all(x.get("floor") for x in s.get("speeds", [])):
                continue                    # nothing but noise either way
            se = s.get("total_se")
            kind = None
            if t >= WORSE_MIN and se is not None \
                    and math.log(1. + t) > WORSE_SE * se \
                    and _above_noise(s):
                kind = "worse"
            elif t > NO_GAIN:
                kind = "no gain"
            if kind:
                found[d] = dict(kind=kind, change=t, ci=s.get("total_ci"),
                                off_um=s.get("off_mean"), on_um=s.get("on_mean"),
                                range=rule_range(t, se))
        if len(found) == 2 and found["pos"]["kind"] == found["neg"]["kind"]:
            a, b = found["pos"], found["neg"]
            lo = [x["ci"][0] for x in (a, b) if x["ci"]]
            hi = [x["ci"][1] for x in (a, b) if x["ci"]]
            mean = lambda k: (float(np.mean([a[k], b[k]]))
                              if a[k] is not None and b[k] is not None else None)
            rr = [x["range"] for x in (a, b) if x.get("range")]
            found = {"both": dict(
                kind=a["kind"],
                change=float(np.mean([a["change"], b["change"]])),
                ci=[min(lo), max(hi)] if len(lo) == 2 else None,
                off_um=mean("off_um"), on_um=mean("on_um"),
                # each direction was named on its own: the two ranges
                # together
                range=[min(r[0] for r in rr), max(r[1] for r in rr)]
                if len(rr) == 2 else None)}
            tog = (both or {}).get(h) or (both or {}).get(str(h)) or {}
            if tog.get("total") is not None:
                found["both"].update(
                    change=tog["total"], ci=tog.get("total_ci"),
                    off_um=tog.get("off_mean"), on_um=tog.get("on_mean"))
                own = rule_range(tog["total"], tog.get("total_se"))
                if own:
                    found["both"]["range"] = own
        for d in ("both", "pos", "neg"):
            if d in found:
                f = dict(found[d], h=int(h), dir=d)
                f["text"] = finding_text(f)
                out.append(f)
    return out


def _above_noise(s):
    """True when a cell's increase with the correction on (on_mean - off_mean,
    um) is larger than the cell's own measurement noise (the mean of its
    speeds' noise figures). A cell without noise figures is not held back
    by this."""
    noise = [x["noise"] for x in s.get("speeds", []) if x.get("noise") is not None]
    on, off = s.get("on_mean"), s.get("off_mean")
    if not noise or on is None or off is None:
        return True
    return (on - off) > float(np.mean(noise))


def _pct(x):
    return "%+.0f %%" % (100. * x)


def rule_range(change, se):
    """The range that belongs to the "made worse" rule: the change times /
    divided by exp(WORSE_SE x standard error). For a harmonic the rule
    names, its lower end is above zero. None when it cannot be given."""
    if change is None or se is None or change <= -1.:
        return None
    m = math.log(1. + change)
    return [math.exp(m - WORSE_SE * se) - 1., math.exp(m + WORSE_SE * se) - 1.]


def finding_text(f):
    name = "%s harmonic, %s" % (ORDINAL.get(f["h"], "%dth" % f["h"]),
                                DIRNAME[f["dir"]])
    if f["kind"] == "worse":
        # the range of the rule that named it (twice the scatter between
        # the repeats), not the 95 % interval: with three repeats that one
        # is 4.3 times the scatter wide and can reach below zero for a
        # harmonic the rule names ("+48 %, likely between -3 % and +125 %"
        # read as a contradiction)
        r = f.get("range")
        rng = ""
        if r and r[0] > 0 and _pct(r[0]) != _pct(r[1]):
            rng = (" (between %s and %s after allowing for twice the "
                   "scatter between the repeats)" % (_pct(r[0]), _pct(r[1])))
        return ("%s: larger with the correction on than off, %s%s"
                % (name, _pct(f["change"]), rng))
    rng = ""
    if f.get("ci") and _pct(f["ci"][0]) != _pct(f["ci"][1]):
        rng = " (likely between %s and %s)" % (_pct(f["ci"][0]), _pct(f["ci"][1]))
    return ("%s: not reduced, %s%s: no clear effect either way"
            % (name, _pct(f["change"]), rng))


def _older(a, b):
    """True when version string a is older than b (numbers compared in
    turn; anything unreadable counts as not older)."""
    def key(v):
        out = []
        for part in str(v).split("."):
            digits = "".join(ch for ch in part if ch.isdigit())
            if not digits:
                return None
            out.append(int(digits))
        return out
    ka, kb = key(a), key(b)
    return ka is not None and kb is not None and ka < kb


def findings_advice(findings, built_by=None, current=None, rebuild=True,
                    rules_since=None):
    """What to do about a harmonic made worse, in one or two sentences (""
    when none is). built_by: the MotionCal version that built the table,
    when that is known; current: the version running now. rebuild: False
    when MOTIONCAL_PHASE ACTION=REBUILD would refuse this table (it has no
    calibration run that the command can find: calibrate.calibration_run_of);
    the command is then not named. rules_since: the version from which the
    table rules are today's (calibrate.TABLE_RULES_SINCE); the command is
    named only for a table built before it, because a later table would
    come out of a rebuild unchanged. Without it every older version counts,
    as before this was known."""
    if not any(f["kind"] == "worse" for f in findings):
        return ""
    text = ("Run the verification again first: one run can be unlucky. If "
            "it stays, calibrate again (Phase: calibrate).")
    if built_by and current and _older(built_by, current):
        if rules_since and not _older(built_by, rules_since):
            text += (" This table was built by MotionCal %s, by the same "
                     "table rules as the %s running now: building it again "
                     "from the same readings would change nothing."
                     % (built_by, current))
            return text
        text += (" This table was built by MotionCal %s, older than the %s "
                 "running now" % (built_by, current))
        text += (": MOTIONCAL_PHASE ACTION=REBUILD builds it "
                 "again from the same readings by the current rules, "
                 "without a new calibration." if rebuild else ".")
    return text


def broadband_um(t, along, f_lo, f_hi):
    """RMS displacement (um) of the along-travel acceleration between f_lo
    and f_hi (Hz): Hann-windowed spectrum divided by (2 pi f)^2."""
    a = np.asarray(along, float)
    n = len(a)
    if n < 64:
        return None
    fs = (n - 1) / (t[-1] - t[0])
    w = np.hanning(n)
    spec = np.fft.rfft((a - a.mean()) * w)
    f = np.fft.rfftfreq(n, 1. / fs)
    sel = (f >= f_lo) & (f <= f_hi)
    if not sel.any():
        return None
    # amplitude spectrum -> displacement; Parseval with window power
    disp = np.abs(spec[sel]) / (2 * math.pi * f[sel]) ** 2
    power = 2. * np.sum(disp ** 2) / (np.sum(w ** 2) * n)
    return 1000. * math.sqrt(power)
