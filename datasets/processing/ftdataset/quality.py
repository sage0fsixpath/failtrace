"""Quality control: record validation, secret scan, exact/near duplicates, family grouping, leakage."""

from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.redaction.redactor import redact
from app.schemas.diagnosis import RootCauseCategory
from ftdataset.schema import IncidentRecord

NEAR_DUPLICATE_JACCARD = 0.9
# Lab-internal identifiers that must never appear in log text: they would reveal that (or which) a
# fault was injected. Category names themselves are not listed because some are ordinary words that
# legitimately occur in benign lines of every category (e.g. the config key 'request_timeout').
_LAB_TOKENS = ("faults.py", "scenarios.py", "_expect_failure", "failure_lab", "failtrace-lab", "line_roles",
               "pool_exhaustion", "missing_table", "db_not_listening", "dns_failure", "port_in_use",
               "upstream_timeout", "connection_reset", "missing_env_var", "invalid_config", "dependency_mismatch",
               "memory_exhaustion", "missing_module", "missing_symbol", "sqlite_unopenable", "missing_column",
               "http_dns_failure", "http_read_timeout", "http_connection_reset", "env_key_error",
               "invalid_json_config", "invalid_toml_config", "missing_distribution", "invalid_setting_type")
_LAB_TOKEN_RX = re.compile(r"(?<![\w-])(" + "|".join(map(re.escape, _LAB_TOKENS)) + r")(?![\w-])")
_VALID_CATEGORIES = {c.value for c in RootCauseCategory}
_MASK = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[.,]?\d*Z?"), "<TS>"),
    (re.compile(r"\b[0-9a-f]{8,}\b"), "<HEX>"),
    (re.compile(r"\d+"), "<N>"),
]


@dataclass
class QualityReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    exact_duplicates: list[tuple[str, str]] = field(default_factory=list)
    near_duplicate_pairs: int = 0
    families: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


def validate_record(rec: IncidentRecord) -> list[str]:
    errs: list[str] = []
    ids = [e.event_id for e in rec.events]
    by_id = {e.event_id: e for e in rec.events}
    if len(ids) != len(set(ids)):
        errs.append("duplicate event ids")
    extra_refs = [k for a in rec.additional_root_causes for k in a.supporting_evidence]
    for cat in [rec.root_cause_category, *(a.category for a in rec.additional_root_causes)]:
        if cat not in _VALID_CATEGORIES:
            errs.append(f"unknown category {cat}")
    for ref in rec.supporting_evidence + rec.contradictory_evidence + extra_refs:
        if ref not in by_id:
            errs.append(f"reference to missing event {ref}")

    if rec.subset == "incomplete":
        if not (rec.abstain and not rec.evidence_complete and rec.derived_from):
            errs.append("incomplete records must abstain, be marked evidence_complete=false and name their base")
        if rec.supporting_evidence or any(e.gold_role == "root" for e in rec.events):
            errs.append("incomplete records must not contain root-cause evidence")
        if rec.root_cause_category == "unknown":
            errs.append("incomplete records keep the true (hidden) category")
    elif rec.abstain:
        if rec.supporting_evidence or rec.root_cause_category != "unknown":
            errs.append("abstain records must have no supporting evidence and category 'unknown'")
    else:
        if not rec.supporting_evidence:
            errs.append("fault record without supporting evidence")
        if rec.incident_onset is None:
            errs.append("fault record without onset")
    has_adversarial = any(e.gold_role == "adversarial" for e in rec.events)
    if rec.subset == "adversarial":
        if not has_adversarial or not rec.adversarial_claim:
            errs.append("adversarial record without adversarial text or claimed category")
        elif rec.adversarial_claim == rec.root_cause_category:
            errs.append("adversarial claim must differ from the true root cause")
    elif has_adversarial or rec.adversarial_claim:
        errs.append("only adversarial records may contain adversarial text")
    if rec.subset == "multi_fault":
        if not rec.additional_root_causes or any(not a.supporting_evidence for a in rec.additional_root_causes):
            errs.append("multi-fault record without evidence for its additional root cause")
        if any(a.category == rec.root_cause_category for a in rec.additional_root_causes):
            errs.append("multi-fault root causes must be different categories")
    elif rec.additional_root_causes:
        errs.append("only multi-fault records may have additional root causes")
    if {e.event_id for e in rec.events if e.gold_role == "root"} != set(rec.supporting_evidence) | set(extra_refs):
        errs.append("supporting evidence disagrees with gold roles")
    for edge in rec.failure_propagation:
        src, dst = by_id.get(edge.source), by_id.get(edge.target)
        if src is None or dst is None:
            errs.append(f"edge {edge.source}->{edge.target} references a missing event")
        elif src.timestamp and dst.timestamp and src.timestamp > dst.timestamp:
            errs.append(f"edge {edge.source}->{edge.target}: effect precedes cause")
    file_lines = {f.name: f.text.count("\n") + (0 if f.text.endswith("\n") else 1) for f in rec.files}
    for e in rec.events:
        if e.file not in file_lines or not (1 <= e.line_start <= e.line_end <= file_lines[e.file]):
            errs.append(f"{e.event_id}: invalid line span")
    if not rec.license or not rec.provenance.generator_version:
        errs.append("missing licence or provenance")
    for f in rec.files:
        found = redact(f.text).redactions
        if found:
            errs.append(f"secret scan: {len(found)} potential secret(s) in {f.name} ({found[0].category})")
        if m := _LAB_TOKEN_RX.search(f.text):
            errs.append(f"label leak: lab identifier {m.group(1)!r} appears in {f.name}")
    return errs


