"""Belts tab: two sensors side by side, repeat runs, runs that disagree, and
the dialog's "Runs of each belt" choice. Needs a mock dashboard whose data
has run 20261220-073200 (two sensors, runs agree) and 20261220-071500 (one
sensor, runs disagree); see the notes on checks in docs/release-notes.md.

  python3 test/web/belts_view.py [port] [screenshot folder] [data folder]

0.41.0, when the mock's data folder is given (run_all.py does): the test
writes three runs of its own into it and looks at what the page shows for
  20270107-100000  the real recordings of 20261218-072517 analysed by this
                   version: belts (belt A 2.1x belt B with the main peaks
                   1.2 Hz apart read between the spectrum's points: Good as
                   in 0.40.3, with the score without the level difference
                   beside it), the axes map with its mounting tilt, and the
                   sweep maps
  20270107-100001  test signals: belt B's main resonance 6 Hz higher
  20270107-100002  an input shaper result as stored, with a sweep map for X
                   only, made from the real X recording with 3 s of samples
                   taken out (an empty stripe in the map)
and at results stored by 0.40.3 (no second figure, no sweep map, no tilt).
"""
import sys, asyncio, json, os, re, shutil
from playwright.async_api import async_playwright
PORT = sys.argv[1] if len(sys.argv) > 1 else "8767"
SHOTS = (sys.argv[2] if len(sys.argv) > 2 else None) or os.environ.get("MC_SHOTS") or None
DATA = sys.argv[3] if len(sys.argv) > 3 else ""
URL = "http://127.0.0.1:%s/motioncal/" % PORT
REAL, SYNTH, SHAPER = "20270107-100000", "20270107-100001", "20270107-100002"
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")


def axes_unseen(kind):
    """An axes map result without a map, analysed by this repository's code: a sensor that did not
    move ("still"), a move of 10 mm/s at 200 mm/s2 ("slow"), a sensor that moves with X only ("one")."""
    import importlib.util
    root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
    sys.path.insert(0, root)
    spec = importlib.util.spec_from_file_location("axes_signals", os.path.join(root, "tests", "test_axes_seen.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return json.loads(json.dumps(mod.result(**{"still": {"moves_with": ""}, "slow": {"speed": 10., "accel": 200.},
                                               "one": {"moves_with": "x"}}[kind])))


