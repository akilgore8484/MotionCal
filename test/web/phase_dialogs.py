"""0.21.0: phase test options in the start dialogs, sensor choice, Axes map card,
link placeholder, About dialog, sensors with a space in the name.
Needs the mock on :8765 (test/web/mock_moonraker.py)."""
import asyncio, json, sys, urllib.request
from playwright.async_api import async_playwright

BASE = "http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + ""
FAILS = []


def check(ok, what):
    print(("PASS  " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


def mock(path):
    return json.load(urllib.request.urlopen(BASE + path))


async def main():
    mock("/mock/reset")
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        sent = []

        async def watch(route):
            sent.append(json.loads(route.request.post_data or "{}"))
            await route.fulfill(status=200, content_type="application/json",
                                body='{"result":{"queued":"intercepted"}}')
        await pg.route("**/printer/motioncal/run*", watch)
        await pg.goto(BASE + "/motioncal/"); await pg.wait_for_timeout(2500)
        if await pg.locator("#shDlg").is_visible(): await pg.click("#shNo")
        # start from MotionCal's defaults, whatever an earlier test left stored
        await pg.evaluate('ep("settings",{settings:{harmonics:"1,2,4",phase_max_speed:0,phase_chip:"",verify_chip:"",verify_repeats:3,chip:""}}).then(r=>{settings=r.settings})')
        await pg.wait_for_timeout(500)

        check(await pg.locator("nav button[data-tab]").count() == 11, "eleven tabs (Drivers since 0.40.0, Sensorless homing since 0.40.3, Mechanics since 0.43.0): the Settings tab is gone")
        check("Settings" not in await pg.inner_text("nav"), "no tab is called Settings")

        # --- Phase: calibrate
        await pg.click("[data-act=pcal]"); await pg.wait_for_timeout(500)
        opts = await pg.locator('#cfExtra [data-opt="pch"] option').all_inner_texts()
        check(opts == ["printer default (adxl345)", "adxl345", "beacon", "lis2dw bed"], "calibrate asks for the sensor: %r" % opts)
        check(await pg.locator('#cfExtra [data-opt="phm"]').input_value() == "1,2,4", "harmonics start at 1st, 2nd and 4th")
        check(await pg.locator('#cfExtra [data-opt="pms"]').get_attribute("placeholder") == "standard range", "top speed empty = the standard range")
        check(await pg.locator("#cfExtra [data-chip]").count() == 0, "no tick boxes for several sensors: a phase test records one")
        await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        a = sent[-1]
        check(a["command"] == "phase_calibrate" and "CHIP" not in a["args"] and a["args"].get("HARMONICS") == "1,2,4",
              "default: no CHIP sent, the printer decides (%r)" % a["args"])

        await pg.click("[data-act=pcal]"); await pg.wait_for_timeout(500)
        await pg.select_option('#cfExtra [data-opt="pch"]', "beacon")
        await pg.select_option('#cfExtra [data-opt="phm"]', "2,4")
        await pg.fill('#cfExtra [data-opt="pms"]', "250")
        await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        a = sent[-1]["args"]
        check(a.get("CHIP") == "beacon" and a.get("HARMONICS") == "2,4" and a.get("MAX_SPEED") == 250,
              "the chosen sensor, harmonics and top speed are sent, sensor name in its own case (%r)" % a)
        await pg.reload(); await pg.wait_for_timeout(2200)
        if await pg.locator("#shDlg").is_visible(): await pg.click("#shNo")
        await pg.click("[data-act=pcal]"); await pg.wait_for_timeout(500)
        check(await pg.locator('#cfExtra [data-opt="pch"]').input_value() == "beacon", "the choice is remembered after a reload")
        await pg.click("#cfReset"); await pg.wait_for_timeout(200)
        check(await pg.locator('#cfExtra [data-opt="pch"]').input_value() == "" and
              await pg.locator('#cfExtra [data-opt="phm"]').input_value() == "1,2,4" and
              await pg.locator('#cfExtra [data-opt="pms"]').input_value() == "", "Reset to defaults empties them")
        await pg.select_option('#cfExtra [data-opt="pch"]', "lis2dw bed")
        await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        check(sent[-1]["args"].get("CHIP") == "lis2dw bed", "a sensor with a space in its name can be chosen")

        # the real web API turns that into a command Klipper can read
        await pg.unroute("**/printer/motioncal/run*")
        await pg.click("[data-act=pcal]"); await pg.wait_for_timeout(500)
        await pg.click("#cfYes"); await pg.wait_for_timeout(1200)
        scripts = mock("/mock/applied")["scripts"]
        check(any(s.startswith("MOTIONCAL_PHASE_CALIBRATE") and 'CHIP="lis2dw bed"' in s for s in scripts),
              "and reaches Klipper quoted: %r" % scripts[-1:])
        await pg.click("#stopBtn"); await pg.wait_for_timeout(2500)
        await pg.route("**/printer/motioncal/run*", watch)

        # --- Phase: verify
        await pg.click("[data-act=pver]"); await pg.wait_for_timeout(500)
        opts = await pg.locator('#cfExtra [data-opt="vch"] option').all_inner_texts()
        check(opts[0].startswith("the one each table was calibrated with") and "beacon" in opts[0],
              "verify defaults to the sensor that made the table: %r" % opts[0])
        check(await pg.locator('#cfExtra [data-opt="phm"]').count() == 0, "verify does not ask for harmonics (it checks the table's own)")
        await pg.fill('#cfExtra [data-opt="prp"]', "5")
        await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        a = sent[-1]
        check(a["command"] == "phase_verify" and "CHIP" not in a["args"] and a["args"].get("REPEATS") == 5,
              "verify: no CHIP sent by default, repeats sent (%r)" % a["args"])
        await pg.click("[data-act=pver]"); await pg.wait_for_timeout(500)
        await pg.fill('#cfExtra [data-opt="prp"]', "")
        await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        check("REPEATS" not in sent[-1]["args"], "empty repeats = MotionCal's default, nothing sent")
        check("Not started" not in await pg.inner_text("#banner") and "bad value" not in await pg.inner_text("#banner"),
              "an empty repeats field is not refused")

        # --- Everything carries the phase sensor separately
        await pg.click("[data-act=pcal]"); await pg.wait_for_timeout(400)
        await pg.select_option('#cfExtra [data-opt="pch"]', "beacon"); await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(500); await pg.click("#cfYes"); await pg.wait_for_timeout(900)
        a = sent[-1]
        check(a["command"] == "collect" and a["args"].get("PHASE_CHIP") == "beacon" and "REPEATS" not in a["args"],
              "Everything sends the phase sensor as PHASE_CHIP (%r)" % {k: v for k, v in a["args"].items() if k in ("PHASE", "PHASE_CHIP", "CHIP", "HARMONICS", "REPEATS")})

        # --- cards
        latest = await pg.inner_text("#latest")
        check("Axes map" in latest, "Latest results has an Axes map card")
        card = pg.locator("#latest .card", has_text="Axes map")
        t = await card.inner_text()
        check(("Correct" in t or "Needs changing" in t) and "axes_map" in t, "it says whether the axes_map is right: %r" % t[:140])
        motors = await pg.inner_text("#motors")
        check("with beacon" in motors, "the motor table says which sensor made the table")
        check("Link to mcu" in motors, "link figures shown when there are any")
        mock("/mock/fault?link=none"); await pg.wait_for_timeout(2500)
        motors = await pg.inner_text("#motors")
        check("Link monitor" in motors and "appear here" in motors, "before any figures the link monitor says when they will appear")
        mock("/mock/reset")

        # --- 0.21.2: a start-up switch-on that failed must be seen
        check(await pg.locator("#autoErr").count() == 0, "no start-up error shown when there is none")
        mock("/mock/fault?autostart=failed"); await pg.wait_for_timeout(7000)   # past the last "Started" message
        t = await pg.inner_text("#motors")
        check("Not switched on at start-up" in t and "WITHOUT phase correction" in t, "a failed switch-on at start-up is shown in the Phase correction box")
        check("Phase correction is OFF" in await pg.inner_text("#banner"), "and in the banner at the top")
        mock("/mock/reset"); await pg.wait_for_timeout(2500)
        check(await pg.locator("#autoErr").count() == 0 and "Phase correction is OFF" not in await pg.inner_text("#banner"), "both go when it is on again")

        # --- About
        check(await pg.locator("#ver").inner_text() != "", "the version label is shown")
        await pg.click("#ver"); await pg.wait_for_timeout(300)
        t = await pg.inner_text("#about")
        check(await pg.locator("#about").is_visible() and "installed at" in t and "Version" in t, "clicking it shows where the page is installed")
        await pg.click("#about button"); await pg.wait_for_timeout(200)
        check(not await pg.locator("#about").is_visible(), "and closes")
        check(not errors, "no script errors (%r)" % errors[:2])
        await b.close()
    print("\n%s" % ("ALL PASS" if not FAILS else "%d FAILED: %s" % (len(FAILS), FAILS)))
    sys.exit(1 if FAILS else 0)

asyncio.run(main())
