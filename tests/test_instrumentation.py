"""Instrumentation profile (roadmap 1.2) and the paired before/after comparison (1.3)."""

from __future__ import annotations

import pytest
from instrumentation_experiment import paired_delta_ci, verdict

from failure_lab.generate import generate_incident
from failure_lab.scenarios import use_profile
from failure_lab.systems import SYSTEMS
from ftdataset.build import build_record

MARK = "settings check failed"


def _text(system: str, scenario: str, run: int, profile: str) -> list[str]:
    with use_profile(profile):
        return generate_incident(system, scenario, run)["files"][0]["text"].splitlines()


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_profile_adds_only_the_check_line(system: str) -> None:
    for run in range(4):
        base = _text(system, "missing_env_var", run, "baseline")
        after = _text(system, "missing_env_var", run, "config_validation")
        assert not any(MARK in line for line in base)
        added = [line for line in after if MARK in line]
        assert len(added) == 1 and "is not set" in added[0]
        assert [line for line in after if MARK not in line] == base  # same seed, same incident otherwise
    # scenarios the check doesn't touch are byte-identical
    assert _text(system, "pool_exhaustion", 0, "baseline") == _text(system, "pool_exhaustion", 0, "config_validation")


def test_unknown_profile_rejected() -> None:
    with pytest.raises(ValueError), use_profile("verbose"):
        pass


def test_paired_ci_and_verdict() -> None:
    same = [True, False] * 10
    assert paired_delta_ci(same, same) == (0.0, 0.0) and verdict((0.0, 0.0)) == "no change"
    lo, hi = paired_delta_ci([False] * 20, [True] * 18 + [False] * 2)
    assert 0 < lo <= 0.9 <= hi and verdict((lo, hi)) == "improved"
    assert verdict(paired_delta_ci([True] * 20, [False] * 20)) == "degraded"
    assert verdict((-0.1, 0.2)) == "inconclusive"


def test_regenerate_keeps_split_and_subset_semantics() -> None:
    from instrumentation_experiment import regenerate

    from failure_lab.generate import make_incomplete
    from ftdataset.build import build_record

    system = sorted(SYSTEMS)[0]
    raw = generate_incident(system, "missing_env_var", 1)
    for rec, has_check in ((build_record(raw), True), (build_record(make_incomplete(raw)), False)):
        rec = rec.model_copy(update={"split": "train"})
        out = regenerate(rec, "config_validation")
        assert out.split == "train" and out.subset == rec.subset and out.incident_id == rec.incident_id
        # incomplete incidents lose every root line, the settings-check line included
        assert any(MARK in f.text for f in out.files) is has_check


def test_full_profile_also_reports_unparseable_config_files() -> None:
    for run in range(12):
        base = _text("orders-api", "invalid_config", run, "baseline")
        partial = _text("orders-api", "invalid_config", run, "config_validation")
        full = _text("orders-api", "invalid_config", run, "full_config_validation")
        assert [line for line in full if MARK not in line] == base
        assert len([line for line in full if MARK in line]) == 1  # every config failure gets one check line
        if any("could not be parsed" in line for line in full):
            assert not any(MARK in line for line in partial)  # the first profile skips parse errors


def test_reworded_profile_changes_only_the_prefix() -> None:
    for run in range(4):
        old = _text("billing-worker", "missing_env_var", run, "config_validation")
        new = _text("billing-worker", "missing_env_var", run, "config_validation_reworded")
        assert [line.replace(MARK, "setting validator") for line in old] == new


def test_prefix_overlap_counts_other_causes_in_train_only() -> None:
    from instrumentation_experiment import prefix_overlap

    raw = generate_incident(sorted(SYSTEMS)[0], "pool_exhaustion", 0)
    rec = build_record(raw)
    word = next(w for w in ("connection", "pool", "timeout") if w in rec.files[0].text.lower())
    assert prefix_overlap(f"{word} zzqx", [rec.model_copy(update={"split": "train"})]) == {word: 1, "zzqx": 0}
    assert prefix_overlap(word, [rec.model_copy(update={"split": "test"})]) == {word: 0}  # test data never counts
