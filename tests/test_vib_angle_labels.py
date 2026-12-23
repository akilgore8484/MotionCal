"""The Vibrations dialog's "Angular resolution" labels say what the test measures.

Up to 0.40.3 the labels promised every 45, 22.5 and 11.25 degrees where the
test measured every 90 (or 45 on CoreXY), 45 and 22.5. The directions are taken
here from the Klipper module's own lines, the labels from the page.
"""
import os
import re
import textwrap
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as f:
        return f.read()


def directions(n, corexy):
    src = read("klippy_extras", "motioncal.py")
    m = re.search(r"\n( +if n_ang in \(4.*?\n +else:\n +angles = base\n)", src,
                  re.S)
    env = {"n_ang": n, "base": [45., 135.] if corexy else [0., 90.]}
    exec(textwrap.dedent(m.group(1)), env)
    return env["angles"]


def options():
    line = re.search(r"\n vang:\{.*", read("web", "index.html")).group(0)
    return re.findall(r'\["(\d+)","([^"]*)"\]', line)


class Labels(unittest.TestCase):
    def test_every_label_says_what_is_measured(self):
        seen = 0
        for val, label in options():
            m = re.match(r"(\d+) directions, every ([\d.]+)°$", label)
            if not m:
                continue
            seen += 1
            for corexy in (True, False):
                a = directions(int(val), corexy)
                self.assertEqual(len(a), int(m.group(1)), label)
                steps = {round(y - x, 6) for x, y in zip(a, a[1:])}
                self.assertEqual(steps, {float(m.group(2))}, label)
        self.assertEqual(seen, 2)

    def test_default_is_the_motor_directions(self):
        self.assertIn(("0", "Along each motor (2 directions)"), options())
        self.assertEqual(directions(0, True), [45., 135.])
        self.assertEqual(directions(0, False), [0., 90.])

    def test_the_older_setting_is_x_y_and_the_motor_directions(self):
        self.assertIn("4", dict(options()))
        self.assertEqual(directions(4, True), [0., 45., 90., 135.])
        self.assertEqual(directions(4, False), [0., 90.])


if __name__ == "__main__":
    unittest.main()
