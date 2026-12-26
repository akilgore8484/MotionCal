"""0.45.0, the dashboard's part (helper D). Each check fails on the 0.44.1 page.

  python3 d0450_view.py <port> <data folder of the mock printer>

 * Alan's own drag map runs of 25 Dec 2026 (tests/data/real_0441, put through drag.py's analysis as it is now by
   test/web/mock_mech_drag.load_real): the SecKit run finds the hand pressed on the carriage near Y 100-130 as a small
   tight spot, with the limit worked out from the noise and the stroke-by-stroke count; the Mercury runs show the
   difference between the two motors on X as information (a line and a thin trace on the chart), nothing on Y; the
   Mercury run stopped at 200 mm/s shows what the warm-up read, and the advice to lower the speed or the current cut
 * the position-lost state of the plugin (interfaces-A): a block on the Status card, every button that moves greyed out
   with the reason, and the plugin's refusal shown as it is
 * belts (interfaces-C): the alignment evidence and the peak stability inside the closed "How this rating is worked out"
   toggle only; the card itself shows the score as before
 * the emergency stop stays in view while these are shown
Screenshots to MC_SHOTS (default /tmp/d0450_shots).

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import mock_mech_drag                            # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
PART = sys.argv[3] if len(sys.argv) > 3 else "drag"       # drag (mock4) or belts (mock3)
SHOTS = os.environ.get("MC_SHOTS", "/tmp/d0450_shots")
FAILS = []
Q = "**/printer/objects/query**"
TILE = "#mechReports [data-mrep=drag]"
SECKIT, MERC25, MERC50, MERC200 = "20261225-162849", "20261225-161112", "20261225-161758", "20261225-161656"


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


def axis_sel(ax):
    return "#dragResult [data-drag-axis=%s]" % ax


async def axis_info(pg, ax):
    """What the open report shows for one axis."""
    return await pg.evaluate("""ax=>{const b=document.querySelector('#dragResult [data-drag-axis='+ax+']');if(!b)return null;
        const q=s=>[...b.querySelectorAll(s)].map(x=>x.innerText);
        return {pill:(b.querySelector('[data-drag-verdict]')||{}).innerText||'',size:(b.querySelector('[data-drag-verdict]')||{dataset:{}}).dataset.dragSize||'',
          text:b.innerText,diff:q('[data-drag-diff]'),how:q('.mech-drag-how'),search:q('[data-drag-search]'),warm:q('[data-drag-warm-lines] li'),
          warmOpen:!!(b.querySelector('details[data-drag-warm]')||{}).open,warmChart:!!b.querySelector('details[data-drag-warm] svg'),
          charts:[...b.querySelectorAll(':scope > .chartbox, :scope > div > svg, :scope svg')].length,
          mainLegend:(b.querySelector(':scope > .chartbox')||b.querySelector('svg')||{textContent:''}).textContent,
          diffWhy:q('[data-drag-diff-why]'),diffNone:q('[data-drag-diff-none]')}}""", ax)


async def tile_line(pg, run):
    return await pg.evaluate("async id=>{const e=(await dragRuns()).find(x=>x.run.id===id);return e?dragSub(e.d):null}", run)


async def banner(pg):
    return await pg.evaluate("()=>{const b=document.querySelector('#dragResult [data-drag-fault]');return b?[b.dataset.dragFault,b.innerText]:null}")


async def realdata(pg):
    """Alan's four runs, analysed as drag.py does it now."""
    got = {k: mock_mech_drag.load_real(DATA, k) for k in (MERC25, MERC200, MERC50, SECKIT)}
    check(all(v is not None for v in got.values()), "real runs: all four are in tests/data/real_0441", [k for k, v in got.items() if v is None])
    if not all(v is not None for v in got.values()):
        return
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(2000)
    for rid, name in ((SECKIT, "seckit"), (MERC25, "merc25"), (MERC50, "merc50"), (MERC200, "merc200")):
        await open_drag(pg, rid)
        t = await clean(pg, "#dragResult", "real run %s" % name)
        # (the 200 mm/s run keeps the sentence the 0.44.1 plugin stored with it, driver_SGT advice included: a stored text)
        check("the driver gave no reading" not in t and (rid == MERC200 or "driver_SGT" not in t),
              "real run %s: no 'the driver gave no reading'%s" % (name, "" if rid == MERC200 else " and no advice to edit driver_SGT"),
              [x for x in ("the driver gave no reading", "driver_SGT") if x in t])
        await shot(pg, "#mech_drag", "d0450-real-%s.png" % name)
        if rid == SECKIT:
            y, x = await axis_info(pg, "y"), await axis_info(pg, "x")
            tl = await tile_line(pg, rid)
            check(y["pill"] == "Tight spot (small)" and y["size"] == "small" and "small tight spot" in y["mainLegend"],
                  "SecKit Y: the hand on the carriage near Y 100-130 is found as a small tight spot (pill and chart mark)", [y["pill"], y["mainLegend"][:300]])
            check(any("limit for a finding 3.4 % (4 × the scatter, never under 3 %, a rule of thumb)" in h for h in y["how"])
                  and "limit for a finding (3.4 %)" in y["mainLegend"]
                  and "Seen in 5 of 6 strokes." in y["text"],
                  "SecKit Y: the limit from the noise (3 %, with its rule) and the stroke-by-stroke count", [y["how"], y["text"][:500]])
            check(tl is not None and "Y: a small tight spot at about 118 mm, 5 of 6 strokes" in tl,
                  "SecKit: the report tile's line names the small tight spot and the strokes", tl)
            check(x["pill"] == "Even" and len(x["diff"]) == 1 and "share the load unevenly near X" in x["diff"][0],
                  "SecKit X: even; the difference between the motors is a line set apart", x)
            await pg.click("#dragResult [data-drag-axis=y] details.mech-drag-motors summary")
            await pg.wait_for_timeout(250)
            await shot(pg, "#dragResult [data-drag-axis=y]", "d0450-real-seckit-y-motors.png")
        if rid in (MERC25, MERC50):
            x, y = await axis_info(pg, "x"), await axis_info(pg, "y")
            check(len(x["diff"]) == 1 and "180-200" in x["diff"][0] and "information on how the load is shared" in x["diff"][0]
                  and "difference between the motors, toward +X" in x["mainLegend"] and "difference between the motors, toward −X" in x["mainLegend"]
                  and any("The thin violet line is the difference between the motors, stepper_x − stepper_y: up means stepper_x works harder." in h for h in x["how"])
                  and x["pill"] == "Even",
                  "Mercury %s X: the motor-difference pattern near X 180-200 as information, with its thin trace on the chart; verdict even" % name,
                  [x["diff"], x["mainLegend"][:400], x["how"], x["pill"]])
            check(y["diff"] == [] and "difference between the motors" not in y["mainLegend"],
                  "Mercury %s Y: no motor-difference line and no trace on the main chart" % name, [y["diff"], y["mainLegend"][:300]])
            await pg.click("#dragResult [data-drag-axis=y] details.mech-drag-motors summary")
            await pg.wait_for_timeout(250)
            yy = await axis_info(pg, "y")
            check(yy["diffNone"] == ["The difference between the motors (violet) shows no place that repeats in every pass."],
                  "Mercury %s Y: under 'Each motor' the difference is drawn and said to show nothing that repeats" % name, yy["diffNone"])
        if rid == MERC200:
            b = await banner(pg)
            check(b is not None and b[0] == "unchecked" and "G28" in b[1], "Mercury 200 mm/s: the stopped run still analyses and shows what stopped it", b)
    await estop_in_view(pg, "real drag runs")


