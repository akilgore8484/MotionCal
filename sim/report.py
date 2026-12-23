"""Charts and a Markdown report from sim_out/results.json."""

import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from motioncal.analysis import shapers  # noqa: E402

BLUE, ORANGE = "#1f6fd6", "#d9542b"
INK, QUIET, GRID = "#171a1f", "#586170", "#e3e7ed"
plt.rcParams.update({"font.size": 10, "text.color": INK, "axes.labelcolor": INK,
                     "xtick.color": QUIET, "ytick.color": QUIET,
                     "axes.edgecolor": "#bdbdbd", "axes.spines.top": False,
                     "axes.spines.right": False})


def tradeoff_chart(res, path):
    ids = ["x3", "y1", "x1"]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6))
    for ax, sid in zip(axes, ids):
        s = next(x for x in res["scenarios"] if x["id"] == sid)
        j = s["judged"]
        ml = [j["motioncal_" + p] for p in ("quality", "balanced", "performance")]
        ax.plot([m["smoothing_um"] for m in ml], [m["ringing_um"] for m in ml],
                color=ORANGE, lw=2, marker="o", ms=8, zorder=3)
        for m, lab in zip(ml, ("quality", "balanced", "performance")):
            ax.annotate("%s %s %.1f" % (lab, m["shaper"].upper(), m["freq"]),
                        (m["smoothing_um"], m["ringing_um"]), textcoords="offset points",
                        xytext=(6, 4), fontsize=8, color=INK)
        k = j["klipper"]
        ax.plot([k["smoothing_um"]], [k["ringing_um"]], color=BLUE, marker="o",
                ms=9, ls="none", zorder=3)
        ax.annotate("Klipper %s %.1f" % (k["shaper"].upper(), k["freq"]),
                    (k["smoothing_um"], k["ringing_um"]), textcoords="offset points",
                    xytext=(0, -16), ha="center", fontsize=8, color=INK)
        label = {"x3": "X, three low-damped peaks", "y1": "Y, one peak",
                 "x1": "X, one clean peak"}[sid]
        ax.set_title("%s (unshaped: %.0f µm)" % (label, j["none"]["ringing_um"]),
                     fontsize=9, color=INK, loc="left", pad=10)
        ax.set_xlabel("Smoothing at 5000 mm/s² (µm)")
        ax.grid(color=GRID, lw=0.8)
        top = max(m["ringing_um"] for m in ml + [k])
        ax.set_ylim(0, top * 1.35)
        x0 = min(m["smoothing_um"] for m in ml + [k]) - 8
        x1 = max(m["smoothing_um"] for m in ml + [k]) + 25
        ax.set_xlim(x0, x1)
    axes[0].set_ylabel("Ringing after the move (µm)")
    fig.suptitle("Both tools remove over 90% of ringing; MotionCal trades a little "
                 "more ringing for less smoothing", x=0.01, ha="left", fontsize=11,
                 fontweight="bold", color=INK)
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def spectrum_chart(res, spectra, klipper_dir, path, sid="x3"):
    s = next(x for x in res["scenarios"] if x["id"] == sid)
    f = spectra[sid + "_freqs"]
    tr = spectra[sid + "_transfer"]
    sel = (f >= 10) & (f <= 140)
    src = shapers.ShaperSource(klipper_dir)
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 5.6), sharex=True,
                                 gridspec_kw={"height_ratios": [1.2, 1]})
    a1.plot(f[sel], tr[sel] / tr[sel].max(), color=INK, lw=1.6)
    for m in s["true_modes"]:
        a1.axvline(m["freq"], color=QUIET, lw=1, ls="--")
    for p in s["peaks"]:
        a1.annotate("%.1f Hz, ζ %.3f" % (p["freq"], p["damping"] or 0),
                    (p["freq"], p["relative"]), textcoords="offset points",
                    xytext=(6, 2), fontsize=8)
    a1.set_ylabel("Structure response\n(relative)")
    a1.set_title("Measured response finds all three modes (dashed: true modes "
                 "49.2 / 70.1 / 86.8 Hz)", loc="left", fontsize=10)
    a1.grid(color=GRID, lw=0.8)
    fr = f[sel]
    zeta = s["damping"] or 0.05
    k = s["klipper"]["recommended"]
    b = s["motioncal"]["balanced"]
    for (name, freq), col, lab in (((k["shaper"], k["freq"]), BLUE, "Klipper"),
                                   ((b["shaper"], b["freq"]), ORANGE,
                                    "MotionCal balanced")):
        A, T = src.impulses(name, freq)
        v = shapers.residual_vibration(A, T, fr, zeta)
        a2.plot(fr, v, color=col, lw=2, label="%s: %s @ %.1f Hz" % (lab, name.upper(), freq))
    for m in s["true_modes"]:
        a2.axvline(m["freq"], color=QUIET, lw=1, ls="--")
    a2.set_ylabel("Vibration left\nafter shaping")
    a2.set_xlabel("Frequency (Hz)")
    a2.set_ylim(0, 1.05)
    a2.grid(color=GRID, lw=0.8)
    a2.legend(frameon=False, fontsize=8, loc="upper right")
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def markdown(res):
    L = ["# MotionCal phase 1 – cloud simulation report", "",
         "All results come from a simulated printer, not hardware. The printer "
         "model is a set of lightly damped modes per axis plus motor microstep "
         "ripple (CoreXY) and sensor noise. Klipper's own "
         "`scripts/calibrate_shaper.py` analysed the same recordings.", ""]
    p = res["plan"]
    L += ["## Test plan", "",
          "%d moves, %.0f s, %.0f–%.0f Hz, peak %.0f mm/s and %.0f mm/s², "
          "excursion %.2f mm." % (p["moves"], p["duration_s"], p["fmin"], p["fmax"],
                                  p["max_speed"], p["max_accel"], p["max_excursion_mm"]), ""]
    L += ["## Recommendations judged on the true model", "",
          "| Scenario | Tool | Shaper | Ringing (µm) | Smoothing (µm) |",
          "| --- | --- | --- | --- | --- |"]
    for s in res["scenarios"]:
        j = s["judged"]
        L.append("| %s | none | — | %.1f | 0 |" % (s["id"], j["none"]["ringing_um"]))
        for key, lab in (("klipper", "Klipper"), ("motioncal_quality", "MotionCal quality"),
                         ("motioncal_balanced", "MotionCal balanced"),
                         ("motioncal_performance", "MotionCal performance")):
            r = j[key]
            L.append("| %s | %s | %s @ %.1f Hz | %.2f | %.1f |"
                     % (s["id"], lab, r["shaper"].upper(), r["freq"],
                        r["ringing_um"], r["smoothing_um"]))
    L += ["", "## Peak and damping accuracy", "",
          "| Scenario | True modes | Found (Hz, damping) |", "| --- | --- | --- |"]
    for s in res["scenarios"]:
        L.append("| %s | %s | %s |" % (
            s["id"], ", ".join("%.1f / %.3f" % (m["freq"], m["zeta"]) for m in s["true_modes"]),
            ", ".join("%.1f / %s" % (pk["freq"], "%.3f" % pk["damping"] if pk["damping"] else "—")
                      for pk in s["peaks"])))
    L += ["", "## Per-shaper frequency versus Klipper", "",
          "| Scenario | Shaper | MotionCal (Hz) | Klipper (Hz) | Difference |",
          "| --- | --- | --- | --- | --- |"]
    for s in res["scenarios"]:
        for name, v in s["per_type"].items():
            if v["klipper_freq"] is None:
                continue
            L.append("| %s | %s | %.1f | %.1f | %+.1f%% |" % (
                s["id"], name.upper(), v["motioncal_freq"], v["klipper_freq"], v["diff_pct"]))
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    klipper_dir, out = sys.argv[1], sys.argv[2]
    res = json.load(open(os.path.join(out, "results.json")))
    spectra = np.load(os.path.join(out, "spectra.npz"))
    tradeoff_chart(res, os.path.join(out, "tradeoff.png"))
    spectrum_chart(res, spectra, klipper_dir, os.path.join(out, "spectrum_x3.png"))
    with open(os.path.join(out, "REPORT.md"), "w") as f:
        f.write(markdown(res))
    print("ok")
