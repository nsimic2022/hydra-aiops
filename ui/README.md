# Hydra UI (Svelte)

The whole portal page is a [Svelte 5](https://svelte.dev) app. The Python server
(`config/portal/`, started by `server.py`) only serves the built files and the JSON APIs.

| Part | Where |
|---|---|
| Source | `ui/src/` |
| Built files (committed) | `config/portal/static/ui/hydra-ui.js`, `hydra-ui.css` |
| Page that loads them | `config/portal/static/index.html` (+ `app.css` look, `theme.js` themes) |

```
src/
  main.js, App.svelte        page: top bar, severity tiles, tabs
  lib/                       state (status polling), API, chat model, Markdown, formatting, demo data
  chat/                      chat, messages, Markdown, investigation steps, star rating
  incidents/                 INCIDENTS: cards, actions, archive search
  logs/                      LOGS: a table, one row per machine (suspicious first, sortable), details + chat on click
  pipeline/                  PIPELINE: map data (nodes.js) and the SVG map with packets
  settings/                  SETTINGS: users, inventory, skills editor, theme, backups, config cards
  tests/ (in ui/)            node tests for lib/ (Markdown safety, incidents, chat, formatting)
  InvestigationTab.svelte, WebTab.svelte, Icon.svelte, CopyButton.svelte, ConfirmButton.svelte
```

## Build (on a computer with Node 20+, not on the Hydra server)

```bash
cd ui
npm ci            # once, installs Svelte and Vite from package-lock.json
npm run build     # writes config/portal/static/ui/ — commit those two files
npm test          # logic tests (ui/tests/*.test.js, node --test)
npm run dev       # optional: rebuilds on every save (then reload the page; ?demo=1 needs no data)
```

The Hydra server needs **no Node**: it serves the built files, so it stays air-gapped.
`hydra update` brings the new files like any other change.

## Rules
- The portal's CSP allows only its own files: no inline `<style>`/`<script>` and no `style="…"`
  in templates (use `style:prop={…}`), so the CSS is a separate file (`css: "external"`).
- Shared look stays in `app.css` (class names as before); component styles are scoped.
- Data only through the portal's JSON APIs (`/api/...`). Roles are checked by the server, not by the UI.
- Text from the AI or from devices is always shown as text (no `{@html}` with data;
  `{@html}` is used only for the static icons in `ui/src/lib/icons.js`).
- Chats live in `ui/src/lib/chat.svelte.js` models, outside the components: closing a card or
  switching tabs keeps the conversation and a running answer.
- Demo mode (`?demo=1`) works without a server.
