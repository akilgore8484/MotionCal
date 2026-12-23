"""Sensor check: is an accelerometer answering, and what can its data carry.

Judged from a short recording with the printer still. Two separate
questions are answered: is the sensor connected (`ok`), and is what it sends
complete (`lost`). No Klipper imports.
"""
import numpy as np

from .analysis import checks
from .analysis.orders import FMAX_FRACTION

MIN_SAMPLES = 100
MIN_DURATION = 0.6      # of the time asked for; less = the recording was cut
GAP_FACTOR = 1.5        # a step of more than this many sample periods = a sample missing
SERIOUS_LOSS = 0.001    # more than 1 sample in 1000 missing = a fault, not a blip
GRAVITY_FINE = 0.05     # within 5 % of 1 g: nothing to say
GRAVITY_BAD = 0.25      # beyond 25 %: the readings are wrong, not just offset


def counters(client):
    """(errors, overflows) the chip's driver counted during a recording, from
    the batches Klipper's accelerometer client collected; None where the
    driver does not report them. Timestamps cannot show a dropped sample
    reliably (Klipper spaces the samples of a batch evenly), these can."""
    out = []
    msgs = getattr(client, "msgs", None)
    for key in ("errors", "overflows"):
        vals = []
        for m in msgs or []:
            v = m.get(key) if isinstance(m, dict) else None
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                vals.append(v)
        # counted up over the recording by some drivers, per batch by others:
        # the largest value is the total in the first case and a floor in the
        # second, and in both it is zero only when nothing was lost
        out.append(int(max(vals)) if vals else None)
    return tuple(out)


def judge(t, xyz, seconds, errors=None, overflows=None):
    """-> dict for one sensor. `ok`: it answered with data that can be used.
    `lost`: evidence that samples went missing (None when there is none)."""
    t = np.asarray(t, float).ravel()
    xyz = np.asarray(xyz, float)
    n = len(t)
    if n < MIN_SAMPLES:
        return {"ok": False, "samples": int(n),
                "error": "it is configured but sent %d samples in %.1f s: check "
                         "its cable and power" % (n, seconds)}
    bad_t = int(np.count_nonzero(~np.isfinite(t)))
    bad_v = int(np.count_nonzero(~np.isfinite(xyz).all(axis=1)))
    if bad_t or bad_v:
        return {"ok": False, "samples": int(n),
                "error": "%d of %d readings are not numbers: the data is "
                         "corrupted" % (max(bad_t, bad_v), n)}
    dt = np.diff(t)
    back = int(np.count_nonzero(dt <= 0.))
    if back:
        return {"ok": False, "samples": int(n),
                "error": "its time stamps repeat or run backwards (%d times): "
                         "the data cannot be placed in time" % back}
    span = float(t[-1] - t[0])
    if span < MIN_DURATION * seconds:
        return {"ok": False, "samples": int(n), "duration_s": span,
                "error": "it recorded %.2f s of the %.1f s asked for: the "
                         "connection drops out" % (span, seconds)}
    st = checks.stationary(t, xyz)
    rate = st["rate"]
    period = float(np.median(dt))
    missing = int(np.sum(np.round(dt[dt > GAP_FACTOR * period] / period) - 1))
    lost = {}
    if missing:
        lost["missing"] = missing
    if errors:
        lost["errors"] = int(errors)
    if overflows:
        lost["overflows"] = int(overflows)
    # A sample dropped now and then is worth stating and does not disturb a
    # measurement (seen on real probes: about 1 in 30000). The chip's own
    # counters, or more than 1 in 1000 missing, mean the link is failing.
    serious = bool(errors or overflows
                   or missing > SERIOUS_LOSS * (n + missing))
    g = st["gravity"]
    off = g / checks.GRAVITY - 1.0
    out = {"ok": True, "samples": st["samples"], "rate": rate,
           "duration_s": span, "usable_hz": FMAX_FRACTION * rate,
           "max_gap_ms": st["max_gap_ms"], "lost": lost or None,
           "gaps": serious, "lost_minor": bool(lost) and not serious,
           "counters": errors is not None or overflows is not None,
           "noise_rms": st["noise_rms"], "gravity": g,
           "gravity_off": float(off),
           "gravity_state": ("ok" if abs(off) <= GRAVITY_FINE else
                             "off" if abs(off) <= GRAVITY_BAD else "bad"),
           "gravity_ok": bool(abs(off) <= GRAVITY_BAD),
           "vertical_axis": st["vertical_axis"]}
    if float(np.max(np.ptp(xyz, axis=0))) < 1e-6:
        out.update(ok=False, error="it answers, but every reading is the same "
                                   "value: the chip is not measuring")
    return out


def lost_text(lost):
    parts = []
    if lost.get("missing"):
        parts.append("about %d sample%s missing by the time stamps"
                     % (lost["missing"], "" if lost["missing"] == 1 else "s"))
    if lost.get("overflows"):
        parts.append("%d buffer overflows" % lost["overflows"])
    if lost.get("errors"):
        parts.append("%d read errors" % lost["errors"])
    return ", ".join(parts)


def gravity_text(r):
    """None when gravity reads as it should."""
    if r.get("gravity_state") in (None, "ok"):
        return None
    pct = "%.0f %% %s" % (abs(100. * r["gravity_off"]),
                          "high" if r["gravity_off"] > 0 else "low")
    if r["gravity_state"] == "off":
        return ("gravity reads %.0f mm/s^2, %s. A constant error of this size "
                "does not change frequencies or before/after comparisons; "
                "absolute amplitudes can be off by up to as much"
                % (r["gravity"], pct))
    return ("gravity reads %.0f mm/s^2, %s: the readings are wrong. Check the "
            "sensor's range setting and that it is the chip Klipper is "
            "configured for" % (r["gravity"], pct))


def sentence(r):
    if not r.get("ok"):
        return "sensor %s: NOT WORKING: %s" % (r["chip"], r.get("error") or "no data")
    s = ("sensor %s: connected, %.0f samples/s; that sampling allows up to "
         "about %.0f Hz" % (r["chip"], r["rate"], r["usable_hz"]))
    if r.get("lost") and r.get("gaps"):
        s += "; DATA LOST (%s)" % lost_text(r["lost"])
    elif r.get("lost"):
        s += ("; %s in %.1f s, too few to affect a measurement"
              % (lost_text(r["lost"]), r["duration_s"]))
    g = gravity_text(r)
    if g:
        s += "; " + g
    return s


def harmonic_speeds(usable_hz, period_mm, harmonics=(1, 2, 4)):
    """Motor speed (mm/s) up to which each motor harmonic stays inside the
    band the sampling allows: harmonic h at speed v sits at h * v / period."""
    if not usable_hz or not period_mm:
        return {}
    return {int(h): usable_hz * period_mm / h for h in harmonics}
