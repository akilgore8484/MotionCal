"""Run folders: raw data on disk, analysis, report.

Klipper only measures and saves raw data; everything below runs the same way
inside a background process on the printer and offline on any computer
(tools/motioncal_report.py), so a run can always be re-analysed.

Layout of a run folder:
  meta.json                     printer, drivers, settings, tests, warnings
  raw/accel_<chip>.npz          stationary + motion accelerometer check
  raw/shaper_<axis>_<chip>.npz  sweep recording (axis x, y, a, b)
  raw/shaper_<axis>_<chip>_r<n>.npz  the same sweep again (belt test, run n)
  raw/motor_<stepper>_<chip>.npz  survey recording + stroke table
  results.json, report.html     written by analyze_run()
"""

import json
import math
import os
import re
import time
import zipfile

import numpy as np

from . import __version__
from . import memory
from . import shaper_pick
from .analysis import axesmap, checks, orders, survey

RAW = "raw"


# A run id is a time stamp, with a counter when two start in one second.
# Anything else handed in as a run id (a path, "..") is refused.
RUN_ID = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?\Z")     # \Z: no newline (0.44.0)


def is_run_id(text):
    return bool(text) and bool(RUN_ID.match(str(text)))


def new_run_id(root=None):
    rid = time.strftime("%Y%m%d-%H%M%S")
    if root:
        base, n = rid, 1
        while os.path.exists(os.path.join(root, rid)):
            n += 1
            rid = "%s-%d" % (base, n)
    return rid


def save_npz(path, arrays, info):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    arrays = dict(arrays)
    arrays["info_json"] = np.array(json.dumps(info, default=_json_default))
    tmp = path + ".tmp.npz"
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)


def load_npz(path):
    with np.load(path, allow_pickle=False) as z:
        data = {k: z[k] for k in z.files}
    info = json.loads(str(data.pop("info_json")))
    return data, info


def load_info(path):
    """Only what a recording says about itself, without its samples: the
    analyses look through all files first and then load one recording at a
    time (0.42.2, memory)."""
    with np.load(path, allow_pickle=False) as z:
        return json.loads(str(z["info_json"]))


def _json_default(o):
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (set, tuple)):
        return list(o)
    return str(o)


def clean(o):
    """JSON-safe copy (NaN -> None)."""
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return clean(o.tolist())
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(clean(obj), f, indent=1, default=_json_default)
    os.replace(tmp, path)


def write_text(path, text):
    """Through a temporary file, so a reader never sees half a page and a
    full disk leaves the old file whole (0.44.0, J.md also-noticed)."""
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_json(path):
    with open(path) as f:
        return json.load(f)


# -- analysis ------------------------------------------------------------------
def _files(run_dir, prefix):
    d = os.path.join(run_dir, RAW)
    if not os.path.isdir(d):
        return []
    # 0.44.0 (J.md 9): a recording whose save was cut short is left as
    # <name>.npz.tmp.npz (save_npz); it is no recording
    return sorted(os.path.join(d, f) for f in os.listdir(d)
                  if f.startswith(prefix) and f.endswith(".npz")
                  and not f.endswith(".tmp.npz"))


def _axis_of(path):
    """(axis, sensor) from a recording's file name, <prefix>_<axis>_<sensor>
    [_r<n>].npz, for a message when the file itself cannot be read."""
    name = os.path.basename(path)[:-len(".npz")]
    parts = name.split("_", 2)
    if len(parts) < 3:
        return None, None
    return parts[1], re.sub(r"_r\d+$", "", parts[2])


def _shaper_source(klipper_path):
    from .analysis import shapers
    for p in [klipper_path, "~/klipper", "~/kalico"]:
        if not p:
            continue
        try:
            return shapers.ShaperSource(p), None
        except (FileNotFoundError, Exception) as e:  # noqa: B014
            err = str(e)
    return None, "Klipper shaper definitions not found (%s)" % err


def _spectrum_out(freqs, *series, fmax=200.0):
    sel = freqs <= fmax
    return [freqs[sel]] + [s[sel] for s in series]


def analyze_accel(run_dir, meta):
    out = {}
    cur_maps = {a["name"]: a.get("axes_map") for a in
                (meta.get("discovery") or {}).get("accelerometers", [])}
    for path in _files(run_dir, "accel_"):
        data, info = load_npz(path)
        chip = info["chip"]
        r = {"chip": chip}
        r["stationary"] = checks.stationary(data["st_t"], data["st_xyz"])
        r["health"] = axesmap.health(data["st_t"], data["st_xyz"], still=True)
        if "mv_t" in data and len(data["mv_t"]) > 100:
            r["motion"] = checks.motion(data["mv_t"], data["mv_xyz"],
                                        info.get("moves", []),
                                        cur_maps.get(chip) or "x,y,z")
            r["motion_health"] = axesmap.health(data["mv_t"], data["mv_xyz"])
        out[chip] = r
    return out


def analyze_axes(run_dir, meta):
    out = {}
    cur_maps = {a["name"]: a.get("axes_map") for a in
                (meta.get("discovery") or {}).get("accelerometers", [])}
    for path in _files(run_dir, "axes_"):
        data, info = load_npz(path)
        chip = info["chip"]
        moves = {k: tuple(v) for k, v in info["moves"].items()}
        r = axesmap.analyze(data["t"], data["xyz"], moves, info["accel"],
                            cur_maps.get(chip) or "x,y,z")
        r["health"] = axesmap.health(data["t"], data["xyz"])
        out[chip] = r
    return out


def _current_shaper(meta, axis):
    sh = (meta.get("discovery") or {}).get("input_shaper") or {}
    name = sh.get("shaper_type_%s" % axis) or sh.get("shaper_type")
    # Kalico's smooth shapers keep their frequency under smoother_freq_*.
    # Kalico reads that name first for a smooth type and shaper_freq_* first
    # for the others, each falling back to the other name; a printer.cfg can
    # hold both, the other one left over from an earlier shaper (0.41.0: the
    # run of 2026-12-19 had SMOOTH_MZV with smoother_freq_y 43.0 and a stale
    # shaper_freq_y 58.6, and 58.6 was shown as the setting in use).
    keys = ("shaper_freq_%s", "smoother_freq_%s")
    if str(name or "").lower().startswith("smooth_"):
        keys = keys[::-1]
    freq = sh.get(keys[0] % axis) or sh.get(keys[1] % axis)
    if not name or not freq:
        return None
    return {"shaper": str(name).lower(), "freq": float(freq),
            "damping": sh.get("damping_ratio_%s" % axis)}


def slow_sweep(info):
    """A sentence when the printer held the sweep's acceleration back (0.6.18
    and later record this); None otherwise.

    Runs made with 0.6.18 to 0.21.0 judged this by the total time alone,
    counted from a toolhead clock read before the first move. On a real
    printer that clock is a few hundredths of a second older than the first
    move, so those versions called sweeps slow that were not (a Kalico printer,
    2026-12-19: 0.06 s over on every sweep, while the recordings show the
    frequency on plan to 0.1 Hz from 25 to 134.5 Hz). Such a run is only
    reported when it was over by more than that clock can explain."""
    plan = info.get("plan") or {}
    if not plan.get("slow"):
        return None
    rng = "%g-%g Hz" % (info.get("fmin") or 0., info.get("fmax") or 0.)
    advice = ("Lower the test's acceleration per Hz or its top frequency and "
              "run it again")
    if plan.get("tail_low"):
        return ("the printer held the sweep's acceleration back (%.0f mm/s^2 "
                "where the sweep asked for %.0f), so the top of the %s range "
                "was not swept as planned and peaks there may be artifacts. %s"
                % (plan["tail_low"], plan.get("tail_floor") or 0., rng, advice))
    took, planned = plan.get("took_s") or 0., plan.get("duration_s") or 0.
    if plan.get("check") is None and took - planned < OLD_SLOW_MARGIN:
        return None
    return ("the sweep ran slow (%.2f s, planned %.2f s): the printer held its "
            "acceleration back, so the top of the %s range was not swept "
            "as planned and peaks there may be artifacts. %s"
            % (took, planned, rng, advice))


