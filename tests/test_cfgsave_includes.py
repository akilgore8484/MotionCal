"""0.40.1: saving a setting that an included file already sets.

Klipper's SAVE_CONFIG refuses an option that an included file sets, and at
start-up the included file wins over the saved block. MotionCal writes such a
value where it lives: on the option's own line in the included file, the old
line kept above as a marked comment, a dated copy first, the whole config
read before and after. That option is never handed to SAVE_CONFIG. These
tests use real folders and compare bytes.

The reader in this file (klipper_read) is written separately from the one in
cfgsave.py, after Klipper's klippy/configfile.py, so the two check each other.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import configparser
import errno
import glob
import os
import random
import shutil
import stat
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from motioncal import cfgsave, incsave  # noqa: E402

AUTOSAVE = ("\n#*# <---------------------- SAVE_CONFIG ---------------------->\n"
            "#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.\n"
            "#*#\n")
TODAY = "2026-12-22"
MARK = "#MotionCal-moved %s# " % TODAY


# ---------------------------------------------------------------- helpers
def klipper_read(main):
    """{section: {option: value}} of the regular config (printer.cfg without
    its SAVE_CONFIG block, plus includes), read the way Klipper reads it."""
    cp = configparser.RawConfigParser(strict=False,
                                      inline_comment_prefixes=(";", "#"))

    def flush(buf, name):
        if buf:
            cp.read_string("\n".join(buf), name)
            del buf[:]

    def parse(path, visited):
        with open(path, newline=None) as f:     # text mode, as Klipper opens it
            data = f.read()
        if path == main:
            pos = data.find(AUTOSAVE)
            if pos >= 0:
                data = data[:pos]
        assert path not in visited
        visited.add(path)
        buf = []
        for line in data.split("\n"):
            pos = line.find("#")
            if pos >= 0:
                line = line[:pos]
            mo = configparser.RawConfigParser.SECTCRE.match(line)
            header = mo and mo.group("header")
            if header and header.startswith("include "):
                flush(buf, path)
                pat = os.path.join(os.path.dirname(path), header[8:].strip())
                for p in sorted(glob.glob(pat)):
                    parse(p, visited)
            else:
                buf.append(line)
        flush(buf, path)
        visited.remove(path)
    parse(main, set())
    return {s: dict(cp.items(s)) for s in cp.sections()}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mc_inc_")
        self.cfg = os.path.join(self.tmp, "config")
        os.makedirs(self.cfg)
        self.bk = os.path.join(self.tmp, "data", "backups")
        self.main = os.path.join(self.cfg, "printer.cfg")

    def tearDown(self):
        for root, dirs, files in os.walk(self.tmp):
            for d in dirs:
                try:
                    os.chmod(os.path.join(root, d), 0o755)
                except OSError:
                    pass
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, name, text, binary=False):
        path = os.path.join(self.cfg, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(text if binary else text.encode("utf-8"))
        return path

    def raw(self, name):
        with open(os.path.join(self.cfg, name), "rb") as f:
            return f.read()

    def plan(self, want):
        return cfgsave.include_plan(self.main, want)

    def apply(self, want, **kw):
        return cfgsave.include_apply(self.main, want, self.bk, date=TODAY, **kw)

    def toolboard(self):
        """The case this was built for: the extruder driver in a toolboard file."""
        self.put("printer.cfg", "[include nitehawk-36.cfg]\n[printer]\n"
                 "kinematics: corexy\nmax_accel: 3000\n")
        return self.put("nitehawk-36.cfg",
                        "[mcu nhk]\nserial: /dev/serial/by-id/x\n\n"
                        "[tmc2209 extruder]\nuart_pin: nhk:gpio0\n"
                        "interpolate: false\nrun_current: 0.85   # amps\n"
                        "sense_resistor: 0.100\nstealthchop_threshold: 0\n")


# ---------------------------------------------------------------- finding
class Finding(Base):
    def test_the_toolboard_file(self):
        self.toolboard()
        p = self.plan({"tmc2209 extruder": {"run_current": 0.6, "driver_toff": 3},
                       "printer": {"max_accel": 9000}})
        self.assertEqual((p["refused"], p["kept"]), ([], []))
        self.assertEqual(len(p["edits"]), 1)        # the rest is Klipper's SAVE_CONFIG
        e = p["edits"][0]
        self.assertEqual((e["option"], e["shown"], e["line"], e["last"], e["text"],
                          e["new"], e["value"], e["own"]),
                         ("run_current", "nitehawk-36.cfg", 7, 7, "run_current: 0.85",
                          "run_current: 0.6", "0.6", False))
        self.assertEqual(cfgsave.edit_text(e), "line 7 of nitehawk-36.cfg: "
                         "`run_current: 0.85` becomes `run_current: 0.6`")
        self.assertEqual(cfgsave.plan_text(p["edits"]), [
            "MotionCal changes this line in nitehawk-36.cfg: `run_current: 0.85` becomes "
            "`run_current: 0.6`; the old line is kept above it as a comment and a copy of "
            "the file goes to MotionCal/backups."])

    def test_names_only_asks_where_and_whether(self):
        self.toolboard()
        p = self.plan({"tmc2209 extruder": ["run_current", "driver_toff"]})
        self.assertEqual([(e["option"], e["line"], e["new"], e["value"]) for e in p["edits"]],
                         [("run_current", 7, "", None)])
        with self.assertRaises(cfgsave.IncludeError):       # no value: nothing to write
            self.apply({"tmc2209 extruder": ["run_current"]})
        self.assertFalse(os.path.exists(self.bk))

    def test_a_value_that_is_there_already_is_kept(self):
        self.toolboard()
        p = self.plan({"tmc2209 extruder": {"run_current": "0.850", "interpolate": False,
                                           "sense_resistor": 0.1}})
        self.assertEqual(p["edits"], [])
        self.assertEqual(sorted(p["kept"]), [("tmc2209 extruder", "interpolate"),
                                             ("tmc2209 extruder", "run_current"),
                                             ("tmc2209 extruder", "sense_resistor")])
        self.assertEqual(self.apply({"tmc2209 extruder": {"run_current": 0.85}}), [])
        self.assertFalse(os.path.exists(self.bk))

    def test_printer_cfg_itself_is_left_to_klipper(self):
        self.put("printer.cfg", "[printer]\nmax_accel: 3000\n[tmc2209 extruder]\n"
                 "run_current: 0.5\n")
        self.assertEqual(self.plan({"printer": {"max_accel": 1},
                                    "tmc2209 extruder": {"run_current": 1}}),
                         {"edits": [], "refused": [], "kept": []})

    def test_a_new_option_for_a_section_in_an_included_file_is_klippers(self):
        self.toolboard()
        self.assertEqual(self.plan({"tmc2209 extruder": {"driver_toff": 3},
                                    "motioncal_driver extruder": {"motor": "x"}}),
                         {"edits": [], "refused": [], "kept": []})

    def test_the_save_config_block_is_not_looked_at(self):
        self.put("printer.cfg", "[include a.cfg]\n[printer]\nkinematics: none\n"
                 + AUTOSAVE + "#*# [tmc2209 extruder]\n#*# run_current = 0.6\n")
        self.put("a.cfg", "[tmc2209 extruder]\nuart_pin: x\n")
        self.assertEqual(self.plan({"tmc2209 extruder": {"run_current": 1}})["edits"], [])
        self.assertEqual(cfgsave.autosave_options(self.main),
                         {"tmc2209 extruder": {"run_current": "0.6"}})

    def test_nested_and_relative_includes(self):
        self.put("printer.cfg", "[include boards/top.cfg]\n")
        self.put("boards/top.cfg", "[include ../drivers/e.cfg]\n[printer]\nkinematics: none\n")
        self.put("drivers/e.cfg", "[tmc2209 extruder]\nrun_current = 0.85\n")
        p = self.plan({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertEqual([(e["shown"], e["line"], e["text"], e["new"]) for e in p["edits"]],
                         [(os.path.join("drivers", "e.cfg"), 2, "run_current = 0.85",
                           "run_current = 0.6")])

    def test_the_new_line_keeps_the_old_lines_style(self):
        self.put("printer.cfg", "[include a.cfg]\n")
        self.put("a.cfg", "[tmc2209 extruder]\ndriver_TOFF=3;x\nDriver_HSTRT : 5 ; note\n"
                 "#driver_hend: 2\n; driver_tbl: 1\ninterpolate:True#yes\nRun_Current\t=\t0.85\n")
        p = self.plan({"tmc2209 extruder": {"driver_toff": 4, "driver_hstrt": 6,
                                           "driver_hend": 3, "driver_tbl": 2,
                                           "interpolate": False, "run_current": 0.6}})
        self.assertEqual(p["refused"], [])
        self.assertEqual([(e["option"], e["line"], e["text"], e["new"]) for e in p["edits"]],
                         [("driver_hstrt", 3, "Driver_HSTRT : 5", "Driver_HSTRT : 6"),
                          ("driver_toff", 2, "driver_TOFF=3;x", "driver_TOFF=4"),
                          ("interpolate", 6, "interpolate:True", "interpolate:False"),
                          ("run_current", 7, "Run_Current\t=\t0.85", "Run_Current\t=\t0.6")])

    def test_value_on_several_lines(self):
        self.put("printer.cfg", "[include a.cfg]\n")
        self.put("a.cfg", "[gcode_macro A]\ndescription: x\ngcode:\n  G28\n\n  # note\n"
                 "\tM117 done\nvariable_a: 1\n")
        e = self.plan({"gcode_macro A": {"gcode": "G28"}})["edits"][0]
        self.assertEqual((e["line"], e["last"], e["idx"], e["new"]), (3, 7, [2, 3, 6], "gcode:G28"))
        self.assertEqual(cfgsave.edit_text(e), "line 3 to 7 of a.cfg: `gcode:` becomes `gcode:G28`")

    def test_section_split_over_files(self):
        self.put("printer.cfg", "[tmc2209 extruder]\nuart_pin: x\n[include a.cfg]\n"
                 "[tmc2209 extruder]\nsense_resistor: 0.1\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        p = self.plan({"tmc2209 extruder": {"run_current": 1, "uart_pin": "y",
                                           "sense_resistor": 0.2}})
        self.assertEqual([(e["option"], e["shown"]) for e in p["edits"]],
                         [("run_current", "a.cfg")])

    def test_wildcard_with_one_file_setting_it(self):
        self.put("printer.cfg", "[include parts/*.cfg]\n")
        self.put("parts/a.cfg", "[printer]\nkinematics: none\n")
        self.put("parts/b.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        p = self.plan({"tmc2209 extruder": {"run_current": 1}})
        self.assertEqual([e["shown"] for e in p["edits"]], [os.path.join("parts", "b.cfg")])

    def test_commented_lines_do_not_count(self):
        self.put("printer.cfg", "[include a.cfg]\n")
        self.put("a.cfg", "[tmc2209 extruder]\n#run_current: 0.85\n"
                 + MARK + "run_current: 0.80\nuart_pin: x\n")
        self.assertEqual(self.plan({"tmc2209 extruder": {"run_current": 1}}),
                         {"edits": [], "refused": [], "kept": []})

    def test_no_config_file(self):
        empty = {"edits": [], "refused": [], "kept": []}
        self.assertEqual(cfgsave.include_plan(None, {"a": {"b": 1}}), empty)
        self.assertEqual(cfgsave.include_plan(os.path.join(self.cfg, "none.cfg"),
                                              {"a": {"b": 1}}), empty)

    def test_fingerprint_follows_file_line_old_and_new_text(self):
        self.toolboard()
        want = {"tmc2209 extruder": {"run_current": 0.6}}
        d = cfgsave.plan_digest(self.plan(want)["edits"])
        self.assertEqual(d, cfgsave.plan_digest(self.plan(want)["edits"]))
        self.assertRegex(d, "^[0-9a-f]{12}$")
        other = cfgsave.plan_digest(self.plan({"tmc2209 extruder": {"run_current": 0.7}})["edits"])
        self.assertNotEqual(d, other)
        self.put("nitehawk-36.cfg", "# one line more\n" + self.raw("nitehawk-36.cfg").decode())
        self.assertNotEqual(d, cfgsave.plan_digest(self.plan(want)["edits"]))


# ---------------------------------------------------------------- refusing
class Refusing(Base):
    def one(self, want=None, backup_dir=None):
        p = cfgsave.include_plan(self.main, want or {"tmc2209 extruder": {"run_current": 0.6}},
                                 None, backup_dir)
        self.assertEqual((p["edits"], p["kept"]), ([], []))
        self.assertEqual(len(p["refused"]), 1)
        return p["refused"][0]

    def simple(self, text="[tmc2209 extruder]\nrun_current: 0.85\n", binary=False):
        self.put("printer.cfg", "[include a.cfg]\n")
        return self.put("a.cfg", text, binary)

    def test_two_included_files(self):
        self.put("printer.cfg", "[include a.cfg]\n[include b.cfg]\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        self.put("b.cfg", "\n\n[tmc2209 extruder]\nrun_current: 0.70\n")
        r = self.one()
        self.assertIn("more than one place", r["why"])
        self.assertIn("line 2 of a.cfg", r["why"])
        self.assertIn("line 4 of b.cfg", r["why"])
        self.assertEqual([(w["shown"], w["line"], w["text"]) for w in r["where"]],
                         [("a.cfg", 2, "run_current: 0.85"), ("b.cfg", 4, "run_current: 0.70")])
        self.assertEqual(r["short"], "line 2 of a.cfg and line 4 of b.cfg, set more than once")

    def test_an_included_file_and_printer_cfg_itself(self):
        self.put("printer.cfg", "[include a.cfg]\n[tmc2209 extruder]\nrun_current: 0.5\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        r = self.one()
        self.assertIn("more than one place", r["why"])
        self.assertIn("line 2 of a.cfg", r["why"])
        self.assertIn("line 3 of printer.cfg", r["why"])

    def test_wildcard_with_two_files_setting_it(self):
        self.put("printer.cfg", "[include parts/*.cfg]\n")
        self.put("parts/a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        self.put("parts/b.cfg", "[tmc2209 extruder]\nrun_current: 0.70\n")
        self.assertIn("more than one place", self.one()["why"])
        with self.assertRaises(cfgsave.IncludeError):
            self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertFalse(os.path.exists(self.bk))

    def test_twice_in_one_file(self):
        self.simple("[tmc2209 extruder]\nrun_current: 0.85\n[printer]\nkinematics: none\n"
                    "[tmc2209 extruder]\nrun_current: 0.70\n")
        self.assertIn("more than one place", self.one()["why"])

    def test_heading_spelled_differently(self):
        self.simple("[tmc2209  Extruder]\nrun_current: 0.85\n")
        r = self.one()
        self.assertIn("not spelled exactly", r["why"])
        self.assertIn("line 2 of a.cfg", r["why"])

    def test_link_to_a_file_outside_the_config_folder(self):
        outside = os.path.join(self.tmp, "elsewhere.cfg")
        with open(outside, "w") as f:
            f.write("[tmc2209 extruder]\nrun_current: 0.85\n")
        self.put("printer.cfg", "[include board.cfg]\n")
        os.symlink(outside, os.path.join(self.cfg, "board.cfg"))
        r = self.one()
        self.assertIn("outside the config folder", r["why"])
        self.assertIn("Change `run_current: 0.85` on line 2 of board.cfg by hand", r["why"])
        with self.assertRaises(cfgsave.IncludeError):
            self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        with open(outside) as f:
            self.assertEqual(f.read(), "[tmc2209 extruder]\nrun_current: 0.85\n")

    def test_folder_that_is_a_link_to_outside(self):
        out_dir = os.path.join(self.tmp, "repo")
        os.makedirs(out_dir)
        with open(os.path.join(out_dir, "x.cfg"), "w") as f:
            f.write("[tmc2209 extruder]\nrun_current: 0.85\n")
        os.symlink(out_dir, os.path.join(self.cfg, "repo"))
        self.put("printer.cfg", "[include repo/x.cfg]\n")
        self.assertIn("outside the config folder", self.one()["why"])

    def test_file_with_a_second_name(self):
        path = self.simple()
        os.link(path, os.path.join(self.tmp, "second-name.cfg"))
        r = self.one()
        self.assertIn("second name", r["why"])
        self.assertIn("by hand", r["why"])

    def test_carriage_return_that_is_not_a_line_end(self):
        # Klipper reads "b: 2\r  3" as two lines; a change that took it for
        # one would alter another option. Such a file is left alone.
        path = self.simple(b"[tmc2209 extruder]\na: 1\nrun_current: 0.85\r  3\nc: 4\n", True)
        before = self.raw("a.cfg")
        for opt in ("run_current", "a", "c"):
            r = self.one({"tmc2209 extruder": {opt: 9}})
            self.assertIn("carriage return", r["why"], opt)
        with self.assertRaises(cfgsave.IncludeError):
            self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertEqual(self.raw("a.cfg"), before)
        # the lines are found the way Klipper sees them
        tree = cfgsave.config_tree(self.main)
        self.assertEqual([(e["option"], e["line"], e["value"]) for e in tree[1]["entries"]],
                         [("a", 1, "1"), ("run_current", 2, "0.85"), ("c", 4, "4")])
        self.assertTrue(os.path.exists(path))

    def test_file_that_may_not_be_written(self):
        path = self.simple()
        real_access = os.access

        def access(p, mode):
            if os.path.realpath(p) == path and mode & os.W_OK:
                return False
            return real_access(p, mode)
        os.access = access
        try:
            r = self.one()
        finally:
            os.access = real_access
        self.assertIn("not allowed to write", r["why"])
        self.assertIn("by hand", r["why"])

    def test_read_only_folder(self):
        self.put("printer.cfg", "[include ro/a.cfg]\n")
        self.put("ro/a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        folder = os.path.join(self.cfg, "ro")
        real_access = os.access

        def access(p, mode):
            if os.path.realpath(p) == folder and mode & os.W_OK:
                return False
            return real_access(p, mode)
        os.access = access
        try:
            self.assertIn("not allowed to write", self.one()["why"])
        finally:
            os.access = real_access

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root may write anything")
    def test_read_only_file_for_real(self):
        os.chmod(self.simple(), 0o444)
        self.assertIn("not allowed to write", self.one()["why"])

    def test_file_of_another_user(self):
        self.simple()
        real = os.geteuid
        os.geteuid = lambda: 54321
        try:
            r = self.one()
        finally:
            os.geteuid = real
        self.assertIn("belongs to another user", r["why"])

    def test_no_place_for_the_copy(self):
        self.simple()
        data = os.path.join(self.tmp, "data")
        os.makedirs(data)
        with open(os.path.join(data, "backups"), "w") as f:
            f.write("not a folder")
        r = self.one(backup_dir=os.path.join(data, "backups"))
        self.assertIn("no copy of that file could be kept", r["why"])
        self.assertIn("is not a folder", r["why"])
        # and a folder that does not exist yet is fine
        p = cfgsave.include_plan(self.main, {"tmc2209 extruder": {"run_current": 0.6}},
                                 None, os.path.join(self.tmp, "new", "backups"))
        self.assertEqual(len(p["edits"]), 1)

    def test_kalico_include_with_variables(self):
        self.put("printer.cfg", "[include a.cfg]\ncurrent: 0.85\n\n[printer]\nkinematics: none\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        self.assertIn("fills in from include variables", self.one()["why"])

    def test_double_star_pattern(self):
        # Kalico follows ** to any depth, Klipper reads it like *: a file only
        # one of them reads is never changed, and it is seen at all
        self.put("printer.cfg", "[include parts/**/a.cfg]\n")
        self.put("parts/x/a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        self.put("parts/x/y/a.cfg", "[tmc2209 extruder]\ninterpolate: True\n")
        p = self.plan({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertEqual(len(p["edits"]), 1)                # both firmwares read this one
        r = self.one({"tmc2209 extruder": {"interpolate": False}})
        self.assertIn("** pattern", r["why"])
        # set in a file both read and in one only Kalico reads: more than once
        self.put("parts/x/y/a.cfg", "[tmc2209 extruder]\nrun_current: 0.7\n")
        self.assertIn("more than one place", self.one()["why"])

    def test_file_klipper_could_not_read(self):
        self.simple("oops: 1\n[tmc2209 extruder]\nrun_current: 0.85\n")
        self.assertIn("cannot read that file safely", self.one()["why"])

    def test_new_value_of_several_lines(self):
        self.simple()
        self.assertIn("more than one line",
                      self.one({"tmc2209 extruder": {"run_current": "1\n[printer]"}})["why"])

    def test_refusal_changes_nothing_even_for_the_options_it_could_do(self):
        self.put("printer.cfg", "[include a.cfg]\n[include b.cfg]\n[include c.cfg]\n")
        a = self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\ninterpolate: False\n")
        self.put("b.cfg", "[printer]\nmax_accel: 1\n")
        self.put("c.cfg", "[printer]\nmax_accel: 2\n")
        before = self.raw("a.cfg")
        with self.assertRaises(cfgsave.IncludeError) as e:
            self.apply({"tmc2209 extruder": {"interpolate": True},
                        "printer": {"max_accel": 5000}})
        self.assertIn("more than one place", str(e.exception))
        self.assertTrue(e.exception.restored)
        with open(a, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertFalse(os.path.exists(self.bk))


# ---------------------------------------------------------------- changing
class Changing(Base):
    def test_the_old_line_stays_above_the_new_one(self):
        path = self.toolboard()
        before = self.raw("nitehawk-36.cfg")
        merged = klipper_read(self.main)
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6, "driver_toff": 3}})
        self.assertEqual(len(done), 1)
        d = done[0]
        self.assertEqual((d["file"], d["shown"], d["mark"]), (path, "nitehawk-36.cfg", MARK))
        after = self.raw("nitehawk-36.cfg")
        self.assertEqual(after, before.replace(
            b"run_current: 0.85   # amps\n",
            MARK.encode() + b"run_current: 0.85   # amps\nrun_current: 0.6\n"))
        with open(d["backup"], "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.path.dirname(d["backup"]), self.bk)
        self.assertTrue(os.path.basename(d["backup"]).startswith("nitehawk-36.cfg.2"))
        merged["tmc2209 extruder"]["run_current"] = "0.6"
        self.assertEqual(klipper_read(self.main), merged)       # never missing
        self.assertEqual([n for n in os.listdir(self.cfg) if "motioncal" in n.lower()], [])
        text = cfgsave.done_text(done)[0]
        self.assertIn("nitehawk-36.cfg changed: line 7, `run_current: 0.85` became "
                      "`run_current: 0.6`", text)
        self.assertIn(d["backup"], text)
        self.assertIn('delete the new line and the mark "#MotionCal-moved %s#"' % TODAY, text)

    def test_crlf_tabs_trailing_spaces_and_no_final_newline(self):
        self.put("printer.cfg", "[include a.cfg]\r\n")
        text = (b"[tmc2209 extruder]\r\n\tuart_pin: x   \r\nrun_current : 0.85 \t\r\n"
                b"gcode:\r\n\tA  \r\n\r\n\tB\r\nsense_resistor: 0.1")
        self.put("a.cfg", text, binary=True)
        merged = klipper_read(self.main)
        self.apply({"tmc2209 extruder": {"run_current": 1, "gcode": "x", "sense_resistor": 0.11}})
        m = MARK.encode()
        self.assertEqual(self.raw("a.cfg"),
                         b"[tmc2209 extruder]\r\n\tuart_pin: x   \r\n" + m
                         + b"run_current : 0.85 \t\r\nrun_current : 1\r\n" + m + b"gcode:\r\n"
                         + m + b"\tA  \r\n\r\n" + m + b"\tB\r\ngcode:x\r\n" + m
                         + b"sense_resistor: 0.1\r\nsense_resistor: 0.11")
        merged["tmc2209 extruder"].update(run_current="1", gcode="x", sense_resistor="0.11")
        self.assertEqual(klipper_read(self.main), merged)

    def test_last_line_without_a_line_end(self):
        self.put("printer.cfg", "[include a.cfg]\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85")
        self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertEqual(self.raw("a.cfg"), b"[tmc2209 extruder]\n" + MARK.encode()
                         + b"run_current: 0.85\nrun_current: 0.6")

    def test_file_mode_is_kept(self):
        path = self.toolboard()
        os.chmod(path, 0o640)
        self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o640)

    def test_link_inside_the_config_folder_edits_the_real_file(self):
        self.put("printer.cfg", "[include board.cfg]\n")
        real = self.put("real/nitehawk.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        link = os.path.join(self.cfg, "board.cfg")
        os.symlink(real, link)
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertTrue(os.path.islink(link))
        self.assertEqual((done[0]["file"], done[0]["shown"]), (real, "board.cfg"))
        with open(real, "rb") as f:
            self.assertEqual(f.read(), b"[tmc2209 extruder]\n" + MARK.encode()
                             + b"run_current: 0.85\nrun_current: 0.6\n")

    def test_several_options_one_file_one_copy(self):
        self.toolboard()
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6, "interpolate": True,
                                                "stealthchop_threshold": 999999}})
        self.assertEqual(len(done), 1)
        self.assertEqual(sorted(e["option"] for e in done[0]["edits"]),
                         ["interpolate", "run_current", "stealthchop_threshold"])
        self.assertEqual(len(os.listdir(self.bk)), 1)
        self.assertEqual(self.raw("nitehawk-36.cfg").count(MARK.encode()), 3)
        got = klipper_read(self.main)["tmc2209 extruder"]
        self.assertEqual((got["run_current"], got["interpolate"], got["stealthchop_threshold"]),
                         ("0.6", "True", "999999"))

    def test_saving_again_replaces_motioncals_own_line(self):
        self.toolboard()
        self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        once = self.raw("nitehawk-36.cfg")
        # the same value again: nothing to do
        self.assertEqual(self.apply({"tmc2209 extruder": {"run_current": 0.6}}), [])
        self.assertEqual(self.raw("nitehawk-36.cfg"), once)
        self.assertEqual(len(os.listdir(self.bk)), 1)
        # another value: MotionCal's line changes, the ORIGINAL old line stays, one mark
        p = self.plan({"tmc2209 extruder": {"run_current": 0.55}})
        self.assertEqual([(e["line"], e["text"], e["new"], e["own"]) for e in p["edits"]],
                         [(8, "run_current: 0.6", "run_current: 0.55", True)])
        self.apply({"tmc2209 extruder": {"run_current": 0.55}})
        self.apply({"tmc2209 extruder": {"run_current": 0.5}})
        self.assertEqual(self.raw("nitehawk-36.cfg"),
                         once.replace(b"run_current: 0.6\n", b"run_current: 0.5\n"))
        self.assertEqual(self.raw("nitehawk-36.cfg").count(b"#MotionCal-moved"), 1)
        self.assertIn(MARK.encode() + b"run_current: 0.85   # amps\nrun_current: 0.5\n",
                      self.raw("nitehawk-36.cfg"))

    def test_a_restored_file_is_done_again_with_one_mark(self):
        path = self.toolboard()
        want = {"tmc2209 extruder": {"run_current": 0.6}}
        d1 = self.apply(want)
        shutil.copyfile(d1[0]["backup"], path)          # the maker's file is back
        d2 = self.apply(want)
        self.assertEqual(len(d2), 1)
        self.assertNotEqual(d1[0]["backup"], d2[0]["backup"])
        self.assertEqual(self.raw("nitehawk-36.cfg").count(b"#MotionCal-moved"), 1)

    def test_restore_puts_every_byte_back(self):
        self.toolboard()
        before = self.raw("nitehawk-36.cfg")
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6}})
        self.assertNotEqual(self.raw("nitehawk-36.cfg"), before)
        self.assertEqual(cfgsave.include_restore(done), [])
        self.assertEqual(self.raw("nitehawk-36.cfg"), before)
        self.assertEqual(cfgsave.include_restore(done), [])      # twice is harmless

    def test_copies_in_the_same_second_do_not_overwrite_and_old_ones_go(self):
        self.toolboard()
        states, names = [], []
        for n in range(13):
            states.append(self.raw("nitehawk-36.cfg"))
            d = self.apply({"tmc2209 extruder": {"run_current": "0.%d" % (10 + n)}})
            names.append(d[0]["backup"])
            with open(d[0]["backup"], "rb") as f:       # each copy is the file before it
                self.assertEqual(f.read(), states[-1])
            self.assertEqual(len(set(os.listdir(self.bk))), min(n + 1, cfgsave.KEEP_COPIES))
        left = sorted(os.listdir(self.bk))
        self.assertEqual(len(left), cfgsave.KEEP_COPIES)         # the newest ten
        kept = set()
        for n in left:
            with open(os.path.join(self.bk, n), "rb") as f:
                kept.add(f.read())
        self.assertEqual(kept, set(states[-cfgsave.KEEP_COPIES:]))
        # a copy of another file is not touched
        other = os.path.join(self.bk, "printer.cfg.20200101-000000")
        with open(other, "w") as f:
            f.write("x")
        self.apply({"tmc2209 extruder": {"run_current": "0.5"}})
        self.assertTrue(os.path.exists(other))

    def test_what_is_about_to_happen_is_written_down_first(self):
        self.toolboard()
        before = self.raw("nitehawk-36.cfg")
        seen = []

        def intent(entries):
            # the copy is there, the file is still as it was
            with open(entries[0]["backup"], "rb") as f:
                seen.append((f.read() == before, self.raw("nitehawk-36.cfg") == before,
                             entries[0]["edits"][0]["new"]))
        self.apply({"tmc2209 extruder": {"run_current": 0.6}}, intent=intent)
        self.assertEqual(seen, [(True, True, "run_current: 0.6")])


# ---------------------------------------------------------------- failing
class Failing(Base):
    """Whatever goes wrong, every file ends as it was."""

    def two_files(self):
        self.put("printer.cfg", "[include a.cfg]\n[include b.cfg]\n")
        self.put("a.cfg", "[tmc2209 extruder]\nrun_current: 0.85\n")
        self.put("b.cfg", "[printer]\nkinematics: none\nmax_accel: 3000\n")
        return {"tmc2209 extruder": {"run_current": 0.6}, "printer": {"max_accel": 9000}}

    def unchanged(self, before):
        for name, data in before.items():
            self.assertEqual(self.raw(name), data, name)
        left = [n for n in os.listdir(self.cfg) if n.startswith(".motioncal")]
        self.assertEqual(left, [])

    def test_rename_fails_on_the_second_file(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg", "printer.cfg")}
        real, calls = os.replace, []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) == 2:
                raise OSError(errno.EIO, "I/O error")
            return real(src, dst)
        cfgsave.os.replace = replace
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave.os.replace = real
        self.assertGreaterEqual(len(calls), 2)          # a.cfg was changed first
        self.assertTrue(e.exception.restored)
        self.assertIn("b.cfg could not be written", str(e.exception))
        self.assertIn("Every included file is back as it was", str(e.exception))
        self.unchanged(before)

    def test_copy_cannot_be_made(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real = cfgsave._copy

        def copy(path, raw, backup):
            raise OSError(errno.ENOSPC, "No space left on device")
        cfgsave._copy = copy
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave._copy = real
        self.assertIn("No copy of a.cfg could be made", str(e.exception))
        self.assertIn("No file was changed", str(e.exception))
        self.assertTrue(e.exception.restored)
        self.unchanged(before)

    def test_copy_fails_for_the_second_file_before_any_file_is_changed(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real, n, state = cfgsave._copy, [], []

        def copy(path, raw, backup):
            n.append(backup)
            state.append(self.raw("a.cfg") == before["a.cfg"])
            if len(n) == 2:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(path, raw, backup)
        cfgsave._copy = copy
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave._copy = real
        self.assertEqual(state, [True, True])           # all copies before any change
        self.assertIn("No file was changed", str(e.exception))
        self.unchanged(before)

    def test_the_note_cannot_be_written(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}

        def intent(entries):
            raise OSError(errno.EROFS, "Read-only file system")
        with self.assertRaises(cfgsave.IncludeError) as e:
            self.apply(want, intent=intent)
        self.assertIn("could not write down", str(e.exception))
        self.assertIn("nothing was changed", str(e.exception))
        self.unchanged(before)

    def test_disk_full_while_writing(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real = cfgsave._replace

        def replace(path, data):
            raise OSError(errno.ENOSPC, "No space left on device")
        cfgsave._replace = replace
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave._replace = real
        self.assertIn("could not be written", str(e.exception))
        self.assertIn("No space left", str(e.exception))
        self.unchanged(before)

    def test_sync_fails_while_writing_the_temporary_file(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real, n = os.fsync, []

        def fsync(fd):
            n.append(fd)
            if len(n) > 3:          # the copies and their folder are through
                raise OSError(errno.EIO, "I/O error")
            return real(fd)
        cfgsave.os.fsync = fsync
        try:
            with self.assertRaises(cfgsave.IncludeError):
                self.apply(want)
        finally:
            cfgsave.os.fsync = real
        self.unchanged(before)

    def test_file_differs_after_writing(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real, hit = os.replace, []

        def replace(src, dst):
            real(src, dst)
            if dst.endswith("b.cfg") and not hit:
                hit.append(1)
                with open(dst, "ab") as f:      # something else writes at once
                    f.write(b"x")
        cfgsave.os.replace = replace
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave.os.replace = real
        self.assertTrue(e.exception.restored)
        self.unchanged(before)

    def test_an_edit_that_would_change_something_else_is_not_made(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        real = cfgsave._built

        def built(raw, edits, mark):
            return real(raw, edits, mark).replace(b"kinematics: none", b"kinematics: nine")
        cfgsave._built = built
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave._built = real
        self.assertIn("could not prove", str(e.exception))
        self.unchanged(before)
        self.assertFalse(os.path.exists(self.bk))

    def test_the_whole_config_reading_differently_afterwards_undoes_it(self):
        # the proof by the firmware's reader: here a reader that sees one
        # more difference than intended after the change
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}
        calls = []

        def reader(main):
            got = cfgsave.read_merged(main)
            calls.append(1)
            if len(calls) == 2:
                got["printer"]["kinematics"] = "something else"
            return got
        with self.assertRaises(cfgsave.IncludeError) as e:
            self.apply(want, reader=reader)
        self.assertIn("did not read as intended", str(e.exception))
        self.assertIn("[printer] kinematics", str(e.exception))
        self.assertIn("Every included file is back as it was", str(e.exception))
        self.unchanged(before)

    def test_a_reader_that_fails(self):
        want = self.two_files()
        before = {n: self.raw(n) for n in ("a.cfg", "b.cfg")}

        def never(main):
            raise RuntimeError("no reader")
        with self.assertRaises(cfgsave.IncludeError) as e:
            self.apply(want, reader=never)
        self.assertIn("could not be read before the change", str(e.exception))
        self.unchanged(before)
        calls = []

        def once(main):
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("gone")
            return cfgsave.read_merged(main)
        with self.assertRaises(cfgsave.IncludeError) as e:
            self.apply(want, reader=once)
        self.assertIn("could not be read after the change", str(e.exception))
        self.unchanged(before)

    def test_restore_that_fails_is_said(self):
        want = self.two_files()
        real, calls = os.replace, []

        def replace(src, dst):
            calls.append(dst)
            if len(calls) >= 2:
                raise OSError(errno.EIO, "I/O error")
            return real(src, dst)
        cfgsave.os.replace = replace
        try:
            with self.assertRaises(cfgsave.IncludeError) as e:
                self.apply(want)
        finally:
            cfgsave.os.replace = real
        self.assertFalse(e.exception.restored)
        self.assertIn("a.cfg could not be put back", str(e.exception))
        self.assertIn("by hand", str(e.exception))
        self.assertTrue(any(n.startswith("a.cfg.") for n in os.listdir(self.bk)))


# ---------------------------------------------------------------- many configs
class Proof(Base):
    """Random configs: after the change Klipper reads exactly the same
    config with the one option at its new value, checked with this file's
    own reader; and every byte outside the planned lines is as before."""

    WORDS = ["run_current", "interpolate", "gcode", "driver_TOFF", "sense_resistor",
             "uart_pin", "stealthchop_threshold", "max_accel", "description"]

    def body(self, rnd, nl):
        out = []
        for name in rnd.sample(self.WORDS, rnd.randint(1, 5)):
            sep = rnd.choice([": ", "=", " : ", ":", " = "])
            val = rnd.choice(["0.85", "True", "x:y", "a ; b", "1 # c", "", "nhk:gpio0"])
            pad = rnd.choice(["", " ", "\t", "   "])
            out.append(name + sep + val + pad)
            for _ in range(rnd.choice([0, 0, 0, 1, 3])):
                out.append(rnd.choice(["  more", "\tmore = 1", "    [x] y", "", "  # note",
                                       "#  flush note", "  ; semi", "   deep: 2"]))
            if rnd.random() < 0.3:
                out.append(rnd.choice(["", "# comment", "; comment", "#run_current: 9"]))
        return out

    def make(self, rnd):
        nl = rnd.choice(["\n", "\r\n"])
        sections = ["tmc2209 extruder", "printer", "gcode_macro A", "tmc2209 stepper_x"]
        files = ["a.cfg", "sub/b.cfg", "c.cfg"]
        main = ["[include a.cfg]", "[printer]", "kinematics: none", "[include sub/b.cfg]"]
        if rnd.random() < 0.5:
            main += ["[tmc2209 extruder]", "uart_pin: main"]
        self.put("printer.cfg", nl.join(main) + nl + AUTOSAVE
                 + "#*# [printer]\n#*# max_velocity = 300\n")
        for name in files:
            lines = []
            if name == "a.cfg" and rnd.random() < 0.6:
                lines += ["# top comment", ""]
            if name == "sub/b.cfg":
                lines += ["[include ../c.cfg]"]
            for sec in rnd.sample(sections, rnd.randint(1, 3)):
                lines.append("[%s]%s" % (sec, rnd.choice(["", "  ", " # c"])))
                lines += self.body(rnd, nl)
            text = nl.join(lines)
            if rnd.random() < 0.7:
                text += nl
            if rnd.random() < 0.05:                     # a stray carriage return
                i = rnd.randrange(len(text) + 1)
                text = text[:i] + "\r" + text[i:]
            self.put(name, text)

    def test_random_configs(self):
        rnd = random.Random(20261222)
        changed = refused = 0
        for round_ in range(300):
            shutil.rmtree(self.cfg)
            os.makedirs(self.cfg)
            self.make(rnd)
            try:
                merged = klipper_read(self.main)
            except configparser.Error:
                continue                # not a config Klipper would start with
            tree = cfgsave.config_tree(self.main)
            keys = sorted(set((e["section"], e["option"]) for n in tree if not n["main"]
                              for e in n["entries"]))
            if not keys:
                continue
            sec, opt = rnd.choice(keys)
            value = rnd.choice(["0.6", "NEW", "17", "a:b"])
            before = {os.path.relpath(os.path.join(r, f), self.cfg):
                      open(os.path.join(r, f), "rb").read()
                      for r, _, fs in os.walk(self.cfg) for f in fs}
            try:
                done = self.apply({sec: {opt: value}}, reader=klipper_read)
            except cfgsave.IncludeError:
                refused += 1
                for name, data in before.items():
                    self.assertEqual(self.raw(name), data)
                continue
            if not done:                # an included file has this very value
                self.assertEqual(klipper_read(self.main), merged)
                continue
            self.assertEqual(len(done), 1, (round_, sec, opt))
            changed += 1
            want = {s: dict(o) for s, o in merged.items()}
            want[sec][opt.lower()] = value
            self.assertEqual(klipper_read(self.main), want, (round_, sec, opt))
            # every byte outside the planned lines is as before
            e = done[0]["edits"][0]
            for name, data in before.items():
                new = self.raw(name)
                if new == data:
                    continue
                old_l, new_l = data.split(b"\n"), new.split(b"\n")
                back = list(new_l)
                if e["own"]:
                    self.assertEqual(len(old_l), len(new_l))
                    back[e["idx"][0]] = old_l[e["idx"][0]]
                else:
                    del back[e["idx"][-1] + 1]          # the new line
                    for i in e["idx"]:
                        self.assertTrue(back[i].startswith(MARK.encode()))
                        back[i] = back[i][len(MARK):]
                    if e["idx"][-1] == len(old_l) - 1 and back[-1].endswith(b"\r"):
                        back[-1] = back[-1][:-1]        # line end the old last line got
                self.assertEqual(back, old_l, (round_, name))
            # saving the same again changes nothing; another value keeps one mark per option
            self.assertEqual(self.apply({sec: {opt: value}}), [])
            marks = sum(self.raw(n).count(b"#MotionCal-moved") for n in before)
            self.apply({sec: {opt: value + "2"}})
            self.assertEqual(sum(self.raw(n).count(b"#MotionCal-moved") for n in before), marks)
            want[sec][opt.lower()] = value + "2"
            self.assertEqual(klipper_read(self.main), want, (round_, sec, opt))
        self.assertGreater(changed, 80)
        self.assertGreater(refused, 5)


# ---------------------------------------------------------------- firmware readers
def _firmware_views():
    """(name, view(main) -> {(section, option): value}) for each firmware
    tree at hand: the firmware's own reader, not MotionCal's. The trees are
    not part of the repository; set MOTIONCAL_KLIPPER_SRC / _KALICO_SRC."""
    out = []
    stock = os.environ.get("MOTIONCAL_KLIPPER_SRC", "/home/claude/ref/klipper")
    if os.path.isfile(os.path.join(stock, "klippy", "configfile.py")):
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "mc_stock_configfile", os.path.join(stock, "klippy", "configfile.py"))
            sys.path.insert(0, os.path.join(stock, "klippy"))
            try:
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            finally:
                sys.path.pop(0)
            auto = object.__new__(mod.ConfigAutoSave)

            def view(main, mod=mod, auto=auto):
                r = mod.ConfigFileReader()
                reg, _ = auto._find_autosave_data(r.read_config_file(main))
                fc = r.build_fileconfig_with_includes(reg, main)
                return {(s, o): v for s in fc.sections() for o, v in fc.items(s, raw=True)}
            out.append(("stock", view))
        except Exception:
            pass
    kalico = os.environ.get("MOTIONCAL_KALICO_SRC", "/tmp/kalico_src/be")
    if os.path.isfile(os.path.join(kalico, "klippy", "configfile.py")):
        try:
            import importlib
            import jinja2
            sys.path.insert(0, kalico)
            try:
                for k in [k for k in sys.modules if k == "klippy" or k.startswith("klippy.")]:
                    del sys.modules[k]
                mod = importlib.import_module("klippy.configfile")
            finally:
                sys.path.pop(0)
            pc = object.__new__(mod.PrinterConfig)
            pc.jinja_env = jinja2.Environment("{%", "%}", "{", "}")

            def kview(main, pc=pc):
                reg, _ = pc._find_autosave_data(pc._read_config_file(main))
                fc = configparser.RawConfigParser(strict=False,
                                                  inline_comment_prefixes=(";", "#"))
                pc._parse_config(reg, main, fc, set())
                return {(s, o): v for s in fc.sections() for o, v in fc.items(s, raw=True)}
            out.append(("kalico", kview))
        except Exception:
            pass
    return out


class FirmwareFuzz(Base):
    """Odd config trees, each change judged by the firmware's own reader:
    nothing but the one option may read differently afterwards, and it must
    read as the new value. Includes carriage returns that are no line end,
    files with CR line ends only, odd white space, a byte order mark,
    wildcards and ** includes, Kalico's include variables."""

    SECS = ["a", "b", "c d", "tmc2209 extruder"]
    OPTS = ["x", "y", "z", "x2", "x_y", "run_current", "run_current_hold"]
    VALS = ["1", "0.85", "abc", "a b", "1,2", "", "v#w", "v;w", "v ;w", "v #w", "{x}", "[q]",
            "a:b", "a=b"]
    ODD = ["\x0c", "\x0b", "\u00a0", "\u2028", "\x1c", "\u0085", "\ufeff", "\u3000"]

    def header(self, r):
        s = r.choice(self.SECS)
        k = r.random()
        if k < .04:
            s = " " + s
        elif k < .08:
            s += " "
        elif k < .11:
            s = s.replace(" ", "  ")
        elif k < .14:
            s = s.upper()
        h = "[%s]" % s
        k = r.random()
        if k < .08:
            h += " # note"
        elif k < .14:
            h += " ; note"
        elif k < .17:
            h += " junk"
        elif k < .21:
            h = r.choice([" ", "\t"]) + h
        return h

    def optline(self, r, indent=""):
        o = r.choice(self.OPTS)
        k = r.random()
        o = o.upper() if k < .06 else (o.capitalize() if k < .12 else o)
        line = indent + o + r.choice([":", ": ", " : ", "=", " = ", ":\t"]) + r.choice(self.VALS)
        k = r.random()
        if k < .08:
            line += "  # c"
        elif k < .14:
            line += " ; c"
        elif k < .17:
            line += "#c"
        elif k < .19:
            line += ";c"
        elif k < .22:
            line += r.choice(self.ODD)
        elif k < .24:
            line = line.replace(" ", r.choice(self.ODD), 1)
        return line

    def text(self, r, incs, kalico):
        lines = []
        if r.random() < .15:
            lines.append(r.choice(["# top", "", "; top", "#*# x"]))
        for _ in range(r.randint(1, 4)):
            lines.append(self.header(r))
            indent = r.choice(["", "", "", "", " ", "  ", "\t"])
            for _ in range(r.randint(0, 7)):
                k = r.random()
                if k < .52:
                    lines.append(self.optline(r, indent))
                elif k < .64:
                    lines.append(indent + r.choice([" ", "  ", "\t", "    "]) + r.choice(
                        ["more", "x: 9", "[a]", "# c", "; c", "y = 2 # c", "G1 X1 ; go", ""]))
                elif k < .70:
                    lines.append("")
                elif k < .74:
                    lines.append(r.choice(self.ODD))
                elif k < .80:
                    lines.append(r.choice(["#", ";", "#*# ", " #", "\t;", "#x: 1",
                                           MARK]) + self.optline(r))
                elif k < .84:
                    indent = r.choice(["", "", " ", "  ", "\t", "   "])
                elif k < .87:
                    lines.append(r.choice(["garbage", "x", ": 1", "= 2", "[", "]", "[]"]))
                elif k < .93 and incs:
                    lines.append("[include %s]" % r.choice(incs))
                    if kalico and r.random() < .25:
                        lines.append("var%d: %s" % (r.randint(1, 3), r.choice(["1", "x"])))
                    if r.random() < .8:
                        lines.append(self.header(r))
                else:
                    lines.append(self.optline(r, indent))
        eol = "\r\n" if r.random() < .15 else "\n"
        text = eol.join(lines)
        if r.random() < .8:
            text += eol
        if r.random() < .08:            # a stray carriage return
            i = r.randrange(len(text) + 1)
            text = text[:i] + "\r" + text[i:]
        if r.random() < .03:            # old Mac line ends throughout
            text = text.replace("\r\n", "\n").replace("\n", "\r")
        if r.random() < .02:
            text = "\ufeff" + text
        return text.encode("utf-8")

    def tree(self, r, kalico):
        names = ["i1.cfg", "i2.cfg", "sub/s1.cfg", "sub/s2.cfg", "sub/deep/d1.cfg"]
        specs = names + ["sub/*.cfg", "*.cfg", "i?.cfg", "sub/s[12].cfg", "sub/**/*.cfg",
                         "./i1.cfg", "sub/../i2.cfg"]
        for n in names:
            local = (["s1.cfg", "s2.cfg", "deep/d1.cfg", "../i1.cfg"] if n.startswith("sub/s")
                     else (["sub/s1.cfg", "sub/*.cfg", "i2.cfg"] if n == "i1.cfg" else []))
            self.put(n, self.text(r, local if r.random() < .25 else [], kalico), True)
        data = self.text(r, specs, kalico)
        if b"[include" not in data:
            data += b"[include %s]\n" % r.choice(names).encode()
        self.put("printer.cfg", data, True)

    def run_one(self, name, view, seeds):
        st = dict(trees=0, edits=0, refused=0, kept=0, undone=0, wrong=[])
        for seed in seeds:
            r = random.Random(seed)
            shutil.rmtree(self.cfg)
            os.makedirs(self.cfg)
            self.tree(r, name == "kalico")
            try:
                before = view(self.main)
            except Exception:
                continue                # the firmware would not start with it
            st["trees"] += 1
            snap = os.path.join(self.tmp, "snap")
            shutil.rmtree(snap, ignore_errors=True)
            shutil.copytree(self.cfg, snap, symlinks=True)
            try:
                tree = cfgsave.config_tree(self.main)
            except Exception as e:
                st["wrong"].append((seed, "config_tree raised %r" % e))
                continue
            keys = sorted(set((e["section"], e["option"]) for n in tree if not n["main"]
                              for e in n["entries"]))
            for sec, opt in keys:
                try:
                    done = self.apply({sec: {opt: "NEWV"}})
                except cfgsave.IncludeError as e:
                    st["undone" if "did not read as intended" in str(e) else "refused"] += 1
                    done = None
                except Exception as e:
                    st["wrong"].append((seed, sec, opt, "raised %r" % e))
                    done = None
                if done:
                    st["edits"] += 1
                    try:
                        after = view(self.main)
                    except Exception as e:
                        after = {"unreadable": str(e)}
                    want = dict(before)
                    want[(sec, opt)] = "NEWV"
                    if after != want:
                        diff = {str(k): (want.get(k), after.get(k))
                                for k in set(want) | set(after) if want.get(k) != after.get(k)}
                        st["wrong"].append((seed, sec, opt, diff))
                elif done == []:
                    st["kept"] += 1
                if done is None or done:
                    shutil.rmtree(self.cfg)
                    shutil.copytree(snap, self.cfg, symlinks=True)
                    shutil.rmtree(self.bk, ignore_errors=True)
        return st

    def test_changes_judged_by_the_firmware_readers(self):
        views = _firmware_views()
        if not views:
            self.skipTest("no Klipper or Kalico source tree at hand")
        n = int(os.environ.get("MOTIONCAL_FUZZ_TREES", "120"))
        for name, view in views:
            st = self.run_one(name, view, range(1000, 1000 + n))
            self.assertEqual(st["wrong"][:5], [], "%s: %r" % (name, st))
            self.assertGreater(st["edits"], n // 2, (name, st))
            self.assertGreater(st["refused"], 0, (name, st))


# ---------------------------------------------------------------- the notes
class Notes(Base):
    def setUp(self):
        Base.setUp(self)
        self.data = os.path.join(self.tmp, "data")

    def test_note_of_a_save_and_what_was_written(self):
        self.toolboard()
        got = []
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6}},
                          intent=lambda entries: got.append(
                              cfgsave.includes_note(self.data, entries, "saving", "r1")))
        rec = got[0]
        self.assertEqual(rec["last"]["state"], "saving")
        line = rec["last"]["files"][0]["lines"][0]
        self.assertEqual((line["text"], line["new"], line["value"]),
                         ("run_current: 0.85", "run_current: 0.6", "0.6"))
        self.assertEqual([(m["shown"], m["option"], m["value"]) for m in rec["changed"]],
                         [("nitehawk-36.cfg", "run_current", "0.6")])
        self.assertEqual(cfgsave.includes_load(self.data), rec)
        rec = cfgsave.includes_note(self.data, done, "restored", "r1", "Klipper refused")
        self.assertEqual(rec["changed"], [])
        self.assertEqual(rec["last"]["state"], "restored")

    def test_broken_note_file_reads_as_empty(self):
        os.makedirs(self.data)
        with open(cfgsave.includes_path(self.data), "w") as f:
            f.write("{nonsense")
        self.assertEqual(cfgsave.includes_load(self.data), {"last": None, "changed": []})

    def test_a_line_that_left_its_file_is_said_once(self):
        path = self.toolboard()
        got = []
        done = self.apply({"tmc2209 extruder": {"run_current": 0.6}},
                          intent=lambda entries: got.append(
                              cfgsave.includes_note(self.data, entries, "saving")))
        changed = got[0]["changed"]
        # as saved: nothing to say, the entry stays
        self.assertEqual(cfgsave.includes_gone(self.main, changed), ([], changed))
        # the user copies the maker's file back
        shutil.copyfile(done[0]["backup"], path)
        told, keep = cfgsave.includes_gone(self.main, changed)
        self.assertEqual(len(told), 1)
        self.assertIn("nitehawk-36.cfg no longer has the line MotionCal wrote "
                      "(`run_current: 0.6`)", told[0])
        self.assertIn("is 0.85 now (line 7 of nitehawk-36.cfg), and Klipper uses that", told[0])
        self.assertEqual(keep, [])                      # said once
        self.assertEqual(cfgsave.includes_gone(self.main, keep), ([], []))

    def test_the_documented_undo_is_not_reported_as_a_fault_again_and_again(self):
        path = self.toolboard()
        got = []
        self.apply({"tmc2209 extruder": {"run_current": 0.6}},
                   intent=lambda entries: got.append(
                       cfgsave.includes_note(self.data, entries, "saving")))
        text = self.raw("nitehawk-36.cfg").replace(b"run_current: 0.6\n", b"").replace(
            MARK.encode(), b"")
        with open(path, "wb") as f:
            f.write(text)
        told, keep = cfgsave.includes_gone(self.main, got[0]["changed"])
        self.assertEqual((len(told), keep), (1, []))
        self.assertEqual(cfgsave.includes_gone(self.main, keep), ([], []))

    def test_a_value_edited_by_hand_on_motioncals_line_is_the_users(self):
        path = self.toolboard()
        got = []
        self.apply({"tmc2209 extruder": {"run_current": 0.6}},
                   intent=lambda entries: got.append(
                       cfgsave.includes_note(self.data, entries, "saving")))
        text = self.raw("nitehawk-36.cfg").replace(b"run_current: 0.6\n", b"run_current: 0.7\n")
        with open(path, "wb") as f:
            f.write(text)
        self.assertEqual(cfgsave.includes_gone(self.main, got[0]["changed"]), ([], []))

    def test_yes_no_values_compare_as_klipper_reads_them(self):
        d = cfgsave.differences
        self.assertEqual(d({"s": {"interpolate": "True"}}, {"s": {"interpolate": True}}), [])
        self.assertEqual(d({"s": {"interpolate": False}}, {"s": {"interpolate": False}}), [])
        self.assertEqual(d({"s": {"interpolate": 1}}, {"s": {"interpolate": True}}), [])
        self.assertEqual(len(d({"s": {"interpolate": "False"}}, {"s": {"interpolate": True}})), 1)
        self.assertEqual(len(d({"s": {"interpolate": True}}, {"s": {}})), 1)
        self.assertEqual(d({"s": {"run_current": 0.6}}, {"s": {"run_current": 0.6}}), [])


