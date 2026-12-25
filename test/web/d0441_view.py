"""0.44.1, the dashboard's part of the point release (helper D). Each check fails on the 0.44.0 page.

  python3 d0441_view.py <port> [data folder of the mock printer]

 * belts (interfaces-C): the row marked in "How this rating is worked out" is the one the sentence names (rating.lead),
   never a cause that cost nothing at 100; the gap wording is shown as the analysis gives it; "rated from the curves stored
   with this run by MotionCal <version>"; the verdict "No complete pair" reads as a warning with no number and no cross-belt
   chart; the old peak finder's tension hints that contradict a scored rating are left out; the help names the 35 % rule,
   the 0.5 to 1 Hz ramp, a rating of 100 with small differences, and the per-peak run-to-run change
 * the waiting list (interfaces-A): a change that could not be put back is shown apart and Save is refused with the
   reason; a waiting value the printer no longer runs shows both values and offers "Save the waiting values" (KEEP_QUEUED=1)
 * Z backlash probe over the bed, presets at the heater's cut-off (interfaces-E)
 * trends: a point whose main peak pair is another resonance is not joined to the line before it, and said
 * the emergency stop stays in view while these are shown
Screenshots to MC_SHOTS (default /tmp/d0441_shots).
"""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = os.environ.get("MC_SHOTS", "/tmp/d0441_shots")
FAILS = []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "  | %s" % (str(detail)[:700],)))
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


# the brief's figures, as helper C's analysis words them (interfaces-C 1)
GAP_TEXT = ("peak pair 1 is 0.8 Hz apart (a gap this small costs nothing); the largest gap measured is 7.4 Hz, at the peaks at "
            "132 Hz (belt A) and 125 Hz (belt B), which costs nothing: at 129 Hz it counts like 3.7 Hz at 60 Hz; the smaller of "
            "its two peaks is only 11 % of its belt's tallest, too small to read a gap from; it is near the sweep's end (135 Hz), "
            "where a peak is read less surely")
MATCH = "The two belts match: the small differences measured between them are too small to cost a point."


def rating(score, lead="absent", main=None, text=MATCH, **kw):
    g = {"version": 2, "score": score, "verdict": "Excellent" if score is not None and score >= 85 else "Check the belts",
         "text": text, "main": main,
         "terms": [{"name": "frequency_gap", "label": "Frequency gap", "value": 0.85, "unit": "Hz", "effect": 0.0,
                    "largest_hz": 0.85, "largest_measured_hz": 7.39, "costliest_hz": None, "text": GAP_TEXT},
                   {"name": "similarity", "label": "Curve similarity", "value": 97.0, "unit": "%", "effect": 0.0, "text": "alike"},
                   {"name": "level", "label": "Level difference", "value": 1.26, "unit": "x", "effect": -0.2 if score == 100 else -4.0,
                    "text": "belt B responds 1.26x as strongly at 62 Hz"},
                   {"name": "lone", "label": "Peaks without a partner", "value": 0, "unit": "", "effect": 0.0, "text": "every peak has a partner"}],
         "sum": "100 - 0.2 (level 1.26x) = 99.8, rounded to 100" if score == 100 else "100 - 4.0 (level 1.26x) = 96.0, rounded to 96",
         "pairs": [{"label": "peak pair 1", "short": "1", "a_hz": 62.0, "b_hz": 62.85, "gap_hz": 0.85, "a_rel": 1, "b_rel": 1, "costs": False}],
         "lone": [], "marks": [{"hz": 62.4, "text": "1"}]}
    if lead != "absent":
        g["lead"] = lead
    g.update(kw)
    return g


