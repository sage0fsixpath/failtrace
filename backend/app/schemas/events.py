"""Pure data types shared by parsers, research modules and the API (no DB dependency)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NormalizedEvent(BaseModel):
    model_config = ConfigDict(frozen=False)

    event_key: str = Field(description="Stable incident-scoped identifier, e.g. E0001")
    source_file: str
    line_start: int = Field(ge=1)
    line_end: int = Field(ge=1)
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
    template_id: str | None = None
    template: str | None = None
    message: str
    stack_trace: str | None = None
    occurrence_count: int = 1
    attributes: dict[str, Any] = Field(default_factory=dict)
