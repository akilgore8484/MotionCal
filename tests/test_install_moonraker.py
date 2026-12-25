"""install.sh and Moonraker's update manager (0.40.3).

install.sh is run in a pretend home folder, from a copy of the files it
needs, always with --no-service (so that it never calls sudo on the machine
the tests run on) and with MOTIONCAL_UNIT pointing into the pretend home.

What Moonraker needs, read from its source (0.40.3):
* the folder must be a git clone, and no tracked file in it may change;
* the section [update_manager motioncal] with type, path, origin,
  primary_branch: main and managed_services;
* "motioncal" may only be named in managed_services when it is in
  moonraker.asvc, or Moonraker restarts nothing at all.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

import motioncal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ORIGIN = "https://github.com/akilgore8484/MotionCal.git"
CONF = """[server]
host: 0.0.0.0
port: 7125

[update_manager]
channel: dev

[update_manager mainsail]
type: web
repo: mainsail-crew/mainsail
path: ~/mainsail
"""
SECTION = """[update_manager motioncal]
type: git_repo
channel: dev
path: ~/MotionCal
origin: https://github.com/akilgore8484/MotionCal.git
primary_branch: main
managed_services: %s
"""
HAVE = shutil.which("bash") and shutil.which("gcc")
GIT = shutil.which("git")


def numpy_python():
    import sys
    return sys.executable


@unittest.skipUnless(HAVE, "needs bash and gcc")
class Installer(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.extras = os.path.join(self.home, "klipper", "klippy", "extras")
        os.makedirs(self.extras)
        os.makedirs(os.path.join(self.home, "klipper", ".git", "info"))
        open(os.path.join(self.home, "klipper", ".git", "info", "exclude"), "w").close()
        os.makedirs(os.path.join(self.home, "klippy-env", "bin"))
        os.symlink(numpy_python(), os.path.join(self.home, "klippy-env", "bin", "python"))
        self.cfg = os.path.join(self.home, "printer_data", "config")
        os.makedirs(self.cfg)
        self.conf = os.path.join(self.cfg, "moonraker.conf")
        with open(self.conf, "w") as f:
            f.write(CONF)
        self.asvc = os.path.join(self.home, "printer_data", "moonraker.asvc")
        with open(self.asvc, "w") as f:
            f.write("klipper_mcu\ncrowsnest\n")
        self.unit = os.path.join(self.home, "units", "motioncal.service")
        # the files install.sh needs, as an unzipped folder
        self.src = os.path.join(self.home, "MotionCal")
        os.makedirs(os.path.join(self.src, "motioncal"))
        shutil.copy(os.path.join(ROOT, "install.sh"), self.src)
        shutil.copy(os.path.join(ROOT, ".gitignore"), self.src)
        shutil.copy(os.path.join(ROOT, "motioncal", "__init__.py"),
                    os.path.join(self.src, "motioncal"))
        os.makedirs(os.path.join(self.src, "klippy_extras"))
        for m in ("motioncal.py", "motioncal_driver.py"):
            with open(os.path.join(self.src, "klippy_extras", m), "w") as f:
                f.write("# stand-in\n")

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def make_git(self, real=False):
        if real:
            def git(*a):
                subprocess.run(["git", "-C", self.src] + list(a), check=True,
                               capture_output=True, env=self.env())
            subprocess.run(["git", "init", "-q", "-b", "main", self.src], check=True,
                           capture_output=True, env=self.env())
            git("add", "-A")
            git("-c", "user.name=t", "-c", "user.email=t@example.invalid",
                "commit", "-q", "-m", "x")
            git("remote", "add", "origin", ORIGIN)
        else:
            os.makedirs(os.path.join(self.src, ".git"))     # what install.sh and Moonraker look for

    def env(self):
        return dict(os.environ, HOME=self.home, USER="pi", MOTIONCAL_UNIT=self.unit,
                    GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)

    def run_sh(self, *args, stdin=""):
        r = subprocess.run(["bash", os.path.join(self.src, "install.sh"), "--no-service"]
                           + list(args), env=self.env(), input=stdin,
                           capture_output=True, text=True)
        return r

    def conf_text(self):
        return open(self.conf).read()

    def backups(self):
        return sorted(f for f in os.listdir(self.cfg) if f.startswith("moonraker.conf.before-motioncal-"))

    def service_installed(self):
        os.makedirs(os.path.dirname(self.unit))
        open(self.unit, "w").write("[Unit]\n")
        open(self.asvc, "a").write("motioncal\n")

    # -- what install.sh did before 0.40.3 still happens -----------------------
    def test_links_and_klipper_exclude_as_before(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(self.extras)), ["motioncal.py", "motioncal_driver.py"])
        self.assertEqual(os.readlink(os.path.join(self.extras, "motioncal.py")),
                         os.path.join(self.src, "klippy_extras", "motioncal.py"))
        ex = open(os.path.join(self.home, "klipper", ".git", "info", "exclude")).read().split()
        self.assertEqual(ex, ["klippy/extras/motioncal.py", "klippy/extras/motioncal_driver.py"])
        self.assertIn("Add to printer.cfg", r.stdout)
        self.assertIn("MotionCal service: skipped (--no-service)", r.stdout)

    def test_options_in_any_order_and_an_unknown_one(self):
        other = os.path.join(self.home, "kalico2")
        shutil.move(os.path.join(self.home, "klipper"), other)
        r = self.run_sh()
        self.assertEqual(r.returncode, 1)
        self.assertIn("Klipper not found", r.stderr)
        r = self.run_sh(other, "--no-moonraker")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(os.path.join(other, "klippy", "extras", "motioncal.py")))
        r = self.run_sh("--uninstall", other)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(os.path.join(other, "klippy", "extras")), [])
        r = self.run_sh("--sideways")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Unknown option: --sideways", r.stderr)

    # -- the install revision -----------------------------------------------------
    def test_the_revision_is_recorded_in_the_data_folder(self):
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = json.load(open(os.path.join(self.cfg, "MotionCal", "install.json")))
        self.assertEqual(rec["install_rev"], motioncal.INSTALL_REV)
        self.assertEqual(rec["version"], motioncal.__version__)
        self.assertEqual(rec["method"], "zip")
        self.assertEqual(rec["folder"], self.src)
        self.make_git()
        self.run_sh()
        rec = json.load(open(os.path.join(self.cfg, "MotionCal", "install.json")))
        self.assertEqual(rec["method"], "git")

    def test_motionlabs_data_folder_is_not_blocked_from_being_renamed(self):
        """Klipper renames MotionLab's data only while no MotionCal folder
        exists, so the installer must not create one before that start."""
        os.makedirs(os.path.join(self.cfg, "MotionLab", "runs"))
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.cfg, "MotionCal")))
        rec = json.load(open(os.path.join(self.home, ".config", "motioncal", "install.json")))
        self.assertEqual(rec["install_rev"], motioncal.INSTALL_REV)

    def test_no_config_folder_at_all(self):
        shutil.rmtree(os.path.join(self.home, "printer_data"))
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "printer_data")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "motioncal", "install.json")))

    # -- a zip install ---------------------------------------------------------------
    def test_a_zip_install_is_told_it_cannot_be_updated_and_how_to_switch(self):
        for args in ((), ("--moonraker",)):
            r = self.run_sh(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Updates through Moonraker: not possible for this folder", r.stdout)
            self.assertIn("git clone " + ORIGIN, r.stdout)
            self.assertIn("install.sh", r.stdout.split("git clone " + ORIGIN)[1])
            self.assertEqual(self.conf_text(), CONF)        # never added for a folder Moonraker cannot update
            self.assertEqual(self.backups(), [])

    # -- a git install ---------------------------------------------------------------
    def test_not_from_a_terminal_nothing_is_changed_and_the_section_is_printed(self):
        self.make_git()
        r = self.run_sh()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.conf_text(), CONF)
        self.assertEqual(self.backups(), [])
        self.assertIn("did not ask and did not change moonraker.conf", r.stdout)
        for line in (SECTION % "klipper").splitlines():
            self.assertIn("    " + line, r.stdout)

    def test_no_moonraker_never_changes_the_file(self):
        self.make_git()
        r = self.run_sh("--no-moonraker", stdin="y\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.conf_text(), CONF)
        self.assertIn("moonraker.conf was not changed", r.stdout)
        self.assertIn("[update_manager motioncal]", r.stdout)

    def test_moonraker_adds_the_section_after_a_backup(self):
        self.make_git()
        r = self.run_sh("--moonraker")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.conf_text()
        self.assertTrue(text.startswith(CONF))                       # what was there is untouched
        self.assertIn(SECTION % "klipper", text)
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(open(os.path.join(self.cfg, self.backups()[0])).read(), CONF)
        self.assertRegex(self.backups()[0], r"^moonraker\.conf\.before-motioncal-\d{8}-\d{6}$")
        self.assertIn("Restart Moonraker", r.stdout)
        # the file still parses, and the section holds exactly these options
        import configparser
        cp = configparser.ConfigParser(interpolation=None, delimiters=(":", "="))
        cp.read_string(text)
        self.assertEqual(dict(cp["update_manager motioncal"]), {
            "type": "git_repo", "channel": "dev", "path": "~/MotionCal",
            "origin": ORIGIN, "primary_branch": "main", "managed_services": "klipper"})

    def test_a_second_run_does_not_add_it_twice(self):
        self.make_git()
        self.run_sh("--moonraker")
        first = self.conf_text()
        r = self.run_sh("--moonraker")
        self.assertEqual(self.conf_text(), first)
        self.assertEqual(len(self.backups()), 1)
        self.assertIn("already in your Moonraker configuration", r.stdout)

    def test_a_section_in_an_included_file_counts_as_present(self):
        self.make_git()
        with open(os.path.join(self.cfg, "updates.conf"), "w") as f:
            f.write("[update_manager motioncal]\ntype: git_repo\n")
        r = self.run_sh("--moonraker")
        self.assertEqual(self.conf_text(), CONF)
        self.assertIn("already in your Moonraker configuration", r.stdout)

    def test_without_moonraker_conf_nothing_is_created(self):
        self.make_git()
        os.remove(self.conf)
        r = self.run_sh("--moonraker")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(self.conf))
        self.assertIn("was not found, so nothing was", r.stdout)
        self.assertIn("    [update_manager motioncal]", r.stdout)

    def test_a_file_without_a_final_line_end(self):
        self.make_git()
        with open(self.conf, "w") as f:
            f.write("[server]\nport: 7125")
        self.run_sh("--moonraker")
        self.assertTrue(self.conf_text().startswith("[server]\nport: 7125\n\n# MotionCal: updates"))

    def test_the_service_is_named_only_when_moonraker_may_restart_it(self):
        """Naming a service that is not in moonraker.asvc makes Moonraker
        clear the whole list, and then Klipper is not restarted either."""
        self.make_git()
        r = self.run_sh("--no-moonraker")
        self.assertIn("managed_services: klipper\n", r.stdout)       # no unit file
        os.makedirs(os.path.dirname(self.unit))
        open(self.unit, "w").write("[Unit]\n")
        r = self.run_sh("--no-moonraker")
        self.assertIn("managed_services: klipper\n", r.stdout)       # unit, but not allowed
        open(self.asvc, "a").write("motioncal\n")
        r = self.run_sh("--moonraker")
        self.assertIn(SECTION % "motioncal klipper", self.conf_text())

    def test_another_folder_gets_its_real_path(self):
        self.make_git()
        other = os.path.join(self.home, "tools", "mc")
        os.makedirs(os.path.dirname(other))
        shutil.move(self.src, other)
        self.src = other
        self.run_sh("--moonraker")
        self.assertIn("\npath: %s\n" % other, self.conf_text())

    # -- uninstall ---------------------------------------------------------------------
    def test_uninstall_takes_out_exactly_its_own_block(self):
        self.make_git()
        self.run_sh("--moonraker")
        with open(self.conf, "a") as f:
            f.write("\n[update_manager other]\ntype: git_repo\n")
        r = self.run_sh("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.conf_text(), CONF + "\n[update_manager other]\ntype: git_repo\n")
        self.assertEqual(os.listdir(self.extras), [])
        self.assertIn("removed the [update_manager motioncal] block", r.stdout)
        self.assertIn("Restart Moonraker", r.stdout)
        self.assertIn("Remove the [motioncal] section from printer.cfg", r.stdout)
        self.assertGreaterEqual(len(self.backups()), 1)
        # a second uninstall finds nothing to do
        r = self.run_sh("--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("removed the [update_manager", r.stdout)

    def test_uninstall_restores_the_file_exactly(self):
        self.make_git()
        self.run_sh("--moonraker")
        self.run_sh("--uninstall")
        self.assertEqual(self.conf_text(), CONF)

    def test_uninstall_leaves_a_hand_written_section_and_says_so(self):
        hand = CONF + "\n" + SECTION % "klipper"
        with open(self.conf, "w") as f:
            f.write(hand)
        r = self.run_sh("--uninstall")
        self.assertEqual(self.conf_text(), hand)
        self.assertEqual(self.backups(), [])
        self.assertIn("that this installer did not add", r.stdout)

    def test_uninstall_with_no_moonraker_leaves_the_block(self):
        self.make_git()
        self.run_sh("--moonraker")
        before = self.conf_text()
        r = self.run_sh("--uninstall", "--no-moonraker")
        self.assertEqual(self.conf_text(), before)
        self.assertIn("--no-moonraker: not changed", r.stdout)

    # -- the clone stays clean ----------------------------------------------------------
    @unittest.skipUnless(GIT, "needs git")
    def test_installing_and_uninstalling_leave_a_git_clone_clean(self):
        self.make_git(real=True)

        def status():
            return subprocess.run(["git", "-C", self.src, "status", "--porcelain",
                                   "--untracked-files=all"], env=self.env(),
                                  capture_output=True, text=True, check=True).stdout
        self.assertEqual(status(), "")
        for args in (("--moonraker",), (), ("--uninstall",), ("--no-moonraker",)):
            r = self.run_sh(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(status(), "", "after install.sh %s" % " ".join(args))
        self.assertIn("origin: " + ORIGIN, r.stdout)

    @unittest.skipUnless(GIT, "needs git")
    def test_a_changed_file_is_pointed_out(self):
        self.make_git(real=True)
        with open(os.path.join(self.src, "klippy_extras", "motioncal.py"), "a") as f:
            f.write("# edited\n")
        r = self.run_sh("--no-moonraker")
        self.assertIn("Moonraker does not update a folder with changed files", r.stdout)
        self.assertIn("klippy_extras/motioncal.py", r.stdout)

    @unittest.skipUnless(GIT, "needs git")
    def test_a_login_in_the_clone_address_is_never_copied(self):
        self.make_git(real=True)
        subprocess.run(["git", "-C", self.src, "remote", "set-url", "origin",
                        "https://someone:TOKEN123@github.com/akilgore8484/MotionCal.git"],
                       check=True, env=self.env())
        r = self.run_sh("--moonraker")
        self.assertNotIn("TOKEN123", self.conf_text())
        self.assertNotIn("TOKEN123", r.stdout)
        self.assertIn("origin: " + ORIGIN, self.conf_text())


class RepositoryFiles(unittest.TestCase):
    """What must be true of the files for a git install to work."""

    def test_the_documents_give_the_section_install_sh_writes(self):
        want = (SECTION % "motioncal klipper").strip()
        for name in ("README.md", os.path.join("docs", "install.md")):
            text = open(os.path.join(ROOT, name), encoding="utf-8").read()
            text = re.sub(r"(?m)^[ \t]+", "", text)      # the block may sit in a list
            self.assertTrue(want in text, "%s does not give the section" % name)

    def test_install_sh_writes_that_section(self):
        sh = open(os.path.join(ROOT, "install.sh")).read()
        block = sh[sh.index("cat <<SECTION\n") + len("cat <<SECTION\n"):sh.index("\nSECTION\n")]
        self.assertEqual(
            re.sub(r"\$\(moon_services\)", "motioncal klipper",
                   re.sub(r"\$\(moon_origin\)", ORIGIN, block.replace("$path", "~/MotionCal"))),
            (SECTION % "motioncal klipper").strip())
        self.assertIn('REPO_URL="%s"' % ORIGIN, sh)

    def test_gitignore_covers_what_running_and_testing_write(self):
        lines = [l.strip() for l in open(os.path.join(ROOT, ".gitignore")) if l.strip()
                 and not l.startswith("#")]
        for want in ("__pycache__/", ".pytest_cache/", "sim_out/", "*.so", "*.log"):
            self.assertIn(want, lines)

    def test_gitattributes_keeps_unix_line_ends(self):
        text = open(os.path.join(ROOT, ".gitattributes")).read()
        for want in ("*.sh     text eol=lf", "*.py     text eol=lf", "*.npz    binary"):
            self.assertIn(want, text)

    def test_no_file_that_runs_on_the_printer_has_windows_line_ends(self):
        bad = []
        for d, ds, fs in os.walk(ROOT):
            ds[:] = [x for x in ds if x not in ("__pycache__", ".pytest_cache", ".git", "sim_out")]
            for f in fs:
                if f.endswith((".sh", ".py", ".cfg", ".c", ".html", ".md", ".json")):
                    with open(os.path.join(d, f), "rb") as fh:
                        if b"\r\n" in fh.read():
                            bad.append(os.path.relpath(os.path.join(d, f), ROOT))
        self.assertEqual(bad, [])

    def test_the_code_writes_nothing_into_its_own_folder(self):
        """The compiled helper goes to the data folder, not beside the source."""
        ctl = open(os.path.join(ROOT, "motioncal", "phase", "control.py")).read()
        self.assertIn('self.cache_dir = os.path.join(data_dir, "build")', ctl)
        nat = open(os.path.join(ROOT, "motioncal", "phase", "native.py")).read()
        self.assertIn('out = os.path.join(cache_dir, "mc_phase-%s.so" % digest)', nat)
        self.assertIn('tmp = out + ".tmp"', nat)


if __name__ == "__main__":
    unittest.main()


class Documents(unittest.TestCase):
    """The repository's front page and guides (0.40.3)."""
    DOCS = ("README.md", "docs/install.md", "docs/commands.md",
            "docs/publishing.md", "docs/release-notes.md")

    @staticmethod
    def anchor(heading):
        # how GitHub turns a heading into a link target
        text = re.sub(r"[`*_]", "", heading.strip().lower())
        text = re.sub(r"[^\w\- ]", "", text)
        return text.replace(" ", "-")

    def test_every_link_between_the_documents_leads_somewhere(self):
        heads = {}
        for name in self.DOCS:
            text = open(os.path.join(ROOT, name), encoding="utf-8").read()
            heads[name] = {self.anchor(h) for h in re.findall(r"^#{1,6} (.+)$", text, re.M)}
        bad = []
        for name in self.DOCS:
            text = open(os.path.join(ROOT, name), encoding="utf-8").read()
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"[a-z]+://", target):
                    continue
                path, _, frag = target.partition("#")
                dest = os.path.normpath(os.path.join(os.path.dirname(name), path)) if path else name
                if not os.path.exists(os.path.join(ROOT, dest)):
                    bad.append("%s -> %s (no such file)" % (name, target))
                elif frag and dest in heads and frag not in heads[dest]:
                    bad.append("%s -> %s (no such heading)" % (name, target))
        self.assertEqual(bad, [])

    def test_the_front_page_has_the_sections_asked_for_in_order(self):
        text = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
        want = ["What MotionCal is", "What it does", "How it works",
                "What it is compatible with", "Installation", "Using it",
                "Updating", "Uninstalling", "Credits", "License"]
        heads = re.findall(r"^## (.+)$", text, re.M)
        # The README is the owner's; he spells the last heading "License".
        # Either spelling is accepted, so the test does not dictate it.
        heads = ["License" if h == "Licence" else h for h in heads]
        self.assertEqual([h for h in heads if h in want], want)
        self.assertIn("Website: https://motioncal.com", text)
        self.assertIn("git clone " + ORIGIN, text)
        self.assertIn("NOTICE.md", text)

    def test_the_release_notes_kept_the_old_text_and_the_placeholder_or_its_answer(self):
        text = open(os.path.join(ROOT, "docs", "release-notes.md"), encoding="utf-8").read()
        self.assertTrue(text.startswith("# MotionCal release notes\n"))
        for head in ("# MotionCal 0.41.0", "# MotionCal 0.40.3", "# MotionCal 0.40.2", "# MotionCal 0.21.0",
                     "## How 0.40.3 was tested", "## Commands",
                     "## Acknowledgements and origin of the code"):
            self.assertIn("\n" + head + "\n", text)

    def test_every_command_is_in_the_command_list(self):
        src = open(os.path.join(ROOT, "klippy_extras", "motioncal.py")).read()
        names = set(re.findall(r"help_(MOTIONCAL_[A-Z_]+)\s*=", src)) | {"MOTIONCAL_PHASE"}
        from motioncal import mech      # the Mechanics tab's checks bring their own (0.43.0)
        names |= {"MOTIONCAL_" + c[0] for c in mech.commands()}
        self.assertGreater(len(names), 30)
        doc = open(os.path.join(ROOT, "docs", "commands.md"), encoding="utf-8").read()
        missing = sorted(n for n in names if "`%s`" % n not in doc)
        self.assertEqual(missing, [])
        listed = set(re.findall(r"`(MOTIONCAL_[A-Z_]+)`", doc))
        self.assertEqual(sorted(listed - names), [])           # and none that does not exist

    def test_the_documents_quote_the_sentence_the_code_says(self):
        from motioncal import installrev
        for name in ("README.md", "docs/install.md"):
            text = open(os.path.join(ROOT, name), encoding="utf-8").read()
            self.assertIn(installrev.message(), text, name)

    def test_nothing_private_in_the_tree(self):
        """Home network addresses and device serial numbers stay out of a
        public repository."""
        pat = re.compile(r"\b192\.168\.\d+\.\d+\b|usb-[A-Za-z0-9]+_[A-Za-z0-9]+_[0-9A-Fa-f]{16,}")
        hits = []
        for d, ds, fs in os.walk(ROOT):
            ds[:] = [x for x in ds if x not in ("__pycache__", ".pytest_cache", ".git", "sim_out")]
            for f in fs:
                if f.endswith((".npz", ".pyc")):
                    continue
                with open(os.path.join(d, f), errors="ignore") as fh:
                    for m in pat.finditer(fh.read()):
                        hits.append("%s: %s" % (os.path.relpath(os.path.join(d, f), ROOT), m.group(0)))
        self.assertEqual(hits, [])
