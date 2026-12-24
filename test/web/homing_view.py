"""Sensorless homing tuning: its own tab since 0.40.3 (0.40.0 to 0.40.2: on the
Experimental tab).

Usage: homing_view.py PORT DATA_DIR [none|sgt]

Normal (mock printer: X sensorless on a TMC2209 with TMC autotune, Y on a
switch):
  the tab: in the menu right after Drivers, gone from Experimental (no start
  button, no report tile); what the test does; the axes (X with its findings
  and its CoolStep line, Y greyed out with the reason); the run form (option
  help; a speed or current the command would refuse keeps Start greyed out
  with the reason; how many moves to expect, from the printer's own `expect`);
  help on the tab and on every card;
  the confirmation box (the warning in plain words, the emergency stop, what
  will run; no fixed "about 40" and no "not run on a real printer");
  the result card (grade pill, the window as a bar, the room on both sides,
  cold or warm, CoolStep, the figures, the settings around homing, every
  trial); the Use… dialog (range check, both config sections named, waiting
  list, one save); a result measured at another speed, current or
  acceleration is shown but not offered; a window of one value (both values
  side by side); a test that was stopped says what to do next; a test that
  found a wiring fault reports the reason; the position of the other axis and
  the start of the trials (0.42.0: the fields, what is refused, what is sent,
  the card, results without them); earlier runs; the commands that
  are sent; every theme; phone width;
  the four runs made on real printers (test/web/fixtures/homing_0402_*.json):
  Voron 2.4 narrow (the clean value and the value beside it side by side, no
  "only value that works" wording, keeping the current value needs no
  change), Voron 0.2 X moderate, Voron 0.2 Y comfortable, CoolStep on / off /
  set but unable to act; a result stored by 0.40.2 (worked out again when
  the page reads it; shown as stored where that cannot be done; History
  shows the new line), a printer answer as 0.40.2 gave it, a test that broke
  off, a result measured at a speed the printer no longer homes at; the
  confirmation box opens with Cancel in focus (Enter neither starts the test
  nor sends an emergency stop).
"none" (mock started with MOCK_HOMING=none): no axis can be tuned, so Start
is greyed out and the tab says why.
"sgt" (MOCK_HOMING=sgt): X on a TMC5160 with TMC autotune: the scale runs the
other way, and the CoolStep note is on the axis, the card and in Use….

The simulated runs are written here by MotionCal's own search against its
simulated axis (test/web/mock_homing.py), not typed in; the real runs come
from the fixtures and go through MotionCal's own analysis.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import re
import sys
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_homing                               # noqa: E402
from motioncal import exp_homing as hm          # noqa: E402,F401

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
NONE = len(sys.argv) > 3 and sys.argv[3] == "none"
SGT = len(sys.argv) > 3 and sys.argv[3] == "sgt"
SHOTS = os.environ.get("MC_SHOTS", "/tmp/homing_shots")
START = os.environ.get("MC_THEME") or "instrument"      # the theme every load starts in
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
RUN, RUN_SPEED, RUN_FAULT = "20270102-130000", "20270102-130500", "20270102-131000"
RUN_CUR, RUN_ACC, RUN_ONE, RUN_STOP = ("20270102-130600", "20270102-130700",
                                       "20270102-130800", "20270102-130900")
# the real runs, written with ids of their own so that they are the newest
V24, V24_ACC, V24_OLD = "20270103-100000", "20270103-090000", "20270105-100000"
V02_X, V02_Y, V02_X_OLD = "20270104-100000", "20270104-110000", "20270106-100000"
V24_BARE, V24_CUT, V24_75 = "20270105-110000", "20270107-100000", "20270108-100000"
FAILS = []
NAV = "nav button[data-tab=homing]"
SEC = "#t-homing"
GO = "#homGo"


def card_of(axis="x"):
    return SEC + " [data-hom-res=%s]" % axis


CARD = card_of("x")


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


# ---- colours (as test/web/themes.py works them out) ----------------------
def rgb(text):
    m = re.match(r"rgba?\(([^)]+)\)", text or "")
    if not m:
        return None
    parts = [p for p in re.split(r"[ ,/]+", m.group(1).strip()) if p]
    return tuple(float(x) for x in parts[:3])


def lum(c):
    def ch(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def ratio(fg, bg):
    a, b = lum(fg), lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


# ---- page helpers ----------------------------------------------------------
async def open_tab(pg, run=None, axis="x", info=True):
    """Load the page, open the tab from the menu and wait for its parts."""
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    await pg.click(NAV)
    await pg.wait_for_selector(GO, timeout=20000)
    if info:
        await pg.wait_for_function("() => !!homInfoC", timeout=15000)
    if run:
        await wait_run(pg, run, axis)
    await pg.wait_for_timeout(200)


async def wait_run(pg, run, axis="x"):
    await pg.wait_for_function(
        "([s, id]) => { const c = document.querySelector(s); return !!c && c.textContent.includes('Run ' + id) }",
        arg=[card_of(axis), run], timeout=20000)


async def tab_text(pg):
    return await pg.inner_text(SEC)


async def clean(pg, what):
    """Nothing of the old label, and nothing half-filled, anywhere on the tab."""
    t = await tab_text(pg)
    bad = [w for w in ("real printer", "undefined", "NaN", "[object") if w.lower() in t.lower()]
    check("%s: no 'real printer' wording and nothing half-filled on the tab" % what, not bad, bad)


async def pills(pg):
    """The three grade pills, drawn by the page's own function: text colour
    against the pill's background, and what the dot looks like."""
    return await pg.evaluate("""() => { const box = document.createElement('div'); box.id = 'pillProbe';
        box.innerHTML = ['narrow', 'moderate', 'comfortable'].map(g => homPill({grade: g})).join('');
        document.querySelector('#t-homing .card').appendChild(box);
        const out = [...box.querySelectorAll('.pill')].map(p => { const cs = getComputedStyle(p), d = getComputedStyle(p, '::before');
            return {grade: p.dataset.homGrade, text: p.textContent, color: cs.color, bg: cs.backgroundColor,
                    dot: d.backgroundColor + ' ' + d.backgroundImage, dotw: d.width} });
        box.remove(); return out }""")


def check_pills(theme, ps):
    low = [(p["grade"], round(ratio(rgb(p["color"]), rgb(p["bg"])), 2)) for p in ps
           if not rgb(p["color"]) or not rgb(p["bg"]) or ratio(rgb(p["color"]), rgb(p["bg"])) < 4.5]
    check("%s: the three grade pills are readable (text against pill, 4.5 or better)" % theme,
          [p["text"] for p in ps] == ["Narrow", "Moderate", "Comfortable"] and not low, (ps, low))
    check("%s: each grade has its own dot, and the word says it without the colour" % theme,
          len(set(p["dot"] for p in ps)) == 3 and all(p["dotw"] == "9px" for p in ps), [p["dot"] for p in ps])


async def shot(pg, sel, name):
    try:
        await pg.locator(sel).first.screenshot(path=os.path.join(SHOTS, name))
    except Exception as e:                       # a picture is not a result
        print("NOTE no screenshot %s: %s" % (name, str(e)[:120]))


async def help_checks(pg):
    """As help_view.py does for the other tabs: an ⓘ on the tab and on every
    card, each opening a panel that says something."""
    check("'About this tab' button", await pg.locator(SEC + " > .tabhelp .hbtn").count() == 1)
    missing = await pg.evaluate("""s => [...document.querySelectorAll(s + ' .card > h2')]
        .filter(h => !h.querySelector('.hbtn')).map(h => h.textContent.trim().slice(0, 40))""", SEC)
    check("every card on the tab has an ⓘ", missing == [], missing)
    await pg.click(SEC + " > .tabhelp .hbtn")
    await pg.wait_for_timeout(200)
    box = pg.locator(SEC + ' .helpbox[data-helpbox="tab_homing"]')
    tab_help = await box.inner_text() if await box.count() == 1 else ""
    check("tab help opens and explains stall sensitivity in plain words",
          len(tab_help) > 200 and "stall sensitivity" in tab_help and "Looking changes nothing" in tab_help
          and "SGTHRS on a TMC2209" in tab_help, tab_help[:200])
    keys = await pg.evaluate("s => [...new Set([...document.querySelectorAll(s + ' .hbtn[data-hkey]')].map(b => b.dataset.hkey))]", SEC)
    for k in keys:
        if k != "tab_homing":
            await pg.evaluate("([s, k]) => document.querySelector(s + ' .hbtn[data-hkey=\"' + k + '\"]').click()", [SEC, k])
            await pg.wait_for_timeout(120)
    opened = await pg.evaluate("s => [...document.querySelectorAll(s + ' .helpbox')].map(b => [b.dataset.helpbox, b.textContent.length])", SEC)
    short = [k for k, n in opened if n < 80]
    check("the cards' help panels open, none empty",
          set(["tab_homing", "hom_about", "hom_axes", "hom_run", "hom_result", "hom_runs"]) <= set(k for k, _ in opened)
          and not short, (keys, opened))
    helps = await pg.evaluate("s => [...document.querySelectorAll(s + ' .helpbox')].map(b => b.textContent).join(' ')", SEC)
    check("no help text speaks of a real printer, or of the Experimental tab",
          "real printer" not in helps.lower() and "experimental" not in helps.lower(), helps[:200])
    check("result help: the grades, the two values side by side, cold or warm, what the test cannot tell",
          "Narrow: the range that works, from its least to its most sensitive value, is under 5" in helps
          and "Moderate" in helps and "MotionCal's own choice" in helps
          and "Two values side by side." in helps and "keeping the value you already have needs no change" in helps
          and "Cold or warm." in helps and "most sensitive on the left" in helps and "cannot hear the axis" in helps
          and "another speed, current or acceleration than the printer really homes with" in helps, helps[:300])
    check("result help: Klipper's documentation is quoted for what it says (may, not usually; no reason it does not give)",
          "Klipper's documentation says a range under about 5 may result in unstable homing" in helps
          and "a faster homing speed may increase the range" in helps and "usually" not in helps
          and "calls unstable" not in helps, helps[:300])
    check("result help: one motor step period is explained, and its band is said to be MotionCal's own choice",
          "One motor step period is one electrical period of the motor: four full steps" in helps
          and "from 0.8 to under 1.5 periods" in helps and "this band is MotionCal's own choice" in helps
          and "reached the end (not judged)" in helps)
    check("result help: the repeat figures, the past-tense list, results of earlier versions; no console command to type",
          "the largest difference between two of them" in helps and "the standard deviation" in helps
          and "When this run was made." in helps and "is worked out again from its stored trial moves" in helps
          and "MOTIONCAL_ANALYZE" not in helps and "Both ends of the range were found by search" in helps)
    for k in keys:
        await pg.evaluate("([s, k]) => document.querySelector(s + ' .hbtn[data-hkey=\"' + k + '\"]').click()", [SEC, k])
        await pg.wait_for_timeout(60)
    check("all help panels close again", await pg.locator(SEC + " .helpbox").count() == 0)


async def not_on_experimental(pg):
    await pg.click("nav button[data-tab=exp]")
    await pg.wait_for_selector("#expActs button", timeout=20000)
    await pg.wait_for_timeout(1200)
    text = await pg.inner_text("#t-exp")
    check("Experimental: no start button and no report tile for sensorless homing",
          await pg.locator("#expActs [data-exp=hom]").count() == 0
          and await pg.locator("#expReports [data-rep=ex_homing]").count() == 0
          and "sensorless" not in text.lower(), text[:300])
    check("Experimental: the other tests are still offered",
          await pg.locator("#expActs [data-exp=tune]").count() == 1
          and not await pg.locator("#expActs [data-exp=tune]").is_disabled())
    await pg.click(NAV)
    await pg.wait_for_selector(GO, timeout=20000)


async def finish(b, errs):
    check("no page errors", not errs, errs)
    await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


