"""0.44.0, helper A: fixes after the check of the SAVE_CONFIG block removal
and the damping default (R5)."""
import importlib.util
import os
import shutil
import sys
import tempfile
import time
import types
import unittest

from motioncal import cfgsave, incsave
import test_cfgsave_includes as T
from test_0440_A_save import Ml
from test_0440_A_r2 import REGULAR, BLOCK

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_r5", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class Prune(unittest.TestCase):
    """R5 1: a copy keeps the file's old date on the disk; the copy made by
    the running command must survive the pruning of older copies."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        cfgsave.PROTECTED.clear()

    def tearDown(self):
        cfgsave.PROTECTED.clear()
        shutil.rmtree(self.d, ignore_errors=True)

    def put(self, name, mtime):
        p = os.path.join(self.d, name)
        with open(p, "w") as f:
            f.write("x")
        os.utime(p, (mtime, mtime))
        return p

    def test_sorted_by_the_date_in_the_name(self):
        now = time.time()
        for k in range(10):                     # older copies, newer disk dates
            self.put("steppers.cfg.202612%02d-120000" % (k + 1), now)
        today = self.put("steppers.cfg.20261225-013138", now - 86400 * 30)
        cfgsave._prune(self.d, {"steppers.cfg"}, set(), keep=10)
        self.assertTrue(os.path.exists(today))
        self.assertFalse(os.path.exists(os.path.join(self.d, "steppers.cfg.20261201-120000")))

    def test_a_copy_of_the_running_command_is_never_pruned(self):
        for k in range(12):
            self.put("steppers.cfg.202612%02d-120000" % (k + 1), time.time())
        mine = os.path.join(self.d, "steppers.cfg.20261201-120000")
        cfgsave.PROTECTED.add(mine)
        cfgsave._prune(self.d, {"steppers.cfg"}, set(), keep=10)
        self.assertTrue(os.path.exists(mine))

    def test_dated_backup_is_protected_and_whole(self):
        src = os.path.join(self.d, "printer.cfg")
        with open(src, "w") as f:
            f.write("[printer]\n")
        b = cfgsave._dated_backup(src, src, os.path.join(self.d, "b"))
        self.assertIn(b, cfgsave.PROTECTED)
        self.assertEqual(open(b).read(), "[printer]\n")

    def test_the_command_end_empties_the_protected_list(self):
        saver = incsave.IncludeSaver(types.SimpleNamespace(
            printer=types.SimpleNamespace(command_error=T.CmdError)))
        saver.wrap(lambda g: cfgsave.PROTECTED.add("x"))(T.Gcmd())
        self.assertEqual(cfgsave.PROTECTED, set())


class RestoreText(unittest.TestCase):
    """R5 2: a file that could not be put back is named, with its copy."""

    def test_failed_restore_is_said(self):
        m = ext.MotionCal.__new__(ext.MotionCal)
        tmp = tempfile.mkdtemp()
        good_b, good = os.path.join(tmp, "g.bak"), os.path.join(tmp, "g.cfg")
        open(good_b, "w").write("old")
        open(good, "w").write("new")
        missing = os.path.join(tmp, "gone.bak")
        text = m._restore_text([(good_b, good), (missing, os.path.join(tmp, "s.cfg"))])
        self.assertEqual(open(good).read(), "old")
        self.assertIn("could NOT be put back in s.cfg", text)
        self.assertIn(missing, text)
        self.assertEqual(m._restore_text([(good_b, good)]),
                         " Autotune was put back as it was.")
        self.assertEqual(m._restore_text([]), "")


class Block(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        cfgsave.PROTECTED.clear()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        cfgsave.PROTECTED.clear()

    def test_read_through_the_link_klipper_uses(self):
        """R5 3: printer.cfg -> real/printer_main.cfg, includes beside the link."""
        os.makedirs(os.path.join(self.tmp, "real"))
        real = os.path.join(self.tmp, "real", "printer_main.cfg")
        with open(real, "w") as f:
            f.write(REGULAR + BLOCK)
        main = os.path.join(self.tmp, "printer.cfg")
        os.symlink("real/printer_main.cfg", main)
        with open(os.path.join(self.tmp, "steppers.cfg"), "w") as f:
            f.write("[tmc5160 stepper_x]\nrun_current: 1.4\n")
        seen = []

        def reader(path):
            seen.append(path)
            return cfgsave.read_merged(path)
        cfgsave.drop_autosave_block(main, ["autotune_tmc stepper_x"],
                                    os.path.join(self.tmp, "b"), self.tmp, reader)
        self.assertEqual(seen, [main, main])
        self.assertIn("tmc5160 stepper_x", cfgsave.read_merged(main))
        self.assertTrue(os.path.islink(main))
        self.assertEqual(open(real).read(), REGULAR)

    def test_no_copy_possible_changes_nothing(self):
        """R5 6: a full disk while the copy is written."""
        main = os.path.join(self.tmp, "printer.cfg")
        with open(main, "w") as f:
            f.write(REGULAR + BLOCK)
        orig = cfgsave._copy

        def full(path, raw, backup):
            with open(backup, "wb") as f:
                f.write(raw[:5])
            raise OSError(28, "No space left on device")
        cfgsave._copy = full
        try:
            with self.assertRaises(ValueError) as cm:
                cfgsave.drop_autosave_block(main, ["autotune_tmc stepper_x"],
                                            os.path.join(self.tmp, "b"), self.tmp)
        finally:
            cfgsave._copy = orig
        self.assertIn("no copy of printer.cfg could be kept", str(cm.exception))
        self.assertNotIn("Errno", str(cm.exception))
        self.assertEqual(os.listdir(os.path.join(self.tmp, "b")), [])
        self.assertEqual(open(main).read(), REGULAR + BLOCK)

    def test_failed_write_is_not_called_put_back(self):
        main = os.path.join(self.tmp, "printer.cfg")
        with open(main, "w") as f:
            f.write(REGULAR + BLOCK)
        orig = cfgsave._replace

        def fail(path, data):
            raise OSError(28, "No space left on device")
        cfgsave._replace = fail
        try:
            with self.assertRaises(ValueError) as cm:
                cfgsave.drop_autosave_block(main, ["autotune_tmc stepper_x"],
                                            os.path.join(self.tmp, "b"), self.tmp)
        finally:
            cfgsave._replace = orig
        self.assertIn("printer.cfg was not changed", str(cm.exception))
        self.assertIn("storage may be full", str(cm.exception))
        self.assertEqual(open(main).read(), REGULAR + BLOCK)

    def test_section_klipper_removes_this_session_goes_too(self):
        """R5 7: [bed_mesh old] was removed (BED_MESH_PROFILE REMOVE) and is
        still in the block; it is going away anyway."""
        main = os.path.join(self.tmp, "printer.cfg")
        with open(main, "w") as f:
            f.write(REGULAR + BLOCK + "#*#\n#*# [bed_mesh old]\n#*# version = 1\n")
        with open(os.path.join(self.tmp, "steppers.cfg"), "w") as f:
            f.write("[tmc5160 stepper_x]\nrun_current: 1.4\n")
        data = os.path.join(self.tmp, "MotionCal")
        os.makedirs(data)
        ml = Ml(main, data)
        ml.cfg.remove_section("bed_mesh old")

        def body(gcmd):
            ml.inc.remove("autotune_tmc stepper_x")
            incsave.commit(ml, gcmd)
        ml.command(body)
        self.assertEqual(open(main).read(), REGULAR)
        self.assertEqual(ml.gcode.restarts, ["restart"])

    def test_extra_section_refusal_is_plain(self):
        main = os.path.join(self.tmp, "printer.cfg")
        with open(main, "w") as f:
            f.write(REGULAR + BLOCK + "#*#\n#*# [printer]\n#*# max_accel = 3000\n")
        with self.assertRaises(ValueError) as cm:
            cfgsave.drop_autosave_block(main, ["autotune_tmc stepper_x"],
                                        os.path.join(self.tmp, "b"), self.tmp)
        self.assertIn("also holds [printer]", str(cm.exception))
        self.assertIn("nothing was changed", str(cm.exception))


class Damping(unittest.TestCase):
    """R5 4: a damping above the type's limit is refused, also with SAVE=1
    and no [input_shaper] section."""

    def test_limit_from_shaper_defs(self):
        defs = types.SimpleNamespace(INPUT_SHAPERS=[
            types.SimpleNamespace(name="3hump_ei", max_damping_ratio=0.2),
            types.SimpleNamespace(name="mzv", max_damping_ratio=0.99)])
        sys.modules["extras.shaper_defs"] = defs
        try:
            m = ext.MotionCal.__new__(ext.MotionCal)
            m.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d)
            self.assertEqual(m._max_damping("3hump_ei"), 0.2)
            m._shaper_types = lambda: ({"3hump_ei", "mzv"}, set())
            m._apply_guard = m._guard = lambda *a, **k: True
            m.web = types.SimpleNamespace(task=None)

            class G:
                error = T.CmdError
                p = {"X_TYPE": "3hump_ei", "X_FREQ": "60", "X_DAMPING": "0.25",
                     "SAVE": "1"}

                def get(self, k, d=None):
                    return self.p.get(k, d)

                def get_float(self, k, d=None, **kw):
                    return float(self.p[k]) if k in self.p else d

                def get_int(self, k, d=0, **kw):
                    return int(self.p.get(k, d))
            with self.assertRaises(T.CmdError) as cm:
                m.cmd_MOTIONCAL_SHAPER_APPLY(G())
            self.assertIn("X_DAMPING=0.250 is above what this Klipper allows for "
                          "3hump_ei (at most 0.2)", str(cm.exception))
        finally:
            del sys.modules["extras.shaper_defs"]

    def test_no_limit_per_type_on_kalico(self):
        defs = types.SimpleNamespace(INPUT_SHAPERS=[
            types.SimpleNamespace(name="3hump_ei")])
        sys.modules["extras.shaper_defs"] = defs
        try:
            m = ext.MotionCal.__new__(ext.MotionCal)
            m.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: d)
            self.assertIsNone(m._max_damping("3hump_ei"))
        finally:
            del sys.modules["extras.shaper_defs"]


if __name__ == "__main__":
    unittest.main()
