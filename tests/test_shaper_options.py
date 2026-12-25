"""0.40.2: which shaper MotionCal recommends (rule B).

The first of MZV, EI, 2HUMP_EI, 3HUMP_EI that leaves 5 % of the vibration or
less; where Kalico has a smooth and a classic version, of those that pass the
one with the least smoothing. ZV kinds are listed and never recommended. The
fitted results below are stand-ins with made-up numbers; nothing here runs
Klipper's fit.
"""
import unittest

from motioncal import report_sections, runs, shaper_pick
from motioncal.analysis import shaper_fit


class R:
    """What a fitted result carries (name, freq, vibrs, smoothing, max_accel,
    score). vibrs as a fraction, smoothing in mm."""
    def __init__(self, name, freq, vib_pct, smoothing, max_accel, score=None):
        self.name, self.freq = name, float(freq)
        self.vibrs, self.smoothing = vib_pct / 100., float(smoothing)
        self.max_accel = float(max_accel)
        self.score = float(score if score is not None
                           else kalico_score(self.vibrs, self.smoothing))


def kalico_score(v, s):
    """The score formula of Kalico's fit_shaper, used here only to give the
    stand-ins scores that hang together with their vibration and smoothing.
    The recommendation does not use the score."""
    return s * (2. * v ** 1.5 + v * 0.2 + 0.001 + s * 0.002)


def setup(*results, picks=None):
    """curves and type_picks from a list of results: the first result given
    for a type is that type's pick unless `picks` names another."""
    curves, tp = {}, {}
    for r in results:
        curves.setdefault(r.name, []).append(r)
        tp.setdefault(r.name, r)
    for r in picks or []:
        tp[r.name] = r
    return curves, tp


def choose(results, fw, accel=None, who="Klipper", picks=None):
    curves, tp = setup(*results, picks=picks)
    return shaper_fit.choose(curves, {"shaper": fw.name, "freq": fw.freq},
                             accel, who, type_picks=tp)


def main(o):
    return [x for x in o if x["tier"] == "main"]


def by_role(o, role):
    return next((x for x in o if x["role"] == role), None)


def short(test, o):
    """Every reason on a main row is one short sentence."""
    for x in main(o):
        test.assertLessEqual(len(x["why"]), 95, x["why"])
        test.assertTrue(x["why"].endswith("."), x["why"])
        test.assertEqual(x["why"].count(". "), 0, x["why"])


class GoodEnough(unittest.TestCase):
    def test_the_line_is_five_percent_as_shown(self):
        self.assertEqual(shaper_pick.GOOD_PCT, 5.0)
        self.assertEqual(shaper_fit.GOOD_PCT, 5.0)
        g = lambda v: shaper_fit.good_enough(R("mzv", 60, v, .05, 9000))
        self.assertTrue(g(0.0))
        self.assertTrue(g(4.9))
        self.assertTrue(g(5.0))
        self.assertTrue(g(5.04))        # shown as 5.0 %
        self.assertFalse(g(5.06))       # shown as 5.1 %
        self.assertFalse(g(9.4))

    def test_the_firmware_comparison_is_gone(self):
        self.assertFalse(hasattr(shaper_fit, "clearly_better"))
        self.assertFalse(hasattr(shaper_fit, "CLEARLY"))
        import inspect
        self.assertNotIn("flavour", inspect.signature(shaper_fit.choose).parameters)


