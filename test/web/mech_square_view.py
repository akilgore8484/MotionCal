"""Mechanics tab: skew and size from one printed square (0.43.0).

Usage: mech_square_view.py PORT DATA_DIR [nosection|loaded]

0.43.1: the tab is laid out like the Overview. "Run a mechanics check" has
the button "Skew and size", which opens the print file dialog; "Reports" has
the tile with the latest result in one line; the tile opens the report page
(state line, steps, the form, the result, Use…, earlier measurements). The
form survives a redraw of the tab, and the report opens when the file is
written.

Normal (mock printer: a 350 mm CoreXY with PRINT_START and PRINT_END macros,
a [skew_correction] section, no skew in force):
  the card: its help (what it does, how it measures, how to read the result,
  what to do next, Klipper's caveat about the bed edges), Klipper's skew as
  it is now, the six numbered steps, the drawing of the piece;
  the print file dialog (help on every option, a preset the extruder cannot
  reach greyed out, the start and end lines with the tick that is asked for
  once, what the printer refuses said in the dialog, the file in the G-code
  folder with its begin and end lines, the command that was sent);
  the form (help on every field, what keeps "Work it out" greyed out, numbers
  the printer refuses with the reason and the numbers left in the form);
  the result (pill, size of the skew and its direction, how sure it is, the
  sizes with their verdict, nothing changed);
  Use… (the profile name and its help, a name Klipper would not take, what
  will be sent, the waiting list, put everything back, save and the restart
  after which Klipper runs without skew until the start G-code loads the
  profile: the line is on the card);
  earlier measurements; a result within what calipers can show; widths typed
  for one axis only (not compared); a check print (the tick in the dialog,
  the warning when the start lines load no skew profile and the button that
  adds the line, the result marked, Use… not offered); a print that was
  broken off by a stop or a restart;
  every theme; phone width; no script errors.
"nosection" (MOCK_SQUARE=nosection): printer.cfg has no [skew_correction]:
  the card says exactly what to add, measuring works, Use… is greyed out
  with the reason.
"loaded" (MOCK_SQUARE=loaded): a stored profile that PRINT_START loads is in
  force: the card shows it, Use… offers that name and says the stored
  profile is replaced, and the card says the macro already has the line.

Nothing on the mock is worked out by hand: its commands are MotionCal's own
(test/web/mock_mech_square.py).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_mech_square as mms                    # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
MODE = sys.argv[3] if len(sys.argv) > 3 else ""
SHOTS = os.environ.get("MC_SHOTS", "/tmp/mech_square_shots")
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
FAILS = []
CARD = "#mech_square"
GCODES = os.path.join(os.path.dirname(os.path.dirname(DATA.rstrip("/"))), "gcodes") if DATA else None


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:700]))
    if not ok:
        FAILS.append(name)


def mock(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path),
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def sent(prefix):
    return [s for s in mock("/mock/applied")["scripts"] if s.startswith(prefix)]


def info():
    r = mock("/printer/motioncal/mech_info", {})
    return (r.get("result") or r)["square"]


BUTTON = "#mechActs button[data-mech=square]"
TILE = "#mechReports button[data-mrep=square]"


async def open_tab(pg, report=True):
    """Load the page and open the Mechanics tab; with report, also the
    skew and size report (its tile is always there to click)."""
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector(TILE, timeout=20000)
    await pg.wait_for_function("() => !!mechInfo", timeout=15000)
    await pg.wait_for_timeout(300)
    if report:
        await open_report(pg)


async def open_report(pg):
    if not await pg.locator("#sqGo").count():
        await pg.click(TILE)
    await pg.wait_for_selector("#sqGo", timeout=20000)
    await pg.wait_for_timeout(300)


async def open_file(pg):
    """The file dialog: from "Run a mechanics check", so back out of an
    open report first."""
    if await pg.locator("#mechBack").count() and await pg.locator("#mechBack").is_visible():
        await pg.click("#mechBack")
    await pg.wait_for_selector(BUTTON + ":not([disabled])", state="visible", timeout=10000)
    await pg.click(BUTTON)
    await pg.wait_for_selector("#sqDlg[open]")


async def text(pg, sel):
    loc = pg.locator(sel)
    return (await loc.first.inner_text()) if await loc.count() else ""


async def fill(pg, **kw):
    for k in ("ac", "bd", "ad", "ox", "ix", "oy", "iy"):
        if k in kw:
            if k in ("ox", "ix", "oy", "iy"):
                await pg.evaluate("() => { document.querySelector('#mech_square details.mech-square-more').open = true }")
            await pg.fill(CARD + " [data-sq-f=%s]" % k, kw[k])
    await pg.wait_for_timeout(100)


async def work_out(pg, expect):
    """Press "Work it out" and wait for the result card or the refusal."""
    before = len(sent("MOTIONCAL_SQUARE_MEASURE"))
    await pg.click("#sqGo")
    sel = CARD + (" [data-sq-res]" if expect == "ok" else " [data-sq-err]")
    for _ in range(60):
        await pg.wait_for_timeout(200)
        if len(sent("MOTIONCAL_SQUARE_MEASURE")) > before and await pg.locator(sel).count() \
                and not await pg.evaluate("() => !!sqBusy"):
            break
    await pg.wait_for_timeout(300)


async def write_file(pg, tick=True, check_print=False, **fields):
    await open_file(pg)
    for k, v in fields.items():
        await pg.fill("#sqDlg [data-sq-o=%s]" % k, v)
    if tick and await pg.locator("#sqOkRow").is_visible():
        await pg.check("#sqOk")
    if check_print:
        await pg.check("#sqChk")
    await pg.click("#sqWrite")


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    mms.set_mode(DATA, None)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)
        await open_tab(pg, report=bool(MODE))

        if MODE == "nosection":
            now = await text(pg, CARD + " [data-sq-now]")
            check("nosection: the card says the section is missing and exactly what to add",
                  "printer.cfg has no [skew_correction] section" in now
                  and "add a line that says exactly [skew_correction]" in now
                  and "MotionCal does not edit printer.cfg itself" in now and "Measuring works without it" in now, now)
            await fill(pg, ac="130.30", bd="129.90", ad="99.80")
            await work_out(pg, "ok")
            check("nosection: measuring works", "0.31 mm" in await text(pg, CARD + " [data-sq-big]"))
            check("nosection: Use… is greyed out with the reason",
                  await pg.is_disabled(CARD + " [data-sq-use]")
                  and "Greyed out: printer.cfg has no [skew_correction] section" in await text(pg, CARD + " [data-sq-res]"),
                  await text(pg, CARD + " [data-sq-res]"))
            check("nosection: no start G-code line is offered", await pg.locator(CARD + " [data-sq-line]").count() == 0)
            await pg.screenshot(path=os.path.join(SHOTS, "nosection.png"), full_page=True)
            check("nosection: no script errors", errs == [], errs)
            await b.close()
            print("mech_square_view nosection: %d failed: %s" % (len(FAILS), FAILS) if FAILS else "mech_square_view nosection: all passed")
            return 1 if FAILS else 0

        if MODE == "loaded":
            now = await text(pg, CARD + " [data-sq-now]")
            check("loaded: the card shows the skew in force and its profile",
                  "Skew correction is on now" in now and "0.25°" in now and "profile my_skew" in now
                  and "Stored profile: my_skew" in now, now)
            await fill(pg, ac="130.30", bd="129.90", ad="99.80")
            await work_out(pg, "ok")
            line = await text(pg, CARD + " [data-sq-line]")
            check("loaded: the line names the profile the macro loads, and says the macro has it",
                  "SKEW_PROFILE LOAD=my_skew" in line and "Your macro PRINT_START already has this line" in line, line)
            await open_file(pg)
            await pg.check("#sqChk")
            await pg.wait_for_timeout(150)
            check("loaded: a check print gets no warning, PRINT_START loads the profile",
                  not await pg.locator("#sqChkWarn").is_visible()
                  and "with skew correction left on" in await text(pg, "#sqLines"), await text(pg, "#sqLines"))
            await pg.click("#sqCancel")
            await open_report(pg)
            await pg.click(CARD + " [data-sq-use]")
            await pg.wait_for_selector("#xsDlg[open]")
            check("loaded: Use… offers that name", await pg.input_value("#xsSqProf") == "my_skew")
            body = await text(pg, "#xsBody")
            check("loaded: it says what is in force and that the stored profile is replaced",
                  "Skew correction now: on, +0.25°" in body and "The stored profile my_skew is replaced" in body, body)
            await pg.click("#xsApply")
            await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=10000)
            await pg.wait_for_function("() => { const e = document.querySelector('#mech_square [data-sq-now]'); return e && /0\\.18°/.test(e.textContent) }", timeout=10000)
            check("loaded: the new skew is in force under the same name",
                  abs(info()["skew"]["profiles"]["my_skew"]["deg"] - 0.1762) < 0.001, info()["skew"])
            await pg.click("#pendDiscard")
            await pg.wait_for_function("() => { const e = document.querySelector('#mech_square [data-sq-now]'); return e && /0\\.25°/.test(e.textContent) }", timeout=10000)
            s = info()["skew"]
            check("loaded: put everything back restores the stored profile and the skew in force",
                  abs(s["profiles"]["my_skew"]["xy"] - mms.OLD) < 1e-8 and abs(s["factors"]["xy"] - mms.OLD) < 1e-8, s)
            await pg.screenshot(path=os.path.join(SHOTS, "loaded.png"), full_page=True)
            check("loaded: no script errors", errs == [], errs)
            await b.close()
            print("mech_square_view loaded: %d failed: %s" % (len(FAILS), FAILS) if FAILS else "mech_square_view loaded: all passed")
            return 1 if FAILS else 0

        # ---- the tab (0.43.1): a button that starts, a tile that reports -----
        btn = await pg.evaluate("s => [...document.querySelectorAll(s + ' span')].map(e => e.textContent)", BUTTON)
        check("Run a mechanics check has the button, with one line under its name",
              btn == ["Skew and size", "Write the print file for the test square (about 16 minutes to print)."]
              and not await pg.is_disabled(BUTTON), btn)
        tile = await pg.evaluate("s => [...document.querySelectorAll(s + ' span')].map(e => e.textContent)", TILE)
        check("Reports has the tile; without a result it says what gives one, and it can be opened",
              tile == ["Skew and size", "Print the square, then type your numbers in here."]
              and not await pg.is_disabled(TILE), tile)
        check("the Status card and the camera are on the tab",
              await pg.locator("#t-mech #mechTop").count() == 1 and await pg.locator("#t-mech #mechTop .card").count() >= 1)
        await open_report(pg)
        check("the tile opens the report, alone, under a way back",
              await pg.locator(CARD).is_visible() and await pg.locator("#mechBack").is_visible()
              and not await pg.locator("#mechActs").is_visible() and not await pg.locator(TILE).count())
        check("no Start or Write button on the report page",
              await pg.locator(CARD + " [data-sq-file]").count() == 0
              and "The file is written from Run a mechanics check, with the button Skew and size" in await text(pg, CARD + " [data-sq-step='1']")
              and "No file has been written yet." in await text(pg, CARD + " [data-sq-noplan]"),
              await text(pg, CARD + " [data-sq-step='1']"))

        # ---- the report page ---------------------------------------------------
        check("the card is on the Mechanics tab", await pg.locator(CARD).is_visible()
              and "Skew and size" in await text(pg, CARD + " > h2"))
        check("the card has an ⓘ", await pg.locator(CARD + " > h2 .hbtn").count() == 1)
        await pg.click(CARD + " > h2 .hbtn")
        await pg.wait_for_timeout(200)
        h = await text(pg, CARD + ' .helpbox[data-helpbox="mech_square"]')
        check("its help says what it does, how it measures, how to read the result and what to do next",
              all(w in h for w in ("What it does.", "How it measures.", "How to read the result.", "What to do next.",
                                   "What it cannot show.", "keep parts away from the edges of the bed",
                                   "SKEW_PROFILE LOAD=", "[skew_correction]", "shrinkage compensation",
                                   "advises against trimming rotation_distance", "Check print")), h[:300])
        check("the help calls nothing unproven", not any(w in h.lower() for w in ("real printer", "simulat", "experimental")))
        await pg.click(CARD + " > h2 .hbtn")
        body = await text(pg, "#mechBody_square")
        check("short instructions on the card itself: six numbered steps",
              await pg.locator(CARD + " ol.mech-square-steps > li").count() == 6
              and all(w in body for w in ("Write the print file.", "Print it.", "Let it cool on the bed.",
                                          "Measure it with calipers.", "Type the numbers in.",
                                          "Read the result, and use the skew if you want.")), body[:300])
        check("Klipper's skew as it is now", "Skew correction is off now." in await text(pg, CARD + " [data-sq-now=off]"))
        svg = pg.locator(CARD + " svg.mech-square-svg")
        label = await svg.get_attribute("aria-label") or ""
        marks = await pg.evaluate("() => [...document.querySelectorAll('#mech_square svg.mech-square-svg text')].map(t => t.textContent.trim())")
        check("the drawing shows the corners and what to measure",
              await svg.is_visible() and "Diagonal AC runs from the front left corner to the back right corner" in label
              and all(m in marks for m in ("A", "B", "C", "D", "AC", "BD", "AD", "outer X", "inner X", "outer Y", "inner Y")), marks)
        dashes = await pg.evaluate("() => document.querySelectorAll('#mech_square svg .dash rect').length")
        check("the drawing has the corner dashes (1 + 2 + 3 + 4)", dashes == 10, dashes)
        check("the perfect lengths are named", "AC and BD 130.11 mm" in body and "the inner widths 90.14 mm" in body, body[-600:])
        check("no result yet", "No measurement yet" in await text(pg, CARD + " [data-sq-none]"))
        await pg.screenshot(path=os.path.join(SHOTS, "card.png"), full_page=True)

        # ---- the form ------------------------------------------------------
        check("Work it out is greyed out while the form is empty", await pg.is_disabled("#sqGo"))
        await pg.evaluate("() => { document.querySelector('#mech_square details.mech-square-more').open = true }")
        keys = ("ac", "bd", "ad", "ox", "ix", "oy", "iy")
        opened = []
        for k in keys:
            await pg.click(CARD + ' [data-fld="sq_%s"] .hbtn' % k)
            await pg.wait_for_timeout(80)
            opened.append(len(await text(pg, CARD + ' .fhelp[data-fhelp="sq_%s"]' % k)))
        check("every field has an ⓘ that says how to measure it", all(n > 80 for n in opened), opened)
        for k in keys:
            await pg.click(CARD + ' [data-fld="sq_%s"] .hbtn' % k)
        await fill(pg, ac="130.30")
        check("it says what is still missing", await pg.is_disabled("#sqGo")
              and await text(pg, "#sqGoWhy") == "Still missing: BD, AD.", await text(pg, "#sqGoWhy"))
        # the tab is drawn again while somebody types (the frame does that whenever the printer reports something new)
        await pg.click(CARD + ' [data-fld="sq_bd"] .hbtn')
        await pg.click(CARD + " [data-sq-f=bd]")
        await pg.keyboard.type("12")
        await pg.evaluate("() => renderMech()")
        await pg.wait_for_timeout(700)
        await pg.keyboard.type("9.9")
        kept = await pg.evaluate("""() => ({ac: document.querySelector('#mech_square [data-sq-f=ac]').value,
            bd: document.querySelector('#mech_square [data-sq-f=bd]').value,
            focus: (document.activeElement.dataset || {}).sqF || '',
            help: !!document.querySelector('#mech_square .fhelp[data-fhelp="sq_bd"]'),
            more: document.querySelector('#mech_square details.mech-square-more').open})""")
        check("a redraw of the tab leaves the form as it is: the numbers, the cursor, an open help text, the opened sizes",
              kept == {"ac": "130.30", "bd": "129.9", "focus": "bd", "help": True, "more": True}, kept)
        await pg.click(CARD + ' [data-fld="sq_bd"] .hbtn')
        await fill(pg, bd="about 130", ad="99.80")
        check("it refuses what is not a number", await pg.is_disabled("#sqGo")
              and "Type plain numbers in millimetres" in await text(pg, "#sqGoWhy") and "(BD)" in await text(pg, "#sqGoWhy"),
              await text(pg, "#sqGoWhy"))
        await fill(pg, ac="141.3", bd="129,90")
        check("a comma is taken as a decimal point; the button is ready", not await pg.is_disabled("#sqGo"))
        await work_out(pg, "bad")
        err = await text(pg, CARD + " [data-sq-err]")
        check("numbers the printer refuses are said with the reason",
              "Not taken." in err and "Diagonal AC: 141.3 mm does not fit this piece" in err
              and "measure between the flat faces of the two cut corners" in err, err)
        check("the typed numbers stay in the form", await pg.input_value(CARD + " [data-sq-f=ac]") == "141.3"
              and await pg.input_value(CARD + " [data-sq-f=ad]") == "99.80")
        check("still no result", await pg.locator(CARD + " [data-sq-res]").count() == 0)
        m = sent("MOTIONCAL_SQUARE_MEASURE")
        check("the command carries the numbers with decimal points",
              len(m) == 1 and " AC=141.3 " in m[0] and " BD=129.90 " in m[0] and " AD=99.80" in m[0] and "CONFIRM" not in m[0], m)

        # ---- the result ----------------------------------------------------
        await fill(pg, ac="130.30", bd="129.90")
        await work_out(pg, "ok")
        res = await text(pg, CARD + " [data-sq-res]")
        check("the refusal is gone once a result is there", await pg.locator(CARD + " [data-sq-err]").count() == 0)
        check("the result: a pill in words, the size of the skew, its direction",
              await text(pg, CARD + " [data-sq-pill]") == "Out of square"
              and "0.31 mm over 100 mm" in await text(pg, CARD + " [data-sq-big]")
              and "0.18°" in await text(pg, CARD + " [data-sq-big]") and "toward +X" in await text(pg, CARD + " [data-sq-big]"),
              await text(pg, CARD + " [data-sq-big]"))
        check("the result in a sentence, and how sure it is",
              "X and Y are 0.176 degrees off square" in await text(pg, CARD + " [data-sq-text]")
              and "good to about 0.054 mm over 100 mm" in await text(pg, CARD + " [data-sq-sure]"), res)
        check("what was typed is shown with the result", "AC 130.30, BD 129.90, AD 99.80 mm" in res, res)
        check("without widths it says there is no size result", "No widths were typed" in await text(pg, CARD + " [data-sq-nosize]"))
        line = await text(pg, CARD + " [data-sq-line]")
        check("the card gives the exact line for the start G-code and says it plainly",
              "Klipper does not load a stored skew by itself." in line and "SKEW_PROFILE LOAD=motioncal" in line
              and "as the last line of your start G-code or PRINT_START, after homing, gantry levelling and mesh probing" in line
              and "No macro in your printer.cfg loads a skew profile" in line, line)
        check("on a CoreXY the result points at the belts first",
              "unequal belt tension is the usual cause of skew" in await text(pg, CARD + " [data-sq-belts]")
              and "the Belts tab compares the two belts" in await text(pg, CARD + " [data-sq-belts]"),
              await text(pg, CARD + " [data-sq-belts]"))
        check("the card says that the print's acceleration is held",
              "at most 3000 mm/s² of acceleration" in await text(pg, CARD + " [data-sq-step='2']")
              and "your limit is put back afterwards" in await text(pg, CARD + " [data-sq-step='2']"))
        check("Klipper's caveat about the bed edges is on the card",
              "With skew correction on, keep parts away from the edges of the bed" in line and "SET_SKEW CLEAR=1" in line, line)

        await fill(pg, ox="99.75", ix="89.95", iy="89.90")
        await work_out(pg, "ok")
        await pg.wait_for_selector(CARD + " [data-sq-size=x]", timeout=8000)
        sx, sy = await text(pg, CARD + " [data-sq-size=x]"), await text(pg, CARD + " [data-sq-size=y]")
        verdict = pg.locator(CARD + " [data-sq-verdict]")
        check("sizes: per axis in percent and in mm over 100 mm, and what they came from",
              "−0.23 %" in sx and "−0.23 mm over 100 mm" in sx and "the outer and the inner width" in sx and "−0.23 %" in sy, (sx, sy))
        check("sizes: equal and small is shrinkage, for the slicer",
              await verdict.get_attribute("data-sq-verdict") == "shrink"
              and "shrinkage compensation of your slicer" in await verdict.inner_text(), await verdict.inner_text())
        res = await text(pg, CARD + " [data-sq-res]")
        check("sizes: nothing is changed, and Klipper's advice is passed on",
              "Nothing was changed." in res and "advises against trimming rotation_distance" in res, res)
        await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "result.png"))

        # ---- the tile's line, and the form after a look at the other reports --
        await pg.click("#mechBack")
        await pg.wait_for_selector(TILE, timeout=8000)
        tile = await pg.evaluate("s => [...document.querySelectorAll(s + ' span')].map(e => e.textContent)", TILE)
        check("the tile carries the latest result in one line",
              tile == ["Skew and size", "0.31 mm over 100 mm out of square, toward +X."], tile)
        await open_report(pg)
        check("the numbers are still in the form after leaving the report and coming back",
              await pg.input_value(CARD + " [data-sq-f=ac]") == "130.30" and await pg.input_value(CARD + " [data-sq-f=ix]") == "89.95"
              and await pg.locator(CARD + " [data-sq-res]").count() == 1)

        # ---- the print file ------------------------------------------------
        await open_file(pg)
        dlg = await text(pg, "#sqDlg")
        check("what a user reads before starting is in the dialog: what it is for, what the print changes and puts back",
              "What this is for." in await text(pg, "#sqAbout") and "measure two diagonals and one side with calipers" in await text(pg, "#sqAbout")
              and "Skew correction is switched off while it prints and the acceleration is held to 3000 mm/s²" in dlg
              and "both are put back" in dlg, await text(pg, "#sqAbout"))
        check("the dialog says what will be written and that nothing heats or moves",
              "MotionCal_square.gcode" in dlg and "Writing the file heats and moves nothing." in dlg
              and "50 to 250 mm fits this bed" in dlg, dlg[:300])
        fh = await pg.evaluate("() => [...document.querySelectorAll('#sqDlg [data-fh]')].map(b => b.dataset.fh)")
        check("every option of the dialog has an ⓘ",
              fh == ["sq_size", "sq_mat", "sq_nt", "sq_bt", "sq_fan", "sq_ch", "sq_lines", "sq_check"], fh)
        lens = []
        for k in fh:
            await pg.click('#sqDlg [data-fh="%s"]' % k)
            await pg.wait_for_timeout(60)
            lens.append(len(await text(pg, '#sqDlg .fhelp[data-fhelp="%s"]' % k)))
            await pg.click('#sqDlg [data-fh="%s"]' % k)
        check("each opens a text", all(n > 60 for n in lens), lens)
        check("a preset the extruder cannot reach is greyed out, with the reason",
              await pg.is_disabled("#sqDlg [data-sq-preset=abs]")
              and "above your extruder's max_temp" in (await pg.get_attribute("#sqDlg [data-sq-preset=abs]", "title") or ""))
        await pg.click("#sqDlg [data-sq-preset=petg]")
        await pg.wait_for_timeout(150)
        check("a preset fills the temperatures and the fan",
              [await pg.input_value("#sqDlg [data-sq-o=%s]" % k) for k in ("nozzle_temp", "bed_temp", "fan")] == ["250", "70", "50"])
        lines = await text(pg, "#sqLines")
        check("the start and end lines are shown as they will be sent",
              "PRINT_START BED=70 EXTRUDER=250 CHAMBER=0" in lines and "PRINT_END" in lines
              and "the square, without skew correction" in lines, lines)
        check("the lines can be changed, and it says where they come from",
              await pg.input_value("#sqStart") == "PRINT_START BED={bed} EXTRUDER={nozzle} CHAMBER={chamber}"
              and await pg.input_value("#sqEnd") == "PRINT_END" and "Found [gcode_macro PRINT_START] in your config." in dlg
              and "They have not been confirmed for this printer yet" in dlg
              and "The shaper tower's setup uses the same lines." in dlg, dlg)
        check("the tick is asked for", await pg.locator("#sqOkRow").is_visible() and not await pg.locator("#sqOkNot").is_visible())
        await pg.click("#sqWrite")
        await pg.wait_for_timeout(200)
        check("without the tick nothing is sent, and it says why",
              "Tick the box that you have compared the start and end lines" in await text(pg, "#sqFileErr")
              and sent("MOTIONCAL_SQUARE_FILE") == [], await text(pg, "#sqFileErr"))
        await pg.check("#sqOk")
        await pg.fill("#sqDlg [data-sq-o=nozzle_temp]", "400")
        await pg.click("#sqWrite")
        await pg.wait_for_function("() => /max_temp/.test(document.querySelector('#sqFileErr').textContent)", timeout=15000)
        check("what the printer refuses is said in the dialog, which stays open",
              "Not written." in await text(pg, "#sqFileErr") and ("above the extruder's max_temp" in await text(pg, "#sqFileErr")
                                                                   or "too close to the extruder's max_temp" in await text(pg, "#sqFileErr"))
              and await pg.locator("#sqDlg[open]").count() == 1 and not os.path.exists(os.path.join(GCODES, "MotionCal_square.gcode")),
              await text(pg, "#sqFileErr"))
        await pg.screenshot(path=os.path.join(SHOTS, "dialog.png"))
        check("lines that went to the printer with the tick need none the second time",
              not await pg.locator("#sqOkRow").is_visible() and await pg.locator("#sqOkNot").is_visible())
        # a slicer's own placeholder is refused by the printer, with the reason
        await pg.fill("#sqStart", "PRINT_START BED=[first_layer_bed_temperature] EXTRUDER={nozzle} CHAMBER={chamber}")
        await pg.wait_for_timeout(100)
        check("changed lines ask for the tick again", await pg.locator("#sqOkRow").is_visible())
        await pg.fill("#sqDlg [data-sq-o=nozzle_temp]", "220")
        await pg.check("#sqOk")
        await pg.click("#sqWrite")
        await pg.wait_for_function("() => /still holds/.test(document.querySelector('#sqFileErr').textContent)", timeout=15000)
        check("a line the printer cannot fill in is refused with the reason",
              "still holds [first_layer_bed_temperature]" in await text(pg, "#sqFileErr")
              and len(sent("MOTIONCAL_SQUARE_FILE")) == 1, await text(pg, "#sqFileErr"))
        await pg.click("#sqReset")
        await pg.wait_for_timeout(150)
        check("Back to MotionCal's reading puts the proposed lines back",
              await pg.input_value("#sqStart") == "PRINT_START BED={bed} EXTRUDER={nozzle} CHAMBER={chamber}")
        await pg.fill("#sqStart", "PRINT_START BED={bed} EXTRUDER={nozzle} CHAMBER={chamber}\nG4 P100")
        await pg.wait_for_timeout(100)
        check("the preview follows what is typed", "CHAMBER=0\nG4 P100\n… the square, without skew correction" in await text(pg, "#sqLines"),
              await text(pg, "#sqLines"))
        await pg.click("#sqDlg [data-sq-preset=pla]")
        await pg.wait_for_timeout(150)
        check("a preset leaves the typed lines alone", "G4 P100" in await pg.input_value("#sqStart"))
        await pg.check("#sqOk")
        await pg.click("#sqWrite")
        await pg.wait_for_function("() => !document.querySelector('#sqDlg').open", timeout=15000)
        await pg.wait_for_selector(CARD + " [data-sq-plan]", timeout=10000)
        path = os.path.join(GCODES, "MotionCal_square.gcode")
        gcode = open(path).read() if os.path.exists(path) else ""
        cmds = sent("MOTIONCAL_SQUARE_FILE")
        check("the command that was sent",
              len(cmds) == 2 and "NOZZLE_TEMP=220" in cmds[1] and "BED_TEMP=60" in cmds[1] and "FAN=100" in cmds[1]
              and "MATERIAL=pla" in cmds[1] and "CONFIRMED" not in cmds[1] and "CHECK" not in cmds[1] and "SIZE" not in cmds[1]
              and "CHAMBER_TEMP=0" in cmds[1], cmds)
        gl = gcode.splitlines()
        check("the file is in the G-code folder, with skew correction off around the piece",
              "MOTIONCAL_SQUARE_BEGIN" in gl and "MOTIONCAL_SQUARE_END HOLD=1" in gl and "PRINT_START BED=60 EXTRUDER=220 CHAMBER=0" in gl
              and gl.index("PRINT_START BED=60 EXTRUDER=220 CHAMBER=0") < gl.index("G4 P100") < gl.index("MOTIONCAL_SQUARE_BEGIN")
              < gl.index("MOTIONCAL_SQUARE_END HOLD=1") < gl.index("PRINT_END"), gl[:14])
        st = json.load(open(os.path.join(DATA, "tower_settings.json")))
        check("the lines are kept where the shaper tower's setup keeps them",
              st["start"]["lines"] == ["PRINT_START BED={bed} EXTRUDER={nozzle} CHAMBER={chamber}", "G4 P100"]
              and st["end"]["lines"] == ["PRINT_END"] and st["start"]["macro"] == "PRINT_START", st)
        check("when the file is written the report opens, with the next steps in front of the user",
              await pg.locator(CARD).is_visible() and await pg.locator("#mechBack").is_visible()
              and not await pg.locator("#mechActs").is_visible() and not await pg.locator("#sqDlg[open]").count())
        plan = await text(pg, CARD + " [data-sq-plan]")
        check("the card names the file, its size, time and filament",
              "MotionCal_square.gcode is in your G-code folder" in plan and "a 100 mm square" in plan and " min without heating" in plan
              and "m of filament" in plan, plan)
        check("it has not been printed yet", "MotionCal has not seen this file printed yet." in await text(pg, CARD + " [data-sq-print]"))
        await open_file(pg)
        check("the tick is asked for once: the lines are known the next time",
              not await pg.locator("#sqOkRow").is_visible() and "You confirmed these lines for this printer earlier." in await text(pg, "#sqOkNot")
              and "These are the lines you confirmed for this printer earlier." in await text(pg, "#sqDlg")
              and "G4 P100" in await pg.input_value("#sqStart"))
        check("the last material is offered again", await pg.get_attribute("#sqDlg [data-sq-preset=pla]", "aria-pressed") == "true")
        await pg.click("#sqCancel")
        await open_report(pg)
        mms.printed(DATA)
        await pg.evaluate("() => sqRedraw()")
        await pg.wait_for_timeout(500)
        check("a print of the file is noted on the card",
              "The print ended on" in await text(pg, CARD + " [data-sq-print]")
              and "There was no skew correction to switch off." in await text(pg, CARD + " [data-sq-print]"),
              await text(pg, CARD + " [data-sq-print]"))

        # ---- Use… ----------------------------------------------------------
        check("Use… is offered on the latest result", not await pg.is_disabled(CARD + " [data-sq-use]"))
        await pg.click(CARD + " [data-sq-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        xb = await text(pg, "#xsBody")
        check("the box says what was measured and how sure it is",
              "+0.31 mm over 100 mm" in xb and "(+0.18°)" in xb and "good to about 0.054 mm over 100 mm" in xb, xb)
        check("the profile name, with its help", await pg.input_value("#xsSqProf") == "motioncal"
              and await pg.locator('#xsDlg [data-fh="sq_prof"]').count() == 1)
        await pg.click('#xsDlg [data-fh="sq_prof"]')
        check("the help says what a profile is", "named profile in printer.cfg" in await text(pg, '#xsDlg .fhelp[data-fhelp="sq_prof"]'))
        check("the box says that Klipper needs the load line, and the caveat",
              "After a restart Klipper runs without skew correction" in xb and "SKEW_PROFILE LOAD=motioncal" in xb
              and "keep parts away from the edges of the bed" in xb, xb)
        will = await text(pg, "#xsWill")
        check("what will be sent is shown", "SET_SKEW XY=130.3,129.9,91.8" in will and "SKEW_PROFILE SAVE=motioncal" in will, will)
        await pg.fill("#xsSqProf", "my skew")
        await pg.wait_for_timeout(100)
        check("a name Klipper would not take keeps the buttons greyed out",
              await pg.is_disabled("#xsApply") and await pg.is_disabled("#xsSave")
              and "letters, digits" in await text(pg, "#xsSqWarn"), await text(pg, "#xsSqWarn"))
        await pg.fill("#xsSqProf", "motioncal")
        await pg.wait_for_timeout(100)
        await pg.screenshot(path=os.path.join(SHOTS, "use.png"))
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=10000)
        bar = await text(pg, "#pendBar")
        check("the skew is on the waiting list", "1 change in use, waiting to be saved" in bar
              and "Skew correction: 0.176 degrees (0.307 mm over 100 mm), profile motioncal" in bar, bar)
        await pg.wait_for_selector(CARD + " [data-sq-now=on]", timeout=10000)
        now = await text(pg, CARD + " [data-sq-now]")
        check("the card shows the skew in force", "Skew correction is on now: +0.18° (+0.31 mm over 100 mm)" in now
              and "Stored profile: motioncal" in now, now)
        check("the result says it is in use and waiting",
              "In use now as profile motioncal and waiting to be saved" in await text(pg, CARD + " [data-sq-applied]"),
              await text(pg, CARD + " [data-sq-applied]"))
        ap = sent("MOTIONCAL_SQUARE_APPLY")
        check("the command that was sent", len(ap) == 1 and "PROFILE=motioncal" in ap[0] and "QUEUE=1" in ap[0]
              and " ID=" in ap[0] and "REQ=" in ap[0] and "SAVE=1" not in ap[0], ap)
        await pg.click("#pendDiscard")
        await pg.wait_for_selector(CARD + " [data-sq-now=off]", timeout=10000)
        s = info()["skew"]
        check("put everything back: the skew is off again and the profile is gone",
              s["on"] is False and s["profiles"] == {} and not info()["waiting"], s)
        await pg.click(CARD + " [data-sq-use]")
        await pg.wait_for_selector("#xsDlg[open]")
        await pg.click("#xsSave")
        await pg.wait_for_function("() => /Saved and confirmed/.test((document.querySelector('#cfgResult')||{}).textContent||'')", timeout=20000)
        check("save: the printer confirms after the restart",
              "Skew correction: 0.176 degrees" in await text(pg, "#cfgResult"), await text(pg, "#cfgResult"))
        await pg.wait_for_function("() => { const e = document.querySelector('#mech_square [data-sq-now=off]'); return e && /Stored profile/.test(e.textContent) }", timeout=12000)
        now = await text(pg, CARD + " [data-sq-now]")
        check("after the restart Klipper runs without skew, the profile is stored, and the card says what loads it",
              "Skew correction is off now." in now and "Stored profile: motioncal (+0.18°)" in now
              and "only after a line in the start G-code loads it" in now, now)
        check("the result remembers that it was used",
              "stored as profile motioncal" in await text(pg, CARD + " [data-sq-applied]"), await text(pg, CARD + " [data-sq-applied]"))
        check("nothing is waiting any more", await pg.locator("#pendBar.hidden").count() == 1)
        ok = pg.locator("#cfgResOk")
        if await ok.count():
            await ok.click()

        # ---- widths along X only: not compared with Y from side AD ---------
        await fill(pg, ac="130.30", bd="129.90", ad="99.80", ox="100.20", ix="90.00", iy="")
        await work_out(pg, "ok")
        await pg.wait_for_selector(CARD + " [data-sq-verdict=mixed]", timeout=8000)
        v = await text(pg, CARD + " [data-sq-verdict]")
        check("widths for X only: X and Y are not compared, and it says what to type",
              "cannot be compared" in v and "Type the inner width along Y too" in v and "differ" not in v, v)

        # ---- earlier measurements, and a result within the reading ---------
        await fill(pg, ac="130.11", bd="130.10", ad="100.00", ox="", ix="", iy="")
        await work_out(pg, "ok")
        await pg.wait_for_selector(CARD + " [data-sq-pill=square]", timeout=8000)
        res = await text(pg, CARD + " [data-sq-res]")
        check("a skew the calipers cannot show is called Square, and Use… is said to be unnecessary",
              await text(pg, CARD + " [data-sq-pill]") == "Square" and "square as far as this measurement can show" in res
              and "Not needed: the result is within what the calipers can show." in res
              and await pg.locator(CARD + " [data-sq-big]").count() == 0, res)
        early = pg.locator(CARD + " [data-sq-earlier]")
        check("earlier measurements are listed", await early.count() == 1 and "Earlier measurements (3)" in await early.inner_text(),
              await early.inner_text() if await early.count() else "")
        await pg.evaluate("() => { document.querySelector('#mech_square [data-sq-earlier]').open = true }")
        rows = await text(pg, CARD + " [data-sq-earlier]")
        check("each with its skew, sizes and whether it was used", "+0.31 mm over 100 mm (+0.18°)" in rows and "−0.23 %" in rows, rows)
        await pg.locator(CARD + " [data-sq-show]").first.click()
        await pg.wait_for_selector(CARD + " [data-sq-latest]", timeout=8000)
        res = await text(pg, CARD + " [data-sq-res]")
        check("an earlier one can be shown, without Use…",
              "0.31 mm" in res and await pg.locator(CARD + " [data-sq-use]").count() == 0
              and "Use… is offered on the latest one only" in res, res)
        await pg.click(CARD + " [data-sq-latest]")
        await pg.wait_for_selector(CARD + " [data-sq-pill=square]", timeout=8000)

        # ---- a check print -------------------------------------------------
        await open_file(pg)
        check("check print: no warning while the tick is off", not await pg.locator("#sqChkWarn").is_visible())
        await pg.check("#sqChk")
        await pg.wait_for_timeout(150)
        warn = await text(pg, "#sqChkWarn")
        check("check print: start lines that load no skew profile are warned about, plainly",
              await pg.locator("#sqChkWarn").is_visible() and "These start lines load no skew profile" in warn
              and "would run without skew correction" in warn
              and "this file never passes through the slicer" in warn
              and "Add SKEW_PROFILE LOAD=motioncal as the last start line" in warn, warn)
        check("check print: the preview says what the piece is printed with",
              "the square, with skew correction left on" in await text(pg, "#sqLines"))
        await pg.click("#sqWrite")
        await pg.wait_for_function("() => !document.querySelector('#sqDlg').open", timeout=15000)
        await pg.wait_for_selector(CARD + " [data-sq-planwarn]", timeout=10000)
        check("check print: written all the same, the card keeps the warning",
              "would run WITHOUT skew correction" in await text(pg, CARD + " [data-sq-planwarn]"),
              await text(pg, CARD + " [data-sq-planwarn]"))
        await open_file(pg)
        await pg.check("#sqChk")
        await pg.wait_for_timeout(100)
        await pg.click("#sqAddLoad")
        await pg.wait_for_timeout(200)
        check("check print: the button adds the line, the warning goes, the tick is asked for again",
              (await pg.input_value("#sqStart")).endswith("\nSKEW_PROFILE LOAD=motioncal")
              and not await pg.locator("#sqChkWarn").is_visible() and await pg.locator("#sqOkRow").is_visible()
              and await pg.is_checked("#sqChk"), await pg.input_value("#sqStart"))
        await pg.check("#sqOk")
        await pg.click("#sqWrite")
        await pg.wait_for_function("() => !document.querySelector('#sqDlg').open", timeout=15000)
        await pg.wait_for_selector(CARD + " [data-sq-checkfile]", timeout=10000)
        await pg.wait_for_selector(CARD + " [data-sq-planwarn]", state="detached", timeout=10000)
        check("check print: with the line in the file the warning is gone, and the line stands before the piece",
              "\nSKEW_PROFILE LOAD=motioncal\nG90\nM83\nMOTIONCAL_SQUARE_BEGIN KEEP=1\n" in open(path).read())
        cmds = sent("MOTIONCAL_SQUARE_FILE")
        gcode = open(path).read()
        check("check print: the tick is sent and the file leaves skew correction on",
              "CHECK=1" in cmds[-1] and "\nMOTIONCAL_SQUARE_BEGIN KEEP=1\n" in gcode, cmds[-1])
        check("check print: the card says so",
              "It is a check print: skew correction stays on." in await text(pg, CARD + " [data-sq-plan]")
              and "This file is a check print" in await text(pg, CARD + " [data-sq-step='2']"))
        mms.printed(DATA, check=True, factors=[0.0030746, 0., 0.])
        await fill(pg, ac="130.13", bd="130.05", ad="99.80")
        await work_out(pg, "ok")
        await pg.wait_for_selector(CARD + " [data-sq-check]", timeout=8000)
        res = await text(pg, CARD + " [data-sq-res]")
        check("check print: the result is marked as what is left",
              "This piece is a check print" in res and "what is left after that correction" in res, res)
        check("check print: Use… is not offered, with the reason",
              await pg.is_disabled(CARD + " [data-sq-use]") and "Greyed out: this piece is a check print" in res
              and await pg.locator(CARD + " [data-sq-line]").count() == 0, res)
        check("check print: the card says what it was printed with",
              "It was printed with skew correction on." in await text(pg, CARD + " [data-sq-print]"), await text(pg, CARD + " [data-sq-print]"))
        await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "check.png"))

        # ---- a print that a stop or a restart broke off -----------------------
        mms.started(DATA)
        await pg.evaluate("() => sqRedraw()")
        await pg.wait_for_selector(CARD + " [data-sq-broken]", timeout=8000)
        check("the state line at the top says so too",
              "The last print of the square did not finish" in await text(pg, CARD + " [data-sq-state=broken]"))
        br = await text(pg, CARD + " [data-sq-print]")
        check("a print broken off by a stop or a restart is said to be over, not running",
              "The print did not finish: Klipper was stopped or restarted while it ran" in br
              and "nothing is left to put back" in br and "Print the file again" in br and "is running" not in br, br)

        # ---- themes and a phone --------------------------------------------
        bad = []
        for th in THEMES:
            await pg.evaluate("t => { document.documentElement.dataset.theme = t }", th)
            await pg.wait_for_timeout(120)
            seen = await pg.evaluate("""() => { const c = document.querySelector('#mech_square'), s = c.querySelector('svg.mech-square-svg'),
                cs = getComputedStyle(s.querySelector('.mAC path')), b = getComputedStyle(s.querySelector('.body'));
                return {svg: s.getBoundingClientRect().width, stroke: cs.stroke, body: b.stroke, wide: c.scrollWidth - c.clientWidth} }""")
            if seen["svg"] < 200 or seen["stroke"] in ("none", "") or seen["body"] in ("none", "") or seen["wide"] > 2:
                bad.append((th, seen))
            await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "theme_%s.png" % th))
        check("every theme draws the piece and keeps the card inside its width", bad == [], bad)
        await pg.set_viewport_size({"width": 390, "height": 800})
        await pg.wait_for_timeout(300)
        seen = await pg.evaluate("""() => { const c = document.querySelector('#mech_square'), r = c.getBoundingClientRect();
            return {wide: c.scrollWidth - c.clientWidth, right: r.right, vw: innerWidth,
                    svg: c.querySelector('svg.mech-square-svg').getBoundingClientRect().width,
                    inputs: [...c.querySelectorAll('[data-sq-f]')].every(i => i.getBoundingClientRect().right <= innerWidth + 1)} }""")
        check("phone width: the card, the drawing and the fields fit",
              seen["wide"] <= 2 and seen["right"] <= seen["vw"] + 1 and 150 < seen["svg"] <= seen["vw"] and seen["inputs"], seen)
        await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "phone.png"))
        check("no script errors", errs == [], errs)
        await b.close()
    print("mech_square_view: %d failed: %s" % (len(FAILS), FAILS) if FAILS else "mech_square_view: all passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
