"""0.42.2, less memory with the same results: recordings packed as they
arrive, freed memory handed back, tests refused when too little is free, and
a service that does without NumPy until something needs it."""
import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path[:0] = [REPO, HERE]
from motioncal import memory, rundata, runs, sensors, webapi  # noqa: E402
import test_lost_samples_gaps2 as gaps2                       # noqa: E402

ext = gaps2.ext
FIRMWARE = ("/home/claude/ref/klipper", "/tmp/kalico_src/be",
            "/tmp/kalico_src/main")
RATE = 3200.


def firmware_helpers():
    """AccelQueryHelper of every firmware tree there is."""
    out = []
    for i, root in enumerate(FIRMWARE):
        path = os.path.join(root, "klippy", "extras", "adxl345.py")
        if not os.path.exists(path):
            continue
        name = "mc_fw%d" % i
        pkg = types.ModuleType(name)
        pkg.__path__ = [os.path.dirname(path)]
        pkg.bus = sys.modules[name + ".bus"] = types.ModuleType("bus")
        pkg.bulk_sensor = sys.modules[name + ".bulk_sensor"] = \
            types.ModuleType("bulk_sensor")
        sys.modules[name] = pkg
        spec = importlib.util.spec_from_file_location(name + ".adxl345", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        out.append((root, mod.AccelQueryHelper))
    return out


class LikeKlipper(object):
    """Stands in for AccelQueryHelper where no firmware tree is at hand."""

    def __init__(self, printer):
        self.is_finished = False
        self.request_start_time = self.request_end_time = 0.
        self.msgs = []

    def handle_batch(self, msg):
        if self.is_finished or len(self.msgs) >= 10000:
            return False
        self.msgs.append(msg)
        return True

    def get_samples(self):
        return [s for m in self.msgs for s in m["data"]
                if self.request_start_time <= s[0] <= self.request_end_time]


class Chip(object):
    def __init__(self, helper):
        self.printer = types.SimpleNamespace(lookup_object=lambda n: (
            types.SimpleNamespace(get_last_move_time=lambda: 0.)))
        self.helper = helper

    def start_internal_client(self):
        return self.helper(self.printer)


def batches(n=20000, size=320, start=100.):
    rng = np.random.default_rng(1)
    v = np.round(rng.normal(0., 3000., (n, 3)), 6)
    rows = [(round(start + i / RATE, 6),) + tuple(float(x) for x in v[i])
            for i in range(n)]
    return [{"data": rows[i:i + size], "errors": i // 6400,
             "overflows": i // 3200} for i in range(0, n, size)]


def filled(helper, packed, msgs):
    chip = Chip(helper)
    c = sensors.start_client(chip) if packed else chip.start_internal_client()
    for m in msgs:
        assert c.handle_batch(m)
    # cut inside a batch at both ends
    c.request_start_time, c.request_end_time = 100.0503, 105.9001
    c.is_finished = True
    return c


class Packed(unittest.TestCase):
    def tearDown(self):
        sensors.end_clients()

    def helpers(self):
        return firmware_helpers() + [("stand-in", LikeKlipper)]

    def test_the_same_samples_in_every_firmware(self):
        msgs = batches()
        for root, helper in self.helpers():
            with self.subTest(root):
                old = filled(helper, False, msgs)
                new = filled(helper, True, msgs)
                self.assertIsInstance(new.msgs, sensors.PackedBatches)
                self.assertEqual(new.msgs[3]["data"].shape, (320, 4))
                a, b = sensors.read_samples(old), sensors.read_samples(new)
                self.assertEqual((a.dtype, a.shape), (b.dtype, b.shape))
                self.assertTrue(np.array_equal(a, b))
                self.assertGreater(len(a), 18000)
                # and what the firmware's own code makes of them
                self.assertEqual([tuple(s) for s in old.get_samples()],
                                 [tuple(s) for s in new.get_samples()])
                if hasattr(old, "has_valid_samples"):
                    self.assertTrue(new.has_valid_samples())

    def test_a_list_of_batches_is_packed_too(self):
        """The Beacon's client adds a list of batches (0.42.3)."""
        def handle(self, msgs):         # as its _handle_data does
            self.msgs.extend(msgs)

        def batch(k):
            return {"data": [(k + i / 320., 1., 2., 3. + i)
                             for i in range(320)], "errors": k, "overflows": 0}
        want = [batch(k) for k in range(40)]
        for how in (handle, lambda s, m: s.msgs.__iadd__(m),
                    lambda s, m: [s.msgs.insert(len(s.msgs), x) for x in m]):
            chip = Chip(LikeKlipper)
            c = sensors.start_client(chip)
            c.request_start_time, c.request_end_time = 0., 1e9
            shared = [batch(k) for k in range(40)]
            for k in range(0, 40, 4):
                how(c, shared[k:k + 4])
            self.assertIsInstance(c.msgs, sensors.PackedBatches)
            self.assertEqual(len(c.msgs), 40)
            for m in c.msgs:
                self.assertIsInstance(m["data"], np.ndarray)
            self.assertEqual(shared, want)      # other clients' messages
            self.assertEqual(sensors.read_samples(c).tolist(),
                             [list(s) for m in want for s in m["data"]])
            self.assertEqual([m["errors"] for m in c.msgs], list(range(40)))
        sensors.end_clients()

    def test_writing_a_file_still_works(self):
        for root, helper in firmware_helpers():
            with self.subTest(root), tempfile.TemporaryDirectory() as d:
                got = []
                for packed in (False, True):
                    c = filled(helper, packed, batches(2000))
                    p = os.path.join(d, "%s.csv" % packed)
                    c.write_to_file(p)
                    import multiprocessing
                    for proc in multiprocessing.active_children():
                        proc.join(20.)
                    got.append(open(p).read())
                self.assertGreater(len(got[0]), 10000)
                self.assertEqual(got[0], got[1])

    def test_a_shared_message_is_not_changed(self):
        msg = batches(320)[0]
        rows, keys = msg["data"], dict(msg)
        c = sensors.start_client(Chip(LikeKlipper))
        c.handle_batch(msg)
        self.assertIs(msg["data"], rows)
        self.assertEqual(msg, keys)
        self.assertIsNot(c.msgs[0], msg)
        self.assertEqual({k: v for k, v in c.msgs[0].items() if k != "data"},
                         {"errors": 0, "overflows": 0})

    def test_the_firmwares_length_limit_still_counts(self):
        for root, helper in self.helpers():
            c = sensors.start_client(Chip(helper))
            n = 0
            while c.handle_batch({"data": [(1., 2., 3., 4.)]}):
                n += 1
            self.assertEqual(n, 10000, root)

    def test_counters_before_and_after_reading(self):
        for root, helper in self.helpers():
            old = filled(helper, False, batches())
            new = filled(helper, True, batches())
            for args in ((), (101., 104.), (103., 105.9)):
                want = sensors.counted(old, *args)
                self.assertEqual(sensors.counted(new, *args), want, root)
            held = sum(m["data"].nbytes for m in new.msgs)
            out = sensors.take_samples(new)
            self.assertTrue(np.array_equal(out, sensors.read_samples(old)))
            self.assertLess(sum(m["data"].nbytes for m in new.msgs),
                            held / 50.)
            for args in ((), (101., 104.), (103., 105.9)):
                self.assertEqual(sensors.counted(new, *args),
                                 sensors.counted(old, *args), root)
            self.assertEqual(sensors.counters(new), sensors.counters(old))

    def test_what_cannot_be_packed_is_kept_as_it_came(self):
        for data in ([], [(1., 2., 3., 4., 5.)], [(1., 2.), (3.,)], None,
                     "text", [("a", "b", "c", "d")]):
            c = sensors.start_client(Chip(LikeKlipper))
            msg = {"data": data}
            c.msgs.append(msg)
            self.assertIs(c.msgs[0], msg)
        for msg in ({"other": 1}, 5, None):
            c = sensors.start_client(Chip(LikeKlipper))
            c.msgs.append(msg)
            self.assertIs(c.msgs[0], msg)
            self.assertEqual(sensors.counted(c), (None, None))

    def test_a_sample_of_five_numbers_reads_as_before(self):
        rows = [(1. + i, 2., 3., 4., 9.) for i in range(10)]
        c = sensors.start_client(Chip(LikeKlipper))
        c.handle_batch({"data": rows})
        c.request_end_time = 5.
        self.assertEqual(sensors.read_samples(c).tolist(),
                         [[t, 2., 3., 4.] for t in (1., 2., 3., 4., 5.)])

    def test_another_kind_of_client_is_left_alone(self):
        class Cconn(object):            # an older Klipper, another plugin
            def __init__(self, printer):
                self.got = [(1., 2., 3., 4.)]

            def get_samples(self):
                return self.got

        class Fixed(object):
            __slots__ = ()
            msgs = []
            get_samples = staticmethod(lambda: [(1., 2., 3., 4.)])

            def __init__(self, printer):
                pass

        class Tuples(Cconn):
            msgs = ()
        for kind in (Cconn, Fixed, Tuples):
            c = sensors.start_client(Chip(kind))
            self.assertNotIsInstance(getattr(c, "msgs", None),
                                     sensors.PackedBatches)
            self.assertEqual(sensors.take_samples(c).tolist(),
                             [[1., 2., 3., 4.]])
        sensors.end_clients()

    def test_batches_that_came_while_starting_are_kept(self):
        first = {"data": [(1., 2., 3., 4.)]}

        class Early(LikeKlipper):
            def __init__(self, printer):
                LikeKlipper.__init__(self, printer)
                self.msgs.append(first)
        c = sensors.start_client(Chip(Early))
        self.assertEqual(c.msgs[0]["data"].tolist(), [[1., 2., 3., 4.]])

    def test_a_stopped_test_leaves_no_sensor_recording(self):
        c = sensors.start_client(Chip(LikeKlipper))
        self.assertTrue(c.handle_batch(batches(320)[0]))
        sensors.end_clients()
        self.assertFalse(c.handle_batch(batches(320)[0]))
        self.assertEqual(len(c.msgs), 0)

    def test_every_recording_is_started_the_packed_way(self):
        for d, _dirs, files in os.walk(REPO):
            if os.path.basename(d) not in ("klippy_extras", "motioncal",
                                           "phase"):
                continue
            for f in files:
                if f.endswith(".py") and f not in ("sensors.py", "stream.py"):
                    self.assertNotIn(".start_internal_client()",
                                     open(os.path.join(d, f)).read(), f)


class GiveBack(unittest.TestCase):
    def test_never_raises(self):
        import ctypes
        memory.give_back()
        real = ctypes.CDLL
        try:
            ctypes.CDLL = lambda *a: types.SimpleNamespace()    # musl
            memory.give_back()

            def gone(*a):
                raise OSError("no")
            ctypes.CDLL = gone
            memory.give_back()
        finally:
            ctypes.CDLL = real


class FreeMemory(unittest.TestCase):
    def meminfo(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix="meminfo", delete=False)
        self.addCleanup(os.remove, f.name)
        with f:
            f.write(text)
        return f.name

    def test_reading_meminfo(self):
        p = self.meminfo("MemTotal: 926000 kB\nMemFree: 1 kB\n"
                         "MemAvailable:     358400 kB\n")
        self.assertEqual(memory.available_mb(p, "/no/such/file"), 350.)
        for text in ("MemTotal: 926000 kB\n", "", "MemAvailable:\n",
                     "MemAvailable: x kB\n"):
            self.assertIsNone(memory.available_mb(self.meminfo(text)))
        self.assertIsNone(memory.available_mb("/no/such/file"))

    def test_what_the_tests_need(self):
        two, one = (memory.need_mb("shaper_x", n) for n in (2, 1))
        self.assertTrue(175 <= two <= 190, two)
        self.assertTrue(145 <= one <= 155, one)
        self.assertEqual(memory.need_mb("belts", 2), two)
        for t in ("accel", "axes", "ringing", "tune", "extruder", "exttune",
                  "motors", "vibrations", "phase"):
            self.assertLess(memory.need_mb(t, 2), 110., t)
        for t in ("drivers", "limits", "stealth", "homing"):
            self.assertEqual(memory.need_mb(t, 2), 0.)
        # a slower sweep records for longer, up to where the client stops
        self.assertGreater(memory.need_mb("shaper_y", 2, 260.), two + 50.)
        self.assertEqual(memory.need_mb("shaper_y", 2, 1300.),
                         memory.need_mb("shaper_y", 2, 1000.))
        # a healthy 1 GB board is neither refused nor warned
        self.assertEqual(memory.verdict(350., two, 2), ("ok", None))

    def test_the_sentences(self):
        self.assertEqual(memory.verdict(None, 180.), ("ok", None))
        self.assertEqual(memory.verdict(5., 0.), ("ok", None))
        state, text = memory.verdict(120.4, 180., 2)
        self.assertEqual(state, "short")
        for part in ("120 MB is free", "needs about 180 MB", "webcam",
                     "CHIP=", "restart the Pi"):
            self.assertIn(part, text)
        self.assertNotIn("CHIP=", memory.verdict(100., 150., 1)[1])
        state, text = memory.verdict(200., 180., 2)
        self.assertEqual(state, "warn")
        self.assertIn("goes on", text)

    def check(self, free, tests, chips=2, inline=False, **params):
        """-> (error or None, what was said, worker calls) of the gate."""
        ml, _, sensors_ = gaps2.printer([("a", {}), ("b", {})][:chips])
        ml._inline, back = inline, []
        ml.fmax, ml.hz_per_sec = 135., 1.
        ml._chips = lambda g, axis=None: sensors_
        ml.offload = lambda f, *a: back.append(f)
        g = gaps2.Gcmd(**params)
        real = memory.available_mb
        memory.available_mb = lambda path=None: free
        try:
            ml._check_memory(g, tests)
            err = None
        except ext.MotionCalError as e:
            err = str(e)
        finally:
            memory.available_mb = real
        return err, " ".join(g.said), back

    def test_the_gate(self):
        shaper = ["drivers", "shaper_x", "shaper_y"]
        err, said, back = self.check(150., shaper)
        self.assertIn("not enough free memory: 150 MB is free", err)
        self.assertEqual((said, back), ("", [memory.give_back]))
        err, said, _ = self.check(210., shaper)
        self.assertIsNone(err)
        self.assertIn("warning: free memory is getting short", said)
        self.assertEqual(self.check(350., shaper), (None, "", []))
        self.assertIsNone(self.check(170., shaper, chips=1)[0])
        self.assertIsNone(self.check(120., ["drivers", "accel"])[0])
        self.assertIsNone(self.check(10., ["drivers"])[0])
        self.assertIsNone(self.check(None, shaper)[0])
        self.assertIsNotNone(self.check(250., shaper, HZ_PER_SEC=.4)[0])
        # Klipper's batch mode is never refused
        self.assertEqual(self.check(10., shaper, inline=True), (None, "", []))

    def test_a_refused_test_leaves_no_run(self):
        ml, th, _ = gaps2.printer([("a", {})])
        ml._new_run = lambda *a: self.fail("a run was started")

        def refuse(gcmd, tests):
            raise gcmd.error("short")
        ml._check_memory = refuse
        self.assertRaises(ext.MotionCalError, ml._execute_run, gaps2.Gcmd(),
                          ["shaper_x"])
        self.assertEqual(th.moves, [])

    def test_a_failing_check_stops_nothing(self):
        ml, _, _ = gaps2.printer([("a", {})])
        ml._inline = False
        real = memory.verdict
        memory.verdict = None
        logging.disable(logging.CRITICAL)
        try:
            ml.offload = lambda f, *a: None
            ml._check_memory(gaps2.Gcmd(), ["shaper_x"])
        finally:
            memory.verdict = real
            logging.disable(logging.NOTSET)


class Vibrations(unittest.TestCase):
    """Recorded without a pause between the directions, written at the end."""

    def run_test(self, fail_at=None):
        ml, th, chips = gaps2.printer([("adxl345", {}), ("my beacon", {})])
        ml._chips = lambda g, axis=None: chips
        ml.info["kinematics"] = "corexy"
        ml.web.progress = lambda *a: None
        th.dwell = lambda s: setattr(th, "t", th.t + s)
        calls, d = [], tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d)
        os.makedirs(os.path.join(d, runs.RAW))

        def move(pos, speed):
            calls.append(sorted(os.listdir(os.path.join(d, runs.RAW))))
            th.t += .3

        def stop():
            if fail_at is not None and len(calls) >= fail_at:
                raise webapi.Stopped("now")
        ml._move, ml._stop_point = move, stop
        err = None
        try:
            ml._test_vibrations(gaps2.Gcmd(VIB_MAX_SPEED=60.), d,
                                [150., 150., 20.])
        except webapi.Stopped as e:
            err = e
        return err, os.path.join(d, runs.RAW), calls

    def test_names_and_contents(self):
        err, raw, calls = self.run_test()
        self.assertIsNone(err)
        names = ["vib_00_adxl345.npz", "vib_01_my_beacon.npz",
                 "vib_02_adxl345.npz", "vib_03_my_beacon.npz"]
        self.assertEqual(sorted(os.listdir(raw)), names)
        # nothing is written while the toolhead still has directions to go
        self.assertFalse(any(calls))
        data, info = runs.load_npz(os.path.join(raw, names[3]))
        self.assertEqual(sorted(data), ["t", "xyz"])
        self.assertEqual((data["t"].dtype, data["xyz"].dtype),
                         (np.float64, np.float32))
        self.assertGreater(len(data["t"]), 1000)
        self.assertEqual(list(info), ["chip", "angle", "arm", "segs",
                                      "kinematics", "accel"])
        self.assertEqual((info["chip"], info["angle"]), ("my beacon", 135.))

    def test_a_stopped_test_leaves_none(self):
        _, _, calls = self.run_test()
        err, raw, calls = self.run_test(fail_at=len(calls) * 3 // 4)
        self.assertIsNotNone(err)
        self.assertEqual(os.listdir(raw), [])


class LightService(unittest.TestCase):
    def test_the_copies_in_rundata_are_the_same(self):
        self.assertEqual(rundata.RUN_ID.pattern, runs.RUN_ID.pattern)
        for t in ("20261219-181704", "20261219-181704-2", "..", "", None, 5):
            self.assertEqual(rundata.is_run_id(t), runs.is_run_id(t))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.json")
            json.dump({"a": [1, 2.5, None]}, open(p, "w"))
            self.assertEqual(rundata.read_json(p), runs.read_json(p))

    def test_numpy_values_are_still_made_plain(self):
        self.assertEqual(rundata.plain({"a": np.float64(1.5), "b": np.int64(2),
                                        "c": np.arange(3), "d": np.nan}),
                         {"a": 1.5, "b": 2, "c": [0, 1, 2], "d": None})

    def test_runs_are_served_without_numpy(self):
        with tempfile.TemporaryDirectory() as d:
            rid = "20261220-101500"
            r = os.path.join(d, "runs", rid)
            os.makedirs(r)
            json.dump({"run_id": rid, "created": 1., "tests": ["belts"]},
                      open(os.path.join(r, "meta.json"), "w"))
            json.dump({"summary": ["x"]},
                      open(os.path.join(r, "results.json"), "w"))
            code = """
import sys, threading
sys.path.insert(0, %r)
from motioncal import service
s = service.Service(%r)
ask = lambda p, q={}: s.handle("GET", p, q, {})
assert len(ask("/api/runs")["runs"]) == 1
assert ask("/api/run", {"run": [%r]})["results"]["summary"] == ["x"]
ask("/api/trends"); ask("/api/health"); ask("/api/live"); ask("/api/progress")
assert "numpy" not in sys.modules, "NumPy was loaded"
# several threads at once ask for the first spectrum
out = []
def work():
    a = service.np.zeros((4000, 4)); a[:, 0] = service.np.arange(4000) / 3200.
    a[:, 1] = service.np.sin(2 * 3.14159265 * 60. * a[:, 0])
    f, P = service.spectrum(a)
    out.append(float(f[P.argmax()]))
ts = [threading.Thread(target=work) for _ in range(6)]
[t.start() for t in ts]; [t.join() for t in ts]
assert len(out) == 6 and len(set(out)) == 1 and abs(out[0] - 60.) < 4., out
""" % (REPO, d, rid)
            p = subprocess.run([sys.executable, "-c", code],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(p.returncode, 0, p.stdout.decode())


if __name__ == "__main__":
    unittest.main()
