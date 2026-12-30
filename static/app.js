// WhatsUp frontend. Plain JS, no build step. Keep it light for the Pi 3:
// markers are created once per plane and updated in place.
"use strict";

const LABEL_MIN_ZOOM = 10;   // show callsign labels at this zoom and closer
const ICON_PX = 44;          // touch target size
const CARD_AUTOCLOSE_MS = 60000;  // kiosk: tidy up if nobody closes the card
const DETAIL_RETRY_MS = 2000;     // re-ask while a lookup is pending
const DETAIL_MAX_RETRIES = 6;
const WOW_AUTOCLOSE_MS = 10000;   // "Plane overhead" card goes away after this

const PLANE_SVG =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" stroke="#0b0f14" ' +
  'stroke-width="0.8" stroke-linejoin="round" d="M12 1.5c.9 0 1.5.9 1.5 2.2v5.6l8 4.6v2.2' +
  'l-8-2.4v4.6l2.3 1.8v1.7L12 21l-3.8.8v-1.7l2.3-1.8v-4.6l-8 2.4v-2.2l8-4.6V3.7c0-1.3.6-2.2' +
  ' 1.5-2.2z"/></svg>';

let cfg = null;
let map = null;
let currentView = null;     // entry from cfg.views
let viewRing = null;        // blue ring around the current view
let baseLayer = null;       // map tiles (swapped for light mode)
let labelLayer = null;
let theme = "dark";
let lastTouch = Date.now();
let pendingOpenHex = null;  // open this plane's card once it appears (after a view switch)
const markers = new Map(); // hex -> { marker, rot, label }
const planesByHex = new Map(); // latest /api/planes entry per hex
let lastUpdated = null;
let lastOk = true;

// Tap card state
let selectedHex = null;
let cardDetail = null;      // last /api/plane/{hex} response for selectedHex
let cardCloseTimer = null;
let detailRetryTimer = null;

// WOW state
let wowShown = null;        // event id currently on screen
let wowDismissed = null;    // event id the user (or timer) closed: don't reshow it
let wowHex = null;
let wowTimer = null;
let quickPoll = false;      // set during a poll to make the next one come sooner
let pollTimer = null;
let pollInFlight = false;
let pollRerun = false;      // a poll was asked for while one was running

// ---- helpers ---------------------------------------------------------------

const $ = (id) => document.getElementById(id);

function fmtInt(n) {
  return Math.round(n).toLocaleString("en-GB");
}

// Low = warm, high = cool. Light mode uses deeper shades that stand out on the pale map.
const ALT_COLOURS = {
  dark: ["#9aa5b1", "#ff6b3d", "#ffcc33", "#5ad1ff", "#c8d6ff"],
  light: ["#6b7785", "#e8470c", "#e0a100", "#1688c9", "#3949ab"],
};

function altColour(p) {
  const c = ALT_COLOURS[theme] || ALT_COLOURS.dark;
  if (p.alt_ft == null) return c[0];
  if (p.alt_ft < 3000) return c[1];
  if (p.alt_ft < 10000) return c[2];
  if (p.alt_ft < 25000) return c[3];
  return c[4];
}

