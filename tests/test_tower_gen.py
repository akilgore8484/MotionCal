# MotionCal - the shaper comparison tower: the print generator
#
# This file may be distributed under the terms of the GNU GPLv3 license.
"""Tests for motioncal/tower.

The ringing tower model is not part of MotionCal. Tests that need it read
it from a Klipper or Kalico source folder and are skipped when none is
found; the others build their own small models (a box, a box with a hole,
and a plain L of the tower's size).
"""
import math
import os
import struct
import sys
import tempfile
import time
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import tower                                   # noqa: E402
from motioncal.tower import TowerError, build, geom           # noqa: E402
from motioncal.tower import gcode as tgcode                   # noqa: E402
from motioncal.tower import plan, slicing                     # noqa: E402
from motioncal.tower.stl import read_stl                      # noqa: E402

REAL = [p for p in (
    os.environ.get("MOTIONCAL_RINGING_TOWER", ""),
    "/home/claude/ref/klipper/docs/prints/ringing_tower.stl",
    "/tmp/kalico_src/be/docs/prints/ringing_tower.stl",
    os.path.expanduser("~/klipper/docs/prints/ringing_tower.stl"),
    os.path.expanduser("~/kalico/docs/prints/ringing_tower.stl"),
) if p and os.path.isfile(p)]
NEED_REAL = unittest.skipUnless(
    REAL, "the ringing tower model was not found (it is not shipped with "
          "MotionCal; set MOTIONCAL_RINGING_TOWER to its path)")
TMP = tempfile.mkdtemp(prefix="mc_tower_")


# ---- small models made here ------------------------------------------------
def prism(poly, height, holes=()):
    """Triangles of an upright prism over an anticlockwise polygon (side
    walls only plus flat fans for the ends; enough for slicing tests)."""
    tris = []

    def walls(pts, flip):
        n = len(pts)
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            q = [(a[0], a[1], 0.), (b[0], b[1], 0.), (b[0], b[1], height),
                 (a[0], a[1], height)]
            t1, t2 = [q[0], q[1], q[2]], [q[0], q[2], q[3]]
            if flip:
                t1, t2 = t1[::-1], t2[::-1]
            tris.extend([t1, t2])
    walls(poly, False)
    for hole in holes:                      # given anticlockwise as well
        walls(hole, True)
    c = np.mean(poly, axis=0)
    n = len(poly)
    for i in range(n):                      # end caps (never cut mid-height)
        a, b = poly[i], poly[(i + 1) % n]
        tris.append([(c[0], c[1], height), (a[0], a[1], height), (b[0], b[1], height)])
        tris.append([(c[0], c[1], 0.), (b[0], b[1], 0.), (a[0], a[1], 0.)])
    return np.array(tris, dtype=float)


def write_ascii(path, tris):
    with open(path, "w") as f:
        f.write("solid test\n")
        for t in tris:
            f.write(" facet normal 0 0 0\n  outer loop\n")
            for v in t:
                f.write("   vertex %r %r %r\n" % (float(v[0]), float(v[1]), float(v[2])))
            f.write("  endloop\n endfacet\n")
        f.write("endsolid test\n")
    return path


def write_binary(path, tris, header=b"solid looks like text but is binary"):
    with open(path, "wb") as f:
        f.write(header.ljust(80, b" "))
        f.write(struct.pack("<I", len(tris)))
        for t in tris:
            f.write(struct.pack("<3f", 0., 0., 0.))
            for v in t:
                f.write(struct.pack("<3f", *[float(x) for x in v]))
            f.write(struct.pack("<H", 0))
    return path


L_POLY = [(0, 0), (120, 0), (120, 8), (8, 8), (8, 120), (0, 120)]
PLAIN_L = write_ascii(os.path.join(TMP, "plain_l.stl"), prism(L_POLY, 60.))


def opts(size=350, **kw):
    o = {"bed": {"x": [0, size], "y": [0, size]}, "nozzle": 0.4,
         "filament": 1.75, "bands": 3}
    o.update(kw)
    return o


def parse(text):
    """Tiny G-code reader: every G1 as a dict; other lines kept by number."""
    x = y = z = None
    f = None
    moves, other = [], []
    layer = band = -1
    for n, line in enumerate(text.splitlines()):
        if line.startswith("; LAYER "):
            layer = int(line.split()[2])
        if line.startswith("; MOTIONCAL band "):
            band = int(line.split()[3])
        if not line.startswith("G1 "):
            other.append((n, line))
            continue
        w = {}
        for part in line.split()[1:]:
            assert part[0] in "XYZEF", line
            w[part[0]] = float(part[1:])
            assert math.isfinite(w[part[0]]), line
        nx, ny, nz = w.get("X", x), w.get("Y", y), w.get("Z", z)
        f = w.get("F", f)
        moves.append({"x0": x, "y0": y, "z0": z, "x": nx, "y": ny, "z": nz,
                      "e": w.get("E", 0.), "f": f, "layer": layer,
                      "band": band, "n": n, "has_xy": "X" in w or "Y" in w})
        x, y, z = nx, ny, nz
    return moves, other


_CACHE = {}


def made(path=PLAIN_L, **kw):
    key = (path, repr(sorted(kw.items())))
    if key not in _CACHE:
        _CACHE[key] = build(path, opts(**kw))
    return _CACHE[key]


# ---- the pieces ------------------------------------------------------------
class StlTest(unittest.TestCase):
    def test_ascii_and_binary_read_the_same(self):
        tris = prism([(0, 0), (20, 0), (20, 10), (0, 10)], 5.)
        a = read_stl(write_ascii(os.path.join(TMP, "box_a.stl"), tris))
        b = read_stl(write_binary(os.path.join(TMP, "box_b.stl"), tris))
        self.assertEqual(a.shape, (len(tris), 3, 3))
        self.assertTrue(np.array_equal(a, b))

    def test_bad_files(self):
        with self.assertRaises(TowerError) as c:
            read_stl(os.path.join(TMP, "nothing_here.stl"))
        self.assertIn("not found", str(c.exception))
        junk = os.path.join(TMP, "junk.stl")
        with open(junk, "wb") as f:
            f.write(b"this is not a model at all\n" * 20)
        with self.assertRaises(TowerError):
            read_stl(junk)
        empty = os.path.join(TMP, "empty.stl")
        open(empty, "wb").close()
        with self.assertRaises(TowerError):
            read_stl(empty)
        with self.assertRaises(TowerError):
            read_stl(None)
        nan = os.path.join(TMP, "nan.stl")
        with open(nan, "w") as f:
            f.write("solid x\nfacet normal 0 0 0\nouter loop\nvertex 0 0 0\n"
                    "vertex 1 0 0\nvertex nan 1 0\nendloop\nendfacet\nendsolid\n")
        with self.assertRaises(TowerError):
            read_stl(nan)


