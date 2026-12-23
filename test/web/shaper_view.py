"""0.40.2: the short list of shapers and "Show all shapers".

A shaper result now carries a recommendation (results: `recommend` per axis
test, and per option `tier`, `role`, `why`, `caution`; see
0.40.2's development notes). The page shows the main rows only (Recommended, More
robust, Reaches your max_accel) until "Show all shapers" is pressed, selects
the recommended row itself and never a ZV kind, and keeps a row chosen or
ticked in the full list in view after "Show fewer".

The test writes three runs into its own copy of the mock printer's data:
  20270106-100000  stock Klipper: MZV recommended, EI more robust
  20270106-100001  Kalico, shaped like the first real printer this was seen
                   on: MZV 71.4 Hz recommended (allows 15000 of max_accel
                   20000), SMOOTH_EI 64.6 Hz is Kalico's own pick, ZV 71.8 Hz
                   is "the best that allows 20000"
  20270106-100002  a result made before 0.40.2 whose old starting row was ZV
and looks at the Input shaper tab and the "Change the input shaper" dialog.

  python3 test/web/shaper_view.py PORT DATA_DIR [screenshot folder]
"""
import asyncio
import copy
import json
import os
import shutil
import sys
import tempfile
import urllib.request

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = (sys.argv[3] if len(sys.argv) > 3 else "") or os.environ.get("MC_SHOTS") \
    or tempfile.mkdtemp(prefix="mc-shaper-view-")
THEME = os.environ.get("MC_THEME") or "instrument"
BASE = "http://127.0.0.1:%s" % PORT
SRC = "20261218-090000"
STOCK, KALICO, OLD = "20270106-100000", "20270106-100001", "20270106-100002"
NEVER = ("zv", "smooth_zv", "zvd", "smooth_zvd_ei", "smooth_si")
ZV_CAUTION = ("ZV is narrow: it cancels little more than the main resonance and "
              "only when the frequency is exactly right. Not recommended.")
FAILS = []


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- the runs
def opt(i, group, label, shaper, freq, vib, smooth, accel, **kw):
    o = {"id": "o%d" % i, "group": group, "label": label, "also": [], "shaper": shaper,
         "freq": freq, "vibrations_pct": vib, "smoothing": smooth, "max_accel": accel,
         "score": vib + 10 * smooth, "target": None, "meets": True,
         "tier": "main" if group == "recommended" else "all", "role": None}
    o.update(kw)
    if shaper in NEVER:
        o["caution"] = ZV_CAUTION
    return o


