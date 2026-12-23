"""Lost samples in a sweep recording: what the review of 0.41.0 added.

Two faults found by the review (development notes 0.41.0, review-gaps), each
written here as a failing test before it was put right:

  * a sensor that stops sending right after the sweep starts left fewer
    than 1000 samples inside the sweep; `sensors.sweep_loss` then judged the
    quiet lead-in instead and answered "nothing lost", so the sweep was not
    recorded again and nothing was said;
  * the bed map's analysis handed a recording with a gap to the spectrum
    code as it was, so its frequencies still read low.

Signals are made here (numpy only, the helpers of test_lost_samples).
"""
import os
import tempfile
import types
import unittest

import numpy as np

from motioncal import runs, sensors

import test_lost_samples as tls

RATE = tls.RATE
LEAD = 0.254            # s recorded before the sweep starts (real recordings
#                         of 0.32.0: 0.254 s, 805 and 806 samples)


def with_lead(t, xyz, rate=RATE, lead=LEAD):
    """The recording as the test makes it: it starts `lead` s before the
    sweep does."""
    n = int(lead * rate)
    tl = t[0] - (np.arange(n, 0, -1)) / rate
    xl = np.tile(np.array([[0., 0., 9810.]], np.float32), (n, 1))
    return np.concatenate([np.round(tl, 6), t]), np.concatenate([xl, xyz])


class SensorStopsEarly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t, cls.xyz = with_lead(*tls.sweep())
        cls.kw = dict(window=[1000., 1065.], fmin=5., hz_per_sec=2., fmax=135.)

    def cut(self, seconds):
        """The sensor sends nothing from `seconds` after the sweep's start."""
        keep = self.t < 1000. + seconds
        return self.t[keep], self.xyz[keep]

    def test_the_whole_recording_is_complete(self):
        self.assertIsNone(sensors.sweep_loss(self.t, **self.kw))

    def test_it_stops_a_fifth_of_a_second_into_the_sweep(self):
        t, _ = self.cut(0.2)
        self.assertGreaterEqual(len(t), 1000)       # passes "no samples"
        self.assertLess(int((t >= 1000.).sum()), 1000)
        r = sensors.sweep_loss(t, **self.kw)
        self.assertIsNotNone(r, "judged as if nothing were lost")
        self.assertTrue(r["serious"])
        self.assertAlmostEqual(r["lost_s"], 64.8, delta=0.05)
        self.assertGreater(r["lost_pct"], 99.)
        g = r["gaps"][-1]
        self.assertTrue(g["solid"])
        self.assertAlmostEqual(g["from_hz"], 5.4, delta=0.1)
        self.assertAlmostEqual(g["to_hz"], 135., delta=0.1)
        self.assertIn("nothing was recorded between about 5 and 135 Hz",
                      r["text"])

    def test_it_stops_before_the_sweep_starts(self):
        # more than 1000 samples of lead-in, none of the sweep
        t, xyz = with_lead(*tls.sweep(), lead=0.5)
        t = t[t < 999.99]
        self.assertGreaterEqual(len(t), 1000)
        r = sensors.sweep_loss(t, **self.kw)
        self.assertIsNotNone(r)
        self.assertTrue(r["serious"])
        self.assertAlmostEqual(r["lost_s"], 65.0, delta=0.05)

    def test_it_starts_only_at_the_very_end(self):
        keep = self.t > 1064.8
        r = sensors.sweep_loss(self.t[keep], **self.kw)
        self.assertIsNotNone(r)
        self.assertTrue(r["serious"])
        self.assertAlmostEqual(r["lost_s"], 64.8, delta=0.05)

    def test_a_slow_sensor_with_all_of_a_short_sweep_is_left_alone(self):
        # 100 samples a second and a 6 s sweep: 600 samples in the sweep,
        # under 1000, and every one of them is there
        rate = 100.
        t = np.round(1000. - 0.25 + np.arange(int(6.75 * rate)) / rate, 6)
        self.assertIsNone(sensors.sweep_loss(
            t, window=[1000., 1006.], fmin=5., hz_per_sec=2., fmax=17.))

    def test_a_window_from_another_clock_is_left_alone(self):
        # sample times that have nothing to do with the window: as before,
        # the recording is judged whole (and it is complete)
        t = self.t + 50000.
        self.assertIsNone(sensors.sweep_loss(t, **self.kw))

    def test_the_test_records_such_a_sweep_again(self):
        t, xyz = self.cut(0.2)
        first = np.column_stack([t, xyz])
        whole = np.column_stack([self.t, self.xyz])
        ext = tls.ext
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml._inline = True
        ml.web = types.SimpleNamespace(stop_requested=False, task=None,
                                       stage=None, note=lambda text: None)
        calls = []
        takes = [first, whole]

        def take(gcmd, run_dir, center, axis, repeat, sp, segs, summary,
                 chips, label, again=False):
            s = takes[len(calls)]
            calls.append(again)
            summary["window"] = [1000., 1065.]
            client = types.SimpleNamespace(msgs=[])
            return [{"chip": "adxl345", "s": s, "plan": summary,
                     "loss": ml.offload(ml._sweep_loss, s, client, sp,
                                        summary)}]
        ml._sweep_take = take
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        g = tls.Gcmd()
        meta = {}
        ml._sweep_takes(g, d.name, [150., 150., 20.], "x", 1, "shaper",
                        tls.Recorder.SP, [], {"duration_s": 65.},
                        [("adxl345", None)], "input shaper X", meta)
        self.assertEqual(calls, [False, True])
        self.assertIn("lost samples during this sweep", g.said[0])
        data, info = runs.load_npz(os.path.join(d.name, runs.RAW,
                                                "shaper_x_adxl345.npz"))
        self.assertEqual(len(data["t"]), len(self.t))       # the second one
        self.assertEqual(info["capture"]["kept"], 2)
        self.assertTrue(meta["sweep_repeats"][0]["first"]["serious"])

    def test_a_stored_recording_like_this_says_so(self):
        t, xyz = self.cut(0.2)
        info = {"chip": "adxl345", "axis": "x", "fmin": 5., "fmax": 135.,
                "hz_per_sec": 2., "plan": {"window": [1000., 1065.]}}
        t2, xyz2, cap = runs.sweep_capture(*runs.sweep_window(t, xyz, info),
                                           info)
        self.assertIsNotNone(cap)
        self.assertTrue(cap["lost"]["serious"])
        note = sensors.capture_note(cap)
        self.assertIn("read the result with care", note)
        self.assertIn("between about 5 and 135 Hz", note)


