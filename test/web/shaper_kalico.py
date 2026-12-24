"""0.41.0, second round: the Input shaper tab for a printer on Kalico's
bleeding-edge branch, where the firmware's own figure is a score and not the
share of vibration left.

Such a result carries `figure: "score"` per axis test and
`recommend.rule: "least_smoothing"`; its rows are judged by "left at main
peak", the recommended row is the good fit with the least smoothing, "More
robust" is Kalico's own pick (with a note for SMOOTH_ZVD_EI and SMOOTH_SI),
and "Reaches your max_accel" is left out with a sentence when it would leave
more than 10 % at the main peak. See development notes 0.41.0, KALICO2.

The test writes three runs into its own copy of the mock printer's data:
  20270109-100002  Kalico bleeding edge, 0.41.0. X and Y shaped like the
                   owner's real recordings of 2026-12-19 (adxl345)
  20270109-100001  the same printer as the first round of 0.41.0 (and
                   0.40.3) stored it: no `figure`, no `rule`
  20270109-100000  stock Klipper, 0.41.0 (`figure: "share"`)
and looks at the tab, the Overview card, the help, the "Change the input
shaper" dialog and what is sent.

  python3 test/web/shaper_kalico.py PORT DATA_DIR [screenshot folder]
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
    or tempfile.mkdtemp(prefix="mc-shaper-kalico-")
os.environ["MC_SHOTS"] = SHOTS
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shaper_041 as base      # noqa: E402  (the stock and first-round results, the page readers)

THEME = os.environ.get("MC_THEME") or "instrument"
BASE = "http://127.0.0.1:%s" % PORT
SRC = "20261218-090000"
KAL, OLDK, STOCK = "20270109-100002", "20270109-100001", "20270109-100000"   # the Overview shows the newest
ZVD_NOTE = ("Kalico's documentation says documentation and use cases for SMOOTH_ZVD_EI are "
            "currently limited.")
ZV_CAUTION = ("Not recommended: SMOOTH_ZV is the smooth version of ZV, a narrow shaper. It mainly "
              "cancels the one main resonance and is sensitive to the frequency being a little off.")
FAILS = []
opt, common = base.opt, base.common


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- the runs
def kalico_axis(t, axis):
    old = [o.get("response") for o in t["options"]]
    r = lambda k: old[k % len(old)]
    if axis == "x":
        t["options"] = [
            opt(0, "recommended", "Recommended", "mzv", 68.4, 0.97, 0.0436, 13700, 4.0, r(5), role="recommended",
                why="MZV leaves 4.0 % at the main peak and smooths least of the fits at 5 % or less.",
                also=["MZV: its best score"]),
            opt(1, "recommended", "More robust", "smooth_ei", 67.6, 0.02, 0.0521, 11500, 2.8, r(0),
                role="robust", why="Kalico's own choice: leaves 2.8 % at the main peak; more smoothing.",
                also=["Best score (Kalico's choice)", "SMOOTH_EI: its best score"]),
            opt(2, "accel", "Best that allows 20000 mm/s² (your max_accel)", "smooth_zv", 74.8, 3.49, 0.033,
                20100, 4.7, r(2), target=20000.0, caution=ZV_CAUTION),
            opt(3, "type", "MZV: best that allows 20000 mm/s²", "mzv", 82.6, 5.29, 0.031, 20000, 11.5, r(4),
                target=20000.0),
            opt(4, "type", "SMOOTH_MZV: its best score", "smooth_mzv", 69.4, 0.56, 0.0437, 13700, 2.9, r(1))]
        t["recommend"] = {
            "id": "o0", "reaches_accel": False, "rule": "least_smoothing",
            "text": "MZV 68.4 Hz allows up to 13,700 mm/s² before its smoothing passes Kalico's guideline; "
                    "your max_accel is 20,000 mm/s². That only matters for moves that accelerate harder "
                    "than 13,700 mm/s². No MZV fit that reaches 20,000 mm/s² leaves 10 % or less at the "
                    "main peak (the best leaves 11.5 %), so none is offered.",
            "firmware_pick": {"shaper": "smooth_ei", "freq": 67.6, "who": "Kalico", "same": False},
            "ladder": ["mzv", "ei"], "steps": [], "robust_id": "o1", "max_accel_id": None,
            "peak": {"freq": 72.2, "left_pct": 4.0, "lot": False, "moved_from": None, "better": None,
                     "text": ""}}
        t["recommended"] = dict(t["options"][1])
        t["current"] = {"shaper": "mzv", "freq": 69.0, "damping": 0.094, "vibrations_pct": 0.86,
                        "smoothing": 0.0428, "max_accel": 14000, "at_peak_pct": 3.6, "response": r(5)}
        t["peaks"] = [{"freq": 72.2, "psd": 5.4e4, "rel": 1.0, "significant": True,
                       "above_sweep": False, "at_sweep_end": False}]
        common(t, 72.2, 0.0874, 0.0901)
    else:
        t["options"] = [
            opt(0, "recommended", "Recommended", "smooth_mzv", 42.0, 0.74, 0.1194, 5000, 4.2, r(1),
                role="recommended",
                why="SMOOTH_MZV leaves 4.2 % at the main peak and smooths least of the fits at 5 % or less.",
                also=["Best that allows 5000 mm/s²", "SMOOTH_MZV: its best score"]),
            opt(1, "recommended", "More robust", "smooth_zvd_ei", 45.0, 0.27, 0.181, 3300, 0.3, r(2),
                role="robust", why="Kalico's own choice: leaves 0.3 % at the main peak; more smoothing.",
                caution=ZVD_NOTE, also=["Best score (Kalico's choice)", "SMOOTH_ZVD_EI: its best score"]),
            opt(2, "accel", "Best that allows 10000 mm/s²", "mzv", 58.6, 5.49, 0.06, 10000, 27.5, r(3),
                target=10000.0),
            opt(3, "type", "MZV: its best score", "mzv", 51.6, 3.45, 0.077, 7800, 15.4, r(4)),
            opt(4, "type", "EI: its best score", "ei", 70.8, 5.0, 0.0658, 9100, 24.7, r(5)),
            opt(5, "type", "SMOOTH_MZV: best that allows 20000 mm/s²", "smooth_mzv", 83.8, 10.41, 0.032,
                20000, 54.3, r(0), target=20000.0)]
        t["recommend"] = {
            "id": "o0", "reaches_accel": False, "rule": "least_smoothing",
            "text": "SMOOTH_MZV 42.0 Hz allows up to 5,000 mm/s² before its smoothing passes Kalico's "
                    "guideline; your max_accel is 20,000 mm/s². That only matters for moves that "
                    "accelerate harder than 5,000 mm/s². No SMOOTH_MZV fit that reaches 20,000 mm/s² "
                    "leaves 10 % or less at the main peak (the best leaves 54.3 %), so none is offered.",
            "firmware_pick": {"shaper": "smooth_zvd_ei", "freq": 45.0, "who": "Kalico", "same": False},
            "ladder": ["smooth_mzv", "smooth_ei", "2hump_ei", "3hump_ei"],
            "steps": [{"from": "mzv", "to": "smooth_mzv",
                       "why": "MZV 51.6 Hz leaves 15.4 % at the main peak, above 5 %"}],
            "robust_id": "o1", "max_accel_id": None,
            "peak": {"freq": 43.62, "left_pct": 4.2, "lot": False, "moved_from": None, "better": None,
                     "text": ""}}
        t["recommended"] = dict(t["options"][1])
        t["current"] = {"shaper": "smooth_mzv", "freq": 43.0, "damping": 0.067, "vibrations_pct": 0.82,
                        "smoothing": 0.114, "max_accel": 5300, "at_peak_pct": 3.5, "response": r(1)}
        t["peaks"] = [{"freq": 43.62, "psd": 3.0e4, "rel": 1.0, "significant": True,
                       "above_sweep": False, "at_sweep_end": False},
                      {"freq": 84.2, "psd": 7.2e3, "rel": 0.24, "significant": True,
                       "above_sweep": False, "at_sweep_end": False}]
        t["warnings"] = []
        common(t, 43.62, 0.0621, 0.074)
    t["printer_accel"] = 20000.0
    t["fitted_by"] = "kalico-smooth"
    t["figure"] = "score"


def old_kalico_axis(t, axis):
    """The same printer as the first round of 0.41.0 stored it: Kalico's
    figure taken as a percentage, the list's own order, no `figure`."""
    kalico_axis(t, axis)
    t.pop("figure")
    t["recommend"].pop("rule")
    o = t["options"]
    if axis == "x":
        o[0].update(why="MZV leaves 1.0 % vibration here and rounds corners least.", also=[])
        o[1].update(shaper="ei", freq=81.0, vibrations_pct=0.13, smoothing=0.0503, max_accel=11900,
                    at_peak_pct=2.8, why="EI: more forgiving if the resonance shifts; more smoothing.", also=[])
        o[4].update(label="SMOOTH_MZV: its lowest vibration")
    else:
        o[0].update(shaper="mzv", freq=51.6, vibrations_pct=3.45, smoothing=0.077, max_accel=7800,
                    at_peak_pct=15.4, why="MZV leaves 3.4 % vibration here and rounds corners least.", also=[])
        o[1].update(shaper="smooth_ei", freq=32.4, vibrations_pct=0.12, smoothing=0.2268, max_accel=2600,
                    at_peak_pct=3.5, caution=None,
                    why="SMOOTH_EI: more forgiving if the resonance shifts; more smoothing.", also=[])
        o[3].update(label="SMOOTH_MZV: its lowest vibration", shaper="smooth_mzv", freq=42.0,
                    vibrations_pct=0.74, smoothing=0.1194, max_accel=5000, at_peak_pct=4.2)
        o[4].update(label="EI: its lowest vibration")
    t["recommend"]["text"] = t["recommend"]["text"].split(" No ")[0]
    t["shapers"] = [{k: q[k] for k in ("shaper", "freq", "vibrations_pct", "smoothing", "max_accel",
                                       "score", "at_peak_pct")} for q in o]


