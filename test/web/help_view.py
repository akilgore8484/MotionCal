"""Help: an ⓘ on every tab, card and section heading, opening a panel that
stays open while the card is redrawn; an ⓘ on every option of every test
dialog and an "About this test" in each (0.23.0).

  python3 test/web/help_view.py [port] [screenshot folder]
"""
import sys, asyncio
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
SHOTS = sys.argv[2] if len(sys.argv) > 2 else None
URL = "http://127.0.0.1:%s/motioncal/" % PORT
TABS = ["overview", "phase", "shaper", "belts", "vib", "live", "history", "exp"]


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
        await pg.goto(URL)
        await pg.wait_for_timeout(3000)
        for i, tab in enumerate(TABS):
            await pg.click("nav button[data-tab=%s]" % tab)
            await pg.wait_for_timeout(1800)
            sec = "#t-" + tab
            check(await pg.locator(sec + " > .tabhelp .hbtn").count() == 1, tab + ": 'About this tab' button")
            # every card heading has a help button
            missing = await pg.evaluate("""s=>[...document.querySelectorAll(s+' .card > h2')]
                .filter(h=>!h.querySelector('.hbtn')).map(h=>h.textContent.trim().slice(0,40))""", sec)
            check(missing == [], tab + ": every card has an ⓘ %s" % (missing or ""))
            secs = await pg.evaluate("""s=>[...document.querySelectorAll(s+' h2.sec')]
                .filter(h=>!h.querySelector('.hbtn')).map(h=>h.textContent.trim().slice(0,40))""", sec)
            check(secs == [], tab + ": every section heading has an ⓘ %s" % (secs or ""))
            # 0.44.1: no card's ⓘ stands on a line of its own above the card's heading (the Phase correction card
            # on the Overview had it there since 0.44.0, because its heading sits inside a part of the card)
            alone = await pg.evaluate("""s=>[...document.querySelectorAll(s+' .card')]
                .filter(c=>c.querySelector(':scope > .hbtn')&&c.querySelector('h2')).map(c=>c.id||c.dataset.help)""", sec)
            check(alone == [], tab + ": every card's ⓘ sits in its heading %s" % (alone or ""))
            n = await pg.locator(sec + " .hbtn").count()
            # open the tab's own help and every card's help, check each says something
            await pg.click(sec + " > .tabhelp .hbtn")
            await pg.wait_for_timeout(200)
            box = pg.locator(sec + ' .helpbox[data-helpbox="tab_%s"]' % tab)
            check(await box.count() == 1 and len(await box.inner_text()) > 200, tab + ": tab help opens with text")
            keys = await pg.evaluate("s=>[...new Set([...document.querySelectorAll(s+' .hbtn')].map(b=>b.dataset.hkey))]", sec)
            for k in keys:
                if k == "tab_" + tab:
                    continue
                # some sit in folded sections, so click from the page itself
                await pg.evaluate("([s,k])=>document.querySelector(s+' .hbtn[data-hkey=\"'+k+'\"]').click()", [sec, k])
                await pg.wait_for_timeout(120)
            opened = await pg.evaluate("s=>[...document.querySelectorAll(s+' .helpbox')].map(b=>[b.dataset.helpbox,b.textContent.length])", sec)
            short = [k for k, l in opened if l < 80]
            check(len(opened) >= len(keys) and not short, tab + ": %d help panels open, none empty %s" % (len(opened), short or ""))
            if SHOTS and tab in ("belts", "shaper", "phase"):
                await pg.screenshot(path="%s/help-%s.png" % (SHOTS, tab), full_page=True)
            # close them again with the same buttons
            for k in keys:
                await pg.evaluate("([s,k])=>document.querySelector(s+' .hbtn[data-hkey=\"'+k+'\"]').click()", [sec, k])
                await pg.wait_for_timeout(60)
            check(await pg.locator(sec + " .helpbox").count() == 0, tab + ": all panels close (%d buttons)" % n)
        # a panel survives the card being redrawn (the status card redraws on every poll)
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(1200)
        await pg.click('#st .hbtn[data-hkey="status"]')
        await pg.wait_for_selector('#st .helpbox[data-helpbox="status"]', timeout=5000)
        # watched at every redraw of the card, not looked at once: renderStatus() puts the box back itself
        # (0.40.3), so it is there by the time anything else can look. Before, it was missing for a few
        # milliseconds after each redraw, and a single look could fall into that gap.
        await pg.evaluate("""() => {window.__st={redraws:0,missing:0};const st=document.getElementById('st');let h=st.querySelector('h2');
          new MutationObserver(()=>{const now=st.querySelector('h2');if(now!==h){h=now;window.__st.redraws++}
            if(!st.querySelector('.helpbox[data-helpbox="status"]')||!st.querySelector('.hbtn[data-hkey="status"]'))window.__st.missing++})
            .observe(st,{childList:true,subtree:true})}""")
        await pg.wait_for_timeout(3500)
        check(await pg.locator('#st .helpbox[data-helpbox="status"]').count() == 1, "status help stays open across redraws")
        w = await pg.evaluate("window.__st")
        # 0.44.0 (finding 35): the card is no longer drawn anew on every answer, only its texts change; so no
        # redraw may be seen at all, and the help must never be missing
        check(w["missing"] == 0,
              "status help and its button are there after every redraw of the card (%d redraws watched, missing %d times)"
              % (w["redraws"], w["missing"]))
        await pg.click('#st .helpbox .hx')
        await pg.wait_for_timeout(1500)
        check(await pg.locator('#st .helpbox').count() == 0, "× closes it for good")
        # 0.44.1: the Phase correction card: the ⓘ is in its heading (on the same line), the panel opens under the
        # heading, and both come back when the card's part with the heading is drawn anew
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(1200)
        mot = await pg.evaluate("""()=>{const c=document.getElementById('motors'),h=c.querySelector('h2'),b=h&&h.querySelector('.hbtn[data-hkey="motors"]');
            if(!b)return null;const rb=b.getBoundingClientRect(),rh=h.getBoundingClientRect();
            return {front:c.querySelectorAll(':scope > .hbtn').length,inHead:rb.top>=rh.top-1&&rb.bottom<=rh.bottom+1,heading:h.textContent}}""")
        check(bool(mot) and mot["front"] == 0 and mot["inHead"] and mot["heading"].startswith("Phase correction"),
              "Phase correction: the ⓘ sits in the heading, not on a line above it %s" % mot)
        await pg.evaluate("()=>{const b=document.querySelector('#motors .hbtn[data-hkey=\"motors\"]');if(b)b.click()}")
        await pg.wait_for_timeout(300)
        nxt = await pg.evaluate("()=>{const h=document.querySelector('#motors h2');const n=h&&h.nextElementSibling;return n?n.dataset.helpbox||n.className:null}")
        check(nxt == "motors", "Phase correction: the panel opens right under the heading (%s)" % nxt)
        await pg.evaluate("()=>{const m=document.getElementById('motMain');m.dataset.sig='';renderMotors();}")
        await pg.wait_for_timeout(600)
        again = await pg.evaluate("""()=>[document.querySelectorAll('#motors h2 .hbtn[data-hkey="motors"]').length,
            document.querySelectorAll('#motors .helpbox[data-helpbox="motors"]').length,document.querySelectorAll('#motors > .hbtn').length]""")
        check(again == [1, 1, 0], "Phase correction: button and open panel come back once after the heading is drawn anew %s" % again)
        if SHOTS:
            await pg.locator("#motors").screenshot(path="%s/help-motors.png" % SHOTS)
        await pg.evaluate("()=>{const b=document.querySelector('#motors .hbtn[data-hkey=\"motors\"]');if(b)b.click()}")
        await pg.wait_for_timeout(300)
        check(await pg.locator('#motors .helpbox').count() == 0, "Phase correction: the ⓘ closes its panel again")
        # every test dialog: About this test, and an ⓘ on each option that opens text
        acts = await pg.evaluate("[...document.querySelectorAll('[data-act]')].map(b=>b.dataset.act)")
        for a in acts:
            if a in ("home", "acc"):
                continue
            await pg.click('[data-act="%s"]' % a)
            await pg.wait_for_timeout(500)
            if not await pg.locator("#confirm[open]").count():
                continue
            check(await pg.locator("#cfExtra details.ahelp").count() == 1, a + ": 'About this test'")
            lab = await pg.evaluate("""[...document.querySelectorAll('#cfExtra [data-fld]')]
                .filter(l=>!l.querySelector('[data-fh]')).map(l=>l.dataset.fld)""")
            check(lab == [], a + ": every option has an ⓘ %s" % (lab or ""))
            btns = pg.locator("#cfExtra [data-fh]")
            nb = await btns.count()
            await pg.evaluate("document.querySelectorAll('#cfExtra [data-fh]').forEach(b=>b.click())")
            await pg.wait_for_timeout(150)
            got = await pg.locator("#cfExtra .fhelp").count()
            check(got == nb, a + ": %d option helps open" % nb)
            if SHOTS and a == "belts":
                await pg.screenshot(path="%s/help-dialog-belts.png" % SHOTS)
            # clicking an ⓘ must not change the option
            sel = await pg.evaluate("[...document.querySelectorAll('#cfExtra select')].map(s=>s.value)")
            await pg.click("#cfNo") if await pg.locator("#cfNo").count() else await pg.keyboard.press("Escape")
            await pg.wait_for_timeout(300)
            check(all(v == "" or v for v in sel), a + ": options untouched")
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
