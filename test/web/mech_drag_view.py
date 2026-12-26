"""The rail drag map on the Mechanics tab (0.43.0; 0.43.1: a button under "Run a
mechanics check", a start dialog that holds what to read first, and a report
tile that opens the report).

Usage: mech_drag_view.py PORT DATA_DIR [none|half]

Normal (mock printer: CoreXY, both motors on TMC2209 in SpreadCycle with
CoolStep set, TMC Autotune on one of them):
  the button (name and one line) and the greyed-out report tile before any
  run; nothing to read first is left on the tab itself; the start dialog:
  before you start, the table of motors (driver, what is read, what is
  switched while it measures), then the options (axis, speed, passes, each with its own help; a speed or a
  number of passes the command would refuse keeps Start greyed out with the
  reason; a speed too low for the reading is said; Cancel is in focus and
  sends nothing); the command that is sent; the report opens by itself when
  the run is there (not after the user left the tab); the tile's one line
  for both axes; the report's help; the result (the verdict as a
  pill and in words, the chart with one line per direction and the tight spot
  marked, what to check, each motor with the driver's own numbers); every
  kind of result (even, tight spot, rises, higher one way, directions differ,
  no verdict, no map, a tight spot on one belt path, a driver value that could
  not be put back); earlier results and the way back to the latest; History;
  every theme; phone width.
"none" (mock started with MOCK_DRAG=none): TMC2208 drivers. Start is greyed
out and the card says why.
"half" (MOCK_DRAG=half): Cartesian, X on a TMC5160 in StealthChop, Y on a
TMC2208: only X is offered, and the table says what is switched.

The results are not typed in: test/web/mock_mech_drag.py makes up readings
and puts them through MotionCal's own analysis (motioncal/mech/drag.py).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import shutil
import sys
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import mock_mech_drag                            # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
MODE = sys.argv[3] if len(sys.argv) > 3 else ""
SHOTS = os.environ.get("MC_SHOTS", "/tmp/mech_drag_shots")
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
FAILS = []
CARD = "#mech_drag"
GO = "#mechActs [data-mech=drag]"
TILE = "#mechReports [data-mrep=drag]"
# older to newer; the newest is the one the card opens with
RUNS = [("20270110-100000", "even"), ("20270110-110000", "rises"), ("20270110-120000", "oneway"),
        ("20270110-130000", "dirs"), ("20270110-140000", "unsure"), ("20270110-150000", "nomap"),
        ("20270110-160000", "belt"), ("20270110-165000", "stall"), ("20270110-170000", "tight")]
PILL = {"even": "Even", "rises": "Rises toward one end", "oneway": "Higher one way",
        "dirs": "Directions differ", "unsure": "No verdict", "nomap": "No map",
        "belt": "Tight spot", "stall": "Possible stall", "tight": "Tight spot"}


def LIMS(a):
    """The limit as the page prints it (0.45.0: one decimal under 10 % for a result that has pass_counts)."""
    v = float(a["limit_pct"])
    return "%.1f" % v if v < 10 and (a.get("pass_counts") is not None or round(v) != v) else "%d" % round(v)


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


BASE = [0]


def sent():
    """The drag commands the mock printer got since this test began."""
    return [s for s in mock("/mock/applied")["scripts"] if s.startswith("MOTIONCAL_TEST_DRAG")][BASE[0]:]


def clear_runs():
    """No drag map in the data folder (the folder may have been used before)."""
    root = os.path.join(DATA, "runs")
    for n in os.listdir(root) if os.path.isdir(root) else ():
        try:
            with open(os.path.join(root, n, "meta.json")) as f:
                if "drag" in (json.load(f).get("tests") or []):
                    shutil.rmtree(os.path.join(root, n))
        except (OSError, ValueError):
            pass


async def open_tab(pg, run=None):
    """Load the page and open the tab; with `run`, open the drag map's report too."""
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector(GO, timeout=20000)
    await pg.wait_for_function("() => !!mechInfo && !!document.querySelector('#mechReports [data-mrep=drag]')", timeout=15000)
    if run:
        await pg.wait_for_function("() => !document.querySelector('#mechReports [data-mrep=drag]').disabled", timeout=15000)
        await pg.click(TILE)
        await wait_run(pg, run)
    await pg.wait_for_timeout(200)


async def page_text(pg):
    return await pg.inner_text("#t-mech")


async def wait_run(pg, run):
    await pg.wait_for_function(
        "id => { const h = document.querySelector('#dragResult [data-drag-run]'); return !!h && h.dataset.dragRun === id }",
        arg=run, timeout=20000)
    await pg.wait_for_timeout(150)


async def text(pg, sel=CARD):
    return await pg.inner_text(sel)


async def clean(pg, what):
    t = await text(pg)
    bad = [w for w in ("real printer", "undefined", "NaN", "[object", "null") if w.lower() in t.lower()]
    check("%s: nothing half-filled on the card" % what, not bad, bad)


async def shot(pg, sel, name):
    try:
        await pg.locator(sel).first.screenshot(path=os.path.join(SHOTS, name))
    except Exception as e:                       # a picture is not a result
        print("NOTE no screenshot %s: %s" % (name, str(e)[:120]))


async def open_dialog(pg):
    await pg.click(GO)
    await pg.wait_for_selector("#confirm[open] #dragAxis", timeout=5000)
    await pg.wait_for_timeout(150)


async def dialog_state(pg):
    return await pg.evaluate("""() => ({yes: !document.getElementById('cfYes').disabled,
        why: document.getElementById('dragCfWhy').textContent.trim()})""")


async def unusable(pg):
    """MOCK_DRAG=none: nothing to read, so nothing to start."""
    await open_tab(pg)
    check("none: the button is greyed out", await pg.is_disabled(GO))
    why = await pg.inner_text(GO + " .d")
    check("none: the button says why in place of its description (the drivers have no load reading)",
          why.startswith("No motor of X or Y") and "no StallGuard" in why and "TMC2208, TMC2224 and TMC2225" in why
          and "about 1 min" not in why, why)
    check("none: the report tile is greyed out and says there is no drag map yet",
          await pg.is_disabled(TILE) and "No drag map yet" in await pg.inner_text(TILE))
    t = await page_text(pg)
    bad = [w for w in ("undefined", "NaN", "[object", "null") if w in t]
    check("none: nothing half-filled on the tab", not bad, bad)
    await shot(pg, "#t-mech", "none.png")


