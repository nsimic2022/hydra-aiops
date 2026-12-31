"""Hydra load test — the generator: test hosts in a TEST Zabbix, random incidents, syslog, a journal.

Run through `hydra loadtest …` (a one-shot container, compose profile "loadtest"):
  plan      what would be created (no Zabbix needed)
  check     only the safety gates (zabbix.py) — changes nothing
  setup     creates the missing test hosts, items and triggers
  run       the test: starts with ~LOADTEST_START_OPEN open incidents, grows to LOADTEST_PEAK_OPEN,
            every alarm kind fires at least once, plus storms, flapping, ACK/suppress/close and syslog
  resolve   sends OK to every test check (all test problems close)
  clean     resolve, wait for Hydra to see it, then delete every test host from Zabbix

Stop at any time: `hydra loadtest stop` (or Ctrl+C) — every open test problem is closed first.
The journal (runtime/loadtest/run-*.jsonl) is what `hydra loadtest report` compares with Hydra.
"""
from __future__ import annotations

import json
import os
import random
import signal
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import catalog  # noqa: E402
from catalog import ALL_KINDS, ROLES, Kind, Role  # noqa: E402
from logs import ZBX_TO_SYSLOG, Syslog, line  # noqa: E402
from zabbix import Refused, Zabbix  # noqa: E402

STATE = Path(os.environ.get("LOADTEST_STATE", "/state"))

# Hard caps: an .env value above them is lowered to them
CAPS = {"LOADTEST_HOSTS": 3000, "LOADTEST_MINUTES": 1440, "LOADTEST_PEAK_OPEN": 400,
        "LOADTEST_START_OPEN": 100, "LOADTEST_LOGS_PER_SEC": 500, "LOADTEST_NEW_PER_MIN": 120}
DEFAULTS = {"LOADTEST_HOSTS": 1200, "LOADTEST_MINUTES": 120, "LOADTEST_PEAK_OPEN": 150,
            "LOADTEST_START_OPEN": 20, "LOADTEST_LOGS_PER_SEC": 40, "LOADTEST_NEW_PER_MIN": 30,
            "LOADTEST_RAMP_MINUTES": 60}


def setting(name: str) -> int:
    """A whole-number setting from the environment, never above its hard cap."""
    try:
        val = int(os.environ.get(name, "") or DEFAULTS[name])
    except ValueError:
        val = DEFAULTS[name]
    return max(0, min(val, CAPS.get(name, val)))


# =============================================================================
#  The plan: which hosts and checks exist (the same every time for the same count)
# =============================================================================
@dataclass(frozen=True)
class Host:
    """One test host: name, fake IP (198.18.0.0/15, the range reserved for benchmarks), role, number."""
    name: str
    ip: str
    role: Role
    no: int

    @property
    def kinds(self) -> tuple[Kind, ...]:
        """The alarm kinds this host can raise."""
        return catalog.kinds_for(self.role, self.no)


def plan(total: int) -> list[Host]:
    """All test hosts for `total`: lt-<role>-0001… in role order (stable, so setup can be repeated)."""
    out: list[Host] = []
    counts = catalog.role_counts(total)
    for role in ROLES:
        for n in range(1, counts[role.id] + 1):
            idx = len(out)
            out.append(Host(f"{role.prefix}-{n:04d}", f"198.18.{idx // 250}.{idx % 250 + 1}", role, n))
    return out


def key(kind: Kind) -> str:
    """Zabbix item key of an alarm kind."""
    return "lt." + kind.id


# =============================================================================
#  The scenario
# =============================================================================
@dataclass
class Incident:
    """One open (or flapping) test problem."""
    host: Host
    kind: Kind
    until: float
    flaps: int = 0
    next_flip: float = 0.0
    up: bool = True               # value 1 sent last
    storm: str = ""
    last_log: float = 0.0


@dataclass
class Stats:
    """Counters written to the journal and status file."""
    opened: int = 0
    closed: int = 0
    flips: int = 0
    acks: int = 0
    suppressed: int = 0
    closed_by_hand: int = 0
    storms: int = 0
    push_errors: int = 0
    kinds_seen: set[str] = field(default_factory=set)


