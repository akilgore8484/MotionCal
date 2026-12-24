"""0.42.0: "Latest results" on the Overview: every line stays inside its card, the
Input shaper card names the sensor on each line and puts the one answer from both
sensors first, and the Vibrations card says "below 1000 Hz only" where that is so.

  python3 test/web/overview_cards.py PORT DATA_DIR

Writes three runs into its own copy of the mock printer's data (removed at the
end) with the longest lines the cards can get:
  20270109-100000  input shaper, two sensors, a printer with "Kalico score",
                   with the answer from both sensors for X only
  20270109-100001  vibrations, two sensors, correction off and on
  20270109-100002  belts, two sensors, one of them with a long name
and then the shaper run again as an earlier version stored it (no answer from
both sensors, one test without a sensor's name). Every card is looked at in
window widths from 340 to 1900 px, and in every theme.
"""
import asyncio
import json
import os
import shutil
import sys

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = os.environ.get("MC_SHOTS", "")
START = os.environ.get("MC_THEME") or "instrument"
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
SHAPER, VIB, BELTS = "20270109-100000", "20270109-100001", "20270109-100002"
LONG = "adxl345 toolhead_left"
FAILS = []

# each visible piece of text of a card against the card's own inner edges
LEAVES = """() => { const out = [];
  document.querySelectorAll('#latest .card').forEach(c => {
    const r = c.getBoundingClientRect(), cs = getComputedStyle(c), L = r.left + parseFloat(cs.paddingLeft) - 1, R = r.right - parseFloat(cs.paddingRight) + 1;
    const w = document.createTreeWalker(c, NodeFilter.SHOW_TEXT); let n;
    while ((n = w.nextNode())) { if (!n.textContent.trim()) continue; const g = document.createRange(); g.selectNodeContents(n);
      for (const b of g.getClientRects()) if (b.width && (b.left < L || b.right > R || b.top < r.top || b.bottom > r.bottom))
        out.push([c.querySelector('h2').textContent.replace('ⓘ', '').trim(), n.textContent.trim().slice(0, 60), Math.round(b.right - R)]); } });
  const d = document.documentElement; if (d.scrollWidth > d.clientWidth + 1) out.push(['page', 'wider than the window', d.scrollWidth - d.clientWidth]);
  return out; }"""


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:500]))
    if not ok:
        FAILS.append(name)


def flat(text):
    return " ".join(text.split())


def store(rid, tests, results):
    d = os.path.join(DATA, "runs", rid)
    os.makedirs(d, exist_ok=True)
    meta = {"run_id": rid, "tests": tests, "done": tests, "errors": [], "printer": {}, "version": "0.42.0"}
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"))
    json.dump(dict({"run_id": rid, "analyzed": 0, "analysis_version": "0.42.0", "errors": []}, **results),
              open(os.path.join(d, "results.json"), "w"))


def shaper(both=True, figure="score", nameless=False):
    tests = []
    for ax, chip, sh, f, acc in (("x", "adxl345", "smooth_ei", 64.2, 10400), ("x", "beacon", "ei", 77.0, 10800),
                                 ("y", "adxl345", "smooth_ei", 44.8, 5100), ("y", "beacon", "smooth_2hump_ei", 45.3, 4900)):
        t = {"axis": ax, "chip": chip, "figure": figure, "fitted_by": "kalico-smooth" if figure == "score" else "klipper",
             "recommended": {"shaper": sh, "freq": f, "vibrations_pct": 0.01, "smoothing": 0.1, "max_accel": acc}}
        tests.append(t)
    if nameless:
        tests = [t for t in tests if t["chip"] == "adxl345"]
        tests[0].pop("chip")
    out = {"tests": tests}
    if both:
        row = {"shaper": "mzv", "freq": 65.8, "vibrations_pct": 1.06, "smoothing": 0.0469, "max_accel": 12800, "id": "o0",
               "group": "recommended", "label": "Recommended", "tier": "main", "role": "recommended"}
        out["both"] = {"x": {"axis": "x", "chip": "both", "chips": ["adxl345", "beacon"], "figure": figure, "recommended": row,
                             "options": [row, dict(row, id="o1", shaper="ei", freq=81.8)], "recommend": {"id": "o0"}}}
    return {"shaper": out}


def vib():
    def r(**kw):
        return dict({"speeds": [50., 100.], "avoid": [{"speed": float(v)} for v in (110, 130, 160, 170, 200, 220)],
                     "speed_ranges": [], "f_range": 1000., "notes": {}, "avoid_basis": "measured directions",
                     "rising": {"top": {"speed": 300., "angles": [45.]}}}, **kw)
    return {"vibrations": {
        "adxl345": {"off": r(speed_ranges=[{"from": 100., "to": 140.}, {"from": 180., "to": 190.}, {"from": 230., "to": 260.}]),
                    "on": r()},
        "beacon": {"off": r(speed_ranges_counted=[{"from": 100., "to": 160.}]), "on": {"error": "no usable constant-speed segment"}}}}


