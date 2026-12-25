"""What the dashboard does when things go wrong around it: the connection drops or hangs, the
theme changes while a form has edits, the camera fails.  Usage: reliability.py <port>"""
import sys, asyncio, json, urllib.request
from playwright.async_api import async_playwright
PORT = sys.argv[1]
URL = "http://127.0.0.1:%s/motioncal/" % PORT
Q = "**/printer/objects/query*"
GOOD = True


def check(ok, what):
    global GOOD
    GOOD &= bool(ok)
    print(("ok   " if ok else "FAIL ") + what)


async def state(pg):
    return {"pill": await pg.inner_text("#conn"), "status": (await pg.inner_text("#st h2")),
            "banner": await pg.inner_text("#banner"),
            "enabled": await pg.locator("[data-act]:not([disabled])").count(),
            "phase_enabled": await pg.locator("[data-ph]:not([disabled])").count(),
            "estop": await pg.locator("#estop").is_enabled()}


def sent():
    return json.load(urllib.request.urlopen("http://127.0.0.1:%s/mock/applied" % PORT))["scripts"]


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL); await pg.wait_for_timeout(2500)
        if await pg.locator("#shDlg").is_visible(): await pg.click("#shNo")
        s0 = await state(pg)
        check(s0["enabled"] >= 8 and "Idle" in s0["status"], "connected and idle: %d test buttons on" % s0["enabled"])

        # --- the status request fails
        await pg.route(Q, lambda r: r.abort()); await pg.wait_for_timeout(3200)
        s = await state(pg)
        check(s["pill"] == "no connection", "request fails: indicator says %r" % s["pill"])
        check("Connection lost" in s["status"] and "Idle" not in s["status"], "status card says %r, not the old state" % s["status"])
        check(s["enabled"] == 0 and s["phase_enabled"] == 0, "no test, home or phase control is on (%d, %d)" % (s["enabled"], s["phase_enabled"]))
        check("state is unknown" in s["banner"], "banner explains it")
        check(s["estop"], "emergency stop stays available")
        n = len(sent())
        await pg.evaluate("start(ACTIONS.find(a=>a.k==='home'))"); await pg.wait_for_timeout(600)
        check(len(sent()) == n and not await pg.locator("#confirm").is_visible(), "a start is refused before any dialog or request")
        await pg.click("nav button[data-tab=history]"); await pg.wait_for_timeout(1200)
        check(await pg.locator("#hist tr").count() > 2, "History stays viewable while disconnected")
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(800)
        check("Connection lost" in (await pg.inner_text("#st h2")), "coming back to the Overview still shows the loss")

        # --- it comes back
        await pg.unroute(Q); await pg.wait_for_timeout(2500)
        s = await state(pg)
        check("Idle" in s["status"] and s["enabled"] == s0["enabled"] and s["pill"] == s0["pill"], "connection restored: controls back (%d)" % s["enabled"])

        # --- the connection drops while a start dialog is open
        await pg.click("[data-act=home]"); await pg.wait_for_selector("#confirm[open]")
        await pg.route(Q, lambda r: r.abort()); await pg.wait_for_timeout(3200)
        n = len(sent()); await pg.click("#cfYes"); await pg.wait_for_timeout(800)
        check(len(sent()) == n, "a dialog confirmed after the loss sends nothing")
        check("nothing was sent" in await pg.inner_text("#banner"), "and says so")
        await pg.unroute(Q); await pg.wait_for_timeout(2500)

        # --- the status request hangs instead of failing
        hold = []
        await pg.route(Q, lambda r: hold.append(r)); await pg.wait_for_timeout(8500)
        s = await state(pg)
        check("Connection lost" in s["status"] and s["enabled"] == 0, "a hanging request counts as lost after 6 s (%r)" % s["status"])
        await pg.unroute(Q)
        for r in hold:
            try: await r.abort()
            except Exception: pass
        await pg.wait_for_timeout(3000)
        check("Idle" in (await state(pg))["status"], "and recovers when requests answer again")

        # --- an old answer arriving after a newer one must not win
        late = []
        async def slow_first(route):
            if not late: late.append(route); return          # hold the first one back
            await route.continue_()
        await pg.route(Q, slow_first); await pg.evaluate("poll()"); await pg.wait_for_timeout(300)
        await pg.evaluate("poll()"); await pg.wait_for_timeout(1200)
        await late[0].fulfill(status=200, content_type="application/json", body=json.dumps({"result": {"status": {
            "webhooks": {"state": "shutdown", "state_message": "OLD ANSWER"}, "motioncal": None}}}))
        await pg.wait_for_timeout(500); await pg.unroute(Q)
        check("OLD ANSWER" not in await pg.inner_text("body"), "an older answer that arrives late is ignored")
        await pg.wait_for_timeout(1500)

        # --- the theme (the Settings tab and its form are gone in 0.21.0; the options live in
        #     each test's start dialog, which test/web/phase_dialogs.py covers)
        check(await pg.locator("nav button[data-tab]").count() == 11, "eleven tabs (Drivers since 0.40.0, Sensorless homing since 0.40.3, Mechanics since 0.43.0): no Settings tab")
        await pg.emulate_media(color_scheme="dark"); await pg.wait_for_timeout(300)
        await pg.click("nav button[data-tab=phase]"); await pg.wait_for_timeout(1500); n1 = await pg.locator("#t-phase svg").count()
        await pg.emulate_media(color_scheme="light"); await pg.wait_for_timeout(1500)
        check(n1 > 0 and await pg.locator("#t-phase svg").count() == n1, "charts are still drawn after a theme change (%d)" % n1)

        # --- ML-005: the connection is lost while the options of a confirmed test are being saved
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
        late_held = []; late_sent = []
        async def hold_settings(route):
            if route.request.method == "POST": late_held.append(route)
            else: await route.continue_()
        async def watch_run(route):
            late_sent.append(route.request.post_data or ""); await route.fulfill(status=200, content_type="application/json", body='{"result":{"queued":"intercepted"}}')
        await pg.route("**/printer/motioncal/settings*", hold_settings)
        await pg.route("**/printer/motioncal/run*", watch_run)
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(400); await pg.click("#cfYes"); await pg.wait_for_timeout(600)
        check(len(late_held) == 1 and not late_sent, "test confirmed; its options are still being saved, nothing sent yet")
        await pg.route(Q, lambda r: r.abort()); await pg.wait_for_timeout(3500)
        check("Connection lost" in (await state(pg))["status"], "meanwhile the connection is lost")
        for r in late_held: await r.continue_()
        await pg.wait_for_timeout(1500)
        check(not late_sent, "the command is NOT sent once the options are saved (sent: %r)" % late_sent)
        check("Not started" in await pg.inner_text("#banner"), "and the page says it was not started")
        await pg.unroute(Q); await pg.wait_for_timeout(2500)
        check(not late_sent, "nor is it sent by itself when the connection returns")
        await pg.unroute("**/printer/motioncal/settings*")
        await pg.click("[data-act=all]"); await pg.wait_for_timeout(400); await pg.click("#cfYes"); await pg.wait_for_timeout(1500)
        check(len(late_sent) == 1 and '"collect"' in late_sent[0], "with the connection back, confirming again sends it once")
        await pg.unroute("**/printer/motioncal/run*")

        # --- camera
        async def cam(pg):
            return {"vis": await pg.evaluate("getComputedStyle(document.getElementById('camImg')).visibility"),
                    "msg": await pg.inner_text("#camMsg"), "w": await pg.evaluate("document.getElementById('camImg').naturalWidth")}
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1500)
        if not await pg.locator("#cam").is_visible(): await pg.click("#camBtn"); await pg.wait_for_timeout(1500)
        c = await cam(pg)
        check(c["vis"] == "visible" and c["msg"] == "" and c["w"] > 0, "camera working: picture shown, no message")
        await pg.route("**/cam.jpg*", lambda r: r.fulfill(status=404, body="")); await pg.route("**/webcam/**", lambda r: r.fulfill(status=404, body=""))
        await pg.wait_for_timeout(4500); c = await cam(pg)
        check(c["vis"] == "hidden" and "No picture" in c["msg"], "camera fails after working: picture hidden, message %r" % c["msg"])
        await pg.unroute("**/cam.jpg*"); await pg.unroute("**/webcam/**"); await pg.wait_for_timeout(4500); c = await cam(pg)
        check(c["vis"] == "visible" and c["msg"] == "", "camera returns: picture back, message gone")
        opts = await pg.locator("#camSel option").count()
        if opts > 1:
            await pg.route("**/cam.jpg*", lambda r: r.fulfill(status=404, body="")); await pg.route("**/webcam/**", lambda r: r.fulfill(status=404, body=""))
            await pg.select_option("#camSel", "1"); await pg.wait_for_timeout(2500); c = await cam(pg)
            check(c["vis"] == "hidden" and "mjpeg cam" in c["msg"], "other camera with a dead stream: hidden, message names that camera (%r)" % c["msg"])
            await pg.unroute("**/cam.jpg*"); await pg.unroute("**/webcam/**")
            await pg.select_option("#camSel", "0"); await pg.wait_for_timeout(2500); c = await cam(pg)
            check(c["vis"] == "visible" and c["msg"] == "", "switching back shows the first camera, no leftover message")
        await pg.click("#camClose"); await pg.wait_for_timeout(300); await pg.click("#camBtn"); await pg.wait_for_timeout(2500); c = await cam(pg)
        check(c["vis"] == "visible" and c["msg"] == "", "hide and reopen works")
        for scheme in ("dark", "light"):
            await pg.emulate_media(color_scheme=scheme)
            await pg.route("**/cam.jpg*", lambda r: r.fulfill(status=404, body="")); await pg.route("**/webcam/**", lambda r: r.fulfill(status=404, body=""))
            await pg.wait_for_timeout(4200); await pg.locator("#cam").screenshot(path="/tmp/ui/cam-fail-%s.png" % scheme)
            await pg.unroute("**/cam.jpg*"); await pg.unroute("**/webcam/**"); await pg.wait_for_timeout(600)
        check(not errs, "no page errors %s" % (errs or ""))
        await b.close()
    print("PASS" if GOOD else "FAILED"); sys.exit(0 if GOOD else 1)
asyncio.run(main())
