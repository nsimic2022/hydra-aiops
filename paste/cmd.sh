#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene:
#      hydra paste
#  Redovi "# OPIS:" se prikazuju pre potvrde. Pokreće se na Hydra serveru kao root,
#  iz foldera instalacije. Komanda "hydra" je dostupna kao "$HYDRA".
# =============================================================================
# OPIS: Check of the new chat: does HolmesGPT send live steps (streaming)?
# OPIS: Asks HolmesGPT one short question about Zabbix hosts and prints
# OPIS: every event with its time. On CPU it takes 1–10 min. Changes nothing.

echo "HolmesGPT: $(docker inspect -f '{{.Config.Image}}' hydra-aiops-holmes-1 2>/dev/null)"
docker exec -i hydra-aiops-holmes-1 python3 - <<'PY'
import json, time, urllib.request, urllib.error
hdr = {"Content-Type": "application/json"}
try:
    hdr["X-API-Key"] = open("/run/secrets/holmes_api_key").read().strip()
    print("API key: present")
except OSError:
    print("API key: MISSING (it should exist after hydra update)")
# 1) zaštita: bez ključa mora 401
try:
    urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:5050/api/chat", data=b"{}",
                           headers={"Content-Type": "application/json"}), timeout=10)
    print("Without key: PASSES (the key is not checked)")
except urllib.error.HTTPError as e:
    print("Without key: HTTP %s %s" % (e.code, "(good — protected)" if e.code == 401 else ""))
# 2) streaming
body = {"ask": "How many hosts are in Zabbix? List their names. Answer briefly.",
        "stream": True, "behavior_controls": {"todowrite_instructions": False, "todowrite_reminder": False}}
t0 = time.time()
r = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:5050/api/chat",
                           data=json.dumps(body).encode(), headers=hdr), timeout=900)
print("Content-Type:", r.headers.get("Content-Type"))
ev, n = None, 0
for raw in r:
    line = raw.decode("utf-8", "replace").rstrip("\r\n")
    if line.startswith("event:"):
        ev = line[6:].strip()
    elif line.startswith("data:") and ev:
        n += 1
        data = line[5:].strip()
        print("%6.1f s  %-24s %s" % (time.time() - t0, ev, data[:150]))
        ev = None
    elif line and not line.startswith(("event:", "data:")) and n == 0:
        print("%6.1f s  (not SSE) %s" % (time.time() - t0, line[:200]))
print("Total events: %d, duration %.0f s" % (n, time.time() - t0))
PY
