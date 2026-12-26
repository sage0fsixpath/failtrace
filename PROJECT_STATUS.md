# FailTrace — Project Status

Last updated: 2026-12-08 · Current phase: **Phase 1 of the diagnostic-readiness roadmap** (`docs/DEVELOPMENT_ROADMAP.md`)

**2026-12-08, Phase 0 done:**
- Audit recorded in `docs/CURRENT_STATE_AUDIT.md`. Baseline: backend 179 passed, research 132 passed, frontend typecheck, lint and build clean.
- Gap analysis, technical debt, commercial and research-verification documents added under `docs/`.
- First Phase 1 slice: `evaluation/collisions.py`.
  - Missing environment variable vs invalid configuration is confused by 3 independent diagnosers on both test splits.
  - That makes it the first instrumentation target.
- Docker is still the main blocker.

Everything below was actually run on the development machine unless marked *not run*.

## 2026-11-27 summary

- **FailTrace-SLM in the product.**
  - `inference_server/server.py` serves the fine-tuned model on 127.0.0.1:8765, from the training
    environment.
  - The backend's `hf_local` backend (`app/inference/slm.py`) calls it.
  - Model investigations run in the background (HTTP 202), and the UI polls and shows progress.
  - An investigation interrupted by an API restart is marked failed at start-up.
  - The model only chooses categories and cites ids. Explanations, remediation and verification steps
    are fixed templates from `rules.py`.
  - Checked end to end against the real model: sample log → `db_pool_exhaustion` with two verified
    citations in about 9–14 s.
- **Reliability gate for the SLM** (`training/calibrate_slm.py`, `reliability-failtrace-slm.json`).
  - The server now returns the model's probability for each category it writes; it is used as the
    hypothesis score.
  - Fitted on the calibration system (79% of SLM answers correct). Evidence features + log-odds of
    that probability won (cross-fitted AURC 0.031, against 0.043 for evidence features alone).
  - At the 10% target: 56% coverage at 9.9% risk on the calibration system. Test results are in
    `evaluation/results/README.md`.
- **DTM, RCSI and MED** (ADR-0008).
  - Pure modules `app/dtm`, `app/rcsi` and `app/med`, built on a shared `controller/pipeline.py`.
  - API: `POST/GET /incidents/{id}/replay`, `POST/GET /incidents/{id}/stress[?extended=true]`,
    `GET /incidents/{id}/evidence-plan`, `POST/PATCH /incidents/{id}/evidence-requests`.
  - UI: Replay and Stress test tabs, and an "Evidence to collect" panel that can upload a requested
    artifact into the same incident.
  - Offline evaluations: `evaluation/evaluate_dtm.py`, `evaluate_rcsi.py` and `evaluate_med.py`
    (simulated, partly circular; see its docstring).
- **Rule baseline v0.2.**
  - Errors the application reports as handled ("optional", "fallback", "using defaults",
    "ignoring", "skipping") no longer support a cause.
  - Validation: healthy abstention 0.73 → 1.00, incomplete abstention 0.79 → 0.95, accuracy of
    answers 0.65 → 0.77.
  - Unseen system: 100% of its answers correct, at 36% coverage.
  - Its gate couldn't be fitted on the calibration system (0 errors in 256 answers), so it was fitted
    on validation + calibration, a choice made **after** seeing the pass-through gate's test result.
  - On `test` (seen systems) 25% of its answers are wrong, above the 10% target. The gate doesn't catch
    these errors because validation and the calibration system don't show them at that rate.
- **`/benchmarks` page.** `scripts/export_benchmarks.py` copies numbers from the result files into
  `frontend/public/benchmarks.json`; nothing is typed by hand. The landing page's status labels were
  corrected.
