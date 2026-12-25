"""The top row of the Experimental tab: the Status card and the camera card.

0.40.0 put the camera card on the Experimental tab. 0.40.3 lays that tab out
like the Overview: the Status card first, the camera to its right, "Run an
experimental test" below at full width, then Reports.

Both cards exist once and move to whichever of the two tabs is in view, so no
id is there twice. Checked here: where they sit on both tabs, that the status
keeps updating on the tab in view (a test running, Stop, a lost connection),
that the camera picture is not started again by a tab change or a redraw, the
Camera button, a report open, a reload, a narrow window, and the layout in the
themes. Last, a printer without a webcam: no camera card, the Status
card takes the whole row on both tabs, and the Camera button says why there is
no picture. And the sentence shown when the printer is not homed, which names
the Overview on the Experimental tab (the Home button is there).

    python3 test/web/cam_exp.py PORT

Screenshots go to $MC_SHOTS (default /tmp/cam_exp_shots).

This file may be distributed under the terms of the GNU GPLv3 license."""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
SHOTS = os.environ.get("MC_SHOTS", "/tmp/cam_exp_shots")
INJECTED = os.environ.get("MC_THEME", "")
THEMES = ["instrument", "slate", "titanium", "duotone", "machined", "clean"]
Q = "**/printer/objects/query*"
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:400]))
    if not ok:
        FAILS.append(name)


STATE = """() => {const c=document.getElementById('cam'),i=document.getElementById('camImg');
  const p=c.parentNode;const r=c.getBoundingClientRect();
  return {hidden:c.classList.contains('hidden'),slot:p?p.id:null,
          inTab:(c.closest('section')||{}).id||null,shown:r.width>50&&r.height>50,
          src:!!i.getAttribute('src'),w:Math.round(r.width),
          tab:(document.querySelector('nav button.on')||{dataset:{}}).dataset.tab}}"""

# the top row of the tab in view, and what follows it
ROW = """() => {const q=s=>document.querySelectorAll(s).length, R=e=>{const r=e.getBoundingClientRect();
    return {l:Math.round(r.left),t:Math.round(r.top),r:Math.round(r.right),b:Math.round(r.bottom),w:Math.round(r.width),h:Math.round(r.height)}};
  const st=document.getElementById('st'),cam=document.getElementById('cam'),slot=st.parentNode;
  const acts=document.getElementById('expActs'),reps=document.getElementById('expReports');
  const cs=getComputedStyle(st),h2=st.querySelector('h2');
  return {n:{st:q('[id="st"]'),stop:q('[id="stopBtn"]'),log:q('[id="log"]'),cam:q('[id="cam"]'),card:q('[data-help="status"]')},
    slot:slot?slot.id:null,first:!!slot&&slot.firstElementChild===st,next:!!slot&&st.nextElementSibling===cam,
    kids:slot?[...slot.children].map(e=>e.id||e.className):[],
    inTab:(st.closest('section')||{}).id||null,st:R(st),cam:R(cam),slotBox:slot?R(slot):null,
    run:acts?R(acts.parentNode):null,runIn:acts?(acts.parentNode.parentNode||{}).id:null,reps:reps?R(reps.parentNode):null,
    head:h2?h2.textContent.replace(/\\s+/g,' ').trim():'',text:st.innerText.replace(/\\s+/g,' ').trim(),
    help:!!st.querySelector('.hbtn[data-hkey="status"]'),
    ink:h2?getComputedStyle(h2).color:'',bg:cs.backgroundColor,theme:document.documentElement.dataset.theme}}"""


