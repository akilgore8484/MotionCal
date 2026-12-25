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

MotionCal's own since 0.41.0 (not Wobblescope's, not Shake&Tune's):

* the spectrum's own line width is taken out of the half-height width before
  it becomes a damping ratio (SpectrumWindow, damping_detail);
* every row carries what the shaper leaves at the main peak (left_at_peak);
* the recommendation weighs fits on the 5 % line by that figure, and passes
  over a fit that leaves a lot at the main peak when a listed type does
  better with no more smoothing (choose, choose_recommended);
* peaks the sweep never passed through are marked (fit: above_sweep,
  at_sweep_end);
* on a firmware whose figure is a score, every row is judged by what it
  leaves after a corner over all the resonances the sweep passed through
  (ringing_peaks, left_after_corner).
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
NO_SIGNAL_TOP = 1e3            # = hints.PEAK_TOO_LOW: under it, and ...
NO_SIGNAL_RATIO = 30.          # ... no higher than this x the median: no signal
                               # (noise alone reads about 10 x, a resonance 100 x+)
# 0.44.0 (0.43.1 review, finding 45 and H.md 4): the firmware's pick with
# the measured damping is no longer called the firmware's "choice"; the row
# of what SHAPER_CALIBRATE itself picks is worked out on its own.
FW_LABEL = "Lowest vibration (%s's figure, with the measured damping)"
FW_LABEL_SCORE = "Best score (%s's figure, with the measured damping)"
FW_LABEL_BOTH = "Best by %s's figure from %s (with the measured damping)"
STOCK_LABEL = "What SHAPER_CALIBRATE would pick"
STOCK_UNKNOWN = object()       # the run does not say what max_smoothing was
DEFAULT_DAMPING = 0.1          # the firmware's DEFAULT_DAMPING_RATIO (all three)
END_OF_SWEEP_BINS = 2.5       # see fit(): a peak this close under the sweep's top
DAMPING_VALID = {"3hump_ei": 0.2, "2hump_ei": 0.3}
WOBBLE_SHAPERS = ("zv", "mzv", "ei", "2hump_ei", "3hump_ei")
PROFILE_WEIGHTS = {"quality": 0.02, "balanced": 0.06, "performance": 0.15}


class CompatError(Exception):
    """The installed Klipper's shaper code has a shape MotionCal does not know."""


_MISSING = object()
# KlipperFit.estimate_behaviour: how near the firmware's own estimate must be
# to the textbook figure to count as "the share left", and how far above it to
# count as another kind of figure (both as ratios, 0 to 1). Measured: 0.001
# apart on stock Klipper and Kalico main, 0.21 apart on Kalico bleeding edge.
# MotionCal's own choice.
PROBE_SAME = 0.03
PROBE_OTHER = 0.10
CACHE_CURVES = 400          # response curves kept on disk (about 3 MB)
CACHE_SCALARS = 40000       # max_accel / smoothing values kept on disk
# Response curves held in memory at once, the least recently used go first
# (0.42.2; before, all of them: 36 000 curves, 41 MB, for one input shaper run
# on stock Klipper). Measured on recorded runs: stock Klipper asks for a
# curve again in 24 of 35 902 cases (15 of them one of the last 400), so there
# is nothing to lose there. Kalico bleeding edge does in 540 of 954, and in a
# bed map of 21 recordings in 15 147 of 15 246, always one of the last 400.
# 1000 = the 400 from the file and all that a run of four recordings adds on
# Kalico bleeding edge (414), so that neither pushes the other out. It must
# not be under CACHE_CURVES: then the file gets the same curves as without a
# limit.
CURVES_HELD = 1000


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
    costs time. In memory: at most CURVES_HELD curves. The single numbers
    are all kept: they are small, and an analysis asks for them again in
    the order it made them, so a limit there would lose every one of them
    just before its turn."""

    def __init__(self, cache_dir, code_id):
        self.path = (os.path.join(cache_dir, "fit_%s.npz" % code_id[:16])
                     if cache_dir else None)
        self.curves, self.scalars, self.dirty = {}, {}, False
        self.unread = bool(self.path)

    def _read(self):
        """The file, when the first value is asked for (0.42.2): a run
        without an input shaper recording never needs its 12 MB."""
        self.unread = False
        if os.path.exists(self.path):
            try:
                with np.load(self.path, allow_pickle=False) as z:
                    self.scalars = dict(zip(z["sk"].tolist(), z["sv"].tolist()))
                    for i, k in enumerate(z["ck"].tolist()):
                        self.curves[k] = z["c%d" % i]
            except Exception:
                self.curves, self.scalars = {}, {}

    def get(self, d, is_curve):
        if self.unread:
            self._read()
        store = self.curves if is_curve else self.scalars
        if d not in store:
            return _MISSING
        v = store.pop(d)            # move to the end: most recently used
        store[d] = v
        return np.array(v) if is_curve else v

    def put(self, d, v):
        if self.unread:
            self._read()
        if isinstance(v, np.ndarray) and v.ndim == 1 and v.dtype.kind == "f":
            self.curves[d] = np.array(v)
            while len(self.curves) > CURVES_HELD:       # 0.42.2
                del self.curves[next(iter(self.curves))]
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


def table(t, xyz):
    """A recording as the firmware's spectrum code takes it: one row per
    sample, time and the three axes. A copy: the caller can let go of its own
    arrays before the spectrum is made (0.42.2)."""
    xyz = np.asarray(xyz)
    data = np.empty((len(xyz), 1 + xyz.shape[1]))
    data[:, 0] = t
    data[:, 1:] = xyz
    return data


def _standing_in(real, f):
    """f in place of the firmware's result type, for code that asks the type
    what it holds."""
    if hasattr(real, "_fields"):
        f._fields = real._fields
    return f


def _without_curve(r):
    """A firmware result without its response curve (0.42.2): the search
    makes thousands of them, and only their figures are used."""
    try:
        return r._replace(vals=None)
    except (AttributeError, TypeError, ValueError):
        return r            # no named tuple, or one without curves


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

    def velocity_estimate(self):
        """True when the installed calibration scores a shaper by the largest
        backward speed after a position step (Kalico bleeding edge) and not
        by the ringing left after the shaper (stock Klipper, Kalico main).
        Read off the code: such a build hands fit_shaper the estimate to use
        (an `estimate_shaper` input), and its module has the function that
        estimate is built on (`step_response_min_velocity`). Either sign
        counts: a build that is wrongly taken for one gets MotionCal's own
        figures as the judge, which hold on every firmware; a build that is
        wrongly missed would have its score read as a percentage (0.41.0
        Kalico investigation, risk 6). Names can change; figure_basis()
        backs this up with what the estimate says."""
        return bool("estimate_shaper" in self._fit_params or callable(
            getattr(self.cal_mod, "step_response_min_velocity", None)))

    def estimate_behaviour(self):
        """What the installed estimate says, whatever its parts are called:
        "share", "score" or None (cannot be told).

        The firmware is asked what an EI shaper leaves of a resonance at 1.2
        times its own frequency (damping 0.1). The textbook answer, for the
        same pulses, is about 2 %, and an estimate of the ringing that is
        left says the same (stock Klipper and Kalico main: within 0.001).
        The velocity estimate gives classic shapers little credit above
        their own frequency and says about 24 %. Within PROBE_SAME of the
        textbook: "share". PROBE_OTHER or more above it: "score"."""
        if getattr(self, "_behaviour", _MISSING) is not _MISSING:
            return self._behaviour
        got = None
        try:
            from . import shapers
            z, f0 = 0.1, 60.
            imp = self.impulses("ei", f0 / 1.2, z)
            says = float(np.asarray(self.ratio(
                "ei", f0 / 1.2, z, np.array([f0])), float).ravel()[0])
            if imp is not None and np.isfinite(says):
                book = float(shapers.residual_vibration(
                    imp[0], imp[1], np.array([f0]), z)[0])
                if abs(says - book) <= PROBE_SAME:
                    got = "share"
                elif says - book >= PROBE_OTHER:
                    got = "score"
        except Exception:
            got = None
        self._behaviour = got
        return got

    def figure_basis(self):
        """(what the firmware's figure is, how that is known): ("score",
        "names"), ("share" or "score", "behaviour"), or ("score", None) when
        neither can be told. An unknown figure is treated as a score, the
        safe side: it then decides nothing, and the result says so."""
        if self.velocity_estimate():
            return "score", "names"
        b = self.estimate_behaviour()
        return (b, "behaviour") if b else ("score", None)

    def figure(self):
        """What the firmware's "vibrations" figure is: "share" (of the
        vibration, stock Klipper's meaning) or "score" (Kalico bleeding
        edge: its own code says it is not the vibration left; also when it
        cannot be told, see figure_basis)."""
        return self.figure_basis()[0]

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
        return self.psd_of(table(t, xyz), name)

    def psd_of(self, data, name="data"):
        """The firmware's spectrum of a recording from `table`."""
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

    def scan(self, cd, shapers, damping, scv, shaper_freqs, max_freq,
             max_smoothing=None):
        """find_best_shaper, plus the result at every frequency it tried:
        (pick, [each type's pick], {type: [results, highest frequency first]}).
        The results come without their response curves (`vals` is None,
        0.42.2): nothing here reads them, and over a whole search they were
        a fifth of the memory the analysis needed at its peak."""
        curves = {}

        def lean(best, picks):
            """The firmware's picks as the same objects as in `curves`."""
            def same(p):
                for r in curves.get(getattr(p, "name", None)) or []:
                    if r.freq == p.freq:
                        return r
                return p
            return same(best), [same(p) for p in picks], curves
        kw = dict(shapers=shapers, damping_ratio=damping, scv=scv,
                  shaper_freqs=shaper_freqs, max_freq=max_freq)
        if max_smoothing:
            kw["max_smoothing"] = max_smoothing
        if not self.by_cfg:
            orig = self.cal.fit_shaper
            real = self.cal_mod.CalibrationResult
            last = [None, None]         # the frequency bins, as bytes and array

            def one_copy(*args, **kwargs):
                # every result of a search has the same frequency bins, each
                # with a copy of its own: they get one between them, which
                # cannot be written to (0.42.2)
                fb = kwargs.get("freq_bins")
                if isinstance(fb, np.ndarray):
                    raw = (fb.dtype.str, fb.shape, fb.tobytes())
                    if raw != last[0]:
                        last[:] = raw, fb.copy()
                        last[1].flags.writeable = False
                    kwargs["freq_bins"] = last[1]
                return real(*args, **kwargs)

            def keep(name, *args):
                r = orig(name, *args)
                curves[name] = [_without_curve(x) for x in r[1:]]
                return r
            self.cal.fit_shaper = keep
            self.cal_mod.CalibrationResult = _standing_in(real, one_copy)
            try:
                best, picks = self.cal.find_best_shaper(cd, **kw)
            finally:
                del self.cal.fit_shaper
                self.cal_mod.CalibrationResult = real
            return lean(best, picks)
        # Kalico hands back only each type's pick. Every result it builds on
        # the way goes through its CalibrationResult: note them as they are made.
        made = []
        real = self.cal_mod.CalibrationResult

        def noting(*args, **kwargs):
            r = real(*args, **kwargs)
            made.append(_without_curve(r))
            return r
        self.cal_mod.CalibrationResult = _standing_in(real, noting)
        try:
            best, picks = self.cal.find_best_shaper(cd, **kw)
        finally:
            self.cal_mod.CalibrationResult = real
        for r in made:
            curves.setdefault(r.name, []).append(r)
        return lean(best, picks)

    def ratio(self, name, freq, dr, freqs, design=None):
        """Vibration left by a shaper at each frequency, for one damping dr
        of the printer. design: the damping the shaper is built for (0.44.0;
        the firmware's default when None)."""
        dz = design if design and 0. < design < 1. \
            else self.defs.DEFAULT_DAMPING_RATIO
        init = getattr(self.defs, "init_shaper", None)
        if init is not None and not self.is_smoother(name):
            shaper = init(name, freq, dz)
        else:
            shaper = self.cfg(name).init_func(freq, dz)
        own = getattr(self.cal, "_estimate_shaper", None)
        if own is not None and not self.is_smoother(name):
            return own(shaper, dr, freqs)
        fn = getattr(self.cal_mod, "estimate_smoother" if self.is_smoother(name)
                     else "estimate_shaper")
        return fn(np, shaper, dr, np.asarray(freqs, float))

    def impulses(self, name, freq, damping=None, points=400):
        """What a shaper does to a move, as the installed definitions give
        it: (shares, times). A classic shaper is a few impulses. A smooth
        shaper is a weight curve over a short time (a polynomial around its
        middle, stored as coefficients and a duration); it is read here at
        `points` evenly spaced times, which makes it a train of small
        impulses. The shares sum to 1. None when the definition does not
        have a shape MotionCal knows."""
        try:
            dz = damping or self.defs.DEFAULT_DAMPING_RATIO
            if self.is_smoother(name):
                coeffs, t_sm = self.cfg(name).init_func(freq, dz)
                t_sm = float(t_sm)
                coeffs = [float(c) for c in coeffs]
                if not t_sm > 0 or not coeffs:
                    return None
                dt = t_sm / points
                t = -0.5 * t_sm + (np.arange(points) + 0.5) * dt
                w = np.zeros(points)
                for c in coeffs[::-1]:
                    w = w * t + c
                a = w * dt
            else:
                init = getattr(self.defs, "init_shaper", None)
                sh = (init(name, freq, dz) if init is not None
                      else self.cfg(name).init_func(freq, dz))
                a = np.asarray(sh[0], float)
                t = np.asarray(sh[1], float)
                if a.ndim != 1 or a.shape != t.shape or not len(a):
                    return None
            total = float(a.sum())
            if not np.isfinite(total) or abs(total) < 1e-12 \
                    or not np.all(np.isfinite(t)):
                return None
            return a / total, t
        except Exception:
            return None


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


def _half_height(freqs, psd, i0):
    """Where the spectrum falls to half the height of bin i0, on each side:
    (f1, f2), each None when that side turns up again by >= 10 % of the peak
    (a neighbour) or runs out before it gets there."""
    top = psd[i0]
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
    return side(-1), side(1)


def _width_ratio(f0, f1, f2, use=(True, True)):
    """(f2 - f1) / (2 f0); a side that is missing (or not to be used) is the
    mirror image of the other one."""
    if not use[0]:
        f1 = None
    if not use[1]:
        f2 = None
    if f1 is None and f2 is None:
        return None
    if f1 is None:
        f1 = 2 * f0 - f2
    if f2 is None:
        f2 = 2 * f0 - f1
    return (f2 - f1) / (2. * f0)


def damping_ratio(freqs, psd, f0, window=None):
    """Half-height width of the peak at f0: zeta = (f2 - f1) / (2 f0) for a
    power spectrum (the -3 dB/half-power width of the amplitude). Each side
    stops where the spectrum turns up again by >= 10 % of the peak.

    window: None gives that width as it is read off the spectrum (all
    versions before 0.41.0, and what callers other than the shaper fit get).
    With a SpectrumWindow the spectrum's own line width is taken out first
    (see damping_detail); a peak too narrow for that keeps the plain value."""
    if window is not None:
        return damping_detail(freqs, psd, f0, window)["zeta"]
    i0 = int(np.argmin(np.abs(freqs - f0)))
    if psd[i0] <= 0:
        return None
    f1, f2 = _half_height(freqs, psd, i0)
    z = _width_ratio(f0, f1, f2)
    if z is None:
        return None
    return float(z) if 0. < z < 1. else None


