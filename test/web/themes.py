"""The dashboard themes (0.32.0; six since 0.42.0).

For each theme (instrument = the default, slate, titanium, duotone, machined, clean): the picker, every
tab without errors or sideways overflow, readable contrast worked out from the
theme's colour variables (also inside the chart screens of titanium and
duotone, whose panels are light, and in duotone's dark header), charts and
canvases taking the theme's colours, the pointer's box matching the curves, the camera card
working as before, and the Experimental tiles, report and dialog.

    python3 test/web/themes.py PORT

Screenshots go to $MC_SHOTS (default /tmp/theme_shots) as <theme>_<tab>.png.
When the runner injects a theme (MC_THEME set, the mock writes it into
localStorage on every load) the fresh-profile default and the reload checks
are skipped, because every load starts from the injected theme.
"""
import asyncio
import json
import os
import re
import sys
import urllib.request

from playwright.async_api import async_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
BASE = "http://127.0.0.1:%d" % PORT
URL = BASE + "/motioncal/"
SHOTS = os.environ.get("MC_SHOTS", "/tmp/theme_shots")
INJECTED = os.environ.get("MC_THEME", "")
THEMES = [("instrument", "Bench instrument"), ("slate", "Slate"), ("titanium", "Titanium"),
          ("duotone", "Two-tone"), ("machined", "Machined aluminum"), ("clean", "Clean")]
NAMES = [t for t, _ in THEMES]
TABS = ["overview", "phase", "shaper", "belts", "vib", "live", "history", "exp"]
VARS = ["--bg", "--card", "--inset", "--btn", "--ink", "--ink2", "--ok", "--warn", "--bad",
        "--accent", "--onacc", "--s1", "--s2", "--s3", "--s4", "--s5"]
EXTRA = ["--link", "--navon"]
DARK_SCREENS = ("titanium", "duotone")       # light panels, dark chart screens
SERVICE = re.compile(r":715\d(/|$)")
FAILS = []
# Problems the page had before the themes, kept in view instead of hidden:
# printed at the end as KNOWN, not counted as a failure of the themes.
KNOWN = []
KNOWN_NARROW = {}      # the Vibrations table got its scroll box in 0.40.0


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok or detail == "" else "  | " + str(detail)[:400]))
    if not ok:
        FAILS.append(name)


def note(text):
    print("NOTE " + text)


# ---- colours ----------------------------------------------------------
READ_VARS = """([names, sel]) => {
  const cs = getComputedStyle(sel ? document.querySelector(sel) : document.documentElement), out = {};
  const probe = document.createElement('span'); probe.style.display = 'none'; document.body.appendChild(probe);
  for (const n of names) {
    const raw = cs.getPropertyValue(n).trim();
    probe.style.color = ''; probe.style.color = raw;
    out[n] = {raw: raw, rgb: raw && probe.style.color ? getComputedStyle(probe).color : ''};
  }
  probe.remove(); return out; }"""


def rgb(text):
    m = re.match(r"rgba?\(([^)]+)\)", text or "")
    if not m:
        return None
    parts = [p for p in re.split(r"[ ,/]+", m.group(1).strip()) if p]
    try:
        r, g, b = (float(x) for x in parts[:3])
    except ValueError:
        return None
    a = float(parts[3]) if len(parts) > 3 else 1.0
    return (r, g, b, a)


def lum(c):
    def ch(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c[0]) + 0.7152 * ch(c[1]) + 0.0722 * ch(c[2])


