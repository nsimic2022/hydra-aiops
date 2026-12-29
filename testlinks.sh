#!/usr/bin/env bash
# =============================================================================
#  hydra test links [--ai]
# =============================================================================
#  Checks EVERY link between tools with a real call (read-only):
#    - HolmesGPT → Zabbix/NetBox goes THROUGH HolmesGPT's HTTP tool (the same path as
#      when the model asks), with a deliberately wrong header the model might send
#    - Keep, portal, Vector, ClickHouse, LLM, SMTP, the Traefik route for the Zabbix webhook
#  --ai: asks HolmesGPT one short question per source and compares
#        the answer with the exact number (does the model "understand" and not invent). Slow on CPU.
#  Changes nothing; the only write is one test syslog line (like hydra test).
# =============================================================================
set -uo pipefail
HYDRA_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "${HYDRA_DIR}" || exit 1
ENV_FILE="${HYDRA_DIR}/.env"
[[ -f "${ENV_FILE}" ]] || { echo "Hydra is not installed here (.env missing)"; exit 1; }
AI=0; [[ "${1:-}" == "--ai" ]] && AI=1

if [[ -t 1 ]]; then G=$'\e[32m'; R=$'\e[31m'; Y=$'\e[33m'; D=$'\e[2m'; B=$'\e[1m'; N=$'\e[0m'; else G='' R='' Y='' D='' B='' N=''; fi
dc() { docker compose --project-directory "${HYDRA_DIR}" --env-file "${ENV_FILE}" "$@"; }
# shellcheck source=lib/common.sh
. "$(dirname "$(readlink -f "$0")")/lib/common.sh"
env_get() { hydra_env "${ENV_FILE}" "$1"; }
running() { [[ -n "$(dc ps -q --status running "$1" 2>/dev/null)" ]]; }

PASS=0; FAIL=0; WARNS=0
row() {   # row ok|fail|warn|skip "FROM → TO" "text"
  local sym
  case "$1" in
    ok)   sym="${G}✓${N}"; PASS=$((PASS + 1)) ;;
    fail) sym="${R}✗${N}"; FAIL=$((FAIL + 1)) ;;
    warn) sym="${Y}!${N}"; WARNS=$((WARNS + 1)) ;;
    *)    sym="${D}–${N}" ;;
  esac
  printf '  %s %-30s %s\n' "${sym}" "$2" "$3"
}
# Lines "state|link|text" returned by the Python checks in the containers
rows_from() {
  local line st link txt
  while IFS= read -r line; do
    case "${line}" in
      ok\|*|fail\|*|warn\|*|skip\|*) st="${line%%|*}"; line="${line#*|}"; link="${line%%|*}"; txt="${line#*|}"; row "${st}" "${link}" "${txt}" ;;
      VAL\|*) line="${line#VAL|}"; printf -v "VAL_${line%%|*}" '%s' "${line#*|}" ;;
      *) [[ -n "${line}" ]] && printf '    %s%s%s\n' "${D}" "${line}" "${N}" ;;
    esac
  done
}

DOMAIN="$(env_get HYDRA_DOMAIN)"
printf '\n%sHydra — links between tools%s  %s(%s)%s\n\n' "${B}" "${N}" "${D}" "$(date '+%Y-%m-%d %H:%M:%S')" "${N}"

# -----------------------------------------------------------------------------
#  1) HolmesGPT → Zabbix / NetBox (through the HolmesGPT tool) / ClickHouse / LLM
# -----------------------------------------------------------------------------
VAL_zbx_hosts=""; VAL_nb_devices=""
if ! running holmes; then
  row fail "HolmesGPT" "container is not running → hydra logs holmes"