def write_runs():
    """The three runs, analysed by the code in this repository."""
    import numpy as np
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    from motioncal import runs
    root = os.path.join(DATA, "runs")
    klipper = KLIPPER if os.path.isdir(KLIPPER) else None

    def fresh(rid, src, tests, raw=()):
        dst = os.path.join(root, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(os.path.join(dst, runs.RAW))
        for name in raw:
            shutil.copy(os.path.join(root, src, runs.RAW, name), os.path.join(dst, runs.RAW, name))
        meta = json.load(open(os.path.join(root, src, "meta.json")))
        meta["run_id"] = rid
        meta["tests"] = meta["done"] = list(tests)
        return dst, meta

    # -- the real recordings, belts / axes / sweep maps by this version
    src = "20261218-072517"
    dst, meta = fresh(REAL, src, ["axes", "belts"], ["axes_adxl345.npz", "shaper_a_adxl345.npz", "shaper_b_adxl345.npz"])
    meta["belt_repeats"] = 1
    res = {"run_id": REAL, "analyzed": 0, "analysis_version": "0.41.0", "errors": [],
           "axes": runs.analyze_axes(dst, meta), "belts": runs.analyze_belts(dst, meta, klipper),
           "belts_sensors": None, "sweep_maps": runs.analyze_sweep_maps(dst, meta)}
    runs.write_json(os.path.join(dst, "meta.json"), meta)
    runs.write_json(os.path.join(dst, "results.json"), res)
    shutil.rmtree(os.path.join(dst, runs.RAW))

    # -- test signals: a 5-135 Hz sweep at 2 Hz/s through known resonances
    rate = 3200.
    def sweep(modes, seed):
        rng = np.random.default_rng(seed)
        t = np.arange(0, 65., 1 / rate)
        drive = 60. * (5. + 2. * t) * np.sin(2 * np.pi * (5. * t + t * t))
        f = np.fft.rfftfreq(len(t), 1 / rate)
        h = sum(g * f0 * f0 / (f0 * f0 - f * f + 2j * z * f0 * f) for f0, z, g in modes)
        y = np.fft.irfft(np.fft.rfft(drive) * h, len(t))
        xyz = np.column_stack([y / np.sqrt(2), y / np.sqrt(2), np.full_like(y, 9810.)]) + rng.normal(0, 300., (len(t), 3))
        return 500. + t, xyz.astype(np.float32)
    dst, meta = fresh(SYNTH, src, ["belts"])
    meta["belt_repeats"] = 1
    for axis, modes, seed in (("b", [(70., .06, 1.), (110., .05, .25)], 1),            # belt A
                              ("a", [(76., .06, 1.), (110., .05, .25)], 2)):           # belt B
        t, xyz = sweep(modes, seed)
        runs.save_npz(os.path.join(dst, runs.RAW, "shaper_%s_adxl345.npz" % axis), {"t": t, "xyz": xyz},
                      {"chip": "adxl345", "axis": axis, "repeat": 1, "fmin": 5., "fmax": 135.,
                       "accel_per_hz": 60., "hz_per_sec": 2.})
    res = {"run_id": SYNTH, "analyzed": 0, "analysis_version": "0.41.0", "errors": [],
           "belts": runs.analyze_belts(dst, meta, klipper), "belts_sensors": None,
           "sweep_maps": runs.analyze_sweep_maps(dst, meta)}
    runs.write_json(os.path.join(dst, "meta.json"), meta)
    runs.write_json(os.path.join(dst, "results.json"), res)
    shutil.rmtree(os.path.join(dst, runs.RAW))

    # -- a stored input shaper result, with the X sweep's map added
    dst, meta = fresh(SHAPER, src, ["shaper_x", "shaper_y"], ["shaper_x_adxl345.npz"])
    old = json.load(open(os.path.join(root, src, "results.json")))
    res = {k: old[k] for k in ("analyzed", "analysis_version", "shaper", "errors") if k in old}
    res["run_id"] = SHAPER
    path = os.path.join(dst, runs.RAW, "shaper_x_adxl345.npz")
    data, info = runs.load_npz(path)
    t, xyz = runs.sweep_window(data["t"], data["xyz"], info)
    keep = (t < t[0] + 40.) | (t >= t[0] + 43.)         # 3 s of samples lost
    info.pop("plan", None)
    runs.save_npz(path, {"t": t[keep], "xyz": np.asarray(xyz)[keep]}, info)
    res["sweep_maps"] = runs.analyze_sweep_maps(dst, meta)
    runs.write_json(os.path.join(dst, "meta.json"), meta)
    runs.write_json(os.path.join(dst, "results.json"), res)
    shutil.rmtree(os.path.join(dst, runs.RAW))
    return json.load(open(os.path.join(root, REAL, "results.json")))


PIXEL = """([sel, fx, fy]) => {const cv = document.querySelector(sel); const d = cv.getContext('2d').getImageData(
  Math.round(fx * cv.width), Math.round(fy * cv.height), 1, 1).data; return [d[0], d[1], d[2], d[3]]}"""
CSSRGB = """(name) => {const c = document.createElement('canvas').getContext('2d'); c.fillStyle =
  getComputedStyle(document.getElementById('scr')).getPropertyValue(name).trim(); const n = parseInt(c.fillStyle.slice(1), 16);
  return [n >> 16 & 255, n >> 8 & 255, n & 255]}"""
STRONGEST = """(sel) => {const cv = document.querySelector(sel), w = cv.width, h = cv.height,
  d = cv.getContext('2d').getImageData(50, 10, w - 60, h - 34).data; const lo = %s, hi = %s; let best = 0;
  const along = (i) => {let s = 0, n = 0; for (let k = 0; k < 3; k++) {s += (d[i + k] - lo[k]) * (hi[k] - lo[k]); n += (hi[k] - lo[k]) ** 2} return s / n};
  for (let i = 0; i < d.length; i += 4) best = Math.max(best, along(i)); return best}"""


async def new_in_0410(b, check, real):
    """What 0.41.0 added to the Belts and Input shaper tabs and the axes card."""
    pg = await b.new_page(viewport={"width": 1240, "height": 900})
    errs = []
    pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
    pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text and errs.append(m.text))
    await pg.goto(URL)
    await pg.wait_for_timeout(2500)
    await pg.click("nav button[data-tab=belts]")
    await pg.wait_for_timeout(1500)
    sel = pg.locator("#t-belts select").first

    # -- the real recordings: one path 2.1x as strong, the peaks in place
    await sel.select_option(REAL)
    await pg.wait_for_timeout(1500)
    t = await pg.locator("#t-belts").inner_text()
    r = real["belts"]["adxl345"]
    a = r["arithmetic"]
    head = await pg.locator("#t-belts .card h2").first.inner_text()
    # 0.44.0 (finding 38): a run analysed by this repository carries the new rating, which is the headline; the old
    # compatibility score stays as a second line and its arithmetic is named as the old score's
    rated = isinstance(r.get("rating"), dict)
    check(r["verdict"] == "Good" and head.startswith(r["rating"]["verdict"] if rated else "Good") and abs(r["health"] - 56.297) < 0.01,
          "real run: old score Good, 56.3, as 0.40.3 rates it (%.2f); headline %r" % (r["health"], head))
    # 0.44.0 (owner's decision): the card shows the rating and one sentence; the workings are in one closed toggle, and
    # nothing about the earlier score is on the card
    NOWORK = ("Old compatibility", "comes about", "Without the level difference", "Level:", "Pearson", "earlier version of the rules")
    if rated:
        g = r["rating"]
        sc = g.get("score")
        check((sc is None and "no rating" in head) or (sc is not None and ("rating %d" % int(round(sc))) in head),
              "real run: the headline gives the rating's number (%r)" % sc)
        check((await pg.locator("#t-belts [data-rating-text]").first.inner_text()).strip() == g["text"], "real run: the rating's sentence under the headline")
        det = pg.locator("#t-belts details[data-rating-how]")
        check(await det.count() == 1 and await det.first.get_attribute("open") is None
              and (await det.first.locator("summary").inner_text()).strip() == "How this rating is worked out"
              and not await pg.locator("#t-belts [data-rating-terms]").first.is_visible(), "real run: the workings are in one closed toggle")
        await det.first.locator("summary").click(); await pg.wait_for_timeout(150)
        n_terms = await pg.locator("#t-belts [data-rating-terms] tr").count()
        check(n_terms == len(g.get("terms") or []) + 1 and await pg.locator("#t-belts [data-rating-terms]").first.is_visible()
              and (await pg.locator("#t-belts [data-rating-sum]").first.inner_text()).strip() == (g.get("sum") or ""),
              "real run: opened, it lists one row per term (%d) and the arithmetic" % n_terms)
        await det.first.locator("summary").click()
        check(await pg.locator("#t-belts [data-new-rating]").count() == 0, "real run: no line about another score on a rated run")
    card = await pg.locator("#t-belts .card[data-help=be_result]").first.inner_text()
    check(not any(w in card for w in NOWORK) and await pg.locator("#t-belts [data-how], #t-belts [data-without], #t-belts [data-level], #t-belts [data-old-score]").count() == 0
          and "Compare only tests made the same way" in card, "real run: nothing about how an earlier score was made; the test line stays")
    # rating version 2: the table and the chart's lines show the peaks the rating went by (rating.pairs / lone / marks)
    g = r["rating"]
    heads = [h.strip() for h in await pg.locator("#t-belts table[data-rating-peaks] th").all_inner_texts()]
    rows = await pg.locator("#t-belts table[data-rating-peaks] tr").count() - 1
    cells = [c.strip() for c in await pg.locator("#t-belts table[data-rating-peaks] td").all_inner_texts()]
    p1 = g["pairs"][0]
    check(heads == ["Peak pair", "A Hz", "B Hz", "Δ Hz (B − A)", "height (of each belt's tallest)"]
          and rows == len(g["pairs"]) + len(g.get("lone") or []) and cells[0] == str(p1["short"]) and cells[1] == "%.1f" % p1["a_hz"]
          and cells[2] == "%.1f" % p1["b_hz"] and cells[3].lstrip("+") == ("%.1f" % p1["gap_hz"]).lstrip("+"),
          "real run: the peak table lists the rating's own peaks (%d rows): %s" % (rows, cells[:5]))
    marks = await pg.evaluate("r => beltMarks(r)", r)
    check(marks == [[m["hz"], m["text"]] for m in g["marks"]] and isinstance(g["score"], int) and g.get("version") == 2,
          "real run: the chart's lines are the rating's marks; the score is a whole number (%r)" % g["score"])
    warns = " | ".join(await pg.locator("#t-belts p.warn").all_inner_texts())
    check("responds" not in warns and "level" not in warns.lower(), "real run: the level difference is not shown as a warning")
    check(await pg.locator("#t-belts [data-oldscore], #t-belts [data-earlier-rules]").count() == 0, "real run: no line about other rules")
    check("undefined" not in t and "NaN" not in t, "real run: no stray text")

    # -- compared with a run that 0.40.3 scored: the same rule, so no warning
    before = pg.locator("#t-belts select").nth(1)
    await before.select_option("20261220-073200")
    await pg.wait_for_timeout(1500)
    t = await pg.locator("#t-belts").inner_text()
    # (0.44.0: the earlier run is rated from its stored curves, so its line gives that rating)
    check(re.search(r"Before \(20261220-073200\): \w[\w ]*, rating \d+", t) is not None and await pg.locator("#t-belts [data-rulesdiff]").count() == 0
          and "different versions of the rules" not in t, "before a run scored by 0.40.3: the two ratings are like for like, no warning")
    # two results that both show the score stored with them and carry different rule identifiers: the warning stays
    await pg.evaluate("""async () => {const a = await beltData("20261220-073200"), b = await beltData("%s"); window._keep = [JSON.stringify(a.results.belts), JSON.stringify(b.results.belts)];
      Object.values(a.results.belts).forEach(r => {delete r.rating; r.rating_note = "n"; r.scoring = "motioncal-4"});
      Object.values(b.results.belts).forEach(r => {delete r.rating; r.rating_note = "n"}); await renderBelts()}""" % REAL)
    await pg.wait_for_timeout(700)
    rd = pg.locator("#t-belts [data-rulesdiff]")
    rdt = (await rd.first.inner_text()) if await rd.count() else ""
    check(await rd.count() == 1 and "scored by different versions of the rules" in rdt and "need not be a change in the belts" in rdt
          and "MOTIONCAL_ANALYZE RUN=20261220-073200" in rdt and "RUN=%s" % REAL not in rdt,
          "two stored scores by different rules: the page says they are not like for like: %s" % rdt)
    await pg.evaluate("""async () => {(await runData("20261220-073200")).results.belts = JSON.parse(window._keep[0]); (await runData("%s")).results.belts = JSON.parse(window._keep[1])}""" % REAL)
    await pg.locator("#t-belts select").first.select_option(REAL)
    await pg.wait_for_timeout(1200)
    before = pg.locator("#t-belts select").nth(1)
    await before.select_option("")
    await pg.wait_for_timeout(1200)

    # -- its sweep maps: collapsed, then two canvases
    det = pg.locator("#t-belts details.swm")
    check(await det.count() == 1 and not await det.evaluate("d => d.open")
          and await pg.locator("#t-belts canvas.swm-cv").count() == 0, "sweep map: one block per belt result, collapsed, nothing drawn yet")
    check((await det.locator("summary").inner_text()).strip() == "Sweep map", "sweep map: it is called 'Sweep map'")
    await det.locator("summary").click()
    await pg.wait_for_selector("#t-belts canvas.swm-cv")
    body = await det.inner_text()
    check(await pg.locator("#t-belts canvas.swm-cv").count() == 2 and "Belt A (+X−Y)" in body and "Belt B (+X+Y)" in body
          and "run 1" not in body, "sweep map: one map per belt sweep, named")
    check("MotionCal draws no verdict from it" in body and "The rising line is the sweep itself" in body, "sweep map: says what it is and that it is no verdict")
    check("weaker → stronger" in body and "10,000-fold" in body and "hatched: no data" in body, "sweep map: the colour scale is explained under it")
    a = '#t-belts canvas.swm-cv[data-swm="b|adxl345|1"]'
    await pg.click("#t-belts details.swm [data-swm-help]")
    helptext = await det.inner_text()
    check("Reading a sweep map" in helptext and "A band that stays at one frequency" in helptext and "A hatched stripe" in helptext
          and "A kink or a step" in helptext and "What it cannot tell" in helptext, "sweep map: the help says how to read it")
    await pg.click("#t-belts details.swm .helpbox .hx")
    check(await pg.locator("#t-belts details.swm .helpbox").count() == 0, "sweep map: the help closes again")
    await pg.locator(a).scroll_into_view_if_needed()
    box = await pg.locator(a).bounding_box()
    await pg.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.6)
    await pg.wait_for_timeout(200)
    read = await pg.locator("#t-belts .swm-one .swm-read").first.inner_text()
    check(read.startswith("At ") and " s, " in read and " Hz: " in read and "of the strongest" in read, "sweep map: pointing at a cell reads it: %s" % read)
    # review of 0.41.0: above 100 Hz the row's edges were rounded to whole Hz ("140 to 143 Hz" for 140 to 142.5)
    await pg.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.3)
    await pg.wait_for_timeout(200)
    read = await pg.locator("#t-belts .swm-one .swm-read").first.inner_text()
    check(", 140.0 to 142.5 Hz: " in read, "sweep map: a row above 100 Hz is read with its true edges: %s" % read)
    how = await pg.evaluate("""() => [beltHow({arithmetic: {similarity_pct: 90.4, level_factor: 0.68, pairs: 2, pair_factor: 1,
        unpaired: [{points: 9.3, belt: "B", hz: 128}], result: 52.1}}),
      beltHow({arithmetic: {similarity_pct: 92.8, level_factor: 0.70, pairs: 3, pair_factor: 2/3, unpaired: [], result: 43.0}}),
      beltHow({arithmetic: {similarity_pct: 98.1, level_factor: 1, pairs: 3, pair_factor: 2/3, unpaired: [], result: 65.4}})]""")
    check(how[0] == "90.4 % similarity × 0.68 (level difference) − 9.3 (lone peak, belt B, 128 Hz) = 52"
          and how[1] == "92.8 % similarity × 0.70 (level difference) × 2/3 (3 peak pairs) = 43"
          and how[2] == "98.1 % similarity × 2/3 (3 peak pairs) = 65", "arithmetic line: as 0.40.3 words it: %s" % how)
    for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
        await pg.evaluate("setTheme('%s')" % theme)
        await pg.wait_for_selector(a)
        await pg.wait_for_timeout(500)
        check(await det.evaluate("d => d.open") is not None and await pg.locator("#t-belts details.swm").evaluate("d => d.open"),
              "%s: the sweep map stays open when the theme changes" % theme)
        lo, hi = await pg.evaluate(CSSRGB, "--inset"), await pg.evaluate(CSSRGB, "--s1")
        corner = await pg.evaluate(PIXEL, [a, 0.9, 0.12])           # late and high above the sweep: quiet
        strong = await pg.evaluate(STRONGEST % (json.dumps(lo), json.dumps(hi)), a)
        check(max(abs(corner[i] - lo[i]) for i in range(3)) < 60 and strong > 0.9,
              "%s: quiet cells near the card's well colour, the strongest cell the first series colour (%s, %.2f)" % (theme, corner, strong))
        if SHOTS:
            await pg.locator("#t-belts .card").first.screenshot(path="%s/belts-sweepmap-%s.png" % (SHOTS, theme))
    await pg.evaluate("setTheme('instrument')")
    await pg.wait_for_timeout(800)

    # -- test signals: 6 Hz apart, and samples missing from belt B
    sel = pg.locator("#t-belts select").first
    await sel.select_option(SYNTH)
    await pg.wait_for_timeout(1500)
    t = await pg.locator("#t-belts").inner_text()
    head6 = await pg.locator("#t-belts .card h2").first.inner_text()
    check(head6.startswith("Check tension") and "rating " in head6 and "tension" in (await pg.locator("#t-belts [data-rating-text]").first.inner_text())
          and not any(w in t for w in NOWORK), "6 Hz apart: Check tension, said in the sentence, no workings on the card: %s" % head6)
    if SHOTS:
        await pg.locator("#t-belts .card").first.screenshot(path="%s/belts-6hz.png" % SHOTS)

    # -- a result stored by 0.40.3
    await sel.select_option("20261220-073200")
    await pg.wait_for_timeout(1500)
    t = await pg.locator("#t-belts").inner_text()
    check(await pg.locator("#t-belts [data-rating-stored]").count() >= 1 and not any(w in t for w in NOWORK)
          and await pg.locator("#t-belts details[data-rating-how]").count() >= 1,
          "a result stored by 0.40.3: rated from its stored curves, shown like a new run")
    await pg.locator("#t-belts details.swm summary").first.click()
    await pg.wait_for_timeout(300)
    old = await pg.locator("#t-belts details.swm").first.inner_text()
    check("analysed before 0.41.0, so it has no sweep map" in old and "MOTIONCAL_ANALYZE RUN=20261220-073200" in old
          and await pg.locator("#t-belts canvas.swm-cv").count() == 0, "old result: the sweep map block says how to get one")
    check("undefined" not in t and "NaN" not in t and "undefined" not in old, "old result: no stray text")
    heads = await pg.locator("#t-belts .card table").last.locator("th").all_inner_texts()
    check(await pg.locator("#t-belts table[data-rating-peaks]").count() >= 1 or "Δ Hz" in [h.strip() for h in heads],
          "old result: rated from its stored curves, the peak table is the rating's (or its stored pairs)")
    # review of 0.41.0 (S4): "analysed before 0.41.0" was also said when a 0.41.0 analysis had failed to make the
    # maps; and (S1) Klipper leaves the maps out while the printer moves. Three reasons, three sentences.
    why = await pg.evaluate("""() => {const box = (results) => {const d = sweepMapBox({results}, "20270107-100009", [{axis: "x", chip: "adxl345", repeat: 1}]);
        d.open = true; d.dispatchEvent(new Event("toggle")); const n = d.querySelector("[data-swm-none]"); return [n && n.dataset.swmNone, d.textContent]};
      return [box({analysis_version: "0.41.0", sweep_maps: null, errors: ["sweep_maps: cannot reshape array"]}),
              box({analysis_version: "0.41.0", sweep_maps: null, errors: []}),
              box({analysis_version: "0.41.0", sweep_maps: null, sweep_maps_left_out: true}),
              box({analysis_version: "0.40.3"})]}""")
    check(why[0][0] == "failed" and "could not be made when this run was analysed (cannot reshape array)" in why[0][1]
          and "before 0.41.0" not in why[0][1] and "MOTIONCAL_ANALYZE RUN=20270107-100009" in why[0][1]
          and why[1][0] == "failed" and "analysed." in why[1][1] and "undefined" not in why[1][1],
          "sweep map: a 0.41.0 analysis that failed to make the maps is not called 'before 0.41.0': %s" % why[0][1])
    check(why[2][0] == "moving" and "left out while the printer is moving" in why[2][1] and "before 0.41.0" not in why[2][1]
          and why[3][0] == "old" and "analysed before 0.41.0" in why[3][1], "sweep map: left out while moving, and a result from before 0.41.0, each say so")

    # -- Input shaper tab: one call inside the axis card
    await pg.click("nav button[data-tab=shaper]")
    await pg.wait_for_timeout(1500)
    await pg.locator("#t-shaper select").first.select_option(SHAPER)
    await pg.wait_for_timeout(1500)
    dets = pg.locator("#t-shaper details.swm")
    check(await dets.count() == 2 and not await dets.first.evaluate("d => d.open"), "input shaper: a collapsed sweep map under each axis")
    await dets.nth(0).locator("summary").click()
    await dets.nth(1).locator("summary").click()
    await pg.wait_for_timeout(500)
    xsel = '#t-shaper canvas.swm-cv[data-swm="x|adxl345|1"]'
    check(await pg.locator(xsel).count() == 1, "input shaper: the X sweep is drawn")
    seconds = real["sweep_maps"]["a|adxl345|1"]["seconds"]
    check("columns have no data" in await dets.nth(0).inner_text(), "missing samples: the map says how many columns are empty")
    await pg.locator(xsel).scroll_into_view_if_needed()
    box = await pg.locator(xsel).bounding_box()
    check(abs(box["width"] - 760) < 1, "wide page: the map is drawn 760 px wide (%.0f)" % box["width"])
    await pg.mouse.move(box["x"] + box["width"] * (46 + (41.5 / seconds) * 706) / 760., box["y"] + box["height"] * 0.5)
    await pg.wait_for_timeout(200)
    read = await dets.nth(0).locator(".swm-read").inner_text()
    check("no data (samples missing in this stretch)" in read, "missing samples: the empty stripe is where they were lost (40 to 43 s): %s" % read)
    check("No sweep map for this recording" in await dets.nth(1).inner_text(), "input shaper: an axis without a map says so")
    if SHOTS:
        await dets.nth(0).screenshot(path="%s/shaper-sweepmap.png" % SHOTS)
    await pg.locator("#t-shaper select").first.select_option("20261218-090000")
    await pg.wait_for_timeout(1500)
    await pg.locator("#t-shaper details.swm summary").first.click()
    await pg.wait_for_timeout(300)
    check("analysed before 0.41.0" in await pg.locator("#t-shaper details.swm").first.inner_text(), "input shaper, old result: says how to get a map")

    # -- the axes map card: mounting tilt
    await pg.click("nav button[data-tab=overview]")
    await pg.wait_for_timeout(2500)
    tilt = pg.locator("#t-overview [data-tilt]")
    txt = (await tilt.first.inner_text()) if await tilt.count() else ""
    tl = real["axes"]["adxl345"]["tilt"]
    check(await tilt.count() == 1 and ("Mounting tilt against the printer's axes: X %.1f° (± %.1f°), Y %.1f° (± %.1f°), Z %.1f° (worked out from X and Y)."
                                       % (tl["axes"]["x"]["deg"], tl["axes"]["x"]["uncertainty_deg"], tl["axes"]["y"]["deg"],
                                          tl["axes"]["y"]["uncertainty_deg"], tl["axes"]["z"]["deg"])) in txt
          and "Every reading is within its ±: square as far as this test can tell." in txt and tl["square"]
          and tl["axes"]["x"]["uncertainty_deg"] == 2.5 and tl["axes"]["x"]["noise_deg"] < 1.0, "axes map: the tilt line: %s" % txt)
    check(abs(tl["axes"]["x"]["deg"] - 2.0) < 0.2 and abs(tl["axes"]["y"]["deg"] - 1.5) < 0.2 and not tl["matters"]
          and await pg.locator("#t-overview [data-tilt-note]").count() == 0, "axes map: about 2 degrees on the real printer, no note")
    card = await pg.evaluate("""() => axesHtml({chip: {result: "ok", current: "x, y, z", suggested: "x,y,z", change_needed: false, tilt: {
        axes: {x: {deg: 9.4, uncertainty_deg: 0.5, computed: false}, y: {deg: 0.9, uncertainty_deg: 0.5, computed: false}, z: {deg: 9.4, computed: true}},
        share: 0.163, matters: true, note: "the sensor sits tilted about 9° from the printer's axes, so up to 16 % of the motion along one axis shows up on another"}}})""")
    check('data-tilt-note' in card and "The sensor sits tilted about 9°" in card and "Correct" in card and "undefined" not in card,
          "axes map: a large tilt adds a note and leaves 'Correct' as it is")
    check("At most 16 % of one axis' motion shows on another." in card and "square as far as" not in card, "axes map: a tilt outside its ± is not called square")
    plain = await pg.evaluate("""() => axesHtml({chip: {result: "ok", current: "x, y, z", suggested: "x,y,z", change_needed: false}})""")
    check("data-tilt" not in plain and "undefined" not in plain, "axes map, old result: no tilt line, nothing stray")
    # 0.41.0: no map from noise. The three answers without a map, analysed by this version, as the card shows them
    for kind, words in (("still", ["Neither the X nor the Y move was seen. The sensor did not see the toolhead move.", "mounted on the part that moves", "the right sensor"]),
                        ("slow", ["Neither the X nor the Y move was seen. The 10 mm/s move is too slow", "AXES_SPEED, usually 60", "AXES_ACCEL, now 200 mm/s²"]),
                        ("one", ["Only the X move was seen, not the Y move. A sensor that moves with one axis only cannot give the map for both", "was not checked"])):
        none = await pg.evaluate("(r) => axesHtml({chip: r})", axes_unseen(kind))
        check("No answer" in none and all(w in none for w in words) and not any(w in none for w in ("Correct", "Needs changing", "undefined", "NaN", "null")),
              "axes map, %s: says why there is no map" % kind)
    none = await pg.evaluate("""() => axesHtml({chip: {result: "unable to determine", reason: "two printer axes read on the same measured axis", suggested: null, warnings: []}})""")
    check("No answer" in none and "the test could not tell the axes apart" in none and "two printer axes" not in none, "axes map, old result without a map: worded as before")
    # review of 0.41.0: a toolhead that rocks when it speeds up reads as tilt (about 2 degrees on a square
    # sensor in test signals) and the ± figure does not cover it; the help has to say so
    axes_help = await pg.evaluate("() => HELP.ov_axes.h")
    check("at least half its speed" in axes_help and "at least three times what the sensor's own noise" in axes_help and "Both limits are MotionCal's own choice" in axes_help
          and "whose bed makes the Y moves" in axes_help, "axes map help: when a move counts as seen, and whose choice that is")
    check("never below 2.5°" in axes_help and "rocks" in axes_help and "not as a promise" in axes_help and "MotionCal's own choice" in axes_help
          and "surely" not in axes_help and "more than its ± above 5.7°" in axes_help,
          "axes map help: says where the ± comes from and that it is no promise")
    belt_help = await pg.evaluate("() => HELP.be_result.h")
    # 0.44.0: short: what the rating means, the bands, what to do; the thresholds at the end under "The details"
    check("85 and up reads Excellent" in belt_help and "Check tension" in belt_help and "Check the belts" in belt_help and "Runs disagree" in belt_help
          and belt_help.index("The details.") > belt_help.index("What to do.") and "3 Hz apart at 60 Hz costs 15 points" in belt_help[belt_help.index("The details."):]
          and "share of the frequency" in belt_help and "as much as a pair moved far apart" in belt_help and "match in shape and in level" in belt_help and "MotionCal's own choice" in belt_help and "compatibility" not in belt_help.lower()
          and "Wobblescope" not in belt_help and "Without the level difference" not in belt_help,
          "belt help: what the rating means, the bands, what to do; the details last; no earlier score")
    swm_help = await pg.evaluate("() => HELP.sweep_map.h")
    check("A short loss can be invisible here" in swm_help and "less than about a second" in swm_help and "line about lost samples" in swm_help,
          "sweep map help: short losses may not show; the lost-samples line is the place to look")
    check(errs == [], "no page errors %s" % (errs or ""))
    await pg.close()


