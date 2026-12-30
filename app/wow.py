"""WOW PLANE! detection with hysteresis, so each pass fires exactly once.

A plane *enters* WOW when it's inside the zone (config: max_distance_km / max_altitude_ft).
It stays WOW until it leaves a slightly bigger zone (EXIT_* margins) or vanishes, so a plane
hovering on the edge doesn't flicker on and off. After a pass, the same plane can't fire again
for REARM_S (stops a circling helicopter from re-alerting every minute).

`update()` returns the planes that have *just* entered: step 7 turns those into
"plane_overhead" events (for AI commentary and the daily summary).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from app.geo import is_wow
from app.sources.livefeed import Plane

EXIT_DISTANCE_FACTOR = 1.5   # leave WOW beyond 1.5x the trigger distance...
EXIT_ALTITUDE_MARGIN_FT = 1500  # ...or this much above the trigger altitude
VANISH_S = 30                # forget an active WOW plane not seen for this long
REARM_S = 600                # same plane can WOW again after 10 minutes


@dataclass
class WowPass:
    hex: str
    started: float       # unix time it entered; with hex, identifies the event
    last_seen: float


class WowTracker:
    def __init__(self, max_distance_km: float, max_altitude_ft: float):
        self.max_distance_km = max_distance_km
        self.max_altitude_ft = max_altitude_ft
        self.active: dict[str, WowPass] = {}
        self.last_fired: dict[str, float] = {}

    def _in_trigger_zone(self, p: Plane) -> bool:
        return is_wow(p, self.max_distance_km, self.max_altitude_ft)

    def _in_exit_zone(self, p: Plane) -> bool:
        return is_wow(p, self.max_distance_km * EXIT_DISTANCE_FACTOR,
                      self.max_altitude_ft + EXIT_ALTITUDE_MARGIN_FT)

    def update(self, planes: list[Plane], now: float | None = None) -> list[Plane]:
        """Feed the latest planes; returns those that just became WOW planes."""
        now = now if now is not None else time.time()
        entered: list[Plane] = []
        for p in planes:
            current = self.active.get(p.hex)
            if current:
                if self._in_exit_zone(p):
                    current.last_seen = now
                else:
                    del self.active[p.hex]       # pass over
            elif self._in_trigger_zone(p) and now - self.last_fired.get(p.hex, -1e18) >= REARM_S:
                self.active[p.hex] = WowPass(p.hex, now, now)
                self.last_fired[p.hex] = now
                entered.append(p)
        for hex_, wp in list(self.active.items()):
            if now - wp.last_seen > VANISH_S:
                del self.active[hex_]
        # keep the memory small
        for hex_, t in list(self.last_fired.items()):
            if now - t > REARM_S and hex_ not in self.active:
                del self.last_fired[hex_]
        return entered

    def current(self, planes: list[Plane]) -> tuple[Plane, WowPass] | None:
        """The WOW plane to show: the nearest active one that's still in the list."""
        best = None
        for p in planes:
            wp = self.active.get(p.hex)
            if wp and (best is None or p.dist_km < best[0].dist_km):
                best = (p, wp)
        return best
