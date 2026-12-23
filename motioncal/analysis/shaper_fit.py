"""Input shaper analysis, Wobblescope standard (docs/behaviour-spec.md, B2).

The PSD, the per-shaper frequency scan, the vibration/smoothing numbers and
the selection rule are Klipper's own: they are taken from the shaper_calibrate
module of the Klipper/Kalico that is installed, so the result is what
SHAPER_CALIBRATE would give on the same data. Around that MotionCal does what
Wobblescope documents as its differences:

* the shaper search runs to the end of the swept range when that is above
  150 Hz, with a warning when the pick lands on the highest frequency tried;
* the damping ratio is read from the half-height (-50 %) width of the main
  peak, stopping where the spectrum rises again by >= 10 % of the peak toward
  a neighbour; it sets the shapers' design damping;
* shapers that are not valid at that damping (3hump_ei > 0.2, 2hump_ei > 0.3)
  are listed with a warning and left out;
* peaks are marked at 5 % of the maximum and called significant at 12 %.

MotionCal adds its own profile picks from the same fitted curves (balanced
leans to less corner rounding), and the current printer.cfg shaper scored on
the same data, so a report can show current against recommended.
"""

import contextlib
import hashlib
import importlib.util
import inspect
import os
import sys

import numpy as np

from .. import shaper_pick

PEAK_MARK = 0.05
PEAK_SIGNIFICANT = 0.12
DAMPING_VALID = {"3hump_ei": 0.2, "2hump_ei": 0.3}
WOBBLE_SHAPERS = ("zv", "mzv", "ei", "2hump_ei", "3hump_ei")
PROFILE_WEIGHTS = {"quality": 0.02, "balanced": 0.06, "performance": 0.15}


class CompatError(Exception):
    """The installed Klipper's shaper code has a shape MotionCal does not know."""


_MISSING = object()
CACHE_CURVES = 400          # response curves kept on disk (about 3 MB)
CACHE_SCALARS = 40000       # max_accel / smoothing values kept on disk


def _key(o):
    """A hashable key for numbers, arrays and nested sequences. TypeError
    for anything else: such a call is then simply not reused."""
    if isinstance(o, np.ndarray):
        a = np.ascontiguousarray(o)
        return ("nd", a.shape, a.dtype.str, hashlib.sha1(a.tobytes()).hexdigest())
    if isinstance(o, (list, tuple)):
        return tuple(_key(x) for x in o)
    if isinstance(o, (bool, int, str, type(None))):
        return o
    if isinstance(o, (float, np.floating)):
        return round(float(o), 12)
    if isinstance(o, np.integer):
        return int(o)
    raise TypeError(type(o).__name__)


def _digest(name, key):
    return hashlib.sha1(repr((name, key)).encode()).hexdigest()


class FitCache:
    """Results that depend only on a shaper and on the installed fitting
    code, kept between analyses: one file per version of that code (the
    file name carries a hash of shaper_calibrate.py and shaper_defs.py, so
    updating Klipper or Kalico starts a fresh one). Losing the file only
    costs time."""

    def __init__(self, cache_dir, code_id):
        self.path = (os.path.join(cache_dir, "fit_%s.npz" % code_id[:16])
                     if cache_dir else None)
        self.curves, self.scalars, self.dirty = {}, {}, False
        if self.path and os.path.exists(self.path):
            try:
                with np.load(self.path, allow_pickle=False) as z:
                    self.scalars = dict(zip(z["sk"].tolist(), z["sv"].tolist()))
                    for i, k in enumerate(z["ck"].tolist()):
                        self.curves[k] = z["c%d" % i]
            except Exception:
                self.curves, self.scalars = {}, {}

    def get(self, d, is_curve):
        store = self.curves if is_curve else self.scalars
        if d not in store:
            return _MISSING
        v = store.pop(d)            # move to the end: most recently used
        store[d] = v
        return np.array(v) if is_curve else v

    def put(self, d, v):
        if isinstance(v, np.ndarray) and v.ndim == 1 and v.dtype.kind == "f":
            self.curves[d] = np.array(v)
        elif isinstance(v, (float, int, np.floating, np.integer)) \
                and not isinstance(v, bool):
            self.scalars[d] = float(v)
        else:
            return
        self.dirty = True

    def save(self):
        if not (self.path and self.dirty):
            return
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            ck = list(self.curves)[-CACHE_CURVES:]
            sk = list(self.scalars)[-CACHE_SCALARS:]
            arrays = {"c%d" % i: self.curves[k] for i, k in enumerate(ck)}
            tmp = self.path + ".tmp.npz"
            np.savez(tmp, ck=np.array(ck, dtype="U40"), sk=np.array(sk, dtype="U40"),
                     sv=np.array([self.scalars[k] for k in sk], float), **arrays)
            os.replace(tmp, self.path)
            self.dirty = False
        except Exception:
            pass


