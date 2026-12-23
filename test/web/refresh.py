"""A run finishing while the page is open must reload the run list (0.6.0 bug)."""
import asyncio
from playwright.async_api import async_playwright
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 1240, "height": 900})
        n = {"runs": 0}
        pg.on("request", lambda r: r.url.endswith("/printer/motioncal/runs") and n.__setitem__("runs", n["runs"] + 1))
        await pg.goto("http://127.0.0.1:" + __import__("os").environ.get("MC_PORT", "8765") + "/motioncal/"); await pg.wait_for_timeout(2000)
        before = n["runs"]
        await pg.click("[data-act=belts]"); await pg.click("#cfYes")
        await pg.wait_for_timeout(19000)        # mock run lasts ~15 s
        print("run list loads: at open %d, after the run finished %d" % (before, n["runs"] - before))
        await b.close()
asyncio.run(main())
