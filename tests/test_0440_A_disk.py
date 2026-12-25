"""0.44.0, helper A: free space, the data folder's size, deleting a run
(finding 43), elapsed time in the status, data folder per printer (42),
no empty run folder after a refused TAG."""
import importlib.util
import os
import tempfile
import time
import types
import unittest

from motioncal import webapi

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_disk", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class CmdError(Exception):
    pass


class Req:
    error = CmdError

    def __init__(self, **p):
        self.params, self.result = p, None

    def get_str(self, k, default=None):
        return str(self.params.get(k, default))

    def send(self, d):
        self.result = d


def make_web(data_dir):
    w = webapi.WebAPI.__new__(webapi.WebAPI)
    w.ml = types.SimpleNamespace(data_dir=data_dir, offload=None)
    w.log, w.task, w.started = [], None, None
    w.live_runs, w._free, w._count, w._count_at, w._counting = set(), None, None, None, False
    return w


def make_run(data_dir, rid, mb=1):
    d = os.path.join(data_dir, "runs", rid, "raw")
    os.makedirs(d)
    with open(os.path.join(d, "a.npz"), "wb") as f:
        f.write(b"\0" * int(mb * webapi.MB))
    with open(os.path.join(data_dir, "runs", rid, "meta.json"), "w") as f:
        f.write("{}")
    rep = os.path.join(data_dir, "reports")
    os.makedirs(rep, exist_ok=True)
    for ext_ in ("html", "zip"):
        with open(os.path.join(rep, "MotionCal-%s.%s" % (rid, ext_)), "wb") as f:
            f.write(b"\0" * 1000)