OLD_SLOW_MARGIN = 0.13     # s: what the start-up clock gap can add at most


def excitation(info):
    """How a resonance test shook the machine. Runs from before 0.6.6 were
    always pulse tests."""
    plan = info.get("plan") or {}
    carrier = bool(plan.get("carrier"))
    return {"mode": plan.get("mode") or ("sweep" if carrier else "pulse"),
            "carrier": carrier,
            "hz_per_sec": info.get("hz_per_sec"),
            "accel_per_hz": info.get("accel_per_hz"),
            "sweeping_accel": plan.get("sweeping_accel") if carrier else None,
            "sweeping_period": plan.get("sweeping_period") if carrier else None,
            "move_speed": plan.get("move_speed"),
            "fmin": info.get("fmin"), "fmax": info.get("fmax"),
            "point": info.get("point")}


def sweep_window(t, xyz, info):
    """The part of a sweep recording made while the sweep ran. Recordings
    from 0.23.0 on carry the sweep's start and end (Klipper's print time,
    as the sample times); older ones are used whole. Klipper's own
    TEST_RESONANCES records only while the test moves, and Wobblescope cuts
    each recording to its sweep, so the quiet lead-in and settle are left
    out here too: on 2026-12-20 they alone moved belt A's main peak from
    69.0 to 67.5 Hz (two near-equal tops) in a Wobblescope recording."""
    w = (info.get("plan") or {}).get("window")
    t = np.asarray(t, float)
    if not w or len(t) < 2:
        return t, xyz
    keep = (t >= float(w[0])) & (t <= float(w[1]))
    if keep.sum() < 1000:
        return t, xyz
    return t[keep], np.asarray(xyz)[keep]


def sweep_capture(t, xyz, info):
    """A sweep recording as the spectrum code should get it, and how it was
    captured (0.41.0). t, xyz: what `sweep_window` gave.

    Returns (t, xyz, capture). The firmware's spectrum code and MotionCal's
    own take the sample rate as samples / time span, so a recording with
    samples missing in the middle read every frequency low. Here such a
    recording comes back with its gaps filled in place and an even time
    axis (analysis/checks.fill_gaps); a recording with nothing to fill
    comes back as the very same arrays.

    capture is None when the sweep was recorded once and nothing at all is
    missing. Otherwise:
      repeated      the test recorded this sweep twice (a serious loss in
                    the first recording)
      kept          1 or 2: which recording is the one stored
      other         what the recording that was not kept lost
      with          the sensors whose first recording lost samples, when
                    this sensor's own was fine and its second is used all
                    the same (so that all are analysed from one sweep)
      not_repeated  why a serious loss was not followed by a second
                    recording, when that happened
      lost          what this recording lost (sensors.sweep_loss), or None
      filled        {filled, hidden, rate, rate_before} when the gaps were
                    filled for the analysis
      note          the plain line for the user, when there is one"""
    from . import sensors
    cap = dict(info.get("capture") or {})
    stored = cap.get("lost") or {}
    plan = info.get("plan") or {}
    try:
        tm = checks.timing(t)
        lost = sensors.sweep_loss(
            t, window=plan.get("window"), fmin=info.get("fmin"),
            hz_per_sec=info.get("hz_per_sec"), fmax=info.get("fmax"),
            errors=stored.get("errors"), overflows=stored.get("overflows"))
        t2, xyz2, filled = checks.fill_gaps(t, xyz, tm)
    except Exception:           # a recording this cannot read: as before
        return t, xyz, (cap or None)
    if lost is None and not cap:
        return t, xyz, None
    cap.setdefault("repeated", False)
    cap.setdefault("kept", 1)
    cap["lost"] = lost
    if filled:
        cap["filled"] = filled
    return t2, xyz2, cap


def capture_notes(caps):
    """The lines for the user from [(label or None, capture)]."""
    from . import sensors
    out = []
    for label, cap in caps:
        note = sensors.capture_note(cap, label)
        if note:
            out.append(note)
        note = sensors.overflow_note(cap, label)    # many driver overflows
        if note:
            out.append(note)
    return out


def _note_belt_captures(r, runs_a, runs_b):
    """The same for a belt result, which has one recording per belt and
    run: r["captures"] = [capture + {"belt": "A"/"B", "run": n}] for the
    recordings that have something to say, r["capture_notes"] the lines."""
    caps = []
    for name, recs in (("A", runs_a), ("B", runs_b)):
        for n, x in enumerate(recs):
            cap = x[3].get("_capture")
            if cap is None:
                continue
            run = int(x[3].get("_repeat") or n + 1)     # 0.44.1: its number
            label = "belt %s%s" % (name, ", run %d" % run
                                   if len(recs) > 1 else "")
            caps.append((label, dict(cap, belt=name, run=run)))
    if caps:
        r["captures"] = [c for _, c in caps]
        notes = capture_notes(caps)
        if notes:
            r["capture_notes"] = notes


def _repeat_of(info, path):
    """A belt recording's repeat number: as it says itself, else from its
    file name (<prefix>_<axis>_<sensor>_r<n>.npz; no suffix is run 1)."""
    try:
        k = int(info.get("repeat"))
        if k >= 1:
            return k
    except (TypeError, ValueError):
        pass
    m = re.search(r"_r(\d+)\.npz$", os.path.basename(path))
    return int(m.group(1)) if m else 1


SWEEP_KEYS = ("mode", "carrier", "hz_per_sec", "accel_per_hz", "fmin", "fmax",
              "sweeping_accel", "sweeping_period")


def _sweep_key(info):
    """What makes two belt recordings comparable: how they were swept and
    where (0.44.1). Numbers to 3 decimals, the test point to 1 mm."""
    ex = excitation(info)
    key = []
    for k in SWEEP_KEYS:
        v = ex.get(k)
        key.append(round(float(v), 3) if isinstance(v, (int, float))
                   and not isinstance(v, bool) else v)
    return tuple(key)


POINT_SAME_MM = 1.0     # two belt recordings' test points this close: one point


def _point_of(info):
    pt = excitation(info).get("point")
    try:
        return tuple(float(c) for c in pt) if pt else None
    except (TypeError, ValueError):
        return None


def _same_point(p, q):
    if p is None or q is None:
        return p is q
    return len(p) == len(q) and all(abs(a - b) <= POINT_SAME_MM
                                    for a, b in zip(p, q))


