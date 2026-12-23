"""Synthetic printer for cloud simulation.

A commanded motion (MotionCal's own sweep plan) drives a modal model of the
toolhead/gantry. Each axis has a set of lightly damped modes; each mode is a
second-order low-pass from commanded acceleration to toolhead acceleration.
Motor microstep error is added as a displacement ripple at harmonics of the
electrical period (CoreXY: motor A = x + y, motor B = x - y), and sensor noise
is added last. Output is accelerometer samples in printer axes, mm/s^2.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy import signal

from motioncal import motion


@dataclass
class Mode:
    freq: float
    zeta: float
    weight: float          # share of the axis response carried by this mode


@dataclass
class MotorRipple:
    # displacement amplitude in microns per harmonic of the electrical cycle
    amps_um: dict = field(default_factory=lambda: {1: 4.0, 2: 6.0, 4: 4.0})
    phases: dict = field(default_factory=lambda: {1: 0.3, 2: 1.1, 4: 2.0})
    scale: float = 1.0     # 1.0 uncorrected, 0.11 after an 89% correction


@dataclass
class SimPrinter:
    modes_x: list
    modes_y: list
    cross_coupling: float = 0.05
    ripple: MotorRipple = None
    electrical_period_mm: float = 0.8
    noise_rms: float = 60.0            # mm/s^2 per sample
    sample_rate: float = 3200.0
    kinematics: str = "corexy"

    def _axis_filter(self, modes):
        # Weighted sum of 2nd-order low-pass responses, discretised with a
        # pre-warped bilinear transform at each mode frequency.
        filters = []
        for m in modes:
            fs = self.sample_rate
            w = 2 * fs * np.tan(np.pi * m.freq / fs)      # pre-warped
            b, a = signal.bilinear([w * w], [1.0, 2 * m.zeta * w, w * w], fs=fs)
            filters.append((m.weight, b, a))
        total = sum(m.weight for m in modes)
        return [(wgt / total, b, a) for wgt, b, a in filters]

    def _respond(self, accel, modes):
        out = np.zeros_like(accel)
        for wgt, b, a in self._axis_filter(modes):
            out += wgt * signal.lfilter(b, a, accel)
        return out

    def _ripple_accel(self, pos_x, pos_y):
        if self.ripple is None or self.ripple.scale == 0:
            return np.zeros_like(pos_x), np.zeros_like(pos_y)
        P = self.electrical_period_mm
        if self.kinematics == "corexy":
            sa, sb = pos_x + pos_y, pos_x - pos_y
        else:
            sa, sb = pos_x, pos_y
        ea = np.zeros_like(sa)
        eb = np.zeros_like(sb)
        for h, amp in self.ripple.amps_um.items():
            ph = self.ripple.phases.get(h, 0.0)
            ea += amp * 1e-3 * np.sin(2 * np.pi * h * sa / P + ph)
            eb += amp * 1e-3 * np.sin(2 * np.pi * h * sb / P + ph + 0.7)
        ea *= self.ripple.scale
        eb *= self.ripple.scale
        if self.kinematics == "corexy":
            dx, dy = (ea + eb) / 2, (ea - eb) / 2
        else:
            dx, dy = ea, eb
        dt = 1.0 / self.sample_rate
        return (np.gradient(np.gradient(dx, dt), dt),
                np.gradient(np.gradient(dy, dt), dt))

    def run_sweep(self, moves, direction, seed=0):
        rng = np.random.default_rng(seed)
        t, a_cmd = motion.commanded_acceleration(moves, self.sample_rate)
        d = np.asarray(direction, dtype=float)
        d /= np.linalg.norm(d)
        dt = 1.0 / self.sample_rate
        v = np.cumsum(a_cmd) * dt
        s = np.cumsum(v) * dt
        pos_x, pos_y = 150.0 + d[0] * s, 150.0 + d[1] * s
        rx, ry = self._ripple_accel(pos_x, pos_y)
        ax_in = d[0] * a_cmd + rx
        ay_in = d[1] * a_cmd + ry
        ax = self._respond(ax_in, self.modes_x)
        ay = self._respond(ay_in, self.modes_y)
        # small cross-axis coupling through the frame
        ax, ay = ax + self.cross_coupling * ay, ay + self.cross_coupling * ax
        az = 9806.65 + 0.02 * (ax + ay)
        n = rng.normal(0.0, self.noise_rms, size=(len(t), 3))
        xyz = np.column_stack([ax, ay, az]) + n
        return t, xyz


def write_klipper_raw_csv(path, t, xyz, header=None):
    with open(path, "w") as f:
        if header:
            f.write("# %s\n" % header)
        f.write("#time,accel_x,accel_y,accel_z\n")
        np.savetxt(f, np.column_stack([t, xyz]), fmt="%.6f,%.3f,%.3f,%.3f")