class SliceTest(unittest.TestCase):
    def test_box_is_cut_exactly(self):
        tris = prism([(0, 0), (20, 0), (20, 10), (0, 10)], 5.)
        for z in (0.1, 2.5, 4.9):
            loops = slicing.slice_loops(tris, z)
            self.assertEqual(len(loops), 1)
            self.assertEqual(len(loops[0]), 4)
            self.assertAlmostEqual(slicing.area(loops[0]), 200., places=9)
            got = sorted((round(float(x), 9), round(float(y), 9)) for x, y in loops[0])
            self.assertEqual(got, [(0., 0.), (0., 10.), (20., 0.), (20., 10.)])

    def test_plane_through_corner_points(self):
        # a pyramid's base corners lie exactly on z = 0, its tip on z = 4
        base = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
        tip = (5, 5, 4)
        tris = [[base[i], base[(i + 1) % 4], tip] for i in range(4)]
        tris += [[base[0], base[2], base[1]], [base[0], base[3], base[2]]]
        tris = np.array(tris, dtype=float)
        loops = slicing.slice_loops(tris, 2.0)
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(slicing.area(loops[0]), 25., places=6)
        loops = slicing.slice_loops(tris, 0.0)        # exactly on the base
        self.assertEqual(len(loops), 1)
        self.assertAlmostEqual(slicing.area(loops[0]), 100., places=3)
        self.assertEqual(slicing.slice_loops(tris, 9.), [])

    def test_hole_comes_out_clockwise_and_is_left_out(self):
        tris = prism([(0, 0), (30, 0), (30, 30), (0, 30)], 10.,
                     holes=[[(10, 10), (20, 10), (20, 20), (10, 20)]])
        loops = slicing.slice_loops(tris, 5.)
        areas = sorted(round(slicing.area(l), 6) for l in loops)
        self.assertEqual(areas, [-100., 900.])
        loop, extra = slicing.outline(tris, 5.)
        self.assertEqual(extra, 1)
        self.assertAlmostEqual(slicing.area(loop), 900.)

    def test_open_mesh_is_refused(self):
        tris = prism([(0, 0), (20, 0), (20, 10), (0, 10)], 5.)
        with self.assertRaises(TowerError) as c:
            slicing.slice_loops(tris[2:], 2.5)        # one wall missing
        self.assertIn("does not close", str(c.exception))

    def test_tidy_drops_points_on_a_straight_run(self):
        loop = np.array([(0, 0), (5, 0), (10, 0), (10, 0), (10, 10), (0, 10.)])
        self.assertEqual(len(slicing.tidy(loop)), 4)

    @NEED_REAL
    def test_every_layer_of_the_tower_closes(self):
        tris = plan.check_model(read_stl(REAL[0]))
        for i in range(300):
            loops = slicing.slice_loops(tris, (i + 0.5) * 0.2)
            self.assertEqual(len(loops), 1, "layer %d" % i)
            a = slicing.area(loops[0])
            self.assertTrue(1600. < a < 1750., "layer %d area %.1f" % (i, a))
            f = plan.faces(loops[0])
            self.assertAlmostEqual(f["t_x"], 8., places=6)
            self.assertAlmostEqual(f["t_y"], 8., places=6)
            self.assertGreater(f["run_x"], 25.)
            self.assertGreater(f["run_y"], 25.)


class OffsetTest(unittest.TestCase):
    SQ = np.array([(0, 0), (10, 0), (10, 10), (0, 10.)])

    def test_square_grows_and_shrinks(self):
        out = geom.offset(self.SQ, 1.)
        self.assertEqual(len(out), 1)
        self.assertAlmostEqual(slicing.area(out[0]), 144., places=6)
        inn = geom.offset(self.SQ, -1.)
        self.assertAlmostEqual(slicing.area(inn[0]), 64., places=6)
        self.assertEqual(geom.offset(self.SQ, -5.5), [])
        same = geom.offset(self.SQ, 0.)
        self.assertAlmostEqual(slicing.area(same[0]), 100.)

    def test_clockwise_input_is_handled(self):
        out = geom.offset(self.SQ[::-1], 1.)
        self.assertAlmostEqual(slicing.area(out[0]), 144., places=6)

    def test_l_shape(self):
        l = np.array(L_POLY, dtype=float)
        a0 = slicing.area(l)
        inn = geom.offset(l, -1.)
        # the inside corner keeps a sharp corner, so the area is exact
        self.assertEqual(len(inn), 1)
        self.assertAlmostEqual(slicing.area(inn[0]), a0 - geom.length(l) + 4 * 1., places=6)
        self.assertEqual(geom.offset(l, -4.5), [])
        out = geom.offset(l, 2.)
        self.assertAlmostEqual(slicing.area(out[0]), a0 + 2 * geom.length(l) + 4 * 4., places=6)

    def test_narrow_neck_splits_in_two(self):
        bell = np.array([(0, 0), (10, 0), (10, 4), (20, 4), (20, 0), (30, 0),
                         (30, 10), (20, 10), (20, 6), (10, 6), (10, 10), (0, 10.)])
        parts = geom.offset(bell, -1.5)
        self.assertEqual(len(parts), 2)
        for p in parts:
            self.assertAlmostEqual(slicing.area(p), 7. * 7., places=6)

    def test_pocket_behind_a_slit_closes_when_growing(self):
        # a keyhole like the one on the tower's faces: a slit 0.15 wide
        key = np.array([(0, 0), (9.925, 0), (9.925, 1), (7, 5), (13, 5),
                        (10.075, 1), (10.075, 0), (20, 0), (20, 8), (0, 8.)])
        grown = geom.offset(key, 0.4)
        self.assertAlmostEqual(float(grown[0][:, 1].min()), -0.4, places=6)
        self.assertEqual(len([p for p in grown[0] if -0.39 < p[1] < 0.5]), 0)
        shrunk = geom.offset(key, -0.225)         # the wall follows the pocket
        self.assertEqual(len(shrunk), 1)
        self.assertGreater(len(shrunk[0]), 8)

    def test_distance_is_kept_everywhere(self):
        key = np.array([(0, 0), (9.925, 0), (9.925, 1), (7, 5), (13, 5),
                        (10.075, 1), (10.075, 0), (20, 0), (20, 8), (0, 8.)])
        for d in (-0.225, -0.56, 0.18, 1.0, 3.0):
            for loop in geom.offset(key, d):
                a, b = geom.edges(loop)
                pts = np.concatenate([a, 0.5 * (a + b)])
                dist = geom.dist_to_outline(pts, key)
                self.assertGreater(dist.min(), abs(d) - 1e-6, d)

    def test_inside(self):
        got = geom.inside([(5, 5), (15, 5), (-1, 5)], self.SQ)
        self.assertEqual(list(got), [True, False, False])

    def test_fill_lines_cover_the_area(self):
        for angle in (0., 45., 135.):
            segs = geom.fill_lines([self.SQ], 0.5, angle)
            total = sum(math.hypot(*(s[1] - s[0])) for s in segs)
            self.assertAlmostEqual(total * 0.5, 100., delta=3.)
            for s in segs:
                self.assertTrue((s > -1e-6).all() and (s < 10 + 1e-6).all())

    def test_simplify_removes_only_tiny_bumps(self):
        loop = np.array([(0, 0), (5, 0), (5.01, 0.02), (5.02, 0), (10, 0),
                         (10, 10), (0, 10.)])
        self.assertEqual(len(geom.simplify(loop)), 4)
        notch = np.array([(0, 0), (4, 0), (5, 1), (6, 0), (10, 0), (10, 10), (0, 10.)])
        self.assertEqual(len(geom.simplify(notch)), 7)

    @NEED_REAL
    def test_wall_line_exists_on_every_layer_at_several_sizes(self):
        tris = plan.check_model(read_stl(REAL[0]))
        for i in range(0, 300, 3):
            loop, _ = slicing.outline(tris, (i + 0.5) * 0.2)
            for s in (1., 0.885, 0.6):
                wall = geom.offset(loop * s, -0.225)
                self.assertTrue(wall, "layer %d scale %g" % (i, s))
                expect = slicing.area(loop * s) - 0.225 * geom.length(loop * s)
                self.assertAlmostEqual(slicing.area(wall[0]), expect,
                                       delta=0.03 * expect)