def _max_accel_memo(cache):
    """find_max_accel(shaper, scv[, smoothing function]): the function is
    told apart by its name, the rest by value."""
    def make(name, f):
        def g(s, scv, *rest, **kw):
            try:
                d = _digest(name, (_key(s), _key(scv), tuple(
                    getattr(r, "__name__", None) or _key(r) for r in rest),
                    _key(sorted(kw.items()))))
            except TypeError:
                return f(s, scv, *rest, **kw)
            v = cache.get(d, False)
            if v is _MISSING:
                v = f(s, scv, *rest, **kw)
                cache.put(d, v)
            return v
        return g
    return make


class KlipperFit:
    """Klipper's shaper_calibrate / shaper_defs, loaded from a checkout.

    The numbers always come from the installed code. Its interface is not the
    same everywhere, so the calls go through here:

    * mainline Klipper: calc_freq_response(name, data); fit_shaper(name, ...)
      returns the pick followed by the result at every frequency tried;
      results carry their frequency bins; shaper_defs has get_shaper_cfg()
      and init_shaper().
    * Kalico: calc_freq_response(data); fit_shaper(config object, ...) returns
      the pick only; results carry no bins; shaper_defs has only the lists.
    * Kalico bleeding edge adds smooth shapers (INPUT_SMOOTHERS), and
      fit_shaper takes the estimate and smoothing functions to use.

    Which one is installed is read off the functions themselves, not off a
    name or version."""

    def __init__(self, klipper_path):
        extras = os.path.join(os.path.expanduser(klipper_path), "klippy",
                              "extras")
        klippy = os.path.dirname(extras)
        if not os.path.exists(os.path.join(extras, "shaper_calibrate.py")):
            raise FileNotFoundError("shaper_calibrate.py not found in %s" % extras)
        if klippy not in sys.path:
            sys.path.insert(0, klippy)
        self.defs = self._load(extras, "shaper_defs")
        self.cal_mod = self._load(extras, "shaper_calibrate")
        # Kalico's smooth-shaper maths calls numpy.trapz, which NumPy 2.4
        # dropped in favour of the identical numpy.trapezoid. Give the old
        # name back where it is missing so a newer NumPy does not stop the fit.
        if not hasattr(np, "trapz") and hasattr(np, "trapezoid"):
            np.trapz = np.trapezoid
        self.cal = self.cal_mod.ShaperCalibrate(None)
        # run Klipper's fits in this process (we are already in a background
        # process; Klipper's helper would fork through the printer's reactor)
        self.cal.background_process_exec = lambda method, args: method(*args)
        self._fit_params = list(inspect.signature(
            self.cal.fit_shaper).parameters)
        self._psd_named = len(inspect.signature(
            self.cal.calc_freq_response).parameters) >= 2
        # mainline: fit_shaper(shaper_name, ...) -> [pick] + all results
        self.by_cfg = "shaper_name" not in self._fit_params
        self.shapers = {c.name: c for c in getattr(self.defs, "INPUT_SHAPERS", [])}
        self.smoothers = {c.name: c for c in
                          getattr(self.defs, "INPUT_SMOOTHERS", [])}

    @staticmethod
    def _load(extras, name):
        key = "extras." + name
        if key in sys.modules:
            return sys.modules[key]
        spec = importlib.util.spec_from_file_location(
            key, os.path.join(extras, name + ".py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
        return mod

    # -- what is installed -------------------------------------------------
    def flavour(self):
        if not self.by_cfg:
            return "klipper"
        return "kalico-smooth" if self.smoothers else "kalico"

    def is_smoother(self, name):
        return name in self.smoothers

    def cfg(self, name):
        get = getattr(self.defs, "get_shaper_cfg", None)
        if get is not None:               # mainline (also reads "mzv(n=3)")
            c = get(name)
            if c is not None:
                return c
        return self.shapers.get(name) or self.smoothers.get(name)

    def has(self, name):
        return self.cfg(name) is not None

    def default_shapers(self):
        """The types to fit: Wobblescope's five where they exist, and the
        smooth shapers when the installed code has them."""
        return [s for s in WOBBLE_SHAPERS if self.has(s)] + list(self.smoothers)

    # -- many fits of the same shapers --------------------------------------
    def code_id(self):
        h = hashlib.sha1()
        for mod in (self.cal_mod, self.defs):
            try:
                with open(mod.__file__, "rb") as f:
                    h.update(f.read())
            except Exception:
                h.update(repr(id(mod)).encode())
        return h.hexdigest()

    @contextlib.contextmanager
    def reuse(self, cache_dir=None):
        """While inside, results that depend only on the shaper and not on
        the measurement are computed once and reused: the shaper's response
        curve, its smoothing and its max_accel. Every fit used to recompute
        them, for each sensor, each axis and each bed-map point; with
        Kalico's smooth shapers that is most of the analysis time (minutes
        on a Pi). With cache_dir they are also kept between analyses (see
        FitCache). The values are the installed code's own, unchanged: only
        calls with identical inputs are answered from the store."""
        cache = FitCache(cache_dir, self.code_id())
        saved = []

        def patch(obj, name, make):
            f = getattr(obj, name, None)
            if f is None or not callable(f):
                return
            saved.append((obj, name, vars(obj).get(name, _MISSING)))
            setattr(obj, name, make(name, f))

        def memo(skip=0, only_args=None, curve=False):
            def make(name, f):
                def g(*args, **kw):
                    if only_args is not None and len(args) != only_args:
                        return f(*args, **kw)
                    try:
                        d = _digest(name, (_key(args[skip:]), _key(sorted(kw.items()))))
                    except TypeError:
                        return f(*args, **kw)
                    v = cache.get(d, curve)
                    if v is _MISSING:
                        v = f(*args, **kw)
                        cache.put(d, v)
                    return v
                g.__name__ = name       # told apart in the max_accel key
                return g
            return make

        try:
            # module functions (np, shaper, damping, freqs) -> curve
            for name in ("estimate_shaper", "estimate_smoother"):
                patch(self.cal_mod, name, memo(skip=1, curve=True))
            # mainline's method (shaper, damping, freqs) -> curve
            patch(self.cal, "_estimate_shaper", memo(curve=True))
            # smoothing of a shaper at the default acceleration; the calls
            # with an acceleration belong to the max_accel search below
            for name in ("_get_shaper_smoothing", "_get_smoother_smoothing"):
                patch(self.cal, name, memo(only_args=1))
            for name in ("find_shaper_max_accel", "find_max_accel"):
                patch(self.cal, name, _max_accel_memo(cache))
            yield self
        finally:
            for obj, name, old in reversed(saved):
                if old is _MISSING:
                    try:
                        delattr(obj, name)
                    except AttributeError:
                        pass
                else:
                    setattr(obj, name, old)
            cache.save()

    # -- calls -------------------------------------------------------------
    def psd(self, t, xyz, name="data"):
        data = np.column_stack([np.asarray(t, float), np.asarray(xyz, float)])
        cd = (self.cal.calc_freq_response(name, data) if self._psd_named
              else self.cal.calc_freq_response(data))
        if cd is None:
            return None
        cd.set_numpy(np)
        return cd

    def _fit_args(self, name, cd, freqs, damping, scv, max_freq):
        smooth = self.is_smoother(name)
        vals = {"shaper_name": name, "shaper_cfg": self.cfg(name),
                "calibration_data": cd, "shaper_freqs": freqs,
                "damping_ratio": damping, "scv": scv, "max_smoothing": None,
                "max_vibrations": None, "test_damping_ratios": None,
                "max_freq": max_freq}
        if "estimate_shaper" in self._fit_params:
            vals["estimate_shaper"] = getattr(
                self.cal_mod, "estimate_smoother" if smooth else "estimate_shaper")
        if "get_shaper_smoothing" in self._fit_params:
            vals["get_shaper_smoothing"] = getattr(
                self.cal, "_get_smoother_smoothing" if smooth
                else "_get_shaper_smoothing")
        unknown = [p for p in self._fit_params if p not in vals]
        if unknown:
            raise CompatError(
                "this Klipper's fit_shaper has inputs MotionCal does not know "
                "(%s)" % ", ".join(unknown))
        return [vals[p] for p in self._fit_params]

    def one(self, cd, name, freq, damping, scv, max_freq):
        """The installed code's result for one shaper at one frequency."""
        res = self.cal.fit_shaper(
            *self._fit_args(name, cd, [freq], damping, scv, max_freq))
        return res if self.by_cfg else res[0]

    def bins(self, cd, r, max_freq=None):
        """Frequencies r.vals is defined at."""
        fb = getattr(r, "freq_bins", None)
        if fb is not None:
            return fb
        top = max(max_freq or self.cal_mod.MAX_FREQ, float(r.freq))
        return cd.freq_bins[cd.freq_bins <= top]

    def scan(self, cd, shapers, damping, scv, shaper_freqs, max_freq):
        """find_best_shaper, plus the result at every frequency it tried:
        (pick, [each type's pick], {type: [results, highest frequency first]})."""
        curves = {}
        kw = dict(shapers=shapers, damping_ratio=damping, scv=scv,
                  shaper_freqs=shaper_freqs, max_freq=max_freq)
        if not self.by_cfg:
            orig = self.cal.fit_shaper

            def keep(name, *args):
                r = orig(name, *args)
                curves[name] = r[1:]
                return r
            self.cal.fit_shaper = keep
            try:
                best, picks = self.cal.find_best_shaper(cd, **kw)
            finally:
                del self.cal.fit_shaper
            return best, picks, curves
        # Kalico hands back only each type's pick. Every result it builds on
        # the way goes through its CalibrationResult: note them as they are made.
        made = []
        real = self.cal_mod.CalibrationResult

        def noting(*args, **kwargs):
            r = real(*args, **kwargs)
            made.append(r)
            return r
        self.cal_mod.CalibrationResult = noting
        try:
            best, picks = self.cal.find_best_shaper(cd, **kw)
        finally:
            self.cal_mod.CalibrationResult = real
        for r in made:
            curves.setdefault(r.name, []).append(r)
        return best, picks, curves

    def ratio(self, name, freq, dr, freqs):
        """Vibration left by a shaper at each frequency, for one damping."""
        init = getattr(self.defs, "init_shaper", None)
        if init is not None and not self.is_smoother(name):
            shaper = init(name, freq, self.defs.DEFAULT_DAMPING_RATIO)
        else:
            shaper = self.cfg(name).init_func(
                freq, self.defs.DEFAULT_DAMPING_RATIO)
        own = getattr(self.cal, "_estimate_shaper", None)
        if own is not None and not self.is_smoother(name):
            return own(shaper, dr, freqs)
        fn = getattr(self.cal_mod, "estimate_smoother" if self.is_smoother(name)
                     else "estimate_shaper")
        return fn(np, shaper, dr, np.asarray(freqs, float))


# -- peaks and damping ------------------------------------------------------------
def find_peaks(freqs, psd, fmin, fmax):
    """Local maxima above PEAK_MARK of the max inside fmin..fmax. Peaks are
    merged when the dip between them is under 10 % of the smaller one."""
    sel = np.flatnonzero((freqs >= fmin) & (freqs <= fmax))
    if len(sel) < 3:
        return []
    p = psd[sel]
    top = p.max()
    if top <= 0:
        return []
    out = []
    for k in range(len(sel)):
        left = p[k - 1] if k > 0 else -1.
        right = p[k + 1] if k + 1 < len(sel) else -1.
        if p[k] >= left and p[k] > right and p[k] >= PEAK_MARK * top:
            out.append(k)
    merged = []
    for k in out:
        if merged:
            j = merged[-1]
            dip = p[j:k + 1].min()
            if dip > 0.9 * min(p[j], p[k]):
                if p[k] > p[j]:
                    merged[-1] = k
                continue
        merged.append(k)
    return [{"freq": float(freqs[sel[k]]), "psd": float(p[k]),
             "rel": float(p[k] / top),
             "significant": bool(p[k] >= PEAK_SIGNIFICANT * top)}
            for k in merged]


def damping_ratio(freqs, psd, f0):
    """Half-height width of the peak at f0: zeta = (f2 - f1) / (2 f0) for a
    power spectrum (the -3 dB/half-power width of the amplitude). Each side
    stops where the spectrum turns up again by >= 10 % of the peak."""
    i0 = int(np.argmin(np.abs(freqs - f0)))
    top = psd[i0]
    if top <= 0:
        return None
    half = 0.5 * top

    def side(step):
        i = i0
        low = top
        while 0 <= i + step < len(psd):
            i += step
            if psd[i] < low:
                low = psd[i]
            if psd[i] - low >= 0.1 * top:        # rising toward another peak
                return None
            if psd[i] <= half:
                a, b = psd[i - step], psd[i]
                u = (a - half) / (a - b) if a != b else 0.
                return freqs[i - step] + u * (freqs[i] - freqs[i - step])
        return None
    f1, f2 = side(-1), side(1)
    if f1 is None and f2 is None:
        return None
    if f1 is None:
        f1 = 2 * f0 - f2
    if f2 is None:
        f2 = 2 * f0 - f1
    z = (f2 - f1) / (2. * f0)
    return float(z) if 0. < z < 1. else None


# -- fit ------------------------------------------------------------------------------
def _result_row(r):
    return {"shaper": r.name, "freq": round(float(r.freq), 1),
            "vibrations_pct": round(100. * float(r.vibrs), 2),
            "smoothing": round(float(r.smoothing), 4),
            "max_accel": int(round(float(r.max_accel) / 100.) * 100),
            "score": float(r.score)}


def fit(kfit, cd, *, sweep_max, scv=5., shapers=None,
        damping=None, printer_accel=None):
    """Klipper's find_best_shaper on calibration data cd (normalized here),
    with the search range and damping set as described above."""
    cd.normalize_to_frequencies()
    freqs = cd.freq_bins
    psd = cd.psd_sum
    max_freq = 1.5 * sweep_max                 # Klipper's analysis range
    search_end = max(kfit.cal_mod.MAX_SHAPER_FREQ, float(sweep_max))
    rng = (freqs >= kfit.cal_mod.MIN_FREQ) & (freqs <= max_freq)
    peaks = find_peaks(freqs, psd, kfit.cal_mod.MIN_FREQ, min(max_freq,
                                                               freqs[-1]))
    main = max(peaks, key=lambda p: p["psd"]) if peaks else None
    z = damping if damping else (damping_ratio(freqs, psd, main["freq"])
                                 if main else None)
    warnings = []
    use = []
    excluded = []
    if shapers is None:
        shapers = kfit.default_shapers()
    for s in shapers:
        lim = DAMPING_VALID.get(s)
        if z is not None and lim is not None and z > lim:
            excluded.append({"shaper": s, "reason": "not valid at damping %.3f "
                             "(limit %.1f)" % (z, lim)})
            continue
        if not kfit.has(s):
            continue
        use.append(s)
    design_z = z if z is not None and 0.01 <= z <= 0.3 else None
    best, all_shapers, curves = kfit.scan(
        cd, use, design_z, scv, (None, search_end, .2), max_freq)
    rows = [_result_row(r) for r in all_shapers]
    pick = _result_row(best)
    if pick["freq"] >= search_end - 0.25:
        warnings.append("the best shaper is at the highest frequency tried "
                        "(%.0f Hz): the real resonance may be higher; sweep "
                        "further" % search_end)
    profiles = {}
    for prof, w in PROFILE_WEIGHTS.items():
        cand = []
        for s, res in curves.items():
            for r in res:
                cand.append((100. * r.vibrs + w * r.smoothing * 1000., r))
        if cand:
            profiles[prof] = _result_row(min(cand, key=lambda c: c[0])[1])
    sel = rng & (freqs <= search_end * 1.5)
    curve = {s: [[round(float(r.freq), 1), round(100. * float(r.vibrs), 2),
                  round(float(r.smoothing), 4)] for r in res[::-1]]
             for s, res in curves.items()}
    # "recommended" stays the firmware's own pick (older code and stored runs
    # read it); MotionCal's recommendation is "recommend" and the main rows
    # of "options" (0.40.2)
    opts, rec = choose(curves, pick, printer_accel,
                       "Kalico" if kfit.by_cfg else "Klipper",
                       type_picks={r.name: r for r in all_shapers})
    return {"freqs": freqs[sel], "psd": psd[sel], "curves": curve,
            "psd_xyz": [cd.psd_x[sel], cd.psd_y[sel], cd.psd_z[sel]],
            "peaks": peaks, "main_peak": main, "damping": z,
            "design_damping": design_z, "recommended": pick, "shapers": rows,
            "profiles": profiles, "excluded": excluded, "warnings": warnings,
            "options": opts, "recommend": rec,
            "printer_accel": printer_accel,
            "search_end": search_end, "max_freq": max_freq, "scv": scv,
            "fitted_by": kfit.flavour()}


ACCEL_LADDER = (3000., 5000., 7000., 10000., 15000., 20000.)

# -- MotionCal's recommendation (0.40.2) ---------------------------------------
# Which types are recommended, and in which order. Klipper's documentation
# (docs/Resonance_Compensation.md, "Choosing input shaper") names MZV or EI
# for most printers, EI only when it is noticeably better, and 2HUMP_EI /
# 3HUMP_EI for several resonances at once; ZV only for very low resonances
# and "more sensitive to errors". Kalico's smooth versions go with their
# classic type. Everything else is listed, never recommended.
# The lists and the plain-word cautions live in motioncal/shaper_pick.py (no
# numpy), where the Klipper module and the report can reach them too.
FAMILIES = shaper_pick.FAMILIES
RECOMMENDABLE = shaper_pick.RECOMMENDABLE
ROLE_ORDER = shaper_pick.ROLE_ORDER
ROLE_LABEL = shaper_pick.ROLE_LABEL
base_type = shaper_pick.base_type
recommendable = shaper_pick.recommendable
caution_for = shaper_pick.caution_for
recommended_row = shaper_pick.recommended_row
# Good enough (0.40.2, rule B): a type whose fit leaves GOOD_PCT of the
# vibration or less. 5 % is the tolerance Klipper's documentation uses in its
# shaper table ("Vibration reduction 20x (5% vibration tolerance)") and the
# level it says EI, 2HUMP_EI and 3HUMP_EI are tuned to; taking it as the line
# is MotionCal's choice. The figure is compared as it is shown (one decimal).
GOOD_PCT = shaper_pick.GOOD_PCT
# When no type is good enough: how many percentage points less vibration a
# type further down the list must leave to be preferred (MotionCal's choice).
LATER_BY = 1.0


def _left(r):
    """Vibration a fit leaves, in percent, as shown (one decimal)."""
    return round(100. * float(r.vibrs), 1)


def good_enough(r):
    return _left(r) <= GOOD_PCT + 1e-9


def _th(n):
    return "{:,}".format(int(round(n)))


def options(curves, klipper_pick, printer_accel=None, who="Klipper",
            type_picks=None):
    """The list of choices only (see choose())."""
    return choose(curves, klipper_pick, printer_accel, who, type_picks)[0]


def choose(curves, klipper_pick, printer_accel=None, who="Klipper",
           type_picks=None):
    """Real choices instead of one answer: (options, recommend).

    Main rows first (group "recommended", tier "main"), at most three:

    * role "recommended": the first of MZV, EI, 2HUMP_EI, 3HUMP_EI (in that
      order) that is good enough, i.e. whose fit leaves GOOD_PCT (5 %) of the
      vibration or less. Each type's candidate is its own pick by the
      firmware (type_picks; without it the lowest score tried). Where Kalico
      has a smooth and a classic version, of those that are good enough the
      one with the least smoothing (a tie: the classic one). When no type is
      good enough: the lowest vibration among them, where a type further down
      must leave at least LATER_BY points less (a tie: the earlier type,
      then the less smoothing), and "why" says so. No re-fitting.
    * role "robust": the next type down the list, its version chosen the same
      way (none good enough: the one with the lower vibration).
    * role "max_accel": the recommended TYPE's lowest-vibration fit that
      still reaches the printer's max_accel, only when the recommended row
      does not. Never another type.

    ZV, SMOOTH_ZV, ZVD, SMOOTH_ZVD_EI, SMOOTH_SI and unknown types are never a
    main row; their rows carry "caution".

    Then, as before 0.40.2 (tier "all"), from every shaper type at every
    frequency the firmware tried:

    * "klipper": Klipper's own pick (lowest vibration by its scoring);
    * "accel": for a ladder of accelerations and for the printer's max_accel,
      the lowest-vibration shaper whose max_accel (the acceleration up to
      which Klipper's smoothing rule holds) still reaches it;
    * "type": each shaper type's own best fit, and its best fit that still
      reaches the printer's max_accel.

    Ties go to the lower smoothing. Duplicates are merged."""
    cand = [(name, r) for name, res in curves.items() for r in res]
    out = []

    def add(group, label, name, r, target=None):
        row = _result_row(r)
        for o in out:        # the same shaper within 1.5 Hz and 0.3 points: one row
            if o["shaper"] == row["shaper"] and abs(o["freq"] - row["freq"]) < 1.5 \
                    and abs(o["vibrations_pct"] - row["vibrations_pct"]) < 0.3:
                o["also"].append(label)
                return o
        row.update(id="o%d" % len(out), group=group, label=label, also=[],
                   target=target, tier="all", role=None, why=None,
                   caution=caution_for(row["shaper"]) or None,
                   meets=reaches(row))
        out.append(row)
        return row

    def reaches(row):
        return (printer_accel is None
                or row["max_accel"] >= printer_accel - 50.)

    def add_main(role, r, why, target=None):
        row = _result_row(r)
        for o in out:                    # main rows: only the very same fit
            if o["shaper"] == row["shaper"] and abs(o["freq"] - row["freq"]) < 0.06:
                return o
        row.update(id="o%d" % len(out), group="recommended",
                   label=ROLE_LABEL[role], also=[], target=target,
                   tier="main", role=role, why=why, caution=None,
                   meets=reaches(row))
        out.append(row)
        return row

    def best(pool):
        return min(pool, key=lambda c: (round(float(c[1].vibrs), 4),
                                        float(c[1].smoothing)))

    def best_at(tgt, pool=cand):
        ok = [c for c in pool if float(c[1].max_accel) >= tgt]
        return best(ok) if ok else None

    # -- the main rows ------------------------------------------------------
    def own(name):
        r = (type_picks or {}).get(name)
        if r is not None:
            return r
        pool = curves.get(name) or []
        return min(pool, key=lambda q: float(q.score)) if pool else None

    def is_smooth(r):
        return str(r.name).startswith("smooth_")

    def member(rs):
        """The version of one type to put forward (see the docstring)."""
        ok = [r for r in rs if good_enough(r)]
        if ok:
            return min(ok, key=lambda r: (round(float(r.smoothing), 4),
                                          is_smooth(r)))
        return min(rs, key=lambda r: (_left(r), round(float(r.smoothing), 4),
                                      is_smooth(r)))

    fams = []                               # (title, chosen, [all members])
    for title, members in FAMILIES:
        rs = [r for r in (own(n) for n in members) if r is not None]
        if rs:
            fams.append((title, member(rs), rs))
    at = next((i for i, f in enumerate(fams) if good_enough(f[1])), None)
    none_good = at is None
    if none_good and fams:
        # None is good enough: the lowest vibration, but a type further down
        # the list (more smoothing) must leave at least LATER_BY points less
        # than the one before it to be taken, so that 3HUMP_EI is not
        # recommended over EI for a fraction of a point (MotionCal's choice).
        at = 0
        for i in range(1, len(fams)):
            if _left(fams[i][1]) <= _left(fams[at][1]) - LATER_BY + 1e-9:
                at = i
    steps = []
    rec_row = rob_row = acc_row = None
    if fams:
        title, chosen, _rs = fams[at]
        row = _result_row(chosen)
        up = row["shaper"].upper()
        left = _left(chosen)
        if not none_good:
            # every version passed over on the way: earlier types, and the
            # other version of this type when it is not good enough
            passed = [r for _t, _c, rs in fams[:at] for r in rs]
            passed += [r for r in _rs if r is not chosen and not good_enough(r)]
            for r in passed:
                steps.append({"from": r.name, "to": chosen.name,
                              "why": "%s leaves %.1f %% here, above %g %%" % (
                                  r.name.upper(), _left(r), GOOD_PCT)})
            if passed:
                first = passed[0]
                why = "%s leaves %.1f %%; %s is the first type under %g %% (%.1f %%)." % (
                    first.name.upper(), _left(first), up, GOOD_PCT, left)
            elif all(row["smoothing"] <= _result_row(c)["smoothing"]
                     for _t, c, _r in fams):
                why = "%s leaves %.1f %% vibration here and rounds corners least." % (
                    up, left)
            else:
                why = "%s leaves %.1f %% vibration here: the first type under %g %%." % (
                    up, left, GOOD_PCT)
        else:
            for i, (_t, c, _r) in enumerate(fams):
                if i != at:
                    steps.append({"from": c.name, "to": chosen.name,
                                  "why": "%s leaves %.1f %% here, above %g %%" % (
                                      c.name.upper(), _left(c), GOOD_PCT)})
            why = ("No recommended type gets under %g %% here (%s: %.1f %%); "
                   "look for a mechanical cause." % (GOOD_PCT, up, left))
        rec_row = add_main("recommended", chosen, why)
        if at + 1 < len(fams):
            r2 = fams[at + 1][1]
            b2 = _result_row(r2)
            why2 = "%s: more forgiving if the resonance shifts%s." % (
                b2["shaper"].upper(),
                "; more smoothing" if b2["smoothing"] > row["smoothing"] else "")
            rob_row = add_main("robust", r2, why2)
            if rob_row.get("role") != "robust":
                rob_row = None
        if printer_accel and not reaches(row):
            pool = [c for c in cand if c[0] == chosen.name]
            keep = best_at(printer_accel, pool)
            if keep is not None:
                k = _result_row(keep[1])
                acc_row = add_main(
                    "max_accel", keep[1],
                    "%s set %s: reaches %s mm/s\u00b2, leaves %.1f %%." % (
                        up, "higher" if k["freq"] > row["freq"] else "differently",
                        _th(printer_accel), _left(keep[1])),
                    target=float(printer_accel))
                if acc_row.get("role") != "max_accel":
                    acc_row = None           # merged into another main row

    pk = [(n, r) for n, r in cand if n == klipper_pick["shaper"]
          and abs(float(r.freq) - klipper_pick["freq"]) < 0.06]
    if pk:
        add("klipper", "Lowest vibration (%s's choice)" % who, *pk[0])
    ladder = sorted(ACCEL_LADDER)
    if printer_accel:
        mine = best_at(printer_accel)
        floor = None
        if mine:
            add("accel", "Best that allows %d mm/s² (your max_accel)"
                % printer_accel, *mine, target=float(printer_accel))
            floor = 100. * float(mine[1].vibrs)
        # slower: only where giving up acceleration buys at least 0.5 points
        for tgt in sorted((t for t in ladder if t < printer_accel), reverse=True):
            c = best_at(tgt)
            if c and (floor is None or 100. * float(c[1].vibrs) <= floor - 0.5):
                add("accel", "Best that allows %d mm/s²" % tgt, *c, target=tgt)
                floor = 100. * float(c[1].vibrs)
        for tgt in (t for t in ladder if t > printer_accel):
            c = best_at(tgt)
            if c:
                add("accel", "Best that allows %d mm/s²" % tgt, *c, target=tgt)
    else:
        for tgt in ladder:
            c = best_at(tgt)
            if c:
                add("accel", "Best that allows %d mm/s²" % tgt, *c, target=tgt)
    for name in curves:
        pool = [c for c in cand if c[0] == name]
        if not pool:
            continue
        own = min(pool, key=lambda c: float(c[1].score))
        keep = best_at(printer_accel, pool) if printer_accel else None
        if keep:
            add("type", "%s: best that allows %d mm/s²" % (
                name.upper(), printer_accel), *keep, target=float(printer_accel))
            if 100. * float(own[1].vibrs) <= 100. * float(keep[1].vibrs) - 0.5:
                add("type", "%s: its lowest vibration" % name.upper(), *own)
        else:
            add("type", "%s: its best fit" % name.upper(), *own)
    out.sort(key=lambda o: (
        {"recommended": 0, "klipper": 1, "accel": 2, "type": 3}[o["group"]],
        ROLE_ORDER.get(o["role"], 0) if o["group"] == "recommended"
        else (o["target"] or 0. if o["group"] == "accel" else 0.)))
    same = bool(rec_row and rec_row["shaper"] == klipper_pick["shaper"]
                and abs(rec_row["freq"] - float(klipper_pick["freq"])) < 0.06)
    rec = {"id": rec_row["id"] if rec_row else None,
           "reaches_accel": bool(rec_row and reaches(rec_row)),
           "text": "",
           "firmware_pick": {"shaper": klipper_pick["shaper"],
                             "freq": round(float(klipper_pick["freq"]), 1),
                             "who": who, "same": same},
           "ladder": [_result_row(c)["shaper"] for _t, c, _o in fams],
           "steps": steps,
           "robust_id": rob_row["id"] if rob_row else None,
           "max_accel_id": acc_row["id"] if acc_row else None}
    if rec_row is None:
        rec["text"] = ("None of the recommended types (MZV, EI, 2HUMP_EI, "
                       "3HUMP_EI) could be fitted here, so there is no "
                       "recommendation; the rows below are for information.")
    elif not rec["reaches_accel"]:
        rec["text"] = (
            "%s %.1f Hz allows up to %s mm/s\u00b2 before its smoothing passes "
            "%s's guideline; your max_accel is %s mm/s\u00b2. That only matters "
            "for moves that accelerate harder than %s mm/s\u00b2.%s" % (
                rec_row["shaper"].upper(), rec_row["freq"],
                _th(rec_row["max_accel"]), who, _th(printer_accel),
                _th(rec_row["max_accel"]),
                "" if acc_row else
                " No %s fit that was tried reaches it."
                % rec_row["shaper"].upper()))
    return out, rec


def score_shaper(kfit, cd, name, freq, damping_ratio_=None, scv=5.,
                 max_freq=None):
    """Klipper's numbers for one given shaper (e.g. the current one) on cd
    (already normalized), scored over the same range as fit()."""
    if not kfit.has(name):
        return None
    max_freq = max_freq or float(cd.freq_bins.max())
    r = kfit.one(cd, name, freq, damping_ratio_, scv, max_freq)
    out = _result_row(r)
    out["response_freqs"] = kfit.bins(cd, r, max_freq)
    out["response"] = r.vals
    return out


def response(kfit, name, freq, freqs, damping=0.1):
    """Shaper's worst-case vibration ratio over Klipper's test dampings."""
    vals = np.zeros(len(freqs))
    for dr in kfit.cal_mod.TEST_DAMPING_RATIOS:
        vals = np.maximum(vals, kfit.ratio(name, freq, dr, freqs))
    return vals


def snippet(axis, pick, damping):
    key = "smoother_freq" if str(pick["shaper"]).startswith("smooth_") \
        else "shaper_freq"
    lines = ["[input_shaper]",
             "shaper_type_%s: %s" % (axis, pick["shaper"]),
             "%s_%s: %.1f" % (key, axis, pick["freq"])]
    if damping is not None and 0.01 <= damping <= 0.3:
        lines.append("damping_ratio_%s: %.3f" % (axis, damping))
    return "\n".join(lines)
