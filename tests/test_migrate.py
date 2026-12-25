"""An installation made under the old name (MotionLab, up to 0.6.20) carries over."""
import json, os, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from motioncal import migrate, webapi

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def old_install(cfg):
    d = os.path.join(cfg, "MotionLab")
    for sub in ("runs/20261219-092330", "phase", "reports"):
        os.makedirs(os.path.join(d, sub))
    open(os.path.join(d, "phase", "phase-stepper_x.json"), "w").write('{"k": 1}')
    open(os.path.join(d, "settings.json"), "w").write('{"harmonics": "1,2,4"}')
    open(os.path.join(d, "runs/20261219-092330/meta.json"), "w").write("{}")
    for n in ("MotionLab-20261219-092330.html", "MotionLab-20261219-092330.zip",
              "MotionLab-compare-a-vs-b.html", "notes.txt"):
        open(os.path.join(d, "reports", n), "w").write(n)
    return d


class DataFolder(unittest.TestCase):
    def setUp(self):
        self.cfg = tempfile.mkdtemp(); self.old = old_install(self.cfg)
        self.new = os.path.join(self.cfg, "MotionCal")

    def test_moves_everything_and_renames_reports(self):
        note = migrate.data_dir(self.new)
        self.assertIn("3 report files renamed", note)
        self.assertFalse(os.path.exists(self.old))
        self.assertEqual(open(os.path.join(self.new, "phase", "phase-stepper_x.json")).read(), '{"k": 1}')
        self.assertTrue(os.path.exists(os.path.join(self.new, "runs/20261219-092330/meta.json")))
        self.assertEqual(sorted(os.listdir(os.path.join(self.new, "reports"))),
                         ["MotionCal-20261219-092330.html", "MotionCal-20261219-092330.zip",
                          "MotionCal-compare-a-vs-b.html", "notes.txt"])
        self.assertIsNone(migrate.data_dir(self.new))          # second start: nothing to do

    def test_never_overwrites_and_respects_a_configured_folder(self):
        os.makedirs(self.new); open(os.path.join(self.new, "mine"), "w").write("x")
        self.assertIsNone(migrate.data_dir(self.new))
        self.assertTrue(os.path.isdir(self.old)); self.assertEqual(os.listdir(self.new), ["mine"])
        os.rmdir if False else None
        other = os.path.join(self.cfg, "elsewhere")
        self.assertIsNone(migrate.data_dir(other, explicit=True))
        self.assertIsNone(migrate.data_dir(os.path.join(self.cfg, "Custom")))   # not the default name
        self.assertTrue(os.path.isdir(self.old))

    def test_fresh_install(self):
        cfg = tempfile.mkdtemp()
        self.assertIsNone(migrate.data_dir(os.path.join(cfg, "MotionCal")))


class Dashboard(unittest.TestCase):
    def test_old_page_removed_only_when_it_is_ours(self):
        root = tempfile.mkdtemp(); d = os.path.join(root, "motionlab"); os.makedirs(d)
        open(os.path.join(d, "index.html"), "w").write("<!doctype html><!-- MotionLab dashboard -->")
        self.assertTrue(migrate.old_page(root)); self.assertFalse(os.path.exists(d))
        os.makedirs(d); open(os.path.join(d, "index.html"), "w").write("<html>someone else's page</html>")
        self.assertFalse(migrate.old_page(root)); self.assertTrue(os.path.exists(d))
        open(os.path.join(d, "index.html"), "w").write("<!-- MotionLab dashboard -->")
        open(os.path.join(d, "extra.txt"), "w").write("x")
        self.assertFalse(migrate.old_page(root))                 # something else lives there too
        self.assertFalse(migrate.old_page(tempfile.mkdtemp()))

    def test_menu_entry_follows_the_rename(self):
        nav = dict(webapi.WebAPI.NAV); old_icon = webapi.WebAPI.OLD_ICONS[0]
        items = [{"title": "Docs", "href": "https://example.org"},
                 {"title": "MotionLab", "href": "/motionlab/", "target": "_self", "position": 33, "icon": old_icon}]
        self.assertTrue(migrate.nav_entries(items, nav, webapi.WebAPI.OLD_ICONS))
        e = items[1]
        self.assertEqual((e["title"], e["href"], e["position"], e["icon"]), ("MotionCal", "/motioncal/", 33, nav["icon"]))
        self.assertFalse(migrate.nav_entries(items, nav, webapi.WebAPI.OLD_ICONS))
        # the entry of 0.6.20 (new address not yet, M icon): icon replaced as well
        items = [{"title": "MotionLab", "href": "/motionlab/", "position": 26, "icon": webapi.WebAPI.OLD_ICONS[1]}]
        migrate.nav_entries(items, nav, webapi.WebAPI.OLD_ICONS)
        self.assertEqual((items[0]["title"], items[0]["icon"]), ("MotionCal", webapi.WebAPI.NAV_ICON))
        self.assertNotIn(webapi.WebAPI.NAV_ICON, webapi.WebAPI.OLD_ICONS)
        items = [{"title": "Calibration", "href": "/motionlab/", "icon": "M1 1h2v2H1z"}]   # the user's own title and icon
        migrate.nav_entries(items, nav, webapi.WebAPI.OLD_ICONS)
        self.assertEqual((items[0]["title"], items[0]["href"], items[0]["icon"]), ("Calibration", "/motioncal/", "M1 1h2v2H1z"))


