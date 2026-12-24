"""What a whole test keeps in memory (0.42.4): the live drawing without the
samples, and free memory that the system's own figure leaves out."""
import json
import os
import tempfile
import types
import unittest

import numpy as np

from motioncal import memory, service


def recording(n=60000, rate=3150., seed=3):
    """A sweep-like recording with gravity and an offset on every axis."""
    rng = np.random.default_rng(seed)
    t = 512.25 + np.arange(n) / rate
    f = 5. + 40. * (t - t[0]) / (t[-1] - t[0])
    ph = 2 * np.pi * np.cumsum(f) / rate
    return np.column_stack([
        t, 900. * np.sin(ph) + 35. + rng.normal(0, 60., n),
        300. * np.sin(ph + 1.) - 210. + rng.normal(0, 60., n),
        9806. + rng.normal(0, 60., n)])


class Drawing(unittest.TestCase):
    def test_the_same_curve_as_from_all_samples(self):
        a = recording()
        d = [0.70710678, -0.70710678, 0.]
        for direction in (d, [1., 0., 0.], None):
            for size in (1, 7, 800, 5000):
                b = a[:9000] if size < 10 else a
                r = service.RunningSpectrum(2048, direction)
                for i in range(0, len(b), size):
                    r.add(b[i:i + size])
                f, P = service.spectrum(b, 2048, direction=direction)
                f2, P2 = r.result()
                np.testing.assert_allclose(f2, f, rtol=1e-9)
                np.testing.assert_allclose(P2, P, rtol=1e-6,
                                           atol=1e-9 * P.max())
                self.assertAlmostEqual(r.seconds, b[-1, 0] - b[0, 0])

    def test_it_can_be_asked_at_any_time(self):
        a, r = recording(20000), service.RunningSpectrum(2048, [1., 0., 0.])
        self.assertEqual(r.result(), (None, None))
        self.assertEqual(r.seconds, 0.)
        r.add(a[:0])
        r.add(a[:2047])
        self.assertEqual(r.result(), (None, None))
        for end in (2048, 9000, 20000):
            r.add(a[r.count:end])
            P = service.spectrum(a[:end], 2048, direction=[1., 0., 0.])[1]
            np.testing.assert_allclose(r.result()[1], P, rtol=1e-6,
                                       atol=1e-9 * P.max())

    def test_it_holds_no_recording(self):
        a, r = recording(), service.RunningSpectrum(2048, None)
        for i in range(0, len(a), 800):
            r.add(a[i:i + 800])
        self.assertLess(len(r.tail), 2048)
        self.assertIsNone(r.tail.base)          # a copy, not a view
        held = sum(v.nbytes for v in vars(r).values()
                   if isinstance(v, np.ndarray))
        self.assertLess(held, 250e3)

    def progress(self, rec):
        real = service.KlippyConnection
        self.addCleanup(setattr, service, "KlippyConnection", real)

        class Conn(object):
            def __init__(self, path, on, name=None):
                self.on = on
            connect = close = lambda self: None
            request = lambda self, m, p=None: {}
        service.KlippyConnection = Conn
        p = service.Progress(types.SimpleNamespace(socket_path=lambda: "x"))
        p.update(rec)
        return p

    def test_a_running_sweep_is_drawn(self):
        a = recording()
        rec = {"id": "r-x-1", "chips": ["one", "two"], "axis": "x",
               "direction": [1., 0., 0.], "fmin": 5., "fmax": 135.,
               "hz_per_sec": 1.}
        p = self.progress(rec)
        self.assertEqual(p.snapshot()["chips"], {})
        for i in range(0, len(a), 800):
            rows = json.loads(json.dumps(a[i:i + 800].tolist()))
            p.stream._on({"key": "motioncal_stream", "params": {
                "data": {"one": rows, "three": rows}}})
        self.assertEqual(sum(map(len, p.stream.buf.values())), 0)
        got = p.snapshot()
        json.dumps(got)
        self.assertEqual(list(got["chips"]), ["one"])
        c = got["chips"]["one"]
        f, P = service.spectrum(a, 2048, direction=[1., 0., 0.])
        m = (f >= 2) & (f <= 145)
        np.testing.assert_allclose(c["p"], P[m], rtol=1e-6, atol=1e-9 * P.max())
        self.assertEqual(c["f"], np.round(f[m], 2).tolist())
        span = a[-1, 0] - a[0, 0]
        self.assertEqual(c["seconds"], round(span, 1))
        self.assertAlmostEqual(c["f_now"], 5. + span)
        p.update(None)
        self.assertEqual(p.snapshot(), {"recording": None})

    def test_the_live_view_still_keeps_its_seconds(self):
        self.progress(None)
        s = service.Stream("x", ["one"], keep=2.)
        a = recording(20000)
        for i in range(0, len(a), 800):
            s._on({"key": "motioncal_stream",
                   "params": {"data": {"one": a[i:i + 800].tolist()}}})
        w = s.window("one")
        self.assertTrue(2. <= w[-1, 0] - w[0, 0] < 2.6)
        self.assertEqual(w[-1].tolist(), a[-1].tolist())


ZONES = """Node 0, zone      DMA
  pages free     60000
        min      1
    pagesets
      cpu: 0
              count:    %d
              high:     1000
              batch:    63
      cpu: 1
              count:    300
  start_pfn:           0
Node 0, zone   Normal
  pages free     5
        count:   99999
    pagesets
      cpu: 0
              count:    200
"""


class Parked(unittest.TestCase):
    def file(self, text):
        f = tempfile.NamedTemporaryFile("w", delete=False)
        self.addCleanup(os.remove, f.name)
        with f:
            f.write(text)
        return f.name

    def test_free_pages_per_processor_count_as_available(self):
        page = os.sysconf("SC_PAGE_SIZE") / 1048576.
        z = self.file(ZONES % 12000)
        self.assertAlmostEqual(memory.parked_mb(z), 12500 * page)
        m = self.file("MemTotal: 926000 kB\nMemAvailable: 102400 kB\n")
        self.assertAlmostEqual(memory.available_mb(m, z), 100. + 12500 * page)

    def test_where_the_system_does_not_say(self):
        for z in ("/no/such/file", self.file(""), self.file("pagesets\n"),
                  self.file("  pagesets\n   count:\n"),
                  self.file("  pagesets\n   count: x\n")):
            self.assertEqual(memory.parked_mb(z), 0.)
            m = self.file("MemAvailable: 102400 kB\n")
            self.assertEqual(memory.available_mb(m, z), 100.)
        self.assertIsNone(memory.available_mb("/no/such/file", "/no/file"))


if __name__ == "__main__":
    unittest.main()
