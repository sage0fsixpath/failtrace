from __future__ import annotations

import pytest

from app.ingestion.validation import UploadRejected, safe_filename, validate_upload


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.log", "passwd.log"),
        ("..\\..\\windows\\system32\\evil.txt", "evil.txt"),
        ("/abs/path/app.log", "app.log"),
        ("we<i>rd|na:me?.log", "we_i_rd_na_me_.log"),
        ("", "upload.txt"),
        ("..", "upload.txt"),
        (None, "upload.txt"),
    ],
)
def test_safe_filename(raw: str | None, expected: str) -> None:
    assert safe_filename(raw) == expected


def test_long_filename_truncated_keeps_extension() -> None:
    name = safe_filename("a" * 500 + ".log")
    assert len(name) <= 120 and name.endswith(".log")


def test_rejects_unsupported_extension() -> None:
    with pytest.raises(UploadRejected) as exc:
        validate_upload("payload.exe", b"MZ", max_bytes=1000)
    assert exc.value.code == "unsupported_type"


def test_rejects_oversized() -> None:
    with pytest.raises(UploadRejected) as exc:
        validate_upload("a.log", b"x" * 2000, max_bytes=1000)
    assert exc.value.code == "too_large"


def test_rejects_binary() -> None:
    with pytest.raises(UploadRejected) as exc:
        validate_upload("a.log", b"\x00\x01\x02\x03" * 100, max_bytes=10_000)
    assert exc.value.code == "binary_content"


def test_rejects_empty() -> None:
    with pytest.raises(UploadRejected):
        validate_upload("a.log", b"", max_bytes=10)


def test_decodes_utf16_and_latin1_and_normalises_newlines() -> None:
    v16 = validate_upload("a.log", "héllo\r\nworld".encode("utf-16"), max_bytes=10_000)
    assert v16.text == "héllo\nworld"
    v1 = validate_upload("a.log", "caf\xe9 error\n".encode("latin-1") * 20, max_bytes=10_000)
    assert "café" in v1.text


def test_env_file_is_config() -> None:
    assert validate_upload(".env", b"A=1\n", max_bytes=100).kind == "config"
