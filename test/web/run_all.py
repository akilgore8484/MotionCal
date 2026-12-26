#!/usr/bin/env python3
"""Run every dashboard browser test, side by side.

  python3 test/web/run_all.py                 all tests, 3 at a time
  python3 test/web/run_all.py --jobs 2
  python3 test/web/run_all.py --only flows,exp_apply
  python3 test/web/run_all.py --theme machined     (instrument, slate, titanium, duotone, machined, clean)
  python3 test/web/run_all.py --page /path/to/another/index.html

Each test gets a fresh copy of its mock printer folder (from --mocks, default
/tmp: mock, mock2, mock3, mock4), the dashboard as it is in the repository
now, and a port of its own. Nothing is stopped that this script did not
start. The tests that need the MotionCal service on its usual port (7150) run
inside a private network of their own where the system allows that (Linux,
root); otherwise they run one after another once the others have finished.

One line per test: name, PASS or FAIL, seconds, the test's last line. A test
fails on a non-zero exit code, or when its last line says FAIL or lists
something under bad:, errors: or failed:. Exit code 1 if anything failed.
Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TIMEOUT = 600
BAD_LAST = re.compile(r"FAIL|bad: \[.+\]|errors: \[|failed: \[")
SERVICE_PORT = 7150
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")      # as in the page's picker


class T:
    """One test script run. args: extra arguments after the port; {data} is the
    copy's MotionCal folder."""
    def __init__(self, name, script=None, args=()):
        self.name, self.script, self.args = name, script or name, tuple(args)


class U:
    """Tests that share one freshly started mock printer (usually one test)."""
    def __init__(self, mock, tests, env=None, fixture=None, clean=()):
        self.mock, self.tests, self.env = mock, tests, dict(env or {})
        self.fixture = fixture          # None, "service" or "clash": both need port 7150
        self.clean = tuple(clean)       # extra files removed from the copy's MotionCal folder
        self.name = tests[0].name


