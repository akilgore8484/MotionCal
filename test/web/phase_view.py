"""Phase correction tab and the Overview's phase cards, against real run files.

Usage: phase_view.py <port> <data dir>
The data dir must hold at least two verification runs and one calibration run
newer than the older verification (so both the fresh and the out-of-date case
can be shown by hiding the newest verification)."""
import sys, os, shutil, asyncio
from playwright.async_api import async_playwright
PORT, DATA = sys.argv[1], sys.argv[2]
URL = "http://127.0.0.1:%s/motioncal/" % PORT
RUNS = os.path.join(DATA, "runs")


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    return bool(ok)


async def main():
    good = True
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        for scheme in ("light", "dark"):
            pg = await b.new_page(viewport={"width": 1240, "height": 900}, color_scheme=scheme)
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto(URL); await pg.wait_for_timeout(1500)
            ov = await pg.inner_text("#latest")
            good &= check("Phase calibration" in ov and "full strength" in ov, scheme + ": Overview has a calibration card")
            good &= check("Out of date" not in ov, scheme + ": fresh verification is not flagged")
            mot = await pg.inner_text("#motors")
            good &= check("calibrated 20" in mot, scheme + ": Phase correction card names the calibration")
            good &= check("stock step timing" in mot, scheme + ": stock timing commands are listed")
            await pg.click("nav button[data-tab=phase]"); await pg.wait_for_timeout(1500)
            txt = await pg.inner_text("#t-phase")
            for s in ("1. Is it working?", "2. At which speeds is it applied?", "3. What did calibration find?",
                      "motor vibration cut by", "full strength from", "These are the tables in use now."):
                good &= check(s in txt, scheme + ": tab shows “%s”" % s)
            bars = await pg.locator("#t-phase svg path[fill^='var(--s1)']").count()
            good &= check(bars >= 30, scheme + ": bar charts drawn (%d blue bars)" % bars)
            grid = await pg.locator("#t-phase table.gridt td.g-ok").count()
            good &= check(grid >= 40, scheme + ": calibration grid filled (%d kept cells)" % grid)
            # hover shows a tooltip with both figures
            await pg.locator("#t-phase svg rect.hit").nth(2).hover(); await pg.wait_for_timeout(150)
            tip = await pg.inner_text("#tip")
            good &= check("mm/s" in tip and "µm" in tip, scheme + ": hover tooltip (%r)" % tip.replace("\n", " | ")[:70])
            # compare with an earlier verification
            sel = pg.locator("#t-phase select").nth(1)
            opts = await sel.locator("option").all_text_contents()
            if len(opts) > 1:
                await sel.select_option(opts[1]); await pg.wait_for_timeout(1200)
                grey = await pg.locator("#t-phase svg path[fill^='var(--s0)']").count()
                txt = await pg.inner_text("#t-phase")
                good &= check("earlier (" in txt and grey >= 20, scheme + ": comparison adds the earlier run's bars")
            good &= check(not errs, scheme + ": no page errors %s" % (errs or ""))
            await pg.close()
        # out-of-date case: hide the newest verification
        runs = sorted(os.listdir(RUNS))
        import json
        vers = [r for r in runs if os.path.exists(os.path.join(RUNS, r, "phase.json")) and
                json.load(open(os.path.join(RUNS, r, "phase.json")))["kind"] == "verification"]
        hold = os.path.join(DATA, "_hold")
        shutil.move(os.path.join(RUNS, vers[-1]), hold)
        try:
            pg = await b.new_page(viewport={"width": 1240, "height": 900})
            await pg.goto(URL); await pg.wait_for_timeout(1500)
            ov = await pg.inner_text("#latest")
            good &= check("Out of date" in ov and "recalibrated after" in ov, "older verification is flagged on the Overview")
            await pg.click("nav button[data-tab=phase]"); await pg.wait_for_timeout(1500)
            good &= check("Out of date" in await pg.inner_text("#t-phase"), "older verification is flagged on the tab")
        finally:
            shutil.move(hold, os.path.join(RUNS, vers[-1]))
        await b.close()
    print("PASS" if good else "FAILED")
    sys.exit(0 if good else 1)
asyncio.run(main())
