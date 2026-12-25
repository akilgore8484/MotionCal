"""0.44.0, finding 45 (and H.md 4): a row "What SHAPER_CALIBRATE would pick",
worked out exactly as the firmware's own command does, and the firmware's
pick with the measured damping no longer called its "choice"."""
import importlib.util
import os
import sys
import unittest

from motioncal.analysis import shaper_fit

from test_0440_C_shaper_end import HAVE, KLIPPER, recording


def stock_module():
    """Stock Klipper's shaper_calibrate, loaded on its own (not the copy
    MotionCal works with), with its shaper_defs beside it."""
    extras = os.path.join(KLIPPER, "klippy", "extras")
    sys.path.insert(0, extras)
    before = set(sys.modules)
    try:
        spec = importlib.util.spec_from_file_location(
            "stock_shaper_calibrate_0440", os.path.join(extras,
                                                        "shaper_calibrate.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(extras)
        for k in set(sys.modules) - before:     # leave no stock modules behind
            del sys.modules[k]
    return mod


@unittest.skipUnless(HAVE, "stock Klipper not here")
class Stock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kfit = shaper_fit.KlipperFit(KLIPPER)
        cls.mod = stock_module()

    def test_same_pick_as_the_firmware_itself(self):
        for modes in ([(50., .10, .5)], [(50., .04, .5)], [(80., .06, .5)],
                      [(35., .03, .5)], [(45., .05, .3), (78., .05, .3)]):
            t, xyz = recording(modes)
            data = shaper_fit.table(t, xyz)
            helper = self.mod.ShaperCalibrate(printer=None)
            cd = helper.process_accelerometer_data("x", data)
            cd.normalize_to_frequencies()
            best, _all = helper.find_best_shaper(cd, scv=5., max_freq=1.5 * 135.)
            r = shaper_fit.fit(self.kfit, self.kfit.psd_of(data),
                               sweep_max=135., scv=5.)
            sp = r["recommend"]["stock_pick"]
            self.assertEqual((sp["shaper"], sp["freq"]),
                             (best.name, round(float(best.freq), 1)), modes)
            row = next(o for o in r["options"] if o["id"] == sp["id"])
            self.assertTrue([x for x in [row["label"]] + row["also"]
                             if x.startswith(shaper_fit.STOCK_LABEL)])
            self.assertAlmostEqual(row["vibrations_pct"],
                                   round(100. * float(best.vibrs), 2), places=2)
            self.assertAlmostEqual(row["smoothing"],
                                   round(float(best.smoothing), 4), places=4)

    def test_no_row_is_called_the_firmwares_choice(self):
        t, xyz = recording([(50., .04, .5)])
        r = shaper_fit.fit(self.kfit, self.kfit.psd_of(shaper_fit.table(t, xyz)),
                           sweep_max=135., scv=5.)
        labels = [o["label"] for o in r["options"]] + [
            a for o in r["options"] for a in o["also"]]
        self.assertFalse([x for x in labels if "choice)" in x], labels)
        self.assertTrue([x for x in labels if "with the measured damping" in x])


    def test_max_smoothing_as_the_command_uses_it(self):
        """R3 5: with [resonance_tester] max_smoothing known, the row is
        found with it; unknown: the label says none was set."""
        t, xyz = recording([(35., .03, .5)])
        data = shaper_fit.table(t, xyz)
        helper = self.mod.ShaperCalibrate(printer=None)
        cd = helper.process_accelerometer_data("x", data)
        cd.normalize_to_frequencies()
        best, _all = helper.find_best_shaper(cd, scv=5., max_freq=1.5 * 135.,
                                             max_smoothing=0.1)
        r = shaper_fit.fit(self.kfit, self.kfit.psd_of(data), sweep_max=135.,
                           scv=5., stock_smoothing=0.1)
        sp = r["recommend"]["stock_pick"]
        self.assertEqual((sp["shaper"], sp["freq"]),
                         (best.name, round(float(best.freq), 1)))
        row = next(o for o in r["options"] if o["id"] == sp["id"])
        self.assertIn(shaper_fit.STOCK_LABEL, [row["label"]] + row["also"])
        r = shaper_fit.fit(self.kfit, self.kfit.psd_of(data), sweep_max=135., scv=5.)
        row = next(o for o in r["options"] if o["id"] == r["recommend"]["stock_pick"]["id"])
        self.assertIn(shaper_fit.STOCK_LABEL + " (no max_smoothing set)",
                      [row["label"]] + row["also"])


if __name__ == "__main__":
    unittest.main()
