# MotionCal - shaper comparison tower (print generator)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Turns the standard ringing tower model into one vase-mode print whose
bands can each use a different input shaper. First printed on a real printer
with 0.40.1 (2026-12-22).

Interface (fixed for 0.40.1):

    build(stl_path, opts) -> {"gcode": str, "summary": dict}
    TowerError               plain-words reason; safe to show to the user

The model itself is not part of MotionCal: it is read from the printer's
own Klipper folder (docs/prints/ringing_tower.stl). This package only
reads it, cuts it into layers and writes the moves. It never writes
temperatures, shaper commands or macro calls: those arrive as ready lines
in `start`, `end`, `band_start` and `after_first_layer`.

No Klipper imports and no file writes: safe to call from the service.
"""
from .errors import TowerError
from .options import check
from .stl import read_stl


def build(stl_path, opts):
    from .plan import build_print
    o = check(opts)
    tris = read_stl(stl_path)
    gcode, summary = build_print(tris, o)
    return {"gcode": gcode, "summary": summary}


__all__ = ["build", "TowerError", "check", "read_stl"]
