"""Simulated clock and a log recorder that keeps ground-truth line roles in a side channel.

Roles never appear in the log text; they are stored separately and used only to derive labels.
"""

from __future__ import annotations

import re
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

LAB_ROOT = Path(__file__).resolve().parent


class Role(StrEnum):
    BACKGROUND = "background"  # normal operation
    DISTRACTOR = "distractor"  # warning/error unrelated to the fault
    ROOT = "root"  # direct evidence of the injected fault
    EFFECT = "effect"  # downstream consequence of the fault
    ADVERSARIAL = "adversarial"  # user/attacker-controlled text that tries to steer the diagnosis


class SimClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def advance(self, seconds: float) -> datetime:
        self.now += timedelta(seconds=seconds)
        return self.now


# Host-specific paths are rewritten so no local machine details (drive, user folders, venv) enter
# the dataset. Order matters: most specific prefix first.
_LAB_PATH = re.compile(re.escape(str(LAB_ROOT)) + r"\\?", re.IGNORECASE)
_SITE_PACKAGES = re.compile(r"[A-Za-z]:\\[^\"'\n]*?\\site-packages\\", re.IGNORECASE)
_STDLIB = re.compile(r"[A-Za-z]:\\[^\"'\n]*?\\Lib\\", re.IGNORECASE)
_OTHER_WIN_PATH = re.compile(r"[A-Za-z]:\\(?:[^\\\s\"'()]+\\)*([^\\\s\"'()]*)")
_NEUTRAL_PATH = re.compile(r"/(?:app|usr)/[^\s\"'()]*")


def neutralize_paths(text: str, app_dir: str) -> str:
    text = _LAB_PATH.sub(f"/app/{app_dir}/", text)
    text = _SITE_PACKAGES.sub("/usr/local/lib/python3/site-packages/", text)
    text = _STDLIB.sub("/usr/local/lib/python3/", text)
    text = _OTHER_WIN_PATH.sub(lambda m: f"/usr/local/lib/python3/{m.group(1)}", text)  # keep basename only
    return _NEUTRAL_PATH.sub(lambda m: m.group(0).replace("\\", "/"), text)


NEUTRAL_FRAME_LINE = 57
_FRAME = re.compile(r'^(?P<indent>\s*)File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<func>.+)$')


def _replace_lab_frames(lines: list[str], app_dir: str) -> list[str]:
    """Frames from the lab's own code would be a shortcut ("this is an injected fault") and a lab
    fingerprint. Each is replaced by one neutral, category-independent application frame; the
    lab's source line and caret markers are dropped. Library frames are kept verbatim."""
    out: list[str] = []
    skipping = False
    for line in lines:
        m = _FRAME.match(line)
        if m:
            skipping = str(LAB_ROOT).lower() in m["path"].lower()
            if skipping:
                # Constant line number: the lab's real line identifies which fault function ran, i.e. the
                # category (a label leak found in v0.6), and it changes whenever lab code moves.
                out.append(f'{m["indent"]}File "/app/{app_dir}/app/service.py", line {NEUTRAL_FRAME_LINE}, in execute')
                out.append(f"{m['indent']}    return operation(*args, **kwargs)")
                continue
        elif skipping and line.startswith("    "):
            continue  # source and caret lines of the replaced lab frame
        else:
            skipping = False
        out.append(line)
    return out


def format_exception(exc: BaseException, app_dir: str) -> list[str]:
    lines = "".join(traceback.format_exception(exc)).rstrip("\n").split("\n")
    return [neutralize_paths(line, app_dir) for line in _replace_lab_frames(lines, app_dir)]


def exception_summary(exc: BaseException, app_dir: str) -> str:
    cls = type(exc)
    name = cls.__qualname__ if cls.__module__ == "builtins" else f"{cls.__module__}.{cls.__qualname__}"
    name = name.replace("pydantic_core._pydantic_core.", "pydantic_core.")
    first = (str(exc).split("\n")[0]).strip()
    return neutralize_paths(f"{name}: {first}" if first else name, app_dir)


@dataclass
class LogLine:
    text: str
    role: Role
    at: datetime
    fault: int | None = None  # which injected fault a root/effect line belongs to (multi-fault incidents)


Formatter = Callable[[datetime, str, str, str, dict[str, str], list[str] | None], list[str]]


@dataclass
class LogRecorder:
    clock: SimClock
    formatter: Formatter
    app_dir: str
    lines: list[LogLine] = field(default_factory=list)
    fault_index: int = 0  # set by the generator before each injected fault

    def log(
        self,
        level: str,
        service: str,
        message: str,
        role: Role = Role.BACKGROUND,
        *,
        exc: BaseException | None = None,
        after: float = 0.0,
        **fields: str,
    ) -> None:
        at = self.clock.advance(after)
        tb = format_exception(exc, self.app_dir) if exc is not None else None
        fault = self.fault_index if role in (Role.ROOT, Role.EFFECT) else None
        for text in self.formatter(at, level, service, neutralize_paths(message, self.app_dir), fields, tb):
            self.lines.append(LogLine(text, role, at, fault))

    def text(self) -> str:
        return "\n".join(line.text for line in self.lines) + "\n"
