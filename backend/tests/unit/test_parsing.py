from __future__ import annotations

from datetime import UTC, datetime

from app.events.normalizer import normalize_records
from app.ingestion.pipeline import process_upload
from app.parsers.log_parser import parse_log_text
from app.parsers.timestamps import find_timestamp

REF = datetime(2026, 11, 25, tzinfo=UTC)


def test_iso_timestamp_with_offset_normalised_to_utc() -> None:
    ts = find_timestamp("2026-11-25T12:00:00.250+02:00 ERROR boom")
    assert ts is not None
    assert ts.value == datetime(2026, 11, 25, 10, 0, 0, 250000, tzinfo=UTC)
    assert ts.timezone_assumed is False


def test_naive_timestamp_flags_assumed_timezone() -> None:
    ts = find_timestamp("2026-11-25 10:00:00,123 INFO ok")
    assert ts is not None and ts.timezone_assumed is True


def test_syslog_and_time_only_flag_assumed_date() -> None:
    assert find_timestamp("Nov 25 10:00:00 host app[12]: x", reference_date=REF).date_assumed
    t = find_timestamp("10:00:04 api timeout", reference_date=REF)
    assert t is not None and t.value.hour == 10 and t.date_assumed


def test_impossible_dates_do_not_fail_the_upload() -> None:
    ref = datetime(2026, 3, 1, tzinfo=UTC)
    assert find_timestamp("Feb 29 10:00:00 host app: boom", reference_date=ref) is None
    assert find_timestamp('1.2.3.4 - - [31/Feb/2026:10:00:00 +0000] "GET / HTTP/1.1" 500 1') is None
    text = b"Feb 29 10:00:00 host app: boom\nFeb 28 10:00:01 host app: ok\n"
    assert process_upload("a.log", text, max_bytes=10_000, start_index=1, reference_date=ref).events


def test_syslog_date_after_reference_is_last_year() -> None:
    new_year = datetime(2027, 1, 1, 0, 5, tzinfo=UTC)
    assert find_timestamp("Dec 31 23:59:58 host app: x", reference_date=new_year).value.year == 2026
    assert find_timestamp("Jan  1 00:00:01 host app: x", reference_date=new_year).value.year == 2027
    assert find_timestamp("Nov 25 10:00:00 host app: x", reference_date=REF).value.year == REF.year


def test_text_line_fields() -> None:
    [rec] = parse_log_text(
        "api-1  | 2026-11-25 10:00:04 ERROR request_id=abc123 trace_id=t-9 "
        "sqlalchemy.exc.OperationalError: connection refused ECONNREFUSED",
        reference_date=REF,
    )
    assert rec.service == "api"
    assert rec.severity == "ERROR"
    assert rec.request_id == "abc123"
    assert rec.trace_id == "t-9"
    assert rec.error_class == "sqlalchemy.exc.OperationalError"
    assert rec.error_code == "ECONNREFUSED"


def test_postgres_levels() -> None:
    log, fatal, prose = parse_log_text(
        "db-1 | 2026-11-25 10:00:01.002 UTC [77] LOG:  database system is ready\n"
        "db-1 | 2026-11-25 10:02:12.300 UTC [91] FATAL:  sorry, too many clients already\n"
        "2026-11-25 10:00:03 the audit log: rotated",
        reference_date=REF,
    )
    assert log.severity == "INFO" and log.timezone_assumed is False
    assert fatal.severity == "CRITICAL"
    assert prose.severity is None  # lower-case "log:" in prose is not a level


def test_json_line_fields() -> None:
    [rec] = parse_log_text(
        '{"timestamp": "2026-11-25T10:00:06Z", "level": "error", "service": "api", '
        '"message": "HTTP 503 upstream unavailable", "request_id": "r1", "path": "/orders"}'
    )
    assert rec.severity == "ERROR" and rec.service == "api" and rec.request_id == "r1"
    assert rec.error_code == "503"
    assert rec.attributes == {"path": "/orders"}
    assert rec.occurred_at == datetime(2026, 11, 25, 10, 0, 6, tzinfo=UTC)


def test_python_traceback_attached_to_error_line_with_line_span() -> None:
    text = "\n".join([
        "2026-11-25 10:00:00 INFO app starting",
        "2026-11-25 10:00:01 ERROR app unhandled exception",
        "Traceback (most recent call last):",
        '  File "/app/main.py", line 10, in <module>',
        "    connect()",
        "psycopg.OperationalError: connection to server failed",
        "2026-11-25 10:00:02 INFO app shutting down",
    ])
    recs = parse_log_text(text, reference_date=REF)
    assert len(recs) == 3
    err = recs[1]
    assert (err.line_start, err.line_end) == (2, 6)
    assert err.error_class == "psycopg.OperationalError"
    assert err.stack_trace is not None and "main.py" in err.stack_trace


def test_compose_prefixed_traceback_stays_with_its_record() -> None:
    text = "\n".join([
        "api-1     | 2026-11-25 10:00:01,000 ERROR app query failed",
        "api-1     | Traceback (most recent call last):",
        'api-1     |   File "/app/db.py", line 3, in run',
        "api-1     |     conn.execute(q)",
        "worker-1  | 2026-11-25 10:00:01,100 INFO app tick",
        "api-1     | sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: orders",
        "api-1     | [SQL: SELECT id FROM orders LIMIT 1]",
        "api-1     | (Background on this error at: https://sqlalche.me/e/21/e3q8)",
        "api-1     | 2026-11-25 10:00:02,000 INFO app next request",
    ])
    recs = parse_log_text(text, reference_date=REF)
    assert [r.service for r in recs] == ["api", "worker", "api"]
    err = recs[0]
    assert err.error_class == "sqlalchemy.exc.OperationalError"
    assert (err.line_start, err.line_end) == (1, 8)  # interleaved worker line does not break it
    assert "[SQL: SELECT id FROM orders LIMIT 1]" in (err.stack_trace or "")


