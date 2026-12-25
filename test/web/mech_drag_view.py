"""The rail drag map card on the Mechanics tab (0.43.0).

Usage: mech_drag_view.py PORT DATA_DIR [none|half]

Normal (mock printer: CoreXY, both motors on TMC2209 in SpreadCycle with
CoolStep set, TMC Autotune on one of them):
  the card: what it is for, the short instructions, the table of motors
  (driver, what is read, what is switched while it measures); its help (what
  it does, how it measures, how to read it, how sure it is, what to do next);
  the setup dialog (axis, speed, passes, each with its own help; a speed or a
  number of passes the command would refuse keeps Start greyed out with the
  reason; a speed too low for the reading is said; Cancel is in focus and
  sends nothing); the command that is sent; the result (the verdict as a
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
GO = "#dragGo"
# older to newer; the newest is the one the card opens with
RUNS = [("20270110-100000", "even"), ("20270110-110000", "rises"), ("20270110-120000", "oneway"),
        ("20270110-130000", "dirs"), ("20270110-140000", "unsure"), ("20270110-150000", "nomap"),
        ("20270110-160000", "belt"), ("20270110-170000", "tight")]
PILL = {"even": "Even", "rises": "Rises toward one end", "oneway": "Higher one way",
        "dirs": "Directions differ", "unsure": "No verdict", "nomap": "No map",
        "belt": "Tight spot", "tight": "Tight spot"}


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
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector(GO, timeout=20000)
    await pg.wait_for_function("() => !!mechInfo", timeout=15000)
    if run:
        await wait_run(pg, run)
    await pg.wait_for_timeout(200)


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
    t = await text(pg)
    check("none: Start is greyed out", await pg.is_disabled(GO))
    check("none: the card says why (the drivers have no load reading)",
          "no StallGuard" in await pg.inner_text("#dragWhy") and "TMC2208, TMC2224 and TMC2225" in t, t[:400])
    rows = await pg.locator("#dragAxes tr").count()
    check("none: the table still lists the motors, each with the reason", rows == 5 and t.count("none: the TMC2208") == 4, rows)
    check("none: no result and no chart", await pg.locator(CARD + " svg[role=img]").count() == 0
          and "No drag map has been made yet" in t)
    await clean(pg, "none")
    await shot(pg, CARD, "none.png")


async def half(pg):
    """MOCK_DRAG=half: X can be measured (TMC5160, switched to SpreadCycle), Y cannot."""
    await open_tab(pg)
    t = await pg.inner_text("#dragAxes")
    check("half: X on a TMC5160 is read in SpreadCycle and switched for it",
          "TMC5160/2160" in t and "sg_result (SpreadCycle)" in t and "switched to SpreadCycle while it measures, then back" in t, t)
    check("half: Y is marked as having no map, with the reason", "(no map)" in t and "no StallGuard" in t, t)
    check("half: Start is offered", not await pg.is_disabled(GO))
    await open_dialog(pg)
    opts = await pg.evaluate("[...document.querySelectorAll('#dragAxis option')].map(o => o.textContent)")
    check("half: only X is offered in the dialog", opts == ["X only"], opts)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(800)
    s = sent()
    check("half: the command asks for X only", s and s[-1] == "MOTIONCAL_TEST_DRAG AXIS=X PASSES=3 CONFIRM=1", s)
    # a run in which the test had to shift SGT to get a reading at all
    clear_runs()
    mock_mech_drag.make_run(DATA, "20270110-180000", "tight", axes="xy", sgt=(0, 4))
    await open_tab(pg, "20270110-180000")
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
    # ---- the card before any run ----------------------------------------
    await open_tab(pg)
    t = await text(pg)
    check("the tab is in the menu and the card is the first on it",
          await pg.evaluate("document.querySelector('#t-mech .card').id") == "mech_drag")
    check("card: what it is for, in plain words",
          "how hard the motors work along the travel of X and of Y" in t and "tight spot" in t, t[:300])
    check("card: short instructions (home, clear the bed, what moves, what is put back)",
          "Before you start:" in t and "home the printer, clear the bed" in t and "put back when it ends" in t)
    rows = await pg.evaluate("[...document.querySelectorAll('#dragAxes tr')].map(r => [...r.children].map(c => c.textContent.trim()))")
    check("card: the table lists both motors for X and for Y with driver and reading",
          len(rows) == 5 and rows[0] == ["Axis", "Motor", "Driver", "Load reading", "During the test"]
          and rows[1][:4] == ["X", "stepper_x", "TMC2209/2226", "SG_RESULT (StealthChop)"]
          and rows[4][:4] == ["", "stepper_y", "TMC2209/2226", "SG_RESULT (StealthChop)"], rows)
    check("card: what is switched while it measures is said per motor",
          all("switched to StealthChop while it measures, then back" in r[4] and "CoolStep off" in r[4] for r in rows[1:]), rows[1])
    check("card: no result yet is said", "No drag map has been made yet" in t)
    check("card: Start is offered", not await pg.is_disabled(GO) and (await pg.inner_text(GO)).startswith("Start"))
    await clean(pg, "empty card")

    # ---- help -------------------------------------------------------------
    check("the card has an ⓘ", await pg.locator(CARD + " > h2 .hbtn").count() == 1)
    await pg.click(CARD + " > h2 .hbtn")
    await pg.wait_for_timeout(250)
    box = pg.locator('.helpbox[data-helpbox="mech_drag"]')
    h = await box.inner_text() if await box.count() == 1 else ""
    need = ["What it is for.", "How it measures.", "The load reading", "Drivers.", "How to read the result.",
            "How sure it is.", "What to do next.", "Safety.", "StallGuard", "rules of thumb",
            "goes down when the motor works harder", "compare only runs made the same way",
            "a rail that is only a little dry may not", "MOTIONCAL_TEST_DRAG", "SGT setting",
            "where the driver sees a stall",
            # every driver value the test can change for its own run is named
            "What the test changes in a driver for its own run.", "TPWMTHRS", "CoolStep (the driver's semin value)",
            "TCOOLTHRS", "SGT, on the same drivers", "also when it fails or is stopped",
            "Nothing is written to printer.cfg"]
    check("help: what it does, how it measures, how to read it, how sure it is, what to do next",
          all(n in h for n in need), [n for n in need if n not in h])
    check("help: says nothing it should not", not any(w in h for w in ("undefined", "experimental", "real printer")), h[:200])
    await shot(pg, CARD, "help.png")
    await pg.click(CARD + " > h2 .hbtn")

    # ---- the setup dialog --------------------------------------------------
    await open_dialog(pg)
    d = await pg.inner_text("#confirm")
    check("dialog: title, what will happen, the warning, the emergency stop",
          "Rail drag map" in d and "there and back" in d and "The toolhead travels from one end of the axis to the other" in d
          and "EMERGENCY STOP" in d and "Stop after this pass" in d, d[:300])
    check("dialog: opens with Cancel in focus",
          await pg.evaluate("document.activeElement && document.activeElement.id") == "cfNo")
    vals = await pg.evaluate("""() => ({axis: [...document.querySelectorAll('#dragAxis option')].map(o => o.value + ':' + o.textContent),
        pick: document.getElementById('dragAxis').value, speed: document.getElementById('dragSpeed').value,
        hint: document.getElementById('dragSpeed').placeholder, passes: document.getElementById('dragPasses').value})""")
    check("dialog: axis X and Y / X / Y, speed empty with the printer's default shown, 3 passes",
          vals == {"axis": ["XY:X and Y", "X:X only", "Y:Y only"], "pick": "XY", "speed": "", "hint": "60", "passes": "3"}, vals)
    st = await dialog_state(pg)
    check("dialog: with the defaults Start is offered and the time is said", st["yes"] and "About" in st["why"], st)
    for key, word in (("md_axis", "does X first, then Y"), ("md_speed", "1.5 motor turns per second"),
                      ("md_passes", "first look")):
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
    await pg.wait_for_timeout(120)
    await pg.click("#cfYes")
    await pg.wait_for_timeout(1000)
    s = sent()
    # (the mock writes the run at once and reports no test as finished, which
    # is what makes the page look again by itself: so the tab is opened anew)
    new = sorted(n for n in os.listdir(os.path.join(DATA, "runs")) if n.startswith("20270201-"))
    await open_tab(pg, new[-1] if new else "none")
    check("start: one command with the chosen options and the confirmation",
          s == ["MOTIONCAL_TEST_DRAG AXIS=X PASSES=2 SPEED=80 CONFIRM=1"], s)
    t = await text(pg, "#dragResult")
    check("start: the result of the new run is shown (X only, 80 mm/s, 2 passes)",
          "Latest result" in t and "X axis" in t and "Y axis" not in t and "80 mm/s, 2 passes" in t, t[:300])
    await open_dialog(pg)
    kept = await pg.evaluate("[document.getElementById('dragAxis').value, document.getElementById('dragSpeed').value, document.getElementById('dragPasses').value]")
    check("start: the dialog remembers the last choice", kept == ["X", "80", "2"], kept)
    await pg.keyboard.press("Escape")

    # ---- every kind of result --------------------------------------------
    clear_runs()
    made = {}
    for rid, kind in RUNS:
        made[kind] = mock_mech_drag.make_run(DATA, rid, kind)["experimental"]["drag"]
    mock_mech_drag.make_run(DATA, "20270110-090000", "even", axes="x", restored=False, tag="cold")
    await open_tab(pg, RUNS[-1][0])
    x = CARD + " [data-drag-axis=x]"
    y = CARD + " [data-drag-axis=y]"
    t = await text(pg, x)
    res = made["tight"]["axes"]["x"]
    check("tight spot: the pill and the sentence with the place, the passes and both directions",
          (await pg.inner_text(x + " .pill")) == "Tight spot" and res["text"][0] in t
          and "X = 18" in t and "in all 3 passes and in both directions" in t, t[:300])
    svg = await pg.inner_html(x + " .chartbox")
    legend = await pg.inner_text(x + " .chartbox .legend")
    check("tight spot: the chart has one line per direction, the limit, and the spot marked",
          "moving toward +X" in legend and "moving toward -X" in legend and "limit for a finding" in legend
          and ">tight spot<" in svg and svg.count("<path") >= 3 and "X position (mm)" in svg, legend)
    check("tight spot: up means harder is said, with speed, passes, scatter and the limit as a rule of thumb",
          "Up means the motors work harder" in t and "60 mm/s, 3 passes" in t and "scatter between passes" in t
          and "limit for a finding 8 % (a rule of thumb)" in t, t[-400:])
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
          and "(usual reading − reading) ÷ usual reading" in dt, dt[:400])
    check("each motor: a chart with a line per motor and direction",
          await pg.locator(x + " details svg[role=img]").count() == 1
          and "stepper_y, toward -X" in await pg.inner_text(x + " details .legend"))
    foot = await text(pg, "#dragResult")
    check("result: the limits of the method are said under it",
          "a slightly dry rail may not" in foot and "compare only runs made the same way" in foot)
    await clean(pg, "tight spot")
    await shot(pg, CARD, "tight.png")

    rows = await pg.evaluate("[...document.querySelectorAll('#dragEarlier tr')].map(r => [...r.children].map(c => c.textContent.trim()))")
    check("earlier results: every other run with its lines for X and Y, newest first",
          len(rows) == len(RUNS) + 1 and rows[1][0] == RUNS[-2][0]
          and rows[1][1] == made["belt"]["axes"]["x"]["headline"] and rows[1][2] == made["belt"]["axes"]["y"]["headline"]
          and rows[-1][0].startswith("20270110-090000") and "tag cold" in rows[-1][0] and rows[-1][2] == "–", rows[:2] + rows[-1:])

    words = {"even": "The load is even along X", "rises": "rises toward the high end of Y",
             "oneway": "only while moving toward -X", "dirs": "The two directions differ",
             "unsure": "The passes do not agree", "nomap": "No drag map for X", "belt": "mainly on stepper_x"}
    for rid, kind in RUNS[:-1]:
        await pg.click('#dragEarlier [data-drag-show="%s"]' % rid)
        await wait_run(pg, rid)
        ax = "y" if kind == "rises" else "x"
        sel = CARD + " [data-drag-axis=%s]" % ax
        tt = await text(pg, sel)
        charts = await pg.locator(sel + " > .chartbox").count()
        check("%s: shown as an earlier result with its pill, its sentence and %s" % (
            kind, "no chart" if kind == "nomap" else "its chart"),
            "An earlier result" in await text(pg, "#dragResult") and (await pg.inner_text(sel + " .pill")) == PILL[kind]
            and words[kind] in tt and charts == (0 if kind == "nomap" else 1), tt[:300])
        if kind == "oneway":
            check("oneway: the place is marked and the advice is about something that pushes one way",
                  ">one way only<" in await pg.inner_html(sel + " .chartbox") and "cable chain" in tt)
        if kind == "unsure":
            check("unsure: no finding is claimed and the advice is how to get a steadier run",
                  "no verdict" in tt and "Run the test again" in tt and "tight spot" not in tt.lower(), tt[:300])
        if kind == "nomap":
            check("nomap: the reason is the driver's reading, in words, said once for both motors",
                  "stepper_x and stepper_y: the reading sits at zero for much of the travel" in tt
                  and tt.count("sits at zero") == 1 and "A higher speed usually lifts the reading" in tt, tt)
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

    # ---- History ----------------------------------------------------------
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_timeout(1500)
    ht = await pg.inner_text("#t-history")
    check("History: the run is listed with its drag lines", RUNS[-1][0] in ht and "Rail drag X: a tight spot" in ht, ht[:300])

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
    check("no sideways scrolling of the page at 390 px", wide <= 1, wide)
    await open_dialog(pg)
    box = await pg.evaluate("(() => { const r = document.getElementById('confirm').getBoundingClientRect(); return [r.left, r.right, innerWidth] })()")
    check("phone: the dialog fits the screen", box[0] >= 0 and box[1] <= box[2] + 1, box)
    await shot(pg, "#confirm", "phone_dialog.png")
    await pg.keyboard.press("Escape")
    await pg.set_viewport_size({"width": 1300, "height": 950})


asyncio.run(main())
