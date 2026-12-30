# WhatsUp: "planes overhead" display

A live map of planes near home, made as a Christmas present. It runs on a **Raspberry Pi 3B/3B+** with a small touchscreen (3.5–5", 480×320 to 800×480) in Chromium kiosk mode. Development happens in WSL; the app is tested in a Windows browser at http://localhost:8000.

## What it does (v1)
- A full-screen dark Leaflet map centred on home shows planes within `radius_km` (40 km), rotated to their track and refreshed every `poll_seconds` (5 s).
- Tapping a plane opens a card: airline logo, callsign, airline, origin → destination, type, altitude (ft), speed (kt), and a photo if one exists. If no route is found it shows "Route unknown" and doesn't fail. While a card or alert is open, the map buttons underneath are hidden.
- The top-left status shows the time and date (the Pi's time zone, Europe/London), the plane count and the weather (icon + °C; tap it for the forecast). On narrow screens the date is hidden while a non-home view is showing, so the line fits.
- **☰ menu** (bottom-left, always shown): **Weather** opens a forecast panel for the `[weather]` location in config.toml: now, plus today and the next 3 days. It closes itself after 60 s. **Device info** shows the SSH address, IPs, Wi-Fi and signal, power warnings (under-voltage, throttling), temperature, memory and disk, uptime, feed and weather status, and the last few warnings (`app/messages.py`). It refreshes every 5 s and closes after 60 s. **Light mode / Dark mode** switches the theme and the map tiles (Esri Light Gray); it's saved on the server in `data/prefs.json`, because the kiosk's incognito browser forgets everything. The "Plane overhead" alert and the shutdown screen stay dark. **Turn off / restart…** is only there on the Pi.
- **Plane overhead** (called "wow" in the code): any airborne plane within 2 km of home, at any altitude (`max_altitude_ft = 60000`; it was 10,000 until the user asked for all heights), makes the screen flash and shows a big "Going to …" card, once per pass. It has a ✕ and closes itself after 10 s. It always concerns home, whichever view is showing.
- **Views**: small buttons in the bottom right (⌂ Home, LHR, LGW, LTN, from `[[views]]` in config.toml) recentre the map, and planes are fetched around that place. Tapping the active button recentres. The display returns to Home after 5 min without a touch.
- **Search this area**: dragging the map well away from the watched area (or zooming far out) shows a button at the top. It searches the circle that fits on the screen (5–40 km) and makes it a temporary view, `area:LAT,LON,R`. The server polls at most 3 such areas, each only while a screen shows it.

## Data sources (free, no keys)
- **adsb.fi** (live aircraft, the default): `GET https://opendata.adsb.fi/api/v3/lat/{lat}/lon/{lon}/dist/{nm}` (radius in **nautical miles**). No key; **1 request/second**; personal, non-commercial use only; the screen **must credit adsb.fi with a link** (it's in the map's credit line). Terms: https://github.com/adsbfi/opendata
- **adsb.lol** is still selectable (`provider = "adsblol"`), but without a key it allows only **500 requests/day per IP** (the free key tier gives 1,000), far too few for a live map. That's why we switched (2026-12-20).
- **adsbdb**: `GET https://api.adsbdb.com/v0/callsign/{CALLSIGN}` (route) and `/v0/aircraft/{hex}` (type, registration, photo).
- **Open-Meteo** (weather): `GET https://api.open-meteo.com/v1/forecast?...` No key; free for non-commercial use; data is CC BY 4.0, so the panel credits "Open-Meteo.com" (as plain text, because a link would leave the kiosk page). The server fetches it every `refresh_minutes` (15) and keeps the last good result in memory. Weather icons are inline SVG, because the Pi's Chromium may have no emoji font.
- Be polite: home is polled every `poll_seconds` (min 5 s); a non-home view is polled only while a screen shows it; live-feed requests are spaced ≥2 s apart (adsb.fi counts per IP, so a dev server on the same connection shares the allowance: stop it, or browse to the Pi instead). adsbdb lookups go through one queue at about 1 request per second and are cached in SQLite (routes 30 days, aircraft 1 year, "not found" 24 h). User-Agent: `WhatsUp-PiDisplay/1.0`.

## Tech and constraints
- Python **3.11+** (the Pi runs Bookworm with 3.11, so no 3.12+ syntax). FastAPI + uvicorn + httpx, with one asyncio background poller.
- Frontend: plain `static/index.html` + `app.js` + `style.css`, with Leaflet **vendored** in `static/vendor/`. No build step and no CDN.
- The Pi 3 is weak: no CSS filters on tiles, no per-frame animation, and markers are updated in place rather than recreated.
- Map tiles: Esri Dark Gray Canvas plus a label layer (free, no key). CARTO dark tiles now return "API KEY REQUIRED" watermarks, so don't use them. Use whole-number zoom only (`zoomSnap: 1`): fractional zoom scales tiles, which leaves visible seams and blurs them.
- UI must work at **480×320** with large touch targets and a dark theme.
- Settings live in `config.toml`, which is **gitignored** because it holds the home location; `config.example.toml` (placeholders: central London) is committed, and the app falls back to it when there's no `config.toml`. Tests always use the example (`WHATSUP_CONFIG`). Keep personal details (home coordinates, IPs, Wi-Fi names, emails) out of committed files: the repo is public. Secrets (future `ANTHROPIC_API_KEY`) go in `.env`, which is gitignored; `.env.example` is committed.
- Tests never touch the network; they use JSON fixtures in `tests/fixtures/`. `tests/conftest.py` sets `WHATSUP_NO_POLL=1` and `WHATSUP_DB=:memory:`.
- adsbdb route data is crowd-sourced and sometimes wrong (for example a callsign reused for a different route); show it as-is.

## Structure
```
config.example.toml    committed template; copy to config.toml (gitignored): home lat/lon, provider, radius, poll interval, WOW thresholds, tiles, [[views]], server
app/main.py            FastAPI app, routes, static mount, starts poller
app/config.py          load_config() -> Config dataclass (toml + .env; WHATSUP_ALLOW_SHUTDOWN from env)
app/geo.py             haversine, is_wow()
app/wow.py             WowTracker: once-per-pass WOW detection with hysteresis + 10 min re-arm
app/state.py           SkyState: one area's current planes (+ simulated test planes)
app/views.py           Views: home + other map views, which are being watched, wake-ups
app/poller.py          per-area schedules, request spacing, fetch -> state -> lookups -> WOW check
app/sources/livefeed.py live aircraft client (adsb.fi / adsb.lol) + normaliser (CLI: python -m app.sources.livefeed)
app/sources/adsbdb.py  route/aircraft lookups, rate-limited
app/cache.py           SQLite: lookup cache (sightings table planned)
app/logos.py           airline logos by ICAO code: downloaded once into data/logos/ (not committed: trademarks, unlicensed source repo)
app/sysinfo.py         IP/hostname/Wi-Fi (+signal)/uptime/temp/memory/disk/throttling for the Device info panel
app/messages.py        in-memory list of recent warnings/errors (a logging handler) for Device info
app/prefs.py           screen settings (theme) saved in data/prefs.json
app/sources/weather.py Open-Meteo forecast: WMO code -> text/icon, WeatherState, refresh loop (CLI: python -m app.sources.weather)
app/plugins/           future: commentary.py (Claude Haiku)
static/                index.html, app.js (plane SVG inline), style.css, vendor/leaflet (1.9.4)
tests/                 pytest + fixtures
deploy/                install.sh / uninstall.sh, whatsup.service, kiosk.sh, autostart, sudoers-whatsup, whatsup-goodbye + screens/
```

## API
- `GET /api/config`: frontend settings, including `views` and `data_attribution`
- `GET /api/planes?view=home|lhr|…` (or `view=area&lat=&lon=&r=` for a searched area): `{home, view, updated, planes:[{hex, callsign, lat, lon, track, alt_ft, gs_kt, type, dist_km (always from home), route, route_status, wow}], wow}`. `wow` is always about home.
- `GET /api/plane/{hex}`: full details for the tap card (route, aircraft, photo); its lookups jump the queue
- `POST /api/debug/simulate-wow?callsign=X`: inject a fake low plane next to home for 45 s (the page does this when opened with `?simulate=wow`)
- `POST /api/system/shutdown` and `POST /api/system/reboot`: power off / restart (Pi only, local browser only)
- `GET /api/weather`: `{place, updated, ok, current:{temp_c, text, icon, wind_mph}, days:[{label, icon, max_c, min_c, rain_pct, text}], credit}` (`current` and `days` are null until the first fetch)
- `GET /api/logo/{ICAO}`: airline logo PNG (404 if there isn't one); `/api/plane/{hex}` gives `logo_url`
- `GET /api/system/info`: everything on the Device info panel, including `messages` (recent warnings)
- `GET /api/prefs`, `POST /api/prefs {"theme": "light"|"dark"}`: saved screen settings (also in `/api/config` as `prefs`)
- `GET /api/status`: debug counters (lookup queue length, requests made, cache sizes, active alerts, views being polled)

## Running (WSL / PC)
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
# open http://localhost:8000 in the Windows browser
pytest
```
For a small-screen preview, use Chrome DevTools device mode at 480×320 and 800×480.

## Planned extensions (keep the hooks)
- **AI commentary**: hook into `poller.check_wow()`, which returns the planes that just came overhead. Ask Claude Haiku for a fun one-line fact (key from `.env`) and store it as `commentary`. The frontend shows it and can speak it with `speechSynthesis`.
- **On the back burner** (user's call, 2026-12-20): events pub/sub and the `sightings` table for a daily "today's sky" summary.
- **Idea:** hide adsbdb routes that are implausible (for example a plane descending into LHR "going to Brisbane").

## The Pi (deployed 2026-12-20)
- Pi 3 Model B, Raspbian **Bookworm 32-bit (armv7l)**, Python 3.11.2, 1 GB RAM. SSH: `<user>@<pi-ip>` (key auth from WSL; passwordless sudo). The real address is in `CLAUDE.local.md` (gitignored).
- Screen: **Waveshare 3.5" (A)** 480×320 SPI, set up with **LCD-show**: `dtoverlay=waveshare35a:rotate=90`, and X (LXDE, lightdm autologin, X11) draws **directly to /dev/fb1 via fbdev**, with no GPU and no fbcp. Touch is ADS7846, calibrated in `/etc/X11/xorg.conf.d/99-calibration.conf`. **Don't upgrade the OS or touch the display setup.** LCD-show's `startx` in `~/.profile` starts an unused second X server (:1); it's harmless, so leave it.
- **Chromium won't make a window narrower than 500 px**, so in kiosk mode (`?kiosk=1`) `fitToScreen()` sizes the page to `screen.width`.
- The desktop takes about 95 s after power-on to appear.
- Layout: project in `~/whatsup` (copied with rsync, not git), venv in `~/whatsup/.venv`, cache in `~/whatsup/data/`.
- **Deploy a change** (from WSL): `rsync -az --exclude .venv --exclude data --exclude __pycache__ --exclude .pytest_cache --exclude .git --exclude .env ./ <user>@<pi-ip>:whatsup/`, then on the Pi `sudo systemctl restart whatsup` (Python/config changes) and/or `pkill -o chromium` (frontend changes; kiosk.sh relaunches it).
- Installed by `deploy/install.sh`: `whatsup.service` (systemd; sets `WHATSUP_ALLOW_SHUTDOWN=1`), `/etc/sudoers.d/whatsup-shutdown` (only `systemctl poweroff`), and `~/.config/lxsession/LXDE-pi/autostart`, which runs `deploy/kiosk.sh` (blanking off, waits for the server, Chromium `--kiosk`, relaunches on exit; log in `~/.cache/whatsup-kiosk.log`). Undo with `deploy/uninstall.sh`.
- **Test the overhead alert on the Pi:** `curl -X POST "http://<pi-ip>:8000/api/debug/simulate-wow?callsign=BAW801"` (from any machine on the Wi-Fi).
- Logs: `journalctl -u whatsup -f`. Screen capture: read `/dev/fb1` (480×320 RGB565).
- Power: ☰ menu → "Turn off / restart…" (bottom-left). It's only offered when the server has shutdown enabled, and only accepted from 127.0.0.1. The dialog has Cancel / Restart / Turn off.
- **Final screens:** the browser dies early in shutdown, so `deploy/whatsup-goodbye` (installed in `/usr/lib/systemd/system-shutdown/`, which runs at the very last moment) detaches the text console from the LCD and copies `/usr/local/share/whatsup/{off,restart}.raw` (480×320 RGB565) straight to `/dev/fb1`. The panel keeps the picture after halt. To change the images, edit `deploy/screens/screens.html`, run `python deploy/make_screens.py` on the dev machine (needs playwright + pillow), and re-run `install.sh`. To find the Pi's IP if it changes, look in ☰ → Device info.

## Working style
- The user tests one small step at a time. Build only the current step, then stop and say how to test it.
- Progress: steps 0–8 done; it runs on the Pi as a kiosk. Possible next steps: AI commentary, route plausibility check, events/sightings (on the back burner).
