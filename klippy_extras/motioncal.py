# MotionCal Klipper module
#
# Measures and records; changes nothing on the printer. It never writes
# driver registers or printer.cfg and applies no correction. Every test saves
# raw data to a run folder; the analysis runs in a background process (so
# Klipper stays responsive) and writes results.json, report.html and a zip of
# the whole run that can be shared and re-analysed offline.
#
# Commands:
#   MOTIONCAL_STATUS            what MotionCal found in printer.cfg
#   MOTIONCAL_DRIVER_SNAPSHOT   record every TMC driver's settings (no motion)
#   MOTIONCAL_ACCEL_CHECK       sample rate, noise, gravity, axes_map
#   MOTIONCAL_TEST_SHAPER AXIS=X|Y   input shaper sweep
#   MOTIONCAL_TEST_BELTS        CoreXY belt paths A and B
#   MOTIONCAL_MOTOR_SURVEY [STEPPER=] [SPEEDS=] [MAX_SPEED=] [ACCEL=]
#                               phase-off motor vibration across speeds
#   MOTIONCAL_COLLECT [SKIP=]   all of the above in one run
#   MOTIONCAL_ANALYZE [RUN=]    re-run the analysis of a run (default: latest)
# Every command that moves the printer needs CONFIRM=1.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import json
import math
import re
import logging
import multiprocessing
import os
import sys
import threading
import time
import traceback

_PKG = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if _PKG not in sys.path:
    sys.path.insert(0, _PKG)

import numpy as np  # noqa: E402

from motioncal import (__version__, cfgsave, discovery, drivercalc,  # noqa: E402
                       kinematics, memory, motion, runs, sensors, shaper_save)
from motioncal.phase import outcomes  # noqa: E402
from motioncal.analysis import survey  # noqa: E402

DIRS = {"x": (1.0, 0.0), "y": (0.0, 1.0), "a": (1.0, 1.0), "b": (1.0, -1.0)}
TESTS = ("drivers", "accel", "axes", "shaper_x", "shaper_y", "belts",
         "vibrations", "motors")
MARGIN = 10.0          # mm kept from every axis limit
SETTLE = 0.25          # s still before and after each measured stroke


class LoopWatch:
    """Measures how long Klipper's main loop goes without running, while a
    MotionCal run is under way. A timer asks to be woken every TICK seconds;
    how late it is woken is how long the loop was held up. Klipper and Kalico
    prepare steps well under a second ahead, so a hold of about half a second
    during motion ends in "Timer too close".

    To say what held the loop, a small thread notes every SAMPLE seconds
    where the main thread is; a hold is reported with the place seen most
    often during it."""
    TICK = 0.05
    NOTE = 0.10             # holds longer than this are counted and listed
    SAMPLE = 0.025

    def __init__(self, reactor, stage=None, moving=None):
        self.reactor = reactor
        self.stage = stage or (lambda: "")
        # moving(eventtime): True while queued motion has not finished. A
        # hold while the toolhead stands still delays nothing on the board;
        # a hold during motion starves it of steps.
        self.moving = moving or (lambda eventtime: True)
        self.was_moving = False
        self.worst_moving = 0.
        self.timer = None
        self.worst = 0.
        self.count = 0
        self.events = []
        self.due = 0.
        self.main = threading.get_ident()
        self.samples = []           # (monotonic time, "file:line function")
        self.sampling = None

    def start(self):
        self.stop()
        self.worst, self.count, self.events = 0., 0, []
        self.worst_moving, self.was_moving = 0., False
        self.main = threading.get_ident()
        self.samples = []
        self.due = self.reactor.monotonic() + self.TICK
        self.timer = self.reactor.register_timer(self._tick, self.due)
        self.sampling = threading.Event()
        threading.Thread(target=self._sample, args=(self.sampling,),
                         name="motioncal-watch", daemon=True).start()

    def _sample(self, stop):
        here = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
        while not stop.wait(self.SAMPLE):
            try:
                frame = sys._current_frames().get(self.main)
                where = None
                first = None
                while frame is not None:
                    code = frame.f_code
                    text = "%s:%d %s" % (os.path.basename(code.co_filename),
                                         frame.f_lineno, code.co_name)
                    if first is None:
                        first = text
                    # the innermost place inside MotionCal says most
                    if os.path.realpath(code.co_filename).startswith(here):
                        where = text
                        break
                    frame = frame.f_back
                self.samples.append((self.reactor.monotonic(),
                                     where or first or "?"))
                if len(self.samples) > 400:
                    del self.samples[:200]
            except Exception:
                pass

    def _where(self, start, end):
        seen = {}
        for t, text in list(self.samples):
            if start <= t <= end:
                seen[text] = seen.get(text, 0) + 1
        return max(seen, key=seen.get) if seen else ""

    def _tick(self, eventtime):
        late = eventtime - self.due
        try:
            now_moving = bool(self.moving(eventtime))
        except Exception:
            now_moving = True
        moving = self.was_moving or now_moving
        self.was_moving = now_moving
        if late > self.worst:
            self.worst = late
        if moving and late > self.worst_moving:
            self.worst_moving = late
        if late > self.NOTE:
            self.count += 1
            self.events.append((round(late, 3), str(self.stage())[:80],
                                self._where(self.due - self.TICK, eventtime),
                                moving))
            self.events.sort(reverse=True)
            del self.events[5:]
        self.due = eventtime + self.TICK
        return self.due

    def stop(self):
        if self.sampling is not None:
            self.sampling.set()
            self.sampling = None
        if self.timer is not None:
            try:
                self.reactor.unregister_timer(self.timer)
            except Exception:
                pass
            self.timer = None

    def result(self):
        return {"worst_s": round(self.worst, 3),
                "worst_moving_s": round(self.worst_moving, 3),
                "over_100ms": self.count,
                "longest": [{"s": a, "during": b, "in": c, "moving": d}
                            for a, b, c, d in self.events]}


class MotionCalError(Exception):
    pass


class FaultError(MotionCalError):
    """0.45.0: a fault after which MotionCal moves nothing more (a setting
    that changes motion could not be put back). Never caught to go on."""


