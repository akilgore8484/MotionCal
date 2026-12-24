"""A page the browser kept from an earlier MotionCal version (0.42.3).

The page comes through a small web server of this test that behaves like the
nginx of Mainsail and Fluidd: a Last-Modified date and no word on how long the
page is good for. Everything else goes on to the mock printer.

  python3 test/web/old_page.py        (MC_PORT: the mock printer's port)
"""
import asyncio
import email.utils
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from playwright.async_api import async_playwright

MOCK = "http://127.0.0.1:" + os.environ.get("MC_PORT", "8765")
bad = []


def check(ok, what, detail=""):
    print("ok  " if ok else "BAD ", what, "" if ok else detail)
    if not ok:
        bad.append(what)


OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PAGE = OPEN.open(MOCK + "/motioncal/").read().decode()
NOW = re.search(r'const PAGE_VERSION="([\w.]+)"', PAGE).group(1)
NEW = "9.9.9"           # the version after the "update"


class Web(BaseHTTPRequestHandler):
    page, printer, loads, fail, state = NOW, NOW, 0, False, "ready"

    def log_message(self, *a):
        pass

    def _go_on(self):
        n = int(self.headers.get("Content-Length") or 0)
        q = urllib.request.Request(MOCK + self.path, method=self.command,
                                   data=self.rfile.read(n) if n else None)
        if self.headers.get("Content-Type"):
            q.add_header("Content-Type", self.headers["Content-Type"])
        try:
            r = OPEN.open(q)
        except urllib.error.HTTPError as e:
            r = e
        body = r.read()
        if "objects/query" in self.path:
            body = body.replace(b'"version": "%s"' % NOW.encode(),
                                b'"version": "%s"' % Web.printer.encode())
            body = body.replace(b'"state": "ready"',
                                b'"state": "%s"' % Web.state.encode())
        self.send_response(r.status if hasattr(r, "status") else r.code)
        self.send_header("Content-Type", r.headers.get("Content-Type", ""))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = _go_on

    def do_GET(self):
        if self.path.split("?")[0] != "/motioncal/":
            return self._go_on()
        Web.loads += 1
        if Web.fail:
            self.send_response(502)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        # a page before 0.42.3 does not name its version
        body = PAGE.replace('const PAGE_VERSION="%s"' % NOW,
                            'const PAGE_VERSION="%s"' % Web.page
                            if Web.page != "0.42.2" else
                            'const OLD=1,PAGE_VERSION=""+"0.42.2"').encode()
        tag = '"%s"' % Web.page
        if self.headers.get("If-None-Match") == tag:
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("ETag", tag)
        self.send_header("Last-Modified", email.utils.formatdate(
            time.time() - 300 * 86400, usegmt=True))
        self.end_headers()
        self.wfile.write(body)


