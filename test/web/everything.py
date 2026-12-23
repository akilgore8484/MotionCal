"""Everything: recalibration tickbox, phase state on shaper results, warnings, Restore."""
import asyncio, json, urllib.request
from playwright.async_api import async_playwright
def scripts(): return json.load(urllib.request.urlopen("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/mock/applied"))["scripts"]
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2500)
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(400)
        print("tickbox checked by default:", await pg.is_checked("#cfPhase"))
        await pg.screenshot(path="/tmp/mock/shots/everything-dialog.png")
        await pg.click("#cfYes"); await pg.wait_for_timeout(1200); print("sent:", scripts()[-1])
        await pg.click("#stopBtn"); await pg.wait_for_timeout(2500)
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(400)
        await pg.uncheck("#cfPhase"); await pg.click("#cfYes"); await pg.wait_for_timeout(1200); print("unticked:", scripts()[-1])
        await pg.click("#stopBtn"); await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1500)
        print("shaper phase line:", await pg.locator("#t-shaper .card .small").first.inner_text())
        await pg.click("nav button[data-tab=history]"); await pg.wait_for_timeout(1500)
        print("history warning shown:", await pg.locator("#hist span.bad").count())
        await pg.click("nav button[data-tab=phase]"); await pg.wait_for_timeout(1500)
        await pg.locator("text=Restore the previous tables").first.click(); await pg.wait_for_timeout(400)
        print("restore asks:", await pg.locator("#cfTitle").inner_text())
        await pg.click("#cfYes"); await pg.wait_for_timeout(1200); print("sent:", scripts()[-1])
        print("errors:", errs or "none")
        await b.close()
asyncio.run(main())
