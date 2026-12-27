# Research verification

**Status: first pass performed, sources accessed 2026-12-08.** It was a targeted search, not a
systematic review: one reviewer, web search plus the papers' and vendors' own pages. A missed
paper is likely. FailTrace still makes **no novelty claims** beyond the narrowed wording below, and
that wording stays "not found in this search", never "first".

## Established concepts FailTrace must not claim to have invented

| Concept | Prior work (verified unless marked) |
|---|---|
| Diagnosability / fault distinguishability | Sampath et al., "Diagnosability of Discrete-Event Systems", IEEE TAC 40(9), 1995, doi:10.1109/9.412626 |
| Log enhancement to narrow root causes | Yuan et al., LogEnhancer, ASPLOS 2011, doi:10.1145/1950365.1950369 |
| Proactive logging for failure diagnosis | Yuan et al., Errlog, "Be Conservative: Enhancing Failure Diagnosis with Proactive Logging", OSDI 2012 |
| Log placement that disambiguates execution paths | Zhao et al., Log20, SOSP 2017, doi:10.1145/3132747.3132778 |
| Fault observability as a testable property | Borges et al., Oxn, ICSA 2024, arXiv:2403.00633 |
| RCA benchmarks for microservices | RCAEval, arXiv:2412.17015; AIOpsLab, arXiv:2501.06706 |
| Chaos engineering, fault injection | Gremlin, Steadybit, Harness docs (see matrix) |
| Active diagnosis, information gain, selective prediction, calibration, domain shift | Not re-checked in this pass; treat as established, cite before any claim |

## Novelty matrix

Source type: **paper** (peer-reviewed), **preprint** (arXiv, not peer-reviewed), **docs** (official
product documentation: documented capability), **vendor** (marketing, blog or case study: claimed, not verified).