async def belts(pg):
    await pg.click("nav button[data-tab=belts]")
    await pg.wait_for_timeout(2500)
    if not await pg.locator("#t-belts .card[data-help=be_result]").count():
        check(False, "belts: the mock has a belt run to show")
        return
    # one helper puts a result into the run the tab shows, draws the tab, and reads back what the first result card says
    await pg.evaluate("""()=>{window.__beltSet=async(r)=>{const d=await beltData(beSel.run),chip=Object.keys(d.results.belts)[0];
        if(!window.__beltKeep)window.__beltKeep=JSON.stringify(d.results.belts[chip]);
        d.results.belts[chip]=Object.assign(JSON.parse(window.__beltKeep),r);await renderBelts();
        const c=document.querySelector('#t-belts .card[data-help=be_result]'),h=c.querySelector('h2');
        return {head:h.textContent,cls:(h.querySelector('span')||{}).className||'',marked:[...c.querySelectorAll('[data-rating-main]')].map(x=>x.textContent),
          text:(c.querySelector('[data-rating-text]')||{}).textContent||'',terms:(c.querySelector('[data-rating-terms]')||{}).textContent||'',
          stored:(c.querySelector('[data-rating-stored]')||{}).textContent||'',cross:c.textContent.includes('Cross-belt comparison'),
          hints:[...c.querySelectorAll('[data-hints] li')].map(x=>x.textContent),all:c.textContent}}}""")
    # rating 100: the sentence says the belts match and nothing is marked, although the level cost 0.2 point
    a = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(100, lead=None, main="level")})
    check(a["marked"] == [] and a["text"] == MATCH and "rating 100" in a["head"],
          "belts: at 100 the sentence says the belts match and no row is marked (lead null, main level)", a)
    check(GAP_TEXT in a["terms"] and "100 - 0.2 (level 1.26x) = 99.8, rounded to 100" in a["all"],
          "belts: the gap's reason from its weights and the sum to one decimal are shown as the analysis gives them", a["terms"][:400])
    await pg.click("#t-belts details[data-rating-how] summary")
    await pg.wait_for_timeout(200)
    await shot(pg, "#t-belts .card[data-help=be_result]", "d0441-belt-100.png")
    # below 100 with lead: that row is marked
    b = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(96, lead="level", main="frequency_gap", text="One belt's path responds more strongly.")})
    check(b["marked"] == ["Level difference"], "belts: below 100 the row named by lead is marked (not main)", b["marked"])
    # a result without lead (analysed by 0.44.0): main only below 100
    c = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(100, main="level")})
    d = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(96, main="level", text="x")})
    check(c["marked"] == [] and d["marked"] == ["Level difference"],
          "belts: a result without lead marks main only below 100", [c["marked"], d["marked"]])
    # from stored curves, with the version that worked it out; a version that is not one is not shown
    e = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(100, lead=None, from_stored=True, computed_by="0.44.1")})
    f = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(100, lead=None, from_stored=True, computed_by="<b>x</b>")})
    g = await pg.evaluate("r=>__beltSet(r)", {"rating": rating(100, lead=None, from_stored=True)})
    check(e["stored"] == "rated from the curves stored with this run by MotionCal 0.44.1"
          and f["stored"] == "rated from the curves stored with this run" and g["stored"] == f["stored"],
          "belts: a rating from stored curves names the MotionCal version that worked it out", [e["stored"], f["stored"], g["stored"]])
    # No complete pair: a warning, no number, its sentence, no cross-belt chart
    npt = ("No rating: no run of belt A has a partner run of belt B (belt A has runs 1, 2, belt B runs 3, 4), so the two "
           "belts cannot be compared like for like. Run the test again.")
    h = await pg.evaluate("r=>__beltSet(r)", {"verdict": "No complete pair", "health": None, "rated": False,
                                              "left_out": "run 2 of belt A had no partner run of the other belt and was left out (run 2 of belt B is missing)",
                                              "rating": {"version": 2, "score": None, "verdict": "No complete pair", "text": npt,
                                                         "terms": [], "pairs": [], "lone": [], "marks": []}})
    check(h["head"].startswith("No complete pair") and "warn" in h["cls"] and "no rating" in h["head"]
          and h["text"] == npt and not h["cross"] and "(run 2 of belt B is missing)" in h["all"],
          "belts: 'No complete pair' reads as a warning with its sentence, no number, the missing partner named, no cross-belt chart", h)
    await shot(pg, "#t-belts .card[data-help=be_result]", "d0441-belt-nopair.png")
    # hints beside a scored rating: the contradicting ones are left out (as the report does)
    hints = ["Where peak frequency and peak height disagree, match the frequency first: the frequencies show tension, while heights also depend on the belt paths and the sensor",
             "A peak at 125 Hz on one belt only. In this range that is more often the toolhead (screws, probe mount) than a belt; the axis test shows which",
             "Something else worth checking"]
    i = await pg.evaluate("r=>__beltSet(r)", {"hints": hints, "rating": rating(96, lead="level", text="x")})
    j = await pg.evaluate("r=>__beltSet(r)", {"hints": hints, "rating": rating(96, lead="level", text="x", lone=[{"belt": "B", "hz": 124.0, "rel": 0.3}])})
    k = await pg.evaluate("r=>__beltSet(r)", {"hints": hints, "verdict": "Runs disagree", "health": None,
                                              "rating": {"version": 2, "score": None, "verdict": "Runs disagree", "text": "No rating.", "terms": [], "pairs": [], "lone": [], "marks": []}})
    check(i["hints"] == [hints[2] + "."], "belts: beside a scored rating 'match the frequency first' and a lone peak the rating does not list are left out", i["hints"])
    check(j["hints"] == [hints[1] + ".", hints[2] + "."], "belts: a lone peak the rating lists (within 2 Hz) stays", j["hints"])
    check(len(k["hints"]) == 3, "belts: without a scored rating every hint stays", k["hints"])
    await pg.evaluate("()=>{const d=beltData(beSel.run).then(d=>{const chip=Object.keys(d.results.belts)[0];d.results.belts[chip]=JSON.parse(window.__beltKeep);return renderBelts()})}")
    await pg.wait_for_timeout(500)
    # the help
    await pg.evaluate("()=>{const b=document.querySelector('#t-belts .hbtn[data-hkey=\"be_result\"]');if(b)b.click()}")
    await pg.wait_for_timeout(300)
    hb = await pg.evaluate("()=>{const b=document.querySelector('.helpbox[data-helpbox=\"be_result\"]');return b?b.textContent:''}")
    need = ["beyond 35 % of what those three already cost; one difference is not charged twice",
            "Up to 0.5 Hz apart is the reading's own uncertainty and costs nothing. Between 0.5 and 1 Hz a gap counts only in part, rising smoothly, and from 1 Hz it counts in full.",
            "A rating of 100 can still list small differences under How this rating is worked out; together they cost less than half a point.",
            "The largest change of a single peak between a belt's runs is shown as well. It is shown only",
            "No complete pair: no run of one belt has its partner run of the other belt",
            "with the MotionCal version that worked the rating out"]
    check(all(n in hb for n in need), "belts help: the 35 % rule, the 0.5-1 Hz ramp, a rating of 100, the per-peak change, No complete pair",
          [n for n in need if n not in hb])
    await estop_in_view(pg, "belts")


