"""Recent warnings/errors, kept in memory for the "Device info" panel.

A logging handler on the root logger keeps the last MAX_MESSAGES records at WARNING or
above (feed failures, weather fetch errors, ...), plus the server start.
"""
from __future__ import annotations

import collections
import logging
import time

MAX_MESSAGES = 30


class RecentMessages(logging.Handler):
    def __init__(self, maxlen: int = MAX_MESSAGES):
        super().__init__(level=logging.WARNING)
        self.items: collections.deque[dict] = collections.deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
        except Exception:  # a bad format string must never break logging
            msg = str(record.msg)
        self.add(msg.splitlines()[0][:200] if msg else "", record.levelname.lower(), record.created)

    def add(self, text: str, level: str = "info", when: float | None = None) -> None:
        self.items.append({"time": when if when is not None else time.time(),
                           "level": level, "text": text})

    def recent(self, n: int = 10) -> list[dict]:
        """Newest first."""
        return list(reversed(self.items))[:n]


recent = RecentMessages()


def install() -> None:
    root = logging.getLogger()
    if recent not in root.handlers:
        root.addHandler(recent)
