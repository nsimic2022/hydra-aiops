#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene:
#      hydra paste
#  Redovi "# OPIS:" se prikazuju pre potvrde. Pokreće se na Hydra serveru kao root,
#  iz foldera instalacije. Komanda "hydra" je dostupna kao "$HYDRA".
# =============================================================================
# OPIS: Provera novog chat-a: da li HolmesGPT šalje korake uživo (streaming).
# OPIS: Postavlja HolmesGPT-u jedno kratko pitanje o Zabbix hostovima i ispisuje
# OPIS: svaki događaj sa vremenom. Na CPU-u traje 1–10 min. Ništa ne menja.

echo "HolmesGPT: $(docker inspect -f '{{.Config.Image}}' hydra-aiops-holmes-1 2>/dev/null)"
docker exec -i hydra-aiops-holmes-1 python3 - <<'PY'
import json, time, urllib.request, urllib.error
hdr = {"Content-Type": "application/json"}
try:
    hdr["X-API-Key"] = open("/run/secrets/holmes_api_key").read().strip()
    print("API ključ: postoji")
except OSError:
    print("API ključ: NEMA (posle hydra update treba da postoji)")
# 1) zaštita: bez ključa mora 401
try:
    urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:5050/api/chat", data=b"{}",
                           headers={"Content-Type": "application/json"}), timeout=10)
    print("Bez ključa: PROLAZI (ključ se ne proverava)")
except urllib.error.HTTPError as e:
    print("Bez ključa: HTTP %s %s" % (e.code, "(dobro — zaštićeno)" if e.code == 401 else ""))
# 2) streaming
body = {"ask": "Koliko hostova postoji u Zabbix-u? Navedi njihova imena. Odgovori kratko.",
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
        print("%6.1f s  (nije SSE) %s" % (time.time() - t0, line[:200]))
print("Ukupno događaja: %d, trajanje %.0f s" % (n, time.time() - t0))
PY
