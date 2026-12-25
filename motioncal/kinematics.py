"""Which way each motor moves the toolhead.

Generic for linear kinematics (cartesian, CoreXY, hybrid CoreXY, AWD): from
each stepper's position gradient G (d stepper / d toolhead xyz) solve for the
toolhead displacement u that moves the target motor by 1 mm while every other
motion stepper stays still.
"""

import math

import numpy as np


class KinematicsError(Exception):
    pass


# Kinematics that drive X and Y through two crossed belts, by the name in
# [printer]. Kalico's limited_corexy is CoreXY with per-axis acceleration
# limits. (hybrid_corexy is not: only one of its belts is shared.)
COREXY = ("corexy", "limited_corexy")


def is_corexy(name):
    return str(name or "").strip().lower() in COREXY


def motor_direction(gradients, target):
    """gradients: {stepper_name: (dx, dy, dz)}; target: stepper name.
    Returns u = (ux, uy, uz) toolhead mm per motor mm."""
    names = [n for n, g in gradients.items() if np.max(np.abs(g)) > 1e-12]
    if target not in names:
        raise KinematicsError("%s does not move the toolhead" % target)
    G = np.array([gradients[n] for n in names], dtype=float)
    tg = G[names.index(target)]
    # steppers mechanically tied to the target (AWD) move with it
    e = np.array([1.0 if np.allclose(G[i], tg) else 0.0 for i in range(len(names))])
    u, *_ = np.linalg.lstsq(G, e, rcond=None)
    if np.max(np.abs(G @ u - e)) > 1e-6:
        raise KinematicsError("%s cannot move on its own" % target)
    if abs(u[2]) > 1e-6:
        raise KinematicsError("%s moves Z; only XY motors are surveyed" % target)
    return tuple(float(x) for x in u)


def gradients_from(steppers, center):
    """Finite-difference gradients from Klipper steppers
    (calc_position_from_coord), checked for linearity."""
    out = {}
    c = np.asarray(center, dtype=float)
    for s in steppers:
        def grad(p):
            p0 = s.calc_position_from_coord(list(p))
            return np.array([s.calc_position_from_coord(list(p + np.eye(3)[i])) - p0
                             for i in range(3)])
        g = grad(c)
        if np.max(np.abs(g - grad(c + np.array([11.0, -7.0, 0.0])))) > 1e-6:
            raise KinematicsError("non-linear kinematics (%s)" % s.get_name())
        out[s.get_name()] = tuple(float(x) for x in g)
    return out


# Kalico's limited_corexy and limited_cartesian keep an acceleration limit per
# axis beside the printer's max_accel. A resonance sweep needs more than the
# usual limits for its tiny moves, and SET_VELOCITY_LIMIT does not touch the
# per-axis ones, so a sweep is silently slowed where they are lower than the
# sweep needs (seen on a test printer: limits 20000/10000, a diagonal sweep
# asking 10125 mm/s^2 was held to 9428 and never passed 130 of 135 Hz).
# Kalico's own resonance test lifts them for its duration; so does MotionCal.
AXIS_LIMIT_MARGIN = 1.5     # a 45 degree move gets 1/sqrt(2) of equal limits


def lift_axis_limits(kin, accel):
    """Raise per-axis X/Y acceleration limits of `kin` that are below what a
    sweep reaching `accel` needs. Returns (what was raised, restore function).
    Kinematics without such limits are left alone."""
    need = float(accel) * AXIS_LIMIT_MARGIN
    saved = {}
    for name in ("max_x_accel", "max_y_accel"):
        v = getattr(kin, name, None)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v < need:
            saved[name] = v
            setattr(kin, name, need)
    arr = getattr(kin, "max_accels", None)
    if isinstance(arr, (list, tuple)) and len(arr) >= 2 and all(
            isinstance(v, (int, float)) for v in arr[:2]):
        new = list(arr)
        for i in (0, 1):
            new[i] = max(new[i], need)
        if new != list(arr):
            saved["max_accels"] = arr
            kin.max_accels = tuple(new) if isinstance(arr, tuple) else new
            # limited_cartesian keeps the length of the X/Y limit pair apart
            hyp = getattr(kin, "xy_hypot_accel", None)
            if isinstance(hyp, (int, float)) and not isinstance(hyp, bool):
                saved["xy_hypot_accel"] = hyp
                kin.xy_hypot_accel = math.hypot(new[0], new[1])
    # 0.44.0 (finding 23): with scale_xy_accel on, Kalico scales every move's
    # acceleration by a ratio of the limits, so raising them is not enough;
    # scaling is switched off for the sweep, as Kalico's own resonance test does
    sc = getattr(kin, "scale_per_axis", None)
    if isinstance(sc, bool) and sc:
        saved["scale_per_axis"] = sc
        kin.scale_per_axis = False

    def restore():
        for name, v in saved.items():
            setattr(kin, name, v)
    return saved, restore
