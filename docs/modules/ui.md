# Portal page (UI)

[← Modules](../modules.md)

## What it does

The page engineers work in. It has these tabs:

| Tab | What it shows |
|---|---|
| **PIPELINE** | the tool cards (NetBox, Superset, Zabbix) on top, a line, then the live system map with packets moving along the links |
| **INCIDENTS** | CARDS (default) or TABLE (one row per incident; remembered in the browser) — a row opens the same part as a card: actions, live AI timeline, chat with the analysis; stars, archive search, problems resolved in the last hour under the open ones, the **LOAD TEST** badge for test hosts |
| **LOGS** | TABLE (default) or CARDS (remembered in the browser), one entry per machine with unusual logs: what, when, how many; a click opens the details and a chat. While LOGS is open the top row shows machines per log state — NEW KIND, SURGE, STOPPED, ERRORS · WARN, SILENT, OK (each machine in one tile); a click shows only those, a second click keeps it; the LOGS tab shows every machine again (ALL by default) |
| **INVESTIGATION** | the AI chat |
| **INTEGRATIONS** | who is told about an analysed alert (`notify.conf` rules), webhooks, the delivery log, CSV export — read-only |
| **SETTINGS** | admins only |

The top bar shows the severity tiles and, when they apply, **PORTAL OFFLINE**, **AI PAUSED** and
**CLOUD AI · TEST ONLY**. OPEN shows every problem that is still open in Zabbix, however old. Under the open incidents, problems Zabbix resolved in the last `RESOLVED_SHOW_MINUTES`
stay greyed ("RESOLVED IN ZABBIX"), with their AI report.

### What the AI did — the same everywhere

Every AI answer — the automatic analysis on an incident card, a re-analysis, a chat question, an archived report
— shows its work the same way (`ui/src/chat/AiWork.svelte`, helpers in `ui/src/lib/aiwork.js`):

* **Live pill** while it works: what it does now ("Reading Zabbix… · step 2 of at most 3 · 1 min 20 s").
* **Summary and sources**: "WORKED 2 min 11 s · 3 tools · model", then badges **ZABBIX · LOGS · NETBOX ·
  KUBERNETES · SKILL** (tools the AI called) and **INVENTORY · HISTORY · MEMORY** (what Hydra added).
* **One line of steps** (chips, left to right): Hydra's stages (ALERT, INVENTORY, HISTORY, SKILLS, MEMORY, LIGHT
  MODE), then THINK (how long the model thought), every tool with ✓ / ✗ / ○ and its time, REASONING when the
  model sends it, ANSWER. A click on a chip shows its details below: what was asked, the result, the reasoning.

Only real events are shown, nothing is planned ahead or simulated. The data: the chat stream for a question;
`/api/status` (`ai_steps`, `ai_stages`) for an analysis that is running; `GET /api/incident/ai?id=<event>` for a
finished one (from the portal's memory with times, or from the saved report: tools only).

## Where it lives

| | |
|---|---|
| Source | `ui/src/` (Svelte 5 + Vite): `App.svelte`, `lib/` (state, API, chat model, Markdown, formatting, demo data), `chat/`, `incidents/`, `logs/`, `pipeline/`, `settings/` |
| Built files (committed) | `config/portal/static/ui/hydra-ui.js`, `hydra-ui.css` |
| Page | `config/portal/static/index.html`, `app.css` (shared look and themes), `theme.js` (7 themes), `favicon.svg` |
| Details | [ui/README.md](../../ui/README.md) |

The Hydra server needs no Node. The page is built on a workstation (`npm run build`), the two files are committed,
and `hydra update` brings them.

## How it talks to the rest

The page talks to the portal only, through its JSON APIs (`/api/...`):

- `/api/status` is polled every few seconds;
- the chat streams `POST /api/ask/stream`;
- the actions are POSTs with the portal's Origin.

The page never talks to another service directly. Roles are checked by the server, not by the page.

## Rules

* **Strict CSP** (checked by static and security tests):
  * no inline `<script>` or `<style>`;
  * no `style="…"` in templates (use `style:prop={…}`);
  * nothing loaded from outside;
  * CSS is a separate file.
* **Text is text.** Text from the AI or from devices is never inserted as HTML. `{@html}` is used only for the
  static icons in `ui/src/lib/icons.js`, and Markdown goes through the safe renderer in `ui/src/lib/markdown.js`.
* **Only existing routes.** A static test checks that every `/api/...` path the page calls exists in the portal.
* **Every CSS class is used**, and the shared look stays in `app.css`. Component styles are scoped.
* **Readable in every theme.** Coloured text uses the `--tint` mix. The browser test runs axe in 7 themes, 2 sizes
  and 6 tabs.
* **Chats live outside the components** (`ui/src/lib/chat.svelte.js`), so closing a card or switching tabs keeps a running
  answer.
* **Demo mode** (`?demo=1`) works without a server.

## Configuration

None in `.env`. The theme is chosen in Settings → Theme and stored in the browser.

## Maintenance

| Task | How |
|---|---|
| Change the page | `cd ui && npm ci && npm run build && npm test`, commit `config/portal/static/ui/*` |
| Page empty / "Loading Hydra…" / old after an update | TROUBLESHOOTING 57 (browser cache, bundle) |
| Try without data | `https://portal.<domain>/?demo=1` |
| New README pictures after a UI change | `python3 tests/screenshots.py` (Playwright, Pillow, ffmpeg) writes `docs/img/` |

## Tests

* **ui:** `ui/tests/*.test.js` (`node --test`): Markdown safety, incidents, chat, formatting, LOGS rows.
* **static:**
  * the bundle is present, has its licence banner and matches the source;
  * the page loads only allowed files and no inline code;
  * Svelte templates have no static `style` or HTML;
  * every CSS class is used;
  * the page calls only existing routes.
* **browser** (Playwright):
  * the page in every tab;
  * keyboard use;
  * the LOGS table;
  * axe readability in every theme.
