"""0.44.0, helper A: switching TMC autotune off (findings 5, 6), merged
waiting items (26), driver_toff 0 (28), comment_out through links (F7),
Kalico custom shapers in shaper_now, homing value with autotune switched
off."""
import importlib.util
import os
import shutil
import tempfile
import types
import unittest

from motioncal import cfgsave, incsave
import test_cfgsave_includes as T

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_save", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class Configfile(T.StockLikeConfigfile):
    def remove_section(self, section):
        # Behaves as stock Klipper's autosave does for a section it holds:
        # the section goes, and the status lists it as "to be removed".
        # A section only queued in this session is simply dropped from the queue.
        queued = dict(self.status_save_pending)
        if self.fileconfig.has_section(section):
            self.fileconfig.remove_section(section)
            queued[section] = None
        elif queued.get(section) is not None:
            queued.pop(section)
        else:
            return
        self.status_save_pending = queued
        self.save_config_pending = True

    def cmd_SAVE_CONFIG(self, gcmd):
        if getattr(self, "refuse", None):
            raise T.CmdError(self.refuse)
        T.StockLikeConfigfile.cmd_SAVE_CONFIG(self, gcmd)


class Ml(T.FakeMl):
    Configfile = Configfile


PRINTER = """[printer]
kinematics: corexy

[tmc2209 stepper_x]
run_current: 1.0

[autotune_tmc stepper_x]
motor: ldo-42sth48-2004mah
tuning_goal: performance

[autotune_tmc stepper_y]
motor: ldo-42sth48-2004mah

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [autotune_tmc stepper_x]
#*# sgt = 2
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mc_a_save_")
        self.cfgdir = os.path.join(self.tmp, "config")
        os.makedirs(self.cfgdir)
        self.main = os.path.join(self.cfgdir, "printer.cfg")
        with open(self.main, "w") as f:
            f.write(PRINTER)
        self.data = os.path.join(self.cfgdir, "MotionCal")
        os.makedirs(self.data)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Removal(Base):
    """The [autotune_tmc ...] copy in the SAVE_CONFIG block goes at the save."""

    def test_section_leaves_the_block_and_its_staged_values_are_dropped(self):
        ml = Ml(self.main, self.data)

        def body(gcmd):
            cfg = incsave.stage(ml)
            cfg.set("tmc2209 stepper_x", "driver_sgthrs", "87")
            cfg.set("autotune_tmc stepper_x", "sgt", "3")      # homing, same save
            ml.inc.remove("autotune_tmc stepper_x")
            incsave.commit(ml, gcmd)
        ml.command(body)
        text = open(self.main).read().split("SAVE_CONFIG")[1]
        self.assertNotIn("autotune_tmc", text)
        self.assertIn("#*# driver_sgthrs = 87", text)

    def test_refused_save_puts_klippers_list_back(self):
        ml = Ml(self.main, self.data)
        ml.cfg.refuse = "SAVE_CONFIG section 'stepper_z' conflicts"
        before = (dict(ml.cfg.status_save_pending), ml.cfg.save_config_pending,
                  ml.cfg.fileconfig.items("autotune_tmc stepper_x"))

        def body(gcmd):
            incsave.stage(ml).set("tmc2209 stepper_x", "driver_toff", "3")
            ml.inc.remove("autotune_tmc stepper_x")
            incsave.commit(ml, gcmd)
        with self.assertRaises(T.CmdError):
            ml.command(body)
        self.assertEqual((dict(ml.cfg.status_save_pending), ml.cfg.save_config_pending,
                          ml.cfg.fileconfig.items("autotune_tmc stepper_x")), before)
        self.assertEqual(ml.inc.removals, [])


def motioncal(main, data):
    """A MotionCal object with just what the autotune switch-off uses."""
    m = ext.MotionCal.__new__(ext.MotionCal)
    m.data_dir = data
    m.printer = types.SimpleNamespace(get_start_args=lambda: {"config_file": main})
    m.__dict__["_inc_obj"] = types.SimpleNamespace(removals=[], remove=lambda s: m.inc.removals.append(s))
    return m


class SwitchOff(Base):
    def test_every_copy_is_commented_out_and_the_block_copy_removed(self):
        vendor = os.path.join(self.cfgdir, "vendor.cfg")
        with open(vendor, "w") as f:
            f.write("[autotune_tmc stepper_x]\nmotor: x\n")
        m = motioncal(self.main, self.data)
        hits = cfgsave.find_section([self.main, vendor], "autotune_tmc stepper_x")
        self.assertEqual(len(hits), 2)
        first = m._autotune_off("autotune_tmc stepper_x", hits)
        self.assertEqual(first[1], os.path.realpath(self.main))
        self.assertEqual(cfgsave.find_section([self.main, vendor],
                                              "autotune_tmc stepper_x"), [])
        self.assertEqual(m.inc.removals, ["autotune_tmc stepper_x"])
        # the SAVE_CONFIG block is Klipper's to change, not the text editor's
        self.assertIn("#*# [autotune_tmc stepper_x]", open(self.main).read())
        # one restore of the first backup puts every file back
        m._restore([first])
        self.assertIn("\n[autotune_tmc stepper_x]\nmotor: ldo", open(self.main).read())
        self.assertEqual(open(vendor).read(), "[autotune_tmc stepper_x]\nmotor: x\n")

    def test_two_backups_of_one_file_end_with_the_oldest(self):
        """Finding 6: X and Y switched off in one file, then the save refused."""
        m = motioncal(self.main, self.data)
        orig = open(self.main).read()
        bx = m._autotune_off("autotune_tmc stepper_x", cfgsave.find_section(
            [self.main], "autotune_tmc stepper_x"))
        by = m._autotune_off("autotune_tmc stepper_y", cfgsave.find_section(
            [self.main], "autotune_tmc stepper_y"))
        self.assertNotEqual(open(self.main).read(), orig)
        m._restore([bx, by])
        self.assertEqual(open(self.main).read(), orig)


class CommentOut(Base):
    def test_a_link_stays_a_link_and_crlf_stays(self):
        real = os.path.join(self.cfgdir, "git", "steppers.cfg")
        os.makedirs(os.path.dirname(real))
        with open(real, "wb") as f:
            f.write(b"[autotune_tmc stepper_x]\r\nmotor: x\r\n\r\n[other]\r\na: 1\r\n")
        link = os.path.join(self.cfgdir, "steppers.cfg")
        os.symlink(real, link)
        cfgsave.comment_out(link, 0, 3, os.path.join(self.data, "backups"), self.cfgdir)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(open(real, "rb").read(),
                         b"#MotionCal-off# [autotune_tmc stepper_x]\r\n"
                         b"#MotionCal-off# motor: x\r\n\r\n[other]\r\na: 1\r\n")

    def test_outside_the_config_folder_and_hard_links_are_refused(self):
        outside = tempfile.mkdtemp()
        real = os.path.join(outside, "s.cfg")
        with open(real, "w") as f:
            f.write("[autotune_tmc stepper_x]\nmotor: x\n")
        link = os.path.join(self.cfgdir, "s.cfg")
        os.symlink(real, link)
        with self.assertRaises(ValueError) as cm:
            cfgsave.comment_out(link, 0, 2, os.path.join(self.data, "b"), self.cfgdir)
        self.assertIn("outside the config folder", str(cm.exception))
        hard = os.path.join(self.cfgdir, "h.cfg")
        os.link(self.main, hard)
        with self.assertRaises(ValueError) as cm:
            cfgsave.comment_out(self.main, 3, 5, os.path.join(self.data, "b"), self.cfgdir)
        self.assertIn("second name", str(cm.exception))
        shutil.rmtree(outside)


class Merge(unittest.TestCase):
    def test_two_driver_items_of_one_motor(self):
        d = tempfile.mkdtemp()
        cfgsave.pending_add(d, {"key": "driver:stepper_y", "kind": "driver",
                                "stepper": "stepper_y", "autotune_off": False,
                                "tuned": {"toff": 4, "hstrt": 3, "hend": 1},
                                "before": {"toff": 3, "hstrt": 5, "hend": 2},
                                "title": "a"})
        cfgsave.pending_add(d, {"key": "driver:stepper_y", "kind": "driver",
                                "stepper": "stepper_y", "autotune_off": False,
                                "tuned": {"semin": 0, "toff": 5},
                                "before": {"semin": 2, "toff": 4}, "title": "b"})
        items = cfgsave.pending_load(d)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["tuned"], {"toff": 5, "hstrt": 3, "hend": 1, "semin": 0})
        self.assertEqual(items[0]["before"], {"toff": 3, "hstrt": 5, "hend": 2, "semin": 2})
        self.assertIn("toff 5", items[0]["title"])
        self.assertIn("semin 0", items[0]["title"])

    def test_scalar_before_keeps_the_first(self):
        m = cfgsave.pending_merge({"key": "limits", "before": 3000},
                                  {"key": "limits", "before": 4000, "accel": 5000})
        self.assertEqual((m["before"], m["accel"]), (3000, 5000))


class Toff(unittest.TestCase):
    def test_toff_0_is_never_kept_from_autotune(self):
        want = cfgsave.driver_plan({"driver_toff": "3", "driver_hstrt": "5"},
                                   {"toff": 0, "hstrt": 7}, {"semin": 0}, True)
        self.assertNotIn("driver_toff", want)
        self.assertEqual(want["driver_hstrt"], 7)

    def test_save_refused_while_the_driver_is_off(self):
        m = ext.MotionCal.__new__(ext.MotionCal)
        m._driver_of = lambda n: ("tmc5160 " + n, None)
        m._settings_now = lambda: {"tmc5160 stepper_x": {"driver_toff": "3"}}
        m._live_driver = lambda f, s: {"toff": 0, "hstrt": 7}
        m.has_enable_pin = lambda n: False
        with self.assertRaises(ValueError) as cm:
            m._driver_commit("stepper_x", {"semin": 0}, [("p", 0, 3)])
        self.assertIn("switched off right now", str(cm.exception))


class CustomShaper(unittest.TestCase):
    def test_kalico_custom_shaper_is_reported_not_off(self):
        st = {"shaper_type": "custom", "shaper_a": "0.5,0.5", "shaper_t": "0,0.01"}
        sh = types.SimpleNamespace(params=types.SimpleNamespace(get_status=lambda: st),
                                   get_name=lambda: "shaper_x")
        obj = types.SimpleNamespace(get_shapers=lambda: [sh])
        m = ext.MotionCal.__new__(ext.MotionCal)
        m.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: obj)
        now = m.shaper_now()
        self.assertEqual(now["x"], {"type": "custom", "freq": None, "damping": None,
                                    "custom": {"SHAPER_A": "0.5,0.5",
                                               "SHAPER_T": "0,0.01"}})
        sm = ext._custom_shaper({"shaper_type": "smoother", "shaper_coeffs": "1,2",
                                 "shaper_smooth_time": 0.05})
        self.assertEqual(sm["custom"], {"COEFFS": "1,2", "SMOOTH_TIME": "0.05"})
        self.assertIsNone(ext._custom_shaper({"shaper_type": "custom"}))


class Homing(Base):
    def test_no_value_for_an_autotune_section_already_switched_off(self):
        from motioncal import exp_homing
        plan = {"section": "tmc2209 stepper_x", "option": "driver_sgthrs",
                "autotune": True, "autotune_section": "autotune_tmc stepper_x",
                "autotune_option": "sg4_thrs"}
        ml = types.SimpleNamespace(_config_files=lambda: [self.main])
        self.assertIn("autotune_tmc stepper_x", exp_homing._targets(ml, plan, 80))
        hits = cfgsave.find_section([self.main], "autotune_tmc stepper_x")
        cfgsave.comment_out(self.main, hits[0][1], hits[0][2],
                            os.path.join(self.data, "b"))
        self.assertEqual(exp_homing._targets(ml, plan, 80),
                         {"tmc2209 stepper_x": {"driver_sgthrs": 80}})


if __name__ == "__main__":
    unittest.main()


class PutBack(unittest.TestCase):
    def test_a_refused_field_puts_the_written_ones_back(self):
        m = ext.MotionCal.__new__(ext.MotionCal)
        regs = {"toff": 3, "hstrt": 5, "hend": 2}
        sent = []

        def run(script):
            sent.append(script)
            f, v = script.split("FIELD=")[1].split(" VALUE=")
            if f == "hend" and int(v) == 9:
                raise RuntimeError("Klipper refused")
            regs[f] = int(v)
        m.gcode = types.SimpleNamespace(run_script_from_command=run)
        m._driver_of = lambda n: ("tmc5160 " + n, None)
        m._settings_now = lambda: {}
        m._live_driver = lambda f, s: dict(regs)
        m.has_enable_pin = lambda n: True
        with self.assertRaises(ValueError):
            m._driver_live("stepper_x", {"toff": 4, "hstrt": 1, "hend": 9}, False)
        self.assertEqual(regs, {"toff": 3, "hstrt": 5, "hend": 2})