async def main():
    res = None
    mock_homing.set_mode(DATA, None)
    if not NONE:
        res = mock_homing.make_run(DATA, RUN)["experimental"]["homing"]["x"]
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)

        if NONE:
            await open_tab(pg)
            check("none: the tab is reachable from the menu", await pg.locator(SEC).is_visible())
            check("none: Start is greyed out", await pg.is_disabled(GO))
            why = await pg.inner_text("#homGoWhy")
            check("none: the tab says why",
                  why == "Greyed out: no axis homes sensorless on a driver that can be tuned.", why)
            rows = [await pg.inner_text("#homAxes [data-hom-ax=%s]" % a) for a in "xy"]
            check("none: each axis has its own reason", "cannot be tuned" in rows[0] and "no StallGuard" in rows[0]
                  and "switch" in rows[1], rows)
            opts = await pg.eval_on_selector_all("#homAxis option", "els => els.map(e => [e.value, e.disabled])")
            check("none: no axis can be chosen", opts == [["X", True], ["Y", True]], opts)
            check("none: the result card says nothing has been run",
                  "No sensorless homing test has been run yet" in await pg.inner_text("#homResults")
                  and "None yet" in await pg.inner_text("#homEarlier"))
            await help_checks(pg)
            await clean(pg, "none")
            await not_on_experimental(pg)
            await finish(b, errs)

        if SGT:
            await sgt(pg, res, errs)
            await finish(b, errs)

        # ---- the tab in the menu
        await open_tab(pg, RUN)
        order = await pg.eval_on_selector_all("nav button[data-tab]", "els => els.map(e => e.dataset.tab)")
        check("the menu has Sensorless homing right after Drivers",
              "homing" in order and order[order.index("homing") - 1] == "drivers"
              and (await pg.inner_text(NAV)).strip() == "Sensorless homing", order)
        check("the tab is open and marked in the menu",
              await pg.locator(SEC).is_visible() and "on" in (await pg.get_attribute(NAV, "class") or "").split())
        heads = await pg.eval_on_selector_all(SEC + " .card > h2", "els => els.map(e => e.firstChild.textContent.trim())")
        check("the tab holds: what the test does, the axes, the run form, the result, earlier runs",
              heads == ["Sensorless homing", "Your axes", "Run the test", "Result for X", "Earlier runs"], heads)
        await clean(pg, "first view")

        # ---- what the test does
        intro = await pg.inner_text(SEC + " .hom-intro")
        check("the first card says what the test is for, in plain words",
              "Finds the stall sensitivity at which an axis homes without a switch" in intro
              and "Looking at this page changes nothing" in intro, intro[:300])
        about = await pg.inner_text(SEC + " .hom-intro details.ahelp")
        check("About this test: many moves reach the end (not 'most'), both axes homed on CoreXY, no first-time setup",
              "About this test" in about and "Klipper's documentation" in about
              and "Many of the trial moves reach the end of travel at homing speed" in about
              and "most of" not in (await tab_text(pg)).lower()
              and "on a CoreXY printer both X and Y" in about
              and "setting up sensorless homing for the first time is not part of it" in about, about)
        await help_checks(pg)

        # ---- the axes
        x = await pg.inner_text("#homAxes [data-hom-ax=x]")
        check("X is described: driver, value now, both ends of the scale, homing speed",
              "tmc2209 stepper_x" in x and "SGTHRS is 90 now" in x and "255 is the most sensitive, 0 the least" in x
              and "homes at 40 mm/s toward the maximum" in x and "StallGuard4" in x, x)
        check("X: what Klipper's documentation asks for is checked",
              "homing_retract_dist is 5; it must be 0" in x, x)
        check("X: TMC autotune and CoreXY are pointed out",
              "TMC autotune is set up for stepper_x" in x and "sg4_thrs in [autotune_tmc stepper_x]" in x
              and "CoreXY" in x, x)
        cool = await pg.inner_text("#homAxes [data-hom-cool=x]")
        check("X: one CoolStep line; on a TMC2209 in SpreadCycle it cannot act, and nothing is said about saving",
              await pg.locator("#homAxes [data-hom-cool=x]").count() == 1 and "cannot act" in cool
              and "only in StealthChop" in cool and "while printing" not in x, cool)
        y = await pg.inner_text("#homAxes [data-hom-ax=y]")
        check("Y is listed greyed out with the reason",
              "cannot be tuned: this axis homes on a switch" in y
              and "off" in (await pg.get_attribute("#homAxes [data-hom-ax=y]", "class")), y)

        # ---- the run form
        opts = await pg.eval_on_selector_all("#homAxis option", "els => els.map(e => [e.value, e.disabled, e.selected, e.textContent])")
        check("axis list: X chosen, Y cannot be chosen",
              opts == [["X", False, True, "X"], ["Y", True, False, "Y (cannot be tuned)"]], opts)
        helps = ["hm_axis", "hm_px", "hm_py", "hm_dist", "hm_sx", "hm_sy", "hm_rep", "hm_spd", "hm_acc", "hm_cur", "hm_mar", "tag"]
        missing = [h for h in helps if await pg.locator("#homOpts [data-fh=%s]" % h).count() != 1]
        check("every option has its help", not missing, missing)
        await pg.click("#homOpts [data-fh=hm_mar]")
        await pg.wait_for_timeout(300)
        check("option help opens", "pushes against the frame for this distance and no further" in await pg.inner_text("#homOpts"))
        await pg.click("#homOpts [data-fh=hm_mar]")
        check("there is no first-time setup box",
              await pg.locator("#homAtEnd").count() == 0 and await pg.locator("#homOpts input[type=checkbox]").count() == 0)
        exp = await pg.inner_text("#homExpect")
        want = await pg.evaluate("() => homAxes().x.expect")
        check("the form says how many moves to expect, from the printer's own estimate",
              want["moves_typical"] == [20, 84] and exp.startswith("About 20 to 84 trial moves (%d at most), about %d to %d minutes"
                                                                 % (want["moves_max"], want["minutes"][0], want["minutes"][1]))
              and "for this axis, many of them into the end of its travel at homing speed" in exp
              and "about 40" not in exp, (exp, want))
        check("Start is available with the fields empty",
              not await pg.is_disabled(GO) and await pg.inner_text("#homWhy") == ""
              and await pg.inner_text("#homGoWhy") == "")
        off = await pg.evaluate("""() => { const was = printer.toolhead.homed_axes; printer.toolhead.homed_axes = "z";
            homFormCheck(); const d = [document.getElementById('homGo').disabled, document.getElementById('homGoWhy').textContent];
            printer.toolhead.homed_axes = was; homFormCheck(); return [d, document.getElementById('homGo').disabled] }""")
        check("Start needs a homed printer (the axis must already home), and says so",
              off[0][0] is True and "not homed" in off[0][1] and "home the printer first" in off[0][1] and off[1] is False, off)
        # a speed or a current the command would refuse: said here, Start greyed out
        sp, cu = "#homOpts [data-exp=hm_spd]", "#homOpts [data-exp=hm_cur]"
        ph = [await pg.get_attribute(sp, "placeholder"), await pg.get_attribute(cu, "placeholder")]
        check("the fields show what is allowed",
              ph == ["40 (20 to 80 allowed)", "as it is now (0.70 at most)"], ph)
        for val in ("100", "10", "2000"):
            await pg.fill(sp, val)
            why = await pg.inner_text("#homWhy")
            check("speed %s is refused on the form with the reason" % val,
                  await pg.is_disabled(GO) and "Homing speed must be from 20 to 80 mm/s" in why
                  and "half to twice this axis' homing_speed (40 mm/s)" in why and "never above 150 mm/s" in why, why)
        await pg.fill(sp, "80")
        check("a speed inside the bounds is accepted", not await pg.is_disabled(GO) and await pg.inner_text("#homWhy") == "")
        await pg.fill(sp, "")
        for val in ("7", "0.8"):
            await pg.fill(cu, val)
            why = await pg.inner_text("#homWhy")
            check("current %s is refused on the form with the reason" % val,
                  await pg.is_disabled(GO)
                  and "Motor current may not be above the run_current in printer.cfg (0.70 A)" in why, why)
        await pg.fill(cu, "0.7")
        check("the configured current is accepted", not await pg.is_disabled(GO))
        await pg.fill(cu, "")
        await pg.click("#homOpts [data-fh=hm_spd]")
        await pg.wait_for_timeout(300)
        check("the speed help names the bounds",
              "half to twice your homing_speed, and never above 150 mm/s" in await pg.inner_text("#homOpts"))
        await pg.click("#homOpts [data-fh=hm_spd]")
        await shot(pg, SEC, "tab_%s.png" % START)

        # ---- the confirmation box
        posts = []
        pg.on("request", lambda r: posts.append(r.url.split("127.0.0.1:%d" % PORT)[-1]) if r.method == "POST" else None)
        await pg.click(GO)
        await pg.wait_for_selector("#confirm[open]")
        await pg.wait_for_timeout(200)
        focus = await pg.evaluate("() => [document.activeElement.id, document.activeElement.textContent.trim(),"
                                  " document.activeElement.hasAttribute('data-estop')]")
        check("the box opens with Cancel in focus, not the emergency stop button", focus == ["cfNo", "Cancel", False], focus)
        n = len(posts)
        await pg.keyboard.press("Enter")
        await pg.wait_for_timeout(1200)
        state = mock("/printer/objects/query?webhooks")["result"]["status"]["webhooks"]["state"]
        after = posts[n:]
        check("Enter right after the box opens closes it: no emergency stop, nothing started",
              await pg.locator("#confirm[open]").count() == 0 and not sent("MOTIONCAL_TUNE_HOMING")
              and not any("emergency_stop" in u or "motioncal/run" in u for u in after) and state == "ready", (after, state))
        await pg.click(GO)
        await pg.wait_for_selector("#confirm[open]")
        dlg = await pg.inner_text("#confirm")
        check("the box names the axis and says in plain words what the test does to the printer",
              "Sensorless homing tuning · axis X" in dlg and "Only the X axis moves" in dlg
              and "Take everything off its rail and out of its path" in dlg
              and "drives the carriage into the end of its travel on purpose" in dlg
              and "pushes the motor against the frame for a few millimetres" in dlg, dlg[:400])
        ban = await pg.inner_text("#homBanner")
        check("the box says how many moves to expect from the printer's estimate, not the old fixed figures",
              "Expect 20 to 84 trial moves" in ban and ("%d moves" % want["moves_max"]) in ban
              and "about 40" not in ban and "60 at most" not in ban and "In simulation" not in ban
              and "Many of the others run into the end of travel at homing speed" in ban and "Most" not in ban
              and "Some of those stop late or not at all" in ban, ban)
        check("the box says the axis must already home",
              "The axis must already home sensorless; first-time setup is not part of this version" in ban, ban)
        check("the box keeps the safety sentence and carries no 'not run on a real printer' sentence",
              "real printer" not in dlg.lower() and await pg.locator("#homNotYet").count() == 0
              and "Stay at the printer with the emergency stop in reach, and make sure the carriage can reach its end freely" in ban,
              dlg[:600])
        check("emergency stop in the box", await pg.locator("#confirm [data-estop]").is_visible())
        cx = await pg.inner_text("#homCfAxis")
        check("the box shows the chosen axis with its findings, and that every option is at its default",
              "tmc2209 stepper_x" in cx and "SGTHRS is 90 now" in cx and "homing_retract_dist is 5" in cx
              and "Every option is left at its default." in await pg.inner_text("#homCfOpts"), cx)
        check("Start and Cancel are the only ways on",
              (await pg.inner_text("#cfYes")).strip() == "Start" and not await pg.is_disabled("#cfYes"))
        await shot(pg, "#confirm", "dialog_%s.png" % START)
        await pg.click("#confirm button[value=no]")
        await pg.wait_for_timeout(300)
        check("cancel sends nothing", not sent("MOTIONCAL_TUNE_HOMING"))

        # ---- the result card
        card = await pg.inner_text(CARD)
        check("card: axis, driver and run; no label",
              "Result for X" in card and "tmc2209 stepper_x" in card and "Run " + RUN in card
              and "real printer" not in card.lower() and await pg.locator(SEC + " .hom-tag").count() == 0, card[:300])
        check("card: the grade is a pill with the word",
              res["grade"] == "comfortable"
              and (await pg.inner_text(CARD + " .pill[data-hom-grade=comfortable]")).strip() == "Comfortable", res["grade"])
        check("card: the recommendation and the window in words, with the printer's verdict",
              "Recommended: SGTHRS 87" in card and "from 70 (least sensitive) to 120 (most sensitive)" in card
              and "51 values work" in card and res["verdict"] in card, card[:500])
        mg = await pg.inner_text(CARD + " [data-hom-margins=x]")
        check("card: the room on both sides of the recommended value",
              res["margins"] == {"less": 17, "more": 33}
              and mg == "Room around the recommended value: 17 counts to the least sensitive value that worked, 33 to the most sensitive.", mg)
        segs = await pg.eval_on_selector_all(CARD + " svg.hom-bar rect", """els => els.map(e => [e.dataset.homSeg,
            +e.getAttribute('x'), +e.getAttribute('width')])""")
        kinds = [s[0] for s in segs]
        check("bar: false triggers | works | never, most sensitive on the left",
              kinds == ["none", "end", "early"] and segs[2][1] < segs[1][1] < segs[0][1], segs)
        total = sum(s[2] for s in segs)
        check("bar: the stretches are drawn to scale",
              abs(segs[1][2] / total - 50 / 255.) < 0.01 and abs(segs[2][2] / total - 135 / 255.) < 0.01, segs)
        bar = await pg.evaluate("Array.from(document.querySelectorAll('%s svg.hom-bar text')).map(t => t.textContent).join(' | ')" % CARD)
        check("bar: recommended value, value at test time and the ends are marked",
              "recommended: 87" in bar and "at test time: 90" in bar
              and all(v in bar.split(" | ") for v in ("255", "0", "120", "70")), bar)
        check("card: the conditions of the test",
              "Tested at 40 mm/s (your homing_speed), 10000 mm/s², 0.70 A (run current)" in card
              and "starting 60 mm from the end and pushing at most 3.0 mm past it" in card, card)
        n = len(res["trials"])
        check("card: trial counts add up",
              ("%d trial moves" % n) in card and ("Every trial move (%d)" % n) in card, card[-400:])
        c = res["counts"]
        reached = n - c["early"]
        check("card: says how many trial moves ran into the end of travel",
              ("%d trial moves, of which %d ran into the end of travel" % (n, reached)) in card
              and reached > n / 2, (n, c))
        rp = await pg.inner_text(CARD + " [data-hom-repeat=x]")
        um = lambda mm, within=False: ("1" if within else "under 1") if mm < 0.001 else "%.0f" % (mm * 1000)   # noqa: E731
        check("card: how far apart the repeated stops lay (largest difference), and their typical spread by name",
              res.get("repeat_mm") is not None and res.get("repeat_range_mm") is not None
              and res["repeat_range_mm"] >= res["repeat_mm"]
              and rp == "The %d repeated stops at the recommended value lay within %s µm of each other (typical spread %s µm, "
              "the standard deviation)." % (res["repeat_n"], um(res["repeat_range_mm"], True), um(res["repeat_mm"]))
              and "agreed to within" not in card, (rp, res.get("repeat_mm"), res.get("repeat_range_mm")))
        th = await pg.inner_text(CARD + " [data-hom-thermal=x]")
        check("card: cold or warm, in the printer's words",
              res["thermal"]["state"] == "cold" and th == res["thermal"]["text"] and "printer cold (bed 24 °C)" in th
              and "24 C" not in card, th)
        cool = await pg.inner_text(CARD + " [data-hom-cool=x]")
        check("card: one CoolStep line for a motor on which it cannot act, and no word on saving",
              await pg.locator(CARD + " [data-hom-cool=x]").count() == 1 and res["coolstep"]["state"] == "idle"
              and "cannot act" in cool and "while printing" not in card.replace("before printing", ""), cool)
        check("card: both axes were homed again (CoreXY)", "Afterwards X and Y were homed again." in card)
        check("card: what the driver holds now", "In the driver now: SGTHRS 90" in card)
        check("card: the settings stored with the run are headed in the past tense, with their source",
              (await pg.inner_text(CARD + " [data-hom-then=x]")).strip() == "When this run was made"
              and "The settings around homing as they were then." in card and "shows them as they are now" in card
              and "homing_retract_dist is 5" in card and "Klipper documentation" in card
              and "usually" not in card, card[-900:])
        await pg.click(CARD + " details summary")
        rows = await pg.locator(CARD + " details table tr").count()
        check("card: every trial is listed", rows == n + 1, rows)
        tr = await pg.inner_text(CARD + " details table")
        check("card: trials say what happened in plain words",
              "stopped early (false trigger)" in tr and "reference stop" in tr and "stopped late" in tr
              and "reached the end (not judged)" in tr, tr[:300])
        check("earlier runs: none yet, said in words", "None yet" in await pg.inner_text("#homEarlier"))

        # ---- every theme
        for theme in THEMES:
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(500)
            await wait_run(pg, RUN)
            fills = await pg.eval_on_selector_all(CARD + " svg.hom-bar rect", "els => els.map(e => getComputedStyle(e).fill)")
            ink = await pg.evaluate("getComputedStyle(document.querySelector('%s svg.hom-bar text.v')).fill" % CARD)
            bg = await pg.evaluate("getComputedStyle(document.querySelector('%s')).backgroundColor" % CARD)
            check("%s: the bar takes its colours from the theme" % theme,
                  len(set(fills)) == 3 and all(f.startswith("rgb") for f in fills) and ink != bg, (fills, ink, bg))
            check_pills(theme, await pills(pg))
            wide = await pg.evaluate("() => document.documentElement.scrollWidth - innerWidth")
            check("%s: the tab does not run off sideways" % theme, wide <= 1, wide)
            await shot(pg, CARD, "card_%s.png" % theme)
        await pg.evaluate("t => setTheme(t)", START)
        await pg.wait_for_timeout(400)
        await wait_run(pg, RUN)

        # ---- Use…
        use = pg.locator(CARD + " [data-hom-use=x]")
        check("Use… is offered on the recommended value",
              await use.count() == 1 and not await use.is_disabled() and (await use.inner_text()).strip() == "Use SGTHRS 87…")
        await use.click()
        await pg.wait_for_selector("#xsDlg[open]")
        check("Use dialog names the axis", "Homing sensitivity for X" in await pg.inner_text("#xsTitle"))
        body = await pg.inner_text("#xsBody")
        check("Use dialog: the value, the window and both places it is written to",
              await pg.input_value("#xsHom") == "87" and "worked from 70 to 120" in body
              and "[tmc2209 stepper_x] driver_sgthrs" in body and "[autotune_tmc stepper_x] sg4_thrs" in body
              and "TMC autotune sets the driver from there" in body, body)
        check("Use dialog: watch the axis afterwards, without a label",
              "After using a value, home the axis several times and watch it" in body and "real printer" not in body.lower(), body)
        check("no narrow warning and no CoolStep warning for a wide window on a TMC2209",
              await pg.locator("#xsHomNarrow").count() == 0 and await pg.locator("#xsHomCool").count() == 0
              and await pg.locator("#xsHomBeside").count() == 0)
        check("Use dialog shows what will be sent",
              "SET_TMC_FIELD STEPPER=stepper_x FIELD=sgthrs VALUE=87" in await pg.inner_text("#xsWill"))
        check("emergency stop in the Use dialog", await pg.locator("#xsDlg [data-estop]").is_visible())
        await pg.fill("#xsHom", "130")
        check("a value outside the tested window is pointed out",
              "130 is outside the range that worked in the test (70 to 120)" in await pg.inner_text("#xsHomWarn"))
        check("it can still be used (the user decides)", not await pg.is_disabled("#xsApply"))
        await pg.fill("#xsHom", "300")
        check("a value the driver cannot hold is refused",
              await pg.is_disabled("#xsApply") and await pg.is_disabled("#xsSave")
              and "whole number from 0 to 255" in await pg.inner_text("#xsHomWarn"))
        await pg.fill("#xsHom", "87")
        check("apply button offers the waiting list", (await pg.inner_text("#xsApply")).strip() == "Use now, save later")
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        barx = await pg.inner_text("#pendBar")
        check("the value is on the waiting list", "X homing sensitivity: SGTHRS 87" in barx, barx)
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
        ap = sent("MOTIONCAL_HOMING_APPLY")
        check("the command sent, with the speed the value was measured at", len(ap) == 1 and "AXIS=X" in ap[0]
              and "VALUE=87" in ap[0] and "TESTED_AT=40" in ap[0].split()
              and "QUEUE=1" in ap[0] and "SAVE=1" not in ap[0], ap)
        await pg.click("#cfgResOk")
        await pg.wait_for_function(
            "(document.querySelector('%s')||{textContent:''}).textContent.includes('87 is waiting to be saved')" % CARD,
            timeout=15000)
        card = await pg.inner_text(CARD)
        check("the card shows the new value in the driver and that it waits",
              "In the driver now: SGTHRS 87" in card and "87 is waiting to be saved" in card)
        check("the axis row follows", "SGTHRS is 87 now" in await pg.inner_text("#homAxes [data-hom-ax=x]"))
        await pg.click("#pendSave")
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('Saved and confirmed')", timeout=20000)
        check("one save for the list, confirmed after the restart",
              "X homing sensitivity: SGTHRS 87" in await pg.inner_text("#cfgResult"))
        await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
        await pg.click("#cfgResOk")
        rec = json.load(open(os.path.join(DATA, "cfg_last.json")))
        check("both sections were handed to the save",
              rec["want"] == {"tmc2209 stepper_x": {"driver_sgthrs": 87},
                              "autotune_tmc stepper_x": {"sg4_thrs": 87}}, rec["want"])

        # ---- put back
        await pg.click(NAV)
        await wait_run(pg, RUN)
        await pg.wait_for_selector(CARD + " [data-hom-use=x]:not([disabled])", timeout=15000)
        await pg.click(CARD + " [data-hom-use=x]")
        await pg.wait_for_selector("#xsDlg[open]")
        await pg.fill("#xsHom", "100")
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
        await pg.click("#pendDiscard")
        await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
        check("putting the list back restores the driver's value", mock_value() == 87, mock_value())

        # ---- phone width
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(500)
        await wait_run(pg, RUN)
        wide = await pg.evaluate("""() => { const c = document.querySelector('%s'); const r = c.getBoundingClientRect();
            const bar = c.querySelector('svg.hom-bar').getBoundingClientRect();
            const f = document.querySelector('#homOpts').getBoundingClientRect();
            return [r.right, bar.right, f.right, innerWidth] }""" % CARD)
        check("the card, its bar and the form fit a 390 px window",
              wide[0] <= wide[3] + 1 and wide[1] <= wide[3] + 1 and wide[2] <= wide[3] + 1, wide)
        await pg.screenshot(path=os.path.join(SHOTS, "tab_390.png"), full_page=True)
        await pg.set_viewport_size({"width": 1300, "height": 950})

        # ---- a result measured at another speed is shown, not offered
        mock_homing.make_run(DATA, RUN_SPEED, speed=60.0)
        await open_tab(pg, RUN_SPEED)
        card = await pg.inner_text(CARD)
        btn = pg.locator(CARD + " [data-hom-use=x]")
        check("another speed: the newer run is shown with the speed pointed out",
              "Run " + RUN_SPEED in card and "Tested at 60 mm/s (your homing_speed is 40 mm/s)" in card, card[:300])
        check("another speed: Use… is greyed out with the reason",
              await btn.count() == 1 and await btn.is_disabled()
              and "Greyed out: tested at 60 mm/s, but the printer homes at 40 mm/s" in card, card)
        old = await pg.inner_text("#homEarlier")
        check("earlier runs: the first run is listed now, with its window, grade and conditions",
              RUN in old and "SGTHRS 87 recommended, works from 70 to 120" in old and "Comfortable" in old
              and "40 mm/s, 0.70 A (run current)" in old and "cold" in old
              and await pg.locator("#homEarlier [data-hom-show]").count() == 1, old)

        # ---- the same for another current and another acceleration
        for run, kw, words in (
                (RUN_CUR, {"current": 0.5}, ("0.50 A (CURRENT=)", "Greyed out: tested at 0.50 A, but nothing in "
                                             "printer.cfg shows this axis homing at another current than 0.70 A")),
                (RUN_ACC, {"accel": 4000.0}, ("4000 mm/s²", "Greyed out: tested at 4000 mm/s², but nothing in "
                                              "printer.cfg shows this axis homing at another acceleration than "
                                              "10000 mm/s²"))):
            mock_homing.make_run(DATA, run, **kw)
            await open_tab(pg, run)
            card = await pg.inner_text(CARD)
            btn = pg.locator(CARD + " [data-hom-use=x]")
            check("%s: shown with its conditions, Use… greyed out with the reason" % list(kw)[0],
                  "Run " + run in card and words[0] in card and words[1] in card
                  and await btn.count() == 1 and await btn.is_disabled(), card[:900])

        # ---- an earlier run can be opened, read-only
        await pg.click('#homEarlier [data-hom-show="%s"]' % RUN)
        await wait_run(pg, RUN)
        card = await pg.inner_text(CARD)
        check("Show opens the earlier run in the result card, without Use…",
              "This is an earlier run. Use… is offered on the latest result of an axis only." in card
              and await pg.locator(CARD + " [data-hom-use]").count() == 0
              and "Recommended: SGTHRS 87" in card and "shown above" in await pg.inner_text("#homEarlier"), card[:300])
        await pg.click(CARD + " [data-hom-latest=x]")
        await wait_run(pg, RUN_ACC)
        check("Back to the latest result", "Run " + RUN_ACC in await pg.inner_text(CARD))

        # ---- a window of one value: reads correctly, offered only with the warning
        one = mock_homing.make_run(DATA, RUN_ONE, model=(90, 90, 80))["experimental"]["homing"]["x"]
        await open_tab(pg, RUN_ONE)
        card = await pg.inner_text(CARD)
        bs = one["beside"]
        check("one value: the grade is Narrow",
              one["grade"] == "narrow" and (await pg.inner_text(CARD + " .pill[data-hom-grade=narrow]")).strip() == "Narrow")
        check("one value: the card does not speak of a range, nor of an only value that works",
              "SGTHRS 90" in card and "from 90 (least sensitive) to 90" not in card and "values work" not in card
              and "only value" not in card.lower() and one["verdict"] in card, card[:600])
        check("one value: the value beside it is shown with what it did",
              bs is not None and bs["value"] == 89 and await pg.locator(CARD + " [data-hom-two=x] .hom-opt").count() == 2
              and "SGTHRS 89" in await pg.inner_text(CARD + " [data-hom-opt=beside]")
              and bs["text"] in await pg.inner_text(CARD + " [data-hom-opt=beside]")
              and "the next less sensitive value" in await pg.inner_text(CARD + " [data-hom-opt=beside]")
              and await pg.locator(CARD + " [data-hom-keep]").count() == 0, bs)
        use = pg.locator(CARD + " [data-hom-use=x]")
        check("one value: Use… is offered, on the recommended value",
              await use.count() == 1 and not await use.is_disabled() and (await use.inner_text()).strip() == "Use SGTHRS 90…")
        await use.click()
        await pg.wait_for_selector("#xsDlg[open]")
        body = await pg.inner_text("#xsBody")
        check("one value: the Use dialog carries the narrow warning and the value beside it",
              "homing stopped cleanly at SGTHRS 90 only" in body and await pg.locator("#xsHomNarrow").count() == 1
              and "Narrow." in body and one["verdict"] in body and bs["text"] in body
              and "needs no change" not in body, body)
        await pg.click("#xsNo")
        await pg.wait_for_timeout(300)

        # ---- stopped from the dashboard: the card says what to do before anything else moves
        after = ("X and Y are no longer marked as homed (on a CoreXY printer a motor that skipped against the end "
                 "shifts the other axis as well). The carriage may be resting against the end of travel with the "
                 "motors on: switch the motors off, move it away from the end by hand, then home again")
        mock_homing.make_run(DATA, RUN_STOP, error="stopped from the dashboard before it finished", after=after)
        await open_tab(pg, RUN_STOP)
        card = await pg.inner_text(CARD)
        check("stopped: the card says to move away from the end and home again",
              "No result. stopped from the dashboard before it finished" in card
              and "Before anything else moves: X and Y are no longer marked as homed" in card
              and "move it away from the end by hand, then home again" in card
              and await pg.locator(CARD + " [data-hom-after=x]").count() == 1
              and "Homing again after the test failed" in card
              and await pg.locator(CARD + " .pill").count() == 0, card[:700])

        # ---- a test that ended with a finding instead of a window
        mock_homing.make_run(DATA, RUN_FAULT, error=(
            "the axis stops at once at every value, down to the least sensitive (SGTHRS 0). Something is wrong "
            "with the diag pin wiring or configuration, or the stall signal is inverted"))
        await open_tab(pg, RUN_FAULT)
        card = await pg.inner_text(CARD)
        check("fault: the card gives the reason and offers nothing",
              "No result." in card and "diag pin wiring" in card and "Use SGTHRS" not in card
              and not await pg.locator(CARD + " svg.hom-bar").count(), card[:400])
        old = await pg.inner_text("#homEarlier")
        check("earlier runs: every older run is listed, a stopped one with its reason",
              all(r in old for r in (RUN, RUN_SPEED, RUN_CUR, RUN_ACC, RUN_ONE, RUN_STOP))
              and "stopped: stopped from the dashboard before it finished" in old and "Narrow" in old, old[:600])
        await clean(pg, "simulated runs")

        # ---- starting: the commands that go out
        await pg.fill("#homOpts [data-exp=hm_rep]", "2")
        await pg.fill("#homOpts [data-exp=hm_cur]", "0.5")
        await pg.click(GO)
        await pg.wait_for_selector("#confirm[open]")
        co = await pg.inner_text("#homCfOpts")
        check("the box repeats the options that were filled in",
              "Repeats at each edge: 2" in co and "Motor current while homing: 0.5 A" in co
              and "Every other option is left at its default." in co, co)
        ban = await pg.inner_text("#homBanner")
        check("with an option that changes the timing, the box gives the moves and no minutes",
              "Expect about 20 to 84 trial moves (%d at most); how long they take depends on the options you set."
              % want["moves_max"] in ban and "minutes" not in ban
              and "How long they take depends on the options you set." in await pg.inner_text("#homExpect"), ban)
        await pg.click("#confirm button:has-text('Start')")
        await pg.wait_for_timeout(1500)
        st = sent("MOTIONCAL_TUNE_HOMING")
        check("the command names the axis, the options and the confirmation",
              len(st) == 1 and st[0].split()[1:2] == ["AXIS=X"] and "REPEATS=2" in st[0] and "CURRENT=0.5" in st[0]
              and "CONFIRM=1" in st[0] and "AT_END" not in st[0], st)
        await pg.wait_for_function("() => busy()", timeout=10000)
        await pg.wait_for_function("() => document.getElementById('homGo').disabled", timeout=10000)
        check("while the test runs Start is greyed out, with the reason",
              "another MotionCal task is running" in await pg.inner_text("#homGoWhy"), await pg.inner_text("#homGoWhy"))
        mock("/printer/motioncal/stop", {})
        await pg.wait_for_function("!busy()", timeout=15000)
        await pg.wait_for_timeout(800)
        await open_tab(pg, RUN_FAULT)
        await pg.wait_for_function("() => !document.getElementById('homGo').disabled", timeout=15000)
        check("the form remembers the last choices", await pg.input_value("#homOpts [data-exp=hm_rep]") == "2"
              and await pg.input_value("#homOpts [data-exp=hm_cur]") == "0.5")
        # a refused value never leaves the page, even if the button is forced
        await pg.fill("#homOpts [data-exp=hm_spd]", "500")
        check("Start is greyed out for a refused speed", await pg.is_disabled(GO))
        await pg.evaluate("() => { const b = document.getElementById('homGo'); b.disabled = false; b.click() }")
        await pg.wait_for_timeout(1200)
        check("a refused speed opens no box and is not sent, even with the button forced",
              await pg.locator("#confirm[open]").count() == 0 and len(sent("MOTIONCAL_TUNE_HOMING")) == 1
              and "Homing speed must be from 20 to 80 mm/s" in await pg.inner_text("#homWhy"))
        # the printer changed while the box was open: looked at again after the confirmation
        await pg.fill("#homOpts [data-exp=hm_spd]", "80")
        await pg.click(GO)
        await pg.wait_for_selector("#confirm[open]")
        await pg.evaluate("() => { homInfoC.axes.x.speed_max = 60 }")
        await pg.click("#confirm button:has-text('Start')")
        await pg.wait_for_timeout(1200)
        note = await pg.inner_text("#banner")
        check("a speed that is refused by the time of the confirmation is not sent, and the page says why",
              len(sent("MOTIONCAL_TUNE_HOMING")) == 1 and "Not started: Homing speed must be from 20 to 60 mm/s" in note
              and "Nothing was sent" in note, note)
        await open_tab(pg, RUN_FAULT)
        await pg.wait_for_function("() => !document.getElementById('homGo').disabled", timeout=15000)
        await pg.fill("#homOpts [data-exp=hm_rep]", "")
        await pg.fill("#homOpts [data-exp=hm_cur]", "")
        await pg.fill("#homOpts [data-exp=hm_spd]", "")
        await pg.click(GO)
        await pg.wait_for_selector("#confirm[open]")
        await pg.click("#confirm button:has-text('Start')")
        await pg.wait_for_timeout(1500)
        st = sent("MOTIONCAL_TUNE_HOMING")
        check("a plain start sends the axis and the confirmation only",
              len(st) == 2 and "AT_END" not in st[1] and "REPEATS" not in st[1] and "SPEED" not in st[1]
              and "CURRENT" not in st[1] and "AXIS=X" in st[1] and "CONFIRM=1" in st[1], st)
        mock("/printer/motioncal/stop", {})
        await pg.wait_for_function("!busy()", timeout=15000)
        src = await pg.content()
        check("nothing of the first-time setup is left on the page",
              "AT_END" not in src and "homAtEnd" not in src and "hm_atend" not in src)
        check("nothing of the label is left in the page's homing code",
              await pg.evaluate("() => ['homNot', 'homD', 'homTile', 'homReport', 'HOM_NOTYET', 'HOM_CONTACT', 'HOM_D', 'HOM_D0']"
                                ".filter(n => { try { return eval('typeof ' + n) !== 'undefined' } catch (e) { return false } })") == [])

        await not_on_experimental(pg)
        await real_runs(pg)
        await start_places(pg)
        mock_homing.set_mode(DATA, None)
        await finish(b, errs)


