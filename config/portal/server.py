#!/usr/bin/env python3
"""Hydra AIOps portal: starts the background loops and the HTTP server (the code is in the files next to this one).

* Serves the portal (static/index.html, app.css and the Svelte app ui/hydra-ui.js built from ui/): incidents, AI chat, system map.
* /api/status returns the state of all components and a few live numbers.
* Every REFRESH_SECONDS seconds it checks all components in the background;
  browser requests always get the last cached result, so the number of
  open portals does not increase the load on the system.

Security
--------
* Checks change nothing; the only writes are star ratings (hydra_rating, INSERT only).
* ClickHouse is read with the hydra_ro account (readonly profile).
* Secrets are read from /run/secrets (Docker Secrets), never from the environment.
* The service is reachable only through Traefik, behind Authelia SSO.

Dependencies: Python standard library only (runs in python:3.13-alpine).
"""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

from checks import (
    refresher,
)
from core import (
    LISTEN_PORT,
    MODULES,
    REFRESH_SECONDS,
)
from http_app import (
    Handler,
)
from inventory_api import (
    inventory_loop,
)
from memory import (
    vector_loop,
)
from skills_api import (
    skills_loop,
)
from unusual import (
    anomaly_loop,
)
from zabbix_sync import (
    sync_loop,
)


def main() -> None:
    """Starts the background loops (status, Zabbix sync, inventory, skills, unusual logs, vectors) and the HTTP server."""
    threading.Thread(target=refresher, name="refresher", daemon=True).start()
    threading.Thread(target=sync_loop, name="zabbix-sync", daemon=True).start()
    threading.Thread(target=inventory_loop, name="inventory", daemon=True).start()
    threading.Thread(target=skills_loop, name="skills", daemon=True).start()
    threading.Thread(target=anomaly_loop, name="unusual-logs", daemon=True).start()
    threading.Thread(target=vector_loop, name="semantic-memory", daemon=True).start()
    httpd = ThreadingHTTPServer(("0.0.0.0", LISTEN_PORT), Handler)
    httpd.daemon_threads = True
    print(f"[hydra-portal] listening on :{LISTEN_PORT}, refresh every {REFRESH_SECONDS}s, modules: {sorted(MODULES) or '—'}",
          flush=True)
    httpd.serve_forever()

# Every name of the portal, as before the split (tests and tools use server.<name>).
import sys as _sys  # noqa: E402
for _m in ['core', 'incidents', 'unusual', 'ai_queue', 'holmes', 'incident_actions', 'settings_api', 'users', 'zabbix_sync', 'inventory_api', 'memory', 'skills_api', 'logs_api', 'checks', 'http_app']:
    __import__(_m)
    globals().update({_k: _v for _k, _v in vars(_sys.modules[_m]).items() if not _k.startswith('__')})


if __name__ == "__main__":
    main()
