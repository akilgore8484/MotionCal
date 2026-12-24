"""0.40.1: the extruder's driver and motor on the Drivers tab.

Three made-up printers (test/web/mock_drivers.py, MOCK_EXTRUDER):
  orbiter   a TMC2209 on a toolhead board set as a small direct-drive
            extruder's maker says, a second extruder and an
            [extruder_stepper] that have no card
  autotune  the same in StealthChop with a CoolStep threshold, under TMC
            Autotune, with a chopper setting that breaks a rule
  none      an extruder without a TMC driver

Checked: the extruder has the motion motors' card; its speeds are filament
speeds with the flow; the rules of a motion axis are left out and named;
StealthChop and CoolStep are no fault here; 0.40.2: StealthChop while the
motor turns gets a hint with what Klipper's documentation says (not for
SpreadCycle, not for StealthChop at standstill only); the motor picker and "Use these
settings" work for it by itself through the waiting list; TMC Autotune has to
be switched off before a save; extruder motors without a card are listed with
the reason. Reading changes nothing.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8769
MODE = sys.argv[2] if len(sys.argv) > 2 else "orbiter"
SHOTS = os.environ.get("MC_SHOTS", "/tmp/exd_shots")
THEME = os.environ.get("MC_THEME", "") or "instrument"
ORBITER = "ldo-36sth20-1004ahg(xh)"
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:600]))
    if not ok:
        FAILS.append(name)


def applied():
    with urllib.request.urlopen("http://127.0.0.1:%d/mock/applied" % PORT) as r:
        return json.load(r)["applied"]


def drv(query):
    with urllib.request.urlopen("http://127.0.0.1:%d/mock/drv?%s" % (PORT, query)) as r:
        return json.load(r)


def card(st):
    return '#t-drivers [data-drv="%s"]' % st


E = card("extruder")


async def look(pg, name):
    """No sideways overflow, no invisible text; a screenshot per theme."""
    sw, cw = await pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
    check("%s: no sideways overflow" % name, sw <= cw + 1, (sw, cw))
    bad = await pg.evaluate("""[...document.querySelectorAll('#t-drivers .card *')].filter(e=>{
        const s=getComputedStyle(e);return e.children.length===0&&e.textContent.trim()&&s.color===s.backgroundColor}).length""")
    check("%s: no text the colour of its background" % name, bad == 0, bad)
    await pg.screenshot(path=os.path.join(SHOTS, "extdrv_%s_%s.png" % (MODE, name)), full_page=True)
    await pg.locator("#t-drivers .drv-intro").screenshot(
        path=os.path.join(SHOTS, "extdrv_%s_%s_intro.png" % (MODE, name)))
    if await pg.locator(E).count():
        await pg.locator(E).screenshot(path=os.path.join(SHOTS, "extdrv_%s_%s_card.png" % (MODE, name)))


async def orbiter(pg):
    check("a card for the extruder, after the motion motors",
          await pg.evaluate("[...document.querySelectorAll('#t-drivers .drv-card')].map(c=>c.dataset.drv)")
          == ["stepper_x", "stepper_y", "stepper_z", "stepper_z1", "extruder"])
    check("reading the report sent nothing to the printer", applied() == [], applied())
    e = await pg.inner_text(E)
    check("title names the driver", "extruder · TMC2209" in await pg.inner_text(E + " h2"))
    facts = await pg.inner_text(E + " .drv-facts")
    check("facts: mode, run and hold current as they are",
          "Mode SpreadCycle" in facts and "Run current 0.85 A, hold 0.1 A" in facts, facts)
    check("facts: filament per motor turn, with the volume",
          "Feeds 4.69 mm of filament per motor turn (11.3 mm³ with 1.75 mm filament)" in facts, facts)
    check("the motion motors have no such line",
          "of filament" not in await pg.inner_text(card("stepper_x") + " .drv-facts"))
    # 0.40.3: the extruder's card carries no label about where it has been run, and no empty pill in its place
    head_pills = await pg.locator(E + " .drv-head .pill").all_inner_texts()
    check("no label about where the card has run, and no empty pill",
          "real printer" not in (await pg.inner_text(E)).lower() and head_pills
          and all(t.strip() for t in head_pills), head_pills)
    check("the maker's settings break no rule", "nothing against the rules" in await pg.inner_text(E + " .drv-head"))
    caps = " | ".join(await pg.locator(E + " .drv-caps li").all_inner_texts())
    check("what belongs to a motion axis is not among the capabilities",
          "Phase correction" not in caps and "sensorless homing" not in caps and "StealthChop (quiet mode)" in caps, caps)
    xcaps = " | ".join(await pg.locator(card("stepper_x") + " .drv-caps li").all_inner_texts())
    check("a motion motor still has both lines", "Phase correction" in xcaps and "sensorless homing" in xcaps)
    na = await pg.locator(E + " .exd-not li").all_inner_texts()
    check("'Not applied to an extruder' names five things with the reason",
          len(na) == 5 and any(t.startswith("Phase correction: MotionCal corrects the X and Y motors only") for t in na)
          and any("an extruder has no home position" in t for t in na)
          and any(t.startswith("CoolStep: no advice") for t in na)
          and any("millimetres of filament per second" in t for t in na), na)
    check("the list no longer says StealthChop gets no note (0.40.2)",
          any(t.startswith("A required chopper mode: X and Y need SpreadCycle for phase correction") and
              "gets a hint with what Klipper's documentation says about it, not a warning" in t for t in na)
          and not any("does not warn about either" in t for t in na), na)
    check("the motion motors have no such list", not await pg.locator(card("stepper_x") + " .exd-not").count())
    find = await pg.inner_text(E + " .drv-find")
    check("no check speaks of phase correction or homing", "hase correction" not in find and "homing" not in find, find)
    check("hysteresis: left to the extruder's own measured test",
          "The extruder driver tune (Experimental)" in e and "measured driver test" not in e, e[-1500:])
    now = await pg.inner_text(E + " .drv-two")
    check("speed rows: StealthChop off, CoolStep off, no stall detection wording",
          "never (StealthChop is switched off)" in now and "CoolStep above" in now and "stall detection above" not in now, now)

    await stealth_hint(pg)

    # help
    check("an info icon on the card and on every section heading",
          await pg.locator(E + " > h2 > .hbtn").count() == 1 and await pg.locator(E + " h3 > .hbtn").count() == 6,
          await pg.locator(E + " h3 > .hbtn").count())
    await pg.click(E + " > h2 > .hbtn")
    hb = await pg.inner_text(E + " .helpbox")
    check("card help is the extruder's", "Speeds are filament speeds" in hb and "always changed by itself" in hb
          and "Only the first extruder has a card so far." in hb and "real printer" not in hb.lower()
          and "no printer has shown this card" not in hb, hb)
    check("card help: when the StealthChop hint shows, and its source",
          "the card shows a hint, not a warning" in hb and "Klipper's documentation, TMC drivers page" in hb
          and "gets no hint" in hb and "does not warn about either" not in hb, hb)
    await pg.click(E + " > h2 > .hbtn")
    await pg.click(E + " h3:has-text('Not applied to an extruder') .hbtn")
    hb = await pg.inner_text(E + " .helpbox")
    check("help for the list opens in place", "left out here instead of being shown as warnings" in hb
          and "It is a hint, not a warning, and nothing is changed because of it" in hb, hb)
    await pg.click(E + " h3:has-text('Not applied to an extruder') .hbtn")

    # extruder motors without a card
    intro = await pg.inner_text("#t-drivers .drv-intro")
    check("the second extruder and the extra extruder motor are listed with the reason",
          "Extruder motors without a card" in intro
          and "extruder1: not covered yet (MotionCal shows the first extruder only)." in intro
          and "extruder_stepper feeder: not covered yet (an extra extruder motor)." in intro, intro)
    check("that list has an info icon", await pg.locator("#t-drivers .drv-intro h3.exd-h > .hbtn").count() == 1)
    check("the motor without a TMC driver is still named apart", "No TMC driver to read on: stepper_z2" in intro)
    await look(pg, THEME)

    # the motor picker offers the extruder's motor
    check("nothing to change, so Use is greyed out with the reason",
          await pg.is_disabled(E + " [data-drv-use]") and "Nothing to change" in e)
    await pg.fill(E + " .mot-q", "36sth20-1004")
    check("the list offers the small extruder motor", await pg.locator(E + ' [data-mot-use="%s"]' % ORBITER).count() == 1)
    await pg.click(E + ' [data-mot-use="%s"]' % ORBITER)
    await pg.wait_for_selector(E + ' [data-drv-motor="%s"]' % ORBITER, timeout=15000)
    a = applied()
    check("choosing it sends driver_motor for the extruder, onto the waiting list",
          len(a) == 1 and a[0].startswith("MOTIONCAL_DRIVER_MOTOR") and "STEPPER=extruder" in a[0]
          and ("MOTOR=" + ORBITER) in a[0].replace('"', "") and "QUEUE=1" in a[0], a)
    bar = await pg.inner_text("#pendBar")
    check("the waiting list names it", ("extruder: motor " + ORBITER) in bar, bar)
    e = await pg.inner_text(E)
    check("the card works with that motor, still nothing against the rules",
          "waiting to be saved" in e and "nothing against the rules" in await pg.inner_text(E + " .drv-head"), e[:500])
    check("no motion motor was offered the same motor by this",
          not await pg.locator(card("stepper_x") + ' [data-drv-motor="%s"]' % ORBITER).count())

    # a motion motor's dialog does not offer the extruder
    await pg.click(card("stepper_z") + " [data-drv-use]")
    await pg.wait_for_selector("#xsDlg[open]")
    sel = await pg.inner_text("#drvSel")
    check("a motion motor's dialog does not offer the extruder", "extruder" not in sel and "stepper_z" in sel, sel)
    check("and keeps its phase correction note", "Phase correction is held back" in await pg.inner_text("#xsNote"))
    await pg.click("#xsNo")

    for t in ("slate", "titanium", "duotone", "machined", "clean", "instrument"):
        if t == THEME:
            continue
        await pg.evaluate("setTheme('%s')" % t)
        await pg.wait_for_selector(E)
        await pg.wait_for_timeout(500)
        await look(pg, t)
    await pg.evaluate("setTheme('%s')" % THEME)
    await pg.set_viewport_size({"width": 390, "height": 844})
    await pg.wait_for_timeout(600)
    await look(pg, "390px")


HINT = ("Klipper's documentation says SpreadCycle generally gives more torque and better positional "
        "accuracy, and that StealthChop may or may not be adequate for an extruder. If the extruder clicks "
        "or under-extrudes, switch to SpreadCycle.")


async def redraw(pg, want_mode):
    await pg.evaluate("renderDrivers()")
    await pg.wait_for_function(
        "(a) => { const c = document.querySelector(a[0]); return c && c.innerText.includes(a[1]) }",
        arg=[E + " .drv-facts", "Mode " + want_mode], timeout=10000)


async def stealth_hint(pg):
    """0.40.2: a hint on the extruder's card when StealthChop is active while
    the motor turns; none for SpreadCycle or for StealthChop at standstill
    only. The driver's fields are changed in the mock, then the card is read
    again; at the end they are as before."""
    hint = E + " .drv-find .t:has-text('StealthChop is on for the extruder')"
    check("SpreadCycle: no StealthChop hint", await pg.locator(hint).count() == 0)
    sent = len(applied())

    # StealthChop at standstill only (stealthchop_threshold: 0 on a TMC2209)
    drv("set=extruder:en_spreadcycle=0,tpwmthrs=1048575")
    await redraw(pg, "SpreadCycle, StealthChop at standstill")
    head = await pg.inner_text(E + " .drv-head")
    check("standstill only: no hint, still nothing against the rules",
          await pg.locator(hint).count() == 0 and "nothing against the rules" in head, head)
    await pg.locator(E).screenshot(path=os.path.join(SHOTS, "hint_standstill_%s.png" % THEME))

    # StealthChop at every speed (stealthchop_threshold: 999999)
    drv("set=extruder:en_spreadcycle=0,tpwmthrs=0")
    await redraw(pg, "StealthChop")
    head = await pg.inner_text(E + " .drv-head")
    check("StealthChop while turning: one hint, no warning, and not 'nothing against the rules'",
          "1 hint" in head and "warning" not in head and "nothing against the rules" not in head, head)
    find = await pg.inner_text(E + " .drv-find")
    check("the hint: the agreed words", "StealthChop is on for the extruder" in find and HINT in find, find)
    check("the hint: its source is Klipper's documentation",
          "Source: Klipper's documentation, TMC drivers page (docs/TMC_Drivers.md" in find, find)
    pill = await pg.evaluate("""a => { const t = Array.from(document.querySelectorAll(a + ' .drv-find .t'))
        .find(x => x.textContent.startsWith('StealthChop is on for the extruder'));
        const p = t.parentElement.previousElementSibling; return [p.textContent, p.className] }""", E)
    check("the hint carries the Hint pill, not the Warning one", pill[0] == "Hint" and "drv-note" in pill[1]
          and "warn" not in pill[1], pill)
    prop = await pg.inner_text(E)
    check("nothing is proposed because of it: Use stays greyed out, the mode is not among the settings to change",
          await pg.is_disabled(E + " [data-drv-use]") and "en_spreadcycle" not in prop and "tpwmthrs" not in prop,
          prop[-600:])
    x = await pg.inner_text(card("stepper_x"))
    check("the motion motors have no such hint", "for the extruder" not in x and "Klipper's documentation says" not in x)
    await look(pg, "hint_" + THEME)
    await pg.locator(E).screenshot(path=os.path.join(SHOTS, "hint_always_%s.png" % THEME))

    # StealthChop below a speed threshold
    drv("set=extruder:en_spreadcycle=0,tpwmthrs=200")
    await redraw(pg, "StealthChop")
    find = await pg.inner_text(E + " .drv-find")
    now = await pg.inner_text(E + " .drv-two")
    check("below a threshold: the hint names the filament speed and the flow the card shows",
          "StealthChop is on for the extruder below 5.5 mm/s of filament (13 mm³/s of flow with 1.75 mm filament)" in find
          and "Above that speed the driver runs SpreadCycle. " + HINT in find
          and "5.5 mm/s of filament (13 mm³/s of flow with 1.75 mm filament)" in now, (find, now))
    check("below a threshold: still a hint", "1 hint" in await pg.inner_text(E + " .drv-head"))
    await pg.locator(E).screenshot(path=os.path.join(SHOTS, "hint_threshold_%s.png" % THEME))

    # back to SpreadCycle, as the maker's sheet has it
    drv("set=extruder:en_spreadcycle=1,tpwmthrs=1048575")
    await redraw(pg, "SpreadCycle")
    check("back in SpreadCycle: the hint is gone", await pg.locator(hint).count() == 0
          and "nothing against the rules" in await pg.inner_text(E + " .drv-head"))
    check("looking at all this sent nothing to the printer", len(applied()) == sent, applied()[sent:])


async def autotune(pg):
    e = await pg.inner_text(E)
    head = await pg.inner_text(E + " .drv-head")
    # 0.40.2: StealthChop while the motor turns is a hint of its own, next to the CoolStep one
    check("StealthChop and an active CoolStep: no warning, two hints",
          "Mode StealthChop" in e and "warning" not in head and "2 hints" in head, head)
    find = await pg.inner_text(E + " .drv-find")
    check("the StealthChop hint is there with its words",
          "StealthChop is on for the extruder" in find and HINT in find, find)
    check("CoolStep: a hint in filament speed and flow, no advice, no phase correction",
          "CoolStep is active above about 0.3 mm/s of filament (0.7 mm³/s of flow with 1.75 mm filament)" in find
          and "gives no advice for or against CoolStep" in find and "hase correction" not in find, find)
    now = await pg.inner_text(E + " .drv-two")
    check("speed rows in filament terms",
          "at every speed" in now and "0.3 mm/s of filament (0.7 mm³/s of flow with 1.75 mm filament)" in now, now)
    check("autotune named on the card", "TMC autotune sets this driver at every start" in e)
    check("no 'Keep CoolStep' box because of the extruder alone: the proposal never touches it there",
          "kept: on an extruder MotionCal gives no advice" in e, e[-900:])
    x = await pg.inner_text(card("stepper_x"))
    check("on X an active CoolStep is still a warning in toolhead speed",
          "CoolStep is active above about 4.0 mm/s (semin 2)" in x and "of filament" not in x)
    check("still nothing to change", await pg.is_disabled(E + " [data-drv-use]"))
    await look(pg, THEME)

    # a chopper setting that breaks a rule of Trinamic's
    drv("set=extruder:toff=1,tbl=1")
    await pg.evaluate("renderDrivers()")
    await pg.wait_for_function("document.querySelector('%s .drv-head').innerText.includes('2 warnings')" % E, timeout=10000)
    e = await pg.inner_text(E)
    check("broken chopper rules are warnings on an extruder too, and only the off time is proposed",
          "toff 1 is used with too short a blank time (tbl 1)" in e
          and "Chopper frequency is above the recommended band" in e
          and await pg.locator(E + " .drv-tab tr.chg").count() == 1, e[:600])
    await pg.click(E + " [data-drv-use]")
    await pg.wait_for_selector("#xsDlg[open]")
    body = await pg.inner_text("#xsBody")
    check("dialog is the extruder's alone", "extruder" in await pg.inner_text("#xsTitle")
          and await pg.locator("#drvSel input").count() == 1 and "stepper_" not in await pg.inner_text("#drvSel"),
          await pg.inner_text("#drvSel"))
    check("dialog: no label; the settings are worked out, not measured; and what to watch",
          "real printer" not in body.lower() and "not measured on your printer" in body
          and "Watch and listen to the extruder on the first print afterwards and keep the emergency stop within reach" in body,
          body[:400])
    note = await pg.inner_text("#xsNote")
    check("dialog: says phase correction is not affected", "no part in phase correction" in note
          and "held back" not in note, note)
    check("dialog: the plan", (await pg.inner_text("#xsWill")).strip() == "SET_TMC_FIELD for extruder: toff 3",
          await pg.inner_text("#xsWill"))
    check("dialog: emergency stop", await pg.is_visible("#xsDlg [data-estop]"))
    check("autotune box, and no save while it is on",
          "TMC autotune is set up for extruder" in body and await pg.is_disabled("#xsSave")
          and (await pg.inner_text("#xsApply")).strip() == "Use until restart")
    await pg.check("#drvAt")
    check("after ticking: can be saved, and the plan says so", not await pg.is_disabled("#xsSave")
          and "TMC autotune is switched off for extruder" in await pg.inner_text("#xsWill"))
    await pg.screenshot(path=os.path.join(SHOTS, "extdrv_autotune_dialog.png"))
    await pg.click("#xsSave")
    await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('Saved and confirmed')", timeout=25000)
    res = await pg.inner_text("#cfgResult")
    check("saved through the waiting list and confirmed after the restart",
          "extruder: MotionCal driver settings (toff 3); TMC autotune off" in res, res)
    a = applied()
    check("the commands: DRIVER_SET for the extruder alone with the switch-off, then one save",
          len(a) == 2 and a[0].startswith("MOTIONCAL_DRIVER_SET") and "STEPPER=extruder " in a[0] + " "
          and "AUTOTUNE_OFF=1" in a[0] and "SAVE=1" in a[0] and "CONFIRM=1" in a[0]
          and a[1].startswith("MOTIONCAL_SAVE_PENDING"), a)
    await pg.wait_for_function("!document.querySelector('%s').innerText.includes('TMC autotune sets this driver')" % E, timeout=15000)
    e = await pg.inner_text(E)
    check("after the save: autotune off, the rule kept, nothing left to change",
          "toff and tbl fit together" in e and "Nothing to change" in e, e[:500])
    check("X is as it was: its autotune is still on", "TMC autotune sets this driver at every start" in await pg.inner_text(card("stepper_x")))


async def none(pg):
    names = await pg.evaluate("[...document.querySelectorAll('#t-drivers .drv-card')].map(c=>c.dataset.drv)")
    check("no card for an extruder without a TMC driver", names == ["stepper_x", "stepper_y", "stepper_z", "stepper_z1"], names)
    intro = await pg.inner_text("#t-drivers .drv-intro")
    check("it is listed with the reason",
          "extruder: not covered yet (it has no TMC driver that MotionCal can read)." in intro, intro)
    check("nothing was sent", applied() == [])
    await look(pg, THEME)


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(1500)
        await pg.click("nav button[data-tab=drivers]")
        await pg.wait_for_selector(card("stepper_z1"), timeout=20000)
        await pg.wait_for_timeout(600)
        await {"orbiter": orbiter, "autotune": autotune, "none": none}[MODE](pg)
        check("no page errors", not errs, errs[:5])
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
