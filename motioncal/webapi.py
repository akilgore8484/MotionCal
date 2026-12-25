# MotionCal dashboard API: status, progress, stop, endpoints, settings,
# dashboard install into the web interface.
#
# The dashboard page talks to Klipper through Moonraker:
#   GET  /printer/objects/query?motioncal        live status (get_status)
#   POST /printer/motioncal/run       {command, args}   start a test
#   POST /printer/motioncal/stop                       stop at the next safe point
#   POST /printer/motioncal/runs                       saved runs
#   POST /printer/motioncal/run_data  {run}            one run's results
#   POST /printer/motioncal/profiles                   phase profiles
#   POST /printer/motioncal/settings  {settings?}      dashboard settings
#   POST /printer/motioncal/compare   {before, after}  comparison report
# Everything returned is plain JSON (no numpy): Klipper's encoder refuses it
# and shuts the printer down.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import collections
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time

from . import incsave, installrev, rundata, runs

LOG_LINES = 80
# \Z, not $: "$" also matches before a newline at the end, and a value goes
# into a G-code line
SAFE = re.compile(r"^[A-Za-z0-9_.,\-]{1,64}\Z")
# Sensor names are printer.cfg section names and can hold one space
# ("adxl345 hotend", "lis2dw bed"); several are listed with commas.
CHIP_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+( [A-Za-z0-9_.\-]+)?"
                       r"(,[A-Za-z0-9_.\-]+( [A-Za-z0-9_.\-]+)?)*\Z")
# 0.44.0 (finding 10): lists are separated by "/"; ";" starts a comment in a
# G-code line and Klipper cuts the line there
SAFE_LONG = re.compile(r"^[A-Za-z0-9_.,:/\-]{1,200}\Z")
LONG_ARGS = ("SHAPERS", "CANDIDATES", "SPEEDS", "STEPPER")
HARMONICS_OK = re.compile(r"^(1[0-6]|[1-9])(,(1[0-6]|[1-9])){0,7}\Z")
CHIP_ARGS = ("CHIP", "PHASE_CHIP")
CHIP_SETTINGS = ("chip", "phase_chip", "verify_chip")


def safe_value(key, value):
    """True when a value may go into a command or the stored settings."""
    if key in CHIP_ARGS or key in CHIP_SETTINGS:
        return len(value) <= 128 and bool(CHIP_SAFE.match(value))
    if key in LONG_ARGS:
        return bool(SAFE_LONG.match(value))
    if key == "MOTOR":      # motor list names: some makers put a suffix in brackets
        return bool(MOTOR_SAFE.match(value))
    return bool(SAFE.match(value))


MOTOR_SAFE = re.compile(r"^[A-Za-z0-9_.\-()]{1,64}\Z")


def quoted(key, value):
    """KEY=value for a command line; a value with a space or a bracket is
    quoted, which Klipper's and Kalico's parameter parsing (shell style)
    both read."""
    return ('%s="%s"' % (key, value) if " " in value or "(" in value or ")" in value
            else "%s=%s" % (key, value))

# dashboard command -> (G-code, allowed parameters, moves the printer)
POINT_ARGS = ("X", "Y", "Z", "TRAVEL_SPEED")
SWEEP_ARGS = ("MODE", "HZ_PER_SEC", "ACCEL_PER_HZ", "SWEEPING_ACCEL",
              "SWEEPING_PERIOD", "MOVE_SPEED", "FREQ_START", "FREQ_END",
              "X", "Y", "Z")
VIB_ARGS = ("VIB_MAX_SPEED", "VIB_SPEED_STEP", "VIB_ACCEL", "VIB_ANGLES",
            "VIB_MIN_SPEED", "VIB_SIZE", "PHASE_COMPARE")
