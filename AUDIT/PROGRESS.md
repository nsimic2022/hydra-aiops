# Audit progress

Last update: 2026-12-31.

## Done

| Step | Result |
|---|---|
| 1. Read-only analysis | done: code, compose, scripts, UI and tests; four parallel reviews, highs cross-checked |
| 2. Inventory | [01_PROJECT_INVENTORY.md](01_PROJECT_INVENTORY.md) |
| 3–4. Problems, security and architecture | [02_ARCHITECTURE.md](02_ARCHITECTURE.md), [03_SECURITY.md](03_SECURITY.md), [03b_SECURITY_FINDINGS_DETAIL.md](03b_SECURITY_FINDINGS_DETAIL.md) |
| 5. Fix plan | in 03_SECURITY.md ("Plan" column) |
| 7–8. Safe fixes, each tested | P3-16, P5-06, P5-07, P3-02, P4-11, docs (A-04, A-05, A-07, A-08, A-09) |
| 6–8. Approved fixes | P5-05 (intake keeps the job until done) — fixed and tested; P4-07/P4-08 with an SSH signing key — approved, next |
| 9. Regression | every `tests/run.sh` level, integration + golden, compose config, shellcheck: PASS |
| 11. Report | [FINAL_REPORT.md](FINAL_REPORT.md) |

## Waiting for approval (step 6)

- **P1-04 / P2-01:** Traefik adds a proxy secret header (Docker secret) and the portal refuses requests without
  it; a separate Traefik ↔ portal network. Same idea for NetBox and Superset.
- **P1-08:** Traefik mounts only the server certificate and key; the CA key moves out of the Hydra tree;
  `nameConstraints` for new CAs.
- **P4-07 / P4-08:** signed commits/tags checked before `hydra paste` and `hydra update` (who holds the key?).
- **P4-13:** backups and standby copies encrypted with `age` to a recovery key kept off the server.

## Blocked here (needs a test installation)

- A test VM with Docker and a test Zabbix: restart drills, Zabbix scenarios (ACK, recovery, severity change,
  Zabbix down), `hydra selftest`, `hydra status`, `hydra diag`, `hydra test links`, installer runs (clean, repeated,
  interrupted, offline).
- A second machine: restore and standby promote; measure RPO and RTO.
- A model server (GPU or CPU): AI timeouts, overload, parallel analyses; the 10 → 1000-host load test.
- Live checks: the CSP header on the wire, the container reachability matrix, the real token rights.

## Next step

P4-07/P4-08: check an SSH signature (pinned allowed-signers key) before `hydra paste` and `hydra update` run new
code. Then ask again for P1-04/P2-01, P1-08 and P4-13.
