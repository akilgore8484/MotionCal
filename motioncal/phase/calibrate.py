# MotionCal phase calibration: identification, acceptance and table building
#
# Pure computation, no Klipper. The Klipper side (runner.py) runs the strokes
# and feeds the measurements in; this module decides what to apply next and
# builds the profile at the end. Method: docs/behaviour-spec.md, part A4.
#
# Conventions
# * The lock-in gives, per harmonic h, a complex amplitude a with
#   acc(theta) ~ Re{a e^{i h theta}} (mm/s^2, along the motor's direction).
# * A correction of harmonic h is a complex c with
#   shift(theta) = Re{c e^{i h theta}} (electrical radians). In a profile
#   table that is re = Re(c), im = -Im(c) (shift = re cos + im sin).
# * Linear model per speed, direction and harmonic: a = d + G c.
#   d: what the motor does uncorrected, G: how the printer answers to a
#   correction. Optimum c* = -d / G.
#
# This file may be distributed under the terms of the GNU GPLv3 license.

import cmath
import math

import numpy as np

from . import tables

PROBE_RAD = {1: 0.010, 2: 0.010, 4: 0.010, 8: 0.004}
# Largest correction accepted per harmonic (electrical radians). Raised in
# 0.5.1 after the first real calibration: that motor needs 60-76 mrad of H2,
# consistently across 10-100 mm/s (upstream's 60 mrad limit rejected it).
LIMIT_RAD = {1: 0.10, 2: 0.12, 4: 0.08, 8: 0.03}
MIN_SNR = 3.0            # uncorrected harmonic vs noise
MIN_PROBE_SNR = 3.0      # probe response |G| p vs noise
MAX_RESIDUAL = 0.30      # identification residual / probe response ...
MAX_RESIDUAL_D = 0.10    # ... or / |d| when the error is much larger than
#                          the probe response (the measured correction is
#                          checked before it is kept either way)
IMPROVE = 0.80           # accepted when |a| <= IMPROVE * |d| ...
NOISE_DONE = 2.0         # ... or |a| <= NOISE_DONE * noise
REFINE_STEPS = 2
# A point that came through the residual gate ONLY by the scatter rule (its
# residual is beyond both limits above, so 0.40.3 would have called it
# "inconsistent probes"; see MAX_RESIDUAL_SCATTER below) is kept only if a
# measured pass with its correction leaves at most this share of the
# harmonic: it has to halve it, and "down to the noise" does not count for
# it. MotionCal's own choice (0.41.0, after the review of the scatter rule).
# Why: the scatter rule allows a large harmonic at high frequency a large
# residual (13 % of the harmonic per stroke at 700 Hz, times 2.5), and there
# it lets through points whose strokes really disagree. Monte Carlo of the
# whole point procedure with a known truth (development notes 0.41.0, PHASE2),
# kept and truly worse than uncorrected, per cent of all points, with 0.8 for
# every point and then with this rule: every stroke scattered by 0.4 x a
# large harmonic at 700 Hz 1.32 -> 0.08 (0.40.3: 0.02), by 0.8 x 1.24 ->
# 0.64, a harmonic that turns 0.2 rad per stroke 0.12 -> 0.00; kept with
# more than 80 % left 4.8 -> 1.3 at worst. Good weak points pay little: a
# linear point at the edge of the size gates is kept in 31 % of cases
# instead of 35 % (0.40.3: 19 %). A point that needed the second set of
# strokes and then passed within the limits is judged with IMPROVE.
IMPROVE_SCATTER = 0.50


def need_share(admitted_by):
    """The share of the uncorrected harmonic a measured pass must get down
    to before the correction is kept, by the way the point came through the
    residual gate ("limits" or "scatter")."""
    return IMPROVE_SCATTER if admitted_by == "scatter" else IMPROVE


# A point whose probes disagree is measured once more (baseline and the three
# probes again, in the same run) when the uncorrected harmonic is at least
# this large, and judged again on all eight strokes together (0.41.0).
# MotionCal's own choice: below half a micrometre the four extra passes cost
# more time than the point is worth.
REMEASURE_MIN_UM = 0.5
# The residual gate and the size gates must not fight (0.41.0). The size gates
# let a point in at a probe response of 3 x the noise between the harmonics,
# which on a real printer is about twice the true scatter of one stroke; at
# that level four strokes of a perfectly linear point leave a residual above
# MAX_RESIDUAL of the probe response half of the time (Monte Carlo: 45 to 67 %
# at a true probe signal-to-scatter of 1.5 to 2, 13 to 18 % at 3). So a point
# is not called "inconsistent probes" while the scatter its own fit measures
# is within this many times the scatter expected for its strokes
# (stroke_scatter, below): what noise alone explains is not a disagreement.
# 2.5 is MotionCal's own choice from the same Monte Carlo with the expected
# scatter off by its measured error for a single point (a factor 1.65 either
# way, one sigma): the smallest of 1.5, 2, 2.5, 3 that keeps such rejections
# under 5 % at every signal level (4.2 % at worst; 8.7 % with 2). A stroke
# disturbed by more than about 5.5 x the expected scatter, or probes that
# follow another law than a = d + G c, are still rejected by the two limits
# above. That holds where the expected scatter is small against the harmonic
# (a small or a low-frequency point). For a large harmonic at high frequency
# the allowance is itself large, and a point with one stroke off by half the
# harmonic, or a response that follows another law, passes this gate at
# 700 Hz in 56 to 71 % of cases (0.40.3: 1 to 2 %). Such a point is let in
# "by the scatter rule" and has to show more in the measured check
# (IMPROVE_SCATTER above). tests/test_phase_gates.py holds the Monte Carlo.
MAX_RESIDUAL_SCATTER = 2.5