class Ladder(unittest.TestCase):
    def four(self, mzv, ei, h2, h3):
        return [R("mzv", 60, mzv, .050, 12000), R("ei", 70, ei, .070, 9000),
                R("2hump_ei", 90, h2, .110, 6000), R("3hump_ei", 110, h3, .150, 4000)]

    def test_mzv_under_5_is_recommended(self):
        f = self.four(3.0, 1.0, 0.5, 0.1)
        o, rec = choose(f, fw=f[3])
        r, b = by_role(o, "recommended"), by_role(o, "robust")
        self.assertEqual(r["shaper"], "mzv")
        self.assertEqual(r["why"], "MZV leaves 3.0 % vibration here and rounds corners least.")
        self.assertEqual(b["shaper"], "ei")
        self.assertEqual(b["why"], "EI: more forgiving if the resonance shifts; more smoothing.")
        self.assertEqual(rec["steps"], [])
        self.assertEqual(rec["ladder"], ["mzv", "ei", "2hump_ei", "3hump_ei"])
        self.assertEqual(rec["id"], r["id"])
        self.assertEqual(rec["robust_id"], b["id"])
        self.assertFalse(rec["firmware_pick"]["same"])
        self.assertEqual(len(main(o)), 2)
        short(self, o)

    def test_a_much_lower_vibration_further_down_does_not_displace_mzv(self):
        # the point of rule B: 4.9 % is good enough, however good EI looks
        f = self.four(4.9, 0.0, 0.0, 0.0)
        o, rec = choose(f, fw=f[1])
        self.assertEqual(by_role(o, "recommended")["shaper"], "mzv")
        f = self.four(5.0, 0.0, 0.0, 0.0)
        self.assertEqual(by_role(choose(f, fw=f[1])[0], "recommended")["shaper"], "mzv")

    def test_ei_when_mzv_is_above_5(self):
        f = self.four(9.4, 2.1, 0.5, 0.1)
        o, rec = choose(f, fw=f[1])
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "ei")
        self.assertEqual(r["why"], "MZV leaves 9.4 %; EI is the first type under 5 % (2.1 %).")
        self.assertEqual(rec["steps"], [{"from": "mzv", "to": "ei",
                                         "why": "MZV leaves 9.4 % here, above 5 %"}])
        self.assertEqual(by_role(o, "robust")["shaper"], "2hump_ei")
        self.assertTrue(rec["firmware_pick"]["same"])
        short(self, o)

    def test_humps_only_when_the_types_before_are_above_5(self):
        f = self.four(12.0, 8.0, 6.0, 3.0)
        o, rec = choose(f, fw=f[3])
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "3hump_ei")
        self.assertEqual([s["from"] for s in rec["steps"]], ["mzv", "ei", "2hump_ei"])
        self.assertTrue(all(s["to"] == "3hump_ei" for s in rec["steps"]))
        self.assertIn("MZV leaves 12.0 %", r["why"])
        self.assertIn("3HUMP_EI is the first type under 5 % (3.0 %)", r["why"])
        self.assertIsNone(by_role(o, "robust"))          # nothing below 3HUMP_EI
        self.assertIsNone(rec["robust_id"])
        f = self.four(12.0, 8.0, 4.0, 3.0)
        o, rec = choose(f, fw=f[3])
        self.assertEqual(by_role(o, "recommended")["shaper"], "2hump_ei")
        self.assertEqual(by_role(o, "robust")["shaper"], "3hump_ei")
        short(self, o)

    def test_none_under_5_takes_the_lowest_vibration_and_says_so(self):
        f = self.four(12.0, 8.0, 8.0, 9.0)        # EI and 2HUMP_EI tie: the earlier
        o, rec = choose(f, fw=f[0])
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "ei")
        self.assertEqual(r["why"], "No recommended type gets under 5 % here (EI: 8.0 %); "
                                   "look for a mechanical cause.")
        self.assertEqual(sorted(s["from"] for s in rec["steps"]),
                         ["2hump_ei", "3hump_ei", "mzv"])
        self.assertIn("above 5 %", rec["steps"][0]["why"])
        self.assertEqual(by_role(o, "robust")["shaper"], "2hump_ei")
        short(self, o)
        f = self.four(31.0, 40.0, 50.0, 60.0)
        self.assertEqual(by_role(choose(f, fw=f[0])[0], "recommended")["shaper"], "mzv")

    def test_none_under_5_a_later_type_needs_a_full_point_less(self):
        # 3HUMP_EI is 0.2 points under EI: not worth its smoothing
        f = self.four(10.0, 7.6, 7.9, 7.4)
        self.assertEqual(by_role(choose(f, fw=f[0])[0], "recommended")["shaper"], "ei")
        # EI only half a point under MZV: MZV stays
        f = self.four(10.0, 9.5, 9.6, 9.4)
        self.assertEqual(by_role(choose(f, fw=f[0])[0], "recommended")["shaper"], "mzv")
        # each step a clear gain down to 2HUMP_EI; 3HUMP_EI adds half a point
        f = self.four(20.0, 12.0, 6.0, 5.5)
        self.assertEqual(by_role(choose(f, fw=f[0])[0], "recommended")["shaper"], "2hump_ei")

    def test_a_family_without_a_fit_is_skipped(self):
        ei = R("ei", 70, 3, .090, 7000)
        hump3 = R("3hump_ei", 110, 2, .150, 3000)
        zv = R("zv", 60, 6, .040, 20000)
        o, rec = choose([zv, ei, hump3], fw=zv)
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "ei")
        self.assertEqual(rec["ladder"], ["ei", "3hump_ei"])
        self.assertEqual(rec["steps"], [])
        self.assertEqual(r["why"], "EI leaves 3.0 % vibration here and rounds corners least.")
        self.assertEqual(by_role(o, "robust")["shaper"], "3hump_ei")

    def test_one_family_only(self):
        m = R("mzv", 60, 3, .06, 11000)
        o, rec = choose([m], fw=m)
        self.assertEqual(len(main(o)), 1)
        self.assertTrue(rec["firmware_pick"]["same"])
        self.assertIn("MZV leaves 3.0 %", by_role(o, "recommended")["why"])

    def test_the_reason_does_not_claim_least_smoothing_when_it_is_not(self):
        f = [R("mzv", 40, 3.0, .120, 5000), R("ei", 90, 2.0, .050, 12000)]
        o, rec = choose(f, fw=f[0])
        self.assertEqual(by_role(o, "recommended")["why"],
                         "MZV leaves 3.0 % vibration here: the first type under 5 %.")
        self.assertEqual(by_role(o, "robust")["why"],
                         "EI: more forgiving if the resonance shifts.")

    def test_without_type_picks_the_lowest_score_tried_stands_in(self):
        curves = {"mzv": [R("mzv", 80, 10, .036, 20000, score=.9),
                          R("mzv", 60, 4, .06, 11000, score=.5)]}
        o, rec = shaper_fit.choose(curves, {"shaper": "mzv", "freq": 60.})
        self.assertEqual(by_role(o, "recommended")["freq"], 60.0)

    def test_parameterised_names_count_as_their_type(self):
        self.assertTrue(shaper_pick.recommendable("mzv(n=5, t=1.0)"))
        self.assertEqual(shaper_pick.base_type("EI(v_tol=0.02)"), "ei")
        self.assertIsNone(shaper_pick.caution_for("mzv(n=5, t=1.0)"))


