"""The save-shaper routine, end to end against the mock printer.

What is checked every time: the words in the green box, the command that
reached the printer, and what the printer then reported are the same thing.
Run on a server started without MOCK_LAST_RUN (so nothing opens by itself).
"""
import asyncio, json, sys, urllib.request
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
BASE = "http://127.0.0.1:%s" % PORT
def get(path): return json.load(urllib.request.urlopen(BASE + path))
FAILS = []
def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok: FAILS.append(name)

async def open_dialog(pg):
    await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1200)
    await pg.click("text=Change the input shaper…"); await pg.wait_for_timeout(600)

async def rows(pg, ax):
    return await pg.eval_on_selector_all('#shRows tr[data-shrow^="%s|"]' % ax,
        "els => els.map(e => ({id: e.dataset.shrow.split('|')[1], shaper: e.children[2].innerText.trim().toLowerCase(), freq: (+e.children[3].innerText).toFixed(1), sel: e.classList.contains('sel')}))")

def sent_of(script):
    kv = dict(x.split("=") for x in script.split()[1:])
    return {ax: (kv[ax + "_TYPE"].lower(), kv[ax + "_FREQ"]) for ax in "XY" if ax + "_TYPE" in kv}, kv

async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1280, "height": 950}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        get("/mock/reset")
        await pg.goto(BASE + "/motioncal/"); await pg.wait_for_timeout(2500)
        await pg.evaluate("localStorage.removeItem('motioncal.shaperSent');localStorage.removeItem('motioncal.shaperSeen')")
        await pg.reload(); await pg.wait_for_timeout(2500)

        # ---- the Overview card shows the live setting
        card = await pg.locator(".card:has(h2:text-is('Input shaper'))").inner_text()
        check("overview card shows what is in use", "MZV 62.0 Hz" in card and "MZV 63.8 Hz" in card, card)

        # ---- 1. every row of Y, one at a time: box text == command sent == printer's record
        await open_dialog(pg)
        check("dialog has no dropdowns", await pg.locator("#shDlg select").count() == 0)
        ry = await rows(pg, "Y"); rx = await rows(pg, "X")
        check("dialog lists options", len(ry) >= 3 and len(rx) >= 3, (len(rx), len(ry)))
        await pg.click("#shNo")
        tried = 0
        for i, row in enumerate(ry):
            await open_dialog(pg)
            await pg.click('#shRows tr[data-shrow="Y|%s"]' % row["id"])
            await pg.uncheck('[data-shuse="X"]')
            will = await pg.locator("#shWill").inner_text()
            want = "Y: %s %s Hz" % (row["shaper"].upper(), row["freq"])
            n0 = len(get("/mock/applied")["applied"])
            await pg.click("#shApply"); await pg.wait_for_timeout(1700)
            ap = get("/mock/applied")["applied"]
            sent, kv = sent_of(ap[-1]) if len(ap) > n0 else ({}, {})
            live = get("/printer/objects/query?motioncal")["result"]["status"]["motioncal"]
            ok = (want in will and sent == {"Y": (row["shaper"], row["freq"])} and "SAVE" not in kv
                  and live["shaper"]["y"]["type"] == row["shaper"] and abs(live["shaper"]["y"]["freq"] - float(row["freq"])) < 0.06
                  and live["shaper_last"]["state"] == "applied")
            if not ok: check("row %d (%s %s): box, command and printer agree" % (i, row["shaper"], row["freq"]), False, (will, sent, live["shaper"], live["shaper_last"]))
            tried += 1
            if tried == 1:
                res = await pg.locator("#shResult").inner_text()
                check("outcome box after 'use now, save later'", "In use now, waiting to be saved" in res and want in res and kv.get("QUEUE") == "1", (res, kv))
        check("all %d Y rows: box, command and printer agree" % tried, not any(f.startswith("row ") for f in FAILS))

        # ---- 2. things that must NOT change the choice
        get("/mock/reset"); await pg.reload(); await pg.wait_for_timeout(2500)
        await open_dialog(pg)
        ry = await rows(pg, "Y"); pick = ry[-1]
        await pg.click('#shRows tr[data-shrow="Y|%s"]' % pick["id"])
        box = await pg.locator('[data-shlist="Y"]').bounding_box()
        await pg.mouse.move(box["x"] + 200, box["y"] + 60)
        for _ in range(6): await pg.mouse.wheel(0, 120)          # scrolling the list
        for k in ["m", "M", "z", "e", "3", "ArrowDown", "ArrowUp", "PageDown", "Home", "End"]:
            await pg.keyboard.press(k)                            # stray keys
        await pg.wait_for_timeout(3500)                           # several status polls
        await pg.evaluate("offerShaper(shSel.run,false)")         # something tries to open it again
        await pg.evaluate("offerShaper(shSel.run,true)"); await pg.wait_for_timeout(500)
        after = [r for r in await rows(pg, "Y") if r["sel"]]
        check("wheel, stray keys, polls and re-open attempts leave the choice alone", len(after) == 1 and after[0]["id"] == pick["id"], after)
        will = await pg.locator("#shWill").inner_text()
        rxsel = [r for r in await rows(pg, "X") if r["sel"]][0]
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shSave"); await pg.wait_for_timeout(900)
        res = await pg.locator("#shResult").inner_text()
        check("says it is waiting, not that it is saved", "Waiting for the printer" in res and "Saved and confirmed" not in res, res)
        sent, kv = sent_of(get("/mock/applied")["applied"][-1])
        check("save: command is exactly what the box said",
              sent == {"X": (rxsel["shaper"], rxsel["freq"]), "Y": (pick["shaper"], pick["freq"])} and kv.get("SAVE") == "1"
              and ("Y: %s %s Hz" % (pick["shaper"].upper(), pick["freq"])) in will and ("X: %s %s Hz" % (rxsel["shaper"].upper(), rxsel["freq"])) in will, (will, sent, kv))
        await pg.wait_for_timeout(4500)
        res = await pg.locator("#shResult").inner_text()
        check("after the restart: saved and confirmed, with the printer's own values",
              "Saved and confirmed" in res and ("Y: %s %s Hz" % (pick["shaper"].upper(), pick["freq"])) in res, res)
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
        card = await pg.locator(".card:has(h2:text-is('Input shaper'))").inner_text()
        check("overview card updated without a reload", ("%s %s Hz" % (pick["shaper"].upper(), pick["freq"])) in card, card)
        await pg.screenshot(path="/tmp/mock/shots/shaper-saved.png")
        await pg.reload(); await pg.wait_for_timeout(2500)
        card = await pg.locator(".card:has(h2:text-is('Input shaper'))").inner_text()
        check("overview card right after a hard reload", ("%s %s Hz" % (pick["shaper"].upper(), pick["freq"])) in card, card)
        await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1200)
        tab = await pg.locator("#t-shaper").inner_text()
        after_now = tab.split("In use now")[-1][:90] if "In use now" in tab else ""
        check("shaper tab has an 'In use now' row with the live setting", pick["shaper"].upper() in after_now and pick["freq"] in after_now and "Current setting" not in tab, after_now)

        # ---- 3. the printer comes back with something else: must be reported, loudly
        get("/mock/reset"); get("/mock/fault?shaper=keep_y"); await pg.reload(); await pg.wait_for_timeout(2500)
        await open_dialog(pg); ry = await rows(pg, "Y")
        await pg.click('#shRows tr[data-shrow="Y|%s"]' % ry[-1]["id"]); await pg.click("#shSave"); await pg.wait_for_timeout(5500)
        res = await pg.locator("#shResult").inner_text()
        check("printer kept its old Y: reported as NOT saved as asked", "NOT saved as asked" in res and "Y: asked for" in res and "MZV 63.8 Hz" in res, res)
        await pg.screenshot(path="/tmp/mock/shots/shaper-differs.png")
        get("/mock/reset"); get("/mock/fault?shaper=refuse"); await pg.reload(); await pg.wait_for_timeout(2500)
        await open_dialog(pg); await pg.click("#shSave"); await pg.wait_for_timeout(2500)
        res = await pg.locator("#shResult").inner_text()
        check("SAVE_CONFIG refuses: reported with the reason", "not saved" in res and "included" in res, res)

        # ---- 4. applied but not saved: the card says printer.cfg differs
        get("/mock/reset"); await pg.reload(); await pg.wait_for_timeout(2500)
        await open_dialog(pg); ry = await rows(pg, "Y")
        await pg.click('#shRows tr[data-shrow="Y|%s"]' % ry[-1]["id"]); await pg.uncheck('[data-shuse="X"]'); await pg.click("#shApply"); await pg.wait_for_timeout(1800)
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1500)
        card = await pg.locator(".card:has(h2:text-is('Input shaper'))").inner_text()
        check("card flags a setting that is in use but not in printer.cfg", "printer.cfg has MZV 63.8 Hz" in card, card)

        # ---- 4b. saving the waiting list: more (or less) than the last dialog sent is not "something different"
        async def one_axis(other, button):
            await open_dialog(pg); await pg.uncheck('[data-shuse="%s"]' % other); await pg.click(button)
            await pg.wait_for_timeout(3000)
        await one_axis("Y", "#shSave"); await pg.wait_for_timeout(4500)      # Y is waiting from section 4
        res = await pg.locator("#shResult").inner_text()
        check("Y was waiting, X saved from the dialog: both saved, no false alarm",
              "Saved and confirmed" in res and "something different" not in res and "Y: " in res, res)
        get("/mock/reset"); await pg.reload(); await pg.wait_for_timeout(2500)
        await one_axis("X", "#shApply"); await pg.click("#shResOk"); await pg.wait_for_timeout(300)
        await pg.click("#pendSave"); await pg.wait_for_timeout(600)
        res = await pg.locator("#shResult").inner_text()
        check("the list saved from the bar: waiting for the printer, no false alarm",
              "Waiting for the printer" in res and "something different" not in res, res)
        await pg.wait_for_timeout(6500)
        res = await pg.locator("#shResult").inner_text()
        check("the list saved from the bar: saved and confirmed", "Saved and confirmed" in res, res)

        # ---- 5. a single failed answer is not "connection lost"
        get("/mock/reset"); await pg.reload(); await pg.wait_for_timeout(2500)
        seen = []
        async def watch(ms):
            for _ in range(ms // 100):
                seen.append(await pg.locator("#st h2").inner_text()); await pg.wait_for_timeout(100)
        get("/mock/blip?n=2"); await watch(3000)
        check("two failed answers in a row do not show 'Connection lost'", not any("Connection lost" in x for x in seen), set(seen))
        check("the gaps are noted", await pg.evaluate("blips.length") >= 1)
        seen.clear(); get("/mock/blip?n=40"); await watch(6000)
        check("a real outage still shows 'Connection lost'", any("Connection lost" in x for x in seen), set(seen))
        get("/mock/blip?n=0"); await pg.wait_for_timeout(2500)
        check("and recovers", "Connection lost" not in await pg.locator("#st h2").inner_text())
        check("no page errors", not errs, errs)
        get("/mock/reset")
        await b.close()
    print("RESULT:", "PASS" if not FAILS else "FAIL %s" % FAILS)
asyncio.run(main())
sys.exit(1 if FAILS else 0)