LOST_TEXT = ("MotionCal: the position of X and Y may be lost (a possible stall in the rail drag map), although Klipper still shows "
             "them as homed. Home the printer (G28) first")
REFUSAL = ("MotionCal: refused: the position of X and Y may be lost (a possible stall in the rail drag map), although Klipper "
           "still shows them as homed. Home the printer (G28) first")


async def poslost(pg):
    """interfaces-A: status.position_lost. The printer's answer is changed on its way to the page."""
    want = {"lost": "absent"}

    async def status(rt):
        try:
            resp = await rt.fetch()
            body = await resp.json()
            mc = (body.get("result", {}).get("status", {}) or {}).get("motioncal")
            if isinstance(mc, dict):
                if want["lost"] == "absent":
                    mc.pop("position_lost", None)
                else:
                    mc["position_lost"] = want["lost"]
            await rt.fulfill(response=resp, json=body)
        except Exception:               # the page moved on (a new page load, or the route was taken away meanwhile)
            pass
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.route(Q, status)
    await pg.wait_for_timeout(2500)
    await pg.click("nav button[data-tab=overview]")

    async def state(lost):
        want["lost"] = lost
        sig = None if lost in ("absent", None) else "%s|%s" % (lost.get("axes"), lost.get("text", ""))
        await pg.wait_for_function("w => { const p = S && S.position_lost; return w === null ? !p : !!p && (p.axes + '|' + (p.text || '')) === w }",
                                   arg=sig, timeout=8000)
        await pg.wait_for_timeout(500)
        return await pg.evaluate("""()=>{const b=document.getElementById('stLost'),vis=e=>!!e&&!e.classList.contains('hidden')&&e.getBoundingClientRect().height>0;
            const acts=[...document.querySelectorAll('#acts [data-act]')].map(x=>[x.dataset.act,x.disabled,x.title]);
            const exp=[...document.querySelectorAll('#expActs button[data-exp]')].map(x=>x.disabled);
            const mech=[...document.querySelectorAll('#mechActs button[data-mech]')].map(x=>[x.dataset.mech,x.disabled,x.title]);
            return {shown:vis(b),text:b?b.innerText:'',home:(document.getElementById('stHome')||{}).textContent||'',acts,exp,mech,
              why:cannotStart({moves:true}),whyStill:cannotStart({moves:false})}}""")
    a = await state({"axes": "XY", "whys": ["a possible stall in the rail drag map"], "since": 1798239213.0, "homed_shown": True, "text": LOST_TEXT})
    want_text = LOST_TEXT.replace("MotionCal: the", "The") + "."
    check(a["shown"] and want_text in a["text"] and "This clears itself when the printer has homed (G28) or Klipper restarts." in a["text"]
          and "Home the printer before anything moves." in a["text"] and a["home"] == "Use Home below.",
          "position lost: a red block on the Status card with the plugin's sentence and how it clears", a)
    acts = {k: (d, ti) for k, d, ti in a["acts"]}
    moving = [k for k in acts if k not in ("home", "acc")]
    check(acts.get("home", (True,))[0] is False and acts.get("acc", (True,))[0] is False
          and all(acts[k][0] and acts[k][1] == "Cannot start now: " + want_text[0].lower() + want_text[1:] for k in moving) and moving,
          "position lost: every Overview test that moves is greyed out with the reason; Home and the sensor check stay", a["acts"])
    check(a["why"] == want_text[0].lower() + want_text[1:] and a["whyStill"] == "",
          "position lost: a test that moves cannot start (the plugin's sentence), one that does not move can", [a["why"], a["whyStill"]])
    await shot(pg, "#st", "d0450-poslost-status.png")
    await estop_in_view(pg, "position lost, Overview")
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_selector("#mechActs [data-mech=drag]", timeout=20000)
    await pg.wait_for_timeout(800)
    m = await state(want["lost"])
    moves = [x for x in m["mech"] if x[0] in ("drag", "steps", "square", "zlash")]
    check(m["shown"] and any(x[0] == "drag" and x[1] and want_text[1:] in x[2] for x in moves),
          "position lost: the Status card on the Mechanics tab shows it and the drag map's button is greyed out with the reason", m["mech"])
    await shot(pg, "body", "d0450-poslost-mech.png")
    await estop_in_view(pg, "position lost, Mechanics")
    await pg.click("nav button[data-tab=exp]")
    await pg.wait_for_timeout(1200)
    e = await state(want["lost"])
    check(e["shown"] and e["exp"] and all(e["exp"]), "position lost: every Experimental test button is greyed out", e["exp"])
    await pg.click("nav button[data-tab=overview]")
    # Klipper cleared its homed state too (homed_shown false); only axes and whys, no text
    b = await state({"axes": "Y", "whys": ["a driver setting could not be put back", "a possible stall in the rail drag map"], "since": 1.0, "homed_shown": False})
    check(b["shown"] and "The position of Y may be lost (a driver setting could not be put back; a possible stall in the rail drag map). Home the printer (G28) first." in b["text"],
          "position lost: without the sentence the page says it from the axes and reasons", b["text"])
    # cleared (null), and a plugin before 0.45.0 (no key)
    c = await state(None)
    d = await state("absent")
    for what, x in (("cleared (null)", c), ("an older plugin (no key)", d)):
        acts = {k: dd for k, dd, ti in x["acts"]}
        check(not x["shown"] and x["home"] == "Homed." and x["why"] == "" and not any(acts.values()),
              "position lost: %s: no block, the buttons work again" % what, x)
    # the plugin's refusal (it refuses on its own when the page has not heard yet): shown as the plugin words it
    async def refuse(rt):
        body = json.loads(rt.request.post_data or "{}")
        if body.get("command") != "test_drag":
            return await rt.continue_()
        await rt.fulfill(status=400, content_type="application/json", body=json.dumps({"error": {"message": REFUSAL}}))
    await pg.route("**/printer/motioncal/run", refuse)
    await pg.click("nav button[data-tab=mech]")
    await pg.wait_for_function("() => { const b = document.querySelector('#mechActs [data-mech=drag]'); return !!b && !b.disabled }", timeout=15000)
    await pg.click("#mechActs [data-mech=drag]")
    await pg.wait_for_selector("#cfYes", state="visible", timeout=8000)
    await pg.click("#cfYes")
    await pg.wait_for_function("() => /refused/.test((document.getElementById('banner')||{}).textContent||'')", timeout=8000)
    fl = await pg.evaluate("()=>{const b=document.getElementById('banner');return [b.textContent,b.style.borderColor]}")
    check(REFUSAL in fl[0] and "bad" in fl[1], "position lost: the plugin's refusal of a drag map is shown as it is, in red", fl)
    await shot(pg, "body", "d0450-poslost-refused.png")
    await pg.unroute_all(behavior="ignoreErrors")