class KalicoMembers(unittest.TestCase):
    """A type with a smooth and a classic version: of those at or under 5 %,
    the one with the least smoothing."""
    def test_both_pass_the_less_smoothing_one(self):
        smooth = R("smooth_mzv", 43.8, 0.0, .110, 5500)
        classic = R("mzv", 58.6, 4.8, .060, 10100)
        o, rec = choose([smooth, classic], fw=smooth, who="Kalico")
        self.assertEqual(by_role(o, "recommended")["shaper"], "mzv")
        self.assertEqual(rec["steps"], [])
        self.assertEqual(rec["ladder"], ["mzv"])
        smooth2 = R("smooth_mzv", 60, 1.0, .050, 12000)
        o, rec = choose([smooth2, classic], fw=smooth2, who="Kalico")
        self.assertEqual(by_role(o, "recommended")["shaper"], "smooth_mzv")

    def test_a_tie_in_smoothing_goes_to_the_classic_one(self):
        a, b = R("smooth_mzv", 60, 1.0, .060, 10000), R("mzv", 62, 3.0, .060, 10000)
        self.assertEqual(by_role(choose([a, b], fw=a)[0], "recommended")["shaper"], "mzv")
        self.assertEqual(by_role(choose([b, a], fw=a)[0], "recommended")["shaper"], "mzv")

    def test_only_the_smooth_one_passes(self):
        smooth = R("smooth_mzv", 50, 0.4, .090, 7000)
        classic = R("mzv", 60, 9.4, .050, 12000)
        o, rec = choose([smooth, classic], fw=smooth, who="Kalico")
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "smooth_mzv")
        self.assertEqual(r["why"], "MZV leaves 9.4 %; SMOOTH_MZV is the first type under 5 % (0.4 %).")
        self.assertEqual(rec["steps"], [{"from": "mzv", "to": "smooth_mzv",
                                         "why": "MZV leaves 9.4 % here, above 5 %"}])
        short(self, o)

    def test_the_family_is_passed_over_only_when_neither_version_passes(self):
        f = [R("smooth_mzv", 50, 7.0, .090, 7000), R("mzv", 60, 9.4, .050, 12000),
             R("smooth_ei", 55, 2.0, .100, 6000), R("ei", 70, 6.0, .070, 9000)]
        o, rec = choose(f, fw=f[2], who="Kalico")
        r = by_role(o, "recommended")
        self.assertEqual(r["shaper"], "smooth_ei")
        self.assertEqual([s["from"] for s in rec["steps"]], ["mzv", "smooth_mzv", "ei"])
        self.assertEqual(rec["ladder"], ["smooth_mzv", "smooth_ei"])   # each type's better version
        short(self, o)

    def test_more_robust_is_chosen_the_same_way(self):
        f = [R("mzv", 60, 3.0, .050, 12000),
             R("smooth_ei", 55, 0.5, .100, 6000), R("ei", 70, 2.0, .070, 9000)]
        o, rec = choose(f, fw=f[1], who="Kalico")
        self.assertEqual(by_role(o, "robust")["shaper"], "ei")           # both pass: less smoothing
        f = [R("mzv", 60, 3.0, .050, 12000),
             R("smooth_ei", 55, 6.0, .100, 6000), R("ei", 70, 8.0, .070, 9000)]
        o, rec = choose(f, fw=f[1], who="Kalico")
        self.assertEqual(by_role(o, "robust")["shaper"], "smooth_ei")    # none passes: lower vibration

    def test_none_passes_anywhere_ties_go_to_the_earlier_type_then_less_smoothing(self):
        f = [R("smooth_mzv", 50, 8.0, .090, 7000), R("mzv", 60, 8.0, .050, 12000),
             R("ei", 70, 8.0, .070, 9000)]
        o, rec = choose(f, fw=f[0], who="Kalico")
        self.assertEqual(by_role(o, "recommended")["shaper"], "mzv")
        self.assertIn("No recommended type gets under 5 %", by_role(o, "recommended")["why"])


