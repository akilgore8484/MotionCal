"""Run MotionCal's run-current code against the REAL current helpers of a
firmware tree (stock Klipper or Kalico). Called by test_extruder_firmware.py
in a process of its own, because the two trees name their modules alike:

    python fw_current_probe.py <tree> stock|kalico <motioncal repo>

Prints one JSON list of {"case", "check", "ok", "detail"}. Nothing here
talks to a printer: the helpers are built on a pretend config and a pretend
driver connection that only records what would be sent.
"""
import json
import math
import sys

tree, flavour, repo = sys.argv[1:4]
sys.dont_write_bytecode = True
sys.path.insert(0, repo)
if flavour == "stock":
    sys.path.insert(0, tree + "/klippy")
    import extras.tmc as tmc
    import extras.tmc2130 as m2130
    import extras.tmc2208 as m2208
    import extras.tmc2209 as m2209
    import extras.tmc5160 as m5160
    import extras.tmc2240 as m2240
    H2130 = m2130.TMCCurrentHelper
else:
    sys.path.insert(0, tree)
    import klippy.extras.tmc as tmc
    import klippy.extras.tmc2130 as m2130
    import klippy.extras.tmc2208 as m2208
    import klippy.extras.tmc2209 as m2209
    import klippy.extras.tmc5160 as m5160
    import klippy.extras.tmc2240 as m2240
    H2130 = m2130.TMC2130CurrentHelper

from motioncal import exp_extruder as ex  # noqa: E402

SENT = object()
OUT = []


def note(case, check, ok, detail=""):
    OUT.append({"case": case, "check": check, "ok": bool(ok), "detail": str(detail)})


class Printer:
    def __init__(self):
        self.shut = []

    def invoke_shutdown(self, msg, *a):
        self.shut.append(str(msg))

    def get_start_args(self):
        return {"debugoutput": "x"}

    def lookup_object(self, name, default=None):
        return default


class Cfg:
    def __init__(self, printer, **o):
        self.printer, self.o = printer, o

    def get_printer(self):
        return self.printer

    def get_name(self):
        return "tmc extruder"

    def _get(self, k, default):
        if k in self.o:
            return self.o[k]
        if default is SENT:
            raise KeyError(k)
        return default

    def getfloat(self, k, default=SENT, **kw):
        v = self._get(k, default)
        return v if v is None else float(v)

    def getint(self, k, default=SENT, **kw):
        v = self._get(k, default)
        return v if v is None else int(v)


class Mcu:
    def __init__(self, fields):
        self.fields, self.sent = fields, []

    def get_fields(self):
        return self.fields

    def set_register(self, name, val, print_time=None):
        self.sent.append((name, val))

    def get_tmc_frequency(self):
        return 12e6


class Cmd:
    def __init__(self, helper):
        self.current_helper = helper

    def get_status(self, t=None):
        c = self.current_helper.get_current()
        return {"run_current": c[0], "hold_current": c[1]}


class Obj:
    def __init__(self, helper, mcu):
        self.fields, self.mcu_tmc = mcu.fields, mcu
        self.get_status = Cmd(helper).get_status


class Toolhead:
    def wait_moves(self):
        pass

    def dwell(self, t):
        pass


class ML:
    """SET_TMC_CURRENT and SET_TMC_FIELD as the firmware's own commands do
    them (tmc.py, cmd_SET_TMC_CURRENT / cmd_SET_TMC_FIELD)."""

    def __init__(self, printer, helper, mcu):
        self.printer = self.gcode = self.reactor = self
        self.p, self.h, self.mcu, self.script = printer, helper, mcu, []

    def monotonic(self):
        return 0.

    def get_start_args(self):
        return {"debugoutput": "x"}

    def run_script_from_command(self, script):
        self.script.append(script)
        w = dict(x.split("=", 1) for x in script.split()[1:])
        if script.startswith("SET_TMC_FIELD"):
            self.mcu.fields.set_field(w["FIELD"], int(w["VALUE"]))
            return
        cur = float(w["CURRENT"])
        got = self.h.get_current()
        if not cur <= got[3]:
            raise RuntimeError("CURRENT must have maximum of %s" % got[3])
        if flavour == "stock":
            self.h.set_current(cur, got[2], 0.)
        else:
            self.h.set_run_current(cur)
            self.h.set_current(cur, got[2], 0.)


def build(kind, **o):
    p = Printer()
    if kind in ("tmc2209", "tmc2208", "tmc2130"):
        mod = {"tmc2209": m2209, "tmc2208": m2208, "tmc2130": m2130}[kind]
        fields = tmc.FieldHelper(mod.Fields, getattr(mod, "SignedFields", []),
                                 getattr(mod, "FieldFormatters", {}))
        cls = H2130
    elif kind == "tmc5160":
        fields = tmc.FieldHelper(m5160.Fields, m5160.SignedFields, m5160.FieldFormatters)
        cls = m5160.TMC5160CurrentHelper
    else:
        fields = tmc.FieldHelper(m2240.Fields, m2240.SignedFields, m2240.FieldFormatters)
        cls = m2240.TMC2240CurrentHelper
    mcu = Mcu(fields)
    h = cls(Cfg(p, **o), mcu)
    return p, h, mcu, Obj(h, mcu), ML(p, h, mcu)


