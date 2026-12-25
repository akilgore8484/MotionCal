"""0.44.0, helper A: Kalico per-axis scaling (finding 23), the accelerometer
list (29), gear ratio (30), the live stream leak (46, Klipper side), the
sensor check's counters (K5), sweeps longer than a recording, the vibrations
move record read per speed (finding 4)."""
import importlib.util
import math
import os
import types
import unittest

from motioncal import discovery, kinematics, stream

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location(
    "motioncal_extra_misc", os.path.join(HERE, "..", "klippy_extras", "motioncal.py"))
ext = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ext)


class KalicoLimits(unittest.TestCase):
    def test_limited_corexy_scaling_is_switched_off_and_put_back(self):
        kin = types.SimpleNamespace(max_x_accel=20000., max_y_accel=10000.,
                                    scale_per_axis=True)
        lifted, restore = kinematics.lift_axis_limits(kin, 8100.)
        self.assertFalse(kin.scale_per_axis)
        self.assertEqual(kin.max_y_accel, 8100. * kinematics.AXIS_LIMIT_MARGIN)
        self.assertIn("scale_per_axis", lifted)
        restore()
        self.assertEqual((kin.max_x_accel, kin.max_y_accel, kin.scale_per_axis),
                         (20000., 10000., True))

    def test_limited_cartesian_hypot_follows_the_limits(self):
        kin = types.SimpleNamespace(max_accels=[3000., 3000., 100.],
                                    xy_hypot_accel=math.hypot(3000., 3000.),
                                    scale_per_axis=False)
        lifted, restore = kinematics.lift_axis_limits(kin, 8000.)
        need = 8000. * kinematics.AXIS_LIMIT_MARGIN
        self.assertAlmostEqual(kin.xy_hypot_accel, math.hypot(need, need))
        self.assertNotIn("scale_per_axis", lifted)
        restore()
        self.assertEqual(kin.max_accels, [3000., 3000., 100.])
        self.assertAlmostEqual(kin.xy_hypot_accel, math.hypot(3000., 3000.))

    def test_stock_kinematics_untouched(self):
        kin = types.SimpleNamespace()
        lifted, restore = kinematics.lift_axis_limits(kin, 8000.)
        self.assertEqual(lifted, {})


class Recorder:
    def start_internal_client(self):
        return types.SimpleNamespace(msgs=[], is_finished=False)


class Accelerometers(unittest.TestCase):
    def info(self, names):
        return {"accelerometers": [{"name": n, "type": n.split()[0],
                                    "axes_map": "x,y,z"} for n in names],
                "missing": []}

    def test_capital_letters_and_a_bare_probe_section(self):
        info = self.info(["adxl345 hotend", "cartographer", "lis2dw"])
        objs = [("adxl345 Hotend", Recorder()), ("cartographer", object()),
                ("lis2dw", Recorder()), ("probe_eddy_current carto", Recorder()),
                ("toolhead", object())]
        names = discovery.loaded_accelerometers(
            info, objs, {"adxl345 hotend": {"axes_map": "-y,x,z"}})
        self.assertEqual(names, ["adxl345 Hotend", "lis2dw"])
        self.assertEqual(info["accelerometers"][0]["axes_map"], "x,y,z")
        self.assertEqual(info["missing"], [])

    def test_a_loaded_sensor_the_list_did_not_know_is_added(self):
        info = self.info([])
        info["missing"] = ["accelerometer (no measurements possible)"]
        discovery.loaded_accelerometers(info, [("newchip", Recorder())],
                                        {"newchip": {"axes_map": "z,y,x"}})
        self.assertEqual(info["accelerometers"], [{"name": "newchip", "type": "newchip",
                                                   "axes_map": "z,y,x"}])
        self.assertEqual(info["missing"], [])

    def test_nothing_loaded(self):
        info = self.info(["beacon"])
        discovery.loaded_accelerometers(info, [("beacon", object())], {})
        self.assertEqual(info["accelerometers"], [])
        self.assertEqual(info["missing"], ["accelerometer (no measurements possible)"])


class GearRatio(unittest.TestCase):
    def test_trailing_comma_and_nonsense(self):
        self.assertAlmostEqual(discovery._gear_ratio("80:16,"), 5.0)
        self.assertAlmostEqual(discovery._gear_ratio("80:16, 3:1"), 15.0)
        self.assertEqual(discovery._gear_ratio("80"), 1.0)
        self.assertEqual(discovery._gear_ratio("1:0"), 1.0)


