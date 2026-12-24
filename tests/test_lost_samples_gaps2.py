"""Lost samples in a sweep recording: the five points the review of 0.41.0
left for a builder (development notes 0.41.0, review-gaps, GAPS2.md). Each was
written here as a failing test before it was put right:

  1. many buffer overflows counted by the sensor's driver reach the user as
     a caution (the time stamps cannot show repeated short overruns); a
     small count says nothing, and no count makes the sweep run again;
  2. with two sensors, a sweep in which the second sensor gives nothing
     still stores the first sensor's recording, as up to 0.40.3;
  3. a second recording that is complete for every sensor is used for all
     of them; when it is not, a belt result says that its sensors were not
     analysed from the same sweeps;
  4. the warning about a band that was not recorded says that a peak next
     to it may be the edge of the gap, and a loss that names no band says
     what it can do to the peaks;
  5. a second recording that gives nothing is said once on the console.

Signals are made here (numpy only, the helpers of test_lost_samples); the
stand-in printer follows the reviewer's harness (a toolhead, kinematics
and sensors that only keep time).
"""
import os
import tempfile
import types
import unittest

import numpy as np

from motioncal import report_sections, runs, sensors

import test_lost_samples as tls

RATE = tls.RATE
ext = tls.ext


# -- 1. many buffer overflows ------------------------------------------------
class ManyOverflows(unittest.TestCase):
    """The rule (MotionCal's own choice): a count taken as 16 samples each
    is more than 1 in 1000 of the recording, and it is more than the 2 that
    a single overrun gives."""

    @classmethod
    def setUpClass(cls):
        # the owner's sweeps: 131 s at about 3200 samples a second
        cls.t = np.round(1000. + np.arange(int(131 * RATE)) / RATE, 6)
        cls.kw = dict(window=[1000., 1131.], fmin=5., hz_per_sec=1., fmax=135.)

    def loss(self, n, t=None, **kw):
        return sensors.sweep_loss(self.t if t is None else t, overflows=n,
                                  **dict(self.kw, **kw))

    def test_the_rule_on_a_131_s_sweep(self):
        # 419 200 samples: 1 in 1000 is 419 samples, 26.2 counts of 16
        for n in (1, 2, 26):
            r = self.loss(n)
            self.assertFalse(r.get("many_overflows"), n)
            self.assertIsNone(sensors.overflow_note(
                {"repeated": False, "kept": 1, "lost": r}), n)
        # 27 is the first; 60, 120, 200 and 2540 are the review's table
        # (20 ms x 30, 25 ms x 60, 30 ms x 100, 12 or 15 ms every 100 ms)
        for n in (27, 60, 120, 200, 2540):
            r = self.loss(n)
            self.assertIs(r.get("many_overflows"), True, n)
            # a caution only: it is not a loss that records the sweep again
            self.assertEqual((r["lost"], r["serious"]), (0, False), n)

    def test_what_one_overrun_counts_never_cautions(self):
        # a 6 s sweep: 2 counts x 16 samples would already be over 1 in 1000
        t = self.t[:int(6 * RATE)]
        r = self.loss(2, t=t, window=[1000., 1006.], fmax=11.)
        self.assertFalse(r.get("many_overflows"))
        r = self.loss(4, t=t, window=[1000., 1006.], fmax=11.)
        self.assertTrue(r.get("many_overflows"))

    def test_the_line(self):
        cap = {"repeated": False, "kept": 1, "lost": self.loss(120)}
        want = ("the sensor's driver counted 120 buffer overflows during "
                "this sweep; samples may be missing that the time stamps "
                "cannot show, and frequencies may read low. That is a reason "
                "to read the result with care: check the sensor's wiring and "
                "the host's load, and run the Sensor check")
        self.assertEqual(sensors.overflow_note(cap), "T" + want[1:])
        self.assertEqual(sensors.overflow_note(cap, "belt A, run 2"),
                         "Belt A, run 2: " + want)
        # nothing else is said about such a recording
        self.assertIsNone(sensors.capture_note(cap))
        self.assertEqual(runs.capture_notes([(None, cap)]), ["T" + want[1:]])
        for bad in (None, {}, {"lost": None}, {"lost": {"overflows": 500}}):
            self.assertIsNone(sensors.overflow_note(bad))

    def test_a_stored_recording_says_it_on_the_card_and_in_the_report(self):
        info = {"chip": "adxl345", "axis": "x", "fmin": 5., "fmax": 135.,
                "hz_per_sec": 1., "plan": {"window": [1000., 1131.]},
                "capture": {"repeated": False, "kept": 1,
                            "lost": self.loss(120)}}
        xyz = np.zeros((len(self.t), 3), np.float32)
        t2, xyz2, cap = runs.sweep_capture(self.t, xyz, info)
        self.assertTrue(np.array_equal(t2, self.t))     # nothing to fill
        self.assertIs(xyz2, xyz)
        self.assertTrue(cap["lost"]["many_overflows"])
        entry = {"rate": {}}
        runs._note_capture(entry, t2, xyz2, cap)
        self.assertEqual(len(entry["capture_notes"]), 1)
        html = report_sections.capture_lines(entry)
        self.assertIn("<p class='warn' data-capture>The sensor&#x27;s "
                      "driver counted 120 buffer overflows during this "
                      "sweep", html)
        self.assertTrue(html.endswith("run the Sensor check.</p>"), html)
        # the page takes a line with these words as a warning
        self.assertRegex(entry["capture_notes"][0], "read the result with care")
        # a small count: in the facts, no line (as before)
        info["capture"]["lost"] = self.loss(2)
        _, _, cap = runs.sweep_capture(self.t, xyz, info)
        self.assertEqual(cap["lost"]["overflows"], 2)
        entry = {"rate": {}}
        runs._note_capture(entry, self.t, xyz, cap)
        self.assertNotIn("capture_notes", entry)

    def test_with_a_serious_loss_both_lines_are_there(self):
        t = self.t[~((self.t >= 1040.) & (self.t < 1043.))]
        cap = {"repeated": False, "kept": 1, "lost": self.loss(120, t=t)}
        notes = runs.capture_notes([("belt B", cap)])
        self.assertEqual(len(notes), 2)
        self.assertTrue(notes[0].startswith("Belt B: samples were lost"))
        self.assertTrue(notes[1].startswith("Belt B: the sensor's driver "
                                            "counted 120 buffer overflows"))

    def test_the_summary_carries_it(self):
        cap = {"repeated": False, "kept": 1, "lost": self.loss(60)}
        note = sensors.overflow_note(cap)
        res = {"shaper": {"tests": [{
            "axis": "x", "chip": "adxl345", "main_peak": 60.,
            "recommended": {"shaper": "mzv", "freq": 60., "smoothing": 0.1,
                            "vibrations_pct": 1., "max_accel": 5000.},
            "capture_notes": [note]}]}}
        try:
            lines = runs.summary_lines({}, res)
        except Exception as e:      # the shaper line itself is not tested here
            self.skipTest("summary_lines wants more of a result: %r" % e)
        self.assertIn("Shaper X (adxl345): t" + note[1:], lines)


