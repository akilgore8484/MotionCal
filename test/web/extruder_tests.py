"""The two extruder tests on the Experimental tab (0.40.1; the driver tune
lever by lever since 0.40.2).

Usage: extruder_tests.py PORT DATA_DIR [filament|autotune|nodriver|none]

Normal (mock printer: an Orbiter-like extruder on a TMC2209, a filament
motion sensor): both tiles, neither with a label about where it has been
run (0.40.3); the start dialogs (the
warning in plain words, what was read from the config, the sensors, info
icons on every option, Start greyed out with the reason until "The filament
is out of the extruder" is ticked, the commands sent with NO_FILAMENT=1);
the tune's dialog (three levers ticked, StealthChop and the run current not
ticked and never remembered as ticked, the two currents in amperes, the time
for what is ticked, STAGES always sent); the vibration card; the tuning card
(the headline at the set current, one line per lever with no single winner,
every row with what it did, Use… per row: the StealthChop note from
Klipper's documentation, the caution on the higher current, the waiting
list, put back); a result as MotionCal 0.40.1 stored it still opens, without
a winner; every theme; phone width.
"filament" (MOCK_EXTTEST=filament): a switch sensor reports filament, so
Start stays greyed out even with the box ticked, and the reason is shown.
"autotune": the Use… dialog offers to switch TMC autotune off and saving
needs it. "nodriver": the tune tile is greyed out with the reason, the
vibration test is not. "none": both tiles greyed out.

The two results are made by MotionCal's own code (test/web/mock_exttest.py),
not typed in.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_exttest                              # noqa: E402
from motioncal import exp_extruder as ex        # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
MODE = sys.argv[3] if len(sys.argv) > 3 else ""
SHOTS = os.environ.get("MC_SHOTS") or __import__("tempfile").mkdtemp(prefix="mc-exttest-")
RUN_T, RUN_U, RUN_OLD = "20270103-100000", "20270103-101000", "20270103-102000"
FAILS = []
TV, TT = "#expActs [data-exp=extv]", "#expActs [data-exp=extt]"
CARD_T, CARD_U = "#expDetail [data-help=ex_extruder]", "#expDetail [data-help=ex_exttune]"


# the wording 0.40.2 and earlier put on these tests; 0.40.3 shows it nowhere
OLD = "real printer"
# the cells of the table "By wall speed" on a vibration card: [wall speed, flow, movement, most of the movement at] per row
SPEED_ROWS = """card => [...document.querySelectorAll(card + ' [data-ext=speedtable] tr')].slice(1)
    .map(r => [...r.cells].map(c => c.textContent.replace(/\\s+/g, ' ').trim()))"""


def shown(text):
    """A sentence of the analysis as the page writes it (extU in the page)."""
    import re
    text = text.replace("mm3/s", "mm³/s").replace("mm/s2", "mm/s²")
    return re.sub(r"(\d) x (\d)", r"\1 × \2", re.sub(r"(\d) um\b", r"\1 µm", text))


def um_text(v):
    """A movement as the page writes it (extUm): two figures that matter, also below 0.1 µm."""
    if abs(v) >= 0.0995:
        return ("%.0f" if v >= 10 else "%.1f" if v >= 1 else "%.2f") % v + " µm"
    return ("%.8f" % float("%.2g" % v)).rstrip("0").rstrip(".") + " µm"


def movement_cell(x, q):
    """The movement cell of a row of "By wall speed" as the page writes it."""
    if not x["seen"]:
        return "nothing detected (below about %s)" % um_text(x["floor_um"])
    return (um_text(x["um"]) + (" · quietest seen" if q and abs(q["flow"] - x["flow"]) < 1e-6 else "")
            + (" (a line not seen could add up to %s)" % um_text(x["floor_um"]) if x["floor_um"] > x["um"] else ""))


def most_cell(x):
    """The last cell: the frequency of the line with the most movement, and its multiple."""
    if not x["seen"]:
        return "–"
    return "%.0f Hz (%s)" % (x["hz"], {1: "1× the electrical frequency", 2: "2×", 4: "4×, the full-step rate"}[x["worst_order"]])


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


def sent(prefix):
    return [s for s in mock("/mock/applied")["scripts"] if s.startswith(prefix)]


async def open_exp(pg):
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click("nav button[data-tab=exp]")
    await pg.wait_for_selector(TV, timeout=20000)
    await pg.wait_for_function("extInfoC !== null", timeout=15000)
    await pg.evaluate("extTileApply()")


async def idle(pg):
    """The mock printer pretends to run a started test for 15 s: stop it and
    wait until it is free again."""
    try:
        mock("/printer/motioncal/stop", {})
    except Exception:
        pass
    await pg.wait_for_function("S && !S.task && !S.pending", timeout=30000)


async def back(pg):
    if await pg.locator("#expBack").count():
        await pg.click("#expBack")
        await pg.wait_for_selector("#expReports [data-rep=ex_extruder]", timeout=10000)


async def finish(b, errs):
    check("no page errors", not errs, errs)
    await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


async def main():
    t = u = None
    __import__("shutil").rmtree(os.path.join(DATA, "runs", RUN_OLD), ignore_errors=True)
    if MODE != "none":
        t, u = mock_exttest.make_runs(DATA, RUN_T, RUN_U, quiet=MODE == "quiet")
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)
        await open_exp(pg)
        tv, tt = pg.locator(TV), pg.locator(TT)

        if MODE == "none":
            for tile, name in ((tv, "vibration"), (tt, "tuning")):
                text = await tile.inner_text()
                check("%s tile is greyed out with the reason" % name,
                      await tile.is_disabled() and "Greyed out" in text
                      and "no [extruder] with a motor of its own" in text, text)
            check("the other tiles are not greyed out by it",
                  not await pg.locator("#expActs [data-exp=tune]").is_disabled())
            check("the report slots are there, not available yet",
                  await pg.locator("#expReports [data-rep=ex_extruder]").is_disabled()
                  and "Run the extruder vibration test" in await pg.inner_text(
                      "#expReports [data-rep=ex_extruder]"))
            return await finish(b, errs)

        if MODE == "nodriver":
            text = await tt.inner_text()
            check("the tuning tile is greyed out with the reason",
                  await tt.is_disabled() and "no Trinamic driver" in text, text)
            check("the vibration test needs no driver", not await tv.is_disabled())
            return await finish(b, errs)

        # ---- the tiles
        for tile, name, word, line in (
                (tv, "Extruder vibration", "motor alone", "~1–2 min · the extruder motor alone, no filament"),
                (tt, "Extruder driver tuning", "what each extruder driver setting does",
                 "~5–8 min · what each extruder driver setting does, no filament")):
            text = await tile.inner_text()
            check("tile '%s' is named" % name,
                  name in text and "no filament" in text and word in text, text)
            check("tile '%s': no label about where it has run, and no separator left over" % name,
                  OLD not in text.lower() and (await tile.locator(".d").inner_text()).strip() == line, text)
            check("tile '%s' can be started" % name, not await tile.is_disabled())
        n_tiles = await pg.locator("#expActs button").count()
        check("the two tiles are added to the existing ones", n_tiles >= 8, n_tiles)

        # ---- the vibration test's start dialog
        await tv.click()
        await pg.wait_for_selector("#confirm[open] #extNoFil", timeout=10000)
        dlg = await pg.inner_text("#confirm")
        check("dialog: the warning in plain words",
              "with no filament in it" in dlg and "Take the filament out of the extruder" in dlg
              and OLD not in dlg.lower() and "Stay at the printer with the emergency stop in reach" in dlg
              and "Nothing is heated" in dlg, dlg[:400])
        facts = await pg.inner_text("#extFacts")
        check("dialog: what was read from the config and how long it takes",
              "4.69 mm" in facts and "0.094 mm" in facts and "12 flow rates" in facts
              and "2.0 to 35.0 mm³/s" in facts and "0.18 to 3.10 motor turns" in facts
              and "about 61 s" in facts, facts)
        sens = await pg.inner_text("#extSensors")
        check("dialog: the motion sensor is named and what happens to it",
              "filament_motion_sensor sfs" in sens and "cannot tell at standstill" in sens
              and "switched off for the test and back on" in sens, sens)
        check("dialog: a sensor MotionCal cannot ask is named as not checked",
              "hall_filament_width_sensor" in sens and "is not checked by MotionCal" in sens
              and (MODE == "filament" or "You have to" in sens), sens)
        lng = await pg.inner_text("#extLongRow")
        check("dialog: the long, more sensitive variant with its time",
              "Long, more sensitive" in lng and "4 times as long" in lng
              and "about 3 min" in lng and "instead of 61 s" in lng
              and not await pg.locator("#extLong").is_checked(), lng)
        check("dialog: Start is greyed out until the box is ticked, and says why",
              await pg.locator("#cfYes").is_disabled()
              and ("see above" if MODE == "filament" else "until you tick the box")
              in await pg.inner_text("#extWhy"))
        icons = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-fh]')].map(b => b.dataset.fh)")
        want = ["xv_fmin", "xv_fmax", "xv_steps", "xv_hold", "xv_acc", "xv_lw", "xv_lh", "tag", "xx_nofil"]
        check("dialog: an info icon on every option and on the tick box",
              all(w in icons for w in want), icons)
        await pg.click("#cfExtra [data-fh=xx_nofil]")
        await pg.wait_for_timeout(200)
        check("the tick box's help says why", "grind" in await pg.inner_text("#confirm"))
        if MODE != "filament":
            await pg.check("#extNoFil")
            check("ticked: Start can be pressed", not await pg.locator("#cfYes").is_disabled()
                  and (await pg.inner_text("#extWhy")).strip() == "")
            await pg.uncheck("#extNoFil")
            check("unticked again: greyed out again", await pg.locator("#cfYes").is_disabled())
        await pg.screenshot(path=os.path.join(SHOTS, "dialog_test.png"))

        if MODE == "filament":
            ref = await pg.inner_text("#extRefuse")
            check("a sensor that reports filament: the reason is shown",
                  "Cannot start" in ref and "reports filament" in ref, ref)
            check("the sensor line is marked", "reports filament" in await pg.inner_text("#extSensors"))
            await pg.check("#extNoFil")
            check("Start stays greyed out even with the box ticked",
                  await pg.locator("#cfYes").is_disabled())
            await pg.click("#confirm button[value=no]")
            check("nothing was sent", not sent("MOTIONCAL_TEST_EXTRUDER"))
            return await finish(b, errs)

        await pg.check("#extNoFil")
        await pg.fill("#cfExtra [data-exp=xv_fmax]", "20")
        await pg.fill("#cfExtra [data-exp=xv_lw]", "0.6")
        await pg.check("#extLong")
        await pg.click("#cfYes")
        await pg.wait_for_timeout(800)
        s = sent("MOTIONCAL_TEST_EXTRUDER")
        check("the vibration test is sent with NO_FILAMENT=1 and the options",
              len(s) == 1 and "NO_FILAMENT=1" in s[0] and "FLOW_MAX=20" in s[0]
              and "LINE_WIDTH=0.6" in s[0] and "LONG=1" in s[0]
              and s[0].endswith("CONFIRM=1"), s)

        # cancelling sends nothing
        await idle(pg)
        await open_exp(pg)
        await pg.locator(TV).click()
        await pg.wait_for_selector("#confirm[open] #extNoFil", timeout=10000)
        await pg.check("#extNoFil")
        await pg.click("#confirm button[value=no]")
        await pg.wait_for_timeout(400)
        check("Cancel sends nothing", len(sent("MOTIONCAL_TEST_EXTRUDER")) == 1)

        # ---- the driver tune's start dialog
        cp = mock_exttest.currents()
        await pg.locator(TT).click()
        await pg.wait_for_selector("#confirm[open] #extStages", timeout=10000)
        dlg = await pg.inner_text("#confirm")
        check("tune dialog: the warning in plain words, without the label",
              "with no filament in it" in dlg and "emergency stop" in dlg
              and OLD not in dlg.lower() and "Stay at the printer with the emergency stop in reach" in dlg,
              dlg[:400])
        facts = await pg.inner_text("#extFacts")
        check("tune dialog: the driver now, the flow rates and the time for the boxes ticked",
              "tmc2209 extruder" in facts and "SpreadCycle · 0.86 A · toff 3 hstrt 5 hend 0 tbl 2" in facts
              and "4.0, 9.0, 18.0 mm³/s" in facts and "at most 34 sets" in facts
              and "about 8 min" in facts, facts)
        lng = await pg.inner_text("#extLongRow")
        check("tune dialog: the long variant with its time",
              "2 times as long" in lng and "instead of 8 min" in lng and "about 1" in lng, lng)
        boxes = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-ext-stage]')].map(e => [e.dataset.extStage, e.checked, e.disabled])")
        hi_ok = cp["hi"] is not None
        check("tune dialog: chopper timing, off time and interpolation ticked; StealthChop and the run current not",
              boxes == [["chopper", True, False], ["toff", True, False], ["interpolate", True, False],
                        ["mode", False, False], ["current", False, False]], boxes)
        stages = await pg.inner_text("#extStages")
        check("tune dialog: the two are marked as only tried when ticked",
              "Only tried when you tick them" in stages
              and stages.index("Only tried") < stages.index("StealthChop against SpreadCycle")
              and stages.index("Interpolation on and off") < stages.index("Only tried"), stages)
        cur = await pg.inner_text("#cfExtra label[data-fld=xt_current]")
        # the driver has steps: the box names what the driver will really hold and
        # how far that really is (0.857 A held for the set 0.85 A; two steps each way)
        check("tune dialog: the run-current box names the real currents and percentages",
              ("lower and higher, 10 % at most: 0.80 A (−7.1 %) and 0.92 A (+7.1 %) "
               "(set: 0.85 A, the driver holds 0.86 A)" in cur) if hi_ok
              else ("Run current lower, 10 % at most: 0.80 A (−7.1 %) (set: 0.85 A, the driver holds 0.86 A)" in cur
                    and "0.92" not in cur and "higher" not in cur), cur)
        if MODE == "quiet":         # a motor typed in with 0.87 A: the next step, 0.89 A, is above it
            out = await pg.inner_text("#cfExtra [data-ext=curout]")
            check("tune dialog: the higher current is left out, with the reason",
                  "The step up is left out" in out and "the next current the driver can hold, 0.89 A" in out
                  and "above the rated current of the motor" in out
                  and "(0.87 A)" in out and await pg.locator("#cfExtra [data-ext=curmotor]").count() == 0, out)
        else:
            mot = await pg.inner_text("#cfExtra [data-ext=curmotor]")
            check("tune dialog: the higher current against the motor's rated current",
                  ("within the rated current" in mot and "1.00 A" in mot) if MODE == "autotune"
                  else ("No motor is chosen for the extruder on the Drivers tab" in mot
                        and "0.92 A is not checked against the motor's rated current" in mot)
                  and "More current means more heat" in mot, mot)
        icons = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-fh]')].map(b => b.dataset.fh)")
        check("tune dialog: info icons",
              all(w in icons for w in ("xt_stages", "xt_mode", "xt_current", "xt_quick", "xt_flows",
                                       "xt_hold", "xt_cand", "xx_nofil")), icons)
        await pg.click("#cfExtra [data-fh=xt_mode]")
        await pg.click("#cfExtra [data-fh=xt_current]")
        await pg.wait_for_timeout(200)
        helps = await pg.inner_text("#extStages")
        check("tune dialog: the help of the two says what they cost and that they are off unless ticked",
              "more torque and better positional accuracy" in helps
              and "one below and one above the run_current in your config, and nothing further" in helps
              and "stay within 10 %" in helps and "only tried on TMC2208 and TMC2209" in helps
              and helps.count("Off unless you tick it") == 2, helps[-900:])
        await pg.click("#cfExtra [data-fh=xt_mode]")
        await pg.click("#cfExtra [data-fh=xt_current]")
        await pg.check("#extNoFil")
        for k in ("chopper", "toff", "interpolate"):
            await pg.uncheck("#cfExtra [data-ext-stage=%s]" % k)
        check("nothing to compare: Start greyed out with the reason",
              await pg.locator("#cfYes").is_disabled()
              and "at least one thing to compare" in await pg.inner_text("#extWhy"))
        for k in ("chopper", "toff", "interpolate", "mode"):
            await pg.check("#cfExtra [data-ext-stage=%s]" % k)
        plan = await pg.inner_text("#extPlan")
        check("tune dialog: ticking StealthChop adds its sets and its time",
              "at most 39 sets" in plan and "about 10 min" in plan, plan)
        await pg.check("#cfExtra [data-ext-stage=current]")
        plan = await pg.inner_text("#extPlan")
        check("tune dialog: ticking the run current adds its sets",
              "at most %d sets" % (39 + (6 if hi_ok else 5)) in plan, plan)
        await pg.evaluate("setTheme('instrument')")
        await pg.screenshot(path=os.path.join(SHOTS, "dialog_tune.png"))
        await pg.fill("#cfExtra [data-exp=xt_flows]", "6, 14")
        await pg.click("#cfYes")
        await pg.wait_for_timeout(800)
        s = sent("MOTIONCAL_TUNE_EXTRUDER")
        check("the tune is sent with NO_FILAMENT=1, every box ticked and the flows",
              len(s) == 1 and "NO_FILAMENT=1" in s[0]
              and "STAGES=chopper,toff,interpolate,mode,current" in s[0]
              and "QUICK" not in s[0] and "FLOWS=6,14" in s[0] and s[0].endswith("CONFIRM=1"), s)
        await idle(pg)
        await open_exp(pg)
        # opened again: the two opt-in boxes are not remembered as ticked
        await pg.locator(TT).click()
        await pg.wait_for_selector("#confirm[open] #extStages", timeout=10000)
        boxes = await pg.evaluate("[...document.querySelectorAll('#cfExtra [data-ext-stage]')].map(e => [e.dataset.extStage, e.checked])")
        check("opened again: StealthChop and the run current are unticked again",
              boxes == [["chopper", True], ["toff", True], ["interpolate", True],
                        ["mode", False], ["current", False]], boxes)
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(250)
            await pg.locator("#confirm").screenshot(path=os.path.join(SHOTS, "dialog_tune_%s.png" % theme))
        await pg.evaluate("setTheme('instrument')")
        await pg.check("#extNoFil")
        await pg.check("#extQuick")
        await pg.click("#cfYes")
        await pg.wait_for_timeout(800)
        s = sent("MOTIONCAL_TUNE_EXTRUDER")
        check("started as it opens: STAGES is sent and names the three levers only",
              len(s) == 2 and "STAGES=chopper,toff,interpolate " in s[1] and "QUICK=1" in s[1]
              and "mode" not in s[1] and "current" not in s[1], s)
        await idle(pg)
        await open_exp(pg)

        # ---- the vibration card
        slot = "#expReports [data-rep=ex_extruder]"
        await pg.wait_for_selector(slot + ":not([disabled])", timeout=20000)
        head = await pg.inner_text(slot)
        if MODE == "quiet":
            return await quiet_cards(pg, b, errs, t, u, slot, head)
        check("report tile carries the headline", "shakes the toolhead most" in head and RUN_T in head, head)
        await pg.click(slot)
        await pg.wait_for_selector(CARD_T + " [data-ext=proof]", timeout=10000)
        card = await pg.inner_text(CARD_T)
        c = t["chips"]["chip"]
        det = await pg.inner_text(CARD_T + " [data-ext=detect]")
        check("card: what the sensor can see is stated, from the recording itself",
              "has to be above about %.0f mm/s²" % c["detect"] in det
              and "three times what the sensor's noise alone reads" in det, det)
        check("card: experimental, with no label about where the test has run and no tag beside the sensor",
              "Experimental. What it can and cannot show is at the end of this card." in card
              and OLD not in card.lower()
              and (await pg.inner_text(CARD_T + " h3[data-ext-chip]")).replace("ⓘ", "").strip() == "Sensor: chip",
              await pg.inner_text(CARD_T + " h3[data-ext-chip]"))
        # 0.40.3: the verdict leads with the wall speed; the sentence about a band two speeds excited, when the
        # analysis found one, stands once, in its own box
        band = c.get("resonance")
        lead = c["verdict"][:-len(band["text"])].strip() if band else c["verdict"]
        vd = (await pg.inner_text(CARD_T + " [data-ext=verdict]")).strip()
        check("card: the verdict is the analysis' own sentence and leads with the wall speed",
              vd == shown(lead) and vd.startswith("In time with its electrical cycle the extruder motor shakes the "
                                                  "toolhead most at a wall speed of about %.0f mm/s" % c["worst"][0]["wall_speed"]),
              (vd, lead))
        check("card: a band two speeds excited is said once, in its box, or not at all",
              (await pg.locator(CARD_T + " [data-ext=resonance]").count() == (1 if band else 0))
              and (not band or (shown(band["text"]) == (await pg.inner_text(CARD_T + " [data-ext=restext]")).strip()
                                and card.count(shown(band["text"])[:60]) == 1)), band and band["text"])
        rows = await pg.evaluate(SPEED_ROWS, CARD_T)
        by = c["by_speed"]
        check("card: 'By wall speed' has one row per tested point, in the order tested, wall speed first",
              "By wall speed" in card and len(rows) == len(by) == len(c["points"])
              and all(r[0] == "%.0f mm/s" % x["wall_speed"] and r[1] == "%.1f mm³/s" % x["flow"]
                      for r, x in zip(rows, by)), rows[:3])
        check("card: a row where the motor was seen gives the movement, one where it was not says what it could hide",
              all(r[2] == movement_cell(x, c.get("quietest")) for r, x in zip(rows, by))
              and any(x["seen"] for x in by), [(r[2], movement_cell(x, c.get("quietest"))) for r, x in zip(rows, by)])
        check("card: the last column names the line with the most movement of each seen row (the analysis' own choice)",
              all(r[3].replace(" · in the band", "") == most_cell(x) for r, x in zip(rows, by))
              and all(x["hz"] == max((ln for ln in p["lines"].values() if ln.get("seen")), key=lambda ln: ln["um"])["hz"]
                      for x, p in zip(by, c["points"]) if x["seen"]), [(r[3], most_cell(x)) for r, x in zip(rows, by)])
        q = c.get("quietest")
        marked = [r[0] for r in rows if "quietest seen" in r[2]]
        check("card: the quietest row the analysis names is the one marked, and only that one",
              marked == (["%.0f mm/s" % q["wall_speed"]] if q else []), (marked, q and q["wall_speed"]))
        check("card: the chart with its five lines",
              await pg.locator(CARD_T + " svg path[stroke-width='2']").count() == 5
              and "what sensor noise alone reads" in card
              and "a line counts as seen above this" in card and "Flow (mm³/s)" in card)
        w = c["worst"][0]
        check("card: where it is worst, with flow, wall speed, frequency and spacing",
              "Where it is worst" in card and ("%.1f mm³/s" % w["flow"]) in card
              and ("%.0f Hz" % w["hz"]) in card and ("%.2f mm" % w["spacing_mm"]) in card, card[:600])
        check("card: the wall arithmetic is labelled as arithmetic",
              "arithmetic, not measured" in card and "2.77 mm" in card and "1.39 mm" in card
              and "0.69 mm" in card and "0.45 × 0.20 mm line" in card)
        check("card: says what it cannot prove", "cannot prove" in await pg.inner_text(CARD_T + " [data-ext=proof]"))
        await pg.click(CARD_T + " details summary")
        rows = await pg.locator(CARD_T + " details table tr").count()
        check("card: every flow rate is listed", rows == len(c["points"]) + 1, rows)
        colours = {}
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(250)
            colours[theme] = await pg.evaluate(
                "getComputedStyle(document.querySelector('%s svg path')).stroke" % CARD_T)
            await pg.locator(CARD_T).screenshot(path=os.path.join(SHOTS, "card_test_%s.png" % theme))
        check("the chart takes its colours from the theme", len(set(colours.values())) >= 2, colours)
        await pg.evaluate("setTheme('instrument')")
        await pg.click(CARD_T + " .hbtn")
        await pg.wait_for_timeout(300)
        check("card: its help explains the chart and the limits",
              "keeps time with that cycle" in await pg.inner_text("#t-exp"))
        await back(pg)

        # ---- the tuning card: lever by lever, no single winner
        slot = "#expReports [data-rep=ex_exttune]"
        await pg.wait_for_selector(slot + ":not([disabled])", timeout=20000)
        head = await pg.inner_text(slot)
        check("tuning tile carries the headline at the set current",
              "StealthChop at 0.86 A" in head and "quieter than SpreadCycle" in head, head)
        await pg.click(slot)
        await pg.wait_for_selector(CARD_U + " [data-ext=tverdict]", timeout=10000)
        card = await pg.inner_text(CARD_U)
        verdict = await pg.inner_text(CARD_U + " [data-ext=tverdict]")
        cap = u["headline"][0].upper() + u["headline"][1:]
        check("tuning card: the headline is the result at the set current",
              cap in verdict and verdict.startswith("StealthChop at 0.86 A: ")
              and "chopper timing, off time and interpolation: no useful difference" in verdict
              and "the two run-current steps are on the card" in verdict, verdict)
        check("tuning card: the headline names no current change as the gain, and no winner",
              "0.80 A" not in verdict and "−7.1 %" not in verdict and "Quietest" not in verdict
              and "clear win" not in verdict and "no single winner" in verdict, verdict)
        check("tuning card: the run-to-run spread is given",
              "varies by about %.0f %%" % u["scatter_pct"] in verdict, verdict)
        lev = await pg.evaluate("[...document.querySelectorAll('%s .ext-lever')].map(e => [e.dataset.extLever, e.dataset.extStatus, e.querySelector('.ext-ln').textContent, e.querySelector('.ext-lt').textContent])" % CARD_U)
        want = {lv["lever"]: lv for lv in u["levers"]}
        check("tuning card: one line per lever, in order, each with its name",
              [x[0] for x in lev] == ["mode", "current", "chopper", "toff", "interpolate"]
              and [x[2] for x in lev] == ["Mode, at your set current", "Run current", "Chopper timing",
                                          "Off time and blank time", "Interpolation"], lev)
        check("tuning card: each line is the analysis' own sentence and status",
              all(x[1] == want[x[0]]["status"]
                  and (want[x[0]]["text"][0].upper() + want[x[0]]["text"][1:]) in x[3] for x in lev), lev)
        check("tuning card: StealthChop quieter in the closing rounds; the three driver levers no useful difference",
              [x[1] for x in lev] == ["quieter", "quieter", "same", "same", "same"]
              and "in all 3 closing rounds" in lev[0][3] and "No useful difference" in lev[2][3]
              and "−7.1 % (0.80 A)" in lev[1][3] and "+7.1 % (0.92 A): read" in lev[1][3]
              and "louder" in lev[1][3], lev)
        check("tuning card: no label, and says what quieter means",
              OLD not in card.lower() and "Experimental," not in card
              and "not that a print looks better" in card)
        check("tuning card: says what makes a row quieter",
              "only those closing rounds make a row" in await pg.inner_text(CARD_U + " [data-ext=thow]"))
        nrows = await pg.locator(CARD_U + " table tr").count()
        check("tuning card: one row per setting tried", nrows == len(u["rows"]) + 1, nrows)
        first = await pg.inner_text(CARD_U + " table tr:nth-child(2)")
        check("tuning card: the settings at test time come first, marked, without Use…",
              "at test time" in first and "in the driver now" in first
              and await pg.locator(CARD_U + " table tr:nth-child(2) button").count() == 0, first)
        levers_col = await pg.evaluate("[...document.querySelectorAll('%s table tr')].slice(2).map(r => r.cells[0].textContent)" % CARD_U)
        check("tuning card: the rows are grouped by lever, not ranked",
              levers_col == sorted(levers_col, key=["Mode", "Run current", "Chopper timing",
                                                    "Off / blank time", "Interpolation"].index)
              and len(set(levers_col)) == 5, levers_col)
        box = await pg.evaluate("(() => {const w = document.querySelector('%s .ext-rows .wrap'), b = document.querySelector('%s table tr:nth-child(3) button'); return [w.scrollWidth, w.clientWidth, b ? b.getBoundingClientRect().right : null, w.getBoundingClientRect().right]})()" % (CARD_U, CARD_U))
        check("tuning card: the table fits the card, Use… in view without scrolling sideways",
              box[0] <= box[1] + 1 and box[2] is not None and box[2] <= box[3] + 1, box)
        check("tuning card: everything was put back",
              "every driver setting was put back" in await pg.inner_text(CARD_U + " [data-ext=tafter]")
              and "Klipper's record" in await pg.inner_text(CARD_U + " [data-ext=tafter]"))
        nbtn = await pg.locator(CARD_U + " table button[data-xs]").count()
        check("tuning card: Use… on every other row", nbtn == len(u["rows"]) - 1, nbtn)
        heat = pg.locator(CARD_U + " table tr", has=pg.locator("[data-ext=rowheat]"))
        ht = await heat.inner_text() if await heat.count() == 1 else ""
        check("tuning card: the row with the higher current: what the driver held, and the heat",
              "0.92 A" in ht and "0.94" not in ht and "0.95" not in ht and "More current means more heat" in ht
              and ("rated current was not checked" in ht) == (MODE != "autotune"), ht)
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(250)
            await pg.locator(CARD_U).screenshot(path=os.path.join(SHOTS, "card_tune_%s.png" % theme))
        await pg.evaluate("setTheme('instrument')")
        await pg.click(CARD_U + " .hbtn")
        await pg.wait_for_timeout(300)
        hp = await pg.inner_text("#t-exp")
        check("tuning card: its help explains the levers, without the label",
              "No single winner" in hp and "one line per lever" in hp
              and OLD not in hp.lower() and "one below and one above the run_current" in hp
              and "within 10 % of what the driver holds now" in hp)
        await pg.click(CARD_U + " .hbtn")

        # ---- Use… on the StealthChop row
        stealth = pg.locator(CARD_U + " table tr", has_text="StealthChop").first
        await stealth.locator("button[data-xs]").click()
        await pg.wait_for_selector("#xsDlg[open] #xsExtItems", timeout=10000)
        xs = await pg.inner_text("#xsDlg")
        check("Use… dialog: what changes, against what is in the driver now",
              "StealthChop at every speed" in xs and "(now SpreadCycle)" in xs
              and "stealthchop_threshold: 999999" in xs and "run_current" not in xs
              and "[tmc2209 extruder]" in xs, xs[:700])
        check("Use… dialog: what the row did, from its own closing rounds",
              "quieter than the settings at test time, in all 3 closing rounds"
              in await pg.inner_text("#xsDlg [data-ext=xdid]"))
        note = await pg.inner_text("#xsDlg [data-ext=xstealth]") if await pg.locator("#xsDlg [data-ext=xstealth]").count() else ""
        check("Use… dialog: the StealthChop note, as Klipper's documentation puts it",
              note.strip() == ex.NOTE_STEALTH_KLIPPER
              and "SpreadCycle generally gives more torque and better positional accuracy" in note
              and "may or may not be adequate for an extruder" in note
              and "switch back to SpreadCycle" in note, note)
        check("Use… dialog: the caution for StealthChop, no label, and to print something",
              await pg.locator("#xsDlg [data-ext=xcaution]").count() == 1
              and "regulates the motor current more slowly" in xs
              and OLD not in xs.lower() and "under-extrudes" in xs)
        will = await pg.inner_text("#xsWill")
        check("Use… dialog: what will be sent", "MODE=stealthchop" in will and "CURRENT" not in will, will)
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(250)
            await pg.locator("#xsDlg").screenshot(path=os.path.join(SHOTS, "dialog_use_stealth_%s.png" % theme))
        await pg.evaluate("setTheme('instrument')")

        if MODE == "autotune":
            check("TMC autotune: the dialog says so and offers to switch it off",
                  await pg.locator("#xsExtAt").count() == 1
                  and "TMC autotune is set up for the extruder" in xs)
            check("TMC autotune: what is kept and what is not, in the dialog",
                  "the mode, which printer.cfg already gives" not in await pg.inner_text("#xsExtAtKeep")
                  and "driver_… values autotune had set" in await pg.inner_text("#xsExtAtKeep")
                  and "CoolStep above this speed (TCOOLTHRS is 120 now)"
                  in await pg.inner_text("#xsExtAtLost")
                  and "keeps the other driver values" not in xs,
                  await pg.inner_text("#xsExtAtKeep"))
            check("TMC autotune: cannot be saved until the box is ticked",
                  await pg.locator("#xsSave").is_disabled()
                  and "Use until restart" in await pg.inner_text("#xsApply"))
            await pg.check("#xsExtAt")
            check("ticked: can be saved", not await pg.locator("#xsSave").is_disabled())
            await pg.click("#xsApply")
            await pg.wait_for_timeout(1200)
            s = sent("MOTIONCAL_EXTRUDER_APPLY")
            check("the command carries AUTOTUNE_OFF=1",
                  len(s) == 1 and "AUTOTUNE_OFF=1" in s[0] and "QUEUE=1" in s[0], s)
            await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=10000)
            check("the waiting list says autotune goes off",
                  "TMC autotune off" in await pg.inner_text("#pendBar"))
            return await finish(b, errs)

        check("no TMC autotune: no box", await pg.locator("#xsExtAt").count() == 0)
        await pg.click("#xsApply")
        await pg.wait_for_timeout(1200)
        s = sent("MOTIONCAL_EXTRUDER_APPLY")
        check("Use now, save later sends only what the row changes",
              len(s) == 1 and "MODE=stealthchop" in s[0] and "CURRENT" not in s[0]
              and "QUEUE=1" in s[0] and "TOFF" not in s[0] and "HSTRT" not in s[0]
              and "NO_FILAMENT" not in s[0], s)
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=10000)
        bar = await pg.inner_text("#pendBar")
        check("the change is on the waiting list", "extruder driver: StealthChop" in bar
              and "run current" not in bar, bar)
        await pg.wait_for_function(
            "document.querySelector('%s [data-ext=tnow]') && document.querySelector('%s [data-ext=tnow]')"
            ".textContent.includes('waiting to be saved')" % (CARD_U, CARD_U), timeout=15000)
        now = await pg.inner_text(CARD_U + " [data-ext=tnow]")
        check("the card shows the driver's new state and that it waits",
              "StealthChop · 0.86 A" in now and "waiting to be saved" in now, now)
        res = await pg.inner_text("#cfgResult") if await pg.locator("#cfgResult:not(.hidden)").count() else ""
        check("no phase-correction note for an extruder driver", "Phase correction" not in res, res)
        # ---- Use… on the step-up row while the first one waits: the first goes back completely
        await pg.locator(CARD_U + " table tr", has=pg.locator("[data-ext=rowheat]")).locator("button[data-xs]").click()
        await pg.wait_for_selector("#xsDlg[open] #xsExtItems", timeout=10000)
        xs2 = await pg.inner_text("#xsDlg")
        check("second Use…: the dialog says the waiting row is put back first",
              await pg.locator("#xsExtWaiting").count() == 1 and "put back completely first" in xs2, xs2[:500])
        check("step-up row: the current asked for, and what the row did",
              "run current 0.92 A" in xs2 and "run_current: 0.918" in xs2
              and "louder" in await pg.inner_text("#xsDlg [data-ext=xdid]")
              and await pg.locator("#xsDlg [data-ext=xstealth]").count() == 0, xs2[:700])
        caut = await pg.evaluate("[...document.querySelectorAll('#xsDlg [data-ext=xcaution]')].map(e => e.textContent)")
        check("step-up row: the cautions: more heat, and the motor's rated current was not checked",
              caut == [ex.CAUTION_CURRENT_UP, ex.CAUTION_MOTOR_UNKNOWN]
              and "more heat in the motor" in caut[0] and "rated current" in caut[1], caut)
        await pg.screenshot(path=os.path.join(SHOTS, "dialog_use_current_up.png"))
        await pg.click("#xsApply")
        await pg.wait_for_timeout(1500)
        s = sent("MOTIONCAL_EXTRUDER_APPLY")
        check("step-up row: the command asks for the current the test asked for",
              len(s) == 2 and "CURRENT=0.918" in s[1] and "MODE" not in s[1], s)
        check("second Use…: the driver holds the start plus the second row only",
              mock_state() == "spread", mock_state())
        bar = await pg.inner_text("#pendBar")
        check("second Use…: one extruder item waits, the second row's",
              bar.count("extruder driver:") == 1 and "StealthChop" not in bar
              and "run current 0.92 A" in bar, bar)
        await pg.click("#pendDiscard")
        await pg.wait_for_timeout(1500)
        check("Put everything back: the list is empty and the driver is as before",
              mock_state() == "spread" and not await pg.locator("#pendBar:not(.hidden)").count())

        # ---- phone width
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(400)
        wide = await pg.evaluate("document.documentElement.scrollWidth > window.innerWidth + 2")
        check("390 px: the page does not scroll sideways", not wide)
        await pg.screenshot(path=os.path.join(SHOTS, "card_tune_390.png"), full_page=True)
        await pg.set_viewport_size({"width": 1300, "height": 950})

        # ---- a result as MotionCal 0.40.1 stored it (one winner, currents down to 0.50 A)
        old = mock_exttest.make_old_run(DATA, RUN_OLD)
        await open_exp(pg)
        await pg.wait_for_selector(slot + ":not([disabled])", timeout=20000)
        head = await pg.inner_text(slot)
        check("old result: the tile does not repeat the old winner",
              RUN_OLD in head and "worked out by MotionCal 0.40.1" in head and "68 %" not in head, head)
        await pg.click(slot)
        await pg.wait_for_selector(CARD_U + " [data-ext=tverdict]", timeout=10000)
        card = await pg.inner_text(CARD_U)
        check("old result: opens, says how it was made and how to read it lever by lever",
              "worked out by MotionCal 0.40.1" in await pg.inner_text(CARD_U + " [data-ext=tlegacy]")
              and "MOTIONCAL_ANALYZE RUN=" + RUN_OLD in card
              and await pg.locator(CARD_U + " .ext-lever").count() == 0, card[:500])
        check("old result: no winner, no clear win, no label",
              "Quietest" not in card and "clear win" not in card and "68 %" not in card
              and OLD not in card.lower(), card[:800])
        nrows = await pg.locator(CARD_U + " table tr").count()
        check("old result: every row it measured is listed", nrows == len(old["rows"]) + 1, nrows)
        await pg.locator(CARD_U).screenshot(path=os.path.join(SHOTS, "card_tune_old_result.png"))
        low = pg.locator(CARD_U + " table tr", has_text="0.50 A").first
        await low.locator("button[data-xs]").click()
        await pg.wait_for_selector("#xsDlg[open] #xsExtItems", timeout=10000)
        check("old result: Use… on a row opens and says the reading is not confirmed",
              "not confirmed" in await pg.inner_text("#xsDlg [data-ext=xdid]"))
        await pg.click("#xsApply")
        await pg.wait_for_timeout(1500)
        said = await pg.evaluate("JSON.stringify(S)")
        check("old result: a current further than 10 % from the set one is refused, in plain words",
              "the driver would hold" in said and "this test stays within 10 %" in said
              and "nothing changed" in said
              and len(sent("MOTIONCAL_EXTRUDER_APPLY")) == 3 and mock_state() == "spread"
              and not await pg.locator("#pendBar:not(.hidden)").count(), said[-600:])
        await finish(b, errs)


async def quiet_cards(pg, b, errs, t, u, slot, head):
    """A motor below the sensor's noise: both cards say so and claim nothing."""
    check("quiet: the report tile says not measurable", "not measurable" in head, head)
    await pg.click(slot)
    await pg.wait_for_selector(CARD_T + " [data-ext=proof]", timeout=10000)
    c = t["chips"]["chip"]
    verdict = await pg.inner_text(CARD_T + " [data-ext=verdict]")
    check("quiet: the verdict says not measurable and what would have been needed",
          "Not measurable here" in verdict and "would have to be above about" in verdict
          and "does not show the motor is quiet" in verdict, verdict)
    card = await pg.inner_text(CARD_T)
    check("quiet: no worst flow, no frequency named", "Where it is worst" not in card
          and c["worst"] == [])
    det = await pg.inner_text(CARD_T + " [data-ext=detect]")
    check("quiet: the detection floor and the way to lower it",
          "above about %.0f mm/s²" % c["detect"] in det and "Nothing was" in det
          and "Long, more sensitive" in det, det)
    rows = await pg.evaluate(SPEED_ROWS, CARD_T)
    check("quiet: by wall speed every row says nothing detected, with what the sensor could have hidden; none is marked",
          len(rows) == len(c["by_speed"]) > 0 and c.get("quietest") is None and c.get("resonance") is None
          and all(r[2] == "nothing detected (below about %s)" % um_text(x["floor_um"]) and r[3] == "–"
                  for r, x in zip(rows, c["by_speed"]))
          and await pg.locator(CARD_T + " [data-ext=resonance]").count() == 0
          and await pg.locator(CARD_T + " [data-ext=qmark]").count() == 0, rows[:3])
    await pg.locator(CARD_T).screenshot(path=os.path.join(SHOTS, "card_vibration_quiet.png"))
    await back(pg)
    slot = "#expReports [data-rep=ex_exttune]"
    await pg.wait_for_selector(slot + ":not([disabled])", timeout=20000)
    check("quiet: the tuning tile says nothing can be compared",
          "nothing can be compared" in await pg.inner_text(slot))
    await pg.click(slot)
    await pg.wait_for_selector(CARD_U + " [data-ext=tverdict]", timeout=10000)
    verdict = await pg.inner_text(CARD_U + " [data-ext=tverdict]")
    check("quiet: the tuning verdict",
          "not measurable with this sensor, so nothing can be compared" in verdict
          and "No driver setting was tried" in verdict
          and "it would have had to be above about" in verdict, verdict)
    check("quiet: no lever lines, no table, no Use…, and the driver was put back",
          await pg.locator(CARD_U + " .ext-lever").count() == 0
          and await pg.locator(CARD_U + " table").count() == 0
          and await pg.locator(CARD_U + " button[data-xs]").count() == 0
          and "every driver setting was put back"
          in await pg.inner_text(CARD_U + " [data-ext=tafter]"))
    await pg.locator(CARD_U).screenshot(path=os.path.join(SHOTS, "card_tune_quiet.png"))
    await finish(b, errs)


def mock_state():
    req = urllib.request.Request("http://127.0.0.1:%d/printer/motioncal/extruder_info" % PORT,
                                 data=b"{}", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.loads(r.read())
    return ((d.get("result") or d).get("tune") or {}).get("state", {}).get("mode")


asyncio.run(main())
