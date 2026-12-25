"""0.44.0, finding 12 and H5: no recommended shaper when the only main peak
is the bump at the end of the sweep (the resonance is above it), or when the
recording shows no usable signal. Through the installed firmware's own
spectrum and fitting code (stock Klipper)."""
import os
import unittest

import numpy as np

from motioncal.analysis import shaper_fit
from motioncal import shaper_pick

KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
HAVE = os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                   "shaper_calibrate.py"))
FS = 3200.


def recording(modes, fmax=135., fmin=5., noise=150., drive=True, seed=1):
    """A pulse test (square wave, amplitude 60 mm/s^2 per Hz, 1 Hz/s) through
    damped modes (Hz, damping, share); the rest follows rigidly."""
    n = int((fmax - fmin) * FS)
    t = np.arange(n) / FS
    f = fmin + t
    a = 60. * f * np.sign(np.sin(2 * np.pi * (fmin * t + 0.5 * t * t)))
    if not drive:
        a = np.zeros(n)
    fr = np.fft.rfftfreq(n, 1. / FS)
    s = 2j * np.pi * fr
    h = np.full(len(fr), 1. - sum(g for _f, _z, g in modes), complex)
    for f0, z, g in modes:
        w = 2 * np.pi * f0
        h += g * (2 * z * w * s + w * w) / (s * s + 2 * z * w * s + w * w)
    y = np.fft.irfft(np.fft.rfft(a) * h, n)
    rng = np.random.default_rng(seed)
    xyz = np.zeros((n, 3))
    xyz[:, 0] = y
    xyz[:, 2] = 9810.
    xyz += rng.normal(0., noise, xyz.shape)
    return 1000. + t, xyz


@unittest.skipUnless(HAVE, "stock Klipper not here")
class AboveTheSweep(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kfit = shaper_fit.KlipperFit(KLIPPER)

    def fit(self, modes, fmax=135., **kw):
        t, xyz = recording(modes, fmax=fmax, **kw)
        cd = self.kfit.psd_of(shaper_fit.table(t, xyz))
        return shaper_fit.fit(self.kfit, cd, sweep_max=fmax, scv=5.)

    def assert_none(self, r, kind):
        rr = r["recommend"]
        self.assertEqual(rr.get("no_recommendation"), kind)
        self.assertTrue(r.get("untrusted"))
        self.assertIsNone(r["design_damping"])
        self.assertFalse(any(o.get("role") == "recommended"
                             for o in r["options"]))
        self.assertIsNone(rr.get("robust_id"))

    def test_resonance_above_the_default_sweep(self):
        for f0 in (170., 220.):
            r = self.fit([(f0, .05, .5)])
            self.assert_none(r, "above_sweep")
            self.assertIsNone(r["damping"])
            self.assertIn("higher top frequency", r["untrusted"])

    def test_other_sweep_tops(self):
        for f0, top in ((160., 120.), (200., 150.), (250., 180.)):
            r = self.fit([(f0, .05, .5)], fmax=top)
            self.assert_none(r, "above_sweep")

    def test_nothing_but_noise(self):
        r = self.fit([], drive=False)
        self.assert_none(r, "no_signal")

    def test_all_zeros(self):
        t, xyz = recording([], drive=False, noise=0.)
        xyz[:, 2] = 0.
        cd = self.kfit.psd_of(shaper_fit.table(t, xyz))
        r = shaper_fit.fit(self.kfit, cd, sweep_max=135., scv=5.)
        self.assert_none(r, "no_signal")

    def test_a_real_resonance_keeps_its_recommendation(self):
        for f0 in (50., 125.):
            r = self.fit([(f0, .05, .5)])
            self.assertNotIn("no_recommendation", r["recommend"])
            self.assertFalse(r.get("untrusted"))
            row = shaper_pick.recommended_row(r)
            self.assertEqual(row["role"], "recommended")
            self.assertIsNotNone(r["damping"])


if __name__ == "__main__":
    unittest.main()
