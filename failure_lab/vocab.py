"""Vocabulary split for out-of-distribution evaluation.

Every phrasing list and every list of real fault variants reserves its **last** option for the
held-out system. Training systems draw only from the other options; the held-out system draws only
the reserved one. Test-OOD therefore measures vocabulary and exception-variant shift, not just a new
log format. Lists with a single option are shared by both (documented in the dataset card).
"""

from __future__ import annotations

import random
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Literal, TypeVar

# seen: training systems · heldout: the test_ood system · calib: the calibration-only system (v0.6)
Vocab = Literal["seen", "heldout", "calib"]
_VOCAB: ContextVar[Vocab] = ContextVar("failtrace_lab_vocab", default="seen")
T = TypeVar("T")


@contextmanager
def use_vocab(vocab: Vocab) -> Iterator[None]:
    token = _VOCAB.set(vocab)
    try:
        yield
    finally:
        _VOCAB.reset(token)


def current() -> Vocab:
    return _VOCAB.get()


def allowed(options: Sequence[T]) -> Sequence[T]:
    """Pool for the seen / held-out vocabularies. The calibration vocabulary falls back to the seen
    pool only where a list provides no calibration option (documented as shared)."""
    if len(options) < 2:
        return options
    return options[-1:] if _VOCAB.get() == "heldout" else options[:-1]


def pick(rng: random.Random, *options: T, calib: Sequence[T] = ()) -> T:
    """Choose a phrasing. ``calib`` options exist only for the calibration system; they never change
    the pools (or random draws) of the seen and held-out vocabularies."""
    if _VOCAB.get() == "calib" and calib:
        pool = list(calib)
        value = rng.choice(pool)
        _record("pick", len(options) + pool.index(value), len(options) + len(calib))
        return value
    pool = list(allowed(options))
    value = rng.choice(pool)  # unchanged draw: recording must not alter the random stream
    _record("pick", _absolute(options, pool.index(value)), len(options) + len(calib))
    return value


def variant(rng: random.Random, n: int, calib: bool = False) -> int:
    """Index of a real fault variant; the last index is reserved for the held-out system. With
    ``calib=True`` the calibration system gets index ``n``: a variant used by no other system."""
    if _VOCAB.get() == "calib" and calib:
        _record("variant", n, n + 1)
        return n
    pool = list(allowed(range(n)))
    value = rng.choice(pool)
    _record("variant", _absolute(range(n), pool.index(value)), n + (1 if calib else 0))
    return value


# ---------------------------------------------------------------- side-channel recording (v0.5)
# Which option each phrasing / variant list produced, and at which log line. Used only to build
# leave-one-phrasing-out calibration folds; never written into log text.
_LOG: ContextVar[list[dict] | None] = ContextVar("failtrace_lab_choices", default=None)
_POSITION: ContextVar[Callable[[], int] | None] = ContextVar("failtrace_lab_position", default=None)


def begin_recording(log: list[dict], position: Callable[[], int]) -> tuple:
    """Start collecting every pick/variant into ``log``. ``position`` returns the index of the next
    log line, so a choice can be matched to the line it produced. Pair with ``end_recording``."""
    return _LOG.set(log), _POSITION.set(position)


def end_recording(tokens: tuple) -> None:
    _LOG.reset(tokens[0])
    _POSITION.reset(tokens[1])


@contextmanager
def record_choices(position: Callable[[], int]) -> Iterator[list[dict]]:
    log: list[dict] = []
    tokens = begin_recording(log, position)
    try:
        yield log
    finally:
        end_recording(tokens)


def _absolute(options: Sequence, pool_index: int) -> int:
    """Index within the full option list for a draw from the seen / held-out pool."""
    offset = len(options) - 1 if (_VOCAB.get() == "heldout" and len(options) >= 2) else 0
    return offset + pool_index


def _record(kind: str, index: int, total: int) -> None:
    log, position = _LOG.get(), _POSITION.get()
    if log is None or position is None:
        return
    frame = sys._getframe(2)  # the scenario/system function that called pick()/variant()
    log.append({
        "kind": kind,
        "site": f"{Path(frame.f_code.co_filename).stem}.{frame.f_code.co_name}:{frame.f_lineno}",
        "index": index,  # absolute: seen/held-out options first, calibration options after them
        "options": total,
        "line": position(),
    })
