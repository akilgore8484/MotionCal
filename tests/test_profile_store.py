"""The stored phase table survives an interruption at any point of a save or restore."""
import builtins, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal.phase import tables


def prof(tag):
    p = tables.MotorProfile.constant("stepper_x", 0.8, {("pos", 2): (0.03, 10.)}, {"mres": 4})
    p.source = tag
    return p


class Boom(Exception):
    pass


class Interrupted(unittest.TestCase):
    """Fail the Nth call of os.replace / os.fsync / file write, for every N, and check
    that what a restart would load is a complete profile: the old or the new one."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.store = tables.ProfileStore(self.d)

    def restart(self):
        s = tables.ProfileStore(self.d)
        return s.load_active("stepper_x"), s

    def every_failure(self, prepare, action, allowed, check_pair=False):
        seen = 0
        for target in ("replace", "fsync", "write"):
            for n in range(8):                 # more than any routine has steps
                for f in os.listdir(self.d):
                    os.remove(os.path.join(self.d, f))
                self.store = tables.ProfileStore(self.d)
                prepare()
                count = [0]
                real_replace, real_fsync, real_open = os.replace, os.fsync, builtins.open

                def replace(a, b, _n=n):
                    if target == "replace":
                        count[0] += 1
                        if count[0] == _n + 1: raise Boom("replace")
                    return real_replace(a, b)

                def fsync(fd, _n=n):
                    if target == "fsync":
                        count[0] += 1
                        if count[0] == _n + 1: raise Boom("fsync")
                    return real_fsync(fd)

                class W:
                    def __init__(self, f, _n): self.f, self.n = f, _n
                    def __enter__(self): return self
                    def __exit__(self, *a): self.f.close()
                    def write(self, text):
                        count[0] += 1
                        if count[0] == self.n + 1:
                            self.f.write(text[:len(text) // 2]); self.f.flush()   # half a file on disk
                            raise Boom("write")
                        return self.f.write(text)
                    def __getattr__(self, k): return getattr(self.f, k)

                def opener(path, mode="r", *a, _n=n, **k):
                    f = real_open(path, mode, *a, **k)
                    return W(f, _n) if (target == "write" and "w" in mode) else f

                os.replace, os.fsync, tables.open = replace, fsync, opener
                failed = False
                try:
                    action()
                except Boom:
                    failed = True
                finally:
                    os.replace, os.fsync = real_replace, real_fsync
                    del tables.open
                got, s = self.restart()
                self.assertIsNotNone(got, "%s #%d left no loadable profile" % (target, n))
                self.assertIn(got.source, allowed, "%s #%d" % (target, n))
                if check_pair == "save" and got.source == "new":
                    # once the new profile is the current one, the old one is the previous
                    self.assertEqual(s.load("stepper_x", prev=True).source, "old", "%s #%d" % (target, n))
                self.assertEqual([f for f in os.listdir(self.d) if f.endswith((".tmp", ".undo"))], [],
                                 "%s #%d left work files" % (target, n))
                if len(allowed) == 2 and os.path.exists(s.path("stepper_x", prev=True)):
                    other = s.load("stepper_x", prev=True)
                    self.assertIsNotNone(other, "%s #%d damaged the previous profile" % (target, n))
                    if check_pair is True:
                        self.assertEqual({got.source, other.source}, set(allowed),
                                         "%s #%d lost a profile" % (target, n))
                # and the store still works afterwards
                s.save(prof("after")); self.assertEqual(self.restart()[0].source, "after")
                seen += failed
        return seen

    def test_save_over_an_existing_profile(self):
        n = self.every_failure(lambda: self.store.save(prof("old")),
                               lambda: self.store.save(prof("new")), ("old", "new"), check_pair="save")
        self.assertGreaterEqual(n, 7)          # every step was really interrupted

    def test_restore_previous(self):
        def prepare():
            self.store.save(prof("older")); self.store.save(prof("newer"))
        n = self.every_failure(prepare, lambda: self.store.restore_previous("stepper_x"),
                               ("older", "newer"), check_pair=True)
        self.assertGreaterEqual(n, 7)

    def test_the_old_failure_is_gone(self):
        # 0.6.19: the write of the new file fails -> active profile missing
        self.store.save(prof("old"))
        real = json.dumps
        tables.json.dumps = lambda *a, **k: (_ for _ in ()).throw(OSError("disk full"))
        try:
            with self.assertRaises(OSError):
                self.store.save(prof("new"))
        finally:
            tables.json.dumps = real
        self.assertTrue(os.path.exists(self.store.path("stepper_x")))
        self.assertEqual(self.restart()[0].source, "old")


class Normal(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.store = tables.ProfileStore(self.d)

    def test_save_keeps_previous_and_restore_swaps(self):
        self.store.save(prof("a")); self.assertIsNone(self.store.load("stepper_x", prev=True))
        self.store.save(prof("b"))
        self.assertEqual(self.store.load("stepper_x").source, "b")
        self.assertEqual(self.store.load("stepper_x", prev=True).source, "a")
        self.assertTrue(self.store.restore_previous("stepper_x"))
        self.assertEqual(self.store.load("stepper_x").source, "a")
        self.assertEqual(self.store.load("stepper_x", prev=True).source, "b")
        self.assertFalse(tables.ProfileStore(tempfile.mkdtemp()).restore_previous("stepper_x"))
        self.assertEqual(sorted(os.listdir(self.d)), ["phase-stepper_x.json", "phase-stepper_x.prev.json"])

    def test_damaged_current_falls_back_and_says_so(self):
        self.store.save(prof("a")); self.store.save(prof("b"))
        open(self.store.path("stepper_x"), "w").write("")          # empty file after a power cut
        s = tables.ProfileStore(self.d); got = s.load_active("stepper_x")
        self.assertEqual(got.source, "a")
        self.assertIn("damaged", s.notes["stepper_x"]); self.assertIn("previous one", s.notes["stepper_x"])
        self.assertIsNone(s.load("stepper_x"))                     # the dashboard's reader does not raise
        s.save(prof("c"))                                          # a damaged file is not kept as "previous"
        self.assertEqual(s.load("stepper_x", prev=True).source, "a")
        self.assertEqual(s.notes, {})

    def test_damaged_with_no_previous_and_nothing_stored(self):
        os.makedirs(self.d, exist_ok=True)
        open(self.store.path("stepper_x"), "w").write("{broken")
        s = tables.ProfileStore(self.d)
        self.assertIsNone(s.load_active("stepper_x")); self.assertIn("calibrate again", s.notes["stepper_x"])
        s2 = tables.ProfileStore(os.path.join(self.d, "nowhere"))
        self.assertIsNone(s2.load_active("stepper_y")); self.assertEqual(s2.notes, {})

    def test_leftover_from_an_older_build_is_recovered(self):
        self.store.save(prof("a"))
        os.replace(self.store.path("stepper_x"), self.store.path("stepper_x") + ".undo")   # 0.6.19 mid-restore
        s = tables.ProfileStore(self.d)
        self.assertEqual(s.load_active("stepper_x").source, "a")


if __name__ == "__main__":
    unittest.main()
