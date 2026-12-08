# FailTrace

**Find the root cause. Prove the evidence. Challenge the diagnosis.**

FailTrace is open-source diagnostic intelligence infrastructure: it investigates software failures
from their evidence and measures whether failures *can* be told apart with the evidence you collect
([vision](docs/PRODUCT_VISION.md)).

> **Status: research prototype, lab-validated only.** Working and tested:
>
> - ingestion, redaction and parsing;
> - evidence-grounded diagnosis: rule baseline, classical baselines, and FailTrace-SLM (a fine-tuned 1.5B open-weight model), each with a reliability gate;
> - causal graph and Failure Map;
> - replay (DTM), stress test (RCSI) and evidence planning (MED);
> - a collision report.
>
> Every result is on synthetic FailTrace-Lab incidents. Nothing has been validated on real
> production systems. See [PROJECT_STATUS.md](PROJECT_STATUS.md),
> [docs/CURRENT_STATE_AUDIT.md](docs/CURRENT_STATE_AUDIT.md) and the
> [roadmap](docs/DEVELOPMENT_ROADMAP.md).

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI service: ingestion, diagnosis pipeline, verifier, gates, MED / DTM / RCSI, Failure Map |
| `frontend/` | Next.js investigation workspace and `/benchmarks` |
| `failure_lab/` | In-process fault injection that produces labelled incidents |
| `datasets/` | Dataset tooling, fine-tuning files, samples (processed data is not committed) |
| `training/` | QLoRA fine-tuning, generation, gate calibration |
| `inference_server/` | Local FailTrace-SLM server (127.0.0.1 only) |
| `evaluation/` | Metrics, baselines, evaluation scripts and stored results |
| `docs/` | Vision, audit, roadmap, architecture, ADRs |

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
- Core inference uses a locally fine-tuned open-weight model, never a proprietary LLM API.

To diagnose with FailTrace-SLM instead of the rule baseline, start the model server
(needs the training environment and an NVIDIA GPU) and set `FAILTRACE_INFERENCE_BACKEND=hf_local`:

```bash
training/.venv/Scripts/python inference_server/server.py --adapter training/checkpoints/failtrace-slm-v0.1/best
```

## Documentation

- [Product vision](docs/PRODUCT_VISION.md) · [Current state audit](docs/CURRENT_STATE_AUDIT.md) ·
  [Gap analysis](docs/GAP_ANALYSIS.md) · [Roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Technical debt](docs/TECHNICAL_DEBT.md) · [Commercial strategy](docs/COMMERCIAL_STRATEGY.md) ·
  [Research verification](docs/RESEARCH_VERIFICATION.md)
- [Architecture plan](docs/architecture/ARCHITECTURE.md) · [Project status](PROJECT_STATUS.md) ·
  [Evaluation results](evaluation/results/README.md)

## License

Apache License 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). FailTrace-SLM is a LoRA adapter for Qwen2.5-Coder-1.5B-Instruct (Apache-2.0); the base model weights are not included.