# -- how much one stroke's reading of a harmonic scatters (0.41.0) -------------
#
# Until 0.40.3 "noise" was one figure per stroke: the median of the lock-in at
# 13 orders between the harmonics. On the 20 verification motor runs of
# 2026-12-18 to -21 (four printers, ADXL345 and Beacon; every stroke there is
# repeated three times) the real scatter between repeats of the same stroke
# was 1.42 times that figure in the median, where 0.92 would be right for
# three repeats. It reads right where the harmonic is small, and low by a
# factor that grows with the harmonic's own size (3.4 times at 50 x noise).
# It leaves out two things:
#
# * The harmonic itself is not the same from stroke to stroke. Its size
#   changes by about 2 %, and its phase by an amount that grows with
#   frequency, as a timing offset of some tens of microseconds between the
#   accelerometer's clock and the step times would give (the harmonics of one
#   stroke turn together). Both are in proportion to the harmonic, so they
#   cannot show at orders where the motor puts nothing.
# * The noise next to a harmonic is not the median over orders 1.25 to 7.5
#   (see NEAR_OFFSETS in analysis/orders.py).
#
# stroke_scatter() adds the two. With the two constants below the same
# comparison reads 0.91 in the median (per motor run 0.62 to 1.14; before
# 0.99 to 2.06), level across harmonic size, frequency and harmonic. The
# constants were fitted to those runs; another printer or sensor can differ
# (the timing term alone ranged from 0 to about 75 us between the runs).
#
# No ceiling on the frequency part. One was tried after the 0.41.0 review
# (the part held at what it is at 350, 425, 500, 600 or 700 Hz) because the
# rule is lenient for a large harmonic at 700 Hz. A ceiling low enough to
# take most of that leniency away (350 or 425 Hz) calls 5 to 17 % of clean
# points at 700 Hz and 24 to 46 % at 1 kHz inconsistent when their strokes
# scatter as this model says, and on the real repeats above 500 Hz the
# figure would then read 1.3 to 1.5 times too low; one that does not (600 or
# 700 Hz) leaves the leniency. So the measured check carries that case
# instead (IMPROVE_SCATTER). Numbers: development notes 0.41.0, PHASE2.
SCATTER_GAIN = 0.02      # share of the harmonic's own size
SCATTER_TIME = 30e-6     # seconds of timing scatter between strokes


def stroke_scatter(noise_near, amp, freq):
    """Expected scatter (mm/s^2, RMS of the complex reading) of one stroke's
    reading of a harmonic: the noise at the orders next to it, plus the part
    that goes with the harmonic's own size `amp` at frequency `freq` (Hz)."""
    k2 = SCATTER_GAIN ** 2 + (2. * math.pi * freq * SCATTER_TIME) ** 2
    return math.sqrt(noise_near ** 2 + k2 * amp ** 2)


GAP_TURN_DEG = {1: 45., 2: 45., 4: 75., 8: 75.}
GAP_SIZE = {1: 2.0, 2: 2.5, 4: 2.5, 8: 2.5}


def to_table(c):
    return [c.real, -c.imag]


def from_table(re, im):
    return complex(re, -im)


def probe_set(harmonics):
    """Three probe corrections {h: c} (plus the baseline 0). Probe phases
    run 0/120/240 deg, counter-rotating on alternate harmonics, so a linear
    coupling between neighbouring harmonics averages out of the fit."""
    out = []
    for k in range(3):
        c = {}
        for j, h in enumerate(sorted(harmonics)):
            sgn = 1 if j % 2 == 0 else -1
            c[h] = PROBE_RAD.get(h, 0.01) * cmath.exp(
                1j * sgn * 2 * math.pi * k / 3)
        out.append(c)
    return out


def identify(cs, as_):
    """Least squares for a = d + G c. Returns (d, G, rms residual)."""
    A = np.array([[1.0, c] for c in cs], dtype=complex)
    b = np.array(as_, dtype=complex)
    sol, *_ = np.linalg.lstsq(A, b, rcond=None)
    d, G = complex(sol[0]), complex(sol[1])
    r = b - A @ sol
    rms = float(np.sqrt(np.mean(np.abs(r) ** 2)))
    return d, G, rms


def fit_quality(cs, p, rms):
    """What the residual of an identification fit over these strokes means:
    (res_G, res_d, scatter).

    res_G, res_d: the residual that ONE set of four strokes (baseline + three
    probes of size p) would show for the same uncertainty of the response G
    and of the uncorrected harmonic d. For that one set both equal `rms`, so
    the limits MAX_RESIDUAL and MAX_RESIDUAL_D keep their meaning; with more
    strokes the same scatter pins both down better and the figures shrink
    accordingly (two sets: 0.58 x rms).
    scatter: the scatter of one stroke's reading as the fit itself measures
    it (rms scaled for the two numbers the fit took out of the strokes)."""
    c = np.asarray(cs, dtype=complex)
    n = len(c)
    bad = (float("inf"), float("inf"), float("inf"))
    if n < 3:
        return bad
    spread = float(np.sum(np.abs(c - c.mean()) ** 2))
    if spread <= 0:
        return bad
    scatter = rms * math.sqrt(n / (n - 2.))     # per stroke, from the fit
    var_g = 1. / spread                         # per unit scatter
    var_d = 1. / n + abs(c.mean()) ** 2 / spread
    ref_g, ref_d = 1. / (3. * p * p), 0.25      # one set of four
    return (scatter / math.sqrt(2.) * math.sqrt(var_g / ref_g),
            scatter / math.sqrt(2.) * math.sqrt(var_d / ref_d), scatter)


def um(acc_amp, freq):
    return 1000.0 * acc_amp / (2 * math.pi * freq) ** 2 if freq > 0 else 0.