async def real_runs(pg):
    """The four runs made on real printers on 2026-12-22, analysed by this
    version, on mock printers set up like the ones they were made on."""
    # ---- Voron 2.4, TMC5160, SGT: one clean value, and the configured value beside it
    mock_homing.set_mode(DATA, "v24")
    acc = mock_homing.make_fixture_run(DATA, "v24_sgt_narrow_accel2000", V24_ACC)["x"]
    nar = mock_homing.make_fixture_run(DATA, "v24_sgt_narrow", V24)["x"]
    await open_tab(pg, V24)
    card = await pg.inner_text(CARD)
    bs = nar["beside"]
    check("2.4: the analysis gives what the page needs (narrow, beside 0 as the original, 0.40 mm late)",
          nar["grade"] == "narrow" and bs and bs["value"] == 0 and bs["is_original"] is True
          and abs(bs["late_mm"] - 0.40) < 0.01 and nar["label"] == "", bs)
    check("2.4: the grade pill says Narrow",
          (await pg.inner_text(CARD + " .pill[data-hom-grade=narrow]")).strip() == "Narrow")
    two = await pg.evaluate("""s => [...document.querySelectorAll(s + ' [data-hom-two=x] .hom-opt')].map(e => {
        const r = e.getBoundingClientRect(); return [e.dataset.homOpt, Math.round(r.left), Math.round(r.top), Math.round(r.right),
        e.querySelector('.v').textContent, e.querySelector('.k').textContent] })""", CARD)
    check("2.4: both values are shown side by side: the clean one and the one set at test time",
          len(two) == 2 and two[0][0] == "clean" and two[1][0] == "beside" and two[0][4] == "SGT -1" and two[1][4] == "SGT 0"
          and two[0][5] == "recommended" and two[1][5] == "the value set at test time"
          and abs(two[0][2] - two[1][2]) <= 1 and two[1][1] >= two[0][3], two)
    right = await pg.inner_text(CARD + " [data-hom-opt=beside]")
    check("2.4: the value beside it comes with the printer's own sentence: one step period late, never falsely",
          bs["text"] in right and "stopped 0.40 mm late, one motor step period, in 1 of 1 tries" in right
          and "It did not trigger falsely in this test" in right and "the safer of the two" in right, right)
    check("2.4: the stored sentence speaks of the value set when the test ran, never of 'now'",
          right.count("0 (the value set when the test ran)") == 1 and "set now" not in card
          and "the value set now" not in card, right)
    per = await pg.inner_text(CARD + " [data-hom-period=x]")
    check("2.4: 'one motor step period' is explained once on the card, with its length on this axis",
          await pg.locator(CARD + " [data-hom-period]").count() == 1
          and per == "One motor step period is one electrical period of the motor: four full steps, 0.40 mm on this axis. "
          "A motor that is pushed past the end falls back by whole periods.", per)
    check("2.4: nowhere does the card say that only one value works",
          "only value" not in card.lower() and "only one value works" not in card.lower()
          and "is the only" not in card.lower() and nar["verdict"] in card
          and "that is not always a failing value" in card, card[:900])
    keep = await pg.inner_text(CARD + " [data-hom-keep=x]")
    check("2.4: keeping the current value needs no change, said plainly",
          keep.startswith("Keeping SGT 0 needs no change:") and "the test put it back" in keep, keep)
    other = await pg.evaluate("""() => { const rec = JSON.parse(JSON.stringify({h: homLatest.x.h, run: homLatest.x.run}));
        rec.h.beside = Object.assign({}, rec.h.beside, {alternative: false, kinds: ['none'], late_mm: null, periods: null,
            text: '0 (the value set when the test ran) was tried once: it did not trigger at all.'});
        const d = document.createElement('div'); d.innerHTML = homAxisHtml('x', rec, true);
        return [d.querySelector('[data-hom-keep]').textContent, homAlt({periods: 0.99, kinds: ['late']}),
                homAlt({periods: 0.99, kinds: ['late', 'end']}), homAlt({periods: null, kinds: ['none']}), homAlt(null),
                homAlt({periods: 1.25, kinds: ['late']}), homAlt({periods: 1.49, kinds: ['wall', 'late']}),
                homAlt({periods: 1.5, kinds: ['late']}), homAlt({periods: 1.0, kinds: ['wall']}),
                d.querySelector('[data-hom-period]')] }""")
    check("a value beside the window that failed is not offered as one to keep",
          "needs no change" not in other[0] and "did not home cleanly in this test" in other[0]
          and other[1:5] == [True, False, False, False], other)
    check("without the printer's word: one step period is 0.8 to under 1.5 periods, on judged tries only",
          other[5:9] == [True, True, False, False] and other[9] is None, other)
    use = pg.locator(CARD + " [data-hom-use=x]")
    check("2.4: Use… stays on the recommended value",
          await use.count() == 1 and not await use.is_disabled() and (await use.inner_text()).strip() == "Use SGT -1…"
          and "Use… below would set" in await pg.inner_text(CARD + " [data-hom-opt=clean]"))
    th = await pg.inner_text(CARD + " [data-hom-thermal=x]")
    check("2.4: the run was made cold, and the card says what to do about it",
          th == nar["thermal"]["text"] and "printer cold (bed 24 °C)" in th and "repeat it after a long print" in th, th)
    cool = await pg.inner_text(CARD + " [data-hom-cool=x]")
    check("2.4: CoolStep is on, from what speed, and saving a homing value touches it",
          await pg.locator(CARD + " [data-hom-cool=x]").count() == 1 and "CoolStep is on for this motor" in cool
          and "TMC autotune" in cool and "about 30 mm/s" in cool
          and "how far the current is lowered while printing" in cool and "AN-002" in cool
          and "CoolStep, which TMC autotune switches on" not in card, cool)
    rp = await pg.inner_text(CARD + " [data-hom-repeat=x]")
    check("2.4: the repeat spread is shown although only one value works",
          nar["repeat_mm"] is not None and rp == "The 6 repeated stops at the recommended value lay within 3 µm of each other "
          "(typical spread 2 µm, the standard deviation).", rp)
    check("2.4: the counts of the real run",
          "20 trial moves, of which 9 ran into the end of travel: 11 stopped early, 8 stopped at the end, 1 stopped late, 0 did not trigger"
          in card and "Tested at 50 mm/s (your homing_speed), 10000 mm/s², 0.90 A (run current)" in card, card)
    bar = await pg.evaluate("Array.from(document.querySelectorAll('%s svg.hom-bar text')).map(t => t.textContent)" % CARD)
    check("2.4: the bar has the most sensitive value (-64) on the left and both marks",
          bar.index("-64") < bar.index("63") and "recommended: -1" in bar and "at test time: 0" in bar, bar)
    xrow = await pg.inner_text("#homAxes [data-hom-ax=x]")
    check("2.4: the axis row says the same about CoolStep as the printer does now",
          "tmc5160 stepper_x" in xrow and "SGT is 0 now" in xrow and "CoolStep is on for this motor" in xrow
          and await pg.locator("#homAxes [data-hom-cool=x]").count() == 1, xrow)
    for theme in THEMES:
        await pg.evaluate("t => setTheme(t)", theme)
        await pg.wait_for_timeout(500)
        await wait_run(pg, V24)
        boxes = await pg.evaluate("""s => [...document.querySelectorAll(s + ' [data-hom-two=x] .hom-opt')].map(e => {
            const cs = getComputedStyle(e); return [cs.color, cs.backgroundColor, cs.borderLeftColor,
            getComputedStyle(e.querySelector('.k')).color] })""", CARD)
        low = [x for x in boxes if ratio(rgb(x[0]), rgb(x[1])) < 4.5 or ratio(rgb(x[3]), rgb(x[1])) < 4.5]
        check("%s: both value boxes are readable, and the recommended one is marked by its edge" % theme,
              len(boxes) == 2 and not low and boxes[0][2] != boxes[1][2], boxes)
        check_pills(theme, await pills(pg))
        await shot(pg, CARD, "v24_narrow_%s.png" % theme)
    await pg.evaluate("t => setTheme(t)", START)
    await pg.wait_for_timeout(400)
    await wait_run(pg, V24)
    await pg.click(CARD + " [data-hom-use=x]")
    await pg.wait_for_selector("#xsDlg[open]")
    body = await pg.inner_text("#xsBody")
    check("2.4: the Use dialog is for -1, shows the value beside it, and says that keeping 0 needs no change",
          await pg.input_value("#xsHom") == "-1" and "homing stopped cleanly at SGT -1 only" in body
          and bs["text"] in await pg.inner_text("#xsHomBeside")
          and "Keeping SGT 0 needs no change: press Not now." in await pg.inner_text("#xsHomBeside")
          and await pg.locator("#xsHomNarrow").count() == 1 and "only value" not in body.lower()
          and "set now" not in body, body)
    check("2.4: the Use dialog warns that saving touches CoolStep, which is acting",
          await pg.locator("#xsHomCool").count() == 1
          and "how far the current is lowered while printing" in await pg.inner_text("#xsHomCool")
          and "[tmc5160 stepper_x] driver_sgt" in body and "[autotune_tmc stepper_x] sgt" in body, body)
    await shot(pg, "#xsDlg", "v24_use_%s.png" % START)
    await pg.click("#xsNo")
    await pg.wait_for_timeout(300)
    old = await pg.inner_text("#homEarlier")
    check("2.4: the run at another acceleration is listed under earlier runs",
          V24_ACC in old and "SGT -1 recommended, one value stopped cleanly" in old and "Narrow" in old
          and "only value" not in old.lower(), old[:300])
    check("2.4: a result of this version carries no note about an earlier version",
          await pg.locator(SEC + " [data-hom-older]").count() == 0)
    await shot(pg, SEC, "tab_v24_%s.png" % START)
    await clean(pg, "2.4 narrow")

    # ---- the same printer with CoolStep switched off (semin 0): no saving warning anywhere
    mock_homing.set_mode(DATA, "v24off")
    await open_tab(pg, V24)
    xrow = await pg.inner_text("#homAxes [data-hom-ax=x]")
    check("2.4, CoolStep off: the axis row has one line that says so, and no warning about saving",
          "CoolStep is off for this motor" in await pg.inner_text("#homAxes [data-hom-cool=x]")
          and "while printing" not in xrow, xrow)
    await pg.click(CARD + " [data-hom-use=x]")
    await pg.wait_for_selector("#xsDlg[open]")
    check("2.4, CoolStep off: the Use dialog has no CoolStep warning",
          await pg.locator("#xsHomCool").count() == 0 and "CoolStep" not in await pg.inner_text("#xsBody"))
    await pg.click("#xsNo")
    await pg.wait_for_timeout(300)
    await pg.click('#homEarlier [data-hom-show="%s"]' % V24_ACC)
    await wait_run(pg, V24_ACC)
    card = await pg.inner_text(CARD)
    check("2.4, the run made with CoolStep off: one line says it is off; 0 stopped 0.50 mm late there",
          acc["coolstep"]["state"] == "off" and "CoolStep is off for this motor" in await pg.inner_text(CARD + " [data-hom-cool=x]")
          and "while printing" not in card and "stopped 0.50 mm late" in card
          and "Tested at 50 mm/s (your homing_speed), 2000 mm/s²" in card and "starting 150 mm from the end" in card, card[:900])
    right = await pg.inner_text(CARD + " [data-hom-opt=beside]")
    rp = await pg.inner_text(CARD + " [data-hom-repeat=x]")
    check("2.4, that run: 0.50 mm is 1.25 periods, still one step period, and the value in use keeps 'the safer of the two'",
          abs(acc["beside"]["periods"] - 1.25) < 0.01 and acc["beside"]["alternative"] is True and acc["beside"]["clicks"] == 1
          and "stopped 0.50 mm late, about one motor step period, in 1 of 1 tries" in right
          and "the safer of the two" in right and "more than one" not in card, right)
    check("2.4, that run: its six stops lay 207 µm apart, and the card says that, not the 85 µm of their standard deviation",
          abs(acc["repeat_range_mm"] - 0.207) < 0.0005 and abs(acc["repeat_mm"] - 0.0853) < 0.0005
          and rp == "The 6 repeated stops at the recommended value lay within 207 µm of each other (typical spread 85 µm, "
          "the standard deviation).", rp)
    then = await pg.evaluate("s => { const h = document.querySelector(s + ' [data-hom-then]'); return [h.textContent,"
                             " h.parentElement.querySelector('[data-hom-cool]').textContent] }", CARD)
    xrow = await pg.inner_text("#homAxes [data-hom-cool=x]")
    check("the settings stored with a run stand under 'When this run was made', apart from the live line in Your axes",
          then[0] == "When this run was made" and "CoolStep is off" in then[1] and "CoolStep is off" in xrow, (then, xrow))
    await clean(pg, "2.4 CoolStep off")

    # ---- Voron 0.2, TMC2209, SGTHRS: X moderate, Y comfortable
    mock_homing.set_mode(DATA, "v02")
    vx = mock_homing.make_fixture_run(DATA, "v02_x", V02_X)["x"]
    vy = mock_homing.make_fixture_run(DATA, "v02_y", V02_Y)["y"]
    await open_tab(pg, V02_X)
    await wait_run(pg, V02_Y, "y")
    cx, cy = await pg.inner_text(CARD), await pg.inner_text(card_of("y"))
    check("0.2 X: moderate, as a pill and in the printer's words",
          vx["grade"] == "moderate" and (await pg.inner_text(CARD + " .pill[data-hom-grade=moderate]")).strip() == "Moderate"
          and "Recommended: SGTHRS 127" in cx and "from 124 (least sensitive) to 134 (most sensitive)" in cx
          and vx["verdict"] in cx and "MotionCal's own choice" in cx
          and "11 values work (124 to 134: both ends were found by search, the values between them were not each tried)" in cx,
          cx[:700])
    check("0.2 X: 3 counts of room on one side, 7 on the other",
          vx["margins"] == {"less": 3, "more": 7} and await pg.inner_text(CARD + " [data-hom-margins=x]")
          == "Room around the recommended value: 3 counts to the least sensitive value that worked, 7 to the most sensitive.")
    check("0.2 X: the real counts (84 moves) and the current it was tested at",
          "84 trial moves" in cx and "Every trial move (84)" in cx and "0.55 A (CURRENT=)" in cx
          and "at test time: 110" in await pg.evaluate("document.querySelector('%s svg.hom-bar').textContent" % CARD), cx[:900])
    check("0.2 X: no second value beside it (the window is not narrow), Use… on the recommended value",
          await pg.locator(CARD + " [data-hom-two]").count() == 0
          and (await pg.inner_text(CARD + " [data-hom-use=x]")).strip() == "Use SGTHRS 127…"
          and not await pg.is_disabled(CARD + " [data-hom-use=x]"))
    check("0.2 Y: comfortable, as a pill, with 11 and 21 counts of room",
          vy["grade"] == "comfortable" and (await pg.inner_text(card_of("y") + " .pill[data-hom-grade=comfortable]")).strip() == "Comfortable"
          and "Result for Y" in cy and "Recommended: SGTHRS 125" in cy and "from 114 (least sensitive) to 146 (most sensitive)" in cy
          and vy["margins"] == {"less": 11, "more": 21} and await pg.inner_text(card_of("y") + " [data-hom-margins=y]")
          == "Room around the recommended value: 11 counts to the least sensitive value that worked, 21 to the most sensitive.", cy[:700])
    check("0.2 Y: what the run noted about its upper edge is on the card, and Use… is offered",
          len(vy["notes"]) == 3 and all(n in cy for n in vy["notes"])
          and (await pg.inner_text(card_of("y") + " [data-hom-use=y]")).strip() == "Use SGTHRS 125…", vy["notes"])
    for a, c in (("x", cx), ("y", cy)):
        cool = await pg.inner_text(card_of(a) + " [data-hom-cool=%s]" % a)
        check("0.2 %s: CoolStep is set but cannot act: one line, the reason, and no warning about saving" % a.upper(),
              await pg.locator(card_of(a) + " [data-hom-cool=%s]" % a).count() == 1 and "cannot act" in cool
              and "only in StealthChop" in cool and "while printing" not in c.replace("before printing", "")
              and "printer cold (bed 24 °C)" in await pg.inner_text(card_of(a) + " [data-hom-thermal=%s]" % a), cool)
    for theme in THEMES:
        await pg.evaluate("t => setTheme(t)", theme)
        await pg.wait_for_timeout(500)
        await wait_run(pg, V02_X)
        await wait_run(pg, V02_Y, "y")
        got = await pg.evaluate("""s => [...document.querySelectorAll(s + ' .hom-head .pill')].map(p => { const cs = getComputedStyle(p);
            return [p.dataset.homGrade, cs.color, cs.backgroundColor] })""", SEC)
        check("%s: the Moderate and Comfortable pills on the cards are readable" % theme,
              [g[0] for g in got] == ["moderate", "comfortable"] and all(ratio(rgb(g[1]), rgb(g[2])) >= 4.5 for g in got), got)
        wide = await pg.evaluate("() => document.documentElement.scrollWidth - innerWidth")
        check("%s: the tab with two results does not run off sideways" % theme, wide <= 1, wide)
        await shot(pg, CARD, "v02_x_moderate_%s.png" % theme)
        await shot(pg, card_of("y"), "v02_y_comfortable_%s.png" % theme)
    await pg.evaluate("t => setTheme(t)", START)
    await pg.wait_for_timeout(400)
    await wait_run(pg, V02_Y, "y")
    await pg.click(card_of("y") + " [data-hom-use=y]")
    await pg.wait_for_selector("#xsDlg[open]")
    body = await pg.inner_text("#xsBody")
    check("0.2 Y: Use… works for the second axis, with no CoolStep warning where it cannot act",
          "Homing sensitivity for Y" in await pg.inner_text("#xsTitle") and await pg.input_value("#xsHom") == "125"
          and "[tmc2209 stepper_y] driver_sgthrs" in body and await pg.locator("#xsHomCool").count() == 0
          and "SET_TMC_FIELD STEPPER=stepper_y FIELD=sgthrs VALUE=125" in await pg.inner_text("#xsWill"), body)
    await pg.click("#xsNo")
    await pg.wait_for_timeout(300)
    await pg.select_option("#homAxis", "Y")
    await pg.click(GO)
    await pg.wait_for_selector("#confirm[open]")
    dlg = await pg.inner_text("#confirm")
    check("0.2: the confirmation box follows the chosen axis",
          "Sensorless homing tuning · axis Y" in dlg and "Only the Y axis moves" in dlg
          and "tmc2209 stepper_y" in await pg.inner_text("#homCfAxis") and "Expect 20 to 84 trial moves" in dlg, dlg[:300])
    await pg.click("#confirm button[value=no]")
    await pg.wait_for_timeout(300)
    await pg.select_option("#homAxis", "X")
    await clean(pg, "0.2")

    # ---- a result stored by 0.40.2 and a printer answer as 0.40.2 gave it
    await old_results(pg)


