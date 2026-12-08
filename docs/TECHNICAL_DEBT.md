# Technical debt

Ranked by how much it blocks the product. Each item names where it lives.

| # | Debt | Where | Why it matters | Fix (phase) |
|---|---|---|---|---|
| 1 | Background jobs run in-process (`BackgroundTasks`), are not resumed after a restart, and have no resource limits | `api/investigations.py`, `main.py` lifespan | Experiments need durable, cancellable, budgeted jobs | DB-claimed worker with leases (6; earlier if experiments need it) |
| 2 | JWT readable by JavaScript (`sessionStorage`) | `frontend/lib/auth-store.ts` | XSS would leak sessions | httpOnly cookie + CSRF (6) |
| 3 | MED observation model is assumed (90% hit / 10% false alarm) and its simulation is partly circular | `backend/app/med/planner.py`, `evaluation/evaluate_med.py` | Numbers can't support claims about real evidence | Measured evidence (2) |
| 4 | Semantic evidence verification not performed (`semantic_check = "not_performed"`) | `schemas/diagnosis.py`, `evidence/verifier.py` | A valid citation is not a supported claim | Rules + NLI baseline, evaluated on labelled data (5) |
| 5 | Lab is in-process, single log file per incident, 4 systems; categories `db_auth_failure`, `upstream_unavailable`, `failed_health_check`, `application_startup_failure` not simulated | `failure_lab/` | Coverage claims are limited to what the lab simulates | Containerized lab (1.6, needs Docker) |
| 6 | Rate limiter is in-process | `core/rate_limit.py` | Doesn't hold across instances | Shared store when >1 instance (6) |
| 7 | Category labels duplicated in frontend and backend | `diagnosis-panel.tsx`, `schemas/diagnosis.py` | Drift | Generate from OpenAPI (4) |
| 8 | Template IDs depend on Drain3 state per upload | `parsers/templates.py` | Not stable across differently ordered uploads | Persist templates per workspace (2) |
| 9 | Rule baseline v0.2 gate fitted after seeing a test result; 25% of its answers on `test` are wrong | `calibration/params/` | Its gated test numbers aren't a clean estimate | Re-evaluate on the next new held-out environment (5) |
| 10 | No dependency scanning, no Playwright tests | CI | Supply chain and UI regressions unchecked | Add `pip-audit`/`npm audit` and a smoke e2e (4) |
| 11 | No `/benchmarks` regeneration in CI | `scripts/export_benchmarks.py` | Page can go stale | Run export in CI (4) |