else
  rows_from < <(dc exec -T holmes python3 - <<'PY' 2>&1
import json, os, re, types, base64, urllib.request, urllib.error, urllib.parse
def out(st, link, txt): print("%s|%s|%s" % (st, link, txt), flush=True)
env = {}
try:
    for kv in open("/proc/1/environ", "rb").read().split(b"\0"):
        if b"=" in kv:
            k, v = kv.decode("utf-8", "replace").split("=", 1); env[k] = v
except Exception as e:
    out("warn", "HolmesGPT", "cannot read the HolmesGPT environment: %s" % e)
os.environ.update(env)

def render(o):
    if isinstance(o, str):
        return re.sub(r"\{\{\s*env\.(\w+)\s*\}\}", lambda m: env.get(m.group(1), ""), o)
    if isinstance(o, dict):
        return {k: render(v) for k, v in o.items()}
    if isinstance(o, list):
        return [render(v) for v in o]
    return o

try:
    import yaml
    TS = yaml.safe_load(open("/etc/holmes/custom_toolsets.yaml"))["toolsets"]
except Exception as e:
    TS = {}; out("fail", "HolmesGPT", "cannot read custom_toolsets.yaml: %s" % e)

def tool_call(name, params):
    """The same HTTP tool the model uses (HolmesGPT HttpToolset)."""
    from holmes.plugins.toolsets.http.http_toolset import HttpToolset
    c = TS[name]; conf = render(c.get("config") or {})
    ts = HttpToolset(name=name, config=conf, llm_instructions=c.get("llm_instructions", ""),
                     description=c.get("description", ""), enabled=True)
    ok, msg = ts.prerequisites_callable(conf)
    if not ok:
        raise RuntimeError("toolset check failed: %s" % msg)
    r = ts.tools[0]._invoke(params, types.SimpleNamespace(request_context=None))
    data = getattr(r, "data", None); err = getattr(r, "error", None)
    if isinstance(data, dict):
        return data.get("status_code"), data.get("body"), err
    return None, data, err

def as_json(body):
    if isinstance(body, (dict, list)):
        return body
    try:
        return json.loads(body or "")
    except Exception:
        return None

# --- Zabbix (through the tool, with a WRONG header like the one the model sent) ---
zurl = env.get("ZABBIX_API_URL", "")
if not zurl or "not-configured" in zurl:
    out("skip", "HolmesGPT → Zabbix", "Zabbix is not configured")
else:
    q = {"jsonrpc": "2.0", "method": "host.get", "params": {"countOutput": True}, "id": 1}
    try:
        code, body, err = tool_call("zabbix", {"url": zurl, "method": "POST", "body": json.dumps(q),
                                               "headers": json.dumps({"Authorization": "Token <token>"})})
        j = as_json(body)
        if isinstance(j, dict) and "result" in j:
            out("ok", "HolmesGPT → Zabbix", "%s hosts, through the HolmesGPT tool (a wrong header from the model is ignored)" % j["result"])
            print("VAL|zbx_hosts|%s" % j["result"])
        elif isinstance(j, dict) and "error" in j:
            out("fail", "HolmesGPT → Zabbix", "Zabbix error through the tool: %s %s" % (j["error"].get("message"), j["error"].get("data")))
        else:
            out("fail", "HolmesGPT → Zabbix", "no usable answer through the tool (HTTP %s, body %r, error %s)" % (code, str(body)[:80], str(err)[:120]))
    except Exception as e:
        out("warn", "HolmesGPT → Zabbix", "cannot call the HolmesGPT tool in this version (%s: %s)" % (type(e).__name__, str(e)[:120]))

# --- NetBox (through the tool) ---
nurl = env.get("NETBOX_URL", "").rstrip("/")
if not nurl:
    out("skip", "HolmesGPT → NetBox", "NetBox is not configured")
elif env.get("NETBOX_AUTH_HEADER", "").endswith("not-configured"):
    out("warn", "HolmesGPT → NetBox", "NetBox token is not set yet → hydra setup")
else:
    try:
        code, body, err = tool_call("netbox", {"url": nurl + "/api/dcim/devices/?limit=1&brief=true", "method": "GET",
                                               "headers": json.dumps({"Authorization": "Token <token>"})})
        j = as_json(body)
        if code == 200 and isinstance(j, dict) and "count" in j:
            out("ok", "HolmesGPT → NetBox", "%s devices, through the HolmesGPT tool" % j["count"])
            print("VAL|nb_devices|%s" % j["count"])
        else:
            out("fail", "HolmesGPT → NetBox", "HTTP %s through the tool: %s %s" % (code, str(body)[:100], str(err)[:100]))
    except Exception as e:
        out("warn", "HolmesGPT → NetBox", "cannot call the HolmesGPT tool in this version (%s: %s)" % (type(e).__name__, str(e)[:120]))

# --- ClickHouse (hydra_ro) ---
u = urllib.parse.urlparse(env.get("HYDRA_CH_RO_URL", "").replace("clickhouse+http://", "http://"))
CH_SCHEME = "https" if "protocol=https" in (u.query or "") else "http"
if not u.hostname or "not-configured" in (u.hostname or ""):
    out("skip", "HolmesGPT → ClickHouse", "ClickHouse is not configured")
else:
    try:
        sql = "SELECT count() FROM hydra.logs WHERE timestamp > now() - INTERVAL 1 HOUR"
        req = urllib.request.Request(CH_SCHEME + "://%s:%s/?%s" % (u.hostname, u.port or 8123, urllib.parse.urlencode({"query": sql})),
                                     headers={"Authorization": "Basic " + base64.b64encode(("%s:%s" % (u.username, u.password)).encode()).decode()})
        n = urllib.request.urlopen(req, timeout=10).read().decode().strip()
        out("ok", "HolmesGPT → ClickHouse", "hydra_ro reads hydra.logs (%s logs in the last hour)" % n)
    except urllib.error.HTTPError as e:
        out("fail", "HolmesGPT → ClickHouse", "HTTP %s: %s" % (e.code, e.read().decode()[:120]))
    except Exception as e:
        out("fail", "HolmesGPT → ClickHouse", "%s: %s" % (type(e).__name__, str(e)[:120]))

# --- LLM ---
base = env.get("OPENAI_API_BASE", "").rstrip("/"); model = env.get("MODEL", "").split("/", 1)[-1]
if not base or "not-configured" in base:
    out("fail", "HolmesGPT → LLM", "LLM is not configured (AI_LLM_BASE_URL)")
else:
    try:
        h = {}
        if env.get("OPENAI_API_KEY") and env.get("OPENAI_API_KEY") != "none":
            h["Authorization"] = "Bearer " + env["OPENAI_API_KEY"]
        # Google lists "models/<name>": compare names without the prefix
        ids = [str(m.get("id", "")).split("/")[-1] for m in json.load(urllib.request.urlopen(urllib.request.Request(base + "/models", headers=h), timeout=15)).get("data", [])]
        answers = False
        if model not in ids:
            # Not every server lists every model it serves: one short real question decides
            try:
                q = json.dumps({"model": model, "max_tokens": 20, "messages": [{"role": "user", "content": "Answer with the word OK."}]}).encode()
                urllib.request.urlopen(urllib.request.Request(base + "/chat/completions", data=q,
                                       headers=dict(h, **{"Content-Type": "application/json"})), timeout=60).read(4096)
                answers = True
            except Exception:
                answers = False
        if model in ids:
            out("ok", "HolmesGPT → LLM", "%s is loaded (%s)" % (model, base))
        elif answers:
            out("ok", "HolmesGPT → LLM", "%s answers (%s; not in its model list)" % (model, base))
        else:
            out("fail", "HolmesGPT → LLM", "model %s not found; the server has: %s" % (model, ", ".join(map(str, ids))[:120]))
    except Exception as e:
        out("fail", "HolmesGPT → LLM", "%s: %s" % (type(e).__name__, str(e)[:120]))
PY
)
fi

