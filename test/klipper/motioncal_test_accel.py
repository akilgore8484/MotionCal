# Test-only accelerometer for Klipper batch mode (not shipped).
#
# Batch mode has no real chip, so this object rebuilds the toolhead's
# commanded acceleration from Klipper's motion history (trapq), passes it
# through MotionCal's synthetic printer model, and - for short recordings -
# adds motor ripple computed from each stepper's real step position. The
# ripple is known (RIPPLE below), so the motor survey's lock-in can be checked
# end to end: moves queued in Klipper -> step positions -> analysis.

import math
import os
import sys

_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

import numpy as np  # noqa: E402

# Motor position error (mm) per harmonic at low speed, and a first-order
# roll-off of the toolhead response so vibration falls with speed.
RIPPLE = {1: 2.0e-3, 2: 1.0e-3, 4: 0.5e-3, 8: 0.2e-3}
ROLLOFF_HZ = 300.0
MOTORS = {"stepper_x": (0.5, 0.5), "stepper_y": (0.5, -0.5)}   # CoreXY


def expected_um(h, speed, period_mm=0.8):
    f = h * speed / period_mm
    return RIPPLE[h] * 1000.0 / (1.0 + (f / ROLLOFF_HZ) ** 2)


class _Client:
    def __init__(self, chip):
        self.chip = chip
        th = chip.printer.lookup_object("toolhead")
        self.start = th.get_last_move_time()
        self.end = None
        self.samples = []
        # batches for MotionCal's live stream (the real chips' clients keep
        # their batches in .msgs the same way)
        self.msgs = []
        self.is_finished = False
        self.cursor = self.start
        chip.live.append(self)

    def finish_measurements(self):
        th = self.chip.printer.lookup_object("toolhead")
        self.end = th.get_last_move_time()
        th.wait_moves()
        th.flush_step_generation()
        self.samples = self.chip.lose_some(
            self.chip.synthesize(self.start, self.end), self.start, self.end)

    def has_valid_samples(self):
        return len(self.samples) > 0

    def get_samples(self):
        return self.samples


