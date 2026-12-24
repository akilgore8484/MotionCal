"""0.42.1: a Pulse run whose Y axis barely moved carries no recommendation for
Y ("untrusted", motioncal/tips.py mark_untrusted). The page says why on every Y
card, in the dialog and on the Overview, and still recommends for X. Also the
words about Sweep and Pulse: the test dialog's Mode field and both help texts.

The figures are a real run's, cut down (fixtures/shaper_0421_pulse_sticks.json).
Writes one run (20270110-100000) into its own copy of the mock printer's data.

  python3 test/web/untrusted_view.py PORT DATA_DIR      (screenshots: MC_SHOTS)"""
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
HERE = os.path.dirname(os.path.abspath(__file__))
FIX = json.load(open(os.path.join(HERE, "fixtures", "shaper_0421_pulse_sticks.json"), encoding="utf-8"))
WHY = FIX["shaper"]["both"]["y"]["untrusted"]
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:600]))
    if not ok:
        FAILS.append(name)


def store():
    d = os.path.join(DATA, "runs", RID)
    os.makedirs(d, exist_ok=True)
    done = ["shaper_x", "shaper_y"]
    with open(os.path.join(d, "meta.json"), "w") as f:
        json.dump({"run_id": RID, "tests": done, "done": done, "errors": [], "printer": {}, "version": "0.42.1"}, f)
    with open(os.path.join(d, "results.json"), "w") as f:
        json.dump({"run_id": RID, "analyzed": 0, "analysis_version": "0.42.1", "errors": [],
                   "shaper": FIX["shaper"], "tips": FIX["tips"]}, f)


CARDS = """() => [...document.querySelectorAll('#t-shaper .card[data-shaxis], #t-shaper .card[data-shboth]')].map(c => ({
  axis: c.dataset.shaxis || c.dataset.shboth, both: !!c.dataset.shboth,
  title: c.querySelector('h2').innerText.replace(/\\s*ⓘ\\s*/g, '').trim(),
  why: [...c.querySelectorAll('[data-shuntrusted]')].map(n => n.innerText.trim()),
  rows: [...c.querySelectorAll('tr[data-o]')].map(tr => ({sel: tr.children[0].innerText.trim() === '●',
      name: tr.children[1].innerText.trim().split('\\n')[0], text: tr.children[1].innerText})),
  heads: [...c.querySelectorAll('table')][0].innerText, text: c.innerText}))"""
WIDE = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"


def flat(t):
    return " ".join(t.split())