async def half(pg):
    """MOCK_DRAG=half: X can be measured (TMC5160, switched to SpreadCycle), Y cannot."""
    await open_tab(pg)
    check("half: the button is offered", not await pg.is_disabled(GO) and "about 1 min" in await pg.inner_text(GO + " .d"))
    await open_dialog(pg)
    t = await pg.inner_text("#confirm #dragAxes")
    check("half: the dialog's table: X on a TMC5160 is read in SpreadCycle and switched for it",
          "TMC5160/2160" in t and "sg_result (SpreadCycle)" in t and "switched to SpreadCycle while it measures, then back" in t, t)
    check("half: Y is marked as having no map, with the reason", "(no map)" in t and "no StallGuard" in t, t)
    opts = await pg.evaluate("[...document.querySelectorAll('#dragAxis option')].map(o => o.textContent)")
    check("half: only X is offered in the dialog", opts == ["X only"], opts)
    sg = (await pg.inner_text("#dragSg4")).strip()
    check("half: X is read in SpreadCycle (StallGuard2), so there is no line about more current (0.44.0: the default's reason only)",
          sg == "" or (sg.startswith("Default: ") and "steadier with more current" not in sg), sg)
    await shot(pg, "#confirm", "half_dialog.png")
    await pg.click("#cfYes")
    await pg.wait_for_timeout(800)
    s = sent()
    check("half: the command asks for X only", s and s[-1] == "MOTIONCAL_TEST_DRAG AXIS=X PASSES=3 CURRENT_CUT=25 CONFIRM=1", s)
    # a run in which the test had to shift SGT to get a reading at all
    clear_runs()
    mock_mech_drag.make_run(DATA, "20270110-180000", "tight", axes="xy", sgt=(0, 4))
    await open_tab(pg)
    sub = await pg.inner_text(TILE)
    check("half: the tile says X's result and that Y was not measured",
          "tight spot at about 18" in sub and "Y: not measured" in sub and "Run 20270110-180000" in sub, sub)
    await pg.click(TILE)
    await wait_run(pg, "20270110-180000")
    t = await text(pg, CARD + " [data-drag-axis=x]")
    check("half: a shifted SGT is said with the result, and that such runs compare only with their like",
          "SGT was set from 0 to 4 for the measurement and put back afterwards" in t and "same SGT" in t, t[-400:])
    await pg.click(CARD + " [data-drag-axis=x] details summary")
    await pg.wait_for_timeout(200)
    dt = await pg.inner_text(CARD + " [data-drag-axis=x] details")
    check("half: the motor's row names the SGT used and the printer's own, and the mode switch",
          "SGT 4 while it measured (the printer's own: 0)" in dt and "switched to SpreadCycle" in dt
          and "sg_result (SpreadCycle)" in dt, dt[:400])
    check("half: one motor per axis, so no per-motor chart is needed",
          await pg.locator(CARD + " [data-drag-axis=x] details svg").count() == 0)
    tt = await text(pg, "#dragResult")
    check("half: Y is listed as not measured, with the reason", "Y was not measured" in tt and "no StallGuard" in tt, tt[-600:])
    await clean(pg, "half")
    await shot(pg, CARD, "half.png")


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    clear_runs()
    BASE[0] = len(sent())
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)
        if MODE == "none":
            await unusable(pg)
        elif MODE == "half":
            await half(pg)
        else:
            await normal(pg)
        check("no page errors", not errs, errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


async def normal(pg):
    # ---- the tab before any run ------------------------------------------
    await open_tab(pg)
    t = await page_text(pg)
    check("the tab has the Status card, the camera, the buttons and the report tiles",
          await pg.locator("#mechTop #st").count() == 1 and await pg.locator("#mechTop #cam").count() == 1
          and "Run a mechanics check" in t and "Reports" in t, t[:200])
    btn = await pg.evaluate("s => [...document.querySelector(s).children].map(c => c.textContent.trim())", GO)
    check("button: its name and one line (how long, what it shows)",
          btn == ["Rail drag map", "about 1 min per axis · how hard the motors work along X and Y, to find a tight spot"]
          and not await pg.is_disabled(GO), btn)
    check("report tile: greyed out, says to run the check first",
          await pg.is_disabled(TILE) and "No drag map yet. Run “Rail drag map” above" in await pg.inner_text(TILE))
    check("nothing to read first is left on the tab itself (no instructions, no table of motors, no card)",
          "Before you start" not in t and "stepper_x" not in t and await pg.locator("#t-mech #dragAxes").count() == 0
          and await pg.locator(CARD).count() == 0)
    bad = [w for w in ("undefined", "NaN", "[object", "null") if w in t]
    check("empty tab: nothing half-filled", not bad, bad)
    await shot(pg, "#t-mech", "tab_empty.png")

    # ---- the start dialog ---------------------------------------------------
    await open_dialog(pg)
    d = await pg.inner_text("#confirm")
    check("dialog: title, what will happen, the warning, the emergency stop",
          "Rail drag map" in d and "there and back" in d and "The toolhead travels from one end of the axis to the other" in d
          and "EMERGENCY STOP" in d and "Stop after this pass" in d, d[:300])
    check("dialog: before you start (home, clear the bed, what moves, how long)",
          "Before you start:" in d and "home the printer, clear the bed" in d and "About a minute per axis" in d)
    check("dialog: what is switched is put back, also when the test fails or is stopped; printer.cfg is not touched",
          "put back when the test ends, also when it fails or is stopped" in d and "Nothing is written to printer.cfg" in d)
    rows = await pg.evaluate("[...document.querySelectorAll('#confirm #dragAxes tr')].map(r => [...r.children].map(c => c.textContent.trim()))")
    check("dialog: the table lists both motors for X and for Y with driver and reading",
          len(rows) == 5 and rows[0] == ["Axis", "Motor", "Driver", "Load reading", "During the test"]
          and rows[1][:4] == ["X", "stepper_x", "TMC2209/2226", "SG_RESULT (StealthChop)"]
          and rows[4][:4] == ["", "stepper_y", "TMC2209/2226", "SG_RESULT (StealthChop)"], rows)
    check("dialog: what is switched while it measures is said per motor",
          all("switched to StealthChop while it measures, then back" in r[4] and "CoolStep off" in r[4] for r in rows[1:]), rows[1])
    order = await pg.evaluate("""() => { const x = document.getElementById('cfExtra'), pos = e => e.getBoundingClientRect().top;
        return pos(x.querySelector('#dragBefore')) < pos(x.querySelector('#dragAxes')) && pos(x.querySelector('#dragAxes')) < pos(x.querySelector('#dragAxis')) }""")
    check("dialog: what to read comes above the options", order)
    check("dialog: opens with Cancel in focus",
          await pg.evaluate("document.activeElement && document.activeElement.id") == "cfNo")
    vals = await pg.evaluate("""() => ({axis: [...document.querySelectorAll('#dragAxis option')].map(o => o.value + ':' + o.textContent),
        pick: document.getElementById('dragAxis').value, speed: document.getElementById('dragSpeed').value,
        hint: document.getElementById('dragSpeed').placeholder, passes: document.getElementById('dragPasses').value})""")
    check("dialog: axis X and Y / X / Y, speed empty with the printer's default shown, 3 passes",
          vals == {"axis": ["XY:X and Y", "X:X only", "Y:Y only"], "pick": "XY", "speed": "", "hint": "100", "passes": "3"}, vals)
    cuts = await pg.evaluate("[[...document.querySelectorAll('#dragCut option')].map(o => o.value + ':' + o.textContent), document.getElementById('dragCut').value]")
    # 0.44.0 (finding 44): the default follows the drivers (mech_info.drag.cut_defaults): no reduction for these TMC2209
    # motors read in StealthChop, 25 % less from a plugin that does not say
    dflt = await pg.evaluate("dragCutDef(mechInfo.drag,'XY')")
    labels = ["%d:%s%s" % (c, "%d %% less" % c if c else "no reduction", " (default here)" if c == dflt else "") for c in (0, 10, 25, 40, 50)]
    check("dialog: 'Motor current during the test' offers no reduction, 10, 25, 40 and 50 % less, the default for these drivers chosen",
          cuts == [labels, str(dflt)] and "Motor current during the test" in d, (cuts, dflt))
    cur = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-drag-cur]')].map(e => e.textContent)")
    want_cur = "run current 0.80 A, not changed" if dflt == 0 else "run current 0.80 A, about 0.60 A while it measures, then back"
    check("dialog: the table shows each motor's current for the default choice (%s)" % want_cur,
          len(cur) == 4 and all(c == want_cur for c in cur), cur)
    why = await pg.evaluate("dragCutWhy(mechInfo.drag,'XY')")
    await pg.select_option("#dragCut", "50")
    await pg.wait_for_timeout(120)
    cur = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-drag-cur]')].map(e => e.textContent)")
    check("dialog: another choice changes the currents shown (about 0.40 A)", all("about 0.40 A" in c for c in cur), cur)
    sg4 = await pg.inner_text("#dragSg4")
    if why:
        check("dialog: the line under the fields gives the default's reason and names another choice",
              sg4.startswith("Default: " + why) and "You chose 50 % less instead" in sg4, sg4)
    else:
        check("dialog: these motors are read through StallGuard4, so one line says more current reads steadier there",
              sg4.startswith("stepper_x and stepper_y are read in StealthChop (StallGuard4).") and "steadier with more current" in sg4
              and "“no reduction” is worth comparing" in sg4 and "chosen now" not in sg4, sg4)
    await pg.select_option("#dragCut", "0")
    await pg.wait_for_timeout(120)
    sg4 = await pg.inner_text("#dragSg4")
    check("dialog: with no reduction chosen the line says so",
          ("You chose" not in sg4 and sg4.startswith("Default: ")) if (why and dflt == 0) else ("That is what is chosen now." in sg4 or "You chose no reduction" in sg4), sg4)
    cur = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-drag-cur]')].map(e => e.textContent)")
    check("dialog: no reduction says the current is not changed", all(c == "run current 0.80 A, not changed" for c in cur), cur)
    await pg.select_option("#dragCut", "25")
    st = await dialog_state(pg)
    check("dialog: with the defaults Start is offered and the time is said", st["yes"] and "About" in st["why"], st)
    for key, word in (("md_axis", "does X first, then Y"), ("md_speed", "Empty: 100 mm/s"),
                      ("md_cut", "AN-002"), ("md_cut", "rule of thumb"), ("md_cut", "stall the motor"),
                      ("md_cut", "For drivers read in SpreadCycle (StallGuard2"),
                      ("md_cut", "the reading gets steadier with more current"), ("md_cut", "no reduction is worth comparing"),
                      ("md_cut", "The default depends on the drivers"), ("md_passes", "first look")):
        if await pg.locator('#cfExtra .fhelp[data-fhelp="%s"]' % key).count():
            await pg.click('#cfExtra [data-fh="%s"]' % key)         # (closes it: asked again for the next word)
        btn = pg.locator('#cfExtra [data-fh="%s"]' % key)
        ok = await btn.count() == 1
        if ok:
            await btn.click()
            await pg.wait_for_timeout(100)
            fh = pg.locator('#cfExtra .fhelp[data-fhelp="%s"]' % key)
            ok = await fh.count() == 1 and word in await fh.inner_text()
        check("dialog: %s has its own help" % key, ok)
    await shot(pg, "#confirm", "dialog.png")
    for speed, passes, word in (("400", "3", "max_velocity (300 mm/s)"), ("2", "3", "at least 5 mm/s"),
                                ("", "0", "whole number from 1 to 8"), ("", "9", "whole number from 1 to 8"),
                                ("", "2.5", "whole number from 1 to 8")):
        await pg.fill("#dragSpeed", speed)
        await pg.fill("#dragPasses", passes)
        await pg.wait_for_timeout(120)
        st = await dialog_state(pg)
        check("dialog: speed '%s', passes '%s' keeps Start greyed out with the reason" % (speed, passes),
              not st["yes"] and word in st["why"], st)
    await pg.fill("#dragSpeed", "20")
    await pg.fill("#dragPasses", "3")
    await pg.wait_for_timeout(120)
    st = await dialog_state(pg)
    check("dialog: a speed too low for the reading is allowed but said (0.5 turns per second, rule of thumb)",
          st["yes"] and "0.5 turns per second" in st["why"] and "rule of thumb" in st["why"], st)
    # a current below the floor: refused in the dialog, with the figures
    await pg.fill("#dragSpeed", "")
    await pg.evaluate("mechInfo.drag.axes.x.motors[0].current.floor = 0.5")
    await pg.select_option("#dragCut", "50")
    await pg.wait_for_timeout(120)
    st = await dialog_state(pg)
    check("dialog: a reduction that would go below the least current keeps Start greyed out with the reason",
          not st["yes"] and "50 % less would set stepper_x to 0.40 A" in st["why"] and "0.50 A" in st["why"]
          and "smaller reduction" in st["why"], st)
    await pg.select_option("#dragCut", "25")
    await pg.wait_for_timeout(120)
    check("dialog: a smaller reduction is accepted again", (await dialog_state(pg))["yes"])
    await pg.evaluate("mechInfo.drag.axes.x.motors[0].current.floor = 0.36")
    await pg.keyboard.press("Escape")
    await pg.wait_for_timeout(300)
    check("dialog: closing it sends nothing", sent() == [], sent())
    check("dialog: the Start button of the box is usable again for other dialogs",
          not await pg.evaluate("document.getElementById('cfYes').disabled"))

    # ---- start ------------------------------------------------------------
    await open_dialog(pg)
    await pg.select_option("#dragAxis", "X")
    await pg.fill("#dragSpeed", "80")
    await pg.fill("#dragPasses", "2")
    await pg.select_option("#dragCut", "40")
    await pg.wait_for_timeout(120)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(1000)
    s = sent()
    check("start: one command with the chosen options (the current reduction too) and the confirmation",
          s == ["MOTIONCAL_TEST_DRAG AXIS=X PASSES=2 CURRENT_CUT=40 SPEED=80 CONFIRM=1"], s)
    new = sorted(n for n in os.listdir(os.path.join(DATA, "runs")) if n.startswith("20270201-"))
    # the page looks again when a test has finished (the mock reports none, so the same two steps are asked for here)
    await pg.evaluate("refreshRuns().then(() => renderMech())")
    await wait_run(pg, new[-1] if new else "none")
    t = await text(pg, "#dragResult")
    check("start: when the run is there its report opens by itself (X only, 80 mm/s, 2 passes)",
          "Latest result" in t and "X axis" in t and "Y axis" not in t and "80 mm/s, 2 passes" in t
          and await pg.locator("#mechBack").count() == 1, t[:300])
    check("report: the line under the chart names the current used (40 % lower, 0.80 → 0.50 A per motor)",
          "80 mm/s, 2 passes, motor current 40 % lower (stepper_x 0.80 → 0.50 A, stepper_y 0.80 → 0.50 A)" in t, t[:900])
    check("report: no Start button and no instructions on it, and a line on how to measure again",
          await pg.locator(CARD + " button.primary").count() == 0 and "Before you start" not in await text(pg)
          and "use “Rail drag map” under Run a mechanics check" in t)
    await pg.click("#mechBack")
    await pg.wait_for_timeout(200)
    sub = await pg.inner_text(TILE)
    check("back to all reports: the tile carries the result in one line and the run",
          await pg.locator(CARD).count() == 0 and ("tight spot at about 18" in sub or "tight spot at about 17" in sub) and "Run " + (new[-1] if new else "?") in sub, sub)
    await open_dialog(pg)
    kept = await pg.evaluate("[document.getElementById('dragAxis').value, document.getElementById('dragSpeed').value, document.getElementById('dragPasses').value, document.getElementById('dragCut').value]")
    check("start: the dialog remembers the last choice", kept == ["X", "80", "2", "40"], kept)
    # started here, but the user goes to another tab before it is done: nothing opens by itself
    await pg.click("#cfYes")
    await pg.wait_for_timeout(600)
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_timeout(1400)
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_function("() => { const b = document.querySelector('#mechReports [data-mrep=drag]'); return !!b && !b.disabled }", timeout=15000)
    await pg.wait_for_timeout(500)
    check("a run that finished while the user was on another tab does not open its report by itself",
          await pg.locator(CARD).count() == 0 and len(sent()) == 2, sent())
    # ... and not over an open dialog
    await open_dialog(pg)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(600)
    await open_dialog(pg)
    await pg.evaluate("refreshRuns().then(() => renderMech())")
    await pg.wait_for_timeout(800)
    check("a run that finishes while a dialog is open does not open its report over it",
          await pg.locator(CARD).count() == 0 and await pg.locator("#confirm[open]").count() == 1)
    await pg.keyboard.press("Escape")

    # ---- every kind of result --------------------------------------------
    clear_runs()
    made = {}
    for rid, kind in RUNS:
        made[kind] = mock_mech_drag.make_run(DATA, rid, kind, cut=50 if kind == "stall" else 25)["experimental"]["drag"]
    mock_mech_drag.make_run(DATA, "20270110-090000", "even", axes="x", restored=False, tag="cold", cut=0)
    await open_tab(pg)
    sub = await pg.evaluate("s => [...document.querySelector(s).children].map(c => c.textContent.trim())", TILE)
    check("tile: the latest result in one line, both axes, and its run",
          # (0.45.0: the size of the spot and in how many strokes it reached the limit)
          len(sub) == 3 and sub[0] == "Rail drag map" and sub[2] == "Run " + RUNS[-1][0]
          and __import__("re").match(r"^X: a (clear |small )?tight spot at about 1[78]\d mm(, \d of \d strokes)? · Y: even$", sub[1]), sub)
    lines = await pg.evaluate("ds => Object.fromEntries(Object.entries(ds).map(([k, d]) => [k, dragSub(d)]))", made)
    want = {"even": r"X: even · Y: even", "rises": r"X: even · Y: rises toward the high end",
            "oneway": r"X: (slightly )?higher one way at about (9|10)\d mm(, \d of \d strokes)? · Y: even", "dirs": r"X: the two directions differ · Y: even",
            "unsure": r"X: no verdict · Y: even", "nomap": r"X: no map · Y: even",
            "belt": r"X: a (clear |small )?tight spot at about 1[78]\d mm( on stepper_x)?(, \d of \d strokes)? · Y: even", "tight": r"X: a (clear |small )?tight spot at about 1[78]\d mm(, \d of \d strokes)? · Y: even",
            "stall": r"X: possible stall at about 1[78]\d mm, home again · Y: even"}
    import re
    wrong = {k: lines.get(k) for k, w in want.items() if not re.match("^" + w + "$", lines.get(k) or "")}
    check("tile: every kind of result has its one line", not wrong, wrong)
    await shot(pg, "#t-mech", "tab_tiles.png")
    await pg.click(TILE)
    await wait_run(pg, RUNS[-1][0])
    x = CARD + " [data-drag-axis=x]"
    y = CARD + " [data-drag-axis=y]"
    check("report: opens under the way back, with the buttons and tiles out of the way",
          await pg.locator("#mechBack").count() == 1 and not await pg.is_visible("#mechActs"))

    # ---- help (on the open report) ----------------------------------------
    check("the report has an ⓘ", await pg.locator(CARD + " > h2 .hbtn").count() == 1)
    await pg.click(CARD + " > h2 .hbtn")
    await pg.wait_for_timeout(250)
    box = pg.locator('.helpbox[data-helpbox="mech_drag"]')
    h = await box.inner_text() if await box.count() == 1 else ""
    need = ["What it is for.", "How it measures.", "The load reading", "Drivers.", "How to read the result.",
            "How sure it is.", "What to do next.", "Safety.", "StallGuard", "rules of thumb",
            "goes down when the motor works harder", "compare only runs made at the same speed and the same current",
            "Speed and motor current.", "100 mm/s", "AN-002", "a rule of thumb, not a measured fact", "Possible stall",
            "For drivers read in SpreadCycle (StallGuard2", "the same note says the reading gets steadier with more current",
            "may well be the better one", "again at the end, once its usual current is back", "several readings in a row",
            "The run current of every motor that turns", "45 % of the configured run current",
            "a rail that is only a little dry may not", "MOTIONCAL_TEST_DRAG", "SGT setting",
            "where the driver sees a stall",
            # every driver value the test can change for its own run is named
            "What the test changes in a driver for its own run.", "TPWMTHRS", "CoolStep (the driver's semin value)",
            "TCOOLTHRS", "SGT, on the same drivers", "also when it fails or is stopped",
            "Nothing is written to printer.cfg", "The table in the start dialog"]
    check("help: what it does, how it measures, how to read it, how sure it is, what to do next",
          all(n in h for n in need), [n for n in need if n not in h])
    # 0.44.1: the default current cut follows the drivers (none on TMC2209/2226 and a TMC2240 in StealthChop, 25 % less on the
    # others) since 0.44.0; the help said "25 % unless you change it" in two places and showed CURRENT_CUT=25 as the plain command
    cutw = ["there is no reduction when a motor of the axes is read in StealthChop (TMC2209, TMC2226, and a TMC2240 in StealthChop) and 25 % less on the other drivers",
            "the current stays as it is when a motor of the axes is read in StealthChop",
            "25 % less current than they print with on the other drivers (TMC2130, TMC5160, TMC2160, and a TMC2240 in SpreadCycle)",
            "MOTIONCAL_TEST_DRAG AXIS=XY SPEED=100 PASSES=3 CONFIRM=1", "instead of the default for the drivers"]
    check("help: the default current cut is said as the drivers decide it (0 % on StealthChop readings, 25 % on the others)",
          all(w in h for w in cutw) and "25 % unless you change it" not in h and "25 % less unless you choose otherwise" not in h
          and "CURRENT_CUT=25 CONFIRM=1" not in h, [w for w in cutw if w not in h])
    check("help: says nothing it should not", not any(w in h for w in ("undefined", "experimental", "real printer", "on the card")), h[:200])
    await shot(pg, CARD, "help.png")
    await pg.click(CARD + " > h2 .hbtn")
    t = await text(pg, x)
    res = made["tight"]["axes"]["x"]
    check("tight spot: the pill and the sentence with the place, the passes and both directions",
          (await pg.inner_text(x + " .pill")) in ("Tight spot", "Tight spot (clear)", "Tight spot (small)") and res["text"][0] in t
          and "X = 18" in t and "in all 3 passes and in both directions" in t, t[:300])
    svg = await pg.inner_html(x + " .chartbox")
    legend = await pg.inner_text(x + " .chartbox .legend")
    check("tight spot: the chart has one line per direction, the limit, and the spot marked",
          "moving toward +X" in legend and "moving toward -X" in legend and "limit for a finding" in legend
          and __import__("re").search(r">(clear |small )?tight spot<", svg) is not None and svg.count("<path") >= 3 and "X position (mm)" in svg, legend)
    check("tight spot: up means harder is said, with speed, passes, scatter and the limit as a rule of thumb",
          "Up means the motors work harder" in t and "100 mm/s, 3 passes, motor current 25 % lower (stepper_x 0.80 → 0.60 A, stepper_y 0.80 → 0.60 A)" in t and "scatter between passes" in t
          and __import__("re").search(r"limit for a finding \d+(\.\d)? % \((4 × the scatter, never under 3 %, )?a rule of thumb\)", t) is not None, t[-400:])
    check("tight spot: what to check (by hand, the rail, alignment, the belt)",
          "What to check" in t and "by hand" in t and "parallel" in t and "belt that rubs" in t)
    check("tight spot: Y is even, with its own chart and 'Next'",
          (await pg.inner_text(y + " .pill")) == "Even" and "The load is even along Y" in await text(pg, y)
          and await pg.locator(y + " > .chartbox svg").count() == 1 and "Next" in await text(pg, y))
    await pg.click(x + " details summary")
    await pg.wait_for_timeout(200)
    dt = await pg.inner_text(x + " details")
    m = res["motors"]["stepper_x"]
    check("each motor: driver, reading, the driver's own numbers, how the load is worked out",
          "stepper_x" in dt and "stepper_y" in dt and "TMC2209/2226" in dt and "SG_RESULT (StealthChop)" in dt
          and str(int(round(m["median_raw"]))) in dt and "goes down when the motor works harder" in dt
          and "Run current" in dt and "0.80 A, 0.60 A for the measurement" in dt
          and "(usual reading − reading) ÷ usual reading" in dt, dt[:400])
    check("each motor: a chart with a line per motor and direction",
          await pg.locator(x + " details svg[role=img]").count() == 1
          and "stepper_y, toward -X" in await pg.inner_text(x + " details .legend"))
    foot = await text(pg, "#dragResult")
    check("result: the limits of the method are said under it",
          "a slightly dry rail may not" in foot and "compare only runs made at the same speed and the same current" in foot)
    await pg.evaluate("renderMech()")
    await pg.wait_for_timeout(500)
    check("a refresh of the tab leaves an opened 'Each motor' open",
          await pg.evaluate("s => document.querySelector(s).open", x + " details"))
    await clean(pg, "tight spot")
    await shot(pg, CARD, "tight.png")

    rows = await pg.evaluate("[...document.querySelectorAll('#dragEarlier tr')].map(r => [...r.children].map(c => c.textContent.trim()))")
    check("earlier results: every other run with its lines for X and Y, newest first",
          len(rows) == len(RUNS) + 1 and rows[1][0] == RUNS[-2][0]
          and rows[1][1] == made["stall"]["axes"]["x"]["headline"] and rows[1][2] == made["stall"]["axes"]["y"]["headline"]
          and rows[-1][0].startswith("20270110-090000") and "tag cold" in rows[-1][0] and rows[-1][2] == "–", rows[:2] + rows[-1:])
    check("earlier results: speed and current of each run (100 mm/s; 50 % less, 25 % less, as usual)",
          rows[0][3:5] == ["Speed", "Current"] and rows[1][3:5] == ["100 mm/s", "50 % less"]
          and rows[2][3:5] == ["100 mm/s", "25 % less"] and rows[-1][3:5] == ["100 mm/s", "as usual"], [r[3:5] for r in rows])

    words = {"even": "The load is even along X", "rises": "rises toward the high end of Y",
             "oneway": "only while moving toward -X", "dirs": "The two directions differ",
             "unsure": "The passes do not agree", "nomap": "No drag map for X", "belt": "stepper_x",
             "stall": "fell to zero at about X = 1"}
    for rid, kind in RUNS[:-1]:
        await pg.click('#dragEarlier [data-drag-show="%s"]' % rid)
        await wait_run(pg, rid)
        ax = "y" if kind == "rises" else "x"
        sel = CARD + " [data-drag-axis=%s]" % ax
        tt = await text(pg, sel)
        charts = await pg.locator(sel + " > .chartbox").count()
        check("%s: shown as an earlier result with its pill, its sentence and %s" % (
            kind, "no chart" if kind == "nomap" else "its chart"),
            "An earlier result" in await text(pg, "#dragResult") and (await pg.inner_text(sel + " .pill")) in (PILL[kind], PILL[kind] + " (clear)", PILL[kind] + " (small)")
            and words[kind] in tt and charts == (0 if kind == "nomap" else 1), tt[:300])
        if kind == "oneway":
            check("oneway: the place is marked and the advice is about something that pushes one way",
                  "one way only<" in await pg.inner_html(sel + " .chartbox") and "cable chain" in tt)
        if kind == "unsure":
            # (0.44.1: the words of the result itself; the line under the chart now names the narrow tight spot as a kind)
            said = " ".join(await pg.locator(sel + " .mech-drag-text, " + sel + " .mech-drag-check").all_inner_texts())
            check("unsure: no finding is claimed and the advice is how to get a steadier run",
                  "no verdict" in said and "Run the test again" in said and "tight spot" not in said.lower(), said[:300])
        if kind == "stall":
            check("stall: home again, the current that was used, a smaller reduction; the place is marked",
                  "may have lost steps" in tt and "Home the printer again before you print" in tt
                  and "50 % lower than usual" in tt and "smaller reduction" in tt
                  and ">reading at zero<" in await pg.inner_html(sel + " .chartbox")
                  and "motor current 50 % lower (stepper_x 0.80 → 0.40 A" in tt, tt[:500])
        if kind == "nomap":
            check("nomap: the reason is the driver's reading, in words, said once for both motors",
                  "stepper_x and stepper_y: the reading sits at zero for much of the travel" in tt
                  and tt.count("sits at zero") == 1 and "A higher speed usually lifts the reading" in tt, tt)
            # 0.44.1 (helper B, RDM-07): a reading at zero from the start is an unusable reading, not a stall: no stall claimed
            check("nomap: a reading at zero from the start is not called a stall", "Possible stall" not in tt and "fell to zero" not in tt, tt)
        await clean(pg, kind)
        await shot(pg, CARD, kind + ".png")
    await pg.click("#dragLatest")
    await wait_run(pg, RUNS[-1][0])
    check("back to the latest", "Latest result" in await text(pg, "#dragResult")
          and await pg.locator("#dragLatest").count() == 0)
    await pg.click('#dragEarlier [data-drag-show="20270110-090000"]')
    await wait_run(pg, "20270110-090000")
    tt = await text(pg, "#dragResult")
    check("a driver value that could not be put back is said, with what to do",
          "could not be put back" in tt and "Restart Klipper" in tt and "tag cold" in tt, tt[-500:])
    await pg.click("#mechBack")
    await pg.wait_for_timeout(200)
    check("← All mechanics reports brings the buttons and the tiles back",
          await pg.locator(CARD).count() == 0 and await pg.is_visible(GO) and await pg.is_visible(TILE))

    # ---- History ----------------------------------------------------------
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_timeout(1500)
    ht = await pg.inner_text("#t-history")
    check("History: the run is listed with its drag lines", RUNS[-1][0] in ht and __import__("re").search(r"Rail drag X: a (clear |small )?tight spot", ht) is not None, ht[:300])

    # ---- themes and phone width --------------------------------------------
    for theme in THEMES:
        await pg.evaluate("t => setTheme(t)", theme)
        await open_tab(pg, RUNS[-1][0])
        vis = await pg.evaluate(
            """() => {const c=document.querySelector('#mech_drag');
            const lum=s=>{const m=s.match(/\\d+(\\.\\d+)?/g).map(Number).slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4});
              return .2126*m[0]+.7152*m[1]+.0722*m[2]};
            const bg=getComputedStyle(document.documentElement).getPropertyValue('--card').trim();
            const d=document.createElement('div');d.style.color=bg;document.body.appendChild(d);const b=lum(getComputedStyle(d).color);d.remove();
            let worst=99;c.querySelectorAll('p,td,th,h3,li,summary').forEach(e=>{if(!e.textContent.trim()||e.closest('.chartbox')||e.closest('.pill'))return;
              const l=lum(getComputedStyle(e).color);const r=(Math.max(l,b)+.05)/(Math.min(l,b)+.05);if(r<worst)worst=r});return worst}""")
        check("%s: text on the card is readable (contrast %.1f)" % (theme, vis), vis >= 4.4, vis)
        check("%s: both charts are drawn" % theme, await pg.locator(CARD + " [data-drag-axis] > .chartbox svg").count() == 2)
        await shot(pg, CARD, "theme_%s.png" % theme)
    await pg.evaluate("setTheme('instrument')")
    await pg.set_viewport_size({"width": 390, "height": 844})
    await open_tab(pg, RUNS[-1][0])
    wide = await pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    check("no sideways scrolling of the page at 390 px, with the report open", wide <= 1, wide)
    await pg.click("#mechBack")
    await pg.wait_for_timeout(200)
    wide = await pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    check("no sideways scrolling of the page at 390 px, with the buttons and tiles", wide <= 1, wide)
    await open_dialog(pg)
    box = await pg.evaluate("(() => { const r = document.getElementById('confirm').getBoundingClientRect(); return [r.left, r.right, innerWidth] })()")
    check("phone: the dialog fits the screen", box[0] >= 0 and box[1] <= box[2] + 1, box)
    await shot(pg, "#confirm", "phone_dialog.png")
    await pg.keyboard.press("Escape")
    await pg.set_viewport_size({"width": 1300, "height": 950})
    await new_0441(pg)