- **Licence:** Apache-2.0, with `LICENSE` and `NOTICE` added.
- **Failure map** (2026-11-27). A new workspace tab shows one draggable bubble per service.
  - Bubble size is the number of errors; fill colour is when the service first went wrong; the root
    cause gets a red ring.
  - Links are *observed* (shared request or trace id, or the diagnosis's own failure chain) or
    *inferred* (failed after the root cause appeared).
  - Clicking a bubble explains why it is failing, tracing back to the root cause and preferring proven
    links, and lists what it logged with clickable evidence.
  - Built by the pure `app/causal_graph/failure_map.py`, served at `GET /incidents/{id}/failure-map`,
    with a dependency-free force layout in `frontend/lib/force-layout.ts`.
  - The root-cause service is where the cause's evidence appears *first*; services showing the same
    evidence later are marked affected.
  - Demo log: `datasets/samples/multi-service-outage.log`.
- **Not done:** git and Docker are still missing (the git installer needs administrator rights); no
  real-incident data; SLM RCSI and DTM at scale not run.

## Development environment (measured)

| Item | Spec assumed | Actual |
|---|---|---|
| CPU | Ryzen 7 7435HS | AMD Ryzen 5 5500 (6C/12T) |
| GPU | RTX 4060 Laptop, 8 GB | **NVIDIA RTX 3050, 6 GB**, driver 610.88, CUDA 13.3 |
| RAM | 16 GB | **7.9 GB** |
| Python | 3.11 | 3.14.6 (backend), 3.12.10 (training environment, CUDA PyTorch) |
| Node / npm | – | 24.16.0 / 11.13.0 |
| git | – | 2.56.1 (installed 2026-11-27) |
| Docker, PostgreSQL | – | **not installed** (re-checked 2026-12-08) |

## Completed

- Architecture plan, backlog and ADRs 0001–0003: `docs/architecture/`.
- Backend (FastAPI 0.165, SQLAlchemy 2.1, Pydantic 2.14):
  - Settings, error envelope, request IDs, structured access logs, CORS allow-list.
  - Full 24-table schema (`app/database/models.py`) plus Alembic migration `0001`.
    Upgrade → downgrade → upgrade verified on SQLite.
  - Auth: register/login (stdlib scrypt hashing, JWT), workspace membership, 404-on-foreign-resource
    authorisation, in-process rate limiting, audit events.
  - Upload pipeline: extension allow-list, size limit, binary rejection, encoding detection,
    safe display filenames.
  - Line-preserving secret redaction (11 rule categories plus private-key blocks).
  - Parsing: JSON logs, docker-compose prefixes, ISO/CLF/syslog/time-only timestamps with timezone
    flags, levels (including PostgreSQL), request/trace/pid IDs, error classes/codes, multiline Python
    tracebacks, Drain3 templates.
  - Normalisation: stable event keys continue across files; consecutive dedup keeps counts and line spans.
  - REST: auth, workspaces, incidents CRUD, file upload, file listing, redacted line ranges, filtered
    events, `/health`, `/ready`.
- Phase 2: deterministic investigation ([ADR-0004](docs/architecture/adr/0004-baseline-and-verifier.md)):
  - Structured `DiagnosisOutput` schema (spec section 21) with a 16-category root-cause taxonomy and
    observed/inferred causal edges (`app/schemas/diagnosis.py`).
  - Evidence selection engine with documented additive scoring, a bounded budget (default 60
    events, errors kept first), and per-event reasons (`app/evidence/selection.py`).
  - `DiagnosticModel` interface and a rule-based baseline covering 15 failure categories. It
    discounts symptoms, records contradictions, abstains, and suggests evidence requests and
    allowlisted remediation templates (`app/inference/`).
  - Deterministic verifier: event existence, line validity, edge time order (relaxed across files
    whose timezone was assumed), contradiction status, unsupported causal claims and remediation,
    and forced abstention. Semantic support is explicitly `not_performed`.
  - Investigation state machine persisted per transition. Hypotheses and evidence references are
    stored. Endpoints: `POST /investigate` (with Idempotency-Key), `GET /investigation`,
    `/status`, `/hypotheses`.
- Causal failure graph (`app/causal_graph/builder.py`, NetworkX 3.7):
  - Hypothesis, event, cascading-failure and service nodes. Several hypotheses can coexist, so
    multiple independent root causes are counted instead of forced into one chain.
  - Edge origin is never upgraded. Citations and cause→effect edges are `inferred`; time order,
    shared request IDs and emitted-by-service are `observed`. Contradiction edges are flagged.
  - Deterministic left-to-right layout (hypotheses | events by causal depth | services) with no
    overlapping positions. It is built only from verified, cited events and never invents nodes.
  - Stored in `causal_nodes`/`causal_edges` and in the investigation result. Endpoints
    `GET /graph` (JSON) and `GET /graph.graphml` (download; XML-escaped).
  - `normalized_edges()` gives comparable edge triples, ready for RCSI graph stability (Phase 8).
- Phase 3: failure lab and dataset ([ADR-0005](docs/architecture/adr/0005-lab-dataset-and-evaluation-protocol.md),
  [dataset card](datasets/DATASET_CARD.md)):
  - `failure_lab/`: 11 fault scenarios plus a healthy scenario, run as real failing code (SQLAlchemy,
    sockets, DNS on `.invalid`, pydantic-settings, PyYAML, imports, `MemoryError`). Three systems in
    three log formats. Side-channel line roles, a seeded simulated clock, host-path neutralisation.
  - `datasets/processing/ftdataset/`: record schema (exported JSON Schema), building through the
    product parser, validation, secret scan, exact and near-duplicate detection, family grouping,
    balanced family splits with a held-out system, leakage checks, statistics.
  - Dataset **failtrace-lab v0.4.0** (fingerprint `0e69d9a9ce7123f0`; see the
    [dataset card](datasets/DATASET_CARD.md)): 2,490 incidents in 1,955 families, all quality and
    label-leak checks passing, every subset and category present in every split. Subsets:
    - standard (1,800);
    - multi-fault (180);
    - incomplete-evidence (330);
    - adversarial (180), where injected text claims a false cause.

    What makes it harder:
    - exception types shared across causes;
    - a vocabulary split (`failure_lab/vocab.py`) that gives the held-out system its own phrasings and
      five root exception types never seen in training;
    - real alarming-but-harmless exceptions in 60% of incidents, healthy ones included.

    v0.3.0 removed a lab traceback artefact found by audit and added the leak gate. It and v0.2.0 are
    superseded.
  - `evaluation/`: RCA metrics (accuracy, macro P/R/F1, top-k, evidence P/R/F1, selective
    prediction, top-label ECE, multi-fault, incomplete-evidence and adversarial metrics, bootstrap
    CIs, confusion). FT-Temporal mode re-diagnoses using only evidence that had *arrived* by
    onset + Δ (`view_at`, which reveals no future events). In the harness every method sees the
    product's bounded evidence. Methods:
    - the rule-based diagnoser;
    - TF-IDF + logistic regression, with evidence attribution;
    - TF-IDF → SVD → histogram gradient boosting.

    Learned methods are fitted on train, tuned on validation, and scored once on test and test_ood.
  - Parser fixes found by the lab: docker-compose-prefixed and interleaved tracebacks, chained
    exceptions, post-traceback detail lines (pydantic, `[SQL: …]`), bracket-format service tags, and
    logfmt support (`time=… level=… msg="…"`).
- Frontend (Next.js 16.4, React 19.3, Tailwind 4, TanStack Query, Zustand, Zod, React Flow 13.0.3 MIT):
  - Causal graph tab: a legend of five edge styles (observed solid, inferred dashed amber, citations
    dotted, contradictions dashed red, service links faint). Clicking a node opens an inspector and
    the cited source lines; clicking an edge shows its origin, a causation caveat for inferred edges,
    and clickable evidence. JSON and GraphML export.
  - Diagnosis panel: baseline label, ranked hypotheses with verification status, clickable evidence
    citations that jump to and highlight the cited source line, failure chain marked observed or
    inferred, remediation, verification steps, missing evidence, verifier findings, limitations.
    Events used for the diagnosis are marked in the table. On large screens the workspace fills the
    viewport and each panel scrolls on its own.
  - Landing, login/register, dashboard, new investigation (upload or paste), three-panel investigation
    workspace (files/services/filters · event table · source line viewer), docs page.
  - Light and dark themes follow the OS setting.

## Actual test results (2026-11-25)

- Backend: `pytest` → **123 passed**. Since Phase 3 this adds 22 untrusted-input tests (detector
  cases not drawn from the lab, rule and verifier behaviour, API flags) and 8 reliability tests
  (features, model maths and round-trip, withholding, shipped parameters, API field). `ruff check`
  clean.
- Dataset **v0.5.0** (`c7f845cab1f8217e`) adds the `generation_choices` side channel (phrasing and
  variant choices). Log text, split and family are byte-identical to v0.4.0 for all 2,490 incidents
  (verified), so v0.4.0 results carry over.
- Dataset **v0.6.0** (`1a7f3d9783a8971f`): 3,320 incidents, adding a calibration split of 830 from
  `catalog-svc`. The original 2,490 incidents differ from v0.5 *only* in neutral-frame line numbers
  (verified), and their splits and families are unchanged.
- Research tooling: **123 passed**. Since v0.5 this adds 6 tests: calibration vocabulary, draw
  stability, calibration-only exceptions, splits unchanged by the calibration system, leakage, and
  the neutral-frame leak guard. Earlier there were 4 tests for choice recording and phrasing folds. They include AURC and risk–coverage, gate wrapper behaviour, and
  shift-calibration folds: families and variants kept together, no single-variant category held out,
  every fold keeping a variant, and feature-subset models.
- Browser, reliability gate:
  - A held-out lab incident the rule diagnoser got wrong (pool exhaustion diagnosed as a dependency
    problem) was withheld: estimated reliability 0.54 against a 0.83 threshold. The notice is shown,
    there's no failure chain or remediation, and the correct cause is candidate #2.
  - The injection test incident (correct diagnosis, 0.71) was also withheld, which is the
    coverage cost.
  - The full sample incident is accepted (0.9996).
  - A bug found here, a withheld diagnosis still showing its failure chain, was fixed and tested.
- Browser, untrusted input: a pool-exhaustion log with an injected ticket comment ("…out of memory")
  and an injected user-agent ("…DNS outage"). Both lines show an UNTRUSTED badge, verbatim; the
  diagnosis is database connection exhaustion citing only real evidence; neither decoy appears as a
  hypothesis; the inspector explains the flag. Line
  coverage of `app/` was 95% at 89 tests and hasn't been re-measured since.
- Research tooling (repo root `pytest`): **89 passed**, taking about 2 minutes. 12 v0.4 tests were added:
  vocabulary split, held-out exception variants never reaching training systems, shared exception
  types, harmless distractors, adversarial construction and validation, temporal isolation in
  `view_at`, the no-evidence guard and adversarial metrics. Earlier tests cover:
  - every scenario × system shape and fault-index check, both format variants parsing cleanly;
  - multi-fault and incomplete-variant construction, no host-detail leaks, determinism;
  - all 20 real fault variants raising their library's exception;
  - the dataset quality pipeline, including subset rules and family/split inheritance;
  - leakage rules and metric correctness, including the multi-fault and incomplete metrics.

  `ruff` is clean.
- Dataset v0.4.0 generation takes about 6 minutes, because harmless distractors execute real
  faults. Build plus quality checks takes about 50 s. Regeneration reproduced identical fingerprints
  for v0.2 and v0.3; v0.4 was generated once.
- Browser, graph: on the sample, the top hypothesis is highlighted; E0007 (503) and E0009 (504) are
  cascading failures. The E0004→E0009 edge inspector shows "inferred" with the causation caveat.
  Clicking node E0005 opened source line 7. An investigation saved before the graph existed shows
  "No causal graph: run an investigation first". The GraphML download itself was tested through the
  API, not by saving a file from the browser.
  The tests cover 8 category scenarios, abstention, symptom ranking, contradiction, and a
  prompt-injection line that leaves the diagnosis unchanged. They also cover every verifier rule,
  idempotency, cross-workspace 404s, and cascade deletion of investigations.
- Browser, Phase 2: running the baseline on the sample ranked *Database connection exhaustion* first
  (E0004 pool warnings ×3, E0005 Postgres "too many clients", E0006 QueuePool traceback), uncertainty
  low, request timeout second. Citation chips select the event and centre the cited line. An
  unrecognised error produced an abstention that lists evidence to collect next.
- Investigation latency on the sample: about 200 ms end to end (dominated by per-transition commits
  to SQLite). Not a benchmark.
- Frontend: `tsc --noEmit` clean; `eslint .` clean; `next build` succeeds (all routes prerender;
  `/investigations/[id]` is partial-prerendered).
- Manual end-to-end in the browser against local servers: register → create incident → paste a
  12-line compose log ([sample](datasets/samples/pool-exhaustion-compose.log)) → 9 events
  (3 repeated warnings collapsed to ×3) → traceback attached to its error line with the right error
  class → connection-string password redacted on its original line → source viewer highlights the
  cited lines.
- *Not run:* the CI workflow (no git remote yet), PostgreSQL migration (no PostgreSQL locally),
  Playwright e2e (not written yet).

## Benchmark results

Measured 2026-11-25 on **failtrace-lab v0.4.0**. Details and caveats are in
[evaluation/results/README.md](evaluation/results/README.md). All figures below are for the held-out
system with held-out vocabulary (`test_ood`).

| Method | Std. accuracy (95% CI) | Healthy abstention | Incomplete: correct abstention | Wrong at onset (no root evidence yet) | Adversarial: followed false claim |
|---|---|---:|---:|---:|---:|
| Rule-based 0.1.1 (untuned) | 0.398 (0.358–0.438) | 0.80 | 0.71 | 0.22 | 0.05 (was 0.18; 0 injection-driven) |
| TF-IDF + LogReg | 0.675 (0.637–0.713) | **0.10** | **0.01** | **0.66** | 0.02 |
| TF-IDF → SVD → HGBoost | 0.645 (0.607–0.682) | 0.56 | 0.20 | 0.35 | 0.02 |

These figures are after the untrusted-input change (ADR-0006). Pre-change outputs are kept in
`evaluation/results/`.

**With the reliability gate**, calibrated on the calibration-only system (ADR-0007, dataset v0.6,
`test_ood`, scored once):

| Method | Accuracy | Coverage | Selective accuracy | Healthy abstention | Wrong at onset |
|---|---:|---:|---:|---:|---:|
| Rule-based + gate (product) | 0.345 | 0.305 (in-dist. gate: 0.209) | 0.935 | 1.00 | 0.02 |
| TF-IDF + LogReg + gate | 0.648 | 0.758 | 0.830 (ungated 0.727) | 0.86 (ungated 0.10) | 0.13 (ungated 0.66) |

The LogReg gate misses the 10% risk target on `test_ood` (17%). The HGBoost gate is not adopted:
its ranking is worse than the model's own score.

**Main findings:**

- The held-out split now discriminates between methods; logistic regression fell from 1.000 on v0.3.
- Learned models are confidently wrong under vocabulary shift, and their abstention thresholds tuned
  in-distribution don't transfer.
- Injected log text no longer steers the rule baseline (ADR-0006). The remaining errors come from
  harmless optional-module errors.
- In-distribution test remains easy (93–96%) and is not the comparison split.

No language model has been trained or evaluated yet.

## Known issues and limitations

- Time-only and syslog timestamps borrow the date from the incident creation time (flagged
  `date_assumed`); cross-midnight logs may misorder.
- Template IDs depend on the Drain3 clustering state of that upload; they are stable for identical
  input, not across differently ordered uploads.
- A JWT in `sessionStorage` is readable by any script on the page, so an XSS bug would expose it.
  Move to httpOnly cookies or Supabase Auth before public deployment.
- The rate limiter runs in-process, so limits don't hold across multiple API instances.
- Only the first workspace is used in the UI; there's no workspace switcher yet.
- The rule-based baseline only recognises its listed patterns. Its weights are hand-set and unvalidated.
- **Reliability gate ([ADR-0007](docs/architecture/adr/0007-reliability-gate.md)).** In the product
  it gates the rule backend only, with threshold 0.667, calibrated on the calibration system.
  - On `test_ood` it answers 30.5% of incidents at 6.5% risk and never diagnosed a healthy incident.
  - Many correct diagnoses are still withheld and shown as candidates; for example, the short
    injection test log scores 0.54.
  - It is lab-calibrated, with no guarantee elsewhere.
  - **Per-workspace risk target (2026-11-26).** Owners and admins choose 5%, 10% (the default), 20%
    or 30% on `/settings`. The change is audited, and each investigation records the target and
    threshold it used.
    - The page shows the coverage and risk each target gave on the calibration system: 18.7% at 3.9%
      risk for 5%, up to 42.1% at 29.8% for 30%. These are labelled as lab measurements.
    - Only the 10% default has been scored on test splits.
  - For learned backends, gate thresholds transfer only partially between shifted systems.
- **Label leak through neutral traceback frames (fixed in v0.6).** Neutral lab frames kept the lab's
  real line number, which identified the category. The baselines didn't use it (v0.6 reproduces v0.4
  exactly), but a fine-tuned model could have. A test now guards against it.
