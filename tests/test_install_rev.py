"""The install revision (0.40.3): after an update through Moonraker install.sh
has not run, so MotionCal must say when the new code needs it.

motioncal.INSTALL_REV is what the code needs; install.sh writes what it set
up into install.json; motioncal/installrev.py compares them; the Klipper
module says the sentence in the console at start and keeps it as the last
line of the Status card's log.
"""
import importlib.util
import json
import os
import re
import tempfile
import unittest

import motioncal
from motioncal import installrev, webapi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SENTENCE = ("MotionCal was updated and needs one more step: run "
            "~/MotionCal/install.sh once.")


def write(folder, obj, name="install.json"):
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, name), "w") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f)


class Isolated(unittest.TestCase):
    """No test here may look into the real home folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.data = os.path.join(self.tmp, "data")
        self.default = os.path.join(self.tmp, "default")
        self.fallback = os.path.join(self.tmp, "fallback")
        self._saved = (installrev.DEFAULT_DATA_DIR, installrev.FALLBACK_DIR)
        installrev.DEFAULT_DATA_DIR = self.default
        installrev.FALLBACK_DIR = self.fallback

    def tearDown(self):
        installrev.DEFAULT_DATA_DIR, installrev.FALLBACK_DIR = self._saved


class TheNumber(unittest.TestCase):
    def test_is_a_whole_number_of_one_or_more(self):
        self.assertIsInstance(motioncal.INSTALL_REV, int)
        self.assertNotIsInstance(motioncal.INSTALL_REV, bool)
        self.assertGreaterEqual(motioncal.INSTALL_REV, 1)

    def test_the_line_has_the_form_install_sh_reads(self):
        # install.sh finds the number with this pattern, without importing
        text = open(os.path.join(ROOT, "motioncal", "__init__.py")).read()
        found = re.findall(r"^INSTALL_REV = (\d+)\s*$", text, re.M)
        self.assertEqual(found, [str(motioncal.INSTALL_REV)])
        sh = open(os.path.join(ROOT, "install.sh")).read()
        self.assertIn(r'^INSTALL_REV = (\d+)\s*$', sh)

    def test_an_installation_without_a_record_counts_as_revision_one(self):
        # what the installers of 0.30.0 to 0.40.2 set up
        self.assertEqual(installrev.BASELINE, 1)


class Reading(Isolated):
    def test_no_file_is_no_record(self):
        self.assertIsNone(installrev.read(os.path.join(self.data, "install.json")))

    def test_a_good_record(self):
        write(self.data, {"install_rev": 3, "version": "9.9.9"})
        self.assertEqual(installrev.read(os.path.join(self.data, "install.json")), 3)

    def test_anything_else_is_no_record(self):
        for bad in ("", "not json", "[1, 2]", '"text"', "{}",
                    '{"install_rev": "2"}', '{"install_rev": 2.5}',
                    '{"install_rev": true}', '{"install_rev": 0}',
                    '{"install_rev": -1}', '{"install_rev": null}'):
            write(self.data, bad)
            self.assertIsNone(
                installrev.read(os.path.join(self.data, "install.json")), bad)

    def test_the_highest_record_of_the_three_places_counts(self):
        self.assertEqual(installrev.recorded(self.data), installrev.BASELINE)
        write(self.fallback, {"install_rev": 2})
        self.assertEqual(installrev.recorded(self.data), 2)
        write(self.default, {"install_rev": 4})
        self.assertEqual(installrev.recorded(self.data), 4)
        write(self.data, {"install_rev": 3})
        self.assertEqual(installrev.recorded(self.data), 4)
        self.assertEqual(installrev.recorded(None), 4)

    def test_a_data_dir_set_in_printer_cfg_is_read(self):
        write(self.data, {"install_rev": 5})
        self.assertEqual(installrev.recorded(self.data), 5)
        self.assertEqual(installrev.recorded(None), installrev.BASELINE)


class Notice(Isolated):
    def test_an_old_installation_without_a_record_is_not_nagged(self):
        """0.40.2 or earlier installed it, 0.40.3's files arrived, install.sh
        was not run: nothing to say, because revision 1 is what it has."""
        self.assertIsNone(installrev.notice(self.data, required=1))

    def test_this_version_says_nothing_after_its_own_install(self):
        write(self.default, {"install_rev": motioncal.INSTALL_REV})
        self.assertIsNone(installrev.notice(self.data))

    def test_this_version_without_a_record(self):
        # silent while the code needs no more than every installer set up;
        # the sentence from the first version that raises INSTALL_REV
        got = installrev.notice(self.data)
        if motioncal.INSTALL_REV <= installrev.BASELINE:
            self.assertIsNone(got)
        else:
            self.assertEqual(got, SENTENCE)

    def test_a_newer_code_revision_asks_for_install_sh(self):
        self.assertEqual(installrev.notice(self.data, required=2), SENTENCE)
        write(self.default, {"install_rev": 1})
        self.assertEqual(installrev.notice(self.data, required=2), SENTENCE)
        write(self.default, {"install_rev": 2})
        self.assertIsNone(installrev.notice(self.data, required=2))
        self.assertEqual(installrev.notice(self.data, required=3), SENTENCE)

    def test_a_damaged_record_counts_as_none(self):
        write(self.default, "{ half a file")
        self.assertEqual(installrev.notice(self.data, required=2), SENTENCE)
        self.assertIsNone(installrev.notice(self.data, required=1))

    def test_the_sentence_names_the_folder_it_is_installed_in(self):
        home = os.path.expanduser("~")
        self.assertEqual(installrev.message(), SENTENCE)
        self.assertEqual(installrev.message(os.path.join(home, "MotionCal")), SENTENCE)
        self.assertEqual(
            installrev.message("/opt/tools/mc"),
            "MotionCal was updated and needs one more step: run "
            "/opt/tools/mc/install.sh once.")
        self.assertEqual(
            installrev.notice(self.data, required=2, folder="/opt/tools/mc"),
            installrev.message("/opt/tools/mc"))


class LogLine(unittest.TestCase):
    def test_without_a_notice_the_log_is_untouched(self):
        lines = [[1.0, "a"], [2.0, "b"]]
        self.assertIs(installrev.with_notice(lines, None), lines)
        self.assertEqual(installrev.with_notice([], None), [])

    def test_the_notice_is_the_last_line(self):
        self.assertEqual(installrev.with_notice([], [5.0, "n"]), [[5.0, "n"]])
        got = installrev.with_notice([[1.0, "a"], [9.0, "b"]], [5.0, "n"])
        self.assertEqual(got, [[1.0, "a"], [9.0, "b"], [9.0, "n"]])     # never older than the line above it
        got = installrev.with_notice([[1.0, "a"]], [5.0, "n"])
        self.assertEqual(got[-1], [5.0, "n"])

    def test_it_is_not_repeated(self):
        lines = [[1.0, "a"], [5.0, "n"]]
        self.assertEqual(installrev.with_notice(lines, [5.0, "n"]), lines)

    def test_the_callers_list_is_not_changed(self):
        lines = [[1.0, "a"]]
        installrev.with_notice(lines, [5.0, "n"])
        self.assertEqual(lines, [[1.0, "a"]])


# -- the dashboard's status answer ------------------------------------------------
class Cfg:
    def getlist(self, k, d): return []
    def getboolean(self, k, d): return True


class Printer:
    def __init__(self, cfgdir): self.eps, self.cfgdir = {}, cfgdir
    def lookup_object(self, n, default=None): return self if n == "webhooks" else default
    def register_endpoint(self, p, cb): self.eps[p] = cb
    def register_event_handler(self, ev, cb): pass
    def get_start_args(self): return {"config_file": os.path.join(self.cfgdir, "printer.cfg")}


class Gcode:
    def __init__(self): self.said = []
    def get_mutex(self): return type("M", (), {"test": lambda s: False})()
    def run_script(self, s): pass
    def respond_info(self, text): self.said.append(text)


class Reactor:
    def monotonic(self): return 0.
    def register_callback(self, cb): cb(0)


class ML:
    version = "test"

    def __init__(self, d):
        self.printer, self.reactor, self.gcode = Printer(d), Reactor(), Gcode()
        self.data_dir = os.path.join(d, "MotionCal")
        self.info = {}
        self.phase = type("P", (), {"engine": None, "error": None, "store": None})()
        self.web = webapi.WebAPI(self, Cfg())


class StatusCard(unittest.TestCase):
    """The page shows the last 40 lines of status.log in the Status card; no
    change to the page was needed."""

    def setUp(self):
        self.ml = ML(tempfile.mkdtemp())

    def test_nothing_extra_without_a_notice(self):
        self.ml.web.note("hello")
        st = self.ml.web.get_status(0)
        self.assertEqual([l[1] for l in st["log"]], ["hello"])
        self.assertIsNone(st["install_notice"])
        json.dumps(st)

    def test_the_sentence_is_the_last_log_line(self):
        self.ml.install_notice = [100.0, SENTENCE]
        st = self.ml.web.get_status(0)
        self.assertEqual(st["log"], [[100.0, SENTENCE]])
        self.assertEqual(st["install_notice"], SENTENCE)

    def test_later_lines_cannot_push_it_out(self):
        self.ml.install_notice = [100.0, SENTENCE]
        for i in range(3 * webapi.LOG_LINES):       # far more than the log keeps
            self.ml.web.note("line %d" % i)
        st = self.ml.web.get_status(0)
        self.assertEqual(st["log"][-1][1], SENTENCE)
        self.assertEqual(sum(1 for l in st["log"] if l[1] == SENTENCE), 1)
        self.assertGreaterEqual(st["log"][-1][0], st["log"][-2][0])
        shown = st["log"][-40:]                      # what the page shows
        self.assertEqual(shown[-1][1], SENTENCE)
        # asking again does not add it a second time
        st = self.ml.web.get_status(0)
        self.assertEqual(sum(1 for l in st["log"] if l[1] == SENTENCE), 1)
        self.assertEqual(len(self.ml.web.log), webapi.LOG_LINES)

    def test_the_page_draws_the_log_in_the_status_card(self):
        page = open(os.path.join(ROOT, "web", "index.html")).read()
        # 0.44.0: the card is built once (stBuild, which holds id="log") and renderStatus() only changes its texts;
        # the log's lines are drawn in renderStatus(), up to its end (the help button put back as its last step)
        build = page[page.index("function stBuild("):page.index("function renderStatus()")]
        self.assertIn('id="log"', build)
        card = page[page.index("function renderStatus()"):]
        card = card[:card.index("renderMotors();decorateHelp()}", card.index("const lines="))]
        self.assertIn("(S.log||[]).slice(-40)", card)


# -- the Klipper module ------------------------------------------------------------
def load_ext():
    path = os.path.join(ROOT, "klippy_extras", "motioncal.py")
    spec = importlib.util.spec_from_file_location("mc_ext_installrev", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class AtKlipperStart(Isolated):
    def host(self):
        ext = load_ext()
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml.data_dir = self.data
        ml.gcode = Gcode()
        return ext, ml

    def test_nothing_is_said_when_the_installation_is_current(self):
        ext, ml = self.host()
        write(self.default, {"install_rev": motioncal.INSTALL_REV})
        ml._install_check()
        self.assertIsNone(ml.install_notice)
        self.assertEqual(ml.gcode.said, [])

    def test_an_installation_of_0_40_2_is_not_nagged(self):
        ext, ml = self.host()
        if motioncal.INSTALL_REV > installrev.BASELINE:
            self.skipTest("this version needs install.sh again, so it must say so")
        ml._install_check()
        self.assertIsNone(ml.install_notice)
        self.assertEqual(ml.gcode.said, [])

    def test_the_console_and_the_status_card_get_the_sentence(self):
        ext, ml = self.host()
        write(self.default, {"install_rev": motioncal.INSTALL_REV})
        saved = installrev.INSTALL_REV
        installrev.INSTALL_REV = motioncal.INSTALL_REV + 1      # a later version's code
        try:
            ml._install_check()
        finally:
            installrev.INSTALL_REV = saved
        want = installrev.message(ROOT)
        self.assertTrue(want.startswith("MotionCal was updated and needs one more step: run "))
        self.assertTrue(want.endswith("install.sh once."))
        self.assertEqual(ml.gcode.said, [want])
        self.assertEqual(ml.install_notice[1], want)
        self.assertIsInstance(ml.install_notice[0], float)

    def test_a_failure_of_the_check_never_stops_klipper(self):
        ext, ml = self.host()
        ml.gcode = None                     # respond_info would raise
        saved = installrev.INSTALL_REV
        installrev.INSTALL_REV = motioncal.INSTALL_REV + 1
        try:
            ml._install_check()             # must not raise
        finally:
            installrev.INSTALL_REV = saved

    def test_it_runs_at_klippy_ready_and_shows_in_motioncal_status(self):
        src = open(os.path.join(ROOT, "klippy_extras", "motioncal.py")).read()
        ready = src[src.index("    def _handle_ready(self):"):src.index("    def _install_check(self):")]
        self.assertIn("self._install_check()", ready)
        status = src[src.index("    def cmd_MOTIONCAL_STATUS("):]
        status = status[:status.index("help_MOTIONCAL_DRIVER_SNAPSHOT")]
        self.assertIn("install_notice", status)


if __name__ == "__main__":
    unittest.main()
