# MotionCal - shaper comparison tower: writing the G-code lines
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Writes moves as G-code and keeps the books while doing so: filament
used, path length, time, and the furthest point reached.

The amount of filament for a printed line follows the usual model of a
flattened bead, a rectangle with half-round ends:

    area  = h * (w - h) + pi * (h / 2)^2          mm^2 of bead
    E     = length * area * flow / (pi * d^2 / 4) mm of filament

with h the layer height, w the line width and d the filament diameter.
Lengths are measured between the rounded coordinates that are actually
written, so a move never gets more filament than its written length earns.
"""
import math

from .errors import TowerError


def bead_area(width, height):
    return height * (width - height) + math.pi * (height / 2.) ** 2


def e_per_mm(width, height, filament, flow=1.):
    return bead_area(width, height) * flow / (math.pi * filament ** 2 / 4.)


def line_spacing(width, height):
    """Centre distance of neighbouring lines that just fuse."""
    return width - height * (1. - math.pi / 4.)


class Writer:
    def __init__(self, o, origin, box):
        self.lines = []
        self.o = o
        self.ox, self.oy = origin
        self.box = box                  # x0, x1, y0, y1 allowed for the nozzle
        self.epm = e_per_mm(o["line_width"], o["layer_height"], o["filament"],
                            o["flow"])
        self.x = self.y = self.z = None
        self.f = None
        self.retracted = False
        self.filament = 0.              # mm fed forward for printed lines
        self.e_sum = 0.                 # sum of every E value written
        self.path = 0.                  # mm of printed line
        self.time = 0.                  # lifts and retractions only
        self.moves = []                 # (ux, uy, length, speed) or None
        self.lo = [math.inf, math.inf]
        self.hi = [-math.inf, -math.inf]

    def raw(self, lines):
        self.lines.extend(lines)
        if lines:
            self.moves.append(None)     # whatever these do, the nozzle stops

    def insert(self, lines):
        """Lines handed in from outside, in the middle of the print. They
        may leave another speed or another positioning mode behind, so the
        modes are stated again and the next move states its speed again."""
        if not lines:
            return
        self.raw(lines)
        self.lines.extend(["G90", "M83"])
        self.f = None

    def comment(self, text):
        self.lines.append("; " + text)

    def _f(self, speed):
        f = int(round(speed * 60.))
        if f != self.f:
            self.f = f
            return " F%d" % f
        return ""

    def _xy(self, p):
        x = round(float(p[0]) + self.ox, 3)
        y = round(float(p[1]) + self.oy, 3)
        if not (math.isfinite(x) and math.isfinite(y)):
            raise TowerError("The tower path came out with an invalid "
                             "position; nothing was written.")
        x0, x1, y0, y1 = self.box
        if x < x0 - 1e-6 or x > x1 + 1e-6 or y < y0 - 1e-6 or y > y1 + 1e-6:
            raise TowerError("The tower path would leave the bed at X%.2f "
                             "Y%.2f; nothing was written." % (x, y))
        return x, y

    def lift(self, z, speed=10.):
        z = round(z, 4)
        if self.z is not None and abs(z - self.z) < 1e-9:
            return
        if self.z is not None:
            self.time += abs(z - self.z) / speed
        self.moves.append(None)
        self.z = z
        self.lines.append("G1 Z%.4f%s" % (z, self._f(speed)))

    def retract(self):
        r = self.o["retract"]
        if r > 0 and not self.retracted:
            self.lines.append("G1 E-%.5f%s" % (r, self._f(self.o["retract_speed"])))
            self.e_sum -= round(r, 5)
            self.time += r / self.o["retract_speed"]
            self.moves.append(None)
            self.retracted = True

    def unretract(self):
        r = self.o["retract"]
        if self.retracted:
            self.lines.append("G1 E%.5f%s" % (r, self._f(self.o["retract_speed"])))
            self.e_sum += round(r, 5)
            self.time += r / self.o["retract_speed"]
            self.moves.append(None)
            self.retracted = False

    def travel(self, p, long_hop=2.):
        x, y = self._xy(p)
        if self.x is not None:
            d = math.hypot(x - self.x, y - self.y)
            if d < 1e-9:
                return
            if d > long_hop:
                self.retract()
            self.moves.append(((x - self.x) / d, (y - self.y) / d, d,
                               self.o["travel_speed"]))
        self.x, self.y = x, y
        self.lines.append("G1 X%.3f Y%.3f%s" % (x, y, self._f(self.o["travel_speed"])))

    def line(self, p, speed, z=None, factor=1.):
        """Print a line from where the nozzle is to p."""
        self.unretract()
        x, y = self._xy(p)
        d = math.hypot(x - self.x, y - self.y)
        if d < 1e-9:
            return
        e = round(d * self.epm * factor, 5)
        zs = ""
        if z is not None:
            z = round(z, 4)
            if abs(z - self.z) > 1e-9:
                zs = " Z%.4f" % z
                self.z = z
        self.lines.append("G1 X%.3f Y%.3f%s E%.5f%s" % (x, y, zs, e, self._f(speed)))
        half = 0.5 * self.o["line_width"]
        for i, (a, b) in enumerate(((self.x, x), (self.y, y))):
            self.lo[i] = min(self.lo[i], a - half, b - half)
            self.hi[i] = max(self.hi[i], a + half, b + half)
        self.moves.append(((x - self.x) / d, (y - self.y) / d, d, speed))
        self.x, self.y = x, y
        self.filament += e
        self.e_sum += e
        self.path += d

    def polyline(self, pts, speed, closed=False):
        self.travel(pts[0])
        for p in pts[1:]:
            self.line(p, speed)
        if closed:
            self.line(pts[0], speed)

    def seconds(self):
        """Estimated print time of everything written (the lines handed in
        from outside, such as heating, are not counted)."""
        return self.time + move_time(self.moves, self.o.get("accel"),
                                     self.o.get("corner_speed", 5.))


def move_time(moves, accel=None, corner_speed=5.):
    """Time for a list of straight moves (ux, uy, length, speed); None in
    the list is a stop. Without an acceleration it is length / speed. With
    one, every move speeds up, cruises and slows down, and corners are
    taken at the speed a fixed sideways deviation allows; that is the way
    Klipper's documentation describes its own planning, worked out here
    from that description."""
    if not accel:
        return sum(m[2] / m[3] for m in moves if m)
    dev = corner_speed ** 2 * (math.sqrt(2.) - 1.) / accel
    total = 0.
    run = []

    def finish(run):
        n = len(run)
        if not n:
            return 0.
        # highest speed^2 allowed where move i meets move i + 1
        cap = [0.] * (n + 1)
        for i in range(n - 1):
            a, b = run[i], run[i + 1]
            cos_t = -(a[0] * b[0] + a[1] * b[1])
            if cos_t > 0.999999:
                continue
            cos_t = max(cos_t, -1.)
            sin_h = math.sqrt(0.5 * (1. - cos_t))
            if sin_h > 0.999999:
                lim = min(a[3], b[3]) ** 2
            else:
                tan_h = sin_h / math.sqrt(0.5 * (1. + cos_t))
                lim = min(sin_h / (1. - sin_h) * dev * accel,
                          0.5 * a[2] * tan_h * accel,
                          0.5 * b[2] * tan_h * accel,
                          a[3] ** 2, b[3] ** 2)
            cap[i + 1] = lim
        v2 = cap[:]
        for i in range(n):                         # speeding up
            v2[i + 1] = min(v2[i + 1], v2[i] + 2. * accel * run[i][2])
        for i in range(n - 1, -1, -1):             # slowing down
            v2[i] = min(v2[i], v2[i + 1] + 2. * accel * run[i][2])
        t = 0.
        for i in range(n):
            d, vmax = run[i][2], run[i][3]
            peak2 = min(vmax * vmax, 0.5 * (2. * accel * d + v2[i] + v2[i + 1]))
            vs, ve, vp = math.sqrt(v2[i]), math.sqrt(v2[i + 1]), math.sqrt(peak2)
            d_acc = (peak2 - v2[i]) / (2. * accel)
            d_dec = (peak2 - v2[i + 1]) / (2. * accel)
            t += (vp - vs) / accel + (vp - ve) / accel
            t += max(0., d - d_acc - d_dec) / vp
        return t
    for m in moves:
        if m is None:
            total += finish(run)
            run = []
        else:
            run.append(m)
    return total + finish(run)
