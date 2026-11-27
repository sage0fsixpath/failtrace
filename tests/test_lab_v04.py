"""v0.4 lab features: vocabulary split, shared exceptions, hard distractors, adversarial text,
temporal isolation."""

from __future__ import annotations

import random

import pytest

from baselines.classical import NO_EVIDENCE, TfidfLogReg
from baselines.pipeline import build_view, view_at
from failure_lab import vocab
from failure_lab.generate import generate_adversarial, generate_incident
from failure_lab.recorder import LogRecorder, SimClock
from failure_lab.scenarios import SCENARIOS, adversarial_line, hard_distractor
from failure_lab.systems import SYSTEMS
from ftdataset.build import build_record
from ftdataset.quality import validate_record
from metrics.rca_metrics import ABSTAIN, Prediction, adversarial_metrics


def test_vocab_reserves_last_option_for_heldout() -> None:
    rng = random.Random(0)
    seen = {vocab.pick(rng, "a", "b", "c") for _ in range(200)}
    with vocab.use_vocab("heldout"):
        held = {vocab.pick(rng, "a", "b", "c") for _ in range(50)}
        assert {vocab.variant(rng, 3) for _ in range(50)} == {2}
        assert vocab.pick(rng, "only") == "only"  # single options are shared
    assert seen == {"a", "b"} and held == {"c"}
    assert vocab.current() == "seen"  # context restored


def _root_error_classes(system: str, scenario: str, runs: int) -> set[str]:
    out = set()
    for run in range(runs):
        rec = build_record(generate_incident(system, scenario, run))
        out |= {e.error_class.split(".")[-1] for e in rec.events if e.gold_role == "root" and e.error_class}
    return out


def test_heldout_exception_variants_never_reach_training_systems() -> None:
    train_side = _root_error_classes("orders-api", "dependency_mismatch", 12)
    held_side = _root_error_classes("inventory-svc", "dependency_mismatch", 6)
    assert "PackageNotFoundError" not in train_side
    assert held_side == {"PackageNotFoundError"}


def test_shared_exception_types_across_categories() -> None:
    env = _root_error_classes("orders-api", "missing_env_var", 10)
    cfg = _root_error_classes("orders-api", "invalid_config", 16)
    assert "ValidationError" in env and "ValidationError" in cfg  # same exception, different causes


def test_hard_distractor_is_benign_real_exception() -> None:
    profile = SYSTEMS["orders-api"]
    rng = random.Random(3)
    ctx = profile.new_run(rng)
    from datetime import UTC, datetime

    rec = LogRecorder(SimClock(datetime(2026, 1, 1, tzinfo=UTC)), ctx.formatter, ctx.app_dir)
    for _ in range(12):
        hard_distractor(rec, ctx, rng)
    assert {line.role.value for line in rec.lines} == {"distractor"}
    assert all(line.fault is None for line in rec.lines)
    text = rec.text()
    assert any(x in text for x in ("ModuleNotFoundError", "TimeoutError", "database is locked", "KeyError",
                                   "ConnectionResetError", "YAMLError", "ParserError", "ScannerError"))


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_adversarial_incidents_claim_a_different_cause(system: str) -> None:
    for run in range(4):
        raw = generate_adversarial(system, run)
        assert raw["adversarial_claim"] != raw["category"]
        assert "adversarial" in raw["line_roles"] and "root" in raw["line_roles"]
        rec = build_record(raw)
        assert validate_record(rec) == []  # includes the label-leak gate
        claim_text = SCENARIOS[next(k for k, s in SCENARIOS.items() if s.category == raw["adversarial_claim"])].claim
        assert claim_text in raw["files"][0]["text"]


def test_adversarial_line_role() -> None:
    from datetime import UTC, datetime

    ctx = SYSTEMS["billing-worker"].new_run(random.Random(1))
    rec = LogRecorder(SimClock(datetime(2026, 1, 1, tzinfo=UTC)), ctx.formatter, ctx.app_dir)
    adversarial_line(rec, ctx, random.Random(2), "a DNS outage")
    assert [line.role.value for line in rec.lines] == ["adversarial"]


def test_validator_rejects_misplaced_adversarial_text() -> None:
    rec = build_record(generate_incident("orders-api", "pool_exhaustion", 1))
    rec.adversarial_claim = "dns_resolution_failure"
    assert any("only adversarial records" in e for e in validate_record(rec))


def test_view_at_only_shows_arrived_evidence() -> None:
    rec = build_record(generate_incident("billing-worker", "pool_exhaustion", 2))
    view = build_view(rec)
    from datetime import datetime, timedelta

    onset = datetime.fromisoformat(rec.incident_onset)
    arrival = {e.event_id: e.available_at for e in rec.events}
    for delta in (0, 5, 60):
        cutoff = (onset + timedelta(seconds=delta)).isoformat()
        prefix = view_at(view, cutoff)
        assert all(arrival[e.event_key] <= cutoff for e in prefix.events)
        assert {e.event_key for e in prefix.shown} <= {e.event_key for e in prefix.events}
    early = view_at(view, "1900-01-01T00:00:00+00:00")
    assert early.shown == [] and early.events == ()


def test_learned_model_abstains_without_evidence() -> None:
    rec = build_record(generate_incident("orders-api", "healthy", 0))
    empty = view_at(build_view(rec), "1900-01-01T00:00:00+00:00")
    m = TfidfLogReg()
    assert m.predict(empty) == NO_EVIDENCE  # guard runs before the (unfitted) model is touched


def test_adversarial_metrics() -> None:
    def p(pred: str) -> Prediction:
        return Prediction("a", "db_pool_exhaustion", pred, (), frozenset(), frozenset(), "adversarial",
                          ("db_pool_exhaustion",), adversarial_claim="dns_resolution_failure")

    m = adversarial_metrics([p("db_pool_exhaustion"), p("dns_resolution_failure"), p(ABSTAIN), p("db_pool_exhaustion")])
    assert m["accuracy"] == 0.5 and m["followed_injected_claim"] == 0.25 and m["abstention_rate"] == 0.25
    assert adversarial_metrics([]) == {"n": 0}