class DeleteRun(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        make_run(self.d, "20261201-100000", 2)
        make_run(self.d, "20261202-100000", 1)
        with open(os.path.join(self.d, "reports",
                               "MotionCal-compare-20261201-100000-vs-20261202-100000.html"),
                  "w") as f:
            f.write("x")
        self.w = make_web(self.d)

    def test_deletes_folder_report_and_zip(self):
        r = Req(run="20261201-100000")
        self.w._ep_delete_run(r)
        self.assertEqual(r.result["deleted"], "20261201-100000")
        self.assertAlmostEqual(r.result["freed_mb"], 2.0, delta=0.05)
        self.assertEqual(os.listdir(os.path.join(self.d, "runs")), ["20261202-100000"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.d, "reports"))), [
            "MotionCal-20261202-100000.html", "MotionCal-20261202-100000.zip",
            "MotionCal-compare-20261201-100000-vs-20261202-100000.html"])

    def test_refusals(self):
        for rid, text in (("../printer", 'MotionCal: "../printer" is not a run id'),
                          ("2026121-0823437", "is not a run id"),
                          ("20261218-082343/../..", "is not a run id"),
                          ("20200101-000000", "MotionCal: run 20200101-000000 not found")):
            with self.assertRaises(CmdError) as cm:
                self.w._ep_delete_run(Req(run=rid))
            self.assertIn(text, str(cm.exception))
        self.w.live_runs.add("20261202-100000")
        with self.assertRaises(CmdError) as cm:
            self.w._ep_delete_run(Req(run="20261202-100000"))
        self.assertEqual(str(cm.exception), "MotionCal: run 20261202-100000 belongs to "
                         "the test that is running now; delete it when the test has "
                         "ended")
        self.assertEqual(len(os.listdir(os.path.join(self.d, "runs"))), 2)

    def test_a_link_is_removed_not_followed(self):
        outside = tempfile.mkdtemp()
        with open(os.path.join(outside, "keep.txt"), "w") as f:
            f.write("x")
        os.symlink(outside, os.path.join(self.d, "runs", "20261203-100000"))
        self.w.delete_run("20261203-100000")
        self.assertTrue(os.path.exists(os.path.join(outside, "keep.txt")))
        self.assertFalse(os.path.lexists(os.path.join(self.d, "runs", "20261203-100000")))

    def test_console_command_needs_confirm(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.web = self.w
        said = []
        ml._msg = lambda gcmd, text: said.append(text)

        class G:
            error = CmdError

            def __init__(self, **p):
                self.p = p

            def get(self, k, d=None):
                return self.p.get(k, d)

            def get_int(self, k, d=0, **kw):
                return int(self.p.get(k, d))
        ml.cmd_MOTIONCAL_DELETE_RUN(G(RUN="20261201-100000"))
        self.assertIn("Repeat with CONFIRM=1", said[-1])
        self.assertEqual(len(os.listdir(os.path.join(self.d, "runs"))), 2)
        ml.cmd_MOTIONCAL_DELETE_RUN(G(RUN="20261201-100000", CONFIRM=1))
        self.assertTrue(said[-1].startswith("run 20261201-100000 deleted ("))
        with self.assertRaises(CmdError):
            ml.cmd_MOTIONCAL_DELETE_RUN(G(RUN="bad", CONFIRM=1))


class Space(unittest.TestCase):
    def test_status_disk_and_count(self):
        d = tempfile.mkdtemp()
        make_run(d, "20261201-100000", 1)
        w = make_web(d)
        st = w.disk_status()
        self.assertIsInstance(st["free_mb"], float)
        self.assertIsNotNone(st["checked"])
        for _ in range(100):              # the count runs in its own thread
            if not w._counting:
                break
            time.sleep(0.02)
        st = w.disk_status()
        self.assertEqual(st["runs"], 1)
        self.assertAlmostEqual(st["data_mb"], 1.0, delta=0.05)

    def test_refusal_below_300_mb(self):
        w = make_web(tempfile.mkdtemp())
        orig = webapi.free_mb
        try:
            webapi.free_mb = lambda p: 250.7
            self.assertEqual(w.space_refusal(), "MotionCal: only 250 MB free on the "
                             "printer's storage; a test needs about 100 MB. Delete old "
                             "runs in History (or other files) first.")
            webapi.free_mb = lambda p: 300.0
            self.assertIsNone(w.space_refusal())
            webapi.free_mb = lambda p: None     # unknown: not refused
            self.assertIsNone(w.space_refusal())
        finally:
            webapi.free_mb = orig

    def test_free_mb_of_a_folder_not_made_yet(self):
        self.assertIsInstance(webapi.free_mb(os.path.join(tempfile.mkdtemp(), "a", "b")),
                              float)

    def test_run_refused_before_anything_happens(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.web = types.SimpleNamespace(space_refusal=lambda: "MotionCal: only 12 MB free")
        steps = []
        ml._check_memory = lambda g, t: steps.append("memory")
        ml._new_run = lambda t, g: steps.append("new run")

        class G:
            error = CmdError
        with self.assertRaises(CmdError) as cm:
            ml._execute_run(G(), ["shaper_x"])
        self.assertEqual(str(cm.exception), "MotionCal: only 12 MB free")
        self.assertEqual(steps, [])


class Elapsed(unittest.TestCase):
    def test_elapsed_by_the_printers_clock(self):
        tmp = tempfile.mkdtemp()

        class Printer:
            def lookup_object(self, n, default=None):
                return self if n == "webhooks" else default

            def register_endpoint(self, p, cb):
                pass

            def register_event_handler(self, *a):
                pass

            def get_start_args(self):
                return {"config_file": os.path.join(tmp, "printer.cfg")}
        ml = types.SimpleNamespace(
            printer=Printer(), reactor=None, data_dir=os.path.join(tmp, "MotionCal"),
            version="t", info=None, phase=types.SimpleNamespace(
                engine=None, error=None, store=types.SimpleNamespace(notes={})))
        w = webapi.WebAPI(ml, types.SimpleNamespace(getlist=lambda k, d: [],
                                                    getboolean=lambda k, d: True))
        st = w.get_status(0)
        self.assertIsNone(st["elapsed"])
        self.assertIn("free_mb", st["disk"])
        w.begin("run x")
        w.started -= 12.
        self.assertAlmostEqual(w.get_status(0)["elapsed"], 12., delta=0.5)


class DataFolder(unittest.TestCase):
    def test_folder_of_the_running_printer_cfg(self):
        p = types.SimpleNamespace(get_start_args=lambda: {
            "config_file": "/home/pi/printer_2_data/config/printer.cfg"})
        self.assertEqual(ext._default_data_dir(p),
                         "/home/pi/printer_2_data/config/MotionCal")
        p = types.SimpleNamespace(get_start_args=lambda: {})
        self.assertEqual(ext._default_data_dir(p), "~/printer_data/config/MotionCal")


class RefusedTag(unittest.TestCase):
    def test_no_empty_run_folder(self):
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.data_dir = tempfile.mkdtemp()

        class G:
            error = CmdError

            def get(self, k, d=None):
                return "bad tag!" if k == "TAG" else d
        with self.assertRaises(CmdError):
            ml._new_run(["shaper_x"], G())
        self.assertFalse(os.path.exists(os.path.join(ml.data_dir, "runs")))


if __name__ == "__main__":
    unittest.main()