# -----------------------------------------------------------------------------
#  2) Keep → HolmesGPT / SMTP / Vector, and the API key for the Zabbix webhook
# -----------------------------------------------------------------------------
if ! running keep-api; then
  row fail "Keep" "keep-api is not running → hydra logs keep-api"
else
  rows_from < <({ cat secrets/holmes_api_key 2>/dev/null; echo; cat secrets/keep_zabbix_api_key 2>/dev/null; echo; } \
    | dc exec -T keep-api python3 -c '
import json, os, socket, sys, urllib.request, urllib.error
def out(st, link, txt): print("%s|%s|%s" % (st, link, txt), flush=True)
hkey = sys.stdin.readline().strip(); zkey = sys.stdin.readline().strip()
def code(url, data=None, headers=None):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {}), timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return type(e).__name__
# Keep -> HolmesGPT goes through the portal queue (/internal/ask): with the key an empty
# question gets 400, without the key 401
h = {"Content-Type": "application/json"}
with_key = code("http://portal:8080/internal/ask", b"{}", dict(h, **{"X-API-Key": hkey}))
no_key = code("http://portal:8080/internal/ask", b"{}", h)
if with_key == 400 and no_key == 401:
    out("ok", "Keep → HolmesGPT", "through the portal queue, API key accepted (without the key: 401)")
elif with_key == 401:
    out("fail", "Keep → HolmesGPT", "the portal rejects the key → hydra update")
elif with_key in (404, 405):
    out("fail", "Keep → HolmesGPT", "the portal is an old version (HTTP %s) → hydra update" % with_key)
else:
    out("fail", "Keep → HolmesGPT", "portal not reachable: %s" % with_key)