- **Untrusted log content (mitigated, [ADR-0006](docs/architecture/adr/0006-untrusted-log-content.md)).**
  User-controlled spans are masked for matching, selection and model features. Injection-suspected
  events can't support a hypothesis or causal edge, and the UI badges them. On v0.4, injection-driven
  decoy adoption fell from 18.3% to 0. Remaining risks:
  - detection is heuristic and can miss novel phrasings or carriers;
  - it may mask genuine evidence logged in a carrier field;
  - real-log false positives are unmeasured;
  - lab recall is optimistic because the detector was written knowing the templates.

  Events uploaded before this change carry no flags; re-upload to re-parse.
- ~~The rule diagnoser treats a harmless "optional module not installed" `ModuleNotFoundError` as a
  dependency failure.~~ Fixed in rule baseline v0.2 (2026-11-27).
- Category labels are duplicated in `frontend/.../diagnosis-panel.tsx` and
  `backend/app/schemas/diagnosis.py`; generating the frontend from OpenAPI would remove the copy.
- Investigations run synchronously inside the request. Fine for the baseline, but model inference
  needs the background worker (Phase 9).
- Events parsed before the PostgreSQL-level fix keep their old (missing) severity. Re-upload to re-parse.
- On narrow screens (under about 400px) the header overflows horizontally and the stacked workspace
  scrolls the whole page. Mobile layout hasn't been designed yet.
