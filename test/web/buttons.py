"""With an accelerometer saved in the options, every Overview button must still start."""
import asyncio, json, urllib.request
from playwright.async_api import async_playwright
def scripts(): return json.load(urllib.request.urlopen("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/mock/applied"))["scripts"]
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 1100}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2500)
        bad = []
        for k in ("home", "axes", "pcal", "pver", "sh", "belts", "vib", "surv", "all"):
            n = len(scripts())
            await pg.click("[data-act=%s]" % k); await pg.wait_for_timeout(300)
            await pg.click("#cfYes"); await pg.wait_for_timeout(1500)
            banner = await pg.locator("#banner").inner_text()
            ok = len(scripts()) == n + 1 and banner.startswith("Started")
            print("%-6s %s  %s" % (k, "ok " if ok else "FAIL", banner[:110]))
            if not ok: bad.append(k)
            if await pg.locator("#stopBtn").count() and await pg.locator("#stopBtn").is_enabled():
                await pg.click("#stopBtn")
            await pg.wait_for_timeout(2600)
        print("failed:", bad or "none", "| errors:", errs or "none")
        await b.close()
asyncio.run(main())
