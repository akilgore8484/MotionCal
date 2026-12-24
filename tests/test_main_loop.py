"""Klipper's main loop must stay free while MotionCal works (0.22.1).

2026-12-20, SecKit on Kalico, three "Timer too close" shutdowns in half an
hour:
  18:42 and 18:44  the dashboard asked for the run list (and three runs'
                   data) during a belt sweep; shutdown 0.5 s and 1 s later;
  18:5x            12.9 s of table building and saving between the two
                   motors of a phase calibration, then the next pass.
Kalico prepares steps 0.45-0.7 s ahead (BGFLUSH_SG_LOW_TIME/HIGH_TIME in
motion_queuing.py), so the loop cannot be held for half a second during
motion. The run list read every past run's results file on that loop.

These tests run the real handlers on Klipper's own reactor (and Kalico's when
a checkout is there) with a watch that measures how long the loop is held.
The run folders are made heavy enough that reading them the old way takes far
longer than the limit, so the test fails if the work comes back to the loop.
"""
import importlib.util
import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest

import numpy as np

from motioncal import rundata, runs, webapi
from test_autostart import CHECKOUTS, load_reactor

EXT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "klippy_extras", "motioncal.py")
spec = importlib.util.spec_from_file_location("mc_ext_loop", EXT)
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)

LIMIT = 0.15        # s; the longest hold allowed here (0.45 s is fatal)
REACTORS = [(p, load_reactor(p)) for p in CHECKOUTS]
REACTORS = [(p, m) for p, m in REACTORS if m is not None]


class Printer:
    def __init__(self, reactor, batch=False):
        self.reactor = reactor
        self.batch = batch

    def get_reactor(self):
        return self.reactor

    def get_start_args(self):
        return {"debugoutput": "/dev/null"} if self.batch else {}


def host(reactor, data_dir, batch=False):
    """A MotionCal with the real offload/settle, and its web API."""
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml.printer = Printer(reactor, batch)
    ml._inline = None
    ml.loop_watch = None
    ml.data_dir = data_dir
    web = webapi.WebAPI.__new__(webapi.WebAPI)
    web.ml = ml
    web._run_lock = threading.Lock()
    web._config_dir = lambda: data_dir
    return ml, web


class Request:
    def __init__(self, **params):
        self.params = params
        self.sent = None

    def get_str(self, name, default=None):
        return self.params.get(name, default)

    def send(self, data):
        self.sent = data

    def error(self, msg):
        return ValueError(msg)