class MotionCal:
    LOOP_WARN = 0.25        # s; a main-loop hold this long goes in the report
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        explicit = config.get("data_dir", None)
        self.data_dir, self.data_dir_note = (
            (os.path.expanduser(explicit), None) if explicit
            else _choose_data_dir(self.printer, config=config))
        # an installation from before the rename: take its data along
        from motioncal import migrate
        self.migrated = migrate.data_dir(self.data_dir, explicit is not None)
        # Sweep settings: [motioncal] first, then the printer's own
        # [resonance_tester], then Klipper's defaults, so MotionCal excites
        # the machine the way TEST_RESONANCES does.
        rt = (config.getsection("resonance_tester")
              if config.has_section("resonance_tester") else None)

        def sweep_opt(name, default, **kw):
            if rt is not None:
                try:
                    default = rt.getfloat(name, default, **kw)
                except Exception:
                    pass
            return config.getfloat(name, default, **kw)
        self.accel_per_hz = sweep_opt("accel_per_hz", 60., above=0.)
        self.hz_per_sec = sweep_opt("hz_per_sec", 1., minval=0.1, maxval=2.)
        self.fmin = sweep_opt("min_freq", 5., minval=1.)
        self.fmax = sweep_opt("max_freq", 135., maxval=300.)
        self.sweeping_accel = sweep_opt("sweeping_accel", 400., above=0.)
        self.sweeping_period = sweep_opt("sweeping_period", 1.2, minval=0.)
        self.move_speed = sweep_opt("move_speed", 50., above=0.)
        self.test_z = config.getfloat("test_z", 20.)
        self._inline = None         # see _inline_work
        self.loop_watch = None
        # how often each belt is swept in the belt test (A, B, A, B, ...)
        self.belt_repeats = config.getint("belt_repeats", 2, minval=1,
                                          maxval=3)
        # 0.42.1: the input shaper test shakes in Sweep mode too, whatever
        # sweeping_period [resonance_tester] has. Many printers carry
        # "sweeping_period: 0" from an older guide, which made Pulse the
        # default here, and an axis that sticks barely moves in Pulse: on
        # 2026-12-24 the same axis read 140 times as much at its main
        # resonance in Sweep as in Pulse, where that resonance was missing.
        self.shaper_mode = config.getchoice("shaper_mode", {
            "sweep": "sweep", "pulse": "pulse"}, "sweep")
        # The belt test's own defaults: Sweep mode at the centre of travel,
        # whatever [resonance_tester] says. Sweep moves the toolhead through
        # many positions instead of shaking it on the same motor steps, which
        # gives the steadier reading a rating needs; Pulse shows mechanical
        # faults more plainly and is the mode for hunting them (the advice of
        # Shake&Tune's author). On 2026-12-20 the same printer scored 48 in
        # Pulse at one point and 65 in Sweep at another; Wobblescope, run in
        # Sweep at the centre, gave 65.
        self.belt_mode = config.getchoice("belt_mode", {"sweep": "sweep",
                                                        "pulse": "pulse"},
                                          "sweep")
        self.accel_chips = config.getlist("accel_chips", None)
        self.survey_accel = config.getfloat("survey_accel", 4000., above=100.)
        self.survey_cruise_s = config.getfloat("survey_cruise_time", 0.6,
                                               minval=0.2, maxval=3.)
        self.travel_speed = config.getfloat("travel_speed", 150., above=10.)
        self.min_um = config.getfloat("phase_min_um", survey.MIN_UM, above=0.)
        klippy_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.klipper_path = os.path.expanduser(config.get(
            "klipper_path", os.path.dirname(klippy_dir)))
        self.motion_report = self.printer.load_object(config, "motion_report")
        self.info = None
        self.changes = None
        self.settings = None
        self.printer.register_event_handler("klippy:ready", self._handle_ready)
        # 0.45.0 (M4): "the position may be lost" (see position_lost_set):
        # kept until Klipper reports those axes homed again, or a restart
        self._lost = None
        self.printer.register_event_handler("homing:home_rails_end",
                                            self._homed_rails)
        from motioncal.phase import control as phase_control
        self.phase = phase_control.PhaseControl(config, self.data_dir)
        from motioncal import webapi
        self.version = __version__
        self.web = webapi.WebAPI(self, config)
        # live sensor batches for the MotionCal service (live view, the
        # drawing of a running test)
        from motioncal import stream as mc_stream
        self.streamer = mc_stream.Streamer(self.printer)
        self.recording = None
        # shaper comparison tower: MOTIONCAL_TOWER_BEGIN/END and the way back
        from motioncal import tower_print
        self.tower = tower_print.Guard(self)
        for cmd in ("TOWER_PREPARE", "TOWER_BEGIN", "TOWER_END", "TOWER_FINISH",
                    "TOWER_USE"):
            self.gcode.register_command(
                "MOTIONCAL_" + cmd,
                self.inc.wrap(getattr(self, "cmd_MOTIONCAL_" + cmd)),
                desc=getattr(self, "help_MOTIONCAL_" + cmd))
        # saving (motioncal/incsave.py): the save code puts its values on
        # self.inc.cfg and self.inc.commit() saves them, in an included file
        # where the setting lives in one, through Klipper's SAVE_CONFIG
        # otherwise. Every command runs through self.inc.wrap, which empties
        # that list before and after, so a command that fails half-way leaves
        # nothing behind for a later one to save
        for cmd in ("STATUS", "DRIVER_SNAPSHOT", "ACCEL_CHECK", "TEST_SHAPER",
                    "TEST_BELTS", "MOTOR_SURVEY", "COLLECT", "ANALYZE",
                    "PHASE_CALIBRATE", "PHASE_VERIFY", "TEST_VIBRATIONS",
                    "AXES_MAP", "COMPARE", "SHAPER_APPLY", "SENSOR_CHECK",
                    "TEST_RINGING", "TEST_BEDMAP", "TUNE_DRIVER", "TEST_LIMITS",
                    "EXCITE", "DRIVER_APPLY", "LIMITS_APPLY", "SAVE_PENDING",
                    "DRIVER_REPORT", "DRIVER_SET", "DRIVER_MOTOR",
                    "TUNE_STEALTHCHOP", "STEALTH_APPLY",
                    "TUNE_HOMING", "HOMING_APPLY",
                    "TEST_EXTRUDER", "TUNE_EXTRUDER", "EXTRUDER_APPLY",
                    "DISCARD_PENDING", "INCLUDES_SEEN", "DELETE_RUN"):
            name = "MOTIONCAL_" + cmd
            self.gcode.register_command(
                name, self.inc.wrap(getattr(self, "cmd_" + name)),
                desc=getattr(self, "help_" + name))

        # Mechanics tab (0.43.0): each check of motioncal/mech/ brings its
        # own commands, as (NAME, handler(ml, gcmd), help)
        from motioncal import mech
        for cmd, fn, desc in mech.commands():
            self.gcode.register_command(
                "MOTIONCAL_" + cmd,
                self.inc.wrap(lambda gcmd, fn=fn: fn(self, gcmd)), desc=desc)
        # MOTIONCAL_PHASE is registered by motioncal/phase/control.py: put the
        # same catch-all around it (0.44.0)
        # (Klipper hands back its own wrapper of the handler, so the handler
        # itself is registered again, wrapped)
        handler = getattr(self.phase, "cmd_PHASE", None)
        if handler is not None and getattr(self.phase, "enabled", False):
            try:
                if self.gcode.register_command("MOTIONCAL_PHASE", None) \
                        is not None:
                    self.gcode.register_command(
                        "MOTIONCAL_PHASE", self.inc.wrap(handler),
                        desc=getattr(self.phase, "help_PHASE", None))
            except Exception:
                logging.exception("MotionCal: MOTIONCAL_PHASE not wrapped")

    def mech_info(self):
        """For the dashboard's Mechanics tab: what each check can do here."""
        from motioncal import mech
        if self.info is None:
            raise ValueError("MotionCal has no printer information yet")
        return mech.info(self)

    # -- input shaper: apply / save ---------------------------------------------
    SHAPER_NAMES = ("zv", "mzv", "zvd", "ei", "2hump_ei", "3hump_ei")

    def shaper_now(self):
        """What the printer shapes with right now, per axis (None = off)."""
        obj = self.printer.lookup_object("input_shaper", None)
        out = {}
        if obj is None:
            return out
        try:
            for sh in obj.get_shapers():
                st = sh.params.get_status()
                ax = sh.get_name()[-1]
                if "shaper_freq" not in st and "smoother_freq" not in st:
                    # 0.44.0: Kalico bleeding edge's "custom" shaper and
                    # "smoother" have no frequency; reported as they are (with
                    # what puts them back), not as switched off
                    out[ax] = _custom_shaper(st)
                    continue
                # Kalico's smooth shapers report "smoother_freq"
                f = float(st.get("shaper_freq", st.get("smoother_freq", 0.)))
                out[ax] = None if f <= 0. else {
                    "type": str(st["shaper_type"]), "freq": round(f, 2),
                    "damping": round(float(st["damping_ratio"]), 4)}
        except Exception:
            logging.exception("MotionCal: reading input_shaper failed")
        return out

    def _max_damping(self, shaper_type):
        """The largest damping ratio the running firmware takes for this
        shaper type (stock Klipper's shaper_defs: 0.2 for 3hump_ei), or None
        where it sets no limit per type (Kalico)."""
        try:
            obj = self.printer.lookup_object("input_shaper", None)
            mod = sys.modules.get(type(obj).__module__) if obj is not None else None
            defs = getattr(mod, "shaper_defs", None)
            if defs is None:
                defs = (sys.modules.get("extras.shaper_defs")
                        or sys.modules.get("klippy.extras.shaper_defs"))
            if defs is None:
                import importlib
                defs = importlib.import_module("extras.shaper_defs")
            for c in getattr(defs, "INPUT_SHAPERS", []):
                if c.name == shaper_type:
                    v = getattr(c, "max_damping_ratio", None)
                    return float(v) if v is not None else None
        except Exception:
            logging.debug("MotionCal: no shaper limits found", exc_info=True)
        return None

    def _shaper_types(self):
        """(shaper types, smooth shaper types) the running Klipper knows.
        Mainline has no smooth shapers; Kalico's bleeding edge does, and
        keeps their frequency under smoother_freq_* in the config."""
        names, smooth = set(self.SHAPER_NAMES), set()
        obj = self.printer.lookup_object("input_shaper", None)
        mod = sys.modules.get(type(obj).__module__) if obj is not None else None
        defs = getattr(mod, "shaper_defs", None)
        if defs is not None:
            try:
                names = {c.name for c in defs.INPUT_SHAPERS} or names
                smooth = {c.name for c in getattr(defs, "INPUT_SMOOTHERS", [])}
            except Exception:
                logging.exception("MotionCal: reading shaper types failed")
        return names, smooth

    # -- sensor check ----------------------------------------------------------------
    SENSOR_FILE = "sensor_check.json"
    SENSOR_SECONDS = 1.5
    help_MOTIONCAL_SENSOR_CHECK = ("Is each accelerometer answering, and how fast? "
                                   "No movement, no homing needed. CHIP= to pick")

    def cmd_MOTIONCAL_SENSOR_CHECK(self, gcmd):
        """Listen to each accelerometer for a moment with the printer still:
        answering or not, measured sample rate, the band that rate can be
        trusted for, gaps in the data, noise and the gravity reading."""
        self._guard(gcmd, moves=False)
        if self.web.task is not None:
            raise gcmd.error("MotionCal: refused while %s is running" % self.web.task)
        names = gcmd.get("CHIP", None)
        names = ([n.strip() for n in names.split(",") if n.strip()] if names
                 else [a["name"] for a in self.info.get("accelerometers", [])]
                 or list(self.accel_chips or []))
        if not names:
            raise gcmd.error("MotionCal: no accelerometer is configured in Klipper")
        th = self._toolhead()
        out = []
        for n in names:
            r = {"chip": n, "ok": False}
            try:
                obj = self.printer.lookup_object(n, None)
                if obj is None or not hasattr(obj, "start_internal_client"):
                    raise MotionCalError("Klipper has no accelerometer [%s] loaded" % n)
                th.wait_moves()
                client = sensors.start_client(obj)
                th.dwell(self.SENSOR_SECONDS)
                th.wait_moves()
                client.finish_measurements()
                # 0.44.0 (K5): only what the driver counted during this
                # recording (its counter can run from an earlier start, such as
                # an open live view); read before the samples are let go
                errors, overflows = sensors.counted(
                    client, getattr(client, "request_start_time", None),
                    getattr(client, "request_end_time", None))
                smp = self.offload(_samples, client)
                r.update(sensors.judge(smp[:, 0], smp[:, 1:4], self.SENSOR_SECONDS,
                                       errors=errors, overflows=overflows))
            except MotionCalError as e:
                r["error"] = str(e)
            except Exception as e:
                logging.exception("MotionCal: sensor check of %s failed", n)
                r["error"] = str(e) or type(e).__name__
            finally:
                sensors.end_clients()
            out.append(r)
            self._msg(gcmd, sensors.sentence(r))
        periods = sorted({round(st["electrical_period_mm"], 4)
                          for name, st in (self.info.get("steppers") or {}).items()
                          if name in ("stepper_x", "stepper_y")
                          and st.get("electrical_period_mm")})
        sp = self.sweep_defaults() if hasattr(self, "sweep_defaults") else {}
        res = {"time": time.time(), "chips": out,
               "period_mm": periods[0] if periods else None,
               "sweep_fmax": float((sp or {}).get("fmax") or 135.)}
        self._sensor_result = res
        try:
            runs.write_json(os.path.join(self.data_dir, self.SENSOR_FILE), res)
        except Exception:
            logging.exception("MotionCal: could not store the sensor check")

    def sensor_last(self):
        """The latest sensor check, kept across restarts."""
        if not hasattr(self, "_sensor_result"):
            self._sensor_result = None
            try:
                with open(os.path.join(self.data_dir, self.SENSOR_FILE)) as f:
                    self._sensor_result = json.load(f)
            except (OSError, ValueError):
                pass
        return self._sensor_result

    help_MOTIONCAL_SHAPER_APPLY = ("Apply input shaper settings now; SAVE=1 also "
                                   "writes them with SAVE_CONFIG (restarts Klipper)")

    def cmd_MOTIONCAL_SHAPER_APPLY(self, gcmd):
        """Change the input shaper and prove it. The request is written down
        first; the shaper is set and read back; only a setting the printer
        confirms is handed to SAVE_CONFIG; and after the restart the record
        is completed from what the printer loaded (see _handle_ready)."""
        self._guard(gcmd, moves=False)
        if self.web.task is not None:
            raise gcmd.error("MotionCal: refused while %s is running" % self.web.task)
        picks = {}
        names, smooth = self._shaper_types()
        for ax in "XY":
            t = gcmd.get(ax + "_TYPE", None)
            if t is None:
                continue
            t = t.lower()
            if t not in names and t not in smooth:
                raise gcmd.error(
                    "MotionCal: this Klipper has no shaper type %s%s" % (
                        t, " (smooth shapers need Kalico's bleeding edge)"
                        if t.startswith("smooth_") else ""))
            f = gcmd.get_float(ax + "_FREQ", minval=5., maxval=300.)
            d = gcmd.get_float(ax + "_DAMPING", None, minval=0.01, maxval=0.3)
            # 0.44.0: a row without a measured damping is used with Klipper's
            # default 0.1, so a damping saved by an earlier run does not stay
            # in use with the new type and frequency
            picks[ax] = (t, round(f, 1), self.DEFAULT_DAMPING if d is None else d)
            top = self._max_damping(t)
            if top is not None and picks[ax][2] > top:
                # (R5 4) stock Klipper would refuse to start with it saved
                raise gcmd.error(
                    "MotionCal: %s_DAMPING=%.3f is above what this Klipper allows "
                    "for %s (at most %g); nothing changed" % (ax, picks[ax][2], t, top))
        if not picks:
            raise gcmd.error("MotionCal: give X_TYPE/X_FREQ and/or Y_TYPE/Y_FREQ")
        save = bool(gcmd.get_int("SAVE", 0))
        have = self.printer.lookup_object("input_shaper", None) is not None
        if not have and not save:
            raise gcmd.error("MotionCal: no [input_shaper] section; add one or use "
                             "SAVE=1 so SAVE_CONFIG creates the settings")
        if save or gcmd.get_int("QUEUE", 0):
            clash = []
            for ax, pick in picks.items():
                opts = self.inc.wants({"kind": "shaper", "axis": ax, "pick": pick})
                clash += self._in_includes(None, "input_shaper",
                                           opts.get("input_shaper") or [])
            if clash:
                raise gcmd.error("MotionCal: an included file sets %s; nothing changed"
                                 % "; ".join(clash))
        want = shaper_save.asked(picks)
        text = shaper_save.text(want)
        before = self.shaper_now()
        rec = shaper_save.begin(self.data_dir, gcmd.get("REQ", ""), want, save,
                                before)
        logging.info("MotionCal shaper request %s: %s (%s)", rec["req"] or "-",
                     text, "save" if save else "until restart")

        def fail(message, problems=(), now=None):
            shaper_save.finish(self.data_dir, rec, shaper_save.FAILED, now=now,
                               problems=problems, message=message)
            logging.info("MotionCal shaper request failed: %s %s", message,
                         "; ".join(problems))
            return gcmd.error("MotionCal: input shaper NOT %s. %s%s" % (
                "saved" if save else "changed", message,
                (" " + "; ".join(problems)) if problems else ""))

        now = None
        if have:
            cmd = ["SET_INPUT_SHAPER"]
            for ax, (t, f, d) in picks.items():
                cmd += ["SHAPER_TYPE_%s=%s" % (ax, t), "SHAPER_FREQ_%s=%.1f" % (ax, f)]
                if d is not None:
                    cmd.append("DAMPING_RATIO_%s=%.3f" % (ax, d))
            try:
                self.gcode.run_script_from_command(" ".join(cmd))
            except Exception as e:
                raise fail("Klipper refused the setting: %s" % e)
            now = self.shaper_now()
            bad = shaper_save.differences(want, now)
            if bad:
                raise fail("The printer did not take the setting, so nothing "
                           "was saved.", bad, now)
            self._msg(gcmd, "input shaper now %s (read back from the printer)"
                      % text)
        if not save:
            shaper_save.finish(self.data_dir, rec, shaper_save.APPLIED, now=now)
            if gcmd.get_int("QUEUE", 0):
                for ax, (t, f, d) in picks.items():
                    cfgsave.pending_add(self.data_dir, {
                        "key": "shaper:" + ax, "kind": "shaper", "axis": ax,
                        "pick": [t, f, d], "before": before.get(ax.lower()),
                        "title": "%s input shaper: %s %.1f Hz" % (ax, t.upper(), f)})
                self._pending_cache = None
                self._msg(gcmd, "in use now and waiting to be saved")
            else:
                self._msg(gcmd, "applied until the next restart (not saved)")
                for ax, (t, f, d) in picks.items():
                    self._pending_superseded(
                        gcmd, "shaper:" + ax, lambda q, t=t, f=f, d=d: (
                            self._shaper_text(q.get("pick")),
                            self._shaper_text([t, f, d])), ax + " input shaper")
            return
        self._shaper_cfg_set(picks)
        rec = shaper_save.finish(self.data_dir, rec, shaper_save.SAVING, now=now)
        self._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts. Home again "
                  "before printing (phase correction is held back until then)" % text)
        try:
            self.inc.commit(gcmd)
        except Exception as e:
            raise fail("The save was refused: %s. The setting is in use until "
                       "the next restart but is not in printer.cfg." % e, now=now)

    DEFAULT_DAMPING = 0.1           # Klipper's damping_ratio default

    def _shaper_cfg_set(self, picks):
        """Hand shaper picks {AX: (type, freq, damping)} to the save
        (self.inc.commit)."""
        names, smooth = self._shaper_types()
        cfg = self.inc.cfg
        for ax, (t, f, d) in picks.items():
            a = ax.lower()
            cfg.set("input_shaper", "shaper_type_" + a, t)
            # Kalico reads smoother_freq_* first for a smooth type and
            # shaper_freq_* first for the others, each falling back to the
            # other name. SAVE_CONFIG cannot delete a line, so a frequency
            # saved earlier under the other name would stay in printer.cfg
            # beside the new one and contradict it to anyone reading the
            # file. Write the name that takes precedence, and bring the other
            # one into line wherever it is, or would be, present.
            have = (self.settings or {}).get("input_shaper", {})
            keys = ["shaper_freq_" + a]
            if t in smooth or ("smoother_freq_" + a) in have:
                keys.append("smoother_freq_" + a)
            for key in keys:
                cfg.set("input_shaper", key, "%.1f" % f)
            # (a waiting item from before 0.44.0 may carry no damping)
            cfg.set("input_shaper", "damping_ratio_" + a, "%.3f" % (
                self.DEFAULT_DAMPING if d is None else d))

    # -- discovery ---------------------------------------------------------------
    def _handle_ready(self):
        try:
            cfg = self.printer.lookup_object("configfile")
            raw = cfg.get_status(None)["config"]
            self.settings = {sec: dict(opts) for sec, opts in raw.items()}
            self._shaper_after_restart()
            self.info = discovery.discover(self.settings, live=None)
            discovery.loaded_accelerometers(
                self.info, self.printer.lookup_objects(), self.settings)
            self._cfg_after_restart()
            fp = discovery.fingerprint(self.info)
            os.makedirs(self.data_dir, exist_ok=True)
            fp_path = os.path.join(self.data_dir, "fingerprint.json")
            old = None
            if os.path.exists(fp_path):
                # 0.44.0 (finding 30): a damaged file (power cut) means "first
                # run", not "discovery failed" for good
                try:
                    with open(fp_path) as f:
                        old = json.load(f)
                    if not (isinstance(old, dict)
                            and isinstance(old.get("groups"), dict)
                            and isinstance(old.get("detail"), dict)):
                        raise ValueError("not MotionCal's fingerprint")
                except (OSError, ValueError) as e:
                    logging.warning("MotionCal: %s unreadable (%s); taken as a "
                                    "first run", fp_path, e)
                    old = None
            self.changes = discovery.detect_changes(old, fp)
            runs.write_json(os.path.join(self.data_dir, "discovery.json"),
                            {"info": self.info, "changes": self.changes,
                             "time": time.time()})
            runs.write_json(fp_path, fp)
        except Exception as e:
            logging.exception("MotionCal discovery failed")
            self.info = None
            self.changes = {"error": str(e)}
        try:
            self.web.install()
        except Exception:
            logging.exception("MotionCal dashboard install failed")
        self._write_service_info()
        if getattr(self, "migrated", None):
            self.web.note(self.migrated)
            self.migrated = None
        self._say_data_dir_note()
        self._old_tower_file()
        self._install_check()

    DATA_NOTE_FILE = "data_dir_note.json"

    def _say_data_dir_note(self):
        """Said once (remembered in the data folder): this printer keeps
        using the shared earlier data folder, and how to give it its own."""
        note = getattr(self, "data_dir_note", None)
        if not note:
            return
        mark = os.path.join(self.data_dir, self.DATA_NOTE_FILE)
        try:
            if os.path.exists(mark):
                with open(mark) as f:
                    if json.load(f).get("note") == note:
                        return
            logging.info("MotionCal: %s", note)
            self.web.note(note)
            self.gcode.respond_info("MotionCal: " + note)
            runs.write_json(mark, {"note": note, "time": time.time()})
        except Exception:
            logging.exception("MotionCal: data folder note")

    def _old_tower_file(self):
        """0.42.2: a shaper tower file of an earlier version is renamed
        before anybody can print it again (tower_print.set_aside_old_file)."""
        try:
            from motioncal import tower_print
            path = (self.settings.get("virtual_sdcard") or {}).get("path")
            text = tower_print.set_aside_old_file(
                os.path.expanduser(str(path)) if path else None, self.data_dir)
            if text:
                logging.info("motioncal: %s", text)
                self.web.note(text)
                self.gcode.respond_info("MotionCal: " + text)
        except Exception:
            logging.exception("MotionCal: old tower file not checked")

    def _install_check(self):
        """After an update through Moonraker install.sh has not run. When
        this version needs it (motioncal.INSTALL_REV above what install.sh
        recorded), say so in the console and keep the sentence as the last
        line of the Status card's log (motioncal/installrev.py)."""
        self.install_notice = None
        try:
            from motioncal import installrev
            text = installrev.notice(self.data_dir, folder=_PKG)
            if text:
                self.install_notice = [round(time.time(), 1), text]
                logging.info("motioncal: %s", text)
                self.gcode.respond_info(text)
        except Exception:
            logging.exception("MotionCal: install revision not checked")

    def _write_service_info(self):
        """Tell the MotionCal service where Klipper's API socket and the
        data are (it reads this file; it is not started by Klipper)."""
        try:
            start = self.printer.get_start_args()
            cfg = start.get("config_file")
            runs.write_json(os.path.join(self.data_dir, "service.json"), {
                # Klipper calls it apiserver, Kalico apiserver_file
                "apifile": start.get("apiserver") or start.get("apiserver_file"),
                "config_dir": (os.path.dirname(os.path.abspath(cfg))
                               if cfg else None),
                "data_dir": self.data_dir, "version": __version__,
                "klipper_path": self.klipper_path, "time": time.time()})
        except Exception:
            logging.exception("MotionCal: writing service.json failed")

    def _shaper_after_restart(self):
        """Complete the record of a save from what the printer loaded."""
        try:
            was = shaper_save.load(self.data_dir)
            if not was or was.get("state") != shaper_save.SAVING:
                return                  # no save was waiting for this restart
            rec = shaper_save.after_restart(self.data_dir, self.shaper_now())
            if rec and rec.get("state") == shaper_save.SAVED:
                logging.info("MotionCal shaper save confirmed after restart: %s",
                             shaper_save.text(rec["asked"]))
            elif rec and rec.get("state") == shaper_save.DIFFERS:
                logging.info("MotionCal shaper save NOT as asked: %s",
                             "; ".join(rec["problems"]))
        except Exception:
            logging.exception("MotionCal: checking the saved shaper failed")

    def shaper_last(self):
        """The latest shaper request and its outcome, for the dashboard."""
        return shaper_save.load(self.data_dir)

    def shaper_config(self):
        """What printer.cfg said at start-up, per axis."""
        return shaper_save.configured(self.settings, self._shaper_types()[1])

    # -- driver / limits: apply / save (0.30.1) ----------------------------------
    def _settings_now(self):
        """Every option as Klipper parsed it, defaults included."""
        cfg = self.printer.lookup_object("configfile")
        return cfg.get_status(None).get("settings") or {}

    def _config_files(self):
        main = self.printer.get_start_args().get("config_file")
        return cfgsave.config_files(main) if main else []

    def _driver_of(self, name):
        st = ((self.info or {}).get("steppers") or {}).get(name)
        if st is None:
            # the extruder's driver (0.40.1): listed apart from the motion
            # motors (discovery.py), read and set through the same calls
            st = ((self.info or {}).get("extruders") or {}).get(name)
        if st is None:
            raise ValueError("no stepper named %s" % name)
        drv = st.get("driver") or {}
        tmc = self.printer.lookup_object(drv["section"], None) if drv.get("section") else None
        fields = getattr(tmc, "fields", None)
        if fields is None or any(fields.lookup_register(f, None) is None
                                 for f in cfgsave.CHOPPER):
            raise ValueError("%s has no TMC driver with chopper settings" % name)
        return drv["section"], fields

    def _live_driver(self, fields, sec_settings):
        live = {}
        for f in set(cfgsave.driver_fields(sec_settings).values()) | set(cfgsave.CHOPPER):
            if fields.lookup_register(f, None) is None:
                continue
            try:
                live[f] = int(fields.get_field(f))
            except Exception:
                pass
        return live

    def _in_includes(self, files, section, options):
        """Options of a section that an included file sets and that MotionCal
        will not change there, each with the place and the reason; empty
        when a save can go ahead. Klipper's SAVE_CONFIG refuses to override
        an included file, so since 0.40.1 such a value is written into that
        file at the save (motioncal/incsave.py). `files` is no longer used:
        the config files are read by self.inc."""
        return self.inc.in_includes(section, options)

    @property
    def inc(self):
        """The included-file helper, made at first use."""
        obj = self.__dict__.get("_inc_obj")
        if obj is None:
            from motioncal import incsave
            obj = self.__dict__["_inc_obj"] = incsave.IncludeSaver(self)
        return obj

    help_MOTIONCAL_INCLUDES_SEEN = ("Stop showing the note about a line MotionCal "
                                    "wrote into an included file and that is gone")

    def cmd_MOTIONCAL_INCLUDES_SEEN(self, gcmd):
        self.inc.seen()

    def cfg_includes(self):
        """For the dashboard: lines in included files that the waiting
        changes need commented out, what blocks a save, and what the latest
        save did to an included file."""
        return self.inc.status()

    def has_enable_pin(self, name):
        """False when Klipper switches the driver with toff ("virtual
        enable"): it then restores its own toff at every enable."""
        try:
            se = self.printer.lookup_object("stepper_enable")
            return bool(se.lookup_enable(name).has_dedicated_enable())
        except Exception:
            return True

    def driver_info(self, name):
        """For the dashboard: what saving a tune for this motor involves."""
        if self.info is None:
            raise ValueError("MotionCal has no printer information yet")
        section, fields = self._driver_of(name)
        settings = self._settings_now()
        sec = settings.get(section.lower()) or {}
        live = self._live_driver(fields, sec)
        for f, _, _ in cfgsave.THRESHOLDS:
            if fields.lookup_register(f, None) is not None:
                try:
                    live[f] = int(fields.get_field(f))
                except Exception:
                    pass
        files = self._config_files()
        at_name = "autotune_tmc " + name
        at = at_name in settings or at_name in (self.settings or {})
        hits = cfgsave.find_section(files, at_name) if at else []
        queued = [i for i in cfgsave.pending_load(self.data_dir)
                  if i.get("key") == "driver:" + name]
        return {"stepper": name, "section": section,
                "live": {f: live[f] for f in cfgsave.CHOPPER if f in live},
                "config": {f: cfgsave._num(sec.get("driver_" + f)) for f in cfgsave.CHOPPER},
                "autotune": bool(at), "autotune_section": at_name if at else None,
                "autotune_files": [os.path.relpath(h[0], os.path.dirname(files[0]))
                                   for h in hits] if files else [],
                "autotune_changes": cfgsave.autotune_changes(sec, live) if at else [],
                "autotune_thresholds": cfgsave.threshold_changes(sec, live) if at else [],
                "enable_pin": self.has_enable_pin(name),
                "queued": queued[0].get("tuned") if queued else None,
                "others": [n for n in self._tunable_motors() if n != name],
                "include_conflicts": self._in_includes(
                    files, section, ["driver_" + f for f in cfgsave.CHOPPER])}

    def _tunable_motors(self):
        """The X/Y motors with a TMC driver whose chopper can be set."""
        out = []
        for name in sorted(((self.info or {}).get("steppers") or {})):
            if not name.startswith(("stepper_x", "stepper_y")):
                continue
            try:
                self._driver_of(name)
                out.append(name)
            except ValueError:
                pass
        return out

    # the three steps of a driver change; each raises ValueError with a
    # sentence for the user and leaves the printer as it was on failure
    def _driver_precheck(self, name, tuned, will_save, at_off):
        """Returns (info, autotune hits, at_off as it will be done)."""
        info = self.driver_info(name)
        if at_off and not info["autotune"]:
            at_off = False
        if will_save and info["autotune"] and not at_off:
            raise ValueError(
                "[%s] would set the driver again at the next start, so a saved tune "
                "would be lost. Add AUTOTUNE_OFF=1 to switch it off for %s, or remove "
                "that section yourself." % (info["autotune_section"], name))
        hits = (cfgsave.find_section(self._config_files(), info["autotune_section"])
                if at_off else [])
        if at_off and not hits:
            raise ValueError("[%s] is loaded but MotionCal could not find it in "
                             "printer.cfg or its included files"
                             % info["autotune_section"])
        if will_save and info["include_conflicts"]:
            raise ValueError("an included file sets %s"
                             % "; ".join(info["include_conflicts"]))
        return info, hits, at_off

    def _driver_live(self, name, tuned, will_save):
        """Set the chopper fields in the driver and read them back.
        Returns (section, values before, values now)."""
        section, fields = self._driver_of(name)
        sec_settings = self._settings_now().get(section.lower()) or {}
        before = self._live_driver(fields, sec_settings)
        # the fields of tuned: the three chopper fields of a driver tune, or
        # whatever MOTIONCAL_DRIVER_SET proposes (driver_report.py)
        live_fields = list(tuned)
        if "toff" in live_fields and not self.has_enable_pin(name):
            # toff doubles as this driver's on/off switch; Klipper restores
            # the start-up toff at every enable, so toff only changes by saving
            live_fields.remove("toff")
            if not will_save and tuned["toff"] != before.get("toff", tuned["toff"]):
                raise ValueError("%s has no enable pin (Klipper switches the driver "
                                 "with toff), so a new toff can only be saved, not "
                                 "tried until restart" % name)
        try:
            for f in self._write_order(live_fields, tuned, before):
                self.gcode.run_script_from_command(
                    "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d" % (name, f, tuned[f]))
        except Exception as e:
            left = self._driver_put_back(name, before, live_fields)
            raise ValueError("Klipper refused the setting for %s: %s%s" % (
                name, e, ("." + left) if left else ""))
        now = self._live_driver(fields, sec_settings)
        bad = ["%s: asked for %d, the driver has %s" % (f, tuned[f], now.get(f))
               for f in live_fields if now.get(f) != tuned[f]]
        if bad:
            left = self._driver_put_back(name, before, live_fields)
            raise ValueError("the %s driver did not take the setting (%s)%s"
                             % (name, "; ".join(bad), ("." + left) if left else ""))
        # (R2-2) what was tried, and the driver as it stands when queued
        if will_save:
            self._driver_queued(name, now, live_fields)
        else:
            self._driver_tried(name, before, live_fields)
        return section, {f: before.get(f) for f in tuned}, now

    @staticmethod
    def _field_now(fields, f):
        """A driver field as Klipper holds it, None when it has none."""
        try:
            if fields.lookup_register(f, None) is None:
                return None
            return int(fields.get_field(f))
        except Exception:
            return None

    @staticmethod
    def _write_order(fields, want, now):
        """0.44.1 (S1 4): the order to write driver fields one at a time in,
        so that hstrt + hend never goes above both the old and the new sum in
        between (a TMC limit). The chopper fields follow exp_tests.write_order
        (helper E's rule: of hstrt/hend the one going down first); other
        fields keep their places."""
        from motioncal import exp_tests
        out = list(fields)
        if "hstrt" not in out or "hend" not in out:
            return out
        known = {}
        for f, v in (now or {}).items():
            try:
                known[f] = int(v)
            except (TypeError, ValueError):
                pass
        pair = [f for f in exp_tests.write_order(known, want) if f in ("hstrt", "hend")]
        slots = [k for k, f in enumerate(out) if f in ("hstrt", "hend")]
        for k, f in zip(slots, pair):
            out[k] = f
        return out

    def _fields_now(self, name, fields):
        """{field: value} as Klipper holds it for this driver ({} if unread)."""
        try:
            _, obj = self._driver_of(name)
        except Exception:
            return {}
        out = {}
        for f in fields:
            v = self._field_now(obj, f)
            if v is not None:
                out[f] = v
        return out

    def _driver_put_back(self, name, before, fields):
        """0.44.0 (K "also noticed"): after a refused or failed setting, the
        fields of `name` go back to what they were (best effort, logged), so
        "NOT changed" is true. 0.44.1: every field is tried; one that could
        not be put back is kept with the failed put-backs (Save refuses,
        Discard tries again, the dashboard shows it). Returns "" or a
        sentence that says what is still changed."""
        failed, reasons = {}, []
        todo = [f for f in fields if (before or {}).get(f) is not None]
        for f in self._write_order(todo, before, self._fields_now(name, todo)):
            v = (before or {}).get(f)
            if v is None or (f == "toff" and not self.has_enable_pin(name)):
                continue
            try:
                self.gcode.run_script_from_command(
                    "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d" % (name, f, int(v)))
            except Exception as e:
                logging.exception("MotionCal: putting back %s %s failed", name, f)
                failed[f] = v
                reasons.append("%s (%s)" % (f, e))
        if not failed:
            return ""
        reason = "could not put back %s" % ", ".join(reasons)
        try:
            self._note_undo_failed({"key": "driver:" + name, "kind": "driver",
                                    "stepper": name, "tuned": dict(failed),
                                    "before": dict(failed)}, reason)
        except Exception:
            logging.exception("MotionCal: noting a failed put-back failed")
        return (" %s: %s. So the driver is NOT as it was; Save is refused until it "
                "is: press Discard to try again, or restart Klipper"
                % (name, reason))

    def _note_undo_failed(self, item, reason):
        """Keep a change that could not be put back (0.44.1, MC-04). R2-3: one
        record per setting; a second failure on the same one is merged into
        it, and of each field the oldest value (the one to go back to) wins."""
        lst = getattr(self, "_undo_failed", None)
        if lst is None:
            lst = self._undo_failed = []
        key = item.get("key")
        old = next((e for e in lst if e.get("key") == key), None)
        item = dict(item)
        if old is not None and item.get("kind") == "driver":
            ob, nb = old["item"].get("before") or {}, item.get("before") or {}
            before = dict(nb)
            before.update(ob)
            tuned = dict(item.get("tuned") or {})
            tuned.update(old["item"].get("tuned") or {})
            item["before"], item["tuned"] = before, tuned
            if old.get("reason") and old["reason"] not in reason:
                reason = "%s; %s" % (old["reason"], reason)
        elif old is not None:
            item = dict(old["item"])        # the first value to go back to
            reason = "%s; %s" % (old.get("reason"), reason)
        if item.get("kind") == "driver":
            item["title"] = "%s driver %s" % (item.get("stepper"),
                                              ", ".join(sorted(item.get("before") or {})))
        lst[:] = [e for e in lst if e.get("key") != key]
        lst.append({"key": key, "kind": item.get("kind"),
                    "title": item.get("title") or key, "before": item.get("before"),
                    "reason": reason, "time": time.time(), "item": item})
        self._pending_cache = None

    def _driver_commit(self, name, tuned, hits, keep=False):
        """Queue a driver's values for SAVE_CONFIG; with hits, switch its
        autotune section off first. Returns (section, want, backup or None).
        0.44.1 (R2-2): with hits the other fields are saved as they were
        before any try (refused when a try changed them, unless keep)."""
        section, fields = self._driver_of(name)
        sec_settings = self._settings_now().get(section.lower()) or {}
        live = self._live_driver(fields, sec_settings)
        if hits:
            why = self._autotune_stale({"kind": "driver", "autotune_off": True,
                                        "stepper": name, "tuned": tuned})
            if why and not keep:
                raise ValueError("%s: %s. Restart Klipper to undo the tries (or put "
                                 "them back by hand), then save again" % (name, why[0]))
            live = dict(live, **self._autotune_base(name, tuned))
        if hits and "toff" not in tuned and not live.get("toff", 1) \
                and not self.has_enable_pin(name):
            # 0.44.0 (finding 28): Klipper switches this driver with toff, so
            # toff reads 0 while its motor is off and what autotune set for it
            # cannot be read
            raise ValueError(
                "%s's driver is switched off right now (it has no enable pin of "
                "its own, so Klipper switches it with toff, which reads 0), and "
                "the toff TMC autotune set cannot be read. Switch the motors on "
                "(home the printer) and save again" % name)
        want = cfgsave.driver_plan(sec_settings, live, tuned, bool(hits))
        first = None
        if hits:
            first = self._autotune_off(self.driver_info(name)["autotune_section"],
                                       hits)
        cfg = self.inc.cfg
        for opt, v in want.items():
            cfg.set(section, opt, str(v))
        return section, want, first

    def _autotune_off(self, section, hits):
        """Switch [section] (an [autotune_tmc ...]) off for the save being
        made (0.44.0, findings 5 and 6): EVERY live copy found is commented
        out (one backup per file), and the section is taken out of Klipper's
        SAVE_CONFIG block at the save (a homing value saved earlier may have
        put a copy there). Returns (backup, path) of the first file; the
        others are put back with it by _restore. Raises ValueError."""
        by_file = []
        for path, first, end in hits:
            for entry in by_file:
                if entry[0] == path:
                    entry[1].append((first, end))
                    break
            else:
                by_file.append((path, [(first, end)]))
        done = []
        try:
            for path, ranges in by_file:
                b = cfgsave.comment_out_ranges(
                    path, ranges, os.path.join(self.data_dir, cfgsave.BACKUPS),
                    self._config_dir())
                done.append((b, os.path.realpath(path)))
        except Exception as e:
            failed = self._restore(done)
            raise ValueError("could not switch autotune off in %s: %s%s" % (
                os.path.basename(path), e, "".join(
                    "; %s could NOT be put back (copy %s over it)" % (p, b)
                    for p, b in failed)))
        self.inc.remove(section)
        if not done:
            return None
        groups = self.__dict__.setdefault("_backup_groups", {})
        groups[done[0][0]] = done
        return done[0]

    def _config_dir(self):
        cfg = self.printer.get_start_args().get("config_file")
        return os.path.dirname(os.path.abspath(cfg)) if cfg else None

    def _restore(self, backups):
        """Put files back from their backups, newest first (0.44.0, finding
        6: two backups of one file must end with the oldest)."""
        import shutil
        groups = self.__dict__.get("_backup_groups") or {}
        flat = []
        for entry in backups:
            if not entry:
                continue
            flat.extend(groups.get(entry[0]) or [entry])
        failed = []
        for backup, path in reversed(flat):
            try:
                shutil.copy2(backup, path)
            except Exception:
                logging.exception("MotionCal: restoring %s failed", path)
                failed.append((path, backup))
        return failed

    def _restore_text(self, backups):
        """Put the files back (_restore) and say truthfully how it went (R5 2):
        "" without backups."""
        if not backups:
            return ""
        failed = self._restore(backups)
        if not failed:
            return " Autotune was put back as it was."
        return (" Autotune could NOT be put back in %s. Before restarting Klipper, "
                "copy %s." % (", ".join(os.path.basename(p) for p, _ in failed),
                              "; ".join("%s over %s" % (b, p) for p, b in failed)))

    def _apply_guard(self, gcmd):
        self._guard(gcmd, moves=False)
        if self.web.task is not None:
            raise gcmd.error("MotionCal: refused while %s is running" % self.web.task)

    help_MOTIONCAL_DRIVER_APPLY = (
        "Set chopper settings (TOFF HSTRT HEND) for STEPPER (one or several, comma "
        "separated). QUEUE=1 keeps them for MOTIONCAL_SAVE_PENDING; SAVE=1 saves now "
        "with SAVE_CONFIG; AUTOTUNE_OFF=1 also switches TMC autotune off for them")

    def cmd_MOTIONCAL_DRIVER_APPLY(self, gcmd):
        self._apply_guard(gcmd)
        names = [n.strip() for n in gcmd.get("STEPPER").split(",") if n.strip()]
        tuned = {f: gcmd.get_int(f.upper()) for f in cfgsave.CHOPPER}
        save = bool(gcmd.get_int("SAVE", 0))
        queue = bool(gcmd.get_int("QUEUE", 0)) and not save
        at_off = bool(gcmd.get_int("AUTOTUNE_OFF", 0))
        if at_off and not (save or queue):
            raise gcmd.error("MotionCal: AUTOTUNE_OFF=1 needs SAVE=1 or QUEUE=1 "
                             "(Klipper has to restart without autotune)")
        plans = {}
        try:
            if not names:
                raise ValueError("give STEPPER=")
            cfgsave.check_chopper(tuned["toff"], tuned["hstrt"], tuned["hend"])
            for name in names:
                section, fields = self._driver_of(name)
                # 0.44.1 (helper E): the datasheet's and Klipper's start-up
                # rules for this driver (TMC2660 sum, toff 1 with a short tbl)
                why = drivercalc.chopper_problem(
                    section.split()[0], tuned["toff"], tuned["hstrt"], tuned["hend"],
                    self._field_now(fields, "tbl"), self._field_now(fields, "chm"))
                if why:
                    raise ValueError("%s: %s" % (name, why))
                plans[name] = self._driver_precheck(name, tuned, save or queue, at_off)
        except ValueError as e:
            raise gcmd.error("MotionCal: %s; nothing changed" % e)
        vals = "toff %d, hstrt %d, hend %d" % (tuned["toff"], tuned["hstrt"], tuned["hend"])
        title = "%s: %s" % (" and ".join(names), vals)
        notes = ["TMC autotune switched off for %s" % n for n in names if plans[n][2]]
        rec = cfgsave.begin(self.data_dir, "driver", gcmd.get("REQ", ""), {},
                            save, title, notes if save else [])

        def fail(message, head=None):
            cfgsave.finish(self.data_dir, rec, cfgsave.FAILED, (), message)
            self._cfg_cache = None
            return gcmd.error("MotionCal: %s. %s" % (head or "driver settings NOT %s" % (
                "saved" if save else "changed"), message))

        now, before = {}, {}
        try:
            for name in names:
                section, before[name], live = self._driver_live(name, tuned, save or queue)
                now[section] = {"driver_" + f: live.get(f) for f in cfgsave.CHOPPER}
        except ValueError as e:
            # the motors set before the one that failed go back too
            left = ""
            for done, b in before.items():
                left += self._driver_put_back(done, b, list(tuned))
            text = str(e)[:1].upper() + str(e)[1:]
            head = None
            if left or "NOT as it was" in text:
                # (R2-7) a refused change whose undo failed too: not "NOT changed"
                head = ("driver settings NOT set as asked, and NOT all put back "
                        "as they were")
            raise fail("%s.%s" % (text, ("" if not left else left + ".")), head)
        self._msg(gcmd, "%s now (as Klipper last sent it to the driver)" % title)
        for name in names:
            if (save or queue) and not self.has_enable_pin(name):
                # (R2-7) toff is this driver's on/off switch: it is not
                # written now, only saved (a try may only keep the same toff)
                self._msg(gcmd, "%s: toff %d is saved only and applies after the "
                          "restart (Klipper switches this driver with toff, so it is "
                          "not changed while running)" % (name, tuned["toff"]))
        if not save:
            if queue:
                for name in names:
                    cfgsave.pending_add(self.data_dir, {
                        "key": "driver:" + name, "kind": "driver", "stepper": name,
                        "tuned": tuned, "autotune_off": plans[name][2],
                        "before": before[name], "title": "%s: %s%s" % (
                            name, vals, "; TMC autotune off" if plans[name][2] else "")})
                self._pending_cache = None
            cfgsave.finish(self.data_dir, rec, cfgsave.APPLIED, now=now, queued=queue)
            self._cfg_cache = None
            self._msg(gcmd, "in use now and waiting to be saved" if queue
                      else "applied until the next restart (not saved)")
            if not queue:
                for name in names:
                    self._pending_superseded(
                        gcmd, "driver:" + name,
                        lambda q: self._driver_stale(q, tuned), name + " driver")
            return
        want, backups = {}, []
        try:
            for name in names:
                section, w, b = self._driver_commit(name, tuned, plans[name][1])
                want[section] = w
                if b:
                    backups.append(b)
                    self._msg(gcmd, "[autotune_tmc %s] commented out in %s (copy kept "
                              "in %s)" % (name, os.path.basename(b[1]), b[0]))
        except Exception as e:
            if not isinstance(e, ValueError):
                logging.exception("MotionCal: driver save failed")
            back = self._restore_text(backups)
            raise fail("%s. Nothing was saved.%s" % (str(e)[:1].upper() + str(e)[1:],
                                                     back))
        try:
            # (0.44.0, R2 4: a storage error here puts autotune back too)
            cfgsave.finish(self.data_dir, rec, cfgsave.SAVING, want=want,
                           backup=backups[0][0] if backups else None,
                           backups=[b[0] for b in backups])
            self._cfg_cache = None
            self._msg(gcmd, "saving %s; Klipper restarts" % title)
            self.inc.commit(gcmd)
        except Exception as e:
            back = self._restore_text(backups)
            raise fail("The save was refused: %s.%s The setting is in use until the "
                       "next restart." % (e, back))

    # -- driver report and MotionCal's own driver settings (0.40.0; the code
    #    is in motioncal/driver_report.py and motioncal/drivercalc.py)
    help_MOTIONCAL_DRIVER_REPORT = (
        "What each TMC driver can do, what it is set to, where that breaks "
        "Trinamic's rules and what MotionCal would set [STEPPER=]. Changes nothing")
    help_MOTIONCAL_DRIVER_SET = (
        "Experimental: set the driver(s) of STEPPER= as MotionCal proposes "
        "[COOLSTEP=0|1] [HYSTERESIS=0|1] [QUEUE=1|SAVE=1] [AUTOTUNE_OFF=1] CONFIRM=1")
    help_MOTIONCAL_DRIVER_MOTOR = (
        "Record the motor of STEPPER=: MOTOR=<name from the list>, or RESISTANCE= "
        "(ohm) INDUCTANCE= (H) HOLDING_TORQUE= (N*m) MAX_CURRENT= (A) STEPS=; "
        "[VOLTAGE=] [COOLSTEP=0|1] [SAVE=1]")

    def cmd_MOTIONCAL_DRIVER_REPORT(self, gcmd):
        from motioncal import driver_report
        driver_report.cmd_report(self, gcmd)

    def cmd_MOTIONCAL_DRIVER_SET(self, gcmd):
        from motioncal import driver_report
        driver_report.cmd_set(self, gcmd)

    def cmd_MOTIONCAL_DRIVER_MOTOR(self, gcmd):
        from motioncal import driver_report
        driver_report.cmd_motor(self, gcmd)

    def driver_report(self, stepper=None, coolstep=None, hysteresis=False):
        """For the dashboard's Drivers tab."""
        from motioncal import driver_report
        return driver_report.report(self, stepper, coolstep, hysteresis)

    help_MOTIONCAL_LIMITS_APPLY = ("Set max_accel (ACCEL=). QUEUE=1 keeps it for "
                                   "MOTIONCAL_SAVE_PENDING; SAVE=1 saves now")

    def cmd_MOTIONCAL_LIMITS_APPLY(self, gcmd):
        self._apply_guard(gcmd)
        accel = int(round(gcmd.get_float("ACCEL", minval=100., maxval=200000.)))
        save = bool(gcmd.get_int("SAVE", 0))
        queue = bool(gcmd.get_int("QUEUE", 0)) and not save
        if save or queue:
            clash = self._in_includes(self._config_files(), "printer", ["max_accel"])
            if clash:
                raise gcmd.error("MotionCal: an included file sets %s; nothing changed"
                                 % "; ".join(clash))
        want = {"printer": {"max_accel": accel}}
        title = "max_accel %d mm/s^2" % accel
        rec = cfgsave.begin(self.data_dir, "limits", gcmd.get("REQ", ""), want,
                            save, title)

        def fail(message):
            cfgsave.finish(self.data_dir, rec, cfgsave.FAILED, (), message)
            self._cfg_cache = None
            return gcmd.error("MotionCal: %s NOT %s. %s" % (
                title, "saved" if save else "changed", message))
        th = self._toolhead()
        before = float(th.get_status(self.reactor.monotonic()).get("max_accel", 0))
        try:
            self.gcode.run_script_from_command("SET_VELOCITY_LIMIT ACCEL=%d" % accel)
        except Exception as e:
            raise fail("Klipper refused the setting: %s" % e)
        got = float(th.get_status(self.reactor.monotonic()).get("max_accel", 0))
        if abs(got - accel) > 0.5:
            raise fail("The printer reports max_accel %.0f after the change." % got)
        self._msg(gcmd, "%s now (read back from the printer)" % title)
        if not save:
            if queue:
                cfgsave.pending_add(self.data_dir, {
                    "key": "limits", "kind": "limits", "accel": accel,
                    "before": before, "title": title})
                self._pending_cache = None
            cfgsave.finish(self.data_dir, rec, cfgsave.APPLIED,
                           now={"printer": {"max_accel": got}}, queued=queue)
            self._cfg_cache = None
            self._msg(gcmd, "in use now and waiting to be saved" if queue
                      else "applied until the next restart (not saved)")
            if not queue:
                self._pending_superseded(gcmd, "limits", lambda q: (
                    "%d mm/s^2" % int(q.get("accel") or 0), "%d mm/s^2" % accel),
                    "max_accel")
            return
        self.inc.cfg.set("printer", "max_accel", str(accel))
        cfgsave.finish(self.data_dir, rec, cfgsave.SAVING)
        self._cfg_cache = None
        self._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts" % title)
        try:
            self.inc.commit(gcmd)
        except Exception as e:
            raise fail("The save was refused: %s. The setting is in use until the next "
                       "restart." % e)

    # -- one save for everything that is waiting ---------------------------------
    def cfg_pending(self):
        """Changes in use now that wait to be saved (cached 1 s). 0.44.1: an
        item that a temporary change has since replaced in the printer carries
        "live_differs" ({"queued", "live"}); a change that Discard could not
        put back follows as kind "undo_failed" (MC-04), with "failed_kind",
        "reason" and "before"."""
        now = time.monotonic()
        c = getattr(self, "_pending_cache", None)
        if c is None or now - c[0] > 1.:
            items = []
            waiting = cfgsave.pending_load(self.data_dir)
            stale = {}
            if getattr(self.web, "task", None) is None:
                # (R2-1) compared with the printer; not while a test runs, as
                # tests change driver values and limits for a while
                try:
                    stale = {i.get("key"): i["live_differs"]
                             for i in self._stale_items(waiting)}
                except Exception:
                    logging.exception("MotionCal: comparing the waiting list failed")
            else:
                stale = {i.get("key"): i["live_differs"] for i in waiting
                         if isinstance(i.get("live_differs"), dict)}
            for i in waiting:
                e = {"key": i.get("key"), "kind": i.get("kind"), "title": i.get("title")}
                if stale.get(i.get("key")):
                    e["live_differs"] = dict(stale[i.get("key")])
                items.append(e)
            items += self.cfg_undo_failed()
            c = self._pending_cache = (now, items)
        return c[1]

    # -- 0.44.1 (MC-04): changes Discard could not put back --------------------
    # Kept in memory only: a Klipper restart returns every one of them to what
    # printer.cfg says, and a restart also starts this object afresh.
    def cfg_undo_failed(self):
        out = []
        for e in getattr(self, "_undo_failed", None) or []:
            out.append({"key": "undo:%s" % e.get("key"), "kind": "undo_failed",
                        "failed_kind": e.get("kind"), "failed_key": e.get("key"),
                        "title": "%s: NOT put back (%s)" % (e.get("title"), e.get("reason")),
                        "reason": e.get("reason"), "before": e.get("before"),
                        "time": e.get("time")})
        return out

    def _undo_failed_text(self):
        return "; ".join("%s (%s)" % (e.get("title"), e.get("reason"))
                         for e in getattr(self, "_undo_failed", None) or [])

    # -- 0.44.1 (MC-05): a temporary change over a waiting one -----------------
    @staticmethod
    def _shaper_text(pick):
        try:
            t, f = pick[0], float(pick[1])
            d = pick[2] if len(pick) > 2 else None
            return "%s %.1f Hz%s" % (str(t).upper(), f, "" if d is None else
                                     " damping %.3f" % float(d))
        except Exception:
            return str(pick)

    @staticmethod
    def _driver_stale(item, tuned):
        """(waiting text, in-use text) for the fields both name; equal texts
        when none of them differs."""
        q = item.get("tuned") if isinstance(item.get("tuned"), dict) else {}
        both = [f for f in tuned if f in q]
        return (", ".join("%s %s" % (f, q[f]) for f in both),
                ", ".join("%s %s" % (f, tuned[f]) for f in both))

    def _pending_superseded(self, gcmd, key, texts, label):
        """After a change that was only applied (no QUEUE, no SAVE): when an
        item of the same key waits with another value, say so with both
        values and mark the item, so that Save refuses to write the waiting
        value without an explicit choice. texts(item) gives (waiting, in use)
        as plain text; the same text twice means the same value."""
        try:
            items = cfgsave.pending_load(self.data_dir)
            hit = [i for i in items if i.get("key") == key]
            if not hit:
                return
            queued, live = texts(hit[0])
            if not queued or queued == live:
                if hit[0].pop("live_differs", None) is not None:
                    cfgsave.pending_store(self.data_dir, items)
                    self._pending_cache = None
                return
            hit[0]["live_differs"] = {"queued": queued, "live": live,
                                      "label": label, "time": time.time()}
            cfgsave.pending_store(self.data_dir, items)
            self._pending_cache = None
        except Exception:
            logging.exception("MotionCal: marking a replaced waiting change failed")
            return
        self._msg(gcmd, "%s: %s is waiting to be saved, but the printer now runs "
                  "%s. Save would write %s: send the new value again with QUEUE=1 "
                  "to save it instead, or save with KEEP_QUEUED=1 to keep %s"
                  % (label, queued, live, queued, queued))

    def _live_mismatch(self, i):
        """0.44.1 (R2-1): {queued, live, label} when a waiting item's values are
        not what the printer runs now, whatever changed them (a try from any
        card or the console, a merge); None when they match or cannot be
        compared for this kind. An item that cannot be read counts as a
        mismatch."""
        kind = i.get("kind")
        try:
            if kind in ("driver", "stealth", "homing"):
                if kind == "driver":
                    name, want = i["stepper"], dict(i.get("tuned") or {})
                    if "toff" in want and not self.has_enable_pin(name):
                        want.pop("toff")    # (not written until the restart)
                elif kind == "stealth":
                    name, want = i["stepper"], dict(i.get("values") or {})
                else:
                    name = i.get("driver_stepper") or i["stepper"]
                    want = {i["field"]: i["value"]}
                want = {f: int(v) for f, v in want.items()}
                now = self._fields_now(name, list(want))
                diff = [f for f in want if now.get(f) != want[f]]
                if not diff:
                    return None
                return {"label": "%s driver" % name,
                        "queued": ", ".join("%s %s" % (f, want[f]) for f in diff),
                        "live": ", ".join("%s %s" % (f, now.get(f, "unknown"))
                                          for f in diff)}
            if kind == "limits":
                got = float(self._toolhead().get_status(
                    self.reactor.monotonic()).get("max_accel", 0))
                if abs(got - float(i.get("accel") or 0)) > 0.5:
                    return {"label": "max_accel",
                            "queued": "%d mm/s^2" % int(i.get("accel") or 0),
                            "live": "%d mm/s^2" % int(round(got))}
                return None
            if kind == "shaper":
                t, f, d = (list(i["pick"]) + [None])[:3]
                bad = shaper_save.differences(
                    shaper_save.asked({i["axis"]: (t, f, d)}), self.shaper_now())
                if bad:
                    now = (self.shaper_now() or {}).get(str(i["axis"]).lower())
                    return {"label": "%s input shaper" % i["axis"],
                            "queued": self._shaper_text(i["pick"]),
                            "live": shaper_save.describe(now) if now else "off"}
                return None
        except Exception as e:
            logging.exception("MotionCal: comparing a waiting change failed")
            return {"label": i.get("title") or i.get("key"), "queued": "the waiting value",
                    "live": "what the printer runs could not be read (%s)" % (e,)}
        return None

    def _stale_items(self, items):
        """Waiting items whose values the printer no longer runs, each with
        "live_differs". The comparison with the printer decides for the kinds
        it covers; for other kinds the mark set at a temporary change does."""
        out = []
        for i in items:
            if i.get("kind") in ("driver", "stealth", "homing", "limits", "shaper"):
                d = self._live_mismatch(i)
            else:
                d = i.get("live_differs") if isinstance(i.get("live_differs"), dict) \
                    else None
            for extra in self._autotune_stale(i):
                d = dict(d or {"label": "%s driver" % i.get("stepper"), "queued": "",
                               "live": ""})
                d.setdefault("autotune", []).append(extra)
            if d:
                out.append(dict(i, live_differs=d))
        return out

    @staticmethod
    def _stale_text(i):
        d = i["live_differs"]
        parts = []
        if d.get("queued") or d.get("live"):
            parts.append("%s waiting, %s in use" % (d.get("queued"), d.get("live")))
        parts += d.get("autotune") or []
        return "%s: %s" % (d.get("label") or i.get("title"), "; ".join(parts))

    # -- 0.44.1 (R2-2): driver values with TMC autotune switched off ----------
    # With AUTOTUNE_OFF the save keeps what autotune set by saving every other
    # driver field as Klipper holds it at the save. A value that was only
    # tried must not pass for one of those: the first value of each field a
    # try changed is kept (_drv_orig), and the driver as it was when it was
    # queued (_drv_snap). Memory only: a restart ends both, with the list.
    def _driver_tried(self, name, before, fields):
        """Note the value a field had before MotionCal first tried another
        one (no QUEUE, no SAVE). For other modules too."""
        orig = getattr(self, "_drv_orig", None)
        if orig is None:
            orig = self._drv_orig = {}
        rec = orig.setdefault(name, {})
        for f in fields:
            if f not in rec and (before or {}).get(f) is not None:
                rec[f] = int(before[f])

    def _driver_queued(self, name, now, fields):
        """The driver as it stands when a change is queued or saved."""
        snap = getattr(self, "_drv_snap", None)
        if snap is None:
            snap = self._drv_snap = {}
        if name not in snap:
            snap[name] = {f: v for f, v in (now or {}).items() if v is not None}
        else:
            for f in fields:
                if (now or {}).get(f) is not None:
                    snap[name][f] = now[f]

    def _autotune_base(self, name, tuned):
        """{field: value} the save should keep for the fields not tuned:
        the value before any try, else the value at the queue."""
        out = {}
        enable = self.has_enable_pin(name)
        for src in (getattr(self, "_drv_snap", {}) or {}).get(name) or {}, \
                (getattr(self, "_drv_orig", {}) or {}).get(name) or {}:
            for f, v in src.items():
                # (toff of a driver without an enable pin reads 0 while its
                # motor is off: it is read at the save, as before)
                if f not in tuned and (f != "toff" or enable):
                    out[f] = v
        return out

    def _autotune_stale(self, i):
        """Sentences for an autotune-off driver item whose other fields are
        not what they were (a try before or after it was queued)."""
        if i.get("kind") != "driver" or not i.get("autotune_off"):
            return []
        name, tuned = i.get("stepper"), i.get("tuned") or {}
        base = self._autotune_base(name, tuned)
        if not base:
            return []
        try:
            now = self._fields_now(name, list(base))
        except Exception:
            now = {}
        enable = self.has_enable_pin(name)
        bad = ["%s %s (it was %s)" % (f, now.get(f, "unknown"), base[f])
               for f in sorted(base) if (f != "toff" or enable)
               and now.get(f) != base[f]]
        if not bad:
            return []
        return ["with TMC autotune switched off the save keeps the driver's other "
                "values, and these were changed only to try them: %s" % ", ".join(bad)]

    help_MOTIONCAL_SAVE_PENDING = (
        "Save every change made with QUEUE=1 in one SAVE_CONFIG (one restart). "
        "A value that an included file sets is written into that file; the "
        "first try shows the lines, INCLUDES=1 then allows exactly those")
    # kinds of waiting change that have their own code in the common save
    PENDING_KINDS = ("driver", "limits", "shaper", "stealth", "motor", "homing",
                     "extruder")

    def cmd_MOTIONCAL_SAVE_PENDING(self, gcmd):
        self._apply_guard(gcmd)
        items = cfgsave.pending_load(self.data_dir)
        if not items and getattr(self, "_undo_failed", None):
            msg = ("These could not be put back and are still in use: %s. Press "
                   "Discard again to retry, or restart Klipper (a restart returns "
                   "them to what printer.cfg says)" % self._undo_failed_text())
            try:
                # (R2-7) the dashboard's result box says why, like any refusal
                cfgsave.finish(self.data_dir, cfgsave.begin(
                    self.data_dir, "batch", gcmd.get("REQ", ""), {}, True,
                    "failed put-back"), cfgsave.FAILED, (), msg + ". Nothing was saved.")
                self._cfg_cache = None
            except Exception:
                logging.exception("MotionCal: the refusal was not written down")
            raise gcmd.error("MotionCal: nothing saved. " + msg)
        if not items:
            raise gcmd.error("MotionCal: nothing is waiting to be saved")
        drivers = [i for i in items if i.get("kind") == "driver"]
        limits = [i for i in items if i.get("kind") == "limits"]
        shapers = [i for i in items if i.get("kind") == "shaper"]
        plans = {}
        try:
            # 0.44.1 (MC-04): a change Discard could not put back is still in
            # use; nothing is saved until it is back or Klipper restarted
            if getattr(self, "_undo_failed", None):
                raise ValueError(
                    "these could not be put back and are still in use: %s. Press "
                    "Discard again to retry, or restart Klipper (a restart returns "
                    "them to what printer.cfg says), then save"
                    % self._undo_failed_text())
            # 0.44.1 (MC-05): a waiting value the printer no longer runs is
            # saved only on an explicit choice
            # 0.44.1 (R2-1): compared with what the printer runs now, so a
            # change from any card, the console or a merge is caught too
            stale = self._stale_items(items)
            keep = bool(gcmd.get_int("KEEP_QUEUED", 0))
            if stale and not keep:
                raise ValueError(
                    "the printer now runs other values than the waiting ones (%s). "
                    "Send the value in use again with QUEUE=1 to save that, or save "
                    "with KEEP_QUEUED=1 to save the waiting values (values that were "
                    "only tried are not saved)" % "; ".join(
                        self._stale_text(i) for i in stale))
            if stale:
                self._msg(gcmd, "saving the waiting values although the printer runs "
                          "others now (KEEP_QUEUED=1): %s" % "; ".join(
                              self._stale_text(i) for i in stale))
            for d in drivers:
                plans[d["stepper"]] = self._driver_precheck(
                    d["stepper"], d["tuned"], True, d.get("autotune_off"))
            # values that live in an included file: refused here, before
            # anything is changed, unless the user allowed exactly these
            # lines (INCLUDES=1 on the console, a fingerprint from the page)
            self.inc.check_items(items, gcmd.get("INCLUDES", None))
        except ValueError as e:
            # written down too, so the dashboard's result box says why
            cfgsave.finish(self.data_dir, cfgsave.begin(
                self.data_dir, "batch", gcmd.get("REQ", ""), {}, True, "; ".join(
                    i.get("title") or i.get("key") for i in items)),
                cfgsave.FAILED, (), "%s. Nothing was saved; the changes are still in "
                "use and still waiting." % (str(e)[:1].upper() + str(e)[1:]))
            self._cfg_cache = None
            raise gcmd.error("MotionCal: %s; nothing saved" % e)
        req = gcmd.get("REQ", "")
        title = "; ".join(i.get("title") or i.get("key") for i in items)
        notes = ["TMC autotune switched off for %s" % d["stepper"]
                 for d in drivers if plans[d["stepper"]][2]]
        rec = cfgsave.begin(self.data_dir, "batch", req, {}, True, title, notes)
        srec = [None]

        def fail(message):
            cfgsave.finish(self.data_dir, rec, cfgsave.FAILED, (), message)
            if srec[0] is not None:
                shaper_save.finish(self.data_dir, srec[0], shaper_save.FAILED,
                                   message=message)
            self._cfg_cache = None
            return gcmd.error("MotionCal: NOT saved. %s" % message)

        want, backups = {}, []
        try:
            for d in drivers:
                section, w, b = self._driver_commit(d["stepper"], d["tuned"], keep=keep, hits=
                                                    plans[d["stepper"]][1])
                want[section] = w
                if b:
                    backups.append(b)
                    self._msg(gcmd, "[autotune_tmc %s] commented out in %s (copy kept "
                              "in %s)" % (d["stepper"], os.path.basename(b[1]), b[0]))
            for s in [i for i in items if i.get("kind") == "stealth"]:
                from motioncal import exp_stealth
                section, w = exp_stealth.commit(self, s)
                want.setdefault(section, {}).update(w)
            for s in [i for i in items if i.get("kind") == "extruder"]:
                from motioncal import exp_extruder      # extruder driver tune
                section, w, b = exp_extruder.commit(self, s)
                want.setdefault(section, {}).update(w)
                if b:
                    backups.append(b)
        except Exception as e:
            if not isinstance(e, ValueError):
                logging.exception("MotionCal: save failed")
            back = self._restore_text(backups)
            raise fail("%s. Nothing was saved; the changes are still in use and "
                       "still waiting.%s" % (str(e)[:1].upper() + str(e)[1:], back))
        try:
            cfg = self.inc.cfg          # collects; self.inc.commit() below saves
            for li in limits:
                cfg.set("printer", "max_accel", str(int(li["accel"])))
                want["printer"] = {"max_accel": int(li["accel"])}
            for mi in [i for i in items if i.get("kind") == "motor"]:
                from motioncal import driver_report     # [motioncal_driver ...]
                want[mi["section"]] = driver_report.motor_commit(cfg, mi)
            for hi in [i for i in items if i.get("kind") == "homing"]:
                from motioncal import exp_homing        # homing sensitivity
                for section, w in exp_homing.pending_commit(self, hi).items():
                    want.setdefault(section, {}).update(w)
            # any other kind that carries "want": {section: {option: value}} is
            # saved as it stands and read back like the rest
            for gi in items:
                if gi.get("kind") in self.PENDING_KINDS or not isinstance(gi.get("want"), dict):
                    continue
                for section, opts in gi["want"].items():
                    for opt, v in (opts or {}).items():
                        cfg.set(section, opt, str(v))
                        want.setdefault(section, {})[opt] = v
            if shapers:
                picks = {i["axis"]: tuple(i["pick"]) for i in shapers}
                now = self.shaper_now()
                srec[0] = shaper_save.begin(self.data_dir, req, shaper_save.asked(picks),
                                            True, now)
                self._shaper_cfg_set(picks)
                srec[0] = shaper_save.finish(self.data_dir, srec[0], shaper_save.SAVING,
                                             now=now)
        except Exception as e:
            # (0.44.0, R2 4) nothing is saved: autotune goes back as it was
            back = self._restore_text(backups)
            raise fail("%s. Nothing was saved; the changes are still in use and "
                       "still waiting.%s" % (str(e)[:1].upper() + str(e)[1:], back))
        try:
            # (0.44.0, R2 4: a storage error here puts autotune back too)
            cfgsave.finish(self.data_dir, rec, cfgsave.SAVING, want=want,
                           backup=backups[0][0] if backups else None,
                           backups=[b[0] for b in backups], shaper=bool(shapers))
            cfgsave.pending_clear(self.data_dir)
            self._cfg_cache = self._pending_cache = None
            self._msg(gcmd, "saving %d change(s); Klipper restarts. "
                      "Home again before printing" % len(items))
            self.inc.commit(gcmd)
        except Exception as e:
            back = self._restore_text(backups)
            try:
                cfgsave.pending_store(self.data_dir, items)
            except Exception:
                logging.exception("MotionCal: waiting list not stored again")
            self._pending_cache = None
            raise fail("The save was refused: %s.%s The changes are in use until the "
                       "next restart and are still waiting." % (e, back))

    help_MOTIONCAL_DISCARD_PENDING = ("Undo the changes made with QUEUE=1: put the "
                                      "driver, shaper and limits back as they were. "
                                      "Also tries again what an earlier Discard "
                                      "could not put back")

    def _put_back_pending(self, i):
        """Put one waiting change back as it was before; raises on failure.
        Returns what to say."""
        b = i.get("before")
        kind = i.get("kind")
        name = i.get("title") or i.get("key")
        if kind == "driver":
            fields = [f for f in (i.get("tuned") or cfgsave.CHOPPER)
                      if f != "toff" or self.has_enable_pin(i["stepper"])]
            for f in fields:
                if (b or {}).get(f) is None:
                    raise ValueError("the earlier %s is unknown" % f)
            for f in self._write_order(fields, b, self._fields_now(i["stepper"], fields)):
                self.gcode.run_script_from_command(
                    "SET_TMC_FIELD STEPPER=%s FIELD=%s VALUE=%d"
                    % (i["stepper"], f, int(b[f])))
            # the queued state is gone with it (R2-2)
            (getattr(self, "_drv_snap", None) or {}).pop(i["stepper"], None)
        elif kind == "stealth":
            from motioncal import exp_stealth
            exp_stealth.put_back(self, i)
        elif kind == "extruder":
            from motioncal import exp_extruder
            exp_extruder.put_back(self, i)
        elif kind == "homing":
            from motioncal import exp_homing
            exp_homing.pending_discard(self, i)
        elif kind == "limits":
            if not b:
                raise ValueError("the earlier max_accel is unknown")
            self.gcode.run_script_from_command("SET_VELOCITY_LIMIT ACCEL=%d" % int(b))
        elif kind == "shaper":
            ax = i["axis"]
            if b and isinstance(b.get("custom"), dict):
                # Kalico's custom shaper or smoother, put back whole
                self.gcode.run_script_from_command(
                    "SET_INPUT_SHAPER SHAPER_TYPE_%s=%s %s" % (
                        ax, b["type"], " ".join(
                            "%s_%s=%s" % (k, ax, v)
                            for k, v in sorted(b["custom"].items()))))
            elif b:
                self.gcode.run_script_from_command(
                    "SET_INPUT_SHAPER SHAPER_TYPE_%s=%s SHAPER_FREQ_%s=%.1f "
                    "DAMPING_RATIO_%s=%.3f" % (ax, b["type"], ax, b["freq"],
                                               ax, b["damping"]))
            else:
                self.gcode.run_script_from_command(
                    "SET_INPUT_SHAPER SHAPER_FREQ_%s=0" % ax)
        elif isinstance(i.get("undo"), list):
            # any other kind: the commands it wrote down for the way back
            for line in i["undo"]:
                self.gcode.run_script_from_command(str(line))
        elif kind == "motor":
            # MotionCal's own record of the motor: dropping it is the undo
            return "dropped: %s (nothing in the printer to put back)" % name
        else:
            raise ValueError("MotionCal has no way back for this kind of change")
        return "put back: %s" % name

    def cmd_MOTIONCAL_DISCARD_PENDING(self, gcmd):
        self._apply_guard(gcmd)
        items = cfgsave.pending_load(self.data_dir)
        again = list(getattr(self, "_undo_failed", None) or [])
        if not items and not again:
            self._msg(gcmd, "nothing is waiting to be saved")
            return
        # the earlier failures first, so that their (older) values win a merge
        self._undo_failed = []
        for i in [e["item"] for e in again] + items:
            try:
                self._msg(gcmd, self._put_back_pending(i))
            except Exception as e:
                logging.info("MotionCal: putting back %s failed: %s", i.get("key"), e)
                self._note_undo_failed(i, str(e))
        # (0.44.1, MC-04) the waiting list is emptied either way, so Save can
        # never write the tuned values of a change that is half back; what
        # failed is kept apart and blocks Save until it is back or Klipper
        # restarted
        cfgsave.pending_clear(self.data_dir)
        still = self._undo_failed
        self._pending_cache = None
        if still:
            raise gcmd.error(
                "MotionCal: could not put back: %s. These stay in use, and Save is "
                "refused until they are back. Press Discard again to retry, or "
                "restart Klipper: a restart returns everything to what printer.cfg "
                "says." % self._undo_failed_text())
        self._msg(gcmd, "the printer is back to what it was; nothing was saved")

    def _cfg_after_restart(self):
        """After a start: changes that were only in use are gone with the
        restart; and the record of a save is completed from what the printer
        loaded (for a driver, from what the driver now holds)."""
        try:
            lost = cfgsave.pending_load(self.data_dir)
            if lost:
                cfgsave.pending_clear(self.data_dir)
                self.web.note("%d change(s) that were in use but not saved ended with "
                              "the restart: %s" % (len(lost), "; ".join(
                                  i.get("title") or "" for i in lost)))
            # what the last save changed in an included file, and lines
            # MotionCal wrote there that are gone (said once)
            for s in self.inc.after_restart():
                self.web.note(s)
            rec = cfgsave.load(self.data_dir)
            if not rec or rec.get("state") != cfgsave.SAVING:
                return
            settings = self._settings_now()
            have, unread = {}, []
            for sec, opts in rec["want"].items():
                got = dict(settings.get(sec.lower()) or {})
                # driver_* options are read from the driver itself; the other
                # options of a driver section (run_current, interpolate, ...)
                # from what Klipper loaded
                if sec.lower().startswith("tmc") and any(
                        o.lower().startswith("driver_") for o in opts):
                    try:
                        name = sec.split(None, 1)[1]
                        _, fields = self._driver_of(name)
                        live = self._live_driver(fields, got)
                        if not self.has_enable_pin(name):
                            live.pop("toff", None)  # 0 while the motor is off
                        for opt in opts:
                            f = opt[len("driver_"):]
                            if f in live:
                                got[opt] = live[f]
                    except (ValueError, IndexError) as e:
                        logging.info("MotionCal: reading %s back failed: %s", sec, e)
                        unread.append("%s could not be read back from the driver (%s)"
                                      % (sec, e))
                elif sec.lower() == "printer" and "max_accel" in opts:
                    th = self._toolhead()
                    got["max_accel"] = th.get_status(
                        self.reactor.monotonic()).get("max_accel")
                have[sec] = {o: got.get(o) for o in opts}
            bad = cfgsave.differences(rec["want"], have) + unread
            rec = cfgsave.finish(self.data_dir, rec,
                                 cfgsave.DIFFERS if bad else cfgsave.SAVED, bad,
                                 now=have)
            self._cfg_cache = None
            self.web.note("%s %s after the restart%s" % (
                rec["title"], "NOT as asked" if bad else "saved and confirmed",
                (": " + "; ".join(bad)) if bad else ""))
        except Exception:
            logging.exception("MotionCal: checking the saved settings failed")

    def cfg_last(self):
        """The latest driver/limits request and its outcome (cached 2 s)."""
        now = time.monotonic()
        c = getattr(self, "_cfg_cache", None)
        if c is None or now - c[0] > 2.:
            c = self._cfg_cache = (now, cfgsave.load(self.data_dir))
        return c[1]

    def get_status(self, eventtime):
        st = self.web.get_status(eventtime)
        if isinstance(st, dict):
            # 0.45.0 (M4): null, or what the Status card shows while MotionCal
            # refuses to move (interfaces-A.md)
            try:
                st["position_lost"] = self.position_lost_status()
            except Exception:
                logging.exception("MotionCal: position_lost status failed")
                st["position_lost"] = None
        return st

    def _stop_point(self):
        """Safe point to stop between passes (dashboard Stop button). Also
        where Klipper's main loop is given time to catch up before the next
        motion is queued."""
        self.web.check_stop()
        self.settle()

    # -- keeping Klipper's main loop free ---------------------------------------
    # Klipper runs everything on one loop: step generation, the clock
    # synchronisation with each board, heaters, the web requests. Kalico
    # prepares steps only 0.45-0.7 s ahead. Work that holds the loop for about
    # half a second while the toolhead moves ends in "Timer too close", and a
    # long hold between moves can do the same to the next move (2026-12-20,
    # a Kalico printer: twice by the dashboard asking for the run list during a sweep,
    # once by 12.9 s of saving between the two motors of a calibration).
    # So: anything slow that is plain computing or file work goes to a worker
    # thread with `offload`, and the loop keeps running meanwhile.
    def _inline_work(self):
        """True where work must run on the spot: Klipper's batch mode (its
        input is run to the end before the loop looks at anything else)."""
        if self._inline is None:
            try:
                self._inline = bool(self.printer.get_start_args().get(
                    "debugoutput")) and not os.environ.get(
                        "MOTIONCAL_WORKER")
            except Exception:
                self._inline = False
        return self._inline

    def offload(self, func, *args, **kwargs):
        """Run func(*args, **kwargs) in a worker thread and return what it
        returns (or raise what it raises). The caller waits; Klipper's loop
        does not. Only for work that touches no Klipper object: computing,
        reading and writing files."""
        if self._inline_work():
            return func(*args, **kwargs)
        reactor = self.printer.get_reactor()
        try:
            reactor.pause(reactor.monotonic())
        except Exception:
            # waiting is not allowed here (a start-up handler), so there is
            # nothing to hand the loop to: do the work on the spot
            return func(*args, **kwargs)
        done = reactor.completion()
        box = []

        def work():
            try:
                box.append((None, func(*args, **kwargs)))
            except BaseException as e:      # handed to the caller below
                box.append((e, None))
            reactor.async_complete(done, True)

        worker = threading.Thread(target=work, name="motioncal-work",
                                  daemon=True)
        worker.start()
        done.wait()
        if not box:
            worker.join()
        err, value = box[0]
        if err is not None:
            raise err
        return value

    def settle(self, limit=2.0):
        """Give the main loop its turn until it is no longer running late,
        so that timers held up by earlier work are done before motion is
        queued. Returns the seconds this took."""
        if self._inline_work():
            return 0.
        reactor = self.printer.get_reactor()
        start = now = reactor.monotonic()
        step = 0.01
        try:
            while now - start < limit:
                woke = reactor.pause(now + step)
                late = woke - (now + step)
                now = woke
                if late < 0.01:
                    break
        except Exception:
            pass                # pausing not allowed here: nothing to do
        return now - start

    def _is_shutdown(self):
        fn = getattr(getattr(self, "printer", None), "is_shutdown", None)
        try:
            return bool(fn()) if callable(fn) else False
        except Exception:
            return False

    def _need_info(self, gcmd):
        if self.info is None:
            raise gcmd.error("MotionCal: discovery failed: %s"
                             % (self.changes or {}).get("error"))

    # -- small helpers -----------------------------------------------------------
    def _msg(self, gcmd, text):
        self.web.note(text)
        if self.web.task is not None:
            self.web.stage = text.split("\n")[0][:160]
        gcmd.respond_info(text if text.startswith("MotionCal") else
                          "MotionCal: " + text)

    def _toolhead(self):
        return self.printer.lookup_object("toolhead")

    def _now(self):
        return self.reactor.monotonic()

    def _chips(self, gcmd, axis=None):
        names = gcmd.get("CHIP", None)
        names = ([n.strip() for n in names.split(",")] if names else None)
        if not names and axis in ("x", "y"):
            # A bed-slinger measures Y with a sensor on the bed: Klipper's
            # [resonance_tester] accel_chip_x / accel_chip_y
            per = self._axis_chip(axis)
            if per:
                names = [per]
        names = (names or self.accel_chips
                 or [a["name"] for a in self.info.get("accelerometers", [])])
        objs = []
        for n in names:
            obj = self.printer.lookup_object(n, None)
            if obj is None or not hasattr(obj, "start_internal_client"):
                raise gcmd.error("MotionCal: accelerometer [%s] unavailable" % n)
            objs.append((n, obj))
        if not objs:
            raise gcmd.error("MotionCal: no accelerometer configured")
        return objs

    def _axis_chip(self, axis):
        rt = (self.settings or {}).get("resonance_tester", {})
        v = rt.get("accel_chip_" + axis)
        return v.strip() if v else None

    def _set_limits(self, velocity=None, accel=None):
        th = self._toolhead()
        try:
            th.set_max_velocities(_num(velocity), _num(accel), None, 0.)
        except TypeError:           # older signature without min_cruise_ratio
            th.set_max_velocities(_num(velocity), _num(accel), None)

    def _save_limits(self):
        st = self._toolhead().get_status(self._now())
        return (st["max_velocity"], st["max_accel"],
                st.get("square_corner_velocity"), st.get("minimum_cruise_ratio"))

    def _restore_limits(self, saved):
        th = self._toolhead()
        try:
            th.set_max_velocities(*[_num(x) for x in saved])
        except TypeError:
            th.set_max_velocities(*[_num(x) for x in saved[:3]])

    def _cfg_limits(self):
        lim = self.info["limits"]
        return float(lim["max_velocity"]), float(lim["max_accel"])

    def _phase_plugin_active(self):
        return any(s.split()[0] == "phase_correction" for s in self.settings or {})

    UNSUPPORTED_KIN = ("delta", "rotary_delta", "deltesian", "polar", "winch")

    def _refuse_printing(self, gcmd):
        """The print part of _guard alone, for commands that work on saved
        runs and do not need the printer's description."""
        stats = self.printer.lookup_object("print_stats", None)
        if stats is not None and stats.get_status(self._now()).get("state") in (
                "printing", "paused"):
            raise gcmd.error("MotionCal: refused while a print is active")

    # -- "the position may be lost" (0.45.0, M4) ----------------------------------
    # After a fault that may have cost steps (a suspected stall in the rail drag
    # map, a sensorless homing test that broke off, ...) the axes are marked as
    # not homed where Klipper allows it (exp_homing._unhome). Some Klipper
    # builds cannot clear the homed state, and then nothing in Klipper stops
    # the next move. So MotionCal keeps its own note: while it is set, every
    # MotionCal command that moves refuses. It is removed axis by axis when
    # Klipper reports a finished homing of that axis (homing:home_rails_end:
    # sent by stock Klipper and Kalico after the homing moves of a G28,
    # also from homing_override and safe_z_home, which call G28; Kalico main
    # sends it after a failed homing too, with homing_successful False), and
    # by a restart of Klipper (a new MotionCal object).
    def position_lost_set(self, axes, why=None, cleared=False):
        """Note that the position of `axes` ("x", "xy", "xyz") may be lost.
        why: a short reason in words ("a possible stall in the rail drag
        map"). cleared: True when Klipper's own homed state of those axes was
        cleared too (Klipper then refuses moves by itself). Returns the
        state, or None for no axes."""
        axes = "".join(a for a in "xyz" if a in str(axes or "").lower())
        if not axes:
            return None
        old = getattr(self, "_lost", None) or {}
        whys = list(old.get("whys") or [])
        why = str(why).strip().rstrip(". ") if why else ""
        if why and why not in whys:
            whys.append(why)
        both = "".join(a for a in "xyz" if a in axes or a in old.get("axes", ""))
        self._lost = {"axes": both, "whys": whys,
                      "since": old.get("since") or round(time.time(), 1),
                      "cleared": bool(cleared) and bool(old.get("cleared", True))}
        logging.warning("MotionCal: position of %s may be lost (%s); MotionCal "
                        "moves nothing until they are homed",
                        both.upper(), "; ".join(whys) or "no reason given")
        return dict(self._lost)

    def position_lost(self):
        """The state set by position_lost_set (a copy), or None. Where
        Klipper's homed state had been cleared and shows those axes homed
        again (a homing that sent no event, SET_KINEMATIC_POSITION), the
        position is taken as known again."""
        lost = getattr(self, "_lost", None)
        if not lost:
            return None
        if lost.get("cleared"):
            try:
                homed = self._toolhead().get_status(self._now()).get(
                    "homed_axes", "")
                if all(a in homed for a in lost["axes"]):
                    self._position_found("Klipper shows %s homed again"
                                         % " and ".join(lost["axes"].upper()))
                    return None
            except Exception:
                logging.exception("MotionCal: reading the homed axes failed")
        return dict(lost)

    def position_lost_text(self, lost=None):
        """The sentence for a refusal and for the Status card."""
        lost = lost or self.position_lost()
        if not lost:
            return None
        names = " and ".join(lost["axes"].upper())
        text = "the position of %s may be lost" % names
        if lost.get("whys"):
            text += " (%s)" % "; ".join(lost["whys"])
        if self._homed_shown(lost):
            text += (", although Klipper still shows %s as homed"
                     % ("it" if len(lost["axes"]) == 1 else "them"))
        return text + ". Home the printer (G28) first"

    def _homed_shown(self, lost):
        """True when Klipper shows every lost axis as homed right now (R1-3:
        worked out when asked: after a failed G28 Klipper switches the
        motors off and shows nothing homed, whatever it showed before)."""
        if lost.get("cleared"):
            return False
        try:
            homed = self._toolhead().get_status(self._now()).get(
                "homed_axes", "")
        except Exception:
            return False
        return all(a in homed for a in lost["axes"])

    def position_lost_status(self):
        """For get_status: None, or the state with the sentence."""
        lost = self.position_lost()
        if not lost:
            return None
        return {"axes": lost["axes"].upper(), "whys": list(lost["whys"]),
                "since": lost["since"], "homed_shown": self._homed_shown(lost),
                "text": "MotionCal: " + self.position_lost_text(lost)}

    def _refuse_if_lost(self, gcmd=None):
        """A command error (gcmd given) or a MotionCalError while the position
        may be lost."""
        lost = self.position_lost()
        if not lost:
            return
        text = "refused: " + self.position_lost_text(lost)
        if gcmd is not None:
            raise self._as_error(gcmd, FaultError(text))
        raise FaultError(text)

    @staticmethod
    def _as_error(gcmd, e):
        """The command error for a MotionCal error. One for a FaultError is
        marked (motioncal_fault): the Everything sequence does not go on to
        its next part after it, as it does after other command errors."""
        err = gcmd.error("MotionCal: %s" % e)
        if isinstance(e, FaultError):
            try:
                err.motioncal_fault = True
            except Exception:
                pass
        return err

    def _position_found(self, how):
        self._lost = None
        logging.info("MotionCal: position known again (%s)", how)
        try:
            self.web.note("Position known again (%s): MotionCal tests can "
                          "move again" % how)
        except Exception:
            logging.exception("MotionCal: note not kept")

    def _homed_rails(self, homing_state, rails):
        """homing:home_rails_end. Never raises: an error here would fail the
        G28 that sent it."""
        try:
            lost = getattr(self, "_lost", None)
            if not lost:
                return
            if getattr(homing_state, "homing_successful", True) is False:
                return                  # Kalico main: sent after a failure too
            done = self._rail_axes(homing_state, rails)
            left = "".join(a for a in lost["axes"] if a not in done)
            if left == lost["axes"]:
                return
            if left:
                self._lost = dict(lost, axes=left)
                logging.info("MotionCal: %s homed; %s still to home",
                             done.upper(), left.upper())
            else:
                self._position_found("%s homed" % " and ".join(
                    a for a in lost["axes"].upper()))
        except Exception:
            logging.exception("MotionCal: homing event not handled")

    def _rail_axes(self, homing_state, rails):
        """The axes ("xy") a home_rails call has just homed: from each rail's
        name (stepper_x -> x), else its place in the kinematics' rails, else
        the axes the G28 asked for."""
        out = set()
        try:
            kin_rails = list(getattr(self._toolhead().get_kinematics(),
                                     "rails", None) or [])[:3]
        except Exception:
            kin_rails = []
        for r in rails or []:
            try:
                name = str(r.get_name()).split()[-1].lower()
            except Exception:
                name = ""
            if name.startswith("stepper_") and name[8:] in ("x", "y", "z"):
                out.add(name[8:])
            elif any(r is k for k in kin_rails):
                out.add("xyz"[[r is k for k in kin_rails].index(True)])
            else:
                try:
                    out.update("xyz"[int(i)] for i in homing_state.get_axes()
                               if 0 <= int(i) < 3)
                except Exception:
                    pass
        return "".join(a for a in "xyz" if a in out)

    def _guard(self, gcmd, moves=True):
        self._need_info(gcmd)
        kin = str(self.info.get("kinematics") or "").lower()
        if moves and (kin in self.UNSUPPORTED_KIN or "x" not in (
                self.info.get("axes") or {})):
            raise gcmd.error("MotionCal: %s printers are not supported (tests "
                             "need separate X and Y axes: Cartesian, CoreXY and "
                             "similar)" % (kin or "this kind of"))
        stats = self.printer.lookup_object("print_stats", None)
        if stats is not None and stats.get_status(self._now()).get("state") in (
                "printing", "paused"):
            raise gcmd.error("MotionCal: refused while a print is active")
        if not moves:
            return True
        # 0.45.0 (M4): no MotionCal motion while the position may be lost
        self._refuse_if_lost(gcmd)
        if getattr(self.web, "seq", None) is None:
            # 0.44.1 (S1 5): every test that moves refuses while another
            # runs, and when it waited behind one (Klipper holds a console
            # command back until the running one ends). The parts of the
            # Everything sequence pass this check once, at its start.
            from motioncal import exp_stealth
            exp_stealth.refuse_if_busy(self, gcmd)
        homed = self._toolhead().get_status(self._now())["homed_axes"]
        if not all(a in homed for a in "xyz"):
            raise gcmd.error("MotionCal: home all axes first (G28)")
        if not gcmd.get_int("CONFIRM", 0):
            self._msg(gcmd, "this test moves the toolhead across the bed. Clear the "
                      "bed of anything the toolhead could hit, then repeat the "
                      "command with CONFIRM=1")
            return False
        return True

    def _default_point(self):
        ax = self.info["axes"]
        cx = (ax["x"]["min"] + ax["x"]["max"]) / 2.
        cy = (ax["y"]["min"] + ax["y"]["max"]) / 2.
        rt = (self.settings or {}).get("resonance_tester", {})
        pp = rt.get("probe_points")
        if pp:
            try:
                first = pp.strip().splitlines()[0].split(",")
                cx, cy = float(first[0]), float(first[1])
            except (ValueError, IndexError):
                pass
        return [cx, cy, self.test_z]

    def _belt_point(self):
        """The belt test's default point: the centre of travel, where both
        belt paths are about equally long (Wobblescope's default too)."""
        ax = self.info["axes"] if self.info else {}
        try:
            return [(ax["x"]["min"] + ax["x"]["max"]) / 2.,
                    (ax["y"]["min"] + ax["y"]["max"]) / 2., self.test_z]
        except (KeyError, TypeError):
            return self._default_point() if self.info else None

    def _center(self, gcmd):
        ax = self.info["axes"]
        cx, cy, _ = self._default_point()
        cur_z = self._toolhead().get_position()[2]
        zmax = ax.get("z", {}).get("max") or 1e9
        z = min(max(cur_z, gcmd.get_float("Z", self.test_z)), zmax - 5.)
        return [gcmd.get_float("X", cx), gcmd.get_float("Y", cy), z]

    def _move(self, xyz, speed):
        """Travel to xyz. 0.44.1 (S1 1): never across the bed while low. A
        travel that also raises Z goes up first and then across; one that
        lowers Z goes across first and then down. A travel in Z alone, or
        across at the same height, is one move. Full coordinates every time
        (None keeps the axis where it is)."""
        th = self._toolhead()
        cur = list(th.get_position())
        n = max(3, len(xyz))
        want = [cur[i] if i >= len(xyz) or xyz[i] is None else xyz[i]
                for i in range(min(n, len(cur)))]
        across = any(abs(float(want[i]) - float(cur[i])) > 1e-6 for i in (0, 1))
        dz = float(want[2]) - float(cur[2])
        if across and dz > 1e-6:
            th.manual_move([_num(cur[0]), _num(cur[1]), _num(want[2])], _num(speed))
        elif across and dz < -1e-6:
            th.manual_move([_num(want[0]), _num(want[1]), _num(cur[2])], _num(speed))
        th.manual_move([_num(x) for x in want[:3]], _num(speed))

    # -- run lifecycle -----------------------------------------------------------
    def _new_run(self, tests, gcmd):
        # a refused TAG= must not leave an empty run folder behind (0.44.0)
        tag = gcmd.get("TAG", None)
        if tag and not re.match(r"^[A-Za-z0-9_.\-]{1,24}\Z", tag):
            raise gcmd.error("MotionCal: TAG may hold letters, digits and "
                             "_.- (up to 24)")
        root = os.path.join(self.data_dir, "runs")
        run_id = runs.new_run_id(root)
        run_dir = os.path.join(root, run_id)
        os.makedirs(os.path.join(run_dir, runs.RAW), exist_ok=True)
        self._live_runs().add(run_id)
        try:
            start = self.printer.get_start_args()
            meta = {"run_id": run_id, "version": __version__, "created": time.time(),
                    "software_version": start.get("software_version"),
                    "klipper_path": self.klipper_path, "tests": list(tests),
                    "discovery": self.info, "changes": self.changes,
                    "settings": {"accel_per_hz": self.accel_per_hz,
                                 "hz_per_sec": self.hz_per_sec, "fmin": self.fmin,
                                 "fmax": self.fmax,
                                 "sweeping_accel": self.sweeping_accel,
                                 "sweeping_period": self.sweeping_period,
                                 "survey_accel": self.survey_accel,
                                 "survey_cruise_time": self.survey_cruise_s,
                                 "phase_min_um": self.min_um},
                    "command": gcmd.get_commandline(), "warnings": [], "done": [],
                    "errors": []}
            meta["temps"] = self._temps()
            if tag:
                meta["tag"] = tag
            if self._phase_plugin_active():
                meta["warnings"].append(
                    "[phase_correction] (another plugin) is configured. If it is "
                    "enabled, the motor survey measures the corrected motor, not the "
                    "bare one.")
            self._coolstep_refresh()
            for w in self.info.get("warnings", []):
                meta["warnings"].append(w)
        except BaseException:
            self._live_runs().discard(run_id)
            raise
        return run_dir, meta

    TEMP_PREFIXES = ("extruder", "heater_bed", "heater_generic ",
                     "temperature_sensor ", "temperature_fan ")

    def _temps(self):
        """Temperatures at the start of a run (chamber, bed, hotend...): belts
        and frame behave differently hot and cold."""
        out = {}
        now = self._now()
        for name, obj in self.printer.lookup_objects():
            if not name.startswith(self.TEMP_PREFIXES) or not hasattr(obj, "get_status"):
                continue
            try:
                t = obj.get_status(now).get("temperature")
                if t is not None:
                    out[name.split(" ", 1)[-1]] = round(float(t), 1)
            except Exception:
                pass
        return out

    def _save_meta(self, run_dir, meta):
        runs.write_json(os.path.join(run_dir, "meta.json"), meta)

    def _watch_start(self):
        if self._inline_work():
            return
        if self.loop_watch is None:
            self.loop_watch = LoopWatch(self.printer.get_reactor(),
                                        lambda: self.web.stage,
                                        self._motion_pending)
        self.loop_watch.start()

    def _motion_pending(self, eventtime):
        """True while moves already queued have not finished on the board."""
        th = self._toolhead()
        return th.print_time > th.mcu.estimated_print_time(eventtime)

    def _watch_stop(self, gcmd, meta):
        """Record how long Klipper's main loop was held up during the run."""
        w = self.loop_watch
        if w is None or w.timer is None:
            return
        w.stop()
        res = meta["main_loop"] = w.result()
        logging.info("MotionCal: main loop held up for at most %.3f s during "
                     "run %s, %.3f s while the toolhead moved (%d times over "
                     "0.1 s) %s", res["worst_s"], meta.get("run_id"),
                     res["worst_moving_s"], res["over_100ms"], res["longest"])
        if res["worst_moving_s"] >= self.LOOP_WARN:
            first = [e for e in res["longest"] if e["moving"]]
            text = ("Klipper's main loop was held up for %.2f s while the "
                    "toolhead was moving%s. Under about 0.4 s is safe; longer "
                    "risks a \"Timer too close\" shutdown. Please report "
                    "this with the run's zip" % (res["worst_moving_s"], (
                        " (%s; %s)" % (first[0]["during"], first[0]["in"]))
                        if first else ""))
            meta["warnings"].append(text)
            self._msg(gcmd, "warning: " + text)

    def _execute(self, gcmd, tests, extra=None):
        """Run the tests as one run. Returns True when they were stopped from
        the dashboard before all of them were made."""
        configured = self.travel_speed
        vmax, _ = self._cfg_limits()
        self.travel_speed = gcmd.get_float("TRAVEL_SPEED", configured, above=1.,
                                           maxval=vmax)
        try:
            return self._execute_run(gcmd, tests, extra)
        finally:
            self.travel_speed = configured

    # -- free memory (0.42.2) ------------------------------------------------------
    def _sweep_seconds(self, gcmd):
        try:
            return ((gcmd.get_float("FREQ_END", self.fmax)
                     - gcmd.get_float("FREQ_START", self.fmin))
                    / gcmd.get_float("HZ_PER_SEC", self.hz_per_sec))
        except Exception:
            return 130.         # a wrong value is refused by the test itself

    def _check_memory(self, gcmd, tests):
        """Refuse a test that this computer has not enough free memory for,
        before anything moves: running out ends in the system killing
        Klipper in the middle of the test. A little above that, a warning."""
        short = None
        try:
            if self._inline_work():
                return
            sweep_s, need, count = self._sweep_seconds(gcmd), 0., 1
            for t in tests:
                try:
                    n = 1 if t == "phase" else len(self._chips(
                        gcmd, t[-1] if t.startswith("shaper_") else None))
                except Exception:
                    n = 1               # said by the test itself
                mb = memory.need_mb(t, n, sweep_s)
                if mb > need:
                    need, count = mb, n
            free = memory.available_mb() if need else None
            if free is not None and free < need + memory.WARN_MB:
                # what this process holds without using it comes first
                self._memory_back()
                free = memory.available_mb()
            state, text = memory.verdict(free, need, count)
            if state == "short":
                short = text
            elif text:
                self._msg(gcmd, "warning: " + text)
        except Exception:
            logging.exception("MotionCal: free memory could not be checked")
        if short:
            raise gcmd.error("MotionCal: " + short)

    def _memory_back(self):
        """Freed memory back to the system, in the worker thread."""
        if not self._inline_work():
            self.offload(memory.give_back)

    def _live_runs(self):
        """Run ids in progress (delete_run refuses them)."""
        s = getattr(self.web, "live_runs", None)
        if not isinstance(s, set):
            s = set()
            try:
                self.web.live_runs = s
            except Exception:
                pass
        return s

    def _recount(self):
        f = getattr(self.web, "recount", None)
        if f is not None:
            try:
                f()
            except Exception:
                logging.exception("MotionCal: data folder not recounted")

    def _check_disk(self, gcmd):
        """Refuse a test that records when the storage is nearly full, before
        anything moves (0.44.0, finding 43): a full card is what turned a
        save into a shutdown before 0.44.0, and a run takes up to ~100 MB."""
        try:
            why = self.web.space_refusal()
        except Exception:
            logging.exception("MotionCal: free space not checked")
            why = None
        if why:
            raise gcmd.error(why)

    SWEEP_TESTS = ("shaper_x", "shaper_y", "belts")

    def _execute_run(self, gcmd, tests, extra=None):
        if any(t in self.SWEEP_TESTS for t in tests):
            # before anything moves (the sweep checks it again itself)
            try:
                why = _sweep_too_long(
                    gcmd.get_float("FREQ_START", self.fmin),
                    gcmd.get_float("FREQ_END", self.fmax),
                    gcmd.get_float("HZ_PER_SEC", self.hz_per_sec))
            except Exception:
                why = None              # a wrong value is refused by the test
            if why:
                raise gcmd.error(why)
        self._check_disk(gcmd)
        self._check_memory(gcmd, tests)
        run_dir, meta = self._new_run(tests, gcmd)
        try:
            return self._execute_run_in(gcmd, tests, extra, run_dir, meta)
        finally:
            self._live_runs().discard(meta["run_id"])
            self._recount()

    def _execute_run_in(self, gcmd, tests, extra, run_dir, meta):
        if extra:
            meta["warnings"].extend(extra.get("warnings", []))
            if extra.get("sequence"):
                meta["sequence"] = extra["sequence"]
        self.web.begin("run %s: %s" % (meta["run_id"], ", ".join(tests)))
        result = "finished"
        try:
            self._msg(gcmd, "run %s: %s" % (meta["run_id"], ", ".join(tests)))
            for w in meta["warnings"]:
                self._msg(gcmd, "warning: " + w)
            self._save_meta(run_dir, meta)
            self._watch_start()
            try:
                stopped = self._execute_tests(gcmd, tests, run_dir, meta)
            except Exception:
                try:
                    self._watch_stop(gcmd, meta)
                except Exception:
                    logging.exception("MotionCal: main loop record not kept")
                self._analyze_after_fault(gcmd, run_dir, meta)
                raise
            else:
                self._watch_stop(gcmd, meta)
            if stopped:
                result = "stopped from the dashboard; analysing what was recorded"
            self._memory_back()     # the analysis needs it now
            meta["finished"] = time.time()
            self._save_meta(run_dir, meta)
            self.web.set_span(.97, 1.)
            self.web.progress(0., "analysing")
            self._analyze(gcmd, run_dir)
        except Exception as e:
            result = "stopped: %s" % (e,)
            raise
        finally:
            self.web.end(result, meta["run_id"])
        # True: the tests were cut short from the dashboard. A Stop that only
        # arrives during the analysis leaves this False: every test was made.
        return bool(stopped)

    def _execute_tests(self, gcmd, tests, run_dir, meta):
        """Run the tests; returns True when stopped from the dashboard (the
        data recorded so far is then analysed as usual)."""
        from motioncal import webapi
        moving = [t for t in tests if t != "drivers"]
        saved = self._save_limits()
        shaper = self.printer.lookup_object("input_shaper", None)
        shaping_off = False
        n = max(1, len(moving))
        try:
            if "drivers" in tests:
                meta["drivers"] = self._driver_snapshot()
                meta["done"].append("drivers")
            if moving:
                # 0.45.0 (M4): also inside the Everything sequence, whose
                # parts pass _guard once, at its start
                self._refuse_if_lost()
                center = self._center(gcmd)
                meta["center"] = center
                if shaper is not None and hasattr(shaper, "disable_shaping"):
                    self._toolhead().wait_moves()
                    shaper.disable_shaping()
                    shaping_off = True
                if moving != ["stepcheck"]:
                    # (0.43.0: the lost-steps check compares the place the
                    # toolhead stands at, so it is not moved away first)
                    self._move(center, self.travel_speed)
                self._toolhead().wait_moves()
            for i, t in enumerate(moving):
                self._stop_point()
                self._refuse_if_lost()          # 0.45.0 (M4)
                meta.setdefault("phase_state", {})[t] = self._phase_state()
                self.web.set_span(.97 * i / n, .97 * (i + 1) / n)
                self.web.progress(0., t)
                failing = False
                try:
                    if t == "accel":
                        self._test_accel(gcmd, run_dir, center)
                    elif t.startswith("shaper_"):
                        self._test_sweep(gcmd, run_dir, center, t.split("_")[1],
                                         meta=meta)
                    elif t == "belts":
                        if not kinematics.is_corexy(self.info["kinematics"]):
                            meta["warnings"].append("belts: CoreXY only, skipped")
                            self._msg(gcmd, "belt test skipped: it compares the "
                                      "two crossed belts of a CoreXY printer, "
                                      "and this printer is %s"
                                      % self.info["kinematics"])
                            continue
                        # Belt A (+X-Y, sweep file "b") first, then belt B, the
                        # order Wobblescope uses: the first sweep of a pair can
                        # read differently from the second. Then the pair
                        # again: one run of a belt can differ from the next
                        # with nothing changed, and only a repeat shows it.
                        reps = gcmd.get_int("BELT_REPEATS", self.belt_repeats,
                                            minval=1, maxval=3)
                        meta["belt_repeats"] = reps
                        bp = self._belt_point()
                        bcenter = [gcmd.get_float("X", bp[0]),
                                   gcmd.get_float("Y", bp[1]), center[2]]
                        meta["belt_center"] = bcenter
                        order = [(ax, k + 1) for k in range(reps)
                                 for ax in ("b", "a")]
                        for i_sw, (ax, k) in enumerate(order):
                            if i_sw:
                                self.web.progress(i_sw / float(len(order)))
                                self._stop_point()
                            self._test_sweep(gcmd, run_dir, bcenter, ax,
                                             repeat=k, repeats=reps, meta=meta)
                    elif t in ("ringing", "bedmap", "tune", "limits"):
                        from motioncal import exp_tests
                        try:
                            getattr(exp_tests, t)(self, gcmd, run_dir, center, meta)
                        except exp_tests.ExpError as e:
                            raise MotionCalError(str(e))
                    elif t == "stealth":
                        from motioncal import exp_stealth
                        try:
                            exp_stealth.run(self, gcmd, run_dir, center, meta)
                        except exp_stealth.StealthError as e:
                            raise MotionCalError(str(e))
                    elif t in ("drag", "stepcheck", "zlash"):
                        # Mechanics tab (0.43.0): motioncal/mech/
                        from motioncal import mech
                        try:
                            mech.run(self, t, gcmd, run_dir, center, meta)
                        except mech.MechError as e:
                            raise MotionCalError(str(e))
                    elif t == "homing":
                        from motioncal import exp_homing
                        try:
                            exp_homing.tune(self, gcmd, run_dir, center, meta)
                        except exp_homing.HomingError as e:
                            raise MotionCalError(str(e))
                    elif t in ("extruder", "exttune"):
                        from motioncal import exp_extruder
                        try:
                            (exp_extruder.run_test if t == "extruder" else
                             exp_extruder.run_tune)(self, gcmd, run_dir, center, meta)
                        except exp_extruder.ExtruderError as e:
                            raise MotionCalError(str(e))
                    elif t == "axes":
                        self._test_axes(gcmd, run_dir, center)
                    elif t == "vibrations":
                        self._test_vibrations(gcmd, run_dir, center)
                    elif t == "motors":
                        # the survey measures the bare motors
                        eng = self.phase.engine
                        on = [nm for nm, m in eng.motors.items()
                              if m.attached] if eng else []
                        if on:
                            eng.set_enabled(on, False)
                            meta["warnings"].append(
                                "MotionCal phase correction was switched off "
                                "for the motor survey and back on after it")
                        try:
                            meta["motors"] = self._test_motors(gcmd, run_dir,
                                                               center)
                        finally:
                            if on:
                                eng.set_enabled(on, True)
                    meta["done"].append(t)
                except BaseException:
                    failing = True
                    raise
                finally:
                    # 0.45.0: each put-back on its own; limits that could not
                    # be put back end the run (no next test at the wrong
                    # limits), without hiding an error already on its way
                    back = self._each([("limits", lambda: self._restore_limits(
                        saved))])
                    if back:
                        meta["errors"].append(
                            "speed and acceleration limits not put back (%s); "
                            "restart Klipper before printing" % back[0][1])
                    try:
                        self._save_meta(run_dir, meta)
                    except Exception:
                        logging.exception("MotionCal: run notes not saved")
                    if back and not failing:
                        raise FaultError(
                            "the speed and acceleration limits could not be "
                            "put back after %s (%s), so no further test was "
                            "run; restart Klipper before printing"
                            % (t, back[0][1]))
        except webapi.Stopped as e:
            meta["errors"].append("stopped: %s" % e)
            self._save_meta(run_dir, meta)
            self._msg(gcmd, "stopped from the dashboard; the data recorded so "
                      "far is analysed")
            return True
        except Exception as e:
            meta["errors"].append("%s: %s" % (type(e).__name__, e))
            logging.exception("MotionCal run failed")
            self._save_meta(run_dir, meta)
            self._msg(gcmd, "stopped: %s. Raw data recorded so far is kept in %s"
                      % (str(e).rstrip(". "), run_dir))
            if isinstance(e, MotionCalError):
                raise self._as_error(gcmd, e)
            raise
        finally:
            # 0.45.0: every put-back is tried, whatever happened to the others
            # (an error in one used to skip the rest, input shaping included)
            steps = [("sensors", sensors.end_clients),
                     ("limits", lambda: self._restore_limits(saved))]
            if shaping_off:
                steps += [("wait", lambda: self._toolhead().wait_moves()),
                          ("input shaping", shaper.enable_shaping)]
            steps.append(("G-code position", self._resync_gcode))
            for what, why in self._each(steps):
                if what in ("limits", "input shaping"):
                    text = ("%s not put back (%s); restart Klipper before "
                            "printing" % ("speed and acceleration limits"
                                          if what == "limits" else
                                          "input shaping", why))
                    meta["errors"].append(text)
                    try:
                        self._msg(gcmd, "WARNING: " + text)
                    except Exception:
                        logging.exception("MotionCal: warning not sent")
        return False

    @staticmethod
    def _each(steps):
        """Run each (name, function) of a clean-up on its own: an error in
        one does not skip the others. Returns [(name, error text)] of those
        that failed (each logged)."""
        failed = []
        for name, fn in steps:
            try:
                fn()
            except Exception as e:
                logging.exception("MotionCal: clean-up step %s failed", name)
                failed.append((name, str(e) or type(e).__name__))
        return failed

    def _resync_gcode(self):
        """0.44.1 (S1 2): a sweep ends with the toolhead's own moves, which
        Klipper's G-code position does not follow; without this the next
        relative move (a jog, G91 in a macro) lands up to ~19 mm off. No
        motion."""
        try:
            gm = self.printer.lookup_object("gcode_move", None)
            if gm is not None and hasattr(gm, "reset_last_position"):
                gm.reset_last_position()
        except Exception:
            logging.exception("MotionCal: the G-code position was not brought "
                              "up to date")

    # -- analysis in a background process ----------------------------------------
    def _background(self, func, *args):
        # 0.44.0 (finding 7): "fork" asked for by name. From Python 3.14 the
        # default on Linux is "forkserver", which cannot start the nested
        # wrapper below and shut Klipper down at every analysis
        ctx = multiprocessing.get_context("fork")
        parent, child = ctx.Pipe()

        def wrapper():
            try:
                try:
                    os.nice(10)
                except OSError:
                    pass
                child.send((False, func(*args)))
            except Exception:
                child.send((True, traceback.format_exc()))
            child.close()
        proc = ctx.Process(target=wrapper)
        proc.daemon = True
        proc.start()
        eventtime = self._now()
        deadline = eventtime + 900.
        while proc.is_alive() and not parent.poll():
            if eventtime > deadline:
                proc.terminate()
                raise MotionCalError("analysis timed out")
            eventtime = self.reactor.pause(eventtime + .1)
        if not parent.poll():
            raise MotionCalError("analysis process ended without a result")
        is_err, res = parent.recv()
        proc.join(1.)
        parent.close()
        if is_err:
            logging.error("MotionCal analysis failed:\n%s", res)
            raise MotionCalError("analysis failed: %s" % res.strip().splitlines()[-1])
        return res

    def _analyze_after_fault(self, gcmd, run_dir, meta):
        """0.44.1 (R4-1): a drag map stopped by a fault (stall, unchecked
        stroke, failed put-back) still gets its results, with the fault in
        them, so the dashboard shows this run and not the one before. Called
        after every restoration and the unhome; no motion. An analysis that
        fails is logged and said, and never hides the fault itself."""
        try:
            if not (meta.get("drag") or {}).get("fault"):
                return
            if self.printer.is_shutdown():
                return
            self._memory_back()
            meta["finished"] = time.time()
            self._save_meta(run_dir, meta)
            self._analyze(gcmd, run_dir)
        except Exception as e:
            logging.exception("MotionCal: analysing the stopped drag map failed")
            try:
                self._msg(gcmd, "the drag map's results could not be worked out (%s); "
                          "re-run with MOTIONCAL_ANALYZE RUN=%s"
                          % (e, os.path.basename(run_dir)))
            except Exception:
                pass

    def _analyze(self, gcmd, run_dir):
        self._msg(gcmd, "analysing (Klipper stays responsive)...")
        try:
            lines = self._background(_analyze_job, run_dir, self.klipper_path,
                                     self.data_dir)
        except MotionCalError as e:
            self._msg(gcmd, "%s. Raw data is kept; re-run with MOTIONCAL_ANALYZE "
                      "RUN=%s" % (e, os.path.basename(run_dir)))
            return
        out = ["Results:"] + ["  " + ln for ln in lines["summary"]]
        out.append("Report: %s" % lines["report"])
        out.append("Share this file (all raw data): %s" % lines["zip"])
        self._msg(gcmd, "\n".join(out))

    # -- driver snapshot -----------------------------------------------------------
    def _driver_snapshot(self):
        snap = {}
        for name, st in sorted(self.info["steppers"].items()):
            drv = st.get("driver")
            if not drv:
                continue
            obj = self.printer.lookup_object(drv["section"], None)
            if obj is None:
                continue
            entry = {"section": drv["section"]}
            try:
                entry["status"] = obj.get_status(self._now())
            except Exception as e:
                entry["status_error"] = str(e)
            fields = getattr(obj, "fields", None)
            mcu_tmc = getattr(obj, "mcu_tmc", None)
            if fields is not None:
                shadow = {}
                for reg, val in list(fields.registers.items()):
                    names = fields.all_fields.get(reg, {})
                    shadow[reg] = {"raw": val, "fields": {
                        f: fields.get_field(f, val, reg) for f in names}}
                entry["registers"] = shadow
                live = {}
                if mcu_tmc is not None:
                    for reg in ("DRV_STATUS", "MSCNT", "CHOPCONF", "IOIN",
                                "PWM_SCALE", "GSTAT"):
                        if reg not in fields.all_fields:
                            continue
                        try:
                            val = mcu_tmc.get_register(reg)
                        except Exception as e:
                            live[reg] = {"error": str(e)}
                            continue
                        live[reg] = {"raw": val, "fields": {
                            f: fields.get_field(f, val, reg)
                            for f in fields.all_fields.get(reg, {})}}
                entry["live"] = live
            if hasattr(obj, "get_phase_offset"):
                try:
                    off, phases = obj.get_phase_offset()
                    entry["phase_offset"], entry["phases"] = off, phases
                except Exception:
                    pass
            snap[name] = entry
        return snap

    # -- accelerometer check -------------------------------------------------------
    def _find_cruise(self, segs):
        """Give each stroke in segs its constant-speed window ("cruise") from
        Klipper's record of past moves. Returns the strokes still without
        one (not yet made, or never at that speed)."""
        if not segs:
            return []
        moves = self._trapq_moves(min(s["t0"] for s in segs) - 1e-3,
                                  max(s["t1"] for s in segs) + 1e-3)
        left = []
        for seg in segs:
            cr = [m for m in moves if m["accel"] == 0.
                  and m["print_time"] >= seg["t0"] - 1e-6
                  and m["print_time"] + m["move_t"] <= seg["t1"] + 1e-6
                  and abs(m["start_v"] - seg["speed"]) < 0.02 * seg["speed"]]
            if cr:
                m = max(cr, key=lambda m: m["move_t"])
                seg["cruise"] = [m["print_time"] + 0.05 * m["move_t"],
                                 m["print_time"] + 0.95 * m["move_t"]]
            else:
                left.append(seg)
        return left

    def _trapq_moves(self, start, end):
        dtq = self.motion_report.dtrapqs.get("toolhead")
        if dtq is None:
            return []
        moves, _keep = dtq.extract_trapq(start, end)
        return [{"print_time": m.print_time, "move_t": m.move_t,
                 "start_v": m.start_v, "accel": m.accel,
                 "x_r": m.x_r, "y_r": m.y_r, "z_r": m.z_r} for m in moves]

    def _test_accel(self, gcmd, run_dir, center):
        th = self._toolhead()
        vmax, amax = self._cfg_limits()
        chips = self._chips(gcmd)
        self._msg(gcmd, "accelerometer check (hold still 1 s, then short X and Y "
                  "moves)")
        th.dwell(.3)
        clients = sensors.start_clients(chips)
        th.dwell(1.0)
        for _, c in clients:
            c.finish_measurements()
        still = {n: self.offload(_samples, c) for n, c in clients}
        accel = min(3000., amax)
        self._set_limits(min(vmax, 150.), accel)
        th.dwell(.2)
        t0 = th.get_last_move_time()
        clients = sensors.start_clients(chips)
        th.dwell(.2)
        for axis in (0, 1):
            for _ in range(3):
                for sgn in (1, -1):
                    p = list(center)
                    p[axis] += sgn * 15.
                    self._move(p, 100.)
                    th.dwell(.15)
            self._move(center, 100.)
            th.dwell(.2)
        for _, c in clients:
            c.finish_measurements()
        t1 = th.get_last_move_time()
        moves = self._trapq_moves(t0, t1)
        for n, c in clients:
            s = still[n]
            m = self.offload(_samples, c)
            if len(s) < 100:
                raise MotionCalError("accelerometer [%s] returned no data" % n)
            self.offload(lambda s=s, m=m, n=n: runs.save_npz(
                os.path.join(run_dir, runs.RAW, "accel_%s.npz" % _safe(n)),
                {"st_t": s[:, 0], "st_xyz": s[:, 1:4].astype(np.float32),
                 "mv_t": m[:, 0] if len(m) else np.zeros(0),
                 "mv_xyz": (m[:, 1:4] if len(m) else np.zeros((0, 3)))
                 .astype(np.float32)},
                {"chip": n, "moves": moves, "accel": accel}))

    # -- axes map ----------------------------------------------------------------------
    def _test_axes(self, gcmd, run_dir, center):
        """One move along X, Y and Z, each with a rest before and after."""
        th = self._toolhead()
        vmax, amax = self._cfg_limits()
        accel = min(gcmd.get_float("AXES_ACCEL", 1500., minval=200.), amax)
        xy_speed = min(gcmd.get_float("AXES_SPEED", 60., minval=10.), vmax)
        if xy_speed * xy_speed / accel > 15.:
            raise MotionCalError("axes map: %g mm/s needs more than its 20 mm "
                                 "move at %g mm/s^2; lower AXES_SPEED or raise "
                                 "AXES_ACCEL" % (xy_speed, accel))
        chips = self._chips(gcmd)
        zmax = self.info["axes"].get("z", {}).get("max") or center[2] + 50.
        dz = 10. if center[2] + 15. < zmax else -10.
        self._msg(gcmd, "axes map: X, Y and Z moves of 20/20/%g mm" % abs(dz))
        saved = self._save_limits()
        try:
            self._set_limits(min(vmax, max(100., xy_speed)), accel)
            th.wait_moves()
            clients = sensors.start_clients(chips)
            th.dwell(.6)
            plan = {}
            for ax, i, dist, speed in (("x", 0, 20., xy_speed),
                                       ("y", 1, 20., xy_speed), ("z", 2, dz, 8.)):
                p = list(th.get_position())
                p[i] += dist
                t0 = th.get_last_move_time()
                th.move([_num(x) for x in p], _num(speed))
                t1 = th.get_last_move_time()
                plan[ax] = (t0, t1, speed, 1 if dist > 0 else -1)
                th.dwell(.6)
                p[i] -= dist
                th.move([_num(x) for x in p], _num(speed))
                th.dwell(.6)
            for _, c in clients:
                c.finish_measurements()
        finally:
            self._restore_limits(saved)
        for n, c in clients:
            s = self.offload(_samples, c)
            if len(s) < 100:
                raise MotionCalError("accelerometer [%s] returned no data" % n)
            self.offload(lambda s=s, n=n: runs.save_npz(
                os.path.join(run_dir, runs.RAW, "axes_%s.npz" % _safe(n)),
                {"t": s[:, 0], "xyz": s[:, 1:4].astype(np.float32)},
                {"chip": n, "moves": plan, "accel": accel}))

    # -- vibrations profile ----------------------------------------------------------
    def _test_vibrations(self, gcmd, run_dir, center):
        """Back and forth at a series of speeds along a set of angles; only the
        constant-speed parts are analysed (their times come from the motion
        queue)."""
        th = self._toolhead()
        vmax, amax = self._cfg_limits()
        kin = self.info.get("kinematics")
        accel = min(gcmd.get_float("VIB_ACCEL", 3000., above=100.), amax)
        top = min(gcmd.get_float("VIB_MAX_SPEED", min(vmax, 300.), above=10.),
                  vmax)
        step = gcmd.get_float("VIB_SPEED_STEP", 10., above=1.)
        n_ang = gcmd.get_int("VIB_ANGLES", 0, minval=0)
        low = gcmd.get_float("VIB_MIN_SPEED", step * 2, minval=1.)
        if low >= top:
            raise gcmd.error("MotionCal: VIB_MIN_SPEED must be below VIB_MAX_SPEED")
        size = gcmd.get_float("VIB_SIZE", 0., minval=0.)
        if size and size < 20.:
            raise gcmd.error("MotionCal: VIB_SIZE must be at least 20 mm")
        speeds = list(np.arange(low, top, step)) + [top]
        speeds = sorted({round(float(v), 1) for v in speeds if v <= top})
        base = [45., 135.] if kinematics.is_corexy(kin) else [0., 90.]
        if n_ang in (4, 8, 16, 24):
            angles = [i * 180. / n_ang * 2 % 180. for i in range(n_ang // 2)]
            angles = sorted(set(angles) | set(base))
        else:
            angles = base
        phase_arms = [None]
        eng = getattr(self.phase, "engine", None)
        if gcmd.get_int("PHASE_COMPARE", 0) and eng is not None and any(
                m.profile for m in eng.motors.values()):
            phase_arms = ["off", "on"]
        lim = self.info["axes"]
        self._msg(gcmd, "vibrations profile: %d speeds %g-%g mm/s, angles %s%s"
                  % (len(speeds), speeds[0], speeds[-1],
                     ", ".join("%g" % a for a in angles),
                     ", phase correction off and on" if phase_arms[0] else ""))
        chips = self._chips(gcmd)
        was_on = [n for n, m in eng.motors.items() if m.attached] if eng else []
        recs = []
        fault, leaving = [None], False
        try:
            for arm in phase_arms:
                if arm is not None:
                    names = [n for n, m in eng.motors.items() if m.profile]
                    eng.set_enabled(names, arm == "on")
                for ang in angles:
                    d = (math.cos(math.radians(ang)), math.sin(math.radians(ang)))
                    half = float("inf")
                    for i, axn in enumerate(("x", "y")):
                        if abs(d[i]) > 1e-9:
                            room = min(center[i] - lim[axn]["min"],
                                       lim[axn]["max"] - center[i]) - MARGIN
                            half = min(half, room / abs(d[i]))
                    if size:
                        half = min(half, size / 2.)
                    self._set_limits(vmax, min(accel, 5000.))
                    self._move(center, self.travel_speed)
                    th.wait_moves()
                    clients = sensors.start_clients(chips)
                    t_start = th.get_last_move_time()
                    th.dwell(.1)
                    segs = []
                    # 0.44.0 (finding 4): Klipper keeps its record of past
                    # moves for 30 s and one angle takes up to ~40 s, so the
                    # record is read while the angle runs, after each speed,
                    # for every stroke made by then (not once at the end)
                    open_segs = []
                    for si, v in enumerate(speeds):
                        self._stop_point()
                        done_n = (phase_arms.index(arm) * len(angles)
                                  + angles.index(ang)) * len(speeds) + si
                        self.web.progress(done_n / float(
                            len(phase_arms) * len(angles) * len(speeds)),
                            "vibrations: angle %g, %g mm/s%s" % (
                                ang, v, " (phase %s)" % arm if arm else ""))
                        ramp = v * v / accel
                        want = max(0.25 * v, 20.) if v < 100. else 0.5 * v
                        cruise = min(want, 2. * half - 2. * ramp)
                        if cruise < max(5., 0.05 * v):
                            segs.append({"speed": v, "skipped": True})
                            continue
                        L = cruise + ramp
                        p0 = [center[0] - d[0] * L / 2., center[1] - d[1] * L / 2.,
                              center[2]]
                        p1 = [center[0] + d[0] * L / 2., center[1] + d[1] * L / 2.,
                              center[2]]
                        self._set_limits(vmax, min(accel, 5000.))
                        self._move(p0, self.travel_speed)
                        th.dwell(.1)
                        self._set_limits(vmax, accel)
                        for target in (p1, p0):
                            t0 = th.get_last_move_time()
                            self._move(target, v)
                            t1 = th.get_last_move_time()
                            segs.append({"speed": v, "t0": t0, "t1": t1})
                            open_segs.append(segs[-1])
                        th.dwell(.05)
                        open_segs = self._find_cruise(open_segs)
                    th.dwell(.1)
                    for _, c in clients:
                        c.finish_measurements()
                    th.wait_moves()
                    open_segs = self._find_cruise(open_segs)
                    lost = sorted({s["speed"] for s in open_segs})
                    if lost:
                        self._msg(gcmd, "vibrations: angle %g: no steady stretch "
                                  "at %s mm/s (the move never reached that "
                                  "speed, or its record was gone); those speeds "
                                  "are left out of this angle"
                                  % (ang, ", ".join("%g" % s for s in lost)))
                    for n, c in clients:
                        # (0.42.0: off the main loop. Read on it, this
                        # held Klipper up for 0.3 to 2.1 s per direction)
                        s = self.offload(_samples, c)
                        recs.append({"chip": n, "angle": ang, "arm": arm,
                                     "t": s[:, 0].copy(),
                                     "xyz": (s[:, 1:4] if len(s) else
                                             np.zeros((0, 3))).astype(np.float32),
                                     "segs": [x for x in segs if "cruise" in x]})
                    self._msg(gcmd, "vibrations: angle %g done%s"
                              % (ang, " (%s)" % arm if arm else ""))
        except BaseException as e:
            from motioncal import webapi
            leaving = True
            if not isinstance(e, webapi.Stopped):
                fault[0] = str(e) or type(e).__name__
            raise
        finally:
            # 0.45.0 (M5): every put-back on its own; the travel back to the
            # centre only when nothing went wrong (a Stop is not a fault: the
            # position is known), as in the 0.44.1 rule for anything that
            # moves
            steps = []
            if eng is not None and phase_arms[0] is not None:
                names = [n for n, m in eng.motors.items() if m.profile]
                steps.append(("phase correction", lambda: (
                    eng.set_enabled([n for n in names if n not in was_on],
                                    False),
                    eng.set_enabled([n for n in names if n in was_on], True))))
            steps.append(("limits", lambda: self._set_limits(
                vmax, min(accel, 5000.))))
            failed = self._each(steps)
            shut = self._is_shutdown()
            if fault[0] is None and not failed and not shut \
                    and not self.position_lost():
                self._move(center, self.travel_speed)
            else:
                why = ("Klipper is shut down" if shut else
                       "the test broke off (%s)" % fault[0] if fault[0] else
                       "%s (%s)" % ({
                           "phase correction": "the phase correction could "
                           "not be put back",
                           "limits": "the limits for the travel could not be "
                           "set"}[failed[0][0]], failed[0][1]) if failed
                       else self.position_lost_text())
                try:
                    self._msg(gcmd, "vibrations: MotionCal made no further "
                              "move: %s. The toolhead was left where it is"
                              % why)
                except Exception:
                    logging.exception("MotionCal: message not sent")
            bad = [f[1] for f in failed if f[0] == "phase correction"]
            if bad and leaving and fault[0] is not None:
                # an error is on its way and is kept: the advice is said
                try:
                    self._msg(gcmd, "WARNING: vibrations: the phase correction "
                              "could not be put back as it was (%s); restart "
                              "Klipper" % bad[0])
                except Exception:
                    logging.exception("MotionCal: warning not sent")
            elif bad:
                # a setting that changes how the motors step: no next test.
                # After a Stop too (R1-4): the run ends as an error with the
                # advice, not as "stopped from the dashboard"
                raise FaultError(
                    "vibrations: the phase correction could not be put back "
                    "as it was (%s), so no further test was run; restart "
                    "Klipper" % bad[0])
        for i, r in enumerate(recs):
            self.offload(
                runs.save_npz, os.path.join(run_dir, runs.RAW, "vib_%02d_%s.npz"
                                            % (i, _safe(r["chip"]))),
                {"t": r["t"], "xyz": r["xyz"]},
                {"chip": r["chip"], "angle": r["angle"], "arm": r["arm"],
                 "segs": r["segs"], "kinematics": kin, "accel": accel})
        # (0.42.2: kept until here on purpose. Written direction by direction
        # the toolhead stood still for seconds each time; a recording is
        # 3 MB by now.)

    # -- shaper / belt sweeps --------------------------------------------------------
    def sweep_defaults(self):
        return {"mode": self.shaper_mode,
                "hz_per_sec": self.hz_per_sec, "accel_per_hz": self.accel_per_hz,
                "sweeping_accel": self.sweeping_accel,
                "sweeping_period": self.sweeping_period or 1.2,
                "move_speed": self.move_speed,
                "belt_repeats": self.belt_repeats,
                "belt_mode": self.belt_mode,
                "fmin": self.fmin, "fmax": self.fmax,
                "point": self._default_point(), "belt_point": self._belt_point(),
                "travel_speed": self.travel_speed,
                "max_velocity": self._cfg_limits()[0],
                "axes": {a: [v.get("min"), v.get("max")] for a, v in
                         ((self.info or {}).get("axes") or {}).items()}}

    def _sweep_params(self, gcmd, belts=False):
        """Pulse or sweep and its numbers: the command's parameters, else the
        configured defaults. Pulse is the vibration alone, on the spot; sweep
        adds Klipper's slow carrier motion (SWEEPING_ACCEL, SWEEPING_PERIOD).
        The belt test has its own default mode (belt_mode)."""
        d = self.sweep_defaults()
        mode = gcmd.get("MODE", self.belt_mode if belts else d["mode"]).lower()
        if mode not in ("pulse", "sweep"):
            raise gcmd.error("MotionCal: MODE must be PULSE or SWEEP")
        p = {"mode": mode,
             "hz_per_sec": gcmd.get_float("HZ_PER_SEC", d["hz_per_sec"],
                                          minval=0.1, maxval=2.),
             "accel_per_hz": gcmd.get_float("ACCEL_PER_HZ", d["accel_per_hz"],
                                            above=0., maxval=300.),
             "move_speed": gcmd.get_float("MOVE_SPEED", d["move_speed"],
                                          above=0., maxval=1000.),
             "sweeping_accel": 0., "sweeping_period": 0.,
             "fmin": gcmd.get_float("FREQ_START", self.fmin, minval=1.,
                                    maxval=299.),
             "fmax": gcmd.get_float("FREQ_END", self.fmax, minval=2.,
                                    maxval=300.)}
        if p["fmax"] < p["fmin"] + 10.:
            raise gcmd.error("MotionCal: FREQ_END must be at least 10 Hz above "
                             "FREQ_START")
        why = _sweep_too_long(p["fmin"], p["fmax"], p["hz_per_sec"])
        if why:
            raise gcmd.error(why)
        if mode == "sweep":
            p["sweeping_accel"] = gcmd.get_float(
                "SWEEPING_ACCEL", d["sweeping_accel"], above=0., maxval=5000.)
            p["sweeping_period"] = gcmd.get_float(
                "SWEEPING_PERIOD", d["sweeping_period"], above=0., maxval=10.)
        return p

    def _room_for_sweep(self, gcmd, segs, center, axis):
        """0.42.1: Sweep travels about 20 mm each way. A default test point
        (the printer's probe point) that is closer than that to the end of
        the axis is moved inward along it, and the console says so. A point
        given with X= or Y= is never moved."""
        i = "xy".index(axis)
        lim = (self.info["axes"] or {}).get(axis) or {}
        lo, hi = lim.get("min"), lim.get("max")
        if gcmd.get(axis.upper(), None) is not None or lo is None or hi is None:
            return center
        reach = motion.profile_summary(segs)["max_excursion_mm"] + 2.5
        want = min(max(center[i], lo + reach), hi - reach)
        if hi - lo < 2. * reach or abs(want - center[i]) < 0.05:
            return center
        self._msg(gcmd, "test point %s %.1f is too close to the end for Sweep, "
                  "which travels %.0f mm each way: testing at %s %.1f"
                  % (axis.upper(), center[i], reach - 2.5, axis.upper(), want))
        out = list(center)
        out[i] = want
        return out

    SWEEP_START_LOOK = 100  # moves queued before the first one's start is read back
    SWEEP_LEAD = 0.25       # s of dwell that fixes the clock before the first move

    def _first_move_time(self, after):
        """Print time at which the first move planned after `after` starts,
        read from the toolhead's own record of planned moves; None when it is
        not there (yet)."""
        try:
            moves = self._trapq_moves(after - 0.001, after + 30.)
        except Exception:
            return None
        starts = [m["print_time"] for m in moves
                  if m["print_time"] >= after - 0.001
                  and (m["accel"] or m["start_v"])]
        return min(starts) if starts else None

    def _test_sweep(self, gcmd, run_dir, center, axis, repeat=1, repeats=1,
                    prefix="shaper", chips=None, meta=None):
        th = self._toolhead()
        vmax, amax = self._cfg_limits()
        sp = self._sweep_params(gcmd, belts=axis in ("a", "b"))
        carrier = sp["sweeping_period"]
        if carrier and not hasattr(th, "limit_next_junction_speed"):
            raise MotionCalError("this Klipper has no junction speed control, "
                                 "which the sweep mode needs; use MODE=PULSE")
        segs = motion.plan_profile(sp["fmin"], sp["fmax"], sp["accel_per_hz"],
                                   sp["hz_per_sec"], sp["sweeping_accel"], carrier)
        if carrier and axis in "xy":
            center = self._room_for_sweep(gcmd, segs, center, axis)
        try:
            summary = motion.check_profile(segs, center, DIRS[axis],
                                           self.info["axes"], vmax)
        except motion.PlanError as e:
            raise MotionCalError(str(e) + (
                " (sweep mode travels; use MODE=PULSE or a point with more "
                "room)" if carrier else ""))
        summary.update(sp)
        summary["carrier"] = bool(carrier)
        if summary["max_accel"] > amax:
            # Like Klipper's own resonance test: the sweep exceeds max_accel
            # only for tiny moves (a fraction of a mm at the top frequency).
            self._msg(gcmd, "note: the sweep reaches %.0f mm/s^2 at %.0f Hz "
                      "(max_accel %.0f)" % (summary["max_accel"],
                                            summary["fmax"], amax))
        chips = chips or self._chips(gcmd, axis)
        label = {"x": "input shaper X", "y": "input shaper Y",
                 "a": "belt B (+X+Y)", "b": "belt A (+X-Y)"}[axis]
        if repeats > 1:
            label += ", run %d of %d" % (repeat, repeats)
        self._msg(gcmd, "%s, %s: %.0f-%.0f Hz at %g Hz/s, %g mm/s^2 per Hz, "
                  "about %.0f s%s"
                  % (label, sp["mode"], sp["fmin"], sp["fmax"], sp["hz_per_sec"],
                     sp["accel_per_hz"], summary["duration_s"],
                     ", travelling +-%.0f mm (%g mm/s^2, %g s)" % (
                         summary["max_excursion_mm"], sp["sweeping_accel"],
                         carrier) if carrier else ""))
        self._sweep_takes(gcmd, run_dir, center, axis, repeat, prefix, sp,
                          segs, summary, chips, label, meta)

    # -- lost samples: record the sweep again, once (0.41.0) -----------------------
    # A recording that lost samples in the middle reads every frequency low
    # (the spectrum code takes the rate as samples / time span), and the
    # frequencies swept during the gap were not measured at all. The analysis
    # takes the gap out of the rate (analysis/checks.fill_gaps); what was not
    # measured only a second recording can give. So: when a sensor's
    # recording lost more than 1 sample in 1000 inside the sweep
    # (sensors.sweep_loss), the sweep is made once more in the same run. A
    # second recording that is complete for every sensor is used for all of
    # them; otherwise each sensor keeps the recording that lost less. Once
    # only: the second recording is never followed by a third. Many buffer
    # overflows counted by the driver are said as a caution and never start
    # a second recording.
    def _sweep_takes(self, gcmd, run_dir, center, axis, repeat, prefix, sp,
                     segs, summary, chips, label, meta=None):
        args = (gcmd, run_dir, center, axis, repeat, sp, segs)
        try:
            first = self._sweep_take(*args, dict(summary), chips, label)
        except MotionCalError as e:
            # One sensor gave nothing and the run stops. What the sensors
            # read before it recorded is stored first, as up to 0.40.3
            # (which stored each sensor's recording as it was read).
            if getattr(e, "take", None):
                try:
                    self._sweep_save(gcmd, run_dir, prefix, axis, repeat,
                                     sp, center, e.take, None, "the test "
                                     "stopped because another sensor gave "
                                     "no samples, so the sweep was not "
                                     "recorded again", meta)
                except Exception:
                    logging.exception("MotionCal: could not store the "
                                      "recording of the sweep")
            raise
        bad = [k for k in first if k["loss"] and k["loss"]["serious"]]
        second, why = None, None
        if bad:
            for k in bad:
                self._msg(gcmd, "[%s] lost samples during this sweep: %s"
                          % (k["chip"], k["loss"]["text"]))
            if self.web.stop_requested:
                why = ("the test was being stopped, so the sweep was not "
                       "recorded again")
            else:
                self._msg(gcmd, "recording this sweep once more (once only): "
                          "about %.0f s" % (summary["duration_s"] + 2.))
                self.settle()
                try:
                    second = self._sweep_take(*args, dict(summary), chips,
                                              label, again=True)
                except FaultError:
                    try:
                        self._sweep_save(gcmd, run_dir, prefix, axis, repeat,
                                         sp, center, first, None, "the test "
                                         "ended after the second recording",
                                         meta)
                    except Exception:
                        logging.exception("MotionCal: could not store the "
                                          "first recording of the sweep")
                    raise
                except MotionCalError as e:
                    # the sensor gave nothing the second time: keep the first
                    # (said once, per sensor, when it is stored)
                    why = ("the second recording failed (%s), so the first "
                           "is kept" % e)
                except BaseException:
                    # anything else stops the run; what was recorded is kept
                    try:
                        self._sweep_save(gcmd, run_dir, prefix, axis, repeat,
                                         sp, center, first, None, "the second "
                                         "recording was cut short", meta)
                    except Exception:
                        logging.exception("MotionCal: could not store the "
                                          "first recording of the sweep")
                    raise
        self._sweep_save(gcmd, run_dir, prefix, axis, repeat, sp, center,
                         first, second, why, meta)

    @staticmethod
    def _sweep_loss(s, client, sp, summary):
        """What this recording lost, from its time stamps and the driver's
        counters (a few ms of numpy; called in the worker thread). A failure
        here must never stop a test: then nothing is said."""
        try:
            w = summary.get("window")
            errors, overflows = sensors.counted(client, *(w or (None, None)))
            return sensors.sweep_loss(
                s[:, 0], window=w, fmin=sp["fmin"],
                hz_per_sec=sp["hz_per_sec"], fmax=sp["fmax"], errors=errors,
                overflows=overflows)
        except Exception:
            logging.exception("MotionCal: lost-sample check failed")
            return None

    def _sweep_save(self, gcmd, run_dir, prefix, axis, repeat, sp, center,
                    first, second, why, meta):
        """Store one recording per sensor: the first; of two, the second for
        every sensor when it is complete for all of them, otherwise for
        each sensor the one that lost less. How it was captured goes into the recording's own info
        (for the analysis) and, when there was a serious loss, into the
        run's meta under "sweep_repeats"."""
        again = {k["chip"]: k for k in second or []}
        # A second recording that is complete for every sensor is used for
        # all of them, so that two sensors are analysed from the same sweep.
        all2 = bool(again) and all(
            k["chip"] in again and not (again[k["chip"]]["loss"] and
                                        again[k["chip"]]["loss"]["serious"])
            for k in first)
        lossy = [k["chip"] for k in first
                 if k["loss"] and k["loss"]["serious"]]
        for k1 in first:
            n, keep, cap = k1["chip"], k1, None
            serious = bool(k1["loss"] and k1["loss"]["serious"])
            k2 = again.get(n) if serious or all2 else None
            if k2 is not None:
                which = 2 if all2 else sensors.better(k1["loss"], k2["loss"])
                keep, other = (k2, k1) if which == 2 else (k1, k2)
                cap = {"repeated": True, "kept": which,
                       "other": other["loss"], "lost": keep["loss"]}
                if not serious:
                    cap["with"] = lossy
                    self._msg(gcmd, "[%s] the second recording is used for "
                              "this sensor too, so that the sensors are "
                              "analysed from the same sweep" % n)
                elif keep["loss"] and keep["loss"]["serious"]:
                    self._msg(gcmd, "[%s] the second recording lost samples "
                              "too: %s. Keeping the %s, which lost less. %s"
                              % (n, k2["loss"]["text"],
                                 "second" if which == 2 else "first",
                                 sensors.CARE[0].upper() + sensors.CARE[1:]))
                else:
                    self._msg(gcmd, "[%s] the second recording is complete; "
                              "it is the one used" % n)
            elif k1["loss"]:
                cap = {"repeated": False, "kept": 1, "lost": k1["loss"]}
                if serious:
                    cap["not_repeated"] = why or ("the second recording "
                                                  "gave nothing")
                    self._msg(gcmd, "[%s] %s. %s" % (
                        n, cap["not_repeated"],
                        sensors.CARE[0].upper() + sensors.CARE[1:]))
            if serious and meta is not None:
                meta.setdefault("sweep_repeats", []).append({
                    "axis": axis, "chip": n, "run": repeat,
                    "repeated": k2 is not None,
                    "kept": cap["kept"], "first": k1["loss"],
                    "second": k2["loss"] if k2 is not None else None,
                    "not_repeated": cap.get("not_repeated")})
            many = sensors.overflow_text(keep["loss"])
            if many:    # a caution only: never a reason to record again
                self._msg(gcmd, "[%s] %s. %s%s" % (
                    n, many, sensors.OVERFLOW_CHECK[0].upper(),
                    sensors.OVERFLOW_CHECK[1:]))
            s, info = keep["s"], {
                "chip": n, "axis": axis, "repeat": repeat,
                "accel_per_hz": sp["accel_per_hz"],
                "hz_per_sec": sp["hz_per_sec"], "fmin": sp["fmin"],
                "fmax": sp["fmax"], "plan": keep["plan"],
                "point": [round(float(c), 1) for c in center]}
            if cap:
                info["capture"] = cap
            self.offload(lambda s=s, n=n, info=info: runs.save_npz(
                os.path.join(run_dir, runs.RAW, "%s_%s_%s%s.npz"
                             % (prefix, axis, _safe(n),
                                "_r%d" % repeat if repeat > 1 else "")),
                {"t": s[:, 0], "xyz": s[:, 1:4].astype(np.float32)}, info))
            # stored: neither recording of this sensor is needed any more
            del s
            for k in (k1, again.get(n)):
                if k is not None:
                    k["s"] = None
        self._memory_back()

    def _sweep_take(self, gcmd, run_dir, center, axis, repeat, sp, segs,
                    summary, chips, label, again=False):
        """One recording of the sweep: [{"chip", "s": n x 4 samples, "plan":
        this recording's summary, "loss": sensors.sweep_loss or None}]."""
        th = self._toolhead()
        vmax, _ = self._cfg_limits()
        d = np.array(DIRS[axis], dtype=float)
        d /= np.linalg.norm(d)
        self._move(center, sp["move_speed"])
        th.dwell(SETTLE)
        # Tens of thousands of tiny moves: with the phase correction's fine
        # step timing they are more step data than some MCU links carry, so
        # the test runs at Klipper's stock step compression.
        eng = getattr(self.phase, "engine", None)
        th.wait_moves()
        paused = eng.pause_fine() if eng is not None else []
        put_back = lambda: None
        leaving = False
        # 0.44.0 (finding 19): the sweep ends at its last move's acceleration
        # (8100 mm/s^2 by default in Pulse mode); the travel to the next point
        # of a bed map must run at the printer's own limits again
        limits = self._save_limits()
        try:
            clients = sensors.start_clients(chips)
            # for the service's live drawing of this sweep
            self.recording = {"id": "%s-%s-%d%s" % (os.path.basename(run_dir),
                                                    axis, repeat,
                                                    "-again" if again else ""),
                              "kind": "sweep", "axis": axis, "label": label,
                              "chips": [n for n, _ in chips],
                              "direction": [float(d[0]), float(d[1]), 0.],
                              "fmin": sp["fmin"], "fmax": sp["fmax"],
                              "hz_per_sec": sp["hz_per_sec"]}
            self._set_limits(max(vmax, summary["max_speed"] + 1.), None)
            lifted, put_back = kinematics.lift_axis_limits(
                th.get_kinematics(), summary["max_accel"])
            if lifted:
                self._msg(gcmd, "per-axis acceleration limits lifted%s for the "
                          "sweep, as Klipper's own resonance test does" % (
                              " (and their scaling switched off)"
                              if "scale_per_axis" in lifted else ""))
            start = list(th.get_position())
            limit = getattr(th, "limit_next_junction_speed", None)
            # A short dwell puts the toolhead's clock a little ahead of real
            # time and commits it, so the first move starts exactly at the
            # time read here. Without it the clock is only fixed when the
            # first moves are planned, a moment later.
            th.dwell(self.SWEEP_LEAD)
            t_begin = th.get_last_move_time()
            t_first = None
            for i, (off, v0, top, accel) in enumerate(motion.profile_moves(segs)):
                pos = list(start)
                pos[0] += d[0] * off
                pos[1] += d[1] * off
                self._set_limits(None, accel)
                if limit is not None:
                    limit(_num(v0))
                th.move([_num(x) for x in pos], _num(max(top, 0.01)))
                if t_first is None and i >= self.SWEEP_START_LOOK and not i % 50:
                    t_first = self._first_move_time(t_begin)
            # The moves take exactly the planned time unless something held
            # their acceleration back; then the sweep ran slower than planned
            # and did not reach its top frequencies.
            t_end = th.get_last_move_time()
            if t_first is None:
                t_first = self._first_move_time(t_begin)
            took = t_end - (t_first if t_first is not None else t_begin)
            summary["start_gap_s"] = (round(t_first - t_begin, 3)
                                      if t_first is not None else None)
            summary["took_s"] = round(took, 3)
            # where the sweep ran, in the samples' own time; the analysis
            # uses only this part of the recording (runs.sweep_window)
            summary["window"] = [round(t_first if t_first is not None
                                       else t_begin, 4), round(t_end, 4)]
            # Was the acceleration held back? Best answer: read the last
            # seconds of what Klipper really planned and compare with what
            # the sweep asked for there (its highest accelerations). Where
            # that record is not available the total time is used instead,
            # with room for a clock that started a little late.
            stop_t = abs(summary.get("end_speed") or 0.) / 1000.
            floor = motion.tail_floor(segs)
            tail = []
            try:
                tail = [m["accel"] for m in self._trapq_moves(
                    t_end - stop_t - motion.TAIL_S, t_end - stop_t - 0.05)]
            except Exception:
                logging.exception("motioncal: could not read back the sweep")
            if len(tail) >= 20 and floor:
                low = motion.held_back(tail, floor)
                summary["check"] = "planned moves"
                summary["tail_floor"] = round(floor, 1)
                summary["tail_low"] = round(low, 1) if low else None
                summary["slow"] = low is not None
            else:
                summary["check"] = "total time"
                # Without that record the clock's start-up gap (up to about
                # 0.1 s) is part of the time, whatever the sweep's length
                summary["slow"] = bool(took > summary["duration_s"] + max(
                    runs.OLD_SLOW_MARGIN, 0.001 * summary["duration_s"]))
            if summary["slow"]:
                self._msg(gcmd, "warning: the printer held the sweep's "
                          "acceleration back (%s), so the top of the frequency "
                          "range was not swept as planned" % (
                              "%.0f mm/s^2 where the sweep asked for %.0f"
                              % (summary["tail_low"], floor)
                              if summary.get("tail_low") else
                              "it took %.2f s, planned %.2f s"
                              % (took, summary["duration_s"])))
            th.dwell(SETTLE)
            th.wait_moves()
        except BaseException:
            leaving = True
            raise
        finally:
            self.recording = None
            # 0.45.0: each put-back on its own; per-axis limits or speed
            # limits that could not be put back end the test (the next
            # travel would run at the sweep's), without hiding an error
            # already on its way
            failed = self._each([
                ("axis limits", put_back),
                ("limits", lambda: self._restore_limits(limits)),
                ("fine step timing", lambda: eng.resume_fine(paused)
                 if eng is not None else None)])
            for what, why in failed:
                text = "%s not put back after the sweep (%s); restart " \
                    "Klipper before printing" % (what, why)
                try:
                    self._msg(gcmd, "WARNING: " + text)
                except Exception:
                    logging.exception("MotionCal: warning not sent")
            if failed and not leaving:
                raise FaultError(
                    "%s could not be put back after the sweep (%s), so "
                    "nothing more was moved; restart Klipper before printing"
                    % failed[0])
        for _, c in clients:
            c.finish_measurements()
        take = []
        for n, c in clients:
            # A sweep is some 400,000 samples per sensor. Turning them into
            # an array and writing them compressed took 5-19 s on a Pi 4,
            # all of it on Klipper's main loop until 0.22.1. The look at the
            # time stamps for lost samples (0.41.0) is done there too.
            s = self.offload(_samples, c)
            if len(s) < 1000:
                e = MotionCalError("no samples from [%s]" % n)
                e.take = take       # what the sensors before it recorded
                raise e
            take.append({"chip": n, "s": s, "plan": summary,
                         "loss": self.offload(self._sweep_loss, s, c, sp,
                                              summary)})
        return take

    # -- motor survey ----------------------------------------------------------------
    def _motor_names(self, gcmd):
        req = gcmd.get("STEPPER", None)
        kin = self._toolhead().get_kinematics()
        names = [s.get_name() for s in kin.get_steppers()]
        if req:
            want = [n.strip() for n in req.split(",")]
            bad = [n for n in want if n not in names]
            if bad:
                raise gcmd.error("MotionCal: unknown stepper %s" % ", ".join(bad))
            return want
        return [n for n in ("stepper_x", "stepper_y") if n in names]

    def _test_motors(self, gcmd, run_dir, center):
        th = self._toolhead()
        kin = th.get_kinematics()
        steppers = {s.get_name(): s for s in kin.get_steppers()}
        try:
            grads = kinematics.gradients_from(list(steppers.values()), center)
        except kinematics.KinematicsError as e:
            raise MotionCalError(str(e))
        vmax, amax = self._cfg_limits()
        accel = min(gcmd.get_float("ACCEL", self.survey_accel, above=100.), amax)
        speeds_req = gcmd.get("SPEEDS", None)
        max_speed = gcmd.get_float("MAX_SPEED", None, above=1.)
        chips = self._chips(gcmd)
        out = {}
        for name in self._motor_names(gcmd):
            try:
                u = kinematics.motor_direction(grads, name)
            except kinematics.KinematicsError as e:
                out[name] = {"error": str(e)}
                self._msg(gcmd, "%s: %s, skipped" % (name, e))
                continue
            out[name] = self._survey_motor(gcmd, run_dir, center, name,
                                           steppers[name], u, accel, vmax,
                                           speeds_req, max_speed, chips)
        return out

    def _survey_motor(self, gcmd, run_dir, center, name, stepper, u, accel, vmax,
                      speeds_req, max_speed, chips, prefix="motor", extra=None):
        th = self._toolhead()
        st_info = self.info["steppers"].get(name, {})
        drv = st_info.get("driver")
        tmc = self.printer.lookup_object(drv["section"], None) if drv else None
        phase_offset, phases = None, None
        if tmc is not None and hasattr(tmc, "get_phase_offset"):
            try:
                phase_offset, phases = tmc.get_phase_offset()
            except Exception:
                pass
        period_steps = phases or 4 * int(st_info.get("microsteps") or 16)
        step_dist = stepper.get_step_dist()
        period_mm = period_steps * step_dist
        un = float(np.hypot(u[0], u[1]))
        motor_accel = accel / un
        # travel available from the centre along the motor's direction
        half = float("inf")
        for i, ax in enumerate(("x", "y")):
            if abs(u[i]) > 1e-9:
                lim = self.info["axes"][ax]
                room = min(center[i] - lim["min"], lim["max"] - center[i]) - MARGIN
                half = min(half, room / abs(u[i]))
        if speeds_req:
            grid = sorted(speeds_req if isinstance(speeds_req, (list, tuple))
                          else number_list(speeds_req, "SPEEDS"))
        else:
            grid = survey.default_speeds(period_mm)
        if max_speed:
            grid = [v for v in grid if v <= max_speed]
        ref = survey.reference_speed(period_mm)
        plan = [(ref, "ref_start")] + [(v, "grid") for v in grid] + [(ref, "ref_end")]
        self._msg(gcmd, "%s survey: electrical period %.3f mm, %d speeds up to %g "
                  "mm/s motor (toolhead %.2fx), accel %.0f"
                  % (name, period_mm, len(grid), grid[-1] if grid else 0, un, accel))
        recs = {n: {"t": [], "xyz": [], "mcu": [], "offsets": []} for n, _ in chips}
        groups = []
        for k, (v, tag) in enumerate(plan):
            self._stop_point()
            self.web.progress(k / float(len(plan)), "%s survey %g mm/s" % (name, v))
            g = {"speed": v, "tag": tag, "signs": [1, -1]}
            ramp = v * v / motor_accel
            cruise_want = max(self.survey_cruise_s * v, 40. * period_mm)
            cruise = min(cruise_want, 2. * half - ramp)
            if v * un > vmax + 1e-6:
                g["skipped"] = "toolhead %.0f mm/s exceeds max_velocity %.0f" % (
                    v * un, vmax)
            elif cruise < max(20. * period_mm, 0.15 * v):
                g["skipped"] = "not enough travel for a clean cruise"
            groups.append(g)
            for n in recs:
                recs[n]["offsets"].append(sum(len(a) for a in recs[n]["t"]))
            if g.get("skipped"):
                self._msg(gcmd, "%s %g mm/s: skipped (%s)" % (name, v, g["skipped"]))
                continue
            L = cruise + ramp
            g["cruise_mm"] = cruise
            p0 = [center[0] - u[0] * L / 2., center[1] - u[1] * L / 2., center[2]]
            p1 = [center[0] + u[0] * L / 2., center[1] + u[1] * L / 2., center[2]]
            self._set_limits(vmax, min(accel, 5000.))
            self._move(p0, self.travel_speed)
            th.dwell(SETTLE)
            clients = sensors.start_clients(chips)
            th.dwell(.1)
            self._set_limits(vmax, accel)
            self._move(p1, v * un)
            th.dwell(SETTLE)
            self._move(p0, v * un)
            th.dwell(SETTLE)
            for _, c in clients:
                c.finish_measurements()
            # every step of these moves must be in Klipper's step history
            # before positions are looked up (moves are done; this is cheap)
            if hasattr(th, "flush_step_generation"):
                th.flush_step_generation()
            for n, c in clients:
                s = self.offload(_samples, c)
                if len(s) < 100:
                    raise MotionCalError("no samples from [%s] at %g mm/s" % (n, v))
                # read on Klipper's loop (its own data), a batch at a time
                mcu = np.empty(len(s), dtype=np.int64)
                times = s[:, 0]
                for i0 in range(0, len(s), 4000):
                    for j in range(i0, min(i0 + 4000, len(s))):
                        mcu[j] = stepper.get_past_mcu_position(times[j])
                    self.settle(0.05)
                recs[n]["t"].append(s[:, 0].copy())
                recs[n]["xyz"].append(s[:, 1:4].astype(np.float32))
                recs[n]["mcu"].append(mcu)
            gcmd.respond_info("MotionCal: %s %g mm/s done (%d/%d)"
                              % (name, v, k + 1, len(plan)))
        self._set_limits(vmax, min(accel, 5000.))
        self._move(center, self.travel_speed)
        th.wait_moves()
        info_base = {"stepper": name, "u": list(u), "step_dist": step_dist,
                     "period_steps": period_steps, "phase_offset": phase_offset,
                     "accel": accel, "groups": groups,
                     "phase_correction_active": self._phase_plugin_active()}
        for n, r in recs.items():
            def save(n=n, r=r):
                cat = (lambda key, empty: np.concatenate(r[key]) if r[key]
                       else empty)
                runs.save_npz(os.path.join(run_dir, runs.RAW, "%s_%s_%s.npz"
                                           % (prefix, name, _safe(n))),
                              {"t": cat("t", np.zeros(0)),
                               "xyz": cat("xyz", np.zeros((0, 3), np.float32)),
                               "mcu": cat("mcu", np.zeros(0, np.int64)),
                               "offsets": np.array(r["offsets"], dtype=np.int64)},
                              dict(info_base, chip=n, **(extra or {})))
            self.offload(save)
        return {"u": list(u), "period_mm": period_mm, "speeds": len(grid),
                "skipped": [g["speed"] for g in groups if g.get("skipped")]}

    # -- phase calibration / verification -------------------------------------------
    def _phase_run(self, gcmd, kind, direct=True):
        if not self._guard(gcmd):
            return
        if self.phase.engine is None:
            raise gcmd.error("MotionCal: phase correction unavailable: %s"
                             % (self.phase.error or "disabled in config"))
        self._check_disk(gcmd)
        self._check_memory(gcmd, ["phase"])
        from motioncal.phase import report as phase_report
        from motioncal.phase import runner as phase_runner
        from motioncal import webapi
        run_dir, meta = self._new_run(["phase_" + kind], gcmd)
        try:
            return self._phase_run_in(gcmd, kind, direct, run_dir, meta)
        finally:
            # (0.44.0, R2 5) whatever happens, the run is no longer in progress
            self._live_runs().discard(meta["run_id"])
            self._recount()

    def _phase_run_in(self, gcmd, kind, direct, run_dir, meta):
        from motioncal.phase import report as phase_report
        from motioncal.phase import runner as phase_runner
        from motioncal import webapi
        meta["warnings"] = [w for w in meta["warnings"]
                            if "[phase_correction]" not in w]
        self.web.begin("phase %s (run %s)" % (kind, meta["run_id"]))
        self._msg(gcmd, "run %s: phase %s" % (meta["run_id"], kind))
        saved = self._save_limits()
        self._watch_start()
        run = phase_runner.PhaseRunner(self, self.phase)
        run.direct = direct
        results = {}
        outcome = "finished"
        limits_lost = None
        try:
            center = self._center(gcmd)
            meta["center"] = center
            self._move(center, self.travel_speed)
            self._toolhead().wait_moves()
            if kind == "calibration":
                results = run.calibrate(gcmd, run_dir, meta, center)
            else:
                results = run.verify(gcmd, run_dir, meta, center)
            meta["done"].append("phase_" + kind)
        except webapi.Stopped as e:
            meta["errors"].append("stopped: %s" % e)
            results = run.partial or results
            outcome = "stopped from the dashboard"
            self._msg(gcmd, "phase %s stopped from the dashboard; profiles "
                      "not yet saved were left as they were" % kind)
        except Exception as e:
            meta["errors"].append("%s: %s" % (type(e).__name__, e))
            outcome = "stopped: %s" % (e,)
            logging.exception("MotionCal phase %s failed", kind)
            results = run.partial or results
            if not isinstance(e, (phase_runner.RunError, MotionCalError)):
                raise
            raise self._as_error(gcmd, e)
        finally:
            # 0.45.0: each on its own (an error in one skipped the others)
            for what, why in self._each([
                    ("sensors", sensors.end_clients),
                    ("status", lambda: self.web.end(outcome, meta["run_id"])),
                    ("limits", lambda: self._restore_limits(saved)),
                    ("G-code position", self._resync_gcode)]):
                if what == "limits":
                    limits_lost = why
                    meta["errors"].append(
                        "speed and acceleration limits not put back (%s); "
                        "restart Klipper before printing" % why)
            meta["finished"] = time.time()
            self._watch_stop(gcmd, meta)
            reports = os.path.join(self.data_dir, "reports")
            rep = os.path.join(reports, "MotionCal-%s.html" % meta["run_id"])

            def write_up():
                # the report and the zip of all raw data: seconds of work
                runs.write_json(os.path.join(run_dir, "meta.json"), meta)
                runs.write_json(os.path.join(run_dir, "phase.json"),
                                {"kind": kind, "results": results})
                html = phase_report.render(meta, kind, results)
                with open(os.path.join(run_dir, "report.html"), "w") as f:
                    f.write(html)
                os.makedirs(reports, exist_ok=True)
                with open(rep, "w") as f:
                    f.write(html)
                return runs.bundle(run_dir, reports)
            try:
                z = self.offload(write_up)
            finally:
                self._live_runs().discard(meta["run_id"])
                self._recount()
            self._memory_back()
            self._msg(gcmd, "Report: %s\nShare this file (all raw data): %s"
                      % (rep, z))
        if limits_lost:
            # 0.45.0: no next part of a sequence at the wrong limits
            raise self._as_error(gcmd, FaultError(
                "the speed and acceleration limits could not be put back "
                "after the phase %s (%s), so nothing more was moved; restart "
                "Klipper before printing" % (kind, limits_lost)))
        return meta["run_id"], results

    def _phase_state(self):
        """Each motor's phase correction state, as recorded with every test."""
        eng = self.phase.engine
        if eng is None:
            return {}
        out = {}
        for n, st in eng.status().items():
            out[n] = ("on" if st["active"] else
                      "held back: %s" % st["muted"] if st["attached"] else "off")
        return out

    def _phase_tables_in_use(self):
        """{motor: True when a phase table is loaded for it}"""
        eng = getattr(self.phase, "engine", None)
        motors = getattr(eng, "motors", None) or {}
        return {n: getattr(m, "profile", None) is not None
                for n, m in motors.items()}

    def _phase_has_previous(self, motor):
        store = getattr(self.phase, "store", None)
        try:
            return store is not None and store.load(motor, prev=True) is not None
        except Exception:
            return False

    def _coolstep_refresh(self):
        """Make discovery's CoolStep warning follow what the drivers of the
        phase-corrected motors hold now (0.40.3). At start-up discovery has
        printer.cfg only: TMC autotune writes its settings after
        klippy:ready. So the drivers are looked at when a run starts and
        when the status is asked for. It reads what Klipper holds (no
        talking to the driver) and never raises."""
        try:
            phase = getattr(self, "phase", None)
            live = phase.coolstep_all() if phase is not None else None
            if live and self.info is not None:
                discovery.apply_coolstep(self.info, live)
        except Exception:
            logging.exception("MotionCal: CoolStep state not read")

    help_MOTIONCAL_PHASE_CALIBRATE = ("Calibrate phase correction "
                                      "[STEPPER=] [CHIP=] [SPEEDS=] "
                                      "[MAX_SPEED=] [HARMONICS=1,2,4] "
                                      "[ACCEL=] CONFIRM=1")

    def cmd_MOTIONCAL_PHASE_CALIBRATE(self, gcmd):
        self._phase_run(gcmd, "calibration")

    help_MOTIONCAL_PHASE_VERIFY = ("Verify phase correction, OFF/ON interleaved "
                                   "[STEPPER=] [CHIP=: default the sensor "
                                   "the table was calibrated with] [SPEEDS=] "
                                   "[REPEATS=3] CONFIRM=1")

    def cmd_MOTIONCAL_PHASE_VERIFY(self, gcmd):
        self._phase_run(gcmd, "verification")

    # -- commands --------------------------------------------------------------------
    help_MOTIONCAL_STATUS = "Report what MotionCal found in printer.cfg"

    def cmd_MOTIONCAL_STATUS(self, gcmd):
        self._need_info(gcmd)
        self._coolstep_refresh()
        i = self.info
        lines = ["MotionCal %s: kinematics %s, max_velocity "
                 "%s, max_accel %s" % (__version__, i["kinematics"],
                                       i["limits"]["max_velocity"],
                                       i["limits"]["max_accel"])]
        for name, st in sorted(i["steppers"].items()):
            d = st["driver"]
            drv = ("%s, %s A, features: %s" % (d["type"], d["run_current"],
                                                ", ".join(d["caps"]["features"]))
                   if d else "no TMC driver")
            lines.append("%s: rotation_distance %s, electrical period %s mm; %s"
                         % (name, st["rotation_distance"],
                            None if st["electrical_period_mm"] is None
                            else round(st["electrical_period_mm"], 3), drv))
        lines.append("Accelerometers: %s" % (", ".join(
            a["name"] for a in i["accelerometers"]) or "none"))
        for c in i["conflicts"]:
            if c["blocks"] == "driver":
                lines.append("Other plugin: [%s] sets this driver at every start; a "
                             "saved driver tune needs it off (the driver tuning Save "
                             "can do that)" % c["section"])
            else:
                lines.append("Other plugin: [%s] (do not run it together with "
                             "MotionCal's phase correction)" % c["section"])
        for m in i["missing"]:
            if m.startswith("motor model"):
                lines.append("Not set (optional in this build): %s" % m)
            else:
                lines.append("Missing: %s" % m)
        for w in i["warnings"]:
            lines.append("Warning: %s" % w)
        if self.changes and self.changes.get("stale"):
            lines.append("Changed since last start: %s"
                         % ", ".join(self.changes.get("changed", [])))
        lines.append("Data folder: %s" % self.data_dir)
        if getattr(self, "install_notice", None):
            lines.append(self.install_notice[1])
        lost = self.position_lost_text()
        if lost:
            # 0.45.0 (M4)
            lines.append("Tests that move are refused: %s" % lost)
        gcmd.respond_info("\n".join(lines))

    help_MOTIONCAL_DRIVER_SNAPSHOT = "Record every TMC driver's settings (no motion)"

    def cmd_MOTIONCAL_DRIVER_SNAPSHOT(self, gcmd):
        if self._guard(gcmd, moves=False):
            self._execute(gcmd, ["drivers"])

    help_MOTIONCAL_ACCEL_CHECK = "Check accelerometer rate, noise and axes_map"

    def cmd_MOTIONCAL_ACCEL_CHECK(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "accel"])

    help_MOTIONCAL_TEST_SHAPER = "Input shaper test on AXIS=X, Y or XY"

    def cmd_MOTIONCAL_TEST_SHAPER(self, gcmd):
        axis = gcmd.get("AXIS", "x").lower().replace(",", "")
        if axis not in ("x", "y", "xy", "yx"):
            raise gcmd.error("AXIS must be X, Y or XY")
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers"] + ["shaper_" + a for a in "xy"
                                               if a in axis])

    # -- experimental tests (0.30.0; see motioncal/exp_tests.py) ----------------
    help_MOTIONCAL_TEST_RINGING = ("Experimental: measure the ringing left after "
                                   "real stops, input shaper off and on "
                                   "[AXIS=X|Y|XY ACCEL= SHAPERS=type:freq,... FINE=1]")

    def cmd_MOTIONCAL_TEST_RINGING(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "ringing"])

    help_MOTIONCAL_TEST_BEDMAP = ("Experimental: input shaper test at 5 or 9 "
                                  "points of the bed [POINTS=5|9 AXIS=XY]")

    def cmd_MOTIONCAL_TEST_BEDMAP(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "bedmap"])

    help_MOTIONCAL_TUNE_DRIVER = ("Experimental: try driver chopper settings and "
                                  "measure the motor's vibration for each "
                                  "[STEPPER= QUICK=1 CANDIDATES=toff:hstrt:hend/...]")

    def cmd_MOTIONCAL_TUNE_DRIVER(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "tune"])

    help_MOTIONCAL_TEST_LIMITS = ("Experimental: raise acceleration until steps "
                                  "are lost, checked by homing again "
                                  "[SPEEDS= MAX_ACCEL= TOLERANCE=]")

    def cmd_MOTIONCAL_TEST_LIMITS(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "limits"])

    help_MOTIONCAL_TUNE_STEALTHCHOP = (
        "Experimental: let a StealthChop driver tune itself and read the result "
        "back [STEPPER= ROUNDS=3 RPM=]")

    def cmd_MOTIONCAL_TUNE_STEALTHCHOP(self, gcmd):
        from motioncal import exp_stealth
        self._need_info(gcmd)
        exp_stealth.precheck(self, gcmd)
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "stealth"])

    help_MOTIONCAL_STEALTH_APPLY = (
        "Set StealthChop starting values (PWM_OFS PWM_GRAD) for STEPPER. QUEUE=1 "
        "keeps them for MOTIONCAL_SAVE_PENDING; SAVE=1 saves now with SAVE_CONFIG")

    def cmd_MOTIONCAL_STEALTH_APPLY(self, gcmd):
        from motioncal import exp_stealth
        exp_stealth.apply(self, gcmd)

    def stealth_info(self):
        """For the dashboard: which motors StealthChop tuning can serve."""
        from motioncal import exp_stealth
        if self.info is None:
            raise ValueError("MotionCal has no printer information yet")
        return exp_stealth.info(self)

    help_MOTIONCAL_EXCITE = ("Shake the toolhead at one frequency for the live "
                             "view [AXIS=X|Y FREQ= ACCEL_PER_HZ= SECONDS= SHAPING=0|1]")

    def cmd_MOTIONCAL_EXCITE(self, gcmd):
        if not self._guard(gcmd):
            return
        if self.web.task is not None:
            raise gcmd.error("MotionCal: refused while %s is running" % self.web.task)
        from motioncal import exp_tests
        try:
            r = exp_tests.excite(self, gcmd)
        except (exp_tests.ExpError, motion.PlanError) as e:
            raise gcmd.error("MotionCal: %s" % e)
        self._msg(gcmd, "shook %s at %g Hz for %g s (input shaping %s)" % (
            r["axis"].upper(), r["freq"], r["seconds"], "on" if r["shaping"] else "off"))

    # -- sensorless homing tuning (0.40.0; see motioncal/exp_homing.py) ---------
    help_MOTIONCAL_TUNE_HOMING = (
        "Find the StallGuard "
        "sensitivity for sensorless homing on AXIS=X|Y by limited homing moves "
        "into the end of travel; the axis must already home "
        "[REPEATS=3 PARK= DIST= START= SPEED= ACCEL= CURRENT= MARGIN= PAUSE=]")

    def cmd_MOTIONCAL_TUNE_HOMING(self, gcmd):
        from motioncal import exp_homing
        exp_homing.command(self, gcmd)

    help_MOTIONCAL_HOMING_APPLY = (
        "Set the sensorless homing sensitivity found by MOTIONCAL_TUNE_HOMING: "
        "AXIS= VALUE=. QUEUE=1 keeps it for MOTIONCAL_SAVE_PENDING; SAVE=1 "
        "saves now with SAVE_CONFIG. TESTED_AT= (the homing speed the value "
        "was measured at) makes it refuse when the axis homes at another "
        "speed now")

    def cmd_MOTIONCAL_HOMING_APPLY(self, gcmd):
        from motioncal import exp_homing
        exp_homing.apply(self, gcmd)

    def homing_info(self):
        """For the dashboard: which axes home sensorless and can be tuned."""
        from motioncal import exp_homing
        return exp_homing.info(self)

    # -- extruder tests (0.40.1; see motioncal/exp_extruder.py) -----------------
    help_MOTIONCAL_TEST_EXTRUDER = (
        "Experimental: turn the extruder motor "
        "alone, cold and WITHOUT FILAMENT, across printing flow rates and measure "
        "how much it shakes the toolhead [FLOW_MIN= FLOW_MAX= STEPS= HOLD= ACCEL= "
        "LINE_WIDTH= LAYER_HEIGHT=] NO_FILAMENT=1 CONFIRM=1")
    help_MOTIONCAL_TUNE_EXTRUDER = (
        "Experimental: compare extruder driver "
        "settings (StealthChop/SpreadCycle, run current, chopper timing, "
        "interpolation) by measured vibration, WITHOUT FILAMENT [FLOWS= STAGES= "
        "QUICK=1 CANDIDATES=toff:hstrt:hend[:tbl]/... HOLD= ACCEL=] NO_FILAMENT=1 "
        "CONFIRM=1")
    help_MOTIONCAL_EXTRUDER_APPLY = (
        "Set extruder driver settings found by MOTIONCAL_TUNE_EXTRUDER: any of "
        "TOFF= HSTRT= HEND= TBL= MODE=spreadcycle|stealthchop CURRENT= "
        "INTERPOLATE=0|1. QUEUE=1 keeps them for MOTIONCAL_SAVE_PENDING; SAVE=1 "
        "saves now with SAVE_CONFIG; AUTOTUNE_OFF=1 also switches TMC autotune off")

    def cmd_MOTIONCAL_TEST_EXTRUDER(self, gcmd):
        from motioncal import exp_extruder
        self._need_info(gcmd)
        if exp_extruder.precheck(self, gcmd) and self._guard(gcmd):
            self._execute(gcmd, ["drivers", "extruder"])

    def cmd_MOTIONCAL_TUNE_EXTRUDER(self, gcmd):
        from motioncal import exp_extruder
        self._need_info(gcmd)
        if exp_extruder.precheck(self, gcmd, tune=True) and self._guard(gcmd):
            self._execute(gcmd, ["drivers", "exttune"])

    def cmd_MOTIONCAL_EXTRUDER_APPLY(self, gcmd):
        from motioncal import exp_extruder
        exp_extruder.apply(self, gcmd)

    def extruder_info(self):
        """For the dashboard: what the two extruder tests can do here."""
        from motioncal import exp_extruder
        if self.info is None:
            raise ValueError("MotionCal has no printer information yet")
        return exp_extruder.info(self)

    # -- shaper comparison tower (0.40.1, motioncal/tower_print.py) -------------
    help_MOTIONCAL_TOWER_PREPARE = (
        "Written into MotionCal's shaper tower print: holds speed and "
        "acceleration down while the start lines run")
    help_MOTIONCAL_TOWER_BEGIN = (
        "Written into MotionCal's shaper tower print: remembers the input "
        "shaper, pressure advance and limits, then sets pressure advance 0, "
        "minimum cruise ratio 0 and ACCEL=")
    help_MOTIONCAL_TOWER_END = (
        "Puts back what MOTIONCAL_TOWER_BEGIN remembered (also done when the "
        "tower print is cancelled or fails)")
    help_MOTIONCAL_TOWER_FINISH = (
        "Written into MotionCal's shaper tower print as its last line: gives "
        "back the limits held down while the end lines ran")
    help_MOTIONCAL_TOWER_USE = (
        "Use the shapers of the tower bands that looked best: X=<band 1-3> "
        "Y=<band 1-3>. Goes onto the waiting list; SAVE=1 saves now")

    def cmd_MOTIONCAL_TOWER_PREPARE(self, gcmd):
        self.tower.prepare(gcmd)

    def cmd_MOTIONCAL_TOWER_BEGIN(self, gcmd):
        self.tower.begin(gcmd)

    def cmd_MOTIONCAL_TOWER_END(self, gcmd):
        self.tower.end(gcmd)

    def cmd_MOTIONCAL_TOWER_FINISH(self, gcmd):
        self.tower.finish(gcmd)

    def cmd_MOTIONCAL_TOWER_USE(self, gcmd):
        from motioncal import tower_print
        tower_print.use(self, gcmd)

    def tower_info(self, start=None, end=None):
        """For the MotionCal service: what the tower setup reads from the config."""
        from motioncal import tower_print
        if self.settings is None:
            raise ValueError("MotionCal has no printer information yet")
        return tower_print.klipper_info(self, start, end)

    def samples_of(self, client):
        return _samples(client)

    def last_recommendation(self, axis):
        """The latest input shaper test's recommendation for an axis:
        MotionCal's recommended row (0.40.2: MZV first, never ZV), or for an
        older result the firmware's own pick. An axis recorded with two
        sensors: the recommendation judged on both of them (0.41.0), which
        is also what the dashboard's dialog starts on."""
        root = os.path.join(self.data_dir, "runs")
        try:
            names = sorted(os.listdir(root), reverse=True)
        except OSError:
            return None
        for n in names[:60]:
            p = os.path.join(root, n, "results.json")
            if not os.path.exists(p):
                continue
            try:
                res = runs.read_json(p)
            except Exception:
                continue
            sh = res.get("shaper") or {}
            both = (sh.get("both") or {}).get(axis) or {}
            if (both.get("recommend") or {}).get("id") \
                    and not both.get("untrusted"):      # 0.42.1
                row = runs.shaper_pick.recommended_row(both)
                if row:
                    return row
            for e in (sh.get("tests") or []):
                if e.get("axis") == axis and e.get("recommended") \
                        and not e.get("untrusted"):
                    return runs.shaper_pick.recommended_row(e)
        return None

    help_MOTIONCAL_TEST_BELTS = ("Compare the two CoreXY belt paths "
                                 "[BELT_REPEATS=1|2|3]")

    def cmd_MOTIONCAL_TEST_BELTS(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "belts"])

    help_MOTIONCAL_MOTOR_SURVEY = "Measure motor vibration across speeds (phase off)"

    def cmd_MOTIONCAL_MOTOR_SURVEY(self, gcmd):
        # a typing slip in SPEEDS= is refused before anything moves
        try:
            number_list(gcmd.get("SPEEDS", None), "SPEEDS", empty_ok=True)
        except MotionCalError as e:
            raise gcmd.error("MotionCal: %s" % e)
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "motors"])

    help_MOTIONCAL_TEST_VIBRATIONS = ("Vibrations profile across speeds and "
                                      "angles [VIB_MAX_SPEED=] [VIB_SPEED_STEP=] "
                                      "[VIB_ANGLES=4|8|16|24] [PHASE_COMPARE=1]")

    def cmd_MOTIONCAL_TEST_VIBRATIONS(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["drivers", "vibrations"])

    help_MOTIONCAL_AXES_MAP = "Find the accelerometer's axes_map (X, Y, Z moves)"

    def cmd_MOTIONCAL_AXES_MAP(self, gcmd):
        if self._guard(gcmd):
            self._execute(gcmd, ["axes"])

    help_MOTIONCAL_COMPARE = ("Report a run against an earlier one "
                              "(BEFORE=<run id> AFTER=<run id>, default: the "
                              "two latest)")

    def cmd_MOTIONCAL_COMPARE(self, gcmd):
        # 0.44.0 (finding 25): refused during a print like every other
        # command, and the report is built off Klipper's main loop
        self._refuse_printing(gcmd)
        root = os.path.join(self.data_dir, "runs")
        ids = sorted(n for n in os.listdir(root)
                     if runs.is_run_id(n) and "\n" not in n and os.path.exists(
                         os.path.join(root, n, "results.json"))) \
            if os.path.isdir(root) else []
        after = gcmd.get("AFTER", ids[-1] if ids else None)
        before = gcmd.get("BEFORE", None)
        if before is None:
            older = [n for n in ids if n < (after or "")]
            before = older[-1] if older else None
        if not after or not before:
            raise gcmd.error("MotionCal: need two analysed runs (BEFORE= AFTER=)")
        if not (runs.is_run_id(before) and runs.is_run_id(after)):
            raise gcmd.error("MotionCal: BEFORE and AFTER must be run ids such "
                             "as 20261219-181704")
        for r in (before, after):
            if not os.path.exists(os.path.join(root, r, "results.json")):
                raise gcmd.error("MotionCal: run %s has no results" % r)
        try:
            rep = self.offload(runs.compare_runs, os.path.join(root, before),
                               os.path.join(root, after),
                               os.path.join(self.data_dir, "reports"))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logging.exception("MotionCal: comparison failed")
            raise gcmd.error("MotionCal: the comparison of %s and %s failed: %s "
                             "(a result file may be damaged; details in "
                             "klippy.log)" % (before, after, e))
        self._msg(gcmd, "comparison %s -> %s: %s" % (before, after, rep))

    help_MOTIONCAL_COLLECT = ("Run every measurement in one run: drivers, "
                              "accelerometer, axes map, shaper X/Y, belts, "
                              "vibrations, motor survey. PHASE=1 also "
                              "recalibrates and verifies phase correction "
                              "first [HARMONICS=] [REPEATS=]")

    def cmd_MOTIONCAL_COLLECT(self, gcmd):
        skip = [s.strip().lower() for s in gcmd.get("SKIP", "").split(",") if s.strip()]
        bad = [s for s in skip if s not in TESTS]
        if bad:
            raise gcmd.error("SKIP accepts: %s" % ", ".join(TESTS))
        if not self._guard(gcmd):
            return
        tests = [t for t in TESTS if t not in skip]
        if not gcmd.get_int("PHASE", 0):
            self._execute(gcmd, tests)
            return
        self._everything(gcmd, tests)

    VERIFY_MIN_REDUCTION = 0.20      # motor harmonics must drop at least 20 %

    def _everything(self, gcmd, tests):
        """COLLECT PHASE=1: accelerometer and axes first, then phase
        calibration and verification, then the remaining measurements with
        the new correction on."""
        if self.phase.engine is None:
            raise gcmd.error("MotionCal: phase correction unavailable: %s"
                             % (self.phase.error or "disabled in config"))
        self._check_disk(gcmd)
        self._check_memory(gcmd, list(tests) + ["phase"])
        first = [t for t in ("drivers", "accel", "axes") if t in tests]
        rest = ["drivers"] + [t for t in tests if t not in first]
        parts = (["accelerometer and axes"] if first else []) + [
            "phase calibration", "phase verification", "measurements"]
        self.web.begin_sequence("Everything, with phase recalibration", parts)
        warnings, seq, result, last = [], {}, "finished", None

        cal_out = {}        # motor -> outcomes.INSTALLED / KEPT / NONE

        def stopped_at(part):
            # what was finished before the stop, and which tables are in use
            done = [n for n, k in (("accelerometer and axes", "checks"),
                                   ("phase calibration", "phase_calibration"),
                                   ("phase verification", "phase_verification"))
                    if k in seq and n != part]
            text = "stopped from the dashboard during %s" % part
            text += "; completed before that: %s" % (", ".join(done) or "nothing")
            if "phase_calibration" in seq and part != "phase calibration":
                text += "; " + outcomes.tables_sentence(
                    cal_out, "phase_verification" in seq
                    and part != "phase verification")
            if part == "phase calibration":
                text += ("; a motor whose calibration finished before the stop "
                         "has its new table in use (see the Phase correction tab)")
            if warnings:
                text += "; warnings: " + "; ".join(warnings)
            return text
        try:
            if first:
                cut = self._execute(gcmd, first)
                seq["checks"] = self.web.seq["runs"][-1]
                if cut or self.web.stop_requested:
                    result = stopped_at("accelerometer and axes")
                    return
            if self.web.stop_requested:
                result = "stopped from the dashboard"
                return
            before = self._phase_tables_in_use()
            try:
                rid, cal = self._phase_run(gcmd, "calibration", direct=False)
                seq["phase_calibration"] = rid
                # what the calibration did to each motor's table: everything
                # said from here on follows from this, not from "it ran"
                cal_out.update(outcomes.calibration(cal, before))
                for w in outcomes.calibration_notes(cal_out):
                    warnings.append(w)
                    self._msg(gcmd, "warning: " + w)
            except Exception as e:
                if not isinstance(e, self.printer.command_error) or \
                        getattr(e, "motioncal_fault", False):
                    raise       # 0.45.0: a fault ends the sequence
                w = ("phase calibration failed (%s); the measurements use the "
                     "correction tables that were already stored" % (e,))
                warnings.append(w)
                self._msg(gcmd, "warning: " + w)
                rid = None
            if self.web.stop_requested:
                result = stopped_at("phase calibration")
                return
            if rid is not None:
                try:
                    vid, ver = self._phase_run(gcmd, "verification",
                                               direct=False)
                    seq["phase_verification"] = vid
                    for motor, r in (ver or {}).items():
                        tot = ((r or {}).get("harm") or {}).get("total")
                        w = outcomes.verification_warning(
                            motor, tot, cal_out.get(motor),
                            self._phase_has_previous(motor),
                            self.VERIFY_MIN_REDUCTION)
                        if w:
                            warnings.append(w)
                            self._msg(gcmd, "WARNING: " + w)
                except Exception as e:
                    if not isinstance(e, self.printer.command_error) or \
                            getattr(e, "motioncal_fault", False):
                        raise
                    w = "phase verification failed: %s" % (e,)
                    warnings.append(w)
                    self._msg(gcmd, "warning: " + w)
            if self.web.stop_requested:
                result = stopped_at("phase verification")
                return
            cut = self._execute(gcmd, rest, {"warnings": warnings, "sequence": seq})
            last = self.web.seq["runs"][-1]
            if cut:
                # the inner run has said so in the log; the sequence must not
                # then report "finished"
                result = stopped_at("the measurements") + (
                    "; what was recorded is kept and analysed")
            elif warnings:
                result = "finished with warnings: " + "; ".join(warnings)
        except Exception as e:
            result = "stopped: %s" % (e,)
            raise
        finally:
            if last is None and self.web.seq and self.web.seq["runs"]:
                last = self.web.seq["runs"][-1]
            self.web.end_sequence(result, last)

    help_MOTIONCAL_ANALYZE = "Re-run the analysis of a run (RUN=<id>, default latest)"

    def cmd_MOTIONCAL_ANALYZE(self, gcmd):
        # 0.44.0 (finding 25): the analysis holds the G-code lock for up to
        # 15 minutes, so it is refused during a print
        self._refuse_printing(gcmd)
        root = os.path.join(self.data_dir, "runs")
        run = gcmd.get("RUN", None)
        if run and not (runs.is_run_id(run) and "\n" not in run):
            raise gcmd.error("MotionCal: RUN must be a run id such as "
                             "20261219-181704")
        if not run:
            # the newest run folder; other names (a stray file) are ignored
            ids = sorted(n for n in os.listdir(root) if runs.is_run_id(n)
                         and "\n" not in n and os.path.exists(
                             os.path.join(root, n, "meta.json"))) \
                if os.path.isdir(root) else []
            if not ids:
                raise gcmd.error("MotionCal: no runs yet")
            run = ids[-1]
        run_dir = os.path.join(root, run)
        if not os.path.exists(os.path.join(run_dir, "meta.json")):
            raise gcmd.error("MotionCal: run %s not found" % run)
        self._live_runs().add(run)
        try:
            self._analyze(gcmd, run_dir)
        finally:
            self._live_runs().discard(run)
            self._recount()

    help_MOTIONCAL_DELETE_RUN = ("Delete a run's folder, report and zip for "
                                 "good: RUN=<run id> CONFIRM=1")

    def cmd_MOTIONCAL_DELETE_RUN(self, gcmd):
        rid = gcmd.get("RUN", None)
        if not rid:
            raise gcmd.error("MotionCal: name the run: MOTIONCAL_DELETE_RUN "
                             "RUN=<run id> CONFIRM=1")
        if not gcmd.get_int("CONFIRM", 0):
            self._msg(gcmd, "this deletes run %s (its folder, report and zip) "
                      "for good. Repeat with CONFIRM=1 to delete it." % rid)
            return
        try:
            out = self.web.delete_run(rid)
        except ValueError as e:
            raise gcmd.error(str(e))
        self._msg(gcmd, "run %s deleted (%.1f MB freed)"
                  % (out["deleted"], out["freed_mb"]))


