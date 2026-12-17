#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: Why did HolmesGPT answer "0 hosts in Zabbix"? (hydra test zabbix sees 2)
# OPIS: Part 1 (seconds): the same Zabbix call from inside the HolmesGPT container.
# OPIS: Part 2 (5-10 min): HolmesGPT again, printing what each Zabbix call sent and got back.
# OPIS: Changes nothing. You can stop part 2 with Ctrl+C.

docker exec -i hydra-aiops-holmes-1 python3 - <<'PY'
import json, os, urllib.request
url = os.environ.get("ZABBIX_API_URL", "")
tok = open("/run/secrets/zabbix_api_token").read().strip()
print("== Part 1: direct call from the HolmesGPT container")
print("ZABBIX_API_URL in container:", url)
print("token length:", len(tok))
body = {"jsonrpc": "2.0", "method": "host.get", "params": {"output": ["host", "name"], "limit": 10}, "id": 1}
req = urllib.request.Request(url, data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json-rpc", "Authorization": "Bearer " + tok})
try:
    print("answer:", urllib.request.urlopen(req, timeout=15).read().decode()[:600])
except Exception as e:
    print("ERROR:", e)
PY

echo
echo "== Part 2: HolmesGPT, Zabbix calls in full"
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
        print(t, "TOOL", d.get("name"))
        print("        sent:    ", json.dumps(res.get("params"), ensure_ascii=False)[:700])
        print("        status:  ", res.get("status"), "| error:", str(res.get("error"))[:300])
        print("        got back:", str(res.get("data"))[:700])
    elif ev == "ai_answer_end":
        print(t, "ANSWER:", (d.get("analysis") or "")[:600])
    elif ev == "ai_message":
        print(t, "thinking:", (d.get("content") or d.get("reasoning") or "")[:200])
    ev = None
PY
