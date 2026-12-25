# MotionCal phase calibration and verification runs (Klipper side)
#
# Each pass is one back-and-forth stroke of one motor alone at constant
# speed (on CoreXY a 45 deg diagonal), recorded with the accelerometer. The
# correction under test is loaded as a constant per-direction profile before
# the pass, at a standstill. The lock-in per direction gives the complex
# amplitude of every harmonic; calibrate.Point decides what to try next.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import math
import os
import time

import numpy as np

from . import calibrate as cal
from . import coolstep
from . import engine as eng
from . import tables
from . import verify as ver
from .. import sensors
from ..analysis import orders

SETTLE = 0.25
CAL_RAMP = 3.0       # mm/s: full correction from here on during the passes


POSITIONS_AT_ONCE = 4000


class RunError(Exception):
    pass


HARMONICS_MAX = 16          # the highest harmonic order a list may name
HARMONICS_MOST = 8          # and how many it may name (the helper's slots)


def _parse_list(text, option, example, integer=False):
    """Numbers separated by commas typed into OPTION= (0.44.0): anything
    else is a RunError naming the option, never an internal error."""
    raw = str(text).strip()
    if not raw:
        raise RunError("%s is empty; give numbers separated by commas, such as "
                       "%s=%s" % (option, option, example))
    out = []
    for part in raw.split(","):
        s = part.strip()
        try:
            v = int(s) if integer else float(s)
        except ValueError:
            raise RunError("%s=%s: %r is not a %snumber; give numbers separated "
                           "by commas, such as %s=%s"
                           % (option, raw, s, "whole " if integer else "",
                              option, example))
        if not math.isfinite(v):
            raise RunError("%s=%s: %r is not a usable number" % (option, raw, s))
        out.append(v)
    return out


def parse_harmonics(text, most=HARMONICS_MOST):
    """HARMONICS=1,2,4 -> [1, 2, 4]: whole numbers 1..16, at most 8."""
    hs = _parse_list(text, "HARMONICS", "1,2,4", integer=True)
    if any(not 1 <= h <= HARMONICS_MAX for h in hs):
        raise RunError("HARMONICS=%s: each harmonic must be 1 to %d"
                       % (text, HARMONICS_MAX))
    hs = sorted(set(hs))
    if len(hs) > most:
        raise RunError("HARMONICS=%s: at most %d harmonics" % (text, most))
    return hs


def parse_speeds(text, most=None):
    """SPEEDS=30,60,90 -> sorted motor speeds, every one above 0; with most,
    no more than that many (the helper's table length)."""
    vs = _parse_list(text, "SPEEDS", "30,60,90")
    if any(v <= 0. for v in vs):
        raise RunError("SPEEDS=%s: every speed must be above 0" % text)
    vs = sorted(set(vs))
    if most is not None and len(vs) > most:
        raise RunError("SPEEDS=%s: %d speeds; a phase table holds at most %d, "
                       "so give %d or fewer" % (text, len(vs), most, most))
    return vs


