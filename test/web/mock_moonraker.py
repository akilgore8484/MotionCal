"""Stand-in for Moonraker + Klipper so the dashboard page can be tested in a
browser. Uses MotionCal's real WebAPI class against a data folder; a fake
G-code side "runs" commands by stepping the progress."""
import json, os, re, sys, threading, time, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from motioncal import webapi                      # noqa: E402
from motioncal import __version__ as VERSION      # noqa: E402
from motioncal.phase.tables import ProfileStore   # noqa: E402

CONFIG = sys.argv[1]
WEBROOT = sys.argv[2]
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8765
DATA = os.path.join(CONFIG, "MotionCal")
LOCK = threading.Lock()
APPLIED = []
SCRIPTS = []
SHAPER = {"x": {"type": "mzv", "freq": 62.0, "damping": 0.099},
          "y": {"type": "mzv", "freq": 63.8, "damping": 0.127}}
SHAPER_CFG = {k: dict(v) for k, v in SHAPER.items()}
SHAPER_CFG0 = {k: dict(v) for k, v in SHAPER.items()}
CALLS = {}
DRIVER = {"stepper_x": {"toff": 3, "hstrt": 5, "hend": 2}, "stepper_y": {"toff": 3, "hstrt": 5, "hend": 2}}
AUTOTUNE = {"stepper_x": os.environ.get("MOCK_AUTOTUNE", "1") == "1"}
# StealthChop tuning (0.40.0): two Z motors in StealthChop, one of them with
# TMC Autotune set up (its values cannot be saved). MOCK_STEALTH=none: no
# motor is in StealthChop.
STEALTH = {} if os.environ.get("MOCK_STEALTH") == "none" else {
    "stepper_z": {"config": {"pwm_ofs": 36, "pwm_grad": 14}, "autotune": False},
    "stepper_z1": {"config": {"pwm_ofs": 36, "pwm_grad": 14}, "autotune": True}}
THEME = os.environ.get("MOCK_THEME", "")
if THEME:
    THEME = ('<script>try{localStorage.setItem("motioncal.theme","%s")}catch(e){}</script>'
             % re.sub(r"[^a-z0-9_-]", "", THEME.lower())).encode()
TOOL = {"homed": "xyz", "print": "standby"}     # /mock/state (0.44.0)
FAULT = {}          # set through /mock/fault?shaper=keep_y|refuse|; /mock/blip?n=2
STATE = {"state": "ready", "msg": "Printer is ready"}
CAMS = [{"name": "bed cam", "enabled": True, "service": "webrtc-camerastreamer",
         "stream_url": "/webcam/webrtc", "snapshot_url": "/cam.jpg", "target_fps": 5,
         "rotation": 0, "flip_horizontal": True, "flip_vertical": False},
        {"name": "mjpeg cam", "enabled": True, "service": "mjpegstreamer",
         "stream_url": "/cam.jpg", "snapshot_url": "/cam.jpg"}]


class Cfg:
    def getlist(self, k, d): return [WEBROOT]
    def getboolean(self, k, d): return True


class Mutex:
    def test(self): return False


class Reactor:
    def monotonic(self): return time.time()
    def register_callback(self, cb): threading.Thread(target=cb, args=(0,), daemon=True).start()


class Motor:
    def __init__(self, name, store, muted=None):
        self.name, self.store, self.muted = name, store, muted
    def status(self):
        p = self.store.load(self.name)
        return {"attached": p is not None, "wanted": True,
                "active": p is not None and self.muted is None, "muted": self.muted,
                "harmonics": list(p.harmonics) if p else [],
                "points": p.point_count() if p else 0, "compression_error_us": 3.0,
                "ramp_speed": 6.2, "coarsened": False, "source": p.source if p else None,
                "chip": ((p.meta or {}).get("chip") or ("beacon" if self.name == "stepper_x" else None)) if p else None,
                "single_value": []}


class Engine:
    def __init__(self, store):
        self.motors = {"stepper_x": Motor("stepper_x", store),
                       "stepper_y": Motor("stepper_y", store,
                                          "driver setup differs from the calibration (chopper settings)")}
    def status(self): return {n: m.status() for n, m in self.motors.items()}
    def link_status(self):
        if FAULT.get("link") == "none":
            return {}
        return {"mcu": {"kind": "UART 250000 baud", "rate": 25000.0, "send": 9200.0, "peak_send": 14800.0,
                        "peak_bytes": 2900.0, "peak_s": 0.116, "trips": 0, "last_trip": None}}


