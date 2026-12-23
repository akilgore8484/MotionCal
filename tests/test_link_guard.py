"""Link guard: coarsen when the MCU link falls behind, recover when clear and idle,
and run resonance tests at stock compression."""
import unittest
from motioncal.phase import engine as E


class Conn:
    """Where Klipper and Kalico keep the connection details (MCUConnectHelper)."""
    def __init__(self, port="/dev/ttyAMA0", baud=250000, can=None):
        self._serialport, self._baud, self._canbus_iface = port, baud, can
    def get_serialport(self): return self._serialport, self._baud


class Mcu:
    # as the real MCU object: no _serialport/_baud of its own
    def __init__(self, conn=None):
        self.ready, self.sent = 0, 0
        self._conn_helper = conn or Conn()       # UART 250000: 25 kB/s, 0.25 s = 6250 bytes
    def get_name(self): return "mcu"
    def get_status(self, t):
        self.sent += 9000
        return {"last_stats": {"ready_bytes": self.ready, "bytes_write": self.sent}}


class Stepper:
    def __init__(self, mcu): self.mcu = mcu
    def get_mcu(self): return self.mcu


class Motor:
    def __init__(self, name, mcu):
        self.name, self.stepper = name, Stepper(mcu)
        self.attached, self.coarsened, self.errors = True, False, []
    def set_max_error(self, s): self.errors.append(s)


class Gcode:
    def __init__(self): self.msgs = []
    def respond_info(self, m): self.msgs.append(m)


class Stats:
    state = "standby"
    def get_status(self, t): return {"state": self.state}


class Printer:
    def __init__(self): self.g, self.ps = Gcode(), Stats()
    def lookup_object(self, n, d=None): return {"gcode": self.g, "print_stats": self.ps}.get(n, d)


def make():
    eng = E.PhaseEngine.__new__(E.PhaseEngine)
    eng.printer, mcu = Printer(), Mcu()
    eng.motors = {"stepper_x": Motor("stepper_x", mcu)}
    eng.link_over, eng.link_clear, eng.link_recoveries = {}, {}, {}
    eng.link_info, eng.link_sent, eng.link_logged = {}, {}, {}
    eng.compression_error = 3e-6
    return eng, mcu, eng.motors["stepper_x"]


class Guard(unittest.TestCase):
    def test_coarsen_then_recover_when_idle(self):
        eng, mcu, m = make()
        mcu.ready = 1500                         # the owner's printer on a normal print
        for i in range(20): eng._guard(i)
        self.assertFalse(m.coarsened)            # 0.06 s of backlog is not "behind"
        mcu.ready = 8000                         # 0.32 s waiting
        eng._guard(20); eng._guard(21)
        self.assertFalse(m.coarsened)            # two checks are not enough
        eng._guard(22)
        self.assertTrue(m.coarsened)
        self.assertEqual(m.errors[-1], E.STOCK_MAX_ERROR)
        self.assertIn("8000 bytes waiting = 0.32 s of a UART 250000 baud link",
                      eng.printer.g.msgs[-1])
        self.assertEqual(eng.link_status()["mcu"]["trips"], 1)
        mcu.ready = 0
        eng.printer.ps.state = "printing"
        for i in range(60): eng._guard(i)
        self.assertTrue(m.coarsened)                 # never while printing
        eng.printer.ps.state = "standby"
        for i in range(E.LINK_RECOVER_CHECKS): eng._guard(i)
        self.assertFalse(m.coarsened)
        self.assertEqual(m.errors[-1], 3e-6)
        self.assertIn("back to fine", eng.printer.g.msgs[-1])

    def test_gives_up_after_repeats(self):
        eng, mcu, m = make()
        for k in range(E.LINK_MAX_RECOVERIES + 1):
            mcu.ready = 8000
            for i in range(3): eng._guard(i)
            mcu.ready = 0
            for i in range(E.LINK_RECOVER_CHECKS + 5): eng._guard(i)
        self.assertTrue(m.coarsened)                 # stays at stock now

    def test_pause_for_resonance_test(self):
        eng, mcu, m = make()
        paused = eng.pause_fine()
        self.assertEqual(m.errors[-1], E.STOCK_MAX_ERROR)
        mcu.ready = 20000
        for i in range(5): eng._guard(i)
        self.assertFalse(m.coarsened)                # the guard leaves it alone
        mcu.ready = 0
        eng.resume_fine(paused)
        self.assertEqual(m.errors[-1], 3e-6)
        self.assertFalse(m.fine_paused)


if __name__ == "__main__":
    unittest.main()


