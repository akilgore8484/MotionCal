"""0.40.1: the mock printer's part for "a setting an included file already
sets". Only active when MOCK_INCLUDES is set (edit / blocked); without it
the mock printer answers as before and no other test sees a difference.

It writes a small real config (printer.cfg plus two included files) into the
mock printer's config folder and uses MotionCal's real code on it: the same
plan (motioncal/cfgsave.py), the same consent check, the same sentences and
the same change to the file that the Klipper module makes at a save.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import os
import threading
import time

from motioncal import cfgsave, incsave

MODE = os.environ.get("MOCK_INCLUDES", "")


class _Ml:
    """What incsave.IncludeSaver needs of the Klipper module."""
    settings = {}

    def __init__(self, printer, data):
        self.printer, self.data_dir = printer, data

    def _driver_of(self, name):
        return "tmc2240 " + name, None

    def _settings_now(self):
        return {}

    def _live_driver(self, fields, sec):
        return {}


_saver = None


def setup(config, printer, data):
    """Write the config files and return the status function, or None."""
    global _saver
    if not MODE:
        return None
    os.makedirs(os.path.join(config, "boards"), exist_ok=True)
    includes = "[include limits.cfg]\n[include boards/nitehawk-36.cfg]\n"
    if MODE == "blocked":
        includes += "[include extra.cfg]\n"
        with open(os.path.join(config, "extra.cfg"), "w") as f:
            f.write("[printer]\nmax_accel: 7000\n")
    with open(os.path.join(config, "printer.cfg"), "w") as f:
        f.write(includes + "[printer]\nkinematics: corexy\nmax_velocity: 400\n")
    with open(os.path.join(config, "limits.cfg"), "w") as f:
        f.write("# limits kept apart\n[printer]\nmax_accel: 12000   # tuned by hand\n")
    with open(os.path.join(config, "boards", "nitehawk-36.cfg"), "w") as f:
        f.write("[tmc2209 extruder]\nuart_pin: nhk:gpio0\ninterpolate: true\n"
                "run_current: 0.85\nsense_resistor: 0.100\n")
    _saver = incsave.IncludeSaver(_Ml(printer, data))
    _saver.check_every = 0.2
    return _saver.status


def seen():
    if _saver is not None:
        _saver.seen()


def save(kv, items, data):
    """MOTIONCAL_SAVE_PENDING's part: refuse like the real command (with the
    record the dashboard reads), or change the included file. Returns the
    notes for the record of the save."""
    if _saver is None:
        return []
    try:
        edits = _saver.check_items(items, kv.get("INCLUDES"))
    except ValueError as e:
        cfgsave.finish(data, cfgsave.begin(data, "batch", kv.get("REQ", ""), {}, True,
                                           "; ".join(i["title"] for i in items)),
                       cfgsave.FAILED, (), "%s. Nothing was saved; the changes are still "
                       "in use and still waiting." % (str(e)[:1].upper() + str(e)[1:]))
        raise Exception("MotionCal: %s; nothing saved" % e)
    only = {}
    for e in edits:
        only.setdefault(e["section"], {})[e["option"]] = e["value"]
    done = cfgsave.include_apply(
        _saver.main(), only, _saver.backups(),
        intent=lambda entries: cfgsave.includes_note(data, entries, "saving",
                                                     kv.get("REQ", "")))
    _saver._asked = None

    def restarted():                # every save ends in a restart
        time.sleep(2.5)
        _saver.after_restart()
        _saver._status = None
    threading.Thread(target=restarted, daemon=True).start()
    return cfgsave.done_text(done)
