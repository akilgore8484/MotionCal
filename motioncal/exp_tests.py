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
    finally:
        # back to exactly what the printer had
        th.wait_moves()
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
            try:
                gcmd.respond_info("MotionCal: WARNING: " + text)
            except Exception:
                logging.exception("MotionCal: warning not sent")
        th.dwell(SHAPER_SETTLE)
        if hasattr(shaper, "disable_shaping"):
            shaper.disable_shaping()      # the run turns it back on at its end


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


def tune_candidates(gcmd, cur):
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
        # toff 0 switches the driver off; hstrt 0-7, hend 0-15 (encoded);
        # the hysteresis (hstrt+1 + hend-3) must stay within 16
        if not 1 <= c["toff"] <= 15:
            raise ExpError("toff must be 1 to 15 (0 would switch the driver off)")
        if not 0 <= c["hstrt"] <= 7 or not 0 <= c["hend"] <= 15:
            raise ExpError("hstrt must be 0-7 and hend 0-15")
        if (c["hstrt"] + 1) + (c["hend"] - 3) > 16:
            raise ExpError("hstrt + hend too large (TMC limit)")
    cur_t = {k: cur[k] for k in FIELDS}
    if cur_t not in out:
        out.insert(0, cur_t)
    return out, cur_t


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
        cands, cur_t = tune_candidates(gcmd, cur)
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
                    for f in FIELDS:
                        ml.gcode.run_script_from_command(
                            "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                            % (name, f, c[f]))
                    ml._survey_motor(gcmd, run_dir, center, name, steppers[name],
                                     u, accel, vmax, speeds, None, chips,
                                     prefix="tune%02d_r%d" % (ci, r + 1),
                                     extra={"candidate": c, "index": ci,
                                            "round": r + 1})
        finally:
            th.wait_moves()
            for f in FIELDS:
                try:
                    ml.gcode.run_script_from_command(
                        "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                        % (name, f, cur[f]))
                except Exception:
                    logging.exception("MotionCal: restoring %s %s failed", name, f)
                    meta["errors"].append("%s: %s not restored; restart Klipper"
                                          % (name, f))
            if on:
                eng.set_enabled(on, True)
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
    res = {"speeds": speeds, "accels": accels, "tolerance_mm": tol,
           "strokes": strokes, "length": length, "baseline": [], "stages": [],
           "checked": "each direction"}
    meta["limits"] = res
    # baseline: how well homing repeats with nothing done in between
    for _ in range(2):
        res["baseline"].append(_rehome_check(ml, ref))
    base = max(abs(v) for b in res["baseline"] for v in b.values())
    if base > tol:
        raise ExpError("homing alone repeats only to %.3f mm (tolerance %.3f); "
                       "raise TOLERANCE or check the endstops" % (base, tol))
    lifted, put_back = kinematics.lift_axis_limits(th.get_kinematics(), top)
    dirs = [("X", (1., 0.)), ("Y", (0., 1.)),
            ("X+Y", (math.sqrt(.5), math.sqrt(.5))),
            ("X-Y", (math.sqrt(.5), -math.sqrt(.5)))]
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
                    p0 = [center[0] - d[0] * length / 2, center[1] - d[1] * length / 2,
                          center[2]]
                    p1 = [center[0] + d[0] * length / 2, center[1] + d[1] * length / 2,
                          center[2]]
                    ml._set_limits(vmax, min(a, amax))
                    ml._move(p0, ml.travel_speed)
                    th.wait_moves()
                    ml._set_limits(max(v, vmax), a)
                    e = th.get_position()[3]
                    for i in range(strokes):
                        th.move([_num(c) for c in (p1 if i % 2 == 0 else p0)] + [e],
                                _num(v))
                    # the strokes end on p1, the far point: checked there,
                    # before the next direction (G-code's own position is
                    # put right by the manual move inside the check)
                    ml._set_limits(vmax, min(a, amax))
                    de = _rehome_check(ml, p1)
                    checks.append({"dir": label, "error_mm": de})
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
        put_back()
        ml._restore_limits(saved)
        if off:
            shaper.enable_shaping()
    return {"axis": axis, "freq": freq, "seconds": secs, "shaping": bool(shaping)}
