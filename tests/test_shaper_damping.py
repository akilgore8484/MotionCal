"""0.41.0: the damping ratio without the spectrum's own line width.

The signals are made here and have a known answer: MotionCal's own sweep
(motion.plan_profile, the square-wave acceleration chirp of the shaper test)
drives one resonance of known frequency and damping; the firmware's own
spectrum code turns the recording into the spectrum the fit reads. The
resonance's response is worked out in the frequency domain (numpy only).

Two plants, because a real toolhead is neither exactly:
  force: the sensor reads  w0^2 / (s^2 + 2 z w0 s + w0^2)  times the command
  base:  the sensor sits on a mass on a damped spring whose foot follows the
         command (it reads the command plus the mass's own motion).
"""
import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
HAVE_KLIPPER = os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                           "shaper_calibrate.py"))

from motioncal import motion                      # noqa: E402
from motioncal.analysis import shaper_fit         # noqa: E402


def commanded(fs, fmin=5., fmax=135., accel_per_hz=60., hz_per_sec=1.):
    """MotionCal's sweep as the acceleration at each sample."""
    segs = motion.plan_profile(fmin, fmax, accel_per_hz, hz_per_sec,
                               sweeping_accel=0., sweeping_period=0.)
    edges = np.cumsum([0.] + [d for d, _a, _f in segs])
    vals = np.array([a for _d, a, _f in segs])
    t = np.arange(int(edges[-1] * fs)) / fs
    idx = np.clip(np.searchsorted(edges, t, side="right") - 1, 0, len(vals) - 1)
    return t, vals[idx]


def respond(a, fs, modes, plant="force", bilinear=False):
    """What the sensor reads for commanded acceleration a.
    modes: [(frequency, damping, gain)]."""
    n = len(a)
    pad = 1 << int(n + 4 * fs).bit_length()        # room for the ring-down
    spec = np.fft.rfft(a, pad)
    w = 2. * math.pi * np.fft.rfftfreq(pad, 1. / fs)
    if bilinear:        # a digital filter made with the bilinear transform
        s = 2j * fs * np.tan(np.minimum(w / (2. * fs), 1.5607))
    else:
        s = 1j * w
    h = np.zeros(len(s), complex)
    for f0, z, g in modes:
        w0 = 2. * math.pi * f0
        den = s * s + 2. * z * w0 * s + w0 * w0
        h += g * (w0 * w0 if plant == "force" else -s * s) / den
    if plant != "force":
        h += 1.
    return np.fft.irfft(spec * h, pad)[:n]


def recording(modes, fs=3155., plant="force", noise=30., seed=0, **sweep):
    rng = np.random.RandomState(seed)
    t, a = commanded(fs, **sweep)
    y = respond(a, fs, modes, plant)
    xyz = np.column_stack([y, 0.1 * y, np.zeros(len(y))])
    return t + 1000., xyz + rng.normal(0., noise, xyz.shape)


_KFIT = []


def kfit():
    if not _KFIT:
        _KFIT.append(shaper_fit.KlipperFit(KLIPPER))
    return _KFIT[0]


def spectrum(t, xyz):
    cd = kfit().psd(t, xyz)
    cd.normalize_to_frequencies()
    f, p = np.asarray(cd.freq_bins, float), np.asarray(cd.psd_sum, float)
    peaks = shaper_fit.find_peaks(f, p, 5., 202.5)
    return f, p, max(peaks, key=lambda q: q["psd"])["freq"]