def stock_axis(t, axis):
    """Stock Klipper: MZV recommended, EI more robust, both reach max_accel 12000."""
    old = {o["id"]: o for o in t["options"]}
    resp = lambda oid: old[oid].get("response")
    if axis == "x":
        O = [opt(0, "recommended", "Recommended", "mzv", 65.8, 0.39, 0.0543, 12700, role="recommended",
                 why="MZV leaves 0.4 % vibration here and rounds corners least.",
                 also=["MZV: best that allows 12000 mm/s²"], response=resp("o5")),
             opt(1, "recommended", "More robust", "ei", 83.0, 0.29, 0.0539, 12500, role="robust",
                 why="EI: more forgiving if the resonance shifts.",
                 also=["Lowest vibration (Klipper's choice)"], response=resp("o0")),
             opt(2, "accel", "Best that allows 12000 mm/s² (your max_accel)", "ei", 81.4, 0.05, 0.0557, 12100,
                 target=12000.0, response=resp("o1")),
             opt(3, "accel", "Best that allows 15000 mm/s²", "mzv", 71.8, 2.3, 0.0472, 15100, target=15000.0,
                 response=resp("o2")),
             opt(4, "accel", "Best that allows 20000 mm/s²", "zv", 72.0, 7.23, 0.0427, 20000, target=20000.0,
                 response=resp("o3")),
             opt(5, "type", "ZV: best that allows 12000 mm/s²", "zv", 66.0, 3.71, 0.0489, 16800, target=12000.0,
                 response=resp("o4")),
             opt(6, "type", "2HUMP_EI: best that allows 12000 mm/s²", "2hump_ei", 106.2, 0.15, 0.0588, 12000,
                 target=12000.0, response=resp("o6")),
             opt(7, "type", "3HUMP_EI: best that allows 12000 mm/s²", "3hump_ei", 133.2, 0.12, 0.0577, 12000,
                 target=12000.0, response=resp("o7"))]
        fw = {"shaper": "ei", "freq": 83.0, "who": "Klipper", "same": False}
    else:
        O = [opt(0, "recommended", "Recommended", "mzv", 84.0, 4.2, 0.0363, 20600, role="recommended",
                 why="MZV leaves 4.2 % vibration here and rounds corners least.",
                 also=["MZV: best that allows 12000 mm/s²"], response=resp("o8")),
             opt(1, "recommended", "More robust", "ei", 81.2, 2.9, 0.0551, 12000, role="robust",
                 why="EI: more forgiving if the resonance shifts; more smoothing.",
                 also=["EI: best that allows 12000 mm/s²"], response=resp("o9")),
             opt(2, "klipper", "Lowest vibration (Klipper's choice)", "mzv", 87.2, 4.0, 0.0342, 22200,
                 response=resp("o0")),
             opt(3, "accel", "Best that allows 12000 mm/s² (your max_accel)", "3hump_ei", 132.6, 2.6, 0.0568,
                 12000, target=12000.0, response=resp("o1")),
             opt(4, "accel", "Best that allows 20000 mm/s²", "2hump_ei", 136.8, 4.4, 0.0388, 20000,
                 target=20000.0, response=resp("o6")),
             opt(5, "type", "ZV: best that allows 12000 mm/s²", "zv", 80.4, 8.9, 0.0357, 24900,
                 target=12000.0, response=resp("o7")),
             opt(6, "type", "2HUMP_EI: best that allows 12000 mm/s²", "2hump_ei", 117.0, 2.8, 0.0498, 14600,
                 target=12000.0, response=resp("o10"))]
        fw = {"shaper": "mzv", "freq": 87.2, "who": "Klipper", "same": False}
    t["options"] = O
    t["fitted_by"] = "klipper"
    t["recommend"] = {"id": "o0", "reaches_accel": True, "text": "", "firmware_pick": fw,
                      "ladder": ["mzv", "ei", "2hump_ei", "3hump_ei"], "steps": []}


