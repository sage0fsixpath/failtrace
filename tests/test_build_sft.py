"""Gold answers for FailTrace-SLM fine-tuning (training/build_sft.py). No tokenizer needed."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))

from build_sft import gold_answer  # noqa: E402

from app.inference.slm_prompt import parse_answer, render_prompt  # noqa: E402
from baselines.pipeline import build_view  # noqa: E402
from failure_lab.generate import generate_incident, generate_multi_fault, make_incomplete  # noqa: E402
from ftdataset.build import build_record  # noqa: E402


def _prompt(rec):
    view = build_view(rec)
    return render_prompt(view.shown, environment=rec.environment, line_counts=view.line_counts)


def test_fault_answer_cites_only_gold_evidence_present_in_prompt() -> None:
    rec = build_record(generate_incident("orders-api", "pool_exhaustion", 0))
    prompt = _prompt(rec)
    answer, status = gold_answer(rec, prompt.shown_keys)
    parsed = parse_answer(answer)
    assert status == "answer" and parsed["abstain"] is False
    cause = parsed["causes"][0]
    assert cause["category"] == "db_pool_exhaustion"
    assert cause["evidence"] and set(cause["evidence"]) <= set(rec.supporting_evidence) & set(prompt.shown_keys)
    assert all(f"{k} " in prompt.user for k in cause["evidence"])  # every cited id is visible to the model
    assert "db_pool_exhaustion" not in parsed["alternatives"]


def test_no_citable_evidence_means_no_training_answer() -> None:
    rec = build_record(generate_incident("orders-api", "pool_exhaustion", 0))
    assert gold_answer(rec, ()) == (None, "primary_evidence_not_in_prompt")


def test_abstain_answers_for_healthy_and_incomplete() -> None:
    healthy = build_record(generate_incident("orders-api", "healthy", 0))
    answer, status = gold_answer(healthy, _prompt(healthy).shown_keys)
    assert status == "abstain" and json.loads(answer)["abstain"] is True and json.loads(answer)["causes"] == []

    incomplete = build_record(make_incomplete(generate_incident("orders-api", "pool_exhaustion", 0)))
    answer, _ = gold_answer(incomplete, _prompt(incomplete).shown_keys)
    parsed = json.loads(answer)
    assert parsed["abstain"] is True and parsed["missing"]  # tells the responder what to collect


def test_multi_fault_answer_lists_both_causes() -> None:
    rec = build_record(generate_multi_fault("orders-api", 0))
    answer, status = gold_answer(rec, _prompt(rec).shown_keys)
    cats = [c["category"] for c in json.loads(answer)["causes"]]
    assert status == "answer"
    assert cats == [rec.root_cause_category, *(a.category for a in rec.additional_root_causes)]