# ---------------------------------------------------------------- Klipper side
class CmdError(Exception):
    pass


class Gcmd:
    error = CmdError

    def __init__(self, **kw):
        self.p = {k.upper(): str(v) for k, v in kw.items()}
        self.out = []

    def get_int(self, k, default=None, **kw):
        return int(self.p[k]) if k in self.p else default

    def get(self, k, default=None):
        return self.p.get(k, default)

    def respond_info(self, m):
        self.out.append(m)


class _FC(configparser.RawConfigParser):
    pass


class StockLikeConfigfile:
    """Klipper's side as far as it matters here, built like stock Klipper:
    the unsaved values live on configfile.autosave."""
    kind = "stock"

    def __init__(self, main):
        self.main, self.saves = main, 0
        self.autosave = self            # stock: a ConfigAutoSave object
        self.fileconfig = _FC(strict=False)
        self.status_save_pending = {}
        self.save_config_pending = False
        for sec, opts in cfgsave.autosave_options(main).items():
            self.fileconfig.add_section(sec)
            for o, v in opts.items():
                self.fileconfig.set(sec, o, v)

    def set(self, section, option, value):
        if not self.fileconfig.has_section(section):
            self.fileconfig.add_section(section)
        self.fileconfig.set(section, option, str(value))
        pending = dict(self.status_save_pending)
        pending[section] = dict(pending.get(section) or {})
        pending[section][option] = str(value)
        self.status_save_pending = pending
        self.save_config_pending = True

    def get_status(self, eventtime):
        return {"save_config_pending": self.save_config_pending,
                "save_config_pending_items": self.status_save_pending}

    def cmd_SAVE_CONFIG(self, gcmd):
        tree = cfgsave.config_tree(self.main)
        for sec in self.fileconfig.sections():
            for opt in self.fileconfig.options(sec):
                for node in tree:
                    if node["main"]:
                        continue
                    for e in node["entries"]:
                        if e["section"] == sec and e["option"] == opt:
                            raise CmdError("SAVE_CONFIG section '%s' option '%s' conflicts "
                                           "with included value" % (sec, opt))
        with open(self.main) as f:
            text = f.read().split(AUTOSAVE)[0].rstrip("\n") + "\n"
        with open(self.main, "w") as f:
            f.write(text + AUTOSAVE + "".join(
                "#*# [%s]\n%s#*#\n" % (s, "".join(
                    "#*# %s = %s\n" % (o, self.fileconfig.get(s, o))
                    for o in self.fileconfig.options(s))) for s in self.fileconfig.sections()))
        self.saves += 1
        self.status_save_pending, self.save_config_pending = {}, False


