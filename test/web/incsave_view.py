"""0.40.1: saving a setting that an included file already sets.

Usage: incsave_view.py PORT DATA_DIR [blocked]

Mock printer (mock4 data) started with MOCK_INCLUDES=edit: max_accel lives in
limits.cfg, an included file. The mock uses MotionCal's real plan and file
code on a real config folder (test/web/mock_incsave.py).

edit:    "Save and restart Klipper" in a Use... dialog does not save at once:
         the change goes onto the waiting list, the list shows file, line,
         old and new text, and a dialog asks before anything is changed.
         "Not now" leaves the file alone. Agreeing sends the fingerprint of
         what was shown; when the file changed meanwhile the save is refused
         and the true lines are shown. Then the value is written on the
         setting's own line (old line kept above as a comment, a copy kept),
         the same value again asks nothing, another value replaces
         MotionCal's own line, and a file put back by its maker is said once.
blocked: two included files set max_accel: the dialog's save button is
         greyed out with the reason; and when a file changes while a change
         waits, the list says why it cannot be saved, Save all is greyed
         out, and no file is changed.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import os as _os, tempfile as _tempfile
SHOTS = _os.environ.get("MC_SHOTS") or _tempfile.mkdtemp(prefix="mc-incsave-")
import json
import os
import re
import sys
import time
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8768
DATA = sys.argv[2] if len(sys.argv) > 2 else "/tmp/mock4/config/MotionCal"
MODE = sys.argv[3] if len(sys.argv) > 3 else "edit"
CONFIG = os.path.dirname(DATA)
LIMITS = os.path.join(CONFIG, "limits.cfg")
LINE = "max_accel: 12000   # tuned by hand"


def scripts(prefix):
    with urllib.request.urlopen("http://127.0.0.1:%d/mock/applied" % PORT) as r:
        return [s for s in json.load(r)["scripts"] if s.startswith(prefix)]


def limits_text():
    with open(LIMITS) as f:
        return f.read()


async def open_limits(pg):
    await pg.click("nav button[data-tab=exp]")
    await pg.wait_for_selector("#expReports [data-rep=ex_limits]:not([disabled])", timeout=20000)
    await pg.click("[data-rep=ex_limits]")
    await pg.click("#expDetail [data-help=ex_limits] button:has-text('Set max_accel')")
    await pg.wait_for_selector("#xsDlg[open]")


async def main():
    fails = []
    ok = lambda c, m: None if c else fails.append(m)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_function("typeof S!=='undefined' && S && S.includes && S.includes.any === true", timeout=20000)
        before = limits_text()
        ok(LINE in before and "#MotionCal" not in before, "the mock's limits.cfg is not as expected")


        if MODE == "blocked":
            main = os.path.join(CONFIG, "printer.cfg")
            with open(main) as f:
                cfg_blocked = f.read()
            # 1. two included files set max_accel: the dialog says so before anything is sent
            await pg.wait_for_function("S.includes.no && S.includes.no['printer/max_accel']", timeout=15000)
            await open_limits(pg)
            ok(await pg.is_disabled("#xsSave"), "save is not greyed out for a blocked setting")
            why = await pg.get_attribute("#xsSave", "title") or ""
            ok("more than one place" in why and "line 3 of limits.cfg" in why and "line 2 of extra.cfg" in why,
               "greyed-out save has no reason: %r" % why)
            ok((await pg.inner_text("#xsApply")).strip() == "Use until restart", "apply label for a blocked setting")
            await pg.click("#xsApply")
            await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('until the next restart')", timeout=15000)
            sent = scripts("MOTIONCAL_LIMITS_APPLY")
            ok(len(sent) == 1 and "QUEUE" not in sent[0] and "SAVE" not in sent[0], "blocked setting was queued: %r" % sent)
            ok(await pg.evaluate("document.getElementById('pendBar').classList.contains('hidden')"), "blocked setting is on the waiting list")
            await pg.click("#cfgResOk")

            # 2. a file that changes while a change waits: the list says why, Save all is greyed out
            with open(main, "w") as f:
                f.write(cfg_blocked.replace("[include extra.cfg]\n", ""))
            await pg.wait_for_function("!S.includes.no['printer/max_accel']", timeout=15000)
            await pg.click("#expBack")
            await open_limits(pg)
            await pg.click("#xsSave")
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            await pg.click("#incNo")
            await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
            with open(main, "w") as f:
                f.write(cfg_blocked)
            await pg.wait_for_function("(S.includes.blocked||[]).length===1", timeout=15000)
            await pg.wait_for_function("document.getElementById('pendBar').textContent.includes('Cannot be saved yet')", timeout=10000)
            bar = await pg.inner_text("#pendBar")
            ok("more than one place" in bar and "line 2 of extra.cfg" in bar, "list lacks the reason: %r" % bar)
            ok(await pg.is_disabled("#pendSave"), "Save all is not greyed out")
            ok("included file is in the way" in (await pg.get_attribute("#pendSave", "title") or ""),
               "greyed-out button has no reason")
            ok(await pg.is_enabled("#pendDiscard"), "Put everything back should still work")
            await pg.screenshot(path=SHOTS + "/shot_blocked.png")
            # the dialog a save would meet (the button is greyed out, so asked directly)
            await pg.evaluate("() => { incGate().then(r=>{window.__gate=r}) }")
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            dlg = await pg.inner_text("#incDlg")
            ok("This cannot be saved yet" in dlg and "more than one place" in dlg, "blocked dialog: %r" % dlg[:200])
            ok(not await pg.locator("#incYes").count(), "a save button is offered for a blocked change")
            await pg.click("#incNo")
            await pg.wait_for_function("window.__gate===false", timeout=5000)
            ok(not scripts("MOTIONCAL_SAVE_PENDING"), "a save was sent for a blocked change")
            ok(limits_text() == before, "limits.cfg changed although the save is blocked")
            ok(not os.path.isdir(os.path.join(DATA, "backups")), "a copy was made although nothing is saved")
            await pg.click("#pendDiscard")
            await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
        else:
            await open_limits(pg)
            ok(await pg.is_enabled("#xsSave"), "save is greyed out although MotionCal can handle the file")
            await pg.click("#xsSave")
            # 1. not saved at once: queued, and the dialog shows file, line, old and new text first
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            sent = scripts("MOTIONCAL_LIMITS_APPLY")
            ok(len(sent) == 1 and "QUEUE=1" in sent[0] and "SAVE=1" not in sent[0],
               "the change should go onto the list first: %r" % sent)
            ok(not scripts("MOTIONCAL_SAVE_PENDING"), "saved before the user agreed")
            dlg = " ".join((await pg.inner_text("#incDlg")).split())
            ok("Saving changes an included file" in dlg, "dialog title: %r" % dlg[:80])
            ok("MotionCal changes this line in limits.cfg" in dlg and "line 3: max_accel: 12000 becomes max_accel: 4200" in dlg,
               "dialog does not show file, line, old and new text: %r" % dlg)
            ok("old line is kept above it as a comment and a copy of the file goes to MotionCal/backups" in dlg,
               "dialog lacks the old-line and copy sentence: %r" % dlg)
            # 0.40.3: no note about where this has been run, in the dialog or in its help; the last line is the buttons
            ok("real printer" not in dlg.lower() and "in simulation" not in dlg, "dialog still carries the old label: %r" % dlg[-200:])
            # 0.44.0 (finding 9): every dialog ends with its own EMERGENCY STOP, under its buttons
            ok(dlg.endswith("Not now Change the file, save all and restart Klipper EMERGENCY STOP"), "dialog does not end with its buttons: %r" % dlg[-120:])
            hp = await pg.evaluate("HELP.inc_files.h")
            ok("real printer" not in hp.lower() and "in simulation" not in hp and hp.rstrip().endswith("MotionCal/backups</code>.</p>"),
               "help text still carries the old label: %r" % hp[-160:])
            ok(limits_text() == before, "limits.cfg changed before the user agreed")
            await pg.click("#incDlg .hbtn")
            await pg.wait_for_selector("#incDlg .helpbox")
            ok("included file wins" in await pg.inner_text("#incDlg .helpbox"), "help text missing")
            await pg.screenshot(path=SHOTS + "/shot_dialog.png")

            # 2. not now: nothing changes, the change stays in use and listed with the line
            await pg.click("#incNo")
            await pg.wait_for_selector("#pendBar:not(.hidden)", timeout=15000)
            bar = " ".join((await pg.inner_text("#pendBar")).split())
            ok("1 change" in bar and "max_accel" in bar, "waiting list: %r" % bar)
            ok("Saving this changes line 3 of limits.cfg: max_accel: 12000 becomes max_accel: 4200" in bar,
               "list does not show the change: %r" % bar)
            ok("MotionCal writes the new value there. It asks first" in bar, "list lacks the explanation")
            ok(await pg.locator("#pendBar .hbtn").count() == 1, "list has no info button")
            ok(not scripts("MOTIONCAL_SAVE_PENDING") and limits_text() == before, "Not now still saved something")
            await pg.wait_for_function("document.getElementById('cfgResult').textContent.includes('waiting to be saved')", timeout=15000)
            ok("restart" not in (await pg.inner_text("#cfgResult")).split("waiting to be saved")[0].lower(),
               "result box talks of a restart after Not now")
            await pg.click("#cfgResOk")
            await pg.screenshot(path=SHOTS + "/shot_bar.png")

            # 3. the file changes while the dialog is open: what was agreed to is not what is true any
            #    more, so nothing is changed and the list shows the lines as they are now
            await pg.click("#pendSave")
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            with open(LIMITS, "w") as f:
                f.write("# the user edits the file meanwhile\n" + before)
            moved = limits_text()
            await pg.click("#incYes")
            await pg.wait_for_function("(()=>{const b=document.getElementById('cfgResult');return !b.classList.contains('hidden')&&b.textContent.includes('not the ones that were shown')})()", timeout=20000)
            sent = scripts("MOTIONCAL_SAVE_PENDING")
            ok(len(sent) == 1 and re.search(r"INCLUDES=[0-9a-f]{12}\b", sent[0]), "save not sent with the fingerprint: %r" % sent)
            ok(limits_text() == moved, "the file was changed although the lines were not the ones shown")
            ok(not os.path.isdir(os.path.join(DATA, "backups")), "a copy was made for a refused save")
            ok(await pg.is_visible("#pendBar"), "the change left the waiting list after a refused save")
            await pg.click("#cfgResOk")
            await pg.wait_for_function("document.getElementById('pendBar').textContent.includes('line 4 of')", timeout=15000)

            # 4. Save all: asks again with the true lines, and only then changes the file
            await pg.click("#pendSave")
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            ok("line 4: max_accel: 12000 becomes max_accel: 4200" in " ".join((await pg.inner_text("#incDlg")).split()), "second dialog shows stale lines")
            ok(limits_text() == moved, "file changed before the second dialog was answered")
            await pg.click("#incYes")
            await pg.wait_for_function("(()=>{const b=document.getElementById('cfgResult');return !b.classList.contains('hidden')&&b.textContent.includes('Saved and confirmed')})()", timeout=25000)
            sent = scripts("MOTIONCAL_SAVE_PENDING")
            prints = [re.search(r"INCLUDES=([0-9a-f]{12})\b", x) for x in sent]
            ok(len(sent) == 2 and all(prints) and prints[0].group(1) != prints[1].group(1),
               "second save should carry the fingerprint of the new lines: %r" % sent)
            mark = "#MotionCal-moved %s# " % time.strftime("%Y-%m-%d")
            after = limits_text()
            ok(after == moved.replace(LINE + "\n", mark + LINE + "\nmax_accel: 4200\n"),
               "limits.cfg after the save: %r" % after)
            copies = os.listdir(os.path.join(DATA, "backups")) if os.path.isdir(os.path.join(DATA, "backups")) else []
            ok(len(copies) == 1 and copies[0].startswith("limits.cfg."), "copies: %r" % copies)
            if copies:
                with open(os.path.join(DATA, "backups", copies[0])) as f:
                    ok(f.read() == moved, "the copy is not the file as it was")
            res = " ".join((await pg.inner_text("#cfgResult")).split())
            ok("limits.cfg changed: line 4, `max_accel: 12000` became `max_accel: 4200`" in res and "To undo, delete the new line" in res,
               "result lacks the change and the way back: %r" % res)
            await pg.screenshot(path=SHOTS + "/shot_result.png")
            await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
            await pg.click("#cfgResOk")

            # 5. the same value again: the file has it, so nothing is asked and nothing is written
            await pg.wait_for_function("S.includes && !(S.includes.edits||[]).length", timeout=10000)
            await pg.click("#expBack")
            await open_limits(pg)
            await pg.click("#xsSave")
            for _ in range(100):
                if len(scripts("MOTIONCAL_SAVE_PENDING")) >= 3 or await pg.locator("#incDlg[open]").count():
                    break
                await pg.wait_for_timeout(200)
            await pg.wait_for_function("(()=>{const b=document.getElementById('cfgResult');return !b.classList.contains('hidden')&&b.textContent.includes('Saved and confirmed')})()", timeout=25000)
            ok(not await pg.locator("#incDlg[open]").count(), "asked although the file has the value already")
            ok(limits_text() == after and len(os.listdir(os.path.join(DATA, "backups"))) == 1,
               "a save of the same value touched the file")
            ok(len(scripts("MOTIONCAL_SAVE_PENDING")) == 3 and "INCLUDES" not in scripts("MOTIONCAL_SAVE_PENDING")[2],
               "third save: %r" % scripts("MOTIONCAL_SAVE_PENDING"))
            await pg.click("#cfgResOk")

            # 6. another value: MotionCal's own line changes, the original old line stays, one mark
            await pg.click("#expBack")
            await open_limits(pg)
            await pg.fill("#xsAcc", "4000")
            await pg.click("#xsSave")
            await pg.wait_for_selector("#incDlg[open]", timeout=15000)
            ok("line 5: max_accel: 4200 becomes max_accel: 4000" in " ".join((await pg.inner_text("#incDlg")).split()),
               "dialog for the second change: %r" % await pg.inner_text("#incDlg"))
            await pg.click("#incYes")
            await pg.wait_for_function("(()=>{const b=document.getElementById('cfgResult');return !b.classList.contains('hidden')&&b.textContent.includes('Saved and confirmed')})()", timeout=25000)
            ok(limits_text() == after.replace("max_accel: 4200\n", "max_accel: 4000\n") and limits_text().count("#MotionCal-moved") == 1,
               "second change of the same line: %r" % limits_text())
            await pg.click("#cfgResOk")

            # 7. the maker's file comes back: said once, and OK ends it on the printer
            with open(LIMITS, "w") as f:
                f.write(before)
            await pg.wait_for_function("document.getElementById('pendBar').classList.contains('hidden')", timeout=10000)
            await pg.click("#expBack")
            await open_limits(pg)
            await pg.fill("#xsAcc", "12000")
            await pg.click("#xsSave")                   # the file's own value: nothing to write, Klipper restarts
            await pg.wait_for_selector("#incWarn:not(.hidden)", timeout=30000)
            warn = " ".join((await pg.inner_text("#incWarn")).split())
            ok("limits.cfg no longer has the line MotionCal wrote" in warn and "is 12000 now" in warn, "note about the replaced file: %r" % warn)
            ok(limits_text() == before, "the restored file was touched")
            await pg.screenshot(path=SHOTS + "/shot_gone.png")
            await pg.click("#incWarnOk")
            await pg.wait_for_function("!(S.includes.gone||[]).length", timeout=10000)
            ok(scripts("MOTIONCAL_INCLUDES_SEEN"), "OK did not tell the printer")
            await pg.wait_for_timeout(2500)
            ok(not await pg.is_visible("#incWarn"), "the note came back")

        ok(not errs, "page errors %s" % errs)
        await b.close()
    print("incsave_view %s:" % MODE, "PASS" if not fails else "FAIL", fails)
    sys.exit(1 if fails else 0)


asyncio.run(main())
