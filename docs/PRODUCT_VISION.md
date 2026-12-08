# Product vision

**FailTrace: diagnostic intelligence infrastructure.**
*Know whether you can diagnose a failure before it happens.*

## The problem

Different failures often look the same from the outside. A DNS failure, an exhausted connection
pool, bad credentials and a slow dependency can all end as the same HTTP 503. No diagnoser, human or
model, can tell them apart if the evidence that separates them was never logged.

FailTrace's own lab measurements show this is concrete, not hypothetical. On FailTrace-Lab v0.6.0, three
independent diagnosers confuse a *missing environment variable* with an *invalid configuration*
(`evaluation/results/collisions_1a7f3d9783a8971f.json`). The confusion comes from how the failure is
logged, not from one model.

## What FailTrace answers

1. Which failures can be detected, and which can be correctly diagnosed?
2. Which failures produce indistinguishable evidence (collisions)?
3. What evidence is missing, and what is the cheapest signal that would separate them?
4. Does a proposed instrumentation change actually improve diagnosis? (measured, before vs after)
5. Does a new release make failures harder to diagnose? (regression check)
6. How reliable are competing diagnostic agents on the same evidence?

## What it is not

Not another log viewer, dashboard, chatbot or AI SRE assistant. Diagnosis is one component; the
product is **measuring and improving diagnosability**.

## Modules (target)

Discover · Observe · Lab · Diagnose · Coverage · Optimize · Verify · Guard · Audit · Atlas.
Their current state is in [GAP_ANALYSIS.md](GAP_ANALYSIS.md); the order of work is in
[DEVELOPMENT_ROADMAP.md](DEVELOPMENT_ROADMAP.md).

## Principles

- Every number links to a stored experiment artifact. Negative and inconclusive results are reported.
- Ground truth never reaches the diagnoser.
- Logs, code and telemetry are untrusted input; nothing is executed from them.
- No fault injection outside isolated, authorised environments.
- Open-weight local models; no proprietary API in the core path.
