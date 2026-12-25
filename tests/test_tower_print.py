"""Shaper comparison tower: everything around the generator (tower_print.py).

Macro detection and the proposed start/end lines, the checks on what the user
typed, the band plan and its shaper lines, the way back after a print (also
when it is cancelled), file writing and its refusals, and what the result
card sends. The generator itself is replaced by a small stand-in here; its
own tests are in test_tower_gen.py.
"""
import json
import math
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from motioncal import tower_print as tp  # noqa: E402

VORON_START = """
    {% set BED_TEMP = params.BED_TEMP|default(60)|float %}
    {% set EXTRUDER_TEMP = params.EXTRUDER_TEMP|default(190)|float %}
    {% set chamber = params.CHAMBER|default(0)|int %}
    {% set mesh = params.get('MESH', 'default') %}
    {% for k in params.items() %}{% endfor %}
    M140 S{BED_TEMP}
    G28
    M190 S{BED_TEMP}
    M109 S{EXTRUDER_TEMP}
"""
RAW = {"gcode_macro PRINT_START": {"gcode": VORON_START},
       "gcode_macro print_end": {"gcode": "M104 S0\nM140 S0"},
       "gcode_macro _HELPER": {"gcode": "G4 P1"},
       "printer": {"kinematics": "corexy"}}


def kinfo(**kw):
    """What Klipper would answer (klipper_info) for a 300 mm CoreXY."""
    allm = tp.macros(RAW)
    sm, _ = tp.find_macro(allm, tp.START_NAMES)
    em, _ = tp.find_macro(allm, tp.END_NAMES)
    k = {"nozzle": 0.4, "filament": 1.75,
         "bed": {"x": [0.0, 300.0], "y": [0.0, 300.0]}, "bed_note": "", "z_max": 250.0,
         "bed_limit": {"x": [0.0, 300.0], "y": [0.0, 300.0]},
         "extruder": "extruder", "pa_names": ["extruder"], "pa_left": [],
         "shaper_max_damping": {"zv": 0.99, "mzv": 0.99, "zvd": 0.99, "ei": 0.4,
                                "2hump_ei": 0.3, "3hump_ei": 0.2},
         "limits": {"nozzle_max": 285.0, "nozzle_min_extrude": 170.0,
                    "max_extrude_cross_section": 0.64, "bed_max": 115.0,
                    "chamber_max": None, "max_accel": 10000.0, "max_velocity": 500.0},
         "gcode_dir": None, "exclude_object": True, "display_status": True,
         "shaper": True, "shaper_types": ["2hump_ei", "3hump_ei", "ei", "mzv", "zv", "zvd"],
         "shaper_now": {"x": {"type": "mzv", "freq": 62.0, "damping": 0.1}, "y": None},
         "restorable": True, "restorable_why": "", "start_macro": sm, "end_macro": em,
         "macro_names": sorted(allm), "klipper_path": "/nowhere", "printing": False}
    k.update(kw)
    return k


def request(**kw):
    r = {"picks": {"x": [{"type": "MZV", "freq": 72.2, "damping": 0.09, "max_accel": 15300},
                         {"type": "zv", "freq": 72.6, "damping": 0.09, "max_accel": 20500}],
                   "y": [{"type": "ei", "freq": 54.04, "max_accel": 8200}]},
         "run": "20270105-100003", "material": "petg", "nozzle_temp": 250, "bed_temp": 70,
         "fan": 50, "nozzle": 0.4, "filament": 1.75, "speed": 100, "accel": 8000,
         "bed": {"x": [0, 300], "y": [0, 300]},
         "start": ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle}"], "end": ["PRINT_END"],
         "confirmed": True}
    r.update(kw)
    return r


class Macros(unittest.TestCase):
    def test_params_in_order_methods_skipped(self):
        self.assertEqual(tp.macro_params(VORON_START),
                         ["BED_TEMP", "EXTRUDER_TEMP", "CHAMBER", "MESH"])
        self.assertEqual(tp.macro_params("{params['Bed']} {params[\"HOTEND\"]} {params.keys()}"),
                         ["BED", "HOTEND"])
        self.assertEqual(tp.macro_params(""), [])
        self.assertEqual(tp.macro_params(None), [])

    def test_found_whatever_the_case_of_the_section(self):
        allm = tp.macros(RAW)
        self.assertEqual(sorted(allm), ["PRINT_END", "PRINT_START", "_HELPER"])
        sm, note = tp.find_macro(allm, tp.START_NAMES)
        self.assertEqual((sm["name"], note), ("PRINT_START", ""))
        self.assertEqual(sm["roles"], {"bed": ["BED_TEMP"], "nozzle": ["EXTRUDER_TEMP"],
                                       "chamber": ["CHAMBER"]})
        self.assertEqual(sm["other"], ["MESH"])
        self.assertEqual(sm["heats"], ["M140", "M190", "M109"])
        em, _ = tp.find_macro(allm, tp.END_NAMES)
        self.assertEqual(em["name"], "PRINT_END")

    def test_second_name_and_named_macro(self):
        allm = tp.macros({"gcode_macro START_PRINT": {"gcode": "{params.BED}"},
                          "gcode_macro my_start": {"gcode": "{params.HOTEND}{rawparams}"}})
        self.assertEqual(tp.find_macro(allm, tp.START_NAMES)[0]["name"], "START_PRINT")
        m, note = tp.find_macro(allm, tp.START_NAMES, "my_start")
        self.assertEqual(m["name"], "MY_START")
        self.assertTrue(m["rawparams"])
        m, note = tp.find_macro(allm, tp.START_NAMES, "NOPE")
        self.assertIsNone(m)
        self.assertIn("no [gcode_macro NOPE]", note)
        m, note = tp.find_macro(allm, tp.START_NAMES, "G28 ; rm")
        self.assertIsNone(m)
        self.assertIn("not a macro name", note)
        self.assertEqual(tp.find_macro({}, tp.START_NAMES), (None, ""))

    def test_hash_changes_with_the_macro(self):
        a = tp.describe_macro("X", "G28")["hash"]
        self.assertEqual(a, tp.describe_macro("X", "G28")["hash"])
        self.assertNotEqual(a, tp.describe_macro("X", "G28\nG1 Z5")["hash"])

    def test_hash_changes_with_any_macro_it_may_call(self):
        """The start macro usually calls others: a change in any macro asks
        for the confirmation again."""
        a = {"PRINT_START": "_HEAT {rawparams}", "_HEAT": "M109 S{params.EXTRUDER}"}
        b = dict(a, _HEAT="M109 S{params.EXTRUDER|int + 10}")
        self.assertNotEqual(tp.find_macro(a, tp.START_NAMES)[0]["hash"],
                            tp.find_macro(b, tp.START_NAMES)[0]["hash"])
        self.assertEqual(tp.find_macro(a, tp.START_NAMES)[0]["hash"],
                         tp.find_macro(dict(a), tp.START_NAMES)[0]["hash"])

    def test_comments_are_not_read(self):
        text = """
            # old: {% set BED = params.BED_TEMPERATURE %}
            {# and {% set X = params.CHAMBER_TEMP %} #}
            {% set BED = params.BED|default(60)|float %}  ; was params.BED_TEMP
            ; slicer: PRINT_START EXTRUDER=[first_layer_temperature]
            {% set E = params.EXTRUDER_TEMP|default(200) %}
            ; M109 S200
        """
        self.assertEqual(tp.macro_params(text), ["BED", "EXTRUDER_TEMP"])
        m = tp.describe_macro("PRINT_START", text)
        self.assertEqual(m["heats"], [])
        self.assertEqual(tp.propose_start(m, True)[0],
                         ["PRINT_START BED={bed} EXTRUDER_TEMP={nozzle}"])

    # -- the five macros the review found a wrong proposal for
    def test_review_comment_names_a_parameter(self):
        m = tp.describe_macro("PRINT_START", """
            # old: {% set BED = params.BED_TEMPERATURE %}
            {% set BED = params.BED|default(60)|float %}
            {% set E = params.EXTRUDER_TEMP|default(200) %}""")
        self.assertEqual(tp.propose_start(m, True)[0],
                         ["PRINT_START BED={bed} EXTRUDER_TEMP={nozzle}"])

    def test_review_probing_temperature_read_first(self):
        m = tp.describe_macro("PRINT_START", """
            {% set probe_temp = params.NOZZLE_TEMP|default(150)|int %}
            {% set EXTRUDER = params.EXTRUDER|default(200)|int %}
            {% set BED = params.BED|default(60)|int %}""")
        lines, notes = tp.propose_start(m, True)
        self.assertEqual(lines, ["PRINT_START BED={bed} NOZZLE_TEMP={nozzle} EXTRUDER={nozzle}"])
        self.assertTrue(any("more than one name that looks like a nozzle temperature: "
                            "NOZZLE_TEMP, EXTRUDER" in n and "delete it" in n for n in notes))

    def test_review_two_nozzle_names(self):
        m = tp.describe_macro("PRINT_START", """
            {% set BED_TEMP = params.BED_TEMP|default(60)|float %}
            {% set TOOL_TEMP = params.TOOL_TEMP|default(200)|float %}
            {% set EXTRUDER_TEMP = params.EXTRUDER_TEMP|default(0)|float %}
            {% set T0_TEMP = params.T0_TEMP|default(0)|float %}""")
        lines, notes = tp.propose_start(m, True)
        self.assertEqual(lines, ["PRINT_START BED_TEMP={bed} TOOL_TEMP={nozzle} "
                                 "EXTRUDER_TEMP={nozzle}"])
        text = " ".join(notes)
        self.assertIn("TOOL_TEMP, EXTRUDER_TEMP", text)
        self.assertIn("also reads T0_TEMP, which may be temperatures", text)

    def test_review_two_bed_names(self):
        m = tp.describe_macro("START_PRINT", """
            {% set soak_bed = params.BED_TARGET|default(110)|float %}
            {% set BED_TEMP = params.BED_TEMP|default(60)|float %}
            {% set EXTRUDER_TEMP = params.EXTRUDER_TEMP|default(200)|float %}""")
        lines, notes = tp.propose_start(m, True)
        self.assertEqual(lines, ["START_PRINT BED_TARGET={bed} BED_TEMP={bed} "
                                 "EXTRUDER_TEMP={nozzle}"])
        self.assertTrue(any("a bed temperature: BED_TARGET, BED_TEMP" in n for n in notes))

    def test_review_macro_heats_from_names_motioncal_does_not_know(self):
        m = tp.describe_macro("START_PRINT", """
            {% set t = params.TEMP|default(200)|float %}
            {% set b = params.BEDT|default(60)|float %}
            M140 S{b}
            M109 S{t}""")
        lines, notes = tp.propose_start(m, True)
        self.assertEqual(lines[-1], "START_PRINT")
        text = " ".join(notes)
        self.assertIn("sets temperatures itself (it contains M140, M109)", text)
        self.assertIn("heat to its OWN values", text)
        self.assertIn("also reads TEMP, BEDT, which may be temperatures", text)
        self.assertIn("TEMP={nozzle}", text)

    def test_nozzle_may_be_a_diameter(self):
        m = tp.describe_macro("PRINT_START", "{params.BED} {params.NOZZLE}")
        self.assertTrue(any("nozzle diameter" in n for n in tp.propose_start(m, True)[1]))

    def test_call_line_with_all_three(self):
        sm = tp.find_macro(tp.macros(RAW), tp.START_NAMES)[0]
        lines, notes = tp.propose_start(sm, True)
        self.assertEqual(lines, ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle} "
                                 "CHAMBER={chamber}"])
        self.assertTrue(any("MESH" in n for n in notes))
        self.assertEqual(tp.fill(lines, 250, 70.0, 0),
                         ["PRINT_START BED_TEMP=70 EXTRUDER_TEMP=250 CHAMBER=0"])

    def test_macro_without_temperatures_gets_heating_lines(self):
        m = tp.describe_macro("PRINT_START", "G28\nBED_MESH_CALIBRATE")
        lines, notes = tp.propose_start(m, True)
        self.assertEqual(lines, ["M140 S{bed}", "M104 S{nozzle}", "M190 S{bed}",
                                 "M109 S{nozzle}", "PRINT_START"])
        self.assertTrue(any("heating lines come before" in n for n in notes))
        # only the bed is taken: the nozzle is heated by plain lines
        m = tp.describe_macro("START_PRINT", "{params.BED}")
        self.assertEqual(tp.propose_start(m, True)[0],
                         ["M104 S{nozzle}", "M109 S{nozzle}", "START_PRINT BED={bed}"])
        # no heated bed: no bed lines and no bed value in the call
        m = tp.describe_macro("START_PRINT", "{params.BED}{params.NOZZLE}")
        self.assertEqual(tp.propose_start(m, False)[0], ["START_PRINT NOZZLE={nozzle}"])

    def test_plain_start_and_end(self):
        lines, notes = tp.propose_start(None, True)
        # the nozzle is lifted off the bed before the minutes of heating
        self.assertEqual(lines, ["M140 S{bed}", "G28", "G90", "G1 Z10 F600", "M190 S{bed}",
                                 "M109 S{nozzle}", "{purge_line}"])
        self.assertIn("plain start", notes[0])
        self.assertEqual(tp.propose_start(None, False)[0],
                         ["G28", "G90", "G1 Z10 F600", "M109 S{nozzle}", "{purge_line}"])
        self.assertIn("G1 Z8 F600", tp.propose_start(None, True, 8.0)[0])
        end, notes = tp.propose_end(None, {"x": [0, 300], "y": [0, 300]}, 250)
        self.assertEqual(end, ["G91", "G1 E-2 F1800", "G1 Z10 F600", "G90",
                               "G1 X5 Y295 F6000", "M104 S0", "M140 S0", "M107"])
        # a short Z axis: the lift is what is left above the 60 mm tower, or none
        self.assertIn("G1 Z5 F600", tp.propose_end(None, None, 70)[0])
        self.assertFalse(any(x.startswith("G1 Z") for x in tp.propose_end(None, None, 65)[0]))
        self.assertEqual(tp.propose_end({"name": "END_PRINT"}, None, None), (["END_PRINT"], []))

    def test_fill_and_purge_marker(self):
        self.assertEqual(tp.fill(["M109 S{nozzle}", " {purge_line} "], 220, 60, 0),
                         ["M109 S220", tp.MARK_PURGE])
        with self.assertRaises(tp.Refused):
            tp.fill(["G1 X1 {purge_line}"], 1, 1, 1)

    def test_lines_checked(self):
        self.assertEqual(tp.check_lines("PRINT_START  \n\n  G28\r\n", "start"),
                         ["PRINT_START", "G28"])
        for bad in (["G28\x07"], ["caf\u00e9"], ["X" * 201], ["G28"] * 31, [5], None):
            with self.assertRaises(tp.Refused):
                tp.check_lines(bad, "start")


