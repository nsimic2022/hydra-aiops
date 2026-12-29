# Memory of earlier cases

[← Modules](../MODULES.md)

## What it does

Engineers rate AI analyses in INCIDENTS from 1 to 5 stars, with a short note. When a new alert comes, the portal
looks for rated analyses of the **same kind of alert** (by name). With the semantic memory, it also looks for
analyses of a **similar meaning** (vectors). It adds them to the AI question:

* **4–5 stars** are added as hints, up to 3: "this was right last time".
* **1–2 stars** are added as warnings, up to 2: "this was wrong, this is what the engineer said".

This makes the AI better over time without training a model. The memory is only a hint; HolmesGPT still checks
the facts.

## Where it lives

| | |
|---|---|
| Code | `config/portal/memory.py` (ratings, choosing cases, the text for the AI, the vector loop), `config/portal/semantic.py` (the embedding client: Ollama `/api/embed` or OpenAI `/v1/embeddings`) |
| Data | `hydra.ai_ratings` (stars, notes, who), `hydra.case_vectors` (meaning of rated cases) |
| Model | the embedding model `EMBED_MODEL` (`nomic-embed-text`) in the local Ollama, or `EMBED_URL` ([llm.md](llm.md)) |

## How it talks to the rest

```
INCIDENTS ★ ─► POST rating ─► portal ─► hydra.ai_ratings (hydra_rating)
semantic-memory loop (10 min) ─► embedding model ─► hydra.case_vectors (hydra_rating)
Keep alert ─► portal: memory_for(event, host, name)
                ├─ same name: rated reports (hydra_ro)
                └─ similar meaning: cosineDistance on case_vectors ≥ AI_MEMORY_MIN_SIMILARITY
              ─► "earlier cases" part of the AI question
```

## Rules

* **Only rated analyses count.** Unrated reports are never used as memory.
* **The last rating wins** (`argMax` by time). A changed rating replaces the old vector.
* **Without an embedding model**, the memory falls back to the alert name only, says so in Settings, and never
  fails the analysis.
* **Text is escaped.** The name match uses a regular expression that is escaped for ClickHouse, and typed text goes
  in only as parameters.

## Configuration

`AI_MEMORY` (`on` / `off`), `AI_MEMORY_SEMANTIC`, `AI_MEMORY_MIN_SIMILARITY` (0.72), `EMBED_MODEL`, `EMBED_URL`
([CONFIGURATION.md](../CONFIGURATION.md)).

## Maintenance

| Task | How |
|---|---|
| The AI does not use earlier cases | TROUBLESHOOTING 59: are there ratings of 4–5 or 1–2? is the embedding model loaded? |
| Stars are not saved | TROUBLESHOOTING 36 (`hydra_rating` account) |
| Tune | lower `AI_MEMORY_MIN_SIMILARITY` = more cases, more noise; validate it on real ratings |
| Backup | `ai_ratings` is in `hydra backup` (local ClickHouse); vectors are rebuilt from the ratings |

## Tests

* **logic:** where vectors come from; the `nomic` prefixes; Ollama and OpenAI answers; a missing model gives a
  reason, not a crash; the conclusion is one short line; the escaped regex; same name first, then meaning, with
  limits; memory off.
* **integration:** memory and semantic memory end to end on a real ClickHouse.
