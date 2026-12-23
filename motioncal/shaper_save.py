"""Input shaper save: what was asked, what the printer then reported.

Every request to change the shaper is written down before anything is
sent, and its outcome is filled in from what the printer reports
afterwards: straight away for a change that lasts until the next restart,
and after the restart for a saved one. The dashboard shows that record, so
"saved" always means "read back from the printer", never "the command was
sent".

Pure functions and one small JSON file; no Klipper imports.
"""
import json
import os
import time

FILE = "shaper_last.json"
FREQ_TOL = 0.06          # Hz; values are sent and stored to one decimal
DAMPING_TOL = 0.0006     # sent and stored to three decimals

# states of a request
APPLYING, APPLIED, SAVING, SAVED, DIFFERS, FAILED = (
    "applying", "applied", "saving", "saved", "differs", "failed")


def asked(picks):
    """{'X': (type, freq, damping or None)} -> {'x': {type, freq, damping}}"""
    out = {}
    for ax, (t, f, d) in picks.items():
        out[ax.lower()] = {"type": str(t).lower(), "freq": round(float(f), 1),
                           "damping": None if d is None else round(float(d), 3)}
    return out


def describe(entry):
    if not entry:
        return "off"
    s = "%s %.1f Hz" % (str(entry["type"]).upper(), float(entry["freq"]))
    if entry.get("damping") is not None:
        s += " (damping %.3f)" % float(entry["damping"])
    return s


def text(axes):
    return ", ".join("%s %s" % (ax.upper(), describe(axes[ax]))
                     for ax in sorted(axes))


def differences(want, now):
    """Plain sentences, one per axis that is not what was asked for.
    Axes that were not asked about are not looked at."""
    out = []
    for ax in sorted(want):
        w, n = want[ax], (now or {}).get(ax)
        if not n:
            out.append("%s: asked for %s, the printer has no shaper on %s"
                       % (ax.upper(), describe(w), ax.upper()))
            continue
        bad = (str(n.get("type", "")).lower() != w["type"]
               or abs(float(n.get("freq", 0.)) - w["freq"]) > FREQ_TOL
               or (w.get("damping") is not None and n.get("damping") is not None
                   and abs(float(n["damping"]) - w["damping"]) > DAMPING_TOL))
        if bad:
            out.append("%s: asked for %s, the printer has %s"
                       % (ax.upper(), describe(w), describe(n)))
    return out


def configured(settings, smooth=()):
    """What printer.cfg (with its SAVE_CONFIG block) says, per axis, from the
    raw config Klipper read at start-up. None for an axis with no setting."""
    sec = (settings or {}).get("input_shaper")
    if sec is None:
        return {}
    out = {}
    for ax in "xy":
        t = sec.get("shaper_type_" + ax, sec.get("shaper_type"))
        t = None if t is None else str(t).strip().lower()
        keys = ["shaper_freq_" + ax, "smoother_freq_" + ax]
        if t in smooth or (t or "").startswith("smooth_"):
            keys.reverse()
        f = None
        for k in keys:
            if sec.get(k) not in (None, ""):
                try:
                    f = float(sec[k])
                except (TypeError, ValueError):
                    f = None
                break
        if not f or f <= 0.:
            out[ax] = None
            continue
        d = sec.get("damping_ratio_" + ax)
        try:
            d = None if d in (None, "") else round(float(d), 4)
        except (TypeError, ValueError):
            d = None
        out[ax] = {"type": t or "mzv", "freq": round(f, 2), "damping": d}
    return out


def path(data_dir):
    return os.path.join(data_dir, FILE)


_cache = {}


def load(data_dir):
    """The latest request. Read from disk once, then kept in memory: the
    dashboard asks for it every second."""
    if data_dir in _cache:
        return _cache[data_dir]
    _cache[data_dir] = rec = _read(data_dir)
    return rec


def _read(data_dir):
    try:
        with open(path(data_dir)) as f:
            rec = json.load(f)
        return rec if isinstance(rec, dict) and "asked" in rec else None
    except (OSError, ValueError):
        return None


def store(data_dir, rec):
    os.makedirs(data_dir, exist_ok=True)
    tmp = path(data_dir) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1)
    os.replace(tmp, path(data_dir))
    _cache[data_dir] = rec
    return rec


def begin(data_dir, req, want, save, before):
    return store(data_dir, {
        "req": str(req or ""), "time": time.time(), "save": bool(save),
        "asked": want, "before": before, "state": APPLYING,
        "now": None, "problems": [], "message": ""})


def finish(data_dir, rec, state, now=None, problems=(), message=""):
    rec = dict(rec, state=state, now=now, problems=list(problems),
               message=str(message or ""), checked=time.time())
    return store(data_dir, rec)


def after_restart(data_dir, now):
    """Called once Klipper is ready. A request left at 'saving' is the one
    whose SAVE_CONFIG restarted Klipper: compare what was asked with what
    the printer loaded from printer.cfg."""
    rec = load(data_dir)
    if rec is None or rec.get("state") != SAVING:
        return rec
    bad = differences(rec["asked"], now)
    return finish(data_dir, rec, DIFFERS if bad else SAVED, now=now,
                  problems=bad)