class Bands(unittest.TestCase):
    TYPES = ("mzv", "zv", "ei")
    NOW = {"x": {"type": "mzv", "freq": 62.0, "damping": 0.08},
           "y": {"type": "ei", "freq": 50.0, "damping": 0.1}}

    def test_unequal_picks_last_one_repeats(self):
        bands, notes = tp.band_plan(
            [{"type": "mzv", "freq": 72.2}, {"type": "zv", "freq": 72.6},
             {"type": "ei", "freq": 105}],
            [{"type": "ei", "freq": 54.04, "damping": 0.07}], self.TYPES, self.NOW)
        self.assertEqual([b["name"] for b in bands], ["I", "II", "III"])
        self.assertEqual([b["x"]["type"] for b in bands], ["mzv", "zv", "ei"])
        self.assertEqual([(b["y"]["type"], b["y"]["freq"], b["y"]["repeat"]) for b in bands],
                         [("ei", 54.0, False), ("ei", 54.0, True), ("ei", 54.0, True)])
        self.assertEqual(len(notes), 1)
        self.assertIn("Y has 1 ticked row for 3 bands", notes[0])
        # a pick without its own damping takes the printer's, one with keeps its own
        self.assertEqual(bands[0]["x"]["damping"], 0.08)
        self.assertFalse(bands[0]["x"]["damping_from_run"])
        self.assertEqual(bands[0]["y"]["damping"], 0.07)
        self.assertTrue(bands[0]["y"]["damping_from_run"])

    def test_axis_without_picks_keeps_what_is_in_use(self):
        bands, notes = tp.band_plan([], [{"type": "zv", "freq": 60}], self.TYPES, self.NOW)
        self.assertEqual(len(bands), 1)
        self.assertEqual(bands[0]["x"], {"type": "mzv", "freq": 62.0, "damping": 0.08,
                                         "kept": True})
        self.assertIn("keeps the X shaper in use now", notes[0])
        bands, notes = tp.band_plan([{"type": "zv", "freq": 60}], None, self.TYPES,
                                    {"x": None, "y": None})
        self.assertIsNone(bands[0]["y"])
        self.assertIn("no shaper in use now", notes[0])

    def test_refusals(self):
        four = [{"type": "zv", "freq": 60}] * 4
        for x, y in ((four, []), ([], []), ([{"type": "smooth_ei", "freq": 60}], []),
                     ([{"type": "zv", "freq": 3}], []), ([{"type": "zv", "freq": "abc"}], []),
                     ([{"type": "zv", "freq": 60, "damping": 2}], []), (["zv"], [])):
            with self.assertRaises(tp.Refused):
                tp.band_plan(x, y, self.TYPES, self.NOW)

    def test_damping_above_what_the_firmware_takes_is_capped_and_said(self):
        """Stock Klipper refuses 3hump_ei above 0.2: such a line would stop
        the print at that band."""
        top = {"3hump_ei": 0.2, "ei": 0.4, "zv": 0.99}
        types = ("zv", "ei", "3hump_ei")
        bands, notes = tp.band_plan([{"type": "3hump_ei", "freq": 80, "damping": 0.25}], [],
                                    types, {}, top)
        self.assertEqual(bands[0]["x"]["damping"], 0.2)
        self.assertIn("X 3HUMP_EI: a damping ratio of 0.25 is more than this firmware "
                      "takes for that type (0.2)", notes[0])
        self.assertIn("DAMPING_RATIO_X=0.2000", tp.shaper_line(bands[0]))
        # also when the value comes from the printer's current setting
        bands, notes = tp.band_plan([{"type": "3hump_ei", "freq": 80}], [], types,
                                    {"x": {"type": "zv", "freq": 60, "damping": 0.35}}, top)
        self.assertEqual(bands[0]["x"]["damping"], 0.2)
        # within the limit, and on firmware without limits: as given
        bands, notes = tp.band_plan([{"type": "ei", "freq": 80, "damping": 0.25}], [],
                                    types, {}, top)
        self.assertEqual(bands[0]["x"]["damping"], 0.25)
        self.assertFalse(any("damping" in n for n in notes))
        bands, notes = tp.band_plan([{"type": "3hump_ei", "freq": 80, "damping": 0.25}], [],
                                    types, {}, {})
        self.assertEqual(bands[0]["x"]["damping"], 0.25)

    def test_picks_that_are_not_lists(self):
        with self.assertRaises(tp.Refused):
            tp.band_plan({"type": "zv"}, [], ("zv",), {})

    def test_shaper_lines(self):
        self.assertEqual(tp.shaper_off_line(),
                         "SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0")
        bands, _ = tp.band_plan([{"type": "MZV", "freq": 72.2, "damping": 0.09}],
                                [{"type": "ei", "freq": 54}], self.TYPES, self.NOW)
        self.assertEqual(
            tp.shaper_line(bands[0]),
            "SET_INPUT_SHAPER SHAPER_TYPE_X=mzv SHAPER_FREQ_X=72.2 DAMPING_RATIO_X=0.0900 "
            "SHAPER_TYPE_Y=ei SHAPER_FREQ_Y=54.0 DAMPING_RATIO_Y=0.1000")
        # an axis with nothing in use is switched off, never left as it was
        self.assertEqual(tp.shaper_line({"x": None, "y": bands[0]["y"]}),
                         "SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_TYPE_Y=ei "
                         "SHAPER_FREQ_Y=54.0 DAMPING_RATIO_Y=0.1000")
        self.assertEqual(tp.band_text(bands[0]), "X MZV 72.2 Hz, Y EI 54 Hz")

    def test_heights_and_default_accel(self):
        self.assertEqual(tp.band_heights(3), [[0.0, 6.0], [6.0, 24.0], [24.0, 42.0], [42.0, 60.0]])
        self.assertEqual(tp.band_heights(2)[-1], [33.0, 60.0])
        bands, _ = tp.band_plan([{"type": "zv", "freq": 60, "max_accel": 15340},
                                 {"type": "mzv", "freq": 60, "max_accel": 8275}],
                                [], self.TYPES, self.NOW)
        self.assertEqual(tp.default_accel(bands, 20000), 8200.0)
        self.assertEqual(tp.default_accel(bands, 5000), 5000.0)
        bands, _ = tp.band_plan([{"type": "zv", "freq": 60}], [], self.TYPES, self.NOW)
        self.assertIsNone(tp.default_accel(bands, 5000))


