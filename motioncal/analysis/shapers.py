"""Input shaper scoring and fitting.

Shaper impulse definitions (amplitudes and times) are read at runtime from the
installed Klipper or Kalico, so what MotionCal scores is exactly what the
firmware will apply, including any shapers a fork adds. The scoring and
selection below are MotionCal's own:

* Residual vibration of an impulse sequence on a damped mode is the standard
  textbook expression (Singer & Seering): magnitude of the summed, decayed
  impulse responses relative to an unshaped impulse.
* Remaining vibration = PSD-weighted mean of the squared residual (power),
  taking the worst case over a band of plausible damping ratios.
* Smoothing = extra position lag during constant acceleration:
  0.5 * a * Var(T) with Var(T) the weighted variance of impulse times. It is
  derived from convolving x = a t^2 / 2 with the impulse sequence.
"""

import importlib.util
import math
import os
import sys

import numpy as np

DEFAULT_SHAPERS = ("zv", "mzv", "zvd", "ei", "2hump_ei", "3hump_ei")
# Smoothing penalty per profile (vibration % + weight x smoothing in microns).
# "balanced" is the default and deliberately leans toward less corner rounding
# than Klipper's own pick, accepting slightly more ringing (decided 2026-12-17
# after the phase 1 simulation). "quality" stays closest to Klipper's choices.
PROFILE_WEIGHTS = {"quality": 0.02, "balanced": 0.06, "performance": 0.15}
REFERENCE_ACCEL = 5000.0     # mm/s^2, used to express smoothing in microns


class ShaperSource:
    """Loads impulse definitions from the platform (Klipper/Kalico)."""

    def __init__(self, klipper_path):
        path = os.path.join(os.path.expanduser(klipper_path), "klippy", "extras",
                            "shaper_defs.py")
        if not os.path.exists(path):
            raise FileNotFoundError("Klipper shaper definitions not found at %s"
                                    % path)
        klippy_dir = os.path.dirname(os.path.dirname(path))
        spec = importlib.util.spec_from_file_location("_mc_platform_shaper_defs",
                                                      path)
        mod = importlib.util.module_from_spec(spec)
        added = klippy_dir not in sys.path
        if added:
            sys.path.insert(0, klippy_dir)     # shaper_defs imports klippy helpers
        try:
            spec.loader.exec_module(mod)
        finally:
            if added:
                sys.path.remove(klippy_dir)
        self._mod = mod
        self.names = [c.name for c in mod.INPUT_SHAPERS]

    def impulses(self, name, freq, damping_ratio=0.1):
        cfg = next(c for c in self._mod.INPUT_SHAPERS if c.name == name)
        A, T = cfg.init_func(freq, damping_ratio)
        A = np.asarray(A, dtype=float)
        T = np.asarray(T, dtype=float)
        return A / A.sum(), T


def residual_vibration(A, T, freqs, zeta):
    """Residual vibration ratio (0..1) for each frequency in `freqs`."""
    w = 2.0 * np.pi * np.asarray(freqs)[:, None]
    wd = w * math.sqrt(1.0 - zeta * zeta)
    decay = np.exp(-zeta * w * (T[-1] - T[None, :]))
    s = (A[None, :] * decay * np.sin(wd * T[None, :])).sum(axis=1)
    c = (A[None, :] * decay * np.cos(wd * T[None, :])).sum(axis=1)
    return np.sqrt(s * s + c * c)


def smoothing_mm(A, T, accel=REFERENCE_ACCEL):
    mean = (A * T).sum()
    var = (A * (T - mean) ** 2).sum()
    return 0.5 * accel * var


def max_accel_for(A, T, target_mm):
    mean = (A * T).sum()
    var = (A * (T - mean) ** 2).sum()
    return 2.0 * target_mm / var if var > 0 else float("inf")


def score(A, T, freqs, psd, zetas, threshold=0.0, freq_tolerance=0.0):
    """Remaining vibration in percent.

    Only power above `threshold` x (largest bin) counts, before and after
    shaping: content too small to show on a part is ignored, so noise and
    minor peaks don't steer the fit.
    """
    worst = np.zeros(len(freqs))
    shifts = (1.0,) if not freq_tolerance else (1.0 - freq_tolerance, 1.0,
                                                1.0 + freq_tolerance)
    for z in zetas:
        for k in shifts:
            # Resonances move with toolhead position, temperature and belt
            # tension: score the worst case over a +/- band.
            worst = np.maximum(worst,
                               residual_vibration(A, T, freqs * k, z) ** 2)
    floor = threshold * psd.max()
    before = np.clip(psd - floor, 0.0, None).sum()
    after = np.clip(psd * worst - floor, 0.0, None).sum()
    return 100.0 * float(after / before) if before > 0 else 0.0


def fit(source, freqs, psd, *, measured_zeta=None, design_damping=0.1,
        shapers=DEFAULT_SHAPERS, fmin=10.0, fmax=150.0, step=0.2,
        score_fmin=5.0, score_fmax=200.0, target_smoothing_mm=0.1,
        threshold=0.02, freq_tolerance=0.05):
    """Scan every shaper over a frequency grid and pick per profile.

    measured_zeta: system damping estimate; scoring covers 0.7x..1.5x of it
                   (or 0.05..0.15 when unknown).
    Returns {"per_shaper": {...}, "recommendations": {profile: {...}}}.
    """
    sel = (freqs >= score_fmin) & (freqs <= score_fmax)
    f, p = freqs[sel], psd[sel]
    if measured_zeta:
        zetas = (0.7 * measured_zeta, measured_zeta, 1.5 * measured_zeta)
    else:
        zetas = (0.05, 0.1, 0.15)
    zetas = tuple(min(max(z, 0.01), 0.5) for z in zetas)

    grid = np.arange(fmin, fmax + 1e-9, step)
    per_shaper = {}
    for name in shapers:
        if name not in source.names:
            continue
        rows = []
        for fs in grid:
            A, T = source.impulses(name, fs, design_damping)
            rows.append((fs, score(A, T, f, p, zetas, threshold, freq_tolerance),
                         smoothing_mm(A, T),
                         max_accel_for(A, T, target_smoothing_mm)))
        rows = np.array(rows)
        best = {}
        for prof, w in PROFILE_WEIGHTS.items():
            obj = rows[:, 1] + w * rows[:, 2] * 1000.0
            i = int(np.argmin(obj))
            best[prof] = {"freq": round(float(rows[i, 0]), 1),
                          "vibration_pct": round(float(rows[i, 1]), 2),
                          "smoothing_um": round(float(rows[i, 2]) * 1000.0, 1),
                          "max_accel": int(rows[i, 3]),
                          "objective": float(obj[i])}
        per_shaper[name] = {"best": best, "curve": rows}

    recs = {}
    for prof in PROFILE_WEIGHTS:
        name = min(per_shaper, key=lambda n: per_shaper[n]["best"][prof]["objective"])
        r = dict(per_shaper[name]["best"][prof])
        r.pop("objective")
        r["shaper"] = name
        recs[prof] = r
    return {"per_shaper": per_shaper, "recommendations": recs,
            "zetas_scored": zetas, "design_damping": design_damping}
