"""0.40.3: the extruder vibration result by wall speed, with a real run.

Usage: extruder_speed.py PORT DATA_DIR

The run is the first one made on a printer (a SecKit, 2026-12-22, LONG, twelve
flow rates; test/web/fixtures/exttest_0402_seckit.json, read its "note").

First as MotionCal 0.40.3 reads it (mock_exttest.make_seckit_run, new=True:
the measured points of the fixture put through exp_extruder.speed_view and
worst_text, the functions the analysis itself uses): the verdict leads with
the wall speed (152 mm/s), a box names the band two speeds excited (about 222
to 242 Hz) with the wall speeds at which the motor's rhythm falls into it, and
the table "By wall speed" has one row per tested speed: the movement in µm, or
"nothing detected (below about N µm)", with 117 mm/s marked as the quietest
seen. The last column names the line that carries most of that movement (186
Hz at 255 mm/s, 157 Hz at 430 mm/s: not the line that reads highest in mm/s²),
and a row whose unseen lines could hide more than was measured says so. The
two help texts, every theme, a phone-wide window. Made-up data through
the page's own functions: a very small movement, a range without a multiple.

Then exactly as 0.40.2 stored it (new=False: no by_speed, the old verdict, and
the old note about where the test had run in `label` and in the summary line):
the card reads as it did, without the new parts, and the old note shows
nowhere, neither on the card nor in History.

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import json
import os
import re
import shutil
import sys

from playwright.async_api import async_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_exttest                              # noqa: E402

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("MC_PORT", 8765))
DATA = sys.argv[2] if len(sys.argv) > 2 else None
SHOTS = os.environ.get("MC_SHOTS") or __import__("tempfile").mkdtemp(prefix="mc-extspeed-")
INJECTED = os.environ.get("MC_THEME", "")
THEMES = ["instrument", "slate", "titanium", "duotone", "machined", "clean"]
RUN_NEW, RUN_OLD, RUN_OLDTUNE = "20270104-100000", "20270104-110000", "20270104-090000"
CARD = "#expDetail [data-help=ex_extruder]"
SLOT = "#expReports [data-rep=ex_extruder]"
OLD = "real printer"
FAILS = []

LEAD = ("In time with its electrical cycle the extruder motor shakes the toolhead most at a wall speed of about "
        "152 mm/s (12 mm³/s with a 0.45 × 0.2 mm line, 1.11 motor turns per second): 6574 mm/s² at 222 Hz, "
        "about 3.4 µm. A vibration at that rate repeats every 0.68 mm along a wall.")
# the table as it must read for this run: wall speed, flow, movement (all seen lines together), the line
# that carries most of that movement
HEAD = ["Wall speed", "Flow", "Movement of the toolhead (all seen lines together)", "Most of the movement at"]
FULL = "(4×, the full-step rate)"
TABLE = [
    ["25 mm/s", "2.0 mm³/s", "nothing detected (below about 16 µm)", "–"],
    ["32 mm/s", "2.6 mm³/s", "nothing detected (below about 12 µm)", "–"],
    ["41 mm/s", "3.4 mm³/s", "nothing detected (below about 7.8 µm)", "–"],
    ["54 mm/s", "4.4 mm³/s", "nothing detected (below about 4.7 µm)", "–"],
    ["70 mm/s", "5.7 mm³/s", "nothing detected (below about 2.2 µm)", "–"],
    ["90 mm/s", "7.3 mm³/s", "0.19 µm (a line not seen could add up to 0.97 µm)", "132 Hz " + FULL],
    ["117 mm/s", "9.5 mm³/s", "0.14 µm · quietest seen (a line not seen could add up to 0.76 µm)", "171 Hz " + FULL],
    ["152 mm/s", "12.4 mm³/s", "3.5 µm", "222 Hz " + FULL + " · in the band"],
    ["197 mm/s", "16.0 mm³/s", "0.37 µm", "287 Hz " + FULL],
    ["255 mm/s", "20.8 mm³/s", "0.36 µm", "186 Hz (2×)"],
    ["331 mm/s", "27.0 mm³/s", "1.9 µm", "242 Hz (2×) · in the band"],
    ["430 mm/s", "35.0 mm³/s", "0.95 µm", "157 Hz (1× the electrical frequency)"],
]
RANGES = [["one full step", "152 to 166 mm/s"],
          ["half a cycle (2 full steps)", "304 to 331 mm/s"],
          ["one electrical cycle (4 full steps)", "607 to 663 mm/s (outside the speeds this test covered)"]]

CELLS = """sel => [...document.querySelectorAll(sel + ' tr')].map(r => [...r.cells].map(c => c.textContent.replace(/ⓘ/g, '').replace(/\\s+/g, ' ').trim()))"""
# where the parts of the card stand, top to bottom
ORDER = """card => {const c=document.querySelector(card), y=s=>{const e=c.querySelector(s);return e?Math.round(e.getBoundingClientRect().top):null};
  const h=[...c.querySelectorAll('h3')].find(x=>x.textContent.startsWith('Where it is worst'));
  return {verdict:y('[data-ext=verdict]'),band:y('[data-ext=resonance]'),table:y('[data-ext=byspeed]'),chart:y('svg'),
          worst:h?Math.round(h.getBoundingClientRect().top):null,wall:y('[data-ext=spacing]')}}"""
READ = """() => {const cs=getComputedStyle(document.documentElement),probe=document.createElement('span');
  probe.style.display='none';document.body.appendChild(probe);const out={};
  for(const n of ['--ink','--ink2','--warn','--inset','--card']){probe.style.color='';probe.style.color=cs.getPropertyValue(n).trim();out[n]=getComputedStyle(probe).color}
  probe.remove();const q=s=>document.querySelector('%s '+s),box=q('[data-ext=resonance]');
  const col=e=>e?getComputedStyle(e).color:'';
  return {vars:out,theme:document.documentElement.dataset.theme,
    box:box?{edge:getComputedStyle(box).borderLeftColor,bg:getComputedStyle(box).backgroundColor,ink:col(box.querySelector('[data-ext=restext]')),
             w:Math.round(box.getBoundingClientRect().width)}:null,
    below:col(q('[data-ext=below]')),inband:col(q('[data-ext=inband]')),qmark:col(q('[data-ext=qmark]')),unseen:col(q('[data-ext=unseen]')),
    wide:[document.documentElement.scrollWidth,document.documentElement.clientWidth]}}""" % CARD


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:700]))
    if not ok:
        FAILS.append(name)


def shown(text):
    """A sentence of the analysis as the page writes it (extU in the page)."""
    text = text.replace("mm3/s", "mm³/s").replace("mm/s2", "mm/s²")
    return re.sub(r"(\d) x (\d)", r"\1 × \2", re.sub(r"(\d) um\b", r"\1 µm", text))


def rgb(text):
    m = re.match(r"rgba?\(([^)]+)\)", text or "")
    if not m:
        return None
    return tuple(float(x) for x in re.split(r"[ ,/]+", m.group(1).strip())[:3])


def ratio(a, b):
    def lum(c):
        ch = [v / 255. for v in c]
        ch = [v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4 for v in ch]
        return 0.2126 * ch[0] + 0.7152 * ch[1] + 0.0722 * ch[2]
    x, y = lum(a), lum(b)
    return (max(x, y) + 0.05) / (min(x, y) + 0.05)


async def open_card(pg, want_head):
    await pg.goto("http://127.0.0.1:%d/motioncal/" % PORT)
    await pg.wait_for_timeout(1500)
    if await pg.locator("#shDlg").is_visible():
        await pg.click("#shNo")
    await pg.click("nav button[data-tab=exp]")
    await pg.wait_for_selector(SLOT + ":not([disabled])", timeout=20000)
    head = await pg.inner_text(SLOT)
    check("report tile: %s" % want_head[1], want_head[0] in head and want_head[2] in head and OLD not in head.lower(), head)
    await pg.click(SLOT)
    await pg.wait_for_selector(CARD + " [data-ext=proof]", timeout=10000)


async def history_row(pg, run):
    await pg.click("nav button[data-tab=history]")
    await pg.wait_for_selector("#hist tr", timeout=10000)
    rows = await pg.evaluate(CELLS, "#hist")
    return next((r for r in rows if r and r[0].startswith(run)), None)


async def main():
    for r in (RUN_NEW, RUN_OLD, RUN_OLDTUNE):
        shutil.rmtree(os.path.join(DATA, "runs", r), ignore_errors=True)
    os.makedirs(SHOTS, exist_ok=True)
    new = mock_exttest.make_seckit_run(DATA, RUN_NEW, new=True)
    c = new["chips"]["adxl345"]
    stored = json.load(open(os.path.join(DATA, "runs", RUN_NEW, "results.json")))
    check("the run as 0.40.3 stores it: by_speed, quietest and resonance are there, the label is empty",
          len(c["by_speed"]) == 12 and c["quietest"] and c["resonance"] and new["label"] == ""
          and OLD not in json.dumps(stored).lower(), new["label"])
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1300, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append("console: " + m.text) if m.type == "error"
              and "Failed to load resource" not in m.text else None)

        # ================= the run as 0.40.3 reads it
        await open_card(pg, ("shakes the toolhead most at a wall speed of about 152 mm/s", "leads with the wall speed", RUN_NEW))
        card = await pg.inner_text(CARD)
        vd = (await pg.inner_text(CARD + " [data-ext=verdict]")).strip()
        check("verdict: the analysis' sentence, in the page's units", vd == LEAD, vd)
        check("verdict: the wall speed comes before the flow, the frequency and the movement",
              0 < vd.find("wall speed of about 152 mm/s") < vd.find("12 mm³/s") < vd.find("222 Hz") < vd.find("3.4 µm"), vd)

        # ---- the band that two speeds excited
        title = (await pg.inner_text(CARD + " [data-ext=resonance] h3")).replace("ⓘ", "").strip()
        check("band: the box names it", title == "Likely resonance of the toolhead: about 222 to 242 Hz", title)
        rt = (await pg.inner_text(CARD + " [data-ext=restext]")).strip()
        check("band: the analysis' own text, once on the card",
              rt == shown(c["resonance"]["text"])
              and rt.startswith("The same frequency band, about 222 to 242 Hz, was excited at two different speeds "
                                "(wall speeds of about 152 and 331 mm/s), which points to a part of the toolhead resonating there.")
              and "With this line (0.45 × 0.2 mm) the motor's full-step rate is in that band at wall speeds of about 152 to 166 mm/s" in rt
              and card.count("The same frequency band") == 1 and "The same frequency band" not in vd, rt)
        check("band: it does not promise the band's edges",
              "where the band really begins and ends is not known: its edges lie between tested points" in rt
              and "The band's edges lie between tested speeds, so the real ranges can be somewhat wider or narrower."
              in await pg.inner_text(CARD + " [data-ext=resonance]"), rt[-200:])
        check("band: it does not name a part", not re.search(r"\b(fan|hotend|heater|nozzle|shroud|duct|cable)\b", rt.lower()), rt)
        rng = await pg.evaluate(CELLS, CARD + " [data-ext=resranges]")
        check("band: its wall-speed ranges, the one beyond the tested speeds marked",
              rng[0] == ["A vibration that repeats with", "Is in that band at wall speeds of about"] and rng[1:] == RANGES, rng)

        # ---- by wall speed
        rows = await pg.evaluate(CELLS, CARD + " [data-ext=speedtable]")
        check("table: the heading and the four columns, wall speed first",
              await pg.locator(CARD + " h3[data-ext=byspeed]").count() == 1
              and rows[0] == HEAD, rows[0])
        check("table: one row per tested speed (12), slowest first", len(rows) == 13
              and [r[0] for r in rows[1:]] == [r[0] for r in TABLE], [r[0] for r in rows[1:]])
        bad = [(got, want) for got, want in zip(rows[1:], TABLE) if got != want]
        check("table: every row reads as measured: movement in µm, or nothing detected with the floor", not bad, bad[:3])
        check("table: 117 mm/s is the one row marked as the quietest seen (0.14 µm), as the analysis says",
              await pg.locator(CARD + " [data-ext=qmark]").count() == 1 and abs(c["quietest"]["wall_speed"] - 117.05) < 0.1
              and rows[7][2].startswith("0.14 µm · quietest seen"), rows[7])
        # the last column goes by movement: of the 0.36 µm at 255 mm/s the 186 Hz line is 0.276 and the 373 Hz line
        # 0.086; of the 0.95 µm at 430 mm/s the 157 Hz line is 0.548 and the 628 Hz line 0.107 (the fixture's lines)
        P = c["points"]
        most = [max((ln for ln in p["lines"].values() if ln["seen"]), key=lambda ln: ln["um"], default=None) for p in P]
        check("table: the last column names the line that moved the toolhead furthest: 186 Hz (2×) at 255 mm/s, 157 Hz (1×) at 430 mm/s",
              rows[10][3] == "186 Hz (2×)" and rows[12][3] == "157 Hz (1× the electrical frequency)"
              and abs(most[9]["um"] - 0.276) < 0.001 and abs(P[9]["lines"]["4"]["um"] - 0.086) < 0.001
              and abs(most[11]["um"] - 0.548) < 0.001 and abs(P[11]["lines"]["4"]["um"] - 0.107) < 0.001, (rows[10], rows[12]))
        check("table: on every seen row that line is the largest of the seen lines, and more than half of the row's figure in this run",
              all((m is None and r[3] == "–") or (m is not None and r[3].startswith("%.0f Hz" % m["hz"]) and m["um"] > 0.5 * x["um"])
                  for r, m, x in zip(rows[1:], most, c["by_speed"])), [r[3] for r in rows[1:]])
        by = c["by_speed"]
        want = [r[0] for r, x in zip(TABLE, by) if x["seen"] and x["floor_um"] > x["um"]]
        check("table: the rows whose unseen lines could hide more than was measured say so (90 and 117 mm/s), no other row",
              want == ["90 mm/s", "117 mm/s"] and await pg.locator(CARD + " [data-ext=unseen]").count() == 2
              and [r[0] for r in rows[1:] if "not seen could add" in r[2]] == want
              and abs(by[6]["floor_um"] - 0.764) < 0.001 and abs(by[5]["floor_um"] - 0.968) < 0.001, want)
        small = await pg.evaluate("e => getComputedStyle(document.querySelector(e)).fontSize", CARD + " [data-ext=unseen]")
        check("table: that remark is in small text", small == "12px", small)
        check("table: the two speeds that excited the band are marked, no other",
              await pg.locator(CARD + " [data-ext=inband]").count() == 2
              and [r[0] for r in rows[1:] if "in the band" in r[3]] == ["152 mm/s", "331 mm/s"])
        check("table: five slow speeds say nothing detected; none of them is called quiet",
              await pg.locator(CARD + " [data-ext=below]").count() == 5
              and not any("quiet" in r[2] for r in rows[1:6]), rows[1:6])
        qt = (await pg.inner_text(CARD + " [data-ext=quietest]")).strip()
        check("table: the line below says what the quietest is, and that the unseen speeds are not known to be quieter",
              qt == shown(" ".join(x for x in (c["quietest"]["text"], c["quietest"].get("note")) if x))
              and qt.startswith("Least movement among the speeds where the motor was seen: about 0.14 µm at a wall speed of about 117 mm/s (9.5 mm³/s).")
              and "2.2 to 16 µm" in qt and "not known to be quieter" in qt, qt)
        check("table: the line below also says that the quietest figure holds only the seen lines (0.76 µm could hide there)",
              "That figure holds only the lines that were seen: at that speed a line that was not seen could add up to about 0.76 µm." in qt, qt)
        check("card: the verdict's figure is the strongest line alone (3.4 µm), the table's all seen lines (3.5 µm)",
              "about 3.4 µm" in vd and rows[8][2] == "3.5 µm" and abs(c["worst"][0]["um"] - 3.39) < 0.005
              and abs(by[7]["um"] - 3.51) < 0.005, (rows[8], c["worst"][0]["um"], by[7]["um"]))
        o = await pg.evaluate(ORDER, CARD)
        check("card: verdict, band, table by wall speed, chart, where it is worst, wall arithmetic, in that order",
              None not in o.values() and o["verdict"] < o["band"] < o["table"] < o["chart"] < o["worst"] < o["wall"], o)
        worst = await pg.evaluate("""card => {const h=[...document.querySelectorAll(card+' h3')].find(x=>x.textContent.startsWith('Where it is worst'));
            const t=h.nextElementSibling.querySelector('table');return [...t.rows].slice(0,2).map(r=>[...r.cells].map(c=>c.textContent.replace(/\\s+/g,' ').trim()))}""", CARD)
        check("'Where it is worst' leads with the wall speed too",
              worst[0][:2] == ["Wall speed at your line", "Flow"] and worst[1][:2] == ["152 mm/s", "12.4 mm³/s"], worst)
        check("card: no label about where the test has run, no tag beside the sensor",
              OLD not in card.lower() and "Experimental. What it can and cannot show" in card
              and await pg.locator(CARD + " .ext-tag:not(.ext-calc)").count() == 0
              and (await pg.inner_text(CARD + " h3[data-ext-chip]")).replace("ⓘ", "").strip() == "Sensor: adxl345")
        check("card: the chart, the detection line and every flow rate are still there",
              await pg.locator(CARD + " svg path[stroke-width='2']").count() == 5 and "What this sensor can see here" in card
              and "Every flow rate (12)" in card and "arithmetic, not measured" in card and "cannot prove" in card)

        # ---- help
        await pg.click(CARD + " h3[data-ext=byspeed] .hbtn")
        await pg.wait_for_selector(CARD + ' .helpbox[data-helpbox="ex_extspeed"]', timeout=5000)
        hp = await pg.inner_text(CARD + ' .helpbox[data-helpbox="ex_extspeed"]')
        check("help of the table: what 'nothing detected (below about N µm)' means",
              "Nothing detected (below about N µm)." in hp and "three times what the sensor's noise alone reads" in hp
              and "N is that limit turned into a movement" in hp and "the one with the lowest frequency" in hp
              and "not known to be quiet" in hp and "could not have shown anything smaller than N" in hp, hp)
        check("help of the table: the columns, the quietest mark and the band mark",
              "Wall speed is the print speed at which a wall needs that flow" in hp and "added up" in hp
              and "Quietest seen marks the least movement among the speeds where the motor was seen" in hp
              and "In the band marks the speeds that excited the frequency band" in hp, hp)
        check("help of the table: why the sentence above gives a little less than the table for the same speed",
              "added up: all seen lines together" in hp and "The sentence above the table gives the movement of the strongest line alone, "
              "so for the same speed its figure can be a little smaller than this column's." in hp, hp)
        check("help of the table: the last column goes by movement, not by mm/s²",
              "Most of the movement at is the frequency of the line that moved the toolhead furthest at that speed" in hp
              and "It is the largest single part of the figure beside it; when three lines were seen it can be less than half of it." in hp
              and "It is not always the line that shakes hardest in mm/s²" in hp and "Mainly at" not in hp
              and "at twice the frequency the same movement is four times the acceleration" in hp, hp)
        check("help of the table: what 'a line not seen could add up to N µm' means",
              "A line not seen could add up to N µm." in hp and "The figure in the row holds only the lines that were seen." in hp
              and "could have moved the toolhead by up to N µm without showing" in hp
              and "only when N is larger than the measured figure" in hp and "the quietest one included" in hp, hp)
        await pg.screenshot(path=os.path.join(SHOTS, "help_table.png"), full_page=True)
        await pg.click(CARD + ' .helpbox[data-helpbox="ex_extspeed"] .hx')
        await pg.click(CARD + " [data-ext=resonance] h3 .hbtn")
        await pg.wait_for_selector(CARD + ' .helpbox[data-helpbox="ex_extres"]', timeout=5000)
        hp = await pg.inner_text(CARD + ' .helpbox[data-helpbox="ex_extres"]')
        check("help of the band: the edges lie between tested points",
              "The edges are not measured." in hp and "Only the tested speeds are known" in hp
              and "somewhere between a tested speed inside it and the next tested speed outside it" in hp, hp)
        check("help of the band: what counts, said to be MotionCal's own choice; no part named; still a hint",
              "within 12 % of each other" in hp and "at least four times as far" in hp
              and "MotionCal's own choice, not taken from a document" in hp and "MotionCal does not know which part" in hp
              and "It remains a hint" in hp and "cannot prove" in hp, hp)
        await pg.click(CARD + ' .helpbox[data-helpbox="ex_extres"] .hx')
        await pg.click(CARD + " > h2 .hbtn")
        await pg.wait_for_selector(CARD + ' > .helpbox[data-helpbox="ex_extruder"]', timeout=5000)
        hp = await pg.inner_text(CARD + ' > .helpbox[data-helpbox="ex_extruder"]')
        check("help of the card: names the table and the box, and carries no label",
              "By wall speed. The result as a list, slowest speed first" in hp and OLD not in hp.lower()
              and hp.split("\n")[0].strip() != "" and "This can well happen" in hp, hp[:300])
        await pg.click(CARD + ' > .helpbox[data-helpbox="ex_extruder"] .hx')
        await pg.wait_for_timeout(200)

        # ---- every theme: colours from the theme, readable, nothing sideways
        seen = {}
        for th in THEMES:
            await pg.evaluate("n => setTheme(n)", th)
            await pg.wait_for_timeout(350)
            v = await pg.evaluate(READ)
            V = {k: rgb(x) for k, x in v["vars"].items()}
            seen[th] = (v["box"]["edge"], v["box"]["bg"], v["below"])
            check("%s: the band's box takes its edge and ground from the theme (--warn, --inset)" % th,
                  v["theme"] == th and rgb(v["box"]["edge"]) == V["--warn"] and rgb(v["box"]["bg"]) == V["--inset"],
                  (v["box"], v["vars"]))
            pairs = {"band text on its box": (rgb(v["box"]["ink"]), V["--inset"]),
                     "'nothing detected' on the card": (rgb(v["below"]), V["--card"]),
                     "'in the band' on the card": (rgb(v["inband"]), V["--card"]),
                     "'quietest seen' on the card": (rgb(v["qmark"]), V["--card"]),
                     "'a line not seen could add' on the card": (rgb(v["unseen"]), V["--card"])}
            low = {k: round(ratio(a, bg), 2) for k, (a, bg) in pairs.items() if ratio(a, bg) < 4.5}
            check("%s: the new texts are readable (contrast at least 4.5)" % th, not low, low)
            check("%s: no sideways overflow with the card open" % th, v["wide"][0] <= v["wide"][1] + 1, v["wide"])
            rows_t = await pg.evaluate(CELLS, CARD + " [data-ext=speedtable]")
            check("%s: the table reads the same" % th, rows_t[1:] == TABLE)
            await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "card_%s.png" % th))
        check("the themes colour the box differently", len(set(seen.values())) == len(THEMES), seen)
        await pg.evaluate("n => setTheme(n)", INJECTED or "instrument")

        # ---- phone width
        await pg.set_viewport_size({"width": 390, "height": 844})
        await pg.wait_for_timeout(400)
        wide = await pg.evaluate("[document.documentElement.scrollWidth, window.innerWidth]")
        check("390 px: the page does not scroll sideways with the card open", wide[0] <= wide[1] + 2, wide)
        box = await pg.locator(CARD + " [data-ext=resonance]").bounding_box()
        check("390 px: the band's box fits the window", box and box["x"] >= 0 and box["x"] + box["width"] <= 392, box)
        await pg.screenshot(path=os.path.join(SHOTS, "card_390.png"), full_page=True)
        await pg.set_viewport_size({"width": 1300, "height": 1000})

        # ---- made-up data through the page's own functions: small figures, a range that names no multiple
        um = await pg.evaluate("[0.004, 0.0436, 0.0994, 0.0996, 0.136, 0.95, 1.87, 3.51, 16.4, 150, 0, null].map(extUm)")
        check("extUm(): two figures that matter below 0.1 µm (0.004 is not 0.00), as before from there up",
              um == ["0.004 µm", "0.044 µm", "0.099 µm", "0.10 µm", "0.14 µm", "0.95 µm", "1.9 µm", "3.5 µm", "16 µm", "150 µm",
                     "0.00 µm", "– µm"], um)
        made = await pg.evaluate("""() => {const d=document.createElement('div');
            d.innerHTML=extSpeedTable({by_speed:[
              {flow:2,wall_speed:25,seen:false,um:null,floor_um:0.004,worst_order:null,hz:null},
              {flow:30,wall_speed:370,seen:true,um:0.004,floor_um:0.0004,worst_order:4,hz:628},
              {flow:35,wall_speed:430,seen:true,um:0.004,floor_um:0.031,worst_order:4,hz:733}],quietest:null,resonance:null})+
              extBand({resonance:{hz:[222,242],text:'made up',wall_speeds:[{from:150,to:160},{order:2,from:300,to:320},{what:'one full step',from:600,to:640},
                {order:null,what:'',from:1,to:2},null]}})+
              extBand({resonance:{hz:[222,242],text:'made up',wall_speeds:[{from:150,to:160}]}});
            const cells=s=>[...d.querySelectorAll(s+' tr')].slice(1).map(r=>[...r.cells].map(c=>c.textContent.replace(/\\s+/g,' ').trim()));
            return {speed:cells('[data-ext=speedtable]'),ranges:[...d.querySelectorAll('[data-ext=resranges]')].length,
                    first:cells('[data-ext=resranges]'),boxes:d.querySelectorAll('[data-ext=resonance]').length,text:d.textContent}}""")
        check("made-up data: a movement of 0.004 µm and a floor of 0.004 µm read as that, not as 0.00",
              [r[2] for r in made["speed"]] == ["nothing detected (below about 0.004 µm)", "0.004 µm",
                                                "0.004 µm (a line not seen could add up to 0.031 µm)"]
              and "0.00 µm" not in made["text"], made["speed"])
        check("made-up data: a wall-speed range that names no multiple is left out, and nothing reads 'undefined'",
              made["boxes"] == 2 and made["ranges"] == 1 and "undefined" not in made["text"] and "null" not in made["text"]
              and made["first"] == [["2×", "300 to 320 mm/s"], ["one full step", "600 to 640 mm/s"]], (made["first"], made["ranges"]))

        # ---- History: the summary line of the run
        row = await history_row(pg, RUN_NEW)
        check("History: the run's line leads with the wall speed and carries no label",
              row and "Extruder vibration (adxl345): In time with its electrical cycle" in row[2]
              and "wall speed of about 152 mm/s" in row[2] and OLD not in " ".join(row).lower(), row)

        # ================= the same run exactly as 0.40.2 stored it
        old = mock_exttest.make_seckit_run(DATA, RUN_OLD, new=False)
        oc = old["chips"]["adxl345"]
        stored = json.load(open(os.path.join(DATA, "runs", RUN_OLD, "results.json")))
        check("the run as 0.40.2 stored it: no by_speed, and the old note in its label and its summary line",
              "by_speed" not in oc and "resonance" not in oc and "quietest" not in oc
              and old["label"] == mock_exttest.OLD_NOTE and mock_exttest.OLD_NOTE in stored["summary"][0], stored["summary"])
        mock_exttest.make_old_run(DATA, RUN_OLDTUNE)
        await open_card(pg, ("shakes the toolhead most at about 12 mm³/s", "an earlier result keeps its headline", RUN_OLD))
        card = await pg.inner_text(CARD)
        vd = (await pg.inner_text(CARD + " [data-ext=verdict]")).strip()
        check("old result: the verdict is the stored sentence, as before",
              vd == oc["verdict"].replace("mm3/s", "mm³/s").replace("mm/s2", "mm/s²")
              and vd.startswith("In time with its electrical cycle the extruder motor shakes the toolhead most at about 12 mm³/s"), vd)
        check("old result: no table by wall speed, no band box, no mark",
              await pg.locator(CARD + " [data-ext=byspeed]").count() == 0
              and await pg.locator(CARD + " [data-ext=resonance]").count() == 0
              and await pg.locator(CARD + " [data-ext=qmark]").count() == 0 and "By wall speed" not in card
              and "Likely resonance" not in card)
        worst = await pg.evaluate("""card => {const h=[...document.querySelectorAll(card+' h3')].find(x=>x.textContent.startsWith('Where it is worst'));
            const t=h.nextElementSibling.querySelector('table');return [...t.rows].slice(0,2).map(r=>[...r.cells].map(c=>c.textContent.replace(/\\s+/g,' ').trim()))}""", CARD)
        check("old result: 'Where it is worst' as before, flow first",
              worst[0][:2] == ["Flow", "Wall speed at your line"] and worst[1][:2] == ["12.4 mm³/s", "152 mm/s"]
              and worst[1][4] == "6574 mm/s² (3.39 µm)" and worst[1][5] == "0.68 mm", worst)
        check("old result: the chart, the detection line, every flow rate and the wall arithmetic as before",
              await pg.locator(CARD + " svg path[stroke-width='2']").count() == 5
              and "above about 61 mm/s²" in card and "Every flow rate (12)" in card
              and "2.74 mm" in card and "1.37 mm" in card and "0.68 mm" in card and "0.45 × 0.20 mm line" in card)
        check("old result: the note it carries about where the test had run is shown nowhere on the card",
              OLD not in card.lower() and await pg.locator(CARD + " .ext-tag:not(.ext-calc)").count() == 0
              and await pg.locator(CARD + " .pill").count() == 0)
        for th in THEMES:
            await pg.evaluate("n => setTheme(n)", th)
            await pg.wait_for_timeout(300)
            wide = await pg.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            check("%s: the old result opens, nothing sideways" % th,
                  await pg.locator(CARD + " [data-ext=verdict]").is_visible() and wide[0] <= wide[1] + 1, wide)
            await pg.locator(CARD).screenshot(path=os.path.join(SHOTS, "card_old_%s.png" % th))
        await pg.evaluate("n => setTheme(n)", INJECTED or "instrument")
        row = await history_row(pg, RUN_OLD)
        check("History: the old run's line is shown without the note it was stored with",
              row and row[2].startswith("Extruder vibration (adxl345): In time with its electrical cycle")
              and OLD not in " ".join(row).lower(), row)
        rows = await pg.evaluate(CELLS, "#hist")
        tune = next((r for r in rows if r and r[0].startswith(RUN_OLDTUNE)), None)
        check("History: a driver tune stored by 0.40.1 likewise",
              tune and tune[2].startswith("Extruder driver tuning: ") and OLD not in " ".join(tune).lower(), tune)
        check("History: no line of any run carries the note", not [r for r in rows if OLD in " ".join(r).lower()])
        await pg.screenshot(path=os.path.join(SHOTS, "history.png"))
        said = await pg.evaluate("""() => ['Extruder vibration (adxl345, not run on a real printer yet): In time',
            'Extruder driver tuning (not run on a real printer yet): StealthChop', 'Experimental, not run on a real printer yet: turn the motor',
            'It has not been run on a real printer yet. Stay at the printer.', 'not run on a real printer yet', 'runs on a real printer every day',
            'shakes the toolhead most at about 12 mm3/s'].map(noLabel)""")
        check("noLabel(): takes the old note out and leaves everything else",
              said == ["Extruder vibration (adxl345): In time", "Extruder driver tuning: StealthChop",
                       "Experimental: turn the motor", "Stay at the printer.", "", "runs on a real printer every day",
                       "shakes the toolhead most at about 12 mm3/s"], said)
        check("no page errors", not errs, errs)
        await b.close()
    print("screenshots: %s" % SHOTS)
    print("ALL PASS" if not FAILS else "FAIL %s" % FAILS)
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