M4 = ("shaper_last.json",)
TWR = ("tower_plan.json", "tower_settings.json", "tower_state.json")
SQR = ("square.json", "tower_settings.json", "mock_square_mode.txt", "cfg_last.json", "cfg_pending.json")
UNITS = (
    [U("mock", [T(n)]) for n in ("shaper_save", "reliability", "phase_dialogs", "flows", "everything",
                                  "options", "buttons", "safety", "sensor_check", "help_view",
                                  "nav_back", "refresh")]
    + [U("mock", [T("autorefresh")], env={"MOCK_NEW_RUN": "20261218-072517"}),
       # 0.44.0: the dashboard's fixes from the review of 0.43.1 (emergency stop, Mechanics buttons, overlapping drawings,
       # the service's token, waiting for a change before the save, the new belt rating, deleting a run...); writes and
       # deletes files in the copy and starts a stand-in for the service on a port of its own
       U("mock", [T("d0440_view", args=("{data}",))], clean=("cfg_last.json", "cfg_pending.json")),
       # 0.44.0 (finding 43): deleting runs from History as a user would; with the run list from Klipper, and (below)
       # from the MotionCal service
       U("mock", [T("d_delete_view", args=("{data}",))]),
       # the short list of shapers and "Show all shapers" (0.40.2); writes its own runs into the copy
       U("mock", [T("shaper_view", args=("{data}",))]),
       # 0.41.0: the main-peak column, the corrected damping, peaks the sweep never passed through,
       # and results without those fields; writes its own runs into the copy
       U("mock", [T("shaper_041", args=("{data}",))]),
       # 0.41.0: a printer on Kalico's bleeding-edge branch ("Kalico score", the least-smoothing rule,
       # Kalico's own pick as "More robust"), the same printer as stored before, and stock Klipper;
       # writes its own runs into the copy
       U("mock", [T("shaper_kalico", args=("{data}",))]),
       # 0.41.0: one answer from two sensors on an axis (its own card, "Use…", the dialog takes it),
       # sensors that disagree, a two-sensor run stored before, one sensor; writes its own runs into the copy
       U("mock", [T("shaper_both", args=("{data}",))]),
       # 0.41.0: "left after a corner", the dialog's choice between both sensors and one of them, the lines
       # beside a recommendation; writes its own runs into the copy
       U("mock", [T("shaper_ringing", args=("{data}",))]),
       # 0.41.0: speeds to avoid per measured direction, "still rising", "too narrow to measure";
       # writes its own runs into the copy
       U("mock", [T("vib_view", args=("{data}",))]),
       # 0.42.0: long lines on the Overview's result cards; writes its own runs into the copy
       U("mock4", [T("overview_cards", args=("{data}",))], clean=M4),
       # 0.42.0: the Tips card and "Copy for printer.cfg" on plain http; writes its own run into the copy
       U("mock", [T("tips_view", args=("{data}",))]),
       # 0.42.1: a Pulse run without a recommendation for Y; the words about Sweep and Pulse; writes its own run into the copy
       U("mock", [T("untrusted_view", args=("{data}",))]),
       # 0.42.3: a page the browser kept from an earlier version notices it and loads the new one
       U("mock", [T("old_page")]),
       U("mock2", [T("phase_view", args=("{data}",))]),
       # 0.41.0: the headline's range, a harmonic made worse, points measured twice; and results
       # without those fields; writes its own runs into the copy
       U("mock2", [T("phase_041", args=("{data}",))]),
       U("mock2", [T("history_view")]),
       # 0.41.0: also the level rule, the sweep maps and the mounting tilt; writes its own runs into the copy
       U("mock3", [T("belts_view", args=("", "{data}"))]),
       # 0.44.1: the dashboard's part of the point release (belt rating words, trends, recovery list, ...)
       U("mock3", [T("d0441_view", args=("{data}",))]),
       # 0.45.0: Alan's own drag map runs with the analysis as it is now, the position-lost state (mock4); the belt rating's
       # alignment evidence and peak stability (mock3)
       U("mock4", [T("d0450_view", args=("{data}", "drag"))], clean=M4),
       U("mock3", [T("d0450_view@belts", "d0450_view", args=("{data}", "belts"))]),
       # 0.45.1: the drag map's slow SGT search: Alan's four Voron runs stopped at 40 mm/s, the slow strokes that raised SGT,
       # X and Y homed again before the faster strokes (mock4)
       U("mock4", [T("d0451_view", args=("{data}",))], clean=M4),
       # 0.41.0: the line about lost samples on the shaper and belt cards; writes its own run into the copy
       U("mock3", [T("capture_view", args=("{data}",))]),
       U("mock3", [T("run_files")]),
       U("mock4", [T("exp_apply")], clean=M4),
       # StealthChop tuning: with motors in StealthChop, and with none (the tile is greyed out)
       U("mock4", [T("stealth_view", args=("{data}",))], clean=M4),
       U("mock4", [T("stealth_view@none", "stealth_view", args=("{data}", "none"))],
         env={"MOCK_STEALTH": "none"}, clean=M4),
       U("mock4", [T("themes")], clean=M4),
       U("mock4", [T("motor_form")], clean=M4),
       U("mock4", [T("drivers_view")], clean=M4),
       # the extruder on the Drivers tab (0.40.1): set as its maker says; in StealthChop under
       # TMC Autotune; and an extruder without a TMC driver
       U("mock4", [T("extruder_drivers", args=("orbiter",))], env={"MOCK_EXTRUDER": "orbiter"},
         clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       U("mock4", [T("extruder_drivers@autotune", "extruder_drivers", args=("autotune",))],
         env={"MOCK_EXTRUDER": "stealth", "MOCK_EXT_AUTOTUNE": "1"},
         clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       U("mock4", [T("extruder_drivers@none", "extruder_drivers", args=("none",))],
         env={"MOCK_EXTRUDER": "none"}, clean=M4),
       U("mock4", [T("cam_exp")], clean=M4),
       # the two extruder tests (0.40.1): an Orbiter on a TMC2209; a sensor that reports filament;
       # TMC autotune on the extruder; no driver Klipper can talk to; no extruder motor at all
       U("mock4", [T("extruder_tests", args=("{data}",))], clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       U("mock4", [T("extruder_tests@filament", "extruder_tests", args=("{data}", "filament"))],
         env={"MOCK_EXTTEST": "filament"}, clean=M4),
       U("mock4", [T("extruder_tests@autotune", "extruder_tests", args=("{data}", "autotune"))],
         env={"MOCK_EXTTEST": "autotune"}, clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       U("mock4", [T("extruder_tests@nodriver", "extruder_tests", args=("{data}", "nodriver"))],
         env={"MOCK_EXTTEST": "nodriver"}, clean=M4),
       U("mock4", [T("extruder_tests@none", "extruder_tests", args=("{data}", "none"))],
         env={"MOCK_EXTTEST": "none"}, clean=M4),
       # a motor whose vibration is below the sensor's noise: "not measurable", nothing ranked
       U("mock4", [T("extruder_tests@quiet", "extruder_tests", args=("{data}", "quiet"))],
         env={"MOCK_EXTTEST": "quiet"}, clean=M4),
       # the extruder vibration result by wall speed (0.40.3), with the first real run; and the same
       # run as 0.40.2 stored it
       U("mock4", [T("extruder_speed", args=("{data}",))], clean=M4),
       # "not run on a real printer yet" is gone (0.40.3): the page's source, its help texts, every tab
       U("mock4", [T("label_sweep")], clean=M4),
       # sensorless homing tuning: X sensorless and Y on a switch, and no axis that can be tuned
       U("mock4", [T("homing_view", args=("{data}",))], clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       U("mock4", [T("homing_view@none", "homing_view", args=("{data}", "none"))],
         env={"MOCK_HOMING": "none"}, clean=M4),
       # X on a TMC5160 with TMC autotune: SGT counts the other way and also feeds CoolStep
       U("mock4", [T("homing_view@sgt", "homing_view", args=("{data}", "sgt"))],
         env={"MOCK_HOMING": "sgt"}, clean=M4 + ("cfg_last.json", "cfg_pending.json")),
       # Mechanics tab, skew and size from one printed square (0.43.0): the card, the print file, the
       # measurements, Use… and the waiting list, a check print; then a config without [skew_correction],
       # and a stored profile that PRINT_START loads
       U("mock4", [T("mech_square_view", args=("{data}",))], clean=M4 + SQR),
       U("mock4", [T("mech_square_view@nosection", "mech_square_view", args=("{data}", "nosection"))],
         env={"MOCK_SQUARE": "nosection"}, clean=M4 + SQR),
       U("mock4", [T("mech_square_view@loaded", "mech_square_view", args=("{data}", "loaded"))],
         env={"MOCK_SQUARE": "loaded"}, clean=M4 + SQR),
       # Mechanics tab (0.43.0), rail drag map: CoreXY on TMC2209; drivers without a load reading;
       # one axis that can be measured (TMC5160) and one that cannot
       U("mock4", [T("mech_drag_view", args=("{data}",))], clean=M4),
       U("mock4", [T("mech_drag_view@none", "mech_drag_view", args=("{data}", "none"))],
         env={"MOCK_DRAG": "none"}, clean=M4),
       U("mock4", [T("mech_drag_view@half", "mech_drag_view", args=("{data}", "half"))],
         env={"MOCK_DRAG": "half"}, clean=M4),
       # Mechanics tab, the lost-steps check (0.43.0)
       U("mock4", [T("mech_steps_view", args=("{data}",))], clean=M4 + ("mech_steps.json",)),
       # 0.43.0: the report of a finished belt test opens by itself (a belt test alone; "Everything")
       U("mock3", [T("belt_report_open")], env={"MOCK_NEW_RUN": "20261220-073200"}),
       U("mock", [T("belt_report_open@all", "belt_report_open", args=("all",))],
         env={"MOCK_NEW_RUN": "20261218-072517"}),
       # Mechanics tab, Z backlash (0.43.0): a Beacon; a switching probe, which cannot show lost
       # motion (the card says why and offers no test); no probe
       U("mock4", [T("mech_tab_view")], clean=M4 + SQR + ("mech_steps.json",)),      # the tab's frame (0.43.1)
       U("mock4", [T("mech_zlash_view", args=("{data}",))], clean=M4),
       U("mock4", [T("mech_zlash_view@switch", "mech_zlash_view", args=("{data}", "switch"))],
         env={"MOCK_ZLASH": "switch"}, clean=M4),
       U("mock4", [T("mech_zlash_view@none", "mech_zlash_view", args=("{data}", "none"))],
         env={"MOCK_ZLASH": "none"}, clean=M4),
       # with the MotionCal service and a fake Klipper socket
       U("mock4", [T("service_view"), T("help_view@service", "help_view")], fixture="service", clean=M4),
       U("mock", [T("d_delete_view@service", "d_delete_view", args=("{data}",))], fixture="service"),
       # shaper comparison tower (0.40.1): the tick column, the setup dialog, the file, the result card;
       # then a config without a nozzle size, and (no service) the greyed-out button with its reason
       U("mock4", [T("tower_view", args=("{data}",))], fixture="service", clean=M4 + TWR),
       U("mock4", [T("tower_view@nonozzle", "tower_view", args=("{data}", "nonozzle"))],
         fixture="service", env={"MOCK_TOWER": "nonozzle"}, clean=M4 + TWR),
       # pressure advance that cannot be switched off (a non-linear model): said, not claimed off
       U("mock4", [T("tower_view@paon", "tower_view", args=("{data}", "paon"))],
         fixture="service", env={"MOCK_TOWER": "paon"}, clean=M4 + TWR),
       U("mock4", [T("tower_view@off", "tower_view", args=("{data}", "off"))], clean=M4 + TWR),
       # a setting an included file already sets (0.40.1): the line is named and asked about before
       # the save; and a setting two included files set, which MotionCal will not touch
       U("mock4", [T("incsave_view", args=("{data}",))], env={"MOCK_INCLUDES": "edit"},
         clean=M4 + ("cfg_includes.json",)),
       U("mock4", [T("incsave_view@blocked", "incsave_view", args=("{data}", "blocked"))],
         env={"MOCK_INCLUDES": "blocked"}, clean=M4 + ("cfg_includes.json",)),
       # something else already on the service's usual port
       U("mock4", [T("port_clash")], fixture="clash", clean=M4)])
# the long ones first, so the short ones fill the gaps
UNITS.sort(key=lambda u: 0 if u.fixture else 1)

OUT = threading.Lock()


def say(text):
    with OUT:
        print(text, flush=True)


PORT_LOCK = threading.Lock()
PORTS_GIVEN = {}      # port -> when it was given out (not given again for 30 s, while its program starts)


def free_port():
    """A free port; from MC_PORT_RANGE ("8870-8899") when that is set, so that runs side by side keep to their own ports."""
    rng = os.environ.get("MC_PORT_RANGE", "")
    if rng:
        lo, hi = (int(x) for x in rng.split("-"))
        with PORT_LOCK:
            for p in range(lo, hi + 1):
                if time.time() - PORTS_GIVEN.get(p, 0) < 30:
                    continue
                s = socket.socket()
                try:
                    s.bind(("127.0.0.1", p))
                except OSError:
                    continue
                finally:
                    s.close()
                PORTS_GIVEN[p] = time.time()
                return p
        raise RuntimeError("no free port in MC_PORT_RANGE " + rng)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_port(port, seconds, proc=None):
    end = time.time() + seconds
    while time.time() < end:
        if proc is not None and proc.poll() is not None:
            return False
        try:
            socket.create_connection(("127.0.0.1", port), 0.3).close()
            return True
        except OSError:
            time.sleep(0.15)
    return False


def stop(procs):
    """Stop only what this script started, by process id."""
    for p in procs:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass
    end = time.time() + 4
    for p in procs:
        try:
            p.wait(max(0.1, end - time.time()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()


def spawn(cmd, log, env):
    return subprocess.Popen(cmd, cwd=REPO, env=env, stdout=open(log, "wb"), stderr=subprocess.STDOUT,
                            start_new_session=True)


def copy_tree(src, dst):
    if shutil.which("cp"):
        subprocess.run(["cp", "-a", src, dst], check=True)
    else:
        shutil.copytree(src, dst, symlinks=True)


def fresh_copy(unit, mocks, work):
    """A private copy of the mock printer folder, cleaned as the old script's start() did."""
    base = os.path.join(mocks, unit.mock)
    for part in ("config", "mainsail"):
        copy_tree(os.path.join(base, part), os.path.join(work, part))
    data = os.path.join(work, "config", "MotionCal")
    runs = os.path.join(data, "runs")
    for n in (os.listdir(runs) if os.path.isdir(runs) else ()):
        if n.startswith("20270101-"):
            shutil.rmtree(os.path.join(runs, n), ignore_errors=True)
    for n in ("cfg_pending.json", "cfg_last.json", "service_port.json") + unit.clean:
        try:
            os.remove(os.path.join(data, n))
        except OSError:
            pass
    # the dashboard as it is in the repository now
    page = os.path.join(work, "mainsail", "motioncal")
    os.makedirs(page, exist_ok=True)
    shutil.copyfile(os.path.join(REPO, "web", "index.html"), os.path.join(page, "index.html"))
    return data


def run_test(test, port, data, env, logdir):
    cmd = [sys.executable, os.path.join(HERE, test.script + ".py"), str(port)]
    cmd += [a.format(data=data) for a in test.args]
    log = os.path.join(logdir, test.name.replace("@", "_") + ".log")
    t0 = time.time()
    with open(log, "wb") as f:
        p = subprocess.Popen(cmd, cwd=REPO, env=env, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            rc = p.wait(TIMEOUT)
        except subprocess.TimeoutExpired:
            stop([p])
            rc = "timeout after %d s" % TIMEOUT
    lines = [x for x in open(log, errors="replace").read().splitlines() if x.strip()]
    last = lines[-1] if lines else "(no output)"
    ok = rc == 0 and not BAD_LAST.search(last)
    return {"name": test.name, "ok": ok, "rc": rc, "secs": time.time() - t0, "last": last,
            "tail": lines[-15:], "log": log}


def run_unit(unit, opts, logdir, only):
    """Start the mock printer (and what the unit needs beside it), run its tests, stop everything."""
    tests = [t for t in unit.tests if not only or t.name in only or t.name.split("@")[0] in only]
    out = []
    for t in list(tests):
        if not os.path.isfile(os.path.join(HERE, t.script + ".py")):
            out.append({"name": t.name, "ok": True, "skipped": True, "secs": 0.0,
                        "last": "skipped: test/web/%s.py does not exist yet" % t.script})
            tests.remove(t)
    if not tests:
        return out
    work = tempfile.mkdtemp(prefix="mcweb-%s-" % unit.name)
    procs = []
    try:
        data = fresh_copy(unit, opts.mocks, work)
        port = free_port()
        env = dict(os.environ, PYTHONUNBUFFERED="1", MC_PORT=str(port), MC_MOCK=work,
                   MC_KLIPPY_STATE=os.path.join(work, "klippy_state.json"), MC_SVC_PORT=str(SERVICE_PORT))
        if opts.theme:
            env.update(MC_THEME=opts.theme, MOCK_THEME=opts.theme)
        env.update(unit.env)
        flog = lambda n: os.path.join(logdir, "%s.%s.log" % (unit.name, n))
        mock = spawn([sys.executable, os.path.join(HERE, "mock_moonraker.py"), os.path.join(work, "config"),
                      os.path.join(work, "mainsail"), str(port)], flog("mock"), env)
        procs.append(mock)
        if not wait_port(port, 20, mock):
            raise RuntimeError("the mock printer did not start; see " + flog("mock"))
        time.sleep(1.0)
        if opts.page:       # a given page instead (the mock has just installed the repository's)
            shutil.copyfile(opts.page, os.path.join(work, "mainsail", "motioncal", "index.html"))
        if unit.fixture:
            procs.append(spawn([sys.executable, os.path.join(HERE, "fake_klippy.py"), data,
                                os.path.join(work, "k.sock")], flog("fake_klippy"), env))
            if unit.fixture == "clash":   # a silent program on the service's usual port
                procs.append(spawn([sys.executable, "-c",
                                    "import socket,time;s=socket.socket();"
                                    "s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
                                    "s.bind(('0.0.0.0',%d));s.listen(1);time.sleep(%d)" % (SERVICE_PORT, TIMEOUT + 60)],
                                   flog("listener"), env))
            time.sleep(1.0)
            procs.append(spawn([sys.executable, "-m", "motioncal.service", "--data", data], flog("service"), env))
            time.sleep(3.0)
        for t in tests:
            out.append(run_test(t, port, data, env, logdir))
    except Exception as e:                      # a broken setup fails every test of the unit
        for t in tests[len([r for r in out if not r.get("skipped")]):]:
            out.append({"name": t.name, "ok": False, "rc": "setup", "secs": 0.0, "last": "setup failed: %s" % e,
                        "tail": [], "log": logdir})
    finally:
        stop(procs)
        if not opts.keep:
            shutil.rmtree(work, ignore_errors=True)
    return out


# ---- a private network for the units that need port 7150 -------------------------------------------

def own_network():
    """Move this process into a network of its own and switch its loopback on. Linux, root."""
    import fcntl
    import struct
    os.unshare(os.CLONE_NEWNET)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    flags = struct.unpack("16sH", fcntl.ioctl(s, 0x8913, struct.pack("16sH", b"lo", 0)))[1]   # SIOCGIFFLAGS
    fcntl.ioctl(s, 0x8914, struct.pack("16sH", b"lo", flags | 1))                              # SIOCSIFFLAGS, IFF_UP
    s.close()


def can_isolate():
    code = ("import sys;sys.path.insert(0,%r);import run_all,socket;run_all.own_network();"
            "s=socket.socket();s.bind(('127.0.0.1',%d));s.listen(1);"
            "socket.create_connection(('127.0.0.1',%d),1).close()" % (HERE, SERVICE_PORT, SERVICE_PORT))
    try:
        return subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=20).returncode == 0
    except Exception:
        return False


def run_unit_isolated(unit, opts, logdir, only):
    """The same unit, in a child process that has a network of its own."""
    res = os.path.join(logdir, "%s.result.json" % unit.name)
    cmd = [sys.executable, os.path.abspath(__file__), "--child", unit.name, "--result", res,
           "--mocks", opts.mocks, "--logdir", logdir]
    if opts.theme:
        cmd += ["--theme", opts.theme]
    if opts.keep:
        cmd += ["--keep"]
    if opts.page:
        cmd += ["--page", opts.page]
    if only:
        cmd += ["--only", ",".join(sorted(only))]
    p = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True)
    try:
        return json.load(open(res))
    except (OSError, ValueError):
        return [{"name": t.name, "ok": False, "rc": p.returncode, "secs": 0.0,
                 "last": "could not run in a private network", "tail": (p.stdout + p.stderr).splitlines()[-15:],
                 "log": logdir} for t in unit.tests]


def report(r):
    if r.get("skipped"):
        say("%-18s SKIP          %s" % (r["name"], r["last"]))
        return
    say("%-18s %s %5.0f s  %s" % (r["name"], "PASS" if r["ok"] else "FAIL", r["secs"], r["last"][:150]))
    if not r["ok"]:
        say("\n".join("    | " + x[:200] for x in ["exit: %s   log: %s" % (r["rc"], r["log"])] + r["tail"]))


def main():
    ap = argparse.ArgumentParser(description="Run the dashboard browser tests side by side.")
    ap.add_argument("--jobs", type=int, default=3, help="how many run at once (default 3)")
    ap.add_argument("--only", default="", help="comma-separated test names")
    ap.add_argument("--theme", default="", choices=("",) + THEMES,
                    help="run every test in this dashboard theme: " + ", ".join(THEMES))
    ap.add_argument("--mocks", default=os.environ.get("MC_MOCKS", "/tmp"), help="folder holding mock, mock2, ...")
    ap.add_argument("--page", default="", help="test this dashboard file instead of web/index.html")
    ap.add_argument("--logdir", default="")
    ap.add_argument("--keep", action="store_true", help="keep the temporary copies")
    ap.add_argument("--no-isolation", action="store_true",
                    help="never use a private network; run the port-7150 tests one after another at the end")
    ap.add_argument("--child", default="", help=argparse.SUPPRESS)
    ap.add_argument("--result", default="", help=argparse.SUPPRESS)
    opts = ap.parse_args()
    only = set(x.strip() for x in opts.only.split(",") if x.strip())

    if opts.child:                          # one unit, in a network of its own
        unit = next(u for u in UNITS if u.name == opts.child)
        own_network()
        json.dump(run_unit(unit, opts, opts.logdir, only), open(opts.result, "w"))
        return 0

    known = set(t.name for u in UNITS for t in u.tests) | set(t.name.split("@")[0] for u in UNITS for t in u.tests)
    if only - known:
        ap.error("no such test: %s" % ", ".join(sorted(only - known)))
    logdir = opts.logdir or os.path.join(tempfile.gettempdir(), "mc-webtests", time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(logdir, exist_ok=True)
    units = [u for u in UNITS if not only or any(t.name in only or t.name.split("@")[0] in only for t in u.tests)]
    isolate = (not opts.no_isolation) and any(u.fixture for u in units) and can_isolate()
    side = [u for u in units if isolate or not u.fixture]
    after = [u for u in units if u.fixture and not isolate]
    results, lock, t0 = [], threading.Lock(), time.time()

    def work(queue):
        while True:
            with lock:
                if not queue:
                    return
                u = queue.pop(0)
            rs = (run_unit_isolated if (u.fixture and isolate) else run_unit)(u, opts, logdir, only)
            with lock:
                results.extend(rs)
            for r in rs:
                report(r)

    queue = list(side)
    threads = [threading.Thread(target=work, args=(queue,)) for _ in range(max(1, opts.jobs))]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    if after:
        say("-- the tests that need port %d, one after another --" % SERVICE_PORT)
        work(list(after))

    ran = [r for r in results if not r.get("skipped")]
    bad = [r["name"] for r in ran if not r["ok"]]
    say("-" * 78)
    say("%d passed, %d failed%s, %d skipped in %.0f s (%d at a time%s%s). Logs: %s"
        % (len(ran) - len(bad), len(bad), (": " + ", ".join(bad)) if bad else "",
           len(results) - len(ran), time.time() - t0, max(1, opts.jobs),
           ", theme " + opts.theme if opts.theme else "",
           "" if isolate or not after else ", port-%d tests one after another" % SERVICE_PORT, logdir))
    return 1 if bad or not ran else 0


if __name__ == "__main__":
    sys.exit(main())
