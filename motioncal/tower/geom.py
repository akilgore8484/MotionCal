# MotionCal - shaper comparison tower: flat geometry helpers
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Polygon helpers for the tower print: growing/shrinking an outline by a
fixed distance, inside/outside tests and straight-line filling.

Growing or shrinking ("offsetting") works like this:

1. every edge is moved sideways by the distance; where two moved edges
   leave a gap at a corner, the gap is closed with a sharp corner or, for
   very pointed corners, a short arc;
2. the resulting curve crosses itself wherever the outline has a narrow
   place; it is cut at every crossing;
3. a piece is kept only when it really is the asked distance away from the
   whole original outline (and on the asked side of it);
4. the kept pieces are joined into closed loops.

That is slower than a clipping library, but it is short, has no special
cases for the outline's shape, and the outlines here have a few dozen
corners.
"""
import math

import numpy as np

from .slicing import area, tidy

MITER_LIMIT = 2.0        # sharp corner allowed up to this many distances
ARC_STEP = math.radians(20.)


def simplify(loop, tol=0.03):
    """Drop corners that stand out of the line through their neighbours by
    less than tol (mm), smallest first. Details that small cannot be
    printed, and they make offsetting needlessly delicate."""
    pts = tidy(loop)
    while len(pts) > 4:
        a = np.roll(pts, 1, axis=0)
        b = np.roll(pts, -1, axis=0)
        ab = b - a
        ll = (ab * ab).sum(axis=1)
        safe = np.where(ll > 1e-24, ll, 1.)
        t = np.clip(((pts - a) * ab).sum(axis=1) / safe, 0., 1.)
        dev = np.hypot(*(pts - (a + t[:, None] * ab)).T)
        i = int(np.argmin(dev))
        if dev[i] >= tol:
            break
        pts = np.delete(pts, i, axis=0)
    return pts


def edges(loop):
    a = np.asarray(loop, dtype=float)
    return a, np.roll(a, -1, axis=0)


def length(loop):
    a, b = edges(loop)
    return float(np.hypot(*(b - a).T).sum())


def dist_to_outline(pts, loop):
    """Shortest distance from each point to the outline of a loop."""
    p = np.atleast_2d(np.asarray(pts, dtype=float))
    a, b = edges(loop)
    ab = b - a
    ll = (ab * ab).sum(axis=1)
    ll = np.where(ll > 0, ll, 1.)
    ap = p[:, None, :] - a[None, :, :]
    t = np.clip((ap * ab[None]).sum(axis=2) / ll[None], 0., 1.)
    d = ap - t[:, :, None] * ab[None]
    return np.sqrt((d * d).sum(axis=2)).min(axis=1)


def inside(pts, loops):
    """Even-odd test: is each point inside the area bounded by the loops?"""
    p = np.atleast_2d(np.asarray(pts, dtype=float))
    odd = np.zeros(len(p), dtype=bool)
    if isinstance(loops, np.ndarray):
        loops = [loops]
    for loop in loops:
        a, b = edges(loop)
        ay, by = a[:, 1][None], b[:, 1][None]
        py = p[:, 1][:, None]
        cross = (ay > py) != (by > py)
        # an edge that crosses the point's height is never level, so its
        # rise is not zero; level edges get a harmless 1 and are masked out
        rise = np.where(cross, by - ay, 1.)
        x = a[:, 0][None] + (py - ay) * (b[:, 0] - a[:, 0])[None] / rise
        odd ^= ((cross & (x > p[:, 0][:, None])).sum(axis=1) % 2).astype(bool)
    return odd


def _raw_offset(loop, d):
    """The loop with every edge moved sideways by d (outward for an
    anticlockwise loop when d > 0), corners joined; crosses itself."""
    a, b = edges(loop)
    v = b - a
    ln = np.hypot(v[:, 0], v[:, 1])
    nrm = np.stack([v[:, 1], -v[:, 0]], axis=1) / ln[:, None]
    n = len(a)
    out = []
    for i in range(n):
        j = (i - 1) % n                      # edge before corner i
        p = a[i]
        n0, n1 = nrm[j], nrm[i]
        cr = v[j][0] * v[i][1] - v[j][1] * v[i][0]
        dt = float((n0 * n1).sum())
        opens = cr * d > 1e-12               # the moved edges leave a gap
        if opens:
            half = 0.5 * math.acos(max(-1., min(1., dt)))
            reach = 1. / max(math.cos(half), 1e-9)
            if reach <= MITER_LIMIT:
                m = n0 + n1
                m /= math.hypot(m[0], m[1])
                out.append(p + d * m * reach)
            else:
                steps = max(2, int(math.ceil(2. * half / ARC_STEP)))
                a0 = math.atan2(n0[1], n0[0])
                sweep = 2. * half * (1. if cr > 0 else -1.)
                r = abs(d) / math.cos(abs(sweep) / steps / 2.)
                sgn = 1. if d > 0 else -1.
                out.append(p + d * n0)
                for k in range(steps):
                    ang = a0 + sweep * (k + 0.5) / steps
                    out.append(p + sgn * r * np.array([math.cos(ang),
                                                       math.sin(ang)]))
                out.append(p + d * n1)
        else:
            out.append(p + d * n0)
            out.append(p + d * n1)
    return tidy(np.array(out), tol=1e-9)


def _crossings(a, b):
    """For a closed chain of segments a[i]->b[i]: for each segment the list
    of positions (0..1) where another segment crosses it."""
    n = len(a)
    r = b - a
    cuts = [[] for _ in range(n)]
    den = r[:, None, 0] * r[None, :, 1] - r[:, None, 1] * r[None, :, 0]
    qp = a[None, :, :] - a[:, None, :]
    meet = np.abs(den) > 1e-14              # parallel segments never cross
    safe = np.where(meet, den, 1.)
    t = (qp[:, :, 0] * r[None, :, 1] - qp[:, :, 1] * r[None, :, 0]) / safe
    u = (qp[:, :, 0] * r[:, None, 1] - qp[:, :, 1] * r[:, None, 0]) / safe
    e = 1e-12
    ok = meet & (t > -e) & (t < 1 + e) & (u > -e) & (u < 1 + e)
    idx = np.arange(n)
    ok[idx, idx] = False
    ii, jj = np.nonzero(ok)
    for i, j in zip(ii, jj):
        cuts[i].append(float(min(1., max(0., t[i, j]))))
    return cuts


def offset(loop, d, key=1e-6):
    """Loops at distance d from an anticlockwise outline: outside it for
    d > 0, inside for d < 0. Largest first; an empty list when nothing is
    left. Loops keep the direction of the outline; holes come out
    clockwise."""
    loop = simplify(np.asarray(loop, dtype=float))
    if abs(d) < 1e-9:
        return [loop]
    if area(loop) < 0:
        loop = loop[::-1].copy()
    raw = _raw_offset(loop, d)
    if len(raw) < 3:
        return []
    a, b = edges(raw)
    cuts = _crossings(a, b)
    pa, pb = [], []
    for i in range(len(a)):
        ts = sorted(set([0.] + cuts[i] + [1.]))
        for t0, t1 in zip(ts[:-1], ts[1:]):
            if t1 - t0 < 1e-12:
                continue
            pa.append(a[i] + t0 * (b[i] - a[i]))
            pb.append(a[i] + t1 * (b[i] - a[i]))
    pa, pb = np.array(pa), np.array(pb)
    mid = 0.5 * (pa + pb)
    far = dist_to_outline(mid, loop) >= abs(d) - 1e-7
    side = inside(mid, loop) == (d < 0)
    keep = far & side & (np.hypot(*(pb - pa).T) > 1e-6)
    pa, pb = pa[keep], pb[keep]
    if not len(pa):
        return []

    def keys(p):
        return [tuple(r) for r in np.round(p / key).astype(np.int64).tolist()]
    # the same piece twice (two moved edges lying on top of each other)
    seen, uniq = set(), []
    for i, kk in enumerate(zip(keys(pa), keys(pb))):
        if kk[0] != kk[1] and kk not in seen:
            seen.add(kk)
            uniq.append(i)
    pa, pb = pa[uniq], pb[uniq]
    ka, kb = keys(pa), keys(pb)
    starts = {}
    for i in range(len(pa)):
        starts.setdefault(ka[i], []).append(i)
    used = np.zeros(len(pa), dtype=bool)
    # Where the kept pieces fork (a sharp corner's point reaches past a
    # neighbouring piece), follow the outer edge of the grown shape, or the
    # inner edge of the shrunk one: the tightest turn away from the shape.
    sign = -1. if d > 0 else 1.

    def turn(cur, i):
        d0 = pb[cur] - pa[cur]
        d1 = pb[i] - pa[i]
        return sign * math.atan2(d0[0] * d1[1] - d0[1] * d1[0],
                                 d0[0] * d1[0] + d0[1] * d1[1])
    loops = []
    for first in range(len(pa)):
        if used[first]:
            continue
        pts = [pa[first]]
        at = {ka[first]: 0}
        cur = first
        for _ in range(len(pa) + 1):
            used[cur] = True
            end = pb[cur]
            ke = kb[cur]
            if ke in at:                      # came back onto this chain
                lp = tidy(np.array(pts[at[ke]:]), tol=1e-7)
                if len(lp) >= 3 and abs(area(lp)) > 1e-6:
                    loops.append(lp)
                break
            cands = [i for i in starts.get(ke, ()) if not used[i]]
            if not cands:
                # tolerate rounding: nearest free start within a hair
                free = np.nonzero(~used)[0]
                if len(free):
                    dd = np.hypot(*(pa[free] - end).T)
                    m = int(np.argmin(dd))
                    if dd[m] < 1e-4:
                        cands = [int(free[m])]
            if not cands:
                if math.hypot(*(end - pts[0])) < 1e-4:
                    lp = tidy(np.array(pts), tol=1e-7)
                    if len(lp) >= 3 and abs(area(lp)) > 1e-6:
                        loops.append(lp)
                break                         # a loose end: dropped
            if len(cands) > 1:
                cands.sort(key=lambda i: -turn(cur, i))
            at[ke] = len(pts)
            pts.append(end)
            cur = cands[0]
    loops.sort(key=lambda l: -abs(area(l)))
    return loops


def fill_lines(loops, spacing, angle_deg):
    """Parallel lines `spacing` apart at the given angle, cut to the inside
    of the loops (even-odd). Returns a list of (2, 2) arrays."""
    if not loops:
        return []
    ang = math.radians(angle_deg)
    c, s = math.cos(ang), math.sin(ang)
    rot = np.array([[c, s], [-s, c]])            # turns the lines level
    rl = [np.asarray(l, dtype=float).dot(rot.T) for l in loops]
    ys = np.concatenate([l[:, 1] for l in rl])
    lo, hi = float(ys.min()), float(ys.max())
    n = int(math.floor((hi - lo) / spacing))
    if n < 1:
        return []
    start = lo + 0.5 * ((hi - lo) - (n - 1) * spacing) if n > 1 else 0.5 * (lo + hi)
    out = []
    for i in range(n):
        y = start + i * spacing
        xs = []
        for l in rl:
            a, b = edges(l)
            hit = (a[:, 1] > y) != (b[:, 1] > y)
            if hit.any():
                aa, bb = a[hit], b[hit]
                xs.extend(aa[:, 0] + (y - aa[:, 1]) * (bb[:, 0] - aa[:, 0])
                          / (bb[:, 1] - aa[:, 1]))
        xs.sort()
        for x0, x1 in zip(xs[0::2], xs[1::2]):
            if x1 - x0 > 1e-6:
                seg = np.array([[x0, y], [x1, y]]).dot(rot)
                out.append(seg)
    return out
