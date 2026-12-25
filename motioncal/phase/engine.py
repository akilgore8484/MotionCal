# MotionCal phase correction engine: per-motor lifecycle in Klipper
#
# Rules (docs/behaviour-spec.md, A2/A3):
# * the wrapper lives only in the stepper's syncemitter;
# * it is attached and detached only at a standstill with step generation
#   flushed, so the motor never jumps;
# * before every step generation pass the wrapper mirrors the inner
#   kinematics (flush callback), and before Klipper reads or replaces the
#   inner kinematics the wrapper hands its progress back;
# * Klipper replacing a stepper's kinematics (input shaper, force_move) is
#   followed at once: the new inner one is wrapped in the same call;
# * the shift is muted on homing/probing moves, on any trapq other than the
#   toolhead's, while the electrical angle reference is unknown, and while
#   the driver setup differs from the one the profile was calibrated on
#   (semin, CoolStep's setting, is judged by whether CoolStep can act:
#   coolstep.py, 0.40.3).
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import logging
import math

from . import coolstep


# Driver fields that change the motor's microstep error. Missing fields are
# skipped (each TMC chip has its own subset).
FINGERPRINT_FIELDS = (
    "mres", "intpol", "toff", "hstrt", "hend", "tbl", "tpfd", "chm",
    "vhighchm", "vhighfs", "en_pwm_mode", "en_spreadcycle", "tpwmthrs",
    "irun", "globalscaler", "current_range", "semin", "multistep_filt",
    "vsense")
MSLUT_FIELDS = tuple("mslut%d" % i for i in range(8)) + (
    "w0", "w1", "w2", "w3", "x1", "x2", "x3", "start_sin", "start_sin90")


STOCK_MAX_ERROR = 0.000025     # s, Klipper's step compression tolerance
STEP_CMD = "queue_step oid=%c interval=%u count=%hu add=%hi"
STEP_CMD_HP = ("queue_step_hp oid=%c interval=%u count=%hu add=%hi "
               "add2=%hi shift=%hi")       # Kalico high-precision variant
DIR_CMD = "set_next_step_dir oid=%c dir=%c"
LINK_BACKLOG_S = 0.25          # seconds of data waiting = link behind
LINK_CHECKS = 3                # consecutive checks (1 s apart) over that
LINK_RATE_USB = 500000.        # bytes/s assumed for a USB link
LINK_RATE_CAN = 40000.         # bytes/s assumed for CAN at 1 Mbit/s
LINK_RATE_OTHER = 25000.       # anything else (host MCU and the like)
LINK_LOG_EVERY = 60.           # seconds between link lines in the log
LINK_RECOVER_CHECKS = 30       # clear checks (1 s apart) before going back to fine
LINK_MAX_RECOVERIES = 3        # per Klipper session; then it stays at stock


class PhaseError(Exception):
    pass


def _read_fields(tmc, names):
    """{name: value} of the driver fields in `names` that the driver has, as
    Klipper holds them (no talking to the driver); None without a driver."""
    fields = getattr(tmc, "fields", None)
    if fields is None:
        return None
    out = {}
    for name in names:
        try:
            if fields.lookup_register(name, None) is None:
                continue
            out[name] = int(fields.get_field(name))
        except Exception:
            continue
    return out


def driver_fingerprint(tmc):
    """Driver fields that a calibration depends on (dict, JSON-safe)."""
    return _read_fields(tmc, FINGERPRINT_FIELDS + MSLUT_FIELDS)


_JUDGE_FAILED = []       # set once, so the log gets one traceback, not many


def driver_type(tmc, section=None):
    """Klipper's name for the driver ("tmc5160"): the first word of its
    config section when that is known, else from the driver object's class
    (Klipper and Kalico name it TMC5160 and so on). None when neither says."""
    if section:
        return str(section).split()[0].lower()
    name = type(tmc).__name__.lower() if tmc is not None else ""
    return name if name.startswith("tmc") else None


