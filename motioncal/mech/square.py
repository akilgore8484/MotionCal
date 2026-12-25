# MotionCal - Mechanics tab: skew and size from one printed square
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Skew and size from one printed square (0.43.0). See motioncal/mech/__init__.py
for the outside every module of the Mechanics tab has.

What the user does: MotionCal writes a print file for a flat square frame,
the user prints it, lets it cool, measures it with calipers and types the
numbers in. MotionCal then says how far out of square X and Y are, sets
Klipper's own skew correction from the numbers when asked, and reports how
far off the sizes along X and Y are (reported only, nothing is changed).

The test piece (all of it laid out here, written as G-code paths, no model
file): a square frame with the four outer corners cut off at 45 degrees, so
that caliper jaws sit flat on them, two diagonal bars that keep the frame
from being squeezed out of shape by the calipers, and raised dashes on the
top that number the corners: A one dash, B two, C three, D four.

            D ------------------ C          Y
            | \\              / |          ^
            |   \\          /   |          |
            |     \\      /     |          +---> X
            |       \\  /       |
            |       /  \\       |      A is the corner toward X min, Y min
            |     /      \\     |      (the front left on most printers),
            |   /          \\   |      as Klipper's skew correction names
            | /              \\ |      them: diagonals AC and BD, side AD.
            A ------------------ B

The maths (ours, from the geometry of a parallelogram). The printer draws
the square as a parallelogram: its sides along X keep their direction, its
sides along Y lean by the skew angle d. For a parallelogram with sides p
(A to B) and q (A to D) and the angle f between them at A:

    AC^2 = p^2 + q^2 + 2 p q cos f        BD^2 = p^2 + q^2 - 2 p q cos f

so   p = sqrt((AC^2 + BD^2) / 2 - q^2),   cos f = (AC^2 - BD^2) / (4 p q),
and the skew is d = 90 degrees - f. Klipper's skew factor is tan d.

The diagonals are measured between the flat faces of the cut corners, not
between sharp corners. With the corners cut by c (measured along each
side) the two flats of a diagonal are parallel lines, and the distance
between them is exactly the diagonal of a parallelogram with the same angle
whose sides are shorter by c. So the side that belongs to the measured
diagonals is AD - c, and that is the third length MotionCal uses and hands
to SET_SKEW.

Sizes: the outer and the inner width of the frame are measured along X and
along Y. A wall that came out too wide makes the outer width larger and the
inner width smaller by the same amount, so (outer + inner) / 2, the distance
between the middles of the two walls, does not depend on the wall width.

