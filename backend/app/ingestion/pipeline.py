"""Upload processing pipeline: validate -> redact -> parse -> normalise.

Pure function over bytes; persistence happens in the API layer. Raw bytes never leave this
function unless the caller explicitly keeps them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from app.events.normalizer import normalize_records
from app.ingestion.validation import LOG_LIKE_KINDS, ValidatedUpload, validate_upload
from app.parsers.log_parser import parse_log_text
from app.redaction.redactor import RedactionResult, redact
from app.schemas.events import NormalizedEvent


@dataclass(frozen=True)
class ProcessedUpload:
    upload: ValidatedUpload
    redaction: RedactionResult
    events: list[NormalizedEvent]

    @property
    def line_count(self) -> int:
        return self.redaction.text.count("\n") + 1


def _json_document_as_lines(text: str) -> str | None:
    """A JSON array of log objects is re-emitted one object per line (keeping it parseable).

    Line numbers then refer to array positions rather than physical lines, so we only do this
    for single-line arrays; multi-line JSON documents are treated as configuration evidence.
    """
    stripped = text.strip()
    if not stripped.startswith("[") or "\n" in stripped:
        return None
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return None
    if isinstance(data, list) and all(isinstance(x, dict) for x in data):
        return "\n".join(json.dumps(x) for x in data)
    return None


def process_upload(
    filename: str | None,
    data: bytes,
    *,
    max_bytes: int,
    start_index: int = 1,
    reference_date: datetime | None = None,
) -> ProcessedUpload:
    upload = validate_upload(filename, data, max_bytes=max_bytes)
    text = upload.text
    if upload.kind == "json" and (as_lines := _json_document_as_lines(text)) is not None:
        text = as_lines
    redaction = redact(text)

    events: list[NormalizedEvent] = []
    if upload.kind in LOG_LIKE_KINDS:
        records = parse_log_text(redaction.text, reference_date=reference_date or datetime.now(UTC))
        events = normalize_records(records, source_file=upload.filename, start_index=start_index)
    return ProcessedUpload(upload=upload, redaction=redaction, events=events)
