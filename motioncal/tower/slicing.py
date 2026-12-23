# MotionCal - shaper comparison tower: cutting the model into outlines
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Cuts a triangle mesh with a horizontal plane and joins the cut lines
into closed loops.

Every triangle that the plane passes through gives one short line. Each
line is given a direction from the way the triangle faces (solid on the
left), so the outside of a part comes out anticlockwise and a hole
clockwise. The lines are then chained end to end. Where four lines meet in
one point (a hole touching the outside), the sharpest right turn is taken,
which keeps the two loops apart.
"""
import numpy as np

from .errors import TowerError

KEY = 1e-5          # mm: points closer than this are the same point


def _cut(tris, z):
    """Directed cut lines of all triangles at height z: (m, 2, 2)."""
    zz = tris[:, :, 2]
    # A corner lying exactly on the plane would give half-lines; move the
    # plane by a hair until none does.
    for _ in range(8):
        if not np.any(np.abs(zz - z) < 1e-9):
            break
        z += 1.7e-7
    above = zz > z
    count = above.sum(axis=1)
    hit = (count == 1) | (count == 2)
    t = tris[hit]
    ab = above[hit]
    if not len(t):
        return np.zeros((0, 2, 2))
    # the corner that is alone on its side of the plane
    lone_is_above = ab.sum(axis=1) == 1
    lone = np.where(lone_is_above[:, None], ab, ~ab)
    i0 = np.argmax(lone, axis=1)
    rows = np.arange(len(t))
    p0 = t[rows, i0]
    p1 = t[rows, (i0 + 1) % 3]
    p2 = t[rows, (i0 + 2) % 3]

    def cross(a, b):
        # always worked out from the lower corner to the higher one, so two
        # triangles sharing an edge get the very same point
        swap = a[:, 2] > b[:, 2]
        lo = np.where(swap[:, None], b, a)
        hi = np.where(swap[:, None], a, b)
        f = (z - lo[:, 2]) / (hi[:, 2] - lo[:, 2])
        return lo[:, :2] + f[:, None] * (hi[:, :2] - lo[:, :2])

    a = cross(p0, p1)
    b = cross(p0, p2)
    # direction: solid on the left, i.e. along (z axis) x (outward normal)
    n = np.cross(p1 - p0, p2 - p0)
    want = np.stack([-n[:, 1], n[:, 0]], axis=1)
    flip = ((b - a) * want).sum(axis=1) < 0
    start = np.where(flip[:, None], b, a)
    end = np.where(flip[:, None], a, b)
    seg = np.stack([start, end], axis=1)
    keep = np.hypot(*(seg[:, 1] - seg[:, 0]).T) > 1e-9
    return seg[keep]


def _chain(seg):
    """Join directed lines into closed loops; None when they do not close."""
    keys = np.round(seg / KEY).astype(np.int64).tolist()
    k0 = [tuple(k[0]) for k in keys]
    k1 = [tuple(k[1]) for k in keys]
    starts = {}
    for i in range(len(seg)):
        starts.setdefault(k0[i], []).append(i)
    used = np.zeros(len(seg), dtype=bool)
    loops = []
    for first in range(len(seg)):
        if used[first]:
            continue
        loop = [seg[first][0]]
        cur = first
        first_key = k0[first]
        for _ in range(len(seg) + 1):
            used[cur] = True
            end = seg[cur][1]
            k = k1[cur]
            if k == first_key:
                break
            cands = [i for i in starts.get(k, ()) if not used[i]]
            if not cands:
                return None
            if len(cands) > 1:
                d0 = seg[cur][1] - seg[cur][0]

                def turn(i):
                    d1 = seg[i][1] - seg[i][0]
                    return np.arctan2(d0[0] * d1[1] - d0[1] * d1[0],
                                      d0[0] * d1[0] + d0[1] * d1[1])
                cands.sort(key=turn)          # most clockwise first
            loop.append(end)
            cur = cands[0]
        else:
            return None
        loops.append(np.array(loop))
    return loops


def area(loop):
    """Signed area of a closed loop (positive = anticlockwise)."""
    x, y = loop[:, 0], loop[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def tidy(loop, tol=1e-6):
    """Drop repeated points and points in the middle of a straight run."""
    pts = np.asarray(loop, dtype=float)
    for _ in range(3):
        if len(pts) < 4:
            break
        d = np.hypot(*(pts - np.roll(pts, 1, axis=0)).T)
        pts = pts[d > tol]
        a = pts - np.roll(pts, 1, axis=0)
        b = np.roll(pts, -1, axis=0) - pts
        cr = a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]
        dot = (a * b).sum(axis=1)
        la = np.hypot(a[:, 0], a[:, 1])
        lb = np.hypot(b[:, 0], b[:, 1])
        # straight on: no sideways offset and no doubling back
        straight = (np.abs(cr) <= tol * np.maximum(la, lb)) & (dot > 0)
        if not straight.any():
            break
        pts = pts[~straight]
    return pts


def slice_loops(tris, z):
    """All closed loops of the model at height z, tidied, each an (n, 2)
    array; outsides anticlockwise, holes clockwise."""
    seg = _cut(np.asarray(tris, dtype=float), float(z))
    if not len(seg):
        return []
    loops = _chain(seg)
    if loops is None:
        raise TowerError("The model's outline does not close at height "
                         "%.2f mm; the file may be damaged." % z)
    out = [tidy(l) for l in loops]
    return [l for l in out if len(l) >= 3 and abs(area(l)) > 1e-6]


def outline(tris, z):
    """The outer outline at height z (largest loop, anticlockwise) and the
    number of other loops (holes, islands) that were left out."""
    loops = slice_loops(tris, z)
    if not loops:
        raise TowerError("The model has nothing at height %.2f mm." % z)
    areas = [area(l) for l in loops]
    i = int(np.argmax(np.abs(areas)))
    loop = loops[i]
    if areas[i] < 0:
        loop = loop[::-1].copy()
    return loop, len(loops) - 1
