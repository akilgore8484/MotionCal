"""Belts tab: two sensors side by side, repeat runs, runs that disagree, and
the dialog's "Runs of each belt" choice. Needs a mock dashboard whose data
has run 20261220-073200 (two sensors, runs agree) and 20261220-071500 (one
sensor, runs disagree); see the notes on checks in docs/release-notes.md.

  python3 test/web/belts_view.py [port] [screenshot folder]
"""
import sys, asyncio
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8767"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
URL = "http://127.0.0.1:%s/motioncal/" % PORT


async def main():
    fails = []
    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        for scheme in ("light", "dark"):
            pg = await b.new_page(viewport={"width": 1240, "height": 900},
                                  color_scheme=scheme)
            errs = []
            pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
            # the MotionCal service is not running in this test: the page's
            # check for it fails by design
            pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text
                  and errs.append(m.text))
            await pg.goto(URL)
            await pg.wait_for_timeout(2500)
            await pg.click("nav button[data-tab=belts]")
            await pg.wait_for_timeout(1500)
            sel = pg.locator("#t-belts select").first
            # -- runs agree, two sensors
            await sel.select_option("20261220-073200")
            await pg.wait_for_timeout(1500)
            t = await pg.locator("#t-belts").inner_text()
            check("The sensors side by side" in t, scheme + ": sensor table shown")
            check("23 points apart" in t, scheme + ": sensor note")
            check(t.count("mean of 2 runs of each belt") == 2, scheme + ": both cards say mean of 2 runs")
            check("How the score comes about: 93.8 % similarity − 19.4 (lone peak, belt A, 93 Hz) = 74" in t, scheme + ": score steps (ADXL)")
            check("Run against run" in t and "93 % or more counts as agreeing" in t, scheme + ": run against run line")
            check(await pg.locator("#t-belts [data-stab].warn").count() == 0, scheme + ": no warning when runs agree")
            check("Cross-belt comparison" in t, scheme + ": cross-belt chart shown when rated")
            if SHOTS:
                await pg.screenshot(path="%s/belts-agree-%s.png" % (SHOTS, scheme), full_page=True)
            # -- runs disagree
            await sel.select_option("20261220-071500")
            await pg.wait_for_timeout(1500)
            t = await pg.locator("#t-belts").inner_text()
            check("Runs disagree" in t and "no rating" in t, scheme + ": no rating when runs disagree")
            check("health 0" not in t and "NaN" not in t and "null" not in t, scheme + ": no stray number")
            check(await pg.locator("#t-belts [data-stab].warn").count() == 1, scheme + ": run against run is a warning")
            check("run by run this test scored 96, 0" in t, scheme + ": both scores named")
            check("belt B (+X+Y), run 2" in t, scheme + ": every run drawn")
            check("Cross-belt comparison" not in t and "Peak pair" not in t, scheme + ": no findings from one run shown")
            check("The sensors side by side" not in t, scheme + ": no sensor table with one sensor")
            if SHOTS:
                await pg.screenshot(path="%s/belts-disagree-%s.png" % (SHOTS, scheme), full_page=True)
            # -- overview card
            await pg.click("nav button[data-tab=overview]")
            await pg.wait_for_timeout(2000)
            o = await pg.locator("#t-overview").inner_text()
            check("NaN" not in o and "null %" not in o, scheme + ": overview has no stray number")
            check(errs == [], scheme + ": no page errors %s" % (errs or ""))
            await pg.close()
        # -- the dialog
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)
        btn = pg.locator("button", has_text="Belts").filter(has_text="swept twice")
        check(await btn.count() >= 1, "belt test button says each belt is swept twice")
        await btn.first.click()
        await pg.wait_for_timeout(800)
        opt = pg.locator('#cfExtra [data-opt="brp"]')
        check(await opt.count() == 1, "dialog has 'Runs of each belt'")
        if await opt.count():
            labels = await opt.locator("option").all_text_contents()
            check(len(labels) == 4 and "printer setting" in labels[0], "choices: %s" % labels)
        if SHOTS:
            await pg.screenshot(path="%s/belts-dialog.png" % SHOTS)
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
