# Development roadmap and backlog

Updated 2026-12-08. Status: **done**, **in progress**, **next**, **blocked**, **later**.
A phase starts only when the previous one works and is tested.

## Phase 0: audit and preparation (done 2026-12-08)

- Hardware and environment measured; baseline tests recorded ([CURRENT_STATE_AUDIT.md](CURRENT_STATE_AUDIT.md)).
- Outdated README / status / architecture text corrected.
- Gap analysis, technical debt, commercial and research-verification documents written.
- Research and competitor verification: **not done**; protocol in [RESEARCH_VERIFICATION.md](RESEARCH_VERIFICATION.md).

## Phase 1: diagnostic readiness MVP (in progress)

Goal: demonstrate one genuine blind spot, find the missing evidence, and measure whether an
instrumentation change helps. Runs on the in-process lab because Docker is unavailable.

| # | Item | Status |
|---|---|---|
| 1.1 | Collision measurement from stored blind-diagnosis results (`evaluation/collisions.py`) | **done** |
| 1.2 | Lab *instrumentation profiles*: the same fault logged two ways (e.g. bare `KeyError` vs a named "required environment variable … is not set" error), same seeds | **done** (`config_validation` profile) |
| 1.3 | Paired before/after blind diagnosis + bootstrap CI → verification artifact | **done**: negative result, no accuracy change; collision worse for learned models ([results](../evaluation/results/README.md)) |
| 1.3b | SLM scored on both arms | **done**: no change (49/50 still confused on test_ood) |
| 1.3c | Classical diagnosers retrained on instrumented train data, re-measured | **done**: collision gone on both splits; other categories regress on test_ood (dependency → config shortcut) |
| 1.3d | Find the source of the 1.3c regression | **done**: not the missing line; wording collision ("check failed" also appears in the unseen system's dependency errors) |
| 1.3e | Line wording chosen without test_ood, verified on a new held-out system | **done** on the calibration system (catalog-svc) instead of a new one: TF-IDF regression gone, SVD regression stays (not wording) |
| 1.3f | Find why retrained SVD still regresses on test_ood other categories | **done**: real on 5 seeds; most of it is the refitted TF-IDF/SVD basis, which is also what fixes the target pair (frozen basis: drop -0.030 → -0.012, target gain lost) |
| 1.4 | Diagnostic Coverage report (per category / per service) from one experiment manifest | **done** per category and split (`evaluation/diagnostic_coverage.py`); per service needs service-level labels (later) |
| 1.5 | Coverage + collision pages in the UI, read from artifacts | **done** as a section of `/benchmarks` (exported by `scripts/export_benchmarks.py`) |
| 1.6 | Containerized demo app (gateway, auth, orders, payments, Postgres, worker) + durable experiment state machine | **blocked: Docker** |

## Phase 2: evidence optimisation

| # | Task | Status |
|---|---|---|
| 2.1 | Candidate-evidence registry with measured (not assumed) usefulness | **done** for 9 of 13 artifacts (`failure_lab/probes.py`, `evaluation/evidence_registry.py`); the other 4 need containers (1.6) |
| 2.2 | MED re-fitted on measured evidence, separate optimisation and evaluation data | **done**: higher on every split, but mostly inconclusive with 11 causes; the product keeps the assumed table |
| 2.3 | Greedy and CMI baselines | **done**: greedy beats shipped MED on both unseen systems, at about twice the request cost |
| 2.4 | Information-removing RCSI transformations | **done** (`REMOVALS`, `evaluation/evaluate_removal.py`): gated rules withdraw; TF-IDF / SVD switch cause on the unseen system |
| 2.4b | Same test for FailTrace-SLM, then decide whether the product shows it | next (hours of inference at full size; sample first) |
| 2.5 | Instrumentation recommendations (templates first) | **done** as 3 templates chosen on train (`failure_lab/instrumentation.py`, `evaluation/recommend_instrumentation.py`): they make the blind faults visible, but the peer-drop counter also fires on harmless resets |
| 2.5b | Do the template signals improve diagnosis? Paired before/after as in 1.3 | later |
| 2.6 | Decide whether the product switches to a measured table | later (needs more causes or a containerized lab) |

## Phase 3: verified instrumentation

Reviewable patches for supported cases (Python logging, SQLAlchemy pool events, HTTP client
instrumentation); isolated validation; overhead measurement; verification dashboard and export.

## Phase 4: developer distribution

`failtrace` CLI, GitHub Action (advisory diagnostic check), GitHub App with least-privilege
permissions, onboarding, public read-only demo on sample data.

## Phase 5: research and model

New held-out environments; FailTrace-SLM v0.2 trained only after new evidence exists; semantic
evidence verification evaluated on labelled examples; agent comparison; ablations.

## Phase 6: commercial readiness

httpOnly cookie sessions + CSRF, PostgreSQL by default in production, durable DB-claimed workers
with leases, isolated experiment runner, analytics with opt-out, pilot support.

## Phase 7: later

Failure Atlas, cross-infrastructure learning, agent auditing at scale, enterprise deployment.

## Owner actions that unblock work

1. Install Docker Desktop (WSL 2 backend). Unblocks 1.6 and every containerized experiment.
2. Install the GitHub CLI (`winget install GitHub.cli`) to check CI runs and, later, open PRs.
3. Decide whether to verify licences of LogHub-2.0 / RCAEval / AIOpsLab for real-data validation.
