"""Real fault execution. Every function performs an operation that genuinely fails on this host and
returns the exception raised by the real library. Nothing here fabricates an error message.

Safety: only localhost sockets, temporary SQLite files and in-process imports are used. The DNS fault
resolves a name under the reserved ``.invalid`` TLD (RFC 2606), which can never exist.
"""

from __future__ import annotations

import importlib
import os
import socket
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
import yaml
from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from failure_lab import probes


@dataclass
class FaultOutcome:
    exc: BaseException
    details: dict[str, Any] = field(default_factory=dict)


def _expect_failure(fn: Callable[[], object], **live: Any) -> BaseException:
    """The real exception ``fn`` raises. ``live`` names the resources it used, for the evidence probes."""
    start = time.perf_counter()
    try:
        fn()
    except BaseException as exc:  # noqa: BLE001 - we want the real exception, whatever it is
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        probes.notify(time.perf_counter() - start, live, exc)
        return exc
    raise RuntimeError("fault injection did not fail")  # the lab must never record a fake failure


def pool_exhaustion(pool_size: int) -> FaultOutcome:
    """Hold every pooled connection, then ask for one more (SQLAlchemy QueuePool, SQLite backend)."""
    with tempfile.TemporaryDirectory() as tmp:
        engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'app.db')}", poolclass=sa.pool.QueuePool,
                                  pool_size=pool_size, max_overflow=0, pool_timeout=0.05)
        held = [engine.connect() for _ in range(pool_size)]
        try:
            exc = _expect_failure(engine.connect, engine=engine, deadline_s=0.05)
        finally:
            for c in held:
                c.close()
            engine.dispose()
    return FaultOutcome(exc, {"pool_size": pool_size})


def missing_table(table: str) -> FaultOutcome:
    """Query a table that the (unmigrated) schema does not contain."""
    engine = sa.create_engine("sqlite://")
    def run() -> None:
        with engine.connect() as conn:
            conn.execute(sa.text(f"SELECT id FROM {table} LIMIT 1"))  # noqa: S608 - table name from lab params
    exc = _expect_failure(run, engine=engine, schema={table: ()})
    engine.dispose()
    return FaultOutcome(exc, {"table": table})


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def database_not_listening(timeout: float = 0.3) -> FaultOutcome:
    """Connect to a local port with nothing listening (on Windows this times out rather than refusing)."""
    port = _closed_port()
    exc = _expect_failure(lambda: socket.create_connection(("127.0.0.1", port), timeout=timeout),
                          db_address=("127.0.0.1", port), deadline_s=timeout)
    return FaultOutcome(exc, {"port": port})


def dns_failure(hostname: str) -> FaultOutcome:
    assert hostname.endswith(".invalid")
    return FaultOutcome(_expect_failure(lambda: socket.getaddrinfo(hostname, 5432), hosts=(hostname,)),
                        {"hostname": hostname})


def port_in_use() -> FaultOutcome:
    first = socket.socket()
    first.bind(("127.0.0.1", 0))
    first.listen()
    second = socket.socket()
    try:
        exc = _expect_failure(lambda: second.bind(first.getsockname()), listen_address=first.getsockname())
    finally:
        second.close()
        first.close()
    return FaultOutcome(exc, {})


def upstream_timeout(timeout: float = 0.05) -> FaultOutcome:
    """A dependency accepts the connection but never answers."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    client = socket.create_connection(server.getsockname(), timeout=timeout)
    try:
        exc = _expect_failure(lambda: client.recv(1024), addresses=(server.getsockname(),), deadline_s=timeout)
    finally:
        client.close()
        server.close()
    return FaultOutcome(exc, {"timeout_s": timeout})


def connection_reset() -> FaultOutcome:
    """The peer aborts the connection (RST via SO_LINGER=0)."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    server.settimeout(2)  # accept() can't hang if the client never got through

    def abort() -> None:
        try:
            conn, _ = server.accept()
        except OSError:
            return
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, (1).to_bytes(2, "little") + (0).to_bytes(2, "little")
                        if os.name == "nt" else (1).to_bytes(4, "little") + (0).to_bytes(4, "little"))
        conn.close()

    t = threading.Thread(target=abort)
    t.start()
    client = socket.socket()
    client.settimeout(1)

    def run() -> None:
        # On Linux the RST can arrive while connect() is still finishing; it is the same real reset either way.
        client.connect(server.getsockname())
        t.join()
        client.sendall(b"ping")
        client.recv(1024)

    try:
        exc = _expect_failure(run, addresses=(server.getsockname(),), deadline_s=1)
    finally:
        t.join()
        client.close()
        server.close()
    return FaultOutcome(exc, {})


def missing_env_var(var: str) -> FaultOutcome:
    settings_cls = type(
        "Settings", (BaseSettings,),
        {"__annotations__": {var.lower(): str}, "model_config": SettingsConfigDict(env_prefix="")},
    )
    os.environ.pop(var, None)
    exc = _expect_failure(settings_cls, required_env=(var,))
    assert isinstance(exc, ValidationError)
    return FaultOutcome(exc, {"variable": var})


