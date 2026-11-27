"""v0.6: calibration vocabulary, calibration-only variants, calibration system and split."""

from __future__ import annotations

import random

from failure_lab import vocab
from failure_lab.generate import generate_incident
from failure_lab.systems import SYSTEMS
from ftdataset.build import build_record
from ftdataset.quality import QualityReport, assign_families, check_leakage, validate_record
from ftdataset.split import assign_splits

HOLDOUT = {n for n, s in SYSTEMS.items() if s.holdout}
CALIB = {n for n, s in SYSTEMS.items() if s.calibration}


def test_calib_options_never_change_seen_or_heldout_draws() -> None:
    for v in ("seen", "heldout"):
        with vocab.use_vocab(v):
            a, b = random.Random(3), random.Random(3)
            plain = [vocab.pick(a, "x", "y", "z") for _ in range(40)]
            with_calib = [vocab.pick(b, "x", "y", "z", calib=("c",)) for _ in range(40)]
            assert plain == with_calib
            a, b = random.Random(4), random.Random(4)
            assert [vocab.variant(a, 3) for _ in range(20)] == [vocab.variant(b, 3, calib=True) for _ in range(20)]


def test_calib_vocabulary_uses_its_own_options() -> None:
    rng = random.Random(0)
    with vocab.use_vocab("calib"):
        assert {vocab.pick(rng, "x", "y", "z", calib=("c1", "c2")) for _ in range(40)} == {"c1", "c2"}
        assert vocab.variant(rng, 3, calib=True) == 3
        assert vocab.pick(rng, "x", "y", "z") in {"x", "y"}  # no calib option: shares the seen pool


def test_calibration_system_uses_calibration_only_exceptions() -> None:
    seen_types = {"PackageNotFoundError", "ModuleNotFoundError", "ImportError", "PydanticImportError"}
    found = set()
    for run in range(4):
        rec = build_record(generate_incident("catalog-svc", "dependency_mismatch", run))
        assert rec.vocabulary == "calib" and validate_record(rec) == []
        found |= {e.error_class.rsplit(".", 1)[-1] for e in rec.events if e.gold_role == "root" and e.error_class}
    assert found == {"AttributeError"} and not found & seen_types


def _records(systems: list[str]):
    recs = [build_record(generate_incident(s, sc, run)) for s in systems
            for sc in ("pool_exhaustion", "missing_env_var", "healthy") for run in range(5)]
    assign_families(recs, QualityReport())
    return recs


def test_adding_the_calibration_system_does_not_change_other_splits() -> None:
    without = _records(["orders-api", "inventory-svc"])
    assign_splits(without, HOLDOUT, calibration_systems=CALIB)
    with_calib = _records(["orders-api", "inventory-svc", "catalog-svc"])
    assign_splits(with_calib, HOLDOUT, calibration_systems=CALIB)
    before = {r.incident_id: r.split for r in without}
    after = {r.incident_id: r.split for r in with_calib}
    assert all(after[k] == v for k, v in before.items())
    assert {r.split for r in with_calib if r.system == "catalog-svc"} == {"calibration"}
    assert check_leakage(with_calib) == []


def test_leakage_check_flags_misplaced_calibration_records() -> None:
    recs = _records(["catalog-svc"])
    assign_splits(recs, HOLDOUT, calibration_systems=CALIB)
    recs[0].split = "train"
    errs = check_leakage(recs)
    assert any("calibration system" in e for e in errs)