async def main():
    store()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

        async def shot(name, sel=None, full=False):
            if SHOTS:
                path = os.path.join(SHOTS, "untrusted_%s.png" % name)
                await (pg.locator(sel).first.screenshot(path=path) if sel else pg.screenshot(path=path, full_page=full))

        await pg.goto("http://127.0.0.1:%s/motioncal/" % PORT)
        await pg.wait_for_function("document.querySelectorAll('#latest .card').length >= 3", timeout=15000)
        await pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        # ---- the Overview: X has its answer, Y asks for a Sweep run
        c = pg.locator("#latest .card").filter(has=pg.locator("h2", has_text="Input shaper"))
        t = flat(await c.inner_text())
        no = await c.locator("[data-ovnotrust]").all_inner_texts()
        check("Overview: Y says there is no recommendation, once per sensor",
              no == ["no recommendation: run the test again with Sweep"] * 2, no)
        check("Overview: X still has the answer from both sensors",
              "MZV 66.4 Hz" in await c.locator("[data-shboth]").inner_text()
              and "Y" not in (await c.locator("[data-shboth]").inner_text()), t)
        check("Overview: X's sensors keep theirs, no Y fit is named",
              "X · adxl345 MZV 66.4 Hz" in t and "X · beacon MZV 66.0 Hz" in t and "3HUMP_EI" not in t, t)
        await c.scroll_into_view_if_needed()
        await shot("overview", "#latest .card:has([data-ovnotrust])")
        await shot("overview_page")

        # ---- the cards
        await pg.click("nav button[data-tab=shaper]")
        await pg.wait_for_selector("[data-shboth=y] tr[data-o]")
        await pg.wait_for_timeout(300)
        cards = await pg.evaluate(CARDS)
        check("six cards", len(cards) == 6, [x["title"] for x in cards])
        for x in cards:
            n = x["title"]
            names = [r["name"] for r in x["rows"]]
            if x["axis"] == "y":
                check(n + ": the sentence is on the card, once", x["why"] == [WHY], x["why"])
                check(n + ": the best fit, selected, is not called Recommended",
                      names == ["Best fit of this recording"] and x["rows"][0]["sel"]
                      and "Not recommended: this Pulse recording cannot be trusted." in x["rows"][0]["text"], x["rows"])
                check(n + ": no heading of the full list in the short one", "Your choice from the full list" not in x["heads"], x["heads"])
                check(n + ": it does not speak of a recommendation being made", "The recommendation is made" not in x["text"])
            else:
                check(n + ": Recommended as ever, no warning", names[0] == "Recommended" and x["rows"][0]["sel"] and not x["why"], x)
            check(n + ": nothing empty or broken", not any(q in x["text"] for q in ("undefined", "NaN", "null", "[object")))
        check("the page is not wider than the window", await pg.evaluate(WIDE) <= 0)
        await shot("cards", full=True)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(500)
        y = [x for x in await pg.evaluate(CARDS) if x["axis"] == "y"]
        check("Show all shapers: Y's rows under “Not a recommendation”, none named Recommended or More robust",
              all("Not a recommendation" in x["heads"] and "MotionCal's recommendation" not in x["heads"] and len(x["rows"]) > 3
                  and not any(r["name"] in ("Recommended", "More robust") for r in x["rows"]) for x in y), [x["heads"] for x in y])
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(500)

        # ---- the tab's help
        await pg.click("#t-shaper [data-hkey=tab_shaper]")
        t = flat(await pg.locator("[data-helpbox=tab_shaper]").inner_text())
        for want in ("Sweep (recommended) glides the toolhead slowly while it shakes.", "Use it to choose a shaper and for regular calibration.",
                     "Pulse shakes the toolhead in one spot. It is handy for troubleshooting:", "Loose screws and parts:",
                     "Drag: run Pulse and Sweep at the same spot and compare.", "Don't choose a shaper from Pulse alone.",
                     "No recommendation."):
            check("About this tab: “%s”" % want, want in t, t)
        await shot("tab_help", "[data-helpbox=tab_shaper]")
        await pg.click("#t-shaper [data-hkey=tab_shaper]")

        # ---- the dialog
        await pg.click("text=Change the input shaper…")
        await pg.wait_for_selector("#shDlg[open]")
        await pg.wait_for_timeout(400)
        will = pg.locator("#shWill")
        check("dialog: X ticked, Y not", await pg.is_checked("[data-shuse=X]") and not await pg.is_checked("[data-shuse=Y]"))
        why = await pg.locator("#shDlg [data-shuntrusted]").all_inner_texts()
        check("dialog: the sentence is there, for Y only", why == [WHY], why)
        t = flat(await will.inner_text())
        check("dialog: only X would be sent", "X: MZV 66.4 Hz" in t and "Y:" not in t and "Y stays" in t, t)
        t = await pg.locator("[data-shsec=Y]").inner_text()
        check("dialog: Y's row is the best fit of the recording, not recommended",
              "Best fit of this recording" in t and "Recommended" not in t, t)
        await shot("dialog")
        await pg.check("[data-shuse=Y]")
        t = flat(await will.inner_text())
        check("dialog: ticking Y sends Y's row too", "X: MZV 66.4 Hz" in t and "Y: 3HUMP_EI 129.0 Hz" in t, t)
        check("dialog: the sentence stays", await pg.locator("#shDlg [data-shuntrusted]").count() == 1)
        check("dialog: it can be sent", await pg.is_enabled("#shApply"))
        await shot("dialog_y")
        await pg.click("#shNo")
        await pg.click("#t-shaper [data-shbothuse=y]")
        await pg.wait_for_selector("#shDlg[open]")
        await pg.wait_for_timeout(300)
        check("“Use…” on Y's card opens the same dialog, Y still not ticked", not await pg.is_checked("[data-shuse=Y]")
              and await pg.locator("#shDlg [data-shuntrusted]").count() == 1)
        await pg.click("#shNo")

        # ---- the test's start dialog: the Mode field and its help
        await pg.click("nav button[data-tab=overview]")
        await pg.click("[data-act=sh]")
        await pg.wait_for_selector('#cfExtra [data-opt="mode"]', state="attached")
        await pg.wait_for_timeout(300)
        await pg.evaluate("document.querySelectorAll('#cfExtra details').forEach(d => { d.open = true })")
        mode = pg.locator('#cfExtra [data-opt="mode"]')
        got = await mode.locator("option").all_text_contents()
        check("Mode offers the default, Sweep and Pulse, each with what it is for",
              got == ["default (Sweep)", "Sweep · recommended", "Pulse · for troubleshooting"], got)
        await pg.click('#cfExtra [data-fh="mode"]')
        t = flat(await pg.locator('.fhelp[data-fhelp="mode"]').inner_text())
        for want in ("Sweep (recommended) glides the toolhead slowly", "Pulse shakes the toolhead in one spot. It is handy for troubleshooting",
                     "Don't choose a shaper from Pulse alone.", "Klipper now uses Sweep by default."):
            check("Mode help: “%s”" % want, want in t, t)
        await pg.locator('.fhelp[data-fhelp="mode"]').scroll_into_view_if_needed()
        await shot("mode_help")
        check("no page errors", not errs, errs)
        await b.close()
    shutil.rmtree(os.path.join(DATA, "runs", RID), ignore_errors=True)
    print("FAILED: %s" % FAILS if FAILS else "ALL PASS")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
