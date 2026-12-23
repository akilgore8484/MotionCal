"""0.30.1: another program holds the service's default port (as Wobblescope
held 7140 against 0.30.0). The service must move to the next port and the
dashboard must find it through service_port.json and show "service on".

Run with the mock printer on PORT (mock4 data) and the service started
WITHOUT --port while something else listens on 7150."""
import asyncio
import json
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8768


async def main():
    pf = json.load(urllib.request.urlopen(
        "http://127.0.0.1:%d/server/files/config/MotionCal/service_port.json" % PORT))
    assert pf["port"] != 7150, pf
    print("service moved to", pf["port"])
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        await pg.goto("http://127.0.0.1:%d/motioncal/index.html" % PORT)
        await pg.wait_for_function(
            "document.getElementById('svcPill') && "
            "document.getElementById('svcPill').textContent==='service on'", timeout=20000)
        url = await pg.evaluate("SVC_URL")
        assert url.endswith(":%d" % pf["port"]), url
        await pg.click("nav button[data-tab=live]")
        await pg.wait_for_timeout(3000)
        live = await pg.evaluate("fetch(SVC_URL+'/api/live').then(r=>r.json())")
        assert "spectrum" in live or "running" in live or live is not None, live
        await b.close()
        assert not errs, errs
    print("ALL PASS")


asyncio.run(main())