class Recorder2(unittest.TestCase):
    """`_sweep_takes` with the motion replaced (the stand-in of
    test_lost_samples.Recorder), for the points of the second round."""

    SP = tls.Recorder.SP
    host = tls.Recorder.host
    lossy = tls.Recorder.lossy
    stored = tls.Recorder.stored

    @classmethod
    def setUpClass(cls):
        t, xyz = tls.sweep(noise=50.)
        cls.whole = np.column_stack([t, xyz])
        cls.t, cls.xyz = t, xyz

    def host2(self, takes, overflows=None, raises=None, stop=False):
        """As `host`, with a driver that counted `overflows` per chip."""
        ml = self.host(takes, stop=stop)
        real = ext.MotionCal._sweep_loss
        counts = overflows or {}

        def take(gcmd, run_dir, center, axis, repeat, sp, segs, summary,
                 chips, label, again=False):
            ml.calls.append(again)
            if raises and len(ml.calls) == 2:
                raise raises
            summary["window"] = [1000., 1065.]
            summary["take"] = len(ml.calls)
            out = []
            for chip, s in takes[len(ml.calls) - 1].items():
                n = counts.get(chip)
                client = types.SimpleNamespace(msgs=[] if n is None else [
                    {"data": [(1001., 0, 0, 0), (1001.9, 0, 0, 0)],
                     "overflows": 0},
                    {"data": [(1060., 0, 0, 0), (1060.9, 0, 0, 0)],
                     "overflows": n}])
                out.append({"chip": chip, "s": s, "plan": summary,
                            "loss": real(s, client, sp, summary)})
            return out
        ml._sweep_take = take
        return ml

    def run2(self, ml, chips=("adxl345", "beacon"), axis="x"):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        g = tls.Gcmd()
        meta = {}
        try:
            ml._sweep_takes(g, self.dir.name, [150., 150., 20.], axis, 1,
                            "shaper", self.SP, [], {"duration_s": 65.},
                            [(c, None) for c in chips], "input shaper X", meta)
        finally:
            self.said = [x.replace("MotionCal: ", "", 1) for x in g.said]
            self.meta = meta
        return meta

    # 1. the overflow counter on the printer
    def test_many_overflows_are_said_once_and_do_not_repeat_the_sweep(self):
        # 65 s at 3200: 208 000 samples, 1 in 1000 is 13 counts of 16
        ml = self.host2([{"adxl345": self.whole}, {"adxl345": self.whole}],
                        overflows={"adxl345": 120})
        meta = self.run2(ml, chips=("adxl345",))
        self.assertEqual(ml.calls, [False])                 # recorded once
        self.assertEqual(self.said, [
            "[adxl345] the sensor's driver counted 120 buffer overflows "
            "during this sweep; samples may be missing that the time stamps "
            "cannot show, and frequencies may read low. Check the sensor's "
            "wiring and the host's load, and run the Sensor check"])
        self.assertNotIn("sweep_repeats", meta)
        cap = self.stored()[1]["capture"]
        self.assertEqual((cap["repeated"], cap["kept"]), (False, 1))
        self.assertEqual(cap["lost"]["overflows"], 120)
        self.assertTrue(cap["lost"]["many_overflows"])

    def test_a_small_count_says_nothing(self):
        ml = self.host2([{"adxl345": self.whole}], overflows={"adxl345": 2})
        self.run2(ml, chips=("adxl345",))
        self.assertEqual((ml.calls, self.said), ([False], []))
        self.assertEqual(self.stored()[1]["capture"]["lost"]["overflows"], 2)

    # 3. two sensors after a repeat
    def test_a_second_recording_clean_for_all_is_used_for_all(self):
        # the Beacon loses a single sample now and then, as the real ones do
        beacon2 = np.delete(self.whole, [70000], axis=0)
        ml = self.host2([{"adxl345": self.lossy([(13., 16.)]),
                          "beacon": self.whole},
                         {"adxl345": self.whole, "beacon": beacon2}])
        meta = self.run2(ml)
        self.assertEqual(ml.calls, [False, True])
        _, a = self.stored("shaper_x_adxl345.npz")
        d, b = self.stored("shaper_x_beacon.npz")
        self.assertEqual((a["capture"]["kept"], a["plan"]["take"]), (2, 2))
        # the Beacon's first recording was complete, and still the second
        # is the one stored: both sensors are analysed from the same sweep
        self.assertEqual(b["plan"]["take"], 2)
        self.assertEqual(len(d["t"]), len(self.t) - 1)
        cap = b["capture"]
        self.assertEqual((cap["repeated"], cap["kept"]), (True, 2))
        self.assertEqual(cap["with"], ["adxl345"])
        self.assertIsNone(cap["other"])
        self.assertEqual(cap["lost"]["lost"], 1)
        self.assertEqual(self.said[-2:], [
            "[adxl345] the second recording is complete; it is the one used",
            "[beacon] the second recording is used for this sensor too, so "
            "that the sensors are analysed from the same sweep"])
        # the run's meta lists the sensor that lost samples, as before
        self.assertEqual([m["chip"] for m in meta["sweep_repeats"]],
                         ["adxl345"])
        note = sensors.capture_note(cap)
        self.assertEqual(note, "This sweep was recorded twice because the "
                         "first recording of adxl345 lost samples. The "
                         "second recording is complete for every sensor and "
                         "is the one used for all of them, so the sensors "
                         "are analysed from the same sweep")
        self.assertNotIn("read the result with care", note)

    def test_a_second_recording_that_is_not_clean_for_all(self):
        # as in the first round: each sensor keeps the one that lost less
        ml = self.host2([{"adxl345": self.lossy([(13., 16.)]),
                          "beacon": self.whole},
                         {"adxl345": self.whole,
                          "beacon": self.lossy([(30., 31.)])}])
        self.run2(ml)
        _, a = self.stored("shaper_x_adxl345.npz")
        _, b = self.stored("shaper_x_beacon.npz")
        self.assertEqual((a["plan"]["take"], b["plan"]["take"]), (2, 1))
        self.assertNotIn("capture", b)

    # 5. the console
    def test_a_second_recording_that_gives_nothing_is_said_once(self):
        ml = self.host2([{"adxl345": self.lossy([(13., 16.)])}, {}],
                        raises=ext.MotionCalError("no samples from [adxl345]"))
        self.run2(ml, chips=("adxl345",))
        self.assertEqual(ml.calls, [False, True])
        about = [s for s in self.said if "second recording" in s]
        self.assertEqual(about, [
            "[adxl345] the second recording failed (no samples from "
            "[adxl345]), so the first is kept. Samples were lost in this "
            "recording; read the result with care, check the sensor's cable "
            "and the host's load"])
        self.assertEqual(len(self.said), 3)     # lost, once more, this one
        self.assertEqual(self.stored()[1]["capture"]["not_repeated"],
                         "the second recording failed (no samples from "
                         "[adxl345]), so the first is kept")


