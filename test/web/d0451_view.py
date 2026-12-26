"""0.45.1, the dashboard's part (helper D): the drag map's slow SGT search.

  python3 d0451_view.py <port> <data folder of the mock printer>

 * Alan's four Voron 2.4 runs of 25 Dec 2026 (tests/data/real_0450; TMC5160 in SpreadCycle, the printer's SGT stepper_x 0,
   stepper_y -1), each stopped by 0.45.0 in the first slow warm-up stroke at 40 mm/s: the report shows what stopped it, what
   the warm-up stroke read (one line per motor: median, lowest to highest, readings at 0, SGT) with a chart of the readings,
   and does not claim slower strokes that never ran
 * the analysis of B's 0.45.1 search on made-up runs (test/web/mock_mech_drag.py): the slow strokes that raised SGT, the note
   that X and Y were homed again (and why), the stop when a reading stayed at zero at the highest SGT tried
 * the emergency stop stays in view while these are shown
Screenshots to MC_SHOTS (default /tmp/d0451_shots).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import mock_mech_drag                            # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = os.environ.get("MC_SHOTS", "/tmp/d0451_shots")
FAILS = []
TILE = "#mechReports [data-mrep=drag]"
# run id -> (stepper_x median, lowest, highest, zeros, readings), (stepper_y ...) of the stroke at 40 mm/s
VORON = {"20261225-201905": ((17, 4, 34, 0, 271), (0, 0, 0, 271, 271)),
         "20261225-202121": ((37, None, None, 0, 271), (0, 0, 9, 205, 271)),
         "20261225-202232": ((39, 29, 57, 0, 271), (8, 0, 20, 39, 271)),
         "20261225-202939": ((55, None, None, 0, 272), (16.5, 0, 43, 6, 272))}


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "  | %s" % (str(detail)[:900],)))
    if not ok:
        FAILS.append(what)


async def shot(pg, sel, name):
    try:
        await pg.locator(sel).first.screenshot(path=os.path.join(SHOTS, name))
    except Exception as e:                       # a picture is not a result
        print("NOTE no screenshot %s: %s" % (name, str(e)[:120]))


async def estop_in_view(pg, what):
    r = await pg.evaluate("""()=>{const b=document.getElementById('estop');if(!b)return null;const q=b.getBoundingClientRect();
        return [q.width>0&&q.top>=0&&q.bottom<=innerHeight&&q.left>=0&&q.right<=innerWidth&&/EMERGENCY STOP/.test(b.textContent),Math.round(q.top)]}""")
    check(bool(r) and r[0], "%s: EMERGENCY STOP is in view" % what, r)


async def clean(pg, sel, what):
    t = await pg.inner_text(sel)
    bad = [w for w in ("real printer", "undefined", "NaN", "[object", "null") if w.lower() in t.lower()]
    check(not bad, "%s: nothing half-filled" % what, bad)
    return t


async def open_drag(pg, run):
    """The Mechanics tab, the drag map's report, then the run `run` picked from the earlier results (or the latest)."""
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_function("() => !!mechInfo && !!document.querySelector('#mechReports [data-mrep=drag]') && "
                               "!document.querySelector('#mechReports [data-mrep=drag]').disabled", timeout=20000)
    if not await pg.evaluate("!!document.querySelector('#dragResult')"):
        await pg.click(TILE)
    await pg.wait_for_selector("#dragResult [data-drag-run]", timeout=20000)
    await pg.evaluate("id => { dragShow = id; renderMech() }", run)
    await pg.wait_for_function("id => { const h = document.querySelector('#dragResult [data-drag-run]'); return !!h && h.dataset.dragRun === id }",
                               arg=run, timeout=20000)
    await pg.wait_for_timeout(300)


async def axis_info(pg, ax):
    """What the open report shows for one axis."""
    return await pg.evaluate("""ax=>{const b=document.querySelector('#dragResult [data-drag-axis='+ax+']');if(!b)return null;
        const q=s=>[...b.querySelectorAll(s)].map(x=>x.innerText);
        const ch=b.querySelector('details[data-drag-warm] .chartbox')||b.querySelector('details[data-drag-warm] svg');
        return {pill:(b.querySelector('[data-drag-verdict]')||{}).innerText||'',text:b.innerText,search:q('[data-drag-search]'),
          rehome:q('[data-drag-rehome]'),raises:q('[data-drag-raises] li'),warm:q('[data-drag-warm-lines] li'),
          warmOpen:!!(b.querySelector('details[data-drag-warm]')||{}).open,warmChart:!!ch,
          warmLegend:ch?ch.textContent:'',
          motorsNote:q('details.mech-drag-motors td:last-child')}}""", ax)


