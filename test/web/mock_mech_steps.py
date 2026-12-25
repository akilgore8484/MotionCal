"""Test-only: the lost-steps check on the mock printer (0.43.0).

The mock printer is a CoreXY with 1.8 degree motors and 20-tooth pulleys; X
homes sensorless, Y on a switch. A check takes about two seconds here. What
it "finds" follows a fixed list, one entry per check, and goes through
MotionCal's own judging (motioncal/mech/steps.py), so the texts on the card
are the real ones:
  1st check  nothing lost
  2nd        motor A lost four full steps (0.8 mm: X +0.40, Y +0.40)
  3rd        0.25 mm in X with homing that repeated to 0.15 mm: unclear
  4th on     nothing lost
/mock/fault?mech_steps=macro   homing goes through a macro that homes Z
/mock/fault?mech_steps=none    a printer the check does not cover
"""
import sys
import time

from motioncal.mech import steps

SD = 0.0125
MOTORS = {n: {"step_dist": SD, "gradient": g, "rotation_distance": 40.0,
              "full4_mm": 0.8, "tooth_mm": 2.0}
          for n, g in (("stepper_x", [1.0, 1.0]), ("stepper_y", [1.0, -1.0]))}
# motor shifts and homing scatter in mm: (A, B), (A, B)
PLAN = [((0.0125, 0.0), (0.025, 0.0125)), ((0.8, 0.0), (0.0125, 0.0)),
        ((0.25, 0.25), (0.15, 0.15))]
DONE = []


def _fault():
    main = sys.modules.get("__main__")
    return (getattr(main, "FAULT", None) or {}).get("mech_steps") or ""


def info(data):
    f = _fault()
    out = {"available": f != "none", "end_line": steps.END_LINE,
           "why": "delta printers are not covered: the check needs separate X and "
                  "Y axes (Cartesian, CoreXY and similar)" if f == "none" else "",
           "tolerance": steps.TOLERANCE, "z_hop": steps.Z_HOP,
           "sensorless": {"x": True, "y": False}, "stale": False,
           "history": list(reversed(steps.load(data)[-steps.SHOWN:])),
           "motors": {} if f == "none" else MOTORS, "homing_macro": f == "macro",
           "in_print_why": steps._macro_why("it homes Z (G28 Z)") if f == "macro" else "",
           "homing_z": "it homes Z (G28 Z)" if f == "macro" else ""}
    return out


def handle(script, data, applied):
    if not script.startswith("MOTIONCAL_STEP_CHECK"):
        return None
    applied.append(script)
    kv = dict(x.split("=", 1) for x in script.split()[1:] if "=" in x)
    main = sys.modules.get("__main__")
    web = getattr(getattr(main, "ml", None), "web", None)
    if web is not None:
        web.begin("run (mock): stepcheck")
        web.progress(0.2, "lost-steps check: homing X and Y (1 of 2)")
    time.sleep(1.0)
    if web is not None:
        web.progress(0.6, "lost-steps check: homing X and Y (2 of 2)")
    time.sleep(1.0)
    shift, scatter = PLAN[len(DONE)] if len(DONE) < len(PLAN) else ((0.0, 0.0125), (0.0125, 0.0))
    DONE.append(script)
    c0 = {"stepper_x": 20000, "stepper_y": 3000}
    c1 = {n: c0[n] - int(round(v / SD)) for n, v in zip(sorted(c0), shift)}
    c2 = {n: c1[n] - int(round(v / SD)) for n, v in zip(sorted(c0), scatter)}
    past = steps.load(data)
    raw = {"time": time.time(), "in_print": kv.get("IN_PRINT") == "1",
           "tolerance": float(kv.get("TOLERANCE", steps.TOLERANCE)),
           "z_hop": float(kv.get("Z_HOP", steps.Z_HOP)), "lift": float(kv.get("Z_HOP", steps.Z_HOP)),
           "kinematics": "corexy", "motors": MOTORS, "counts": [c0, c1, c2],
           "sensorless": {"x": True, "y": False}, "notes": [], "state": "done",
           "scatter_before": {a: [c.get("scatter_" + a) for c in past
                                  if c.get("scatter_" + a) is not None][-steps.SCATTER_PAST:]
                              for a in "xy"}}
    steps.add(data, steps.entry_of(steps.judge(raw)))
    if web is not None:
        web.end("finished")
    return True