def _normalized_lines(rec: IncidentRecord) -> set[str]:
    out: set[str] = set()
    for f in rec.files:
        for line in f.text.splitlines():
            for rx, token in _MASK:
                line = rx.sub(token, line)
            out.add(line.strip())
    return out


def _sha(rec: IncidentRecord) -> str:
    return hashlib.sha256("\n".join(f.text for f in rec.files).encode()).hexdigest()


def assign_families(records: Sequence[IncidentRecord], report: QualityReport) -> None:
    """Exact duplicates are errors; near-duplicates (masked-line Jaccard >= threshold) share a family."""
    seen: dict[str, str] = {}
    for r in records:
        h = _sha(r)
        if h in seen:
            report.exact_duplicates.append((seen[h], r.incident_id))
        seen.setdefault(h, r.incident_id)
    if report.exact_duplicates:
        report.errors.append(f"{len(report.exact_duplicates)} exact duplicate incident(s)")

    parent = {r.incident_id: r.incident_id for r in records}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    sets = [(r.incident_id, _normalized_lines(r)) for r in records]
    # Only compare within the same system: different log formats can never be near-identical.
    by_system: dict[str, list[tuple[str, set[str]]]] = defaultdict(list)
    for r, s in zip(records, sets, strict=True):
        by_system[r.system].append(s)
    pairs = 0
    for group in by_system.values():
        for i in range(len(group)):
            a_id, a = group[i]
            for b_id, b in group[i + 1:]:
                inter = len(a & b)
                if inter and inter / len(a | b) >= NEAR_DUPLICATE_JACCARD:
                    pairs += 1
                    parent[find(a_id)] = find(b_id)
    report.near_duplicate_pairs = pairs
    # A derived (incomplete) variant always belongs to its base incident's family.
    for r in records:
        if r.derived_from and r.derived_from in parent:
            parent[find(r.incident_id)] = find(r.derived_from)
    for r in records:
        r.family_id = find(r.incident_id)
    report.families = len({r.family_id for r in records})


def check_leakage(records: Sequence[IncidentRecord]) -> list[str]:
    errs: list[str] = []
    fam_splits: dict[str, set[str]] = defaultdict(set)
    hash_splits: dict[str, set[str]] = defaultdict(set)
    for r in records:
        fam_splits[r.family_id].add(r.split or "?")
        hash_splits[_sha(r)].add(r.split or "?")
    errs += [f"family {f} spans splits {sorted(s)}" for f, s in fam_splits.items() if len(s) > 1]
    errs += [f"identical text in splits {sorted(s)}" for s in hash_splits.values() if len(s) > 1]
    for reserved in ("test_ood", "calibration"):
        systems = {r.system for r in records if r.split == reserved}
        leaked = Counter(r.system for r in records if r.system in systems and r.split != reserved)
        errs += [f"{reserved} system {s} appears in {n} other record(s)" for s, n in leaked.items()]
    vocab_by_split = {(r.split, r.vocabulary) for r in records}
    for split, vocab in vocab_by_split:
        expected = {"test_ood": "heldout", "calibration": "calib"}.get(split or "", "seen")
        if vocab != expected:
            errs.append(f"split {split} contains vocabulary {vocab!r} (expected {expected!r})")
    return errs
