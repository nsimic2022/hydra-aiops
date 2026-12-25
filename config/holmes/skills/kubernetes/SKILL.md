---
name: kubernetes
description: "Kubernetes alerts: pod CrashLoopBackOff, pending pods, node NotReady, deployment not available, OOMKilled containers, PVC problems, high pod restarts. Uses the read-only Kubernetes tools (when configured), Zabbix and logs."
---

# Kubernetes (Hydra AIOps)

## 1. Goal
- **Primary objective:** for a Kubernetes alert, find which workload or node is affected, the reason Kubernetes reports, and the safe next checks.
- **Scope:** Kubernetes clusters monitored by Zabbix and, when configured, read-only Kubernetes tools (ClusterRole `view`, no secrets).
- **Agent mandate:** follow the workflow steps **in order**, Step 0 first, and answer every
  checklist point before the conclusion. Use only the read-only tools: Zabbix (`zabbix_request`,
  `*.get` methods), NetBox (`netbox_request`, GET), ClickHouse (`hydra-clickhouse`, SELECT).
  Never change anything and never propose an automatic change — the engineer decides and acts.
  If a source is not available or returns nothing, say so; never invent names, values or times.
- **Expected outcome:** the most likely root cause (or ranked candidates), the scope of impact,
  the evidence (times in UTC, values, log lines), the safe next checks, whether to escalate and
  to whom, and the Verdict line.

## Input
The question gives: alert name, host (Zabbix name), IP, severity, start time (UTC), Zabbix event ID
and trigger ID; often also an **Inventory** section (where the host lives) and **Skills for this
alert** (rules from the skill editor). Use them before calling tools.

## Checklist — answer every point before the conclusion
1. Pod, deployment, node or storage (PVC)?
2. What reason does Kubernetes give (events, last state, exit code)?
3. One pod, one node, or cluster-wide?
4. A rollout, config change or node change at that time?

## 2. Workflow
### Step 0 — Planned work (always first)
- **Action:** `host.get` for the host with `output: ["host","maintenance_status","maintenance_type","maintenanceid"]`;
  if `maintenance_status` is 1, `maintenance.get` (`maintenanceids`) for its name and time window.
- **Interpretation:** IF the host is in maintenance → say so in the first line of the summary (the
  alert is probably expected) and keep the rest short. ELSE continue with Step 1.

### Step 1 — Kubernetes (read-only tools; if not configured, say so and use Zabbix only)
- **Action:** list the pods of the namespace with status and restarts; describe the failing pod (events, last state,
  exit code, reason); events of the namespace for the last 30 min; node conditions for the node it runs on.
- **Interpretation:** IF `CrashLoopBackOff` with exit code 1/2 → application error (read its previous logs). IF
  `OOMKilled` (exit 137) → memory limit too low or a leak. IF `Pending` with `Insufficient cpu/memory` → capacity;
  with `unbound PersistentVolumeClaim` → storage. IF `ImagePullBackOff` → registry/image tag/credentials.
  IF node `NotReady`/`DiskPressure`/`MemoryPressure` → node problem.

### Step 2 — Zabbix and logs
- **Action:** `problem.get` for the cluster/node hosts; node items (CPU, memory, disk); `hydra.logs` for the nodes
  (`kubelet`, `containerd`, `eviction`, `NodeNotReady`).
- **Interpretation:** IF several pods on one node fail and the node alerts → node level (`linux_server`). IF a
  rollout started just before → the new version.

### Step 3 — History (last 30 days)
- **Action:** `hydra-clickhouse`:
  `SELECT created_at, alert_name, substring(ai_analysis, 1, 600) FROM hydra.ai_reports WHERE host = '<host>' AND created_at > now() - INTERVAL 30 DAY ORDER BY created_at DESC LIMIT 5`
  and the repeats: `SELECT count() FROM hydra.alert_events WHERE host = '<host>' AND alert_name = '<alert>' AND status = 'firing' AND event_time > now() - INTERVAL 30 DAY`.
- **Interpretation:** IF the same alert fired 3+ times in 30 days → a **recurring** problem (hardware,
  capacity or a wrong threshold), say so. IF an earlier analysis found a cause → check whether it applies again.

## 3. Synthesize Findings
- **Data correlation:** match pod events and exit codes with the rollout time and node conditions.

| Signal | Likely cause |
|---|---|
| `CrashLoopBackOff`, exit 1/2 | application error on start (config, dependency, bug) |
| `OOMKilled`, exit 137 | memory limit too low or memory leak |
| `Pending`, `Insufficient cpu/memory` | no capacity on nodes / requests too high |
| `Pending`, PVC unbound | storage class / provisioner / quota |
| `ImagePullBackOff` | image tag missing, registry unreachable, pull secret |
| node `NotReady`, kubelet errors | node down, network, kubelet/containerd |
| evictions, `DiskPressure` | node disk full (images, logs) |
| readiness probe failing, pod Running | application slow/unhealthy; dependency down |

- **Prioritization:** node NotReady and deployments with 0 available first, then CrashLoop/OOM of production workloads, then pending/capacity.
- **Evidence required:** the Kubernetes reason/exit code/event text and its time; for nodes, the condition and node metrics.
- **Confidence:**
  - **High** — two independent sources agree in time (e.g. Zabbix values + log lines) and match one row of the table.
  - **Medium** — one clear pattern, but the second source or the other end is missing.
  - **Low** — only the alert itself; no logs, no history, no topology. Say what data would decide it.
- **Example summary:** deployment `billing` 0/3 available since 13:20; pods `OOMKilled` (exit 137) after the 13:18 rollout of v2.4; limit 512Mi unchanged → new version needs more memory or leaks.

## 4. Recommended Remediation (the engineer acts manually)
- **Immediate actions:**
  - Read-only: `kubectl get pods -n <ns> -o wide`, `kubectl describe pod <pod> -n <ns>`, `kubectl logs <pod> -n <ns> --previous`, `kubectl get events -n <ns> --sort-by=.lastTimestamp`, `kubectl describe node <node>`.
- **Permanent solution:**
  - Roll back or fix the release; set realistic requests/limits.
  - Add node capacity; fix storage class/quota; registry credentials.
- **Verification:**
  - Deployment fully available, restarts flat for 30 min, no new warning events.
- **Escalation:**
  - Cluster-wide or control-plane problems → platform team at once; application errors → application owner.
- **Post-remediation monitoring:**
  - Restarts and memory of the workload for 24 h after the fix.
- **References:** Kubernetes documentation: debugging pods, node conditions.

## What you never do
- Never run, schedule or propose an automatic change (restart, failover, config change, kill, delete).
- Never invent hosts, ports, values or times — if a tool did not return it, write "not found".
- Never hide missing data: list the sources that were unavailable.
- Never give a cause without evidence; a guess is "possible", and then the Verdict is non-conclusive.
- Never propose deleting pods, scaling or rolling back yourself — the engineer decides.

## Answer
Follow the answer format of the question (summary, evidence, scope, next safe checks) and end with
the Verdict line: `Verdict: conclusive` only when the cause is supported by the evidence above,
otherwise `Verdict: non-conclusive`.