# -- damping without the spectrum's own line width (0.41.0) ----------------------
# The firmware's spectrum is made from short windowed stretches of the
# recording (about 0.65 s each). Even a pure tone comes out of it as a line
# with a width of its own, and a resonance comes out wider than it is: its
# true shape spread by that line. Read straight off the spectrum, the damping
# of a narrow peak is therefore too high (measured on test signals with a
# known answer: +54 % at 45 Hz and damping 0.03, +3 % at damping 0.15).
#
# MotionCal measures that line instead of assuming it: it hands the installed
# firmware's own spectrum code a pure tone, at the recording's sample rate,
# and keeps what comes back (SpectrumWindow.measure). Nothing of the
# firmware's window is written down here, so another window, window length
# or sample rate is followed without a change. With the line known, the
# damping is the one whose resonance, spread by that line and read at the
# same frequency bins in the same way (half height), gives the width that
# was measured.
#
# RESOLVED_MIN: a peak whose own width (2 x damping x frequency) is smaller
# than the line's width (about 2.2 Hz at 3.2 kHz) is "too narrow to measure
# well": there a 10 % error in the measured width becomes 20 to 40 % in the
# damping (measured on test signals), and real peaks are not as clean as
# test signals. The plain value is kept then and the result says so.
# MotionCal's own choice (development notes 0.41.0, SHAPER).
RESOLVED_MIN = 1.0            # peak's own width / the line's width
# When the line cannot be measured (spectrum code of an unknown shape): a
# line this many frequency bins wide is taken off the measured width in
# quadrature. 2.0 bins is the value the cross-check against Shake&Tune
# measured for stock Klipper at 3.2 kHz. On the test grid here that leaves
# the damping between 0 and 14 % too high (median 1 %), never too low;
# uncorrected it is up to 64 % too high.
WINDOW_BINS_FALLBACK = 2.0
_Z_FLOOR = 0.002              # lowest damping the search considers


