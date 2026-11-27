from __future__ import annotations

import json
import re

import pytest

from failure_lab import faults
from failure_lab.generate import generate_incident, generate_multi_fault, make_incomplete
from failure_lab.recorder import neutralize_paths
from failure_lab.scenarios import SCENARIOS
from failure_lab.systems import SYSTEMS

_HOST_DETAIL = re.compile(r"[A-Za-z]:\\|\\Users\\|fde project|\.venv|Python3\d\d", re.IGNORECASE)


@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_incident_shape_and_roles(system: str, scenario: str) -> None:
    inc = generate_incident(system, scenario, 0)
    lines = inc["files"][0]["text"].rstrip("\n").split("\n")
    assert (len(lines) == len(inc["line_roles"]) == len(inc["line_times"]) == len(inc["line_available_at"])
            == len(inc["line_faults"]))
    assert all((f is not None) == (r in ("root", "effect")) for r, f in zip(inc["line_roles"], inc["line_faults"],
                                                                            strict=True))
    roles = set(inc["line_roles"])
    if SCENARIOS[scenario].abstain:
        assert "root" not in roles and "effect" not in roles
    else:
        assert "root" in roles
        onset = inc["onset_line_index"]
        assert all(r in ("background", "distractor") for r in inc["line_roles"][:onset])  # nothing leaks pre-onset
    assert all(a >= t for a, t in zip(inc["line_available_at"], inc["line_times"], strict=True))


def _decoded(text: str) -> str:
    """JSON log lines are checked on their decoded values (escaped '\\n' would look like 'n:\\')."""
    out = []
    for line in text.splitlines():
        try:
            out.extend(str(v) for v in json.loads(line).values())
        except (json.JSONDecodeError, AttributeError):
            out.append(line)
    return "\n".join(out)


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_no_host_details_leak(system: str) -> None:
    for scenario in SCENARIOS:
        text = _decoded(generate_incident(system, scenario, 3)["files"][0]["text"])
        assert not _HOST_DETAIL.search(text), (scenario, _HOST_DETAIL.search(text))


def test_generation_is_deterministic() -> None:
    for scenario in ("pool_exhaustion", "missing_env_var", "dependency_mismatch", "healthy"):
        assert generate_incident("orders-api", scenario, 5) == generate_incident("orders-api", scenario, 5)
    assert generate_multi_fault("billing-worker", 4) == generate_multi_fault("billing-worker", 4)


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_both_format_variants_are_produced_and_parse(system: str) -> None:
    from app.ingestion.pipeline import process_upload

    variants = {}
    for run in range(30):
        inc = generate_incident(system, "pool_exhaustion", run)
        variants.setdefault(inc["format_variant"], inc)
    assert set(variants) == {name for name, _, _ in SYSTEMS[system].formats}
    for inc in variants.values():
        events = process_upload(inc["files"][0]["name"], inc["files"][0]["text"].encode(), max_bytes=10**7).events
        assert all(e.severity is not None for e in events), inc["format_variant"]


@pytest.mark.parametrize("system", sorted(SYSTEMS))
def test_multi_fault_has_two_runtime_faults_with_evidence(system: str) -> None:
    for run in range(5):
        inc = generate_multi_fault(system, run)
        cats = [f["category"] for f in inc["faults"]]
        assert len(cats) == 2 and cats[0] != cats[1]
        assert all(SCENARIOS[f["scenario"]].runtime for f in inc["faults"])
        roots = {f for r, f in zip(inc["line_roles"], inc["line_faults"], strict=True) if r == "root"}
        assert roots == {0, 1}
        first_root = {f: inc["line_faults"].index(f) for f in (0, 1)}
        assert first_root[0] < first_root[1]  # fault 0 is the primary (earlier) cause


