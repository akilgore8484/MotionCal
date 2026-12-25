"""Belt rating, version 2: property tests written from the specification
(build046/BELT-V2.md), not from the code. Everything goes through the public
entry points: compare(), combine(), sensors().

Synthetic belt curves: a sum of peaks (Lorentzian or gaussian) on a small
floor, spectrum points every 1.5625 Hz as the real recordings have, sweep
5..135 Hz. Every failure prints the inputs and the ratings."""
import functools
import math
import re

import numpy as np
import pytest

from motioncal.analysis import belts

F = np.arange(0., 250., 1.5625)
FMIN, FMAX = 5., 135.
FLOOR = 1e-3
W = 2.5                     # half width of a peak, Hz
BANDS = ((85, "Excellent"), (70, "Good"), (55, "Acceptable"))
LOW = ("Check tension", "Check the belts")
LEVEL_TABLE = ((1.25, 0), (1.5, 5), (2, 15), (3, 30), (4, 46), (5, 55),
               (10, 70), (30, 85))


# -- building curves ----------------------------------------------------------------
def curve(peaks, shape="lor", noise=0., seed=0, level=1., taper=None):
    """peaks: (Hz, height) or (Hz, height, half width)."""
    p = np.full(len(F), FLOOR)
    for pk in peaks:
        f0, h = pk[0], pk[1]
        w = pk[2] if len(pk) > 2 else W
        x = (F - f0) / w
        p = p + (h / (1. + x * x) if shape == "lor"
                 else h * np.exp(-.5 * x * x))
    if taper is not None:       # the drive stops at the sweep's end
        p = FLOOR + (p - FLOOR) / (1. + np.exp(np.clip((F - taper) / 1., -50, 50)))
    if noise:
        p = p * (1. + noise * np.random.default_rng(seed).standard_normal(len(F)))
        p = np.maximum(p, FLOOR * .1)
    return level * p


def cmp_(a, b, fmax=FMAX):
    return belts.compare(F, a, b, fmin=FMIN, fmax=fmax)


def rat(a, b, fmax=FMAX):
    return cmp_(a, b, fmax)["rating"]


def show(r):
    """A rating in a few words."""
    if r is None:
        return "no rating dict"
    eff = ", ".join("%s %s" % (t["name"], t["effect"]) for t in r.get("terms") or []
                    if not t.get("shown_only"))
    return "%s / %s [%s]" % (r.get("score"), r.get("verdict"), eff)


def term(r, name):
    for t in r.get("terms") or []:
        if t["name"] == name:
            return t
    raise AssertionError("no term %r in %s" % (name, show(r)))


def band_of(score):
    for limit, name in BANDS:
        if score >= limit:
            return name
    return None


def need_score(r, what):
    assert r.get("score") is not None, "no score for %s: %s" % (what, show(r))
    return r["score"]


# -- sweep checks ---------------------------------------------------------------------
def never_rises(points, what, tol=0.):
    """points: [(x, rating)] with x rising = worse. The score may never be
    above the lowest score seen at a smaller x."""
    low, low_x, low_r = None, None, None
    bad = []
    for x, r in points:
        s = need_score(r, "%s at %r" % (what, x))
        if low is not None and s > low + tol:
            bad.append((s - low, x, r, low_x, low_r))
        if low is None or s < low:
            low, low_x, low_r = s, x, r
    if bad:
        first = bad[0]
        worst = max(bad, key=lambda t: t[0])
        pytest.fail(
            "%s: the rating rises %d times as the measure grows.\n"
            "  first: at %.4g the rating is %s, at the larger %.4g it is %s\n"
            "  worst (+%.1f): at %.4g %s, at the larger %.4g %s\n"
            "  the spec demands: never higher at a larger value"
            % (what, len(bad), first[3], show(first[4]), first[1], show(first[2]),
               worst[0], worst[3], show(worst[4]), worst[1], show(worst[2])))


def no_jump(points, what, most=2.):
    bad = []
    for (x0, r0), (x1, r1) in zip(points, points[1:]):
        s0 = need_score(r0, "%s at %r" % (what, x0))
        s1 = need_score(r1, "%s at %r" % (what, x1))
        if abs(s1 - s0) > most:
            bad.append((abs(s1 - s0), x0, r0, x1, r1))
    if bad:
        first, worst = bad[0], max(bad, key=lambda t: t[0])
        pytest.fail(
            "%s: %d jumps of more than %g points between neighbouring steps.\n"
            "  first: %.5g -> %.5g: %s -> %s\n"
            "  worst (%.1f points): %.5g -> %.5g: %s -> %s"
            % (what, len(bad), most, first[1], first[3], show(first[2]),
               show(first[4]), worst[0], worst[1], worst[3], show(worst[2]),
               show(worst[4])))


# -- the sweeps (cached: several tests read each) ---------------------------------------
OTHER = {30.: 80., 60.: 105., 110.: 55.}     # a second, matched pair far away


def gap_step(f):
    return .05 * min(1., f / 60.)


