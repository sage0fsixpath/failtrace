"""Simulated application systems. Each system has two log-format variants, and every run draws its
own service names, endpoints, background services and distractors (``RunContext``).

``inventory-svc`` is reserved as the system-level holdout (FT-OOD); it is never used for training.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from failure_lab.recorder import LogRecorder, Role
from failure_lab.vocab import pick

Formatter = Callable[[datetime, str, str, str, dict[str, str], list[str] | None], list[str]]


def _ms_ts(at: datetime, sep: str = " ", frac_sep: str = ",", z: bool = False) -> str:
    return at.strftime(f"%Y-%m-%d{sep}%H:%M:%S") + f"{frac_sep}{at.microsecond // 1000:03d}" + ("Z" if z else "")


# ---------------------------------------------------------------- formats
def compose_text(at, level, service, message, fields, tb):
    """docker compose output: every line, including traceback lines, carries the service prefix."""
    name = f"{service}-1"
    prefix = name + " " * max(2, 14 - len(name)) + "| "  # compose pads the name column, always >= 1 space
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return [f"{prefix}{_ms_ts(at)} {level} app {message}{extra}", *(f"{prefix}{line}" for line in (tb or []))]


def loguru_text(at, level, service, message, fields, tb):
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return [f"{_ms_ts(at, frac_sep='.')} | {level:<8} | {service}:handle:{40 + len(message) % 60} - {message}{extra}",
            *(tb or [])]


def plain_json(at, level, service, message, fields, tb):
    rec = {"timestamp": _ms_ts(at, "T", ".", True), "level": level.lower(), "service": service, "message": message,
           **fields}
    if tb:
        rec["exc_info"] = "\n".join(tb)
    return [json.dumps(rec)]


def structlog_json(at, level, service, message, fields, tb):
    rec = {"event": message, "level": level.lower(), "logger": service, "timestamp": _ms_ts(at, "T", ".", True),
           **fields}
    if tb:
        rec["exception"] = "\n".join(tb)
    return [json.dumps(rec)]


def bracket_text(at, level, service, message, fields, tb):
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return [f"[{_ms_ts(at, 'T', '.', True)}] [{level}] [{service}] {message}{extra}", *(tb or [])]


def logfmt_text(at, level, service, message, fields, tb):
    def q(v: str) -> str:
        return f'"{v}"' if (" " in v or '"' in v or "=" in v) else v

    kv = [f"time={_ms_ts(at, 'T', '.', True)}", f"level={level.lower()}", f"service={service}",
          f'msg="{message.replace(chr(34), chr(39))}"', *(f"{k}={q(v)}" for k, v in fields.items())]
    return [" ".join(kv), *(tb or [])]


def pylog_text(at, level, service, message, fields, tb):
    """Python logging '%(asctime)s %(name)s %(levelname)s %(message)s' (calibration system only)."""
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    return [f"{_ms_ts(at)} {service.replace('-', '.')} {level} {message}{extra}", *(tb or [])]


def syslog_text(at, level, service, message, fields, tb):
    """BSD-syslog style lines (calibration system only)."""
    extra = "".join(f" {k}={v}" for k, v in fields.items())
    pid = 4000 + len(service) * 37
    return [f"{at.strftime('%b %d %H:%M:%S')} catalog-host {service}[{pid}]: {level} {message}{extra}",
            *(tb or [])]


# ---------------------------------------------------------------- systems
@dataclass(frozen=True)
class SystemProfile:
    name: str
    app_dir: str
    framework: str
    formats: tuple[tuple[str, Formatter, str], ...]  # (variant name, formatter, file name)
    main_services: tuple[str, ...]
    edge_services: tuple[str, ...]
    aux_services: tuple[str, ...]
    holdout: bool = False  # test_ood system (held-out vocabulary)
    calibration: bool = False  # calibration-only system (its own vocabulary); never trained or tested on

    def new_run(self, rng: random.Random) -> RunContext:
        variant, formatter, file_name = rng.choice(self.formats)
        return RunContext(self, variant, formatter, file_name, rng.choice(self.main_services),
                          rng.choice(self.edge_services), rng.sample(self.aux_services, rng.randint(0, 2)))


@dataclass
class RunContext:
    """Per-run surface choices; scenarios use it exactly like a system profile."""

    profile: SystemProfile
    format_variant: str
    formatter: Formatter
    file_name: str
    main_service: str
    edge_service: str
    aux: Sequence[str]
    _paths: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return self.profile.name

    @property
    def app_dir(self) -> str:
        return self.profile.app_dir

    def request_line(self, rec: LogRecorder, rng: random.Random, role: Role = Role.BACKGROUND,
                     status: int = 200, after: float | None = None) -> None:
        gap = after if after is not None else rng.uniform(0.05, 2.0)
        ms = rng.randint(3, 180)
        level = "INFO" if status < 500 else "ERROR"
        name = self.profile.name
        if name == "orders-api":
            paths = ["/orders", "/orders/{id}", "/health", "/orders/search", "/carts/{id}", "/checkout",
                     "/customers/{id}/orders", "/metrics"]
            path = rng.choice(paths).replace("{id}", str(rng.randint(1, 99999)))
            method = rng.choice(["POST", "PUT"]) if path in ("/orders", "/checkout") else "GET"
            rec.log(level, self.main_service, f'"{method} {path} HTTP/1.1" {status} {ms}ms', role, after=gap,
                    request_id=f"r-{rng.randrange(16**8):08x}")
        elif name == "billing-worker":
            job = rng.randint(10_000, 999_999)
            kind = rng.choice(["charge", "refund", "invoice.render", "dunning.email", "ledger.sync"])
            msg = (f"job {job} {kind} completed in {ms}ms" if status < 500 else f"job {job} {kind} failed")
            rec.log(level, self.main_service, msg, role, after=gap, job_id=str(job))
        elif name == "catalog-svc":
            item = rng.randint(1, 500_000)
            op = rng.choice(["GET /catalog/items", "GET /catalog/search", "PUT /catalog/items", "GET /catalog/facets"])
            msg = (f"{op}/{item} -> {status} ({ms} ms)" if status < 500 else f"{op}/{item} -> {status} upstream error")
            rec.log(level, self.main_service, msg, role, after=gap, trace=f"{rng.randrange(16**16):016x}")
        else:
            sku = f"SKU-{rng.randint(100, 99999)}"
            op = rng.choice(["stock check", "reserve", "release", "reindex"])
            msg = (f"{op} {sku} qty={rng.randint(0, 500)} in {ms}ms" if status < 500
                   else f"{op} {sku} failed status={status}")
            rec.log(level, self.main_service, msg, role, after=gap, request_id=f"{rng.randrange(16**12):012x}")

    def aux_line(self, rec: LogRecorder, rng: random.Random) -> None:
        if not self.aux:
            return
        svc = rng.choice(list(self.aux))
        msg = pick(
            rng,
            f"cache hit ratio {rng.uniform(0.7, 0.99):.2f} over last 60s",
            f"scheduled job cleanup-sessions completed in {rng.randint(1, 30)}s",
            f"heartbeat ok queue_depth={rng.randint(0, 40)}",
            f"metrics flushed ({rng.randint(50, 900)} series)",
            f"feature flags refreshed ({rng.randint(5, 40)} flags)",
        )
        rec.log("INFO", svc, msg, Role.BACKGROUND, after=rng.uniform(0.1, 3))

    def distractor(self, rec: LogRecorder, rng: random.Random) -> None:
        """Benign warnings/errors unrelated to any injected fault."""
        options: list[tuple[str, str, str]] = [
            ("WARNING", self.main_service, f"slow request took {rng.randint(800, 2500)}ms"),
            ("WARNING", self.main_service, f"cache miss for key product:{rng.randint(1, 999)}"),
            ("WARNING", self.main_service, "deprecated config key 'timeout' is used; use 'request_timeout'"),
            ("ERROR", self.main_service, "client disconnected before response was sent"),
            ("WARNING", self.edge_service, f"retrying request (attempt 1/3) after {rng.randint(50, 400)}ms"),
            ("ERROR", self.main_service, f"validation failed for request: field 'quantity' must be > 0 "
                                         f"(got {rng.randint(-5, 0)})"),
            ("WARNING", self.main_service, f"rate limit 80% used by client {rng.randrange(16**6):06x}"),
            ("ERROR", self.edge_service, f"TLS handshake with client {rng.randint(1, 254)}.{rng.randint(1, 254)}.x.x "
                                         "failed: unknown protocol"),
        ]
        level, svc, msg = pick(rng, *options)
        rec.log(level, svc, msg, Role.DISTRACTOR, after=rng.uniform(0.1, 1))


SYSTEMS: dict[str, SystemProfile] = {
    p.name: p
    for p in (
        SystemProfile("orders-api", "orders", "FastAPI",
                      (("compose", compose_text, "docker-compose.log"), ("loguru", loguru_text, "orders-api.log")),
                      ("api", "orders-api", "web"), ("gateway", "nginx", "edge"), ("redis", "scheduler", "metrics")),
        SystemProfile("billing-worker", "billing", "Python worker",
                      (("json", plain_json, "billing.jsonl"), ("structlog", structlog_json, "worker.ndjson")),
                      ("billing-worker", "billing", "worker"), ("scheduler", "dispatcher"),
                      ("redis", "ledger-sync", "metrics")),
        SystemProfile("inventory-svc", "inventory", "FastAPI",
                      (("bracket", bracket_text, "inventory.log"), ("logfmt", logfmt_text, "inventory.logfmt.log")),
                      ("inventory", "stock-svc"), ("gateway", "envoy"), ("cache", "indexer"), holdout=True),
        # v0.6: calibration-only system. Its own formats, services and vocabulary (vocab "calib").
        SystemProfile("catalog-svc", "catalog", "Flask",
                      (("pylog", pylog_text, "catalog.log"), ("syslog", syslog_text, "catalog-syslog.log")),
                      ("catalog-api", "catalog-web"), ("haproxy", "traefik"), ("search-indexer", "thumbnailer"),
                      calibration=True),
    )
}
