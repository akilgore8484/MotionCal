"""Mechanics tab, the lost-steps check (0.43.0).

Usage: mech_steps_view.py PORT DATA_DIR

On the mock printer (test/web/mock_mech_steps.py: CoreXY, X sensorless):
  the card: what the check does, Start, "no check yet", the sizes a shift has
  on this printer, the note about sensorless homing, the line for the end
  G-code with Copy and what it does to a hot nozzle and a print, card help;
  the start dialog: opens with Cancel in focus, help on both options, a value
  the command would refuse is not sent, what is sent;
  the results: nothing lost, position lost (with the rule of thumb), unclear;
  the table (newest first, ten at most, signs, "at the end of a print");
  a printer whose homing macro homes Z (the line is said not to run, and the
  start dialog says to take the print off the bed first);
  a printer the check does not cover; Klipper not ready (no Start);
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
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector(CARD + " #mstLine", timeout=8000)
    await pg.wait_for_timeout(300)


async def run_check(pg, tol=None, hop=None):
    """Start a check through the dialog and wait until its result is on the card."""
    before = len(sent())
    await pg.click("#mstGo")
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
    rows = await pg.locator("#mstTable tr").count()
    for _ in range(60):
        await pg.wait_for_timeout(250)
        n = await pg.locator("#mstTable tr").count()
        if n > rows or (rows >= 11 and not await pg.evaluate("S&&S.busy")):
            break
    await pg.wait_for_timeout(600)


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

        # ---- the card before any check
        text = await pg.inner_text(CARD)
        check("Lost-steps check" in await pg.inner_text(CARD + " > h2"), "the card has its title")
        check("homes X and Y again and compares" in text and "before" in text,
              "the card says what the check does and when to run it")
        check(await pg.locator("#mstGo").is_enabled(), "Start can be pressed on a homed, idle printer")
        check(await pg.inner_text("#mstGoWhy") == "", "no reason is shown beside an enabled Start")
        check("No check has been made yet." in text, "no result yet is said")
        check(await pg.locator("#mstTable").count() == 0, "no table without checks")
        check("four full steps are 0.80 mm" in text and "a belt tooth is 2.00 mm" in text,
              "the sizes a shift has on this printer")
        check("X homes without a switch (sensorless)" in text, "sensorless homing is named for X only")
        check(await pg.inner_text("#mstLine") == "MOTIONCAL_STEP_CHECK IN_PRINT=1",
              "the exact line for the end G-code")
        check(all(w in text for w in ("PRINT_END", "before the toolhead parks", "motors are switched off",
                                      "lifts Z by 5 mm", "stays lifted", "still hot",
                                      "never raises an error during a print")),
              "where the line goes and what it does to a hot nozzle and a print")
        heat = await pg.inner_text("#mstHeat")
        check("Put TURN_OFF_HEATERS before the line." in heat and "homing fails" in heat
              and "stops at its next move" in heat, "the heaters go off before the line, and why")
        check(await pg.locator("#mstMacro").count() == 0, "no macro warning on a printer with plain homing")
        await pg.click("#mstCopy")
        await pg.wait_for_timeout(400)
        check("Copied" in await pg.inner_text("#banner"), "Copy puts the line on the clipboard")
        # card help
        check(await pg.locator(CARD + " > h2 .hbtn").count() == 1, "the card has an ⓘ")
        await pg.click(CARD + " > h2 .hbtn")
        await pg.wait_for_timeout(300)
        hb = await pg.inner_text(CARD + ' .helpbox[data-helpbox="mech_steps"]')
        check(all(w in hb for w in ("How it measures", "How to read it", "rule of thumb", "When to run it",
                                    "What it cannot show", "During a print")),
              "card help: how it measures, how to read it, what next, limits")
        await pg.click(CARD + " > h2 .hbtn")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-empty.png"), full_page=True)

        # ---- the start dialog
        await pg.click("#mstGo")
        await pg.wait_for_selector("#confirm[open]")
        check(await pg.inner_text("#cfTitle") == "Lost-steps check", "the dialog has the check's name")
        check(await pg.evaluate("document.activeElement&&document.activeElement.id") == "cfNo",
              "the dialog opens with Cancel in focus")
        body = await pg.inner_text("#cfBody")
        check("home twice" in body and "comes back" in body, "the dialog says what will move")
        check("what lies on the bed can stay" in body and await pg.locator("#mstBedClear").count() == 0,
              "plain homing: what lies on the bed can stay")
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
        await pg.click("#mstGo")
        await pg.wait_for_selector("#confirm[open]")
        await pg.fill("#mstTol", "9")
        await pg.click("#cfYes")
        await pg.wait_for_timeout(500)
        check(await pg.locator("#confirm[open]").count() == 0 and sent() == []
              and "Not started: the tolerance must be between" in await pg.inner_text("#banner"),
              "a tolerance out of range is not sent, and the reason is said")
        await pg.click("#mstGo")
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
        last = await pg.inner_text("#mstLast")
        check("nothing lost" in last and "Nothing lost: the toolhead was where Klipper thought it was" in last,
              "first check: nothing lost")
        check("homing repeats to 0.02 mm" in last, "how well homing repeats is said")
        check(await pg.locator("#mstTable tr").count() == 2, "the table has one check")
        check(await pg.locator("#mstNone").count() == 0, "'no check yet' is gone")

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
        # the options are remembered in the dialog
        await pg.click("#mstGo")
        await pg.wait_for_selector("#confirm[open]")
        check((await pg.input_value("#mstTol"), await pg.input_value("#mstHop")) == ("0.05", "3"),
              "the options are remembered")
        await pg.click("#cfNo")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-lost.png"), full_page=True)

        await run_check(pg, tol="", hop="")
        last = await pg.inner_text("#mstLast")
        check("unclear" in last and "Unclear:" in last and "Run the check again" in last, "third check: unclear")
        check(await pg.locator("#mstLast .pill.warn").count() == 1, "an amber pill for unclear")

        # ---- ten at most, and a check made at the end of a print
        for k in range(12):
            steps.add(DATA, {"time": time.time() + k, "in_print": True, "verdict": "none", "x": -0.01 * k,
                             "y": 0.0, "scatter_x": 0.01, "scatter_y": 0.0, "repeat": 0.01,
                             "headline": "Nothing lost (written by the test, %d)." % k, "cause": [], "next": [],
                             "notes": ["Z was lifted by 2.0 mm instead of 5.0 mm: there is no more room below the top of Z."]})
        await pg.click("nav button[data-tab=overview]")
        await open_tab(pg)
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
        check(all(v <= 1 for v in wide.values()), "no theme makes the card overflow %s" % wide)
        await pg.evaluate("t=>{document.documentElement.dataset.theme=t}", THEMES[0])
        await pg.set_viewport_size({"width": 390, "height": 800})
        await pg.wait_for_timeout(400)
        over = await pg.evaluate("document.documentElement.scrollWidth-window.innerWidth")
        check(over <= 1, "phone width: the page does not scroll sideways (%s px)" % over)
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-phone.png"), full_page=True)
        await pg.set_viewport_size({"width": 1240, "height": 900})

        # ---- a homing macro that homes Z; a printer that is not covered; Klipper not ready
        get("/mock/fault?mech_steps=macro")
        await pg.click("nav button[data-tab=overview]")
        await open_tab(pg)
        t = await pg.inner_text("#mstMacro")
        check("will not run during a print" in t and "homes Z" in t and "macro" in t,
              "a homing macro that homes Z: the line is said not to run in a print")
        check(await pg.locator("#mstGo").is_enabled(), "the check from the dashboard stays possible")
        # ... but its dialog says that the print has to come off the bed first
        await pg.click("#mstGo")
        await pg.wait_for_selector("#confirm[open]")
        body = await pg.inner_text("#cfBody")
        check(await pg.inner_text("#mstBedClear") == "Take the print off the bed first."
              and "also moves Z (it homes Z (G28 Z))" in body and "come down onto" in body,
              "a homing macro that homes Z: the dialog says to take the print off first: %s" % body[-150:])
        check("can stay" not in body, "and no longer says that what lies on the bed can stay")
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "mech-steps-dialog-macro.png"))
        await pg.click("#cfNo")
        await pg.wait_for_timeout(300)
        get("/mock/fault?mech_steps=none")
        await pg.click("nav button[data-tab=overview]")
        await pg.click("nav button[data-tab=mech]")
        await pg.wait_for_selector("#mstNo", timeout=8000)
        check("delta printers are not covered" in await pg.inner_text("#mstNo")
              and await pg.locator("#mstGo").count() == 0 and await pg.locator("#mstLine").count() == 0,
              "a printer that is not covered: the reason, no Start, no line")
        get("/mock/fault?mech_steps=")
        post("/printer/emergency_stop")
        await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=overview]")
        await pg.click("nav button[data-tab=mech]")
        try:
            await pg.wait_for_function("(()=>{const e=document.querySelector('#mstNo');"
                                       "return !!e&&/Klipper is not ready/.test(e.textContent)})()", timeout=8000)
        except Exception:
            pass
        check("Klipper is not ready" in await pg.inner_text(CARD) and await pg.locator("#mstGo").count() == 0,
              "Klipper not ready: said, and no Start")
        post("/printer/firmware_restart")
        await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=overview]")
        await open_tab(pg)
        check(await pg.locator("#mstGo").is_enabled(), "ready again: Start is back")

        # ---- wording
        src = await pg.content()
        card = (await pg.inner_text(CARD)).lower()
        check(not any(w in card for w in ("real printer", "untested", "simulated", "experimental")),
              "nothing on the card about where the check has or has not run")
        check("mst_tol" in src, "the page holds the dialog help")
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("bad:", FAILS or "none", "errors:", errs or "none")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
