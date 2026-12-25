# MotionCal - motor data: the built-in list and typed-in ("custom") motors
#
# The list (motioncal/data/motors.json) holds values read from the makers'
# own public datasheets and product pages, one source address per motor
# (docs/motors-sources.md). Nothing in it comes from another project.
#
# A motor record is a dict:
#   name            list name, lower case, e.g. "ldo-42sth48-2504ac"
#   maker           "LDO", "StepperOnline", "Moons", "Motech", "custom"
#   resistance      ohm per phase
#   inductance      henry per phase
#   holding_torque  N*m
#   max_current     rated current per phase, A (as the datasheet states it)
#   steps_per_rev   200 or 400
#   source          address of the public datasheet the numbers were read from
#   note            optional text
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import json
import math
import os

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "data", "motors.json")
KEYS = ("name", "maker", "resistance", "inductance", "holding_torque",
        "max_current", "steps_per_rev", "source", "note")

# torque: factor to N*m.  1 kgf = 9.80665 N, 1 ozf = 0.27801385 N, 1 in = 25.4 mm
TORQUE_UNITS = {"nm": 1.0, "ncm": 0.01, "mnm": 0.001,
                "kgcm": 0.0980665, "ozin": 0.27801385 * 0.0254}
TORQUE_NAMES = {"nm": "N·m", "ncm": "N·cm", "mnm": "mN·m",
                "kgcm": "kg·cm", "ozin": "oz·in"}
INDUCTANCE_UNITS = {"mh": 0.001, "h": 1.0}

# What ordinary printer motors look like (NEMA 14 to 23). Values outside
# these give a warning, never an error: the user may be right.
VOLT_RANGE = (1.0, 13.0)            # resistance x rated current, V
TORQUE_RANGE = (0.03, 3.5)          # N*m
CURRENT_RANGE = (0.2, 6.0)          # A
RESISTANCE_RANGE = (0.2, 60.0)      # ohm
INDUCTANCE_RANGE = (0.0002, 0.08)   # H  (0.2 mH .. 80 mH)
TAU_RANGE = (0.0002, 0.006)         # inductance / resistance, s
# 0.44.0 (K6): copper loss per phase at the rated current. Printer motors in
# the list lie at about 5 to 40 W per N*m of holding torque; above 60 one of
# the figures is likely wrong (a rule of thumb). Without a torque: above 15 W.
WATT_PER_NM_MAX = 120.   # LDO-36STH17-1004 (datasheet: 10 ohm, 1 A, 0.1 N*m) is 100
WATT_MAX = 15.


class MotorError(Exception):
    pass


_cache = {}


def _key(name):
    """Name as it is compared: case, '-', '_', spaces and brackets ignored."""
    return "".join(ch for ch in str(name).lower() if ch.isalnum() or ch == ".")


def _load():
    if "list" not in _cache:
        try:
            with open(DATA_FILE) as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise MotorError("the motor list cannot be read (%s)" % (e,))
        recs, index = [], {}
        for raw in data.get("motors", []):
            rec = {k: raw.get(k) for k in KEYS}
            rec["note"] = rec["note"] or ""
            recs.append(rec)
            index[_key(rec["name"])] = rec
            for alias in raw.get("aliases", ()):
                index.setdefault(_key(alias), rec)
        _cache["list"] = recs
        _cache["index"] = index
        _cache["aliases"] = {r["name"]: list(r.get("aliases", ()))
                             for r in data.get("motors", [])}
        _cache["read_on"] = data.get("read_on")
    return _cache


def names():
    """Sorted list of every motor name in the built-in list."""
    return sorted(r["name"] for r in _load()["list"])


def get(name):
    """The record for a list name (case and '_'/'-' insensitive), or None."""
    if name is None:
        return None
    rec = _load()["index"].get(_key(name))
    return dict(rec) if rec else None


def records():
    """Every record of the list, sorted by maker and name (copies)."""
    return [dict(r) for r in sorted(
        _load()["list"], key=lambda r: (r["maker"].lower(), r["name"]))]


def web_list():
    """What the dashboard's motor picker is given."""
    c = _load()
    out = []
    for r in records():
        r["aliases"] = c["aliases"].get(r["name"], [])
        out.append(r)
    return {"motors": out, "read_on": c["read_on"],
            "torque_units": [[k, TORQUE_NAMES[k]] for k in
                             ("ncm", "nm", "mnm", "kgcm", "ozin")],
            "inductance_units": [["mh", "mH"], ["h", "H"]]}


def web(custom_values=None):
    """The dashboard's one call: the list (no argument), or the check of a
    typed-in motor ({"resistance", "inductance", "inductance_unit",
    "holding_torque", "torque_unit", "max_current", "steps_per_rev"}).
    A typed-in motor that cannot be right comes back as {"error": text}."""
    if not custom_values:
        return web_list()
    c = custom_values
    try:
        rec, warnings = custom(
            c.get("resistance"), c.get("inductance"), c.get("holding_torque"),
            c.get("max_current"), c.get("steps_per_rev", 200),
            c.get("torque_unit") or "Ncm", c.get("inductance_unit") or "mH",
            c.get("name") or "custom")
    except MotorError as e:
        return {"error": str(e)}
    return {"record": rec, "warnings": warnings}


def _unit(unit):
    return "".join(ch for ch in str(unit).lower() if ch.isalnum())


def torque_to_nm(value, unit):
    """A torque in N*m from a value in N*m, N*cm, mN*m, kg*cm or oz*in."""
    u = _unit(unit).replace("kgfcm", "kgcm").replace("ozfin", "ozin")
    if u not in TORQUE_UNITS:
        raise MotorError("unknown torque unit %r (use N·m, N·cm, mN·m, "
                         "kg·cm or oz·in)" % (unit,))
    return float(value) * TORQUE_UNITS[u]