def _analyze_job(run_dir, klipper_path, data_dir):
    res = runs.analyze_run(run_dir, klipper_path)
    reports = os.path.join(data_dir, "reports")
    os.makedirs(reports, exist_ok=True)
    rid = os.path.basename(run_dir.rstrip("/"))
    rep = os.path.join(reports, "MotionCal-%s.html" % rid)
    with open(os.path.join(run_dir, "report.html")) as f, open(rep, "w") as g:
        g.write(f.read())
    z = runs.bundle(run_dir, reports)
    return {"summary": res["summary"], "report": rep, "zip": z}


def _num(x):
    """Plain Python float (or None) for anything handed to Klipper: numpy
    scalars in the toolhead's state break its JSON status to Moonraker and
    shut the printer down."""
    return None if x is None else float(x)


samples_array = sensors.samples_array


def _samples(client):
    return sensors.take_samples(client)


def _safe(name):
    return name.replace(" ", "_")


MAX_SWEEP_S = 900.      # s; Klipper's sensor client keeps at most 1000 s


def _sweep_too_long(fmin, fmax, hz_per_sec):
    """The refusal when a sweep would take longer than a recording can hold
    (0.44.0: HZ_PER_SEC 0.1 made 5-135 Hz take 1300 s), else None."""
    try:
        secs = (float(fmax) - float(fmin)) / float(hz_per_sec)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if secs <= MAX_SWEEP_S:
        return None
    return ("MotionCal: this sweep would take %.0f s (%g to %g Hz at HZ_PER_SEC "
            "%g), and a recording can hold at most %.0f s. Raise HZ_PER_SEC to at "
            "least %.2f or narrow the frequency range"
            % (secs, float(fmin), float(fmax), float(hz_per_sec), MAX_SWEEP_S,
               math.ceil((float(fmax) - float(fmin)) / MAX_SWEEP_S * 100.) / 100.))