The print runs without skew correction: MOTIONCAL_SQUARE_BEGIN, written into
the file after the start lines, remembers the skew in force and clears it;
MOTIONCAL_SQUARE_END puts it back, and so does MotionCal when the print is
cancelled, fails or is reset (PrintGuard).
"""
import json
import logging
import math
import os
import re
import time

from . import MechError

FILE_NAME = "MotionCal_square.gcode"
OBJECT_NAME = "MotionCal_square"
STORE = "square.json"            # in the data folder: file, results, last try
KEEP = 20                        # results kept
DEFAULT_SIZE = 100.0             # mm, outer side
MIN_SIZE, MAX_SIZE = 50.0, 250.0
WALL = 5.0                       # mm, the frame's wall (rounded to whole lines)
BAR = 2.5                        # mm, a diagonal bar (rounded to whole lines)
HEIGHT = 2.0                     # mm, the frame
TICK_LAYERS = 2                  # the corner dashes stand this many layers proud
FOOT = 0.15                      # mm the first layer's faces are drawn inward
BED_EDGE = 15.0                  # mm kept free around the piece
FACE_SPEED = 40.0                # mm/s, the lines whose faces are measured
FILL_SPEED = 80.0                # mm/s, everything else above layer 1
# 0.44.1: the tower's rule of thumb (tower/plan.py FLOW_HINT, mm3/s) for what
# a standard hotend melts; only a warning is worded from it
FLOW_HINT = 12.0
FLOW_WORDS = ("The fill lines ask for %.0f mm3 of plastic per second (at %s "
              "mm/s). That is more than many standard hotends melt (about %g "
              "mm3/s); a hotend that cannot keep up leaves thin walls, which "
              "spoil the measurement. A high-flow hotend handles it.")


def square_flow(geo, vmax=None):
    """mm3/s of the fastest printed lines (FILL_SPEED, held to max_velocity)."""
    from ..tower.gcode import bead_area
    speed = FILL_SPEED if not vmax else min(FILL_SPEED, float(vmax))
    return bead_area(geo["line_width"], geo["layer_height"]) * speed
PROFILE = "motioncal"            # the default name of the skew profile
PROFILE_OK = re.compile(r"[A-Za-z0-9_.\-]{1,40}")    # used with fullmatch
ACCEL = 3000.0                   # mm/s2, the most this print accelerates with
FAR = 0.12                       # a length up to 12 % off: a wrong pulley, perhaps
LOADS = re.compile(r"SKEW_PROFILE\s+LOAD\s*=\s*([^\s{}\"']+)", re.I)
READING = 0.05                   # mm; what a careful caliper reading is good to
TOL = 0.03                       # a length further than 3 % from the piece is refused
MAX_DEG = 3.0                    # a larger skew is taken for a typing slip
BIG_DEG = 1.0                    # above this: fix the frame first
SQRT2 = math.sqrt(2.)


# =========================================================== the maths
def skew_from_lengths(ac, bd, side):
    """The skew of a parallelogram from its two diagonals and the side from
    A to D. Returns {"factor": tan of the skew angle (Klipper's number),
    "deg": the angle, "ab": the side from A to B}. ValueError when the three
    lengths cannot belong to one parallelogram."""
    ac, bd, side = float(ac), float(bd), float(side)
    if min(ac, bd, side) <= 0.:
        raise ValueError("every length must be above 0")
    p2 = (ac * ac + bd * bd) / 2. - side * side
    if p2 <= 0.:
        raise ValueError("these three lengths do not fit one four-cornered shape")
    p = math.sqrt(p2)
    cos_f = (ac * ac - bd * bd) / (4. * p * side)
    if abs(cos_f) >= 1.:
        raise ValueError("these three lengths do not fit one four-cornered shape")
    d = math.asin(cos_f)                 # 90 degrees minus the angle at A
    return {"factor": math.tan(d), "deg": math.degrees(d), "ab": p}


def lengths_for_factor(factor, side=100.):
    """Three lengths (AC, BD, AD) of a parallelogram with this skew factor:
    what SET_SKEW needs to be given a known factor back."""
    d = math.atan(float(factor))
    return (side * SQRT2 * math.sqrt(1. + math.sin(d)),
            side * SQRT2 * math.sqrt(1. - math.sin(d)), side)


def geometry(size=DEFAULT_SIZE, nozzle=0.4, line_width=None, layer_height=None):
    """The test piece for this outer size and nozzle: every length that is
    printed and every length the measurements are compared with."""
    from ..tower.gcode import line_spacing
    size, nozzle = float(size), float(nozzle)
    w = float(line_width) if line_width else round(nozzle * 1.125, 3)
    h = float(layer_height) if layer_height else (
        0.2 if nozzle >= 0.35 else round(0.5 * nozzle, 2))
    sp = line_spacing(w, h)
    loops = max(4, int(round((WALL - w) / sp)) + 1)
    wall = w + (loops - 1) * sp
    bar_lines = max(3, int(round((BAR - w) / sp)) + 1)
    bar = w + (bar_lines - 1) * sp
    chamfer = 8.0 if size >= 80. else 6.0
    layers = max(5, int(round(HEIGHT / h)))
    return {"size": size, "nozzle": nozzle, "line_width": w, "layer_height": h,
            "spacing": sp, "loops": loops, "wall": round(wall, 4),
            "bar_lines": bar_lines, "bar": round(bar, 4), "chamfer": chamfer,
            "layers": layers, "height": round(layers * h, 4),
            "tick_layers": TICK_LAYERS,
            # what the calipers should read on a perfect print
            "outer": size, "inner": round(size - 2. * wall, 4),
            "mid": round(size - wall, 4),               # (outer + inner) / 2
            "side": size - chamfer,                      # the side that fits the flats
            "diagonal": round(SQRT2 * (size - chamfer), 4),      # flat to flat
            "flat": round(SQRT2 * chamfer, 2)}           # length of a corner flat


def _n(v):
    """A number as the messages show it."""
    s = ("%.3f" % float(v)).rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _hint(v, nominal, others=()):
    """Why a typed length is probably wrong, in a few words, or ""."""
    for f, words in ((10., "it is about ten times too large: a decimal point "
                      "seems to be missing"),
                     (100., "it is about a hundred times too large: a decimal "
                      "point seems to be missing"),
                     (0.1, "it is about ten times too small: check the decimal "
                      "point"),
                     (1 / 25.4, "it looks like inches: type millimetres")):
        if abs(v / (nominal * f) - 1.) <= TOL:
            return words
    for name, o in others:
        if o and abs(v / o - 1.) <= TOL:
            return "it is close to %s (about %s mm): was that typed here by mistake" % (
                name, _n(o))
    return ""


def check_measurements(m, geo):
    """(errors, warnings) for what the user typed, as plain sentences.
    m: {"ac", "bd", "ad"} and, when given, {"ox", "ix", "oy", "iy"}."""
    errors, warnings = [], []
    L, diag = geo["outer"], geo["diagonal"]
    sharp = SQRT2 * L
    names = {"ac": "Diagonal AC", "bd": "Diagonal BD", "ad": "Side AD",
             "ox": "Outer width along X", "ix": "Inner width along X",
             "oy": "Outer width along Y", "iy": "Inner width along Y"}
    want = {"ac": diag, "bd": diag, "ad": L, "ox": L, "oy": L,
            "ix": geo["inner"], "iy": geo["inner"]}
    others = {
        "ac": (("the side", L), ("the inner width", geo["inner"])),
        "bd": (("the side", L), ("the inner width", geo["inner"])),
        "ad": (("a diagonal", diag), ("the inner width", geo["inner"])),
        "ox": (("a diagonal", diag), ("the inner width", geo["inner"])),
        "oy": (("a diagonal", diag), ("the inner width", geo["inner"])),
        "ix": (("the outer width", L), ("a diagonal", diag)),
        "iy": (("the outer width", L), ("a diagonal", diag))}
    ok = {}
    for key in ("ac", "bd", "ad", "ox", "ix", "oy", "iy"):
        v = m.get(key)
        if v is None:
            if key in ("ac", "bd", "ad"):
                errors.append("%s is missing." % names[key])
            continue
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = float("nan")
        if not math.isfinite(v) or v <= 0.:
            errors.append("%s is not a length above 0." % names[key])
            continue
        if abs(v / want[key] - 1.) > TOL:
            why = ""
            if key in ("ac", "bd") and abs(v / sharp - 1.) <= TOL / 2.:
                why = ("it is close to the corner-to-corner length of a square "
                       "with sharp corners (%s mm): measure between the flat "
                       "faces of the two cut corners" % _n(sharp))
            why = why or _hint(v, want[key], others[key])
            if not why and abs(v / want[key] - 1.) <= FAR:
                why = ("if the piece really is that far off, the printer moves a "
                       "wrong distance per motor turn: check rotation_distance "
                       "against belt pitch times pulley teeth (one tooth on a "
                       "20-tooth pulley is 5 %) and put that right first")
            errors.append("%s: %s mm does not fit this piece, where it should be "
                          "close to %s mm%s." % (names[key], _n(v), _n(want[key]),
                                                 ("; " + why) if why else ""))
            continue
        ok[key] = v
    for o, i, axis in (("ox", "ix", "X"), ("oy", "iy", "Y")):
        if o in ok and i in ok and ok[i] >= ok[o]:
            errors.append("Along %s the inner width (%s mm) is not smaller than "
                          "the outer width (%s mm): the two seem to be swapped."
                          % (axis, _n(ok[i]), _n(ok[o])))
    if "ad" in ok and "oy" in ok and abs(ok["ad"] - ok["oy"]) > 0.3:
        warnings.append("Side AD (%s mm) and the outer width along Y (%s mm) are "
                        "the same length measured at two places, and they differ "
                        "by %s mm. Measure both again."
                        % (_n(ok["ad"]), _n(ok["oy"]), _n(abs(ok["ad"] - ok["oy"]))))
    if not errors:
        try:
            sk = skew_from_lengths(ok["ac"], ok["bd"], ok["ad"] - geo["chamfer"])
        except ValueError as e:
            errors.append("The three lengths do not fit together (%s). Measure "
                          "them again." % e)
        else:
            if abs(sk["deg"]) > MAX_DEG:
                errors.append("These numbers mean a skew of %s degrees, more than "
                              "a working printer has: one of the two diagonals is "
                              "probably mistyped (AC %s mm, BD %s mm). If the "
                              "printer really is more than %s degrees out, square "
                              "it mechanically first." % (
                                  _n(round(abs(sk["deg"]), 2)), _n(ok["ac"]),
                                  _n(ok["bd"]), _n(MAX_DEG)))
    return errors, warnings


def good_to(geo):
    """mm per 100 mm the skew result can be trusted to, with two diagonal
    readings each good to READING mm."""
    return round(100. * READING * SQRT2 / (SQRT2 * geo["side"]), 3)


def skew_result(m, geo):
    """The skew from checked measurements, with the words for the card.
    Worked out from the lengths as they go to Klipper (thousandths of a
    millimetre), so that both arrive at the same number."""
    ac, bd = round(float(m["ac"]), 3), round(float(m["bd"]), 3)
    side = round(float(m["ad"]) - geo["chamfer"], 3)
    sk = skew_from_lengths(ac, bd, side)
    mm = 100. * sk["factor"]
    tol = good_to(geo)
    within = abs(mm) <= tol
    toward = "+X" if mm > 0 else "-X"
    if within:
        text = ("X and Y are square as far as this measurement can show: %s mm "
                "over 100 mm is within what a caliper reading can tell apart "
                "(about %s mm over 100 mm). A correction is not worth it."
                % (_n(round(abs(mm), 3)), _n(tol)))
    else:
        text = ("X and Y are %s degrees off square: over 100 mm of travel along "
                "Y the print leans %s mm toward %s. The angle between X and Y at "
                "corner A is %s than 90 degrees." % (
                    _n(round(abs(sk["deg"]), 3)), _n(round(abs(mm), 3)), toward,
                    "smaller" if mm > 0 else "larger"))
    out = {"factor": sk["factor"], "deg": round(sk["deg"], 4),
           "mm_per_100": round(mm, 4), "toward": "" if within else toward,
           "within_reading": within, "good_to_mm_per_100": tol,
           "side": round(side, 4), "ab": round(sk["ab"], 4), "text": text,
           "sure": ("With each diagonal read to about %s mm, the result is good "
                    "to about %s mm over 100 mm." % (_n(READING), _n(tol))),
           "set_skew": "SET_SKEW XY=%s,%s,%s" % (_n(ac), _n(bd), _n(side))}
    if abs(sk["deg"]) > BIG_DEG:
        out["big"] = ("That is a lot. Klipper's documentation says to get the "
                      "printer as square as possible mechanically first, and to "
                      "use the software correction for what is left.")
    return out


def size_result(m, geo, skew_deg=0., kinematics=""):
    """How far off the sizes along X and Y are, or None when no width was
    typed. The outer width along Y falls back on side AD (the same length).
    X and Y are compared only when both were measured the same way (both
    with the outer and the inner width, or both with the outer width only):
    the wall width counts in one kind and not in the other."""
    if all(m.get(k) is None for k in ("ox", "ix", "oy", "iy")):
        return None
    cos_d = math.cos(math.radians(skew_deg or 0.))
    out = {}
    for axis, o, i in (("x", m.get("ox"), m.get("ix")),
                       ("y", m.get("oy") or m.get("ad"), m.get("iy"))):
        if o is None:
            continue
        if i is not None:
            got, nominal, how = (float(o) + float(i)) / 2., geo["mid"], "both"
        else:
            got, nominal, how = float(o), geo["outer"], "outer"
        # a skewed frame's opposite faces are closer by the cosine of the
        # skew angle (under 0.02 % up to 1 degree)
        got /= cos_d
        err = (got / nominal - 1.) * 100.
        out[axis] = {"measured": round(got, 4), "nominal": round(nominal, 4),
                     "error_pct": round(err, 3), "mm_per_100": round(err, 3),
                     "from": how}
    if not out:
        return None
    tol = 0.1                       # %, about two caliper readings on this piece
    notes = []
    if any(v["from"] == "outer" for v in out.values()):
        notes.append("Where only the outer width was typed, the result also "
                     "holds the error of the wall width (a little too much or "
                     "too little plastic). Type the inner width too to take "
                     "that out.")
    ex, ey = out.get("x"), out.get("y")
    corexy = "corexy" in str(kinematics or "").lower()
    if ex is None or ey is None:
        one = ex or ey
        verdict = ("Only one direction was measured (%s %% off), so shrinkage "
                   "and a difference between the axes cannot be told apart. "
                   "Type the widths along both X and Y."
                   % _signed(one["error_pct"]))
        kind = "one"
    elif ex["from"] != ey["from"]:
        full, bare = ("X", "Y") if ex["from"] == "both" else ("Y", "X")
        verdict = ("%s was measured with the outer and the inner width, %s with "
                   "the outer width only, so the two cannot be compared: the "
                   "wall width counts in one and not in the other. Type the "
                   "inner width along %s too." % (full, bare, bare))
        kind = "mixed"
    elif abs(ex["error_pct"]) <= tol and abs(ey["error_pct"]) <= tol:
        verdict = ("The sizes along X and Y are right to within what calipers "
                   "can show on this piece (about %s %%)." % _n(tol))
        kind = "ok"
    elif abs(ex["error_pct"] - ey["error_pct"]) <= tol:
        mean = (ex["error_pct"] + ey["error_pct"]) / 2.
        if mean < 0:
            verdict = ("X and Y are both too small by about the same amount "
                       "(%s %%). The usual cause is the plastic shrinking as it "
                       "cools, which is a property of the filament and not of "
                       "the printer. The place to correct it is the shrinkage "
                       "compensation of your slicer, set for this filament."
                       % _n(round(abs(mean), 2)))
            kind = "shrink"
        else:
            verdict = ("X and Y are both too large by about the same amount "
                       "(%s %%). Shrinkage makes parts smaller, so this is "
                       "something else: measure again, away from the first "
                       "layer." % _n(round(mean, 2)))
            kind = "large"
    else:
        verdict = ("X and Y differ by %s %% (X %s %%, Y %s %%). Shrinkage acts "
                   "the same on both. A small difference like this usually comes "
                   "from belt tension (a belt that is much tighter or more worn "
                   "than the other) or from the measurement itself: measure "
                   "again before you change anything. A wrong pulley or a wrong "
                   "rotation_distance would show as several percent (one tooth "
                   "on a 20-tooth pulley is 5 %%), far more than this."
                   % (_n(round(abs(ex["error_pct"] - ey["error_pct"]), 2)),
                      _signed(ex["error_pct"]), _signed(ey["error_pct"])))
        kind = "differ"
    if kind == "differ":
        if corexy:
            notes.append("This printer is a CoreXY: both motors move X and Y "
                         "together, so one wrong pulley or one slack belt changes "
                         "X and Y alike and shows as two unequal diagonals (a "
                         "skew), not as a difference between X and Y.")
        elif "cartesian" in str(kinematics or "").lower():
            notes.append("On this printer each axis has its own motor and belt: "
                         "look at those of the axis that is further off.")
        else:
            notes.append("On a CoreXY both motors move X and Y together: one "
                         "wrong pulley or one slack belt there changes X and Y "
                         "alike and shows as two unequal diagonals (a skew), not "
                         "as a difference between X and Y.")
    notes.append("Nothing was changed. Klipper's documentation advises against "
                 "trimming rotation_distance of X, Y or Z from a measured "
                 "print: work it out from the belt and the pulley.")
    out.update({"verdict": verdict, "kind": kind, "notes": notes,
                "good_to_pct": tol})
    return out


def _signed(v):
    return ("+" if v > 0 else "") + _n(round(v, 2))


def evaluate(m, geo, kinematics=""):
    """Checked measurements -> one result record (no id, no time)."""
    sk = skew_result(m, geo)
    return {"input": {k: float(v) for k, v in m.items() if v is not None},
            "geometry": {k: geo[k] for k in ("size", "chamfer", "wall", "outer",
                                             "inner", "mid", "side", "diagonal")},
            "skew": sk, "sizes": size_result(m, geo, sk["deg"], kinematics)}


def result_lines(rec):
    """A result as console lines."""
    sk, sz = rec["skew"], rec.get("sizes")
    lines = ["Skew: " + sk["text"], sk["sure"]]
    if sk.get("big"):
        lines.append(sk["big"])
    if sz:
        for axis in ("x", "y"):
            if axis in sz:
                lines.append("Size along %s: %s %% (%s mm over 100 mm)" % (
                    axis.upper(), _signed(sz[axis]["error_pct"]),
                    _signed(sz[axis]["mm_per_100"])))
        lines.append(sz["verdict"])
        lines.extend(sz["notes"])
    return lines


# =========================================================== the print
def octagon(size, chamfer, d):
    """The frame's outline moved inward by d: a square with cut corners,
    counter-clockwise from the front edge."""
    c = chamfer - (2. - SQRT2) * d
    lo, hi = d, size - d
    return [(lo + c, lo), (hi - c, lo), (hi, lo + c), (hi, hi - c),
            (hi - c, hi), (lo + c, hi), (lo, hi - c), (lo, lo + c)]


def _loop_from_side(pts, side):
    """The closed loop started in the middle of one of its four straight
    sides (0 front, 1 right, 2 back, 3 left): a seam there is never under a
    caliper jaw, which sits on a corner flat or next to a corner."""
    a, b = pts[2 * side], pts[2 * side + 1]
    mid = ((a[0] + b[0]) / 2., (a[1] + b[1]) / 2.)
    rest = pts[2 * side + 1:] + pts[:2 * side + 1]
    return [mid] + rest


def _bar_lines(geo, which, part):
    """The lines of one diagonal bar as (start, end) pairs. which: "ac" or
    "bd". part: "whole", or "halves" for the bar that stops at the other one
    in this layer (the two cross in the middle; they take turns)."""
    L, w, sp = geo["size"], geo["line_width"], geo["spacing"]
    u = (1 / SQRT2, 1 / SQRT2) if which == "ac" else (-1 / SQRT2, 1 / SQRT2)
    v = (-u[1], u[0])
    centre = (L / 2., L / 2.)
    # from the middle to the inner flat of the frame's corner, a little into it
    far = (L - geo["chamfer"]) / SQRT2 - geo["wall"] - 0.3 * w
    near = geo["bar"] / 2. + 0.3 * w
    spans = [(-far, far)] if part == "whole" else [(-far, -near), (near, far)]
    out = []
    n = geo["bar_lines"]
    for a0, a1 in spans:
        for j in range(n):
            o = (j - (n - 1) / 2.) * sp
            p0 = (centre[0] + a0 * u[0] + o * v[0], centre[1] + a0 * u[1] + o * v[1])
            p1 = (centre[0] + a1 * u[0] + o * v[0], centre[1] + a1 * u[1] + o * v[1])
            out.append((p0, p1) if j % 2 == 0 else (p1, p0))
    return out


def _ticks(geo):
    """The corner dashes: (start, end) pairs of short raised lines on top of
    the front and the back wall; A one dash, B two, C three, D four."""
    L, sp = geo["size"], geo["spacing"]
    y_front, y_back = geo["wall"] / 2., L - geo["wall"] / 2.
    first = geo["chamfer"] + 6.
    # 0.44.0 (E.md 4): on a small square the 5 mm pitch made C's three and
    # D's four dashes on the back wall run into one bar. The pitch shrinks
    # so that the gap between the two groups stays at least two pitches
    # (D spans 3.6 pitches, C 2.6, gap = L - 2 first - 6.2 pitches).
    pitch = max(1.5, min(5., (L - 2. * first) / 8.2))
    dash = min(3., 0.6 * pitch)
    out = []
    for count, x0, sign, y in ((1, first, 1., y_front), (2, L - first, -1., y_front),
                               (3, L - first, -1., y_back), (4, first, 1., y_back)):
        for k in range(count):
            xs = x0 + sign * pitch * k
            xe = xs + sign * dash
            out.append([(xs, y - sp / 2.), (xe, y - sp / 2.),
                        (xe, y + sp / 2.), (xs, y + sp / 2.)])
    return out


def place(geo, bed):
    """Where corner A goes so that the piece sits in the middle of the bed;
    ValueError with the reason when it does not fit."""
    L = geo["size"]
    for axis in ("x", "y"):
        lo, hi = bed[axis]
        if hi - lo < L + 2. * BED_EDGE - 1e-6:
            raise ValueError(
                "a %s mm square needs %s mm of bed along %s with %s mm free "
                "around it; the bed has %s mm. Choose a smaller size." % (
                    _n(L), _n(L + 2. * BED_EDGE), axis.upper(), _n(BED_EDGE),
                    _n(hi - lo)))
    return ((bed["x"][0] + bed["x"][1] - L) / 2., (bed["y"][0] + bed["y"][1] - L) / 2.)


def size_range(bed):
    """(default, largest) outer size for this bed, in whole 10 mm; (None,
    None) when even the smallest does not fit."""
    span = min(bed["x"][1] - bed["x"][0], bed["y"][1] - bed["y"][0])
    most = math.floor((span - 2. * BED_EDGE) / 10. + 1e-9) * 10.
    most = min(most, MAX_SIZE)
    if most < MIN_SIZE:
        return None, None
    return min(DEFAULT_SIZE, most), most


def build(geo, o):
    """The G-code of the piece itself and what it comes to.

    o: bed {"x": [lo, hi], "y": [lo, hi]}, filament (diameter), fan (0..1),
    first_speed, travel_speed, accel and corner_speed (time estimate only),
    z_max (optional), before and after (lists of lines around the body).
    The moves are written by the tower's line writer (motioncal/tower/gcode.py),
    which also keeps the books: filament, time, the furthest point."""
    from ..tower.gcode import Writer
    h, w, sp = geo["layer_height"], geo["line_width"], geo["spacing"]
    L, c, n = geo["size"], geo["chamfer"], geo["loops"]
    origin = place(geo, o["bed"])
    bx, by = o["bed"]["x"], o["bed"]["y"]
    box = (bx[0] + w, bx[1] - w, by[0] + w, by[1] - w)
    wo = {"line_width": w, "layer_height": h, "filament": o["filament"],
          "flow": 1., "retract": 0.5, "retract_speed": 30.,
          "travel_speed": o.get("travel_speed", 150.), "accel": o.get("accel"),
          "corner_speed": o.get("corner_speed", 5.)}
    wr = Writer(wo, origin, box)
    first_speed = o.get("first_speed", 30.)
    wr.raw(list(o.get("before") or []))
    wr.raw(["G21", "G90", "M83", "G92 E0"])
    # the two faces first (outer, then inner), then the lines between them.
    # On the first layer the other way round: the first line of a print is
    # the least even one, and a face alone on the bare bed is a thin bead
    # that nothing holds in place
    faces_first = [0, n - 1] + list(range(1, n - 1))
    faces_last = list(range(1, n - 1)) + [0, n - 1]
    for i in range(geo["layers"]):
        order = faces_last if i == 0 else faces_first
        z = (i + 1) * h
        if i == 2 and o.get("fan", 0) > 0:
            wr.raw(["M106 S%d" % int(round(255 * o["fan"]))])
        wr.comment("LAYER %d Z%.3f" % (i + 1, z))
        if i == 0:
            wr.retract()
            wr.lift(z + 0.6)
            start = _loop_from_side(octagon(L, c, w / 2. + order[0] * sp), 0)[0]
            wr.travel(start, long_hop=0.)
        wr.lift(z)
        for k in order:
            d = w / 2. + k * sp
            face = k in (0, n - 1)
            factor = 1.
            if i == 0 and face:
                # the first layer is squashed wider than the rest; its two
                # faces are drawn a little inward, with less plastic, so that
                # the bottom edge does not stand proud under the calipers
                d += FOOT if k == 0 else -FOOT
                factor = 1. - FOOT / sp
            speed = first_speed if i == 0 else (FACE_SPEED if face else FILL_SPEED)
            pts = _loop_from_side(octagon(L, c, d), i % 4)
            wr.travel(pts[0])
            for p in pts[1:] + pts[:1]:
                wr.line(p, speed, factor=factor)
        whole = "ac" if i % 2 == 0 else "bd"
        for which in (whole, "bd" if whole == "ac" else "ac"):
            for p0, p1 in _bar_lines(geo, which, "whole" if which == whole else "halves"):
                wr.travel(p0)
                wr.line(p1, first_speed if i == 0 else FILL_SPEED)
    top = geo["layers"] * h
    for t in range(geo["tick_layers"]):
        z = top + (t + 1) * h
        wr.comment("corner dashes, layer %d Z%.3f" % (t + 1, z))
        wr.lift(z)
        for dash in _ticks(geo):
            wr.travel(dash[0])
            for p in dash[1:]:
                wr.line(p, FACE_SPEED)
    top += geo["tick_layers"] * h
    # 0.44.1 (audit S3 C3): the object ends before the retract and the lift
    wr.raw(list(o.get("object_end") or []))
    wr.retract()
    up = top + 5.
    if o.get("z_max"):
        up = min(up, float(o["z_max"]))
    if up - top > 1e-6:
        wr.lift(up)
    if o.get("fan", 0) > 0:
        wr.raw(["M107"])
    wr.raw(list(o.get("after") or []))
    summary = {"origin": [round(origin[0], 3), round(origin[1], 3)],
               "min_xy": [round(v, 3) for v in wr.lo],
               "max_xy": [round(v, 3) for v in wr.hi],
               "filament_mm": round(wr.filament, 1), "path_mm": round(wr.path, 1),
               "time_s": round(wr.seconds(), 0), "layers": geo["layers"],
               "height": round(top, 3)}
    return "\n".join(wr.lines) + "\n", summary


def skew_macros(raw):
    """{MACRO NAME: profile} for every [gcode_macro] of the raw config that
    loads a skew profile, by itself or through a macro it calls."""
    texts = {}
    for sec, opts in (raw or {}).items():
        parts = str(sec).split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "gcode_macro" and isinstance(opts, dict):
            texts[parts[1].strip().upper()] = str(opts.get("gcode") or "")
    out = {}
    for name, text in texts.items():
        m = LOADS.search(text)
        if m:
            out[name] = m.group(1)
    for _ in range(6):                      # calls of calls, a few deep
        more = {}
        for name, text in texts.items():
            if name in out:
                continue
            for line in text.splitlines():
                word = (line.strip().split() or [""])[0].upper()
                if word in out:
                    more[name] = out[word]
                    break
        if not more:
            break
        out.update(more)
    return out


def lines_load_skew(lines, macros):
    """The profile the start lines load (in a line of their own or through
    a macro they call), "" when they load none."""
    for line in lines or ():
        m = LOADS.search(str(line))
        if m:
            return m.group(1)
        word = (str(line).strip().split() or [""])[0].upper()
        if word in (macros or {}):
            return macros[word]
    return ""


NO_LOAD = ("The start lines of this file load no skew profile (no SKEW_PROFILE "
           "LOAD in them or in a macro they call), so this check print would run "
           "WITHOUT skew correction. A line in your slicer's start G-code does not "
           "count: this file never passes through the slicer. Add the line "
           "SKEW_PROFILE LOAD=%s as the last start line")


def _setup(kinfo, settings, raw=None):
    """What the file dialog shows and the file command works from: the
    start and end lines, temperatures and bed of the shaper tower's setup
    (tower_print.setup_info: one setup for both prints), and what is the
    square's own."""
    from .. import tower_print as tp
    k = dict(kinfo or {})
    shown = tp.setup_info(k, settings)
    lim = k.get("limits") or {}
    bed = shown.get("bed_last") or k.get("bed")
    problems = []
    if k.get("printing"):
        problems.append("A print is active. Write the file when it has ended.")
    if lim.get("nozzle_max") is None:
        problems.append("The config gives no max_temp for the extruder.")
    if not k.get("nozzle") or not k.get("filament"):
        problems.append("The config gives no nozzle_diameter or filament_diameter "
                        "for the extruder.")
    folder = k.get("gcode_dir")
    if not folder:
        problems.append("The config has no [virtual_sdcard] section, so MotionCal "
                        "does not know the printer's G-code folder.")
    elif not (os.path.isdir(folder) and os.access(folder, os.W_OK | os.X_OK)):
        problems.append("MotionCal cannot write into the G-code folder %s." % folder)
    default = most = None
    if not bed:
        problems.append(k.get("bed_note") or "MotionCal cannot work out the bed "
                        "of this printer from the config.")
    else:
        default, most = size_range(bed)
        if default is None:
            problems.append("The bed is too small for the smallest square "
                            "(%s mm with %s mm free around it)." % (
                                _n(MIN_SIZE), _n(BED_EDGE)))
    out = {"file": FILE_NAME, "presets": shown["presets"], "last": shown.get("last"),
           "bed": bed, "has_bed": shown["has_bed"], "chamber": shown["chamber"],
           "nozzle": k.get("nozzle"), "filament": k.get("filament"),
           "limits": dict(lim, **tp.temp_tops(lim)), "gcode_dir": folder,
           "size_default": default,
           "size_max": most, "size_min": MIN_SIZE, "problems": problems,
           "exclude_object": bool(k.get("exclude_object")),
           "z_max": k.get("z_max")}
    for which in ("start", "end"):
        s = shown[which]
        out[which] = {"lines": list(s["lines"]), "notes": list(s["notes"]),
                      "proposal": list(s.get("proposal") or s["lines"]),
                      "confirmed": bool(s["confirmed"]),
                      "macro": (s.get("macro") or {}).get("name") or "",
                      "hash": s.get("hash") or (s.get("macro") or {}).get("hash") or ""}
    out["confirmed"] = out["start"]["confirmed"] and out["end"]["confirmed"]
    # for a check print: which macros load a skew profile, and whether the
    # start lines as they stand do
    out["skew_macros"] = skew_macros(raw)
    out["loads_skew"] = lines_load_skew(out["start"]["lines"], out["skew_macros"])
    return out


def store_lines(ml, lines):
    """The start and end lines as typed in the square's dialog: checked the
    way the shaper tower's setup checks them, and stored where that setup
    keeps them, as confirmed by the user for this printer and these macros.
    One set of lines serves both prints. Returns the new setup; ValueError
    (tower_print.Refused) with a plain reason."""
    from .. import tower_print as tp
    if not isinstance(lines, dict):
        raise tp.Refused("the start and end lines are missing")
    k = _kinfo(ml)
    st = dict(_off(ml, tp.settings_load, ml.data_dir) or {})
    shown = tp.setup_info(k, st)
    for which in ("start", "end"):
        clean = tp.check_lines(lines.get(which), which)
        if which == "start" and not clean:
            raise tp.Refused("the start of the print is empty: it must at least "
                             "home and heat")
        tp.check_filled(tp.fill(clean, 200, 60, 0), which)
        m = shown[which].get("macro") or {}
        st[which] = {"macro": m.get("name") or "",
                     "hash": shown[which].get("hash") or m.get("hash") or "",
                     "lines": clean, "time": time.time()}
    _off(ml, tp.settings_store, ml.data_dir, st)
    return _setup(k, st, getattr(ml, "settings", None))


def make_file(kinfo, settings, req, version="", when=None, raw=None):
    """Check what was asked and build the whole file. Returns (text, plan,
    settings to store). Raises tower_print.Refused with a plain reason.

    req: size, material, nozzle_temp, bed_temp, chamber_temp, fan (percent),
    confirmed (the start and end lines were compared with the slicer's),
    check (a check print: skew correction stays as the start lines leave
    it, so the piece shows what is left after a correction)."""
    from .. import tower_print as tp
    k = dict(kinfo or {})
    su = _setup(k, settings, raw)
    if su["problems"]:
        raise tp.Refused(su["problems"][0].rstrip("."))
    if not su["confirmed"] and not req.get("confirmed"):
        raise tp.Refused("the start and end lines have not been confirmed yet: "
                         "compare them with your slicer's start and end G-code "
                         "and tick the box (CONFIRMED=1)")
    size = req.get("size")
    size = su["size_default"] if size in (None, "") else tp._num(size, "the size")
    if not MIN_SIZE <= size <= su["size_max"] + 1e-9:
        raise tp.Refused("a size of %s mm is outside %s to %s mm (what fits this "
                         "bed with %s mm free around it)" % (
                             _n(size), _n(MIN_SIZE), _n(su["size_max"]), _n(BED_EDGE)))
    nozzle = tp._num(su["nozzle"], "nozzle diameter")
    if not 0.2 <= nozzle <= 1.2:
        raise tp.Refused("a nozzle diameter of %s mm is outside 0.2 to 1.2 mm"
                         % _n(nozzle))
    filament = tp._num(su["filament"], "filament diameter")
    geo = geometry(size, nozzle)
    lim = su["limits"]
    xsec = lim.get("max_extrude_cross_section")
    if xsec and geo["line_width"] * geo["layer_height"] > xsec:
        raise tp.Refused("line width x layer height is above the extruder's "
                         "max_extrude_cross_section (%s mm2)" % _n(xsec))
    bed = tp.check_bed(su["bed"], k.get("bed_limit"))
    start = tp.check_lines(su["start"]["lines"], "start")
    end = tp.check_lines(su["end"]["lines"], "end")
    if not start:
        raise tp.Refused("the start of the print is empty: it must at least home "
                         "and heat")
    wants_chamber = tp.uses(start, "{chamber}")
    nozzle_t, bed_t, chamber_t, fan = tp.check_temps(
        req.get("nozzle_temp"), req.get("bed_temp"), req.get("chamber_temp"),
        req.get("fan"), k, wants_chamber)
    start_f = tp.fill(start, nozzle_t, bed_t, chamber_t)
    end_f = tp.fill(end, nozzle_t, bed_t, chamber_t)
    tp.check_filled(start_f, "start")
    tp.check_filled(end_f, "end")
    material = str(req.get("material") or "custom").lower()
    names = {p["id"]: p["name"] for p in tp.PRESETS}
    if material not in names:
        material = "custom"
    vmax = lim.get("max_velocity") or 150.
    try:
        origin = place(geo, bed)
    except ValueError as e:
        raise tp.Refused(str(e).rstrip("."))
    t = time.strftime("%Y-%m-%d %H:%M", time.localtime(when or time.time()))
    check = bool(req.get("check"))
    head = [
        "; MotionCal %s skew and size square, made %s" % (version, t),
        "; a %s mm square frame, %s mm high; corner A at X%s Y%s (toward X min, "
        "Y min), B along X, D along Y" % (_n(size), _n(geo["height"]),
                                         _n(origin[0]), _n(origin[1])),
        "; dashes on top number the corners: A 1, B 2, C 3, D 4",
        "; %s, nozzle %s C, bed %s C, part fan %s %%" % (
            names.get(material, "Custom"), _n(nozzle_t), _n(bed_t), _n(fan)),
        ("; check print: skew correction stays as your start lines leave it, "
         "so the piece shows what is left after the correction") if check else
        ("; skew correction is off during this print: MOTIONCAL_SQUARE_BEGIN "
         "clears it, MOTIONCAL_SQUARE_END puts it back, and so does a cancel"),
        "MOTIONCAL_TOWER_PREPARE"]
    has_obj = su["exclude_object"]
    poly = [(origin[0], origin[1]), (origin[0] + size, origin[1]),
            (origin[0] + size, origin[1] + size), (origin[0], origin[1] + size)]
    if has_obj:
        # before the start lines, as slicers do: adaptive mesh and purge
        # macros read it (see tower_print.gen_opts)
        head.append("EXCLUDE_OBJECT_DEFINE NAME=%s CENTER=%s,%s POLYGON=[%s]" % (
            OBJECT_NAME, _n(origin[0] + size / 2.), _n(origin[1] + size / 2.),
            ",".join("[%s,%s]" % (_n(x), _n(y)) for x, y in poly)))
    pmin = [origin[0] - geo["line_width"], origin[1] - geo["line_width"]]
    pmax = [origin[0] + size + geo["line_width"], origin[1] + size + geo["line_width"]]
    notes = []
    for line in start_f:
        if line == tp.MARK_PURGE:
            lines, note = tp.purge_lines(bed, pmin, pmax, nozzle, filament)
            notes.append(note)
            head.extend(["; purge line"] + lines if lines
                        else ["; no purge line: no room beside the square"])
        else:
            head.append(line)
    head += ["G90", "M83", "MOTIONCAL_SQUARE_BEGIN" + (" KEEP=1" if check else "")]
    if has_obj:
        head.append("EXCLUDE_OBJECT_START NAME=%s" % OBJECT_NAME)
    tail = ["MOTIONCAL_SQUARE_END HOLD=1"] + list(end_f) + ["MOTIONCAL_TOWER_FINISH"]
    o = {"bed": bed, "filament": filament, "fan": fan / 100.,
         "first_speed": min(30., vmax), "travel_speed": min(150., vmax),
         "accel": lim.get("max_accel"),
         "corner_speed": lim.get("square_corner_velocity") or 5.,
         "z_max": k.get("z_max"), "before": head, "after": tail,
         "object_end": (["EXCLUDE_OBJECT_END NAME=%s" % OBJECT_NAME]
                        if has_obj else [])}
    from ..tower.errors import TowerError
    try:
        text, summary = build(geo, o)
    except TowerError as e:
        raise tp.Refused(str(e).replace("tower", "square").rstrip("."))
    tp.check_footprint(summary, bed)
    # 0.44.1 (audit S3 C6): the volumetric flow of the fastest lines, against
    # the tower's rule of thumb for a standard hotend (a warning only)
    flow = square_flow(geo, vmax)
    summary["flow_mm3_s"] = round(flow, 2)
    if flow > FLOW_HINT:
        notes.append(FLOW_WORDS % (flow, _n(min(FILL_SPEED, vmax)), FLOW_HINT))
    if "MOTIONCAL_SQUARE_BEGIN" not in text or "MOTIONCAL_SQUARE_END" not in text:
        raise tp.Refused("the generated file lacks its begin or end line; "
                         "nothing was written")
    warning = ""
    if check and not su["loads_skew"]:
        warning = NO_LOAD % (req.get("profile") or PROFILE) + "."
    plan = {"made": when or time.time(), "name": FILE_NAME, "geometry": geo,
            "check": check, "warning": warning,
            "material": material, "nozzle_temp": nozzle_t, "bed_temp": bed_t,
            "chamber_temp": chamber_t, "fan": fan, "summary": summary,
            "notes": notes, "bytes": len(text), "lines": text.count("\n")}
    st = dict(settings or {})
    for which, lines in (("start", start), ("end", end)):
        st[which] = {"macro": su[which]["macro"], "hash": su[which]["hash"],
                     "lines": lines, "time": time.time()}
    last = dict(st.get("last") or {})
    last.update({"material": material, "nozzle_temp": nozzle_t, "bed_temp": bed_t,
                 "fan": fan, "chamber_temp": chamber_t})
    last.setdefault("bed", None)
    last.setdefault("bed_config", k.get("bed"))
    st["last"] = last
    return text, plan, st


# =========================================================== the store
def load(data_dir):
    try:
        with open(os.path.join(data_dir, STORE)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def store(data_dir, obj):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, STORE)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, sort_keys=True)
    os.replace(tmp, path)
    return obj


