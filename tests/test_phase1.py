import os
import sys

import numpy as np
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from motioncal import discovery, configwriter, motion, drivers  # noqa: E402
from motioncal.store import Store  # noqa: E402
from motioncal.analysis import spectrum, shapers, pipeline  # noqa: E402

KLIPPER = os.environ.get("KLIPPER_DIR", os.path.expanduser("~/klipper"))

PRINTER_CFG = """
[include hardware/*.cfg]
[include motioncal/active.cfg]

[printer]
kinematics: corexy
max_velocity: 500  # inline comment
max_accel: 10000
square_corner_velocity: 8

[stepper_x]
microsteps: 32
rotation_distance: 40
position_min: 0
position_max: 300
[stepper_y]
microsteps: 32
rotation_distance: 40
position_max: 300
full_steps_per_rotation: 400

[adxl345]
cs_pin: PA4
axes_map: x,z,-y

[input_shaper]
shaper_type_x: mzv
shaper_freq_x: 48.0

#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW. The contents are auto-generated.
#*#
#*# [input_shaper]
#*# shaper_freq_y = 40.2
#*# shaper_type_y = mzv
"""

DRIVERS_CFG = """
[tmc5160 stepper_x]
cs_pin: PB1
run_current: 1.4
sense_resistor: 0.075
[tmc2209 stepper_y]
uart_pin: PC1
run_current: 1.1
stealthchop_threshold: 0
driver_TBL: 1
[motioncal_driver stepper_x]
motor: ldo-42sth48-2504ah
"""


@pytest.fixture
def cfgdir(tmp_path):
    (tmp_path / "hardware").mkdir()
    (tmp_path / "motioncal").mkdir()
    (tmp_path / "hardware" / "drivers.cfg").write_text(DRIVERS_CFG)
    (tmp_path / "motioncal" / "active.cfg").write_text("")
    (tmp_path / "printer.cfg").write_text(PRINTER_CFG)
    return tmp_path


def test_load_config_merges_includes_and_save_config(cfgdir):
    cfg, meta = discovery.load_config(str(cfgdir / "printer.cfg"))
    assert cfg["printer"]["max_velocity"] == "500"
    assert cfg["tmc5160 stepper_x"]["run_current"] == "1.4"
    assert cfg["input_shaper"]["shaper_freq_x"] == "48.0"
    assert cfg["input_shaper"]["shaper_freq_y"] == "40.2"
    assert meta["autosave_sections"] == ["input_shaper"]


def test_discover_drivers_and_periods(cfgdir):
    cfg, _ = discovery.load_config(str(cfgdir / "printer.cfg"))
    info = discovery.discover(cfg)
    sx, sy = info["steppers"]["stepper_x"], info["steppers"]["stepper_y"]
    assert sx["driver"]["type"] == "tmc5160"
    assert "sine_table_offset" in sx["driver"]["caps"]["features"]
    assert sy["driver"]["type"] == "tmc2209"
    assert "sine_table_offset" not in sy["driver"]["caps"]["features"]
    assert sx["electrical_period_mm"] == pytest.approx(0.8)
    assert sy["electrical_period_mm"] == pytest.approx(0.4)      # 0.9 deg motor
    assert info["axes"]["x"] == {"min": 0.0, "max": 300.0}
    assert info["motors"] == {"stepper_x": "ldo-42sth48-2504ah"}
    assert any("stepper_y" in m for m in info["missing"])          # no motor set
    assert info["accelerometers"][0]["axes_map"] == "x,z,-y"


def test_every_klipper_tmc_section_has_caps():
    for sec in ("tmc2130", "tmc2208", "tmc2209", "tmc2660", "tmc2240",
                "tmc5160", "tmc5262"):
        assert drivers.caps_for(sec + " stepper_x") is not None
    assert drivers.caps_for("tmc2660 stepper_x").interpolate == "16_only"


