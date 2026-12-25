"""Test-only: the Mechanics tab side of the mock printer (0.43.0).

mock_moonraker.py calls `info(data)` for the dashboard's mech_info request and
`handle(script, data, applied)` for every MOTIONCAL_ command it does not know.
Each check has a file of its own beside this one, mock_mech_<name>.py, with
the same two functions; `handle` returns None for a command that is not its
own. A check without such a file is reported as not available."""
import importlib

MODULES = ("drag", "steps", "square", "zlash")


def _mod(name):
    try:
        return importlib.import_module("mock_mech_" + name)
    except ImportError:
        return None


def info(data):
    out = {}
    for m in MODULES:
        mod = _mod(m)
        out[m] = mod.info(data) if mod else {"available": False, "why": "not in the mock"}
    return out


def handle(script, data, applied):
    for m in MODULES:
        mod = _mod(m)
        if mod is not None:
            r = mod.handle(script, data, applied)
            if r is not None:
                return r
    return None