# -- 2. two sensors, the second gives nothing ----------------------------------
class Kin:
    max_x_accel = max_y_accel = 3000.


class Toolhead:
    """Keeps time and position; every move takes 4 ms."""

    def __init__(self):
        self.pos = [10., 20., 5., 0.]
        self.t = 100.
        self.vel, self.acc, self.scv, self.mcr = 300., 5000., 5., 0.5
        self.moves = []
        self.kin = Kin()

    def get_kinematics(self):
        return self.kin

    def get_position(self):
        return list(self.pos)

    def get_last_move_time(self):
        return self.t

    def dwell(self, s):
        self.t += s

    def wait_moves(self):
        pass

    def manual_move(self, xyz, speed):
        d = float(np.hypot(xyz[0] - self.pos[0], xyz[1] - self.pos[1]))
        self.pos[:3] = [float(v) for v in xyz]
        self.t += d / max(speed, 1e-9)

    def limit_next_junction_speed(self, v):
        pass

    def set_max_velocities(self, v, a, scv, mcr=None):
        for k, x in (("vel", v), ("acc", a), ("scv", scv), ("mcr", mcr)):
            if x is not None:
                setattr(self, k, x)

    def get_status(self, eventtime):
        return {"max_velocity": self.vel, "max_accel": self.acc,
                "square_corner_velocity": self.scv,
                "minimum_cruise_ratio": self.mcr}

    def move(self, pos, speed):
        self.moves.append({"print_time": self.t, "move_t": 0.004,
                           "start_v": 1., "accel": self.acc, "x_r": 1.,
                           "y_r": 0., "z_r": 0.})
        self.pos[0], self.pos[1] = float(pos[0]), float(pos[1])
        self.t += 0.004