def _custom_shaper(st):
    """shaper_now's entry for a shaper status without a frequency: Kalico
    bleeding edge's "custom" (shaper_a/shaper_t) and "smoother"
    (shaper_coeffs/shaper_smooth_time). None when it holds nothing."""
    typ = str(st.get("shaper_type") or "")
    if st.get("shaper_a") and st.get("shaper_t"):
        custom = {"SHAPER_A": str(st["shaper_a"]), "SHAPER_T": str(st["shaper_t"])}
    elif st.get("shaper_coeffs"):
        custom = {"COEFFS": str(st["shaper_coeffs"]),
                  "SMOOTH_TIME": "%g" % float(st.get("shaper_smooth_time") or 0.)}
    else:
        return None
    return {"type": typ, "freq": None, "damping": None, "custom": custom}


def number_list(text, option, above=0., empty_ok=False,
                example="30,60,100"):
    """A list of numbers typed as OPTION=a,b,c (0.44.0, finding 2): numbers
    only, each finite and above `above`, separated by commas. Raises
    MotionCalError with a plain sentence. None or "" gives None when
    empty_ok."""
    raw = "" if text is None else str(text).strip()
    if not raw:
        if empty_ok:
            return None
        raise MotionCalError("%s is empty; give numbers separated by commas, "
                             "such as %s=%s" % (option, option, example))
    out = []
    for part in raw.split(","):
        s = part.strip()
        if not s:
            raise MotionCalError(
                "%s=%s has an empty entry (two commas, or a comma at the start "
                "or end); give numbers separated by commas, such as %s=%s"
                % (option, raw, option, example))
        try:
            v = float(s)
        except ValueError:
            raise MotionCalError("%s=%s: \"%s\" is not a number; give numbers "
                                 "separated by commas, such as %s=%s"
                                 % (option, raw, s, option, example))
        if not math.isfinite(v):
            raise MotionCalError("%s=%s: \"%s\" is not a usable number"
                                 % (option, raw, s))
        if above is not None and v <= above:
            raise MotionCalError("%s=%s: every value must be above %g"
                                 % (option, raw, above))
        out.append(v)
    return out


