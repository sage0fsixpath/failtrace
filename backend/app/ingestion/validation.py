"""Upload validation: safe filenames, allowed types, size limits, binary rejection, decoding."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from pathlib import PurePosixPath, PureWindowsPath

from charset_normalizer import from_bytes

# extension -> evidence kind
ALLOWED_EXTENSIONS: dict[str, str] = {
    ".log": "log",
    ".txt": "log",
    ".out": "log",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
    ".json": "json",
    ".csv": "csv",
    ".yaml": "config",
    ".yml": "config",
    ".toml": "config",
    ".ini": "config",
    ".cfg": "config",
    ".conf": "config",
    ".env": "config",
}
LOG_LIKE_KINDS = {"log", "jsonl", "json"}

_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._ -]+")
_MAX_FILENAME = 120


class UploadRejected(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class ValidatedUpload:
    filename: str
    kind: str
    text: str
    encoding: str
    size_bytes: int
    sha256: str


def safe_filename(raw: str | None) -> str:
    """Reduce a client-supplied name to a harmless display basename.

    Storage never uses this name as a path; it is only shown to users.
    """
    name = raw or "upload.txt"
    # Take the last component under both POSIX and Windows separators.
    name = PureWindowsPath(PurePosixPath(name).name).name
    name = unicodedata.normalize("NFKC", name)
    # Leading dots are kept (".env" is meaningful); trailing dots/spaces are not.
    name = _UNSAFE_CHARS.sub("_", name).strip(" ").rstrip(".")
    if not name or set(name) <= {"_", "."}:
        name = "upload.txt"
    if len(name) > _MAX_FILENAME:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: _MAX_FILENAME - len(ext) - 1] + dot + ext) if dot else name[:_MAX_FILENAME]
    return name


def detect_kind(filename: str) -> str:
    lower = filename.lower()
    if lower == ".env" or lower.endswith(".env"):
        return "config"
    suffix = "." + lower.rsplit(".", 1)[-1] if "." in lower else ""
    kind = ALLOWED_EXTENSIONS.get(suffix)
    if kind is None:
        raise UploadRejected("unsupported_type", f"Unsupported file type '{suffix or 'none'}'")
    return kind


def _looks_binary(data: bytes) -> bool:
    sample = data[:8192]
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):  # UTF-16 with BOM: NULs are expected
        return False
    if b"\x00" in sample:
        return True
    control = sum(1 for b in sample if b < 9 or 13 < b < 32)
    return bool(sample) and control / len(sample) > 0.10


def decode_text(data: bytes) -> tuple[str, str]:
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if data.startswith(bom):
            return data.decode(enc), enc
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass
    best = from_bytes(data).best()
    if best is None or best.encoding is None:
        raise UploadRejected("undecodable", "Could not detect a text encoding")
    return str(best), best.encoding


def validate_upload(filename: str | None, data: bytes, *, max_bytes: int) -> ValidatedUpload:
    name = safe_filename(filename)
    kind = detect_kind(name)
    if len(data) == 0:
        raise UploadRejected("empty_file", "File is empty")
    if len(data) > max_bytes:
        raise UploadRejected("too_large", f"File exceeds the {max_bytes}-byte limit")
    if _looks_binary(data):
        raise UploadRejected("binary_content", "File content is not text")
    text, encoding = decode_text(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return ValidatedUpload(
        filename=name,
        kind=kind,
        text=text,
        encoding=encoding,
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