class Plain(unittest.TestCase):
    """Without a window everything is as it was: other parts of MotionCal
    call damping_ratio(freqs, psd, f0) and find_peaks(freqs, psd, lo, hi)."""

    def test_three_arguments_give_the_plain_half_height_value(self):
        f = np.arange(0., 200., 0.1)
        for z in (0.03, 0.06, 0.1):
            p = 1. / ((1 - (f / 50.) ** 2) ** 2 + (2 * z * f / 50.) ** 2)
            got = shaper_fit.damping_ratio(f, p, 50.)
            self.assertAlmostEqual(got, z, delta=0.03 * z)
            d = shaper_fit.damping_detail(f, p, 50.)
            self.assertEqual(d["zeta"], got)
            self.assertEqual(d["raw"], got)
            self.assertIsNone(d["resolved"])
            self.assertIsNone(d["method"])

    def test_no_width_is_still_none(self):
        f = np.arange(0., 200., 1.)
        self.assertIsNone(shaper_fit.damping_ratio(f, np.ones(len(f)), 50.))
        self.assertIsNone(shaper_fit.damping_ratio(f, np.zeros(len(f)), 50.))
        self.assertIsNone(shaper_fit.damping_detail(f, np.zeros(len(f)), 50.)["zeta"])

    def test_find_peaks_gives_the_same_keys_as_before(self):
        f = np.arange(0., 200., 0.5)
        p = np.exp(-((f - 60.) / 4.) ** 2) + 0.3 * np.exp(-((f - 180.) / 4.) ** 2)
        pk = shaper_fit.find_peaks(f, p, 5., 200.)
        self.assertEqual([round(q["freq"]) for q in pk], [60, 180])
        for q in pk:
            self.assertEqual(sorted(q), ["freq", "psd", "rel", "significant"])

    def test_a_neighbour_on_one_side_mirrors_the_other(self):
        f = np.arange(0., 200., 0.1)
        lor = lambda f0, z: 1. / ((1 - (f / f0) ** 2) ** 2 + (2 * z * f / f0) ** 2)
        p = lor(50., 0.08) + 0.9 * lor(58., 0.08)
        z = shaper_fit.damping_ratio(f, p, f[np.argmax(p)])
        self.assertIsNotNone(z)
        self.assertLess(z, 0.2)


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class Line(unittest.TestCase):
    """The spectrum's own line, measured from the installed code."""

    def test_measured_from_the_firmware_at_two_sample_rates(self):
        for fs in (3155., 3272.):
            f = np.fft.rfftfreq(2048, 1. / fs)
            win = shaper_fit.spectrum_window(kfit(), f)
            self.assertEqual(win.source, "measured")
            self.assertAlmostEqual(win.df, fs / 2048., places=6)
            # Klipper's window: its line is 1.40 bins wide at half height
            self.assertAlmostEqual(win.width_hz / win.df, 1.404, delta=0.02)
            self.assertAlmostEqual(win.offsets[int(np.argmax(win.kernel))], 0., delta=1e-6)

    def test_other_bins_than_a_spectrum_from_zero_fall_back(self):
        f = np.arange(5., 200., 1.5)                 # not from zero
        win = shaper_fit.spectrum_window(kfit(), f)
        self.assertEqual(win.source, "constant")
        self.assertAlmostEqual(win.width_hz, shaper_fit.WINDOW_BINS_FALLBACK * 1.5)

    def test_spectrum_code_of_another_shape_falls_back(self):
        from tests import test_shaper_compat as tc
        for flavour in ("klipper", "kalico", "kalico-smooth"):
            kf, _calls = tc.make(flavour)       # its "spectrum" ignores the input
            win = shaper_fit.spectrum_window(kf, np.arange(0., 200., 1.))
            self.assertEqual(win.source, "constant", flavour)


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class KnownSignals(unittest.TestCase):
    """The target of 0.41.0: within 5 % from 45 to 100 Hz and damping 0.03
    to 0.15. (Before: up to 64 % too high on this grid.)"""

    def grid(self, fs, plant, freqs, zetas):
        worst_raw = worst = 0.
        win = None
        for f0 in freqs:
            for z in zetas:
                f, p, top = spectrum(*recording([(f0, z, 1.)], fs=fs, plant=plant))
                win = win or shaper_fit.spectrum_window(kfit(), f)
                d = shaper_fit.damping_detail(f, p, top, win)
                self.assertEqual(d["method"], "model")
                self.assertIs(d["resolved"], True, (f0, z))
                self.assertLessEqual(abs(d["zeta"] / z - 1.), 0.05, (fs, plant, f0, z, d))
                self.assertAlmostEqual(d["raw"], shaper_fit.damping_ratio(f, p, top))
                self.assertEqual(shaper_fit.damping_ratio(f, p, top, win), d["zeta"])
                self.assertAlmostEqual(d["peak_hz"], f0, delta=0.5 * win.df)
                worst = max(worst, abs(d["zeta"] / z - 1.))
                worst_raw = max(worst_raw, d["raw"] / z - 1.)
        return worst, worst_raw

    def test_grid_force_plant(self):
        # 45.5 Hz sits between two bins at this sample rate: the hardest place
        worst, raw = self.grid(3155., "force", (45., 45.5, 60., 72.3, 85., 100.),
                               (0.03, 0.05, 0.08, 0.15))
        self.assertLess(worst, 0.03)
        self.assertGreater(raw, 0.5)             # what 0.40.3 reported

    def test_grid_base_plant_other_sample_rate(self):
        worst, raw = self.grid(3272., "base", (45., 60., 85., 100.),
                               (0.03, 0.05, 0.10, 0.12))
        self.assertLess(worst, 0.03)
        self.assertGreater(raw, 0.5)

    def test_other_sweep_rates(self):
        for rate in (0.5, 2.):                   # the page allows 0.1 to 2 Hz/s
            f, p, top = spectrum(*recording([(60., 0.03, 1.)], hz_per_sec=rate))
            d = shaper_fit.damping_detail(f, p, top, shaper_fit.spectrum_window(kfit(), f))
            self.assertLessEqual(abs(d["zeta"] / 0.03 - 1.), 0.05, (rate, d))

    def test_too_narrow_keeps_the_plain_value_and_says_so(self):
        # own width 2 x 0.012 x 45 = 1.1 Hz against a line of 2.2 Hz
        f, p, top = spectrum(*recording([(45., 0.012, 1.)]))
        win = shaper_fit.spectrum_window(kfit(), f)
        d = shaper_fit.damping_detail(f, p, top, win)
        self.assertIs(d["resolved"], False)
        self.assertEqual(d["zeta"], d["raw"])
        self.assertGreater(d["raw"], 2. * 0.012)     # the plain value is far too high
        self.assertAlmostEqual(d["window_hz"], win.width_hz)
        self.assertEqual(shaper_fit.damping_ratio(f, p, top, win), d["raw"])

    def test_just_wide_enough_is_measured(self):
        # own width 2 x 0.03 x 45 = 2.7 Hz: 1.25 lines
        f, p, top = spectrum(*recording([(45., 0.03, 1.)]))
        d = shaper_fit.damping_detail(f, p, top, shaper_fit.spectrum_window(kfit(), f))
        self.assertIs(d["resolved"], True)
        self.assertGreaterEqual(2. * d["zeta"] * 45., shaper_fit.RESOLVED_MIN * d["window_hz"])

    def test_fallback_constant_never_reads_low(self):
        """When the line cannot be measured: 2.0 bins off in quadrature.
        Less exact, and always on the high side."""
        errs = []
        for f0 in (45., 45.5, 60., 85.):
            for z in (0.05, 0.08, 0.15):
                f, p, top = spectrum(*recording([(f0, z, 1.)]))
                d = shaper_fit.damping_detail(f, p, top, shaper_fit.SpectrumWindow.constant(f))
                self.assertEqual(d["method"], "constant")
                self.assertIs(d["resolved"], True)
                self.assertLess(d["zeta"], d["raw"])
                errs.append(d["zeta"] / z - 1.)
        self.assertGreater(min(errs), -0.01)
        self.assertLess(max(errs), 0.15)

    def test_a_lopsided_peak_is_still_corrected_within_bounds(self):
        """Real peaks often have a shoulder. The result must stay between
        nothing and the plain value, and not fail."""
        f, p, top = spectrum(*recording([(44.7, 0.06, 1.), (40.5, 0.08, 0.45)]))
        d = shaper_fit.damping_detail(f, p, top, shaper_fit.spectrum_window(kfit(), f))
        self.assertIsNotNone(d["raw"])
        self.assertGreater(d["zeta"], 0.3 * d["raw"])
        self.assertLessEqual(d["zeta"], d["raw"])
        self.assertLessEqual(abs(d["peak_hz"] - top), 0.61 * (f[1] - f[0]))


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class InTheFit(unittest.TestCase):
    def test_fit_reports_both_values_and_designs_with_the_corrected_one(self):
        t, xyz = recording([(66., 0.05, 1.)])
        r = shaper_fit.fit(kfit(), kfit().psd(t, xyz), sweep_max=135.,
                           printer_accel=10000.)
        self.assertLessEqual(abs(r["damping"] / 0.05 - 1.), 0.05)
        self.assertGreater(r["damping_raw"], 1.07 * r["damping"])
        self.assertEqual(r["design_damping"], r["damping"])
        self.assertIs(r["damping_detail"]["resolved"], True)
        rec = next(o for o in r["options"] if o["id"] == r["recommend"]["id"])
        cfg = shaper_fit.snippet("x", rec, r["design_damping"])
        self.assertIn("damping_ratio_x: %.3f" % r["damping"], cfg)

    def test_a_given_damping_is_used_as_it_is(self):
        t, xyz = recording([(66., 0.05, 1.)])
        r = shaper_fit.fit(kfit(), kfit().psd(t, xyz), sweep_max=135., damping=0.1)
        self.assertEqual(r["damping"], 0.1)
        self.assertIsNone(r["damping_raw"])
        self.assertIsNone(r["damping_detail"])


if __name__ == "__main__":
    unittest.main()
