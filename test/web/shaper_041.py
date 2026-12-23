"""0.41.0: the Input shaper tab with the main-peak column, the corrected
damping, peaks the sweep never passed through, and results from before all
that.

A shaper result of 0.41.0 carries, per axis test: `at_peak` and per row
`at_peak_pct` (what the shaper leaves at the main peak), `damping_raw` and
`damping_detail` (the damping with the spectrum's own line width taken out,
or "too narrow to measure well"), `above_sweep` / `at_sweep_end` on peaks,
and `recommend.peak` (a row passed over for the main peak, or a line when
the recommended row leaves a lot there). See development notes 0.41.0, SHAPER.

The test writes four runs into its own copy of the mock printer's data:
  20270108-100000  0.41.0. X: plain case. Y: shaped like the real Kalico
                   recording of 2026-12-19 (SMOOTH_MZV passed over for
                   SMOOTH_2HUMP_EI; a bump where the sweep stops; peaks
                   above it)
  20270108-100001  0.41.0. X: the recommended row leaves a lot at the main
                   peak and a line says which row does better. Y: a peak too
                   narrow to measure, and one row without a figure
  20270108-100002  as 0.40.3 stored it (a recommendation, none of the new
                   fields)
  20270108-100003  as stored before 0.40.2 (no recommendation at all)
and looks at the tab, the "Change the input shaper" dialog and what is sent.

  python3 test/web/shaper_041.py PORT DATA_DIR [screenshot folder]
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
    or tempfile.mkdtemp(prefix="mc-shaper-041-")
THEME = os.environ.get("MC_THEME") or "instrument"
BASE = "http://127.0.0.1:%s" % PORT
SRC = "20261218-090000"
NEW, LOT, OLD, OLDER = ("20270108-100000", "20270108-100001", "20270108-100002",
                        "20270108-100003")
SI_CAUTION = ("Not recommended: Kalico's documentation says documentation and use "
              "cases for SMOOTH_SI are currently limited.")
FAILS = []


def get(path):
    return json.load(urllib.request.urlopen(BASE + path))


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


# ---------------------------------------------------------------- the runs
def opt(i, group, label, shaper, freq, vib, smooth, accel, peak, resp=None, **kw):
    o = {"id": "o%d" % i, "group": group, "label": label, "also": [], "shaper": shaper,
         "freq": freq, "vibrations_pct": vib, "smoothing": smooth, "max_accel": accel,
         "score": vib + 10 * smooth, "target": None, "meets": True, "why": None, "caution": None,
         "tier": "main" if group == "recommended" else "all", "role": None,
         "at_peak_pct": peak, "response": resp}
    o.update(kw)
    return o


def common(t, peak_hz, damping, raw, resolved=True):
    t["at_peak"] = {"freq": peak_hz, "band_pct": 2.0, "damping": damping, "design_damping": damping}
    t["main_peak"] = peak_hz
    t["damping"] = t["design_damping"] = damping
    t["damping_raw"] = raw
    t["damping_detail"] = {"zeta": damping, "raw": raw, "resolved": resolved, "method": "model",
                           "window_hz": 2.16, "width_hz": 2 * raw * peak_hz, "peak_hz": peak_hz}
    t["shapers"] = [{k: o[k] for k in ("shaper", "freq", "vibrations_pct", "smoothing", "max_accel",
                                       "score", "at_peak_pct")} for o in t["options"]]
    t.pop("recommended_response", None)


def new_axis(t, axis):
    old = [o.get("response") for o in t["options"]]
    r = lambda k: old[k % len(old)]
    if axis == "x":
        t["options"] = [
            opt(0, "recommended", "Recommended", "mzv", 66.0, 0.61, 0.0539, 12700, 0.9, r(5), role="recommended",
                why="MZV leaves 0.6 % vibration here and rounds corners least."),
            opt(1, "recommended", "More robust", "ei", 82.8, 0.36, 0.0541, 12500, 3.6, r(0), role="robust",
                why="EI: more forgiving if the resonance shifts.",
                also=["Lowest vibration (Klipper's choice)"]),
            opt(2, "accel", "Best that allows 15000 mm/s²", "mzv", 71.8, 2.4, 0.047, 15100, 7.4, r(2),
                target=15000.0),
            opt(3, "type", "ZV: its best fit", "zv", 66.0, 3.9, 0.049, 16800, 1.5, r(4),
                caution="Not recommended: ZV is a narrow shaper. It mainly cancels the one main "
                        "resonance and is sensitive to the frequency being a little off.")]
        t["recommend"] = {"id": "o0", "reaches_accel": True, "text": "",
                          "firmware_pick": {"shaper": "ei", "freq": 82.8, "who": "Klipper", "same": False},
                          "ladder": ["mzv", "ei"], "steps": [], "robust_id": "o1", "max_accel_id": None,
                          "peak": {"freq": 66.23, "left_pct": 0.9, "lot": False, "moved_from": None,
                                   "better": None, "text": ""}}
        t["recommended"] = dict(t["options"][1])
        t["printer_accel"] = 12000.0
        t["current"] = {"shaper": "mzv", "freq": 65.8, "damping": None, "vibrations_pct": 0.6,
                        "smoothing": 0.0543, "max_accel": 12600, "at_peak_pct": 1.0, "response": r(5)}
        t["peaks"] = [{"freq": 66.23, "psd": 4.9e4, "rel": 1.0, "significant": True,
                       "above_sweep": False, "at_sweep_end": False}]
        common(t, 66.23, 0.0543, 0.0599)
    else:
        t["options"] = [
            opt(0, "recommended", "Recommended", "smooth_2hump_ei", 42.5, 0.51, 0.1377, 4400, 2.7, r(1),
                role="recommended",
                why="SMOOTH_MZV leaves 10.8 % at the main peak; SMOOTH_2HUMP_EI leaves 2.7 % with less smoothing."),
            opt(1, "recommended", "More robust", "3hump_ei", 114.4, 2.37, 0.0681, 8800, 21.6, r(2),
                role="robust",
                why="3HUMP_EI is the next type in the list, but this fit leaves 21.6 % at the main peak."),
            opt(2, "recommended", "Reaches your max_accel", "smooth_2hump_ei", 91.1, 4.74, 0.0314, 20000, 51.8,
                r(3), role="max_accel", target=20000.0,
                why="SMOOTH_2HUMP_EI set higher: reaches 20,000 mm/s², leaves 4.7 % (51.8 % at the main peak)."),
            opt(3, "klipper", "Lowest vibration (Kalico's choice)", "smooth_si", 41.3, 0.33, 0.1474, 4100, 3.3,
                r(4), caution=SI_CAUTION),
            opt(4, "type", "SMOOTH_MZV: its lowest vibration", "smooth_mzv", 32.0, 0.51, 0.2057, 2900, 10.8, r(5)),
            opt(5, "type", "MZV: best that allows 20000 mm/s²", "mzv", 91.2, 5.2, 0.026, 24400, 59.7, r(0),
                target=20000.0)]
        t["recommend"] = {
            "id": "o0", "reaches_accel": False,
            "text": "SMOOTH_2HUMP_EI 42.5 Hz allows up to 4,400 mm/s² before its smoothing passes Kalico's "
                    "guideline; your max_accel is 20,000 mm/s². That only matters for moves that "
                    "accelerate harder than 4,400 mm/s².",
            "firmware_pick": {"shaper": "smooth_si", "freq": 41.3, "who": "Kalico", "same": False},
            "ladder": ["smooth_mzv", "smooth_ei", "smooth_2hump_ei", "3hump_ei"],
            "steps": [{"from": "smooth_mzv", "to": "smooth_2hump_ei",
                       "why": "SMOOTH_MZV 32.0 Hz leaves 10.8 % at the main peak (44.7 Hz)"}],
            "robust_id": "o1", "max_accel_id": "o2",
            "peak": {"freq": 44.74, "left_pct": 2.7, "lot": False, "better": None, "text": "",
                     "moved_from": {"shaper": "smooth_mzv", "freq": 32.0, "at_peak_pct": 10.8,
                                    "smoothing": 0.2057}}}
        t["recommended"] = dict(t["options"][3])
        t["printer_accel"] = 20000.0
        t["fitted_by"] = "kalico-smooth"
        t["peaks"] = [
            {"freq": 44.74, "psd": 3.0e4, "rel": 1.0, "significant": True, "above_sweep": False,
             "at_sweep_end": False},
            {"freq": 103.9, "psd": 6.0e3, "rel": 0.2, "significant": True, "above_sweep": False,
             "at_sweep_end": False},
            {"freq": 134.2, "psd": 2.3e4, "rel": 0.77, "significant": True, "above_sweep": False,
             "at_sweep_end": True},
            {"freq": 186.9, "psd": 2.7e3, "rel": 0.09, "significant": False, "above_sweep": True,
             "at_sweep_end": False}]
        t["warnings"] = ["the response is still high where the sweep stops (135 Hz, 77 % of the main "
                         "peak) and may still be rising: the bump there is not a resonance measured at "
                         "that frequency. Run the test with a higher top frequency to see where it peaks"]
        common(t, 44.74, 0.0691, 0.083)


def lot_axis(t, axis):
    new_axis(t, "x")
    if axis == "x":
        o = t["options"]
        o[0].update(shaper="mzv", freq=51.6, vibrations_pct=3.45, smoothing=0.077, max_accel=7800,
                    at_peak_pct=15.4, why="MZV leaves 3.4 % vibration here and rounds corners least.")
        o[2].update(group="type", label="2HUMP_EI: its lowest vibration", shaper="2hump_ei", freq=65.8,
                    vibrations_pct=0.83, smoothing=0.1302, max_accel=4600, at_peak_pct=0.7, target=None)
        t["recommend"]["peak"] = {
            "freq": 43.6, "left_pct": 15.4, "lot": True, "moved_from": None,
            "better": {"id": "o2", "shaper": "2hump_ei", "freq": 65.8, "at_peak_pct": 0.7,
                       "smoothing": 0.1302, "more_smoothing": True},
            "text": "MZV 51.6 Hz leaves 15.4 % at the main peak (43.6 Hz). The rows that leave half of "
                    "that or less all smooth more; the one that leaves least is 2HUMP_EI 65.8 Hz "
                    "(0.7 %, smoothing 0.130 mm against 0.077)."}
        t["current"] = None
        common(t, 43.6, 0.0621, 0.074)
    else:
        t["options"][2]["at_peak_pct"] = None           # a shaper whose definition could not be read
        t["current"] = None
        common(t, 45.0, 0.0368, 0.0368, resolved=False)
        t["damping_detail"]["zeta"] = 0.0368


def old_axis(t, axis):
    """As 0.40.3 stored it: a recommendation, none of the 0.41.0 fields."""
    new_axis(t, axis)
    for k in ("at_peak", "main_peak", "damping_raw", "damping_detail"):
        t.pop(k, None)
    t["recommend"].pop("peak")
    for o in t["options"] + t["shapers"] + [t["recommended"]] + ([t["current"]] if t.get("current") else []):
        o.pop("at_peak_pct", None)
    for p in t["peaks"]:
        p.pop("above_sweep")
        p.pop("at_sweep_end")
    t["warnings"] = []
    t["damping"] = t["design_damping"] = 0.0599 if axis == "x" else 0.083


def older_axis(t, axis):
    """Before 0.40.2: exactly what the mock printer's stored run holds."""