@functools.lru_cache(maxsize=None)
def gap_sweep(f, sign, shape, second):
    """One pair at f; the other belt's peak moves away by 0..14 Hz.
    sign +1: belt B's peak is the higher one, -1: belt A's."""
    out = []
    extra = [(OTHER[f], .7)] if second else []
    fixed = curve([(f, 1.)] + extra, shape)
    n = int(round(14. / gap_step(f)))
    for k in range(n + 1):
        g = k * gap_step(f)
        moved = curve([(f + g, 1.)] + extra, shape)
        a, b = (fixed, moved) if sign > 0 else (moved, fixed)
        out.append((g, rat(a, b)))
    return out


@functools.lru_cache(maxsize=None)
def level_sweep(f, stronger, shape):
    """Two matched pairs; the pair at f is q times as tall on one belt,
    q = 1 .. 30 in steps of 1 %. f None: the whole curve is q times as strong."""
    peaks = [(60., 1.), (105., .7)] if f is None else [(f, 1.), (OTHER[f], .7)]
    base = curve(peaks, shape)
    out = []
    for k in range(int(math.log(30.) / math.log(1.01)) + 2):
        q = 1.01 ** k
        if f is None:
            other = base * q
        else:
            other = curve([(f, q), (OTHER[f], .7)], shape)
        a, b = (other, base) if stronger == "A" else (base, other)
        out.append((q, rat(a, b)))
    return out


@functools.lru_cache(maxsize=None)
def lone_sweep(f, belt, shape):
    """One matched pair (height 1) far away; a peak at f on one belt only,
    height 0 .. 2 in steps of 0.01."""
    base = curve([(OTHER[f], 1.)], shape)
    out = []
    for k in range(201):
        h = .01 * k
        other = curve([(OTHER[f], 1.), (f, h)], shape)
        a, b = (other, base) if belt == "A" else (base, other)
        out.append((h, rat(a, b)))
    return out


FREQS = (30., 60., 110.)
SHAPES = ("gau", "lor")


# == Must hold ====================================================================
@pytest.mark.parametrize("shape", SHAPES)
def test_three_pairs_all_3hz_apart_not_excellent(shape):
    a = curve([(45., 1.), (75., .9), (110., .8)], shape)
    b = curve([(48., 1.), (78., .9), (113., .8)], shape)
    r = rat(a, b)
    assert r["verdict"] != "Excellent" and need_score(r, "3 pairs") < 85, (
        "A peaks 45/75/110 Hz, B peaks 48/78/113 Hz (%s): %s; the spec demands "
        "not Excellent" % (shape, show(r)))
    c = belts.combine([(F, a), (F, a)], [(F, b), (F, b)], fmin=FMIN, fmax=FMAX)
    assert c["rating"]["verdict"] != "Excellent", (
        "same, two runs each: %s" % show(c["rating"]))


@pytest.mark.parametrize("q", (4., 5., 10., 30., 100., 1000.))
@pytest.mark.parametrize("stronger", ("A", "B"))
def test_identical_shape_severe_level_is_check_the_belts(q, stronger):
    base = curve([(45., 1.), (75., .9), (110., .8)])
    a, b = (base * q, base) if stronger == "A" else (base, base * q)
    r = rat(a, b)
    assert need_score(r, "level") < 55 and r["verdict"] == "Check the belts", (
        "identical shapes, belt %s %gx as strong: %s; the spec demands below "
        "55 and 'Check the belts'" % (stronger, q, show(r)))


@pytest.mark.parametrize("q,pts", LEVEL_TABLE)
def test_level_points_table(q, pts):
    base = curve([(45., 1.), (75., .9), (110., .8)])
    r = rat(base, base * q)
    assert abs(need_score(r, "level") - (100 - pts)) <= 1, (
        "identical shapes, B %gx: %s; LEVEL_POINTS gives %d points, so %d"
        % (q, show(r), pts, 100 - pts))


def test_level_swap_between_runs_gives_no_rating():
    base = curve([(45., 1.), (75., .9), (110., .8)])
    ra = [(F, base * 1.), (F, base * 5.)]
    rb = [(F, base * 5.), (F, base * 1.)]
    c = belts.combine(ra, rb, fmin=FMIN, fmax=FMAX)
    r = c["rating"]
    each = [show(rat(x[1], y[1])) for x, y in zip(ra, rb)]
    assert c.get("rated") is False and r["score"] is None \
        and r["verdict"] == "Runs disagree", (
            "runs (A 1, B 5) then (A 5, B 1), same shapes: rated=%r, %s; run "
            "by run: %s; the spec demands no rating, 'Runs disagree'"
            % (c.get("rated"), show(r), each))
    words = (r.get("text") or "") + " " + " ".join(c.get("notes") or [])
    assert re.search(r"level|power|strong", words, re.I), (
        "the sentence does not name the level change: %r" % words)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("fa,fb", ((100., 60.), (45., 90.), (60., 100.)))