@unittest.skipUnless(tls.HAVE_KLIPPER, "no Klipper checkout")
class BedMap(unittest.TestCase):
    """The bed map records through the same sweep code, so its recordings
    can lose samples too; its frequencies must not move with a gap."""

    def test_a_gap_does_not_move_a_bed_map_point(self):
        from motioncal.analysis import experimental
        t, xyz = tls.sweep()
        tg, xg = tls.drop(t, xyz, [(13., 16.)])
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        run = os.path.join(d.name, "runs", "20260101-000000")
        tls.write_run(run, [
            ("bedmap0_x_adxl345.npz", "x", "adxl345", 1, t, xyz, None),
            ("bedmap1_x_adxl345.npz", "x", "adxl345", 1, tg, xg, None)],
            meta={"bedmap": {"points": [[150., 150.], [30., 30.]],
                             "axes": ["x"]}})
        meta = runs.read_json(os.path.join(run, "meta.json"))
        seen = {}
        real = experimental._bed_shapers
        # the shaper table across the points is not what is tested here
        experimental._bed_shapers = lambda *a, **k: [
            {"shaper": "mzv", "freq": 76., "worst_pct": 1., "max_accel": 1000,
             "smoothing": 0.1}]
        try:
            out = experimental.bedmap(run, meta, tls.KLIPPER)
        finally:
            experimental._bed_shapers = real
        for p in out["axes"]["x"]["adxl345"]["points"]:
            seen[p["index"]] = p["freq"]
        # (the bed map reads the peak to the nearest point of the spectrum:
        # 76.6 Hz for the 76 Hz of this signal, with and without the gap)
        self.assertAlmostEqual(seen[0], tls.F0, delta=1.0)
        self.assertAlmostEqual(seen[1], seen[0], delta=0.5,
                               msg="the point with a gap reads %.2f Hz, the "
                               "complete one %.2f Hz" % (seen[1], seen[0]))

if __name__ == "__main__":
    unittest.main()
