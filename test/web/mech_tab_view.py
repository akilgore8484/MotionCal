"""The Mechanics tab as a whole (0.43.1): laid out like the Overview and the
Experimental tab.

Usage: mech_tab_view.py PORT

The Status card and the camera card lead the tab (the same two cards as on
the Overview, and they go back there); a card of buttons that start the
checks; a card of report tiles, one per check; a tile opens one report under
"All mechanics reports", which brings the tiles back; the three help entries
of the frame; no page errors; phone width without sideways scrolling.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import sys
from playwright.async_api import async_playwright

URL = "http://127.0.0.1:%s/motioncal/" % sys.argv[1]
FAILED = []


def check(ok, what, extra=""):
    print(("ok   " if ok else "FAIL ") + what + (" " + str(extra) if extra != "" else ""))
    if not ok:
        FAILED.append(what)
    return bool(ok)


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1320, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        q = pg.evaluate
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)
        await pg.click("nav button[data-tab=mech]")
        await pg.wait_for_function("document.querySelectorAll('#mechReports button').length>=4", timeout=15000)
        top = await q("[...document.querySelectorAll('#mechTop > *')].map(e=>e.id)")
        check(top[:1] == ["st"] and "cam" in top, "the Status card leads the tab, the camera card beside it", top)
        heads = await q("[...document.querySelectorAll('#t-mech > .card > h2')].map(h=>h.firstChild.textContent.trim())")
        check(heads == ["Run a mechanics check", "Reports"], "two cards: the checks, then the reports", heads)
        acts = await q("[...document.querySelectorAll('#mechActs button')].map(b=>[b.dataset.mech,b.querySelector('.t').textContent,b.querySelector('.d').textContent])")
        names = [a[1] for a in acts]
        check(len(acts) >= 4 and all(a[1] and a[2] for a in acts), "every check has a button with a name and one line", names)
        check(all(any(a[0].startswith(k) for a in acts) for k in ("drag", "steps", "zlash", "square")),
              "drag map, lost-steps check, Z backlash and skew are all there")
        tiles = await q("[...document.querySelectorAll('#mechReports button')].map(b=>[b.dataset.mrep,b.querySelector('.t').textContent,b.querySelector('.d').textContent,b.disabled])")
        check([t[0] for t in tiles] == ["drag", "steps", "zlash", "square"] and all(t[2] for t in tiles),
              "four report tiles, each with a line", [t[:3] for t in tiles])
        check(not await q("!!document.querySelector('#mechDetail .card')"), "no report is open at first")
        opened = [t[0] for t in tiles if not t[3]]
        check(len(opened) >= 2, "the reports that are always there can be opened", opened)
        for k in opened:
            await pg.click("#mechReports button[data-mrep=%s]" % k)
            await pg.wait_for_selector("#mechBack", timeout=8000)
            await pg.wait_for_timeout(700)
            st = await q("""k=>({card:!!document.getElementById('mech_'+k),body:(document.getElementById('mechBody_'+k)||{}).innerText||'',
                hid:document.getElementById('mechActs').parentNode.classList.contains('hidden')&&document.getElementById('mechReports').parentNode.classList.contains('hidden'),
                bad:!!document.querySelector('#mechDetail .bad'),start:[...document.querySelectorAll('#mechDetail button')].filter(b=>/^(Start|Check now)/.test(b.textContent)).length})""", k)
            check(st["card"] and len(st["body"]) > 40 and st["hid"] and not st["bad"], "%s: its report opens alone, with content" % k, len(st["body"]))
            check(st["start"] == 0, "%s: no Start button on the report page" % k)
            # a redraw of the tab keeps the report open
            await q("renderMech()")
            await pg.wait_for_timeout(900)
            check(await q("k=>mechOpen===k&&!!document.getElementById('mechBody_'+k)", k), "%s: a redraw keeps it open" % k)
            await pg.click("#mechBack")
            await pg.wait_for_timeout(400)
            check(await q("document.querySelectorAll('#mechReports button').length===4&&!document.querySelector('#mechDetail .card')"),
                  "%s: back to the tiles" % k)
        # help of the frame
        for key, word in (("mech_run", "Each button starts one check"), ("mech_reports", "One tile per check")):
            await pg.click('#t-mech .card[data-help="%s"] > h2 .hbtn' % key)
            await pg.wait_for_timeout(300)
            txt = await q("k=>(document.querySelector('#t-mech .card[data-help=\"'+k+'\"]').innerText)", key)
            check(word in txt, "help of %s opens" % key)
            await pg.click('#t-mech .card[data-help="%s"] > h2 .hbtn' % key)
        await pg.click("#t-mech > .tabhelp .hbtn")
        await pg.wait_for_timeout(300)
        check("laid out like the Overview" in await pg.inner_text("#t-mech"), "About this tab explains the layout")
        await pg.click("#t-mech > .tabhelp .hbtn")
        # the two cards go back to the Overview, on to Experimental, and come again
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(1200)
        check((await q("[...document.querySelectorAll('#top2 > *')].map(e=>e.id)"))[:1] == ["st"], "the Status card is back on the Overview")
        await pg.click("nav button[data-tab=exp]")
        await pg.wait_for_timeout(1200)
        check((await q("[...document.querySelectorAll('#expTop > *')].map(e=>e.id)"))[:1] == ["st"], "and on the Experimental tab")
        await pg.click("nav button[data-tab=mech]")
        await pg.wait_for_timeout(1200)
        check((await q("[...document.querySelectorAll('#mechTop > *')].map(e=>e.id)"))[:1] == ["st"], "and on Mechanics again")
        check(await q("document.querySelectorAll('#st').length===1&&document.querySelectorAll('#cam').length===1"), "there is still one Status card and one camera card")
        # a report opened, then the tab left and entered again: the tiles, not the old report
        if opened:
            await pg.click("#mechReports button[data-mrep=%s]" % opened[0])
            await pg.wait_for_selector("#mechBack", timeout=8000)
            await pg.click("nav button[data-tab=history]")
            await pg.wait_for_timeout(600)
            await pg.click("nav button[data-tab=mech]")
            await pg.wait_for_timeout(1500)
            check(await q("mechOpen===null&&document.querySelectorAll('#mechReports button').length===4"), "entering the tab again starts at the tiles")
        await pg.set_viewport_size({"width": 390, "height": 800})
        await pg.wait_for_timeout(600)
        check(await q("document.documentElement.scrollWidth-innerWidth") <= 1, "phone width: no sideways scrolling")
        check(not errs, "no page errors", errs[:2])
        await b.close()
    print("ALL PASS" if not FAILED else "%d FAILED: %s" % (len(FAILED), FAILED))
    sys.exit(1 if FAILED else 0)


asyncio.run(main())