class SpectrumWindow:
    """How the installed firmware's spectrum shows a single frequency.

    df       frequency step of the spectrum, Hz
    offsets  frequencies relative to a tone, Hz (ascending)
    kernel   the share of the tone's power shown at each offset (sums to
             `sub`: the offsets are `sub` times finer than the bins)
    norm     per bin: what the firmware's normalisation multiplies it by
    source   "measured" (from the installed code) or "constant" (fallback:
             only width_hz is used)"""

    def __init__(self, df, offsets=None, kernel=None, norm=None, sub=8,
                 source="measured", width_hz=None):
        self.df = float(df)
        self.offsets = offsets
        self.kernel = kernel
        self.norm = norm
        self.sub = sub
        self.source = source
        self.width_hz = (float(width_hz) if width_hz is not None
                         else self._fwhm())

    def _fwhm(self):
        o, k = self.offsets, self.kernel
        i0 = int(np.argmax(k))
        f1, f2 = _half_height(o, k, i0)
        if f1 is None or f2 is None:
            raise CompatError("the spectrum's line has no clear width")
        return float(f2 - f1)

    @classmethod
    def constant(cls, freqs, bins=WINDOW_BINS_FALLBACK):
        df = float(freqs[1] - freqs[0])
        return cls(df, source="constant", width_hz=bins * df)

    @classmethod
    def measure(cls, kfit, freqs, sub=8, span=8):
        """Ask the installed spectrum code: tones a fraction of a bin apart
        give the line at `sub` points per bin; white noise gives what its
        normalisation does to each bin. freqs: the bins of the spectrum the
        damping will be read from (they fix sample rate and window length).
        Raises CompatError when the answer does not have the expected shape."""
        freqs = np.asarray(freqs, float)
        nfft = 2 * (len(freqs) - 1)
        df = float(freqs[1] - freqs[0])
        if nfft < 64 or abs(freqs[0]) > 1e-9 \
                or abs(freqs[-1] - df * (len(freqs) - 1)) > 1e-6 * freqs[-1]:
            raise CompatError("frequency bins are not an even grid from zero")
        fs = df * nfft
        n = 4 * nfft
        i = np.arange(n)
        # time stamps from which the firmware works out the same sample rate
        t = i * (n / (fs * (n - 1.)))
        k0 = max(span + 4, min(nfft // 8, nfft // 2 - span - 4))
        zero = np.zeros(n)
        offs, vals = [], []
        for j in range(sub):
            x = np.sin(2. * np.pi * (k0 + j / float(sub)) * i / float(nfft))
            cd = kfit.psd(t, np.column_stack([x, zero, zero]))
            if cd is None or len(cd.freq_bins) != len(freqs) \
                    or abs(float(cd.freq_bins[1]) - df) > 1e-6 * df:
                raise CompatError("the spectrum of a test tone has other bins "
                                  "than the recording's")
            p = np.asarray(cd.psd_sum, float)
            for k in range(k0 - span, k0 + span + 1):
                offs.append((k - k0 - j / float(sub)) * df)
                vals.append(p[k])
        order = np.argsort(offs)
        offs = np.asarray(offs)[order]
        vals = np.asarray(vals)[order]
        if not np.all(np.isfinite(vals)) or vals.sum() <= 0:
            raise CompatError("the spectrum of a test tone is empty")
        # a tone must come back as one line at the tone's own frequency
        if abs(offs[int(np.argmax(vals))]) > 0.5 * df:
            raise CompatError("a test tone does not come back where it was put")
        # what the normalisation does (measured the same way)
        rng = np.random.RandomState(41)
        noise = rng.normal(0., 1., (n, 3))
        raw = np.array(kfit.psd(t, noise).psd_sum, float)
        cd = kfit.psd(t, noise)
        cd.normalize_to_frequencies()
        with np.errstate(divide="ignore", invalid="ignore"):
            norm = np.where(raw > 0, np.asarray(cd.psd_sum, float) / raw, 0.)
        win = cls(df, offs, vals * (sub / vals.sum()), norm, sub)
        if not 0.5 * df <= win.width_hz <= 6. * df:
            raise CompatError("the line of a test tone has an unlikely width")
        return win


def spectrum_window(kfit, freqs):
    """The spectrum's line as the installed code gives it; when that cannot
    be had, the calibrated constant (never an error: the damping is then
    corrected a little less exactly)."""
    try:
        return SpectrumWindow.measure(kfit, freqs)
    except Exception:
        try:
            return SpectrumWindow.constant(freqs)
        except Exception:
            return None


def _peak_model(win, freqs, lo, hi):
    """model(f0, zeta) -> the spectrum bins lo..hi would show for one
    resonance (f0, zeta) excited by a sweep whose acceleration grows with
    the frequency, as MotionCal's and Klipper's do."""
    fb = np.asarray(freqs[lo:hi + 1], float)
    du = win.df / win.sub
    reach = win.offsets[-1]
    u = np.arange(max(du, fb[0] - reach), fb[-1] + reach + du / 2., du)
    spread = np.interp(fb[:, None] - u[None, :], win.offsets, win.kernel,
                       left=0., right=0.) * win.norm[lo:hi + 1, None]

    def model(f0, zeta):
        r = u / f0
        return spread.dot(u * u / ((1. - r * r) ** 2 + (2. * zeta * r) ** 2))
    return fb, model


def damping_detail(freqs, psd, f0, window=None):
    """The damping of the peak at f0 and how it was got:

    {"zeta":      the value to use: the corrected one when the peak is wide
                  enough for it ("resolved"), otherwise the plain one,
     "raw":       the plain half-height value (what versions before 0.41.0
                  reported), or None when the peak has no half-height width,
     "resolved":  True: the spectrum's own line width was taken out;
                  False: the peak is too narrow to measure well, "zeta" is
                  the plain value and the real damping is lower;
                  None: no correction was possible or asked for,
     "method":    "model" (line measured from the installed code), "constant"
                  (fallback line width), or None,
     "window_hz": width of the spectrum's own line, Hz (None without window),
     "width_hz":  the measured half-height width, Hz,
     "peak_hz":   where the resonance sits between the bins ("model" only)}"""
    freqs = np.asarray(freqs, float)
    psd = np.asarray(psd, float)
    out = {"zeta": None, "raw": None, "resolved": None, "method": None,
           "window_hz": None, "width_hz": None, "peak_hz": None}
    i0 = int(np.argmin(np.abs(freqs - f0)))
    if psd[i0] <= 0:
        return out
    fc = float(freqs[i0])
    f1, f2 = _half_height(freqs, psd, i0)
    raw = _width_ratio(f0, f1, f2)
    if raw is None or not 0. < raw < 1.:
        return out
    raw = float(raw)
    out.update(zeta=raw, raw=raw, width_hz=2. * raw * f0)
    if window is None:
        return out
    out["window_hz"] = window.width_hz
    if window.source != "measured":
        # fallback: the line's width off the measured width, in quadrature
        w2 = out["width_hz"] ** 2 - window.width_hz ** 2
        own = float(np.sqrt(w2)) if w2 > 0 else 0.
        out["method"] = "constant"
        out["resolved"] = own >= RESOLVED_MIN * window.width_hz
        if out["resolved"]:
            out["zeta"] = own / (2. * f0)
        return out
    out["method"] = "model"
    use = (f1 is not None, f2 is not None)
    if not 1 <= i0 < len(freqs) - 1 or psd[i0 - 1] <= 0 or psd[i0 + 1] <= 0:
        return out
    lean = float(np.log(psd[i0 + 1] / psd[i0 - 1]))
    reach = max(12. * window.df, 6. * raw * fc)
    lo = max(1, int((fc - reach) / window.df))
    hi = min(len(freqs) - 1, int((fc + reach) / window.df) + 1)
    j0 = i0 - lo
    fb, model = _peak_model(window, freqs, lo, hi)

    top = raw * 1.02

    def shown(ft, zeta):
        """The plain half-height value a resonance (ft, zeta) would have
        given, read the way the measured one was."""
        p = model(ft, zeta)
        g1, g2 = _half_height(fb, p, j0)
        return _width_ratio(f0, g1, g2, use)

    def fitting(ft):
        """The damping that gives the measured width when the resonance
        sits at ft (kept inside floor..top)."""
        a, b = _Z_FLOOR, top
        v = shown(ft, a)
        if v is None or v >= raw:
            return a
        for _ in range(16):
            c = 0.5 * (a + b)
            v = shown(ft, c)
            if v is None or v > raw:
                b = c
            else:
                a = c
        return 0.5 * (a + b)

    def off(ft):
        """How far the two bins beside the top one are from the measured
        proportion, with the damping that fits at ft."""
        z = fitting(ft)
        p = model(ft, z)
        if p[j0 - 1] <= 0 or p[j0 + 1] <= 0:
            return None, z
        return float(np.log(p[j0 + 1] / p[j0 - 1])) - lean, z

    # Where between the bins the resonance sits: within 0.6 bin of the
    # highest bin. Scan, then close in. A real peak is often lopsided for
    # other reasons (a neighbour, an anti-resonance); the two side bins then
    # ask for a place outside that range, and the nearest end is taken. For
    # the wide peaks where that happens the place changes the result by a
    # few percent at most.
    grid = [fc + s * window.df for s in np.linspace(-0.6, 0.6, 13)]
    vals = [off(ft)[0] for ft in grid]
    if any(v is None for v in vals):
        return out
    best = None
    for k in range(len(grid) - 1):
        if vals[k] * vals[k + 1] > 0:
            continue
        mid = 0.5 * (grid[k] + grid[k + 1])
        if best is None or abs(mid - fc) < abs(best[2] - fc):
            best = (grid[k], grid[k + 1], mid, vals[k])
    if best is None:
        ft = grid[0] if abs(vals[0]) < abs(vals[-1]) else grid[-1]
    else:
        a, b, _mid, ga = best
        for _ in range(10):
            c = 0.5 * (a + b)
            g, _z = off(c)
            if g is None:
                return out
            if (g > 0) == (ga > 0):
                a, ga = c, g
            else:
                b = c
        ft = 0.5 * (a + b)
    zeta = fitting(ft)
    out["peak_hz"] = float(ft)
    if zeta >= raw:
        return out                     # the line cannot explain the width
    out["resolved"] = bool(zeta > 1.5 * _Z_FLOOR and
                           2. * zeta * ft >= RESOLVED_MIN * window.width_hz)
    if out["resolved"]:
        out["zeta"] = float(zeta)
    return out


# -- what a shaper leaves at the main peak (0.41.0) ------------------------------
# The firmware's "vibrations %" is one figure for the whole spectrum, and
# each firmware works it out in its own way. It can be low while the shaper
# sits well off the largest resonance (2026-12-19, Kalico, Y: a row at 0.5 %
# overall that leaves a tenth of the main peak). So MotionCal also works out,
# for every row, one figure that means the same on every firmware: a single
# resonance at the main peak, with the measured damping, is driven through
# the shaper exactly as the installed firmware defines it (KlipperFit.
# impulses, built with the damping the shaper would be given); what is left
# of the vibration, against no shaper, is the textbook residual-vibration
# ratio (Singer and Seering; shapers.residual_vibration). It is averaged
# over the peak's frequency -+ PEAK_BAND_PCT, so that the half bin by which
# a spectrum can misplace a peak does not decide anything.
#
# It is one resonance only: it says nothing about the other peaks. That is
# what the firmware's own figure is for; the two are shown side by side.
def left_at_peak(kfit, name, freq, design_damping, peak_hz, zeta,
                 band_pct=shaper_pick.PEAK_BAND_PCT, points=21):
    """Percent of the main resonance's vibration the shaper leaves (see
    above), or None when it cannot be worked out."""
    from . import shapers
    if not peak_hz or peak_hz <= 0:
        return None
    imp = kfit.impulses(name, freq, design_damping)
    if imp is None:
        return None
    z = zeta if zeta and 0. < zeta < 1. else kfit.defs.DEFAULT_DAMPING_RATIO
    z = min(max(float(z), 0.005), 0.5)
    b = band_pct / 100.
    fr = np.linspace(peak_hz * (1. - b), peak_hz * (1. + b), points)
    try:
        v = shapers.residual_vibration(imp[0], imp[1], fr, z)
    except Exception:
        return None
    v = float(np.mean(v))
    return 100. * v if np.isfinite(v) else None


# -- what a shaper leaves after a corner, all resonances (0.41.0, third round) ---
# One peak is not enough to judge a shaper by (0.41.0 review): the largest
# peak of the spectrum can be the higher of two resonances, and a low
# resonance that is small in a spectrum of ACCELERATION can be the larger one
# on the PART. The weight of each peak follows from how the test works:
#
# 1. Take one resonance: frequency f, damping z, and the share g of the
#    toolhead's motion that goes through it.
# 2. A corner changes the axis' speed at once by the square corner velocity
#    v. That leaves the resonance swinging with the amplitude g v / (2 pi f)
#    (the closed form for a velocity step; z is small). So on the part:
#       ringing  ~  g / f                                               (a)
# 3. In the sweep the commanded acceleration grows with the frequency
#    (acceleration per Hz x f). At its own frequency the resonance magnifies
#    it g / (2 z) times, so the sensor sees an acceleration ~ g f / (2 z).
#    The sweep spends the same time on every Hz, so the power spectrum there
#    is ~ (g f / 2 z)^2.
# 4. The firmware then divides the spectrum by the frequency ("power,
#    normalized"). The peak's height is  h ~ g^2 f / (4 z^2),  so
#       g  ~  2 z sqrt(h / f)                                           (b)
# 5. (b) in (a):   ringing  ~  z x sqrt(h) x f^-1.5.
# 6. A narrow peak is shown lower and wider than it is, spread by the
#    spectrum's own line; the area stays. With the damping read before (raw)
#    and after (z) that line is taken out, the true height is h x raw / z.
#
# So   weight = z x sqrt(h x raw / z) x f^-1.5,   scaled to a sum of 1, and
#      left after a corner = sum of weight x what the shaper leaves there,
# the most the resonances' ringing can add up to, against no shaper.
# (For the corner's braking instead of its speed jump the exponent is -2.5:
# lower resonances count even more. On the test plants both give the same
# rows but for one or two; the speed jump is what the time simulation the
# figure was checked against uses.)
#
# What it cannot see: a broad resonance hidden under a sharp one, a low
# resonance under PEAK_MARK of the main peak, anything outside the sweep, and
# resonances that act on each other: each peak is taken as one resonance of
# its own.
def ringing_peaks(freqs, psd, peaks, main, zeta, window=None):
    """The peaks a shaper is judged at and how much each counts:
    [{"freq", "rel" (height against the main peak), "damping", "measured"
    (its own damping could be read; otherwise the main peak's is used),
    "weight" (shares, sum 1), "significant", "main"}], by frequency.

    freqs, psd: the normalised spectrum; peaks: find_peaks() with the marks
    fit() adds: a peak above the sweep or at its very end is left out.
    main, zeta: the main peak and the damping used for it."""
    use = [p for p in peaks
           if not p.get("above_sweep") and not p.get("at_sweep_end")]
    if main is None:
        return []
    if not any(p is main for p in use):
        use = [main]          # only a peak the sweep did not pass through
    top = float(main["psd"])
    zm = zeta if zeta and 0. < zeta < 1. else None
    out = []
    for p in use:
        own = p is main
        z = raw = None
        try:
            d = damping_detail(freqs, psd, p["freq"], window)
            z, raw = d["zeta"], d["raw"]
        except Exception:
            pass
        if own and zm:
            raw = raw if raw and z and abs(z - zm) < 1e-9 else zm
            z = zm
        measured = bool(z)
        if not z:
            z = raw = zm or 0.1
        h = float(p["psd"]) / top
        out.append({"freq": float(p["freq"]), "rel": h, "damping": float(z),
                    "measured": measured,
                    "weight": float(z * np.sqrt(h * max(raw or z, z) / z)
                                    * p["freq"] ** -1.5
                                    * (1. if own else small_peak_share(h))),
                    "significant": bool(p.get("significant")), "main": own})
    return _shares(out)


def small_peak_share(rel):
    """0.42.0: how much a peak of this height (against the main peak) counts:
    nothing at PEAK_MARK, in full from shaper_pick.PEAK_FULL on, in
    proportion in between. A peak right at the mark comes and goes from run
    to run; it must not carry its full weight the moment it is marked."""
    full = shaper_pick.PEAK_FULL
    return float(min(1., max(0., (rel - PEAK_MARK) / (full - PEAK_MARK))))


def seen_by_all(rings, allow):
    """0.42.0, two sensors on one axis: leave out of each sensor's resonances
    the small ones (under shaper_pick.SMALL_PEAK of its main peak) that not
    every other sensor marks too, within `allow` Hz. rings: [{"spots",
    "far"}], changed in place; the shares are worked out again.
    -> [{"chip", "freq", "rel"}] of what was left out."""
    out = []
    marks = [[p["freq"] for p in q["spots"] + q["far"]] for q in rings]
    for i, q in enumerate(rings):
        keep = []
        for p in q["spots"]:
            small = not p["main"] and p["rel"] < shaper_pick.SMALL_PEAK
            if small and not all(
                    any(abs(f - p["freq"]) <= allow + 1e-9 for f in m)
                    for k, m in enumerate(marks) if k != i):
                out.append({"chip": q.get("chip"), "freq": p["freq"],
                            "rel": p["rel"],
                            # 0.44.0 (finding 51): its share of that sensor's
                            # ringing after a corner before it was left out
                            "weight": float(p.get("weight") or 0.)})
            else:
                keep.append(dict(p))
        if len(keep) < len(q["spots"]):
            q["spots"] = _shares(keep)
    return out


def seen_by_one_text(alone):
    """0.44.0 (finding 51): one sentence naming every peak the two-sensor
    rule left out."""
    return ("Left out of the combined figures: %s. A resonance that one "
            "sensor alone shows can be real (a part that moves near that "
            "sensor only); each sensor's own figure is shown beside the "
            "combined one." % "; ".join(
                "a small peak at %.1f Hz (%.0f %% of the main peak) that only "
                "the %s shows, which made %.0f %% of that sensor's ringing "
                "after a corner" % (p["freq"], 100. * p["rel"], p["chip"],
                                    100. * (p.get("weight") or 0.))
                for p in alone))


def _shares(spots):
    """The weights of `spots`, scaled to a sum of 1 (in place)."""
    total = sum(s["weight"] for s in spots)
    for s in spots:
        s["weight"] = s["weight"] / total if total > 0 else 1. / len(spots)
    return spots


def left_at_each(kfit, name, freq, design_damping, spots):
    """What the shaper leaves at each of the `spots`, percent (a list, None
    where it cannot be worked out)."""
    return [left_at_peak(kfit, name, freq, design_damping, s["freq"],
                         s["damping"]) for s in spots]


def left_after_corner(each, spots):
    """The weighted sum of left_at_each(), percent, or None."""
    if not spots or any(v is None for v in each):
        return None
    return float(sum(s["weight"] * v for s, v in zip(spots, each)))


def drop_out_of_reach(spots, lefts):
    """Leave out the resonances no shaper reaches: those of which EVERY row
    leaves more than OUT_OF_REACH. lefts: left_at_each() of every row. The
    main peak always stays.
    -> (spots kept, weights scaled again; spots left out)."""
    keep, out = [], []
    for i, s in enumerate(spots):
        vs = [e[i] for e in lefts if e[i] is not None]
        far = (not s["main"] and vs
               and min(vs) > shaper_pick.OUT_OF_REACH)
        (out if far else keep).append(dict(s))
    return _shares(keep), out


def policy_for(kfit):
    """The figures the recommendation works with on this firmware. A
    firmware-specific policy goes here and nowhere else.

    Stock Klipper and Kalico main: shaper_pick.default_policy(). A firmware
    whose calibration uses the velocity estimate (Kalico bleeding edge; see
    KlipperFit.velocity_estimate): score_policy(), where the firmware's
    figure is a score and MotionCal's own figure decides. The same when it
    cannot be told what the figure is ("figure_unknown": True)."""
    try:
        kind, how = kfit.figure_basis()
    except Exception:
        kind, how = "score", None
    if kind != "score":
        return shaper_pick.default_policy()
    p = score_policy()
    if how is None:
        p["figure_unknown"] = True
    return p


# -- fit ------------------------------------------------------------------------------
def _result_row(r):
    return {"shaper": r.name, "freq": round(float(r.freq), 1),
            "vibrations_pct": round(100. * float(r.vibrs), 2),
            "smoothing": round(float(r.smoothing), 4),
            "max_accel": int(round(float(r.max_accel) / 100.) * 100),
            "score": float(r.score)}


def fit(kfit, cd, *, sweep_max, scv=5., shapers=None,
        damping=None, printer_accel=None, policy=None, judges=None,
        stock_smoothing=STOCK_UNKNOWN):
    """Klipper's find_best_shaper on calibration data cd (normalized here),
    with the search range and damping set as described above.

    damping: use this damping ratio instead of measuring it.
    policy: the recommendation's figures (default: policy_for(kfit)).
    judges: [(peak in Hz, damping), ...]: the resonances a fit is judged at,
        in place of this spectrum's own main peak. "Left at main peak" of a
        row is then the worst of them, and each row carries them all as
        "at_peaks" (0.41.0, one answer from two sensors: each sensor's main
        peak with the damping that sensor measured)."""
    if policy is None:
        policy = policy_for(kfit)
    cd.normalize_to_frequencies()
    freqs = cd.freq_bins
    psd = cd.psd_sum
    max_freq = 1.5 * sweep_max                 # Klipper's analysis range
    search_end = max(kfit.cal_mod.MAX_SHAPER_FREQ, float(sweep_max))
    rng = (freqs >= kfit.cal_mod.MIN_FREQ) & (freqs <= max_freq)
    peaks = find_peaks(freqs, psd, kfit.cal_mod.MIN_FREQ, min(max_freq,
                                                               freqs[-1]))
    # 0.41.0: the fit's range goes to 1.5 x the sweep's top frequency, as the
    # firmware's does, but nothing above the top was shaken. A peak there is
    # marked, and it is never the main peak while one inside the sweep exists.
    # The same caution for a peak in the last bin or so below the top: the
    # response may still have been rising when the sweep stopped, and the end
    # of the sweep then cuts it into a bump that is no resonance at that
    # frequency (2026-12-19, Kalico, Y: "134 Hz" with the sweep ending at
    # 135). A resonance that the sweep really passed through shows at least
    # one lower bin after it that was still shaken. 0.44.0: END_OF_SWEEP_BINS
    # is two and a half bins (about 3.9 Hz), the measured reach of that bump
    # (0.43.1 review, finding 12: a still-rising response put it 1.0 to 2.4
    # bins under the top). MotionCal's own choice.
    df = float(freqs[1] - freqs[0])
    edge = float(sweep_max) + 0.5 * df
    for p in peaks:
        p["above_sweep"] = bool(p["freq"] > edge)
        p["at_sweep_end"] = bool(not p["above_sweep"] and p["freq"]
                                 > float(sweep_max) - END_OF_SWEEP_BINS * df)
    swept = [p for p in peaks if not p["above_sweep"]]
    inside = [p for p in swept if not p["at_sweep_end"]]
    main = (max(inside or swept or peaks, key=lambda p: p["psd"])
            if peaks else None)
    # 0.44.0 (0.43.1 review, finding 12 and H5): no recommendation when there
    # is no usable signal, or when the only main peak is the bump at the end
    # of the sweep or above it. That bump is no resonance measured at its
    # frequency, so no damping is read from it either.
    finite = rng.any() and bool(np.all(np.isfinite(psd[rng])))
    top = float(psd[rng].max()) if finite else 0.
    stands = finite and top > NO_SIGNAL_RATIO * float(np.median(psd[rng]))
    no_rec = None
    if main is None or not finite or top <= 0. \
            or (top < NO_SIGNAL_TOP and not stands):
        no_rec = "no_signal"
    elif not inside:
        no_rec = "above_sweep"
    detail = None
    window = spectrum_window(kfit, freqs) if main else None
    if damping:
        z = damping
    elif main and no_rec is None:
        detail = damping_detail(freqs, psd, main["freq"], window)
        z = detail["zeta"]
    else:
        z = None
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
    # 0.44.0 (finding 45): what the installed firmware's SHAPER_CALIBRATE
    # picks from this recording, worked out exactly as it does: its own list
    # of types and frequencies, its fixed damping, no max_smoothing (unset in
    # the config). One more search; the curves are cached.
    try:
        stock = kfit.scan(cd, None, None, scv, None, max_freq,
                          stock_smoothing if stock_smoothing
                          is not STOCK_UNKNOWN else None)[0]
    except CompatError:
        raise
    except Exception:
        stock = None

    # what each row leaves at the main peak (left_at_peak), worked out once
    # per shaper and frequency
    seen, each = {}, {}
    spots = ([(float(f), zt) for f, zt in judges] if judges
             else [(main["freq"], z)] if main else [])

    def at_peak(name, freq):
        key = (str(name), round(float(freq), 3))
        if key not in seen:
            vs = [left_at_peak(kfit, name, float(freq), design_z, f, zt)
                  for f, zt in spots]
            ok = bool(vs) and not any(v is None for v in vs)
            seen[key] = round(max(vs), 1) if ok else None
            each[key] = [None if v is None else round(v, 1) for v in vs]
        return seen[key]

    # 0.41.0, third round: every resonance the sweep passed through, with how
    # much of the ringing after a corner it makes. The rows are judged by it
    # where the firmware's own figure is a score; elsewhere it only feeds the
    # line about another resonance (other_peak).
    score = policy.get("figure") == "score"
    ring = [] if judges else ringing_peaks(freqs, psd, peaks, main, z, window)
    ring, far = drop_out_of_reach(ring, [
        left_at_each(kfit, r.name, float(r.freq), design_z, ring)
        for r in all_shapers
        if base_type(r.name) in RECOMMENDABLE]) if len(ring) > 1 else (ring, [])
    lefts = {}

    def at_each(name, freq):
        key = (str(name), round(float(freq), 3))
        if key not in lefts:
            lefts[key] = left_at_each(kfit, name, float(freq), design_z, ring)
        return lefts[key]

    def after_corner(name, freq):
        """What the shaper leaves over all of them, as shown."""
        v = left_after_corner(at_each(name, freq), ring)
        return None if v is None else round(v, 1)

    def row(r):
        o = _result_row(r)
        o["at_peak_pct"] = at_peak(r.name, r.freq)
        if score and ring:
            o["after_corner_pct"] = after_corner(r.name, r.freq)
        if judges:
            o["at_peaks"] = each[(str(r.name), round(float(r.freq), 3))]
        return o
    rows = [row(r) for r in all_shapers]
    pick = row(best)
    if pick["freq"] >= search_end - 0.25:
        warnings.append("the best shaper is at the highest frequency tried "
                        "(%.0f Hz): the real resonance may be higher; sweep "
                        "further" % search_end)
    ends = [p for p in peaks if p["at_sweep_end"] and p["significant"]]
    if ends:
        warnings.append(
            "the response is still high where the sweep stops (%.0f Hz, "
            "%.0f %% of the main peak) and may still be rising: the bump "
            "there is not a resonance measured at that frequency. Run the "
            "test with a higher top frequency to see where it peaks" % (
                float(sweep_max),
                100. * ends[-1]["psd"] / main["psd"] if main else 0.))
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
                       type_picks={r.name: r for r in all_shapers},
                       at_peak=(lambda r: at_peak(r.name, r.freq))
                       if spots else None,
                       after_corner=(lambda r: after_corner(r.name, r.freq))
                       if score and ring else None,
                       peak_hz=main["freq"] if main and not judges else None,
                       policy=policy,
                       ring_left=(lambda r: after_corner(r.name, r.freq))
                       if len(ring) > 1 else None)
    # 0.44.0 (H.md also-noticed): the same warning when MotionCal's own
    # recommended row is the one at the top of the search
    rrow = next((o for o in opts if o.get("id") == rec.get("id")), None)
    if rrow is not None and rrow["freq"] >= search_end - 0.25 \
            and pick["freq"] < search_end - 0.25:
        warnings.append("the recommended shaper is at the highest frequency "
                        "tried (%.0f Hz): the real resonance may be higher; "
                        "sweep further" % search_end)
    if judges:
        for o in opts:
            o["at_peaks"] = each.get((str(o["shaper"]),
                                      round(float(o["freq"]), 3)))
    if ring:
        notes_on_peaks(opts, rec, [{"spots": ring, "far": far}],
                       lambda o: [at_each(o["shaper"], o["freq"])], score)
    shaper_pick.mark_lots_left(opts, rec, score)        # 0.42.0, a label only
    if stock is not None:
        srow = _result_row(stock)
        vs = [left_at_peak(kfit, stock.name, float(stock.freq), None, f, zt)
              for f, zt in spots]
        srow["at_peak_pct"] = (round(max(vs), 1) if vs and None not in vs
                               else None)
        if score and ring:
            v = left_after_corner(left_at_each(
                kfit, stock.name, float(stock.freq), None, ring), ring)
            srow["after_corner_pct"] = None if v is None else round(v, 1)
        add_stock_row(opts, rec, srow, design_z is None, printer_accel,
                      stock_label(stock_smoothing))
    peak_info = None
    if judges:
        peak_info = {"freq": None, "band_pct": shaper_pick.PEAK_BAND_PCT,
                     "damping": None,
                     "judges": [{"freq": f, "damping": zt} for f, zt in spots],
                     "design_damping": float(
                         design_z or kfit.defs.DEFAULT_DAMPING_RATIO)}
    elif main:
        zz = z if z and 0. < z < 1. else kfit.defs.DEFAULT_DAMPING_RATIO
        peak_info = {"freq": main["freq"],
                     "band_pct": shaper_pick.PEAK_BAND_PCT,
                     "damping": float(min(max(zz, 0.005), 0.5)),
                     "design_damping": float(
                         design_z or kfit.defs.DEFAULT_DAMPING_RATIO)}
    out = {"freqs": freqs[sel], "psd": psd[sel], "curves": curve,
            "psd_xyz": [cd.psd_x[sel], cd.psd_y[sel], cd.psd_z[sel]],
            "peaks": peaks, "main_peak": main, "damping": z,
            "damping_raw": detail["raw"] if detail else None,
            "damping_detail": detail, "at_peak": peak_info,
            "design_damping": design_z, "recommended": pick, "shapers": rows,
            "profiles": profiles, "excluded": excluded, "warnings": warnings,
            "options": opts, "recommend": rec,
            "printer_accel": printer_accel,
            "search_end": search_end, "max_freq": max_freq, "scv": scv,
            "fitted_by": kfit.flavour(),
            # 0.41.0, second round: what the firmware's own figure
            # ("vibrations_pct" in every row) is: "share" of the vibration,
            # or a "score" that is not (Kalico bleeding edge)
            "figure": policy.get("figure") or "share"}
    if ring:
        # used by combine() and score_current(); stored only where the rows
        # are judged by it ("after_corner")
        out["ringing"] = {"peaks": ring, "out_of_reach": far}
        if score:
            out["after_corner"] = {"peaks": ring, "out_of_reach": far}
    if policy.get("figure_unknown"):
        out["figure_unknown"] = True
    if stock is not None:
        out["stock"] = {"shaper": stock.name, "freq": round(float(stock.freq), 1),
                        "label": stock_label(stock_smoothing)}
    if no_rec:
        no_recommendation(out, no_rec, float(sweep_max), top)
    return out


def no_recommendation(out, kind, sweep_max, top=None):
    """0.44.0: take the recommendation off a result (in place). The rows
    stay as information, the recommended row becomes the best fit (as
    tips.mark_untrusted does), and "untrusted" carries the sentence, so the
    page, the report and the printer's own look-up treat it as no
    recommendation. kind: "above_sweep" or "no_signal"."""
    if kind == "above_sweep":
        text = ("The resonance is above the top of the sweep (%.0f Hz): the "
                "response was still rising where the sweep stopped, so no "
                "shaper is recommended and no damping is measured. Run the "
                "test with a higher top frequency." % sweep_max)
    else:
        text = ("This recording shows no usable resonance (%s), so no shaper "
                "is recommended. Check that the sensor is fixed firmly to the "
                "toolhead and that it is the one that moved, then run the "
                "test again." % ("no peak was found" if not top else
                                 "the strongest response is only %.0e; a "
                                 "sweep normally reaches 1e4 or more" % top))
    rec = out.setdefault("recommend", {})
    shaper_pick.withdraw(out)
    rec.update(no_recommendation=kind, text=text, robust_id=None,
               max_accel_id=None)
    rec.pop("traded", None)
    if isinstance(rec.get("peak"), dict):
        rec["peak"] = dict(rec["peak"], text="", better=None)
    out["untrusted"] = text
    out["design_damping"] = None
    if kind == "above_sweep":
        out["damping"] = None
        out["damping_raw"] = None
        out["damping_detail"] = None
        if out.get("at_peak"):
            out["at_peak"] = dict(out["at_peak"], damping=None)
    return out


def stock_label(max_smoothing=None):
    """R3 5: the row's label. The run says what [resonance_tester]
    max_smoothing was (a number or none set): the plain label. Otherwise the
    row is worked out with none and says so."""
    if max_smoothing is STOCK_UNKNOWN:
        return STOCK_LABEL + " (no max_smoothing set)"
    return STOCK_LABEL


def add_stock_row(opts, rec, srow, same_damping, printer_accel=None,
                  label=None):
    """0.44.0 (finding 45): put the row of what SHAPER_CALIBRATE would pick
    among the options (after the main rows), and recommend["stock_pick"].
    same_damping: the other rows were fitted with the firmware's default
    damping too (none was measured), so an equal row is the same fit."""
    twin = None
    if same_damping:
        twin = next((o for o in opts if o["shaper"] == srow["shaper"]
                     and abs(o["freq"] - srow["freq"]) < 0.06), None)
    label = label or STOCK_LABEL
    if twin is not None:
        twin["also"].append(label)
        twin["stock"] = True
        row = twin
    else:
        used = set(o.get("id") for o in opts)
        n = len(opts)
        while "o%d" % n in used:
            n += 1
        row = dict(srow)
        if row.get("score") is not None:
            # the last digits depend on how the firmware's search was cached
            row["score"] = float("%.10g" % row["score"])
        row.update(id="o%d" % n, group="stock", label=label, also=[],
                   target=None, tier="all", role=None, why=None,
                   caution=caution_for(row["shaper"]) or None,
                   meets=(printer_accel is None
                          or row["max_accel"] >= printer_accel - 50.),
                   stock=True, damping_used=None)
        at = max([i + 1 for i, o in enumerate(opts) if o.get("tier") == "main"]
                 or [0])
        opts.insert(at, row)
    main = next((o for o in opts if o.get("id") == rec.get("id")), None)
    rec["stock_pick"] = {
        "id": row["id"], "shaper": row["shaper"], "freq": row["freq"],
        "same": bool(main is not None and main["shaper"] == row["shaper"]
                     and abs(main["freq"] - row["freq"]) < 0.06)}
    return row


def _hz(f):
    return "%.1f Hz" % float(f)


def _row_name(o):
    return "%s %.1f Hz" % (str(o["shaper"]).upper(), float(o["freq"]))


def notes_on_peaks(opts, rec, sensors, at_each, score):
    """rec["other_peak"] and rec["out_of_reach"]: information beside the
    recommendation, on every firmware; neither changes it. Keys only where
    there is something to say.

    sensors: [{"chip": optional name, "spots": ringing_peaks() that count,
    "far": those no shaper reaches}]; at_each(option) -> per sensor, what
    the option leaves at each spot, percent.

    other_peak: the recommended row leaves more than OTHER_PEAK_PCT at a
    resonance other than the main peak: {"freq", "left_pct", "share" (of the
    ringing after a corner), "chip", "better": the row on offer that covers
    it ({id, shaper, freq, left_pct, smoothing}) or None, "text"}. Of several
    such resonances: the one that leaves most ringing (share x left)."""
    row = next((o for o in opts if o["id"] == rec.get("id")), None)
    far = [(s.get("chip"), p) for s in sensors for p in s["far"]]
    if far:
        near = sorted(set(round(p["freq"], 1) for _c, p in far))
        # how much of the ringing is left out with them (the sensor with most)
        share = max(sum(p.get("weight") or 0. for p in s["far"])
                    for s in sensors)
        low = min(near) <= min(q["freq"] for s in sensors for q in s["spots"]
                               if q["main"])
        rec["out_of_reach"] = {
            "freqs": near, "share": round(share, 3),
            "text": "No fit here covers the resonance at %s: each leaves more "
                    "than two thirds of it%s.%s%s" % (
                        " and ".join(_hz(f) for f in near),
                        # only where MotionCal's own figure decides
                        ", so it does not count in the choice or in \"left "
                        "after a corner\"" if score else "",
                        " By MotionCal's estimate about %.0f %% of the ringing "
                        "after a corner comes from it, and most of that "
                        "stays." % (100. * share) if share else "",
                        " A resonance that low is often the printer rocking "
                        "on its table, or something loose: look for the cause "
                        "first." if low else "")}
    if row is None:
        return
    mine = at_each(row)
    found = None
    for k, s in enumerate(sensors):
        for i, p in enumerate(s["spots"]):
            v = mine[k][i]
            if p["main"] or v is None or not (
                    p["significant"]
                    or p["weight"] >= shaper_pick.OTHER_PEAK_SHARE):
                continue
            if round(v, 1) <= shaper_pick.OTHER_PEAK_PCT:
                continue
            if found is None or v * p["weight"] > found[0]:
                found = (v * p["weight"], k, i, v, p, s.get("chip"))
    if found is None:
        return
    _c, k, i, left, p, chip = found
    line = GOOD_PCT + shaper_pick.TIE_PCT

    def good(o):
        """Good enough by the figure this firmware's rule goes by."""
        v = o.get("after_corner_pct") if score else round(
            o["vibrations_pct"], 1)
        pk = o.get("at_peak_pct")
        return v is not None and v <= line + 1e-9 and (
            pk is None or pk <= shaper_pick.PEAK_LOT + 1e-9)
    better = []
    for o in opts:
        if o is row or o.get("caution") and o.get("tier") != "main":
            continue
        e = at_each(o)
        v = e[k][i]
        if v is None or not good(o) or v > 0.5 * left \
                or round(v, 1) > shaper_pick.OTHER_PEAK_PCT:
            continue
        better.append((o.get("tier") != "main", o["smoothing"], v, o))
    b = min(better, key=lambda x: x[:3]) if better else None
    text = ("%s leaves %.0f %% of another resonance%s, at %s (by MotionCal's "
            "estimate about %.0f %% of the ringing after a corner comes from "
            "it). " % (
                _row_name(row), left,
                " that the %s sees" % chip if chip else "", _hz(p["freq"]),
                100. * p["weight"]))
    if b:
        o = b[3]
        d = round(o["smoothing"], 3) - round(row["smoothing"], 3)
        text += "%s covers it better: %.0f %% is left there, %s." % (
            _row_name(o), b[2],
            "with the same smoothing" if d == 0 else
            "with %s smoothing (%.3f mm against %.3f)" % (
                "more" if d > 0 else "less", o["smoothing"], row["smoothing"]))
    else:
        text += ("No other row here covers it and is good enough "
                 "otherwise.")
    rec["other_peak"] = {
        "freq": round(p["freq"], 1), "left_pct": round(left, 1),
        "share": round(p["weight"], 3), "chip": chip,
        "better": {"id": b[3]["id"], "shaper": b[3]["shaper"],
                   "freq": b[3]["freq"], "left_pct": round(b[2], 1),
                   "smoothing": b[3]["smoothing"]} if b else None,
        "text": text}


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


class _Ladder(object):
    """What the choosing functions below get from choose():

    policy         the figures (shaper_pick.default_policy(), or a firmware's)
    who            "Klipper" or "Kalico": whose fit the rows are
    printer_accel  the printer's max_accel, or None
    peak_hz        the main peak, or None
    curves         {type: [result at every frequency the firmware tried]}
    type_picks     {type: the firmware's own pick for that type}
    firmware_pick  {"shaper", "freq"}: the firmware's overall pick
    candidates     [(type, result)]: all of curves, flat
    fams           [(title, the version put forward, [versions])] of the
                   recommended types that were fitted, in list order
    flat           [(index into fams, result)]: every version in list order
    peak(r)        what a fit leaves at the main peak, % (None: not known)
    judge(r)       the figure a score firmware's rule goes by, %: what the
                   fit leaves after a corner, all resonances (where()
                   "after a corner"), or, when only the main peak was worked
                   out, peak(r) ("at the main peak")
    barred(r)      two sensors: the firmware scores the fit badly on one of
                   them, so it is no candidate
    left(r)        the firmware's own figure for a fit, %, as shown
    smoothing(r)   a fit's smoothing as shown (mm)
    standing(r)    "clear", "tie" or "over" against the line
    fine(r)        leaves PEAK_LOT or less at the main peak (or unknown)
    good(r)        good enough by the plain line and under the cap
    settle(seq, pool=None), stand_in(r, pool): see choose()
    best_at(accel, pool): the lowest-vibration (type, result) of pool that
                   still reaches accel, or None
    row(r)         the result as a table row (dict), reaches(row),
    thousands(n)   "20,000"
    A result r has name, freq, vibrs, smoothing, max_accel, score."""


def choose_recommended(c, pool=None):
    """THE place where the recommended row is chosen.

    Called twice by choose(): first with the list alone, then with `pool`,
    the rows on offer (dicts with shaper, freq, at_peak_pct, smoothing ...),
    so that a candidate that leaves a lot at the main peak can give way to
    its stand-in. A policy puts its own function in its place with
    policy["recommended"]; it may ignore pool.

    -> {"at": index into c.fams of the chosen type (None: nothing fitted),
        "chosen": the result (None: nothing fitted),
        "none_good": True when no type is good enough,
        "weighed": [(type index, result)] set side by side at the main peak,
        "moved_from": the candidate the chosen one stands in for, or None,
        "why": optional: the row's sentence; without it choose() writes it}"""
    got = c.settle(c.flat, pool)
    if got is not None:
        return {"at": got[0], "chosen": got[1], "none_good": False,
                "weighed": got[2], "moved_from": got[3]}
    if not c.fams:
        return {"at": None, "chosen": None, "none_good": True,
                "weighed": [], "moved_from": None}
    # None is good enough: the lowest vibration, but a type further down
    # the list (more smoothing) must leave at least LATER_BY points less
    # than the one before it to be taken, so that 3HUMP_EI is not
    # recommended over EI for a fraction of a point (MotionCal's choice).
    at = 0
    for i in range(1, len(c.fams)):
        if c.left(c.fams[i][1]) <= c.left(c.fams[at][1]) - LATER_BY + 1e-9:
            at = i
    return {"at": at, "chosen": c.fams[at][1], "none_good": True,
            "weighed": [], "moved_from": None}


def less_soft(c, d):
    """0.42.0: the pick, unless it is needlessly soft (shaper_pick, above
    SOFT_HALF, has the reason and the figures).

    d: what the choosing function returned. Compared by the figure that
    function goes by: the firmware's share of the vibration (c.left), or on
    a firmware whose figure is a score what is left after a corner
    (c.judge). Only listed types that leave PEAK_LOT or less at the main
    peak and that the firmware does not bar or score badly. -> d itself, or a new one with "why", "steps" and "traded" {"from":
    {shaper, freq, left, at_peak_pct, smoothing}, "left", "smoothing"}."""
    first = d.get("chosen")
    score = c.policy.get("figure") == "score"
    fig = c.judge if score else c.left
    if first is None or fig(first) is None or c.peak(first) is None:
        return d
    sp = shaper_pick
    pool = []
    own = [r for _i, r in c.flat]
    for name, r in c.candidates + [(r.name, r) for r in own]:
        if not recommendable(name) or c.barred(r) or (
                score and 100. * float(r.vibrs) > sp.BOTH_SCORE_MAX + 1e-9):
            continue
        v, p = fig(r), c.peak(r)
        if v is None or p is None or p > sp.PEAK_LOT + 1e-9 \
                or v > sp.SOFT_MAX + 1e-9:
            continue
        pool.append((v, c.smoothing(r), r, any(r is q for q in own)))
    guard = getattr(c, "leaves_more", None) or (lambda _a, _b: False)
    ring = getattr(c, "ring", None)

    def traded_ok(r):
        """0.44.0: the trade 0.42.0 made on purpose stays: a fit with half
        the smoothing may leave up to SOFT_PTS more over all resonances
        than the first pick (measured from the first pick, so several
        steps cannot add up to more)."""
        if ring is None:
            return True
        a, b0 = ring(r), ring(first)
        return a is None or b0 is None or a <= b0 + sp.SOFT_PTS + 1e-9
    now = first
    while True:
        v0, s0 = fig(now), c.smoothing(now)
        if s0 <= sp.SOFT_FROM + 1e-9:
            break
        ok = [x for x in pool if
              (x[1] <= sp.SOFT_HALF * s0 + 1e-9
               and x[0] <= v0 + sp.SOFT_PTS + 1e-9
               and traded_ok(x[2]))
              # 0.44.0 (finding 39): the other way in never goes to a fit
              # that leaves more over all resonances than the pick
              or (x[3] and base_type(x[2].name) != base_type(now.name)
                  and x[1] <= sp.SOFT_SAME * s0 + 1e-9
                  and x[0] <= GOOD_PCT + 1e-9
                  and not guard(x[2], now))]
        if not ok:
            break
        # the least left; equal: the less smoothing (each step takes away a
        # quarter of the smoothing or more, so this ends)
        now = min(ok, key=lambda x: (x[0], x[1]))[2]
    if now is first:
        return d
    a, b = c.smoothing(first), c.smoothing(now)
    hz = lambda r: "%s %.1f Hz" % (str(r.name).upper(), float(r.freq))
    where = " after a corner" if score else ""
    why = ("Leaves %.1f %%%s, %.1f %% at the main peak. %s leaves %.1f %% but "
           "rounds corners %.1f times as much (%.3f mm against %.3f)." % (
               fig(now), where, c.peak(now), hz(first), fig(first),
               a / b if b else 0., a, b))
    if d.get("none_good"):
        why += (" No recommended type gets under %g %% here; look for a "
                "mechanical cause." % GOOD_PCT)
    at = next((i for i, (_t, _m, rs) in enumerate(c.fams)
               if any(base_type(r.name) == base_type(now.name) for r in rs)),
              d.get("at"))
    return {"at": at, "chosen": now, "none_good": bool(d.get("none_good")),
            "weighed": [],
            "moved_from": None, "why": why,
            "steps": list(d.get("steps") or []) + [
                {"from": first.name, "to": now.name,
                 "why": "%s rounds corners %.1f times as much for %.1f points "
                        "less%s" % (hz(first), a / b if b else 0.,
                                    max(0., fig(now) - fig(first)), where)}],
            "traded": {"from": {"shaper": first.name,
                                "freq": round(float(first.freq), 1),
                                "left": fig(first),
                                "at_peak_pct": c.peak(first),
                                "smoothing": a},
                       "left": fig(now), "smoothing": b,
                       "none_good": bool(d.get("none_good"))}}


def choose_robust(c, at, chosen):
    """The "More robust" row: the next type down the list, in the version
    that type puts forward. -> (result, sentence) or None.
    policy["robust"] replaces it."""
    if at is None or at + 1 >= len(c.fams):
        return None
    r2 = c.fams[at + 1][1]
    up = str(r2.name).upper()
    if c.peak(r2) is not None and not c.fine(r2):
        return r2, ("%s is the next type in the list, but this fit leaves "
                    "%.1f %% at the main peak." % (up, c.peak(r2)))
    return r2, "%s: more forgiving if the resonance shifts%s." % (
        up, "; more smoothing"
        if c.row(r2)["smoothing"] > c.row(chosen)["smoothing"] else "")


def choose_max_accel(c, chosen):
    """The "Reaches your max_accel" row, its choice and its sentence in one
    place: the recommended TYPE's lowest-vibration fit (by the firmware's
    own figure) that still reaches the printer's max_accel, only when the
    recommended row does not. -> (result, sentence) or None.

    The sentence quotes the firmware's figure as "leaves N %". That is what
    stock Klipper's figure means. On a firmware whose figure is a score and
    not a share (Kalico bleeding edge says so in its own code) both the
    choice and the wording need that firmware's own function:
    policy["max_accel"] replaces this one."""
    if not c.printer_accel or c.reaches(c.row(chosen)):
        return None
    keep = c.best_at(c.printer_accel,
                     [x for x in c.candidates if x[0] == chosen.name])
    if keep is None:
        return None
    r = keep[1]
    lots = c.peak(r) is not None and not c.fine(r)
    return r, "%s set %s: reaches %s mm/s\u00b2, leaves %.1f %%%s." % (
        str(chosen.name).upper(),
        "higher" if c.row(r)["freq"] > c.row(chosen)["freq"] else "differently",
        c.thousands(c.printer_accel), c.left(r),
        " (%.1f %% at the main peak)" % c.peak(r) if lots else "")


# -- a firmware whose own figure is a score (0.41.0, second round) --------------
# Kalico bleeding edge. Why and what: motioncal/shaper_pick.py (above
# ACCEL_PEAK_MAX) and development notes 0.41.0, KALICO2. The rows stay the
# firmware's own fits; only which of them MotionCal puts forward, and the
# words, are decided here. Stock Klipper and Kalico main never get here
# (policy_for).
def score_policy():
    """default_policy() with the three choosing functions below."""
    p = shaper_pick.default_policy()
    p.update(figure="score", rule=shaper_pick.RULE_LEAST_SMOOTHING,
             recommended=choose_recommended_by_peak,
             robust=choose_robust_own_pick,
             max_accel=choose_max_accel_by_peak,
             accel_peak_max=shaper_pick.ACCEL_PEAK_MAX)
    return p


def _peak_standing(c, r):
    """"clear" (clearly under the line), "tie" (within TIE_PCT of it) or
    "over", by the figure the rule goes by (c.judge: what the fit leaves
    after a corner, all resonances; or at the main peak); None: not known."""
    p = c.judge(r)
    if p is None:
        return None
    tie = c.policy["tie_pct"]
    if p <= GOOD_PCT - tie + 1e-9:
        return "clear"
    return "tie" if p <= GOOD_PCT + tie + 1e-9 else "over"


def _shown_smoothing(c, r):
    """Smoothing as the tables show it (mm, three decimals), for the words
    "more / less / the same smoothing". The rule itself compares smoothing
    as it is stored (c.smoothing: four decimals, 0.1 um), which is what the
    0.41.0 investigation's evaluation of this rule did."""
    return round(c.smoothing(r), 3)


def _same_fit(a, b):
    return a is b or (a is not None and b is not None and a.name == b.name
                      and abs(float(a.freq) - float(b.freq)) < 0.06)


def _own_pick(c):
    """The firmware's overall pick as a result, or None."""
    fp = c.firmware_pick or {}
    name = fp.get("shaper")
    if name is None:
        return None
    own = (c.type_picks or {}).get(name)
    pool = (list(own) if isinstance(own, list) else [own]) + [
        r for n, r in c.candidates if n == name]
    for r in pool:
        if r is not None and abs(float(r.freq) - float(fp["freq"])) < 0.06:
            return r
    return None


def choose_recommended_by_peak(c, pool=None):
    """The recommended row on a firmware whose figure is a score.

    Candidates: each listed type's own fit, classic and smooth version
    (c.flat). Good enough: GOOD_PCT (5 %) or less left after a corner, all
    resonances of the sweep together (c.judge; the main peak alone where no
    more was worked out).

    1. Of the good-enough fits the one with the least smoothing (equal
       smoothing: the earlier type, then the classic version). When no fit
       is at the line or under it, the least smoothing of those at most
       TIE_PCT above it ("on the line").
    2. The firmware's own pick takes its place when it is good enough,
       smooths no more and leaves no more than that one plus OWN_PICK_BY
       (1 point). Never ZV or SMOOTH_ZV, and never a type MotionCal
       marks "not recommended" (SMOOTH_ZVD_EI, SMOOTH_SI): those can be "More
       robust".
    3. No listed type good enough: the firmware's own pick when it is good
       enough; otherwise the fit that leaves least, and the sentence says to
       look for a mechanical cause.
    4. No fit can be judged (no main peak, or a shaper definition of an
       unknown shape): the firmware's own pick, and the sentence says so.

    Same return value as choose_recommended, always with "why" and "steps";
    pool is not used (the rows are already judged by what they leave)."""
    who = c.who
    at_ = c.where()

    def up(r):
        return str(r.name).upper()

    def hz(r):
        return "%s %.1f Hz" % (up(r), float(r.freq))

    def index_of(r):
        for i, x in c.flat:
            if x is r:
                return i
        return None

    def done(r, none_good, why, steps=()):
        return {"at": index_of(r) if r is not None else None, "chosen": r,
                "none_good": none_good, "weighed": [], "moved_from": None,
                "why": why, "steps": list(steps)}

    fw = _own_pick(c)
    fw_ok = (fw is not None
             and shaper_pick.base_type(fw.name) not in shaper_pick.ZV_FAMILY)
    order = sorted(c.flat, key=lambda x: (
        c.smoothing(x[1]), x[0], str(x[1].name).startswith("smooth_")))
    def good(r):
        return c.judge(r) is not None and c.judge(r) <= GOOD_PCT + 1e-9

    judged = [r for _i, r in order if c.judge(r) is not None]
    chosen = next((r for r in judged if good(r)), None)
    if chosen is None:
        chosen = next((r for r in judged if _peak_standing(c, r) == "tie"),
                      None)
    steps = [(r, "%s leaves %.1f %% %s, above %g %%" % (
                 hz(r), c.judge(r), at_, GOOD_PCT))
             for r in judged[:len(judged) if chosen is None
                             else judged.index(chosen)]]
    if chosen is not None:
        if not good(chosen):
            why = ("%s leaves %.1f %% %s, on the %g %% line, "
                   "and rounds corners least." % (
                       up(chosen), c.judge(chosen), at_, GOOD_PCT))
        else:
            why = ("%s leaves %.1f %% %s and smooths least of "
                   "the fits at %g %% or less." % (
                       up(chosen), c.judge(chosen), at_, GOOD_PCT))
        if (fw_ok and not _same_fit(fw, chosen)
                and shaper_pick.base_type(fw.name) not in shaper_pick.LIMITED
                and (good(fw) or (not good(chosen)
                                  and _peak_standing(c, fw) == "tie"))
                and c.smoothing(fw) <= c.smoothing(chosen) + 1e-9
                and c.judge(fw) <= c.judge(chosen)
                + shaper_pick.OWN_PICK_BY + 1e-9):
            steps.append((chosen, "%s's own pick %s leaves %.1f %% %s "
                                  "with no more smoothing" % (
                                      who, hz(fw), c.judge(fw), at_)))
            why = ("%s's own choice: leaves %.1f %% %s, no "
                   "more smoothing than %s." % (who, c.judge(fw), at_,
                                                up(chosen)))
            chosen = fw
        return done(chosen, False, why, [
            {"from": r.name, "to": chosen.name, "why": w} for r, w in steps])
    if fw_ok and _peak_standing(c, fw) in ("clear", "tie"):
        return done(fw, True, "No listed type gets to %g %% %s; "
                    "%s's own choice leaves %.1f %%." % (
                        GOOD_PCT, at_, who, c.judge(fw)),
                    [{"from": r.name, "to": fw.name, "why": w}
                     for r, w in steps])
    if fw_ok and c.judge(fw) is not None \
            and not any(_same_fit(fw, r) for r in judged):
        judged.append(fw)
    if judged:
        # the one that leaves least; equal: the less smoothing, then the
        # order of the list
        chosen = min(judged, key=lambda r: (c.judge(r), c.smoothing(r)))
        return done(chosen, True, "No fit gets to %g %% %s "
                    "(%s: %.1f %%); look for a mechanical cause." % (
                        GOOD_PCT, at_, up(chosen), c.judge(chosen)),
                    [{"from": r.name, "to": chosen.name, "why": w}
                     for r, w in steps if r is not chosen])
    if fw is not None:
        return done(fw, True, "The fits could not be judged at the main "
                    "peak here; this is %s's own choice." % who)
    return done(None, True, None)


def choose_robust_own_pick(c, at, chosen):
    """"More robust" on a firmware whose figure is a score: the firmware's
    own pick, when it is another row than the recommended one and leaves no
    more than that one plus OWN_PICK_BY (1 point) by the figure the rule goes
    by: with a second resonance it can leave a good deal more, and is then
    not the more robust of the two (it stays in the list, and the line about
    the firmware's own pick names it). Never ZV or SMOOTH_ZV.
    -> (result, sentence) or None."""
    fw = _own_pick(c)
    if fw is None or chosen is None or _same_fit(fw, chosen) \
            or shaper_pick.base_type(fw.name) in shaper_pick.ZV_FAMILY:
        return None
    a, b = _shown_smoothing(c, fw), _shown_smoothing(c, chosen)
    sm = ("more smoothing" if a > b else "less smoothing" if a < b
          else "the same smoothing")
    p, q = c.judge(fw), c.judge(chosen)
    if p is None:
        return fw, "%s's own choice; %s." % (c.who, sm)
    if q is not None and p > q + shaper_pick.OWN_PICK_BY + 1e-9:
        return None
    if _peak_standing(c, fw) == "over":
        return fw, ("%s's own choice, but this fit leaves %.1f %% %s." % (
            c.who, p, c.where()))
    return fw, "%s's own choice: leaves %.1f %% %s; %s." % (
        c.who, p, c.where(), sm)


def choose_max_accel_by_peak(c, chosen):
    """"Reaches your max_accel" on a firmware whose figure is a score: of
    the recommended TYPE's fits that reach the printer's max_accel, the one
    that leaves least after a corner, all resonances (equal: the less
    smoothing), and only when that is ACCEL_PEAK_MAX (10 %) or less.
    -> (result, sentence); (None, sentence) when no such fit is worth
    offering (the sentence goes under the table); None when the
    recommended row reaches max_accel itself."""
    if chosen is None or not c.printer_accel or c.reaches(c.row(chosen)):
        return None
    up = str(chosen.name).upper()
    limit = c.policy.get("accel_peak_max") or shaper_pick.ACCEL_PEAK_MAX
    reach = [r for n, r in c.candidates if n == chosen.name
             and not c.barred(r)
             and float(r.max_accel) >= c.printer_accel]
    judged = [r for r in reach if c.judge(r) is not None]
    if not judged:
        if any(n == chosen.name and c.barred(r)
               and float(r.max_accel) >= c.printer_accel
               for n, r in c.candidates):
            return None, ("The %s fits that reach it score above %g on one "
                          "of the recordings, so none is offered." % (
                              up, shaper_pick.BOTH_SCORE_MAX))
        return None, "No %s fit that was tried reaches it." % up
    r = min(judged, key=lambda q: (c.judge(q), c.smoothing(q)))
    if c.judge(r) > limit + 1e-9:
        return None, ("No %s fit that reaches %s mm/s\u00b2 leaves %g %% or "
                      "less %s (the best leaves %.1f %%), so "
                      "none is offered." % (up, c.thousands(c.printer_accel),
                                            limit, c.where(), c.judge(r)))
    return r, "%s set %s: reaches %s mm/s\u00b2, leaves %.1f %% %s." % (
        up, "higher" if float(r.freq) > float(chosen.freq) else "differently",
        c.thousands(c.printer_accel), c.judge(r), c.where())


def options(curves, klipper_pick, printer_accel=None, who="Klipper",
            type_picks=None, **kw):
    """The list of choices only (see choose())."""
    return choose(curves, klipper_pick, printer_accel, who, type_picks,
                  **kw)[0]


def choose(curves, klipper_pick, printer_accel=None, who="Klipper",
           type_picks=None, at_peak=None, peak_hz=None, policy=None,
           after_corner=None, ring_left=None):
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

    0.41.0, only when at_peak is given (at_peak(result) -> what that fit
    leaves at the main peak, in percent, or None; see left_at_peak). Without
    it everything above holds unchanged.

    * Every row carries "at_peak_pct".
    * The line is softened. A candidate within TIE_PCT of the line (4.5
      to 5.5 %) is "on the line"; 4.5 % or less is clearly under it. Going
      down the list, the candidates on the line are collected up to and
      including the first one clearly under it, and are taken in that
      order: the first that leaves PEAK_LOT (6 %) or less at the main peak.
      When none does: the one that leaves least there (a later one only
      when it leaves PEAK_TIE_BY less). The same holds between the classic
      and the smooth version of one type.
    * The main peak counts. A candidate that leaves more than PEAK_LOT at
      the main peak, while another row on offer leaves PEAK_MUCH_LESS
      (half) of that or less with no more smoothing, gives way to its
      stand-in: the candidate of the list that is good enough (under or on
      the line), leaves PEAK_LOT or less at the main peak and smooths least,
      and no more than it. Without such a stand-in a candidate clearly under
      the line stays, and recommend["peak"]["text"] names the row that does
      better at the main peak. A fit with more smoothing is never taken for
      this reason.
    * recommend["peak"]: {"freq": the main peak, "left_pct": what the
      recommended row leaves there, "lot": whether that is more than
      PEAK_LOT, "moved_from": the candidate a stand-in was taken for
      ({shaper, freq, at_peak_pct, smoothing}) or None, "better": when
      "lot", the row that leaves least there ({id, shaper, freq,
      at_peak_pct, smoothing, more_smoothing}) or None, "text": one plain
      sentence or two, or ""}.

    after_corner: (0.41.0, third round; only where the firmware's figure is a
    score) after_corner(result) -> what the fit leaves after a corner over
    all the resonances of the sweep, in percent. Every row then carries it
    as "after_corner_pct", and the score policy's rule goes by it.

    policy: the figures above (shaper_pick.default_policy()); with
    "peak_cap" a candidate that leaves more than that at the main peak is
    never good enough.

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

    Ties go to the lower smoothing. Duplicates are merged.

    ring_left: (0.44.0, finding 39) ring_left(result) -> what the fit leaves
    after a corner over ALL the resonances of the sweep (MotionCal's own
    estimate, on every firmware), or None. The two rules that move the
    recommendation away from the list's choice (the stand-in for the main
    peak, and "needlessly soft") may then move it only to a fit that leaves
    no more by that estimate (as shown, one decimal); otherwise the
    candidate stays. The owner's decision, 24 December 2026."""
    pol = dict(shaper_pick.default_policy())
    pol.update(policy or {})
    # the firmware's figure is a score, not a share of the vibration
    score = pol.get("figure") == "score"
    cand = [(name, r) for name, res in curves.items() for r in res]

    def peak(r):
        """What a fit leaves at the main peak, as shown (one decimal)."""
        if at_peak is None:
            return None
        try:
            v = at_peak(r)
        except Exception:
            return None
        return None if v is None else round(float(v), 1)

    def corner(r):
        """What a fit leaves after a corner, as shown (one decimal)."""
        try:
            v = after_corner(r)
        except Exception:
            return None
        return None if v is None else round(float(v), 1)

    def result_row(r):
        row = _result_row(r)
        row["at_peak_pct"] = peak(r)
        if after_corner is not None:
            row["after_corner_pct"] = corner(r)
        return row

    def reaches(row):
        return (printer_accel is None
                or row["max_accel"] >= printer_accel - 50.)

    def best(pool):
        return min(pool, key=lambda c: (round(float(c[1].vibrs), 4),
                                        float(c[1].smoothing)))

    def best_at(tgt, pool=cand):
        ok = [c for c in pool if float(c[1].max_accel) >= tgt]
        return best(ok) if ok else None

    def own(name):
        """A type's own fit(s). One per type from one recording; with
        several sensors (combine) a list: the fit from each sensor, which
        the choosing treats as versions of the type, like the classic and
        the smooth one."""
        r = (type_picks or {}).get(name)
        if r is not None:
            # (a firmware result is itself a named tuple: only a list
            # means several fits)
            return list(r) if isinstance(r, list) else [r]
        pool = curves.get(name) or []
        return [min(pool, key=lambda q: float(q.score))] if pool else []

    def is_smooth(r):
        return str(r.name).startswith("smooth_")

    def smooth_of(r):
        return round(float(r.smoothing), 4)

    cap = pol.get("peak_cap")

    def capped(r):
        return cap is not None and peak(r) is not None and peak(r) > cap

    def good(r):
        """Good enough by the plain line (0.40.2), and under the cap."""
        return good_enough(r) and not capped(r)

    def standing(r):
        """"clear" (clearly under the line), "tie" (on it) or "over".
        Without a main-peak figure there is nothing to settle a tie with:
        the plain line decides, as before 0.41.0."""
        if capped(r):
            return "over"
        left = _left(r)
        if peak(r) is None:
            return "clear" if left <= GOOD_PCT + 1e-9 else "over"
        if left <= GOOD_PCT - pol["tie_pct"] + 1e-9:
            return "clear"
        return "tie" if left <= GOOD_PCT + pol["tie_pct"] + 1e-9 else "over"

    def by_smoothing(rs):
        return sorted(rs, key=lambda r: (smooth_of(r), is_smooth(r)))

    def fine(r):
        return peak(r) is None or peak(r) <= pol["peak_lot"] + 1e-9

    def ring(r):
        """What a fit leaves after a corner over all resonances, as shown."""
        if ring_left is None:
            return None
        try:
            v = ring_left(r)
        except Exception:
            return None
        return None if v is None else round(float(v), 1)

    def leaves_more(other, r):
        """0.44.0: `other` leaves more over all resonances than `r`."""
        a, b = ring(other), ring(r)
        return a is not None and b is not None and a > b + 1e-9

    def stand_in(r, pool):
        """For a candidate that leaves a lot at the main peak: when a row of
        `pool` (the rows on offer) leaves PEAK_MUCH_LESS of that or less
        with no more smoothing, the candidate of the list that is good
        enough, leaves PEAK_LOT or less at the main peak and smooths least,
        and no more than r (equal smoothing: the earlier in the list):
        (type index, result). Otherwise None."""
        pr = peak(r)
        shown = [o for o in pool
                 if not (o["shaper"] == r.name
                         and abs(o["freq"] - float(r.freq)) < 0.06)
                 and o.get("at_peak_pct") is not None
                 and o["at_peak_pct"] <= pol["peak_much_less"] * pr + 1e-9
                 and o["smoothing"] <= smooth_of(r) + 1e-9]
        if not shown:
            return None
        ok = [(i, c) for i, c in flat
              if c is not r and standing(c) != "over" and peak(c) is not None
              and fine(c) and smooth_of(c) <= smooth_of(r) + 1e-9]
        b = min(ok, key=lambda x: smooth_of(x[1])) if ok else None
        if b is not None and leaves_more(b[1], r):
            return None         # 0.44.0 (finding 39): the candidate stays
        return b

    def settle(seq, pool=None):
        """From candidates [(type index, r)] in list order: those on the line
        are collected up to and including the first one clearly under it.
        Of those, in order, the first that leaves PEAK_LOT or less at the
        main peak; with `pool`, one that leaves more gives way to its
        stand-in when it has one (stand_in). When that settles nothing: the
        one that leaves least at the main peak (a later one only when it
        leaves PEAK_TIE_BY less).
        -> (type index, r, the candidates weighed when more than the plain
        order decided, the candidate a stand-in was taken for or None), or
        None when no candidate is good enough."""
        group = []
        for i, r in seq:
            st = standing(r)
            if st == "over":
                continue
            group.append((i, r))
            if st == "clear":
                break
        if not group:
            return None
        weighed = group if len(group) > 1 else []
        for i, r in group:
            if fine(r):
                return i, r, weighed, None
            if pool is not None:
                b = stand_in(r, pool)
                if b is not None:
                    return b[0], b[1], [], r
        at = 0                          # none is fine: the least at the main peak
        for k in range(1, len(group)):
            if peak(group[k][1]) <= peak(group[at][1]) - pol["peak_tie_by"] + 1e-9:
                at = k
        return group[at][0], group[at][1], weighed, None

    def member(rs):
        """The version of one type to put forward (see the docstring)."""
        got = settle([(0, r) for r in by_smoothing(rs)])
        if got is not None:
            return got[1]
        return min(rs, key=lambda r: (_left(r), smooth_of(r), is_smooth(r)))

    fams = []                   # (title, the version put forward, [versions])
    flat = []                   # every version in list order: (type index, r)
    for title, members in FAMILIES:
        rs = [r for n in members for r in own(n)]
        if rs:
            fams.append((title, member(rs), rs))
            for r in by_smoothing(rs):
                flat.append((len(fams) - 1, r))

    def name_hz(r):
        return "%s %.1f Hz" % (str(r.name).upper(), float(r.freq))

    # What the three choosing functions (choose_recommended, choose_robust,
    # choose_max_accel, or a policy's own in their place) work with.
    ctx = _Ladder()
    ctx.policy, ctx.who, ctx.printer_accel, ctx.peak_hz = pol, who, printer_accel, peak_hz
    ctx.curves, ctx.type_picks, ctx.firmware_pick = curves, type_picks, klipper_pick
    ctx.candidates = cand             # [(type name, result)] at every frequency tried
    ctx.fams, ctx.flat = fams, flat
    ctx.peak, ctx.left, ctx.smoothing = peak, _left, smooth_of
    ctx.judge = peak if after_corner is None else corner
    ctx.ring, ctx.leaves_more = ring, leaves_more
    ctx.where = lambda: ("at the main peak" if after_corner is None
                         else "after a corner")
    ctx.barred = lambda r: bool(getattr(r, "barred", False))
    ctx.standing, ctx.fine, ctx.good = standing, fine, good
    ctx.settle, ctx.stand_in, ctx.best_at = settle, stand_in, best_at
    ctx.row, ctx.reaches, ctx.thousands = result_row, reaches, _th
    pick_recommended = pol.get("recommended") or choose_recommended
    pick_robust = pol.get("robust") or choose_robust
    pick_max_accel = pol.get("max_accel") or choose_max_accel

    def build(d):
        at, chosen, none_good = d["at"], d["chosen"], d["none_good"]
        tied, moved_from = d.get("weighed") or [], d.get("moved_from")
        out = []

        def add(group, label, name, r, target=None):
            row = result_row(r)
            for o in out:    # the same shaper within 1.5 Hz and 0.3 points: one row
                if o["shaper"] == row["shaper"] and abs(o["freq"] - row["freq"]) < 1.5 \
                        and abs(o["vibrations_pct"] - row["vibrations_pct"]) < 0.3 \
                        and (target is None or o["max_accel"] >= target - 50.):
                    # 0.44.0 (H.md also-noticed): never a label the row does
                    # not meet (an acceleration it does not reach)
                    o["also"].append(label)
                    return o
            row.update(id="o%d" % len(out), group=group, label=label, also=[],
                       target=target, tier="all", role=None, why=None,
                       caution=caution_for(row["shaper"]) or None,
                       meets=reaches(row))
            out.append(row)
            return row

        def add_main(role, r, why, target=None):
            row = result_row(r)
            for o in out:                    # main rows: only the very same fit
                if o["shaper"] == row["shaper"] and abs(o["freq"] - row["freq"]) < 0.06:
                    return o
            row.update(id="o%d" % len(out), group="recommended",
                       label=ROLE_LABEL[role], also=[], target=target,
                       tier="main", role=role, why=why,
                       # only a type Kalico's documentation says little
                       # about, which can be Kalico's own pick; None for
                       # every listed type
                       caution=shaper_pick.limited_note(row["shaper"]),
                       meets=reaches(row))
            out.append(row)
            return row

        steps = []
        rec_row = rob_row = acc_row = acc_note = None
        if chosen is not None:
            _rs = fams[at][2] if at is not None else []
            row = _result_row(chosen)
            up = row["shaper"].upper()
            left = _left(chosen)
            on_line = (not none_good and peak(chosen) is not None
                       and standing(chosen) == "tie")
            if d.get("why"):
                # a policy's own sentence, and its own account of the fits
                # it passed over
                why = d["why"]
                steps.extend(d.get("steps") or [])
            elif moved_from is not None:
                # the list's own choice was passed over for the main peak
                a = moved_from
                steps.append({"from": a.name, "to": chosen.name,
                              "why": "%s leaves %.1f %% at the main peak%s"
                                     % (name_hz(a), peak(a),
                                        " (%.1f Hz)" % peak_hz if peak_hz
                                        else "")})
                less = smooth_of(chosen) < smooth_of(a)
                same = a.name == chosen.name    # two sensors' fits of one type
                why = ("%s leaves %.1f %% at the main peak; %s leaves %.1f %% "
                       "with %s smoothing." % (
                           name_hz(a) if same else str(a.name).upper(),
                           peak(a), name_hz(chosen) if same else up,
                           peak(chosen), "less" if less else "no more"))
            elif not none_good:
                # every version passed over on the way: earlier types, and the
                # other version of this type when it is not good enough
                weighed = []            # on the line, set aside for the main peak
                for _i, r in tied:
                    if r is chosen:
                        break
                    weighed.append(r)
                passed = [r for _t, _c, rs in fams[:at] for r in rs]
                passed += [r for r in _rs if r is not chosen
                           and standing(r) == "over"]
                passed = [r for r in passed
                          if not any(r is w for w in weighed)
                          and standing(r) == "over"]
                for r in passed:
                    steps.append({"from": r.name, "to": chosen.name,
                                  "why": "%s leaves %.1f %% here, above %g %%" % (
                                      r.name.upper(), _left(r), GOOD_PCT)})
                for r in weighed:
                    steps.append({"from": r.name, "to": chosen.name,
                                  "why": "%s leaves %.1f %% here, on the %g %% "
                                         "line, and %.1f %% at the main peak" % (
                                             r.name.upper(), _left(r), GOOD_PCT,
                                             peak(r))})
                def called(r, other):
                    """A fit by its type; with its frequency when the other
                    fit in the sentence is of the same type (two sensors:
                    a type has a fit from each)."""
                    return name_hz(r) if r.name == other.name \
                        else r.name.upper()
                if weighed:
                    first = weighed[0]
                    why = ("%s is on the %g %% line (%.1f %%) and leaves "
                           "%.1f %% at the main peak; %s leaves %.1f %%." % (
                               called(first, chosen), GOOD_PCT, _left(first),
                               peak(first), called(chosen, first),
                               peak(chosen)))
                elif on_line and passed:
                    first = passed[0]
                    why = ("%s leaves %.1f %%; %s leaves %.1f %%, on the %g %% "
                           "line, and %.1f %% at the main peak." % (
                               called(first, chosen), _left(first),
                               called(chosen, first), left,
                               GOOD_PCT, peak(chosen)))
                elif on_line:
                    why = ("%s leaves %.1f %% vibration here, on the %g %% "
                           "line, and %.1f %% at the main peak." % (
                               up, left, GOOD_PCT, peak(chosen)))
                elif passed:
                    first = passed[0]
                    why = "%s leaves %.1f %%; %s is the first type under %g %% (%.1f %%)." % (
                        called(first, chosen), _left(first),
                        called(chosen, first), GOOD_PCT, left)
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
            got = pick_robust(ctx, at, chosen)
            if got is not None:
                rob_row = add_main("robust", got[0], got[1])
                if rob_row.get("role") != "robust":
                    rob_row = None
            got = pick_max_accel(ctx, chosen)
            if got is not None and got[0] is None:
                acc_note = got[1]            # not offered, and why
            elif got is not None:
                acc_row = add_main("max_accel", got[0], got[1],
                                   target=float(printer_accel))
                if acc_row.get("role") != "max_accel":
                    acc_row = None           # merged into another main row

        pk = [(n, r) for n, r in cand if n == klipper_pick["shaper"]
              and abs(float(r.freq) - klipper_pick["freq"]) < 0.06]
        if pk:
            add("klipper", (FW_LABEL_SCORE if score else FW_LABEL) % who,
                *pk[0])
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
            mine = min(pool, key=lambda c: float(c[1].score))
            keep = best_at(printer_accel, pool) if printer_accel else None
            if keep:
                add("type", "%s: best that allows %d mm/s²" % (
                    name.upper(), printer_accel), *keep, target=float(printer_accel))
                if 100. * float(mine[1].vibrs) <= 100. * float(keep[1].vibrs) - 0.5:
                    add("type", ("%s: its best score" if score
                                 else "%s: its lowest vibration") % name.upper(), *mine)
            else:
                add("type", "%s: its best fit" % name.upper(), *mine)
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
        if pol.get("rule"):
            # another rule than the list's (results before 0.41.0, and stock
            # Klipper's, have no such key)
            rec["rule"] = pol["rule"]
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
                    "" if acc_row else " " + acc_note if acc_note else
                    " No %s fit that was tried reaches it."
                    % rec_row["shaper"].upper()))
        return out, rec, rec_row

    d = pick_recommended(ctx)
    out, rec, rec_row = build(d)
    if at_peak is None:
        return out, rec

    # -- the main peak counts (0.41.0) ----------------------------------------
    def others(rows, mine, limit, no_more_smoothing):
        """Rows (not `mine`) that leave `limit` or less at the main peak:
        recommendable types first, then the one that leaves least, then
        the less smoothing."""
        ok = [o for o in rows if o is not mine
              and o.get("at_peak_pct") is not None
              and o["at_peak_pct"] <= limit + 1e-9
              and (not no_more_smoothing
                   or o["smoothing"] <= mine["smoothing"] + 1e-9)]
        # a type MotionCal recommends before one it only lists
        return sorted(ok, key=lambda o: (bool(o.get("caution")),
                                         o["at_peak_pct"], o["smoothing"]))

    # The choice so far went by the list alone. Now that the rows on offer
    # are known, a candidate that leaves a lot at the main peak can give way
    # to its stand-in (the same function, with the rows as pool).
    d2 = pick_recommended(ctx, out)
    if d2.get("chosen") is not d.get("chosen"):
        d = d2
        out, rec, rec_row = build(d)
    # 0.42.0: a pick that is needlessly soft gives way
    d3 = less_soft(ctx, d)
    if d3 is not d:
        d = d3
        out, rec, rec_row = build(d)
        rec["traded"] = d["traded"]
    chosen, none_good, moved = d["chosen"], d["none_good"], d.get("moved_from")
    pa = peak(chosen) if chosen is not None else None
    lot = pa is not None and pa > pol["peak_lot"] + 1e-9
    info = {"freq": peak_hz, "left_pct": pa, "lot": bool(lot),
            "moved_from": None, "better": None, "text": ""}
    if moved is not None:
        info["moved_from"] = {"shaper": moved.name,
                              "freq": round(float(moved.freq), 1),
                              "at_peak_pct": peak(moved),
                              "smoothing": smooth_of(moved)}
    elif lot and rec_row is not None:
        up = "%s %.1f Hz" % (rec_row["shaper"].upper(), rec_row["freq"])
        at_hz = " (%.1f Hz)" % peak_hz if peak_hz else ""
        w = others(out, rec_row, pol["peak_much_less"] * pa, True)
        w2 = others(out, rec_row, pol["peak_much_less"] * pa, False)
        b = (w or w2 or [None])[0]
        if w:
            info["text"] = (
                "%s leaves %.1f %% at the main peak%s. %s %.1f Hz leaves "
                "%.1f %% there with %s smoothing%s." % (
                    up, pa, at_hz, b["shaper"].upper(), b["freq"],
                    b["at_peak_pct"],
                    "less" if b["smoothing"] < rec_row["smoothing"] - 1e-9
                    else "the same",
                    "" if score or b["vibrations_pct"] <= rec_row["vibrations_pct"]
                    else ", but %.1f %% vibration overall against %.1f %%" % (
                        b["vibrations_pct"], rec_row["vibrations_pct"])))
        elif w2:
            info["text"] = (
                "%s leaves %.1f %% at the main peak%s. The rows that leave "
                "half of that or less all smooth more; the one that leaves "
                "least is %s %.1f Hz (%.1f %%, smoothing %.3f mm against "
                "%.3f)." % (up, pa, at_hz, b["shaper"].upper(), b["freq"],
                            b["at_peak_pct"], b["smoothing"],
                            rec_row["smoothing"]))
        else:
            info["text"] = (
                "%s leaves %.1f %% at the main peak%s. No row in the list "
                "leaves half of that or less." % (up, pa, at_hz))
        if b is not None:
            info["better"] = {"id": b["id"], "shaper": b["shaper"],
                              "freq": b["freq"],
                              "at_peak_pct": b["at_peak_pct"],
                              "smoothing": b["smoothing"],
                              "more_smoothing": not w}
    rec["peak"] = info
    return out, rec