def test_change_detection_current_change_disables_phase(cfgdir):
    cfg, _ = discovery.load_config(str(cfgdir / "printer.cfg"))
    fp1 = discovery.fingerprint(discovery.discover(cfg))
    assert discovery.detect_changes(None, fp1)["first_run"]
    cfg["tmc5160 stepper_x"]["run_current"] = "1.2"
    fp2 = discovery.fingerprint(discovery.discover(cfg))
    ch = discovery.detect_changes(fp1, fp2)
    assert ch["changed"] == ["drivers"]
    assert ch["disable_phase_correction"]
    assert ch["stale"][:2] == ["driver_baseline", "phase_correction"]
    assert any(d["field"].endswith("run_current") for d in ch["diffs"])
    assert discovery.detect_changes(fp2, fp2)["changed"] == []


def test_conflicting_sections_reported():
    cfg = {"printer": {"kinematics": "corexy", "max_velocity": "300",
                       "max_accel": "3000"},
           "autotune_tmc stepper_x": {"motor": "x"}}
    info = discovery.discover(cfg)
    assert info["conflicts"] == [{"section": "autotune_tmc stepper_x",
                                  "blocks": "driver"}]


def test_plan_sweep_properties():
    moves = motion.plan_sweep(5, 135, 60, 1)
    s = motion.plan_summary(moves)
    assert s["max_speed"] == pytest.approx(15.0)
    assert s["max_accel"] == pytest.approx(60 * 135, rel=0.01)
    assert s["duration_s"] == pytest.approx(130, rel=0.01)
    with pytest.raises(motion.PlanError):
        motion.check_plan(moves, (0.2, 150, 20), (1, 0),
                          {"x": {"min": 0, "max": 300}}, None)
    motion.check_plan(moves, (150, 150, 20), (1, 0),
                      {"x": {"min": 0, "max": 300}}, 500)


def test_psd_and_damping_on_known_mode():
    rate = 3200.0
    rng = np.random.default_rng(0)
    x = rng.normal(size=int(rate * 120))
    from scipy import signal
    f0, z0 = 50.0, 0.05
    w = 2 * rate * np.tan(np.pi * f0 / rate)
    b, a = signal.bilinear([w * w], [1, 2 * z0 * w, w * w], fs=rate)
    y = signal.lfilter(b, a, x)
    f, p = spectrum.welch_psd(y, rate, window_seconds=2.5)
    peaks = spectrum.find_peaks(f, p)
    assert peaks[0]["freq"] == pytest.approx(f0, abs=0.5)
    z = spectrum.half_power_damping(f, p, peaks[0]["freq"])
    assert z == pytest.approx(z0, rel=0.15)


def test_axes_map():
    xyz = np.array([[1.0, 2.0, 3.0]])
    assert pipeline.apply_axes_map(xyz, "x,z,-y").tolist() == [[1.0, 3.0, -2.0]]


@pytest.mark.skipif(not os.path.exists(os.path.join(KLIPPER, "klippy")),
                    reason="needs a Klipper checkout (KLIPPER_DIR)")
def test_shaper_residual_zero_at_design_point():
    src = shapers.ShaperSource(KLIPPER)
    A, T = src.impulses("zv", 50.0, 0.0)
    v = shapers.residual_vibration(A, T, np.array([50.0]), 0.0)
    assert v[0] < 1e-6
    assert shapers.smoothing_mm(A, T, 5000) == pytest.approx(0.5 * 5000 * 0.25 * 0.01 ** 2)


def test_store_switch_rules(tmp_path):
    st = Store(str(tmp_path))
    vals = {"input_shaper_x": {"default": {"type": "mzv", "freq": 50.8,
                                           "design_damping": 0.1}},
            "driver_baseline": {"stepper_x": {}}, "phase_correction": {}}
    st.create_profile("p1", vals)
    st.activate("p1")
    assert st.active_profile()["name"] == "p1"
    sw = st.set_switch("p1", "driver_baseline", False)
    assert sw["phase_correction"] is False
    with pytest.raises(ValueError):
        st.set_switch("p1", "phase_correction", True)
    with pytest.raises(ValueError):
        st.set_switch("p1", "limits", True)        # no value stored


