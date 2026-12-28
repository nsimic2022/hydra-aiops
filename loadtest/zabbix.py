"""Hydra load test — zabbix: the Zabbix API client with the safety gates.

The load test writes to Zabbix, so everything here is fenced in:
  * The token must belong to a dedicated user that is NOT a Super admin and can write
    to exactly ONE host group: LOADTEST_GROUP ("Hydra loadtest"). That group is made by
    hand on the TEST Zabbix only; a production Zabbix does not have it, so the tool stops.
  * Every host in that group must be a test host (name starts with "lt-", tag hydra=loadtest).
    One foreign host there and the tool stops without changing anything.
  * Every write (items, triggers, values, acknowledgements, deletes) goes through
    `_own()` / `_own_names()`, which only lets through ids and names of those test hosts.
Hydra's own Zabbix token is never used here and stays read-only.
"""
from __future__ import annotations

import glob
import json
import ssl
import time
import urllib.error
import urllib.request
from typing import Any

PREFIX = "lt-"
TAG = ("hydra", "loadtest")


class Refused(Exception):
    """A safety gate said no: nothing was changed."""


def _ssl(verify: bool) -> ssl.SSLContext:
    """TLS: the system CAs plus the internal CAs in certs/trusted (mounted at /hydra/trusted)."""
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    for path in glob.glob("/hydra/trusted/*.crt") + glob.glob("/hydra/trusted/*.pem"):
        try:
            ctx.load_verify_locations(cafile=path)
        except (ssl.SSLError, OSError):
            pass
    return ctx