class Phase:
    def __init__(self):
        self.store = ProfileStore(os.path.join(DATA, "phase"))
        self.engine = Engine(self.store)
        self.error = None
        self.wrapped = ["G28", "Z_TILT_ADJUST", "BED_MESH_CALIBRATE"]

    @property
    def autostart_error(self):
        return ("the stored phase tables could not be switched on when Klipper started "
                "(ReactorError: Internal error - reactor pause disabled). stepper_x and stepper_y "
                "run WITHOUT phase correction. Press On, or home (it is tried again then)"
                ) if FAULT.get("autostart") == "failed" else None


class Printer:
    def __init__(self): self.eps = {}
    def lookup_object(self, n, default=None):
        return self if n == "webhooks" else default
    def register_endpoint(self, path, cb): self.eps[path] = cb
    def get_start_args(self): return {"config_file": os.path.join(CONFIG, "printer.cfg")}


class Gcode:
    def __init__(self, ml): self.ml = ml
    def get_mutex(self): return Mutex()
    def respond_info(self, m): pass
    def run_script(self, script):
        SCRIPTS.append(script)
        w = self.ml.web
        if script.startswith(("MOTIONCAL_DRIVER_SET", "MOTIONCAL_DRIVER_MOTOR")):
            # Drivers tab (0.40.0): test/web/mock_drivers.py keeps the records
            import mock_drivers
            return mock_drivers.handle(
                script, DRIVER, AUTOTUNE, DATA, APPLIED,
                lambda req: self.run_script("MOTIONCAL_SAVE_PENDING REQ=%s" % req))
        if script.startswith("MOTIONCAL_INCLUDES_SEEN"):
            import mock_incsave     # the note about a line that left an included file (0.40.1)
            return mock_incsave.seen()
        if script.startswith("MOTIONCAL_"):
            # Mechanics tab (0.43.0): test/web/mock_mech.py and its mock_mech_<name>.py
            import mock_mech
            r = mock_mech.handle(script, DATA, APPLIED)
            if r is not None:
                return r
        if script.startswith("MOTIONCAL_HOMING_APPLY"):
            # sensorless homing sensitivity (0.40.0): test/web/mock_homing.py
            import mock_homing
            return mock_homing.handle(script, DATA, APPLIED)
        if script.startswith("MOTIONCAL_EXTRUDER_APPLY"):
            # extruder driver tune (0.40.1): test/web/mock_exttest.py
            import mock_exttest
            return mock_exttest.handle(script, DATA, APPLIED)
        if script.startswith("MOTIONCAL_STEALTH_APPLY"):
            # StealthChop start values (0.40.0): the record keeping of the real command
            from motioncal import cfgsave
            import threading
            APPLIED.append(script)
            kv = dict(x.split("=") for x in script.split()[1:])
            save = kv.get("SAVE") == "1"
            queue = kv.get("QUEUE") == "1" and not save
            st = kv["STEPPER"]
            vals = {"pwm_ofs": int(kv["PWM_OFS"]), "pwm_grad": int(kv["PWM_GRAD"])}
            if st not in STEALTH:
                raise Exception("%s has no driver with pwm_ofs / pwm_grad" % st)
            if (save or queue) and STEALTH[st]["autotune"]:
                raise Exception("TMC Autotune is set up for %s" % st)
            title = "%s: StealthChop start values pwm_ofs %d, pwm_grad %d" % (
                st, vals["pwm_ofs"], vals["pwm_grad"])
            want = {"tmc2209 " + st: {"driver_" + f: v for f, v in vals.items()}}
            before = dict(STEALTH[st]["config"])
            STEALTH[st]["config"] = dict(vals)
            rec = cfgsave.begin(DATA, "stealth", kv.get("REQ", ""), want, save, title)
            if queue:
                cfgsave.pending_add(DATA, {"key": "stealth:" + st, "kind": "stealth", "stepper": st,
                                           "values": vals, "before": before, "title": title})
            if not save:
                cfgsave.finish(DATA, rec, cfgsave.APPLIED, now=want, queued=queue); return
            cfgsave.finish(DATA, rec, cfgsave.SAVING)

            def restart_sth():
                time.sleep(2.5)
                cfgsave.finish(DATA, cfgsave.load(DATA), cfgsave.SAVED, now=want)
            threading.Thread(target=restart_sth, daemon=True).start()
            return
        if script.startswith(("MOTIONCAL_DRIVER_APPLY", "MOTIONCAL_LIMITS_APPLY",
                              "MOTIONCAL_SAVE_PENDING", "MOTIONCAL_DISCARD_PENDING")):
            # 0.30.1 / 0.31.0: the same record keeping as the real commands
            from motioncal import cfgsave
            import threading
            if FAULT.get("delay") and script.startswith(("MOTIONCAL_DRIVER_APPLY", "MOTIONCAL_LIMITS_APPLY")):
                # 0.44.0 (finding 27): a command that takes a while, as SET_TMC_FIELD does on a printer
                # (it waits for the MCU): /mock/fault?delay=0.6
                time.sleep(float(FAULT["delay"]))
            APPLIED.append(script)
            kv = dict(x.split("=") for x in script.split()[1:])
            save = kv.get("SAVE") == "1"
            queue = kv.get("QUEUE") == "1" and not save

            def restart_cfg(want):
                time.sleep(2.5)
                cfgsave.finish(DATA, cfgsave.load(DATA), cfgsave.SAVED, now=want)
            if script.startswith("MOTIONCAL_DISCARD_PENDING"):
                for i in cfgsave.pending_load(DATA):
                    if i["kind"] == "driver":
                        import mock_drivers
                        mock_drivers.put_back(DRIVER, i)
                    elif i["kind"] == "stealth":
                        STEALTH[i["stepper"]]["config"] = dict(i["before"])
                    elif i["kind"] == "homing":
                        import mock_homing
                        mock_homing.put_back(i)
                    elif i["kind"] == "extruder":
                        import mock_exttest
                        mock_exttest.put_back(i)
                    elif isinstance(i.get("undo"), list):
                        # any other kind: the commands it wrote down for the way back
                        # (as the real MOTIONCAL_DISCARD_PENDING does)
                        for line in i["undo"]:
                            self.run_script(str(line))
                cfgsave.pending_clear(DATA)
                # 0.44.0: what the real command says at its end (the page reads it from the Status log);
                # /mock/fault?discard=fail: an item that cannot be put back
                if FAULT.get("discard") == "fail":
                    raise Exception("MotionCal: could not put back: stepper_x chopper settings (no earlier value). "
                                    "A Klipper restart returns everything to what printer.cfg says.")
                w.note("the printer is back to what it was; nothing was saved")
                return
            if script.startswith("MOTIONCAL_SAVE_PENDING"):
                items = cfgsave.pending_load(DATA)
                if not items:
                    raise Exception("nothing is waiting to be saved")
                import mock_incsave     # lines in included files (0.40.1); nothing without MOCK_INCLUDES
                want, notes = {}, mock_incsave.save(kv, items, DATA)
                for i in items:
                    if i["kind"] == "motor":
                        want[i["section"]] = dict(i["options"])
                        import mock_drivers
                        mock_drivers.saved([i])
                    if i["kind"] == "driver":
                        import mock_drivers
                        want[mock_drivers.section(i["stepper"])] = {"driver_" + f: i["tuned"][f] for f in i["tuned"]}
                        if i.get("autotune_off"):
                            AUTOTUNE[i["stepper"]] = False
                            notes.append("TMC autotune switched off for %s" % i["stepper"])
                    elif i["kind"] == "limits":
                        want["printer"] = {"max_accel": i["accel"]}
                    elif i["kind"] == "stealth":
                        want["tmc2209 " + i["stepper"]] = {"driver_" + f: v for f, v in i["values"].items()}
                    elif i["kind"] == "homing":
                        for sec, opts in i["want"].items():
                            want.setdefault(sec, {}).update(opts)
                    elif i["kind"] == "extruder":
                        for sec, opts in i["want"].items():
                            want.setdefault(sec, {}).update(opts)
                        if i.get("autotune_off"):
                            notes.append("TMC autotune switched off for the extruder")
                    elif i["kind"] != "motor" and isinstance(i.get("want"), dict):
                        # any other kind that carries its values (as the real save does)
                        for sec, opts in i["want"].items():
                            want.setdefault(sec, {}).update(opts)
                rec = cfgsave.begin(DATA, "batch", kv.get("REQ", ""), {}, True,
                                    "; ".join(i["title"] for i in items), notes)
                cfgsave.finish(DATA, rec, cfgsave.SAVING, want=want)
                shp = [i for i in items if i["kind"] == "shaper"]
                cfgsave.pending_clear(DATA)
                if shp:
                    self.run_script("MOTIONCAL_SHAPER_APPLY %s SAVE=1 REQ=%s" % (" ".join(
                        "%s_TYPE=%s %s_FREQ=%s" % (i["axis"], i["pick"][0], i["axis"], i["pick"][1])
                        for i in shp), kv.get("REQ", "")))
                threading.Thread(target=restart_cfg, args=(want,), daemon=True).start()
                return
            if script.startswith("MOTIONCAL_DRIVER_APPLY"):
                names = kv["STEPPER"].split(",")
                tuned = {f: int(kv[f.upper()]) for f in cfgsave.CHOPPER}
                at_off = kv.get("AUTOTUNE_OFF") == "1"
                for st in names:
                    if (save or queue) and AUTOTUNE.get(st) and not at_off:
                        raise Exception("[autotune_tmc %s] would set the driver again" % st)
                want = {"tmc2240 " + st: {"driver_" + f: tuned[f] for f in cfgsave.CHOPPER} for st in names}
                title = "%s: toff %s, hstrt %s, hend %s" % (" and ".join(names), kv["TOFF"], kv["HSTRT"], kv["HEND"])
                kind = "driver"
                before = {st: dict(DRIVER[st]) for st in names}
                for st in names:
                    DRIVER[st].update(tuned)
                notes = ["TMC autotune switched off for %s" % st for st in names if at_off and AUTOTUNE.get(st)]
                if queue:
                    for st in names:
                        cfgsave.pending_add(DATA, {"key": "driver:" + st, "kind": "driver", "stepper": st,
                                                   "tuned": tuned, "autotune_off": at_off and bool(AUTOTUNE.get(st)),
                                                   "before": before[st], "title": "%s: toff %s, hstrt %s, hend %s%s" % (
                                                       st, kv["TOFF"], kv["HSTRT"], kv["HEND"],
                                                       "; TMC autotune off" if at_off and AUTOTUNE.get(st) else "")})
            else:
                want = {"printer": {"max_accel": int(float(kv["ACCEL"]))}}
                title = "max_accel %s mm/s^2" % kv["ACCEL"]; kind = "limits"; notes = []
                if queue:
                    cfgsave.pending_add(DATA, {"key": "limits", "kind": "limits", "accel": int(float(kv["ACCEL"])),
                                               "before": 12000, "title": title})
            rec = cfgsave.begin(DATA, kind, kv.get("REQ", ""), want, save, title, notes if save else [])
            if not save:
                cfgsave.finish(DATA, rec, cfgsave.APPLIED, now=want, queued=queue); return
            cfgsave.finish(DATA, rec, cfgsave.SAVING)
            if kind == "driver" and kv.get("AUTOTUNE_OFF") == "1":
                for st in names:
                    AUTOTUNE[st] = False
            threading.Thread(target=restart_cfg, args=(want,), daemon=True).start()
            return
        if script.startswith("MOTIONCAL_SHAPER_APPLY"):
            # the same record keeping as the real command, on a pretend printer.
            # MOCK_SHAPER_FAULT: "keep_y" = the printer comes back from the
            # restart with its old Y; "refuse" = SAVE_CONFIG refuses.
            from motioncal import shaper_save
            APPLIED.append(script)
            kv = dict(x.split("=") for x in script.split()[1:])
            picks = {ax: (kv[ax + "_TYPE"], float(kv[ax + "_FREQ"]),
                          float(kv[ax + "_DAMPING"]) if ax + "_DAMPING" in kv else None)
                     for ax in "XY" if ax + "_TYPE" in kv}
            want = shaper_save.asked(picks); save = kv.get("SAVE") == "1"
            fault = FAULT.get("shaper") or os.environ.get("MOCK_SHAPER_FAULT", "")
            old = {k: (dict(v) if v else v) for k, v in SHAPER.items()}
            rec = shaper_save.begin(DATA, kv.get("REQ", ""), want, save, old)
            for ax, e in want.items():
                SHAPER[ax] = {"type": e["type"], "freq": e["freq"], "damping": e["damping"] or 0.1}
            if not save:
                shaper_save.finish(DATA, rec, shaper_save.APPLIED, now=dict(SHAPER))
                if kv.get("QUEUE") == "1":
                    from motioncal import cfgsave
                    for ax, (t, f, d) in picks.items():
                        cfgsave.pending_add(DATA, {"key": "shaper:" + ax, "kind": "shaper", "axis": ax,
                                                   "pick": [t, f, d], "before": old.get(ax.lower()),
                                                   "title": "%s input shaper: %s %.1f Hz" % (ax, t.upper(), f)})
                return
            if fault == "refuse":
                shaper_save.finish(DATA, rec, shaper_save.FAILED, now=dict(SHAPER),
                                   message="SAVE_CONFIG refused: section 'input_shaper' option "
                                   "'shaper_type_y' conflicts with included value. The setting is in "
                                   "use until the next restart but is not in printer.cfg."); return
            shaper_save.finish(DATA, rec, shaper_save.SAVING, now=dict(SHAPER))
            def restart():
                time.sleep(2.5)                      # Klipper restarting
                if fault == "keep_y" and "y" in old:
                    SHAPER["y"] = old["y"]
                for ax in SHAPER:
                    SHAPER_CFG[ax] = dict(SHAPER[ax]) if SHAPER[ax] else None
                shaper_save.after_restart(DATA, dict(SHAPER))
            import threading
            threading.Thread(target=restart, daemon=True).start()
            return
        if script.startswith("MOTIONCAL_SENSOR_CHECK"):
            from motioncal import sensors
            import numpy as np
            rng = np.random.default_rng(3); n = 4623
            t = 50. + np.arange(n) / 3082.; xyz = rng.normal(0, 30, (n, 3)) + np.array([190., -40., 9700.])
            good = dict(sensors.judge(t, xyz, 1.5), chip="adxl345")
            dead = dict(sensors.judge(np.zeros(0), np.zeros((0, 3)), 1.5), chip="beacon")
            time.sleep(1.0)
            self.ml.sensor_result = {"time": time.time(), "chips": [good, dead] if FAULT.get("sensor") == "dead" else
                                     [good, dict(sensors.judge(t[::2], xyz[::2], 1.5), chip="beacon")],
                                     "period_mm": 0.64, "sweep_fmax": 135.0}
            return
        if script.startswith("G28"):
            time.sleep(1); return
        w.begin(script.split()[0])
        rec = script.startswith("MOTIONCAL_TEST_SHAPER")
        if rec:     # what the Klipper part reports while a sweep records (0.30.0)
            self.ml.recording = {"id": "mock-x-1", "kind": "sweep", "axis": "x", "label": "input shaper X",
                                 "chips": ["adxl345"], "direction": [1.0, 0.0, 0.0],
                                 "fmin": 5.0, "fmax": 135.0, "hz_per_sec": 1.0}
        def share():
            try:
                json.dump({"busy": w.task is not None, "task": w.task, "stage": w.stage,
                           "progress": w.frac, "recording": getattr(self.ml, "recording", None)},
                          open(os.environ.get("MC_KLIPPY_STATE", "/tmp/fake_klippy_state.json"), "w"))
            except Exception:
                pass
        share()
        for i in range(60):
            if w.stop_requested:
                self.ml.recording = None
                w.end("stopped from the dashboard"); share(); return
            w.progress(i / 60., "pass %d of 60 (mock)" % (i + 1))
            if i % 10 == 0: w.note("mock step %d" % i)
            time.sleep(0.25)
        self.ml.recording = None
        rid = None
        if os.environ.get("MOCK_NEW_RUN") and script.startswith("MOTIONCAL_TEST_BELTS"):
            import shutil
            src = os.path.join(DATA, "runs", os.environ["MOCK_NEW_RUN"])
            rid = time.strftime("20270101-%H%M%S")
            dst = os.path.join(DATA, "runs", rid)
            shutil.copytree(src, dst)
            for fn in ("meta.json", "results.json"):
                d = json.load(open(os.path.join(dst, fn))); d["run_id"] = rid
                json.dump(d, open(os.path.join(dst, fn), "w"))
            # the new run's report, where the analysis leaves it (0.43.0: the page opens a belt report by itself)
            for rep in (os.path.join(DATA, "reports", "MotionCal-%s.html" % os.environ["MOCK_NEW_RUN"]),
                        os.path.join(src, "report.html")):
                if os.path.isfile(rep):
                    os.makedirs(os.path.join(DATA, "reports"), exist_ok=True)
                    shutil.copyfile(rep, os.path.join(DATA, "reports", "MotionCal-%s.html" % rid))
                    break
        w.end("done (mock)", rid)
        share()