async def trends(pg):
    """The Trends report of the Experimental tab, with a stand-in for the service's answer."""
    pts = [{"value": 0.4, "pair_hz": 62.0}, {"value": 0.5, "pair_hz": 62.3}, {"value": 2.5, "pair_hz": 101.0, "pair_changed": True},
           {"value": 2.4, "pair_hz": 100.6}, {"value": 2.6, "pair_hz": 100.9}]
    rat = [{"value": 96, "from_stored": True}, {"value": 95, "from_stored": True}, {"value": 97}, {"value": 96}, {"value": 94}]
    body = {"series": [{"key": "belt_pair_diff", "label": "Belt main peak difference", "unit": "Hz", "chip": "adxl345", "points": pts,
                        "segment_from": 2, "change": {"enough": False}},
                       {"key": "belt_rating", "label": "Belt rating", "unit": "", "chip": "adxl345", "points": rat, "change": {"enough": True, "significant": False}}]}

    async def svc(route):
        u = route.request.url
        if "/api/health" in u:
            return await route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
                                       body=json.dumps({"ok": True, "version": "test"}))
        if "/api/trends" in u:
            return await route.fulfill(status=200, content_type="application/json", headers={"Access-Control-Allow-Origin": "*"},
                                       body=json.dumps(body))
        return await route.abort()
    await pg.route("**:7150/api/**", svc)
    await pg.evaluate("svcCheck()")
    await pg.click("nav button[data-tab=exp]")
    try:
        await pg.wait_for_selector('#expReports [data-rep="ex_trends"]:not([disabled])', timeout=15000)
    except Exception:
        check(False, "trends: the report tile comes with the service's answer")
        await pg.unroute("**:7150/api/**")
        return
    await pg.click('#expReports [data-rep="ex_trends"]')
    await pg.wait_for_timeout(600)
    got = await pg.evaluate("""()=>{const cells=[...document.querySelectorAll('#expDetail h3')].map(h=>h.parentNode);
        return cells.map(c=>({h:c.querySelector('h3').textContent,d:(c.querySelector('svg path')||{getAttribute:()=>''}).getAttribute('d'),
          brk:(c.querySelector('[data-trend-break]')||{}).textContent||'',st:(c.querySelector('[data-trend-stored]')||{}).textContent||''}))}""")
    pd = next((g for g in got if g["h"].startswith("Belt main peak difference")), None)
    br = next((g for g in got if g["h"].startswith("Belt rating")), None)
    check(bool(pd) and pd["d"].count("M") == 2 and pd["d"].count("L") == 3,
          "trends: the line is not joined into a point whose main pair is another resonance (two pieces)", pd)
    check(bool(pd) and "Run 3: main peak pair now at 101 Hz, another resonance than the run before" in pd["brk"],
          "trends: the change of resonance is said under the chart", pd and pd["brk"])
    check(bool(br) and br["d"].count("M") == 1 and br["st"] == "2 of these ratings were worked out now from the curves stored with their runs.",
          "trends: ratings worked out from stored curves are said; that line is drawn whole", br)
    await shot(pg, "#expDetail", "d0441-trends.png")
    await estop_in_view(pg, "trends")
    await pg.unroute("**:7150/api/**")


