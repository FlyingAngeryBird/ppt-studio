"""Isolated Chromium renderer for PDF and PNG ZIP deck exports."""

import html
import json
import math
import sys
import zipfile
from pathlib import Path

from playwright.sync_api import sync_playwright


def _launch_chromium(playwright):
    base_args = ["--disable-dev-shm-usage", "--disable-gpu"]
    try:
        return playwright.chromium.launch(headless=True, args=base_args)
    except Exception:
        return playwright.chromium.launch(headless=True, args=[*base_args, "--no-sandbox"])


def main():
    spec_path = Path(sys.argv[1])
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    scratch = spec_path.parent
    width = float(spec["width"])
    height = float(spec["height"])
    kind = spec["kind"]
    slide_files = spec["slides"]
    output_path = Path(spec["output"])

    styles = (
        f"@page {{ size: {width}px {height}px; margin: 0 }}\n"
        f"html, body {{ margin: 0; padding: 0; background: white }}\n"
        f"img {{ display: block; width: {width}px; height: {height}px; break-after: page }}\n"
        f"img:last-child {{ break-after: auto }}\n"
    )
    markup = (
        "<!doctype html><meta charset='utf-8'>"
        "<meta http-equiv='Content-Security-Policy' "
        "content=\"default-src 'none'; img-src file: data:; style-src 'unsafe-inline'\">"
        f"<style>{styles}</style>"
        + "".join(f'<img src="{html.escape(name)}">' for name in slide_files)
    )
    index_html = scratch / "index.html"
    index_html.write_text(markup, encoding="utf-8")

    with sync_playwright() as playwright:
        browser = _launch_chromium(playwright)
        try:
            page = browser.new_page(
                viewport={"width": math.ceil(width), "height": math.ceil(height)},
                device_scale_factor=min(2, 8192 / max(width, height)),
                offline=True,
            )
            page.goto(index_html.as_uri(), wait_until="load", timeout=60000)
            slides = page.locator("img")
            failed_pages = slides.evaluate_all(
                """async (images) => {
                    const decoded = await Promise.allSettled(images.map(image => image.decode()));
                    return decoded.flatMap((result, index) => result.status === 'rejected' ? [index + 1] : []);
                }"""
            )
            if failed_pages:
                first = "、".join(map(str, failed_pages[:8]))
                suffix = " 等" if len(failed_pages) > 8 else ""
                raise ValueError(f"第 {first}{suffix} 页的 SVG 无法渲染，请修复后重试。")
            if kind == "pdf":
                pdf_bytes = page.pdf(prefer_css_page_size=True, print_background=True)
                output_path.write_bytes(pdf_bytes)
            else:
                with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_STORED) as archive:
                    for i, element in enumerate(slides.all(), 1):
                        archive.writestr(
                            f"slide-{i:03d}.png",
                            element.screenshot(animations="disabled", timeout=20000),
                        )
        finally:
            browser.close()


if __name__ == "__main__":
    main()