class PhaseRunner:
    def __init__(self, ml, control):
        self.ml = ml                     # klippy_extras MotionCal instance
        self.control = control           # phase.control.PhaseControl
        self.printer = ml.printer
        self.partial = {}                # results of motors already done
        self.direct = True               # False inside the Everything sequence

    # -- which sensor -----------------------------------------------------------
    def _chip(self, gcmd, profile=None):
        """(name, object, why) of the one accelerometer a phase test records.

        PHASE_CHIP= names it outright. Otherwise CHIP= does when the command
        is a phase command itself (inside the Everything sequence CHIP lists
        the sensors of the other tests). A verification with neither uses the
        sensor its table was calibrated with, so the check is like for like.
        Last comes the printer's default: accel_chips, else the first
        accelerometer found."""
        def lookup(name):
            obj = self.printer.lookup_object(name, None)
            return obj if obj is not None and hasattr(
                obj, "start_internal_client") else None
        want = gcmd.get("PHASE_CHIP", None)
        if want:
            want = want.split(",")[0].strip()
            obj = lookup(want)
            if obj is None:
                raise RunError("accelerometer [%s] unavailable" % want)
            return want, obj, "chosen for the phase test"
        listed = gcmd.get("CHIP", None)
        if listed and self.direct:
            name, obj = self.ml._chips(gcmd)[0]
            more = len([n for n in listed.split(",") if n.strip()]) > 1
            return name, obj, ("first of the sensors listed; a phase test "
                               "records one" if more else "as asked")
        made = ((profile.meta or {}).get("chip") if profile is not None
                else None)
        if made:
            obj = lookup(made)
            if obj is not None:
                return made, obj, "the sensor this table was calibrated with"
        name, obj = self.ml._chips(gcmd)[0]
        if made:
            return name, obj, ("the table was calibrated with [%s], which is "
                               "not available now" % made)
        return name, obj, "the printer's default"

    # -- geometry -------------------------------------------------------------
    def _motor_setup(self, gcmd, name, center):
        th = self.ml._toolhead()
        kin = th.get_kinematics()
        steppers = {s.get_name(): s for s in kin.get_steppers()}
        from .. import kinematics
        grads = kinematics.gradients_from(list(steppers.values()), center)
        try:
            u = kinematics.motor_direction(grads, name)
        except kinematics.KinematicsError as e:
            # 0.44.0: a CoreXZ motor (it moves Z) is refused, not a shutdown
            raise RunError("%s; phase correction is for motors that move "
                           "X and Y only" % (e,))
        motor = self.control.engine.motors[name]
        period = motor.period()
        ref = motor.reference()
        if not period or ref is None:
            raise RunError("%s: electrical angle unknown (%s)"
                           % (name, motor.mute_state() or "no TMC phase data"))
        un = float(math.hypot(u[0], u[1]))
        half = float("inf")
        for i, ax in enumerate(("x", "y")):
            if abs(u[i]) > 1e-9:
                lim = self.ml.info["axes"][ax]
                room = min(center[i] - lim["min"], lim["max"] - center[i]) - 10.
                half = min(half, room / abs(u[i]))
        return {"name": name, "stepper": steppers[name], "motor": motor,
                "u": u, "un": un, "half": half, "period": period,
                "turn0": ref[2]}

    def _plan_speeds(self, gcmd, geo, default, accel, extend_to=None):
        """(speeds, skipped, note). MAX_SPEED is a toolhead speed: below the
        end of the standard list it shortens the list, above it the list is
        continued up to it (0.40.0; before, it could only shorten).
        extend_to: a motor speed the list should reach anyway (verification
        follows the table it checks)."""
        req = gcmd.get("SPEEDS", None)
        if req is not None and not str(req).strip():
            req = None
        speeds = parse_speeds(req, self._max_speeds()) if req else default
        vmax, _ = self.ml._cfg_limits()
        asked = gcmd.get_float("MAX_SPEED", None, above=5.)
        max_th = vmax if asked is None else asked
        std_top = default[-1] if default else 0.
        if not req and speeds:
            top = extend_to or 0.
            if asked is not None:
                top = max(top, min(vmax, asked) / geo["un"])
            if top > speeds[-1]:
                speeds = cal.extend_speeds(speeds, top)
        ok, skipped = [], []
        for v in speeds:
            if v * geo["un"] > min(vmax, max_th) + 1e-6:
                skipped.append((v, "toolhead %.0f mm/s above the limit"
                                % (v * geo["un"])))
                continue
            ramp = v * v / (accel / geo["un"])
            cruise = self._cruise(v, geo)
            if cruise + ramp > 2. * geo["half"] or cruise < 20. * geo["period"]:
                skipped.append((v, "not enough travel for a clean cruise"))
                continue
            ok.append(v)
        note = None
        if asked is not None and not req and ok and \
                asked / geo["un"] > std_top * 1.02:
            want = min(vmax, asked) / geo["un"]
            if ok[-1] > std_top * 1.02 and ok[-1] >= want * 0.93:
                note = ("MAX_SPEED=%g: speeds added up to %g mm/s of motor "
                        "speed (the standard list ends at %g)"
                        % (asked, ok[-1], std_top))
            elif ok[-1] > std_top * 1.02:
                note = ("MAX_SPEED=%g asks for motor speeds up to %g mm/s; "
                        "reached %g, the faster ones were skipped (see the "
                        "skipped speeds)" % (asked, want, ok[-1]))
            elif want > std_top * 1.02:
                note = ("MAX_SPEED=%g changed nothing: every speed above "
                        "the standard list's %g mm/s was skipped (see the "
                        "skipped speeds)" % (asked, std_top))
            else:
                note = ("MAX_SPEED=%g changed nothing: the standard list "
                        "already reaches the ceiling" % asked)
            if asked > vmax:
                note += ("; the printer's max_velocity of %g mm/s is the "
                         "ceiling" % vmax)
        return ok, skipped, note

    def _max_speeds(self):
        """How many speeds a user list may have: what one table series can
        hold, less the two end points a table adds (0.44.0)."""
        try:
            mp = int(self.control.engine.native.max_pts)
        except Exception:
            return None
        return max(1, mp - 2)

    def _max_harmonics(self):
        try:
            return min(HARMONICS_MOST, int(self.control.engine.native.max_harm))
        except Exception:
            return HARMONICS_MOST

    def _pass_seconds(self, v, geo, accel):
        a = accel / geo["un"]
        L = self._cruise(v, geo) + v * v / a
        stroke = L / v + v / a
        return 2. * stroke + 3. * SETTLE + 0.1 + 1.5     # + travel back

    def _cruise(self, v, geo):
        want = max(self.ml.survey_cruise_s * v, 40. * geo["period"])
        return want

    # -- one pass ---------------------------------------------------------------
    def _load_constant(self, geo, corr):
        """corr: {"pos": {h: c}, "neg": {h: c}} in lock-in convention."""
        series = {d: {} for d in tables.DIRS}
        harm = set()
        for d in tables.DIRS:
            for h, c in corr.get(d, {}).items():
                re, im = cal.to_table(c)
                series[d][h] = [[10., re, im]]
                harm.add(h)
        motor = geo["motor"]
        prof = tables.MotorProfile(
            geo["name"], sorted(harm) or [1], geo["period"],
            series if harm else {d: {1: [[10., 0., 0.]]} for d in tables.DIRS},
            gain=(0.05, CAL_RAMP, 0., 0.),
            fingerprint=eng.driver_fingerprint(motor.tmc),
            source="calibration pass",
            meta=dict(_cool_meta(motor), ramp_speed=CAL_RAMP))
        self.control.engine.load(geo["name"], prof)
        if not motor.attached:
            self.control.engine.set_enabled([geo["name"]], True)
        motor.sync()
        if motor.mute_reason is not None:
            raise RunError("%s: correction held back: %s"
                           % (geo["name"], motor.mute_reason))

    def _pass(self, geo, center, v, accel, chip):
        th = self.ml._toolhead()
        u, un = geo["u"], geo["un"]
        ramp = v * v / (accel / un)
        L = self._cruise(v, geo) + ramp
        p0 = [center[0] - u[0] * L / 2., center[1] - u[1] * L / 2., center[2]]
        p1 = [center[0] + u[0] * L / 2., center[1] + u[1] * L / 2., center[2]]
        vmax, _ = self.ml._cfg_limits()
        self.ml._set_limits(vmax, min(accel, 5000.))
        self.ml._move(p0, self.ml.travel_speed)
        th.dwell(SETTLE)
        client = sensors.start_client(chip[1])
        th.dwell(.1)
        self.ml._set_limits(vmax, accel)
        self.ml._move(p1, v * un)
        th.dwell(SETTLE)
        self.ml._move(p0, v * un)
        th.dwell(SETTLE)
        client.finish_measurements()
        th.flush_step_generation()

        s = self._off(sensors.take_samples, client)
        if len(s) < 100:
            raise RunError("no samples from [%s] at %g mm/s" % (chip[0], v))
        # The stepper's past positions come from Klipper itself, so they are
        # read here, on its loop: a few thousand at a time with a breath in
        # between (a slow pass has some 40,000 samples).
        st = geo["stepper"]
        mcu = np.empty(len(s), dtype=np.int64)
        times = s[:, 0]
        for i in range(0, len(s), POSITIONS_AT_ONCE):
            for j in range(i, min(i + POSITIONS_AT_ONCE, len(s))):
                mcu[j] = st.get_past_mcu_position(times[j])
            settle = getattr(self.ml, "settle", None)
            if settle:
                settle(0.05)
        return s, mcu

    def _off(self, func, *args):
        """Off Klipper's main loop where the host offers that."""
        offload = getattr(self.ml, "offload", None)
        return offload(func, *args) if offload else func(*args)

    def _lockin(self, geo, s, mcu, v, harmonics):
        """{dir: {h: (a, noise_acc, scatter_acc)}} plus per-direction details.

        noise_acc: the stroke's noise between the harmonics, one figure for
        all of them (as until 0.40.3; the size gates and the noise floor of
        a verification use it). scatter_acc (0.41.0): what this one reading
        of the harmonic is expected to scatter by from stroke to stroke
        (calibrate.stroke_scatter: the noise at the orders next to the
        harmonic and the part that goes with the harmonic's own size)."""
        st = geo["stepper"]
        period_steps = int(round(geo["period"] / st.get_step_dist()))
        offset = geo["turn0"] * period_steps
        out, info = {}, {}
        for sign, d in ((1, "pos"), (-1, "neg")):
            r = orders.analyze_stroke(
                s[:, 0], s[:, 1:4], mcu, step_dist=st.get_step_dist(),
                period_steps=period_steps, u_xy=geo["u"], speed=v, sign=sign,
                phase_offset=offset, harmonics=harmonics, near_noise=True)
            info[d] = r
            if not r.get("ok"):
                out[d] = {}
                continue
            m = {}
            for h in r["measured"]:
                e = r["harmonics"][str(h)]["along"]
                m[h] = (e["accel"] * complex(math.cos(e["phase"]),
                                             math.sin(e["phase"])),
                        r["noise_accel"]["along"],
                        cal.stroke_scatter(r["noise_near"][str(h)],
                                           e["accel"],
                                           r["harmonics"][str(h)]["freq"]))
            out[d] = m
        return out, info

    # -- CoolStep (0.40.3) ------------------------------------------------------------
    def _coolstep(self, gcmd, meta, name, speeds=None, warn=False):
        """Note in the run's record what CoolStep is doing on this motor
        (meta["phase"]["coolstep"][name], see coolstep.describe) and, for a
        calibration, say so when it is acting: on the console before the
        passes and as a warning in the report. A warning, not a refusal.
        Never stops a run: what cannot be read is left out."""
        try:
            d = self.control.coolstep(name)
        except Exception:
            d = None
        if d is None:
            return None
        if warn:
            now, after = coolstep.warn(name, d, speeds)
            if now:
                self.ml._msg(gcmd, now)
                # discovery's shorter line about the same motor is replaced
                warnings = meta.setdefault("warnings", [])
                warnings[:] = [w for w in warnings
                               if not w.startswith("%s: CoolStep " % name)]
                warnings.append(after)
        meta.setdefault("phase", {}).setdefault("coolstep", {})[name] = d
        return d

    # -- calibration ----------------------------------------------------------------
    def calibrate(self, gcmd, run_dir, meta, center):
        engine = self.control.engine
        names = self.ml._motor_names(gcmd)
        harm_req = gcmd.get("HARMONICS", None)
        harmonics = (parse_harmonics(harm_req, self._max_harmonics())
                     if harm_req is not None and str(harm_req).strip()
                     else [1, 2, 4])
        _, amax = self.ml._cfg_limits()
        accel = min(gcmd.get_float("ACCEL", self.ml.survey_accel, above=100.),
                    amax)
        cname, cobj, cwhy = self._chip(gcmd)
        chip = (cname, cobj)
        self.ml._msg(gcmd, "sensor: %s (%s)" % (cname, cwhy))
        results = self.partial = {}
        for mi, name in enumerate(names):
            self.ml.web.set_span(mi / float(len(names)),
                                 (mi + 1) / float(len(names)))
            if name not in engine.motors:
                raise RunError("%s has no phase correction" % name)
            geo = self._motor_setup(gcmd, name, center)
            speeds, skipped, speed_note = self._plan_speeds(
                gcmd, geo, cal.default_speeds(geo["period"]), accel)
            if not speeds:
                raise RunError("%s: no speed fits the bed and limits" % name)
            self.ml._msg(gcmd, "%s calibration: %d speeds %g-%g mm/s, harmonics "
                         "%s, accel %.0f" % (name, len(speeds), speeds[0],
                                             speeds[-1], ",".join(
                                                 "H%d" % h for h in harmonics),
                                             accel))
            for v, why in skipped:
                self.ml._msg(gcmd, "%s %g mm/s skipped: %s" % (name, v, why))
            if speed_note:
                self.ml._msg(gcmd, "%s: %s" % (name, speed_note))
            est = sum(6 * self._pass_seconds(v, geo, accel) for v in speeds)
            # a speed whose probes disagree is measured once more: baseline
            # and three probes again, shared by the two directions
            more = sum(4 * self._pass_seconds(v, geo, accel) for v in speeds)
            self.ml._msg(gcmd, "%s: about %.0f min (4-7 passes per speed). A "
                         "speed where the test passes disagree on a harmonic "
                         "of %g um or more is measured once more (4 passes); "
                         "if that happened at every speed it would add %.0f "
                         "min" % (name, est / 60., cal.REMEASURE_MIN_UM,
                                  more / 60.))
            cool = self._coolstep(gcmd, meta, name, speeds, warn=True)
            prev = engine.motors[name].profile
            was_on = engine.motors[name].attached
            raw = {"t": [], "xyz": [], "mcu": [], "offsets": [], "passes": []}
            points = {d: [] for d in tables.DIRS}
            extra_speeds = set()        # speeds that got a second set
            try:
                for k, v in enumerate(speeds):
                    self.ml.web.progress(k / float(len(speeds)),
                                         "%s calibration %g mm/s (%d/%d)" % (
                                             name, v, k + 1, len(speeds)))
                    pts = {d: cal.Point(v, d, harmonics, geo["period"])
                           for d in tables.DIRS}
                    while True:
                        self.ml._stop_point()
                        corr = {d: pts[d].next_correction() for d in pts}
                        if all(c is None for c in corr.values()):
                            break
                        apply = {d: (c if c is not None
                                     else pts[d].applied_now())
                                 for d, c in corr.items()}
                        self._load_constant(geo, apply)
                        s, mcu = self._pass(geo, center, v, accel, chip)
                        meas, _ = self._off(self._lockin, geo, s, mcu, v,
                                                  harmonics)
                        raw["offsets"].append(sum(len(a) for a in raw["t"]))
                        raw["t"].append(s[:, 0].copy())
                        raw["xyz"].append(s[:, 1:4].astype(np.float32))
                        raw["mcu"].append(mcu)
                        raw["passes"].append({"speed": v, "applied": {
                            d: {str(h): cal.to_table(c) for h, c in apply[d].items()}
                            for d in apply}})
                        asks = []       # both directions share the four passes
                        for d in pts:
                            if corr[d] is not None:
                                pts[d].add(apply[d], meas.get(d, {}))
                                again = pts[d].remeasuring()
                                if again and len(pts[d].passes) == 4:
                                    extra_speeds.add(v)
                                    asks += ["%s H%d (%.2f um)" % (
                                        "+" if d == "pos" else "-", h,
                                        cal.um(abs(pts[d].state[h]["d"]),
                                               pts[d].freq(h)))
                                        for h in again]
                        if asks:
                            # one line for the speed, whichever directions ask
                            asks.sort(key=lambda x: not x.startswith("+"))
                            gcmd.respond_info(
                                "MotionCal: %s %g mm/s: the test passes "
                                "disagree on %s; measuring this speed once "
                                "more (4 passes)" % (name, v, ", ".join(asks)))
                    line = []
                    for d in tables.DIRS:
                        sm = pts[d].summary()
                        points[d].append(sm)
                        parts = []
                        for h in harmonics:
                            r = sm["harmonics"][str(h)]
                            if "before_um" in r:
                                why = cal.tried_note(r)
                                parts.append("H%d %.2f->%.2f%s%s" % (
                                    h, r["before_um"], r["after_um"],
                                    "" if r["status"] == "accepted"
                                    else "(%s%s)" % (r["status"],
                                                     ": " + why if why else ""),
                                    "(measured twice)" if r.get("remeasured")
                                    else "(second set not readable)"
                                    if r.get("second_unread") else ""))
                            else:
                                parts.append("H%d (%s)" % (h, r["status"]))
                        line.append("%s %s" % ("+" if d == "pos" else "-",
                                               ", ".join(parts)))
                    gcmd.respond_info("MotionCal: %s [%d/%d] %g mm/s: %s um"
                                      % (name, k + 1, len(speeds), v,
                                         " | ".join(line)))
            finally:
                # back to what was there before the passes
                engine.load(name, prev)
                if not was_on or prev is None:
                    engine.set_enabled([name], False)
            # Building the table and writing every pass of this motor to disk
            # took 10-13 s on a Pi 4. Until 0.22.1 that ran on Klipper's main
            # loop, right before the next motor's first pass.
            fingerprint = eng.driver_fingerprint(geo["motor"].tmc)
            # what CoolStep is doing, kept with the table (see coolstep.py)
            # ... and the MotionCal version that built it (0.41.0), so that a
            # later verification can say when a table predates a rule change
            table_meta = dict(_cool_meta(geo["motor"]), chip=cname,
                              built_by=_version())
            step_dist = geo["stepper"].get_step_dist()
            prev_dict = prev.to_dict() if prev else None

            def work_out():
                from .. import runs
                # 0.41.0: with every speed done, a newly admitted point
                # between two good ones gives way to the value filled in
                # from them (cal.left_out); marked before anything below is
                # worked out, so that it all describes the table as built
                filled = cal.keep_neighbours(points, harmonics)
                prof = cal.build_profile(
                    name, geo["period"], harmonics, points,
                    fingerprint=fingerprint,
                    source="MotionCal calibration %s" % meta["run_id"],
                    meta=table_meta)
                pd = prof.to_dict() if prof else None
                res = {"speeds": speeds, "skipped": skipped,
                       "speed_note": speed_note,
                       "u": list(geo["u"]), "chip": cname,
                       "period_mm": geo["period"], "harmonics": harmonics,
                       "points": points, "accel": accel,
                       "expected": {d: cal.expected_reduction(points[d])
                                    for d in tables.DIRS},
                       "intervals": [x for d in tables.DIRS for h in harmonics
                                     if h not in cal.single_value_harmonics(pd, d)
                                     for x in [dict(i, dir=d) for i in
                                               cal.interval_checks(points[d], h)]],
                       "previous": prev_dict, "profile": pd,
                       "coolstep": cool,
                       # 0.41.0: points measured twice (see Point._fit) and
                       # what that cost
                       "remeasured": cal.remeasured_points(points),
                       "extra_passes": 4 * len(extra_speeds),
                       # ... and points that only the scatter rule let
                       # through the residual gate (kept only if a measured
                       # pass halved the harmonic: cal.IMPROVE_SCATTER)
                       "by_scatter": cal.scatter_points(points),
                       # ... and points left out of the table because the
                       # value filled in from both neighbours was kept
                       "kept_neighbours": filled}
                return prof, res

            def save_raw():
                # 0.44.0: written after the table is stored; a full disk
                # here costs the raw recording only, never the table
                from .. import runs
                try:
                    runs.save_npz(
                        os.path.join(run_dir, runs.RAW, "phasecal_%s.npz" % name),
                        {"t": np.concatenate(raw["t"]),
                         "xyz": np.concatenate(raw["xyz"]),
                         "mcu": np.concatenate(raw["mcu"]),
                         "offsets": np.array(raw["offsets"], dtype=np.int64)},
                        {"stepper": name, "u": list(geo["u"]),
                         "step_dist": step_dist, "period_mm": geo["period"],
                         "turn0": geo["turn0"], "passes": raw["passes"]})
                    return None
                except (OSError, ValueError) as e:
                    return "%s: %s" % (type(e).__name__, e)
            prof, res = self._off(work_out)
            if res["remeasured"]:
                kept, left = cal.outcome(res["remeasured"])
                self.ml._msg(gcmd, "%s: %d point%s measured twice (%d extra "
                             "passes), %d of them corrected%s" % (
                                 name, len(res["remeasured"]),
                                 "" if len(res["remeasured"]) == 1 else "s",
                                 res["extra_passes"], kept, _left(left)))
            if res["by_scatter"]:
                n = len(res["by_scatter"])
                kept, left = cal.outcome(res["by_scatter"])
                self.ml._msg(gcmd, "%s: %d point%s whose test passes "
                             "disagreed by no more than their expected "
                             "scatter explains; such a point is corrected "
                             "only if a measured pass halves the harmonic: "
                             "%d corrected%s" % (
                                 name, n, "" if n == 1 else "s", kept,
                                 _left(left)))
            if res["kept_neighbours"]:
                at = ["%s H%d %g mm/s" % ("+" if x["dir"] == "pos" else "-",
                                          x["h"], x["speed"])
                      for x in res["kept_neighbours"]]
                self.ml._msg(gcmd, "%s: %d point%s measured, but the value "
                             "filled in from the neighbouring speeds was "
                             "kept, because the points on both sides are "
                             "good: %s" % (name, len(at),
                                           "" if len(at) == 1 else "s",
                                           ", ".join(at)))
            if prof is None:
                self.ml._msg(gcmd, "%s: no point accepted; the previous profile "
                             "is kept" % name)
            else:
                # checked before it is stored: a table the helper cannot
                # hold is refused with the old one left in place
                try:
                    geo["motor"].check_profile(prof)
                except eng.PhaseError as e:
                    raise RunError("%s: the new table cannot be used (%s); the "
                                   "previous one is kept" % (name, e))
                try:
                    self.control.store.save(prof)
                except OSError as e:
                    raise RunError("%s: the new table could not be stored (%s: "
                                   "%s); the previous one is kept"
                                   % (name, type(e).__name__, e))
                engine.load(name, prof)
                released = getattr(self.control, "released", None)
                if released is not None:
                    released(name, gcmd)    # Off no longer holds
                engine.set_enabled([name], True)
                self.ml._msg(gcmd, "%s: profile saved (%d table points) and "
                             "switched on" % (name, prof.point_count()))
            lost = self._off(save_raw)
            if lost:
                w = ("%s: the raw recording of the calibration was not saved "
                     "(%s); the table is stored. Free some space on the "
                     "printer's storage" % (name, lost))
                meta.setdefault("warnings", []).append(w)
                self.ml._msg(gcmd, "warning: " + w)
            results[name] = res
        return results

    # -- verification ------------------------------------------------------------------
    def verify(self, gcmd, run_dir, meta, center):
        engine = self.control.engine
        names = self.ml._motor_names(gcmd)
        repeats = gcmd.get_int("REPEATS", 3, minval=2, maxval=10)
        _, amax = self.ml._cfg_limits()
        accel = min(gcmd.get_float("ACCEL", self.ml.survey_accel, above=100.),
                    amax)
        results = self.partial = {}
        told = None
        for mi, name in enumerate(names):
            self.ml.web.set_span(mi / float(len(names)),
                                 (mi + 1) / float(len(names)))
            motor = engine.motors.get(name)
            if motor is None or motor.profile is None:
                # one motor without a table must not stop the other's check
                if not any(engine.motors.get(n) is not None
                           and engine.motors[n].profile is not None
                           for n in names):
                    raise RunError("%s: no phase profile to verify" % name)
                self.ml._msg(gcmd, "%s: no phase profile, not verified" % name)
                continue
            cname, cobj, cwhy = self._chip(gcmd, motor.profile)
            chip = (cname, cobj)
            if told != cname:
                told = cname
                self.ml._msg(gcmd, "sensor: %s (%s)" % (cname, cwhy))
            geo = self._motor_setup(gcmd, name, center)
            speeds, skipped, _note = self._plan_speeds(
                gcmd, geo, ver.default_speeds(geo["period"]), accel,
                extend_to=motor.profile.top_speed())
            self._coolstep(gcmd, meta, name)
            harmonics = list(motor.profile.harmonics)
            sched = ver.schedule(speeds, repeats, seed=int(time.time()))
            self.ml._msg(gcmd, "%s verification: %d speeds x %d repeats, OFF/ON "
                         "interleaved (%d passes)" % (name, len(speeds), repeats,
                                                     len(sched)))
            est = sum(self._pass_seconds(v, geo, accel) for v, _, _ in sched)
            self.ml._msg(gcmd, "%s: about %.0f min" % (name, est / 60.))
            was_on = motor.attached
            # 0.44.0: a table that is held back (driver setup changed, angle
            # unknown...) would make the ON passes equal the OFF passes and
            # the verdict meaningless: refused with the reason instead
            why = self._held_back(name, motor, was_on)
            if why is not None:
                text = ("%s: correction held back: %s; nothing to verify. "
                        "Calibrate again after a driver setting change"
                        % (name, why))
                if len(names) == 1 or not any(
                        engine.motors.get(n) is not None
                        and engine.motors[n].profile is not None
                        for n in names if n != name):
                    raise RunError(text)
                self.ml._msg(gcmd, text)
                continue
            rows = []
            raw = {"t": [], "xyz": [], "mcu": [], "offsets": [], "passes": []}
            try:
                for i, (v, rep, arm) in enumerate(sched):
                    self.ml._stop_point()
                    self.ml.web.progress(i / float(len(sched)),
                                         "%s verification %g mm/s, %s (%d/%d)"
                                         % (name, v, arm, i + 1, len(sched)))
                    engine.set_enabled([name], arm == "on")
                    if arm == "on":
                        motor.sync()
                        if motor.mute_reason is not None:
                            raise RunError(
                                "%s: correction held back during the "
                                "verification: %s; the result would mean "
                                "nothing, so it was stopped"
                                % (name, motor.mute_reason))
                    s, mcu = self._pass(geo, center, v, accel, chip)
                    raw["offsets"].append(sum(len(a) for a in raw["t"]))
                    raw["t"].append(s[:, 0].copy())
                    raw["xyz"].append(s[:, 1:4].astype(np.float32))
                    raw["mcu"].append(mcu)
                    raw["passes"].append({"speed": v, "repeat": rep, "arm": arm})
                    meas, info = self._off(self._lockin, geo, s, mcu, v,
                                                 harmonics)
                    row = {"speed": v, "repeat": rep, "arm": arm, "dirs": {}}
                    for d, r in info.items():
                        if not r.get("ok"):
                            continue
                        f = lambda h: h * v / geo["period"]
                        hs = {str(h): cal.um(abs(meas[d][h][0]), f(h))
                              for h in meas[d]}
                        noise = {str(h): cal.um(meas[d][h][1], f(h))
                                 for h in meas[d]}
                        row["dirs"][d] = {
                            "harm_um": math.sqrt(sum(x * x for x in hs.values())),
                            "harm_noise_um": math.sqrt(sum(
                                x * x for x in noise.values())),
                            "per_h": hs, "noise_um": noise,
                            "broad_um": self._off(
                                self._broadband, geo, s, mcu, v,
                                1 if d == "pos" else -1)}
                    rows.append(row)
                    if (i + 1) % 10 == 0 or i + 1 == len(sched):
                        gcmd.respond_info("MotionCal: %s verification %d/%d"
                                          % (name, i + 1, len(sched)))
            finally:
                engine.set_enabled([name], was_on)
                if raw["t"]:
                    step_dist = geo["stepper"].get_step_dist()

                    def save():
                        from .. import runs
                        return runs.save_npz(
                            os.path.join(run_dir, runs.RAW,
                                         "phasever_%s.npz" % name),
                            {"t": np.concatenate(raw["t"]),
                             "xyz": np.concatenate(raw["xyz"]),
                             "mcu": np.concatenate(raw["mcu"]),
                             "offsets": np.array(raw["offsets"],
                                                 dtype=np.int64)},
                            {"stepper": name, "u": list(geo["u"]),
                             "step_dist": step_dist,
                             "period_mm": geo["period"], "turn0": geo["turn0"],
                             "passes": raw["passes"]})
                    try:
                        self._off(save)
                    except (OSError, ValueError) as e:
                        # 0.44.0: a full disk costs the raw data only
                        w = ("%s: the raw recording of the verification was "
                             "not saved (%s: %s)" % (name, type(e).__name__, e))
                        meta.setdefault("warnings", []).append(w)
                        self.ml._msg(gcmd, "warning: " + w)
            made = (motor.profile.meta or {}).get("chip")
            profile = motor.profile

            def work_out():
                # the statistics and the look into the calibration's record
                # (a small file): not on Klipper's loop
                res = {"speeds": speeds, "skipped": skipped,
                       "repeats": repeats,
                       "harmonics": harmonics, "rows": rows, "chip": cname,
                       "calibrated_with": made,
                       "profile": profile.to_dict(),
                       "harm": ver.summarize(rows, "harm_um", "harm_noise_um"),
                       "broad": ver.summarize(rows, "broad_um"),
                       "per_h": {str(h): ver.summarize(
                           ver.harmonic_rows(rows, h), "x", "n")
                           for h in harmonics}}
                # 0.41.0: each harmonic in each direction on its own, and
                # what stands out there (made worse, or not reduced)
                res["per_h_dir"] = {str(h): {d: ver.summarize(
                    ver.harmonic_rows(rows, h, d), "x", "n")
                    for d in tables.DIRS} for h in harmonics}
                res["findings"] = ver.harmonic_findings(
                    res["per_h_dir"],
                    corrected=lambda h, d: any(
                        p[1] or p[2] for p in profile.series(d, h)),
                    both=res["per_h"])
                res["built_by"] = built_by(profile, os.path.dirname(run_dir))
                # ACTION=REBUILD is named only for a table it can rebuild
                # ... and only for a table from before the last change to
                # the table rules (cal.TABLE_RULES_SINCE): a later one would
                # come out the same
                res["advice"] = ver.findings_advice(
                    res["findings"], res["built_by"], _version(),
                    rebuild=cal.calibration_run_of(profile) is not None,
                    rules_since=cal.TABLE_RULES_SINCE)
                return res
            res = self._off(work_out)
            st_info = res["harm"]
            ci = st_info.get("total_ci")
            self.ml._msg(gcmd, "%s: motor harmonics %s%s (log-speed area), "
                         "all vibration %s" % (
                             name, _pct(st_info["total"]),
                             " (likely between %s and %s)" % (
                                 _pct(ci[0]), _pct(ci[1])) if ci else "",
                             _pct(res["broad"]["total"])))
            for f in res["findings"]:
                if f["kind"] == "worse":
                    self.ml._msg(gcmd, "%s: %s" % (name, f["text"]))
            if res["advice"]:
                self.ml._msg(gcmd, "%s: %s" % (name, res["advice"]))
            results[name] = res
        return results

    def _held_back(self, name, motor, was_on):
        """Why the table of this motor cannot be applied now (None: it can).
        Switches it on for a moment to ask, then back as it was."""
        engine = self.control.engine
        try:
            engine.set_enabled([name], True)
            motor.sync()
            return motor.mute_reason
        finally:
            if not was_on:
                engine.set_enabled([name], False)

    def _broadband(self, geo, s, mcu, v, sign):
        st = geo["stepper"]
        t = s[:, 0]
        pos = mcu * st.get_step_dist()
        idx = orders.cruise_indices(t, pos, v, sign, geo["period"])
        if len(idx) < 64:
            return None
        u = np.asarray(geo["u"][:2], float)
        e = u / np.linalg.norm(u)
        along = s[idx, 1] * e[0] + s[idx, 2] * e[1]
        fs = (len(t) - 1) / (t[-1] - t[0])
        return ver.broadband_um(t[idx], along, 20., min(1400., .375 * fs))