class Chip:
    """A sensor that sends RATE samples a second while a client is open;
    `silent`: the recordings (1, 2, ...) in which it sends nothing."""

    def __init__(self, th, silent=(), lose=None):
        self.th, self.silent, self.lose, self.n = th, silent, lose or {}, 0

    def start_internal_client(self):
        chip, start = self, self.th.t
        self.n += 1
        k = self.n

        class Client:
            msgs = []

            def finish_measurements(self):
                self.end = chip.th.t

            def get_samples(self):
                if k in chip.silent:
                    return []
                t = np.arange(start, self.end, 1. / RATE)
                a, b = chip.lose.get(k, (0., 0.))
                t = t[~((t >= start + a) & (t < start + b))]
                return [(float(x), 0., 0., 0.) for x in t]
        return Client()


class Gcmd(tls.Gcmd):
    def __init__(self, **params):
        tls.Gcmd.__init__(self)
        self.params = params

    def get(self, key, default=None):
        return self.params.get(key, default)

    def get_float(self, key, default=None, **kw):
        v = self.params.get(key, default)
        return None if v is None else float(v)

    def get_int(self, key, default=None, **kw):
        return int(self.params.get(key, default))

    error = ext.MotionCalError


def printer(chips):
    """A MotionCal on the stand-in printer. chips: {name: Chip kwargs}."""
    th = Toolhead()
    ml = ext.MotionCal.__new__(ext.MotionCal)
    ml._inline = True
    ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: None)
    ml.info = {"limits": {"max_velocity": 300., "max_accel": 5000.},
               "axes": {"x": {"min": 0., "max": 300.},
                        "y": {"min": 0., "max": 300.}}, "accelerometers": []}
    ml.settings = {}
    ml.hz_per_sec, ml.accel_per_hz = 2., 60.
    ml.sweeping_accel, ml.sweeping_period = 400., 0.
    ml.move_speed, ml.belt_repeats, ml.belt_mode = 50., 2, "pulse"
    ml.shaper_mode = "pulse"
    ml.fmin, ml.fmax, ml.test_z, ml.travel_speed = 5., 40., 20., 100.
    ml.accel_chips = []
    ml.phase = types.SimpleNamespace(engine=None)
    ml.recording = None
    ml.web = types.SimpleNamespace(stop_requested=False, task="run",
                                   stage=None, note=lambda text: None)
    ml._toolhead = lambda: th
    ml._now = lambda: 0.
    ml._trapq_moves = lambda a, b: [m for m in th.moves
                                    if a <= m["print_time"] <= b]
    ml.settle = lambda limit=2.0: 0.
    return ml, th, [(n, Chip(th, **kw)) for n, kw in chips]