class Point:
    """One speed and direction: all harmonics measured together.

    remeasure=False: never ask for the second set of identification strokes
    (see REMEASURE_MIN_UM)."""

    def __init__(self, speed, direction, harmonics, period_mm, remeasure=True):
        self.speed = float(speed)
        self.dir = direction                    # "pos" / "neg"
        self.harmonics = sorted(harmonics)
        self.period_mm = period_mm
        self.passes = []                        # [(applied {h: c}, meas)]
        self.state = {h: {"status": "pending"} for h in self.harmonics}
        self.stage = "identify"
        self.probes = probe_set(self.harmonics)
        self.allow_remeasure = bool(remeasure)
        self.remeasured = []                    # harmonics measured again

    def freq(self, h):
        return h * self.speed / self.period_mm

    # -- what to apply next -------------------------------------------------
    def next_correction(self):
        """{h: c} for the next pass, or None when done."""
        n = len(self.passes)
        if self.stage in ("identify", "remeasure"):
            # baseline, then the three probes; the second set is the same
            k = n - (4 if self.stage == "remeasure" else 0)
            if k == 0:
                return {h: 0j for h in self.harmonics}
            if 1 <= k <= 3:
                return dict(self.probes[k - 1])
            return None
        if self.stage == "verify":
            return self.applied_now()
        return None

    def remeasuring(self):
        """Harmonics whose probes disagreed and are being measured again
        (empty unless the second set of strokes is under way)."""
        return list(self.remeasured) if self.stage == "remeasure" else []

    def applied_now(self):
        """Correction per harmonic for a pass: the candidate under test, the
        accepted value, or nothing."""
        c = {}
        for h in self.harmonics:
            st = self.state[h]
            if st["status"] == "trying":
                c[h] = st["candidate"]
            elif st["status"] == "accepted":
                c[h] = st["best_c"]
            else:
                c[h] = 0j
        return c

    def add(self, applied, meas):
        """meas: {h: (a complex, noise_acc[, scatter_acc])} for this
        direction. Harmonics missing from meas (above the band) are marked
        not measured. noise_acc: the stroke's noise between the harmonics;
        scatter_acc (0.41.0): what this one reading is expected to scatter
        by (stroke_scatter)."""
        self.passes.append((applied, meas))
        if self.stage == "identify" and len(self.passes) == 4:
            self._identify()
        elif self.stage == "remeasure" and len(self.passes) == 8:
            self._identify()
        elif self.stage == "verify":
            self._judge(applied, meas)

    def _identify(self):
        """Judge every harmonic on all identification strokes so far: the
        first four, or all eight after the second set."""
        second = self.stage == "remeasure"
        total = len(self.passes)
        again = []
        for h in self.harmonics:
            rows = [(p[0][h], p[1][h]) for p in self.passes if h in p[1]]
            if len(rows) < total:
                if not second:
                    self.state[h]["status"] = "not measured"
                # second look with a stroke that could not be read: what
                # the first four said stands
                continue
            if self._fit(h, rows, first=not second):
                again.append(h)
        if again:
            # baseline and probes once more, before anything is tried
            self.remeasured = again
            self.stage = "remeasure"
            return
        self._after_identify()

    def _after_identify(self):
        trying = any(self.state[h]["status"] == "trying"
                     for h in self.harmonics)
        self.stage = "verify" if trying else "done"

    def _fit(self, h, rows, first=True):
        """Fit a = d + G c to the strokes rows = [(c, (a, noise[, scatter]))]
        of harmonic h and set its status. True when the probes disagree on a
        harmonic large enough to be measured once more."""
        st = self.state[h]
        if first:
            # whether 0.40.3 would have let the point through on these four
            # strokes (see left_out); a second look does not change it
            st["old_gates"] = False
        cs = [r[0] for r in rows]
        as_ = [r[1][0] for r in rows]
        noise = float(np.median([r[1][1] for r in rows]))
        d, G, res = identify(cs, as_)
        p = PROBE_RAD.get(h, 0.01)
        res_g, res_d, measured = fit_quality(cs, p, res)
        # the scatter the strokes are expected to show (None when the
        # readings came without that figure: then only the two limits count)
        expect = None
        if all(len(r[1]) > 2 and r[1][2] is not None for r in rows):
            expect = float(np.sqrt(np.mean([r[1][2] ** 2 for r in rows])))
        # the uncorrected stroke a kept correction has to beat: the smaller
        # one when there are two
        zero = [abs(a) for c, a in zip(cs, as_) if c == 0j]
        base = min(zero) if zero else abs(as_[0])
        for key in ("candidate", "c_rejected", "steps", "admitted_by",
                    "tried_a", "best_z", "limited", "refitted"):
            st.pop(key, None)
        st.update(d=d, G=G, residual=res_g, noise=noise, base=base,
                  best_c=0j, best_a=base, strokes=len(rows))
        if expect is not None:
            st.update(scatter=expect, fit_scatter=measured)
        # The two size gates are as in 0.40.3, on the noise between the
        # harmonics. Replayed on the 19 real motor runs and scored on the
        # verification recordings, every other noise figure and threshold
        # tried here left more vibration (development notes 0.41.0, PHASE).
        # 0.44.0: a sensor that returns a constant has noise 0 and a probe
        # response 0; that is "not measured", not a division by zero
        if not (noise > 0. and math.isfinite(noise)) or G == 0 \
                or not (math.isfinite(abs(d)) and math.isfinite(abs(G))):
            st["status"] = "below noise"
            return False
        if abs(d) < MIN_SNR * noise:
            st["status"] = "below noise"
            return False
        if abs(G) * p < MIN_PROBE_SNR * noise:
            st["status"] = "weak probe response"
            return False
        explained = (expect is not None and MAX_RESIDUAL_SCATTER
                     and measured <= MAX_RESIDUAL_SCATTER * expect)
        # beyond: what 0.40.3's two limits call a disagreement
        beyond = (res_g > MAX_RESIDUAL * abs(G) * p
                  and res_d > MAX_RESIDUAL_D * abs(d))
        if beyond and not explained:
            st["status"] = "inconsistent probes"
            if (first and self.allow_remeasure
                    and um(abs(d), self.freq(h)) >= REMEASURE_MIN_UM):
                st["first"] = {"status": st["status"],
                               "residual": res_g / (abs(G) * p or 1.)}
                return True
            return False
        # Through the residual gate. Which way decides how much the measured
        # pass has to show (IMPROVE_SCATTER): "limits" is a point 0.40.3
        # would have let through as well, "scatter" one that only the
        # scatter rule let through.
        st["admitted_by"] = "scatter" if beyond else "limits"
        c = -d / G
        if abs(c) > LIMIT_RAD.get(h, 0.06):
            st["status"] = "correction too large"
            st["c_rejected"] = c
            return False
        if first:
            st["old_gates"] = not beyond
        st["candidate"] = c
        st["status"] = "trying"
        st["steps"] = 0
        return False

    def _judge(self, applied, meas):
        more = False
        for h in self.harmonics:
            st = self.state[h]
            if st["status"] != "trying":
                continue
            if h not in meas:
                st["status"] = "not measured"
                continue
            a, noise = meas[h][0], meas[h][1]
            c = applied[h]
            if abs(a) < st["best_a"]:
                st["best_a"], st["best_c"], st["best_z"] = abs(a), c, a
            # the smallest reading with a correction applied, kept or not
            # (for the result: what was tried and what it left)
            st["tried_a"] = min(st.get("tried_a", float("inf")), abs(a))
            st["steps"] += 1
            # a kept correction must be a measured, non-zero correction that
            # beat the uncorrected stroke itself (not only the fitted d)
            # (_need_acc: IMPROVE of the harmonic or down to the noise, as
            # in 0.40.3; for a point let in by the scatter rule alone
            # IMPROVE_SCATTER of the harmonic, and the noise does not count)
            good = (st["best_c"] != 0j and st["best_a"] < st["base"]
                    and st["best_a"] <= self._need_acc(st))
            done = st["best_a"] <= max(NOISE_DONE * st["noise"],
                                       0.03 * abs(st["d"]))
            if done or st["steps"] > REFINE_STEPS:
                st["status"] = "accepted" if good else "no improvement"
                st.pop("candidate", None)
                continue
            # refine from the best so far: c_next = c_best - a_best / G
            # (a at c_best is known only if c_best is the latest)
            base_c = st["best_c"]
            base_a = a if c == base_c else None
            if base_a is None:
                st["status"] = "accepted" if good else "no improvement"
                if st.get("refitted"):      # the step after the limit was
                    st["limited"] = True    # no better: it ends there too
                st.pop("candidate", None)
                continue
            nxt = base_c - base_a / st["G"]
            limit = LIMIT_RAD.get(h, 0.06)
            if abs(nxt) > limit:
                # 0.42.0: the first estimate of the response comes from three
                # small probes and can be 15 % off; near the limit that alone
                # sends the next step over it. The passes taken since say
                # more: fit all of them together before giving up. (SecKit,
                # run 20261223-171033, stepper_y + at 10.3 mm/s: 3.6 um was
                # left at a correction of 0.080 rad; all passes together ask
                # for 0.068.)
                rows = [(q[0][h], q[1][h][0]) for q in self.passes if h in q[1]]
                d2, g2, _res = identify([r[0] for r in rows],
                                        [r[1] for r in rows])
                nxt = -d2 / g2 if g2 else nxt
                if abs(nxt) <= limit and abs(nxt - base_c) > 1e-6:
                    st["refitted"] = True
                else:
                    st["status"] = ("accepted" if good
                                    else "correction too large")
                    # stopped by the limit, not because it was good enough
                    st["limited"] = True
                    st.pop("candidate", None)
                    continue
            st["candidate"] = nxt
            more = True
        if not more:
            self.stage = "done"

    @staticmethod
    def _need_acc(st):
        """The reading (mm/s^2) a pass with the correction must get down to
        for the correction to be kept (it must also be below the uncorrected
        pass itself)."""
        if st.get("admitted_by") == "scatter":
            return IMPROVE_SCATTER * abs(st["d"])
        return max(IMPROVE * abs(st["d"]), NOISE_DONE * st["noise"])

    # -- results -------------------------------------------------------------
    def summary(self):
        out = {"speed": self.speed, "dir": self.dir, "passes": len(self.passes),
               "harmonics": {}}
        for h in self.harmonics:
            st = self.state[h]
            f = self.freq(h)
            row = {"status": st["status"], "freq": f}
            if "d" in st:
                row.update(
                    before_um=um(st["base"], f),
                    after_um=um(st["best_a"], f) if st["status"] == "accepted"
                    else um(st["base"], f),
                    noise_um=um(st["noise"], f),
                    response=[abs(st["G"]), math.degrees(cmath.phase(st["G"]))],
                    residual=st["residual"] / (abs(st["G"]) * PROBE_RAD.get(h, .01)
                                               or 1.))
                # 0.41.0: identification strokes the figures rest on (4, or
                # 8 after the second set), and whether this harmonic was the
                # reason for the second set (with what the first four said)
                if "strokes" in st:
                    row["strokes"] = st["strokes"]
                if "scatter" in st:
                    # expected scatter of one stroke's reading, and what
                    # the fit measured (both as displacement)
                    row["scatter_um"] = um(st["scatter"], f)
                    row["fit_scatter_um"] = um(st["fit_scatter"], f)
                if h in self.remeasured and "first" in st:
                    if st.get("strokes", 4) > 4:
                        row["remeasured"] = True
                        row["first_residual"] = st["first"]["residual"]
                    else:
                        # the second set was run but a pass of it could not
                        # be read: judged on the first four, as it stood
                        row["second_unread"] = True
                # 0.41.0: how the point came through the residual gate
                # ("limits": as in 0.40.3; "scatter": only the scatter rule
                # let it in), the share of the harmonic a measured pass had
                # to get down to for the correction to be kept, and the
                # smallest reading taken with a correction applied
                if "admitted_by" in st:
                    row["admitted_by"] = st["admitted_by"]
                    row["need"] = need_share(st["admitted_by"])
                    row["need_um"] = um(self._need_acc(st), f)
                if "tried_a" in st:
                    row["tried_um"] = um(st["tried_a"], f)
                if st["status"] == "accepted":
                    # whether 0.40.3's gates pass on the first four strokes
                    # (left_out). For a point only 0.41.0's rules let in,
                    # its reading with the kept correction as a complex
                    # number in um, from which keep_neighbours() works out
                    # what another correction would leave here
                    row["old_gates"] = bool(st.get("old_gates"))
                    if st.get("limited"):
                        row["limited"] = True
                    if st.get("refitted"):
                        row["refitted"] = True
                    z = st.get("best_z")
                    if z is not None and (not row["old_gates"]
                                          or row.get("limited")):
                        row["own_vec_um"] = [um(z.real, f), um(z.imag, f)]
            if st["status"] == "accepted":
                row["c"] = to_table(st["best_c"])
                row["c_mag_rad"] = abs(st["best_c"])
                row["c_pha_deg"] = math.degrees(cmath.phase(st["best_c"]))
            out["harmonics"][str(h)] = row
        return out