def coolstep_record(tmc, dtype):
    """CoolStep as the driver holds it now: the state and the fields it is
    derived from (coolstep.record), or None for a driver without semin.
    A table keeps this in its meta as "coolstep"."""
    fl = _read_fields(tmc, coolstep.FIELDS)
    if fl is None:
        return None
    return coolstep.record(dtype, fl)


def _rule_failed():
    """Called inside an except block: one traceback in the log, not one per
    step generation pass."""
    if not _JUDGE_FAILED:
        _JUDGE_FAILED.append(True)
        logging.exception("motioncal: CoolStep rule failed; semin is "
                          "compared as a number")


def fingerprint_diff(want, have, want_cool=None, have_cool=None):
    """What differs between a table's driver setup and the live one: a list
    of 'name: want -> have', with the CoolStep sentence first when there is
    one.

    semin is not compared as a number where it is certain on both sides
    whether CoolStep can act (coolstep.judge; want_cool / have_cool are the
    CoolStep records of the table and of the driver now). Every other field
    is compared as a number, as before 0.40.3.

    have_cool may be a function that builds the live record (PhaseMotor
    passes its coolstep method): it is then called inside the same safety
    net as the rule, so a fault while reading the driver's CoolStep fields
    is treated exactly as a fault in the rule."""
    if want is None or have is None:
        return []
    try:
        if callable(have_cool):
            have_cool = have_cool()
        judged, reason = coolstep.judge(want, want_cool, have, have_cool)
    except Exception:
        # This runs before every step generation pass: a fault in the
        # CoolStep rule, or in building the live record for it, must not
        # stop Klipper. semin is then compared as a number, as up to 0.40.2.
        _rule_failed()
        judged, reason = False, None
    out = [reason] if reason else []
    for k in sorted(set(want) | set(have)):
        if k == "semin" and judged:
            continue
        if want.get(k) != have.get(k):
            out.append("%s: %s -> %s" % (k, want.get(k), have.get(k)))
    return out