class MaxAccelRow(unittest.TestCase):
    def fits(self):
        return [R("mzv", 71.4, 2.3, .040, 15000, score=1.0),        # the type's pick
                R("mzv", 82.8, 11.9, .031, 20100, score=3.0),
                R("mzv", 90.0, 15.0, .028, 23000, score=4.0),
                R("ei", 81.0, 3.0, .055, 12000, score=0.95),
                R("zv", 71.8, 5.4, .033, 20100, score=0.6)]

    def test_same_type_fit_that_reaches_it(self):
        f = self.fits()
        o, rec = choose(f, fw=f[0], accel=20000)
        r, m = by_role(o, "recommended"), by_role(o, "max_accel")
        self.assertEqual((r["shaper"], r["freq"]), ("mzv", 71.4))
        self.assertEqual((m["shaper"], m["freq"]), ("mzv", 82.8))   # lowest vibration that reaches
        self.assertEqual(m["label"], "Reaches your max_accel")
        self.assertEqual(m["target"], 20000.)
        self.assertTrue(m["meets"])
        self.assertFalse(r["meets"])
        self.assertEqual(m["why"], "MZV set higher: reaches 20,000 mm/s², leaves 11.9 %.")
        self.assertFalse(rec["reaches_accel"])
        self.assertIn("allows up to 15,000 mm/s²", rec["text"])
        self.assertIn("your max_accel is 20,000 mm/s²", rec["text"])
        self.assertIn("moves that accelerate harder than 15,000 mm/s²", rec["text"])
        self.assertNotIn("No MZV fit", rec["text"])
        short(self, o)
        self.assertEqual(rec["max_accel_id"], m["id"])
        self.assertEqual(len(main(o)), 3)
        self.assertEqual([x["role"] for x in o[:3]],
                         ["recommended", "robust", "max_accel"])

    def test_a_lower_frequency_that_reaches_it_is_not_called_higher(self):
        f = [R("mzv", 71.4, 2.3, .040, 15000, score=1.0),
             R("mzv", 65.0, 6.0, .031, 20100, score=3.0)]
        o, rec = choose(f, fw=f[0], accel=20000)
        self.assertEqual(by_role(o, "max_accel")["why"],
                         "MZV set differently: reaches 20,000 mm/s², leaves 6.0 %.")

    def test_not_shown_when_recommended_reaches_it(self):
        f = self.fits()
        o, rec = choose(f, fw=f[0], accel=15000)
        self.assertIsNone(by_role(o, "max_accel"))
        self.assertEqual(rec["text"], "")
        o, rec = choose(f, fw=f[0], accel=None)
        self.assertIsNone(by_role(o, "max_accel"))
        self.assertTrue(rec["reaches_accel"])

    def test_never_another_type_and_never_zv(self):
        f = [R("mzv", 71.4, 2.3, .040, 15000, score=1.0),
             R("ei", 95.0, 9.0, .040, 21000, score=2.0),             # reaches, other type
             R("zv", 71.8, 5.4, .033, 20100, score=0.6)]             # reaches, ZV
        o, rec = choose(f, fw=f[2], accel=20000)
        self.assertIsNone(by_role(o, "max_accel"))
        self.assertIn("No MZV fit that was tried reaches it", rec["text"])
        self.assertEqual(by_role(o, "recommended")["shaper"], "mzv")
        zv = [x for x in o if x["shaper"] == "zv"]
        self.assertTrue(zv and all(x["tier"] == "all" and x["role"] is None
                                   and x.get("caution") for x in zv))
        # the acceleration ladder may still name ZV in the full list
        self.assertTrue(any(
            x["shaper"] == "zv" and "Best that allows 20000 mm/s² (your max_accel)"
            in [x["label"]] + x["also"] for x in o))