class InstallScript(unittest.TestCase):
    """install.sh run over an old installation, in a pretend home folder."""
    def test_upgrade(self):
        home = tempfile.mkdtemp()
        extras = os.path.join(home, "klipper", "klippy", "extras"); os.makedirs(extras)
        os.makedirs(os.path.join(home, "klipper", ".git", "info"))
        open(os.path.join(home, "klipper", ".git", "info", "exclude"), "w").write(
            "klippy/extras/motionlab.py\nklippy/extras/motionlab_driver.py\nother\n")
        os.symlink("/gone/MotionLab/klippy_extras/motionlab.py", os.path.join(extras, "motionlab.py"))
        os.symlink("/gone/MotionLab/klippy_extras/motionlab_driver.py", os.path.join(extras, "motionlab_driver.py"))
        cfg = os.path.join(home, "printer_data", "config"); os.makedirs(cfg)
        open(os.path.join(cfg, "printer.cfg"), "w").write("[printer]\nkinematics: corexy\n\n[motionlab]\nphase_correction: True\n")
        env = dict(os.environ, HOME=home, MOTIONCAL_UNIT=os.path.join(home, "motioncal.service"))
        r = subprocess.run(["bash", os.path.join(ROOT, "install.sh")], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(extras)), ["motioncal.py", "motioncal_driver.py"])
        self.assertTrue(os.path.exists(os.path.join(extras, "motioncal.py")))     # link resolves
        self.assertIn("installed over MotionLab", r.stdout)
        self.assertIn("sed -i.before-motioncal", r.stdout)
        ex = open(os.path.join(home, "klipper", ".git", "info", "exclude")).read().split()
        self.assertEqual(ex, ["other", "klippy/extras/motioncal.py", "klippy/extras/motioncal_driver.py"])
        # the command it prints does what it says, and keeps a backup
        line = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("sed -i.before-motioncal")][0]
        subprocess.run(["bash", "-c", line], env=env, check=True)
        text = open(os.path.join(cfg, "printer.cfg")).read()
        self.assertIn("[motioncal]\nphase_correction: True", text); self.assertNotIn("[motionlab]", text)
        self.assertIn("[motionlab]", open(os.path.join(cfg, "printer.cfg.before-motioncal")).read())
        r = subprocess.run(["bash", os.path.join(ROOT, "install.sh")], env=env, capture_output=True, text=True)
        self.assertIn("Add to printer.cfg", r.stdout)             # second run: an ordinary install message

    def test_fresh_install_and_foreign_file(self):
        home = tempfile.mkdtemp()
        extras = os.path.join(home, "klipper", "klippy", "extras"); os.makedirs(extras)
        open(os.path.join(extras, "motionlab.py"), "w").write("# a real file, not ours")
        r = subprocess.run(["bash", os.path.join(ROOT, "install.sh")], env=dict(os.environ, HOME=home, MOTIONCAL_UNIT=os.path.join(home, "motioncal.service")), capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(extras, "motionlab.py")))      # left alone
        self.assertNotIn("installed over MotionLab", r.stdout)


class NothingLeftHalfRenamed(unittest.TestCase):
    """0.20.0 passed the compiler -DML_HAS_SC while the C source had been renamed to test
    MC_HAS_SC, so on Kalico that part of the helper was silently left out."""

    def test_every_define_passed_to_the_compiler_is_one_the_source_tests(self):
        import re
        py = open(os.path.join(ROOT, "motioncal", "phase", "native.py")).read()
        c = open(os.path.join(ROOT, "motioncal", "native", "mc_phase.c")).read()
        passed = set(re.findall(r'"-D([A-Z0-9_]+)"', py))
        tested = set(re.findall(r"#\s*if(?:n?def|\s+defined)\s*\(?\s*([A-Z0-9_]+)", c))
        self.assertTrue(passed, "no -D flag found in native.py")
        self.assertEqual(passed - tested, set())
        self.assertIn("MC_HAS_SC", passed)

    def test_no_identifier_still_carries_the_old_prefix(self):
        import re
        left = []
        for d, ds, fs in os.walk(ROOT):
            ds[:] = [x for x in ds if x not in ("__pycache__", "sim_out", ".pytest_cache", "docs")]
            for f in fs:
                if not f.endswith((".py", ".c", ".h", ".sh", ".cfg", ".html")) or f == "test_migrate.py":
                    continue
                body = open(os.path.join(d, f), errors="ignore").read()
                for m in re.finditer(r"[A-Za-z0-9_]*(?<![A-Za-z])(?:ML|ml)_[A-Za-z0-9_]+|-DML_[A-Z_]+|_ml_[a-z_]+", body):
                    left.append("%s: %s" % (f, m.group(0)))
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()