class PhaseMotor:
    def __init__(self, engine, name, stepper, tmc, driver_section=None):
        self.engine = engine
        self.name = name
        self.stepper = stepper
        self.tmc = tmc
        self.driver_section = driver_section      # "tmc5160 stepper_x"
        self.driver_type = driver_type(tmc, driver_section)
        self.native = engine.native
        self.lib = engine.native.lib
        self.wrapper = engine.native.alloc()
        self.se = getattr(stepper, "_syncemitter", None)
        if self.se is None:
            raise PhaseError("%s: this Klipper has no syncemitter (needs "
                             "Klipper v0.14+ or Kalico 2026.11+)" % name)
        self.inner = None          # main-ffi pointer of the wrapped sk
        self.attached = False
        self.wanted = False        # correction requested on
        self.profile = None
        self.pushed_ref = None
        self.mute_reason = "no profile"
        self.applied_mute = None
        self.max_error = STOCK_MAX_ERROR
        self.coarsened = False
        self._hook_stepper()

    # --- Klipper hooks -----------------------------------------------------
    def _hook_stepper(self):
        stepper = self.stepper
        orig_set_sk = stepper.set_stepper_kinematics
        motor = self

        def set_stepper_kinematics(sk):
            if motor.attached:
                motor.lib.mc_phase_writeback(motor.wrapper)
            old = orig_set_sk(sk)
            if motor.attached:
                try:
                    motor._wrap(stepper.get_stepper_kinematics())
                except Exception:
                    # Klipper's own kinematics is already installed by
                    # orig_set_sk: run stock rather than fail the caller
                    logging.exception("motioncal: %s re-wrap failed, phase "
                                      "correction off", motor.name)
                    motor.attached = False
                    motor.inner = None
                    motor.mute_reason = "re-wrap failed (see klippy.log)"
            return old
        stepper.set_stepper_kinematics = set_stepper_kinematics
        self._orig_set_sk = orig_set_sk

    def _wrap(self, inner):
        self.native.check_layout(inner)
        self.inner = inner
        self.lib.mc_phase_attach(self.wrapper, self.native.to_local(inner))
        self.engine.main_lib.syncemitter_set_stepper_kinematics(
            self.se, self.native.to_main(self.wrapper))

    # --- reference --------------------------------------------------------
    def reference(self):
        """(origin_mm, period_mm, turn0) or None while unknown."""
        if self.tmc is None or not hasattr(self.tmc, "get_phase_offset"):
            return None
        moff, phases = self.tmc.get_phase_offset()
        if moff is None or not phases:
            return None
        step_dist = self.stepper.get_step_dist()
        origin = self.stepper.mcu_to_commanded_position(0)
        return (origin, phases * step_dist, float(moff) / phases)

    def period(self):
        if self.tmc is None or not hasattr(self.tmc, "get_phase_offset"):
            return None
        _, phases = self.tmc.get_phase_offset()
        return phases * self.stepper.get_step_dist() if phases else None

    # --- profile ----------------------------------------------------------
    def check_profile(self, profile):
        """Raise PhaseError when the helper cannot hold this profile (too
        many harmonics, a harmonic above its highest order, too many points
        in a series). Touches nothing (0.44.0: checked before loading, so a
        refused table never leaves half of itself in the helper)."""
        if not profile:
            return
        harm = list(profile.harmonics)
        nat = getattr(self, "native", None)
        if nat is None:
            return
        mh = getattr(nat, "max_harm", None)
        mo = getattr(nat, "max_order", None)
        if mh is not None and len(harm) > mh:
            raise PhaseError("%s: %d harmonics, at most %d"
                             % (self.name, len(harm), mh))
        if any(int(h) < 1 or (mo is not None and int(h) > mo) for h in harm):
            raise PhaseError("%s: harmonics %s outside the helper's limits"
                             % (self.name, harm))
        for key in ("neg", "pos"):
            for h in harm:
                pts = profile.series(key, h)
                if len(pts) > nat.max_pts:
                    raise PhaseError("%s H%d %s: %d points, at most %d"
                                     % (self.name, h, key, len(pts),
                                        nat.max_pts))

    def load(self, profile):
        """Push a tables.MotorProfile (None clears). A profile the helper
        refuses leaves the motor with no profile at all (never half of one:
        0.43.1 kept self.profile set and the series loaded so far)."""
        self.check_profile(profile)
        try:
            self._load(profile)
        except Exception:
            self.profile = None
            try:
                arr = self.native.ffi.new("int[]", 1)
                self.lib.mc_phase_set_harmonics(self.wrapper, 0, arr)
            except Exception:
                logging.exception("motioncal: %s: clearing the phase helper "
                                  "failed", self.name)
            raise

    def _load(self, profile):
        harm = profile.harmonics if profile else []
        n = len(harm)
        arr = self.native.ffi.new("int[]", max(n, 1))
        for i, h in enumerate(harm):
            arr[i] = h
        if self.lib.mc_phase_set_harmonics(self.wrapper, n, arr) < 0:
            raise PhaseError("%s: harmonics %s outside the helper's limits"
                             % (self.name, harm))
        if not profile:
            self.profile = None
            return
        mm_per_rad = profile.period_mm / (2. * math.pi)
        for d, key in ((0, "neg"), (1, "pos")):
            for slot, h in enumerate(harm):
                pts = profile.series(key, h)
                if len(pts) > self.native.max_pts:
                    raise PhaseError("%s H%d %s: %d points, at most %d"
                                     % (self.name, h, key, len(pts),
                                        self.native.max_pts))
                ffi = self.native.ffi
                v = ffi.new("double[]", [p[0] for p in pts] or [0.])
                re = ffi.new("double[]", [p[1] * mm_per_rad for p in pts]
                             or [0.])
                im = ffi.new("double[]", [p[2] * mm_per_rad for p in pts]
                             or [0.])
                if self.lib.mc_phase_set_series(self.wrapper, d, slot,
                                                len(pts), v, re, im) < 0:
                    raise PhaseError("%s H%d %s: invalid table"
                                     % (self.name, h, key))
        g = list(profile.gain)
        g[1] = profile.ramp_speed(self.engine.motor_accel())
        self.ramp_speed = g[1]
        self.lib.mc_phase_set_gain(self.wrapper, *g)
        self.profile = profile          # only once every part is in

    # --- per flush --------------------------------------------------------
    def mute_state(self):
        """Why the shift must be muted now (None: apply it)."""
        if self.profile is None or not self.profile.harmonics:
            return "no profile"
        if self.engine.homing:
            return "homing"
        th_trapq = self.engine.toolhead_trapq()
        if th_trapq is not None and self.stepper.get_trapq() != th_trapq:
            return "not on the toolhead queue"
        ref = self.reference()
        if ref is None:
            return "electrical angle unknown (home or enable the motor)"
        if self.profile.period_mm and abs(ref[1] - self.profile.period_mm) \
                > 1e-9 * ref[1]:
            return "electrical period changed (microsteps/rotation_distance)"
        # the live record is built inside fingerprint_diff's safety net
        # (self.coolstep is passed, not called here)
        diff = fingerprint_diff(
            self.profile.fingerprint, driver_fingerprint(self.tmc),
            (self.profile.meta or {}).get("coolstep"), self.coolstep)
        if diff:
            return "driver setup changed: " + ", ".join(diff[:4])
        return None

    def coolstep(self):
        """CoolStep as this motor's driver holds it now (coolstep_record)."""
        return coolstep_record(self.tmc, self.driver_type)

    def sync(self):
        """Flush callback work. Returns True if the scan windows changed."""
        if not self.attached:
            return False
        reason = self.mute_state()
        if reason is None:
            ref = self.reference()
            if ref != self.pushed_ref:
                self.lib.mc_phase_set_reference(self.wrapper, *ref)
                self.pushed_ref = ref
        mute = reason is not None
        if mute != self.applied_mute:
            self.lib.mc_phase_set_mute(self.wrapper, 1 if mute else 0)
            self.applied_mute = mute
        self.mute_reason = reason
        return bool(self.lib.mc_phase_sync(self.wrapper))

    def writeback(self):
        if self.attached:
            self.lib.mc_phase_writeback(self.wrapper)

    # --- step compression tolerance ---------------------------------------
    def set_max_error(self, seconds):
        """The correction moves steps by shift/speed (a few us at high
        speed): Klipper's 25 us compression tolerance would flatten it."""
        mcu = self.stepper.get_mcu()
        cmd = STEP_CMD_HP if getattr(self.stepper,
                                     "_high_precision_stepcompr", False) \
            else STEP_CMD
        step_tag = mcu.lookup_command(cmd).get_command_tag()
        dir_tag = mcu.lookup_command(DIR_CMD).get_command_tag()
        sc = self.engine.main_lib.syncemitter_get_stepcompress(self.se)
        self.engine.main_lib.stepcompress_fill(
            sc, self.stepper.get_oid(), mcu.seconds_to_clock(seconds),
            step_tag, dir_tag)
        self.max_error = seconds

    # --- attach / detach (standstill only) --------------------------------
    def attach(self):
        if self.attached:
            return
        self.applied_mute = None
        self.pushed_ref = None
        self.attached = True
        try:
            self._wrap(self.stepper.get_stepper_kinematics())
        except Exception:
            self.attached = False
            raise
        self.coarsened = False
        self.set_max_error(self.engine.compression_error)
        self.sync()

    def detach(self):
        if not self.attached:
            return
        self.lib.mc_phase_detach(self.wrapper)
        self.engine.main_lib.syncemitter_set_stepper_kinematics(
            self.se, self.stepper.get_stepper_kinematics())
        self.attached = False
        self.inner = None
        self.set_max_error(STOCK_MAX_ERROR)

    def shift_um(self, pos, vel):
        return 1000. * self.lib.mc_phase_eval(self.wrapper, pos, vel)

    def status(self):
        p = self.profile
        return {"attached": self.attached, "wanted": self.wanted,
                # 0.44.0: Off or Clear pressed; stays off after a restart
                "kept_off": bool(getattr(self, "kept_off", False)),
                "active": self.attached and self.mute_reason is None,
                "muted": self.mute_reason,
                "harmonics": list(p.harmonics) if p else [],
                "points": p.point_count() if p else 0,
                "compression_error_us": round(self.max_error * 1e6, 2),
                "ramp_speed": round(getattr(self, "ramp_speed", 0.), 1),
                "coarsened": self.coarsened,
                "source": p.source if p else None,
                "chip": (p.meta or {}).get("chip") if p else None,
                "single_value": sorted({int(h) for d in (
                    (p.meta or {}).get("single_value") or {}).values()
                    for h in d}) if p else []}


