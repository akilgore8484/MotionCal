"""Z backlash on the Mechanics tab (0.43.0; the tab's layout of 0.43.1).

Usage: mech_zlash_view.py PORT DATA_DIR [switch|none]

Normal (mock printer with a Beacon, test/web/mock_mech_zlash.py):
  the button "Z backlash" under "Run a mechanics check" with one line; the
  report tile greyed out with "run it" while there is no result; nothing of
  the check's own text on the tab itself; the start dialog (what it does,
  "Before you start", the probe found, "About this check" with the whole
  help, then readings, approach move, place, each with its own ⓘ; a value
  the command would refuse keeps Start greyed out with the reason; another
  place shows the toolhead fields and says where the probe measures; Cancel
  sends nothing); what is sent; the report of the run that follows opens by
  itself (pill, headline, the words, the chart with every single reading in
  two groups, the figures, the table of readings, "nothing was changed", no
  Start button), its ⓘ help (what, how, which probes, how to read, how
  sure, what next); the tile then carries the headline; a redraw of the tab
  leaves an opened list of readings open; the other outcomes (none
  measurable, a coarse run, lost motion near the approach move, more than
  the approach move, the other way round, a probe that failed, a stopped
  run); earlier results and Show / Back to the latest; a run that arrives
  while the user is on another tab does not pull him back; no page errors;
  every theme; phone width.
"switch" (MOCK_ZLASH=switch): a switching probe. The button is greyed out
with the reason in short; the report tile opens a page with the full reason
and the help; nothing can be sent.
"none" (MOCK_ZLASH=none): no probe.

The runs are written by the mock from a made-up Z axis with play, through
MotionCal's own analysis; nothing is typed in.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import re
import sys
import urllib.request

from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import mock_mech_zlash as mz                    # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
MODE = sys.argv[3] if len(sys.argv) > 3 else ""
SHOTS = os.environ.get("MC_SHOTS", "/tmp/mech_zlash_shots")
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
FAILS = []
NAV = "nav button[data-tab=mech]"
CARD = "#mech_zlash"
GO = "#mechActs [data-mech=zlash]"
TILE = "#mechReports [data-mrep=zlash]"
R_NONE, R_COARSE, R_NEAR, R_REV, R_ERR, R_STOP, R_LOST, R_MORE = (
    "20270110-100000", "20270110-100100", "20270110-100200", "20270110-100300",
    "20270110-100400", "20270110-100500", "20270110-100600", "20270110-100050")


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:600]))
    if not ok:
        FAILS.append(name)


def mock(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path),
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def sent():
    return [s for s in mock("/mock/applied")["scripts"] if s.startswith("MOTIONCAL_TEST_Z_BACKLASH")]


async def open_tab(pg, run=None):
    """Load the page and open the Mechanics tab; with `run`, open the Z
    backlash report and wait for that run in it."""
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click(NAV)
    await pg.wait_for_selector(GO, timeout=20000)
    await pg.wait_for_selector(TILE, timeout=20000)
    if run:
        await open_report(pg)
        await wait_run(pg, run)
    await pg.wait_for_timeout(300)


async def open_report(pg):
    await pg.wait_for_function("s => { const b = document.querySelector(s); return !!b && !b.disabled }", arg=TILE, timeout=20000)
    await pg.click(TILE)
    await pg.wait_for_selector(CARD, timeout=10000)


async def open_latest(pg):
    """Open the tab and the Z backlash report with whatever run is latest."""
    await open_tab(pg)
    await open_report(pg)
    await pg.wait_for_selector("#zlResult [data-zl-run]", timeout=20000)
    await pg.wait_for_timeout(300)


async def wait_run(pg, run):
    await pg.wait_for_function(
        "id => { const h = document.querySelector('#zlResult [data-zl-run]'); return !!h && h.dataset.zlRun === id }",
        arg=run, timeout=20000)


async def tile(pg, sel):
    """[name, the lines under it, greyed out] of a button or report tile."""
    return await pg.evaluate("""s => { const b = document.querySelector(s);
        return [b.querySelector('.t').textContent, [...b.querySelectorAll('.d')].map(d => d.textContent), b.disabled] }""", sel)


async def text(pg, sel=CARD):
    return await pg.inner_text(sel)


async def clean(pg, what):
    t = await text(pg)
    bad = [w for w in ("undefined", "NaN", "[object", "null") if w in t]
    check("%s: nothing half-filled on the card" % what, not bad, bad)


async def shot(pg, name, sel=CARD):
    try:
        await pg.locator(sel).first.screenshot(path=os.path.join(SHOTS, name))
    except Exception as e:                       # a picture is not a result
        print("NOTE no screenshot %s: %s" % (name, str(e)[:120]))


async def show(pg, run):
    """Show an earlier run through its Show button."""
    await pg.click('#zlEarlier [data-zl-show="%s"]' % run)
    await wait_run(pg, run)
    await pg.wait_for_timeout(200)


async def unavailable(pg):
    await open_tab(pg)
    name, lines, off = await tile(pg, GO)
    check("%s: the button is there and greyed out" % MODE, name == "Z backlash" and off, (name, off))
    if MODE == "switch":
        check("switch: the button says why, in short",
              lines == ["Needs a probe that reads a distance. The probe here ([probe]) only switches."], lines)
    else:
        check("none: the button says there is no probe",
              lines == ["This printer has no probe, and the check measures with the probe."], lines)
    await pg.evaluate("s => document.querySelector(s).click()", GO)
    await pg.wait_for_timeout(400)
    check("%s: nothing opens and nothing is sent" % MODE,
          not await pg.evaluate("() => document.querySelector('#confirm').open") and sent() == [], sent())
    name, lines, off = await tile(pg, TILE)
    check("%s: the report tile says the check cannot run here and can be opened for the reason" % MODE,
          lines == ["Cannot run on this printer. Open to see why."] and not off, (lines, off))
    await pg.click(TILE)
    await pg.wait_for_selector(CARD, timeout=10000)
    await pg.wait_for_timeout(300)
    check("%s: the page says plainly that the check cannot run here" % MODE,
          "This check cannot run on this printer." in await pg.inner_text("#zlCannot")
          and await pg.locator("#zlBefore").count() == 0 and await pg.locator("#zlAgain").count() == 0)
    why = await pg.inner_text("#zlWhy")
    if MODE == "switch":
        check("switch: the page says in full why a switching probe cannot show lost motion",
              "The probe here ([probe]) only tells the moment it switches" in why
              and "cannot show lost motion" in why
              and "Beacon, Cartographer or an eddy current probe" in why, why)
    else:
        check("none: the page says there is no probe",
              why == "This printer has no probe that Klipper knows of, and this check measures with the probe.", why)
    check("%s: no result on the page" % MODE, (await pg.inner_text("#zlResult")).strip() == "")
    await pg.click(CARD + " > h2 .hbtn")
    await pg.wait_for_timeout(200)
    h = await pg.inner_text(CARD + ' .helpbox[data-helpbox="mech_zlash"]')
    check("%s: the page's help explains which probes can do it" % MODE,
          "Which probes." in h and "A probe that switches" in h, h[:200])
    await clean(pg, MODE)
    await shot(pg, "zlash_%s.png" % MODE)
    await pg.click("#mechBack")
    await pg.wait_for_timeout(300)
    check("%s: back to the buttons and the tiles" % MODE,
          await pg.locator(GO).is_visible() and await pg.locator(CARD).count() == 0)


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)
        if MODE in ("switch", "none"):
            await unavailable(pg)
        else:
            await normal(pg)
        check("no page errors", errs == [], errs[:4])
        await b.close()
    print("mech_zlash_view%s: %d failed%s" % ("@" + MODE if MODE else "", len(FAILS),
                                               "" if not FAILS else " | failed: [%s]" % "; ".join(FAILS)))
    sys.exit(1 if FAILS else 0)


async def normal(pg):
    # ---- the tab before any run --------------------------------------------
    await open_tab(pg)
    name, lines, off = await tile(pg, GO)
    check("the button: its name, one line saying what it does and about how long, and it can be pressed",
          name == "Z backlash" and not off and len(lines) == 1 and "movement Z loses when it changes direction" in lines[0]
          and "about half a minute" in lines[0] and len(lines[0]) < 90, (name, lines, off))
    name, lines, off = await tile(pg, TILE)
    check("the report tile is greyed out and says to run the check",
          name == "Z backlash" and off and lines == ["No result yet. Press “Z backlash” above to measure."], (lines, off))
    t = await pg.inner_text("#t-mech")
    check("nothing of the check's own instructions stays on the tab",
          "Before you start" not in t and "Probe: Beacon" not in t and await pg.locator(CARD).count() == 0, t[:200])
    check("the tab's own help button is there", await pg.locator("#t-mech > .tabhelp .hbtn").count() == 1)

    # ---- the setup dialog ---------------------------------------------------
    await pg.click(GO)
    await pg.wait_for_selector("#zlRep", timeout=5000)
    dlg = await pg.inner_text("#confirm")
    check("dialog: says what the check does and what will happen, in plain words",
          "how much Z movement is lost when Z changes direction" in dlg
          and "One ordinary probe brings the Beacon to its measuring height" in dlg
          and "Clear the bed under the probe" in dlg and "Nothing is changed or saved" in dlg, dlg[:300])
    above = await pg.evaluate("""() => { const y = s => document.querySelector(s).getBoundingClientRect().top;
        return y('#zlBefore') < y('#zlProbe') && y('#zlProbe') < y('#zlRep') }""")
    check("dialog: 'Before you start' and the probe found stand above the options",
          above and "Before you start:" in await pg.inner_text("#zlBefore")
          and "clear the bed under the probe" in await pg.inner_text("#zlBefore")
          and "Probe: Beacon." in await pg.inner_text("#zlProbe"))
    await pg.click('#confirm [data-fh="zl_about"]')
    await pg.wait_for_timeout(150)
    ht = await pg.inner_text('#confirm .fhelp[data-fhelp="zl_about"]')
    check("dialog: 'About this check' opens the whole help", "Which probes." in ht and "How to read the result." in ht
          and "BEACON_ESTIMATE_BACKLASH" in ht, ht[:120])
    await pg.click('#confirm [data-fh="zl_about"]')
    vals = await pg.evaluate("() => [zlRep.value, zlStep.value, zlPlace.value, zlRep.min, zlRep.max, zlStep.min, zlStep.max]")
    check("dialog: defaults and limits from the printer", vals == ["6", "0.4", "mid", "3", "20", "0.1", "0.9"], vals)
    check("dialog: the toolhead fields are hidden for the middle of the bed",
          await pg.evaluate("() => document.querySelector('#zlXY').classList.contains('hidden')"))
    note = await pg.inner_text("#zlCfWhy")
    check("dialog: says how long and where the probe measures",
          re.search(r"One probe, then 12 readings: about \d+ seconds\. The probe measures at X 150, Y 150 "
                    r"\(the toolhead stands at X 150, Y 130\)\.", note) is not None, note)
    for key, word in (("zl_rep", "smallest visible difference smaller"), ("zl_step", "longer than the play"),
                      ("zl_place", "middle of the bed")):
        await pg.click('#confirm [data-fh="%s"]' % key)
        await pg.wait_for_timeout(120)
        ht = await pg.inner_text('#confirm .fhelp[data-fhelp="%s"]' % key)
        check("dialog: ⓘ on %s" % key, word in ht, ht[:120])
        await pg.click('#confirm [data-fh="%s"]' % key)
    for sel, val, word in (("#zlRep", "2", "Readings from each side must be a whole number from 3 to 20."),
                           ("#zlRep", "4.5", "whole number"),
                           ("#zlStep", "0.95", "The approach move must be from 0.1 to 0.9 mm."),
                           ("#zlStep", "", "The approach move")):
        keep = await pg.input_value(sel)
        await pg.fill(sel, val)
        await pg.wait_for_timeout(120)
        why = await pg.inner_text("#zlCfWhy")
        check("dialog: %s=%r is refused with the reason and Start is greyed out" % (sel, val),
              word in why and await pg.is_disabled("#cfYes"), why)
        await pg.fill(sel, keep)
    await pg.wait_for_timeout(120)
    check("dialog: Start is back when the values are right", not await pg.is_disabled("#cfYes"))
    await pg.select_option("#zlPlace", "own")
    await pg.wait_for_timeout(150)
    check("dialog: another place shows the toolhead fields with the printer's default",
          not await pg.evaluate("() => document.querySelector('#zlXY').classList.contains('hidden')")
          and await pg.evaluate("() => [zlX.value, zlY.value]") == ["150", "130"])
    await pg.click('#confirm [data-fh="zl_xy"]')
    await pg.wait_for_timeout(120)
    ht = await pg.inner_text('#confirm .fhelp[data-fhelp="zl_xy"]')
    check("dialog: ⓘ on the toolhead position", "The probe sits beside the nozzle" in ht, ht[:120])
    await pg.fill("#zlX", "400")
    await pg.wait_for_timeout(120)
    check("dialog: a place outside the travel is refused",
          "X must be from 0 to 300" in await pg.inner_text("#zlCfWhy") and await pg.is_disabled("#cfYes"))
    await pg.fill("#zlX", "60")
    await pg.fill("#zlY", "45")
    await pg.wait_for_timeout(120)
    check("dialog: says where the probe measures for the entered place",
          "The probe measures at X 60, Y 65." in await pg.inner_text("#zlCfWhy"), await pg.inner_text("#zlCfWhy"))
    await shot(pg, "zlash_dialog.png", "#confirm")
    await pg.click("#cfNo")
    await pg.wait_for_timeout(300)
    check("dialog: Cancel sends nothing", sent() == [], sent())

    # ---- a run from the dialog ---------------------------------------------
    await pg.click(GO)
    await pg.wait_for_selector("#zlRep", timeout=5000)
    check("dialog: opens with Cancel in focus", await pg.evaluate("() => document.activeElement.id") == "cfNo")
    await pg.select_option("#zlPlace", "own")
    await pg.fill("#zlX", "60")
    await pg.fill("#zlY", "45")
    await pg.fill("#zlRep", "8")
    await pg.fill("#zlStep", "0.3")
    await pg.wait_for_timeout(150)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(1200)
    # the mock writes the run at once and reports no finished task, so the
    # page is shown the run the way it finds any run: on coming to the tab
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_timeout(400)
    await pg.click(NAV)
    await pg.wait_for_function(
        "() => { const h = document.querySelector('#zlResult [data-zl-run]'); return !!h && h.dataset.zlRun.startsWith('20270202-') }",
        timeout=30000)
    s = sent()
    check("what is sent: readings, approach move and place, with CONFIRM=1",
          s == ["MOTIONCAL_TEST_Z_BACKLASH REPEATS=8 STEP=0.3 X=60 Y=45 CONFIRM=1"], s)
    check("run: the report of a check started on this tab opens by itself, under the way back",
          await pg.locator(CARD).is_visible() and await pg.locator("#mechBack").is_visible()
          and not await pg.locator(GO).is_visible())
    t = await text(pg, "#zlResult")
    check("run: latest result with pill and headline",
          "Latest result" in t and await pg.get_attribute("#zlResult [data-zl-status]", "data-zl-status") == "lost"
          and re.search(r"About (29|30|31) µm lost on reversal", await pg.inner_text("#zlHeadline")) is not None, t[:200])
    dots = await pg.evaluate("() => ['above','below'].map(k => document.querySelectorAll('#zlChart [data-zl-dot='+k+']').length)")
    check("run: every single reading is in the chart, in two groups", dots == [8, 8], dots)
    apart = await pg.evaluate("""() => { const x = k => [...document.querySelectorAll('#zlChart [data-zl-dot='+k+']')].map(c => +c.getAttribute('cx'));
        return Math.min(...x('above')) - Math.max(...x('below')) }""")
    check("run: the group that came down reads farther from the bed than the one that came up", apart > 50, apart)
    facts = await pg.inner_text("#zlFacts")
    check("run: the figures (difference, smallest visible, scatter, readings, approach move, place)",
          "smallest difference this run could show" in facts and "8 + 8 readings" in facts
          and "approach move 0.30 mm at 5 mm/s" in facts and "Beacon at X 60, Y 65" in facts, facts)
    check("run: says that nothing was changed",
          "Klipper has no setting that compensates Z backlash" in await pg.inner_text("#zlChanged"))
    check("run: no Start button on the report page, and a line on how to measure again",
          await pg.locator(CARD + " button.primary").count() == 0
          and "press “Z backlash” under “Run a mechanics check”" in await pg.inner_text("#zlAgain"))
    await pg.click("#zlResult details summary")
    rows = await pg.locator("#zlResult details table tr").count()
    check("run: the table of single readings", rows == 17, rows)
    await pg.evaluate("() => renderMech()")
    await pg.wait_for_timeout(700)
    check("run: a redraw of the tab leaves the opened list of readings open",
          await pg.evaluate("() => document.querySelector('#zlResult details').open"))
    await clean(pg, "run")

    # ---- help on the report page ------------------------------------------
    await pg.click(CARD + " > h2 .hbtn")
    await pg.wait_for_timeout(200)
    h = await pg.inner_text(CARD + ' .helpbox[data-helpbox="mech_zlash"]')
    for word in ("What it is for.", "How it measures.", "Which probes.", "How to read the result.",
                 "How sure it is.", "What it means for prints.", "What to do next.", "Safety.",
                 "None measurable (below N µm)", "About N µm lost on reversal", "At least N µm lost on reversal", "lead-screw nuts",
                 "Klipper has no setting that compensates Z backlash", "MOTIONCAL_TEST_Z_BACKLASH",
                 "BEACON_ESTIMATE_BACKLASH, that measures the same thing", "it shows every single reading"):
        check("help: %s" % word, word in h, h[:120])
    await pg.click(CARD + " > h2 .hbtn")

    # ---- back to the tiles --------------------------------------------------
    await pg.click("#mechBack")
    await pg.wait_for_timeout(300)
    name, lines, off = await tile(pg, TILE)
    check("the tile carries the headline and the run",
          not off and re.match(r"About (29|30|31) µm lost on reversal$", lines[0]) is not None
          and lines[1].startswith("Run 20270202-"), lines)
    check("back on the tab the button can be pressed again", not (await tile(pg, GO))[2] and await pg.locator(CARD).count() == 0)

    # ---- a run that arrives while the user is on another tab ---------------
    await pg.click(GO)
    await pg.wait_for_selector("#zlRep", timeout=5000)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(1200)
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_timeout(300)
    await pg.evaluate("() => renderMech()")         # the tab is drawn while he is elsewhere
    await pg.wait_for_timeout(1500)
    check("a run that arrives while the user is on another tab does not pull him back",
          await pg.evaluate("() => tab") == "history" and len(sent()) == 2, sent())
    await pg.click(NAV)
    await pg.wait_for_timeout(1500)
    check("... and its report does not open later by itself either", await pg.locator(CARD).count() == 0
          and (await tile(pg, TILE))[1][0].startswith("About "))

    # ---- the other outcomes -------------------------------------------------
    mz.make_run(DATA, R_NONE, "none")
    mz.make_run(DATA, R_COARSE, "coarse")
    mz.make_run(DATA, R_NEAR, "near")
    mz.make_run(DATA, R_REV, "reverse")
    mz.make_run(DATA, R_ERR, "error")
    mz.make_run(DATA, R_STOP, "stopped")
    more = mz.make_run(DATA, R_MORE, "more")
    lost = mz.make_run(DATA, R_LOST, "lost", tag="warm")
    await open_latest(pg)
    await pg.wait_for_selector("#zlEarlier [data-zl-show]", timeout=20000)
    t = await text(pg, "#zlEarlier")
    check("earlier results are listed with their results",
          "Earlier results" in t and "none measurable (below" in t and "no result: the probe reported: No Beacon model loaded" in t, t[:300])
    await show(pg, R_LOST)
    t = await text(pg, "#zlResult")
    check("lost: an earlier result is marked as such, with its tag and a way back",
          "An earlier result" in t and "tag warm" in t and await pg.locator("#zlLatest").count() == 1, t[:160])
    check("lost: headline, words and what to check",
          lost["headline"] in (await pg.inner_text("#zlHeadline")).lower() and "couplers" in t and "lead-screw nuts" in t
          and "probe mount that rocks" in t, t[:300])
    check("lost: the chart marks the lost motion", re.search(r"(29|30|31) µm", await pg.text_content("#zlChart")) is not None)
    await shot(pg, "zlash_lost.png")
    await show(pg, R_NONE)
    t = await text(pg, "#zlResult")
    check("none: pill, headline with the number, and the words",
          await pg.get_attribute("#zlResult [data-zl-status]", "data-zl-status") == "none"
          and re.search(r"None measurable \(below \d+ µm\)", await pg.inner_text("#zlHeadline")) is not None
          and "that is good" in t and "would not have shown in this run" in t, t[:300])
    await shot(pg, "zlash_none.png")
    await show(pg, R_COARSE)
    t = await text(pg, "#zlResult")
    check("coarse: the result says the run was coarse and what to do", "This run was coarse" in t and "more repeats" in t, t[:300])
    await show(pg, R_NEAR)
    t = await text(pg, "#zlResult")
    check("near: lost motion close to the approach move asks for a larger one", "larger STEP" in t, t[:400])
    await show(pg, R_MORE)
    t = await text(pg, "#zlResult")
    check("more: play longer than the approach move is given as 'at least', with what to do",
          await pg.get_attribute("#zlResult [data-zl-status]", "data-zl-status") == "more"
          and more["headline"] == "at least 620 µm lost on reversal"
          and "At least 620 µm lost on reversal" in await pg.inner_text("#zlHeadline")
          and "longer approach move (STEP)" in t and "the toolhead rose 180 µm where the approach move asked for 400" in t, t[:500])
    await clean(pg, "more")
    await shot(pg, "zlash_more.png")
    await show(pg, R_REV)
    t = await text(pg, "#zlResult")
    check("reverse: called unclear, not lost motion",
          await pg.get_attribute("#zlResult [data-zl-status]", "data-zl-status") == "reverse"
          and "Unclear" in t and "Play in the Z drive cannot do that" in t, t[:300])
    await show(pg, R_ERR)
    t = await text(pg, "#zlResult")
    check("error: no result, with the reason and no chart",
          await pg.get_attribute("#zlResult [data-zl-status]", "data-zl-status") == "error"
          and "No result: the probe reported: No Beacon model loaded" in t and await pg.locator("#zlChart").count() == 0, t[:300])
    await clean(pg, "error")
    await show(pg, R_STOP)
    t = await text(pg, "#zlResult")
    check("stopped: the result from the readings taken, and it says so",
          "stopped early" in t and "4 + 3 readings" in await pg.inner_text("#zlFacts"), t[:300])
    await clean(pg, "stopped")
    await pg.click("#zlLatest")
    await pg.wait_for_timeout(600)
    check("Back to the latest", "Latest result" in await text(pg, "#zlResult"))

    # ---- themes and phone width --------------------------------------------
    for th in THEMES:
        await pg.evaluate("t => { localStorage.setItem('motioncal.theme', t) }", th)
        await open_latest(pg)
        await pg.wait_for_selector("#zlChart", timeout=20000)
        seen = await pg.evaluate("""() => { const c = document.querySelector('#zlChart [data-zl-dot]'), card = document.querySelector('#mech_zlash');
            return [getComputedStyle(c).fill, getComputedStyle(card).backgroundColor, document.documentElement.dataset.theme] }""")
        check("%s: the chart's dots stand out from the card" % th, seen[0] != seen[1] and seen[2] == th, seen)
        await shot(pg, "zlash_%s.png" % th)
    await pg.evaluate("() => localStorage.removeItem('motioncal.theme')")
    await pg.set_viewport_size({"width": 390, "height": 800})
    await open_latest(pg)
    await pg.wait_for_selector("#zlChart", timeout=20000)
    wide = await pg.evaluate("""() => { const c = document.querySelector('#mech_zlash'), r = c.getBoundingClientRect();
        return [...c.querySelectorAll('p, svg, .mech-zlash-top, .mech-zlash-facts')].filter(e => e.getBoundingClientRect().right > r.right + 1).length }""")
    check("phone width: nothing of the card runs out of it", wide == 0, wide)
    await shot(pg, "zlash_phone.png")
    await pg.set_viewport_size({"width": 1300, "height": 950})


asyncio.run(main())
