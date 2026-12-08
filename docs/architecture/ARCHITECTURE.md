# FailTrace-ARX Architecture Plan

Status: written in Phase 1 and kept as the base plan; current state is in `docs/CURRENT_STATE_AUDIT.md`
and the order of work in `docs/DEVELOPMENT_ROADMAP.md`. This document is the working architecture plan; decisions with
lasting consequences are recorded as ADRs in [`adr/`](adr/).

## 1. Shape of the system

A **modular monolith** (FastAPI) with a separately hosted **inference service**. No Kubernetes,
Kafka or Redis in the MVP (see [ADR-0001](adr/0001-modular-monolith.md)).

```mermaid
flowchart TD
    U[Evidence upload / paste] --> ING[ingestion: validate, decode, size-limit]
    ING --> RED[redaction: secrets removed, line numbers preserved]
    RED --> PAR[parsers: JSON / regex / Drain3 templates / multiline traces]
    PAR --> EVT[events: normalise, stable IDs, dedup with counts]
    EVT --> SEL[evidence: bounded selection + evidence index]
    SEL --> INF[inference: FailTrace-SLM behind a common interface]
    INF --> VER[evidence verifier: IDs, lines, time order, support]
    VER --> CTRL{controller state machine}
    CTRL -->|ambiguous| MED[MED: info-gain / cost evidence planner]
    MED -->|new evidence| ING
    CTRL -->|on demand| DTM[DTM: availability-time replay]
    CTRL -->|on demand| RCSI[RCSI: validated perturbations]
    CTRL --> GRAPH[causal graph: NetworkX]
    GRAPH --> REM[remediation: allowlisted templates]
    REM --> REP[report]
```

### Backend packages (`backend/app/`)

| Package | Responsibility | Phase |
|---|---|---|
| `core` | settings, logging, errors, request IDs | 1 |
| `database` | SQLAlchemy models, session, Alembic | 1 |
| `auth` | password hashing, JWT, workspace authorisation | 1 |
| `api` | versioned REST routers (`/api/v1`) | 1+ |
| `ingestion` | file validation, filename safety, encoding detection | 2 (started in 1) |
| `redaction` | secret detection and line-preserving redaction | 2 (started in 1) |
| `parsers` | timestamp, line, JSON, stack-trace, Drain3 parsing | 2 (started in 1) |
| `events` | normalisation, stable IDs, dedup, correlation | 2 |
| `evidence` | bounded selection, evidence index, verifier | 2 / 5 |
| `inference` | `DiagnosticModel` protocol: HF GPU, llama.cpp CPU, remote | 5 |
| `controller` | explicit investigation state machine, budgets | 9 |
| `med` / `dtm` / `rcsi` | the three research modules (independently testable) | 6 / 7 / 8 |
| `calibration` | ECE, Brier, risk-coverage, split conformal | 9 |
| `causal_graph` | graph construction, JSON/GraphML export | 5 |
| `remediation` | allowlisted templates only | 5 / 10 |
| `reports`, `workers` | report export, persistent background jobs | 5 / 9 |

Research modules depend only on **pure data types** (`schemas`), never on the database or
HTTP layers, so they are unit-testable and reusable from `evaluation/`.

### Persistent jobs without Redis

Investigations run as rows in `investigations` with a `state` column driven by the controller
state machine. A DB-polling worker (`workers/`) claims jobs with `SELECT … FOR UPDATE SKIP
LOCKED` on PostgreSQL (row-level claim token on SQLite for local dev). This gives resumable,
cancellable jobs without extra infrastructure. Progress is streamed over SSE from the same rows.

## 2. Data model

UUID primary keys, `created_at`/`updated_at` on every table, every user-owned row carries
`workspace_id` (directly or through its incident) so authorisation is one join away.
Deletion policy: deleting an incident cascades to its files, events, investigations and all
derived artefacts; audit events are retained with `ON DELETE SET NULL`.

Implemented in Phase 1 (`backend/app/database/models.py`):

users · workspaces · workspace_members · incidents · uploaded_files · log_events ·
investigations · root_cause_hypotheses · evidence_references · evidence_requests ·
diagnostic_budgets · replay_checkpoints · hypothesis_revisions · perturbation_trials ·
stability_evaluations · causal_nodes · causal_edges · remediation_recommendations ·
verification_runs · reports · model_versions · evaluation_runs · audit_events · user_feedback

`evidence acquisition sessions` are modelled as the ordered `evidence_requests` of one
investigation plus its `diagnostic_budgets` row, instead of a separate table (simpler, same
information).

Portability: models use SQLAlchemy's generic `Uuid` and `JSON` types so the same schema runs on
PostgreSQL (production, Supabase) and SQLite (local dev and tests on this machine, which has no
PostgreSQL or Docker installed).

## 3. Security boundaries

- Uploaded evidence is **data**. It is never executed and never concatenated into model
  instructions without delimiting; the prompt template states that evidence may contain
  adversarial text.
