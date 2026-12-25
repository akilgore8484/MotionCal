#!/usr/bin/env python3
"""Re-analyse a MotionCal run offline and rebuild its report.

    python3 tools/motioncal_report.py RUN_DIR_OR_ZIP [--klipper ~/klipper]
                                      [--min-um 0.1] [--out DIR]

RUN_DIR_OR_ZIP: a run folder (runs/<id>) or the MotionCal-<id>.zip shared
from the printer. Needs numpy; the input-shaper fit also needs a Klipper or
Kalico checkout (for the shaper definitions).
"""
import argparse
import os
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from motioncal import runs  # noqa: E402
from motioncal.analysis import survey  # noqa: E402


def run_folder(dest, names):
    """The run folder a zip extracted into dest: the one holding meta.json
    (at the top of the zip or one folder down), or None."""
    metas = sorted(n for n in names if n.replace("\\", "/").split("/")[-1]
                   == "meta.json" and n.count("/") <= 1)
    if not metas:
        return None
    d = os.path.dirname(metas[0])
    return os.path.join(dest, d) if d else dest


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run")
    ap.add_argument("--klipper", default=None, help="Klipper/Kalico checkout")
    ap.add_argument("--min-um", type=float, default=survey.MIN_UM,
                    help="smallest motor vibration worth correcting (um)")
    ap.add_argument("--out", default=None, help="where to extract a zip")
    a = ap.parse_args()
    run_dir = a.run
    if run_dir.endswith(".zip"):
        dest = a.out or tempfile.mkdtemp(prefix="motioncal-")
        with zipfile.ZipFile(run_dir) as z:
            names = z.namelist()
            z.extractall(dest)
        # 0.44.0 (J.md also-noticed): the folder the zip holds, not whichever
        # folder of DIR the system lists first
        run_dir = run_folder(dest, names)
        if run_dir is None:
            sys.exit("%s holds no MotionCal run (no meta.json)" % a.run)
    survey.MIN_UM = a.min_um
    runs.analyze_motors.__defaults__ = (a.min_um,)
    res = runs.analyze_run(run_dir, a.klipper)
    print("\n".join(res["summary"]))
    print("Report: %s" % os.path.join(run_dir, "report.html"))


if __name__ == "__main__":
    main()
