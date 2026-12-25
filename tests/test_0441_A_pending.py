"""0.44.1 helper A: the waiting list (klippy_extras/motioncal.py).

MC-04: a change Discard could not put back is kept apart (original value,
reason), shown to the dashboard, retried by the next Discard, and Save is
refused while one is left.
MC-05: a temporary change over a waiting one of the same setting is said
with both values, the waiting item is marked, and Save refuses the waiting
value unless it is queued again or KEEP_QUEUED=1 is given.

This file may be distributed under the terms of the GNU GPLv3 license."""
import os
import sys
import types
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import test_driver_report as T                       # noqa: E402
from motioncal import cfgsave                        # noqa: E402

dr = T.dr


def _get_float(self, k, default=T.CmdError, **kw):
    v = self.get(k, default)
    return v if v is default else float(v)


class Gcmd(T.Gcmd):
    get_float = _get_float


class Fakes(T.Base):
    """The stand-ins for the waiting-list tests (no tests of its own)."""
    FIELDS = T.COOL_FIELDS

    def setUp(self):
        super().setUp()
        ml = self.ml
        th = types.SimpleNamespace(acc=3000.)
        th.get_status = lambda t: {"max_accel": th.acc}
        self.printer.objs["toolhead"] = th
        self.th = th
        run0 = ml.gcode.run_script_from_command

        def run(s):
            if s.startswith("SET_VELOCITY_LIMIT"):
                ml.gcode.sent.append(s)
                th.acc = float(s.split("ACCEL=")[1])
                return
            return run0(s)
        ml.gcode.run_script_from_command = run
        ml._toolhead = lambda: th
        ml._apply_guard = lambda g: None
        ml._in_includes = lambda *a: []
        ml._msg = lambda g, t: g.respond_info(t)

    def saved(self):
        return "SAVE_CONFIG" in self.ml.gcode.sent