# -- one answer from two sensors on one axis (0.41.0, second round) -------------
# A run that recorded an axis with two sensors (an ADXL345 and the
# accelerometer of a probe, say) gives two results and two recommendations.
# combine() adds one more: every row the two results offer, judged on BOTH
# recordings, with the worse of the two figures, and then the very same
# choosing as for one sensor (choose, with the firmware's policy).
#
# * The rows are the firmware's own fits of each recording: each type's fit
#   from each sensor, the firmware's own picks, and the other rows the two
#   results list. No new spectrum is made and nothing is re-fitted.
# * Each row is worked out again as one shaper, with ONE damping (the mean
#   of what the sensors measured: the config lines can carry only one), on
#   each sensor's spectrum by the installed firmware's own code (its figure,
#   smoothing and max_accel for that shaper there), and at each sensor's
#   main peak with the damping that sensor measured (left_at_peak).
# * A row's figures are the worse of the sensors': the larger firmware
#   figure, the larger share left at a main peak and after a corner (each
#   sensor's own resonances with their weights), the smaller max_accel.
# * Where the firmware's figure is a score, a fit that the firmware itself
#   scores above BOTH_SCORE_MAX (5) on either recording is no candidate: a
#   resonance too broad to be a peak (the owner's Y axis, the beacon) shows
#   in the firmware's score and in no peak. Not on stock Klipper, where the
#   figure is the share left and already decides.
# * A type then has a fit from each sensor. They are treated as versions of
#   the type, exactly like Kalico's classic and smooth version: of those
#   that are good enough, the one with the least smoothing.
# * The firmware's own pick, where the rule needs one ("More robust" on a
#   firmware whose figure is a score), is the sensors' pick that does better
#   on the sensor where it does worse.
#
# Why not the firmware's own way of putting recordings together
# (CalibrationData.add_data)? It exists in all three trees and does three
# different things: stock Klipper keeps the recordings apart and takes the
# worse of them for every shaper, Kalico bleeding edge takes the larger of
# the two spectra at every frequency, Kalico main their average. Tried on
# the owner's two-sensor run (development notes 0.41.0, KALICO2) it was not
# shown to be the better basis, and it would be three behaviours.
class _Judged(object):
    """One shaper judged on several recordings: what choose() works with
    (name, freq, vibrs, smoothing, max_accel, score: the worse of the
    sensors'), and the sensors' own figures (figs, peaks)."""


