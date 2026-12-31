# Memory of earlier cases

[← Modules](../MODULES.md)

## What it does

Everything Hydra receives is stored in ClickHouse: every Zabbix state change (`hydra.alert_events`) and every AI
analysis (`hydra.ai_reports`). Before each new analysis the portal looks there — **no rating is needed** — and adds
two parts to the AI question (in the full and in the light mode):

1. **History of the host** (`config/portal/host_history.py`), facts from Hydra's records:
   * the same kind of alert on this host in the last `HOST_HISTORY_HOURS` (24): how many times, the last one,
     whether it **flaps** (3 or more within an hour);
   * the newest earlier analysis of it on this host and its conclusion (rated or not);
   * other alerts on this host in those hours (full mode);
   * other hosts that got alerts **within 5 minutes** (a switch, a rack, a site: a shared cause upstream).

   The AI is asked to say whether it is a repeat, flapping or part of a wider problem, and Hydra adds one line of
   these facts to the report itself (`_Hydra history: repeat — 4th time in 24 h on this host, flapping; …_`).
2. **Earlier similar cases** (`config/portal/memory.py`, full mode): earlier analyses of the same kind of alert
   (by name, same host first) and, with the semantic memory, of a **similar meaning** on any host. **Every
   analysis** becomes a vector a few minutes after it is saved (`hydra.case_vectors`), rated or not. A rating only
   says how far to trust a case:
   * **4–5 stars**: hints, up to 3 — "this was right last time";
   * **1–2 stars**: warnings, up to 2 — "this was wrong, this is what the engineer said";
   * **not rated**: up to 2, as "an earlier AI conclusion, not confirmed".

This makes the AI better over time without training a model, and without waiting for people to rate. Ratings and
notes still help most: they tell right from wrong. The memory is only a hint; HolmesGPT still checks the facts.
`hydra ai report` shows per analysis what Hydra **RECOGNIZED**.

## Where it lives

| | |
|---|---|
| Code | `config/portal/host_history.py` (the host's history: repeats, flapping, earlier conclusion, other hosts at the same time), `config/portal/memory.py` (ratings, choosing cases, the text for the AI, the vector loop), `config/portal/semantic.py` (the embedding client: Ollama `/api/embed` or OpenAI `/v1/embeddings`) |
| Data | `hydra.ai_ratings` (stars, notes, who), `hydra.case_vectors` (meaning of every analysis), read: `hydra.alert_events`, `hydra.ai_reports` |
| Model | the embedding model `EMBED_MODEL` (`nomic-embed-text`) in the local Ollama, or `EMBED_URL` ([llm.md](llm.md)) |

## How it talks to the rest

```
INCIDENTS ★ ─► POST rating ─► portal ─► hydra.ai_ratings (hydra_rating)
semantic-memory loop (2 min, every new analysis) ─► embedding model ─► hydra.case_vectors (hydra_rating)
Zabbix alert ─► intake ─► portal: host_history.facts(event, host, name) (hydra_ro: alert_events, ai_reports)
              ─► portal: memory_for(event, host, name)
                ├─ same name: earlier reports, rated or not (hydra_ro)
                └─ similar meaning: cosineDistance on case_vectors ≥ AI_MEMORY_MIN_SIMILARITY
              ─► "earlier cases" part of the AI question
```

## Rules

* **Test and real never mix:** a load test host (`lt-*`) gets only test cases and test neighbours; a real alert
  never gets a test case, even before `hydra loadtest clean`.
* **Every analysis counts**; ratings weigh it. Reports that are not analyses (load test "AI skipped", "closed in Zabbix
  first") are never used.
* **The last rating wins** (`argMax` by time). A changed rating replaces the old vector.
* **Without an embedding model**, the memory falls back to the alert name only, says so in Settings, and never
  fails the analysis.
* **Text is escaped.** The name match uses a regular expression that is escaped for ClickHouse, and typed text goes
  in only as parameters.

## Configuration

`HOST_HISTORY` (`on` / `off`), `HOST_HISTORY_HOURS` (24), `AI_MEMORY` (`on` / `off`), `AI_MEMORY_SEMANTIC`, `AI_MEMORY_MIN_SIMILARITY` (0.72), `EMBED_MODEL`, `EMBED_URL`
([CONFIGURATION.md](../CONFIGURATION.md)).

## Maintenance

| Task | How |
|---|---|
| The AI does not use earlier cases | TROUBLESHOOTING 59: is there an earlier analysis of that kind? is the embedding model loaded? |
| What did Hydra recognize? | `hydra ai report` (RECOGNIZED lines, and the count in the summary) |
| Stars are not saved | TROUBLESHOOTING 36 (`hydra_rating` account) |
| Tune | lower `AI_MEMORY_MIN_SIMILARITY` = more cases, more noise; validate it on real ratings |
| Backup | `ai_ratings` and `case_vectors` are in `hydra backup` (local ClickHouse) |

## Tests

* **logic:** where vectors come from; the `nomic` prefixes; Ollama and OpenAI answers; a missing model gives a
  reason, not a crash; the conclusion is one short line; the escaped regex; same name first, then meaning, with
  limits; memory off.
* **integration:** memory and semantic memory end to end on a real ClickHouse.