COMMANDS = {
    "home": ("G28", (), True),
    "status": ("MOTIONCAL_STATUS", (), False),
    "driver_snapshot": ("MOTIONCAL_DRIVER_SNAPSHOT", (), False),
    "accel_check": ("MOTIONCAL_ACCEL_CHECK", ("CHIP",), True),
    "sensor_check": ("MOTIONCAL_SENSOR_CHECK", ("CHIP",), False),
    "axes_map": ("MOTIONCAL_AXES_MAP", ("CHIP", "AXES_SPEED", "AXES_ACCEL")
                 + POINT_ARGS, True),
    "test_shaper": ("MOTIONCAL_TEST_SHAPER", ("AXIS", "CHIP", "TAG") + SWEEP_ARGS, True),
    "test_belts": ("MOTIONCAL_TEST_BELTS",
                   ("CHIP", "BELT_REPEATS", "TAG") + SWEEP_ARGS, True),
    "shaper_apply": ("MOTIONCAL_SHAPER_APPLY",
                     ("X_TYPE", "X_FREQ", "X_DAMPING", "Y_TYPE", "Y_FREQ",
                      "Y_DAMPING", "SAVE", "QUEUE", "REQ"), False),
    "test_vibrations": ("MOTIONCAL_TEST_VIBRATIONS",
                        ("CHIP",) + VIB_ARGS + POINT_ARGS, True),
    "motor_survey": ("MOTIONCAL_MOTOR_SURVEY",
                     ("STEPPER", "SPEEDS", "MAX_SPEED", "ACCEL", "CHIP"), True),
    "collect": ("MOTIONCAL_COLLECT",
                ("SKIP", "CHIP", "PHASE", "PHASE_CHIP", "HARMONICS", "REPEATS",
                 "BELT_REPEATS", "AXES_SPEED",
                 "AXES_ACCEL", "TRAVEL_SPEED") + VIB_ARGS + SWEEP_ARGS, True),
    "phase_calibrate": ("MOTIONCAL_PHASE_CALIBRATE",
                        ("STEPPER", "SPEEDS", "MAX_SPEED", "HARMONICS",
                         "ACCEL", "CHIP"), True),
    "phase_verify": ("MOTIONCAL_PHASE_VERIFY",
                     ("STEPPER", "SPEEDS", "REPEATS", "ACCEL", "CHIP"), True),
    "phase_on": ("MOTIONCAL_PHASE ACTION=ON", ("STEPPER",), False),
    "phase_off": ("MOTIONCAL_PHASE ACTION=OFF", ("STEPPER",), False),
    "phase_restore": ("MOTIONCAL_PHASE ACTION=RESTORE", ("STEPPER",), False),
    "analyze": ("MOTIONCAL_ANALYZE", ("RUN",), False),
    # experimental (0.30.0)
    "test_ringing": ("MOTIONCAL_TEST_RINGING",
                     ("AXIS", "CHIP", "ACCEL", "SPEED", "DIST", "STROKES",
                      "ROUNDS", "SHAPERS", "FINE", "TAG") + POINT_ARGS, True),
    "test_bedmap": ("MOTIONCAL_TEST_BEDMAP", ("AXIS", "CHIP", "POINTS", "TAG")
                    + SWEEP_ARGS, True),
    "tune_driver": ("MOTIONCAL_TUNE_DRIVER",
                    ("STEPPER", "CHIP", "SPEEDS", "ACCEL", "ROUNDS", "QUICK",
                     "CANDIDATES", "TAG") + POINT_ARGS, True),
    "test_limits": ("MOTIONCAL_TEST_LIMITS",
                    ("SPEEDS", "MAX_ACCEL", "START_ACCEL", "STEP", "STROKES",
                     "LENGTH", "TOLERANCE", "TAG") + POINT_ARGS, True),
    "excite": ("MOTIONCAL_EXCITE", ("AXIS", "FREQ", "ACCEL_PER_HZ", "SECONDS",
                                    "SHAPING", "X", "Y", "Z"), True),
    # saving what the experimental tests found (0.30.1)
    "driver_apply": ("MOTIONCAL_DRIVER_APPLY",
                     ("STEPPER", "TOFF", "HSTRT", "HEND", "SAVE", "QUEUE",
                      "AUTOTUNE_OFF", "REQ"), False),
    "limits_apply": ("MOTIONCAL_LIMITS_APPLY", ("ACCEL", "SAVE", "QUEUE", "REQ"), False),
    # MotionCal's own driver settings and the motor of a driver (0.40.0,
    # motioncal/driver_report.py)
    "driver_set": ("MOTIONCAL_DRIVER_SET",
                   ("STEPPER", "COOLSTEP", "HYSTERESIS", "SAVE", "QUEUE",
                    "AUTOTUNE_OFF", "CONFIRM", "REQ"), False),
    "driver_motor": ("MOTIONCAL_DRIVER_MOTOR",
                     ("STEPPER", "MOTOR", "RESISTANCE", "INDUCTANCE",
                      "HOLDING_TORQUE", "MAX_CURRENT", "STEPS", "VOLTAGE",
                      "COOLSTEP", "SAVE", "QUEUE", "REQ"), False),
    # StealthChop self-tuning (0.40.0, motioncal/exp_stealth.py)
    "tune_stealthchop": ("MOTIONCAL_TUNE_STEALTHCHOP",
                         ("STEPPER", "ROUNDS", "RPM", "TAG", "CHIP") + POINT_ARGS, True),
    "stealth_apply": ("MOTIONCAL_STEALTH_APPLY",
                      ("STEPPER", "PWM_OFS", "PWM_GRAD", "SAVE", "QUEUE", "REQ"), False),
    # Mechanics tab (0.43.0): the rail drag map (motioncal/mech/drag.py)
    "test_drag": ("MOTIONCAL_TEST_DRAG",
                  ("AXIS", "SPEED", "PASSES", "CURRENT_CUT", "TAG"), True),
    # sensorless homing tuning (0.40.0, motioncal/exp_homing.py)
    # Mechanics tab (0.43.0): the lost-steps check
    "step_check": ("MOTIONCAL_STEP_CHECK", ("TOLERANCE", "Z_HOP", "TAG"), True),
    "tune_homing": ("MOTIONCAL_TUNE_HOMING",
                    ("AXIS", "REPEATS", "PARK", "DIST", "START", "SPEED",
                     "ACCEL", "CURRENT",
                     "MARGIN", "PAUSE", "TAG"), True),
    # TESTED_AT: the homing speed the value was measured at (0.40.3); the
    # command refuses when the axis homes at another speed now
    "homing_apply": ("MOTIONCAL_HOMING_APPLY",
                     ("AXIS", "VALUE", "TESTED_AT", "SAVE", "QUEUE", "REQ"), False),
    # Mechanics tab, Z backlash (0.43.0, motioncal/mech/zlash.py)
    "test_z_backlash": ("MOTIONCAL_TEST_Z_BACKLASH",
                        ("X", "Y", "REPEATS", "STEP", "TAG"), True),
    # extruder tests (0.40.1, motioncal/exp_extruder.py): the motor alone,
    # cold and without filament; NO_FILAMENT=1 is only sent when the user
    # ticked "The filament is out of the extruder"
    "test_extruder": ("MOTIONCAL_TEST_EXTRUDER",
                      ("FLOW_MIN", "FLOW_MAX", "STEPS", "HOLD", "LONG", "ACCEL",
                       "LINE_WIDTH", "LAYER_HEIGHT", "NO_FILAMENT", "CHIP", "TAG")
                      + POINT_ARGS, True),
    "tune_extruder": ("MOTIONCAL_TUNE_EXTRUDER",
                      ("FLOWS", "STAGES", "QUICK", "LONG", "CANDIDATES", "HOLD",
                       "ACCEL", "NO_FILAMENT", "CHIP", "TAG") + POINT_ARGS, True),
    "extruder_apply": ("MOTIONCAL_EXTRUDER_APPLY",
                       ("TOFF", "HSTRT", "HEND", "TBL", "MODE", "CURRENT",
                        "INTERPOLATE", "SAVE", "QUEUE", "AUTOTUNE_OFF", "INCLUDES",
                        "REQ"), False),
    # one save for everything waiting (0.31.0)
    "save_pending": ("MOTIONCAL_SAVE_PENDING", ("REQ", "INCLUDES", "KEEP_QUEUED"), False),
    "discard_pending": ("MOTIONCAL_DISCARD_PENDING", (), False),
    # the note about a line MotionCal wrote into an included file and that is gone (0.40.1)
    "includes_seen": ("MOTIONCAL_INCLUDES_SEEN", (), False),
    # skew and size from one printed square (0.43.0, motioncal/mech/square.py):
    # nothing here moves the printer; the print file is started by the user
    "square_file": ("MOTIONCAL_SQUARE_FILE",
                    ("SIZE", "MATERIAL", "NOZZLE_TEMP", "BED_TEMP", "CHAMBER_TEMP",
                     "FAN", "CONFIRMED", "CHECK", "REQ"), False),
    "square_measure": ("MOTIONCAL_SQUARE_MEASURE",
                       ("AC", "BD", "AD", "OX", "IX", "OY", "IY", "REQ"), False),
    "square_apply": ("MOTIONCAL_SQUARE_APPLY",
                     ("ID", "PROFILE", "SAVE", "QUEUE", "REQ"), False),
}
DEFAULT_SETTINGS = {
    "chip": "", "vib_max_speed": 300, "vib_speed_step": 10, "vib_angles": 0,
    "vib_accel": 3000, "phase_compare": True, "verify_repeats": 3,
    "harmonics": "1,2,4", "phase_max_speed": 0,
    # phase tests record one sensor: "" = the printer's default for a
    # calibration, the sensor the table was calibrated with for a verification
    "phase_chip": "", "verify_chip": "",
    # resonance test (input shaper and belts); "" or 0 = the printer's setting
    "sweep_mode": "", "hz_per_sec": 0, "accel_per_hz": 0, "sweeping_accel": 0,
    "sweeping_period": 0, "move_speed": 0,
    # the rest of the per-test start dialogs; 0 or "" = MotionCal's default
    "freq_start": 0, "freq_end": 0, "point_x": 0, "point_y": 0, "point_z": 0,
    "travel_speed": 0, "axes_speed": 0, "axes_accel": 0, "vib_min_speed": 0,
    "vib_size": 0, "shaper_axes": "XY",
    # runs of each belt in the belt test; "" = the printer's setting (2)
    "belt_repeats": "",
    "belt_mode": "", "belt_point_x": "", "belt_point_y": "",
}
SETTING_TYPES = {"chip": str, "vib_max_speed": float, "vib_speed_step": float,
                 "vib_angles": int, "vib_accel": float, "phase_compare": bool,
                 "verify_repeats": int, "harmonics": str,
                 "phase_chip": str, "verify_chip": str,
                 "phase_max_speed": float, "sweep_mode": str,
                 "hz_per_sec": float, "accel_per_hz": float,
                 "sweeping_accel": float, "sweeping_period": float,
                 "move_speed": float, "freq_start": float, "freq_end": float,
                 "point_x": float, "point_y": float, "point_z": float,
                 "travel_speed": float, "axes_speed": float, "axes_accel": float,
                 "vib_min_speed": float, "vib_size": float, "shaper_axes": str,
                 "belt_repeats": str, "belt_mode": str,
                 "belt_point_x": str, "belt_point_y": str}
