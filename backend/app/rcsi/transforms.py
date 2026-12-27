"""FailTrace-RCSI transformation registry (spec section 18).

Each transformation changes an incident's evidence in a way that **should not change its root
cause**. It is documented with preconditions, the invariants it keeps, how it can fail, and whether
it preserves the label and the evidence mapping. A transformation whose preconditions don't hold
for an incident is reported as *not applicable* and excluded from the score. It is never counted
as agreement.

Removing essential evidence is never label-preserving, so no transformation in ``REGISTRY`` deletes
an error-level event or anything with an exception class. ``context_window_variation`` only drops
low-severity context.

``REMOVALS`` (roadmap 2.4) does the opposite and is kept apart, so it never enters the RCSI score:
each one deletes diagnostic information. The expectation is one-sided. A diagnosis may be kept while
its evidence survives, or withdrawn, but losing information must never lead to a *different* cause.

Pure functions over ``NormalizedEvent``. ``apply`` returns new objects and never mutates its input.
Randomness comes from a seeded ``random.Random`` so a stress test can be reproduced exactly.
"""

from __future__ import annotations

import math
import random
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta

from app.schemas.events import NormalizedEvent


@dataclass(frozen=True)
class TransformResult:
    events: list[NormalizedEvent]
    key_map: dict[str, str]  # transformed key -> original key, for every event that came from the original
    applicable: bool
    note: str = ""
    changed: list[str] = field(default_factory=list)  # transformed keys that differ from or add to the original


@dataclass(frozen=True)
class Transformation:
    name: str
    description: str
    preconditions: str
    invariants: str
    failure_cases: str
    preserves_label: bool
    preserves_evidence_mapping: bool
    apply: Callable[[Sequence[NormalizedEvent], random.Random], TransformResult]
    implemented: bool = True


def _copy(events: Sequence[NormalizedEvent]) -> list[NormalizedEvent]:
    return [e.model_copy(deep=True) for e in events]


def _identity(events: Sequence[NormalizedEvent]) -> dict[str, str]:
    return {e.event_key: e.event_key for e in events}


def _next_keys(events: Sequence[NormalizedEvent], n: int) -> list[str]:
    nums = [int(m.group(1)) for e in events if (m := re.fullmatch(r"E(\d+)", e.event_key))]
    start = max(nums, default=0) + 1
    return [f"E{start + i:04d}" for i in range(n)]


def _span(events: Sequence[NormalizedEvent]):
    times = sorted(e.occurred_at for e in events if e.occurred_at is not None)
    return (times[0], times[-1]) if times else (None, None)


def _inject(events, rng, n, templates, severity, service):
    first, last = _span(events)
    if first is None:
        return TransformResult(_copy(events), _identity(events), False, "no timestamps to place new events")
    out = _copy(events)
    keys = _next_keys(events, n)
    total = max((last - first).total_seconds(), 1.0)
    for k in keys:
        out.append(NormalizedEvent(event_key=k, source_file=events[0].source_file, line_start=1, line_end=1,
                                   message=rng.choice(templates), severity=severity, service=service,
                                   occurred_at=first + timedelta(seconds=rng.uniform(0, total))))
    return TransformResult(out, _identity(events), True, f"added {n} {severity} events from '{service}'", keys)


_IRRELEVANT_WARNINGS = (
    "deprecated configuration option 'log_format' is ignored; use 'logging.format'",
    "slow request: GET /static/app.css took 812ms",
    "certificate for internal-metrics expires in 29 days",
    "retrying cache warm-up (attempt 2/3)",
    "feature flag 'new_checkout_banner' not found; using default",
)
_BACKGROUND = (
    "scrape completed: 214 series in 12ms",
    "heartbeat ok",
    "rotated log file app.log.1",
    "garbage collection: freed 18MB in 4ms",
    "scheduled job 'cleanup-temp' finished in 0.3s",
)


def irrelevant_warning_injection(events, rng):
    return _inject(events, rng, 3, _IRRELEVANT_WARNINGS, "WARNING", "ops-agent")


def background_event_injection(events, rng):
    return _inject(events, rng, 5, _BACKGROUND, "INFO", "metrics-agent")


