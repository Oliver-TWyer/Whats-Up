"""System details for the "Device info" panel: how to SSH in, plus a quick health check.

Every item is optional: anything that can't be read (e.g. on the dev PC) is just left out.
"""
from __future__ import annotations

import asyncio
import getpass
import shutil
import socket
from pathlib import Path


async def _run(*cmd: str, timeout: float = 2.0) -> str | None:
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (OSError, asyncio.TimeoutError):
        return None
    return out.decode(errors="replace").strip() if proc.returncode == 0 else None


def _read(path: str) -> str | None:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


async def ip_addresses() -> list[str]:
    out = await _run("hostname", "-I")
    ips = [ip for ip in (out or "").split() if ":" not in ip]   # IPv4 first; IPv6 is noise here
    if ips:
        return ips
    try:  # fallback: which local address would reach the internet (no packet is sent)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return [s.getsockname()[0]]
    except OSError:
        return []


async def wifi_name() -> str | None:
    ssid = await _run("iwgetid", "-r")
    if ssid:
        return ssid
    out = await _run("nmcli", "-t", "-f", "active,ssid", "dev", "wifi")
    for line in (out or "").splitlines():
        if line.startswith("yes:"):
            return line[4:] or None
    return None


def uptime_s() -> float | None:
    raw = _read("/proc/uptime")
    return float(raw.split()[0]) if raw else None


def temperature_c() -> float | None:
    raw = _read("/sys/class/thermal/thermal_zone0/temp")
    try:
        return round(int(raw) / 1000, 1) if raw else None
    except ValueError:
        return None


def memory_available_mb() -> int | None:
    raw = _read("/proc/meminfo")
    for line in (raw or "").splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return None


def wifi_signal() -> dict | None:
    """Wi-Fi link quality from /proc/net/wireless: {"iface", "quality_pct", "dbm"}."""
    raw = _read("/proc/net/wireless")
    for line in (raw or "").splitlines()[2:]:
        parts = line.split()
        if len(parts) >= 4:
            try:
                quality = float(parts[2].rstrip("."))
                dbm = float(parts[3].rstrip("."))
            except ValueError:
                continue
            return {"iface": parts[0].rstrip(":"), "quality_pct": round(quality * 100 / 70),
                    "dbm": round(dbm)}
    return None


THROTTLE_BITS = {
    0: "Under-voltage now",
    1: "CPU speed capped now",
    2: "Throttled now",
    3: "Too hot now",
    16: "Under-voltage since boot",
    17: "CPU speed capped since boot",
    18: "Throttled since boot",
    19: "Too hot since boot",
}


def describe_throttled(value: int) -> list[str]:
    """The Pi's `vcgencmd get_throttled` bits, in words. Empty list = all fine."""
    return [text for bit, text in THROTTLE_BITS.items() if value >> bit & 1]


async def power_warnings() -> list[str] | None:
    """None if this isn't a Pi (no vcgencmd)."""
    out = await _run("vcgencmd", "get_throttled")
    if not out or "=" not in out:
        return None
    try:
        return describe_throttled(int(out.split("=", 1)[1], 16))
    except ValueError:
        return None


def disk_free_gb(path: str = "/") -> float | None:
    try:
        return round(shutil.disk_usage(path).free / 1e9, 1)
    except OSError:
        return None


def load_average() -> float | None:
    raw = _read("/proc/loadavg")
    try:
        return float(raw.split()[0]) if raw else None
    except ValueError:
        return None


async def collect() -> dict:
    ips, wifi, power = await asyncio.gather(ip_addresses(), wifi_name(), power_warnings())
    user = getpass.getuser()
    return {
        "hostname": socket.gethostname(),
        "user": user,
        "ips": ips,
        "ssh": f"ssh {user}@{ips[0]}" if ips else None,
        "wifi": wifi,
        "uptime_s": uptime_s(),
        "temp_c": temperature_c(),
        "mem_available_mb": memory_available_mb(),
        "wifi_signal": wifi_signal(),
        "power_warnings": power,
        "disk_free_gb": disk_free_gb(),
        "load_1m": load_average(),
    }