def side_by_side(r):
    """The camera starts to the right of the Status card, on the same line, and the two are equally wide."""
    return (r["cam"]["l"] >= r["st"]["r"] - 2 and abs(r["cam"]["t"] - r["st"]["t"]) < 4
            and abs(r["cam"]["w"] - r["st"]["w"]) < 4)


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(1800)
        if await pg.locator("#shDlg").is_visible():
            await pg.click("#shNo")
        s = await pg.evaluate(STATE)
        if s["hidden"]:
            await pg.click("#camBtn")
            await pg.wait_for_timeout(900)
            s = await pg.evaluate(STATE)
        check("Overview: camera card beside Status with a picture",
              s["slot"] == "top2" and s["shown"] and s["src"], s)
        r = await pg.evaluate(ROW)
        check("Overview: the Status card leads the top row, the camera is next to it on its right",
              r["slot"] == "top2" and r["first"] and r["next"] and side_by_side(r), r)
        check("Overview: one Status card in the page, with its help icon",
              r["n"]["st"] == 1 and r["n"]["card"] == 1 and r["help"] and r["head"].startswith("Status: Idle"), r)
        ov = r

        gen0 = await pg.evaluate("camGen")
        await pg.click('nav button[data-tab="exp"]')
        await pg.wait_for_timeout(1500)
        s = await pg.evaluate(STATE)
        check("Experimental: the camera card is on the tab", s["inTab"] == "t-exp" and s["slot"] == "expTop", s)
        check("Experimental: it shows a picture", s["shown"] and s["src"], s)
        check("Experimental: the picture was not started again by the change of tab",
              await pg.evaluate("camGen") == gen0, (gen0, await pg.evaluate("camGen")))
        r = await pg.evaluate(ROW)
        check("Experimental: the Status card is on the tab, first in the top row",
              r["inTab"] == "t-exp" and r["slot"] == "expTop" and r["first"], r)
        check("Experimental: the top row holds the Status card and the camera, nothing else",
              r["kids"] == ["st", "cam"], r["kids"])
        check("Experimental: the camera sits to the right of Status, as on the Overview",
              r["next"] and side_by_side(r) and abs(r["st"]["w"] - ov["st"]["w"]) < 4
              and abs(r["cam"]["w"] - ov["cam"]["w"]) < 4, (r["st"], r["cam"], ov["st"], ov["cam"]))
        check("Experimental: still one Status card in the page (no id twice)",
              # 0.44.0 (finding 35): the stop button is part of the card and only hidden while nothing runs
              dict(r["n"], stop=0) == {"st": 1, "stop": 0, "log": 1, "cam": 1, "card": 1} and r["n"]["stop"] <= 1, r["n"])
        check("Experimental: same content as on the Overview, with the help icon",
              r["head"] == ov["head"] and r["text"] == ov["text"] and r["help"], (r["text"], ov["text"]))
        check("Experimental: 'Run an experimental test' is below the top row, at full width",
              r["run"] and r["runIn"] == "t-exp" and r["run"]["t"] >= max(r["st"]["b"], r["cam"]["b"])
              and abs(r["run"]["w"] - r["slotBox"]["w"]) < 4 and abs(r["run"]["l"] - r["slotBox"]["l"]) < 4,
              (r["run"], r["slotBox"], r["runIn"]))
        check("Experimental: Reports comes after the tests", r["reps"] and r["reps"]["t"] >= r["run"]["b"],
              (r["reps"], r["run"]))
        order = await pg.evaluate("""() => [...document.getElementById('t-exp').children]
            .filter(e=>!e.classList.contains('tabhelp')&&e.getBoundingClientRect().height>0)
            .map(e=>e.id||(e.querySelector(':scope > h2')||e).textContent.replace(/ⓘ/g,'').trim().slice(0,28))""")
        check("Experimental: order on the tab is top row, caution, tests, reports",
              order[0] == "expTop" and order[1] == "Experimental" and order[2].startswith("These tests and analyses")
              and order[3] == "Run an experimental test" and order[4] == "Reports", order)

        # the help of the Status card opens on this tab too
        await pg.click('#st .hbtn[data-hkey="status"]')
        await pg.wait_for_timeout(1300)                 # over a redraw of the card
        hb = await pg.locator('#st .helpbox[data-helpbox="status"]').count()
        ht = (await pg.inner_text('#st .helpbox')) if hb else ""
        check("Experimental: the Status help opens, and stays open across a redraw",
              hb == 1 and "emergency stop" in ht and "Stop" in ht, ht[:200])
        await pg.click('#st .helpbox .hx')
        await pg.wait_for_timeout(300)

        # the picture keeps running over a refresh of the tab (no restart, no flicker)
        gen1 = await pg.evaluate("camGen")
        await pg.evaluate("render('exp')")
        await pg.wait_for_timeout(700)
        s = await pg.evaluate(STATE)
        check("Experimental: still there after the tab redraws", s["slot"] == "expTop" and s["src"], s)
        r = await pg.evaluate(ROW)
        check("Experimental: after the redraw the Status card is still first, once, and the picture was not started again",
              r["slot"] == "expTop" and r["first"] and r["n"]["st"] == 1 and await pg.evaluate("camGen") == gen1, r["n"])

        # ---- the status is live on this tab: a test runs, Stop, the end
        TILES = "[...document.querySelectorAll('#expActs button[data-exp]')].filter(b=>!b.disabled).map(b=>b.dataset.exp)"
        tiles0 = await pg.evaluate(TILES)
        check("Experimental: idle and homed, the test tiles can be started", len(tiles0) >= 6, tiles0)
        await pg.evaluate("ep('run',{command:'test_belts',args:{}})")
        await pg.wait_for_function("document.querySelector('#st h2').textContent.includes('Running')", timeout=6000)
        await pg.wait_for_timeout(1300)
        r = await pg.evaluate(ROW)
        run = await pg.evaluate("""() => {const st=document.getElementById('st'),i=st.querySelector('.bar i'),b=document.getElementById('stopBtn'),l=document.getElementById('log');
            return {bar:!!i,width:i?i.style.width:'',stopIn:!!b&&st.contains(b),stopOn:!!b&&!b.disabled,log:l?l.textContent:'',logShown:!!l&&!l.classList.contains('hidden'),
                    tab:(document.querySelector('nav button.on')||{dataset:{}}).dataset.tab}}""")
        check("Experimental: while a test runs the card says Running, with its name, a progress bar and Stop",
              r["inTab"] == "t-exp" and "Status: Running" in r["head"] and "MOTIONCAL_TEST_BELTS" in r["text"]
              and run["bar"] and run["stopIn"] and run["stopOn"] and r["n"]["stop"] == 1, (r["text"][:200], run))
        check("Experimental: the log lines of the running test show in the card",
              run["logShown"] and "MOTIONCAL_TEST_BELTS started" in run["log"], run["log"][:200])
        check("Experimental: while a test runs the tiles below are greyed out, as the Overview's buttons are",
              await pg.evaluate(TILES) == [], await pg.evaluate(TILES))
        w1 = run["width"]
        await pg.wait_for_timeout(2200)
        w2 = await pg.evaluate("document.querySelector('#st .bar i').style.width")
        check("Experimental: the progress moves on while the tab is in view", w1 != w2, (w1, w2))
        await pg.screenshot(path=os.path.join(SHOTS, "running_%s.png" % (INJECTED or "instrument")), full_page=True)
        await pg.click("#stopBtn")
        await pg.wait_for_function("document.querySelector('#st h2').textContent.includes('Idle')", timeout=8000)
        r = await pg.evaluate(ROW)
        check("Experimental: Stop in the card works here; the card goes back to Idle and names the last task",
              run["tab"] == "exp" and r["inTab"] == "t-exp" and "Last: MOTIONCAL_TEST_BELTS" in r["text"]
              and "stopped from the dashboard" in r["text"], r["text"][:260])
        await pg.wait_for_timeout(1500)                 # the tab redraws after a test has ended
        check("Experimental: the test over, the same tiles can be started again",
              await pg.evaluate(TILES) == tiles0, (await pg.evaluate(TILES), tiles0))

        # ---- the connection is lost while this tab is in view
        await pg.route(Q, lambda rt: rt.abort())
        await pg.wait_for_timeout(3300)
        r = await pg.evaluate(ROW)
        check("Experimental: a lost connection shows in the card on this tab",
              r["inTab"] == "t-exp" and "Connection lost" in r["head"] and "Idle" not in r["head"], r["head"])
        check("Experimental: without a connection no test tile can be started",
              await pg.evaluate(TILES) == [], await pg.evaluate(TILES))
        # read in the same breath as the click: the card must not wait for the tab's data to arrive
        at_once = await pg.evaluate("""() => {document.querySelector('nav button[data-tab="overview"]').click();
            const st=document.getElementById('st');return {slot:st.parentNode.id,first:st.parentNode.firstElementChild===st,
              cam:document.getElementById('cam').parentNode.id,head:st.querySelector('h2').textContent}}""")
        check("to the Overview without a connection: the Status card is there at once, first in its row",
              at_once["slot"] == "top2" and at_once["first"] and at_once["cam"] == "top2"
              and "Connection lost" in at_once["head"], at_once)
        await pg.wait_for_timeout(600)
        r = await pg.evaluate(ROW)
        check("... and stays there once the tab has been redrawn",
              r["inTab"] == "t-overview" and r["slot"] == "top2" and r["first"] and "Connection lost" in r["head"]
              and r["n"]["st"] == 1, (r["slot"], r["head"], r["n"]))
        await pg.unroute(Q)
        await pg.wait_for_timeout(2600)
        r = await pg.evaluate(ROW)
        check("the connection is back: the card on the Overview says Idle again",
              r["inTab"] == "t-overview" and "Status: Idle" in r["head"], r["head"])
        await pg.click('nav button[data-tab="exp"]')
        await pg.wait_for_timeout(1300)
        check("Experimental: the connection back, the tiles can be started again",
              await pg.evaluate(TILES) == tiles0, (await pg.evaluate(TILES), tiles0))

        # the Camera button works here without jumping to Overview
        await pg.click("#camClose")
        await pg.wait_for_timeout(300)
        s = await pg.evaluate(STATE)
        check("Experimental: × hides the card", s["hidden"] and s["tab"] == "exp", s)
        r = await pg.evaluate(ROW)
        check("Experimental: with the camera hidden the Status card takes the whole row, as on the Overview",
              r["first"] and abs(r["st"]["w"] - r["slotBox"]["w"]) < 4, (r["st"], r["slotBox"]))
        await pg.click("#camBtn")
        await pg.wait_for_timeout(900)
        s = await pg.evaluate(STATE)
        check("Experimental: Camera button shows it again and stays on the tab",
              (not s["hidden"]) and s["tab"] == "exp" and s["slot"] == "expTop" and s["src"], s)

        # a report open: both cards stay in the top row, side by side
        first = pg.locator("#expReports button:not([disabled])").first
        if await first.count():
            await first.click()
            await pg.wait_for_timeout(600)
            s = await pg.evaluate(STATE)
            r = await pg.evaluate(ROW)
            check("Experimental, a report open: Status and camera still side by side above it",
                  s["shown"] and r["first"] and r["next"] and side_by_side(r) and r["run"]["h"] == 0
                  and await pg.locator("#expBack").is_visible(), (s, r["st"], r["cam"], r["run"]))
            await pg.click("#expBack")
            await pg.wait_for_timeout(300)
        else:
            check("Experimental: a report to open", False, "no report tile is enabled in this mock")

        # another tab: the picture stops
        await pg.click('nav button[data-tab="phase"]')
        await pg.wait_for_timeout(700)
        s = await pg.evaluate(STATE)
        check("Phase correction tab: picture stopped", not s["src"], s)
        # the Camera button there goes to Overview, as before
        await pg.evaluate("showCam(false)")
        await pg.click("#camBtn")
        await pg.wait_for_timeout(1500)
        s = await pg.evaluate(STATE)
        check("From another tab the Camera button opens Overview, as before",
              s["tab"] == "overview" and s["slot"] == "top2" and s["src"], s)
        r = await pg.evaluate(ROW)
        check("... and the Status card is back on the Overview, first in its row",
              r["slot"] == "top2" and r["first"] and r["next"] and r["n"]["st"] == 1, (r["slot"], r["kids"], r["n"]))

        # back and forth: both cards follow every time, the picture is never started again
        gen2 = await pg.evaluate("camGen")
        trail = []
        for tab, slot in (("exp", "expTop"), ("overview", "top2"), ("exp", "expTop"), ("overview", "top2")):
            await pg.click('nav button[data-tab="%s"]' % tab)
            await pg.wait_for_timeout(1300)
            r = await pg.evaluate(ROW)
            s = await pg.evaluate(STATE)
            trail.append((tab, r["slot"] == slot and r["first"] and r["next"] and r["n"]["st"] == 1 and r["n"]["cam"] == 1
                          and r["head"].startswith("Status: Idle") and s["slot"] == slot and s["src"] and side_by_side(r)))
        check("back and forth four times: Status and camera are on the tab in view every time",
              all(ok for _, ok in trail), trail)
        check("back and forth: the picture kept running (not started again)",
              await pg.evaluate("camGen") == gen2, (gen2, await pg.evaluate("camGen")))
        s = await pg.evaluate(STATE)
        check("Back on Overview: card beside Status again with a picture",
              s["slot"] == "top2" and s["shown"] and s["src"], s)
        # the status goes on updating on the Overview after the visits to Experimental
        await pg.evaluate("ep('run',{command:'test_belts',args:{}})")
        await pg.wait_for_function("document.querySelector('#st h2').textContent.includes('Running')", timeout=6000)
        r = await pg.evaluate(ROW)
        acts_off = await pg.evaluate("[...document.querySelectorAll('#acts [data-act]')].every(b=>b.disabled)")
        check("Overview: the card still follows a running test, and the test buttons grey out",
              r["inTab"] == "t-overview" and r["n"]["stop"] == 1 and acts_off, (r["head"], acts_off))
        await pg.click("#stopBtn")
        await pg.wait_for_function("document.querySelector('#st h2').textContent.includes('Idle')", timeout=8000)
        await pg.wait_for_timeout(1500)

        # ---- every theme: the same layout on both tabs, readable heading
        seen = {}
        for th in THEMES:
            await pg.evaluate("n => setTheme(n)", th)
            await pg.wait_for_timeout(350)
            rows = {}
            for tab in ("overview", "exp"):
                await pg.click('nav button[data-tab="%s"]' % tab)
                await pg.wait_for_timeout(1300)
                rows[tab] = await pg.evaluate(ROW)
                await pg.screenshot(path=os.path.join(SHOTS, "%s_%s.png" % (th, tab)), full_page=True)
            e, o = rows["exp"], rows["overview"]
            sw = await pg.evaluate("[document.documentElement.scrollWidth,document.documentElement.clientWidth]")
            check("%s: Experimental top row is Status then camera, as on the Overview, tests and reports below" % th,
                  e["theme"] == th and e["kids"] == ["st", "cam"] and side_by_side(e) and side_by_side(o)
                  and abs(e["st"]["w"] - o["st"]["w"]) < 4 and e["run"]["t"] >= max(e["st"]["b"], e["cam"]["b"])
                  and e["reps"]["t"] >= e["run"]["b"] and e["n"]["st"] == 1 and sw[0] <= sw[1] + 1,
                  (e["kids"], e["st"], e["cam"], e["run"], sw))
            check("%s: the Status heading is readable on its card (not the card's own colour)" % th,
                  e["ink"] and e["ink"] != e["bg"] and e["head"].startswith("Status: Idle") and e["help"],
                  (e["ink"], e["bg"], e["head"]))
            seen[th] = (e["ink"], e["bg"])
        check("the themes give the Status card different colours (the theme reaches it on Experimental)",
              len(set(seen.values())) == len(THEMES), seen)
        await pg.evaluate("n => setTheme(n)", INJECTED or "instrument")
        await pg.wait_for_timeout(300)

        # remembered over a reload, on Experimental too
        await pg.click('nav button[data-tab="exp"]')
        await pg.wait_for_timeout(900)
        await pg.reload()
        await pg.wait_for_timeout(1800)
        if await pg.locator("#shDlg").is_visible():
            await pg.click("#shNo")
        await pg.click('nav button[data-tab="exp"]')
        await pg.wait_for_timeout(1500)
        s = await pg.evaluate(STATE)
        check("After a reload the card is still on, and shows on Experimental",
              (not s["hidden"]) and s["slot"] == "expTop" and s["src"], s)
        r = await pg.evaluate(ROW)
        check("After a reload the Status card shows on Experimental",
              r["slot"] == "expTop" and r["first"] and r["head"].startswith("Status:") and r["n"]["st"] == 1, r["head"])

        # narrow window: one column, nothing sideways
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(500)
        ov = await pg.evaluate("[document.documentElement.scrollWidth,document.documentElement.clientWidth]")
        check("390 px wide: no sideways overflow on Experimental", ov[0] <= ov[1] + 1, ov)
        r = await pg.evaluate(ROW)
        check("390 px wide: Status, camera and the tests are stacked in that order",
              r["cam"]["t"] >= r["st"]["b"] and r["run"]["t"] >= r["cam"]["b"], (r["st"], r["cam"], r["run"]))
        await pg.screenshot(path=os.path.join(SHOTS, "narrow_exp.png"), full_page=True)

        # ---- not homed: the Home button is on the Overview, and the card on Experimental says so
        await pg.set_viewport_size({"width": 1300, "height": 1000})

        async def unhomed(rt):
            resp = await rt.fetch()
            body = await resp.json()
            (body.get("result", {}).get("status", {}).get("toolhead") or {})["homed_axes"] = ""
            await rt.fulfill(response=resp, json=body)
        await pg.route(Q, unhomed)
        await pg.wait_for_function("document.getElementById('st').textContent.includes('Not homed')", timeout=6000)
        r = await pg.evaluate(ROW)
        check("Experimental, not homed: the card names the Overview, where the Home button is",
              r["inTab"] == "t-exp" and "Not homed: press Home on the Overview first." in r["text"]
              and "run Home first" not in r["text"], r["text"])
        check("Experimental, not homed: no test tile can be started", await pg.evaluate(TILES) == [], await pg.evaluate(TILES))
        await pg.click('nav button[data-tab="overview"]')
        await pg.wait_for_timeout(1300)
        r = await pg.evaluate(ROW)
        home = await pg.evaluate("""() => {const b=document.querySelector('#acts [data-act="home"]');
            return b?{off:b.disabled,text:b.textContent.replace(/\\s+/g,' ').trim()}:null}""")
        check("Overview, not homed: its own wording is unchanged, and the Home button is there and can be pressed",
              r["inTab"] == "t-overview" and "Not homed: run Home first." in r["text"] and "on the Overview" not in r["text"]
              and home and not home["off"] and home["text"].startswith("Home"), (r["text"], home))
        await pg.unroute(Q)
        await pg.wait_for_function("document.getElementById('st').textContent.includes('Homed.')", timeout=6000)

        # ---- a printer without a webcam (the list Moonraker gives is empty)
        NOCAM = "No webcam is set up. Add one in Mainsail's or Fluidd's webcam settings."
        pn = await b.new_page(viewport={"width": 1300, "height": 1000})      # its own storage: nothing remembered
        nerrs = []
        pn.on("pageerror", lambda e: nerrs.append(str(e)))
        pn.on("console", lambda m: nerrs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)      # the service is not part of this mock
        await pn.route("**/server/webcams/list*", lambda rt: rt.fulfill(
            status=200, content_type="application/json", body='{"result":{"webcams":[]}}'))
        await pn.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pn.wait_for_timeout(1800)
        if await pn.locator("#shDlg").is_visible():
            await pn.click("#shNo")
        MSG = "document.getElementById('camMsg').textContent"
        s = await pn.evaluate(STATE)
        r = await pn.evaluate(ROW)
        check("no webcam, Overview: no camera card, no picture asked for",
              await pn.evaluate("cams.length") == 0 and s["hidden"] and not s["shown"] and not s["src"], s)
        check("no webcam, Overview: the Status card takes the whole row",
              r["slot"] == "top2" and r["first"] and abs(r["st"]["w"] - r["slotBox"]["w"]) < 4
              and r["head"].startswith("Status: Idle") and r["help"], (r["st"], r["slotBox"], r["head"]))
        check("no webcam: the Camera button's tooltip says that none is set up",
              await pn.get_attribute("#camBtn", "title") == "No webcam is set up in Mainsail/Fluidd",
              await pn.get_attribute("#camBtn", "title"))
        await pn.click('nav button[data-tab="exp"]')
        await pn.wait_for_timeout(1500)
        s = await pn.evaluate(STATE)
        r = await pn.evaluate(ROW)
        check("no webcam, Experimental: no camera card; the Status card is first and takes the whole row",
              s["hidden"] and not s["shown"] and not s["src"] and r["inTab"] == "t-exp" and r["slot"] == "expTop" and r["first"]
              and abs(r["st"]["w"] - r["slotBox"]["w"]) < 4 and r["n"]["st"] == 1 and r["n"]["cam"] == 1, (s, r["st"], r["slotBox"]))
        check("no webcam, Experimental: the tests are below at full width and can be started",
              r["run"] and r["run"]["t"] >= r["st"]["b"] and abs(r["run"]["w"] - r["slotBox"]["w"]) < 4
              and len(await pn.evaluate(TILES)) == len(tiles0), (r["run"], await pn.evaluate(TILES)))
        await pn.screenshot(path=os.path.join(SHOTS, "nocam_exp_%s.png" % (INJECTED or "instrument")), full_page=True)
        await pn.click("#camBtn")
        await pn.wait_for_timeout(700)
        s = await pn.evaluate(STATE)
        r = await pn.evaluate(ROW)
        msg = await pn.evaluate(MSG)
        check("no webcam, Experimental: the Camera button opens the card on this tab, with the message that none is set up",
              (not s["hidden"]) and s["tab"] == "exp" and s["slot"] == "expTop" and not s["src"] and msg == NOCAM
              and await pn.locator("#camMsg").is_visible(), (s, msg))
        check("no webcam, Experimental: that card sits to the right of Status, as a picture would",
              r["kids"] == ["st", "cam"] and r["next"] and side_by_side(r), (r["st"], r["cam"]))
        await pn.screenshot(path=os.path.join(SHOTS, "nocam_button_%s.png" % (INJECTED or "instrument")), full_page=True)
        await pn.wait_for_timeout(2300)                 # over two redraws of the Status card
        await pn.evaluate("render('exp')")
        await pn.wait_for_timeout(700)
        s = await pn.evaluate(STATE)
        check("no webcam: the message stays over redraws, and still no picture is asked for",
              await pn.evaluate(MSG) == NOCAM and not s["src"] and not s["hidden"], (s, await pn.evaluate(MSG)))
        await pn.click('nav button[data-tab="overview"]')
        await pn.wait_for_timeout(1300)
        s = await pn.evaluate(STATE)
        check("no webcam: the card with its message follows to the Overview",
              s["slot"] == "top2" and not s["hidden"] and not s["src"] and await pn.evaluate(MSG) == NOCAM, (s, await pn.evaluate(MSG)))
        await pn.click("#camClose")
        await pn.wait_for_timeout(300)
        r = await pn.evaluate(ROW)
        s = await pn.evaluate(STATE)
        check("no webcam: × hides it again and the Status card has the row back",
              s["hidden"] and r["first"] and abs(r["st"]["w"] - r["slotBox"]["w"]) < 4, (s, r["st"], r["slotBox"]))
        check("no webcam: no page error and no error in the console", not nerrs, nerrs)
        await pn.close()
        check("no page errors", not errs, errs)
        await b.close()
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