class ExtrusionMathTest(unittest.TestCase):
    def test_bead_and_filament(self):
        # 0.45 wide, 0.2 high: 0.2 * 0.25 + pi * 0.01
        self.assertAlmostEqual(tgcode.bead_area(0.45, 0.2), 0.05 + math.pi * 0.01)
        per_mm = tgcode.e_per_mm(0.45, 0.2, 1.75)
        self.assertAlmostEqual(per_mm, 0.0814159265 / 2.4052818754, places=7)
        self.assertAlmostEqual(tgcode.e_per_mm(0.45, 0.2, 1.75, 0.9), 0.9 * per_mm)
        self.assertAlmostEqual(tgcode.line_spacing(0.45, 0.2),
                               0.45 - 0.2 * (1 - math.pi / 4))

    def test_move_time(self):
        m = [(1., 0., 100., 100.)]
        self.assertAlmostEqual(tgcode.move_time(m), 1.0)
        # from rest to 100 mm/s and back at 1000 mm/s^2 costs v/a extra
        self.assertAlmostEqual(tgcode.move_time(m, accel=1000.), 1.1)
        # too short to reach speed: a triangle, 2 * sqrt(d / a)
        self.assertAlmostEqual(tgcode.move_time([(1., 0., 2., 100.)], accel=1000.),
                               2. * math.sqrt(2. / 1000.))
        # two moves in line are one long move; a stop between them is not
        two = [(1., 0., 50., 100.), (1., 0., 50., 100.)]
        self.assertAlmostEqual(tgcode.move_time(two, accel=1000.), 1.1)
        self.assertAlmostEqual(
            tgcode.move_time([two[0], None, two[1]], accel=1000.), 1.2)
        # a right-angle corner is slower than going straight
        bend = [(1., 0., 50., 100.), (0., 1., 50., 100.)]
        t = tgcode.move_time(bend, accel=1000.)
        self.assertTrue(1.1 < t < 1.2, t)


class OptionsTest(unittest.TestCase):
    def bad(self, word, **kw):
        o = opts(**kw)
        with self.assertRaises(TowerError) as c:
            tower.check(o)
        self.assertIn(word, str(c.exception))

    def test_defaults(self):
        o = tower.check(opts())
        self.assertEqual(o["layer_height"], 0.2)
        self.assertAlmostEqual(o["line_width"], 0.45)
        self.assertEqual((o["speed"], o["first_speed"], o["travel_speed"]),
                         (100., 30., 150.))
        self.assertEqual((o["brim"], o["ref_height"], o["flow"]), (5., 6., 1.))
        self.assertIs(o["ticks"], True)
        self.assertEqual(o["band_start"], [[], [], [], []])
        self.assertEqual((o["start"], o["end"], o["after_first_layer"]), ([], [], []))

    def test_every_setting_is_checked(self):
        with self.assertRaises(TowerError) as c:
            tower.check(None)
        self.assertIn("named values", str(c.exception))
        with self.assertRaises(TowerError):
            build(PLAIN_L, "fast please")
        self.bad("bed", bed=None)
        self.bad("bed", bed={"x": [0, 200]})
        self.bad("X range", bed={"x": [200, 0], "y": [0, 200]})
        self.bad("bed", bed={"x": [0, "wide"], "y": [0, 200]})
        self.bad("bed", bed={"x": [0, float("nan")], "y": [0, 200]})
        o = opts()
        del o["bed"]
        with self.assertRaises(TowerError):
            tower.check(o)
        for name in ("nozzle", "filament"):
            o = opts()
            del o[name]
            with self.assertRaises(TowerError) as c:
                tower.check(o)
            self.assertIn(name, str(c.exception))
        self.bad("nozzle", nozzle=0.05)
        self.bad("nozzle", nozzle="0.4")
        self.bad("nozzle", nozzle=True)
        self.bad("nozzle", nozzle=float("inf"))
        self.bad("filament", filament=0.4)
        self.bad("layer_height", layer_height=0.01)
        self.bad("too tall", layer_height=0.4)
        self.bad("line_width", line_width=0.2)
        self.bad("line_width", line_width=1.5)
        self.bad("speed", speed=0)
        self.bad("speed", speed=5000)
        self.bad("first_speed", first_speed=-1)
        self.bad("travel_speed", travel_speed=1)
        self.bad("brim", brim=-1)
        self.bad("brim", brim=50)
        self.bad("ref_height", ref_height=45)
        self.bad("reference band", ref_height=43, bands=3)
        self.bad("solid base", ref_height=1.5, base_height=1.0)
        self.bad("bands", bands=0)
        self.bad("bands", bands=4)
        self.bad("bands", bands=2.0)
        self.bad("bands", bands=None)
        self.bad("ticks", ticks="yes")
        self.bad("flow", flow=3)
        self.bad("fan", fan=2)
        self.bad("fan", fan=-0.1)
        self.bad("start", start="G28")
        self.bad("end", end=[1, 2])
        self.bad("after_first_layer", after_first_layer=7)
        self.bad("band_start", band_start=[[], []])
        self.bad("band_start", band_start="x")
        self.bad("band_start", band_start=[[], [], [], "G1"])
        self.bad("base_height", base_height=9)
        self.bad("margin", margin=-1)
        self.bad("retract", retract=20)
        self.bad("z_max", z_max="tall")
        self.bad("Z travel", z_max=50)
        self.bad("accel", accel=1)
        self.bad("Unknown", sped=100)

    def test_lines_are_split_and_kept(self):
        o = tower.check(opts(start=["G28\nM104 S200\r\n", "M83\rG92 E0", "", "M117 a  "],
                             end=("M84",)))
        self.assertEqual(o["start"], ["G28", "M104 S200", "M83", "G92 E0", "", "M117 a"])
        self.assertEqual(o["end"], ["M84"])

    def test_odd_characters_in_lines_are_refused(self):
        for bad in ("G1 X1\x00", "M117 \x1b[2J", "G28\x7f", "\x08G28"):
            with self.assertRaises(TowerError) as c:
                tower.check(opts(start=[bad]))
            self.assertIn("control character", str(c.exception))
        tower.check(opts(start=["M117 tab\there", "; caf\u00e9"]))    # fine
        for name in ("start", "end", "after_first_layer"):
            with self.assertRaises(TowerError) as c:
                tower.check(opts(**{name: [" ; MOTIONCAL band 2"]}))
            self.assertIn("band marks", str(c.exception))
        with self.assertRaises(TowerError):
            tower.check(opts(band_start=[[], ["; motioncal band 1"], [], []]))

    def test_none_means_default_and_huge_numbers_are_refused(self):
        o = tower.check(opts(speed=None, layer_height=None, line_width=None,
                             z_max=None, accel=None, start=None, band_start=None))
        self.assertEqual((o["speed"], o["layer_height"]), (100., 0.2))
        self.assertAlmostEqual(o["line_width"], 0.45)
        big = 10 ** 400
        for name in ("nozzle", "filament", "speed", "layer_height", "line_width",
                     "brim", "flow", "fan", "z_max", "accel", "margin"):
            with self.assertRaises(TowerError) as c:
                tower.check(opts(**{name: big}))
            self.assertIn(name, str(c.exception))
        for bed in ({"x": [0, big], "y": [0, 200]}, {"x": [0, 200], "y": [-big, 200]},
                    {"x": [0, 1e308], "y": [0, 200]}, {"x": [0, 1e15], "y": [0, 1e15]},
                    {"x": [-20000, 300], "y": [0, 300]}):
            with self.assertRaises(TowerError) as c:
                tower.check(opts(bed=bed))
            self.assertIn("range", str(c.exception))
        with self.assertRaises(TowerError) as c:
            tower.check(opts(z_max="tall"))
        self.assertTrue(str(c.exception).startswith("The highest Z position"))

    def test_given_settings_are_not_changed(self):
        o = opts(start=["G28"], band_start=[["a"], ["b"], ["c"], ["d"]])
        before = repr(o)
        build(PLAIN_L, o)
        self.assertEqual(repr(o), before)


# ---- the whole print -------------------------------------------------------
SUMMARY_KEYS = {"size", "scale", "layers", "band_z", "filament_mm", "time_s",
                "min_xy", "max_xy", "ticks", "warnings"}


