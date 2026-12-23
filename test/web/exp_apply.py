"""0.31.0: experimental results as report tiles; using a result puts it on
the waiting list; one save for the whole list; driver tuning names the
motor, covers both motors and shows what TMC autotune takes with it.
Mock printer with the mock4 data."""
import asyncio
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8768


async def main():
    fails = []
    ok = lambda c, m: None if c else fails.append(m)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(1500)
        await pg.click("nav button[data-tab=exp]")
        await pg.wait_for_selector("#expReports [data-rep=ex_tune]:not([disabled])", timeout=20000)

        # tiles: one per report, nothing opened, each with a headline
        ok(await pg.locator("#expReports [data-rep]").count() == await pg.evaluate("EXP_SLOTS.length"),
           "one tile per kind of report expected")
        ok(await pg.evaluate("EXP_SLOTS.length") >= 9, "nine kinds of report since 0.40.0")
        ok(not await pg.locator("#expDetail .card").count(), "a report is open before any click")
        ok("quieter" in await pg.inner_text("[data-rep=ex_tune]") or "as quiet" in await pg.inner_text("[data-rep=ex_tune]"), "tune tile has no headline")
        ok("no lost steps" in await pg.inner_text("[data-rep=ex_limits]"), "limits tile has no headline")
        ok("press Use" in await pg.inner_text("#t-exp .banner") and "Nothing here changes" not in await pg.inner_text("#t-exp .banner"), "old banner text")

        # open driver tuning alone; back brings the tiles
        await pg.click("[data-rep=ex_tune]")
        await pg.wait_for_selector("#expDetail [data-help=ex_tune] [data-xs]")
        ok(await pg.locator("#expDetail .card").count() == 1, "more than one report open")
        ok(not await pg.is_visible("#expReports"), "tiles still visible beside the open report")
        card = await pg.inner_text("#expDetail [data-help=ex_tune]")
        ok("at test time" in card and "In the driver now" in card and "TMC autotune for this motor" in card, "tune card lacks the live state")
        st = await pg.get_attribute("#expDetail [data-help=ex_tune] h3[data-motor] >> nth=0", "data-motor")

        # dialog: names the motor, both motors ticked, autotune box needed to queue
        await pg.click("#expDetail [data-help=ex_tune] [data-xs] >> nth=0")
        await pg.wait_for_selector("#xsDlg[open]")
        ok(st in await pg.inner_text("#xsTitle"), "dialog title does not name the motor")
        ok(await pg.locator("#xsMotors input:checked").count() == 2, "both motors should be ticked")
        ok("TMC autotune is set up" in await pg.inner_text("#xsBody"), "autotune box missing")
        ok("CoolStep" in await pg.inner_text("#xsBody"), "thresholds that switch off are not listed")
        ok(await pg.is_disabled("#xsSave"), "save allowed with autotune on")
        ok((await pg.inner_text("#xsApply")).strip() == "Use until restart", "apply label with autotune on")
        await pg.check("#xsAt")
        ok((await pg.inner_text("#xsApply")).strip() == "Use now, save later", "apply label after ticking")
        ok("stepper_x and stepper_y" in await pg.inner_text("#xsWill") or "stepper_y and stepper_x" in await pg.inner_text("#xsWill"), "plan text lacks both motors")
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        bar = await pg.inner_text("#pendBar")
        ok("2 changes" in bar and "stepper_x" in bar and "stepper_y" in bar, "waiting list wrong: %r" % bar)
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
        ok("held back" in await pg.inner_text("#cfgResult"), "no phase correction note")
        await pg.click("#cfgResOk")

        # back to tiles, add max_accel to the list from the limits report
        await pg.click("#expBack")
        ok(await pg.is_visible("#expReports"), "back did not bring the tiles")
        await pg.click("[data-rep=ex_limits]")
        await pg.click("#expDetail [data-help=ex_limits] button:has-text('Set max_accel')")
        await pg.wait_for_selector("#xsDlg[open]")
        ok(await pg.input_value("#xsAcc") == "4200", "suggested accel %s" % await pg.input_value("#xsAcc"))
        await pg.click("#xsApply")
        await pg.wait_for_function("document.getElementById('pendBar').textContent.includes('3 changes')", timeout=15000)

        # the list is visible on other tabs too; one save for all of it
        await pg.click("nav button[data-tab=overview]")
        ok(await pg.is_visible("#pendBar"), "waiting list not shown on the Overview")
        await pg.click("#pendSave")
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('Saved and confirmed')", timeout=20000)
        res = await pg.inner_text("#cfgResult")
        ok("max_accel" in res and "stepper_x" in res and "autotune switched off" in res, "combined outcome: %r" % res)
        await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
        await pg.click("#cfgResOk")

        # afterwards: autotune is off, so no box; the chosen row is "in the driver now"
        await pg.click("nav button[data-tab=exp]")
        await pg.click("[data-rep=ex_tune]")
        await pg.wait_for_selector("#expDetail [data-help=ex_tune] [data-xs]")
        ok("in the driver now" in await pg.inner_text("#expDetail [data-help=ex_tune] table >> nth=0"), "live row not marked")

        # put everything back: queue a shaper from the ringing check, then discard
        await pg.click("#expBack")
        await pg.click("[data-rep=ex_ringing]")
        await pg.click("#expDetail [data-help=ex_ringing] [data-xs] >> nth=0")
        await pg.wait_for_selector("#xsDlg[open]")
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        ok("input shaper" in await pg.inner_text("#pendBar"), "shaper not on the list")
        await pg.wait_for_function("document.getElementById('shResult').textContent.includes('waiting to be saved')", timeout=15000)
        await pg.click("#pendDiscard")
        await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)

        # the sensors side by side: the rules of the combined table
        r = await pg.evaluate("""() => { const by={
          adxl:{scatter:0.04,rows:[{candidate:{toff:3,hstrt:6,hend:2},level_um:0.137},{candidate:{toff:3,hstrt:0,hend:2},level_um:0.144},{candidate:{toff:5,hstrt:7,hend:9},level_um:0.147,current:true}]},
          beacon:{scatter:0.02,rows:[{candidate:{toff:3,hstrt:0,hend:2},level_um:0.308},{candidate:{toff:3,hstrt:6,hend:2},level_um:0.324},{candidate:{toff:5,hstrt:7,hend:9},level_um:0.346,current:true}]}};
          const c=tuneCombine(by); return {chips:c.chips.length, best:c.key(c.best.candidate), clear:c.clear, agree:c.agree, gain:Math.round(c.gain)} }""")
        ok(r["chips"] == 2 and r["clear"] is False and r["agree"] is False, "combined verdict wrong: %r" % r)
        ok(not errs, "page errors %s" % errs)
        await b.close()
    for f in fails:
        print("FAIL", f)
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)


asyncio.run(main())