def _same_sweeps(runs_a, runs_b):
    """0.44.1 (BELT-03): the recordings of one sensor as combine() should get
    them: each with its repeat number in info["_repeat"], in repeat order,
    and only those made with the sweep settings most of them share (ties:
    belt A's first run's). Returns (runs_a, runs_b, notes, dropped): a
    recording made otherwise is left out and named (dropped: {"A"/"B":
    {number: why}}, for combine's note). When one belt has no recording
    made with those settings, both lists come back empty: the two belts
    cannot be compared."""
    allr = [("A", x) for x in runs_a] + [("B", x) for x in runs_b]
    for name, x in allr:
        if not x[3].get("_repeat"):
            x[3]["_repeat"] = _repeat_of(x[3], "")
    # groups of like recordings: the same settings, the test point within
    # POINT_SAME_MM (a tolerance, not a rounding: 150.4 and 150.6 mm are
    # one point)
    groups = []         # [settings, point, [indices]]
    which = []
    for i, (_, x) in enumerate(allr):
        k, pt = _sweep_key(x[3]), _point_of(x[3])
        for g, (gk, gp, members) in enumerate(groups):
            if gk == k and _same_point(gp, pt):
                members.append(i)
                which.append(g)
                break
        else:
            groups.append((k, pt, [i]))
            which.append(len(groups) - 1)
    # the most recordings; ties: the group of belt A's first run
    ref = max(range(len(groups)), key=lambda g: (len(groups[g][2]),
                                                 g == which[0]))
    keep_a, keep_b, notes = [], [], []
    dropped = {"A": {}, "B": {}}
    for (name, x), g in zip(allr, which):
        if g == ref:
            (keep_a if name == "A" else keep_b).append(x)
        else:
            dropped[name][x[3]["_repeat"]] = ("recorded with other sweep "
                                             "settings than the rest")
            notes.append("run %d of belt %s was recorded with other sweep "
                         "settings than the rest and was left out"
                         % (x[3]["_repeat"], name))
    if not keep_a or not keep_b:
        return [], [], notes, dropped
    order = lambda recs: sorted(recs, key=lambda x: x[3]["_repeat"])
    return order(keep_a), order(keep_b), notes, dropped


def _note_different_sweeps(by_chip):
    """Belt results of several sensors, {sensor: result}: were they
    analysed from the same sweeps? After a sweep was recorded twice each
    sensor keeps the recording that lost less, unless the second is
    complete for all of them; so one sensor's result can come from the
    first recording of a sweep and another's from the second. Then every
    result of the run gets `different_sweeps` = True (absent otherwise, and
    in every result before 0.41.0), for the comparison between the sensors
    (analysis/belts.sensors), which must then not speak of "the same
    motion". Read from `captures`: a recording without one is the first."""
    kept = {}
    for chip, r in by_chip.items():
        kept[chip] = {(c.get("belt"), c.get("run")): c.get("kept") or 1
                      for c in (r or {}).get("captures") or []}
    for chip, mine in kept.items():
        for other, theirs in kept.items():
            if other != chip and any(
                    mine.get(k, 1) != theirs.get(k, 1)
                    for k in set(mine) | set(theirs)):
                by_chip[chip]["different_sweeps"] = True


def _note_capture(entry, t, xyz, cap):
    """Put what `sweep_capture` found into one input shaper result and hand
    the recording on. Nothing is added for a recording without loss, so
    its result has the fields it always had."""
    if cap is not None:
        entry["capture"] = cap
        notes = capture_notes([(None, cap)])
        if notes:
            entry["capture_notes"] = notes
        if cap.get("filled"):
            # the sensor's rate, not samples / time span across the gaps
            entry["rate"] = dict(entry["rate"], rate=cap["filled"]["rate"])
    return t, xyz


def analyze_shapers(run_dir, meta, klipper_path):
    from .analysis import shaper_fit
    out = {"tests": [], "error": None}
    try:
        kfit = shaper_fit.KlipperFit(klipper_path or meta.get("klipper_path"))
    except Exception as e:
        kfit = None
        out["error"] = "Klipper's shaper_calibrate not available: %s" % e
    if kfit is None:
        return _analyze_shapers(run_dir, meta, kfit, out)
    with kfit.reuse(fit_cache_dir(run_dir)):
        return _analyze_shapers(run_dir, meta, kfit, out)


def fit_cache_dir(run_dir):
    """<data folder>/cache, beside runs/ (see shaper_fit.FitCache)."""
    return os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(run_dir.rstrip("/")))), "cache")