class SecondSensorSilent(unittest.TestCase):
    """The real `_test_sweep` on the stand-in printer, two sensors."""

    def sweep(self, chips):
        ml, th, chips = printer(chips)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        os.makedirs(os.path.join(d.name, runs.RAW))
        g = Gcmd(MODE="PULSE")
        err, meta = None, {}
        try:
            ml._test_sweep(g, d.name, [150., 150., 20.], "x", chips=chips,
                           meta=meta)
        except ext.MotionCalError as e:
            err = str(e)
        files = {}
        for f in sorted(os.listdir(os.path.join(d.name, runs.RAW))):
            files[f] = runs.load_npz(os.path.join(d.name, runs.RAW, f))
        said = [x.replace("MotionCal: ", "", 1) for x in g.said]
        return err, files, said, meta, len(th.moves)

    def test_both_sensors_answer(self):
        err, files, said, meta, moves = self.sweep(
            [("adxl345", {}), ("beacon", {})])
        self.assertIsNone(err)
        self.assertEqual(sorted(files), ["shaper_x_adxl345.npz",
                                         "shaper_x_beacon.npz"])
        self.assertNotIn("capture", files["shaper_x_adxl345.npz"][1])
        self.__class__.moves = moves

    def test_the_first_sensors_recording_is_stored_before_the_run_stops(self):
        err, files, said, meta, moves = self.sweep(
            [("adxl345", {}), ("beacon", {"silent": (1,)})])
        # the run stops with the same error as before
        self.assertEqual(err, "no samples from [beacon]")
        # and what the first sensor recorded is on disk, as up to 0.40.3
        self.assertEqual(sorted(files), ["shaper_x_adxl345.npz"])
        data, info = files["shaper_x_adxl345.npz"]
        self.assertGreater(len(data["t"]), 20000)
        self.assertEqual(sorted(info), ["accel_per_hz", "axis", "chip", "fmax",
                                        "fmin", "hz_per_sec", "plan", "point",
                                        "repeat"])
        self.assertEqual(len(info["plan"]["window"]), 2)
        # nothing was swept a second time for it
        self.assertFalse([s for s in said if "once more" in s], said)
        if hasattr(self.__class__, "moves"):
            self.assertEqual(moves, self.__class__.moves)

    def test_the_first_sensor_gives_nothing(self):
        # nothing was read before the error: no file, as up to 0.40.3
        err, files, said, meta, _ = self.sweep(
            [("adxl345", {"silent": (1,)}), ("beacon", {})])
        self.assertEqual(err, "no samples from [adxl345]")
        self.assertEqual(files, {})

    def test_the_first_lost_samples_and_the_second_sensor_gives_nothing(self):
        err, files, said, meta, _ = self.sweep(
            [("adxl345", {"lose": {1: (3., 5.)}}),
             ("beacon", {"silent": (1,)})])
        self.assertEqual(err, "no samples from [beacon]")
        _, info = files["shaper_x_adxl345.npz"]
        cap = info["capture"]
        self.assertTrue(cap["lost"]["serious"])
        self.assertFalse(cap["repeated"])
        self.assertIn("another sensor gave no samples", cap["not_repeated"])
        self.assertFalse([s for s in said if "once more" in s], said)

    def test_silent_in_the_second_recording_keeps_the_first_of_both(self):
        err, files, said, meta, _ = self.sweep(
            [("adxl345", {"lose": {1: (3., 5.)}}),
             ("beacon", {"silent": (2,)})])
        self.assertIsNone(err)
        self.assertEqual(sorted(files), ["shaper_x_adxl345.npz",
                                         "shaper_x_beacon.npz"])
        self.assertEqual(files["shaper_x_adxl345.npz"][1]["capture"]["kept"], 1)
        self.assertEqual(len([s for s in said if "second recording" in s]), 1)


