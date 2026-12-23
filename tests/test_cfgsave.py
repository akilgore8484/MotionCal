"""0.30.1: saving driver and limit settings, switching TMC autotune off."""
import os
import shutil
import tempfile
import unittest

from motioncal import cfgsave


class Files(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.d, "parts"))
        self.w("printer.cfg", "[printer]\nkinematics: corexy\n[include parts/*.cfg]\n"
               "[include missing.cfg]\n#*# <---------------------- SAVE_CONFIG\n"
               "#*# [autotune_tmc stepper_x]\n#*# motor: x\n")
        self.w("parts/a.cfg", "# motors\n[autotune_tmc  stepper_x]\nmotor: ldo\n"
               "tuning_goal: auto\n\n\n[gcode_macro KEEP]\ngcode:\n  M117 hi\n")
        self.w("parts/b.cfg", "[include a.cfg]\n[tmc2240 stepper_y]\ndriver_TOFF: 4 # mine\n")

    def tearDown(self):
        shutil.rmtree(self.d)

    def w(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def r(self, name):
        with open(os.path.join(self.d, name)) as f:
            return f.read()

    def test_includes_followed_once_in_order(self):
        files = [os.path.relpath(p, self.d) for p in
                 cfgsave.config_files(os.path.join(self.d, "printer.cfg"))]
        self.assertEqual(files, ["printer.cfg", "parts/a.cfg", "parts/b.cfg"])

    def test_section_found_not_in_autosave_block(self):
        files = cfgsave.config_files(os.path.join(self.d, "printer.cfg"))
        hits = cfgsave.find_section(files, "autotune_tmc stepper_x")
        self.assertEqual(len(hits), 1)
        path, first, end = hits[0]
        self.assertTrue(path.endswith("a.cfg"))
        self.assertEqual((first, end), (1, 6))

    def test_comment_out_keeps_the_rest_and_backs_up(self):
        files = cfgsave.config_files(os.path.join(self.d, "printer.cfg"))
        path, first, end = cfgsave.find_section(files, "autotune_tmc stepper_x")[0]
        bdir = os.path.join(self.d, "backups")
        backup = cfgsave.comment_out(path, first, end, bdir)
        txt = self.r("parts/a.cfg")
        self.assertIn(cfgsave.OFF_MARK + "[autotune_tmc  stepper_x]", txt)
        self.assertIn(cfgsave.OFF_MARK + "tuning_goal: auto", txt)
        self.assertIn("\n[gcode_macro KEEP]\ngcode:\n  M117 hi\n", txt)
        self.assertIn("\n\n\n[gcode_macro", txt)        # blank lines untouched
        self.assertEqual(open(backup).read().count("[autotune_tmc"), 1)
        self.assertNotIn(cfgsave.OFF_MARK, open(backup).read())
        # now gone for Klipper and for a second search
        self.assertEqual(cfgsave.find_section(files, "autotune_tmc stepper_x"), [])
        # a second backup the same second gets its own name
        b2 = cfgsave.comment_out(path, 0, 1, bdir)
        self.assertNotEqual(b2, backup)


class Values(unittest.TestCase):
    def test_chopper_rules(self):
        cfgsave.check_chopper(3, 5, 2)
        for bad in ((0, 5, 2), (16, 0, 0), (3, 8, 2), (3, 7, 16), (3, 7, 15)):
            with self.assertRaises(ValueError):
                cfgsave.check_chopper(*bad)

    def test_plan_keeps_what_autotune_set(self):
        sec = {"driver_toff": 3, "driver_hstrt": 5, "driver_hend": 2,
               "driver_tbl": 2, "driver_tpfd": 4, "run_current": 1.4}
        live = {"toff": 5, "hstrt": 1, "hend": 9, "tbl": 1, "tpfd": 4}
        ch = cfgsave.autotune_changes(sec, live)
        self.assertEqual([c["field"] for c in ch], ["hend", "hstrt", "tbl", "toff"])
        tuned = {"toff": 4, "hstrt": 2, "hend": 3}
        self.assertEqual(cfgsave.driver_plan(sec, live, tuned, True),
                         {"driver_tbl": 1, "driver_toff": 4, "driver_hstrt": 2,
                          "driver_hend": 3})
        self.assertEqual(cfgsave.driver_plan(sec, live, tuned, False),
                         {"driver_toff": 4, "driver_hstrt": 2, "driver_hend": 3})

    def test_differences(self):
        want = {"tmc2240 stepper_x": {"driver_toff": 4}, "printer": {"max_accel": 7500}}
        self.assertEqual(cfgsave.differences(
            want, {"tmc2240 stepper_x": {"driver_toff": 4},
                   "printer": {"max_accel": 7500.0}}), [])
        bad = cfgsave.differences(want, {"tmc2240 stepper_x": {"driver_toff": 5}})
        self.assertEqual(len(bad), 2)
        self.assertIn("asked for 4, the printer has 5", bad[0] + bad[1])

    def test_record_round_trip(self):
        d = tempfile.mkdtemp()
        try:
            rec = cfgsave.begin(d, "limits", "r1", {"printer": {"max_accel": 7000}},
                                True, "max_accel 7000")
            self.assertEqual(cfgsave.load(d)["state"], cfgsave.APPLYING)
            cfgsave.finish(d, rec, cfgsave.SAVING, backup="x")
            r = cfgsave.load(d)
            self.assertEqual((r["state"], r["req"], r["backup"]), (cfgsave.SAVING, "r1", "x"))
        finally:
            shutil.rmtree(d)



class Queue(unittest.TestCase):
    """0.31.0: changes in use that wait for one common save."""

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_add_replace_keep_first_before(self):
        cfgsave.pending_add(self.d, {"key": "driver:stepper_x", "kind": "driver",
                                     "tuned": {"toff": 3}, "before": {"toff": 5}})
        cfgsave.pending_add(self.d, {"key": "limits", "kind": "limits", "accel": 7000,
                                     "before": 12000})
        # the same motor again: one entry, and discarding still goes back to 5
        cfgsave.pending_add(self.d, {"key": "driver:stepper_x", "kind": "driver",
                                     "tuned": {"toff": 4}, "before": {"toff": 3}})
        items = cfgsave.pending_load(self.d)
        self.assertEqual([i["key"] for i in items], ["limits", "driver:stepper_x"])
        self.assertEqual(items[1]["tuned"], {"toff": 4})
        self.assertEqual(items[1]["before"], {"toff": 5})

    def test_clear_and_damaged_file(self):
        cfgsave.pending_add(self.d, {"key": "limits", "kind": "limits"})
        cfgsave.pending_clear(self.d)
        self.assertEqual(cfgsave.pending_load(self.d), [])
        cfgsave.pending_clear(self.d)               # twice is fine
        with open(cfgsave.pending_path(self.d), "w") as f:
            f.write("{not json")
        self.assertEqual(cfgsave.pending_load(self.d), [])
        self.assertEqual(cfgsave.pending_store(self.d, []), [])
        self.assertFalse(os.path.exists(cfgsave.pending_path(self.d)))

    def test_thresholds_autotune_takes_with_it(self):
        # Klipper's own start-up values are not reported as autotune's doing
        plain = {"tpwmthrs": 0xfffff, "tcoolthrs": 0, "thigh": 0}
        self.assertEqual(cfgsave.threshold_changes({"stealthchop_threshold": 0}, plain), [])
        self.assertEqual(cfgsave.threshold_changes({}, plain), [])
        live = {"tpwmthrs": 0xfffff, "tcoolthrs": 120, "thigh": 45}
        out = cfgsave.threshold_changes({"stealthchop_threshold": 0}, live)
        self.assertEqual([t["field"] for t in out], ["tcoolthrs", "thigh"])
        # autotune switched StealthChop on at low speed
        out = cfgsave.threshold_changes({}, dict(plain, tpwmthrs=300))
        self.assertEqual([t["field"] for t in out], ["tpwmthrs"])
        # a threshold the user set in printer.cfg stays theirs
        out = cfgsave.threshold_changes({"coolstep_threshold": 80.}, live)
        self.assertEqual([t["field"] for t in out], ["thigh"])


if __name__ == "__main__":
    unittest.main()