WEAK = ("below noise", "weak probe response", "not measured")


# Harmonics stored as ONE value per direction instead of one per speed.
#
# The 1st harmonic comes from a DC offset between the two coil currents, which
# does not depend on speed, and it is small (about 1 um), so each speed's own
# measurement of it is poor. Four verification recordings from two printers
# (2026-12-19, ADXL345 and Beacon on each) were replayed against both ways of
# building the table: one value per direction left 0.41 um RMS of 1st
# harmonic, the per-speed table 0.62 um, no correction 1.06 um, and the single
# value was as good or better on each of the four. The same replay for the
# 2nd and 4th harmonic favours the per-speed table by a wide margin (their
# correction really changes with speed), so those stay as measured.
CONSTANT_HARMONICS = (1,)
#
# 0.21.0 to 0.21.2 kept the per-speed table for a motor whose readings "agree
# on no single value" (the one value predicted no gain at the measured
# points). That was wrong twice over. The first printer run with it (a Kalico printer,
# 2026-12-19 23:26) refused the single value for X forward, where two of seven
# readings pointed the other way (12.4 mrad at -177 deg, 9.2 at 62 deg; the
# other five 4-6 mrad near -55 deg), and fell back to the table, which held
# the 12.4 mrad reading below 28.8 mm/s and tripled the 1st harmonic there
# (0.99 to 2.67 um at 24 mm/s). The median of the seven, 4.2 mrad at -54 deg,
# is what the verification says was right (ideal 5.2-5.7 mrad at -57..-64
# deg) and would have left 0.30 um. Readings that disagree are the case the
# median is for; the per-speed table is the worst answer to them. There is
# no fallback now.
#
# The version whose table rules are today's: the readings of a calibration made
# by an older version give the same table in every version from this one on
# (build_series, constant_value, robust_centre, build_profile; left_out,
# new in 0.41.0, finds nothing in a result from before 0.41.0). 0.21.0 brought the one
# value for the 1st harmonic and 0.21.3 took its fallback out; nothing in the
# table building changed after that (docs/release-notes.md; checked on the 19
# stored motor calibrations: rebuilding changes the 1st harmonic of 14 of the
# 15 tables built by 0.5.0 to 0.21.2, and none of the four built by 0.32.0;
# no stored calibration lies between). A verification names MOTIONCAL_PHASE ACTION=REBUILD only for a
# table built before this version: for a later one the command would change
# nothing but the version stamp. CHANGE THIS when the table rules change
# (tests/test_phase_tighten_041.py holds a table that must then change too).
TABLE_RULES_SINCE = "0.21.3"


