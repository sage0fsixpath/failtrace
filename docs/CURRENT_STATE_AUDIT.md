# Current state audit

Audited 2026-12-08 at commit `f762bbe`. Every statement below was checked on the development machine
or in the code on that date. "Evaluated" means a stored result file exists in `evaluation/results/`.

## Environment (measured)

| Item | Measured |
|---|---|
| CPU | AMD Ryzen 5 5500, 6 cores / 12 threads |
| RAM | 7.9 GiB total, **0.9 GiB free** at audit time (low headroom is the binding limit) |
| GPU | NVIDIA RTX 3050, **6 GiB VRAM**, driver 610.88, CUDA 12.8 working in `training/.venv` (torch 2.11.0+cu128) |
| Disk | G: 74 GiB free of 103 (project drive) |
| Python | 3.14.6 (backend venv), 3.12.10 (training venv) |
| Node | 24.16.0 |
| git | 2.56.1; repository `github.com/sage0fsixpath/failtrace`, 2 commits |
| Docker | **not installed** (WSL 2 present). Blocks every containerized experiment |
| PostgreSQL | not installed locally; CI tests migrations against PostgreSQL 16 |
| `gh` CLI | not installed, so GitHub Actions results were not checked from here |

## Baseline tests (2026-12-08)

| Suite | Command | Result |
|---|---|---|
| Backend unit + integration | `cd backend; pytest` | **179 passed** (71 s) |
| Backend lint | `ruff check app tests` | clean |
| Research (lab, dataset, metrics, evaluation) | `pytest tests` from the root | **132 passed** (186 s) |
| Frontend types | `npx tsc --noEmit` | clean |
| Frontend lint | `npm run lint` | clean |
| Frontend build | `npm run build` | succeeds, 8 static routes |

Not run anywhere: Playwright end-to-end tests (none exist), dependency scanning, load tests.
No test reads the gitignored processed datasets, so the research CI job can run on a fresh checkout.

## What exists, by status

**Tested** = automated tests exist and pass. **Evaluated** = measured on lab data with a stored
artifact. No component has been validated on real production incidents.

| Component | Code | Tested | Evaluated |
|---|---|---|---|
| Auth (register/login, JWT), workspaces, roles, audit events | `backend/app/auth`, `api/` | yes | – |
| Upload validation, secret redaction, parsing, Drain3 templates, normalisation | `ingestion/`, `redaction/`, `parsers/`, `events/` | yes | parsing exercised by every lab run |
| Untrusted-content detection (prompt injection) | `events/untrusted.py` | yes | `injection_detection_*.json` |
| Evidence selection + deterministic verifier | `evidence/` | yes | via every RCA evaluation |
| Rule-based diagnoser v0.2 | `inference/rule_based.py` | yes | `rca_rule-based-baseline*_1a7f3d…json` |
| Classical baselines (TF-IDF LR, SVD-HGB) | `evaluation/baselines/` | yes | `rca_tfidf-logreg*`, `rca_svd-hgboost*` |
| FailTrace-SLM v0.1 (QLoRA Qwen2.5-Coder-1.5B) + local server | `training/`, `inference_server/`, `inference/slm.py` | backend path yes (fake server); GPU path manual | `rca_slm-ft-v0.1*` |
| Reliability gates + per-workspace risk target | `calibration/` | yes | `calibration_*`, `+gate` result files |
| Causal graph, Failure Map | `causal_graph/` | yes | – (presentation only) |
| DTM replay | `dtm/`, `controller/studies.py` | yes | `dtm_*` |
| RCSI stress test (8 of 10 transformations) | `rcsi/` | yes | `rcsi_*` (rule backend only) |
| MED evidence planner | `med/` | yes | `med_simulated_*` (**simulated, partly circular**) |
| FailTrace-Lab (in-process fault injection, 4 systems) | `failure_lab/` | yes | dataset v0.6.0, 3,320 incidents |
| `/benchmarks` page | `frontend/app/benchmarks`, `scripts/export_benchmarks.py` | build only | numbers copied from artifacts by script |

## Documentation that was out of date (fixed in this pass)

- `README.md` said diagnosis, the model and MED/DTM/RCSI were "not built yet".
- `PROJECT_STATUS.md` environment table said "Python 3.14 only", "git not installed"; resource
  section said "No GPU used yet"; old test counts (123); the optional-module false positive listed
  as open although rule v0.2 fixed it.
- `docs/architecture/ARCHITECTURE.md` said "Status: Phase 1 (foundation)".

## Security weaknesses found

1. **JWT in `sessionStorage`**: readable by any script on the page; an XSS bug would leak it.
2. **In-process background jobs** (`BackgroundTasks`): no worker isolation, lost on restart (they are
   marked failed at start-up, not resumed), no resource limits.
3. **In-process rate limiting**: does not hold across several API instances.
4. **No dependency scanning** in CI.
5. **Fault injection has no isolation boundary**: `failure_lab` runs real failing code in an
   ordinary local Python process. Only offline scripts call it, never the API. Running customer code
   or containers is not supported and must not be added without an isolated runner.
6. Redaction is regex-based and best-effort (documented in ADR-0003).

## Hardware limits that shape the plan

- QLoRA on a 1.5B model at 1024 tokens fits (4.2 GiB VRAM measured); 2048 tokens does not. No 3B+
  training locally.
- SLM inference ≈ 2.5 s/incident batched, ≈ 10 s one at a time; studies that need many inferences
  (SLM stress tests: ~9 per incident) are slow but feasible overnight.
- With ~1 GiB free RAM, running the model server, API, web app and an evaluation at once risks paging.