LEGACY_DATA_DIR = "~/printer_data/config/MotionCal"


SERVICE_LINE = ("The MotionCal service as installed serves %s only, so for this "
                "printer the dashboard works without it: the live view and the live "
                "drawing of a running test need it (install.sh sets the service up "
                "for that standard folder).")


def _choose_data_dir(printer, legacy=LEGACY_DATA_DIR, config=None):
    """(data folder, note or None) when [motioncal] sets no data_dir
    (0.44.0, finding 42 with the lead's decisions after R2 3 and R5 5).
    Normally the printer's own folder beside its printer.cfg. The folder used
    before 0.44.0 (~/printer_data/config/MotionCal) is kept for this printer
    only when its own folder does not exist yet and the old folder really
    holds this printer's data: more than the files the service and the
    installer put there, and a fingerprint.json of this printer's mechanics
    (or none). Nothing is moved. The note says where the data is and what
    the service covers."""
    from motioncal import migrate
    own = os.path.expanduser(_default_data_dir(printer))
    old = os.path.expanduser(legacy)
    try:
        same = os.path.realpath(own) == os.path.realpath(old)
    except OSError:
        same = False
    if same:
        return own, None
    service = SERVICE_LINE % old
    try:
        if (not os.path.exists(own)
                and not os.path.isdir(os.path.join(os.path.dirname(own),
                                                   "MotionLab"))
                and os.path.isdir(old)
                and any(n not in migrate.SERVICE_ONLY for n in os.listdir(old))
                and _same_printer(old, config)):
            return old, (
                "this printer keeps using the MotionCal data folder %s, where its "
                "earlier runs are. To give it a folder of its own, copy that folder "
                "to %s and add data_dir: %s to [motioncal] in printer.cfg. The "
                "MotionCal service as installed serves %s only, so with a folder of "
                "its own this printer's dashboard works without the service: the "
                "live view and the live drawing of a running test need it "
                "(install.sh sets the service up for that standard folder)."
                % (old, own, own, old))
    except OSError:
        pass
    return own, ("MotionCal keeps this printer's data in %s. %s" % (own, service))


