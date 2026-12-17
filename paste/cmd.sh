#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Re-check after the fix (run hydra update first):
# OPIS: HolmesGPT lists the Zabbix hosts; prints what each Zabbix call got back.
# OPIS: 5-10 min on CPU. Changes nothing. Expected answer: Zabbix server, hydra.

docker exec -i hydra-aiops-holmes-1 python3 - <<'PY'
import json, time, urllib.request
hdr = {"Content-Type": "application/json", "X-API-Key": open("/run/secrets/holmes_api_key").read().strip()}
body = {"ask": "List the hosts in Zabbix (host.get). Answer briefly.", "stream": True}
t0 = time.time()
r = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:5050/api/chat",
                           data=json.dumps(body).encode(), headers=hdr), timeout=900)
ev = None
for raw in r:
    line = raw.decode("utf-8", "replace").rstrip("\r\n")
    if line.startswith("event:"):
        ev = line[6:].strip(); continue
    if not line.startswith("data:") or ev in (None, "token_count"):
        continue
    d = json.loads(line[5:])
    t = "%6.0f s" % (time.time() - t0)
    if ev == "tool_calling_result":
        res = d.get("result") or {}
        print(t, "TOOL", d.get("name"), "| status:", res.get("status"))
        print("        got back:", str(res.get("data") or res.get("error"))[:500])
    elif ev == "ai_answer_end":
        print(t, "ANSWER:", (d.get("analysis") or "")[:600])
    elif ev == "ai_message":
        print(t, "thinking:", (d.get("content") or d.get("reasoning") or "")[:160])
    ev = None
PY