def _analyze_shapers(run_dir, meta, kfit, out):
    from .analysis import shaper_fit
    scv = ((meta.get("discovery") or {}).get("limits") or {}).get(
        "square_corner_velocity", 5.)
    pacc = ((meta.get("discovery") or {}).get("limits") or {}).get("max_accel")
    pacc = float(pacc) if pacc else None
    # R3 5: [resonance_tester] max_smoothing, where the run recorded it (the
    # "What SHAPER_CALIBRATE would pick" row uses it as the command does)
    rt = (meta.get("discovery") or {}).get("resonance_tester")
    stock_smoothing = shaper_fit.STOCK_UNKNOWN
    if isinstance(rt, dict) and "max_smoothing" in rt:
        try:
            stock_smoothing = float(rt["max_smoothing"]) \
                if rt["max_smoothing"] not in (None, "") else None
        except (TypeError, ValueError):
            stock_smoothing = shaper_fit.STOCK_UNKNOWN
    recs = {}
    fits = {}             # per axis: each sensor's spectrum and fit (0.41.0)
    # 0.42.2: a recording is dropped as soon as its spectrum is made; the
    # search for the shapers needs the memory more
    def one(path):
        """One recording (0.44.0: its own errors stay with it)."""
        data = t = xyz = table = None
        memory.give_back()      # before the next one is read (0.42.4)
        data, info = load_npz(path)
        axis = info["axis"]
        if axis not in ("x", "y"):
            return                      # belt paths: analyze_belts
        t, xyz = sweep_window(data["t"], data["xyz"], info)
        data = None
        entry = {"axis": axis, "chip": info["chip"],
                 "rate": checks.sample_rate_stats(t),
                 "health": axesmap.health(t, xyz),
                 "sweep": [info.get("fmin"), info.get("fmax")],
                 "excitation": excitation(info)}
        # 0.41.0: lost samples must not move the frequency axis (GAPS)
        t, xyz = _note_capture(entry, *sweep_capture(t, xyz, info))
        if kfit is None:
            out["tests"].append(entry)
            return
        # Klipper's data from all three axes (psd_sum), as SHAPER_CALIBRATE
        table = shaper_fit.table(t, xyz)
        t = xyz = None
        cd = kfit.psd_of(table)
        table = None
        if cd is None:
            entry["error"] = "recording too short"
            out["tests"].append(entry)
            return
        r = shaper_fit.fit(kfit, cd, sweep_max=float(info.get("fmax") or 135.),
                           scv=scv, printer_accel=pacc,
                           stock_smoothing=stock_smoothing)
        for o in r["options"]:
            # 0.44.0: drawn with the damping the row is built and saved with
            o["response"] = shaper_fit.response(
                kfit, o["shaper"], o["freq"], r["freqs"],
                None if o.get("stock") else r["design_damping"])
        cur = _current_shaper(meta, axis)
        if cur:
            sc = shaper_fit.score_shaper(kfit, cd, cur["shaper"], cur["freq"],
                                         cur.get("damping"), scv,
                                         max_freq=r["max_freq"])
            if sc:
                sc.pop("response_freqs", None)
                sc.pop("response", None)
                cur.update(sc)
                cur["response"] = shaper_fit.response(
                    kfit, cur["shaper"], cur["freq"], r["freqs"],
                    cur.get("damping"))
                # 0.41.0: the same figures of MotionCal's own as the rows
                shaper_fit.score_current(kfit, r, cur)
        rec = r["recommended"]
        rec_resp = shaper_fit.response(kfit, rec["shaper"], rec["freq"],
                                       r["freqs"], r["design_damping"])
        entry.update(freqs=r["freqs"], psd=r["psd"], psd_xyz=r["psd_xyz"],
                     peaks=r["peaks"], damping=r["damping"],
                     # 0.41.0: "damping" has the spectrum's own line width
                     # taken out; damping_raw is the plain half-height value
                     # that earlier versions stored as "damping"
                     damping_raw=r.get("damping_raw"),
                     damping_detail=r.get("damping_detail"),
                     main_peak=(r.get("main_peak") or {}).get("freq"),
                     at_peak=r.get("at_peak"),
                     design_damping=r["design_damping"], recommended=rec,
                     recommended_response=rec_resp, shapers=r["shapers"],
                     profiles=r["profiles"], excluded=r["excluded"],
                     options=r["options"], recommend=r.get("recommend"),
                     printer_accel=r["printer_accel"],
                     warnings=list(r["warnings"]) + [w for w in [slow_sweep(info)] if w],
                     curves=r["curves"],
                     search_end=r["search_end"], max_freq=r["max_freq"],
                     fitted_by=r.get("fitted_by"), current=cur,
                     # "share" or "score": what vibrations_pct is (0.41.0)
                     figure=r.get("figure"))
        # 0.41.0, third round: only there where the rows are judged over all
        # resonances (the firmware's figure is a score), and only when it
        # could not be told what that figure is
        for k in ("after_corner", "figure_unknown", "untrusted"):
            if r.get(k):
                entry[k] = r[k]
        shaper_fit.keep_current(entry)
        # the config lines are for MotionCal's recommended row (0.40.2), not
        # for the firmware's own pick when the two differ; 0.44.0: none where
        # nothing is recommended (finding 12, H5)
        entry["snippet"] = None if (r.get("recommend") or {}).get(
            "no_recommendation") else shaper_fit.snippet(
            axis, shaper_fit.recommended_row(entry) or rec, r["design_damping"],
            shaper_pick.damping_bound(entry))
        from .analysis import hints
        entry["hints"] = [h for h in [hints.damping(r["damping"]),
                                      hints.peak_level(max(r["psd"])
                                                       if len(r["psd"]) else None)]
                          if h] + hints.peaks(
                              [p for p in r["peaks"]
                               if not p.get("above_sweep")
                               and not p.get("at_sweep_end")], axis) \
            + hints.shape(r["freqs"], r["psd"], [
                p for p in r["peaks"] if not p.get("above_sweep")
                and not p.get("at_sweep_end")])       # 0.42.0
        recs.setdefault(axis, []).append(entry)
        fits.setdefault(axis, []).append({"chip": info["chip"], "cd": cd,
                                          "fit": r})
        out["tests"].append(entry)
    for path in _files(run_dir, "shaper_"):
        try:
            one(path)
        except shaper_fit.CompatError:
            raise
        except Exception as e:
            # 0.44.0 (H.md 6): one bad recording no longer loses the
            # whole input shaper part; the others are kept
            ax, chip = _axis_of(path)
            if ax not in ("x", "y"):
                continue                  # belt paths: analyze_belts
            out["tests"].append({
                "axis": ax, "chip": chip,
                "file": os.path.basename(path),
                "error": "this recording could not be analysed: %s" % (
                    str(e) or type(e).__name__)})
    # 0.41.0: one answer per axis when two sensors recorded it. Only then is
    # there a "both" key; a run with one sensor per axis is stored as before.
    for axis, fs in fits.items():
        if len(fs) < 2:
            continue
        try:
            b = shaper_fit.combine(kfit, fs, scv=scv, printer_accel=pacc,
                                   current=_current_shaper(meta, axis))
        except Exception as e:
            out.setdefault("both_errors", {})[axis] = str(e)
            continue
        if b:
            b.update(axis=axis, chip="both", chips=[f["chip"] for f in fs],
                     snippet=shaper_fit.snippet(
                         axis, shaper_fit.recommended_row(b) or b["recommended"],
                         b["design_damping"], shaper_pick.damping_bound(b)))
            out.setdefault("both", {})[axis] = b
    out["agreement"] = {}
    for axis, es in recs.items():
        # the main peak of each chip (before 0.41.0 this took each chip's
        # lowest-frequency peak, which is not always the main one)
        mp = [e["main_peak"] for e in es if e.get("main_peak")]
        if len(mp) > 1:
            out["agreement"][axis] = max(mp) - min(mp)
    # 0.42.1: no recommendation from a Pulse recording of an axis that stuck
    from . import tips
    tips.mark_untrusted(out, tips.is_corexy(meta))
    return out


def _directional(belts, r, runs_a, runs_b, fmin, fmax):
    """0.45.0: the belts' match along each sweep's own diagonal, from the
    same runs as the main comparison: its repeat_ids, the belts' mean curves
    where it used them, else the first common pair (runs that disagree), or
    the flat run a "No usable signal" result comes from.
    Both belts are read on one grid (belt A's bins inside both recordings'
    ranges and the sweep), so two recordings with different bins still
    compare like for like. No common run: similarity None and a reason.
    runs_a / runs_b: (freqs, total, along, info) as analyze_belts keeps
    them. Shown only; nothing in the rating reads it."""
    def none(why):
        return {"similarity": None, "reason": why, "runs": [], "basis": None,
                "freqs": [], "psd_a": [], "psd_b": [], "range_hz": None}
    if "repeat_ids" not in r:
        return none("the two belts were swept with different settings")
    ids = [int(k) for k in r.get("repeat_ids") or []]
    if not ids:
        return none("no run of belt A has a partner run of belt B")
    st = r.get("stability")
    basis = "first_pair" if isinstance(st, dict) and not st.get("stable") \
        else "mean"
    if basis == "first_pair":
        ids = ids[:1]
    if r.get("flat_run") is not None:
        # a flat run: the result (No usable signal) is that run's alone
        ids, basis = [int(r["flat_run"])], "flat_run"
    pick = lambda recs, k: next((x for x in recs if x[3].get("_repeat") == k),
                                None)
    ra = [pick(runs_a, k) for k in ids]
    rb = [pick(runs_b, k) for k in ids]
    if any(x is None for x in ra + rb):
        return none("no run of belt A has a partner run of belt B")
    fs = [np.asarray(x[0], float) for x in ra + rb]
    lo = max([float(fmin)] + [float(f[0]) for f in fs])
    hi = min([float(fmax)] + [float(f[-1]) for f in fs])
    grid = fs[0][(fs[0] >= lo) & (fs[0] <= hi)]
    if len(grid) < 3:
        return none("the two belts' recordings share too little of the sweep")
    on = lambda x: np.interp(grid, np.asarray(x[0], float),
                             np.asarray(x[2], float))
    pa = np.mean([on(x) for x in ra], axis=0)
    pb = np.mean([on(x) for x in rb], axis=0)
    return {"similarity": belts.similarity(pa, pb), "reason": None,
            "runs": ids, "basis": basis, "freqs": grid, "psd_a": pa,
            "psd_b": pb, "range_hz": [round(float(grid[0]), 2),
                                      round(float(grid[-1]), 2)]}


