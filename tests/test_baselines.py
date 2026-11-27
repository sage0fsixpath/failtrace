from __future__ import annotations

import pytest

from baselines.classical import THRESHOLDS, SvdBoosting, TfidfLogReg, event_text
from baselines.pipeline import ABSTAIN, build_view
from baselines.rule_based import RuleBasedMethod
from failure_lab.generate import generate_incident, make_incomplete
from failure_lab.scenarios import SCENARIOS
from failure_lab.systems import SYSTEMS
from ftdataset.build import build_record
from ftdataset.quality import QualityReport, assign_families
from ftdataset.split import assign_splits
from metrics.rca_metrics import Prediction, expected_calibration_error


@pytest.fixture(scope="module")
def views():
    raws = [generate_incident(s, sc, run) for s in ("orders-api", "billing-worker") for sc in SCENARIOS
            for run in range(6)]
    raws += [make_incomplete(r) for r in raws if not r["abstain"] and r["provenance"]["run"] == 0]
    records = [build_record(r) for r in raws]
    assign_families(records, QualityReport())
    assign_splits(records, {n for n, s in SYSTEMS.items() if s.holdout})
    out = {"train": [], "validation": [], "test": []}
    for r in records:
        out[r.split].append(build_view(r))
    return out


def test_views_only_expose_selected_evidence(views) -> None:
    v = views["train"][0]
    assert {e.event_key for e in v.shown} <= {e.event_id for e in v.record.events}


def test_event_text_masks_numbers_ids_and_lab_hostnames() -> None:
    from app.schemas.events import NormalizedEvent

    e = NormalizedEvent(event_key="E0001", source_file="f", line_start=1, line_end=1, severity="ERROR",
                        message="could not resolve host orders-db.invalid after 3 tries id=deadbeefcafe1234")
    text = event_text(e)
    assert ".invalid" not in text and "3" not in text and "deadbeef" not in text
    assert "HOSTNAME" in text and "NUM" in text and "HEXID" in text


def test_tfidf_logreg_fit_predict_and_evidence(views) -> None:
    m = TfidfLogReg()
    info = m.fit(views["train"], views["validation"])
    assert info["C"] in TfidfLogReg.C_GRID and info["abstain_threshold"] in THRESHOLDS
    for v in views["test"]:
        out = m.predict(v)
        assert out.predicted == ABSTAIN or out.predicted in m.classes
        assert ABSTAIN not in out.ranked
        assert out.evidence <= {e.event_key for e in v.shown}
        assert len(out.evidence) <= TfidfLogReg.EVIDENCE_TOP_K
        assert 0.0 <= out.confidence <= 1.0 and out.top_label in m.classes
        if out.predicted == ABSTAIN:
            assert out.evidence == frozenset()


def test_tfidf_logreg_is_deterministic(views) -> None:
    a, b = TfidfLogReg(), TfidfLogReg()
    a.fit(views["train"], views["validation"])
    b.fit(views["train"], views["validation"])
    assert [a.predict(v) for v in views["test"]] == [b.predict(v) for v in views["test"]]


def test_svd_boosting_does_not_cite_evidence(views, monkeypatch) -> None:
    monkeypatch.setattr(SvdBoosting, "GRID", ((16, 0.1),))
    m = SvdBoosting()
    m.fit(views["train"], views["validation"])
    assert m.cites_evidence is False
    assert all(m.predict(v).evidence == frozenset() for v in views["test"])


def test_rule_based_method_needs_no_training(views) -> None:
    m = RuleBasedMethod()
    assert m.fit([], [])["trained"] is False
    out = m.predict(views["test"][0])
    assert out.confidence is None and out.top_label is None


def test_expected_calibration_error() -> None:
    def p(gold: str, top: str, conf: float) -> Prediction:
        return Prediction("i", gold, top, (top,), frozenset(), frozenset(), top_label=top, confidence=conf)

    perfect = [p("a", "a", 1.0)] * 4
    assert expected_calibration_error(perfect) == pytest.approx(0.0)
    overconfident = [p("a", "b", 0.9)] * 4  # always wrong at 90% confidence
    assert expected_calibration_error(overconfident) == pytest.approx(0.9)
    no_probabilities = [Prediction("i", "a", "a", (), frozenset(), frozenset())]
    assert expected_calibration_error(no_probabilities) is None