class Rows(unittest.TestCase):
    def test_at_most_three_main_rows_first_and_no_duplicates(self):
        f = MaxAccelRow().fits()
        o, rec = choose(f, fw=f[0], accel=20000)
        self.assertEqual([x["tier"] for x in o][:3], ["main"] * 3)
        self.assertTrue(all(x["tier"] == "all" for x in o[3:]))
        self.assertTrue(all(x["group"] == "recommended" for x in main(o)))
        self.assertEqual(len({x["id"] for x in o}), len(o))
        keys = [(x["shaper"], x["freq"]) for x in o]
        self.assertEqual(len(set(keys)), len(keys))
        for x in o:
            self.assertIn(x["tier"], ("main", "all"))
            self.assertIn(x["role"], ("recommended", "robust", "max_accel", None))
            self.assertEqual(bool(x["why"]), x["tier"] == "main")
            self.assertIn("caution", x)      # always there, None when none

    def test_firmware_pick_that_is_a_main_row_is_listed_once(self):
        f = MaxAccelRow().fits()
        o, rec = choose(f, fw=f[0], accel=20000)
        self.assertFalse([x for x in o if x["group"] == "klipper"])
        self.assertIn("Lowest vibration (Klipper's figure, with the measured damping)",
                      by_role(o, "recommended")["also"])
        self.assertTrue(rec["firmware_pick"]["same"])
        # ... and when it differs it has its own row in the full list
        o, rec = choose(f, fw=f[3], accel=20000)
        self.assertFalse(rec["firmware_pick"]["same"])
        self.assertEqual(rec["firmware_pick"]["shaper"], "ei")
        row = [x for x in o if "Lowest vibration (Klipper's figure, with the measured damping)"
               in [x["label"]] + x["also"]]
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["shaper"], "ei")

    def test_zv_kinds_are_never_main_even_as_the_firmware_pick(self):
        zv = R("zv", 71.8, 0.1, .033, 20100, score=0.01)
        szv = R("smooth_zv", 69.0, 0.1, .037, 17100, score=0.01)
        mzv = R("mzv", 71.4, 8.0, .040, 15000, score=1.0)
        for fw in (zv, szv):
            o, rec = choose([zv, szv, mzv], fw=fw, accel=17000, who="Kalico")
            self.assertEqual([x["shaper"] for x in main(o)], ["mzv"])
            self.assertEqual(by_role(o, "recommended")["id"], rec["id"])
            self.assertFalse(rec["firmware_pick"]["same"])
            for x in o:
                if x["shaper"] in ("zv", "smooth_zv"):
                    self.assertEqual(x["tier"], "all")
                    self.assertIn("narrow", x["caution"])
                else:
                    self.assertIsNone(x["caution"])

    def test_nothing_recommendable_gives_no_recommendation(self):
        zv = R("zv", 71.8, 0.1, .033, 20100)
        si = R("smooth_si", 50, 0.1, .1, 5000)
        o, rec = choose([zv, si], fw=zv, accel=10000)
        self.assertIsNone(rec["id"])
        self.assertFalse(main(o))
        self.assertIn("no recommendation", rec["text"])
        self.assertTrue(all(x.get("caution") for x in o))
        self.assertIsNone(shaper_pick.firmware_differs({"recommend": rec}))

    def test_cautions(self):
        c = shaper_pick.caution_for
        self.assertIn("narrow", c("zv"))
        self.assertIn("smooth version of ZV", c("smooth_zv"))
        for n in ("smooth_zvd_ei", "smooth_si"):
            self.assertIn("Kalico's documentation", c(n))
            self.assertIn(n.upper(), c(n))
        self.assertIn("MZV or EI", c("zvd"))
        self.assertIn("does not know", c("my_shaper"))
        for n in ("mzv", "smooth_mzv", "ei", "smooth_ei", "2hump_ei",
                  "smooth_2hump_ei", "3hump_ei"):
            self.assertIsNone(c(n))

    def test_options_wrapper_is_the_list(self):
        f = MaxAccelRow().fits()
        curves, tp = setup(*f)
        self.assertEqual(
            shaper_fit.options(curves, {"shaper": "mzv", "freq": 71.4}, 20000.,
                               type_picks=tp),
            shaper_fit.choose(curves, {"shaper": "mzv", "freq": 71.4}, 20000.,
                              type_picks=tp)[0])