def kalico_axis(t, axis):
    """Kalico, max_accel 20000: the recommended MZV does not reach it; ZV would."""
    if axis == "x":
        O = [opt(0, "recommended", "Recommended", "mzv", 71.4, 2.3, 0.040, 15000, role="recommended",
                 why="MZV leaves 2.3 % vibration here and rounds corners least.",
                 also=["Best that allows 15000 mm/s²"]),
             opt(1, "recommended", "More robust", "smooth_ei", 64.6, 0.0, 0.057, 10500, role="robust",
                 why="SMOOTH_EI: more forgiving if the resonance shifts; more smoothing.",
                 also=["Lowest vibration (Kalico's choice)"]),
             opt(2, "recommended", "Reaches your max_accel", "mzv", 82.4, 6.8, 0.030, 20100, role="max_accel",
                 why="MZV set higher: reaches 20,000 mm/s², leaves 6.8 %.",
                 target=20000.0),
             opt(3, "accel", "Best that allows 20000 mm/s² (your max_accel)", "zv", 71.8, 5.4, 0.033, 20100,
                 target=20000.0),
             opt(4, "accel", "Best that allows 10000 mm/s²", "smooth_mzv", 58.0, 0.4, 0.060, 10100,
                 target=10000.0),
             opt(5, "type", "SMOOTH_ZV: best that allows 20000 mm/s²", "smooth_zv", 74.8, 6.0, 0.033, 20100,
                 target=20000.0),
             opt(6, "type", "SMOOTH_ZV: its lowest vibration", "smooth_zv", 69.0, 3.5, 0.037, 17100),
             opt(7, "type", "EI: its best fit", "ei", 86.0, 1.1, 0.052, 11500),
             opt(8, "type", "2HUMP_EI: its best fit", "2hump_ei", 110.0, 0.2, 0.058, 10300),
             opt(9, "type", "SMOOTH_SI: its best fit", "smooth_si", 60.0, 0.1, 0.070, 8600)]
        rec = {"id": "o0", "reaches_accel": False,
               "text": "MZV 71.4 Hz allows up to 15,000 mm/s² before its smoothing passes Kalico's guideline; "
                       "your max_accel is 20,000 mm/s². That only matters for moves that accelerate harder "
                       "than 15,000 mm/s².",
               "firmware_pick": {"shaper": "smooth_ei", "freq": 64.6, "who": "Kalico", "same": False}}
    else:
        O = [opt(0, "recommended", "Recommended", "mzv", 58.6, 4.8, 0.060, 10100, role="recommended",
                 why="MZV leaves 4.8 % vibration here and rounds corners least.",
                 also=["Best that allows 10000 mm/s²"]),
             opt(1, "recommended", "More robust", "ei", 52.0, 2.0, 0.085, 7300, role="robust",
                 why="EI: more forgiving if the resonance shifts; more smoothing."),
             opt(2, "recommended", "Reaches your max_accel", "mzv", 82.8, 11.9, 0.031, 20100, role="max_accel",
                 why="MZV set higher: reaches 20,000 mm/s², leaves 11.9 %.",
                 target=20000.0, also=["Best that allows 20000 mm/s² (your max_accel)"]),
             opt(3, "klipper", "Lowest vibration (Kalico's choice)", "smooth_mzv", 43.8, 0.0, 0.110, 5500),
             opt(4, "accel", "Best that allows 7000 mm/s²", "smooth_zv", 45.0, 0.6, 0.083, 7300, target=7000.0),
             opt(5, "accel", "Best that allows 15000 mm/s²", "mzv", 71.6, 9.1, 0.040, 15000, target=15000.0),
             opt(6, "type", "2HUMP_EI: its best fit", "2hump_ei", 90.0, 1.5, 0.080, 7600)]
        rec = {"id": "o0", "reaches_accel": False,
               "text": "MZV 58.6 Hz allows up to 10,100 mm/s² before its smoothing passes Kalico's guideline; "
                       "your max_accel is 20,000 mm/s². That only matters for moves that accelerate harder "
                       "than 10,100 mm/s².",
               "firmware_pick": {"shaper": "smooth_mzv", "freq": 43.8, "who": "Kalico", "same": False}}
    rec.update(ladder=["mzv", "smooth_mzv", "ei", "smooth_ei", "2hump_ei", "smooth_2hump_ei", "3hump_ei"],
               steps=[])
    t["options"] = O
    t["recommend"] = rec
    t["printer_accel"] = 20000.0
    t["fitted_by"] = "kalico-smooth"
    t["recommended"] = dict(t["recommended"], **{k: O[1 if axis == "x" else 3][k] for k in
                                                 ("shaper", "freq", "vibrations_pct", "smoothing", "max_accel")})
    t.pop("recommended_response", None)


def old_axis(t, axis):
    """Made before 0.40.2: no recommendation. On X the old starting row was ZV."""
    if axis == "x":
        t["printer_accel"] = 20000.0      # Klipper's EI allows 12500, "best that allows 20000" is ZV 72.0


def write_runs():
    runs = os.path.join(DATA, "runs")
    src = os.path.join(runs, SRC)
    for rid, fn in ((STOCK, stock_axis), (KALICO, kalico_axis), (OLD, old_axis)):
        dst = os.path.join(runs, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        meta = json.load(open(os.path.join(src, "meta.json")))
        res = copy.deepcopy(json.load(open(os.path.join(src, "results.json"))))
        meta["run_id"] = res["run_id"] = rid
        meta["tests"] = meta["done"] = ["shaper_x", "shaper_y"]
        res = {k: res[k] for k in ("run_id", "analyzed", "analysis_version", "shaper", "errors") if k in res}
        for t in res["shaper"]["tests"]:
            fn(t, t["axis"])
        json.dump(meta, open(os.path.join(dst, "meta.json"), "w"))
        json.dump(res, open(os.path.join(dst, "results.json"), "w"))


REAL = os.environ.get("MC_SHAPER_REAL", "").split(",")


def write_real(rid, path):
    """A run whose shaper part is what the real analysis wrote (tools/motioncal_report.py
    on a stored run); returns its axis tests."""
    runs = os.path.join(DATA, "runs")
    dst = os.path.join(runs, rid)
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst)
    meta = json.load(open(os.path.join(runs, SRC, "meta.json")))
    res = json.load(open(path))
    meta["run_id"] = res["run_id"] = rid
    meta["tests"] = meta["done"] = ["shaper_x", "shaper_y"]
    res = {k: res[k] for k in ("run_id", "analyzed", "analysis_version", "shaper", "errors") if k in res}
    json.dump(meta, open(os.path.join(dst, "meta.json"), "w"))
    json.dump(res, open(os.path.join(dst, "results.json"), "w"))
    return res["shaper"]["tests"]