def analyze_belts(run_dir, meta, klipper_path=None):
    from .analysis import belts, spectrum
    from .analysis import shaper_fit
    kfit = None
    try:
        kfit = shaper_fit.KlipperFit(klipper_path or meta.get("klipper_path"))
    except Exception:
        kfit = None
    by = {}
    for path in _files(run_dir, "shaper_"):
        info = load_info(path)          # one recording at a time (0.42.2)
        if info["axis"] in ("a", "b"):
            by.setdefault(info["chip"], {}).setdefault(info["axis"], []).append(
                (_repeat_of(info, path), path, info))
    out = {}
    for chip, d in by.items():
        if "a" not in d or "b" not in d:
            continue
        # Sweep file "a" is the +X+Y diagonal and "b" is +X-Y. Belt labels
        # follow Wobblescope and Shake&Tune: belt A = +X-Y, belt B = +X+Y.
        # A belt swept more than once has one recording per run.
        spectra = {}
        method = "klipper"
        for k, recs in d.items():
            u = np.array((1., 1., 0.) if k == "a" else (1., -1., 0.)) / math.sqrt(2)
            for rep, path, info in sorted(recs, key=lambda x: x[0]):
                info["_repeat"] = rep       # 0.44.1: paired by this number
                data = t = xyz = table = None
                memory.give_back()      # before the next one is read (0.42.4)
                data, _ = load_npz(path)
                t, xyz = sweep_window(data["t"], data["xyz"], info)
                data = None
                # 0.41.0: lost samples must not move the frequency axis (GAPS)
                t, xyz, info["_capture"] = sweep_capture(t, xyz, info)
                xyz = np.asarray(xyz, float)
                rate = (len(t) - 1) / (t[-1] - t[0])
                on_path = xyz @ u
                table = shaper_fit.table(t, xyz)
                t = xyz = None
                cd = None
                if kfit is not None:
                    try:    # Klipper's own spectrum, as TEST_RESONANCES tools use
                        cd = kfit.psd_of(table)
                        nfft = 2 * (len(cd.freq_bins) - 1)
                        f = np.asarray(cd.freq_bins, float)
                        total = np.asarray(cd.psd_sum, float)
                        along = np.asarray(kfit.cal._psd(on_path, rate, nfft)[1],
                                           float)
                    except Exception:
                        cd = None
                if cd is None:
                    method = "motioncal"
                    f, along = spectrum.welch_psd(on_path, rate, window_seconds=.6)
                    total = sum(spectrum.welch_psd(table[:, 1 + i], rate,
                                                   window_seconds=.6)[1]
                                for i in range(3))
                table = on_path = None
                spectra.setdefault(k, []).append((f, total, along, info))
        runs_a, runs_b = spectra["b"], spectra["a"]     # belt A, belt B
        # 0.44.1 (BELT-03): the runs are paired by their own repeat numbers,
        # and only recordings made with the same sweep settings are compared
        all_a, all_b = runs_a, runs_b
        runs_a, runs_b, odd, dropped = _same_sweeps(runs_a, runs_b)
        if not runs_a:
            # the two belts were swept differently: shown, not rated
            runs_a, runs_b = all_a[:1], all_b[:1]
            ia = runs_a[0][3]
            fmin = float(ia.get("fmin") or 5.)
            fmax = float(ia.get("fmax") or 135.)
            r = belts.incomplete(
                runs_a[0][:2], runs_b[0][:2], fmin, fmax,
                "No rating: belt A and belt B were swept with different "
                "settings, so the two belts cannot be compared like for "
                "like. Run the test again.")
            odd = []
        else:
            ia = runs_a[0][3]
            fmin = float(ia.get("fmin") or 5.)
            fmax = float(ia.get("fmax") or 135.)
            r = belts.combine([(x[0], x[1]) for x in runs_a],
                              [(x[0], x[1]) for x in runs_b], fmin=fmin,
                              fmax=fmax,
                              ids_a=[x[3]["_repeat"] for x in runs_a],
                              ids_b=[x[3]["_repeat"] for x in runs_b],
                              dropped=dropped)
        r["labels"] = {"a": "+X-Y", "b": "+X+Y"}
        from .analysis import hints
        top = max(float(np.max(r["psd_a"])), float(np.max(r["psd_b"]))) \
            if len(r.get("psd_a", [])) else None
        r["hints"] = ([h for h in [hints.peak_level(top)] if h] +
                      (hints.belt_peaks(r) if r.get("health") is not None
                       else []))
        slow = []
        for name, recs in (("A", runs_a), ("B", runs_b)):
            for n, x in enumerate(recs):
                w = slow_sweep(x[3])
                if w:
                    slow.append("belt %s%s: %s" % (
                        name, ", run %d" % x[3]["_repeat"] if len(recs) > 1
                        else "", w))
        # a recording left out for its settings is said once: in left_out
        # where its partner run was left out with it, else here
        lo = r.get("left_out") or ""
        odd = [n for n in odd if n.split(" was recorded", 1)[0] + " was left "
               "out:" not in lo]
        r["notes"] = odd + slow + list(r.get("notes") or [])
        _note_belt_captures(r, runs_a, runs_b)
        r["spectrum"] = method
        r["sweep"] = excitation(ia)
        if not r["sweep"].get("point"):     # recordings before 0.23.0
            pt = meta.get("belt_center") or meta.get("center")
            r["sweep"]["point"] = [round(float(c), 1) for c in pt] if pt else None
        r["directional"] = _directional(belts, r, runs_a, runs_b, fmin, fmax)
        out[chip] = r
    _note_different_sweeps(out)     # 0.41.0: two sensors after a repeat
    return out


def analyze_sweep_maps(run_dir, meta):
    """The sweep map of every recorded sweep (input shaper X/Y and the belt
    sweeps), keyed 'axis|chip|repeat' (analysis/sweepmap.py). Each is the
    part of the recording that the analysis used (`sweep_window`). A
    picture only: nothing is judged from it."""
    from .analysis import sweepmap
    out = {}
    for path in _files(run_dir, "shaper_"):
        data = t = xyz = None       # let go of the last one first (0.42.2)
        data, info = load_npz(path)
        t, xyz = sweep_window(data["t"], data["xyz"], info)
        data = None
        m = sweepmap.compute(t, xyz, info.get("fmax"))
        if m is None:
            continue
        rep = int(info.get("repeat") or 1)
        m.update(chip=info["chip"], axis=info["axis"], repeat=rep,
                 fmin=info.get("fmin"), fmax=info.get("fmax"),
                 hz_per_sec=info.get("hz_per_sec"))
        out[sweepmap.key(info["axis"], info["chip"], rep)] = m
    return out


def analyze_vibrations(run_dir, meta):
    from .analysis import vibrations
    groups = {}
    for path in _files(run_dir, "vib_"):
        info = load_info(path)
        key = (info["chip"], info.get("arm") or "")
        g = groups.setdefault(key, {"kin": info.get("kinematics"), "paths": []})
        g["paths"].append(path)
    out = {}
    # 0.42.2: one sensor at a time, the samples as they were stored (the
    # analysis works in double precision either way)
    for (chip, arm), g in groups.items():
        passes = []
        for path in g["paths"]:
            data, info = load_npz(path)
            t = np.asarray(data["t"], float)
            for seg in info.get("segs", []):
                c0, c1 = seg["cruise"]
                tt, xx = vibrations.segment(t, data["xyz"], c0, c1)
                if len(tt) > 64:
                    passes.append({"angle": info["angle"],
                                   "speed": seg["speed"], "t": tt, "xyz": xx})
            data = t = None
        r = vibrations.analyze(g["kin"], passes)
        passes = None
        out.setdefault(chip, {})[arm or "single"] = r
    return out


