"""Test-only: the skew and size square on the mock printer (0.43.0).

mock_mech.py calls `info(data)` for the dashboard's mech_info request and
`handle(script, data, applied)` for the MOTIONCAL_SQUARE_ commands. Nothing
here is worked out by hand: the commands are MotionCal's own
(motioncal/mech/square.py), run against a pretend Klipper that has only what
they touch: a skew correction that takes SET_SKEW and SKEW_PROFILE the way
Klipper's does, a G-code folder, and the config of test/web/mock_tower.py
(a 350 mm CoreXY with PRINT_START and PRINT_END macros).

Which printer the mock pretends to be:
  MOCK_SQUARE=nosection   printer.cfg has no [skew_correction] section
  MOCK_SQUARE=loaded      a stored profile "my_skew" that PRINT_START loads,
                          in force now
The mode can also be set while the mock runs: `set_mode(data, mode)` writes it
into the data folder, where it is read on every request.

This file may be distributed under the terms of the GNU GPLv3 license."""
import math
import os
import shlex
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from motioncal import cfgsave               # noqa: E402
from motioncal.mech import square as sq     # noqa: E402
import mock_tower                           # noqa: E402

MODE = os.environ.get("MOCK_SQUARE", "")
MODE_FILE = "mock_square_mode.txt"
OLD = 0.004363                  # the stored profile of "loaded": 0.25 degrees


def mode_of(data):
    try:
        with open(os.path.join(data, MODE_FILE)) as f:
            return f.read().strip()
    except (OSError, TypeError):
        return MODE


def set_mode(data, mode):
    path = os.path.join(data, MODE_FILE)
    if mode is None:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    with open(path, "w") as f:
        f.write(mode)


class Skew:
    """What MotionCal reads and sets of Klipper's skew correction."""

    def __init__(self):
        self.xy_factor = self.xz_factor = self.yz_factor = 0.
        self.skew_profiles = {}
        self.current_profile_name = ""

    def get_status(self, eventtime):
        return {"current_profile_name": self.current_profile_name}

    def command(self, kv, name):
        if name == "SET_SKEW":
            if kv.get("CLEAR") == "1":
                self.xy_factor = self.xz_factor = self.yz_factor = 0.
                return
            for plane in ("XY", "XZ", "YZ"):
                if plane in kv:
                    ac, bd, ad = [float(v) for v in kv[plane].split(",")]
                    # the same answer as Klipper's own function gives
                    # (tests/test_mech_square.py compares the two)
                    setattr(self, plane.lower() + "_factor",
                            sq.skew_from_lengths(ac, bd, ad)["factor"])
        elif name == "SKEW_PROFILE":
            if "SAVE" in kv:
                self.skew_profiles[kv["SAVE"]] = {
                    "xy_skew": self.xy_factor, "xz_skew": self.xz_factor,
                    "yz_skew": self.yz_factor}
            elif "REMOVE" in kv:
                self.skew_profiles.pop(kv["REMOVE"], None)
            elif "LOAD" in kv and kv["LOAD"] in self.skew_profiles:
                p = self.skew_profiles[kv["LOAD"]]
                self.current_profile_name = kv["LOAD"]
                self.xy_factor, self.xz_factor, self.yz_factor = (
                    p["xy_skew"], p["xz_skew"], p["yz_skew"])


class Gcmd:
    def __init__(self, script):
        parts = shlex.split(script)
        self.kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        self.said = []

    error = Exception

    def get(self, name, default=None):
        return self.kv.get(name, default)

    def get_int(self, name, default=None, **kw):
        v = self.kv.get(name)
        return default if v is None else int(v)

    def get_float(self, name, default=None, minval=None, maxval=None, **kw):
        v = self.kv.get(name)
        if v is None:
            return default
        v = float(v)
        if (minval is not None and v < minval) or (maxval is not None and v > maxval):
            raise Exception("%s is out of range" % name)
        return v

    def respond_info(self, text):
        self.said.append(text)


class Reactor:
    def monotonic(self):
        return time.monotonic()


class Printer:
    def __init__(self, ml):
        self.ml = ml

    def lookup_object(self, name, default=None):
        if name == "skew_correction":
            return self.ml.skew
        if name == "configfile":
            return self.ml
        return default


