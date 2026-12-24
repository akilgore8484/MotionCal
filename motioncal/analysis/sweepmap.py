"""Sweep map: the frequency content of a recorded sweep over time (0.41.0).

A picture for the eye, not a measurement: no verdict is drawn from it.

* One column per stretch of time, about a second each and at most
  MAX_COLS. Each column is one Hann-windowed spectrum of about half a
  second of samples around its middle, the three axes added.
* One row per ROW_HZ, from 0 up to 1.5 x the sweep's top frequency (at
  least 200 Hz, at most half the sample rate): the mean of the spectrum
  lines inside the row.
* The time axis is the recording's own clock. A column whose samples do not
  lie evenly in time (lost samples) is left empty, so missing data shows as a
  blank stripe instead of being papered over.
* Levels are log10 of power, kept over RANGE decades below the strongest
  cell and stored as one byte per cell (0 = no data, 1..255 = level), base64
  in the result. A 130 s sweep comes to 120 x 81 cells: 9.7 kB of bytes,
  13.0 kB in results.json.
* A loss shorter than a column can go unseen: with 120 columns over 130 s
  each column looks at 0.64 s of its 1.08 s, so samples lost between two
  windows leave no stripe. The lost-samples line of the result
  (sensors.sweep_loss) is what counts them.

How to read it (the page says the same): the rising line is the sweep
itself; fainter lines rising two and three times as fast are its
overtones; a band that stays at one frequency whatever is being excited is
something resonating or a source of its own (a fan); an empty stripe is lost
data; a kink in the rising line is a stretch where the sweep ran slow.

numpy only.
"""
import base64

import numpy as np

VERSION = 1
MAX_COLS = 120
COL_SECONDS = 1.0       # aimed at; longer when the sweep needs more than MAX_COLS
WINDOW_SECONDS = 0.5    # of samples per column (rounded to a power of two)
ROW_HZ = 2.5
TOP_HZ = 200.           # shown at least up to here
RANGE = 4.0             # decades below the strongest cell
UNEVEN = 1.25           # a window this much longer than its samples say: gap


def compute(t, xyz, fmax=None):
    """The map of one recording. t: sample times (s), xyz: N x 3.
    Returns None when the recording is too short to draw."""
    t = np.asarray(t, float)
    a = np.asarray(xyz)
    if len(t) < 512 or a.ndim != 2 or len(a) != len(t):
        return None
    dt = float(np.median(np.diff(t)))
    if not dt > 0:
        return None
    rate = 1. / dt
    span = float(t[-1] - t[0])
    nfft = 1 << int(round(np.log2(max(64., WINDOW_SECONDS * rate))))
    if span < 4 * nfft * dt:
        return None
    cols = int(min(MAX_COLS, max(8, round(span / COL_SECONDS))))
    col_s = span / cols
    top = min(rate / 2., max(TOP_HZ, 1.5 * float(fmax or 0.)))
    rows = int(top // ROW_HZ)
    freqs = np.fft.rfftfreq(nfft, dt)
    row_of = np.floor(freqs / ROW_HZ).astype(int)
    keep = row_of < rows
    per_row = np.maximum(np.bincount(row_of[keep], minlength=rows), 1)
    win = np.hanning(nfft)
    power = np.zeros((rows, cols))
    have = np.zeros(cols, bool)
    for k in range(cols):
        mid = t[0] + (k + 0.5) * col_s
        i0 = int(np.searchsorted(t, mid - nfft * dt / 2.))
        i0 = max(0, min(i0, len(t) - nfft))
        seg_t = t[i0:i0 + nfft]
        # the samples must be where the clock says the column is, and even
        if (seg_t[-1] - seg_t[0] > UNEVEN * (nfft - 1) * dt
                or seg_t[0] > mid or seg_t[-1] < mid):
            continue
        seg = np.asarray(a[i0:i0 + nfft], float)    # a piece at a time (0.42.2)
        spec = np.fft.rfft((seg - seg.mean(axis=0)) * win[:, None], axis=0)
        p = (np.abs(spec) ** 2).sum(axis=1)
        if not np.isfinite(p).all():    # a sample that is not a number:
            continue                    # this column only, not the whole map
        power[:, k] = np.bincount(row_of[keep], weights=p[keep],
                                  minlength=rows) / per_row
        have[k] = True
    if not have.any() or power[:, have].max() <= 0:
        return None
    hi = float(np.log10(power[:, have].max()))
    lo = hi - RANGE
    with np.errstate(divide="ignore"):
        level = np.log10(power)
    cells = np.clip(np.rint(1. + 254. * (level - lo) / RANGE), 1, 255)
    cells[:, ~have] = 0
    data = cells.astype(np.uint8)
    return {"version": VERSION, "cols": cols, "rows": rows,
            "col_seconds": col_s, "row_hz": ROW_HZ, "seconds": span,
            "top_hz": rows * ROW_HZ, "window_seconds": nfft * dt,
            "range_decades": RANGE, "empty_cols": int((~have).sum()),
            # row by row from 0 Hz upwards, each row left (start) to right
            "data": base64.b64encode(data.tobytes()).decode("ascii")}


def cells(m):
    """The stored map back as a rows x cols array of 0..255 (for tests and
    tools; the page decodes it itself)."""
    raw = np.frombuffer(base64.b64decode(m["data"]), np.uint8)
    return raw.reshape(m["rows"], m["cols"])


def key(axis, chip, repeat=1):
    """Where a recording's map is kept: 'x|adxl345|1', 'a|beacon|2'."""
    return "%s|%s|%d" % (axis, chip, int(repeat or 1))
