"""SLM answers are scored only after the product verifier (evaluation/evaluate_slm.py)."""

from __future__ import annotations

import json

from evaluate_slm import verified_answer, visible_ids

from app.inference.slm_prompt import format_answer, render_prompt
from baselines.pipeline import ABSTAIN, build_view
from failure_lab.generate import generate_incident
from ftdataset.build import build_record


def _case():
    rec = build_record(generate_incident("orders-api", "pool_exhaustion", 0))
    view = build_view(rec)
    prompt = render_prompt(view.shown, environment=rec.environment, line_counts=view.line_counts)
    return rec, view, visible_ids(prompt.user)


def test_supported_answer_keeps_category_and_valid_citations() -> None:
    rec, view, visible = _case()
    gold = sorted(set(rec.supporting_evidence) & visible)
    v = verified_answer(format_answer(abstain=False, causes=[(rec.root_cause_category, gold)]), view, visible)
    assert v["predicted"] == rec.root_cause_category and v["evidence"] == frozenset(gold)
    assert v["removed"] == 0 and not v["forced_abstain"]


def test_citations_outside_the_prompt_are_removed_and_force_abstention() -> None:
    rec, view, visible = _case()
    hidden = sorted({e.event_key for e in view.events} - visible)[:1] or ["E9999"]
    answer = format_answer(abstain=False, causes=[(rec.root_cause_category, [*hidden, "E9999"])])
    v = verified_answer(answer, view, visible)
    assert v["predicted"] == ABSTAIN and v["forced_abstain"] and v["removed"] == v["cited"]


def test_unusable_output_counts_as_abstention() -> None:
    _, view, visible = _case()
    v = verified_answer("The root cause is the database.", view, visible)
    assert v["predicted"] == ABSTAIN and not v["parse_ok"]
    v = verified_answer(json.dumps({"abstain": False, "causes": [{"category": "made_up", "evidence": ["E0001"]}]}),
                        view, visible)
    assert v["predicted"] == ABSTAIN and v["parse_ok"]
