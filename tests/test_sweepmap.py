"""Sweep map (0.41.0): frequency over time of a recorded sweep, stored small
in the result. A picture only; these tests check that the picture is true
to the recording: the sweep line where the sweep was, a steady tone as a
level band, lost samples as empty columns at the right time, a pause as a
flat stretch. Signals are made here (known answers), numpy only."""
import json
import os
import tempfile
import unittest

import numpy as np

from motioncal import runs
from motioncal.analysis import sweepmap

RATE = 3200.


def sweep(seconds=130., f0=5., hz_per_sec=1., tone=None, pause=None, noise=30.,
          seed=1, rate=RATE):
    """t, xyz of a sweep along X+Y. tone: (Hz, amplitude) present all the
    time; pause: (start s, length s) during which the frequency holds."""
    rng = np.random.default_rng(seed)
    t = np.arange(0, seconds, 1 / rate)
    f = f0 + hz_per_sec * t
    if pause:
        s, n = pause
        f = f0 + hz_per_sec * np.where(t < s, t, np.where(t < s + n, s, t - n))
    phase = 2 * np.pi * np.cumsum(f) / rate
    y = 60. * f * np.sin(phase)
    xyz = np.column_stack([y / np.sqrt(2), y / np.sqrt(2), np.full_like(y, 9810.)])
    if tone:
        xyz[:, 2] += tone[1] * np.sin(2 * np.pi * tone[0] * t)
    xyz += rng.normal(0, noise, xyz.shape)
    return 1000. + t, xyz, f


def ridge(m):
    """The row of the strongest cell in every column that has data."""
    c = sweepmap.cells(m)
    return [int(np.argmax(c[:, k])) if c[:, k].any() else None
            for k in range(m["cols"])]


