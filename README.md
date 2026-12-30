# WhatsUp ✈ planes overhead

A live map of the planes flying near your home, made for a Raspberry Pi with a small touchscreen. Tap a plane to see where it's going. When one flies right overhead, the screen flashes and tells you its destination.

| Map (dark) | Map (light) |
|---|---|
| ![Dark map with planes around London](docs/screenshots/map-dark.png) | ![Light map](docs/screenshots/map-light.png) |
| **Weather forecast** | **Menu** |
| ![Weather panel](docs/screenshots/weather.png) | ![Menu](docs/screenshots/menu.png) |
| **Plane overhead alert** | |
| ![Plane overhead alert: "Going to London"](docs/screenshots/overhead-alert.png) | |

*The screenshots use the example location (central London), recorded weather and route data, and made-up demo planes.*

## How it was built: learning to build with AI

I'm using this project to **learn AI-assisted software development**: how to turn an idea into a working product by directing an AI coding agent.

**The code was written by [Claude Code](https://claude.com/claude-code)**, Anthropic's AI coding agent, and I'm upfront about that. Everything around the code was my job:

- **Idea and spec.** It started as a Christmas present: a display at home that shows the planes overhead. I wrote the first brief, which covered:
  - what the display should show
  - which free data sources to use, and to cache data and stay within their request limits
  - keeping settings in a config file and keys in an untracked `.env`
  - leaving room for later features such as AI commentary.

  I asked the agent to ask me questions and propose a plan before writing any code.
- **Building in small steps.** I split the work into small stages and tested each one before moving on, first in a browser on my PC and then on the real device.
- **Testing and feedback.** I used it like a real user and reported what was wrong, for example:
  - a black screen on the first map
  - the plane card covering the zoom buttons
  - the alert being too easy to miss, and closing too fast.
- **Decisions.** I made the product decisions:
  - which data source to switch to when we hit a rate limit
  - which features to add next (airport views, airline logos, weather, light/dark mode, device info, safe shutdown)
  - what to put on hold.
- **Hardware.** I set up the Raspberry Pi, the 3.5" touchscreen driver, Wi-Fi and SSH access, and ran the device as a kiosk at home.
- **Publishing it safely.** Before making the repo public, I had my home location, network details and email removed from everything in it.

**What I'm learning:**
- writing clear requirements
- breaking work into steps I can test
- checking an AI's output on real hardware rather than trusting it
- giving the agent good context: [`CLAUDE.md`](CLAUDE.md) is the project brief it keeps up to date and reads at the start of each session
- using git and GitHub
- keeping secrets and personal data out of a public project.

[`CLAUDE.md`](CLAUDE.md) is also the most detailed technical description of how the project works.

## Features

- **Live map** of planes within 40 km, rotated to their heading and coloured by altitude. It refreshes every 5 seconds.
- **Tap a plane** for a card with the airline logo, callsign, origin → destination, aircraft type, altitude, speed and a photo.
- **"Plane overhead" alert**: the screen flashes and shows "Going to …" when a plane passes within 2 km of home.
- **Map views**: one-tap buttons for Home and nearby airports (Heathrow, Gatwick, Luton by default). **Search this area** fetches planes wherever you drag the map.
- **Weather**: the current temperature in the status bar, plus a forecast for today and the next 3 days.
- **☰ menu**:
  - weather
  - **Device info** (IP address, Wi-Fi signal, temperature, power warnings, recent errors)
  - **light/dark mode**
  - safe **Restart / Turn off**.
- **Designed for a Raspberry Pi 3 with a 480×320 screen**: large touch targets, cheap rendering (markers are updated in place and there are no per-frame animations), no build step and no CDN.

## Hardware

What I used:

- **Raspberry Pi 3 Model B** (Raspberry Pi OS Bookworm, 32-bit)
- **3.5" 480×320 SPI touchscreen**, a Waveshare 3.5" (A)-compatible display that plugs onto the Pi's GPIO pins ([the one I bought](https://www.aliexpress.com/item/32906213419.html)). It's driven by the LCD-show driver, with X drawing straight to the panel's framebuffer.
- Chromium in kiosk mode, started automatically at boot

It also works on any 800×480 screen, and in a normal browser on a PC.

## Data sources and credits

All of these are free and need no API key. Please respect their terms; they're for **personal, non-commercial use**.

| What | Source | Notes |
|---|---|---|
| Live aircraft | [adsb.fi](https://adsb.fi) open data | Limited to 1 request per second; the map must credit adsb.fi ([terms](https://github.com/adsbfi/opendata)) |
| Routes, aircraft, photos | [adsbdb](https://www.adsbdb.com) | Crowd-sourced, so routes are sometimes wrong; cached locally |
| Weather | [Open-Meteo](https://open-meteo.com) | CC BY 4.0 |
| Map tiles | Esri Dark/Light Gray Canvas | © Esri, HERE, Garmin, © OpenStreetMap contributors |
| Map library | [Leaflet](https://leafletjs.com) 1.9.4 | Included in `static/vendor/leaflet` (BSD-2-Clause, see its LICENSE) |

Airline logos are downloaded on first use from a third-party collection. They're cached on the device and never stored in this repository, because they're the airlines' trademarks.

## Run it on a PC

Requires Python 3.11+.

```bash
git clone https://github.com/Oliver-TWyer/Whats-Up.git && cd Whats-Up
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.toml config.toml     # then set [home] and [weather] to your location
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. To test the overhead alert without waiting for a plane, open http://localhost:8000/?simulate=wow.

`config.toml` is gitignored, so your home location stays on your own machine. All the settings are explained in [`config.example.toml`](config.example.toml): radius, refresh rate, alert distance, map views, map tiles and the weather location.

## Install on a Raspberry Pi

Copy the project to the Pi (for example to `~/whatsup`), create your `config.toml`, then run:

```bash
bash deploy/install.sh      # sets up a service, the kiosk browser at login, and the shutdown permission
```

It installs:
- a systemd service for the server
- an LXDE autostart entry that opens Chromium in kiosk mode
- a sudoers rule that allows only `systemctl poweroff` / `reboot`, for the on-screen power button
- a small shutdown hook that leaves a "Safe to unplug" image on the screen.

`bash deploy/uninstall.sh` undoes all of it.

## Tests

```bash
pytest
```

The tests never use the network: they run on recorded responses in `tests/fixtures/` and on the example config.

## Licence

[MIT](LICENSE) for this project's own code. The third-party data and libraries above have their own terms.
