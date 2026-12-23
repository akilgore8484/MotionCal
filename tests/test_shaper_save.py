"""The record behind "saved": what was asked, what the printer reported."""
import os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import shaper_save as ss


class Differences(unittest.TestCase):
    want = ss.asked({"X": ("mzv", 62.04, 0.099), "Y": ("3HUMP_EI", 103.8, None)})

    def test_asked_is_normalised(self):
        self.assertEqual(self.want["x"], {"type": "mzv", "freq": 62.0, "damping": 0.099})
        self.assertEqual(self.want["y"], {"type": "3hump_ei", "freq": 103.8, "damping": None})

    def test_same(self):
        now = {"x": {"type": "mzv", "freq": 62.0, "damping": 0.099},
               "y": {"type": "3hump_ei", "freq": 103.8, "damping": 0.127}}
        self.assertEqual(ss.differences(self.want, now), [])

    def test_the_case_from_the_test_printer(self):
        # asked Y 3HUMP_EI 103.8, printer.cfg ended up with MZV 63.8
        now = {"x": {"type": "mzv", "freq": 62.0, "damping": 0.099},
               "y": {"type": "mzv", "freq": 63.8, "damping": 0.127}}
        d = ss.differences(self.want, now)
        self.assertEqual(len(d), 1)
        self.assertIn("Y: asked for 3HUMP_EI 103.8 Hz", d[0])
        self.assertIn("MZV 63.8 Hz", d[0])

    def test_frequency_damping_and_off(self):
        self.assertTrue(ss.differences(self.want, {"x": {"type": "mzv", "freq": 62.2, "damping": 0.099},
                                                   "y": {"type": "3hump_ei", "freq": 103.8}}))
        self.assertTrue(ss.differences(self.want, {"x": {"type": "mzv", "freq": 62.0, "damping": 0.1},
                                                   "y": {"type": "3hump_ei", "freq": 103.8}}))
        self.assertEqual(len(ss.differences(self.want, {"x": None, "y": None})), 2)
        self.assertEqual(len(ss.differences(self.want, {})), 2)

    def test_an_axis_not_asked_about_is_not_judged(self):
        want = ss.asked({"Y": ("ei", 50.0, None)})
        self.assertEqual(ss.differences(want, {"x": None, "y": {"type": "ei", "freq": 50.0}}), [])


class Record(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); ss._cache.clear()
        self.want = ss.asked({"Y": ("3hump_ei", 103.8, 0.127)})

    def test_saved_only_after_the_printer_reports_it(self):
        rec = ss.begin(self.d, "r1", self.want, True, {"y": {"type": "mzv", "freq": 63.8}})
        self.assertEqual(rec["state"], ss.APPLYING)
        rec = ss.finish(self.d, rec, ss.SAVING)
        ss._cache.clear()                               # Klipper restarted: memory is gone
        rec = ss.after_restart(self.d, {"y": {"type": "3hump_ei", "freq": 103.8, "damping": 0.127}})
        self.assertEqual(rec["state"], ss.SAVED)
        self.assertEqual(rec["req"], "r1")
        ss._cache.clear()
        self.assertEqual(ss.load(self.d)["state"], ss.SAVED)

    def test_restart_with_another_setting_is_reported(self):
        rec = ss.finish(self.d, ss.begin(self.d, "r2", self.want, True, {}), ss.SAVING)
        ss._cache.clear()
        rec = ss.after_restart(self.d, {"y": {"type": "mzv", "freq": 63.8, "damping": 0.127}})
        self.assertEqual(rec["state"], ss.DIFFERS)
        self.assertIn("asked for 3HUMP_EI 103.8 Hz", rec["problems"][0])

    def test_a_later_restart_does_not_rejudge(self):
        rec = ss.finish(self.d, ss.begin(self.d, "r3", self.want, False, {}), ss.APPLIED)
        ss._cache.clear()
        self.assertEqual(ss.after_restart(self.d, {"y": {"type": "mzv", "freq": 63.8}})["state"], ss.APPLIED)
        rec = ss.finish(self.d, ss.begin(self.d, "r4", self.want, True, {}), ss.SAVING)
        ss.after_restart(self.d, {"y": {"type": "3hump_ei", "freq": 103.8}})
        self.assertEqual(ss.after_restart(self.d, {"y": {"type": "zv", "freq": 40.0}})["state"], ss.SAVED)

    def test_no_record_and_broken_file(self):
        self.assertIsNone(ss.load(self.d)); self.assertIsNone(ss.after_restart(self.d, {}))
        ss._cache.clear()
        open(ss.path(self.d), "w").write("{not json")
        self.assertIsNone(ss.load(self.d))


class Configured(unittest.TestCase):
    def test_plain(self):
        c = ss.configured({"input_shaper": {"shaper_type_x": "mzv", "shaper_freq_x": "62.0", "damping_ratio_x": "0.099",
                                            "shaper_type_y": "3hump_ei", "shaper_freq_y": "103.8"}})
        self.assertEqual(c["x"], {"type": "mzv", "freq": 62.0, "damping": 0.099})
        self.assertEqual(c["y"], {"type": "3hump_ei", "freq": 103.8, "damping": None})

    def test_kalico_smoother_and_shared_type(self):
        c = ss.configured({"input_shaper": {"shaper_type_x": "smooth_ei", "smoother_freq_x": "67.2", "shaper_freq_x": "40",
                                            "shaper_type": "mzv", "shaper_freq_y": "51.4"}}, smooth=("smooth_ei",))
        self.assertEqual((c["x"]["type"], c["x"]["freq"]), ("smooth_ei", 67.2))
        self.assertEqual((c["y"]["type"], c["y"]["freq"]), ("mzv", 51.4))

    def test_none(self):
        self.assertEqual(ss.configured({}), {})
        self.assertEqual(ss.configured({"input_shaper": {}}), {"x": None, "y": None})


if __name__ == "__main__":
    unittest.main()