def robust_centre(values, rounds=60):
    """Geometric median of complex numbers (Weiszfeld): the point with the
    least summed distance to all of them. One wild value barely moves it."""
    z = np.asarray(list(values), dtype=complex)
    if len(z) == 0:
        return 0j
    m = complex(z.mean())
    for _ in range(rounds):
        w = 1. / np.maximum(np.abs(z - m), 1e-12)
        nxt = complex((w * z).sum() / w.sum())
        if abs(nxt - m) < 1e-12:
            break
        m = nxt
    return m


# -- a newly admitted point between two good neighbours (0.41.0) ----------------
#
# 0.41.0 lets in points that 0.40.3 called "inconsistent probes": by the
# scatter rule (MAX_RESIDUAL_SCATTER) or after a second set of strokes. Where
# such a point lies between two speeds 0.40.3 would have accepted, 0.40.3's
# table was not empty there: it held the value interpolated between the two,
# and that is good. Scored on the verification recordings of the 19 real motor
# runs it leaves 7 % of the harmonic in the median, and 28 of the 35 newly
# admitted points that can be scored would have left more (most of them by
# under 0.1 um). The point's own check does not see this: it compares the
# correction with no correction. So for a harmonic stored per speed the owner's
# rule is: the filled-in value stays whenever both neighbours are good, and a
# newly admitted point is used only where 0.40.3 had nothing to fill in with
# (below its lowest or above its highest accepted speed).
# development notes 0.41.0, PHASE3 has the numbers.
#
# The choice needs the speeds above as well, so it cannot be made while a point
# is measured. It is made from the finished rows of Point.summary() by
# _accepted(), which everything that describes or builds a table goes through
# (build_series, constant_value, interval_checks), so a table rebuilt from a
# stored result comes out the same; keep_neighbours() writes it into the rows.
# A row from before 0.41.0 has none of the fields: every accepted point counts
# as one of 0.40.3's and the table is the one it always was.
KEPT = "neighbours' value kept"     # status of a point that was left out so


