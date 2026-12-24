"""0.40.0: the Drivers tab. Reading the report changes nothing; each driver's
limits are shown with their reason; the findings name their source; the
proposal goes through the waiting list and TMC Autotune has to be switched
off before a save; the motor picker inside the real view sends its command
and the card then works with that motor. Mock printer (mock4 data) with the
made-up motors of test/web/mock_drivers.py."""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8769
SHOTS = os.environ.get("MC_SHOTS", "/tmp/drv_shots")
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:500]))
    if not ok:
        FAILS.append(name)


def applied():
    with urllib.request.urlopen("http://127.0.0.1:%d/mock/applied" % PORT) as r:
        return json.load(r)["applied"]


def drv(query):
    """Steer the mock's drivers: motors on/off, busy, a clock for the TMC2660."""
    with urllib.request.urlopen("http://127.0.0.1:%d/mock/drv?%s" % (PORT, query)) as r:
        return json.load(r)


def card(st):
    return '#t-drivers [data-drv="%s"]' % st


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

        # the tab: under Tools, after History, before the Experimental group
        order = await pg.evaluate("[...document.querySelectorAll('#tabs > *')].map(e=>e.dataset.tab||e.textContent.trim())")
        i = order.index("drivers") if "drivers" in order else -1
        check("Drivers entry in the navigation after History, under Tools",
              i > 0 and order[i - 1] == "history" and order.index("Tools") < i < order.index("Experimental"), order)
        await pg.click("nav button[data-tab=drivers]")
        await pg.wait_for_selector(card("stepper_z1"), timeout=20000)
        await pg.wait_for_timeout(600)
        check("one card per motor with a TMC driver", await pg.locator("#t-drivers .drv-card").count() == 5)
        intro = await pg.inner_text("#t-drivers .drv-intro")
        check("the motor without a TMC driver is named", "stepper_z2" in intro and "can still be measured" in intro, intro)
        check("the page says that looking changes nothing", "changes nothing on the printer" in intro)
        check("reading the report sent nothing to the printer", applied() == [], applied())

        # 0.41.0: on CoreXY the X and Y motors' drivers are compared with each other
        check("CoreXY pair: no card while the X and Y drivers are set alike",
              await pg.locator("#drvPair").count() == 0)
        drv("set=stepper_y:tbl=1,tpfd=0,intpol=1")
        drv("set=stepper_x:intpol=0")
        drv("current=stepper_y:1.2")
        drv("microsteps=stepper_y:32")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_selector("#drvPair", timeout=15000)
        pair = await pg.inner_text("#drvPair")
        check("CoreXY pair: one warning card, above the motors' cards",
              await pg.locator("#drvPair").count() == 1 and "Warning" in pair
              and "The CoreXY motors' drivers are set differently" in pair
              and await pg.evaluate("document.querySelector('#drvPair').compareDocumentPosition("
                                    "document.querySelector('#t-drivers .drv-card')) & 4") == 4, pair[:300])
        rows = await pg.evaluate("[...document.querySelectorAll('#drvPair table tr')].map(r=>[...r.children].map(c=>c.textContent.trim()))")
        check("CoreXY pair: every difference in plain words, one column per motor",
              rows == [["What differs", "stepper_x", "stepper_y"],
                       ["Run current", "1.40 A", "1.20 A"],
                       ["Microsteps", "16", "32"],
                       ["Interpolation to 256 microsteps", "off", "on"],
                       ["Chopper blank time (tbl)", "2", "1"],
                       ["Passive fast decay (tpfd)", "4", "0"]], rows)
        check("CoreXY pair: says why it matters on CoreXY",
              "On CoreXY both motors drive both axes" in pair
              and "can come from the drivers instead of the belts" in pair
              and "undefined" not in pair and "NaN" not in pair and "null" not in pair, pair)
        check("CoreXY pair: the card has its help", await pg.locator("#drvPair .hbtn").count() == 1)
        await pg.click("#drvPair .hbtn")
        await pg.wait_for_timeout(400)
        helptext = await pg.evaluate("document.body.innerText")
        check("CoreXY pair: the help says what is compared and that Cartesian printers are not checked",
              "both motors drive both axes" in helptext and "MotionCal's own choice" in helptext
              and "On a Cartesian printer each motor drives its own axis" in helptext)
        await pg.click("#drvPair .hbtn")        # and close it again
        check("CoreXY pair: reading it sent nothing to the printer", applied() == [], applied())
        for t in ("slate", "titanium", "duotone", "machined", "clean", "instrument"):
            await pg.evaluate("setTheme('%s')" % t)
            await pg.wait_for_selector("#drvPair")
            await pg.wait_for_timeout(400)
            bad = await pg.evaluate("""[...document.querySelectorAll('#drvPair *')].filter(e=>{
                const s=getComputedStyle(e);return e.children.length===0&&e.textContent.trim()&&s.color===s.backgroundColor}).length""")
            check("CoreXY pair, %s: readable" % t, bad == 0, bad)
            await pg.locator("#drvPair").screenshot(path=os.path.join(SHOTS, "drivers_pair_%s.png" % t))
        drv("kin=cartesian")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_function("!document.querySelector('#drvPair')", timeout=15000)
        check("Cartesian printer with the same differences: no warning",
              await pg.locator("#drvPair").count() == 0
              and await pg.locator("#t-drivers .drv-card").count() == 5)
        drv("kin=corexy")
        drv("set=stepper_y:tbl=2,tpfd=4,intpol=0")
        drv("current=stepper_y:1.4")
        drv("microsteps=stepper_y:16")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_function("!document.querySelector('#drvPair')", timeout=15000)
        await pg.wait_for_selector(card("stepper_z1"))
        check("CoreXY pair: gone again once the drivers are set alike", await pg.locator("#drvPair").count() == 0)

        # TMC2209 as the Voron 0.2 was found
        z = await pg.inner_text(card("stepper_z"))
        check("2209: two warnings and a hint counted", "2 warnings" in z and "1 hint" in z, z[:300])
        check("2209: toff 1 / tbl 1 warning with its source",
              "toff 1 is used with too short a blank time (tbl 1)" in z and "Source: TMC2209 datasheet rev. 1.09, section 5.5.1" in z)
        check("2209: chopper frequency above the band, marked as an estimate",
              "Chopper frequency is above the recommended band" in z and "estimate" in z)
        check("2209 in SpreadCycle: semin set, but no CoolStep warning",
              "semin is set but CoolStep cannot act" in z and "only in StealthChop" in z and "CoolStep is active" not in z)
        # 0.40.1: the TMC2660 formula is for TMC2660 drivers only
        check("2209: hysteresis is not judged; the card says what its own datasheet says and what is set",
              "Not checked" in z and "Trinamic gives no hysteresis formula for this driver" in z
              and "around 4 normally fits" in z and "TMC2209 datasheet rev. 1.09, section 7.1" in z
              and "Yours is 12 now" in z, z[:1500])
        check("2209: nothing from the TMC2660 datasheet on the card", "2660" not in z)
        # 0.40.3: no card says where MotionCal has or has not been run, and no empty pill is left behind
        pills = await pg.evaluate("[...document.querySelectorAll('#t-drivers .drv-head .pill')].map(p => p.textContent.trim())")
        check("2209: nothing about where MotionCal has run; every pill in a card's head has a text",
              "real printer" not in z.lower() and "On this driver type" not in z
              and len(pills) >= 3 and all(pills) and not any("real printer" in t.lower() for t in pills), pills)
        check("2209: the proposal changes the off time only (toff 1 to 3); semin is left alone",
              await pg.locator(card("stepper_z") + " .drv-tab tr.chg").count() == 1
              and "nearest off time" in z and "about 25 kHz" in z and "CoolStep cannot act as the driver is set" in z)
        no = await pg.locator(card("stepper_z") + " .drv-caps li.no").all_inner_texts()
        check("2209: what it cannot do is struck through with the reason",
              any("High-speed mode" in t and "Not here: this driver has no high-speed threshold" in t for t in no), no)
        check("2209: speeds worked out", "CoolStep and stall detection above" in z and "9.4 mm/s" in z)

        # TMC2208: limits visible, nothing to change, geared
        z1 = await pg.inner_text(card("stepper_z1"))
        no = " | ".join(await pg.locator(card("stepper_z1") + " .drv-caps li.no").all_inner_texts())
        check("2208: no StallGuard, no CoolStep, with reasons",
              "Stall detection" in no and "has no StallGuard" in no and "has no CoolStep" in no, no)
        check("2208: no label about where it has run; the head holds only what the checks found",
              "real printer" not in z1.lower()
              and await pg.locator(card("stepper_z1") + " .drv-head .pill", has_text="real printer").count() == 0
              and await pg.locator(card("stepper_z1") + " .drv-head .pill").count() == 1,
              await pg.locator(card("stepper_z1") + " .drv-head").inner_text())
        check("2208: Use is greyed out with the reason",
              await pg.is_disabled(card("stepper_z1") + " [data-drv-use]") and "Nothing to change" in z1)
        check("2208: geared motor hint and gear in the facts", "Geared motor" in z1 and "Gear 5:1" in z1)
        check("2208: StealthChop at every speed", "StealthChop below" in z1 and "at every speed" in z1)
        check("2208: chopper frequency shown but not judged", "not judged" in z1)

        # TMC2240 with TMC Autotune
        x = await pg.inner_text(card("stepper_x"))
        check("2240: no 'run on real printers' pill either",
              "real printer" not in x.lower()
              and await pg.locator(card("stepper_x") + " .drv-head .pill", has_text="real printer").count() == 0)
        # a plugin older than 0.40.3 still sends the text in `tested`: the page does not show it
        oldc = await pg.evaluate("""() => {const o=document.createElement('div');
            o.innerHTML=drvCard(Object.assign({},drvData.motors.stepper_z1,{tested:'not run on a real printer yet',tested_ok:false}))
              +drvCard(Object.assign({},drvData.motors.stepper_x,{tested:'run on real printers',tested_ok:true}))
              +drvCard(Object.assign({},drvData.motors.stepper_z,{tested:'phase calibration, verification and the input shaper test have run on a real printer; everything else here has not run on a real printer yet'}));
            return {text:o.textContent,empty:[...o.querySelectorAll('.pill')].filter(p=>!p.textContent.trim()).length,cards:o.querySelectorAll('.drv-card').length}}""")
        check("a report from an older plugin (tested: '...'): the text is not shown, no empty pill",
              oldc["cards"] == 3 and "real printer" not in oldc["text"].lower() and oldc["empty"] == 0, oldc["text"][:300])
        check("Use these settings…: no label pill next to the button",
              await pg.locator("#t-drivers .drv-use .pill").count() == 0)
        helps = await pg.evaluate("['tab_drivers','drv_about','drv_card','drv_caps','drv_now','drv_find','drv_mot','drv_prop'].map(k => HELP[k].h).join(' ')")
        check("the Drivers help texts say nothing about where MotionCal has run",
              "real printer" not in helps.lower() and "simulated printer" not in helps and "Use now, save later" in helps)
        # 0.40.1: no motor is switched on (as after a restart), so the firmware's
        # status has no temperature; the report read the driver itself
        st = drv("")
        check("2240: measured supply voltage, and the temperature although no motor is switched on",
              "24.3 V" in x and "measured by the driver" in x and "Driver temperature 41 °C" in x and st["enabled"] == [], (x[:300], st))
        check("the temperature came from the driver's own register", ["stepper_x", "ADC_TEMP"] in st["reads"], st)
        check("2240: hysteresis line cites the TMC2240's own datasheet",
              "Trinamic gives no hysteresis formula for this driver" in x and "TMC2240 datasheet, SpreadCycle chopper chapter, at table 14" in x
              and "2660" not in x, x[:1800])
        check("drivers without the sensor show no temperature line", "Driver temperature" not in z and "Driver temperature" not in z1)
        # the TMC2660: the one driver with the formula; no clock known, as on a real one
        e = await pg.inner_text(card("extruder"))
        check("2660: the formula is this driver's own; without a motor and a clock it says what is missing",
              "TMC2660" in e and "lower-limit formula says about the hysteresis" in e and "choose the motor below" in e
              and "no hysteresis formula for this driver" not in e, e[:1500])
        check("2240: autotune named", "TMC autotune sets this driver at every start" in x)
        check("2240 with a CoolStep threshold: active, a warning, switched off in the proposal",
              "CoolStep is active above about 4.0 mm/s" in x and "requires that StallGuard be tuned" in x
              and "(sgt 1)" in x and "CoolStep off: it is active now" in x)
        clash = await pg.evaluate("""[...document.querySelectorAll('#t-drivers .drv-card')].filter(c=>
            c.innerText.includes('CoolStep is active')&&[...c.querySelectorAll('.drv-tab tr')].some(r=>
              r.innerText.includes('CoolStep and stall detection above')&&/\\boff\\s*$/.test(r.innerText.trim()))).length""")
        check("never a CoolStep warning beside 'CoolStep and stall detection above: off'", clash == 0, clash)
        check("2240: fields Klipper cannot save are named", "Also set in this driver by another tool: faststandstill" in x)
        check("2240: no voltage entry when the driver measures it", not await pg.locator(card("stepper_x") + " [data-drv-volt]").count())
        y = await pg.inner_text(card("stepper_y"))
        check("2240 without findings: nothing against the rules", "nothing against the rules" in y)

        # help on the tab, the cards and the sections
        check("About this tab", await pg.locator("#t-drivers .tabhelp .hbtn").count() == 1)
        check("an info icon on every card", await pg.locator("#t-drivers .card > h2 > .hbtn").count() == 6)
        check("an info icon on every section heading", await pg.locator(card("stepper_z") + " h3 > .hbtn").count() == 5)
        await pg.click(card("stepper_z") + " h3:has-text('What MotionCal would set') .hbtn")
        hb = await pg.inner_text(card("stepper_z") + " .helpbox")
        check("help opens in place", "Only on a TMC2660, whose datasheet has a lower-limit formula" in hb
              and "measured driver test" in hb, hb)
        await pg.click(card("stepper_z") + " h3:has-text('What MotionCal would set') .hbtn")
        await pg.screenshot(path=os.path.join(SHOTS, "drivers_instrument.png"), full_page=True)

        # CoolStep is the user's choice
        await pg.check("#drvKeepCool")
        await pg.wait_for_function("!document.querySelector('%s').innerText.includes('CoolStep off')" % card("stepper_x"), timeout=10000)
        x = await pg.inner_text(card("stepper_x"))
        check("Keep CoolStep: semin kept, lowest current raised to a half", "you chose to keep CoolStep" in x and "never drops below half" in x, x[-900:])
        await pg.uncheck("#drvKeepCool")
        await pg.wait_for_function("document.querySelector('%s').innerText.includes('CoolStep off')" % card("stepper_x"), timeout=10000)
        check("no hysteresis box", not await pg.locator("#drvHyst").count())

        # the dialog: what is sent, the label, the emergency stop
        await pg.click(card("stepper_z") + " [data-drv-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        body = await pg.inner_text("#xsBody")
        check("dialog names the motor", "stepper_z" in await pg.inner_text("#xsTitle"))
        check("dialog: no label; says the settings are worked out, not measured, and keeps the safety advice",
              "real printer" not in body.lower() and "no printer has run them" not in body
              and "worked out from Trinamic's documents" in body and "not measured on your printer" in body
              and "Watch the first moves afterwards and keep the emergency stop within reach" in body, body[:400])
        check("dialog: only the clicked motor ticked (X is another group)", await pg.locator("#drvSel input:checked").count() == 1)
        check("dialog: the plan", (await pg.inner_text("#xsWill")).strip() == "SET_TMC_FIELD for stepper_z: toff 3", await pg.inner_text("#xsWill"))
        check("dialog: phase correction note", "Phase correction is held back" in await pg.inner_text("#xsNote"))
        check("dialog: emergency stop", await pg.is_visible("#xsDlg [data-estop]"))
        check("dialog: can be saved (no autotune on this motor)", not await pg.is_disabled("#xsSave")
              and (await pg.inner_text("#xsApply")).strip() == "Use now, save later")
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        bar = await pg.inner_text("#pendBar")
        check("waiting list holds the change", "stepper_z: MotionCal driver settings (toff 3)" in bar, bar)
        a = applied()
        check("the command that was sent", len(a) == 1 and a[0].startswith("MOTIONCAL_DRIVER_SET") and "STEPPER=stepper_z" in a[0]
              and "CONFIRM=1" in a[0] and "QUEUE=1" in a[0] and "COOLSTEP=0" in a[0] and "SAVE" not in a[0], a)
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
        await pg.wait_for_function("document.querySelector('%s').innerText.includes('Nothing to change')" % card("stepper_z"), timeout=15000)
        z = await pg.inner_text(card("stepper_z"))
        check("the card follows: toff 3 in the driver, the warnings are gone", "2 warnings" not in z and "toff and tbl fit together" in z, z[:400])

        # put everything back
        await pg.click("#pendDiscard")
        await pg.wait_for_function("document.querySelector('%s').innerText.includes('2 warnings')" % card("stepper_z"), timeout=15000)
        check("put back: the driver is as it was", "toff 1 is used" in await pg.inner_text(card("stepper_z")))

        # the motor picker inside the real view
        # a name with brackets on purpose: several list names have a suffix in brackets
        name = await pg.evaluate("ep('motors',{}).then(d=>(d.motors.find(m=>m.steps_per_rev===400&&m.name.includes('('))||d.motors.find(m=>m.steps_per_rev===400)).name)")
        await pg.fill(card("stepper_z") + " .mot-q", name)
        await pg.click(card("stepper_z") + ' [data-mot-use="%s"]' % name)
        await pg.wait_for_selector(card("stepper_z") + ' [data-drv-motor="%s"]' % name, timeout=15000)
        a = applied()
        check("choosing a motor sends driver_motor", a[-1].startswith("MOTIONCAL_DRIVER_MOTOR") and "STEPPER=stepper_z" in a[-1]
              and ("MOTOR=" + name) in a[-1].replace('"', "") and "QUEUE=1" in a[-1], a[-1:])
        z = await pg.inner_text(card("stepper_z"))
        check("the card then works with that motor", "waiting to be saved" in z, z[:600])
        # 0.40.1: a motor changes nothing about the hysteresis on a driver without a formula
        check("with a motor: still no TMC2660 formula, no figure, no hint about the hysteresis",
              "2660" not in z and "lower-limit formula" not in z and "Trinamic gives no hysteresis formula for this driver" in z
              and "Hysteresis is below" not in z and "2 warnings" in z and "1 hint" in z, z[:900])
        check("with a motor: the proposal still changes the off time only, hysteresis left to the measured test",
              await pg.locator(card("stepper_z") + " .drv-tab tr.chg").count() == 1
              and "kept: MotionCal leaves the hysteresis to the measured driver test" in z and "tick the hysteresis box" not in z, z[-1200:])
        check("with a motor: no hysteresis box", not await pg.locator("#drvHyst").count())

        # the TMC2660 keeps the formula and its opt-in
        m2660 = "17hs19-2004s1"
        await pg.fill(card("extruder") + " .mot-q", m2660)
        await pg.click(card("extruder") + ' [data-mot-use="%s"]' % m2660)
        await pg.wait_for_selector(card("extruder") + ' [data-drv-motor="%s"]' % m2660, timeout=15000)
        e = await pg.inner_text(card("extruder"))
        check("2660 with a motor but no clock: says the clock is missing, no box (Klipper has no clock for this chip)",
              "lower-limit formula says about the hysteresis" in e and "clock" in e and not await pg.locator("#drvHyst").count(), e[:1500])
        drv("clock2660=15000000")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_selector("#drvHyst", timeout=10000)
        e = await pg.inner_text(card("extruder"))
        intro = await pg.inner_text("#t-drivers .drv-intro")
        check("2660 with a clock: the formula's figure, as information, with its own datasheet as the source",
              "TMC2660 datasheet, section 9.1" in e and "this driver's datasheet" in e
              and "Not changed unless you tick the hysteresis box" in e and not await pg.locator(card("extruder") + " .drv-tab tr.chg").count(), e[-1500:])
        check("the hysteresis box is there, unticked, and names the TMC2660", not await pg.is_checked("#drvHyst")
              and "TMC2660 drivers: also set the hysteresis" in intro and "starting point for the measured driver test" in intro, intro)
        await pg.check("#drvHyst")
        await pg.wait_for_function("document.querySelectorAll('%s .drv-tab tr.chg').length===2" % card("extruder"), timeout=10000)
        e = await pg.inner_text(card("extruder"))
        z = await pg.inner_text(card("stepper_z"))
        check("ticked: hstrt and hend join the TMC2660's proposal as the user's choice", "your choice: start hysteresis" in e, e[-1200:])
        check("ticked: the TMC2209's proposal is untouched", await pg.locator(card("stepper_z") + " .drv-tab tr.chg").count() == 1
              and "your choice" not in z and "2660" not in z)
        await pg.click(card("extruder") + " [data-drv-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        will = await pg.inner_text("#xsWill")
        check("ticked: the TMC2660 dialog's plan holds the hysteresis", "extruder" in will and "hstrt" in will and "hend" in will, will)
        await pg.click("#xsNo")
        await pg.click(card("stepper_z") + " [data-drv-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        will = await pg.inner_text("#xsWill")
        sel = await pg.inner_text("#drvSel")
        check("ticked: a TMC2209's dialog holds no hysteresis and does not offer the TMC2660 motor",
              will.strip() == "SET_TMC_FIELD for stepper_z: toff 3" and "extruder" not in sel, (will, sel))
        await pg.click("#xsNo")
        await pg.uncheck("#drvHyst")
        await pg.wait_for_function("document.querySelectorAll('%s .drv-tab tr.chg').length===0" % card("extruder"), timeout=10000)
        drv("clock2660=")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_function("!document.getElementById('drvHyst')", timeout=10000)
        check("without the clock the box is gone again", not await pg.locator("#drvHyst").count())
        check("nothing was sent for the hysteresis", not [s2 for s2 in applied() if "HYSTERESIS" in s2])
        a = applied()

        # the driver temperature, the way a real firmware gives it (0.40.1)
        n0 = len([r for r in drv("")["reads"] if r == ["stepper_x", "ADC_TEMP"]])
        drv("enable=all&forget=1")              # motors on: the firmware's status has the value
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_timeout(700)
        x = await pg.inner_text(card("stepper_x"))
        st = drv("")
        check("motors on: the temperature comes from the firmware, no extra register read",
              "Driver temperature 41 °C" in x and len([r for r in st["reads"] if r == ["stepper_x", "ADC_TEMP"]]) == n0, (x[:300], st))
        drv("enable=none&busy=1&forget=1")      # motors off and a print running: not read
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_function("document.querySelector('%s').innerText.includes('not read while the printer is busy')" % card("stepper_x"), timeout=10000)
        st = drv("")
        check("busy and nothing kept: says it was not read, and reads nothing",
              len([r for r in st["reads"] if r == ["stepper_x", "ADC_TEMP"]]) == n0, st)
        drv("busy=0&forget=1")
        await pg.evaluate("renderDrivers()")
        await pg.wait_for_function("document.querySelector('%s').innerText.includes('Driver temperature 41')" % card("stepper_x"), timeout=10000)
        check("idle again with the motors off: read from the driver again",
              len([r for r in drv("")["reads"] if r == ["stepper_x", "ADC_TEMP"]]) == n0 + 1)
        check("the picker shows the motor in use", await pg.get_attribute(card("stepper_z") + " #motPicker", "data-motor") == name
              and name in await pg.inner_text(card("stepper_z") + " .mot-now"))
        check("nothing was sent to a driver by choosing a motor", not [s for s in a[1:] if s.startswith("MOTIONCAL_DRIVER_SET")], a)
        bar = await pg.inner_text("#pendBar")
        check("the motor is on the waiting list", ("stepper_z: motor " + name) in bar, bar)

        # supply voltage
        await pg.fill(card("stepper_z") + " [data-drv-volt]", "48")
        await pg.click(card("stepper_z") + " [data-drv-voltset]")
        await pg.wait_for_function("document.querySelector('%s .drv-facts').innerText.includes('48 V')" % card("stepper_z"), timeout=15000)
        check("supply voltage sent and used", "VOLTAGE=48" in applied()[-1] and ("stepper_z: motor %s, 48 V" % name) in await pg.inner_text("#pendBar"))

        # a motor under TMC Autotune: saving needs it switched off
        await pg.click(card("stepper_x") + " [data-drv-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        check("autotune box", "TMC autotune is set up for stepper_x" in await pg.inner_text("#xsBody"))
        check("save refused while autotune is on", await pg.is_disabled("#xsSave") and (await pg.inner_text("#xsApply")).strip() == "Use until restart")
        await pg.check("#drvAt")
        check("after ticking: can be saved", not await pg.is_disabled("#xsSave") and "TMC autotune is switched off for stepper_x" in await pg.inner_text("#xsWill"))
        await pg.screenshot(path=os.path.join(SHOTS, "drivers_dialog.png"))
        await pg.click("#xsSave")
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('Saved and confirmed')", timeout=25000)
        res = await pg.inner_text("#cfgResult")
        check("one save for the whole list, confirmed after the restart",
              "stepper_x: MotionCal driver settings (semin 0); TMC autotune off" in res and ("stepper_z: motor " + name) in res, res)
        a = applied()
        check("save went through the waiting list", any(s.startswith("MOTIONCAL_DRIVER_SET") and "AUTOTUNE_OFF=1" in s and "QUEUE=1" in s for s in a)
              and a[-1].startswith("MOTIONCAL_SAVE_PENDING"), a[-3:])
        await pg.wait_for_function("!document.querySelector('%s').innerText.includes('TMC autotune sets this driver')" % card("stepper_x"), timeout=15000)
        x = await pg.inner_text(card("stepper_x"))
        check("after the save: autotune off, CoolStep off, nothing left to change", "CoolStep is off" in x and "Nothing to change" in x, x[:300])
        z = await pg.inner_text(card("stepper_z"))
        check("after the save: the motor comes from printer.cfg", "(from printer.cfg)" in z and "48 V" in z)

        # the themes, and a phone
        for t in ("slate", "titanium", "duotone", "machined", "clean", "instrument"):
            await pg.evaluate("setTheme('%s')" % t)
            await pg.wait_for_selector(card("stepper_z1"))
            await pg.wait_for_timeout(500)
            sw, cw = await pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            check("%s: no sideways overflow at 1300 px" % t, sw <= cw + 1, (sw, cw))
            bad = await pg.evaluate("""[...document.querySelectorAll('#t-drivers .drv-card *')].filter(e=>{
                const s=getComputedStyle(e);return e.children.length===0&&e.textContent.trim()&&s.color===s.backgroundColor}).length""")
            check("%s: no text the colour of its background" % t, bad == 0, bad)
            if t != "instrument":
                await pg.screenshot(path=os.path.join(SHOTS, "drivers_%s.png" % t), full_page=True)
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(600)
        sw, cw = await pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
        check("no sideways overflow at 390 px", sw <= cw + 1, (sw, cw))
        await pg.screenshot(path=os.path.join(SHOTS, "drivers_390.png"), full_page=True)
        check("no page errors", not errs, errs[:5])
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
