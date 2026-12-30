"""Settings changed on the screen (light/dark theme), saved in data/prefs.json.

Kept on the server, not in the browser: the kiosk runs Chromium in incognito mode, which
forgets everything when it restarts.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULTS = {"theme": "dark"}
ALLOWED = {"theme": {"dark", "light"}}


class Prefs:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.values = dict(DEFAULTS)
        try:
            saved = json.loads(self.path.read_text())
            self.values.update({k: v for k, v in saved.items() if v in ALLOWED.get(k, ())})
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("ignoring unreadable %s: %s", self.path, e)

    def update(self, changes: dict) -> dict:
        """Apply valid changes and save. Raises ValueError for unknown keys or values."""
        for k, v in changes.items():
            if v not in ALLOWED.get(k, ()):
                raise ValueError(f"bad setting {k}={v!r}")
        self.values.update(changes)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.values))
        os.replace(tmp, self.path)
        return self.values