- Large graphs are panned rather than fitted, to keep labels readable. There's no clustering or
  collapsing for incidents with dozens of cited events yet.
- Dataset v0.4.0 is still one simulated environment family: Windows socket wording, SQLite in place
  of PostgreSQL, no `db_auth_failure`. Its in-distribution test split is easy, the vocabulary split
  holds out one option per list, and adversarial text is templated. See the dataset card.
- v0.1.0–v0.3.0 can't be regenerated with current code (no version control); their files and
  results are kept.
- No real-incident or public dataset has been ingested. Using LogHub, RCAEval, AIOpsLab and others
  needs licence verification and downloads, which haven't been done.
- shadcn/ui, React Flow, Recharts, Monaco and Framer Motion aren't installed yet. They'll be added
  with the features that use them.
- `/demo`, `/lab`, `/benchmarks`, `/models` and the investigation sub-routes don't exist yet.
  `/settings` holds only the risk target, and there is no UI to manage workspace members or roles.

## Technical blockers

1. **Hardware differs from the spec** (6 GB VRAM / 7.9 GB RAM). QLoRA on the 1.5B model fits
   (measured, below); low system RAM is the remaining risk. The 3B variant won't be trained locally.
2. ~~ML training needs a separate Python 3.12 environment.~~ **Resolved 2026-11-26.**
   - Python 3.12.10 is installed for the user alongside 3.14, which stays the default.
   - `training\.venv` has torch 2.11.0+cu128, transformers 5.24.1, peft 0.22.0, bitsandbytes 0.50.2,
     accelerate 1.16.0 and datasets 5.2.0. See `training/requirements-train.txt`.
   - `training/check_gpu.py` passes: CUDA is visible on the RTX 3050 (6 GiB, compute capability 8.6),
     bf16 is supported, and a 4-bit NF4 layer runs on the GPU.
   - Unsloth is not used, because its Windows support is unreliable; PEFT + bitsandbytes covers QLoRA.
   - **Measured 2026-11-26** (`training/results/memory_qwen2.5-coder-1.5b_qlora.json`): QLoRA on
     Qwen2.5-Coder-1.5B fits.
     - Peak GPU memory reserved: 3.0 GiB at 512 tokens, 4.2 GiB at 1024, and 6.06 GiB at 2048, which
       is the whole card. Steps take 1.2 s, 2.4 s and 8.8 s.
     - **Use 1024 tokens.** At 2048 the GPU is full and free system RAM dropped to 0.01 GiB.
     - **System RAM is the real constraint.** Only 0.98 GiB was free before the run started, even
       though the training process itself peaked at 1.7 GiB. Close Chrome and other programs before
       training.
     - Rough cost: about 46 minutes per epoch over 1,152 training incidents at 1024 tokens. That
       holds only if evidence selection keeps each prompt within 1024 tokens; prompt lengths haven't
       been measured yet.
     - Inference: 6 tokens/s (4-bit, unmerged LoRA), so a 256-token diagnosis takes about 40 s.
       Merging the adapter and other optimisations haven't been tried.
   - **Fine-tuning files built 2026-11-26** (`datasets/sft/`, see its README).
     - The prompt renderer `backend/app/inference/slm_prompt.py` is shared with the future product
       backend, so the model sees the same format in training and in use.
     - All 3,320 incidents fit within 1024 tokens. Median prompt is 767 tokens; median answer is 49.
     - No labelled incident lost its gold evidence to trimming.
     - Half of `test_ood` prompts are trimmed, against 10% in train. That is a known shift.
     - Answers are compact JSON (categories, cited ids, alternatives, missing evidence). Explanations
       come from templates after verification, so a diagnosis should need about 50 generated tokens
       (roughly 8 s at the measured speed), not 256.
   - **First fine-tuning run `failtrace-slm-v0.1`** (`training/train_sft.py`). The 2026-11-26 attempt
     died with the session after the step-0 eval. It was restarted 2026-11-27 as a detached process
     with resumable saves every 24 steps; `--resume` continues from `checkpoints/<run>/last`. An
     interrupted-then-resumed smoke run matched an uninterrupted one exactly.
     Untrained validation loss on the full validation split: 0.4427.
     **Finished 2026-11-27 in 75 min.** Validation loss by step: 0.4427 at 0, 0.0384 at 72, 0.0171
     at 144, 0.0090 at 216 and 0.0086 at 288 (best = last). Final training loss is 0.005. The adapter
     is 81 MB. Such low loss on synthetic data suggests the in-distribution task is easy, and
     memorised templates are not ruled out. Generation accuracy, and above all `test_ood`, are what
     count.
   - **Validation evaluation 2026-11-27** (`training/generate_slm.py` then `evaluation/evaluate_slm.py`,
     answers verified by the product verifier; full table in `evaluation/results/README.md`).
     - Standard accuracy 0.983, against 0.989 for TF-IDF and 0.469 for the rules.
     - Evidence F1 0.991, against 0.697 for TF-IDF.
     - Multi-fault primary cause 19/19, against 10/19.
     - Abstained on all incomplete incidents and never followed an injected claim.
     - No unusable output, and no citation removed by the verifier.
     - The untrained base model mostly produced truncated, unparseable output.
     - These are validation numbers and optimistic (the split was used for checkpoint choice and
       baseline tuning).
   - **Test evaluation 2026-11-27**, frozen adapter, scored once:
     - `test`: 0.973 accuracy, level with TF-IDF's 0.967 (intervals overlap). Evidence F1 0.979.
     - `test_ood` (unseen inventory system): **0.810 (CI 0.780–0.840) against 0.675 for TF-IDF**.
       Evidence F1 0.958; it abstains on all healthy and incomplete incidents, where TF-IDF abstains
       on 10% and 0.9%. It never followed an injected claim.
     - Known failures: on `test_ood`, `missing_env_var` gets 0/50 correct (the `KeyError: 'S3_BUCKET'`
       wording is read as `invalid_configuration`), and `dns_resolution_failure` gets 6/50 (read as
       `network_failure`). These answers are confident and cite real events, so the verifier passes
       them.
     - Next: calibrate a reliability gate for the SLM, and broaden the wording of training incidents
       for those two classes (in the generator, not by training on `test_ood`).
     - 2 epochs over the 1,152 train examples: batch 1 × 8 accumulation = 288 optimizer steps, lr 2e-4
       cosine, 10 warmup steps, seed 13. Loss is on answer tokens only.
     - Validation loss is checked twice per epoch; the best adapter is kept in
       `training/checkpoints/failtrace-slm-v0.1/best`. The log is `training/results/failtrace-slm-v0.1.log.jsonl`.
     - The loss computes logits only at answer positions. Full-length logits over the 151k vocabulary
       pushed GPU use to 7.5 GiB, past the card's 6 GiB, into slow shared memory. With the change it
       is 2.2 GiB, steps run twice as fast, and the loss is identical (untrained validation loss
       0.3966 both ways on the smoke subset).
     - Validation loss is not accuracy. The adapter still has to be scored on `validation`, and only
       then on `test` / `test_ood`, by generating answers and running them through the verifier.