STALL = {"kind": "stall", "motor": "stepper_x", "at": 100.2, "persists": True, "readings": 74, "level": 200.0,
         "during": "in pass 1 of 3, there", "failed": [], "moved_after": False}
RESTORE = {"kind": "restore", "failed": ["stepper_x: en_spreadcycle was not put back to 1 (timeout)"], "moved_after": False}


async def estop_in_view(pg, what):
    r = await pg.evaluate("""()=>{const b=document.getElementById('estop');if(!b)return null;const q=b.getBoundingClientRect();
        return [q.width>0&&q.top>=0&&q.bottom<=innerHeight&&q.left>=0&&q.right<=innerWidth&&/EMERGENCY STOP/.test(b.textContent),Math.round(q.top)]}""")
    check("%s: EMERGENCY STOP is in view" % what, bool(r) and r[0], r)


async def new_0441(pg):
    """0.44.1 (interfaces-B): what the analysis now finds, each as the page shows it; and (R4-1) a run stopped on a fault,
    as the plugin leaves it (meta.json with the fault, no results.json) and as analysed."""
    clear_runs()
    made = {}
    order = [("20270111-100000", "asym", {}), ("20270111-110000", "motoronly", {}), ("20270111-120000", "narrow", {}),
             ("20270111-130000", "lowsens", {}), ("20270111-140000", "onepass", {"passes": 1}), ("20270111-145000", "twopass", {"passes": 2}),
             ("20270111-150000", "restorefail", {"fault": RESTORE, "restored": False, "axes": "x"}),
             ("20270111-155000", "stallanalysed", {"fault": STALL, "axes": "x", "analysed": True}),
             ("20270111-160000", "stallfault", {"fault": STALL, "axes": "x"})]
    for rid, name, kw in order:
        kind = {"onepass": "even", "twopass": "tight", "restorefail": "even", "stallfault": "tight", "stallanalysed": "tight"}.get(name, name)
        made[name] = mock_mech_drag.make_run(DATA, rid, kind, **kw)["experimental"]["drag"]
    unanalysed = {"restorefail", "stallfault"}
    lines = await pg.evaluate("ds => Object.fromEntries(Object.entries(ds).map(([k, d]) => [k, dragSub(d)]))",
                              {k: v for k, v in made.items() if k not in unanalysed})
    import re
    S = r"(, \d of \d strokes)?"
    want = {"asym": r"X: a (clear |small )?tight spot at about 15\d mm" + S + " · Y: even",
            # (0.45.0: with the limit of 3 % the average of the two motors finds it too; its sentence names stepper_x)
            "motoronly": r"X: a (clear |small )?tight spot at about 15\d mm( \(stepper_x only\)| on stepper_x)?" + S + " · Y: even",
            "narrow": r"X: a (clear |small )?narrow tight spot at about 20\d mm" + S + " · Y: even",
            "lowsens": r"X: nothing found above \d\d % · Y: even",
            "onepass": r"X: nothing (found|seen) above 12 %(, not confirmed)? · Y: nothing (found|seen) above 12 %(, not confirmed)?",
            "twopass": r"X: seen in 2 passes, not confirmed: a (clear |small )?tight spot at about 1[78]\d mm" + S + " · Y: (seen in 2 passes, not confirmed: even|nothing (found|seen) above \d+(\.\d)? %(, not confirmed)?)",
            "stallanalysed": r"X: possible stall at about 100 mm, home again"}
    wrong = {k: lines.get(k) for k, w in want.items() if not re.match("^" + w + "$", lines.get(k) or "")}
    check("0.44.1 tile: each new kind of result has its one line", not wrong, wrong)
    latest = order[-1][0]
    # R4-1: the latest run stopped on a possible stall and has no results file: the tile names it, not the run before
    await open_tab(pg)
    await pg.wait_for_function("() => !document.querySelector('#mechReports [data-mrep=drag]').disabled", timeout=15000)
    tile = await pg.inner_text(TILE)
    check("stopped run (no results file): the tile is that run's, and says it stopped on a possible stall",
          "Stopped: possible stall, home (G28) first" in tile and "Run " + latest in tile and "even" not in tile, tile)
    await pg.click(TILE)
    await wait_run(pg, latest)
    x = CARD + " [data-drag-axis=x]"
    for rid, name, kw in reversed(order):
        if rid != latest:
            await pg.click('#dragEarlier [data-drag-show="%s"]' % rid)
            await wait_run(pg, rid)
        if name in unanalysed:
            rt = await text(pg, "#dragResult")
            kindsel = "stall" if name == "stallfault" else "restore"
            ft = await pg.inner_text("#dragResult [data-drag-fault=%s]" % kindsel) if await pg.locator("#dragResult [data-drag-fault=%s]" % kindsel).count() else ""
            check("%s (no results file): the red line, no map drawn, said so, never 'Nothing to do' or 'Even'" % name,
                  bool(ft) and await pg.locator(CARD + " [data-drag-axis]").count() == 0 and await pg.locator("#dragResult [data-drag-stopped]").count() == 1
                  and "Nothing to do" not in rt and "Even" not in rt and "No drag map was drawn from this run" in rt, rt[:600])
            if name == "stallfault":
                check("stallfault: possible stall, nothing moved after it, X and Y not homed, home before moving (RDM-07)",
                      "Possible stall on X" in ft and "stepper_x fell to zero at about X = 100 mm" in ft and "in pass 1 of 3, there" in ft
                      and "MotionCal moved nothing after that" in ft and "X and Y are no longer marked as homed: home the printer (G28) before you move or print" in ft, ft)
                await estop_in_view(pg, "stallfault report")
                rows = await pg.evaluate("[...document.querySelectorAll('#dragEarlier [data-drag-run-fault]')].map(e => e.closest('tr').firstChild.textContent)")
                check("earlier results: runs that ended with a fault are marked in the list, analysed or not",
                      any("20270111-150000" in r and "not everything put back" in r for r in rows)
                      and any("20270111-155000" in r and "stopped: possible stall" in r for r in rows), rows)
            else:
                check("restorefail: the red line names what was not put back and says to restart Klipper before moving",
                      "Not everything was put back" in ft and "stepper_x: en_spreadcycle was not put back to 1 (timeout)" in ft
                      and "FIRMWARE_RESTART" in ft and "before you move or print" in ft
                      and rt.count("A driver value could not be put back after the test") == 0, ft)
            await shot(pg, CARD, "d0441_%s.png" % name)
            continue
        tt = await text(pg, x)
        a = made[name]["axes"]["x"]
        pill = await pg.inner_text(x + " .pill")
        cap = await pg.locator(x + " [data-drag-res]").count()
        legend = await pg.inner_text(x + " > .chartbox .legend") if await pg.locator(x + " > .chartbox .legend").count() else ""
        thin = await pg.locator(x + ' > .chartbox path[stroke-width="1.2"]').count()
        check("%s: the resolution line under the chart, as the analysis gives it" % name,
              cap == 1 and a["resolution"]["caption"] in tt, tt[-500:])
        check("%s: each motor's own line on the chart, thin, in the legend, and said under the chart" % name,
              # (0.45.0: two more thin lines, the difference between the motors, where it repeats or is drawn but not judged)
              (thin == 4 or (thin == 6 and "difference between the motors" in legend)) and "stepper_x toward +X" in legend and "stepper_y toward -X" in legend
              and ("The thin lines are each motor on its own (dashed: toward −X)." in tt
                   or "The thin lines are each motor on its own (dashed: toward −X); they are drawn but not judged" in tt), (thin, legend))
        if name == "asym":
            check("asym: a tight spot in both directions, the weaker one named (RDM-03), never 'even'",
                  pill.startswith("Tight spot") and re.search(r"less (while moving )?toward -X", tt) is not None and re.search(r">(clear |small )?tight spot<", await pg.inner_html(x + " > .chartbox")) is not None, tt[:400])
        if name == "motoronly":
            check("motoronly: a spot on stepper_x's own line is found and named, with what the average shows (RDM-02)",
                  pill.startswith("Tight spot") and (("on stepper_x only" in tt and "average of the motors shows only about" in tt
                  and re.search(r">(clear |small )?tight spot \(stepper_x\)<", await pg.inner_html(x + " > .chartbox")) is not None)
                  or "It shows mainly on stepper_x" in tt
                  or ("on stepper_x: the load of stepper_x is about" in tt and "The average of the motors shows about" in tt)), tt[:500])
        if name == "narrow":
            check("narrow: a narrow tight spot with how many strokes show it, marked in the chart (RDM-01)",
                  pill.startswith("Tight spot") and re.search(r"A (clear |small )?narrow tight spot at about X = 20", tt) is not None and "6 of 6 strokes" in tt
                  and re.search(r">(clear |small )?narrow tight spot<", await pg.inner_html(x + " > .chartbox")) is not None, tt[:500])
        if name in ("lowsens", "onepass"):
            check("%s: 'Nothing found' with the limit, not 'Even'; the advice is how to see smaller changes, never 'Nothing to do' (RDM-06)" % name,
                  pill == "Nothing found" and "smaller changes cannot be seen in this run" in tt.lower() and "To see smaller changes" in tt
                  and "Nothing to do" not in tt and "Even" not in pill
                  and ("No repeatable variation above %d %%" % a.get("limit_pct", round(a["threshold"])) in tt if name == "lowsens" else "12 %" in tt and "one pass" in tt), tt[:600])
        if a.get("limit_pct") is not None:
            check("%s: the page shows the limit as the result's text rounds it (limit_pct %s), in the line under the chart and the legend" % (name, a["limit_pct"]),
                  re.search(r"limit for a finding %s %% \(([^()]*, )?a rule of thumb\)" % re.escape(LIMS(a)), tt) is not None and "limit for a finding (%s %%)" % LIMS(a) in legend, (tt[-600:], legend))
        if name == "twopass":
            check("twopass: the thin lines are said to be drawn but not judged", a.get("motor_lines_judged") is not False
                  or "drawn but not judged (that needs 3 passes or more)" in tt, tt[-500:])
            check("twopass: two passes show a tight spot that is not confirmed: its own pill, never 'Tight spot' or 'Even'",
                  pill == "Not confirmed" and "not confirmed" in tt.lower(), (pill, tt[:300]))
        if name == "stallanalysed":
            ft = await pg.inner_text("#dragResult [data-drag-fault=stall]") if await pg.locator("#dragResult [data-drag-fault=stall]").count() else ""
            check("stallanalysed: the red line above the axes, and the axis says it too, with the pill",
                  "Possible stall on X" in ft and pill == "Possible stall" and "while the test ran" in tt
                  and "After it: X and Y are no longer marked as homed." in tt
                  and await pg.evaluate("()=>{const f=document.querySelector('#dragResult [data-drag-fault]'),h=document.querySelector('#dragResult [data-drag-axis]');return !!f&&!!h&&f.getBoundingClientRect().top<h.getBoundingClientRect().top}"), (ft, tt[:400]))
        await clean(pg, name)
        await shot(pg, CARD, "d0441_%s.png" % name)
    # R4-6: a stall that fell to near zero is said so in the red line and on the chart's mark
    low = await pg.evaluate("""()=>{const d={fault:Object.assign({},%s,{low:true,axis:'x'}),axes:{}};const h=document.createElement('div');h.innerHTML=dragFaultHtml(d);
        const e={fault:{kind:'stall',axis:'<b>x</b>'},axes:{}};const g=document.createElement('div');g.innerHTML=dragFaultHtml(e);
        const w={fault:{kind:'stall',axis:'x',motor:'stepper_x',whole:true,at:null},axes:{}};const k=document.createElement('div');k.innerHTML=dragFaultHtml(w);
        const lp=[dragLimit({limit_pct:12,threshold:12.6}),dragLimit({threshold:12.6}),dragShort({axes:{x:{verdict:'nothing_found',limit_pct:12,threshold:11.5,confirmed:false}}},'x')];
        return [h.textContent,g.querySelectorAll('b b').length,g.textContent,k.textContent,lp]}""" % json.dumps(STALL))
    check("fault line: a near-zero stall says 'fell to near zero'; the axis name is escaped (R4-6, R4-7)",
          "fell to near zero (under 15 % of its usual reading)" in low[0] and "fell to zero" not in low[0] and low[1] == 0 and "<B>X</B>" in low[2], low)
    check("fault line: a whole-stroke stall says so and names no place; limit_pct is used before the rounded threshold",
          "fell to zero for the whole stroke" in low[3] and "at about" not in low[3]
          # (0.45.0: dragLimit gives the text as printed: one decimal under 10 % for a result of 0.45.0)
          and low[4] == ["12", "13", "nothing seen above 12 %, not confirmed"], low[3:])
    # R4-9: the dialog says where the strokes run, and that one was kept shorter
    st = await pg.evaluate("""()=>{const i={axes:{x:{ok:true,lo:10,hi:290},y:{ok:true,lo:60,hi:340,shortened:{by_mm:100,full:[10,390],axis:'X'}}}};
        const d=document.createElement('div');d.innerHTML=dragStrokeText(i);return d.textContent}""")
    check("dialog: the strokes are named, a shortened one with how much and why (R4-9)",
          "X from 10 to 290 mm; Y from 60 to 340 mm (100 mm shorter than the travel allows, 10 to 390 mm)" in st and "kept shorter" in st, st)
    await open_tab(pg)
    await open_dialog(pg)
    d = await pg.inner_text("#confirm")
    check("dialog: no 'nearly its whole travel'; the strokes of this printer are named",
          "nearly its whole travel" not in d and "most of its travel" in d and "The strokes: X from" in d, d[:500])
    await pg.keyboard.press("Escape")
    # the report with a fault, at phone width: the emergency stop and the red line in view, nothing wider than the screen
    await pg.set_viewport_size({"width": 390, "height": 844})
    await open_tab(pg, latest)
    wide = await pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    check("phone: the report with a fault does not scroll sideways", wide <= 1, wide)
    await estop_in_view(pg, "phone, stallfault report")
    await shot(pg, "#t-mech", "d0441_phone_stall.png")
    await pg.set_viewport_size({"width": 1300, "height": 950})


asyncio.run(main())