# ---------------------------------------------------------------- the page
TAB_ROWS ="""() => [...document.querySelectorAll('#t-shaper .card')].filter(c => c.querySelector('tr[data-o]')).map(c => ({
  axis: c.querySelector('h2').innerText.trim()[0],
  rows: [...c.querySelectorAll('tr[data-o]')].map(tr => ({id: tr.dataset.o, tier: tr.dataset.tier,
        sel: tr.children[0].innerText.trim() === '●', name: tr.children[1].innerText.trim(),
        shaper: tr.children[2].innerText.trim().toLowerCase(), freq: tr.children[3].innerText.trim()})),
  text: c.innerText}))"""
DLG_ROWS = """ax => [...document.querySelectorAll('#shRows tr[data-shrow^="' + ax + '|"]')].map(tr => ({
  id: tr.dataset.shrow.split('|')[1], tier: tr.dataset.tier, shown: tr.offsetParent !== null,
  sel: tr.classList.contains('sel'), name: tr.children[1].innerText.trim(),
  shaper: tr.children[2].innerText.trim().toLowerCase(), freq: (+tr.children[3].innerText).toFixed(1),
  caution: !!tr.querySelector('.shcau'), tick: (tr.querySelector('td[data-twr] button') || {}).innerText || ''}))"""


async def show_run(pg, rid):
    await pg.click("nav button[data-tab=shaper]")
    await pg.wait_for_timeout(500)
    await pg.evaluate("rid => { shSel.run = rid; shSel.before = ''; return renderShaper() }", rid)
    await pg.wait_for_timeout(900)


async def open_dialog(pg):
    await pg.click("text=Change the input shaper…")
    await pg.wait_for_selector("#shDlg[open]")
    await pg.wait_for_timeout(400)


