"""Cloud simulation for MotionCal phase 1.

For each synthetic printer: run MotionCal's sweep plan through the printer
model, analyse the recording with MotionCal, analyse the same recording with
Klipper's own scripts/calibrate_shaper.py, then judge every recommendation on
the true model (ringing and smoothing of a 5000 mm/s^2 move).

Usage: python -m sim.run_sim KLIPPER_DIR OUT_DIR
"""

import json
import os
import re
import subprocess
import sys

import numpy as np

from motioncal import motion
from motioncal.analysis import pipeline, shapers
from sim.printer_model import SimPrinter, Mode, MotorRipple, write_klipper_raw_csv
from sim.evaluate import evaluate

X3 = [Mode(49.2, 0.047, 1.0), Mode(70.1, 0.047, 0.45), Mode(86.8, 0.05, 0.3)]
Y1 = [Mode(40.4, 0.071, 1.0)]
X1 = [Mode(62.0, 0.08, 1.0)]

SCENARIOS = [
    {"id": "x3", "name": "Voron 2.4 300, X, three low-damped peaks (49/70/87 Hz)",
     "axis": "x", "modes": X3, "ripple": 1.0, "seed": 0},
    {"id": "x3_pc", "name": "Same X, motor error reduced 89% (phase correction on)",
     "axis": "x", "modes": X3, "ripple": 0.11, "seed": 0},
    {"id": "y1", "name": "Voron 2.4 300, Y, single peak (40.4 Hz)",
     "axis": "y", "modes": Y1, "ripple": 1.0, "seed": 0},
    {"id": "x1", "name": "Stiffer toolhead, X, single clean peak (62 Hz)",
     "axis": "x", "modes": X1, "ripple": 1.0, "seed": 0},
]

FIT_RE = re.compile(r"Fitted shaper '(\w+)' frequency = ([\d.]+) Hz "
                    r"\(vibrations = ([\d.]+)%, smoothing ~= ([\d.]+)\)")
ACC_RE = re.compile(r"with '(\w+)', suggested max_accel <= (\d+)")
REC_RE = re.compile(r"Recommended shaper is (\w+) @ ([\d.]+) Hz")


def klipper_reference(klipper_dir, csv_path, python):
    script = os.path.join(klipper_dir, "scripts", "calibrate_shaper.py")
    out = subprocess.run([python, script, csv_path], capture_output=True,
                         text=True, check=True).stdout
    per = {m[0]: {"freq": float(m[1]), "vibration_pct": float(m[2]),
                  "smoothing": float(m[3])} for m in FIT_RE.findall(out)}
    for name, acc in ACC_RE.findall(out):
        per[name]["max_accel"] = int(acc)
    rec = REC_RE.search(out)
    return {"per_shaper": per,
            "recommended": {"shaper": rec.group(1), "freq": float(rec.group(2))}}


def modes_for(sc):
    return sc["modes"]


def build_printer(sc, noise=60.0):
    modes_x = sc["modes"] if sc["axis"] == "x" else X3
    modes_y = sc["modes"] if sc["axis"] == "y" else Y1
    rip = MotorRipple(scale=sc["ripple"])
    return SimPrinter(modes_x=modes_x, modes_y=modes_y, ripple=rip, noise_rms=noise)


def run(klipper_dir, out_dir, python=sys.executable):
    os.makedirs(out_dir, exist_ok=True)
    src = shapers.ShaperSource(klipper_dir)
    moves = motion.plan_sweep()
    plan = motion.plan_summary(moves)
    results = {"plan": plan, "scenarios": [], "repeatability": None,
               "chips": None}
    arrays = {}
    for sc in SCENARIOS:
        sp = build_printer(sc)
        t, xyz = sp.run_sweep(moves, pipeline.AXIS_DIRECTIONS[sc["axis"]],
                              seed=sc["seed"])
        csv = os.path.join(out_dir, "sim_%s.csv" % sc["id"])
        write_klipper_raw_csv(csv, t, xyz, header="motioncal sim %s" % sc["id"])
        ml = pipeline.analyze_recording(t, xyz, sc["axis"], accel_per_hz=60,
                                        source=src)
        kl = klipper_reference(klipper_dir, csv, python)
        modes = sc["modes"]
        judged = {"none": evaluate(modes)}
        k = kl["recommended"]
        judged["klipper"] = dict(evaluate(modes, src.impulses(k["shaper"], k["freq"])),
                                 shaper=k["shaper"], freq=k["freq"])
        for prof, r in ml["fit"]["recommendations"].items():
            judged["motioncal_" + prof] = dict(
                evaluate(modes, src.impulses(r["shaper"], r["freq"])),
                shaper=r["shaper"], freq=r["freq"])
        per_type = {}
        for name, v in ml["fit"]["per_shaper"].items():
            b = v["best"]["balanced"]
            kf = kl["per_shaper"].get(name, {}).get("freq")
            per_type[name] = {"motioncal_freq": b["freq"], "klipper_freq": kf,
                              "diff_pct": None if kf is None else
                              round(100.0 * (b["freq"] - kf) / kf, 1),
                              "motioncal_vib": b["vibration_pct"],
                              "klipper_vib": kl["per_shaper"].get(name, {}).get("vibration_pct")}
        true_modes = [{"freq": m.freq, "zeta": m.zeta} for m in modes]
        results["scenarios"].append({
            "id": sc["id"], "name": sc["name"], "axis": sc["axis"],
            "true_modes": true_modes,
            "peaks": [{k2: (round(v2, 4) if isinstance(v2, float) else v2)
                       for k2, v2 in p.items()} for p in ml["peaks"]],
            "damping": ml["damping"],
            "motioncal": ml["fit"]["recommendations"],
            "klipper": kl,
            "per_type": per_type,
            "judged": judged,
        })
        arrays[sc["id"]] = {"freqs": ml["freqs"], "psd": ml["psd"],
                            "transfer": ml["transfer"]}

    # Repeatability: same printer, three noise seeds.
    reps = []
    for seed in (0, 1, 2):
        sc = dict(SCENARIOS[0], seed=seed)
        t, xyz = build_printer(sc).run_sweep(moves, (1.0, 0.0), seed=seed)
        reps.append(pipeline.analyze_recording(t, xyz, "x", accel_per_hz=60,
                                               source=src))
    results["repeatability"] = dict(
        pipeline.agreement(reps),
        recommended=[(r["fit"]["recommendations"]["balanced"]["shaper"],
                      r["fit"]["recommendations"]["balanced"]["freq"]) for r in reps])

    # Two accelerometers on the same run: different noise levels.
    chips = []
    for noise, seed in ((42.0, 5), (18.0, 6)):
        sc = SCENARIOS[0]
        t, xyz = build_printer(sc, noise=noise).run_sweep(moves, (1.0, 0.0), seed=seed)
        chips.append(pipeline.analyze_recording(t, xyz, "x", accel_per_hz=60,
                                                source=src))
    results["chips"] = pipeline.agreement(chips)

    with open(os.path.join(out_dir, "results.json"), "w") as f:
        json.dump(results, f, indent=1, default=float)
    np.savez_compressed(os.path.join(out_dir, "spectra.npz"),
                        **{"%s_%s" % (k, n): v for k, d in arrays.items()
                           for n, v in d.items()})
    return results


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], sys.argv[2]), indent=1, default=float)[:4000])
