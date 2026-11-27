# ADR-0005: Process-level fault lab, family-grouped splits, and a fixed evaluation protocol

Date: 2026-11-25 · Status: accepted

## Context
FailTrace needs labelled incidents with known root causes. Docker and PostgreSQL are not installed on
the development machine, and public log datasets (LogHub and similar) carry no root-cause labels.

## Decision
- **Lab:** faults run as real failing code in-process (localhost sockets, temporary SQLite,
  pydantic-settings, imports). Exceptions are real; application reaction messages are scripted;
  timestamps use a seeded simulated clock. Labels are recorded in a side channel. A Docker-based lab
  with PostgreSQL will extend this, not replace it.
- **Events come from the product parser,** so dataset IDs equal inference-time IDs. The evaluator
  re-verifies this on every run.
- **Leakage control:** near-duplicates are grouped into families (masked-line Jaccard ≥ 0.9, same
  system), families never span splits, and one entire system (`inventory-svc`) is held out as
  `test_ood`.
- **Evaluation protocol:** methods may be developed and tuned on `train`/`validation` only.
  `test`/`test_ood` are scored once per recorded method version, and results are written with the
  dataset fingerprint. The v0.1 rule-based baseline predates the dataset and is reported untuned.

## Consequences
The data is exactly labelled and reproducible, but small, low in diversity and Windows-flavoured. The
dataset card lists these limits, and they must accompany any reported number.