async def main():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Web)
    srv.handle_error = lambda *a: None      # a reload cuts requests short
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/motioncal/" % srv.server_address[1]
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])

        async def start(wait=2500):
            """A browser that has the page of version NOW."""
            Web.page = Web.printer = NOW
            Web.fail, Web.state = False, "ready"
            c = await b.new_context(viewport={"width": 1240, "height": 900})
            pg = await c.new_page()
            await pg.goto(url)
            await pg.wait_for_timeout(wait)
            return c, pg

        ver = lambda pg: pg.evaluate("PAGE_VERSION")
        note = lambda pg: pg.locator("#oldPage").is_visible()

        # nothing to say
        c, pg = await start()
        n = Web.loads
        await pg.wait_for_timeout(3000)
        check(not await note(pg) and Web.loads == n and await ver(pg) == NOW,
              "same version: no notice, the page is not asked for again")
        await pg.click("#ver")
        check(await pg.locator("#aboutBody").inner_text() != "" and
              ("This page\t" + NOW) in await pg.locator("#aboutBody").inner_text(),
              "the version window names the page's own version")
        await c.close()

        # the page is opened again after an update: the browser's copy comes first
        c, pg = await start()
        await pg.goto("about:blank")
        Web.page = Web.printer = NEW
        n = Web.loads
        await pg.goto(url)
        kept = Web.loads == n and await ver(pg) == NOW
        check(kept, "this web server lets the browser show the page it kept",
              "loads %d -> %d" % (n, Web.loads))
        await pg.wait_for_timeout(4000)
        check(await ver(pg) == NEW and not await note(pg),
              "an old page from the browser's memory is replaced by itself")
        n = Web.loads
        await pg.wait_for_timeout(3000)
        check(Web.loads == n, "and only once")
        await pg.goto("about:blank")
        await pg.goto(url)
        check(await ver(pg) == NEW, "opened again, it is the new page at once")
        await c.close()

        # a tab that stayed open during the update
        c, pg = await start()
        Web.page = Web.printer = NEW
        await pg.wait_for_timeout(5000)
        check(await ver(pg) == NEW and not await note(pg),
              "a tab that stayed open loads the new page")
        await c.close()

        # something is typed in: nothing is thrown away
        c, pg = await start()
        await pg.evaluate("document.body.dispatchEvent("
                          "new Event('input', {bubbles: true}))")
        Web.page = Web.printer = NEW
        await pg.wait_for_timeout(5000)
        t = await pg.locator("#oldPage").inner_text()
        check(await ver(pg) == NOW and await note(pg) and NOW in t and NEW in t
              and await pg.locator("#oldPageGo").is_visible(),
              "with something typed in: a notice with a button, no reload", t)
        await pg.click("#oldPageGo")
        await pg.wait_for_timeout(3000)
        check(await ver(pg) == NEW and not await note(pg), "the button loads it")
        await c.close()

        # a window is open
        c, pg = await start()
        await pg.click("#ver")
        Web.page = Web.printer = NEW
        await pg.wait_for_timeout(5000)
        check(await ver(pg) == NOW and await pg.locator("#about").is_visible(),
              "with a window open: no reload")
        await pg.evaluate("document.querySelector('#about').close()")
        await pg.wait_for_timeout(3000)
        check(await ver(pg) == NEW, "once it is closed, the new page comes")
        await c.close()

        # the web server still has the old page
        c, pg = await start()
        Web.printer = NEW
        n = Web.loads
        await pg.wait_for_timeout(2000)
        check(not await note(pg), "one old answer from the web server is not reported yet")
        await pg.wait_for_timeout(12000)
        t = await pg.locator("#oldPage").inner_text()
        check(await note(pg) and "restart Klipper" in t and
              not await pg.locator("#oldPageGo").is_visible() and Web.loads == n + 3
              and await ver(pg) == NOW,
              "the web server has the old page too: it says so, no reload, three requests",
              "%s loads %d" % (t, Web.loads - n))
        Web.printer = NOW
        await pg.wait_for_timeout(3000)
        check(not await note(pg), "the notice goes when the versions agree")
        await c.close()

        # Klipper names its version while it starts; the page is copied at "ready"
        c, pg = await start()
        Web.printer, Web.state = NEW, "startup"
        n = Web.loads
        await pg.wait_for_timeout(5000)
        check(Web.loads == n and not await note(pg),
              "while Klipper starts: nothing is asked, no notice")
        Web.page, Web.state = NEW, "ready"
        await pg.wait_for_timeout(4000)
        check(await ver(pg) == NEW and not await note(pg), "ready: the new page comes")
        await c.close()

        # the page is copied a moment after "ready"
        c, pg = await start()
        Web.printer = NEW
        await pg.wait_for_timeout(2500)
        Web.page = NEW
        said = await note(pg)
        await pg.wait_for_timeout(6000)
        check(not said and await ver(pg) == NEW and not await note(pg),
              "copied a moment later: no notice, the new page comes")
        await c.close()

        # a web server that fails says nothing about its page
        c, pg = await start()
        Web.page = Web.printer = NEW
        Web.fail = True
        await pg.wait_for_timeout(9000)
        check(not await note(pg), "the web server fails: no notice")
        Web.fail = False
        await pg.wait_for_timeout(5000)
        check(await ver(pg) == NEW, "it answers again: the new page comes")
        await c.close()

        # back to a version whose page does not name its version
        c, pg = await start()
        Web.page = Web.printer = "0.42.2"
        await pg.wait_for_timeout(5000)
        check(await ver(pg) == "0.42.2", "back to 0.42.2: its page is loaded")
        n = Web.loads
        await pg.wait_for_timeout(3000)
        check(Web.loads == n, "and only once")
        await c.close()
        await b.close()
    print("bad:", bad)


asyncio.run(main())
raise SystemExit(1 if bad else 0)