async def on_a_phone(b, check):
    """Review of 0.41.0 (S3): at phone width the sweep map was a 760 px picture shown 318 px wide, its 11 px labels
    under 5 px. It is now drawn at the width it is shown at, times the screen's pixel ratio, and again on resize."""
    ctx = await b.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True, has_touch=True)
    pg = await ctx.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
    pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text and errs.append(m.text))
    await pg.goto(URL)
    await pg.wait_for_timeout(2500)
    await pg.evaluate("() => document.querySelector('nav button[data-tab=belts]').click()")
    await pg.wait_for_timeout(1500)
    await pg.locator("#t-belts select").first.select_option(REAL)
    await pg.wait_for_timeout(1500)
    await pg.locator("#t-belts details.swm summary").click()
    a = '#t-belts canvas.swm-cv[data-swm="b|adxl345|1"]'
    await pg.wait_for_selector(a)
    await pg.wait_for_timeout(600)
    SIZE = """(sel) => {const cv = document.querySelector(sel), b = cv.getBoundingClientRect();
      return {w: b.width, h: b.height, pw: cv.width, ph: cv.height, dpr: window.devicePixelRatio, lw: cv._w, lh: cv._h,
              over: document.documentElement.scrollWidth - window.innerWidth}}"""
    INK = """(sel) => {const cv = document.querySelector(sel), dpr = cv._dpr, d = cv.getContext('2d').getImageData(0, 0, Math.round(40 * dpr), cv.height).data;
      const bg = [d[0], d[1], d[2], d[3]]; let top = 1e9, bottom = -1, rows = new Set();
      for (let i = 0; i < d.length; i += 4) {if (Math.abs(d[i] - bg[0]) + Math.abs(d[i + 1] - bg[1]) + Math.abs(d[i + 2] - bg[2]) + Math.abs(d[i + 3] - bg[3]) > 90)
        rows.add(Math.floor(i / 4 / Math.round(40 * dpr)))}
      const r = [...rows].sort((x, y) => x - y); let best = 0, run = 0; for (let k = 0; k < r.length; k++) {run = k && r[k] === r[k - 1] + 1 ? run + 1 : 1; best = Math.max(best, run)}
      return best / dpr}"""
    s = await pg.evaluate(SIZE, a)
    check(s["dpr"] == 3 and s["w"] < 380 and abs(s["pw"] - round(s["lw"] * 3)) <= 1 and abs(s["lw"] - s["w"]) <= 1 and abs(s["lh"] - s["h"]) <= 1,
          "phone: the map is drawn for the width it is shown at, times the pixel ratio (%.0f px shown, %d px drawn)" % (s["w"], s["pw"]))
    check(s["h"] >= 170 and s["over"] <= 0, "phone: tall enough to read (%.0f px) and nothing runs off the page" % s["h"])
    tall = await pg.evaluate(INK, a)
    check(6.5 <= tall <= 12, "phone: the frequency labels are 11 px type on the screen (tallest run of ink %.1f CSS px)" % tall)
    box = await pg.locator(a).bounding_box()
    await pg.locator(a).scroll_into_view_if_needed()
    box = await pg.locator(a).bounding_box()
    await pg.locator(a).dispatch_event("pointermove", {"clientX": box["x"] + box["width"] * 0.5, "clientY": box["y"] + box["height"] * 0.3, "bubbles": True})
    await pg.wait_for_timeout(200)
    read = await pg.locator("#t-belts .swm-one .swm-read").first.inner_text()
    check(read.startswith("At ") and " Hz: " in read, "phone: pointing at a cell still reads the right cell: %s" % read)
    for theme in ("instrument", "slate", "titanium", "duotone", "machined", "clean"):
        await pg.evaluate("setTheme('%s')" % theme)
        await pg.wait_for_selector(a)
        await pg.wait_for_timeout(500)
        t = await pg.evaluate(SIZE, a)
        lo, hi = await pg.evaluate(CSSRGB, "--inset"), await pg.evaluate(CSSRGB, "--s1")
        strong = await pg.evaluate("""([sel, lo, hi]) => {const cv = document.querySelector(sel), dpr = cv._dpr, d = cv.getContext('2d').getImageData(
            Math.round(50 * dpr), Math.round(10 * dpr), cv.width - Math.round(60 * dpr), cv.height - Math.round(34 * dpr)).data; let best = 0;
          for (let i = 0; i < d.length; i += 4) {let s = 0, n = 0; for (let k = 0; k < 3; k++) {s += (d[i + k] - lo[k]) * (hi[k] - lo[k]); n += (hi[k] - lo[k]) ** 2} best = Math.max(best, s / n)}
          return best}""", [a, lo, hi])
        check(abs(t["pw"] - round(t["lw"] * 3)) <= 1 and strong > 0.9, "phone, %s: drawn sharp, the sweep line in the first series colour (%.2f)" % (theme, strong))
        if SHOTS:
            await pg.locator("#t-belts details.swm").screenshot(path="%s/belts-sweepmap-phone-%s.png" % (SHOTS, theme))
    await pg.evaluate("setTheme('instrument')")
    await pg.wait_for_selector(a)
    await pg.wait_for_timeout(500)
    # turned on its side: wider, and drawn again
    await pg.set_viewport_size({"width": 844, "height": 390})
    await pg.wait_for_timeout(800)
    w = await pg.evaluate(SIZE, a)
    check(w["w"] > s["w"] + 150 and abs(w["pw"] - round(w["lw"] * 3)) <= 1 and abs(w["lw"] - w["w"]) <= 1,
          "phone turned: the map is drawn again for the new width (%.0f px shown, %d px drawn)" % (w["w"], w["pw"]))
    check(errs == [], "phone: no page errors %s" % (errs or ""))
    await ctx.close()


