"""Hybrid deterministic log parser: structured JSON, regex field extraction, multiline grouping.

Produces :class:`RawRecord` objects that keep their exact source line span. Template mining and
stable identifiers are assigned later by :mod:`app.events.normalizer`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.parsers.timestamps import find_timestamp, parse_timestamp_value

SEVERITY_ALIASES = {
    "trace": "DEBUG", "debug": "DEBUG", "dbug": "DEBUG",
    "info": "INFO", "information": "INFO", "notice": "INFO",
    # PostgreSQL message levels
    "log": "INFO", "detail": "INFO", "hint": "INFO", "statement": "INFO",
    "warn": "WARNING", "warning": "WARNING",
    "error": "ERROR", "err": "ERROR", "eror": "ERROR",
    "critical": "CRITICAL", "crit": "CRITICAL", "fatal": "CRITICAL", "panic": "CRITICAL",
    "emerg": "CRITICAL", "alert": "CRITICAL",
}
SEVERITY_RANK = {"DEBUG": 0, "INFO": 1, "WARNING": 2, "ERROR": 3, "CRITICAL": 4}

_LEVEL = re.compile(
    r"(?:^|[\s\[|(:])(?P<lvl>TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|CRITICAL|CRIT|FATAL|PANIC)"
    r"(?=[\s\]|):]|$)"
    # PostgreSQL's LOG/DETAIL/HINT/STATEMENT only count as levels when upper-case and followed by ':'
    r"|(?:^|[\s\]])(?P<pglvl>(?-i:LOG|DETAIL|HINT|STATEMENT))(?=:)",
    re.IGNORECASE,
)
# docker compose prefix: "api-1  | message" or "api_1 | message"
_COMPOSE_PREFIX = re.compile(r"^(?P<svc>[a-z0-9][a-z0-9_.-]{0,62}?)(?:[-_]\d+)?\s+\|\s?(?P<rest>.*)$")
_BRACKET_SERVICE = re.compile(r"\[(?P<svc>[a-z][a-z0-9_.-]{1,62})\]")
_KV = re.compile(r"\b(?P<k>request[_-]?id|req[_-]?id|trace[_-]?id|span[_-]?id|pid|tid|thread|service)"
                 r"[=:]\s*\"?(?P<v>[A-Za-z0-9._:/-]{1,128})", re.IGNORECASE)
_PID_BRACKET = re.compile(r"\b[a-zA-Z_][\w.-]*\[(?P<pid>\d{1,7})\]:")
_ERROR_CLASS = re.compile(
    r"\b(?P<cls>(?:[a-z_][\w]*\.)*[A-Z][A-Za-z0-9_]*(?:Error|Exception|Timeout|Refused|Failure|Fault))\b"
)
_HTTP_STATUS = re.compile(
    r"(?:HTTP/\d(?:\.\d)?\"?\s+|\bstatus(?:_code)?[=: ]+|\bHTTP\s+|\"\s)(?P<code>[1-5]\d{2})\b",
    re.IGNORECASE,
)
_ERRNO = re.compile(r"\b(?P<code>E(?:CONNREFUSED|CONNRESET|TIMEDOUT|HOSTUNREACH|NOTFOUND|ADDRINUSE|ACCES|NOMEM))\b")
_SQLSTATE = re.compile(r"\b(?:SQLSTATE|sqlstate|pgcode)[\s=:\[]*(?P<code>[0-9A-Z]{5})\b")
_LOGFMT_PAIR = re.compile(r'(?P<k>[A-Za-z_][\w.]*)=(?:"(?P<q>(?:[^"\\]|\\.)*)"|(?P<v>[^\s"]*))')
_LOGFMT_LINE = re.compile(r'^(?:[A-Za-z_][\w.]*=(?:"(?:[^"\\]|\\.)*"|[^\s"]*)\s*){3,}$')
_TRACEBACK_START = re.compile(r"^\s*Traceback \(most recent call last\):")
_EXC_FINAL = re.compile(
    r"^(?P<cls>(?:[A-Za-z_][\w]*\.)*[A-Za-z_][\w]*(?:Error|Exception|Exit|Interrupt|Warning)?)"
    r"(?::\s*(?P<msg>.*))?$"
)
_CONTINUATION = re.compile(r"^(?:\s+\S|\s*at\s|\s*File \"|\s*\.\.\.|\s*Caused by:|\s*During handling)")

_JSON_TS_KEYS = ("timestamp", "@timestamp", "time", "ts", "datetime", "asctime", "date")
_JSON_LEVEL_KEYS = ("level", "severity", "levelname", "log.level", "lvl")
_JSON_MSG_KEYS = ("message", "msg", "event", "log", "text")
_JSON_SERVICE_KEYS = ("service", "service.name", "app", "application", "logger", "name", "component")
_JSON_REQUEST_KEYS = ("request_id", "requestId", "req_id", "http.request_id", "correlation_id")
_JSON_TRACE_KEYS = ("trace_id", "traceId", "trace.id", "otelTraceID")


@dataclass
class RawRecord:
    line_start: int
    line_end: int
    message: str
    occurred_at: datetime | None = None
    timestamp_raw: str | None = None
    timezone_assumed: bool = False
    severity: str | None = None
    service: str | None = None
    request_id: str | None = None
    trace_id: str | None = None
    process_id: str | None = None
    thread_id: str | None = None
    error_class: str | None = None
    error_code: str | None = None
    stack_lines: list[str] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)

    @property
    def stack_trace(self) -> str | None:
        return "\n".join(self.stack_lines) if self.stack_lines else None


def normalize_severity(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, int):  # python logging numeric levels
        return {10: "DEBUG", 20: "INFO", 30: "WARNING", 40: "ERROR", 50: "CRITICAL"}.get(value)
    return SEVERITY_ALIASES.get(str(value).strip().lower())


def _first(d: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
        # dotted lookup
        if "." in k:
            cur: Any = d
            for part in k.split("."):
                cur = cur.get(part) if isinstance(cur, dict) else None
            if cur not in (None, ""):
                return cur
    return None


def _extract_codes(record: RawRecord, text: str) -> None:
    if record.error_class is None and (m := _ERROR_CLASS.search(text)):
        record.error_class = m["cls"]
    if record.error_code is None:
        for pattern in (_SQLSTATE, _ERRNO, _HTTP_STATUS):
            if m := pattern.search(text):
                record.error_code = m["code"]
                break


def _parse_json_line(obj: dict[str, Any], line_no: int, reference: datetime | None) -> RawRecord:
    msg = _first(obj, _JSON_MSG_KEYS)
    record = RawRecord(line_no, line_no, str(msg) if msg is not None else json.dumps(obj, sort_keys=True))
    ts_value = _first(obj, _JSON_TS_KEYS)
    if ts_value is not None:
        parsed = parse_timestamp_value(ts_value)
        if parsed:
            record.occurred_at = parsed
            record.timestamp_raw = str(ts_value)[:64]
            if isinstance(ts_value, str):
                found = find_timestamp(ts_value, search_limit=None)
                record.timezone_assumed = bool(found and found.timezone_assumed)
    record.severity = normalize_severity(_first(obj, _JSON_LEVEL_KEYS))
    svc = _first(obj, _JSON_SERVICE_KEYS)
    record.service = str(svc)[:120] if svc is not None else None
    rid = _first(obj, _JSON_REQUEST_KEYS)
    record.request_id = str(rid)[:128] if rid is not None else None
    tid = _first(obj, _JSON_TRACE_KEYS)
    record.trace_id = str(tid)[:128] if tid is not None else None
    exc = obj.get("exc_info") or obj.get("exception") or obj.get("stack_trace") or obj.get("error.stack")
    if isinstance(exc, str) and exc:
        record.stack_lines = exc.split("\n")
        if m := _EXC_FINAL.match(record.stack_lines[-1].strip()):
            record.error_class = m["cls"]
    known = set(_JSON_TS_KEYS + _JSON_LEVEL_KEYS + _JSON_MSG_KEYS + _JSON_SERVICE_KEYS
                + _JSON_REQUEST_KEYS + _JSON_TRACE_KEYS)
    record.attributes = {k: v for k, v in obj.items() if k not in known and isinstance(v, (str, int, float, bool))}
    _extract_codes(record, record.message + " " + " ".join(str(v) for v in record.attributes.values()))
    return record


def _parse_text_line(line: str, line_no: int, reference: datetime | None) -> RawRecord:
    service: str | None = None
    body = line
    if m := _COMPOSE_PREFIX.match(line):
        service, body = m["svc"], m["rest"]

    message = body.strip()
    record = RawRecord(line_no, line_no, message)
    if ts := find_timestamp(body, reference_date=reference):
        record.occurred_at = ts.value
        record.timestamp_raw = ts.raw
        record.timezone_assumed = ts.timezone_assumed
        if ts.date_assumed:
            record.attributes["date_assumed"] = True
        # The message excludes the leading timestamp so repeated events compare equal.
        if ts.span[0] <= 2:
            message = body[ts.span[1]:].lstrip(" ]|-,:\t")

    if m := _LEVEL.search(body[:120]):
        level_token = m["lvl"] or m["pglvl"]
        record.severity = normalize_severity(level_token)
        # Likewise drop a leading level token ("ERROR ...", "[ERROR] ...").
        lead = re.match(r"^\[?" + re.escape(level_token) + r"\]?[\s:|-]+", message)
        if lead:
            message = message[lead.end():]
    record.message = message.strip() or body.strip()

    for kv in _KV.finditer(body):
        key = kv["k"].lower().replace("-", "_")
        value = kv["v"]
        if key in ("request_id", "req_id", "reqid", "requestid"):
            record.request_id = value
        elif key in ("trace_id", "traceid"):
            record.trace_id = value
        elif key == "pid":
            record.process_id = value
        elif key in ("tid", "thread"):
            record.thread_id = value
        elif key == "service" and service is None:
            service = value
    if record.process_id is None and (m := _PID_BRACKET.search(body)):
        record.process_id = m["pid"]
    if service is None and (m := _BRACKET_SERVICE.search(body[:80])):
        candidate = m["svc"]
        if normalize_severity(candidate) is None:
            service = candidate
            # "[ts] [LEVEL] [service] message": drop the service tag from the message too.
            tag = f"[{candidate}]"
            if record.message.startswith(tag):
                record.message = record.message[len(tag):].lstrip() or record.message

    record.service = service
    _extract_codes(record, body)
    return record


def _is_continuation(line: str, in_traceback: bool) -> bool:
    if not line.strip():
        return False
    if find_timestamp(line, search_limit=40) is not None and not line.startswith((" ", "\t")):
        return False
    if _COMPOSE_PREFIX.match(line):
        return False
    return bool(_CONTINUATION.match(line)) or in_traceback


def parse_log_text(text: str, *, reference_date: datetime | None = None) -> list[RawRecord]:
    """Parse log text into records; multiline stack traces are attached to their owning record.

    docker compose prefixes every output line (``api-1  | ...``), including traceback lines, and
    interleaves containers. Continuation state is therefore kept per source (compose service, or the
    unprefixed stream), so a traceback stays with its record even when another container's line
    lands in the middle. Such a record's ``line_start..line_end`` span can then include foreign
    lines; those lines are still their own events. Exception detail printed after a traceback's
    final line (pydantic validation details, SQLAlchemy ``[SQL: ...]``) stays attached while lines
    carry no timestamp.
    """
    records: list[RawRecord] = []
    states: dict[str | None, _SourceState] = {}
    last_ts = reference_date

    for line_no, raw_line in enumerate(text.split("\n"), start=1):
        prefix_service: str | None = None
        line = raw_line
        if m := _COMPOSE_PREFIX.match(raw_line):
            prefix_service, line = m["svc"], m["rest"]
        st = states.setdefault(prefix_service, _SourceState())
        if not line.strip():
            # Blank lines occur inside chained tracebacks; the next line decides whether we continue.
            continue

        stripped = line.lstrip()
        if stripped.startswith("{") and stripped.rstrip().endswith("}"):
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError:
                obj = None
            if isinstance(obj, dict):
                st.current = _parse_json_line(obj, line_no, last_ts)
                if prefix_service and st.current.service is None:
                    st.current.service = prefix_service
                records.append(st.current)
                st.in_traceback = st.after_traceback = False
                last_ts = st.current.occurred_at or last_ts
                continue

        if _LOGFMT_LINE.match(stripped):
            # logfmt (key=value pairs, quoted values): same field mapping as structured JSON logs.
            fields = {m["k"]: (m["q"] if m["q"] is not None else m["v"]) for m in _LOGFMT_PAIR.finditer(stripped)}
            if {"msg", "message", "level", "lvl"} & fields.keys():
                st.current = _parse_json_line(fields, line_no, last_ts)
                records.append(st.current)
                st.in_traceback = st.after_traceback = False
                last_ts = st.current.occurred_at or last_ts
                continue

        if _TRACEBACK_START.match(line):
            # A traceback belongs to this source's preceding error record (logger.exception);
            # otherwise it becomes its own record.
            def can_own(rec: RawRecord | None) -> bool:
                return rec is not None and rec.severity in (None, "ERROR", "CRITICAL") and not rec.stack_lines

            if st.current is not None and st.after_traceback:
                # Chained exception ("The above exception was the direct cause of ..."): same record.
                st.current.stack_lines.append(line.strip())
                st.current.line_end = line_no
                st.in_traceback, st.after_traceback = True, False
                continue
            if not can_own(st.current) and records and records[-1].line_end == line_no - 1 and can_own(records[-1]):
                # Pasted output often drops the compose prefix on traceback lines: attach to the
                # record on the immediately preceding line, whatever its source.
                st.current = records[-1]
            owner_ok = can_own(st.current)
            if not owner_ok:
                st.current = RawRecord(line_no, line_no, "Traceback (most recent call last):",
                                       severity="ERROR", service=prefix_service)
                records.append(st.current)
            assert st.current is not None
            st.current.stack_lines.append(line.strip())
            st.current.line_end = line_no
            st.in_traceback, st.after_traceback = True, False
            continue

        trailing_detail = st.after_traceback and find_timestamp(line, search_limit=40) is None
        if st.current is not None and (trailing_detail or _is_continuation(line, st.in_traceback)):
            cur = st.current
            cur.stack_lines.append(line.rstrip())
            cur.line_end = line_no
            # The final line of a Python traceback names the exception.
            if st.in_traceback and not line.startswith((" ", "\t")):
                if m := _EXC_FINAL.match(line.strip()):
                    cur.error_class = m["cls"]
                    if cur.message.startswith("Traceback"):
                        cur.message = line.strip()
                st.in_traceback, st.after_traceback = False, True
            continue

        st.in_traceback = st.after_traceback = False
        st.current = _parse_text_line(raw_line, line_no, last_ts)
        records.append(st.current)
        last_ts = st.current.occurred_at or last_ts

    return records


@dataclass
class _SourceState:
    current: RawRecord | None = None
    in_traceback: bool = False
    after_traceback: bool = False