async def e_parts(pg):
    """interfaces-E 1 and 2: the Z backlash dialog's probe over the bed; presets at the heater's cut-off."""
    t = await pg.evaluate("""()=>{const L={nozzle_max:250,nozzle_top:245,bed_max:110,bed_top:105},O={nozzle_max:260,bed_max:110};
        return [tempWhy(L,'nozzle',250),tempWhy(L,'nozzle',245),tempWhy(L,'nozzle',265),tempWhy(L,'bed',110),tempSrc(L,'nozzle'),
          tempWhy(O,'nozzle',260),tempWhy(O,'nozzle',265),tempSrc(O,'nozzle'),tempWhy({},'nozzle',300)]}""")
    check(t[0] == "nozzle 250 °C is too close to your extruder's max_temp (250 °C): at most 245 °C" and t[1] == ""
          and t[2] == "nozzle 265 °C is above your extruder's max_temp (250 °C)"
          and t[3] == "bed 110 °C is too close to your bed's max_temp (110 °C): at most 105 °C"
          and t[4] == "at most 245 °C (max_temp 250 °C)",
          "presets: a preset at max_temp itself is greyed out (nozzle_top / bed_top: max_temp less 5 °C), with the reason", t[:5])
    check(t[5] == "" and t[6] == "nozzle 265 °C is above your extruder's max_temp (260 °C)" and t[7] == "max_temp 260 °C" and t[8] == "",
          "presets: an older plugin without nozzle_top: max_temp as before", t[5:])
    z = await pg.evaluate("""()=>{const r={x_offset:0,y_offset:20,probe_area:{kind:'rect',from:'bed_mesh',x_min:30,x_max:270,y_min:30,y_max:270}};
        const c={x_offset:0,y_offset:0,probe_area:{kind:'round',from:'bed_mesh',x:150,y:150,radius:100}};
        return [zlProbeOut(r,150,150),zlProbeOut(r,150,305),zlProbeOut(r,150,250),zlProbeOut(c,150,150),zlProbeOut(c,260,150),zlProbeOut({x_offset:0,y_offset:0},999,999)]}""")
    check(z[0] == "" and z[2] == "" and z[1] == "With the toolhead here the probe would stand at X 150, Y 325, outside the bed mesh area "
          "(X 30 to 270, Y 30 to 270). The probe must be over the bed."
          and z[3] == "" and "outside the bed mesh area (within 100 mm of X 150, Y 150)" in z[4] and z[5] == "",
          "Z backlash: a place where the probe (toolhead + offset) would stand off the bed mesh area is refused with the reason", z)