def homing_code():
    """The homing part of the page's script, as the mock serves the page."""
    with urllib.request.urlopen("http://127.0.0.1:%d/motioncal/" % PORT, timeout=10) as r:
        page = r.read().decode("utf-8")
    a, b = page.index("/* [js:stealth] */"), page.index("/* [js:homing] */")
    return page[a:b] if a < b else ""


def stored(run):
    """A run's results.json as it lies in the data folder."""
    with open(os.path.join(DATA, "runs", run, "results.json")) as f:
        return json.load(f)


async def history_line(pg, run):
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_selector("#hist table", timeout=20000)
    await pg.wait_for_timeout(600)
    return await pg.evaluate("""id => { const r = [...document.querySelectorAll('#hist tr')].find(
        tr => tr.children[0] && tr.children[0].textContent.trim() === id); return r ? r.children[2].textContent.trim() : null }""", run)


async def old_results(pg):
    """Results as 0.40.2 stored them. The run store works the homing part out
    again from the run's stored trial moves when the page asks for the run
    (motioncal/rundata.py), so the card and History show them like new ones;
    the files in the run folder stay as they were."""
    mock_homing.set_mode(DATA, "v24+old")
    oldr = mock_homing.make_fixture_run(DATA, "v24_sgt_narrow", V24_OLD, old=True)["x"]
    before = json.dumps(stored(V24_OLD), sort_keys=True)
    await open_tab(pg, V24_OLD)
    await pg.wait_for_selector(CARD + " [data-hom-two=x]", timeout=15000)
    card = await pg.inner_text(CARD)
    lacks = [k for k in ("margins", "beside", "thermal", "coolstep", "expect", "repeat_mm") if k in oldr]
    check("old result: what is stored is the 0.40.2 result (old label, old headline, none of the new fields)",
          oldr["label"] == "not run on a real printer yet" and not lacks
          and oldr["headline"] == "X: SGT -1 is the only value that works (narrow)"
          and oldr["verdict"].startswith("Only one value works. Klipper's documentation calls a range under about 5 unstable"),
          (oldr["label"], lacks))
    fresh = await pg.evaluate("() => homLatest.x.h")
    check("old result: the page got it worked out again: grade, room, the value beside it, cold or warm, CoolStep",
          fresh["grade"] == "narrow" and fresh["margins"] == {"less": 0, "more": 0} and fresh["label"] == ""
          and fresh["beside"]["value"] == 0 and fresh["beside"]["alternative"] is True
          and fresh["thermal"]["state"] == "cold" and fresh["coolstep"]["state"] == "active"
          and fresh["headline"] == "X: SGT -1 homes cleanly; 0 (set at test time) stops 0.40 mm late (narrow)", fresh.get("headline"))
    right = await pg.inner_text(CARD + " [data-hom-opt=beside]")
    check("old result: the card shows both values side by side with the new sentence, like a new result",
          "Run " + V24_OLD in card and await pg.locator(CARD + " [data-hom-two=x] .hom-opt").count() == 2
          and "0 (the value set when the test ran) reached the end and stopped 0.40 mm late, one motor step period" in right
          and "the safer of the two" in right
          and (await pg.inner_text(CARD + " [data-hom-keep=x]")).startswith("Keeping SGT 0 needs no change:")
          and (await pg.inner_text(CARD + " .pill[data-hom-grade=narrow]")).strip() == "Narrow", card[:600])
    check("old result: none of the old wording is left on the card",
          "only one value works" not in card.lower() and "only value" not in card.lower() and "calls a range" not in card
          and "expect trouble" not in card and "real printer" not in card.lower() and "usually" not in card
          and "CoolStep, which TMC autotune switches on" not in card and fresh["verdict"] in card
          and "that is not always a failing value" in card, card[:900])
    check("old result: cold or warm, the CoolStep line of the run and the repeat figures are there",
          "printer cold (bed 24 °C)" in await pg.inner_text(CARD + " [data-hom-thermal=x]")
          and "CoolStep is on for this motor" in await pg.inner_text(CARD + " [data-hom-cool=x]")
          and await pg.locator(CARD + " [data-hom-cool=x]").count() == 1
          and "The 6 repeated stops at the recommended value lay within 3 µm" in await pg.inner_text(CARD + " [data-hom-repeat=x]")
          and await pg.locator(CARD + " svg.hom-bar").count() == 1 and "Every trial move (20)" in card)
    whole = await tab_text(pg)
    check("old result: no note about an earlier version and no console command to type anywhere on the tab",
          await pg.locator(SEC + " [data-hom-older]").count() == 0 and "MOTIONCAL_ANALYZE" not in whole
          and "MOTIONCAL_ANALYZE" not in homing_code(), whole[:200])
    check("old result: nothing was written into the run folder", json.dumps(stored(V24_OLD), sort_keys=True) == before
          and stored(V24_OLD)["summary"] == ["Sensorless homing X: SGT -1 is the only value that works (narrow)"])
    for theme in THEMES:
        await pg.evaluate("t => setTheme(t)", theme)
        await pg.wait_for_timeout(400)
        await wait_run(pg, V24_OLD)
        await shot(pg, CARD, "old_result_%s.png" % theme)
    await pg.evaluate("t => setTheme(t)", START)
    await pg.wait_for_timeout(300)
    await clean(pg, "old result")
    line = await history_line(pg, V24_OLD)
    check("History: the old run's line is the new headline, not 'the only value that works'",
          line == "Sensorless homing X: SGT -1 homes cleanly; 0 (set at test time) stops 0.40 mm late (narrow)", line)
    hist = await pg.inner_text("#hist")
    check("History: no line anywhere says that only one value works", "only value that works" not in hist, hist[:300])

    # ---- the printer answers as 0.40.2 did: no `coolstep`, no `expect`
    await open_tab(pg, V24_OLD)
    exp = await pg.inner_text("#homExpect")
    check("old printer answer: the form gives no number it was not given",
          exp == "Many trial moves for this axis, a good number of them into the end of its travel at homing speed."
          and await pg.evaluate("() => homAxes().x.expect === undefined && homAxes().x.coolstep === undefined"), exp)
    await pg.click(GO)
    await pg.wait_for_selector("#confirm[open]")
    ban = await pg.inner_text("#homBanner")
    check("old printer answer: the confirmation box still warns, without a number",
          "drives the carriage into the end of its travel on purpose" in ban and "Expect" not in ban
          and "Stay at the printer with the emergency stop in reach" in ban and "undefined" not in ban, ban)
    check("old printer answer: a sentence names the moves before 'The first ones stop early'",
          "many times. The test makes many trial moves: one homing move toward the end of travel for each value it tries. "
          "The first ones stop early and touch nothing." in " ".join(ban.split()), ban)
    await pg.click("#confirm button[value=no]")
    await pg.wait_for_timeout(300)
    await pg.click(CARD + " [data-hom-use=x]")
    await pg.wait_for_selector("#xsDlg[open]")
    body = await pg.inner_text("#xsBody")
    check("old printer answer: Use… still works; the printer does not say what CoolStep does now, so the careful sentence is shown",
          await pg.input_value("#xsHom") == "-1" and await pg.locator("#xsHomBeside").count() == 1
          and "If CoolStep is on for this motor" in await pg.inner_text("#xsHomCool")
          and "undefined" not in body and "real printer" not in body.lower()
          and "only one value works" not in body.lower() and "Narrow. SGT -1 is the one value" in body, body)
    await pg.click("#xsApply")
    await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
    await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
    ap = sent("MOTIONCAL_HOMING_APPLY")
    check("old printer answer: the command carries no parameter that MotionCal 0.40.2 does not know",
          "VALUE=-1" in ap[-1] and "TESTED_AT" not in ap[-1], ap[-1:])
    await pg.click("#cfgResOk")
    await pg.click("#pendDiscard")
    await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)

    # ---- a stored result that cannot be worked out again (its meta.json holds no trial moves): shown as stored
    bare = mock_homing.make_fixture_run(DATA, "v24_sgt_narrow", V24_BARE, old=True, no_trials=True)["x"]
    await open_tab(pg, V24_BARE)
    card = await pg.inner_text(CARD)
    check("stored as it is: shown with what it has, and the old label is not shown",
          "Run " + V24_BARE in card and "In this test homing stopped cleanly at one value only: SGT -1" in card
          and (await pg.inner_text(CARD + " .pill[data-hom-grade=narrow]")).strip() == "Narrow"
          and "real printer" not in card.lower() and await pg.locator(SEC + " .hom-tag").count() == 0, card[:500])
    check("stored as it is: its verdict is shown without the old opening claim that only one value works",
          bare["verdict"][len("Only one value works. "):] in card and "only one value works" not in card.lower()
          and "only value" not in card.lower(), card[:500])
    older = await pg.inner_text(CARD + " [data-hom-older=x]")
    check("stored as it is: the card says so and names what is missing, without a command to type",
          "shown as an earlier MotionCal version stored it" in older and "MOTIONCAL_ANALYZE" not in older
          and "whether the printer was cold or warm" in older and "asks again when the tab is opened later" in older, older)
    check("stored as it is: the parts that need the new fields are left out",
          await pg.locator(CARD + " [data-hom-two]").count() == 0 and await pg.locator(CARD + " [data-hom-thermal]").count() == 0
          and await pg.locator(CARD + " [data-hom-margins]").count() == 0 and await pg.locator(CARD + " [data-hom-repeat]").count() == 0
          and await pg.locator(CARD + " [data-hom-keep]").count() == 0 and await pg.locator(CARD + " [data-hom-cool]").count() == 0
          and await pg.locator(CARD + " svg.hom-bar").count() == 1 and "Every trial move (20)" in card)
    check("stored as it is: its findings are shown under the past-tense heading",
          (await pg.inner_text(CARD + " [data-hom-then=x]")).strip() == "When this run was made"
          and "CoolStep, which TMC autotune switches on" in card and "AN-002" in card)
    await pg.click(CARD + " details summary")
    check("stored as it is: every trial is listed", await pg.locator(CARD + " details table tr").count() == 21)
    line = await history_line(pg, V24_BARE)
    check("History: a run that cannot be worked out again keeps its stored line",
          line == "Sensorless homing X: SGT -1 is the only value that works (narrow)", line)
    await pg.click(NAV)
    await wait_run(pg, V24_BARE)
    await clean(pg, "stored as it is")

    # ---- an old result with a wide window, on the other printer: 0.40.2 called it comfortable
    mock_homing.set_mode(DATA, "v02+old")
    oldx = mock_homing.make_fixture_run(DATA, "v02_x", V02_X_OLD, old=True)["x"]
    await open_tab(pg, V02_X_OLD)
    await pg.wait_for_selector(CARD + " [data-hom-margins=x]", timeout=15000)
    card = await pg.inner_text(CARD)
    check("old wide result: stored as comfortable without margins; shown as moderate with its room, cold, and a CoolStep line",
          oldx["grade"] == "comfortable" and "margins" not in oldx and "Run " + V02_X_OLD in card
          and "Recommended: SGTHRS 127" in card
          and (await pg.inner_text(CARD + " .pill")).strip() == "Moderate"
          and await pg.inner_text(CARD + " [data-hom-margins=x]")
          == "Room around the recommended value: 3 counts to the least sensitive value that worked, 7 to the most sensitive."
          and "printer cold (bed 24 °C)" in await pg.inner_text(CARD + " [data-hom-thermal=x]")
          and "cannot act" in await pg.inner_text(CARD + " [data-hom-cool=x]")
          and await pg.locator(CARD + " [data-hom-older]").count() == 0
          and "The 3 repeated stops at the recommended value lay within 6 µm of each other (typical spread 3 µm, "
          "the standard deviation)." in card and "usually" not in card, card[:700])
    old = await pg.inner_text("#homEarlier")
    check("earlier runs: old and new results side by side in the list, a missing cold-or-warm shown as a dash",
          V02_X in old and V24 in old and V24_OLD in old and V24_BARE in old and "Moderate" in old and "–" in old, old[:400])
    await shot(pg, "#homEarlier", "earlier_%s.png" % START)
    await clean(pg, "old wide result")

    # ---- a test that broke off (Klipper stopped mid-test), as 0.40.2 left it: no homing part, an analysis error
    mock_homing.set_mode(DATA, "v24")
    mock_homing.make_fixture_run(DATA, "v24_sgt_narrow", V24_CUT, old=True, cut=10)
    check("broke off: what is stored has no homing part, only the error of its analysis",
          stored(V24_CUT)["experimental"] == {"errors": ["homing: 'width'"]})
    await open_tab(pg, V24_CUT)
    card = await pg.inner_text(CARD)
    check("broke off: the run is on the tab, and its card says that the test broke off before it finished",
          "Run " + V24_CUT in card and "No result. the test broke off before it finished" in card
          and "run the test again" in card and await pg.locator(CARD + " .pill").count() == 0
          and await pg.locator(CARD + " [data-hom-use]").count() == 0 and "Every trial move (10)" in card
          and "width" not in card, card[:500])
    line = await history_line(pg, V24_CUT)
    check("broke off: History says the same", (line or "").startswith(
        "Sensorless homing X: stopped: the test broke off before it finished"), line)
    await pg.click(NAV)
    await wait_run(pg, V24_CUT)
    await clean(pg, "broke off")

    # ---- measured at 75 mm/s, which was the homing_speed then; the printer homes at 50 mm/s now
    r75 = mock_homing.make_fixture_run(DATA, "v24_sgt_narrow", V24_75, change={
        "speed": 75.0, "configured_speed": 75.0, "speed_differs": False, "not_offered": []})["x"]
    await open_tab(pg, V24_75)
    card = await pg.inner_text(CARD)
    btn = pg.locator(CARD + " [data-hom-use=x]")
    check("speed changed since the test: the stored result knows of no difference",
          r75["speed"] == 75.0 and r75["speed_differs"] is False and r75["not_offered"] == []
          and await pg.evaluate("() => homAxes().x.homing_speed") == 50)
    check("speed changed since the test: the card does not call 75 mm/s 'your homing_speed'",
          "Tested at 75 mm/s (your homing_speed is 50 mm/s now)" in card and "75 mm/s (your homing_speed)" not in card
          and await pg.locator(CARD + " [data-hom-speed=x]").count() == 1, card[:900])
    check("speed changed since the test: Use… is greyed out with the reason",
          await btn.count() == 1 and await btn.is_disabled()
          and "Greyed out: tested at 75 mm/s, but the printer homes at 50 mm/s: the sensitivity that works changes with speed"
          in card, card[-900:])
    n = len(sent("MOTIONCAL_HOMING_APPLY"))
    await pg.evaluate("() => homApply('x', homLatest.x)")
    await pg.wait_for_timeout(1200)
    note = await pg.inner_text("#banner")
    check("speed changed since the test: forcing Use… opens no dialog and sends nothing",
          await pg.locator("#xsDlg[open]").count() == 0 and len(sent("MOTIONCAL_HOMING_APPLY")) == n
          and "Not offered: tested at 75 mm/s, but the printer homes at 50 mm/s" in note and "Nothing was changed" in note, note)
    refused = ""
    try:
        mock("/printer/motioncal/run", {"command": "homing_apply", "args": {"AXIS": "X", "VALUE": "-1", "TESTED_AT": "75"}})
        await pg.wait_for_timeout(1500)
        refused = json.dumps(mock("/printer/objects/query?motioncal")["result"]["status"]["motioncal"])
    except Exception as e:
        refused = "error: %s" % e
    check("speed changed since the test: the command itself refuses a value measured at another speed",
          "tested at 75 mm/s, but the printer homes at 50 mm/s" in refused
          and mock("/printer/motioncal/homing_info", {})["result"]["axes"]["x"]["now"] == 0, refused[-400:])
    await clean(pg, "speed changed since the test")


