# Research verification

**Status: not yet performed.** No literature or competitor capability below has been checked
against a primary source in this project. Until it is, FailTrace makes **no novelty claims**.

## Established concepts FailTrace must not claim to have invented

These are well-established areas of prior work. The listed starting points come from background
knowledge and their exact citations are still to be verified:

| Concept | Starting point to verify |
|---|---|
| Diagnosability / fault distinguishability | Discrete-event-system diagnosability (Sampath et al., 1990s); model-based diagnosis |
| Active diagnosis, cost-aware test selection | Model-based diagnosis with probing (e.g. de Kleer & Williams, GDE, 1980s); sequential test selection |
| Information gain for evidence selection | Value-of-information / Bayesian experimental design |
| Fault localisation, root cause analysis for microservices | AIOps RCA literature; RCAEval and AIOpsLab benchmarks |
| Chaos engineering, fault injection | Netflix chaos engineering; commercial tools (Gremlin, Steadybit, Harness) |
| Selective prediction, risk-coverage, calibration | Selective classification literature; ECE / Brier |
| Robustness under distribution shift | Domain-shift evaluation literature |

## Candidate contributions (narrow, testable, unverified)

1. **Diagnostic collisions measured across independent diagnosers** on controlled failures, separating
   evidence-level indistinguishability from a single model's weakness.
2. **Instrumentation interventions verified by paired before/after blind diagnosis** on the same seeds.
3. **Diagnostic regression checks** on code changes.

Each stays a hypothesis until the literature review shows whether it already exists.

## Protocol

For each concept and competitor (Datadog, Sentry, Resolve AI, Traversal, Cleric, Gremlin, Steadybit,
Harness, Antithesis, RCAEval, AIOpsLab, OpenTelemetry), record in a novelty matrix:

- the source (primary: paper, official docs) and the access date;
- the relevant capability;
- the similarity to FailTrace and the differences;
- open limitations;
- the research question it leaves.

Marketing pages may describe intent, not capability; record which kind of source was used.
If a candidate contribution already exists, revise the claim and cite the prior work.

## Research questions (from the product brief)

- **RQ1:** How often do distinct failures produce confusable evidence?
  - First lab measurement: `evaluation/results/collisions_1a7f3d9783a8971f.json`.
  - Only empirical-confusion method so far; 4 diagnosers; lab data only.
- **RQ2:** Can measured evidence optimisation improve discrimination under a fixed budget?
- **RQ3:** Do instrumentation interventions improve reliability on held-out environments?
  - First lab measurement: `evaluation/results/instrumentation_config_validation_1a7f3d9783a8971f.json`.
  - A named settings-check line gave no accuracy change for 4 frozen diagnosers, FailTrace-SLM included;
    the classical learned models confused the pair *more* on test_ood, and the SLM kept confusing it (98%).
  - With the check deployed *and* TF-IDF / SVD retrained on instrumented train data, the collision disappeared
    (test_ood accuracy 0.47 → 0.99, 0.50 → 0.98), but other test_ood categories regressed (0.72 → 0.64,
    0.67 → 0.64): a new dependency → configuration shortcut.
  - Cause (1.3d): the phrase "check failed" in the instrumentation line also appears in all 50 unseen-system
    dependency errors and in no training dependency error. Instrumentation wording can collide with unseen phrasing.
- **RQ4:** Can regression checks detect meaningful evidence loss between versions?
- **RQ5:** Can independent evaluation separate reliable from overconfident agents?
- **RQ6:** How do performance and evidence cost change on unseen infrastructure?
