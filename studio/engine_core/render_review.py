"""Render trusted task snapshots with the same Chromium engine used for deck previews."""

import asyncio
import base64
import io
import math
import os
import re
import sys
from contextlib import suppress
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image
from playwright.async_api import Error as PlaywrightError, async_playwright


def _parse_dimension(value):
    if not value:
        return None
    match = re.match(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)", str(value))
    return float(match[1]) if match else None


def dimensions(data):
    slide = ET.fromstring(data)
    width = height = None
    view_box = (slide.get("viewBox") or "").strip()
    if view_box:
        parts = [part for part in re.split(r"[\s,]+", view_box) if part]
        if len(parts) == 4:
            try:
                _, _, width, height = map(float, parts)
            except ValueError:
                width = height = None
    if width is None or height is None:
        width = _parse_dimension(slide.get("width"))
        height = _parse_dimension(slide.get("height"))
    if width is None or height is None:
        width, height = 1280.0, 720.0
    if not all(math.isfinite(value) and 1 <= value <= 8000 for value in (width, height)):
        raise ValueError("SVG 画布尺寸无效。")
    scale = min(1, 1920 / max(width, height))
    return math.ceil(width * scale), math.ceil(height * scale)


async def _launch_chromium(playwright):
    base_args = ["--disable-dev-shm-usage", "--disable-gpu"]
    try:
        return await playwright.chromium.launch(headless=True, args=base_args)
    except Exception:
        return await playwright.chromium.launch(headless=True, args=[*base_args, "--no-sandbox"])


def _is_blank(png):
    with Image.open(io.BytesIO(png)) as image:
        colors = image.convert("RGB").resize((256, 144)).quantize(colors=32).getcolors()
    if not colors:
        return True
    return max(count for count, _ in colors) >= (256 * 144 * 0.999)


async def _render_one(page, path, svg):
    data = base64.b64encode(svg).decode("ascii")
    html = (
        "<meta http-equiv='Content-Security-Policy' "
        "content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">"
        "<style>body{margin:0;background:#0e1116}img{display:block;width:100vw;height:100vh}</style>"
        f'<img src="data:image/svg+xml;base64,{data}">'
    )
    for attempt in range(2):
        try:
            await page.set_content(html, wait_until="load", timeout=20000)
            await page.evaluate("() => document.images[0].decode()")
            # The only element fills the viewport. Avoid locator scrolling and
            # layout stability polling after Chromium has decoded the image.
            png = await page.screenshot(animations="disabled", timeout=20000)
        except Exception:
            if attempt:
                raise
            continue
        # PIL decodes and quantizes the full screenshot. Keep the browser
        # event loop responsive, with at most one check per existing worker.
        if not await asyncio.to_thread(_is_blank, png):
            target = path.with_suffix(".png.tmp")
            target.write_bytes(png)
            target.replace(path.with_suffix(".png"))
            return
        if not attempt:
            await page.wait_for_timeout(150)
    raise ValueError("页面渲染接近全空白。")


async def _worker(browser, pending, results):
    """Each worker owns one offline page for this job and discards it on failure."""
    page = None
    try:
        for index, path in pending:
            try:
                svg = path.read_bytes()
                width, height = dimensions(svg)
                viewport = {"width": width, "height": height}
                if page is None:
                    page = await browser.new_page(viewport=viewport, offline=True)
                elif page.viewport_size != viewport:
                    await page.set_viewport_size(viewport)
                await _render_one(page, path, svg)
            except Exception as exc:
                results[index] = exc
                if page is not None:
                    with suppress(PlaywrightError):
                        await page.close()
                    page = None
    finally:
        if page is not None:
            with suppress(PlaywrightError):
                await page.close()


async def _render_all(paths):
    if not paths:
        return
    try:
        max_workers = max(1, min(6, int(os.getenv("PPT_STUDIO_RENDER_CONCURRENCY", "4"))))
    except ValueError:
        max_workers = 4
    pending = iter(enumerate(paths))
    results = [None] * len(paths)
    async with async_playwright() as playwright:
        browser = await _launch_chromium(playwright)
        try:
            await asyncio.gather(*(_worker(browser, pending, results)
                                   for _ in range(min(max_workers, len(paths)))))
        finally:
            await browser.close()
    failures = [(path.name, outcome) for path, outcome in zip(paths, results, strict=True)
                if isinstance(outcome, BaseException)]
    if failures:
        name, error = failures[0]
        raise ValueError(f"{name} 渲染未完成（共 {len(failures)} 页）：{error}") from error


def render(paths):
    asyncio.run(_render_all(list(paths)))


if __name__ == "__main__":
    render([Path(item) for item in sys.argv[1:]])
