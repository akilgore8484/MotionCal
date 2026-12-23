"""Judge shaper choices on the simulated printer itself.

Because the simulation knows the true modes, a recommendation can be scored
by what a print would see: run a 200 mm/s move with 5000 mm/s^2 acceleration
through the true modal model with the shaper applied, then measure
  * ringing: peak toolhead deviation after the move stops (microns)
  * smoothing: peak deviation of the shaped path from the unshaped path,
    after removing the shaper's constant delay (microns)
"""

import numpy as np
from scipy import signal


def _trapezoid(accel, speed, dist, rate, tail=0.4):
    t_acc = speed / accel
    d_acc = 0.5 * accel * t_acc ** 2
    t_cru = (dist - 2 * d_acc) / speed
    total = 2 * t_acc + t_cru
    t = np.arange(0.0, total + tail, 1.0 / rate)
    x = np.where(t < t_acc, 0.5 * accel * t ** 2,
         np.where(t < t_acc + t_cru, d_acc + speed * (t - t_acc),
         np.where(t < total, dist - 0.5 * accel * (total - t) ** 2, dist)))
    return t, x, total


def _modal_position(x, modes, rate):
    out = np.zeros_like(x)
    tot = sum(m.weight for m in modes)
    for m in modes:
        w = 2 * rate * np.tan(np.pi * m.freq / rate)
        b, a = signal.bilinear([w * w], [1.0, 2 * m.zeta * w, w * w], fs=rate)
        zi = signal.lfilter_zi(b, a) * x[0]
        out += (m.weight / tot) * signal.lfilter(b, a, x, zi=zi)[0]
    return out


def evaluate(modes, impulses=None, accel=5000.0, speed=200.0, dist=60.0,
             rate=20000.0):
    t, x, total = _trapezoid(accel, speed, dist, rate)
    if impulses is None:
        xs, delay = x, 0.0
    else:
        A, T = impulses
        xs = np.zeros_like(x)
        for a_i, t_i in zip(A, T):
            shift = int(round(t_i * rate))
            xs[shift:] += a_i * x[:len(x) - shift]
        delay = float((A * T).sum())
    y = _modal_position(xs, modes, rate)
    end = total + (0 if impulses is None else float(impulses[1][-1]))
    after = t >= end
    ringing = float(np.max(np.abs(y[after] - dist))) * 1000.0
    shift = int(round(delay * rate))
    ref = np.concatenate([np.zeros(shift), x[:len(x) - shift]])
    smoothing = float(np.max(np.abs(xs - ref))) * 1000.0
    return {"ringing_um": round(ringing, 2), "smoothing_um": round(smoothing, 2)}
