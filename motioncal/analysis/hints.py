"""Plain-language hints next to measured results: what is worth checking.

These are rules of thumb, not findings. They come from the experience of
the Voron community as collected by Reth (github.com/The-Original-Reth/
Resonance-Stuff: his guide to reading input shaper graphs and his talk on
resonance), put in MotionCal's own words. Each hint says what was seen,
what it often means, and what to check; none of them changes a result.
"""

DAMPING_TYPICAL = (0.03, 0.06)  # Voron-style CoreXY (V2.4, Trident)
PEAK_TOO_LOW = 1e3              # (mm/s²)²/Hz, the highest peak of a sweep
PEAK_TOO_HIGH = 1e9
TOOLHEAD_BAND = (115., 135.)    # Hz
LOW_BAND_HZ = 25.
# 0.42.0, from the same guide; where a pattern starts is MotionCal's choice
TWIN_SHARE = 0.5        # the second peak: at least this share of the first
TWIN_APART = 0.35       # and no farther from it than this share of its frequency
TWIN_DIP = 0.8          # with a dip under this share of the smaller one between
NOTCH_DIP = 0.08        # a dip under this share "drops to nothing"
RAGGED_PEAKS = 7        # separate peaks of RAGGED_SHARE or more in one sweep
RAGGED_SHARE = 0.08


def damping(z):
    """A damping ratio above the usual range."""
    if z is None or z <= DAMPING_TYPICAL[1]:
        return None
    return ("Damping ratio %.3f. On a Voron-style CoreXY it is usually "
            "%.2f-%.2f; a higher value means a broad main peak, which often "
            "comes from something loose or binding, a soft toolhead or "
            "sensor mount, or the printer rocking on its table. Other printer "
            "types (bed slingers, frames on rubber feet) often read higher, "
            "so on those this is no cause for concern by itself"
            % (z, DAMPING_TYPICAL[0], DAMPING_TYPICAL[1]))


def peak_level(top):
    """The highest point of a sweep's spectrum far outside the usual range."""
    if top is None or top <= 0:
        return None
    if top < PEAK_TOO_LOW:
        return ("The strongest response is only %.0e. A sweep normally "
                "reaches 1e4 or more: check that the sensor is fixed firmly "
                "to the toolhead and that it is the one that moved" % top)
    if top > PEAK_TOO_HIGH:
        return ("The strongest response is %.0e, far above the usual. "
                "Check that the sensor is screwed down tight and not "
                "rattling, and that the test acceleration (accel per Hz) is "
                "not set unusually high" % top)
    return None


def peaks(found, axis=None):
    """Hints from where the significant peaks sit. `found`: [{freq,
    significant}] as the shaper fit gives them."""
    out = []
    sig = [p for p in found or [] if p.get("significant", True)]
    tool = [p["freq"] for p in sig
            if TOOLHEAD_BAND[0] <= p["freq"] <= TOOLHEAD_BAND[1]]
    if tool and len(sig) > 1:
        out.append("A clear peak at %.0f Hz. Peaks in the 115-135 Hz range "
                   "very often come from the toolhead itself: loose screws, "
                   "a probe or Tap mount, the hotend or extruder. Go over its "
                   "screws before blaming belts" % tool[0])
    low = [p["freq"] for p in sig if p["freq"] < LOW_BAND_HZ]
    if low:
        out.append("A clear response at %.0f Hz. Low-frequency peaks usually "
                   "mean something is not moving freely (binding, a belt "
                   "riding on an idler's flange, a dry rail) or the printer "
                   "is rocking on its table: try it on the floor first"
                   % low[0])
    return out


FREQ_FIRST = ("Where peak frequency and peak height disagree, match the "
              "frequency first")
ONE_BELT = " on one belt only. In this range"
LONE_NEAR_HZ = 2.0      # a stored hint's lone peak and the rating's: the same


def _scored(result):
    rt = (result or {}).get("rating")
    return isinstance(rt, dict) and rt.get("score") is not None