async def main():
    fails = []
    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)
    real = write_runs() if DATA else None
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        if real:
            await new_in_0410(b, check, real)
            await on_a_phone(b, check)
        for scheme in ("light", "dark"):
            pg = await b.new_page(viewport={"width": 1240, "height": 900},
                                  color_scheme=scheme)
            errs = []
            pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
            # the MotionCal service is not running in this test: the page's
            # check for it fails by design
            pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text
                  and errs.append(m.text))
            await pg.goto(URL)
            await pg.wait_for_timeout(2500)
            await pg.click("nav button[data-tab=belts]")
            await pg.wait_for_timeout(1500)
            sel = pg.locator("#t-belts select").first
            # -- runs agree, two sensors
            await sel.select_option("20261220-073200")
            await pg.wait_for_timeout(1500)
            t = await pg.locator("#t-belts").inner_text()
            check("The sensors side by side" in t, scheme + ": sensor table shown")
            check("23 points apart" in t, scheme + ": sensor note")
            check(t.count("mean of 2 runs of each belt") == 2, scheme + ": both cards say mean of 2 runs")
            # 0.44.0: this older run is rated from its stored curves, so the arithmetic is named as the old score's
            check("comes about" not in t and "Old compatibility" not in t
                  and "rated from the curves stored with this run" in t, scheme + ": rated from the stored curves, no workings shown (ADXL)")
            check("Run against run" in t and "93 % or more counts as agreeing" in t, scheme + ": run against run line")
            check(await pg.locator("#t-belts [data-stab].warn").count() == 0, scheme + ": no warning when runs agree")
            check("Cross-belt comparison" in t, scheme + ": cross-belt chart shown when rated")
            if SHOTS:
                await pg.screenshot(path="%s/belts-agree-%s.png" % (SHOTS, scheme), full_page=True)
            # -- the sensors kept different recordings of a repeated sweep: "the same sweeps" is not said
            same = "All sensors recorded the same sweeps"
            await pg.evaluate("""async () => {const d = await runData("20261220-073200"), s = d.results.belts_sensors;
                window._bs = s; d.results.belts_sensors = Object.assign({}, s, {different_sweeps: true}); await renderBelts()}""")
            t2 = await pg.locator("#beltSensors").inner_text()
            await pg.evaluate("async () => {(await runData('20261220-073200')).results.belts_sensors = window._bs; await renderBelts()}")
            check(same in t and same not in t2 and "undefined" not in t2 and "false" not in t2 and same in await pg.locator("#beltSensors").inner_text(),
                  scheme + ": 'the same sweeps' is said only when it is true")
            sel = pg.locator("#t-belts select").first
            # -- runs disagree
            await sel.select_option("20261220-071500")
            await pg.wait_for_timeout(1500)
            t = await pg.locator("#t-belts").inner_text()
            check("Runs disagree" in t and "no rating" in t, scheme + ": no rating when runs disagree")
            check("health 0" not in t and "NaN" not in t and "null" not in t, scheme + ": no stray number")
            check(await pg.locator("#t-belts [data-stab].warn").count() == 1, scheme + ": run against run is a warning")
            # rating version 2: the rating's sentence says it; the earlier score's own remark is not beside it
            check("No rating" in t and "run by run this test scored" not in t, scheme + ": the rating's sentence, not the earlier score's remark")
            check("belt B (+X+Y), run 2" in t, scheme + ": every run drawn")
            check("Cross-belt comparison" not in t and "Peak pair" not in t, scheme + ": no findings from one run shown")
            check("The sensors side by side" not in t, scheme + ": no sensor table with one sensor")
            if SHOTS:
                await pg.screenshot(path="%s/belts-disagree-%s.png" % (SHOTS, scheme), full_page=True)
            # -- overview card
            await pg.click("nav button[data-tab=overview]")
            await pg.wait_for_timeout(2000)
            o = await pg.locator("#t-overview").inner_text()
            check("NaN" not in o and "null %" not in o, scheme + ": overview has no stray number")
            check(errs == [], scheme + ": no page errors %s" % (errs or ""))
            await pg.close()
        # -- the dialog
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        await pg.goto(URL)
        await pg.wait_for_timeout(2500)
        btn = pg.locator("button", has_text="Belts").filter(has_text="swept twice")
        check(await btn.count() >= 1, "belt test button says each belt is swept twice")
        await btn.first.click()
        await pg.wait_for_timeout(800)
        opt = pg.locator('#cfExtra [data-opt="brp"]')
        check(await opt.count() == 1, "dialog has 'Runs of each belt'")
        if await opt.count():
            labels = await opt.locator("option").all_text_contents()
            check(len(labels) == 4 and "printer setting" in labels[0], "choices: %s" % labels)
        if SHOTS:
            await pg.screenshot(path="%s/belts-dialog.png" % SHOTS)
        await b.close()
    print("ALL PASS" if not fails else "FAILED: %d" % len(fails))
    sys.exit(1 if fails else 0)

asyncio.run(main())