async def tile_line(pg, run):
    return await pg.evaluate("async id=>{const e=(await dragRuns()).find(x=>x.run.id===id);return e?dragSub(e.d):null}", run)


async def banner(pg):
    return await pg.evaluate("()=>{const b=document.querySelector('#dragResult [data-drag-fault]');return b?[b.dataset.dragFault,b.innerText]:null}")


async def warm_list(pg):
    """the warm-up list of X: lines, the unchecked strokes' line numbers, and the homing lines (index, outcome)"""
    return await pg.evaluate("""()=>{const d=document.querySelector('#dragResult [data-drag-axis=x] details[data-drag-warm]');if(!d)return null;
        const li=[...d.querySelectorAll('[data-drag-warm-lines] li')];return {open:d.open,lines:li.map(x=>x.textContent),
        home:li.findIndex(x=>x.hasAttribute('data-drag-warm-home')),homes:li.map((x,i)=>x.hasAttribute('data-drag-warm-home')?[i,x.dataset.dragWarmHome]:null).filter(Boolean),
        unchecked:li.map((x,i)=>x.hasAttribute('data-drag-warm-unchecked')?i:-1).filter(i=>i>=0)}}""")


def num(v):
    """as the page prints a reading: whole numbers, one decimal for a median between two readings (16.5)"""
    return "%d" % v if v == int(v) else "%.1f" % v


async def voron(pg):
    """Alan's four Voron runs, analysed as drag.py does it now: the fault view."""
    got = {k: mock_mech_drag.load_real(DATA, k) for k in VORON}
    check(all(v is not None for v in got.values()), "Voron runs: all four are in tests/data/real_0450", [k for k, v in got.items() if v is None])
    if not all(v is not None for v in got.values()):
        return
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(2000)
    for rid, (mx, my) in VORON.items():
        name = rid[-6:]
        await open_drag(pg, rid)
        t = await clean(pg, "#dragResult", "Voron %s" % name)
        x = await axis_info(pg, "x")
        b = await banner(pg)
        check(b is not None and "G28" in b[1] and "moved nothing after that" in b[1],
              "Voron %s: the red line says what stopped it, that nothing moved after, and to home" % name, b)
        check(x is not None and x["warmOpen"] and len(x["warm"]) == 1 and x["warm"][0].startswith("warm-up at 40 mm/s, toward +X: "),
              "Voron %s: 'What the warm-up strokes read' is open with the one stroke at 40 mm/s" % name, x and x["warm"])
        if not x or not x["warm"]:
            continue
        w = x["warm"][0]
        want = []
        for motor, (med, lo, hi, z, n), sgt in (("stepper_x", mx, 0), ("stepper_y", my, -1), ):
            head = "%s median %s (" % (motor, num(med)) if lo is None else "%s median %s (%s to %s)" % (motor, num(med), num(lo), num(hi))
            want += [head, "%s of %s at 0" % (num(z), num(n))]
        check(all(s in w for s in want) and "SGT 0" in w and "SGT -1" in w,
              "Voron %s: the warm-up line gives each motor's median, range, readings at 0 and SGT (0 and -1)" % name, [w, [s for s in want if s not in w]])
        check(x["warmChart"] and "stepper_x, warm-up at 40 mm/s, toward +X" in x["warmLegend"]
              and "stepper_y, warm-up at 40 mm/s, toward +X" in x["warmLegend"],
              "Voron %s: a chart of the stroke's readings, one line per motor" % name, x["warmLegend"][:300])
        # the slower strokes of the search never ran: the page must not say they were set and each checked
        check(not any("each of them checked for a stall" in s for s in x["search"]),
              "Voron %s: no claim that slower SGT-search strokes ran and were checked (it stopped in the first)" % name, x["search"])
        check("the driver gave no reading" not in t and "driver_SGT" not in t and "Run the test again at a lower speed or with a smaller current reduction" in t,
              "Voron %s: says what was read and what to change, no 'no reading', no driver_SGT advice" % name, t[:600])
        tl = await tile_line(pg, rid)
        check(tl is not None and tl.startswith("Stopped:") and "G28" in tl, "Voron %s: the report tile's line says it stopped and to home" % name, tl)
        await shot(pg, "#mech_drag", "d0451-voron-%s.png" % name)
        await estop_in_view(pg, "Voron %s" % name)