class Request(unittest.TestCase):
    def test_good_request(self):
        s = tp.check_request(request(), kinfo())
        self.assertEqual(len(s["bands"]), 2)
        self.assertEqual((s["nozzle_temp"], s["bed_temp"], s["fan"]), (250.0, 70.0, 50.0))
        self.assertEqual(s["line_width"], 0.45)
        self.assertEqual(s["layer_height"], 0.2)
        self.assertFalse(s["wants_chamber"])

    def refused(self, text, k=None, **kw):
        with self.assertRaises(tp.Refused) as c:
            tp.check_request(request(**kw), k or kinfo())
        self.assertIn(text, str(c.exception))

    def test_temperature_limits(self):
        # 0.44.1 (audit S3 C2): held 5 C below max_temp
        self.refused("above the extruder's max_temp of 285", nozzle_temp=290)
        self.refused("below min_extrude_temp", nozzle_temp=150)
        self.refused("must be above 0", nozzle_temp=0)
        self.refused("above the bed's max_temp of 115", bed_temp=120)
        self.refused("too close to the extruder's max_temp of 285", nozzle_temp=283)
        self.refused("cannot be below 0", bed_temp=-1)
        self.refused("percentage", fan=120)
        self.refused("not a number", nozzle_temp="hot")
        k = kinfo()
        k["limits"] = dict(k["limits"], bed_max=None)
        self.refused("no [heater_bed]", k=k)
        self.assertEqual(tp.check_request(request(bed_temp=0), k)["bed_temp"], 0.0)
        k["limits"] = dict(k["limits"], nozzle_max=None)
        self.refused("no max_temp for the extruder", k=k, bed_temp=0)

    def test_chamber_only_when_the_start_line_takes_it(self):
        s = tp.check_request(request(chamber_temp=999), kinfo())
        self.assertEqual(s["chamber_temp"], 0.0)
        line = ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle} CHAMBER={chamber}"]
        self.assertEqual(tp.check_request(request(start=line, chamber_temp=45),
                                          kinfo())["chamber_temp"], 45.0)
        self.refused("outside 0 to 100", start=line, chamber_temp=120)
        k = kinfo()
        k["limits"] = dict(k["limits"], chamber_max=60.0)
        self.refused("outside 0 to 55", k=k, start=line, chamber_temp=70)

    def test_speed_accel_sizes(self):
        self.refused("your max_accel", accel=10500)
        self.refused("your max_accel", accel=50)
        self.refused("max_velocity", speed=600)
        self.refused("nozzle diameter", nozzle=3)
        # 0.44.1 (audit S3 C5): nothing typed takes the config's value
        self.assertEqual(tp.check_request(request(nozzle=None), kinfo())["nozzle"], 0.4)
        self.refused("nozzle diameter", k=kinfo(nozzle=None), nozzle=None)
        self.refused("filament diameter", filament=0.5)
        self.refused("layer height", layer_height=0.4)
        self.refused("line width", line_width=1.0)
        self.refused("bed's X range", bed={"x": [0, 10], "y": [0, 300]})
        self.refused("bed size is missing", bed=None)
        # no acceleration given: the lowest max accel of the ticked rows
        self.assertEqual(tp.check_request(request(accel=None), kinfo())["accel"], 8200.0)

    def test_placeholders_motioncal_does_not_know_are_refused(self):
        """A slicer's own placeholder, or a slip, would reach the macro as
        text and the print would start cold."""
        for line in ("PRINT_START BED=[first_layer_bed_temperature] EXTRUDER={nozzle}",
                     "PRINT_START BED={bed} EXTRUDER={first_layer_temperature[0]}",
                     "PRINT_START BED={BED} EXTRUDER={NOZZLE}",
                     "PRINT_START BED={bed} EXTRUDER={nozzle_temp}",
                     "M104 S{x}", "PRINT_START BED={bed} EXTRUDER={nozzle} }"):
            with self.assertRaises(tp.Refused) as c:
                tp.check_request(request(start=[line]), kinfo())
            self.assertIn("{nozzle}, {bed} and {chamber}", str(c.exception))
        with self.assertRaises(tp.Refused) as c:
            tp.check_request(request(end=["PRINT_END T=[temperature]"]), kinfo())
        self.assertIn("a end line still holds [temperature]", str(c.exception))
        # a list of numbers, and a comment, are not placeholders
        tp.check_request(request(start=["PRINT_START BED={bed} EXTRUDER={nozzle}",
                                        "SET_GCODE_VARIABLE MACRO=A VARIABLE=b VALUE=[1,2]",
                                        "; my note {x}"]), kinfo())

    def test_only_a_run_id_gets_into_the_file(self):
        s = tp.check_request(request(run="x\nSET_KINEMATIC_POSITION Z=0\n; "), kinfo())
        self.assertEqual(s["run"], "")
        self.assertFalse(any("SET_KINEMATIC" in line or "\n" in line
                             for line in tp.header_lines(s)))
        s = tp.check_request(request(run="20270105-100003"), kinfo())
        self.assertIn("from run 20270105-100003", tp.header_lines(s)[0])
        # 0.40.2: the print has run on a real printer; the file no longer says otherwise
        self.assertFalse(any("REAL PRINTER" in line.upper() for line in tp.header_lines(s)))
        self.assertEqual(tp.check_request(request(run="caf\u00e9"), kinfo())["run"], "")

    def test_bed_must_be_inside_what_the_printer_can_reach(self):
        self.refused("reaches outside what the printer can move to",
                     bed={"x": [0, 600], "y": [0, 600]})
        self.refused("reaches outside", bed={"x": [-3000, -2800], "y": [0, 300]})
        tp.check_request(request(bed={"x": [20, 280], "y": [0, 300]}), kinfo())
        # no limits from Klipper (a delta without them): the typed bed is taken
        tp.check_request(request(bed={"x": [0, 600], "y": [0, 600]}), kinfo(bed_limit=None))

    def test_ticked_rows_must_be_readable(self):
        self.refused("not readable", picks=["zv"])
        self.refused("not readable", picks={"x": "zv", "y": []})

    def test_pressure_advance_that_stays_on_is_said(self):
        k = kinfo(pa_names=[], pa_left=["feeder uses the tanh pressure advance model, "
                                        "which MotionCal does not switch off"])
        s = tp.check_request(request(), k)
        self.assertTrue(any("Pressure advance stays ON" in n and "tanh" in n
                            for n in s["notes"]))
        head = "\n".join(tp.header_lines(s))
        self.assertIn("pressure advance stays ON (feeder uses the tanh", head)
        self.assertNotIn("pressure advance off", head)
        self.assertIn("pressure advance off for this print",
                      "\n".join(tp.header_lines(tp.check_request(request(), kinfo()))))

    def test_printer_states_that_stop_it(self):
        self.refused("a print is active", k=kinfo(printing=True))
        self.refused("custom", k=kinfo(restorable=False, restorable_why="a custom shaper"))
        self.refused("no [input_shaper]", k=kinfo(shaper=False))
        self.refused("start of the print is empty", start=[])

    def test_cold_start_is_pointed_out(self):
        s = tp.check_request(request(start=["PRINT_START"]), kinfo())
        self.assertTrue(any("start cold" in n for n in s["notes"]))
        s = tp.check_request(request(start=["M109 S240", "PRINT_START"]), kinfo())
        self.assertFalse(any("start cold" in n for n in s["notes"]))


class Options(unittest.TestCase):
    def test_what_the_generator_gets(self):
        k = kinfo()
        s = tp.check_request(request(), k)
        o = tp.gen_opts(s, k)
        self.assertEqual(o["bands"], 2)
        self.assertEqual(len(o["band_start"]), 3)
        self.assertEqual(o["fan"], 0.5)
        self.assertEqual((o["ref_height"], o["brim"], o["ticks"]), (6.0, 5.0, True))
        # for the generator's time estimate and its handling of a short Z axis
        self.assertEqual((o["accel"], o["corner_speed"], o["z_max"]), (8000.0, 5.0, 250.0))
        self.assertTrue(o["start"][0].startswith("; MotionCal"))
        self.assertIn("PRINT_START BED_TEMP=70 EXTRUDER_TEMP=250", o["start"])
        # 0.42.2: limits held down, then the object, then the start lines
        i = o["start"].index("PRINT_START BED_TEMP=70 EXTRUDER_TEMP=250")
        self.assertEqual(o["start"][i - 2:i], ["MOTIONCAL_TOWER_PREPARE", tp.MARK_DEFINE])
        i = o["start"].index("MOTIONCAL_TOWER_BEGIN ACCEL=8000")
        self.assertEqual(o["start"][i - 2:i], ["G90", "M83"])
        self.assertEqual(o["start"][-1], tp.MARK_OBJECT)
        # 0.44.1 (audit S3 C3): the object ends before the final lift
        self.assertEqual(o["object_end"], ["EXCLUDE_OBJECT_END NAME=" + tp.OBJECT_NAME])
        self.assertEqual(o["end"], ["MOTIONCAL_TOWER_END HOLD=1", "PRINT_END",
                                    "MOTIONCAL_TOWER_FINISH"])
        self.assertEqual(o["fan"], 0.5)                 # the material's fan, always
        # the reference band's "shaper off" starts with layer 2
        self.assertFalse(any("SET_INPUT_SHAPER" in x for x in o["band_start"][0]))
        self.assertEqual(o["after_first_layer"][0], tp.shaper_off_line())
        self.assertTrue(o["band_start"][1][0].startswith("SET_INPUT_SHAPER SHAPER_TYPE_X=mzv"))
        self.assertEqual(o["band_start"][2][1], "M117 Tower band II")
        # without [exclude_object] and [display_status]
        o = tp.gen_opts(s, kinfo(exclude_object=False, display_status=False))
        self.assertNotIn(tp.MARK_OBJECT, o["start"])
        self.assertNotIn(tp.MARK_DEFINE, o["start"])
        self.assertEqual(o["end"], ["MOTIONCAL_TOWER_END HOLD=1", "PRINT_END",
                                    "MOTIONCAL_TOWER_FINISH"])
        self.assertEqual(len(o["band_start"][1]), 1)

    def test_purge_line_placement(self):
        bed = {"x": [0, 300], "y": [0, 300]}
        lines, note = tp.purge_lines(bed, [85, 85], [215, 215], 0.4, 1.75)
        self.assertIn("front edge", note)
        self.assertIn("G1 X10 Y4 F6000", lines)
        move = [x for x in lines if " E" in x][0]
        self.assertTrue(move.startswith("G1 X90 Y4 E"))
        e = float(move.split("E")[1].split()[0])
        self.assertAlmostEqual(e, 80 * 0.6 * 0.3 / 2.4053, places=2)
        # no room in front (tower pushed forward): along the left edge
        lines, note = tp.purge_lines(bed, [85, 6], [215, 136], 0.4, 1.75)
        self.assertIn("left edge", note)
        # a 120 mm bed filled by the scaled tower: none
        lines, note = tp.purge_lines({"x": [0, 120], "y": [0, 120]}, [3, 3], [117, 117],
                                     0.4, 1.75)
        self.assertEqual(lines, [])
        self.assertIn("no room", note)

    def test_finish_puts_in_purge_and_object(self):
        k = kinfo()
        s = tp.check_request(request(start=["G28", "M109 S{nozzle}", "{purge_line}"]), k)
        o = tp.gen_opts(s, k)
        g = "\n".join(o["start"] + ["G1 X100 Y100 E1"] + o["object_end"]
                      + o["end"]) + "\n"
        out, notes = tp.finish_gcode(g, {"min_xy": [85, 85], "max_xy": [215, 215]}, s, k)
        self.assertNotIn(tp.MARK_PURGE, out)
        self.assertNotIn(tp.MARK_OBJECT, out)
        self.assertIn("EXCLUDE_OBJECT_DEFINE NAME=MotionCal_shaper_tower CENTER=150,150 "
                      "POLYGON=[[85,85],[215,85],[215,215],[85,215]]", out)
        self.assertIn("EXCLUDE_OBJECT_START NAME=MotionCal_shaper_tower", out)
        order = [out.index(x) for x in (
            "MOTIONCAL_TOWER_PREPARE", "EXCLUDE_OBJECT_DEFINE", "G28",
            "MOTIONCAL_TOWER_BEGIN", "EXCLUDE_OBJECT_START", "EXCLUDE_OBJECT_END")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(out.count("EXCLUDE_OBJECT_DEFINE"), 1)
        self.assertLess(out.index("G1 X10 Y4 F6000"), out.index("MOTIONCAL_TOWER_BEGIN"))
        self.assertIn("front edge", notes[0])
        # footprint unknown: no purge line, no object lines, the file still ends properly
        out, notes = tp.finish_gcode(g, {}, s, k)
        self.assertNotIn("EXCLUDE_OBJECT", out)
        self.assertNotIn("MOTIONCAL_OBJECT", out)
        self.assertIn("MOTIONCAL_TOWER_END", out)

    def test_footprint_outside_the_bed_is_refused(self):
        bed = {"x": [0, 120], "y": [0, 120]}
        tp.check_footprint({"min_xy": [2, 2], "max_xy": [118, 118]}, bed)
        with self.assertRaises(tp.Refused):
            tp.check_footprint({"min_xy": [-5, 2], "max_xy": [125, 118]}, bed)


# --------------------------------------------------------------- the way back
class Reactor:
    NEVER = 9e99

    def __init__(self):
        self.now, self.timers, self.callbacks = 100.0, [], []

    def monotonic(self):
        return self.now

    def register_timer(self, cb, when):
        t = [cb, when]
        self.timers.append(t)
        return t

    def unregister_timer(self, t):
        self.timers.remove(t)

    def register_callback(self, cb):
        self.callbacks.append(cb)

    def run(self, seconds=1.0):
        """Let time pass: timers that are due, then the callbacks they queued."""
        self.now += seconds
        for t in list(self.timers):
            if t in self.timers and t[1] <= self.now:
                t[1] = t[0](self.now)       # NEVER = asleep, but still registered
        cbs, self.callbacks = self.callbacks, []
        for cb in cbs:
            cb(self.now)


class Params:
    def __init__(self, st):
        self.st = st

    def get_status(self):
        if self.st["type"] == "custom":           # Kalico: coefficients, no frequency
            return {"shaper_type": "custom", "shaper_a": "0.4,0.4,0.2", "shaper_t": "0,0.01,0.02"}
        return {"shaper_type": self.st["type"], "shaper_freq": "%.3f" % self.st["freq"],
                "damping_ratio": "%.6f" % self.st["damping"]}


class Shaper:
    def __init__(self, axis, st):
        self.axis, self.params = axis, Params(st)

    def get_name(self):
        return "shaper_" + self.axis


class Motor:
    """An extruder motor as Klipper has it (extruder.py, ExtruderStepper):
    a name, the extruder it follows, its own pressure advance."""
    def __init__(self, name, follows, pa=0.042, st=0.03, model=None):
        self.name, self.motion_queue = name, follows
        self.pa, self.st, self.model = pa, st, model

    def get_status(self, eventtime):
        out = {"motion_queue": self.motion_queue, "smooth_time": self.st}
        if self.model:                              # Kalico's non-linear models
            out.update(pressure_advance_model=self.model, linear_advance=self.pa)
        else:
            out["pressure_advance"] = self.pa
        return out


class FakePrinter:
    """Just enough of a printer: the three commands change its state the way
    Klipper's do (source: input_shaper.py, extruder.py, toolhead.py).
    SET_PRESSURE_ADVANCE without EXTRUDER= acts on the ACTIVE extruder's own
    motor, as in Klipper, which is what must not be relied on."""
    def __init__(self, old_klipper=False):
        self.shaper = {"x": {"type": "mzv", "freq": 62.0, "damping": 0.08},
                       "y": {"type": "ei", "freq": 0.0, "damping": 0.1}}
        self.own = {"extruder": Motor("extruder", "extruder")}   # each [extruder]'s motor
        self.extra = {}                                           # [extruder_stepper x]
        self.active = "extruder"
        self.lim = {"max_accel": 9000.0}
        self.lim["max_accel_to_decel" if old_klipper else "minimum_cruise_ratio"] = (
            4500.0 if old_klipper else 0.5)
        self.state = "standby"
        self.handlers = {}
        self.fail = None
        self.reactor = Reactor()
        self.scripts = []

    @property
    def pa(self):
        m = self.own["extruder"]
        return {"pressure_advance": m.pa, "smooth_time": m.st}

    def motors(self):
        out = {m.name: m for m in self.own.values() if m is not None}
        out.update(self.extra)
        return out

    def register_event_handler(self, ev, cb):
        self.handlers.setdefault(ev, []).append(cb)

    def send_event(self, ev, *a):
        for cb in self.handlers.get(ev, []):
            cb(*a)

    def lookup_objects(self, module):
        assert module == "extruder_stepper"

        class Holder:
            def __init__(h, m):
                h.extruder_stepper = m
        return [("extruder_stepper " + n, Holder(m)) for n, m in self.extra.items()]

    def lookup_object(self, name, default=None):
        p = self
        if name == "input_shaper":
            class IS:
                def get_shapers(s):
                    return [Shaper(a, p.shaper[a]) for a in ("x", "y")]
            return IS()
        if name in p.own:
            class Ext:
                extruder_stepper = p.own[name]

                def get_name(e):
                    return name
            return Ext()
        if name == "toolhead":
            class TH:
                def get_status(s, t):
                    return dict(p.lim)

                def get_extruder(s):
                    return p.lookup_object(p.active)
            return TH()
        if name == "print_stats":
            class PS:
                def get_status(s, t):
                    return {"state": p.state}
            return PS()
        return default

    def run(self, cmd):
        self.scripts.append(cmd)
        w = cmd.split()
        if self.fail and (w[0] == self.fail or cmd.startswith(self.fail)):
            raise RuntimeError("refused")
        kv = dict(x.split("=", 1) for x in w[1:])
        if w[0] == "SET_INPUT_SHAPER":
            for a in ("x", "y"):
                A = a.upper()
                if "SHAPER_TYPE_" + A in kv:
                    self.shaper[a]["type"] = kv["SHAPER_TYPE_" + A]
                if "SHAPER_FREQ_" + A in kv:
                    self.shaper[a]["freq"] = float(kv["SHAPER_FREQ_" + A])
                if "DAMPING_RATIO_" + A in kv:
                    self.shaper[a]["damping"] = float(kv["DAMPING_RATIO_" + A])
        elif w[0] == "SET_PRESSURE_ADVANCE":
            if "EXTRUDER" in kv:
                m = self.motors().get(kv["EXTRUDER"])
                if m is None:
                    raise RuntimeError("The value '%s' is not valid for EXTRUDER" % kv["EXTRUDER"])
            else:
                m = self.own.get(self.active)
                if m is None:
                    raise RuntimeError("missing EXTRUDER")
            if m.model:
                raise RuntimeError("ADVANCE is not this model's")
            m.pa = float(kv["ADVANCE"])
            if "SMOOTH_TIME" in kv:
                m.st = float(kv["SMOOTH_TIME"])
        elif w[0] == "SET_VELOCITY_LIMIT":
            if "VELOCITY" in kv:
                self.lim["max_velocity"] = float(kv["VELOCITY"])
            if "ACCEL" in kv:
                self.lim["max_accel"] = float(kv["ACCEL"])
            if "MINIMUM_CRUISE_RATIO" in kv:
                self.lim["minimum_cruise_ratio"] = float(kv["MINIMUM_CRUISE_RATIO"])
            if "ACCEL_TO_DECEL" in kv:
                self.lim["max_accel_to_decel"] = float(kv["ACCEL_TO_DECEL"])


class Gcmd:
    def __init__(self, **kw):
        self.kw, self.said = kw, []

    def get_float(self, k, default=None, above=None):
        return float(self.kw[k]) if k in self.kw else default

    def get(self, k, default=None):
        return self.kw.get(k, default)

    def get_int(self, k, default=0):
        return int(self.kw.get(k, default))

    def respond_info(self, m):
        self.said.append(m)

    error = RuntimeError


def guard(old_klipper=False, printer=None):
    p = printer or FakePrinter(old_klipper)
    said = []

    class G:
        run_script = run_script_from_command = staticmethod(p.run)
        respond_info = staticmethod(said.append)

    class ML:
        printer, reactor, gcode = p, p.reactor, G()
        data_dir = tempfile.mkdtemp(prefix="mctower-")

        def _settings_now(self):
            return {"printer": {"max_accel": 10000.0}}

        def _shaper_types(self):
            return ({"zv", "mzv", "zvd", "ei", "2hump_ei", "3hump_ei"}, {"smooth_mzv"})
    g = tp.Guard(ML())
    return p, g, said


class OldFile(unittest.TestCase):
    """0.42.2: a file whose purge line could go to the corner is set aside."""
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="mctower-old-")
        self.path = os.path.join(self.d, tp.FILE_NAME)

    def put(self, *lines):
        with open(self.path, "w") as f:
            f.write("\n".join(lines) + "\n")

    def test_renamed_and_said(self):
        self.put("; MotionCal 0.42.1 shaper comparison tower, made 2026-12-24",
                 "PRINT_START BED=60", "MOTIONCAL_TOWER_BEGIN ACCEL=5000")
        with open(os.path.join(self.d, tp.PLAN_FILE), "w") as f:
            json.dump({"file": self.path, "notes": ["one"]}, f)
        text = tp.set_aside_old_file(self.d, self.d)
        self.assertIn("renamed to MotionCal_shaper_tower.gcode.old", text)
        self.assertFalse(os.path.exists(self.path))
        self.assertTrue(os.path.exists(self.path + ".old"))
        with open(os.path.join(self.d, tp.PLAN_FILE)) as f:
            self.assertEqual(json.load(f)["notes"], [text, "one"])
        self.assertIsNone(tp.set_aside_old_file(self.d, self.d))

    def test_left_alone(self):
        self.assertIsNone(tp.set_aside_old_file(None, self.d))
        self.assertIsNone(tp.set_aside_old_file(self.d, self.d))        # no file
        for lines in (
                ("; MotionCal 0.42.2 shaper comparison tower, made today",
                 "MOTIONCAL_TOWER_PREPARE", "PRINT_START", "MOTIONCAL_TOWER_BEGIN"),
                ("; made by a slicer", "PRINT_START", "G1 X1")):
            self.put(*lines)
            self.assertIsNone(tp.set_aside_old_file(self.d, self.d))
            self.assertTrue(os.path.exists(self.path))


