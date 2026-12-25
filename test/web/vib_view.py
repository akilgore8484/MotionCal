"""0.41.0: the Vibrations tab after the rules for speeds to avoid changed.

Speeds to avoid now come from each measured direction's own curve, name
their direction, motor and motor speed, and never include the top speed of
a curve that is still rising (development notes 0.41.0, VIB). After the review of
0.41.0 (development notes 0.41.0, VIB2): the speeds to avoid and the quiet ranges
follow one yardstick, a small peak inside the quiet level is named as such,
the X/Y speed says "(not measured)", the out/back difference has a row, an
empty list of quiet ranges gives its reason, and a single narrow line of the
motor spectrum is called the strongest tone, not a resonance.

The test writes two runs into its own copy of the mock printer's data and
looks at what the page shows for them and for a stored older result:
  20270108-100000  the real recordings of 20261218-072517 (stock Klipper
                   CoreXY, phase correction off and on) analysed by this
                   version
  20270108-100001  test signals: energy rising smoothly to the top speed,
                   15 % scatter between passes, motor resonances at 120 Hz
                   (damping 0.03) and 150 Hz (damping 0.05)
  20270108-095959  the first of these with the fields that the review of
                   0.41.0 added taken out again: a result as 0.41.0 stored
                   it before that review (development notes 0.41.0, VIB2)
  20261218-072517  as stored by 0.6.0 (none of the new fields)
What the page says is compared with what the report's own wording gives for
the same result (motioncal/analysis/vibrations.py), so the two cannot drift.

  python3 test/web/vib_view.py PORT DATA_DIR [screenshot folder]
"""
import asyncio
import json
import os
import re
import shutil
import sys

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = (sys.argv[3] if len(sys.argv) > 3 else "") or os.environ.get("MC_SHOTS") or ""
URL = "http://127.0.0.1:%s/motioncal/" % PORT
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "tests"))
SRC, REAL, RISE, FIRST = "20261218-072517", "20270108-100000", "20270108-100001", "20270108-095959"


