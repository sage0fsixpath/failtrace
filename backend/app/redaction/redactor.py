"""Line-preserving secret redaction.

Each match is replaced by ``[REDACTED:<category>]`` on the same line, so the number of lines
never changes and event citations (file + line number) stay valid. The report records the
category and position of every redaction, never the secret itself.

Regex redaction is best-effort: it can miss unusual formats. See ADR-0003.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

_PRIVATE_KEY_BEGIN = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_PRIVATE_KEY_END = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY-----")


@dataclass(frozen=True)
class _Rule:
    category: str
    pattern: re.Pattern[str]
    group: int = 0  # which capture group holds the secret (0 = whole match)


# Order matters: more specific rules first.
_RULES: tuple[_Rule, ...] = (
    # scheme://user:password@host -> keep user and host (a wrong host is diagnostic), drop password
    _Rule(
        "connection_password",
        re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:([^\s@/]+)@", re.IGNORECASE),
        1,
    ),
    _Rule("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    _Rule(
        "authorization_header",
        re.compile(r"(?i)\b(?:proxy-)?authorization\s*[:=]\s*[\"']?((?:bearer|basic|token)\s+)?([^\s\"',;]+)"),
        2,
    ),
    _Rule("bearer_token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9._~+/=-]{12,})"), 1),
    _Rule("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    _Rule("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    _Rule("slack_token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}\b")),
    _Rule("api_key", re.compile(r"\b(?:sk|pk|rk)[-_](?:live|test|proj)?[-_]?[A-Za-z0-9]{20,}\b")),
    _Rule("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    # key=value / key: value / "key": "value" for sensitive key names
    _Rule(
        "secret_assignment",
        re.compile(
            r"""(?ix)
            \b[\w.-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|private[_-]?key|
                     auth[_-]?token|access[_-]?token|refresh[_-]?token|client[_-]?secret|
                     session[_-]?key|token)[\w.-]*
            ["']?
            (?:\s*[:=]\s*(?:"([^"\n]*)"|'([^'\n]*)')   # quoted value, any spacing
              |\s*:\s*([^\s,;}&\]]+)                   # yaml/header style  key: value
              |\s*=([^\s,;}&\]]+))                     # key=value (no space after '=')
            """
        ),
        -1,  # first non-empty of groups 1..4
    ),
    _Rule("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
)

# Values that are clearly not secrets (avoid redacting "password=" with empty or placeholder).
_NON_SECRET_VALUES = {"", "null", "none", "true", "false", "***", "[redacted]", "<redacted>"}


@dataclass(frozen=True)
class Redaction:
    line: int  # 1-based
    column: int  # 0-based column in the original line
    length: int
    category: str


@dataclass(frozen=True)
class RedactionResult:
    text: str
    redactions: tuple[Redaction, ...]

    def report(self) -> list[dict[str, object]]:
        return [asdict(r) for r in self.redactions]

    @property
    def categories(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for r in self.redactions:
            counts[r.category] = counts.get(r.category, 0) + 1
        return counts


def _placeholder(category: str) -> str:
    return f"[REDACTED:{category}]"


def _secret_span(rule: _Rule, match: re.Match[str]) -> tuple[int, int] | None:
    if rule.group == -1:
        for g in (1, 2, 3, 4):
            if match.group(g) is not None:
                value = match.group(g)
                if value.strip().lower() in _NON_SECRET_VALUES or value.startswith("[REDACTED:"):
                    return None
                return match.span(g)
        return None
    if rule.group and match.group(rule.group) is None:
        return None
    span = match.span(rule.group)
    if match.group(rule.group).startswith("[REDACTED:"):
        return None
    return span


def _redact_line(line: str, line_no: int) -> tuple[str, list[Redaction]]:
    found: list[Redaction] = []
    for rule in _RULES:
        pieces: list[str] = []
        cursor = 0
        for match in rule.pattern.finditer(line):
            span = _secret_span(rule, match)
            if span is None:
                continue
            start, end = span
            pieces.append(line[cursor:start])
            pieces.append(_placeholder(rule.category))
            found.append(Redaction(line_no, start, end - start, rule.category))
            cursor = end
        if pieces:
            pieces.append(line[cursor:])
            line = "".join(pieces)
    return line, found


def redact(text: str) -> RedactionResult:
    out_lines: list[str] = []
    redactions: list[Redaction] = []
    in_key = False
    for idx, line in enumerate(text.split("\n"), start=1):
        if in_key or _PRIVATE_KEY_BEGIN.search(line):
            if not in_key:
                in_key = True
            redactions.append(Redaction(idx, 0, len(line), "private_key"))
            out_lines.append(_placeholder("private_key"))
            if _PRIVATE_KEY_END.search(line):
                in_key = False
            continue
        new_line, found = _redact_line(line, idx)
        out_lines.append(new_line)
        redactions.extend(found)
    return RedactionResult("\n".join(out_lines), tuple(redactions))
