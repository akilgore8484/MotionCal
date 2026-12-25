# MotionCal phase correction: Klipper commands and startup
#
#   MOTIONCAL_PHASE                        status of every motor
#   MOTIONCAL_PHASE ACTION=ON|OFF [STEPPER=]  switch the correction
#   MOTIONCAL_PHASE ACTION=RESTORE STEPPER=   go back to the previous profile
#   MOTIONCAL_PHASE ACTION=REBUILD [STEPPER=] build the table again from its
#                                             calibration's stored readings
#   MOTIONCAL_PHASE ACTION=CLEAR STEPPER=     unload the profile and move its
#                                             file aside (.cleared.json)
#   Off and Clear are remembered per motor (a marker phase/off-<stepper>)
#   and last across restarts until ON or a new calibration (0.44.0).
#   MOTIONCAL_PHASE ACTION=SET STEPPER= H= MAG=<rad> [PHA=<rad>]
#                   [DIR=POS|NEG|BOTH]     constant correction, for testing
#   MOTIONCAL_PHASE ACTION=REF STEPPER= MSCNT=0..1023
#                                         fixed angle reference (batch tests
#                                         or a driver without MSCNT readback)
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import os

from . import coolstep
from . import engine as eng
from . import native as nat
from . import tables


# Homing, levelling and bed mesh make the fastest travel moves there are and
# print nothing. With fine step timing they are the heaviest traffic an MCU
# link sees (0.23 s of backlog against the 0.25 s limit on a 250000 baud
# UART), and a link guard trip there would leave the print that follows on
# stock step compression.
STOCK_TIMING_COMMANDS = ("G28", "Z_TILT_ADJUST", "QUAD_GANTRY_LEVEL",
                         "BED_MESH_CALIBRATE")


def _setup_meta(motor):
    """The part of a table's meta that says what CoolStep was doing when
    the table was made ({} for a driver without semin). A record that
    cannot be built is logged and left out: the table is then judged as one
    of 0.40.2 (semin by its number), and the command goes on."""
    try:
        rec = motor.coolstep()
    except Exception:
        logging.exception("motioncal: CoolStep record of %s not built; the "
                          "table is stored without it",
                          getattr(motor, "name", "?"))
        rec = None
    return {"coolstep": rec} if rec is not None else {}