class Zabbix:
    """JSON-RPC client for one Zabbix server; knows the test hosts after `check()`."""

    def __init__(self, url: str, token: str, group: str, verify: bool = True, timeout: float = 30.0):
        """url = …/api_jsonrpc.php; token = the load test user's API token; group = the only writable host group."""
        self.url, self.token, self.group_name = url, token.strip(), group
        self.ctx, self.timeout = _ssl(verify), timeout
        self.group_id = ""
        self.hosts: dict[str, str] = {}        # host name → hostid (test hosts only)
        self.events: set[str] = set()          # open problem ids of test hosts (from the last problems())
        self.calls = 0

    # --- transport ------------------------------------------------------------------
    def call(self, method: str, params: Any, auth: bool = True) -> Any:
        """One API call; raises RuntimeError with Zabbix's own message on an API error."""
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
        headers = {"Content-Type": "application/json-rpc"}
        if auth:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self.url, data=body, headers=headers)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout, context=self.ctx) as resp:
                    data = json.load(resp)
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
                if attempt == 2:
                    raise RuntimeError(f"Zabbix API not reachable: {exc}") from exc
                time.sleep(2 * (attempt + 1))
        self.calls += 1
        if "error" in data:
            err = data["error"]
            raise RuntimeError(f"Zabbix {method}: {err.get('message', '')} {err.get('data', '')}".strip())
        return data.get("result")

    # --- safety gates -----------------------------------------------------------------
    def check(self) -> dict[str, Any]:
        """All gates; fills self.group_id and self.hosts. Raises Refused before any change."""
        version = str(self.call("apiinfo.version", {}, auth=False))
        if int(version.split(".")[0]) < 7:
            raise Refused(f"Zabbix {version}: the load test needs Zabbix 7.0 or newer (history.push)")
        me = self.call("user.checkAuthentication", {"token": self.token}, auth=False) or {}
        if str(me.get("type", "")) == "3":
            raise Refused(f"user '{me.get('username')}' is a Super admin — it can change everything. "
                          "Use a dedicated user (type Admin) that can write ONLY to the group "
                          f"'{self.group_name}'.")
        writable = self.call("hostgroup.get", {"output": ["groupid", "name"], "editable": True}) or []
        names = sorted(g["name"] for g in writable)
        if names != [self.group_name]:
            if self.group_name not in names:
                raise Refused(f"the host group '{self.group_name}' does not exist or this user cannot write to it. "
                              "Create it by hand on the TEST Zabbix and give the load test user Read-write on it.")
            others = ", ".join(n for n in names if n != self.group_name)
            raise Refused(f"this user can also change other host groups: {others}. "
                          f"It may write ONLY to '{self.group_name}'.")
        self.group_id = next(g["groupid"] for g in writable if g["name"] == self.group_name)
        found = self.call("host.get", {"output": ["hostid", "host"], "groupids": [self.group_id],
                                       "selectTags": ["tag", "value"]}) or []
        foreign = [h["host"] for h in found
                   if not h["host"].startswith(PREFIX)
                   or {"tag": TAG[0], "value": TAG[1]} not in h.get("tags", [])]
        if foreign:
            raise Refused(f"the group '{self.group_name}' has hosts that are not load test hosts: "
                          f"{', '.join(foreign[:5])}{' …' if len(foreign) > 5 else ''}. Move them out first.")
        self.hosts = {h["host"]: h["hostid"] for h in found}
        return {"version": version, "user": me.get("username", ""), "hosts": len(self.hosts)}

    def _own(self, hostids: list[str]) -> list[str]:
        """Only ids of our test hosts pass; anything else stops the run."""
        mine = set(self.hosts.values())
        bad = [h for h in hostids if h not in mine]
        if bad:
            raise Refused(f"refusing to touch hosts that are not load test hosts: {bad[:5]}")
        return hostids

    def _own_names(self, names: list[str]) -> list[str]:
        """Only names of our test hosts pass."""
        bad = [n for n in names if n not in self.hosts]
        if bad:
            raise Refused(f"refusing to send values to hosts that are not load test hosts: {bad[:5]}")
        return names

    # --- setup ----------------------------------------------------------------------------
    def create_hosts(self, hosts: list[dict[str, Any]]) -> None:
        """Creates test hosts ({host, ip, role}) in the test group, with the hydra=loadtest tags."""
        for h in hosts:
            if not h["host"].startswith(PREFIX):
                raise Refused(f"host name without the {PREFIX} prefix: {h['host']}")
        for chunk in _chunks(hosts, 100):
            res = self.call("host.create", [{
                "host": h["host"], "groups": [{"groupid": self.group_id}],
                "tags": [{"tag": TAG[0], "value": TAG[1]}, {"tag": "environment", "value": "loadtest"},
                         {"tag": "role", "value": h["role"]}],
                "interfaces": [{"type": 1, "main": 1, "useip": 1, "ip": h["ip"], "dns": "", "port": "10050"}],
            } for h in chunk])
            for h, hid in zip(chunk, res["hostids"]):
                self.hosts[h["host"]] = hid

    def existing_keys(self) -> dict[str, set[str]]:
        """host name → item keys it already has (so setup can be run again and only adds what is missing)."""
        out: dict[str, set[str]] = {}
        by_id = {i: n for n, i in self.hosts.items()}
        for chunk in _chunks(list(by_id), 200):
            for it in self.call("item.get", {"output": ["key_", "hostid"], "hostids": self._own(chunk)}) or []:
                out.setdefault(by_id[it["hostid"]], set()).add(it["key_"])
        return out

    def create_checks(self, checks: list[dict[str, Any]]) -> None:
        """One trapper item + one trigger per {host, key, name, sev, kind}; trigger closable by hand."""
        for chunk in _chunks(checks, 250):
            self._own([self.hosts[c["host"]] for c in chunk])
            self.call("item.create", [{
                "hostid": self.hosts[c["host"]], "name": "LT " + c["kind"], "key_": c["key"],
                "type": 2, "value_type": 3, "history": "1d", "trends": "0",
                "tags": [{"tag": TAG[0], "value": TAG[1]}],
            } for c in chunk])
            self.call("trigger.create", [{
                "description": c["name"], "expression": f"last(/{c['host']}/{c['key']})=1",
                "priority": c["sev"], "manual_close": 1,
                "tags": [{"tag": "lt_kind", "value": c["kind"]}],
            } for c in chunk])

    # --- run ------------------------------------------------------------------------------
    def push(self, values: list[tuple[str, str, int]]) -> int:
        """Sends (host, key, 0/1) to the trapper items (history.push); returns how many were refused."""
        if not values:
            return 0
        self._own_names([v[0] for v in values])
        now = int(time.time())
        res = self.call("history.push", [{"host": h, "key": k, "value": str(v), "clock": now} for h, k, v in values])
        return sum(1 for d in (res or {}).get("data", []) if d.get("error"))

    def problems(self) -> list[dict[str, Any]]:
        """Open problems of the test hosts (eventid, trigger, ack/suppressed state)."""
        ids = list(self.hosts.values())
        out: list[dict[str, Any]] = []
        for chunk in _chunks(ids, 500):
            out += self.call("problem.get", {"output": ["eventid", "objectid", "name", "acknowledged", "suppressed"],
                                             "hostids": self._own(chunk), "source": 0, "object": 0}) or []
        self.events = {p["eventid"] for p in out}
        return out

    def act(self, eventids: list[str], action: int, message: str = "", until: int = 0) -> None:
        """event.acknowledge on test problems only (1 close, 2 ack, 4 message, 32 suppress).

        Only ids seen in the last problems() of the test hosts pass."""
        eventids = [e for e in eventids if e in self.events]
        if not eventids:
            return
        params: dict[str, Any] = {"eventids": eventids, "action": action | (4 if message else 0)}
        if message:
            params["message"] = message[:2048]
        if until:
            params["suppress_until"] = until
        self.call("event.acknowledge", params)

    # --- cleanup ----------------------------------------------------------------------------
    def delete_hosts(self) -> int:
        """Deletes every test host (and with it its items, triggers and history) from the test group."""
        ids = self._own(list(self.hosts.values()))
        for chunk in _chunks(ids, 200):
            self.call("host.delete", chunk)
        n = len(ids)
        self.hosts = {}
        return n


def _chunks(seq: list[Any], n: int):
    """Splits a list into pieces of n (the API takes arrays; smaller pieces keep each call short)."""
    for i in range(0, len(seq), n):
        yield seq[i:i + n]