def motor_file(path, min_um=survey.MIN_UM):
    """Order analysis of one motor-survey recording (also used by driver
    tuning, whose recordings have the same form)."""
    data, info = load_npz(path)
    offs = list(data["offsets"]) + [len(data["t"])]
    strokes = []
    for i, g in enumerate(info["groups"]):
        a, b = int(offs[i]), int(offs[i + 1])
        if g.get("skipped"):
            for sgn in (1, -1):
                strokes.append({"speed": g["speed"], "sign": sgn, "ok": False,
                                "tag": g.get("tag", "grid"),
                                "reason": g["skipped"]})
            continue
        for sgn in g["signs"]:
            r = orders.analyze_stroke(
                data["t"][a:b], data["xyz"][a:b], data["mcu"][a:b],
                step_dist=info["step_dist"], period_steps=info["period_steps"],
                u_xy=info["u"], speed=g["speed"], sign=sgn,
                phase_offset=info.get("phase_offset") or 0)
            r["tag"] = g.get("tag", "grid")
            strokes.append(r)
    summ = survey.summarize_motor(strokes, min_um=min_um)
    summ.update(chip=info["chip"], stepper=info["stepper"], u=info["u"],
                period_mm=info["period_steps"] * info["step_dist"],
                accel=info.get("accel"), strokes=strokes,
                phase_correction_active=info.get("phase_correction_active"))
    return summ, info


def analyze_motors(run_dir, meta, min_um=survey.MIN_UM):
    out = {}
    for path in _files(run_dir, "motor_"):
        summ, info = motor_file(path, min_um)
        out.setdefault(info["stepper"], {})[info["chip"]] = summ
    # primary chip per motor: the one that sees the motor best
    for stepper, by_chip in out.items():
        def score(s):
            vals = [r["snr"] for r in s["rows"] if r.get("snr")]
            return float(np.median(vals)) if vals else 0.0
        best = max(by_chip, key=lambda c: score(by_chip[c]))
        for c, s in by_chip.items():
            s["primary"] = (c == best)
    return out


def analyze_run(run_dir, klipper_path=None, write=True):
    meta = read_json(os.path.join(run_dir, "meta.json"))
    results = {"run_id": meta.get("run_id"), "analyzed": time.time(),
               "analysis_version": __version__}
    errors = []
    for key, fn, args in (("accel", analyze_accel, ()),
                          ("axes", analyze_axes, ()),
                          ("shaper", analyze_shapers, (klipper_path,)),
                          ("belts", analyze_belts, (klipper_path,)),
                          ("vibrations", analyze_vibrations, ()),
                          ("motors", analyze_motors, ())):
        try:
            results[key] = fn(run_dir, meta, *args)
        except Exception as e:      # one failing part must not lose the rest
            import traceback
            errors.append("%s: %s" % (key, e))
            results[key] = None
            results.setdefault("tracebacks", {})[key] = traceback.format_exc()
    results["errors"] = errors
    try:        # several sensors on the same belt runs: do they agree?
        from .analysis import belts as _belts
        results["belts_sensors"] = _belts.sensors(results.get("belts") or {})
    except Exception as e:
        errors.append("belts_sensors: %s" % e)
        results["belts_sensors"] = None
    try:        # a picture of every recorded sweep (0.41.0)
        results["sweep_maps"] = analyze_sweep_maps(run_dir, meta)
    except Exception as e:
        errors.append("sweep_maps: %s" % e)
        results["sweep_maps"] = None
    try:        # experimental analyses (0.30.0)
        from .analysis import experimental
        results["experimental"] = experimental.analyze(run_dir, meta, klipper_path)
    except Exception as e:
        errors.append("experimental: %s" % e)
        results["experimental"] = None
    results["previous"] = previous_results(run_dir, results)
    try:        # tips from several tests together (0.42.0)
        from . import tips
        results.update(tips.make(run_dir, meta, results))
    except Exception as e:
        errors.append("tips: %s" % e)
    results["summary"] = summary_lines(meta, results)
    if write:
        write_json(os.path.join(run_dir, "results.json"), results)
        from . import report
        html = report.render(meta, clean(results))
        write_text(os.path.join(run_dir, "report.html"), html)
    return results


def previous_results(run_dir, results):
    """For each test in this run, the newest earlier run that has it: what
    the report compares against ("before")."""
    root = os.path.dirname(os.path.abspath(run_dir.rstrip("/")))
    me = os.path.basename(run_dir.rstrip("/"))
    try:
        names = sorted(n for n in os.listdir(root) if n < me)
    except OSError:
        return {}
    want = [k for k in ("shaper", "belts", "vibrations", "motors", "axes")
            if results.get(k) and (results[k].get("tests") if k == "shaper"
                                   else True)]
    out = {}
    for n in reversed(names):
        path = os.path.join(root, n, "results.json")
        if not os.path.exists(path):
            continue
        old = None                  # one earlier result at a time (0.42.2)
        try:
            old = read_json(path)
        except Exception:
            continue
        for k in want:
            if k in out or not old.get(k):
                continue
            if k == "shaper" and not old[k].get("tests"):
                continue
            out[k] = {"run_id": old.get("run_id") or n, "data": old[k]}
        if len(out) == len(want):
            break
    return out


def experimental_lines(exp):
    lines = []
    for ax, by in ((exp or {}).get("ringing") or {}).items():
        for chip, r in by.items():
            parts = ["%s %.1f %%" % (row["config"]["name"], row["left_pct"])
                     for row in r["rows"] if row["config"]["type"] and
                     row.get("left_pct") is not None]
            if parts:
                lines.append("Ringing check %s (%s): ringing left vs shaper off: %s"
                             % (ax.upper(), chip, ", ".join(parts)))
    for ax, by in ((exp or {}).get("bedmap") or {}).get("axes", {}).items():
        for chip, a in by.items():
            if a.get("min"):
                pk = a.get("pick") or {}
                lines.append("Bed map %s (%s): %.1f-%.1f Hz across the bed "
                             "(spread %.0f %%); copes best: %s %.1f Hz, worst spot "
                             "%.1f %%" % (ax.upper(), chip, a["min"], a["max"],
                                          a["spread_pct"], pk.get("shaper"),
                                          pk.get("freq") or 0, pk.get("worst_pct") or 0))
    for stepper, by in ((exp or {}).get("tune") or {}).items():
        for chip, r in by.items():
            b = r["best"]
            lines.append("Driver tuning %s (%s): quietest toff %d hstrt %d hend %d"
                         "%s" % (stepper, chip, b["toff"], b["hstrt"], b["hend"],
                                 ", %.0f %% less motor vibration than now%s" % (
                                     r["gain_pct"], "" if r["clear"] else
                                     " (within the scatter: not a clear win)")
                                 if r.get("gain_pct") is not None else ""))
    if (exp or {}).get("stealth"):
        from . import exp_stealth
        lines.extend(exp_stealth.summary_lines(exp))
    if (exp or {}).get("homing"):
        from . import exp_homing
        lines.extend(exp_homing.summary_lines(exp))
    if any((exp or {}).get(k) for k in ("drag", "stepcheck", "zlash")):
        from . import mech      # Mechanics tab (0.43.0)
        lines.extend(mech.summary_lines(exp))
    if (exp or {}).get("extruder") or (exp or {}).get("exttune"):
        from . import exp_extruder
        lines.extend(exp_extruder.summary_lines(exp))
    lim = (exp or {}).get("limits")
    if lim:
        # 0.44.0 (finding 11): the limits test's own headline, built from
        # every tested speed; then each speed in words
        if lim.get("headline"):
            lines.append("Limits: %s" % str(lim["headline"]).rstrip(".")
                         .replace(u"mm/s\u00b2", "mm/s^2"))
        for b in lim.get("speeds") or []:
            if not isinstance(b, dict):
                continue
            if b.get("failed_at_start") or (b.get("failed")
                                            and not b.get("passed")):
                lines.append("Limits at %g mm/s: steps lost already at the "
                             "lowest acceleration tried (%s mm/s^2)" % (
                                 b["speed"], b.get("failed")))
                continue
            lines.append("Limits at %g mm/s: no lost steps up to %s mm/s^2%s" % (
                b["speed"], b["passed"] if b.get("passed") else "(none passed)",
                ", lost at %s" % b["failed"] if b.get("failed") else ""))
    return lines