class PhaseEngine:
    def __init__(self, printer, native, main_ffi=None, main_lib=None,
                 compression_error=0.000003, link_guard=True):
        self.printer = printer
        self.compression_error = compression_error
        self.link_guard = link_guard
        self.link_over = {}
        self.link_clear = {}
        self.link_recoveries = {}
        self.link_info = {}
        self.link_sent = {}
        self.link_logged = {}
        self.native = native
        self.main_lib = main_lib or native.main_lib
        self.motors = {}
        self.homing = False
        self.toolhead = None
        self.mq = None
        self._mq_orig_check = None

    def add_motor(self, name, stepper, tmc, driver_section=None):
        m = PhaseMotor(self, name, stepper, tmc, driver_section)
        self.motors[name] = m
        return m

    def connect(self):
        """Call at klippy:connect."""
        self.toolhead = self.printer.lookup_object("toolhead")
        self.mq = self.printer.lookup_object("motion_queuing")
        self.mq.register_flush_callback(self._flush_cb)
        # Wrappers must report live scan windows whenever Klipper recomputes
        # its move retention (input shaper and extruder changes do this).
        orig = self.mq.check_step_generation_scan_windows
        engine = self

        def check_step_generation_scan_windows():
            for m in engine.motors.values():
                m.sync()
            return orig()
        self.mq.check_step_generation_scan_windows = \
            check_step_generation_scan_windows
        self._mq_orig_check = orig
        seen = set()
        for m in self.motors.values():      # say what each link was taken to be
            try:
                mcu = m.stepper.get_mcu()
                if mcu.get_name() in seen:
                    continue
                seen.add(mcu.get_name())
                rate, kind = self._link_rate(mcu)
                logging.info("motioncal: link to %s taken as %s, about %.0f kB/s",
                             mcu.get_name(), kind, rate / 1000.)
            except Exception:
                logging.exception("motioncal: could not read the link type")
        self.printer.register_event_handler("homing:homing_move_begin",
                                            self._homing_begin)
        self.printer.register_event_handler("homing:homing_move_end",
                                            self._homing_end)
        if self.link_guard:
            reactor = self.printer.get_reactor()
            reactor.register_timer(self._guard, reactor.NOW)

    def _link_rate(self, mcu):
        """Bytes per second the link to an MCU carries, and what kind it is.

        Not measured: read from how the MCU is connected. A UART carries
        baud / 10. USB, CAN and a host-process socket are far faster than
        step data needs; they get generous fixed figures.

        Klipper and Kalico keep the port, baud rate and CAN interface on the
        MCU's connection helper (mcu._conn_helper), not on the MCU object.
        Up to 0.6.15 this looked on the MCU object, found nothing, and
        reported every link as 25 kB/s."""
        helper = getattr(mcu, "_conn_helper", None)

        def fact(name):
            for obj in (helper, mcu):
                v = getattr(obj, name, None) if obj is not None else None
                if v:
                    return v
            return None
        port = str(fact("_serialport") or "")
        if fact("_canbus_iface"):
            return LINK_RATE_CAN, "CAN"
        low = port.lower()
        if "usb" in low or "ttyacm" in low:
            return LINK_RATE_USB, "USB"
        if low.startswith(("/tmp/", "/dev/rpmsg")):
            return LINK_RATE_USB, "local"       # host process or shared memory
        baud = fact("_baud") or 0
        if baud > 0 and port:
            return baud / 10., "UART %d baud" % baud
        return LINK_RATE_OTHER, "unknown"

    def link_status(self):
        return {n: dict(v) for n, v in self.link_info.items()}

    def _guard(self, eventtime):
        """Watch the link of every MCU that drives a corrected motor.

        Finer step compression means more step data. The backlog is judged
        in time: bytes waiting to be sent divided by what the link carries
        per second. Klipper sends step data in bursts, so some backlog is
        normal; a link is behind only when more than LINK_BACKLOG_S seconds
        of data wait on LINK_CHECKS checks in a row. Then the motors on that
        MCU go to stock step compression, and back to fine once the link has
        been clear for a while and nothing is printing."""
        by_mcu = {}
        for m in self.motors.values():
            if m.attached and not getattr(m, "fine_paused", False):
                by_mcu.setdefault(m.stepper.get_mcu(), []).append(m)
        printing = False
        try:
            ps = self.printer.lookup_object("print_stats", None)
            printing = bool(ps and ps.get_status(eventtime).get("state")
                            in ("printing", "paused"))
        except Exception:
            pass
        for mcu, motors in by_mcu.items():
            try:
                stats = mcu.get_status(eventtime).get("last_stats", {})
            except Exception:
                continue
            ready = float(stats.get("ready_bytes", 0) or 0)
            name = mcu.get_name()
            rate, kind = self._link_rate(mcu)
            backlog = ready / rate
            info = self.link_info.setdefault(name, {
                "kind": kind, "rate": rate, "peak_bytes": 0., "peak_s": 0.,
                "peak_send": 0., "send": 0., "trips": 0, "last_trip": None})
            info.update(kind=kind, rate=rate)
            sent = stats.get("bytes_write")
            last = self.link_sent.get(name)
            if sent is not None and last is not None and eventtime > last[0]:
                info["send"] = max(0., (sent - last[1]) / (eventtime - last[0]))
            if sent is not None:
                self.link_sent[name] = (eventtime, sent)
            # motors on stock timing for now (pause_fine) are neither: there
            # is nothing to coarsen and their traffic says nothing about
            # fine timing
            fine = [m for m in motors if not m.coarsened
                    and not getattr(m, "fine_paused", False)]
            coarse = [m for m in motors if m.coarsened]
            if fine:                 # peaks describe fine timing only
                if ready > info["peak_bytes"]:
                    info["peak_bytes"], info["peak_s"] = ready, backlog
                info["peak_send"] = max(info["peak_send"], info["send"])
                due = self.link_logged.get(name, 0.) + LINK_LOG_EVERY
                if printing and eventtime >= due:
                    self.link_logged[name] = eventtime
                    logging.info(
                        "motioncal: link %s (%s): fine step timing, sending "
                        "%.1f kB/s (peak %.1f), peak backlog %d bytes = %.3f s",
                        name, kind, info["send"] / 1000.,
                        info["peak_send"] / 1000., info["peak_bytes"],
                        info["peak_s"])
            n = self.link_over.get(name, 0)
            n = n + 1 if backlog > LINK_BACKLOG_S else 0
            self.link_over[name] = n
            if fine and n >= LINK_CHECKS:
                for m in fine:
                    m.set_max_error(STOCK_MAX_ERROR)
                    m.coarsened = True
                self.link_clear[name] = 0
                info["trips"] += 1
                info["last_trip"] = {"bytes": ready, "seconds": backlog,
                                     "send": info["send"], "printing": printing}
                detail = ("%d bytes waiting = %.2f s of a %s link carrying "
                          "%.0f kB/s, on %d checks in a row; sending %.1f kB/s"
                          % (ready, backlog, kind, rate / 1000., n,
                             info["send"] / 1000.))
                logging.warning("motioncal: MCU %s link behind (%s): step "
                                "compression of %s back to stock", name, detail,
                                ", ".join(m.name for m in fine))
                self.printer.lookup_object("gcode").respond_info(
                    "MotionCal: %s link cannot carry the finer step data (%s); "
                    "phase correction on %s now uses stock step compression"
                    " (less effective at high speed)"
                    % (name, detail, ", ".join(m.name for m in fine)))
                continue
            if not coarse:
                continue
            c = self.link_clear.get(name, 0)
            c = 0 if (backlog > LINK_BACKLOG_S or printing) else c + 1
            self.link_clear[name] = c
            if c >= LINK_RECOVER_CHECKS and \
                    self.link_recoveries.get(name, 0) < LINK_MAX_RECOVERIES:
                self.link_recoveries[name] = self.link_recoveries.get(name, 0) + 1
                self.link_clear[name] = 0
                self.link_over[name] = 0
                for m in coarse:
                    m.set_max_error(self.compression_error)
                    m.coarsened = False
                self.printer.lookup_object("gcode").respond_info(
                    "MotionCal: %s link is clear again; phase correction on %s "
                    "is back to fine step timing"
                    % (name, ", ".join(m.name for m in coarse)))
        return eventtime + 1.

    def pause_fine(self):
        """Stock step compression for moves that flood the link and gain
        nothing from fine timing (resonance sweeps; homing, levelling and
        bed mesh travel); resume_fine() puts the fine setting back. Calls
        nest: an inner call finds the motors already paused, gets an empty
        list and its resume_fine() changes nothing."""
        out = []
        for m in self.motors.values():
            if m.attached and not m.coarsened and \
                    not getattr(m, "fine_paused", False):
                m.set_max_error(STOCK_MAX_ERROR)
                m.fine_paused = True
                out.append(m)
        return out

    def resume_fine(self, motors):
        for m in motors:
            m.fine_paused = False
            if m.attached and not m.coarsened:
                m.set_max_error(self.compression_error)

    def motor_accel(self):
        """Highest acceleration a single motor can see (mm/s^2)."""
        th = self.toolhead or self.printer.lookup_object("toolhead", None)
        accel = 10000.
        if th is not None:
            try:
                accel = th.get_max_velocity()[1]
            except Exception:
                pass
        settings = self.printer.lookup_object("configfile").get_status(None)[
            "settings"].get("printer", {})
        # The limit in force when a table is loaded can be a lowered one (a
        # test's own, or M204 from a print); the start ramp has to hold for
        # the highest acceleration the printer is configured for.
        try:
            accel = max(accel, float(settings.get("max_accel") or 0.))
        except (TypeError, ValueError):
            pass
        kin = settings.get("kinematics", "")
        return accel * (math.sqrt(2.) if "corexy" in kin or "corexz" in kin
                        else 1.)

    def toolhead_trapq(self):
        if self.toolhead is None:
            return None
        return self.toolhead.get_trapq()

    def _flush_cb(self, flush_time, step_gen_time):
        changed = False
        for m in self.motors.values():
            changed |= m.sync()
        if changed:
            self._mq_orig_check()

    def _homing_begin(self, hmove):
        # generate everything queued before the homing move (it ends at a
        # standstill), then mute from the homing move on
        self.toolhead.flush_step_generation()
        self.homing = True
        for m in self.motors.values():
            m.sync()

    def _homing_end(self, hmove):
        self.homing = False

    # --- switching ----------------------------------------------------------
    def standstill(self):
        """Wait for the queue to drain and step generation to be flushed."""
        self.toolhead.wait_moves()
        self.toolhead.flush_step_generation()

    def set_enabled(self, names, on):
        self.standstill()
        for n in names:
            m = self.motors[n]
            m.wanted = on
            if on:
                m.attach()
            else:
                m.detach()
        self._mq_orig_check()

    def load(self, name, profile):
        m = self.motors[name]
        self.standstill()
        m.load(profile)
        m.sync()

    def status(self):
        return {n: m.status() for n, m in self.motors.items()}
