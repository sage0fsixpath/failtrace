from __future__ import annotations

from collections import defaultdict

import pytest

from failure_lab.generate import generate_incident, generate_multi_fault, make_incomplete
from failure_lab.scenarios import SCENARIOS
from failure_lab.systems import SYSTEMS
from ftdataset.build import build_record
from ftdataset.quality import QualityReport, assign_families, check_leakage, validate_record
from ftdataset.schema import IncidentRecord
from ftdataset.split import assign_splits

HOLDOUT = {n for n, s in SYSTEMS.items() if s.holdout}
CALIB = {n for n, s in SYSTEMS.items() if s.calibration}


@pytest.fixture(scope="module")
def raw_rows() -> list[dict]:
    rows = [generate_incident(s, sc, run) for s in SYSTEMS for sc in SCENARIOS for run in range(4)]
    rows += [make_incomplete(r) for r in rows if not r["abstain"] and r["provenance"]["run"] == 0]
    rows += [generate_multi_fault(s, run) for s in SYSTEMS for run in range(4)]
    return rows


@pytest.fixture(scope="module")
def built(raw_rows: list[dict]) -> tuple[list[IncidentRecord], QualityReport]:
    records = [build_record(r) for r in raw_rows]
    report = QualityReport()
    for r in records:
        report.errors += validate_record(r)
    assign_families(records, report)
    assign_splits(records, HOLDOUT, calibration_systems=CALIB)
    report.errors += check_leakage(records)
    return records, report


def test_built_dataset_passes_quality(built) -> None:
    records, report = built
    assert report.ok, report.errors[:5]
    counts = {s: sum(r.subset == s for r in records) for s in ("standard", "multi_fault", "incomplete")}
    assert counts == {"standard": len(SYSTEMS) * len(SCENARIOS) * 4, "multi_fault": len(SYSTEMS) * 4,
                      "incomplete": len(SYSTEMS) * (len(SCENARIOS) - 1)}


def test_gold_evidence_points_at_fault_lines(built) -> None:
    records, _ = built
    for r in records:
        by_id = {e.event_id: e for e in r.events}
        if r.abstain:
            assert r.supporting_evidence == [] and r.failure_propagation == []
            continue
        assert r.supporting_evidence
        assert all(by_id[k].gold_role == "root" and by_id[k].gold_fault == 0 for k in r.supporting_evidence)
        assert all(by_id[e.target].gold_role == "effect" for e in r.failure_propagation)
        for extra in r.additional_root_causes:
            assert all(by_id[k].gold_fault == 1 for k in extra.supporting_evidence)


def test_incomplete_variants_share_family_and_split_with_base(built) -> None:
    records, _ = built
    by_id = {r.incident_id: r for r in records}
    variants = [r for r in records if r.subset == "incomplete"]
    assert variants
    for v in variants:
        base = by_id[v.derived_from]
        assert v.family_id == base.family_id and v.split == base.split
        assert v.root_cause_category == base.root_cause_category and not v.evidence_complete and v.abstain


def test_splits_respect_families_and_holdout(built) -> None:
    records, _ = built
    fam_splits: dict[str, set] = defaultdict(set)
    for r in records:
        fam_splits[r.family_id].add(r.split)
        assert (r.split == "test_ood") == (r.system in HOLDOUT)
        assert (r.split == "calibration") == (r.system in CALIB)
    assert all(len(s) == 1 for s in fam_splits.values())


def test_event_ids_match_product_parser(built, raw_rows) -> None:
    records, _ = built
    again = build_record(raw_rows[7])
    assert [e.event_id for e in again.events] == [e.event_id for e in records[7].events]


def _fault_record(built) -> IncidentRecord:
    return next(r for r in built[0] if not r.abstain and r.failure_propagation).model_copy(deep=True)


def test_validator_catches_bad_references(built) -> None:
    rec = _fault_record(built)
    rec.supporting_evidence = [*rec.supporting_evidence, "E9999"]
    assert any("missing event E9999" in e for e in validate_record(rec))


def test_validator_catches_label_inconsistency(built) -> None:
    rec = next(r for r in built[0] if r.abstain).model_copy(deep=True)
    rec.supporting_evidence = [rec.events[0].event_id]
    errs = validate_record(rec)
    assert any("abstain records" in e for e in errs)


def test_validator_catches_secrets(built) -> None:
    rec = _fault_record(built)
    rec.files[0].text += "DB_PASSWORD=hunter2hunter2\n"
    assert any("secret scan" in e for e in validate_record(rec))


def test_validator_catches_time_travel(built) -> None:
    rec = _fault_record(built)
    edge = rec.failure_propagation[0]
    rec.failure_propagation[0] = edge.model_copy(update={"source": edge.target, "target": edge.source})
    assert any("effect precedes cause" in e for e in validate_record(rec))


def test_validator_subset_rules(built) -> None:
    records = built[0]
    inc = next(r for r in records if r.subset == "incomplete").model_copy(deep=True)
    inc.supporting_evidence = [inc.events[0].event_id]
    assert any("incomplete records must not contain" in e for e in validate_record(inc))

    multi = next(r for r in records if r.subset == "multi_fault").model_copy(deep=True)
    multi.additional_root_causes = []
    errs = validate_record(multi)
    assert any("multi-fault record without evidence" in e for e in errs)

    std = _fault_record(built)
    std.additional_root_causes = multi.model_copy(deep=True).additional_root_causes or [
        {"category": "memory_exhaustion", "root_cause": "x", "supporting_evidence": []}]
    std = IncidentRecord.model_validate(std.model_dump())
    assert any("only multi-fault records" in e for e in validate_record(std))


def test_exact_duplicates_are_errors(built) -> None:
    records = [r.model_copy(deep=True) for r in built[0][:3]]
    dup = records[0].model_copy(deep=True, update={"incident_id": "DUP"})
    report = QualityReport()
    assign_families([*records, dup], report)
    assert report.exact_duplicates and not report.ok


def test_leakage_detector() -> None:
    a = build_record(generate_incident("orders-api", "healthy", 0))
    b = build_record(generate_incident("orders-api", "healthy", 1)).model_copy(update={"family_id": a.family_id})
    a.split, b.split = "train", "test"
    assert any("spans splits" in e for e in check_leakage([a, b]))
