"""0.44.0, helper A: install.sh (finding 31, F6, F8). Run in a pretend home
folder with stand-ins for sudo and systemctl; the copy used for the service
step has its "is systemd running" test pointed at the pretend folder."""
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = shutil.which("python3")


class Installer(unittest.TestCase):
    def setUp(self):
        self.n = tempfile.mkdtemp(prefix="mc_inst_")
        self.home = h = os.path.join(self.n, "home")
        for d in ("klipper/klippy/extras", "klipper/.git/info", "klippy-env/bin",
                  "printer_data/config"):
            os.makedirs(os.path.join(h, d))
        open(os.path.join(h, "klipper/.git/info/exclude"), "w").close()
        os.symlink(PY, os.path.join(h, "klippy-env/bin/python"))
        self.asvc = os.path.join(h, "printer_data/moonraker.asvc")
        with open(self.asvc, "w") as f:
            f.write("klipper_mcu\ncrowsnest")           # no line end at the end
        self.src = s = os.path.join(h, "MotionCal")
        os.makedirs(os.path.join(s, "motioncal"))
        os.makedirs(os.path.join(s, "klippy_extras"))
        shutil.copy(os.path.join(ROOT, "motioncal", "__init__.py"),
                    os.path.join(s, "motioncal"))
        for m in ("motioncal.py", "motioncal_driver.py"):
            shutil.copy(os.path.join(ROOT, "klippy_extras", m),
                        os.path.join(s, "klippy_extras"))
        self.run_dir = os.path.join(self.n, "run", "systemd", "system")
        os.makedirs(self.run_dir)
        with open(os.path.join(ROOT, "install.sh")) as f:
            text = f.read()
        self.script = os.path.join(s, "install.sh")
        with open(self.script, "w") as f:
            f.write(text.replace("/run/systemd/system", self.run_dir))
        self.bin = os.path.join(self.n, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.n, "calls.log")
        for name, body in (("sudo", 'echo "sudo $*" >> "$LOG"; exec "$@"'),
                           ("systemctl", 'echo "systemctl $*" >> "$LOG"; exit 0'),
                           ("gcc", "exit 0")):
            p = os.path.join(self.bin, name)
            with open(p, "w") as f:
                f.write("#!/bin/bash\n" + body + "\n")
            os.chmod(p, 0o755)
        self.unit = os.path.join(self.n, "units", "motioncal.service")
        os.makedirs(os.path.dirname(self.unit))

    def tearDown(self):
        shutil.rmtree(self.n, ignore_errors=True)

    def run_sh(self, *args, unit=True):
        env = dict(os.environ, HOME=self.home, USER="", LOG=self.log,
                   PATH=self.bin + os.pathsep + os.environ.get("PATH", ""))
        env.pop("MOTIONCAL_UNIT", None)
        if unit:
            env["MOTIONCAL_UNIT"] = self.unit
        return subprocess.run(["bash", self.script, "--no-moonraker"] + list(args),
                              env=env, capture_output=True, text=True, timeout=120)

    def calls(self):
        return open(self.log).read() if os.path.exists(self.log) else ""

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "needs root")
    def test_stops_when_run_as_root(self):
        r = self.run_sh(unit=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("without sudo", r.stderr)
        self.assertEqual(os.listdir(os.path.join(self.home, "klipper/klippy/extras")), [])
        self.assertEqual(self.calls(), "")

    def test_unit_user_is_the_running_user_and_asvc_line_end(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        unit = open(self.unit).read()
        import pwd
        self.assertIn("User=%s\n" % pwd.getpwuid(os.getuid()).pw_name, unit)
        self.assertEqual(open(self.asvc).read(), "klipper_mcu\ncrowsnest\nmotioncal\n")
        self.assertIn("systemctl restart motioncal", self.calls())

    def test_service_not_started_before_motionlabs_data_is_taken_over(self):
        old = os.path.join(self.home, "printer_data/config/MotionLab")
        os.makedirs(os.path.join(old, "phase"))
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotIn("systemctl restart motioncal", self.calls())
        self.assertIn("not started yet", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.home,
                                                     "printer_data/config/MotionCal")))


if __name__ == "__main__":
    unittest.main()


class InstallerOverMotionLab(Installer):
    """R2 2: the MotionLab upgrade message tells to start the service."""

    def test_upgrade_message_names_the_service(self):
        old = os.path.join(self.home, "printer_data/config/MotionLab")
        os.makedirs(os.path.join(old, "phase"))
        os.symlink(os.path.join(self.src, "klippy_extras", "motioncal.py"),
                   os.path.join(self.home, "klipper/klippy/extras/motionlab.py"))
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("installed over MotionLab", r.stdout)
        self.assertIn("not started yet", r.stdout)
        self.assertIn("sudo systemctl start motioncal", r.stdout)
