"""The extruder tune's run-current code against the REAL current helpers of
stock Klipper and Kalico (0.40.2, after the independent review).

MotionCal works out what the driver would hold for a requested current with
the firmware's own arithmetic before it writes anything. These tests build
the firmware's helper classes (TMC2208/2209/2130, TMC5160, TMC2240; on
Kalico also with driver_CS) on a pretend config and check, for each:

- what is worked out is exactly what SET_TMC_CURRENT then does, and working
  it out changes nothing and cannot shut Klipper down;
- a request the firmware would refuse or shut down on is never sent;
- nan, inf, zero and negative currents are never sent;
- the two steps are held inside 10 %, and the start comes back bit for bit
  (fields and what the helper remembers), also from a restore.

They need a checkout of the firmware and are skipped without one. Point
MOTIONCAL_KLIPPER_TREE / MOTIONCAL_KALICO_TREE at the trees (and
MOTIONCAL_KLIPPER_PYTHON at a Python that can import klippy).
"""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
TREES = {"stock": os.environ.get("MOTIONCAL_KLIPPER_TREE", "/home/claude/ref/klipper"),
         "kalico": os.environ.get("MOTIONCAL_KALICO_TREE", "/tmp/kalico_src/be")}
PY = os.environ.get("MOTIONCAL_KLIPPER_PYTHON", "/home/claude/ref/kenv/bin/python")
if not os.path.exists(PY):
    PY = sys.executable


def probe(flavour):
    tree = TREES[flavour]
    if not os.path.isdir(os.path.join(tree, "klippy", "extras")):
        raise unittest.SkipTest("no %s tree at %s" % (flavour, tree))
    r = subprocess.run([PY, os.path.join(HERE, "fw_current_probe.py"), tree, flavour,
                        REPO], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        if "ModuleNotFoundError" in r.stderr or "ImportError" in r.stderr:
            raise unittest.SkipTest("the %s tree cannot be imported here: %s"
                                    % (flavour, r.stderr.strip().splitlines()[-1]))
        raise AssertionError(r.stderr[-2000:])
    return json.loads(r.stdout)


class RealHelpers(unittest.TestCase):
    def check(self, flavour, least):
        out = probe(flavour)
        bad = ["%s | %s | %s" % (x["case"], x["check"], x["detail"])
               for x in out if not x["ok"]]
        self.assertEqual(bad, [])
        self.assertGreaterEqual(len(out), least)
        return out

    def test_stock_klipper(self):
        out = self.check("stock", 130)
        # stock Klipper returns a read-back unchanged
        self.assertFalse([x for x in out if x["check"].startswith("info")
                          and x["detail"].startswith("DIFFERENT")])

    def test_kalico(self):
        out = self.check("kalico", 160)
        # the reason the request is remembered: on Kalico's TMC5160 and
        # TMC2240 a read-back asked for again lands lower
        diff = [x["case"] for x in out if x["check"].startswith("info")
                and x["detail"].startswith("DIFFERENT")]
        self.assertTrue(any("tmc5160" in c for c in diff))
        self.assertTrue(any("tmc2240" in c for c in diff))
        # with driver_CS the firmware would shut down on some requests, and
        # every one of them was refused beforehand
        cs = [x for x in out if "driver_CS" in x["case"]
              and x["check"].startswith("worked out")]
        self.assertTrue(cs and all(x["ok"] for x in cs))
        self.assertTrue(any(" 0 it refuses" not in x["check"] for x in cs))


if __name__ == "__main__":
    unittest.main()
