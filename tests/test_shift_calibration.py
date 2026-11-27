from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))

from calibrate_shift_aware import (  # noqa: E402
    K,
    assign_folds,
    assign_phrasing_folds,
    primary_root_exception,
    root_phrasing,
)

from baselines.pipeline import build_view  # noqa: E402
from failure_lab.generate import generate_incident, make_incomplete  # noqa: E402
from failure_lab.scenarios import SCENARIOS  # noqa: E402
from ftdataset.build import build_record  # noqa: E402
from ftdataset.quality import QualityReport, assign_families  # noqa: E402


@pytest.fixture(scope="module")
def views():
    raws = [generate_incident("orders-api", sc, run) for sc in SCENARIOS for run in range(8)]
    raws += [make_incomplete(r) for r in raws if not r["abstain"] and r["provenance"]["run"] < 2]
    records = [build_record(r) for r in raws]
    assign_families(records, QualityReport())
    return [build_view(r) for r in records]


def test_folds_keep_families_and_incomplete_variants_together(views) -> None:
    folds, _ = assign_folds(views)
    by_family = defaultdict(set)
    by_id = {}
    for v, f in zip(views, folds, strict=True):
        by_family[v.record.family_id].add(f)
        by_id[v.record.incident_id] = f
    assert all(len(s) == 1 for s in by_family.values())
    for v in views:
        if v.record.derived_from:
            assert by_id[v.record.incident_id] == by_id[v.record.derived_from]
    assert set(folds) <= set(range(K))


def test_single_variant_categories_are_never_held_out_as_a_class(views) -> None:
    _, pair_folds = assign_folds(views)
    held_categories = {key.split(":")[0] for key in pair_folds}
    for single in ("db_pool_exhaustion", "incorrect_service_port", "memory_exhaustion"):
        assert single not in held_categories


def test_multi_variant_category_keeps_a_variant_in_training(views) -> None:
    folds, pair_folds = assign_folds(views)
    by_cat = defaultdict(set)
    for key, fold in pair_folds.items():
        by_cat[key.split(":")[0]].add(fold)
    for cat, fs in by_cat.items():
        assert len(fs) >= 2, cat  # variants are spread, so every fold's training keeps one of them


def test_primary_root_exception() -> None:
    rec = build_record(generate_incident("orders-api", "pool_exhaustion", 0))
    assert primary_root_exception(rec) == "TimeoutError"
    assert primary_root_exception(build_record(generate_incident("orders-api", "healthy", 0))) is None


def test_recording_does_not_change_generated_text() -> None:
    import random

    from failure_lab import vocab

    # The same draws with and without recording must return identical values.
    a, b = random.Random(7), random.Random(7)
    plain = [vocab.pick(a, "x", "y", "z") for _ in range(50)]
    with vocab.record_choices(lambda: 0) as log:
        recorded = [vocab.pick(b, "x", "y", "z") for _ in range(50)]
    assert plain == recorded and len(log) == 50
    assert all(c["index"] == "xyz".index(v) for c, v in zip(log, recorded, strict=True))


def test_root_phrasing_is_recorded_for_fault_incidents(views) -> None:
    for v in views:
        rec = v.record
        if rec.subset == "standard" and not rec.abstain:
            assert root_phrasing(rec), rec.incident_id
        if rec.abstain and rec.subset == "standard":
            assert root_phrasing(rec) is None


def test_incomplete_variant_remaps_choice_lines() -> None:
    base = generate_incident("orders-api", "pool_exhaustion", 1)
    inc = make_incomplete(base)
    n = len(inc["line_roles"])
    assert len(inc["generation_choices"]) == len(base["generation_choices"])
    assert all(0 <= c["line"] <= n for c in inc["generation_choices"])


def test_phrasing_folds_keep_families_and_spread_options(views) -> None:
    folds, keys = assign_phrasing_folds(views)
    by_family = defaultdict(set)
    for v, f in zip(views, folds, strict=True):
        by_family[v.record.family_id].add(f)
    assert all(len(s) == 1 for s in by_family.values())
    per_cat = defaultdict(set)
    for key, fold in keys.items():
        per_cat[key.split("|")[0]].add(fold)
    assert per_cat and all(len(fs) >= 2 for fs in per_cat.values())  # each category keeps a phrasing in training


def test_reliability_model_accepts_feature_subsets() -> None:
    from app.calibration.reliability import ReliabilityModel

    m = ReliabilityModel("t", ("raw_score", "margin"), (0.0, 0.0), (1.0, 1.0), (1.0, 0.0), 0.0, 0.5, 0.1, "unit")
    assert ReliabilityModel.from_json(m.to_json()) == m
    assert m.needs == ()
    with_unseen = ReliabilityModel("t", ("raw_score", "unseen_token_fraction"), (0.0, 0.0), (1.0, 1.0),
                                   (1.0, 0.0), 0.0, 0.5, 0.1, "unit")
    assert with_unseen.needs == ("unseen_token_fraction",)