def test_near_equal_heights_do_not_flip_the_rating(shape, fa, fb):
    """Pair one (gap 0) is 1.001 or 0.999 as tall as pair two (gap 5 Hz)."""
    got = []
    for h in (1.001, .999):
        a = curve([(fa, h), (fb, 1.)], shape)
        b = curve([(fa, h), (fb + 5., 1.)], shape)
        got.append(rat(a, b))
    s = [need_score(r, "heights") for r in got]
    assert abs(s[0] - s[1]) <= 1 and got[0]["verdict"] == got[1]["verdict"], (
        "pair at %g Hz gap 0, pair at %g Hz gap 5 Hz (%s); first pair's height "
        "1.001: %s; 0.999: %s; the spec demands within 1 point, same verdict"
        % (fa, fb, shape, show(got[0]), show(got[1])))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("vary", ("aligned pair", "gap pair"))
def test_height_sweep_in_fine_steps_moves_at_most_1_point(shape, vary):
    """Rule 2: a 0.2 % change in one peak's height moves the rating by at
    most 1 point. Heights 0.3 .. 1.6 of the other pair, 0.2 % steps."""
    pts = []
    for k in range(int(math.log(1.6 / .3) / math.log(1.002)) + 2):
        h = .3 * 1.002 ** k
        h0, h1 = (h, 1.) if vary == "aligned pair" else (1., h)
        a = curve([(100., h0), (60., h1)], shape)
        b = curve([(100., h0), (65., h1)], shape)
        pts.append((h, rat(a, b)))
    no_jump(pts, "pairs at 100 Hz (gap 0) and 60/65 Hz (gap 5), height of the "
            "%s swept in 0.2 %% steps, %s" % (vary, shape), most=1.)


@pytest.mark.parametrize("shape", SHAPES)
def test_3hz_gap_costs_more_at_low_frequency(shape):
    got = {}
    for f in (30., 60., 150.):
        a, b = curve([(f, 1.)], shape), curve([(f + 3., 1.)], shape)
        got[f] = rat(a, b, fmax=200.)
    s = {f: need_score(r, "3 Hz at %g" % f) for f, r in got.items()}
    g = {f: -term(r, "frequency_gap")["effect"] for f, r in got.items()}
    msg = ("one pair 3 Hz apart (%s), sweep 5-200: at 30 Hz %s; at 60 Hz %s; at "
           "150 Hz %s; the spec demands cost(30) > cost(60) > cost(150)"
           % (shape, show(got[30.]), show(got[60.]), show(got[150.])))
    assert s[30.] < s[60.] < s[150.], msg
    assert g[30.] > g[60.] > g[150.], msg
    # 60 Hz scores as GAP_POINTS says: 3 Hz = 15 points
    assert abs(g[60.] - 15.) <= 2., msg + "; 3 Hz at 60 Hz is 15 gap points"


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("second", (False, True))
@pytest.mark.parametrize("sign", (1, -1))
@pytest.mark.parametrize("f", FREQS)
def test_larger_gap_never_raises(f, sign, second, shape):
    never_rises(gap_sweep(f, sign, shape, second),
                "gap sweep 0..14 Hz, pair at %g Hz, belt %s's peak the higher "
                "one, %s, %s" % (f, "B" if sign > 0 else "A", shape,
                                 "with a matched pair at %g Hz" % OTHER[f]
                                 if second else "one pair only"))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("stronger", ("A", "B"))
@pytest.mark.parametrize("f", (None,) + FREQS)
def test_larger_level_ratio_never_raises(f, stronger, shape):
    never_rises(level_sweep(f, stronger, shape),
                "level sweep 1..30x in 1 %% steps, %s, belt %s stronger, %s"
                % ("whole curve" if f is None else "peak at %g Hz only" % f,
                   stronger, shape))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("belt", ("A", "B"))
@pytest.mark.parametrize("f", FREQS)
def test_taller_lone_peak_never_raises(f, belt, shape):
    never_rises(lone_sweep(f, belt, shape),
                "lone peak at %g Hz on belt %s, height 0..2 of the matched "
                "pair at %g Hz, %s" % (f, belt, OTHER[f], shape))


def test_identical_curves_rate_100():
    peaks = [(45., 1.), (70., .8), (95., .7), (118., .6), (28., .6)]
    for shape in SHAPES:
        for n in range(1, 6):
            for noise in (0., .02):
                a = curve(peaks[:n], shape, noise=noise, seed=n)
                r = rat(a, a.copy())
                assert r["score"] == 100 and r["verdict"] == "Excellent", (
                    "identical curves, %d peaks, %s, noise %g: %s; the spec "
                    "demands 100" % (n, shape, noise, show(r)))
                c = belts.combine([(F, a)] * 2, [(F, a.copy())] * 2,
                                  fmin=FMIN, fmax=FMAX)
                assert c["rating"]["score"] == 100 and c.get("rated"), (
                    "identical curves, two runs each, %d peaks: %s"
                    % (n, show(c["rating"])))


