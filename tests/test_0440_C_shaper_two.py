"""0.44.0, finding 51: with two sensors on one axis the small-peak rule stays,
each left-out peak is listed with its weight, and each sensor's own figure
(with all its resonances) is shown beside the combined one.

KlipperFit keeps the firmware modules of the first tree it loads in a process
(a real analysis loads one tree per process), and other tests load stock
Klipper first, so the check runs in a process of its own."""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KALICO = os.environ.get("KALICO_BE", "/tmp/kalico_src/be")
HAVE = os.path.exists(os.path.join(KALICO, "klippy", "extras",
                                   "shaper_calibrate.py"))


def check():
    sys.path.insert(0, ROOT)
    sys.path.insert(0, HERE)
    from motioncal.analysis import shaper_fit
    from test_0440_C_shaper_end import recording
    kfit = shaper_fit.KlipperFit(KALICO)

    def sensor(chip, modes, seed):
        t, xyz = recording(modes, seed=seed)
        cd = kfit.psd_of(shaper_fit.table(t, xyz))
        return {"chip": chip, "cd": cd,
                "fit": shaper_fit.fit(kfit, cd, sweep_max=135., scv=5.)}

    base = [(45., .05, .5), (105., .05, .12)]
    a = sensor("adxl345", base, 1)
    b = sensor("beacon", base + [(25.6, .05, .10)], 2)
    small = [p for p in b["fit"]["ringing"]["peaks"] if p["freq"] < 30]
    assert small, b["fit"]["ringing"]["peaks"]
    r = shaper_fit.combine(kfit, [a, b], scv=5., current={
        "shaper": "smooth_2hump_ei", "freq": 45.3, "damping": None})
    one = r.get("seen_by_one") or []
    assert [p["chip"] for p in one] == ["beacon"], one
    assert one[0]["weight"] > 0.
    assert "Left out of the combined figures" in r["seen_by_one_text"]
    assert "beacon" in r["seen_by_one_text"]
    cur = r["current"]
    assert len(cur["own_corners"]) == 2
    # the beacon's own figure, with the peak, is the larger one
    assert cur["own_corners"][1] > cur["after_corners"][1], cur
    assert cur["own_corners"][0] == cur["after_corners"][0], cur
    for o in r["options"]:
        if "after_corners" in o:
            assert "own_corners" in o, o
    print("OK")


@unittest.skipUnless(HAVE, "Kalico bleeding edge not here")
class TwoSensors(unittest.TestCase):
    def test_left_out_peak_and_each_sensors_own_figure(self):
        p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__),
                            "--child"], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True,
                           timeout=600)
        self.assertEqual(p.returncode, 0, p.stderr[-3000:])
        self.assertIn("OK", p.stdout)


if __name__ == "__main__":
    if "--child" in sys.argv:
        check()
    else:
        unittest.main()
