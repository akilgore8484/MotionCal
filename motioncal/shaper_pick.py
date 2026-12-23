"""Which input shaper types MotionCal recommends, and in which order (0.40.2).

The rule: the first of MZV, EI, 2HUMP_EI, 3HUMP_EI that is good enough, which
means its fit leaves GOOD_PCT (5 %) of the vibration or less. Where Kalico
has a smooth and a classic version of a type, the one with less smoothing of
those that are good enough. ZV is never recommended.

The order follows Klipper's documentation (docs/Resonance_Compensation.md,
"Choosing input shaper"): MZV or EI for most printers, EI only when it is
noticeably better than MZV, 2HUMP_EI and 3HUMP_EI for several resonances at
once; ZV only for very low resonances, and "more sensitive to errors". The
5 % is the tolerance of that document's shaper table ("Vibration reduction
20x (5% vibration tolerance)"), the level it says EI, 2HUMP_EI and 3HUMP_EI
are tuned to; using it as the line for "good enough" is MotionCal's choice.
Kalico's smooth versions go with their classic type; of its two further
smooth types its documentation says that documentation and use cases are
limited. Community experience, as collected by Reth for the Voron community
(github.com/The-Original-Reth/Resonance-Stuff, "How to read input shaper
graphs"), says the same of ZV in practice: it is narrow, mainly cancels the
main resonance, and the test only sees part of the machine.

The firmware's own comparison of shapers is not part of this rule; its pick
is still shown. Every type the firmware fitted stays listed; this only
decides which ones are put forward. The choosing itself is in
analysis/shaper_fit.py (choose).

Pure functions; no numpy and no Klipper imports, so the Klipper module, the
report and the analysis can all use it.
"""

GOOD_PCT = 5.0
FAMILIES = (("MZV", ("mzv", "smooth_mzv")),
            ("EI", ("ei", "smooth_ei")),
            ("2HUMP_EI", ("2hump_ei", "smooth_2hump_ei")),
            ("3HUMP_EI", ("3hump_ei",)))
RECOMMENDABLE = frozenset(n for _title, members in FAMILIES for n in members)

ROLE_ORDER = {"recommended": 0, "robust": 1, "max_accel": 2}
ROLE_LABEL = {"recommended": "Recommended", "robust": "More robust",
              "max_accel": "Reaches your max_accel"}


def base_type(name):
    """'mzv(n=5, t=1.0)' -> 'mzv' (mainline Klipper's parameterised names)."""
    return str(name).split("(")[0].strip().lower()


def recommendable(name):
    return base_type(name) in RECOMMENDABLE


def caution_for(name):
    """One plain sentence for a type MotionCal never recommends, else None."""
    n = base_type(name)
    if n in RECOMMENDABLE:
        return None
    up = n.upper()
    if n == "zv":
        return ("Not recommended: ZV is a narrow shaper. It mainly cancels "
                "the one main resonance and is sensitive to the frequency "
                "being a little off.")
    if n == "smooth_zv":
        return ("Not recommended: SMOOTH_ZV is the smooth version of ZV, a "
                "narrow shaper. It mainly cancels the one main resonance and "
                "is sensitive to the frequency being a little off.")
    if n in ("smooth_zvd_ei", "smooth_si"):
        return ("Not recommended: Kalico's documentation says documentation "
                "and use cases for %s are currently limited." % up)
    if n == "zvd":
        return ("Not one of the recommended types: Klipper's documentation "
                "names MZV or EI for most printers.")
    return ("Not recommended: MotionCal does not know the shaper type %s."
            % up)


def recommended_row(entry):
    """MotionCal's recommended option of one shaper test entry (as stored in
    results.json). For a result made before 0.40.2, or one without a
    recommendation, the firmware's own pick, as before."""
    rid = (entry.get("recommend") or {}).get("id")
    if rid:
        for o in entry.get("options") or []:
            if o.get("id") == rid:
                return o
    return entry.get("recommended")


def firmware_differs(entry):
    """The firmware's own pick, when MotionCal recommends something else:
    {"shaper", "freq", "who"}; otherwise None."""
    fp = (entry.get("recommend") or {}).get("firmware_pick")
    if fp and not fp.get("same") and (entry.get("recommend") or {}).get("id"):
        return fp
    return None