def new_point(row):
    """True for a point (a harmonic's row of Point.summary()) that only the
    rules of 0.41.0 let in. 0.42.0: or one whose correction was still being
    improved when it met the limit (LIMIT_RAD). left_out() then takes the
    better of its own value and the one filled in from its neighbours."""
    return bool(row.get("limited")) or _new_rules(row)


def _new_rules(row):
    if "old_gates" in row:
        return not row["old_gates"]
    return row.get("admitted_by") == "scatter" or bool(row.get("remeasured"))


def _passed(points, h):
    """(speed, row) of every point whose correction was measured and passed,
    by speed, whether or not the table uses it."""
    out = []
    for p in sorted(points, key=lambda p: p["speed"]):
        r = p["harmonics"].get(str(h), {})
        if r.get("status") in ("accepted", KEPT):
            out.append((p["speed"], r))
    return out


def left_out(points, h):
    """The speeds whose own correction passed but stays out of the table of
    harmonic h: points only 0.41.0's rules let in, with a point 0.40.3 would
    have accepted somewhere below and somewhere above. However many such
    points follow each other, the table runs straight across them, as
    0.40.3's did. A harmonic stored as one value has no neighbours to fill in
    from: there every accepted point is one reading for the median.
    0.42.0: a point that met the limit and would have passed 0.40.3's rules
    stays out only when the filled-in value leaves less there than its own."""
    if int(h) in CONSTANT_HARMONICS:
        return set()
    passed = _passed(points, h)
    good = [v for v, r in passed if not new_point(r)]
    if len(good) < 2:
        return set()
    out = set()
    for v, r in passed:
        if not new_point(r) or not good[0] < v < good[-1]:
            continue
        if not _new_rules(r):
            use = [q for q in passed if not new_point(q[1])]
            c = [float(np.interp(v, [q[0] for q in use],
                                 [q[1]["c"][i] for q in use])) for i in (0, 1)]
            own = r.get("own_after_um", r.get("after_um"))
            if own is not None and _left_with(r, from_table(*c)) >= own:
                continue
        out.add(v)
    return out


def _accepted(points, h):
    """(all rows by speed, [(speed, correction, row)] of the points the table
    of harmonic h is built from)."""
    rows = sorted(points, key=lambda p: p["speed"])
    skip = left_out(points, h)
    return rows, [(v, from_table(*r["c"]), r) for v, r in _passed(points, h)
                  if v not in skip]


def _left_with(row, c_new):
    """What the correction c_new would leave (um) at a point whose own
    correction was measured: its reading with that one, moved along its
    response. Worked out, not measured."""
    f = row.get("freq") or 0.
    g, deg = (list(row.get("response") or []) + [0., 0.])[:2]
    G = um(g, f) * cmath.exp(1j * math.radians(deg))
    step = G * (c_new - from_table(*row["c"]))
    if row.get("own_vec_um"):
        return abs(complex(*row["own_vec_um"]) + step)
    # only the size of that reading is known
    return math.hypot(row.get("own_after_um") or 0., abs(step))


def keep_neighbours(points_by_dir, harmonics):
    """Write into the rows of Point.summary() which points are left out of
    the table (left_out), once every speed of the motor is done:

    status        KEPT instead of "accepted"
    own_after_um  what was measured with the point's own correction ("c")
    table_c       [re, im] the table holds at that speed instead
    after_um      what that leaves, worked out from the point's own readings

    Returns [{"speed", "dir", "h", "before_um", "own_after_um", "after_um"}],
    slowest first. Doing it again changes nothing."""
    out = []
    for d in tables.DIRS:
        for h in harmonics:
            pts = points_by_dir.get(d, [])
            skip = left_out(pts, h)
            passed = _passed(pts, h)
            for v, r in passed:
                if r["status"] == KEPT:
                    r["status"] = "accepted"
                    r["after_um"] = r.pop("own_after_um", r.get("after_um"))
                    r.pop("table_c", None)
            if not skip:
                continue
            use = [(v, r["c"]) for v, r in passed if v not in skip]
            vs = [u[0] for u in use]
            for v, r in passed:
                if v not in skip:
                    continue
                tc = [float(np.interp(v, vs, [u[1][i] for u in use]))
                      for i in (0, 1)]
                r["own_after_um"] = r.get("after_um")
                r["after_um"] = _left_with(r, from_table(*tc))
                r["table_c"] = tc
                r["status"] = KEPT
                out.append({"speed": v, "dir": d, "h": int(h),
                            "before_um": r.get("before_um"),
                            "own_after_um": r["own_after_um"],
                            "after_um": r["after_um"]})
    return sorted(out, key=lambda x: (x["speed"], x["dir"], x["h"]))


def outcome(rows):
    """(corrected with their own value, left to the neighbours' value) of a
    list of points with a "status"."""
    st = [x.get("status") for x in rows]
    return st.count("accepted"), st.count(KEPT)