class BuildTest(unittest.TestCase):
    def test_interface(self):
        self.assertTrue(issubclass(TowerError, Exception))
        r = made()
        self.assertEqual(set(r), {"gcode", "summary"})
        self.assertIsInstance(r["gcode"], str)
        s = r["summary"]
        self.assertTrue(SUMMARY_KEYS <= set(s), SUMMARY_KEYS - set(s))
        self.assertEqual(s["size"], [120., 120., 60.])
        self.assertEqual(s["scale"], 1.)
        self.assertEqual(s["layers"], 300)
        self.assertEqual(s["band_z"], [[0., 6.], [6., 24.], [24., 42.], [42., 60.]])
        self.assertEqual(s["warnings"], [])
        self.assertGreater(s["filament_mm"], 1000.)
        self.assertGreater(s["time_s"], 600.)
        import json
        json.dumps(s)                       # plain data only

    def test_no_klipper_needed_and_nothing_written(self):
        before = set(os.listdir(TMP))
        made()
        self.assertEqual(set(os.listdir(TMP)), before)
        # in a fresh Python: loading the generator pulls in neither Klipper
        # nor anything beyond the standard library and numpy
        import subprocess
        root = os.path.join(os.path.dirname(__file__), "..")
        code = ("import sys; sys.path.insert(0, %r); "
                "import motioncal.tower, motioncal.tower.plan; "
                "bad = [m for m in sys.modules if m.split('.')[0] in "
                "('klippy', 'matplotlib', 'scipy', 'extras', 'gcode', 'toolhead')]; "
                "print(bad)" % root)
        out = subprocess.check_output([sys.executable, "-c", code]).decode().strip()
        self.assertEqual(out, "[]")
        src = os.path.join(os.path.dirname(tower.__file__))
        for fn in os.listdir(src):
            if fn.endswith(".py"):
                text = open(os.path.join(src, fn)).read()
                self.assertNotIn("matplotlib", text)
                self.assertNotIn("klippy", text)

    def test_gcode_reads_back_clean(self):
        r = made(start=["G28", "M109 S220"], end=["M104 S0"])
        moves, other = parse(r["gcode"])
        self.assertGreater(len(moves), 2000)
        text = r["gcode"]
        for word in ("nan", "inf", "G2 ", "G3 ", "e+", "e-"):
            self.assertNotIn(word, text.replace("; ", ""), word)
        lines = text.splitlines()
        self.assertEqual(lines[1:3], ["G28", "M109 S220"])
        self.assertEqual(lines[-1], "M104 S0")
        body = [l for n, l in other]
        for must in ("G21", "G90", "M83", "G92 E0"):
            self.assertEqual(body.count(must), 1, must)      # no lines inserted
        self.assertLess(lines.index("M83"), min(m["n"] for m in moves))
        allowed = ("G21", "G90", "M83", "G92 E0", "G28", "M109 S220",
                   "M104 S0", "M107")
        for n, l in other:
            self.assertTrue(l.startswith(";") or l in allowed
                            or l.startswith("M106 S"), l)

    def test_filament_books_balance(self):
        r = made(retract=0.5)
        moves, _ = parse(r["gcode"])
        fed = sum(m["e"] for m in moves if m["e"] > 0 and m["has_xy"])
        self.assertAlmostEqual(fed, r["summary"]["filament_mm"], delta=0.06)
        # every retraction is undone except the one before the end lines
        net = sum(m["e"] for m in moves)
        self.assertAlmostEqual(net, fed - 0.5, delta=1e-6)
        back = [m["e"] for m in moves if not m["has_xy"] and m["e"] != 0]
        self.assertTrue(all(abs(abs(e) - 0.5) < 1e-9 for e in back))

    def test_extrusion_matches_the_written_length(self):
        r = made()
        per_mm = tgcode.e_per_mm(0.45, 0.2, 1.75)
        moves, _ = parse(r["gcode"])
        s = r["summary"]
        base_layers = s["base_layers"]
        checked = 0
        for m in moves:
            if m["e"] <= 0 or not m["has_xy"]:
                continue
            d = math.hypot(m["x"] - m["x0"], m["y"] - m["y0"])
            self.assertGreater(d, 0.)
            ratio = m["e"] / d
            # Klipper's default limit is 4 * nozzle^2 of bead
            self.assertLess(ratio * math.pi * 1.75 ** 2 / 4, 4 * 0.4 ** 2)
            if m["layer"] == base_layers + 1:
                self.assertLessEqual(ratio, per_mm + 6e-6 / d)   # flow grows
            else:
                self.assertAlmostEqual(m["e"], d * per_mm, delta=6e-6)
                checked += 1
        self.assertGreater(checked, 5000)
        total = sum(math.hypot(m["x"] - m["x0"], m["y"] - m["y0"])
                    for m in moves if m["e"] > 0 and m["has_xy"])
        self.assertAlmostEqual(total, s["path_mm"], delta=0.2)

    def test_flow_setting_scales_the_filament(self):
        a = made()["summary"]["filament_mm"]
        b = made(flow=0.9)["summary"]["filament_mm"]
        self.assertAlmostEqual(b / a, 0.9, places=3)

    def test_first_climbing_lap_grows_from_nothing(self):
        r = made()
        moves, _ = parse(r["gcode"])
        lap = [m for m in moves if m["layer"] == r["summary"]["base_layers"] + 1
               and m["e"] > 0 and m["has_xy"]]
        ratios = [m["e"] / math.hypot(m["x"] - m["x0"], m["y"] - m["y0"]) for m in lap]
        self.assertLess(ratios[0], 0.25 * max(ratios))
        self.assertEqual(ratios, sorted(ratios))
        full = tgcode.e_per_mm(0.45, 0.2, 1.75)
        self.assertGreater(ratios[-1], 0.9 * full)

    def test_wall_climbs_one_layer_per_lap(self):
        r = made()
        s = r["summary"]
        moves, _ = parse(r["gcode"])
        spiral = [m for m in moves if m["layer"] > s["base_layers"] and m["e"] > 0]
        zs = [m["z"] for m in spiral]
        self.assertEqual(zs, sorted(zs))
        self.assertAlmostEqual(zs[-1], 60., places=3)
        self.assertAlmostEqual(spiral[0]["z0"], s["base_layers"] * 0.2, places=3)
        for layer in (10, 150, 300):
            lap = [m for m in spiral if m["layer"] == layer]
            self.assertAlmostEqual(lap[0]["z0"], (layer - 1) * 0.2, places=3)
            self.assertAlmostEqual(lap[-1]["z"], layer * 0.2, places=3)
            self.assertAlmostEqual(lap[-1]["x"], lap[0]["x0"], places=3)
            self.assertAlmostEqual(lap[-1]["y"], lap[0]["y0"], places=3)
        # no travel and no stop inside the climbing wall
        first, last = spiral[0]["n"], spiral[-1]["n"]
        inside = [m for m in moves if first <= m["n"] <= last]
        self.assertTrue(all(m["e"] > 0 for m in inside))
        # base layers are level
        for m in moves:
            if 1 <= m["layer"] <= s["base_layers"] and m["e"] > 0 and m["has_xy"]:
                self.assertAlmostEqual(m["z"], m["layer"] * 0.2, places=3)

    def test_wall_surface_is_the_models(self):
        r = made()
        moves, _ = parse(r["gcode"])
        lap = [m for m in moves if m["layer"] == 20 and m["e"] > 0]
        ox, oy = r["summary"]["origin"]
        xs = [m["x"] - ox for m in lap]
        ys = [m["y"] - oy for m in lap]
        half = 0.225                       # the line's middle sits half a line in
        self.assertAlmostEqual(min(xs), half, places=3)
        self.assertAlmostEqual(max(xs), 120 - half, places=3)
        self.assertAlmostEqual(min(ys), half, places=3)
        self.assertAlmostEqual(max(ys), 120 - half, places=3)
        # each lap starts at the inside corner of the L
        self.assertAlmostEqual(lap[0]["x0"] - ox, 8 - half, places=3)
        self.assertAlmostEqual(lap[0]["y0"] - oy, 8 - half, places=3)

    def test_speeds(self):
        r = made(speed=80, first_speed=25, travel_speed=200)
        moves, _ = parse(r["gcode"])
        for m in moves:
            if m["e"] > 0 and m["has_xy"]:
                self.assertEqual(m["f"], 25 * 60 if m["layer"] == 1 else 80 * 60)
            elif m["has_xy"] and m["e"] == 0:
                self.assertEqual(m["f"], 200 * 60)

    def test_beds(self):
        beds = {"voron 0.2": ([0, 120], [0, 120]),
                "235": ([0, 235], [0, 235]),
                "350": ([0, 350], [0, 350]),
                "delta-style": ([-100, 100], [-100, 100]),
                "uneven": ([-5, 250], [0, 210]),
                "offset": ([20.5, 180.5], [-30, 160])}
        for name, (bx, by) in beds.items():
            o = opts()
            o["bed"] = {"x": bx, "y": by}
            r = build(PLAIN_L, o)
            s = r["summary"]
            moves, _ = parse(r["gcode"])
            xs = [m["x"] for m in moves if m["has_xy"]]
            ys = [m["y"] for m in moves if m["has_xy"]]
            margin = 2.0
            self.assertGreaterEqual(min(xs), bx[0] + margin, name)
            self.assertLessEqual(max(xs), bx[1] - margin, name)
            self.assertGreaterEqual(min(ys), by[0] + margin, name)
            self.assertLessEqual(max(ys), by[1] - margin, name)
            # the summary's box is the printed plastic, half a line wider
            self.assertAlmostEqual(s["min_xy"][0], min(
                min(m["x"], m["x0"]) for m in moves if m["e"] > 0 and m["has_xy"]) - 0.225, places=3)
            self.assertGreaterEqual(s["min_xy"][0], bx[0] + margin - 1e-6, name)
            self.assertLessEqual(s["max_xy"][0], bx[1] - margin + 1e-6, name)
            self.assertGreaterEqual(s["min_xy"][1], by[0] + margin - 1e-6, name)
            self.assertLessEqual(s["max_xy"][1], by[1] - margin + 1e-6, name)
            # centred on the bed
            self.assertAlmostEqual(0.5 * (s["min_xy"][0] + s["max_xy"][0]),
                                   0.5 * (bx[0] + bx[1]), delta=0.01)
            self.assertAlmostEqual(0.5 * (s["min_xy"][1] + s["max_xy"][1]),
                                   0.5 * (by[0] + by[1]), delta=0.01)
            if name in ("voron 0.2",):
                self.assertLess(s["scale"], 1.)
            if name in ("235", "350", "delta-style"):
                self.assertEqual(s["scale"], 1.)

    def test_scaling(self):
        r = made(size=120)
        s = r["summary"]
        # 120 - 2 * 2 margin - 2 * brim (12 lines)
        reach = 12 * tgcode.line_spacing(0.45, 0.2)
        self.assertAlmostEqual(s["scale"], math.floor((116 - 2 * reach) / 120 * 1000) / 1000)
        self.assertEqual(s["size"][2], 60.)
        self.assertAlmostEqual(s["size"][0], 120 * s["scale"], places=3)
        self.assertEqual(len(s["warnings"]), 1)
        self.assertIn("%.1f %%" % (s["scale"] * 100), s["warnings"][0])
        self.assertIn("height is unchanged", s["warnings"][0])
        # no brim: fits at full size on 124 mm
        self.assertEqual(made(size=124.5, brim=0)["summary"]["scale"], 1.)

    def test_too_small_a_bed_is_refused(self):
        with self.assertRaises(TowerError) as c:
            build(PLAIN_L, opts(size=80))
        msg = str(c.exception)
        self.assertIn("too small", msg)
        self.assertIn("at least", msg)
        need = 0.6 * 120 + 2 * 12 * tgcode.line_spacing(0.45, 0.2) + 4
        build(PLAIN_L, opts(size=math.ceil(need) + 0.5))       # just fits
        with self.assertRaises(TowerError):
            build(PLAIN_L, opts(size=math.floor(need) - 1))

    def test_bands_sit_where_they_should(self):
        marks = [["; ref one", "; ref two"], ["; band A"], ["; band B"], ["; band C"]]
        r = build(PLAIN_L, opts(band_start=marks, start=["; S"], end=["; E"]))
        lines = r["gcode"].splitlines()
        moves, _ = parse(r["gcode"])
        where = []
        for k, block in enumerate(marks):
            for line in block:
                self.assertEqual(lines.count(line), 1, line)
            self.assertEqual(lines.count("; MOTIONCAL band %d" % k), 1)
            n = lines.index("; MOTIONCAL band %d" % k)
            self.assertEqual(lines[n + 1:n + 1 + len(block)], block)
            where.append(n)
        self.assertEqual(where, sorted(where))
        first_print = min(m["n"] for m in moves if m["e"] > 0)
        self.assertLess(where[0], first_print)
        self.assertGreater(where[0], lines.index("; S"))
        for k in (1, 2, 3):
            z = r["summary"]["band_z"][k][0]
            nxt = next(m for m in moves if m["n"] > where[k])
            self.assertAlmostEqual(nxt["z0"], z, places=3)
            before = [m for m in moves if m["n"] < where[k]]
            self.assertAlmostEqual(before[-1]["z"], z, places=3)
            self.assertEqual(nxt["band"], k)

    def test_band_counts(self):
        for bands, want in ((1, [[0, 6], [6, 60]]),
                            (2, [[0, 6], [6, 33], [33, 60]])):
            r = made(bands=bands)
            self.assertEqual(r["summary"]["band_z"], [[float(a), float(b)] for a, b in want])
            self.assertEqual(r["gcode"].count("; MOTIONCAL band"), bands + 1)
            self.assertEqual(len(r["summary"]["ticks"]), 2 * sum(range(1, bands + 1)))
        r = made(bands=3, ref_height=9)
        self.assertEqual(r["summary"]["band_z"][1], [9., 26.])

    def test_after_first_layer_and_fan(self):
        r = build(PLAIN_L, opts(after_first_layer=["; second layer now"], fan=0.5))
        lines = r["gcode"].splitlines()
        self.assertEqual(lines.count("; second layer now"), 1)
        n = lines.index("; second layer now")
        self.assertEqual(lines[n + 1:n + 3], ["G90", "M83"])
        self.assertTrue(lines[n + 3].startswith("; LAYER 2 "))
        self.assertEqual(lines.count("M106 S128"), 1)
        self.assertTrue(lines[lines.index("M106 S128") + 1].startswith("; LAYER 3 "))
        self.assertEqual(lines.count("M107"), 1)
        none = made(fan=0.)["gcode"]
        self.assertNotIn("M106", none)
        self.assertNotIn("M107", none)
        # with no base the second layer is already the climbing wall
        r = build(PLAIN_L, opts(after_first_layer=["; second layer now"], base_height=0))
        lines = r["gcode"].splitlines()
        n = lines.index("; second layer now")
        self.assertTrue(lines[n + 3].startswith("; LAYER 2 "))

    def test_base_and_brim_options(self):
        s = made()["summary"]
        self.assertEqual((s["base_layers"], s["brim_lines"]), (5, 12))
        r = made(base_height=0, brim=0)
        self.assertEqual((r["summary"]["base_layers"], r["summary"]["brim_lines"]), (0, 0))
        moves, _ = parse(r["gcode"])
        first = [m for m in moves if m["layer"] == 1 and m["e"] > 0]
        # only the wall on the first layer: one lap of the L
        self.assertAlmostEqual(sum(math.hypot(m["x"] - m["x0"], m["y"] - m["y0"])
                                   for m in first), 2 * (120 + 120) - 8 * 0.225, delta=0.05)
        self.assertLess(r["summary"]["filament_mm"], s["filament_mm"])

    def test_brim_lines_surround_the_first_layer(self):
        r = made()
        s = r["summary"]
        reach = 12 * tgcode.line_spacing(0.45, 0.2)
        ox, oy = s["origin"]
        self.assertAlmostEqual(s["min_xy"][0], ox - reach, places=2)
        self.assertAlmostEqual(s["max_xy"][0], ox + 120 + reach, places=2)
        moves, _ = parse(r["gcode"])
        later = [m for m in moves if m["layer"] > 1 and m["e"] > 0]
        self.assertGreaterEqual(min(m["x"] for m in later), ox + 0.2)

    def test_time_estimate(self):
        plain = made()["summary"]
        self.assertFalse(plain["time_counts_acceleration"])
        slow = made(accel=3000)["summary"]
        fast = made(accel=20000)["summary"]
        self.assertTrue(slow["time_counts_acceleration"])
        self.assertGreater(slow["time_s"], fast["time_s"])
        self.assertGreater(fast["time_s"], plain["time_s"])
        self.assertLess(slow["time_s"], 1.4 * plain["time_s"])
        self.assertLess(made(speed=200)["summary"]["time_s"], plain["time_s"])

    def test_z_lift_at_the_end_respects_z_max(self):
        for z_max, top, warn in ((250, 62., None), (None, 62., None),
                                 (62, 62., None), (61, 61., None),
                                 (60.5, 60.5, None), (60.2, 60.2, "only 0.2 mm"),
                                 (60, 60., "no room")):
            r = made(z_max=z_max) if z_max else made()
            moves, _ = parse(r["gcode"])
            zs = [m["z"] for m in moves if m["z"] is not None]
            self.assertAlmostEqual(max(zs), top, places=3, msg=z_max)
            self.assertAlmostEqual(zs[-1], top, places=3)
            self.assertAlmostEqual(r["summary"]["end_lift"], top - 60., places=3)
            got = [w for w in r["summary"]["warnings"] if "Z travel" in w]
            if warn:
                self.assertEqual(len(got), 1, z_max)
                self.assertIn(warn, got[0])
                self.assertIn("end lines", got[0])
            else:
                self.assertEqual(got, [], z_max)
        # the lift is the last move of the body, after the last retraction
        r = made(z_max=61)
        lines = r["gcode"].splitlines()
        self.assertEqual(lines[-3:-1], ["G1 E-0.50000 F1800", "G1 Z61.0000 F600"])

    def test_speed_and_modes_are_restated_after_supplied_lines(self):
        marks = [["G1 F300", "G91 ;b0"], ["G1 F1200", "M82 ;b1"], ["G0 F99"],
                 ["G91 ;b3", "M82 ;b3", "G1 F60"]]
        r = build(PLAIN_L, opts(band_start=marks, after_first_layer=["G1 F45", "G91 ;a"],
                                start=["G91 ;s", "M82 ;s", "G1 F77"]))
        lines = r["gcode"].splitlines()
        blocks = marks + [["G1 F45", "G91 ;a"]]
        for block in blocks:
            n = lines.index(block[0])
            after = lines[n + len(block):n + len(block) + 2]
            self.assertEqual(after, ["G90", "M83"], block)
            nxt = next(l for l in lines[n + len(block) + 2:] if l.startswith("G1 "))
            self.assertRegex(nxt, r" F\d+$", block)
        # the start lines are followed by the body's own mode lines
        n = lines.index("G1 F77")
        self.assertEqual(lines[n + 1:n + 5], ["G21", "G90", "M83", "G92 E0"])

        # read the file the way a printer does: modes and speed as left by
        # each line, and check what every printed move really runs at
        absolute, rel_e, f = True, False, None
        speeds = {}
        layer = 0
        for l in lines:
            if l.startswith("; LAYER "):
                layer = int(l.split()[2])
            w = l.split()
            if not w or w[0].startswith(";"):
                continue
            if w[0] == "G90":
                absolute = True
            elif w[0] == "G91":
                absolute = False
            elif w[0] == "M82":
                rel_e = False
            elif w[0] == "M83":
                rel_e = True
            elif w[0] in ("G0", "G1"):
                for part in w[1:]:
                    if part[0] == "F":
                        f = float(part[1:])
                if any(part[0] == "E" and float(part[1:]) > 0 for part in w[1:]) \
                        and any(part[0] in "XY" for part in w[1:]):
                    self.assertTrue(absolute and rel_e, l)
                    speeds.setdefault(layer, set()).add(f)
        self.assertEqual(speeds[1], {1800.})
        for layer in (2, 6, 31, 121, 211, 300):
            self.assertEqual(speeds[layer], {6000.}, layer)
        # nothing is added when no lines are supplied
        self.assertEqual(made()["gcode"].splitlines().count("G90"), 1)

    def test_flow_figure_and_hint(self):
        s = made()["summary"]
        self.assertAlmostEqual(s["flow_mm3_s"], 0.0814159 * 100, places=2)
        self.assertFalse(any("plastic per second" in w for w in s["warnings"]))
        s = made(speed=200)["summary"]
        self.assertAlmostEqual(s["flow_mm3_s"], 0.0814159 * 200, places=2)
        self.assertTrue(any("16 mm3 of plastic per second" in w for w in s["warnings"]))

    def test_layer_heights(self):
        r = made(layer_height=0.25)
        self.assertEqual(r["summary"]["layers"], 240)
        r = made(layer_height=0.28)
        self.assertEqual(r["summary"]["layers"], 214)
        self.assertTrue(any("59.92" in w for w in r["summary"]["warnings"]))

    def test_wide_nozzle_warns_about_no_narrow_place_on_a_plain_l(self):
        got = made(nozzle=0.8, layer_height=0.3, speed=40)["summary"]["warnings"]
        self.assertEqual(got, [])

    def test_fast_enough(self):
        t0 = time.time()
        build(PLAIN_L, opts(speed=101))
        self.assertLess(time.time() - t0, 20.)


