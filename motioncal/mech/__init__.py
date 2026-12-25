# MotionCal - the Mechanics tab: checks of the printer's mechanics
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""The Mechanics tab (0.43.0): four checks, one module each.

  drag    rail drag map: the motor load along each axis (drag.py)
  steps   lost-steps check: home again and compare (steps.py)
  square  skew and size from one printed square (square.py)
  zlash   Z backlash, measured with the probe (zlash.py)

Every module has the same outside:

  COMMANDS          ((NAME, handler(ml, gcmd), help text), ...); NAME without
                    the MOTIONCAL_ prefix. Registered by klippy_extras/motioncal.py.
  info(ml)          what the dashboard needs before a test: can it run here,
                    and if not, why (plain dict, JSON-safe).
  run(ml, gcmd, run_dir, center, meta)
                    the test itself, as one test of a run (modules in TESTS).
                    Raises MechError with a message for the user.
  analyze(run_dir, meta)
                    the result for results.json ("experimental" -> test name).
  summary_lines(res)
                    the one-line results for History, the report and the console.

`ml` is the MotionCal object of klippy_extras/motioncal.py.
"""
import importlib

MODULES = ("drag", "steps", "square", "zlash")
# the name of a test inside a run -> its module
TESTS = {"drag": "drag", "stepcheck": "steps", "zlash": "zlash"}


class MechError(Exception):
    pass


def _mod(name):
    return importlib.import_module("." + name, __name__)


def commands():
    out = []
    for m in MODULES:
        out.extend(getattr(_mod(m), "COMMANDS", ()))
    return out


def run(ml, test, gcmd, run_dir, center, meta):
    return _mod(TESTS[test]).run(ml, gcmd, run_dir, center, meta)


def analyze(test, run_dir, meta):
    return _mod(TESTS[test]).analyze(run_dir, meta)


def summary_lines(exp):
    lines = []
    for test in sorted(TESTS):
        res = (exp or {}).get(test)
        if res:
            lines.extend(_mod(TESTS[test]).summary_lines(res))
    return lines


def info(ml):
    out = {}
    for m in MODULES:
        try:
            out[m] = _mod(m).info(ml)
        except Exception as e:
            out[m] = {"available": False, "why": "%s" % (e,)}
    return out
