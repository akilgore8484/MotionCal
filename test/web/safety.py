"""Emergency stop, firmware restart and camera window in the browser."""
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        for scheme in ("dark", "light"):
            pg = await b.new_page(viewport={"width": 1240, "height": 860}, color_scheme=scheme)
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2500)
            print(scheme, "camera in overview row:", await pg.evaluate("document.getElementById('cam').parentElement.id"), "camera visible:", await pg.locator("#cam").is_visible(),
                  "img loaded:", await pg.evaluate("document.getElementById('camImg').naturalWidth"))
            await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1200)
            print("camera hidden on another tab:", not await pg.locator("#cam").is_visible(), "stream stopped:", await pg.get_attribute("#camImg","src") is None)
            await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
            await pg.screenshot(path="/tmp/mock/shots/safety-%s-cam.png" % scheme)
            if scheme == "dark":
                await pg.select_option("#camSel", "1"); await pg.wait_for_timeout(800)
                print("mjpeg cam src:", await pg.get_attribute("#camImg", "src"))
                # start a run, then hit E-stop mid-run
                await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(800)
                await pg.click("[data-act=belts]"); await pg.click("#cfYes"); await pg.wait_for_timeout(2000)
                await pg.click("#estop"); await pg.wait_for_timeout(2000)
                print("recover visible:", await pg.locator("#recover").is_visible(), "|", await pg.locator("#banner").inner_text())
                print("test buttons disabled:", await pg.locator("[data-act=vib]").is_disabled())
                await pg.screenshot(path="/tmp/mock/shots/safety-estop.png")
                await pg.click("#fwRestart"); await pg.wait_for_timeout(2000)
                print("after restart recover hidden:", await pg.locator("#recover").is_hidden())
                await pg.click("#camClose"); await pg.reload(); await pg.wait_for_timeout(2000)
                print("closed state remembered:", await pg.locator("#cam").is_hidden())
            print(scheme, "errors:", errs or "none")
            await pg.close()
        await b.close()
asyncio.run(main())