class TickTest(unittest.TestCase):
    def laps(self, r, layer):
        moves, _ = parse(r["gcode"])
        ox, oy = r["summary"]["origin"]
        return [(round(m["x"] - ox, 3), round(m["y"] - oy, 3))
                for m in moves if m["layer"] == layer and m["e"] > 0]

    def test_notch_shape(self):
        sq = np.array([(0, 0), (10, 0), (10, 10), (0, 10.)])
        cut, ok = plan.notch(sq, (4., 0.), 1.5)
        self.assertTrue(ok)
        self.assertEqual(len(cut), 7)
        self.assertAlmostEqual(slicing.area(cut), 100. - 1.5 * 1.5)
        self.assertIn((4., 1.5), [tuple(p) for p in cut])
        same, ok = plan.notch(sq, (0.5, 0.), 1.5)       # too near a corner
        self.assertFalse(ok)
        self.assertEqual(len(same), 4)
        same, ok = plan.notch(sq, (4., 3.), 1.5)        # not on the outline
        self.assertFalse(ok)

    def test_tick_depth_tapers(self):
        self.assertEqual(plan.tick_depth(5., 9., 21.), 0.)
        self.assertAlmostEqual(plan.tick_depth(9.5, 9., 21.), 0.5)
        self.assertEqual(plan.tick_depth(15., 9., 21.), plan.TICK_DEPTH)
        self.assertAlmostEqual(plan.tick_depth(20.6, 9., 21.), 0.4)
        self.assertEqual(plan.tick_depth(22., 9., 21.), 0.)
        # never steeper than 45 degrees from one layer to the next
        d = [plan.tick_depth(0.1 + 0.2 * i, 9., 21.) for i in range(150)]
        self.assertLessEqual(max(abs(a - b) for a, b in zip(d, d[1:])), 0.2 + 1e-9)

    def test_summary_lists_the_ticks(self):
        s = made()["summary"]
        ticks = s["ticks"]
        self.assertEqual(len(ticks), 12)
        for band in (1, 2, 3):
            for letter in "XY":
                mine = [t for t in ticks if t["band"] == band and t["letter"] == letter]
                self.assertEqual(len(mine), band)
                z_lo, z_hi = s["band_z"][band]
                for t in mine:
                    self.assertEqual(t["z"], [z_lo + 3., z_hi - 3.])
                    self.assertEqual(t["z"][1] - t["z"][0], 12.)
                    mx, my = t["model_xy"]
                    if letter == "Y":       # back face of the leg along X
                        self.assertEqual(my, 8.)
                        self.assertTrue(100. < mx < 116.)
                    else:
                        self.assertEqual(mx, 8.)
                        self.assertTrue(100. < my < 116.)
                    self.assertAlmostEqual(t["xy"][0], mx + s["origin"][0], places=3)

    def test_ticks_in_the_bands_and_nowhere_else(self):
        on = made()
        off = made(ticks=False)
        self.assertEqual(off["summary"]["ticks"], [])
        s = on["summary"]
        half = 0.225
        for band, layer in ((0, 20), (1, 75), (2, 165), (3, 255)):
            a, b = self.laps(on, layer), self.laps(off, layer)
            extra = [p for p in a if p not in b]
            if band == 0:
                self.assertEqual(a, b)
                continue
            # per tick: the V's point, plus its two shoulders. The wall's
            # middle runs half a line inside the surface, so the point of
            # a right-angled V sits half a line times sqrt(2) deeper.
            tip = 8 - 1.5 - half * math.sqrt(2)
            deep_y = [p for p in extra if abs(p[1] - tip) < 0.002]
            deep_x = [p for p in extra if abs(p[0] - tip) < 0.002]
            self.assertEqual(len(deep_y), band, (layer, extra))
            self.assertEqual(len(deep_x), band, (layer, extra))
            for p in extra:
                on_x_leg_back = p[0] > 100 and 6. < p[1] < 8.
                on_y_leg_back = p[1] > 100 and 6. < p[0] < 8.
                self.assertTrue(on_x_leg_back or on_y_leg_back, p)
            # the judged (outer) faces and the leg ends are untouched
            for p in a:
                if p[1] < 1 or p[0] < 1:
                    self.assertIn(p, b)
        # between the ticks' height ranges the wall is the plain one
        for layer in (35, 118, 125, 208, 215, 298):
            self.assertEqual(self.laps(on, layer), self.laps(off, layer), layer)
        self.assertEqual(s["warnings"], [])

    def test_ticks_keep_their_size_when_the_tower_is_scaled(self):
        r = made(size=120)
        s = r["summary"]
        lap = self.laps(r, 255)
        tip = 8 * s["scale"] - 1.5 - 0.225 * math.sqrt(2)
        self.assertEqual(len([p for p in lap if abs(p[1] - tip) < 0.002 and p[0] > 60]), 3)
        self.assertEqual(len([p for p in lap if abs(p[0] - tip) < 0.002 and p[1] > 60]), 3)

    def test_ticks_left_off_when_there_is_no_room(self):
        # a face whose flat run is only 8 mm long
        poly = [(0, 0), (120, 0), (120, 8), (112, 8), (111, 7), (110, 8), (8, 8),
                (8, 120), (0, 120)]
        path = write_ascii(os.path.join(TMP, "short_run.stl"), prism(poly, 60.))
        r = build(path, opts())
        s = r["summary"]
        self.assertEqual({t["letter"] for t in s["ticks"]}, {"X"})
        self.assertTrue(any("left off" in w and "Y letter" in w for w in s["warnings"]))