async function getJSON(url, timeoutMs = 8000) {
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(url, { signal: ctrl.signal, cache: "no-store" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return await r.json();
  } finally {
    clearTimeout(t);
  }
}

// ---- map setup -------------------------------------------------------------

function initMap() {
  const home = [cfg.home.lat, cfg.home.lon];
  map = L.map("map", {
    zoomSnap: 1,                // whole zoom levels: crisp tiles, no seams (fractional zoom scales tiles)
    fadeAnimation: false,       // cheaper on the Pi
    attributionControl: false,
    zoomControl: false,
    maxZoom: cfg.tile_max_zoom,
  });
  L.control.zoom({ position: "topright" }).addTo(map);
  // No "Leaflet" prefix; the map-data credit itself must stay (tile licence).
  L.control.attribution({ position: "bottomleft", prefix: false })
    .addAttribution(cfg.data_attribution)   // adsb.fi's terms require crediting them
    .addTo(map);
  baseLayer = L.tileLayer(tileUrls().base, {
    attribution: cfg.tile_attribution,
    maxZoom: cfg.tile_max_zoom,
    detectRetina: false,
  }).addTo(map);
  if (tileUrls().labels) {
    labelLayer = L.tileLayer(tileUrls().labels, { maxZoom: cfg.tile_max_zoom, detectRetina: false })
      .addTo(map);
  }

  currentView = cfg.views[0];   // home
  viewRing = L.circle(home, {
    radius: currentView.radius_km * 1000,
    color: "#5ad1ff",
    weight: 1,
    opacity: 0.35,
    fill: false,
    interactive: false,
  }).addTo(map);
  recenter();
  buildViewButtons();

  L.circle(home, {
    radius: cfg.wow.max_distance_km * 1000,
    color: "#ffcc33",
    weight: 1,
    opacity: 0.5,
    dashArray: "4 4",
    fill: false,
    interactive: false,
  }).addTo(map);
  L.marker(home, {
    icon: L.divIcon({ className: "home-icon", iconSize: [14, 14] }),
    interactive: false,
    keyboard: false,
  }).addTo(map);

  map.on("zoomend", updateLabelVisibility);
  map.on("moveend", updateSearchButton);
  $("search-area").addEventListener("click", searchThisArea);
  updateLabelVisibility();
  // Any touch counts as activity (for returning to Home when idle).
  document.addEventListener("pointerdown", () => { lastTouch = Date.now(); }, true);
  map.on("click", closeCard);   // tap empty map to close (marker taps don't bubble here)
  $("card-close").addEventListener("click", closeCard);
  $("wow-close").addEventListener("click", (e) => {
    e.stopPropagation();   // just close; don't open the detail card
    dismissWow();
  });
  $("wow").addEventListener("click", () => {   // tap the WOW card: swap to the detail card
    const hex = wowHex;
    dismissWow();
    if (!hex) return;
    if (planesByHex.has(hex)) openCard(hex);
    else {                    // overhead plane is at home, but we're looking elsewhere
      pendingOpenHex = hex;
      switchView("home");
    }
  });
  $("card").addEventListener("click", () => {  // any touch on the card restarts the auto-close
    if (!selectedHex) return;
    clearTimeout(cardCloseTimer);
    cardCloseTimer = setTimeout(closeCard, CARD_AUTOCLOSE_MS);
  });
}

function recenter() {
  const v = currentView;
  if (v.id === "home" && cfg.zoom > 0) {
    map.setView([v.lat, v.lon], cfg.zoom);
    return;
  }
  // Zoom that fits the ring, then `zoom_offset` steps closer (like pressing + that many times).
  // Bounds come from the point: L.Circle.getBounds() only works once the map has a view.
  const ring = L.latLng(v.lat, v.lon).toBounds(v.radius_km * 2000);
  const fit = map.getBoundsZoom(ring, false, L.point(8, 8));
  const z = Math.min(fit + (cfg.zoom_offset || 0), map.getMaxZoom());
  map.setView([v.lat, v.lon], z, { animate: false });
}

// ---- views (Home / LHR / LGW / ...) ------------------------------------------

function buildViewButtons() {
  const nav = $("views");
  nav.replaceChildren();
  if (cfg.views.length < 2) return;   // only Home: no buttons needed
  for (const v of cfg.views) {
    const b = document.createElement("button");
    b.className = "view-btn" + (v.id === "home" ? " home" : "");
    b.dataset.view = v.id;
    b.textContent = v.label;
    b.setAttribute("aria-label", v.name);
    b.addEventListener("click", () => {
      pendingOpenHex = null;   // a deliberate choice cancels any "open that plane later"
      switchView(v.id);
    });
    nav.append(b);
  }
  markActiveButton();
}

function markActiveButton() {
  for (const b of $("views").children) {
    b.classList.toggle("active", b.dataset.view === currentView.id);
  }
}

function switchView(id) {
  const v = cfg.views.find((x) => x.id === id) || cfg.views[0];
  if (v.id === currentView.id) {   // tapping the active button re-centres
    recenter();
    return;
  }
  showView(v, true);
}

function showView(v, centre) {
  currentView = v;
  closeCard();
  for (const m of markers.values()) m.marker.remove();   // different area: start fresh
  markers.clear();
  planesByHex.clear();
  lastUpdated = null;
  $("count").textContent = "–";
  viewRing.setLatLng([v.lat, v.lon]).setRadius(v.radius_km * 1000);
  if (centre) recenter();
  markActiveButton();
  updateSearchButton();
  $("viewname").textContent = v.id === "home" ? "" : `· ${v.name}`;
  document.body.classList.toggle("away", v.id !== "home");   // narrow screens drop the date then
  poll();   // fetch the new area now
}

// ---- "Search this area" ------------------------------------------------------------

const AREA_MIN_KM = 5, AREA_MAX_KM = 40;   // same limits as the server (app/views.py)

// The circle that fits on screen: centre to the nearest edge, a little inside it.
function screenRadiusKm() {
  const c = map.getCenter();
  const b = map.getBounds();
  return 0.9 * Math.min(c.distanceTo([b.getNorth(), c.lng]), c.distanceTo([c.lat, b.getEast()])) / 1000;
}

function areaHere() {
  const c = map.getCenter();
  const r = Math.round(Math.min(AREA_MAX_KM, Math.max(AREA_MIN_KM, screenRadiusKm())));
  const lat = c.lat.toFixed(3);
  const lon = L.Util.wrapNum(c.lng, [-180, 180], true).toFixed(3);
  return { id: `area:${lat},${lon},${r}`, name: "This area", label: "", custom: true,
           lat: Number(lat), lon: Number(lon), latStr: lat, lonStr: lon, radius_km: r };
}

// Show the button once the map has been dragged well away from the watched area, or zoomed
// out well past its ring.
function updateSearchButton() {
  if (!map || !currentView) return;
  const screenR = screenRadiusKm();
  const offKm = map.getCenter().distanceTo([currentView.lat, currentView.lon]) / 1000;
  const moved = offKm > Math.max(1, screenR * 0.4) || screenR > currentView.radius_km * 1.5;
  $("search-area").hidden = !moved || areaHere().id === currentView.id;
}

function searchThisArea() {
  pendingOpenHex = null;
  showView(areaHere(), false);
}

// ---- kiosk ------------------------------------------------------------------

// Chromium's minimum window width is 500 px; the Pi's LCD is 480. If the window is bigger than
// the physical screen, shrink the page to the screen so nothing ends up off the edge.
function fitToScreen() {
  const w = Math.min(window.innerWidth, screen.width);
  const h = Math.min(window.innerHeight, screen.height);
  if (w < window.innerWidth || h < window.innerHeight) {
    document.body.classList.add("fit-screen");
    document.body.style.width = `${w}px`;
    document.body.style.height = `${h}px`;
  }
}

// ---- menu (☰ bottom-left): Weather, and on the Pi Turn off / restart ------------------

let confirmTimer = null;
let menuTimer = null;

function openMenu() {
  $("menu").hidden = false;
  updateOverlayClass();
  clearTimeout(menuTimer);
  menuTimer = setTimeout(closeMenu, 15000);
}

function closeMenu() {
  clearTimeout(menuTimer);
  $("menu").hidden = true;
  updateOverlayClass();
}

function initMenu() {
  $("menu-btn").addEventListener("click", (e) => {
    e.stopPropagation();
    $("menu").hidden ? openMenu() : closeMenu();
  });
  // Any tap outside the menu closes it (capture phase, so the map doesn't need to cooperate).
  document.addEventListener("click", (e) => {
    if (!$("menu").hidden && !$("menu").contains(e.target) && e.target !== $("menu-btn")) closeMenu();
  }, true);
  $("menu-weather").addEventListener("click", () => { closeMenu(); openWeather(); });
  $("menu-device").addEventListener("click", () => { closeMenu(); openDevice(); });
  $("menu-theme").addEventListener("click", () => {
    closeMenu();
    setTheme(theme === "light" ? "dark" : "light");
  });
  $("device-close").addEventListener("click", closeDevice);
  $("device").addEventListener("pointerdown", () => {   // reading it: keep it open
    clearTimeout(deviceTimer);
    deviceTimer = setTimeout(closeDevice, DEVICE_AUTOCLOSE_MS);
  });
  $("wx").addEventListener("click", openWeather);
  $("weather-close").addEventListener("click", closeWeather);

  if (!cfg.can_shutdown) return;   // power controls: Pi only
  $("menu-power").hidden = false;
  $("menu-power").addEventListener("click", () => {
    closeMenu();
    $("confirm").hidden = false;
    clearTimeout(confirmTimer);
    confirmTimer = setTimeout(() => { $("confirm").hidden = true; }, 30000);  // forgotten? cancel
  });
  $("confirm-no").addEventListener("click", () => { $("confirm").hidden = true; });
  $("confirm").addEventListener("click", (e) => {     // tap outside the box = cancel
    if (e.target === $("confirm")) $("confirm").hidden = true;
  });
  $("confirm-yes").addEventListener("click", () => power("shutdown"));
  $("confirm-restart").addEventListener("click", () => power("reboot"));
}

// ---- weather (Open-Meteo via /api/weather) ----------------------------------------

const WEATHER_POLL_MS = 5 * 60 * 1000;     // the server itself refreshes every 15 min
const WEATHER_AUTOCLOSE_MS = 60000;
let weather = null;
let weatherTimer = null;

// Small inline SVG icons (no emoji: the Pi's Chromium may not have an emoji font).
const SUN = '<circle cx="12" cy="12" r="4.5" fill="#ffcc33"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1" stroke="#ffcc33" stroke-width="2" stroke-linecap="round"/>';
const CLOUD = (y = 0, c = "#c5ced8") => `<path transform="translate(0 ${y})" d="M7 19h10.5a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6-1.2A4.6 4.6 0 0 0 7 19z" fill="${c}"/>`;
const SMALL_SUN = '<circle cx="8" cy="8" r="3.6" fill="#ffcc33"/><path d="M8 1.5v1.8M1.5 8h1.8M3.4 3.4l1.3 1.3M12.6 3.4l-1.3 1.3" stroke="#ffcc33" stroke-width="1.6" stroke-linecap="round"/>';
const MOON = '<path d="M15 3a8.5 8.5 0 1 0 6 13.5A7 7 0 0 1 15 3z" fill="#e8d9a0"/>';
const SMALL_MOON = '<path d="M9 2a5.5 5.5 0 1 0 4 8.5A4.5 4.5 0 0 1 9 2z" fill="#e8d9a0"/>';
const DROPS = (n) => [7, 12, 17].slice(0, n).map((x) => `<path d="M${x} 18.5l-1.2 3" stroke="#5aa9ff" stroke-width="2" stroke-linecap="round"/>`).join("");
const WX_ICONS = {
  sun: SUN,
  moon: MOON,
  partly: SMALL_SUN + CLOUD(1),
  "partly-night": SMALL_MOON + CLOUD(1),
  cloud: CLOUD(),
  fog: CLOUD(-3) + '<path d="M4 19h16M6 22h12" stroke="#8a96a3" stroke-width="2" stroke-linecap="round"/>',
  drizzle: CLOUD(-3) + DROPS(2),
  rain: CLOUD(-3) + DROPS(3),
  snow: CLOUD(-3) + '<g fill="#fff"><circle cx="7" cy="20" r="1.4"/><circle cx="12" cy="21.5" r="1.4"/><circle cx="17" cy="20" r="1.4"/></g>',
  thunder: CLOUD(-3, "#9aa5b1") + '<path d="M13 15l-3 4h3l-2 4" fill="none" stroke="#ffcc33" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>',
};

function wxIcon(el, key) {
  // Our own constant SVG strings only (never data from the network).
  el.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${WX_ICONS[key] || WX_ICONS.cloud}</svg>`;
}

const fmtTemp = (t) => (t == null ? "–" : `${t}°`);

async function loadWeather() {
  try {
    const w = await getJSON("/api/weather");
    if (w.current) weather = w;
  } catch (e) {
    console.warn("weather failed", e);
  }
  renderWeatherSummary();
  if (!$("weather").hidden) renderWeatherPanel();
}

function renderWeatherSummary() {
  if (!weather) return;
  wxIcon($("wx-icon"), weather.current.icon);
  $("wx-temp").textContent = `${weather.current.temp_c ?? "–"}°C`;
  $("wx").hidden = false;
}

const WX_UPDATED = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

function renderWeatherPanel() {
  const days = $("wx-days");
  days.textContent = "";
  if (!weather) {
    $("wx-now-icon").textContent = "";
    $("wx-now-temp").textContent = "";
    $("wx-now-text").textContent = "Weather not available yet";
    $("wx-now-sub").textContent = cfg.weather_name || "";
    $("wx-foot").textContent = "";
    return;
  }
  const c = weather.current;
  wxIcon($("wx-now-icon"), c.icon);
  $("wx-now-temp").textContent = `${c.temp_c ?? "–"}°C`;
  $("wx-now-text").textContent = c.text;
  $("wx-now-sub").textContent = [weather.place, c.wind_mph != null ? `wind ${c.wind_mph} mph` : null]
    .filter(Boolean).join(" · ");
  for (const d of weather.days || []) {
    const col = document.createElement("div");
    col.className = "wx-day";
    const label = document.createElement("div");
    label.className = "wx-label";
    label.textContent = d.label;
    const icon = document.createElement("div");
    icon.className = "wx-icon mid";
    wxIcon(icon, d.icon);
    const temps = document.createElement("div");
    temps.className = "wx-temps";
    const hi = document.createElement("b");
    hi.textContent = fmtTemp(d.max_c);
    const lo = document.createElement("span");
    lo.className = "muted";
    lo.textContent = ` ${fmtTemp(d.min_c)}`;
    temps.append(hi, lo);
    const rain = document.createElement("div");
    rain.className = "wx-rain";
    rain.textContent = d.rain_pct != null ? `${d.rain_pct}% rain` : "";
    const text = document.createElement("div");
    text.className = "wx-text muted";
    text.textContent = d.text;
    col.append(label, icon, temps, rain, text);
    days.append(col);
  }
  const updated = weather.updated ? `Updated ${WX_UPDATED.format(new Date(weather.updated * 1000))}` : "";
  $("wx-foot").textContent = [updated, weather.ok ? null : "(offline, showing last forecast)", weather.credit]
    .filter(Boolean).join(" · ");
}

function openWeather() {
  closeCard();
  closeDevice();
  renderWeatherPanel();
  $("weather").hidden = false;
  updateOverlayClass();
  clearTimeout(weatherTimer);
  weatherTimer = setTimeout(closeWeather, WEATHER_AUTOCLOSE_MS);
  loadWeather();   // freshen it in the background
}

function closeWeather() {
  clearTimeout(weatherTimer);
  $("weather").hidden = true;
  updateOverlayClass();
}

// The browser only lives a few more seconds once shutdown starts. The lasting message is
// painted onto the LCD by deploy/whatsup-goodbye at the very end ("Safe to unplug").
const GOODBYE = {
  shutdown: ["Shutting down…", "Wait for the screen to say \u201cSafe to unplug\u201d (about 20 seconds)."],
  reboot: ["Restarting…", "The plane map will be back in about 2 minutes."],
};

async function power(action) {
  clearTimeout(confirmTimer);
  $("confirm").hidden = true;
  try {
    const r = await fetch(`/api/system/${action}`, { method: "POST" });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const [title, text] = GOODBYE[action];
    $("goodbye-title").textContent = title;
    $("goodbye-text").textContent = text;
    $("goodbye").hidden = false;
  } catch (e) {
    console.warn(`${action} failed`, e);
    alert(`Couldn't ${action === "reboot" ? "restart" : "shut down"}: ${e.message}`);
  }
}

