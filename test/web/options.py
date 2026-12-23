"""Per-test start dialogs: options are shown, remembered and sent; cross-belt chart."""
import asyncio, json, urllib.request
from playwright.async_api import async_playwright
def scripts(): return json.load(urllib.request.urlopen("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/mock/applied"))["scripts"]
async def run_and_stop(pg):
    await pg.click("#cfYes"); await pg.wait_for_timeout(1500); s = scripts()[-1]
    await pg.click("#stopBtn"); await pg.wait_for_timeout(2500); return s
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 1100}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2500)
        await pg.click("[data-act=belts]"); await pg.wait_for_timeout(400)
        print("belts defaults ->", await run_and_stop(pg))
        await pg.click("[data-act=belts]"); await pg.wait_for_timeout(400)
        print("sweep fields hidden at start:", await pg.locator('[data-fld="sa"]').is_hidden(), "(printer setting is sweep in the mock:", await pg.locator('[data-fld="sa"]').is_visible(), ")")
        await pg.select_option('[data-opt="bmode"]', "pulse"); print("pulse hides sweeping fields:", await pg.locator('[data-fld="sa"]').is_hidden())
        await pg.fill('[data-opt="aph"]', "100"); await pg.fill('[data-opt="hz"]', "1"); await pg.fill('[data-opt="bpx"]', "195"); await pg.fill('[data-opt="bpy"]', "192.5")
        await pg.fill('[data-opt="f1"]', "135"); await pg.check('[data-chip="adxl345"]')
        await pg.screenshot(path="/tmp/mock/shots/dlg-belts.png")
        print("belts ->", await run_and_stop(pg))
        await pg.click("[data-act=sh]"); await pg.wait_for_timeout(400)
        print("shaper remembers accel/Hz:", await pg.input_value('[data-opt="aph"]'))
        await pg.select_option('[data-opt="axes"]', "X")
        await pg.screenshot(path="/tmp/mock/shots/dlg-shaper.png")
        print("shaper ->", await run_and_stop(pg))
        await pg.click("[data-act=axes]"); await pg.wait_for_timeout(400)
        await pg.fill('[data-opt="asp"]', "80"); await pg.fill('[data-opt="tv"]', "120")
        print("axes ->", await run_and_stop(pg))
        await pg.click("[data-act=vib]"); await pg.wait_for_timeout(400)
        await pg.fill('[data-opt="vsz"]', "100"); await pg.fill('[data-opt="v0"]', "2"); await pg.fill('[data-opt="v1"]', "200"); await pg.fill('[data-opt="vst"]', "2")
        await pg.screenshot(path="/tmp/mock/shots/dlg-vib.png")
        print("vibrations ->", await run_and_stop(pg))
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(400)
        await pg.screenshot(path="/tmp/mock/shots/dlg-all.png")
        print("everything ->", await run_and_stop(pg))
        await pg.click("[data-act=belts]"); await pg.wait_for_timeout(400); await pg.click("#cfReset")
        print("after reset ->", await run_and_stop(pg))
        await pg.click("nav button[data-tab=belts]"); await pg.wait_for_timeout(1500)
        print("cross-belt chart:", await pg.locator("#t-belts h3", has_text="Cross-belt comparison").count(), "diagonal chart:", await pg.locator("#t-belts h3", has_text="diagonal").count())
        await pg.screenshot(path="/tmp/mock/shots/belts-cross.png", full_page=True)
        for k in ("overview", "phase", "shaper", "belts", "vib", "live", "history", "exp"):
            await pg.click("nav button[data-tab=%s]" % k); await pg.wait_for_timeout(700)
        print("bad:", await pg.locator("p.bad").all_text_contents(), "errors:", errs or "none")
        await b.close()
asyncio.run(main())