class PhaseControl:
    def __init__(self, config, data_dir):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.enabled = config.getboolean("phase_correction", True)
        self.autostart_wanted = config.getboolean("phase_autostart", True)
        self.names = config.getlist("phase_steppers", None)
        self.compression_error = config.getfloat(
            "phase_compression_error", 0.000003, minval=0.0000005,
            maxval=eng.STOCK_MAX_ERROR)
        self.link_guard = config.getboolean("phase_link_guard", True)
        # Commands that only travel (nothing is printed): they run on
        # Klipper's stock step timing. An empty value switches this off.
        self.stock_commands = [c.strip().upper() for c in config.getlist(
            "phase_stock_timing_commands", STOCK_TIMING_COMMANDS) if c.strip()]
        self.wrapped = []
        self.data_dir = data_dir
        self.store = tables.ProfileStore(os.path.join(data_dir, "phase"))
        self.cache_dir = os.path.join(data_dir, "build")
        self.engine = None
        self.error = None
        self.autostart_error = None    # why the tables are not on, if so
        self.overrides = {}
        if not self.enabled:
            return
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.gcode.register_command("MOTIONCAL_PHASE", self.cmd_PHASE,
                                    desc=self.help_PHASE)

    # -- startup -----------------------------------------------------------
    def _lookup_tmc(self, name, with_section=False):
        """The motor's TMC driver object; with_section: (object, its config
        section such as "tmc5160 stepper_x")."""
        for obj_name, obj in self.printer.lookup_objects():
            parts = obj_name.split()
            if len(parts) == 2 and parts[0].startswith("tmc") \
                    and parts[1] == name:
                return (obj, obj_name) if with_section else obj
        return (None, None) if with_section else None

    CONFLICTS = ("phase_correction",)

    def _connect(self):
        clash = [n for n in self.CONFLICTS
                 if self.printer.lookup_object(n, None) is not None]
        if clash:
            # two step-timing wrappers on one syncemitter would fight
            self.error = ("[%s] is configured; remove it to use MotionCal's "
                          "phase correction" % "], [".join(clash))
            logging.warning("motioncal: phase correction off: %s", self.error)
            return
        try:
            native = nat.Native(self.cache_dir)
            self.engine = eng.PhaseEngine(
                self.printer, native, compression_error=self.compression_error,
                link_guard=self.link_guard)
            kin = self.printer.lookup_object("toolhead").get_kinematics()
            steppers = {s.get_name(): s for s in kin.get_steppers()}
            names = self.names or [n for n in steppers
                                   if n.startswith(("stepper_x", "stepper_y"))]
            for n in names:
                if n not in steppers:
                    raise eng.PhaseError("unknown stepper %s" % n)
                tmc, section = self._lookup_tmc(n, with_section=True)
                m = self.engine.add_motor(n, steppers[n], tmc, section)
                m.reference = self._with_override(m, m.reference)
                # one motor's stored table must not decide the other's
                try:
                    prof = self.store.load_active(n)
                    if prof is not None:
                        m.load(prof)
                except Exception as e:
                    logging.exception("motioncal: %s phase table not loaded", n)
                    self.store.notes[n] = ("%s: the stored phase table could "
                                           "not be loaded (%s)" % (n, e))
                if self.store.notes.get(n):
                    logging.warning("motioncal: %s", self.store.notes[n])
                # 0.44.0: Off and Clear are remembered across restarts
                try:
                    m.kept_off = self.store.is_off(n)
                except Exception:
                    logging.exception("motioncal: %s kept-off marker not "
                                      "read", n)
                    m.kept_off = False
                if m.kept_off:
                    logging.info("motioncal: %s phase correction kept off "
                                 "(switched off by the user)", n)
            self.engine.connect()
            self._wrap_commands()
        except Exception as e:
            logging.exception("motioncal: phase correction unavailable")
            self.error = str(e)
            self.engine = None

    # -- stock step timing for travel-only commands -------------------------
    def _wrap_commands(self):
        for name in self.stock_commands:
            if name in self.wrapped:
                continue
            prev = self.gcode.register_command(name, None)
            if prev is None:              # not configured on this printer
                continue
            desc = getattr(self.gcode, "gcode_help", {}).get(name)
            self.gcode.register_command(
                name, self._stock_timing(name, prev), desc=desc)
            self.wrapped.append(name)
        if self.wrapped:
            logging.info("motioncal: stock step timing during %s",
                         ", ".join(self.wrapped))

    def _stock_timing(self, name, handler):
        def run(gcmd):
            if name == "G28":
                # a start-up switch-on that failed gets one more go at the
                # first homing, before the printer is used
                try:
                    self.autostart(retry=True)
                except Exception:
                    logging.exception("motioncal: phase switch-on at homing")
            paused = self._pause_fine()
            try:
                handler(gcmd)
            finally:
                self._resume_fine(paused)
        return run

    def _settle(self):
        # the tolerance changes for steps not yet generated: let queued
        # moves finish first (as the resonance tests do)
        try:
            self.printer.lookup_object("toolhead").wait_moves()
        except Exception:
            pass                          # shutdown, or not ready yet

    def _pause_fine(self):
        engine = self.engine
        if engine is None or not any(
                m.attached and not m.coarsened
                and not getattr(m, "fine_paused", False)
                for m in engine.motors.values()):
            return []
        self._settle()
        return engine.pause_fine()

    def _resume_fine(self, paused):
        if not paused or self.engine is None:
            return
        self._settle()
        try:
            self.engine.resume_fine(paused)
        except Exception:
            logging.exception("motioncal: could not go back to fine step "
                              "timing")

    # -- CoolStep (0.40.3) ---------------------------------------------------
    def coolstep(self, name):
        """CoolStep on one motor as its driver holds it now, for the
        calibration's warning, the run record and discovery's warning:
        coolstep.describe (state, why, the motor speeds between which it
        acts, who set it). None for a motor without phase correction or a
        driver without semin. Reads what Klipper holds; no talking to the
        driver."""
        engine = self.engine
        motor = engine.motors.get(name) if engine is not None else None
        if motor is None:
            return None
        rec = motor.coolstep()
        if rec is None:
            return None
        step_dist = microsteps = clock = None
        try:
            step_dist = motor.stepper.get_step_dist()
            microsteps = 256 >> int(motor.tmc.fields.get_field("mres"))
        except Exception:
            pass
        try:
            # the clock Klipper itself converts speeds to thresholds with
            clock = float(motor.tmc.mcu_tmc.get_tmc_frequency())
        except Exception:
            clock = None            # drivercalc's figure for the driver type
        autotune = False
        try:
            autotune = self.printer.lookup_object(
                "autotune_tmc " + name, None) is not None
        except Exception:
            pass
        return coolstep.describe(name, rec, step_dist, microsteps, clock,
                                 autotune, motor.driver_section)

    def coolstep_all(self):
        """{motor: coolstep(motor)} for every motor with phase correction;
        a motor that cannot be read is left out."""
        out = {}
        for name in list(getattr(self.engine, "motors", None) or {}):
            try:
                d = self.coolstep(name)
            except Exception:
                logging.exception("motioncal: CoolStep state of %s not read",
                                  name)
                continue
            if d is not None:
                out[name] = d
        return out

    def _with_override(self, motor, base):
        def reference():
            o = self.overrides.get(motor.name)
            if o is None:
                return base()
            period = motor.period()
            if not period:
                return None
            return (motor.stepper.mcu_to_commanded_position(0), period,
                    o / 1024.)
        return reference

    def _ready(self):
        """klippy:ready: switch the stored tables on.

        Not here, though: switching on waits for the toolhead to be at rest,
        and Klipper and Kalico forbid any waiting inside the handlers of this
        event ("reactor pause disabled"). The wait is only skipped when
        nothing has started the toolhead's clock yet, which is not ours to
        rely on: on 2026-12-19 it failed on a Kalico printer at both restarts after a
        calibration, and the printer then ran without its tables with only a
        line in klippy.log to say so. When the switch-on is refused here it is
        handed to the reactor, which runs it straight after the handlers,
        where waiting is allowed."""
        if self.engine is None or not self.autostart_wanted:
            return
        names = [n for n, m in self.engine.motors.items()
                 if m.profile and not getattr(m, "kept_off", False)]
        if not names:
            return
        # When nothing needs waiting for it can be done at once (always so in
        # Klipper's batch mode, which runs its whole input before the reactor
        # gets to anything handed to it). The wait is the first thing the
        # switch-on does, so a refusal leaves nothing half done.
        try:
            self.engine.set_enabled(names, True)
            return
        except Exception as e:
            logging.info("motioncal: phase tables are switched on right "
                         "after start-up (not possible during it: %s)", e)
        self.printer.get_reactor().register_callback(
            lambda eventtime: self.autostart())

    def _rebuild(self, gcmd):
        """ACTION=REBUILD: after an update that changed how tables are built,
        apply the new rules to the readings of the last calibration instead
        of calibrating again. The table in use becomes the previous one."""
        import json
        from . import calibrate
        for name in self._motors(gcmd, False):
            old = self.engine.motors[name].profile
            rid = calibrate.calibration_run_of(old) if old else None
            if rid is None:
                gcmd.respond_info("MotionCal: %s has no table from a "
                                  "calibration; nothing to rebuild" % name)
                continue
            path = os.path.join(self.data_dir, "runs", rid, "phase.json")
            try:
                with open(path) as f:
                    result = json.load(f)["results"][name]
                new = calibrate.rebuild(old, result)
            except (OSError, ValueError, KeyError, TypeError) as e:
                gcmd.respond_info(
                    "MotionCal: %s: the readings of calibration %s cannot be "
                    "read (%s: %s); its table is unchanged. A new calibration "
                    "builds one by the current rules"
                    % (name, rid, type(e).__name__, e))
                continue
            if new is None:
                gcmd.respond_info("MotionCal: %s: calibration %s has no "
                                  "accepted reading; its table is unchanged"
                                  % (name, rid))
                continue
            self.store.save(new)
            self.engine.load(name, new)
            sv = (new.meta or {}).get("single_value") or {}
            one = "; ".join("%s H%s %.1f mrad" % (
                {"pos": "forward", "neg": "reverse"}[d], h, x["mrad"])
                for d in ("pos", "neg") for h, x in sorted(sv.get(d, {}).items()))
            gcmd.respond_info(
                "MotionCal: %s: table rebuilt from the readings of "
                "calibration %s (%d table points%s). The table it replaces "
                "is kept as the previous one. Run a verification to see "
                "the effect" % (name, rid, new.point_count(),
                                 "; one value for " + one if one else ""))
        self._report(gcmd)

    def autostart(self, retry=False):
        """Switch on every motor that has a table and is not on. With retry,
        only when an earlier attempt failed. Never raises; a failure is kept
        in autostart_error (shown on the dashboard) and said on the console."""
        engine = self.engine
        if engine is None or (
                retry and not getattr(self, "autostart_error", None)):
            return False
        names = [n for n, m in engine.motors.items()
                 if m.profile and not m.attached
                 and not getattr(m, "kept_off", False)]
        if not names:
            self.autostart_error = None
            return True
        try:
            engine.set_enabled(names, True)
        except Exception as e:
            logging.exception("motioncal: phase autostart failed")
            self.autostart_error = (
                "the stored phase tables could not be switched on when "
                "Klipper started (%s: %s). %s run WITHOUT phase correction. "
                "Press On, or home (it is tried again then)"
                % (type(e).__name__, e, " and ".join(names)))
            try:
                self.gcode.respond_info("MotionCal: " + self.autostart_error)
            except Exception:
                pass
            return False
        if self.autostart_error:
            try:
                self.gcode.respond_info(
                    "MotionCal: phase correction is on for %s (it had not "
                    "come on when Klipper started)" % " and ".join(names))
            except Exception:
                pass
        self.autostart_error = None
        return True

    # -- helpers -----------------------------------------------------------
    def _motors(self, gcmd, required=False):
        if self.engine is None:
            raise gcmd.error("MotionCal: phase correction unavailable: %s"
                             % (self.error or "disabled in config"))
        name = gcmd.get("STEPPER", None)
        if name is None:
            if required:
                raise gcmd.error("MotionCal: STEPPER= required")
            return list(self.engine.motors)
        if name not in self.engine.motors:
            raise gcmd.error("MotionCal: %s has no phase correction (have %s)"
                             % (name, ", ".join(self.engine.motors)))
        return [name]

    def _report(self, gcmd):
        lines = []
        for n, st in self.engine.status().items():
            if st["active"]:
                state = "ON"
            elif st["attached"]:
                state = "on, held back: %s" % st["muted"]
            elif st.get("kept_off"):
                state = "off (kept off after restart)"
            else:
                state = "off"
            lines.append("%s: %s; harmonics %s; %d table points%s"
                         % (n, state, ",".join("H%d" % h for h in
                                               st["harmonics"]) or "-",
                            st["points"],
                            "; " + st["source"] if st["source"] else ""))
        gcmd.respond_info("MotionCal phase correction\n" + "\n".join(lines))

    def _keep(self, gcmd, names, off, why):
        """Remember (off=True) or forget the user's Off per motor, so that it
        lasts across restarts (0.44.0). A marker that cannot be written is
        said; the switch itself has already happened."""
        for n in names:
            m = self.engine.motors[n]
            try:
                if off:
                    self.store.mark_off(n, why)
                else:
                    self.store.clear_off(n)
                m.kept_off = off
            except OSError as e:
                m.kept_off = off
                gcmd.respond_info(
                    "MotionCal: %s: %s, but this could not be stored (%s), so "
                    "%s" % (n, "switched off" if off else "switched on", e,
                            "it comes back on at the next Klipper start"
                            if off else "it stays off after the next Klipper "
                            "start; press On again then"))

    def released(self, name, gcmd=None):
        """A new table was calibrated for this motor: Off no longer holds.
        A marker that cannot be removed is said (R1): the new table would
        otherwise stay off after the next restart without a word."""
        m = self.engine.motors.get(name) if self.engine else None
        try:
            self.store.clear_off(name)
        except OSError as e:
            logging.exception("motioncal: %s kept-off marker not removed", name)
            text = ("MotionCal: %s: the note that kept phase correction off "
                    "could not be removed (%s), so the new table stays off "
                    "after the next Klipper start; press On then" % (name, e))
            try:
                (gcmd.respond_info if gcmd is not None
                 else self.gcode.respond_info)(text)
            except Exception:
                logging.exception("motioncal: message not sent")
        if m is not None:
            m.kept_off = False

    # -- command -----------------------------------------------------------
    help_PHASE = "MotionCal phase correction: status, on/off, profiles"

    def cmd_PHASE(self, gcmd):
        action = gcmd.get("ACTION", "STATUS").upper()
        if action == "STATUS":
            self._motors(gcmd)
            self._report(gcmd)
        elif action in ("ON", "OFF"):
            names = self._motors(gcmd)
            if action == "ON":
                missing = [n for n in names
                           if self.engine.motors[n].profile is None]
                if missing:
                    raise gcmd.error("MotionCal: no phase profile for %s"
                                     % ", ".join(missing))
            self.engine.set_enabled(names, action == "ON")
            self.autostart_error = None      # the user has decided
            # R1: only motors that have a table are remembered as kept off
            # (a motor never calibrated is simply off); ON clears any marker
            keep = names if action == "ON" else [
                n for n in names if self.engine.motors[n].profile is not None]
            self._keep(gcmd, keep, action == "OFF", "switched off")
            self._report(gcmd)
        elif action == "SET":
            name = self._motors(gcmd, True)[0]
            m = self.engine.motors[name]
            period = m.period()
            if not period:
                raise gcmd.error("MotionCal: %s electrical period unknown"
                                 % name)
            h = gcmd.get_int("H", minval=1, maxval=16)
            mag = gcmd.get_float("MAG", minval=0., maxval=0.2)
            pha = gcmd.get_float("PHA", 0.)
            d = gcmd.get("DIR", "BOTH").lower()
            if d not in ("pos", "neg", "both"):
                raise gcmd.error("MotionCal: DIR must be POS, NEG or BOTH")
            terms = {}
            if m.profile is not None and m.profile.source == "manual constant":
                for dd in tables.DIRS:
                    for hh in m.profile.harmonics:
                        pts = m.profile.series(dd, hh)
                        if pts:
                            terms[(dd, hh)] = tables.re_im_to_mag_pha(
                                pts[0][1], pts[0][2])
            for dd in (tables.DIRS if d == "both" else (d,)):
                if mag > 0.:
                    terms[(dd, h)] = (mag, pha)
                else:
                    terms.pop((dd, h), None)
            prof = (tables.MotorProfile.constant(
                name, period, terms, eng.driver_fingerprint(m.tmc),
                meta=_setup_meta(m))
                if terms else None)
            self.engine.load(name, prof)
            self._report(gcmd)
        elif action == "CLEAR":
            name = self._motors(gcmd, True)[0]
            self.engine.set_enabled([name], False)
            self.engine.load(name, None)
            # 0.44.0: the table file is moved aside, not left to be loaded
            # again at the next start
            try:
                aside = self.store.move_aside(name)
            except OSError as e:
                aside = None
                gcmd.respond_info(
                    "MotionCal: %s: the stored table could not be moved aside "
                    "(%s); it stays off all the same" % (name, e))
            if aside:
                gcmd.respond_info("MotionCal: %s: the stored table was moved "
                                  "to %s" % (name, os.path.basename(aside)))
            self._keep(gcmd, [name], True, "cleared")
            self._report(gcmd)
        elif action == "REBUILD":
            self._rebuild(gcmd)
        elif action == "RESTORE":
            name = self._motors(gcmd, True)[0]
            try:
                done = self.store.restore_previous(name)
            except (OSError, ValueError, KeyError, TypeError,
                    tables.ProfileError) as e:
                # 0.44.0: a damaged .prev file is a refusal, not a shutdown;
                # the table in use is unchanged
                raise gcmd.error(
                    "MotionCal: %s: the previous table cannot be read (%s: "
                    "%s); nothing was changed" % (name, type(e).__name__, e))
            if not done:
                raise gcmd.error("MotionCal: no previous profile for %s"
                                 % name)
            try:
                self.engine.load(name, self.store.load(name))
            except (eng.PhaseError, ValueError) as e:
                raise gcmd.error(
                    "MotionCal: %s: the previous table was put back on disk "
                    "but cannot be loaded (%s); phase correction is off for "
                    "this motor" % (name, e))
            self._report(gcmd)
        elif action == "REF":
            name = self._motors(gcmd, True)[0]
            mscnt = gcmd.get_int("MSCNT", None, minval=0, maxval=1023)
            if mscnt is None:
                self.overrides.pop(name, None)
            else:
                self.overrides[name] = mscnt
            self.engine.standstill()
            self.engine.motors[name].sync()
            self._report(gcmd)
        else:
            raise gcmd.error("MotionCal: unknown MOTIONCAL_PHASE action %s"
                             % action)
