"""Instrumentation templates and recommendations (roadmap 2.5)."""

from __future__ import annotations

import pytest
from recommend_instrumentation import observe, recommend, score

from failure_lab import faults
from failure_lab.instrumentation import TEMPLATES, missing_api, signals
from failure_lab.probes import PROBES, observing


@pytest.mark.parametrize(("fault", "args", "expected"), [
    (faults.connection_reset, (), {"peer_drop_counter"}),
    (faults.http_connection_reset, ("/v1/x",), {"peer_drop_counter"}),  # wrapped by the HTTP client
    (faults.remote_disconnected, ("/v1/x",), {"peer_drop_counter"}),
    (faults.http_read_timeout, ("/v1/x",), set()),
    (faults.memory_exhaustion, (), {"allocation_failure_counter"}),
    (faults.missing_symbol, ("json", "NoSuchThing"), {"api_contract_check"}),
    (faults.removed_api, ("json", "loadz"), {"api_contract_check"}),
    (faults.env_key_error, ("FT_TEST_VAR",), set()),
])
def test_templates_on_real_failures(fault, args, expected) -> None:
    with observing(lambda elapsed_s, live, exc: signals(live, exc)) as sink:
        fault(*args)
    assert {s for s, fired in sink[0].items() if fired} == expected


def test_missing_api_accepts_what_exists() -> None:
    assert missing_api((("json", "loads"), ("json", "loadz"))) == ["json.loadz"]
    # pydantic raises its own error, not AttributeError; a module that is not installed counts as missing too
    assert missing_api((("pydantic", "BaseSettings"), ("ft_no_such_module", "x"))) \
        == ["pydantic.BaseSettings", "ft_no_such_module.x"]
    assert set(signals({}, ValueError())) == {t.signal for t in TEMPLATES}


def test_observe_covers_fault_and_healthy_incidents() -> None:
    _, seen = observe(("orders-api", "memory_exhaustion", 0, False))
    assert seen["allocation_failure_counter"] and not any(seen[a] for a in PROBES)
    _, healthy = observe(("orders-api", "healthy", 0, True))
    assert not healthy["allocation_failure_counter"] and not any(healthy[a] for a in PROBES)


def _seen(**on: bool) -> dict[str, bool]:
    return {**dict.fromkeys((*PROBES, *(t.signal for t in TEMPLATES)), False), **on}


def test_recommend_and_score() -> None:
    train = [("memory_exhaustion", _seen()), ("request_timeout", _seen(trace_samples=True)),
             ("db_auth_failure", _seen()), ("unknown", _seen())]
    recs = {r["cause"]: r["signal"] for r in recommend(train)}
    assert recs == {"memory_exhaustion": "allocation_failure_counter", "db_auth_failure": None}  # visible: not listed
    held = [("memory_exhaustion", _seen(allocation_failure_counter=True)), ("memory_exhaustion", _seen()),
            ("request_timeout", _seen(allocation_failure_counter=True)), ("unknown", _seen())]
    (s,) = score(held, recommend(train))
    assert [s[k]["k"] for k in ("blind_before", "blind_after", "false_alarm_other_causes", "false_alarm_healthy")] \
        == [2, 1, 1, 0]