def test_pydantic_validation_detail_attached() -> None:
    text = "\n".join([
        "[2026-11-25T10:00:00.000Z] [ERROR] [inventory] failed to load settings",
        "Traceback (most recent call last):",
        '  File "/app/settings.py", line 9, in load',
        "pydantic_core._pydantic_core.ValidationError: 1 validation error for Settings",
        "database_url",
        "  Field required [type=missing, input_value={}, input_type=dict]",
        "[2026-11-25T10:00:01.000Z] [CRITICAL] [inventory] Application startup failed. Exiting.",
    ])
    first, second = parse_log_text(text)
    assert (first.line_start, first.line_end) == (1, 6)
    assert first.service == "inventory" and first.message == "failed to load settings"
    assert second.severity == "CRITICAL" and second.message == "Application startup failed. Exiting."


def test_chained_exception_is_one_record() -> None:
    text = "\n".join([
        "2026-11-25 10:00:00 ERROR app query failed",
        "Traceback (most recent call last):",
        '  File "/app/db.py", line 3, in run',
        "sqlite3.OperationalError: no such table: orders",
        "",
        "The above exception was the direct cause of the following exception:",
        "",
        "Traceback (most recent call last):",
        '  File "/app/api.py", line 9, in handler',
        "sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) no such table: orders",
        "[SQL: SELECT id FROM orders LIMIT 1]",
        "2026-11-25 10:00:01 INFO app next",
    ])
    first, second = parse_log_text(text, reference_date=REF)
    assert (first.line_start, first.line_end) == (1, 11)
    assert first.error_class == "sqlalchemy.exc.OperationalError"  # outermost exception wins
    assert second.message == "app next"


def test_logfmt_lines() -> None:
    line, prose = parse_log_text(
        'time=2026-11-25T10:00:06.120Z level=error service=inventory msg="stock check failed status=503" '
        "request_id=abc123\n"
        "2026-11-25 10:00:07 INFO app path=/x took=3ms",
    )
    assert line.severity == "ERROR" and line.service == "inventory" and line.request_id == "abc123"
    assert line.message == "stock check failed status=503" and line.error_code == "503"
    assert line.occurred_at == datetime(2026, 11, 25, 10, 0, 6, 120000, tzinfo=UTC)
    assert prose.severity == "INFO"  # ordinary text with a few k=v pairs is not mistaken for logfmt


def test_orphan_traceback_becomes_own_record() -> None:
    text = "Traceback (most recent call last):\n  File \"x.py\", line 1\nValueError: bad"
    [rec] = parse_log_text(text)
    assert rec.message == "ValueError: bad" and rec.error_class == "ValueError"
    assert (rec.line_start, rec.line_end) == (1, 3)


def test_dedup_preserves_frequency_and_lines() -> None:
    lines = [f"2026-11-25 10:00:0{i} WARNING db pool exhausted" for i in range(4)]
    lines.append("2026-11-25 10:00:05 ERROR api HTTP 503")
    events = normalize_records(parse_log_text("\n".join(lines), reference_date=REF), source_file="a.log")
    assert [e.event_key for e in events] == ["E0001", "E0002"]
    assert events[0].occurrence_count == 4
    assert (events[0].line_start, events[0].line_end) == (1, 4)
    assert events[0].attributes["duplicate_lines"] == [2, 3, 4]


def test_templates_group_variable_messages() -> None:
    text = "\n".join([
        "2026-11-25 10:00:00 ERROR api timeout after 3000ms to 10.0.0.5:5432",
        "2026-11-25 10:00:01 INFO api ok",
        "2026-11-25 10:00:02 ERROR api timeout after 5000ms to 10.0.0.6:5432",
    ])
    events = normalize_records(parse_log_text(text, reference_date=REF), source_file="a.log")
    assert events[0].template_id == events[2].template_id
    assert events[0].template_id != events[1].template_id


def test_event_keys_continue_from_start_index() -> None:
    p = process_upload("b.log", b"2026-11-25 10:00:00 ERROR x\n", max_bytes=1000, start_index=42)
    assert p.events[0].event_key == "E0042"


def test_pipeline_redacts_before_parsing_and_keeps_line_numbers() -> None:
    raw = (
        b"2026-11-25 10:00:00 INFO api start\n"
        b"2026-11-25 10:00:01 ERROR api cannot connect postgresql://u:SECRETPW@db:5432/x\n"
    )
    p = process_upload("app.log", raw, max_bytes=10_000)
    assert "SECRETPW" not in p.redaction.text
    assert all("SECRETPW" not in e.message for e in p.events)
    assert p.events[1].line_start == 2
    assert p.redaction.text.split("\n")[1].endswith("u:[REDACTED:connection_password]@db:5432/x")


def test_config_files_are_stored_but_not_parsed_into_events() -> None:
    p = process_upload("settings.yaml", b"database:\n  host: db\n  password: abc12345\n", max_bytes=1000)
    assert p.events == []
    assert "abc12345" not in p.redaction.text