def sent_of(script):
    kv = dict(x.split("=") for x in script.split()[1:])
    return {ax: (kv[ax + "_TYPE"].lower(), kv[ax + "_FREQ"]) for ax in "XY" if ax + "_TYPE" in kv}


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

        # ============ the tab, Kalico run: short list
        await show_run(pg, KALICO)
        cards = await pg.evaluate(TAB_ROWS)
        check("tab: both axes have a card", [c["axis"] for c in cards] == ["X", "Y"], cards)
        for c in cards:
            ax = c["axis"]
            check("tab %s: three rows or fewer to start with" % ax, 1 <= len(c["rows"]) <= 3, len(c["rows"]))
            check("tab %s: only main rows" % ax, all(r["tier"] == "main" for r in c["rows"]), c["rows"])
            sel = [r for r in c["rows"] if r["sel"]]
            check("tab %s: Recommended is selected" % ax,
                  len(sel) == 1 and sel[0]["name"].startswith("Recommended") and sel[0]["shaper"] == "mzv", sel)
            check("tab %s: no ZV kind in the short list" % ax, all(r["shaper"] not in NEVER for r in c["rows"]))
            check("tab %s: row names" % ax, [r["name"].split("\n")[0] for r in c["rows"]] ==
                  ["Recommended", "More robust", "Reaches your max_accel"], [r["name"] for r in c["rows"]])
            check("tab %s: each main row says why" % ax, all("\n" in r["name"] for r in c["rows"]))
            check("tab %s: the max_accel sentence" % ax, "before its smoothing passes Kalico's guideline" in c["text"]
                  and "your max_accel is 20,000" in c["text"])
            check("tab %s: Kalico's own pick is named" % ax, "Kalico's own pick:" in c["text"]
                  and ("SMOOTH_EI 64.6 Hz" if ax == "X" else "SMOOTH_MZV 43.8 Hz") in c["text"], c["text"][-400:])
            check("tab %s: no group headings in the short list" % ax, "By shaper type" not in c["text"]
                  and "By acceleration" not in c["text"])
        snip = await pg.locator("#t-shaper .card pre").first.inner_text()
        check("tab: the printer.cfg lines are the recommended row's", "shaper_type_x: mzv" in snip
              and "shaper_freq_x: 71.4" in snip, snip)
        check("tab: the toggle says Show all shapers", (await pg.locator("#shAllTab").inner_text()) == "Show all shapers")
        await pg.screenshot(path=shot("tab_simple"), full_page=True)

        # ---- "see all shapers" in the firmware line opens the full list
        await pg.locator("#t-shaper [data-shsee]").first.click()
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(TAB_ROWS)
        x = cards[0]
        check("tab: the full list has every row", len(x["rows"]) == 10 and len(cards[1]["rows"]) == 7,
              (len(x["rows"]), len(cards[1]["rows"])))
        check("tab: the full list has its headings", all(h in x["text"] for h in
              ("MotionCal's recommendation", "By acceleration", "By shaper type")) and "Kalico's choice" in cards[1]["text"])
        check("tab: ZV is in the full list with its caution", any(r["shaper"] == "zv" and "Not recommended" in r["name"]
                                                                  for r in x["rows"]), x["rows"])
        check("tab: the selection did not move", [r["id"] for r in x["rows"] if r["sel"]] == ["o0"])
        check("tab: the toggle says Show fewer", (await pg.locator("#shAllTab").inner_text()) == "Show fewer")
        check("tab: the choice is stored", await pg.evaluate("localStorage.getItem('motioncal.shaperAll')") == "1")
        await pg.screenshot(path=shot("tab_all"), full_page=True)

        # ---- remembered after a reload
        await pg.reload()
        await pg.wait_for_timeout(2500)
        await show_run(pg, KALICO)
        cards = await pg.evaluate(TAB_ROWS)
        check("tab: the full list is remembered after a reload", len(cards[0]["rows"]) == 10, len(cards[0]["rows"]))

        # ---- a row chosen from the full list stays after "Show fewer"
        await pg.click('#t-shaper .card:has(tr[data-o]) >> nth=0 >> tr[data-o="o3"]')      # ZV 71.8
        await pg.wait_for_timeout(300)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(TAB_ROWS)
        x = cards[0]
        check("tab: a row chosen from the full list stays in the short list",
              [r["id"] for r in x["rows"]] == ["o0", "o1", "o2", "o3"] and [r["id"] for r in x["rows"] if r["sel"]] == ["o3"]
              and "Your choice from the full list" in x["text"], x["rows"])
        check("tab: the other axis is back to three rows", len(cards[1]["rows"]) == 3)
        await pg.click('#t-shaper .card:has(tr[data-o]) >> nth=0 >> tr[data-o="o0"]')
        await pg.wait_for_timeout(300)
        cards = await pg.evaluate(TAB_ROWS)
        check("tab: choosing Recommended again drops the extra row", len(cards[0]["rows"]) == 3)

        # ============ the dialog, Kalico run
        await open_dialog(pg)
        for ax in "XY":
            R = await pg.evaluate(DLG_ROWS, ax)
            vis = [r for r in R if r["shown"]]
            check("dialog %s: three rows or fewer to start with" % ax, 1 <= len(vis) <= 3
                  and all(r["tier"] == "main" for r in vis), vis)
            check("dialog %s: Recommended is selected" % ax, [r["id"] for r in R if r["sel"]] == ["o0"]
                  and vis[0]["name"].startswith("Recommended"), vis[:1])
            check("dialog %s: no ZV kind in view" % ax, all(r["shaper"] not in NEVER for r in vis))
            check("dialog %s: every row is in the page for the Tower column" % ax,
                  len(R) == (10 if ax == "X" else 7), len(R))
        will = await pg.locator("#shWill").inner_text()
        check("dialog: the green box is the recommended pair", "X: MZV 71.4 Hz" in will and "Y: MZV 58.6 Hz" in will, will)
        notes = await pg.locator("#shNotes").inner_text()
        check("dialog: the max_accel sentence for both axes", notes.count("before its smoothing passes Kalico's guideline") == 2
              and "keeps smoothing acceptable only" not in notes, notes)
        fwx = await pg.locator('[data-shfw="X"]').inner_text()
        check("dialog: Kalico's own pick is named, and that it is the row More robust",
              "Kalico's own pick: SMOOTH_EI 64.6 Hz" in fwx and "the row “More robust” above" in fwx
              and "see all shapers" not in fwx, fwx)
        fwy = await pg.locator('[data-shfw="Y"]').inner_text()
        check("dialog: a pick outside the short list gets the link to the full list",
              "Kalico's own pick: SMOOTH_MZV 43.8 Hz" in fwy and "see all shapers" in fwy and "above" not in fwy, fwy)
        check("dialog: the toggle", (await pg.locator("#shAllBtn").inner_text()) == "Show all shapers")
        check("dialog: the toggle has an info icon", await pg.locator("#shView .hbtn").count() == 1)
        await pg.click("#shView .hbtn")
        ht = await pg.locator("#shView .fhelp").inner_text()
        check("dialog: the help explains the order and names its sources", all(s in ht for s in
              ("MZV first", "ZV is not recommended", "smooth shapers", "max accel", "Klipper's documentation",
               "Kalico's documentation", "Reth")), ht[:300])
        await pg.click("#shView .hbtn")
        check("dialog: no sideways scrolling",
              await pg.evaluate("() => { const d = document.getElementById('shDlg'); return d.scrollWidth <= d.clientWidth + 1 }"))
        await pg.locator("#shDlg").screenshot(path=shot("dialog_simple"))

        # ---- tick a main row for the tower, open the full list
        await pg.click('td[data-twr="X|o0"] button')
        await pg.click("#shAllBtn")
        await pg.wait_for_timeout(300)
        R = await pg.evaluate(DLG_ROWS, "X")
        check("dialog: the full list shows every row", all(r["shown"] for r in R) and len(R) == 10)
        check("dialog: ZV kinds carry the caution", all(r["caution"] for r in R if r["shaper"] in NEVER)
              and not any(r["caution"] for r in R if r["shaper"] not in NEVER))
        heads = await pg.eval_on_selector_all('#shRows tr[data-shgrp^="X|"]', "els => els.filter(e => e.offsetParent !== null).map(e => e.innerText.trim())")
        check("dialog: the full list has its headings", heads == ["MotionCal's recommendation",
              "By acceleration: the lowest vibration that still allows it", "By shaper type"], heads)
        check("dialog: the firmware line drops its link in the full list",
              "see all shapers" not in await pg.locator('[data-shfw="Y"]').inner_text())
        check("dialog: no sideways scrolling in the full list",
              await pg.evaluate("() => { const d = document.getElementById('shDlg'); return d.scrollWidth <= d.clientWidth + 1 }"))
        await pg.locator("#shDlg").screenshot(path=shot("dialog_all"))

        # ---- choose ZV on X deliberately, tick an advanced row, then "Show fewer"
        await pg.click('#shRows tr[data-shrow="X|o3"]')                    # ZV 71.8, the 20000 row
        await pg.click('td[data-twr="X|o7"] button')                        # EI 86.0, from "By shaper type"
        await pg.wait_for_timeout(200)
        will = await pg.locator("#shWill").inner_text()
        check("dialog: a ZV row can still be chosen", "X: ZV 71.8 Hz" in will, will)
        await pg.click("#shAllBtn")
        await pg.wait_for_timeout(300)
        R = await pg.evaluate(DLG_ROWS, "X")
        vis = [r["id"] for r in R if r["shown"]]
        check("dialog: chosen and ticked rows stay after Show fewer", vis == ["o0", "o1", "o2", "o3", "o7"], vis)
        check("dialog: the chosen row is still selected", [r["id"] for r in R if r["sel"]] == ["o3"])
        check("dialog: ticks survive the toggle", {r["id"]: r["tick"] for r in R if r["tick"]} == {"o0": "1", "o7": "2"},
              {r["id"]: r["tick"] for r in R if r["tick"]})
        chips = await pg.locator("#twrBox").inner_text()
        check("dialog: the tower box lists the ticked pair", "MZV 71.4 Hz" in chips and "EI 86.0 Hz" in chips, chips[:400])
        vy = [r["id"] for r in await pg.evaluate(DLG_ROWS, "Y") if r["shown"]]
        check("dialog: the other axis is back to its short list", vy == ["o0", "o1", "o2"], vy)
        await pg.locator("#shDlg").screenshot(path=shot("dialog_kept"))
        await pg.click('td[data-twr="X|o7"] button')                        # untick: the row leaves the short list
        await pg.wait_for_timeout(300)
        vis = [r["id"] for r in await pg.evaluate(DLG_ROWS, "X") if r["shown"]]
        check("dialog: an unticked row leaves the short list", vis == ["o0", "o1", "o2", "o3"], vis)

        # ---- "Use now" sends exactly what the green box says
        will = await pg.locator("#shWill").inner_text()
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        sent = sent_of(ap[-1]) if len(ap) > n0 else {}
        check("dialog: Use now sends the selected rows and nothing else",
              sent == {"X": ("zv", "71.8"), "Y": ("mzv", "58.6")} and "X: ZV 71.8 Hz" in will and "Y: MZV 58.6 Hz" in will,
              (sent, will))
        # the dialog opened again: ticks of the run are back, the view is still the short one
        await pg.wait_for_timeout(600)
        await show_run(pg, KALICO)
        await open_dialog(pg)
        R = await pg.evaluate(DLG_ROWS, "X")
        check("dialog: opened again, the tick of this run is back", {r["id"]: r["tick"] for r in R if r["tick"]} == {"o0": "1"})
        await pg.click("#shNo")

        # ============ stock run
        await show_run(pg, STOCK)
        cards = await pg.evaluate(TAB_ROWS)
        for c in cards:
            check("stock tab %s: Recommended MZV, More robust EI" % c["axis"],
                  [(r["name"].split("\n")[0], r["shaper"]) for r in c["rows"]] ==
                  [("Recommended", "mzv"), ("More robust", "ei")] and c["rows"][0]["sel"], c["rows"])
            check("stock tab %s: no max_accel sentence when it is reached" % c["axis"],
                  "before smoothing passes" not in c["text"])
            check("stock tab %s: Klipper's own pick is named" % c["axis"], "Klipper's own pick:" in c["text"])
            if c["axis"].upper() == "X":      # as the real fit gives it: Klipper's EI 83.0 is the row More robust
                check("stock tab X: Klipper's pick is pointed to as the row More robust",
                      "EI 83.0 Hz, the row “More robust” above" in c["text"] and "see all shapers" not in c["text"], c["text"])
        await open_dialog(pg)
        will = await pg.locator("#shWill").inner_text()
        check("stock dialog: the green box is MZV on both", "X: MZV 65.8 Hz" in will and "Y: MZV 84.0 Hz" in will, will)
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("stock dialog: Use now sends the recommended pair",
              len(ap) > n0 and sent_of(ap[-1]) == {"X": ("mzv", "65.8"), "Y": ("mzv", "84.0")}, ap[-1:])

        # ============ a result made before 0.40.2
        await pg.wait_for_timeout(600)
        await show_run(pg, OLD)
        cards = await pg.evaluate(TAB_ROWS)
        x, y = cards
        check("old result: the whole list shows, with its headings", len(x["rows"]) == 8 and len(y["rows"]) == 11
              and "By shaper type" in x["text"], (len(x["rows"]), len(y["rows"])))
        check("old result: the start is not ZV although ZV is 'the best that allows your max_accel'",
              [r["shaper"] for r in x["rows"] if r["sel"]] == ["ei"], [r for r in x["rows"] if r["sel"]])
        check("old result: no toggle on the tab", await pg.locator("#shAllTab").count() == 0)
        await open_dialog(pg)
        R = await pg.evaluate(DLG_ROWS, "X")
        check("old result: every dialog row shows", all(r["shown"] for r in R) and len(R) == 8)
        check("old result: no toggle in the dialog", await pg.locator("#shAllBtn").count() == 0)
        will = await pg.locator("#shWill").inner_text()
        check("old result: the green box starts on Klipper's EI", "X: EI 83.0 Hz" in will, will)
        await pg.click("#shNo")

        # ============ results the real analysis made (optional): MC_SHAPER_REAL=results.json[,results.json...]
        for n, path in enumerate(p for p in REAL if p):
            rid = "20270106-1001%02d" % n
            real = write_real(rid, path)
            await pg.wait_for_timeout(400)
            await pg.evaluate("localStorage.removeItem('motioncal.shaperAll')")
            await pg.reload()
            await pg.wait_for_timeout(2500)
            await show_run(pg, rid)
            cards = await pg.evaluate(TAB_ROWS)
            check("real %d: a card per axis" % n, len(cards) == len(real), (len(cards), len(real)))
            for c, t in zip(cards, real):
                tag = "real %d %s (%s)" % (n, c["axis"], t.get("fitted_by"))
                O, rec = t["options"], t["recommend"]
                main = [o for o in O if o.get("tier") == "main"]
                check(tag + ": the short list is the main rows, three or fewer",
                      [r["id"] for r in c["rows"]] == [o["id"] for o in main] and 1 <= len(main) <= 3,
                      ([r["id"] for r in c["rows"]], [o["id"] for o in main]))
                sel = [r for r in c["rows"] if r["sel"]]
                check(tag + ": the recommended row is selected and is no ZV kind", len(sel) == 1
                      and sel[0]["id"] == rec["id"] and sel[0]["shaper"] not in NEVER
                      and sel[0]["name"].startswith("Recommended"), sel)
                check(tag + ": every main row says why", all("\n" in r["name"] for r in c["rows"]), c["rows"])
                fw = rec.get("firmware_pick") or {}
                check(tag + ": the firmware's pick is named only when it differs",
                      ("'s own pick:" in c["text"]) == (not fw.get("same")), c["text"][-300:])
                check(tag + ": the max_accel sentence only when it is not reached",
                      (bool(rec.get("text")) and rec["text"][:40] in c["text"]) == (not rec.get("reaches_accel")),
                      rec.get("text"))
            await pg.screenshot(path=shot("real%d_tab_simple" % n), full_page=True)
            await open_dialog(pg)
            for t in real:
                ax = t["axis"].upper()
                R = await pg.evaluate(DLG_ROWS, ax)
                check("real %d %s: the dialog shows the main rows" % (n, ax),
                      [r["id"] for r in R if r["shown"]] == [o["id"] for o in t["options"] if o.get("tier") == "main"])
            await pg.screenshot(path=shot("real%d_dialog_simple" % n))
            await pg.click("#shAllBtn")
            await pg.wait_for_timeout(300)
            for t in real:
                ax = t["axis"].upper()
                R = await pg.evaluate(DLG_ROWS, ax)
                check("real %d %s: the full list has every row, ZV kinds with a caution" % (n, ax),
                      len(R) == len(t["options"]) and all(r["shown"] for r in R)
                      and all(r["caution"] for r in R if r["shaper"] in NEVER)
                      and not any(r["caution"] for r in R if r["shaper"] not in NEVER),
                      [(r["shaper"], r["caution"]) for r in R])
            check("real %d: no sideways scrolling in the full list" % n,
                  await pg.evaluate("() => { const d = document.getElementById('shDlg'); return d.scrollWidth <= d.clientWidth + 1 }"))
            await pg.screenshot(path=shot("real%d_dialog_all" % n))
            await pg.click("#shNo")
        if not any(REAL):
            print("NOTE  no MC_SHAPER_REAL given: the page was tested on hand-built results only")

        check("no page errors", not errs, errs[:3])
        await b.close()
    print("shaper_view: %s %s" % ("ALL PASS" if not FAILS else "FAIL", FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
