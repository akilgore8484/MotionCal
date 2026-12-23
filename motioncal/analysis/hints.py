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


def belt_peaks(result):
    """Hints for the belt comparison."""
    out = []
    pairs = result.get("pairs") or []
    if pairs and any(abs(p.get("diff_hz", 0)) > 3. for p in pairs) and \
            any(abs(p.get("height_diff_pct", 0)) > 20. for p in pairs):
        out.append("Where peak frequency and peak height disagree, match the "
                   "frequency first: the frequencies show tension, while "
                   "heights also depend on the belt paths and the sensor")
    lone = [h for h, _ in (result.get("unpaired_a") or [])] + \
        [h for h, _ in (result.get("unpaired_b") or [])]
    tool = [h for h in lone if TOOLHEAD_BAND[0] <= h <= TOOLHEAD_BAND[1]]
    if tool:
        out.append("A peak at %.0f Hz on one belt only. In this range that "
                   "is more often the toolhead (screws, probe mount) than a "
                   "belt; the axis test shows which" % tool[0])
    return out
