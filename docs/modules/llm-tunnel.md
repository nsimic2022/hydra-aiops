# LLM tunnel: the AI server at another site (optional)

[← Modules](../MODULES.md)

## What it does

Use it when the AI server (vLLM) is at **another site that Hydra cannot reach**: no route between the two
networks, but both reach the internet. The AI server makes **one outgoing, encrypted connection** to Hydra's site
and offers its model through it. Hydra then sees the model as `http://llm-tunnel:18000/v1`, as if it were local.

```
 AI server (site B)                                         Hydra (site A)
 vLLM 127.0.0.1:8000                                        HolmesGPT → http://llm-tunnel:18000/v1
   ▲                                                           │
 chisel client ── outgoing TCP ──► firewall of site A ──► llm-tunnel (chisel server)
 (service hydra-tunnel)   LLM_TUNNEL_PUBLIC_HOST:LLM_TUNNEL_PORT  → this server, port LLM_TUNNEL_PORT
```

* **Site B** (AI server) needs nothing from its network team: the connection goes out.
* **Site A** (Hydra) needs one forward on its firewall: `LLM_TUNNEL_PUBLIC_HOST:LLM_TUNNEL_PORT` → this server,
  same TCP port, best allowed **only from the AI server's public address**.
* The tool is [chisel](https://github.com/jpillora/chisel) 1.12.0 (MIT, used unchanged): SSH encryption inside
  a TCP/HTTP connection, a server key, an account.

## Where it lives

| | |
|---|---|
| Container | `llm-tunnel` (profile `llmtunnel`), image `docker.io/jpillora/chisel:1.12.0` (`LLM_TUNNEL_IMAGE` in `versions.env`) |
| Port | `LLM_TUNNEL_PORT` (default 2222) on this server: the only port it publishes |
| Network | `hydra_edge` only (never the database network) |
| Secrets | `llm_tunnel_key` (server key, EC P-256), `llm_tunnel_users` (one account; may open only `0.0.0.0:18000`) — made by `./install.sh`, never overwritten |
| Code | `lib/tunnel_client.py` (fingerprint, script for the AI server), `hydra tunnel` |
| On the AI server | `/usr/local/bin/chisel`, `/etc/hydra-tunnel/auth.env` (account, root only), service `hydra-tunnel` |

## Rules

* **The server key is pinned.** The AI server connects only to a Hydra whose key has the fingerprint written in
  its service; a third party in between is refused.
* **The account can do one thing:** open the listener `0.0.0.0:18000` inside `llm-tunnel`. It cannot open other
  ports, cannot reach anything in Hydra (no forward towards Hydra's networks is allowed), and the container runs
  read-only, without privileges, as user 65534.
* **Read-only towards the AI server:** Hydra only sends questions to the model, as with a direct connection.
* **The password never appears in a command line** (`ps`), only in root-only files on both sides.
* The chisel download on the AI server is checked against its pinned SHA-256 before it is installed.

## Configuration

Everything that depends on where Hydra runs is in `.env`, asked by `./install.sh` → option 1 → *AI model* →
*Separate AI server at another site — vLLM through a tunnel*:

| Variable | Default | Meaning |
|---|---|---|
| `LLM_TUNNEL` | `off` | `on` = the tunnel is used (HolmesGPT uses `AI_LLM_BASE_URL=http://llm-tunnel:18000/v1`) |
| `LLM_TUNNEL_PUBLIC_HOST` | — | Address the AI server reaches Hydra at: the public IP (or name) of Hydra's site |
| `LLM_TUNNEL_PORT` | `2222` | TCP port on that address, forwarded to this server (the same port here) |
| `LLM_TUNNEL_TARGET` | `127.0.0.1:8000` | The model on the AI server, as the AI server itself sees it |
| `AI_LLM_MODEL` | — | Model name as the AI server's `/v1/models` shows it |

**Hydra moves** (new server, new site, other public address or port): run `./install.sh` → option 1 again and
type the new values, ask the network team for the new forward, then `hydra tunnel client` and run the new script
on the AI server. The key and the account stay the same, unless you delete them on purpose.

## First start

1. `./install.sh` → option 1 → *AI model* → *through a tunnel*; type the address, port, target and model name.
2. Network team of Hydra's site: forward `LLM_TUNNEL_PUBLIC_HOST:LLM_TUNNEL_PORT` (TCP) → this server, same port,
   source only the AI server's public address. Test from the AI server:
   `timeout 10 bash -c '</dev/tcp/<public host>/<port>' && echo OPEN || echo CLOSED`.
3. `hydra tunnel client` → copy the script **only** to the AI server and run it there as root
   (`bash hydra-tunnel.sh`). It installs chisel and the service `hydra-tunnel`, which reconnects by itself.

   **Without copy-paste** (consoles, no clipboard): no keys are exchanged by hand. Hydra makes the key and
   the password; the AI server only needs this one file, and it travels as a file:

   ```bash
   sudo hydra tunnel client --save          # on Hydra: ~/hydra-tunnel.sh, only you can read it
   ```
   From a laptop that reaches both servers over SSH (for example both VPNs on), Windows or Linux terminal:
   ```bash
   scp <you>@<hydra>:hydra-tunnel.sh .
   scp hydra-tunnel.sh root@<ai server>:/root/
   ```
   Then on the AI server `bash /root/hydra-tunnel.sh`, and delete the three copies
   (`rm hydra-tunnel.sh` on Hydra and the AI server, `del hydra-tunnel.sh` on Windows). SSH encrypts the
   copy; the password never appears on a screen.
4. `hydra tunnel` → *AI server connected* and *Model answers through the tunnel*; then `hydra test links --ai`.

## Maintenance

| Task | How |
|---|---|
| Status | `hydra tunnel` (container, last connection, model test) |
| On the AI server | `systemctl status hydra-tunnel`, `journalctl -u hydra-tunnel -n 50` |
| New password for the account | delete `secrets/llm_tunnel_users`, `hydra update` (makes a new one), then `hydra tunnel client` and run the new script on the AI server |
| New server key | delete `secrets/llm_tunnel_key`, `hydra update`, new script on the AI server (the fingerprint changed) |
| Turn it off | `./install.sh` → option 1 → *AI model* → another choice; on the AI server `systemctl disable --now hydra-tunnel` |
| Upgrade chisel | `LLM_TUNNEL_IMAGE` in `versions.env` and `CHISEL_VERSION` / `CHISEL_SHA256` in `lib/tunnel_client.py` together |

Harden the AI server too: vLLM listens on all its addresses; with the tunnel it can listen on `127.0.0.1` only,
and `--api-key` adds a key (then put the same key in `secrets/llm_api_key`).

## Tests

`tests/test_llm_tunnel.py` (in `hydra selftest`, level *tunnel*): the service is locked down, install makes a
valid key and an account that may open only `0.0.0.0:18000`, the script takes every value from `.env`, pins the
fingerprint and checksum and refuses bad values. With `HYDRA_TEST_CHISEL=/path/to/chisel` it also runs the real
tunnel end to end (and checks that chisel prints the same fingerprint).
