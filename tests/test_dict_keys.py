"""A dict written with the same key twice silently keeps the last value.
0.31.0 nearly shipped a status reply whose new "pending" entry replaced the
existing one, which made the page think a test was about to start."""
import ast
import glob
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class NoDuplicateKeys(unittest.TestCase):
    def test_dict_literals(self):
        bad = []
        files = (glob.glob(os.path.join(ROOT, "motioncal", "**", "*.py"), recursive=True)
                 + glob.glob(os.path.join(ROOT, "klippy_extras", "*.py")))
        self.assertTrue(files)
        for path in files:
            with open(path) as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Dict):
                    continue
                seen = set()
                for k in node.keys:
                    if isinstance(k, ast.Constant):
                        if k.value in seen:
                            bad.append("%s:%d %r" % (os.path.relpath(path, ROOT),
                                                     k.lineno, k.value))
                        seen.add(k.value)
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