class Pending(Fakes):
    def queue_drivers(self):
        dr.cmd_set(self.ml, Gcmd(stepper="stepper_x,stepper_y", confirm=1, queue=1,
                                 autotune_off=1))

    # ---- MC-04
    def test_failed_put_back_is_kept_and_blocks_save(self):
        self.queue_drivers()
        self.ml.gcode.refuse = "semin"
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        text = str(cm.exception)
        self.assertIn("could not put back", text)
        self.assertIn("field refused", text)
        self.assertIn("Save is refused", text)
        self.assertIn("restart Klipper", text)
        # nothing waits to be saved any more (no half-back value can be saved)
        self.assertEqual(self.pending(), [])
        # the dashboard sees both failures, with the reason and the old value
        self.ml._pending_cache = None
        rows = self.ml.cfg_pending()
        self.assertEqual([r["kind"] for r in rows], ["undo_failed", "undo_failed"])
        self.assertEqual(rows[0]["failed_key"], "driver:stepper_x")
        self.assertEqual(rows[0]["failed_kind"], "driver")
        self.assertEqual(rows[0]["before"], {"toff": 1, "semin": 2})
        self.assertEqual(rows[0]["reason"], "field refused")
        self.assertIn("NOT put back", rows[0]["title"])
        # Save says why and what to do; nothing is saved
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("could not be put back", str(cm.exception))
        self.assertIn("Discard again", str(cm.exception))
        self.assertFalse(self.saved())
        # a new change queued meanwhile does not get past it either
        g = Gcmd(accel=5000, queue=1)
        self.ml.cmd_MOTIONCAL_LIMITS_APPLY(g)
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("still in use", str(cm.exception))
        self.assertFalse(self.saved())
        self.assertEqual(self.cfg.sets, [])
        # Discard again: everything goes back, the list is clear
        self.ml.gcode.refuse = None
        g = Gcmd()
        self.ml.cmd_MOTIONCAL_DISCARD_PENDING(g)
        self.assertEqual(self.fields("stepper_x")["semin"], 2)
        self.assertEqual(self.fields("stepper_y")["semin"], 2)
        self.assertEqual(self.th.acc, 3000.)
        self.assertIn("back to what it was", g.out[-1])
        self.ml._pending_cache = None
        self.assertEqual(self.ml.cfg_pending(), [])
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("nothing is waiting", str(cm.exception))

    def test_a_restart_forgets_them(self):
        self.queue_drivers()
        self.ml.gcode.refuse = "semin"
        with self.assertRaises(T.CmdError):
            self.ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        fresh = T.ext.MotionCal.__new__(T.ext.MotionCal)
        fresh.data_dir = self.ml.data_dir
        self.assertEqual(fresh.cfg_undo_failed(), [])

    def test_kinds_without_a_way_back(self):
        cfgsave.pending_add(self.ml.data_dir, {"key": "motor:stepper_x", "kind": "motor",
                                               "title": "stepper_x motor"})
        cfgsave.pending_add(self.ml.data_dir, {"key": "odd", "kind": "odd",
                                               "title": "something odd"})
        g = Gcmd()
        with self.assertRaises(T.CmdError) as cm:
            self.ml.cmd_MOTIONCAL_DISCARD_PENDING(g)
        self.assertIn("dropped: stepper_x motor", g.out[0])
        self.assertIn("something odd (MotionCal has no way back", str(cm.exception))

    # ---- MC-05
    def test_temporary_limit_over_a_waiting_one(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=8000, queue=1))
        g = Gcmd(accel=5000)
        ml.cmd_MOTIONCAL_LIMITS_APPLY(g)
        self.assertEqual(self.th.acc, 5000.)
        said = " ".join(g.out)
        self.assertIn("8000 mm/s^2 is waiting to be saved", said)
        self.assertIn("now runs 5000 mm/s^2", said)
        self.assertIn("KEEP_QUEUED=1", said)
        ml._pending_cache = None
        row = ml.cfg_pending()[0]
        self.assertEqual(row["live_differs"]["queued"], "8000 mm/s^2")
        self.assertEqual(row["live_differs"]["live"], "5000 mm/s^2")
        # Save refuses the stale value, and says both
        with self.assertRaises(T.CmdError) as cm:
            ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn("8000 mm/s^2 waiting, 5000 mm/s^2 in use", str(cm.exception))
        self.assertFalse(self.saved())
        self.assertEqual(len(self.pending()), 1)          # still waiting
        # queued again with the value in use: the mark goes, 5000 is saved
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=5000, queue=1))
        self.assertNotIn("live_differs", self.pending()[0])
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd())
        self.assertIn(("printer", "max_accel", "5000"), self.cfg.sets)
        self.assertTrue(self.saved())

    def test_keep_queued_saves_the_waiting_value(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=8000, queue=1))
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=5000))
        ml.cmd_MOTIONCAL_SAVE_PENDING(Gcmd(keep_queued=1))
        self.assertIn(("printer", "max_accel", "8000"), self.cfg.sets)
        self.assertTrue(self.saved())

    def test_same_value_or_back_to_it_is_not_stale(self):
        ml = self.ml
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=8000, queue=1))
        g = Gcmd(accel=8000)
        ml.cmd_MOTIONCAL_LIMITS_APPLY(g)
        self.assertNotIn("waiting to be saved, but", " ".join(g.out))
        self.assertNotIn("live_differs", self.pending()[0])
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=5000))
        self.assertIn("live_differs", self.pending()[0])
        ml.cmd_MOTIONCAL_LIMITS_APPLY(Gcmd(accel=8000))       # back to it
        self.assertNotIn("live_differs", self.pending()[0])
        # no waiting item: a temporary change says nothing more
        g = Gcmd(accel=4000)
        ml.cmd_MOTIONCAL_DISCARD_PENDING(Gcmd())
        ml.cmd_MOTIONCAL_LIMITS_APPLY(g)
        self.assertEqual(g.out[-1], "applied until the next restart (not saved)")

    def test_shaper_and_driver_texts(self):
        ml = self.ml
        cfgsave.pending_add(ml.data_dir, {"key": "shaper:X", "kind": "shaper",
                                          "axis": "X", "pick": ["mzv", 52.4, 0.1],
                                          "title": "X input shaper"})
        g = Gcmd()
        ml._pending_superseded(g, "shaper:X", lambda q: (
            ml._shaper_text(q["pick"]), ml._shaper_text(["ei", 60., 0.1])), "X input shaper")
        self.assertIn("X input shaper: MZV 52.4 Hz damping 0.100 is waiting", g.out[0])
        self.assertIn("now runs EI 60.0 Hz damping 0.100", g.out[0])
        self.assertTrue(self.pending()[0]["live_differs"])
        q = {"tuned": {"toff": 3, "hstrt": 5, "hend": 0, "semin": 0}}
        self.assertEqual(ml._driver_stale(q, {"toff": 3, "hstrt": 5, "hend": 0}),
                         ("toff 3, hstrt 5, hend 0", "toff 3, hstrt 5, hend 0"))
        self.assertEqual(ml._driver_stale(q, {"toff": 4, "hstrt": 5, "hend": 0})[1],
                         "toff 4, hstrt 5, hend 0")
        self.assertEqual(ml._driver_stale({"tuned": {"semin": 0}}, {"toff": 4}), ("", ""))

    def test_the_three_temporary_branches_mark(self):
        src = open(os.path.join(T.HERE, "..", "klippy_extras", "motioncal.py")).read()
        calls = src.split("self._pending_superseded(")[1:]
        self.assertEqual(len(calls), 3)
        for call, key in zip(calls, ('"shaper:" + ax', '"driver:" + name', '"limits"')):
            self.assertIn(key, call[:120])

if __name__ == "__main__":
    unittest.main()