def combine(kfit, sensors, *, scv=5., printer_accel=None, policy=None,
            current=None):
    """One result from the results of several sensors on one axis.

    sensors: [{"chip": name, "cd": that recording's calibration data, as
               fit() left it (normalised), "fit": what fit() returned}],
             two or more, each with a fit.
    current: the printer's setting ({"shaper", "freq", "damping"}) or None;
             judged on both like a row, with its own damping ("current" of
             the result).
    -> a dict shaped like fit()'s result where the page and the report need
       it ("options", "recommend", "recommended", "shapers", "damping",
       "design_damping", "at_peak", "figure", "fitted_by", "printer_accel"),
       plus "sensors" [{chip, main_peak, damping, design_damping}],
       "spread_hz", "agree_hz", "agree", "none_good", "notes" [plain
       sentences]; every row has "figs" and "at_peaks" (one per sensor, in
       the order of "sensors") and "from" (the sensors whose own fit of its
       type it is). None when fewer than two sensors have a main peak."""
    if policy is None:
        policy = policy_for(kfit)
    pol = dict(shaper_pick.default_policy())
    pol.update(policy)
    score = pol.get("figure") == "score"
    use = [s for s in sensors
           if s.get("fit") and (s["fit"].get("main_peak") or {}).get("freq")
           and s["fit"].get("at_peak")
           # 0.44.0: not a recording without a recommendation of its own
           # (resonance above the sweep, no usable signal)
           and not (s["fit"].get("recommend") or {}).get("no_recommendation")]
    if len(use) < 2:
        return None
    chips = [str(s["chip"]) for s in use]
    spots = [(float(s["fit"]["main_peak"]["freq"]),
              float(s["fit"]["at_peak"]["damping"])) for s in use]
    designs = [float(s["fit"]["design_damping"]) for s in use
               if s["fit"].get("design_damping")]
    zc = float(np.mean(designs)) if designs else None
    # the resonances of each sensor, with their share of the ringing
    rings = [dict(s["fit"].get("ringing") or {}, chip=str(s["chip"]))
             for s in use]
    for q in rings:
        q["spots"], q["far"] = q.get("peaks") or [], q.get("out_of_reach") or []
    alone = []
    # 0.44.0 (finding 51): each sensor's resonances before the small-peak
    # rule, for each sensor's own figure beside the combined one
    full = [[dict(p) for p in q["spots"]] for q in rings]
    if all(q["spots"] for q in rings):
        alone = seen_by_all(rings, shaper_pick.AGREE_BINS * max(
            [float(s["fit"]["freqs"][1]) - float(s["fit"]["freqs"][0])
             for s in use if s["fit"].get("freqs") is not None
             and len(s["fit"]["freqs"]) > 1] or [1.6]))
    by_corner = score and all(q["spots"] for q in rings)
    each = {}

    def at_each(name, freq, damping):
        """Per sensor: what the shaper leaves at each of its resonances."""
        key = (str(name), round(float(freq), 1), damping)
        if key not in each:
            each[key] = [left_at_each(kfit, name, float(freq), damping,
                                      q["spots"]) for q in rings]
        return each[key]

    def judge_on_all(name, freq, damping, src=(), own=()):
        """One shaper on every recording and at every sensor's peaks."""
        rs = [kfit.one(s["cd"], name, freq, damping, scv,
                       float(s["fit"]["max_freq"])) for s in use]
        pk = [left_at_peak(kfit, name, freq, damping, f0, zt)
              for f0, zt in spots]
        j = _Judged()
        j.name, j.freq = name, float(freq)
        j.vibrs = max(float(r.vibrs) for r in rs)
        j.smoothing = max(float(r.smoothing) for r in rs)
        j.max_accel = min(float(r.max_accel) for r in rs)
        j.score = max(float(r.score) for r in rs)
        j.figs = [round(100. * float(r.vibrs), 2) for r in rs]
        j.peaks = [None if v is None else round(v, 1) for v in pk]
        j.peak = (None if any(v is None for v in j.peaks)
                  else max(j.peaks))
        j.corners = j.corner = j.ring = None
        if all(q["spots"] for q in rings):
            cs = [left_after_corner(e, q["spots"]) for e, q in
                  zip(at_each(name, freq, damping), rings)]
            rc = [None if v is None else round(v, 1) for v in cs]
            # 0.44.0: the guard of finding 39 on every firmware
            j.ring = None if any(v is None for v in rc) else max(rc)
            if by_corner:
                j.corners, j.corner = rc, j.ring
        j.own_corners = None
        if alone and by_corner:
            oc = [left_after_corner(left_at_each(kfit, name, float(freq),
                                                 damping, sp), sp)
                  for sp in full]
            j.own_corners = [None if v is None else round(v, 1) for v in oc]
        j.src, j.own = list(src), list(own)
        j.barred = bool(score and max(j.figs)
                        > shaper_pick.BOTH_SCORE_MAX + 1e-9)
        return j

    # every row the sensors' results offer, by shaper and frequency
    found = {}

    def note(row, chip, kind):
        name = str(row["shaper"])
        lim = DAMPING_VALID.get(name)
        if zc is not None and lim is not None and zc > lim:
            return
        key = (name, round(float(row["freq"]), 1))
        d = found.setdefault(key, {"from": [], "own": []})
        if kind and chip not in d[kind]:
            d[kind].append(chip)
    for s in use:
        f = s["fit"]
        for row in f.get("shapers") or []:
            note(row, s["chip"], "from")
        if f.get("recommended"):
            note(f["recommended"], s["chip"], "own")
        for row in f.get("options") or []:
            note(row, s["chip"], None)

    judged = []
    for (name, freq), src in sorted(found.items()):
        try:
            j = judge_on_all(name, freq, zc, src["from"], src["own"])
        except CompatError:
            raise
        except Exception:
            continue
        judged.append(j)
    if not judged:
        return None

    def decides(j):
        """The figure the firmware's rule goes by, worse of the sensors'."""
        if score:
            v = j.corner if by_corner else j.peak
            return 1e9 if v is None else v
        return _left(j)
    # rows the firmware scores badly on one recording are no candidates;
    # when that would leave none of the listed types, they stay
    listed = [j for j in judged if j.src and recommendable(j.name)]
    if listed and all(j.barred for j in listed):
        for j in judged:
            j.barred = False
    curves, picks = {}, {}
    for j in judged:
        curves.setdefault(j.name, []).append(j)
        if j.src:
            picks.setdefault(j.name, [])
            if not j.barred:
                picks[j.name].append(j)
    owns = ([j for j in judged if j.own and not j.barred]
            or [j for j in judged if j.own])
    fw = min(owns or judged, key=lambda j: (decides(j), j.smoothing))
    who = "Kalico" if kfit.by_cfg else "Klipper"
    opts, rec = choose(curves, {"shaper": fw.name, "freq": fw.freq},
                       printer_accel, who, type_picks=picks,
                       at_peak=lambda r: r.peak, peak_hz=None, policy=pol,
                       after_corner=(lambda r: r.corner) if by_corner
                       else None,
                       ring_left=lambda r: getattr(r, "ring", None))
    by = {(j.name, round(j.freq, 1)): j for j in judged}

    def more(row):
        j = by.get((str(row["shaper"]), round(float(row["freq"]), 1)))
        if j is not None:
            row["figs"], row["at_peaks"] = j.figs, j.peaks
            if j.corners is not None:
                row["after_corners"] = j.corners
            if j.own_corners is not None:
                row["own_corners"] = j.own_corners
            if j.barred:
                row["barred"] = True
            row["from"], row["own"] = list(j.src), list(j.own)
        return row
    own_label = (FW_LABEL_SCORE if score else FW_LABEL) % who
    new_label = FW_LABEL_BOTH % (who, " + ".join(fw.own) or "?")
    for o in opts:
        more(o)
        if o["label"] == own_label:
            o["label"] = new_label
        o["also"] = [new_label if a == own_label else a for a in o["also"]]
    if all(q["spots"] for q in rings):
        notes_on_peaks(opts, rec, rings, lambda o: at_each(
            o["shaper"], o["freq"], zc), score)
    shaper_pick.mark_lots_left(opts, rec, score)        # 0.42.0, a label only
    out_ = [j for j in judged if j.barred and j.src and recommendable(j.name)]
    if out_:
        # name the ones that would otherwise have been good enough
        line = GOOD_PCT + pol["tie_pct"] + 1e-9
        near = [j for j in out_ if decides(j) <= line]
        rec["left_out"] = {
            "limit": shaper_pick.BOTH_SCORE_MAX,
            "rows": [{"shaper": j.name, "freq": round(j.freq, 1),
                      "figs": j.figs} for j in out_],
            "text": "Not considered: %s, because %s itself scores %s above %g "
                    "on one of the recordings (MotionCal's own limit)." % (
                        ", ".join("%s %.1f Hz (%s)" % (
                            j.name.upper(), j.freq, ", ".join(
                                "%s %.2f" % (c, v) for c, v in
                                zip(chips, j.figs))) for j in near), who,
                        "it" if len(near) == 1 else "them",
                        shaper_pick.BOTH_SCORE_MAX) if near else ""}
    rec["firmware_pick"]["chips"] = list(fw.own)
    rec["firmware_picks"] = [
        {"chip": s["chip"], "shaper": s["fit"]["recommended"]["shaper"],
         "freq": round(float(s["fit"]["recommended"]["freq"]), 1)}
        for s in use if s["fit"].get("recommended")]
    order = {n: i for i, n in enumerate(kfit.default_shapers())}

    def plain(j):
        d = dict(_result_row(j), at_peak_pct=j.peak)
        if by_corner:
            d["after_corner_pct"] = j.corner
        return d
    rows = [more(plain(j)) for j in sorted(
        judged, key=lambda j: (order.get(j.name, 99), j.freq))]
    # 0.44.0 (finding 45): what SHAPER_CALIBRATE would pick, judged on every
    # recording with its own fixed damping: of the sensors' own stock picks,
    # the one that does better on the recording where it does worse
    sjs = []
    for s in use:
        st = s["fit"].get("stock")
        if not st:
            continue
        try:
            sjs.append(judge_on_all(st["shaper"], float(st["freq"]), None,
                                    own=[str(s["chip"])]))
        except CompatError:
            raise
        except Exception:
            continue
    if sjs:
        j = min(sjs, key=lambda j: (decides(j), j.smoothing))
        srow = dict(plain(j), figs=j.figs, at_peaks=j.peaks, own=list(j.own))
        srow["from"] = []
        if j.corners is not None:
            srow["after_corners"] = j.corners
        if j.own_corners is not None:
            srow["own_corners"] = j.own_corners
        add_stock_row(opts, rec, srow, False, printer_accel,
                      (use[0]["fit"].get("stock") or {}).get("label"))
    cur = None
    if current and kfit.has(current.get("shaper")):
        try:
            j = judge_on_all(current["shaper"], float(current["freq"]),
                             current.get("damping"))
            cur = dict(plain(j), damping=current.get("damping"),
                       figs=j.figs, at_peaks=j.peaks)
            if j.corners is not None:
                cur["after_corners"] = j.corners
            if j.own_corners is not None:
                cur["own_corners"] = j.own_corners
        except Exception:
            cur = None

    # do the sensors see the same main peak?
    steps = []
    for s in use:
        fr = s["fit"].get("freqs")
        if fr is not None and len(fr) > 1:
            steps.append(float(fr[1]) - float(fr[0]))
    spread = max(f0 for f0, _z in spots) - min(f0 for f0, _z in spots)
    allow = shaper_pick.AGREE_BINS * max(steps) if steps else None
    agree = allow is None or spread <= allow + 1e-9
    notes = []
    if not agree:
        notes.append(
            "The sensors put the main peak %.1f Hz apart (%s), more than "
            "where the spectrum's steps fall can explain (%.1f Hz): they may "
            "not be seeing the same resonance. Every row here is judged at "
            "each sensor's own peak." % (
                spread, ", ".join("%s %.1f Hz" % (c, f0) for c, (f0, _z)
                                  in zip(chips, spots)), allow))
    rec_row = next((o for o in opts if o["id"] == rec.get("id")), None)
    none_good = False
    if rec_row is not None:
        left = (rec_row["after_corner_pct" if by_corner else "at_peak_pct"]
                if score else round(rec_row["vibrations_pct"], 1))
        # a pick that gave way to a less soft one: what counts is whether
        # any row was good enough before that
        none_good = (left is not None
                     and (rec.get("traded") or {"none_good": True})["none_good"]
                     and left > GOOD_PCT + pol["tie_pct"] + 1e-9)
        if none_good:
            notes.append(
                "No row is good enough on %s: the recommended one %s. Each "
                "sensor's own card shows what suits that sensor alone." % (
                    "both sensors" if len(use) == 2 else "every sensor",
                    ("leaves %.1f %% after a corner on the sensor where it "
                     "does worse" % left) if by_corner else
                    ("leaves %.1f %% at the main peak of the sensor where "
                     "it does worse" % left) if score else
                    ("leaves %.1f %% on the recording where it does worse"
                     % left)))
    out = {
        "sensors": [dict({"chip": c, "main_peak": f0, "damping": zt,
                          "design_damping": s["fit"].get("design_damping")},
                         **({"damping_bound": True} if (
                             s["fit"].get("damping_detail") or {}).get(
                                 "resolved") is False else {}))
                    for c, (f0, zt), s in zip(chips, spots, use)],
        "damping": zc, "design_damping": zc,
        # each sensor's main peak, in the shape of a result's peak list (the
        # comparison tower reads the main resonance from it)
        "peaks": [{"freq": f0, "psd": 1., "rel": 1., "significant": True,
                   "chip": c} for c, (f0, _zt) in zip(chips, spots)],
        "at_peak": {"freq": None, "band_pct": shaper_pick.PEAK_BAND_PCT,
                    "damping": None,
                    "judges": [{"chip": c, "freq": f0, "damping": zt}
                               for c, (f0, zt) in zip(chips, spots)],
                    "design_damping": float(
                        zc or kfit.defs.DEFAULT_DAMPING_RATIO)},
        "options": opts, "recommend": rec, "recommended": more(plain(fw)),
        "shapers": rows, "printer_accel": printer_accel, "scv": scv,
        "spread_hz": float(spread), "agree_hz": allow, "agree": bool(agree),
        "none_good": bool(none_good), "notes": notes,
        "fitted_by": kfit.flavour(), "figure": pol.get("figure") or "share"}
    if alone:
        out["seen_by_one"] = alone
        out["seen_by_one_text"] = seen_by_one_text(alone)
    if by_corner:
        out["after_corner"] = {"sensors": [
            {"chip": q["chip"], "peaks": q["spots"], "out_of_reach": q["far"]}
            for q in rings]}
    if cur is not None:
        out["current"] = cur
        keep_current(out)
    if pol.get("figure_unknown"):
        out["figure_unknown"] = True
    return out


