"""0.44.0, the dashboard's fixes from the review of 0.43.1 (helper D). Each check fails on the 0.43.1 page.

  python3 d0440_view.py <port> <data folder of the mock printer>

 * finding 9: the emergency stop in view on a wide and a phone-wide window; a stop button in every dialog, also in one
   built later; never the focus when a dialog opens; the belt report never over a running test
 * finding 35: "Stop after this pass" is the same element across status answers, and its click arrives
 * finding 34: three drawings of the Input shaper tab asked at once give each card once
 * finding 32: the Mechanics buttons follow homing and printing; the lost-steps button says why it does not start
 * service token (findings 46-50): X-MotionCal-Token on every request, read again and sent again once after a 403;
   finding 3: a service that answers with an error is not replaced by Klipper
 * finding 27: a save after a slow "use now" command waits for it instead of "Not sent"
 * finding 11, 14, 19, 33, 36, 37, 38, 41, 43, 44, 52, 12, elapsed time, escaping, "Put everything back"
"""
import asyncio
import json
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SVC_PORT = int(os.environ.get("MC_D_SVC_PORT", "0")) or 0
FAILS = []


def check(ok, what, detail=""):
    print(("ok   " if ok else "FAIL ") + what + ("" if ok else "  | %s" % (detail,)))
    if not ok:
        FAILS.append(what)


def get(path):
    return json.load(urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=10))


def post(path, body):
    r = urllib.request.Request("http://127.0.0.1:%d%s" % (PORT, path), data=json.dumps(body).encode(),
                               headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=10))


# ---- a stand-in for the MotionCal service: records the token of every request -------------------------------
SEEN = []
SVC = {"compare_refuse": 1}