def update(data_dir, **kw):
    """Read, change the named parts, write. A part given as None is removed."""
    d = load(data_dir)
    for k, v in kw.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    return store(data_dir, d)


def add_result(data_dir, rec, try_note):
    d = load(data_dir)
    d["results"] = ([rec] + [r for r in d.get("results") or []
                             if r.get("id") != rec["id"]])[:KEEP]
    d["try"] = try_note
    return store(data_dir, d)


def _off(ml, func, *args, **kw):
    """File work goes off Klipper's main loop where MotionCal can do that."""
    off = getattr(ml, "offload", None)
    return off(func, *args, **kw) if off else func(*args, **kw)


# =========================================================== Klipper side
def _skew(ml):
    return ml.printer.lookup_object("skew_correction", None)


def factors(sk):
    """[xy, xz, yz] as Klipper holds them now (each the tangent of an angle)."""
    return [float(getattr(sk, n, 0.) or 0.) for n in ("xy_factor", "xz_factor",
                                                      "yz_factor")]


def in_degrees(f):
    """Three skew factors as the messages show them."""
    return ", ".join("%s %s degrees" % (plane, _n(round(math.degrees(math.atan(v)), 3)))
                     for plane, v in zip(("XY", "XZ", "YZ"), f))


def set_skew_command(want):
    """The SET_SKEW line that gives Klipper these three factors."""
    if all(abs(v) < 1e-12 for v in want):
        return "SET_SKEW CLEAR=1"
    return "SET_SKEW " + " ".join(
        "%s=%.9f,%.9f,%.9f" % ((plane,) + lengths_for_factor(v))
        for plane, v in zip(("XY", "XZ", "YZ"), want))