def score_current(kfit, r, cur):
    """MotionCal's own figures for the setting in use (cur: a row with
    "shaper", "freq", "damping") on the result r of fit(), in place."""
    ap = r.get("at_peak")
    if ap and ap.get("freq"):
        v = left_at_peak(kfit, cur["shaper"], cur["freq"], cur.get("damping"),
                         ap["freq"], ap["damping"])
        cur["at_peak_pct"] = None if v is None else round(v, 1)
    ac = r.get("after_corner")
    if ac:
        v = left_after_corner(left_at_each(
            kfit, cur["shaper"], cur["freq"], cur.get("damping"),
            ac["peaks"]), ac["peaks"])
        cur["after_corner_pct"] = None if v is None else round(v, 1)


# 0.44.0 (0.43.1 review, finding 52; the owner's decision of 24 December
# 2026): a change of shaper is recommended only when it leaves at least
# KEEP_GAIN_PTS percentage points less ringing, or at least KEEP_SMOOTH_PCT
# percent less smoothing with no more ringing. Otherwise the setting in use
# is as good, and the result says so. Every ringing figure the table shows
# for the result counts (the firmware's share or MotionCal's figure after a
# corner, and what is left at the main peak): a gain of KEEP_GAIN_PTS on any
# of them is a reason to change.
KEEP_GAIN_PTS = 0.5
KEEP_SMOOTH_PCT = 10.0


