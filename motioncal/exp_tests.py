"""Experimental tests (0.30.0), the moving part, run by the Klipper part.

* ringing    the input shaper checked by measurement: short strokes at print
             acceleration with the shaper off and with each candidate, the
             ringing after every stop recorded
* bedmap     the input shaper test at several points of the bed
* tune       driver (chopper) settings tried in turn and the motor's own
             vibration measured for each
* limits     speed and acceleration raised step by step; lost steps found by
             homing again and comparing where the motors really are
* excite     shaking at one frequency for the live view (nothing recorded)

The analysis of what these record runs in the analysis process
(analysis/experimental.py), never on Klipper's main loop.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import logging
import math
import os
import time

import numpy as np

from . import kinematics, motion, runs, sensors

SETTLE = 0.25
QUIET = 0.4                 # s still before the first stroke: the noise floor
SHAPER_SETTLE = 0.3          # s still after an input-shaper change


class ExpError(Exception):
    pass


def _num(x):
    return None if x is None else float(x)


def parse_numbers(text, option, minimum=None, above=None, maximum=None,
                  most=None, integer=False, example="30,60,100"):
    """A comma-separated list of numbers typed into OPTION=, checked: every
    entry a finite number (whole numbers with integer), at least `minimum`,
    above `above`, at most `maximum`, no more than `most` entries. Raises
    ExpError naming the option, so that a typing slip is a one-line refusal
    and never an internal error."""
    raw = str(text if text is not None else "").strip()
    if not raw:
        raise ExpError("%s is empty; give numbers separated by commas, such "
                       "as %s=%s" % (option, option, example))
    if ";" in raw or "/" in raw:
        raise ExpError("%s takes numbers separated by commas, such as %s=%s"
                       % (option, option, example))
    out = []
    for part in raw.split(","):
        s = part.strip()
        try:
            v = int(s) if integer else float(s)
        except ValueError:
            raise ExpError("%s=%s: %r is not a %snumber; give numbers separated "
                           "by commas, such as %s=%s"
                           % (option, raw, s, "whole " if integer else "",
                              option, example))
        if not math.isfinite(v):
            raise ExpError("%s=%s: %r is not a usable number" % (option, raw, s))
        if minimum is not None and v < minimum:
            raise ExpError("%s=%s: every value must be at least %g"
                           % (option, raw, minimum))
        if above is not None and v <= above:
            raise ExpError("%s=%s: every value must be above %g"
                           % (option, raw, above))
        if maximum is not None and v > maximum:
            raise ExpError("%s=%s: every value must be at most %g"
                           % (option, raw, maximum))
        out.append(v)
    if most is not None and len(out) > most:
        raise ExpError("%s=%s: at most %d values" % (option, raw, most))
    return out


def _dir(axis):
    return {"x": (1.0, 0.0), "y": (0.0, 1.0)}[axis]


def _record(ml, chips):
    return [(n, sensors.start_client(o)) for n, o in chips]


def _save_clients(ml, clients, run_dir, name_fmt, info):
    """Finish the recordings, turn them into arrays off the main loop and
    write them; name_fmt % chip gives the file name."""
    for _, c in clients:
        c.finish_measurements()
    for n, c in clients:
        s = ml.offload(ml.samples_of, c)
        if len(s) < 50:
            raise ExpError("no samples from [%s]" % n)
        ml.offload(lambda s=s, n=n: runs.save_npz(
            os.path.join(run_dir, runs.RAW, name_fmt % n.replace(" ", "_")),
            {"t": s[:, 0], "xyz": s[:, 1:4].astype(np.float32)},
            dict(info, chip=n)))


# ------------------------------------------------------------------ ringing
def _shaper_cfgs(ml, gcmd, axis):
    """Configurations to compare: off, what the printer uses now, and the
    ones asked for (SHAPERS=mzv:68.2,smooth_ei:66) or, by default, the last
    shaper test's recommendation; FINE=1 adds the recommended type at -10,
    -5, +5, +10 % of its frequency."""
    # 0.44.0: shaper_now() keys its axes in lower case ("x", "y"); the
    # upper-case look-up of 0.43.1 never found the shaper in use
    now = (ml.shaper_now() or {}).get(axis.lower())
    if now and now.get("freq") is None:
        raise ExpError("the %s shaper is a custom one (%s); the Ringing check "
                       "cannot switch it off and back. Nothing was changed"
                       % (axis.upper(), now.get("type")))
    cfgs = [{"name": "off", "type": None, "freq": 0.0}]
    if now:
        cfgs.append({"name": "now", "type": now["type"], "freq": now["freq"],
                     "damping": now.get("damping")})
    req = gcmd.get("SHAPERS", None)
    types, smooth = ml._shaper_types()
    known = set(types) | set(smooth)
    picks = []
    if req:
        for part in req.split(","):
            if ":" not in part:
                raise ExpError("SHAPERS takes type:frequency pairs, such as "
                               "mzv:68.2,ei:70")
            t, f = part.split(":", 1)
            t = t.strip().lower()
            if t not in known:
                raise ExpError("unknown shaper type %s" % t)
            try:
                fv = float(f)
            except ValueError:
                fv = float("nan")
            if not math.isfinite(fv):
                raise ExpError("SHAPERS=%s: %r is not a frequency; give "
                               "type:frequency pairs, such as mzv:68.2,ei:70"
                               % (req, f.strip()))
            picks.append((t, fv))
    else:
        last = ml.last_recommendation(axis)
        if last:
            picks.append((last["shaper"], float(last["freq"])))
    for t, f in picks:
        if not 5.0 <= f <= 300.0:
            raise ExpError("shaper frequency %.1f out of range" % f)
        if not (now and now["type"] == t and abs(now["freq"] - f) < 0.05):
            cfgs.append({"name": "%s %.1f" % (t, f), "type": t, "freq": f})
    if gcmd.get_int("FINE", 0) and picks:
        t, f = picks[0]
        for k in (-0.10, -0.05, 0.05, 0.10):
            cfgs.append({"name": "%s %.1f" % (t, f * (1 + k)), "type": t,
                         "freq": round(f * (1 + k), 1), "fine": k})
    return cfgs


def _shaper_state(ml):
    """{axis: {"type", "freq", "damping"}} exactly as the input shaper holds
    it now, also for an axis whose frequency is 0 (off): the type is kept, so
    that it can be put back as it was. Kalico's smooth shapers report their
    frequency as smoother_freq."""
    obj = ml.printer.lookup_object("input_shaper", None)
    out = {}
    if obj is None:
        return out
    for sh in obj.get_shapers():
        st = sh.params.get_status()
        # a custom shaper (Kalico: SHAPER_A/T, or a smoother given by its
        # coefficients) has no frequency: None, and the test refuses it
        f = st.get("shaper_freq", st.get("smoother_freq", None))
        d = st.get("damping_ratio", None)
        out[sh.get_name()[-1].lower()] = {
            "type": str(st.get("shaper_type")),
            "freq": None if f is None else float(f),
            "damping": None if d is None else float(d)}
    return out


def _same_shaper(a, b):
    """True when two _shaper_state entries describe the same setting."""
    if not a or not b:
        return a == b
    if abs(a["freq"] - b["freq"]) > 0.01:
        return False
    if a["freq"] <= 0. and b["freq"] <= 0.:
        return a["type"] == b["type"]
    if a["type"] != b["type"]:
        return False
    if a.get("damping") is not None and b.get("damping") is not None \
            and abs(a["damping"] - b["damping"]) > 1e-4:
        return False
    return True


def _describe_shaper(s):
    if not s:
        return "none"
    if s["freq"] <= 0.:
        return "off (%s)" % s["type"]
    return "%s %.1f Hz%s" % (s["type"], s["freq"], "" if s.get("damping") is None
                             else ", damping %.3f" % s["damping"])


def _put_back_shaper(ml, axis, was):
    """Set one axis back to an exact _shaper_state entry, frequency 0 and
    type included."""
    a = axis.upper()
    cmd = "SET_INPUT_SHAPER SHAPER_TYPE_%s=%s SHAPER_FREQ_%s=%.3f" % (
        a, was["type"], a, max(0., was["freq"]))
    if was.get("damping") is not None:
        cmd += " DAMPING_RATIO_%s=%.4f" % (a, was["damping"])
    ml.gcode.run_script_from_command(cmd)


def _set_shaper(ml, axis, cfg):
    a = axis.upper()
    if cfg["type"] is None:
        cmd = "SET_INPUT_SHAPER SHAPER_FREQ_%s=0" % a
    else:
        cmd = "SET_INPUT_SHAPER SHAPER_TYPE_%s=%s SHAPER_FREQ_%s=%.2f" % (
            a, cfg["type"], a, cfg["freq"])
        if cfg.get("damping"):
            cmd += " DAMPING_RATIO_%s=%.4f" % (a, cfg["damping"])
    ml.gcode.run_script_from_command(cmd)


def ringing(ml, gcmd, run_dir, center, meta):
    axes = [a for a in "xy" if a in gcmd.get("AXIS", "x").lower()]
    if not axes:
        raise ExpError("AXIS must be X, Y or XY")
    th = ml._toolhead()
    vmax, amax = ml._cfg_limits()
    accel = gcmd.get_float("ACCEL", amax, above=500., maxval=amax * 1.5)
    speed = min(gcmd.get_float("SPEED", 200., above=10.), vmax)
    dist = gcmd.get_float("DIST", 20., minval=4., maxval=100.)
    strokes = gcmd.get_int("STROKES", 10, minval=2, maxval=60)
    rounds = gcmd.get_int("ROUNDS", 2, minval=1, maxval=4)
    shaper = ml.printer.lookup_object("input_shaper", None)
    if shaper is None:
        raise ExpError("this printer has no [input_shaper] section")
    try:
        original = _shaper_state(ml)
    except Exception:
        logging.exception("MotionCal: reading the input shaper failed")
        raise ExpError("the input shaper's settings cannot be read, so they "
                       "could not be put back after the test; nothing moved")
    for a in axes:
        o = original.get(a)
        if o and o["freq"] is None:
            # R1: switching it off and back is not possible for a shaper
            # given by its coefficients; refused before anything changes
            raise ExpError("the %s shaper is a custom one (%s); the Ringing "
                           "check cannot switch it off and back. Nothing was "
                           "changed" % (a.upper(), o["type"]))
    chips = ml._chips(gcmd)
    meta["ringing"] = {"accel": accel, "speed": speed, "dist": dist,
                       "strokes": strokes, "rounds": rounds, "axes": {}}
    if hasattr(shaper, "enable_shaping"):
        th.wait_moves()
        shaper.enable_shaping()           # the run turned shaping off
    leaving = False
    try:
        for axis in axes:
            cfgs = _shaper_cfgs(ml, gcmd, axis)
            meta["ringing"]["axes"][axis] = [dict(c) for c in cfgs]
            d = _dir(axis)
            lo = [center[0] - d[0] * dist / 2, center[1] - d[1] * dist / 2, center[2]]
            n_total = rounds * len(cfgs)
            k = 0
            for r in range(rounds):
                # interleaved: a slow change (warming up) affects all alike
                order = cfgs if r % 2 == 0 else list(reversed(cfgs))
                for ci, cfg in enumerate(order):
                    ml._stop_point()
                    ml.web.progress(k / float(n_total), "ringing %s: %s"
                                    % (axis.upper(), cfg["name"]))
                    k += 1
                    th.wait_moves()
                    _set_shaper(ml, axis, cfg)
                    # a pause after the change keeps the next move's shaped
                    # start clear of steps already generated (Kalico batch
                    # runs once stopped here with "Invalid sequence")
                    th.dwell(SHAPER_SETTLE)
                    ml._set_limits(vmax, min(accel, 5000.))
                    ml._move(lo, ml.travel_speed)
                    th.dwell(SETTLE)
                    th.wait_moves()
                    clients = _record(ml, chips)
                    th.dwell(QUIET)
                    q0 = th.get_last_move_time()
                    ends = []
                    ml._set_limits(vmax, accel)
                    pos = list(th.get_position())       # x, y, z, e
                    for i in range(strokes):
                        sgn = 1 if i % 2 == 0 else -1
                        pos[0] += sgn * d[0] * dist
                        pos[1] += sgn * d[1] * dist
                        th.move([_num(x) for x in pos], _num(speed))
                        ends.append(th.get_last_move_time())
                        th.dwell(SETTLE)
                    th.dwell(0.1)
                    th.wait_moves()
                    idx = cfgs.index(cfg)
                    _save_clients(ml, clients, run_dir,
                                  "ring_%s_%02d_r%d_%%s.npz" % (axis, idx, r + 1),
                                  {"axis": axis, "config": cfg, "index": idx,
                                   "round": r + 1, "ends": ends,
                                   "quiet": [q0 - QUIET, q0], "accel": accel,
                                   "speed": speed, "dist": dist})
                    # 0.44.0: the strokes bypass G-code's own position; with
                    # an odd STROKES they end one stroke away from it. Going
                    # back to the start point through a manual move puts
                    # both in the same place again.
                    ml._set_limits(vmax, min(accel, 5000.))
                    ml._move(lo, ml.travel_speed)
            ml._msg(gcmd, "ringing %s: %d configurations x %d rounds recorded"
                    % (axis.upper(), len(cfgs), rounds))
    except BaseException:
        leaving = True
        raise
    finally:
        # back to exactly what the printer had. 0.45.0 (M5): every step on
        # its own; a failed wait used to skip every put-back below
        try:
            th.wait_moves()
        except Exception:
            logging.exception("MotionCal: waiting for the moves before the "
                              "input shaper put-back failed")
        for axis in axes:
            was = original.get(axis)
            if not was:
                continue
            try:
                _put_back_shaper(ml, axis, was)
            except Exception:
                logging.exception("MotionCal: restoring the input shaper failed")
        # 0.44.0: read it back and say so when it is not what it was
        try:
            after = _shaper_state(ml)
        except Exception:
            logging.exception("MotionCal: reading the input shaper back failed")
            after = None
        not_back = []
        for axis in axes:
            was = original.get(axis)
            if not was:
                continue
            now = (after or {}).get(axis)
            if after is not None and _same_shaper(was, now):
                continue
            text = ("input shaper %s NOT put back: it was %s, it is now %s. "
                    "Restart Klipper (or set it with SET_INPUT_SHAPER) before "
                    "printing" % (axis.upper(), _describe_shaper(was),
                                  "unknown" if after is None
                                  else _describe_shaper(now)))
            meta["errors"].append(text)
            not_back.append(text)
            try:
                gcmd.respond_info("MotionCal: WARNING: " + text)
            except Exception:
                logging.exception("MotionCal: warning not sent")
        try:
            th.dwell(SHAPER_SETTLE)
        except Exception:
            logging.exception("MotionCal: pause after the input shaper failed")
        if hasattr(shaper, "disable_shaping"):
            try:
                shaper.disable_shaping()  # the run turns it back on at its end
            except Exception:
                logging.exception("MotionCal: switching input shaping off "
                                  "for the end of the run failed")
        if not_back and not leaving:
            # 0.45.0: a setting that changes motion is not as it was: the
            # run ends here, no next test (an error already on its way is
            # not hidden)
            raise ExpError(not_back[0] + ". No further test was run")


# ------------------------------------------------------------------ bed map
SWEEP_ROOM = 24.


def bed_points(ml, n):
    ax = ml.info["axes"]
    x0, x1 = ax["x"]["min"], ax["x"]["max"]
    y0, y1 = ax["y"]["min"], ax["y"]["max"]
    # 15 % in from the edges, and at least SWEEP_ROOM: a Sweep test travels
    # about 21 mm each way (0.42.1: a 120 mm bed has 18 mm at 15 %)
    ix, iy = (min(max(0.15 * d, SWEEP_ROOM), d / 2.)
              for d in (x1 - x0, y1 - y0))
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    corners = [(x0 + ix, y0 + iy), (x1 - ix, y0 + iy), (x1 - ix, y1 - iy),
               (x0 + ix, y1 - iy)]
    if n == 1:
        return [(cx, cy)]
    if n == 5:
        return [(cx, cy)] + corners
    pts = [(cx, cy)] + corners + [(cx, y0 + iy), (x1 - ix, cy), (cx, y1 - iy),
                                  (x0 + ix, cy)]
    return pts[:n]


BEDMAP_HZ_PER_SEC = 2.0      # the dialog's default (0.44.0, finding 19)


class _WithDefaults:
    """A G-code command whose options fall back to other defaults than the
    ones the code it is handed to would use (the bed map's sweep rate)."""
    def __init__(self, gcmd, defaults):
        self._gcmd = gcmd
        self._defaults = defaults

    def __getattr__(self, name):
        return getattr(self._gcmd, name)

    def get_float(self, name, default=None, *args, **kw):
        if name in self._defaults and self._gcmd.get(name, None) is None:
            default = self._defaults[name]
        return self._gcmd.get_float(name, default, *args, **kw)


def _hz_configured(ml):
    """True when printer.cfg sets hz_per_sec ([motioncal], or Klipper's
    [resonance_tester], which MotionCal also reads)."""
    st = getattr(ml, "settings", None) or {}
    for sec in ("motioncal", "resonance_tester"):
        if "hz_per_sec" in (st.get(sec) or {}):
            return True
    try:
        return abs(float(getattr(ml, "hz_per_sec", 1.0)) - 1.0) > 1e-9
    except (TypeError, ValueError):
        return False


def bedmap(ml, gcmd, run_dir, center, meta):
    n = gcmd.get_int("POINTS", 5)
    if n not in (5, 9):
        raise ExpError("POINTS must be 5 or 9")
    axes = [a for a in "xy" if a in gcmd.get("AXIS", "xy").lower()]
    pts = bed_points(ml, n)
    meta["bedmap"] = {"points": [list(p) for p in pts], "axes": axes}
    if gcmd.get("HZ_PER_SEC", None) is None and not _hz_configured(ml):
        # R1: a hz_per_sec set in printer.cfg wins over the dialog's 2
        gcmd = _WithDefaults(gcmd, {"HZ_PER_SEC": BEDMAP_HZ_PER_SEC})
        meta["bedmap"]["hz_per_sec"] = BEDMAP_HZ_PER_SEC
    total = len(pts) * len(axes)
    k = 0
    for i, (x, y) in enumerate(pts):
        for axis in axes:
            ml._stop_point()
            ml.web.set_span(k / float(total), (k + 1) / float(total))
            k += 1
            ml._msg(gcmd, "bed map point %d of %d (%.0f, %.0f), axis %s"
                    % (i + 1, len(pts), x, y, axis.upper()))
            ml._test_sweep(gcmd, run_dir, [x, y, center[2]], axis,
                           prefix="bedmap%d" % i)


# ------------------------------------------------------------------ driver tuning
FIELDS = ("toff", "hstrt", "hend")


def tune_candidates(gcmd, cur, dtype=None, tbl=None, chm=None):
    """The settings to try: CANDIDATES= or the default grid, each checked
    with drivercalc.chopper_problem (0.44.1: also the TMC2660's raw
    hstrt + hend limit and toff 1 with a short blank time, `tbl` being the
    driver's own)."""
    from . import drivercalc
    req = gcmd.get("CANDIDATES", None)
    out = []
    if req is not None and str(req).strip():
        out = parse_candidates(req)
    else:
        quick = gcmd.get_int("QUICK", 0)
        toffs = (3, 4) if not quick else (3,)
        for toff in toffs:
            for hstrt in (0, 2, 4, 6):
                for hend in (1, 3, 5) if not quick else (2,):
                    out.append({"toff": toff, "hstrt": hstrt, "hend": hend})
    for c in out:
        why = drivercalc.chopper_problem(dtype, c["toff"], c["hstrt"],
                                         c["hend"], tbl, chm)
        if why:
            raise ExpError("%d:%d:%d: %s" % (c["toff"], c["hstrt"], c["hend"],
                                             why))
    cur_t = {k: cur[k] for k in FIELDS}
    if cur_t not in out:
        out.insert(0, cur_t)
    return out, cur_t


def write_order(now, want):
    """The order to write toff, hstrt and hend in (0.44.1, audit S1 #4):
    each SET_TMC_FIELD sends the whole CHOPCONF register, so in between the
    driver holds a mix. toff first (it does not take part in the sum), then
    the one of hstrt/hend that goes down, then the one that goes up: the
    sum never goes above both the one before and the one asked for, so a
    limit both keep (HSTRT+HEND, the TMC2660's raw sum) holds in between."""
    now = now or {}
    down, up = [], []
    for f in ("hstrt", "hend"):
        if f in now and int(want[f]) > int(now[f]):
            up.append(f)
        else:
            down.append(f)
    return ["toff"] + down + up


def _tune_put_back(ml, th, name, fields, cur, now_set, meta):
    """TUNE_DRIVER's put-back of toff/hstrt/hend (0.44.1, review R2-4).
    Through MotionCal's own driver put-back where the Klipper object has it
    (it tries every field, keeps what could not go back in the recovery
    list, and returns the sentence for the user); else field by field in
    write_order. Returns "" when everything is back, else what is not."""
    try:
        th.wait_moves()
    except Exception:
        logging.exception("MotionCal: waiting for the moves before the put-back")
    put_back = getattr(ml, "_driver_put_back", None)
    if callable(put_back):
        try:
            why = put_back(name, dict(cur), list(FIELDS))
        except Exception as e:
            logging.exception("MotionCal: putting back %s failed", name)
            why = " %s: could not put back the driver settings (%s)" % (name, e)
        if why:
            meta.setdefault("errors", []).append(
                "%s: driver settings not restored; restart Klipper" % name)
        return why or ""
    try:
        held = {f: int(fields.get_field(f)) for f in FIELDS}
    except Exception:
        held = now_set
    failed = []
    for f in write_order(held, cur):
        try:
            ml.gcode.run_script_from_command(
                "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d" % (name, f, cur[f]))
        except Exception:
            logging.exception("MotionCal: restoring %s %s failed", name, f)
            meta.setdefault("errors", []).append(
                "%s: %s not restored; restart Klipper" % (name, f))
            failed.append(f)
    return (" %s could not be put back; restart Klipper" % ", ".join(failed)
            if failed else "")


CANDIDATES_HELP = ("CANDIDATES takes toff:hstrt:hend settings separated by /, "
                   "such as CANDIDATES=3:5:2/4:3:1")


def parse_candidates(text):
    """CANDIDATES=toff:hstrt:hend/toff:hstrt:hend/... (0.44.0: "/" between
    the settings; Klipper cuts a command line at ";", so the ";" of 0.43.1
    never reached here). Anything else is refused with the option named."""
    raw = str(text).strip()
    if ";" in raw:
        raise ExpError("CANDIDATES: use / between the settings, not ; (Klipper "
                       "cuts a command at ;). " + CANDIDATES_HELP)
    out = []
    for part in raw.split("/"):
        s = part.strip()
        if not s:
            raise ExpError("CANDIDATES=%s has an empty entry. %s"
                           % (raw, CANDIDATES_HELP))
        try:
            v = [int(x.strip()) for x in s.split(":")]
        except ValueError:
            v = []
        if len(v) != 3:
            raise ExpError("CANDIDATES=%s: %r is not toff:hstrt:hend (three "
                           "whole numbers). %s" % (raw, s, CANDIDATES_HELP))
        out.append(dict(zip(FIELDS, v)))
    return out


def tune(ml, gcmd, run_dir, center, meta):
    names = ml._motor_names(gcmd)
    th = ml._toolhead()
    kin = th.get_kinematics()
    steppers = {s.get_name(): s for s in kin.get_steppers()}
    grads = kinematics.gradients_from(list(steppers.values()), center)
    vmax, amax = ml._cfg_limits()
    accel = min(gcmd.get_float("ACCEL", ml.survey_accel, above=100.), amax)
    speeds_req = gcmd.get("SPEEDS", "30,60,100,150")
    # checked here (0.44.0): a slip used to reach float() deep in the survey
    sp = parse_numbers(speeds_req, "SPEEDS", above=0., most=40,
                       example="30,60,100,150")
    speeds = ",".join("%g" % v for v in sp)
    rounds = gcmd.get_int("ROUNDS", 2, minval=1, maxval=4)
    chips = ml._chips(gcmd)
    eng = getattr(ml.phase, "engine", None)
    meta["tune"] = {}
    for name in names:
        drv = (ml.info["steppers"].get(name) or {}).get("driver")
        tmc = ml.printer.lookup_object(drv["section"], None) if drv else None
        fields = getattr(tmc, "fields", None)
        if fields is None or any(fields.lookup_register(f, None) is None
                                 for f in FIELDS):
            ml._msg(gcmd, "%s: no TMC driver with chopper settings, skipped" % name)
            continue
        cur = {f: int(fields.get_field(f)) for f in FIELDS}
        extra = {}
        for f in ("tbl", "chm"):
            try:
                if fields.lookup_register(f, None) is not None:
                    extra[f] = int(fields.get_field(f))
            except Exception:
                pass
        cands, cur_t = tune_candidates(gcmd, cur, drv.get("type"),
                                       extra.get("tbl"), extra.get("chm"))
        now_set = dict(cur)
        if not ml.has_enable_pin(name):
            # Klipper switches such a driver on and off through toff and puts
            # back the toff it saw at start-up: another toff cannot be tried
            kept = [c for c in cands if c["toff"] == cur_t["toff"]]
            if len(kept) < len(cands):
                ml._msg(gcmd, "%s: no enable pin (Klipper uses toff to switch the driver), "
                        "so only toff %d is tried" % (name, cur_t["toff"]))
            cands = kept
        u = kinematics.motor_direction(grads, name)
        on = [name] if eng and name in eng.motors and eng.motors[name].attached else []
        meta["tune"][name] = {"current": cur_t, "candidates": cands,
                              "rounds": rounds, "speeds": speeds}
        ml._msg(gcmd, "%s: %d driver settings x %d rounds, phase correction off "
                "for the test" % (name, len(cands), rounds))
        try:
            if on:
                eng.set_enabled(on, False)
            k = 0
            for r in range(rounds):
                order = list(range(len(cands)))
                if r % 2:
                    order.reverse()
                for ci in order:
                    c = cands[ci]
                    ml._stop_point()
                    ml.web.progress(k / float(rounds * len(cands)),
                                    "%s: toff %d hstrt %d hend %d" % (
                                        name, c["toff"], c["hstrt"], c["hend"]))
                    k += 1
                    th.wait_moves()
                    for f in write_order(now_set, c):
                        ml.gcode.run_script_from_command(
                            "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                            % (name, f, c[f]))
                    now_set = dict(c)
                    ml._survey_motor(gcmd, run_dir, center, name, steppers[name],
                                     u, accel, vmax, speeds, None, chips,
                                     prefix="tune%02d_r%d" % (ci, r + 1),
                                     extra={"candidate": c, "index": ci,
                                            "round": r + 1})
        finally:
            not_back = _tune_put_back(ml, th, name, fields, cur, now_set, meta)
            if on:
                eng.set_enabled(on, True)
        if not_back:
            # 0.44.1 (review R2-4): a driver setting that could not be put
            # back is a failed put-back of a setting that affects motion:
            # said, kept in the recovery list (Save refused), and no further
            # motor is tested (no further motion)
            ml._msg(gcmd, "%s: driver settings NOT restored:%s" % (name, not_back))
            raise ExpError("%s: driver settings NOT restored to toff %d hstrt %d "
                           "hend %d:%s No further motor was tested"
                           % (name, cur["toff"], cur["hstrt"], cur["hend"], not_back))
        ml._msg(gcmd, "%s: driver settings restored to toff %d hstrt %d hend %d"
                % (name, cur["toff"], cur["hstrt"], cur["hend"]))


# ------------------------------------------------------------------ limits
def _mcu_positions(ml):
    kin = ml._toolhead().get_kinematics()
    return {s.get_name(): int(s.get_mcu_position()) for s in kin.get_steppers()
            if s.get_name() in ("stepper_x", "stepper_y")}


def _step_dists(ml):
    kin = ml._toolhead().get_kinematics()
    return {s.get_name(): s.get_step_dist() for s in kin.get_steppers()
            if s.get_name() in ("stepper_x", "stepper_y")}


def _rehome_check(ml, ref):
    """Go to the reference point, note where the motors are, home X and Y
    again, go back and compare: a lost step shows as a difference."""
    th = ml._toolhead()
    ml._move(ref, ml.travel_speed)
    th.wait_moves()
    before = _mcu_positions(ml)
    ml.gcode.run_script_from_command("G28 X Y")
    ml._move(ref, ml.travel_speed)
    th.wait_moves()
    after = _mcu_positions(ml)
    sd = _step_dists(ml)
    return {n: (after[n] - before[n]) * sd[n] for n in before}


# 0.44.1 (audit S1 #3): how much room is kept beyond the worst case drift of
# a block of strokes, to every axis end (mm)
DRIFT_MARGIN = 5.0


def stroke_reach(grads, d, length):
    """How far one stroke of `length` toward the unit direction d (x, y, 0)
    can carry the toolhead along x, y and z when any motor falls short of
    its share, wholly or in part (a motor only ever turns the way it is
    commanded, by at most its share). From the kinematics' own gradients
    ({stepper: (dx, dy, dz)}): motors with the same gradient share a belt
    or a screw and count as one. Returns (lo, hi): per axis the least and
    the most the toolhead can move in that stroke (lo <= 0 <= hi).

    drag.stall_reach answers a narrower question (one motor standing still,
    a stroke along X or Y alone), so it is not used here: the limits test
    has diagonal strokes, and on CoreXY one motor short on the way out and
    the other on the way back add up sideways (audit R1-3)."""
    import itertools
    rows = []
    for n in sorted(grads):
        key = tuple(round(float(g), 9) for g in grads[n])
        if key not in rows and any(abs(g) > 1e-12 for g in key):
            rows.append(key)
    want = np.array([d[0], d[1], 0.]) * float(length)
    lo, hi = np.zeros(3), np.zeros(3)
    if not rows:
        return lo, hi
    G = np.array(rows, dtype=float)
    cmd = G.dot(want)
    for f in itertools.product((0., 1.), repeat=len(rows)):
        # the real motion is linear in each motor's share, so the extremes
        # are where every motor turns fully or not at all
        got = np.linalg.lstsq(G, cmd * np.array(f), rcond=None)[0]
        lo, hi = np.minimum(lo, got), np.maximum(hi, got)
    return lo, hi


def drift_box(axes, margin=None):
    """[(lo, hi)] for x, y, z: where the toolhead may be while nothing is
    checked, DRIFT_MARGIN inside the travel; Z no lower than the bed (Z 0)
    whatever position_min allows. None where the travel is not known."""
    margin = DRIFT_MARGIN if margin is None else margin
    out = []
    for name in "xyz":
        a = (axes or {}).get(name) or {}
        if a.get("min") is None or a.get("max") is None:
            out.append(None)
            continue
        lo = float(a["min"])
        if name == "z":
            lo = max(lo, 0.)
        out.append((lo + margin, float(a["max"]) - margin))
    return out


def block_fits(start, k, to_p1_first, reach, box):
    """Whether k strokes from the checked position `start` (x, y, z), the
    first toward p1 when to_p1_first, keep the toolhead inside `box` in the
    worst case. reach = stroke_reach for a stroke toward p1; one toward p0
    is its mirror. Every stroke can add its own worst on each axis, and a
    stroke that falls short adds nothing, so the sums bound every point on
    the way too."""
    lo, hi = np.array(reach[0]), np.array(reach[1])
    up, down = np.array(start, dtype=float), np.array(start, dtype=float)
    for i in range(k):
        if (i % 2 == 0) == bool(to_p1_first):
            up, down = up + hi, down + lo
        else:
            up, down = up - lo, down - hi
    for j, b in enumerate(box):
        if b is not None and (up[j] > b[1] + 1e-9 or down[j] < b[0] - 1e-9):
            return False
    return True


def stroke_blocks(strokes, p0, p1, reach, box):
    """Split `strokes` (from p0, first toward p1) into blocks, each followed
    by a position check (re-home), so that the worst case drift of a block
    stays inside `box` on every axis. A block holds an odd number of
    strokes where it can, so that it ends on the other end (a shortfall the
    same way out and back shows there). Returns the block sizes, or None
    when not even one stroke fits."""
    out, done, at_p1 = [], 0, False
    while done < strokes:
        start = p1 if at_p1 else p0
        if not block_fits(start, 1, not at_p1, reach, box):
            return None
        left = strokes - done
        k = 1
        while k < left and block_fits(start, k + 1, not at_p1, reach, box):
            k += 1
        if k < left and k > 1 and k % 2 == 0:
            k -= 1
        out.append(k)
        done += k
        if k % 2:
            at_p1 = not at_p1
    return out


def limits(ml, gcmd, run_dir, center, meta):
    th = ml._toolhead()
    vmax, amax = ml._cfg_limits()
    speeds = parse_numbers(gcmd.get("SPEEDS", "%g,%g" % (min(200., vmax), vmax)),
                           "SPEEDS", above=0., most=20, example="200,300")
    if any(v > vmax for v in speeds):
        raise ExpError("SPEEDS above max_velocity %.0f" % vmax)
    top = gcmd.get_float("MAX_ACCEL", amax * 1.5, above=100., maxval=amax * 2.)
    start = gcmd.get_float("START_ACCEL", amax * 0.5, above=100.)
    step = gcmd.get_float("STEP", 0.25, minval=0.05, maxval=1.)
    strokes = gcmd.get_int("STROKES", 21, minval=3, maxval=201)
    # 0.44.0 (finding 11): an odd count, so that each direction ends on its
    # far point. A motor that falls short the same way out and back then
    # shows one stroke's shortfall there; with an even count it ended where
    # it began and the loss cancelled out.
    if strokes % 2 == 0:
        strokes += 1
    length = gcmd.get_float("LENGTH", 60., minval=20., maxval=200.)
    tol = gcmd.get_float("TOLERANCE", 0.08, minval=0.01, maxval=1.)
    ax = ml.info["axes"]
    room = min(center[0] - ax["x"]["min"], ax["x"]["max"] - center[0],
               center[1] - ax["y"]["min"], ax["y"]["max"] - center[1]) - 40.
    if room < length / 2:
        raise ExpError("not enough room around the test point for %g mm "
                       "strokes plus a 40 mm safety margin" % length)
    accels = []
    a = start
    while a <= top + 1e-6:
        accels.append(round(a))
        a *= 1 + step
    ref = [center[0], center[1], center[2]]
    dirs = [("X", (1., 0.)), ("Y", (0., 1.)),
            ("X+Y", (math.sqrt(.5), math.sqrt(.5))),
            ("X-Y", (math.sqrt(.5), -math.sqrt(.5)))]
    # 0.44.1 (audit S1 #3, R1-3): nothing is known about the position
    # between checks, and a motor that falls short lets the toolhead drift,
    # on CoreXY also sideways. Each direction's strokes are cut into blocks
    # whose worst case drift (from the kinematics, every motor short in the
    # worst way on every stroke) stays DRIFT_MARGIN inside the travel on
    # every axis, Z no lower than the bed; the position is checked
    # (re-homed) after each block. Worked out before anything moves.
    try:
        grads = kinematics.gradients_from(
            list(th.get_kinematics().get_steppers()), ref)
    except Exception as e:
        raise ExpError("cannot work out from the kinematics how far a motor "
                       "that loses steps could take the toolhead (%s), so the "
                       "test is not run" % e)
    box = drift_box(ax)
    plans = {}
    for label, d in dirs:
        p0 = [center[0] - d[0] * length / 2, center[1] - d[1] * length / 2,
              center[2]]
        p1 = [center[0] + d[0] * length / 2, center[1] + d[1] * length / 2,
              center[2]]
        blocks = stroke_blocks(strokes, p0, p1, stroke_reach(grads, d, length),
                               box)
        if blocks is None:
            raise ExpError(
                "a motor that loses steps during one %g mm stroke along %s "
                "could take the toolhead closer than %g mm to the end of an "
                "axis (or below Z 0); use shorter strokes (LENGTH) or a test "
                "point further from the ends (or higher)"
                % (length, label, DRIFT_MARGIN))
        plans[label] = (p0, p1, blocks)
    res = {"speeds": speeds, "accels": accels, "tolerance_mm": tol,
           "strokes": strokes, "length": length, "baseline": [], "stages": [],
           "checked": "each direction",
           "blocks": dict((k, v[2]) for k, v in plans.items())}
    meta["limits"] = res
    # baseline: how well homing repeats with nothing done in between
    for _ in range(2):
        res["baseline"].append(_rehome_check(ml, ref))
    base = max(abs(v) for b in res["baseline"] for v in b.values())
    if base > tol:
        raise ExpError("homing alone repeats only to %.3f mm (tolerance %.3f); "
                       "raise TOLERANCE or check the endstops" % (base, tol))
    lifted, put_back = kinematics.lift_axis_limits(th.get_kinematics(), top)
    try:
        for v in speeds:
            for a in accels:
                ml._stop_point()
                ml.web.progress(len(res["stages"]) / float(len(speeds) * len(accels)),
                                "limits: %g mm/s at %g mm/s^2" % (v, a))
                checks = []
                worst = 0.
                err = {}
                for label, d in dirs:
                    ml._stop_point()        # R1: a Stop waits one direction at most
                    p0, p1, blocks = plans[label]
                    ml._set_limits(vmax, min(a, amax))
                    ml._move(p0, ml.travel_speed)
                    th.wait_moves()
                    at, far, de_dir, n_checks = p0, False, {}, 0
                    for bi, k in enumerate(blocks):
                        if bi:
                            ml._stop_point()    # the position was just checked
                        ml._set_limits(max(v, vmax), a)
                        e = th.get_position()[3]
                        for i in range(k):
                            to_far = (i % 2 == 0) != far
                            at = p1 if to_far else p0
                            th.move([_num(c) for c in at] + [e], _num(v))
                        if k % 2:
                            far = not far
                        # checked where the block ended (G-code's own
                        # position is put right by the manual move inside
                        # the check)
                        ml._set_limits(vmax, min(a, amax))
                        de = _rehome_check(ml, at)
                        n_checks += 1
                        for n, x in de.items():
                            if abs(x) > abs(de_dir.get(n, 0.)):
                                de_dir[n] = x
                        if max([0.] + [abs(x) for x in de.values()]) > tol:
                            break       # no more strokes after a loss
                    de = de_dir
                    checks.append({"dir": label, "error_mm": de,
                                   "checks": n_checks})
                    for n, x in de.items():
                        if abs(x) > abs(err.get(n, 0.)):
                            err[n] = x
                    worst = max([worst] + [abs(x) for x in de.values()])
                    if worst > tol:
                        break           # the rest of this stage is not run
                stage = {"speed": v, "accel": a, "error_mm": err,
                         "dirs": checks, "lost": worst > tol}
                res["stages"].append(stage)
                ml._msg(gcmd, "limits: %g mm/s, %g mm/s^2: %s" % (
                    v, a, "steps LOST (%.2f mm, moving %s)" % (
                        worst, checks[-1]["dir"]) if stage["lost"]
                    else "ok (%.3f mm)" % worst))
                if stage["lost"]:
                    break               # the next speed starts low again
    finally:
        put_back()
    return res


# ------------------------------------------------------------------ excite
def excite(ml, gcmd):
    """Shake at one frequency for the live view."""
    axis = gcmd.get("AXIS", "x").lower()
    if axis not in ("x", "y"):
        raise ExpError("AXIS must be X or Y")
    freq = gcmd.get_float("FREQ", 25., minval=5., maxval=200.)
    aph = gcmd.get_float("ACCEL_PER_HZ", ml.accel_per_hz, above=0., maxval=300.)
    secs = gcmd.get_float("SECONDS", 10., minval=1., maxval=60.)
    shaping = gcmd.get_int("SHAPING", 0)
    th = ml._toolhead()
    vmax, amax = ml._cfg_limits()
    center = ml._center(gcmd)
    segs = motion.plan_profile(freq, freq + 0.01, aph, 0.01 / secs, 0., 0.)
    summary = motion.check_profile(segs, center, _dir(axis), ml.info["axes"], vmax)
    shaper = ml.printer.lookup_object("input_shaper", None)
    off = bool(shaper is not None and not shaping and hasattr(shaper, "disable_shaping"))
    saved = ml._save_limits()
    ml._move(center, ml.travel_speed)
    th.wait_moves()
    if off:
        shaper.disable_shaping()
    lifted, put_back = kinematics.lift_axis_limits(th.get_kinematics(),
                                                   summary["max_accel"])
    try:
        d = _dir(axis)
        start = list(th.get_position())
        ml._set_limits(max(vmax, summary["max_speed"] + 1.), None)
        limit = getattr(th, "limit_next_junction_speed", None)
        for off_, v0, topv, acc in motion.profile_moves(segs):
            pos = list(start)
            pos[0] += d[0] * off_
            pos[1] += d[1] * off_
            ml._set_limits(None, acc)
            if limit is not None:
                limit(_num(v0))
            th.move([_num(x) for x in pos], _num(max(topv, 0.01)))
        th.wait_moves()
    finally:
        # 0.45.0: each put-back on its own (an error in one used to skip the
        # others, input shaping included)
        steps = [("axis limits", put_back),
                 ("limits", lambda: ml._restore_limits(saved))]
        if off:
            steps.append(("input shaping", shaper.enable_shaping))
        for what, fn in steps:
            try:
                fn()
            except Exception:
                logging.exception("MotionCal: excite: putting back %s failed",
                                  what)
                try:
                    gcmd.respond_info("MotionCal: WARNING: %s not put back "
                                      "after the shaking; restart Klipper "
                                      "before printing" % what)
                except Exception:
                    logging.exception("MotionCal: warning not sent")
        # 0.44.1 (audit S1 #2): the shaking moves are toolhead moves, which
        # G-code's own position does not follow; without this the next
        # relative move would start from the point instead of from here
        try:
            gm = ml.printer.lookup_object("gcode_move", None)
            if gm is not None:
                gm.reset_last_position()
        except Exception:
            logging.exception("MotionCal: resetting the G-code position failed")
    return {"axis": axis, "freq": freq, "seconds": secs, "shaping": bool(shaping)}
