# ADR-0001: Modular monolith, DB-backed jobs, separate inference

Date: 2026-11-25 · Status: accepted

## Context
The MVP must be cheap to host (Render + Supabase + Vercel), resumable and cancellable, and the
research modules (MED, DTM, RCSI) must be testable in isolation.

## Decision
- One FastAPI service containing all domain packages; research modules depend only on
  `app.schemas` data types.
- Background investigations are persisted rows driven by an explicit state machine and claimed
  by a DB-polling worker. No Redis/Celery until measured load justifies it.
- Model inference runs behind a `DiagnosticModel` protocol and is hosted separately, because a
  1.5B model will not fit on a small Render instance alongside the API.

## Consequences
Simple deployment and local development; job throughput is bounded by DB polling, which is
acceptable for the expected load. Revisit if queue depth regularly exceeds worker capacity.
