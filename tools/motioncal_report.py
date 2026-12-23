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
            z.extractall(dest)
        subdirs = [os.path.join(dest, d) for d in os.listdir(dest)
                   if os.path.isdir(os.path.join(dest, d))]
        run_dir = subdirs[0]
    survey.MIN_UM = a.min_um
    runs.analyze_motors.__defaults__ = (a.min_um,)
    res = runs.analyze_run(run_dir, a.klipper)
    print("\n".join(res["summary"]))
    print("Report: %s" % os.path.join(run_dir, "report.html"))


if __name__ == "__main__":
    main()
