"""0.41.0: the Phase correction tab with the new fields, and with results that
have none of them.

New in 0.41.0 (development notes 0.41.0, PHASE): the verification headline has a
95 % range; a harmonic that is larger with the correction on is named with
its direction, with advice; a calibration point that was measured twice is
marked in the grid.

The test writes two runs into its own copy of the mock printer's data, both
made by the code in this repository from runs the mock already holds:
  20270109-110000  verification 20261218-205531 again, its passes changed so
                   that the 1st harmonic is half again as large in the +
                   direction with the correction on; statistics by
                   motioncal/phase/verify.py
  20270109-100000  calibration 20261218-203659 again, with one point judged
                   through calibrate.Point from strokes whose first is odd
                   (so it is measured twice and kept), one that stays
                   rejected after the second set, and one let in by the
                   scatter rule between two good points, where the value
                   filled in from those two is kept
The runs the mock already holds (stored by 0.5.1 and 0.6.12) show what the
page does with results that lack every new field.

  python3 test/web/phase_041.py PORT DATA_DIR [screenshot folder]
"""
import asyncio
import cmath
import copy
import json
import os
import shutil
import sys

from playwright.async_api import async_playwright

PORT = sys.argv[1] if len(sys.argv) > 1 else "8765"
DATA = sys.argv[2] if len(sys.argv) > 2 else ""
SHOTS = (sys.argv[3] if len(sys.argv) > 3 else "") or os.environ.get("MC_SHOTS") or ""
URL = "http://127.0.0.1:%s/motioncal/" % PORT
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, REPO)
VER_SRC, CAL_SRC = "20261218-205531", "20261218-203659"
VER_NEW, CAL_NEW = "20270109-110000", "20270109-100000"


def write_runs():
    from motioncal import runs
    from motioncal.phase import calibrate as cal, tables, verify as ver
    root = os.path.join(DATA, "runs")

    def fresh(rid, src, when):
        dst = os.path.join(root, rid)
        shutil.rmtree(dst, ignore_errors=True)
        os.makedirs(dst)
        meta = json.load(open(os.path.join(root, src, "meta.json")))
        meta.update(run_id=rid, version="0.41.0", created=when, finished=when + 500)
        runs.write_json(os.path.join(dst, "meta.json"), meta)
        return dst, json.load(open(os.path.join(root, src, "phase.json")))

    # -- the verification
    dst, pj = fresh(VER_NEW, VER_SRC, 1799492400.0)
    for name, r in pj["results"].items():
        for row in r["rows"]:
            x = row["dirs"].get("pos")
            if row["arm"] == "on" and x and name == "stepper_x":
                off = [q for q in r["rows"] if q["speed"] == row["speed"] and
                       q["repeat"] == row["repeat"] and q["arm"] == "off"]
                if off and off[0]["dirs"].get("pos"):
                    x["per_h"]["1"] = 1.5 * off[0]["dirs"]["pos"]["per_h"]["1"]
        rows, hs = r["rows"], r["harmonics"]
        prof = tables.MotorProfile.from_dict(r["profile"])
        r["harm"] = ver.summarize(rows, "harm_um", "harm_noise_um")
        r["broad"] = ver.summarize(rows, "broad_um")
        r["per_h"] = {str(h): ver.summarize(ver.harmonic_rows(rows, h), "x", "n") for h in hs}
        r["per_h_dir"] = {str(h): {d: ver.summarize(ver.harmonic_rows(rows, h, d), "x", "n")
                                   for d in tables.DIRS} for h in hs}
        r["findings"] = ver.harmonic_findings(
            r["per_h_dir"], both=r["per_h"],
            corrected=lambda h, d: any(p[1] or p[2] for p in prof.series(d, h)))
        r["built_by"] = "0.21.2" if name == "stepper_x" else "0.41.0"
        r["advice"] = ver.findings_advice(r["findings"], r["built_by"], "0.41.0")
    runs.write_json(os.path.join(dst, "phase.json"), pj)
    verification = json.load(open(os.path.join(dst, "phase.json")))["results"]

    # -- the calibration
    dst, pj = fresh(CAL_NEW, CAL_SRC, 1799488800.0)
    name = sorted(pj["results"])[0]
    r = pj["results"][name]
    period, G, D = r["period_mm"], 8000. * cmath.exp(0.8j), 600. * cmath.exp(2.2j)

    def judged(speed, h, strokes_off, wrong):
        """Point.summary() row of harmonic h from strokes a = D + G c, with
        the strokes named in strokes_off read wrong by that share of D."""
        pt = cal.Point(speed, "pos", [h], period)
        n = 0
        while True:
            c = pt.next_correction()
            if c is None:
                break
            a = D + G * c[h]
            if n in strokes_off:
                a += wrong * 1j * D * (1 if n % 2 else -1)
            pt.add(c, {h: (a, 4., 12.)})
            n += 1
        return pt.summary()["harmonics"][str(h)], n
    slow = r["points"]["pos"][0]
    kept, n_kept = judged(slow["speed"], 4, (0,), 0.3)
    lost, n_lost = judged(slow["speed"], 2, (0, 2, 5, 6), 0.6)
    slow["harmonics"]["4"], slow["harmonics"]["2"] = kept, lost
    slow["passes"] = max(n_kept, n_lost)

    def by_scatter(speed, h, left):
        """A point whose first stroke is odd by an amount the expected
        scatter of its strokes explains (so only the scatter rule lets it
        in); every pass with a correction then reads `left` of D."""
        pt = cal.Point(speed, "pos", [h], period, remeasure=False)
        Ds, n = 0.6 * D, 0
        while True:
            c = pt.next_correction()
            if c is None:
                break
            # (a second try reads worse than the first, so there is no third)
            a = Ds + G * c[h] if n < 4 else (left + 0.2 * (n - 4)) * Ds
            if n == 0:
                a += 0.3j * Ds
            pt.add(c, {h: (a, 4., abs(Ds) / 3.)})
            n += 1
        return pt.summary()["harmonics"][str(h)]
    # (2nd and 3rd speed, reverse direction: one halves the harmonic and
    # passes, but lies between two good points, so the filled-in value stays;
    # the other takes a third off and does not pass)
    r["points"]["neg"][1]["harmonics"]["2"] = by_scatter(r["points"]["neg"][1]["speed"], 2, 0.4)
    r["points"]["neg"][2]["harmonics"]["2"] = by_scatter(r["points"]["neg"][2]["speed"], 2, 0.65)
    r["kept_neighbours"] = cal.keep_neighbours(r["points"], r["harmonics"])
    r["by_scatter"] = cal.scatter_points(r["points"])
    r["remeasured"] = cal.remeasured_points(r["points"])
    r["extra_passes"] = 4
    r["expected"] = {d: cal.expected_reduction(r["points"][d]) for d in tables.DIRS}
    runs.write_json(os.path.join(dst, "phase.json"), pj)
    calibration = json.load(open(os.path.join(dst, "phase.json")))["results"]
    return verification, calibration, name