def constant_value(points, h):
    """(c, n, left, none) for a one-value table of harmonic h, or None when
    no point was accepted. left / none: displacement (um RMS over the accepted
    points) the measurements predict with the single value and with no
    correction, from each point's own response: a = G (c - c_point). They are
    for the report; readings taken near a resonance carry a large response
    and a doubtful value, so these figures are a rough guide only."""
    _, acc = _accepted(points, h)
    if not acc:
        return None
    c = robust_centre([a[1] for a in acc])
    left = none = 0.
    for v, ci, r in acc:
        g = (r.get("response") or [0.])[0]
        f = r.get("freq") or 0.
        left += um(g * abs(c - ci), f) ** 2
        none += um(g * abs(ci), f) ** 2
    return (c, len(acc), math.sqrt(left / len(acc)),
            math.sqrt(none / len(acc)))


def build_series(points, h, constant=None):
    """Table points [[v, re, im], ...] for one direction and harmonic, from
    Point.summary() rows sorted by speed.

    constant (a complex correction): the one value is used at every speed up
    to the highest accepted one.

    Otherwise:
    * one point per accepted speed, linear in between; a point only 0.41.0's
      rules let in is left out where 0.40.3's table had a value to fill in
      with (left_out);
    * below the lowest accepted speed the value is held when every slower
      speed was unmeasurable (weak), else it ramps in from zero at the
      highest slower speed that failed for another reason.

    Either way, above the highest accepted speed it tapers to zero at the
    next measured speed, if there is one."""
    rows, accd = _accepted(points, h)
    acc = [(v, to_table(c)) for v, c, _ in accd]
    if not acc:
        return []
    lo, hi = acc[0][0], acc[-1][0]
    above = [p["speed"] for p in rows if p["speed"] > hi]
    if constant is not None:
        re, im = to_table(constant)
        out = [[lo, re, im]] + ([[hi, re, im]] if hi > lo else [])
    else:
        out = [[v, c[0], c[1]] for v, c in acc]
        below = [p for p in rows if p["speed"] < lo]
        failed = [p["speed"] for p in below
                  if p["harmonics"].get(str(h), {}).get("status") not in WEAK]
        if failed:
            out.insert(0, [max(failed), 0.0, 0.0])
    if above:
        out.append([min(above), 0.0, 0.0])
    return out


# Expected-error rule of the interval check (0.41.0), in um. Between two
# neighbouring accepted speeds the table interpolates. If the correction
# really wanted halfway is nearer to one end than to the middle, the table
# is off there by up to half the change across the interval, and that leaves
# about (response x half the change) of the harmonic. On the 19 real motor
# runs the verification strokes that lie inside such intervals were left
# with: bound under 0.25 um, median 0.05 um (402 cells); 0.5 to 1 um, median
# 0.19 um, largest 1.8 um (33 cells); 1 um and more, median 0.68 um (3
# cells). The largest things the tables left out of sample (0.8 to 1.8 um of
# the 2nd harmonic at 14.5 mm/s on one printer) sit in intervals the turn
# and size rules do not flag (turn under 10 deg, size under x1.3). 1 um is
# MotionCal's own choice from those figures: 13 intervals on the 19 runs.
GAP_ERR_UM = 1.0


def interval_checks(points, h):
    """Neighbouring accepted speeds whose correction changes too fast to
    trust the interpolation in between (reported, with a midpoint speed):
    it turns or changes size too much, or (0.41.0) the change is large
    enough to leave GAP_ERR_UM or more halfway ("expected_um", given for
    every flagged interval; "why" names the rules that fired)."""
    # the points the table is built from: a point left out between two others
    # does not hide how far apart those are
    _, acc = _accepted(points, h)
    out = []
    for (v0, c0, r0), (v1, c1, r1) in zip(acc, acc[1:]):
        turn = abs(math.degrees(cmath.phase(c1 / c0))) if c0 and c1 else 0.
        size = max(abs(c0), abs(c1)) / max(min(abs(c0), abs(c1)), 1e-12)
        stake = max(r0.get("before_um", 0.), r1.get("before_um", 0.))
        mid = math.sqrt(v0 * v1)
        g = max((r0.get("response") or [0.])[0], (r1.get("response") or [0.])[0])
        f0 = r0.get("freq") or 0.
        err = um(g * abs(c1 - c0) / 2., f0 / v0 * mid) if v0 > 0 else 0.
        why = []
        if stake >= 0.2 and turn > GAP_TURN_DEG.get(h, 75.):
            why.append("turn")
        if stake >= 0.2 and size > GAP_SIZE.get(h, 2.5):
            why.append("size")
        if err >= GAP_ERR_UM:
            why.append("expected error")
        if why:
            out.append({"h": h, "from": v0, "to": v1,
                        "turn_deg": round(turn, 1), "size_ratio": round(size, 2),
                        "expected_um": round(err, 2), "why": why,
                        "suggest": round(mid, 1)})
    return out


def build_profile(stepper, period_mm, harmonics, points_by_dir,
                  fingerprint=None, source=None, meta=None):
    series = {d: {} for d in tables.DIRS}
    single = {}
    for d in tables.DIRS:
        for h in harmonics:
            pts = points_by_dir.get(d, [])
            const = constant_value(pts, h) if h in CONSTANT_HARMONICS else None
            s = build_series(pts, h, constant=const[0] if const else None)
            if s:
                series[d][h] = s
                if const:
                    single.setdefault(d, {})[str(h)] = {
                        "mrad": round(1000. * abs(const[0]), 2),
                        "deg": round(math.degrees(cmath.phase(const[0])), 1),
                        "points": const[1],
                        "predicted_um": round(const[2], 3),
                        "uncorrected_um": round(const[3], 3)}
    used = sorted({h for d in tables.DIRS for h in series[d]})
    if not used:
        return None
    meta = dict(meta or {})
    if single:
        meta["single_value"] = single
    return tables.MotorProfile(stepper, used, period_mm, series,
                               fingerprint=fingerprint, source=source,
                               meta=meta)