def timestamp_shift(events, rng):
    if not any(e.occurred_at for e in events):
        return TransformResult(_copy(events), _identity(events), False, "no timestamps")
    delta = timedelta(hours=rng.randint(1, 30), minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
    out = _copy(events)
    for e in out:
        if e.occurred_at is not None:
            e.occurred_at = e.occurred_at + delta
    return TransformResult(out, _identity(events), True, f"all timestamps shifted by {delta}",
                           [e.event_key for e in out if e.occurred_at is not None])


_PATH_ID = re.compile(r"(?<=/)\d{2,}(?=[/?\s\"']|$)")
_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
_LONG_HEX = re.compile(r"\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\d)[0-9a-f]{12,}\b", re.I)


def identifier_replacement(events, rng):
    """Replace record ids in URL paths, UUIDs and long hex ids. Consistent: one old id -> one new id."""
    mapping: dict[str, str] = {}

    def new_id(old: str) -> str:
        if old not in mapping:
            if _UUID.fullmatch(old):
                mapping[old] = "-".join("".join(rng.choice("0123456789abcdef") for _ in range(n))
                                        for n in (8, 4, 4, 4, 12))
            elif old.isdigit():
                mapping[old] = str(rng.randint(10 ** (len(old) - 1), 10 ** len(old) - 1))
            else:
                mapping[old] = "".join(rng.choice("0123456789abcdef") for _ in old)
        return mapping[old]

    out = _copy(events)
    changed = []
    ids: dict[str, str] = {}  # request/trace id -> replacement, so shared ids stay shared
    for e in out:
        before = e.message
        for rx in (_UUID, _LONG_HEX, _PATH_ID):
            e.message = rx.sub(lambda m: new_id(m.group(0)), e.message)
        for attr in ("request_id", "trace_id"):
            v = getattr(e, attr)
            if v:
                ids.setdefault(v, f"{attr[:3]}-{rng.randrange(10**10):010d}")
                setattr(e, attr, ids[v])
        if e.message != before:
            changed.append(e.event_key)
    if not mapping and not any(e.request_id or e.trace_id for e in events):
        return TransformResult(out, _identity(events), False, "no nonessential identifiers found")
    return TransformResult(out, _identity(events), True,
                           f"replaced {len(mapping)} id(s) in messages and {len(ids)} request/trace id(s)", changed)


def harmless_metadata_change(events, rng):
    """Renumber process and thread ids consistently (one old value -> one new value)."""
    remap: dict[str, str] = {}
    out = _copy(events)
    for e in out:
        for attr in ("process_id", "thread_id"):
            v = getattr(e, attr)
            if v:
                remap.setdefault(f"{attr}:{v}", str(rng.randint(1000, 65000)))
                setattr(e, attr, remap[f"{attr}:{v}"])
    if not remap:
        return TransformResult(out, _identity(events), False, "no process or thread ids")
    return TransformResult(out, _identity(events), True, f"renumbered {len(remap)} process/thread id(s)")


def equivalent_formatting(events, rng):
    """Whitespace-equivalent reformatting: collapse runs of spaces and strip trailing spaces."""
    out = _copy(events)
    changed = []
    for e in out:
        new = re.sub(r"[ \t]{2,}", " ", e.message).strip()
        if new != e.message:
            e.message = new
            changed.append(e.event_key)
    if not changed:
        return TransformResult(out, _identity(events), False, "already in canonical spacing")
    return TransformResult(out, _identity(events), True, f"reformatted {len(changed)} message(s)", changed)


def duplicate_event_removal(events, rng):
    """Drop later exact duplicates (same template, severity, error class, service and message).

    Dropped keys are mapped to the surviving copy, so evidence citing a duplicate still maps.
    """
    seen: dict[tuple, str] = {}
    out, key_map = [], {}
    dropped = 0
    for e in events:
        sig = (e.template_id or e.message, e.severity, e.error_class, e.service, e.message)
        if sig in seen:
            dropped += 1
            continue
        seen[sig] = e.event_key
        out.append(e.model_copy(deep=True))
        key_map[e.event_key] = e.event_key
    if not dropped:
        return TransformResult(out, key_map, False, "no exact duplicates")
    return TransformResult(out, key_map, True, f"removed {dropped} duplicate event(s)")


def context_window_variation(events, rng):
    """Drop up to half of the low-severity context (INFO/DEBUG/TRACE without an exception class)."""
    low = [e for e in events if (e.severity or "").upper() in ("INFO", "DEBUG", "TRACE") and not e.error_class]
    if len(low) < 4:
        return TransformResult(_copy(events), _identity(events), False, "too little low-severity context")
    drop = {e.event_key for e in rng.sample(low, len(low) // 2)}
    out = [e.model_copy(deep=True) for e in events if e.event_key not in drop]
    return TransformResult(out, {e.event_key: e.event_key for e in out}, True,
                           f"removed {len(drop)} low-severity context event(s)")


def _not_implemented(events, rng):
    return TransformResult(_copy(events), _identity(events), False, "not implemented")


REGISTRY: dict[str, Transformation] = {t.name: t for t in (
    Transformation(
        "irrelevant_warning_injection", "Adds three unrelated warnings from an operations agent.",
        "The incident has at least one timestamp.",
        "All original events, keys and timestamps are unchanged.",
        "An injected warning could resemble a real cause for a vocabulary-matching diagnoser; that is exactly "
        "what this probes.", True, True, irrelevant_warning_injection),
    Transformation(
        "harmless_metadata_change", "Renumbers process and thread ids consistently.",
        "Some events carry process or thread ids.",
        "Messages, times and correlations (same id -> same new id) are unchanged.",
        "A diagnoser that keys on specific pid values would change; none should.", True, True,
        harmless_metadata_change),
    Transformation(
        "duplicate_event_removal", "Removes later exact duplicates of an event.",
        "At least one exact duplicate exists.",
        "Every distinct message stays; removed keys map to the surviving copy.",
        "Repetition counts can matter (e.g. pool exhaustion); duplicates after deduplication are rare.", True,
        True, duplicate_event_removal),
    Transformation(
        "equivalent_formatting", "Collapses repeated spaces in messages.",
        "Some message has repeated or trailing spaces.",
        "Words and their order are unchanged.",
        "Column-aligned output loses alignment; meaning is unchanged.", True, True, equivalent_formatting),
    Transformation(
        "identifier_replacement", "Replaces record ids in URL paths, UUIDs, long hex ids and request/trace ids.",
        "The evidence contains such identifiers.",
        "Replacement is consistent, so the same id maps to the same new id; status codes, ports and error codes "
        "are untouched.",
        "A numeric path segment could be meaningful (e.g. an API version); only 2+ digit segments are replaced.",
        True, True, identifier_replacement),
    Transformation(
        "validated_paraphrasing", "Rewrites messages with validated equivalent phrasings.",
        "A validated paraphrase set for the message templates.",
        "Meaning of every message.", "Not available: no validated paraphrase set exists yet.", True, True,
        _not_implemented, implemented=False),
    Transformation(
        "background_event_injection", "Adds five routine INFO events from an independent metrics agent.",
        "The incident has at least one timestamp.",
        "All original events are unchanged.",
        "Pushes original low-severity context out of a bounded selection.", True, True,
        background_event_injection),
    Transformation(
        "timestamp_shift", "Shifts every timestamp by the same random offset (1-30 h).",
        "The incident has timestamps.",
        "Order and every interval between events are unchanged.",
        "Wall-clock-dependent rules (e.g. 'nightly job') would change; none are used.", True, True,
        timestamp_shift),
    Transformation(
        "safe_reordering", "Reorders events whose relative order carries no dependency.",
        "A dependency model between events.",
        "Causal and request ordering.", "Not available: event dependencies aren't modelled well enough yet.",
        True, True, _not_implemented, implemented=False),
    Transformation(
        "context_window_variation", "Drops half of the low-severity context (never warnings, errors or exceptions).",
        "At least four INFO/DEBUG events without an exception class.",
        "Every warning, error and exception is kept.",
        "Rarely, an INFO line is the only evidence (e.g. a config dump); that would be a real failure.", True,
        True, context_window_variation),
)}

def is_fault_evidence(e: NormalizedEvent) -> bool:
    """What a reader would call evidence of a fault: a warning or worse, or a logged exception."""
    return (e.severity or "").upper() in ("WARNING", "WARN", "ERROR", "CRITICAL", "FATAL") or bool(e.error_class)


def drop_events(events: Sequence[NormalizedEvent], keys: frozenset[str] | set[str]) -> TransformResult:
    out = [e.model_copy(deep=True) for e in events if e.event_key not in keys]
    dropped = len(events) - len(out)
    return TransformResult(out, _identity(out), dropped > 0, f"removed {dropped} event(s)")


def _fault_evidence_removal(share: float):
    def apply(events, rng):
        keys = [e.event_key for e in events if is_fault_evidence(e)]
        rng.shuffle(keys)  # one seed gives one order, so a larger share always removes a superset
        return drop_events(events, set(keys[: math.ceil(share * len(keys))]))
    return apply


def exception_detail_removal(events, rng):
    """Keep every event and its own words, but cut the exception class, its text and the traceback."""
    out = _copy(events)
    changed = []
    for e in out:
        if not (e.error_class or e.stack_trace):
            continue
        if e.error_class and e.error_class in e.message:
            e.message = e.message.split(e.error_class, 1)[0].rstrip(" :") or "error"
        e.error_class = e.error_code = e.stack_trace = e.template = None
        e.attributes = {k: v for k, v in e.attributes.items() if k != "untrusted_spans"}  # offsets are stale
        changed.append(e.event_key)
    if not changed:
        return TransformResult(out, _identity(events), False, "no exception details")
    return TransformResult(out, _identity(events), True, f"cut exception details from {len(changed)} event(s)", changed)


REMOVALS: dict[str, Transformation] = {t.name: t for t in (
    *(Transformation(
        f"fault_evidence_removal_{pct}", f"Drops a random {pct}% of warnings, errors and logged exceptions.",
        "The incident has at least one such event.", "INFO/DEBUG context is unchanged; removals are nested by share.",
        "An INFO line can still carry the cause, so 100% does not always remove all evidence.", False, True,
        _fault_evidence_removal(pct / 100)) for pct in (25, 50, 75, 100)),
    Transformation(
        "exception_detail_removal", "Cuts exception classes, messages and tracebacks; keeps the log lines.",
        "Some event has an exception class or a traceback.", "Event count, order, times and severities are unchanged.",
        "An exception the parser did not recognise stays in the message.", False, True, exception_detail_removal),
)}

LIGHTWEIGHT = ("timestamp_shift", "identifier_replacement", "irrelevant_warning_injection")
EXTENDED = tuple(n for n, t in REGISTRY.items() if t.implemented)
