"""0.41.0: the line about lost samples on the Input shaper and Belts tabs.

When a sweep recording loses more than 1 sample in 1000, the test records
the sweep once more and the analysis says so; when the recording that was
used still has a gap, the result warns and names what was not recorded
(motioncal/sensors.py, development notes 0.41.0, GAPS). The page shows those
lines (`capture_notes`) with a help text; results without the field, from
0.40.3 and earlier, get no line.

The test writes one run into its own copy of the mock printer's data,
20270110-100000, made from the stored run 20261218-072517 with the new
fields added by MotionCal's own code from test time stamps:
  input shaper X   recorded twice, the second recording complete (a line of
                   information)
  input shaper Y   recorded twice, both lost samples (a warning that names
                   the band)
  belts            belt A recorded twice and complete; belt B recorded by an
                   older version with 3 s missing (two lines)
and looks at that run and at the stored one.

  python3 test/web/capture_view.py PORT DATA_DIR [screenshot folder]
"""
import asyncio
import copy
import json
import os
import shutil
import sys

from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
import numpy as np  # noqa: E402
from motioncal import runs as mc_runs, sensors  # noqa: E402

PORT = sys.argv[1] if len(sys.argv) > 1 else "8767"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = (sys.argv[3] if len(sys.argv) > 3 else "") or os.environ.get("MC_SHOTS") or ""
BASE = "http://127.0.0.1:%s" % PORT
SRC, NEW = "20261218-072517", "20270110-100000"
CARE = "Samples were lost in this recording; read the result with care, check the sensor's cable and the host's load"
FAILS = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (("  | " + str(detail)) if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def losses():
    """What three recordings of a 5-135 Hz sweep at 2 Hz/s lost, worked out
    by MotionCal from their time stamps."""
    t = 1000. + np.arange(int(65 * 3200)) / 3200.
    kw = dict(window=[1000., 1065.], fmin=5., hz_per_sec=2., fmax=135.)
    cut = lambda a, b: t[~((t >= 1000. + a) & (t < 1000. + b))]
    return (sensors.sweep_loss(cut(13., 16.), **kw), sensors.sweep_loss(cut(20., 20.5), **kw),
            sensors.sweep_loss(cut(13., 16.)))


def write_run():
    big, small, old = losses()
    root = os.path.join(DATA, "runs")
    src, dst = os.path.join(root, SRC), os.path.join(root, NEW)
    shutil.rmtree(dst, ignore_errors=True)
    os.makedirs(dst)
    meta = json.load(open(os.path.join(src, "meta.json")))
    res = copy.deepcopy(json.load(open(os.path.join(src, "results.json"))))
    meta["run_id"] = res["run_id"] = NEW
    meta["tests"] = meta["done"] = ["shaper_x", "shaper_y", "belts"]
    res = {k: res[k] for k in ("run_id", "analyzed", "analysis_version", "shaper", "belts", "errors") if k in res}
    # X: the second recording has no gap, and its driver counted 120 buffer
    # overflows (a caution line of its own, review of 0.41.0)
    t = 1000. + np.arange(int(65 * 3200)) / 3200.
    many = sensors.sweep_loss(t, window=[1000., 1065.], fmin=5., hz_per_sec=2., fmax=135., overflows=120)
    plain = {"repeated": True, "kept": 2, "other": big, "lost": None}
    caps = {"x": dict(plain, lost=many),
            "y": {"repeated": True, "kept": 2, "other": big, "lost": small}}
    for t in res["shaper"]["tests"]:
        cap = caps[t["axis"]]
        t["capture"] = cap
        t["capture_notes"] = mc_runs.capture_notes([(None, cap)])
    belt = [("belt A", dict(plain, belt="A", run=1)),
            ("belt B", {"repeated": False, "kept": 1, "lost": old, "belt": "B", "run": 1})]
    for chip, r in res["belts"].items():
        r["captures"] = [c for _, c in belt]
        r["capture_notes"] = mc_runs.capture_notes(belt)
    meta["sweep_repeats"] = [{"axis": "x", "chip": "adxl345", "run": 1, "repeated": True, "kept": 2,
                              "first": big, "second": None, "not_repeated": None}]
    mc_runs.write_json(os.path.join(dst, "meta.json"), meta)
    mc_runs.write_json(os.path.join(dst, "results.json"), res)
    return res


LINES = """(tab) => [...document.querySelectorAll('#t-' + tab + ' .card')].filter(c => c.querySelector('[data-capture]')).map(c => ({
  title: (c.querySelector('h2') || {}).innerText || '',
  lines: [...c.querySelectorAll('[data-capture] p[data-fld]')].map(p => ({cls: p.className, text: p.innerText.replace(/\\s*ⓘ\\s*$/, '').trim(),
    help: !!p.querySelector('button[data-fh=capture]'), color: getComputedStyle(p).color})),
  warns: [...c.querySelectorAll('p.warn')].map(p => p.innerText), text: c.innerText}))"""


async def show_shaper(pg, rid):
    await pg.click("nav button[data-tab=shaper]")
    await pg.wait_for_timeout(500)
    await pg.evaluate("rid => { shSel.run = rid; shSel.before = ''; return renderShaper() }", rid)
    await pg.wait_for_timeout(900)


async def show_belts(pg, rid):
    await pg.click("nav button[data-tab=belts]")
    await pg.wait_for_timeout(800)
    await pg.locator("#t-belts select").first.select_option(rid)
    await pg.wait_for_timeout(1200)


async def main():
    res = write_run()
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1280, "height": 1000})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto(BASE + "/motioncal/")
        await pg.wait_for_timeout(2500)

        # ============ input shaper
        await show_shaper(pg, NEW)
        cards = await pg.evaluate(LINES, "shaper")
        check("shaper: both axis cards carry a line", len(cards) == 2, [c["title"] for c in cards])
        x = next((c for c in cards if "X" in c["title"].split("·")[0]), cards[0] if cards else None)
        y = next((c for c in cards if c is not x), None)
        want_x = ("The first recording of this sweep lost samples (4.6 % of it: nothing was recorded between about 31 and "
                  "37 Hz), so MotionCal recorded the sweep once more. The second recording is complete and is the one used.")
        check("shaper X: the first line, the sweep was recorded once more and the second recording is used",
              x and len(x["lines"]) == 2 and x["lines"][0]["text"] == want_x, x and x["lines"])
        want_o = ("The sensor's driver counted 120 buffer overflows during this sweep; samples may be missing that the time "
                  "stamps cannot show, and frequencies may read low. That is a reason to read the result with care: check the "
                  "sensor's wiring and the host's load, and run the Sensor check.")
        check("shaper X: a second line about the driver's overflow count, as a caution",
              x and len(x["lines"]) == 2 and x["lines"][1]["text"] == want_o and "warn" in x["lines"][1]["cls"]
              and x["lines"][0]["color"] != x["lines"][1]["color"], x and x["lines"])
        check("shaper X: it is information, not a warning", x and "warn" not in x["lines"][0]["cls"]
              and not any("recording" in w for w in x["warns"]), x and (x["lines"][0]["cls"], x["warns"]))
        check("shaper Y: one line that warns", y and len(y["lines"]) == 1 and "warn" in y["lines"][0]["cls"], y and y["lines"])
        ty = y["lines"][0]["text"] if y and y["lines"] else ""
        check("shaper Y: says both recordings lost samples and which is used",
              ty.startswith("This sweep was recorded twice and both recordings lost samples. The second is used, which lost less: "
                            "about 1600 samples are missing, 500 ms or 0.8 % of the sweep"), ty)
        check("shaper Y: the sentence asked for is there, word for word", CARE + "." in ty, ty)
        check("shaper Y: names what was not recorded and what a peak beside it may be",
              "A resonance between about 45 and 46 Hz would be missing from this result or read wrongly, and a peak listed "
              "next to that band may be the edge of the gap, not a resonance." in ty, ty)
        check("shaper Y: said once on the card", y and y["text"].count("read the result with care") == 1)
        for c in cards:
            check("shaper %s: the line has its help button" % c["title"][:12], c["lines"] and c["lines"][0]["help"])
            check("shaper %s: nothing empty or broken" % c["title"][:12],
                  not any(bad in " ".join(l["text"] for l in c["lines"]) for bad in ("undefined", "NaN", "null", "[object", "..")))
        # the help
        await pg.locator("#t-shaper [data-capture] button[data-fh=capture]").first.click()
        await pg.wait_for_timeout(300)
        helps = await pg.locator("#t-shaper .fhelp[data-fhelp=capture]").all_inner_texts()
        ht = helps[0] if helps else ""
        check("help: opens under the line", len(helps) == 1)
        check("help: says what lost samples do, with the measured example",
              "Lost samples." in ht and "a 76 Hz resonance read 72.5 Hz" in ht, ht[:200])
        check("help: says what MotionCal does and that the line is its own choice",
              "records that sweep once more, once only" in ht and "1 in 1000" in ht and "MotionCal's own choice" in ht)
        check("help: says how to read the two kinds of line and what to do",
              "“The second recording is complete” is information" in ht and "Check the sensor's cable" in ht)
        check("help: says what it cannot tell", "What it cannot tell." in ht and "Why the samples were lost" in ht)
        check("help: the overflow count, its rule as MotionCal's own choice, and that it counts possible overflows",
              "Buffer overflows counted by the driver." in ht and "taken as 16 samples each" in ht
              and "This rule is MotionCal's own choice" in ht and "counts possible overflows" in ht
              and "does not start a second recording" in ht, ht[-900:])
        check("help: two sensors use the same recording when the second is complete for all",
              "it is used for all of them" in ht)
        check("help: a peak next to a band that was not recorded", "may be the edge of the hole and not a resonance" in ht)
        if SHOTS:
            await pg.locator("#t-shaper .card", has=pg.locator("[data-capture]")).first.screenshot(
                path=os.path.join(SHOTS, "capture-shaper-help.png"))
        await pg.locator("#t-shaper [data-capture] button[data-fh=capture]").first.click()
        await pg.wait_for_timeout(200)
        check("help: closes again", await pg.locator("#t-shaper .fhelp[data-fhelp=capture]").count() == 0)

        # ============ belts
        await show_belts(pg, NEW)
        cards = await pg.evaluate(LINES, "belts")
        check("belts: the result card carries the lines", len(cards) == 1, len(cards))
        lines = cards[0]["lines"] if cards else []
        check("belts: one line per recording that has something to say", len(lines) == 2, [l["text"][:40] for l in lines])
        if len(lines) == 2:
            check("belts: belt A was recorded once more and is complete (information)",
                  lines[0]["text"].startswith("Belt A: the first recording of this sweep lost samples (4.6 % of it")
                  and lines[0]["text"].endswith("The second recording is complete and is the one used.")
                  and "warn" not in lines[0]["cls"], lines[0])
            check("belts: belt B lost samples and was not recorded again (warning)",
                  lines[1]["text"].startswith("Belt B: samples were lost in this recording; read the result with care, check the "
                                              "sensor's cable and the host's load: about 9600 samples are missing")
                  and "warn" in lines[1]["cls"], lines[1])
            check("belts: a recording without the sweep's start says where in seconds",
                  "nothing was recorded from 13.0 to 16.0 s into the recording" in lines[1]["text"], lines[1]["text"])
            check("belts: says it was not recorded a second time and what to do",
                  "This sweep was not recorded a second time (MotionCal does that by itself from 0.41.0 on); run the test again."
                  in lines[1]["text"], lines[1]["text"])
            check("belts: only the first line carries the help button", [l["help"] for l in lines] == [True, False])
            check("belts: the warning and the information differ in colour", lines[0]["color"] != lines[1]["color"],
                  (lines[0]["color"], lines[1]["color"]))
        check("belts: the lines are not repeated among the notes",
              cards and not any("recording" in w for w in cards[0]["warns"] if "read the result" not in w)
              and cards[0]["text"].count("read the result with care") == 1)
        await pg.locator("#t-belts [data-capture] button[data-fh=capture]").first.click()
        await pg.wait_for_timeout(300)
        check("belts: the same help opens", "Lost samples." in " ".join(
            await pg.locator("#t-belts .fhelp[data-fhelp=capture]").all_inner_texts()))
        await pg.locator("#t-belts [data-capture] button[data-fh=capture]").first.click()

        # ============ every theme (instrument and slate are dark, the others have light panels)
        seen = {}
        for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
            await pg.evaluate("setTheme('%s')" % theme)
            await pg.wait_for_timeout(700)
            cards = await pg.evaluate(LINES, "belts")
            ok = bool(cards) and len(cards[0]["lines"]) == 2
            vis = ok and await pg.locator("#t-belts [data-capture] p").first.is_visible()
            check("%s: the lines are drawn and the warning differs from the information" % theme,
                  ok and vis and cards[0]["lines"][0]["color"] != cards[0]["lines"][1]["color"],
                  cards and cards[0]["lines"])
            seen[theme] = ok and cards[0]["lines"][1]["color"]
            if SHOTS:
                await pg.locator("#t-belts [data-capture]").screenshot(
                    path=os.path.join(SHOTS, "capture-belts-%s.png" % theme))
        check("the warning takes each theme's own warning colour", len(set(seen.values())) == len(seen), seen)
        await pg.evaluate("setTheme('instrument')")
        await pg.wait_for_timeout(600)

        # ============ a result stored by an earlier version: no line, nothing broken
        await show_shaper(pg, SRC)
        txt = await pg.locator("#t-shaper").inner_text()
        check("stored result, shaper: no line", await pg.locator("#t-shaper [data-capture]").count() == 0)
        check("stored result, shaper: the cards are there and nothing is broken",
              await pg.locator("#t-shaper .card tr[data-o]").count() > 0 and "undefined" not in txt and "NaN" not in txt)
        await show_belts(pg, SRC)
        txt = await pg.locator("#t-belts").inner_text()
        check("stored result, belts: no line", await pg.locator("#t-belts [data-capture]").count() == 0)
        check("stored result, belts: the card is there and nothing is broken",
              "similarity" in txt.lower() and "undefined" not in txt and "NaN" not in txt)

        # ============ the report and the summary say the same
        check("the result holds the lines the page shows", res["shaper"]["tests"][0]["capture_notes"][0] + "." == want_x
              or res["shaper"]["tests"][1]["capture_notes"][0] + "." == want_x)
        check("no script errors on the page", not errs, errs[:3])
        await b.close()
    print("\n%d checks failed: %s" % (len(FAILS), FAILS) if FAILS else "\nALL PASS")
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
