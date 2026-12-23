"""0.30.1: reusing shaper-only results across bed-map points gives the same
numbers as fitting each point from scratch, and leaves Klipper's code as it
was (the bed map analysis timed out on a Pi 4 without it)."""
import os
import unittest

import numpy as np

from motioncal.analysis import shaper_fit

CHECKOUTS = [p for p in (os.environ.get("KLIPPER", "/home/claude/ref/klipper"),
                         os.environ.get("KALICO", "/tmp/kalico_src/be"))
             if os.path.exists(os.path.join(p, "klippy", "extras", "shaper_calibrate.py"))]


def _cd(k, f0, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(0, 20, 1 / 3200.)
    x = np.sin(2 * np.pi * (5 + 6.5 * t) * t) * 4000 * np.exp(-((5 + 13 * t) - f0) ** 2 / 50)
    xyz = np.column_stack([x + rng.normal(0, 30, len(t)), rng.normal(0, 30, len(t)),
                           rng.normal(0, 30, len(t))])
    return k.psd(t, xyz)


def check(path):
    k = shaper_fit.KlipperFit(path)
    cds = [_cd(k, f, i) for i, f in enumerate((45., 52.))]
    names = k.default_shapers()[:2] + list(k.smoothers)[:1]
    before = {n: getattr(k.cal_mod, n, None) for n in ("estimate_shaper", "estimate_smoother")}
    plain = [k.one(cd, n, f, None, 5., 135.) for n in names for f in (44., 50.) for cd in cds]
    with k.reuse():
        fast = [k.one(cd, n, f, None, 5., 135.) for n in names for f in (44., 50.) for cd in cds]
    for a, b in zip(plain, fast):
        assert abs(float(a.vibrs) - float(b.vibrs)) < 1e-12
        assert abs(float(a.max_accel) - float(b.max_accel)) < 1e-6
        assert abs(float(a.smoothing) - float(b.smoothing)) < 1e-12
    for n, f in before.items():
        assert getattr(k.cal_mod, n, None) is f
    assert "find_max_accel" not in vars(k.cal) and "_get_shaper_smoothing" not in vars(k.cal)
    # kept between analyses: a second fitter answers from the file, same numbers
    import tempfile, shutil
    d = tempfile.mkdtemp()
    try:
        with k.reuse(d):
            [k.one(cd, n, f, None, 5., 135.) for n in names for f in (44., 50.) for cd in cds]
        files = os.listdir(d)
        assert len(files) == 1 and files[0].startswith("fit_"), files
        calls = []
        for fn in ("estimate_shaper", "estimate_smoother"):
            orig = getattr(k.cal_mod, fn, None)
            if orig is not None:
                setattr(k.cal_mod, fn, lambda *a, _o=orig, **kw: calls.append(1) or _o(*a, **kw))
        with k.reuse(d):
            again = [k.one(cd, n, f, None, 5., 135.) for n in names for f in (44., 50.) for cd in cds]
        if hasattr(k.cal_mod, "estimate_shaper"):
            assert not calls, "the stored curves were not used (%d calls)" % len(calls)
        for a, b in zip(plain, again):
            assert abs(float(a.vibrs) - float(b.vibrs)) < 1e-12
            assert abs(float(a.max_accel) - float(b.max_accel)) < 1e-6
        # a damaged file is ignored
        with open(os.path.join(d, files[0]), "wb") as f:
            f.write(b"not a cache")
        with k.reuse(d):
            k.one(cds[0], names[0], 44., None, 5., 135.)
    finally:
        shutil.rmtree(d)
    return names


@unittest.skipUnless(CHECKOUTS, "no Klipper checkout")
class Reuse(unittest.TestCase):
    def test_same_numbers_and_restored(self):
        # one process per checkout: both have modules of the same names
        import subprocess
        import sys
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for path in CHECKOUTS:
            out = subprocess.run(
                [sys.executable, "-c", "import sys; from tests.test_fit_reuse import check; "
                 "print(check(sys.argv[1]))", path],
                cwd=here, capture_output=True, text=True, timeout=600)
            self.assertEqual(out.returncode, 0, out.stderr[-2000:])
            if "kalico" in path:
                self.assertIn("smooth", out.stdout)


if __name__ == "__main__":
    unittest.main()
