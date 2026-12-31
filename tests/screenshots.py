"""README pictures: every page of the portal in demo mode, the tour GIF and the themes sheet.

Run on a workstation with Playwright (Chromium), Pillow and ffmpeg:
    python3 tests/screenshots.py
It starts the portal from config/portal on a free port (demo data, no ClickHouse) and writes
docs/img/*.png (256 colours, so the repository stays small), docs/img/themes.png and docs/img/tour.gif.
"""
import os, subprocess, sys, tempfile, time, urllib.request, socket
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _common import PORTAL
from playwright.sync_api import sync_playwright

s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
tmp = tempfile.mkdtemp()
env = dict(os.environ, PORTAL_PORT=str(port), PORTAL_DATA_DIR=tmp, HYDRA_SKILLS_DATA=tmp + "/sk", HYDRA_SECRETS_DIR=tmp,
           CLICKHOUSE_HOST="", HYDRA_SKILLS_DIR=str(PORTAL.parent / "holmes" / "skills"))
p = subprocess.Popen([sys.executable, str(PORTAL / "server.py")], cwd=str(PORTAL), env=env,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(100):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1); break
    except OSError:
        time.sleep(0.1)
out = tempfile.mkdtemp()
IMG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs", "img")
W, H = 1600, 1000
only = set(sys.argv[1:])


def page(b, tab, theme="hydra"):
    pg = b.new_page(viewport={"width": W, "height": H}, device_scale_factor=1,
                    extra_http_headers={"Remote-User": "admin", "Remote-Groups": "Hydra-SuperAdmins"})
    pg.add_init_script(f"localStorage.setItem('hydra.theme', JSON.stringify({{id: '{theme}', size: 'm'}}))")
    pg.goto(f"http://127.0.0.1:{port}/?demo=1#{tab}")
    pg.wait_for_timeout(2500)
    return pg


def shot(name, tab, action=None, theme="hydra", clip_sel=None):
    if only and name not in only:
        return
    pg = page(b, tab, theme)
    if action:
        action(pg)
    if clip_sel:
        pg.locator(clip_sel).first.screenshot(path=f"{out}/{name}.png")
    else:
        pg.screenshot(path=f"{out}/{name}.png")
    pg.close()
    print("ok", name)


def open_incident(pg):
    pg.locator("button.inc-title").first.click(); pg.wait_for_timeout(1000)
    pg.locator(".inc.open .ch-tool").first.click(); pg.wait_for_timeout(300)   # the AI timeline with one step's details
    pg.evaluate("""() => { const log = document.querySelector('.inc.open .ask-log'); if (log) log.scrollTop = 0;
        document.querySelector('.inc.open .inc-actions')?.scrollIntoView({ block: 'center' }); }""")
    pg.wait_for_timeout(500)


def open_table(pg):
    pg.locator("#inc-view-table").click()
    pg.locator("tr.irow").nth(1).click()
    pg.wait_for_timeout(1200)


def open_log_row(pg):
    pg.locator("#panel-logs tr.row").nth(1).click(); pg.wait_for_timeout(1200)
    pg.mouse.wheel(0, 250); pg.wait_for_timeout(500)


def ask(pg):
    t = pg.locator("#panel-ask textarea").first
    t.fill("Why did the uplink Gi1/0/24 on access-sw-17 go down at 07:41?")
    t.press("Enter"); pg.wait_for_timeout(9000)


def scroll_to(sel):
    def f(pg):
        pg.locator(sel).first.scroll_into_view_if_needed(); pg.wait_for_timeout(800)
        pg.mouse.wheel(0, -60); pg.wait_for_timeout(400)
    return f


with sync_playwright() as pw:
    b = pw.chromium.launch()
    shot("01-pipeline", "pipeline")
    shot("02-incidents", "incidents")
    shot("03-incident-open", "incidents", open_incident)
    shot("07-incidents-table", "incidents", open_table)
    shot("04-investigation", "investigation", ask)
    shot("05-logs", "logs")
    shot("06-logs-open", "logs", open_log_row)
    shot("12-integrations", "integrations")
    shot("08-settings", "settings")
    shot("09-skills", "settings", scroll_to("#skills"), clip_sel="#skills")
    shot("10-inventory", "settings", scroll_to("#inventory"), clip_sel="#inventory")
    shot("11-drain3", "settings", scroll_to("#anomaly"), clip_sel="#anomaly")
    for th in ("graphite", "steel", "ocean", "day", "wallboard", "ink"):
        shot(f"theme-{th}", "pipeline", theme=th)
    b.close()
p.terminate()


# --- pictures for docs/img ------------------------------------------------------------
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

NAMES = {"01-pipeline": "pipeline", "02-incidents": "incidents", "03-incident-open": "incident-open",
         "04-investigation": "investigation", "05-logs": "logs", "06-logs-open": "logs-open", "07-incidents-table": "incidents-table",
         "08-settings": "settings", "09-skills": "skills", "10-inventory": "inventory", "11-drain3": "drain3", "12-integrations": "integrations"}


def small(im):
    """At most 1400 px wide, 256 colours without dithering (crisp text, small file)."""
    im = im.convert("RGB")
    if im.width > 1400:
        im = im.resize((1400, int(im.height * 1400 / im.width)), Image.LANCZOS)
    return im.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)


for a, b_ in NAMES.items():
    if os.path.exists(f"{out}/{a}.png"):
        small(Image.open(f"{out}/{a}.png")).save(f"{IMG}/{b_}.png")
themes = [("graphite", "Graphite"), ("steel", "Steel"), ("ink", "Ink"), ("ocean", "Deep ocean"),
          ("wallboard", "Wallboard"), ("day", "Day")]
if all(os.path.exists(f"{out}/theme-{t}.png") for t, _n in themes):
    tw, thh, pad, lab = 620, 388, 16, 34
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
    except OSError:
        font = ImageFont.load_default()
    sheet = Image.new("RGB", (3 * tw + 4 * pad, 2 * (thh + lab) + 3 * pad), (10, 10, 10))
    draw = ImageDraw.Draw(sheet)
    for k, (t, name) in enumerate(themes):
        x, y = pad + (k % 3) * (tw + pad), pad + (k // 3) * (thh + lab + pad)
        sheet.paste(Image.open(f"{out}/theme-{t}.png").convert("RGB").resize((tw, thh), Image.LANCZOS), (x, y + lab))
        draw.text((x, y + 6), name, fill=(232, 235, 241), font=font)
    small(sheet).save(f"{IMG}/themes.png")
tour = ["01-pipeline", "02-incidents", "03-incident-open", "04-investigation", "05-logs", "06-logs-open", "12-integrations", "08-settings"]
if all(os.path.exists(f"{out}/{n}.png") for n in tour):
    for i, n in enumerate(tour):
        Image.open(f"{out}/{n}.png").convert("RGB").resize((1200, 750), Image.LANCZOS).save(f"{out}/f{i:02d}.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "1/3", "-i", f"{out}/f%02d.png", "-vf",
                    "fps=10,split[a][b];[a]palettegen=max_colors=200:stats_mode=diff[p];"
                    "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
                    "-loop", "0", f"{IMG}/tour.gif"], check=True)
print("docs/img updated")