class ModelCheckTest(unittest.TestCase):
    def refuse(self, tris, word):
        path = write_ascii(os.path.join(TMP, "wrong.stl"), tris)
        with self.assertRaises(TowerError) as c:
            build(path, opts())
        self.assertIn("not the standard ringing tower", str(c.exception))
        self.assertIn(word, str(c.exception))

    def test_other_models_are_refused(self):
        self.refuse(prism([(0, 0), (20, 0), (20, 20), (0, 20)], 20.), "measures")
        self.refuse(prism(L_POLY, 40.), "measures")
        self.refuse(prism([(0, 0), (120, 0), (120, 120), (0, 120)], 60.), "L-shaped")
        fat = [(0, 0), (120, 0), (120, 50), (50, 50), (50, 120), (0, 120)]
        self.refuse(prism(fat, 60.), "L-shaped")

    def test_not_a_regular_file(self):
        for path in (TMP, "/dev/zero", "/dev/null"):
            if not os.path.exists(path):
                continue
            with self.assertRaises(TowerError) as c:
                build(path, opts())
            self.assertIn("not a model file", str(c.exception))
        with self.assertRaises(TowerError):
            build(12345, opts())

    def test_oversized_file_is_refused_without_reading_it_all(self):
        from motioncal.tower import stl as tstl
        keep = tstl.MAX_BYTES
        tstl.MAX_BYTES = 1000
        try:
            with self.assertRaises(TowerError) as c:
                read_stl(PLAIN_L)
            self.assertIn("too large", str(c.exception))
        finally:
            tstl.MAX_BYTES = keep
        read_stl(PLAIN_L)

    def test_upper_case_text_stl(self):
        text = open(PLAIN_L).read().upper()
        path = os.path.join(TMP, "upper.stl")
        with open(path, "w") as f:
            f.write(text)
        self.assertTrue(np.array_equal(read_stl(path), read_stl(PLAIN_L)))

    def test_model_with_a_separate_part_is_refused(self):
        post = [(60, 60), (64, 60), (64, 64), (60, 64)]
        tris = np.concatenate([prism(L_POLY, 60.), prism(post, 60.)])
        path = write_ascii(os.path.join(TMP, "two_parts.stl"), tris)
        with self.assertRaises(TowerError) as c:
            build(path, opts())
        self.assertIn("separate parts or holes", str(c.exception))

    def test_line_too_wide_for_a_narrow_place_is_refused(self):
        # an L whose leg along X has a neck: 1.2 mm of solid for 10 mm
        poly = [(0, 0), (40, 0), (40, 6.8), (50, 6.8), (50, 0), (120, 0),
                (120, 8), (8, 8), (8, 120), (0, 120)]
        path = write_ascii(os.path.join(TMP, "neck.stl"), prism(poly, 60.))
        ok = build(path, opts())                     # 0.45 mm line: fine
        self.assertEqual(ok["summary"]["warnings"], [])
        warned = build(path, opts(nozzle=0.6, speed=40))      # 0.675: walls touch
        self.assertTrue(any("touch or overlap" in w for w in warned["summary"]["warnings"]))
        with self.assertRaises(TowerError) as c:
            build(path, opts(nozzle=1.2, layer_height=0.3))   # 1.35: no room
        msg = str(c.exception)
        self.assertIn("1.35 mm wide", msg)
        self.assertIn("1.2 mm nozzle", msg)
        self.assertIn("at most 1.15 mm wide", msg)
        self.assertIn("Even at full size", msg)
        # on a small bed the message names the bed that would do
        with self.assertRaises(TowerError) as c:
            build(path, opts(size=100, nozzle=0.8, layer_height=0.3))
        msg = str(c.exception)
        self.assertRegex(msg, r"at 7\d % of its size")
        self.assertRegex(msg, r"bed of at least 1\d\d mm")
        # a dead-end fin thinner than the line cannot be dropped silently
        fin = [(0, 0), (120, 0), (120, 8), (70, 8), (70, 30), (69.6, 30), (69.6, 8),
               (8, 8), (8, 120), (0, 120)]
        path = write_ascii(os.path.join(TMP, "fin.stl"), prism(fin, 60.))
        with self.assertRaises(TowerError) as c:
            build(path, opts())
        self.assertIn("too wide", str(c.exception))

    def test_model_may_sit_anywhere(self):
        moved = prism(L_POLY, 60.) + np.array([37., -12., 5.])
        path = write_ascii(os.path.join(TMP, "moved.stl"), moved)
        a = build(path, opts())
        self.assertEqual(a["gcode"], made()["gcode"])

    def test_binary_gives_the_same_print(self):
        path = write_binary(os.path.join(TMP, "plain_l_bin.stl"), prism(L_POLY, 60.))
        b = build(path, opts())
        self.assertEqual(b["gcode"], made()["gcode"])
        self.assertEqual(b["summary"], made()["summary"])


