"""0.41.0, third round: "left after a corner", and the dialog with two sensors.

On a firmware whose own figure is a score (Kalico bleeding edge) a row also
carries what it leaves of all the resonances of the sweep together, and the
recommendation goes by that. An axis recorded with two sensors gives the
"Change the input shaper" dialog a choice at the top of the axis: both
sensors, or one of them; a click on a sensor's card opens it there. See
development notes 0.41.0, SHAPER3.

The test writes three runs into its own copy of the mock printer's data:
  20270111-100002  the owner's run of 2026-12-19 as this version analyses it
                   (tests/data/shaper_ringing_0410.json, derived figures; the
                   curves are the mock's own)
  20270111-100001  the same with a damping that is only an upper bound, and a
                   firmware figure that could not be told
  20270111-100000  stock Klipper, one sensor: the information lines only
and looks at the cards, the dialog, what is sent, and the help.

  python3 test/web/shaper_ringing.py PORT DATA_DIR [screenshot folder]
"""
import asyncio
import copy
import json
import os
import shutil
import sys
import tempfile

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = (sys.argv[3] if len(sys.argv) > 3 else "") or os.environ.get("MC_SHOTS") \
    or tempfile.mkdtemp(prefix="mc-shaper-ringing-")
os.environ["MC_SHOTS"] = SHOTS
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shaper_041 as base       # noqa: E402
import shaper_kalico as kal     # noqa: E402

THEME = os.environ.get("MC_THEME") or "instrument"
BASE = "http://127.0.0.1:%s" % PORT
SRC = "20261218-090000"
REAL, EDGE, STOCK = "20270111-100002", "20270111-100001", "20270111-100000"
FIX = json.load(open(os.path.join(HERE, "..", "..", "tests", "data", "shaper_ringing_0410.json")))["shaper"]
OTHER = ("MZV 58.2 Hz leaves 47 % of another resonance, at 36.0 Hz (by MotionCal's estimate about 55 % of the ringing after a "
         "corner comes from it). EI 50.4 Hz covers it better: 8 % is left there, with more smoothing (0.130 mm against 0.060).")
KEEP = ("EI 78.8 Hz, the setting the printer had when this was measured, is at least as good here (it leaves 0.4 % of "
        "the vibration against 0.6 % and 0.9 % at the main peak against 1.0 %, with the same smoothing), so there is "
        "no need to change it.")
FAR = ("No fit here covers the resonance at 29.7 Hz: each leaves more than two thirds of it, so it does not count in the "
       "choice or in \"left after a corner\". By MotionCal's estimate about 81 % of the ringing after a corner comes from "
       "it, and most of that stays.")
