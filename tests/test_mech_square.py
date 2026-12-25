"""Mechanics tab: skew and size from one printed square (motioncal/mech/square.py).

The simulated printer of these tests is a printer that draws everything
through one linear map: X and Y scaled a little, Y leaning by a skew angle,
walls a little too fat. `Calipers` works out what calipers would read on the
piece such a printer makes (the distance between the flat faces of two cut
corners, the outer and inner widths), from the outline the generator draws.
The measurements go through MotionCal's own checks and arithmetic, and the
skew that comes out is compared with the one that went in.

The Klipper side runs against Klipper's own skew_correction module (and
Kalico's, when a checkout is there): its SET_SKEW, SKEW_PROFILE and its
arithmetic, with a small pretend printer around it.
"""
import importlib.util
import json
import math
import os
import re
import shlex
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

from motioncal import cfgsave  # noqa: E402
from motioncal import tower_print as tp  # noqa: E402
from motioncal.mech import square as sq  # noqa: E402
from test_tower_print import kinfo  # noqa: E402

SKEW_FILES = [p for p in (
    "/home/claude/ref/klipper/klippy/extras/skew_correction.py",
    "/tmp/kalico_src/main/klippy/extras/skew_correction.py",
    os.path.expanduser("~/klipper/klippy/extras/skew_correction.py")) if os.path.isfile(p)]