def write_runs():
    """The two runs, analysed by the code in this repository."""
    import numpy as np
    from motioncal import runs
    from motioncal.analysis import vibrations
    import test_vibrations as synth
    root = os.path.join(DATA, "runs")

    def fresh(rid):
        dst = os.path.join(root, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(os.path.join(dst, runs.RAW))
        meta = json.load(open(os.path.join(root, SRC, "meta.json")))
        meta["run_id"] = rid
        meta["tests"] = meta["done"] = ["vibrations"]
        return dst, meta

    def store(dst, meta, vib):
        runs.write_json(os.path.join(dst, "meta.json"), meta)
        runs.write_json(os.path.join(dst, "results.json"),
                        {"run_id": meta["run_id"], "analyzed": 0, "analysis_version": "0.41.0",
                         "errors": [], "vibrations": vib})
        shutil.rmtree(os.path.join(dst, runs.RAW))
        return json.load(open(os.path.join(dst, "results.json")))["vibrations"]

    dst, meta = fresh(REAL)
    raw = os.path.join(root, SRC, runs.RAW)
    for name in sorted(os.listdir(raw)):
        if name.startswith("vib_"):
            shutil.copy(os.path.join(raw, name), os.path.join(dst, runs.RAW, name))
    real = store(dst, meta, runs.analyze_vibrations(dst, meta))

    dst, meta = fresh(RISE)
    passes = synth.passes_for(np.random.default_rng(0), synth.rising, 0.15)
    rise = store(dst, meta, {"adxl345": {"single": vibrations.analyze("corexy", passes)}})

    # the same result without what the review added (rules, notes, ...)
    dst, meta = fresh(FIRST)
    first = json.loads(json.dumps(real))
    for v in first["adxl345"].values():
        for k in ("rules", "small_peaks", "travel_ratio", "quiet_level", "notes", "energy_above_by_speed"):
            v.pop(k)
        for e in v["avoid"]:
            for k in ("from", "to", "seen_at"):
                e.pop(k)
            for q in e["same_motor_speed"]:
                q.pop("measured")
    first = store(dst, meta, first)
    return real, rise, first


def flat(text):
    return " ".join(text.split())


async def main():
    from motioncal.analysis import vibrations as V
    import test_vibrations as synth
    fails = []

    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)

    real, rise, first = write_runs()
    old = json.load(open(os.path.join(DATA, "runs", SRC, "results.json")))["vibrations"]["adxl345"]
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
        # the MotionCal service is not running in this test: the page's check for it fails by design
        pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text
              and errs.append(m.text))
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=vib]")
        await pg.wait_for_timeout(1500)
        sel = pg.locator("#t-vib select").first

        async def card_text():
            return flat(await pg.locator("#t-vib .card").first.inner_text())

        # ---- the real recordings, phase correction on (the arm shown first)
        await sel.select_option(REAL)
        await pg.wait_for_timeout(1500)
        for arm in ("on", "off"):
            if arm == "off":
                await pg.locator("#t-vib .card button", has_text="phase correction off").first.click()
                await pg.wait_for_timeout(1200)
            v = real["adxl345"][arm]
            lo, hi = v["speeds"][0], v["speeds"][-1]
            t = await card_text()
            lines = [flat(x) for x in await pg.locator("#t-vib [data-vi-avoid] > div").all_inner_texts()]
            want = [V.avoid_text(e, lo, hi) for e in v["avoid"]]
            check(len(want) >= 4 and lines == want,
                  "real, %s: the %d speeds to avoid in the report's words (first: %s)" % (arm, len(want), lines[:1]))
            check(all(e["angles"] and e["motor_speeds"] for e in v["avoid"])
                  and all(("diagonal" in x and "motor" in x) for x in lines),
                  "real, %s: every one names its direction and motor" % arm)
            check(any("The same motor speed along X and Y:" in x for x in lines)
                  and any("above the tested range" in x for x in lines),
                  "real, %s: the X/Y speed of the same motor speed, or that it lies above the range" % arm)
            check("300 mm/s" not in " ".join(lines) and "Still rising" not in t,
                  "real, %s: the top speed is not listed and nothing is 'still rising'" % arm)
            check(await pg.locator("#t-vib [data-vi-onepass]").count() == (1 if v["one_pass"] else 0)
                  and V.one_pass_text(v) in t and "one pass only" not in t,
                  "real, %s: what is not clear in every pass is named, not counted (%s)" % (arm, V.one_pass_text(v) or "nothing"))
            check(not any(p["speed"] == 250. for p in v["one_pass"])
                  and any(e["speed"] == 250. and 45. in e["angles"] for e in v["avoid"]),
                  "real, %s: the hump at 250 mm/s on the 45° diagonal is a speed to avoid, not set aside" % arm)
            check("Pass-to-pass scatter %s" % V.scatter_text(v) in t, "real, %s: the scatter row (%s)" % (arm, V.scatter_text(v)))
            check("Out and back %s" % V.travel_text(v) in t, "real, %s: the out and back row (%s)" % (arm, V.travel_text(v)))
            quiet = flat(await pg.locator("#t-vib [data-vi-quiet]").inner_text())
            said = ", ".join("%g–%g mm/s" % (q["from"], q["to"]) for q in v["speed_ranges"]) or v["notes"]["ranges"]
            check(quiet == flat("Quiet speed ranges: %s %s" % (said, v["notes"].get("above_range", "")))
                  and quiet.count("Quiet speed ranges") == 1 and t.count("Quiet speed ranges") == 1,
                  "real, %s: %s" % (arm, quiet))
            check(synth.card_faults(v) == [], "real, %s: the list and the quiet ranges do not contradict each other %s"
                  % (arm, synth.card_faults(v) or ""))
            check("(not measured)" in " ".join(lines), "real, %s: the X/Y speed is marked as not measured" % arm)
            for m, prof in v["motor_profiles"].items():
                check("%s %s" % (V.motor_label(m, prof), V.motor_text(prof)) in t
                      and "strongest tone" in V.motor_label(m, prof) and "not a resonance" in V.motor_text(prof)
                      and "too narrow to measure," not in t,
                      "real, %s: %s reads '%s'" % (arm, V.motor_label(m, prof), V.motor_text(prof)))
            legend = flat(await pg.locator("#t-vib .card .legend").first.inner_text())
            other = "on" if arm == "off" else "off"
            check("45° (motor B, stepper_x)" in legend and "135° (motor A, stepper_y)" in legend      # 0.44.0 (finding 41)
                  and "45°, phase correction %s" % other in legend and "135°, phase correction %s" % other in legend,
                  "real, %s: one line per measured direction, the other arm dashed: %s" % (arm, legend))
            marks = await pg.locator("#t-vib .card .chartbox:has(.legend)").first.locator("svg line[stroke-dasharray='4 4']").count()
            check(marks == len(v["avoid"]) and "the dashed vertical lines are the speeds to avoid" in t,
                  "real, %s: %d dashed lines mark the speeds to avoid" % (arm, marks))
            check(await pg.locator("#t-vib [data-vi-old]").count() == 0, "real, %s: no 'earlier rules' line" % arm)
            check("undefined" not in t and "NaN" not in t and "null" not in t, "real, %s: no stray text" % arm)
            if SHOTS and arm == "on":
                await pg.locator("#t-vib .card").first.screenshot(path="%s/vib-real.png" % SHOTS)
        v = real["adxl345"]
        check([e["speed"] for e in v["off"]["avoid"]] == [120., 130., 200., 220., 250.]
              and [(q["from"], q["to"]) for q in v["off"]["speed_ranges"]] == [(180., 190.)]
              and [e["speed"] for e in v["on"]["avoid"]] == [110., 130., 220., 250.] and [(q["from"], q["to"]) for q in v["on"]["speed_ranges"]] == [(150., 170.)],
              "real: the speeds and ranges of both arms as in development notes 0.41.0, VIB2")

        # ---- the help on the card
        await pg.locator("#t-vib .card h2 .hbtn").first.click()
        await pg.wait_for_timeout(300)
        h = flat(await pg.locator("#t-vib .card .helpbox").first.inner_text())
        check("One yardstick." in h and "quiet level" in h and "30 % of its span" in h and "at least 1.5 times" in h
              and "4 times the pass-to-pass scatter" in h and "5 times the scatter" in h
              and "MotionCal's own choice" in h and "nothing is smoothed" in h,
              "help: the quiet level and the rule for peaks with their limits")
        check("Speeds to avoid are the peaks above the quiet level" in h and "Small peaks" in h
              and "A broad rough stretch" in h and "not in the list" in h,
              "help: speeds to avoid, small peaks, and where a broad rough stretch shows")
        check("Still rising." in h and "Raise the end speed" in h and "Not clear in every pass." in h
              and "one pass only" not in h and "Out and back." in h and "three quarters" in h
              and "computed from the motors' profiles, not measured" in h
              and "worst measured direction" in h and "What this cannot tell." in h,
              "help: still rising, not clear in every pass, out and back, what is computed, what it cannot tell")
        check("(not measured)" in h and "strongest tone" in h and "a second sensor" in h
              and "above the counted frequency range" in h and "the card gives the reason" in h
              and "It is the test's own noise" not in h,
              "help: not measured, the motor row, the counted range, the reason for no range")
        check("1.41 times" in h and "CoreXY" in h, "help: why a diagonal peak shows 1.41 times faster along X and Y")
        await pg.locator("#t-vib .card .helpbox .hx").first.click()

        # ---- test signals: rising to the top speed
        await sel.select_option(RISE)
        await pg.wait_for_timeout(1500)
        v = rise["adxl345"]["single"]
        t = await card_text()
        check(v["avoid"] == [] and flat(await pg.locator("#t-vib [data-vi-avoid]").inner_text()) == "none found",
              "rising: nothing to avoid")
        check(V.rising_text(v) and V.rising_text(v)[0] in t
              and "Still rising at the top of the tested range (300 mm/s)" in t and "test higher to see where it peaks" in t,
              "rising: 'still rising at the top of the tested range (300 mm/s)' with what to do")
        check(await pg.locator("#t-vib .card .chartbox:has(.legend)").first.locator("svg line[stroke-dasharray='4 4']").count() == 0
              and "dashed vertical lines" not in t, "rising: no line drawn at a speed")
        a, bm = v["motor_profiles"]["a"], v["motor_profiles"]["b"]
        check("Motor B (stepper_x) resonance %s" % V.motor_text(a) in t and "Motor A (stepper_y) resonance %s" % V.motor_text(bm) in t
              and abs(a["damping"] - 0.03) < 0.0075 and abs(a["resonance_hz"] - 120) < 1.5
              and abs(bm["damping"] - 0.05) < 0.0125 and abs(bm["resonance_hz"] - 150) < 1.5,
              "rising: motor resonances with damping (%s; %s)" % (V.motor_text(a), V.motor_text(bm)))
        check("undefined" not in t and "NaN" not in t and "null" not in t, "rising: no stray text")
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("setTheme('%s')" % theme)
            await pg.wait_for_timeout(700)
            t = await card_text()
            check("Still rising at the top of the tested range (300 mm/s)" in t
                  and await pg.locator("#t-vib .card .chartbox svg path").count() >= 3,
                  "%s: the card and its charts are drawn" % theme)
            if SHOTS:
                await pg.locator("#t-vib .card").first.screenshot(path="%s/vib-rising-%s.png" % (SHOTS, theme))
        await pg.evaluate("setTheme('instrument')")
        await pg.wait_for_timeout(700)

        # ---- a result stored by an earlier version: as before, with one line saying so
        await sel.select_option(SRC)
        await pg.wait_for_timeout(1500)
        v = old["on"]
        t = await card_text()
        check("Speeds to avoid " + (", ".join("%g mm/s" % e["speed"] for e in v["avoid"]) or "none") in t
              and await pg.locator("#t-vib [data-vi-avoid]").count() == 0
              and await pg.locator("#t-vib [data-vi-rising]").count() == 0,
              "old result: speeds to avoid as stored, none of the new rows")
        check("Pass-to-pass scatter" not in t and "too narrow" not in t and "Hz, damping" in t,
              "old result: motor resonance as stored, no scatter row")
        legend = flat(await pg.locator("#t-vib .card .legend").first.inner_text())
        check("motor A" not in legend and "energy" in legend, "old result: the chart it always had (%s)" % legend)
        note = flat(await pg.locator("#t-vib [data-vi-old]").first.inner_text()) if await pg.locator("#t-vib [data-vi-old]").count() else ""
        check("Worked out by MotionCal 0.40.3 or earlier" in note and "MOTIONCAL_ANALYZE RUN=%s" % SRC in note,
              "old result: one line says it follows the earlier rules and how to redo it")
        check("undefined" not in t and "NaN" not in t and "null" not in t, "old result: no stray text")
        if SHOTS:
            await pg.locator("#t-vib .card").first.screenshot(path="%s/vib-old.png" % SHOTS)

        # ---- a result as 0.41.0 stored it before its review: shown with what it has
        await sel.select_option(FIRST)
        await pg.wait_for_timeout(1500)
        v = first["adxl345"]["on"]
        t = await card_text()
        lines = [flat(x) for x in await pg.locator("#t-vib [data-vi-avoid] > div").all_inner_texts()]
        check(lines == [V.avoid_text(e, 100., 300.) for e in v["avoid"]] and "(not measured)" not in t and "Rough from" not in t,
              "first 0.41.0 result: its speeds to avoid, without what it does not know")
        check(await pg.locator("#t-vib [data-vi-quiet]").count() == 0 and re.search(r"Quiet speed ranges 150\W170 mm/s", t)
              and "Out and back" not in t and "Pass-to-pass scatter %s" % V.scatter_text(v) in t
              and await pg.locator("#t-vib [data-vi-old]").count() == 0,
              "first 0.41.0 result: quiet ranges in the table as before, no out and back row")
        check("undefined" not in t and "NaN" not in t and "null" not in t, "first 0.41.0 result: no stray text")

        # ---- compare with an older run as "before": new against old
        await sel.select_option(RISE)
        await pg.wait_for_timeout(1200)
        await pg.locator("#t-vib select").nth(1).select_option(SRC)
        await pg.wait_for_timeout(1500)
        t = await card_text()
        legend = flat(await pg.locator("#t-vib .card .legend").first.inner_text())
        check("45°, before (%s)" % SRC in legend and "Change against before (%s)" % SRC in t
              and "undefined" not in t and "NaN" not in t, "new result against an old one as 'before': %s" % legend)

        # ---- the page's own wording helpers on shapes the two runs do not have
        many = await pg.evaluate("""() => {
          const v = {speeds: [100, 110, 120], kinematics: "corexy", energy_vs_speed: [1, 1, 1],
            measured: {"0.0": [1, 2, 1], "22.5": [1, 1, 1], "45.0": [2, 1, 1], "67.5": [1, 1, 1], "90.0": [1, 1, 3]}};
          return {many: viSeries(v, null, "").map(s => s.name + ":" + s.y.join(",")),
            cart: viSeries({speeds: [1, 2], kinematics: "cartesian", measured: {"0.0": [1, 2], "90.0": [2, 1]}}, null, "").map(s => s.name),
            xy: viAvoidLine({speed: 250, angles: [0], ratio: 3, motor_speeds: {a: 250, b: 250},
              same_motor_speed: [{angles: [45, 135], speed: 176.8, in_range: true, seen: true}, {angles: [90], speed: 250, in_range: true, seen: false}]}, 100, 300),
            low: viAvoidLine({speed: 120, angles: [90], ratio: 2, motor_speeds: {y: 120},
              same_motor_speed: [{angles: [45, 135], speed: 84.9, in_range: false, seen: false}]}, 100, 300),
            bare: viAvoidLine({speed: 270, energy: 1, x_median: 1.7}, 100, 300),
            width: viMotorText({resonance_hz: 98.5, damping: null, too_narrow: false}),
            tone: viMotorText({resonance_hz: 424.3, damping: null, too_narrow: true, peak_speed: 120, peak_speed_share: 0.94}),
            both: viRising({rising: {top: {speed: 300, angles: [45]}, bottom: {speed: 100, angles: [45, 135]}}}),
            rough: viAvoidLine({speed: 180, angles: [45], ratio: 4.04, motor_speeds: {a: 254.6}, from: 180, to: 200,
              same_motor_speed: [{angles: [0, 90], speed: 254.6, in_range: true, seen: false, measured: true}],
              seen_at: [{angle: 22.5, speed: 190}, {angle: 67.5, speed: 200}]}, 100, 300),
            nomeas: viAvoidLine({speed: 180, angles: [45], ratio: 2, motor_speeds: {a: 254.6}, from: 180, to: 180, seen_at: [],
              same_motor_speed: [{angles: [0, 90], speed: 254.6, in_range: true, seen: false, measured: false}]}, 100, 300),
            small: viSmall({small_peaks: [{speed: 60, angles: [45, 135], ratio: 1.75}, {speed: 130, angles: [45], ratio: 1.8}]}),
            nosmall: viSmall({}),
            scatter: [viScatter({scatter: 0.0604}), viScatter({scatter: null, scatter_assumed: true}), viScatter({})],
            travel: [viTravel({travel_ratio: {"45.0": 0.9021, "135.0": 0.9222}}), viTravel({travel_ratio: {"45.0": 1.186, "135.0": null}}),
              viTravel({travel_ratio: {"45.0": null, "135.0": null}}), viTravel({}),
              viTravel({travel_ratio: {"0.0": 0.8, "22.5": 0.9, "45.0": 1.1, "67.5": 0.85, "90.0": 0.95, "112.5": null}}),
              viTravel({travel_ratio: {"0.0": 1.25, "45.0": null, "90.0": null}})],
            label: [viMotorLabel("a", {too_narrow: true}), viMotorLabel("b", {too_narrow: false}), viMotorLabel("x", {})],
            narrow: viMotorText({resonance_hz: 184.2, damping: null, too_narrow: true, peak_speed: 260, peak_speed_share: 0.3}),
            html: viAvoidHtml({speeds: [100, 200], avoid: [], rising: {}, one_pass: [], small_peaks: [{speed: 60, angles: [45], ratio: 2}],
              speed_ranges: [], notes: {ranges: "None: for a reason.", above_range: "150 mm/s is not called quiet.", passes: "No speed has two usable passes."}})}}""")
        check(many["many"] == ["worst measured direction:2,2,3"], "more than four directions: the worst of them at each speed")
        check(many["cart"] == ["0° (motor X)", "90° (motor Y)"], "another kinematics: the motors are named X and Y")
        strip = lambda s: flat(re.sub(r"<[^>]+>", "", s))
        e = {"speed": 250., "angles": [0.], "ratio": 3., "motor_speeds": {"a": 250., "b": 250.},
             "same_motor_speed": [{"angles": [45., 135.], "speed": 176.8, "in_range": True, "seen": True},
                                  {"angles": [90.], "speed": 250., "in_range": True, "seen": False}]}
        check(strip(many["xy"]) == V.avoid_text(e, 100., 300.) and "(seen there too)" in many["xy"],
              "a peak along X: %s" % strip(many["xy"]))
        e = {"speed": 120., "angles": [90.], "ratio": 2., "motor_speeds": {"y": 120.},
             "same_motor_speed": [{"angles": [45., 135.], "speed": 84.9, "in_range": False, "seen": False}]}
        check(strip(many["low"]) == V.avoid_text(e, 100., 300.) and "below the tested range" in many["low"],
              "the same motor speed below the tested range: %s" % strip(many["low"]))
        check(strip(many["bare"]) == "270 mm/s", "an entry with a speed only is just the speed")
        check(many["width"] == V.motor_text({"resonance_hz": 98.5, "damping": None, "too_narrow": False})
              and many["tone"] == "424.3 Hz, from 120 mm/s (a tone at one speed, not a resonance: no damping)"
              and many["tone"] == V.motor_text({"resonance_hz": 424.3, "damping": None, "too_narrow": True,
                                                "peak_speed": 120., "peak_speed_share": 0.94}),
              "motor resonance wording matches the report's (%s; %s)" % (many["width"], many["tone"]))
        e = {"speed": 180., "angles": [45.], "ratio": 4.04, "motor_speeds": {"a": 254.6}, "from": 180., "to": 200.,
             "same_motor_speed": [{"angles": [0., 90.], "speed": 254.6, "in_range": True, "seen": False, "measured": True}],
             "seen_at": [{"angle": 22.5, "speed": 190.}, {"angle": 67.5, "speed": 200.}]}
        check(strip(many["rough"]) == V.avoid_text(e, 100., 300.) and "Rough from 180 to 200 mm/s." in many["rough"]
              and "(measured: no peak there)" in many["rough"] and "Seen again at 22.5° and 67.5°, at the same motor speed." in many["rough"],
              "a rough stretch, a measured direction without a peak, seen again elsewhere: %s" % strip(many["rough"]))
        e = dict(e, ratio=2., to=180., seen_at=[], same_motor_speed=[dict(e["same_motor_speed"][0], measured=False)])
        check(strip(many["nomeas"]) == V.avoid_text(e, 100., 300.) and "255 mm/s (not measured)." in many["nomeas"],
              "the same motor speed in a direction that was not measured: %s" % strip(many["nomeas"]))
        sp = {"small_peaks": [{"speed": 60., "angles": [45., 135.], "ratio": 1.75}, {"speed": 130., "angles": [45.], "ratio": 1.8}]}
        check(many["small"] == V.small_text(sp) and many["small"].startswith("Small peaks inside the quiet level, not speeds to avoid: 60 mm/s")
              and many["nosmall"] == "", "small peaks: %s" % many["small"])
        check(many["scatter"] == [V.scatter_text({"scatter": 0.0604}), V.scatter_text({"scatter": None, "scatter_assumed": True}), ""]
              and many["scatter"][1] == "15 % assumed (no speed has two passes)", "scatter wording: %s" % many["scatter"])
        tr = [{"travel_ratio": {"45.0": 0.9021, "135.0": 0.9222}}, {"travel_ratio": {"45.0": 1.186, "135.0": None}},
              {"travel_ratio": {"45.0": None, "135.0": None}}, {},
              {"travel_ratio": {"0.0": 0.8, "22.5": 0.9, "45.0": 1.1, "67.5": 0.85, "90.0": 0.95, "112.5": None}},
              {"travel_ratio": {"0.0": 1.25, "45.0": None, "90.0": None}}]
        check(many["travel"] == [V.travel_text(x) for x in tr] and many["travel"][2] == "no steady difference" and many["travel"][3] == "",
              "out and back wording: %s" % many["travel"])
        check(many["label"] == ["Motor B (stepper_x) strongest tone", "Motor A (stepper_y) resonance", "Motor X resonance"]
              and many["narrow"] == V.motor_text({"resonance_hz": 184.2, "damping": None, "too_narrow": True,
                                                  "peak_speed": 260., "peak_speed_share": 0.3}),
              "motor row label and a narrow tone from no single speed: %s; %s" % (many["label"], many["narrow"]))
        hh = strip(many["html"])
        check("none found" in hh and "No speed has two usable passes." in hh and "Small peaks inside the quiet level" in hh
              and "Quiet speed ranges: None: for a reason." in hh and "150 mm/s is not called quiet." in hh and "undefined" not in hh,
              "the block with single passes, a small peak, no range and its reason: %s" % hh)
        check(many["both"] == V.rising_text({"rising": {"top": {"speed": 300., "angles": [45.]},
                                                        "bottom": {"speed": 100., "angles": [45., 135.]}}}),
              "rising at both ends: %s" % many["both"])

        # ---- a phone-width window: the long lines wrap, nothing runs off the side
        await pg.locator("#t-vib select").nth(1).select_option("")
        await sel.select_option(REAL)
        await pg.wait_for_timeout(1200)
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(600)
        w = await pg.evaluate("(() => {const d = document.documentElement; return [d.scrollWidth, d.clientWidth]})()")
        box = await pg.locator("#t-vib [data-vi-avoid]").bounding_box()
        check(w[0] <= w[1] + 1 and box and box["width"] <= 390,
              "390 px wide: no sideways overflow, the list of speeds wraps (%s, list %.0f px)" % (w, box["width"] if box else -1))
        if SHOTS:
            await pg.locator("#t-vib .card").first.screenshot(path="%s/vib-real-390.png" % SHOTS)
        await pg.set_viewport_size({"width": 1240, "height": 1000})

        # ---- the Overview card
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(2500)
        o = flat(await pg.locator("#t-overview").inner_text())
        check("undefined" not in o and "NaN" not in o, "overview: no stray text")
        check("avoid none · still rising at 300 mm/s · quiet " in o and "none mm/s" not in o,
              "overview: the newest vibrations run in a line, with 'still rising'")
        line = await pg.evaluate("() => [viOverview({avoid: [{speed: 270}], speed_ranges: [{from: 100, to: 210}]}), viOverview({avoid: [], speed_ranges: []})]")
        check(line == ["avoid 270 mm/s · quiet 100–210", "avoid none · quiet none"], "overview: an older result's line (%s)" % line)
        # 0.42.0: quiet only as far as the test counts: the card, the tile and the report's words agree
        cnt = {"speeds": [100., 110., 120.], "speed_ranges": [], "f_range": 1000., "avoid": [], "rising": {}, "one_pass": [], "small_peaks": [],
               "speed_ranges_counted": [{"from": 100., "to": 160., "mean": 1.}],
               "notes": {"above_range": "At 100 mm/s a third or more of the vibration lies above 1000 Hz."}}
        got = await pg.evaluate("v => [viAvoidHtml(v), viOverview(v)]", cnt)
        said = V.counted_text(cnt).replace("-", "–")
        check(said == "100–160 mm/s (below 1000 Hz only)" and "Quiet speed ranges: %s" % said in strip(got[0])
              and cnt["notes"]["above_range"] in strip(got[0]) and "none · quiet " + said == strip(got[1])[len("avoid "):],
              "quiet below 1000 Hz only: card and tile (%s | %s)" % (strip(got[0]), got[1]))
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("vib_view: %s" % ("PASS" if not fails else "FAIL %d: %s" % (len(fails), fails)))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    asyncio.run(main())