def sync_position(ml):
    """After a change of the skew: let Klipper work the G-code position out
    again from where the toolhead is, as its own SET_SKEW CLEAR=1 and
    SKEW_PROFILE LOAD do. SET_SKEW with lengths does not, and the next move
    would then carry a small sideways jump. Call it only where G-code runs
    in turn (inside a command, or with the G-code mutex held)."""
    try:
        gm = ml.printer.lookup_object("gcode_move", None)
        if gm is not None:
            gm.reset_last_position()
    except Exception:
        logging.exception("MotionCal square: resetting the G-code position failed")


def put_factors(ml, want, run):
    """Give Klipper these three skew factors and read them back. Klipper
    takes a skew only as three measured lengths, so each factor goes in as
    the lengths of a parallelogram that has it. Returns the problems."""
    sk = _skew(ml)
    if sk is None:
        return []
    try:
        run(set_skew_command(want))
    except Exception as e:
        logging.exception("MotionCal square: SET_SKEW failed")
        return ["SET_SKEW: %s" % (e,)]
    sync_position(ml)
    got = factors(sk)
    bad = [p for p, a, b in zip(("XY", "XZ", "YZ"), want, got) if abs(a - b) > 1e-7]
    return ["the %s skew is %s degrees, was %s" % (
        p, _n(round(math.degrees(math.atan(got["XY XZ YZ".split().index(p)])), 3)),
        _n(round(math.degrees(math.atan(want["XY XZ YZ".split().index(p)])), 3)))
        for p in bad]


