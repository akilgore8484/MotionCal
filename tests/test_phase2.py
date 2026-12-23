"""Measurement build (0.2): motor survey, checks, kinematics, report."""

import math
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from motioncal import kinematics, report  # noqa: E402
from motioncal.analysis import checks, orders, survey  # noqa: E402

SD = 40.0 / 6400.0      # step distance, 1.8 deg, 32 microsteps, rd 40
P = 128                 # microsteps per electrical period
U = (0.5, 0.5)          # CoreXY motor A


def stroke(v, sign=1, amps=None, fs=3150.0, noise=50.0, seed=0, alias8=False):
    """Synthetic single-motor stroke: ramp, cruise, ramp, with motor ripple."""
    amps = amps or {1: 2e-3, 2: 1e-3, 4: 5e-4, 8: 2e-4}
    a = 5000.0
    tr = v / a
    L = max(0.6 * v, 40 * P * SD) + v * tr
    t = np.arange(0, 0.4 + L / v + tr, 1 / fs)
    tt = t - 0.2
    x = np.where(tt < tr, 0.5 * a * tt ** 2, 0.5 * a * tr ** 2 + v * (tt - tr))
    tend = tr + (L - a * tr ** 2) / v
    x = np.where(tt > tend, 0.5 * a * tr ** 2 + v * (tend - tr) + v * (tt - tend)
                 - 0.5 * a * (tt - tend) ** 2, x)
    x = np.where(tt > tend + tr, L, x)
    x = np.where(tt < 0, 0, x)
    x = sign * x + 500.0
    mcu = np.round(x / SD)
    th = 2 * math.pi * mcu / P
    fe = v / (P * SD)
    spd = np.gradient(x, t)
    along = sum(-d * (2 * math.pi * h * fe) ** 2 * np.sin(h * th + 0.3 * h)
                for h, d in amps.items()) * (spd / v) ** 2
    e = np.array(U) / np.linalg.norm(U)
    rng = np.random.default_rng(seed)
    xyz = np.column_stack([along * e[0], along * e[1], np.zeros_like(t)])
    xyz += rng.normal(0, noise, xyz.shape)
    xyz[:, 2] += 9806.65
    return t, xyz, mcu


@pytest.mark.parametrize("v,sign", [(40.0, 1), (150.0, -1), (300.0, 1)])
def test_lockin_recovers_harmonics(v, sign):
    amps = {1: 2e-3, 2: 1e-3, 4: 5e-4, 8: 2e-4}
    t, xyz, mcu = stroke(v, sign, amps)
    r = orders.analyze_stroke(t, xyz, mcu, step_dist=SD, period_steps=P, u_xy=U,
                              speed=v, sign=sign)
    assert r["ok"], r.get("reason")
    fe = v / (P * SD)
    for h in r["measured"]:
        assert h * fe <= 0.375 * r["fs"]
        got = r["harmonics"][str(h)]["along"]["um"]
        assert got == pytest.approx(amps[h] * 1000, rel=0.08), (h, got)
    # harmonics above the usable band are reported as omitted, not zero
    for h in amps:
        if h * fe > 0.375 * r["fs"]:
            assert str(h) in r["omitted"]
    assert r["rss_um"]["across"] < 0.05 * r["rss_um"]["along"]


def test_unwrapped_angle_keeps_noise_orders_clean():
    t, xyz, mcu = stroke(150.0, noise=1.0)
    r = orders.analyze_stroke(t, xyz, mcu, step_dist=SD, period_steps=P, u_xy=U,
                              speed=150.0, sign=1)
    assert r["snr"] > 100


def test_noise_floor_robust_to_an_aliased_order():
    # at 240 mm/s fs/fe = 10.5: H8 (2400 Hz) aliases onto order 2.5
    t, xyz, mcu = stroke(240.0, amps={1: 2e-3, 2: 1e-3, 8: 5e-4}, noise=20.0)
    r = orders.analyze_stroke(t, xyz, mcu, step_dist=SD, period_steps=P, u_xy=U,
                              speed=240.0, sign=1)
    assert r["snr"] > 50


