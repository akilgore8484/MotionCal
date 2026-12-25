# MotionCal - shaper comparison tower: laying out the print
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Turns the ringing tower model and the checked settings into the print.

The model is L-shaped: one leg along X, one along Y, meeting at the corner
with the lowest X and Y. The two long faces on the outside of the L are the
ones ringing is judged on; they are printed exactly as the model has them.
The two faces on the inside of the L carry the model's Y and X letters;
the band ticks go on those, near the far ends of the legs, where each face
is flat over the whole height.

Layers, from the bed up:

* a solid base (1 mm unless set otherwise): the wall plus straight-line
  fill, with the brim around the first layer;
* then one unbroken wall that climbs one layer height per lap ("vase
  mode"). The first climbing lap starts on top of the base, so its flow
  grows from nothing to full over the lap.

Each lap starts at the inside corner of the L, the point of the wall that
is furthest, along the wall, from both judged faces.
"""
import math

import numpy as np

from . import geom
from .errors import TowerError
from .gcode import Writer, bead_area, line_spacing
from .options import MODEL_HEIGHT
from .slicing import area, outline

MODEL_SIZE = (120., 120., MODEL_HEIGHT)
SIZE_TOL = (2., 2., 1.)
MIN_SCALE = 0.6

TICK_DEPTH = 1.5        # mm into the face; the tick is twice as wide
TICK_HEIGHT = 12.       # mm, ends tapered at 45 degrees
TICK_END_GAP = 6.       # mm from the end of the leg to the first tick
TICK_PITCH = 4.5        # mm between ticks
TICK_MIN_PITCH = 3.5
TICK_CLEAR = 1.0        # mm of flat face kept beyond the last tick
INFILL_INSET = 1.25     # line widths from the model surface to fill ends
END_LIFT = 2.           # mm the nozzle is raised after the last lap
FLOW_HINT = 12.         # mm3/s; a rule of thumb for a standard hotend, used
                        # only to word a warning, never to refuse a print
NOT_TOWER = ("This file is not the standard ringing tower from Klipper's "
             "documentation (docs/prints/ringing_tower.stl): %s.")


def check_model(tris):
    """The model moved so its lowest corner is at 0,0,0; refuses another
    model."""
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    size = hi - lo
    for i, name in enumerate("XYZ"):
        if abs(size[i] - MODEL_SIZE[i]) > SIZE_TOL[i]:
            raise TowerError(NOT_TOWER % (
                "it measures %.1f x %.1f x %.1f mm, the tower is 120 x 120 "
                "x 60 mm" % tuple(size)))
    return tris - lo


def faces(loop):
    """Thickness of the two legs and the flat run of each back face,
    measured from the far end of the leg. Refuses a shape that is not the
    L of the tower."""
    xmax, ymax = loop[:, 0].max(), loop[:, 1].max()
    eps = 1e-6
    at_x_end = loop[loop[:, 0] > xmax - eps]
    at_y_end = loop[loop[:, 1] > ymax - eps]
    if len(at_x_end) < 2 or len(at_y_end) < 2:
        raise TowerError(NOT_TOWER % "its legs do not end in flat faces")
    t_x = float(at_x_end[:, 1].max())        # thickness of the leg along X
    t_y = float(at_y_end[:, 0].max())        # thickness of the leg along Y
    if not (2. < t_x < 0.3 * ymax and 2. < t_y < 0.3 * xmax):
        raise TowerError(NOT_TOWER % "it is not L-shaped")
    if abs(area(loop)) > 0.45 * xmax * ymax:
        raise TowerError(NOT_TOWER % "it is not L-shaped")
    # flat run of the back faces: next corner along the face from the leg end
    n = len(loop)
    i = int(np.argmin(np.hypot(loop[:, 0] - xmax, loop[:, 1] - t_x)))
    j = int(np.argmin(np.hypot(loop[:, 0] - t_y, loop[:, 1] - ymax)))
    nxt = loop[(i + 1) % n]                   # anticlockwise: -X along y=t_x
    prv = loop[(j - 1) % n]                   # arriving in +Y along x=t_y
    if abs(nxt[1] - t_x) > 1e-6 or abs(prv[0] - t_y) > 1e-6:
        raise TowerError(NOT_TOWER % "its back faces are not flat at the "
                         "ends of the legs")
    return {"t_x": t_x, "t_y": t_y, "xmax": float(xmax), "ymax": float(ymax),
            "run_x": float(xmax - nxt[0]), "run_y": float(ymax - prv[1])}


def notch(loop, c, depth):
    """A V-shaped notch `depth` deep and twice as wide, cut into the solid
    at point c of an anticlockwise loop's straight edge. The loop is
    returned unchanged (and False) when no edge is straight there."""
    c = np.asarray(c, dtype=float)
    n = len(loop)
    for i in range(n):
        a, b = loop[i], loop[(i + 1) % n]
        v = b - a
        ln = math.hypot(v[0], v[1])
        if ln < 2. * depth:
            continue
        u = v / ln
        t = float((c - a).dot(u))
        off = abs(float((c - a)[0] * u[1] - (c - a)[1] * u[0]))
        if off > 1e-6 or t < depth + 1e-6 or t > ln - depth - 1e-6:
            continue
        inward = np.array([-u[1], u[0]])      # solid is on the left
        pts = np.array([c - depth * u, c + depth * inward, c + depth * u])
        return np.concatenate([loop[:i + 1], pts, loop[i + 1:]]), True
    return loop, False


def tick_depth(z, z0, z1):
    """Depth of a tick at height z: full in the middle, tapering to
    nothing at 45 degrees at both ends, so no layer overhangs the one
    below by more than it is tall."""
    return max(0., min(TICK_DEPTH, z - z0, z1 - z))


def _start_at(loop, point):
    i = int(np.argmin(np.hypot(*(loop - np.asarray(point)).T)))
    return np.roll(loop, -i, axis=0)


def _fill_order(segs, pos):
    """Print order for fill lines: always the nearest free end next."""
    if not segs:
        return []
    ends = np.array(segs)                      # (n, 2, 2)
    free = np.ones(len(segs), dtype=bool)
    out = []
    pos = np.asarray(pos, dtype=float)
    for _ in range(len(segs)):
        d = np.hypot(*(ends - pos).transpose(2, 0, 1))
        d[~free] = np.inf
        k = int(np.argmin(d))
        i, e = divmod(k, 2)
        seg = ends[i] if e == 0 else ends[i][::-1]
        out.append(seg)
        free[i] = False
        pos = seg[1]
    return out


def layout(tris, o):
    """Everything that is decided before a line is written."""
    h = o["layer_height"]
    w = o["line_width"]
    sp = line_spacing(w, h)
    layers = int(math.floor(MODEL_HEIGHT / h + 1e-6))
    top = layers * h
    brim_loops = int(round(o["brim"] / sp)) if o["brim"] > 0 else 0
    reach = brim_loops * sp                    # printed brim beyond the surface
    bx, by = o["bed"]["x"], o["bed"]["y"]
    scale = 1.
    for lo, hi in (bx, by):
        room = (hi - lo) - 2. * o["margin"] - 2. * reach
        scale = min(scale, room / 120.)
    if scale < MIN_SCALE - 1e-9:
        need = MIN_SCALE * 120. + 2. * reach + 2. * o["margin"]
        raise TowerError(
            "The bed is too small for the tower: it would have to be "
            "printed at %d %% of its size, and below %d %% the legs get too "
            "short to judge ringing. The bed needs to be at least %.0f mm "
            "in X and Y with this brim." % (max(0, int(scale * 100)),
                                           int(MIN_SCALE * 100), need))
    scale = math.floor(scale * 1000.) / 1000.
    size = [120. * scale, 120. * scale, top]
    origin = (0.5 * (bx[0] + bx[1]) - 0.5 * size[0],
              0.5 * (by[0] + by[1]) - 0.5 * size[1])
    base = int(round(o["base_height"] / h))
    flat = max(1, base)                        # layers printed level
    ref = int(round(o["ref_height"] / h))
    band_layers = (layers - ref) / float(o["bands"])
    starts = [0] + [ref + int(round(k * band_layers)) for k in range(o["bands"])]
    band_z = [[round(starts[k] * h, 4),
               round((starts[k + 1] if k + 1 < len(starts) else layers) * h, 4)]
              for k in range(len(starts))]
    if starts[1] < flat + 1:
        raise TowerError("The reference band is too short for the base.")
    return {"h": h, "w": w, "sp": sp, "layers": layers, "top": top,
            "brim_loops": brim_loops, "reach": reach, "scale": scale,
            "size": size, "origin": origin, "base": base, "flat": flat,
            "starts": starts, "band_z": band_z}


def outlines(tris, lay):
    """The model's outer outline for every layer, scaled, with the number
    of loops that were left out."""
    out = []
    skipped = 0
    s = lay["scale"]
    for i in range(lay["layers"]):
        z = min((i + 0.5) * lay["h"], MODEL_HEIGHT - 1e-3)
        loop, extra = outline(tris, z)
        skipped += extra
        out.append(loop * s)
    return out, skipped


def place_ticks(loops, lay, o):
    """Where the ticks go: per band a list of ticks, each with its face,
    centre point (model coordinates) and height range."""
    warnings = []
    if not o["ticks"]:
        return [], [], warnings
    info = [faces(l) for l in loops[lay["starts"][1]:]]
    f0 = faces(loops[0])
    run = {"x": min(f["run_x"] for f in info), "y": min(f["run_y"] for f in info)}
    half = TICK_DEPTH
    pitch = {}
    for leg in ("x", "y"):
        most = max(len(lay["starts"]) - 2, 0)        # ticks beyond the first
        need = TICK_END_GAP + half + TICK_CLEAR
        p = TICK_PITCH
        if most and need + most * p > run[leg]:
            p = (run[leg] - need) / most
        if (most and p < TICK_MIN_PITCH) or need > run[leg]:
            warnings.append(
                "The band ticks were left off the face with the %s letter: "
                "there is not enough flat face for them at this size."
                % ("Y" if leg == "x" else "X"))
            pitch[leg] = None
        else:
            pitch[leg] = p
    ticks, per_layer = [], [[] for _ in loops]
    h = lay["h"]
    for band in range(1, len(lay["starts"])):
        z_lo, z_hi = lay["band_z"][band]
        tall = min(TICK_HEIGHT, (z_hi - z_lo) - 2.)
        z0 = 0.5 * (z_lo + z_hi) - 0.5 * tall
        z1 = z0 + tall
        for k in range(band):
            for leg in ("x", "y"):
                if pitch[leg] is None:
                    continue
                along = TICK_END_GAP + k * pitch[leg]
                if leg == "x":      # back face of the leg along X: Y letter
                    c = (f0["xmax"] - along, f0["t_x"])
                else:               # back face of the leg along Y: X letter
                    c = (f0["t_y"], f0["ymax"] - along)
                ticks.append({"band": band, "letter": "Y" if leg == "x" else "X",
                              "model_xy": [round(c[0], 3), round(c[1], 3)],
                              "z": [round(z0, 3), round(z1, 3)],
                              "depth": TICK_DEPTH, "width": 2. * TICK_DEPTH})
                for i in range(len(loops)):
                    d = tick_depth((i + 0.5) * h, z0, z1)
                    if d > 0.05:
                        per_layer[i].append((c, d))
    return ticks, per_layer, warnings


def _one_piece(loop, inset):
    parts = [l for l in geom.offset(loop, -inset) if abs(area(l)) > 0.05]
    return len(parts) == 1


def too_wide(loop, lay, o, z):
    """The error for a line too wide to follow the outline in one piece:
    says how wide a line this size of tower takes and what bed a tower for
    this line would need."""
    w = lay["w"]
    lo, hi = 0.05, 0.5 * w                 # half widths: fits / does not fit
    if not _one_piece(loop, lo):
        return TowerError("The tower's outline cannot be followed by one "
                          "wall at %.1f mm height." % z)
    for _ in range(12):
        mid = 0.5 * (lo + hi)
        if _one_piece(loop, mid):
            lo = mid
        else:
            hi = mid
    fits = math.floor(2. * lo * 20.) / 20.     # widest line, in 0.05 steps
    need = lay["scale"] * w / (2. * lo) * 1.02
    text = ("A line %.2f mm wide (%.2g mm nozzle) is too wide for the tower "
            "at %.0f %% of its size: at the model's narrowest place, next to "
            "the notch, the two walls of a leg would merge and part of the "
            "wall would be left out. At this size the line can be at most "
            "%.2f mm wide." % (w, o["nozzle"], lay["scale"] * 100., fits))
    if need <= 1.:
        bed = need * 120. + 2. * lay["reach"] + 2. * o["margin"]
        text += (" With this line the tower has to be printed at %.0f %% or "
                 "more, which takes a bed of at least %.0f mm in X and Y "
                 "with this brim." % (math.ceil(need * 100.), math.ceil(bed)))
    else:
        text += (" Even at full size this line is too wide; use a narrower "
                 "line or a smaller nozzle.")
    return TowerError(text)


def build_print(tris, o):
    tris = check_model(tris)
    lay = layout(tris, o)
    h, w, sp = lay["h"], lay["w"], lay["sp"]
    loops, skipped = outlines(tris, lay)
    if skipped:
        raise TowerError(NOT_TOWER % (
            "it has separate parts or holes that a single wall cannot "
            "follow"))
    f0 = faces(loops[0])
    ticks, per_layer, warnings = place_ticks(loops, lay, o)
    if lay["scale"] < 0.9995:
        warnings.append(
            "The tower is printed at %.1f %% of its size in X and Y so that "
            "it fits the bed with its brim. Its height is unchanged."
            % (lay["scale"] * 100.))
    for i in list(range(0, len(loops), 6)) + [len(loops) - 1]:
        if not _one_piece(loops[i], w - 0.05):
            warnings.append(
                "At this size and line width the two walls of a leg touch "
                "or overlap at the model's narrowest place, next to the "
                "notch. Expect a rough spot there.")
            break
    flow = bead_area(w, h) * o["speed"] * o["flow"]
    if flow > FLOW_HINT:
        warnings.append(
            "This print asks for %.0f mm3 of plastic per second at the wall "
            "speed. That is more than many standard hotends melt; lower the "
            "speed if yours cannot keep up." % flow)
    if abs(lay["top"] - MODEL_HEIGHT) > 1e-6:
        warnings.append("With this layer height the tower ends at %.2f mm."
                        % lay["top"])
    bx, by = o["bed"]["x"], o["bed"]["y"]
    half = 0.5 * w
    keep = o["margin"] + half - 0.002          # nozzle centre, with rounding room
    box = (bx[0] + keep, bx[1] - keep, by[0] + keep, by[1] - keep)
    wr = Writer(o, lay["origin"], box)
    corner = (f0["t_y"] - half, f0["t_x"] - half)       # inside corner of the L

    def wall(i):
        loop = loops[i]
        missed = 0
        for c, d in per_layer[i] if per_layer else ():
            loop, ok = notch(loop, c, d)
            missed += 0 if ok else 1
        inner = geom.offset(loop, -half)
        if not inner and loop is not loops[i]:
            # never lose the print over a tick: go on without it here
            missed += 1
            loop = loops[i]
            inner = geom.offset(loop, -half)
        if not inner:
            raise TowerError("The wall could not be laid out at %.2f mm."
                             % ((i + 0.5) * h))
        # One wall has to follow the whole outline. A line too wide for a
        # narrow place splits the wall or cuts a stretch off; printing what
        # is left would put later layers over air, so nothing is printed.
        real = [l for l in inner if abs(area(l)) > 0.05]
        if len(real) != 1:
            raise too_wide(loops[i], lay, o, (i + 0.5) * h)
        away = geom.dist_to_outline(loop, real[0])
        if float(away.max()) > w + 1.:
            raise too_wide(loops[i], lay, o, (i + 0.5) * h)
        return real, loop, missed

    missed_ticks = 0
    wr.comment("MotionCal shaper comparison tower")
    wr.raw(o["start"])
    wr.raw(["G21", "G90", "M83", "G92 E0"])
    wr.comment("MOTIONCAL band 0")
    wr.insert(o["band_start"][0])
    # ---- level layers: brim, wall, fill ---------------------------------
    for i in range(lay["flat"]):
        z = (i + 1) * h
        speed = o["first_speed"] if i == 0 else o["speed"]
        if i == 1:
            wr.insert(o["after_first_layer"])
        if i == 2 and o["fan"] > 0:
            wr.raw(["M106 S%d" % int(round(255 * o["fan"]))])
        wr.comment("LAYER %d Z%.3f (base)" % (i + 1, z))
        inner, surface, missed = wall(i)
        missed_ticks += missed
        first = True
        if i == 0:
            for k in range(lay["brim_loops"], 0, -1):
                ring = geom.offset(surface, k * sp - half)
                if not ring:
                    warnings.append("One brim line could not be laid out "
                                    "and was left out.")
                    continue
                ring = _start_at(ring[0], corner)
                if first:
                    wr.retract()
                    wr.lift(z + 0.6)
                    wr.travel(ring[0], long_hop=0.)
                    wr.lift(z)
                    first = False
                wr.polyline(ring, speed, closed=True)
        for k, lp in enumerate(inner):
            lp = _start_at(lp, corner)
            if first:
                wr.retract()
                wr.lift(z + 0.6)
                wr.travel(lp[0], long_hop=0.)
                first = False
            wr.lift(z)
            wr.polyline(lp, speed, closed=True)
        if i < lay["base"]:
            region = geom.offset(surface, -INFILL_INSET * w)
            segs = geom.fill_lines(region, sp, 45. if i % 2 == 0 else 135.)
            pos = (wr.x - wr.ox, wr.y - wr.oy)
            for seg in _fill_order(segs, pos):
                gap = math.hypot(seg[0][0] - (wr.x - wr.ox),
                                 seg[0][1] - (wr.y - wr.oy))
                if 1e-9 < gap <= 1.6 * sp and _joined(wr, seg, region):
                    wr.line(seg[0], speed)
                else:
                    wr.travel(seg[0])
                wr.line(seg[1], speed)
    # ---- climbing wall --------------------------------------------------
    band = 1
    for i in range(lay["flat"], lay["layers"]):
        if i == 1:
            wr.insert(o["after_first_layer"])
        if i == 2 and o["fan"] > 0:
            wr.raw(["M106 S%d" % int(round(255 * o["fan"]))])
        inner, surface, missed = wall(i)
        missed_ticks += missed
        lp = _start_at(inner[0], corner)
        pts = np.concatenate([lp, lp[:1]])
        if i == lay["flat"]:
            # the flow grows along this lap: cut long straights into short
            # pieces so that it grows smoothly along them too
            fine = [pts[0]]
            for a, b in zip(pts[:-1], pts[1:]):
                n = max(1, int(math.ceil(math.hypot(*(b - a)) / 5.)))
                fine.extend(a + (b - a) * (k / float(n)) for k in range(1, n + 1))
            pts = np.array(fine)
        seg = np.hypot(*np.diff(pts, axis=0).T)
        total = float(seg.sum())
        z0 = i * h
        if i == lay["flat"]:
            wr.travel(pts[0])
            wr.lift(z0)
        elif math.hypot(wr.x - wr.ox - pts[0][0], wr.y - wr.oy - pts[0][1]) > 1e-3:
            wr.line(pts[0], o["speed"], z=z0)
        while band < len(lay["starts"]) and lay["starts"][band] <= i:
            wr.comment("MOTIONCAL band %d" % band)
            wr.insert(o["band_start"][band])
            band += 1
        wr.comment("LAYER %d Z%.3f" % (i + 1, z0 + h))
        run = 0.
        for k in range(1, len(pts)):
            mid = (run + 0.5 * seg[k - 1]) / total
            run += seg[k - 1]
            factor = mid if i == lay["flat"] else 1.
            wr.line(pts[k], o["speed"], z=z0 + h * run / total, factor=factor)
    # ---- finish ---------------------------------------------------------
    # 0.44.1 (audit S3 C3): the object ends before the retract and the lift,
    # so that excluding it cannot drop them
    wr.raw(o.get("object_end") or [])
    wr.retract()
    up = lay["top"] + END_LIFT
    if o["z_max"] is not None:
        up = min(up, o["z_max"])
    room = up - lay["top"]
    if room > 1e-6:
        wr.lift(up)
    if room < 0.5:
        warnings.append(
            "The printer's Z travel leaves %s above the finished tower, so "
            "the nozzle is %s when the end lines start. Make sure they move "
            "it straight away from the print."
            % ("no room" if room <= 1e-6 else "only %.1f mm" % room,
               "still on the top edge" if room <= 1e-6 else "barely lifted"))
    if o["fan"] > 0:
        wr.raw(["M107"])
    wr.raw(o["end"])
    if missed_ticks:
        warnings.append("Some band ticks could not be cut where planned "
                        "(%d layer places); the print is otherwise complete."
                        % missed_ticks)
    summary = {
        "size": [round(v, 4) for v in lay["size"]],
        "scale": lay["scale"],
        "layers": lay["layers"],
        "band_z": lay["band_z"],
        "filament_mm": round(wr.filament, 1),
        "time_s": round(wr.seconds(), 0),
        "min_xy": [round(v, 3) for v in wr.lo],
        "max_xy": [round(v, 3) for v in wr.hi],
        "ticks": [dict(t, xy=[round(t["model_xy"][0] + lay["origin"][0], 3),
                              round(t["model_xy"][1] + lay["origin"][1], 3)])
                  for t in ticks],
        "warnings": warnings,
        # extras, beyond the fixed list
        "origin": [round(v, 3) for v in lay["origin"]],
        "base_layers": lay["base"],
        "brim_lines": lay["brim_loops"],
        "path_mm": round(wr.path, 1),
        "line_width": w,
        "layer_height": h,
        "bead_area_mm2": round(bead_area(w, h), 5),
        "loops_left_out": skipped,
        "time_counts_acceleration": bool(o["accel"]),
        "flow_mm3_s": round(flow, 2),
        "end_lift": round(max(0., room), 4),
    }
    return "\n".join(wr.lines) + "\n", summary


def _joined(wr, seg, region):
    """May the nozzle print straight to the start of the next fill line?
    Only when the short link stays in the filled area or runs along its
    edge (fill lines end on that edge, so most links do)."""
    a = np.array([wr.x - wr.ox, wr.y - wr.oy])
    mid = 0.5 * (a + seg[0])
    if geom.inside(mid, region)[0]:
        return True
    return min(float(geom.dist_to_outline(mid, l)[0]) for l in region) < 0.05
