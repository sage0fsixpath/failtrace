# ADR-0002: Portable schema; SQLite for local dev and tests, PostgreSQL in production

Date: 2026-11-25 · Status: accepted

## Context
The development machine has no PostgreSQL and no Docker. Production targets Supabase PostgreSQL.

## Decision
Use SQLAlchemy 2.0 generic types (`Uuid`, `JSON`, `DateTime(timezone=True)`) so one schema runs
on both. `DATABASE_URL` selects the engine. Alembic migrations use `render_as_batch` so they
apply to SQLite too. PostgreSQL-only features (e.g. `SKIP LOCKED` job claiming, GIN indexes) are
guarded by dialect checks.

## Consequences
Tests run anywhere with no services. A CI job against real PostgreSQL is still required before
deployment (backlog item 18) because SQLite does not enforce every constraint identically.
