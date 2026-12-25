"""0.44.0 (finding 43): deleting runs from History, gone through as a user would.

  python3 d_delete_view.py <port> <data folder of the mock printer>

A run with report and zip; a run another tab is showing; the newest run; the run of the test that is running (refused,
with the reason); a run while printing; Cancel; two deletes in a row; the data line on the Overview afterwards; the
Compare pickers afterwards. Works with the MotionCal service on (the run list comes from it) and off (from Klipper).
"""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
FAILS = []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "  | %s" % (detail,)))
    if not ok:
        FAILS.append(what)


def get(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=10))


def files(rid):
    return [os.path.isdir(os.path.join(DATA, "runs", rid)),
            os.path.exists(os.path.join(DATA, "reports", "MotionCal-%s.html" % rid)),
            os.path.exists(os.path.join(DATA, "reports", "MotionCal-%s.zip" % rid))]


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await (await b.new_context(viewport={"width": 1320, "height": 900})).new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        q = pg.evaluate
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(3500)
        print("service on:", await q("!!svcOK"))

        async def history():
            await pg.click("nav button[data-tab=history]"); await pg.wait_for_selector("#hist [data-del]", timeout=10000)
            await pg.wait_for_timeout(300)

        async def delete(rid, yes=True):
            await pg.click('#hist [data-del="%s"]' % rid); await pg.wait_for_selector("#confirm[open]", timeout=5000)
            title = await q("document.getElementById('cfTitle').textContent")
            body = await q("document.getElementById('cfBody').textContent")
            await pg.click("#cfYes" if yes else "#cfNo"); await pg.wait_for_timeout(2200 if yes else 400)
            return title, body, await q("document.getElementById('banner').textContent")

        ids = lambda: q("runs.map(r=>r.id)")
        listed = lambda: q("[...document.querySelectorAll('#hist [data-del]')].map(b=>b.dataset.del)")

        await history()
        all0 = await ids()
        n0 = len(all0)
        await pg.wait_for_function("S&&S.disk&&S.disk.runs!=null", timeout=15000)
        disk0 = await q("S.disk")
        check(sorted(await listed()) == sorted(all0), "every run in History has a Delete button (%d)" % n0)

        # 1. a run with report and zip
        withzip = next((r for r in all0 if files(r) == [True, True, True]), None)
        check(withzip is not None, "the mock has a run with a report and a zip")
        title, body, ban = await delete(withzip, yes=False)
        check(withzip in title and "cannot be undone" in body and files(withzip) == [True, True, True] and withzip in await listed(),
              "Cancel: the confirmation names the run and says it cannot be undone; nothing is deleted", (title, body))
        title, body, ban = await delete(withzip)
        check(files(withzip) == [False, False, False] and withzip not in await listed() and ("Run %s deleted" % withzip) in ban and "MB freed" in ban,
              "a run with report and zip: folder, report and zip are gone, the row is gone, the freed space is said", (files(withzip), ban))
        cmp_ = await q("[...document.querySelectorAll('#cmpA option,#cmpB option')].map(o=>o.value)")
        check(withzip not in cmp_ and len(cmp_) > 0, "the Compare pickers no longer offer the deleted run")

        # 2. a run another tab is showing
        shown = await q("(runs.filter(r=>(r.done||[]).some(x=>x.startsWith('shaper_')))[1]||{}).id")
        if shown:
            await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1200)
            await pg.select_option("#t-shaper select", shown); await pg.wait_for_timeout(1500)
            await history()
            await delete(shown)
            await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(2000)
            txt = await q("document.getElementById('t-shaper').textContent")
            pick = await q("document.querySelector('#t-shaper select').value")
            check("Could not show" not in txt and "not found" not in txt and pick != shown
                  and await q("document.querySelectorAll('#t-shaper .card[data-shaxis]').length") > 0,
                  "a run the Input shaper tab was showing: that tab shows its newest run afterwards", (pick, txt[:120]))
        else:
            check(False, "two runs with an input shaper test in the mock")

        # 3. the newest run, and 7. straight after it another one (two in a row)
        await history()
        newest = (await ids())[0]
        t1 = await delete(newest)
        second = (await ids())[0]
        t2 = await delete(second)
        now = await ids()
        check(newest not in now and second not in now and files(newest)[0] is False and files(second)[0] is False
              and "deleted" in t1[2] and "deleted" in t2[2], "the newest run, and the next one straight after it", (t1[2], t2[2]))
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(2500)
        ov = await q("document.getElementById('t-overview').textContent")
        check("Could not show" not in ov and "not found" not in ov and "undefined" not in ov, "the Overview draws without the deleted runs", ov[:200])

        # 4. the run of the test that is running: refused, with the reason
        await history()
        live = (await ids())[0]
        get("/mock/live?run=" + live)
        t = await delete(live)
        check(files(live)[0] is True and live in await listed() and "Not deleted" in t[2] and "test that is running now" in t[2] and "internal error" not in t[2],
              "the run of the test that is running: refused, and the reason is shown", t[2])
        get("/mock/live?run=")

        # 5. while a print runs
        get("/mock/state?print=printing"); await pg.wait_for_timeout(1500)
        victim = (await ids())[-1]
        t = await delete(victim)
        get("/mock/state?print=standby")
        check(files(victim)[0] is False and "deleted" in t[2], "while a print runs: a run can be deleted (nothing moves, Klipper's main loop is not held)", t[2])

        # 8. the data line afterwards
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1500)
        try:
            await pg.wait_for_function("S&&S.disk&&S.disk.runs===%d" % (n0 - 5), timeout=15000)
        except Exception:
            pass
        disk1 = await q("S.disk")
        line = await q("document.getElementById('stDisk').textContent")
        check(disk1["runs"] == n0 - 5 and disk1["data_mb"] <= disk0["data_mb"] and ("%d runs" % (n0 - 5)) in line and "free" in line,
              "the Overview's data line follows: %d runs before, %d after (%s)" % (disk0["runs"], disk1["runs"], line), (disk0, disk1))
        check(len(await ids()) == n0 - 5, "the run list has five runs fewer")
        check(not errs, "no page errors", errs[:3])
        await b.close()
    print("ALL PASS" if not FAILS else "FAILED: %d" % len(FAILS))
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
