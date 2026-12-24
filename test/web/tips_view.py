"""0.42.0: the Tips card on the Input shaper and Belts tabs, "Copy for AI" and
the copy buttons on a plain http page, and the "not recommended" note on rows
that leave a lot.

  python3 test/web/tips_view.py PORT DATA_DIR

Writes one run (20270110-100000) into its own copy of the mock printer's data."""
import asyncio
import json
import os
import shutil
import sys

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = os.environ.get("MC_SHOTS", "")
RID = "20270110-100000"
FAILS = []
TEXT = "I ran motion calibration tests.\n\nPrinter: corexy \u00b7 5000 mm/s\u00b2 <b>"


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:500]))
    if not ok:
        FAILS.append(name)


def store(tips, text):
    f = [5. + 1.5 * i for i in range(90)]
    psd = [1. / (1. + ((x - 66.) / 5.) ** 2) for x in f]
    row = lambda i, sh, hz, v, **kw: dict({"id": "o%d" % i, "shaper": sh, "freq": hz, "vibrations_pct": v, "smoothing": 0.05,
                                           "max_accel": 12000, "at_peak_pct": 1., "also": [], "label": sh, "group": "type", "tier": "all",
                                           "role": None, "why": None, "caution": None, "meets": True, "target": None}, **kw)
    rec = row(0, "mzv", 66., 1., group="recommended", tier="main", role="recommended", why="MZV leaves 1.0 % vibration here.")
    t = {"axis": "x", "chip": "adxl345", "freqs": f, "psd": psd, "max_freq": 140., "peaks": [{"freq": 66., "psd": 1., "rel": 1., "significant": True}],
         "damping": 0.09, "design_damping": 0.09, "recommended": rec, "shapers": [rec], "fitted_by": "klipper", "figure": "share",
         "options": [rec, row(1, "ei", 120., 24., caution="Not recommended: leaves more than 10 % of the vibration.")],
         "recommend": {"id": "o0", "reaches_accel": True, "text": "", "firmware_pick": {"shaper": "mzv", "freq": 66., "who": "Klipper", "same": True}},
         "hints": ["A ragged curve with 8 separate peaks. That often comes from a fan"], "warnings": [], "excluded": [], "snippet": ""}
    d = os.path.join(DATA, "runs", RID)
    os.makedirs(d, exist_ok=True)
    json.dump({"run_id": RID, "tests": ["shaper_x"], "done": ["shaper_x"], "errors": [], "printer": {}, "version": "0.42.0"},
              open(os.path.join(d, "meta.json"), "w"))
    r = {"run_id": RID, "analyzed": 0, "analysis_version": "0.42.0", "errors": [], "shaper": {"tests": [t]}}
    if tips is not None:
        r.update(tips=tips, ai_text=text)
    json.dump(r, open(os.path.join(d, "results.json"), "w"))


async def main():
    tips = [{"kind": "together", "where": "shaper", "axis": "x", "text": "Only the X peak is wide <i>."},
            {"kind": "change", "where": "shaper", "axis": "x", "text": "X: the main peak is at 60.0 Hz."},
            {"kind": "together", "where": "belts", "axis": "x", "text": "For the belts tab."}]
    store(tips, TEXT)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs, asked = [], []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

        async def dialog(d):
            asked.append(d.default_value)
            await d.dismiss()
        pg.on("dialog", lambda d: asyncio.ensure_future(dialog(d)))
        # as on a printer's page: plain http has no navigator.clipboard
        await pg.add_init_script("Object.defineProperty(navigator, 'clipboard', {value: undefined}); window.__copied = [];"
                                 "document.addEventListener('copy', () => { const a = document.activeElement; window.__copied.push(a.value ? a.value.slice(a.selectionStart, a.selectionEnd) : String(getSelection())); });")

        async def load():
            await pg.goto("http://127.0.0.1:%s/motioncal/" % PORT)
            await pg.wait_for_function("document.querySelectorAll('#latest .card').length >= 3", timeout=15000)
            await pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")
            await pg.click("nav button[data-tab=shaper]")
            await pg.wait_for_selector("[data-shaxis]")
        await load()
        c = pg.locator("#t-shaper [data-tipscard=shaper]")
        check("one Tips card on the tab", await c.count() == 1)
        t = " ".join((await c.inner_text()).split())
        check("both kinds are headed", "From the tests together Only the X peak is wide <i>." in t and "Changed since the last test X: the main peak" in t, t)
        check("a tip for the other tab is not here", "belts tab" not in t, t)
        check("it says that nothing is sent", "MotionCal itself sends nothing" in t, t)
        await c.locator("[data-aicopy]").click()
        got = await pg.evaluate("window.__copied")
        check("Copy for AI copies the whole text on a plain http page", got == [TEXT], got)
        check("no box asked to copy by hand", not asked, asked)
        await pg.get_by_role("button", name="Copy for printer.cfg").first.click()
        got = await pg.evaluate("window.__copied")
        check("Copy for printer.cfg works there too", len(got) == 2 and "shaper_type_x" in got[1], got)
        await pg.evaluate("document.execCommand = () => false")
        await c.locator("[data-aicopy]").click()
        await pg.wait_for_timeout(300)
        check("when copying is refused the text is shown", len(asked) == 1 and asked[0].startswith("I ran motion"), asked)
        if SHOTS:
            await c.scroll_into_view_if_needed()
            await pg.screenshot(path=os.path.join(SHOTS, "tips.png"))
        if await pg.locator("#shAllTab").inner_text() == "Show all shapers":
            await pg.click("#shAllTab")
        t = " ".join((await pg.locator("[data-shaxis=x]").first.inner_text()).split())
        check("a row that leaves a lot is labelled in the full list", "Not recommended: leaves more than 10 % of the vibration." in t, t)

        store([], TEXT)
        await load()
        t = " ".join((await c.inner_text()).split())
        check("no tips: said so, and the button stays", "From the tests" not in t and t.startswith("Copy for AI") and await c.locator("[data-aicopy]").count() == 1, t)
        store(None, None)
        await load()
        check("a run of an earlier version has no Tips card", await c.count() == 0)
        check("no page errors", not errs, errs)
        await b.close()
    shutil.rmtree(os.path.join(DATA, "runs", RID), ignore_errors=True)
    print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