def skew_now(ml):
    """What the card shows about Klipper's skew correction as it is now."""
    sk = _skew(ml)
    out = {"section": sk is not None, "factors": None, "profile": "",
           "profiles": {}, "loads": [],
           "add": "[skew_correction]"}
    # start G-code in a macro of the config can be seen; a line in the
    # slicer's own start G-code cannot
    for sec, opts in (getattr(ml, "settings", None) or {}).items():
        parts = str(sec).split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "gcode_macro" and isinstance(opts, dict):
            for m in re.finditer(r"SKEW_PROFILE\s+LOAD\s*=\s*([^\s{}\"']+)",
                                 str(opts.get("gcode") or ""), re.I):
                out["loads"].append({"macro": parts[1].strip().upper(),
                                     "profile": m.group(1)})
    if sk is None:
        return out
    f = factors(sk)
    out["factors"] = {"xy": f[0], "xz": f[1], "yz": f[2]}
    out["deg"] = round(math.degrees(math.atan(f[0])), 4)
    out["mm_per_100"] = round(100. * f[0], 4)
    out["on"] = any(abs(v) > 1e-12 for v in f)
    try:
        out["profile"] = str(sk.get_status(ml.reactor.monotonic()).get(
            "current_profile_name") or "")
    except Exception:
        out["profile"] = ""
    for name, p in sorted((getattr(sk, "skew_profiles", None) or {}).items()):
        try:
            out["profiles"][str(name)] = {
                "xy": float(p.get("xy_skew") or 0.), "xz": float(p.get("xz_skew") or 0.),
                "yz": float(p.get("yz_skew") or 0.),
                "deg": round(math.degrees(math.atan(float(p.get("xy_skew") or 0.))), 4)}
        except Exception:
            continue
    return out


def default_profile(now):
    """The profile name Use offers: the one a macro of the config loads
    (then the start G-code needs no change), else the one that is loaded
    now when it is a stored one, else the only stored one, else MotionCal's
    own."""
    profs = now.get("profiles") or {}
    loads = [x["profile"] for x in now.get("loads") or []
             if PROFILE_OK.fullmatch(x["profile"])]
    if loads:
        return loads[0]
    if now.get("profile") in profs:
        return now["profile"]
    if len(profs) == 1:
        return list(profs)[0]
    return PROFILE


def _kinfo(ml):
    from .. import tower_print as tp
    return tp.klipper_info(ml)


def _print_state(ml):
    stats = ml.printer.lookup_object("print_stats", None)
    if stats is None:
        return None
    try:
        return stats.get_status(ml.reactor.monotonic()).get("state")
    except Exception:
        return None


