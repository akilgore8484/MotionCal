"""Power spectral density, peak finding and damping estimation.

Written from standard signal-processing practice (Welch averaging with a Hann
window; half-power bandwidth for damping). No code from other calibration
tools is used.
"""

import numpy as np


def welch_psd(signal, sample_rate, window_seconds=1.25, overlap=0.5):
    """One-sided PSD of a 1-D signal, in (input units)^2 / Hz.

    window_seconds sets the frequency resolution (1/window_seconds Hz before
    windowing). Returns (freqs, psd).
    """
    x = np.asarray(signal, dtype=float)
    n = int(round(window_seconds * sample_rate))
    n = max(64, 1 << int(np.round(np.log2(n))))
    if len(x) < n:
        raise ValueError("Recording shorter than one analysis window")
    step = max(1, int(n * (1.0 - overlap)))
    win = np.hanning(n)
    scale = 1.0 / (sample_rate * np.sum(win ** 2))
    starts = range(0, len(x) - n + 1, step)
    acc = np.zeros(n // 2 + 1)
    count = 0
    for s in starts:
        seg = x[s:s + n]
        seg = (seg - seg.mean()) * win
        spec = np.fft.rfft(seg)
        acc += np.abs(spec) ** 2
        count += 1
    psd = acc * scale / count
    psd[1:-1] *= 2.0          # fold negative frequencies
    freqs = np.fft.rfftfreq(n, 1.0 / sample_rate)
    return freqs, psd


def project(samples, direction):
    """Project Nx3 (or Nx2) accelerations onto a unit direction in XY."""
    a = np.asarray(samples, dtype=float)
    d = np.zeros(a.shape[1])
    d[:2] = direction
    d /= np.linalg.norm(d)
    return a @ d


def _smooth(y, width=3):
    k = np.ones(width) / width
    return np.convolve(y, k, mode="same")


def find_peaks(freqs, psd, fmin=5.0, fmax=200.0, rel_threshold=0.08,
               min_separation_hz=4.0):
    """Local maxima above rel_threshold * global max, highest first."""
    sel = (freqs >= fmin) & (freqs <= fmax)
    f, p = freqs[sel], _smooth(psd[sel])
    if len(p) < 3 or p.max() <= 0:
        return []
    thr = rel_threshold * p.max()
    cand = [i for i in range(1, len(p) - 1)
            if p[i] >= p[i - 1] and p[i] > p[i + 1] and p[i] >= thr]
    cand.sort(key=lambda i: p[i], reverse=True)
    chosen = []
    for i in cand:
        if all(abs(f[i] - f[j]) >= min_separation_hz for j in chosen):
            chosen.append(i)
    out = []
    for i in chosen:
        # Parabolic interpolation of the peak position in log power.
        if 0 < i < len(p) - 1 and min(p[i - 1], p[i], p[i + 1]) > 0:
            y0, y1, y2 = np.log(p[i - 1:i + 2])
            denom = y0 - 2 * y1 + y2
            delta = 0.5 * (y0 - y2) / denom if denom != 0 else 0.0
        else:
            delta = 0.0
        df = f[1] - f[0]
        out.append({"freq": float(f[i] + delta * df), "power": float(p[i]),
                    "relative": float(p[i] / p.max())})
    return out


def half_power_damping(freqs, psd, peak_freq, search_hz=None):
    """Damping ratio from the half-power bandwidth of a power spectrum.

    On a POWER spectrum the half-power points sit where power falls to 1/2 of
    the peak (on an amplitude spectrum that would be 1/sqrt(2)). For a lightly
    damped mode: zeta ~= (f2 - f1) / (2 * f0). Returns None if a side of the
    peak never falls to half power before another rise (overlapping modes).
    """
    psd = np.asarray(psd, dtype=float)
    i0 = int(np.argmin(np.abs(freqs - peak_freq)))
    # the smoothed maximum may sit a bin away from the interpolated peak
    while 0 < i0 < len(psd) - 1 and max(psd[i0 - 1], psd[i0 + 1]) > psd[i0]:
        i0 += 1 if psd[i0 + 1] > psd[i0 - 1] else -1
    p0 = psd[i0]
    half = p0 / 2.0
    span = search_hz if search_hz else 0.5 * peak_freq
    lo_lim = peak_freq - span
    hi_lim = peak_freq + span

    def cross(direction):
        i = i0
        low = p0
        while 0 < i < len(psd) - 1:
            j = i + direction
            if not (lo_lim <= freqs[j] <= hi_lim):
                return None
            if psd[j] <= half:
                # linear interpolation between i and j
                t = (psd[i] - half) / (psd[i] - psd[j])
                return freqs[i] + t * (freqs[j] - freqs[i])
            low = min(low, psd[j])
            if psd[j] > 1.3 * low:          # rising into a neighbouring mode
                return None
            i = j
        return None

    f1, f2 = cross(-1), cross(+1)
    if f1 is None or f2 is None:
        return None
    # The Hann window widens every line by about 1.5 bins (its equivalent
    # noise bandwidth); remove that in quadrature.
    bw = f2 - f1
    df = freqs[1] - freqs[0]
    bw = (max(bw * bw - (1.5 * df) ** 2, (0.5 * bw) ** 2)) ** 0.5
    return float(bw / (2.0 * peak_freq))


def transfer_estimate(freqs, psd, accel_per_hz):
    """Normalise a sweep-test PSD by the test drive (amplitude ~ accel_per_hz*f)
    to approximate |H(f)|^2, the structure's own response shape."""
    drive = (accel_per_hz * np.maximum(freqs, 1e-3)) ** 2
    return psd / drive


def ringing_weights(freqs, psd, accel_per_hz, fmin=10.0, floor_percentile=10.0,
                    band=(5.0, 200.0)):
    """Weights for scoring shapers by the ringing a print would show.

    1. Remove the sensor noise floor (a low percentile of the test PSD).
    2. Divide by the test drive (~ (accel_per_hz * f)^2) to get the
       structure's acceleration response |H(f)|^2.
    3. Divide by f^4: after a sharp change of acceleration, a mode rings with
       a displacement amplitude ~ delta_a / (2 pi f)^2, so the same response
       at a higher frequency leaves a much smaller mark on the part.
    Frequencies below fmin get no weight (the drive is too small there for a
    trustworthy estimate).
    """
    sel = (freqs >= band[0]) & (freqs <= band[1])
    floor = np.percentile(psd[sel], floor_percentile) if sel.any() else 0.0
    clean = np.clip(psd - floor, 0.0, None)
    f = np.maximum(freqs, 1e-3)
    w = clean / (accel_per_hz * f) ** 2 / f ** 4
    w[freqs < fmin] = 0.0
    return w
