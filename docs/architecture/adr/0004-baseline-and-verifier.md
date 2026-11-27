# ADR-0004: Rule-based baseline behind the model interface; verifier independent of the model

Date: 2026-11-25 · Status: accepted

## Context
The fine-tuned FailTrace-SLM does not exist yet, but selection, verification, persistence and the
UI need a real diagnosis to work with. FailTrace-Bench also needs non-LLM baselines.

## Decision
- `DiagnosticModel` (`app/inference/base.py`) is the single interface for every backend.
  `RuleBasedDiagnoser` implements it with a documented regex knowledge base (`app/inference/rules.py`)
  and is always reported with `is_baseline=true`. The UI labels it as pattern matching.
- Hypothesis scores are ranking scores (`calibrated=false`). They are never shown as probabilities.
- Symptom categories (timeouts, 5xx, health checks, startup failure) are discounted when a non-symptom
  cause is present, and a symptom alone does not produce a diagnosis.
- Causal edges from a cause to its effects are `inferred`. Only temporal precedence and shared
  request/trace IDs are `observed`.
- The verifier (`app/evidence/verifier.py`) runs on every backend's output, using only the evidence
  that backend was shown. It removes nonexistent references, drops edges whose effect clearly
  precedes the cause, withholds remediation and forces abstention when the top hypothesis lacks valid,
  uncontradicted evidence. It reports `reference_valid` at best. Semantic support is
  `not_performed` until a separately evaluated classifier exists.
- Phase 2 runs investigations synchronously. Every state transition is committed, so the Phase 9
  worker can drive the same state machine asynchronously.

## Consequences
The baseline is transparent and robust to prompt injection, but it only knows the listed patterns and
has no semantic understanding. Its weights are hand-set and must not be tuned on benchmark test data.