- Redaction happens **before** anything is persisted. Raw bytes are discarded after redaction
  unless the workspace explicitly opts in (`store_raw=false` by default).
- Filenames are reduced to a safe basename; storage paths are server-generated UUIDs, so path
  traversal is impossible by construction.
- FailTrace-Lab never runs on the public API host and never receives the Docker socket.

## 4. Inference plan

One `DiagnosticModel` protocol, three backends: local GPU (Transformers + PEFT adapter), local
CPU (llama.cpp, Q4 GGUF), remote authenticated endpoint. A deterministic **rule-based baseline**
implements the same protocol; it is a real baseline for FailTrace-Bench and the fallback when
no model is reachable. It is always labelled as such in the UI, never presented as the SLM.

## 5. Hardware reality and training plan

Measured on 2026-11-25 (see `PROJECT_STATUS.md`): RTX 3050 **6 GB**, 7.9 GB RAM, Ryzen 5 5500.
The specification assumed an RTX 4060 8 GB / 16 GB RAM. Consequences:

- **Measured 2026-11-26** (`training/measure_memory.py`, results in
  `training/results/memory_qwen2.5-coder-1.5b_qlora.json`). Setup: Qwen2.5-Coder-1.5B-Instruct
  QLoRA, NF4 4-bit, LoRA rank 16 on all projections (18.5M trainable parameters), batch 1, gradient
  checkpointing, paged 8-bit AdamW.

  | Sequence length | Peak GPU reserved | Time per step |
  |---|---|---|
  | 512 | 3.0 GiB | 1.2 s |
  | 1024 | 4.2 GiB | 2.4 s |
  | 2048 | 6.06 GiB, the whole card | 8.8 s |

  At 2048, system RAM headroom also fell to 0.01 GiB. **Planned training length: 1024.** 2048 is
  not safe on this machine.

  Inference is 6 tokens/s: 4-bit with unmerged LoRA, a 1500-token prompt and 256 new tokens.
  Original plan, kept for reference: 4-bit, seq 1024–2048, rank 8–16, batch 1, grad-accum 8,
  gradient checkpointing, paged 8-bit AdamW; expected to fit in 6 GB VRAM, but 7.9 GB system
  RAM is the tighter limit during model loading and dataset tokenisation. Streaming datasets and
  `low_cpu_mem_usage=True` are required. To be confirmed by an actual run.
- The 3B variant is **not** planned for local training on this machine.
- Training needs its own Python 3.11/3.12 environment (PyTorch/bitsandbytes wheels); the
  installed interpreter is 3.14.

## 6. Acceptance criteria for Phase 1

1. Repository skeleton matching the spec exists, large artefacts ignored.
2. Backend installs from `pyproject.toml` and starts.
3. Full schema defined; Alembic migration generated from it.
4. Register/login, workspace creation, workspace-scoped incident CRUD and file upload work.
5. Upload pipeline validates, redacts and parses into normalised events with source line refs.
6. Unit + integration tests pass, including cross-workspace isolation and secret non-persistence.
7. `PROJECT_STATUS.md` reports actual results only.

## 7. Prioritised backlog

| # | Item | Phase | Depends on |
|---|---|---|---|
| 1 | Backend foundation: config, schema, auth, incidents, uploads | 1 | – |
| 2 | Redaction + parsing + normalisation + Drain3 templates | 2 | 1 |
| 3 | Frontend shell: routes, theme, API client, auth pages | 1 | 1 |
| 4 | Evidence selection engine + evidence index | 2 | 2 |
| 5 | Rule-based baseline diagnoser + structured output schema + verifier | 2/5 | 4 |
| 6 | Investigation workspace UI (3-panel, citations → source lines) | 5 | 3, 5 |
| 7 | FailTrace-Lab scenarios (Docker; needs Docker install) | 3 | – |
| 8 | Dataset pipeline, schema validation, family-grouped splits | 3 | 7 |
| 9 | Training env (Py 3.11 + CUDA PyTorch), base-model eval, QLoRA run | 4 | 8 |
| 10 | Inference interface + llama.cpp CPU backend + CPU benchmark | 4/5 | 9 |
| 11 | Causal graph + React Flow view | 5 | 5 |
| 12 | MED: candidate generator, observation model, EIG/cost, stopping | 6 | 5 |
| 13 | DTM: availability index, prefix replay, TRD metrics, isolation tests | 7 | 5 |
| 14 | RCSI: transformation registry, invariance validator, stability metrics | 8 | 5 |
| 15 | Controller state machine, budgets, worker, SSE | 9 | 12–14 |
| 16 | Calibration + selective prediction | 9 | 9 |
| 17 | FailTrace-Bench runners, baselines, ablations | 11 | all |
| 18 | CI workflows, Playwright e2e, deployment (Vercel/Render/Supabase) | 12 | 6 |
| 19 | Related-work review and novelty matrix | 1/11 | – |
| 20 | SDK, CLI, integrations | 13 | 15 |