def inductance_to_h(value, unit):
    u = _unit(unit)
    if u not in INDUCTANCE_UNITS:
        raise MotorError("unknown inductance unit %r (use mH or H)" % (unit,))
    return float(value) * INDUCTANCE_UNITS[u]


def _number(value, what):
    """None for a blank, a positive float otherwise; MotorError if it
    cannot be right."""
    if value is None:
        return None
    if isinstance(value, str):
        value = value.strip().replace(",", ".")
        if value == "":
            return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise MotorError("%s: %r is not a number" % (what, value))
    if not math.isfinite(v) or v <= 0.:
        raise MotorError("%s must be above zero" % what)
    return v


def _fmt(v, digits=3):
    return ("%.*g" % (digits, v))


def check(rec):
    """Warnings (plain sentences) for values that are unlikely for a
    printer motor. Missing values are skipped."""
    out = []
    r, l = rec.get("resistance"), rec.get("inductance")
    t, i = rec.get("holding_torque"), rec.get("max_current")
    if i is not None and not CURRENT_RANGE[0] <= i <= CURRENT_RANGE[1]:
        out.append("A rated current of %s A is unusual for a printer motor "
                   "(most are between 0.4 and 3 A). Is it in amperes per "
                   "phase?" % _fmt(i))
    if r is not None and not RESISTANCE_RANGE[0] <= r <= RESISTANCE_RANGE[1]:
        out.append("A resistance of %s ohm is unusual (most printer motors "
                   "are between 0.7 and 10 ohm per phase)." % _fmt(r))
    if r is not None and i is not None:
        v = r * i
        if not VOLT_RANGE[0] <= v <= VOLT_RANGE[1]:
            out.append("Resistance times rated current is %s V. For most "
                       "printer motors it is a few volts (about 2 to 10): "
                       "check the resistance and the current." % _fmt(v))
    if r is not None and i is not None:
        w = r * i * i
        if t:
            if w / t > WATT_PER_NM_MAX:
                out.append("Resistance times rated current squared is %s W per "
                           "phase, a lot for %s N·m of holding torque (printer "
                           "motors make about 5 to 100 W per N·m; a rule of "
                           "thumb): check the resistance and the current."
                           % (_fmt(w), _fmt(t)))
        elif w > WATT_MAX:
            out.append("Resistance times rated current squared is %s W per "
                       "phase, more than printer motors usually take (a rule "
                       "of thumb): check the resistance and the current."
                       % _fmt(w))
    if l is not None and not INDUCTANCE_RANGE[0] <= l <= INDUCTANCE_RANGE[1]:
        out.append("An inductance of %s mH is unusual (most printer motors "
                   "are between 0.5 and 60 mH). Check the unit: datasheets "
                   "give it in mH." % _fmt(l * 1000.))
    elif l is not None and r is not None:
        tau = l / r
        if not TAU_RANGE[0] <= tau <= TAU_RANGE[1]:
            out.append("Inductance and resistance do not fit each other "
                       "well (inductance divided by resistance is %s ms; "
                       "for most printer motors it is 0.5 to 3 ms). Check "
                       "both values and the inductance unit."
                       % _fmt(tau * 1000.))
    if t is not None and not TORQUE_RANGE[0] <= t <= TORQUE_RANGE[1]:
        out.append("A holding torque of %s N·m (%s N·cm) is out of the "
                   "range of NEMA 14 to NEMA 23 motors (about 0.1 to "
                   "3 N·m). Check the unit." % (_fmt(t), _fmt(t * 100.)))
    return out


def custom(resistance, inductance, holding_torque, max_current,
           steps_per_rev=200, torque_unit="Ncm", inductance_unit="mH",
           name="custom"):
    """A record from typed-in values. Returns (record, warnings).

    Units are converted to the record's SI units. Blank (None) values stay
    None; callers skip what cannot be worked out without them. Raises
    MotorError for values that cannot be right."""
    r = _number(resistance, "resistance")
    l = _number(inductance, "inductance")
    t = _number(holding_torque, "holding torque")
    i = _number(max_current, "rated current")
    if l is not None:
        l = inductance_to_h(l, inductance_unit)
    if t is not None:
        t = torque_to_nm(t, torque_unit)
    steps = steps_per_rev
    if isinstance(steps, str):
        steps = steps.strip() or None
    if steps is not None:
        try:
            steps = int(float(steps))
        except (TypeError, ValueError):
            raise MotorError("steps per revolution: %r is not a number"
                             % (steps_per_rev,))
        if steps not in (200, 400):
            raise MotorError("steps per revolution must be 200 (1.8° motor) "
                             "or 400 (0.9° motor)")
    rec = {"name": str(name or "custom").strip() or "custom",
           "maker": "custom", "resistance": r, "inductance": l,
           "holding_torque": t, "max_current": i, "steps_per_rev": steps,
           "source": "", "note": "typed in"}
    warnings = check(rec)
    missing = [w for k, w in (("resistance", "resistance"),
                              ("inductance", "inductance"),
                              ("holding_torque", "holding torque"),
                              ("max_current", "rated current"),
                              ("steps_per_rev", "steps per revolution"))
               if rec[k] is None]
    if missing:
        warnings.append("Left blank: %s. What needs %s is skipped."
                        % (", ".join(missing),
                           "it" if len(missing) == 1 else "them"))
    return rec, warnings
