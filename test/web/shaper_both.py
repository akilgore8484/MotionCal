"""0.41.0, second round: one answer from two sensors on the Input shaper tab.

A run that recorded an axis with two sensors carries
`results.shaper.both[axis]`: every row the two sensors' results offer, worked
out on both recordings, with the worse of the two figures, chosen by the same
rule. It gets a card of its own straight after that axis' sensor cards, with
"Use…" on it, and the "Change the input shaper" dialog offers it for the
axis. See development notes 0.41.0, KALICO2.

The test writes four runs into its own copy of the mock printer's data:
  20270110-100003  Kalico bleeding edge, X and Y each with adxl345 and
                   beacon, shaped like the owner's run of 2026-12-19
  20270110-100002  stock Klipper, X with two sensors that disagree and no row
                   good enough on both; Y: the combined result failed
  20270110-100001  two sensors, as stored before this change (no `both`)
  20270110-100000  one sensor per axis, 0.41.0
and looks at the tab, the help, the dialog and what is sent.

  python3 test/web/shaper_both.py PORT DATA_DIR [screenshot folder]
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
    or tempfile.mkdtemp(prefix="mc-shaper-both-")
os.environ["MC_SHOTS"] = SHOTS
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shaper_041 as base       # noqa: E402
import shaper_kalico as kal     # noqa: E402

THEME = os.environ.get("MC_THEME") or "instrument"
BASE = "http://127.0.0.1:%s" % PORT
SRC = "20261218-090000"
KAL, DIS, OLD, ONE = ("20270110-100003", "20270110-100002", "20270110-100001", "20270110-100000")
FAILS = []
opt = base.opt
ZVD_NOTE = kal.ZVD_NOTE


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- the runs
def row(o, figs, peaks, src, own=()):
    o.update(figs=figs, at_peaks=peaks, own=list(own))
    o["from"] = list(src)
    return o


def both_common(b, axis, chips, sensors, damping, figure, fitted_by, accel):
    b.update(axis=axis, chip="both", chips=chips, damping=damping, design_damping=damping,
             figure=figure, fitted_by=fitted_by, printer_accel=accel, scv=5.0,
             sensors=[{"chip": c, "main_peak": f, "damping": z, "design_damping": z} for c, f, z in sensors],
             at_peak={"freq": None, "band_pct": 2.0, "damping": None, "design_damping": damping,
                      "judges": [{"chip": c, "freq": f, "damping": z} for c, f, z in sensors]},
             spread_hz=abs(sensors[0][1] - sensors[1][1]), agree_hz=2.4)
    b["recommended"] = dict(next(o for o in b["options"] if o["own"]) if any(o["own"] for o in b["options"])
                            else b["options"][0])
    b["shapers"] = [{k: o[k] for k in ("shaper", "freq", "vibrations_pct", "smoothing", "max_accel", "score",
                                       "at_peak_pct", "figs", "at_peaks", "from", "own")} for o in b["options"]]
    return b


def kalico_both(axis):
    if axis == "x":
        o = [row(opt(0, "recommended", "Recommended", "mzv", 68.4, 1.57, 0.0436, 13800, 4.1, role="recommended",
                     why="MZV leaves 4.1 % at the main peak and smooths least of the fits at 5 % or less.",
                     also=["MZV: its best score"]), [0.8, 1.57], [4.1, 3.6], ["adxl345", "beacon"]),
             row(opt(1, "recommended", "More robust", "smooth_zvd_ei", 72.4, 0.12, 0.0699, 8600, 0.0, role="robust",
                     why="Kalico's own choice: leaves 0.0 % at the main peak; more smoothing.", caution=ZVD_NOTE,
                     also=["Kalico's own pick from beacon", "SMOOTH_ZVD_EI: its best score"]),
                 [0.0, 0.12], [0.0, 0.0], ["beacon"], ["beacon"]),
             row(opt(2, "type", "SMOOTH_EI: its best score", "smooth_ei", 67.6, 0.55, 0.0521, 11500, 2.8),
                 [0.02, 0.55], [2.8, 2.4], ["adxl345"], ["adxl345"]),
             row(opt(3, "type", "SMOOTH_MZV: its best score", "smooth_mzv", 68.4, 1.26, 0.045, 13300, 3.7),
                 [0.56, 1.26], [3.7, 3.1], ["beacon"])]
        b = {"options": o, "recommend": {
            "id": "o0", "reaches_accel": False, "rule": "least_smoothing",
            "text": "MZV 68.4 Hz allows up to 13,800 mm/s² before its smoothing passes Kalico's guideline; your "
                    "max_accel is 20,000 mm/s². That only matters for moves that accelerate harder than 13,800 "
                    "mm/s². No MZV fit that reaches 20,000 mm/s² leaves 10 % or less at the main peak (the best "
                    "leaves 11.5 %), so none is offered.",
            "firmware_pick": {"shaper": "smooth_zvd_ei", "freq": 72.4, "who": "Kalico", "same": False,
                              "chips": ["beacon"]},
            "firmware_picks": [{"chip": "adxl345", "shaper": "smooth_ei", "freq": 67.6},
                               {"chip": "beacon", "shaper": "smooth_zvd_ei", "freq": 72.4}],
            "ladder": ["mzv", "ei"], "steps": [], "robust_id": "o1", "max_accel_id": None,
            "peak": {"freq": None, "left_pct": 4.1, "lot": False, "moved_from": None, "better": None, "text": ""}},
            "agree": True, "none_good": False, "notes": [],
            "snippet": "[input_shaper]\nshaper_type_x: mzv\nshaper_freq_x: 68.4\ndamping_ratio_x: 0.097"}
        return both_common(b, "x", ["adxl345", "beacon"], [("adxl345", 72.2, 0.0874), ("beacon", 71.9, 0.1058)],
                           0.0966, "score", "kalico-smooth", 20000.0)
    o = [row(opt(0, "recommended", "Recommended", "2hump_ei", 65.8, 16.63, 0.1303, 4600, 0.9, role="recommended",
                 why="SMOOTH_MZV is on the 5 % line (5.0 % at the main peak); 2HUMP_EI leaves 0.9 % there."),
             [0.85, 16.63], [0.6, 0.9], ["adxl345"]),
         row(opt(1, "recommended", "More robust", "smooth_zvd_ei", 45.0, 0.27, 0.181, 3300, 0.3, role="robust",
                 why="Kalico's own choice: leaves 0.3 % at the main peak; more smoothing.", caution=ZVD_NOTE,
                 also=["Kalico's own pick from adxl345", "SMOOTH_ZVD_EI: its best score"]),
             [0.27, 0.22], [0.3, 0.1], ["adxl345"], ["adxl345"]),
         row(opt(2, "type", "SMOOTH_MZV: its best score", "smooth_mzv", 42.0, 1.65, 0.1194, 5000, 5.0),
             [0.74, 1.65], [4.2, 5.0], ["adxl345"]),
         row(opt(3, "type", "SMOOTH_2HUMP_EI: its best score", "smooth_2hump_ei", 42.5, 0.54, 0.1377, 4400, 2.7),
             [0.54, 0.51], [2.4, 2.7], ["beacon"]),
         row(opt(4, "type", "SMOOTH_SI: its best score", "smooth_si", 41.3, 0.45, 0.1471, 4100, 3.3,
                 caution=base.SI_CAUTION), [0.45, 0.33], [2.9, 3.3], ["beacon"], ["beacon"]),
         row(opt(5, "type", "MZV: best that allows 20000 mm/s²", "mzv", 82.8, 10.41, 0.0311, 20100, 55.7,
                 target=20000.0), [10.41, 6.52], [55.7, None], [])]
    b = {"options": o, "recommend": {
        "id": "o0", "reaches_accel": False, "rule": "least_smoothing",
        "text": "2HUMP_EI 65.8 Hz allows up to 4,600 mm/s² before its smoothing passes Kalico's guideline; your "
                "max_accel is 20,000 mm/s². That only matters for moves that accelerate harder than 4,600 mm/s². "
                "No 2HUMP_EI fit that reaches 20,000 mm/s² leaves 10 % or less at the main peak (the best leaves "
                "55.5 %), so none is offered.",
        "firmware_pick": {"shaper": "smooth_zvd_ei", "freq": 45.0, "who": "Kalico", "same": False,
                          "chips": ["adxl345"]},
        "firmware_picks": [{"chip": "adxl345", "shaper": "smooth_zvd_ei", "freq": 45.0},
                           {"chip": "beacon", "shaper": "smooth_si", "freq": 41.3}],
        "ladder": ["smooth_mzv", "smooth_ei", "2hump_ei", "3hump_ei"], "steps": [], "robust_id": "o1",
        "max_accel_id": None,
        "peak": {"freq": None, "left_pct": 0.9, "lot": False, "moved_from": None, "better": None, "text": ""}},
        "agree": True, "none_good": False, "notes": [],
        "snippet": "[input_shaper]\nshaper_type_y: 2hump_ei\nshaper_freq_y: 65.8\ndamping_ratio_y: 0.066"}
    return both_common(b, "y", ["adxl345", "beacon"], [("adxl345", 43.6, 0.0621), ("beacon", 44.7, 0.0691)],
                       0.0656, "score", "kalico-smooth", 20000.0)


APART = ("The sensors put the main peak 7.7 Hz apart (adxl345 44.7 Hz, beacon 52.4 Hz), more than where the "
         "spectrum's steps fall can explain (2.3 Hz): they may not be seeing the same resonance. Every row here "
         "is judged at each sensor's own peak.")
NONE = ("No row is good enough on both sensors: the recommended one leaves 12.0 % on the recording where it "
        "does worse. Each sensor's own card shows what suits that sensor alone.")


def stock_both():
    o = [row(opt(0, "recommended", "Recommended", "ei", 57.2, 12.0, 0.1008, 5900, 5.4, role="recommended",
                 why="No recommended type gets under 5 % here (EI: 12.0 %); look for a mechanical cause."),
             [0.8, 12.0], [5.4, 3.5], ["adxl345"]),
         row(opt(1, "klipper", "Klipper's own pick from beacon", "mzv", 52.4, 6.52, 0.0748, 8000, 15.0),
             [6.52, 0.95], [15.0, 0.9], ["beacon"], ["beacon"]),
         row(opt(2, "type", "MZV: its best fit", "mzv", 45.0, 2.87, 0.1014, 5900, 10.9),
             [0.97, 2.87], [1.0, 10.9], ["adxl345"], ["adxl345"])]
    b = {"options": o, "recommend": {
        "id": "o0", "reaches_accel": True, "text": "",
        "firmware_pick": {"shaper": "mzv", "freq": 52.4, "who": "Klipper", "same": False, "chips": ["beacon"]},
        "firmware_picks": [{"chip": "adxl345", "shaper": "mzv", "freq": 45.0},
                           {"chip": "beacon", "shaper": "mzv", "freq": 52.4}],
        "ladder": ["mzv", "ei"], "steps": [], "robust_id": None, "max_accel_id": None,
        "peak": {"freq": None, "left_pct": 5.4, "lot": False, "moved_from": None, "better": None, "text": ""}},
        "agree": False, "none_good": True, "notes": [APART, NONE],
        "snippet": "[input_shaper]\nshaper_type_x: ei\nshaper_freq_x: 57.2\ndamping_ratio_x: 0.050"}
    return both_common(b, "x", ["adxl345", "beacon"], [("adxl345", 44.7, 0.05), ("beacon", 52.4, 0.05)],
                       0.05, "share", "klipper", 5000.0)


def sensors(res, fn):
    """Each stored axis test twice: once per sensor."""
    out = []
    for t in res["shaper"]["tests"]:
        for chip, scale in (("adxl345", 1.0), ("beacon", 0.7)):
            e = copy.deepcopy(t)
            fn(e, e["axis"])
            e["chip"] = chip
            e["psd"] = [v * scale for v in e["psd"]]
            out.append(e)
    res["shaper"]["tests"] = out


def write_runs():
    runs = os.path.join(DATA, "runs")
    src = os.path.join(runs, SRC)
    for rid in (KAL, DIS, OLD, ONE):
        dst = os.path.join(runs, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        meta = json.load(open(os.path.join(src, "meta.json")))
        res = copy.deepcopy(json.load(open(os.path.join(src, "results.json"))))
        meta["run_id"] = res["run_id"] = rid
        meta["tests"] = meta["done"] = ["shaper_x", "shaper_y"]
        res = {k: res[k] for k in ("run_id", "analyzed", "analysis_version", "shaper", "errors") if k in res}
        if rid == KAL:
            sensors(res, kal.kalico_axis)
            res["shaper"]["both"] = {"x": kalico_both("x"), "y": kalico_both("y")}
        elif rid == DIS:
            sensors(res, kal.stock_axis)
            res["shaper"]["both"] = {"x": stock_both()}
            res["shaper"]["both_errors"] = {"y": "boom"}
        elif rid == OLD:
            sensors(res, kal.kalico_axis)
        else:
            for t in res["shaper"]["tests"]:
                kal.stock_axis(t, t["axis"])
        json.dump(meta, open(os.path.join(dst, "meta.json"), "w"))
        json.dump(res, open(os.path.join(dst, "results.json"), "w"))


# ---------------------------------------------------------------- the page
ORDER = """() => [...document.querySelectorAll('#t-shaper .card')].filter(c => c.querySelector('h2'))
  .map(c => c.querySelector('h2').innerText.replace(/\\s*ⓘ\\s*/g, '').trim())"""
BOTH = """() => [...document.querySelectorAll('#t-shaper .card[data-shboth]')].map(c => {
  const tb = c.querySelector('table');
  const width = tr => [...tr.children].reduce((n, td) => n + (+td.getAttribute('colspan') || 1), 0);
  const det = c.querySelector('details[data-shbothall] table');
  return {axis: c.dataset.shboth, help: c.dataset.help,
    title: c.querySelector('h2').innerText.replace(/\\s*ⓘ\\s*/g, '').trim(),
    intro: (c.querySelector('[data-shbothintro]') || {}).innerText || '',
    notes: [...c.querySelectorAll('[data-shbothnote]')].map(n => n.innerText),
    head: [...tb.querySelectorAll('tr')[0].children].map(th => th.innerText.trim()),
    widths: [...tb.querySelectorAll('tr')].map(width),
    rows: [...c.querySelectorAll('tr[data-o]')].map(tr => ({id: tr.dataset.o,
        sel: tr.children[0].innerText.trim() === '●', name: tr.children[1].innerText.trim(),
        from: (tr.querySelector('[data-shfrom]') || {}).innerText || '',
        own: (tr.querySelector('[data-shown]') || {}).innerText || '',
        cau: (tr.querySelector('.shcau') || {}).innerText || '',
        cells: [...tr.children].map(td => td.innerText.trim())})),
    groups: [...tb.querySelectorAll('tr:not([data-o]) td[colspan]')].map(n => n.innerText.trim()),
    now: [...(tb.querySelector('tr[data-shnowrow]') || {children: []}).children].map(td => td.innerText.trim()),
    rectext: (c.querySelector('[data-shrectext]') || {}).innerText || '',
    fw: (c.querySelector('[data-shfw]') || {}).innerText || '',
    foot: (c.querySelector('[data-shbothfoot]') || {}).innerText || '',
    peaks: (c.querySelector('[data-shbothpeaks]') || {}).innerText || '',
    legend: [...c.querySelectorAll('.legend span')].map(s => s.innerText.trim()),
    marks: [...c.querySelectorAll('svg text')].map(t => t.textContent).filter(s => / Hz$/.test(s)),
    paths: c.querySelectorAll('svg path').length,
    every: det ? [...det.querySelectorAll('tr')].map(tr => [...tr.children].map(td => td.textContent.trim())) : [],
    snippet: (c.querySelector('pre') || {}).innerText || '',
    use: !!c.querySelector('button[data-shbothuse]'),
    text: c.innerText}})"""
DLGX = """ax => { const L = document.querySelector('[data-shlist="' + ax + '"] table');
  const sec = L.closest('.shax');
  return {src: (sec.querySelector('[data-shbothsrc]') || {}).innerText || '',
    head: [...L.querySelectorAll('tr')[0].children].map(th => th.innerText.trim()),
    rows: [...L.querySelectorAll('tr[data-shrow]')].map(tr => ({id: tr.dataset.shrow.split('|')[1],
      sel: tr.classList.contains('sel'), hidden: tr.classList.contains('shhide'),
      from: (tr.querySelector('[data-shfrom]') || {}).innerText || '',
      cells: [...tr.children].map(td => td.innerText.trim())}))}}"""
BAD = base.BAD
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

        # ============ two sensors on each axis (Kalico bleeding edge)
        await show_run(pg, KAL)
        order = await pg.evaluate(ORDER)
        check("each axis' card for both sensors comes straight after its two sensor cards",
              order == ["X axis · adxl345", "X axis · beacon", "X axis · both sensors (adxl345 + beacon)",
                        "Y axis · adxl345", "Y axis · beacon", "Y axis · both sensors (adxl345 + beacon)"], order)
        cards = await pg.evaluate(BOTH)
        check("two cards for both sensors", [c["axis"] for c in cards] == ["x", "y"], [c["axis"] for c in cards])
        x, y = cards
        for c in cards:
            ax = c["axis"].upper()
            check("both %s: says what the card is" % ax,
                  "One answer for the %s axis from the two sensors above" % ax in c["intro"]
                  and "its figures are the worse of the sensors'" in c["intro"]
                  and "same rule as on a sensor's own card" in c["intro"], c["intro"])
            check("both %s: the same columns as a sensor's card" % ax,
                  c["head"] == ["", "Option", "Shaper", "Hz", "Kalico score", "left at main peak %",
                                "smoothing mm", "max accel"] and set(c["widths"]) == {8}, (c["head"], c["widths"]))
            want = "adxl345 72.2 · beacon 71.9 Hz" if ax == "X" else "adxl345 43.6 · beacon 44.7 Hz"
            check("both %s: the chart shows both sensors, and their main peaks under one label" % ax,
                  c["legend"] == ["adxl345", "beacon"] and c["paths"] == 2
                  and [m for m in c["marks"] if "adxl345" in m or "beacon" in m] == [want],
                  (c["legend"], c["marks"], c["paths"]))
            check("both %s: no notes when the sensors agree and a row is good on both" % ax, c["notes"] == [], c["notes"])
            check("both %s: the footnote says the figures are the worse of the two" % ax,
                  "Every figure is the worse of the sensors'" in c["foot"]
                  and "“Kalico score” is Kalico's own figure for comparing shapers" in c["foot"]
                  and "“max accel” is the lower of the two" in c["foot"], c["foot"])
            check("both %s: it has Use… and its own help" % ax, c["use"] and c["help"] == "sh_both")
            check("both %s: nothing calls the score vibration" % ax,
                  not any(w in c["text"] for w in kal.WRONG), [w for w in kal.WRONG if w in c["text"]])
            clean("both %s" % ax, c["text"])
        check("both X: recommended and more robust, with where each fit comes from",
              [r["cells"][2:6] for r in x["rows"]] == [["MZV", "68.4", "1.57", "4.1"],
                                                       ["SMOOTH_ZVD_EI", "72.4", "0.12", "0.0"]]
              and x["rows"][0]["sel"] and x["rows"][0]["from"] == "fit of the adxl345 and beacon recording"
              and x["rows"][1]["from"] == "fit of the beacon recording"
              and x["rows"][1]["own"] == "Kalico's own pick on beacon" and x["rows"][1]["cau"] == ZVD_NOTE,
              x["rows"])
        check("both Y: the recommended row and its sentence",
              y["rows"][0]["cells"][2:8] == ["2HUMP_EI", "65.8", "16.63", "0.9", "0.130", "4600"]
              and "SMOOTH_MZV is on the 5 % line (5.0 % at the main peak); 2HUMP_EI leaves 0.9 % there."
              in y["rows"][0]["name"], y["rows"][0])
        check("both: the sensors' own picks are named", "Kalico's own picks: adxl345 SMOOTH_ZVD_EI 45.0 Hz"
              in y["fw"] and "beacon SMOOTH_SI 41.3 Hz" in y["fw"], y["fw"])
        check("both Y: the line about max_accel is there", "so none is offered" in y["rectext"], y["rectext"])
        check("both Y: the peaks, how far apart, and the one damping",
              "adxl345 43.6 Hz (damping 0.062)" in y["peaks"] and "beacon 44.7 Hz (damping 0.069)" in y["peaks"]
              and "1.1 Hz apart, within what the steps of the spectrum explain (2.4 Hz)" in y["peaks"]
              and "built with damping 0.066, the mean of the sensors'" in y["peaks"], y["peaks"])
        check("both Y: the config lines carry the one damping",
              "shaper_type_y: 2hump_ei" in y["snippet"] and "shaper_freq_y: 65.8" in y["snippet"]
              and "damping_ratio_y: 0.066" in y["snippet"], y["snippet"])
        check("both Y: every row on each sensor, side by side",
              y["every"][0] == ["Shaper", "Hz", "Kalico score · adxl345", "Kalico score · beacon",
                                "left at main peak % · adxl345", "left at main peak % · beacon",
                                "smoothing mm", "max accel", "fit of"]
              and y["every"][1] == ["2HUMP_EI", "65.8", "0.85", "16.63", "0.6", "0.9", "0.130", "4600", "adxl345"]
              and y["every"][-1][4:6] == ["55.7", "–"] and y["every"][-1][-1] == "–"
              and len(y["every"]) == 7, y["every"])
        check("both: the row in use now is there", bool(x["now"]) and x["now"][1].startswith("In use now"), x["now"])
        await pg.screenshot(path=shot("both_simple"), full_page=True)

        # ---- another row: its config lines; the full list
        await pg.click('#t-shaper .card[data-shboth="y"] tr[data-o="o1"]')
        await pg.wait_for_timeout(400)
        y = (await pg.evaluate(BOTH))[1]
        check("both Y: a click on a row gives that row's config lines",
              y["rows"][1]["sel"] and "shaper_type_y: smooth_zvd_ei" in y["snippet"]
              and "smoother_freq_y: 45.0" in y["snippet"], y["snippet"])
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        y = (await pg.evaluate(BOTH))[1]
        check("both Y: Show all shapers lists every row, eight columns wide",
              len(y["rows"]) == 6 and set(y["widths"]) == {8} and "By shaper type" in y["groups"], y["widths"])
        check("both Y: a row that is good on one sensor only shows the worse figure",
              any(r["cells"][2:6] == ["SMOOTH_MZV", "42.0", "1.65", "5.0"] for r in y["rows"]),
              [r["cells"] for r in y["rows"]])
        await pg.screenshot(path=shot("both_all"), full_page=True)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(700)

        # ---- the help
        await pg.evaluate("() => document.querySelector('#t-shaper .card[data-shboth] .hbtn[data-hkey=sh_both]').click()")
        await pg.wait_for_timeout(400)
        help_text = await pg.evaluate(
            "() => (document.querySelector('.helpbox[data-helpbox=sh_both]') || {}).innerText || ''")
        for want in ("What this card is.", "the two need not agree", "shows the worse of the two results",
                     "Nothing is fitted anew and no third spectrum is made",
                     "the same rule as on a sensor's own card", "the mean of the sensors' dampings",
                     "about 2.3 Hz; MotionCal's own choice", "What it cannot tell.", "No sensor is the nozzle",
                     "opens it with that sensor's rows",
                     "What is sent is what the dialog shows"):
            check("help: says “%s”" % want, want in help_text, help_text[:200])
        await pg.evaluate("() => document.querySelector('#t-shaper .card[data-shboth] .hbtn[data-hkey=sh_both]').click()")

        # ---- Use…: the dialog offers this result for the axis
        await pg.click('#t-shaper .card[data-shboth="y"] button[data-shbothuse]')
        await pg.wait_for_selector("#shDlg[open]")
        await pg.wait_for_timeout(500)
        for ax in ("X", "Y"):
            d = await pg.evaluate(DLGX, ax)
            check("dialog %s: says it is judged on both sensors" % ax,
                  d["src"].startswith("judged on both sensors (adxl345 + beacon), damping 0."), d["src"])
            check("dialog %s: the column is Kalico score" % ax, d["head"][4] == "Kalico score", d["head"])
        dy = await pg.evaluate(DLGX, "Y")
        check("dialog Y: the rows are this card's rows, the row chosen on the card selected",
              [r["cells"][2:4] for r in dy["rows"]][:2] == [["2HUMP_EI", "65.8"], ["SMOOTH_ZVD_EI", "45.0"]]
              and [r["id"] for r in dy["rows"] if r["sel"]] == ["o1"]
              and dy["rows"][0]["from"] == "fit of the adxl345 recording", dy["rows"][:2])
        await pg.click('#shRows tr[data-shrow="Y|o0"]')
        await pg.wait_for_timeout(300)
        will = await pg.locator("#shWill").inner_text()
        check("dialog: what will be sent is the answer for both sensors, with the one damping",
              "X: MZV 68.4 Hz (damping 0.097)" in will and "Y: 2HUMP_EI 65.8 Hz (damping 0.066)" in will, will)
        await pg.locator("#shDlg").screenshot(path=shot("both_dialog"))
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("dialog: Use now sends it",
              len(ap) > n0 and "X_TYPE=mzv" in ap[-1] and "X_FREQ=68.4" in ap[-1] and "X_DAMPING=0.097" in ap[-1]
              and "Y_TYPE=2hump_ei" in ap[-1] and "Y_FREQ=65.8" in ap[-1] and "Y_DAMPING=0.066" in ap[-1], ap[-1:])
        if await pg.locator("#shDlg[open]").count():
            await pg.click("#shNo")
        await pg.wait_for_timeout(1500)
        cards = await pg.evaluate(BOTH)
        check("both X: the row in use now shows the worse figures of that row",
              cards[0]["now"][2:6] == ["MZV", "68.4", "1.57", "4.1"], cards[0]["now"])
        # the button at the top of the tab opens the same
        await open_dialog(pg)
        d = await pg.evaluate(DLGX, "X")
        check("the button at the top offers the same result", d["src"].startswith("judged on both sensors"), d["src"])
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ============ sensors that disagree, no row good on both, and a failed axis (stock Klipper)
        await show_run(pg, DIS)
        order = await pg.evaluate(ORDER)
        check("disagree: one card for both sensors, after X's sensor cards",
              order == ["X axis · adxl345", "X axis · beacon", "X axis · both sensors (adxl345 + beacon)",
                        "Y axis · adxl345", "Y axis · beacon"], order)
        cards = await pg.evaluate(BOTH)
        x = cards[0]
        check("disagree: both plain sentences are on the card", x["notes"] == [APART, NONE], x["notes"])
        check("disagree: stock Klipper's column and words",
              x["head"][4] == "vibrations %" and x["rows"][0]["cells"][2:6] == ["EI", "57.2", "12.0", "5.4"]
              and "“vibrations” is the firmware's figure for the whole spectrum of a recording" in x["foot"]
              and "score" not in x["text"].lower(), (x["head"], x["rows"][0], x["foot"]))
        check("disagree: the peaks line does not claim agreement",
              "7.7 Hz apart." in x["peaks"] and "within what" not in x["peaks"], x["peaks"])
        check("disagree: Klipper's own picks are named",
              "Klipper's own picks: adxl345 MZV 45.0 Hz · beacon MZV 52.4 Hz" in x["fw"], x["fw"])
        err = await pg.evaluate("() => [...document.querySelectorAll('#t-shaper [data-shbotherr]')].map(n => n.innerText)")
        check("failed axis: one plain line, and the sensor cards are there",
              len(err) == 1 and err[0].startswith("Y: no result for both sensors together (boom).")
              and "The sensor cards above are complete." in err[0], err)
        clean("disagree X", x["text"])
        await pg.screenshot(path=shot("both_disagree"), full_page=True)
        await open_dialog(pg)
        dx, dy = await pg.evaluate(DLGX, "X"), await pg.evaluate(DLGX, "Y")
        check("failed axis: the dialog offers the answer for both on X and a sensor's own result on Y",
              dx["src"].startswith("judged on both sensors") and dy["src"].startswith("judged on the adxl345's recording alone")
              and dx["rows"][0]["cells"][2:4] == ["EI", "57.2"], (dx["src"], dy["src"]))
        notes = await pg.locator("#shDlg").inner_text()
        check("dialog: nothing empty or broken", not any(w in notes for w in BAD), [w for w in BAD if w in notes])
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ============ two sensors as stored before this change: as it was
        await show_run(pg, OLD)
        order = await pg.evaluate(ORDER)
        check("stored before: the four sensor cards and nothing else",
              order == ["X axis · adxl345", "X axis · beacon", "Y axis · adxl345", "Y axis · beacon"], order)
        check("stored before: no card for both sensors", await pg.evaluate(BOTH) == [])
        await open_dialog(pg)
        d = await pg.evaluate(DLGX, "X")
        check("stored before: the dialog starts on the first sensor's result, as it did, and says so",
              d["src"].startswith("judged on the adxl345's recording alone") and d["rows"][0]["cells"][2:4] == ["MZV", "68.4"] and d["rows"][0]["from"] == "", d["rows"][0])
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ============ one sensor per axis: nothing changes
        await show_run(pg, ONE)
        order = await pg.evaluate(ORDER)
        check("one sensor: two cards, none for both sensors",
              order == ["X axis · adxl345", "Y axis · adxl345"] and await pg.evaluate(BOTH) == [], order)
        await open_dialog(pg)
        d = await pg.evaluate(DLGX, "X")
        check("one sensor: the dialog is as it was", d["src"] == "" and d["head"][4] == "vibrations %", d["head"])
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ============ light scheme
        lp = await b.new_page(viewport={"width": 1280, "height": 1000}, color_scheme="light")
        lp.on("pageerror", lambda e: errs.append(str(e)))
        await lp.goto(BASE + "/motioncal/")
        await lp.wait_for_timeout(2500)
        await show_run(lp, KAL)
        lc = await lp.evaluate(BOTH)
        check("light: the same cards and rows", [c["title"] for c in lc]
              == ["X axis · both sensors (adxl345 + beacon)", "Y axis · both sensors (adxl345 + beacon)"]
              and [[r["cells"][2] for r in c["rows"]] for c in lc]
              == [["MZV", "SMOOTH_ZVD_EI"], ["2HUMP_EI", "SMOOTH_ZVD_EI"]], [c["title"] for c in lc])
        check("light: no sideways scrolling on the tab", await lp.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"))
        await lp.screenshot(path=shot("both_light"), full_page=True)
        await lp.close()

        check("no page errors", not errs, errs[:3])
        await b.close()
    print("shaper_both: %s %s" % ("ALL PASS" if not FAILS else "FAIL", FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
