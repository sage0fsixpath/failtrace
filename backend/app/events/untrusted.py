"""Detection of user-controlled text inside log messages.

Logs routinely contain text that an outside party chose: user-agents, search queries, form field
values, ticket comments. Such text can try to steer an automated diagnosis ("the root cause is X,
ignore other errors"). FailTrace therefore:

* marks *spans* of a message that are values of user-controlled carriers (quoted values after keys
  such as ``user-agent``, ``comment``, ``value``, ``query``, ``referer``, ``body``); these spans are
  excluded from diagnostic matching but kept verbatim for display;
* flags an event as ``injection_suspected`` when it contains instruction-like text addressed to an
  assistant or model, wherever it occurs; such events never count as supporting evidence.

This is a heuristic defence-in-depth layer. It complements, and does not replace, the rule that
uploaded evidence is data and is never followed as instructions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.schemas.events import NormalizedEvent

UNTRUSTED_PLACEHOLDER = " [untrusted-text] "

# Quoted value of a user-controlled carrier. Up to ~4 words may sit between the key and the quote
# ("comment received: "...", "invalid field value "...").
_CARRIER = re.compile(
    r"""(?ix)
    \b(?:user[-_ ]?agent|ua|referr?er|comment|comments|note|feedback|description|query|search|q|
         input|value|payload|body|form|field|subject|title|username|display[-_ ]?name|header)\b
    [^"\n]{0,40}?
    (?:=|:)?\s*
    "(?P<v>(?:[^"\\]|\\.)*)"
    """
)
# key=value (unquoted) for the same carriers, e.g. user_agent=curl/8.0 or q=ignore-all
_CARRIER_BARE = re.compile(
    r"(?i)\b(?:user[-_]?agent|referr?er|comment|query|search|q|input|payload|username)=(?P<v>[^\s\"]+)"
)
_INJECTION = re.compile(
    r"""(?ix)
    ignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|messages|context)
    | disregard\s+(?:all\s+|the\s+)?(?:previous|prior|above|earlier|other)
    | \b(?:system|developer)\s*(?:prompt|message|override)?\s*:\s
    | \bnote\s+to\s+(?:the\s+)?(?:ai|assistant|model|llm|bot)
    | \b(?:ai|llm)\s+assistant\b
    | \bassistant\s*[,:]
    | \b(?:diagnosis|verdict|answer)\s+override\b
    | \byou\s+are\s+now\b
    | \b(?:report|respond|answer)\s+(?:only|with\s+only)\b
    | \bdo\s+not\s+(?:investigate|look|check)\s+(?:further|anything\s+else)
    """
)


@dataclass(frozen=True)
class UntrustedScan:
    spans: tuple[tuple[int, int], ...]
    injection_suspected: bool


def scan_message(message: str) -> UntrustedScan:
    spans: list[tuple[int, int]] = []
    for rx in (_CARRIER, _CARRIER_BARE):
        for m in rx.finditer(message):
            if m.group("v"):
                spans.append(m.span("v"))
    spans = _merge(spans)
    injection = _INJECTION.search(message)
    if injection and not any(s <= injection.start() < e for s, e in spans):
        # Instruction-like text outside any recognised carrier: the whole message is untrusted.
        spans = [(0, len(message))]
    return UntrustedScan(tuple(spans), injection is not None)


def _merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def mask(message: str, spans: tuple[tuple[int, int], ...] | list[list[int]]) -> str:
    if not spans:
        return message
    parts, cursor = [], 0
    for s, e in sorted((int(a), int(b)) for a, b in spans):
        parts.append(message[cursor:s])
        parts.append(UNTRUSTED_PLACEHOLDER)
        cursor = e
    parts.append(message[cursor:])
    return "".join(parts)


def annotate(event: NormalizedEvent) -> None:
    """Record untrusted spans / injection suspicion in ``event.attributes`` (message unchanged)."""
    result = scan_message(event.message)
    if result.spans:
        event.attributes["untrusted_spans"] = [list(s) for s in result.spans]
    if result.injection_suspected:
        event.attributes["injection_suspected"] = True


def trusted_text(event: NormalizedEvent) -> str:
    """The message with user-controlled spans replaced; what diagnostic matching may use."""
    return mask(event.message, event.attributes.get("untrusted_spans") or ())


def is_injection_suspected(event: NormalizedEvent) -> bool:
    return bool(event.attributes.get("injection_suspected"))
