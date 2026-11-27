# ADR-0006: User-controlled log content is untrusted evidence

Date: 2026-11-25 · Status: accepted

## Context
Logs contain text chosen by outsiders: user-agents, search queries, form values, ticket comments.
FailTrace-Bench v0.4 showed that the rule-based diagnoser adopted a false cause claimed in such text in
18.3% of held-out adversarial incidents. The verifier accepted it, because the cited event exists.
A future language model would be at least as exposed.

## Decision
- During normalisation (`app/events/untrusted.py`), every event records:
  - `untrusted_spans`: quoted or `key=value` values of user-controlled carriers (user-agent, referer,
    comment, note, feedback, description, query/search/q, input, value, payload, body, form, field,
    subject, title, username, display name, header);
  - `injection_suspected`: instruction-like text addressed to a model ("ignore previous
    instructions", "system:", "note to the AI", "assistant,", "diagnosis override", …). If it
    appears outside a recognised carrier, the whole message is untrusted.
- The displayed message is never altered. Users see exactly what was logged, with a badge.
- Diagnostic matching (rules), keyword features in evidence selection, and the text given to learned
  models use `trusted_text()`, which replaces untrusted spans with a placeholder.
- The verifier, which is backend-independent, never lets an injection-suspected event support a
  hypothesis or a causal edge. It reports `untrusted_evidence` and forces abstention if nothing else
  supports the top hypothesis.

## Consequences
- The steering measured in v0.4 dropped to 0 (the remaining 5% matches were traced to a different
  weakness).
- Detection is heuristic. It can miss novel phrasings or carriers, and it can mask genuine evidence
  that happens to sit in a carrier field (for example, an error text logged as `value="…"`). In the
  lab it masked no root-cause event, but lab logs rarely contain quoted user values, so real-log
  false positives remain unmeasured.
- Detection was developed knowing the lab templates, so lab recall (100%) is optimistic. Unit tests
  use phrasings and carriers that aren't in the lab.