def info(ml):
    from .. import tower_print as tp
    from .. import cfgsave
    d = load(ml.data_dir)
    now = skew_now(ml)
    pr = d.get("print")
    g = guard_of(ml, False)
    if pr and pr.get("began") and not pr.get("ended") and getattr(g, "saved", None) is None:
        # began and never ended, and nothing is on now: Klipper was stopped
        # or restarted in the middle of it
        pr = dict(pr, broken=True)
    kin = str((getattr(ml, "info", None) or {}).get("kinematics") or "") \
        if isinstance(getattr(ml, "info", None), dict) else ""
    out = {"available": True, "why": "", "skew": now, "kinematics": kin,
           "accel_cap": ACCEL,
           "profile_default": default_profile(now),
           "start_line": "SKEW_PROFILE LOAD=%s" % default_profile(now),
           "plan": d.get("plan"), "print": pr,
           "results": d.get("results") or [], "try": d.get("try"),
           "file_try": d.get("file_try"), "reading": READING,
           "guard": bool(getattr(guard_of(ml, False), "saved", None)),
           "waiting": any(i.get("key") == "skew"
                          for i in cfgsave.pending_load(ml.data_dir))}
    try:
        out["setup"] = _setup(_kinfo(ml), tp.settings_load(ml.data_dir),
                              getattr(ml, "settings", None))
    except Exception as e:
        logging.exception("MotionCal square: reading the print setup failed")
        out["setup"] = {"problems": ["The print setup could not be read from the "
                                     "config: %s." % (e,)]}
    geo = (d.get("plan") or {}).get("geometry")
    if not geo:
        try:
            geo = geometry(DEFAULT_SIZE, float((out["setup"] or {}).get("nozzle") or 0.4))
        except Exception:
            geo = geometry()
    out["geometry"] = geo
    return out


def run(ml, gcmd, run_dir, center, meta):
    raise MechError("the square is printed and measured by hand; it is not a "
                    "test of a run")


def analyze(run_dir, meta):
    return None


def summary_lines(res):
    return []


# ---- writing the file
def cmd_file(ml, gcmd):
    """MOTIONCAL_SQUARE_FILE [SIZE=] NOZZLE_TEMP= BED_TEMP= [FAN=] [MATERIAL=]
    [CHAMBER_TEMP=] [CONFIRMED=1] [CHECK=1] [REQ=]"""
    from .. import tower_print as tp
    from .. import __version__
    req_id = gcmd.get("REQ", "")

    def fail(why):
        try:
            _off(ml, update, ml.data_dir, file_try={
                "req": req_id, "time": time.time(), "ok": False, "error": why})
        except Exception:
            logging.exception("MotionCal square: noting the refusal failed")
        return gcmd.error("MotionCal: the square file was NOT written: %s" % why)
    if _print_state(ml) in ("printing", "paused"):
        raise fail("a print is active")
    req = {"size": gcmd.get("SIZE", None), "material": gcmd.get("MATERIAL", "custom"),
           "nozzle_temp": gcmd.get("NOZZLE_TEMP", None),
           "bed_temp": gcmd.get("BED_TEMP", "0"),
           "chamber_temp": gcmd.get("CHAMBER_TEMP", "0"),
           "fan": gcmd.get("FAN", "100"),
           "confirmed": bool(gcmd.get_int("CONFIRMED", 0)),
           "check": bool(gcmd.get_int("CHECK", 0)),
           "profile": default_profile(skew_now(ml))}
    try:
        kinfo = _kinfo(ml)
        settings = _off(ml, tp.settings_load, ml.data_dir)

        def work():
            text, plan, st = make_file(kinfo, settings, req, __version__,
                                       raw=getattr(ml, "settings", None))
            path = tp.write_file(kinfo.get("gcode_dir"), text, FILE_NAME)
            plan["path"] = path
            tp.settings_store(ml.data_dir, st)
            update(ml.data_dir, plan=plan, file_try={
                "req": req_id, "time": time.time(), "ok": True, "error": ""})
            return plan
        plan = _off(ml, work)
    except tp.Refused as e:
        raise fail(str(e))
    s = plan["summary"]
    ml._msg(gcmd, "%s written to %s: a %s mm square, %s m of filament, about %d "
            "minutes without heating.%s Print it, let it cool on the bed, then "
            "measure it and type the numbers into the Mechanics tab (or "
            "MOTIONCAL_SQUARE_MEASURE AC= BD= AD=)." % (
                FILE_NAME, os.path.dirname(plan["path"]), _n(plan["geometry"]["size"]),
                _n(round(s["filament_mm"] / 1000., 2)),
                max(1, int(round(s["time_s"] / 60.))),
                " It is a check print: skew correction stays on."
                if plan.get("check") else ""))
    for note in plan["notes"] + ([plan["warning"]] if plan.get("warning") else []):
        ml._msg(gcmd, note)


# ---- the print: skew correction off, and back
class PrintGuard:
    """MOTIONCAL_SQUARE_BEGIN / MOTIONCAL_SQUARE_END and the way back.

    BEGIN remembers Klipper's three skew factors and the acceleration limit,
    clears the skew and holds the acceleration to ACCEL (or the printer's own
    limit when that is lower), so that the piece is printed the same way on a
    fast and on a slow printer. Both are put back by END, and also when
    print_stats says cancelled, error or complete after it said printing
    (looked at once a second while a square print is on: stock Klipper sends
    no event for these), when the print is reset, and when the printer goes
    idle while not paused. A second BEGIN while one is on keeps what the
    first remembered. A shutdown or a restart needs nothing put back:
    Klipper starts with the config's limits and without skew until a profile
    is loaded; the break-off is noted for the card.

    BEGIN KEEP=1 stands in a check print: the skew correction is left as the
    start lines set it and only noted, so that the result can say what the
    piece was printed with. The acceleration is held and put back as above."""
    WATCH = 1.0
    EVENTS = (("virtual_sdcard:reset_file", "was reset"),
              ("print_stats:cancelled_printing", "was cancelled"),
              ("print_stats:error_printing", "stopped with an error"),
              ("print_stats:complete_printing", "ended"),
              ("idle_timeout:idle", "went idle"))

    def __init__(self, ml):
        self.ml = ml
        self.printer, self.reactor, self.gcode = ml.printer, ml.reactor, ml.gcode
        self.saved = None               # what BEGIN remembered; None: no print on
        self.timer = None
        self.seen_printing = False
        self.last = None
        reg = getattr(self.printer, "register_event_handler", None)
        if reg is None:
            return
        for ev, how in self.EVENTS:
            reg(ev, (lambda *a, how=how: self._later(how)))
        reg("klippy:shutdown", self._drop)

    def _note(self, **kw):
        try:
            d = dict(load(self.ml.data_dir).get("print") or {})
            d.update(kw)
            _off(self.ml, update, self.ml.data_dir, **{"print": d})
        except Exception:
            logging.exception("MotionCal square: noting the print failed")

    def _accel(self):
        """The acceleration limit in force, or None where it cannot be read."""
        try:
            th = self.printer.lookup_object("toolhead", None)
            a = float(th.get_status(self.reactor.monotonic()).get("max_accel"))
            return a if a > 0. else None
        except Exception:
            return None

    def begin(self, gcmd):
        # the limits held down while the start lines ran are given back (the
        # shaper tower's MOTIONCAL_TOWER_PREPARE stands at the top of the file)
        tower = getattr(self.ml, "tower", None)
        if tower is not None:
            tower.finish(gcmd)
        run = self.gcode.run_script_from_command
        sk = _skew(self.ml)
        keep = bool(gcmd.get_int("KEEP", 0))
        fresh = self.saved is None
        if fresh:
            f = factors(sk) if sk is not None else None
            self.saved = {"factors": f, "keep": keep or sk is None, "check": keep,
                          "accel": self._accel(), "capped": False,
                          "time": time.time()}
            self.seen_printing = _print_state(self.ml) in ("printing", "paused")
            on = bool(f) and any(abs(v) > 1e-12 for v in f)
            self._note(began=self.saved["time"], ended=None, how=None, restored=None,
                       broken=None, problems=[],
                       saved=list(f) if f and not keep else None,
                       kept=list(f) if keep and on else None)
        s = self.saved
        if self.timer is None:
            self.timer = self.reactor.register_timer(
                self._watch, self.reactor.monotonic() + self.WATCH)
        try:
            if s["accel"] and s["accel"] > ACCEL + 0.5:
                run("SET_VELOCITY_LIMIT ACCEL=%d" % ACCEL)
                s["capped"] = True
            if not s["keep"]:
                run("SET_SKEW CLEAR=1")
        except Exception as e:
            if not fresh:
                raise gcmd.error("MotionCal: the square print's settings could not "
                                 "be set again: %s" % (e,))
            _saved, problems = self._put_back(run)
            raise gcmd.error(
                "MotionCal: the square print was NOT started: %s. %s" % (
                    e, "What had been changed was put back." if not problems else
                    "NOT everything could be put back: %s. A Klipper restart loads "
                    "the config's values again." % "; ".join(problems)))
        f = s["factors"]
        on = bool(f) and any(abs(v) > 1e-12 for v in f)
        if not fresh:
            skew = ("A square print was already on: what was remembered then is "
                    "what will be put back.")
        elif sk is None:
            skew = ("The config has no [skew_correction] section, so there is no "
                    "skew correction to switch off.")
        elif s["check"]:
            skew = ("It is a check print: skew correction stays on (%s), and the "
                    "piece will show what is left." % in_degrees(f) if on else
                    "It is a check print, but skew correction is OFF: no profile "
                    "was loaded before this line, so the piece will show the "
                    "printer without correction. Put SKEW_PROFILE LOAD=... into "
                    "the start lines of the file.")
        else:
            skew = "Skew correction is off for this print%s." % (
                (" (it was %s)" % in_degrees(f)) if on else " (it was off already)")
        gcmd.respond_info(
            "MotionCal: square print started. %s%s MOTIONCAL_SQUARE_END puts back "
            "what was changed." % (skew, (
                " Acceleration is held to %d mm/s2 (it was %d)." % (ACCEL, s["accel"]))
                if s["capped"] else ""))

    def end(self, gcmd):
        if self.saved is None:
            gcmd.respond_info("MotionCal: no square print is on; nothing to put back.")
        else:
            self._restore("ended", from_command=True, respond=gcmd.respond_info)
        tower = getattr(self.ml, "tower", None)
        if gcmd.get_int("HOLD", 0) and tower is not None:
            tower.prepare(gcmd, "end")

    def _drop(self, *args):
        """Shutdown (an emergency stop, an error): nothing can be sent, and
        the restart loads the config's values. Noted, so that the card does
        not go on saying that the print is running."""
        if self.saved is not None:
            self.last = {"time": time.time(), "how": "Klipper shut down"}
            note = {"ended": self.last["time"], "how": "was broken off: Klipper "
                    "shut down", "restored": None, "broken": True}

            def work():
                try:
                    d = dict(load(self.ml.data_dir).get("print") or {})
                    d.update(note)
                    update(self.ml.data_dir, **{"print": d})
                except Exception:
                    logging.exception("MotionCal square: noting the shutdown failed")
            try:
                inline = getattr(self.ml, "_inline_work", None)
                if inline is None or inline():
                    work()
                else:
                    import threading
                    threading.Thread(target=work, name="motioncal-square-note",
                                     daemon=True).start()
            except Exception:
                logging.exception("MotionCal square: shutdown note not written")
        self.saved = None
        self._stop_timer()

    def _stop_timer(self):
        t, self.timer = self.timer, None
        if t is not None:
            try:
                self.reactor.unregister_timer(t)
            except Exception:
                pass

    def _later(self, how):
        if self.saved is None:
            return
        if how == "went idle" and _print_state(self.ml) == "paused":
            return
        self.reactor.register_callback(lambda e: self._restore(how))

    def _watch(self, eventtime):
        if self.saved is None:
            return self.reactor.NEVER
        state = _print_state(self.ml)
        if state in ("printing", "paused"):
            self.seen_printing = True
        elif self.seen_printing and state in ("cancelled", "error", "complete",
                                              "standby"):
            self._later({"cancelled": "was cancelled", "error": "stopped with an error",
                         "complete": "ended", "standby": "was reset"}[state])
            return self.reactor.NEVER
        return eventtime + self.WATCH

    # 0.44.0 (E.md 5): after these the skew correction is left off, as after
    # any cancelled print (the user's cancel macro may have cleared it on
    # purpose); only the acceleration is put back
    SKEW_LEFT_OFF = ("was cancelled", "stopped with an error", "was reset")

    def _put_back(self, run, skew=True):
        """Send what puts the remembered state back and read it back; the
        memory is dropped first, so that nothing runs this twice. `run` must
        be a way to run G-code in turn (inside a command, or with the G-code
        mutex held). Returns (what was remembered, the problems as plain
        sentences); (None, []) when somebody else was quicker."""
        saved, self.saved = self.saved, None
        self._stop_timer()
        problems = []
        if saved is None:
            return None, problems
        if saved.get("capped"):
            try:
                run("SET_VELOCITY_LIMIT ACCEL=%.3f" % saved["accel"])
            except Exception as e:
                logging.exception("MotionCal square: SET_VELOCITY_LIMIT failed")
                problems.append("SET_VELOCITY_LIMIT: %s" % (e,))
            now = self._accel()
            if now is None or abs(now - saved["accel"]) > 0.5:
                problems.append("max_accel is %s, was %s" % (
                    _n(now) if now is not None else "unknown", _n(saved["accel"])))
        if not saved["keep"] and skew:
            problems += put_factors(self.ml, saved["factors"], run)
        return saved, problems

    def _restore(self, how, from_command=False, respond=None):
        if self.saved is None:
            return False
        skew = from_command or how not in self.SKEW_LEFT_OFF
        if from_command:
            saved, problems = self._put_back(self.gcode.run_script_from_command)
        else:
            # from the timer or an event: wait for the G-code that is running
            # (a cancel macro) and keep everything else out meanwhile
            get = getattr(self.gcode, "get_mutex", None)
            if get is None:
                saved, problems = self._put_back(self.gcode.run_script, skew)
            else:
                with get():
                    saved, problems = self._put_back(
                        self.gcode.run_script_from_command, skew)
        if saved is None:               # END ran while this waited its turn
            return False
        f = saved["factors"]
        on = bool(f) and any(abs(v) > 1e-12 for v in f)
        parts = []
        left_off = not skew and not saved["keep"]
        if saved["check"]:
            parts.append("Skew correction was left as it was")
        elif left_off:
            parts.append("Skew correction is left off, as after any cancelled "
                         "print%s" % ("; load your profile again (SKEW_PROFILE "
                                      "LOAD=...) before the next print, if its "
                                      "start lines do not" if on else ""))
        elif f is not None:
            parts.append("Skew correction is back as it was: %s"
                         % (in_degrees(f) if on else "off"))
        if saved.get("capped"):
            parts.append("max_accel is back at %s" % _n(saved["accel"]))
        if problems:
            msg = ("MotionCal: the square print %s, but NOT everything is back as "
                   "it was: %s. Load your skew profile again (SKEW_PROFILE "
                   "LOAD=...) or restart Klipper, which loads the config's values."
                   % (how, "; ".join(problems)))
        else:
            msg = "MotionCal: the square print %s.%s" % (
                how, (" " + "; ".join(parts) + " (read back from the printer).")
                if parts else "")
        self.last = {"time": time.time(), "how": how, "problems": problems}
        self._note(ended=self.last["time"], how=how, problems=problems,
                   restored=(not problems) if parts else None,
                   skew_left_off=bool(left_off))
        logging.info(msg)
        try:
            (respond or self.gcode.respond_info)(msg)
        except Exception:
            pass
        return True