class Err(Exception):
    pass


class Chip:
    def __init__(self):
        self.clients = []

    def start_internal_client(self):
        c = types.SimpleNamespace(msgs=[], is_finished=False)
        self.clients.append(c)
        return c


class StreamLeak(unittest.TestCase):
    def test_refused_request_leaves_no_client_recording(self):
        chip = Chip()
        printer = types.SimpleNamespace(
            get_reactor=lambda: types.SimpleNamespace(monotonic=lambda: 0.),
            lookup_object=lambda n, d=None: {"adxl345": chip,
                                             "webhooks": wh}.get(n, d),
            register_event_handler=lambda *a: None)
        wh = types.SimpleNamespace(register_endpoint=lambda *a: None)
        s = stream.Streamer(printer)
        req = types.SimpleNamespace(error=Err, get_str=lambda k: "adxl345,adxl345 bed")
        with self.assertRaises(Err):
            s._ep_stream(req)
        self.assertEqual(chip.clients, [])          # nothing was even started
        self.assertEqual(s.subs, [])


class SensorCheck(unittest.TestCase):
    def test_counter_from_before_the_check_is_not_data_lost(self):
        from motioncal import sensors
        rate, t = 3200, 100.
        client = types.SimpleNamespace(msgs=[], request_start_time=100.)
        for k in range(15):
            data = [(t + i / rate, 0., 0., 9806.65) for i in range(rate // 10)]
            t += (rate // 10) / rate
            client.msgs.append({"data": data, "errors": 0, "overflows": 3})
        client.request_end_time = t
        client.finish_measurements = lambda: None
        ml = ext.MotionCal.__new__(ext.MotionCal)
        ml._guard = lambda gcmd, moves=True: True
        ml.web = types.SimpleNamespace(task=None)
        ml.info = {"accelerometers": [{"name": "adxl345"}], "steppers": {}}
        th = types.SimpleNamespace(wait_moves=lambda: None, dwell=lambda s: None)
        ml.printer = types.SimpleNamespace(lookup_object=lambda n, d=None: (
            th if n == "toolhead" else Recorder() if n == "adxl345" else d))
        ml.offload = lambda f, *a: f(*a)
        ml.data_dir = "/nonexistent/for/this/test"
        ml.sweep_defaults = lambda: {"fmax": 135.}
        said = []
        ml._msg = lambda gcmd, text: said.append(text)
        orig = sensors.start_client
        sensors.start_client = lambda obj: client
        try:
            with self.assertLogs(level="ERROR"):         # the result is not stored
                ml.cmd_MOTIONCAL_SENSOR_CHECK(types.SimpleNamespace(
                    get=lambda k, d=None: d))
        finally:
            sensors.start_client = orig
        self.assertNotIn("DATA LOST", said[0])
        self.assertEqual(ml._sensor_result["chips"][0].get("lost"), None)


class LongSweep(unittest.TestCase):
    def test_refused_above_900_s(self):
        why = ext._sweep_too_long(5., 135., 0.1)
        self.assertIn("would take 1300 s", why)
        self.assertIn("at least 0.15", why)
        self.assertIsNone(ext._sweep_too_long(5., 135., 0.15))
        self.assertIsNone(ext._sweep_too_long(5., 135., 1.))


class VibrationRecord(unittest.TestCase):
    def test_strokes_found_while_the_record_still_holds_them(self):
        """_find_cruise is asked after each speed: a stroke whose moves are in
        the record gets its window; one not yet made stays open."""
        ml = ext.MotionCal.__new__(ext.MotionCal)
        moves = [{"print_time": 10.2, "move_t": 1.0, "start_v": 50., "accel": 0.},
                 {"print_time": 10.0, "move_t": 0.2, "start_v": 0., "accel": 500.}]
        ml._trapq_moves = lambda a, b: [m for m in moves if m["print_time"] >= a
                                        and m["print_time"] <= b]
        segs = [{"speed": 50., "t0": 10.0, "t1": 11.5},
                {"speed": 60., "t0": 12.0, "t1": 13.5}]
        left = ml._find_cruise(segs)
        self.assertEqual(left, [segs[1]])
        self.assertAlmostEqual(segs[0]["cruise"][0], 10.25)
        self.assertEqual(ml._find_cruise([]), [])


if __name__ == "__main__":
    unittest.main()