def klipper_skew(path):
    spec = importlib.util.spec_from_file_location("skew_%d" % abs(hash(path)), path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- the printer
class Calipers:
    """What calipers read on the piece a skewed, mis-scaled printer made.

    The printer puts the point (x, y) of the file at
        (sx * x + sy * y * sin d,  sy * y * cos d)
    and its walls come out `fat` mm wider on each face."""

    def __init__(self, geo, deg=0., sx=1., sy=1., fat=0.):
        self.g, self.d = geo, math.radians(deg)
        self.sx, self.sy, self.fat = sx, sy, fat

    def _normal(self, n):
        """The unit normal, after printing, of a face whose normal in the
        file is n, and what one unit of the file's offset along n becomes."""
        d, sx, sy = self.d, self.sx, self.sy
        # the inverse transpose of the printer's map, applied to n
        mx = n[0] / sx
        my = (-n[0] * sy * math.sin(d) / sx + n[1]) / (sy * math.cos(d))
        return 1. / math.hypot(mx, my)

    def between(self, n, a, b):
        """Distance between two parallel faces n.p = a and n.p = b of the
        file, as printed, plus the extra plastic on both."""
        return abs(b - a) * self._normal(n) + 2. * self.fat

    def read(self, sizes=True):
        L, c, wall = self.g["size"], self.g["chamfer"], self.g["wall"]
        m = {"ac": self.between((1., 1.), c, 2. * L - c),
             "bd": self.between((1., -1.), -(L - c), L - c),
             "ad": self.between((0., 1.), 0., L)}
        if sizes:
            m.update({"ox": self.between((1., 0.), 0., L),
                      "oy": self.between((0., 1.), 0., L),
                      "ix": self.between((1., 0.), wall, L - wall) - 4. * self.fat,
                      "iy": self.between((0., 1.), wall, L - wall) - 4. * self.fat})
        return m


GEO = sq.geometry(100., 0.4)


class Maths(unittest.TestCase):
    TRIPLES = ((140.4, 142.8, 99.8), (141.6, 141.4, 99.8), (142.4, 140.5, 99.5),
               (130.30, 129.90, 91.80), (130.11, 130.11, 92.0), (84.2, 85.9, 60.1))

    def test_same_factor_as_klippers_own_function(self):
        self.assertTrue(SKEW_FILES, "no Klipper checkout to compare with")
        for path in SKEW_FILES:
            mod = klipper_skew(path)
            for t in self.TRIPLES:
                ours = sq.skew_from_lengths(*t)["factor"]
                theirs = mod.calc_skew_factor(*t)
                self.assertAlmostEqual(ours, theirs, delta=1e-12, msg=(path, t))

    def test_klippers_documented_example(self):
        # Klipper's Skew_Correction.md: AC 140.4, BD 142.8, AD 99.8
        r = sq.skew_from_lengths(140.4, 142.8, 99.8)
        self.assertAlmostEqual(r["deg"], -0.9711, places=3)
        self.assertLess(r["factor"], 0)             # BD longer: leans toward -X

    def test_equal_diagonals_are_square(self):
        self.assertEqual(sq.skew_from_lengths(130.1, 130.1, 92.)["factor"], 0.)

    def test_lengths_that_fit_nothing_are_refused(self):
        for t in ((100., 100., 100.), (0., 130., 92.), (130., 130., -1.)):
            with self.assertRaises(ValueError):
                sq.skew_from_lengths(*t)

    def test_lengths_for_a_factor_give_that_factor_back_in_klipper(self):
        for path in SKEW_FILES:
            mod = klipper_skew(path)
            for f in (0.0031, -0.0169, 0.05, 1e-5):
                text = sq.set_skew_command([f, 0., -f]).split()
                self.assertEqual(text[0], "SET_SKEW")
                planes = dict(p.split("=") for p in text[1:])
                got = mod.calc_skew_factor(*[float(v) for v in planes["XY"].split(",")])
                self.assertAlmostEqual(got, f, delta=1e-9)
                got = mod.calc_skew_factor(*[float(v) for v in planes["YZ"].split(",")])
                self.assertAlmostEqual(got, -f, delta=1e-9)
        self.assertEqual(sq.set_skew_command([0., 0., 0.]), "SET_SKEW CLEAR=1")

    def test_a_skewed_printer_is_measured_back_exactly(self):
        for deg in (0.3, -0.3, 0.05, 1.5, -2.5, 2.9):
            m = Calipers(GEO, deg=deg).read()
            self.assertEqual(sq.check_measurements(m, GEO), ([], []))
            # the arithmetic itself, with the readings as they are
            exact = sq.skew_from_lengths(m["ac"], m["bd"], m["ad"] - GEO["chamfer"])
            # (AD is read square to the faces, so it is shorter by the cosine
            # of the skew: a hundred-thousandth of a degree at 3 degrees)
            self.assertAlmostEqual(exact["deg"], deg, delta=5e-5)
            # the result: readings go in as thousandths of a millimetre
            r = sq.evaluate(m, GEO)["skew"]
            self.assertAlmostEqual(r["deg"], deg, delta=0.0005)
            self.assertAlmostEqual(r["mm_per_100"], 100. * math.tan(math.radians(deg)),
                                   delta=0.001)
            self.assertEqual(r["toward"], "+X" if deg > 0 else "-X")

    def test_the_flats_need_the_side_shortened_by_the_cut(self):
        # with the whole side AD in place of AD - cut, the skew comes out
        # about 2 % too large: the reason the cut is taken off
        m = Calipers(GEO, deg=0.5).read()
        whole = sq.skew_from_lengths(m["ac"], m["bd"], m["ad"])["deg"]
        self.assertGreater(whole, 0.505)
        self.assertAlmostEqual(sq.evaluate(m, GEO)["skew"]["deg"], 0.5, delta=0.0005)

    def test_skew_survives_shrinkage_fat_walls_and_unequal_axes(self):
        for kw in ({"sx": 0.997, "sy": 0.997}, {"sx": 1.002, "sy": 0.998},
                   {"fat": 0.08}, {"sx": 0.996, "sy": 0.999, "fat": -0.05}):
            m = Calipers(GEO, deg=0.4, **kw).read()
            r = sq.evaluate(m, GEO)["skew"]
            self.assertAlmostEqual(r["deg"], 0.4, delta=0.004, msg=kw)   # within 1 %

    def test_small_skew_is_called_square(self):
        r = sq.evaluate(Calipers(GEO, deg=0.01).read(sizes=False), GEO)["skew"]
        self.assertTrue(r["within_reading"])
        self.assertEqual(r["toward"], "")
        self.assertIn("square as far as this measurement can show", r["text"])
        r = sq.evaluate(Calipers(GEO, deg=0.2).read(sizes=False), GEO)["skew"]
        self.assertFalse(r["within_reading"])
        self.assertAlmostEqual(r["mm_per_100"], 0.349, delta=0.001)
        self.assertIn(" mm toward +X", r["text"])
        self.assertIn("smaller than 90 degrees", r["text"])
        self.assertIn("good to about 0.054 mm over 100 mm", r["sure"])

    def test_a_large_skew_says_fix_the_frame_first(self):
        r = sq.evaluate(Calipers(GEO, deg=1.4).read(sizes=False), GEO)["skew"]
        self.assertIn("mechanically first", r["big"])
        self.assertNotIn("big", sq.evaluate(Calipers(GEO, deg=0.4).read(False), GEO)["skew"])

    def test_set_skew_line_carries_the_shortened_side(self):
        r = sq.evaluate({"ac": 130.3, "bd": 129.9, "ad": 99.8}, GEO)["skew"]
        self.assertEqual(r["set_skew"], "SET_SKEW XY=130.3,129.9,91.8")


class Sizes(unittest.TestCase):
    def sizes(self, **kw):
        return sq.evaluate(Calipers(GEO, **kw).read(), GEO)["sizes"]

    def test_scale_is_measured_back_whatever_the_wall_width(self):
        for fat in (0., 0.1, -0.06):
            z = self.sizes(sx=0.9975, sy=1.0012, fat=fat, deg=0.3)
            self.assertAlmostEqual(z["x"]["error_pct"], -0.25, places=2)
            self.assertAlmostEqual(z["y"]["error_pct"], 0.12, places=2)
            self.assertEqual(z["x"]["from"], "both")

    def test_right_size(self):
        z = self.sizes(sx=1.0004, sy=0.9996)
        self.assertEqual(z["kind"], "ok")
        self.assertIn("right to within what calipers can show", z["verdict"])

    def test_equal_and_small_is_shrinkage(self):
        z = self.sizes(sx=0.9968, sy=0.9972)
        self.assertEqual(z["kind"], "shrink")
        self.assertIn("shrinking as it cools", z["verdict"])
        self.assertIn("shrinkage compensation of your slicer", z["verdict"])
        self.assertTrue(any("advises against trimming rotation_distance" in n
                            for n in z["notes"]))
        self.assertTrue(any(n.startswith("Nothing was changed") for n in z["notes"]))

    def test_equal_and_large_is_not_shrinkage(self):
        z = self.sizes(sx=1.003, sy=1.003)
        self.assertEqual(z["kind"], "large")
        self.assertIn("Shrinkage makes parts smaller", z["verdict"])

    def test_different_axes_point_at_the_printer(self):
        z = self.sizes(sx=0.9995, sy=0.9950)
        self.assertEqual(z["kind"], "differ")
        self.assertIn("X and Y differ by 0.45 %", z["verdict"])
        # a difference this small is not a pulley: that would be several percent
        self.assertIn("usually comes from belt tension", z["verdict"])
        self.assertIn("or from the measurement itself", z["verdict"])
        self.assertIn("would show as several percent", z["verdict"])
        self.assertIn("one tooth on a 20-tooth pulley is 5 %", z["verdict"])
        self.assertNotIn("Check the", z["verdict"])
        # kinematics not known: the CoreXY sentence in general words
        self.assertTrue(any(n.startswith("On a CoreXY both motors move X and Y together")
                            for n in z["notes"]))

    def test_the_words_follow_the_kinematics(self):
        m = Calipers(GEO, sx=0.9995, sy=0.9950).read()
        z = sq.evaluate(m, GEO, "corexy")["sizes"]
        self.assertTrue(any(n.startswith("This printer is a CoreXY") and "two unequal diagonals" in n
                            for n in z["notes"]), z["notes"])
        z = sq.evaluate(m, GEO, "cartesian")["sizes"]
        self.assertTrue(any("each axis has its own motor and belt" in n for n in z["notes"]))
        self.assertFalse(any("CoreXY" in n for n in z["notes"]))
        # no such sentence where nothing differs
        z = sq.evaluate(Calipers(GEO, sx=0.997, sy=0.997).read(), GEO, "corexy")["sizes"]
        self.assertFalse(any("CoreXY" in n for n in z["notes"]))

    def test_x_with_both_widths_is_not_compared_with_y_from_ad_alone(self):
        # only the widths along X are typed; walls 0.1 mm too fat on each face.
        # Y then rests on side AD, an outer width, which holds the wall error:
        # that is not a difference between the axes
        m = Calipers(GEO, fat=0.1).read()
        m["oy"] = m["iy"] = None
        z = sq.evaluate(m, GEO)["sizes"]
        self.assertEqual((z["x"]["from"], z["y"]["from"]), ("both", "outer"))
        self.assertAlmostEqual(z["x"]["error_pct"], 0., places=2)
        self.assertAlmostEqual(z["y"]["error_pct"], 0.2, places=2)
        self.assertEqual(z["kind"], "mixed")
        self.assertIn("cannot be compared", z["verdict"])
        self.assertIn("Type the inner width along Y too", z["verdict"])
        self.assertNotIn("differ", z["verdict"])
        # the same the other way round
        m = Calipers(GEO, fat=0.1).read()
        m["ix"] = None
        z = sq.evaluate(m, GEO)["sizes"]
        self.assertEqual(z["kind"], "mixed")
        self.assertIn("Type the inner width along X too", z["verdict"])
        # both from the outer width alone: the same kind, so they are compared
        m = Calipers(GEO, fat=0.1).read()
        m["ix"] = m["iy"] = None
        self.assertEqual(sq.evaluate(m, GEO)["sizes"]["kind"], "large")

    def test_outer_width_alone_says_what_it_holds(self):
        m = Calipers(GEO, fat=0.1).read()
        m["ix"] = m["iy"] = None
        z = sq.evaluate(m, GEO)["sizes"]
        self.assertEqual(z["x"]["from"], "outer")
        self.assertAlmostEqual(z["x"]["error_pct"], 0.2, places=2)   # the fat wall
        self.assertTrue(any("error of the wall width" in n for n in z["notes"]))

    def test_no_widths_no_size_result(self):
        self.assertIsNone(sq.evaluate(Calipers(GEO).read(sizes=False), GEO)["sizes"])

    def test_side_ad_stands_in_for_the_outer_width_along_y(self):
        m = Calipers(GEO, sy=0.997).read()
        m["oy"] = None
        z = sq.evaluate(m, GEO)["sizes"]
        self.assertAlmostEqual(z["y"]["error_pct"], -0.3, places=2)

    def test_one_direction_only(self):
        # only the inner width along Y is typed: Y is there (with side AD as
        # its outer width), X is not
        m = Calipers(GEO, sy=0.997).read(sizes=False)
        m["iy"] = Calipers(GEO, sy=0.997).read()["iy"]
        z = sq.evaluate(m, GEO)["sizes"]
        self.assertNotIn("x", z)
        self.assertEqual(z["y"]["from"], "both")
        self.assertAlmostEqual(z["y"]["error_pct"], -0.3, places=2)
        self.assertEqual(z["kind"], "one")
        self.assertIn("Only one direction was measured (-0.3 % off)", z["verdict"])
        self.assertIn("Type the widths along both X and Y", z["verdict"])


class Checks(unittest.TestCase):
    def errors(self, **kw):
        m = Calipers(GEO, deg=0.2).read()
        m.update(kw)
        return sq.check_measurements(m, GEO)[0]

    def test_good_numbers_pass(self):
        self.assertEqual(self.errors(), [])

    def test_a_diagonal_typed_as_the_side(self):
        e = self.errors(ad=130.1)
        self.assertEqual(len(e), 1)
        self.assertIn("Side AD: 130.1 mm does not fit", e[0])
        self.assertIn("close to a diagonal", e[0])

    def test_the_side_typed_as_a_diagonal(self):
        e = self.errors(ac=99.9)
        self.assertIn("Diagonal AC", e[0])
        self.assertIn("close to the side", e[0])

    def test_a_missing_decimal_point(self):
        e = self.errors(bd=13012.)
        self.assertIn("a decimal point seems to be missing", e[0])
        e = self.errors(bd=1301.)
        self.assertIn("ten times too large", e[0])
        e = self.errors(ad=9.98)
        self.assertIn("ten times too small", e[0])

    def test_corner_to_corner_in_place_of_flat_to_flat(self):
        e = self.errors(ac=141.3, bd=141.5)
        self.assertEqual(len(e), 2)
        self.assertIn("sharp corners", e[0])
        self.assertIn("flat faces of the two cut corners", e[0])

    def test_inches(self):
        self.assertIn("inches", self.errors(ad=3.93)[0])

    def test_inner_and_outer_swapped(self):
        m = Calipers(GEO).read()
        e = self.errors(ox=m["ix"], ix=m["ox"])
        self.assertEqual(len(e), 2)
        self.assertIn("Outer width along X: 90.144 mm does not fit", e[0])
        self.assertIn("close to the inner width", e[0])
        self.assertIn("Inner width along X: 100 mm does not fit", e[1])
        self.assertIn("close to the outer width", e[1])
        # on a large piece both can be within 3 % of their place and still
        # the wrong way round
        big = sq.geometry(250., 0.4)
        m = Calipers(big).read()
        m.update({"ox": 243.0, "ix": 245.0})
        e = sq.check_measurements(m, big)[0]
        self.assertEqual(e, ["Along X the inner width (245 mm) is not smaller than the "
                             "outer width (243 mm): the two seem to be swapped."])

    def test_several_percent_off_points_at_the_pulley(self):
        # one tooth on a 20-tooth pulley: 5 %. Refused as a measurement, and
        # the reason says what to look at
        e = self.errors(ox=105.0, ix=94.65)
        self.assertEqual(len(e), 2)
        for line in e:
            self.assertIn("if the piece really is that far off", line)
            self.assertIn("rotation_distance", line)
            self.assertIn("one tooth on a 20-tooth pulley is 5 %", line)
        self.assertNotIn("that far off", self.errors(ad=160.)[0])

    def test_missing_and_not_numbers(self):
        e = self.errors(ac=None, bd=float("nan"), ad=-3)
        self.assertEqual(len(e), 3)
        self.assertIn("Diagonal AC is missing.", e)

    def test_a_skew_no_printer_has(self):
        e = self.errors(ac=134.0, bd=126.4)          # both within 3 % of the piece
        self.assertEqual(len(e), 1)
        self.assertIn("more than a working printer has", e[0])
        self.assertIn("mistyped", e[0])

    def test_ad_and_outer_y_that_disagree_are_pointed_out(self):
        m = Calipers(GEO).read()
        m["oy"] = m["ad"] + 0.5
        errors, warnings = sq.check_measurements(m, GEO)
        self.assertEqual(errors, [])
        self.assertIn("differ by 0.5 mm", warnings[0])


# ---------------------------------------------------------------- the print
MOVE = re.compile(r"^G1(?: X(-?[\d.]+) Y(-?[\d.]+))?(?: Z([\d.]+))?(?: E(-?[\d.]+))?(?: F(\d+))?$")


def parse(text):
    """[(x, y, z, e, f, printed length)] of every G1, and the other lines."""
    x = y = z = f = None
    moves, other = [], []
    for line in text.splitlines():
        m = MOVE.match(line)
        if not m:
            other.append(line)
            continue
        nx = float(m.group(1)) if m.group(1) else x
        ny = float(m.group(2)) if m.group(2) else y
        z = float(m.group(3)) if m.group(3) else z
        e = float(m.group(4)) if m.group(4) else 0.
        f = int(m.group(5)) if m.group(5) else f
        d = math.hypot(nx - x, ny - y) if (x is not None and m.group(1)) else 0.
        moves.append((nx, ny, z, e, f, d))
        x, y = nx, ny
    return moves, other


BED = {"x": [0., 235.], "y": [0., 235.]}


class Print(unittest.TestCase):
    def build(self, size=100., nozzle=0.4, **kw):
        geo = sq.geometry(size, nozzle)
        o = {"bed": BED, "filament": 1.75, "fan": 1., "accel": 5000.}
        o.update(kw)
        text, summary = sq.build(geo, o)
        return geo, text, summary

    def test_geometry_numbers(self):
        g = GEO
        self.assertEqual(g["loops"], 12)
        self.assertAlmostEqual(g["wall"], 0.45 + 11 * g["spacing"], places=3)
        self.assertAlmostEqual(g["inner"], 100. - 2 * g["wall"], places=3)
        self.assertAlmostEqual(g["mid"], (g["outer"] + g["inner"]) / 2., places=3)
        self.assertEqual(g["side"], 92.)
        self.assertAlmostEqual(g["diagonal"], math.sqrt(2) * 92., places=3)
        self.assertEqual((g["layers"], g["height"]), (10, 2.0))
        # the cut corner keeps a flat on every line of the wall
        self.assertGreater(g["chamfer"], (2 - math.sqrt(2)) * g["wall"] + 2.)

    def test_octagon_walls_are_the_same_width_everywhere(self):
        a, b = sq.octagon(100., 8., 0.), sq.octagon(100., 8., 3.)
        # the cut edge moved inward by 3 mm, measured square to it
        d = ((b[0][0] + b[7][0]) / 2. + (b[0][1] + b[7][1]) / 2.
             - (a[0][0] + a[7][0]) / 2. - (a[0][1] + a[7][1]) / 2.) / math.sqrt(2)
        self.assertAlmostEqual(d, 3., places=6)
        self.assertAlmostEqual(b[0][1], 3.)
        self.assertAlmostEqual(b[2][0], 97.)

    def test_the_piece_is_where_it_should_be(self):
        geo, text, s = self.build()
        self.assertEqual(s["origin"], [67.5, 67.5])
        moves, _ = parse(text)
        printed = [m for m in moves if m[3] > 0 and m[5] > 0]
        xs, ys = [m[0] for m in printed], [m[1] for m in printed]
        half = geo["line_width"] / 2.
        # the outer faces are the square's faces (above the first layer)
        self.assertAlmostEqual(min(xs) - half, 67.5, places=2)
        self.assertAlmostEqual(max(xs) + half, 167.5, places=2)
        self.assertAlmostEqual(min(ys) - half, 67.5, places=2)
        self.assertAlmostEqual(max(ys) + half, 167.5, places=2)
        self.assertEqual(s["min_xy"], [67.5, 67.5])
        self.assertEqual(s["max_xy"], [167.5, 167.5])

    def test_first_layer_faces_are_drawn_inward(self):
        geo, text, _ = self.build()
        moves, _ = parse(text)
        half = geo["line_width"] / 2.
        low = [m for m in moves if m[3] > 0 and m[5] > 0 and abs(m[2] - 0.2) < 1e-6]
        up = [m for m in moves if m[3] > 0 and m[5] > 0 and abs(m[2] - 0.4) < 1e-6]
        self.assertAlmostEqual(min(m[0] for m in low) - half, 67.5 + sq.FOOT, places=2)
        self.assertAlmostEqual(min(m[0] for m in up) - half, 67.5, places=2)

    def test_first_layer_prints_the_faces_last(self):
        # the first line of a print is the least even one: on layer 1 the
        # wall is filled from the inside and the two measured faces come last;
        # from layer 2 on the faces are printed first
        geo, text, s = self.build()
        moves, _ = parse(text)
        half, sp, ox = geo["line_width"] / 2., geo["spacing"], s["origin"][0]

        def loops(z):
            """How far in from the outer face each closed line of the wall
            lies, in the order they are printed (bars left out)."""
            out = []
            for m in moves:
                if m[3] > 0 and m[5] > 0 and abs(m[2] - z) < 1e-6:
                    d = min(m[0] - ox, m[1] - ox, ox + 100. - m[0], ox + 100. - m[1])
                    k = int(round((d - half) / sp))
                    if d < geo["wall"] and (not out or out[-1] != k):
                        out.append(k)
            return [k for i, k in enumerate(out) if k not in out[:i]]
        n = geo["loops"]
        self.assertEqual(loops(0.2), list(range(1, n - 1)) + [0, n - 1])
        self.assertEqual(loops(0.4), [0, n - 1] + list(range(1, n - 1)))

    def test_layers_heights_and_speeds(self):
        geo, text, s = self.build()
        moves, other = parse(text)
        zs = sorted({m[2] for m in moves if m[3] > 0 and m[5] > 0})
        self.assertEqual(len(zs), geo["layers"] + geo["tick_layers"])
        self.assertAlmostEqual(zs[-1], 2.4)
        self.assertAlmostEqual(s["height"], 2.4)
        first = {m[4] for m in moves if m[3] > 0 and m[5] > 0 and abs(m[2] - 0.2) < 1e-6}
        self.assertEqual(first, {1800})                         # 30 mm/s
        later = {m[4] for m in moves if m[3] > 0 and m[5] > 0 and m[2] > 0.3}
        self.assertEqual(later, {int(sq.FACE_SPEED * 60), int(sq.FILL_SPEED * 60)})
        self.assertTrue(all(m[4] <= 150 * 60 for m in moves))
        self.assertIn("M106 S255", other)
        self.assertLess(other.index("; LAYER 2 Z0.400"), other.index("M106 S255"))
        self.assertIn("M107", other)

    def test_plastic_matches_the_shape(self):
        geo, text, s = self.build()
        moves, _ = parse(text)
        fed = sum(m[3] for m in moves if m[5] > 0)
        self.assertAlmostEqual(fed, s["filament_mm"], delta=0.2)
        volume = fed * math.pi * 1.75 ** 2 / 4.
        L, w, c = 100., geo["wall"], geo["chamfer"]
        outer = L * L - 2 * c * c
        ci = c - (2 - math.sqrt(2)) * w
        inner = (L - 2 * w) ** 2 - 2 * ci * ci
        bars = 2 * geo["bar"] * (2 * ((L - c) / math.sqrt(2) - w)) - geo["bar"] ** 2
        want = (outer - inner + bars) * geo["height"]
        self.assertAlmostEqual(volume / want, 1., delta=0.05)
        self.assertGreater(s["time_s"], 300)
        self.assertLess(s["time_s"], 3600)

    def test_corner_dashes_number_the_corners(self):
        geo, text, s = self.build()
        moves, _ = parse(text)
        top = [m for m in moves if m[3] > 0 and m[5] > 0 and abs(m[2] - 2.4) < 1e-6]
        ox, oy = s["origin"]
        count = {"A": 0, "B": 0, "C": 0, "D": 0}
        # each dash is drawn out and back: one long line each way
        for m in top:
            if m[5] < 2.5:
                continue
            x, y = m[0] - ox, m[1] - oy
            count[("A" if x < 50 else "B") if y < 50 else ("D" if x < 50 else "C")] += 1
        self.assertEqual(count, {"A": 2, "B": 4, "C": 6, "D": 8})

    def test_the_bars_take_turns_in_the_middle(self):
        geo, text, s = self.build()
        ox, oy = s["origin"]
        by_layer = {}
        moves, _ = parse(text)
        for m in moves:
            if m[3] > 0 and m[5] > 60.:
                dx = abs(m[0] - ox - 50.) - abs(m[1] - oy - 50.)
                if abs(dx) < 3.:                    # a diagonal line through
                    by_layer.setdefault(round(m[2], 2), []).append(m)
        self.assertEqual(len(by_layer), geo["layers"])
        for z, lines in by_layer.items():
            self.assertEqual(len(lines), geo["bar_lines"], z)   # one whole bar per layer

    def test_other_sizes_and_nozzles(self):
        for size, nozzle in ((50., 0.4), (150., 0.6), (200., 0.8), (60., 0.25)):
            geo, text, s = self.build(size, nozzle)
            moves, _ = parse(text)
            self.assertTrue(all(0. <= m[0] <= 235. and 0. <= m[1] <= 235.
                                for m in moves if m[0] is not None))
            self.assertAlmostEqual(s["max_xy"][0] - s["min_xy"][0], size, places=2)
            self.assertGreater(geo["chamfer"], (2 - math.sqrt(2)) * geo["wall"] + geo["bar"] / 2.)

    def test_too_large_for_the_bed(self):
        with self.assertRaises(ValueError) as c:
            sq.place(sq.geometry(220.), BED)
        self.assertIn("Choose a smaller size", str(c.exception))
        self.assertEqual(sq.size_range(BED), (100., 200.))
        self.assertEqual(sq.size_range({"x": [0, 120], "y": [0, 120]}), (90., 90.))
        self.assertEqual(sq.size_range({"x": [0, 70], "y": [0, 300]}), (None, None))

    def test_z_max_caps_the_final_lift(self):
        _, text, _ = self.build(z_max=4.)
        moves, _ = parse(text)
        self.assertAlmostEqual(max(m[2] for m in moves if m[2] is not None), 4.)


class File(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def k(self, **kw):
        kw.setdefault("gcode_dir", self.tmp)
        return kinfo(**kw)

    def req(self, **kw):
        r = {"material": "pla", "nozzle_temp": "220", "bed_temp": "60", "fan": "100",
             "confirmed": True}
        r.update(kw)
        return r

    def test_needs_the_lines_confirmed_once(self):
        with self.assertRaises(tp.Refused) as c:
            sq.make_file(self.k(), {}, self.req(confirmed=False), "0.43.0")
        self.assertIn("have not been confirmed yet", str(c.exception))
        text, plan, st = sq.make_file(self.k(), {}, self.req(), "0.43.0")
        self.assertEqual(st["start"]["lines"],
                         ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle} CHAMBER={chamber}"])
        self.assertEqual(st["last"]["material"], "pla")
        # stored as the tower's setup stores them: no tick the next time,
        # for this print or for the tower
        text2, _, _ = sq.make_file(self.k(), st, self.req(confirmed=False), "0.43.0")
        self.assertEqual(text2.splitlines()[5:], text.splitlines()[5:])
        self.assertTrue(tp.setup_info(self.k(), st)["start"]["confirmed"])

    def test_the_file_in_order(self):
        text, plan, _ = sq.make_file(self.k(), {}, self.req(), "0.43.0", when=1798000000)
        lines = text.splitlines()
        self.assertTrue(lines[0].startswith("; MotionCal 0.43.0 skew and size square, made "))
        want = ["MOTIONCAL_TOWER_PREPARE",
                "EXCLUDE_OBJECT_DEFINE NAME=MotionCal_square CENTER=150,150 "
                "POLYGON=[[100,100],[200,100],[200,200],[100,200]]",
                "PRINT_START BED_TEMP=60 EXTRUDER_TEMP=220 CHAMBER=0",
                "MOTIONCAL_SQUARE_BEGIN", "EXCLUDE_OBJECT_START NAME=MotionCal_square",
                "; LAYER 1 Z0.200", "EXCLUDE_OBJECT_END NAME=MotionCal_square",
                "MOTIONCAL_SQUARE_END HOLD=1", "PRINT_END", "MOTIONCAL_TOWER_FINISH"]
        at = [lines.index(w) for w in want]
        self.assertEqual(at, sorted(at))
        self.assertEqual(lines[-1], "MOTIONCAL_TOWER_FINISH")
        # nothing is extruded before BEGIN or after END
        begin, end = lines.index("MOTIONCAL_SQUARE_BEGIN"), lines.index("MOTIONCAL_SQUARE_END HOLD=1")
        for i, line in enumerate(lines):
            if re.match(r"G1 X.* E\d", line):
                self.assertTrue(begin < i < end, line)
        self.assertTrue(all(ord(ch) < 127 for ch in text))
        self.assertEqual(plan["geometry"]["size"], 100.)
        self.assertEqual(plan["made"], 1798000000)
        self.assertFalse(plan["check"])
        self.assertIn("skew correction is off during this print", text)

    def test_check_print_leaves_skew_correction_on(self):
        text, plan, _ = sq.make_file(self.k(), {}, self.req(check=True), "0.43.0")
        self.assertIn("\nMOTIONCAL_SQUARE_BEGIN KEEP=1\n", text)
        self.assertIn("; check print: skew correction stays as your start lines leave it", text)
        self.assertTrue(plan["check"])

    def test_no_exclude_object_no_object_lines(self):
        text, _, _ = sq.make_file(self.k(exclude_object=False), {}, self.req(), "0.43.0")
        self.assertNotIn("EXCLUDE_OBJECT", text)

    def test_plain_start_gets_a_purge_line_beside_the_piece(self):
        k = self.k(start_macro=None, end_macro=None)
        text, plan, _ = sq.make_file(k, {}, self.req(), "0.43.0")
        lines = text.splitlines()
        self.assertIn("; purge line", lines)
        self.assertLess(lines.index("; purge line"), lines.index("MOTIONCAL_SQUARE_BEGIN"))
        self.assertEqual(plan["notes"], ["Purge line at the front edge of the bed."])
        self.assertIn("M109 S220", lines)

    def test_refusals(self):
        for kw, words in (({"nozzle_temp": "400"}, "above the extruder's max_temp"),
                          ({"nozzle_temp": None}, "nozzle temperature is not a number"),
                          ({"size": "300"}, "is outside 50 to 250 mm"),
                          ({"size": "40"}, "is outside 50 to 250 mm"),
                          ({"fan": "150"}, "percentage from 0 to 100")):
            with self.assertRaises(tp.Refused) as c:
                sq.make_file(self.k(), {}, self.req(**kw), "0.43.0")
            self.assertIn(words, str(c.exception))
        with self.assertRaises(tp.Refused) as c:
            sq.make_file(self.k(printing=True), {}, self.req(), "0.43.0")
        self.assertIn("A print is active", str(c.exception))
        with self.assertRaises(tp.Refused) as c:
            sq.make_file(self.k(nozzle=None), {}, self.req(), "0.43.0")
        self.assertIn("nozzle_diameter", str(c.exception))

    def test_small_bed_gets_a_smaller_square(self):
        k = self.k(bed={"x": [0., 120.], "y": [0., 120.]},
                  bed_limit={"x": [0., 120.], "y": [0., 120.]})
        text, plan, _ = sq.make_file(k, {}, self.req(), "0.43.0")
        self.assertEqual(plan["geometry"]["size"], 90.)
        self.assertEqual(plan["summary"]["origin"], [15., 15.])

    def test_setup_for_the_dialog(self):
        su = sq._setup(kinfo(gcode_dir=self.tmp), {})
        self.assertEqual(su["problems"], [])
        self.assertEqual((su["size_default"], su["size_max"], su["size_min"]), (100., 250., 50.))
        self.assertFalse(su["confirmed"])
        self.assertTrue(su["chamber"])
        self.assertEqual(su["file"], "MotionCal_square.gcode")
        json.dumps(su)
        su = sq._setup(kinfo(gcode_dir=None), {})
        self.assertIn("[virtual_sdcard]", su["problems"][0])
        su = sq._setup(kinfo(gcode_dir=self.tmp, bed=None, bed_note="No bed here."), {})
        self.assertEqual(su["problems"], ["No bed here."])


# ---------------------------------------------------------------- Klipper side
class Gcmd:
    error = RuntimeError

    def __init__(self, line):
        parts = shlex.split(line)
        self.line, self.name = line, parts[0]
        self.kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
        self.said = []

    def get(self, name, default=None):
        return self.kv.get(name, default)

    def get_int(self, name, default=None, **kw):
        return int(self.kv[name]) if name in self.kv else default

    def get_float(self, name, default=None, **kw):
        return float(self.kv[name]) if name in self.kv else default

    def get_commandline(self):
        return self.line

    def respond_info(self, text):
        self.said.append(text)


class Reactor:
    NEVER = 9e99

    def __init__(self):
        self.now, self.timers, self.later = 100., [], []

    def monotonic(self):
        return self.now

    def register_timer(self, fn, when):
        t = [fn, when]
        self.timers.append(t)
        return t

    def unregister_timer(self, t):
        self.timers.remove(t)

    def register_callback(self, fn):
        self.later.append(fn)

    def run(self, seconds=3.):
        """Let the time pass: timers fire, callbacks run."""
        end = self.now + seconds
        while self.now < end:
            self.now += 0.5
            for t in list(self.timers):
                if t[1] <= self.now and t in self.timers:
                    t[1] = t[0](self.now)
            later, self.later = self.later, []
            for fn in later:
                fn(self.now)


class Printer:
    """As much of a printer as Klipper's skew_correction and the square's
    commands touch."""

    def __init__(self, skew_file, data, section=True):
        self.reactor, self.events, self.commands = Reactor(), {}, {}
        self.state = "standby"
        self.cfg_set, self.cfg_removed, self.ran, self.said = [], [], [], []
        self.data_dir = data
        self.settings = {"gcode_macro PRINT_START": {"gcode": "G28\nSKEW_PROFILE LOAD=my_skew"},
                         "printer": {"kinematics": "corexy"}}
        self.printer, self.gcode = self, self
        self.tower = None
        self.resets = 0
        self.max_accel = None           # None: no toolhead to read
        self.held = False               # the G-code mutex
        self.locked, self.reset_locked = [], []
        self.info = {"kinematics": "corexy"}
        self.skew = None
        if section:
            self.skew = klipper_skew(skew_file).PrinterSkew(self)
            self.skew.next_transform = self

    # -- Klipper's config object and printer, as skew_correction uses them
    def get_printer(self):
        return self

    def get_name(self):
        return "skew_correction"

    def get_prefix_sections(self, name):
        return []

    def register_event_handler(self, event, fn):
        self.events.setdefault(event, []).append(fn)

    def send_event(self, event):
        for fn in self.events.get(event, []):
            fn()

    def lookup_object(self, name, default=None):
        if name in ("gcode", "gcode_move", "configfile"):
            return self
        if name == "skew_correction":
            return self.skew if self.skew is not None else default
        if name == "print_stats":
            return self
        if name == "toolhead" and self.max_accel is not None:
            return self
        return default

    def register_command(self, name, fn, desc=None):
        self.commands[name] = fn

    def reset_last_position(self):
        self.resets += 1
        self.reset_locked.append(self.held)

    def get_status(self, eventtime):
        return {"state": self.state, "max_accel": self.max_accel}

    def get_mutex(self):
        printer = self

        class Mutex:
            def __enter__(self):
                printer.held = True
                printer.locked.append(True)

            def __exit__(self, *a):
                printer.held = False
        return Mutex()

    def set(self, section, option, value):
        self.cfg_set.append((section, option, value))

    def remove_section(self, section):
        self.cfg_removed.append(section)

    # -- the G-code side
    def respond_info(self, text):
        self.said.append(text)

    def run_script_from_command(self, line):
        self.ran.append(line)
        g = Gcmd(line)
        if g.name == "SAVE_CONFIG":
            return
        if g.name == "SET_VELOCITY_LIMIT":
            self.max_accel = float(g.kv["ACCEL"])
            return
        if g.name.startswith("MOTIONCAL_SQUARE_"):
            return self.run(line)
        if g.name not in self.commands:
            raise RuntimeError('Unknown command:"%s"' % g.name)
        self.commands[g.name](g)
        self.said.extend(g.said)

    run_script = run_script_from_command

    # -- MotionCal's object, as the square's commands use it
    def _apply_guard(self, gcmd):
        if self.state in ("printing", "paused"):
            raise gcmd.error("MotionCal: refused while a print is active")

    def _msg(self, gcmd, text):
        self.said.append(text)

    def run(self, line):
        """One MOTIONCAL_SQUARE_ command, as Klipper would hand it over."""
        g = Gcmd(line)
        fn = {"MOTIONCAL_" + n: f for n, f, _h in sq.COMMANDS}[g.name]
        fn(self, g)
        self.said.extend(g.said)
        return g


class KlipperSide(unittest.TestCase):
    SKEW_FILE = SKEW_FILES[0] if SKEW_FILES else None

    def setUp(self):
        if not self.SKEW_FILE or not os.path.isfile(self.SKEW_FILE):
            self.skipTest("no checkout at %s" % self.SKEW_FILE)
        self.data = tempfile.mkdtemp()
        self.gcodes = tempfile.mkdtemp()
        self.p = Printer(self.SKEW_FILE, self.data)
        self.calc = klipper_skew(self.SKEW_FILE).calc_skew_factor
        self._kinfo = sq._kinfo
        sq._kinfo = lambda ml: kinfo(gcode_dir=self.gcodes)

    def tearDown(self):
        sq._kinfo = self._kinfo

    def now(self):
        return sq.factors(self.p.skew)

    def measure(self, deg=0.3, **kw):
        m = Calipers(GEO, deg=deg, **kw).read()
        return self.p.run("MOTIONCAL_SQUARE_MEASURE " + " ".join(
            "%s=%.3f" % (k.upper(), v) for k, v in m.items()))

    # -- the print
    def test_begin_clears_and_end_puts_back(self):
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8 XZ=141.6,141.4,99.8 YZ=142.4,140.5,99.5")
        before = self.now()
        self.assertTrue(all(abs(v) > 1e-4 for v in before))
        g = p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertEqual(self.now(), [0., 0., 0.])
        self.assertIn("Skew correction is off for this print", g.said[0])
        self.assertEqual(p.ran[-1], "SET_SKEW CLEAR=1")
        g = p.run("MOTIONCAL_SQUARE_END")
        for a, b in zip(before, self.now()):
            self.assertAlmostEqual(a, b, delta=1e-9)
        self.assertIn("Skew correction is back as it was: XY -0.971 degrees", g.said[0])
        self.assertIn("(read back from the printer)", g.said[0])
        self.assertGreaterEqual(p.resets, 2)        # at the clear, and when it came back
        st = sq.load(self.data)["print"]
        self.assertTrue(st["restored"])
        self.assertEqual(st["how"], "ended")
        self.assertEqual(st["saved"], before)
        self.assertEqual(p.reactor.timers, [])

    def test_cancelled_print_gets_its_skew_back(self):
        for state, how in (("cancelled", "was cancelled"), ("error", "stopped with an error"),
                           ("complete", "ended"), ("standby", "was reset")):
            p = Printer(self.SKEW_FILE, tempfile.mkdtemp())
            p.run_script("SET_SKEW XY=140.4,142.8,99.8")
            before = sq.factors(p.skew)
            p.state = "printing"
            p.run("MOTIONCAL_SQUARE_BEGIN")
            p.reactor.run(3.)
            self.assertEqual(sq.factors(p.skew), [0., 0., 0.])     # still printing
            p.state = state
            p.reactor.run(3.)
            if state == "complete":
                self.assertAlmostEqual(sq.factors(p.skew)[0], before[0], delta=1e-9,
                                       msg=state)
            else:
                # 0.44.0 (E.md 5): after a cancel, an error or a reset the
                # skew stays off, as after any cancelled print
                self.assertEqual(sq.factors(p.skew), [0., 0., 0.], msg=state)
                self.assertIn("left off", p.said[-1])
                self.assertTrue(sq.info(p)["print"].get("skew_left_off"))
            self.assertIn("the square print %s" % how, p.said[-1])
            self.assertEqual(p.reactor.timers, [])
            self.assertIsNone(sq.guard_of(p).saved)

    def test_events_put_it_back_too_and_a_pause_does_not(self):
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        before = self.now()
        p.state = "printing"
        p.run("MOTIONCAL_SQUARE_BEGIN")
        p.state = "paused"
        p.send_event("idle_timeout:idle")
        p.reactor.run(2.)
        self.assertEqual(self.now(), [0., 0., 0.])
        p.send_event("virtual_sdcard:reset_file")
        p.reactor.run(1.)
        # 0.44.0: a reset leaves the skew off (only the acceleration back)
        self.assertEqual(self.now(), [0., 0., 0.])
        self.assertIsNone(sq.guard_of(p).saved)

    def test_second_begin_keeps_the_first_skew(self):
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        before = self.now()
        p.run("MOTIONCAL_SQUARE_BEGIN")
        g = p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertIn("already on", g.said[0])
        p.run("MOTIONCAL_SQUARE_END")
        self.assertAlmostEqual(self.now()[0], before[0], delta=1e-9)
        g = p.run("MOTIONCAL_SQUARE_END")
        self.assertIn("nothing to put back", g.said[0])

    def test_the_towers_speed_hold_is_released_at_begin_and_set_again_at_end(self):
        # the file starts with MOTIONCAL_TOWER_PREPARE and ends with
        # MOTIONCAL_TOWER_FINISH: BEGIN gives the limits back, END HOLD=1 holds
        # them for the end lines, both through the tower's own guard
        p = self.p
        calls = []

        class Tower:
            def finish(self, gcmd):
                calls.append("finish")

            def prepare(self, gcmd, what="start"):
                calls.append("prepare " + what)
        p.tower = Tower()
        p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertEqual(calls, ["finish"])
        p.run("MOTIONCAL_SQUARE_END")
        self.assertEqual(calls, ["finish"])
        p.run("MOTIONCAL_SQUARE_BEGIN KEEP=1")
        p.run("MOTIONCAL_SQUARE_END HOLD=1")
        self.assertEqual(calls, ["finish", "finish", "prepare end"])

    def test_shutdown_drops_the_memory_and_notes_the_break_off(self):
        p = self.p
        p.state = "printing"
        p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertFalse(sq.info(p)["print"]["broken"])         # running
        p.send_event("klippy:shutdown")
        self.assertIsNone(sq.guard_of(p).saved)
        self.assertEqual(p.reactor.timers, [])
        pr = sq.info(p)["print"]
        self.assertTrue(pr["broken"])
        self.assertIsNotNone(pr["ended"])
        self.assertIn("Klipper shut down", pr["how"])
        self.assertIsNone(pr["restored"])

    def test_a_restart_in_the_middle_of_the_print_is_seen(self):
        # no shutdown event reached MotionCal (the power went, Klipper was
        # killed): after the start there is a print that began and never
        # ended, and nothing is on
        p = self.p
        p.state = "printing"
        p.run("MOTIONCAL_SQUARE_BEGIN")
        again = Printer(self.SKEW_FILE, self.data)             # Klipper started again
        pr = sq.info(again)["print"]
        self.assertTrue(pr["broken"])
        self.assertIsNone(pr["ended"])
        self.assertFalse(sq.info(again)["guard"])
        # while it runs, in the session that began it, it is not broken off
        self.assertFalse(sq.info(p)["print"]["broken"])
        self.assertTrue(sq.info(p)["guard"])
        # and a print that ended is not
        p.run("MOTIONCAL_SQUARE_END")
        self.assertFalse(sq.info(again)["print"].get("broken"))

    def test_acceleration_is_held_for_the_print_and_put_back(self):
        for mine, capped in ((20000., True), (3000., False), (1500., False)):
            p = Printer(self.SKEW_FILE, tempfile.mkdtemp())
            p.max_accel = mine
            g = p.run("MOTIONCAL_SQUARE_BEGIN")
            self.assertEqual(p.max_accel, min(mine, 3000.))
            self.assertEqual("Acceleration is held to 3000 mm/s2 (it was 20000)" in g.said[0], capped)
            g = p.run("MOTIONCAL_SQUARE_END")
            self.assertEqual(p.max_accel, mine)
            self.assertEqual("max_accel is back at 20000" in g.said[0], capped)
        # also in a check print, and when the print is cancelled
        p = Printer(self.SKEW_FILE, tempfile.mkdtemp())
        p.max_accel = 12000.
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        p.state = "printing"
        p.run("MOTIONCAL_SQUARE_BEGIN KEEP=1")
        self.assertEqual(p.max_accel, 3000.)
        p.state = "cancelled"
        p.reactor.run(3.)
        self.assertEqual(p.max_accel, 12000.)
        self.assertIn("Skew correction was left as it was; max_accel is back at 12000", p.said[-1])
        self.assertEqual(p.locked, [True])              # put back with the G-code mutex held
        # and without a [skew_correction] section
        p = Printer(self.SKEW_FILE, tempfile.mkdtemp(), section=False)
        p.max_accel = 9000.
        p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertEqual(p.max_accel, 3000.)
        p.run("MOTIONCAL_SQUARE_END")
        self.assertEqual(p.max_accel, 9000.)
        self.assertEqual([c for c in p.ran if "SKEW" in c], [])

    def test_position_is_reset_after_the_skew_came_back(self):
        # Klipper's SET_SKEW with lengths leaves the G-code position as it was
        # worked out with the old skew; MotionCal asks for it afresh, inside
        # the command or with the G-code mutex held
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        p.run("MOTIONCAL_SQUARE_BEGIN")
        n = p.resets
        p.run("MOTIONCAL_SQUARE_END")
        self.assertEqual(p.resets, n + 1)
        p.state = "printing"
        p.run("MOTIONCAL_SQUARE_BEGIN")
        n = p.resets
        p.state = "complete"
        p.reactor.run(3.)
        self.assertEqual(p.resets, n + 1)
        self.assertEqual(p.reset_locked[-1], True)

    def test_check_print_keeps_the_skew(self):
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        before = self.now()
        g = p.run("MOTIONCAL_SQUARE_BEGIN KEEP=1")
        self.assertEqual(self.now(), before)
        self.assertIn("It is a check print: skew correction stays on", g.said[0])
        self.assertEqual(sq.load(self.data)["print"]["kept"], before)
        g = p.run("MOTIONCAL_SQUARE_END HOLD=1")
        self.assertIn("the square print ended. Skew correction was left as it was", g.said[0])
        self.assertEqual(self.now(), before)
        self.assertIsNotNone(sq.load(self.data)["print"]["ended"])
        p.run_script("SET_SKEW CLEAR=1")
        g = p.run("MOTIONCAL_SQUARE_BEGIN KEEP=1")
        self.assertIn("skew correction is OFF", g.said[0])
        self.assertIsNone(sq.load(self.data)["print"]["kept"])
        p.run("MOTIONCAL_SQUARE_END")

    def test_no_section_nothing_to_switch_off(self):
        p = Printer(self.SKEW_FILE, self.data, section=False)
        g = p.run("MOTIONCAL_SQUARE_BEGIN")
        self.assertIn("no [skew_correction] section", g.said[0])
        p.run("MOTIONCAL_SQUARE_END")
        self.assertEqual(p.ran, [])

    # -- the file
    def test_file_command_writes_and_notes(self):
        p = self.p
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60 REQ=r1")
        self.assertIn("NOT written", str(c.exception))
        self.assertEqual(sq.load(self.data)["file_try"]["ok"], False)
        self.assertEqual(sq.load(self.data)["file_try"]["req"], "r1")
        self.assertEqual(os.listdir(self.gcodes), [])
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60 MATERIAL=pla CONFIRMED=1 REQ=r2")
        self.assertEqual(os.listdir(self.gcodes), ["MotionCal_square.gcode"])
        d = sq.load(self.data)
        self.assertEqual(d["file_try"], dict(d["file_try"], ok=True, req="r2"))
        self.assertEqual(d["plan"]["path"], os.path.join(self.gcodes, "MotionCal_square.gcode"))
        self.assertIn("MotionCal_square.gcode written to", p.said[-1])
        self.assertTrue(tp.settings_load(self.data)["start"]["lines"])
        p.state = "printing"
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60")
        self.assertIn("a print is active", str(c.exception))

    def test_lines_typed_in_the_dialog_are_checked_and_kept_as_confirmed(self):
        p = self.p
        su = sq.store_lines(p, {"start": ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle}",
                                          "  G4 P100  ", ""],
                                "end": "PRINT_END\nM84"})
        self.assertTrue(su["confirmed"])
        self.assertEqual(su["start"]["lines"],
                         ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle}", "G4 P100"])
        self.assertEqual(su["end"]["lines"], ["PRINT_END", "M84"])
        st = tp.settings_load(self.data)
        self.assertEqual(st["start"]["macro"], "PRINT_START")
        self.assertTrue(st["start"]["hash"])
        # the shaper tower's setup sees them as confirmed too
        self.assertTrue(tp.setup_info(kinfo(), st)["end"]["confirmed"])
        # no tick needed now
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60")
        text = open(os.path.join(self.gcodes, "MotionCal_square.gcode")).read()
        self.assertIn("\nPRINT_START BED_TEMP=60 EXTRUDER_TEMP=220\nG4 P100\nG90\n", text)
        self.assertIn("\nPRINT_END\nM84\nMOTIONCAL_TOWER_FINISH\n", text)
        json.dumps(su)

    def test_lines_that_cannot_go_into_a_file_are_refused(self):
        p = self.p
        for lines, words in (
                ({"start": ["PRINT_START BED=[first_layer_bed_temperature]"], "end": ["PRINT_END"]},
                 "still holds [first_layer_bed_temperature]"),
                ({"start": [], "end": ["PRINT_END"]}, "the start of the print is empty"),
                ({"start": ["G28"], "end": ["M104 S{hotend}"]}, "end line still holds {hotend}"),
                ({"start": ["G28\tX"], "end": []}, "plain letters, digits and signs"),
                ({"start": ["G28"]}, "the end lines are missing"),
                (None, "the start and end lines are missing")):
            with self.assertRaises(ValueError) as c:
                sq.store_lines(p, lines)
            self.assertIn(words, str(c.exception))
        self.assertEqual(tp.settings_load(self.data), {})

    def test_the_endpoint_hands_the_lines_over(self):
        from motioncal import webapi

        class Req:
            def __init__(self, params):
                self.params, self.result = params, None

            def get_dict(self, k, default=None):
                return self.params.get(k, default)

            def error(self, m):
                return RuntimeError(m)

            def send(self, d):
                self.result = d
        api = webapi.WebAPI.__new__(webapi.WebAPI)
        api.ml = self.p
        r = Req({"lines": {"start": ["G28", "M109 S{nozzle}"], "end": ["M104 S0"]}})
        api._ep_square_lines(r)
        self.assertEqual(r.result["start"]["lines"], ["G28", "M109 S{nozzle}"])
        self.assertTrue(r.result["confirmed"])
        with self.assertRaises(RuntimeError) as c:
            api._ep_square_lines(Req({"lines": {"start": ["{oops}"], "end": []}}))
        self.assertIn("still holds {oops}", str(c.exception))

    # -- measuring
    def test_measure_stores_the_result(self):
        g = self.measure(0.3, sx=0.997, sy=0.997)
        d = sq.load(self.data)
        r = d["results"][0]
        self.assertAlmostEqual(r["skew"]["deg"], 0.3, delta=0.003)
        self.assertEqual(r["sizes"]["kind"], "shrink")
        self.assertTrue(d["try"]["ok"])
        self.assertTrue(any(s.startswith("Skew: X and Y are 0.3") for s in self.p.said))
        self.assertTrue(any("MOTIONCAL_SQUARE_APPLY" in s for s in self.p.said))
        json.dumps(d)
        self.assertEqual(self.p.ran, [])            # measuring changes nothing

    def test_refused_numbers_are_noted_with_the_reason(self):
        self.measure(0.3)
        with self.assertRaises(RuntimeError) as c:
            self.p.run("MOTIONCAL_SQUARE_MEASURE AC=141.3 BD=129.9 AD=99.8 REQ=abc")
        self.assertIn("NOT taken", str(c.exception))
        d = sq.load(self.data)
        self.assertFalse(d["try"]["ok"])
        self.assertEqual(d["try"]["req"], "abc")
        self.assertEqual(d["try"]["input"], {"ac": 141.3, "bd": 129.9, "ad": 99.8})
        self.assertEqual(len(d["results"]), 1)      # the earlier result stays

    def test_a_comma_is_a_decimal_point(self):
        self.p.run('MOTIONCAL_SQUARE_MEASURE AC="130,30" BD=129.90 AD=99.80')
        self.assertEqual(sq.load(self.data)["results"][0]["input"]["ac"], 130.3)

    def test_results_are_kept_newest_first(self):
        import time as _time
        real = _time.strftime
        n = [0]

        def stamp(fmt, *a):
            n[0] += 1
            return "20270101-%06d" % n[0]
        _time.strftime = stamp
        try:
            for deg in (0.1, 0.2, 0.3):
                self.measure(deg)
        finally:
            _time.strftime = real
        res = sq.load(self.data)["results"]
        self.assertEqual([round(r["skew"]["deg"], 1) for r in res], [0.3, 0.2, 0.1])

    def test_check_print_result_is_marked_and_not_usable(self):
        p = self.p
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60 CONFIRMED=1 CHECK=1")
        p.run_script("SET_SKEW XY=130.3,129.9,91.8")
        p.run("MOTIONCAL_SQUARE_BEGIN KEEP=1")
        p.run("MOTIONCAL_SQUARE_END")
        self.measure(0.03)
        r = sq.load(self.data)["results"][0]
        self.assertIn("check print", r["check"]["text"])
        self.assertIn("0.176 degrees", r["check"]["text"])
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertIn("check print", str(c.exception))
        self.assertAlmostEqual(self.now()[0], self.calc(130.3, 129.9, 91.8), delta=1e-12)

    # -- using it
    def test_use_sets_klippers_skew_from_the_three_lengths(self):
        p = self.p
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 REQ=q1")
        self.assertIn("SET_SKEW XY=130.3,129.9,91.8", p.ran)
        self.assertIn("SKEW_PROFILE SAVE=my_skew", p.ran)    # the one PRINT_START loads
        want = self.calc(130.3, 129.9, 91.8)
        self.assertAlmostEqual(self.now()[0], want, delta=1e-15)
        self.assertEqual(p.skew.skew_profiles["my_skew"]["xy_skew"], want)

    def test_use_names_the_profile_and_waits_on_the_list(self):
        p = self.p
        p.settings = {}
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 REQ=q1")
        want = self.calc(130.3, 129.9, 91.8)
        self.assertIn("SKEW_PROFILE SAVE=motioncal", p.ran)
        self.assertEqual(p.skew.skew_profiles["motioncal"],
                         {"xy_skew": want, "xz_skew": 0., "yz_skew": 0.})
        self.assertIn(("skew_correction motioncal", "xy_skew", want), p.cfg_set)
        item = cfgsave.pending_load(self.data)[0]
        self.assertEqual((item["key"], item["kind"]), ("skew", "skew"))
        self.assertEqual(item["want"], {"skew_correction motioncal": {
            "xy_skew": want, "xz_skew": 0., "yz_skew": 0.}})
        self.assertEqual(item["undo"], ["MOTIONCAL_SQUARE_APPLY UNDO=1"])
        self.assertIn("0.176 degrees (0.307 mm over 100 mm), profile motioncal", item["title"])
        rec = cfgsave.load(self.data)
        self.assertEqual((rec["state"], rec["queued"], rec["req"]), ("applied", True, "q1"))
        self.assertTrue(any("SKEW_PROFILE LOAD=motioncal" in s for s in p.said))
        self.assertEqual(sq.load(self.data)["results"][0]["applied"]["profile"], "motioncal")
        info = sq.info(p)
        self.assertTrue(info["waiting"])
        self.assertTrue(info["skew"]["on"])
        self.assertAlmostEqual(info["skew"]["mm_per_100"], 0.3075, places=3)

    def test_put_back_removes_a_new_profile_and_restores_the_skew(self):
        p = self.p
        p.settings = {}
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        before = self.now()
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        p.run("MOTIONCAL_SQUARE_APPLY UNDO=1")
        self.assertNotIn("motioncal", p.skew.skew_profiles)
        self.assertEqual(p.cfg_removed, ["skew_correction motioncal"])
        self.assertAlmostEqual(self.now()[0], before[0], delta=1e-9)
        self.assertIn("back as they were", p.said[-1])

    def test_put_back_clears_applied_on_the_result(self):
        # 0.44.0 (finding 33): the result no longer reads "used, stored as
        # profile motioncal" after put everything back
        p = self.p
        p.settings = {}
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertTrue(sq.load(self.data)["results"][0].get("applied"))
        p.run("MOTIONCAL_SQUARE_APPLY UNDO=1")
        self.assertIsNone(sq.load(self.data)["results"][0].get("applied"))

    def test_small_square_dash_groups_stay_apart(self):
        # 0.44.0 (E.md 4): C's three and D's four dashes on the back wall
        for size in (50., 52., 55., 60., 100.):
            geo = {"size": size, "spacing": 0.45, "wall": 1.2, "chamfer": 6.}
            ticks = sq._ticks(geo)
            d = ticks[6:10]                 # A 1, B 2, C 3, D 4
            c = ticks[3:6]
            d_end = max(pt[0] for q in d for pt in q)
            c_start = min(pt[0] for q in c for pt in q)
            self.assertGreater(c_start - d_end, 2.0, size)
            for grp in (c, d):
                xs = sorted((min(pt[0] for pt in q), max(pt[0] for pt in q)) for q in grp)
                for (a0, a1), (b0, b1) in zip(xs, xs[1:]):
                    self.assertGreater(b0 - a1, 0.8, size)

    def test_put_back_restores_a_profile_that_was_there(self):
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        p.run_script("SKEW_PROFILE SAVE=my_skew")
        old = p.skew.skew_profiles["my_skew"]["xy_skew"]
        p.run_script("SET_SKEW CLEAR=1")
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertNotAlmostEqual(p.skew.skew_profiles["my_skew"]["xy_skew"], old, places=4)
        p.run("MOTIONCAL_SQUARE_APPLY UNDO=1")
        self.assertAlmostEqual(p.skew.skew_profiles["my_skew"]["xy_skew"], old, delta=1e-9)
        self.assertEqual(self.now(), [0., 0., 0.])
        self.assertEqual(p.cfg_removed, [])

    def test_a_second_use_under_another_name_leaves_one_profile(self):
        p = self.p
        p.settings = {}
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 PROFILE=first")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 PROFILE=second")
        self.assertEqual(list(p.skew.skew_profiles), ["second"])
        items = cfgsave.pending_load(self.data)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["before"], {"factors": [0., 0., 0.], "profile": "second",
                                              "stored": None})
        p.run("MOTIONCAL_SQUARE_APPLY UNDO=1")
        self.assertEqual(p.skew.skew_profiles, {})
        self.assertEqual(self.now(), [0., 0., 0.])

    def test_numbers_with_more_digits_than_klipper_gets(self):
        p = self.p
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30449 BD=129.90051 AD=99.80049")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertIn("SET_SKEW XY=130.304,129.901,91.8", p.ran)
        rec = sq.load(self.data)["results"][0]
        self.assertAlmostEqual(self.now()[0], rec["skew"]["factor"], delta=1e-12)

    def test_use_keeps_xz_and_yz_of_a_stored_profile_when_no_skew_is_in_force(self):
        # after a restart, or after an end G-code with SET_SKEW CLEAR=1, the
        # skew in force is 0 on every plane while the stored profile still
        # holds XZ and YZ: Use must not store zeros over them
        p = self.p
        p.run_script("SET_SKEW XY=140.4,142.8,99.8 XZ=141.6,141.4,99.8 YZ=142.4,140.5,99.5")
        p.run_script("SKEW_PROFILE SAVE=my_skew")
        old = dict(p.skew.skew_profiles["my_skew"])
        self.assertTrue(abs(old["xz_skew"]) > 1e-4 and abs(old["yz_skew"]) > 1e-4)
        p.run_script("SET_SKEW CLEAR=1")
        self.assertEqual(self.now(), [0., 0., 0.])
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        new = p.skew.skew_profiles["my_skew"]
        self.assertAlmostEqual(new["xy_skew"], self.calc(130.3, 129.9, 91.8), delta=1e-15)
        self.assertAlmostEqual(new["xz_skew"], old["xz_skew"], delta=1e-9)
        self.assertAlmostEqual(new["yz_skew"], old["yz_skew"], delta=1e-9)
        want = cfgsave.pending_load(self.data)[0]["want"]["skew_correction my_skew"]
        self.assertAlmostEqual(want["xz_skew"], old["xz_skew"], delta=1e-9)
        self.assertAlmostEqual(want["yz_skew"], old["yz_skew"], delta=1e-9)
        self.assertTrue(any("XZ and YZ skew are kept as the stored profile my_skew has them" in x
                            for x in p.said))
        # what is in force now is the whole profile, as loading it would give
        self.assertAlmostEqual(self.now()[1], old["xz_skew"], delta=1e-9)
        # and the way back: the profile as it was stored, nothing in force
        p.run("MOTIONCAL_SQUARE_APPLY UNDO=1")
        for k in ("xy_skew", "xz_skew", "yz_skew"):
            self.assertAlmostEqual(p.skew.skew_profiles["my_skew"][k], old[k], delta=1e-9)
        self.assertEqual(self.now(), [0., 0., 0.])
        # saving at once keeps them too
        p.run("MOTIONCAL_SQUARE_APPLY SAVE=1")
        rec = cfgsave.load(self.data)["want"]["skew_correction my_skew"]
        self.assertAlmostEqual(rec["yz_skew"], old["yz_skew"], delta=1e-9)

    def test_the_correction_makes_the_corner_square(self):
        # a sign slip cannot pass here: the measured skew goes into Klipper,
        # Klipper's own skew_correction turns the file's positions into the
        # positions it sends to the motors (calc_skew), and the skewed printer
        # moves there. The corner at A must come out at 90 degrees.
        for deg in (0.4, -0.7, 1.2):
            p = Printer(self.SKEW_FILE, tempfile.mkdtemp())
            p.settings = {}
            m = Calipers(GEO, deg=deg).read(sizes=False)
            p.run("MOTIONCAL_SQUARE_MEASURE " + " ".join(
                "%s=%.3f" % (k.upper(), v) for k, v in m.items()))
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
            d = math.radians(deg)

            def printed(x, y):
                sx, sy = p.skew.calc_skew([x, y, 0.])[:2]       # Klipper's correction
                return (sx + sy * math.sin(d), sy * math.cos(d))    # the printer's lean
            a, b, dd = printed(0., 0.), printed(100., 0.), printed(0., 100.)
            ab = (b[0] - a[0], b[1] - a[1])
            ad = (dd[0] - a[0], dd[1] - a[1])
            corner = math.degrees(math.acos(
                (ab[0] * ad[0] + ab[1] * ad[1]) / (math.hypot(*ab) * math.hypot(*ad))))
            self.assertAlmostEqual(corner, 90., delta=0.001, msg=deg)
            # without the correction the corner is off by the skew, and with
            # the sign the wrong way round it would be off by twice that
            self.assertAlmostEqual(
                math.degrees(math.atan2(math.sin(d), math.cos(d))), deg, places=6)
            wrong = math.degrees(math.atan2(100. * (math.sin(d) + p.skew.xy_factor),
                                            100. * math.cos(d)))
            self.assertAlmostEqual(abs(wrong), 2 * abs(deg), delta=0.01)
            # and the piece printed with the correction measures square
            again = {k: v for k, v in (("ac", math.hypot(printed(92., 92.)[0], printed(92., 92.)[1])),
                                       ("bd", math.hypot(printed(92., 0.)[0] - printed(0., 92.)[0],
                                                         printed(92., 0.)[1] - printed(0., 92.)[1])))}
            self.assertAlmostEqual(again["ac"], again["bd"], delta=0.001)

    def test_a_profile_name_with_a_newline_is_refused(self):
        p = self.p
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        g = Gcmd("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        g.kv["PROFILE"] = "motioncal\n"
        with self.assertRaises(RuntimeError) as c:
            sq.cmd_apply(p, g)
        self.assertIn("letters, digits", str(c.exception))
        self.assertEqual(p.ran, [])
        self.assertIsNone(sq.PROFILE_OK.fullmatch("abc\n"))
        self.assertIsNotNone(sq.PROFILE_OK.fullmatch("a.b-c_1"))

    def test_a_check_print_whose_start_loads_no_profile_is_warned_about(self):
        p = self.p
        p.settings = {"gcode_macro PRINT_START": {"gcode": "G28\nM109 S{params.EXTRUDER_TEMP}"},
                      "gcode_macro PRINT_END": {"gcode": "M104 S0"}}
        self.assertEqual(sq.info(p)["setup"]["loads_skew"], "")
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60 CONFIRMED=1 CHECK=1")
        plan = sq.load(self.data)["plan"]
        self.assertIn("would run WITHOUT skew correction", plan["warning"])
        self.assertIn("this file never passes through the slicer", plan["warning"])
        self.assertIn("SKEW_PROFILE LOAD=motioncal as the last start line", plan["warning"])
        self.assertTrue(any("WITHOUT skew correction" in x for x in p.said))
        # a normal print needs no such line
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60")
        self.assertEqual(sq.load(self.data)["plan"]["warning"], "")
        # the line in the start lines themselves
        sq.store_lines(p, {"start": ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle}",
                                     "SKEW_PROFILE LOAD=mine"], "end": ["PRINT_END"]})
        self.assertEqual(sq.info(p)["setup"]["loads_skew"], "mine")
        p.run("MOTIONCAL_SQUARE_FILE NOZZLE_TEMP=220 BED_TEMP=60 CHECK=1")
        self.assertEqual(sq.load(self.data)["plan"]["warning"], "")

    def test_a_macro_that_loads_the_profile_counts_also_through_another_macro(self):
        raw = {"gcode_macro PRINT_START": {"gcode": "G28\n  _AFTER_HOMING  X=1\nM109 S200"},
               "gcode_macro _after_homing": {"gcode": "BED_MESH_PROFILE LOAD=default\n_SKEW"},
               "gcode_macro _SKEW": {"gcode": "skew_profile  load = deep"},
               "gcode_macro OTHER": {"gcode": "G28"}}
        macros = sq.skew_macros(raw)
        self.assertEqual(macros, {"_SKEW": "deep", "_AFTER_HOMING": "deep", "PRINT_START": "deep"})
        self.assertEqual(sq.lines_load_skew(["PRINT_START BED=60"], macros), "deep")
        self.assertEqual(sq.lines_load_skew(["OTHER", "M109 S200"], macros), "")
        self.assertEqual(sq.lines_load_skew(["G28", "SKEW_PROFILE LOAD=x"], {}), "x")
        su = sq._setup(kinfo(gcode_dir=self.gcodes), {}, raw)
        self.assertEqual(su["skew_macros"], macros)
        self.assertEqual(su["loads_skew"], "deep")          # PRINT_START is the start line

    def test_use_keeps_the_other_planes(self):
        p = self.p
        p.run_script("SET_SKEW XZ=141.6,141.4,99.8 YZ=142.4,140.5,99.5")
        xz, yz = self.now()[1:]
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 PROFILE=three")
        self.assertEqual(self.now()[1:], [xz, yz])
        self.assertEqual(p.skew.skew_profiles["three"]["xz_skew"], xz)

    def test_save_now_goes_through_save_config(self):
        p = self.p
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        p.run("MOTIONCAL_SQUARE_APPLY SAVE=1 PROFILE=a.b-c_1 REQ=s1")
        self.assertEqual(p.ran[-1], "SAVE_CONFIG")
        rec = cfgsave.load(self.data)
        self.assertEqual((rec["state"], rec["save"], rec["kind"]), ("saving", True, "skew"))
        self.assertIn("skew_correction a.b-c_1", rec["want"])
        self.assertEqual(cfgsave.pending_load(self.data), [])
        self.assertTrue(any("SKEW_PROFILE LOAD=a.b-c_1" in s for s in p.said))

    def test_without_the_section_it_says_what_to_add(self):
        p = Printer(self.SKEW_FILE, self.data, section=False)
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 REQ=n1")
        text = str(c.exception)
        self.assertIn("has no [skew_correction] section", text)
        self.assertIn("Add a line that says exactly [skew_correction]", text)
        self.assertIn("MotionCal does not edit printer.cfg itself", text)
        rec = cfgsave.load(self.data)
        self.assertEqual((rec["state"], rec["req"]), ("failed", "n1"))
        self.assertEqual(p.ran, [])
        info = sq.info(p)
        self.assertFalse(info["skew"]["section"])
        self.assertEqual(info["skew"]["add"], "[skew_correction]")

    def test_refusals_of_use(self):
        p = self.p
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertIn("no measurement to use", str(c.exception))
        p.run("MOTIONCAL_SQUARE_MEASURE AC=130.30 BD=129.90 AD=99.80")
        with self.assertRaises(RuntimeError) as c:
            p.run('MOTIONCAL_SQUARE_APPLY QUEUE=1 PROFILE="my skew"')
        self.assertIn("letters, digits", str(c.exception))
        with self.assertRaises(RuntimeError):
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1 ID=nothing")
        p.state = "printing"
        with self.assertRaises(RuntimeError) as c:
            p.run("MOTIONCAL_SQUARE_APPLY QUEUE=1")
        self.assertIn("print is active", str(c.exception))
        self.assertEqual(self.now(), [0., 0., 0.])

    def test_info_for_the_card(self):
        p = self.p
        info = sq.info(p)
        json.dumps(info)
        self.assertTrue(info["available"])
        self.assertEqual(info["skew"]["loads"], [{"macro": "PRINT_START", "profile": "my_skew"}])
        # the name PRINT_START loads: then the start G-code needs no change
        self.assertEqual(info["profile_default"], "my_skew")
        self.assertEqual(info["start_line"], "SKEW_PROFILE LOAD=my_skew")
        p.settings = {}
        self.assertEqual(sq.info(p)["profile_default"], "motioncal")
        p.settings = {"gcode_macro START_PRINT": {"gcode": "skew_profile load = other"}}
        self.assertEqual(sq.info(p)["profile_default"], "other")
        p.settings = {}
        self.assertFalse(info["skew"]["on"])
        self.assertEqual(info["geometry"]["diagonal"], GEO["diagonal"])
        self.assertEqual(info["setup"]["problems"], [])
        p.run_script("SET_SKEW XY=140.4,142.8,99.8")
        p.run_script("SKEW_PROFILE SAVE=my_skew")
        info = sq.info(p)
        self.assertEqual(info["profile_default"], "my_skew")       # the only stored one
        self.assertAlmostEqual(info["skew"]["profiles"]["my_skew"]["deg"], -0.9711, places=3)
        self.assertTrue(info["skew"]["on"])


