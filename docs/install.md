# Hydra AIOps — installation guide

This guide walks through the whole installation, step by step: from preparing the servers
to the first AI report in the inbox. For the meaning of each setting after installation
see **[configuration.md](configuration.md)**, and for diagrams and flows
**[architecture.md](architecture.md)**. If something does not work: **[troubleshooting.md](troubleshooting.md)**.

> **Convention in the examples:** domain `hydra.example.lan`, Hydra server `10.10.20.12`,
> AI server `10.10.20.11`, Storage server `10.10.20.13`, Zabbix `10.10.20.5`.
> Replace them with your own values.

---

## Contents

0. [Overview: what is done and in which order](#0-overview-what-is-done-and-in-which-order)
1. [Requirements](#1-requirements)
2. [Preparing the AI server (vLLM or Ollama)](#2-preparing-the-ai-server-vllm-or-ollama)
3. [Preparing the Storage server (ClickHouse)](#3-preparing-the-storage-server-clickhouse)
4. [Active Directory, DNS and certificates](#4-active-directory-dns-and-certificates)
5. [Zabbix: read-only account for the AI](#5-zabbix-read-only-account-for-the-ai)
6. [Optional: existing NetBox, DB server, Kubernetes](#6-optional-existing-netbox-db-server-kubernetes)
7. [Preparing the Hydra server](#7-preparing-the-hydra-server)
8. [The installer TUI — how to use it](#8-the-installer-tui--how-to-use-it)
9. [Option 1 — installation (every question explained)](#9-option-1--installation-every-question-explained)
10. [Option 2 — offline bundle](#10-option-2--offline-bundle)
11. [ClickHouse schema on the Storage server](#11-clickhouse-schema-on-the-storage-server)
12. [Option 3 — health check](#12-option-3--health-check)
13. [Option 4 — NetBox token and Zabbix webhook](#13-option-4--netbox-token-and-zabbix-webhook)
14. [Portal — the home page](#14-portal--the-home-page)
15. [End-to-end test](#15-end-to-end-test)
16. [Isolation (going offline)](#16-isolation-going-offline)
17. [Moving, reinstalling, upgrading, backup](#17-moving-reinstalling-upgrading-backup)
18. [Uninstalling](#18-uninstalling)

---

## 0. Overview: what is done and in which order

| # | Where | What | Usually done by |
|---|---|---|---|
| 1 | AI server | vLLM or Ollama with tool calling (*skipped if the LLM runs locally*) | AI/infra team |
| 2 | Storage server | ClickHouse reachable from the Hydra server (*skipped if ClickHouse runs locally*) | DBA / infra |
| 3 | AD | service account + groups `Hydra-Users`, `Hydra-Admins` | AD administrator |
| 4 | DNS | subdomains `*.hydra.example.lan` → Hydra server | network team |
| 5 | Firewall | rules from reference.md §4 | network / security team |
| 6 | Zabbix | read-only user and API token | Zabbix administrator |
| 7 | Hydra server | Docker, `git clone`, **option 1**: guided installation (while the server is online, images are downloaded automatically) | you |
| 8 | Storage server | run `clickhouse_init.sql` (*with a local ClickHouse the script does it*) | DBA / you |
| 9 | Hydra server | **option 3** (check) and **option 4** (NetBox token, Zabbix webhook) | you |
| 10 | Zabbix | import the "Hydra" media type + action | Zabbix administrator |
| 11 | — | end-to-end test | you |
| 12 | Hydra server | **option 2**: offline bundle, then isolate the server | you |

Steps 1–6 can be done in parallel. The Hydra installation (step 7) does not need all of
them to be finished, but option 3 reports everything that is missing.

> **Everything on one server?** ClickHouse and the LLM are meant for separate servers
> (security, resources), but option 1 can also run them as containers on the Hydra
> server. Local LLM: **vLLM** (NVIDIA GPU) or **Ollama** (GPU or CPU).
> A separate AI server can also run vLLM or Ollama.

---

## 1. Requirements

### Hydra server

| | Minimum | Recommended |
|---|---|---|
| CPU | 4 vCPU | 8 vCPU |
| RAM | 16 GB | 32 GB |
| Disk | 120 GB SSD | 200 GB SSD |
| Architecture | x86_64 or arm64 | x86_64 |

- Linux: Ubuntu 22.04/24.04, Debian 12, RHEL/Rocky/Alma 9.
- **Docker Engine 24+** and **Docker Compose v2.24+** (`docker compose version`).
- Tools: `git`, `curl`, `openssl`, `tar`, `gzip`, `sha256sum` (present on all listed systems).
- While the server is online: access to Docker Hub and GitHub; for a local LLM also Hugging Face (vLLM) or registry.ollama.ai (Ollama).
- The offline bundle is 6–10 GB, about 10 GB more with the vLLM image. Models are separate, in `models/` (Qwen3.6-35B-A3B for vLLM:
  ~70 GB; qwen3.5:4b for local Ollama: ~3.4 GB).
- Free disk space: at least 10 GB at all times (`hydra diag` checks it). Backups go to
  `/var/backups/hydra` by default.

**Additionally, if ClickHouse or the LLM run locally on the Hydra server:**

| Local | Add to the Hydra server |
|---|---|
| ClickHouse | +4 vCPU, +16 GB RAM, disk for the archive (logs 90 days; an HDD is fine, see `CLICKHOUSE_DATA_DIR`) |
| vLLM | NVIDIA GPU with ≥ 80 GB memory (H100/H200) for Qwen3.6-35B-A3B in full precision, NVIDIA driver + **nvidia-container-toolkit**, +32 GB RAM, ~100 GB disk for the model |
| Ollama (GPU) | NVIDIA GPU with ≥ 8 GB memory, nvidia-container-toolkit, ~5 GB disk (model `qwen3.5:4b`) |
| Ollama (CPU) | +8 GB RAM, ~5 GB disk; works without a GPU, but investigations are slow (minutes) |

> The local Ollama uses a small model (`qwen3.5:4b`, ~3.4 GB) so it runs on an ordinary
> server. Analyses are simpler than with the 35B model on the AI server. For serious
> production a separate GPU AI server is recommended.

### AI server (if the LLM is not local)
- **vLLM:** NVIDIA GPU (e.g. H200), model **Qwen/Qwen3.6-35B-A3B**, port 8000 reachable from the Hydra server.
- **Ollama:** a model of your choice (with the "tools" tag), port 11434 reachable from the Hydra server.

### Storage server (if ClickHouse is not local)
ClickHouse 24.x or newer (26.8 LTS recommended), plenty of RAM (16 GB+), a large disk
(an HDD is fine: Hydra writes in large batches). Port 8123 (or 8443 with HTTPS) reachable from the Hydra server.

### Existing systems
Zabbix 7.x, Active Directory (LDAPS 636), internal SMTP; optionally Kubernetes, NetBox, a PostgreSQL server.

---

## 2. Preparing the AI server (vLLM or Ollama)

> **LLM locally on the Hydra server?** Skip this chapter. Option 1 starts the vLLM or
> Ollama container with the right parameters (see chapter 9, "AI model").

HolmesGPT works as an agent: in every step the model answers with a tool call. **Without
tool calling HolmesGPT cannot work.**

### 2A. vLLM (recommended for H100/H200)

```bash
vllm serve Qwen/Qwen3.6-35B-A3B \
  --host 0.0.0.0 --port 8000 \
  --max-model-len 262144 \
  --enable-auto-tool-choice \
  --tool-call-parser qwen3_coder \
  --reasoning-parser qwen3
# optional: --api-key <key>  (the same key is entered in install.sh)
```

**Check from the Hydra server** (after the firewall is set up):

```bash
# 1) List of models — note the exact "id", it is entered in install.sh
curl -s http://10.10.20.11:8000/v1/models | python3 -m json.tool

# 2) Tool calling — the answer must contain "tool_calls"
curl -s http://10.10.20.11:8000/v1/chat/completions -H 'Content-Type: application/json' -d '{
  "model": "Qwen/Qwen3.6-35B-A3B",
  "messages": [{"role": "user", "content": "What time is it in Belgrade? Call the tool."}],
  "tools": [{"type": "function", "function": {"name": "get_time",
    "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}}],
  "tool_choice": "auto"
}' | grep -o '"tool_calls"' && echo "TOOL CALLING WORKS"
```

### 2B. Ollama

```bash
# /etc/systemd/system/ollama.service.d/hydra.conf
[Service]
Environment="OLLAMA_HOST=0.0.0.0:11434"
Environment="OLLAMA_CONTEXT_LENGTH=131072"   # without this the context is too small for an investigation
Environment="OLLAMA_KEEP_ALIVE=-1"           # the model stays loaded
Environment="OLLAMA_NUM_PARALLEL=4"
```

```bash
sudo systemctl daemon-reload && sudo systemctl restart ollama
ollama pull <model>              # a model of your choice, with the "tools" tag
```

The check is the same as above, with port `11434` and the name of your model.
Ollama has no sign-in: on the firewall allow port 11434 **only from the Hydra server**.

Option 3 of `install.sh` runs the same check automatically (for both servers).

---

## 3. Preparing the Storage server (ClickHouse)

> **ClickHouse locally on the Hydra server?** Skip this and chapter 11. Option 1
> starts the container on an isolated network and creates the schema and accounts itself.

### 3.1 Installing ClickHouse
If ClickHouse already runs, go to 3.2. For a new installation use the official packages
(`clickhouse-server`, `clickhouse-client`, `clickhouse-common-static`):
- **with internet:** follow the guide on clickhouse.com (apt/yum repository, LTS version);
- **air-gapped:** on a machine with internet download the `.deb`/`.rpm` packages of the same
  version from `packages.clickhouse.com`, transfer them and install locally
  (`dpkg -i *.deb` or `dnf install ./*.rpm`).

### 3.2 Server settings
`/etc/clickhouse-server/config.d/hydra.xml`:

```xml
<clickhouse>
  <!-- Listen on an IP address the Hydra server can reach -->
  <listen_host>0.0.0.0</listen_host>
  <!-- Data on the large disk (HDD) -->
  <path>/data/clickhouse/</path>
  <tmp_path>/data/clickhouse/tmp/</tmp_path>
</clickhouse>
```

For production enable HTTPS (`<https_port>8443</https_port>` with a certificate from your
internal CA) and answer *HTTPS* in option 1 (`CLICKHOUSE_SECURE=true`); put the CA
certificate into `certs/trusted/` on the Hydra server.

`/etc/clickhouse-server/users.d/admin.xml` — an admin account that may create users
(needed by the Hydra script):

```xml
<clickhouse>
  <users>
    <default>
      <access_management>1</access_management>
      <networks><ip>127.0.0.1</ip><ip>::1</ip></networks>   <!-- admin only locally -->
    </default>
  </users>
</clickhouse>
```

Set a password for `default` (or a separate admin) according to your policy, then
`systemctl restart clickhouse-server`.

### 3.3 Firewall on the Storage server
- `8123/tcp` (or `8443/tcp`) — allowed **only from the Hydra server**.
- `9000/tcp` — only from the admin workstation (optional).

Create the schema and the Hydra accounts only after option 1 (chapter 11), because the
script generates them with passwords.

---

## 4. Active Directory, DNS and certificates

### 4.1 Active Directory
1. **Service account**, e.g. `svc-hydra` in `OU=Service Accounts`: an ordinary user,
   password that does not expire (or per policy, with a change in Hydra), **read-only** access to AD.
2. **Two groups:**
   - `Hydra-Users`: L2/L3 engineers (view everything; NOC, L1, L2, L3);
   - `Hydra-Admins`: Hydra administrators (Settings, NetBox changes, Superset admin).
3. Note: the domain controller address (`ldaps://dc01.example.lan:636`), the Base DN
   (`DC=example,DC=lan`) and the full DN of the service account.
4. If AD uses an internal CA, export the **CA certificate** (Base-64 `.cer`/`.crt`).
   After `git clone` it goes into `certs/trusted/`.

### 4.2 DNS
One wildcard record is simplest:

```
*.hydra.example.lan.   A   10.10.20.12
```

Or one by one: `portal`, `auth`, `superset`, `netbox` (if it is
local).

### 4.3 Certificates
Two possibilities:
- **Internal CA (recommended):** request a wildcard certificate for `*.hydra.example.lan`
  (and `hydra.example.lan`). Before option 1 put it into:
  - `certs/hydra.crt`: certificate + chain (intermediate) CA;
  - `certs/hydra.key`: private key (without a password).
- **Own Hydra CA:** if `certs/hydra.crt` does not exist, option 1 offers to create an
  internal Hydra CA and a wildcard certificate. Then `certs/ca/hydra-ca.crt` must be
  distributed to the engineers' computers (GPO → Trusted Root) and to the Zabbix server.
  - The CA can sign **only** names under `HYDRA_DOMAIN` (X.509 name constraints), so even a stolen CA key
    cannot make a trusted certificate for another site on those PCs.
  - No container gets the CA key: Traefik mounts only `certs/hydra.crt` and `certs/hydra.key`.
  - The key `certs/ca/hydra-ca.key` stays root-only on the server, because the next certificate needs it
    (valid 825 days). It is in every backup. If you keep it offline, put it back only when you renew.
  - A CA made before this change has no name constraints. To replace it, move `certs/ca/` away, delete
    `certs/hydra.crt` and `certs/hydra.key`, run option 1 again, then distribute the new CA.
  - After you replace `certs/hydra.crt` or `certs/hydra.key` yourself, restart Traefik:
    `docker compose restart traefik`.

---

## 5. Zabbix: read-only account for the AI

> The complete, step-by-step Zabbix ↔ Hydra setup (API account, media type, action, sync, tests, moving to another Zabbix) is in **[zabbix-integration.md](zabbix-integration.md)**.

In the Zabbix 7 web interface:

1. **Users → User roles → Create user role**
   - Name: `Hydra Read-only`, User type: **User**
   - Access to API: **Enabled**
   - API methods: **Allow list** (not Deny list!) → `*.get`, `apiinfo.version`
   - Access to UI elements and actions is not needed (everything can be off).
2. **Users → User groups → Create user group**: `Hydra-RO`, on the *Host
   permissions* tab **Read** for the host groups Hydra should see (e.g. all).
3. **Users → Users → Create user**: `hydra-ro`, group `Hydra-RO`, role `Hydra Read-only`.
4. **Users → API tokens → Create API token** for `hydra-ro` (no expiry or per policy).
   **Copy the token** — option 1 asks for it. In a terminal paste with **Ctrl+Shift+V**;
   a Zabbix token has exactly 64 characters.

Check after installation: `hydra test zabbix`. If it says "Not authorized" although the
token is valid, Apache does not pass the header through: `hydra fix zabbix`.

The Zabbix webhook to Hydra is set up later (chapter 13).

---

## 6. Optional: existing NetBox, DB server, Kubernetes

### 6.1 Existing NetBox
If you already have NetBox, Hydra uses it instead of its own container (read-only):
- In NetBox create the user `hydra-holmes` with **"Can view" only** and an
  API token with **Write enabled** off (see chapter 13A).
- Firewall: Hydra server → NetBox server, 443/tcp.
- If NetBox uses an internal CA, its certificate goes into `certs/trusted/`.

### 6.2 PostgreSQL on a separate DB server
If you do not want the PostgreSQL container: option 1 → "Existing DB server". The script
creates `out/postgres_external_init.sql` (databases and accounts with passwords), which the DBA runs:

```bash
psql -U postgres -f postgres_external_init.sql
```

In `pg_hba.conf` allow only the Hydra server IP (`scram-sha-256`), and on the firewall
Hydra server → DB server, 5432/tcp.

### 6.3 Kubernetes (read-only for HolmesGPT)

```bash
kubectl create serviceaccount hydra-holmes -n kube-system
kubectl create clusterrolebinding hydra-holmes-view \
  --clusterrole=view --serviceaccount=kube-system:hydra-holmes

# Long-lived token (Secret of type service-account-token)
kubectl apply -f - <<'EOF'
apiVersion: v1
kind: Secret
metadata:
  name: hydra-holmes-token
  namespace: kube-system
  annotations:
    kubernetes.io/service-account.name: hydra-holmes
type: kubernetes.io/service-account-token
EOF

TOKEN=$(kubectl -n kube-system get secret hydra-holmes-token -o jsonpath='{.data.token}' | base64 -d)
CA=$(kubectl -n kube-system get secret hydra-holmes-token -o jsonpath='{.data.ca\.crt}')
SERVER=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}')

cat > hydra-kubeconfig <<EOF
apiVersion: v1
kind: Config
clusters:
- name: prod
  cluster: {server: ${SERVER}, certificate-authority-data: ${CA}}
users:
- name: hydra-holmes
  user: {token: ${TOKEN}}
contexts:
- name: hydra
  context: {cluster: prod, user: hydra-holmes}
current-context: hydra
EOF
```

Transfer `hydra-kubeconfig` to the Hydra server. Option 1 asks for the path and copies it to
`secrets/kubeconfig`. The `view` ClusterRole gives no access to Secrets.

---

## 7. Preparing the Hydra server

### 7.1 Docker
**Ubuntu / Debian** (while the server is online):

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo systemctl enable --now docker
docker compose version     # must be v2.24 or newer
```

**RHEL / Rocky / Alma 9:**

```bash
sudo dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
sudo systemctl enable --now docker
```

> SELinux (RHEL): if containers cannot read mounted files, check
> `ausearch -m avc -ts recent`. Keeping the repository in `/opt` usually helps.

> **Docker networks:** option 1 asks for one **free /24** in your company (`HYDRA_DOCKER_NET`,
> e.g. `192.168.252`). Otherwise Docker uses 172.17–172.31 and hosts in those ranges become
> unreachable from Hydra.

### 7.2 Getting the code

```bash
sudo git clone https://github.com/nsimic2022/hydra-aiops.git /opt/hydra
cd /opt/hydra
sudo chmod +x install.sh hydra
```

Private repository: git asks for a user name and, as the password, a **token**
(GitHub → Settings → Developer settings → Fine-grained token, only this repo,
*Contents: Read-only*).

### 7.3 Certificates you already have
Before option 1 copy:
- the CA certificates of AD, Zabbix and an external NetBox/ClickHouse → `certs/trusted/` (`.crt` or `.pem`);
- the Hydra wildcard certificate (if you have one) → `certs/hydra.crt` and `certs/hydra.key`.

```bash
sudo mkdir -p certs/trusted
sudo cp /path/ad-ca.crt certs/trusted/
```

---

## 8. The installer TUI — how to use it

```bash
sudo ./install.sh          # menu
sudo ./install.sh 3        # one step directly, without the menu
HYDRA_NO_GUM=1 sudo ./install.sh   # plain text mode
```

- Menu:

  | # | Step |
  |---|---|
  | **1** | **Installation**: guided settings, images, start |
  | **2** | **Offline bundle**: images and models for working without internet or for another machine |
  | 3 | Health check |
  | 4 | After installation (NetBox token, Zabbix webhook) |
  | 5 | Update (`hydra update`) |
  | 0 | Exit |

- Above the menu it shows what is already done (✔ `.env`, ✔ containers, ✔ offline bundle), and
  the menu marks the next step itself.
- Image downloads show one line per image, with a progress bar from 0 to 100 %:

  ```
    ✔ [ 3/14] docker.io/library/traefik:v3.8.1        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━ 100%
    ↓ [ 4/14] docker.io/authelia/authelia:4.39.28     ━━━━━━━━━━━━━━━━━━────────────  61%
  ```
- Fields offer a value: **Enter** accepts it. When run again these are the values
  from the existing `.env`.
- **Skipping:** all addresses of other systems (AI server, Storage server, Zabbix, SMTP,
  email recipients, Active Directory, DB server, existing NetBox) may stay empty.
  Empty field + **Enter** = skip (in text mode also `-`). The installation continues,
  the system starts, and at the end it lists what was skipped. When the system is
  ready, run **option 1** again: all values entered so far are offered, so you fill in
  only what is missing.
- Colors: only green on black. The state is shown by a sign: ✔ success, ! warning,
  ✘ error, » skipped. On a Linux console (TTY, `TERM=linux`), whose font has no such
  signs, ASCII is used: `+` success, `!` warning, `x` error, `>` skipped,
  `####....` progress. ASCII can be forced: `HYDRA_ASCII=1 sudo ./install.sh`.
- **A component chosen after the offline bundle was made** (e.g. a local ClickHouse):
  the installation loads the bundle and downloads images that are not in it from the
  internet. Without internet make a new bundle (option 2) with the same choice.
- Choose with arrows **↑ ↓**, Yes/No with **← →** or the **y / n** keys.
- **Esc** or **Ctrl+C** cancels the step and returns to the menu. Secrets and `.env` that were already saved stay.
- The TUI uses [gum](https://github.com/charmbracelet/gum). The script downloads it
  (sha256 checked) into `tools/`, and option 2 packs it for the offline installation too.

---

## 9. Option 1 — installation (every question explained)

```bash
sudo ./install.sh 1
```

The script first generates secrets in `secrets/` (32 bytes of entropy, existing ones are never
overwritten), then asks:

### Hydra server
| Question | Example | Note |
|---|---|---|
| Base domain | `hydra.example.lan` | subdomains: `portal.`, `auth.`, `superset.`… |
| Hydra server IP address | `10.10.20.12` | ClickHouse accounts allow sign-in only from this address |
| Time zone | `Europe/Belgrade` | |
| Docker networks | `192.168.252` | first three octets of a free /24 |

### AI model (LLM)
First question: **"Where does the LLM run?"**

| Choice | What happens |
|---|---|
| Separate AI server — vLLM | asks for the IP and port (8000) |
| Separate AI server — Ollama | asks for the IP and port (11434) |
| Local — vLLM container | profile `localvllm`; needs an NVIDIA GPU and nvidia-container-toolkit |
| Local — Ollama container | profile `localollama` (GPU) or `localollamacpu` (CPU only) |

Then, depending on the choice:

| Question | Example | Note |
|---|---|---|
| AI server IP address / port | `10.10.20.11` / `8000` or `11434` | separate server only |
| Model name | pick from a list | separate server only: the script reads all models from `/v1/models` and you pick one (or "Other model" and type it); if the server does not answer, type the name |
| Hugging Face model name | `Qwen/Qwen3.6-35B-A3B` | local vLLM only; model in `models/hf/Qwen3.6-35B-A3B/` |
| Ollama model | `qwen3.5:4b` | local Ollama only; a small model (~3.4 GB) with tool calling, in `models/ollama/` |
| Ollama on a GPU? | Yes / No | local Ollama only; the script suggests "Yes" if Docker sees an NVIDIA GPU |
| Max context | `131072` (local Ollama: `16384` on CPU, `32768` on GPU) | vLLM: not larger than `--max-model-len`; local Ollama: becomes `OLLAMA_CONTEXT_LENGTH` (smaller context = less RAM) |

If the model for a local LLM is not in `models/`, the script downloads it before starting
(while the server is online) or reports that it must come with the offline bundle.

### Archive (ClickHouse)
| Question | Example | Note |
|---|---|---|
| Where does ClickHouse run? | Storage server / container | container = profile `localch` |
| Storage server IP address | `10.10.20.13` | Storage server only |
| Connection | HTTPS / HTTP | Storage server only; HTTPS for production (`CLICKHOUSE_SECURE`) |
| Port | `8443` (HTTPS) / `8123` (HTTP) | Storage server only |
| Data folder | empty or `/data/clickhouse` | container only; empty = Docker volume. Use a large disk for the archive |

### Zabbix
| Question | Example | Note |
|---|---|---|
| Full API URL | `https://zabbix.example.lan/zabbix/api_jsonrpc.php` | packaged Zabbix on Apache is under `/zabbix`; the web URL is derived from it |
| TLS certificate verification | Yes | for a self-signed certificate choose No or put the CA into `certs/trusted/` |
| IP/CIDR for the webhook | `10.10.20.5` | Zabbix server and proxies, comma separated (the IP from the URL is offered); others get HTTP 403 |

### Log senders
| Question | Example | Note |
|---|---|---|
| Who may send syslog/JSON logs | empty or `10.10.0.0/16,10.20.0.0/16` | empty = every device in the network; others are dropped (`LOG_SOURCE_CIDRS`) |

### Email (SMTP)
| Question | Example | Note |
|---|---|---|
| SMTP server / port | `smtp.example.lan` / `587` | |
| Encryption | STARTTLS / SSL / none | |
| SMTP user | empty | empty = relay without sign-in |
| Sender | `hydra-aiops@example.lan` | |
| Recipients | `noc-l2@example.lan,noc-l3@example.lan` | receive the AI reports |

### Active Directory and sign-in
| Question | Example |
|---|---|
| LDAPS URL | `ldaps://dc01.example.lan:636` (`ldap://` turns on StartTLS) |
| Certificate verification | Verify (CA in `certs/trusted/`) |
| Base DN | `DC=example,DC=lan` |
| Service account DN | `CN=svc-hydra,OU=Service Accounts,DC=example,DC=lan` |
| AD groups | `Hydra-Users`, `Hydra-Admins` |
| First administrator | `john.smith` (sAMAccountName; becomes Superset admin) |
| Two-factor sign-in | Off / Admins and automation / Everyone (`HYDRA_2FA`) |

### PostgreSQL, NetBox, automation, Kubernetes
| Question | Choice | Result |
|---|---|---|
| Where does PostgreSQL run? | container / existing DB server | external: the script creates `out/postgres_external_init.sql` |
| Which NetBox? | new container / existing | existing: URL + certificate verification; the script tests the API right away |
| Kubernetes read-only? | Yes / No | path to the kubeconfig (chapter 6.3) |

### What if something does not exist yet
Each of these fields may stay empty (Enter):

| Skipped | What works until then | How to complete it |
|---|---|---|
| AI server | everything except the AI analysis; hydra-intake sends the email "AI analysis FAILED" | option 1 → AI server IP |
| Storage server (ClickHouse) | Vector receives logs and keeps them in a disk buffer (up to 1 GB); Superset without a source | option 1 → Storage server IP, then `clickhouse_init.sql` |
| Zabbix | the webhook is closed (accepts only from the server itself); HolmesGPT without Zabbix tools | option 1 → URL and token, then option 4 |
| SMTP / recipients | alerts and the archive work, no email is sent | option 1 |
| Active Directory | sign-in with a **local admin account** (user `admin`, option 4 shows the password) | option 1 → AD; the local account is then no longer used |
| DB server | the PostgreSQL container is used | option 1 → "Existing DB server" |
| Existing NetBox | the NetBox container is used | option 1 → "Existing NetBox" |

Option 3 shows skipped items as a warning (!), not as an error.

### Review before writing
A table with all settings and the choice **Save and continue / Edit / Cancel**.
"Edit" repeats the questions with the values just entered.

### Passwords and tokens
Entered hidden and stored **only** in `secrets/` (each can be skipped with an empty entry;
the Zabbix token and AD password are not asked if that system was skipped):
- Zabbix API token (chapter 5);
- AD service account password;
- SMTP password (only if an SMTP user was entered);
- LLM API key (Enter if there is none; Ollama has no key).

### What the script then does by itself
1. Writes `.env` (no passwords). Lines you added by hand (e.g. `MEM_CLICKHOUSE=8g`) are kept.
2. Certificate: uses `certs/hydra.crt` or offers to create a Hydra CA.
3. Renders from templates:
   - `out/clickhouse_init.sql` (with the ClickHouse account passwords);
   - `out/postgres_external_init.sql` (external PostgreSQL only).
4. **Docker networks** in `HYDRA_DOCKER_NET` (writes `/etc/docker/daemon.json` and restarts Docker if needed).
5. **Docker images:** loads them from the offline bundle; without a bundle it downloads only
   the missing images from the internet (one line with a progress bar per image).
6. **Local LLM:** checks that the model is in `models/` (downloads it if there is internet).
7. **ClickHouse:**
   - local: starts the container, waits for it and applies `out/clickhouse_init.sql` itself;
   - Storage server: checks the accounts. If they do not exist, it shows the commands from chapter 11
     and asks whether to continue (Vector keeps logs in its buffer until the database is ready).
8. `docker compose up -d --pull never`.
9. Installs the `hydra` command and the nightly backup (`/etc/cron.d/hydra-backup`).

The first start takes 2–4 minutes (database migrations for NetBox, Superset). A local
LLM then loads the model into memory for up to 15 minutes (vLLM). During that time option 3
reports that the LLM does not answer.

---

## 10. Option 2 — offline bundle

```bash
sudo ./install.sh 2
```

When it is needed:
- **before isolating the server**, so the system can be reinstalled without internet;
- to **move to another machine** or install on a machine that is never online
  (the bundle is made on a machine with internet, then the whole folder is copied).

If the server was online during option 1, the images are already downloaded, so the bundle only
packs what exists. Steps:

1. **Local components:** "Include the ClickHouse container?" and "Local LLM?" (no / vLLM / Ollama).
   Only the images of what is chosen are downloaded.
2. **Docker images:** all images from `versions.env`, each with its own progress line.
3. **Superset image:** built locally with the ClickHouse and PostgreSQL drivers.
4. **Model for a local LLM** (only if chosen):
   - vLLM: Hugging Face name (default `Qwen/Qwen3.6-35B-A3B`) → `models/hf/Qwen3.6-35B-A3B/`;
   - Ollama: model tag (default `qwen3.5:4b`, ~3.4 GB) → `models/ollama/`.
   Both tools show their own progress line. Models do not go into the `.tar.gz`: they stay in
   `models/` and are moved together with the folder.
5. **gum TUI** for x86_64 and arm64 → `tools/`.
6. **Packing:** `offline-bundle/hydra-aiops-images.tar.gz` + `.sha256` +
   `images.txt` + `local.txt`.

It takes 15–40 minutes depending on the internet speed (longer with the vLLM model). If
downloading an image fails, its line turns red with the reason below it.
The usual fix is correcting the version in `versions.env`.

For an installation without internet copy the **whole** folder `/opt/hydra/` (with
`offline-bundle/`, `tools/` and `models/`) and run option 1: the images are loaded from the bundle.

---

## 11. ClickHouse schema on the Storage server

> Only for ClickHouse on a Storage server. Option 1 prepares a local container itself.

Option 1 creates `out/clickhouse_init.sql` with:
- the database `hydra` and the tables `logs` (90 days), `ai_reports`, `alert_events` and `ai_ratings` (2 years), `log_sources`;
- views for Superset: `v_incident_mttr`, `v_daily_alerts`, `v_daily_log_volume`, `v_ai_ratings`;
- the accounts `hydra_writer` (INSERT only, Vector), `hydra_ro` (SELECT only, HolmesGPT,
  Superset, portal) and `hydra_rating` (INSERT only into `ai_ratings`, portal), all **only from the Hydra server IP**.

```bash
# on the Hydra server
scp out/clickhouse_init.sql admin@10.10.20.13:/tmp/

# on the Storage server
clickhouse-client --user default --password --multiquery < /tmp/clickhouse_init.sql
shred -u /tmp/clickhouse_init.sql
```

The script is idempotent, so it is safe to run again (e.g. after an IP address change or
after an update that changed the schema).

**Check from the Hydra server:**

```bash
curl -s -u "hydra_ro:$(sudo cat secrets/ch_ro_password)" \
  "http://10.10.20.13:8123/?query=SHOW%20TABLES%20FROM%20hydra"
```

---

## 12. Option 3 — health check

```bash
sudo ./install.sh 3      # or: hydra status
```

| Check | What red means |
|---|---|
| Containers | `hydra logs <service>` |
| LLM: models | the AI server does not run, firewall or wrong address; a local LLM is still loading the model (`hydra logs vllm` / `ollama-cpu`) |
| LLM: model exists | the model name in `.env` does not match `/v1/models` |
| LLM: tool calling | vLLM without `--enable-auto-tool-choice --tool-call-parser …`; Ollama model without the "tools" tag |
| ClickHouse: `hydra_ro` / `hydra_writer` | Storage server: `clickhouse_init.sql` was not run or the Hydra server IP differs; local: run option 1 again |
| Zabbix API / token | API URL, certificate or token (`hydra test zabbix`) |
| NetBox (external) | URL, firewall, token or CA |
| AD, SMTP | firewall or wrong address/port |
| `secrets/` | permissions: `chmod 700 secrets && chmod 644 secrets/*` |

More detail: `hydra diag` (full report in `diag/`) and `hydra test links` (every link between tools).

---

## 13. Option 4 — NetBox token and Zabbix webhook

```bash
sudo ./install.sh 4      # or: hydra setup
```

### 13A. NetBox read-only token for HolmesGPT
In NetBox (local or existing):
1. **Admin → Users → Add**: `hydra-holmes` (no staff/superuser rights).
2. **Admin → Permissions → Add**: name `hydra-readonly`, *Actions* **"Can view" only**,
   *Object types*: DCIM, IPAM, Circuits, Virtualization, Tenancy; *Users*: `hydra-holmes`.
3. **Admin → API Tokens → Add**: user `hydra-holmes`, **Write enabled off**.
4. Copy the token:
   - NetBox 4.5+ gives a v2 token like `nbt_<key>.<token>`;
   - older NetBox gives a v1 token of 40 hex characters;
   - both work.

Option 4 asks for the token, saves it and restarts HolmesGPT.

> Local NetBox: sign in first as a member of `Hydra-Admins` (gets superuser
> rights automatically), then do the steps above.

### 13B. Zabbix → Hydra webhook

> The complete, step-by-step Zabbix ↔ Hydra setup (API account, media type, action, sync, tests, moving to another Zabbix) is in **[zabbix-integration.md](zabbix-integration.md)**.
The portal builds a ready media type for this Hydra (URL and API key already inside):

1. Portal → **Settings → Zabbix → Hydra alerts → DOWNLOAD MEDIA TYPE FOR ZABBIX**
   (administrators only).
2. Zabbix: **Alerts → Media types → Import** → choose the file → turn on **Update existing**
   (when "Hydra" is already there) → Import. Then click **Test** on "Hydra" (keep the
   defaults) — expect "Media type test successful". The test message is not stored in Hydra.
3. **Administration → Macros**: global macro `{$ZABBIX.URL}` (with the `$`) =
   `https://zabbix.example.lan/zabbix` (used for the link in the alert).
4. **Users → Users** → the user who receives alerts (e.g. Admin) → **Media → Add**:
   Type "Hydra", Send to "hydra", all severities → Add → Update.
5. **Alerts → Actions → Trigger actions → Create action** "Hydra AI triage":
   - *Conditions*: start with one test host (Host equals …) AND Trigger severity ≥ **Warning**
     (the AI analyses Warning, Average, High and Disaster; with ≥ High Hydra never sees the rest);
   - *Operations*: Send to users → that user, Send only to → Hydra;
   - *Recovery operations*: Notify all involved (**required**: without recovery Hydra does
     not know the problem is resolved, so MTTR does not work).
   - *Update operations*: Notify all involved — acknowledge, close and suppress then reach
     Hydra at once (ACK badge, closed/suppressed problems disappear, their AI analysis stops).
6. Check on the Hydra server: `hydra test links`. Later widen the action from one host
   to more host groups.

The media type tries 10 times, once a minute, so a Hydra restart or update does not lose
alerts. Whatever is still missed (Hydra was down longer), the **sync with Zabbix** catches up:
at start, every `ZABBIX_SYNC_MINUTES` (5), with the **⟳ SYNC WITH ZABBIX** button above
INCIDENTS, or `hydra zabbix sync`. It only READS Zabbix (the `hydra-read` token). Keep
`ZABBIX_SYNC_SEVERITY` (default `warning`) the same as the action condition.

Delete the downloaded file after the import (it contains the API key). The Zabbix server must
trust Hydra's certificate: the internal CA or `certs/ca/hydra-ca.crt` in the system certificate
store on the Zabbix server (`update-ca-certificates` or `update-ca-trust`).

If **Test** fails, the message says why (403 = IP filter, 401 = key, TLS, DNS) —
see troubleshooting.md §31.

---

## 14. Portal — the home page

`https://portal.hydra.example.lan` (sign in with AD, members of `Hydra-Users`/`Hydra-Admins`).

| Element | What it shows |
|---|---|
| Severity tiles | number of active problems per Zabbix severity (Disaster, High, Average, Warning, Information, Not classified); clicking one filters INCIDENTS, clicking again shows all |
| INCIDENTS | current incidents with Zabbix severities and colors, repeats in the last 30 days, and the HolmesGPT analysis of each; rate each analysis with 1–5 stars |
| INVESTIGATION | questions to HolmesGPT (e.g. "Why is switch X Gi1/0/24 down?") with live steps, follow-up questions, FAST/DEEP mode and a STOP button; skills list |
| PIPELINE | on top the cards for NetBox, Superset and Zabbix; below a line, the system map: each tile is a component with a status light; dots move only on real events |
| INTEGRATIONS | who gets the emails (rules by level, host group, days and hours), webhooks to other tools, the delivery log, CSV export (`hydra notify`) |
| SETTINGS | administrators only: all settings (read-only), Zabbix media type download, backups, theme |

**Status lights:** green = works · orange = warning · red = down · grey = off / not configured.

**Demo view** (invented data, clearly marked "DEMO DATA"):
`https://portal.hydra.example.lan/?demo=1`, useful for a presentation before real alerts arrive.

How it works and how to change it: [configuration.md → Portal](configuration.md#15-portal).

---

## 15. End-to-end test

Quick: `hydra test` (a coded log → database → HolmesGPT) and `hydra test links`.

By hand:

1. **Logs** (from any Linux server or from the Hydra server itself):
   ```bash
   logger -n hydra.example.lan -P 514 -d -p local0.err "HYDRA TEST: link down Gi1/0/24"
   ```
   After ~10 s:
   ```bash
   curl -s -u "hydra_ro:$(sudo cat secrets/ch_ro_password)" \
     "http://10.10.20.13:8123/?query=SELECT%20timestamp,host,message%20FROM%20hydra.logs%20ORDER%20BY%20timestamp%20DESC%20LIMIT%205"

   # local ClickHouse:
   sudo docker compose exec clickhouse clickhouse-client --user hydra_ro \
     --password "$(sudo cat secrets/ch_ro_password)" \
     --query "SELECT timestamp, host, message FROM hydra.logs ORDER BY timestamp DESC LIMIT 5"
   ```
   On the portal the "logs/min" number grows and dots move devices → Vector → ClickHouse.
2. **Alert:** cause a real problem on a test host (Warning or higher). The **Test** button of the
   `Hydra` media type only checks the connection (a test message is not stored).
3. **INCIDENTS:** the alert appears in the portal within seconds; `hydra logs intake` shows it arrived
   and that it went to the AI queue.
4. **AI:** after 1–5 minutes (GPU) or longer (CPU) the email "[Hydra AI] High | …" with the analysis arrives.
   The portal shows "investigation in progress…", then the finished analysis.
5. **Archive:** in Superset (SQL Lab, database *Hydra ClickHouse*):
   ```sql
   SELECT created_at, host, alert_name, substring(ai_analysis, 1, 300)
   FROM hydra.ai_reports ORDER BY created_at DESC LIMIT 5
   ```
6. **Recovery:** when Zabbix sends the recovery, `hydra.v_incident_mttr` gets a row with the resolution time.

If no email arrives: `hydra logs intake`, `hydra errors portal` and `hydra errors holmes`.
If the email "AI analysis FAILED" arrives, the AI server or a data source was not available
(option 3).

---

## 16. Isolation (going offline)

When option 3 passes without errors and the test from chapter 15 succeeds:
1. **Option 2**: make the offline bundle (while the server is still online).
2. Make a backup (`hydra backup`) and keep the whole folder `/opt/hydra/` (with `offline-bundle/`,
   `tools/`, `models/`) plus the backup in a safe place. That is the complete recovery package.
3. Remove internet access from the Hydra server (firewall/routing).
4. Run option 3 again. Nothing in the system needs the internet (telemetry is off in
   all components).

---

## 17. Moving, reinstalling, upgrading, backup

### Moving to a new machine
1. On the old machine: option 2 (if the bundle is not current), then `hydra backup`.
2. Copy the whole folder `/opt/hydra/` and the backup file to the new machine (USB / internal share),
   together with `models/` if the LLM runs locally.
3. On the new machine install Docker (offline OS packages if there is no internet).
4. Option 1 (values are offered from the existing `.env`), then `hydra restore <file>`.
5. If the Hydra server IP changed: run `out/clickhouse_init.sql` again
   on the Storage server (not needed with a local ClickHouse) and update DNS,
   the firewall and `ZABBIX_SOURCE_CIDRS`.

### Upgrading versions
1. While online: `hydra update` (git pull, new images, a backup is made first).
2. To change an image version yourself: edit `versions.env`, then `hydra update`.
3. `hydra status`.
4. Option 2 (new offline bundle), then isolate again.

### Backup
Automatic: before every `hydra update` and every night at 02:17. By hand: `hydra backup`;
list: `hydra backup list`; restore: `hydra restore <file>`. Settings: `BACKUP_*` in `.env`.

| What | In the backup |
|---|---|
| Secrets, settings, certificates | `secrets/`, `.env`, `certs/`, `runtime/` |
| PostgreSQL (NetBox, Superset, Authelia incl. 2FA phones) | `pg_dumpall` |
| NetBox files, Authelia data, hydra-intake's store (`runtime/intake`) | small Docker volumes, `runtime/` |
| Local ClickHouse | AI reports, alert history, ratings, log sources (`hydra.logs` only with `BACKUP_CLICKHOUSE_LOGS=true`) |
| ClickHouse on a Storage server | **not included** — `clickhouse-backup` or a disk snapshot there |
| Local LLM models | **not included** — `models/` (can also be downloaded again while online) |

Every backup is **read back once** right after it is written (`hydra backup verify`): every archive inside is
checked and the parts a restore needs must be there (`.env`, `secrets/`, certificates, the PostgreSQL dump). A
backup that fails the check is reported as FAILED on SETTINGS → Backup. `hydra backup verify [file]` checks any
backup by hand (read-only).

The backup contains passwords: it is `chmod 600` in a root-only folder. Copy it regularly
to a second place (another disk or server).

**Encrypt the backups (recommended).** A backup holds every password and the CA key. With a recovery key,
every backup and standby copy is encrypted to it (OpenPGP, `gpg`), so a copied file is useless without the
private key:

```
sudo hydra backup key new      # asks a passphrase; writes the PRIVATE key once to /root/hydra-backup-recovery-….asc
```

Then move that private-key file **off the server** (password safe, USB in a safe), keep its passphrase with it,
and delete it on the server (`shred -u <file>`). Only the public key stays, in `/etc/hydra/backup-recipient.asc`,
outside the Hydra folder, so it is not in any backup.

- The encrypted backups are called `hydra-backup-…tar.gz.gpg`.
- Every backup is still checked before it is encrypted. `hydra backup verify` then checks the envelope, and
  `hydra backup verify <file> --key <private key>` checks everything.
- A restore needs the private key: `hydra restore <file> --key <private key>`.
- A key you made elsewhere: `hydra backup key set <public.asc>`. Back to plain backups: `hydra backup key off`.
- **Without the private key and its passphrase, no encrypted backup can be restored.**

### When the Hydra server fails (one server)
Hydra keeps working through restarts on its own: every container restarts after a crash or a reboot
(`restart: unless-stopped`) and has a health check, hydra-intake keeps every alert on disk until it is handed on,
and Vector buffers on disk while ClickHouse is away. When the server itself is lost:

1. A new machine with Docker and the same IP (or update DNS and `ZABBIX_SOURCE_CIDRS`).
2. The Hydra folder (git clone, or the offline bundle) and the newest backup from the second place.
3. `sudo ./install.sh 1` (it offers the values from the backup's `.env` once restored), then
   `hydra restore <file>` and `hydra status`. Alerts Zabbix sent meanwhile come in through the Zabbix
   sync within a minute (`hydra zabbix sync`).

Practise it once on a test machine: `hydra backup verify` says the backup is complete, the drill says how long
the restore takes on your hardware.

### Signed updates
`hydra update` installs, and `hydra paste` runs, code from git as root. To make sure that code really comes from
Hydra's releases, trust the release key once on the server:

```
sudo hydra signing trust      # shows the key's fingerprint, asks, writes /etc/hydra/allowed_signers
hydra signing                 # trusted keys, and whether the installed version is signed
```

From then on an update or a `hydra paste` whose commit is not signed with a trusted key is refused, and nothing is
changed. The file is outside the Hydra folder on purpose: a change in the repository cannot change who is trusted.
Your own key can be added too: `hydra signing trust '<ssh-ed25519 …>' <name>`. An edit made in GitHub's web editor
is not signed with Hydra's key, so it is refused until a signed commit follows it. To stop checking:
`hydra signing off`. Without a trusted key nothing changes: updates work as before, with a warning.

### A second Hydra server (standby, optional)
A standby server is a second machine with Hydra installed but **stopped**. Every 15 minutes it fetches a fresh
copy of the primary (the same content as a backup), checks it and keeps the newest two. When the primary is lost,
one command starts Hydra on the standby from the newest copy. It is switched on **by hand**, so two Hydras never
run at once (they would send every email twice). At most 15 minutes of data can be lost; alerts from that time
come back through the Zabbix sync.

Set it up (at install: the question *"This is the standby of"*; or later):
1. On the second server: install Hydra (option 1, the same values as the primary), then
   `hydra standby setup <primary-ip>`. Hydra stops there and the command prints **one line**.
2. On the primary: run that line, `sudo hydra standby allow <standby-ip> 'ssh-ed25519 …'` (a public key, not a password).
   The firewall must let the standby reach SSH (port 22) on the primary.
3. On the standby: `hydra standby pull` (the first copy now), then `hydra standby status`.

How it is protected: the standby logs in as the user `hydra-standby` with its own key, from its IP only; that key
can run nothing but the copy command (no shell, no forwarding, no password). The primary's host key is checked on
every copy. Copies contain passwords: root-only folder `BACKUP_DIR/standby`, chmod 600. **SETTINGS → Backups** on
the primary shows the last copy, and an email goes to `MAIL_TO` when no good copy came for 30 minutes.

When the primary is lost:
1. On the standby: `hydra standby promote`. It is refused while the primary still answers on 443; stop Hydra
   there first (`hydra stop`), or use `--force` if it is broken but up. With encrypted backups the copy is
   encrypted too: bring the private key, `hydra standby promote --key <private key>`.
2. Point the Hydra names (DNS) to the standby, and check `ZABBIX_SOURCE_CIDRS` and the firewall if its IP is new
   to Zabbix.
3. When the old primary comes back: `hydra stop` on it, then make it the new standby:
   `hydra standby off && hydra standby setup <new-primary-ip>`.

Back to one server: `hydra standby off` on both. On a standby, `hydra start`, `update`, `ai` and the like are
refused while it is a standby. Settings: `HYDRA_ROLE`, `STANDBY_PEER`, `STANDBY_SYNC_MINUTES` (5–60).

---

## 18. Uninstalling

```bash
sudo docker compose --profile localdb --profile localnetbox down
# Also delete the data (IRREVERSIBLE):
sudo docker compose --profile localdb --profile localnetbox down -v
sudo rm -f /etc/cron.d/hydra-backup /usr/local/bin/hydra
```

On the Storage server (if needed):

```sql
DROP DATABASE hydra;
DROP USER hydra_ro, hydra_writer, hydra_rating;
DROP SETTINGS PROFILE hydra_readonly_profile, hydra_writer_profile;
```

In Zabbix remove the action "Hydra AI triage", the media type "Hydra" (and "Hydra Keep" from before 2.0) and the user `hydra-ro`.