def summary_lines(meta, res):
    lines = []
    try:        # 0.44.0: the new belt rating also for a result stored before it
        from .analysis import belts as _b
        _b.add_stored_ratings(res)
    except Exception:
        pass
    for name, d in sorted((meta.get("drivers") or {}).items()):
        f = (d.get("registers") or {}).get("CHOPCONF", {}).get("fields", {})
        st = d.get("status") or {}
        chop = " ".join("%s=%s" % (k, f[k]) for k in ("toff", "hstrt", "hend", "tbl",
                                                       "tpfd", "mres") if k in f)
        lines.append("Driver %s (%s): run_current %s A%s" % (
            name, d.get("section", "?").split()[0],
            "%.2f" % st["run_current"] if st.get("run_current") else "?",
            ", " + chop if chop else ""))
    lines.extend(experimental_lines(res.get("experimental")))
    for chip, a in (res.get("accel") or {}).items():
        st = a["stationary"]
        mv = a.get("motion")
        s = "Accelerometer %s: %.0f samples/s, gravity %.2f g" % (
            chip, st["rate"] or 0, st["gravity"] / checks.GRAVITY)
        if mv is not None:
            s += ", axes %s" % (
                "OK" if mv["ok"] else "WRONG - suggested axes_map: %s"
                % mv["suggested_axes_map"] if mv.get("suggested_axes_map")
                else "not confirmed: %s" % mv["advice"] if mv.get("advice")
                else "WRONG - run MOTIONCAL_AXES_MAP")
        lines.append(s)
    for chip, a in (res.get("axes") or {}).items():
        if a.get("result") != "ok":
            lines.append("Axes map (%s): %s" % (chip, a.get("result")) + (
                ": %s. %s" % (a.get("reason"), a["advice"])
                if a.get("advice") else ""))       # 0.41.0 and later
        else:
            lines.append("Axes map (%s): %s (confidence %.0f %%, noise %s)" % (
                chip, ("change axes_map to %s" % a["suggested"])
                if a.get("change_needed") else "current axes_map is right",
                100 * a.get("mean_confidence", 0), a.get("noise_verdict")))
    sh = res.get("shaper") or {}
    for e in sh.get("tests", []):
        if not e.get("recommended"):
            continue
        cur = e.get("current")
        pa = e.get("printer_accel")
        rr = e.get("recommend") or {}
        new = bool(rr.get("id"))        # 0.40.2: MotionCal's own recommendation
        rec = shaper_pick.recommended_row(e)
        if e.get("untrusted"):          # 0.42.1
            lines.append("Shaper %s (%s): %s" % (
                e["axis"].upper(), e["chip"], e["untrusted"]))
            for note in list(e.get("warnings") or []) + list(
                    e.get("capture_notes") or []):
                lines.append("Shaper %s (%s): %s" % (
                    e["axis"].upper(), e["chip"], note))
            continue
        if new:
            fp = shaper_pick.firmware_differs(e)
            if fp:
                lines.append(
                    "Shaper %s: %s's own pick is %s %.1f Hz. MotionCal "
                    "recommends %s; every "
                    "shaper is on the dashboard" % (
                        e["axis"].upper(), fp.get("who") or "Klipper",
                        str(fp["shaper"]).upper(), fp["freq"],
                        shaper_pick.rule_words(e)))
            if rr.get("text"):
                lines.append("Shaper %s: %s" % (
                    e["axis"].upper(),
                    rr["text"].replace(u"mm/s\u00b2", "mm/s^2")))
            # 0.41.0: the main peak (results from earlier versions have none)
            pk = rr.get("peak") or {}
            mv = pk.get("moved_from")
            if mv and rec.get("at_peak_pct") is not None:
                lines.append(
                    "Shaper %s: %s %.1f Hz comes first in MotionCal's list "
                    "but leaves %.1f %% at the main peak (%.1f Hz); %s %.1f "
                    "Hz leaves %.1f %% there with no more smoothing" % (
                        e["axis"].upper(), str(mv["shaper"]).upper(),
                        mv["freq"], mv["at_peak_pct"], pk.get("freq") or 0.,
                        rec["shaper"].upper(), rec["freq"],
                        rec["at_peak_pct"]))
            if pk.get("text"):
                lines.append("Shaper %s: %s" % (e["axis"].upper(),
                                                pk["text"].rstrip(".")))
            # 0.41.0, third round: another resonance, the setting in use
            for n in shaper_pick.extra_lines(e) + (
                    [shaper_pick.UNKNOWN_FIGURE] if e.get("figure_unknown")
                    else []):
                lines.append("Shaper %s: %s" % (e["axis"].upper(),
                                                n.rstrip(".")))
        elif pa and rec["max_accel"] < pa - 50:
            # a result from before 0.40.2: name a fit that reaches max_accel,
            # but never one of a type MotionCal does not recommend (ZV ...)
            reach = [o for o in e.get("options") or []
                     if o.get("target") == pa and o.get("meets", True)
                     and shaper_pick.recommendable(o["shaper"])]
            alt = min(reach, key=lambda o: (o["vibrations_pct"],
                                            o["smoothing"])) if reach else None
            if alt:
                lines.append("Shaper %s: Klipper's choice allows only %d mm/s^2; the "
                             "best recommended type that allows your max_accel %d "
                             "is %s %.1f Hz (%.1f%% vibration, smoothing %.3f). "
                             "More options on the dashboard" % (
                                 e["axis"].upper(), rec["max_accel"], pa,
                                 alt["shaper"].upper(), alt["freq"],
                                 alt["vibrations_pct"], alt["smoothing"]))
            else:
                lines.append("Shaper %s: Klipper's choice allows only %d mm/s^2, "
                             "below your max_accel %d; no fit of a recommended "
                             "type (MZV, EI, 2HUMP_EI, 3HUMP_EI) reaches it. "
                             "More options on the dashboard" % (
                                 e["axis"].upper(), rec["max_accel"], pa))
        lines.append("Shaper %s (%s): %s%s %.1f Hz, %s, smoothing "
                     "%.3f, max_accel %d; damping %s%s%s" % (
                         e["axis"].upper(), e["chip"],
                         # 0.44.0 (finding 52): the setting in use is as good
                         "best alternative (no need to change) "
                         if new and rr.get("keep") else
                         "recommended " if new else "", rec["shaper"].upper(),
                         rec["freq"], shaper_pick.figure_words(e, rec),
                         rec["smoothing"], rec["max_accel"],
                         ("%.3f" % e["damping"]) + (
                             " or less (peak too narrow to measure well)"
                             if (e.get("damping_detail") or {}).get("resolved")
                             is False else "") if e.get("damping") else "-",
                         "; now %s %.1f Hz: %s, smoothing %.3f" % (
                             cur["shaper"].upper(), cur["freq"],
                             shaper_pick.figure_short(
                                 e, cur.get("vibrations_pct", float("nan"))),
                             cur.get("smoothing", float("nan")))
                         if cur and "vibrations_pct" in cur else "",
                         "; " + "; ".join(e.get("warnings") or [])
                         if e.get("warnings") else ""))
        for note in e.get("capture_notes") or []:      # 0.41.0, lost samples
            lines.append("Shaper %s (%s): %s" % (e["axis"].upper(), e["chip"],
                                                 note[:1].lower() + note[1:]))
    for ax, b in sorted((sh.get("both") or {}).items()):   # 0.41.0, two sensors
        lines.extend(shaper_pick.both_lines(ax, b))
    if sh.get("error"):
        lines.append("Shaper fit skipped: %s" % sh["error"])
    from .analysis import belts as _belts
    for chip, b in (res.get("belts") or {}).items():
        rt = b.get("rating")
        if rt:          # 0.44.0: the rating, and nothing of the old score
            lines.append("Belts (%s): %s%s%s. %s" % (
                chip, rt.get("verdict"),
                ", rating %.0f of 100%s" % (
                    rt["score"], " (mean of %d runs)" % b["repeats"]
                    if (b.get("repeats") or 1) > 1 else "")
                if rt.get("score") is not None else "",
                # 0.44.1: said as on the page and in the report
                ", rated from the curves stored with this run"
                if rt.get("from_stored") else "",
                rt.get("text") or ""))
            if rt.get("sum") and rt.get("score") is not None:
                lines.append("Belts (%s), how the rating is worked out: %s"
                             % (chip, rt["sum"]))
            # 0.45.0: what the shape term's alignment rests on, and the
            # largest change at one peak between a belt's own runs
            note = _belts.alignment_note(rt)
            if note:
                lines.append("Belts (%s), curve match with the gap taken out: "
                             "%s" % (chip, note))
            note = _belts.peak_stability_note(rt)
            if note:
                lines.append("Belts (%s), run against run at a single peak: %s"
                             % (chip, note))
            continue
        if b.get("health") is None:       # the runs disagree: no rating
            lines.append("Belts (%s): %s%s" % (
                chip, b["verdict"],
                "; " + "; ".join(b.get("notes", [])[:2]) if b.get("notes") else ""))
            continue
        notes = list(b.get("notes") or [])
        level = _belts.level_note(b)      # what lowered the score, first
        if level:
            notes.insert(1 if b.get("borderline") else 0, level)
        if b.get("rating_note"):
            notes = [b["rating_note"].rstrip(".")]
        lines.append("Belts (%s): %s, similarity %.0f %%%s%s" % (
            chip, b["verdict"],
            100 * (b.get("similarity") or 0),
            " (mean of %d runs)" % b["repeats"] if (b.get("repeats") or 1) > 1
            else "",
            "; " + "; ".join(notes[:2]) if notes else ""))
    for chip, b in (res.get("belts") or {}).items():
        for note in b.get("capture_notes") or []:      # 0.41.0, lost samples
            lines.append("Belts (%s): %s" % (chip, note[:1].lower() + note[1:]))
    bs = res.get("belts_sensors")
    if bs and bs.get("note"):
        lines.append("Belts: " + bs["note"])
    from .analysis import vibrations as _vib
    for chip, arms in (res.get("vibrations") or {}).items():
        for arm, v in arms.items():
            if v.get("error"):
                lines.append("Vibrations (%s): %s" % (chip, v["error"]))
                continue
            rise = v.get("rising") or {}      # absent before 0.41.0
            lines.append("Vibrations (%s%s): avoid %s%s%s; quiet %s; "
                         "symmetry %s" % (
                             chip, "" if arm == "single" else ", phase " + arm,
                             (", ".join("%g" % a["speed"] for a in v["avoid"])
                              + " mm/s") if v["avoid"] else "none",
                             "; still rising at the top speed tested (%g mm/s)"
                             % rise["top"]["speed"] if rise.get("top") else "",
                             "; rising toward the lowest speed tested (%g mm/s)"
                             % rise["bottom"]["speed"] if rise.get("bottom")
                             else "",
                             (", ".join("%g-%g" % (r["from"], r["to"])
                                        for r in v["speed_ranges"]) + " mm/s")
                             if v["speed_ranges"]
                             else _vib.counted_text(v) or "none",
                             "%.0f %%" % v["symmetry_pct"]
                             if v.get("symmetry_pct") is not None else "-"))
    for stepper, by_chip in (res.get("motors") or {}).items():
        for chip, s in by_chip.items():
            if not s.get("primary"):
                continue
            c = s["ceiling"]
            pk = s.get("peak") or {}
            lines.append("Motor %s (%s): phase ceiling %s, largest %.2f um at "
                         "%s mm/s%s%s" % (
                             stepper, chip,
                             "%g mm/s" % c["speed"] if c["speed"] else "none",
                             pk.get("um") or 0, "%g" % (pk.get("speed") or 0),
                             "; bumps at %s mm/s" % ", ".join(
                                 "%g" % b["speed"] for b in s["bumps"])
                             if s["bumps"] else "",
                             "; drift %+.0f%%" % (100 * s["drift"]["change"])
                             if s.get("drift") and s["drift"]["change"] is not None
                             else ""))
    for e in res.get("errors", []):
        lines.append("Analysis error: %s" % e)
    return lines


def compare_runs(before_dir, after_dir, out_dir):
    """Report of the 'after' run with every test compared against 'before'."""
    meta = read_json(os.path.join(after_dir, "meta.json"))
    res = read_json(os.path.join(after_dir, "results.json"))
    old = read_json(os.path.join(before_dir, "results.json"))
    bid = old.get("run_id") or os.path.basename(before_dir.rstrip("/"))
    res["previous"] = {k: {"run_id": bid, "data": old[k]}
                       for k in ("shaper", "belts", "vibrations", "motors", "axes")
                       if old.get(k) and res.get(k)}
    from . import report
    html = report.render(meta, clean(res))
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "MotionCal-compare-%s-vs-%s.html" % (
        bid, res.get("run_id") or os.path.basename(after_dir.rstrip("/"))))
    write_text(path, html)
    return path


def bundle(run_dir, out_dir):
    """Zip the whole run (raw data included) for sharing."""
    name = "MotionCal-%s.zip" % os.path.basename(run_dir.rstrip("/"))
    path = os.path.join(out_dir, name)
    with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(run_dir):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.relpath(full, os.path.dirname(run_dir)))
    os.replace(path + ".tmp", path)
    return path