class KalicoSide(KlipperSide):
    SKEW_FILE = "/tmp/kalico_src/main/klippy/extras/skew_correction.py"


class Outside(unittest.TestCase):
    def test_the_module_offers_what_the_tab_asks_for(self):
        from motioncal import mech
        names = [n for n, _f, _h in sq.COMMANDS]
        self.assertEqual(names, ["SQUARE_FILE", "SQUARE_BEGIN", "SQUARE_END",
                                 "SQUARE_MEASURE", "SQUARE_APPLY"])
        self.assertTrue(set(names) <= {n for n, _f, _h in mech.commands()})
        self.assertEqual(sq.summary_lines(None), [])
        self.assertIsNone(sq.analyze("/nowhere", {}))
        with self.assertRaises(mech.MechError):
            sq.run(None, None, None, None, None)

    def test_dashboard_commands_are_allowed(self):
        from motioncal import webapi
        for name, gcode in (("square_file", "MOTIONCAL_SQUARE_FILE"),
                            ("square_measure", "MOTIONCAL_SQUARE_MEASURE"),
                            ("square_apply", "MOTIONCAL_SQUARE_APPLY")):
            self.assertEqual(webapi.COMMANDS[name][0], gcode)
            self.assertFalse(webapi.COMMANDS[name][2])          # nothing here moves
        for v in ("130.25", "0.4", "my_skew", "a.b-c_1"):
            self.assertTrue(webapi.safe_value("AC", v))
        # a newline at the end does not slip through ("$" would let it)
        for key, v in (("PROFILE", "my_skew\n"), ("AC", "130.25\n"), ("CHIP", "adxl345\n"),
                       ("STEPPER", "stepper_x\n"), ("MOTOR", "ldo-42sth48\n")):
            self.assertFalse(webapi.safe_value(key, v), (key, v))
        self.assertIsNone(webapi.HARMONICS_OK.match("1,2\n"))


if __name__ == "__main__":
    unittest.main()