# == random cases: number and band, symmetry, scale ==================================
def random_case(rng):
    """Peaks of both belts with gaps, level differences and lone peaks."""
    n = int(rng.integers(1, 5))
    centres = np.sort(rng.uniform(15., 128., n))
    pa, pb = [], []
    for c in centres:
        h = float(rng.uniform(.15, 1.))
        w = float(rng.uniform(1.8, 4.))
        kind = rng.random()
        if kind < .15:
            pa.append((float(c), h, w))                  # belt A only
        elif kind < .30:
            pb.append((float(c), h, w))                  # belt B only
        else:
            g = float(rng.choice([0., rng.uniform(-1., 1.), rng.uniform(-6., 6.),
                                  rng.uniform(-13., 13.)]))
            q = float(rng.choice([1., rng.uniform(.8, 1.25),
                                  10. ** rng.uniform(-1., 1.)]))
            pa.append((float(c), h, w))
            pb.append((float(c + g), h * q, w))
    if not pa:
        pa.append((60., .5, 2.5))
    if not pb:
        pb.append((60., .5, 2.5))
    lev = float(rng.choice([1., 1., 10. ** rng.uniform(-1.5, 1.5)]))
    shape = "lor" if rng.random() < .5 else "gau"
    noise = float(rng.choice([0., .01, .03]))
    return dict(pa=pa, pb=pb, lev=lev, shape=shape, noise=noise,
                seed=int(rng.integers(1 << 30)))


def build(c):
    a = curve(c["pa"], c["shape"], c["noise"], c["seed"])
    b = curve(c["pb"], c["shape"], c["noise"], c["seed"] + 1, level=c["lev"])
    return a, b


def case_text(c):
    return ("A peaks %s; B peaks %s (Hz, height, half width); B level x%.4g; "
            "%s; noise %g; seed %d" % (
                [tuple(round(v, 3) for v in p) for p in c["pa"]],
                [tuple(round(v, 3) for v in p) for p in c["pb"]],
                c["lev"], c["shape"], c["noise"], c["seed"]))


@functools.lru_cache(maxsize=None)
def random_results():
    rng = np.random.default_rng(440)
    out = []
    for _ in range(2000):
        c = random_case(rng)
        a, b = build(c)
        out.append((c, cmp_(a, b), cmp_(b, a)))
    return out


def fail_list(bad, head, total):
    if bad:
        pytest.fail("%s: %d of %d cases.\n  %s" % (head, len(bad), total,
                                                   "\n  ".join(bad[:3])))


def test_number_and_band_agree_over_2000_random_cases():
    bad = []
    for c, res, _ in random_results():
        r = res["rating"]
        s = r["score"]
        if s is None:
            bad.append("no score: %s | %s" % (show(r), case_text(c)))
            continue
        want = band_of(s)
        ok = (float(s) == float(int(s)) and 0 <= s <= 100
              and (r["verdict"] == want if want else r["verdict"] in LOW))
        if not ok:
            bad.append("%s, the number says %s | %s"
                       % (show(r), want or "below 55", case_text(c)))
    fail_list(bad, "shown number and band disagree (or the score is not a "
              "whole number 0..100)", 2000)


def test_any_single_term_of_46_or_more_is_below_55_random():
    bad = []
    for c, res, _ in random_results():
        r = res["rating"]
        big = [t for t in r["terms"] if not t.get("shown_only")
               and -t["effect"] >= 46.]
        if big and (r["score"] is None or r["score"] >= 55
                    or r["verdict"] not in LOW):
            bad.append("%s | %s" % (show(r), case_text(c)))
    fail_list(bad, "a term of 46 points or more, yet the rating is not below "
              "55", 2000)


def test_rating_is_100_minus_the_four_terms_random():
    bad = []
    for c, res, _ in random_results():
        r = res["rating"]
        if r["score"] is None:
            continue
        names = sorted(t["name"] for t in r["terms"] if not t.get("shown_only"))
        off = sum(-t["effect"] for t in r["terms"] if not t.get("shown_only"))
        if names != ["frequency_gap", "level", "similarity", "unpaired"] \
                or abs(max(0., 100. - off) - r["score"]) > 1.01 \
                or any(t["effect"] > 0 for t in r["terms"]):
            bad.append("%s, 100 - points = %.1f | %s"
                       % (show(r), 100. - off, case_text(c)))
    fail_list(bad, "the rating is not 100 minus the four terms' points", 2000)


def test_swapping_a_and_b_gives_the_same_rating_random():
    bad, worst = [], 0.
    for c, res, back in random_results():
        r, q = res["rating"], back["rating"]
        if r["score"] != q["score"] or r["verdict"] != q["verdict"]:
            d = abs((r["score"] or 0) - (q["score"] or 0))
            worst = max(worst, d)
            bad.append((d, "A,B: %s; B,A: %s | %s"
                        % (show(r), show(q), case_text(c))))
    bad.sort(key=lambda t: -t[0])
    fail_list([t[1] for t in bad], "swapping the belts changes the rating "
              "(largest difference %.0f points; worst first)" % worst, 2000)


def test_scaling_both_curves_gives_the_same_rating_random():
    bad = []
    for c, res, _ in random_results()[:400]:
        a, b = build(c)
        for k in (1e-9, 1e-3, 7.3, 1e6):
            q = rat(a * k, b * k)
            r = res["rating"]
            if q["score"] != r["score"] or q["verdict"] != r["verdict"]:
                bad.append("x1: %s; x%g: %s | %s"
                           % (show(r), k, show(q), case_text(c)))
    fail_list(bad, "scaling both curves by one factor changes the rating", 1600)


