"""Instrumentation templates (roadmap 2.5): small signals an application can add itself.

Each template is ordinary code a service could paste, and the lab runs exactly this code on its real
faults, so what is recommended is what was measured (``evaluation/recommend_instrumentation.py``).
A template only says that something happened. It does not know the scenario or the cause.
"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any


def _chain(exc: BaseException | None) -> Iterator[BaseException]:
    """The exception and everything it was raised from; HTTP clients wrap the socket error."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def dropped_by_peer(exc: BaseException) -> bool:
    """An established connection was reset or closed by the other side."""
    return any(isinstance(e, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)) for e in _chain(exc))


def allocation_refused(exc: BaseException) -> bool:
    return any(isinstance(e, MemoryError) for e in _chain(exc))


def missing_api(required: tuple[tuple[str, str], ...]) -> list[str]:
    """Names from ``required`` (module, attribute) that the installed versions do not provide."""
    missing = []
    for module, name in required:
        try:
            getattr(importlib.import_module(module), name)
        except Exception:  # noqa: BLE001 - some libraries raise their own error for a removed name
            missing.append(f"{module}.{name}")
    return missing


@dataclass(frozen=True)
class Template:
    signal: str
    cause: str  # root cause category it is meant to make visible
    code: tuple[Any, ...]  # the functions to copy
    where: str
    limit: str


TEMPLATES = (
    Template("peer_drop_counter", "network_failure", (_chain, dropped_by_peer),
             "Where calls to a dependency fail: when dropped_by_peer(exc) is true, increment a counter labelled with "
             "the dependency's name.",
             "Harmless resets count too, such as a client leaving a keep-alive connection. Compare with the usual "
             "rate, and do not count inbound connections."),
    Template("allocation_failure_counter", "memory_exhaustion", (_chain, allocation_refused),
             "In the job or request error handler: when allocation_refused(exc) is true, increment a counter and log "
             "the process memory and its limit.",
             "Sees only a MemoryError inside Python. A process killed by the kernel or container runtime (OOM kill) "
             "never gets to run this code; use the container restart reason for that."),
    Template("api_contract_check", "dependency_incompatibility", (missing_api,),
             "At startup, before importing the application: call missing_api with the library names the application "
             "uses and log every missing one.",
             "Checks only the names listed, and only that they exist, not that they still behave the same."),
)


def signals(live: dict[str, Any], exc: BaseException) -> dict[str, bool]:
    """Every template run on one real failure."""
    return {"peer_drop_counter": dropped_by_peer(exc), "allocation_failure_counter": allocation_refused(exc),
            "api_contract_check": bool(missing_api(live.get("required_api", ())))}