class ML:
    """The part of MotionCal's Klipper object the square's commands use."""

    def __init__(self, data):
        self.data_dir = data
        self.skew = Skew()
        self.printer, self.reactor, self.gcode = Printer(self), Reactor(), self
        self.settings = dict(mock_tower.RAW)
        self.info = {"kinematics": "corexy"}        # as mock_tower.py says
        self.said = []
        self.mode = None

    def set_mode(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        self.skew = None if mode == "nosection" else Skew()
        self.settings = dict(mock_tower.RAW)
        if mode == "loaded":
            self.skew.skew_profiles["my_skew"] = {"xy_skew": OLD, "xz_skew": 0.,
                                                  "yz_skew": 0.}
            self.skew.command({"LOAD": "my_skew"}, "SKEW_PROFILE")
            start = dict(self.settings["gcode_macro PRINT_START"])
            start["gcode"] += "\n        SKEW_PROFILE LOAD=my_skew"
            self.settings["gcode_macro PRINT_START"] = start

    # -- what the commands call
    def _apply_guard(self, gcmd):
        pass

    def _msg(self, gcmd, text):
        self.said.append(text)

    def set(self, section, option, value):      # the configfile
        pass

    def run_script_from_command(self, script):
        parts = shlex.split(script)
        name, kv = parts[0], dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        if name in ("SET_SKEW", "SKEW_PROFILE"):
            if self.skew is None:
                raise Exception('Unknown command:"%s"' % name)
            return self.skew.command(kv, name)
        if name == "SAVE_CONFIG":
            want = (cfgsave.load(self.data_dir) or {}).get("want") or {}

            def restart():
                time.sleep(2.5)
                cfgsave.finish(self.data_dir, cfgsave.load(self.data_dir),
                               cfgsave.SAVED, now=want)
            threading.Thread(target=restart, daemon=True).start()
            return None
        if name.startswith("MOTIONCAL_SQUARE_"):
            return handle(script, self.data_dir, [])
        raise Exception("the mock has no command %s" % name)

    run_script = run_script_from_command


_ml = {}


def mock_of(data):
    ml = _ml.get(data)
    if ml is None:
        ml = _ml[data] = ML(data)
    ml.set_mode(mode_of(data))
    return ml


def _kinfo(ml):
    return mock_tower.info({}, ml.data_dir)


sq._kinfo = _kinfo


def info(data):
    ml = mock_of(data)
    # a save restarts Klipper, and Klipper starts without skew correction:
    # the profile is stored, nothing is loaded
    rec = cfgsave.load(data) or {}
    if rec.get("state") == cfgsave.SAVED and rec.get("done") != getattr(ml, "seen", None) \
            and any(str(sec).startswith("skew_correction ") for sec in rec.get("want") or {}):
        ml.seen = rec.get("done")
        if ml.skew is not None:
            ml.skew.command({"CLEAR": "1"}, "SET_SKEW")
    return sq.info(ml)


COMMANDS = {"MOTIONCAL_" + name: fn for name, fn, _help in sq.COMMANDS}


def handle(script, data, applied):
    name = script.split()[0]
    fn = COMMANDS.get(name)
    if fn is None:
        return None
    applied.append(script)
    ml = mock_of(data)
    fn(ml, Gcmd(script))
    return True


def printed(data, how="ended", check=False, factors=None):
    """Note a print of the file as MOTIONCAL_SQUARE_BEGIN and _END would.
    factors: the skew in force when the piece started ([xy, xz, yz])."""
    f = [float(v) for v in (factors or [0., 0., 0.])]
    on = any(abs(v) > 1e-12 for v in f)
    now = time.time()
    sq.update(data, **{"print": {
        "began": now, "ended": now, "how": how, "restored": None if check else True,
        "saved": None if check or not on else f, "kept": f if check and on else None,
        "problems": []}})


def started(data):
    """Note that a print of the file began, and nothing more: what is left
    when Klipper is stopped or restarted in the middle of it."""
    sq.update(data, **{"print": {
        "began": time.time(), "ended": None, "how": None, "restored": None,
        "saved": [0., 0., 0.], "kept": None, "problems": []}})


def degrees(factor):
    return math.degrees(math.atan(factor))