def heavy_runs(root, count=60, floats=120000):
    """Run folders whose results files are slow to read (about 2 MB each)."""
    os.makedirs(os.path.join(root, "runs"))
    os.makedirs(os.path.join(root, "reports"))
    blob = [round(0.001 * i, 6) for i in range(floats)]
    for k in range(count):
        rid = "20261220-%02d%02d00" % (10 + k // 60, k % 60)
        d = os.path.join(root, "runs", rid)
        os.makedirs(d)
        json.dump({"run_id": rid, "created": 1.0 * k, "tests": ["belts"],
                   "done": ["belts"], "errors": [], "warnings": [],
                   "discovery": {"pad": blob[:3000]}},
                  open(os.path.join(d, "meta.json"), "w"))
        json.dump({"summary": ["Belts (x): Good, health 60 %"],
                   "belts": {"x": {"psd_a": blob, "psd_b": blob}}},
                  open(os.path.join(d, "results.json"), "w"))
    return count


def run_on_loop(reactor, job, block=None):
    """Run job() the way Klipper runs a web request or a command (in its own
    greenlet on the loop) with a LoopWatch going. Returns (watch result,
    job's result, seconds). `block`: seconds one unrelated callback holds
    the loop, to prove the watch sees a hold."""
    watch = ext.LoopWatch(reactor)
    out = {}

    def go(eventtime):
        watch.start()
        reactor.pause(reactor.monotonic() + 0.1)    # the watch settles in
        watch.worst, watch.count, watch.events = 0., 0, []
        t = time.time()
        try:
            out["value"] = job()
        except Exception as e:
            out["error"] = e
        out["took"] = time.time() - t
        reactor.pause(reactor.monotonic() + 0.15)
        watch.stop()
        reactor.end()

    reactor.register_callback(go)
    if block:
        reactor.register_callback(lambda e: time.sleep(block),
                                  reactor.monotonic() + 0.2)
    reactor.run()
    if "error" in out:
        raise out["error"]
    return watch.result(), out.get("value"), out["took"]


class LoopBase:
    path = None
    module = None

    def setUp(self):
        self.reactor = self.module.Reactor()
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        try:
            self.reactor.finalize()
        except Exception:
            pass

    # -- the watch itself -----------------------------------------------------------
    def test_watch_sees_a_held_loop(self):
        res, _, _ = run_on_loop(
            self.reactor,
            lambda: self.reactor.pause(self.reactor.monotonic() + 0.6),
            block=0.35)
        self.assertGreater(res["worst_s"], 0.25)
        self.assertGreaterEqual(res["over_100ms"], 1)
        self.assertEqual(len(res["longest"]), res["over_100ms"])
        # and it says where the main thread was: the sleeping callback here
        self.assertIn("test_main_loop.py", res["longest"][0]["in"])
        self.assertIn("<lambda>", res["longest"][0]["in"])

    def test_watch_is_quiet_on_a_free_loop(self):
        res, _, _ = run_on_loop(
            self.reactor,
            lambda: self.reactor.pause(self.reactor.monotonic() + 0.4))
        self.assertLess(res["worst_s"], 0.05)
        self.assertEqual(res["over_100ms"], 0)

    # -- the dashboard's requests -----------------------------------------------------
    def test_run_list_does_not_hold_the_loop(self):
        n = heavy_runs(self.tmp)
        ml, web = host(self.reactor, self.tmp)
        # the old way, for scale: read on the spot
        t = time.time()
        direct = web._list_runs()
        old = time.time() - t
        self.assertEqual(len(direct["runs"]), n)
        self.assertGreater(old, 2 * LIMIT,
                           "the test data is too light to prove anything")
        web._store = None
        req = Request()
        res, _, took = run_on_loop(self.reactor, lambda: web._ep_runs(req))
        self.assertEqual(len(req.sent["runs"]), n)
        self.assertEqual(req.sent["runs"][0]["summary"],
                         ["Belts (x): Good, health 60 %"])
        self.assertLess(res["worst_s"], LIMIT,
                        "run list held the loop %.2f s (reading takes %.2f s)"
                        % (res["worst_s"], old))

    def test_run_list_reads_a_run_once(self):
        n = heavy_runs(self.tmp, count=12, floats=2000)
        ml, web = host(self.reactor, self.tmp, batch=True)
        calls = []
        real = rundata.read_json        # 0.42.2: its own copy
        rundata.read_json = lambda p: (calls.append(p), real(p))[1]
        try:
            first = web._list_runs()
            self.assertEqual(len(calls), 2 * n)
            del calls[:]
            self.assertEqual(web._list_runs(), first)
            self.assertEqual(calls, [])                 # nothing read again
            # one run gets a report and new results: only that one is read
            rid = first["runs"][3]["id"]
            p = os.path.join(self.tmp, "runs", rid, "results.json")
            json.dump({"summary": ["changed"]}, open(p, "w"))
            open(os.path.join(self.tmp, "reports",
                              "MotionCal-%s.html" % rid), "w").write("x")
            again = web._list_runs()
            self.assertEqual(len(calls), 2)
            self.assertTrue(all(rid in c for c in calls))
            self.assertEqual(again["runs"][3]["summary"], ["changed"])
            self.assertTrue(again["runs"][3]["report"].endswith(
                "MotionCal-%s.html" % rid))
            # a deleted run leaves the list and the cache
            import shutil
            shutil.rmtree(os.path.join(self.tmp, "runs", rid))
            self.assertEqual(len(web._list_runs()["runs"]), n - 1)
            self.assertNotIn(rid, web.store()._cache)
        finally:
            rundata.read_json = real

    def test_run_list_says_where_the_page_fetches_the_files(self):
        heavy_runs(self.tmp, count=2, floats=10)
        ml, web = host(self.reactor, self.tmp, batch=True)
        rid = sorted(os.listdir(os.path.join(self.tmp, "runs")))[0]
        json.dump({"kind": "calibration"},
                  open(os.path.join(self.tmp, "runs", rid, "phase.json"), "w"))
        os.remove(os.path.join(self.tmp, "runs", rid, "results.json"))
        by = {r["id"]: r for r in web._list_runs()["runs"]}
        f = by[rid]["files"]
        self.assertEqual(f["meta"],
                         "/server/files/config/runs/%s/meta.json" % rid)
        self.assertEqual(f["phase"],
                         "/server/files/config/runs/%s/phase.json" % rid)
        self.assertIsNone(f["results"])
        other = [r for r in by.values() if r["id"] != rid][0]["files"]
        self.assertTrue(other["results"].endswith("/results.json"))
        self.assertIsNone(other["phase"])
        # a data folder outside the config folder cannot be fetched
        web._config_dir = lambda: "/somewhere/else"
        web._store = None
        self.assertIsNone(web._list_runs()["runs"][0]["files"]["meta"])

    def test_run_data_is_read_in_the_worker(self):
        heavy_runs(self.tmp, count=2, floats=2000)
        ml, web = host(self.reactor, self.tmp)
        web.task = None
        web.printer = types.SimpleNamespace(lookup_object=lambda *a: None)
        rid = sorted(os.listdir(os.path.join(self.tmp, "runs")))[0]
        where = []
        real = web._read_run
        web._read_run = lambda r: (where.append(
            threading.current_thread().name), real(r))[1]
        req = Request(run=rid)
        res, _, _ = run_on_loop(self.reactor, lambda: web._ep_run_data(req))
        self.assertEqual(where, ["motioncal-work"])
        self.assertEqual(req.sent["id"], rid)
        self.assertNotIn("discovery", req.sent["meta"])
        self.assertEqual(len(req.sent["results"]["belts"]["x"]["psd_a"]), 2000)
        self.assertLess(res["worst_s"], LIMIT)

    def test_big_run_data_is_not_read_while_the_printer_moves(self):
        # One big file cannot be read without holding the loop for as long
        # as it takes to turn it into data (the interpreter does that in one
        # go), so while the toolhead moves it is refused. The page fetches
        # run files itself and only lands here when that is not possible.
        heavy_runs(self.tmp, count=1, floats=60000)      # about 1 MB
        ml, web = host(self.reactor, self.tmp, batch=True)
        rid = os.listdir(os.path.join(self.tmp, "runs"))[0]
        state = {"state": "Printing"}
        idle = types.SimpleNamespace(get_status=lambda t: state)
        web.printer = types.SimpleNamespace(
            lookup_object=lambda name, d=None: idle,
            get_reactor=lambda: self.reactor)
        web.task = None
        with self.assertRaises(ValueError) as e:
            web._ep_run_data(Request(run=rid))
        self.assertIn("while the printer is moving", str(e.exception))
        state["state"] = "Ready"
        req = Request(run=rid)
        web._ep_run_data(req)
        self.assertEqual(req.sent["id"], rid)
        web.task = "belts"                  # a MotionCal test is running
        with self.assertRaises(ValueError):
            web._ep_run_data(Request(run=rid))
        # small runs are always readable
        heavy_runs(os.path.join(self.tmp, "small"), count=1, floats=10)
        ml2, web2 = host(self.reactor, os.path.join(self.tmp, "small"),
                         batch=True)
        web2.task, web2.printer = "belts", web.printer
        req = Request(run=os.listdir(os.path.join(self.tmp, "small", "runs"))[0])
        web2._ep_run_data(req)
        self.assertIsNotNone(req.sent)

    def test_run_data_errors_still_reach_the_page(self):
        heavy_runs(self.tmp, count=1, floats=10)
        ml, web = host(self.reactor, self.tmp)
        web.task = None
        web.printer = types.SimpleNamespace(lookup_object=lambda *a: None)
        with self.assertRaises(ValueError):
            run_on_loop(self.reactor, lambda: web._ep_run_data(
                Request(run="20200101-000000")))
        with self.assertRaises(ValueError):
            web._ep_run_data(Request(run="../../etc"))

    # -- saving recordings ---------------------------------------------------------------
    def test_saving_a_sweep_does_not_hold_the_loop(self):
        ml, web = host(self.reactor, self.tmp)
        rng = np.random.default_rng(1)
        t = np.arange(2400000) / 3200.
        xyz = rng.standard_normal((2400000, 3)).astype(np.float32)
        path = os.path.join(self.tmp, "sweep.npz")
        s = time.time()
        runs.save_npz(path, {"t": t, "xyz": xyz}, {"chip": "x"})
        old = time.time() - s
        self.assertGreater(old, 2 * LIMIT,
                           "the test data is too light to prove anything")
        os.remove(path)
        res, _, _ = run_on_loop(self.reactor, lambda: ml.offload(
            runs.save_npz, path, {"t": t, "xyz": xyz}, {"chip": "x"}))
        data, info = runs.load_npz(path)
        self.assertEqual(len(data["t"]), 2400000)
        self.assertEqual(info["chip"], "x")
        self.assertLess(res["worst_s"], LIMIT,
                        "saving held the loop %.2f s (it takes %.2f s)"
                        % (res["worst_s"], old))

    def test_a_held_loop_goes_into_the_run_record(self):
        ml, web = host(self.reactor, self.tmp)
        ml._motion_pending = lambda eventtime: True
        ml.web = types.SimpleNamespace(stage="belt A")
        said = []
        ml._msg = lambda gcmd, text: said.append(text)
        meta = {"run_id": "20261220-200000", "warnings": []}

        def job():
            ml._watch_start()
            self.reactor.pause(self.reactor.monotonic() + 0.1)
            time.sleep(0.4)                     # work on the loop itself
            self.reactor.pause(self.reactor.monotonic() + 0.1)
            ml._watch_stop(None, meta)
        run_on_loop(self.reactor, job)
        self.assertGreater(meta["main_loop"]["worst_s"], 0.3)
        self.assertEqual(meta["main_loop"]["longest"][0]["during"], "belt A")
        self.assertEqual(len(meta["warnings"]), 1)
        self.assertIn("held up for 0.", meta["warnings"][0])
        self.assertIn("while the toolhead was moving", meta["warnings"][0])
        self.assertTrue(meta["main_loop"]["longest"][0]["moving"])
        self.assertIn("Timer too close", meta["warnings"][0])
        self.assertTrue(said and said[0].startswith("warning: "))
        # a clean run records the figure and says nothing
        meta2 = {"run_id": "20261220-200100", "warnings": []}

        def clean():
            ml._watch_start()
            ml.offload(time.sleep, 0.4)         # the same work, off the loop
            ml._watch_stop(None, meta2)
        run_on_loop(self.reactor, clean)
        self.assertLess(meta2["main_loop"]["worst_s"], 0.1)
        self.assertEqual(meta2["warnings"], [])

    def test_a_hold_while_standing_still_is_recorded_not_warned(self):
        # run 20261220-204400: 1.25 s after each sweep, toolhead at rest
        ml, web = host(self.reactor, self.tmp)
        state = {"moving": True}
        ml._motion_pending = lambda eventtime: state["moving"]
        ml.web = types.SimpleNamespace(stage="belt A")
        ml._msg = lambda gcmd, text: None
        meta = {"run_id": "20261220-200200", "warnings": []}

        def job():
            ml._watch_start()
            self.reactor.pause(self.reactor.monotonic() + 0.1)
            state["moving"] = False
            self.reactor.pause(self.reactor.monotonic() + 0.1)
            time.sleep(0.4)
            self.reactor.pause(self.reactor.monotonic() + 0.1)
            ml._watch_stop(None, meta)
        run_on_loop(self.reactor, job)
        res = meta["main_loop"]
        self.assertGreater(res["worst_s"], 0.3)
        self.assertLess(res["worst_moving_s"], 0.1)
        self.assertFalse(res["longest"][0]["moving"])
        self.assertEqual(meta["warnings"], [])

    def test_converting_samples_lets_the_loop_run(self):
        # 400,000 samples, as from one sweep; converted in a worker
        raw = [(i * 0.0003, 1.0 + i, 2.0 - i, 9.8, 0) for i in range(400000)]
        ml, web = host(self.reactor, self.tmp)
        t = time.time()
        whole = np.array([tuple(x)[:4] for x in raw], dtype=float)
        old = time.time() - t
        res, out, _ = run_on_loop(self.reactor,
                                  lambda: ml.offload(ext.samples_array, raw))
        self.assertTrue(np.array_equal(out, whole))
        self.assertLess(res["worst_s"], min(LIMIT, max(0.03, old / 2)),
                        "conversion held the loop %.3f s (one call takes "
                        "%.3f s)" % (res["worst_s"], old))
        self.assertEqual(ext.samples_array([]).shape, (0, 4))

    def test_a_recording_is_read_batch_by_batch_and_the_loop_runs(self):
        """0.42.0: the same samples as the client's own get_samples, without
        an object for every one of them, and Klipper's loop keeps its turn."""
        import collections
        Acc = collections.namedtuple(
            "Accel_Measurement", ("time", "accel_x", "accel_y", "accel_z"))

        class Client(object):
            def __init__(self, n, batch):
                raw = [(i * 0.0003, 1.0 + i, 2.0 - i, 9.8) for i in range(n)]
                self.msgs = [{"data": raw[i:i + batch], "errors": 0}
                             for i in range(0, n, batch)] + [{"data": []}]
                self.request_start_time = 100.5 * 0.0003
                self.request_end_time = (n - 50.5) * 0.0003
                self.asked = 0

            def get_samples(self):
                self.asked += 1
                out = []
                for m in self.msgs:
                    for t, x, y, z in m["data"]:
                        if t < self.request_start_time:
                            continue
                        if t > self.request_end_time:
                            break
                        out.append(Acc(t, x, y, z))
                return out
        from motioncal import sensors
        c = Client(400000, 330)
        whole = sensors.samples_array(c.get_samples())
        c.asked = 0
        ml, _ = host(self.reactor, self.tmp)
        res, out, _ = run_on_loop(self.reactor,
                                  lambda: ml.offload(ext._samples, c))
        self.assertTrue(np.array_equal(out, whole))
        self.assertEqual(c.asked, 0)
        self.assertLess(res["worst_s"], LIMIT)
        # a client that keeps its batches in another way is asked, as before
        d = Client(1000, 100)
        want = sensors.samples_array(d.get_samples())
        d.msgs = tuple(d.msgs)
        self.assertTrue(np.array_equal(sensors.read_samples(d), want))
        d.msgs = [{"other": 1}]
        d.get_samples = lambda: [(1., 2., 3., 4.)]
        self.assertEqual(sensors.read_samples(d).tolist(), [[1., 2., 3., 4.]])
        d.msgs = []
        self.assertEqual(len(sensors.read_samples(Client(0, 10))), 0)

    def test_no_recording_is_read_on_the_main_loop(self):
        """The vibrations test read them on it until 0.41.0 and held Klipper
        up for 0.3 to 2.1 s after every direction."""
        import re
        src = open(ext.__file__).read()
        calls = [ln.strip() for ln in src.splitlines()
                 if re.search(r"\b_samples\(", ln)]
        # its definition and samples_of, which the tests hand to offload
        self.assertEqual(sorted(calls), ["def _samples(client):",
                                         "return _samples(client)"])
        self.assertGreaterEqual(src.count("self.offload(_samples, "), 6)
        here = os.path.dirname(os.path.dirname(os.path.abspath(ext.__file__)))
        for dirpath, _dirs, files in os.walk(os.path.join(here, "motioncal")):
            for f in files:
                if f.endswith(".py") and f != "sensors.py":
                    self.assertNotIn("get_samples()", open(os.path.join(
                        dirpath, f)).read(), f)

    # -- the helper -----------------------------------------------------------------------
    def test_offload_returns_and_raises(self):
        ml, _ = host(self.reactor, self.tmp)
        where = []

        def job(a, b=1):
            where.append(threading.current_thread().name)
            return a + b
        _, value, _ = run_on_loop(self.reactor, lambda: ml.offload(job, 2, b=3))
        self.assertEqual(value, 5)
        self.assertEqual(where, ["motioncal-work"])

        def bad():
            raise KeyError("x")
        with self.assertRaises(KeyError):
            run_on_loop(self.reactor, lambda: ml.offload(bad))

    def test_offload_where_waiting_is_forbidden(self):
        # a start-up handler: the work still gets done and returned
        ml, _ = host(self.reactor, self.tmp)
        out = []

        def go(eventtime):
            with self.reactor.assert_no_pause():
                out.append(ml.offload(lambda: 7))
            self.reactor.end()
        self.reactor.register_callback(go)
        self.reactor.run()
        self.assertEqual(out, [7])

    def test_batch_mode_works_on_the_spot(self):
        ml, _ = host(self.reactor, self.tmp, batch=True)
        self.assertEqual(ml.offload(
            lambda: threading.current_thread().name),
            threading.current_thread().name)
        self.assertEqual(ml.settle(), 0.)

    def test_settle_waits_out_a_backlog(self):
        ml, _ = host(self.reactor, self.tmp)

        def job():
            a = ml.settle()                 # free loop: over at once
            # three overdue callbacks, 0.1 s of work each
            for k in range(3):
                self.reactor.register_callback(lambda e: time.sleep(0.1))
            b = ml.settle()
            return a, b
        _, (free, busy), _ = run_on_loop(self.reactor, job)
        self.assertLess(free, 0.05)
        self.assertGreater(busy, 0.25)
        self.assertLess(busy, 1.0)


for _path, _mod in REACTORS:
    _name = "Loop_" + ("kalico" if "kalico" in _path else "klipper") + \
        "_%d" % (abs(hash(_path)) % 1000)
    globals()[_name] = type(_name, (LoopBase, unittest.TestCase),
                            {"path": _path, "module": _mod})


class NoReactor(unittest.TestCase):
    @unittest.skipIf(REACTORS, "a Klipper checkout is here")
    def test_needs_a_checkout(self):
        self.skipTest("no Klipper or Kalico checkout to take a reactor from")


if __name__ == "__main__":
    unittest.main()