class LinkKinds(unittest.TestCase):
    def test_rates(self):
        eng, mcu, m = make()
        self.assertEqual(eng._link_rate(mcu), (25000., "UART 250000 baud"))
        self.assertEqual(eng._link_rate(Mcu(Conn(baud=500000))), (50000., "UART 500000 baud"))
        # Klipper gives a USB port a baud of 250000 too: the port name decides
        usb = Mcu(Conn("/dev/serial/by-id/usb-Klipper_stm32f446xx_0123456789AB-if00", 250000))
        self.assertEqual(eng._link_rate(usb), (E.LINK_RATE_USB, "USB"))
        self.assertEqual(eng._link_rate(Mcu(Conn("/dev/ttyACM0", 250000)))[1], "USB")
        can = Mcu(Conn("11aa22bb33cc", 0, "can0"))
        self.assertEqual(eng._link_rate(can), (E.LINK_RATE_CAN, "CAN"))
        host = Mcu(Conn("/tmp/klipper_host_mcu", 0))
        self.assertEqual(eng._link_rate(host)[1], "local")
        # nothing to read: say so, do not pretend
        bare = Mcu(); bare._conn_helper = None
        self.assertEqual(eng._link_rate(bare), (E.LINK_RATE_OTHER, "unknown"))

    def test_details_are_read_from_the_connection_helper(self):
        # the fault up to 0.6.15: the MCU object itself has none of these
        eng, mcu, m = make()
        for name in ("_serialport", "_baud", "_canbus_iface"):
            self.assertFalse(hasattr(mcu, name), name)
        self.assertEqual(eng._link_rate(mcu)[1], "UART 250000 baud")

    def test_usb_needs_far_more_backlog(self):
        eng, mcu, m = make()
        mcu._conn_helper = Conn("/dev/serial/by-id/usb-Klipper_stm32f446xx-if00", 250000)
        mcu.ready = 50000
        for i in range(10): eng._guard(i)
        self.assertFalse(m.coarsened)
        self.assertGreater(eng.link_status()["mcu"]["peak_bytes"], 0)


class Paused(unittest.TestCase):
    def test_guard_ignores_motors_on_stock_timing(self):
        eng, mcu, m = make()
        paused = eng.pause_fine()
        mcu.ready = 20000                        # far behind, but nothing is on fine timing
        for i in range(10): eng._guard(i)
        self.assertFalse(m.coarsened)
        info = eng.link_info.get("mcu", {})      # peaks and trips describe fine timing only
        self.assertEqual(info.get("peak_bytes", 0), 0)
        self.assertEqual(info.get("trips", 0), 0)
        mcu.ready = 0
        eng.resume_fine(paused)
        self.assertEqual(m.errors[-1], 3e-6)

    def test_nested_pause(self):
        eng, mcu, m = make()
        outer = eng.pause_fine()
        inner = eng.pause_fine()                 # e.g. a G28 macro calling the real G28
        self.assertEqual(inner, [])
        eng.resume_fine(inner)
        self.assertTrue(m.fine_paused)           # still paused until the outer one ends
        eng.resume_fine(outer)
        self.assertFalse(m.fine_paused)


class FakeGcode:
    def __init__(self):
        self.handlers, self.gcode_help, self.calls = {}, {"G28": "home"}, []
        self.handlers["G28"] = lambda g: self.calls.append(("G28", g))
        self.handlers["Z_TILT_ADJUST"] = self._fail
    def _fail(self, g): raise RuntimeError("probe triggered prior to movement")
    def register_command(self, name, func, when_not_ready=False, desc=None):
        if func is None:
            return self.handlers.pop(name, None)
        self.handlers[name] = func
        self.gcode_help[name] = desc


class Toolhead:
    def __init__(self): self.waits = 0
    def wait_moves(self): self.waits += 1


class Wrappers(unittest.TestCase):
    def make(self):
        from motioncal.phase import control as C
        eng, mcu, m = make()
        pc = C.PhaseControl.__new__(C.PhaseControl)
        pc.gcode, pc.engine, pc.wrapped = FakeGcode(), eng, []
        pc.stock_commands = list(C.STOCK_TIMING_COMMANDS)
        th = Toolhead()
        pc.printer = type("P", (), {"lookup_object": lambda self, n, d=None: th})()
        return pc, eng, m, th

    def test_wraps_only_what_exists(self):
        pc, eng, m, th = self.make()
        pc._wrap_commands()
        self.assertEqual(pc.wrapped, ["G28", "Z_TILT_ADJUST"])     # no QGL, no bed mesh here
        self.assertEqual(pc.gcode.gcode_help["G28"], "home")

    def test_stock_during_and_fine_after(self):
        pc, eng, m, th = self.make()
        pc._wrap_commands()
        seen = []
        inner = pc.gcode.calls
        real = pc.gcode.handlers["G28"]
        pc.gcode.handlers["G28"] = lambda g: (seen.append(m.fine_paused), real(g))
        real("gcmd")
        self.assertEqual(inner, [("G28", "gcmd")])
        self.assertEqual(m.errors, [E.STOCK_MAX_ERROR, 3e-6])      # stock during, fine after
        self.assertFalse(m.fine_paused)
        self.assertEqual(th.waits, 2)

    def test_fine_again_after_a_failed_command(self):
        pc, eng, m, th = self.make()
        pc._wrap_commands()
        with self.assertRaises(RuntimeError):
            pc.gcode.handlers["Z_TILT_ADJUST"]("gcmd")
        self.assertEqual(m.errors[-1], 3e-6)
        self.assertFalse(m.fine_paused)

    def test_leaves_a_coarsened_motor_alone(self):
        pc, eng, m, th = self.make()
        pc._wrap_commands()
        m.coarsened = True
        pc.gcode.handlers["G28"]("gcmd")
        self.assertEqual(m.errors, [])           # already on stock timing: nothing to change
        self.assertEqual(th.waits, 0)

    def test_no_engine(self):
        pc, eng, m, th = self.make()
        pc._wrap_commands()
        pc.engine = None
        pc.gcode.handlers["G28"]("gcmd")         # must still home
        self.assertEqual(pc.gcode.calls, [("G28", "gcmd")])