def test_lines_up_only_said_when_tall_pairs_line_up_random():
    """Rule 3: the text may say the tallest peaks line up only when every
    pair with rel >= 0.8 is within the free gap."""
    bad = []
    for c, res, _ in random_results():
        r = res["rating"]
        rows = res.get("pairs") or []
        if not rows or r["score"] is None:
            continue
        top = max(max(x["a_psd"], x["b_psd"]) for x in rows)
        apart = [abs(x["b_fine_hz"] - x["a_fine_hz"]) for x in rows
                 if max(x["a_psd"], x["b_psd"]) >= .85 * top]
        words = " ".join([r.get("text") or ""] +
                         [t.get("text") or "" for t in r["terms"]])
        says = re.search(r"tallest peaks? (line|lines) up", words, re.I)
        if says and max(apart) > 1.2:
            bad.append("tall pairs %s Hz apart, text %r | %s | %s"
                       % ([round(x, 2) for x in apart], r.get("text"), show(r),
                          case_text(c)))
        # (pairs from rel 0.75 up, to stay clear of the 0.8 limit; cases with
        # a lone peak on each belt are left out: two such peaks can be read
        # as one pair far apart, which the pair rows do not list)
        near = [abs(x["b_fine_hz"] - x["a_fine_hz"]) for x in rows
                if max(x["a_psd"], x["b_psd"]) >= .75 * top]
        both_lone = res.get("unpaired_a") and res.get("unpaired_b")
        if r["verdict"] == "Check tension" and max(near) < .45 \
                and not both_lone:
            bad.append("'Check tension' while every tall pair is within "
                       "0.45 Hz (%s) | %s | %s" % (
                           [round(x, 2) for x in near], show(r), case_text(c)))
    fail_list(bad, "verdict words against rule 3", 2000)


# == symmetry and scale on the sweeps ================================================
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("f", FREQS)
def test_gap_sweep_is_the_same_in_both_directions(f, shape):
    """B's peak higher by g, against A's peak higher by g (the curves
    swapped): one rule, one rating."""
    bad = []
    for (g, r), (_, q) in zip(gap_sweep(f, 1, shape, True),
                              gap_sweep(f, -1, shape, True)):
        if r["score"] != q["score"] or r["verdict"] != q["verdict"]:
            bad.append((abs((r["score"] or 0) - (q["score"] or 0)),
                        "gap %.3f Hz at %g Hz (%s): A,B %s; B,A %s"
                        % (g, f, shape, show(r), show(q))))
    worst = max(bad, key=lambda t: t[0]) if bad else None
    if bad:
        pytest.fail("swapping the belts changes the rating at %d of %d gaps; "
                    "first: %s; worst: %s" % (len(bad), len(gap_sweep(
                        f, 1, shape, True)), bad[0][1], worst[1]))


# == continuity ======================================================================
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("second", (False, True))
@pytest.mark.parametrize("f", FREQS)
def test_gap_sweep_has_no_jump(f, second, shape):
    """0..14 Hz: through the free gap, the table, and the pairing distance
    (10 Hz), where the pair turns into two lone peaks."""
    no_jump(gap_sweep(f, 1, shape, second),
            "gap sweep 0..14 Hz in %.3g Hz steps, pair at %g Hz, %s, %s"
            % (gap_step(f), f, shape, "with a matched pair at %g Hz" % OTHER[f]
               if second else "one pair only"))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("f", (None,) + FREQS)
def test_level_sweep_has_no_jump(f, shape):
    no_jump(level_sweep(f, "B", shape),
            "level sweep 1..30x in 1 %% steps, %s, %s"
            % ("whole curve" if f is None else "peak at %g Hz only" % f, shape))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("f", FREQS)
def test_lone_peak_sweep_has_no_jump(f, shape):
    no_jump(lone_sweep(f, "A", shape),
            "lone peak at %g Hz on belt A, height 0..2 in steps of 0.01, %s"
            % (f, shape))


@pytest.mark.parametrize("taper", (None, FMAX))
@pytest.mark.parametrize("case", ("pair 3 Hz apart", "matched pair",
                                  "lone peak on A", "pair 3 Hz apart, tallest"))
def test_peak_moving_through_the_sweep_end_has_no_jump(case, taper):
    """A peak travels from 115 to 142 Hz, across the end of the sweep (135),
    in 0.05 Hz steps; a matched pair stays at 50 Hz."""
    h = 1.3 if case.endswith("tallest") else .7
    pts = []
    for k in range(int(27. / .05) + 1):
        f = 115. + .05 * k
        if case.startswith("pair 3 Hz apart"):
            pa, pb = [(50., 1.), (f, h)], [(50., 1.), (f + 3., h)]
        elif case == "matched pair":
            pa, pb = [(50., 1.), (f, h)], [(50., 1.), (f, h)]
        else:
            pa, pb = [(50., 1.), (f, h)], [(50., 1.)]
        pts.append((f, rat(curve(pa, taper=taper), curve(pb, taper=taper))))
    what = ("%s (height %g) moving 115..142 Hz across the sweep end at 135, "
            "matched pair at 50 Hz, %s" % (
                case, h, "drive fading at 135 Hz" if taper else "curve "
                "measured beyond the sweep"))
    no_jump(pts, what)
    if case == "matched pair":
        low = min(pts, key=lambda t: need_score(t[1], what))
        assert low[1]["score"] >= 97, (
            "%s: identical curves, yet at %.2f Hz the rating is %s"
            % (what, low[0], show(low[1])))


