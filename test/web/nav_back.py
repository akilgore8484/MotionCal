"""0.30.1: the sidebar leads back to the printer's own interface."""
import asyncio
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765


async def main():
    fails = []
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        for w, h in ((1240, 900), (420, 860)):
            pg = await b.new_page(viewport={"width": w, "height": h})
            errs = []
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
            await pg.wait_for_timeout(1500)
            a = pg.locator("#navBack")
            if not await a.is_visible():
                fails.append("%d: link not visible" % w)
            if await a.get_attribute("href") != "/":
                fails.append("%d: href" % w)
            txt = (await a.inner_text()).strip()
            if txt != "Mainsail":
                fails.append("%d: label %r" % (w, txt))
            await a.click()
            await pg.wait_for_timeout(800)
            if "mainsail" not in (await pg.content()).lower() or "/motioncal" in pg.url:
                fails.append("%d: did not go back (%s)" % (w, pg.url))
            if errs:
                fails.append("%d: %s" % (w, errs))
            await pg.close()
        await b.close()
    for f in fails:
        print("FAIL", f)
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)


asyncio.run(main())
