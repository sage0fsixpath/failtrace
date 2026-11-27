"""Turn parsed records into normalised events with stable keys and frequency-preserving dedup."""

from __future__ import annotations

from collections.abc import Sequence

from app.events.untrusted import annotate as annotate_untrusted
from app.parsers.log_parser import RawRecord
from app.parsers.templates import TemplateExtractor
from app.schemas.events import NormalizedEvent


def format_event_key(index: int) -> str:
    return f"E{index:04d}"


def normalize_records(
    records: Sequence[RawRecord],
    *,
    source_file: str,
    start_index: int = 1,
    extractor: TemplateExtractor | None = None,
    dedup_consecutive: bool = True,
) -> list[NormalizedEvent]:
    """Normalise records from one file.

    Event keys continue from ``start_index`` so keys stay stable when MED appends new evidence
    files to an existing incident. Consecutive records with the same template, service,
    severity and message are collapsed into one event whose ``occurrence_count`` and
    ``line_end`` reflect every occurrence; first/last timestamps are kept in ``attributes``.
    """
    extractor = extractor or TemplateExtractor()
    # Two passes: mine all templates first so each event gets its final template text.
    cluster_ids = [extractor.add(r.message) for r in records]

    events: list[NormalizedEvent] = []
    next_index = start_index
    for record, cluster_id in zip(records, cluster_ids, strict=True):
        template = extractor.template_for(cluster_id)
        template_id = TemplateExtractor.stable_id(template)
        prev = events[-1] if events else None
        if (
            dedup_consecutive
            and prev is not None
            and prev.template_id == template_id
            and prev.service == record.service
            and prev.severity == record.severity
            and prev.message == record.message
            and record.stack_trace is None
            and prev.stack_trace is None
        ):
            prev.occurrence_count += 1
            prev.line_end = record.line_end
            prev.attributes.setdefault("duplicate_lines", []).append(record.line_start)
            if record.occurred_at is not None:
                prev.attributes["last_occurred_at"] = record.occurred_at.isoformat()
            continue

        attributes = dict(record.attributes)
        event = NormalizedEvent(
                event_key=format_event_key(next_index),
                source_file=source_file,
                line_start=record.line_start,
                line_end=record.line_end,
                occurred_at=record.occurred_at,
                timestamp_raw=record.timestamp_raw,
                timezone_assumed=record.timezone_assumed,
                severity=record.severity,
                service=record.service,
                request_id=record.request_id,
                trace_id=record.trace_id,
                process_id=record.process_id,
                thread_id=record.thread_id,
                error_class=record.error_class,
                error_code=record.error_code,
                template_id=template_id,
                template=template,
                message=record.message,
                stack_trace=record.stack_trace,
                attributes=attributes,
            )
        annotate_untrusted(event)  # user-controlled spans / injection suspicion, message unchanged
        events.append(event)
        next_index += 1
    return events