class Scenario:
    """Decides every second what opens, closes, flaps or gets acknowledged, and sends it."""

    def __init__(self, hosts: list[Host], push: Callable[[list[tuple[str, str, int]]], int],
                 log: Callable[[bytes], bool], journal: Callable[[dict[str, Any]], None],
                 minutes: int, start_open: int, peak_open: int, ramp_minutes: int, new_per_min: int,
                 logs_per_sec: int, rng: random.Random, clock: Callable[[], float] | None = None):
        """push/log/journal are the outputs (Zabbix values, syslog lines, journal lines); clock can be faked in tests."""
        self.hosts, self.push, self.log, self.journal = hosts, push, log, journal
        self.rng, self.clock = rng, clock or time.time
        self.t0 = self.clock()
        self.end = self.t0 + minutes * 60
        self.start_open, self.peak_open = start_open, max(peak_open, start_open)
        self.ramp = max(60, ramp_minutes * 60)
        self.new_per_min, self.logs_per_sec = new_per_min, logs_per_sec
        self.open: dict[tuple[str, str], Incident] = {}
        self.stats = Stats()
        self.by_kind: dict[str, list[Host]] = {}
        for h in hosts:
            for k in h.kinds:
                self.by_kind.setdefault(k.id, []).append(h)
        # every kind once, in random order, before the random phase
        self.coverage = [k for k in ALL_KINDS if k.id in self.by_kind]
        rng.shuffle(self.coverage)
        self.muted: dict[str, float] = {}       # host → silent until (no background logs)
        span = self.end - self.t0
        self.storm_at = [self.t0 + span * f for f in (0.25, 0.5, 0.75)]
        self.drain_at = sorted(self.t0 + span * f for f in (0.1, 0.2, 0.3, 0.6))
        self.surge: tuple[str, float] | None = None
        self._new_budget = 0.0
        self._log_budget = 0.0

    # --- helpers ------------------------------------------------------------------------
    def target(self, now: float) -> int:
        """How many problems should be open now: START at once, then up to PEAK over the ramp."""
        frac = min(1.0, (now - self.t0) / self.ramp)
        return int(self.start_open + (self.peak_open - self.start_open) * frac)

    def _pick(self) -> tuple[Host, Kind] | None:
        """Next incident: first every kind once (coverage), then random by weight; 10% on an already sick host."""
        if self.coverage:
            kind = self.coverage.pop()
            free = [h for h in self.by_kind[kind.id] if (h.name, kind.id) not in self.open]
            return (self.rng.choice(free), kind) if free else None
        if self.open and self.rng.random() < 0.10:
            host = self.rng.choice(list(self.open.values())).host
            choices = [k for k in host.kinds if (host.name, k.id) not in self.open]
            if choices:
                return host, self.rng.choices(choices, [k.weight for k in choices])[0]
        kinds = [k for k in ALL_KINDS if k.id in self.by_kind]
        for _ in range(10):
            kind = self.rng.choices(kinds, [k.weight for k in kinds])[0]
            host = self.rng.choice(self.by_kind[kind.id])
            if (host.name, kind.id) not in self.open:
                return host, kind
        return None

    def _open(self, host: Host, kind: Kind, now: float, storm: str = "", minutes: float = 0) -> list[tuple[str, str, int]]:
        """Opens one incident (value 1) and sends its log lines."""
        life = minutes * 60 if minutes else min(3600.0, max(60.0, self.rng.expovariate(1 / 600)))
        inc = Incident(host, kind, now + life, storm=storm, last_log=now)
        if kind.flap and not storm and self.rng.random() < 0.15:
            inc.flaps = self.rng.randint(3, 6)
            inc.next_flip = now + self.rng.uniform(30, 90)
        self.open[(host.name, kind.id)] = inc
        self.stats.opened += 1
        self.stats.kinds_seen.add(kind.id)
        if kind.mute:
            self.muted[host.name] = max(self.muted.get(host.name, 0), inc.until)
        for text in kind.on:
            self.log(line(host.name, kind.app, catalog.fill(text, host.no), ZBX_TO_SYSLOG[kind.sev], now))
        self.journal({"t": now, "a": "open", "host": host.name, "kind": kind.id, "sev": kind.sev,
                      "name": catalog.fill(kind.name, host.no), "storm": storm, "flaps": inc.flaps})
        return [(host.name, key(kind), 1)]

    def _close(self, inc: Incident, now: float, why: str = "") -> list[tuple[str, str, int]]:
        """Closes one incident (value 0) and sends its recovery lines."""
        self.open.pop((inc.host.name, inc.kind.id), None)
        self.stats.closed += 1
        for text in inc.kind.off:
            self.log(line(inc.host.name, inc.kind.app, catalog.fill(text, inc.host.no), "notice", now))
        self.journal({"t": now, "a": "close", "host": inc.host.name, "kind": inc.kind.id, "why": why})
        return [] if not inc.up else [(inc.host.name, key(inc.kind), 0)]

    def _storm(self, now: float) -> list[tuple[str, str, int]]:
        """A switch goes down and 15-30 servers behind it become unreachable within a minute."""
        self.stats.storms += 1
        tag = f"storm-{self.stats.storms}"
        out: list[tuple[str, str, int]] = []
        minutes = self.rng.uniform(5, 10)
        sw = [h for h in self.hosts if h.role.id == "switch"]
        if sw:
            s = self.rng.choice(sw)
            for kid in ("port_down", "icmp_unreachable"):
                k = next(k for k in s.kinds if k.id == kid)
                if (s.name, kid) not in self.open:
                    out += self._open(s, k, now, tag, minutes)
        servers = [h for h in self.hosts if h.role.id in ("linux", "windows")]
        for h in self.rng.sample(servers, min(len(servers), self.rng.randint(15, 30))):
            k = next(k for k in h.kinds if k.id == "agent_unavailable")
            if (h.name, k.id) not in self.open:
                out += self._open(h, k, now, tag, minutes)
        self.journal({"t": now, "a": "storm", "tag": tag, "size": len(out)})
        return out

    def _drain_case(self, now: float) -> None:
        """Unusual-log cases for Drain3: a never-seen line, a surge, a host that goes silent."""
        case = ("new", "surge", "silent", "new")[len(self.drain_at) % 4]
        linux = [h for h in self.hosts if h.role.id == "linux"] or self.hosts
        h = self.rng.choice(linux)
        if case == "new":
            self.log(line(h.name, "kernel", f"watchdog: BUG: soft lockup - CPU#{h.no % 8} stuck for 23s! "
                                            f"[kworker/{h.no % 8}:1:{h.no}]", "crit", now))
        elif case == "surge":
            self.surge = (h.name, now + 120)
        else:
            for s in self.rng.sample(linux, min(5, len(linux))):
                self.muted[s.name] = now + 75 * 60   # longer than SILENT_LOG_MINUTES (60)
        self.journal({"t": now, "a": "drain3", "case": case, "host": h.name})

    def _background(self, now: float) -> None:
        """Normal background logs from random hosts (silent hosts send nothing) and a running surge."""
        self._log_budget += self.logs_per_sec
        while self._log_budget >= 1:
            self._log_budget -= 1
            h = self.rng.choice(self.hosts)
            if self.muted.get(h.name, 0) > now or not h.role.background:
                continue
            app, msg = self.rng.choice(h.role.background)
            self.log(line(h.name, app, catalog.fill(msg, h.no), "info", now))
        if self.surge and self.surge[1] > now:
            for _ in range(20):
                self.log(line(self.surge[0], "sshd", f"Failed password for invalid user admin from 10.10.66."
                                                     f"{self.rng.randint(1, 254)} port {self.rng.randint(1024, 65000)} ssh2",
                              "warning", now))

    # --- one second -------------------------------------------------------------------------
    def tick(self) -> list[tuple[str, str, int]]:
        """Everything that happens in one second; returns the Zabbix values it sent."""
        now = self.clock()
        out: list[tuple[str, str, int]] = []
        for inc in list(self.open.values()):
            if inc.flaps and now >= inc.next_flip:
                inc.up = not inc.up
                inc.flaps -= 1 if not inc.up else 0
                inc.next_flip = now + self.rng.uniform(30, 90)
                self.stats.flips += 1
                out.append((inc.host.name, key(inc.kind), 1 if inc.up else 0))
                self.journal({"t": now, "a": "flip", "host": inc.host.name, "kind": inc.kind.id, "up": inc.up})
                if not inc.flaps and not inc.up:
                    self._close(inc, now, "flapped")
            elif now >= inc.until and not inc.flaps:
                out += self._close(inc, now, "time")
            elif inc.up and inc.kind.on and now - inc.last_log > 60:
                inc.last_log = now
                text = catalog.fill(self.rng.choice(inc.kind.on), inc.host.no)
                self.log(line(inc.host.name, inc.kind.app, text, ZBX_TO_SYSLOG[inc.kind.sev], now))
        if self.storm_at and now >= self.storm_at[0]:
            self.storm_at.pop(0)
            out += self._storm(now)
        if self.drain_at and now >= self.drain_at[0]:
            self.drain_at.pop(0)
            self._drain_case(now)
        # the first START_OPEN at once, then at most NEW_PER_MIN a minute
        want = self.target(now) - len(self.open)
        if self.stats.opened == 0:
            budget = want
        else:
            self._new_budget = min(self._new_budget + self.new_per_min / 60, self.new_per_min)
            budget = min(want, int(self._new_budget))
            self._new_budget -= max(0, budget)
        for _ in range(max(0, budget)):
            pick = self._pick()
            if pick:
                out += self._open(*pick, now)
        self._background(now)
        if out:
            self.stats.push_errors += self.push(out)
        return out

    def actions(self, problems: list[dict[str, Any]]) -> list[tuple[str, list[str]]]:
        """What engineers would do with open problems: ~10% ACK, ~3% suppress, ~3% close by hand."""
        todo: dict[str, list[str]] = {"ack": [], "suppress": [], "close": []}
        for p in problems:
            if p.get("acknowledged") == "1" or p.get("suppressed") == "1":
                continue
            r = self.rng.random()
            if r < 0.004:
                todo["ack"].append(p["eventid"])
            elif r < 0.005:
                todo["suppress"].append(p["eventid"])
            elif r < 0.006:
                todo["close"].append(p["eventid"])
        self.stats.acks += len(todo["ack"])
        self.stats.suppressed += len(todo["suppress"])
        self.stats.closed_by_hand += len(todo["close"])
        return [(k, v) for k, v in todo.items() if v]

    def stop(self) -> list[tuple[str, str, int]]:
        """Closes every open test problem (end of test or stop)."""
        now = self.clock()
        out: list[tuple[str, str, int]] = []
        for inc in list(self.open.values()):
            inc.flaps = 0
            out += self._close(inc, now, "stop")
        if out:
            self.stats.push_errors += self.push(out)
        return out


