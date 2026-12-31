"""The page in a real browser (Chromium via Playwright), demo mode, every tab: what is shown, what
the buttons do, and that the browser reports no error (a CSP violation is reported as an error).
Skipped when Playwright is not installed (pip install playwright && playwright install chromium)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

from _common import PORTAL, ROOT, free_port

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


@unittest.skipIf(sync_playwright is None, "Playwright not installed")
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        env = dict(os.environ, PORTAL_PORT=str(cls.port), PORTAL_DATA_DIR=cls.tmp.name, HYDRA_SKILLS_DATA=cls.tmp.name + "/sk",
                   HYDRA_SKILLS_DIR=str(ROOT / "config/holmes/skills"),
                   HYDRA_SECRETS_DIR=cls.tmp.name, CLICKHOUSE_HOST="")
        cls.proc = subprocess.Popen([sys.executable, str(PORTAL / "server.py")], cwd=str(PORTAL), env=env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/healthz", timeout=1)
                break
            except OSError:
                time.sleep(0.1)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.proc.terminate()
        cls.proc.wait(5)
        cls.tmp.cleanup()

    def open(self, tab="incidents", width=1500):
        pg = self.browser.new_page(viewport={"width": width, "height": 1100},
                                   extra_http_headers={"Remote-User": "admin", "Remote-Groups": "Hydra-SuperAdmins"})
        self.errors = []
        pg.on("pageerror", lambda e: self.errors.append(f"JS: {e}"))
        pg.on("console", lambda m: m.type == "error" and self.errors.append(f"console: {m.text}"))
        pg.goto(f"http://127.0.0.1:{self.port}/?demo=1#{tab}")
        pg.wait_for_timeout(1800)
        self.addCleanup(pg.close)
        return pg

    def tearDown(self):
        self.assertEqual(getattr(self, "errors", []), [])

    def test_incidents_cards_filter_search_chat(self):
        pg = self.open()
        self.assertEqual(pg.locator(".tabbar .tab").count(), 6)
        self.assertEqual(pg.locator(".inc").count(), 7)
        # problems Zabbix resolved a short while ago stay visible, greyed, under the open ones
        self.assertEqual(pg.locator(".resolved-wrap .arch").count(), 1)
        self.assertIn("RESOLVED IN ZABBIX", pg.locator(".resolved-head").inner_text())
        pg.locator(".sev-tile").first.click()
        self.assertEqual(pg.locator(".inc").count(), 1)
        pg.locator("#tab-incidents").click()
        pg.fill("#inc-q", "fw-edge")
        self.assertEqual(pg.locator(".inc").count(), 1)
        pg.fill("#inc-q", "")
        card = pg.locator(".inc").first
        card.locator(".inc-head").click()
        pg.wait_for_timeout(600)
        self.assertEqual(card.locator(".chat").count(), 1)
        self.assertEqual(card.locator(".msg.cmd").count(), 1, "HYDRA · MEMORY message")
        card.locator(".star").nth(3).click()
        self.assertIn("Saved 4/5", card.locator(".stars-msg").first.inner_text())
        card.locator(".note input").fill("SFP replaced")
        card.locator(".note button").click()
        self.assertIn("Note saved", card.locator(".note .stars-msg").inner_text())
        ta = card.locator("textarea")
        ta.fill("help")
        ta.press("Enter")
        pg.wait_for_timeout(300)
        self.assertIn("Quick commands", card.locator(".msg.cmd").last.inner_text())
        ta.fill("Why?")
        ta.press("Enter")
        pg.wait_for_timeout(7000)
        self.assertGreaterEqual(card.locator(".md-table").count(), 1)
        self.assertIn("2 tools", card.locator(".msg.ai .aiw-sum").last.inner_text())
        card.locator(".inc-head").click()
        card.locator(".inc-head").click()
        pg.wait_for_timeout(300)
        self.assertEqual(card.locator(".msg.user").count(), 2, "the conversation is kept")

    def test_incidents_table_view(self):
        """TABLE: the same incidents as rows; a row opens the same part as a card; the choice is remembered."""
        pg = self.open()
        self.assertEqual(pg.locator("#inc-view-cards").get_attribute("aria-pressed"), "true")
        pg.locator("#inc-view-table").click()
        self.assertEqual(pg.locator(".itbl tbody tr.irow").count(), 7)
        self.assertEqual(pg.locator(".inc").count(), 0)
        row = pg.locator("tr.irow").first
        row.click()
        pg.wait_for_timeout(600)
        detail = pg.locator("tr.idetail")
        self.assertEqual(detail.count(), 1)
        self.assertEqual(detail.locator(".chat").count(), 1, "the same chat as in a card")
        self.assertEqual(detail.locator(".msg.cmd").count(), 1, "HYDRA · MEMORY message")
        self.assertGreaterEqual(detail.locator(".inc-actions .act-btn").count(), 1, "Re-analyze and the other actions")
        row.press("Enter")
        self.assertEqual(pg.locator("tr.idetail").count(), 0, "the keyboard closes it again")
        pg.fill("#inc-q", "fw-edge")
        self.assertEqual(pg.locator("tr.irow").count(), 1)
        pg.reload()
        pg.wait_for_selector("#inc-view-table")
        self.assertEqual(pg.locator("#inc-view-table").get_attribute("aria-pressed"), "true", "remembered in this browser")
        self.assertEqual(pg.locator(".resolved-wrap .arch").count(), 1, "resolved ones stay under the table")
        pg.locator("#inc-view-cards").click()
        self.assertEqual(pg.locator(".inc").count(), 7)

    def test_logs_pager_like_incidents(self):
        """LOGS: the same page bar as INCIDENTS (per page 10 · 20 · 50, 10 by default)."""
        pg = self.open("logs")
        pg.get_by_role("button", name="ALL · 36").click()
        pg.wait_for_timeout(300)
        bar = pg.locator("#logs-pager")
        self.assertEqual(bar.locator(".pg-sizes .pg-btn.on").inner_text(), "10")
        bar.get_by_role("button", name="Next ›").click()
        self.assertIn("11–20 of 36", bar.inner_text())
        bar.get_by_role("button", name="20").click()
        self.assertEqual(pg.locator("#panel-logs tr.row").count(), 20)
        self.assertIn("Page 1 / 2", bar.inner_text())

    def test_log_pattern_alert_card(self):
        pg = self.open()
        card = pg.locator(".inc", has_text="Power supply")
        card.locator(".inc-head").click()
        pg.wait_for_timeout(400)
        self.assertIn("Log Pattern Alert", card.locator(".inc-type").inner_text())
        self.assertEqual(card.locator(".inc-actions").count(), 0, "a Hydra check has no Zabbix actions")
        self.assertEqual(card.locator(".sugg").count(), 3)

    def test_archive_search(self):
        pg = self.open()
        pg.click("#inc-scope-all")
        pg.fill("#inc-q", "sw")
        pg.wait_for_timeout(900)
        self.assertEqual(pg.locator(".arch").count(), 1)
        pg.locator(".arch-head").click()
        pg.wait_for_timeout(400)
        self.assertEqual(pg.locator(".arch-more .chat").count(), 1)

    def test_investigation_chat_modes_stop(self):
        pg = self.open("investigation")
        self.assertEqual(pg.locator("#panel-ask .sugg").count(), 4)
        pg.locator("#panel-ask .ask-mode").click()
        self.assertIn("DEEP", pg.locator("#panel-ask .ask-mode").inner_text())
        pg.locator("#panel-ask .sugg").first.click()
        pg.locator("#panel-ask .ask-send").click()
        pg.wait_for_timeout(800)
        pg.locator("#panel-ask .ask-stop").click()
        pg.wait_for_timeout(300)
        self.assertIn("STOPPED", pg.locator("#panel-ask .msg-note").inner_text())

    def test_level_tiles_filter_and_the_tab_shows_all(self):
        """INCIDENTS lists every open incident, newest first. A level tile shows only that level and a second click
        keeps it; the INCIDENTS tab (or the ✕ chip) shows every level again. An empty level says so."""
        pg = self.open("incidents")
        cards = pg.locator("#inc-list article.inc")
        n_all = cards.count()
        for i in range(6):
            tile = pg.locator("#sevbar .sev-tile").nth(i)
            n = int(tile.locator(".sev-tile-v").inner_text())
            tile.click()
            pg.wait_for_timeout(200)
            self.assertEqual(cards.count(), n, tile.inner_text())
            self.assertEqual(pg.locator("#inc-sev-empty").count(), 0 if n else 1)
            tile.click()
            pg.wait_for_timeout(200)
            self.assertEqual(cards.count(), n, "a second click keeps the filter")
            self.assertEqual(tile.get_attribute("aria-pressed"), "true")
            pg.locator("#tab-incidents").click()
            pg.wait_for_timeout(200)
            self.assertEqual(cards.count(), n_all, "the INCIDENTS tab shows every level again")
        pg.locator("#sevbar .sev-tile").first.click()
        pg.locator("#inc-sev-chip").click()
        self.assertEqual(cards.count(), n_all, "the ✕ chip also shows every level")
        self.assertEqual(self.errors, [])

    def test_logs_tiles_and_cards(self):
        """On LOGS the top row counts machines by log state; a tile filters; TABLE or CARDS, remembered."""
        pg = self.open("incidents")
        self.assertTrue(pg.locator("#sevbar").is_visible())
        pg.locator("#tab-logs").click()
        pg.wait_for_timeout(600)
        self.assertEqual(pg.locator("#sevbar").count(), 0)
        tiles = pg.locator("#logbar .sev-tile")
        self.assertEqual(tiles.count(), 6)
        nums = [int(tiles.nth(i).locator(".sev-tile-v").inner_text()) for i in range(6)]
        self.assertEqual(sum(nums), 36, "every machine in exactly one tile")
        silent = pg.locator('#logbar [data-tile="silent"]')
        n = int(silent.locator(".sev-tile-v").inner_text())
        silent.click()
        pg.wait_for_timeout(300)
        self.assertEqual(pg.locator("#panel-logs tr.row").count(), min(10, n))
        self.assertIn("SILENT", pg.locator("#logs-tile-chip").inner_text())
        silent.click()
        pg.wait_for_timeout(200)
        self.assertEqual(pg.locator("#panel-logs tr.row").count(), min(10, n), "a second click keeps the filter")
        pg.locator("#tab-logs").click()
        pg.wait_for_timeout(200)
        self.assertEqual(pg.locator("#logs-tile-chip").count(), 0, "the LOGS tab shows every machine again")
        self.assertIn("36", pg.locator("#logs-pager").inner_text(), "ALL machines after the tab click")
        self.assertEqual(pg.locator("#logs-view-table").get_attribute("aria-pressed"), "true", "TABLE by default")
        pg.locator("#logs-view-cards").click()
        cards = pg.locator("#log-cards .lcard")
        self.assertGreaterEqual(cards.count(), 5)
        self.assertIn("access-sw-17", cards.first.inner_text())
        cards.first.locator(".lcard-btn").click()
        pg.wait_for_timeout(400)
        self.assertEqual(pg.locator("#log-cards .lcard-detail .chatbox").count(), 1)
        pg.reload()
        pg.wait_for_timeout(1500)
        self.assertEqual(pg.locator("#logs-view-cards").get_attribute("aria-pressed"), "true", "remembered")
        pg.locator("#tab-incidents").click()
        self.assertTrue(pg.locator("#sevbar").is_visible(), "INCIDENTS shows the Zabbix levels again")
        self.assertEqual(self.errors, [])

    def test_logs_table_and_chat(self):
        pg = self.open("logs")
        rows = pg.locator("#panel-logs tr.row")
        self.assertIn("of 36 machines", pg.locator("#logs-pager").inner_text(), "every machine by default")
        pg.get_by_role("button", name="SUSPICIOUS", exact=False).click()
        pg.wait_for_timeout(200)
        n_susp = rows.count()
        self.assertGreaterEqual(n_susp, 5, "SUSPICIOUS: only the suspicious machines")
        first = rows.first.inner_text()
        self.assertIn("access-sw-17", first, "the most serious (a new kind of record, crit) is first")
        self.assertIn("NEW KIND", first)
        self.assertRegex(first, r"since \d\d:\d\d")
        self.assertEqual(pg.locator("#panel-logs .tile").count(), 0, "no tiles any more")
        pg.get_by_role("button", name="ALL · 36").click()
        pg.wait_for_timeout(200)
        self.assertEqual(rows.count(), 10, "10 per page by default, as in INCIDENTS")
        self.assertIn("of 36 machines", pg.locator("#logs-pager").inner_text())
        pg.get_by_role("button", name="SUSPICIOUS", exact=False).click()
        rows.first.click()
        pg.wait_for_timeout(500)
        self.assertEqual(pg.locator("#panel-logs tr.detail").count(), 1, "details open under the row")
        self.assertEqual(pg.locator("#panel-logs tr.detail .msg.auto").count(), 1)
        pg.locator("#panel-logs tr.detail .mini-btn").click()
        self.assertEqual(pg.locator("#panel-logs tr.detail").count(), 0)

    def test_integrations(self):
        pg = self.open("integrations")
        self.assertEqual(pg.locator("#integ-email tbody tr").count(), 3)
        self.assertIn("l2-linux@example.lan", pg.locator("#integ-email").inner_text())
        self.assertIn("chat.example.lan", pg.locator("#integ-webhooks").inner_text())
        self.assertEqual(pg.locator("#integ-log-tbl tbody tr").count(), 5)
        pg.get_by_role("button", name="Not sent").click()
        self.assertEqual(pg.locator("#integ-log-tbl tbody tr").count(), 1)
        self.assertIn("timed out", pg.locator("#integ-log-tbl").inner_text())
        pg.select_option("#integ-days", "30")
        self.assertEqual(pg.locator("#integ-csv").get_attribute("href"), "/api/export/incidents.csv?days=30")
        self.assertEqual(self.errors, [])

    def test_web_and_pipeline_map(self):
        pg = self.open("web")   # the old address opens PIPELINE, the cards on top, a line, then the map
        self.assertEqual(pg.locator("#tab-pipeline").get_attribute("aria-selected"), "true")
        self.assertEqual(pg.locator("#tab-web").count(), 0)
        self.assertEqual(pg.locator("#cards .card").count(), 3)
        self.assertTrue(pg.locator("#panel-pipeline > #panel-web + hr.pipe-sep + #pipe").is_visible())
        for gone in ("RUNDECK", "ZAMMAD", "KEEP"):
            self.assertNotIn(gone, pg.locator("#cards").inner_text().upper())
        pg = self.open("pipeline")
        self.assertEqual(pg.locator("#map g.node").count(), 14)
        self.assertEqual(pg.locator('#map g.node[data-id="rundeck"], #map g.node[data-id="stackstorm"], '
                                    '#map g.node[data-id="zammad"]').count(), 0)
        self.assertEqual(pg.locator("#map path.edge").count(), 15)
        self.assertGreater(float(pg.locator("#map .edge-label-bg").first.get_attribute("width")), 10)
        pg.locator('#map g.node[data-id="drain3"]').click()
        self.assertIn("TEMPLATES", pg.locator("#side-detail").inner_text())
        pg.locator("#side-detail").get_by_role("button", name="Settings ⚙").click()
        pg.wait_for_timeout(1200)
        self.assertTrue(pg.locator("#anomaly").is_visible())

    def test_settings_cards(self):
        pg = self.open("settings")
        titles = pg.locator(".set-card .set-title").all_inner_texts()
        for t in ("Users", "Inventory", "Skills", "Unusual logs (Drain3)", "Theme", "Backups"):
            self.assertIn(t, titles)
        card = pg.locator("#anomaly")
        card.get_by_role("button", name="▶ Try").click()
        pg.wait_for_timeout(300)
        self.assertIn("templates", card.locator(".an-try p.set-hint").first.inner_text())
        pg.locator(".skills-card").get_by_role("button", name="Edit").first.click()
        pg.wait_for_timeout(400)
        pg.get_by_role("button", name="Check rules").click()
        self.assertEqual(pg.locator(".sk-out").count(), 1)

    def test_keyboard_and_narrow_screen(self):
        pg = self.open(width=760)
        pg.focus("#tab-incidents")
        pg.keyboard.press("ArrowRight")
        self.assertEqual(pg.evaluate("document.activeElement.id"), "tab-investigation")
        self.assertTrue(pg.url.endswith("#investigation"))
        pg.keyboard.press("ArrowLeft")
        self.assertEqual(pg.evaluate("document.activeElement.id"), "tab-incidents")
        title = pg.locator("button.inc-title").first          # the card's open/close button for the keyboard
        title.focus()
        pg.keyboard.press("Enter")
        pg.wait_for_timeout(300)
        self.assertEqual(pg.locator(".inc.open").count(), 1)
        self.assertEqual(title.get_attribute("aria-expanded"), "true")
        pg.keyboard.press(" ")
        pg.wait_for_timeout(300)
        self.assertEqual(pg.locator(".inc.open").count(), 0, "Space closes it again")


    def test_ai_timeline_everywhere(self):
        """The same AI timeline in ONE line of chips on a finished analysis, on a running one and in the chat:
        summary and sources, Hydra's stages, every tool with its time, the answer; a click shows the details."""
        pg = self.open()
        card = pg.locator("article.inc").first
        card.locator("button.inc-title").click()
        pg.wait_for_timeout(600)
        self.assertIn("WORKED 2 min", card.locator(".aiw-sum").first.inner_text())
        self.assertEqual(card.locator(".aiw-row .src-badge").all_inner_texts()[:3], ["ZABBIX", "LOGS", "NETBOX"])
        chips = card.locator(".aiw-line .ch")
        self.assertEqual(chips.count(), 10)
        self.assertEqual(card.locator(".ch-hydra").count(), 4)
        tops = {round(b["y"]) for b in [chips.nth(k).bounding_box() for k in range(4)]}
        self.assertEqual(len(tops), 1, "the first chips are in one line, not stacked")
        self.assertEqual(card.locator(".aiw-detail").count(), 0)
        card.locator(".ch-tool").first.click()
        self.assertIn("event.get 48213", card.locator(".aiw-detail").inner_text())
        self.assertIn("1.4 s", card.locator(".ch-tool").first.inner_text())
        self.assertEqual(card.locator(".ch", has_text="ANSWER").count(), 1)
        card.locator("button.inc-title").click()
        run = pg.locator("article.inc", has_text="fw-edge-01").first
        run.locator("button.inc-title").click()
        pg.wait_for_timeout(600)
        self.assertIn("Reading Zabbix", run.locator(".inc-live .aiw-pill").inner_text())
        self.assertEqual(run.locator(".inc-live .ch.is-run").count(), 1, "the tool running now")
        pg = self.open("investigation")
        pg.locator("textarea:visible").first.fill("Why is core-sw-01 down?")
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".msg.ai .aiw-pill", timeout=5000)
        pg.wait_for_selector(".msg.ai:not(.live) .aiw-sum", timeout=20000)
        self.assertIn("WORKED", pg.locator(".msg.ai .aiw-sum").last.inner_text())
        self.assertGreaterEqual(pg.locator(".msg.ai .src-badge").count(), 1)
        self.assertGreaterEqual(pg.locator(".msg.ai .ch-answer").count(), 1)

    @unittest.skipUnless((ROOT / "ui/node_modules/axe-core/axe.min.js").exists(), "axe-core not installed (cd ui && npm ci)")
    def test_readable_in_every_theme(self):
        """axe-core (accessibility rules): text contrast at least 4.5:1, no button inside a button, no empty
        column header — in all 7 themes, at normal and at the largest text size, with an incident open."""
        axe = (ROOT / "ui/node_modules/axe-core/axe.min.js").read_text(encoding="utf-8")
        rules = ["color-contrast", "nested-interactive", "empty-table-header", "button-name", "label", "image-alt", "aria-allowed-attr"]
        found = []
        for theme in ("hydra", "graphite", "steel", "ink", "ocean", "wallboard", "day"):
            for size in ("m", "xl"):
                ctx = self.browser.new_context(viewport={"width": 1440, "height": 1000}, bypass_csp=True, reduced_motion="reduce",
                                               extra_http_headers={"Remote-User": "admin", "Remote-Groups": "Hydra-SuperAdmins"})
                ctx.add_init_script(f"try {{ localStorage.setItem('hydra.theme', JSON.stringify({{id: '{theme}', size: '{size}'}})); }} catch (e) {{}}")
                pg = ctx.new_page()
                for tab in ("incidents", "investigation", "logs", "pipeline", "integrations", "settings"):
                    pg.goto(f"http://127.0.0.1:{self.port}/?demo=1#{tab}")
                    pg.wait_for_timeout(700)
                    if tab == "incidents":
                        pg.locator("button.inc-title").first.click()
                        pg.wait_for_timeout(400)
                        pg.locator(".inc.open .ch-tool").first.click()   # the AI timeline with a step's details
                        pg.wait_for_timeout(200)
                    pg.add_script_tag(content=axe)
                    res = pg.evaluate("async (r) => (await axe.run(document, {runOnly: r})).violations"
                                      ".map(v => v.id + ': ' + v.nodes.slice(0, 2).map(n => n.target.join(' ')).join(' | '))", rules)
                    found += [f"{theme}/{size}/{tab}: {x}" for x in res]
                    if tab == "incidents":       # the TABLE view too, with a row open
                        pg.locator("#inc-view-table").click()
                        pg.locator("tr.irow").first.click()
                        pg.wait_for_timeout(400)
                        res = pg.evaluate("async (r) => (await axe.run(document, {runOnly: r})).violations"
                                          ".map(v => v.id + ': ' + v.nodes.slice(0, 2).map(n => n.target.join(' ')).join(' | '))", rules)
                        found += [f"{theme}/{size}/incidents-table: {x}" for x in res]
                        pg.locator("#inc-view-cards").click()
                ctx.close()
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
