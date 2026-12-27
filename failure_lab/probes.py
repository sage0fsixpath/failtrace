"""Real evidence probes (roadmap 2.1): what would each requestable artifact actually show?

MED assumed that an artifact shows a fault with probability 0.9 when the scenario design says it
discriminates the cause, and 0.1 otherwise. Here nine artifacts are collected for real, while the
injected fault is still live: ``faults._expect_failure`` hands the live resources (engine, address,
variable, document...) to ``notify``, and every probe runs a generic check on them. A resource the
fault does not involve is replaced by a healthy one, so false alarms are measured too.

A probe never sees the scenario, the cause or the exception. A probe that itself errors counts as
"shows a fault": the person collecting that artifact would see the error.

Not measurable in this in-process lab, so left out instead of guessed: ``container_restart_history``
(no containers), ``database_server_logs`` (SQLite has no server), ``upstream_logs`` (the lab's
upstreams write none) and ``memory_usage`` (the memory fault is a refused allocation that uses none).
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

import sqlalchemy as sa

UNMEASURED = ("container_restart_history", "database_server_logs", "memory_usage", "upstream_logs")
# (elapsed seconds, live resources, the exception) -> {name: shows a fault}
Collector = Callable[[float, dict[str, Any], BaseException], dict[str, bool]]
_SINK: ContextVar[tuple[Collector, list[dict[str, bool]]] | None] = ContextVar("failtrace_lab_probe_sink", default=None)


@contextmanager
def observing(collector: Collector | None = None) -> Iterator[list[dict[str, bool]]]:
    """Collect one ``{artifact: shows_fault}`` dict per fault injected inside the block. The default
    collector runs the probes, which never see the exception."""
    sink: list[dict[str, bool]] = []
    token = _SINK.set((collector or (lambda elapsed_s, live, exc: collect(elapsed_s, live)), sink))
    try:
        yield sink
    finally:
        _SINK.reset(token)


def notify(elapsed_s: float, live: dict[str, Any], exc: BaseException) -> None:
    observer = _SINK.get()
    if observer is not None:
        collector, sink = observer
        sink.append(collector(elapsed_s, live, exc))


def _connect(address: tuple[str, int]) -> None:
    socket.create_connection(address, timeout=0.3).close()


def _pool_metrics(live: dict[str, Any], elapsed_s: float) -> bool:
    """Every connection the pool may open is checked out."""
    pool = live["engine"].pool
    if not isinstance(pool, sa.pool.QueuePool):
        return False
    return pool.checkedout() >= pool.size() + pool._max_overflow


def _pool_config(live: dict[str, Any], elapsed_s: float) -> bool:
    """The configured pool has no room to grow (the lab's exhausted pools all use max_overflow=0)."""
    pool = live["engine"].pool
    return isinstance(pool, sa.pool.QueuePool) and pool._max_overflow == 0


def _migrations(live: dict[str, Any], elapsed_s: float) -> bool:
    """Expected tables / columns compared with the real schema; errors if the database is unreachable."""
    if "db_address" in live:
        _connect(live["db_address"])
    inspector = sa.inspect(live["engine"])
    for table, columns in live["schema"].items():
        if not inspector.has_table(table) or set(columns) - {c["name"] for c in inspector.get_columns(table)}:
            return True
    return False


def _ports(live: dict[str, Any], elapsed_s: float) -> bool:
    """The service's own port can be bound, and the configured database port is listening."""
    with socket.socket() as s:
        s.bind(live["listen_address"])
    if "db_address" in live:
        _connect(live["db_address"])
    return False


def _network(live: dict[str, Any], elapsed_s: float) -> bool:
    """Resolve every configured host and open a TCP connection to every configured address."""
    for host in live["hosts"]:
        socket.getaddrinfo(host, 80)
    for address in (*live["addresses"], *([live["db_address"]] if "db_address" in live else [])):
        _connect(address)
    return False


def _env_presence(live: dict[str, Any], elapsed_s: float) -> bool:
    """Names only, never values."""
    return any(name not in os.environ for name in live["required_env"])


def _config_snapshot(live: dict[str, Any], elapsed_s: float) -> bool:
    """Config files parse, required sections exist, integer settings that are set hold integers."""
    live["parse_config"]()
    if set(live["required_sections"]) - set(live["config"]):
        return True
    return any(not os.environ[name].isdigit() for name in live["integer_env"] if name in os.environ)


def _dependencies(live: dict[str, Any], elapsed_s: float) -> bool:
    """Every required package is installed. A list of versions can't say an installed one is too old."""
    for dist in live["distributions"]:
        importlib.metadata.version(dist)
    return any(importlib.util.find_spec(m) is None for m in live["modules"])


def _traces(live: dict[str, Any], elapsed_s: float) -> bool:
    """The failing operation's span ran into its own deadline."""
    return live["deadline_s"] is not None and elapsed_s >= 0.9 * live["deadline_s"]


PROBES: dict[str, Callable[[dict[str, Any], float], bool]] = {
    "configuration_snapshot": _config_snapshot,
    "db_connection_metrics": _pool_metrics,
    "dependency_versions": _dependencies,
    "environment_variable_presence": _env_presence,
    "migration_logs": _migrations,
    "network_connectivity": _network,
    "pool_configuration": _pool_config,
    "service_port_configuration": _ports,
    "trace_samples": _traces,
}


def collect(elapsed_s: float, live: dict[str, Any]) -> dict[str, bool]:
    """Run every probe on the live fault resources, with healthy stand-ins for the rest."""
    engine = sa.create_engine("sqlite://", poolclass=sa.pool.QueuePool, pool_size=5, max_overflow=10)
    server = socket.socket()
    try:
        server.bind(("127.0.0.1", 0))
        server.listen()
        state: dict[str, Any] = {
            "engine": engine, "schema": {}, "listen_address": ("127.0.0.1", 0), "hosts": ("localhost",),
            "addresses": (server.getsockname(),), "required_env": ("PATH",), "integer_env": (),
            "parse_config": lambda: None, "config": {}, "required_sections": (),
            "distributions": ("sqlalchemy",), "modules": ("json",), "deadline_s": None, **live,
        }
        out = {}
        for artifact, probe in PROBES.items():
            try:
                out[artifact] = probe(state, elapsed_s)
            except Exception:  # noqa: BLE001 - a collection error is itself what the user would see
                out[artifact] = True
        return out
    finally:
        server.close()
        engine.dispose()