def keep_current(entry):
    """recommend["keep"], when the setting the printer had is as good as the
    recommended row by the rule above. The other rows stay usable."""
    row, cur = recommended_row(entry), entry.get("current")
    rr = entry.get("recommend") or {}
    if not rr.get("id") or not row or not cur \
            or entry.get("untrusted") or rr.get("no_recommendation") \
            or cur.get("vibrations_pct") is None \
            or cur.get("smoothing") is None \
            or not recommendable(cur["shaper"]):    # never said of a ZV
        rr.pop("keep", None)
        return
    if str(cur["shaper"]).lower() == str(row["shaper"]).lower() \
            and abs(float(cur["freq"]) - float(row["freq"])) < 0.11:
        rr.pop("keep", None)
        return                              # it is the recommended row
    if entry.get("figure") == "score":
        keys = [("after_corner_pct", "after a corner")] \
            if entry.get("after_corner") else []
    else:
        keys = [("vibrations_pct", "of the vibration")]
    keys.append(("at_peak_pct", "at the main peak"))
    pairs = []
    for k, words in keys:
        a, b = cur.get(k), row.get(k)
        if a is None or b is None:
            continue
        pairs.append((k, words, round(float(a), 1), round(float(b), 1)))
    if not pairs:
        rr.pop("keep", None)
        return
    gain = max(a - b for _k, _w, a, b in pairs)
    worse = any(b > a + 1e-9 for _k, _w, a, b in pairs)
    sa, sb = round(float(cur["smoothing"]), 4), round(float(row["smoothing"]), 4)
    smooth_gain = 100. * (sa - sb) / sa if sa > 0 else 0.
    if gain >= KEEP_GAIN_PTS - 1e-9 or (
            smooth_gain >= KEEP_SMOOTH_PCT - 1e-9 and not worse):
        rr.pop("keep", None)
        return                              # the change is worth making
    k, words, a, b = pairs[0]
    rr["keep"] = {
        "shaper": cur["shaper"], "freq": round(float(cur["freq"]), 1),
        "rule": "gain", "figure": k, "ringing_pct": [a, b],
        "smoothing": [sa, sb],
        "text": "%s, the setting in use when this was measured, is as good: "
                "%s would leave %s, and smooth %.3f mm against %.3f mm. A "
                "change is worth it only for at least %g percentage point "
                "less ringing, or at least %g %% less smoothing with no more "
                "ringing. No need to change." % (
                    _row_name(cur), _row_name(row), " and ".join(
                        "%.1f %% %s against %.1f %%" % (bb, ww, aa)
                        for _kk, ww, aa, bb in pairs), sb, sa,
                    KEEP_GAIN_PTS, KEEP_SMOOTH_PCT)}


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


