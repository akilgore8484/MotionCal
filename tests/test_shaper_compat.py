"""The shaper analysis must work with the three shapes of Klipper's shaper code:
mainline, Kalico, and Kalico's bleeding edge (smooth shapers). The stand-ins
below copy only the *interfaces*; their numbers are made up."""
import collections
import sys
import types
import unittest

import numpy as np

from motioncal.analysis import shaper_fit

Cfg = collections.namedtuple("Cfg", ("name", "init_func", "min_freq"))


class Data:
    def __init__(self):
        self.freq_bins = np.arange(0., 200., 1.)
        self.psd_sum = np.exp(-((self.freq_bins - 60.) / 6.) ** 2) + 1e-4
        self.psd_x = self.psd_y = self.psd_z = self.psd_sum / 3.
    def set_numpy(self, n): pass
    def normalize_to_frequencies(self): pass


def result(tup, name, f, bins):
    vib = abs(f - 60.) / 100. + (0.05 if "zv" == name else 0.01)
    kw = dict(name=name, freq=f, vals=np.ones(len(bins)) * .1, vibrs=vib,
              smoothing=3. / f, score=vib + 3. / f, max_accel=200. * f)
    if "freq_bins" in tup._fields:
        kw["freq_bins"] = bins
    return tup(**kw)


def freqs(shaper_freqs):
    if isinstance(shaper_freqs, tuple):
        return np.arange(30., shaper_freqs[1], 5.)
    return np.array(shaper_freqs)


def make(flavour):
    """A fake KlipperFit wired to interface stand-ins of one flavour."""
    defs = types.SimpleNamespace(DEFAULT_DAMPING_RATIO=0.1)
    names = ("zv", "mzv", "ei", "2hump_ei", "3hump_ei")
    defs.INPUT_SHAPERS = [Cfg(n, lambda f, d: ([1.], [0.]), 20.) for n in names]
    mod = types.SimpleNamespace(MIN_FREQ=5., MAX_FREQ=200., MAX_SHAPER_FREQ=150.,
                                TEST_DAMPING_RATIOS=[0.075, 0.1, 0.15])
    calls = []
    if flavour == "klipper":
        fields = ("name", "freq", "freq_bins", "vals", "vibrs", "smoothing",
                  "score", "max_accel")
        mod.CalibrationResult = collections.namedtuple("R", fields)
        defs.get_shaper_cfg = lambda n: next((c for c in defs.INPUT_SHAPERS if c.name == n), None)
        defs.init_shaper = lambda n, f, d: ([1.], [0.])

        class Cal:
            def calc_freq_response(self, name, raw_values): calls.append("psd2"); return Data()
            def fit_shaper(self, shaper_name, calibration_data, shaper_freqs, damping_ratio,
                           scv, max_smoothing, max_vibrations, test_damping_ratios, max_freq):
                rs = [result(mod.CalibrationResult, shaper_name, f, calibration_data.freq_bins)
                      for f in freqs(shaper_freqs)[::-1]]
                return [min(rs, key=lambda r: r.score)] + rs
            def _estimate_shaper(self, shaper, dr, fr): calls.append("own"); return np.full(len(fr), dr)
    else:
        Real = mod.CalibrationResult = collections.namedtuple(
            "R", ("name", "freq", "vals", "vibrs", "smoothing", "score", "max_accel"))
        smooth = flavour == "kalico-smooth"
        if smooth:
            defs.INPUT_SMOOTHERS = [Cfg(n, lambda f, d: ([1.], 1. / f), 18.)
                                    for n in ("smooth_mzv", "smooth_ei")]
            mod.estimate_shaper = lambda n, s, dr, fr: (calls.append("mod"), np.full(len(fr), dr))[1]
            mod.estimate_smoother = lambda n, s, dr, fr: (calls.append("smo"), np.full(len(fr), 2 * dr))[1]

        def body(self, cfg, cd, sf):
            # as Kalico: results are built one by one, only the pick comes back
            rs = [mod.CalibrationResult(**result(Real, cfg.name, f, cd.freq_bins)._asdict())
                  for f in freqs(sf)[::-1]]
            return min(rs, key=lambda r: r.score)

        class Cal:
            def calc_freq_response(self, raw_values): calls.append("psd1"); return Data()
            def _estimate_shaper(self, shaper, dr, fr): calls.append("own"); return np.full(len(fr), dr)
            def _get_shaper_smoothing(self, *a, **k): return 0.
            def _get_smoother_smoothing(self, *a, **k): return 0.
            if smooth:
                def fit_shaper(self, shaper_cfg, calibration_data, shaper_freqs, damping_ratio, scv,
                               max_smoothing, test_damping_ratios, max_freq, estimate_shaper,
                               get_shaper_smoothing):
                    calls.append(("fns", shaper_cfg.name, estimate_shaper is mod.estimate_smoother))
                    return body(self, shaper_cfg, calibration_data, shaper_freqs)
            else:
                def fit_shaper(self, shaper_cfg, calibration_data, shaper_freqs, damping_ratio, scv,
                               max_smoothing, test_damping_ratios, max_freq):
                    return body(self, shaper_cfg, calibration_data, shaper_freqs)
        if smooth:
            del Cal._estimate_shaper

    def find_best_shaper(self, calibration_data, shapers=None, damping_ratio=None, scv=None,
                         shaper_freqs=None, max_smoothing=None, test_damping_ratios=None,
                         max_freq=None, logger=None):
        picks = []
        for c in list(getattr(defs, "INPUT_SMOOTHERS", [])) + defs.INPUT_SHAPERS:
            if c.name not in shapers:
                continue
            k = shaper_fit.KlipperFit._fit_args(kf, c.name, calibration_data, shaper_freqs,
                                                damping_ratio, scv, max_freq)
            r = self.fit_shaper(*k)
            picks.append(r if kf.by_cfg else r[0])
        return min(picks, key=lambda r: r.score), picks
    Cal.find_best_shaper = find_best_shaper
    kf = shaper_fit.KlipperFit.__new__(shaper_fit.KlipperFit)
    kf.defs, kf.cal_mod, kf.cal = defs, mod, Cal()
    import inspect
    kf._fit_params = list(inspect.signature(kf.cal.fit_shaper).parameters)
    kf._psd_named = len(inspect.signature(kf.cal.calc_freq_response).parameters) >= 2
    kf.by_cfg = "shaper_name" not in kf._fit_params
    kf.shapers = {c.name: c for c in defs.INPUT_SHAPERS}
    kf.smoothers = {c.name: c for c in getattr(defs, "INPUT_SMOOTHERS", [])}
    return kf, calls