def guard_of(ml, make=True):
    g = getattr(ml, "_square_guard", None)
    if g is None and make:
        g = ml._square_guard = PrintGuard(ml)
    return g


def cmd_begin(ml, gcmd):
    """MOTIONCAL_SQUARE_BEGIN: written into the square's print file"""
    guard_of(ml).begin(gcmd)


def cmd_end(ml, gcmd):
    """MOTIONCAL_SQUARE_END [HOLD=1]"""
    guard_of(ml).end(gcmd)


# ---- the measurements
def cmd_measure(ml, gcmd):
    """MOTIONCAL_SQUARE_MEASURE AC= BD= AD= [OX= IX= OY= IY=] [SIZE=] [REQ=]"""
    req = gcmd.get("REQ", "")
    m = {}
    for key in ("ac", "bd", "ad", "ox", "ix", "oy", "iy"):
        v = gcmd.get(key.upper(), None)
        if v is None or str(v).strip() == "":
            m[key] = None
            continue
        try:
            m[key] = float(str(v).replace(",", "."))
        except ValueError:
            m[key] = float("nan")
    d = _off(ml, load, ml.data_dir)
    geo = (d.get("plan") or {}).get("geometry")
    size = gcmd.get_float("SIZE", None, minval=MIN_SIZE, maxval=MAX_SIZE)
    if size is not None or not geo:
        nozzle = 0.4
        try:
            nozzle = float(_kinfo(ml).get("nozzle") or 0.4)
        except Exception:
            pass
        geo = geometry(size or DEFAULT_SIZE, nozzle)
    errors, warnings = check_measurements(m, geo)
    shown = {k: v for k, v in m.items() if v is not None and math.isfinite(v)}
    if errors:
        _off(ml, update, ml.data_dir, **{"try": {
            "req": req, "time": time.time(), "ok": False, "errors": errors,
            "warnings": warnings, "input": shown}})
        raise gcmd.error("MotionCal: the measurements were NOT taken. %s"
                         % " ".join(errors))
    info_ = getattr(ml, "info", None)
    rec = evaluate(m, geo, str((info_ or {}).get("kinematics") or "")
                   if isinstance(info_, dict) else "")
    plan, pr = d.get("plan") or {}, d.get("print") or {}
    rec.update({"id": time.strftime("%Y%m%d-%H%M%S"), "time": time.time(),
                "warnings": warnings, "applied": None, "check": None,
                "file_made": plan.get("made")})
    if plan.get("check") and size is None:
        kept = pr.get("kept") if (pr.get("began") or 0) >= (plan.get("made") or 0) else None
        if kept:
            rec["check"] = {"factors": kept, "text": (
                "This piece is a check print: it was printed with skew correction "
                "on (%s degrees, %s mm over 100 mm). The result is what is left "
                "after that correction, not the printer's whole skew." % (
                    _n(round(math.degrees(math.atan(kept[0])), 3)),
                    _n(round(100. * kept[0], 3))))}
        else:
            warnings.append("The file was written as a check print, but MotionCal "
                            "did not see it printed with skew correction on. If no "
                            "skew profile was loaded when the piece started, the "
                            "result is the printer's whole skew.")
    _off(ml, add_result, ml.data_dir, rec, {
        "req": req, "time": rec["time"], "ok": True, "errors": [],
        "warnings": warnings, "input": shown, "id": rec["id"]})
    for line in ([rec["check"]["text"]] if rec["check"] else []) + result_lines(rec) \
            + warnings:
        ml._msg(gcmd, line)
    if not rec["skew"]["within_reading"] and not rec["check"]:
        ml._msg(gcmd, "To use it: MOTIONCAL_SQUARE_APPLY QUEUE=1 (the Mechanics "
                "tab's Use button). Klipper's own line for these numbers: %s"
                % rec["skew"]["set_skew"])


# ---- using the result
NO_SECTION = ("printer.cfg has no [skew_correction] section, so Klipper has no "
              "skew correction to set. Add a line that says exactly "
              "[skew_correction] to printer.cfg (it needs no options), restart "
              "Klipper, then use the result again. MotionCal does not edit "
              "printer.cfg itself")