async def sgt(pg, res, errs):
    """X on a TMC5160 with TMC autotune: SGT counts the other way, and the
    same value feeds CoolStep, which is acting on this mock printer."""
    await open_tab(pg, RUN)
    await clean(pg, "sgt")
    x = await pg.inner_text("#homAxes [data-hom-ax=x]")
    check("sgt: X is described with its scale, and carries no label", "tmc5160 stepper_x" in x and "SGT is 1 now" in x
          and "-64 is the most sensitive, 63 the least" in x and await pg.locator(SEC + " .hom-tag").count() == 0, x)
    cool = await pg.inner_text("#homAxes [data-hom-cool=x]")
    check("sgt: the axis row says that CoolStep is on and reads the same value",
          await pg.locator("#homAxes [data-hom-cool=x]").count() == 1 and "CoolStep is on for this motor" in cool
          and "how far the current is lowered while printing" in cool, cool)
    await pg.click(GO)
    await pg.wait_for_selector("#confirm[open]")
    dlg = await pg.inner_text("#confirm")
    check("sgt: the confirmation box has no sentence about a real printer, and keeps the safety sentence",
          "real printer" not in dlg.lower() and await pg.locator("#homNotYet").count() == 0
          and "Stay at the printer with the emergency stop in reach" in dlg
          and "CoolStep is on for this motor" in await pg.inner_text("#homCfAxis"), dlg[:400])
    await shot(pg, "#confirm", "sgt_dialog_%s.png" % START)
    await pg.click("#confirm button[value=no]")
    await pg.wait_for_timeout(300)
    card = await pg.inner_text(CARD)
    check("sgt: the card gives the window the right way round",
          "Recommended: SGT -2" in card and "from 1 (least sensitive) to -7 (most sensitive)" in card
          and "9 values work" in card and res["verdict"] in card, card[:500])
    check("sgt: the grade pill is the printer's grade",
          res["grade"] in ("moderate", "comfortable")
          and await pg.locator(CARD + " .pill[data-hom-grade=%s]" % res["grade"]).count() == 1, res["grade"])
    check("sgt: one CoolStep line with its source on the card, and no label",
          await pg.locator(CARD + " [data-hom-cool=x]").count() == 1
          and "CoolStep is on for this motor" in await pg.inner_text(CARD + " [data-hom-cool=x]")
          and "AN-002" in card and "real printer" not in card.lower(), card)
    await shot(pg, CARD, "sgt_card_%s.png" % START)
    segs = await pg.eval_on_selector_all(CARD + " svg.hom-bar rect", """els => els.map(e => [e.dataset.homSeg,
        +e.getAttribute('x'), +e.getAttribute('width')])""")
    bar = await pg.evaluate("Array.from(document.querySelectorAll('%s svg.hom-bar text')).map(t => t.textContent)" % CARD)
    check("sgt: the bar has the most sensitive value (-64) on the left",
          [k[0] for k in segs] == ["none", "end", "early"] and segs[2][1] < segs[1][1] < segs[0][1]
          and bar.index("-64") < bar.index("63") and "recommended: -2" in bar, (segs, bar))
    use = pg.locator(CARD + " [data-hom-use=x]")
    check("sgt: Use… is offered", await use.count() == 1 and not await use.is_disabled()
          and (await use.inner_text()).strip() == "Use SGT -2…")
    await use.click()
    await pg.wait_for_selector("#xsDlg[open]")
    body = await pg.inner_text("#xsBody")
    check("sgt: the Use dialog names both places and warns about CoolStep",
          "[tmc5160 stepper_x] driver_sgt" in body and "[autotune_tmc stepper_x] sgt" in body
          and await pg.locator("#xsHomCool").count() == 1 and "CoolStep is on for this motor" in body
          and "how far the current is lowered while printing" in body, body)
    check("sgt: the Use dialog carries no label",
          "After using a value, home the axis several times" in body and "real printer" not in body.lower(), body)
    check("sgt: what will be sent",
          "SET_TMC_FIELD STEPPER=stepper_x FIELD=sgt VALUE=-2" in await pg.inner_text("#xsWill"))
    await pg.fill("#xsHom", "-70")
    check("sgt: a value the driver cannot hold is refused",
          await pg.is_disabled("#xsApply") and "whole number from -64 to 63" in await pg.inner_text("#xsHomWarn"))
    await pg.fill("#xsHom", "-2")
    await pg.click("#xsApply")
    await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
    ap = sent("MOTIONCAL_HOMING_APPLY")
    check("sgt: the command sent", len(ap) == 1 and "AXIS=X" in ap[0] and "VALUE=-2" in ap[0], ap)
    await clean(pg, "sgt, after Use")
    await not_on_experimental(pg)