# API key for the Zabbix webhook (Keep): 401 = the key is not valid
c = code("http://127.0.0.1:8080/alerts?limit=1", headers={"X-API-KEY": zkey})
if c in (200, 403):
    out("ok", "Zabbix → Keep (API key)", "keepApiKey is valid (HTTP %s)" % c)
else:
    out("fail", "Zabbix → Keep (API key)", "Keep does not accept keepApiKey (HTTP %s) → hydra setup" % c)
# Keep → SMTP
host, port = os.environ.get("SMTP_HOST", ""), int(os.environ.get("SMTP_PORT") or 587)
if not host:
    out("skip", "Keep → Email (SMTP)", "SMTP is not configured")
else:
    try:
        socket.create_connection((host, port), timeout=5).close(); out("ok", "Keep → Email (SMTP)", "%s:%s reachable" % (host, port))
    except Exception as e:
        out("fail", "Keep → Email (SMTP)", "%s:%s %s" % (host, port, e))
# Keep → Vector (AI reports to the archive)
# Keep -> Vector (archive): an empty POST without the password must get 401
c = code("http://vector:8688/", b"{}", h)
if c == 401:
    out("ok", "Keep → Vector (archive)", "vector:8688 reachable, asks for the password")
elif c == 200:
    out("warn", "Keep → Vector (archive)", "vector:8688 accepts data without a password → hydra update")
else:
    out("fail", "Keep → Vector (archive)", "vector:8688 %s" % c)
' 2>&1)
  # The key in the Keep workflow must be the same as in secrets/
  if [[ -s secrets/holmes_api_key ]] && grep -qF "$(cat secrets/holmes_api_key)" runtime/keep/workflows/ai_incident_triage.yaml 2>/dev/null; then
    row ok "Keep workflow → HolmesGPT" "the AI triage workflow carries the current API key"
  else
    row fail "Keep workflow → HolmesGPT" "the workflow has an old or no API key → hydra update"
  fi
fi

# -----------------------------------------------------------------------------
#  3) Zabbix → Keep: route through Traefik (from this server: 403 = the route exists, the IP filter works)
# -----------------------------------------------------------------------------
cidrs="$(env_get ZABBIX_SOURCE_CIDRS)"
if [[ -n "${DOMAIN}" ]]; then
  c="$(curl -sk -o /dev/null -w '%{http_code}' --max-time 10 --resolve "keep-api.${DOMAIN}:443:127.0.0.1" \
       -X POST "https://keep-api.${DOMAIN}/alerts/event/zabbix" 2>/dev/null || true)"
  case "${c}" in
    403)     row ok   "Zabbix → Keep (route)" "https://keep-api.${DOMAIN}/alerts/event/zabbix exists; only ${cidrs:-?} may send" ;;
    401|400|422) row ok "Zabbix → Keep (route)" "route open from this server and asks for the key (HTTP ${c}); allowed: ${cidrs:-?}" ;;
    *)       row fail "Zabbix → Keep (route)" "HTTP ${c:-000} → hydra logs traefik" ;;
  esac
  [[ -z "${cidrs}" ]] && row warn "Zabbix → Keep (IP filter)" "ZABBIX_SOURCE_CIDRS is empty → the Zabbix server cannot send (hydra install)"
  row skip "Zabbix → Keep (from Zabbix)" "starts on the Zabbix server: Alerts → Media types → Hydra Keep → Test"
fi

# -----------------------------------------------------------------------------
#  4) Portal → HolmesGPT / ClickHouse
# -----------------------------------------------------------------------------
if running portal; then
  rows_from < <(dc exec -T portal python3 -c '
import json, urllib.request, urllib.error
def out(st, link, txt): print("%s|%s|%s" % (st, link, txt), flush=True)
try:
    key = open("/run/secrets/holmes_api_key").read().strip()
except OSError:
    key = ""
def code(url, data=None, headers=None):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers or {}), timeout=10).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return type(e).__name__
c = code("http://holmes:5050/api/chat", b"{}", {"Content-Type": "application/json", "X-API-Key": key})
out("ok" if c in (200, 422) else "fail", "Portal → HolmesGPT", ("reachable, API key accepted" if c in (200, 422) else "HTTP %s" % c))
# Portal → ClickHouse (ratings): the hydra_rating account exists and can sign in (SELECT 1 touches no table)
import base64, os
try:
    rpw = open("/run/secrets/ch_rating_password").read().strip()
    host = os.environ.get("CLICKHOUSE_HOST", ""); port = os.environ.get("CLICKHOUSE_HTTP_PORT", "8123")
    if not host:
        out("skip", "Portal → ClickHouse (ratings)", "ClickHouse is not configured")
    else:
        scheme = "https" if os.environ.get("CLICKHOUSE_SECURE") == "true" else "http"
        req = urllib.request.Request(scheme + "://%s:%s/?query=SELECT%%201" % (host, port),
              headers={"Authorization": "Basic " + base64.b64encode(("hydra_rating:" + rpw).encode()).decode()})
        urllib.request.urlopen(req, timeout=10).read()
        out("ok", "Portal → ClickHouse (ratings)", "account hydra_rating works (stars are saved)")
