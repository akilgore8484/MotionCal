"""The MotionCal service's maths and the Klipper part's stream endpoint
(0.30.0), without Klipper."""
import json
import math
import os
import shutil
import socket
import tempfile
import threading
import time
import unittest
import urllib.request

import numpy as np

from motioncal import service, stream

FS = 3200.0


class FakeStream:
    def __init__(self, chips, data):
        self.chips = chips
        self.data = data
        self.started = time.time()

    def window(self, chip, seconds=None, since=None):
        a = self.data[chip]
        if seconds is not None:
            a = a[a[:, 0] >= a[-1, 0] - seconds]
        return a


def signal(parts, seconds=3.0, noise=50.0, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * FS)) / FS
    xyz = rng.normal(0, noise, (len(t), 3))
    xyz[:, 2] += 9806
    for ax, f, amp in parts:
        xyz[:, "xyz".index(ax)] += amp * np.sin(2 * math.pi * f * t)
    return np.column_stack([t, xyz])


class Spectrum(unittest.TestCase):
    def test_peak_and_level(self):
        a = signal([("x", 72.0, 1000.0)])
        f, P = service.spectrum(a, axis="x")
        self.assertAlmostEqual(f[np.argmax(P)], 72.0, delta=FS / 1024)
        # Parseval: total power of a 1000 amplitude sine is 500000
        df = f[1] - f[0]
        self.assertAlmostEqual(np.sum(P) * df, 500000 + 50 ** 2, delta=60000)
        pk = service.top_peaks(f, P)
        self.assertAlmostEqual(pk[0][0], 72.0, delta=4)

    def test_direction(self):
        a = signal([("x", 50.0, 1000.0), ("y", 50.0, 1000.0)])
        f, P = service.spectrum(a, direction=[1, -1, 0])
        f2, P2 = service.spectrum(a, direction=[1, 1, 0])
        self.assertLess(P.max(), 0.01 * P2.max())


class Pluck(unittest.TestCase):
    def test_note_across_belt_wins_over_twice_it_along(self):
        # the note (110 Hz) across the belt, twice the note stronger along it
        st = FakeStream(["c"], {"c": signal([("y", 110.0, 300.0), ("x", 220.0, 600.0)])})
        r = service.pluck(st)["c"]
        self.assertTrue(r["clear"])
        self.assertAlmostEqual(r["note"], 110.0, delta=1.0)

    def test_nothing_clear_in_noise(self):
        st = FakeStream(["c"], {"c": signal([])})
        r = service.pluck(st)["c"]
        self.assertFalse(r["clear"])
        self.assertIsNone(r["note"])


class Live(unittest.TestCase):
    def test_snapshot_with_peak_hold_and_spectrogram(self):
        svc = service.Service(tempfile.mkdtemp())
        lv = service.LiveView(svc)
        a = signal([("x", 60.0, 800.0)], seconds=6)
        lv.stream = FakeStream(["c"], {"c": a})
        lv.stream.count = {"c": len(a)}
        lv.stream.first_time = {"c": 0.0}
        lv.stream.alive = True
        lv.spec_cols = {"c": __import__("collections").deque(maxlen=240)}
        lv.col_t = {"c": None}
        snap = lv.snapshot("x", "balanced", 200.0)
        c = snap["chips"]["c"]
        self.assertAlmostEqual(c["peaks"][0][0], 60.0, delta=4)
        self.assertEqual(len(c["peak"]), len(c["p"]))
        self.assertGreater(len(c["spectrogram"]["t"]), 20)      # 6 s of data, 4 per s
        col = np.array(c["spectrogram"]["p"][-1])
        self.assertAlmostEqual(int(np.argmax(col)), 30, delta=1)   # 60 Hz of 0..200 Hz in 2 Hz bins


class FakeConn:
    def __init__(self):
        self.sent = []
        self.closed = False

    def is_closed(self):
        return self.closed

    def send(self, msg):
        self.sent.append(msg)


class FakeClient:
    def __init__(self):
        self.msgs = []
        self.is_finished = False


class FakeChip:
    def __init__(self):
        self.clients = []

    def start_internal_client(self):
        c = FakeClient()
        self.clients.append(c)
        return c


class FakeReactor:
    NEVER = 9e99

    def __init__(self):
        self.timers = []
        self.now = 100.0

    def monotonic(self):
        return self.now

    def register_timer(self, cb, when):
        t = [cb, when]
        self.timers.append(t)
        return t

    def update_timer(self, t, when):
        t[1] = when

    def run_until(self, until):
        while True:
            t = min(self.timers, key=lambda t: t[1])
            if t[1] > until:
                return
            self.now = t[1]
            t[1] = t[0](self.now)


class FakeWebhooks:
    def __init__(self):
        self.endpoints = {}

    def register_endpoint(self, path, cb):
        self.endpoints[path] = cb


class FakePrinter:
    def __init__(self):
        self.reactor = FakeReactor()
        self.wh = FakeWebhooks()
        self.chip = FakeChip()

    def get_reactor(self):
        return self.reactor

    def lookup_object(self, name, default=None):
        return {"webhooks": self.wh, "adxl345": self.chip}.get(name, default)

    def register_event_handler(self, *a):
        pass