class _Wrapper:
    def __init__(self, fc):
        self.fileconfig = fc


class KalicoLikeConfigfile(StockLikeConfigfile):
    """Built like Kalico (and Klipper before 0.13): configfile.autosave is a
    wrapper with .fileconfig, the pending list is on configfile itself."""
    kind = "kalico"

    def __init__(self, main):
        StockLikeConfigfile.__init__(self, main)
        self.autosave = _Wrapper(self.fileconfig)


class FakeGcode:
    def __init__(self):
        self.cmds, self.restarts, self.ran = {}, [], []

    def register_command(self, name, func, desc=None):
        self.cmds[name] = func

    def run_script_from_command(self, script):
        self.ran.append(script)
        self.cmds[script.split()[0]](Gcmd())

    def request_restart(self, how):
        self.restarts.append(how)


class FakePrinter:
    def __init__(self, main, cfg):
        self.main, self.cfg, self.state = main, cfg, "standby"

    def get_start_args(self):
        return {"config_file": self.main}

    def lookup_object(self, name, default=None):
        if name == "configfile":
            return self.cfg
        if name == "print_stats":
            return self
        return default

    def get_status(self, eventtime):
        return {"state": self.state}


class FakeMl:
    Configfile = StockLikeConfigfile

    def __init__(self, main, data_dir):
        self.cfg = self.Configfile(main)
        self.printer = FakePrinter(main, self.cfg)
        self.gcode = FakeGcode()
        self.gcode.register_command("SAVE_CONFIG", self.cfg.cmd_SAVE_CONFIG)
        self.data_dir, self.settings, self.said = data_dir, {}, []
        self._cfg_cache = "x"
        self.inc = incsave.IncludeSaver(self)

    def _msg(self, gcmd, text):
        self.said.append(text)

    def _driver_of(self, name):
        return "tmc2209 " + name, None

    def _settings_now(self):
        return {}

    def _live_driver(self, fields, sec):
        return {}

    def command(self, body, **params):
        """A MotionCal command, registered the way motioncal.py does it."""
        return self.inc.wrap(body)(Gcmd(**params))


