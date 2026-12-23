"""History: View must show the report inside the page, also when the server sends
the file as a download (as Moonraker does). Overview: a Motor survey card.
Usage: history_view.py <port>"""
import sys, asyncio
from playwright.async_api import async_playwright
URL = "http://127.0.0.1:%s/motioncal/" % sys.argv[1]


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what); return bool(ok)


async def shown(pg):
    """Text length of the report inside the viewer frame (0 = blank)."""
    f = pg.locator("#viewer iframe")
    if not await f.count(): return 0, ""
    fr = await (await f.element_handle()).content_frame()
    if fr is None: return 0, ""
    try:
        await fr.wait_for_load_state("load", timeout=5000)
        t = await fr.inner_text("body")
        return len(t), " ".join(t.split())[:60]
    except Exception:
        return 0, ""


async def main():
    good = True
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900}, accept_downloads=True)
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL); await pg.wait_for_timeout(1500)
        ov = await pg.inner_text("#latest")
        good &= check("Motor survey" in ov and "µm" in ov, "Overview has a Motor survey card: %r" % ov[ov.find("Motor survey"):][:120].replace("\n", " | "))
        await pg.click("nav button[data-tab=history]"); await pg.wait_for_timeout(1200)
        views = pg.locator("#hist [data-view]")
        n = await views.count()
        good &= check(n > 0, "History lists %d reports" % n)
        for i in range(min(n, 3)):
            await views.nth(i).click(); await pg.wait_for_timeout(1500)
            size, title = await shown(pg)
            good &= check(size > 200 and ("MotionCal" in title or "MotionLab" in title), "View %d shows the report (%d characters, starts %r)" % (i + 1, size, title))
        # from the Overview card
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
        btn = pg.locator("#latest .card", has_text="Motor survey").locator("button.b")
        await btn.click(); await pg.wait_for_timeout(2500)
        size, title = await shown(pg)
        on = await pg.locator("nav button.on").inner_text()
        good &= check(on == "History" and size > 200, "the card's button opens that run's report in History (%d characters)" % size)
        good &= check(not errs, "no page errors %s" % (errs or ""))
        await b.close()
    print("PASS" if good else "FAILED"); sys.exit(0 if good else 1)
asyncio.run(main())
