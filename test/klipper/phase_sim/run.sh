#!/bin/sh
# Batch-mode check of the phase-correction step timing.
# Usage: KLIPPER=~/klipper PY=python3 ./run.sh   (MotionCal linked into klippy/extras,
#        test/klipper/mc_steptrace.py linked as well)
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KLIPPER=${KLIPPER:-$HOME/klipper}
PY=${PY:-python3}
OUT=${MC_SIM_OUT:-/tmp/mlsim}
mkdir -p "$OUT"
sed "s#\[include motioncal_test.cfg\]#[include $HERE/../motioncal_test.cfg]\n[mc_steptrace]#" \
    "$HERE/../printer.cfg" > "$OUT/printer_phase.cfg"
for r in on zero on2 zero2 mix; do
    sed "s#/tmp/mlsim#$OUT#g" "$HERE/$r.gcode" > "$OUT/$r.gcode"
    (cd "$KLIPPER" && $PY klippy/klippy.py "$OUT/printer_phase.cfg" -i "$OUT/$r.gcode" \
        -o /dev/null -d out/klipper.dict -l "$OUT/$r.log")
    echo "$r: ok"
done
MC_SIM_OUT=$OUT $PY "$HERE/analyze.py" on zero
MC_SIM_OUT=$OUT $PY "$HERE/analyze.py" on2 zero2