SETTING_LIMITS = {"hz_per_sec": (0.1, 2.), "accel_per_hz": (1., 300.),
                  "sweeping_accel": (1., 5000.), "sweeping_period": (0.1, 10.),
                  "move_speed": (1., 1000.), "freq_start": (1., 299.),
                  "freq_end": (2., 300.), "point_x": (0., 2000.),
                  "point_y": (0., 2000.), "point_z": (1., 2000.),
                  "travel_speed": (1., 1000.), "axes_speed": (10., 500.),
                  "axes_accel": (200., 50000.), "vib_min_speed": (1., 1000.),
                  "vib_size": (20., 2000.), "vib_max_speed": (10., 2000.),
                  "vib_speed_step": (1., 500.), "vib_accel": (100., 50000.)}


class Stopped(Exception):
    pass


# -- disk space and deleting runs (0.44.0, finding 43) ---------------------------
MB = 1024. * 1024.
DISK_MIN_MB = 300.          # a test that records is refused below this
FREE_EVERY = 30.            # s between looks at the free space (status)
COUNT_EVERY = 300.          # s between counts of the data folder's size
RUN_ID_STRICT = re.compile(r"^\d{8}-\d{6}(-\d{1,3})?\Z")


def free_mb(path):
    """Free MB on the file system that holds path (or the nearest folder
    above it that exists); None when it cannot be read."""
    p = os.path.abspath(path or ".")
    while p and not os.path.exists(p):
        up = os.path.dirname(p)
        if up == p:
            break
        p = up
    try:
        return shutil.disk_usage(p).free / MB
    except OSError:
        return None


def low_space_text(free):
    return ("MotionCal: only %d MB free on the printer's storage; a test needs "
            "about 100 MB. Delete old runs in History (or other files) first."
            % int(free))


def _tree_bytes(path):
    """Bytes of the files under path (links are not followed)."""
    n = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            try:
                n += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return n


def count_data(data_dir):
    """(MB the data folder takes, number of run folders)."""
    mb = _tree_bytes(data_dir) / MB
    try:
        nruns = sum(1 for n in os.listdir(os.path.join(data_dir, "runs"))
                    if RUN_ID_STRICT.match(n))
    except OSError:
        nruns = 0
    return mb, nruns


def delete_run_files(data_dir, rid):
    """Remove run rid's folder and its report and zip in reports/. Returns
    the bytes freed. Raises ValueError (bad id / not found) or OSError."""
    if not isinstance(rid, str) or not RUN_ID_STRICT.match(rid):
        raise ValueError("\"%s\" is not a run id" % (rid,))
    run_dir = os.path.join(data_dir, "runs", rid)
    reports = os.path.join(data_dir, "reports")
    extra = [os.path.join(reports, "MotionCal-%s.%s" % (rid, ext))
             for ext in ("html", "zip")]
    if not os.path.lexists(run_dir) and not any(
            os.path.lexists(p) for p in extra):
        raise ValueError("run %s not found" % rid)
    freed = 0
    if os.path.islink(run_dir):
        os.unlink(run_dir)              # the link only, never what it points at
    elif os.path.isdir(run_dir):
        freed += _tree_bytes(run_dir)
        shutil.rmtree(run_dir)
    for p in extra:
        if os.path.lexists(p):
            try:
                freed += os.lstat(p).st_size
            except OSError:
                pass
            os.remove(p)
    return freed