class Compat(unittest.TestCase):
    def run_all(self, flavour):
        kf, calls = make(flavour)
        self.assertEqual(kf.flavour(), flavour)
        cd = kf.psd(np.arange(10.), np.zeros((10, 3)))
        r = shaper_fit.fit(kf, cd, sweep_max=135., printer_accel=12000.)
        cur = shaper_fit.score_shaper(kf, cd, "mzv", 55., 0.05, 5., r["max_freq"])
        resp = shaper_fit.response(kf, r["recommended"]["shaper"], r["recommended"]["freq"], r["freqs"])
        return kf, calls, r, cur, resp

    def test_mainline(self):
        kf, calls, r, cur, resp = self.run_all("klipper")
        self.assertIn("psd2", calls)                       # calc_freq_response(name, data)
        self.assertEqual(sorted(r["curves"]), sorted(shaper_fit.WOBBLE_SHAPERS))
        self.assertEqual(len(r["curves"]["mzv"]), 24)      # every frequency tried, not just the pick
        self.assertEqual(cur["freq"], 55.)
        self.assertEqual(len(cur["response_freqs"]), len(cur["response"]))
        self.assertEqual(len(resp), len(r["freqs"]))
        self.assertIn("own", calls)

    def test_kalico(self):
        kf, calls, r, cur, resp = self.run_all("kalico")
        self.assertIn("psd1", calls)                       # calc_freq_response(data)
        self.assertEqual(len(r["curves"]["mzv"]), 24)      # collected although only the pick is returned
        self.assertEqual(cur["freq"], 55.)
        self.assertEqual(len(cur["response_freqs"]), len(cur["response"]))
        self.assertTrue(r["options"])
        self.assertIs(kf.cal_mod.CalibrationResult.__name__, "R")   # put back after the scan

    def test_kalico_smooth(self):
        kf, calls, r, cur, resp = self.run_all("kalico-smooth")
        self.assertIn("smooth_mzv", r["curves"])
        self.assertIn("mzv", r["curves"])
        self.assertIn(("fns", "smooth_mzv", True), calls)  # smoothers get the smoother estimate
        self.assertIn(("fns", "mzv", False), calls)
        self.assertEqual(r["fitted_by"], "kalico-smooth")
        s = shaper_fit.response(kf, "smooth_ei", 60., r["freqs"])
        self.assertAlmostEqual(float(s.max()), 0.3)        # estimate_smoother, worst damping
        d = shaper_fit.response(kf, "ei", 60., r["freqs"])
        self.assertAlmostEqual(float(d.max()), 0.15)       # module-level estimate_shaper
        self.assertEqual(shaper_fit.snippet("x", {"shaper": "smooth_ei", "freq": 61.}, 0.05).split("\n")[2],
                         "smoother_freq_x: 61.0")
        self.assertEqual(shaper_fit.snippet("x", {"shaper": "ei", "freq": 61.}, 0.05).split("\n")[2],
                         "shaper_freq_x: 61.0")

    def test_unknown_interface_says_so(self):
        kf, calls = make("kalico")
        kf._fit_params = kf._fit_params + ["something_new"]
        with self.assertRaises(shaper_fit.CompatError):
            kf._fit_args("mzv", None, [50.], None, 5., 200.)


