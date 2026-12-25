"""0.40.1: the shaper comparison tower in the dashboard.

0.40.2, after the first prints on a real printer: no "not run on a real
printer yet" label and no pill anywhere in the tower's views; a warning in
the setup when the acceleration is probably too low to show ringing; Close
(and Esc) on "The tower file is written" lead straight to the result card on
the Input shaper tab, with the shaper dialog closed and nothing sent; the
card stands out once the print has finished; the ticks of a run come back
when its dialog is opened again.

The Tower tick column and the box in the "Change the input shaper" dialog, the
setup dialog (values from the mock config, presets, Custom, the start and end
lines with their confirmation, the model that has to be pointed to), writing
the file through the MotionCal service with the real generator, and the result
card on the Input shaper tab whose Use… goes onto the waiting list.

Needs: mock Moonraker on PORT; for the default and "nonozzle" variants also
test/web/fake_klippy.py and the MotionCal service (run_all.py's "service"
fixture). The file is only written when Klipper's ringing_tower.stl is on
this machine (MC_TOWER_STL, or the Klipper checkout used for batch tests).
  python3 test/web/tower_view.py PORT DATA_DIR [nonozzle|off|paon] [screenshot folder]
"""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
VARIANTS = ("nonozzle", "off", "paon")
VARIANT = sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] in VARIANTS else ""
SHOTS = next((a for a in sys.argv[3:] if a not in VARIANTS), None)
SHOTS = SHOTS or os.environ.get("MC_TOWER_SHOTS")
URL = "http://127.0.0.1:%s/motioncal/" % PORT
RUN = "20261218-090000"          # 8 options on X, 11 on Y
STL = os.environ.get("MC_TOWER_STL") or next(
    (p for p in ("/home/claude/ref/klipper/docs/prints/ringing_tower.stl",
                 os.path.expanduser("~/klipper/docs/prints/ringing_tower.stl"),
                 os.path.expanduser("~/kalico/docs/prints/ringing_tower.stl"))
     if os.path.isfile(p)), "")
GCODES = os.path.join(os.path.dirname(os.path.dirname(DATA.rstrip("/"))), "gcodes") if DATA else ""