def test_cruise_both_directions_in_one_recording():
    t1, xyz1, m1 = stroke(100.0, 1)
    t2, xyz2, m2 = stroke(100.0, -1, seed=1)
    m2 = m2 - m2[0] + m1[-1]
    t = np.concatenate([t1, t2 + t1[-1] + 1 / 3150.0])
    xyz = np.vstack([xyz1, xyz2])
    mcu = np.concatenate([m1, m2])
    for sgn in (1, -1):
        r = orders.analyze_stroke(t, xyz, mcu, step_dist=SD, period_steps=P,
                                  u_xy=U, speed=100.0, sign=sgn)
        assert r["ok"] and r["measured_speed"] == pytest.approx(100.0, rel=0.01)


def test_short_cruise_is_reported_not_raised():
    t, xyz, mcu = stroke(100.0)
    r = orders.analyze_stroke(t[:300], xyz[:300], mcu[:300], step_dist=SD,
                              period_steps=P, u_xy=U, speed=100.0, sign=1)
    assert not r["ok"] and "cruise" in r["reason"]


def _row(v, um, snr=100.0, tag="grid"):
    return {"speed": v, "tag": tag, "ok": True, "sign": 1, "fe": v / 0.8,
            "measured": [1, 2], "fs": 3150.0,
            "rss_um": {"along": um, "across": um * 0.1, "z": um * 0.1},
            "noise_um": {"along": um / snr, "across": um / snr, "z": um / snr},
            "harmonics": {"1": {"freq": v / 0.8,
                                "along": {"um": um, "snr": snr}},
                          "2": {"freq": 2 * v / 0.8,
                                "along": {"um": um / 3, "snr": snr / 3}}}}


def test_survey_ceiling_bump_and_drift():
    # shaped like the test machine: bump at 150, tiny above 240
    prof = [(60, 4.2), (90, 4.6), (120, 0.49), (150, 1.32), (180, 0.60),
            (210, 0.31), (240, 0.14), (270, 0.05), (300, 0.036)]
    strokes = [_row(v, um) for v, um in prof]
    strokes += [_row(64, 4.0, tag="ref_start"), _row(64, 2.9, tag="ref_end")]
    s = survey.summarize_motor(strokes)
    assert s["ceiling"]["speed"] == 240
    assert s["ceiling"]["detectable_up_to"] == 300
    assert [b["speed"] for b in s["bumps"]] == [150]
    assert s["drift"]["warn"] and s["drift"]["change"] == pytest.approx(-0.275)


def test_survey_never_fails_on_weak_signal():
    strokes = [_row(v, 0.01, snr=2.0) for v in (200, 250, 300)]
    strokes.append({"speed": 400, "sign": 1, "ok": False, "reason": "x",
                    "tag": "grid"})
    s = survey.summarize_motor(strokes)
    assert s["ceiling"]["speed"] is None
    assert s["skipped"][0]["speed"] == 400


@pytest.mark.parametrize("kin,expect", [
    ({"stepper_x": (1, 1, 0), "stepper_y": (1, -1, 0), "stepper_z": (0, 0, 1)},
     {"stepper_x": (0.5, 0.5, 0), "stepper_y": (0.5, -0.5, 0)}),
    ({"stepper_x": (1, 0, 0), "stepper_y": (0, 1, 0), "stepper_z": (0, 0, 1)},
     {"stepper_x": (1, 0, 0), "stepper_y": (0, 1, 0)}),
    # AWD: stepper_x1 mechanically tied to stepper_x
    ({"stepper_x": (1, 1, 0), "stepper_x1": (1, 1, 0), "stepper_y": (1, -1, 0),
      "stepper_y1": (1, -1, 0), "stepper_z": (0, 0, 1)},
     {"stepper_x": (0.5, 0.5, 0)}),
])
def test_motor_direction(kin, expect):
    for name, u in expect.items():
        assert kinematics.motor_direction(kin, name) == pytest.approx(u)