class Svc(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin") or "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-MotionCal-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self):
        SEEN.append(("GET", self.path.split("?")[0], self.headers.get("X-MotionCal-Token")))
        if self.path.startswith("/api/health"):
            if SVC.get("down"):
                return self._send(503, {"error": "down (test)"})
            return self._send(200, {"ok": True, "version": "test"})
        if self.path.startswith("/api/slow"):
            time.sleep(1.5)
            return self._send(200, {})
        if self.path.startswith("/api/runs"):
            return self._send(500, {"error": "the run list broke (test)"})
        return self._send(404, {"error": "not here"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        SEEN.append(("POST", self.path.split("?")[0], self.headers.get("X-MotionCal-Token")))
        if self.path.startswith("/api/compare"):
            if SVC["compare_refuse"] > 0:
                SVC["compare_refuse"] -= 1
                # the service was restarted: a new token in service_port.json
                write_port_file("tok2")
                return self._send(403, {"error": "MotionCal service: this request needs the dashboard's key; reload the page",
                                        "token": "bad"})
            return self._send(200, {"url": None, "name": "x"})
        return self._send(404, {"error": "not here"})


def write_port_file(token):
    with open(os.path.join(DATA, "service_port.json"), "w") as f:
        json.dump({"port": SVC_PORT, "version": "test", "pid": 1, "started": time.time(), "token": token}, f)


async def main():
    global SVC_PORT
    if not SVC_PORT:
        import socket
        for p in list(range(8895, 8900)) + [0]:
            s = socket.socket()
            try:
                s.bind(("127.0.0.1", p)); SVC_PORT = s.getsockname()[1]; s.close(); break
            except OSError:
                s.close()
    srv = ThreadingHTTPServer(("127.0.0.1", SVC_PORT), Svc)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    write_port_file("tok1")
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        ctx = await b.new_context(viewport={"width": 1320, "height": 900})
        pg = await ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("dialog", lambda d: asyncio.ensure_future(d.dismiss()))
        q = pg.evaluate
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(3000)

        # ---- service token and finding 3 ---------------------------------------------------------------------
        h = [s for s in SEEN if s[1] == "/api/health"]
        check(bool(h) and all(s[2] == "tok1" for s in h), "service: the token goes with GET /api/health", h[:3])
        r = [s for s in SEEN if s[1] == "/api/runs"]
        calls = get("/mock/calls")["calls"]
        check(bool(r) and all(s[2] == "tok1" for s in r), "service: the token goes with GET /api/runs", r[:3])
        check(calls.get("motioncal/runs", 0) == 0, "finding 3: a service that answered with an error is not replaced by Klipper's run list", calls)
        res = await q("""async()=>{try{const r=await compareRuns('a','b');return 'ok '+JSON.stringify(r)}catch(e){return 'err '+e.message}}""")
        c = [s for s in SEEN if s[1] == "/api/compare"]
        check(res.startswith("ok") and [s[2] for s in c] == ["tok1", "tok2"],
              "service: a refused token: service_port.json read again and the request sent once more with the new token", (res, c))
        check(get("/mock/calls")["calls"].get("motioncal/compare", 0) == 0, "finding 3: Compare is not sent to Klipper when the service answered")
        n0 = len(SEEN)
        await q("svcCheck()"); await pg.wait_for_timeout(300)
        check(all(s[2] == "tok2" for s in SEEN[n0:]) and len(SEEN) > n0, "service: later requests carry the new token", SEEN[n0:])
        # from here on the service is off: the run list comes from Klipper (the stand-in has no runs)
        SVC["down"] = True
        await q("svcCheck().then(()=>loadAll())"); await pg.wait_for_timeout(1500)
        check(await q("svcOK") is False and await q("runs.length") > 0, "service: when it cannot be reached, Klipper gives the run list")
        hw = await q("""()=>{const h=homedSeen,p=printer.toolhead.homed_axes;printer.toolhead.homed_axes='';homedSeen=false;const a=cannotStart({moves:true});
          homedSeen=true;const b=cannotStart({moves:true});homedSeen=h;printer.toolhead.homed_axes=p;return [a,b]}""")
        check(hw == ["the printer is not homed.", "the printer is not homed any more."], "R4 7: 'not homed' for a printer never seen homed, 'any more' after", hw)
        ab = await q("""async()=>{try{await svc('/api/slow',null,300)}catch(e){return [!!e.aborted,!!e.unreachable]}return null}""")
        check(ab == [True, True], "R4 4: a service request that ran out of time says so (aborted), for the tower's own advice", ab)

        # ---- finding 9: the stop button in view, desktop and phone -----------------------------------------
        POS = """()=>{const r=document.getElementById('estop').getBoundingClientRect();return r.bottom>0&&r.top<innerHeight&&r.width>0}"""
        await q("window.scrollTo(0,document.documentElement.scrollHeight)"); await pg.wait_for_timeout(300)
        check(await q(POS), "finding 9: 1320 px wide, scrolled to the bottom: EMERGENCY STOP in view")
        await pg.set_viewport_size({"width": 390, "height": 780}); await pg.wait_for_timeout(500)
        await q("window.scrollTo(0,document.documentElement.scrollHeight)"); await pg.wait_for_timeout(300)
        check(await q(POS), "finding 9: 390 px wide, scrolled to the bottom: EMERGENCY STOP in view")
        await q("window.scrollTo(0,0)")
        await pg.set_viewport_size({"width": 1320, "height": 900}); await pg.wait_for_timeout(400)

        # every dialog has a stop button: the About box, and a dialog built later; the focus is never on it
        await pg.click("#ver"); await pg.wait_for_timeout(300)
        n = await q("document.querySelectorAll('#about [data-estop]').length")
        foc = await q("!!(document.activeElement&&document.activeElement.matches('[data-estop]'))")
        check(n == 1 and not foc, "finding 9: the About box has its own stop button, and the focus is not on it", (n, foc))
        await pg.click("#about [data-estop]"); await pg.wait_for_timeout(600)
        st = get("/printer/objects/query?webhooks")["result"]["status"]["webhooks"]["state"]
        check(st == "shutdown" and not await q("document.getElementById('about').open"), "finding 9: the About box's stop button stops the printer", st)
        post("/printer/firmware_restart", {}); await pg.wait_for_timeout(1500)
        await q("""()=>{const d=document.createElement('dialog');d.id='dTest';d.innerHTML='<p>a dialog built later</p>';document.body.appendChild(d);d.showModal()}""")
        await pg.wait_for_timeout(100)
        n = await q("document.querySelectorAll('#dTest [data-estop]').length")
        foc = await q("!!(document.activeElement&&document.activeElement.matches('[data-estop]'))")
        check(n == 1 and not foc, "finding 9: a dialog built later gets a stop button too, without the focus", (n, foc))
        await q("()=>{const d=document.getElementById('dTest');d.innerHTML='<p>its contents rebuilt</p>'}"); await pg.wait_for_timeout(100)
        check(await q("document.querySelectorAll('#dTest [data-estop]').length") == 1, "finding 9: the stop button comes back when the dialog's contents are rebuilt")
        await pg.click("#dTest [data-estop]"); await pg.wait_for_timeout(600)
        st = get("/printer/objects/query?webhooks")["result"]["status"]["webhooks"]["state"]
        check(st == "shutdown", "finding 9: that stop button stops the printer (one listener for all)", st)
        post("/printer/firmware_restart", {}); await pg.wait_for_timeout(1500)
        busy = await q("""()=>{const a=document.activeElement;if(a)a.blur();const s=S.busy;S.busy='MOTIONCAL_TEST_VIBRATIONS';const r=beltRepBusy();S.busy=s;return r}""")
        check(busy is True, "finding 9: the belt report waits while a test runs")

        # ---- finding 35: Stop after this pass is the same button across answers ------------------------------
        await q("ep('run',{command:'test_shaper',args:{AXIS:'X'}})")
        try:
            await pg.wait_for_function("document.getElementById('stopBtn')&&!document.getElementById('stopBtn').closest('.hidden')&&!document.getElementById('stopBtn').disabled", timeout=10000)
            await q("window.__sb=document.getElementById('stopBtn')")
            y0 = await q("document.getElementById('stopBtn').getBoundingClientRect().top")
            await q("flash('a message that comes and goes, two lines long on a narrow screen: '+'x '.repeat(80))"); await pg.wait_for_timeout(200)
            y1 = await q("document.getElementById('stopBtn').getBoundingClientRect().top")
            await q("flashUntil=0;document.getElementById('banner').classList.add('hidden')"); await pg.wait_for_timeout(100)
            y2 = await q("document.getElementById('stopBtn').getBoundingClientRect().top")
            check(y0 == y1 == y2, "R4 1: a message in the banner does not move 'Stop after this pass' (%s, %s, %s)" % (y0, y1, y2))
            await pg.wait_for_timeout(2400)
            same = await q("window.__sb===document.getElementById('stopBtn')&&document.contains(window.__sb)")
            check(same, "finding 35: 'Stop after this pass' is the same element after several status answers")
            await pg.click("#stopBtn"); await pg.wait_for_timeout(800)
            check(await q("!!(S&&S.stopping)||!busy()"), "finding 35: its click arrives (stopping)")
            await pg.wait_for_function("!busy()", timeout=30000)
        except Exception as e:
            check(False, "finding 35: a running test with its stop button", str(e)[:200])
        el = await q("""()=>{S.elapsed=65;const a=stElapsed();S.elapsed=null;const s0=S.started;S.started=Date.now()/1000+600;const b=stElapsed();S.started=s0;return [a,b]}""")
        check(el == ["1 min 5 s", "0 min 0 s"], "elapsed time: by the printer's clock, never below 0", el)

        # ---- finding 34: three drawings at once ------------------------------------------------------------
        await pg.click("nav button[data-tab=shaper]"); await pg.wait_for_timeout(1500)
        one = await q("document.querySelectorAll('#t-shaper .card[data-shaxis]').length")
        await q("Promise.all([render('shaper'),render('shaper'),render('shaper')])"); await pg.wait_for_timeout(2500)
        three = await q("document.querySelectorAll('#t-shaper .card[data-shaxis]').length")
        check(one > 0 and three == one, "finding 34: three drawings asked at once show each card once (%d, %d)" % (one, three))
        acts = await q("""()=>{const k=[];for(let i=0;i<3;i++)k.push(xsBtn(()=>{},'x').match(/data-xs="(\\d+)"/)[1]);return k}""")
        check(len(set(acts)) == 3, "finding 34: each Use… button has a number of its own", acts)

        # ---- finding 32: the Mechanics buttons follow the printer -------------------------------------------
        await pg.click("nav button[data-tab=mech]"); await pg.wait_for_timeout(2500)
        BTN = """()=>{const b=document.querySelector('#mechActs button[data-mech=steps]');return b?[b.disabled,b.title]:null}"""
        before = await q(BTN)
        get("/mock/state?homed=")
        await pg.wait_for_timeout(2500)
        unhomed = await q(BTN)
        get("/mock/state?homed=xyz")
        await pg.wait_for_timeout(2500)
        homed = await q(BTN)
        get("/mock/state?print=printing")
        await pg.wait_for_timeout(2500)
        printing = await q(BTN)
        await q("mstStart()"); await pg.wait_for_timeout(300)
        ban = await q("document.getElementById('banner').textContent")
        get("/mock/state?print=standby")
        check(before is not None and before[0] is False, "finding 32: the lost-steps button is live on a homed printer", before)
        check(unhomed and unhomed[0] is True and "not homed" in unhomed[1], "finding 32: greyed out with the reason once the printer is no longer homed", unhomed)
        check(homed and homed[0] is False, "finding 32: live again after homing, without leaving the tab", homed)
        check(printing and printing[0] is True and "print" in printing[1], "finding 32: greyed out while a print runs", printing)
        check("Not started" in ban and "print" in ban, "finding 32: the lost-steps check says why it does not start", ban)

        # ---- finding 27: save after a slow "use now" ---------------------------------------------------------
        await pg.click("nav button[data-tab=overview]"); await pg.wait_for_timeout(1200)
        await q("cfgSend('limits_apply',{ACCEL:7000},'queue')"); await pg.wait_for_timeout(1500)
        get("/mock/fault?delay=0.8")
        await q("cfgSend('limits_apply',{ACCEL:6000},'save')")
        await pg.wait_for_timeout(2500)
        txt = await q("document.getElementById('cfgResult').textContent")
        sc = get("/mock/applied")["scripts"]
        get("/mock/fault?delay=0")
        check("Not sent" not in txt and any(s.startswith("MOTIONCAL_SAVE_PENDING") for s in sc),
              "finding 27: after a slow 'use now' the save of the waiting list is sent once it has finished", (txt, sc[-3:]))
        await pg.wait_for_timeout(3500)

        # ---- "Put everything back" says what the printer did ----------------------------------------------
        await q("cfgSend('limits_apply',{ACCEL:7000},'queue')"); await pg.wait_for_timeout(1500)
        get("/mock/fault?discard=fail")
        await q("()=>{window.__fl=[];const f0=flash;flash=(m,b)=>{window.__fl.push(m);f0(m,b)}}")
        await q("pendDiscard()"); await pg.wait_for_timeout(2500)
        fl = await q("window.__fl")
        first, last = (fl[0] if fl else ""), (fl[-1] if fl else "")
        get("/mock/fault?discard=")
        check("Asked the printer" in first and "Not everything was put back" in last and "could not put back" in last,
              "M.md 7: 'Put everything back' says it asked, then the printer's outcome", (first, last))
        await q("cfgSend('limits_apply',{ACCEL:7000},'queue')"); await pg.wait_for_timeout(1500)
        await q("pendDiscard()"); await pg.wait_for_timeout(2500)
        last = await q("document.getElementById('banner').textContent")
        check("Everything on the list was put back" in last, "M.md 7: and when everything was put back, that", last)

        # ---- the rest, through the page's own functions ------------------------------------------------------
        lim = await q("""()=>{const bad={speeds:[{speed:200,passed:12207,failed:null},{speed:500,passed:null,failed:5000}]};
          const nw={speeds:[{speed:200,passed:9000,failed:10000},{speed:400,passed:8000,failed:9000}],max_accel_ok:8000};
          const nb={speeds:[{speed:200,passed:9000},{speed:400,passed:null,failed:4000,failed_at_start:true}],max_accel_ok:null,headline:"Lost steps at 400 mm/s already at the lowest acceleration tried (4000 mm/s²): no max_accel is offered."};
          return [limitsSuggest(bad),limitsHeadline(bad),limitsSuggest(nw),limitsSuggest(nb),limitsHeadline(nb)]}""")
        check(lim[0] is None and lim[1].startswith("lost steps at 500 mm/s even at 5000"), "finding 11: a speed lost at its first stage: no max_accel offered, named in the headline", lim[:2])
        check(lim[2] and lim[2]["accel"] == 5600 and lim[3] is None and lim[4].startswith("Lost steps at 400"), "finding 11: new results: max_accel_ok and the plugin's headline", lim[2:])
        sa = await q("""()=>{const s0=settings;settings={sweep_mode:'pulse',belt_mode:'sweep',sweeping_accel:200,sweeping_period:2};
          const a=savedArgs(ACTIONS.find(x=>x.k==='belts').fields);settings=s0;return a}""")
        check(sa.get("SWEEPING_ACCEL") == 200 and sa.get("SWEEPING_PERIOD") == 2, "finding 36: the belt test's sweep fields follow its own mode", sa)
        fv = await q("""()=>[document.getElementById('cfNo').hasAttribute('formnovalidate'),/step="0\\.1"/.test(optionsForm(ACTIONS.find(x=>x.k==='sh').fields))]""")
        check(fv == [True, False], "finding 37: Cancel skips the browser's checks; no step limits in the start dialogs", fv)
        sq = await q("""()=>sqResult({skew:{section:true,profiles:{}},waiting:false,kinematics:'corexy'},{id:'r1',time:1766640000,input:{},skew:{within_reading:false,deg:0.2,mm_per_100:0.35,toward:'+X',text:'t'},applied:{time:1766640000,profile:'motioncal'}},true)""")
        check("then put back (not saved)" in sq and "stored as profile" not in sq and "SKEW_PROFILE LOAD" not in sq,
              "finding 33: after 'Put everything back' the skew report says put back, not saved")
        sq2 = await q("""()=>sqResult({skew:{section:true,profiles:{motioncal:{xy:0.003}}},waiting:false},{id:'r1',time:1766640000,input:{},skew:{within_reading:false,deg:0.2,mm_per_100:0.35,toward:'+X',text:'t'},applied:{time:1766640000,profile:'motioncal'}},true)""")
        check("stored as profile" in sq2 and "SKEW_PROFILE LOAD=motioncal" in sq2, "finding 33: a stored profile is still named")
        be = await q("""()=>[beltScoreText({rating:{score:81.6,verdict:'Excellent',terms:[]}}),
          beltVerdict({verdict:'Good',rating:{verdict:'Check tension',score:40}}),beltScoreText({health:56.3,similarity:0.959}),
          /<details data-rating-how[^>]*><summary[^>]*>How this rating is worked out<\\/summary>/.test(beltRatingHtml({rating:{text:'t',sum:'s',terms:[{name:'similarity',label:'Curve similarity',value:97,unit:'%',effect:-1,text:'x'}]}})),
          typeof beltOldLine]""")
        check(be == ["rating 82", "Check tension", "similarity 96 %", True, "undefined"],
              "finding 38: the rating is the headline; its workings are in one closed toggle; no earlier score", be)
        await pg.click("nav button[data-tab=belts]"); await pg.wait_for_timeout(2000)
        # a run measured before 0.44.0: the new rating from its stored curves is the headline, and the card says so
        nr = await q("document.querySelectorAll('#t-belts [data-new-rating]').length")
        st = await q("document.querySelectorAll('#t-belts [data-rating-stored]').length")
        txt = await q("document.getElementById('t-belts').textContent")
        head = await q("document.querySelector('#t-belts .card h2').textContent")
        rid = await q("beSel.run")
        if st:      # a run of 0.22.0 or later: rated from its stored curves
            check(nr == 0 and "rating " in head and "stored with this run" in txt and "compatibility" not in txt and "comes about" not in txt
                  and "gives the new rating" not in txt and await q("document.querySelectorAll('#t-belts details[data-rating-how]:not([open]) [data-rating-terms] tr').length") == 7,
                  "finding 38: a run measured before 0.44.0 shows the new rating, worked out from its stored curves, with its terms", (st, nr, head))
        else:       # older than 0.22.0: the old score, and the plugin's note with this run's id
            check(nr == 1 and "similarity" in head and "stored curves were made the older way; MOTIONCAL_ANALYZE RUN=%s gives the new rating." % rid in txt
                  and "<run id>" not in txt, "finding 38: a run older than 0.22.0 keeps the old score and says how to get the new rating",
                  (nr, head, rid, await q("""async()=>{try{const f=await ep('run_data',{run:beSel.run});return Object.keys(f.results.belts).map(c=>[c,!!f.results.belts[c].rating,f.results.belts[c].rating_note||''])}catch(e){return 'err '+e.message}}"""), await q("JSON.stringify(beltFreshNo)")))
        # rating version 2: unrated results show their sentence and no number; a run left out is said; old-score notes are not
        v2 = await q("""async()=>{const d=await beltData(beSel.run),chip=Object.keys(d.results.belts)[0],keep=JSON.stringify(d.results.belts[chip]),r=d.results.belts[chip];
          const out=[];for(const [verdict,text] of [['No usable signal','Neither belt’s curve shows a resonance, only noise: the sensor did not feel the sweep.'],['Runs disagree','No rating: the level changed from run to run (belt A responded 5.0x as strongly in run 2 as in run 1), so one run’s rating would be chance.']]){
            r.rating={version:2,score:null,verdict,text,terms:[],pairs:[],lone:[],marks:[]};r.left_out='run 3 of belt A had no partner run of the other belt and was left out';
            r.notes=[r.left_out,'peak pair 1 is 4.0 Hz apart','no rating is given: x','a slow sweep note'];await renderBelts();
            const c=document.querySelector('#t-belts .card[data-help=be_result]');
            out.push([c.querySelector('h2').textContent,c.querySelector('[data-rating-text]').textContent,c.querySelectorAll('[data-left-out]').length,
              c.textContent.includes('peak pair 1 is 4.0 Hz apart')||c.textContent.includes('no rating is given'),c.textContent.includes('a slow sweep note'),c.querySelectorAll('table[data-rating-peaks]').length])}
          d.results.belts[chip]=JSON.parse(keep);await renderBelts();return out}""")
        check(all(v[0].startswith(w) and "no rating" in v[0] and "rating " not in v[0].replace("no rating", "") and v[2] == 1 and v[3] is False and v[4] is True and v[5] == 0
                  for v, w in zip(v2, ("No usable signal", "Runs disagree"))) and "only noise" in v2[0][1] and "level changed from run to run" in v2[1][1],
              "rating v2: no signal / runs disagree show the sentence and no number; a left-out run is said once; the earlier score's remarks are not", v2)
        pk = await q("""()=>{const r={rating:{score:72,verdict:'Good',pairs:[{label:'peak pair 1',short:'1',a_hz:60,b_hz:60.2,gap_hz:0.2,a_rel:1,b_rel:1,costs:false},
            {label:'the peaks at 93 Hz (belt A) and 89 Hz (belt B)',short:'93 / 89 Hz',a_hz:93.4,b_hz:88.9,gap_hz:-4.5,a_rel:0.4,b_rel:0.5,costs:true}],lone:[{belt:'B',hz:110,rel:1}],
            marks:[{hz:60.1,text:'1'},{hz:91.2,text:'93 / 89 Hz'},{hz:110,text:'B only'}]}};const d=document.createElement('div');d.innerHTML=beltPeakTable(r);
            return [[...d.querySelectorAll('tr')].map(x=>x.textContent.replace(/[ ]+/g,' ')),beltMarks(r),d.querySelectorAll('[data-pair-costs]').length,beltScoreText(r)]}""")
        check(len(pk[0]) == 4 and "93 / 89 Hz" in pk[0][2] and "−4.5" in pk[0][2].replace("-", "−") and "on belt B only" in pk[0][3] and pk[1][2] == [110, "B only"] and pk[2] == 1 and pk[3] == "rating 72",
              "rating v2: the table and the chart's lines name the peaks the rating went by", pk)
        if await q("runs.some(r=>r.id==='20261218-082345-2')"):
            await pg.select_option("#t-belts select", "20261218-082345-2"); await pg.wait_for_timeout(2500)
            txt2 = await q("document.getElementById('t-belts').textContent")
            head2 = await q("document.querySelector('#t-belts .card h2').textContent")
            check("similarity" in head2 and "rating " not in head2 and "<run id>" not in txt2 and "<id>" not in txt2
                  and "stored curves were made the older way; MOTIONCAL_ANALYZE RUN=20261218-082345-2 gives the new rating." in txt2
                  and "This is the score stored with this run." in txt2 and "comes about" not in txt2 and "compatibility" not in txt2,
                  "finding 38: a run older than 0.22.0 keeps the old score, with the plugin's note on how to get the new rating", head2)
            await q("beSel.run=null;render('belts')"); await pg.wait_for_timeout(1500)
        od = await q("""()=>{const r={health:56.3,verdict:'Good',similarity:0.96};return [beltScoreText(r),beltStale({results:{belts:{a:r}}}),beltStale({results:{belts:{a:{rating:{}}}}})]}""")
        check(od == ["similarity 96 %", True, False], "finding 38: a run whose stored curves cannot be rated keeps the old score", od)
        # the tension calculator keeps what was typed when the tab is drawn again
        await pg.fill("#bcL", "180"); await pg.fill("#bcF", "110"); await pg.wait_for_timeout(100)
        t0 = await q("document.getElementById('bcT').value")
        await q("render('belts')"); await pg.wait_for_timeout(1500)
        bc = await q("[document.getElementById('bcL').value,document.getElementById('bcF').value,document.getElementById('bcT').value,document.getElementById('bcOut').textContent]")
        check(bc[:3] == ["180", "110", t0] and t0 != "" and "110" in bc[3] and "180 mm" in bc[3], "belts: the tension calculator keeps its values over a redraw of the tab", bc)
        vi = await q("""()=>[viMotors({a:120,b:120}),viMotors({a:100,b:150}),viMotorLabel('a',{}),viMotorLabel('b',{too_narrow:true}),viMotors({x:80,y:80})]""")
        check("motor A (stepper_y)" in vi[0] and "motor B (stepper_x)" in vi[0] and vi[1].startswith("motor A (stepper_y) at 150")
              and vi[2] == "Motor B (stepper_x) resonance" and vi[3] == "Motor A (stepper_y) strongest tone" and vi[4] == "the X and Y motors at 80 mm/s",
              "finding 41: Voron's letters with the stepper beside them (a = stepper_x = motor B)", vi)
        dc = await q("""()=>[dragCutDef({cut_defaults:{X:0,Y:25,XY:0}},'X'),dragCutDef({cut_defaults:{X:0,Y:25,XY:0}},'Y'),dragCutDef({current_cut_default:25},'XY'),dragCutDef({},'X')]""")
        check(dc == [0, 25, 25, 25], "finding 44: the drag map's default reduction per axis, 25 % from an older plugin", dc)
        dk = await q("""()=>{const s0=S.disk;S.disk={free_mb:250,data_mb:1536,runs:12,checked:1};const a=diskText(),l=diskLow();S.disk={free_mb:20480,data_mb:80,runs:1};const b=diskText();S.disk=s0;return [a,l,b]}""")
        check(dk[0].startswith("MotionCal data: 1.5 GB, 12 runs; 250 MB free.") and "refused below 300 MB" in dk[0] and dk[1] is True
              and dk[2] == "MotionCal data: 80 MB, 1 run; 20.0 GB free", "finding 43: the data line from status.disk", dk)
        sh = await q("""()=>{const x={recommend:{id:'o1',keep:{text:'MZV 65.8 Hz, the setting in use when this was measured, is as good. No need to change.'}},options:[{id:'o1',role:'recommended',label:'r',shaper:'mzv',freq:65}]};
          const y={recommend:{id:null,no_recommendation:'above_sweep',text:'The resonance is above the top of the sweep (135 Hz), so no shaper is recommended.'}};
          return [shRowCell(x.options[0],false,x),shHeadNotes(x),shHeadNotes(y),shGrpNames({options:[{group:'stock'}]}).stock]}""")
        k5 = await q("""()=>shExtra({recommend:{id:'o1',keep:{text:'KEEPTEXT'},left_out:{text:'LEFT'}},options:[]})""")
        check("KEEPTEXT" not in k5 and "LEFT" in k5, "R4 5: the 'as good' text is not repeated under the table", k5)
        check("Best alternative (no need to change)" in sh[0] and "No need to change" in sh[1] and "above the top of the sweep" in sh[2]
              and sh[3].startswith("What SHAPER_CALIBRATE would pick"), "findings 45, 52, 12: the shaper card's new lines", sh)
        ow = await q("""()=>shOwnLine({sensors:[{chip:'adxl345'},{chip:'beacon'}]},{own_corners:[2.0,8.5],after_corners:[2.0,3.5]})""")
        check("beacon 8.5 % alone, 3.5 % with the small peak left out" in ow and "adxl345 2.0 % alone" in ow, "finding 51: each sensor's own figure beside the combined one", ow)
        esc_ = await q("""()=>{let h="";try{h=homAxisHtml('x"><img src=x onerror=window.__pwn=1>',{h:{counts:{early:'<img src=x onerror=window.__pwn=1>'},trials:[{n:'<b>1</b>',value:'<img src=x>',kind:'end',why:''}],field_name:'sgthrs',lower:1,upper:9,recommended:5},run:{id:'r'}},false)}catch(e){h='threw '+e.message}
          return [h.includes('<img'),h.includes('<b>1</b>'),hnE('<b>x</b>'),h.slice(0,6)]}""")
        check(esc_[0] is False and esc_[1] is False and esc_[2] == "&lt;b&gt;x&lt;/b&gt;", "escaping: values from a run file go into the page as text", esc_)
        cs = await q("""()=>[shText({type:'custom',freq:null}),shText({type:'mzv',freq:48.04}),shText(null)]""")
        check("NaN" not in cs[0] and "CUSTOM" in cs[0] and "off" not in cs[0] and cs[1] == "MZV 48.0 Hz" and "off" in cs[2],
              "a Kalico custom shaper without a frequency is shown without NaN or 'off'", cs)
        lb = await q("""()=>[EXF.t_cand.label,FH.t_cand.includes('3:5:2/4:3:1')]""")
        check("/" in lb[0] and ";" not in lb[0] and lb[1], "finding 10: the own list is separated by /", lb)

        # ---- finding 14 and 19: what the tagged tile and the bed map send ------------------------------------
        await pg.click("nav button[data-tab=exp]"); await pg.wait_for_timeout(1500)
        t = await q("EXP_ACTIONS.find(a=>a.k==='tagged').t")
        check(t == "Input shaper, tagged", "finding 14: the tile is named for what it runs", t)
        n0 = len(get("/mock/applied")["scripts"])
        print("   (starting the tagged run)", flush=True)
        await q("()=>{expStart(EXP_ACTIONS.find(a=>a.k==='tagged'))}"); await pg.wait_for_selector("#confirm[open]", timeout=8000)
        await pg.fill('#cfExtra [data-exp="tag"]', "hot", timeout=5000); await pg.click("#cfYes", timeout=5000); await pg.wait_for_timeout(1500)
        sc = get("/mock/applied")["scripts"][n0:]
        tag = [s for s in sc if s.startswith("MOTIONCAL_TEST_SHAPER")]
        want = "AXIS=" + (str(await q("(settings&&settings.shaper_axes)||''")).upper() or "XY")
        check(bool(tag) and (want + " ") in tag[0] and "TAG=hot" in tag[0], "finding 14: the tagged run tests the axes saved in the shaper dialog (%s; X and Y when none)" % want, sc)
        ax = await q("""()=>{const s0=settings;settings={};const a=savedArgs(ACTIONS.find(x=>x.k==='sh').fields);settings=s0;return a.AXIS||''}""")
        check(ax == "", "(no saved axes: the tile adds AXIS=XY itself, see expStart)", ax)

        async def stop_test():
            for _ in range(3):
                try:
                    await q("ep('stop')")
                except Exception:
                    pass
                try:
                    await pg.wait_for_function("!busy()", timeout=15000); return
                except Exception:
                    pass
        await stop_test()
        n0 = len(get("/mock/applied")["scripts"])
        await q("()=>{expStart(EXP_ACTIONS.find(a=>a.k==='bed'))}"); await pg.wait_for_selector("#confirm[open]", timeout=8000)
        await pg.click("#cfYes"); await pg.wait_for_timeout(1500)
        sc = [s for s in get("/mock/applied")["scripts"][n0:] if s.startswith("MOTIONCAL_TEST_BEDMAP")]
        check(bool(sc) and "HZ_PER_SEC=2" in sc[0], "finding 19: the bed map sends the 2 Hz/s its dialog shows", sc)
        await stop_test()

        # ---- finding 43: deleting a run from History ----------------------------------------------------------
        await pg.click("nav button[data-tab=history]"); await pg.wait_for_timeout(1500)
        rid = await q("(()=>{const b=[...document.querySelectorAll('#hist [data-del]')].pop();return b?b.dataset.del:null})()")
        check(rid is not None, "finding 43: every run in History has a Delete button")
        if rid:
            await pg.click('#hist [data-del="%s"]' % rid); await pg.wait_for_selector("#confirm[open]")
            title = await q("document.getElementById('cfTitle').textContent")
            await pg.click("#cfNo"); await pg.wait_for_timeout(500)
            still = os.path.isdir(os.path.join(DATA, "runs", rid))
            check(rid in title and still, "finding 43: the confirmation names the run, and Cancel deletes nothing", (title, still))
            await q("r=>{shSel.run=r;beSel.run=r;viSel.before=r;phSel.cal=r}", rid)
            await pg.click('#hist [data-del="%s"]' % rid); await pg.wait_for_selector("#confirm[open]")
            await pg.click("#cfYes"); await pg.wait_for_timeout(2500)
            sel = await q("r=>[shSel.run===r,beSel.run===r,viSel.before===r,phSel.cal===r]", rid)
            check(sel == [False, False, False, False], "R4 2: pickers that had the deleted run go back to the newest", sel)
            gone = not os.path.isdir(os.path.join(DATA, "runs", rid))
            listed = await q("!!document.querySelector('#hist [data-del=\"%s\"]')" % rid)
            ban = await q("document.getElementById('banner').textContent")
            check(gone and not listed and "deleted" in ban, "finding 43: Delete removes the run and its row", (gone, listed, ban))

        check(not errs, "no page errors", errs[:3])
        await b.close()
    srv.shutdown()
    try:
        os.remove(os.path.join(DATA, "service_port.json"))
    except OSError:
        pass
    print("ALL PASS" if not FAILS else "FAILED: %d" % len(FAILS))
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
