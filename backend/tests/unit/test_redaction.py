from __future__ import annotations

import pytest

from app.redaction.redactor import redact

JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r_wW1gFWFOEjXk"


@pytest.mark.parametrize(
    ("line", "secret", "category"),
    [
        ("db=postgresql://app:Sup3rS3cret!@db.internal:5432/app", "Sup3rS3cret!", "connection_password"),
        (f"token {JWT}", JWT, "jwt"),
        ("Authorization: Bearer abcdefghijklmnop1234", "abcdefghijklmnop1234", "authorization_header"),
        ("aws key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE", "aws_access_key"),
        ("gh ghp_" + "a" * 36, "ghp_" + "a" * 36, "github_token"),
        ("DB_PASSWORD=hunter2hunter2", "hunter2hunter2", "secret_assignment"),
        ('{"api_key": "k-12345-abcde"}', "k-12345-abcde", "secret_assignment"),
        ("contact ops@example.com now", "ops@example.com", "email"),
    ],
)
def test_secret_is_removed(line: str, secret: str, category: str) -> None:
    result = redact(line)
    assert secret not in result.text
    assert category in {r.category for r in result.redactions}
    assert f"[REDACTED:{category}]" in result.text


def test_connection_string_keeps_host_and_user() -> None:
    result = redact("connecting to postgresql://app:pw123456@db-primary:5432/app")
    assert "db-primary:5432" in result.text
    assert "postgresql://app:" in result.text
    assert "pw123456" not in result.text


def test_line_numbers_preserved_including_private_key_block() -> None:
    text = "\n".join([
        "line one",
        "-----BEGIN RSA PRIVATE KEY-----",
        "MIIEowIBAAKCAQEAsecretmaterial",
        "-----END RSA PRIVATE KEY-----",
        "ERROR password=abc123xyz after key",
    ])
    result = redact(text)
    out = result.text.split("\n")
    assert len(out) == 5
    assert out[0] == "line one"
    assert all(line == "[REDACTED:private_key]" for line in out[1:4])
    assert out[4].startswith("ERROR password=[REDACTED:")
    assert "secretmaterial" not in result.text
    assert {r.line for r in result.redactions} == {2, 3, 4, 5}


def test_report_never_contains_secret_values() -> None:
    result = redact("password=TopSecretValue99")
    assert "TopSecretValue99" not in repr(result.report())


def test_placeholders_and_empty_values_not_redacted() -> None:
    result = redact("password= token=null secret=[REDACTED:secret_assignment]")
    assert result.redactions == ()


def test_benign_log_untouched() -> None:
    line = "2026-11-25 10:00:00 INFO api GET /health 200 in 3ms"
    assert redact(line).text == line
