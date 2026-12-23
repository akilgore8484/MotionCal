"""Belt labels and spectra follow Wobblescope: A = +X-Y, B = +X+Y, summed PSD."""
import json, os, tempfile, unittest
import numpy as np
from motioncal import runs


class BeltLabels(unittest.TestCase):
    def test_labels_and_directional(self):
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, runs.RAW))
        rate, n = 3200., 64000
        t = np.arange(n) / rate
        rng = np.random.default_rng(1)
        for axis, amp in (("a", 1.0), ("b", 3.0)):      # file b (+X-Y) is stronger
            x = amp * np.sin(2 * np.pi * 60 * t) + .01 * rng.standard_normal(n)
            y = (x if axis == "a" else -x)
            xyz = np.stack([x, y, .01 * rng.standard_normal(n)], 1)
            runs.save_npz(os.path.join(d, runs.RAW, "shaper_%s_chip.npz" % axis),
                          {"t": t, "xyz": xyz},
                          {"chip": "chip", "axis": axis, "fmin": 5., "fmax": 135.})
        r = runs.analyze_belts(d, {})["chip"]
        self.assertEqual(r["labels"], {"a": "+X-Y", "b": "+X+Y"})
        self.assertGreater(max(r["psd_a"]), 5 * max(r["psd_b"]))   # A is the +X-Y file
        self.assertGreater(r["similarity"], .99)
        self.assertGreater(r["directional"]["similarity"], .99)
        json.dumps(r, default=runs._json_default)


if __name__ == "__main__":
    unittest.main()