@pytest.mark.parametrize("f", FREQS)
def test_reading_error_is_free_at_any_frequency(f):
    """Rule 1: an absolute gap up to 0.5 Hz costs nothing whatever the
    frequency (gaussian peaks: the fine reading is exact)."""
    for g in (.2, .4):
        a, b = curve([(f, 1.)], "gau"), curve([(f + g, 1.)], "gau")
        r = rat(a, b)
        assert term(r, "frequency_gap")["effect"] == 0, (
            "one pair at %g Hz, %.1f Hz apart: %s; the spec demands no gap "
            "points up to 0.5 Hz" % (f, g, show(r)))


# == verdict words (rule 3) ==========================================================
def test_gap_in_a_small_pair_is_not_check_tension():
    a = curve([(50., 1.), (100., .55)])
    b = curve([(50., 1.), (108., .55)])
    extra_a = curve([(50., 1.), (100., .55), (25., .9)])   # pushes it below 55
    for x, y, what in ((a, b, "tall pair at 50 Hz matched, pair at 100/108"),
                       (extra_a, b, "same plus a lone peak at 25 Hz on A")):
        r = rat(x, y)
        assert r["verdict"] != "Check tension", (
            "%s: %s; the tall pair carries no gap, so the spec demands not "
            "'Check tension'" % (what, show(r)))


@pytest.mark.parametrize("f,g", ((60., 6.), (40., 4.), (90., 8.)))
def test_gap_in_the_tall_pair_is_check_tension(f, g):
    r = rat(curve([(f, 1.)]), curve([(f + g, 1.)]))
    assert r["verdict"] == "Check tension", (
        "one pair at %g Hz, %g Hz apart: %s; the spec demands 'Check tension'"
        % (f, g, show(r)))
    assert not re.search(r"tallest peaks? lines? up", r.get("text") or "", re.I), (
        "text says the tallest peaks line up: %r" % r.get("text"))


# == repeat runs =====================================================================
BASE = [(45., 1.), (75., .9), (110., .8)]


def runs(levels, peaks=BASE, noise=.01, seed=0):
    return [(F, curve(peaks, noise=noise, seed=seed + k, level=lv))
            for k, lv in enumerate(levels)]


def comb(ra, rb):
    return belts.combine(ra, rb, fmin=FMIN, fmax=FMAX)


@pytest.mark.parametrize("swap", (1.05, 1.2, 1.4, 1.6, 2., 2.5, 3., 4., 5., 10.))
def test_level_swap_never_hides_what_each_run_shows(swap):
    """Runs (A 1, B s) then (A s, B 1): either no rating, or a rating that
    is not far above what the runs give one by one."""
    ra, rb = runs((1., swap), seed=1), runs((swap, 1.), seed=11)
    c = comb(ra, rb)
    each = [rat(x[1], y[1]) for x, y in zip(ra, rb)]
    best = max(need_score(e, "one run") for e in each)
    r = c["rating"]
    msg = ("runs (A 1, B %g) then (A %g, B 1), same shapes: rated=%r, %s; run "
           "by run: %s" % (swap, swap, c.get("rated"), show(r),
                           [show(e) for e in each]))
    if c.get("rated"):
        assert r["score"] <= best + 6, msg + (
            "; the rating of the mean hides the level difference of every run")
    else:
        assert r["score"] is None and r["verdict"] == "Runs disagree", msg
    if swap >= 3.:
        assert not c.get("rated"), msg + "; the spec demands no rating"
    if swap <= 1.2:
        assert c.get("rated"), msg + "; a %g x change is no reason to refuse" % swap


@pytest.mark.parametrize("levels,rated", (((1., 1.03, 1.06), True),
                                          ((1., 1.1), True),
                                          ((1., 2., 4.), False),
                                          ((1., 1., 5.), False),
                                          ((5., 1.), False)))
@pytest.mark.parametrize("belt", ("A", "B"))
def test_level_drift_of_one_belt(levels, rated, belt):
    drift = runs(levels, seed=3)
    steady = runs((1.,) * len(levels), seed=13)
    c = comb(drift, steady) if belt == "A" else comb(steady, drift)
    r = c["rating"]
    msg = ("belt %s's runs at levels %s, the other belt steady, same shapes: "
           "rated=%r, %s, notes %r" % (belt, levels, c.get("rated"), show(r),
                                       c.get("notes")))
    assert bool(c.get("rated")) is rated, msg + (
        "; the spec demands %s" % ("a rating" if rated else "no rating"))
    if not rated:
        assert r["score"] is None and r["verdict"] == "Runs disagree", msg
        words = (r.get("text") or "") + " " + " ".join(c.get("notes") or [])
        assert re.search(r"level|power|strong", words, re.I), (
            msg + "; the sentence must name the level change")
        assert c.get("health") is None, msg + "; old health shown beside no rating"