def invalid_yaml(document: str) -> FaultOutcome:
    def parse() -> object:
        return yaml.safe_load(document)

    return FaultOutcome(_expect_failure(parse, parse_config=parse), {})


def invalid_setting_type(var: str, value: str) -> FaultOutcome:
    settings_cls = type("Settings", (BaseSettings,), {"__annotations__": {var.lower(): int}})
    os.environ[var] = value
    try:
        exc = _expect_failure(settings_cls, required_env=(var,), integer_env=(var,))
    finally:
        os.environ.pop(var, None)
    return FaultOutcome(exc, {"variable": var, "value": value})


def missing_module(module: str) -> FaultOutcome:
    return FaultOutcome(_expect_failure(lambda: importlib.import_module(module), modules=(module,)), {"module": module})


def missing_symbol(module: str, symbol: str) -> FaultOutcome:
    """``from module import symbol`` where the installed version lacks the symbol (real ImportError)."""
    assert module.isidentifier() or all(p.isidentifier() for p in module.split("."))
    assert symbol.isidentifier()
    code = compile(f"from {module} import {symbol}", "<app>", "exec")
    exc = _expect_failure(lambda: exec(code, {}), modules=(module,),  # noqa: S102
                          required_api=((module, symbol),))
    return FaultOutcome(exc, {"module": module, "symbol": symbol})


# ---------------------------------------------------------------- v0.2 variants (different real libraries)
def sqlite_unopenable() -> FaultOutcome:
    """Database file path whose directory does not exist (database unreachable)."""
    with tempfile.TemporaryDirectory() as tmp:
        engine = sa.create_engine(f"sqlite:///{os.path.join(tmp, 'missing-volume', 'app.db')}")
        exc = _expect_failure(lambda: engine.connect().close(), engine=engine)
        engine.dispose()
    return FaultOutcome(exc, {})


def missing_column(table: str, column: str) -> FaultOutcome:
    """Table exists but a newer migration adding a column was not applied."""
    engine = sa.create_engine("sqlite://")

    def run() -> None:
        with engine.connect() as conn:
            conn.execute(sa.text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
            conn.execute(sa.text(f"SELECT {column} FROM {table}"))  # noqa: S608 - lab-controlled identifiers

    exc = _expect_failure(run, engine=engine, schema={table: (column,)})
    engine.dispose()
    return FaultOutcome(exc, {"table": table, "column": column})


def _silent_server() -> socket.socket:
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    return server


def http_dns_failure(hostname: str) -> FaultOutcome:
    import httpx

    assert hostname.endswith(".invalid")
    return FaultOutcome(_expect_failure(lambda: httpx.get(f"http://{hostname}/v1/status", timeout=2),
                                        hosts=(hostname,), deadline_s=2),
                        {"hostname": hostname})


def http_read_timeout(path: str) -> FaultOutcome:
    import httpx

    server = _silent_server()
    try:
        url = f"http://127.0.0.1:{server.getsockname()[1]}{path}"
        exc = _expect_failure(lambda: httpx.get(url, timeout=0.1), addresses=(server.getsockname(),), deadline_s=0.1)
    finally:
        server.close()
    return FaultOutcome(exc, {"path": path})


def http_connection_reset(path: str) -> FaultOutcome:
    import httpx

    server = _silent_server()

    def abort() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, (1).to_bytes(2, "little") + (0).to_bytes(2, "little")
                        if os.name == "nt" else (1).to_bytes(4, "little") + (0).to_bytes(4, "little"))
        conn.close()

    t = threading.Thread(target=abort)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.getsockname()[1]}{path}"
        exc = _expect_failure(lambda: httpx.get(url, timeout=1), addresses=(server.getsockname(),), deadline_s=1)
    finally:
        t.join()
        server.close()
    return FaultOutcome(exc, {"path": path})


def env_key_error(var: str) -> FaultOutcome:
    os.environ.pop(var, None)
    return FaultOutcome(_expect_failure(lambda: os.environ[var], required_env=(var,)), {"variable": var})


def invalid_json_config(document: str) -> FaultOutcome:
    import json

    def parse() -> object:
        return json.loads(document)

    return FaultOutcome(_expect_failure(parse, parse_config=parse), {})


def invalid_toml_config(document: str) -> FaultOutcome:
    import tomllib

    def parse() -> object:
        return tomllib.loads(document)

    return FaultOutcome(_expect_failure(parse, parse_config=parse), {})


def missing_distribution(name: str) -> FaultOutcome:
    import importlib.metadata

    return FaultOutcome(_expect_failure(lambda: importlib.metadata.version(name), distributions=(name,)),
                        {"distribution": name})


# ---------------------------------------------------------------- v0.4: shared-exception variants
def http_connect_timeout(path: str) -> FaultOutcome:
    """A dependency host that never completes the TCP handshake (nothing listening; Windows times out)."""
    import httpx

    port = _closed_port()
    url = f"http://127.0.0.1:{port}{path}"
    exc = _expect_failure(lambda: httpx.get(url, timeout=0.2), addresses=(("127.0.0.1", port),), deadline_s=0.2)
    return FaultOutcome(exc, {"path": path})