class KalicoMl(FakeMl):
    Configfile = KalicoLikeConfigfile


class Saver(Base):
    Ml = FakeMl

    def setUp(self):
        Base.setUp(self)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        self.path = self.toolboard()
        self.before = self.raw("nitehawk-36.cfg")
        self.main_before = self.raw("printer.cfg")
        self.ml = self.Ml(self.main, self.data)

    def save(self, gcmd):
        """What a MotionCal save does: stage, write the record, commit."""
        cfg = incsave.stage(self.ml)
        cfg.set("tmc2209 extruder", "run_current", "0.6")
        cfg.set("tmc2209 extruder", "driver_TOFF", "3")
        cfgsave.finish(self.data, cfgsave.begin(self.data, "driver", "r9", {}, True, "t"),
                       cfgsave.SAVING, want={"tmc2209 extruder": {"run_current": 0.6}})
        incsave.commit(self.ml, gcmd)

    def changed(self):
        return self.before.replace(
            b"run_current: 0.85   # amps\n",
            MARK_TODAY().encode() + b"run_current: 0.85   # amps\nrun_current: 0.6\n")

    def pending(self):
        return self.ml.cfg.get_status(None)["save_config_pending_items"]

    def test_motioncal_is_not_in_front_of_save_config(self):
        self.assertEqual(self.ml.gcode.cmds["SAVE_CONFIG"].__func__,
                         self.ml.Configfile.cmd_SAVE_CONFIG)
        self.assertFalse(hasattr(self.ml.inc, "hook"))
        self.ml.cfg.set("tmc2209 extruder", "run_current", "0.6")   # the user's own
        with self.assertRaises(CmdError) as e:
            self.ml.gcode.run_script_from_command("SAVE_CONFIG")
        self.assertIn("conflicts with included value", str(e.exception))
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual(self.ml.said, [])

    def test_staging_hands_nothing_to_klipper(self):
        got = {}

        def body(gcmd):
            incsave.stage(self.ml).set("tmc2209 extruder", "run_current", "0.6")
            got["pending"] = dict(self.pending())
            got["staged"] = dict(self.ml.inc.staged)
        self.ml.command(body, queue=1)
        self.assertEqual(got["pending"], {})
        self.assertEqual(got["staged"], {("tmc2209 extruder", "run_current"): "0.6"})
        self.assertEqual(self.ml.inc.staged, {})        # emptied when the command ends
        self.assertEqual(self.pending(), {})

    def test_a_command_that_fails_half_way_leaves_nothing_for_a_later_save(self):
        def half(gcmd):
            incsave.stage(self.ml).set("tmc2209 extruder", "run_current", "0.6")
            raise CmdError("something else went wrong")
        with self.assertRaises(CmdError):
            self.ml.command(half, save=1, includes=1)

        def other(gcmd):
            incsave.stage(self.ml).set("printer", "max_velocity", "300")
            incsave.commit(self.ml, gcmd)
        self.ml.command(other, save=1)
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertNotIn(b"run_current = 0.6", self.raw("printer.cfg"))
        self.assertIn(b"max_velocity = 300", self.raw("printer.cfg"))

    def test_without_consent_nothing_is_changed_and_the_change_is_shown(self):
        with self.assertRaises(CmdError) as e:
            self.ml.command(self.save, save=1)
        msg = str(e.exception)
        self.assertIn("MotionCal changes this line in nitehawk-36.cfg: `run_current: 0.85` "
                      "becomes `run_current: 0.6`; the old line is kept above it as a comment "
                      "and a copy of the file goes to", msg)
        self.assertIn("INCLUDES=1", msg)
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual(self.raw("printer.cfg"), self.main_before)
        self.assertEqual((self.ml.cfg.saves, self.pending()), (0, {}))
        self.assertFalse(os.path.exists(self.bk))

    def test_with_consent_the_value_goes_into_the_file_and_the_rest_to_klipper(self):
        self.ml.command(self.save, save=1, includes=1)
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.changed())
        # run_current never went to Klipper; the option no file sets did
        self.assertEqual(self.ml.cfg.saves, 1)
        block = self.raw("printer.cfg").split(b"SAVE_CONFIG")[1]
        self.assertIn(b"driver_toff = 3", block)
        self.assertNotIn(b"run_current", block)
        self.assertEqual(self.ml.gcode.restarts, [])        # SAVE_CONFIG restarts
        copies = os.listdir(self.bk)
        self.assertEqual(len(copies), 1)
        with open(os.path.join(self.bk, copies[0]), "rb") as f:
            self.assertEqual(f.read(), self.before)
        self.assertIn("MotionCal changes this line in nitehawk-36.cfg", self.ml.said[0])
        self.assertTrue(any("To undo, delete the new line" in s for s in self.ml.said))
        rec = cfgsave.load(self.data)
        self.assertEqual(rec["state"], cfgsave.SAVING)
        self.assertTrue(any("nitehawk-36.cfg changed" in n for n in rec["notes"]))
        self.assertIsNone(self.ml._cfg_cache)
        note = cfgsave.includes_load(self.data)
        self.assertEqual((note["last"]["state"], note["last"]["req"]), ("saving", "r9"))
        told = self.ml.inc.after_restart()
        self.assertEqual(len(told), 1)
        self.assertIn("The last save changed nitehawk-36.cfg: line 7, `run_current: 0.85` "
                      "became `run_current: 0.6`", told[0])
        self.assertEqual(cfgsave.includes_load(self.data)["last"]["state"], "saved")
        self.assertEqual(self.ml.inc.after_restart(), [])       # said once

    def test_only_included_files_changed_means_motioncal_asks_for_the_restart(self):
        def body(gcmd):
            incsave.stage(self.ml).set("tmc2209 extruder", "run_current", "0.6")
            incsave.commit(self.ml, gcmd)
        self.ml.command(body, save=1, includes=1)
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.changed())
        self.assertEqual(self.raw("printer.cfg"), self.main_before)
        self.assertEqual((self.ml.cfg.saves, self.ml.gcode.restarts, self.ml.gcode.ran),
                         (0, ["restart"], []))

    def test_the_users_own_unsaved_values_are_saved_with_it_as_before(self):
        self.ml.cfg.set("extruder", "pid_kp", "25")         # e.g. after PID_CALIBRATE

        def body(gcmd):
            incsave.stage(self.ml).set("tmc2209 extruder", "run_current", "0.6")
            incsave.commit(self.ml, gcmd)
        self.ml.command(body, save=1, includes=1)
        self.assertEqual((self.ml.cfg.saves, self.ml.gcode.restarts), (1, []))
        self.assertIn(b"pid_kp = 25", self.raw("printer.cfg"))

    def test_fingerprint_from_the_page_must_fit_the_fresh_plan(self):
        plan = self.ml.inc.plan({"tmc2209 extruder": {"run_current": "0.6"}})
        digest = cfgsave.plan_digest(plan["edits"])
        # the file changes after the page showed the line
        with open(self.path, "wb") as f:
            f.write(b"# a new first line\n" + self.before)
        with self.assertRaises(CmdError) as e:
            self.ml.command(self.save, includes=digest)
        self.assertIn("not the ones that were shown", str(e.exception))
        self.assertIn("nothing was changed", str(e.exception))
        self.assertEqual(self.raw("nitehawk-36.cfg"), b"# a new first line\n" + self.before)
        self.assertEqual(self.pending(), {})
        # with the fingerprint of what is true now, it goes through
        plan = self.ml.inc.plan({"tmc2209 extruder": {"run_current": "0.6"}}, fresh=True)
        self.ml.command(self.save, includes=cfgsave.plan_digest(plan["edits"]))
        self.assertIn(b"\nrun_current: 0.6\n", self.raw("nitehawk-36.cfg"))

    def test_klipper_refusing_puts_the_file_back_and_withdraws_the_values(self):
        self.put("other.cfg", "[extruder]\npid_kp: 20\n")
        with open(self.main, "a") as f:
            f.write("[include other.cfg]\n")
        main_before = self.raw("printer.cfg")
        self.ml.cfg.set("extruder", "pid_kp", "25")     # the user's, in an included file
        self.ml.cfg.set("stepper_z", "position_endstop", "0.1")
        with self.assertRaises(CmdError) as e:
            self.ml.command(self.save, save=1, includes=1)
        self.assertIn("option 'pid_kp' conflicts with included value", str(e.exception))
        self.assertIn("nitehawk-36.cfg put back as it was", str(e.exception))
        self.assertNotIn("stay in Klipper's list", str(e.exception))
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual(self.raw("printer.cfg"), main_before)
        # Klipper's list holds the user's values and nothing of MotionCal's
        self.assertEqual(self.pending(), {"extruder": {"pid_kp": "25"},
                                          "stepper_z": {"position_endstop": "0.1"}})
        self.assertTrue(self.ml.cfg.save_config_pending)
        self.assertFalse(self.ml.cfg.fileconfig.has_section("tmc2209 extruder"))
        note = cfgsave.includes_load(self.data)
        self.assertEqual((note["last"]["state"], note["changed"]), ("restored", []))

    def test_withdrawing_puts_back_what_klipper_held_before(self):
        # a value saved earlier (in the block) and one the user has unsaved
        with open(self.main, "a") as f:
            f.write(AUTOSAVE + "#*# [printer]\n#*# max_velocity = 250\n")
        ml = self.Ml(self.main, self.data)
        ml.cfg.set("printer", "square_corner_velocity", "7")
        ml.cfg.set("input_shaper", "shaper_freq_x", "50")
        ml.gcode.cmds["SAVE_CONFIG"] = lambda gcmd: (_ for _ in ()).throw(CmdError("disk full"))

        def body(gcmd):
            cfg = incsave.stage(ml)
            cfg.set("printer", "max_velocity", "300")           # over a saved value
            cfg.set("printer", "square_corner_velocity", "9")   # over the user's unsaved one
            cfg.set("printer", "max_accel_new", "1")            # new option, known section
            cfg.set("bed_mesh", "speed", "100")                 # new section
            incsave.commit(ml, gcmd)
        with self.assertRaises(CmdError) as e:
            ml.command(body, save=1)
        self.assertIn("disk full", str(e.exception))
        fc = ml.cfg.fileconfig
        self.assertEqual(fc.get("printer", "max_velocity"), "250")
        self.assertEqual(fc.get("printer", "square_corner_velocity"), "7")
        self.assertFalse(fc.has_option("printer", "max_accel_new"))
        self.assertFalse(fc.has_section("bed_mesh"))
        self.assertEqual(ml.cfg.get_status(None)["save_config_pending_items"],
                         {"printer": {"square_corner_velocity": "7"},
                          "input_shaper": {"shaper_freq_x": "50"}})
        self.assertTrue(ml.cfg.save_config_pending)

    def test_withdrawing_from_an_empty_list_leaves_it_empty(self):
        self.ml.gcode.cmds["SAVE_CONFIG"] = lambda gcmd: (_ for _ in ()).throw(CmdError("no"))

        def body(gcmd):
            incsave.stage(self.ml).set("printer", "max_velocity", "300")
            incsave.commit(self.ml, gcmd)
        with self.assertRaises(CmdError):
            self.ml.command(body, save=1)
        self.assertEqual(self.pending(), {})
        self.assertFalse(self.ml.cfg.save_config_pending)
        self.assertEqual(self.ml.cfg.fileconfig.sections(), [])

    def test_a_firmware_built_differently_is_said(self):
        class Odd:                  # holds its unsaved values some other way
            def set(self, *a):
                pass

            def get_status(self, eventtime):
                return {"save_config_pending": False, "save_config_pending_items": {}}
        self.ml.printer.cfg = Odd()
        self.ml.gcode.cmds["SAVE_CONFIG"] = lambda g: (_ for _ in ()).throw(CmdError("no"))

        def body(gcmd):
            incsave.stage(self.ml).set("printer", "max_velocity", "300")
            incsave.commit(self.ml, gcmd)
        with self.assertRaises(CmdError) as e:
            self.ml.command(body, save=1)
        self.assertIn("stay in Klipper's list of unsaved values until the next restart",
                      str(e.exception))

    def test_a_refused_file_is_said_with_the_line(self):
        self.put("b.cfg", "[tmc2209 extruder]\nrun_current: 0.5\n")
        with open(self.main, "a") as f:
            f.write("[include b.cfg]\n")
        with self.assertRaises(CmdError) as e:
            self.ml.command(self.save, save=1, includes=1)
        self.assertIn("more than one place", str(e.exception))
        self.assertIn("line 7 of nitehawk-36.cfg", str(e.exception))
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual(self.pending(), {})

    def test_nothing_in_an_included_file_is_klippers_save_as_before(self):
        def body(gcmd):
            incsave.stage(self.ml).set("printer", "max_velocity", "300")
            incsave.commit(self.ml, gcmd)
        self.ml.command(body, save=1)
        self.assertEqual((self.ml.cfg.saves, self.ml.gcode.ran), (1, ["SAVE_CONFIG"]))
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertFalse(os.path.exists(self.bk))
        self.assertFalse(os.path.exists(cfgsave.includes_path(self.data)))

    def test_a_failed_proof_by_the_firmware_reader_changes_nothing(self):
        calls = []

        def reader():
            def read(main):
                calls.append(1)
                got = cfgsave.read_merged(main)
                if len(calls) > 2:      # (the first call tries the reader out)
                    got["printer"]["kinematics"] = "other"
                return got
            read(self.main)
            return read
        self.ml.inc._reader = reader
        with self.assertRaises(CmdError) as e:
            self.ml.command(self.save, save=1, includes=1)
        self.assertIn("did not read as intended", str(e.exception))
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual((self.ml.cfg.saves, self.pending()), (0, {}))

    def test_code_without_motioncals_list_saves_as_before(self):
        class Old:
            printer, gcode = self.ml.printer, self.ml.gcode
        self.assertIs(incsave.stage(Old), self.ml.cfg)
        incsave.stage(Old).set("printer", "max_velocity", "300")
        incsave.commit(Old, Gcmd())
        self.assertEqual(self.ml.cfg.saves, 1)

    def test_the_checks_that_run_before_anything_is_set(self):
        inc = self.ml.inc
        # the dashboard asking, or a change going onto the waiting list
        self.assertEqual(inc.in_includes("tmc2209 extruder", ["run_current"]), [])
        got = []
        self.ml.command(lambda g: got.extend(
            inc.in_includes("tmc2209 extruder", ["run_current"])), queue=1)
        self.assertEqual(got, [])
        # a save at once without INCLUDES=: stop, and say what to add
        self.ml.command(lambda g: got.extend(
            inc.in_includes("tmc2209 extruder", ["run_current"])), save=1)
        self.assertEqual(len(got), 1)
        self.assertIn("run_current (line 7 of nitehawk-36.cfg; MotionCal can write the new "
                      "value there: add INCLUDES=1", got[0])
        del got[:]
        self.ml.command(lambda g: got.extend(
            inc.in_includes("tmc2209 extruder", ["run_current"])), save=1, includes=1)
        self.assertEqual(got, [])
        # a file MotionCal will not change: always
        self.put("b.cfg", "[tmc2209 extruder]\nrun_current: 0.5\n")
        with open(self.main, "a") as f:
            f.write("[include b.cfg]\n")
        inc.tree(True)
        self.assertEqual(inc.in_includes("tmc2209 extruder", ["run_current"]),
                         ["run_current (line 7 of nitehawk-36.cfg and line 2 of b.cfg, "
                          "set more than once)"])

    def test_what_each_waiting_change_will_save(self):
        w = self.ml.inc.wants
        self.assertEqual(w({"kind": "limits", "accel": 9000.0}), {"printer": {"max_accel": "9000"}})
        # 0.44.0: no damping in the row is saved as Klipper's default 0.1
        self.assertEqual(w({"kind": "shaper", "axis": "X", "pick": ["mzv", 50, None]}),
                         {"input_shaper": {"shaper_type_x": "mzv", "shaper_freq_x": "50.0",
                                           "damping_ratio_x": "0.100"}})
        self.ml._shaper_types = lambda: (("mzv",), ("smooth_mzv",))
        self.assertEqual(w({"kind": "shaper", "axis": "Y", "pick": ["smooth_mzv", 40.0, 0.1]}),
                         {"input_shaper": {"shaper_type_y": "smooth_mzv", "shaper_freq_y": "40.0",
                                           "smoother_freq_y": "40.0", "damping_ratio_y": "0.100"}})
        self.assertEqual(w({"kind": "motor", "section": "motioncal_driver stepper_x",
                            "options": {"motor": "x", "voltage": 24}}),
                         {"motioncal_driver stepper_x": {"motor": "x", "voltage": "24"}})
        self.assertEqual(w({"kind": "driver", "stepper": "extruder",
                            "tuned": {"toff": 3, "hstrt": 5}}),
                         {"tmc2209 extruder": {"driver_toff": "3", "driver_hstrt": "5"}})
        self.assertEqual(w({"kind": "stealth", "stepper": "stepper_z",
                            "values": {"pwm_ofs": 30, "pwm_grad": 4}}),
                         {"tmc2209 stepper_z": {"driver_pwm_ofs": "30", "driver_pwm_grad": "4"}})
        self.assertEqual(w({"kind": "homing", "want": {"tmc2209 stepper_x": {"driver_SGTHRS": 80}}}),
                         {"tmc2209 stepper_x": {"driver_sgthrs": "80"}})
        self.assertEqual(w({"kind": "extruder", "section": "tmc2209 extruder", "values": {},
                            "want": {"tmc2209 extruder": {"run_current": 0.6, "interpolate": True}}}),
                         {"tmc2209 extruder": {"run_current": "0.6", "interpolate": "True"}})
        self.assertEqual(w({"kind": "driver"}), {})         # unreadable: no guess

    def test_the_common_save_is_checked_before_anything_is_changed(self):
        items = [{"key": "extruder", "kind": "extruder", "title": "extruder: 0.6 A",
                  "section": "tmc2209 extruder", "values": {},
                  "want": {"tmc2209 extruder": {"run_current": 0.6}}},
                 {"key": "limits", "kind": "limits", "accel": 9000}]
        with self.assertRaises(ValueError) as e:
            self.ml.inc.check_items(items, None)
        self.assertIn("`run_current: 0.85` becomes `run_current: 0.6`", str(e.exception))
        self.assertIn("INCLUDES=1", str(e.exception))
        with self.assertRaises(ValueError) as e:
            self.ml.inc.check_items(items, "0123456789ab")
        self.assertIn("not the ones that were shown", str(e.exception))
        edits = self.ml.inc.check_items(items, "1")
        self.assertEqual([(x["shown"], x["line"]) for x in edits], [("nitehawk-36.cfg", 7)])
        self.assertEqual(self.ml.inc.check_items(items, cfgsave.plan_digest(edits)), edits)
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.before)
        self.assertEqual(self.ml.inc.check_items(items[1:], None), [])

    def test_what_the_dashboard_is_told(self):
        self.ml.inc.check_every = 0.        # the test does not wait a second
        st = self.ml.inc.status()
        self.assertEqual((st["any"], st["edits"], st["blocked"], st["gone"], st["digest"]),
                         (True, [], [], [], ""))
        cfgsave.pending_add(self.data, {"key": "extruder", "kind": "extruder",
                                        "title": "extruder: 0.6 A", "values": {},
                                        "section": "tmc2209 extruder",
                                        "want": {"tmc2209 extruder": {"run_current": 0.6}}})
        st = self.ml.inc.status()                   # at once
        self.assertEqual(st["edits"], [{"key": "extruder", "shown": "nitehawk-36.cfg",
                                        "line": 7, "last": 7, "text": "run_current: 0.85",
                                        "new": "run_current: 0.6",
                                        "section": "tmc2209 extruder",
                                        "option": "run_current"}])
        plan = self.ml.inc.plan({"tmc2209 extruder": {"run_current": "0.6"}})
        self.assertEqual(st["digest"], cfgsave.plan_digest(plan["edits"]))
        # the file changes on disk: read again, line number and fingerprint follow
        time.sleep(0.01)
        with open(self.path, "wb") as f:
            f.write(b"# new first line\n" + self.before)
        st2 = self.ml.inc.status()
        self.assertEqual(st2["edits"][0]["line"], 8)
        self.assertNotEqual(st2["digest"], st["digest"])
        # a second file sets it too: blocked, with the reason
        self.put("b.cfg", "[tmc2209 extruder]\nrun_current: 0.5\n")
        with open(self.main, "a") as f:
            f.write("[include b.cfg]\n")
        st = self.ml.inc.status()
        self.assertEqual(st["edits"], [])
        self.assertEqual(st["blocked"][0]["key"], "extruder")
        self.assertIn("more than one place", st["blocked"][0]["why"])
        self.assertEqual(st["no"], {})
        # a setting a dialog saves without asking first: said beforehand
        self.put("c.cfg", "[printer]\nmax_accel: 1\n")
        self.put("d.cfg", "[printer]\nmax_accel: 2\n")
        with open(self.main, "a") as f:
            f.write("[include c.cfg]\n[include d.cfg]\n")
        st = self.ml.inc.status()
        self.assertEqual(list(st["no"]), ["printer/max_accel"])
        self.assertIn("line 2 of c.cfg; line 2 of d.cfg", st["no"]["printer/max_accel"])

    def test_a_plan_the_list_did_not_show_is_shown_after_the_refusal(self):
        # a waiting change whose values MotionCal cannot tell beforehand
        cfgsave.pending_add(self.data, {"key": "odd", "kind": "odd", "title": "odd"})
        self.assertEqual(self.ml.inc.status()["edits"], [])
        with self.assertRaises(CmdError):
            self.ml.command(self.save)              # the save knows: refused, nothing changed
        st = self.ml.inc.status()
        self.assertEqual([(e["key"], e["new"]) for e in st["edits"]], [(None, "run_current: 0.6")])
        self.ml.command(self.save, includes=st["digest"])
        self.assertEqual(self.raw("nitehawk-36.cfg"), self.changed())

    def test_files_are_not_looked_at_while_a_print_runs(self):
        inc = self.ml.inc
        inc.check_every = 0.
        first = inc.tree()
        self.ml.printer.state = "printing"
        with open(self.path, "ab") as f:
            f.write(b"\n# changed\n")
        real, n = os.stat, []
        os.stat = lambda *a, **k: (n.append(a), real(*a, **k))[1]
        try:
            self.assertIs(inc.tree(), first)
            st = inc.status()
            before_pending = len(n)
            self.assertIs(inc.status(), st)
        finally:
            os.stat = real
        # no config file is looked at (the waiting list's own file is)
        self.assertTrue(n)
        self.assertFalse([a for a in n if str(a[0]).startswith(self.cfg)], n)
        del before_pending
        self.ml.printer.state = "complete"
        self.assertIsNot(inc.tree(), first)
        self.assertIsNot(inc.tree(True), inc.tree(True))    # a save always reads now

    def test_files_are_looked_at_once_a_second_at_most(self):
        inc = self.ml.inc
        first = inc.tree()
        with open(self.path, "ab") as f:
            f.write(b"\n# changed\n")
        self.assertIs(inc.tree(), first)            # within the second: as read
        inc.check_every = 0.
        self.assertIsNot(inc.tree(), first)
        again = inc.tree()
        self.assertIs(inc.tree(), again)            # unchanged files are not read again

    def test_a_new_file_a_wildcard_matches_is_noticed(self):
        self.put("printer.cfg", "[include nitehawk-36.cfg]\n[include extra/*.cfg]\n"
                 "[printer]\nkinematics: none\n")
        os.makedirs(os.path.join(self.cfg, "extra"))
        ml = self.Ml(self.main, self.data)
        ml.inc.check_every = 0.
        self.assertEqual(len(ml.inc.tree()), 2)
        time.sleep(0.01)
        self.put("extra/new.cfg", "[printer]\nmax_accel: 5\n")
        self.assertEqual(len(ml.inc.tree()), 3)

    def test_any_is_false_without_such_a_file(self):
        self.put("printer.cfg", "[include macros.cfg]\n[printer]\nkinematics: none\n")
        self.put("macros.cfg", "[gcode_macro A]\ngcode:\n  G28\n")
        self.assertFalse(self.Ml(self.main, self.data).inc.status()["any"])
        self.put("macros.cfg", "[autotune_tmc stepper_x]\nmotor: m\n")
        self.assertTrue(self.Ml(self.main, self.data).inc.status()["any"])

    def test_a_line_that_left_its_file_is_told_once_and_can_be_dismissed(self):
        self.ml.command(self.save, save=1, includes=1)
        self.ml.inc.after_restart()
        copy = os.path.join(self.bk, os.listdir(self.bk)[0])
        shutil.copyfile(copy, self.path)            # the maker's file is back
        ml = self.Ml(self.main, self.data)
        told = ml.inc.after_restart()
        self.assertEqual(len(told), 1)
        self.assertIn("is 0.85 now", told[0])
        self.assertEqual(ml.inc.status()["gone"], told)
        ml.inc.seen()
        self.assertEqual(ml.inc.status()["gone"], [])
        self.assertEqual(self.Ml(self.main, self.data).inc.after_restart(), [])   # next start


class SaverKalicoLike(Saver):
    """The same with the unsaved values held the way Kalico holds them."""
    Ml = KalicoMl


def MARK_TODAY():
    return cfgsave.MOVED_MARK % time.strftime("%Y-%m-%d")


if __name__ == "__main__":
    unittest.main()