except urllib.error.HTTPError as e:
    out("fail", "Portal → ClickHouse (ratings)", "HTTP %s — hydra update (external ClickHouse: re-run out/clickhouse_init.sql)" % e.code)
except Exception as e:
    out("fail", "Portal → ClickHouse (ratings)", str(e)[:120])
try:
    s = json.load(urllib.request.urlopen("http://127.0.0.1:8080/api/status", timeout=10)).get("services", {})
    ch = s.get("clickhouse", {})
    out("ok" if ch.get("state") == "ok" else "fail", "Portal → ClickHouse", "%s (%s)" % (ch.get("state"), ch.get("detail")))
except Exception as e:
    out("fail", "Portal → ClickHouse", str(e)[:120])
' 2>&1)
else
  row fail "Portal" "portal is not running → hydra logs portal"
fi

# -----------------------------------------------------------------------------
#  5) Syslog → Vector → ClickHouse (one test line with a code, like hydra test)
# -----------------------------------------------------------------------------
CODE="LINK-$(tr -dc 'A-Z0-9' < /dev/urandom | head -c 6)"
VAL_log_host=""
if command -v logger >/dev/null 2>&1 && running vector && running holmes; then
  logger -n 127.0.0.1 -P 514 -d -t hydra-links -p local0.err "${CODE} links test (hydra test links)" 2>/dev/null
  rows_from < <(dc exec -T holmes python3 - "${CODE}" <<'PY' 2>&1
import base64, os, sys, time, urllib.parse, urllib.request
code = sys.argv[1]
try:
    env = dict(kv.decode("utf-8", "replace").split("=", 1) for kv in open("/proc/1/environ", "rb").read().split(b"\0") if b"=" in kv)
except OSError as e:
    print("fail|Syslog → Vector → ClickHouse|cannot read the HolmesGPT environment: %s" % e); sys.exit(0)
u = urllib.parse.urlparse(env.get("HYDRA_CH_RO_URL", "").replace("clickhouse+http://", "http://"))
CH_SCHEME = "https" if "protocol=https" in (u.query or "") else "http"
auth = "Basic " + base64.b64encode(("%s:%s" % (u.username, u.password)).encode()).decode()
sql = "SELECT host FROM hydra.logs WHERE received_at > now() - INTERVAL 5 MINUTE AND message LIKE '%%%s%%' LIMIT 1" % code
for i in range(12):
    try:
        req = urllib.request.Request(CH_SCHEME + "://%s:%s/?%s" % (u.hostname, u.port or 8123, urllib.parse.urlencode({"query": sql})), headers={"Authorization": auth})
        h = urllib.request.urlopen(req, timeout=10).read().decode().strip()
    except Exception as e:
        h = ""; err = str(e)
    if h:
        print("ok|Syslog → Vector → ClickHouse|test log %s arrived in %d s (host %s)" % (code, (i + 1) * 3, h)); print("VAL|log_host|%s" % h); break
    time.sleep(3)
else:
    print("fail|Syslog → Vector → ClickHouse|test log %s did not arrive within 36 s → hydra diag logs" % code)
PY
)
else
  row skip "Syslog → Vector → ClickHouse" "logger, vector or holmes not available"
fi

