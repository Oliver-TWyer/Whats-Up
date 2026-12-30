"""Map views (Home, Heathrow, Gatwick, ...) and their live plane lists.

Home is always polled (it drives "Plane overhead" alerts). Any other view is polled only
while a screen is actually showing it: each /api/planes?view=X call marks X as wanted, and
it's dropped ACTIVE_S seconds after the last call. Switching to a view wakes the poller so the
new view fills in straight away instead of after the next interval.
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import replace

from app.config import Config, View
from app.state import SkyState

ACTIVE_S = 15.0   # stop polling a view this long after the last screen asked for it
AREA_MIN_KM, AREA_MAX_KM = 5.0, 40.0   # "Search this area" radius limits
MAX_AREAS = 3     # at most this many searched areas polled at once (be polite to adsb.fi)


def area_id(lat: float, lon: float, radius_km: float) -> str:
    """Id of a searched area. The frontend builds the same string from what it sends."""
    return f"area:{lat:.3f},{lon:.3f},{round(radius_km)}"


class Views:
    def __init__(self, cfg: Config, home_state: SkyState):
        self.by_id: dict[str, View] = {v.id: v for v in cfg.views}
        self.home_state = home_state
        self.states: dict[str, SkyState] = {}         # non-home views only
        self.last_requested: dict[str, float] = {}
        self.wake = asyncio.Event()

    def resolve(self, view_id: str | None) -> View:
        return self.by_id.get((view_id or "home").lower(), self.by_id["home"])

    def area(self, lat: float, lon: float, radius_km: float) -> View:
        """A "Search this area" view (the map was dragged somewhere): polled like any other
        view while a screen shows it. Only MAX_AREAS at once: the oldest is dropped."""
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("lat/lon out of range")
        radius_km = min(AREA_MAX_KM, max(AREA_MIN_KM, radius_km))
        lat, lon = round(lat, 3), round(lon, 3)
        vid = area_id(lat, lon, radius_km)
        if vid not in self.by_id:
            areas = [v for v in self.by_id if v.startswith("area:")]
            for old in sorted(areas, key=lambda v: self.last_requested.get(v, 0))[:max(0, len(areas) - MAX_AREAS + 1)]:
                self._forget(old)
            home = self.by_id["home"]
            self.by_id[vid] = replace(home, id=vid, name="This area", label="",
                                      lat=lat, lon=lon, radius_km=float(round(radius_km)))
        return self.by_id[vid]

    def _forget(self, vid: str) -> None:
        self.last_requested.pop(vid, None)
        self.states.pop(vid, None)
        if vid.startswith("area:"):
            self.by_id.pop(vid, None)

    def request(self, view_id: str | None, now: float | None = None,
                view: View | None = None) -> tuple[View, SkyState]:
        """The state to show for a view; marks it as wanted so the poller keeps it fresh."""
        view = view or self.resolve(view_id)
        if view.id == "home":
            return view, self.home_state
        now = now if now is not None else time.time()
        stale = now - self.last_requested.get(view.id, -1e18) > ACTIVE_S
        self.last_requested[view.id] = now
        if stale or view.id not in self.states:
            self.states.setdefault(view.id, SkyState())
            self.wake.set()
        return view, self.states[view.id]

    def active(self, now: float | None = None) -> list[tuple[View, SkyState]]:
        """Non-home views a screen has asked for recently."""
        now = now if now is not None else time.time()
        out = []
        for vid, t in list(self.last_requested.items()):
            if now - t <= ACTIVE_S:
                out.append((self.by_id[vid], self.states[vid]))
            else:  # nobody's looking: stop polling and forget old planes (and searched areas)
                self._forget(vid)
        return out

    def all_states(self) -> list[SkyState]:
        return [self.home_state, *self.states.values()]