def config_key_error(key: str) -> FaultOutcome:
    """A required key missing from a parsed configuration mapping (same KeyError type as os.environ)."""
    config: dict[str, object] = {"server": {"port": 8000}, "logging": {"level": "info"}}
    return FaultOutcome(_expect_failure(lambda: config[key], config=config, required_sections=(key,)), {"key": key})


def sqlite_locked() -> FaultOutcome:
    """Write while another connection holds an exclusive lock (sqlite 'database is locked')."""
    import sqlite3

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "jobs.db")
        holder = sqlite3.connect(path)
        holder.execute("CREATE TABLE jobs (id INTEGER)")
        holder.commit()
        holder.execute("BEGIN EXCLUSIVE")
        waiter = sqlite3.connect(path, timeout=0.05)
        try:
            exc = _expect_failure(lambda: waiter.execute("INSERT INTO jobs VALUES (1)"))
        finally:
            waiter.close()
            holder.rollback()
            holder.close()
    return FaultOutcome(exc, {})


# ---------------------------------------------------------------- v0.6: calibration-system-only variants
# Each is used by no other system, so the calibration system sees exception types and tracebacks
# that are absent from both training and test_ood.
def insert_unknown_column(table: str, column: str) -> FaultOutcome:
    """Write path of a missing migration: INSERT into a column that does not exist."""
    engine = sa.create_engine("sqlite://")

    def run() -> None:
        with engine.connect() as conn:
            conn.execute(sa.text(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY)"))
            conn.execute(sa.text(f"INSERT INTO {table} (id, {column}) VALUES (1, 1)"))  # noqa: S608

    exc = _expect_failure(run, engine=engine, schema={table: (column,)})
    engine.dispose()
    return FaultOutcome(exc, {"table": table, "column": column})


def asyncio_connect_timeout(timeout: float = 0.3) -> FaultOutcome:
    """Async client connecting to a database port with nothing listening."""
    import asyncio

    port = _closed_port()

    async def connect() -> None:
        await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout)

    return FaultOutcome(_expect_failure(lambda: asyncio.run(connect()), db_address=("127.0.0.1", port),
                                        deadline_s=timeout), {"port": port})


def urllib_dns_failure(hostname: str) -> FaultOutcome:
    import urllib.request

    assert hostname.endswith(".invalid")
    return FaultOutcome(_expect_failure(lambda: urllib.request.urlopen(f"http://{hostname}/status", timeout=2),  # noqa: S310
                                        hosts=(hostname,), deadline_s=2),
                        {"hostname": hostname})


def urllib_read_timeout(path: str) -> FaultOutcome:
    import urllib.request

    server = _silent_server()
    try:
        url = f"http://127.0.0.1:{server.getsockname()[1]}{path}"
        exc = _expect_failure(lambda: urllib.request.urlopen(url, timeout=0.1).read(),  # noqa: S310
                              addresses=(server.getsockname(),), deadline_s=0.1)
    finally:
        server.close()
    return FaultOutcome(exc, {"path": path})


def remote_disconnected(path: str) -> FaultOutcome:
    """The peer accepts the request and closes the connection without responding."""
    import urllib.request

    server = _silent_server()

    def close_after_request() -> None:
        conn, _ = server.accept()
        conn.recv(4096)
        conn.close()

    t = threading.Thread(target=close_after_request)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.getsockname()[1]}{path}"
        exc = _expect_failure(lambda: urllib.request.urlopen(url, timeout=1).read(),  # noqa: S310
                              addresses=(server.getsockname(),), deadline_s=1)
    finally:
        t.join()
        server.close()
    return FaultOutcome(exc, {"path": path})


def env_int_conversion(var: str) -> FaultOutcome:
    """``int(os.environ.get(VAR))`` with the variable unset."""
    os.environ.pop(var, None)
    return FaultOutcome(_expect_failure(lambda: int(os.environ.get(var)), required_env=(var,)), {"variable": var})  # type: ignore[arg-type]


def invalid_ini_config(document: str) -> FaultOutcome:
    import configparser

    def parse() -> object:
        return configparser.ConfigParser().read_string(document)

    return FaultOutcome(_expect_failure(parse, parse_config=parse), {})


def removed_api(module: str, attribute: str) -> FaultOutcome:
    """Calling an API that the installed library version no longer has."""
    mod = importlib.import_module(module)
    return FaultOutcome(_expect_failure(lambda: getattr(mod, attribute), modules=(module,),
                                        required_api=((module, attribute),)),
                        {"module": module, "attribute": attribute})


def memory_exhaustion() -> FaultOutcome:
    """Request an impossible allocation; the allocator refuses immediately (no memory is consumed)."""
    return FaultOutcome(_expect_failure(lambda: bytearray(10**15)), {})