class SecKitLike(unittest.TestCase):
    """Shaped like the run of 2026-12-22 on a CoreXY with Kalico (max_accel
    20000). Type, frequency, vibration, smoothing and max_accel are the
    figures its dialog showed; each type's own best fit is taken to be the
    fit listed first here. The list of fitted types is only what the dialog
    showed, so this is an illustration, not that run. The scores are
    stand-ins and play no part in the recommendation."""

    def x(self):
        return [R("smooth_ei", 64.6, 0.0, .057, 10500),
                R("mzv", 71.4, 2.3, .040, 15000),
                R("zv", 71.8, 5.4, .033, 20100),
                R("smooth_zv", 69.0, 3.5, .037, 17100),
                R("smooth_zv", 74.8, 6.0, .033, 20100)]

    def y(self):
        return [R("smooth_mzv", 43.8, 0.0, .110, 5500),
                R("smooth_zv", 45.0, 0.6, .083, 7300),
                R("mzv", 58.6, 4.8, .060, 10100),
                R("mzv", 71.6, 9.1, .040, 15000),
                R("mzv", 82.8, 11.9, .031, 20100)]

    def test_x(self):
        f = self.x()
        o, rec = choose(f, fw=f[0], accel=20000, who="Kalico")
        r = by_role(o, "recommended")
        # MZV leaves 2.3 %: good enough, so the first type stands; what Kalico
        # picks itself (SMOOTH_EI, 0.0 %) is the next type down
        self.assertEqual((r["shaper"], r["freq"]), ("mzv", 71.4))
        self.assertEqual(r["why"], "MZV leaves 2.3 % vibration here and rounds corners least.")
        b = by_role(o, "robust")
        self.assertEqual((b["shaper"], b["freq"]), ("smooth_ei", 64.6))
        self.assertIn("Lowest vibration (Kalico's figure, with the measured damping)", b["also"])
        self.assertEqual(rec["steps"], [])
        self.assertFalse(rec["firmware_pick"]["same"])
        self.assertEqual(rec["firmware_pick"]["shaper"], "smooth_ei")
        self.assertFalse(rec["reaches_accel"])
        self.assertIn("MZV 71.4 Hz allows up to 15,000 mm/s²", rec["text"])
        self.assertIn("No MZV fit that was tried reaches it", rec["text"])   # none in this list
        # what 0.40.1 preselected ("Best that allows 20000: ZV 71.8 Hz") is
        # in the full list only, with its caution
        zv = next(x for x in o if x["shaper"] == "zv")
        self.assertEqual(zv["tier"], "all")
        self.assertIn("Best that allows 20000 mm/s² (your max_accel)",
                      [zv["label"]] + zv["also"])
        self.assertIn("narrow", zv["caution"])
        self.assertTrue(all(x["shaper"] not in ("zv", "smooth_zv") for x in main(o)))
        short(self, o)

    def test_y(self):
        f = self.y()
        o, rec = choose(f, fw=f[0], accel=20000, who="Kalico",
                        picks=[f[2]])            # MZV's own best fit: 58.6 Hz
        r = by_role(o, "recommended")
        # both MZV versions are under 5 % (SMOOTH_MZV 0.0 %, MZV 4.8 %): the
        # one with less smoothing, 0.060 against 0.110 mm
        self.assertEqual((r["shaper"], r["freq"]), ("mzv", 58.6))
        self.assertEqual(rec["steps"], [])
        self.assertIsNone(by_role(o, "robust"))          # no EI fit in this list
        m = by_role(o, "max_accel")
        self.assertEqual((m["shaper"], m["freq"]), ("mzv", 82.8))
        self.assertEqual(m["why"], "MZV set higher: reaches 20,000 mm/s², leaves 11.9 %.")
        self.assertFalse(rec["reaches_accel"])
        self.assertIn("MZV 58.6 Hz allows up to 10,100 mm/s²", rec["text"])
        self.assertFalse(rec["firmware_pick"]["same"])
        sm = next(x for x in o if x["shaper"] == "smooth_mzv")
        self.assertEqual(sm["tier"], "all")              # Kalico's own pick: full list
        self.assertIn("Lowest vibration (Kalico's figure, with the measured damping)", [sm["label"]] + sm["also"])
        self.assertTrue(all(x["shaper"] != "smooth_zv" for x in main(o)))
        short(self, o)