async def main():
    fails = []

    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)

    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        theme = os.environ.get("MC_THEME")
        if theme:
            await pg.add_init_script("try{localStorage.setItem('motioncal.theme','%s')}catch(e){}" % theme)
        await pg.goto(URL)
        await pg.wait_for_timeout(3500)
        # the dialog that opens by itself after a run is not the one under test
        await pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d=>d.close())")
        await pg.evaluate("offerShaper('%s',false)" % RUN)
        await pg.wait_for_selector("#shDlg[open]")
        await pg.wait_for_timeout(400)

        # ---- the tick column and the box
        nx = await pg.locator('#shRows td[data-twr^="X|"] button.twr-t').count()
        ny = await pg.locator('#shRows td[data-twr^="Y|"] button.twr-t').count()
        rows = await pg.locator("#shRows tr[data-shrow]").count()
        check(nx >= 4 and ny >= 2 and nx + ny == rows, "one Tower tick per option row (%d X, %d Y)" % (nx, ny))
        check(await pg.locator("#shRows th.twr-h").count() == 2, "a Tower column in both axis tables")
        check(await pg.locator("#twrBox .twr-box").count() == 1, "the tower box is in the dialog")
        box = await pg.locator("#twrBox").inner_text()
        check("Compare them on a print first" in box, "the box says what it is")
        check("real printer" not in box and await pg.locator("#twrBox .pill").count() == 0,
              "the box carries no label and no pill (0.40.2)")
        check(await pg.locator("#twrSetup").is_disabled() and "tick a box in the Tower column" in box,
              "no tick: the button is greyed out with the reason")
        check(await pg.locator("#twrBox [data-fh]").count() == 1, "the box has an info icon")
        await pg.click("#twrBox [data-fh]")
        check("Band I uses the first tick of X" in await pg.locator("#twrBox").inner_text(), "the info text opens")
        sel_before = await pg.evaluate("shDlg.axes.X.id+'|'+shDlg.axes.Y.id")
        will_before = await pg.locator("#shWill").inner_text()
        xt = pg.locator('#shRows td[data-twr^="X|"] button.twr-t')
        for i in (0, 1, 2):
            await xt.nth(i).click()
        marks = [await xt.nth(i).inner_text() for i in range(4)]
        check(marks == ["1", "2", "3", ""], "three ticks on X are numbered 1, 2, 3 %s" % marks)
        await xt.nth(3).click()
        check(await xt.nth(3).inner_text() == "" and "Three rows per axis at most"
              in await pg.locator("#twrBox").inner_text(), "a fourth tick on X is refused with the reason")
        check(await pg.evaluate("shDlg.axes.X.id+'|'+shDlg.axes.Y.id") == sel_before
              and await pg.locator("#shWill").inner_text() == will_before,
              "ticking changes neither the chosen rows nor what would be sent")
        await xt.nth(1).click()
        marks = [await xt.nth(i).inner_text() for i in range(3)]
        check(marks == ["1", "", "2"], "unticking renumbers %s" % marks)
        await xt.nth(1).focus()
        await pg.keyboard.press("Space")
        check(await xt.nth(1).inner_text() == "3" and await pg.evaluate(
            "shDlg.axes.X.id+'|'+shDlg.axes.Y.id") == sel_before, "the keyboard ticks too, without choosing the row")
        await pg.locator('#shRows td[data-twr^="Y|"] button.twr-t').nth(0).click()
        box = await pg.locator("#twrBox").inner_text()
        check(await pg.locator("#twrBox .twr-chip").count() == 3 and "Band III" in box,
              "three bands are listed")
        check("Y has 1 ticked row for 3 bands, so its last one repeats" in box, "the repeat is said")
        if SHOTS:
            await pg.locator("#shDlg").screenshot(path=SHOTS + "/tower_dialog%s.png" % ("_" + VARIANT if VARIANT else ""))

        if VARIANT == "off":
            box = await pg.locator("#twrBox").inner_text()
            check(await pg.locator("#twrSetup").is_disabled() and "service is not running" in box,
                  "no service: the button is greyed out with the reason")
            check(errs == [], "no page errors %s" % (errs or ""))
            await b.close()
            print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
            sys.exit(1 if fails else 0)

        check(not await pg.locator("#twrSetup").is_disabled(), "with ticks and the service the button works")

        # the estimate behind the low-acceleration warning, with the resonances of the first real printer
        low = lambda a, top=20000: pg.evaluate(
            "twrLowText({axes:{X:{t:{main_peak:{freq:71}}},Y:{t:{peaks:[{freq:20,psd:3},{freq:59,psd:9}]}}}},%s,%s)" % (a, top))
        t3 = await low(3000)
        check("At 3000 mm/s²" in t3 and "X about 0.015 mm (resonance 71 Hz)" in t3
              and "Y about 0.022 mm (resonance 59 Hz)" in t3 and "for example 10000 mm/s²" in t3
              and "not a measurement" in t3 and "does not stop you" in t3,
              "3000 mm/s² at 59 / 71 Hz: a warning with the rough figures and an example")
        check(await low(10000) == "" and await low(4500) == "" and await low(4000) != "",
              "no warning at 10000; it is given only while BOTH axes are under about 0.03 mm")
        check("your max_accel of 6000" in await low(3000, 6000) and "for example" not in await low(3000, 6000),
              "the example never goes above max_accel")
        check(await pg.evaluate("twrLowText({axes:{X:{t:{}},Y:{t:{peaks:[]}}}},3000,20000)") == "",
              "a run without a resonance figure gives no warning")
        if VARIANT == "":
            # this run's own figures are 66 and 80 Hz; use the first real printer's for the dialog
            await pg.evaluate("shDlg.axes.X.t.main_peak={freq:71};shDlg.axes.Y.t.main_peak={freq:59}")

        # ---- the setup dialog
        await pg.click("#twrSetup")
        await pg.wait_for_selector("#twrDlg[open] #twrWrite", timeout=15000)
        val = lambda k: pg.locator('#twrDlg [data-twr-f="%s"]' % k).input_value()

        async def answered():
            """The service has answered a Write: the result, or the form again."""
            await pg.wait_for_function(
                "document.querySelector('#twrFile')||(document.querySelector('#twrWrite')"
                "&&!document.querySelector('#twrWrite').disabled)", timeout=150000)
        if VARIANT == "nonozzle":
            check(await val("nozzle") == "", "no nozzle size in the config: the field is empty")
            check(not await pg.evaluate("document.querySelector('#twrDlg [data-twr-f=\"nozzle\"]').readOnly"),
                  "no nozzle size in the config: the field can be typed in (0.44.1)")
            check("not found in your config: type it" in await pg.locator("#twrDlg").inner_text(),
                  "and says so")
            await pg.click("#twrOk")
            await pg.click("#twrWrite")
            err = await pg.locator("#twrErr").inner_text()
            check("Type the nozzle diameter" in err, "writing asks for the nozzle diameter: " + err[:80])
            await pg.fill('#twrDlg [data-twr-f="nozzle"]', "0.6")
            await pg.click("#twrWrite")
            await answered()
            err = await pg.locator("#twrErr").inner_text()
            check("ringing_tower.stl was not found" in err, "then only the model is missing: " + err[:80])
            check(errs == [], "no page errors %s" % (errs or ""))
            await b.close()
            print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
            sys.exit(1 if fails else 0)

        if VARIANT == "paon":
            txt = await pg.locator("#twrDlg").inner_text()
            check("Pressure advance cannot be switched off for this print: extruder uses the tanh" in txt,
                  "pressure advance that cannot be switched off is said at the top of the dialog")
            what = await pg.locator("#twrWhat").inner_text()
            check("pressure advance stays ON" in what and "pressure advance off" not in what,
                  "and the description of the print does not claim it is off")
            check(errs == [], "no page errors %s" % (errs or ""))
            await b.close()
            print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
            sys.exit(1 if fails else 0)

        check("pressure advance off for this print" in await pg.locator("#twrWhat").inner_text(),
              "the description says pressure advance is off (the mock's can be switched off)")
        check([await val(k) for k in ("nozzle", "filament", "bx0", "bx1", "by0", "by1")]
              == ["0.4", "1.75", "0", "350", "0", "350"], "nozzle, filament and bed come from the config")
        # 0.44.1 (interfaces-E 3): the service refuses a nozzle or filament diameter other than the config's, so the two
        # fields are shown as read from the config and cannot be typed over; the line under each says where to change it
        ro = await pg.evaluate("""()=>['nozzle','filament'].map(k=>{const i=document.querySelector('#twrDlg [data-twr-f="'+k+'"]');
            return [i.readOnly,i.closest('label').textContent.includes('to change it, change printer.cfg')]})""")
        check(ro == [[True, True], [True, True]], "nozzle and filament diameter from the config are read-only, with where to change them %s" % ro)
        check([await val(k) for k in ("nozzle_temp", "bed_temp", "fan", "speed", "layer_height")]
              == ["220", "60", "100", "100", "0.2"], "PLA 220 / 60, fan 100 %, walls 100 mm/s to start with")
        acc = await val("accel")
        check(acc.isdigit() and 100 <= int(acc) <= 20000 and int(acc) % 100 == 0,
              "acceleration starts at the lowest max accel of the ticked rows (%s)" % acc)
        txt = await pg.locator("#twrDlg").inner_text()
        check("real printer" not in txt and await pg.locator("#twrDlg .pill").count() == 0,
              "the setup dialog carries no label and no pill")
        # the low-acceleration warning follows the field while typing, and never blocks
        check(not await pg.locator("#twrLow").is_visible(), "at %s mm/s² there is no low-acceleration warning" % acc)
        await pg.fill('#twrDlg [data-twr-f="accel"]', "3000")
        lowtxt = await pg.locator("#twrLow").inner_text()
        check(await pg.locator("#twrLow").is_visible() and "may not ring visibly even without a shaper" in lowtxt
              and "X about 0.015 mm" in lowtxt and "Y about 0.022 mm" in lowtxt and "Rough estimate" in lowtxt,
              "at 3000 mm/s² (59 / 71 Hz) the warning appears: " + lowtxt[:90])
        check(not await pg.locator("#twrWrite").is_disabled(), "the warning is advice: Write stays enabled")
        if SHOTS:
            await pg.locator("#twrLow").scroll_into_view_if_needed()
            await pg.locator("#twrDlg").screenshot(path=SHOTS + "/tower_setup_low.png")
        await pg.fill('#twrDlg [data-twr-f="accel"]', "10000")
        check(not await pg.locator("#twrLow").is_visible(), "at 10000 mm/s² the warning is gone")
        await pg.fill('#twrDlg [data-twr-f="accel"]', acc)
        await pg.evaluate("document.getElementById('twrDlg').scrollTop=0")
        pressed = lambda pid: pg.locator('#twrDlg [data-twr-preset="%s"]' % pid).get_attribute("aria-pressed")
        check(await pressed("pla") == "true", "PLA is the chosen preset")
        abs_btn = pg.locator('#twrDlg [data-twr-preset="abs"]')
        check(await abs_btn.is_disabled() and "ASA / ABS is greyed out: nozzle 265 °C is above your extruder's "
              "max_temp (260 °C)" in await pg.locator("#twrDlg").inner_text(),
              "a preset above max_temp is greyed out with the reason")
        check(await pg.locator("#twrStart").input_value()
              == "PRINT_START BED={bed} EXTRUDER={nozzle} CHAMBER={chamber}",
              "the start line is built from what PRINT_START reads")
        prev = await pg.locator("#twrStartPrev").inner_text()
        check("PRINT_START BED=60 EXTRUDER=220 CHAMBER=0" in prev and "PRINT_END" in prev,
              "the preview shows the line with the temperatures")
        txt = await pg.locator("#twrDlg").inner_text()
        check("It reads BED, EXTRUDER, CHAMBER, MESH" in txt and "also reads MESH" in txt,
              "what the macro reads is said, and what is left at its defaults")
        check(await pg.locator('#twrDlg [data-twr-f="chamber_temp"]').is_visible(),
              "a chamber field, because the start line takes one")
        heads = await pg.locator("#twrDlg .twr-h3").count()
        check(heads == 6 and await pg.locator("#twrDlg .twr-h3 [data-fh]").count() == heads,
              "six sections, each with an info icon")
        await pg.locator("#twrDlg .twr-h3 [data-fh]").nth(3).click()
        check(await pg.locator("#twrDlg .fhelp").count() == 1, "an info icon opens its text")
        await pg.locator("#twrDlg .twr-h3 [data-fh]").nth(3).click()
        check(await pg.locator("#twrDlg .twr-stack .twr-band").count() == 4,
              "the bands are drawn: reference and three")
        check("was not found" in txt and await pg.locator("#twrStl").count() == 1,
              "the model is not where Klipper keeps it: the dialog asks for its location")
        if SHOTS:
            await pg.locator("#twrDlg").screenshot(path=SHOTS + "/tower_setup.png")
            await pg.evaluate("document.getElementById('twrDlg').scrollTop=1e5")
            await pg.locator("#twrDlg").screenshot(path=SHOTS + "/tower_setup2.png")
            await pg.evaluate("document.getElementById('twrDlg').scrollTop=0")
        # presets and Custom
        await pg.click('#twrDlg [data-twr-preset="petg"]')
        check([await val(k) for k in ("nozzle_temp", "bed_temp", "fan")] == ["250", "70", "50"],
              "PETG sets 250 / 70, fan 50 %")
        check("BED=70 EXTRUDER=250" in await pg.locator("#twrStartPrev").inner_text(), "and the preview follows")
        await pg.fill('#twrDlg [data-twr-f="nozzle_temp"]', "245")
        check(await pressed("custom") == "true" and await pressed("petg") == "false",
              "a changed temperature turns the preset into Custom")
        await pg.click('#twrDlg [data-twr-preset="custom"]')
        check(await val("nozzle_temp") == "245", "Custom keeps what was typed")
        # a start line without {chamber}: the chamber field goes
        await pg.fill("#twrStart", "PRINT_START BED={bed} EXTRUDER={nozzle}")
        check(not await pg.locator('#twrDlg [data-twr-f="chamber_temp"]').is_visible(),
              "no {chamber} in the start line: no chamber field")
        # another macro, read on request
        await pg.fill("#twrSMacro", "MY_START")
        await pg.click("#twrLook")
        await pg.wait_for_selector("#twrDlg #twrWrite", timeout=15000)
        await pg.wait_for_timeout(300)
        check(await pg.locator("#twrStart").input_value() == "MY_START BED_TEMP={bed} HOTEND={nozzle}",
              "another macro is read on request: " + await pg.locator("#twrStart").input_value())
        check(await val("nozzle_temp") == "245", "what was typed survives that")
        # a macro with two names of one kind, and a name that only stands in a comment
        await pg.fill("#twrSMacro", "TWO_START")
        await pg.click("#twrLook")
        await pg.wait_for_selector("#twrDlg #twrWrite", timeout=15000)
        await pg.wait_for_timeout(300)
        line = await pg.locator("#twrStart").input_value()
        check(line == "TWO_START BED={bed} NOZZLE_TEMP={nozzle} EXTRUDER={nozzle}",
              "two names of one kind both go into the line, a commented-out name does not: " + line)
        check("more than one name that looks like a nozzle temperature: NOZZLE_TEMP, EXTRUDER"
              in await pg.locator("#twrDlg").inner_text(), "and the dialog says that one of them may mean something else")
        await pg.fill("#twrSMacro", "")
        await pg.click("#twrLook")
        await pg.wait_for_selector("#twrDlg #twrWrite", timeout=15000)
        await pg.wait_for_timeout(300)
        await pg.fill("#twrStart", "PRINT_START BED={bed} EXTRUDER={nozzle}")
        # a placeholder MotionCal does not know (a slicer's own) is refused, not written
        await pg.click("#twrOk")
        await pg.fill("#twrStl", STL or "/nowhere/ringing_tower.stl")
        await pg.fill("#twrStart", "PRINT_START BED=[first_layer_bed_temperature] EXTRUDER={nozzle}")
        check(not await pg.locator("#twrOk").is_checked(), "changing a line takes the tick away")
        await pg.click("#twrOk")
        await pg.click("#twrWrite")
        await answered()
        err = await pg.locator("#twrErr").inner_text()
        check("still holds [first_layer_bed_temperature]" in err and "{nozzle}, {bed} and {chamber}" in err,
              "a slicer's own placeholder is refused: " + err[:70])
        await pg.fill("#twrStart", "PRINT_START BED={bed} EXTRUDER={nozzle}")
        # a bed larger than the printer can reach
        await pg.click("#twrOk")
        await pg.fill('#twrDlg [data-twr-f="bx1"]', "600")
        await pg.click("#twrWrite")
        await answered()
        err = await pg.locator("#twrErr").inner_text()
        check("reaches outside what the printer can move to" in err, "a bed beyond the stepper limits is refused: " + err[:70])
        await pg.fill('#twrDlg [data-twr-f="bx1"]', "350")
        await pg.click("#twrOk")
        # a temperature above the config's limit is refused by the service
        await pg.click("#twrOk")
        await pg.fill('#twrDlg [data-twr-f="nozzle_temp"]', "275")
        await pg.fill("#twrStl", STL or "/nowhere/ringing_tower.stl")
        check(await pg.locator("#twrOk").is_checked(), "the confirmation box is ticked")
        await pg.click("#twrWrite")
        await answered()
        err = await pg.locator("#twrErr").inner_text()
        check("above the extruder's max_temp of 260" in err or "too close to the extruder's max_temp of 260" in err, "275 °C is refused: " + err[:90])
        await pg.fill('#twrDlg [data-twr-f="nozzle_temp"]', "245")
        # without the tick
        await pg.click("#twrOk")
        check(not await pg.locator("#twrOk").is_checked(), "unticked again")
        await pg.click("#twrWrite")
        await answered()
        err = await pg.locator("#twrErr").inner_text()
        check("Tick the box" in err, "without the confirmation nothing is written: " + err[:80])
        await pg.click("#twrOk")
        # without the model
        await pg.fill("#twrStl", "")
        await pg.click("#twrWrite")
        await answered()
        err = await pg.locator("#twrErr").inner_text()
        check("ringing_tower.stl was not found" in err and "Give its location" in err,
              "without the model the dialog asks for its location")
        check(not GCODES or os.listdir(GCODES) == [], "and nothing has been written so far")
        if not STL:
            print("skip the file itself: no ringing_tower.stl on this machine")
            check(errs == [], "no page errors %s" % (errs or ""))
            await b.close()
            print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
            sys.exit(1 if fails else 0)

        # ---- writing the file (the real generator, in the service)
        await pg.fill("#twrStl", STL)
        await pg.click("#twrWrite")
        await pg.wait_for_selector("#twrDlg #twrFile", timeout=150000)
        path = (await pg.locator("#twrFile").inner_text()).strip()
        check(path.endswith("/gcodes/MotionCal_shaper_tower.gcode"), "the dialog says where the file went: " + path)
        check(os.path.isfile(path) and os.path.getsize(path) > 100000, "and the file is there")
        summ = await pg.locator("#twrSum").inner_text()
        check("120 × 120 × 60.0 mm, full size" in summ and "arithmetic" in summ and "min" in summ,
              "size, time and filament are shown, the estimates labelled as arithmetic")
        check("Custom 245 / 70 °C" in summ, "the settings used are shown")
        wtxt = await pg.locator("#twrDlg").inner_text()
        check("real printer" not in wtxt and await pg.locator("#twrDlg .pill").count() == 0,
              "the written dialog carries no label and no pill")
        check("asks which band looks best on the Input shaper tab" in await pg.locator("#twrNext").inner_text()
              and "Close takes you there now" in wtxt, "it says in a line of its own where the choice appears")
        g = open(path).read()
        check("PRINT_START BED=70 EXTRUDER=245" in g and "\nPRINT_END" in g, "the confirmed start and end lines are in the file")
        check("REAL PRINTER" not in g.upper(), "the file's header no longer says it has not run on a real printer")
        check(g.count("\nSET_INPUT_SHAPER") == 4 and "MOTIONCAL_TOWER_BEGIN ACCEL=%s" % acc in g
              and "\nMOTIONCAL_TOWER_END" in g, "shaper off, three bands, begin and end are in the file")
        check("EXCLUDE_OBJECT_DEFINE NAME=MotionCal_shaper_tower" in g, "the object is defined ([exclude_object])")
        if SHOTS:
            await pg.locator("#twrDlg").screenshot(path=SHOTS + "/tower_written.png")
        # ---- Close leads straight to the question (0.40.2)
        sent0 = (await pg.evaluate("fetch('/mock/applied').then(r=>r.json())")).get("scripts", [])
        ticks0 = await pg.evaluate("JSON.stringify(shDlg.twr)")
        check(await pg.evaluate("tab") != "shaper" and await pg.evaluate("document.getElementById('shDlg').open"),
              "before Close: another tab, the shaper dialog still open underneath")
        await pg.click("#twrClose")
        await pg.wait_for_selector("#twrCardHost .twr-card", timeout=10000)
        await pg.wait_for_timeout(700)
        check(not await pg.evaluate("document.getElementById('twrDlg').open")
              and not await pg.evaluate("document.getElementById('shDlg').open")
              and await pg.locator("dialog[open]").count() == 0, "Close closes the shaper dialog too")
        check(await pg.evaluate("tab") == "shaper"
              and await pg.locator("nav button[data-tab=shaper].on").count() == 1
              and await pg.locator("#t-shaper").is_visible(), "and shows the Input shaper tab")
        inview = await pg.evaluate("(()=>{const r=document.querySelector('#twrCardHost .twr-card').getBoundingClientRect();"
                                   "return r.top>=-2&&r.top<innerHeight*0.6&&r.bottom>60})()")
        check(inview, "with the result card in view")
        sent1 = (await pg.evaluate("fetch('/mock/applied').then(r=>r.json())")).get("scripts", [])
        check(sent1 == sent0 and not any(x.startswith(("MOTIONCAL_SHAPER_APPLY", "SET_INPUT_SHAPER", "SAVE_CONFIG"))
                                         for x in sent1), "nothing was sent to the printer by that")
        check(await pg.evaluate("JSON.stringify(twrKeep['%s'])" % RUN) == ticks0, "the ticks of this run are kept")
        if SHOTS:
            await pg.screenshot(path=SHOTS + "/tower_after_close.png")

        # ---- the result card
        card = await pg.locator("#twrCardHost").inner_text()
        check("which band looks best?" in card, "the result card is on the Input shaper tab")
        check(await pg.locator("#twrCardHost .pill").count() == 0 and "real printer" not in card
              and "not printed yet" not in card and "put back" not in card,
              "no pill and no label on the card (0.40.2)")
        check(await pg.locator("#twrCardHost .twr-done").count() == 0 and await pg.locator("#twrFin").count() == 0,
              "before the print the card is calm")
        # the print has run: Klipper's note says began and ended
        made = json.load(open(os.path.join(DATA, "tower_plan.json")))["made"]
        note = lambda **kw: json.dump(dict({"began": made + 1, "problems": [], "pa_left": []}, **kw),
                                      open(os.path.join(DATA, "tower_state.json"), "w"))
        redraw = "twrPlanAt=0;renderShaper()"
        note(ended=None, how=None, restored=None)
        await pg.evaluate(redraw)
        await pg.wait_for_timeout(900)
        check(await pg.locator("#twrCardHost .twr-done").count() == 0, "while it prints the card stays calm")
        note(ended=made + 1500, how="was cancelled", restored=True)
        await pg.evaluate(redraw)
        await pg.wait_for_timeout(900)
        check(await pg.locator("#twrCardHost .twr-done").count() == 0 and await pg.locator("#twrFin").count() == 0,
              "a cancelled print is not called finished")
        note(ended=made + 1500, how="ended", restored=True)
        await pg.evaluate(redraw)
        await pg.wait_for_selector("#twrCardHost .twr-done", timeout=5000)
        fin = await pg.locator("#twrFin").inner_text()
        check("The tower print has finished" in fin and "Choose the bands that look best" in fin,
              "once the print has finished the card stands out and says so: " + fin)
        check(await pg.locator("#twrCardHost .pill").count() == 0, "still without a pill")
        if SHOTS:
            await pg.locator("#twrCardHost").screenshot(path=SHOTS + "/tower_result_finished.png")
        check(await pg.locator("#twrCardHost .twr-card > h2 .hbtn").count() == 1, "with an info icon")
        check(await pg.locator("#twrCardHost .twr-band").count() == 4, "bands drawn with their shapers")
        check(await pg.locator('#twrCardHost [data-twr-pick^="x|"]').count() == 3
              and await pg.locator('#twrCardHost [data-twr-pick^="y|"]').count() == 3
              and await pg.locator('#twrCardHost [data-twr-pick$="|0"]').count() == 0,
              "three bands to choose from per axis; the reference band cannot be chosen")
        check(await pg.locator("#twrUse").is_disabled(), "nothing chosen: Use these… is greyed out")
        await pg.click('#twrCardHost [data-twr-pick="x|2"]')
        await pg.click('#twrCardHost [data-twr-pick="y|1"]')
        plan = json.load(open(os.path.join(DATA, "tower_plan.json")))
        bx, by = plan["bands"][2]["x"], plan["bands"][1]["y"]
        will = await pg.locator("#twrWill").inner_text()
        check("X: %s %.1f Hz" % (bx["type"].upper(), bx["freq"]) in will
              and "Y: %s %.1f Hz" % (by["type"].upper(), by["freq"]) in will, "the choice is spelled out: " + will[:120])
        if SHOTS:
            await pg.locator("#twrCardHost").screenshot(path=SHOTS + "/tower_result.png")
        await pg.click("#twrUse")
        await pg.wait_for_selector("#xsDlg[open]")
        check("band II" in await pg.locator("#xsBody").inner_text(), "Use these… asks first, naming the bands")
        await pg.click("#xsApply")
        await pg.wait_for_timeout(1500)
        sent = await pg.evaluate("fetch('/mock/applied').then(r=>r.json())")
        cmd = next((s for s in sent.get("scripts", []) if s.startswith("MOTIONCAL_SHAPER_APPLY")), "")
        check("X_TYPE=%s" % bx["type"] in cmd and "X_FREQ=%.1f" % bx["freq"] in cmd
              and "Y_TYPE=%s" % by["type"] in cmd and "QUEUE=1" in cmd
              and "X_DAMPING=%.3f" % bx["damping"] in cmd and "Y_DAMPING=%.3f" % by["damping"] in cmd,
              "the chosen bands go through the shaper save path onto the waiting list: " + cmd[:140])
        # the next setup: the confirmed lines are remembered
        await pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d=>d.close())")
        await pg.click("#twrAgain")
        await pg.wait_for_selector("#shDlg[open]")
        await pg.wait_for_timeout(300)
        xt = pg.locator('#shRows td[data-twr^="X|"] button.twr-t')
        marks = [await xt.nth(i).inner_text() for i in range(4)]
        ymark = await pg.locator('#shRows td[data-twr^="Y|"] button.twr-t').nth(0).inner_text()
        check(marks == ["1", "3", "2", ""] and ymark == "1" and await pg.locator("#twrBox .twr-chip").count() == 3,
              "the dialog opens again with this run's ticks as they were %s" % marks)
        await pg.click("#twrSetup")
        await pg.wait_for_selector("#twrDlg[open] #twrWrite", timeout=15000)
        check(await pg.locator("#twrStart").input_value() == "PRINT_START BED={bed} EXTRUDER={nozzle}"
              and not await pg.locator("#twrOk").is_visible()
              and await pg.locator("#twrOkNot").is_visible(),
              "the confirmed start line is remembered and needs no new tick")
        check(await val("bx1") == "350", "the bed is the config's again")
        # ... but an edited line is never sent as confirmed (review finding 5)
        before = os.path.getmtime(path)
        await pg.fill("#twrStart", "PRINT_START BED={bed} EXTRUDER={nozzle}\nM118 changed")
        check(await pg.locator("#twrOk").is_visible() and not await pg.locator("#twrOk").is_checked()
              and not await pg.locator("#twrOkNot").is_visible(),
              "editing a confirmed line brings the tick box back, unticked")
        await pg.click("#twrWrite")
        await pg.wait_for_timeout(1200)
        err = await pg.locator("#twrErr").inner_text()
        check("Tick the box" in err and os.path.getmtime(path) == before,
              "edited lines are not written without a new tick")
        await pg.fill("#twrStart", "PRINT_START BED={bed} EXTRUDER={nozzle}")
        check(not await pg.locator("#twrOk").is_visible(), "the confirmed text again: no tick needed")
        check(await pg.locator("#twrStl").input_value() == "" and "Found:" in await pg.locator("#twrDlg").inner_text(),
              "and so is where the model is")
        check(await val("nozzle_temp") == "245", "the last temperatures are offered again")
        # a second file; this time the written dialog is left with Esc: the same way leads to the card
        await pg.evaluate("showTab('overview')")
        await pg.click("#twrWrite")
        await pg.wait_for_selector("#twrDlg #twrFile", timeout=150000)
        check(os.path.getmtime(path) > before, "a second tower file is written")
        await pg.keyboard.press("Escape")
        await pg.wait_for_selector("#twrCardHost .twr-card", timeout=10000)
        await pg.wait_for_timeout(700)
        check(await pg.locator("dialog[open]").count() == 0 and await pg.evaluate("tab") == "shaper",
              "Esc on the written dialog leads to the card as well")
        check(await pg.locator("#twrCardHost .twr-done").count() == 0,
              "the card is about the new file, which has not printed: calm again")
        # hide the card
        await pg.click("#twrHide")
        await pg.wait_for_timeout(800)
        check(await pg.locator("#twrCardHost .twr-card").count() == 0
              and not os.path.exists(os.path.join(DATA, "tower_plan.json")) and os.path.isfile(path),
              "Hide this card drops the plan and leaves the file")
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