def snap(h, mcu):
    """Everything that says what the run current is: the fields, and what
    the helper remembers."""
    f = {n: mcu.fields.get_field(n) for n in ex.CUR_FIELDS
         if mcu.fields.lookup_register(n, None) is not None}
    for a in ("actual_current", "req_run_current", "req_hold_current",
              "req_home_current"):
        if hasattr(h, a):
            f[a] = getattr(h, a)
    return f


CASES = [("tmc2209", dict(sense_resistor=rs, run_current=rc))
         for rs in (0.110, 0.100) for rc in (0.30, 0.70, 0.85, 0.95, 1.0, 1.4)]
CASES += [("tmc2208", dict(sense_resistor=0.110, run_current=0.6)),
          ("tmc2130", dict(sense_resistor=0.110, run_current=0.8)),
          ("tmc5160", dict(sense_resistor=0.075, run_current=0.70)),
          ("tmc5160", dict(sense_resistor=0.075, run_current=1.4)),
          ("tmc5160", dict(sense_resistor=0.022, run_current=0.85)),
          ("tmc2240", dict(rref=12000, run_current=0.70)),
          ("tmc2240", dict(rref=12000, run_current=0.52)),
          ("tmc2240", dict(rref=12300, run_current=1.2))]
if flavour == "kalico":
    CASES += [("tmc5160", dict(sense_resistor=0.075, run_current=0.70, driver_CS=7)),
              ("tmc5160", dict(sense_resistor=0.075, run_current=1.0, driver_CS=12)),
              ("tmc2240", dict(rref=12000, run_current=0.52, driver_CS=25)),
              ("tmc2240", dict(rref=12000, run_current=0.70, driver_CS=31))]

