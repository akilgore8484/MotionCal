"""0.44.0, finding 39: the two rules that move the recommendation off the
list's own choice (the stand-in for the main peak, and "needlessly soft")
may move it only to a fit that leaves no more ringing after a corner over
all resonances, by MotionCal's own estimate. Two-resonance plants through
the real fit on stock Klipper (reviewer H's cases)."""
import os
import unittest

from motioncal.analysis import shaper_fit

from test_0440_C_shaper_end import HAVE, KLIPPER, recording


@unittest.skipUnless(HAVE, "stock Klipper not here")
class Guard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kfit = shaper_fit.KlipperFit(KLIPPER)

    def fit(self, modes):
        t, xyz = recording(modes)
        cd = self.kfit.psd_of(shaper_fit.table(t, xyz))
        r = shaper_fit.fit(self.kfit, cd, sweep_max=135., scv=5.)
        return r, shaper_fit.recommended_row(r), r["recommend"]

    def test_no_move_to_a_fit_that_leaves_more(self):
        # 0.43.1 moved these to 3HUMP_EI 135.6, 3HUMP_EI 103.4 (needlessly
        # soft), 3HUMP_EI 128.6 (needlessly soft) and EI 93.6
        for modes, want in (
                ([(60., .03, .3), (95., .03, .3)], ("mzv", 62.0)),
                ([(28., .048, .16), (52., .052, .30)], ("ei", 44.4)),
                ([(42., .03, .25), (70., .047, .34)], ("mzv", 43.8)),
                ([(66., .022, .35), (106., .023, .36)], ("mzv", 69.4))):
            r, row, rr = self.fit(modes)
            self.assertEqual((row["shaper"], row["freq"]), want, modes)
            self.assertIsNone((rr.get("peak") or {}).get("moved_from"), modes)
            self.assertNotIn("traded", rr, modes)

    def test_a_move_that_leaves_less_is_still_made(self):
        for modes in ([(59., .070, .21), (82., .068, .27)],
                      [(41., .053, .26), (94., .074, .16)]):
            r, row, rr = self.fit(modes)
            mv = (rr.get("peak") or {}).get("moved_from")
            self.assertIsNotNone(mv, modes)
            ring = r["ringing"]["peaks"]
            left = lambda name, f: shaper_fit.left_after_corner(
                shaper_fit.left_at_each(self.kfit, name, f,
                                        r["design_damping"], ring), ring)
            self.assertLessEqual(round(left(row["shaper"], row["freq"]), 1),
                                 round(left(mv["shaper"], mv["freq"]), 1))


if __name__ == "__main__":
    unittest.main()
