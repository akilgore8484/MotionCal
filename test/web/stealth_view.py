"""0.40.0: StealthChop self-tuning on the Experimental tab.

Usage: stealth_view.py PORT DATA_DIR [none]

Normal: the tile, the start dialog (motors that qualify,
motors left out with the reason, option help), the command that is sent,
the report card (values offered only when the rounds agree), the Use…
dialog (waiting list, one save; refused with the reason when TMC Autotune
is set up for the motor), in every theme.
"none" (mock started with MOCK_STEALTH=none): no motor is in StealthChop,
so the tile is greyed out and says why.

Mock printer with the mock4 data; the run with the result is written here.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys
import urllib.request

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from motioncal import exp_stealth as es          # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
NONE = len(sys.argv) > 3 and sys.argv[3] == "none"
SHOTS = os.environ.get("MC_SHOTS", "/tmp/stealth_shots")
RUN = "20270102-120000"
FAILS = []
# what MotionCal 0.40.2 and earlier stored in a result about where the test had run; 0.40.3 shows it nowhere
OLD_NOTE = "not run on a real printer yet"


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:400]))
    if not ok:
        FAILS.append(name)


def write_run():
    """A finished StealthChop tuning run, built by the real analysis."""
    sd = 40. / (200 * 16 * 5)
    plan = es.plan(sd, 16, 200, 15., 235., 350.)

    def rnd(ofs, grad, settled=True, cond="ok"):
        return {"ofs": ofs, "grad": grad, "settled": settled, "condition": cond, "passes": 2,
                "fullsteps": 1200., "samples": [{"ofs": ofs, "grad": grad, "scale_sum": 80, "scale_auto": 0}]}
    src = "TMC2209 datasheet rev. 1.09, sections 6.1 and 6.3.1"
    base = {"section": "tmc2209 z", "source": src, "plan": plan, "config": {"pwm_ofs": 36, "pwm_grad": 14},
            "irun": 20, "run_current": 0.8, "notes": list(plan["notes"]), "problems": [],
            "reset_works": True, "can_save": True, "save_why": "", "autotune": False,
            "after": "Home Z and level the gantry again (for example QUAD_GANTRY_LEVEL or Z_TILT_ADJUST) "
                     "before printing: each round started the drivers from their printer.cfg values, as "
                     "after power-up, and one of several Z motors could have lost a step"}
    meta = {"run_id": RUN, "version": "0.40.0", "created": 1798891200.0, "finished": 1798891290.0,
            "tests": ["drivers", "stealth"], "done": ["drivers", "stealth"], "errors": [], "warnings": [],
            "stealth": {"rounds": 3, "label": OLD_NOTE,
                        "skipped": {"stepper_x": "this motor runs SpreadCycle; nothing to tune"},
                        "motors": {
                            "stepper_z": dict(base, moved_with=["stepper_z1", "stepper_z2"],
                                              rounds=[rnd(41, 27), rnd(42, 27), rnd(41, 26)]),
                            "stepper_z1": dict(base, moved_with=["stepper_z", "stepper_z2"], autotune=True,
                                               rounds=[rnd(44, 30), rnd(44, 30), rnd(44, 31)]),
                            "stepper_z2": dict(base, moved_with=["stepper_z", "stepper_z1"],
                                               rounds=[rnd(41, 22), rnd(41, 44), rnd(41, 23)])}}}
    exp = {"stealth": es.analyze(meta)}
    # the run is one stored by 0.40.0, which wrote the note into the result: the page must not show it
    exp["stealth"]["label"] = OLD_NOTE
    d = os.path.join(DATA, "runs", RUN)
    os.makedirs(os.path.join(d, "raw"), exist_ok=True)
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"))
    json.dump({"run_id": RUN, "analysis_version": "0.40.0", "experimental": exp, "errors": [],
               "summary": es.summary_lines(exp)}, open(os.path.join(d, "results.json"), "w"))
    return exp


def mock(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=5))


async def main():
    exp = None if NONE else write_run()
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(1500)
        await pg.click("nav button[data-tab=exp]")
        await pg.wait_for_selector("#expActs [data-exp=sth]", timeout=20000)
        tile = pg.locator("#expActs [data-exp=sth]")

        if NONE:
            await pg.wait_for_function(
                "document.querySelector('#expActs [data-exp=sth]').textContent.includes('Greyed out')", timeout=15000)
            check("tile is disabled when no motor is in StealthChop", await tile.is_disabled())
            text = await tile.inner_text()
            check("the tile says why", "no motor runs in StealthChop" in text, text)
            check("the other test tiles are not greyed out by it",
                  not await pg.locator("#expActs [data-exp=tune]").is_disabled())
            check("the report slot is there, not available yet",
                  await pg.locator("#expReports [data-rep=ex_stealth]").is_disabled()
                  and "Run StealthChop tuning" in await pg.inner_text("#expReports [data-rep=ex_stealth]"))
            check("no page errors", not errs, errs)
            await b.close()
            print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
            sys.exit(1 if FAILS else 0)

        # ---- the tile
        await pg.wait_for_selector("#expReports [data-rep=ex_stealth]:not([disabled])", timeout=20000)
        text = await tile.inner_text()
        d_line = await tile.locator(".d").inner_text()
        check("tile is named; no label about where it has run and no separator left over",
              "StealthChop tuning" in text and "real printer" not in text.lower()
              and d_line.strip() == "about 1 min per axis · the driver's own tuning, read back", text)
        check("tile can be started", not await tile.is_disabled())

        # ---- the start dialog
        await tile.click()
        await pg.wait_for_selector("#confirm[open]")
        dlg = await pg.inner_text("#confirm")
        check("dialog explains the test, says it is experimental, and carries no label",
              "About this test" in dlg and "Experimental. A Trinamic driver in StealthChop" in dlg
              and "real printer" not in dlg.lower() and "starting values" in dlg
              and "home Z and level the gantry again" in dlg, dlg[:300])
        opts = await pg.eval_on_selector_all("#cfExtra [data-exp=s_st] option", "els => els.map(e => [e.value, e.textContent])")
        check("motor list: every qualifying motor, nothing else",
              [o[0] for o in opts] == ["", "stepper_z", "stepper_z1"] and "stepper_z, stepper_z1" in opts[0][1], opts)
        out = await pg.inner_text("#cfExtra")
        check("motors left out are named with the reason",
              "Left out" in out and "stepper_x" in out and "SpreadCycle" in out, out[-300:])
        check("every option has its help", await pg.locator("#cfExtra [data-fh=s_st]").count() == 1
              and await pg.locator("#cfExtra [data-fh=s_rnd]").count() == 1
              and await pg.locator("#cfExtra [data-fh=s_rpm]").count() == 1)
        await pg.click("#cfExtra [data-fh=s_rpm]")
        await pg.wait_for_timeout(300)
        check("option help opens", "60–300 RPM" in await pg.inner_text("#confirm"))
        await pg.select_option("#cfExtra [data-exp=s_st]", "stepper_z")
        await pg.fill("#cfExtra [data-exp=s_rnd]", "2")
        await pg.click("#confirm button:has-text('Start')")
        await pg.wait_for_timeout(1500)
        sent = [s for s in mock("/mock/applied")["scripts"] if s.startswith("MOTIONCAL_TUNE_STEALTHCHOP")]
        check("the command sent names the motor, the rounds and the confirmation",
              len(sent) == 1 and "STEPPER=stepper_z" in sent[0] and "ROUNDS=2" in sent[0]
              and sent[0].endswith("CONFIRM=1") and "RPM=" not in sent[0], sent)
        await pg.evaluate("ep('stop').catch(()=>{})")
        await pg.wait_for_function("!cannotStart({moves:true})", timeout=40000)
        await pg.wait_for_timeout(1500)

        # ---- the report tile and card
        rep = pg.locator("#expReports [data-rep=ex_stealth]")
        head = await rep.inner_text()
        check("report tile headline", "stepper_z: pwm_ofs 41, pwm_grad 27" in head
              and "stepper_z2: no value offered" in head and RUN in head, head)
        await rep.click()
        await pg.wait_for_selector("#expDetail [data-help=ex_stealth] [data-sth-motor]")
        card = pg.locator("#expDetail [data-help=ex_stealth]")
        ct = await card.inner_text()
        check("card: experimental, without the label a result stored by 0.40.0 carries",
              "Experimental. The numbers are read from the driver" in ct and "real printer" not in ct.lower(), ct[:300])
        hp = await pg.evaluate("HELP.ex_stealth.h + ' ' + AH.sth")
        check("the help texts of the test carry no label",
              hp.startswith("<p><b>Experimental.</b> For each motor") and "real printer" not in hp.lower())
        check("card has its help icon", await card.locator("h2 .hbtn").count() == 1)
        check("three motors, each with its rounds",
              await card.locator("[data-sth-motor]").count() == 3 and await card.locator("table").count() == 3)
        v = await card.locator("[data-sth-verdict=stepper_z]").inner_text()
        check("agreeing rounds: the value and its spread", "pwm_ofs 41, pwm_grad 27" in v and "all 3 rounds" in v
              and "36 / 14" in v, v)
        v2 = await card.locator("[data-sth-verdict=stepper_z2]").inner_text()
        check("disagreeing rounds: no value, and the reason", "No value is offered" in v2
              and "disagree on the gradient" in v2, v2)
        check("only motors with a value get a Use button", await card.locator("[data-xs]").count() == 2)
        check("plan, source and what was left out are shown", ("112 RPM" in ct or "113 RPM" in ct) and "600 full steps" in ct
              and "TMC2209 datasheet rev. 1.09" in ct and "Left out of this run" in ct and "SpreadCycle" in ct, ct[:400])
        check("the datasheet's condition is shown per round", "within the datasheet's range" in ct)
        aft = await card.locator("[data-sth-after=stepper_z]").inner_text()
        check("a Z result says to home and level again before printing",
              "Home Z and level the gantry again" in aft and "QUAD_GANTRY_LEVEL" in aft, aft)
        await pg.screenshot(path=os.path.join(SHOTS, "instrument_card.png"), full_page=True)

        # ---- Use…: stepper_z can be saved
        await card.locator("[data-xs]").nth(0).click()
        await pg.wait_for_selector("#xsDlg[open]")
        check("dialog names the motor", "stepper_z" in await pg.inner_text("#xsTitle"))
        body = await pg.inner_text("#xsBody")
        check("dialog says what the values are", "pwm_ofs 41, pwm_grad 27" in body and "starting values" in body
              and "real printer" not in body.lower() and "Experimental" not in body
              and "what counts is the saved value." in body and "pwm_ofs 36, pwm_grad 14" in body, body)
        check("plan text", "SET_TMC_FIELD for stepper_z: pwm_ofs 41, pwm_grad 27" in await pg.inner_text("#xsWill"))
        check("can be queued and saved", (await pg.inner_text("#xsApply")).strip() == "Use now, save later"
              and not await pg.is_disabled("#xsSave"))
        await pg.screenshot(path=os.path.join(SHOTS, "instrument_dialog.png"))
        await pg.click("#xsApply")
        await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
        bar = await pg.inner_text("#pendBar")
        check("on the waiting list", "1 change" in bar and "stepper_z: StealthChop start values pwm_ofs 41, pwm_grad 27" in bar, bar)
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
        check("no phase-correction note for StealthChop start values",
              "Phase correction" not in await pg.inner_text("#cfgResult"), await pg.inner_text("#cfgResult"))
        await pg.click("#cfgResOk")
        await pg.wait_for_selector("#expDetail [data-sth-same=stepper_z]", timeout=15000)
        check("the card shows it is waiting", "waiting to be saved" in await pg.inner_text("#expDetail [data-sth-same=stepper_z]"))

        # ---- Use…: stepper_z1 has TMC Autotune set up: cannot be saved, and says why
        await pg.locator("#expDetail [data-help=ex_stealth] [data-xs]").nth(0).click()
        await pg.wait_for_selector("#xsDlg[open]")
        check("second dialog is for stepper_z1", "stepper_z1" in await pg.inner_text("#xsTitle"))
        why = await pg.inner_text("#sthNoSave") if await pg.locator("#sthNoSave").count() else ""
        check("the reason it cannot be saved is shown", "TMC Autotune is set up for stepper_z1" in why, why)
        check("saving is greyed out", await pg.is_disabled("#xsSave")
              and (await pg.inner_text("#xsApply")).strip() == "Use until restart")
        await pg.click("#xsNo")

        # ---- putting everything back, then queue again and save once
        await pg.click("#pendDiscard")
        await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=15000)
        await pg.wait_for_function(
            "document.querySelectorAll('#expDetail [data-help=ex_stealth] [data-xs]').length===2", timeout=15000)
        check("put back: the driver starts from the old values again",
              not await pg.locator("#expDetail [data-sth-same=stepper_z]").count())
        await pg.locator("#expDetail [data-help=ex_stealth] [data-xs]").nth(0).click()
        await pg.wait_for_selector("#xsDlg[open]")
        await pg.click("#xsSave")
        await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('Saved and confirmed')", timeout=25000)
        res = await pg.inner_text("#cfgResult")
        check("saved and confirmed after the restart", "stepper_z: StealthChop start values pwm_ofs 41, pwm_grad 27" in res, res)
        applied = mock("/mock/applied")["applied"]
        check("one apply command with SAVE=1 was sent",
              any(a.startswith("MOTIONCAL_STEALTH_APPLY") and "SAVE=1" in a and "PWM_OFS=41" in a
                  and "PWM_GRAD=27" in a for a in applied), applied)
        await pg.click("#cfgResOk")
        await pg.wait_for_selector("#expDetail [data-sth-same=stepper_z]", timeout=15000)
        check("after the save the card says the driver starts from these values",
              "already starts from these values" in await pg.inner_text("#expDetail [data-sth-same=stepper_z]"))

        # ---- the card in the other themes, and narrow
        for theme in ("slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t => setTheme(t)", theme)
            await pg.wait_for_timeout(500)
            if not await pg.locator("#expDetail [data-help=ex_stealth]").count():
                await pg.click("#expReports [data-rep=ex_stealth]")
            await pg.wait_for_selector("#expDetail [data-help=ex_stealth] [data-sth-motor]")
            await pg.screenshot(path=os.path.join(SHOTS, theme + "_card.png"), full_page=True)
            vis = await pg.evaluate(
                """() => {const c=document.querySelector('#expDetail [data-help=ex_stealth]');
                const lum=s=>{const m=s.match(/\\d+(\\.\\d+)?/g).map(Number).slice(0,3).map(v=>{v/=255;return v<=.03928?v/12.92:((v+.055)/1.055)**2.4});
                  return .2126*m[0]+.7152*m[1]+.0722*m[2]};
                const bg=getComputedStyle(document.documentElement).getPropertyValue('--card').trim();
                const d=document.createElement('div');d.style.color=bg;document.body.appendChild(d);const b=lum(getComputedStyle(d).color);d.remove();
                let worst=99;c.querySelectorAll('div,td,th,h3,span,b').forEach(e=>{if(!e.textContent.trim()||e.children.length)return;
                  const l=lum(getComputedStyle(e).color);const r=(Math.max(l,b)+.05)/(Math.min(l,b)+.05);if(r<worst)worst=r});return worst}""")
            check("%s: text on the card is readable (contrast %.1f)" % (theme, vis), vis >= 4.4, vis)
        await pg.evaluate("setTheme('instrument')")
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(500)
        wide = await pg.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        check("no sideways scrolling of the page at 390 px", wide <= 1, wide)
        check("no page errors", not errs, errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