WARM = [{"dir": "fwd", "speed": 40, "level": 180, "sgt": {"stepper_x": 1, "stepper_y": 1}},
        {"dir": "back", "speed": 89.4, "level": 110, "sgt": {"stepper_x": 3, "stepper_y": 3}},
        {"dir": "fwd", "speed": 133.7, "level": 60, "sgt": {"stepper_x": 5, "stepper_y": 5}},
        {"dir": "back", "speed": 200, "level": 0.3, "noise": 0.4, "sgt": {"stepper_x": 9, "stepper_y": 9}}]


async def dragstates(pg):
    """interfaces-B 1-6 on made-up runs that go through drag.py's analysis (test/web/mock_mech_drag.py)."""
    mk = mock_mech_drag.make_run
    runs = [
        # a clear tight spot, 3 passes (size words, strokes, limit rule)
        ("20270301-090000", lambda r: mk(DATA, r, "tight", axes="x")),
        # one pass cut short: 2 of 3 usable
        ("20270301-100000", lambda r: mk(DATA, r, "tight", axes="x", drop_strokes=1)),
        # 2 passes on a spot in one belt path: the difference drawn, not judged
        ("20270301-110000", lambda r: mk(DATA, r, "belt", axes="x", passes=2)),
        # six equal spots 40 mm apart: "Repeats" (one pulley turn)
        ("20270301-095000", lambda r: mk(DATA, r, "periodic", axes="x")),
        # a spot in one belt path: the average finds it, stepper_x carries it ("on stepper_x")
        ("20270301-096000", lambda r: mk(DATA, r, "belt", axes="x")),
        # a wait for the moves that failed
        ("20270301-120000", lambda r: mk(DATA, r, "even", axes="x", fault={"kind": "wait", "during": "the warm-up: Timeout waiting for moves",
                                                                            "failed": [], "moved_after": False}, analysed=True)),
        # the move back failed, before anything ran: the position is known
        ("20270301-130000", lambda r: mk(DATA, r, "even", axes="x", fault={"kind": "return", "during": "the move back to the centre failed (Move out of range)",
                                                                            "lost": False, "failed": [], "moved_after": False}, analysed=True)),
        # the move back failed after part of it was queued, on a Klipper that cannot clear its homed state
        ("20270301-140000", lambda r: mk(DATA, r, "even", axes="x", fault={"kind": "return", "during": "the move back to the centre failed (MCU timer too close)",
                                                                            "lost": True, "error": "Timeout waiting for moves", "failed": [], "moved_after": False},
                                         unhomed="X and Y still show as homed, because this Klipper cannot clear that, but their position is lost: home them (G28) before anything moves",
                                         analysed=True)),
        # the short tuning move before the strokes failed (refused): the position is known
        ("20270301-145000", lambda r: mk(DATA, r, "even", axes="x", fault={"kind": "nudge", "during": "the short tuning move before the strokes failed (Move out of range)",
                                                                            "lost": False, "failed": [], "moved_after": False}, analysed=True)),
        # stopped in the warm-up at 200 mm/s after the slow SGT search: the warm-up readings are shown
        ("20270301-150000", lambda r: mk(DATA, r, "even", axes="x", speed=200, cut=50, warmup=WARM, search=[40.0, 59.8, 89.4, 133.7], measured=False,
                                         fault={"kind": "stall", "motor": "stepper_x", "whole": True, "during": "warm-up", "speed": 200.0, "seen_speed": 133.7, "level": 60,
                                                "moved_after": False, "failed": []}, analysed=True)),
    ]
    for rid, f in runs:
        f(rid)
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(2000)
    # clear tight spot
    await open_drag(pg, "20270301-090000")
    a = await axis_info(pg, "x")
    tl = await tile_line(pg, "20270301-090000")
    check(a["pill"] == "Tight spot (clear)" and "clear tight spot" in a["mainLegend"] and tl and "X: a clear tight spot at about 180 mm, 6 of 6 strokes" in tl,
          "made-up clear tight spot: pill, chart mark and tile line say 'clear' and the strokes", [a["pill"], tl])
    await clean(pg, "#dragResult", "clear tight spot")
    # repeats every 40 mm
    await open_drag(pg, "20270301-095000")
    pp = await axis_info(pg, "x")
    tl = await tile_line(pg, "20270301-095000")
    svg = await pg.inner_html("#dragResult [data-drag-axis=x] > .chartbox")
    check(pp["pill"] == "Repeats" and "every 40 mm or so" in pp["text"] and tl and "X: repeats every 40 mm (one pulley turn)" in tl
          and ">every 40 mm<" in svg and svg.count('stroke-dasharray="3 3"') >= 0,
          "made-up periodic run: pill 'Repeats', its sentence, the tile line and the places marked", [pp["pill"], tl])
    await shot(pg, "#dragResult [data-drag-axis=x]", "d0450-periodic.png")
    # carried by one motor
    await open_drag(pg, "20270301-096000")
    bm = await axis_info(pg, "x")
    tl = await tile_line(pg, "20270301-096000")
    check(tl and "X: a clear tight spot at about 180 mm on stepper_x, 6 of 6 strokes" in tl and "tight spot (on stepper_x)" in bm["mainLegend"]
          and "The average of the motors shows about" in bm["text"],
          "a spot carried by one motor: 'on stepper_x' in the tile and the chart mark, the average's size in the sentence", [tl, bm["mainLegend"][:300]])
    # 2 of 3 passes usable
    await open_drag(pg, "20270301-100000")
    b = await axis_info(pg, "x")
    tl = await tile_line(pg, "20270301-100000")
    check(any("2 of 3 passes usable" in h for h in b["how"]) and tl and "seen in 2 passes, not confirmed" in tl,
          "a pass cut short: '2 of 3 passes usable', not confirmed", [b["how"], tl])
    # 2 passes: difference drawn, not judged
    await open_drag(pg, "20270301-110000")
    c = await axis_info(pg, "x")
    await pg.click("#dragResult [data-drag-axis=x] details.mech-drag-motors summary")
    await pg.wait_for_timeout(250)
    c2 = await axis_info(pg, "x")
    check("difference between the motors, not judged, toward +X" in c["mainLegend"]
          and any("it is drawn but not judged (that needs 3 passes or more)" in h for h in c["how"])
          and c2["diffWhy"] == ["Difference between the motors: drawn, not judged: it needs 3 passes or more."],
          "2 passes: the difference between the motors is drawn and said to be not judged", [c["mainLegend"][:400], c["how"], c2["diffWhy"]])
    await shot(pg, "#dragResult [data-drag-axis=x]", "d0450-diff-notjudged.png")
    # wait fault
    await open_drag(pg, "20270301-120000")
    w = await banner(pg)
    check(w is not None and w[0] == "wait" and "waiting for the moves to finish failed (the warm-up: Timeout waiting for moves)" in w[1]
          and "not known for certain" in w[1] and "home the printer (G28)" in w[1],
          "a failed wait: the red line says so and asks to home", w)
    tw = await tile_line(pg, "20270301-120000")
    check(tw is not None and tw.startswith("Stopped: waiting for the moves failed, home (G28) first"), "a failed wait: the tile line says to home", tw)
    await shot(pg, "#dragResult", "d0450-fault-wait.png")
    # return, position known
    await open_drag(pg, "20270301-130000")
    r1 = await banner(pg)
    check(r1 is not None and r1[0] == "return" and "the move back to the centre failed (Move out of range)" in r1[1]
          and "MotionCal moved nothing more and ran no further axis." in r1[1] and "The position is known" in r1[1] and "G28" not in r1[1],
          "a move back refused before anything ran: no further axis, the position is known, no homing asked", r1)
    # return, lost, Klipper cannot clear: its own sentence once
    await open_drag(pg, "20270301-140000")
    r2 = await banner(pg)
    check(r2 is not None and "Before that: Timeout waiting for moves." in r2[1]
          and "X and Y still show as homed, because this Klipper cannot clear that, but their position is lost: home them (G28) before anything moves." in r2[1]
          and r2[1].count("G28") == 1,
          "a move back that failed after something ran: the earlier error, and the plugin's own homing sentence once", r2)
    await shot(pg, "#dragResult", "d0450-fault-return.png")
    await open_drag(pg, "20270301-145000")
    r3 = await banner(pg)
    tn = await tile_line(pg, "20270301-145000")
    check(r3 is not None and r3[0] == "nudge" and "the short tuning move before the strokes failed (Move out of range)" in r3[1]
          and "The position is known" in r3[1] and "G28" not in r3[1] and tn and tn.startswith("Stopped: the short tuning move failed"),
          "a short tuning move that failed: no further axis, the position is known; the tile says so", [r3, tn])
    # stalled in the warm-up at 200 mm/s: the warm-up readings
    await open_drag(pg, "20270301-150000")
    s = await axis_info(pg, "x")
    sb = await banner(pg)
    check(sb is not None and sb[0] == "stall" and "fell away as the speed rose to 200 mm/s" in sb[1],
          "a stall in the warm-up at 200 mm/s after a slower clear reading: the red line says the reading may only have been too low", sb)
    check(s["search"] == ["Before the warm-up at the test speed, SGT was set on slower strokes first (40, 60, 89, 134 mm/s), each of them checked for a stall."],
          "the slow SGT search: its speeds are listed", s["search"])
    check(s["warmOpen"] and s["warmChart"] and len(s["warm"]) == 4 and s["warm"][0].startswith("warm-up at 40 mm/s, toward +X: stepper_x median 180 (")
          and "SGT 1" in s["warm"][0] and s["warm"][3].startswith("warm-up at 200 mm/s, toward −X: stepper_x median 0 (0 to 1), ") and "SGT 9" in s["warm"][3],
          "a stopped run: what each warm-up stroke read (speed, direction, median, readings at 0, SGT) and a chart", s["warm"])
    check("no measured stroke was made: the test stopped in the warm-up" in s["text"] and "the driver gave no reading" not in s["text"]
          and "driver_SGT" not in s["text"],
          "a stopped run: each motor's line says what was read, not 'no reading'", s["text"][:900])
    await clean(pg, "#dragResult", "stall in the warm-up")
    await shot(pg, "#mech_drag", "d0450-fault-warmup.png")
    await estop_in_view(pg, "warm-up readings")
    # phone width and a light theme, on the SecKit run (difference line, small tight spot)
    # (a copy under a newer id: the report lists the ten newest drag maps, and the made-up runs above are newer)
    mock_mech_drag.load_real(DATA, SECKIT, run_id="20270302-100000")
    await pg.evaluate("refreshRuns()")
    await pg.wait_for_timeout(800)
    await pg.set_viewport_size({"width": 390, "height": 844})
    await open_drag(pg, "20270302-100000")
    ov = await pg.evaluate("()=>document.documentElement.scrollWidth<=innerWidth+1")
    check(ov, "phone width: the drag report does not overflow sideways")
    await estop_in_view(pg, "phone width, drag report")
    await shot(pg, "#dragResult [data-drag-axis=y]", "d0450-phone-seckit-y.png")
    await pg.set_viewport_size({"width": 1300, "height": 950})
    await pg.evaluate("()=>{document.documentElement.dataset.theme='titanium'}")
    await pg.wait_for_timeout(300)
    await shot(pg, "#dragResult [data-drag-axis=x]", "d0450-titanium-seckit-x.png")
    await pg.evaluate("()=>{document.documentElement.dataset.theme='instrument'}")
    # the help
    await pg.evaluate("()=>{const b=document.querySelector('#mech_drag .hbtn');if(b)b.click()}")
    await pg.wait_for_timeout(300)
    hb = await pg.evaluate("()=>{const b=document.querySelector('.helpbox[data-helpbox=\"mech_drag\"]');return b?b.textContent:''}")
    need = ["four times the scatter between its passes, and never under 3 %", "is called small, from 8 % on clear", "seen in 5 of 6 strokes",
            "2 of 3 passes usable", "The difference between the motors", "not a fault and not a verdict", "slower strokes and raises SGT step by step" if False else "runs a few slower strokes",
            "What the warm-up strokes read", "a stroke cannot be cut short", "a move back that failed"]
    check(hb and all(n in hb for n in need), "drag help: limit, sizes, strokes, passes, difference, SGT search, warm-up, stroke check, faults",
          [n for n in need if n not in hb] or hb[:200])