for kind, o in CASES:
    case = "%s %s %s" % (flavour, kind, " ".join("%s=%s" % kv for kv in sorted(o.items())))
    try:
        p, h, mcu, obj, ml = build(kind, **o)
    except Exception as e:
        note(case, "builds", False, "%s: %s" % (type(e).__name__, e))
        continue
    if p.shut:
        note(case, "the config itself is one the firmware takes", True,
             "skipped: the firmware refuses this config (%s)" % p.shut[0][:80])
        continue
    start = snap(h, mcu)
    cfg = o["run_current"]

    # 1. what MotionCal works out is what the firmware then really does,
    #    and working it out writes nothing and cannot shut Klipper down
    bad, refused, n = [], 0, 0
    k = int(cfg * 0.5 * 1000)
    while k <= int(min(cfg * 1.5, 1.95) * 1000):
        req = k / 1000.
        k += 7
        n += 1
        sent0 = len(mcu.sent)
        try:
            pr = ex.predict_current(obj, req)
        except ex.ExtruderError:
            pr = None
        if snap(h, mcu) != start or len(mcu.sent) != sent0 or p.shut:
            bad.append("working out %s A changed something" % req)
            break
        p2, h2, mcu2, obj2, ml2 = build(kind, **o)
        try:
            ml2.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=%s"
                                        % ex._amps(req))
            real = h2.get_current()[0]
        except Exception as e:
            real = "error %s" % e
        if p2.shut or not isinstance(real, float):
            refused += 1
            if pr is not None:
                bad.append("%s A: the firmware shuts down or fails (%s), MotionCal "
                           "worked out %.4f A" % (req, (p2.shut or [real])[0][:60],
                                                  pr["held"]))
        elif pr is None:
            bad.append("%s A: the firmware takes it, MotionCal refuses" % req)
        else:
            if abs(pr["held"] - real) > 1e-9:
                bad.append("%s A: worked out %.5f, the firmware holds %.5f"
                           % (req, pr["held"], real))
            f2 = snap(h2, mcu2)
            if any(f2.get(f) != v for f, v in pr["raw"].items()):
                bad.append("%s A: fields worked out %s, the firmware set %s"
                           % (req, pr["raw"], {f: f2.get(f) for f in pr["raw"]}))
    note(case, "worked out = what the firmware does (%d requests, %d it refuses)"
         % (n, refused), not bad, "; ".join(bad[:3]))

    # 2. not a number, or not positive: never sent
    sent = []
    for x in (float("nan"), float("inf"), -float("inf"), 0., -0.5):
        try:
            ex._set_current(ml, x, obj)
            sent.append(x)
        except ex.ExtruderError:
            pass
    note(case, "nan, inf, zero and a negative current are never sent",
         not sent and not ml.script and snap(h, mcu) == start, sent)

    # 3. the steps: inside 10 % as the firmware really holds them, upwards
    #    only on TMC2208 / TMC2209, and never a request the firmware refuses
    dmax = ex.driver_max_current(obj)
    cp = ex.current_steps(cfg, ex._held_of(obj), kind in ex.UP_DRIVERS, dmax, None,
                          None, h.get_current()[0])
    full = ex.driver_state(ml, obj)
    base, raw = ex._state_of(full), dict(full["raw"])
    steps = ex.stage_current(base, cp)
    bad = []
    if kind not in ex.UP_DRIVERS and cp["hi"] is not None:
        bad.append("a step up on %s" % kind)
    if abs(cp["ref_held"] - h.get_current()[0]) > 1e-9:
        bad.append("ref_held %.5f, the driver holds %.5f" % (cp["ref_held"],
                                                              h.get_current()[0]))
    for st in steps:
        ex._current_to(ml, obj, st)
        got = h.get_current()[0]
        if p.shut:
            bad.append("SHUTDOWN at %s A: %s" % (st["current"], p.shut[0][:60]))
            break
        if abs(got - st["cur_held"]) > 1e-9:
            bad.append("%s A asked: holds %.5f, expected %.5f" % (
                st["current"], got, st["cur_held"]))
        if abs(got / cp["ref_held"] - 1.) > ex.CURRENT_STEP + 1e-9:
            bad.append("%s A asked: %.5f A held is %.1f %% from %.5f" % (
                st["current"], got, 100. * (got / cp["ref_held"] - 1.), cp["ref_held"]))
        # back to the start between the steps, as the tune does
        ex._current_to(ml, obj, base)
        if snap(h, mcu) != start:
            bad.append("after %s A the start is not back: %s, was %s"
                       % (st["current"], snap(h, mcu), start))
    note(case, "steps %s: held as worked out, inside 10 %%, start back bit for bit"
         % (ex.steps_text(cp) or "none (%s)" % "; ".join(cp["left_out"])[:90]),
         not bad, "; ".join(bad[:3]))

    # 4. the restore after the worst case: the driver left at a step
    class C:
        th = Toolhead()
    bad = []
    for st in steps or [None]:
        if st is not None:
            ex._current_to(ml, obj, st)
        left, how, status = ex.restore(ml, C(), obj, base, raw, True)
        if left or snap(h, mcu) != start or p.shut:
            bad.append("%s: %s; now %s, was %s" % (
                st and st["current"], left, snap(h, mcu), start))
    n_cur = len([s for s in ml.script if s.startswith("SET_TMC_CURRENT")])
    note(case, "restore: every field and what the helper remembers as at the start",
         not bad, "; ".join(bad[:2]))

    # 5. a restore with nothing changed writes nothing
    ml.script[:] = []
    sent0 = len(mcu.sent)
    left, how, status = ex.restore(ml, C(), obj, base, raw, True)
    cur_writes = [s for s in ml.script if "CURRENT" in s or "FIELD=irun" in s
                  or "FIELD=ihold" in s or "FIELD=globalscaler" in s]
    note(case, "restore with the current unchanged writes no current",
         not left and not cur_writes and snap(h, mcu) == start, cur_writes)

    # 6. asking the read-back again (what 0.40.2 did before the review):
    #    recorded, so that the report shows why the request is remembered
    p3, h3, mcu3, obj3, ml3 = build(kind, **o)
    held = h3.get_current()[0]
    try:
        ml3.run_script_from_command("SET_TMC_CURRENT STEPPER=extruder CURRENT=%.3f" % held)
        again = h3.get_current()[0]
    except Exception as e:
        again = float("nan")
    note(case, "info: re-asking the read-back %.3f A gives %.3f A" % (held, again),
         True, "same" if abs(again - held) < 1e-9 else "DIFFERENT (why the request, not "
         "the read-back, is what goes back)")

    # 7. a remembered state whose request is unknown (a row queued by 0.40.1)
    p4, h4, mcu4, obj4, ml4 = build(kind, **o)
    start4 = snap(h4, mcu4)
    old = {k2: v for k2, v in ex._state_of(ex.driver_state(ml4, obj4)).items()
           if k2 not in ("cur_req", "cur_raw")}
    lo = [s for s in ex.stage_current(ex._state_of(ex.driver_state(ml4, obj4)), cp)
          if s["cur_pct"] < 0]
    if lo:
        ex._current_to(ml4, obj4, lo[0])
        left, how, status = ex.restore(ml4, C(), obj4, old, {}, True)
        f4 = snap(h4, mcu4)
        same = all(f4.get(f) == start4.get(f) for f in ex.CUR_FIELDS if f in start4)
        note(case, "a remembered state without its request still goes back to the "
             "same fields", same and not left and not p4.shut,
             "%s; now %s, was %s" % (left, f4, start4))

print(json.dumps(OUT))