def stock_axis(t, axis):
    base.new_axis(t, "x")
    t["figure"] = "share"


def write_runs():
    runs = os.path.join(DATA, "runs")
    src = os.path.join(runs, SRC)
    for rid, fn in ((KAL, kalico_axis), (OLDK, old_kalico_axis), (STOCK, stock_axis)):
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


# ---------------------------------------------------------------- the page
CARDS = base.CARDS.replace(
    "snippet: c.querySelector('pre').innerText,",
    "snippet: c.querySelector('pre').innerText,"
    " scoreNote: (c.querySelector('[data-shscorenote]') || {}).innerText || '',"
    " scoreFoot: !!c.querySelector('[data-shscorefoot]'),"
    " headTitle: (tb.querySelector('th[data-shfigh]') || {title: ''}).title,"
    " rectext: (c.querySelector('[data-shrectext]') || {}).innerText || '',"
    " fw: (c.querySelector('[data-shfw]') || {}).innerText || '',"
    " cautions: [...c.querySelectorAll('tr[data-o] .shcau')].map(n => n.innerText),"
    " groups: [...tb.querySelectorAll('tr:not([data-o]) td[colspan]')].map(n => n.innerText.trim()),")
DLG = base.DLG.replace(
    "pk: tr.querySelector('td[data-shpk]')",
    "cells: [...tr.children].map(td => td.innerText.trim()), pk: tr.querySelector('td[data-shpk]')")
