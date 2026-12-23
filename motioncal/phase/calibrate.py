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


def um(acc_amp, freq):
    return 1000.0 * acc_amp / (2 * math.pi * freq) ** 2 if freq > 0 else 0.


class Point:
    """One speed and direction: all harmonics measured together."""

    def __init__(self, speed, direction, harmonics, period_mm):
        self.speed = float(speed)
        self.dir = direction                    # "pos" / "neg"
        self.harmonics = sorted(harmonics)
        self.period_mm = period_mm
        self.passes = []                        # [(applied {h: c}, meas)]
        self.state = {h: {"status": "pending"} for h in self.harmonics}
        self.stage = "identify"
        self.probes = probe_set(self.harmonics)

    def freq(self, h):
        return h * self.speed / self.period_mm

    # -- what to apply next -------------------------------------------------
    def next_correction(self):
        """{h: c} for the next pass, or None when done."""
        n = len(self.passes)
        if self.stage == "identify":
            if n == 0:
                return {h: 0j for h in self.harmonics}
            if n <= 3:
                return dict(self.probes[n - 1])
            return None
        if self.stage == "verify":
            return self.applied_now()
        return None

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
        """meas: {h: (a complex, noise_acc)} for this direction. Harmonics
        missing from meas (above the band) are marked not measured."""
        self.passes.append((applied, meas))
        if self.stage == "identify" and len(self.passes) == 4:
            self._identify()
        elif self.stage == "verify":
            self._judge(applied, meas)

    def _identify(self):
        any_refine = False
        for h in self.harmonics:
            st = self.state[h]
            rows = [(p[0][h], p[1][h]) for p in self.passes if h in p[1]]
            if len(rows) < 4:
                st["status"] = "not measured"
                continue
            cs = [r[0] for r in rows]
            as_ = [r[1][0] for r in rows]
            noise = float(np.median([r[1][1] for r in rows]))
            d, G, res = identify(cs, as_)
            p = PROBE_RAD.get(h, 0.01)
            st.update(d=d, G=G, residual=res, noise=noise, base=abs(as_[0]),
                      best_c=0j, best_a=abs(as_[0]))
            if abs(d) < MIN_SNR * noise:
                st["status"] = "below noise"
                continue
            if abs(G) * p < MIN_PROBE_SNR * noise:
                st["status"] = "weak probe response"
                continue
            if res > max(MAX_RESIDUAL * abs(G) * p, MAX_RESIDUAL_D * abs(d)):
                st["status"] = "inconsistent probes"
                continue
            c = -d / G
            if abs(c) > LIMIT_RAD.get(h, 0.06):
                st["status"] = "correction too large"
                st["c_rejected"] = c
                continue
            st["candidate"] = c
            st["status"] = "trying"
            st["steps"] = 0
            any_refine = True
        self.stage = "verify" if any_refine else "done"

    def _judge(self, applied, meas):
        more = False
        for h in self.harmonics:
            st = self.state[h]
            if st["status"] != "trying":
                continue
            if h not in meas:
                st["status"] = "not measured"
                continue
            a, noise = meas[h]
            c = applied[h]
            if abs(a) < st["best_a"]:
                st["best_a"], st["best_c"] = abs(a), c
            st["steps"] += 1
            # a kept correction must be a measured, non-zero correction that
            # beat the uncorrected stroke itself (not only the fitted d)
            good = (st["best_c"] != 0j and st["best_a"] < st["base"] and
                    (st["best_a"] <= IMPROVE * abs(st["d"])
                     or st["best_a"] <= NOISE_DONE * st["noise"]))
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
                st.pop("candidate", None)
                continue
            nxt = base_c - base_a / st["G"]
            if abs(nxt) > LIMIT_RAD.get(h, 0.06):
                st["status"] = "accepted" if good else "correction too large"
                st.pop("candidate", None)
                continue
            st["candidate"] = nxt
            more = True
        if not more:
            self.stage = "done"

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


def _accepted(points, h):
    rows = sorted(points, key=lambda p: p["speed"])
    return rows, [(p["speed"], from_table(*p["harmonics"][str(h)]["c"]),
                   p["harmonics"][str(h)]) for p in rows
                  if p["harmonics"].get(str(h), {}).get("status") == "accepted"]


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
    * one point per accepted speed, linear in between;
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


def interval_checks(points, h):
    """Neighbouring accepted speeds whose correction changes too fast to
    trust the interpolation in between (reported, with a midpoint speed)."""
    rows = sorted(points, key=lambda p: p["speed"])
    acc = [(p["speed"], from_table(*p["harmonics"][str(h)]["c"]),
            p["harmonics"][str(h)]) for p in rows
           if p["harmonics"].get(str(h), {}).get("status") == "accepted"]
    out = []
    for (v0, c0, r0), (v1, c1, r1) in zip(acc, acc[1:]):
        turn = abs(math.degrees(cmath.phase(c1 / c0))) if c0 and c1 else 0.
        size = max(abs(c0), abs(c1)) / max(min(abs(c0), abs(c1)), 1e-12)
        stake = max(r0.get("before_um", 0.), r1.get("before_um", 0.))
        if stake < 0.2:
            continue
        if turn > GAP_TURN_DEG.get(h, 75.) or size > GAP_SIZE.get(h, 2.5):
            out.append({"h": h, "from": v0, "to": v1,
                        "turn_deg": round(turn, 1), "size_ratio": round(size, 2),
                        "suggest": round(math.sqrt(v0 * v1), 1)})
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
    """Per harmonic RSS over speeds of before/after (um), from the run."""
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
    return build_profile(profile.stepper, result["period_mm"],
                         result["harmonics"], result["points"],
                         fingerprint=profile.fingerprint,
                         source=profile.source, meta=meta)
