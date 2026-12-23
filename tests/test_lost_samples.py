"""Lost samples in a sweep recording (0.41.0).

The fault: Klipper's, Kalico's and MotionCal's spectrum code take the sample
rate as samples / time span. With 3 s missing from a 65 s sweep every
frequency read 4.6 % low: a 76 Hz resonance came out at 72.5 Hz in the
shaper and the belt analysis.

What is tested here:
  * the time stamps tell what is missing (steps; a count against the clock
    for a loss that left no step) and what is serious (more than 1 in 1000);
  * the analysis reads the right frequency with a gap, names the band that
    was not recorded, and leaves a recording without loss exactly alone;
  * the test records a sweep with a serious loss once more, once only, keeps
    the better recording and says so.

Signals are made here with known answers (numpy only). The spectrum is the
installed firmware's own where a checkout is there: stock Klipper in this
process, Kalico in a second one (one firmware per process).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest

import numpy as np

from motioncal import runs, sensors
from motioncal.analysis import checks

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
HAVE_KLIPPER = os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                           "shaper_calibrate.py"))
KALICO = "/tmp/kalico_src/be"
RATE = 3200.
F0, DAMPING = 76., 0.05


def sweep(modes=((F0, DAMPING, 1.),), seconds=65., fmin=5., hz_per_sec=2.,
          rate=RATE, noise=200., seed=1, t0=1000., along=(1., 0.05)):
    """t, xyz of a sweep whose acceleration grows with the frequency (as
    MotionCal's and Klipper's does) through known resonances. Each mode:
    (Hz, damping, gain). along: share of the response on X and on Y."""
    rng = np.random.default_rng(seed)
    n = int(round(seconds * rate))
    ts = np.arange(n) / rate
    a = 60. * (fmin + hz_per_sec * ts) * np.sin(
        2 * np.pi * (fmin * ts + 0.5 * hz_per_sec * ts * ts))
    spec = np.fft.rfft(a)
    f = np.fft.rfftfreq(n, 1. / rate)
    h = np.zeros(len(f), complex)
    for fm, z, g in modes:
        h += g * fm * fm / (fm * fm - f * f + 2j * z * fm * f)
    y = np.fft.irfft(spec * h, n)
    xyz = np.column_stack([along[0] * y, along[1] * y, np.full(n, 9810.)])
    xyz += rng.normal(0., noise, xyz.shape)
    # Klipper rounds an ADXL345's time stamps to 1 us
    return np.round(t0 + ts, 6), xyz.astype(np.float32)


def drop(t, xyz, spans):
    """The samples between each (from s, to s) after the start never came."""
    keep = np.ones(len(t), bool)
    for a, b in spans:
        keep &= ~((t >= t[0] + a) & (t < t[0] + b))
    return t[keep], xyz[keep]


def drop_messages(t, xyz, share, block=10, seed=3):
    """A share of the board's messages (10 samples each) never came."""
    rng = np.random.default_rng(seed)
    gone = np.repeat(rng.random(len(t) // block + 1) < share, block)[:len(t)]
    return t[~gone], xyz[~gone]


def overflow(t, xyz, at, k, tau=1.0):
    """The chip's own buffer runs over `at` s after the start: k samples are
    gone and the time stamps show no step; the samples after it are stamped
    early and come back to the clock over a few seconds (the shape the
    firmware's own time-stamping code gives, development notes 0.41.0, GAPS)."""
    period = float(np.median(np.diff(t)))
    i0 = int(np.searchsorted(t, t[0] + at))
    keep = np.ones(len(t), bool)
    keep[i0:i0 + k] = False
    tt = t[keep].copy()
    tt[i0:] -= k * period * np.exp(-(tt[i0:] - tt[i0]) / tau)
    return tt, xyz[keep]


def write_run(d, files, meta=None):
    """A run folder. files: [(name, axis, chip, repeat, t, xyz, extra info)]"""
    os.makedirs(os.path.join(d, runs.RAW), exist_ok=True)
    for name, axis, chip, rep, t, xyz, extra in files:
        info = {"chip": chip, "axis": axis, "repeat": rep, "fmin": 5.,
                "fmax": 135., "hz_per_sec": 2., "accel_per_hz": 60.,
                "plan": {"window": [1000., 1065.], "mode": "pulse"}}
        info.update(extra or {})
        runs.save_npz(os.path.join(d, runs.RAW, name), {"t": t, "xyz": xyz},
                      info)
    meta = dict(meta or {})
    meta.setdefault("run_id", os.path.basename(d))
    runs.write_json(os.path.join(d, "meta.json"), meta)
    return meta


def top(freqs, psd, lo=40., hi=130.):
    """Frequency of the highest point between lo and hi (between the bins)."""
    f, p = np.asarray(freqs, float), np.asarray(psd, float)
    i = int(np.argmax(np.where((f >= lo) & (f <= hi), p, 0.)))
    a, b, c = p[i - 1], p[i], p[i + 1]
    return f[i] + 0.5 * (a - c) / (a - 2 * b + c) * (f[1] - f[0])


# -- what the time stamps say ---------------------------------------------------
class Timing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t, cls.xyz = sweep()

    def test_a_complete_recording(self):
        tm = checks.timing(self.t)
        self.assertEqual((tm["steps"], tm["missing"]), (0, 0))
        self.assertAlmostEqual(tm["rate"], RATE, delta=0.01)
        self.assertLess(abs(tm["short"]), 5.)
        self.assertEqual(checks.lost(tm), (0, 0))
        self.assertFalse(checks.serious(tm))
        self.assertFalse(checks.worth_filling(tm))

    def test_a_complete_recording_comes_back_untouched(self):
        t2, x2, facts = checks.fill_gaps(self.t, self.xyz)
        self.assertIsNone(facts)
        self.assertIs(x2, self.xyz)             # the very same arrays
        self.assertTrue(np.array_equal(t2, self.t))

    def test_three_seconds_gone_in_one_piece(self):
        t, xyz = drop(self.t, self.xyz, [(13., 16.)])
        tm = checks.timing(t)
        self.assertEqual((tm["steps"], tm["missing"]), (1, 9600))
        self.assertAlmostEqual(tm["rate"], RATE, delta=0.01)    # inside the stretches
        self.assertAlmostEqual(tm["short"], 9600., delta=5.)
        self.assertEqual(len(tm["stretches"]), 1)
        a, b, k = tm["stretches"][0]
        self.assertAlmostEqual(a, 13., delta=0.01)
        self.assertAlmostEqual(b, 16., delta=0.01)
        self.assertEqual(k, 9600)
        self.assertTrue(checks.serious(tm))
        # samples / time span, as the spectrum code takes it, is 4.6 % low
        self.assertAlmostEqual((len(t) - 1) / (t[-1] - t[0]) / RATE, 1 - 3 / 65.,
                               delta=1e-4)

    def test_filling_puts_every_sample_back_in_its_place(self):
        t, xyz = drop(self.t, self.xyz, [(13., 16.), (40., 40.5)])
        t2, x2, facts = checks.fill_gaps(t, xyz)
        self.assertEqual(len(t2), len(self.t))
        self.assertEqual(facts["filled"], 9600 + 1600)
        self.assertAlmostEqual(facts["rate"], RATE, delta=0.01)
        self.assertAlmostEqual(facts["rate_before"], RATE * (1 - 3.5 / 65.),
                               delta=0.5)
        # even time axis, first and last stamp as recorded
        self.assertAlmostEqual(t2[0], t[0], places=9)
        self.assertAlmostEqual(t2[-1], t[-1], places=6)
        self.assertLess(np.ptp(np.diff(t2)), 1e-9)
        # what was recorded is where it was, bit for bit
        kept = np.ones(len(self.t), bool)
        kept[int(13 * RATE):int(16 * RATE)] = False
        kept[int(40 * RATE):int(40.5 * RATE)] = False
        self.assertTrue(np.array_equal(x2[kept], self.xyz[kept].astype(float)))
        # inside a gap: the straight line between its two ends, no vibration
        i, j = int(13 * RATE) - 1, int(16 * RATE)
        mid = x2[(i + j) // 2]
        want = (self.xyz[i].astype(float) + self.xyz[j]) / 2.
        self.assertTrue(np.allclose(mid, want, atol=1.0))
        self.assertLess(np.abs(np.diff(x2[i:j + 1, 0], 2)).max(), 1e-6)

    def test_one_sample_now_and_then_is_left_alone(self):
        # what a Beacon really does: single samples, about 1 in 30 000
        rng = np.random.default_rng(5)
        keep = np.ones(len(self.t), bool)
        keep[rng.choice(len(self.t) - 2, 7, replace=False) + 1] = False
        t, xyz = self.t[keep], self.xyz[keep]
        tm = checks.timing(t)
        self.assertEqual(tm["missing"], 7)
        self.assertFalse(checks.serious(tm))
        self.assertFalse(checks.worth_filling(tm))
        t2, x2, facts = checks.fill_gaps(t, xyz)
        self.assertIsNone(facts)
        self.assertIs(x2, xyz)

    def test_one_lost_message_is_filled_but_not_serious(self):
        keep = np.ones(len(self.t), bool)
        keep[100000:100010] = False                 # 10 samples, 3.1 ms
        t, xyz = self.t[keep], self.xyz[keep]
        tm = checks.timing(t)
        self.assertEqual(tm["missing"], 10)
        self.assertFalse(checks.serious(tm))
        self.assertTrue(checks.worth_filling(tm))
        t2, x2, facts = checks.fill_gaps(t, xyz)
        self.assertEqual((len(t2), facts["filled"]), (len(self.t), 10))

    def test_lost_messages_all_over(self):
        t, xyz = drop_messages(self.t, self.xyz, 0.05)
        tm = checks.timing(t)
        self.assertEqual(tm["missing"], len(self.t) - len(t))
        self.assertTrue(checks.serious(tm))
        t2, x2, facts = checks.fill_gaps(t, xyz)
        self.assertEqual(len(t2), len(self.t))
        self.assertAlmostEqual(facts["rate"], RATE, delta=0.01)

    def test_a_buffer_overrun_leaves_no_step_but_the_count_is_short(self):
        t, xyz = overflow(self.t, self.xyz, 20., 300)
        tm = checks.timing(t)
        self.assertEqual((tm["steps"], tm["missing"]), (0, 0))
        self.assertAlmostEqual(tm["short"], 300., delta=5.)
        self.assertEqual(checks.lost(tm)[1], checks.lost(tm)[0])
        self.assertAlmostEqual(checks.lost(tm)[0], 300, delta=5)
        self.assertTrue(checks.serious(tm))
        self.assertEqual(len(tm["slow"]), 1)
        self.assertTrue(19. < tm["slow"][0][0] < 20.5 and
                        tm["slow"][0][1] < 25., tm["slow"])
        t2, x2, facts = checks.fill_gaps(t, xyz)
        self.assertEqual(facts["filled"], 0)        # the place is not known
        self.assertAlmostEqual(facts["rate"], RATE, delta=0.05)
        self.assertLess(facts["rate_before"], RATE - 4.)

    def test_a_small_overrun_is_not_serious(self):
        t, xyz = overflow(self.t, self.xyz, 20., 100)       # 1 in 2000
        tm = checks.timing(t)
        self.assertEqual(checks.lost(tm), (0, 0))
        self.assertFalse(checks.serious(tm))
        self.assertIsNone(checks.fill_gaps(t, xyz)[2])

    def test_a_clock_that_wanders_is_not_a_loss(self):
        # the first 40 % of the recording half a percent slow (a chip warming
        # up): short by count, but no step and no block that runs slow
        dt = np.full(len(self.t) - 1, 1. / RATE)
        dt[:int(0.4 * len(dt))] *= 1.005
        t = 1000. + np.concatenate([[0.], np.cumsum(dt)])
        tm = checks.timing(t)
        self.assertGreater(tm["short"], 1.9 * checks.SERIOUS_LOSS * len(t))
        self.assertEqual(tm["slow"], [])
        self.assertEqual(checks.lost(tm), (0, 0))
        self.assertFalse(checks.serious(tm))
        self.assertIsNone(sensors.sweep_loss(t, window=[1000., t[-1]]))

    def test_recordings_too_short_or_broken(self):
        self.assertIsNone(checks.timing([]))
        self.assertIsNone(checks.timing(np.arange(10.)))
        self.assertIsNone(checks.timing(np.zeros(100)))
        t = np.arange(2000) / RATE              # under 8 blocks: no count
        tm = checks.timing(t)
        self.assertIsNone(tm["short"])
        self.assertEqual(checks.lost(tm), (0, 0))
        x = np.zeros((5, 3))
        self.assertIs(checks.fill_gaps(np.arange(5.), x)[1], x)

    def test_the_check_is_cheap(self):
        # asked right after a sweep on the printer: 400 000 samples
        import time
        t = 1000. + np.arange(420000) / RATE
        t = np.delete(t, slice(50000, 60000))
        best = 9.
        for _ in range(5):
            t0 = time.perf_counter()
            sensors.sweep_loss(t, window=[1000., 1131.], fmin=5.,
                               hz_per_sec=1., fmax=135.)
            best = min(best, time.perf_counter() - t0)
        self.assertLess(best, 0.25)     # 20 to 50 ms here on a busy machine


class SweepLoss(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t, cls.xyz = sweep()
        cls.kw = dict(window=[1000., 1065.], fmin=5., hz_per_sec=2., fmax=135.)

    def test_nothing_lost_is_none(self):
        self.assertIsNone(sensors.sweep_loss(self.t, **self.kw))

    def test_three_seconds_names_the_band(self):
        t, _ = drop(self.t, self.xyz, [(13., 16.)])
        r = sensors.sweep_loss(t, **self.kw)
        self.assertEqual(r["lost"], 9600)
        self.assertAlmostEqual(r["lost_s"], 3.0, delta=0.01)
        self.assertAlmostEqual(r["lost_pct"], 100 * 3 / 65., delta=0.01)
        self.assertTrue(r["serious"])
        g = r["gaps"][0]
        self.assertTrue(g["solid"])
        self.assertAlmostEqual(g["from_hz"], 31., delta=0.1)
        self.assertAlmostEqual(g["to_hz"], 37., delta=0.1)
        self.assertEqual(r["text"], "about 9600 samples are missing, 3.0 s or "
                         "4.6 % of the sweep; nothing was recorded between "
                         "about 31 and 37 Hz")
        json.dumps(r)                               # plain numbers only

    def test_only_the_sweep_itself_is_judged(self):
        # a gap in the quiet lead-in is not the sweep's loss
        lead = 999. + np.arange(int(RATE)) / RATE
        lead = np.delete(lead, slice(1000, 2000))
        t = np.concatenate([lead, self.t])
        self.assertIsNone(sensors.sweep_loss(t, **self.kw))

    def test_a_recording_that_starts_late_or_ends_early(self):
        r = sensors.sweep_loss(self.t[int(2 * RATE):], **self.kw)
        self.assertAlmostEqual(r["lost_s"], 2.0, delta=0.01)
        self.assertEqual((r["gaps"][0]["from_hz"], r["gaps"][0]["to_hz"]),
                         (5., 9.))
        self.assertIn("between about 5 and 9 Hz", r["text"])
        r = sensors.sweep_loss(self.t[:-int(1 * RATE)], **self.kw)
        self.assertAlmostEqual(r["lost_s"], 1.0, delta=0.01)
        self.assertAlmostEqual(r["gaps"][-1]["to_hz"], 135., delta=0.1)

    def test_without_the_sweeps_start_the_band_is_given_in_seconds(self):
        t, _ = drop(self.t, self.xyz, [(13., 16.)])
        r = sensors.sweep_loss(t)                   # recordings before 0.23.0
        self.assertNotIn("from_hz", r["gaps"][0])
        self.assertIn("from 13.0 to 16.0 s into the recording", r["text"])

    def test_scattered_losses_are_not_called_a_band(self):
        t, _ = drop_messages(self.t, self.xyz, 0.05)
        r = sensors.sweep_loss(t, **self.kw)
        self.assertTrue(r["serious"])
        self.assertNotIn("nothing was recorded", r["text"])
        self.assertRegex(r["text"], r"in \d+ places over the sweep, the "
                         r"longest \d+ ms")

    def test_single_samples_are_stated_and_not_serious(self):
        keep = np.ones(len(self.t), bool)
        keep[[30000, 90000, 150000]] = False
        r = sensors.sweep_loss(self.t[keep], **self.kw)
        self.assertEqual((r["lost"], r["serious"]), (3, False))
        self.assertIn("3 samples are missing", r["text"])
        self.assertIn("less than 0.1 % of the sweep", r["text"])

    def test_a_buffer_overrun_is_found_and_placed(self):
        t, _ = overflow(self.t, self.xyz, 20., 300)
        r = sensors.sweep_loss(t, overflows=1, **self.kw)
        self.assertAlmostEqual(r["lost"], 300, delta=5)
        self.assertEqual(r["hidden"], r["lost"])
        self.assertTrue(r["serious"])
        self.assertTrue(43. < r["slow"][0]["from_hz"] < 47., r["slow"])
        self.assertIn("left no gap in the time stamps", r["text"])
        self.assertIn("1 possible buffer overflow", r["text"])

    def test_counters_alone_are_stated_but_not_serious(self):
        r = sensors.sweep_loss(self.t, errors=2, overflows=3, **self.kw)
        self.assertEqual((r["lost"], r["serious"]), (0, False))
        self.assertEqual(r["text"], "the sensor's driver counted 3 possible "
                         "buffer overflows and 2 read errors")

    def test_counters_of_this_recording_only(self):
        def client(vals, key="overflows", t0=990.):
            return types.SimpleNamespace(msgs=[
                {"data": [(t0 + k, 0, 0, 0), (t0 + k + 0.9, 0, 0, 0)], key: v}
                for k, v in enumerate(vals)])
        # counted up since the chip started, long before this recording
        c = client([5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 5, 6, 8, 8])
        self.assertEqual(sensors.counted(c, 1000., 1005.), (None, 3))
        self.assertEqual(sensors.counted(c), (None, 3))
        # each batch's own count
        c = client([0, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 4, 0], "errors")
        self.assertEqual(sensors.counted(c, 1000., 1005.), (5, None))
        self.assertEqual(sensors.counted(c), (7, None))
        self.assertEqual(sensors.counted(types.SimpleNamespace()), (None, None))
        self.assertEqual(sensors.counted(client([0, 0, 0])), (None, 0))

    def test_which_recording_to_keep(self):
        t3, _ = drop(self.t, self.xyz, [(13., 16.)])
        t1, _ = drop(self.t, self.xyz, [(20., 20.5)])
        big = sensors.sweep_loss(t3, **self.kw)
        small = sensors.sweep_loss(t1, **self.kw)
        minor = sensors.sweep_loss(np.delete(self.t, 5000), **self.kw)
        self.assertEqual(sensors.better(None, None), 1)
        self.assertEqual(sensors.better(minor, None), 1)
        self.assertEqual(sensors.better(big, None), 2)
        self.assertEqual(sensors.better(big, minor), 2)
        self.assertEqual(sensors.better(big, small), 2)
        self.assertEqual(sensors.better(small, big), 1)
        self.assertEqual(sensors.better(big, big), 2)

    def test_the_lines_a_user_reads(self):
        t3, _ = drop(self.t, self.xyz, [(13., 16.)])
        t1, _ = drop(self.t, self.xyz, [(20., 20.5)])
        big = sensors.sweep_loss(t3, **self.kw)
        small = sensors.sweep_loss(t1, **self.kw)
        self.assertIsNone(sensors.capture_note(None))
        self.assertIsNone(sensors.capture_note({"repeated": False, "kept": 1,
                                                "lost": None}))
        minor = sensors.sweep_loss(np.delete(self.t, 5000), **self.kw)
        self.assertIsNone(sensors.capture_note({"repeated": False,
                                                "lost": minor}))
        s = sensors.capture_note({"repeated": True, "kept": 2, "other": big,
                                  "lost": None})
        self.assertEqual(s, "The first recording of this sweep lost samples "
                         "(4.6 % of it: nothing was recorded between about "
                         "31 and 37 Hz), so MotionCal recorded the sweep "
                         "once more. The second recording is complete and "
                         "is the one used")
        s = sensors.capture_note({"repeated": True, "kept": 2, "other": big,
                                  "lost": small}, "belt A, run 2")
        self.assertTrue(s.startswith("Belt A, run 2: this sweep was recorded "
                                     "twice and both recordings lost "
                                     "samples. The second is used, which "
                                     "lost less: about 1600 samples"), s)
        self.assertIn("Samples were lost in this recording; read the result "
                      "with care, check the sensor's cable and the host's "
                      "load", s)
        self.assertIn("A resonance between about 45 and 46 Hz would be "
                      "missing from this result or read wrongly", s)
        s = sensors.capture_note({"repeated": False, "lost": big})
        self.assertTrue(s.startswith("Samples were lost in this recording; "
                                     "read the result with care"), s)
        self.assertIn("nothing was recorded between about 31 and 37 Hz", s)
        self.assertIn("run the test again", s)
        for line in (s,):
            self.assertNotIn("  ", line)
            self.assertNotIn("None", line)
            self.assertNotRegex(line.lower(), r"\bnan\b")


# -- the analysis ---------------------------------------------------------------
@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class Analysis(unittest.TestCase):
    """runs.analyze_shapers / analyze_belts on run folders, with the
    installed firmware's own spectrum."""

    @classmethod
    def setUpClass(cls):
        cls.t, cls.xyz = sweep()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.meta = {"klipper_path": KLIPPER}
        cls.gap_t, cls.gap_xyz = drop(cls.t, cls.xyz, [(13., 16.)])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def shaper(self, name, t, xyz, extra=None):
        d = os.path.join(self.tmp.name, "runs", name)
        if not os.path.exists(d):
            write_run(d, [("shaper_x_adxl345.npz", "x", "adxl345", 1, t, xyz,
                           extra)], self.meta)
        out = runs.analyze_shapers(d, self.meta, KLIPPER)
        self.assertIsNone(out["error"])
        return out["tests"][0]

    def test_the_fault_as_it_was(self):
        """Samples / time span on the recording with the gap: 72.5 Hz."""
        from motioncal.analysis import shaper_fit
        cd = shaper_fit.KlipperFit(KLIPPER).psd(self.gap_t, self.gap_xyz)
        self.assertAlmostEqual(top(cd.freq_bins, cd.psd_sum), 72.5, delta=0.3)

    def test_shaper_76_hz_reads_right_with_three_seconds_missing(self):
        whole = self.shaper("20261223-100000", self.t, self.xyz)
        e = self.shaper("20261223-100100", self.gap_t, self.gap_xyz)
        self.assertAlmostEqual(top(whole["freqs"], whole["psd"]), F0, delta=0.5)
        self.assertAlmostEqual(top(e["freqs"], e["psd"]), F0, delta=0.5)
        self.assertAlmostEqual(e["main_peak"], whole["main_peak"], delta=0.5)
        self.assertAlmostEqual(e["damping"], whole["damping"], delta=0.005)
        self.assertEqual(e["recommended"]["shaper"],
                         whole["recommended"]["shaper"])
        self.assertAlmostEqual(e["recommended"]["freq"],
                               whole["recommended"]["freq"], delta=0.5)
        # the rate that is shown is the sensor's, not samples / time span
        self.assertAlmostEqual(e["rate"]["rate"], RATE, delta=0.5)

    def test_shaper_names_what_was_not_recorded(self):
        e = self.shaper("20261223-100100", self.gap_t, self.gap_xyz)
        cap = e["capture"]
        self.assertFalse(cap["repeated"])
        self.assertTrue(cap["lost"]["serious"])
        self.assertEqual(cap["filled"]["filled"], 9600)
        self.assertEqual(len(e["capture_notes"]), 1)
        note = e["capture_notes"][0]
        self.assertIn("Samples were lost in this recording; read the result "
                      "with care, check the sensor's cable and the host's "
                      "load", note)
        self.assertIn("nothing was recorded between about 31 and 37 Hz", note)
        # its own line on the card: not said a second time as a warning
        self.assertNotIn(note, e["warnings"])
        json.dumps(runs.clean(e["capture"]))

    def test_shaper_without_loss_is_exactly_as_before(self):
        from motioncal.analysis import shaper_fit
        e = self.shaper("20261223-100000", self.t, self.xyz)
        self.assertNotIn("capture", e)
        self.assertNotIn("capture_notes", e)
        kfit = shaper_fit.KlipperFit(KLIPPER)
        cd = kfit.psd(self.t, self.xyz)             # what 0.40.3 handed over
        r = shaper_fit.fit(kfit, cd, sweep_max=135., scv=5., printer_accel=None)
        self.assertTrue(np.array_equal(np.asarray(e["psd"]),
                                       np.asarray(r["psd"])))
        self.assertTrue(np.array_equal(np.asarray(e["freqs"]),
                                       np.asarray(r["freqs"])))
        self.assertEqual(e["recommended"], r["recommended"])
        self.assertEqual(e["rate"], checks.sample_rate_stats(self.t))

    def test_shaper_single_missing_samples_are_exactly_as_before(self):
        from motioncal.analysis import shaper_fit
        keep = np.ones(len(self.t), bool)
        keep[[30000, 90000, 150000]] = False
        t, xyz = self.t[keep], self.xyz[keep]
        e = self.shaper("20261223-100200", t, xyz)
        kfit = shaper_fit.KlipperFit(KLIPPER)
        r = shaper_fit.fit(kfit, kfit.psd(t, xyz), sweep_max=135., scv=5.,
                           printer_accel=None)
        self.assertTrue(np.array_equal(np.asarray(e["psd"]),
                                       np.asarray(r["psd"])))
        # stated in the result, no line on the card
        self.assertEqual(e["capture"]["lost"]["lost"], 3)
        self.assertFalse(e["capture"]["lost"]["serious"])
        self.assertNotIn("filled", e["capture"])
        self.assertNotIn("capture_notes", e)
        self.assertEqual(e["warnings"], [])

    def test_shaper_a_repeated_sweep_says_so(self):
        first = sensors.sweep_loss(self.gap_t, window=[1000., 1065.], fmin=5.,
                                   hz_per_sec=2., fmax=135.)
        e = self.shaper("20261223-100300", self.t, self.xyz,
                        {"capture": {"repeated": True, "kept": 2,
                                     "other": first, "lost": None}})
        self.assertTrue(e["capture"]["repeated"])
        self.assertIsNone(e["capture"]["lost"])
        self.assertEqual(e["capture_notes"], [
            "The first recording of this sweep lost samples (4.6 % of it: "
            "nothing was recorded between about 31 and 37 Hz), so MotionCal "
            "recorded the sweep once more. The second recording is complete "
            "and is the one used"])
        # information, not a warning about this result
        self.assertEqual(e["warnings"], [])

    def test_shaper_lost_messages_all_over(self):
        whole = self.shaper("20261223-100000", self.t, self.xyz)
        t, xyz = drop_messages(self.t, self.xyz, 0.05)
        e = self.shaper("20261223-100400", t, xyz)
        self.assertAlmostEqual(top(e["freqs"], e["psd"]), F0, delta=0.5)
        self.assertAlmostEqual(e["damping"], whole["damping"], delta=0.005)

    def test_shaper_buffer_overrun(self):
        t, xyz = overflow(self.t, self.xyz, 20., 3000)
        e = self.shaper("20261223-100500", t, xyz)
        self.assertAlmostEqual(top(e["freqs"], e["psd"]), F0, delta=0.5)
        self.assertGreater(e["capture"]["lost"]["hidden"], 500)

    def belts(self, name, files):
        d = os.path.join(self.tmp.name, "runs", name)
        if not os.path.exists(d):
            write_run(d, files, self.meta)
        return runs.analyze_belts(d, self.meta, KLIPPER)["adxl345"]

    def belt_files(self, gap_in=None, capture=None):
        # sweep file "a" is +X+Y (belt B), "b" is +X-Y (belt A)
        out = []
        for axis, along, seed in (("a", (1., 1.), 2), ("b", (1., -1.), 3)):
            t, xyz = sweep(seed=seed, along=along)
            extra = None
            if gap_in == axis:
                t, xyz = drop(t, xyz, [(13., 16.)])
                extra = {"capture": capture} if capture else None
            out.append(("shaper_%s_adxl345.npz" % axis, axis, "adxl345", 1,
                        t, xyz, extra))
        return out

    def test_belts_identical_belts_stay_identical_with_a_gap_in_one(self):
        whole = self.belts("20261223-110000", self.belt_files())
        r = self.belts("20261223-110100", self.belt_files(gap_in="b"))
        self.assertEqual(r["spectrum"], "klipper")
        for res in (whole, r):
            self.assertEqual(len(res["pairs"]), 1)
            self.assertAlmostEqual(res["pairs"][0]["a_hz"], F0, delta=0.8)
            self.assertAlmostEqual(res["pairs"][0]["b_hz"], F0, delta=0.8)
        # 0.40.3 read belt A 3.5 Hz low here and marked the belts down
        self.assertAlmostEqual(r["pairs"][0]["a_hz"], r["pairs"][0]["b_hz"],
                               delta=0.5)
        self.assertEqual(r["verdict"], whole["verdict"])
        self.assertAlmostEqual(r["health"], whole["health"], delta=2.)
        self.assertNotIn("captures", whole)
        self.assertNotIn("capture_notes", whole)

    def test_belts_say_which_recording_lost_what(self):
        r = self.belts("20261223-110100", self.belt_files(gap_in="b"))
        self.assertEqual(len(r["captures"]), 1)
        c = r["captures"][0]
        self.assertEqual((c["belt"], c["run"]), ("A", 1))
        self.assertTrue(c["lost"]["serious"])
        self.assertEqual(len(r["capture_notes"]), 1)
        self.assertTrue(r["capture_notes"][0].startswith(
            "Belt A: samples were lost in this recording; read the result "
            "with care"), r["capture_notes"][0])
        self.assertIn("between about 31 and 37 Hz", r["capture_notes"][0])
        self.assertNotIn(r["capture_notes"][0], r["notes"])

    def test_the_summary_and_the_report_carry_the_same_lines(self):
        from motioncal import report_sections
        d = os.path.join(self.tmp.name, "runs", "20261223-120000")
        if not os.path.exists(d):
            files = self.belt_files(gap_in="b") + [
                ("shaper_x_adxl345.npz", "x", "adxl345", 1, self.gap_t,
                 self.gap_xyz, None)]
            write_run(d, files, self.meta)
        res = runs.clean({"shaper": runs.analyze_shapers(d, self.meta, KLIPPER),
                          "belts": runs.analyze_belts(d, self.meta, KLIPPER)})
        note = res["shaper"]["tests"][0]["capture_notes"][0]
        bnote = res["belts"]["adxl345"]["capture_notes"][0]
        lines = runs.summary_lines(self.meta, res)
        self.assertIn("Shaper X (adxl345): s" + note[1:], lines)
        self.assertIn("Belts (adxl345): b" + bnote[1:], lines)
        self.assertTrue(note.startswith("Samples were lost in this recording")
                        and bnote.startswith("Belt A: samples were lost"))
        for line in lines:
            self.assertNotIn("None", line)
        html = report_sections.capture_lines(res["shaper"]["tests"][0])
        self.assertEqual(html.count("data-capture"), 1)
        self.assertIn("<p class='warn' data-capture>Samples were lost in "
                      "this recording", html)
        self.assertIn("between about 31 and 37 Hz", html)
        self.assertTrue(html.endswith(".</p>") and "..</p>" not in html)
        html = report_sections.capture_lines(res["belts"]["adxl345"])
        self.assertIn("data-capture>Belt A: samples were lost", html)
        # information only: not styled as a warning
        html = report_sections.capture_lines({"capture_notes": [
            "The first recording of this sweep lost samples (4.6 % of it), "
            "so MotionCal recorded the sweep once more. The second "
            "recording is complete and is the one used"]})
        self.assertIn("<p class='sub' data-capture>", html)
        # results from earlier versions: nothing at all
        self.assertEqual(report_sections.capture_lines({}), "")
        self.assertEqual(report_sections.capture_lines({"capture": None}), "")
        # the whole report renders with the lines in it, once each
        from motioncal import report
        full = report.render(dict(self.meta, run_id="20261223-120000"),
                             dict(res, run_id="20261223-120000", errors=[],
                                  summary=lines))
        self.assertEqual(full.count("data-capture>"), 2)

    def test_belts_without_the_firmware_tree(self):
        d = os.path.join(self.tmp.name, "runs", "20261223-110100")
        if not os.path.exists(d):
            write_run(d, self.belt_files(gap_in="b"), self.meta)
        from motioncal.analysis import shaper_fit
        real = shaper_fit.KlipperFit

        def none(path):
            raise FileNotFoundError(path)
        shaper_fit.KlipperFit = none
        try:
            r = runs.analyze_belts(d, {}, None)["adxl345"]
        finally:
            shaper_fit.KlipperFit = real
        self.assertEqual(r["spectrum"], "motioncal")
        self.assertAlmostEqual(r["pairs"][0]["a_hz"], F0, delta=1.0)
        self.assertAlmostEqual(r["pairs"][0]["a_hz"], r["pairs"][0]["b_hz"],
                               delta=0.6)


# -- the test on the printer: record again, once --------------------------------
EXT = os.path.join(REPO, "klippy_extras", "motioncal.py")
_spec = importlib.util.spec_from_file_location("mc_ext_lost", EXT)
ext = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ext)


class Gcmd:
    def __init__(self):
        self.said = []

    def respond_info(self, text):
        self.said.append(text)


class Recorder(unittest.TestCase):
    """MotionCal._sweep_takes with the motion itself replaced: what is done
    with one or two recordings of a sweep."""

    SP = {"fmin": 5., "fmax": 135., "hz_per_sec": 2., "accel_per_hz": 60.,
          "mode": "pulse"}

    @classmethod
    def setUpClass(cls):
        t, xyz = sweep(noise=50.)
        cls.whole = np.column_stack([t, xyz])
        cls.t, cls.xyz = t, xyz

    def lossy(self, spans):
        t, xyz = drop(self.t, self.xyz, spans)
        return np.column_stack([t, xyz])

    def host(self, takes, stop=False, raises=None):
        """A MotionCal whose sweep 'records' the given arrays in turn.
        takes: [{chip: samples}] per recording."""
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml._inline = True                   # work on the spot, as batch mode
        ml.web = types.SimpleNamespace(stop_requested=stop, task=None,
                                       stage=None, note=lambda text: None)
        ml.calls = []
        ml.offloaded = []
        real_offload = ext.MotionCal.offload

        def offload(func, *a, **k):
            ml.offloaded.append(getattr(func, "__name__", "?"))
            return real_offload(ml, func, *a, **k)
        ml.offload = offload

        def take(gcmd, run_dir, center, axis, repeat, sp, segs, summary,
                 chips, label, again=False):
            ml.calls.append(again)
            if raises and len(ml.calls) == 2:
                raise raises
            summary["window"] = [1000., 1065.]
            summary["take"] = len(ml.calls)
            out = []
            for chip, s in takes[len(ml.calls) - 1].items():
                client = types.SimpleNamespace(msgs=[])
                out.append({"chip": chip, "s": s, "plan": summary,
                            "loss": ml.offload(ml._sweep_loss, s, client, sp,
                                               summary)})
            return out
        ml._sweep_take = take
        return ml

    def run_sweep(self, ml, axis="x", repeat=1, meta=None):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        g = Gcmd()
        meta = {} if meta is None else meta
        chips = [("adxl345", None)]
        try:
            ml._sweep_takes(g, self.dir.name, [150., 150., 20.], axis, repeat,
                            "shaper", self.SP, [], {"duration_s": 65.}, chips,
                            "input shaper X", meta)
        finally:
            self.said = [x.replace("MotionCal: ", "", 1) for x in g.said]
            self.meta = meta
        return meta

    def stored(self, name="shaper_x_adxl345.npz"):
        return runs.load_npz(os.path.join(self.dir.name, runs.RAW, name))

    def test_a_complete_recording_is_stored_as_always(self):
        ml = self.host([{"adxl345": self.whole}])
        meta = self.run_sweep(ml)
        self.assertEqual(ml.calls, [False])             # recorded once
        self.assertEqual(self.said, [])
        self.assertEqual(meta, {})
        data, info = self.stored()
        self.assertNotIn("capture", info)
        self.assertEqual(sorted(info), ["accel_per_hz", "axis", "chip", "fmax",
                                        "fmin", "hz_per_sec", "plan", "point",
                                        "repeat"])
        self.assertTrue(np.array_equal(data["t"], self.t))
        self.assertEqual(data["xyz"].dtype, np.float32)
        self.assertEqual(info["point"], [150., 150., 20.])

    def test_a_sample_now_and_then_is_no_reason_to_repeat(self):
        s = np.delete(self.whole, [30000, 90000, 150000], axis=0)
        ml = self.host([{"adxl345": s}])
        meta = self.run_sweep(ml)
        self.assertEqual(ml.calls, [False])
        self.assertEqual(self.said, [])
        self.assertNotIn("sweep_repeats", meta)
        _, info = self.stored()
        self.assertEqual(info["capture"]["lost"]["lost"], 3)
        self.assertFalse(info["capture"]["repeated"])

    def test_a_serious_loss_is_recorded_again_once_and_the_clean_one_kept(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])},
                        {"adxl345": self.whole}])
        meta = self.run_sweep(ml)
        self.assertEqual(ml.calls, [False, True])
        self.assertEqual(self.said, [
            "[adxl345] lost samples during this sweep: about 9600 samples "
            "are missing, 3.0 s or 4.6 % of the sweep; nothing was recorded "
            "between about 31 and 37 Hz",
            "recording this sweep once more (once only): about 67 s",
            "[adxl345] the second recording is complete; it is the one used"])
        data, info = self.stored()
        self.assertEqual(len(data["t"]), len(self.t))       # the second one
        self.assertEqual(info["plan"]["take"], 2)
        cap = info["capture"]
        self.assertEqual((cap["repeated"], cap["kept"], cap["lost"]),
                         (True, 2, None))
        self.assertEqual(cap["other"]["lost"], 9600)
        # the first recording's facts are in the run's meta
        self.assertEqual(len(meta["sweep_repeats"]), 1)
        m = meta["sweep_repeats"][0]
        self.assertEqual((m["axis"], m["chip"], m["run"], m["repeated"],
                          m["kept"]), ("x", "adxl345", 1, True, 2))
        self.assertEqual(m["first"]["lost"], 9600)
        self.assertAlmostEqual(m["first"]["gaps"][0]["from_hz"], 31., delta=.1)
        self.assertIsNone(m["second"])
        json.dumps(runs.clean(meta))

    def test_both_lose_samples_the_better_is_kept_and_it_never_loops(self):
        for first, second, kept, n_kept in (
                ([(13., 16.)], [(20., 20.5)], 2, 1600),
                ([(20., 20.5)], [(13., 16.)], 1, 1600),
                ([(13., 16.)], [(40., 43.)], 2, 9600)):
            ml = self.host([{"adxl345": self.lossy(first)},
                            {"adxl345": self.lossy(second)},
                            {"adxl345": self.whole}])       # never asked for
            meta = self.run_sweep(ml)
            self.assertEqual(ml.calls, [False, True])       # twice, not more
            data, info = self.stored()
            cap = info["capture"]
            self.assertEqual((cap["repeated"], cap["kept"]), (True, kept))
            self.assertEqual(cap["lost"]["lost"], n_kept)
            self.assertEqual(len(data["t"]), len(self.t) - n_kept)
            self.assertEqual(info["plan"]["take"], kept)
            last = self.said[-1]
            self.assertIn("the second recording lost samples too", last)
            self.assertIn("Keeping the %s, which lost less"
                          % ("second" if kept == 2 else "first"), last)
            self.assertIn("Samples were lost in this recording; read the "
                          "result with care, check the sensor's cable and "
                          "the host's load", last)
            m = meta["sweep_repeats"][0]
            self.assertEqual((m["repeated"], m["kept"]), (True, kept))
            self.assertTrue(m["first"]["serious"] and m["second"]["serious"])

    def test_two_sensors_each_keeps_its_own_better_recording(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)]),
                         "beacon": self.whole},
                        {"adxl345": self.whole,
                         "beacon": self.lossy([(30., 31.)])}])
        meta = self.run_sweep(ml)
        self.assertEqual(ml.calls, [False, True])
        _, a = self.stored("shaper_x_adxl345.npz")
        d, b = self.stored("shaper_x_beacon.npz")
        self.assertEqual((a["capture"]["kept"], a["plan"]["take"]), (2, 2))
        # the Beacon's first recording was complete: it stays, with no note
        self.assertNotIn("capture", b)
        self.assertEqual(b["plan"]["take"], 1)
        self.assertEqual(len(d["t"]), len(self.t))
        self.assertEqual([m["chip"] for m in meta["sweep_repeats"]],
                         ["adxl345"])

    def test_belt_runs_keep_their_file_names(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])},
                        {"adxl345": self.whole}])
        meta = self.run_sweep(ml, axis="b", repeat=2)
        _, info = self.stored("shaper_b_adxl345_r2.npz")
        self.assertEqual((info["axis"], info["repeat"]), ("b", 2))
        self.assertEqual(meta["sweep_repeats"][0]["run"], 2)

    def test_not_repeated_while_the_test_is_being_stopped(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])},
                        {"adxl345": self.whole}], stop=True)
        meta = self.run_sweep(ml)
        self.assertEqual(ml.calls, [False])
        cap = self.stored()[1]["capture"]
        self.assertEqual((cap["repeated"], cap["kept"]), (False, 1))
        self.assertIn("being stopped", cap["not_repeated"])
        self.assertIn("read the result with care", self.said[-1])
        self.assertFalse(meta["sweep_repeats"][0]["repeated"])

    def test_a_sensor_that_gives_nothing_the_second_time(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])}, {}],
                       raises=ext.MotionCalError("no samples from [adxl345]"))
        meta = self.run_sweep(ml)                   # goes on, no error
        self.assertEqual(ml.calls, [False, True])
        data, info = self.stored()
        self.assertEqual(len(data["t"]), len(self.t) - 9600)
        self.assertIn("no samples from [adxl345]",
                      info["capture"]["not_repeated"])
        self.assertFalse(meta["sweep_repeats"][0]["repeated"])

    def test_an_error_in_the_second_recording_keeps_the_first(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])}, {}],
                       raises=RuntimeError("Timer too close"))
        with self.assertRaises(RuntimeError):
            self.run_sweep(ml)
        data, info = self.stored()                  # stored before it went on
        self.assertEqual(len(data["t"]), len(self.t) - 9600)
        self.assertIn("cut short", info["capture"]["not_repeated"])

    def test_the_look_at_the_time_stamps_is_not_done_on_klippers_loop(self):
        ml = self.host([{"adxl345": self.lossy([(13., 16.)])},
                        {"adxl345": self.whole}])
        self.run_sweep(ml)
        # every check and every save went through offload (a worker thread
        # on a printer; on the spot only in Klipper's batch mode)
        self.assertEqual(ml.offloaded.count("_sweep_loss"), 2)
        self.assertEqual(ml.offloaded.count("<lambda>"), 1)     # one save

    def test_the_real_recording_code_hands_back_what_the_takes_need(self):
        import inspect
        src = inspect.getsource(ext.MotionCal._sweep_take)
        self.assertIn("self.offload(self._sweep_loss", src)
        self.assertIn("self.offload(_samples, c)", src)
        self.assertNotIn("save_npz", src)       # storing is _sweep_save's
        sig = inspect.signature(ext.MotionCal._test_sweep)
        self.assertIn("meta", sig.parameters)

    def test_a_failing_check_never_stops_a_test(self):
        self.assertIsNone(ext.MotionCal._sweep_loss(
            None, types.SimpleNamespace(msgs=[]), self.SP, {}))
        # counters of the driver reach the facts
        client = types.SimpleNamespace(msgs=[
            {"data": [(999.0, 0, 0, 0), (999.9, 0, 0, 0)], "overflows": 0},
            {"data": [(1010.0, 0, 0, 0), (1010.9, 0, 0, 0)], "overflows": 2}])
        r = ext.MotionCal._sweep_loss(self.whole, client, self.SP,
                                      {"window": [1000., 1065.]})
        self.assertEqual((r["overflows"], r["lost"], r["serious"]),
                         (2, 0, False))