class TestAccel:
    def __init__(self, config):
        # Test rig only: keep Klipper's move history for the whole 130 s sweep
        # (it rebuilds the motion from it; a real chip measures it physically).
        from extras import motion_queuing
        motion_queuing.MOVE_HISTORY_EXPIRE = 600.
        self.printer = config.get_printer()
        self.rate = config.getfloat("rate", 3150.)
        # Lost samples on purpose (0.41.0), to try what MotionCal does with
        # them: "n:from:to" drops the samples between `from` and `to`
        # seconds after the start of the n-th recording of 5 s or longer
        # (sweeps; the short checks are not counted). Several, separated
        # by commas. Empty: nothing is lost.
        self.lose = [tuple(float(v) for v in part.split(":"))
                     for part in config.get("lose", "").split(",")
                     if part.strip()]
        self.long_recordings = 0
        self.motion_report = self.printer.load_object(config, "motion_report")
        self.live = []
        self.reactor = self.printer.get_reactor()
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        self.reactor.register_timer(self._feed, self.reactor.monotonic() + 0.25)

    def _feed(self, eventtime):
        """Every quarter second, a quarter second more of synthetic samples
        for each client that streams."""
        for c in list(self.live):
            if c.is_finished or c.end is not None:
                self.live.remove(c)
                continue
            if len(c.msgs) < 400:
                part = self.synthesize(c.cursor, c.cursor + 0.25)
                c.cursor += 0.25
                if part:
                    c.msgs.append({"data": [list(r) for r in part]})
        return eventtime + 0.25

    def start_internal_client(self):
        return _Client(self)

    def _response(self, f, sign):
        """Printer response to a motor position error at f Hz: a resonance
        at 210 Hz (zeta 0.08) and a roll-off; direction flips the phase
        (a decreasing electrical angle is a negative frequency)."""
        r = 1.0 / (1.0 - (f / 210.0) ** 2 + 2j * 0.08 * f / 210.0)
        r = r / (1.0 + 1j * f / 500.0)
        return np.where(sign >= 0, r, np.conj(r))

    def _phase_terms(self, name):
        """(turn0, profile or None, mm_per_rad) of MotionCal's correction,
        when it is applied to this motor."""
        ml = self.printer.lookup_object("motioncal", None)
        eng = getattr(getattr(ml, "phase", None), "engine", None)
        if eng is None or name not in eng.motors:
            return 0.0, None, 0.0
        m = eng.motors[name]
        ref = m.reference()
        turn0 = ref[2] if ref else 0.0
        if not m.attached or m.mute_reason is not None or m.profile is None:
            return turn0, None, 0.0
        return turn0, m.profile, m.profile.period_mm / (2 * math.pi)

    def _toolhead_path(self, t, moves):
        """Commanded toolhead position and velocity (smooth, from trapq)."""
        pos = np.zeros((len(t), 3))
        vel = np.zeros((len(t), 3))
        last = None
        for m in sorted(moves, key=lambda m: m.print_time):
            sel = (t >= m.print_time) & (t < m.print_time + m.move_t)
            dt = t[sel] - m.print_time
            dist = m.start_v * dt + 0.5 * m.accel * dt * dt
            sp = m.start_v + m.accel * dt
            r = np.array([m.x_r, m.y_r, m.z_r])
            start = np.array([m.start_x, m.start_y, m.start_z])
            pos[sel] = start + np.outer(dist, r)
            vel[sel] = np.outer(sp, r)
            end_d = m.start_v * m.move_t + 0.5 * m.accel * m.move_t ** 2
            last = (m.print_time + m.move_t, start + end_d * r)
            later = t >= m.print_time + m.move_t
            pos[later] = last[1]
            vel[later] = 0.
        return pos, vel

    def _ripple(self, t, moves):
        # The motor error follows the motor's real (smooth) position; only
        # MotionCal's lock-in sees the quantized step position. A quantized
        # angle here would beat against the sample rate and fake vibration.
        th = self.printer.lookup_object("toolhead")
        steppers = {s.get_name(): s for s in th.get_kinematics().get_steppers()}
        tpos, tvel = self._toolhead_path(t, moves)
        acc = np.zeros((len(t), 2))
        for name, u in MOTORS.items():
            s = steppers[name]
            sd = s.get_step_dist()
            P = 128.0
            c0 = s.calc_position_from_coord([0., 0., 0.])
            g = np.array([s.calc_position_from_coord(list(e)) - c0
                          for e in np.eye(3)])
            x = tpos @ g + c0
            v = tvel @ g
            origin = s.mcu_to_commanded_position(0)
            turn0, prof, mm_rad = self._phase_terms(name)
            theta = 2 * math.pi * ((x - origin) / (P * sd) + turn0)
            fe = np.abs(v) / (P * sd)
            sign = np.sign(v)
            a = np.zeros(len(t))
            for h, d in RIPPLE.items():
                f = h * fe
                # motor error d sin(h th + 0.4 h) as a phasor of e^{i h th}
                X = np.full(len(t), d * np.exp(1j * (0.4 * h - math.pi / 2)),
                            dtype=complex)
                if prof is not None and h in prof.harmonics:
                    for dd, sel in (("pos", sign > 0), ("neg", sign < 0)):
                        if not sel.any():
                            continue
                        re, im = prof.value(dd, h, float(np.median(np.abs(
                            v[sel]))))
                        X[sel] += mm_rad * complex(re, -im)
                R = self._response(f, sign)
                a += np.real(R * -(2 * math.pi * f) ** 2 * X
                             * np.exp(1j * h * theta))
            acc[:, 0] += u[0] * a
            acc[:, 1] += u[1] * a
        return acc

    def lose_some(self, samples, start, end):
        if end - start < 5.0:
            return samples
        self.long_recordings += 1
        for n, a, b in self.lose:
            if int(n) == self.long_recordings:
                samples = [s for s in samples
                           if not start + a <= s[0] < start + b]
        return samples

    def synthesize(self, start, end):
        dtq = self.motion_report.dtrapqs["toolhead"]
        moves, _ = dtq.extract_trapq(start, end)
        t = np.arange(start, end, 1.0 / self.rate)
        ax = np.zeros_like(t)
        ay = np.zeros_like(t)
        for m in moves:
            sel = (t >= m.print_time) & (t < m.print_time + m.move_t)
            ax[sel] = m.accel * m.x_r
            ay[sel] = m.accel * m.y_r
        from sim.printer_model import SimPrinter, Mode
        sp = SimPrinter(modes_x=[Mode(49.2, 0.047, 1.0), Mode(70.1, 0.047, 0.45)],
                        modes_y=[Mode(40.4, 0.071, 1.0)], noise_rms=40.0,
                        sample_rate=self.rate)
        rx = sp._respond(ax, sp.modes_x)
        ry = sp._respond(ay, sp.modes_y)
        rng = np.random.default_rng(int(start * 1000) % 2 ** 31)
        noise = rng.normal(0, sp.noise_rms, (len(t), 3))
        z = np.full_like(t, 9806.65)
        data = np.column_stack([t, rx, ry, z])
        data[:, 1:] += noise
        if end - start < 20.0:
            data[:, 1:3] += self._ripple(t, moves)
        return [tuple(r) for r in data]


def load_config(config):
    return TestAccel(config)
