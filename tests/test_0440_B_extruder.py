"""0.44.0 helper B, extruder (finding 22): a failed write of a remembered run
current writes every field regardless of Klipper's record; a
min_extrude_temp at or below 50 C no longer blocks the tests for ever."""
import unittest

from motioncal import exp_extruder as ex


class Patch:
    def __init__(self, **kw):
        self.kw = kw
        self.old = {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(ex, k)
            setattr(ex, k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(ex, k, v)


class Current(unittest.TestCase):
    def test_failed_ask_rewrites_every_field(self):
        target = {"ihold": 25, "irun": 25}
        written = []

        def fail(ml, ask, obj):
            raise RuntimeError("Unable to write tmc uart")
        with Patch(_fields=lambda obj, names: dict(target),     # record "matches"
                   _set_current=fail, request_for=lambda obj, cur: cur,
                   requested_current=lambda obj: None,
                   _current=lambda ml, obj: 0.8,
                   _set_field=lambda ml, f, v: written.append((f, v))):
            ex._current_to(None, None, {"current": 0.8, "cur_raw": target}, force=True)
        self.assertEqual(sorted(written), [("ihold", 25), ("irun", 25)])

    def test_success_writes_only_what_differs(self):
        target = {"ihold": 25, "irun": 25}
        written = []
        with Patch(_fields=lambda obj, names: dict(target),
                   _set_current=lambda ml, ask, obj: None,
                   request_for=lambda obj, cur: cur,
                   requested_current=lambda obj: None,
                   _current=lambda ml, obj: 0.8,
                   _set_field=lambda ml, f, v: written.append((f, v))):
            ex._current_to(None, None, {"current": 0.8, "cur_raw": target}, force=True)
        self.assertEqual(written, [])

    def test_a_failing_field_write_is_raised(self):
        def fail(*a, **k):
            raise RuntimeError("Unable to write tmc uart")
        with Patch(_fields=lambda obj, names: {"irun": 25},
                   _set_current=fail, request_for=lambda obj, cur: cur,
                   requested_current=lambda obj: None,
                   _current=lambda ml, obj: 0.8, _set_field=fail):
            with self.assertRaises(RuntimeError):
                ex._current_to(None, None, {"current": 0.8, "cur_raw": {"irun": 25}},
                               force=True)


class Cold(unittest.TestCase):
    def refusals(self, temp, lim):
        with Patch(sensors=lambda ml: [], hot=lambda ml: (temp, 0., lim)):
            return ex.refusals(None)

    def test_min_extrude_temp_zero(self):
        self.assertEqual(self.refusals(23., 0.), [])
        r = self.refusals(80., 0.)
        self.assertEqual(len(r), 1)
        self.assertIn("50 C", r[0])

    def test_ordinary_limit(self):
        self.assertEqual(self.refusals(23., 170.), [])
        self.assertIn("min_extrude_temp 170", self.refusals(180., 170.)[0])


class PutBack(unittest.TestCase):
    """A failed SAVE_CONFIG after autotune was commented out: "put back as it
    was" only when ml._restore reports nothing failed."""
    def ml(self, failed):
        class ML:
            def _restore(self, backups):
                self.asked = backups
                return failed
        return ML()

    def test_all_back(self):
        self.assertEqual(ex._put_back_text(self.ml([]), ("/d/printer.cfg.bak", "/c/printer.cfg")),
                         " Autotune was put back as it was.")

    def test_failed_file_named(self):
        text = ex._put_back_text(self.ml([("/c/printer.cfg", "/d/printer.cfg.bak")]),
                                 ("/d/printer.cfg.bak", "/c/printer.cfg"))
        self.assertIn("could NOT be put back in printer.cfg", text)
        self.assertIn("/d/printer.cfg.bak over /c/printer.cfg", text)
        self.assertNotIn("as it was", text)

    def test_no_backup(self):
        self.assertEqual(ex._put_back_text(self.ml([]), None), "")


if __name__ == "__main__":
    unittest.main()