BAD = base.BAD
WRONG = ("vibrations %", "% vibration", "vibration here", "Lowest vibration", "lowest vibration")
show_run, open_dialog = base.show_run, base.open_dialog


def clean(name, text):
    check("%s: nothing empty or broken on the card" % name, not any(b in text for b in BAD),
          [b for b in BAD if b in text])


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
        HEAD = ["", "Option", "Shaper", "Hz", "Kalico score", "left at main peak %", "smoothing mm", "max accel"]

        # ============ Kalico bleeding edge: the short list
        await show_run(pg, KAL)
        cards = await pg.evaluate(CARDS)
        check("kalico: both axes have a card", [c["axis"] for c in cards] == ["X", "Y"], [c["axis"] for c in cards])
        x, y = cards
        for c in cards:
            ax = c["axis"]
            check("kalico %s: the firmware's column is named Kalico score" % ax, c["head"] == HEAD, c["head"])
            check("kalico %s: the heading says what the score is" % ax,
                  "own figure for comparing shapers" in c["headTitle"]
                  and "not the share of vibration left" in c["headTitle"], c["headTitle"])
            check("kalico %s: every row of the table is eight columns wide" % ax,
                  set(c["widths"]) == {8}, c["widths"])
            check("kalico %s: a line at the top says how the fits are judged here" % ax,
                  "is a score for comparing shapers, not the share of vibration left" in c["scoreNote"]
                  and "least smoothing that leaves 5 % or less" in c["scoreNote"]
                  and "Kalico's own pick as “More robust”" in c["scoreNote"], c["scoreNote"])
            check("kalico %s: the old line about percentages is gone" % ax,
                  "these percentages are not comparable" not in c["text"])
            check("kalico %s: the footnote says MotionCal does not judge by the score" % ax,
                  c["scoreFoot"] and "“Kalico score” is Kalico's own figure for comparing shapers" in c["foot"]
                  and "MotionCal does not judge by it" in c["foot"]
                  and "decides what is good enough from that column" in c["foot"]
                  and ("72.2 Hz" if ax == "X" else "43.6 Hz") in c["foot"], c["foot"])
            check("kalico %s: nothing calls the score vibration" % ax,
                  not any(w in c["text"] for w in WRONG), [w for w in WRONG if w in c["text"]])
            check("kalico %s: the max_accel row is not offered, and a line says so" % ax,
                  [r["name"].split("\n")[0] for r in c["rows"]] == ["Recommended", "More robust"]
                  and "so none is offered" in c["rectext"] and "leaves 10 % or less at the main peak" in c["rectext"]
                  and "allows up to" in c["rectext"], (c["rows"], c["rectext"]))
            clean("kalico %s" % ax, c["text"])
        check("kalico X: scores have two decimals, the main peak one",
              [r["cells"][4:6] for r in x["rows"]] == [["0.97", "4.0"], ["0.02", "2.8"]],
              [r["cells"][4:6] for r in x["rows"]])
        check("kalico X: recommended is the good fit with the least smoothing, and selected",
              x["rows"][0]["shaper"] == "mzv" and x["rows"][0]["sel"]
              and "MZV leaves 4.0 % at the main peak and smooths least of the fits at 5 % or less."
              in x["rows"][0]["name"], x["rows"][0])
        check("kalico X: More robust is Kalico's own pick",
              x["rows"][1]["shaper"] == "smooth_ei"
              and "Kalico's own choice: leaves 2.8 % at the main peak; more smoothing." in x["rows"][1]["name"]
              and "the row “More robust” above" in x["fw"], (x["rows"][1], x["fw"]))
        check("kalico X: no caution on a listed type", x["cautions"] == [], x["cautions"])
        check("kalico Y: More robust keeps the note about the type, without “not recommended”",
              y["rows"][1]["shaper"] == "smooth_zvd_ei" and y["cautions"] == [ZVD_NOTE], y["cautions"])
        check("kalico Y: the recommended row", y["rows"][0]["shaper"] == "smooth_mzv"
              and y["rows"][0]["cells"][3:6] == ["42.0", "0.74", "4.2"], y["rows"][0])
        check("kalico Y: the setting when measured has a score with two decimals",
              any(r[1] == "Setting when this was measured" and r[2:6] == ["SMOOTH_MZV", "43.0", "0.82", "3.5"]
                  for r in y["other"]), y["other"])
        check("kalico Y: the config lines are the recommended row's",
              "shaper_type_y: smooth_mzv" in y["snippet"] and "smoother_freq_y: 42.0" in y["snippet"]
              and "damping_ratio_y: 0.062" in y["snippet"], y["snippet"])
        check("kalico: Every shaper has the score column, two decimals",
              all(c["every"] and c["every"][0][2:4] == ["Kalico score", "left at main peak %"]
                  and all(len(r) == 6 for r in c["every"]) for c in cards)
              and x["every"][1][2] == "0.97", x["every"][:2])
        await pg.screenshot(path=shot("kalico_simple"), full_page=True)

        # ---- the full list
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(CARDS)
        x, y = cards
        check("kalico: the full list is eight columns wide throughout",
              set(x["widths"]) == {8} and set(y["widths"]) == {8}, (x["widths"], y["widths"]))
        check("kalico: the group by acceleration is named by the score",
              "By acceleration: the best Kalico score that still allows it" in x["groups"]
              and "Kalico's choice" not in " ".join(g for g in x["groups"] if "vibration" in g), x["groups"])
        check("kalico X: rows are labelled by score",
              any("SMOOTH_MZV: its best score" in r["name"] for r in x["rows"])
              and any("also: Best score (Kalico's choice)" in r["name"] for r in x["rows"]),
              [r["name"] for r in x["rows"]])
        check("kalico Y: a fit far from the main peak shows it in the column",
              any(r["shaper"] == "mzv" and r["cells"][3:6] == ["51.6", "3.45", "15.4"] for r in y["rows"]),
              [r["cells"] for r in y["rows"]])
        for c in cards:
            check("kalico %s full list: nothing calls the score vibration" % c["axis"],
                  not any(w in c["text"] for w in WRONG), [w for w in WRONG if w in c["text"]])
            clean("kalico %s full list" % c["axis"], c["text"])
        await pg.screenshot(path=shot("kalico_all"), full_page=True)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(700)

        # ---- the help
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")
        await pg.wait_for_timeout(400)
        help_text = await pg.evaluate(
            "() => (document.querySelector('.helpbox[data-helpbox=sh_axis]') || {}).innerText || ''")
        for want in ("Kalico score.", "it is a score for comparing shapers",
                     "fits that scored 0.00 left 3 to 6 % of the vibration",
                     "the one with the least smoothing", "More robust is Kalico's own pick",
                     "on 80 sets of known resonances it left more than 10 % on 8",
                     "leaves 10 % or less after a corner",
                     "What it cannot see:", "a broad resonance hidden under a sharp one",
                     "The 5 % as the line, the half point, the one point, the 10 %, the two thirds and which peaks "
                     "count are MotionCal's own choices",
                     "Stock Klipper and Kalico's main branch are not affected",
                     "this column is the “Kalico score” instead"):
            check("help: says “%s”" % want, want in help_text, help_text[:200])
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")

        # ---- the dialog
        await open_dialog(pg)
        for ax in ("X", "Y"):
            d = await pg.evaluate(DLG, ax)
            check("dialog %s: the column is named Kalico score" % ax,
                  d["head"][4:6] == ["Kalico score", "left at main peak %"] and len(d["head"]) == 9, d["head"])
            check("dialog %s: every row is nine columns wide" % ax, set(d["widths"]) == {9}, d["widths"])
            check("dialog %s: the recommended row is selected" % ax,
                  [r["id"] for r in d["rows"] if r["sel"]] == ["o0"], d["rows"])
        d = await pg.evaluate(DLG, "X")
        check("dialog X: scores have two decimals", d["rows"][0]["cells"][4:6] == ["0.97", "4.0"],
              d["rows"][0]["cells"])
        notes = await pg.locator("#shNotes").inner_text()
        check("dialog: the line about max_accel is the result's own",
              "X: MZV 68.4 Hz allows up to 13,700" in notes and notes.count("so none is offered") == 2, notes)
        dtext = await pg.locator("#shDlg").inner_text()
        check("dialog: nothing calls the score vibration", not any(w in dtext for w in WRONG),
              [w for w in WRONG if w in dtext])
        check("dialog: the robust row carries its note", ZVD_NOTE in dtext)
        will = await pg.locator("#shWill").inner_text()
        check("dialog: what will be sent is the recommended rows",
              "X: MZV 68.4 Hz (damping 0.087)" in will and "Y: SMOOTH_MZV 42.0 Hz (damping 0.062)" in will, will)
        await pg.locator("#shDlg").screenshot(path=shot("kalico_dialog"))
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("dialog: Use now sends them",
              len(ap) > n0 and "X_TYPE=mzv" in ap[-1] and "X_FREQ=68.4" in ap[-1]
              and "Y_TYPE=smooth_mzv" in ap[-1] and "Y_FREQ=42.0" in ap[-1], ap[-1:])
        if await pg.locator("#shDlg[open]").count():
            await pg.click("#shNo")
        await pg.wait_for_timeout(1500)
        cards = await pg.evaluate(CARDS)
        now = [r for r in cards[0]["other"] if len(r) > 1 and r[1].startswith("In use now")]
        check("kalico X: the row in use now shows its score with two decimals",
              bool(now) and now[0][2:6] == ["MZV", "68.4", "0.97", "4.0"], now)

        # ---- the Overview card
        await pg.click("nav button[data-tab=overview]")
        await pg.wait_for_timeout(1500)
        ov = await pg.evaluate("() => { const h = [...document.querySelectorAll('.card h2')]"
                               ".find(h => h.textContent.trim().indexOf('Input shaper') === 0 && h.closest('#t-overview'));"
                               " return h ? h.closest('.card').innerText : '' }")
        check("overview: the last test's line names the score, not vibration",
              "recommended" in ov and "the firmware's own pick" not in ov and "Kalico score 0." in ov and "% vibr." not in ov
              and "lowest vibration found" not in ov, ov)

        # ============ the same printer as stored before this change
        await show_run(pg, OLDK)
        cards = await pg.evaluate(CARDS)
        for c in cards:
            ax = c["axis"]
            check("stored before %s: the column is still vibrations %%" % ax,
                  c["head"][4] == "vibrations %" and c["headTitle"] == "" and set(c["widths"]) == {8}, c["head"])
            check("stored before %s: the lines of that version" % ax,
                  "these percentages are not comparable" in c["text"] and c["scoreNote"] == ""
                  and not c["scoreFoot"] and "Kalico score" not in c["text"], c["text"][:300])
            clean("stored before %s" % ax, c["text"])
        check("stored before Y: the row it recommended then, one decimal",
              cards[1]["rows"][0]["shaper"] == "mzv" and cards[1]["rows"][0]["cells"][4:6] == ["3.5", "15.4"]
              and "MZV leaves 3.4 % vibration here" in cards[1]["rows"][0]["name"], cards[1]["rows"][0])
        check("stored before: Every shaper keeps its heading",
              cards[0]["every"][0][2] == "vibrations %", cards[0]["every"][0])
        await open_dialog(pg)
        d = await pg.evaluate(DLG, "Y")
        check("stored before: the dialog too", d["head"][4] == "vibrations %", d["head"])
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)
        await pg.screenshot(path=shot("kalico_stored_before"), full_page=True)

        # ============ stock Klipper: nothing of this shows
        await show_run(pg, STOCK)
        cards = await pg.evaluate(CARDS)
        for c in cards:
            ax = c["axis"]
            check("stock %s: vibrations %%, one decimal, as before" % ax,
                  c["head"] == ["", "Option", "Shaper", "Hz", "vibrations %", "left at main peak %",
                                "smoothing mm", "max accel"]
                  and c["rows"][0]["cells"][4:6] == ["0.6", "0.9"] and c["headTitle"] == "", c["rows"][0])
            check("stock %s: no word of a score" % ax,
                  "score" not in c["text"].lower() and "Kalico" not in c["text"] and not c["scoreFoot"]
                  and "the firmware's figure for the whole spectrum" in c["foot"]
                  and "Lower vibration and lower smoothing are both better" in c["text"], c["text"][:200])
            clean("stock %s" % ax, c["text"])
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(CARDS)
        check("stock: the group by acceleration keeps its name",
              "By acceleration: the lowest vibration that still allows it" in cards[0]["groups"], cards[0]["groups"])
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(600)
        await pg.screenshot(path=shot("stock"), full_page=True)

        # ============ a Kalico run beside a stock one ("compared with")
        await pg.evaluate("([a, b]) => { shSel.run = a; shSel.before = b; return renderShaper() }", [KAL, OLDK])
        await pg.wait_for_timeout(1200)
        cards = await pg.evaluate(CARDS)
        check("compare: the earlier result's row keeps one decimal",
              any("before (" in r[1] and r[4] == "0.0" for r in cards[0]["other"]), cards[0]["other"])

        # ============ light scheme
        lp = await b.new_page(viewport={"width": 1280, "height": 1000}, color_scheme="light")
        lp.on("pageerror", lambda e: errs.append(str(e)))
        await lp.goto(BASE + "/motioncal/")
        await lp.wait_for_timeout(2500)
        await show_run(lp, KAL)
        lc = await lp.evaluate(CARDS)
        check("light: the same headings and rows", [c["head"] for c in lc] == [HEAD, HEAD]
              and [[r["shaper"] for r in c["rows"]] for c in lc]
              == [["mzv", "smooth_ei"], ["smooth_mzv", "smooth_zvd_ei"]], [c["head"] for c in lc])
        check("light: no sideways scrolling on the tab", await lp.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"))
        await lp.screenshot(path=shot("kalico_light"), full_page=True)
        await lp.close()

        check("no page errors", not errs, errs[:3])
        await b.close()
    print("shaper_kalico: %s %s" % ("ALL PASS" if not FAILS else "FAIL", FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