def _pct(x):
    return "-" if x is None else "%+.0f %%" % (100. * x)


def built_by(profile, runs_dir):
    """The MotionCal version that built this table, or None when that is
    not known. Tables since 0.41.0 record it. For an older table it is the
    version that ran its calibration, read from that run's own record when
    the run is still there; not for a table that was rebuilt later
    (ACTION=REBUILD), whose builder went unrecorded before 0.41.0."""
    meta = getattr(profile, "meta", None) or {}
    if meta.get("built_by"):
        return str(meta["built_by"])
    if meta.get("rebuilt"):
        return None
    # the run id in the table's source (tables from before the project was
    # renamed say "MotionLab calibration <run>")
    import re
    src = getattr(profile, "source", None) or ""
    m = re.search(r"calibration (\d{8}-\d{6}(?:-\d+)?)\s*$", src)
    rid = m.group(1) if m else None
    if not rid:
        return None
    try:
        import json
        with open(os.path.join(runs_dir, rid, "meta.json")) as f:
            v = json.load(f).get("version")
        return str(v) if v else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _left(n):
    """End of a console count: points left to their neighbours' value."""
    return (", %d left to the value filled in from the neighbouring speeds"
            % n if n else "")


def _version():
    try:
        from .. import __version__
        return __version__
    except Exception:
        return None


def _cool_meta(motor):
    """{"coolstep": record} for a table's meta ({} when the driver has no
    semin or the motor object cannot say)."""
    try:
        rec = motor.coolstep()
    except Exception:
        rec = None
    return {"coolstep": rec} if rec is not None else {}
