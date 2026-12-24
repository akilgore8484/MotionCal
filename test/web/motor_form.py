"""0.40.0: the motor picker and the "Custom motor" form.

Stands on its own: it puts two picker hosts of its own on the page (the way
the Drivers view leaves them) and checks the list, the search, the datasheet
links, what choosing a motor sends, the typed-in form with its warnings, and
the look in every theme and on a phone-width window.

Usage: python3 motor_form.py PORT        screenshots: $MC_SHOTS (default /tmp/motor_shots)
"""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
SHOTS = os.environ.get("MC_SHOTS", "/tmp/motor_shots")
FAILS = []

HOSTS = """
(() => {const old=document.getElementById('motTest'); if(old) old.remove();
 const c=document.createElement('div'); c.id='motTest'; c.className='card'; c.style.marginBottom='14px';
 c.innerHTML='<h2>Motor picker test</h2>'
   +'<div id="motPicker" data-stepper="stepper_x" data-motor="LDO-42STH48-2804AH"></div><div style="height:12px"></div>'
   +'<div id="motPicker" data-stepper="stepper_y"></div><div style="height:12px"></div>'
   +'<div id="motPicker" data-stepper="stepper_z" data-motor="some-unknown-motor"></div><div style="height:12px"></div>'
   +'<div id="motPicker" data-stepper="extruder"></div>';
 c.lastChild.dataset.custom=JSON.stringify({resistance:2.1,inductance:0.0016,holding_torque:null,max_current:1.0,steps_per_rev:200});
 document.querySelector('main').prepend(c); return motRender();})()
"""