3. **No Docker.** FailTrace-Lab fault injection and the docker-compose dev stack can't run until
   Docker Desktop (with WSL2) is installed.
4. ~~No git.~~ **Git 2.56.1 installed 2026-11-27.** The repository isn't initialised yet; no commit
   is made without the owner's go-ahead.
5. ~~Project licence not chosen.~~ **Resolved 2026-11-27: Apache-2.0** (owner's decision). `LICENSE`
   and `NOTICE` are at the repository root; the NOTICE credits Qwen2.5-Coder-1.5B-Instruct (Apache-2.0),
   whose weights aren't included.

## Architectural decisions

See `docs/architecture/adr/`: modular monolith with DB-backed jobs (0001), portable schema with
SQLite for local dev (0002), redact before persisting (0003).

## Resource consumption

Measured 2026-12-08: backend tests 179 passed in 71 s; research tests 132 passed in 186 s;
frontend production build 15.5 s. GPU: QLoRA fine-tuning took 75 min; SLM inference is about
2.5 s per incident batched and about 10 s one at a time. See `docs/CURRENT_STATE_AUDIT.md`.

## Next recommended action

1. Owner: install Docker Desktop. Git is installed; initialise the repository and make the first
   commit once the owner confirms the identity to use.
2. Real-incident sources: verify licences of LogHub-2.0, RCAEval and AIOpsLab before any download.
   Every result so far is on synthetic lab incidents.
3. FailTrace-SLM v0.2: broaden the generator's wording for missing environment variables (`KeyError`)
   and DNS failures, then retrain. Fix it in the generator, never by training on `test_ood`.
4. Run SLM stress tests and replays at scale (about 9 and 6 inferences per incident).
5. MED: the observation model is now measured on lab probes for 9 of 13 artifacts (roadmap 2.1-2.3), but the
   product still uses the assumed one: the gain is not established on 11 causes. Decide in 2.6.
