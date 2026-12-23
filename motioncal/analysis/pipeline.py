"""Shaper-test analysis: recording(s) -> spectrum, peaks, damping, fit."""

import numpy as np

from . import spectrum, shapers

AXIS_DIRECTIONS = {"x": (1.0, 0.0), "y": (0.0, 1.0),
                   "a": (1.0, 1.0), "b": (1.0, -1.0)}


def apply_axes_map(xyz, axes_map):
    """Map chip axes to printer axes, e.g. 'x,z,-y'."""
    xyz = np.asarray(xyz, dtype=float)
    out = np.zeros_like(xyz)
    for i, term in enumerate(axes_map.replace(" ", "").split(",")):
        sign = -1.0 if term.startswith("-") else 1.0
        src = "xyz".index(term.lstrip("-"))
        out[:, i] = sign * xyz[:, src]
    return out


def analyze_recording(t, xyz, axis, *, accel_per_hz, source,
                      weighting="raw", axes_map="x,y,z", design_damping=0.1,
                      fit_fmin=10.0, fit_fmax=150.0):
    t = np.asarray(t, dtype=float)
    rate = (len(t) - 1) / (t[-1] - t[0])
    acc = apply_axes_map(xyz, axes_map)
    sig = spectrum.project(acc, AXIS_DIRECTIONS[axis])
    freqs, psd = spectrum.welch_psd(sig, rate)
    cross_dir = (-AXIS_DIRECTIONS[axis][1], AXIS_DIRECTIONS[axis][0])
    _, psd_cross = spectrum.welch_psd(spectrum.project(acc, cross_dir), rate)
    transfer = spectrum.transfer_estimate(freqs, psd, accel_per_hz)

    peaks = spectrum.find_peaks(freqs, transfer, fmin=fit_fmin, fmax=fit_fmax)
    main = peaks[0] if peaks else None
    zeta = None
    for pk in peaks:
        pk["damping"] = spectrum.half_power_damping(freqs, transfer, pk["freq"])
    if main:
        zeta = main["damping"]

    if weighting == "raw":
        weights = psd                       # what the test itself measured
    elif weighting == "transfer":
        weights = transfer                  # structure response only
    elif weighting == "ringing":          # experimental, see spectrum.ringing_weights
        weights = spectrum.ringing_weights(freqs, psd, accel_per_hz,
                                           fmin=fit_fmin)
    else:
        raise ValueError("unknown weighting %r" % weighting)
    result = shapers.fit(source, freqs, weights, measured_zeta=zeta,
                         design_damping=design_damping,
                         fmin=fit_fmin, fmax=fit_fmax)
    return {
        "axis": axis,
        "sample_rate": rate,
        "freqs": freqs,
        "psd": psd,
        "psd_cross": psd_cross,
        "transfer": transfer,
        "peaks": peaks,
        "damping": zeta,
        "cross_axis_ratio": float(psd_cross.sum() / psd.sum()) if psd.sum() else None,
        "fit": result,
        "weighting": weighting,
    }


def agreement(results):
    """Main-peak spread across chips or repeats (Hz) and damping spread."""
    f = [r["peaks"][0]["freq"] for r in results if r["peaks"]]
    z = [r["damping"] for r in results if r["damping"]]
    return {
        "main_peak_hz": [round(x, 2) for x in f],
        "main_peak_spread_hz": round(max(f) - min(f), 2) if len(f) > 1 else 0.0,
        "damping": [round(x, 4) for x in z],
    }