def cmd_apply(ml, gcmd):
    """MOTIONCAL_SQUARE_APPLY [ID=] [PROFILE=] [QUEUE=1 | SAVE=1] [REQ=]
    MOTIONCAL_SQUARE_APPLY UNDO=1 (the waiting list's way back)"""
    from .. import cfgsave
    from .. import incsave
    ml._apply_guard(gcmd)
    run = ml.gcode.run_script_from_command
    if gcmd.get_int("UNDO", 0):
        return _undo(ml, gcmd)
    save = bool(gcmd.get_int("SAVE", 0))
    queue = bool(gcmd.get_int("QUEUE", 0)) and not save
    d = _off(ml, load, ml.data_dir)
    results = d.get("results") or []
    rid = gcmd.get("ID", "")
    rec = next((r for r in results if not rid or r.get("id") == rid), None)
    now = skew_now(ml)
    name = gcmd.get("PROFILE", "") or default_profile(now)
    if rec is None:
        raise gcmd.error("MotionCal: there is no measurement to use%s. Type the "
                         "measurements in first (MOTIONCAL_SQUARE_MEASURE)"
                         % ((" with the id %s" % rid) if rid else ""))
    if rec.get("check"):
        raise gcmd.error("MotionCal: this measurement is from a check print, made "
                         "with skew correction on: it shows what is left, not the "
                         "printer's whole skew, so it cannot be used as the "
                         "correction. Nothing changed. To measure again, write the "
                         "normal print file")
    if not PROFILE_OK.fullmatch(name):
        raise gcmd.error("MotionCal: a profile name may hold letters, digits, "
                         "_ . and - only; nothing changed")
    waiting = cfgsave.pending_load(ml.data_dir)
    earlier = next((i for i in waiting if i.get("key") == "skew"), None)
    if earlier and (save or queue) and (earlier.get("before") or {}).get("profile") != name:
        # a skew is waiting under another profile name: back to where that
        # one started, so that one profile is stored and one way back is kept
        _undo(ml, gcmd)
        cfgsave.pending_store(ml.data_dir, [i for i in waiting if i.get("key") != "skew"])
        ml._pending_cache = None
        now = skew_now(ml)
    sk_res = rec["skew"]
    section = "skew_correction %s" % name
    title = "Skew correction: %s degrees (%s mm over 100 mm), profile %s" % (
        _n(round(sk_res["deg"], 3)), _n(round(sk_res["mm_per_100"], 3)), name)
    sk = _skew(ml)
    before_f = factors(sk) if sk is not None else [0., 0., 0.]
    stored = (now.get("profiles") or {}).get(name)
    # The square measures XY only. XZ and YZ of a profile that is stored under
    # this name stay as that profile has them: the skew in force says nothing
    # about them (it is 0 after a restart, and after an end G-code that
    # clears the skew), and SKEW_PROFILE SAVE stores what is in force.
    other = ([stored["xz"], stored["yz"]] if stored and (save or queue)
             else before_f[1:])
    want = {section: {"xy_skew": sk_res["factor"], "xz_skew": other[0],
                      "yz_skew": other[1]}}
    crec = cfgsave.begin(ml.data_dir, "skew", gcmd.get("REQ", ""), want, save, title)

    def fail(message):
        cfgsave.finish(ml.data_dir, crec, cfgsave.FAILED, (), message)
        ml._cfg_cache = None
        return gcmd.error("MotionCal: %s NOT %s. %s" % (
            title, "saved" if save else "changed", message))
    if sk is None:
        raise fail(NO_SECTION + ".")
    before = {"factors": before_f, "profile": name,
              "stored": [stored["xy"], stored["xz"], stored["yz"]] if stored else None}
    try:
        run(sk_res["set_skew"])
    except Exception as e:
        raise fail("Klipper refused the setting: %s" % e)
    got = factors(sk)
    if abs(got[0] - sk_res["factor"]) > 1e-7:
        put_factors(ml, before_f, run)
        raise fail("Klipper worked out a skew of %.6f from %s, MotionCal %.6f. "
                   "The skew was put back as it was." % (
                       got[0], sk_res["set_skew"], sk_res["factor"]))
    if any(abs(a - b) > 1e-12 for a, b in zip(other, got[1:])):
        try:
            run("SET_SKEW " + " ".join(
                "%s=%.9f,%.9f,%.9f" % ((plane,) + lengths_for_factor(v))
                for plane, v in zip(("XZ", "YZ"), other)))
        except Exception as e:
            put_factors(ml, before_f, run)
            raise fail("Klipper refused the XZ and YZ skew of the stored profile: "
                       "%s. The skew was put back as it was." % e)
        got = factors(sk)
        if any(abs(a - b) > 1e-7 for a, b in zip(other, got[1:])):
            put_factors(ml, before_f, run)
            raise fail("The XZ and YZ skew of the stored profile %s could not be "
                       "kept. The skew was put back as it was." % name)
        ml._msg(gcmd, "XZ and YZ skew are kept as the stored profile %s has them "
                "(%s)" % (name, in_degrees([0.] + got[1:]).split(", ", 1)[1]))
    sync_position(ml)
    want[section].update({"xy_skew": got[0], "xz_skew": got[1], "yz_skew": got[2]})
    ml._msg(gcmd, "%s (read back from Klipper)" % title)
    if save or queue:
        try:
            run("SKEW_PROFILE SAVE=%s" % name)
        except Exception as e:
            raise fail("Klipper refused to store the profile: %s. The skew is in "
                       "use until the next restart." % e)
    applied = {"time": time.time(), "profile": name if (save or queue) else "",
               "factor": got[0]}
    try:
        for r in results:
            if r.get("id") == rec.get("id"):
                r["applied"] = applied
        _off(ml, update, ml.data_dir, results=results)
    except Exception:
        logging.exception("MotionCal square: noting the use failed")
    line = "SKEW_PROFILE LOAD=%s" % name
    if not save:
        if queue:
            cfgsave.pending_add(ml.data_dir, {
                "key": "skew", "kind": "skew", "title": title, "want": want,
                "before": before, "undo": ["MOTIONCAL_SQUARE_APPLY UNDO=1"],
                # 0.44.0: which result was used, so that the undo can say
                # so on that result (finding 33)
                "result_id": rec.get("id")})
            ml._pending_cache = None
        cfgsave.finish(ml.data_dir, crec, cfgsave.APPLIED, now=want, queued=queue)
        ml._cfg_cache = None
        ml._msg(gcmd, ("in use now and waiting to be saved. " if queue else
                       "in use until the next restart (not saved, no profile "
                       "stored). ") + "After a restart Klipper starts without "
                "skew correction: it only applies a stored profile when this "
                "line runs: %s. Put it as the last line of your start G-code or "
                "PRINT_START, after homing, gantry levelling and mesh probing"
                % line)
        return
    cfg = incsave.stage(ml)
    for sec, opts in want.items():
        for opt, v in opts.items():
            cfg.set(sec, opt, str(v))
    cfgsave.finish(ml.data_dir, crec, cfgsave.SAVING)
    ml._cfg_cache = None
    ml._msg(gcmd, "saving %s with SAVE_CONFIG; Klipper restarts. Klipper only "
            "applies the profile when this line runs: %s. Put it as the last line "
            "of your start G-code or PRINT_START, after homing, gantry levelling "
            "and mesh probing" % (title, line))
    try:
        incsave.commit(ml, gcmd)
    except Exception as e:
        raise fail("SAVE_CONFIG refused: %s. The skew is in use until the next "
                   "restart." % e)


def _undo(ml, gcmd):
    """The waiting list's "put everything back" for the skew: the profile as
    it was stored before (or gone again), then the skew that was in force."""
    from .. import cfgsave
    run = ml.gcode.run_script_from_command
    item = next((i for i in cfgsave.pending_load(ml.data_dir)
                 if i.get("key") == "skew"), None)
    before = (item or {}).get("before")
    if not before:
        raise gcmd.error("MotionCal: the skew in force before is not known; a "
                         "Klipper restart starts without skew correction")
    if _skew(ml) is None:
        return
    name = before.get("profile") or PROFILE
    problems = []
    if before.get("stored"):
        problems += put_factors(ml, [float(v) for v in before["stored"]], run)
        run("SKEW_PROFILE SAVE=%s" % name)
    else:
        run("SKEW_PROFILE REMOVE=%s" % name)
    problems += put_factors(ml, [float(v) for v in before["factors"]], run)
    if problems:
        raise gcmd.error("MotionCal: the skew correction is not back as it was: %s"
                         % "; ".join(problems))
    _forget_applied(ml, (item or {}).get("result_id"), name)
    ml._msg(gcmd, "skew correction and the profile %s are back as they were" % name)


def _forget_applied(ml, rid, name):
    """After "put everything back" (0.44.0, finding 33): the result that was
    used no longer reads "used, stored as profile ...". rid: the result's id
    as the waiting list noted it; for an entry written before 0.44.0, the
    newest result used with that profile."""
    try:
        d = _off(ml, load, ml.data_dir)
        results = d.get("results") or []
        hit = [r for r in results if rid and r.get("id") == rid]
        if not hit and not rid:
            used = [r for r in results if (r.get("applied") or {}).get("profile") == name]
            used.sort(key=lambda r: (r.get("applied") or {}).get("time") or 0, reverse=True)
            hit = used[:1]
        if not hit:
            return
        for r in hit:
            r["applied"] = None
        _off(ml, update, ml.data_dir, results=results)
    except Exception:
        logging.exception("MotionCal square: noting the undo failed")


COMMANDS = (
    ("SQUARE_FILE", cmd_file,
     "Write the print file for MotionCal's skew and size square into the "
     "G-code folder: [SIZE=] NOZZLE_TEMP= BED_TEMP= [FAN=] [MATERIAL=] "
     "[CHAMBER_TEMP=] [CONFIRMED=1] [CHECK=1 for a check print that leaves "
     "skew correction on]. It uses the start and end lines of the shaper "
     "tower's setup"),
    ("SQUARE_BEGIN", cmd_begin,
     "Written into MotionCal's square print: remembers the skew correction "
     "in force and switches it off for the print"),
    ("SQUARE_END", cmd_end,
     "Puts back the skew correction MOTIONCAL_SQUARE_BEGIN remembered (also "
     "done when the square print is cancelled or fails)"),
    ("SQUARE_MEASURE", cmd_measure,
     "Take the caliper measurements of the printed square: AC= BD= AD= in mm, "
     "and for the sizes OX= IX= OY= IY= (outer and inner width along X and Y). "
     "Reports skew and size; changes nothing"),
    ("SQUARE_APPLY", cmd_apply,
     "Set Klipper's skew correction from the latest measurement (SET_SKEW) and "
     "store it as a skew profile [PROFILE=name]. QUEUE=1 keeps it for "
     "MOTIONCAL_SAVE_PENDING; SAVE=1 saves now with SAVE_CONFIG"),
)