class ML:
    version = os.environ.get("MOCK_VERSION", VERSION)
    def __init__(self):
        self.printer = Printer(); self.reactor = Reactor(); self.data_dir = DATA
        self.phase = Phase(); self.gcode = Gcode(self)
        self.shaper_now = lambda: dict(SHAPER)
        self.shaper_config = lambda: dict(SHAPER_CFG)
        self.sensor_result = None
        self.sensor_last = lambda: self.sensor_result
        from motioncal import shaper_save as _ss
        self.shaper_last = lambda: _ss.load(DATA)
        from motioncal import cfgsave as _cs
        self.cfg_last = lambda: _cs.load(DATA)
        self.cfg_pending = lambda: [{"key": i["key"], "kind": i["kind"], "title": i["title"]}
                                    for i in _cs.pending_load(DATA)]
        import mock_incsave     # a setting an included file already sets (0.40.1): MOCK_INCLUDES
        inc_status = mock_incsave.setup(CONFIG, self.printer, DATA)
        if inc_status:
            self.cfg_includes = inc_status
        def driver_info(name):
            if name not in DRIVER:
                raise ValueError("no stepper named %s" % name)
            at = AUTOTUNE.get(name)
            return {"stepper": name, "section": "tmc2240 " + name, "live": dict(DRIVER[name]),
                    "config": {"toff": 3, "hstrt": 5, "hend": 2}, "autotune": bool(at),
                    "autotune_section": "autotune_tmc " + name if at else None,
                    "autotune_files": ["autotune.cfg"] if at else [],
                    "autotune_changes": [{"option": "driver_tbl", "field": "tbl", "config": 2, "live": 1}] if at else [],
                    "autotune_thresholds": [{"field": "tcoolthrs", "option": "coolstep_threshold",
                                             "what": "CoolStep above this speed", "live": 120, "config": None}] if at else [],
                    "enable_pin": True, "others": [n for n in DRIVER if n != name],
                    "queued": next((i["tuned"] for i in _cs.pending_load(DATA) if i["key"] == "driver:" + name), None),
                    "include_conflicts": []}
        self.driver_info = driver_info

        def driver_report(stepper=None, coolstep=None, hysteresis=False):
            import mock_drivers     # the Drivers tab's made-up printer
            return mock_drivers.report(DRIVER, AUTOTUNE, DATA, stepper, coolstep, hysteresis)
        self.driver_report = driver_report

        def stealth_info():
            # what exp_stealth.info() reports on a printer: X/Y in SpreadCycle,
            # the Z motors as STEALTH says
            label = ""      # 0.40.3: the key stays, always empty (exp_stealth.LABEL)
            ms = [{"stepper": n, "ok": False, "label": label, "section": "tmc2240 " + n,
                   "source": "TMC2240 datasheet, Automatic Tuning (Table 10)", "stealthchop": False,
                   "below": None, "why": "this motor runs SpreadCycle; nothing to tune"} for n in DRIVER]
            for n, s in STEALTH.items():
                ms.append({"stepper": n, "ok": True, "label": label, "section": "tmc2209 " + n, "why": "",
                           "source": "TMC2209 datasheet rev. 1.09, sections 6.1 and 6.3.1",
                           "stealthchop": True, "below": None, "config": dict(s["config"]), "irun": 20,
                           "run_current": 0.8, "autotune": s["autotune"], "notes": [],
                           "can_save": not s["autotune"],
                           "save_why": ("TMC Autotune is set up for %s and sets pwm_ofs and pwm_grad itself "
                                        "every time Klipper starts, so a saved value would be lost. Switch "
                                        "it off for this motor first" % n) if s["autotune"] else ""})
            return {"label": label, "motors": ms, "any": any(m["ok"] for m in ms),
                    "rpm_band": [60.0, 300.0], "rpm_target": 134}
        self.stealth_info = stealth_info

        def homing_info():      # sensorless homing tuning: test/web/mock_homing.py
            import mock_homing
            return mock_homing.info(DATA)
        self.homing_info = homing_info

        def mech_info():        # Mechanics tab (0.43.0): test/web/mock_mech.py
            import mock_mech
            return mock_mech.info(DATA)
        self.mech_info = mech_info

        def extruder_info():    # the two extruder tests: test/web/mock_exttest.py
            import mock_exttest
            return mock_exttest.info(DATA)
        self.extruder_info = extruder_info
        self.sweep_defaults = lambda: {"mode": "sweep", "hz_per_sec": 1.0, "accel_per_hz": 60.0,
                                       "sweeping_accel": 400.0, "sweeping_period": 1.2,
                                       "move_speed": 50.0, "fmin": 5.0, "fmax": 135.0,
                                       "point": [195.0, 192.5, 20.0], "travel_speed": 150.0,
                                       "max_velocity": 400.0}
        self.info = {"accelerometers": [{"name": "adxl345"}, {"name": "beacon"},
                                        {"name": "lis2dw bed"}]}
        self.accel_chips = ["adxl345"]
        self.web = webapi.WebAPI(self, Cfg())