class WebAPI:
    def __init__(self, ml, config):
        self.ml = ml
        self.printer = ml.printer
        self.reactor = ml.reactor
        self.task = None
        self.started = None
        self.stage = ""
        self.frac = None
        self.span = (0., 1.)
        self.stop_requested = False
        self.last = None              # {task, result, finished, run}
        self.log = collections.deque(maxlen=LOG_LINES)
        self.pending = None
        self.after = None             # a save sent while pending was starting
        self.seq = None
        self.outer = (0., 1.)
        self.web_roots = [os.path.expanduser(p) for p in config.getlist(
            "dashboard_web_roots", ("~/mainsail", "~/fluidd"))]
        self.install_dashboard = config.getboolean("dashboard", True)
        self.dashboard_status = None
        self._store = None
        # run ids of a test or analysis in progress (refused by delete_run)
        self.live_runs = set()
        self._free = None               # (free MB, unix time)
        self._count = None              # (data MB, runs)
        self._count_at = None           # monotonic time of the last count start
        self._counting = False
        reg = getattr(self.printer, "register_event_handler", None)
        if reg is not None:
            reg("klippy:shutdown", self._on_shutdown)
        wh = self.printer.lookup_object("webhooks")
        # every endpoint through the catch-all (0.44.0, finding 3): an
        # unexpected error is an error answer, never a Klipper shutdown
        for name in ("run", "stop", "runs", "run_data", "profiles",
                     "settings", "compare", "driver_info", "motors",
                     "stealth_info", "homing_info", "mech_info",
                     "square_lines", "extruder_info", "tower_info",
                     "driver_report", "delete_run"):
            wh.register_endpoint("motioncal/" + name, incsave.wrap_endpoint(
                self.printer, "motioncal/" + name,
                getattr(self, "_ep_" + name)))

    def _on_shutdown(self):
        self.note("Klipper shut down")
        if self.task is not None:
            self.stop_requested = True
            self.stage = "Klipper shut down"

    # -- progress / log ---------------------------------------------------------
    # A sequence ("Everything" with phase recalibration) wraps several runs:
    # the inner runs' begin/end become parts of one task and one progress bar.
    def begin_sequence(self, task, parts):
        self.begin(task)
        self.seq = {"parts": list(parts), "index": -1, "runs": []}

    def end_sequence(self, result, run_id=None):
        self.seq = None
        self.end(result, run_id)

    def begin(self, task):
        seq = getattr(self, "seq", None)
        if seq is not None:
            seq["index"] += 1
            k, n = seq["index"], max(1, len(seq["parts"]))
            self.outer = (k / n, (k + 1) / n)
            self.span = (0., 1.)
            self.frac = self.outer[0]
            self.stage = "%s (part %d of %d)" % (task, k + 1, n)
            self.note("%s started (part %d of %d)" % (task, k + 1, n))
            return
        self.outer = (0., 1.)
        self.task = task
        self.started = time.time()
        self.stage = "starting"
        self.frac = 0.
        self.span = (0., 1.)
        self.stop_requested = False
        self.note("%s started" % task)

    def end(self, result, run_id=None):
        seq = getattr(self, "seq", None)
        if seq is not None:
            seq["runs"].append(run_id)
            self.note("part %d: %s" % (seq["index"] + 1, result))
            self.frac = self.outer[1]
            return
        self.note("%s: %s" % (self.task, result))
        self.last = {"task": self.task, "result": result,
                     "finished": time.time(), "run": run_id}
        self.task = None
        self.stage = ""
        self.frac = None
        self.stop_requested = False

    def note(self, text):
        self.log.append([round(time.time(), 1), str(text)])

    def _outer(self, f):
        a, b = getattr(self, "outer", (0., 1.))
        return float(a + (b - a) * f)

    def set_span(self, lo, hi):
        self.span = (float(lo), float(hi))
        self.frac = self._outer(float(lo))

    def progress(self, frac, stage=None):
        lo, hi = self.span
        self.frac = self._outer(lo + (hi - lo) * max(0., min(1., float(frac))))
        if stage:
            self.stage = str(stage)

    def check_stop(self):
        if self.stop_requested:
            raise Stopped("stopped from the dashboard")

    def get_status(self, eventtime):
        eng = getattr(self.ml.phase, "engine", None)

        def safe(what, default):
            # one part failing must not take the whole status answer with it:
            # the dashboard reads a failed answer as "connection lost"
            try:
                return what()
            except Exception:
                logging.exception("MotionCal: status part failed")
                return default

        st = {"version": self.ml.version, "busy": self.task is not None,
              "task": self.task, "stage": self.stage,
              "progress": None if self.frac is None else round(self.frac, 4),
              "started": self.started, "stopping": bool(self.stop_requested),
              # 0.44.0: by the printer's clock (the browser's may differ)
              "elapsed": (round(max(0., time.time() - self.started), 1)
                          if self.task is not None and self.started else None),
              "disk": safe(self.disk_status, {"free_mb": None, "data_mb": None,
                                              "runs": None, "checked": None}),
              "last": self.last,
              # the "run install.sh once" sentence, when there is one, stays
              # the last line of the Status card's log
              "log": installrev.with_notice(
                  [list(x) for x in self.log],
                  getattr(self.ml, "install_notice", None)),
              "install_notice": (getattr(self.ml, "install_notice", None)
                                 or [None, None])[1],
              "pending": self.pending,
              "recording": getattr(self.ml, "recording", None),
              "service_file": safe(self._service_file, None),
              "phase": safe(lambda: eng.status(), {}) if eng is not None else {},
              "link": (safe(lambda: eng.link_status(), {}) if eng is not None
                       and hasattr(eng, "link_status") else {}),
              "phase_error": self.ml.phase.error,
              "phase_autostart_error": getattr(self.ml.phase,
                                               "autostart_error", None),
              "phase_notes": safe(lambda: sorted(
                  self.ml.phase.store.notes.values()), []),
              "stock_timing": list(getattr(self.ml.phase, "wrapped", [])),
              "chips": [a["name"] for a in
                        ((self.ml.info or {}).get("accelerometers") or [])],
              "chip_default": safe(lambda: (list(
                  getattr(self.ml, "accel_chips", None) or []) or [
                      a["name"] for a in ((self.ml.info or {}).get(
                          "accelerometers") or [])] or [None])[0], None),
              "dashboard": self.dashboard_status,
              "shaper": self._call("shaper_now", {}),
              "shaper_cfg": self._call("shaper_config", {}),
              "shaper_last": self._call("shaper_last", None),
              "cfg_last": self._call("cfg_last", None),
              "waiting": self._call("cfg_pending", None),
              # lines in included files that a save has to move (0.40.1)
              "includes": self._call("cfg_includes", None),
              "sensor_check": self._call("sensor_last", None),
              # needs the printer's configuration, which is read at
              # klippy:ready; a dashboard that is open asks before that
              "sweep_defaults": (self._call("sweep_defaults", {})
                                 if self.ml.info is not None else {})}
        return safe(lambda: _plain(st), {"version": self.ml.version,
                                         "busy": self.task is not None})

    # -- disk space (0.44.0) -------------------------------------------------------
    def disk_status(self):
        now = time.time()
        if self._free is None or now - self._free[1] > FREE_EVERY:
            f = free_mb(self.ml.data_dir)
            self._free = (None if f is None else round(f, 1), now)
        mono = time.monotonic()
        if not self._counting and (self._count_at is None
                                   or mono - self._count_at > COUNT_EVERY):
            self.recount()
        data_mb, nruns = self._count if self._count else (None, None)
        return {"free_mb": self._free[0],
                "data_mb": None if data_mb is None else round(data_mb, 1),
                "runs": nruns, "checked": round(self._free[1], 1)}

    def recount(self):
        """Count the data folder's size in a background thread."""
        if self._counting:
            self._count_at = None       # count again when this one ends
            return
        self._counting = True
        self._count_at = time.monotonic()
        data_dir = self.ml.data_dir

        def work():
            try:
                if os.path.isdir(data_dir):
                    self._count = count_data(data_dir)
            except Exception:
                logging.exception("MotionCal: data folder not counted")
            finally:
                self._counting = False
        threading.Thread(target=work, name="motioncal-count",
                         daemon=True).start()

    def space_refusal(self):
        """The refusal text when there is too little free space for a test
        that records, else None. Looked at fresh."""
        f = free_mb(self.ml.data_dir)
        if f is None:
            logging.warning("MotionCal: free space could not be read")
            return None
        self._free = (round(f, 1), time.time())
        return low_space_text(f) if f < DISK_MIN_MB else None

    def delete_run(self, rid):
        """Delete one run (folder, report, zip). Returns {"deleted", "freed_mb"};
        raises ValueError with the sentence for the user."""
        rid = str(rid or "").strip()
        if not RUN_ID_STRICT.match(rid):
            raise ValueError("MotionCal: \"%s\" is not a run id" % rid[:40])
        if rid in self.live_runs:
            raise ValueError("MotionCal: run %s belongs to the test that is "
                             "running now; delete it when the test has ended"
                             % rid)
        try:
            freed = self._off(delete_run_files, self.ml.data_dir, rid)
        except ValueError as e:
            raise ValueError("MotionCal: %s" % e)
        except OSError as e:
            raise ValueError("MotionCal: run %s could not be deleted "
                             "completely: %s" % (rid, e))
        finally:
            self._free = None
            self.recount()
        self.note("run %s deleted (%.1f MB freed)" % (rid, freed / MB))
        return {"deleted": rid, "freed_mb": round(freed / MB, 1)}

    def _ep_delete_run(self, web_request):
        try:
            out = self.delete_run(web_request.get_str("run"))
        except ValueError as e:
            raise web_request.error(str(e))
        web_request.send(out)

    def _call(self, name, default):
        f = getattr(self.ml, name, None)
        try:
            return f() if f else default
        except Exception:
            logging.exception("MotionCal: %s failed", name)
            return default

    def _busy_reason(self):
        if self.task is not None:
            return "MotionCal is running: %s" % self.task
        if self.pending is not None:
            return "a command is starting"
        if self.ml.gcode.get_mutex().test():
            return "another G-code command is running"
        stats = self.printer.lookup_object("print_stats", None)
        if stats is not None and stats.get_status(self.reactor.monotonic()).get(
                "state") in ("printing", "paused"):
            return "a print is active"
        return None

    def _ep_run(self, web_request):
        name = web_request.get_str("command")
        args = web_request.get_dict("args", {}) or {}
        if name not in COMMANDS:
            raise web_request.error("unknown command %s" % name)
        gcode, allowed, moves = COMMANDS[name]
        parts = [gcode]
        for k, v in args.items():
            k = str(k).upper()
            v = str(v)
            if k not in allowed or not safe_value(k, v):
                raise web_request.error("parameter %s=%s not allowed" % (k, v))
            parts.append(quoted(k, v))
        if moves and name != "home":
            parts.append("CONFIRM=1")
        script = " ".join(parts)
        if (name == "save_pending" and self.pending is not None
                and self.task is None and getattr(self, "after", None) is None):
            # 0.44.0 (M1): "Save and restart" right after a "Use" command that
            # is still starting: the save follows that command when it has
            # gone through, and is dropped (with a note) when it failed
            self.after = script
            self.note("dashboard: %s (after the command before it)" % script)
            web_request.send({"queued": script, "after": self.pending})
            return
        why = self._busy_reason()
        if why:
            raise web_request.error("not started: %s" % why)
        self.pending = script
        self.note("dashboard: " + script)
        self.reactor.register_callback(lambda e: self._run_script(script))
        web_request.send({"queued": script})

    def _run_script(self, script):
        ok = False
        try:
            # 0.44.1: the command line the dashboard itself is running now.
            # It never waited behind a test (_ep_run refuses while anything
            # runs), so the "waited behind" window does not apply to it
            # (exp_stealth.refuse_if_busy); a test that really runs still
            # refuses it.
            self.dashboard_script = script
            self.ml.gcode.run_script(script)
            ok = True
        except Exception as e:
            self.note("error: %s" % (e,))
            try:
                self.ml.gcode.respond_info("MotionCal: %s" % (e,))
            except Exception:
                pass
        finally:
            self.dashboard_script = None
            after, self.after = getattr(self, "after", None), None
            self.pending = None
        if after:
            if ok:
                self.pending = after
                self._run_script(after)
            else:
                self.note("not saved: the command before the save failed; the "
                          "changes still waiting are as they were")

    def _ep_stop(self, web_request):
        if self.task is None:
            raise web_request.error("nothing is running")
        self.stop_requested = True
        self.note("stop requested: finishing the current pass")
        web_request.send({"stopping": True})

    def _config_dir(self):
        cfg = self.printer.get_start_args().get("config_file")
        return os.path.dirname(os.path.abspath(cfg)) if cfg else None

    def _url(self, path):
        return self.store().url(path)

    def _service_file(self):
        """Moonraker URL of the file where the service notes its port, or
        None while there is no such file (no service: the page then makes no
        request that would only fail). Checked at most every 10 s."""
        key, now = self.ml.data_dir, time.monotonic()
        old = getattr(self, "_svc_file", None)
        if old is None or old[0] != key or now - old[2] > 10.:
            path = os.path.join(self.ml.data_dir, rundata.PORT_FILE)
            url = self.store().url(path) if os.path.exists(path) else None
            self._svc_file = old = (key, url, now)
        return old[1]

    def store(self):
        """Saved runs (see rundata). Since 0.30.0 the MotionCal service serves
        the run list and run data to the page; these endpoints remain as the
        way round when the service is not running."""
        st = getattr(self, "_store", None)
        if st is None or st.data_dir != self.ml.data_dir:
            self._store = rundata.RunStore(self.ml.data_dir, self._config_dir())
        return self._store

    def _list_runs(self):
        return self.store().list()

    def _off(self, func, *args):
        """Off Klipper's main loop where the host offers that."""
        offload = getattr(self.ml, "offload", None)
        return offload(func, *args) if offload else func(*args)

    def _ep_runs(self, web_request):
        web_request.send(self._off(self._list_runs))

    BIG_WHILE_MOVING = 300000       # bytes

    def _moving(self):
        """True while the printer is printing or a test is moving it."""
        if self.task is not None:
            return True
        try:
            it = self.printer.lookup_object("idle_timeout", None)
            return it is not None and it.get_status(
                self.printer.get_reactor().monotonic()).get("state") == "Printing"
        except Exception:
            return False

    def _read_run(self, rid):
        return self.store().read(rid)

    def _read_run_without_maps(self, rid):
        return self.store().read(rid, maps=False)

    def _ep_run_data(self, web_request):
        rid = web_request.get_str("run")
        if not runs.is_run_id(rid):
            raise web_request.error("bad run id")
        # Turning one big file into data and sending it on holds Klipper's
        # loop for its length, so a big run is not handed out while the
        # toolhead moves (the service has no such limit).
        size = self.store().size(rid)
        read = self._read_run
        if size > self.BIG_WHILE_MOVING and self._moving():
            # 0.41.0: the sweep maps (pictures, about 13 kB per recorded
            # sweep; an 8-sweep belt run came to 339 kB with them, 187 kB
            # without) are not counted and not sent while the toolhead
            # moves. The page shows the run without them and says why.
            size = self.store().size(rid, maps=False)
            read = self._read_run_without_maps
            if size > self.BIG_WHILE_MOVING:
                raise web_request.error(
                    "run %s is too large to read while the printer is moving "
                    "(%.1f MB); open it when the printer has stopped"
                    % (rid, size / 1e6))
        out = self._off(read, rid)
        if out is None:
            raise web_request.error("run %s not found" % rid)
        web_request.send(out)

    def _ep_profiles(self, web_request):
        store = self.ml.phase.store
        out = {}
        for name in (self.ml.phase.engine.motors if self.ml.phase.engine
                     else []):
            cur = store.load(name)
            prev = store.load(name, prev=True)
            out[name] = {"current": cur.to_dict() if cur else None,
                         "previous": prev.to_dict() if prev else None}
        web_request.send(_plain(out))

    def _ep_driver_info(self, web_request):
        """What saving a driver tune would involve (autotune, files)."""
        name = web_request.get_str("stepper")
        try:
            web_request.send(_plain(self.ml.driver_info(name)))
        except ValueError as e:
            raise web_request.error(str(e))

    def _ep_driver_report(self, web_request):
        """The Drivers tab: what each driver can do, its settings, the
        findings and what MotionCal would set (driver_report.py)."""
        try:
            cool = web_request.get_str("coolstep", "")
            web_request.send(_plain(self.ml.driver_report(
                web_request.get_str("stepper", "") or None,
                None if cool == "" else cool == "1",
                web_request.get_str("hysteresis", "") == "1")))
        except ValueError as e:
            raise web_request.error(str(e))

    def _ep_motors(self, web_request):
        """The motor list, or the check of a typed-in motor (motors.py)."""
        from motioncal import motors
        web_request.send(motors.web(web_request.get_dict("custom", None)))

    def _ep_stealth_info(self, web_request):
        """StealthChop tuning: which motors it can serve, and why not the rest."""
        try:
            web_request.send(_plain(self.ml.stealth_info()))
        except ValueError as e:
            raise web_request.error(str(e))

    def _ep_mech_info(self, web_request):
        """Mechanics tab (0.43.0): what each of its checks can do here."""
        try:
            web_request.send(_plain(self.ml.mech_info()))
        except Exception as e:
            raise web_request.error("%s" % (e,))

    def _ep_square_lines(self, web_request):
        """Skew and size square (0.43.0): the start and end lines typed in its
        dialog, checked and stored where the shaper tower's setup keeps them
        (motioncal/mech/square.py store_lines). G-code text does not fit a
        command's parameters, hence an endpoint of its own."""
        try:
            from .mech import square
            web_request.send(_plain(square.store_lines(
                self.ml, web_request.get_dict("lines", None))))
        except Exception as e:
            raise web_request.error("%s" % (e,))

    def _ep_homing_info(self, web_request):
        """Sensorless homing tuning: which axes it can serve, and why not."""
        try:
            web_request.send(_plain(self.ml.homing_info()))
        except ValueError as e:
            raise web_request.error(str(e))

    def _ep_extruder_info(self, web_request):
        """The extruder tests: what they would run with, and what refuses."""
        try:
            web_request.send(_plain(self.ml.extruder_info()))
        except ValueError as e:
            raise web_request.error(str(e))

    def _ep_tower_info(self, web_request):
        """Shaper comparison tower: what its setup reads from the config. Asked
        by the MotionCal service, which makes the print file (tower_print.py)."""
        try:
            web_request.send(_plain(self.ml.tower_info(
                web_request.get_str("start", "") or None,
                web_request.get_str("end", "") or None)))
        except ValueError as e:
            raise web_request.error(str(e))

    def settings_path(self):
        return os.path.join(self.ml.data_dir, "settings.json")

    def load_settings(self):
        s = dict(DEFAULT_SETTINGS)
        try:
            with open(self.settings_path()) as f:
                got = json.load(f)
            if isinstance(got, dict):       # valid JSON that is no object: ignored
                s.update(got)
        except (OSError, ValueError):
            pass
        return s

    def _ep_settings(self, web_request):
        new = web_request.get_dict("settings", None)
        s = self.load_settings()
        if new is not None:
            for k, v in new.items():
                if k not in SETTING_TYPES:
                    raise web_request.error("unknown setting %s" % k)
                try:
                    v = SETTING_TYPES[k](v)
                except (TypeError, ValueError):
                    raise web_request.error("bad value for %s" % k)
                if isinstance(v, str) and v and not safe_value(k, v):
                    raise web_request.error("bad value for %s" % k)
                if k == "harmonics" and v and not HARMONICS_OK.match(v):
                    raise web_request.error("harmonics must be numbers 1-16 "
                                            "with commas, such as 1,2,4")
                if k == "verify_repeats" and v and not 2 <= v <= 10:
                    raise web_request.error("verify_repeats must be 2 to 10")
                if k == "belt_mode" and v not in ("", "sweep", "pulse"):
                    raise web_request.error("belt_mode must be sweep or pulse")
                if k in ("belt_point_x", "belt_point_y") and v != "":
                    try:
                        float(v)
                    except ValueError:
                        raise web_request.error("%s must be a number" % k)
                if k == "belt_repeats" and v not in ("", "1", "2", "3"):
                    raise web_request.error("belt_repeats must be 1, 2 or 3")
                if k == "shaper_axes" and v not in ("X", "Y", "XY"):
                    raise web_request.error("shaper_axes must be X, Y or XY")
                if k == "sweep_mode" and v not in ("", "pulse", "sweep"):
                    raise web_request.error("sweep_mode must be pulse or sweep")
                if k in SETTING_LIMITS and v:        # 0 = the printer's setting
                    lo, hi = SETTING_LIMITS[k]
                    if not lo <= v <= hi:
                        raise web_request.error("%s must be %g to %g"
                                                % (k, lo, hi))
                s[k] = v
            os.makedirs(self.ml.data_dir, exist_ok=True)
            runs.write_json(self.settings_path(), s)
        web_request.send({"settings": s, "defaults": DEFAULT_SETTINGS})

    def _ep_compare(self, web_request):
        before = web_request.get_str("before")
        after = web_request.get_str("after")
        if not (runs.is_run_id(before) and runs.is_run_id(after)):
            raise web_request.error("bad run id")
        try:
            out = self._off(self.store().compare, before, after)
        except ValueError as e:
            raise web_request.error(str(e))
        web_request.send(out)

    # -- dashboard page --------------------------------------------------------------
    def install(self):
        """Copy the dashboard into the web interface (again after a Mainsail
        or Fluidd update replaced its folder) and add a Mainsail menu entry."""
        if not self.install_dashboard:
            self.dashboard_status = {"installed": [], "note": "disabled"}
            return
        src = os.path.join(os.path.dirname(os.path.dirname(
            os.path.realpath(__file__))), "web", "index.html")
        done, notes = [], []
        try:
            with open(src, "rb") as f:
                page = f.read()
        except OSError as e:
            self.dashboard_status = {"installed": [], "note": str(e)}
            return
        digest = hashlib.sha256(page).hexdigest()[:12]
        from . import migrate
        for root in self.web_roots:
            if not os.path.isfile(os.path.join(root, "index.html")):
                continue
            if migrate.old_page(root):
                notes.append("the old dashboard page in %s was removed" % root)
            dest_dir = os.path.join(root, "motioncal")
            dest = os.path.join(dest_dir, "index.html")
            try:
                if os.path.islink(dest_dir) or os.path.islink(dest):
                    notes.append("%s: link, left alone" % dest)
                    continue
                if os.path.isdir(dest_dir) and os.listdir(dest_dir) and \
                        not os.path.exists(dest):
                    notes.append("%s is used by something else" % dest_dir)
                    continue
                old = None
                if os.path.exists(dest):
                    with open(dest, "rb") as f:
                        old = f.read()
                    if b"MotionCal dashboard" not in old[:300]:
                        notes.append("%s is not MotionCal's" % dest)
                        continue
                if old != page:
                    os.makedirs(dest_dir, exist_ok=True)
                    tmp = dest + ".tmp"
                    with open(tmp, "wb") as f:
                        f.write(page)
                    os.replace(tmp, dest)
                done.append(dest)
            except OSError as e:
                notes.append("%s: %s" % (dest, e))
        cfg = self._config_dir()
        if cfg and any(r.rstrip("/").endswith("mainsail") for r in self.web_roots
                       if os.path.isfile(os.path.join(r, "index.html"))):
            try:
                self._nav(os.path.join(cfg, ".theme", "navi.json"))
            except Exception as e:
                notes.append("menu entry: %s" % e)
        self.dashboard_status = {"installed": done, "notes": notes,
                                 "version": digest}
        if done:
            logging.info("motioncal: dashboard at %s", ", ".join(done))

    # The menu icon is MotionCal's mark (one vibration ringing down to rest)
    # as one filled outline: Mainsail's menu takes a single path, one colour.
    NAV_ICON = "M1.2 10.98L1.06 11.06L0.84 11.28L0.69 11.56L0.61 11.86L0.61 12.17L0.7 12.47L0.86 12.74L1.08 12.96L1.36 13.11L1.66 13.19L2.04 13.18L2.35 13.09L2.71 12.88L2.93 12.68L3.15 12.4L3.34 12.05L3.56 11.51L3.86 10.51L4.48 7.95L4.82 6.75L5.02 7.72L5.21 8.88L6.08 15.01L6.37 16.55L6.61 17.56L6.8 18.14L6.93 18.49L7.16 18.92L7.34 19.17L7.58 19.41L7.82 19.58L7.92 19.64L8.39 19.78L8.86 19.78L9.24 19.67L9.57 19.49L9.82 19.27L10.02 19.04L10.23 18.72L10.45 18.28L10.62 17.84L10.78 17.31L11.05 16.16L11.9 11.23L12.5 13.93L12.73 14.67L12.95 15.2L13.2 15.63L13.54 16L13.85 16.21L14.14 16.33L14.39 16.38L14.76 16.39L15.01 16.35L15.24 16.28L15.65 16.06L15.9 15.84L16.08 15.64L16.37 15.2L16.62 14.62L16.82 14.03L17.14 12.83L17.42 13.19L17.75 13.47L18.12 13.67L18.45 13.77L18.8 13.8L22.2 13.8L22.51 13.76L22.8 13.64L23.05 13.45L23.24 13.2L23.36 12.91L23.4 12.6L23.36 12.29L23.24 12L23.05 11.75L22.8 11.56L22.51 11.44L22.2 11.4L19.08 11.4L18.84 10.99L18.64 10.7L18.4 10.42L18.17 10.22L17.9 10.05L17.57 9.9L17.29 9.83L16.94 9.8L16.54 9.84L16.23 9.95L15.89 10.15L15.55 10.49L15.32 10.84L15.09 11.35L14.91 11.9L14.68 12.73L14.29 10.9L14.02 9.86L13.76 9.09L13.47 8.48L13.28 8.19L13.04 7.93L12.84 7.75L12.6 7.6L12.32 7.48L12.01 7.41L11.54 7.43L11.13 7.55L10.81 7.76L10.57 7.98L10.39 8.22L10.25 8.45L10.11 8.74L9.95 9.15L9.72 9.95L9.49 11.06L8.91 14.51L8.67 15.82L8.33 13.8L7.52 8.09L7.23 6.55L6.99 5.54L6.8 4.96L6.67 4.61L6.44 4.18L6.26 3.93L6.02 3.69L5.78 3.52L5.68 3.46L5.21 3.32L4.89 3.31L4.56 3.36L4.27 3.46L4.01 3.6L3.8 3.75L3.52 4.02L3.32 4.29L3.09 4.67L2.73 5.47L2.42 6.39L2.16 7.36L1.54 9.89L1.34 10.59Z"
    # icons earlier builds wrote; an entry still carrying one is ours to update
    OLD_ICONS = ("M3 13h4l2-6 3 10 3-7 2 3h4v2h-5l-1-1-3 7-3-10-1 4H3z",
                 # the M of 0.6.20 (the plugin was then called MotionLab)
                 "M4.3 10.43L6.41 13.7L6.61 13.95L6.88 14.14L7.18 14.26L7.5 14.3L7.82 14.26L8.12 14.14L8.39 13.95L8.59 13.7L10.7 10.43L10.7 18.5L10.74 18.81L10.85 19.11L11.03 19.37L11.27 19.58L11.56 19.72L11.86 19.79L12.18 19.79L12.6 19.68L13 19.45L13.24 19.23L13.42 19.01L13.71 18.52L14 17.73L14.24 16.83L14.56 15.42L14.75 16.04L14.95 16.55L15.12 16.9L15.36 17.26L15.59 17.51L15.97 17.78L16.34 17.94L16.67 17.99L16.96 17.99L17.36 17.92L17.66 17.8L18.03 17.56L18.31 17.28L18.56 16.94L18.77 16.56L18.98 16.02L19.36 16.3L19.83 16.5L20.08 16.56L20.38 16.6L20.8 16.57L21.11 16.45L21.39 16.25L21.61 15.98L21.74 15.68L21.8 15.34L21.77 15L21.65 14.69L21.45 14.41L21.18 14.19L20.88 14.06L20.68 14.02L20.4 13.64L20.15 13.38L19.91 13.18L19.58 12.99L19.13 12.84L18.74 12.8L18.34 12.84L18.03 12.94L17.67 13.14L17.37 13.41L17.12 13.75L16.91 14.14L16.61 13.14L16.31 12.44L16.14 12.16L15.95 11.9L15.7 11.66L15.49 11.5L15.24 11.36L14.94 11.26L14.62 11.21L14.33 11.21L13.85 11.34L13.52 11.52L13.3 11.7L13.3 6L13.26 5.67L13.13 5.36L12.93 5.09L12.67 4.89L12.37 4.75L12.04 4.7L11.71 4.73L11.39 4.85L11.12 5.04L10.91 5.3L7.5 10.6L4.09 5.3L3.88 5.04L3.61 4.85L3.29 4.73L2.96 4.7L2.63 4.75L2.33 4.89L2.07 5.09L1.87 5.36L1.74 5.67L1.7 6L1.7 18.5L1.74 18.84L1.87 19.15L2.08 19.42L2.35 19.63L2.66 19.76L3 19.8L3.34 19.76L3.65 19.63L3.92 19.42L4.13 19.15L4.26 18.84L4.3 18.5Z")
    NAV = {"title": "MotionCal", "href": "/motioncal/", "target": "_self",
           "position": 26, "icon": NAV_ICON}

    def _nav(self, path):
        items = []
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig") as f:
                items = json.load(f)
            if not isinstance(items, list):
                raise ValueError("navi.json is not a list")
        from . import migrate
        renamed = migrate.nav_entries(items, self.NAV, self.OLD_ICONS)
        mine = [x for x in items
                if isinstance(x, dict) and x.get("href") == self.NAV["href"]]
        if renamed:
            # the old entry became the new one; drop a second copy if both
            # were there
            seen = False
            for x in list(items):
                if isinstance(x, dict) and x.get("href") == self.NAV["href"]:
                    if seen:
                        items.remove(x)
                    seen = True
        elif mine:
            # already in the menu: only replace an icon MotionCal itself put
            # there; a title, position or icon the user changed is theirs
            stale = [x for x in mine if x.get("icon") in self.OLD_ICONS]
            if not stale:
                return
            for x in stale:
                x["icon"] = self.NAV_ICON
        else:
            items.append(dict(self.NAV))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path) and not mine:
            shutil.copy(path, path + ".before-motioncal")
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, path)


_plain = rundata.plain
