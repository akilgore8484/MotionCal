# MotionCal - shaper comparison tower: checking the print settings
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Checks the settings handed to `build` and fills in the defaults.

Every setting is checked here, so the rest of the generator can trust the
numbers. A setting that is missing where it is needed, of the wrong kind,
or outside the range that makes a sound print gives a TowerError that says
which one and why.
"""
import math

from .errors import TowerError

MODEL_HEIGHT = 60.0          # mm, the standard ringing tower
MIN_BAND = 6.0               # mm, shortest band that can still be judged

# name: (default, lowest, highest, what it is)
_NUMBERS = {
    "layer_height": (0.2, 0.08, 1.0, "the layer height"),
    "speed": (100., 10., 1000., "the wall speed"),
    "first_speed": (30., 5., 200., "the first-layer speed"),
    "travel_speed": (150., 10., 1000., "the travel speed"),
    "brim": (5., 0., 20., "the brim width"),
    "ref_height": (6., 0., 30., "the height of the reference band"),
    "flow": (1., 0.5, 1.5, "the flow factor"),
    "fan": (1., 0., 1., "the part-cooling fan setting"),
    # not in the 0.40.1 list of settings, optional, with safe defaults:
    "base_height": (1., 0., 3., "the height of the solid base"),
    "margin": (2., 0., 20., "the distance kept from the bed limits"),
    "retract": (0.5, 0., 8., "the retraction length"),
    "retract_speed": (30., 5., 120., "the retraction speed"),
    "corner_speed": (5., 0.1, 100., "the square corner velocity"),
}
_KNOWN = set(_NUMBERS) | {
    "bed", "nozzle", "filament", "line_width", "bands", "ticks", "start",
    "end", "band_start", "after_first_layer", "z_max", "accel",
    "object_end"}


MAX_BED = 10000.0            # mm; anything beyond is a mistake, not a bed
# the generator's limits that depend on the nozzle, named so that the
# service's own check (tower_print.check_request) uses the same (0.44.1)
LAYER_PER_NOZZLE = 0.8       # layer height at most this part of the nozzle
LINE_RATIO = (0.9, 1.75)     # line width as parts of the nozzle
LINE_PER_LAYER = 1.1         # line width at least this many layer heights
NOZZLE_RANGE = (0.2, 1.2)
FILAMENT_RANGE = (1.0, 3.5)


def limits():
    """Every range check_request needs, from the tables above."""
    return {"layer_height": _NUMBERS["layer_height"][1:3],
            "speed": _NUMBERS["speed"][1:3],
            "layer_per_nozzle": LAYER_PER_NOZZLE, "line_ratio": LINE_RATIO,
            "line_per_layer": LINE_PER_LAYER, "nozzle": NOZZLE_RANGE,
            "filament": FILAMENT_RANGE}


def _cap(text):
    return text[:1].upper() + text[1:]


def _number(opts, name, what, lo, hi, default=None):
    v = opts.get(name)
    if v is None:
        v = default
    if v is None:
        raise TowerError("The tower print needs %s (%s)." % (what, name))
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise TowerError("%s (%s) must be a number, not %r."
                         % (_cap(what), name, v))
    try:
        v = float(v)
    except OverflowError:
        v = float("inf")
    if not math.isfinite(v):
        raise TowerError("%s (%s) is not a valid number."
                         % (_cap(what), name))
    if (lo is not None and v < lo - 1e-12) or (hi is not None and v > hi + 1e-12):
        raise TowerError("%s (%s) is %g; it has to be between %g and %g."
                         % (_cap(what), name, v, lo, hi))
    return v


def _lines(opts, name, required=False):
    v = opts.get(name)
    if v is None:
        if required:
            raise TowerError("The tower print needs its %s lines (%s)."
                             % (name.replace("_", " "), name))
        return []
    if isinstance(v, str) or not isinstance(v, (list, tuple)):
        raise TowerError("%s must be a list of G-code lines." % name)
    out = []
    for item in v:
        if not isinstance(item, str):
            raise TowerError("%s must hold text lines only, not %r."
                             % (name, item))
        # every kind of line end splits (a lone carriage return too)
        for line in item.splitlines() or [""]:
            if any(ord(ch) < 32 and ch != "\t" for ch in line) or "\x7f" in line:
                raise TowerError("A line in %s holds a control character "
                                 "that does not belong in G-code: %r"
                                 % (name, line))
            if line.lstrip().upper().startswith("; MOTIONCAL BAND"):
                raise TowerError("A line in %s looks like one of the band "
                                 "marks the tower file writes itself: %r"
                                 % (name, line))
            out.append(line.rstrip())
    return out


def _span(bed, axis):
    v = bed.get(axis) if isinstance(bed, dict) else None
    if (not isinstance(v, (list, tuple)) or len(v) != 2
            or any(isinstance(n, bool) or not isinstance(n, (int, float))
                   for n in v)):
        raise TowerError("The bed size (bed) must give the lowest and "
                         "highest %s position." % axis.upper())
    try:
        lo, hi = float(v[0]), float(v[1])
    except OverflowError:
        lo = hi = float("inf")
    if (not (math.isfinite(lo) and math.isfinite(hi)) or hi <= lo
            or abs(lo) > MAX_BED or abs(hi) > MAX_BED):
        raise TowerError("The bed's %s range %r is not valid."
                         % (axis.upper(), list(v)))
    return lo, hi


def check(opts):
    """A complete, checked copy of the settings."""
    if not isinstance(opts, dict):
        raise TowerError("The tower print settings must be given as a set "
                         "of named values.")
    unknown = sorted(str(k) for k in opts if k not in _KNOWN)
    if unknown:
        raise TowerError("Unknown tower print setting: %s."
                         % ", ".join(unknown))
    o = {}
    if "bed" not in opts:
        raise TowerError("The tower print needs the bed size (bed).")
    o["bed"] = {"x": _span(opts["bed"], "x"), "y": _span(opts["bed"], "y")}
    o["nozzle"] = _number(opts, "nozzle", "the nozzle diameter", *NOZZLE_RANGE)
    o["filament"] = _number(opts, "filament", "the filament diameter",
                            *FILAMENT_RANGE)
    for name, (default, lo, hi, what) in _NUMBERS.items():
        o[name] = _number(opts, name, what, lo, hi, default)
    nz = o["nozzle"]
    if o["layer_height"] > LAYER_PER_NOZZLE * nz + 1e-9:
        raise TowerError("The layer height %g mm is too tall for a %g mm "
                         "nozzle (at most %g mm)."
                         % (o["layer_height"], nz, round(LAYER_PER_NOZZLE * nz, 3)))
    o["line_width"] = _number(opts, "line_width", "the line width",
                              LINE_RATIO[0] * nz, LINE_RATIO[1] * nz, 1.125 * nz)
    if o["line_width"] < LINE_PER_LAYER * o["layer_height"]:
        raise TowerError("The line width %g mm is too narrow for a layer "
                         "height of %g mm."
                         % (o["line_width"], o["layer_height"]))
    bands = opts.get("bands")
    if isinstance(bands, bool) or not isinstance(bands, int) or not 1 <= bands <= 3:
        raise TowerError("The number of shaper bands (bands) must be 1, 2 "
                         "or 3, not %r." % (bands,))
    o["bands"] = bands
    ticks = opts.get("ticks", True)
    if not isinstance(ticks, bool):
        raise TowerError("The band ticks setting (ticks) must be on or off.")
    o["ticks"] = ticks
    o["start"] = _lines(opts, "start")
    o["end"] = _lines(opts, "end")
    o["after_first_layer"] = _lines(opts, "after_first_layer")
    # 0.44.1: written right after the last printed line, before the final
    # retract and lift (EXCLUDE_OBJECT_END: an excluded object would drop
    # the lift too, and the end lines would start at the top of the wall)
    o["object_end"] = _lines(opts, "object_end")
    bs = opts.get("band_start")
    if bs is None:
        bs = [[] for _ in range(bands + 1)]
    if isinstance(bs, str) or not isinstance(bs, (list, tuple)) or len(bs) != bands + 1:
        raise TowerError("band_start must hold %d lists of lines: one for "
                         "the reference band and one for each of the %d "
                         "shaper band(s)." % (bands + 1, bands))
    o["band_start"] = [_lines({"band_start": b}, "band_start") for b in bs]
    z_max = opts.get("z_max")
    o["z_max"] = None if z_max is None else _number(
        opts, "z_max", "the highest Z position", 1., 5000.)
    accel = opts.get("accel")
    o["accel"] = None if accel is None else _number(
        opts, "accel", "the acceleration used for the time estimate",
        100., 1000000.)
    h = o["layer_height"]
    if o["base_height"] > 0 and o["base_height"] < h:
        o["base_height"] = h
    room = MODEL_HEIGHT - o["ref_height"]
    if room / bands < MIN_BAND - 1e-9:
        raise TowerError("The reference band of %g mm leaves less than "
                         "%g mm for each shaper band." % (o["ref_height"], MIN_BAND))
    if o["ref_height"] < o["base_height"] + 1. - 1e-9:
        raise TowerError("The reference band (%g mm) has to be at least "
                         "1 mm taller than the solid base (%g mm)."
                         % (o["ref_height"], o["base_height"]))
    if o["z_max"] is not None and o["z_max"] < MODEL_HEIGHT - 1e-9:
        raise TowerError("The printer's Z travel (%g mm) is lower than the "
                         "tower (%g mm)." % (o["z_max"], MODEL_HEIGHT))
    return o