# =============================================================================
#  Commands
# =============================================================================
def connect() -> Zabbix:
    """The Zabbix client for the load test user, with all safety gates passed."""
    url = os.environ.get("LOADTEST_ZABBIX_URL") or os.environ.get("ZABBIX_API_URL", "")
    if not url:
        raise Refused("LOADTEST_ZABBIX_URL is empty")
    try:
        token = Path(os.environ.get("LOADTEST_TOKEN_FILE", "/run/secrets/loadtest_zabbix_token")).read_text().strip()
    except OSError:
        token = ""
    if not token:
        raise Refused("no load test token: run  hydra loadtest token  and paste the token of the load test user")
    verify = os.environ.get("ZABBIX_VERIFY_SSL", "true").lower() != "false"
    zbx = Zabbix(url, token, os.environ.get("LOADTEST_GROUP", "Hydra loadtest"), verify)
    info = zbx.check()
    say(f"Zabbix {info['version']} at {url}, user {info['user']}: all safety checks passed "
        f"({info['hosts']} test hosts in '{zbx.group_name}').")
    return zbx


def say(msg: str) -> None:
    """One line of output (the hydra command shows it)."""
    print(msg, flush=True)


def cmd_plan() -> int:
    """Prints what setup would create; needs no Zabbix."""
    hosts = plan(setting("LOADTEST_HOSTS"))
    checks = sum(len(h.kinds) for h in hosts)
    say(f"{len(hosts)} test hosts, {checks} checks (item + trigger each), {len(ALL_KINDS)} alarm kinds:")
    counts = catalog.role_counts(len(hosts))
    for r in ROLES:
        say(f"  {r.prefix:9} {counts[r.id]:5} hosts  {len(r.kinds):2} kinds")
    lv = {"not classified": 0, "information": 1, "warning": 2, "average": 3, "high": 4, "disaster": 5}
    floor_name = (os.environ.get("AI_MIN_SEVERITY", "warning") or "warning").strip().lower()
    ai = sum(1 for k in ALL_KINDS if k.sev >= lv.get(floor_name, 2))
    say(f"Kinds at {floor_name} or above (go to the AI, a few of each): {ai}")
    return 0