def belt_peaks(result):
    """Hints for the belt comparison. 0.44.1: beside a rating (a result with
    a score) they follow the rating: no "match the frequency first" (the
    rating's own sentence says whether tension is the cause), and a peak
    on one belt only is one the rating found so (rating.lone)."""
    out = []
    rated = _scored(result)
    pairs = result.get("pairs") or []
    if not rated and pairs and any(abs(p.get("diff_hz", 0)) > 3.
                                   for p in pairs) and \
            any(abs(p.get("height_diff_pct", 0)) > 20. for p in pairs):
        out.append(FREQ_FIRST + ": the frequencies show tension, while "
                   "heights also depend on the belt paths and the sensor")
    if rated:
        lone = [float(x["hz"]) for x in result["rating"].get("lone") or []
                if isinstance(x, dict) and isinstance(x.get("hz"),
                                                      (int, float))]
    else:
        lone = [h for h, _ in (result.get("unpaired_a") or [])] + \
            [h for h, _ in (result.get("unpaired_b") or [])]
    tool = [h for h in lone if TOOLHEAD_BAND[0] <= h <= TOOLHEAD_BAND[1]]
    if tool:
        out.append("A peak at %.0f Hz on one belt only. In this range that "
                   "is more often the toolhead (screws, probe mount) than a "
                   "belt; the axis test shows which" % tool[0])
    return out


def belt_hints_shown(result):
    """0.44.1: the stored hints of a belt result as they may be shown beside
    its rating (the report; the page does the same). Results analysed
    before 0.44.1 stored hints made without the rating: beside a scored
    rating, "match the frequency first" is left out, and so is a peak "on
    one belt only" that the rating does not list (within LONE_NEAR_HZ).
    Every other hint, and every hint of a result without a score, stays."""
    items = list((result or {}).get("hints") or [])
    if not _scored(result):
        return items
    lone = [float(x["hz"]) for x in result["rating"].get("lone") or []
            if isinstance(x, dict) and isinstance(x.get("hz"), (int, float))]
    out = []
    for h in items:
        h = str(h)
        if h.startswith(FREQ_FIRST):
            continue
        if ONE_BELT in h and h.startswith("A peak at "):
            try:
                hz = float(h[len("A peak at "):].split(" ", 1)[0])
            except ValueError:
                hz = None
            if hz is None or not any(abs(hz - x) <= LONE_NEAR_HZ
                                     for x in lone):
                continue
        out.append(h)
    return out


def _dip(freqs, psd, f0, f1):
    """The lowest point of the curve between two frequencies."""
    v = [float(p) for f, p in zip(freqs, psd) if f0 < f < f1]
    return min(v) if v else None


def twins(freqs, psd, found):
    """Two peaks of similar height close together: {"freqs": (low, high),
    "notch": the curve drops to almost nothing between them} or None.
    found: the sweep's peaks [{freq, psd}], without those above the sweep."""
    ps = sorted(found or [], key=lambda p: -float(p.get("psd") or 0.))
    if len(ps) < 2:
        return None
    a = ps[0]
    for b in ps[1:]:
        if b["psd"] < TWIN_SHARE * a["psd"]:
            return None
        lo, hi = sorted((float(a["freq"]), float(b["freq"])))
        if hi - lo > TWIN_APART * float(a["freq"]):
            continue
        d = _dip(freqs, psd, lo, hi)
        if d is not None and d < TWIN_DIP * b["psd"]:
            return {"freqs": (lo, hi), "notch": d < NOTCH_DIP * b["psd"]}
    return None


def shape(freqs, psd, found):
    """Hints from the shape of the curve (0.42.0): two peaks close together,
    a gap between them that drops to nothing, and a ragged curve."""
    out = []
    t = twins(freqs, psd, found)
    if t and t["notch"]:
        out.append("Two peaks, at %.0f and %.0f Hz, with a gap between them "
                   "that drops to almost nothing. That can be two separate "
                   "resonances (the belts, or a part on the toolhead); it can "
                   "also come from a worn or rough bearing, a linear rail, or "
                   "a cable chain or umbilical that pulls on the toolhead"
                   % t["freqs"])
    elif t:
        out.append("Two peaks of similar height close together, at %.0f and "
                   "%.0f Hz. That often means unequal belt tension or a loose "
                   "part on the toolhead" % t["freqs"])
    top = max([float(p.get("psd") or 0.) for p in found or []] or [0.])
    many = [p for p in found or [] if p.get("psd", 0.) >= RAGGED_SHARE * top]
    if len(many) >= RAGGED_PEAKS:
        out.append("A ragged curve with %d separate peaks. That often comes "
                   "from a fan running during the test, a sensor that is not "
                   "fixed firmly, or a cable tugging at the toolhead"
                   % len(many))
    return out