async def main():
    store(SHAPER, ["shaper_x", "shaper_y"], shaper())
    store(VIB, ["vibrations"], vib())
    store(BELTS, ["belts"], {"belts": {c: {"verdict": "Mechanical issue likely", "health": 40, "similarity": 0.81}
                                       for c in (LONG, "beacon")},
                             "belts_sensors": {"agree": False}})
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1377, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:300]))

        async def load():
            await pg.goto("http://127.0.0.1:%s/motioncal/" % PORT)
            await pg.wait_for_function("document.querySelectorAll('#latest .card').length >= 5", timeout=15000)
            await pg.wait_for_timeout(1500)
            await pg.evaluate("document.querySelectorAll('dialog[open]').forEach(d => d.close())")

        def card(title):
            return pg.locator("#latest .card", has=pg.locator("h2", has_text=title))
        await load()

        # ---- what the shaper card says
        t = flat(await card("Input shaper").inner_text())
        check("the answer from both sensors comes first", "recommended X · both sensors MZV 65.8 Hz · 12800 max accel Each sensor" in t, t)
        check("every line of the last test names its sensor",
              all(x in t for x in ("X · adxl345 SMOOTH_EI 64.2 Hz · Kalico score 0.01 · 10400 max accel", "X · beacon EI 77.0 Hz",
                                   "Y · adxl345 SMOOTH_EI 44.8 Hz", "Y · beacon SMOOTH_2HUMP_EI 45.3 Hz · Kalico score 0.01 · 4900 max accel")), t)
        got = await pg.evaluate("""async () => { const d = await runData('%s'), T = d.results.shaper.tests, keep = JSON.stringify(T);
          T.forEach(t => { const o = Object.assign({}, t.recommended, {id: 'o0', tier: 'main', role: 'recommended', group: 'recommended', shaper: 'mzv', freq: 51.2});
            t.options = [o]; t.recommend = {id: 'o0'}; });
          await renderLatest(); await new Promise(r => setTimeout(r, 900)); const t = document.querySelector('#latest').innerText;
          d.results.shaper.tests = JSON.parse(keep); await renderLatest(); await new Promise(r => setTimeout(r, 900)); return t; }""" % SHAPER)
        got = flat(got)
        check("a result with a recommendation shows that one, not the firmware's pick",
              "Each sensor: recommended by its own recording X · adxl345 MZV 51.2 Hz" in got and "SMOOTH_EI 64.2" not in got, got)
        check("the shaper in use is still at the top", t.index("In use now") < t.index("recommended"), t)
        t = flat(await card("Vibrations").inner_text())
        check("vibrations: a range that is quiet below 1000 Hz only is said as such; without one it stays none",
              "quiet 100–160 mm/s (below 1000 Hz only)" in t and "quiet 100–140, 180–190, 230–260" in t and t.count("quiet none") == 1, t)

        # ---- nothing leaves its card: widths, then themes
        for w in (1900, 1377, 1300, 1120, 1000, 821, 700, 560, 390, 340):
            await pg.set_viewport_size({"width": w, "height": 1000})
            await pg.wait_for_timeout(250)
            bad = await pg.evaluate(LEAVES)
            check("%d px: no text leaves its card" % w, not bad, bad)
            if SHOTS:
                await pg.locator("#latest").screenshot(path=os.path.join(SHOTS, "latest_%d.png" % w))
        for theme in THEMES:
            await pg.evaluate("t => setTheme(t)", theme)
            for w in (1377, 390):
                await pg.set_viewport_size({"width": w, "height": 1000})
                await pg.wait_for_timeout(900)
                bad = await pg.evaluate(LEAVES)
                check("%s, %d px: no text leaves its card" % (theme, w), not bad and await card("Input shaper").count() == 1, bad)
                if SHOTS:
                    await pg.locator("#latest").screenshot(path=os.path.join(SHOTS, "latest_%s_%d.png" % (theme, w)))
        await pg.evaluate("t => setTheme(t)", START)
        await pg.set_viewport_size({"width": 1377, "height": 1000})

        # ---- a result of an earlier version: no answer from both sensors, vibrations in per cent
        store(SHAPER, ["shaper_x", "shaper_y"], shaper(both=False, figure="share"))
        await load()
        t = flat(await card("Input shaper").inner_text())
        check("stored before: no answer from both sensors, the lines as before with their sensor",
              "both sensors" not in t and "): lowest vibration found X · adxl345 SMOOTH_EI 64.2 Hz · 0.0 % vibr. · 10400 max accel" in t, t)
        store(SHAPER, ["shaper_x", "shaper_y"], shaper(both=False, figure="share", nameless=True))
        await load()
        t = flat(await card("Input shaper").inner_text())
        check("a test without a sensor's name shows the axis alone", "found X SMOOTH_EI 64.2 Hz" in t and "undefined" not in t, t)
        check("no page errors", not errs, errs)
        await b.close()
    for rid in (SHAPER, VIB, BELTS):
        shutil.rmtree(os.path.join(DATA, "runs", rid), ignore_errors=True)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
