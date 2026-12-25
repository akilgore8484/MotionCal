"""The report of a finished belt test opens by itself (0.43.0).

Usage: belt_report_open.py PORT [all]

The mock printer is started with MOCK_NEW_RUN: a belt test "run" there ends
with a new run copied from that one, as a real test ends with a new run.

Normal (the new run is a belt test alone):
  the report opens in a box over the page when the test is over, on a tab
  other than Belts; it names the run, shows the report, has Close (in focus)
  and "Open in a new tab"; Escape closes it; it does not come again, also not
  after a reload; it waits while another dialog is open and while somebody
  types in a field, and opens when that is over; Close closes it; a test
  without a belt test opens nothing; a belt test that ends while the
  Mechanics tab is open (0.43.1: it has the Status card too) opens it there.
"all" (the new run holds the input shaper tests too, as "Everything" does):
  the offer to save the input shaper comes first, the report after it is
  closed.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
ALL = len(sys.argv) > 2 and sys.argv[2] == "all"
URL = "http://127.0.0.1:%d/motioncal/" % PORT
SHOTS = os.environ.get("MC_SHOTS")
FAILS = []
OPEN = "#repDlg[open]"


def check(ok, what):
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        FAILS.append(what)


async def start(pg, act="belts"):
    await pg.click("nav button[data-tab=overview]")
    await pg.wait_for_timeout(600)
    await pg.click("[data-act=%s]" % act)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(800)


async def finished(pg, seconds=30):
    """Wait until the test the mock printer is running is over and the page has seen it."""
    was = await pg.evaluate("lastFinished")
    for _ in range(seconds * 4):
        await pg.wait_for_timeout(250)
        if await pg.evaluate("lastFinished") != was:
            break
    await pg.wait_for_timeout(1500)


async def is_open(pg):
    return await pg.locator(OPEN).count() == 1


async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)
        check(not await is_open(pg), "nothing opens when the page is loaded")

        if ALL:
            await start(pg)
            await pg.click("nav button[data-tab=vib]")
            await finished(pg)
            check(await pg.locator("#shDlg").is_visible() and not await is_open(pg),
                  "after a run with shaper tests the offer to save the shaper comes first")
            await pg.wait_for_timeout(2500)
            check(not await is_open(pg), "the report does not open over that dialog")
            await pg.click("#shNo")
            try:
                await pg.wait_for_selector(OPEN, timeout=4000)
            except Exception:
                pass
            check(await is_open(pg), "the report opens when the dialog is closed")
            title = await pg.inner_text("#repDlgTitle") if await is_open(pg) else ""
            check("Tests finished, with the belt test" in title and "20270101-" in title, "its title: %s" % title)
            await pg.keyboard.press("Escape")
            await pg.wait_for_timeout(400)
            check(not await is_open(pg), "Escape closes it")
            check(errs == [], "no page errors %s" % (errs or ""))
            await b.close()
            print("bad:", FAILS or "none", "errors:", errs or "none")
            sys.exit(1 if FAILS else 0)

        # ---- a belt test ends while another tab is open
        await start(pg)
        await pg.click("nav button[data-tab=history]")
        await finished(pg)
        check(await is_open(pg), "the report opens by itself when the belt test is over")
        check(await pg.evaluate("tab") == "history", "the tab that was open stays open")
        title = await pg.inner_text("#repDlgTitle")
        check("Belt test finished" in title and "report of run 20270101-" in title, "it names the run: %s" % title)
        await pg.wait_for_selector("#repDlgBody iframe", timeout=8000)
        doc = await pg.evaluate("document.querySelector('#repDlgBody iframe').srcdoc")
        check(len(doc) > 2000 and "<base href=" in doc and "elt" in doc, "the report itself is shown (%d characters)" % len(doc))
        box = await pg.evaluate("(()=>{const r=document.querySelector('#repDlgBody iframe').getBoundingClientRect();return [r.width,r.height]})()")
        check(box[0] > 700 and box[1] > 500, "at a size one can read (%d x %d)" % tuple(box))
        check(await pg.evaluate("document.activeElement&&document.activeElement.id") == "repDlgClose", "Close is in focus")
        href = await pg.get_attribute("#repDlgOpen", "href")
        check(bool(href) and href.endswith(".html"), "'Open in a new tab' points at the report")
        first = title.split()[-1]
        if SHOTS:
            await pg.screenshot(path=os.path.join(SHOTS, "belt-report-open.png"))
        await pg.keyboard.press("Escape")
        await pg.wait_for_timeout(400)
        check(not await is_open(pg), "Escape closes it")
        await pg.wait_for_timeout(2500)
        check(not await is_open(pg), "it does not open again by itself")
        await pg.reload()
        await pg.wait_for_timeout(4000)
        check(not await is_open(pg), "and not after a reload")
        check(await pg.evaluate("id=>localStorage.getItem('motioncal.beltReportShown.'+id)", first) == "1",
              "the browser remembers the run it was shown for")

        # ---- 0.43.1: the Mechanics tab has the Status card too; a belt test that ends there opens its report
        # over that tab, and the tab stays as it was
        await start(pg)
        await pg.click("nav button[data-tab=mech]")
        await pg.wait_for_selector("#mechActs button")
        await finished(pg)
        try:
            await pg.wait_for_selector(OPEN, timeout=4000)
        except Exception:
            pass
        check(await is_open(pg) and await pg.evaluate("tab") == "mech",
              "it opens over the Mechanics tab as over any other")
        check(await pg.locator("#mechTop .card").count() >= 1 and await pg.locator("#mechActs").is_visible()
              and await pg.locator("#mechDetail .card").count() == 0,
              "the Mechanics tab under it keeps its Status card and buttons; no mechanics report is opened")
        await pg.click("#repDlgClose")
        await pg.wait_for_timeout(400)
        check(not await is_open(pg), "and Close closes it there")
        first = (await pg.inner_text("#repDlgTitle")).split()[-1]

        # ---- it waits for an open dialog
        await start(pg)
        await pg.evaluate("showAbout()")
        await pg.wait_for_selector("#about[open]")
        await finished(pg)
        await pg.wait_for_timeout(1500)
        check(not await is_open(pg) and await pg.locator("#about[open]").count() == 1,
              "it does not open over another dialog")
        await pg.evaluate("document.getElementById('about').close()")
        try:
            await pg.wait_for_selector(OPEN, timeout=4000)
        except Exception:
            pass
        check(await is_open(pg), "it opens when that dialog is closed")
        second = (await pg.inner_text("#repDlgTitle")).split()[-1]
        check(second != first, "for the new run (%s after %s)" % (second, first))
        await pg.click("#repDlgClose")
        await pg.wait_for_timeout(400)
        check(not await is_open(pg), "Close closes it")

        # ---- it waits while somebody types
        await start(pg)
        # (a finished run draws the open tab again, which empties that tab's own fields; the field here is one
        # outside the tabs, as the API key field is)
        await pg.evaluate("(()=>{const i=document.createElement('input');i.id='typingHere';i.type='text';"
                          "document.querySelector('header').appendChild(i);i.focus()})()")
        await finished(pg)
        check(await pg.evaluate("document.activeElement.id") == "typingHere", "(the field kept the focus)")
        await pg.wait_for_timeout(1500)
        check(not await is_open(pg), "it does not open while a field is being typed in")
        await pg.evaluate("document.activeElement.blur()")
        try:
            await pg.wait_for_selector(OPEN, timeout=4000)
        except Exception:
            pass
        check(await is_open(pg), "it opens when the field is left")
        await pg.click("#repDlgClose")
        await pg.evaluate("document.getElementById('typingHere').remove()")

        # ---- a test without a belt test
        await start(pg, "vib")
        await pg.click("nav button[data-tab=history]")
        await finished(pg)
        await pg.wait_for_timeout(1500)
        check(not await is_open(pg), "a test without a belt test opens no report")
        check(errs == [], "no page errors %s" % (errs or ""))
        await b.close()
    print("bad:", FAILS or "none", "errors:", errs or "none")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