CONTRAST = """
(sel) => {
  const lin=c=>{c/=255;return c<=0.03928?c/12.92:Math.pow((c+0.055)/1.055,2.4)};
  const parse=s=>{const m=s.match(/[\\d.]+/g).map(Number);return {r:m[0],g:m[1],b:m[2],a:m.length>3?m[3]:1}};
  const lum=c=>0.2126*lin(c.r)+0.7152*lin(c.g)+0.0722*lin(c.b);
  const out=[];
  document.querySelectorAll(sel).forEach(e=>{
    if(!e.offsetParent||!e.textContent.trim())return;
    const fg=parse(getComputedStyle(e).color); let bg=null,n=e;
    while(n&&n.nodeType===1){const b=parse(getComputedStyle(n).backgroundColor);if(b.a>0.99){bg=b;break}n=n.parentElement}
    if(!bg)return;
    const a=lum(fg),b=lum(bg),r=(Math.max(a,b)+0.05)/(Math.min(a,b)+0.05);
    out.push([e.textContent.trim().slice(0,40),Math.round(r*100)/100]);
  });
  return out;
}
"""


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:400]))
    if not ok:
        FAILS.append(name)


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs, sent, outside = [], [], []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" and "favicon" not in m.text
              and "Failed to load resource" not in m.text else None)

        refuse = []

        def on_request(r):
            if "127.0.0.1" not in r.url and not r.url.startswith(("data:", "about:", "blob:")):
                outside.append(r.url)
        pg.on("request", on_request)

        # The test answers driver_motor itself, so it does not depend on what the
        # pretend printer does with that command (the Drivers part owns it).
        async def on_run(route):
            body = json.loads(route.request.post_data or "{}")
            if body.get("command") != "driver_motor":
                return await route.continue_()
            sent.append(body)
            if refuse:
                return await route.fulfill(status=400, content_type="application/json",
                                           body=json.dumps({"error": {"message": refuse[0]}}))
            a = body.get("args", {})
            await route.fulfill(status=200, content_type="application/json", body=json.dumps(
                {"result": {"queued": "MOTIONCAL_DRIVER_MOTOR " + " ".join("%s=%s" % kv for kv in a.items())}}))
        await pg.route("**/printer/motioncal/run", on_run)
        await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
        await pg.wait_for_timeout(1500)
        check("the page offers motRender", await pg.evaluate("typeof window.motRender") == "function")
        await pg.evaluate(HOSTS)
        await pg.wait_for_timeout(500)
        x = pg.locator('#motTest [data-mot="stepper_x"]')
        y = pg.locator('#motTest [data-mot="stepper_y"]')
        z = pg.locator('#motTest [data-mot="stepper_z"]')

        # -- the list ------------------------------------------------------------
        n = await pg.evaluate("ep('motors',{}).then(d=>d.motors.length)")
        check("the printer sends the motor list", n >= 40, n)
        rows = await x.locator("[data-mot-row]").count()
        check("every motor is listed (%d)" % n, rows == n, rows)
        check("the count line says where the numbers come from",
              "read from the makers' datasheets" in await x.locator("[data-mot-count]").inner_text())
        now = await x.locator(".mot-now").inner_text()
        check("the motor in use is named (spelling of the config does not matter)", now == "ldo-42sth48-2804ah", now)
        vals = (await x.locator(".mot-vals").inner_text()).replace("\n", " ")
        check("its values are shown", all(s in vals for s in ("1.8°", "2.8 A", "0.7 Ω", "0.6 mH", "42 N·cm")), vals)
        on = await x.locator("tr.on").count()
        check("its row is marked and its button says In use",
              on == 1 and await x.locator("tr.on [data-mot-use]").inner_text() == "In use", on)
        check("a motor not chosen yet says so", await y.locator(".mot-now").inner_text() == "not chosen yet")
        ztxt = await z.locator(".mot-head").inner_text()
        check("a configured motor that is not in the list says so",
              "some-unknown-motor" in ztxt and "not in MotionCal's list" in ztxt, ztxt)
        e = pg.locator('#motTest [data-mot="extruder"]')
        etxt = (await e.locator(".mot-head").inner_text()) + " " + (await e.locator(".mot-vals").inner_text())
        check("typed-in values in use are shown as such, a missing one as a dash",
              "your own values" in etxt and all(v in etxt.replace("\n", " ") for v in ("1 A", "2.1 Ω", "1.6 mH", "– N·cm")), etxt)
        links = await x.locator("[data-mot-list] a").evaluate_all(
            "a=>a.map(e=>[e.href,e.target,e.rel,e.textContent])")
        bad = [l for l in links if not l[0].startswith("https://") or l[1] != "_blank" or "noopener" not in l[2]
               or l[3] != "datasheet"]
        check("every row links to its datasheet in a new tab", len(links) == n and not bad, bad[:2])
        ids = await pg.evaluate("[...document.querySelectorAll('#motTest input[id],#motTest select[id]')].map(e=>e.id)")
        check("field ids are unique across the pickers", len(ids) == len(set(ids)) and len(ids) >= 20, len(ids))
        await pg.screenshot(path=os.path.join(SHOTS, "picker.png"), full_page=True)

        # -- search --------------------------------------------------------------
        q = x.locator(".mot-q")
        await q.fill("2804")
        await pg.wait_for_timeout(150)
        names = await x.locator("[data-mot-row]").evaluate_all("r=>r.map(e=>e.dataset.motRow)")
        check("search by part of the number", len(names) == 3 and all("2804" in s for s in names), names)
        check("the count follows the search", "3 of %d motors" % n in await x.locator("[data-mot-count]").inner_text())
        await q.fill("moons")
        await pg.wait_for_timeout(150)
        names = await x.locator("[data-mot-row]").evaluate_all("r=>r.map(e=>e.dataset.motRow)")
        check("search by maker", sorted(names) == ["ms17ha6p4200", "ms17hd6p4200"], names)
        await q.fill("LDO 42STH47 2504")
        await pg.wait_for_timeout(150)
        names = await x.locator("[data-mot-row]").evaluate_all("r=>r.map(e=>e.dataset.motRow)")
        check("search finds a motor by the maker's older part number", names == ["ldo-42sth48-2504ac"], names)
        await q.fill("zzz-no-such")
        await pg.wait_for_timeout(150)
        check("no match says what to do", "No motor in the list matches" in await x.locator("[data-mot-list]").inner_text())
        check("typing keeps the focus in the search box",
              await pg.evaluate("document.activeElement&&document.activeElement.classList.contains('mot-q')"))
        check("searching one picker leaves the other alone", await y.locator("[data-mot-row]").count() == n)
        await q.fill("17hs19")
        await pg.wait_for_timeout(150)

        # -- a redraw by the page keeps what was typed -------------------------------
        await pg.evaluate("""(() => {const h=document.querySelector('#motTest [data-stepper="stepper_x"]');
            h.innerHTML=''; return motRender();})()""")
        await pg.wait_for_timeout(200)
        check("after the view is rebuilt the search text is still there",
              await x.locator(".mot-q").input_value() == "17hs19" and await x.locator("[data-mot-row]").count() == 1)

        # -- choosing a motor ----------------------------------------------------------
        del sent[:]
        await x.locator('[data-mot-use="17hs19-2004s1"]').click()
        await pg.wait_for_timeout(600)
        check("Use sends the web command driver_motor with the stepper, the motor and QUEUE=1",
              sent == [{"command": "driver_motor", "args": {"STEPPER": "stepper_x", "QUEUE": 1,
                                                           "MOTOR": "17hs19-2004s1"}}], sent)
        banner = await pg.locator("#banner").inner_text()
        check("the page reports it as sent", banner.startswith("Sent: MOTIONCAL_DRIVER_MOTOR"), banner)
        check("the picker says it was sent and is waiting to be saved",
              "Sent for stepper_x: 17hs19-2004s1" in await x.inner_text())
        check("the other motors of the axis pair are offered",
              "Use the same motor for stepper_y too" in await x.locator(".mot-also").inner_text())
        check("stepper_z is not paired with X/Y", await z.locator(".mot-also").count() == 0)
        await x.locator("[data-mot-also]").check()
        del sent[:]
        await x.locator('[data-mot-use="17hs19-2004s1"]').click()
        await pg.wait_for_timeout(800)
        check("with the box ticked it is sent for the pair, one command each",
              [s["args"]["STEPPER"] for s in sent] == ["stepper_x", "stepper_y"]
              and all(s["args"] == {"STEPPER": s["args"]["STEPPER"], "QUEUE": 1, "MOTOR": "17hs19-2004s1"} for s in sent), sent)
        check("both pickers say so", "Sent for stepper_y: 17hs19-2004s1" in await y.inner_text())
        # a refusal by the printer
        refuse.append("the printer is busy (test)")
        del sent[:]
        await z.locator(".mot-q").fill("mt-1704hs168a")
        await pg.wait_for_timeout(150)
        await z.locator('[data-mot-use="mt-1704hs168a"]').click()
        await pg.wait_for_timeout(600)
        banner = await pg.locator("#banner").inner_text()
        check("a refusal by the printer is shown, and nothing is claimed as sent",
              len(sent) == 1 and "The motor for stepper_z was not set: the printer is busy (test)" in banner
              and await z.locator("[data-mot-sent]").count() == 0, banner)
        del refuse[:]

        # -- the typed-in motor --------------------------------------------------------
        btn = y.locator("[data-mot-open]")
        check("the form starts closed", await y.locator("[data-mot-custom]").is_hidden()
              and await btn.get_attribute("aria-expanded") == "false")
        await btn.click()
        await pg.wait_for_timeout(200)
        check("it opens and the first field has the focus",
              await y.locator("[data-mot-custom]").is_visible()
              and await pg.evaluate("document.activeElement.dataset.motF") == "resistance")
        use = y.locator("[data-mot-usec]")
        check("nothing typed: nothing to use", await use.is_disabled())

        async def fill(vals):
            for k, v in vals.items():
                f = y.locator('[data-mot-f="%s"]' % k)
                if await f.evaluate("e=>e.tagName") == "SELECT":
                    await f.select_option(v)
                else:
                    await f.fill(v)
            await pg.wait_for_timeout(700)
            return (await y.locator("[data-mot-warn]").inner_text()).strip()

        w = await fill({"resistance": "1.4", "inductance": "3.0", "holding_torque": "59", "max_current": "2.0"})
        check("sensible values: no warning, and a line that says so", w == "These values look right for a printer motor.", w)
        check("then they can be used", await use.is_enabled())
        si = await y.locator("[data-mot-si]").inner_text()
        check("the stored values are shown in MotionCal's units", all(s in si for s in ("2 A", "1.4 Ω", "3 mH", "59 N·cm")), si)
        w = await fill({"torque_unit": "ozin", "holding_torque": "84"})
        si = await y.locator("[data-mot-si]").inner_text()
        check("torque in oz·in is converted", w.startswith("These values look right") and "59.3 N·cm" in si, si)
        w = await fill({"torque_unit": "kgcm", "holding_torque": "6"})
        check("torque in kg·cm is converted", "58.8 N·cm" in await y.locator("[data-mot-si]").inner_text())
        w = await fill({"torque_unit": "nm", "holding_torque": "59"})
        check("a torque in the wrong unit warns", "holding torque" in w and "Check the unit" in w, w)
        check("a warning does not block", await use.is_enabled())
        w = await fill({"torque_unit": "ncm", "resistance": "14"})
        check("ohm times ampere far from a few volts warns", "Resistance times rated current is 28 V" in w, w)
        w = await fill({"resistance": "1.4", "inductance_unit": "h"})
        check("inductance in the wrong unit warns", "inductance" in w.lower() and "unit" in w, w)
        w = await fill({"inductance_unit": "mh", "resistance": "-1"})
        check("an impossible value is refused in words", w.startswith("Cannot be right: resistance must be above zero"), w)
        check("and cannot be used", await use.is_disabled())
        w = await fill({"resistance": "1,4", "inductance": "", "steps_per_rev": "400"})
        check("a field left empty is named, with what follows from it",
              "Left blank: inductance" in w and "skipped" in w, w)
        check("typing keeps the focus in the form", await pg.evaluate("!!document.activeElement.closest('[data-mot-custom]')"))
        del sent[:]
        await use.click()
        await pg.wait_for_timeout(600)
        args = sent[0]["args"] if sent else {}
        check("Use these values sends them in MotionCal's units, blanks left out",
              len(sent) == 1 and sent[0]["command"] == "driver_motor" and args == {
                  "STEPPER": "stepper_y", "QUEUE": 1, "RESISTANCE": 1.4, "HOLDING_TORQUE": 0.59,
                  "MAX_CURRENT": 2, "STEPS": 400}, sent)

        # -- help ----------------------------------------------------------------------
        await y.locator('[data-mot-help="mot_custom"]').click()
        t = await y.locator('[data-mot-helpbox="mot_custom"]').inner_text()
        check("the form's info text opens", "A motor that is not in the list" in t and "Rated current" in t, t[:80])
        await x.locator('[data-mot-help="mot_pick"]').click()
        t = await x.locator('[data-mot-helpbox="mot_pick"]').inner_text()
        check("the picker's info text opens", "Choosing the motor" in t and "label" in t, t[:80])
        await x.locator('[data-mot-helpbox="mot_pick"] .hx').click()
        check("and closes", await x.locator('[data-mot-helpbox="mot_pick"] .helpbox').count() == 0)
        alltext = (await pg.locator("#motTest").inner_text()).lower()
        hidden = await pg.evaluate("JSON.stringify([HELP.mot_pick,HELP.mot_custom]).toLowerCase()")
        check("no other project is named in the picker or its help",
              not any(s in alltext + hidden for s in ("wobblescope", "autotune", "shake&tune", "shaketune")))

        # -- every theme, phone width ---------------------------------------------------
        await y.locator('[data-mot-f="resistance"]').fill("14")
        await pg.wait_for_timeout(700)
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("t=>document.documentElement.setAttribute('data-theme',t)", theme)
            await pg.wait_for_timeout(250)
            low = [c for c in await pg.evaluate(CONTRAST, "#motTest .mot-now,#motTest .mot-vals,#motTest th,#motTest td,"
                                                "#motTest label,#motTest .mot-warn li,#motTest .small,#motTest a,"
                                                "#motTest button.b:not(:disabled):not(.primary)") if c[1] < 4.5]   # the primary button's face is a shading, covered by the theme test
            check("%s: text contrast in the picker" % theme, not low, low[:4])
            await pg.locator("#motTest").screenshot(path=os.path.join(SHOTS, "picker_%s.png" % theme))
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(300)
        over = await pg.evaluate("""[...document.querySelectorAll('#motTest .mot')].map(e=>Math.round(e.getBoundingClientRect().right))
                                    .concat([document.getElementById('motTest').scrollWidth-document.getElementById('motTest').clientWidth])""")
        check("at 390 px the pickers stay inside the window (the list scrolls in its own box)",
              all(v <= 391 for v in over[:-1]) and over[-1] <= 1, over)
        await pg.locator("#motTest").screenshot(path=os.path.join(SHOTS, "picker_390.png"))

        check("no page errors", not errs, errs[:3])
        check("nothing was loaded from outside", not outside, outside[:3])
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