class Map(unittest.TestCase):
    def test_size_and_shape_of_a_usual_sweep(self):
        t, xyz, _ = sweep()
        m = sweepmap.compute(t, xyz, fmax=135.)
        self.assertEqual((m["cols"], m["rows"]), (120, 81))
        self.assertAlmostEqual(m["top_hz"], 202.5)
        self.assertAlmostEqual(m["col_seconds"], 130. / 120, delta=0.01)
        self.assertEqual(m["empty_cols"], 0)
        # 9.7 kB of cells, 13 kB as stored: "a few kB to a few tens of kB"
        self.assertEqual(len(m["data"]), 12960)
        self.assertLess(len(json.dumps(runs.clean(m))), 13500)
        c = sweepmap.cells(m)
        self.assertEqual(c.shape, (81, 120))
        self.assertEqual(int(c.max()), 255)
        self.assertGreaterEqual(int(c.min()), 1)        # 0 is kept for "no data"

    def test_the_rising_line_is_where_the_sweep_was(self):
        t, xyz, f = sweep()
        m = sweepmap.compute(t, xyz, fmax=135.)
        off = 0
        for k, row in enumerate(ridge(m)):
            at = (k + 0.5) * m["col_seconds"]
            want = (5. + at) / m["row_hz"]
            if abs(row + 0.5 - want) > 1.0:
                off += 1
        self.assertLessEqual(off, 2)

    def test_a_steady_tone_is_a_level_band(self):
        t, xyz, _ = sweep(tone=(170., 4000.))
        c = sweepmap.cells(sweepmap.compute(t, xyz, fmax=135.))
        row = int(170. // 2.5)
        band = c[row]
        self.assertGreater(int(band.min()), int(np.median(c)) + 30)
        self.assertLess(int(band.max()) - int(band.min()), 12)

    def test_lost_samples_are_empty_columns_at_the_right_time(self):
        t, xyz, _ = sweep()
        lost = (t >= 1040.) & (t < 1043.5)          # 3.5 s of samples gone
        t, xyz = t[~lost], xyz[~lost]
        m = sweepmap.compute(t, xyz, fmax=135.)
        c = sweepmap.cells(m)
        empty = [k for k in range(m["cols"]) if not c[:, k].any()]
        self.assertEqual(m["empty_cols"], len(empty))
        self.assertTrue(2 <= len(empty) <= 5, empty)
        for k in empty:
            self.assertTrue(39. <= (k + 0.5) * m["col_seconds"] <= 44.5, k)
        # the line after the gap is still at its true time: the clock decides
        k = 100
        want = (5. + (k + 0.5) * m["col_seconds"]) / m["row_hz"]
        self.assertAlmostEqual(ridge(m)[k] + 0.5, want, delta=1.0)

    def test_a_pause_is_a_flat_stretch_and_the_line_runs_late_after_it(self):
        t, xyz, _ = sweep(seconds=140., pause=(60., 10.))
        m = sweepmap.compute(t, xyz, fmax=135.)
        r = ridge(m)
        cs = m["col_seconds"]
        held = [r[k] for k in range(m["cols"]) if 61. < (k + 0.5) * cs < 69.]
        self.assertGreaterEqual(len(held), 5)
        self.assertLessEqual(max(held) - min(held), 1)          # flat
        k = int(100. / cs)
        late = (5. + (k + 0.5) * cs - 10.) / m["row_hz"]        # 10 s behind
        self.assertAlmostEqual(r[k] + 0.5, late, delta=1.0)

    def test_recordings_that_cannot_be_drawn(self):
        t, xyz, _ = sweep(seconds=1.5)
        self.assertIsNone(sweepmap.compute(t, xyz))
        self.assertIsNone(sweepmap.compute([], np.zeros((0, 3))))
        t, xyz, _ = sweep(seconds=20.)
        self.assertIsNone(sweepmap.compute(t, np.zeros_like(xyz)))
        self.assertIsNone(sweepmap.compute(t, xyz[:100]))

    def test_samples_that_are_not_numbers_empty_their_columns_only(self):
        # review of 0.41.0: one such sample inside a column's window blanked
        # the whole map (every cell 0) while `empty_cols` still said 0
        t, xyz, _ = sweep()
        xyz[160000:163840] = np.nan             # 1.2 s, from 50 s on
        with np.errstate(all="ignore"):
            m = sweepmap.compute(t, xyz, fmax=135.)
        c = sweepmap.cells(m)
        empty = [k for k in range(m["cols"]) if not c[:, k].any()]
        self.assertEqual(m["empty_cols"], len(empty))
        self.assertTrue(1 <= len(empty) <= 2, empty)
        for k in empty:
            self.assertTrue(49. <= (k + 0.5) * m["col_seconds"] <= 52.2, k)
        self.assertEqual(int(c.max()), 255)
        k = 100                                 # the rest is drawn as ever
        want = (5. + (k + 0.5) * m["col_seconds"]) / m["row_hz"]
        self.assertAlmostEqual(ridge(m)[k] + 0.5, want, delta=1.0)

    def test_a_slower_sensor_and_a_higher_sweep(self):
        t, xyz, _ = sweep(seconds=40., rate=400.)
        m = sweepmap.compute(t, xyz, fmax=135.)
        self.assertTrue(195. <= m["top_hz"] <= 200.)    # half the sample rate
        self.assertEqual(m["cols"], 40)
        t, xyz, _ = sweep(seconds=40.)
        self.assertAlmostEqual(sweepmap.compute(t, xyz, fmax=200.)["top_hz"], 300.)
        self.assertEqual(sweepmap.key("a", "beacon", 2), "a|beacon|2")
        self.assertEqual(sweepmap.key("x", "adxl345", None), "x|adxl345|1")


def write_run(d, files):
    os.makedirs(os.path.join(d, runs.RAW))
    for name, axis, chip, rep in files:
        t, xyz, _ = sweep(seconds=36., hz_per_sec=4., seed=rep)
        runs.save_npz(os.path.join(d, runs.RAW, name),
                      {"t": t, "xyz": xyz.astype(np.float32)},
                      {"chip": chip, "axis": axis, "repeat": rep, "fmin": 5.,
                       "fmax": 135., "accel_per_hz": 60., "hz_per_sec": 4.,
                       "plan": {"window": [1002., 1034.5]}})
    runs.write_json(os.path.join(d, "meta.json"),
                    {"run_id": os.path.basename(d), "tests": ["belts"],
                     "done": ["belts"], "warnings": [], "errors": []})


class RunFolder(unittest.TestCase):
    def test_every_sweep_recording_gets_a_map_in_the_result(self):
        d = os.path.join(tempfile.mkdtemp(), "20270107-080000")
        write_run(d, [("shaper_a_chip.npz", "a", "chip", 1),
                      ("shaper_b_chip.npz", "b", "chip", 1),
                      ("shaper_a_chip_r2.npz", "a", "chip", 2),
                      ("shaper_b_chip_r2.npz", "b", "chip", 2),
                      ("shaper_x_chip.npz", "x", "chip", 1)])
        res = runs.analyze_run(d)
        self.assertFalse([e for e in res["errors"] if "sweep" in e])
        maps = res["sweep_maps"]
        self.assertEqual(sorted(maps), ["a|chip|1", "a|chip|2", "b|chip|1",
                                        "b|chip|2", "x|chip|1"])
        m = maps["a|chip|2"]
        self.assertEqual((m["chip"], m["axis"], m["repeat"]), ("chip", "a", 2))
        self.assertEqual((m["fmin"], m["fmax"], m["hz_per_sec"]), (5., 135., 4.))
        # only the part of the recording that the analysis used
        self.assertAlmostEqual(m["seconds"], 32.5, delta=0.01)
        stored = json.load(open(os.path.join(d, "results.json")))
        self.assertEqual(stored["sweep_maps"]["a|chip|2"]["data"], m["data"])
        self.assertEqual(sweepmap.cells(stored["sweep_maps"]["x|chip|1"]).shape,
                         (m["rows"], m["cols"]))
        # a run without sweeps: an empty set, not an error
        e = os.path.join(tempfile.mkdtemp(), "20270107-080100")
        os.makedirs(os.path.join(e, runs.RAW))
        runs.write_json(os.path.join(e, "meta.json"), {"run_id": "x", "tests": []})
        self.assertEqual(runs.analyze_sweep_maps(e, {}), {})


class WhileThePrinterMoves(unittest.TestCase):
    """Review of 0.41.0 (S1): where the page cannot fetch a run's files
    itself, Klipper hands the run out, and not when it is over 300 kB while
    the toolhead moves. With eight sweep maps an 8-sweep belt run crossed
    that line. The maps are pictures: they are left out of what is counted
    and of what is sent, and the limit stays where it was."""

    def setUp(self):
        import types
        from motioncal import webapi
        self.root = tempfile.mkdtemp()
        self.rid = "20270107-090000"
        d = os.path.join(self.root, "runs", self.rid)
        os.makedirs(d)
        os.makedirs(os.path.join(self.root, "reports"))
        t, xyz, _ = sweep()
        m = runs.clean(sweepmap.compute(t, xyz, fmax=135.))
        self.maps = {sweepmap.key(a, "chip", r): m for a in "ab"
                     for r in (1, 2, 3, 4)}                 # eight sweeps
        self.rest = [round(0.001 * i, 6) for i in range(19000)]   # 190 kB
        runs.write_json(os.path.join(d, "meta.json"),
                        {"run_id": self.rid, "tests": ["belts"],
                         "done": ["belts"], "errors": [], "warnings": []})
        self.write(self.rest, self.maps)
        self.state = {"state": "Printing"}
        idle = types.SimpleNamespace(get_status=lambda t: self.state)
        web = webapi.WebAPI.__new__(webapi.WebAPI)
        web.ml = types.SimpleNamespace(data_dir=self.root)
        web._config_dir = lambda: "/somewhere/else"     # files not fetchable
        web.task = None
        web.printer = types.SimpleNamespace(
            lookup_object=lambda name, d=None: idle,
            get_reactor=lambda: types.SimpleNamespace(monotonic=lambda: 0.))
        self.web = web

    def write(self, rest, maps):
        runs.write_json(os.path.join(self.root, "runs", self.rid,
                                     "results.json"),
                        {"summary": ["Belts (chip): Good"], "errors": [],
                         "belts": {"chip": {"psd_a": rest}},
                         "sweep_maps": maps})

    def ask(self):
        class Request:
            sent = None
            def get_str(self, name, default=None):
                return {"run": rid}.get(name, default)
            def send(self, data):
                self.sent = data
            def error(self, msg):
                return ValueError(msg)
        rid = self.rid
        req = Request()
        self.web._ep_run_data(req)
        return req.sent

    def test_the_maps_are_not_counted_and_not_sent(self):
        web, store = self.web, self.web.store()
        self.assertEqual(web.BIG_WHILE_MOVING, 300000)     # not raised
        whole = store.size(self.rid)
        self.assertGreater(whole, 300000)
        # until the run list has been read once nothing is known about the
        # maps: everything counts, as before
        self.assertEqual(store.size(self.rid, maps=False), whole)
        with self.assertRaises(ValueError) as e:
            self.ask()
        self.assertIn("while the printer is moving", str(e.exception))
        web._list_runs()                # the page always asks for this first
        light = store.size(self.rid, maps=False)
        self.assertLess(light, 300000)
        self.assertAlmostEqual(whole - light, 8 * 13100, delta=1500)
        out = self.ask()
        self.assertIsNone(out["results"]["sweep_maps"])
        self.assertTrue(out["results"]["sweep_maps_left_out"])
        self.assertEqual(len(out["results"]["belts"]["chip"]["psd_a"]), 19000)
        self.assertLess(len(json.dumps(out)), 300000)
        # standing still: everything, maps included
        self.state["state"] = "Ready"
        out = self.ask()
        self.assertEqual(sorted(out["results"]["sweep_maps"]), sorted(self.maps))
        self.assertNotIn("sweep_maps_left_out", out["results"])
        # a MotionCal test running counts as moving
        web.task = "belts"
        self.assertIsNone(self.ask()["results"]["sweep_maps"])

    def test_a_run_that_is_big_without_its_maps_is_still_refused(self):
        self.write(self.rest * 2, self.maps)               # 380 kB + maps
        self.web._list_runs()
        self.assertGreater(self.web.store().size(self.rid, maps=False), 300000)
        with self.assertRaises(ValueError):
            self.ask()
        self.state["state"] = "Ready"
        self.assertEqual(len(self.ask()["results"]["sweep_maps"]), 8)

    def test_a_file_changed_since_the_list_counts_in_full(self):
        self.web._list_runs()
        time_then = os.stat(os.path.join(self.root, "runs", self.rid,
                                         "results.json")).st_mtime_ns
        self.write(self.rest + [1.5], self.maps)            # analysed again
        os.utime(os.path.join(self.root, "runs", self.rid, "results.json"),
                 ns=(time_then + 10 ** 9, time_then + 10 ** 9))
        store = self.web.store()
        self.assertEqual(store.size(self.rid, maps=False), store.size(self.rid))
        with self.assertRaises(ValueError):
            self.ask()

    def test_small_runs_and_runs_without_maps_are_as_before(self):
        from motioncal import rundata
        self.assertEqual(rundata.maps_bytes({"belts": {}}), 0)
        self.assertEqual(rundata.maps_bytes({"sweep_maps": None}), 0)
        self.assertEqual(rundata.maps_bytes(None), 0)
        self.write(self.rest[:100], self.maps)              # small, with maps
        self.web._list_runs()
        out = self.ask()                                    # printing
        self.assertEqual(len(out["results"]["sweep_maps"]), 8)
        self.assertNotIn("sweep_maps_left_out", out["results"])
        out = self.web.store().read(self.rid, maps=False)
        self.assertTrue(out["results"]["sweep_maps_left_out"])
        self.write(self.rest, None)                         # a failed map step
        out = self.web.store().read(self.rid, maps=False)
        self.assertIsNone(out["results"]["sweep_maps"])
        self.assertNotIn("sweep_maps_left_out", out["results"])


if __name__ == "__main__":
    unittest.main()