function fmtUptime(s) {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

// ---- device info panel ---------------------------------------------------------------

const DEVICE_REFRESH_MS = 5000;
const DEVICE_AUTOCLOSE_MS = 60000;
let deviceTimer = null;
let deviceRefresh = null;
const HHMM = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });

function ago(t) {
  if (t == null) return "never";
  const s = Math.max(0, Math.round(Date.now() / 1000 - t));
  return s < 90 ? `${s} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : `at ${HHMM.format(new Date(t * 1000))}`;
}

function openDevice() {
  closeCard();
  closeWeather();
  $("dev-ssh").textContent = "…";
  $("device").hidden = false;
  updateOverlayClass();
  loadDeviceInfo();
  clearInterval(deviceRefresh);
  deviceRefresh = setInterval(loadDeviceInfo, DEVICE_REFRESH_MS);
  clearTimeout(deviceTimer);
  deviceTimer = setTimeout(closeDevice, DEVICE_AUTOCLOSE_MS);
}

function closeDevice() {
  clearTimeout(deviceTimer);
  clearInterval(deviceRefresh);
  $("device").hidden = true;
  updateOverlayClass();
}

async function loadDeviceInfo() {
  let i;
  try {
    i = await getJSON("/api/system/info");
  } catch (e) {
    $("dev-ssh").textContent = "Device info unavailable";
    return;
  }
  if ($("device").hidden) return;
  $("dev-ssh").textContent = i.ssh || "No network address";
  const sig = i.wifi_signal;
  const rows = [
    ["IP address", i.ips.length ? i.ips.join(", ") : "none", !i.ips.length],
    ["Wi-Fi", [i.wifi || (sig ? sig.iface : "not connected"),
               sig ? `signal ${Math.min(100, sig.quality_pct)}% (${sig.dbm} dBm)` : null].filter(Boolean).join(" · "),
     !i.wifi && !sig],
    ["Name", i.hostname],
    ["Power", i.power_warnings == null ? null
      : i.power_warnings.length ? i.power_warnings.join(", ") : "OK", (i.power_warnings || []).length > 0],
    ["Temperature", i.temp_c != null ? `${i.temp_c.toFixed(0)} °C` : null, i.temp_c >= 75],
    ["Memory", [i.mem_available_mb != null ? `${i.mem_available_mb} MB free` : null,
                i.disk_free_gb != null ? `disk ${i.disk_free_gb} GB free` : null].filter(Boolean).join(" · ") || null],
    ["Load", i.load_1m != null ? i.load_1m.toFixed(2) : null],
    ["Up", [i.uptime_s != null ? `Pi ${fmtUptime(i.uptime_s)}` : null,
            `app ${fmtUptime(Date.now() / 1000 - i.server_started)}`].filter(Boolean).join(" · ")],
    ["Planes", i.feed_error ? `${i.provider}: ${i.feed_error}`
      : `${i.planes} via ${i.provider} · ${ago(i.feed_updated)}`, !!i.feed_error],
    ["Weather", i.weather_error ? i.weather_error : `updated ${ago(i.weather_updated)}`, !!i.weather_error],
    ["Lookups", `${i.lookups_queued} waiting`],
  ];
  const dl = $("dev-rows");
  dl.textContent = "";
  for (const [label, value, bad] of rows) {
    if (value == null || value === "") continue;
    const dt = document.createElement("dt");
    dt.textContent = label;
    const dd = document.createElement("dd");
    dd.textContent = value;
    if (bad) dd.className = "bad";
    dl.append(dt, dd);
  }
  const ul = $("dev-msgs");
  ul.textContent = "";
  for (const m of i.messages.length ? i.messages : [{ time: null, level: "info", text: "None" }]) {
    const li = document.createElement("li");
    li.className = m.level;
    li.textContent = m.time ? `${HHMM.format(new Date(m.time * 1000))}  ${m.text}` : m.text;
    ul.append(li);
  }
}

// ---- light / dark mode (saved on the server: the kiosk browser forgets everything) ----

function tileUrls() {
  const light = theme === "light" && cfg.tile_url_light;
  return {
    base: light ? cfg.tile_url_light : cfg.tile_url,
    labels: light ? cfg.tile_labels_url_light : cfg.tile_labels_url,
  };
}

function applyTheme(t) {
  theme = t === "light" ? "light" : "dark";
  document.body.classList.toggle("light", theme === "light");
  $("menu-theme").textContent = theme === "light" ? "Dark mode" : "Light mode";
  if (!map) return;
  const u = tileUrls();
  viewRing.setStyle(theme === "light" ? { color: "#1688c9", opacity: 0.6 } : { color: "#5ad1ff", opacity: 0.35 });
  baseLayer.setUrl(u.base);
  if (labelLayer && u.labels) labelLayer.setUrl(u.labels);
  for (const [hex, m] of markers) {   // recolour planes now rather than at the next poll
    const p = planesByHex.get(hex);
    if (p) updateMarker(m, p);
  }
}

async function setTheme(t) {
  applyTheme(t);
  try {
    await fetch("/api/prefs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theme }),
    });
  } catch (e) {
    console.warn("couldn't save theme", e);
  }
}

function checkIdleReturn() {
  const limit = cfg.view_idle_return_s * 1000;
  if (limit > 0 && currentView.id !== "home" && Date.now() - lastTouch > limit) switchView("home");
}

function updateLabelVisibility() {
  map.getContainer().classList.toggle("show-labels", map.getZoom() >= LABEL_MIN_ZOOM);
}

// ---- planes ----------------------------------------------------------------

function createMarker(p) {
  const el = document.createElement("div");
  const rot = document.createElement("div");
  rot.className = "rot";
  rot.innerHTML = PLANE_SVG;
  const label = document.createElement("div");
  label.className = "label";
  el.append(rot, label);

  const marker = L.marker([p.lat, p.lon], {
    icon: L.divIcon({
      className: "plane-icon",
      html: el,
      iconSize: [ICON_PX, ICON_PX],
      iconAnchor: [ICON_PX / 2, ICON_PX / 2],
    }),
    keyboard: false,
  }).addTo(map);
  marker.on("click", () => openCard(p.hex));
  return { marker, rot, label, track: undefined, colour: undefined, text: undefined, wow: false };
}

function updateMarker(m, p) {
  m.marker.setLatLng([p.lat, p.lon]);
  // Only touch the DOM when something actually changed.
  if (p.track !== m.track) {
    m.rot.style.transform = p.track == null ? "" : `rotate(${p.track}deg)`;
    m.track = p.track;
  }
  const colour = altColour(p);
  if (colour !== m.colour) {
    m.rot.style.color = colour;
    m.colour = colour;
  }
  const text = p.callsign || p.hex.toUpperCase();
  if (text !== m.text) {
    m.label.textContent = text;
    m.text = text;
  }
  if (!!p.wow !== m.wow) {
    m.wow = !!p.wow;
    m.marker.getElement()?.classList.toggle("wow", m.wow);
  }
  // Higher planes drawn on top; a WOW plane above everything.
  m.marker.setZIndexOffset(p.wow ? 10000 : Math.round(p.alt_ft || 0) / 10);
}

function renderPlanes(planes) {
  const seen = new Set();
  planesByHex.clear();
  for (const p of planes) {
    seen.add(p.hex);
    planesByHex.set(p.hex, p);
    let m = markers.get(p.hex);
    if (!m) {
      m = createMarker(p);
      markers.set(p.hex, m);
    }
    updateMarker(m, p);
  }
  for (const [hex, m] of markers) {
    if (!seen.has(hex)) {
      m.marker.remove();
      markers.delete(hex);
    }
  }
  document.getElementById("count").textContent = planes.length;

  if (selectedHex) {
    if (planesByHex.has(selectedHex)) renderCard();
    else closeCard(); // flew out of range
  }
}

// ---- tap card --------------------------------------------------------------

function setSelectedMarker(hex, on) {
  const el = hex && markers.get(hex)?.marker.getElement();
  if (el) el.classList.toggle("selected", on);
}

function openCard(hex) {
  if (selectedHex && selectedHex !== hex) setSelectedMarker(selectedHex, false);
  selectedHex = hex;
  cardDetail = null;
  setSelectedMarker(hex, true);
  $("c-photo-wrap").hidden = true;
  $("c-photo").removeAttribute("src");
  $("c-logo").hidden = true;
  $("c-logo").removeAttribute("src");
  renderCard();            // instantly, from live data
  closeWeather();
  closeDevice();
  $("card").hidden = false;
  updateOverlayClass();
  loadDetail(hex, 0);      // then fill in route/aircraft
  clearTimeout(cardCloseTimer);
  cardCloseTimer = setTimeout(closeCard, CARD_AUTOCLOSE_MS);
}

function closeCard() {
  setSelectedMarker(selectedHex, false);
  selectedHex = null;
  cardDetail = null;
  clearTimeout(cardCloseTimer);
  clearTimeout(detailRetryTimer);
  $("card").hidden = true;
  updateOverlayClass();
}

async function loadDetail(hex, attempt) {
  clearTimeout(detailRetryTimer);
  let d;
  try {
    d = await getJSON(`/api/plane/${encodeURIComponent(hex)}`);
  } catch (e) {
    console.warn("detail failed", e);
    d = null;
  }
  if (hex !== selectedHex) return; // user tapped something else meanwhile
  if (d) {
    cardDetail = d;
    renderCard();
  }
  const pending = !d || d.route_status === "pending" || d.aircraft_status === "pending";
  if (pending && attempt < DETAIL_MAX_RETRIES) {
    detailRetryTimer = setTimeout(() => loadDetail(hex, attempt + 1), DETAIL_RETRY_MS);
  }
}

function renderCard() {
  const p = planesByHex.get(selectedHex);
  if (!p) return;
  const d = cardDetail;
  const ac = d?.aircraft || null;
  const route = d?.route || null;

  $("c-callsign").textContent = p.callsign || p.hex.toUpperCase();
  $("c-airline").textContent = d?.airline || p.route?.airline || "";

  // Route line: prefer full detail, fall back to the summary in /api/planes.
  let routeText, cities, unknown;
  const s = p.route;
  if (route) {
    const o = route.origin, t = route.destination;
    routeText = `${o?.iata || o?.icao || "?"} → ${t?.iata || t?.icao || "?"}`;
    cities = `${o?.city || o?.name || "?"} → ${t?.city || t?.name || "?"}`;
  } else if (s && (s.from || s.to)) {
    routeText = `${s.from || "?"} → ${s.to || "?"}`;
    cities = `${s.from_city || "?"} → ${s.to_city || "?"}`;
  } else {
    const pending = d ? d.route_status === "pending" : p.route_status === "pending";
    routeText = pending ? "Looking up…" : "Route unknown";
    cities = "";
    unknown = true;
  }
  $("c-route").textContent = routeText;
  $("c-route").classList.toggle("unknown", !!unknown);
  $("c-cities").textContent = cities;

  // Aircraft
  let type = p.type || "Unknown type";
  if (ac?.type) type = [ac.manufacturer, ac.type].filter(Boolean).join(" ");
  $("c-type").textContent = type;
  $("c-reg").textContent = ac?.registration || p.registration || "–";

  // Live numbers (update every poll)
  let alt = "–";
  if (p.on_ground) alt = "Ground";
  else if (p.alt_ft != null) {
    const arrow = p.vrate_fpm > 300 ? " ↑" : p.vrate_fpm < -300 ? " ↓" : "";
    alt = `${fmtInt(p.alt_ft)} ft${arrow}`;
  }
  $("c-alt").textContent = alt;
  $("c-speed").textContent = p.gs_kt != null ? `${fmtInt(p.gs_kt)} kt` : "–";
  $("c-dist").textContent = `${p.dist_km.toFixed(1)} km`;

  // Airline logo (server downloads it once and caches it). Hide if there isn't one.
  const logoUrl = d?.logo_url;
  const logo = $("c-logo");
  if (logoUrl && logo.getAttribute("src") !== logoUrl) {
    logo.onload = () => { if (logo.getAttribute("src") === logoUrl) logo.hidden = false; };
    logo.onerror = () => { logo.hidden = true; };
    logo.src = logoUrl;
  } else if (!logoUrl) {
    logo.hidden = true;
  }

  // Photo: thumbnail only (small download for the Pi). Hide if missing or broken.
  const url = ac?.photo_thumb || ac?.photo;
  const img = $("c-photo");
  if (url && img.getAttribute("src") !== url) {
    img.onload = () => { if (img.getAttribute("src") === url) $("c-photo-wrap").hidden = false; };
    img.onerror = () => { $("c-photo-wrap").hidden = true; };
    img.src = url;
  } else if (!url) {
    $("c-photo-wrap").hidden = true;
  }
}

// ---- WOW PLANE! ------------------------------------------------------------

function handleWow(w) {
  if (!w) {
    if (wowShown) hideWow();
    return;
  }
  if (w.event !== wowShown && w.event !== wowDismissed) {
    wowShown = w.event;
    closeCard();
    closeWeather();
    closeDevice();
    closeMenu();
    $("wow").hidden = false;
    updateOverlayClass();
    flash();
    clearTimeout(wowTimer);
    wowTimer = setTimeout(dismissWow, WOW_AUTOCLOSE_MS);
  }
  if (w.event === wowShown) {
    wowHex = w.hex;
    renderWow(w);   // refresh numbers / route each poll
    if (w.route_status === "pending") quickPoll = true;  // don't leave "Looking up…" for a full poll
  }
}

function flash() {
  const f = $("flash");
  f.classList.remove("go");
  void f.offsetWidth;          // restart the CSS animation
  f.classList.add("go");
}

function renderWow(w) {
  $("w-who").textContent = [w.callsign || w.hex.toUpperCase(), w.airline].filter(Boolean).join(" · ");
  const r = w.route;
  const dest = r && (r.to_city || r.to);
  const destEl = $("w-dest");
  if (dest) {
    destEl.textContent = dest;
    destEl.classList.remove("unknown");
    $("w-going").hidden = false;
    $("w-from").textContent = `from ${r.from_city || r.from || "?"} · ${r.from || "?"} → ${r.to || "?"}`;
  } else {
    destEl.textContent = w.route_status === "pending" ? "Looking up…" : "Route unknown";
    destEl.classList.add("unknown");
    $("w-going").hidden = true;
    $("w-from").textContent = "";
  }
  const bits = [];
  if (w.alt_ft != null) {
    const arrow = w.vrate_fpm > 300 ? " ↑" : w.vrate_fpm < -300 ? " ↓" : "";
    bits.push(`${fmtInt(w.alt_ft)} ft${arrow}`);
  }
  if (w.gs_kt != null) bits.push(`${fmtInt(w.gs_kt)} kt`);
  bits.push(`${w.dist_km.toFixed(1)} km away`);
  $("w-facts").textContent = bits.join(" · ") + (w.type ? `\n${w.type}` : "");
}

function hideWow() {
  clearTimeout(wowTimer);
  wowShown = null;
  $("wow").hidden = true;
  updateOverlayClass();
}

function dismissWow() {
  wowDismissed = wowShown;
  hideWow();
}

// ---- status ----------------------------------------------------------------

const CLOCK_TIME = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
const CLOCK_DATE = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });

function renderClock() {
  const now = new Date();
  $("clock-time").textContent = CLOCK_TIME.format(now);       // 16:05 (the Pi's time zone)
  $("clock-date").textContent = CLOCK_DATE.format(now);       // Sun 20 Dec
}

function updateOverlayClass() {
  document.body.classList.toggle("overlay-open",
    !$("card").hidden || !$("wow").hidden || !$("weather").hidden || !$("menu").hidden ||
    !$("device").hidden);
}

function renderStatus() {
  renderClock();
  const status = document.getElementById("status");
  const age = document.getElementById("age");
  if (lastUpdated == null) {
    age.textContent = lastOk ? "· loading…" : "· offline";
    status.classList.toggle("stale", !lastOk);
    return;
  }
  const secs = Math.max(0, Math.round(Date.now() / 1000 - lastUpdated));
  const stale = !lastOk || secs > cfg.poll_seconds * 3;
  age.textContent = stale ? `· ${secs}s old` : "";
  status.classList.toggle("stale", stale);
}

// ---- main loop ---------------------------------------------------------------

async function poll() {
  if (pollInFlight) {        // e.g. view switched mid-request: run again right after
    pollRerun = true;
    return;
  }
  pollInFlight = true;
  clearTimeout(pollTimer);
  const v = currentView;
  const url = v.custom
    ? `/api/planes?view=area&lat=${v.latStr}&lon=${v.lonStr}&r=${v.radius_km}`
    : `/api/planes?view=${encodeURIComponent(v.id)}`;
  try {
    const data = await getJSON(url);
    if (v === currentView && v.custom) v.id = data.view;   // the server's name for this area
    if (data.view === currentView.id) {   // ignore answers for a view we've left
      lastUpdated = data.updated;
      lastOk = data.ok;
      renderPlanes(data.planes);
      if (data.updated == null) quickPoll = true;   // new view still loading
      if (pendingOpenHex && planesByHex.has(pendingOpenHex)) {
        openCard(pendingOpenHex);
        pendingOpenHex = null;
      }
    }
    handleWow(data.wow);   // always about home, whichever view is showing
  } catch (e) {
    lastOk = false;
    console.warn("poll failed", e);
  } finally {
    pollInFlight = false;
  }
  renderStatus();
  const ms = pollRerun ? 0 : quickPoll ? 1500 : cfg.poll_seconds * 1000;
  pollRerun = quickPoll = false;
  pollTimer = setTimeout(poll, ms);
}

async function start() {
  for (;;) {
    try {
      cfg = await getJSON("/api/config");
      break;
    } catch (e) {
      console.warn("waiting for server…", e);
      await new Promise((r) => setTimeout(r, 3000)); // server may still be booting on the Pi
    }
  }
  // Testing aid: open the page with ?simulate=wow (optionally &callsign=XYZ123).
  const params = new URLSearchParams(location.search);
  if (params.get("simulate") === "wow") {
    const cs = params.get("callsign") || "BAW801";
    try {
      await fetch(`/api/debug/simulate-wow?callsign=${encodeURIComponent(cs)}`, { method: "POST" });
    } catch (e) {
      console.warn("simulate failed", e);
    }
  }
  if (params.get("kiosk") === "1") {
    document.body.classList.add("kiosk");
    fitToScreen();
  }
  renderClock();
  theme = (cfg.prefs && cfg.prefs.theme) || "dark";
  initMap();
  applyTheme(theme);
  initMenu();
  poll();
  loadWeather();
  setInterval(loadWeather, WEATHER_POLL_MS);
  setInterval(renderStatus, 1000);
  setInterval(checkIdleReturn, 10000);
}

start();