FAILS = []
get = base.get


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)[:900]) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- the runs
def write_runs():
    runs = os.path.join(DATA, "runs")
    src = os.path.join(runs, SRC)
    for rid in (REAL, EDGE, STOCK):
        dst = os.path.join(runs, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        meta = json.load(open(os.path.join(src, "meta.json")))
        res = copy.deepcopy(json.load(open(os.path.join(src, "results.json"))))
        meta["run_id"] = res["run_id"] = rid
        meta["tests"] = meta["done"] = ["shaper_x", "shaper_y"]
        res = {k: res[k] for k in ("run_id", "analyzed", "analysis_version", "shaper", "errors") if k in res}
        old = {t["axis"]: t for t in res["shaper"]["tests"]}
        if rid == STOCK:
            for t in res["shaper"]["tests"]:
                kal.stock_axis(t, t["axis"])
                t["recommend"]["other_peak" if t["axis"] == "x" else "keep"] = {
                    "text": OTHER if t["axis"] == "x" else KEEP}
        else:
            sh = copy.deepcopy(FIX)
            for t in sh["tests"]:
                t.update({k: old[t["axis"]][k] for k in ("freqs", "psd", "rate", "sweep") if k in old[t["axis"]]})
            if rid == EDGE:
                t = sh["tests"][0]
                t["damping_detail"]["resolved"] = False
                t["figure_unknown"] = True
                t["recommend"]["out_of_reach"] = {"freqs": [29.7], "share": 0.81, "text": FAR}
                t["after_corner"]["out_of_reach"] = [{"freq": 29.7, "weight": 0.81}]
                sh["both"]["x"]["sensors"][0]["damping_bound"] = True
            res["shaper"] = sh
        json.dump(meta, open(os.path.join(dst, "meta.json"), "w"))
        json.dump(res, open(os.path.join(dst, "results.json"), "w"))


# ---------------------------------------------------------------- the page
CARDS = """() => [...document.querySelectorAll('#t-shaper .card[data-shaxis], #t-shaper .card[data-shboth]')].map(c => {
  const tb = c.querySelector('table'), width = tr => [...tr.children].reduce((n, td) => n + (td.colSpan || 1), 0);
  return {axis: c.dataset.shaxis || c.dataset.shboth, both: !!c.dataset.shboth,
    title: c.querySelector('h2').innerText.replace(/\\s*ⓘ\\s*/g, '').trim(),
    head: [...tb.querySelectorAll('tr')[0].children].map(th => th.innerText.trim()),
    widths: [...new Set([...tb.querySelectorAll('tr')].map(width))],
    rows: [...c.querySelectorAll('tr[data-o]')].map(tr => ({id: tr.dataset.o,
        sel: tr.children[0].innerText.trim() === '●', cells: [...tr.children].map(td => td.innerText.trim())})),
    before: [...tb.querySelectorAll('tr')].filter(tr => /Setting when this/.test(tr.innerText)).map(tr => [...tr.children].map(td => td.innerText.trim())),
    extra: Object.fromEntries([...c.querySelectorAll('[data-shextra]')].map(n => [n.dataset.shextra, n.innerText])),
    unknown: (c.querySelector('[data-shunknown]') || {}).innerText || '',
    use: [...c.querySelectorAll('button')].filter(b => b.innerText.trim() === 'Use…').length,
    every: [...(c.querySelector('details[data-shbothall]') || c.querySelector('details')).querySelectorAll('tr')].map(tr => [...tr.children].map(td => td.textContent.trim())),
    snippet: (c.querySelector('pre') || {}).innerText || '', text: c.innerText}})"""
DLG = """ax => { const sec = document.querySelector('[data-shsec="' + ax + '"]'), L = sec.querySelector('table');
  return {srcs: [...sec.querySelectorAll('[data-shsrc] button')].map(b => [b.innerText.trim(), b.getAttribute('aria-pressed')]),
    src: (sec.querySelector('[data-shbothsrc]') || {}).innerText || '',
    head: [...L.querySelectorAll('tr')[0].children].map(th => th.innerText.trim()),
    widths: [...new Set([...L.querySelectorAll('tr')].map(tr => [...tr.children].reduce((n, td) => n + (td.colSpan || 1), 0)))],
    ticks: [...L.querySelectorAll('td[data-twr]')].map(td => td.children.length),
    ticked: [...L.querySelectorAll('td[data-twr] button')].filter(b => b.getAttribute('aria-pressed') === 'true').length,
    rows: [...L.querySelectorAll('tr[data-shrow]')].map(tr => ({id: tr.dataset.shrow.split('|')[1], tier: tr.dataset.tier,
      sel: tr.classList.contains('sel'), hidden: tr.classList.contains('shhide'),
      cells: [...tr.children].map(td => td.innerText.trim())}))}}"""
WIDE = "() => document.documentElement.scrollWidth - document.documentElement.clientWidth"
show_run, open_dialog = base.show_run, base.open_dialog


def clean(name, text):
    check("%s: nothing empty or broken" % name, not any(b in text for b in base.BAD),
          [b for b in base.BAD if b in text])


def result(axis, chip):
    return FIX["both"][axis] if chip == "both" else next(
        t for t in FIX["tests"] if t["axis"] == axis and t["chip"] == chip)


def recommended(e):
    return next(o for o in e["options"] if o["id"] == e["recommend"]["id"])


async def pick(pg, ax, name):
    await pg.click('[data-shsec="%s"] [data-shsrc] button:text-is("%s")' % (ax, name))
    await pg.wait_for_timeout(200)


async def main():
    write_runs()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1280, "height": 1000}, color_scheme="dark")
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        get("/mock/reset")
        await pg.goto(BASE + "/motioncal/")
        await pg.wait_for_timeout(2500)
        await pg.evaluate("['motioncal.shaperAll','motioncal.shaperSent','motioncal.shaperSeen']"
                          ".forEach(k => localStorage.removeItem(k))")
        await pg.reload()
        await pg.wait_for_timeout(2500)
        shot = lambda name: os.path.join(SHOTS, "%s_%s.png" % (name, THEME))

        # ============ the cards of the real run
        await show_run(pg, REAL)
        cards = await pg.evaluate(CARDS)
        check("six cards: two sensors and both, per axis",
              [c["title"] for c in cards] == ["X axis · adxl345", "X axis · beacon", "X axis · both sensors (adxl345 + beacon)",
                                              "Y axis · adxl345", "Y axis · beacon", "Y axis · both sensors (adxl345 + beacon)"],
              [c["title"] for c in cards])
        HEAD = ["", "Option", "Shaper", "Hz", "Kalico score", "left after a corner %", "left at main peak %",
                "smoothing mm", "max accel"]
        for c in cards:
            n = c["title"]
            check(n + ": the new column sits before the main peak's, every row nine columns wide",
                  c["head"] == HEAD and c["widths"] == [9], (c["head"], c["widths"]))
            chip = "both" if c["both"] else n.split(" · ")[1]
            r = recommended(result(c["axis"], chip))
            row0 = c["rows"][0]
            check(n + ": the recommended row with its figures, selected",
                  row0["sel"] and row0["cells"][2:7] == [r["shaper"].upper(), "%.1f" % r["freq"],
                                                          "%.2f" % r["vibrations_pct"], "%.1f" % r["after_corner_pct"],
                                                          "%.1f" % r["at_peak_pct"]]
                  and "after a corner" in row0["cells"][1], row0)
            check(n + ": says what the column is and which peaks went in",
                  "“left after a corner” is what the shaper leaves of all the resonances" in c["text"].lower().replace("“left", "“left")
                  and " Hz " in c["text"], c["text"][-900:])
            check(n + ": the setting of the time has the figure too", len(c["before"]) == 1
                  and c["before"][0][5] not in ("", "–"), c["before"])
            check(n + ": one Use… button", c["use"] == 1, c["use"])
            check(n + ": the full table has it", any("left after a corner %" in h for h in c["every"][0]), c["every"][0])
            clean(n, c["text"])
        yb = cards[5]
        check("both Y: the beacon card's row, not the one Kalico scores 16.63",
              yb["rows"][0]["cells"][2:4] == ["SMOOTH_2HUMP_EI", "42.5"], yb["rows"][0])
        check("both Y: the fits left out are named with their scores",
              "Not considered: 2HUMP_EI 65.8 Hz (adxl345 0.85, beacon 16.63)" in yb["extra"].get("left_out", "")
              and "MotionCal's own limit" in yb["extra"]["left_out"], yb["extra"])
        check("another resonance is named under a table", any(
            "of another resonance" in c["extra"].get("other_peak", "") for c in cards), [c["extra"] for c in cards])
        await pg.screenshot(path=shot("ringing_cards"), full_page=True)

        # ---- the help
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")
        await pg.wait_for_timeout(300)
        h = await pg.evaluate("() => (document.querySelector('.helpbox[data-helpbox=sh_axis]') || {}).innerText || ''")
        for want in ("Left after a corner.", "MotionCal decides by this column", "What it cannot see:",
                     "a broad resonance hidden under a sharp one", "anything outside the sweep",
                     "resonances that act on each other",
                     "The 5 % line is softened.", "MotionCal's own choices"):
            check("help: says “%s”" % want, want in h)
        check("help: the old sentences are gone", "never left more than 7.8" not in h and "not a cliff" not in h)
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")

        # ============ the dialog: starts on both, every recommended row can be reached
        await open_dialog(pg)
        for ax in ("X", "Y"):
            d = await pg.evaluate(DLG, ax)
            check("dialog %s: a choice of three, both sensors chosen" % ax,
                  d["srcs"] == [["both sensors", "true"], ["adxl345", "false"], ["beacon", "false"]]
                  and d["src"].startswith("judged on both sensors (adxl345 + beacon), damping "), (d["srcs"], d["src"]))
            check("dialog %s: the new column, ten columns throughout" % ax,
                  d["head"][5] == "left after a corner %" and d["widths"] == [10], (d["head"], d["widths"]))
        await pg.locator("#shDlg").screenshot(path=shot("ringing_dialog"))
        for ax in ("X", "Y"):
            for name, chip in (("adxl345", "adxl345"), ("beacon", "beacon"), ("both sensors", "both")):
                await pick(pg, ax, name)
                e = result(ax.lower(), chip)
                d = await pg.evaluate(DLG, ax)
                mains = [o for o in e["options"] if o["tier"] == "main"]
                check("dialog %s, %s: that card's rows, its recommended one selected" % (ax, name),
                      [r["cells"][2:4] for r in d["rows"] if r["tier"] == "main"]
                      == [[o["shaper"].upper(), "%.1f" % o["freq"]] for o in mains]
                      and [r["id"] for r in d["rows"] if r["sel"]] == [e["recommend"]["id"]]
                      and [n for n, on in d["srcs"] if on == "true"] == [name], d["rows"][:3])
                check("dialog %s, %s: one tick box per row" % (ax, name), set(d["ticks"]) == {1}, d["ticks"])
                for o in mains:
                    await pg.click('#shRows tr[data-shrow="%s|%s"]' % (ax, o["id"]))
                    will = await pg.locator("#shWill").inner_text()
                    check("dialog %s, %s: %s %.1f can be sent, with that result's damping" % (
                        ax, name, o["shaper"].upper(), o["freq"]),
                        "%s: %s %.1f Hz (damping %.3f)" % (ax, o["shaper"].upper(), o["freq"], e["damping"]) in will, will)
                await pg.click('#shRows tr[data-shrow="%s|%s"]' % (ax, e["recommend"]["id"]))
        # a Tower tick belongs to the rows it was set on
        await pg.click('#shRows td[data-twr="Y|o0"] button')
        d = await pg.evaluate(DLG, "Y")
        check("tower: a tick on Y", d["ticked"] == 1, d["ticked"])
        await pick(pg, "Y", "beacon")
        d = await pg.evaluate(DLG, "Y")
        check("tower: other rows, no tick left, and a line says so", d["ticked"] == 0
              and "were set on other rows" in await pg.locator("#shDlg").inner_text(), d["ticked"])
        await pick(pg, "Y", "both sensors")
        clean("dialog", await pg.locator("#shDlg").inner_text())
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ---- a click on a sensor's own card opens the dialog there (the review's case)
        await pg.evaluate("() => { shSrc = {}; shPick = {}; return renderShaper() }")
        await pg.wait_for_timeout(700)
        await pg.evaluate("""() => [...document.querySelectorAll('#t-shaper .card[data-shaxis="y"]')]
            .find(c => /beacon/.test(c.querySelector('h2').innerText)).querySelector('tr[data-o="o1"]').click()""")
        await open_dialog(pg)
        dx, dy = await pg.evaluate(DLG, "X"), await pg.evaluate(DLG, "Y")
        rob = next(o for o in result("y", "beacon")["options"] if o["id"] == "o1")
        check("a click on the beacon's More robust row: the dialog is on the beacon with that row, X stays on both",
              ["beacon", "true"] in dy["srcs"] and ["both sensors", "true"] in dx["srcs"]
              and [r["cells"][2:4] for r in dy["rows"] if r["sel"]] == [[rob["shaper"].upper(), "%.1f" % rob["freq"]]],
              (dy["srcs"], [r for r in dy["rows"] if r["sel"]]))
        await pg.uncheck('[data-shuse="X"]')
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("and what is sent is that row with the beacon's damping",
              len(ap) > n0 and "Y_TYPE=%s" % rob["shaper"] in ap[-1] and "Y_FREQ=%.1f" % rob["freq"] in ap[-1]
              and "Y_DAMPING=%.3f" % result("y", "beacon")["damping"] in ap[-1] and "X_TYPE" not in ap[-1], ap[-1:])
        await pg.wait_for_timeout(1300)
        # ---- "Use…" on a sensor's card, then on the card for both
        await pg.click('#t-shaper button[data-shuseone="x|adxl345"]')
        await pg.wait_for_selector("#shDlg[open]")
        d = await pg.evaluate(DLG, "X")
        check("Use… on the adxl345's card: its rows", ["adxl345", "true"] in d["srcs"]
              and d["src"].startswith("judged on the adxl345's recording alone, damping "), (d["srcs"], d["src"]))
        await pg.click("#shNo")
        await pg.wait_for_timeout(200)
        await pg.click('#t-shaper button[data-shbothuse="x"]')
        await pg.wait_for_selector("#shDlg[open]")
        d = await pg.evaluate(DLG, "X")
        check("Use… on the card for both: both again", ["both sensors", "true"] in d["srcs"], d["srcs"])
        await pg.click("#shNo")
        await pg.wait_for_timeout(200)

        # ============ a damping that is only an upper bound; a figure that could not be told
        await show_run(pg, EDGE)
        cards = await pg.evaluate(CARDS)
        z = "%.3f" % result("x", "adxl345")["damping"]
        check("upper bound: the config lines say “or less”",
              "# damping: %s or less (the peak is too narrow to measure well)\ndamping_ratio_x: %s" % (z, z)
              in cards[0]["snippet"] and "or less" not in cards[1]["snippet"] and "or less" in cards[2]["snippet"],
              [c["snippet"] for c in cards[:3]])
        check("unknown figure: the card says so and what is done about it",
              "could not tell what this firmware's own figure" in cards[0]["unknown"]
              and "treated as a score" in cards[0]["unknown"] and not cards[1]["unknown"], cards[0]["unknown"])
        await open_dialog(pg)
        will = await pg.locator("#shWill").inner_text()
        check("upper bound: the dialog says “or less” for both", " or less)" in will.split("Y:")[0]
              and "or less" not in will.split("Y:")[1], will)
        await pick(pg, "X", "adxl345")
        will = await pg.locator("#shWill").inner_text()
        notes = await pg.locator("#shNotes").inner_text()
        check("upper bound: and for the sensor itself, with the line about the figure",
              "(damping %s or less)" % z in will and "could not tell" in notes, (will, notes))
        check("a resonance left out of the figure: in the dialog too, and beside the peaks that count",
              "X: " + FAR in notes and "; not counted: 29.7 Hz)" in cards[0]["text"]
              and "not counted" not in cards[1]["text"], (notes, cards[0]["text"][-900:]))
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("upper bound: the plain number is sent", len(ap) > n0 and "X_DAMPING=%s" % z in ap[-1], ap[-1:])

        # ============ stock Klipper, one sensor: only the lines are new
        await show_run(pg, STOCK)
        cards = await pg.evaluate(CARDS)
        check("stock: the columns as before", all(
            c["head"] == ["", "Option", "Shaper", "Hz", "vibrations %", "left at main peak %", "smoothing mm", "max accel"]
            and c["widths"] == [8] for c in cards) and len(cards) == 2, [c["head"] for c in cards])
        # 0.44.0: the "as good" line is the card's headline and is not repeated under the table
        check("stock: the two lines are there", cards[0]["extra"] == {"other_peak": OTHER}
              and cards[1]["extra"] == {} and KEEP in cards[1]["text"],
              [c["extra"] for c in cards] + [cards[1]["text"][:600]])
        check("stock: no Use… on a single sensor's card", all(c["use"] == 0 for c in cards))
        await open_dialog(pg)
        d = await pg.evaluate(DLG, "X")
        notes = await pg.locator("#shNotes").inner_text()
        check("stock: no choice in the dialog, the lines in its notes",
              d["srcs"] == [] and d["src"] == "" and "X: " + OTHER in notes and "Y: " + KEEP in notes, (d["srcs"], notes))
        await pg.click("#shNo")

        # ============ light scheme, a phone
        for scheme, w in (("light", 1280), ("light", 390)):
            p2 = await b.new_page(viewport={"width": w, "height": 900}, color_scheme=scheme)
            p2.on("pageerror", lambda e: errs.append(str(e)))
            await p2.goto(BASE + "/motioncal/")
            await p2.wait_for_timeout(2000)
            await show_run(p2, REAL)
            check("%s, %d wide: the six cards" % (scheme, w), len(await p2.evaluate(CARDS)) == 6)
            check("%s, %d wide: no sideways scrolling of the page" % (scheme, w), await p2.evaluate(WIDE) <= 1,
                  await p2.evaluate(WIDE))
            await open_dialog(p2)
            await p2.screenshot(path=shot("ringing_dialog_%s_%d" % (scheme, w)))
            d = await p2.evaluate(DLG, "Y")
            check("%s, %d wide: the choice is there" % (scheme, w), len(d["srcs"]) == 3)
            await p2.close()
        check("no page errors", not errs, errs)
        await b.close()
    print("shaper_ringing: " + ("ok" if not FAILS else "FAIL %s" % FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