def test_incomplete_variant_removes_exactly_the_root_lines() -> None:
    base = generate_incident("orders-api", "pool_exhaustion", 2)
    inc = make_incomplete(base)
    assert "root" not in inc["line_roles"] and inc["derived_from"] == base["incident_id"]
    base_lines = base["files"][0]["text"].rstrip("\n").split("\n")
    expected = [ln for ln, r in zip(base_lines, base["line_roles"], strict=True) if r != "root"]
    assert inc["files"][0]["text"].rstrip("\n").split("\n") == expected
    assert inc["line_roles"].count("effect") == base["line_roles"].count("effect")
    with pytest.raises(ValueError):
        make_incomplete(generate_incident("orders-api", "healthy", 0))


def test_labels_never_appear_in_log_text() -> None:
    for scenario, spec in SCENARIOS.items():
        text = generate_incident("billing-worker", scenario, 2)["files"][0]["text"]
        assert f'"{spec.category}"' not in text and "root_cause" not in text and "line_roles" not in text


def test_faults_raise_real_library_exceptions() -> None:
    import sqlalchemy.exc
    import yaml
    from pydantic import ValidationError

    assert isinstance(faults.pool_exhaustion(2).exc, sqlalchemy.exc.TimeoutError)
    assert isinstance(faults.missing_table("orders").exc, sqlalchemy.exc.OperationalError)
    assert isinstance(faults.dns_failure("x.invalid").exc, OSError)
    assert isinstance(faults.port_in_use().exc, OSError)
    assert isinstance(faults.upstream_timeout().exc, TimeoutError)
    assert isinstance(faults.connection_reset().exc, ConnectionError | OSError)
    assert isinstance(faults.missing_env_var("FT_TEST_REQUIRED_VAR").exc, ValidationError)
    assert isinstance(faults.invalid_yaml("a: b: c\n").exc, yaml.YAMLError)
    assert isinstance(faults.missing_module("ft_module_that_does_not_exist").exc, ModuleNotFoundError)
    assert isinstance(faults.missing_symbol("json", "NoSuchSymbol").exc, ImportError)
    assert isinstance(faults.memory_exhaustion().exc, MemoryError)
    # v0.2 variants from other libraries
    import importlib.metadata
    import json as jsonlib
    import tomllib

    import httpx

    assert isinstance(faults.sqlite_unopenable().exc, sqlalchemy.exc.OperationalError)
    assert "no such column" in str(faults.missing_column("orders", "status").exc)
    assert isinstance(faults.http_dns_failure("x.invalid").exc, httpx.ConnectError)
    assert isinstance(faults.http_read_timeout("/v1/x").exc, httpx.ReadTimeout)
    assert isinstance(faults.http_connection_reset("/v1/x").exc, httpx.TransportError)
    assert isinstance(faults.env_key_error("FT_TEST_REQUIRED_VAR").exc, KeyError)
    assert isinstance(faults.invalid_json_config("{,}").exc, jsonlib.JSONDecodeError)
    assert isinstance(faults.invalid_toml_config("[x\n").exc, tomllib.TOMLDecodeError)
    assert isinstance(faults.missing_distribution("ft-dist-that-does-not-exist").exc,
                      importlib.metadata.PackageNotFoundError)


def test_dns_fault_refuses_real_hostnames() -> None:
    with pytest.raises(AssertionError):
        faults.dns_failure("example.com")


def test_neutral_lab_frames_do_not_identify_the_category() -> None:
    """Every neutral lab frame must look identical whatever fault produced it (v0.6 leak fix)."""
    frames = set()
    for scenario, spec in SCENARIOS.items():
        if spec.abstain:
            continue
        for run in range(4):
            text = generate_incident("orders-api", scenario, run)["files"][0]["text"]
            frames |= {line.split("|", 1)[-1].strip() for line in text.splitlines() if "app/service.py" in line}
    assert frames == {'File "/app/orders/app/service.py", line 57, in execute'}


def test_neutralize_paths() -> None:
    raw = (r'File "C:\Users\someone\proj\.venv\Lib\site-packages\sqlalchemy\pool\base.py", line 1 '
           r"and C:\Python314\Lib\json\__init__.py")
    out = neutralize_paths(raw, "orders")
    assert "C:\\" not in out and "someone" not in out
    assert "/usr/local/lib/python3/site-packages/sqlalchemy/pool/base.py" in out
    assert "/usr/local/lib/python3/json/__init__.py" in out
