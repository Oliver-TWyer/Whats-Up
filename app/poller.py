"""Background loop: fetch planes from adsb.lol every poll_seconds and update SkyState.

Errors never kill the loop; after repeated failures it backs off (up to 60 s) to be polite.
"""
from __future__ import annotations

import asyncio
import logging
import time

import httpx

from app.config import Config, View
from app.sources import livefeed
from app.sources.adsbdb import Enricher
from app.sources.livefeed import Plane
from app.state import SkyState
from app.views import Views
from app.wow import WowTracker

log = logging.getLogger("whatsup.poller")
MAX_BACKOFF_S = 60.0
MIN_GAP_S = 2.0   # spacing between live-feed requests: adsb.fi allows 1/second per IP, and other
                  # machines on the same connection (e.g. a dev PC) share that allowance


def filter_planes(planes: list[Plane], cfg: Config) -> list[Plane]:
    if cfg.show_ground:
        return planes
    return [p for p in planes if not p.on_ground]


def check_wow(state: SkyState, wow: WowTracker, enricher: Enricher | None = None) -> list[Plane]:
    """Update WOW tracking; new WOW planes get their lookups bumped to the front of the queue."""
    entered = wow.update(state.planes)
    for p in entered:
        log.info("Plane overhead! %s (%s) %.1f km, %s ft",
                 p.callsign or "?", p.hex, p.dist_km, p.alt_ft)
        if enricher:
            enricher.route(p.callsign, priority=True)
            enricher.aircraft(p.hex, priority=True)
    return entered


async def poll_once(
    client: httpx.AsyncClient, cfg: Config, state: SkyState,
    enricher: Enricher | None = None, wow: WowTracker | None = None,
    view: View | None = None,
) -> None:
    """Fetch one area into `state`. view=None means home (the normal case)."""
    try:
        if view is None:
            planes = await livefeed.fetch_planes(client, cfg.home_lat, cfg.home_lon, cfg.radius_km,
                                                 provider=cfg.provider)
        else:
            planes = await livefeed.fetch_planes(client, view.lat, view.lon, view.radius_km,
                                                 home=(cfg.home_lat, cfg.home_lon),
                                                 provider=cfg.provider)
    except (httpx.HTTPError, ValueError) as e:
        msg = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
        state.set_error(msg)
        log.warning("live feed fetch failed for %s (%d in a row): %s",
                    view.name if view else "home", state.consecutive_errors, msg)
        return
    state.set_planes(filter_planes(planes, cfg))
    log.debug("got %d planes", len(state.planes))
    if enricher:
        for p in state.planes:  # nearest first, so the closest planes are looked up first
            enricher.want(p.callsign, p.hex)
    if wow:
        check_wow(state, wow, enricher)


def next_delay(cfg: Config, state: SkyState) -> float:
    if state.consecutive_errors == 0:
        return cfg.poll_seconds
    return min(MAX_BACKOFF_S, cfg.poll_seconds * 2 ** min(state.consecutive_errors, 4))


async def run(cfg: Config, state: SkyState, enricher: Enricher | None = None,
              wow: WowTracker | None = None, views: Views | None = None) -> None:
    """Home is polled every interval (alerts); other views only while a screen shows them.

    Each area keeps its own schedule (and its own error backoff), and requests are spaced at
    least MIN_GAP_S apart (adsb.fi's limit is 1 request/second).
    """
    next_due: dict[str, float] = {}
    async with livefeed.make_client() as client:
        while True:
            if views:
                views.wake.clear()   # a switch during this cycle sets it again -> no lost wake-up
            jobs = [("home", None, state)]
            if views:
                jobs += [(v.id, v, st) for v, st in views.active()]
            keys = {k for k, _, _ in jobs}
            for k in list(next_due):
                if k not in keys:
                    del next_due[k]
            fetched_any = False
            for key, view, st in jobs:
                if time.monotonic() < next_due.get(key, 0.0):
                    continue
                if fetched_any:
                    await asyncio.sleep(MIN_GAP_S)
                try:
                    await poll_once(client, cfg, st, enricher, wow if view is None else None, view)
                except Exception:  # never let one bad poll stop the display
                    log.exception("unexpected error in poll")
                    st.set_error("unexpected error")
                fetched_any = True
                next_due[key] = time.monotonic() + next_delay(cfg, st)
            wait = max(0.2, min(next_due.values()) - time.monotonic())
            if views is None:
                await asyncio.sleep(wait)
                continue
            try:  # sleep, but wake early when someone switches to a new view
                await asyncio.wait_for(views.wake.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