def _same_printer(folder, config):
    """True when folder's fingerprint.json has this printer's mechanics, or
    the folder has no fingerprint; False when they differ or this printer's
    cannot be worked out."""
    path = os.path.join(folder, "fingerprint.json")
    if not os.path.exists(path):
        return True
    try:
        with open(path) as f:
            old = json.load(f)
        fc = config.fileconfig
        settings = {s: {o: fc.get(s, o) for o in fc.options(s)}
                    for s in fc.sections()}
        mine = discovery.fingerprint(discovery.discover(settings))["detail"]
        a, b = old["detail"]["mechanics"], mine["mechanics"]
        # the printer's shape, not its tuning: kinematics, axis travel and
        # which steppers it has (limits may have been changed since)
        return (a.get("kinematics") == b.get("kinematics")
                and a.get("axes") == b.get("axes")
                and sorted(a.get("steppers") or {}) == sorted(b.get("steppers") or {}))
    except Exception:
        logging.info("MotionCal: %s not compared with this printer", path,
                     exc_info=True)
        return False


def _default_data_dir(printer):
    """<folder of the running printer.cfg>/MotionCal (0.44.0, finding 42: each
    printer on one computer keeps its own data). On a standard install that is
    ~/printer_data/config/MotionCal, the same as before."""
    try:
        cfg = printer.get_start_args().get("config_file")
        if cfg:
            return os.path.join(os.path.dirname(os.path.abspath(
                os.path.expanduser(cfg))), "MotionCal")
    except Exception:
        logging.exception("MotionCal: config folder not found")
    return "~/printer_data/config/MotionCal"


def load_config(config):
    return MotionCal(config)