def write_runs():
    runs = os.path.join(DATA, "runs")
    src = os.path.join(runs, SRC)
    for rid, fn in ((NEW, new_axis), (LOT, lot_axis), (OLD, old_axis), (OLDER, older_axis)):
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
CARDS = """() => [...document.querySelectorAll('#t-shaper .card')].filter(c => c.querySelector('tr[data-o]')).map(c => {
  const tb = c.querySelector('table');
  const width = tr => [...tr.children].reduce((n, td) => n + (+td.getAttribute('colspan') || 1), 0);
  const head = [...tb.querySelectorAll('tr')[0].children].map(th => th.innerText.trim());
  return {axis: c.querySelector('h2').innerText.trim()[0], head,
    widths: [...tb.querySelectorAll('tr')].map(width),
    rows: [...c.querySelectorAll('tr[data-o]')].map(tr => ({id: tr.dataset.o,
        sel: tr.children[0].innerText.trim() === '●', name: tr.children[1].innerText.trim(),
        shaper: tr.children[2].innerText.trim().toLowerCase(),
        pk: tr.querySelector('td[data-shpk]') ? tr.querySelector('td[data-shpk]').innerText.trim() : null,
        cells: [...tr.children].map(td => td.innerText.trim())})),
    other: [...tb.querySelectorAll('tr:not([data-o])')].map(tr => [...tr.children].map(td => td.innerText.trim())),
    damp: (c.querySelector('[data-shdampline]') || {}).innerText || '',
    dampKind: (c.querySelector('[data-shdamp]') || {dataset: {}}).dataset.shdamp || '',
    foot: (c.querySelector('[data-shpkfoot]') || {}).innerText || '',
    note: (c.querySelector('[data-shpeaknote]') || {}).innerText || '',
    warns: [...c.querySelectorAll('p.warn')].map(p => p.innerText),
    marks: [...c.querySelectorAll('svg text')].map(t => t.textContent).filter(s => / Hz$/.test(s)),
    every: [...(c.querySelector('details table') || {querySelectorAll: () => []}).querySelectorAll('tr')]
        .map(tr => [...tr.children].map(td => td.textContent.trim())),
    snippet: c.querySelector('pre').innerText, text: c.innerText}})"""