class StoredResults(unittest.TestCase):
    def old(self):
        return {"axis": "x", "chip": "adxl345", "damping": 0.08, "printer_accel": 20000,
                "recommended": {"shaper": "mzv", "freq": 71.4, "vibrations_pct": 2.3,
                                "smoothing": 0.04, "max_accel": 15000},
                "options": [
                    {"id": "o0", "group": "klipper", "label": "Lowest vibration (Klipper's choice)",
                     "shaper": "mzv", "freq": 71.4, "vibrations_pct": 2.3, "smoothing": 0.04,
                     "max_accel": 15000, "target": None, "meets": False, "also": []},
                    {"id": "o1", "group": "accel", "label": "Best that allows 20000 mm/s² (your max_accel)",
                     "shaper": "zv", "freq": 71.8, "vibrations_pct": 5.4, "smoothing": 0.033,
                     "max_accel": 20100, "target": 20000.0, "meets": True, "also": []},
                    {"id": "o2", "group": "type", "label": "MZV: best that allows 20000 mm/s²",
                     "shaper": "mzv", "freq": 82.8, "vibrations_pct": 11.9, "smoothing": 0.031,
                     "max_accel": 20100, "target": 20000.0, "meets": True, "also": []}]}

    def new(self):
        f = MaxAccelRow().fits()
        curves, tp = setup(*f)
        o, rec = shaper_fit.choose(curves, {"shaper": "ei", "freq": 81.0}, 20000.,
                                   "Klipper", type_picks=tp)
        return {"axis": "x", "chip": "adxl345", "damping": 0.08, "printer_accel": 20000,
                "recommended": {"shaper": "ei", "freq": 81.0, "vibrations_pct": 3.0,
                                "smoothing": 0.055, "max_accel": 12000},
                "options": o, "recommend": rec}

    def test_recommended_row(self):
        old = self.old()
        self.assertIs(shaper_pick.recommended_row(old), old["recommended"])
        new = self.new()
        r = shaper_pick.recommended_row(new)
        self.assertEqual((r["shaper"], r["freq"], r["role"]), ("mzv", 71.4, "recommended"))
        self.assertEqual(shaper_pick.firmware_differs(new)["shaper"], "ei")
        self.assertIsNone(shaper_pick.firmware_differs(old))
        self.assertIs(shaper_fit.recommended_row(new), r)

    def test_an_old_result_is_not_rewritten(self):
        old = self.old()
        import copy
        before = copy.deepcopy(old)
        runs.summary_lines({}, {"shaper": {"tests": [old]}})
        report_sections.sec_shaper({}, {"shaper": {"tests": [old]}})
        self.assertEqual(old, before)

    def test_summary_of_an_old_result_never_proposes_zv(self):
        lines = runs.summary_lines({}, {"shaper": {"tests": [self.old()]}})
        text = "\n".join(lines)
        self.assertNotIn("ZV 71.8", text)
        self.assertIn("best recommended type that allows your max_accel 20000 is MZV 82.8 Hz", text)
        self.assertIn("Shaper X (adxl345): MZV 71.4 Hz", text)      # as before 0.40.2
        only_zv = self.old()
        only_zv["options"] = only_zv["options"][:2]
        text = "\n".join(runs.summary_lines({}, {"shaper": {"tests": [only_zv]}}))
        self.assertNotIn("ZV 71.8", text)
        self.assertIn("no fit of a recommended type", text)

    def test_summary_of_a_new_result(self):
        lines = runs.summary_lines({}, {"shaper": {"tests": [self.new()]}})
        text = "\n".join(lines)
        self.assertIn("Shaper X (adxl345): recommended MZV 71.4 Hz, 2.3% vibration", text)
        self.assertIn("Klipper's own pick is EI 81.0 Hz", text)
        self.assertIn("never ZV", text)
        self.assertIn("allows up to 15,000 mm/s^2", text)            # plain ASCII for the console
        self.assertIn("first of MZV, EI, 2HUMP_EI, 3HUMP_EI that leaves 5 % vibration or less", text)
        self.assertNotIn(u"\u00b2", text)
        self.assertNotIn("ZV 71.8", text)
        self.assertNotIn("Klipper's choice allows only", text)

    def report(self, t):
        t = dict(t, freqs=[10., 20.], psd=[1., 2.], recommended_response=[.5, .5],
                 max_freq=200., peaks=[], snippet="[input_shaper]", hints=[], warnings=[])
        return report_sections.sec_shaper({}, {"shaper": {"tests": [t]}})

    def test_report_table_puts_the_recommended_rows_first(self):
        new = self.new()
        for o in new["options"]:
            o["response"] = [.1, .2]
        html = self.report(new)
        a, b, c = (html.index("<b>Recommended</b>"), html.index("<b>More robust</b>"),
                   html.index("<b>Reaches your max_accel</b>"))
        self.assertTrue(a < b < c)
        # here the firmware's own pick (EI 81 Hz) is the "More robust" row
        self.assertIn("<b>More robust</b> (also Klipper's own pick)",
                      html.replace("&#x27;", "'"))
        self.assertNotIn("own pick (lowest vibration by its scoring)", html)
        self.assertIn("(not recommended)", html)
        self.assertIn("with MZV 71.4 Hz (recommended)", html)
        self.assertIn("the first of MZV, EI, 2HUMP_EI and 3HUMP_EI that leaves 5 % of the vibration or less", html)
        self.assertIn("Klipper's documentation", html.replace("&#x27;", "'"))
        self.assertIn("narrow shaper", html)
        self.assertIn("allows up to 15,000", html)
        self.assertNotIn("Lowest vibration (Klipper", html.split("<b>Recommended</b>")[0])

    def test_report_lists_a_firmware_pick_that_is_not_recommended(self):
        f = MaxAccelRow().fits()
        curves, tp = setup(*f)
        o, rec = shaper_fit.choose(curves, {"shaper": "zv", "freq": 71.8}, 20000.,
                                   "Kalico", type_picks=tp)
        t = dict(self.new(), options=o, recommend=rec,
                 recommended={"shaper": "zv", "freq": 71.8, "vibrations_pct": 5.4,
                              "smoothing": 0.033, "max_accel": 20100})
        html = self.report(t).replace("&#x27;", "'")
        own = html.index("Kalico's figure, lowest vibration with the measured damping (not recommended)")
        self.assertTrue(html.index("<b>Reaches your max_accel</b>") < own)
        self.assertNotIn("own rule", html)

    def test_report_of_an_old_result_is_as_before(self):
        html = self.report(self.old())
        self.assertIn("Lowest vibration (Klipper's choice)", html.replace("&#x27;", "'"))
        self.assertNotIn("<b>Recommended</b>", html)
        self.assertNotIn("leaves 5 % of the vibration or less", html)
        self.assertIn("with MZV 71.4 Hz (recommended)", html)

    def test_report_names_the_curve_it_draws(self):
        new = self.new()                       # options without stored curves
        html = self.report(new)
        self.assertIn("with EI 81.0 Hz (Klipper's own pick)", html.replace("&#x27;", "'"))

    def test_snippet_is_for_the_recommended_row(self):
        new = self.new()
        s = shaper_fit.snippet("x", shaper_pick.recommended_row(new), 0.08)
        self.assertIn("shaper_type_x: mzv", s)
        self.assertIn("shaper_freq_x: 71.4", s)
        s = shaper_fit.snippet("y", {"shaper": "smooth_mzv", "freq": 43.8}, None)
        self.assertIn("smoother_freq_y: 43.8", s)


class FitGivesARecommendation(unittest.TestCase):
    """fit() through stand-ins of the three firmware interfaces."""
    def test_all_three(self):
        from tests import test_shaper_compat as tc
        for flavour in ("klipper", "kalico", "kalico-smooth"):
            kf, _calls = tc.make(flavour)
            cd = kf.psd(tc.np.arange(10.), tc.np.zeros((10, 3)))
            r = shaper_fit.fit(kf, cd, sweep_max=135., printer_accel=12000.)
            rec = r["recommend"]
            row = next(o for o in r["options"] if o["id"] == rec["id"])
            self.assertEqual(row["role"], "recommended", flavour)
            self.assertTrue(shaper_pick.recommendable(row["shaper"]), flavour)
            self.assertLessEqual(len([o for o in r["options"] if o["tier"] == "main"]), 3)
            self.assertEqual(rec["firmware_pick"]["who"],
                             "Klipper" if flavour == "klipper" else "Kalico")
            self.assertEqual(rec["firmware_pick"]["shaper"], r["recommended"]["shaper"])
            for o in r["options"]:
                if o["shaper"] == "zv":
                    self.assertEqual(o["tier"], "all")
                    self.assertTrue(o["caution"])


if __name__ == "__main__":
    unittest.main()