class HeldWhileStarting(unittest.TestCase):
    """0.42.2: MOTIONCAL_TOWER_PREPARE, before the start lines."""
    def begin(self, v=1000.0, a=20000.0):
        p, g, said = guard()
        p.lim.update(max_velocity=v, max_accel=a)
        p.state = "printing"
        c = Gcmd()
        g.prepare(c)
        return p, g, said, c

    def limits(self, p):
        return p.lim["max_velocity"], p.lim["max_accel"]

    def test_held_down_then_the_test_then_back(self):
        p, g, said, c = self.begin()
        self.assertEqual(self.limits(p), (199.0, 2999.0))
        self.assertIn("held to about 200 mm/s and 3000 mm/s2", c.said[0])
        self.assertEqual(p.lim["minimum_cruise_ratio"], 0.5)    # left alone
        c = Gcmd(ACCEL=5000.0)
        g.begin(c)
        self.assertEqual(self.limits(p), (1000.0, 5000.0))
        self.assertIn("max_accel 20000", c.said[0])             # what is remembered
        self.assertNotIn("already on", c.said[0])
        g.end(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 20000.0))
        self.assertEqual(p.lim["minimum_cruise_ratio"], 0.5)
        self.assertEqual(p.reactor.timers, [])

    def test_a_slow_printer_is_not_made_faster(self):
        p, g, said, c = self.begin(v=150.0, a=1500.0)
        self.assertEqual(self.limits(p), (150.0, 1500.0))

    def test_limits_the_start_lines_set_themselves_count(self):
        p, g, said, c = self.begin()
        p.run("SET_VELOCITY_LIMIT ACCEL=8000")
        g.begin(Gcmd(ACCEL=5000.0))
        g.end(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 8000.0))

    def test_cancelled_failed_or_reset_before_the_test(self):
        for state in ("cancelled", "error", "standby"):
            p, g, said, c = self.begin()
            p.reactor.run()
            p.state = state
            p.reactor.run()
            p.reactor.run()
            self.assertEqual(self.limits(p), (1000.0, 20000.0), state)
            self.assertIsNone(g.pre)
            self.assertEqual(p.reactor.timers, [])
            self.assertFalse([s for s in p.scripts if "SHAPER" in s])

    def test_reset_event_puts_back(self):
        p, g, said, c = self.begin()
        p.send_event("virtual_sdcard:reset_file")
        p.reactor.run(0.1)
        self.assertEqual(self.limits(p), (1000.0, 20000.0))

    def test_begin_refused_gives_the_limits_back(self):
        p, g, said, c = self.begin()
        p.shaper["x"]["type"] = "custom"
        with self.assertRaises(RuntimeError):
            g.begin(Gcmd(ACCEL=5000.0))
        self.assertEqual(self.limits(p), (1000.0, 20000.0))
        self.assertEqual(p.reactor.timers, [])
        p, g, said, c = self.begin()
        p.fail = "SET_PRESSURE_ADVANCE EXTRUDER=extruder ADVANCE=0"
        with self.assertRaises(RuntimeError):
            g.begin(Gcmd(ACCEL=5000.0))
        self.assertEqual(self.limits(p), (1000.0, 20000.0))

    def test_twice_and_shutdown(self):
        p, g, said, c = self.begin()
        g.prepare(Gcmd())                       # the file started again
        g.begin(Gcmd(ACCEL=5000.0))
        g.end(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 20000.0))
        p, g, said, c = self.begin()
        p.send_event("klippy:shutdown")
        self.assertIsNone(g.pre)
        self.assertEqual(p.reactor.timers, [])

    def test_the_end_lines_are_held_too(self):
        p, g, said, c = self.begin()
        g.begin(Gcmd(ACCEL=5000.0))
        c = Gcmd(HOLD=1)
        g.end(c)
        self.assertEqual(self.limits(p), (199.0, 2999.0))
        self.assertIn("max_accel 20000", c.said[0])
        self.assertIn("while the end lines run", c.said[1])
        # an end macro that puts back what the start macro had read
        p.run("SET_VELOCITY_LIMIT VELOCITY=199 ACCEL=2999")
        g.finish(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 20000.0))
        self.assertEqual(p.reactor.timers, [])
        g.finish(Gcmd())                        # nothing held: nothing done
        self.assertEqual(self.limits(p), (1000.0, 20000.0))

    def test_the_print_ends_without_the_last_line(self):
        p, g, said, c = self.begin()
        g.begin(Gcmd(ACCEL=5000.0))
        g.end(Gcmd(HOLD=1))
        p.state = "complete"
        p.reactor.run()
        p.reactor.run()
        self.assertEqual(self.limits(p), (1000.0, 20000.0))

    def test_exactly_3000_asked_for_by_the_start_lines_is_theirs(self):
        p, g, said, c = self.begin()
        p.run("SET_VELOCITY_LIMIT ACCEL=3000")
        g.begin(Gcmd(ACCEL=5000.0))
        g.end(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 3000.0))

    def test_a_cancel_macros_passing_limit_is_not_kept(self):
        p, g, said, c = self.begin()
        p.reactor.run()
        p.run("SET_VELOCITY_LIMIT ACCEL=700")
        p.state = "cancelled"
        p.reactor.run()
        p.reactor.run()
        self.assertEqual(self.limits(p), (1000.0, 20000.0))

    def test_the_old_file_without_it_still_works(self):
        p, g, said = guard()
        p.lim.update(max_velocity=1000.0, max_accel=20000.0)
        g.begin(Gcmd(ACCEL=5000.0))
        g.end(Gcmd())
        self.assertEqual(self.limits(p), (1000.0, 20000.0))