def single_value_harmonics(profile_dict, d):
    """Harmonics stored as one value in direction d of a profile dict."""
    sv = ((profile_dict or {}).get("meta") or {}).get("single_value") or {}
    return {int(h) for h in sv.get(d, {})}


def expected_reduction(points):
    """Per harmonic RSS over speeds of before/after (um), from the run. At
    a point left to its neighbours' value (keep_neighbours) "after" is what
    the table's value leaves there."""
    out = {}
    for p in points:
        for h, r in p["harmonics"].items():
            if "before_um" not in r:
                continue
            o = out.setdefault(h, [0., 0., 0])
            o[0] += r["before_um"] ** 2
            o[1] += r["after_um"] ** 2
            o[2] += 1
    return {h: {"before_um": math.sqrt(b / n), "after_um": math.sqrt(a / n),
                "change": (math.sqrt(a / b) - 1.) if b else None}
            for h, (b, a, n) in out.items() if n}


def remeasured_points(points_by_dir):
    """The points that were measured twice, from Point.summary() rows:
    [{"speed", "dir", "h", "before_um", "first_residual", "residual",
    "status"}], slowest first."""
    out = []
    for d in tables.DIRS:
        for p in points_by_dir.get(d, []):
            for h, r in sorted(p["harmonics"].items(), key=lambda kv: int(kv[0])):
                if r.get("remeasured"):
                    out.append({"speed": p["speed"], "dir": d, "h": int(h),
                                "before_um": r.get("before_um"),
                                "first_residual": r.get("first_residual"),
                                "residual": r.get("residual"),
                                "status": r["status"]})
    return sorted(out, key=lambda x: (x["speed"], x["dir"], x["h"]))


def scatter_points(points_by_dir):
    """The points that came through the residual gate by the scatter rule
    alone (see IMPROVE_SCATTER), from Point.summary() rows: [{"speed", "dir",
    "h", "before_um", "tried_um", "need_um", "status"}], slowest first.
    tried_um: the smallest reading with a correction applied (None when no
    correction was tried); need_um: what it had to get down to."""
    out = []
    for d in tables.DIRS:
        for p in points_by_dir.get(d, []):
            for h, r in sorted(p["harmonics"].items(), key=lambda kv: int(kv[0])):
                if r.get("admitted_by") == "scatter":
                    out.append({"speed": p["speed"], "dir": d, "h": int(h),
                                "before_um": r.get("before_um"),
                                "tried_um": r.get("tried_um"),
                                "need_um": r.get("need_um"),
                                "status": r["status"]})
    return sorted(out, key=lambda x: (x["speed"], x["dir"], x["h"]))


def tried_note(row):
    """For a point whose correction was tried and not kept: what the best
    pass with a correction read and what it had to reach ("" otherwise, and
    for rows from before 0.41.0, which lack the figures)."""
    if (row.get("status") != "no improvement" or row.get("tried_um") is None
            or row.get("need_um") is None):
        return ""
    return "%.2f um with the correction, needed %.2f or less%s" % (
        row["tried_um"], row["need_um"],
        " (half: let in by the scatter rule)"
        if row.get("admitted_by") == "scatter" else "")


def default_speeds(period_mm, n=14, f_lo=12.5, f_hi=350.):
    """Motor speeds (mm/s) evenly spaced on a log axis of electrical
    frequency f_lo..f_hi Hz."""
    r = (f_hi / f_lo) ** (1. / (n - 1))
    return [round(period_mm * f_lo * r ** i, 1) for i in range(n)]


def extend_speeds(speeds, top):
    """`speeds` continued upward, on the spacing of its last two entries, to
    the motor speed `top` (mm/s). The standard list ends at 350 Hz of
    electrical frequency, where the 4th harmonic leaves the sensor's range;
    the added speeds correct the harmonics that can still be measured
    there (the others are marked "not measured")."""
    out = list(speeds)
    if len(out) < 2 or top <= out[-1] * 1.02:
        return out
    r = out[-1] / out[-2]
    v = out[-1] * r
    while round(v, 1) <= top:
        out.append(round(v, 1))
        v *= r
    if top > out[-1] * 1.08:
        out.append(math.floor(top * 10.) / 10.)    # never above the top
    return out


# -- rebuilding a table from a stored calibration ---------------------------------
def calibration_run_of(profile):
    """Run id of the calibration a table came from, or None."""
    src = (getattr(profile, "source", None) or "").split()
    return src[-1] if len(src) >= 3 and src[:2] == ["MotionCal",
                                                    "calibration"] else None


def rebuild(profile, result):
    """A new table for the motor of `profile` from the stored result of the
    calibration that made it (results[stepper] of that run's phase.json),
    built by the rules of this version. No motion, no measurement: the
    readings are the ones already taken. Driver settings, source and sensor
    are carried over."""
    meta = dict(getattr(profile, "meta", None) or {})
    meta.pop("single_value", None)
    if result.get("chip"):
        meta.setdefault("chip", result["chip"])
    meta["rebuilt"] = True
    try:                                    # which version's rules built it
        from .. import __version__
        meta["built_by"] = __version__
    except Exception:
        meta.pop("built_by", None)
    return build_profile(profile.stepper, result["period_mm"],
                         result["harmonics"], result["points"],
                         fingerprint=profile.fingerprint,
                         source=profile.source, meta=meta)