def cmd_setup(zbx: Zabbix) -> int:
    """Creates the missing test hosts and checks; can be run again safely."""
    hosts = plan(setting("LOADTEST_HOSTS"))
    missing = [h for h in hosts if h.name not in zbx.hosts]
    if missing:
        say(f"Creating {len(missing)} test hosts …")
        zbx.create_hosts([{"host": h.name, "ip": h.ip, "role": h.role.id} for h in missing])
    have = zbx.existing_keys()
    checks = [{"host": h.name, "key": key(k), "kind": k.id, "sev": k.sev, "name": catalog.fill(k.name, h.no)}
              for h in hosts for k in h.kinds if key(k) not in have.get(h.name, set())]
    if checks:
        say(f"Creating {len(checks)} checks (trapper item + trigger) …")
        for i in range(0, len(checks), 1000):
            zbx.create_checks(checks[i:i + 1000])
            say(f"  {min(i + 1000, len(checks))}/{len(checks)}")
    extra = sorted(set(zbx.hosts) - {h.name for h in hosts})
    say(f"Ready: {len(hosts)} test hosts." + (f" ({len(extra)} more from an earlier, bigger setup.)" if extra else ""))
    return 0


def cmd_run(zbx: Zabbix) -> int:
    """The load test itself; ends at LOADTEST_MINUTES, on `hydra loadtest stop` or on Ctrl+C."""
    hosts = [h for h in plan(setting("LOADTEST_HOSTS")) if h.name in zbx.hosts]
    if not hosts:
        raise Refused("no test hosts yet — run  hydra loadtest setup  first")
    STATE.mkdir(parents=True, exist_ok=True)
    stop_file = STATE / "STOP"
    stop_file.unlink(missing_ok=True)
    run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    jpath = STATE / f"run-{run_id}.jsonl"
    jfile = jpath.open("a", encoding="utf-8")

    def journal(ev: dict[str, Any]) -> None:
        jfile.write(json.dumps(ev, ensure_ascii=False) + "\n")

    params = {k: setting(k) for k in DEFAULTS}
    sys_host = os.environ.get("LOADTEST_SYSLOG_HOST", "hydra-host")
    syslog = Syslog(sys_host, int(os.environ.get("LOADTEST_SYSLOG_PORT", "514")), params["LOADTEST_LOGS_PER_SEC"] + 60)
    seed = int(os.environ.get("LOADTEST_SEED", "") or time.time())
    sc = Scenario(hosts, zbx.push, syslog.send, journal, params["LOADTEST_MINUTES"], params["LOADTEST_START_OPEN"],
                  params["LOADTEST_PEAK_OPEN"], params["LOADTEST_RAMP_MINUTES"], params["LOADTEST_NEW_PER_MIN"],
                  params["LOADTEST_LOGS_PER_SEC"], random.Random(seed))
    journal({"t": sc.t0, "a": "start", "run": run_id, "seed": seed, "hosts": len(hosts), "params": params,
             "syslog": f"{sys_host}:{syslog.addr[1]}"})
    (STATE / "last-run").write_text(jpath.name + "\n")
    stopping = {"why": ""}

    def on_signal(_sig: int, _frm: Any) -> None:
        stopping["why"] = "stopped"
    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    say(f"Load test {run_id}: {len(hosts)} hosts, {params['LOADTEST_MINUTES']} min, "
        f"{params['LOADTEST_START_OPEN']} → {params['LOADTEST_PEAK_OPEN']} open problems. Stop: hydra loadtest stop")
    last_status = last_actions = 0.0
    try:
        while not stopping["why"]:
            t = time.time()
            if t >= sc.end:
                stopping["why"] = "finished"
                break
            if stop_file.exists():
                stopping["why"] = "stopped"
                break
            sc.tick()
            if t - last_actions > 30:
                last_actions = t
                try:
                    for what, ids in sc.actions(zbx.problems()):
                        action = {"ack": 2, "suppress": 32, "close": 1}[what]
                        zbx.act(ids, action, f"Hydra load test: {what}", int(t) + 900 if what == "suppress" else 0)
                        journal({"t": t, "a": what, "events": ids})
                except RuntimeError as exc:
                    journal({"t": t, "a": "error", "msg": str(exc)[:300]})
            if t - last_status > 60:
                last_status = t
                st = sc.stats
                say(f"  {int((t - sc.t0) / 60):3} min: open {len(sc.open):3}, opened {st.opened}, closed {st.closed}, "
                    f"kinds {len(st.kinds_seen)}/{len(ALL_KINDS)}, logs {syslog.sent} sent / {syslog.dropped} dropped")
                jfile.flush()
            time.sleep(max(0.0, 1.0 - (time.time() - t)))
    finally:
        # The problems stay open, so they can be reviewed by hand in Hydra and Zabbix; "hydra loadtest clean"
        # (or resolve) closes them. LOADTEST_CLOSE_AT_END=on closes them here, as before.
        left_open = len(sc.open)
        if (os.environ.get("LOADTEST_CLOSE_AT_END", "off") or "off").lower() == "on":
            say(f"Closing {left_open} open test problems …")
            try:
                sc.stop()
                left_open = 0
            except (RuntimeError, Refused) as exc:
                say(f"! could not close every problem ({exc}) — run: hydra loadtest resolve")
        else:
            say(f"{left_open} test problems stay open for review — close them with: hydra loadtest clean (or resolve)")
        syslog.close()
        st = sc.stats
        journal({"t": time.time(), "a": "end", "why": stopping["why"] or "error", "opened": st.opened,
                 "closed": st.closed, "flips": st.flips, "acks": st.acks, "suppressed": st.suppressed,
                 "closed_by_hand": st.closed_by_hand, "storms": st.storms, "push_errors": st.push_errors,
                 "kinds": sorted(st.kinds_seen), "logs_sent": syslog.sent, "logs_dropped": syslog.dropped,
                 "log_errors": syslog.errors, "api_calls": zbx.calls, "left_open": left_open})
        jfile.close()
    say(f"Load test {stopping['why'] or 'ended'}. Opened {sc.stats.opened}, kinds {len(sc.stats.kinds_seen)}/"
        f"{len(ALL_KINDS)}. Next: hydra loadtest report")
    return 0