class FakeRequest:
    def __init__(self, chips, conn):
        self.params = {"chips": chips, "response_template": {"key": "k"}}
        self.conn = conn
        self.response = None

    def get_str(self, k):
        return self.params[k]

    def get_dict(self, k, default=None):
        return self.params.get(k, default)

    def get_client_connection(self):
        return self.conn

    def send(self, r):
        self.response = r

    def error(self, msg):
        return RuntimeError(msg)


class StreamEndpoint(unittest.TestCase):
    def test_batches_forwarded_as_they_are_then_dropped(self):
        p = FakePrinter()
        s = stream.Streamer(p)
        conn = FakeConn()
        req = FakeRequest("adxl345", conn)
        p.wh.endpoints["motioncal/stream"](req)
        self.assertEqual(req.response["streaming"], ["adxl345"])
        cl = p.chip.clients[0]
        cl.msgs.append({"data": [[1.0, 1, 2, 3], [1.001, 4, 5, 6]]})
        cl.msgs.append({"data": [[1.002, 7, 8, 9]]})
        p.reactor.run_until(p.reactor.now + 0.3)
        self.assertEqual(len(conn.sent), 1)
        self.assertEqual(conn.sent[0]["key"], "k")
        self.assertEqual(len(conn.sent[0]["params"]["data"]["adxl345"]), 3)
        self.assertEqual(cl.msgs, [])
        # disconnect ends the client
        conn.closed = True
        p.reactor.run_until(p.reactor.now + 0.3)
        self.assertTrue(cl.is_finished)
        self.assertEqual(s.subs, [])
        # a new subscriber restarts the same timer
        conn2 = FakeConn()
        p.wh.endpoints["motioncal/stream"](FakeRequest("adxl345", conn2))
        p.chip.clients[-1].msgs.append({"data": [[2.0, 0, 0, 0]]})
        p.reactor.run_until(p.reactor.now + 0.3)
        self.assertEqual(len(conn2.sent), 1)
        self.assertEqual(len(p.reactor.timers), 1)

    def test_unknown_chip_is_refused(self):
        p = FakePrinter()
        stream.Streamer(p)
        with self.assertRaises(RuntimeError):
            p.wh.endpoints["motioncal/stream"](FakeRequest("lis2dw", FakeConn()))


class HTTP(unittest.TestCase):
    def test_health_runs_and_bad_requests(self):
        tmp = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(tmp, "runs", "20261221-010101"))
            json.dump({"created": 1.0, "tests": ["shaper_x"]},
                      open(os.path.join(tmp, "runs", "20261221-010101", "meta.json"), "w"))
            svc = service.Service(tmp, port=0, bind="127.0.0.1")
            httpd = svc.serve()
            port = httpd.server_address[1]
            th = threading.Thread(target=httpd.serve_forever, daemon=True)
            th.start()
            base = "http://127.0.0.1:%d" % port
            h = json.load(urllib.request.urlopen(base + "/api/health"))
            self.assertEqual(h["service"], "motioncal")
            r = urllib.request.urlopen(base + "/api/runs")
            # 0.44.0: no "*" any more; only a page of this same machine
            self.assertIsNone(r.headers["Access-Control-Allow-Origin"])
            self.assertEqual(json.load(r)["runs"][0]["id"], "20261221-010101")
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + "/api/run?run=../../etc")
            self.assertEqual(e.exception.code, 400)
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + "/api/nothing")
            self.assertEqual(e.exception.code, 404)
            self.assertFalse(json.load(urllib.request.urlopen(base + "/api/live"))["running"])
            httpd.shutdown()
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class Port(unittest.TestCase):
    """0.30.0 used 7140, Wobblescope's port, and could not start beside it."""

    def _busy(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        return s

    def test_busy_port_moves_on_and_is_recorded(self):
        busy = self._busy()
        port = busy.getsockname()[1]
        d = tempfile.mkdtemp()
        try:
            sv = service.Service(d, None, "127.0.0.1")
            sv.port = port                  # as if the default were taken
            httpd = sv.serve()
            try:
                self.assertNotEqual(sv.port, port)
                self.assertLess(sv.port - port, service.PORT_TRIES)
                with open(os.path.join(d, service.PORT_FILE)) as f:
                    self.assertEqual(json.load(f)["port"], sv.port)
            finally:
                httpd.server_close()
        finally:
            busy.close()
            shutil.rmtree(d)

    def test_port_given_is_used_as_is(self):
        busy = self._busy()
        port = busy.getsockname()[1]
        d = tempfile.mkdtemp()
        try:
            sv = service.Service(d, port, "127.0.0.1")
            with self.assertRaises(OSError):
                sv.serve()
        finally:
            busy.close()
            shutil.rmtree(d)

    def test_default_port_is_not_wobblescopes(self):
        self.assertNotEqual(service.DEFAULT_PORT, 7140)
        self.assertFalse(7140 in range(service.DEFAULT_PORT,
                                       service.DEFAULT_PORT + service.PORT_TRIES))
