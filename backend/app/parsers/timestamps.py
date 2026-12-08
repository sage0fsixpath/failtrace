"""Timestamp extraction and normalisation to timezone-aware UTC.

When the source carries no offset we assume UTC and flag ``timezone_assumed`` so that
downstream temporal reasoning (DTM) can treat cross-file ordering with appropriate caution.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1
)}

# ISO-8601-ish: 2026-11-25T10:00:00.123Z / 2026-11-25 10:00:00,123 +0200 / 2026/11/25 10:00:00
_ISO = re.compile(
    r"(?P<y>\d{4})[-/](?P<mo>\d{2})[-/](?P<d>\d{2})[T ](?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
    r"(?:[.,](?P<frac>\d{1,9}))?\s?(?P<tz>Z|UTC|[+-]\d{2}:?\d{2})?"
)
# Syslog: Nov 25 10:00:00 (no year)
_SYSLOG = re.compile(
    r"(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(?P<d>\d{1,2})\s+"
    r"(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
)
# Common Log Format: 25/Nov/2026:10:00:00 +0000
_CLF = re.compile(
    r"(?P<d>\d{2})/(?P<mon>[A-Za-z]{3})/(?P<y>\d{4}):(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
    r"\s(?P<tz>[+-]\d{4})"
)
# Time only: 10:00:00(.123)
_TIME_ONLY = re.compile(r"^\[?(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})(?:[.,](?P<frac>\d{1,6}))?\]?")


@dataclass(frozen=True)
class ParsedTimestamp:
    value: datetime
    raw: str
    span: tuple[int, int]
    timezone_assumed: bool
    date_assumed: bool = False


def _tz(text: str | None) -> tuple[timezone, bool]:
    if not text:
        return UTC, True
    if text in ("Z", "UTC"):
        return UTC, False
    sign = 1 if text[0] == "+" else -1
    digits = text[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:4]))), False


def _micro(frac: str | None) -> int:
    return int((frac or "0")[:6].ljust(6, "0"))


def parse_timestamp_value(value: str | int | float) -> datetime | None:
    """Parse a structured-log timestamp field (ISO string or epoch seconds/millis)."""
    if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\d{9,13}(\.\d+)?", value)):
        number = float(value)
        if number > 1e11:  # milliseconds
            number /= 1000.0
        return datetime.fromtimestamp(number, tz=UTC)
    found = find_timestamp(str(value), search_limit=None)
    return found.value if found else None


def find_timestamp(
    line: str, *, reference_date: datetime | None = None, search_limit: int | None = 80
) -> ParsedTimestamp | None:
    """Find the first timestamp near the start of ``line``."""
    head = line if search_limit is None else line[:search_limit]

    if m := _ISO.search(head):
        tz, assumed = _tz(m.group("tz"))
        try:
            dt = datetime(int(m["y"]), int(m["mo"]), int(m["d"]), int(m["h"]), int(m["mi"]),
                          int(m["s"]), _micro(m["frac"]), tzinfo=tz)
        except ValueError:
            return None
        return ParsedTimestamp(dt.astimezone(UTC), m.group(0).strip(), m.span(), assumed)

    if m := _CLF.search(head):
        month = _MONTHS.get(m["mon"].lower())
        if month:
            tz, _ = _tz(m["tz"])
            try:
                dt = datetime(int(m["y"]), month, int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"]), tzinfo=tz)
            except ValueError:  # impossible date (e.g. 31 Feb): no timestamp rather than a failed upload
                return None
            return ParsedTimestamp(dt.astimezone(UTC), m.group(0), m.span(), False)

    if m := _SYSLOG.search(head):
        ref = reference_date or datetime.now(UTC)
        month = _MONTHS[m["mon"].lower()]
        # syslog has no year: a date later than the reference belongs to the year before (Dec 31 seen on Jan 1)
        year = ref.year - 1 if (month, int(m["d"])) > (ref.month, ref.day + 1) else ref.year
        try:
            dt = datetime(year, month, int(m["d"]), int(m["h"]), int(m["mi"]), int(m["s"]), tzinfo=UTC)
        except ValueError:  # e.g. Feb 29 against a non-leap year
            return None
        return ParsedTimestamp(dt, m.group(0), m.span(), True, date_assumed=True)

    if reference_date is not None and (m := _TIME_ONLY.match(line)):
        ref = reference_date.astimezone(UTC)
        dt = ref.replace(hour=int(m["h"]), minute=int(m["mi"]), second=int(m["s"]),
                         microsecond=_micro(m["frac"]))
        return ParsedTimestamp(dt, m.group(0), m.span(), True, date_assumed=True)

    return None
