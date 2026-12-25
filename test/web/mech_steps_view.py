"""Mechanics tab, the lost-steps check (0.43.0).

Usage: mech_steps_view.py PORT DATA_DIR

On the mock printer (test/web/mock_mech_steps.py: CoreXY, X sensorless), in
the layout of 0.43.1 (a button, a start dialog, a report tile and page):
  the button under "Run a mechanics check" (its name and one line) and the
  report tile ("No check yet. Open for the line ...", open before any check);
  the report page: "no check yet", the sizes a shift has on this printer, the
  note about sensorless homing, the line for the end G-code with Copy and what
  it does to a hot nozzle and a print, no Start button, report help;
  the start dialog: what the check does, "run it before anything homes the
  printer", opens with Cancel in focus, help on both options, a value the
  command would refuse is not sent, what is sent;
  a check started here opens its report when it is over; not when another
  tab is open by then, and not over an open dialog;
  the results: nothing lost, position lost (with the rule of thumb), unclear,
  and the tile's line for each;
  the table (newest first, ten at most, signs, "at the end of a print");
  a printer whose homing macro homes Z (the line is said not to run, and the
  start dialog says to take the print off the bed first);
  a printer the check does not cover; Klipper not ready (button greyed out);
  every theme and phone width without overflow; no "not run on a printer"
  wording; no page errors.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys
import time
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from motioncal.mech import steps                 # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
URL = "http://127.0.0.1:%d" % PORT
SHOTS = os.environ.get("MC_SHOTS")
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
CARD = "#mech_steps"
BTN = '#mechActs [data-mech="steps"]'
TILE = '#mechReports [data-mrep="steps"]'
FAILS = []


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)


def get(path):
    return json.loads(urllib.request.urlopen(URL + path, timeout=10).read())


def post(path):
    req = urllib.request.Request(URL + path, data=b"{}", headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def sent():
    return [s for s in get("/mock/applied")["applied"] if s.startswith("MOTIONCAL_STEP_CHECK")]


async def open_tab(pg):
    """The Mechanics tab, with no report open."""
    await pg.click("nav button[data-tab=overview]")
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector(BTN, timeout=8000)
    await pg.wait_for_selector(TILE, timeout=8000)
    await pg.wait_for_timeout(400)


async def open_report(pg):
    await open_tab(pg)
    await pg.click(TILE)
    await pg.wait_for_selector(CARD + " #mechBody_steps", timeout=8000)
    await pg.wait_for_timeout(400)


async def rows_now(pg):
    return await pg.locator("#mstTable tr").count()


async def start(pg, tol=None, hop=None):
    """Start a check through its button and dialog; returns once the command was sent."""
    if await pg.locator("#mechBack").count():
        await pg.click("#mechBack")
    await pg.wait_for_selector(BTN + ":not([disabled])", timeout=8000)
    before = len(sent())
    await pg.click(BTN)
    await pg.wait_for_selector("#confirm[open]")
    if tol is not None:
        await pg.fill("#mstTol", tol)
    if hop is not None:
        await pg.fill("#mstHop", hop)
    await pg.click("#cfYes")
    for _ in range(60):
        await pg.wait_for_timeout(250)
        if len(sent()) > before:
            break


async def over(pg):
    """Wait until the check the mock printer is making is over and the page has seen it."""
    for _ in range(80):
        await pg.wait_for_timeout(250)
        if await pg.evaluate("!!S&&!S.busy&&!S.pending&&mstWait===null"):
            break
    await pg.wait_for_timeout(1200)


async def run_check(pg, tol=None, hop=None):
    """A whole check from this tab; afterwards its report is open (it opens by itself)."""
    await start(pg, tol, hop)
    await over(pg)


async def tile_text(pg):
    await open_tab(pg)
    return await pg.evaluate("s=>[...document.querySelector(s).querySelectorAll('span')].map(e=>e.textContent)", TILE)


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL + "/motioncal/")
        await pg.wait_for_timeout(2500)
        await open_tab(pg)

        # ---- the button and the tile before any check
        spans = await pg.evaluate("s=>[...document.querySelector(s).querySelectorAll('span')].map(e=>e.textContent)", BTN)
        check(spans[0] == "Lost-steps check" and len(spans) == 2 and "homes X and Y again" in spans[1]
              and "min" in spans[1] and len(spans[1]) < 90, "the button: its name and one line %s" % spans)
        check(await pg.locator(BTN).is_enabled(), "the button can be pressed on a homed, idle printer")
        check(await pg.locator("#mechTop #status, #mechTop .card").count() >= 1, "the Status card is on the tab")
        tile = await pg.evaluate("s=>[...document.querySelector(s).querySelectorAll('span')].map(e=>e.textContent)", TILE)
        check(tile == ["Lost-steps check", "No check yet. Open for the line to put into your end G-code."],
              "the report tile before any check: %s" % tile)
        check(await pg.locator(TILE).is_enabled(), "the report can be opened before any check")
        tab_text = await pg.inner_text("#t-mech")
        check("MOTIONCAL_STEP_CHECK" not in tab_text and "PRINT_END" not in tab_text,
              "nothing of the report or the explanation stays on the tab itself")

        # ---- the report page before any check
        await pg.click(TILE)
        await pg.wait_for_selector(CARD + " #mstLine", timeout=8000)
        await pg.wait_for_timeout(400)
        text = await pg.inner_text(CARD)
        check("Lost-steps check" in await pg.inner_text(CARD + " > h2"), "the report has its title")
        check(await pg.locator("#mechBack").count() == 1 and await pg.locator("#mechActs").is_hidden(),
              "one report is open, with the way back")
        check("No check has been made yet." in text, "no result yet is said")
        check(await pg.locator("#mstTable").count() == 0, "no table without checks")
        check(await pg.locator(CARD + " button.primary").count() == 0 and await pg.locator("#mstGo").count() == 0
              and "Run a mechanics check" in await pg.inner_text("#mstAgain"),
              "no Start button on the report; it says where to start a check")
        check("four full steps are 0.80 mm" in text and "a belt tooth is 2.00 mm" in text,
              "the sizes a shift has on this printer")
        check("X homes without a switch (sensorless)" in text, "sensorless homing is named for X only")
        check(await pg.inner_text("#mstLine") == "MOTIONCAL_STEP_CHECK IN_PRINT=1",
              "the exact line for the end G-code")
        check(all(w in text for w in ("At the end of every print", "PRINT_END", "before the toolhead parks",
                                      "motors are switched off", "lifts Z by 5 mm", "stays lifted", "still hot",
                                      "never raises an error during a print")),
              "where the line goes and what it does to a hot nozzle and a print")
        heat = await pg.inner_text("#mstHeat")
        check("Put TURN_OFF_HEATERS before the line." in heat and "homing fails" in heat
              and "stops at its next move" in heat, "the heaters go off before the line, and why")
        check(await pg.locator("#mstMacro").count() == 0, "no macro warning on a printer with plain homing")
        await pg.click("#mstCopy")
        await pg.wait_for_timeout(400)
        check("Copied" in await pg.inner_text("#banner"), "Copy puts the line on the clipboard")
        # a redraw of the tab leaves the open report as it is
        await pg.evaluate("document.querySelector('#mstLine').dataset.kept='1'")
        await pg.evaluate("renderMech()")
        await pg.wait_for_timeout(900)
        check(await pg.evaluate("document.querySelector('#mstLine').dataset.kept") == "1",
              "a redraw of the tab does not rebuild a report that did not change")
        await pg.click("#mstCopy")
        await pg.wait_for_timeout(300)
        check("Copied" in await pg.inner_text("#banner"), "and Copy still works after it")
        # report help
        check(await pg.locator(CARD + " > h2 .hbtn").count() == 1, "the report has an ⓘ")
        await pg.click(CARD + " > h2 .hbtn")
        await pg.wait_for_timeout(300)
        hb = await pg.inner_text(CARD + ' .helpbox[data-helpbox="mech_steps"]')
        check(all(w in hb for w in ("How it measures", "How to read it", "rule of thumb", "When to run it",
                                    "What it cannot show", "During a print", "TURN_OFF_HEATERS")),
              "report help: how it measures, how to read it, what next, limits")
        await pg.click(CARD + " > h2 .hbtn")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-empty.png"), full_page=True)
        await pg.click("#mechBack")
        await pg.wait_for_timeout(300)
        check(await pg.locator(CARD).count() == 0 and await pg.locator(BTN).is_visible(), "the way back closes the report")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-tab.png"), full_page=True)

        # ---- the start dialog
        await pg.click(BTN)
        await pg.wait_for_selector("#confirm[open]")
        check(await pg.inner_text("#cfTitle") == "Lost-steps check", "the dialog has the check's name")
        check(await pg.evaluate("document.activeElement&&document.activeElement.id") == "cfNo",
              "the dialog opens with Cancel in focus")
        body = await pg.inner_text("#cfBody")
        check("lost steps" in body and "home twice" in body and "comes back" in body and "in mm" in body,
              "the dialog says what the check does and what will move")
        before = await pg.inner_text("#mstBefore")
        check("Run it before anything homes the printer or switches the motors off." in before
              and "nothing left to compare" in before, "the dialog says to run it before homing or motors off")
        bed = await pg.inner_text("#mstBed")
        check("what lies on the bed can stay" in bed and await pg.locator("#mstBedClear").count() == 0,
              "plain homing: what lies on the bed can stay")
        order = await pg.evaluate("(()=>{const a=document.querySelector('#mstBefore'),f=document.querySelector('#cfExtra .form');"
                                  "return !!(a.compareDocumentPosition(f)&Node.DOCUMENT_POSITION_FOLLOWING)})()")
        check(order, "the explanation stands above the options")
        check((await pg.get_attribute("#mstTol", "placeholder"), await pg.get_attribute("#mstHop", "placeholder"))
              == ("0.1", "5"), "the defaults are shown in grey")
        for fld, word in (("mst_tol", "three times"), ("mst_hop", "stays lifted")):
            await pg.click('#cfExtra [data-fh="%s"]' % fld)
            await pg.wait_for_timeout(150)
            t = await pg.inner_text('#cfExtra .fhelp[data-fhelp="%s"]' % fld)
            check(word in t and len(t) > 120, "option help: " + fld)
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-dialog.png"))
        await pg.click("#cfNo")
        await pg.wait_for_timeout(300)
        check(sent() == [], "Cancel sends nothing")
        # a tolerance the command would refuse
        await pg.click(BTN)
        await pg.wait_for_selector("#confirm[open]")
        await pg.fill("#mstTol", "9")
        await pg.click("#cfYes")
        await pg.wait_for_timeout(500)
        check(await pg.locator("#confirm[open]").count() == 0 and sent() == []
              and "Not started: the tolerance must be between" in await pg.inner_text("#banner"),
              "a tolerance out of range is not sent, and the reason is said")
        await pg.click(BTN)
        await pg.wait_for_selector("#confirm[open]")
        await pg.fill("#mstTol", "")
        await pg.fill("#mstHop", "-3")
        await pg.click("#cfNo")
        await pg.wait_for_timeout(300)
        check(await pg.locator("#confirm[open]").count() == 0 and sent() == [],
              "Cancel closes the dialog also with a value that would be refused")

        # ---- three checks: nothing lost, position lost, unclear
        await run_check(pg, tol="")
        check(sent()[-1] == "MOTIONCAL_STEP_CHECK CONFIRM=1", "empty options: %s" % sent()[-1:])
        check(await pg.locator(CARD + " #mstLast").count() == 1 and await pg.evaluate("tab") == "mech",
              "the report opens by itself when a check started here is over")
        last = await pg.inner_text("#mstLast") if await pg.locator("#mstLast").count() else ""
        check("nothing lost" in last and "Nothing lost: the toolhead was where Klipper thought it was" in last,
              "first check: nothing lost")
        check("homing repeats to 0.02 mm" in last, "how well homing repeats is said")
        check(await rows_now(pg) == 2, "the table has one check")
        check(await pg.locator("#mstNone").count() == 0, "'no check yet' is gone")
        tile = await tile_text(pg)
        check(tile[1].startswith("Nothing lost: X +0.01 mm, Y +0.01 mm · ") and len(tile[1]) > 45,
              "the tile: the latest result in one line with its date: %s" % tile[1:])

        await run_check(pg, tol="0.05", hop="3")
        check(sent()[-1] == "MOTIONCAL_STEP_CHECK TOLERANCE=0.05 Z_HOP=3 CONFIRM=1", "options sent: %s" % sent()[-1:])
        last = await pg.inner_text("#mstLast")
        check("position lost" in last and "X +0.40 mm, Y +0.40 mm" in last, "second check: position lost, with signs")
        check("stepper_x is off by 0.80 mm" in last and "one jump of four full steps" in last
              and "Rule of thumb" in last and "diagonal" in last, "the size is read as a rule of thumb")
        check("it does not prove it" in last, "how sure the reading is")
        check(await pg.locator("#mstLast .pill.bad").count() == 1, "a red pill for a lost position")
        rows = await pg.evaluate("[...document.querySelectorAll('#mstTable tr')].map(r=>[...r.cells].map(c=>c.textContent.trim()))")
        check(rows[0] == ["When", "X (mm)", "Y (mm)", "Homing repeats to (mm)", "Result", "Made"], "table head %s" % rows[:1])
        check(len(rows) == 3 and rows[1][1:3] == ["+0.40", "+0.40"] and rows[1][4] == "position lost"
              and rows[2][4] == "nothing lost", "newest check first: %s" % rows[1:])
        check(rows[1][5] == "by hand" and rows[1][3] == "0.01", "how it was made, and the scatter: %s" % rows[1])
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-lost.png"), full_page=True)
        tile = await tile_text(pg)
        check(tile[1].startswith("Position lost: X +0.40 mm, Y +0.40 mm · "), "the tile for a lost position: %s" % tile[1:])
        # the options are remembered in the dialog
        await pg.click(BTN)
        await pg.wait_for_selector("#confirm[open]")
        check((await pg.input_value("#mstTol"), await pg.input_value("#mstHop")) == ("0.05", "3"),
              "the options are remembered")
        await pg.click("#cfNo")

        # ---- a check that ends while another tab is open: no report is opened, the tab is left alone
        await start(pg, tol="", hop="")
        await pg.click("nav button[data-tab=history]")
        await over(pg)
        check(await pg.evaluate("tab") == "history", "a check that ends while another tab is open leaves that tab open")
        await pg.click("nav button[data-tab=mech]")
        await pg.wait_for_selector(TILE, timeout=8000)
        await pg.wait_for_timeout(1500)
        check(await pg.locator(CARD).count() == 0, "and its report does not open later by itself")
        tile = await pg.evaluate("s=>[...document.querySelector(s).querySelectorAll('span')].map(e=>e.textContent)", TILE)
        check(tile[1].startswith("Unclear: X +0.25 mm, Y 0.00 mm · "), "the tile shows it (third check: unclear): %s" % tile[1:])
        await pg.click(TILE)
        await pg.wait_for_selector("#mstLast", timeout=8000)
        last = await pg.inner_text("#mstLast")
        check("unclear" in last and "Unclear:" in last and "Run the check again" in last, "third check: unclear")
        check(await pg.locator("#mstLast .pill.warn").count() == 1, "an amber pill for unclear")

        # ---- not over an open dialog
        await start(pg, tol="", hop="")
        await pg.evaluate("showAbout()")
        await pg.wait_for_selector("#about[open]")
        await over(pg)
        check(await pg.locator("#about[open]").count() == 1 and await pg.locator(CARD).count() == 0,
              "a report does not open over an open dialog")
        await pg.evaluate("document.getElementById('about').close()")
        await pg.wait_for_timeout(1500)
        check(await pg.locator(CARD).count() == 0 and await pg.locator(BTN).is_visible(),
              "nor when that dialog is closed: the tile has the result")

        # ---- ten at most, and a check made at the end of a print
        for k in range(12):
            steps.add(DATA, {"time": time.time() + k, "in_print": True, "verdict": "none", "x": -0.01 * k,
                             "y": 0.0, "scatter_x": 0.01, "scatter_y": 0.0, "repeat": 0.01,
                             "headline": "Nothing lost (written by the test, %d)." % k, "cause": [], "next": [],
                             "notes": ["Z was lifted by 2.0 mm instead of 5.0 mm: there is no more room below the top of Z."]})
        await open_report(pg)
        rows = await pg.evaluate("[...document.querySelectorAll('#mstTable tr')].map(r=>[...r.cells].map(c=>c.textContent.trim()))")
        check(len(rows) == 11, "ten checks at most in the table (%d rows)" % (len(rows) - 1))
        check(rows[1][1] == "-0.11" and rows[1][5] == "at the end of a print", "newest first, made at the end of a print: %s" % rows[1])
        last = await pg.inner_text("#mstLast")
        check("at the end of a print" in last and "instead of 5.0 mm" in last, "the latest result names the print and its notes")

        # ---- every theme, and phone width
        wide = {}
        for th in THEMES:
            await pg.evaluate("t=>{document.documentElement.dataset.theme=t}", th)
            await pg.wait_for_timeout(120)
            wide[th] = await pg.evaluate("(()=>{const c=document.querySelector('#mech_steps');return c.scrollWidth-c.clientWidth})()")
            if SHOTS and th in ("instrument", "clean"):
                await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-%s.png" % th), full_page=True)
        check(all(v <= 1 for v in wide.values()), "no theme makes the report overflow %s" % wide)
        await pg.evaluate("t=>{document.documentElement.dataset.theme=t}", THEMES[0])
        await pg.set_viewport_size({"width": 390, "height": 800})
        await pg.wait_for_timeout(400)
        over_px = await pg.evaluate("document.documentElement.scrollWidth-window.innerWidth")
        check(over_px <= 1, "phone width: the report does not scroll sideways (%s px)" % over_px)
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-phone.png"), full_page=True)
        await pg.click("#mechBack")
        await pg.wait_for_timeout(300)
        over_px = await pg.evaluate("document.documentElement.scrollWidth-window.innerWidth")
        check(over_px <= 1, "phone width: the tab with its button and tile does not either (%s px)" % over_px)
        await pg.set_viewport_size({"width": 1240, "height": 900})

        # ---- a homing macro that homes Z; a printer that is not covered; Klipper not ready
        get("/mock/fault?mech_steps=macro")
        await open_report(pg)
        t = await pg.inner_text("#mstMacro")
        check("will not run during a print" in t and "homes Z" in t and "macro" in t,
              "a homing macro that homes Z: the line is said not to run in a print")
        await pg.click("#mechBack")
        check(await pg.locator(BTN).is_enabled(), "the check from the dashboard stays possible")
        # ... but its dialog says that the print has to come off the bed first
        await pg.click(BTN)
        await pg.wait_for_selector("#confirm[open]")
        bed = await pg.inner_text("#mstBed")
        check(await pg.inner_text("#mstBedClear") == "Take the print off the bed first."
              and "also moves Z (it homes Z (G28 Z))" in bed and "come down onto" in bed,
              "a homing macro that homes Z: the dialog says to take the print off first: %s" % bed[-150:])
        check("can stay" not in await pg.inner_text("#confirm"), "and no longer says that what lies on the bed can stay")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-dialog-macro.png"))
        await pg.click("#cfNo")
        await pg.wait_for_timeout(300)
        get("/mock/fault?mech_steps=none")
        await open_tab(pg)
        spans = await pg.evaluate("s=>[...document.querySelector(s).querySelectorAll('span')].map(e=>e.textContent)", BTN)
        check("delta printers are not covered" in spans[1] and await pg.locator(BTN).is_disabled(),
              "a printer that is not covered: the button is greyed out and says why")
        await pg.click(TILE)
        await pg.wait_for_selector("#mstNo", timeout=8000)
        check("delta printers are not covered" in await pg.inner_text("#mstNo")
              and await pg.locator("#mstLine").count() == 0, "its report gives the reason and no line")
        get("/mock/fault?mech_steps=")
        post("/printer/emergency_stop")
        await pg.wait_for_timeout(2500)
        await open_tab(pg)
        check(await pg.locator(BTN).is_disabled(), "Klipper not ready: the button is greyed out")
        await pg.click(TILE)
        try:
            await pg.wait_for_function("(()=>{const e=document.querySelector('#mstNo');"
                                       "return !!e&&/Klipper is not ready/.test(e.textContent)})()", timeout=8000)
        except Exception:
            pass
        check("Klipper is not ready" in await pg.inner_text(CARD)
              and await pg.inner_text("#mstLine") == "MOTIONCAL_STEP_CHECK IN_PRINT=1",
              "its report says so, and still gives the line for the end G-code")
        post("/printer/firmware_restart")
        await pg.wait_for_timeout(2500)
        await open_tab(pg)
        check(await pg.locator(BTN).is_enabled(), "ready again: the button is back")

        # ---- wording
        await open_report(pg)
        src = await pg.content()
        card = (await pg.inner_text("#t-mech")).lower()
        check(not any(w in card for w in ("real printer", "untested", "simulated")),
              "nothing on the tab about where the check has or has not run")
        check("mst_tol" in src, "the page holds the dialog help")
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("bad:", FAILS or "none", "errors:", errs or "none")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
