#!/usr/bin/env bash
# =============================================================================
#  hydra paste — komande koje Claude pripremi na git-u, a korisnik samo pokrene
# =============================================================================
# OPIS: HolmesGPT gets an empty answer from Zabbix (HTTP 200, empty body).
# OPIS: This tries the same Zabbix call in a few variants (header, content type)
# OPIS: and shows how HolmesGPT's HTTP tool builds requests. Takes seconds. Changes nothing.

docker exec -i hydra-aiops-holmes-1 python3 - <<'PY'
import json, os, urllib.request, urllib.error
url = os.environ["ZABBIX_API_URL"]
tok = open("/run/secrets/zabbix_api_token").read().strip()
obj = {"jsonrpc": "2.0", "method": "host.get", "params": {"output": ["host"], "limit": 5}, "id": 1}
def call(name, data, headers):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=15)
        code, body = r.status, r.read().decode()[:160]
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode()[:160]
    except Exception as e:
        code, body = "ERR", str(e)[:160]
    print("%-44s HTTP %s  %r" % (name, code, body))
raw = json.dumps(obj).encode()
B = "Bearer " + tok
call("1 json-rpc + Bearer (correct)",        raw, {"Content-Type": "application/json-rpc", "Authorization": B})
call("2 application/json + Bearer",          raw, {"Content-Type": "application/json", "Authorization": B})
call("3 NO Content-Type + Bearer",           raw, {"Authorization": B})
call("4 form-urlencoded + Bearer",           raw, {"Content-Type": "application/x-www-form-urlencoded", "Authorization": B})
call("5 json-rpc + 'Token <token>' (model)", raw, {"Content-Type": "application/json-rpc", "Authorization": "Token <token>"})
call("6 body as JSON string (double)",       json.dumps(json.dumps(obj)).encode(), {"Content-Type": "application/json", "Authorization": B})
PY

echo
echo "== How the HolmesGPT HTTP tool builds requests"
docker exec -i hydra-aiops-holmes-1 sh -c '
f=$(python3 -c "import holmes.plugins.toolsets.http.http_toolset as m; print(m.__file__)" 2>/dev/null)
echo "file: $f"
grep -n -E "Content-Type|json=|data=|def build_headers|headers\[|headers.update|default_headers|extra_headers|\"body\"|body =" "$f" | head -45
'