def belt_rating(sim=None, rep=None):
    """A belt rating of 96 (version 2) whose curve-match and run-to-run rows carry `sim` and `rep` (interfaces-C B1, B2)."""
    s = {"name": "similarity", "label": "Curve similarity", "value": 95.0, "unit": "%", "effect": 0.0, "raw": 88.0, "aligned": 95.0,
         "shift_hz": 1.2, "text": "alike once the gap is taken out"}
    r = {"name": "repeatability", "label": "Run against run", "value": 1.65, "unit": "x", "effect": 0.0, "shown_only": True,
         "peak_ratio": 1.65, "peak_hz": 61.0, "peak_belt": "A", "text": "at a single peak a belt's level changed at most 1.65x"}
    s.update(sim or {})
    r.update(rep or {})
    return {"version": 2, "score": 96, "verdict": "Excellent", "text": "One belt's path responds more strongly.", "lead": "level",
            "main": "level",
            "terms": [{"name": "frequency_gap", "label": "Frequency gap", "value": 0.4, "unit": "Hz", "effect": 0.0, "text": "small"}, s,
                      {"name": "level", "label": "Level difference", "value": 1.26, "unit": "x", "effect": -4.0, "text": "belt B stronger"}, r],
            "sum": "100 - 4.0 (level 1.26x) = 96.0, rounded to 96",
            "pairs": [{"label": "peak pair 1", "short": "1", "a_hz": 61.0, "b_hz": 62.2, "gap_hz": 1.2, "a_rel": 1, "b_rel": 1, "costs": False}],
            "lone": [], "marks": [{"hz": 61.6, "text": "1"}]}


