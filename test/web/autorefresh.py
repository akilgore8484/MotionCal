"""A finished run must appear in its tab without a page reload, also when an older run
was being viewed, and also when it finished while the page was on another tab."""
import asyncio
from playwright.async_api import async_playwright
async def sel(pg): return await pg.locator("#t-belts select").first.input_value()
async def close_report(pg):
    """0.43.0: the report of a finished belt test opens by itself, after the shaper offer is closed."""
    try: await pg.wait_for_selector("#repDlg[open]", timeout=4000)
    except Exception: return False
    await pg.click("#repDlgClose"); await pg.wait_for_timeout(300); return True
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=belts]"); await pg.wait_for_timeout(1200)
        first = await sel(pg)
        opts = await pg.locator("#t-belts select").first.locator("option").all_text_contents()
        await pg.locator("#t-belts select").first.select_option(opts[1].split(" ")[0]); await pg.wait_for_timeout(800)
        print("viewing an older run:", await sel(pg), "(newest was", first + ")")
        # case 1: stay on the Belts tab while a run finishes
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(600)
        await pg.click("[data-act=belts]"); await pg.click("#cfYes"); await pg.wait_for_timeout(800)
        await pg.click("nav button[data-tab=belts]"); await pg.wait_for_timeout(18000)
        a = await sel(pg); print("on the tab when it finished ->", a, "new run shown:", a.startswith("20270101"))
        print("save-shaper dialog opened for the new run:", await pg.locator("#shDlg").is_visible())
        await pg.click("#shNo")
        print("the run's report opened by itself after that:", await close_report(pg))
        # case 2: run finishes while looking at the Overview, then open Belts
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
        await pg.click("[data-act=belts]"); await pg.click("#cfYes"); await pg.wait_for_timeout(18000)
        if await pg.locator("#shDlg").is_visible(): await pg.click("#shNo")
        await close_report(pg)
        await pg.click("nav button[data-tab=belts]"); await pg.wait_for_timeout(1500)
        c = await sel(pg); print("opened the tab afterwards ->", c, "newer than before:", c > a)
        print("bad:", await pg.locator("p.bad").all_text_contents(), "errors:", errs or "none")
        await b.close()
asyncio.run(main())