def flat(text):
    return " ".join(text.split())


async def main():
    fails = []

    def check(ok, what):
        print(("ok   " if ok else "FAIL ") + what)
        if not ok:
            fails.append(what)

    ver, calib, cal_motor = write_runs()
    vx = ver["stepper_x"]
    worse = [f for f in vx["findings"] if f["kind"] == "worse"]
    check([(f["h"], f["dir"]) for f in worse] == [(1, "pos")],
          "the written verification has the 1st harmonic worse in the + direction (%s)"
          % [(f["h"], f["dir"], f["kind"]) for f in vx["findings"]])
    rm = calib[cal_motor]["remeasured"]
    check([(x["h"], x["status"]) for x in rm] == [(2, "inconsistent probes"), (4, "accepted")],
          "the written calibration has two points measured twice, one kept (%s)"
          % [(x["h"], x["status"]) for x in rm])

    sc = calib[cal_motor]["by_scatter"]
    check([(x["h"], x["dir"], x["status"]) for x in sc] ==
          [(2, "neg", "neighbours' value kept"), (2, "neg", "no improvement")],
          "the written calibration has two points let in by the scatter rule, one passed and left to its neighbours (%s)"
          % [(x["h"], x["dir"], x["status"]) for x in sc])
    kn = calib[cal_motor]["kept_neighbours"]
    check([(x["h"], x["dir"], x["speed"]) for x in kn] == [(2, "neg", sc[0]["speed"])],
          "and it is listed as such (%s)" % kn)

    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        for scheme in ("light", "dark"):
            pg = await b.new_page(viewport={"width": 1240, "height": 1000}, color_scheme=scheme)
            errs = []
            pg.on("pageerror", lambda e: errs.append("pageerror: %s" % e))
            # the MotionCal service is not running in this test: the page's check for it fails by design
            pg.on("console", lambda m: m.type == "error" and "ERR_CONNECTION_REFUSED" not in m.text
                  and errs.append(m.text))
            await pg.goto(URL)
            await pg.wait_for_timeout(2000)
            await pg.click("nav button[data-tab=phase]")
            await pg.wait_for_timeout(1800)
            tab = pg.locator("#t-phase")
            txt = flat(await tab.inner_text())

            # ---- verification: range, made worse, not reduced
            ci = vx["harm"]["total_ci"]
            want = "Likely between %d and %d %% (95 %% interval over 3 repeats)." % (
                round(-100 * ci[1]), round(-100 * ci[0]))
            check(want in txt, scheme + ": the headline's range is shown (%s)" % want)
            cut = "motor vibration cut by %d %%" % round(-100 * vx["harm"]["total"])
            check(cut in txt, scheme + ": the headline itself is the stored figure (%s)" % cut)
            w = await tab.locator("[data-finding=worse]").all_inner_texts()
            check(len(w) == 1 and worse[0]["text"] in flat(w[0]) and "Made worse." in w[0],
                  scheme + ": the harmonic made worse is named with its direction (%r)" % (w[:1],))
            check(len(w) == 1 and vx["advice"] in flat(w[0]) and "built by MotionCal 0.21.2" in w[0]
                  and "ACTION=REBUILD" in w[0], scheme + ": with the advice and the version that built the table")
            ng = [f for f in vx["findings"] if f["kind"] != "worse"]
            n = await tab.locator("[data-finding=nogain]").all_inner_texts()
            check(len(n) >= (1 if ng else 0) and all(f["text"] in flat(" ".join(n)) for f in ng),
                  scheme + ": harmonics not reduced are listed, in grey (%d)" % len(ng))
            vy = ver.get("stepper_y")
            if vy is not None and not vy["findings"]:
                cards = await tab.locator(".card[data-help=ph_vercard]").all_inner_texts()
                ycard = [c for c in cards if c.startswith("stepper_y")]
                check(ycard and "Made worse" not in ycard[0] and "not reduced," not in ycard[0]
                      and "Likely between" in ycard[0],
                      scheme + ": a motor with nothing to report has the range and no finding")

            # ---- calibration: the mark in the grid, the line under it, the numbers table
            marks = tab.locator("td[data-remeasured]")
            check(await marks.count() == 2, scheme + ": two cells of the grid carry the mark (%d)" % await marks.count())
            cells = [flat(t) for t in await marks.all_inner_texts()]
            check(sorted(cells) == ["✓²", "✕²"], scheme + ": one kept, one left uncorrected (%s)" % cells)
            tip = await marks.first.get_attribute("title")
            check("Measured twice: the first four passes disagreed" in (tip or ""),
                  scheme + ": the cell's hover text says so")
            line = flat(await tab.locator("[data-twice]").first.inner_text())
            check(line == "² measured twice: 2 points where the first four passes disagreed, 1 of them "
                  "corrected after the second look (4 extra passes).", scheme + ": the line under the grid (%s)" % line)
            # ---- points let in by the scatter rule: the line, the hover text, the numbers table
            sline = flat(await tab.locator("[data-scatter]").first.inner_text())
            check(sline == "2 points whose test passes disagreed by no more than their scatter explains "
                  "had to halve the harmonic in a measured pass to be kept: 0 corrected, "
                  "1 left to the value filled in from the neighbouring speeds.",
                  scheme + ": the line about the points that had to halve the harmonic (%s)" % sline)
            tips = [t for t in await tab.locator("table.gridt td").evaluate_all("els=>els.map(e=>e.title||'')")
                    if "had to halve the harmonic" in t]
            check(len(tips) == 2, scheme + ": both cells say so on hover (%d)" % len(tips))
            lost = [t for t in tips if "Best pass with a correction" in t]
            want = "Best pass with a correction: %.3f µm; needed %.3f µm or less" % (sc[1]["tried_um"], sc[1]["need_um"])
            check(len(lost) == 1 and want in lost[0] and "did not help enough" in lost[0],
                  scheme + ": the one not kept gives its best pass and what was needed (%s)" % (lost[:1],))
            # ---- the point left to its neighbours: its own mark, a plain line, hover text, numbers
            said = "measured, but the value filled in from the neighbouring speeds was kept"
            ncell = [t for t in await tab.locator("table.gridt td").evaluate_all(
                "els=>els.map(e=>[e.innerText,e.title||'',e.className])") if t[0] == "↔"]
            want = "Its own correction left %.3f µm; the filled-in value leaves about %.3f µm" % (
                kn[0]["own_after_um"], kn[0]["after_um"])
            check(len(ncell) == 1 and said in ncell[0][1] and want in ncell[0][1] and "not measured)" in ncell[0][1]
                  # (the made-up strokes of this point follow another law than its neighbours: worse than uncorrected)
                  and ("g-warn" if kn[0]["after_um"] >= kn[0]["before_um"] else "g-ok") in ncell[0][2], scheme + ": one cell ↔ with both figures on hover (%s)" % ncell)
            fline = flat(await tab.locator("[data-filled]").first.inner_text())
            check(fline == "↔ 1 point was measured and passed, but lies between two good points, so the "
                  "value filled in from those was kept.", scheme + ": the line about it (%s)" % fline)
            check("↔ " + said in flat(await tab.inner_text()), scheme + ": the legend explains the mark")
            await pg.evaluate("document.querySelectorAll('#t-phase .card[data-help=ph_calcard] details')"
                              ".forEach(d=>d.open=true)")
            await pg.wait_for_timeout(200)
            check(flat(await tab.inner_text()).count("(measured twice)") == 2,
                  scheme + ": “Every point” marks both")
            check("%.2f with the correction, needed %.2f or less" % (sc[1]["tried_um"], sc[1]["need_um"])
                  in flat(await tab.inner_text()), scheme + ": “Every point” says what the point not kept reached")

            check("filled-in value kept (its own left %.2f)" % kn[0]["own_after_um"] in flat(await tab.inner_text()),
                  scheme + ": “Every point” says so with what its own correction left")

            # ---- help
            await tab.locator(".card[data-help=ph_vercard] > h2 .hbtn").first.click()
            await pg.wait_for_timeout(300)
            help_text = flat(await pg.locator("[data-helpbox=ph_vercard]").first.inner_text())
            # 0.44.0 (finding 40): "made worse" needs 10 % and more than the noise; the old limit is named for older results
            for s in ("Likely between", "Student's t", "Made worse", "at least 10 % larger", "rules of thumb",
                      "twice the scatter", "MOTIONCAL_PHASE ACTION=REBUILD", "Not reduced",
                      # after the review: what the figures cannot tell, and when the command is named
                      "down at that noise", "shows less reduction than there really is",
                      "before 0.21.3", "would change nothing", "narrower than a 95 % range"):
                check(s in help_text, scheme + ": the card's help explains “%s”" % s)
            check("then builds it again" not in help_text, scheme + ": and no longer promises a rebuild for every older table")
            # close it again: an open help panel stays while the card is redrawn
            await tab.locator(".card[data-help=ph_vercard] > h2 .hbtn").first.click()
            await pg.wait_for_timeout(200)
            hp = await pg.evaluate("[HELP.ph_found.h, HELP.ph_calcard.h, HELP.ph_points.h, AH.pcal].join(' ')")
            for s in ("measured twice", "0.5 µm", "MotionCal's own limit", "four passes",
                      "by more than their own scatter explains", "0 to 3 speeds per motor",
                      "at most half of the harmonic", "80 % or less", "MotionCal's own choice",
                      "19 motor runs of 11 calibrations", "what it had to reach",
                      "the filled-in value was kept", "28 of 35 cases", "nothing to fill in from",
                      "worked out from the point's readings"):
                check(s in hp, scheme + ": the calibration help explains “%s”" % s)
            check("19 recorded calibrations" not in hp, scheme + ": the 19 are motor runs, not calibrations")
            if SHOTS:
                os.makedirs(SHOTS, exist_ok=True)
                await pg.screenshot(path=os.path.join(SHOTS, "phase041-%s.png" % scheme), full_page=True)

            # ---- results stored before 0.41.0: nothing new, nothing broken
            for which, rid in (("Verification run", VER_SRC), ("Calibration run", CAL_SRC)):
                sel = tab.locator("label", has_text=which).locator("select")
                await sel.select_option(rid)
                await pg.wait_for_timeout(1500)
            old = flat(await tab.inner_text())
            check("motor vibration cut by" in old and "Likely between" not in old,
                  scheme + ": an older verification has its headline and no range")
            check(await tab.locator("[data-finding]").count() == 0, scheme + ": and no finding")
            check(await tab.locator("td[data-remeasured]").count() == 0 and
                  await tab.locator("[data-twice]").count() == 0 and "measured twice" not in old,
                  scheme + ": an older calibration has no mark")
            check(await tab.locator("[data-scatter]").count() == 0 and "halve the harmonic" not in old
                  and "with the correction, needed" not in old,
                  scheme + ": and no line about points that had to halve the harmonic")
            check(await tab.locator("[data-filled]").count() == 0 and "↔" not in old and "filled" not in old,
                  scheme + ": and none about filled-in values")
            check(await tab.locator("table.gridt td.g-ok").count() >= 40, scheme + ": its grid is filled")
            check(not any(bad in old for bad in ("undefined", "NaN", "null")),
                  scheme + ": no undefined, NaN or null on the tab")
            check(not errs, scheme + ": no page errors %s" % (errs or ""))
            await pg.close()

        # the Overview's verification card is as it was: headline only
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        await pg.goto(URL)
        await pg.wait_for_timeout(1800)
        ov = flat(await pg.inner_text("#latest"))
        check("motor vibration cut by" in ov and "undefined" not in ov and "NaN" not in ov,
              "the Overview's verification card shows the headline")
        await b.close()
    print("PASS" if not fails else "FAILED: bad: %s" % fails)
    sys.exit(0 if not fails else 1)


asyncio.run(main())
