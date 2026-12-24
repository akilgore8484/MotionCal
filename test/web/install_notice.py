"""0.40.3: the sentence "MotionCal was updated and needs one more step: run
~/MotionCal/install.sh once." on the Status card.

After an update through Moonraker install.sh has not run. When the new code
needs it, the Klipper module keeps that sentence as the last line of the
status log (motioncal/installrev.py), and the page, unchanged, draws the log
in the Status card. This test starts its own mock printer (no data needed),
once without and once with the notice, and looks at the card in every
themes.

  python3 test/web/install_notice.py [screenshot folder]

This file may be distributed under the terms of the GNU GPLv3 license.
"""
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
from motioncal import installrev      # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else ""
SENTENCE = installrev.message()
THEMES = ("instrument", "slate", "titanium", "duotone", "machined", "clean")
FAILS = []


def check(ok, what):
    print(("ok    " if ok else "FAIL  ") + what)
    if not ok:
        FAILS.append(what)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_mock(work, notice, theme):
    cfg, root = os.path.join(work, "config"), os.path.join(work, "mainsail")
    os.makedirs(cfg, exist_ok=True)
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, "index.html"), "w") as f:
        f.write("<html>mainsail</html>")
    port = free_port()
    env = dict(os.environ, PYTHONUNBUFFERED="1", MOCK_THEME=theme,
               MOCK_INSTALL_NOTICE="1" if notice else "0",
               MC_KLIPPY_STATE=os.path.join(work, "klippy_state.json"))
    log = open(os.path.join(work, "mock.log"), "wb")
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_moonraker.py"),
                             cfg, root, str(port)], env=env, stdout=log,
                            stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            urllib.request.urlopen("http://127.0.0.1:%d/motioncal/" % port, timeout=1).read()
            return proc, port
        except Exception:
            if proc.poll() is not None:
                break
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("the mock printer did not start; see %s" % os.path.join(work, "mock.log"))


async def look(browser, port):
    pg = await browser.new_page(viewport={"width": 1280, "height": 900})
    await pg.goto("http://127.0.0.1:%d/motioncal/" % port)
    await pg.wait_for_selector("#st h2", timeout=15000)
    await pg.wait_for_timeout(1500)
    info = await pg.evaluate("""() => {
        const l = document.getElementById('log'), st = document.getElementById('st');
        if (!l) return null;
        const r = l.getBoundingClientRect(), c = st.getBoundingClientRect();
        return {text: l.textContent, hidden: l.classList.contains('hidden'),
                inCard: st.contains(l), w: r.width, h: r.height,
                inside: r.left >= c.left - 1 && r.right <= c.right + 1,
                atEnd: l.scrollTop + l.clientHeight >= l.scrollHeight - 2,
                theme: document.documentElement.dataset.theme || ''};
    }""")
    return pg, info


async def main():
    work = tempfile.mkdtemp(prefix="mc-install-notice-")
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                        args=["--no-sandbox", "--no-proxy-server"])
            # without the notice: the card has no such line
            proc, port = start_mock(os.path.join(work, "plain"), False, THEMES[0])
            try:
                pg, info = await look(b, port)
                check(info is not None and SENTENCE not in info["text"],
                      "installation current: the Status card does not show the sentence")
                await pg.close()
            finally:
                proc.kill()
            for theme in THEMES:
                proc, port = start_mock(os.path.join(work, theme), True, theme)
                try:
                    pg, info = await look(b, port)
                    lines = [x for x in (info or {}).get("text", "").split("\n") if x.strip()]
                    check(bool(info) and info["inCard"] and not info["hidden"],
                          "%s: the log is shown inside the Status card" % theme)
                    check(bool(lines) and lines[-1].endswith(SENTENCE),
                          "%s: the last line of the card's log is the sentence" % theme)
                    check(bool(info) and info["atEnd"] and info["inside"] and info["h"] > 10,
                          "%s: that line is in view (the log is scrolled to its end, inside the card)" % theme)
                    check(bool(info) and info["theme"] == theme, "%s: the theme is on" % theme)
                    # the sentence stays the last line after other lines arrive
                    await pg.evaluate("""async () => { await fetch('/printer/motioncal/run', {method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({command: 'status', args: {}})}) }""")
                    await pg.wait_for_timeout(2500)
                    text = await pg.evaluate("() => document.getElementById('log').textContent")
                    lines = [x for x in text.split("\n") if x.strip()]
                    check(len(lines) >= 2 and lines[-1].endswith(SENTENCE)
                          and sum(1 for x in lines if x.endswith(SENTENCE)) == 1,
                          "%s: after another log line it is still the last, and there once" % theme)
                    if SHOTS:
                        os.makedirs(SHOTS, exist_ok=True)
                        await pg.screenshot(path=os.path.join(SHOTS, "install-notice-%s.png" % theme))
                    await pg.close()
                finally:
                    proc.kill()
            await b.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("install_notice: %s" % ("all ok" if not FAILS else "%d FAILED" % len(FAILS)))
    return 1 if FAILS else 0


sys.exit(asyncio.run(main()))