def ratio(fg, bg):
    a, b = lum(fg), lum(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def contrast_checks(theme, v, chart=False):
    """chart: True for the colours inside a chart screen (no page, no buttons), None for a dark header."""
    missing = [n for n in VARS if not rgb(v[n]["rgb"])]
    check("%s: every colour variable is set to a colour" % theme, not missing,
          {n: v[n]["raw"] for n in missing})
    solid = [n for n in VARS if rgb(v[n]["rgb"]) and rgb(v[n]["rgb"])[3] < 1]
    check("%s: the colour variables are solid (no transparency)" % theme, not solid, solid)
    pairs = []
    for fg in ("--ink", "--ink2", "--ok", "--warn", "--bad"):
        pairs += [(fg, bgn, 4.5) for bgn in ("--bg", "--card", "--inset")]
    pairs += [("--ink", "--btn", 4.5), ("--onacc", "--accent", 4.5)]
    if theme in ("slate", "titanium", "duotone"):       # 0.42.0: these also on a button's face
        pairs += [(fg, "--btn", 4.5) for fg in ("--ink2", "--ok", "--warn", "--bad", "--link")]
        pairs += [("--link", bgn, 4.5) for bgn in ("--bg", "--card", "--inset")]
    if chart:
        pairs = [(a, b, n) for a, b, n in pairs if b in ("--card", "--inset")]
    if chart is None:
        pairs = [(a, "--inset", 4.5) for a in ("--ink", "--ink2", "--ok", "--warn", "--bad", "--link", "--navon")] + [("--ink", "--btn", 4.5)]
    for s in () if chart is None else ("--s1", "--s2", "--s3", "--s4", "--s5"):
        pairs += [(s, "--inset", 3.0), (s, "--card", 3.0)]
    bad = []
    for fg, bgn, need in pairs:
        a, b = rgb(v[fg]["rgb"]), rgb(v[bgn]["rgb"])
        if not a or not b:
            continue
        r = ratio(a, b)
        if r < need:
            bad.append("%s on %s = %.2f (needs %.1f; %s on %s)" % (fg, bgn, r, need, v[fg]["raw"], v[bgn]["raw"]))
    check("%s: contrast of %d colour pairs" % (theme, len(pairs)), not bad, "; ".join(bad))
    return bad


# ---- page helpers -------------------------------------------------------
async def theme_now(pg):
    return await pg.evaluate("document.documentElement.dataset.theme || ''")


async def stored(pg):
    return await pg.evaluate("(()=>{try{return localStorage.getItem('motioncal.theme')}catch(e){return 'ERR'}})()")


async def menu_hidden(pg):
    return await pg.evaluate("(()=>{const m=document.getElementById('themeMenu');"
                             "return !m||m.classList.contains('hidden')})()")


async def checked(pg):
    return await pg.evaluate("[...document.querySelectorAll('#themeMenu [data-theme-pick]')]"
                             ".filter(b=>b.getAttribute('aria-checked')==='true').map(b=>b.dataset.themePick)")


async def go_tab(pg, tab, settle=700):
    await pg.click("nav button[data-tab=%s]" % tab)
    await pg.wait_for_timeout(settle)


async def overflow(pg):
    return await pg.evaluate("(()=>{const d=document.documentElement;"
                             "return [d.scrollWidth, d.clientWidth, document.body.scrollWidth]})()")


CHART_STROKES = """() => [...document.querySelectorAll('.chartbox svg path, .chartbox svg polyline, .chartbox svg line')]
  .filter(e => e.getBoundingClientRect().width > 0)
  .map(e => getComputedStyle(e).stroke)"""

CAM_SHAPE = """() => { const c = document.getElementById('cam'); if (!c) return null;
  return { hidden: c.classList.contains('hidden'),
    parts: [...c.querySelectorAll('*')].map(e => e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') +
        (typeof e.className === 'string' && e.className ? '.' + e.className.trim().split(/\\s+/).join('.') : '')),
    head: (c.querySelector('.camhead') || {innerText: ''}).innerText.replace(/\\s+/g, ' ').trim(),
    options: [...c.querySelectorAll('#camSel option')].map(o => o.textContent),
    open: !!c.querySelector('#camOpen'), close: !!c.querySelector('#camClose'), body: !!c.querySelector('.cambody'),
    inOverview: !!c.closest('#t-overview') }; }"""


async def cam_store(pg):
    return await pg.evaluate("(()=>{try{return localStorage.getItem('motioncal.cam.open')}catch(e){return 'ERR'}})()")


async def main():
    os.makedirs(SHOTS, exist_ok=True)
    try:
        cams = json.load(urllib.request.urlopen(BASE + "/server/webcams/list", timeout=10))["result"]["webcams"]
        cams = [c for c in cams if c.get("enabled") is not False]
    except Exception as e:                      # the mock always answers this; say so if it does not
        cams = None
        check("mock printer answers the webcam list", False, e)
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome",
                                    args=["--no-sandbox", "--no-proxy-server"])
        ctx = await b.new_context(viewport={"width": 1300, "height": 1000})   # a fresh profile
        pg = await ctx.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append("page error: " + str(e)[:300]))

        def on_console(m):
            if m.type != "error":
                return
            where = (m.location or {}).get("url", "")
            if SERVICE.search(where) or SERVICE.search(m.text):
                return                           # the MotionCal service is not running in this test
            errs.append("console: %s (%s)" % (m.text[:200], where[-60:]))
        pg.on("console", on_console)

        def take():
            got = list(errs)
            del errs[:]
            return got

        await pg.goto(URL)
        await pg.wait_for_timeout(1800)
        has = await pg.evaluate("[!!document.getElementById('themeBtn'), !!document.getElementById('themeMenu'),"
                                " typeof setTheme === 'function']")
        check("the page has the theme button, the menu and setTheme()", all(has), has)
        if not all(has):
            await b.close()
            print("FAIL %s" % FAILS)
            sys.exit(1)

        # ---- 1. the picker ----------------------------------------------
        first = INJECTED or "instrument"
        if INJECTED:
            note("theme %s injected by the runner: fresh-profile default and reload checks skipped" % INJECTED)
            check("injected theme is the one shown", await theme_now(pg) == INJECTED, await theme_now(pg))
        else:
            check("fresh profile starts in the default theme (instrument)", await theme_now(pg) == "instrument",
                  (await theme_now(pg), await stored(pg)))
        check("menu is closed at start", await menu_hidden(pg))
        picks = await pg.evaluate("[...document.querySelectorAll('#themeMenu [data-theme-pick]')]"
                                  ".map(b=>[b.dataset.themePick, b.tagName, b.textContent.replace(/\\s+/g,' ').trim()])")
        check("menu has one button per theme", sorted(x[0] for x in picks) == sorted(NAMES)
              and all(x[1] == "BUTTON" for x in picks), picks)
        labels = {x[0]: x[2] for x in picks}
        check("menu labels name the themes", all(lab.lower() in labels.get(t, "").lower() for t, lab in THEMES), labels)
        await pg.click("#themeBtn")
        await pg.wait_for_timeout(250)
        check("button opens the menu", not await menu_hidden(pg))
        check("the current theme is the checked one", await checked(pg) == [first], await checked(pg))
        vis = await pg.evaluate("(()=>{const r=document.getElementById('themeMenu').getBoundingClientRect();"
                                "return [r.left,r.top,r.right,r.bottom,innerWidth,innerHeight]})()")
        check("open menu lies inside the window", vis[0] >= 0 and vis[1] >= 0 and vis[2] <= vis[4] + 1
              and vis[3] <= vis[5] + 1 and vis[2] > vis[0], vis)
        await pg.screenshot(path=os.path.join(SHOTS, "%s_menu.png" % first))
        await pg.keyboard.press("Escape")
        await pg.wait_for_timeout(250)
        check("Escape closes the menu", await menu_hidden(pg))
        await pg.click("#themeBtn")
        await pg.wait_for_timeout(200)
        await pg.click("#themeBtn")
        await pg.wait_for_timeout(200)
        check("button closes the menu again", await menu_hidden(pg))
        other = "machined" if first != "machined" else "clean"
        await pg.click("#themeBtn")
        await pg.wait_for_timeout(200)
        await pg.click('#themeMenu [data-theme-pick="%s"]' % other)
        await pg.wait_for_timeout(350)
        check("a click in the menu applies the theme at once", await theme_now(pg) == other, await theme_now(pg))
        check("the click stores the choice", await stored(pg) == other, await stored(pg))
        check("the click closes the menu", await menu_hidden(pg))
        await pg.click("#themeBtn")
        await pg.wait_for_timeout(200)
        check("the menu now marks the new theme", await checked(pg) == [other], await checked(pg))
        await pg.screenshot(path=os.path.join(SHOTS, "%s_menu.png" % other))
        await pg.keyboard.press("Escape")
        await pg.wait_for_timeout(200)
        if not INJECTED:
            await pg.reload()
            await pg.wait_for_timeout(1500)
            check("the choice survives a reload (picked in the menu)", await theme_now(pg) == other,
                  (await theme_now(pg), await stored(pg)))
        for t in NAMES:
            await pg.evaluate("n => setTheme(n)", t)
            await pg.wait_for_timeout(250)
            ok = await theme_now(pg) == t and await stored(pg) == t
            check("setTheme('%s') applies and stores it" % t, ok, (await theme_now(pg), await stored(pg)))
            if not INJECTED:
                await pg.reload()
                await pg.wait_for_timeout(1300)
                check("%s survives a reload" % t, await theme_now(pg) == t, await theme_now(pg))
        bad_before = await theme_now(pg)
        await pg.evaluate("(()=>{try{setTheme('no-such-theme')}catch(e){}})()")
        await pg.wait_for_timeout(200)
        check("an unknown theme name does not leave the page without a known theme",
              await theme_now(pg) in NAMES, (bad_before, await theme_now(pg)))
        check("no errors while using the picker", not errs, take())

        # ---- per theme -----------------------------------------------------
        values, screens, cam_shapes, strokes_by_theme = {}, {}, {}, {}
        for t in NAMES:
            await pg.set_viewport_size({"width": 1300, "height": 1000})
            await pg.evaluate("n => setTheme(n)", t)
            await pg.wait_for_timeout(400)
            take()
            # 3. contrast, from the variables
            values[t] = await pg.evaluate(READ_VARS, [VARS + EXTRA, ""])
            contrast_checks(t, values[t])
            screens[t] = await pg.evaluate(READ_VARS, [VARS + EXTRA, "#scr"])
            if t in DARK_SCREENS:
                contrast_checks(t + ", inside a chart", screens[t], chart=True)
            else:
                check("%s: charts use the page's own colours" % t, screens[t] == values[t])
            if t == "duotone":
                contrast_checks(t + ", header and navigation", await pg.evaluate(READ_VARS, [VARS + EXTRA, "header"]),
                                chart=None)
            check("%s: heat maps are drawn for a %s chart background" % (t, "light" if t in ("machined", "clean") else "dark"),
                  await pg.evaluate("themeDark()") == (lum(rgb(screens[t]["--inset"]["rgb"])) < 0.2)
                  and await pg.evaluate("themeDark()") == (t not in ("machined", "clean")))

            # 2. every tab, wide
            wide_bad, vis_bad, tab_errs = [], [], []
            for tab in TABS:
                await go_tab(pg, tab, 900 if tab in ("live", "exp") else 700)
                sw, cw, bw = await overflow(pg)
                if sw > cw + 1:
                    wide_bad.append("%s: page %d px wide in a %d px window" % (tab, sw, cw))
                if not (await pg.locator("header").is_visible() and await pg.locator("nav#tabs").is_visible()):
                    vis_bad.append(tab)
                if t != await theme_now(pg):
                    vis_bad.append("%s: theme changed to %s" % (tab, await theme_now(pg)))
                e = take()
                if e:
                    tab_errs.append("%s: %s" % (tab, e))
                await pg.screenshot(path=os.path.join(SHOTS, "%s_%s.png" % (t, tab)), full_page=True)
                if tab == "shaper":
                    strokes_by_theme[t] = await pg.evaluate(CHART_STROKES)
            check("%s: no errors on any tab" % t, not tab_errs, tab_errs)
            check("%s: no sideways overflow at 1300 px on any tab" % t, not wide_bad, wide_bad)
            check("%s: header and navigation visible on every tab" % t, not vis_bad, vis_bad)

            # 5. camera
            await go_tab(pg, "overview", 900)
            shape = await pg.evaluate(CAM_SHAPE)
            if not shape:
                check("%s: camera card exists" % t, False)
            else:
                start_hidden = shape["hidden"]
                seq_ok, seq = True, []
                for _ in range(2):                  # toggle twice: ends as it started
                    await pg.click("#camBtn")
                    await pg.wait_for_timeout(500)
                    s = await pg.evaluate(CAM_SHAPE)
                    st = await cam_store(pg)
                    seq.append((s["hidden"], st))
                    want_hidden = not start_hidden if len(seq) == 1 else start_hidden
                    seq_ok = seq_ok and s["hidden"] == want_hidden and st == ("0" if want_hidden else "1")
                check("%s: Camera button shows and hides the card and remembers it" % t, seq_ok, (start_hidden, seq))
                if (await pg.evaluate(CAM_SHAPE))["hidden"]:
                    await pg.click("#camBtn")
                    await pg.wait_for_timeout(500)
                shape = await pg.evaluate(CAM_SHAPE)
                box = await pg.locator("#cam").bounding_box()
                check("%s: open camera card is on the Overview with its picker, 'open' link, close button and picture area"
                      % t, shape["inOverview"] and shape["open"] and shape["close"] and shape["body"]
                      and not shape["hidden"] and bool(box) and box["width"] > 150 and box["height"] > 100,
                      (shape, box))
                if cams is not None:
                    check("%s: camera picker lists the %d cameras" % (t, len(cams)),
                          shape["options"] == [c["name"] for c in cams], shape["options"])
                bg = await pg.evaluate("getComputedStyle(document.querySelector('.cambody')).backgroundColor")
                check("%s: picture area stays black" % t, bg == "rgb(0, 0, 0)", bg)
                await pg.locator("#cam").screenshot(path=os.path.join(SHOTS, "%s_camera.png" % t))
                await pg.click("#camClose")
                await pg.wait_for_timeout(400)
                s = await pg.evaluate(CAM_SHAPE)
                check("%s: close button hides the camera card" % t, s["hidden"] and await cam_store(pg) == "0",
                      (s["hidden"], await cam_store(pg)))
                await pg.click("#camBtn")
                await pg.wait_for_timeout(500)
                await go_tab(pg, "shaper", 500)
                await go_tab(pg, "overview", 900)
                s = await pg.evaluate(CAM_SHAPE)
                check("%s: camera card is back after leaving and returning to the Overview" % t,
                      not s["hidden"] and s["inOverview"], s)
                cam_shapes[t] = {k: shape[k] for k in ("parts", "head", "options")}
                if not start_hidden:
                    pass                             # leave it open, as found
                else:
                    await pg.click("#camClose")
                    await pg.wait_for_timeout(300)
            check("%s: no errors while using the camera" % t, not errs, take())

            # 6. Experimental: tiles, a report, its dialog
            await go_tab(pg, "exp", 900)
            try:
                await pg.wait_for_selector("#expReports [data-rep]", timeout=8000)
                tiles = await pg.evaluate("[...document.querySelectorAll('#expReports [data-rep]')]"
                                          ".map(b=>[b.dataset.rep, b.disabled, b.getBoundingClientRect().width>40])")
                check("%s: Experimental report tiles show" % t, len(tiles) >= 3 and all(x[2] for x in tiles), tiles)
                await pg.wait_for_selector("#expReports [data-rep=ex_tune]:not([disabled])", timeout=8000)
                await pg.click("#expReports [data-rep=ex_tune]")
                await pg.wait_for_selector("#expDetail [data-xs]", timeout=8000)
                shown = await pg.evaluate("(()=>{const d=document.getElementById('expDetail');"
                                          "return !!d && d.getBoundingClientRect().height>60 && !!document.getElementById('expBack')})()")
                check("%s: a tile opens its report alone, with a way back" % t, shown)
                await pg.screenshot(path=os.path.join(SHOTS, "%s_exp_report.png" % t), full_page=True)
                await pg.click("#expDetail [data-xs] >> nth=0")
                await pg.wait_for_selector("#xsDlg[open]", timeout=8000)
                await pg.wait_for_timeout(300)
                dl = await pg.evaluate("""(()=>{const d=document.getElementById('xsDlg'),r=d.getBoundingClientRect(),
                    cs=getComputedStyle(d);return {w:r.width,h:r.height,left:r.left,top:r.top,right:r.right,bottom:r.bottom,
                    iw:innerWidth,ih:innerHeight,bg:cs.backgroundColor,bgi:cs.backgroundImage,color:cs.color,
                    title:(document.getElementById('xsTitle')||{}).textContent||'',
                    buttons:['xsApply','xsSave','xsNo'].map(i=>{const e=document.getElementById(i);
                      return e?e.getBoundingClientRect().width>20:false})}})()""")
                inside = dl["left"] >= 0 and dl["top"] >= 0 and dl["right"] <= dl["iw"] + 1 and dl["bottom"] <= dl["ih"] + 1
                check("%s: the Use… dialog opens inside the window with its three buttons" % t,
                      dl["w"] > 200 and dl["h"] > 100 and inside and all(dl["buttons"]) and bool(dl["title"].strip()), dl)
                fg, bgc = rgb(dl["color"]), rgb(dl["bg"])
                if fg and bgc and bgc[3] == 1 and dl["bgi"] == "none":
                    r = ratio(fg, bgc)
                    check("%s: dialog text contrast" % t, r >= 4.5, "%.2f (%s on %s)" % (r, dl["color"], dl["bg"]))
                else:                            # a shaded panel: check against every colour of the shading
                    stops = [rgb(m) for m in re.findall(r"rgba?\([^)]*\)", dl["bgi"])]
                    stops = [s for s in stops if s and s[3] == 1]
                    if fg and stops:
                        worst = min(ratio(fg, s) for s in stops)
                        check("%s: dialog text contrast on its shaded background" % t, worst >= 4.5,
                              "%.2f (%s on %s)" % (worst, dl["color"], dl["bgi"][:90]))
                    else:
                        note("%s: dialog background is not a colour this test can read (%s / %s): contrast not computed"
                             % (t, dl["bg"], dl["bgi"][:60]))
                await pg.screenshot(path=os.path.join(SHOTS, "%s_dialog.png" % t))
                await pg.click("#xsNo")
                await pg.wait_for_timeout(300)
                check("%s: Cancel closes the dialog" % t, not await pg.evaluate("document.getElementById('xsDlg').open"))
                await pg.click("#expBack")
                await pg.wait_for_timeout(300)
            except Exception as e:
                check("%s: Experimental tiles, report and dialog" % t, False, str(e)[:300])
                try:
                    await pg.evaluate("(()=>{const d=document.getElementById('xsDlg');if(d&&d.open)d.close()})()")
                except Exception:
                    pass
            check("%s: no errors on the Experimental tab" % t, not errs, take())

            # 2. every tab again, phone width
            await pg.set_viewport_size({"width": 390, "height": 844})
            await pg.wait_for_timeout(400)
            narrow_bad, nvis_bad, nerrs = [], [], []
            for tab in TABS:
                await go_tab(pg, tab, 600)
                sw, cw, bw = await overflow(pg)
                if sw > cw + 1:
                    msg = "%s: page %d px wide in a %d px window" % (tab, sw, cw)
                    if tab in KNOWN_NARROW:
                        KNOWN.append("%s, %s (%s)" % (t, msg, KNOWN_NARROW[tab]))
                    else:
                        narrow_bad.append(msg)
                if not (await pg.locator("header").is_visible() and await pg.locator("nav#tabs").is_visible()):
                    nvis_bad.append(tab)
                e = take()
                if e:
                    nerrs.append("%s: %s" % (tab, e))
                if tab == "overview":
                    await pg.screenshot(path=os.path.join(SHOTS, "%s_overview_390.png" % t), full_page=True)
            check("%s: no sideways overflow at 390 px on any tab" % t, not narrow_bad, narrow_bad)
            check("%s: header and navigation visible at 390 px" % t, not nvis_bad, nvis_bad)
            check("%s: no errors at 390 px" % t, not nerrs, nerrs)
            tb = await pg.locator("#themeBtn").bounding_box()
            check("%s: theme button reachable at 390 px" % t, bool(tb) and tb["x"] >= 0 and tb["x"] + tb["width"] <= 391, tb)
            await pg.click("#themeBtn")
            await pg.wait_for_timeout(250)
            mv = await pg.evaluate("(()=>{const m=document.getElementById('themeMenu'),r=m.getBoundingClientRect();"
                                   "return [m.classList.contains('hidden'),r.left,r.right,innerWidth]})()")
            check("%s: theme menu fits a 390 px window" % t, not mv[0] and mv[1] >= 0 and mv[2] <= mv[3] + 1, mv)
            await pg.keyboard.press("Escape")
            await pg.wait_for_timeout(200)
            take()

        # ---- 4. charts follow the theme ----------------------------------
        await pg.set_viewport_size({"width": 1300, "height": 1000})
        s1 = {t: screens[t]["--s1"]["rgb"] for t in NAMES}
        series = {t: set(screens[t][n]["rgb"] for n in ("--s1", "--s2", "--s3", "--s4", "--s5")) for t in NAMES}
        pairs = [(a, c) for a in NAMES for c in NAMES if a != c and s1[a] != s1[c] and s1[a] and s1[c]]
        if not any(strokes_by_theme.get(t) for t in NAMES):
            check("charts follow the theme: an SVG chart with lines is on the Input shaper tab", False,
                  "no .chartbox svg lines found")
        elif not pairs:
            note("--s1 is the same in every theme (%s): chart colour change cannot be observed" % s1)
        else:
            a, c = pairs[0]
            await pg.evaluate("n => setTheme(n)", a)
            await go_tab(pg, "shaper", 900)
            sa = await pg.evaluate(CHART_STROKES)
            await pg.evaluate("n => setTheme(n)", c)          # switched while the chart is on screen
            await pg.wait_for_timeout(700)
            sc = await pg.evaluate(CHART_STROKES)
            ia = [i for i, x in enumerate(sa) if x == s1[a]]
            check("chart draws a series line in %s's --s1 (%s)" % (a, s1[a]), bool(ia), sorted(set(sa))[:8])
            if ia:
                same_shape = len(sa) == len(sc)
                moved = (same_shape and all(sc[i] == s1[c] for i in ia)) or \
                        (not same_shape and s1[c] in sc and s1[a] not in sc)
                check("the same line takes %s's --s1 (%s) as soon as the theme changes, without a reload" % (c, s1[c]),
                      moved, {"before": sorted(set(sa))[:8], "after": sorted(set(sc))[:8]})
            stale = [x for x in set(sc) if x in series[a] and x not in series[c]]
            check("no chart line keeps a colour of the previous theme", not stale, stale)
            for t in NAMES:                              # and as recorded on each theme's own pass
                st = strokes_by_theme.get(t) or []
                check("%s: Input shaper chart uses this theme's series colours" % t,
                      any(x in series[t] for x in st), sorted(set(st))[:8])
        # the box beside the pointer lies outside the chart: its marks and text must still be the chart's (0.42.0)
        for t in NAMES:
            await pg.evaluate("n => setTheme(n)", t)
            await go_tab(pg, "shaper", 900)
            hit = pg.locator("#t-shaper .chartbox .hit").first
            await hit.scroll_into_view_if_needed()
            box = await hit.bounding_box()
            await pg.mouse.move(box["x"] + box["width"] * 0.35, box["y"] + box["height"] * 0.5)
            await pg.wait_for_timeout(200)
            tip = await pg.evaluate("""() => { const e = document.getElementById('tip'), cs = getComputedStyle(e);
              return {shown: cs.display !== 'none', bg: cs.backgroundColor, color: cs.color,
                muted: getComputedStyle(e.querySelector('.muted')).color,
                marks: [...e.querySelectorAll('.sw')].map(x => getComputedStyle(x).backgroundColor),
                legend: [...document.querySelector('#t-shaper .chartbox .legend').querySelectorAll('i')].map(x => getComputedStyle(x).borderTopColor)}; }""")
            check("%s: the box beside the pointer: marks as in the chart's legend, readable text" % t,
                  tip["shown"] and tip["marks"] and all(m in tip["legend"] for m in tip["marks"])
                  and min(ratio(rgb(tip["color"]), rgb(tip["bg"])), ratio(rgb(tip["muted"]), rgb(tip["bg"]))) >= 4.5, tip)
            await pg.mouse.move(2, 2)
        check("no errors while switching themes on a chart", not errs, take())

        # ---- 4b. picker order, and a stored name this page does not know
        order = await pg.evaluate("[...document.querySelectorAll('#themeMenu [data-theme-pick]')].map(b=>b.dataset.themePick)")
        check("the picker lists the themes from dark to light", order == NAMES, order)
        if not INJECTED:
            await pg.evaluate("localStorage.setItem('motioncal.theme','no-such-theme')")
            await pg.reload()
            await pg.wait_for_timeout(1300)
            check("an unknown stored theme falls back to Bench instrument", await theme_now(pg) == "instrument", await theme_now(pg))

        # ---- 5b. camera card the same in all three ------------------------
        if len(cam_shapes) == len(NAMES):
            ref = cam_shapes[NAMES[0]]
            diff = [t for t in NAMES[1:] if cam_shapes[t] != ref]
            check("camera card has the same contents in every theme", not diff,
                  {t: cam_shapes[t] for t in [NAMES[0]] + diff})
        await b.close()
    print("screenshots: %s" % SHOTS)
    for k in KNOWN:
        print("KNOWN " + k)
    print(("ALL PASS" if not FAILS else "FAIL %s" % FAILS) + ("  (known, not from the themes: %d)" % len(KNOWN) if KNOWN else ""))
    sys.exit(1 if FAILS else 0)


asyncio.run(main())
