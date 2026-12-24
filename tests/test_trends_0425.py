"""Trends over time (0.42.5): the main resonance is the strongest peak, not
the lowest one; sweep and pulse tests are series of their own; the chart's
scale covers every point."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from motioncal import trends

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "..", "web", "index.html")


def run(root, rid, tests, created):
    d = os.path.join(root, rid)
    os.makedirs(d)
    json.dump({"created": created}, open(os.path.join(d, "meta.json"), "w"))
    json.dump({"shaper": {"tests": tests}}, open(os.path.join(d, "results.json"), "w"))
    return d


def a_test(axis="y", chip="beacon", mode="sweep", main=44.7, peaks=None, damping=0.05):
    t = {"axis": axis, "chip": chip, "damping": damping,
         "peaks": peaks if peaks is not None else [{"freq": main, "psd": 1.0, "rel": 1.0}]}
    if main is not None:
        t["main_peak"] = main
    if mode:
        t["excitation"] = {"mode": mode}
    return t


class MainPeak(unittest.TestCase):
    # the real case: run 20261223-183836, Beacon, Y
    LOW_FIRST = [{"freq": 25.56, "psd": 3031.7, "rel": 0.053},
                 {"freq": 44.73, "psd": 56991.8, "rel": 1.0},
                 {"freq": 107.04, "psd": 34994.2, "rel": 0.614}]

    def test_the_named_main_peak_is_followed(self):
        self.assertEqual(trends.main_freq(a_test(main=44.73, peaks=self.LOW_FIRST)), 44.73)

    def test_main_peak_given_as_a_peak(self):
        t = a_test(peaks=self.LOW_FIRST)
        t["main_peak"] = {"freq": 44.73, "psd": 56991.8}
        self.assertEqual(trends.main_freq(t), 44.73)

    def test_without_one_the_strongest_peak_is_followed(self):
        self.assertEqual(trends.main_freq(a_test(main=None, peaks=self.LOW_FIRST)), 44.73)
        only_rel = [{"freq": p["freq"], "rel": p["rel"]} for p in self.LOW_FIRST]
        self.assertEqual(trends.main_freq(a_test(main=None, peaks=only_rel)), 44.73)

    def test_peaks_without_sizes_and_no_peaks(self):
        self.assertEqual(trends.main_freq(a_test(main=None, peaks=[{"freq": 71.5}])), 71.5)
        self.assertIsNone(trends.main_freq(a_test(main=None, peaks=[])))
        self.assertIsNone(trends.main_freq({"main_peak": float("nan"), "peaks": [{}]}))

    def test_a_run_gives_the_main_peak(self):
        tmp = tempfile.mkdtemp()
        try:
            d = run(tmp, "20261223-183836", [a_test(main=44.73, peaks=self.LOW_FIRST)], 1.0)
            pts = {p["series"]: p for p in trends.points_for(d)[1]}
            self.assertEqual(pts["shaper_y_freq"]["value"], 44.73)
            self.assertEqual(pts["shaper_y_freq"]["mode"], "sweep")
        finally:
            shutil.rmtree(tmp)


class Modes(unittest.TestCase):
    def test_sweep_and_pulse_are_series_of_their_own(self):
        tmp = tempfile.mkdtemp()
        try:
            # the real case: the same printer's Y, sweep 38.5 Hz and pulse 21.5 Hz
            for i in range(5):
                run(tmp, "2026122%d-000000" % i, [a_test(mode="sweep", main=38.5 + 0.01 * i)], 10.0 * i)
                run(tmp, "2026122%d-000001" % i, [a_test(mode="PULSE", main=21.5)], 10.0 * i + 1)
            run(tmp, "20261210-000000", [a_test(mode=None, main=40.0)], 0.5)

            class Store:
                root = tmp
            got = trends.TrendCache().get(Store)["series"]
            freq = [s for s in got if s["series"] == "shaper_y_freq"]
            self.assertEqual([s["mode"] for s in freq], [None, "pulse", "sweep"])
            by = {s["mode"]: s for s in freq}
            self.assertEqual(len(by["sweep"]["points"]), 5)
            self.assertEqual(len(by["pulse"]["points"]), 5)
            self.assertTrue(all(38 < p["value"] < 39 for p in by["sweep"]["points"]))
            self.assertFalse(by["pulse"]["change"]["significant"])
            damp = [s for s in got if s["series"] == "shaper_y_damping"]
            self.assertEqual(len(damp), 3)
        finally:
            shutil.rmtree(tmp)

    def test_mode_of_a_test(self):
        self.assertEqual(trends.test_mode({"excitation": {"mode": "Sweep"}}), "sweep")
        self.assertIsNone(trends.test_mode({}))
        self.assertIsNone(trends.test_mode({"excitation": "pulse"}))


class ChartScale(unittest.TestCase):
    """The page's own scale code, run in Node on many sets of values."""
    def test_every_point_is_inside_the_scale(self):
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        page = open(PAGE, encoding="utf-8").read()
        ticks = re.search(r"function ticks\(lo,hi,n\)\{.*?return out\}", page, re.S).group(0)
        fit = re.search(r"else if\(o\.fit\)\{(.*?)\}\n", page, re.S).group(1)
        self.assertIn("lo-pad", fit)
        js = ticks + """
        let seed=7;const rnd=()=>{seed=(seed*1103515245+12345)%2147483648;return seed/2147483648};
        let bad=0,n=0;
        const cases=[[40,110,0.3,4],[0.04,0.15,0.002,0.03],[60,99,1,15],[0,2,0.001,1.6],[70,70,0,0]];
        for(const [a,b,s0,s1] of cases)for(let k=0;k<4000;k++){
          const c=a+rnd()*(b-a),s=s0+rnd()*(s1-s0),ys=[];for(let i=0;i<8;i++)ys.push(c+(rnd()-0.5)*s);
          let y0,y1,yt;const o={fit:true};
          {""" + fit + """}
          n++;if(!(y1>y0)||ys.some(y=>y>y1||y<y0)||yt.some(v=>v<y0-1e-9||v>y1+1e-9))bad++}
        console.log(JSON.stringify({n,bad}));"""
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True,
                                        check=True).stdout)
        self.assertEqual(out["n"], 20000)
        self.assertEqual(out["bad"], 0)


if __name__ == "__main__":
    unittest.main()
