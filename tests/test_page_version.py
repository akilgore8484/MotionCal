"""The dashboard page names the version it belongs to (0.42.3): by that it
notices when a browser shows a page kept from before an update."""
import os
import re
import unittest

from motioncal import __version__

PAGE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "web", "index.html")


class PageVersion(unittest.TestCase):
    def test_the_page_and_the_package_agree(self):
        with open(PAGE, encoding="utf-8") as f:
            found = re.findall(r'const PAGE_VERSION="([\w.]+)"', f.read())
        self.assertEqual(found, [__version__])


if __name__ == "__main__":
    unittest.main()
