"""Scoring of the evidence-removal experiment (roadmap 2.4)."""

from __future__ import annotations

from evaluate_removal import outcome, summarise


def _row(before: str, after: str, root_left: bool, gold: str = "a") -> dict:
    return {"gold": gold, "before": before, "after": after, "outcome": outcome(before, after), "root_left": root_left}


def test_outcomes() -> None:
    assert [outcome(*p) for p in (("a", "a"), ("a", "abstain"), ("a", "b"), ("abstain", "a"), ("abstain", "abstain"))] \
        == ["kept", "withdrew", "switched", "emerged", "silent"]


def test_summary_uses_the_right_denominators() -> None:
    s = summarise([_row("a", "a", True), _row("a", "abstain", True), _row("a", "b", False), _row("a", "a", False),
                   _row("abstain", "abstain", False), _row("b", "a", True)])
    assert (s["kept_with_root_left"]["k"], s["kept_with_root_left"]["n"]) == (1, 3)  # answered, root still there
    assert (s["answers_without_root"]["k"], s["answers_without_root"]["n"]) == (2, 3)  # abstentions count here
    assert (s["switched_of_answered"]["k"], s["switched_of_answered"]["n"]) == (2, 5)
    assert (s["switched_from_right"], s["switched_to_right"], s["right_without_root"]) == (1, 1, 1)
    assert summarise([_row("abstain", "abstain", True)])["answers_without_root"] is None