def band(p):
    p.run("SET_INPUT_SHAPER SHAPER_FREQ_X=0 SHAPER_FREQ_Y=0")
    p.run("SET_INPUT_SHAPER SHAPER_TYPE_X=zv SHAPER_FREQ_X=72.6 DAMPING_RATIO_X=0.0900 "
          "SHAPER_TYPE_Y=mzv SHAPER_FREQ_Y=54.0 DAMPING_RATIO_Y=0.1000")


class WayBack(unittest.TestCase):
    BEFORE = ({"x": {"type": "mzv", "freq": 62.0, "damping": 0.08},
               "y": {"type": "ei", "freq": 0.0, "damping": 0.1}},
              {"pressure_advance": 0.042, "smooth_time": 0.03},
              {"max_accel": 9000.0, "minimum_cruise_ratio": 0.5})

    def same(self, p):
        self.assertEqual((p.shaper, p.pa, p.lim), self.BEFORE)

    def state(self, g):
        g.flush()
        return json.load(open(os.path.join(g.ml.data_dir, tp.STATE_FILE)))

    def test_begin_sets_what_the_test_needs(self):
        p, g, _ = guard()
        c = Gcmd(ACCEL=6000)
        g.begin(c)
        self.assertEqual(p.pa["pressure_advance"], 0.0)
        self.assertEqual(p.lim, {"max_accel": 6000.0, "minimum_cruise_ratio": 0.0})
        self.assertEqual(p.shaper, self.BEFORE[0])      # bands change it, not BEGIN
        self.assertIn("Remembered: X MZV 62 Hz, Y off, pressure advance 0.042 (extruder)",
                      c.said[0])
        self.assertIn("pressure advance 0 on extruder", c.said[0])
        # 0.40.2: the cruise ratio is named, what was remembered and what the print uses
        self.assertIn("max_accel 9000, minimum cruise ratio 0.5. For this print:", c.said[0])
        self.assertIn("acceleration 6000, minimum cruise ratio 0.", c.said[0])
        self.assertTrue(g.status()["active"])
        # the motor is always named: never "whichever extruder is active"
        self.assertIn("SET_PRESSURE_ADVANCE EXTRUDER=extruder ADVANCE=0", p.scripts)

    def test_end_puts_everything_back_and_reads_it_back(self):
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        band(p)
        c = Gcmd()
        g.end(c)
        self.same(p)
        self.assertIn("Back as they were (read back from the printer)", c.said[0])
        # 0.40.2: ... and the cruise ratio that was put back and read back is named
        self.assertIn("pressure advance 0.042 (extruder), max_accel 9000, "
                      "minimum cruise ratio 0.5.", c.said[0])
        self.assertFalse(g.status()["active"])
        self.assertEqual(p.reactor.timers, [])
        st = self.state(g)
        self.assertTrue(st["restored"])
        self.assertEqual(st["how"], "ended")
        # one command per axis, so one refusal cannot cost the other axis
        back = [x for x in p.scripts if x.startswith("SET_INPUT_SHAPER SHAPER_TYPE")][-2:]
        self.assertTrue("_X=" in back[0] and "_Y=" not in back[0])
        self.assertTrue("_Y=" in back[1] and "_X=" not in back[1])
        # END again: nothing to do, nothing sent
        n = len(p.scripts)
        c = Gcmd()
        g.end(c)
        self.assertEqual(len(p.scripts), n)
        self.assertIn("nothing to put back", c.said[0])

    def test_accel_above_max_accel_is_capped(self):
        p, g, _ = guard()
        c = Gcmd(ACCEL=50000)
        g.begin(c)
        self.assertEqual(p.lim["max_accel"], 10000.0)
        self.assertIn("above max_accel", c.said[0])

    def test_second_begin_keeps_the_first_memory(self):
        """The file run twice, or END lost: what is put back is still what
        was there before the FIRST begin, not the test's own settings."""
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        band(p)
        c = Gcmd(ACCEL=7000)
        g.begin(c)
        self.assertIn("already on", c.said[0])
        self.assertEqual(p.lim["max_accel"], 7000.0)
        g.end(Gcmd())
        self.same(p)

    # -- review finding 1: more than one extruder
    def test_pressure_advance_goes_back_to_the_motor_it_was_taken_from(self):
        """A tool changer: the print uses extruder1, the cancel macro selects
        extruder before the settings are put back. Both tools must end up
        with their own values."""
        p = FakePrinter()
        p.own["extruder1"] = Motor("extruder1", "extruder1", pa=0.06, st=0.02)
        p.active = "extruder1"
        p, g, said = guard(printer=p)
        g.begin(Gcmd(ACCEL=6000))
        self.assertEqual((p.own["extruder"].pa, p.own["extruder1"].pa), (0.042, 0.0))
        p.state = "printing"
        p.reactor.run()
        p.active = "extruder"               # the cancel macro's tool change
        p.state = "cancelled"
        p.reactor.run()
        self.assertEqual((p.own["extruder"].pa, p.own["extruder"].st), (0.042, 0.03))
        self.assertEqual((p.own["extruder1"].pa, p.own["extruder1"].st), (0.06, 0.02))
        self.assertIn("pressure advance 0.06 (extruder1)", said[-1])
        self.assertIn("Back as they were", said[-1])

    def test_read_back_looks_at_the_same_motor(self):
        """If the motor's value is not back, that is said, whatever the
        active extruder shows."""
        p = FakePrinter()
        p.own["extruder1"] = Motor("extruder1", "extruder1", pa=0.06, st=0.02)
        p.active = "extruder1"
        p, g, _ = guard(printer=p)
        g.begin(Gcmd(ACCEL=6000))
        p.active = "extruder"
        p.fail = "SET_PRESSURE_ADVANCE"
        c = Gcmd()
        g.end(c)
        self.assertIn("NOT everything is back", c.said[0])
        self.assertIn("pressure advance of extruder1 is 0, was 0.06", c.said[0])

    # -- review finding 3: the motor is an [extruder_stepper]
    def test_extruder_stepper_followers_are_switched_off_and_put_back(self):
        p = FakePrinter()
        p.own["extruder"] = None            # no motor in [extruder] itself
        p.extra["feeder"] = Motor("feeder", "extruder", pa=0.05, st=0.04)
        p.extra["other"] = Motor("other", "extruder1", pa=0.09)       # follows another tool
        p, g, _ = guard(printer=p)
        c = Gcmd(ACCEL=6000)
        g.begin(c)
        self.assertEqual((p.extra["feeder"].pa, p.extra["other"].pa), (0.0, 0.09))
        self.assertIn("pressure advance 0 on feeder", c.said[0])
        self.assertIn("SET_PRESSURE_ADVANCE EXTRUDER=feeder ADVANCE=0", p.scripts)
        g.end(Gcmd())
        self.assertEqual((p.extra["feeder"].pa, p.extra["feeder"].st), (0.05, 0.04))

    def test_stock_klipper_names_no_queue_for_an_extruders_own_motor(self):
        """Stock Klipper leaves motion_queue empty for the motor of an
        [extruder] section itself, so the motor is recognised the way
        Klipper does it: it runs from that extruder's move queue."""
        p = FakePrinter()
        queues = {"extruder": object(), "extruder1": object()}

        class Stepper:
            def __init__(s, q):
                s.q = q

            def get_trapq(s):
                return s.q
        p.own["extruder"] = Motor("extruder", None)
        p.own["extruder"].stepper = Stepper(queues["extruder"])
        p.own["extruder1"] = Motor("extruder1", None, pa=0.06, st=0.02)
        p.own["extruder1"].stepper = Stepper(queues["extruder1"])
        p.extra["belt"] = Motor("belt", "extruder1", pa=0.03)      # synced to tool 1
        p.extra["belt"].stepper = Stepper(queues["extruder1"])
        real = p.lookup_object

        def lookup(name, default=None):
            obj = real(name, default)
            if name in queues:
                obj.get_trapq = lambda: queues[name]
            return obj
        p.lookup_object = lookup
        p.active = "extruder1"
        active, pa, left = tp.pa_snapshot(p, 0.0)
        self.assertEqual((active, [x["name"] for x in pa], left),
                         ("extruder1", ["belt", "extruder1"], []))
        p.active = "extruder"
        self.assertEqual([x["name"] for x in tp.pa_snapshot(p, 0.0)[1]], ["extruder"])

    def test_two_motors_on_one_extruder(self):
        p = FakePrinter()
        p.extra["belt"] = Motor("belt", "extruder", pa=0.03)
        p, g, _ = guard(printer=p)
        g.begin(Gcmd(ACCEL=6000))
        self.assertEqual((p.own["extruder"].pa, p.extra["belt"].pa), (0.0, 0.0))
        g.end(Gcmd())
        self.assertEqual((p.own["extruder"].pa, p.extra["belt"].pa), (0.042, 0.03))

    def test_pressure_advance_that_cannot_be_switched_off_is_said_not_claimed(self):
        """Kalico's non-linear models: left alone, and every message says so."""
        p = FakePrinter()
        p.own["extruder"] = Motor("extruder", "extruder", pa=0.05, model="tanh")
        p, g, _ = guard(printer=p)
        c = Gcmd(ACCEL=6000)
        g.begin(c)
        self.assertFalse(any(x.startswith("SET_PRESSURE_ADVANCE") for x in p.scripts))
        self.assertIn("pressure advance not changed", c.said[0])
        self.assertIn("Pressure advance stays ON: extruder uses the tanh pressure advance "
                      "model", c.said[0])
        self.assertNotIn("pressure advance 0", c.said[0])
        self.assertIn("tanh", self.state(g)["pa_left"][0])
        c = Gcmd()
        g.end(c)
        self.assertIn("Pressure advance was left on during the print", c.said[0])
        self.assertEqual(p.own["extruder"].pa, 0.05)

    def test_no_motor_follows_the_extruder(self):
        p = FakePrinter()
        p.own["extruder"] = None
        p, g, _ = guard(printer=p)
        c = Gcmd(ACCEL=6000)
        g.begin(c)                          # must not fail with "missing EXTRUDER"
        self.assertIn("no extruder motor follows extruder", c.said[0])
        self.assertEqual(p.lim["max_accel"], 6000.0)
        g.end(Gcmd())
        self.assertEqual(p.lim, self.BEFORE[2])

    def test_a_failed_begin_is_undone_and_leaves_nothing_on(self):
        p, g, _ = guard()
        p.fail = "SET_VELOCITY_LIMIT ACCEL=6000"
        with self.assertRaises(RuntimeError) as c:
            g.begin(Gcmd(ACCEL=6000))
        self.assertIn("NOT started", str(c.exception))
        self.assertIn("was put back", str(c.exception))
        self.same(p)                        # pressure advance had been set to 0: back
        self.assertFalse(g.status()["active"])
        self.assertEqual(p.reactor.timers, [])
        self.assertEqual(self.state(g)["how"], "could not start")

    def test_the_watcher_is_there_before_the_first_command(self):
        p, g, _ = guard()
        seen = []
        real = p.run

        def run(cmd):
            seen.append(len(p.reactor.timers))
            real(cmd)
        g.gcode.run_script_from_command = run
        g.begin(Gcmd(ACCEL=6000))
        self.assertTrue(seen and all(n == 1 for n in seen))

    # -- review finding 2: a shaper that a plain command cannot put back
    def test_begin_refuses_a_shaper_it_could_not_put_back(self):
        for bad, word in (("custom", "'custom'"), ("mzv(n=5, t=1.0)", "'mzv(n=5, t=1.0)'"),
                          ("smoother", "'smoother'")):
            p, g, _ = guard()
            p.shaper["x"]["type"] = bad
            with self.assertRaises(RuntimeError) as c:
                g.begin(Gcmd(ACCEL=6000))
            self.assertIn("NOT started and nothing was changed", str(c.exception))
            self.assertIn("X axis uses the input shaper type " + word, str(c.exception))
            self.assertEqual(p.scripts, [])
            self.assertFalse(g.status()["active"])
            self.assertEqual(p.reactor.timers, [])
        # Kalico's smooth shapers are named types: fine
        p, g, _ = guard()
        p.shaper["x"]["type"] = "smooth_mzv"
        g.begin(Gcmd(ACCEL=6000))
        g.end(Gcmd())
        self.assertEqual(p.shaper["x"]["type"], "smooth_mzv")

    def test_one_refused_axis_does_not_cost_the_other(self):
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        band(p)
        p.fail = "SET_INPUT_SHAPER SHAPER_TYPE_X"
        c = Gcmd()
        g.end(c)
        self.assertIn("X input shaper is ZV 72.6 Hz, was MZV 62 Hz", c.said[0])
        self.assertNotIn("Y input shaper", c.said[0])
        self.assertEqual(p.shaper["y"], self.BEFORE[0]["y"])

    # -- review finding 4: a cancel in the first second
    def test_cancel_within_the_first_second(self):
        """Stock Klipper sends no event for a cancel: the print state seen at
        BEGIN must count, not only the watcher's first look a second later."""
        p, g, said = guard()
        p.state = "printing"
        g.begin(Gcmd(ACCEL=6000))
        p.state = "cancelled"               # 0.2 s later
        p.reactor.run()
        self.same(p)
        self.assertIn("the tower print was cancelled", said[-1])

    def cancel_by_state(self, state, how):
        p, g, said = guard()
        g.begin(Gcmd(ACCEL=6000))
        p.reactor.run()                 # standby: the print has not started
        self.assertTrue(g.status()["active"])
        p.state = "printing"
        p.reactor.run()
        band(p)
        p.state = "paused"
        p.reactor.run()
        self.assertTrue(g.status()["active"])
        p.state = state
        p.reactor.run()
        self.same(p)
        self.assertFalse(g.status()["active"])
        self.assertIn("the tower print " + how, said[-1])
        # the timer is taken out of the reactor, not left asleep in it
        self.assertEqual(p.reactor.timers, [])

    def test_cancelled_error_complete_reset_seen_in_print_stats(self):
        """Stock Klipper sends no event for these: MotionCal looks once a second."""
        for state, how in (("cancelled", "was cancelled"), ("error", "stopped with an error"),
                           ("complete", "ended"), ("standby", "was reset")):
            self.cancel_by_state(state, how)

    def test_events(self):
        for ev in ("virtual_sdcard:reset_file", "print_stats:cancelled_printing",
                   "print_stats:error_printing", "idle_timeout:idle"):
            p, g, said = guard()
            p.send_event(ev, 1.0)          # nothing on: nothing happens
            p.reactor.run(0.1)
            self.assertEqual(p.scripts, [])
            g.begin(Gcmd(ACCEL=6000))
            band(p)
            p.send_event(ev, 1.0)
            self.assertTrue(g.status()["active"])       # put back after the command, not inside it
            p.reactor.run(0.1)
            self.same(p)
            self.assertEqual(p.reactor.timers, [])
            p.send_event(ev, 1.0)          # twice: once is enough
            n = len(p.scripts)
            p.reactor.run(0.1)
            self.assertEqual(len(p.scripts), n)

    def test_idle_during_a_pause_waits(self):
        """A pause longer than the idle timeout: the print may be resumed, so
        nothing is put back yet; a cancel afterwards still is seen."""
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        p.state = "printing"
        p.reactor.run()
        band(p)
        p.state = "paused"
        p.send_event("idle_timeout:idle", 1.0)
        p.reactor.run()
        self.assertTrue(g.status()["active"])
        p.state = "cancelled"
        p.reactor.run()
        self.same(p)

    def test_shutdown_sends_nothing(self):
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        n = len(p.scripts)
        p.send_event("klippy:shutdown")
        self.assertEqual(len(p.scripts), n)
        self.assertFalse(g.status()["active"])
        self.assertEqual(p.reactor.timers, [])

    def test_a_refused_command_is_reported_not_hidden(self):
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        band(p)
        p.fail = "SET_INPUT_SHAPER"
        c = Gcmd()
        g.end(c)
        self.assertIn("NOT everything is back", c.said[0])
        self.assertIn("X input shaper is ZV 72.6 Hz, was MZV 62 Hz", c.said[0])
        self.assertEqual(p.pa, self.BEFORE[1])          # the rest was still put back
        self.assertFalse(self.state(g)["restored"])

    def test_old_klipper_without_cruise_ratio(self):
        p, g, _ = guard(old_klipper=True)
        c = Gcmd(ACCEL=6000)
        g.begin(c)
        self.assertEqual(p.lim, {"max_accel": 6000.0, "max_accel_to_decel": 6000.0})
        # no cruise ratio on this firmware: none is named; its older limit is
        self.assertNotIn("cruise ratio", c.said[0])
        self.assertIn("max_accel 9000, max_accel_to_decel 4500. For this print:", c.said[0])
        self.assertIn("acceleration 6000, max_accel_to_decel 6000.", c.said[0])
        c = Gcmd()
        g.end(c)
        self.assertEqual(p.lim, {"max_accel": 9000.0, "max_accel_to_decel": 4500.0})
        self.assertNotIn("cruise ratio", c.said[0])
        self.assertIn("max_accel 9000, max_accel_to_decel 4500.", c.said[0])

    def test_the_cruise_ratio_is_named_as_it_was(self):
        # 0.40.2. The first real print restored 0.25; the console did not show it.
        self.assertEqual(tp.limits_text({"limits": {"max_accel": 20000.0, "cruise_ratio": 0.25}}),
                         "max_accel 20000, minimum cruise ratio 0.25")
        self.assertEqual(tp.limits_text({"limits": {"max_accel": 20000.0, "cruise_ratio": 0.0}}),
                         "max_accel 20000, minimum cruise ratio 0")
        self.assertEqual(tp.limits_text({"limits": {"max_accel": 9000.0}}), "max_accel 9000")
        self.assertEqual(tp.limits_text({"limits": {"max_accel": 9000.0, "accel_to_decel": 4500.0}}),
                         "max_accel 9000, max_accel_to_decel 4500")

    def test_a_cruise_ratio_that_does_not_come_back_is_said(self):
        p, g, _ = guard()
        g.begin(Gcmd(ACCEL=6000))
        real = p.run

        def run(cmd):                  # the printer keeps the test's cruise ratio
            real(cmd)
            if cmd.startswith("SET_VELOCITY_LIMIT"):
                p.lim["minimum_cruise_ratio"] = 0.0
        g.gcode.run_script_from_command = run
        c = Gcmd()
        g.end(c)
        self.assertIn("NOT everything is back", c.said[0])
        self.assertIn("minimum_cruise_ratio is 0, was 0.5", c.said[0])
        self.assertNotIn("Back as they were", c.said[0])

    def test_restore_commands(self):
        saved = {"shaper": {"x": {"type": "mzv", "freq": 62.0, "damping": 0.08},
                            "y": {"type": "ei", "freq": 0.0, "damping": 0.1}},
                 "pa": [{"name": "extruder1", "advance": 0.042, "smooth_time": 0.03}],
                 "limits": {"max_accel": 9000.0, "cruise_ratio": 0.5}}
        self.assertEqual(tp.restore_cmds(saved), [
            "SET_INPUT_SHAPER SHAPER_TYPE_X=mzv SHAPER_FREQ_X=62.000 DAMPING_RATIO_X=0.080000",
            "SET_INPUT_SHAPER SHAPER_TYPE_Y=ei SHAPER_FREQ_Y=0.000 DAMPING_RATIO_Y=0.100000",
            "SET_PRESSURE_ADVANCE EXTRUDER=extruder1 ADVANCE=0.042000 SMOOTH_TIME=0.030000",
            "SET_VELOCITY_LIMIT ACCEL=9000.000 MINIMUM_CRUISE_RATIO=0.500000"])
        self.assertEqual(tp.begin_cmds(saved, 6000.0), [
            "SET_PRESSURE_ADVANCE EXTRUDER=extruder1 ADVANCE=0",
            "SET_VELOCITY_LIMIT ACCEL=6000.000 MINIMUM_CRUISE_RATIO=0"])
        # no extruder, no shaper: only what there is
        self.assertEqual(tp.restore_cmds({"shaper": {}, "pa": [],
                                          "limits": {"max_accel": 3000.0}}),
                         ["SET_VELOCITY_LIMIT ACCEL=3000.000"])

    def test_unrestorable(self):
        types = ("zv", "mzv", "smooth_mzv")
        ok = {"x": {"type": "MZV", "freq": 0.0}, "y": {"type": "smooth_mzv", "freq": 40.0}}
        self.assertEqual(tp.unrestorable(ok, types), "")
        self.assertIn("X and Y axis", tp.unrestorable(
            {"x": {"type": "custom"}, "y": {"type": "smoother"}}, types))


