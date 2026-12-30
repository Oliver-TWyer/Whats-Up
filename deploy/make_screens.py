"""Render the final LCD screens (shown by deploy/whatsup-goodbye at the very end of shutdown).

Dev machine only (needs playwright + pillow): python deploy/make_screens.py
Writes deploy/screens/{off,restart}.raw: 480x320, RGB565 little-endian, i.e. exactly what
/dev/fb1 (the Waveshare 3.5" via fb_ili9486) expects, so the Pi just copies the bytes.
"""
import asyncio
import io
import struct
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent / "screens"
W, H = 480, 320


def to_rgb565(png: bytes) -> bytes:
    img = Image.open(io.BytesIO(png)).convert("RGB").resize((W, H))
    rgb = img.tobytes()
    out = bytearray()
    for i in range(0, len(rgb), 3):
        r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
        out += struct.pack("<H", (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3))
    return bytes(out)


async def main() -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": W, "height": H})
        for name in ("off", "restart"):
            await page.goto((HERE / "screens.html").as_uri() + f"?screen={name}")
            png = await page.screenshot()
            (HERE / f"{name}.png").write_bytes(png)          # preview
            (HERE / f"{name}.raw").write_bytes(to_rgb565(png))
            print("wrote", name)
        await browser.close()


asyncio.run(main())
