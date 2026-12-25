"""Dashboard API: command whitelist, settings, page install, JSON safety."""
import json, os, tempfile, unittest
import numpy as np
from motioncal import webapi


class Cfg:
    def __init__(self, roots): self.roots = roots
    def getlist(self, k, d): return self.roots
    def getboolean(self, k, d): return True


class Printer:
    def __init__(self, cfgdir): self.eps, self.cfgdir = {}, cfgdir
    def lookup_object(self, n, default=None): return self if n == "webhooks" else default
    def register_endpoint(self, p, cb): self.eps[p] = cb
    def register_event_handler(self, ev, cb): self.events = getattr(self, "events", {}); self.events[ev] = cb
    def get_start_args(self): return {"config_file": os.path.join(self.cfgdir, "printer.cfg")}


class Mutex:
    def test(self): return False


class Gcode:
    def __init__(self): self.scripts = []
    def get_mutex(self): return Mutex()
    def run_script(self, s): self.scripts.append(s)


class Reactor:
    def monotonic(self): return 0.
    def register_callback(self, cb): cb(0)


class Req:
    def __init__(self, p): self.params, self.result = p, None
    def get_str(self, k, default=None):
        v = self.params.get(k, default)
        if v is None: raise Exception("missing")
        return str(v)
    def get_dict(self, k, default=None): return self.params.get(k, default)
    def error(self, m): return ValueError(m)
    def send(self, d): self.result = d


class ML:
    version = "test"
    def __init__(self, d, roots):
        self.printer, self.reactor, self.gcode = Printer(d), Reactor(), Gcode()
        self.data_dir = os.path.join(d, "MotionCal")
        self.info = {}
        self.phase = type("P", (), {"engine": None, "error": None, "store": None})()
        self.web = webapi.WebAPI(self, Cfg(roots))