def test_stable_repeat_runs_rate_like_one_run():
    pb = [(47.5, 1.), (75., .9), (110., .8)]
    ra, rb = runs((1., 1., 1.), seed=5), runs((1., 1., 1.), pb, seed=15)
    c = comb(ra, rb)
    one = rat(ra[0][1], rb[0][1])
    assert c.get("rated") and abs(c["rating"]["score"] - one["score"]) <= 3, (
        "three steady runs, A 45/75/110, B 47.5/75/110: combined %s, run 1 "
        "alone %s" % (show(c["rating"]), show(one)))
    t = term(c["rating"], "repeatability")
    assert t["shown_only"] and t["effect"] == 0 and t["value"] is not None, t


@pytest.mark.parametrize("na,nb", ((3, 2), (2, 3), (2, 1), (1, 2), (4, 2)))
def test_unequal_repeat_counts_use_complete_pairs_and_say_so(na, nb):
    pb = [(47.5, 1.), (75., .9), (110., .8)]
    one_a = curve(BASE, noise=.01, seed=7)
    one_b = curve(pb, noise=.01, seed=8)
    c = comb([(F, one_a)] * na, [(F, one_b)] * nb)
    n = min(na, nb)
    ref = comb([(F, one_a)] * n, [(F, one_b)] * n)
    msg = ("%d runs of A, %d of B (each belt's runs identical): rated=%r, "
           "repeats=%r, %s, notes %r; with %d each: %s"
           % (na, nb, c.get("rated"), c.get("repeats"), show(c["rating"]),
              c.get("notes"), n, show(ref["rating"])))
    assert c.get("rated") and c.get("repeats") == n, msg
    assert c["rating"]["score"] == ref["rating"]["score"] \
        and c["rating"]["verdict"] == ref["rating"]["verdict"], msg
    notes = " ".join(str(x) for x in c.get("notes") or [])
    assert re.search(r"left out|without a partner|no partner|not used", notes,
                     re.I), msg + "; the spec demands one visible note that a " \
        "run without a partner was left out"
    assert not re.search(r"left out|without a partner", " ".join(
        str(x) for x in ref.get("notes") or []), re.I), (
            "equal counts, yet a note says a run was left out: %r"
            % ref.get("notes"))


# == no usable signal ================================================================
def flats():
    return {"zeros": np.zeros(len(F)), "constant": np.full(len(F), 3.),
            "nan": np.full(len(F), np.nan)}


@pytest.mark.parametrize("kind", ("zeros", "constant", "nan"))
@pytest.mark.parametrize("belt", ("A", "B"))
def test_flat_single_run_is_not_rated(kind, belt):
    good, flat = curve(BASE), flats()[kind]
    one = comb([(F, flat)], [(F, good)]) if belt == "A" \
        else comb([(F, good)], [(F, flat)])
    two = comb([(F, flat)] * 2, [(F, good)] * 2) if belt == "A" \
        else comb([(F, good)] * 2, [(F, flat)] * 2)
    r = one["rating"]
    msg = ("one run, belt %s %s: rated=%r, %s, text %r"
           % (belt, kind, one.get("rated"), show(r), r.get("text")))
    assert one.get("rated") is False, msg + "; the spec demands rated False"
    assert r["score"] is None and r["verdict"] == "No usable signal", msg
    strip = lambda s: re.sub(r"^Run \d+ of belt [AB] is flat", "", s or "")
    assert re.search(r"flat|no usable signal", r.get("text") or "", re.I), msg
    assert strip(r.get("text")).split(":", 1)[-1] == \
        strip(two["rating"].get("text")).split(":", 1)[-1], (
            msg + "; with two runs the sentence is %r; the spec demands the "
            "same sentence" % two["rating"].get("text"))


@pytest.mark.parametrize("other", ("rated", "flat", "runs disagree"))
def test_sensors_side_by_side_name_a_missing_signal(other):
    good, flat = curve(BASE, noise=.01), np.zeros(len(F))
    dead = comb([(F, flat)] * 2, [(F, good)] * 2)
    if other == "rated":
        second = comb([(F, good)] * 2, [(F, good)] * 2)
    elif other == "flat":
        second = comb([(F, good)] * 2, [(F, flat)] * 2)
    else:
        second = comb(runs((1., 5.)), runs((5., 1.), seed=9))
    for order in (("s1", "s2"), ("s2", "s1")):
        s = belts.sensors({order[0]: dead, order[1]: second})
        note = (s or {}).get("note") or ""
        msg = ("sensor %s has a flat belt A (rating %s), the other is %s "
               "(%s): note %r" % (order[0], show(dead["rating"]), other,
                                  show(second["rating"]), note))
        assert re.search(r"signal|flat", note, re.I), (
            msg + "; the spec demands it be described as no usable signal")
        if other != "runs disagree":
            assert not re.search(r"disagree", note, re.I), (
                msg + "; never as 'runs disagree'")
        row = [x for x in s["rows"] if x["chip"] == order[0]][0]
        assert row.get("rating_verdict") == "No usable signal", (msg, row)


def test_version_is_2():
    assert belts.RATING_VERSION == 2
    assert rat(curve(BASE), curve(BASE))["version"] == 2


