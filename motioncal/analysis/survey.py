"""Phase-off motor survey: per-motor tables, phase ceiling and drift.

Weak signal at high speed is a result, not a failure: it means there is
little motor vibration left to correct there. The survey never stops on it.
"""

import math


# Provisional thresholds for the phase ceiling. MIN_UM is the smallest motor
# vibration at the toolhead treated as worth correcting; it will be set from
# print tests (VFA visibility) once real data exists.
MIN_UM = 0.10
MIN_SNR = 5.0
DRIFT_WARN = 0.25        # 25 % change of the reference speed start -> end
AXES_WARN = 1.5          # across/along or z/along above this: check axes_map


def _rms(vals):
    vals = [v for v in vals if v is not None and not math.isnan(v)]
    return float(math.sqrt(sum(v * v for v in vals) / len(vals))) if vals else None


def speed_rows(strokes):
    """Combine both directions of each speed (reference repeats kept apart)."""
    groups = {}
    for s in strokes:
        if not s.get("ok"):
            continue
        key = (s["speed"], s.get("tag", "grid"))
        groups.setdefault(key, []).append(s)
    rows = []
    for (v, tag), ss in sorted(groups.items()):
        row = {"speed": v, "tag": tag, "directions": sorted(x["sign"] for x in ss),
               "fe": ss[0]["fe"],
               "measured": sorted(set.intersection(*[set(x["measured"]) for x in ss])),
               "fs_min": min(x["fs"] for x in ss)}
        for d in ("along", "across", "z"):
            row[d + "_um"] = _rms([x["rss_um"][d] for x in ss])
            row[d + "_noise_um"] = _rms([x["noise_um"][d] for x in ss])
        row["snr"] = (row["along_um"] / row["along_noise_um"]
                      if row["along_noise_um"] else None)
        per_h = {}
        for h in row["measured"]:
            k = str(h)
            per_h[k] = {
                "freq": ss[0]["harmonics"][k]["freq"],
                "um": _rms([x["harmonics"][k]["along"]["um"] for x in ss]),
                "snr": min((x["harmonics"][k]["along"]["snr"] or 0.0) for x in ss),
                "alias_from": sorted(set(sum((x["harmonics"][k].get("alias_from", [])
                                              for x in ss), []))),
                # direction asymmetry: phase correction tables are per direction
                "dir_ratio": (max(x["harmonics"][k]["along"]["um"] for x in ss)
                              / max(min(x["harmonics"][k]["along"]["um"] for x in ss),
                                    1e-9)) if len(ss) > 1 else None,
            }
        row["harmonics"] = per_h
        row["across_ratio"] = (row["across_um"] / row["along_um"]
                               if row["along_um"] else None)
        row["z_ratio"] = row["z_um"] / row["along_um"] if row["along_um"] else None
        rows.append(row)
    return rows


def ceiling(rows, min_um=MIN_UM, min_snr=MIN_SNR):
    """Highest grid speed whose motor vibration is both measurable and big
    enough to be worth correcting. Above it the correction fades out."""
    grid = [r for r in rows if r["tag"] == "grid"]
    worth = [r["speed"] for r in grid
             if r["along_um"] is not None and r["along_um"] >= min_um
             and (r["snr"] or 0.0) >= min_snr]
    detect = [r["speed"] for r in grid if (r["snr"] or 0.0) >= min_snr]
    per_h = {}
    for r in grid:
        for k, hv in r["harmonics"].items():
            if hv["snr"] >= min_snr:
                per_h[k] = max(per_h.get(k, 0.0), r["speed"])
    return {"speed": max(worth) if worth else None,
            "detectable_up_to": max(detect) if detect else None,
            "per_harmonic_measured_up_to": per_h,
            "min_um": min_um, "min_snr": min_snr}


def drift(rows):
    refs = [r for r in rows if r["tag"] in ("ref_start", "ref_end")]
    if len(refs) != 2 or not refs[0]["along_um"]:
        return None
    a = next(r for r in refs if r["tag"] == "ref_start")
    b = next(r for r in refs if r["tag"] == "ref_end")
    change = b["along_um"] / a["along_um"] - 1.0 if a["along_um"] else None
    return {"speed": a["speed"], "start_um": a["along_um"], "end_um": b["along_um"],
            "change": change,
            "warn": change is not None and abs(change) > DRIFT_WARN}


def axes_verdict(rows):
    """Motor harmonics move the toolhead along the motor's direction; much more
    of them across it or in Z points to a wrong axes_map (or a loose mount)."""
    use = [r for r in rows if r["tag"] == "grid" and (r["snr"] or 0) >= MIN_SNR]
    if len(use) < 3:
        return None
    along = _rms([r["along_um"] for r in use])
    across = _rms([r["across_um"] for r in use]) / along
    z = _rms([r["z_um"] for r in use]) / along
    return {"points": len(use), "across_ratio": across, "z_ratio": z,
            "warn": [k for k, v in (("across", across), ("z", z)) if v > AXES_WARN]}


def summarize_motor(strokes, min_um=MIN_UM, min_snr=MIN_SNR):
    rows = speed_rows(strokes)
    skipped = [s for s in strokes if not s.get("ok")]
    peak = max((r for r in rows if r["tag"] == "grid" and r["along_um"]),
               key=lambda r: r["along_um"], default=None)
    return {"rows": rows, "ceiling": ceiling(rows, min_um, min_snr),
            "drift": drift(rows), "axes": axes_verdict(rows),
            "skipped": [{"speed": s["speed"], "sign": s["sign"],
                         "reason": s.get("reason")} for s in skipped],
            "peak": {"speed": peak["speed"], "um": peak["along_um"]} if peak else None,
            "bumps": bumps(rows)}


def bumps(rows):
    """Speeds where vibration rises above both neighbours by > 50 %: the kind
    of local peak that showed up at 150 mm/s on the test machine."""
    g = [r for r in rows if r["tag"] == "grid" and r["along_um"]]
    out = []
    for i in range(1, len(g) - 1):
        a, b, c = g[i - 1]["along_um"], g[i]["along_um"], g[i + 1]["along_um"]
        if b > 1.5 * a and b > 1.5 * c:
            out.append({"speed": g[i]["speed"], "um": b,
                        "ratio": b / max(a, c)})
    return out


def default_speeds(period_mm):
    """Motor speeds of the default electrical-frequency grid (Hz x period)."""
    fe = (25, 37.5, 50, 62.5, 75, 87.5, 100, 112.5, 125, 150, 175, 187.5, 200,
          225, 250, 275, 300, 350, 400, 450, 500)
    return [round(f * period_mm, 1) for f in fe]


def reference_speed(period_mm):
    return round(80.0 * period_mm, 1)