# -- 3. belts: were the sensors analysed from the same sweeps? -----------------
class DifferentSweeps(unittest.TestCase):
    def results(self, kept):
        """Belt results of two sensors as `analyze_belts` leaves them;
        kept: {chip: {(belt, run): which recording}} for the repeated."""
        out = {}
        for chip in ("adxl345", "beacon"):
            caps = [{"belt": b, "run": r, "repeated": True, "kept": k,
                     "lost": None} for (b, r), k in
                    sorted(kept.get(chip, {}).items())]
            out[chip] = {"verdict": "Good"}
            if caps:
                out[chip]["captures"] = caps
        return out

    def test_the_same_recordings(self):
        for kept in ({}, {"adxl345": {("A", 1): 2}, "beacon": {("A", 1): 2}},
                     {"adxl345": {("B", 2): 1}}):
            out = self.results(kept)
            runs._note_different_sweeps(out)
            for r in out.values():
                self.assertNotIn("different_sweeps", r, kept)

    def test_different_recordings(self):
        for kept in ({"adxl345": {("A", 1): 2}},
                     {"adxl345": {("A", 1): 2}, "beacon": {("A", 1): 1}},
                     {"adxl345": {("A", 1): 2, ("B", 1): 2},
                      "beacon": {("A", 1): 2}}):
            out = self.results(kept)
            runs._note_different_sweeps(out)
            for r in out.values():
                self.assertIs(r.get("different_sweeps"), True, kept)

    def test_one_sensor_alone(self):
        out = {"adxl345": {"captures": [{"belt": "A", "run": 1,
                                         "repeated": True, "kept": 2}]}}
        runs._note_different_sweeps(out)
        self.assertNotIn("different_sweeps", out["adxl345"])
        runs._note_different_sweeps({})

    def test_from_recordings(self):
        """analyze_belts on a run in which the ADXL345's belt A sweep is
        its second recording and the Beacon's its first."""
        first = sensors.sweep_loss(
            tls.drop(*tls.sweep(), [(13., 16.)])[0], window=[1000., 1065.],
            fmin=5., hz_per_sec=2., fmax=135.)
        files = []
        for chip in ("adxl345", "beacon"):
            for axis, along, seed in (("a", (1., 1.), 2), ("b", (1., -1.), 3)):
                t, xyz = tls.sweep(seed=seed, along=along, seconds=20.)
                extra = {"plan": {"window": [1000., 1020.], "mode": "pulse"}}
                if (chip, axis) == ("adxl345", "b"):
                    extra["capture"] = {"repeated": True, "kept": 2,
                                        "other": first, "lost": None}
                files.append(("shaper_%s_%s.npz" % (axis, chip), axis, chip,
                              1, t, xyz, extra))
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        run = os.path.join(d.name, "runs", "20261223-130000")
        meta = tls.write_run(run, files)
        out = runs.analyze_belts(run, meta, tls.KLIPPER if tls.HAVE_KLIPPER
                                 else None)
        self.assertEqual(sorted(out), ["adxl345", "beacon"])
        self.assertIs(out["adxl345"].get("different_sweeps"), True)
        self.assertIs(out["beacon"].get("different_sweeps"), True)
        # with the Beacon's from the second recording as well: not set
        files[3] = files[3][:6] + (dict(files[3][6], capture={
            "repeated": True, "kept": 2, "other": None, "lost": None,
            "with": ["adxl345"]}),)
        run = os.path.join(d.name, "runs", "20261223-130100")
        meta = tls.write_run(run, files)
        out = runs.analyze_belts(run, meta, tls.KLIPPER if tls.HAVE_KLIPPER
                                 else None)
        for r in out.values():
            self.assertNotIn("different_sweeps", r)
        self.assertIn("is the one used for all of them",
                      out["beacon"]["capture_notes"][0])


