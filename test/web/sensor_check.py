"""Sensor check button: no dialog, no movement, result in words on the Overview."""
import asyncio, json, sys, urllib.request
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
BASE = "http://127.0.0.1:%s" % PORT
def get(path): return json.load(urllib.request.urlopen(BASE + path))
FAILS = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok: FAILS.append(name)
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1280, "height": 1100}, color_scheme="dark")
        errs = []; pg.on("pageerror", lambda e: errs.append(str(e)))
        get("/mock/reset"); await pg.goto(BASE + "/motioncal/"); await pg.wait_for_timeout(2500)
        check("no Sensors card before a check", await pg.locator(".card:has(h2:text-is('Sensors'))").count() == 0)
        n0 = len(get("/mock/applied")["scripts"])
        await pg.click("[data-act=acc]"); await pg.wait_for_timeout(500)
        check("starts at once: no confirm dialog", not await pg.locator("#confirm").is_visible())
        await pg.wait_for_timeout(3500)
        sent = get("/mock/applied")["scripts"][n0:]
        check("sends the no-movement command only", sent == ["MOTIONCAL_SENSOR_CHECK"], sent)
        card = await pg.locator(".card:has(h2:text-is('Sensors'))").inner_text()
        check("card: connected, rate and usable band", "adxl345" in card and "Connected" in card and "3,082 samples/s" in card.replace("3082", "3,082") and "1,156 Hz" in card.replace("1156", "1,156"), card)
        check("card: what the band covers", "sweep to 135 Hz: covered" in card and "4th to 185" in card, card)
        check("card: a slower sensor's band is its own", "beacon" in card and "578 Hz" in card, card)
        await pg.screenshot(path="/tmp/mock/shots/sensors.png")
        get("/mock/fault?sensor=dead"); await pg.click("[data-act=acc]"); await pg.wait_for_timeout(4000)
        card = await pg.locator(".card:has(h2:text-is('Sensors'))").inner_text()
        check("a silent sensor is named as not working", "Not working" in card and "0 samples" in card and "Connected" in card, card)
        ban = await pg.locator("#banner").inner_text()
        check("banner says so too", "beacon NOT working" in ban, ban)
        check("no page errors", not errs, errs)
        get("/mock/reset"); await b.close()
    print("RESULT:", "PASS" if not FAILS else "FAIL %s" % FAILS)
asyncio.run(main())
sys.exit(1 if FAILS else 0)