@NEED_REAL
class RealTowerTest(unittest.TestCase):
    def test_both_copies_are_usable(self):
        for p in REAL:
            tris = read_stl(p)
            self.assertEqual(tris.shape[1:], (3, 3))
            plan.check_model(tris)

    def test_full_print(self):
        r = made(path=REAL[0], start=["G28"], end=["M84"])
        s = r["summary"]
        self.assertEqual(s["size"], [120., 120., 60.])
        self.assertEqual(s["warnings"], [])
        self.assertEqual(s["loops_left_out"], 0)
        self.assertEqual(len(s["ticks"]), 12)
        self.assertTrue(5000. < s["filament_mm"] < 7500., s["filament_mm"])
        self.assertTrue(1500. < s["time_s"] < 3000., s["time_s"])
        moves, _ = parse(r["gcode"])
        xs = [m["x"] for m in moves if m["has_xy"]]
        ys = [m["y"] for m in moves if m["has_xy"]]
        self.assertGreaterEqual(min(xs), 2.)
        self.assertLessEqual(max(xs), 348.)
        self.assertGreaterEqual(min(ys), 2.)
        self.assertLessEqual(max(ys), 348.)

    def test_ticks_are_clear_of_the_letters_and_front_faces(self):
        on = made(path=REAL[0], start=["G28"], end=["M84"])
        off = made(path=REAL[0], ticks=False)
        ox, oy = on["summary"]["origin"]

        def laps(r):
            out = {}
            for m in parse(r["gcode"])[0]:
                if m["e"] > 0 and m["layer"] > 5:
                    out.setdefault(m["layer"], []).append(
                        (round(m["x"] - ox, 3), round(m["y"] - oy, 3)))
            return out
        a, b = laps(on), laps(off)
        count = {1: 0, 2: 0, 3: 0}
        for layer in a:
            extra = [p for p in a[layer] if p not in b[layer]]
            for p in extra:
                # only on the back faces, in the last 20 mm of the legs
                self.assertTrue((p[0] > 100 and 6. < p[1] < 8.)
                                or (p[1] > 100 and 6. < p[0] < 8.), (layer, p))
            gone = [p for p in b[layer] if p not in a[layer]]
            self.assertEqual(gone, [], layer)
            z = (layer - 0.5) * 0.2
            for band in (1, 2, 3):
                z_lo = on["summary"]["band_z"][band][0]
                if z_lo + 5. < z < z_lo + 13.:
                    tips = [p for p in extra
                            if abs(p[1] - (6.5 - 0.225 * math.sqrt(2))) < 0.002]
                    self.assertEqual(len(tips), band, layer)
                    count[band] += 1
            if z < 9.:
                self.assertEqual(extra, [], layer)
        self.assertTrue(all(v > 30 for v in count.values()), count)

    def test_wall_follows_the_keyhole_pockets_like_a_slicer(self):
        r = made(path=REAL[0], ticks=False)
        ox, oy = r["summary"]["origin"]
        lap = [(m["x"] - ox, m["y"] - oy) for m in parse(r["gcode"])[0]
               if m["layer"] == 100 and m["e"] > 0]
        # the pocket on the X leg's outer face reaches 5 mm into the leg
        self.assertTrue(any(28 < x < 38 and 4.5 < y < 5.0 for x, y in lap))
        self.assertTrue(any(4.5 < x < 5.0 and 82 < y < 92 for x, y in lap))

    def test_scaled_for_a_small_bed(self):
        r = made(path=REAL[0], size=120)
        s = r["summary"]
        self.assertAlmostEqual(s["scale"], 0.885)
        self.assertEqual(len(s["ticks"]), 12)
        self.assertEqual(len(s["warnings"]), 1)
        for m in parse(r["gcode"])[0]:
            if m["has_xy"]:
                self.assertTrue(2. <= m["x"] <= 118. and 2. <= m["y"] <= 118.)

    def test_smallest_size_still_works(self):
        r = made(path=REAL[0], size=86.5)
        self.assertAlmostEqual(r["summary"]["scale"], 0.605, delta=0.006)
        self.assertEqual(len(r["summary"]["ticks"]), 12)

    def test_wide_lines_on_small_beds_are_refused_not_printed_in_part(self):
        cases = ((120, dict(nozzle=1.2, layer_height=0.3), "bed of at least"),
                 (122, dict(nozzle=1.2, layer_height=0.3), "bed of at least"),
                 (100, dict(nozzle=1.0, layer_height=0.3), "bed of at least"),
                 (86.3, dict(nozzle=0.8), "bed of at least"),
                 (120, dict(nozzle=0.8, line_width=1.4), "bed of at least"),
                 (87, dict(nozzle=0.6, line_width=1.05), "bed of at least"),
                 (350, dict(nozzle=1.2, line_width=2.1, layer_height=0.6), "Even at full size"))
        for size, kw, word in cases:
            with self.assertRaises(TowerError) as c:
                build(REAL[0], opts(size=size, **kw))
            msg = str(c.exception)
            self.assertIn("too wide", msg, (size, kw))
            self.assertIn("at most", msg)
            self.assertIn(word, msg, (size, kw))
        # the first case: what the message says would work does work
        with self.assertRaises(TowerError) as c:
            build(REAL[0], opts(size=120, nozzle=1.2, layer_height=0.3))
        msg = str(c.exception)
        self.assertIn("at most 1.30 mm wide", msg)
        self.assertIn("bed of at least 125 mm", msg)
        build(REAL[0], opts(size=120, nozzle=1.2, layer_height=0.3, line_width=1.3, speed=20))
        build(REAL[0], opts(size=125, nozzle=1.2, layer_height=0.3, speed=20))

    def test_every_lap_of_an_accepted_print_is_a_whole_lap(self):
        tris = plan.check_model(read_stl(REAL[0]))
        for size, kw in ((350, {}), (120, {}), (86.5, {}),
                         (350, dict(nozzle=1.2, layer_height=0.6, speed=20)),
                         (125, dict(nozzle=1.2, layer_height=0.3, speed=20)),
                         (120, dict(nozzle=0.8, layer_height=0.3, speed=20))):
            r = made(path=REAL[0], size=size, ticks=False, **kw)
            s = r["summary"]
            h, w = s["layer_height"], s["line_width"]
            laps = {}
            for m in parse(r["gcode"])[0]:
                if m["e"] > 0 and m["has_xy"] and m["layer"] > s["base_layers"]:
                    laps.setdefault(m["layer"], []).append(m)
            self.assertEqual(len(laps), s["layers"] - max(1, s["base_layers"]))
            for layer in sorted(laps)[::7]:
                lap = laps[layer]
                got = sum(math.hypot(m["x"] - m["x0"], m["y"] - m["y0"]) for m in lap)
                loop, _ = slicing.outline(tris, min((layer - 0.5) * h, 59.999))
                # the wall's middle runs half a line inside: a little shorter
                # than the outline, never by a whole stretch of a leg
                full = geom.length(loop * s["scale"])
                self.assertGreater(got, full - 60 * w, (size, kw, layer))
                self.assertLess(got, full + 1., (size, kw, layer))
                pts = np.array([(m["x"] - s["origin"][0], m["y"] - s["origin"][1]) for m in lap])
                wall = np.concatenate([pts, pts[:1]])
                away = geom.dist_to_outline(loop * s["scale"], wall)
                self.assertLess(float(away.max()), w + 1., (size, kw, layer))

    def test_wide_nozzle_gets_the_narrow_place_warning(self):
        r = made(path=REAL[0], nozzle=0.8, layer_height=0.3)
        self.assertTrue(any("narrowest place" in w for w in r["summary"]["warnings"]))
        self.assertFalse(any("narrowest place" in w
                             for w in made(path=REAL[0], start=["G28"], end=["M84"])["summary"]["warnings"]))

    def test_binary_copy_of_the_tower(self):
        path = write_binary(os.path.join(TMP, "tower_bin.stl"), read_stl(REAL[0]))
        b = build(path, opts(ticks=False))["summary"]
        a = made(path=REAL[0], ticks=False)["summary"]
        # binary STL holds single-precision numbers: the same print to within
        # a hair, not to the last digit
        self.assertEqual((b["layers"], b["scale"], b["band_z"]),
                         (a["layers"], a["scale"], a["band_z"]))
        self.assertAlmostEqual(b["filament_mm"], a["filament_mm"], delta=0.5)
        self.assertAlmostEqual(b["min_xy"][0], a["min_xy"][0], places=2)

    def test_speed(self):
        t0 = time.time()
        build(REAL[0], opts(speed=99))
        self.assertLess(time.time() - t0, 20.)


if __name__ == "__main__":
    unittest.main()
