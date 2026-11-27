# ADR-0008: MED, DTM and RCSI as studies over one shared pipeline

Status: accepted, 2026-11-27

## Context

The specification (sections 16–18) defines three research modules:

- **FailTrace-MED** (Minimum Evidence Discovery): which artifact to collect next;
- **FailTrace-DTM** (Diagnostic Time Machine): how the diagnosis evolves as evidence arrives;
- **FailTrace-RCSI** (Root Cause Stability Index): whether the diagnosis survives changes that shouldn't matter.

Each needs to run the diagnostic pipeline many times, on different inputs, without database code in
the research modules, and without the results drifting from what the product actually does.

## Decision

1. **One pipeline function.** `app/controller/pipeline.py::diagnose_events` runs
   selection → diagnoser → verifier → reliability gate → causal graph on any list of events.
   - The investigation controller uses it once.
   - DTM uses it once per availability prefix.
   - RCSI uses it once per transformed copy.
   - The offline evaluations (`evaluation/evaluate_dtm.py`, `evaluate_rcsi.py`) call the same function.
2. **Pure research modules.**
   - `app/dtm/replay.py`, `app/rcsi/{transforms,stability}.py` and `app/med/planner.py` depend only on
     `NormalizedEvent` and plain data.
   - The diagnose function is injected, so tests can spy on exactly what the pipeline receives.
3. **Studies are investigations.**
   - A replay or stress test is an `Investigation` row with `mode` = `replay` or `stress`.
   - It gets the same state machine, background execution for the SLM, restart-failure handling and
     audit trail as a diagnosis.
   - It never changes the incident's diagnosis. `/investigation` only returns `mode = basic`.
   - Detail rows go to the tables designed for them: `replay_checkpoints`, `hypothesis_revisions`,
     `perturbation_trials`, `stability_evaluations` and `evidence_requests`.

### DTM

- **Availability time.** It is *recorded* when the source provides it, as FailTrace-Lab does.
- **Assumed availability.** Otherwise it is *assumed* to equal the occurrence time, and every replay
  states that assumption. Undated events become available only at the final checkpoint.
- **Checkpoints.** One at each new error-level arrival, capped at 6 by default.
- **Isolation, tested.** The pipeline receives deep copies of only the events available at each cutoff.
- **Live metrics** need no labels: revisions, stable-from, premature answers.
- **Offline metrics** add TRD (Time to Reliable Diagnosis) and first-correct time against the label,
  after the replay has run.

### RCSI

- **Registry.** Ten transformations are registered, each with preconditions, invariants, failure cases
  and label/mapping preservation.
- **Implemented:** eight. Paraphrasing and safe reordering are registered as **not implemented**,
  because no validated paraphrase set or event-dependency model exists. They are never counted.
- **Never removed:** no transformation drops an error-level event or an event with an exception.
- **Score.** RCSI is agreement over *applicable* transformations only. An abstention flip counts as a
  disagreement.
- **Seeds.** Fixed, so a stress test is reproducible.
- **Extended metrics** are reported separately and never merged with confidence.

### MED

- **Formula.** Utility = expected information gain ÷ (cost + ε).
- **Belief.** Comes from an empirical rank-hit table per backend and diagnosis state (answered or
  withheld), fitted on non-test lab data. Raw scores are never used as probabilities.
- **Observation model.** Lab-design-derived discriminators, with *assumed* 90% hit and 10% false alarm.
  This is the main limitation and is shown with every plan.
- **Requests.** Fixed vocabulary only; nothing secret can be requested. Budget of 3 per incident.

## Measured consequences

All results are on FailTrace-Lab v0.6.0; see `evaluation/results/README.md`.

- **MED.** In simulation on missing-evidence incidents, starting from rule baseline v0.2, MED's
  cost-aware ranking (27% correct after three requests on the unseen system) tied a cheapest-first
  checklist (27%). It was beaten by plain information gain without cost (45%) and by the SLM's
  learned list of missing evidence (62%).
  - The product therefore recommends the model's own list first when the SLM is the backend, and shows
    MED's ranking with its numbers.
  - The simulation is partly circular: the responder uses the same discriminator table.
- **RCSI.** The rule backend v0.2 is fully stable (RCSI 1.000 on both test splits), because it matches
  fixed patterns on trusted text only. RCSI is more informative for learned backends; measuring the
  SLM needs about 9 inferences per incident and has not been run at scale.
- **DTM.** With rule v0.1.1 the reliability gate traded speed for safety: on the unseen system it
  reduced the share of incidents with a wrong answer at some checkpoint from 23% to 4%. Rule v0.2
  makes no wrong answer at any checkpoint on the unseen system, gated or not. It reaches a reliable
  diagnosis on 36% of fault incidents, a median 9.5 s after onset. On the seen systems 16% of
  incidents get a wrong answer at some point.

## Alternatives rejected

- **Research modules calling the database or HTTP:** untestable in isolation, and they would drift
  from the evaluation harness.
- **Combining stability and confidence into one probability:** the specification forbids it unless
  calibrated on held-out data, and no such calibration exists yet.
