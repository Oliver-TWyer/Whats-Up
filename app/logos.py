"""Airline logos for the tap card, by ICAO airline code (BAW, EZY, DLH...).

Source: github.com/sexym0nk3y/airline-logos (~900 logos, PNG, by ICAO code; unknown -> 404).
Logos are airline trademarks and the repo has no licence, so they're NOT committed here:
each one is downloaded the first time it's needed and kept in data/logos/ (fine for a
private display). Missing logos are remembered for a week so we don't keep asking.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path

import httpx

log = logging.getLogger("whatsup.logos")

SOURCE_URL = "https://raw.githubusercontent.com/sexym0nk3y/airline-logos/main/logos/{code}.png"
USER_AGENT = "WhatsUp-PiDisplay/1.0"
MISSING_TTL_S = 7 * 86400
MAX_BYTES = 300_000
ICAO_RE = re.compile(r"^[A-Z]{3}$")
CALLSIGN_AIRLINE_RE = re.compile(r"^([A-Z]{3})\d")   # "EZY12" -> EZY; "GWARX" (private) -> no


def airline_code(route: dict | None, aircraft: dict | None, callsign: str | None) -> str | None:
    """Best guess at the operating airline's ICAO code."""
    for code in ((route or {}).get("airline_icao"), (aircraft or {}).get("operator_icao")):
        if code and ICAO_RE.match(code.upper()):
            return code.upper()
    m = CALLSIGN_AIRLINE_RE.match((callsign or "").strip().upper())
    return m.group(1) if m else None


class LogoCache:
    def __init__(self, directory: Path, client: httpx.AsyncClient | None = None):
        self.dir = Path(directory)
        self.client = client
        self._lock = asyncio.Lock()   # one download at a time: be polite

    def _paths(self, code: str) -> tuple[Path, Path]:
        return self.dir / f"{code}.png", self.dir / f"{code}.missing"

    async def get(self, code: str) -> Path | None:
        """Path to the cached logo, downloading it if needed; None if there isn't one."""
        code = code.upper()
        if not ICAO_RE.match(code):
            return None
        png, missing = self._paths(code)
        if png.exists():
            return png
        if missing.exists() and time.time() - missing.stat().st_mtime < MISSING_TTL_S:
            return None
        async with self._lock:
            if png.exists():          # fetched while we waited
                return png
            return await self._download(code, png, missing)

    async def _download(self, code: str, png: Path, missing: Path) -> Path | None:
        self.dir.mkdir(parents=True, exist_ok=True)
        client = self.client or httpx.AsyncClient(headers={"User-Agent": USER_AGENT}, timeout=10.0)
        try:
            resp = await client.get(SOURCE_URL.format(code=code))
            if resp.status_code == 404:
                missing.touch()
                log.info("logo %s -> none", code)
                return None
            resp.raise_for_status()
            body = resp.content
            if not body.startswith(b"\x89PNG") or len(body) > MAX_BYTES:
                missing.touch()
                log.warning("logo %s: not a usable PNG (%d bytes)", code, len(body))
                return None
        except httpx.HTTPError as e:
            log.warning("logo %s download failed: %s", code, e)   # not cached: retry next time
            return None
        finally:
            if self.client is None:
                await client.aclose()
        tmp = png.with_suffix(".tmp")
        tmp.write_bytes(body)
        tmp.replace(png)              # atomic: never serve a half-written file
        missing.unlink(missing_ok=True)
        log.info("logo %s -> saved (%d bytes)", code, len(body))
        return png