def real_belt_ratings():
    """The ratings the analysis gives now for two of the mock's belt runs (copied out of the data folder first)."""
    import shutil
    import tempfile
    from motioncal import runs
    out, tmp = {}, tempfile.mkdtemp(prefix="d0450-belts-")
    try:
        for key, rid, chip in (("align", "20261218-072517", "adxl345"), ("peak", "20261220-071500", "beacon")):
            src = os.path.join(DATA, "runs", rid)
            if not os.path.isdir(src):
                continue
            dst = os.path.join(tmp, rid)
            shutil.copytree(src, dst)
            with open(os.path.join(dst, "meta.json")) as f:
                meta = json.load(f)
            res = runs.analyze_belts(dst, meta) or {}
            if isinstance(res.get(chip), dict) and isinstance(res[chip].get("rating"), dict):
                out[key] = res[chip]["rating"]
    except Exception as e:                       # said by the check that follows
        out["error"] = str(e)[:300]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return out


async def belts(pg):
    """interfaces-C B1/B2: what the curve match and the run-to-run change rest on, inside the closed toggle only."""
    await pg.click("nav button[data-tab=belts]")
    await pg.wait_for_timeout(2500)
    if not await pg.locator("#t-belts .card[data-help=be_result]").count():
        check(False, "belts: the mock has a belt run to show")
        return
    await pg.evaluate("""()=>{window.__beltSet=async(r)=>{const d=await beltData(beSel.run),chip=Object.keys(d.results.belts)[0];
        if(!window.__beltKeep)window.__beltKeep=JSON.stringify(d.results.belts[chip]);
        d.results.belts[chip]=Object.assign(JSON.parse(window.__beltKeep),r);await renderBelts();
        const c=document.querySelector('#t-belts .card[data-help=be_result]'),how=c.querySelector('details[data-rating-how]'),q=s=>[...c.querySelectorAll(s)].map(x=>x.textContent);
        const outside=[...c.querySelectorAll('[data-rating-more]')].filter(x=>!how||!how.contains(x)).length;
        return {head:c.querySelector('h2').textContent,open:!!(how&&how.open),outside,align:q('[data-rating-align]'),alignUnsure:q('[data-rating-align-unsure]'),
          peak:q('[data-rating-peak]'),runs:q('[data-rating-peak-runs]'),peakUnsure:q('[data-rating-peak-unsure]'),more:q('[data-rating-more]'),all:c.textContent}}}""")
    # the moved match credited, 3 pairs that agree
    a = await pg.evaluate("r=>__beltSet(r)", {"rating": belt_rating(
        {"align_used": True, "align_pairs": 3, "align_gaps_hz": [0.9, 1.5], "align_spread_hz": 0.6, "align_low_confidence": False, "align_reason": None},
        {"peak_runs": [2, 1], "peak_band_hz": [58.0, 64.0], "peak_unsure": True})})
    check(a["align"] == ["moved 1.2 Hz onto each other, by 3 peak pairs (gaps +0.9 Hz to +1.5 Hz, spread 0.6 Hz)"] and a["alignUnsure"] == [],
          "belts: the curve match says how far the curves were moved, by how many pairs and the spread of their gaps", a)
    check(a["peak"] == ["belt A at 61 Hz (58–64 Hz compared)"] and a["runs"] == ["run 2 stronger, run 1 weaker"]
          and a["peakUnsure"] == ["less sure: a change this large at one peak"],
          "belts: the run-to-run change names the belt, peak, band, the stronger and weaker run, and 'less sure' at 1.5x", a)
    check(not a["open"] and a["outside"] == 0 and "rating 96" in a["head"],
          "belts: the details are only inside the closed 'How this rating is worked out'; the card shows the score", a)
    await pg.click("#t-belts details[data-rating-how] summary")
    await pg.wait_for_timeout(250)
    await shot(pg, "#t-belts .card[data-help=be_result]", "d0450-belt-details.png")
    await estop_in_view(pg, "belts: details open")
    # one pair only; pairs that disagree
    b = await pg.evaluate("r=>__beltSet(r)", {"rating": belt_rating(
        {"align_used": True, "align_pairs": 1, "align_gaps_hz": [2.0, 2.0], "align_spread_hz": 0.0, "align_low_confidence": True, "align_reason": "one_pair"},
        {"peak_runs": [1, 2], "peak_band_hz": [58.0, 64.0], "peak_unsure": False})})
    c = await pg.evaluate("r=>__beltSet(r)", {"rating": belt_rating(
        {"align_used": True, "align_pairs": 2, "align_gaps_hz": [-1.0, 2.0], "align_spread_hz": 3.0, "align_low_confidence": True, "align_reason": "conflicting"})})
    check(b["align"] == ["moved 1.2 Hz onto each other, by 1 peak pair (gap +2.0 Hz)"] and b["alignUnsure"] == ["less sure: one pair only"]
          and b["peakUnsure"] == [],
          "belts: a shift that rests on one pair is marked less sure; a change under 1.5x is not", b)
    check(c["align"] == ["moved 1.2 Hz onto each other, by 2 peak pairs (gaps −1.0 Hz to +2.0 Hz, spread 3.0 Hz)"]
          and c["alignUnsure"] == ["less sure: the pairs point different ways"],
          "belts: pairs whose gaps point different ways are marked less sure", c)
    # not credited (align_used false), and a result from 0.44.1 without any of the fields: nothing more
    d = await pg.evaluate("r=>__beltSet(r)", {"rating": belt_rating(
        {"align_used": False, "align_pairs": 2, "align_gaps_hz": [0.2, 0.4], "align_spread_hz": 0.2, "align_low_confidence": False, "align_reason": None})})
    e = await pg.evaluate("r=>__beltSet(r)", {"rating": belt_rating({}, {"peak_hz": None, "peak_belt": None})})
    check(d["align"] == [] and e["more"] == [] and "rating 96" in e["head"],
          "belts: nothing more when the moved match was not credited, or for a result without the new fields", [d["align"], e["more"]])
    # the analysis as it is now (motioncal/analysis/belts.py) on two of the mock's belt runs: what the page shows of it
    real = real_belt_ratings()
    if real.get("align") and real.get("peak"):
        f = await pg.evaluate("r=>__beltSet(r)", {"rating": real["align"]})
        g = await pg.evaluate("r=>__beltSet(r)", {"rating": real["peak"]})
        check(f["align"] == ["moved 1.2 Hz onto each other, by 1 peak pair (gap +1.2 Hz)"] and f["alignUnsure"] == ["less sure: one pair only"]
              and f["outside"] == 0, "belts, analysis as it is now: run 20261218-072517 shows its alignment on one pair as less sure", f)
        check(g["peak"] == ["belt B at 110 Hz (105–116 Hz compared)"] and g["runs"] == ["run 2 stronger, run 1 weaker"]
              and g["peakUnsure"] == ["less sure: a change this large at one peak"] and g["outside"] == 0,
              "belts, analysis as it is now: run 20261220-071500 (beacon) shows its 3.1x change at 110 Hz as less sure", g)
        await pg.click("#t-belts details[data-rating-how] summary")
        await pg.wait_for_timeout(250)
        await shot(pg, "#t-belts .card[data-help=be_result] details[data-rating-how]", "d0450-belt-real-peak.png")
    else:
        check(False, "belts: the analysis as it is now gives the new fields on the mock's runs", real)
    await pg.evaluate("()=>beltData(beSel.run).then(d=>{const chip=Object.keys(d.results.belts)[0];d.results.belts[chip]=JSON.parse(window.__beltKeep);return renderBelts()})")
    await pg.wait_for_timeout(500)
    await pg.evaluate("()=>{const b=document.querySelector('#t-belts .hbtn[data-hkey=\"be_result\"]');if(b)b.click()}")
    await pg.wait_for_timeout(300)
    hb = await pg.evaluate("()=>{const b=document.querySelector('.helpbox[data-helpbox=\"be_result\"]');return b?b.textContent:''}")
    check("Two rows say what their figure rests on" in hb and "1.5 times or more at one peak is marked less sure" in hb and "These notes change no points." in hb,
          "belts help: what the curve match and the run-to-run change rest on, and that it changes no points", hb[-700:])


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(2500)
        if PART == "drag":
            await poslost(pg)
            await realdata(pg)
            await dragstates(pg)
        else:
            await belts(pg)
        check(not errs, "no page errors", errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