class WebAPITest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = os.path.join(self.tmp, "mainsail")
        os.makedirs(self.root)
        open(os.path.join(self.root, "index.html"), "w").write("<html>mainsail</html>")
        self.ml = ML(self.tmp, [self.root])

    def call(self, name, params):
        r = Req(params)
        self.ml.printer.eps["motioncal/" + name](r)
        return r.result

    def test_endpoints_registered(self):
        self.assertEqual(set(self.ml.printer.eps), {"motioncal/" + n for n in (
            "run", "stop", "runs", "run_data", "profiles", "settings", "compare", "driver_info",
            # 0.40.0
            "motors", "driver_report", "stealth_info", "homing_info", "mech_info",
            # 0.40.1
            "tower_info", "extruder_info",
            # 0.43.0: the skew and size square's start and end lines
            "square_lines",
            # 0.44.0: deleting a run (finding 43)
            "delete_run")})

    def test_run_whitelist(self):
        res = self.call("run", {"command": "test_shaper", "args": {"AXIS": "X"}})
        self.assertEqual(self.ml.gcode.scripts[-1], res["queued"])
        self.assertIn("CONFIRM=1", res["queued"])
        for bad in ({"command": "firmware_restart"},
                    {"command": "test_shaper", "args": {"AXIS": "X\nG28"}},
                    {"command": "test_shaper", "args": {"AXIS": "X;M112"}},
                    {"command": "test_shaper", "args": {"FOO": "1"}}):
            with self.assertRaises(ValueError):
                self.call("run", bad)

    def test_shaper_apply_command(self):
        res = self.call("run", {"command": "shaper_apply", "args": {
            "X_TYPE": "ei", "X_FREQ": "83.0", "X_DAMPING": "0.060", "SAVE": "1"}})
        self.assertEqual(res["queued"], "MOTIONCAL_SHAPER_APPLY X_TYPE=ei X_FREQ=83.0 "
                         "X_DAMPING=0.060 SAVE=1")       # no CONFIRM: nothing moves
        with self.assertRaises(ValueError):
            self.call("run", {"command": "shaper_apply", "args": {"X_TYPE": "ei SAVE_CONFIG"}})

    def test_sweep_settings_and_args(self):
        s = self.call("settings", {"settings": {
            "sweep_mode": "pulse", "accel_per_hz": "100", "hz_per_sec": 1,
            "move_speed": 0}})["settings"]
        self.assertEqual((s["sweep_mode"], s["accel_per_hz"], s["move_speed"]),
                         ("pulse", 100.0, 0.0))
        for bad in ({"sweep_mode": "wobble"}, {"accel_per_hz": 900},
                    {"hz_per_sec": 5}):
            with self.assertRaises(ValueError):
                self.call("settings", {"settings": bad})
        res = self.call("run", {"command": "test_belts", "args": {
            "MODE": "PULSE", "ACCEL_PER_HZ": "100", "HZ_PER_SEC": "1"}})
        self.assertEqual(res["queued"], "MOTIONCAL_TEST_BELTS MODE=PULSE "
                         "ACCEL_PER_HZ=100 HZ_PER_SEC=1 CONFIRM=1")
        with self.assertRaises(ValueError):          # not a sweep test
            self.call("run", {"command": "test_vibrations", "args": {"MODE": "PULSE"}})

    def test_belt_repeats(self):
        s = self.call("settings", {"settings": {"belt_repeats": "3"}})["settings"]
        self.assertEqual(s["belt_repeats"], "3")
        self.call("settings", {"settings": {"belt_repeats": ""}})
        for bad in ("0", "4", "two", "2 CONFIRM=1"):
            with self.assertRaises(ValueError):
                self.call("settings", {"settings": {"belt_repeats": bad}})
        res = self.call("run", {"command": "test_belts",
                                "args": {"BELT_REPEATS": "1"}})
        self.assertEqual(res["queued"],
                         "MOTIONCAL_TEST_BELTS BELT_REPEATS=1 CONFIRM=1")
        with self.assertRaises(ValueError):
            self.call("run", {"command": "test_shaper",
                              "args": {"BELT_REPEATS": "1"}})

    def test_test_options(self):
        s = self.call("settings", {"settings": {
            "point_x": 195, "point_y": 192.5, "freq_end": 135, "axes_speed": 80,
            "vib_size": 100, "shaper_axes": "X", "chip": "adxl345,beacon"}})["settings"]
        self.assertEqual((s["point_y"], s["shaper_axes"], s["chip"]),
                         (192.5, "X", "adxl345,beacon"))
        for bad in ({"shaper_axes": "Z"}, {"vib_size": 5}, {"freq_end": 900}):
            with self.assertRaises(ValueError):
                self.call("settings", {"settings": bad})
        res = self.call("run", {"command": "axes_map", "args": {
            "X": "195", "Y": "192.5", "AXES_SPEED": "80", "TRAVEL_SPEED": "120"}})
        self.assertIn("AXES_SPEED=80", res["queued"])
        res = self.call("run", {"command": "test_shaper", "args": {
            "AXIS": "XY", "FREQ_START": "5", "FREQ_END": "135"}})
        self.assertIn("AXIS=XY", res["queued"])

    def test_settings_roundtrip(self):
        s = self.call("settings", {"settings": {"vib_speed_step": "15", "chip": "adxl345"}})["settings"]
        self.assertEqual(s["vib_speed_step"], 15.0)
        self.assertEqual(self.call("settings", {})["settings"]["chip"], "adxl345")

    def test_install_and_foreign_page(self):
        self.ml.web.install()
        page = os.path.join(self.root, "motioncal", "index.html")
        self.assertIn(b"MotionCal dashboard", open(page, "rb").read(300))
        nav = json.load(open(os.path.join(self.tmp, ".theme", "navi.json")))
        self.assertEqual(sum(1 for n in nav if n.get("title") == "MotionCal"), 1)
        self.ml.web.install()          # second start: no duplicate menu entry
        nav = json.load(open(os.path.join(self.tmp, ".theme", "navi.json")))
        self.assertEqual(sum(1 for n in nav if n.get("title") == "MotionCal"), 1)
        open(page, "w").write("<html>someone else's page</html>")
        self.ml.web.install()
        self.assertIn("someone else", open(page).read())

    def test_menu_icon_is_updated_only_when_it_is_ours(self):
        from motioncal import webapi
        navi = os.path.join(self.tmp, ".theme", "navi.json")
        os.makedirs(os.path.dirname(navi))
        old_icon = webapi.WebAPI.OLD_ICONS[0]
        json.dump([{"title": "Docs", "href": "https://example.org"},
                   {"title": "MotionCal", "href": "/motioncal/", "target": "_self",
                    "position": 33, "icon": old_icon}], open(navi, "w"))
        self.ml.web.install()
        nav = json.load(open(navi))
        self.assertEqual(len(nav), 2)
        mine = [n for n in nav if n.get("href") == "/motioncal/"][0]
        self.assertEqual(mine["icon"], webapi.WebAPI.NAV_ICON)       # an icon of an earlier build: replaced
        self.assertEqual(mine["position"], 33)                        # the user's own position: kept
        self.assertTrue(mine["icon"].startswith("M") and mine["icon"].endswith("Z"))
        mine["icon"] = "M1 1h22v22H1z"                                # the user picks their own icon
        json.dump(nav, open(navi, "w"))
        self.ml.web.install()
        self.assertEqual([n for n in json.load(open(navi)) if n.get("href") == "/motioncal/"][0]["icon"],
                         "M1 1h22v22H1z")

    def test_shutdown_marks_run(self):
        self.ml.web.begin("x")
        self.ml.printer.events["klippy:shutdown"]()
        with self.assertRaises(webapi.Stopped):
            self.ml.web.check_stop()
        self.assertEqual(self.ml.web.get_status(0)["stage"], "Klipper shut down")

    def test_sequence_is_one_task(self):
        w = self.ml.web
        w.begin_sequence("everything", ["a", "b"])
        w.begin("part a")
        w.set_span(0., 1.)
        w.progress(1.)
        self.assertAlmostEqual(w.frac, 0.5)
        w.end("ok", "r1")
        self.assertEqual(w.task, "everything")      # still one task
        w.begin("part b")
        w.progress(.5)
        self.assertAlmostEqual(w.frac, 0.75)
        w.stop_requested = True
        w.end("stopped", "r2")
        self.assertTrue(w.stop_requested)           # survives a part's end
        w.end_sequence("done", "r2")
        self.assertIsNone(w.task)
        self.assertEqual(w.last["run"], "r2")
        self.assertFalse(w.stop_requested)

    def test_status_is_plain_json(self):
        self.ml.web.begin("x")
        self.ml.web.progress(np.float64(0.5), "stage")
        st = self.ml.web.get_status(0)
        json.dumps(st)
        self.assertIs(type(st["progress"]), float)


if __name__ == "__main__":
    unittest.main()
