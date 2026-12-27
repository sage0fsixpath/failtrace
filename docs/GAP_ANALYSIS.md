# Gap analysis: current FailTrace vs. the diagnostic-readiness product

Target modules come from the 2026-12-08 product brief ([PRODUCT_VISION.md](PRODUCT_VISION.md)).
Status words: **exists** (built and tested), **partial**, **missing**, **blocked** (needs something
not available on this machine).

| Module | What exists today | Gap | Status |
|---|---|---|---|
| **Discover** (repo/compose → topology) | Failure Map infers services from *logs*; no static analysis | Parse docker-compose, Dockerfiles, manifests, env declarations; versioned topology with static / observed / inferred labels | missing |
| **Observe** (unified evidence) | Log upload, redaction, parsing, normalised events with keys, line refs, request/trace ids; DTM separates occurrence vs availability time (lab only) | Evidence schema with integrity hash, trust class, ingestion time; OTel traces, metrics, deployment/config events; retention policy | partial |
| **Lab** (controlled experiments) | `failure_lab`: 11 fault scenarios + healthy, run as real failing code in-process, 4 systems, ground truth recorded separately from logs, leak checks | Containerized demo app (gateway, auth, users, orders, payments, Postgres, worker); durable experiment state machine; fault verification; cleanup; manifests with image digests | partial; containers **blocked** (no Docker) |
| **Diagnose** | Rule v0.2, TF-IDF, SVD-HGB, FailTrace-SLM v0.1, verifier, gates | Semantic evidence verification (`semantic_check` is `not_performed`) | partial |
| **Coverage** (DCI) | Accuracy, coverage, selective risk, abstention, evidence F1, TRD, CIs in `evaluation/` | One reportable Diagnostic Coverage report per service / category / release, linked to an experiment manifest | partial |
| **Collision engine** (FCE) | Confusion matrices exist inside result files; the SLM's systematic confusions were found by hand | Pairwise collision matrix + groups; other comparison methods (template overlap, sequence, metric, trace) | **first slice added in this pass** (empirical confusion only) |
| **Optimize** (MEO) | MED: EIG/cost with an *assumed* observation model; simulation partly circular | Measured evidence from experiments; separate optimisation and evaluation data; greedy / CMI baselines | partial |
| **Counterfactual telemetry** | RCSI: 8 label-preserving transformations | Information-*removing* and ground-truth-changing interventions, labelled as such | partial |
| **Instrumentation recommendations / patches** | Remediation templates (operational fixes, not instrumentation) | AST-based detection of missing instrumentation; reviewable patches | partial (3 lab-measured templates, roadmap 2.5; no patches) |
| **Verify** (before/after) | Nothing that changes instrumentation and re-measures | Paired before/after experiment with bootstrap CI and overhead | missing (feasible in-process first) |
| **Guard** (CI regression) | CI runs tests only | Diagnostic check per PR, advisory first | missing |
| **Audit** (agent evaluation) | Common `DiagnosticModel` interface; four backends scored on identical evidence | External/human adapters; hallucinated-evidence and calibration dashboards | partial |
| **Atlas** | – | Versioned failure knowledge base | missing (Phase 7) |
| CLI / SDK | – | `failtrace` CLI | missing |
| GitHub integration | – | GitHub App, checks, webhooks | missing |
| Production auth | JWT in sessionStorage | httpOnly cookie sessions + CSRF | missing |
| Durable workers | In-process BackgroundTasks | DB-claimed jobs with leases | missing |

## The smallest diagnostic-readiness MVP that this machine can run

Docker is unavailable, so the containerized lab cannot be built or tested here. The safest
functional alternative is to run the MVP loop on the **existing in-process lab**, which already
produces real failing-code logs with ground truth kept apart:

1. **Measure collisions** from stored blind-diagnosis results (done in this pass: `evaluation/collisions.py`).
2. **Pick one genuine collision** with a plausible missing signal. Candidate from the measured data:
   on the unseen inventory system a missing environment variable surfaces as a bare
   `KeyError: 'S3_BUCKET'` and FailTrace-SLM calls it *invalid configuration* in 50/50 cases.
3. **Instrumentation intervention** inside the lab: the same scenario, logging the failure with a
   specific message/exception, generated from the same seeds.
4. **Re-run blind diagnosis** on both variants and compare with a paired bootstrap; report improved,
   no change, degraded or inconclusive.
5. **Export** the comparison as a verification artifact.

The containerized version of steps 3–4 waits for Docker.
