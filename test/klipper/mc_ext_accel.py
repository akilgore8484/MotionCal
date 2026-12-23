# Test-only accelerometer for the extruder tests in Klipper batch mode (not
# shipped). Batch mode has no real chip. This object reads back where the
# extruder motor really was (Klipper's step history), and makes the toolhead
# "shake" at the motor's electrical frequency and its harmonics, through a
# resonance at RES_HZ, with a size that depends on the driver settings
# Klipper holds. The model is known, so the two tests can be checked end to
# end: moves queued in Klipper -> step positions -> recording -> analysis.
import math

import numpy as np

RES_HZ = 120.0          # toolhead resonance the motor excites
ZETA = 0.06
BASE = {1: 60.0, 2: 30.0, 4: 15.0}  # mm/s2 per harmonic, far below resonance
# The sensor's own noise is an ADXL345's at 3200 samples per second: its
# datasheet gives 0.75 LSB rms (X, Y) and 1.1 LSB rms (Z) at 100 Hz output
# rate, 3.9 mg per LSB, and noise that grows with the square root of the
# rate: about 160 / 160 / 240 mm/s2 rms. Readings come in whole LSBs.
NOISE = (160.0, 160.0, 240.0)       # mm/s2 rms per axis
LSB = 38.25                         # mm/s2


def driver_factor(f):
    """How loud the motor is with these driver fields (the made-up truth)."""
    k = 1.0
    stealth = ("en_spreadcycle" in f and not f["en_spreadcycle"]
               and f.get("tpwmthrs", 0) == 0)
    if stealth:
        k *= 0.45
    k *= (f.get("irun", 31) + 1) / 32.0 * (0.6 if f.get("vsense") else 1.0) + 0.3
    k *= 1.0 + 0.10 * abs(f.get("hstrt", 2) - 2) + 0.07 * abs(f.get("hend", 3) - 3)
    if not f.get("intpol", 1):
        k *= 1.35
    return k


class _Client:
    def __init__(self, chip):
        self.chip = chip
        th = chip.printer.lookup_object("toolhead")
        self.start = th.get_last_move_time()
        self.end = None
        self.samples = []
        self.msgs = []
        self.is_finished = False

    def finish_measurements(self):
        th = self.chip.printer.lookup_object("toolhead")
        self.end = th.get_last_move_time()
        th.wait_moves()
        th.flush_step_generation()
        self.samples = self.chip.synthesize(self.start, self.end)
        self.is_finished = True

    def has_valid_samples(self):
        return len(self.samples) > 0

    def get_samples(self):
        return self.samples


class ExtAccel:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.rate = config.getfloat("rate", 3200.)
        self.quiet = config.getboolean("quiet_motor", False)
        # scale of the motor's lines: below about 0.3 they drown in the noise
        self.scale = config.getfloat("motor_scale", 1., minval=0.)
        self.log = []

    def start_internal_client(self):
        return _Client(self)

    def _fields(self):
        for p in ("tmc2209", "tmc2208", "tmc5160", "tmc2240", "tmc2130"):
            obj = self.printer.lookup_object(p + " extruder", None)
            if obj is not None:
                fl = obj.fields
                return {n: int(fl.get_field(n)) for n in (
                    "toff", "hstrt", "hend", "tbl", "intpol", "en_spreadcycle",
                    "en_pwm_mode", "tpwmthrs", "irun", "vsense", "mres")
                    if fl.lookup_register(n, None) is not None}
        return {}

    def synthesize(self, start, end):
        t = np.arange(start, end, 1.0 / self.rate)
        rng = np.random.default_rng(int(start * 1000) % 2 ** 31)
        data = np.column_stack([t, np.zeros_like(t), np.zeros_like(t),
                                np.full_like(t, 9806.65)])
        data[:, 1:] += rng.normal(0, 1., (len(t), 3)) * np.array(NOISE)
        if self.quiet or len(t) < 10:
            data[:, 1:] = np.round(data[:, 1:] / LSB) * LSB
            return [tuple(r) for r in data]
        st = self.printer.lookup_object("force_move").lookup_stepper("extruder")
        f = self._fields()
        phases = 4.0 * (256 >> f.get("mres", 4))
        g = np.arange(start, end, 0.0005)
        pos = np.array([st.get_past_mcu_position(x) for x in g], dtype=float)
        # the motor turns smoothly; only the lookup is in whole steps
        k = 41
        sm = np.convolve(np.pad(pos, k // 2, mode="edge"), np.ones(k) / k, "valid")
        p = np.interp(t, g, sm)
        v = np.gradient(p, t)                       # steps/s
        theta = 2 * math.pi * p / phases
        fe = np.abs(v) / phases
        moving = fe > 0.5
        fac = driver_factor(f)
        self.log.append((round(start, 3), fac))
        a = np.zeros(len(t))
        for h, amp in BASE.items():
            fr = h * fe / RES_HZ
            r = 1.0 / np.sqrt((1 - fr ** 2) ** 2 + (2 * ZETA * fr) ** 2)
            a += self.scale * amp * fac * r * np.cos(h * theta + 0.3 * h) * moving
        data[:, 1] += a
        data[:, 2] += 0.5 * a
        data[:, 1:] = np.round(data[:, 1:] / LSB) * LSB
        return [tuple(r) for r in data]


def load_config(config):
    return ExtAccel(config)