def test_motor_direction_rejects_z():
    with pytest.raises(kinematics.KinematicsError):
        kinematics.motor_direction({"stepper_x": (1, 0, 0), "stepper_y": (0, 1, 0),
                                    "stepper_z": (0, 0, 1)}, "stepper_z")


def _accel_moves():
    moves, t0 = [], 1.0
    for axis in (0, 1):
        for k in range(6):
            sgn = 1 if k % 2 == 0 else -1
            for acc in (1, -1):
                moves.append({"print_time": t0, "move_t": 0.05, "accel": 3000 * acc,
                              "x_r": sgn * (axis == 0), "y_r": sgn * (axis == 1)})
                t0 += 0.05
            t0 += 0.15
    return moves, t0


def test_accel_motion_check_and_suggested_map():
    moves, t_end = _accel_moves()
    t = np.arange(0.9, t_end + 0.1, 1 / 3200.0)
    cx, cy = checks.commanded(t, moves)
    rng = np.random.default_rng(0)
    good = np.column_stack([cx, cy, np.full_like(t, 9806.65)]) + rng.normal(0, 30, (len(t), 3))
    r = checks.motion(t, good, moves, "x,y,z")
    assert r["ok"]
    # chip mounted rotated: printer X shows up on chip -y, printer Y on chip x
    bad = np.column_stack([cy, -cx, np.full_like(t, 9806.65)]) + rng.normal(0, 30, (len(t), 3))
    r = checks.motion(t, bad, moves, "x,y,z")
    assert not r["ok"]
    assert r["found"]["x"] == {"axis": "y", "sign": -1, "gain": pytest.approx(-1, abs=0.1)}
    assert r["suggested_axes_map"] == "-y,x,z"


def test_stationary_gravity():
    t = np.arange(0, 1, 1 / 3200.0)
    xyz = np.column_stack([np.zeros_like(t), np.zeros_like(t), -np.full_like(t, 9806.65)])
    r = checks.stationary(t, xyz + np.random.default_rng(0).normal(0, 20, xyz.shape))
    assert r["gravity_ok"] and r["vertical_axis"] == "-z"
    assert r["rate"] == pytest.approx(3200, rel=1e-3)


def test_belts_detects_mismatch():
    fs = 3200.0
    t = np.arange(0, 60, 1 / fs)
    rng = np.random.default_rng(0)

    def resp(f0):
        from scipy.signal import lfilter
        w = 2 * math.pi * f0 / fs
        r = 0.995
        x = rng.normal(0, 100, len(t))
        return lfilter([1], [1, -2 * r * math.cos(w), r * r], x)
    a = resp(50.0)
    b_same = resp(50.0)
    b_off = resp(58.0)
    mk = lambda s, d: np.column_stack([s * d[0], s * d[1], np.zeros_like(s)])  # noqa: E731
    e = 1 / math.sqrt(2)
    same = checks.belts(t, mk(a, (e, e)), t, mk(b_same, (e, -e)))
    off = checks.belts(t, mk(a, (e, e)), t, mk(b_off, (e, -e)))
    assert checks.belt_verdict(same) in ("matched", "close")
    assert checks.belt_verdict(off) == "check tension"
    assert off["main_peak"]["diff_hz"] == pytest.approx(-8, abs=1.0)


def test_report_renders_partial_results():
    meta = {"run_id": "x", "version": "0.2.0", "created": 0, "tests": ["motors"],
            "done": [], "errors": ["MotionCalError: stopped"], "warnings": ["w"],
            "discovery": {"steppers": {}, "limits": {}}}
    html = report.render(meta, {"summary": [], "motors": None, "shaper": None})
    assert "stopped early" in html and "<svg" not in html
    strokes = [_row(v, 1.0 / (1 + v / 100)) for v in (60, 120, 240)]
    s = survey.summarize_motor(strokes)
    s.update(primary=True, chip="adxl345")
    html = report.render(meta, {"summary": ["a"], "motors": {"stepper_x": {"adxl345": s}}})
    assert html.count("<svg") == 1 and "phase ceiling" in html