# --------------------------------------------------------------- service side
def fake_build(stl, opts):
    body = ["G1 X90 Y90 E1 F6000", "; MOTIONCAL band 0"] + opts["band_start"][0]
    body += ["; layer 2"] + opts.get("after_first_layer", [])
    for i in range(1, opts["bands"] + 1):
        body += ["; MOTIONCAL band %d" % i] + opts["band_start"][i] + ["G1 X210 Y210 E5"]
    g = "\n".join(opts["start"] + body + opts["end"]) + "\n"
    n = opts["bands"]
    each = 54.0 / n
    return {"gcode": g, "summary": {
        "size": [120.0, 120.0, 60.0], "scale": 1.0, "layers": 300,
        "band_z": [[0, 6]] + [[6 + i * each, 6 + (i + 1) * each] for i in range(n)],
        "filament_mm": 6100.0, "time_s": 1620.0, "min_xy": [85.0, 85.0],
        "max_xy": [215.0, 215.0], "ticks": [], "warnings": ["a warning from the generator"]}}


class Svc:
    def __init__(self, data):
        self.data_dir = data
        self.info = {"klipper_path": "/nowhere"}


class Service(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mctower-")
        self.data = os.path.join(self.tmp, "MotionCal")
        self.gcodes = os.path.join(self.tmp, "gcodes")
        os.makedirs(self.data)
        os.makedirs(self.gcodes)
        self.stl = os.path.join(self.tmp, "ringing_tower.stl")
        open(self.stl, "w").write("solid x\nendsolid x\n")
        self.k = kinfo(gcode_dir=self.gcodes)
        self.asked = []

    def call(self, method, path, body=None, query=None, build=fake_build):
        def ask(params):
            self.asked.append(params)
            return json.loads(json.dumps(self.k))
        return tp.service_handle(Svc(self.data), method, path, query or {}, body or {},
                                 ask=ask, build=build)

    def test_info_proposes_from_the_macros(self):
        i = self.call("GET", "/api/tower/info")
        self.assertEqual(i["start"]["lines"],
                         ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle} CHAMBER={chamber}"])
        self.assertEqual(i["end"]["lines"], ["PRINT_END"])
        self.assertFalse(i["start"]["confirmed"])
        self.assertTrue(i["chamber"])
        self.assertEqual([p["id"] for p in i["presets"]], ["pla", "petg", "abs"])
        self.assertEqual([(p["nozzle"], p["bed"]) for p in i["presets"]],
                         [(220, 60), (250, 70), (265, 100)])
        self.assertFalse(i["model"]["found"])
        self.assertEqual(i["problems"], [])
        self.assertTrue(i["gcode_dir_ok"])
        # 0.40.2: the tower has printed on a real printer; no label is handed out
        self.assertNotIn("label", i)
        self.assertFalse(hasattr(tp, "LABEL"))

    def test_info_names_what_blocks(self):
        self.k = kinfo(gcode_dir=None)
        self.assertTrue(any("[virtual_sdcard]" in p
                            for p in self.call("GET", "/api/tower/info")["problems"]))
        self.k = kinfo(gcode_dir=os.path.join(self.tmp, "missing"), printing=True)
        probs = self.call("GET", "/api/tower/info")["problems"]
        self.assertTrue(any("cannot write into the G-code folder" in p for p in probs))
        self.assertTrue(any("A print is active" in p for p in probs))

    def test_other_macros_are_passed_on_to_klipper(self):
        self.call("GET", "/api/tower/info", query={"start": ["MY_START"], "end": [""]})
        self.assertEqual(self.asked[-1], {"start": "MY_START"})

    def make(self, **kw):
        return self.call("POST", "/api/tower/make", request(stl=self.stl, **kw))

    def test_make_writes_the_file_and_keeps_the_plan(self):
        res = self.make()
        path = os.path.join(self.gcodes, tp.FILE_NAME)
        self.assertEqual(res["file"], path)
        g = open(path).read()
        self.assertEqual(res["bytes"], len(g.encode()))
        self.assertIn("PRINT_START BED_TEMP=70 EXTRUDER_TEMP=250", g)
        self.assertLess(g.index("MOTIONCAL_TOWER_BEGIN ACCEL=8000"), g.index("; MOTIONCAL band 1"))
        self.assertLess(g.index("MOTIONCAL_TOWER_END"), g.index("\nPRINT_END"))
        self.assertIn("EXCLUDE_OBJECT_DEFINE NAME=MotionCal_shaper_tower", g)
        self.assertEqual(g.count("SET_INPUT_SHAPER"), 3)     # off, band I, band II
        self.assertEqual(os.listdir(self.gcodes), [tp.FILE_NAME])      # no part file left
        plan = self.call("GET", "/api/tower/plan")["plan"]
        self.assertEqual([b["name"] for b in plan["bands"]], ["Reference", "I", "II"])
        self.assertEqual(plan["bands"][2]["y"]["repeat"], True)
        self.assertEqual(plan["bands"][1]["z"], [6, 33.0])
        self.assertIsNone(plan["printed"])
        self.assertIn("a warning from the generator", res["notes"])
        self.assertTrue(any("Y has 1 ticked row" in n for n in res["notes"]))
        # the confirmed lines are remembered, with the macro they belong to
        i = self.call("GET", "/api/tower/info")
        self.assertTrue(i["start"]["confirmed"])
        self.assertEqual(i["start"]["source"], "saved")
        self.assertEqual(i["start"]["lines"], ["PRINT_START BED_TEMP={bed} EXTRUDER_TEMP={nozzle}"])
        self.assertEqual(i["last"]["material"], "petg")
        self.assertEqual(i["model"], {"path": self.stl, "found": True, "source": "typed in"})
        # ... so the same lines need no tick the next time, changed ones do
        self.make(confirmed=False)
        with self.assertRaises(tp.Refused) as c:
            self.make(confirmed=False, start=["G28", "M109 S{nozzle}"])
        self.assertIn("Tick the box", str(c.exception))

    def test_a_changed_bed_is_offered_again_only_while_the_config_is_the_same(self):
        self.make()                                         # the config's own bed
        i = self.call("GET", "/api/tower/info")
        self.assertIsNone(i["bed_last"])
        self.make(bed={"x": [20, 280], "y": [0, 300]})      # made smaller by the user
        i = self.call("GET", "/api/tower/info")
        self.assertEqual(i["bed_last"], {"x": [20.0, 280.0], "y": [0.0, 300.0]})
        self.k = kinfo(gcode_dir=self.gcodes, bed={"x": [0.0, 250.0], "y": [0.0, 250.0]},
                       bed_limit={"x": [0.0, 250.0], "y": [0.0, 250.0]})
        i = self.call("GET", "/api/tower/info")             # position_max changed
        self.assertIsNone(i["bed_last"])
        self.assertEqual(i["bed"], {"x": [0.0, 250.0], "y": [0.0, 250.0]})

    def test_info_says_what_happens_to_pressure_advance(self):
        i = self.call("GET", "/api/tower/info")
        self.assertEqual(i["pa_words"], "pressure advance off for this print")
        self.assertEqual(i["notes"], [])
        self.k = kinfo(gcode_dir=self.gcodes, pa_names=[], pa_left=["feeder uses the tanh model"])
        i = self.call("GET", "/api/tower/info")
        self.assertIn("pressure advance stays ON (feeder uses the tanh model)", i["pa_words"])
        self.assertIn("Pressure advance cannot be switched off for this print", i["notes"][0])
        res = self.make()
        self.assertTrue(any("Pressure advance stays ON" in n for n in res["notes"]))
        self.assertIn("pressure advance stays ON", open(res["file"]).read())
        self.assertEqual(res["plan"]["pa_left"], ["feeder uses the tanh model"])

    def test_plain_start_in_the_file_lifts_before_heating(self):
        self.k = kinfo(gcode_dir=self.gcodes, start_macro=None, end_macro=None)
        i = self.call("GET", "/api/tower/info")
        self.assertEqual(i["start"]["lines"][:4], ["M140 S{bed}", "G28", "G90", "G1 Z10 F600"])
        res = self.call("POST", "/api/tower/make", request(
            stl=self.stl, start=i["start"]["lines"], end=i["end"]["lines"]))
        g = open(res["file"]).read()
        self.assertLess(g.index("G1 Z10 F600"), g.index("M190 S70"))
        self.assertLess(g.index("M190 S70"), g.index("M109 S250"))

    def test_first_time_needs_the_tick(self):
        with self.assertRaises(tp.Refused) as c:
            self.make(confirmed=False)
        self.assertIn("Tick the box", str(c.exception))
        self.assertEqual(os.listdir(self.gcodes), [])

    def test_changed_macro_asks_again(self):
        self.make()
        self.k = kinfo(gcode_dir=self.gcodes)
        self.k["start_macro"] = dict(self.k["start_macro"], hash="changed")
        i = self.call("GET", "/api/tower/info")
        self.assertFalse(i["start"]["confirmed"])
        self.assertIn("changed since you confirmed", i["start"]["notes"][0])

    def test_nothing_written_when_refused(self):
        for kw, text in ((dict(nozzle_temp=300), "max_temp"),
                         (dict(stl=os.path.join(self.tmp, "nope.stl")), "no file at"),
                         (dict(stl=self.gcodes + "/x.txt"), ".stl file")):
            with self.assertRaises(tp.Refused) as c:
                self.call("POST", "/api/tower/make", request(**dict(dict(stl=self.stl), **kw)))
            self.assertIn(text, str(c.exception))
        self.assertEqual(os.listdir(self.gcodes), [])
        self.assertIsNone(self.call("GET", "/api/tower/plan")["plan"])

    def test_model_not_found_asks_for_it(self):
        with self.assertRaises(tp.Refused) as c:
            self.call("POST", "/api/tower/make", request())
        self.assertIn("ringing_tower.stl was not found", str(c.exception))
        self.assertIn("Give its location", str(c.exception))
        # stored once, used from then on; an empty path goes back to Klipper's folder
        self.call("POST", "/api/tower/model", {"path": self.stl})
        self.call("POST", "/api/tower/make", request())
        self.call("POST", "/api/tower/model", {"path": ""})
        self.assertFalse(self.call("GET", "/api/tower/info")["model"]["found"])
        with self.assertRaises(tp.Refused):
            self.call("POST", "/api/tower/model", {"path": "/etc/passwd"})

    def test_generator_refusal_and_bad_output(self):
        from motioncal import tower

        def refuses(stl, opts):
            raise tower.TowerError("the bed is too small for the tower")
        with self.assertRaises(tp.Refused) as c:
            self.call("POST", "/api/tower/make", request(stl=self.stl), build=refuses)
        self.assertIn("too small", str(c.exception))

        def outside(stl, opts):
            r = fake_build(stl, opts)
            r["summary"]["max_xy"] = [330.0, 215.0]
            return r
        with self.assertRaises(tp.Refused) as c:
            self.call("POST", "/api/tower/make", request(stl=self.stl), build=outside)
        self.assertIn("outside the bed", str(c.exception))

        def headless(stl, opts):
            r = fake_build(stl, opts)
            r["gcode"] = r["gcode"].replace("MOTIONCAL_TOWER_END", "")
            return r
        with self.assertRaises(tp.Refused):
            self.call("POST", "/api/tower/make", request(stl=self.stl), build=headless)
        self.assertEqual(os.listdir(self.gcodes), [])

    def test_forget(self):
        self.make()
        self.assertEqual(self.call("POST", "/api/tower/forget", {"forget": 1}), {"plan": None})
        self.assertIsNone(self.call("GET", "/api/tower/plan")["plan"])
        self.assertTrue(os.path.exists(os.path.join(self.gcodes, tp.FILE_NAME)))   # the file stays
        with self.assertRaises(KeyError):
            self.call("GET", "/api/tower/nothing")

    def test_print_state_joins_the_plan(self):
        self.make()
        plan = tp.plan_load(self.data)
        tp._store(os.path.join(self.data, tp.STATE_FILE),
                  {"began": plan["made"] + 5, "ended": plan["made"] + 900,
                   "how": "was cancelled", "restored": True, "problems": []})
        p = tp.plan_load(self.data)["printed"]
        self.assertEqual((p["how"], p["restored"]), ("was cancelled", True))
        # a print from before this file was written does not count
        tp._store(os.path.join(self.data, tp.STATE_FILE), {"began": plan["made"] - 50})
        self.assertIsNone(tp.plan_load(self.data)["printed"])


class Doors(unittest.TestCase):
    """Who may use the service's tower endpoints (review finding 5): they
    write a print file, so a page of another site must not be able to."""
    def test_origin_must_be_this_machine(self):
        ok = tp.allowed_origin
        self.assertEqual(ok("http://192.0.2.77", "192.0.2.77:7150"), "http://192.0.2.77")
        self.assertEqual(ok("http://voron.local:81", "voron.local:7150"), "http://voron.local:81")
        self.assertEqual(ok("https://Printer", "printer:7150"), "https://Printer")
        self.assertEqual(ok("http://[fe80::1]:80", "[fe80::1]:7150"), "http://[fe80::1]:80")
        for origin, host in (("http://evil.example", "192.0.2.77:7150"),
                             ("http://192.0.2.77.evil.example", "192.0.2.77:7150"),
                             ("null", "192.0.2.77:7150"), ("", "192.0.2.77:7150"),
                             (None, "192.0.2.77:7150"), ("http://192.0.2.77", ""),
                             ("file:///home/x.html", "localhost:7150"),
                             ("http://192.0.2.78", "192.0.2.77:7150")):
            self.assertIsNone(ok(origin, host), (origin, host))

    def test_json_only(self):
        self.assertTrue(tp.is_json("application/json"))
        self.assertTrue(tp.is_json("Application/JSON; charset=utf-8"))
        for ct in ("text/plain", "application/x-www-form-urlencoded", "", None,
                   "multipart/form-data; boundary=x", "application/jsonp"):
            self.assertFalse(tp.is_json(ct))

    def test_body_must_be_an_object(self):
        for body in ([], "x", 5, None):
            with self.assertRaises(tp.Refused) as c:
                tp.service_handle(Svc(tempfile.mkdtemp()), "POST", "/api/tower/make", {}, body,
                                  ask=lambda p: kinfo(), build=fake_build)
            self.assertIn("JSON object", str(c.exception))


class OverHTTP(unittest.TestCase):
    """The same through the real service's HTTP handler."""
    @classmethod
    def setUpClass(cls):
        import socket
        import threading
        from motioncal import service
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        cls.port = sock.getsockname()[1]
        sock.close()
        cls.data = tempfile.mkdtemp(prefix="mctower-svc-")
        cls.svc = service.Service(cls.data, cls.port, "127.0.0.1")
        cls.httpd = cls.svc.serve()
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def ask(self, method, path, body=None, token=True, **headers):
        import http.client
        if token:
            # 0.44.0: the key the dashboard reads from service_port.json
            with open(os.path.join(self.data, "service_port.json")) as f:
                headers["X-MotionCal-Token"] = json.load(f)["token"]
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict((k.lower(), v) for k, v in r.getheaders()), data

    def host(self):
        return "127.0.0.1:%d" % self.port

    def test_other_endpoints_are_as_before(self):
        # 0.44.0: no "*" any more; a page of another site gets no ACAO header
        status, h, _ = self.ask("GET", "/api/health", Origin="http://evil.example")
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", h)
        status, h, _ = self.ask("OPTIONS", "/api/live/start", Origin="http://evil.example")
        self.assertEqual(status, 204)
        self.assertNotIn("access-control-allow-origin", h)
        status, h, _ = self.ask("POST", "/api/live/stop", body="{}",
                                **{"Content-Type": "text/plain"})
        self.assertEqual(status, 200)

    def test_the_dashboard_of_this_machine_may(self):
        origin = "http://127.0.0.1:8080"
        status, h, data = self.ask("GET", "/api/tower/plan", Origin=origin, Host=self.host())
        self.assertEqual((status, h["access-control-allow-origin"]), (200, origin))
        self.assertEqual(h["vary"], "Origin")
        self.assertIn("plan", json.loads(data))
        status, h, _ = self.ask("OPTIONS", "/api/tower/make", Origin=origin, Host=self.host(),
                                **{"Access-Control-Request-Method": "POST"})
        self.assertEqual((status, h["access-control-allow-origin"]), (204, origin))
        status, h, data = self.ask("POST", "/api/tower/forget", body="{}", Origin=origin,
                                   Host=self.host(), **{"Content-Type": "application/json"})
        self.assertEqual((status, json.loads(data)), (200, {"plan": None}))
        # no Origin at all (curl on the printer, the tests): allowed, no header needed
        status, h, _ = self.ask("GET", "/api/tower/plan")
        self.assertEqual(status, 200)
        self.assertNotIn("access-control-allow-origin", h)

    def test_without_the_key_it_is_refused(self):
        """0.44.0: every tower request and every POST needs the key."""
        origin = "http://127.0.0.1:8080"
        for method, path in (("GET", "/api/tower/plan"), ("POST", "/api/tower/forget"),
                             ("POST", "/api/live/stop")):
            status, _h, data = self.ask(method, path, body="{}" if method == "POST" else None,
                                        token=False, Origin=origin, Host=self.host(),
                                        **{"Content-Type": "application/json"})
            self.assertEqual(status, 403, (method, path))
            self.assertEqual(json.loads(data).get("token"), "bad")

    def test_a_page_of_another_site_may_not(self):
        evil = "http://evil.example"
        for method, path in (("GET", "/api/tower/plan"), ("GET", "/api/tower/info"),
                             ("POST", "/api/tower/make"), ("POST", "/api/tower/model")):
            status, h, data = self.ask(method, path, body="{}" if method == "POST" else None,
                                       Origin=evil, Host=self.host(),
                                       **{"Content-Type": "application/json"})
            self.assertEqual(status, 403, (method, path))
            self.assertNotIn("access-control-allow-origin", h)
        # its preflight gets no permission either
        status, h, _ = self.ask("OPTIONS", "/api/tower/make", Origin=evil, Host=self.host())
        self.assertNotIn("access-control-allow-origin", h)

    def test_a_form_or_plain_post_is_not_read(self):
        """The cross-site POST that needs no preflight: text/plain. It must
        not be parsed, whoever sends it."""
        os.makedirs(self.data, exist_ok=True)
        open(os.path.join(self.data, tp.PLAN_FILE), "w").write('{"made": 1, "bands": []}')
        for ct in ("text/plain", "application/x-www-form-urlencoded", ""):
            status, _h, data = self.ask("POST", "/api/tower/forget", body="{}",
                                        **{"Content-Type": ct})
            self.assertEqual(status, 415, ct)
            self.assertIn("application/json", json.loads(data)["error"])
        self.assertTrue(os.path.exists(os.path.join(self.data, tp.PLAN_FILE)))

    def test_a_body_that_is_not_an_object_is_a_clean_400(self):
        status, _h, data = self.ask("POST", "/api/tower/make", body="[]",
                                    **{"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("JSON object", json.loads(data)["error"])


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mctower-")

    def test_written_whole(self):
        p = tp.write_file(self.tmp, "G28\n")
        self.assertEqual(open(p).read(), "G28\n")
        tp.write_file(self.tmp, "G28\nG1 X1\n")          # again: replaced
        self.assertEqual(open(p).read(), "G28\nG1 X1\n")
        self.assertEqual(os.listdir(self.tmp), [tp.FILE_NAME])

    def test_refusals(self):
        for folder, text in ((None, "[virtual_sdcard]"), ("", "[virtual_sdcard]"),
                             (os.path.join(self.tmp, "nope"), "does not exist")):
            with self.assertRaises(tp.Refused) as c:
                tp.write_file(folder, "G28\n")
            self.assertIn(text, str(c.exception))
        # a link or a folder where the file should go is left alone
        other = os.path.join(self.tmp, "other.gcode")
        open(other, "w").write("keep")
        os.symlink(other, os.path.join(self.tmp, tp.FILE_NAME))
        with self.assertRaises(tp.Refused) as c:
            tp.write_file(self.tmp, "G28\n")
        self.assertIn("left it alone", str(c.exception))
        self.assertEqual(open(other).read(), "keep")

    @unittest.skipIf(os.geteuid() == 0, "root may write anywhere")
    def test_read_only_folder(self):
        os.chmod(self.tmp, stat.S_IRUSR | stat.S_IXUSR)
        try:
            with self.assertRaises(tp.Refused) as c:
                tp.write_file(self.tmp, "G28\n")
            self.assertIn("may not write", str(c.exception))
        finally:
            os.chmod(self.tmp, stat.S_IRWXU)

    def test_part_file_is_never_written_through_a_link(self):
        victim = os.path.join(self.tmp, "victim.txt")
        open(victim, "w").write("keep")
        part = os.path.join(self.tmp, "." + tp.FILE_NAME + ".part")
        os.symlink(victim, part)
        p = tp.write_file(self.tmp, "G28\n")
        self.assertEqual(open(victim).read(), "keep")
        self.assertFalse(os.path.islink(p))
        self.assertEqual(open(p).read(), "G28\n")
        self.assertFalse(os.path.lexists(part))

    def test_text_outside_ascii_cannot_leave_a_part_file(self):
        p = tp.write_file(self.tmp, "; caf\u00e9\nG28\n")
        self.assertEqual(open(p, "rb").read(), b"; caf?\nG28\n")
        self.assertEqual(os.listdir(self.tmp), [tp.FILE_NAME])

    def test_any_failure_removes_the_part_file(self):
        real = os.fsync

        def broken(fd):
            raise RuntimeError("not an OSError")
        os.fsync = broken
        try:
            with self.assertRaises(tp.Refused) as c:
                tp.write_file(self.tmp, "G28\n")
        finally:
            os.fsync = real
        self.assertIn("not an OSError", str(c.exception))
        self.assertEqual(os.listdir(self.tmp), [])

    def test_write_error_leaves_no_part_file(self):
        real = os.replace

        def broken(a, b):
            raise OSError(28, "No space left on device")
        os.replace = broken
        try:
            with self.assertRaises(tp.Refused) as c:
                tp.write_file(self.tmp, "G28\n")
        finally:
            os.replace = real
        self.assertIn("No space left", str(c.exception))
        self.assertEqual(os.listdir(self.tmp), [])


class Result(unittest.TestCase):
    PLAN = {"bands": [
        {"n": 0, "ref": True, "name": "Reference"},
        {"n": 1, "name": "I", "x": {"type": "mzv", "freq": 72.2, "damping": 0.09,
                                   "damping_from_run": True},
         "y": {"type": "ei", "freq": 54.0, "damping": 0.1, "damping_from_run": False}},
        {"n": 2, "name": "II", "x": {"type": "zv", "freq": 72.6, "damping": 0.09,
                                    "damping_from_run": True}, "y": None}]}

    def test_what_use_sends(self):
        """The arguments of MOTIONCAL_SHAPER_APPLY, the existing save path."""
        # the damping ratio the band was printed with always goes with it
        self.assertEqual(tp.result_picks(self.PLAN, 2, 1),
                         {"X_TYPE": "zv", "X_FREQ": "72.6", "X_DAMPING": "0.090",
                          "Y_TYPE": "ei", "Y_FREQ": "54.0", "Y_DAMPING": "0.100"})
        self.assertEqual(tp.result_picks(self.PLAN, "1", None),
                         {"X_TYPE": "mzv", "X_FREQ": "72.2", "X_DAMPING": "0.090"})

    def test_refusals(self):
        for x, y, text in ((0, None, "reference band"), (None, None, "choose a band"),
                           (3, None, "no band 3"), ("two", None, "1, 2 or 3"),
                           (None, 2, "no shaper in band II")):
            with self.assertRaises(tp.Refused) as c:
                tp.result_picks(self.PLAN, x, y)
            self.assertIn(text, str(c.exception))
        with self.assertRaises(tp.Refused):
            tp.result_picks(None, 1, 1)

    def test_a_damping_the_save_path_does_not_take_is_refused_not_dropped(self):
        plan = {"bands": [{"n": 0, "ref": True}, {"n": 1, "name": "I", "y": None, "x": {
            "type": "zv", "freq": 60.0, "damping": 0.35, "damping_from_run": False}}]}
        with self.assertRaises(tp.Refused) as c:
            tp.result_picks(plan, 1, None)
        self.assertIn("printed with a damping ratio of 0.35", str(c.exception))

    def test_console_command_goes_through_the_shaper_save_path(self):
        data = tempfile.mkdtemp(prefix="mctower-")
        tp._store(os.path.join(data, tp.PLAN_FILE), dict(self.PLAN, made=1.0))
        ran = []

        class ML:
            data_dir = data

            class gcode:
                run_script_from_command = staticmethod(ran.append)
        tp.use(ML(), Gcmd(X="2", Y="1"))
        self.assertEqual(ran, ["MOTIONCAL_SHAPER_APPLY QUEUE=1 X_DAMPING=0.090 X_FREQ=72.6 "
                               "X_TYPE=zv Y_DAMPING=0.100 Y_FREQ=54.0 Y_TYPE=ei"])
        tp.use(ML(), Gcmd(X="1", SAVE="1"))
        self.assertIn("SAVE=1", ran[-1])
        with self.assertRaises(RuntimeError):
            tp.use(ML(), Gcmd(X="0"))


class Bed(unittest.TestCase):
    def test_from_stepper_limits(self):
        bed, note, z, limit = tp.bed_from_config({
            "printer": {"kinematics": "corexy"},
            "stepper_x": {"position_max": 350.0, "position_min": 0.0},
            "stepper_y": {"position_max": 355.0, "position_min": -4.0},
            "stepper_z": {"position_max": 330.0}})
        self.assertEqual((bed, z), ({"x": [0.0, 350.0], "y": [0.0, 355.0]}, 330.0))
        # the limits are the stepper's own, the proposed bed starts at 0
        self.assertEqual(limit, {"x": [0.0, 350.0], "y": [-4.0, 355.0]})
        # origin in the middle of the bed
        bed, _, _, _ = tp.bed_from_config({
            "stepper_x": {"position_max": 110.0, "position_min": -110.0},
            "stepper_y": {"position_max": 110.0, "position_min": -110.0}})
        self.assertEqual(bed, {"x": [-110.0, 110.0], "y": [-110.0, 110.0]})

    def test_delta_gets_the_square_inside_its_print_radius(self):
        bed, note, _, limit = tp.bed_from_config({
            "printer": {"kinematics": "delta", "delta_radius": 140.0, "print_radius": 120.0},
            "stepper_a": {"position_endstop": 300}})
        self.assertEqual(bed, {"x": [-84.8, 84.8], "y": [-84.8, 84.8]})
        self.assertIn("square that fits inside the print radius of 120 mm", note)
        self.assertEqual(limit, {"x": [-120.0, 120.0], "y": [-120.0, 120.0]})
        # the square's corners are inside the circle
        self.assertLessEqual(math.hypot(84.8, 84.8), 120.0)

    def test_no_limits_says_so(self):
        bed, note, _, limit = tp.bed_from_config({"printer": {"kinematics": "polar"},
                                                  "stepper_bed": {}})
        self.assertIsNone(bed)
        self.assertIsNone(limit)
        self.assertIn("polar printer", note)
        self.assertIn("Type the area", note)


if __name__ == "__main__":
    unittest.main()