class Kinematics(unittest.TestCase):
    def test_corexy_names(self):
        from motioncal.kinematics import is_corexy
        from motioncal.analysis import vibrations
        for k in ("corexy", "limited_corexy", "Limited_CoreXY "):
            self.assertTrue(is_corexy(k), k)
        for k in ("cartesian", "limited_cartesian", "hybrid_corexy", "corexz", "", None):
            self.assertFalse(is_corexy(k), k)
        self.assertEqual(vibrations.motor_angles("limited_corexy"), {"a": 45.0, "b": 135.0})
        self.assertEqual(vibrations.motor_angles("corexy"), {"a": 45.0, "b": 135.0})
        self.assertEqual(vibrations.motor_angles("cartesian"), {"x": 0.0, "y": 90.0})
        self.assertAlmostEqual(vibrations.motor_speed_factor("limited_corexy", 45., "a"), 2 ** .5)


class AxisLimits(unittest.TestCase):
    """Per-axis acceleration limits of Kalico's limited_* kinematics."""
    def test_limited_corexy(self):
        from motioncal import kinematics
        class Kin: max_x_accel = 20000.; max_y_accel = 10000.; max_z_accel = 400.
        k = Kin()
        saved, back = kinematics.lift_axis_limits(k, 10125.)
        # the diagonal gets 1/(1/(sqrt2*Mx)+1/(sqrt2*My)); it must reach the sweep's need
        diag = 1. / ((0.5 ** .5) / k.max_x_accel + (0.5 ** .5) / k.max_y_accel)
        self.assertGreaterEqual(diag, 10125.)
        self.assertEqual(k.max_x_accel, 20000.)            # already enough: untouched
        self.assertEqual(saved, {"max_y_accel": 10000.})
        self.assertEqual(k.max_z_accel, 400.)
        back()
        self.assertEqual((k.max_x_accel, k.max_y_accel), (20000., 10000.))

    def test_limited_cartesian_and_plain(self):
        from motioncal import kinematics
        class Kin: max_accels = [5000., 3000., 100.]
        k = Kin(); saved, back = kinematics.lift_axis_limits(k, 8100.)
        self.assertEqual(k.max_accels[2], 100.)
        self.assertTrue(min(k.max_accels[:2]) >= 8100. * 1.4)
        back(); self.assertEqual(k.max_accels, [5000., 3000., 100.])
        class Plain: pass
        saved, back = kinematics.lift_axis_limits(Plain(), 8100.)
        self.assertEqual(saved, {}); back()

    def test_slow_sweep_note(self):
        from motioncal import runs
        self.assertIsNone(runs.slow_sweep({"plan": {"duration_s": 130.0}}))
        self.assertIsNone(runs.slow_sweep({"plan": {"duration_s": 130.0, "took_s": 130.0, "slow": False}}))
        w = runs.slow_sweep({"fmin": 5., "fmax": 135., "plan": {"duration_s": 130.0, "took_s": 130.17, "slow": True}})
        self.assertIn("130.17 s, planned 130.00 s", w)
