import sys, asyncio
from playwright.async_api import async_playwright
URL = "http://127.0.0.1:8765/motioncal/"
TABS = ["Overview", "Phase correction", "Input shaper", "Belts", "Vibrations", "History"]
async def main(scheme):
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox","--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900}, color_scheme=scheme)
        errs = []
        pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
        pg.on("console", lambda m: m.type == "error" and errs.append("console: " + m.text))
        await pg.goto(URL); await pg.wait_for_timeout(2500)
        for i, t in enumerate(TABS):
            await pg.click("nav button[data-tab]:nth-of-type(%d)" % (i + 1)); await pg.wait_for_timeout(1500)
            bad = await pg.locator("p.bad").all_text_contents()
            if bad: errs.append("%s: %s" % (t, bad))
            await pg.screenshot(path="/tmp/mock/shots/%s-%d.png" % (scheme, i), full_page=True)
        print(scheme, "errors:", errs or "none")
        await b.close()
asyncio.run(main(sys.argv[1]))
