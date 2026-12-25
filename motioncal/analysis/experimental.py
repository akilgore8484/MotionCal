"""Experimental analyses (0.30.0). They run in the analysis process, after a
run, from what the run recorded:

* coupling   cross-axis coupling, from the input shaper recordings
* sources    which turning part a vibration comes from, by its spacing along
             the belt ("order analysis"), from the vibrations recordings
* ringing    the measured input shaper check
* bedmap     resonance across the bed and a shaper that copes with the spread
* tune       driver settings ranked by the motor's own vibration
* limits     the speed and acceleration limit test's outcome

Rules of thumb used here (thresholds, sources' spacings) are written out
where they are used. Results are hints for a person to check, not verdicts.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import glob
import math
import os

import numpy as np

from .. import runs

GRAVITY = 9806.65


# ------------------------------------------------------------------ helpers
def _welch_pair(a, b, fs, nper=4096):
    """Auto and cross spectra of two signals, Hann windows overlapping by
    half (numpy only)."""
    nper = min(nper, len(a) // 2 * 2)
    w = np.hanning(nper)
    step = nper // 2
    Saa = Sbb = 0
    Sab = 0
    n = 0
    for i in range(0, len(a) - nper + 1, step):
        A = np.fft.rfft((a[i:i + nper] - a[i:i + nper].mean()) * w)
        B = np.fft.rfft((b[i:i + nper] - b[i:i + nper].mean()) * w)
        Saa = Saa + np.abs(A) ** 2
        Sbb = Sbb + np.abs(B) ** 2
        Sab = Sab + np.conj(A) * B
        n += 1
    f = np.fft.rfftfreq(nper, 1 / fs)
    return f, Saa / n, Sbb / n, Sab / n


def _thin(f, *arrs, fmax=150.0, n=240):
    m = f <= fmax
    idx = np.unique(np.linspace(0, m.sum() - 1, min(n, m.sum())).astype(int))
    return [np.round(f[m][idx], 2).tolist()] + [
        [float(v) for v in np.asarray(x)[m][idx]] for x in arrs]


def _rate(t):
    """Sample rate from the typical spacing of the samples (a recording can
    have gaps where nothing was recorded)."""
    d = np.diff(np.asarray(t, float))
    d = d[d > 0]
    return 1.0 / float(np.median(d)) if len(d) else 0.0


def tilt(xyz):
    """The sensor's tilt from the gravity it feels (roll and pitch only;
    rotation about the vertical cannot be seen in gravity)."""
    g = np.asarray(xyz, float).mean(axis=0)
    n = float(np.linalg.norm(g))
    if n < 0.5 * GRAVITY:
        return None
    return {"toward_x_deg": math.degrees(math.atan2(g[0], g[2])),
            "toward_y_deg": math.degrees(math.atan2(g[1], g[2])),
            "gravity": n}


# ------------------------------------------------------------------ coupling
def coupling(run_dir, band=(15.0, 135.0)):
    """During the X sweep only X is driven (and Y during the Y sweep), so
    motion felt along the other axes is coupling, or a tilted sensor. A tilt
    gives the same ratio at every frequency; mechanical coupling stands out at
    the modes that couple (toolhead rocking, gantry twist). The flat part is
    the 20th percentile of the transfer over the band; a coupled mode is a
    coherent peak standing above it where the driven axis has energy."""
    out = []
    for path in runs._files(run_dir, "shaper_"):
        data = t = xyz = None       # let go of the last one first (0.42.2)
        data, info = runs.load_npz(path)
        ax = info.get("axis")
        if ax not in ("x", "y"):
            continue
        t, xyz = runs.sweep_window(data["t"], data["xyz"], info)
        data = None
        xyz = np.asarray(xyz, float)
        fs = _rate(t)
        i = "xyz".index(ax)
        entry = {"axis": ax, "chip": info.get("chip"), "tilt": tilt(xyz),
                 "to": {}}
        m = None
        for j, other in enumerate("xyz"):
            if j == i:
                continue
            f, Pdd, Poo, Pdo = _welch_pair(xyz[:, i], xyz[:, j], fs)
            H = np.abs(Pdo) / np.maximum(Pdd, 1e-12)
            coh = np.abs(Pdo) ** 2 / np.maximum(Pdd * Poo, 1e-24)
            m = (f >= band[0]) & (f <= band[1])
            flat = float(np.percentile(H[m], 20))
            strong = Pdd[m] > 0.05 * Pdd[m].max()
            excess = np.where(strong & (coh[m] > 0.6), H[m] - flat, 0.0)
            k = int(np.argmax(excess))
            peak = {"freq": float(f[m][k]), "ratio": float(H[m][k]),
                    "excess": float(excess[k]), "coherence": float(coh[m][k])}
            # drawn only where the driven axis has energy: elsewhere the ratio
            # is noise divided by almost nothing
            shown = np.where(Pdd > 0.05 * Pdd[m].max(), H, np.nan)
            ff, hh, cc = _thin(f, shown, coh, fmax=band[1] + 15)
            entry["to"][other] = {"flat": flat,
                                  "flat_deg": math.degrees(math.atan(flat)),
                                  "peak": peak, "freqs": ff, "ratio": hh,
                                  "coherence": cc,
                                  "verdict": coupling_verdict(peak, flat)}
        out.append(entry)
    return out


def coupling_verdict(peak, flat):
    if peak["excess"] >= 0.5:
        return "strong"
    if peak["excess"] >= 0.15:
        return "noticeable"
    if flat >= 0.09:
        return "tilt-like"     # same at every frequency: a mount angle
    return "small"


# ------------------------------------------------------------------ sources
def candidates(period_mm, rotation_distance, pitch=2.0):
    """Known spacings along the belt for a belt drive: the motor's pattern
    (harmonics of its electrical period), the belt teeth meeting the pulley,
    one turn of the pulley. Idlers are not known to MotionCal."""
    c = {}
    if period_mm:
        for h in (1, 2, 3, 4, 6, 8):
            c["motor pattern %dx" % h] = period_mm / h
    c["belt/pulley teeth"] = pitch
    c["belt/pulley teeth 2x"] = pitch / 2
    if rotation_distance:
        for h in (1, 2, 3):
            c["pulley turn%s" % ("" if h == 1 else " %dx" % h)] = rotation_distance / h
    return c


def _seg_psd(t, xyz, c0, c1, fs, nfft=8192):
    m = (t >= c0) & (t <= c1)
    x = np.asarray(xyz, float)[m]
    if len(x) < 256:
        return None, None
    x = x - x.mean(axis=0)
    w = np.hanning(len(x))
    P = sum(np.abs(np.fft.rfft(x[:, k] * w, nfft)) ** 2 for k in range(3))
    return np.fft.rfftfreq(nfft, 1 / fs), P


def sources(run_dir, meta):
    """Each steady-speed segment's spectrum re-drawn against cycles per mm of
    belt instead of Hz. Anything turning with the motion lands on the same
    spacing at every speed and adds up; fixed resonances smear out. Peaks are
    reported with the known part whose spacing matches within 2 %; others as
    "unknown, moves with the belt"."""
    steppers = (meta.get("discovery") or {}).get("steppers") or {}
    kin = (meta.get("discovery") or {}).get("kinematics") or ""

    def cands_of(name):
        st = steppers.get(name) or steppers.get("stepper_x") or {}
        return candidates(st.get("electrical_period_mm"), st.get("rotation_distance"))
    found = {}
    for path in runs._files(run_dir, "vib_"):
        data = t = None             # let go of the last one first (0.42.2)
        data, info = runs.load_npz(path)
        ang = float(info.get("angle", 0))
        c, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
        if "corexy" in kin:
            pair = [abs(c + s), abs(c - s)]
        else:
            pair = [abs(c), abs(s)]
        factors = sorted(pair, reverse=True)
        if factors[1] > 0.1:
            continue        # both motors turn: spacings mix; base angles only
        bf = factors[0]
        # 0.44.0 (I.md 8): the parts of the stepper that turns in this
        # recording's direction (a cartesian Y motor can differ from X)
        cands = cands_of("stepper_x" if pair[0] >= pair[1] else "stepper_y")
        t = np.asarray(data["t"], float)
        fs = _rate(t)
        segs = []
        for sg in info.get("segs") or []:
            cr = sg.get("cruise")
            if not cr:
                continue
            f, P = _seg_psd(t, data["xyz"], cr[0], cr[1], fs)
            if f is not None:
                # every segment has the same frequencies: one copy (0.42.2)
                segs.append((float(sg["speed"]) * bf, segs[0][1] if segs else f, P))
        if not segs:
            continue
        # worked out per recording, so that the spectra of only one are held
        # at a time
        key = (info.get("chip"), info.get("arm") or "", ang)
        found[key] = _sources_of(key, segs, fs, cands)
    return [r for _, r in sorted(found.items(), key=lambda kv: str(kv[0]))]


def _sources_of(key, segs, fs, cands):
    """The result of one recording, from its segments [(belt speed, freqs,
    spectrum)]."""
    chip, arm, ang = key
    q = np.linspace(0.02, 6.0, 3000)
    # 0.44.0 (I.md 8): the candidates' own spacings are on the axis, so that
    # a long one (a pulley turn, 40 mm) is not missed between two points
    extra = [1. / v for v in cands.values() if v and 0.02 <= 1. / v <= 6.0]
    if extra:
        q = np.unique(np.concatenate([q, np.asarray(extra, float)]))
    fmax = min(fs / 2.3, 1200.0)
    acc_q = np.zeros_like(q)
    hits = np.zeros_like(q)
    fgrid = np.linspace(5, fmax, 3000)
    acc_f = np.zeros_like(fgrid)
    for vb, f, P in segs:
        band = (f > 20) & (f < fmax)
        Pn = P / max(np.median(P[band]), 1e-12)
        fq = q * vb
        ok = fq < fmax
        acc_q[ok] += np.interp(fq[ok], f, Pn)
        hits[ok] += 1
        acc_f += np.interp(fgrid, f, Pn)
    oq = np.where(hits > 0, acc_q / np.maximum(hits, 1), 0)
    of = acc_f / len(segs)
    found = []
    base = np.median(oq[oq > 0])
    for k in _peaks(oq, rel=4 * base, n=12):
        p = 1 / q[k]
        best = min(cands.items(), key=lambda kv: abs(kv[1] - p) / kv[1])
        err = abs(best[1] - p) / best[1]
        found.append({"spacing_mm": round(float(p), 4), "strength": round(float(oq[k] / base), 1),
                      "source": best[0] if err < 0.02 else None,
                      "near": [n for n, v in cands.items()
                               if abs(v - p) / v < 0.04 and n != best[0]]})
    fixed = [{"freq": round(float(fgrid[k]), 1),
              "strength": round(float(of[k] / np.median(of)), 1)}
             for k in _peaks(of, rel=3 * np.median(of), n=6, sep=20)]
    qq, oo = _thin(q, oq, fmax=6.0, n=400)
    return {"chip": chip, "phase": arm or None, "angle": ang,
            "found": sorted(found, key=lambda x: -x["strength"]),
            "fixed": sorted(fixed, key=lambda x: -x["strength"]),
            "spacing_axis": qq, "spacing_level": oo,
            "speeds": [round(v, 1) for v, _, _ in segs[::2]],
            "candidates": cands}


def _peaks(y, rel, n=12, sep=5):
    idx = [i for i in range(1, len(y) - 1)
           if y[i] >= y[i - 1] and y[i] > y[i + 1] and y[i] >= rel]
    idx.sort(key=lambda i: -y[i])
    keep = []
    for i in idx:
        if all(abs(i - j) >= sep for j in keep):
            keep.append(i)
        if len(keep) >= n:
            break
    return keep


# ------------------------------------------------------------------ ringing
WINDOW = 0.15


def ringing(run_dir, meta):
    """Ringing left after each stop, the shaper off and each candidate on:
    the acceleration's power in a window after the last commanded motion has
    ended, with the sensor's noise (from the still lead-in) taken off.
    Reported as the share of the unshaped ringing, as an amplitude."""
    files = sorted(glob.glob(os.path.join(run_dir, runs.RAW, "ring_*.npz")))
    if not files:
        return None
    rec = {}
    delay = {}
    for path in files:              # the samples come later, one file at a
        info = runs.load_info(path)     # time (0.42.2)
        ax, cfg = info["axis"], info["config"]
        f = float(cfg.get("freq") or 0)
        delay[ax] = max(delay.get(ax, 0.0), 1.6 / f if f > 0 else 0.0)
        rec.setdefault((ax, info["chip"]), []).append((path, info))
    out = {}
    for (ax, chip), items in rec.items():
        D = delay.get(ax, 0.0) + 0.005
        per = {}
        main_f = []
        for path, info in items:
            data = t = xyz = sig = None
            data, _ = runs.load_npz(path)
            t = np.asarray(data["t"], float)
            xyz = np.asarray(data["xyz"], float)
            i = "xyz".index(ax)
            sig = xyz[:, i] - np.median(xyz[:, i])
            q0, q1 = info["quiet"]
            qm = (t >= q0) & (t <= q1)
            noise = float(np.mean(sig[qm] ** 2)) if qm.sum() > 50 else 0.0
            vals = []
            for e in info["ends"]:
                m = (t >= e + D) & (t <= e + D + WINDOW)
                if m.sum() < 50:
                    continue
                vals.append(max(float(np.mean(sig[m] ** 2)) - noise, 0.0))
                if info["config"]["type"] is None and len(main_f) < 20:
                    seg = sig[m] * np.hanning(m.sum())
                    F = np.abs(np.fft.rfft(seg, 4096))
                    ff = np.fft.rfftfreq(4096, 1 / _rate(t))
                    sel = ff > 10
                    main_f.append(float(ff[sel][np.argmax(F[sel])]))
            k = info["index"]
            p = per.setdefault(k, {"config": info["config"], "rounds": []})
            if vals:
                p["rounds"].append(float(np.mean(vals)))
            p["noise_rms"] = math.sqrt(noise)
        off = [p for p in per.values() if p["config"]["type"] is None]
        if not off or not off[0]["rounds"]:
            continue
        off_p = float(np.mean(off[0]["rounds"]))
        f0 = float(np.median(main_f)) if main_f else None
        rows = []
        for k, p in sorted(per.items()):
            if not p["rounds"]:
                continue
            ratio = [math.sqrt(r / off_p) if off_p > 0 else None for r in p["rounds"]]
            ratio = [r for r in ratio if r is not None]
            mean = float(np.mean(ratio)) if ratio else None
            rms = math.sqrt(float(np.mean(p["rounds"])))
            rows.append({"config": p["config"], "left_pct": None if mean is None else 100 * mean,
                         "spread_pct": 100 * float(np.std(ratio)) if len(ratio) > 1 else None,
                         "ringing_rms": rms,
                         "ringing_um": (rms * math.sqrt(2) / (2 * math.pi * f0) ** 2 * 1000
                                        if f0 else None)})
        cand = [r for r in rows if r["config"]["type"] is not None and r["left_pct"] is not None]
        best = min(cand, key=lambda r: r["left_pct"]) if cand else None
        out.setdefault(ax, {})[chip] = {
            "rows": rows, "ringing_freq": f0, "best": best["config"] if best else None,
            "noise_rms": float(np.mean([p.get("noise_rms", 0) for p in per.values()])),
            "window": [round(D, 3), round(D + WINDOW, 3)],
            "settings": meta.get("ringing")}
    return out


# ------------------------------------------------------------------ bed map
def bed_pick(rows):
    """The bed map's pick from rows sorted by worst_pct: among the types
    MotionCal recommends (0.44.0: never ZV and the like), those within 5 %
    or 1.2 x the best, the one that allows the highest acceleration."""
    from .. import shaper_pick
    rec = [r for r in rows if shaper_pick.recommendable(r["shaper"])] or rows
    if not rec:
        return None
    ok = [r for r in rec if r["worst_pct"] <= max(5.0, rec[0]["worst_pct"] * 1.2)]
    return max(ok, key=lambda r: r["max_accel"]) if ok else rec[0]


def _bed_shapers(kfit, lst, fr, centre, scv, maxf):
    """For each shaper type: the frequency that keeps the worst bed point
    lowest, from the installed code's fit at each grid frequency."""
    rows = []
    for name in kfit.default_shapers():
        grid = np.linspace(min(fr) * 0.8, max(fr) * 1.2, 21)
        if centre:
            grid = np.unique(np.append(grid, centre))

        def worst(f):
            v = []
            for _, cd in lst:
                r = kfit.one(cd, name, float(f), None, scv, maxf)
                v.append((100. * float(r.vibrs), float(r.max_accel), float(r.smoothing)))
            return max(x[0] for x in v), min(x[1] for x in v), max(x[2] for x in v)
        scored = [(f,) + worst(f) for f in grid]
        best = min(scored, key=lambda s: (s[1], -s[2]))
        row = {"shaper": name, "freq": round(float(best[0]), 1),
               "worst_pct": round(best[1], 2), "max_accel": int(best[2] // 100 * 100),
               "smoothing": round(best[3], 4)}
        if centre:
            c = [s for s in scored if abs(s[0] - centre) < 1e-6][0]
            row["centre_tuned_worst_pct"] = round(c[1], 2)
        rows.append(row)
    return rows


def bedmap(run_dir, meta, klipper_path):
    files = sorted(glob.glob(os.path.join(run_dir, runs.RAW, "bedmap*_*.npz")))
    if not files:
        return None
    from . import shaper_fit
    kfit = shaper_fit.KlipperFit(klipper_path or meta.get("klipper_path"))
    scv = ((meta.get("discovery") or {}).get("limits") or {}).get(
        "square_corner_velocity", 5.)
    pts = (meta.get("bedmap") or {}).get("points") or []
    cds = {}
    tops = []
    out = {"points": pts, "axes": {}}
    for path in files:
        data = t = xyz = table = None       # one recording at a time (0.42.2)
        data, info = runs.load_npz(path)
        name = os.path.basename(path)
        idx = int(name[len("bedmap"):].split("_", 1)[0])
        ax, chip = info["axis"], info["chip"]
        t, xyz = runs.sweep_window(data["t"], data["xyz"], info)
        data = None
        # 0.41.0: lost samples must not move the frequency axis (as the
        # input shaper and belt analysis; a complete recording is untouched)
        t, xyz, _cap = runs.sweep_capture(t, xyz, info)
        table = shaper_fit.table(t, xyz)
        t = xyz = None
        cd = kfit.psd_of(table)
        table = None
        if cd is None:
            continue
        freqs = np.asarray(cd.freq_bins, float)
        psd = np.asarray(cd.psd_sum, float)
        pk = shaper_fit.find_peaks(freqs, psd, 5., float(info.get("fmax") or 135.))
        main = max(pk, key=lambda p: p["psd"]) if pk else None
        z = shaper_fit.damping_ratio(freqs, psd, main["freq"]) if main else None
        # 0.44.0 (finding 19): scored on spectra normalised the way
        # SHAPER_CALIBRATE and the Input shaper tab do, after the peaks were
        # read from the raw one
        try:
            cd.normalize_to_frequencies()
        except Exception:
            pass
        tops.append(float(info.get("fmax") or 135.))
        a = out["axes"].setdefault(ax, {}).setdefault(chip, {"points": []})
        a["points"].append({"index": idx, "xy": pts[idx] if idx < len(pts) else None,
                            "freq": main["freq"] if main else None,
                            "damping": z, "peaks": pk[:3]})
        cds.setdefault((ax, chip), []).append((idx, cd))
    for (ax, chip), lst in cds.items():
        a = out["axes"][ax][chip]
        fr = [p["freq"] for p in a["points"] if p["freq"]]
        if not fr:
            continue
        a["min"], a["max"] = min(fr), max(fr)
        centre = next((p["freq"] for p in a["points"] if p["index"] == 0), None)
        a["spread_pct"] = 100 * (max(fr) - min(fr)) / (centre or np.mean(fr))
        # scored up to 1.5 x the sweep's top, as the Input shaper tab does
        # (0.43.1 took half the sample rate)
        maxf = 1.5 * (max(tops) if tops else 135.)
        maxf = min(maxf, max(float(np.max(cd.freq_bins)) for _, cd in lst))
        with kfit.reuse(runs.fit_cache_dir(run_dir)):
            rows = _bed_shapers(kfit, lst, fr, centre, scv, maxf)
        rows.sort(key=lambda r: r["worst_pct"])
        a["shapers"] = rows
        a["scored_to_hz"] = round(maxf, 1)
        a["pick"] = bed_pick(rows)
    return out


# ------------------------------------------------------------------ driver tuning
def tune(run_dir, meta):
    files = sorted(glob.glob(os.path.join(run_dir, runs.RAW, "tune*_*.npz")))
    if not files:
        return None
    out = {}
    for path in files:
        summ, info = runs.motor_file(path)
        g = [r for r in summ["rows"] if r.get("tag") == "grid" and r.get("along_um")]
        if not g:
            continue
        score = float(np.mean([math.log(max(r["along_um"], 1e-3)) for r in g]))
        st = out.setdefault(info["stepper"], {}).setdefault(info["chip"], {})
        c = st.setdefault(int(info["index"]), {"candidate": info["candidate"],
                                               "rounds": [], "um": []})
        c["rounds"].append(score)
        c["um"].append({str(r["speed"]): round(r["along_um"], 3) for r in g})
    res = {}
    for stepper, by_chip in out.items():
        cur = ((meta.get("tune") or {}).get(stepper) or {}).get("current")
        for chip, cands in by_chip.items():
            rows = []
            for k, c in sorted(cands.items()):
                m = float(np.mean(c["rounds"]))
                rows.append({"candidate": c["candidate"], "level_um": math.exp(m),
                             "log": m, "spread": (float(np.std(c["rounds"]))
                                                  if len(c["rounds"]) > 1 else None),
                             "per_speed": c["um"],
                             "current": c["candidate"] == cur})
            rows.sort(key=lambda r: r["log"])
            now = next((r for r in rows if r["current"]), None)
            best = rows[0]
            spreads = [r["spread"] for r in rows if r["spread"] is not None]
            noise = float(np.median(spreads)) if spreads else 0.18
            gain = (1 - math.exp(best["log"] - now["log"])) if now else None
            res.setdefault(stepper, {})[chip] = {
                "rows": rows, "best": best["candidate"], "current": cur,
                "gain_pct": None if gain is None else 100 * gain,
                "clear": bool(now and now["log"] - best["log"] > 2 * max(noise, 0.05)),
                "scatter": noise}
    return res


# ------------------------------------------------------------------ limits
def limits(meta):
    lim = meta.get("limits")
    if not lim:
        return None
    by = {}
    for st in lim.get("stages") or []:
        v = st["speed"]
        b = by.setdefault(v, {"speed": v, "passed": None, "failed": None,
                              "failed_at_start": False, "first": st["accel"]})
        if st["lost"]:
            if b["failed"] is None:
                b["failed"] = st["accel"]
                # 0.44.0 (finding 11): lost already at the first (lowest)
                # acceleration tried at this speed
                b["failed_at_start"] = b["passed"] is None
        elif b["failed"] is None:
            b["passed"] = st["accel"]
    speeds = sorted(by.values(), key=lambda b: b["speed"])
    for b in speeds:
        b.pop("first", None)
    ok, headline = limits_headline(speeds, stopped_early(lim))
    out = {"speeds": speeds, "max_accel_ok": ok, "headline": headline,
           "baseline": lim.get("baseline"), "tolerance_mm": lim.get("tolerance_mm"),
           "stages": lim.get("stages")}
    if lim.get("checked"):
        out["checked"] = lim["checked"]
    return out


def stopped_early(lim):
    """True when the limits test ended before it had tried what it planned
    (R1): a planned speed without a stage, or a speed whose last stage
    passed while higher accelerations were still to come."""
    planned_v = lim.get("speeds") or []
    accels = lim.get("accels") or []
    stages = lim.get("stages") or []
    if not planned_v or not accels:
        return False
    for v in planned_v:
        mine = [st for st in stages if st.get("speed") == v]
        if not mine:
            return True
        if not mine[-1].get("lost") and len(mine) < len(accels):
            return True
    return False


def limits_headline(speeds, stopped=False):
    """(the highest acceleration with no lost steps at EVERY tested speed or
    None, one or two sentences). Built from every tested speed (0.44.0): a
    speed that lost steps at every acceleration tried is named first, and
    then no acceleration is offered."""
    if not speeds:
        return None, "No stage of the limits test was finished."
    start = [b for b in speeds if b.get("failed_at_start")]
    none = [b for b in speeds if b["passed"] is None and not b.get("failed_at_start")]
    if start:
        text = "; ".join("%g mm/s already at %g mm/s²" % (b["speed"], b["failed"])
                         for b in start)
        return None, ("Lost steps at %s, the lowest acceleration tried there. "
                      "No max_accel is offered: test that speed again from a "
                      "lower START_ACCEL, or keep prints below it."
                      % text)
    if none:
        return None, ("No acceleration passed at %s; no max_accel is offered."
                      % ", ".join("%g mm/s" % b["speed"] for b in none))
    ok = min(b["passed"] for b in speeds)
    if stopped:
        return None, ("No lost steps up to %g mm/s² at the speeds tested, but "
                      "the test was stopped early: not every speed and "
                      "acceleration was tried, so no max_accel is offered. Run "
                      "it to the end." % ok)
    lost = [b for b in speeds if b["failed"] is not None]
    if lost:
        low = min(lost, key=lambda b: b["failed"])
        return ok, ("No lost steps up to %g mm/s² at every tested speed; steps "
                    "were lost from %g mm/s² at %g mm/s. One run: repeat it "
                    "before relying on the figure."
                    % (ok, low["failed"], low["speed"]))
    return ok, ("No lost steps up to %g mm/s² at every tested speed, the "
                "highest acceleration tried. The real limit may be higher."
                % ok)


# ------------------------------------------------------------------ StealthChop tuning
def _stealth(meta):
    """What the driver settled on in a StealthChop tuning run (0.40.0); the
    judging lives with the test, in exp_stealth.py."""
    from .. import exp_stealth
    return exp_stealth.analyze(meta)


# ------------------------------------------------------------------ sensorless homing
def _homing(meta):
    """The window found by a sensorless homing tuning run (0.40.0); the
    search and its wording live with the test, in exp_homing.py."""
    from .. import exp_homing
    return exp_homing.analyze(meta)


# ------------------------------------------------------------------ extruder tests
def _extruder(run_dir, meta, tune=False):
    """The extruder motor's vibration against flow, and the extruder driver
    tune (0.40.1); the measuring and judging live with the tests, in
    exp_extruder.py."""
    from .. import exp_extruder
    return (exp_extruder.analyze_tune if tune else
            exp_extruder.analyze_test)(run_dir, meta)


# ------------------------------------------------------------------ all
def _mech(test, run_dir, meta):
    """A check of the Mechanics tab (0.43.0); it lives in motioncal/mech/."""
    if test not in (meta.get("tests") or []):
        return None
    from .. import mech
    return mech.analyze(test, run_dir, meta)


def analyze(run_dir, meta, klipper_path=None):
    out = {}
    errors = []
    for key, fn in (("coupling", lambda: coupling(run_dir)),
                    ("sources", lambda: sources(run_dir, meta)),
                    ("ringing", lambda: ringing(run_dir, meta)),
                    ("bedmap", lambda: bedmap(run_dir, meta, klipper_path)),
                    ("tune", lambda: tune(run_dir, meta)),
                    ("stealth", lambda: _stealth(meta)),
                    ("homing", lambda: _homing(meta)),
                    ("drag", lambda: _mech("drag", run_dir, meta)),
                    ("stepcheck", lambda: _mech("stepcheck", run_dir, meta)),
                    ("zlash", lambda: _mech("zlash", run_dir, meta)),
                    ("extruder", lambda: _extruder(run_dir, meta)),
                    ("exttune", lambda: _extruder(run_dir, meta, True)),
                    ("limits", lambda: limits(meta))):
        try:
            r = fn()
            if r:
                out[key] = r
        except Exception as e:
            import traceback
            errors.append("%s: %s" % (key, e))
            out.setdefault("tracebacks", {})[key] = traceback.format_exc()
    if errors:
        out["errors"] = errors
    if meta.get("temps"):
        out["temps"] = meta["temps"]
    if meta.get("tag"):
        out["tag"] = meta["tag"]
    return out