# == attacks next to another peak ====================================================
# The same properties with a second resonance 8 to 12 Hz away on the same belt
# (a double peak), where a peak can stop being found as a peak of its own.
NEAR = (
    # name, fixed peaks (both belts), swept pair's frequency, height, shape, sign
    ("pair at 75 Hz (0.45) moving down towards a peak at 55 Hz",
     ((55., 1.),), 75., .45, "gau", -1),
    ("pair at 30 Hz (0.45) moving up towards a peak at 45 Hz",
     ((45., 1.), (128., .8)), 30., .45, "lor", 1),
    ("pair at 30 Hz (0.9) moving up towards a peak at 55 Hz",
     ((55., 1.),), 30., .9, "gau", 1),
    ("pair at 75 Hz (0.2) moving down towards a peak at 55 Hz",
     ((55., 1.),), 75., .2, "lor", -1),
)


@functools.lru_cache(maxsize=None)
def near_sweep(k):
    _name, fixed, f, h, shape, sign = NEAR[k]
    out = []
    step = gap_step(f)
    for n in range(int(round(16. / step)) + 1):
        g = n * step
        a = curve(list(fixed) + [(f, h)], shape)
        b = curve(list(fixed) + [(f + sign * g, h)], shape)
        out.append((g, rat(a, b)))
    return out


@pytest.mark.parametrize("k", range(len(NEAR)))
def test_larger_gap_never_raises_next_to_another_peak(k):
    name, fixed, f, h, shape, sign = NEAR[k]
    never_rises(near_sweep(k), "gap sweep 0..16 Hz, %s, both belts also have "
                "peaks %s, %s" % (name, list(fixed), shape))


@pytest.mark.parametrize("k", range(len(NEAR)))
def test_gap_sweep_next_to_another_peak_has_no_jump(k):
    name, fixed, f, h, shape, sign = NEAR[k]
    no_jump(near_sweep(k), "gap sweep 0..16 Hz in %.3g Hz steps, %s, both "
            "belts also have peaks %s, %s" % (gap_step(f), name, list(fixed),
                                              shape))


SHRINK = ((75., .4, ((45., .9), (110., .5))), (45., 1., ((75., .9), (110., .8))),
          (110., 1., ((30., 1.), (60., .3))))


@functools.lru_cache(maxsize=None)
def shrink_sweep(k, weaker, shape):
    """The pair at f is q times as tall on one belt because the OTHER belt's
    peak shrinks, q = 1 .. 30 in 1 % steps."""
    f, h, others = SHRINK[k]
    full = curve(list(others) + [(f, h)], shape)
    out = []
    for n in range(int(math.log(30.) / math.log(1.01)) + 2):
        q = 1.01 ** n
        small = curve(list(others) + [(f, h / q)], shape)
        a, b = (small, full) if weaker == "A" else (full, small)
        out.append((q, rat(a, b)))
    return out


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("weaker", ("A", "B"))
@pytest.mark.parametrize("k", range(len(SHRINK)))
def test_larger_level_ratio_by_a_shrinking_peak_never_raises(k, weaker, shape):
    f, h, others = SHRINK[k]
    never_rises(shrink_sweep(k, weaker, shape),
                "level sweep 1..30x in 1 %% steps: the peak at %g Hz (height "
                "%g) shrinks on belt %s; both belts also have peaks %s, %s"
                % (f, h, weaker, list(others), shape))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("k", range(len(SHRINK)))
def test_shrinking_peak_level_sweep_has_no_jump(k, shape):
    f, h, others = SHRINK[k]
    no_jump(shrink_sweep(k, "B", shape),
            "level sweep 1..30x in 1 %% steps: the peak at %g Hz (height %g) "
            "shrinks on belt B; both belts also have peaks %s, %s"
            % (f, h, list(others), shape))


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("d", (8., 10.))
def test_double_peak_height_in_fine_steps_moves_at_most_1_point(d, shape):
    """Rule 2 on a double peak: belt A has peaks at 60 and 60+d Hz, belt B
    the one at 60 Hz. The second peak's height 0.8 .. 1.25 of the first, in
    0.2 % steps."""
    pts = []
    for k in range(int(math.log(1.25 / .8) / math.log(1.002)) + 2):
        h = .8 * 1.002 ** k
        pts.append((h, rat(curve([(60., 1.), (60. + d, h)], shape),
                           curve([(60., 1.)], shape))))
    no_jump(pts, "A peaks 60 Hz (1.0) and %g Hz (h), B peak 60 Hz (1.0), %s, h "
            "swept in 0.2 %% steps" % (60. + d, shape), most=1.)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("d", (10., 12., 25.))
def test_lone_peak_next_to_a_pair_never_raises_and_has_no_jump(d, shape):
    pts = []
    for k in range(201):
        h = .01 * k
        pts.append((h, rat(curve([(60., 1.), (100., .8), (60. + d, h)], shape),
                           curve([(60., 1.), (100., .8)], shape))))
    what = ("lone peak on belt A at %g Hz, height 0..2 in steps of 0.01; both "
            "belts have peaks 60 Hz (1.0) and 100 Hz (0.8), %s" % (60. + d, shape))
    never_rises(pts, what)
    no_jump(pts, what)