# -----------------------------------------------------------------------------
#  6) --ai: does the model UNDERSTAND the sources (the answer is compared with the exact number)
# -----------------------------------------------------------------------------
if [[ "${AI}" -eq 1 ]] && running holmes && running portal; then
  printf '\n  %sAI checks: one short question per source (on CPU several minutes each; results appear as they come)%s\n' "${D}" "${N}"
  printf '  %sThe questions wait in the same queue as the portal chat and alerts. Ctrl+C stops them and frees the model.%s\n' "${D}" "${N}"
  # Ctrl+C: "docker compose exec" does not pass the signal on, so the question would keep
  # running inside the container. Kill it there; the portal then sees the closed
  # connection and stops HolmesGPT (and the model) right away.
  # shellcheck disable=SC2329  # called by the trap
  ai_cancel() {
    trap - INT TERM
    printf '\n  %sStopping the AI question…%s\n' "${Y}" "${N}"
    dc exec -T portal python3 -c 'import os,signal
tag = "hydra-ai-" + "linkcheck"
for p in os.listdir("/proc"):
    try:
        if p.isdigit() and tag.encode() in open("/proc/%s/cmdline" % p, "rb").read():
            os.kill(int(p), signal.SIGTERM)
    except OSError:
        pass' >/dev/null 2>&1 || true
    exit 130
  }
  trap ai_cancel INT TERM
  rows_from < <(dc exec -T portal python3 -u - hydra-ai-linkcheck \
      "${VAL_zbx_hosts}" "${VAL_nb_devices}" "${CODE}" "${VAL_log_host}" <<'PY' 2>&1
import json, re, sys, threading, time, urllib.error, urllib.request
try:
    key = open("/run/secrets/holmes_api_key").read().strip()
except OSError:
    key = ""
zbx, nb, code, loghost = (sys.argv[2:] + ["", "", "", ""])[:4]
def ask(q):
    # Through the portal: same queue as chat/alerts, visible in "hydra ai", stopped by the
    # time limit (AI_MAX_RUN_MINUTES) or when this test is cancelled
    t0 = time.time()
    req = urllib.request.Request("http://127.0.0.1:8080/internal/ask",
                                 data=json.dumps({"ask": q, "hydra_kind": "test"}).encode(),
                                 headers={"Content-Type": "application/json", "X-API-Key": key})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=7200))
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error")
        except ValueError:
            msg = ""
        raise RuntimeError(msg or "HTTP %d" % e.code)
    return (d.get("analysis") or "").strip(), len(d.get("tool_calls") or []), int(time.time() - t0)
done = 0
def check(link, q, expect, cmp):
    # Progress right away (python -u): which question, then a line every minute while the model works
    global done
    done += 1
    print("[%d/%d] %s: asking HolmesGPT (started %s)…" % (done, total, link, time.strftime("%H:%M")))
    stop = threading.Event()
    def tick():
        m = 0
        while not stop.wait(60):
            m += 1
            print("      still working… %d min" % m)
    threading.Thread(target=tick, daemon=True).start()
    try:
        a, n, s = ask(q)
    except Exception as e:
        print("fail|%s|%s" % (link, str(e)[:120])); return
    finally:
        stop.set()
    short = " ".join(a.split())[:90]
    if n == 0:
        print("fail|%s|the model used no tool, it guessed (%d s): %s" % (link, s, short))
    elif cmp(a):
        print("ok|%s|correct: %s (%d tools, %d s)" % (link, expect, n, s))
    else:
        print("fail|%s|WRONG, expected %s, answered: %s (%d s)" % (link, expect, short, s))
has_num = lambda want: (lambda a: want in re.findall(r"\d+", a))
total = sum(1 for v in (zbx, loghost, nb) if v)
if zbx:
    check("AI → Zabbix", "How many hosts are in Zabbix? Reply with only the number.", zbx + " hosts", has_num(zbx))
if loghost:
    check("AI → ClickHouse", "In the ClickHouse table hydra.logs find the message that contains %s. Reply with only its host name." % code,
          "host " + loghost, lambda a: loghost.lower() in a.lower())
if nb:
    check("AI → NetBox", "How many devices are in NetBox? Reply with only the number.", nb + " devices", has_num(nb))
PY
)
  trap - INT TERM
fi

# -----------------------------------------------------------------------------
printf '\n'
if [[ "${FAIL}" -eq 0 ]]; then
  printf '  %s%d links OK%s' "${G}" "${PASS}" "${N}"
else
  printf '  %s%d failed%s, %d OK' "${R}" "${FAIL}" "${N}" "${PASS}"
fi
[[ "${WARNS}" -gt 0 ]] && printf ', %s%d warnings%s' "${Y}" "${WARNS}" "${N}"
printf '\n'
[[ "${AI}" -eq 0 ]] && printf '  %sDoes the AI understand the sources? hydra test links --ai  (slow on CPU)%s\n' "${D}" "${N}"
printf '\n'
[[ "${FAIL}" -eq 0 ]]
