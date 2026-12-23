"""Second pass: real-printer runs in the pickers, start/stop a run, save settings."""
import asyncio, json
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2000)
        await pg.click("nav button[data-tab=phase]"); await pg.wait_for_timeout(1500)
        sels = pg.locator("#t-phase select")
        await sels.nth(0).select_option("20261218-061024"); await pg.wait_for_timeout(1500)
        await pg.locator("#t-phase select").nth(2).select_option("20261218-054820"); await pg.wait_for_timeout(1500)
        await pg.screenshot(path="/tmp/mock/shots/real-phase.png", full_page=True)
        print("bad:", await pg.locator("#t-phase p.bad").all_text_contents())
        # start a run through the confirm dialog, then stop it
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1000)
        await pg.click("[data-act=sh]"); await pg.wait_for_timeout(300)
        print("dialog:", await pg.locator("#cfBody").inner_text())
        await pg.click("#cfYes"); await pg.wait_for_timeout(3000)
        print("banner:", await pg.locator("#banner").inner_text())
        await pg.screenshot(path="/tmp/mock/shots/running.png")
        print("buttons disabled while running:", await pg.locator("[data-act=belts]").is_disabled())
        await pg.click("#stopBtn"); await pg.wait_for_timeout(2500)
        print("status:", (await pg.locator("#st h2").inner_text()), "|", await pg.locator("#st .small").first.inner_text())
        # settings
        await pg.click("[data-act=pver]"); await pg.wait_for_timeout(500)
        await pg.fill('#cfExtra [data-opt="prp"]', "4")
        await pg.click("#cfYes"); await pg.wait_for_timeout(1200)
        await pg.click("#stopBtn"); await pg.wait_for_timeout(2500)
        print("settings saved:", json.load(open(__import__("os").environ.get("MC_MOCK", "/tmp/mock") + "/config/MotionCal/settings.json"))["verify_repeats"])
        await pg.click("nav button[data-tab=history]"); await pg.wait_for_timeout(1000)
        await pg.locator("[data-view]").first.click(); await pg.wait_for_timeout(1500)
        fr = pg.frames[-1]; print("report iframe title:", await fr.title())
        await pg.screenshot(path="/tmp/mock/shots/history.png", full_page=True)
        print("errors:", errs or "none")
        await b.close()
asyncio.run(main())