Q = "**/printer/objects/query*"
UNDO = {"key": "undo:driver:stepper_x", "kind": "undo_failed", "failed_kind": "driver", "failed_key": "driver:stepper_x",
        "title": "stepper_x: toff 3, semin 0: NOT put back (field refused)", "reason": "field refused",
        "before": {"toff": 1, "semin": 2}, "time": 1798200000.0}
STALE = {"key": "limits", "kind": "limits", "title": "max_accel 8000 mm/s^2",
         "live_differs": {"queued": "8000 mm/s^2", "live": "5000 mm/s^2", "label": "max_accel", "time": 1798200000.0}}
PLAIN = {"key": "shaper:X", "kind": "shaper", "title": "X input shaper: MZV 52.4 Hz"}


async def waiting(pg):
    """interfaces-A 1 and 2: the waiting list with a change that could not be put back, and with a waiting value the
    printer no longer runs. The printer's answer is changed on its way to the page; what Save sends is caught."""
    want = {"rows": []}
    sent = []

    async def status(rt):
        resp = await rt.fetch()
        body = await resp.json()
        mc = (body.get("result", {}).get("status", {}) or {}).get("motioncal")
        if isinstance(mc, dict):
            mc["waiting"] = want["rows"]
        await rt.fulfill(response=resp, json=body)

    async def run(rt):
        body = json.loads(rt.request.post_data or "{}")
        if body.get("command") not in ("save_pending", "discard_pending"):
            return await rt.continue_()
        sent.append(body)
        await rt.fulfill(status=200, content_type="application/json", body=json.dumps({"result": {"queued": body.get("command")}}))
    await pg.route(Q, status)
    await pg.route("**/printer/motioncal/run", run)
    await pg.click("nav button[data-tab=overview]")

    async def bar(rows):
        want["rows"] = rows
        sig = "\n".join("%s|%s|%s" % (r["key"], r["title"], bool(r.get("live_differs"))) for r in rows)
        await pg.wait_for_function("w => (S && (S.waiting||[]).map(r => r.key + '|' + r.title + '|' + (r.live_differs ? 'True' : 'False')).join('\\n') === w)",
                                   arg=sig, timeout=8000)
        await pg.wait_for_timeout(400)
        return await pg.evaluate("""()=>{const b=document.getElementById('pendBar'),q=s=>b.querySelector(s);
            return {shown:!b.classList.contains('hidden'),text:b.innerText,save:q('#pendSave')?q('#pendSave').disabled:null,
              discard:q('#pendDiscard')?[q('#pendDiscard').disabled,q('#pendDiscard').textContent]:null,
              keep:q('#pendKeep')?q('#pendKeep').disabled:null,why:q('#pendWhy')&&!q('#pendWhy').classList.contains('hidden')?q('#pendWhy').textContent:'',
              failed:[...b.querySelectorAll('[data-undo-failed] li')].map(x=>x.textContent),live:[...b.querySelectorAll('[data-live-differs]')].map(x=>x.textContent)}}""")
    # only a change that could not be put back
    a = await bar([UNDO])
    check(a["shown"] and a["failed"] == [UNDO["title"]] and "Could not be put back, still in use" in a["text"]
          and "waiting to be saved" not in a["text"] and a["save"] is True and a["discard"] == [False, "Try again to put everything back"]
          and "Save is refused while this change could not be put back" in a["why"] and "restart Klipper" in a["why"] and a["keep"] is None,
          "waiting list: a change that could not be put back is shown apart, Save all is greyed out with the reason, Put back stays", a)
    await shot(pg, "#pendBar", "d0441-pend-undo.png")
    await estop_in_view(pg, "waiting list")
    # with a normal waiting change beside it: still no save
    b = await bar([PLAIN, UNDO])
    check(b["save"] is True and "1 change in use, waiting to be saved" in b["text"] and b["failed"] == [UNDO["title"]]
          and "X input shaper: MZV 52.4 Hz" in b["text"],
          "waiting list: a waiting change beside one not put back: listed, counted alone, Save all still refused", b)
    await pg.evaluate("document.getElementById('pendSave').click()")
    await pg.wait_for_timeout(300)
    check(not any(x.get("command") == "save_pending" for x in sent), "waiting list: nothing is saved while a change could not be put back", sent)
    # a waiting value the printer no longer runs
    c = await bar([STALE, PLAIN])
    check(c["save"] is True and c["live"] == ["Waiting: 8000 mm/s^2 · the printer runs now: 5000 mm/s^2. Saving would write the waiting value."]
          and "max_accel: 8000 mm/s^2 waiting, 5000 mm/s^2 in use" in c["why"] and c["keep"] is False and c["discard"] == [False, "Put everything back"],
          "waiting list: a waiting value the printer no longer runs: both values shown, Save all waits for a choice", c)
    # R4-2: not counted as "in use"; R4-3: the button says it restarts Klipper; R4-4: what to do when it was set on the console
    check("2 changes waiting to be saved; for 1 the printer runs another value now" in c["text"] and "2 changes in use" not in c["text"]
          and "The others are set in the printer now but not in printer.cfg." in c["text"]
          and "Save the waiting values and restart Klipper" in c["text"]
          and "with QUEUE=1 on the console if it was set there" in c["why"] and "or put everything back" in c["why"],
          "waiting list: a replaced value is not called in use; the save button says it restarts Klipper; console-set values have advice", c["text"])
    await shot(pg, "#pendBar", "d0441-pend-stale.png")
    # R4-8: a double click sends one save; the bar's buttons wait for the answer
    await pg.evaluate("()=>{const b=document.getElementById('pendKeep');b.click();b.click()}")
    await pg.wait_for_timeout(250)
    held = await pg.evaluate("[...document.querySelectorAll('#pendBar button')].every(b=>b.disabled)")
    await pg.wait_for_timeout(1200)
    sv = [x for x in sent if x.get("command") == "save_pending"]
    check(len(sv) == 1 and str(sv[0]["args"].get("KEEP_QUEUED")) == "1" and sv[0]["args"].get("REQ") and held,
          "waiting list: 'Save the waiting values' saves once with KEEP_QUEUED=1, the bar's buttons held meanwhile", (sent, held))
    await pg.wait_for_timeout(3000)
    # R2-2 autotune remark, shown with the row
    at = await bar([dict(PLAIN, key="driver:stepper_x", kind="driver", title="stepper_x: toff 3",
                         live_differs={"label": "stepper_x driver", "queued": "", "live": "", "autotune": ["TMC autotune is on again for stepper_x"]})])
    check(at["live"] == [" TMC autotune is on again for stepper_x."] and "TMC autotune is on again for stepper_x" in at["why"],
          "waiting list: a remark about TMC autotune on a waiting driver row is shown", at)
    # R4-5: the printer's refusal, written for the console, in the page's words
    pw = await pg.evaluate("""()=>[cfgPageWords("The printer now runs other values than the waiting ones (max_accel: 8000 mm/s^2 waiting, 5000 mm/s^2 in use). Send the value in use again with QUEUE=1 to save that, or save with KEEP_QUEUED=1 to save the waiting values (values that were only tried are not saved). Nothing was saved; the changes are still in use and still waiting."),
        cfgPageWords("Something else. Nothing was saved; the changes are still in use and still waiting.")]""")
    check("max_accel: 8000 mm/s^2 waiting, 5000 mm/s^2 in use" in pw[0] and "QUEUE" not in pw[0] and "still in use" not in pw[0]
          and "waiting list at the top of the page" in pw[0] and pw[1].startswith("Something else."),
          "save refusal: shown in the page's words, without console parameters, pointing to the waiting list", pw)
    d = await bar([PLAIN])
    check(d["save"] is False and d["why"] == "" and d["keep"] is None and d["failed"] == [] and d["live"] == [],
          "waiting list: a plain waiting change saves as before", d)
    want["rows"] = []
    await pg.wait_for_timeout(1500)
    await pg.unroute(Q)
    await pg.unroute("**/printer/motioncal/run")


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 950})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(2500)
        await belts(pg)
        await trends(pg)
        await e_parts(pg)
        await waiting(pg)
        check(not errs, "no page errors", errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
