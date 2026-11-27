# ADR-0003: Redact before persisting; never store raw uploads by default

Date: 2026-11-25 · Status: accepted

## Context
Incident logs routinely contain credentials, tokens and connection strings.

## Decision
Uploads are decoded and redacted in memory. Only redacted text and the redaction report
(category, line number, character span — never the secret value) are stored. Redaction replaces
a match with a same-line placeholder such as `[REDACTED:jwt]`, so line numbers are unchanged and
citations remain valid. Storing raw bytes requires an explicit per-workspace opt-in.

## Consequences
Regex redaction can miss unusual secret formats (false negatives) and can redact harmless
high-entropy strings (false positives). Both are measured by the redaction test corpus; it is
not a guarantee, and the privacy page must say so.
