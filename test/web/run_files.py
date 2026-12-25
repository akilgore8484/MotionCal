"""The dashboard fetches a run's files itself through Moonraker's file server
and does not ask Klipper for them (0.22.1); where the files cannot be fetched
it falls back to asking Klipper. Needs a mock dashboard with at least one
measurement run that has belt results.

  python3 test/web/run_files.py [port]
"""
import sys, json, asyncio, urllib.request
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8767"
BASE = "http://127.0.0.1:%s" % PORT


def calls():
    return json.load(urllib.request.urlopen(BASE + "/mock/calls"))["calls"]


async def main():
    fails = []
    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        fetched = []
        pg.on("request", lambda r: "/server/files/config/" in r.url and r.url.endswith(".json") and fetched.append(r.url))
        before = calls().get("motioncal/run_data", 0)
        await pg.goto(BASE + "/motioncal/")
        await pg.wait_for_timeout(2500)
        for n in ("belts", "shaper", "phase", "vib", "history", "exp", "overview"):   # every tab that shows run data
            await pg.click("nav button[data-tab=%s]" % n)
            await pg.wait_for_timeout(1200)
        await pg.click("nav button[data-tab=belts]")
        await pg.wait_for_timeout(1200)
        t = await pg.locator("#t-belts").inner_text()
        check("similarity" in t or "no rating" in t, "belt results are shown")
        check(len(fetched) >= 2, "run files fetched from the file server (%d requests)" % len(fetched))
        check(any(u.endswith("/results.json") for u in fetched) and any(u.endswith("/meta.json") for u in fetched),
              "meta.json and results.json among them")
        after = calls().get("motioncal/run_data", 0)
        # 0.44.0: one exception. A belt run measured before 0.44.0 has no rating in its file; with the MotionCal service off
        # the page asks Klipper once per such run for it (read off Klipper's main loop). Nothing else asks.
        old_belts = await pg.evaluate("Object.keys(beltFresh).length")
        check(after - before <= old_belts <= 2, "Klipper was asked for run data only for the rating of an older belt run (%d requests, %d such runs shown)" % (after - before, old_belts))
        check(errs == [], "no page errors %s" % (errs or ""))
        # -- files cannot be fetched: Klipper is asked instead, and the page still works
        urllib.request.urlopen(BASE + "/mock/nofiles").read()
        pg2 = await b.new_page(viewport={"width": 1240, "height": 900})
        await pg2.goto(BASE + "/motioncal/")
        await pg2.wait_for_timeout(2500)
        await pg2.click("nav button[data-tab=belts]")
        await pg2.wait_for_timeout(2000)
        t = await pg2.locator("#t-belts").inner_text()
        check("similarity" in t or "no rating" in t, "without file access: belt results are still shown")
        check(calls().get("motioncal/run_data", 0) > after, "without file access: Klipper is asked")
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
