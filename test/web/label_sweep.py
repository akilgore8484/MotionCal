"""0.40.3: the note "not run on a real printer yet" is gone from the page.

Usage: label_sweep.py PORT

Up to 0.40.2 the parts of MotionCal that had not been run on a printer said so
(pills, dialog sentences, help texts). The owner ran them and asked for the note to
go everywhere. This looks for the words "real printer", in any case:

* in the page's source, outside the sensorless homing blocks (those have a
  test of their own, homing_view.py): the lines found are listed;
* in every help text the page holds (card and heading help, "About this test",
  field help);
* in what every tab shows with the mock printer's data, every experimental
  report opened in turn, and the start dialogs of the experimental tests.

It also checks that taking the note out left no empty pill behind.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import re
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
URL = "http://127.0.0.1:%d/motioncal/" % PORT
WORDS = re.compile(r"real\s+printer", re.I)
HOMING = re.compile(r"^(hom|ex_homing|tab_homing)", re.I)      # help keys of the homing part
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:700]))
    if not ok:
        FAILS.append(name)


def cut(src, start, end):
    """src without what stands between the two marker lines (the homing block)."""
    a, b = src.find(start), src.find(end)
    if a < 0 or b < 0 or b < a:
        return src, False
    return src[:a + len(start)] + "\n" * src[a + len(start):b].count("\n") + src[b:], True


async def main():
    src = urllib.request.urlopen(URL, timeout=10).read().decode("utf-8")
    rest, ok1 = cut(src, "/* [css:stealth] */", "/* [css:homing] */")
    rest, ok2 = cut(rest, "/* [js:stealth] */", "/* [js:homing] */")
    check("the page has the marker lines around the homing blocks", ok1 and ok2, (ok1, ok2))
    found = ["line %d: %s" % (n + 1, ln.strip()[:150]) for n, ln in enumerate(rest.split("\n")) if WORDS.search(ln)]
    check("source: 'real printer' appears nowhere outside the homing blocks (text, constants, comments)",
          not found, found[:8])
    check("source: the constants that held the note are gone",
          not re.search(r"\b(STH_LABEL|EXT_LABEL|EXT_NOTYET)\b", rest), re.findall(r"\b(STH_LABEL|EXT_LABEL|EXT_NOTYET)\b", rest)[:4])

    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL)
        await pg.wait_for_timeout(1800)
        if await pg.locator("#shDlg").is_visible():
            await pg.click("#shNo")

        # ---- every help text the page holds
        texts = await pg.evaluate("""() => {const out=[];
            for(const [k,v] of Object.entries(HELP))out.push(['HELP.'+k,k,String(v.t)+' '+String(v.h)]);
            for(const k of Object.keys(AH))out.push(['AH.'+k,k,String(AH[k])]);
            for(const k of Object.keys(FH))out.push(['FH.'+k,k,String(FH[k])]);
            for(const a of ACTIONS.concat(EXP_ACTIONS))out.push(['tile '+a.k,a.k,String(a.t)+' '+String(a.d)]);
            for(const s of EXP_SLOTS)out.push(['report tile '+s[0],s[0],s.join(' ')]);
            return out}""")
        mine = [(n, t) for n, k, t in texts if not HOMING.search(k)]
        hits = [n for n, t in mine if WORDS.search(t)]
        check("help texts, 'About this test' texts, field help and tile lines (%d of them): none says 'real printer'"
              % len(mine), len(mine) > 150 and not hits, hits)
        theirs = [n for n, k, t in texts if HOMING.search(k) and WORDS.search(t)]
        if theirs:
            print("NOTE the homing part still says it in: %s (checked by homing_view.py, not here)" % ", ".join(theirs))

        # ---- what every tab shows
        tabs = await pg.evaluate("[...document.querySelectorAll('nav button[data-tab]')].map(b => b.dataset.tab)")
        bad, empty = [], []
        for tab in tabs:
            if tab == "homing":
                continue
            await pg.click('nav button[data-tab="%s"]' % tab)
            await pg.wait_for_timeout(1500 if tab in ("exp", "drivers", "live") else 900)
            text = await pg.inner_text("#t-" + tab)
            if WORDS.search(text):
                bad.append("%s: …%s…" % (tab, text[max(0, WORDS.search(text).start() - 60):WORDS.search(text).end() + 30]))
            empty += ["%s: %s" % (tab, h) for h in await pg.evaluate(
                """t => [...document.querySelectorAll('#t-'+t+' .pill, #t-'+t+' .ext-tag')].filter(e => !e.textContent.trim() && e.getBoundingClientRect().width > 0)
                       .map(e => e.outerHTML.slice(0, 80))""", tab)]
        check("no tab shows 'real printer' (%d tabs looked at)" % len([t for t in tabs if t != "homing"]),
              len(tabs) >= 9 and not bad, bad)
        check("no empty pill or tag is left where the note stood", not empty, empty)

        # ---- every experimental report, opened in turn
        await pg.click('nav button[data-tab="exp"]')
        await pg.wait_for_selector("#expReports button", timeout=15000)
        await pg.wait_for_timeout(1500)
        keys = await pg.evaluate("[...document.querySelectorAll('#expReports button:not([disabled])')].map(b => b.dataset.rep)")
        bad = []
        for k in keys:
            await pg.click('#expReports button[data-rep="%s"]' % k)
            await pg.wait_for_selector("#expBack", timeout=10000)
            await pg.wait_for_timeout(250)
            text = await pg.inner_text("#expDetail")
            if WORDS.search(text):
                bad.append(k)
            await pg.click("#expBack")
            await pg.wait_for_selector("#expReports button", timeout=10000)
        check("the experimental reports of this mock (%s): none shows 'real printer'" % ", ".join(keys),
              len(keys) >= 4 and not bad, bad)

        # ---- the start dialogs of the experimental tests
        acts = await pg.evaluate("[...document.querySelectorAll('#expActs button:not([disabled])')].map(b => b.dataset.exp)")
        bad, seen = [], []
        for k in acts:
            await pg.click('#expActs button[data-exp="%s"]' % k)
            try:
                await pg.wait_for_selector("#confirm[open]", timeout=8000)
            except Exception:
                bad.append(k + ": no dialog")
                continue
            await pg.wait_for_timeout(200)
            text = await pg.inner_text("#confirm")
            seen.append(k)
            if WORDS.search(text):
                bad.append(k)
            await pg.click("#confirm button[value=no]")
            await pg.wait_for_timeout(300)
        check("the start dialogs of the experimental tests (%s): none says 'real printer'" % ", ".join(seen),
              len(seen) >= 6 and not bad, bad)
        applied = urllib.request.urlopen("http://127.0.0.1:%d/mock/applied" % PORT, timeout=10).read().decode()
        check("looking at the dialogs started nothing", "MOTIONCAL_T" not in applied, applied[:300])
        check("no page errors", not errs, errs)
        await b.close()
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
