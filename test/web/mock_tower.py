"""Test-only: what Klipper would answer on motioncal/tower_info (the shaper
comparison tower's setup), for test/web/fake_klippy.py.

A 350 mm CoreXY with a PRINT_START that takes BED, EXTRUDER and CHAMBER, an
extruder limited to 260 C (so the ASA / ABS preset is greyed out), a heated
bed, [exclude_object] and a G-code folder beside the mock's config folder.
The macro reading is done by the real code (motioncal/tower_print.py), from
the config text below. MOCK_TOWER picks a variant:
  nonozzle   the config gives no nozzle_diameter (the dialog must ask)
  nomacro    no PRINT_START / PRINT_END (the plain start and end)
  paon       the extruder's pressure advance cannot be switched off
MOCK_TOWER_KLIPPER is the Klipper folder reported (default: a folder that
does not exist, so the model is "not found" and the dialog asks for it).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from motioncal import tower_print as tp  # noqa: E402

RAW = {
    "gcode_macro PRINT_START": {"gcode": """
        {% set BED = params.BED|default(60)|float %}
        {% set EXTRUDER = params.EXTRUDER|default(200)|float %}
        {% set CHAMBER = params.CHAMBER|default(0)|int %}
        {% set MESH = params.MESH|default('default') %}
        M140 S{BED}
        G28
        M190 S{BED}
        M109 S{EXTRUDER}"""},
    "gcode_macro PRINT_END": {"gcode": "M104 S0\nM140 S0\nM107"},
    "gcode_macro MY_START": {"gcode": "{params.HOTEND} {params.BED_TEMP}\nG28"},
    # two names that look like a nozzle temperature (one is for probing), and a comment
    "gcode_macro TWO_START": {"gcode": """
        # old: {% set b = params.BED_TEMPERATURE %}
        {% set probe = params.NOZZLE_TEMP|default(150)|int %}
        {% set e = params.EXTRUDER|default(200)|int %}
        {% set b = params.BED|default(60)|int %}"""},
    "gcode_macro CANCEL_PRINT": {"gcode": "SDCARD_RESET_FILE"},
}


def info(params, data_dir):
    variant = os.environ.get("MOCK_TOWER", "")
    raw = {} if variant == "nomacro" else RAW
    allm = tp.macros(raw)
    sm, s_note = tp.find_macro(allm, tp.START_NAMES, params.get("start") or None)
    em, e_note = tp.find_macro(allm, tp.END_NAMES, params.get("end") or None)
    gcodes = os.path.join(os.path.dirname(os.path.dirname(data_dir.rstrip("/"))), "gcodes")
    os.makedirs(gcodes, exist_ok=True)
    paon = variant == "paon"
    return {
        "version": "mock", "kinematics": "corexy",
        "nozzle": None if variant == "nonozzle" else 0.4, "filament": 1.75,
        "bed": {"x": [0.0, 350.0], "y": [0.0, 350.0]},
        "bed_note": "From the X and Y stepper limits. Change it if your bed is "
                    "smaller than the nozzle's reach.", "z_max": 340.0,
        "bed_limit": {"x": [0.0, 350.0], "y": [-5.0, 355.0]},
        "extruder": "extruder", "pa_names": [] if paon else ["extruder"],
        "pa_left": ["extruder uses the tanh pressure advance model, which MotionCal "
                    "does not switch off"] if paon else [],
        "pa": [] if paon else [{"name": "extruder", "advance": 0.04, "smooth_time": 0.04}],
        "shaper_max_damping": {"zv": 0.99, "mzv": 0.99, "zvd": 0.99, "ei": 0.4,
                               "2hump_ei": 0.3, "3hump_ei": 0.2},
        "limits": {"nozzle_max": 260.0, "nozzle_min_extrude": 170.0,
                   "max_extrude_cross_section": 0.64, "bed_max": 110.0,
                   "chamber_max": None, "max_accel": 20000.0, "max_velocity": 500.0,
                   "square_corner_velocity": 8.0},
        "gcode_dir": gcodes, "exclude_object": True, "display_status": True,
        "shaper": True, "shaper_types": ["2hump_ei", "3hump_ei", "ei", "mzv", "zv", "zvd"],
        "shaper_now": {"x": {"type": "mzv", "freq": 62.0, "damping": 0.1},
                       "y": {"type": "mzv", "freq": 63.8, "damping": 0.1}},
        "restorable": True, "restorable_why": "", "cruise": "MINIMUM_CRUISE_RATIO",
        "start_macro": sm, "start_macro_note": s_note,
        "end_macro": em, "end_macro_note": e_note, "macro_names": sorted(allm),
        "klipper_path": os.environ.get("MOCK_TOWER_KLIPPER", "/nowhere/klipper"),
        "printing": False, "print_state": "standby", "guard": None,
    }