def test_config_writer_render_diff_overrides(cfgdir):
    prof = {"name": "p1",
            "values": {"input_shaper_x": {"default": {"type": "mzv", "freq": 50.8,
                                                      "design_damping": 0.1}},
                       "input_shaper_y": {"default": {"type": "zv", "freq": 41.4,
                                                      "design_damping": 0.1}}},
            "switches": {"input_shaper_x": True, "input_shaper_y": True}}
    sections, text = configwriter.render(prof)
    assert "shaper_freq_x: 50.8" in text and "shaper_type_y: zv" in text
    path, backup = configwriter.write(str(cfgdir), text)
    assert backup is not None and os.path.exists(backup)
    assert "+shaper_freq_x: 50.8" in configwriter.diff("", text)
    over = configwriter.find_overrides(str(cfgdir / "printer.cfg"), sections, path)
    names = {(o["option"], o["set_in"].split(":")[0]) for o in over}
    # printer.cfg sets shaper_freq_x after the include; SAVE_CONFIG sets Y.
    assert ("shaper_freq_x", "printer.cfg") in names
    assert ("shaper_freq_y", "SAVE_CONFIG") in names
    assert configwriter.include_present(str(cfgdir / "printer.cfg"))


def test_profile_matches_plain_sweep_and_carrier_is_centred():
    plain = motion.plan_profile(5, 135, 60, 1, sweeping_period=0.)
    s0 = motion.profile_summary(plain)
    old = motion.plan_summary(motion.plan_sweep(5, 135, 60, 1))
    assert abs(s0["max_accel"] - old["max_accel"]) < 1e-6
    assert abs(s0["max_speed"] - old["max_speed"]) < 1e-6
    segs = motion.plan_profile(5, 135, 60, 1, 400., 1.2)
    s = motion.profile_summary(segs)
    assert abs(s["duration_s"] - s0["duration_s"]) < 1e-9
    assert abs(s["max_accel"] - (s0["max_accel"] + 400.)) < 1e-6
    # slow motion alone: +-A*P^2/32 = 18 mm and +-A*P/4 = 120 mm/s
    assert 18. < s["max_excursion_mm"] < 19.5
    assert 120. < s["max_speed"] < 136.
    moves = motion.profile_moves(segs)
    assert all(m[2] >= m[1] - 1e-9 and m[3] > 0 for m in moves)
    assert max(abs(m[0]) for m in moves) < 19.5
    try:
        motion.check_profile(segs, (5., 150., 20.), (1, 0),
                             {"x": {"min": 0., "max": 300.}}, 400.)
        assert False
    except motion.PlanError:
        pass
    motion.check_profile(segs, (150., 150., 20.), (1, 1),
                         {"x": {"min": 0., "max": 300.},
                          "y": {"min": 0., "max": 300.}}, 400.)


import unittest


class CruiseWindow(unittest.TestCase):
    """A commanded speed that wobbles with the electrical period (phase
    correction on) must still count as a steady cruise at every speed.
    The wobble here is the size the real tables make: correction in rad
    times the harmonic number (H1 1.5 %, H2 12 %, H4 16 %). Before 0.6.13
    the averaging window was 10 ms flat above 80 mm/s and this cut the
    cruise at 92.2 mm/s into pieces (longest piece 1 % of the pass)."""
    TERMS = ((1, 0.015, 0.3), (2, 0.12, 1.1), (4, 0.16, 2.0))

    def cruise(self, speed):
        import numpy as np
        from motioncal.analysis import orders
        period = 0.8
        t = np.arange(0., 0.6, 1. / 3200.)
        th = 2. * np.pi * speed * t / period
        pos = speed * t
        for h, r, ph in self.TERMS:      # speed = v * (1 + sum r cos(h th + ph))
            pos = pos + r * period / (2. * np.pi * h) * np.sin(h * th + ph)
        return len(orders.cruise_indices(t, pos, speed, 1, period)) / float(len(t))

    def test_wobble_does_not_break_the_cruise(self):
        for v in (10., 14.5, 21., 30.4, 44., 63.7, 77.7, 85., 92.2, 100.4,
                  115., 133.5, 167.7, 193.4, 216.7, 280.):
            self.assertGreater(self.cruise(v), 0.65, "%g mm/s" % v)

    def test_real_speed_error_still_rejected(self):
        import numpy as np
        from motioncal.analysis import orders
        t = np.arange(0., 0.6, 1. / 3200.)
        pos = 92.2 * 1.05 * t                            # 5 % too fast throughout
        self.assertEqual(len(orders.cruise_indices(t, pos, 92.2, 1, 0.8)), 0)
