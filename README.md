# FailTrace

**Find the root cause. Prove the evidence. Challenge the diagnosis.**

FailTrace is an open-source software incident investigation platform. It turns logs, stack traces
and configuration into structured, evidence-grounded root cause investigations. FailTrace-ARX
(Adaptive and Robust Explainable Root Cause Investigation) is its research framework.

> **Status: early development.** Secure ingestion, redaction, parsing, workspaces and the evidence
> workspace UI work. Diagnosis, the fine-tuned model and the research modules (MED, DTM, RCSI) are
> not built yet. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for verified results and blockers.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI service: ingestion, redaction, parsing, API, (later) controller and research modules |
| `frontend/` | Next.js investigation workspace |
| `docs/architecture/` | Architecture plan, backlog, ADRs |
| `datasets/samples/` | Small redistributable sample incidents |
| `training/`, `evaluation/`, `failure_lab/`, `inference_server/` | Reserved for later phases |

## Run locally (Windows, macOS, Linux)

Backend (Python ≥ 3.11):

```bash
cd backend
python -m venv .venv
.venv/Scripts/activate        # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head          # creates ./failtrace.db (SQLite) by default
uvicorn app.main:app --reload --port 8000
pytest
```

Frontend (Node ≥ 20):

```bash
cd frontend
npm install
npm run dev                   # http://localhost:3000, expects the API at http://localhost:8000
```

Configuration lives in environment variables. See [.env.example](.env.example). For PostgreSQL,
set `FAILTRACE_DATABASE_URL=postgresql+psycopg://…` and install `pip install -e ".[postgres]"`.

## Security model (current)

- Uploaded evidence is data. It is never executed or treated as instructions.
- Secrets are redacted before storage, and line numbers are preserved. Raw uploads aren't kept.
  Redaction is best-effort ([ADR-0003](docs/architecture/adr/0003-redact-before-persist.md)).
- Every incident is scoped to a workspace. Non-members get 404s.
- Core inference will use a locally fine-tuned open-weight model, never a proprietary LLM API.

## Documentation

- [Architecture plan and backlog](docs/architecture/ARCHITECTURE.md)
- [Project status](PROJECT_STATUS.md)

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). FailTrace-SLM is a LoRA adapter for Qwen2.5-Coder-1.5B-Instruct (Apache-2.0); the base model weights are not included.
