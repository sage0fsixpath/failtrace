"""Measured evidence (roadmap 2.1-2.3): probes read the live fault state, and MED can use their rates."""

from __future__ import annotations

import pytest
from evaluate_med_measured import cause_cluster_ci, measured_table, simulate, static_order
from evidence_registry import build_registry, probe_incident

from app.med.planner import ARTIFACT_COSTS, CATEGORIES, rank_requests
from failure_lab import faults
from failure_lab.generate import generate_incident
from failure_lab.probes import PROBES, UNMEASURED, observing


def _shown(fault, *args) -> set[str]:
    with observing() as sink:
        fault(*args)
    return {a for a, shows in sink[0].items() if shows}


def test_every_artifact_is_either_probed_or_declared_unmeasured() -> None:
    assert set(PROBES) | set(UNMEASURED) == set(ARTIFACT_COSTS) and not set(PROBES) & set(UNMEASURED)


@pytest.mark.parametrize(("fault", "args", "expected"), [
    (faults.memory_exhaustion, (), set()),  # involves no probed resource: every probe sees a healthy one
    (faults.missing_env_var, ("FT_TEST_VAR",), {"environment_variable_presence"}),
    (faults.invalid_setting_type, ("FT_TEST_VAR", "four"), {"configuration_snapshot"}),
    (faults.invalid_yaml, ("a: b: c\n",), {"configuration_snapshot"}),
    (faults.config_key_error, ("database",), {"configuration_snapshot"}),
    (faults.missing_column, ("orders", "status"), {"migration_logs"}),
    (faults.port_in_use, (), {"service_port_configuration"}),
    (faults.missing_module, ("ft_no_such_module",), {"dependency_versions"}),
    (faults.missing_symbol, ("json", "NoSuchThing"), set()),  # installed, so a version list looks normal
    (faults.connection_reset, (), set()),  # the TCP check still connects
])
def test_probes_see_only_the_live_fault(fault, args, expected) -> None:
    assert _shown(fault, *args) == expected


def test_probing_leaves_the_incident_unchanged() -> None:
    import hashlib

    sha, _ = probe_incident("orders-api", "pool_exhaustion", 0)
    text = generate_incident("orders-api", "pool_exhaustion", 0)["files"][0]["text"]
    assert sha == hashlib.sha256(text.encode()).hexdigest()


def _table():
    causes = ("missing_env_var", "invalid_configuration")
    signal = {"missing_env_var": "environment_variable_presence", "invalid_configuration": "configuration_snapshot"}
    return measured_table(build_registry([(c, {a: a == signal[c] for a in PROBES}) for c in causes for _ in range(20)]))


def test_measured_table_drives_choice_and_update() -> None:
    table = _table()
    assert table["environment_variable_presence"]["missing_env_var"] == pytest.approx(21 / 22)
    belief = {c: 0.5 if c in ("missing_env_var", "invalid_configuration") else 0.0 for c in CATEGORIES}
    ranked = rank_requests(belief, table=table)
    assert {c.artifact for c in ranked} == set(PROBES)  # unmeasured artifacts can't be requested
    assert {c.artifact for c in ranked[:2]} == {"environment_variable_presence", "configuration_snapshot"}
    outcome = {a: a == "configuration_snapshot" for a in PROBES}
    assert simulate("med_measured", belief, "invalid_configuration", outcome, table, [])["correct"]
    assert set(static_order(table, belief, 1)[:1]) <= {"environment_variable_presence", "configuration_snapshot"}


def test_cluster_ci_does_not_treat_repeats_of_one_cause_as_evidence() -> None:
    golds = ["a"] * 50 + ["b"] * 50
    lo, hi = cause_cluster_ci(golds, [False] * 100, [True] * 50 + [False] * 50)
    assert lo == 0.0 and hi == 1.0  # only one of two causes improved: not established
    assert cause_cluster_ci(golds, [False] * 100, [True] * 100) == (1.0, 1.0)