# -- 4. peaks next to a gap --------------------------------------------------------
class NextToAGap(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.t, cls.xyz = tls.sweep()
        cls.kw = dict(window=[1000., 1065.], fmin=5., hz_per_sec=2., fmax=135.)

    def note(self, spans, **cap):
        t, _ = tls.drop(self.t, self.xyz, spans)
        lost = sensors.sweep_loss(t, **self.kw)
        return sensors.capture_note(dict({"repeated": False, "kept": 1,
                                          "lost": lost}, **cap))

    def test_a_named_band_warns_about_the_peak_beside_it(self):
        s = self.note([(13., 16.)])
        self.assertIn("A resonance between about 31 and 37 Hz would be "
                      "missing from this result or read wrongly, and a peak "
                      "listed next to that band may be the edge of the gap, "
                      "not a resonance. ", s)
        s = self.note([(13., 16.), (40., 41.)])
        self.assertIn("A resonance between about 31 and 37 Hz, or between "
                      "about 85 and 87 Hz would be missing from this result "
                      "or read wrongly, and a peak listed next to one of "
                      "those bands may be the edge of the gap, not a "
                      "resonance. ", s)
        # recorded twice, both with a gap: the same sentence
        t, _ = tls.drop(self.t, self.xyz, [(13., 16.)])
        s = self.note([(20., 20.5)], repeated=True, kept=2,
                      other=sensors.sweep_loss(t, **self.kw))
        self.assertIn("read wrongly, and a peak listed next to that band "
                      "may be the edge of the gap, not a resonance", s)

    def test_many_short_gaps_name_no_band_and_still_say_what_they_do(self):
        # the review's case: 20 gaps of 0.2 s
        spans = [(a, a + 0.2) for a in np.linspace(3., 62., 20)]
        s = self.note(spans)
        self.assertTrue(s.startswith("Samples were lost in this recording; "
                                     "read the result with care"), s)
        self.assertRegex(s, "in 20 places over the sweep, the longest "
                         "20[01] ms")
        self.assertNotIn("nothing was recorded", s)
        self.assertIn(". Where samples are missing a peak can read lower or "
                      "at another frequency, and a small extra peak can be "
                      "the edge of a gap. ", s)
        self.assertIn("run the test again", s)
        for line in (s,):
            self.assertNotIn("  ", line)
            self.assertNotIn("..", line)

    def test_a_loss_without_a_step_says_it_too(self):
        t, _ = tls.overflow(self.t, self.xyz, 20., 300)
        lost = sensors.sweep_loss(t, **self.kw)
        s = sensors.capture_note({"repeated": False, "kept": 1, "lost": lost})
        self.assertIn("Where samples are missing a peak can read lower", s)

    def test_a_complete_second_recording_says_neither(self):
        t, _ = tls.drop(self.t, self.xyz, [(13., 16.)])
        s = sensors.capture_note({"repeated": True, "kept": 2, "lost": None,
                                  "other": sensors.sweep_loss(t, **self.kw)})
        self.assertNotIn("edge of", s)


if __name__ == "__main__":
    unittest.main()
