"""In-memory snapshot of what's in the sky right now. Written by the poller, read by the API."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from app.sources.livefeed import Plane


@dataclass
class SkyState:
    real_planes: list[Plane] = field(default_factory=list)
    updated: float | None = None      # unix time of last successful fetch
    last_error: str | None = None
    consecutive_errors: int = 0
    # Fake planes for testing (?simulate=wow): hex -> (plane, expires_at)
    simulated: dict[str, tuple[Plane, float]] = field(default_factory=dict)

    def set_planes(self, planes: list[Plane], now: float | None = None) -> None:
        self.real_planes = planes
        self.updated = now if now is not None else time.time()
        self.last_error = None
        self.consecutive_errors = 0

    def set_error(self, message: str) -> None:
        # Keep the last good planes on screen; the frontend can grey them out using `updated`.
        self.last_error = message
        self.consecutive_errors += 1

    def simulate(self, plane: Plane, seconds: float, now: float | None = None) -> None:
        now = now if now is not None else time.time()
        self.simulated[plane.hex] = (plane, now + seconds)

    @property
    def planes(self) -> list[Plane]:
        """Real planes plus any unexpired simulated ones, nearest first."""
        now = time.time()
        for hex_, (_, expires) in list(self.simulated.items()):
            if expires < now:
                del self.simulated[hex_]
        if not self.simulated:
            return self.real_planes
        sims = [p for p, _ in self.simulated.values()]
        return sorted(self.real_planes + sims, key=lambda p: p.dist_km)

    def snapshot(self) -> dict[str, Any]:
        planes = self.planes
        return {
            "updated": self.updated,
            "ok": self.last_error is None,
            "error": self.last_error,
            "count": len(planes),
            "planes": [p.to_dict() for p in planes],
            "wow": None,  # filled in by the API
        }