DLG = """ax => { const L = document.querySelector('[data-shlist="' + ax + '"] table');
  const width = tr => [...tr.children].reduce((n, td) => n + (+td.getAttribute('colspan') || 1), 0);
  return {head: [...L.querySelectorAll('tr')[0].children].map(th => th.innerText.trim()),
    widths: [...L.querySelectorAll('tr')].map(width),
    rows: [...L.querySelectorAll('tr[data-shrow]')].map(tr => ({id: tr.dataset.shrow.split('|')[1],
      sel: tr.classList.contains('sel'),
      pk: tr.querySelector('td[data-shpk]') ? tr.querySelector('td[data-shpk]').innerText.trim() : null}))}}"""
BAD = ("undefined", "NaN", "null", "[object")


async def show_run(pg, rid):
    await pg.click("nav button[data-tab=shaper]")
    await pg.wait_for_timeout(500)
    await pg.evaluate("rid => { shSel.run = rid; shSel.before = ''; return renderShaper() }", rid)
    await pg.wait_for_timeout(900)


async def open_dialog(pg):
    await pg.click("text=Change the input shaper…")
    await pg.wait_for_selector("#shDlg[open]")
    await pg.wait_for_timeout(400)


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

        # ============ a 0.41.0 result: the short list
        await show_run(pg, NEW)
        cards = await pg.evaluate(CARDS)
        check("new: both axes have a card", [c["axis"] for c in cards] == ["X", "Y"], [c["axis"] for c in cards])
        x, y = cards
        for c in cards:
            ax = c["axis"]
            check("new %s: the column sits after vibrations" % ax,
                  c["head"] == ["", "Option", "Shaper", "Hz", "vibrations %", "left at main peak %",
                                "smoothing mm", "max accel"], c["head"])
            check("new %s: every row of the table is eight columns wide" % ax,
                  set(c["widths"]) == {8}, c["widths"])
            check("new %s: every option row has its figure" % ax,
                  all(r["pk"] not in (None, "") for r in c["rows"]), [r["pk"] for r in c["rows"]])
            check("new %s: the footnote says what the two columns are" % ax,
                  "the firmware's figure for the whole spectrum" in c["foot"]
                  and ("66.2 Hz" if ax == "X" else "44.7 Hz") in c["foot"], c["foot"])
            clean("new %s" % ax, c["text"])
        check("new X: the figures are the rows' own", [r["pk"] for r in x["rows"]] == ["0.9", "3.6"], x["rows"])
        check("new X: the setting when measured has its figure too",
              any(r[1] == "Setting when this was measured" and r[5] == "1.0" for r in x["other"]), x["other"])
        check("new X: damping is the corrected one, with the plain one beside it",
              x["dampKind"] == "corrected" and "Damping 0.054" in x["damp"]
              and "read straight off the spectrum: 0.060" in x["damp"], x["damp"])
        check("new X: the config lines carry the corrected damping",
              "damping_ratio_x: 0.054" in x["snippet"], x["snippet"])
        check("new Y: the row that gave way is named on the recommended row",
              y["rows"][0]["shaper"] == "smooth_2hump_ei" and y["rows"][0]["sel"]
              and "SMOOTH_MZV leaves 10.8 % at the main peak" in y["rows"][0]["name"], y["rows"][0])
        check("new Y: the max_accel row shows what it leaves at the main peak",
              y["rows"][2]["pk"] == "51.8" and "(51.8 % at the main peak)" in y["rows"][2]["name"], y["rows"][2])
        check("new Y: the next type's row says when it leaves a lot at the main peak",
              y["rows"][1]["pk"] == "21.6" and "this fit leaves 21.6 % at the main peak" in y["rows"][1]["name"],
              y["rows"][1])
        check("new Y: no line under the table when the recommended row is fine there", y["note"] == "", y["note"])
        check("new Y: peaks the sweep did not pass through are named as such",
              "134 Hz (at the end of the swept range, may still be rising)" in y["damp"]
              and "187 Hz (above the swept range, not shaken)" in y["damp"]
              and "104 Hz," in y["damp"], y["damp"])
        check("new Y: only peaks inside the sweep get a marker",
              sorted(y["marks"]) == ["104 Hz", "44.7 Hz"], y["marks"])
        check("new Y: the warning about the end of the sweep is shown",
              any("still high where the sweep stops (135 Hz" in w for w in y["warns"]), y["warns"])
        check("new Y: the config lines carry the corrected damping",
              "damping_ratio_y: 0.069" in y["snippet"] and "smoother_freq_y: 42.5" in y["snippet"], y["snippet"])
        check("new: Every shaper has the column",
              all(c["every"] and c["every"][0][3] == "left at main peak %"
                  and all(len(r) == 6 for r in c["every"]) for c in cards), x["every"][:2])
        await pg.screenshot(path=shot("new_simple"), full_page=True)

        # ---- the full list
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(CARDS)
        x, y = cards
        check("new: the full list is eight columns wide throughout",
              set(x["widths"]) == {8} and set(y["widths"]) == {8}, (x["widths"], y["widths"]))
        check("new Y: every row of the full list has its figure",
              [r["pk"] for r in y["rows"]] == ["2.7", "21.6", "51.8", "3.3", "10.8", "59.7"], [r["pk"] for r in y["rows"]])
        await pg.screenshot(path=shot("new_all"), full_page=True)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(700)

        # ---- the help says what the figures are and whose choice the numbers are
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")
        await pg.wait_for_timeout(400)
        help_text = await pg.evaluate("() => (document.querySelector('.helpbox[data-helpbox=sh_axis]') || {}).innerText || ''")
        for want in ("Left at main peak.", "The 5 % line is softened.", "The main peak counts.",
                     "MotionCal's own choices", "takes it out", "too narrow to measure well",
                     "above the swept range, not shaken", "at the end of the swept range, may still be rising"):
            check("help: says “%s”" % want, want in help_text, help_text[:200])
        await pg.evaluate("() => document.querySelector('#t-shaper .hbtn[data-hkey=sh_axis]').click()")

        # ---- the dialog
        await open_dialog(pg)
        for ax in ("X", "Y"):
            d = await pg.evaluate(DLG, ax)
            check("dialog %s: has the column" % ax,
                  d["head"][4:6] == ["vibrations %", "left at main peak %"] and len(d["head"]) == 9, d["head"])
            check("dialog %s: every row is nine columns wide" % ax, set(d["widths"]) == {9}, d["widths"])
            check("dialog %s: rows carry the figure" % ax, all(r["pk"] for r in d["rows"]), d["rows"])
        will = await pg.locator("#shWill").inner_text()
        check("dialog: what will be sent carries the corrected damping",
              "X: MZV 66.0 Hz (damping 0.054)" in will and "Y: SMOOTH_2HUMP_EI 42.5 Hz (damping 0.069)" in will, will)
        await pg.locator("#shDlg").screenshot(path=shot("dialog"))
        n0 = len(get("/mock/applied")["applied"])
        await pg.click("#shApply")
        await pg.wait_for_timeout(1700)
        ap = get("/mock/applied")["applied"]
        check("dialog: Use now sends the corrected damping",
              len(ap) > n0 and "X_DAMPING=0.054" in ap[-1] and "Y_DAMPING=0.069" in ap[-1]
              and "Y_TYPE=smooth_2hump_ei" in ap[-1] and "Y_FREQ=42.5" in ap[-1], ap[-1:])
        if await pg.locator("#shDlg[open]").count():
            await pg.click("#shNo")
        await pg.wait_for_timeout(400)

        # ============ a lot left at the main peak; a peak too narrow to measure
        await show_run(pg, LOT)
        cards = await pg.evaluate(CARDS)
        x, y = cards
        check("lot X: a line under the table names the row that does better",
              x["note"].startswith("MZV 51.6 Hz leaves 15.4 % at the main peak (43.6 Hz).")
              and "2HUMP_EI 65.8 Hz" in x["note"], x["note"])
        check("lot X: the recommended row is still selected and shows 15.4",
              x["rows"][0]["sel"] and x["rows"][0]["pk"] == "15.4", x["rows"][0])
        check("lot Y: a peak too narrow to measure says so",
              y["dampKind"] == "narrow" and "Damping 0.037 or less" in y["damp"]
              and "too narrow to measure well" in y["damp"] and "2.2 Hz" in y["damp"], y["damp"])
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(900)
        cards = await pg.evaluate(CARDS)
        check("lot Y: a row without a figure shows a dash",
              [r["pk"] for r in cards[1]["rows"]] == ["0.9", "3.6", "–", "1.5"], [r["pk"] for r in cards[1]["rows"]])
        for c in cards:
            clean("lot %s" % c["axis"], c["text"])
        await pg.screenshot(path=shot("lot_all"), full_page=True)
        await pg.click("#shAllTab")
        await pg.wait_for_timeout(700)
        await open_dialog(pg)
        notes = await pg.locator("#shNotes").inner_text()
        check("lot: the dialog repeats the line for the recommended row",
              "X: MZV 51.6 Hz leaves 15.4 % at the main peak" in notes, notes)
        await pg.click('#shRows tr[data-shrow="X|o1"]')
        await pg.wait_for_timeout(300)
        notes = await pg.locator("#shNotes").inner_text()
        check("lot: and drops it when another row is chosen", "leaves 15.4 %" not in notes, notes)
        await pg.click("#shNo")
        await pg.wait_for_timeout(300)

        # ============ results from before 0.41.0 look as they did
        for rid, name in ((OLD, "0.40.3"), (OLDER, "before 0.40.2")):
            await show_run(pg, rid)
            cards = await pg.evaluate(CARDS)
            check("%s: both axes have a card" % name, [c["axis"] for c in cards] == ["X", "Y"])
            for c in cards:
                ax = c["axis"]
                check("%s %s: no main-peak column" % (name, ax),
                      c["head"] == ["", "Option", "Shaper", "Hz", "vibrations %", "smoothing mm", "max accel"]
                      and all(r["pk"] is None for r in c["rows"]) and set(c["widths"]) == {7}, (c["head"], c["widths"]))
                check("%s %s: no footnote, no line about the main peak" % (name, ax),
                      c["foot"] == "" and c["note"] == "")
                check("%s %s: damping as it was read" % (name, ax),
                      c["dampKind"] == "" and "(half-height width)" in c["damp"], c["damp"])
                check("%s %s: Every shaper has five columns" % (name, ax),
                      all(len(r) == 5 for r in c["every"]), c["every"][:1])
                clean("%s %s" % (name, ax), c["text"])
            if rid == OLD:
                check("0.40.3 Y: peaks are listed plainly", "134 Hz," in cards[1]["damp"]
                      and "187 Hz (minor)" in cards[1]["damp"] and "swept range" not in cards[1]["damp"],
                      cards[1]["damp"])
                check("0.40.3 Y: the stored damping goes into the config lines",
                      "damping_ratio_y: 0.083" in cards[1]["snippet"], cards[1]["snippet"])
            await open_dialog(pg)
            for ax in ("X", "Y"):
                d = await pg.evaluate(DLG, ax)
                check("%s dialog %s: eight columns, no main-peak column" % (name, ax),
                      len(d["head"]) == 8 and "left at main peak %" not in d["head"]
                      and set(d["widths"]) == {8} and all(r["pk"] is None for r in d["rows"]), (d["head"], d["widths"]))
            await pg.click("#shNo")
            await pg.wait_for_timeout(300)
        await pg.screenshot(path=shot("old"), full_page=True)

        # ============ an older run beside a new one ("compared with")
        await pg.evaluate("([a, b]) => { shSel.run = a; shSel.before = b; return renderShaper() }", [NEW, OLD])
        await pg.wait_for_timeout(1200)
        cards = await pg.evaluate(CARDS)
        check("compare: the older run's row fits the wider table with a dash",
              all(set(c["widths"]) == {8} for c in cards)
              and any("before (" in r[1] and r[5] == "–" for r in cards[0]["other"]), cards[0]["other"])
        for c in cards:
            clean("compare %s" % c["axis"], c["text"])

        # ============ light scheme: the same page reads the same
        lp = await b.new_page(viewport={"width": 1280, "height": 1000}, color_scheme="light")
        lp.on("pageerror", lambda e: errs.append(str(e)))
        await lp.goto(BASE + "/motioncal/")
        await lp.wait_for_timeout(2500)
        await show_run(lp, NEW)
        lc = await lp.evaluate(CARDS)
        check("light: the same rows and figures", [[r["pk"] for r in c["rows"]] for c in lc]
              == [["0.9", "3.6"], ["2.7", "21.6", "51.8"]], [[r["pk"] for r in c["rows"]] for c in lc])
        check("light: no sideways scrolling on the tab", await lp.evaluate(
            "() => document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1"))
        await lp.screenshot(path=shot("new_light"), full_page=True)
        await lp.close()

        check("no page errors", not errs, errs[:3])
        await b.close()
    print("shaper_041: %s %s" % ("ALL PASS" if not FAILS else "FAIL", FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    asyncio.run(main())