async def replay(pg):
    """helper B's 0.45.1 search on its replay of the Voron runs (drag.run as it is now, then drag.analyze)."""
    rp = mock_mech_drag.voron_replay
    made = {}
    for i, src in enumerate(sorted(VORON)):
        made["ok%d" % i] = (rp(DATA, "20270401-09%02d00" % i, src, "ok"), "20270401-09%02d00" % i, src)
    for i, k in enumerate(("dead", "homefail", "stop", "alive")):
        made[k] = (rp(DATA, "20270401-10%02d00" % i, "20261225-201905", k), "20270401-10%02d00" % i, "")
    check(all(v[0] is not None for v in made.values()), "replay: helper B's replay of the Voron runs is there (tests/test_0451_B_rehome.py)",
          [k for k, v in made.items() if v[0] is None])
    if not all(v[0] is not None for v in made.values()):
        return
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(2000)
    # every Voron run now gets past the slow strokes, homes X and Y once and measures
    for k in ("ok0", "ok1", "ok2", "ok3"):
        _, rid, src = made[k]
        await open_drag(pg, rid)
        x = await axis_info(pg, "x")
        b = await banner(pg)
        await clean(pg, "#dragResult", "replay of %s" % src)
        check(b is None and x["pill"] == "Even" and len(x["rehome"]) == 1
              and x["rehome"][0].startswith("X and Y were homed again during the warm-up, with the printer's own settings, because the reading of stepper_y")
              and "Every stroke after it was checked." in x["rehome"][0],
              "replay of %s: measured (Even), with the line that X and Y were homed again and why, no red line" % src, [b, x["pill"], x["rehome"]])
        check(x["search"] == ["Before the warm-up at the test speed, SGT was set on slower strokes first (40, 63 mm/s). Every stroke after the homing was checked for a stall."],
              "replay of %s: the slow strokes' speeds, without claiming each of them was checked" % src, x["search"])
        check(any(r.startswith("stepper_y: SGT −1 (the printer's own) → ") and "changed after the strokes at 40 mm/s" in r for r in x["raises"])
              and any(r.startswith("stepper_x: SGT 0 (the printer's own) → ") for r in x["raises"]),
              "replay of %s: the SGT each motor went through on the slow strokes" % src, x["raises"])
        w = await warm_list(pg)
        check(w is not None and not w["open"] and w["unchecked"] == [0] and w["home"] > 0 and w["homes"] == [[w["home"], "done"]] and w["lines"][w["home"] + 1].startswith("warm-up at 63 mm/s")
              and "not checked for a stall" in w["lines"][0],
              "replay of %s: 'What the warm-up strokes read' (closed) marks the unchecked stroke and where X and Y were homed again" % src, w)
        if k == "ok0":
            await pg.click("#dragResult [data-drag-axis=x] details[data-drag-warm] summary")
            await pg.wait_for_timeout(300)
            await shot(pg, "#mech_drag", "d0451-replay-rehomed.png")
            await estop_in_view(pg, "replay, X and Y homed again")
    # stepper_y still at zero at the highest SGT tried
    _, rid, _ = made["dead"]
    await open_drag(pg, rid)
    x, b, tl = await axis_info(pg, "x"), await banner(pg), await tile_line(pg, rid)
    await clean(pg, "#dragResult", "dead reading")
    check(b is not None and b[0] == "unchecked" and "the load reading of stepper_y stayed at or near zero on the slow strokes (warm-up at 40 mm/s), "
          "even at the highest SGT tried (stepper_y 39, the printer's own −1)" in b[1] and "smaller current reduction" in b[1] and "G28" in b[1],
          "dead reading: the red line says stepper_y stayed at zero even at the highest SGT tried, and to home", b)
    check("even at the highest SGT tried (stepper_y 39)" in x["text"] and "Run the test again with a smaller current reduction (CURRENT_CUT)" in x["text"],
          "dead reading: the plugin's stop sentence is shown", x["text"][:700])
    check(tl is not None and tl.startswith("Stopped: stepper_y read zero even at the highest SGT tried, home (G28) first"), "dead reading: the tile's line", tl)
    check(x["warmOpen"] and len(x["warm"]) == 12 and any(r.startswith("stepper_y: SGT −1 → 3 → … → 39") or r.startswith("stepper_y: SGT −1 (the printer's own) → 3 → … → 39") for r in x["raises"]),
          "dead reading: every slow stroke's readings (open) and stepper_y's SGT from −1 up to 39", [x["warm"][:2], x["raises"]])
    check(x["search"] and "The test stopped on the strokes at 40 mm/s, before the test speed." in x["search"][0] and "each of them checked" not in x["search"][0],
          "dead reading: the search line says where it stopped", x["search"])
    w = await warm_list(pg)
    check(w is not None and w["unchecked"] == list(range(11)) and w["homes"] == [[11, "not_reached"]]
          and w["lines"][11].startswith("The test ended here, before X and Y were homed again"),
          "dead reading: every slow stroke at zero is marked unchecked, and that the test ended before the homing", w and [w["unchecked"], w["homes"]])
    await shot(pg, "#mech_drag", "d0451-replay-dead.png")
    await estop_in_view(pg, "dead reading")
    # homing again failed
    _, rid, _ = made["homefail"]
    await open_drag(pg, rid)
    x, b, tl = await axis_info(pg, "x"), await banner(pg), await tile_line(pg, rid)
    await clean(pg, "#dragResult", "homing failed")
    check(b is not None and b[0] == "rehome" and b[1].startswith("Homing X and Y again failed during the drag map of X (No trigger on x after full movement), so the printer's position is not known.")
          and "MotionCal moved nothing more. After a failed homing Klipper switches the motors off, so the toolhead may have been moved." in b[1]
          and "the toolhead was left where the test stopped" not in b[1] and "home the printer (G28) and check that homing works" in b[1],
          "homing again failed: the red line says so, that nothing moved after, and to home", b)
    check(tl is not None and tl.startswith("Stopped: homing X and Y again failed, home (G28) first"), "homing again failed: the tile's line", tl)
    check(x["search"] == ["Before the warm-up at the test speed, SGT was set on slower strokes first (40, 63 mm/s). The test stopped when X and Y were to be homed again, after the strokes at 40 mm/s."],
          "homing again failed: the search line says where it stopped", x["search"])
    check(x["text"].startswith("X axis") and "Homing X and Y again during the warm-up failed (No trigger on x after full movement). MotionCal moved nothing more" in x["text"]
          and "broke off during a stroke" not in x["text"] and "smaller reduction" not in x["text"],
          "homing again failed: the plugin's sentence, no 'broke off during a stroke', no advice on the current", x["text"][:600])
    w = await warm_list(pg)
    check(w is not None and w["unchecked"] == [0] and w["homes"] == [[5, "failed"]]
          and w["lines"][5].startswith("Homing X and Y again failed here (No trigger on x after full movement)"),
          "homing again failed: the unchecked slow stroke is marked and the failed homing comes after the last stroke", w and [w["unchecked"], w["homes"]])
    await shot(pg, "#dragResult", "d0451-replay-homefail.png")
    # a Stop before the homing
    _, rid, _ = made["stop"]
    await open_drag(pg, rid)
    b = await banner(pg)
    await clean(pg, "#dragResult", "stop before homing")
    check(b is not None and b[0] == "unchecked" and "(a slow stroke at 40 mm/s whose reading sat at or near zero, before X and Y were homed again)" in b[1] and "G28" in b[1],
          "a Stop before the homing: the red line names the unchecked slow stroke and asks to home", b)
    w = await warm_list(pg)
    check(w is not None and w["unchecked"] == [0] and w["homes"] == [[3, "not_reached"]],
          "a Stop before the homing: the unchecked stroke is marked, then 'ended here, before X and Y were homed again'", w and [w["unchecked"], w["homes"], w["lines"]])
    await shot(pg, "#dragResult", "d0451-replay-stop.png")
    # every reading alive: no homing, the SGT list still shown
    _, rid, _ = made["alive"]
    await open_drag(pg, rid)
    x = await axis_info(pg, "x")
    check(x["rehome"] == [] and x["search"] == ["Before the warm-up at the test speed, SGT was set on slower strokes first (40, 63 mm/s), each of them checked for a stall."]
          and any(r.startswith("stepper_x: SGT 0 (the printer's own) → 2") for r in x["raises"]) and not x["warm"],
          "every reading alive: no homing line, each slow stroke checked, the SGT list", x)
    # the other results list names the faults
    await open_drag(pg, made["ok0"][1])
    fl = await pg.evaluate("()=>[...document.querySelectorAll('#dragEarlier tr')].map(r=>r.innerText)")
    check(any("20270401-100100" in r and "homing again failed" in r for r in fl), "the earlier results list says 'homing again failed'", fl[:6])
    # the start dialog says so for StallGuard2 drivers (the mock's own are TMC2209: nothing said)
    t = await pg.evaluate("""()=>[dragSearchText(mechInfo&&mechInfo.drag),dragSearchText({axes:{x:{ok:true,motors:[{stepper:'stepper_x',ok:true,reg:'DRV_STATUS'},
        {stepper:'stepper_y',ok:true,reg:'DRV_STATUS'}]},y:{ok:true,motors:[{stepper:'stepper_x',ok:true,reg:'DRV_STATUS'}]}}})]""")
    check(t[0] == "" and "(stepper_x, stepper_y: StallGuard2)" in t[1] and "X and Y are homed again" in t[1] and "with the printer's own driver settings" in t[1],
          "start dialog: the slow strokes and the homing are told before the start on StallGuard2 drivers only", t)
    await pg.evaluate("""()=>{const i=JSON.parse(JSON.stringify(mechInfo.drag));Object.values(i.axes).forEach(a=>(a.motors||[]).forEach(m=>{m.reg='DRV_STATUS';m.driver='tmc5160';m.source='SpreadCycle';m.reading='sg_result (SpreadCycle)'}));dragStart(i)}""")
    await pg.wait_for_selector("#dragSearch", state="visible", timeout=8000)
    await pg.evaluate("()=>document.getElementById('dragSearch').scrollIntoView({block:'center'})")
    await shot(pg, "#confirm", "d0451-dialog.png")
    de = await pg.evaluate("""()=>{const b=document.querySelector('#confirm [data-estop]');if(!b)return null;const q=b.getBoundingClientRect();
        return q.width>0&&q.height>0&&/EMERGENCY STOP/.test(b.textContent)}""")
    check(bool(de), "start dialog: its own EMERGENCY STOP button is there", de)
    await pg.evaluate("()=>{const n=document.getElementById('cfNo');if(n)n.click()}")
    await pg.wait_for_timeout(300)
    # the help
    await open_drag(pg, made["ok0"][1])
    await pg.evaluate("()=>{const b=document.querySelector('#mech_drag .hbtn');if(b)b.click()}")
    await pg.wait_for_timeout(300)
    hb = await pg.evaluate("()=>{const b=document.querySelector('.helpbox[data-helpbox=\"mech_drag\"]');return b?b.textContent:''}")
    need = ["X and Y are homed again", "the printer's own driver settings go back first", "counts as checked", "with the highest SGT tried, the test stops there",
            "homing again during the warm-up that failed", "Do not change driver_SGT in printer.cfg"]
    check(hb and all(n in hb for n in need), "drag help: the raised SGT on slow strokes, the homing, alive readings, the stop at the highest SGT",
          [n for n in need if n not in hb] or hb[:200])
    # phone width
    await pg.set_viewport_size({"width": 390, "height": 844})
    await open_drag(pg, made["ok0"][1])
    ov = await pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth+1")
    check(ov, "phone width: the report with the homing line does not overflow sideways")
    await estop_in_view(pg, "phone width")
    await shot(pg, "#dragResult [data-drag-axis=x]", "d0451-phone-rehomed.png")
    await pg.set_viewport_size({"width": 1300, "height": 950})


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(2500)
        await voron(pg)
        await replay(pg)
        check(not errs, "no page errors", errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