ml = ML()
ml.web.install()
if os.environ.get("MOCK_INSTALL_NOTICE") == "1":     # test/web/install_notice.py
    from motioncal import installrev                 # noqa: E402
    ml.install_notice = [round(time.time(), 1), installrev.message()]
if os.environ.get("MOCK_LAST_RUN"):
    ml.web.last = {"task": "run", "result": "done", "finished": time.time(), "run": os.environ["MOCK_LAST_RUN"]}


class Req:
    def __init__(self, p): self.params, self.result = p, None
    def get_str(self, k, default=None):
        v = self.params.get(k, default)
        if v is None: raise Exception("missing " + k)
        return str(v)
    def get_dict(self, k, default=None): return self.params.get(k, default)
    class error(Exception):      # a class, as Klipper's web_request.error is (0.44.0: the catch-all tells a refusal from a fault by it)
        pass
    def send(self, d): self.result = d


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _file(self, path, ctype, attach=False):
        if not os.path.isfile(path): return self._json(404, {"error": {"message": "not found"}})
        b = open(path, "rb").read()
        self.send_response(200); self.send_header("Content-Type", ctype)
        if attach:      # Moonraker serves /server/files/... as a download
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % os.path.basename(path))
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path.startswith("/printer/objects/query") and FAULT.get("blip"):
            FAULT["blip"] -= 1
            return self._json(503, {"error": {"message": "Klippy busy (mock)"}})
        if u.path.startswith("/printer/objects/query"):
            st = {"motioncal": ml.web.get_status(0), "webhooks": {"state": STATE["state"], "state_message": STATE["msg"]},
                  "print_stats": {"state": TOOL["print"]}, "toolhead": {"homed_axes": TOOL["homed"], "max_accel": 12000.0, "max_velocity": 400.0,
                                                                   "position": [195.0, 192.5, 20.0, 0.0],
                                                                   "axis_minimum": [0.0, 0.0, -2.0, 0.0],
                                                                   "axis_maximum": [390.0, 385.0, 340.0, 0.0]},
                  "configfile": {"save_config_pending_items": {"bed_mesh default": {"points": "..."}}}}
            return self._json(200, {"result": {"eventtime": 0, "status": st}})
        if u.path == "/mock/state":       # 0.44.0: homed axes and the print state (/mock/state?homed=xy&print=printing)
            q = dict(x.split("=", 1) for x in (u.query or "").split("&") if "=" in x)
            if "homed" in q: TOOL["homed"] = q["homed"]
            if "print" in q: TOOL["print"] = q["print"]
            return self._json(200, {"tool": TOOL})
        if u.path == "/mock/live":        # 0.44.0: a run that belongs to the test running now (/mock/live?run=<id>, empty: none)
            q = dict(x.split("=", 1) for x in (u.query or "").split("&") if "=" in x)
            ml.web.live_runs = set([q["run"]]) if q.get("run") else set()
            return self._json(200, {"live": sorted(ml.web.live_runs)})
        if u.path == "/mock/fault":
            q = dict(x.split("=") for x in (u.query or "").split("&") if "=" in x)
            FAULT.update(q); return self._json(200, {"fault": FAULT})
        if u.path == "/mock/blip":
            q = dict(x.split("=") for x in (u.query or "").split("&") if "=" in x)
            FAULT["blip"] = int(q.get("n", 1)); return self._json(200, {"fault": FAULT})
        if u.path == "/mock/reset":
            SHAPER.update({k: dict(v) for k, v in SHAPER_CFG0.items()}); SHAPER_CFG.update({k: dict(v) for k, v in SHAPER_CFG0.items()})
            FAULT.clear(); del APPLIED[:]
            try: os.remove(os.path.join(DATA, "shaper_last.json"))
            except OSError: pass
            from motioncal import shaper_save as _ss
            _ss._cache.pop(DATA, None)
            return self._json(200, {"ok": True})
        if u.path == "/mock/calls":       # how often each Klipper endpoint was asked
            return self._json(200, {"calls": dict(CALLS)})
        if u.path == "/mock/nofiles":     # make run files unfetchable (data folder outside config)
            FAULT["nofiles"] = True
            return self._json(200, {"ok": True})
        if u.path == "/mock/applied":
            return self._json(200, {"applied": APPLIED, "scripts": SCRIPTS})
        if u.path == "/mock/drv":         # Drivers tab: motors on/off, busy, a TMC2660 clock (0.40.1)
            import mock_drivers
            q = dict(x.split("=", 1) for x in (u.query or "").split("&") if "=" in x)
            return self._json(200, mock_drivers.control(q))
        if u.path == "/server/webcams/list":
            return self._json(200, {"result": {"webcams": CAMS}})
        if u.path == "/cam.jpg":
            return self._file(os.path.join(WEBROOT, "cam.jpg"), "image/jpeg")
        if u.path.startswith("/server/files/config/"):
            rel = urllib.parse.unquote(u.path[len("/server/files/config/"):])
            p = os.path.normpath(os.path.join(CONFIG, rel))
            if p.endswith(".json") and FAULT.get("nofiles"):
                return self._json(404, {"error": {"message": "not found"}})
            ct = ("text/html" if p.endswith(".html") else "application/json"
                  if p.endswith(".json") else "application/zip")
            return self._file(p, ct, attach=True)
        p = os.path.normpath(os.path.join(WEBROOT, u.path.lstrip("/")))
        if os.path.isdir(p): p = os.path.join(p, "index.html")
        if THEME and u.path in ("/motioncal/", "/motioncal/index.html") and os.path.isfile(p):
            # MOCK_THEME: serve the dashboard with that theme already chosen in the browser
            page = open(p, "rb").read().replace(b"<head>", b"<head>\n" + THEME, 1)
            self.send_response(200); self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(page))); self.end_headers(); self.wfile.write(page)
            return
        return self._file(p, "text/html")
    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        if u.path == "/printer/emergency_stop":
            STATE.update(state="shutdown", msg="Shutdown due to webhooks request")
            return self._json(200, {"result": "ok"})
        if u.path == "/printer/firmware_restart":
            STATE.update(state="ready", msg="Printer is ready")
            return self._json(200, {"result": "ok"})
        cb = ml.printer.eps.get(u.path[len("/printer/"):])
        CALLS[u.path[len("/printer/"):]] = CALLS.get(u.path[len("/printer/"):], 0) + 1
        if not cb: return self._json(404, {"error": {"message": "no endpoint"}})
        r = Req(body)
        try:
            with LOCK: cb(r)
        except Exception as e:
            return self._json(400, {"error": {"message": str(e)}})
        return self._json(200, {"result": r.result})




ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