| Item | Source (type) | Relevant capability | Similar to FailTrace | Different from FailTrace | Open limitation | Question it leaves |
|---|---|---|---|---|---|---|
| Sampath et al. 1995 | IEEE TAC (paper) | Formal diagnosability: can faults be told apart from observations | Collisions are empirical indistinguishability | Formal model of a discrete-event system; FailTrace measures confusion on real logs with learned diagnosers | Needs a system model; real services have none | How close is empirical cross-diagnoser confusion to formal indistinguishability? |
| LogEnhancer | ASPLOS 2011 (paper) | Adds causally related variables to existing log messages; fewer candidate root causes | Changes logs to make diagnosis easier | Static analysis of code; measures the candidate-set size, not blind diagnosis accuracy | No before/after on diagnosis outcomes | Does enrichment change what automated diagnosers conclude? |
| Errlog | OSDI 2012 (paper) | Logs generic error patterns; over half of 250 sampled failures were hard to diagnose from existing logs; user study: 60.7% less diagnosis time | Before/after study of an instrumentation change on diagnosis | Human diagnosers on real bugs; FailTrace uses automated blind diagnosers on seeded faults with paired CIs | 20 participants; no cause-confusion metric | Does added logging reduce confusion between specific causes? |
| Log20 | SOSP 2017 (paper) | Entropy-based placement of log statements to disambiguate paths under an overhead budget | "Evidence that separates failures" | Disambiguates code paths, not root-cause categories; no diagnosis outcome | Information measure, not diagnostic accuracy | Does path entropy reduction predict diagnostic gains? |
| Oxn | ICSA 2024 (paper) | Injects faults, varies observability config, scores fault *visibility* with a detector; compares configurations | Before/after experiments on observability configuration | Detection only (is a fault visible), one service, metrics/traces; no cause discrimination, no logs | Visibility ≠ diagnosability | **Closest prior work.** FailTrace's gap: discrimination between causes, not detection |
| Tao et al. 2026 | arXiv 2607.05785 (preprint) | Chaos Mesh faults, 1,615 instances; "Fault Signals Rate": do logs contain fault-specific evidence (about 5–14%) | Asks whether logs carry the evidence a fault needs | LLM-generated code; no diagnosis, no before/after, no confusion | Preprint | Do evidence-carrying logs actually reduce misdiagnosis? |
| RCAEval | arXiv 2412.17015 (preprint) | 735 cases, 3 systems, 11 fault types, 15 baselines | Labelled RCA benchmark | Root-cause *service* localisation; no instrumentation intervention | Critique (arXiv 2609.27069, preprint): a telemetry-blind ranker scores 0.488 Avg@5; a schema issue zeroes telemetry | Leakage checks of the kind FailTrace runs are needed in RCA benchmarks |
| AIOpsLab | arXiv 2501.06706 (preprint), MIT licence | Deploys microservices, injects faults, generates workload, exports telemetry; agent interface; 48 problems | Fault lab plus agent evaluation | Evaluates agents; does not vary instrumentation or measure cross-agent confusion | Preprint; 48 problems | Could host FailTrace's collision and instrumentation experiments on larger systems |
| OpenTelemetry | opentelemetry.io specs (docs) | Logs data model and semantic conventions (logs signal stable; general log attributes still in development) | FailTrace normalizes logs to events | A standard for emitting telemetry, not for judging whether it suffices for diagnosis | Says nothing about diagnostic sufficiency | Can semantic conventions encode "this field separates cause A from B"? |
| Sentry Seer Autofix | docs.sentry.io (docs) | RCA → solution → code → PR; sequence of events and most likely culprit; webhooks with five-whys | Automated RCA from telemetry | Single diagnoser; no evaluation of evidence sufficiency; works better with a connected repo | No published accuracy found | — |
| Datadog Watchdog | docs.datadoghq.com (docs) | Anomaly alerts, RCA (requires APM), Watchdog Explains (tag-group attribution), Bits Investigation | Automated RCA | Metric/APM anomaly attribution; no instrumentation verification | No published accuracy found | — |
| Resolve AI | resolve.ai (vendor) | AI SRE; SRE-1 27B model (announced 2026-11-18); claims 178 graded investigations, ~2× coding agents, "up to 95%" accuracy | Small specialised model for incident diagnosis | Diagnoses; does not test whether evidence suffices | Vendor-graded, no independent benchmark | — |
| Traversal | traversal.com (vendor) | Production World Model + causal search; claims 82% / 92% RCA accuracy; co-authored ORCA-bench (best model found all root causes in 25.3% of medium incidents) | Hypothesis testing against telemetry | Diagnoses; no instrumentation verification | Vendor figures | — |
| Cleric | cleric.ai (vendor, docs.cleric.ai) | Hypothesis tree tested against logs/metrics/traces; Slack reports; BlaBlaCar case: 78% actionable, 50% on SLO/anomaly alerts | Hypothesis-driven diagnosis | Diagnoses; no instrumentation verification | Vendor case study | — |
| Gremlin | gremlin.com (docs + vendor blog) | Chaos experiments to validate dashboards and alerts; FireDrill measures time to detection; CI gating on metric thresholds | Fault injection in CI to check observability | Checks *detection* and recovery, not discrimination between causes | — | — |
| Steadybit | hub.steadybit.com (docs) | Checks that Grafana / Dynatrace / New Relic / Instana / Splunk alerts fire during an experiment; Prometheus metric-state check | Verifies observability under injected faults | Alert fires or not; no diagnosis | — | — |
| Harness Chaos Engineering | developer.harness.io (docs) | Resilience probes (HTTP, K8s, Datadog, Dynatrace, SLO, Prometheus, APM, Command); pass = AND of probes; resilience score gates pipelines | Regression gate in CI using fault injection | Health/detection probes; no diagnostic probe | — | Could a "diagnosis probe" be a Harness probe type? |
| Antithesis | antithesis.com (docs) | Deterministic simulation in a deterministic hypervisor; coverage-guided fault injection; replayable bugs | Deterministic, seeded fault runs | Finds bugs; does not evaluate diagnosis or instrumentation | Founders call it less rigorous than formal methods | — |

