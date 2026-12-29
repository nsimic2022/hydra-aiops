# Portal page (UI)

[← Modules](../MODULES.md)

## What it does

The page engineers work in. It has these tabs:

| Tab | What it shows |
|---|---|
| **PIPELINE** | the live system map, with packets moving along the links |
| **INCIDENTS** | cards with the AI analysis, actions, stars, archive search, the **LOAD TEST** badge for test hosts |
| **LOGS** | a table with one row per machine with unusual logs: what, when, how many; a click opens the details and a chat |
| **INVESTIGATION** | the AI chat |
| **WEB** | links to the tools |
| **SETTINGS** | admins only |

The top bar shows the severity tiles and, when they apply, **PORTAL OFFLINE** and **CLOUD AI · TEST ONLY**.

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
