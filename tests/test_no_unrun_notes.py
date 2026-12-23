"""No shipped file says that something has not run on a printer yet.

The owner runs every build on his printers. A line like that is out of date
the moment he does, and then he has to have it removed. This looks through
the page, the code, the documents and the release notes.
"""
import os
import re
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOT = r"(?:not|never|n't)(?: yet| been| ever| actually)*"
SAYS = re.compile(
    NOT + r" (?:run|tested|tried|printed|checked|verified|confirmed|proven)"
    r"(?: yet)? (?:on|with|by|against) (?:any |a |an )?(?:real|printer|print\b"
    r"|hardware)"
    r"|" + NOT + r" (?:on|through .{0,40}on) (?:a |any )?(?:real )?printer"
    r"|(?:not|never) (?:yet )?(?:been )?(?:run|tried|tested) yet"
    r"|not yet (?:been )?(?:run|tested|tried|through)"
    r"|a simulation, not a print|no print (?:and|or|exists)"
    r"|not (?:tested|checked): (?:anything|any|a real)"
    r"|(?:only|just) (?:been )?(?:simulated|tested in simulation)", re.I)
SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", "tests", "test"}
ENDS = (".py", ".md", ".html", ".cfg", ".sh", ".c", ".h")
# the page takes such a note out of results stored by 0.40.2 and earlier
ALLOWED = ("noLabel", "It is taken out before such a text is shown",
           'as in "Extruder vibration (adxl345, not run on a')


class NoSuchLine(unittest.TestCase):
    def test_nothing_says_it(self):
        found = []
        for d, dirs, files in os.walk(REPO):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                if not f.endswith(ENDS):
                    continue
                p = os.path.join(d, f)
                with open(p, encoding="utf-8", errors="replace") as h:
                    text = h.read()
                flat = re.sub(r"[ \t]*\n[ \t#*>/]*", " ", text)
                for m in SAYS.finditer(flat):
                    near = flat[max(0, m.start() - 90):m.end() + 90]
                    if not any(a in near for a in ALLOWED):
                        found.append("%s: ...%s..." % (
                            os.path.relpath(p, REPO), near))
        self.assertEqual(found, [])

    def test_it_would_be_seen(self):
        for s in ("This has not been run on a real printer yet.",
                  "They have not run on a real printer.", "Not yet run.",
                  "That is a simulation, not a print.",
                  "has not been tried on a real sensor",
                  "Not tested: anything in this build"):
            self.assertTrue(SAYS.search(s), s)


if __name__ == "__main__":
    unittest.main()