def cmd_resolve(zbx: Zabbix) -> int:
    """Sends OK (0) to every test check, so every test problem closes."""
    hosts = {h.name: h for h in plan(CAPS["LOADTEST_HOSTS"])}
    vals = [(n, key(k), 0) for n in zbx.hosts if n in hosts for k in hosts[n].kinds]
    bad = 0
    for i in range(0, len(vals), 1000):
        bad += zbx.push(vals[i:i + 1000])
    say(f"Sent OK to {len(vals) - bad} test checks.")
    return 0


def cmd_clean(zbx: Zabbix) -> int:
    """resolve, wait 60 s so Hydra receives the RESOLVED events, then delete every test host."""
    if not zbx.hosts:
        say("No test hosts in Zabbix — nothing to clean.")
        return 0
    cmd_resolve(zbx)
    say("Waiting 60 s so Hydra sees the problems close …")
    time.sleep(int(os.environ.get("LOADTEST_CLEAN_WAIT", "60")))
    n = zbx.delete_hosts()
    say(f"Deleted {n} test hosts (with their items, triggers and history) from Zabbix.")
    return 0


def main(argv: list[str]) -> int:
    """Entry point: loadtest.py plan|check|setup|run|resolve|clean"""
    cmd = argv[1] if len(argv) > 1 else "plan"
    if cmd == "plan":
        return cmd_plan()
    cmds = {"check": lambda z: 0, "setup": cmd_setup, "run": cmd_run, "resolve": cmd_resolve, "clean": cmd_clean}
    if cmd not in cmds:
        say(f"unknown command: {cmd} (plan, check, setup, run, resolve, clean)")
        return 2
    try:
        return cmds[cmd](connect())
    except Refused as exc:
        say(f"x Load test refused: {exc}")
        say("  That change was not made in Zabbix.")
        return 3
    except RuntimeError as exc:
        say(f"x {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
