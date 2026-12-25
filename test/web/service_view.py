"""0.30.0: the dashboard with the MotionCal service: left navigation, service
indicator, live view (spectrum, spectrogram, excitation, pluck), the drawing
of a running test, the Experimental tab.

Needs: mock Moonraker on PORT, test/web/fake_klippy.py writing service.json
into the mock data folder, and the service on 7150 with that data folder.
  python3 test/web/service_view.py [port] [screenshot folder]
"""
import sys, asyncio
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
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
        pg = await b.new_page(viewport={"width": 1400, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL)
        await pg.wait_for_timeout(3500)
        # navigation on the left
        box = await pg.locator("nav#tabs").bounding_box()
        main = await pg.locator("main").bounding_box()
        check(box["height"] > 400 and box["x"] < main["x"], "navigation is a sidebar left of the content")
        check(await pg.locator("nav button[data-tab]").count() == 11, "eleven entries (Drivers since 0.40.0, Sensorless homing since 0.40.3, Mechanics since 0.43.0)")
        check((await pg.locator("#svcPill").inner_text()).strip() == "service on", "service indicator on")
        if SHOTS:
            await pg.screenshot(path=SHOTS + "/overview.png")
        # the drawing of a running test
        await pg.evaluate("ep('run',{command:'test_shaper',args:{AXIS:'X'}})")
        await pg.wait_for_timeout(6500)
        vis = await pg.locator("#progCard:not(.hidden)").count()
        check(vis == 1, "running test drawn on the overview")
        if vis:
            txt = await pg.locator("#progCard").inner_text()
            check("input shaper X" in txt and "now at about" in txt, "drawing says which sweep and where it is")
            check(await pg.locator("#progCard svg path").count() >= 1, "a curve is drawn")
            if SHOTS:
                await pg.locator("#progCard").screenshot(path=SHOTS + "/progress.png")
        await pg.evaluate("ep('stop')")
        await pg.wait_for_timeout(1500)
        # live view
        await pg.click("nav button[data-tab=live]")
        await pg.wait_for_timeout(1200)
        await pg.click("#lvGo")
        await pg.wait_for_timeout(4500)
        info = await pg.locator("#lvInfo").inner_text()
        check(info.startswith("Running") and "samples/s" in info, "live view running: " + info[:90])
        import re
        m = re.search(r"strongest: \S+ ([0-9.]+) Hz", info)
        check(bool(m) and abs(float(m.group(1)) - 60) < 3.5, "strongest line at the 60 Hz the fake sensor sends")
        check(await pg.locator("#lvSpec svg path").count() >= 2, "spectrum and peak hold drawn")
        px = await pg.evaluate("""(()=>{const c=document.getElementById('lvSg').getContext('2d');
            const d=c.getImageData(900,10,90,230).data;let n=0;for(let i=0;i<d.length;i+=4)if(d[i]+d[i+1]+d[i+2]>30)n++;return n})()""")
        check(px > 1000, "spectrogram painted (%d pixels)" % px)
        if SHOTS:
            await pg.screenshot(path=SHOTS + "/live.png", full_page=True)
        # pluck: listen for 8 s
        await pg.click("#plGo")
        await pg.wait_for_timeout(9500)
        out = await pg.locator("#plOut").inner_text()
        check("Note" in out or "No clear note" in out, "pluck gives an answer: " + out[:80])
        # excitation asks first and sends MOTIONCAL_EXCITE
        await pg.click("#exGo")
        await pg.wait_for_timeout(400)
        await pg.click("#cfYes")
        await pg.wait_for_timeout(1200)
        sent = await pg.evaluate("fetch('/mock/applied').then(r=>r.json())")
        check(any(s.startswith("MOTIONCAL_EXCITE") for s in sent.get("scripts", [])), "excitation sent")
        await pg.evaluate("ep('stop').catch(()=>{})")
        # leaving the tab stops the live stream
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(800)
        live = await pg.evaluate("fetch('http://127.0.0.1:" + __import__("os").environ.get("MC_SVC_PORT", "7150") + "/api/live').then(r=>r.json())")
        check(live.get("running") is False, "live view stopped when the tab was left")
        # experimental tab
        await pg.click("nav button[data-tab=exp]")
        await pg.wait_for_timeout(3000)
        check(await pg.locator("#expActs button").count() == 8, "eight experimental tests offered (StealthChop tuning since 0.40.0, the two extruder tests since 0.40.1; sensorless homing has its own tab since 0.40.3)")
        for k in ("ring", "bed", "tune", "lim", "tagged"):
            await pg.wait_for_timeout(300)
            if await pg.locator('#expActs button[data-exp="%s"]' % k).is_disabled():
                await pg.wait_for_timeout(3000)
            await pg.click('#expActs button[data-exp="%s"]' % k)
            await pg.wait_for_timeout(500)
            n = await pg.locator("#cfExtra [data-exp]").count()
            nh = await pg.locator("#cfExtra [data-fh]").count()
            check(n >= 1 and nh == n, "%s dialog: %d options, each with an ⓘ" % (k, n))
            check(await pg.locator("#cfExtra details.ahelp").count() == 1, "%s dialog explains the test" % k)
            if k == "lim":
                check(await pg.locator("#cfExtra .banner").count() == 1, "limits test warns first")
            if SHOTS and k == "ring":
                await pg.screenshot(path=SHOTS + "/exp-dialog.png")
            await pg.click("#confirm button[value=no]")
        cards = await pg.locator("#expReports [data-rep]:not([disabled])").count()
        check(cards >= 1, "experimental reports offered (%d tiles)" % cards)
        await pg.locator("#expReports [data-rep]:not([disabled])").first.click()
        check(await pg.locator("#expDetail .card").count() == 1, "a click opens one report")
        if SHOTS:
            await pg.screenshot(path=SHOTS + "/experimental.png", full_page=True)
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