class OnKlippersLoop(unittest.TestCase):
    """The look at a sweep's time stamps, and the whole of what is done with
    two recordings, on Klipper's own reactor (and Kalico's): the loop must
    stay free (tests/test_main_loop.py has the watch and the limit)."""

    def test_two_recordings_checked_and_stored_without_holding_the_loop(self):
        import test_main_loop as tml
        if not tml.REACTORS:
            self.skipTest("no Klipper checkout")
        # a real sweep's size: 130 s at 3.2 kHz
        t = 1000. + np.arange(int(130 * RATE)) / RATE
        xyz = np.random.default_rng(2).normal(0., 500., (len(t), 3))
        whole = np.column_stack([t, xyz])
        gap = whole[~((t >= 1040.) & (t < 1043.))]
        for path, module in tml.REACTORS:
            reactor = module.Reactor()
            tmp = tempfile.mkdtemp()
            try:
                ml, _ = tml.host(reactor, tmp)
                said = []
                ml.web = types.SimpleNamespace(stop_requested=False, task=None,
                                               stage=None, note=said.append)
                takes = [gap, whole]
                calls = []

                def take(gcmd, run_dir, center, axis, repeat, sp, segs,
                         summary, chips, label, again=False):
                    s = takes[len(calls)]
                    calls.append(again)
                    summary["window"] = [1000., 1130.]
                    client = types.SimpleNamespace(msgs=[])
                    return [{"chip": "adxl345", "s": s, "plan": summary,
                             "loss": ml.offload(ml._sweep_loss, s, client,
                                                sp, summary)}]
                ml._sweep_take = take
                sp = dict(Recorder.SP, hz_per_sec=1.)
                meta = {}
                res, _, took = tml.run_on_loop(reactor, lambda: ml._sweep_takes(
                    Gcmd(), tmp, [150., 150., 20.], "x", 1, "shaper", sp, [],
                    {"duration_s": 130.}, [("adxl345", None)], "input shaper X",
                    meta))
                self.assertEqual(calls, [False, True], path)
                self.assertTrue(meta["sweep_repeats"][0]["repeated"], path)
                self.assertIn("recording this sweep once more (once only): "
                              "about 132 s", said)
                self.assertLess(res["worst_s"], tml.LIMIT,
                                "%s: loop held %.3f s %s" % (
                                    path, res["worst_s"], res["longest"]))
                data, info = runs.load_npz(os.path.join(
                    tmp, runs.RAW, "shaper_x_adxl345.npz"))
                self.assertEqual(len(data["t"]), len(t))
                self.assertEqual(info["capture"]["kept"], 2)
            finally:
                try:
                    reactor.finalize()
                except Exception:
                    pass


@unittest.skipUnless(os.path.exists(os.path.join(KALICO, "klippy", "extras",
                                                 "shaper_calibrate.py"))
                     and KLIPPER != KALICO, "Kalico not available")
class OnKalico(unittest.TestCase):
    def test_the_analysis_tests_with_kalicos_own_spectrum(self):
        env = dict(os.environ, KLIPPER=KALICO)
        env["PYTHONPATH"] = os.pathsep.join(
            [REPO, HERE] + [p for p in [env.get("PYTHONPATH")] if p])
        p = subprocess.run([sys.executable, "-m", "unittest", "-q",
                            "test_lost_samples.Analysis"], cwd=HERE, env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           universal_newlines=True, timeout=900)
        self.assertEqual(p.returncode, 0, p.stdout[-3000:])
        self.assertRegex(p.stdout, r"Ran 1\d tests")


if __name__ == "__main__":
    unittest.main()