def response(kfit, name, freq, freqs, damping=None):
    """Shaper's worst-case vibration ratio over Klipper's test dampings.
    damping: the damping the shaper is built for, as it is saved (0.44.0,
    H.md also-noticed; before, the firmware's default was always used)."""
    vals = np.zeros(len(freqs))
    for dr in kfit.cal_mod.TEST_DAMPING_RATIOS:
        vals = np.maximum(vals, kfit.ratio(name, freq, dr, freqs, damping))
    return vals


def snippet(axis, pick, damping, bound=False):
    """The printer.cfg lines of one row. bound: the damping is only an upper
    bound (0.41.0: the peak was too narrow to measure); a comment says so."""
    key = "smoother_freq" if str(pick["shaper"]).startswith("smooth_") \
        else "shaper_freq"
    lines = ["[input_shaper]",
             "shaper_type_%s: %s" % (axis, pick["shaper"]),
             "%s_%s: %.1f" % (key, axis, pick["freq"])]
    if damping is not None and 0.01 <= damping <= 0.3:
        if bound:
            lines.append("# damping: %.3f or less (the peak is too narrow to "
                         "measure well)" % damping)
        lines.append("damping_ratio_%s: %.3f" % (axis, damping))
    else:
        # 0.44.0 (H.md also-noticed): no damping was measured, so the shaper
        # was fitted with the firmware's default; say so, or a damping saved
        # by an earlier run would stay in use with the new type and frequency
        lines.append("# no damping could be measured: the firmware's default")
        lines.append("damping_ratio_%s: %.3f" % (axis, DEFAULT_DAMPING))
    return "\n".join(lines)