async def start_places(pg):
    """0.42.0: where the other axis is parked and where the trials start, on
    the printer with two sensorless axes (120 x 120 mm)."""
    def fld(n):
        return "#homOpts [data-exp=%s]" % n

    async def shown():
        return [n for n in ("hm_px", "hm_py", "hm_dist", "hm_sx", "hm_sy") if await pg.is_visible(fld(n))]
    mock_homing.set_mode(DATA, "v02")
    # a result stored before 0.42.0 is the older run; one made with X at 115 the newest
    old = mock_homing.make_fixture_run(DATA, "v02_y", "20270109-090000")["y"]
    new = mock_homing.make_fixture_run(DATA, "v02_y", "20270109-100000", change={
        "park_axis": "x", "park": 115.0, "park_set": True, "park_min": 0.0, "park_max": 120.0,
        "start": 115.0, "distance": 5.0, "usual_distance": 60.0})["y"]
    before = len(sent("MOTIONCAL_TUNE_HOMING"))
    await open_tab(pg, "20270109-100000", "y")
    card = await pg.inner_text(card_of("y") + " [data-hom-place=y]")
    check("place: the card says where the value was found, what it fits, and what a short start misses",
          "Found with X parked at 115 (5 mm from the nearer end of its travel); every trial move started at Y 115, "
          "5 mm before the end." in card and "If your homing leaves X somewhere else" in card
          and "Each trial move was only 5 mm long" in card and new["place"]["text"] in card, card)
    check("place: the figures name the short start", "starting 5 mm from the end" in await pg.inner_text(card_of("y")))
    rows = await pg.inner_text("#homEarlier")
    check("place: earlier runs have a Position column; a result without the fields gives only its start",
          "Position" in rows and "from 60 mm before the end" in rows and "undefined" not in rows, rows[:500])
    await shot(pg, card_of("y"), "place_card.png")
    await pg.click(card_of("y") + " [data-hom-use=y]")
    await pg.wait_for_selector("#xsDlg[open]")
    check("place: the Use dialog names the position too",
          "Found with X parked at 115" in await pg.inner_text("#xsHomPlace"))
    await pg.click("#xsDlg button:has-text('Not now')")
    await pg.click('#homEarlier [data-hom-show="20270109-090000"]')
    await wait_run(pg, "20270109-090000", "y")
    check("place: a result without the fields is shown as before", "place" not in old
          and await pg.locator(card_of("y") + " [data-hom-place]").count() == 0
          and "starting 60 mm from the end" in await pg.inner_text(card_of("y")))

    # ---- the form
    for n in ("hm_px", "hm_py", "hm_dist", "hm_sx", "hm_sy", "hm_spd", "hm_acc", "hm_rep", "hm_cur", "hm_mar"):
        await pg.evaluate("s => { const e = document.querySelector(s); e.value = ''; e.dispatchEvent(new Event('input')) }", fld(n))
    await pg.select_option("#homAxis", "X")
    check("place: X tuned: only the Y position and X's own start are shown", await shown() == ["hm_py", "hm_dist", "hm_sx"], await shown())
    await pg.select_option("#homAxis", "Y")
    check("place: Y tuned: only the X position and Y's own start are shown", await shown() == ["hm_px", "hm_dist", "hm_sy"], await shown())
    ph = [await pg.get_attribute(fld(n), "placeholder") for n in ("hm_px", "hm_dist", "hm_sy")]
    check("place: the empty fields show what is used and allowed", ph == ["60 (0 to 120)", "60 (2.8 at least)", "60"], ph)
    line = await pg.inner_text("#homPlaceLine")
    check("place: one line says where the trials start",
          line == "Every trial starts with Y at 60, 60 mm before its end, and X at 60.", line)
    for vals, words in (({"hm_px": "121"}, "The X position must be from 0 to 120"),
                        ({"hm_px": "-1"}, "The X position must be from 0 to 120"),
                        ({"hm_dist": "2"}, "at least 2.8 mm is needed with these settings (Y 117.2)"),
                        ({"hm_sy": "119"}, "Y would start 1 mm before the end; at least 2.8 mm"),
                        ({"hm_sy": "121"}, "Y would start outside its travel (0 to 120)"),
                        ({"hm_dist": "118"}, "at most 115 mm is possible"),
                        ({"hm_dist": "5", "hm_sy": "115"}, "say the same thing: empty one of them")):
        for n, v in vals.items():
            await pg.fill(fld(n), v)
        why = await pg.inner_text("#homWhy")
        check("place: %s is refused on the form with the reason" % vals, await pg.is_disabled(GO) and words in why, why)
        for n in vals:
            await pg.fill(fld(n), "")
    # the page and the command refuse at the same point
    same = []
    for spd, acc, mar in (("", "", ""), ("30", "500", ""), ("80", "1000", "1"), ("100", "500", ""), ("55", "3000", "2")):
        for n, v in (("hm_spd", spd), ("hm_acc", acc), ("hm_mar", mar)):
            await pg.fill(fld(n), v)
        page = await pg.evaluate("() => homPlace(homAxes().y, homVals()).least")
        same.append((page, hm.least_start(0.4, float(spd or 55), float(acc or 10000), float(mar or 3))))
    check("place: the least start on the page is the command's", all(abs(a - b) < 1e-9 for a, b in same), same)
    for n in ("hm_spd", "hm_acc", "hm_mar"):
        await pg.fill(fld(n), "")
    await pg.click("#homOpts [data-fh=hm_px]")
    await pg.wait_for_timeout(200)
    check("place: the field's help says when to use it",
          "If your homing leaves X near an end and then homes Y, enter that place" in await pg.inner_text("#homOpts"))
    await pg.click("#homOpts [data-fh=hm_px]")

    # ---- what goes out
    await pg.select_option("#homAxis", "X")
    await pg.fill(fld("hm_py"), "10")           # typed for X: kept, never sent for Y
    await pg.select_option("#homAxis", "Y")
    await pg.fill(fld("hm_px"), "115")
    await pg.fill(fld("hm_dist"), "5")
    line = await pg.inner_text("#homPlaceLine")
    check("place: the line follows the fields and names what a short start misses",
          line.startswith("Every trial starts with Y at 115, 5 mm before its end, and X at 115.") and "is not caught" in line, line)
    await shot(pg, SEC, "place_form.png")
    await pg.click(GO)
    await pg.wait_for_selector("#confirm[open]")
    dlg = await pg.inner_text("#confirm")
    check("place: the box says that the other axis moves first, and repeats the options",
          "X goes to 115 first and stays there during the trials. At the end both axes move back and home." in dlg
          and "X position while Y is tuned: 115 mm" in dlg and "Y position while X" not in dlg, dlg[:600])
    await pg.click("#confirm button:has-text('Start')")
    await pg.wait_for_timeout(1500)
    st = sent("MOTIONCAL_TUNE_HOMING")[before:]
    check("place: the command carries the X position and the start, and nothing typed for the other axis",
          len(st) == 1 and "AXIS=Y" in st[0] and "PARK=115" in st[0] and "DIST=5" in st[0] and "START" not in st[0], st)
    mock("/printer/motioncal/stop", {})
    await pg.wait_for_function("!busy()", timeout=15000)
    await pg.evaluate("() => document.querySelector('#homAxis') && 1")
    await open_tab(pg, "20270109-100000", "y")
    kept = [await pg.input_value(fld(n)) for n in ("hm_px", "hm_py", "hm_dist")]
    check("place: the positions are remembered per axis", kept == ["115", "10", "5"], kept)
    # phone width: nothing wider than the screen
    size = pg.viewport_size
    await pg.set_viewport_size({"width": 390, "height": 844})
    await pg.wait_for_timeout(400)
    wide = await pg.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
    check("place: fits a phone", wide <= 1, wide)
    await shot(pg, SEC, "place_phone.png")
    await pg.set_viewport_size(size)
    # a MotionCal in Klipper from before 0.42.0: no position fields, nothing refused by the page
    mock_homing.set_mode(DATA, "v02+old")
    await open_tab(pg, "20270109-100000", "y")
    check("place: with an older MotionCal in Klipper the position fields are not offered",
          await shown() == ["hm_dist"] and await pg.inner_text("#homPlaceLine") == "" and not await pg.is_disabled(GO), await shown())
    await clean(pg, "place")


def mock_value():
    """SGTHRS in the pretend driver, as the page is told."""
    return mock("/printer/motioncal/homing_info", {})["result"]["axes"]["x"]["now"]


asyncio.run(main())