## Candidate contributions (revised after the search)

1. **Diagnostic collisions measured across independent diagnosers.** Not found in this search as an
   empirical method. The concept is diagnosability (Sampath et al. 1995); claim only the measurement:
   fault-type confusion that several independent diagnosers share, on controlled faults, as an
   empirical proxy for evidence-level indistinguishability. Still unproven: that shared confusion means
   the evidence is missing rather than that all diagnosers share a bias (see RQ3: the SLM kept confusing
   the pair after the check line was added).
2. **Instrumentation changes verified by paired before/after automated diagnosis.** Narrowed. Before/after
   instrumentation studies exist: Errlog (human diagnosers), Log20 (information measure), Oxn (fault
   detection under observability configs). What was not found: automated blind diagnosers scored on
   *cause discrimination* on the same seeds, with a paired CI and a cross-category regression check. Cite
   all three whenever this is described.
3. **Diagnostic regression checks on code changes.** Narrowed. CI gating with fault injection exists
   (Harness probes, Gremlin metric gates, Steadybit alert checks); all gate on detection or health. What
   was not found: a gate on whether diagnosers can still tell causes apart. Not yet built (RQ4).

Our own negative result belongs next to each claim: in 1.3c the check line removed the target collision
only after retraining, and created a new dependency → configuration shortcut (1.3d).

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
  - First lab measurement: `evaluation/results/med_measured_1a7f3d9783a8971f.json` (budget 3, real probes, 9 artifacts).
  - Measured hit rates beat the assumed table on every split (test_ood 0.11 → 0.36, or 0.45 without cost weighting),
    but the CIs over the 11 causes mostly include 0. Only greedy selection is established on both unseen systems.
  - Some faults are shown by no measured artifact (18-27% of incidents on unseen systems), so selection alone has a ceiling.
- **RQ3:** Do instrumentation interventions improve reliability on held-out environments?
  - First lab measurement: `evaluation/results/instrumentation_config_validation_1a7f3d9783a8971f.json`.
  - A named settings-check line gave no accuracy change for 4 frozen diagnosers, FailTrace-SLM included;
    the classical learned models confused the pair *more* on test_ood, and the SLM kept confusing it (98%).
  - With the check deployed *and* TF-IDF / SVD retrained on instrumented train data, the collision disappeared
    (test_ood accuracy 0.47 → 0.99, 0.50 → 0.98), but other test_ood categories regressed (0.72 → 0.64,
    0.67 → 0.64): a new dependency → configuration shortcut.
  - Cause (1.3d): the phrase "check failed" in the instrumentation line also appears in all 50 unseen-system
    dependency errors and in no training dependency error. Instrumentation wording can collide with unseen phrasing.
  - 1.3e: a prefix chosen by a train-only rule (no word shared with other causes) removed TF-IDF's test_ood
    regression; on a clean held-out system both wordings performed the same. SVD's regression stayed, so
    the wording explains only part of it.
  - 1.3f: SVD's remaining drop (-0.01 to -0.04 on 5 seeds) is not refit noise, threshold or grid choice, and
    not one shortcut. Freezing the TF-IDF/SVD basis removes most of it but also the target gain: for a
    shared low-rank model, learning the new line and losing unseen-system accuracy come from the same refit.
- **RQ4:** Can regression checks detect meaningful evidence loss between versions?
- **RQ5:** Can independent evaluation separate reliable from overconfident agents?
  - First lab measurement: `evaluation/results/removal_1a7f3d9783a8971f.json`. Deleting evidence separates them: on the unseen
    system the gated rules never named a new cause, while TF-IDF / SVD did in 22-23% of answers after losing 25% of the
    evidence. On seen systems the same models look safe, so the test has to run on unseen ones. Not run for the SLM.
- **RQ6:** How do performance and evidence cost change on unseen infrastructure?
