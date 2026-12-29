#!/usr/bin/env python3
"""
PPT Master - Visual Review Renderer

Renders project SVGs at their root viewBox dimensions to PNGs that match the
live-preview browser view (inlined <use data-icon>, resolved <image href>, full
font fallback including CJK). The pure renderer for the visual-review stage —
does not edit SVGs, does not interpret the rubric.

Backend: Playwright (Chromium). The cairosvg backend was evaluated and rejected
because cairo's text API has no font-fallback chain — CJK characters render as
tofu boxes for any deck whose font-family list relies on system fallback.

Usage:
    python3 scripts/visual_review.py <project_path>
    python3 scripts/visual_review.py <project_path> --pages 02 03
    python3 scripts/visual_review.py <project_path> --server-url http://localhost:5050

Exit codes (per references/visual-review.md §7):
    0 — all requested pages rendered
    2 — live-preview server not reachable for this project
    3 — rendering backend (playwright + chromium) missing or unable to launch
    4 — one or more page-level render failures (details in stderr)

Output: JSON summary printed to stdout, PNGs written to <project>/.preview/.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import ExitStack, contextmanager, suppress
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET

from console_encoding import configure_utf8_stdio
from server_common import lock_pid, process_alive, read_lock
from slide_roster import discover_slide_svgs
from svg_to_pptx.canvas_contract import parse_project_svg_root

configure_utf8_stdio()


# Histogram threshold: PNG counts as "all background" if a single quantized
# color bucket holds >= ALL_BG_THRESHOLD of pixels. Guards against blank
# renders without false-firing on legitimate sparse dark layouts.
ALL_BG_THRESHOLD = 0.99
IMAGE_LOAD_TIMEOUT_MS = 10_000
RENDER_CACHE_VERSION = 1

_XLINK_HREF = '{http://www.w3.org/1999/xlink}href'
_XML_BASE = '{http://www.w3.org/XML/1998/namespace}base'
_CSS_URL = re.compile(r'''url\(\s*['"]?([^'"\s)]+)''', re.IGNORECASE)

_RENDER_SVG = """
async ({ svgContent, width, height, timeout }) => {
    const template = document.createElement('template');
    template.innerHTML = svgContent;
    const svg = template.content.querySelector('svg');
    const images = Array.from(svg.querySelectorAll('image'), image => new Promise(resolve => {
        const href = image.getAttribute('href') || image.getAttributeNS('http://www.w3.org/1999/xlink', 'href');
        const label = href?.startsWith('data:') ? 'embedded image' : (href || 'image without href').split('?')[0].slice(0, 160);
        if (!href) {
            resolve(label);
            return;
        }
        image.addEventListener('load', () => resolve(null), { once: true });
        image.addEventListener('error', () => resolve(label), { once: true });
    }));
    const style = document.createElement('style');
    style.textContent = 'html,body{margin:0;padding:0;background:#0E1116;overflow:hidden}'
        + ' svg{display:block;width:' + width + 'px;height:' + height + 'px}';
    document.head.replaceChildren(style);
    document.body.replaceChildren(svg);
    let timer;
    try {
        const [missing] = await Promise.race([
            Promise.all([Promise.all(images), document.fonts.ready]),
            new Promise((_, reject) => {
                timer = setTimeout(() => reject(new Error('slide images or fonts did not finish loading')), timeout);
            }),
        ]);
        const failed = missing.filter(Boolean);
        if (failed.length) throw new Error('slide images could not load: ' + failed.slice(0, 5).join(', '));
    } finally {
        clearTimeout(timer);
    }
    await new Promise(requestAnimationFrame);
}
"""


def _safe_print(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


@contextmanager
def file_lock(lock_path: Path, timeout: float = 30.0):
    """POSIX advisory lock via fcntl. Falls back to lockless on Windows."""
    try:
        import fcntl
    except ImportError:
        yield
        return

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fp = open(lock_path, 'a+')
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fp.close()
                raise TimeoutError(f"render lock contended for {timeout}s at {lock_path}")
            time.sleep(0.1)
    try:
        fp.seek(0)
        fp.truncate()
        fp.write(str(os.getpid()))
        fp.flush()
        yield
    finally:
        fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
        fp.close()


def is_all_background(png_bytes: bytes) -> bool:
    """Histogram check: quantize each channel to 4 bits, count dominant bucket.
    Returns True only when the PNG is essentially monochrome (blank render)."""
    try:
        from PIL import Image, ImageChops
    except ImportError:
        # PIL not installed — skip this check, the rubric subagent will
        # re-validate visually.
        return False

    img = Image.open(io.BytesIO(png_bytes)).convert('RGB')
    total = img.width * img.height
    if total == 0:
        return True
    # A 99% RGB bucket must contain that many pixels in each of its three channel buckets.
    masks = []
    for band in img.split():
        histogram = band.histogram()
        buckets = [sum(histogram[lo:lo + 16]) for lo in range(0, 256, 16)]
        dominant = max(range(16), key=buckets.__getitem__)
        if buckets[dominant] / total < ALL_BG_THRESHOLD:
            return False
        masks.append(band.point([255 if value >> 4 == dominant else 0 for value in range(256)]))
    shared = ImageChops.darker(ImageChops.darker(masks[0], masks[1]), masks[2])
    return shared.histogram()[255] / total >= ALL_BG_THRESHOLD


def fetch_slide_content(server_url: str, page_name: str, timeout: float = 5.0) -> str:
    """Return the live-preview server's inlined SVG content for one slide."""
    url = f"{server_url.rstrip('/')}/api/slide/{urllib.parse.quote(page_name)}"
    req = urllib.request.Request(url, headers={'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode('utf-8'))
    content = payload.get('content') if isinstance(payload, dict) else None
    if not isinstance(content, str):
        raise RuntimeError(f'unexpected response shape from {url}: {payload!r}')
    return content


def _json_number(value: Decimal) -> int | float:
    """Keep integral canvas values compact while preserving fractional input."""
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _svg_root(svg_content: str, page_name: str) -> ET.Element:
    try:
        return ET.fromstring(svg_content)
    except ET.ParseError as exc:
        raise ValueError(f'{page_name}: unable to parse root SVG: {exc}') from exc


def _slide_canvas(root: ET.Element, page_name: str) -> dict:
    viewbox = parse_project_svg_root(root, context=page_name)
    width = _json_number(viewbox.width)
    height = _json_number(viewbox.height)
    return {
        'view_box': [_json_number(value) for value in viewbox.values],
        'width': width,
        'height': height,
        'png_width': math.ceil(float(viewbox.width)),
        'png_height': math.ceil(float(viewbox.height)),
    }


def parse_slide_canvas(svg_content: str, page_name: str) -> dict:
    """Read the authoritative canvas from one inlined SVG root viewBox."""
    return _slide_canvas(_svg_root(svg_content, page_name), page_name)


def _file_hash(path: Path):
    digest = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(128 * 1024), b''):
            digest.update(chunk)
    return digest


def _file_version(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    return info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _render_key(server_url, svg_content, root, project, asset_hashes):
    """Bind reusable screenshots to SVG bytes and project-local bitmap dependencies."""
    key = hashlib.sha256(f'{RENDER_CACHE_VERSION}\n{server_url}\n{svg_content}'.encode('utf-8'))
    if '@import' in svg_content.lower() or any(not match[1].startswith('#') for match in _CSS_URL.finditer(svg_content)):
        return None
    images_dir = (project / 'images').resolve()
    for element in root.iter():
        if _XML_BASE in element.attrib:
            return None
        tag = element.tag.rsplit('}', 1)[-1]
        if tag not in {'image', 'feImage', 'use'}:
            continue
        href = element.get('href') or element.get(_XLINK_HREF) or ''
        if href.startswith(('#', 'data:')):
            continue
        try:
            parsed = urllib.parse.urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or not parsed.path.startswith(('../images/', 'images/')):
                return None
            relative = parsed.path.removeprefix('../').removeprefix('images/')
            asset = (images_dir / urllib.parse.unquote(relative)).resolve()
            if not asset.is_relative_to(images_dir):
                return None
            version = (asset, _file_version(asset))
            if version not in asset_hashes:
                asset_hashes[version] = _file_hash(asset).digest()
        except (OSError, ValueError):
            return None
        key.update(asset_hashes[version])
    return key.hexdigest()


def _cached_render(path, source, source_version, key):
    if key is None:
        return None
    try:
        receipt = json.loads(path.with_suffix('.render.json').read_text(encoding='utf-8'))
        if (receipt.get('key') == key and _file_version(source) == source_version
                and path.stat().st_mtime_ns >= max(source_version[2:])):
            if _file_hash(path).hexdigest() == receipt.get('png'):
                return path.stat().st_size
    except (OSError, ValueError, AttributeError):
        pass
    return None


def render_pages(
    server_url: str, pages: list[str], preview_dir: Path, *, reuse: bool = True,
) -> list[dict]:
    """Render requested pages at the live-preview URL with one reusable browser page."""
    from playwright.sync_api import sync_playwright

    preview_dir.mkdir(parents=True, exist_ok=True)
    project = preview_dir.parent
    asset_hashes = {}
    records: list[dict] = []

    with ExitStack() as resources:
        page = None
        for page_name in pages:
            rec: dict = {'page': page_name, 'ok': False}
            records.append(rec)
            source = project / 'svg_output' / page_name
            try:
                source_version = _file_version(source)
                svg_content = fetch_slide_content(server_url, page_name)
                root = _svg_root(svg_content, page_name)
                canvas = _slide_canvas(root, page_name)
                rec['canvas'] = canvas
            except urllib.error.URLError as exc:
                rec['error'] = f'server_unreachable: {exc!r}'
                continue
            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                rec['error'] = f'{type(exc).__name__}: {exc}'
                continue

            out_path = preview_dir / f'{Path(page_name).stem}.png'
            receipt = out_path.with_suffix('.render.json')
            key = _render_key(server_url, svg_content, root, project, asset_hashes)
            if reuse and (size := _cached_render(out_path, source, source_version, key)):
                rec.update(path=str(out_path), bytes=size, all_background=False, ok=True, reused=True)
                continue

            if page is None:
                playwright = resources.enter_context(sync_playwright())
                browser = playwright.chromium.launch()
                resources.callback(browser.close)
                page = browser.new_page()
                page.goto(server_url, wait_until='domcontentloaded')
            try:
                page.set_viewport_size({'width': canvas['png_width'], 'height': canvas['png_height']})
                page.evaluate(_RENDER_SVG, {
                    'svgContent': svg_content,
                    'width': canvas['width'],
                    'height': canvas['height'],
                    'timeout': IMAGE_LOAD_TIMEOUT_MS,
                })
                png = page.screenshot(type='png', full_page=False)
                if (_file_version(source) != source_version
                        or (key is not None and _render_key(server_url, svg_content, root, project, asset_hashes) != key)):
                    raise ValueError('slide or its image inputs changed during rendering')
                all_background = is_all_background(png)
                pending = out_path.with_suffix('.png.tmp')
                pending.write_bytes(png)
                pending.replace(out_path)
                if key is not None and not all_background:
                    pending = receipt.with_suffix('.tmp')
                    pending.write_text(json.dumps({
                        'key': key, 'png': hashlib.sha256(png).hexdigest(),
                    }), encoding='utf-8')
                    pending.replace(receipt)
                else:
                    receipt.unlink(missing_ok=True)
                rec.update(path=str(out_path), bytes=len(png), all_background=all_background, ok=True, reused=False)
            except Exception as exc:  # noqa: BLE001 — best-effort per-page
                rec['error'] = f'{type(exc).__name__}: {exc}'
                for stale in (out_path, receipt):
                    with suppress(OSError):
                        stale.unlink(missing_ok=True)

    return records


def discover_pages(project_path: Path, requested: list[str] | None) -> list[str]:
    svg_dir = project_path / 'svg_output'
    if not svg_dir.is_dir():
        raise FileNotFoundError(f'no svg_output/ in {project_path}')
    all_svgs = [path.name for path in discover_slide_svgs(svg_dir)]
    if not requested:
        return all_svgs
    selected: list[str] = []
    tokens = [part for item in requested for part in item.split(',') if part]
    for token in tokens:
        match = next((n for n in all_svgs if n.startswith(token) or n == token), None)
        if match is None:
            raise ValueError(f'no SVG matches token {token!r} in {svg_dir}')
        selected.append(match)
    return selected


def discover_server_url(project_path: Path) -> str:
    """Return the live-preview URL recorded for one project."""
    lock_paths = (
        project_path / 'live_preview' / 'lock.json',
        project_path / '.live_preview.lock',
    )
    for lock_path in lock_paths:
        lock = read_lock(lock_path)
        if not lock or not process_alive(lock_pid(lock)):
            continue
        try:
            port = int(lock.get('port', 0) or 0)
        except (TypeError, ValueError):
            port = 0
        if 1 <= port <= 65535:
            return f'http://127.0.0.1:{port}'
    raise RuntimeError(
        f'no running live-preview server recorded for project: {project_path}'
    )


def check_server(server_url: str, project_path: Path) -> None:
    """Require a live-preview server that belongs to the target project."""
    url = f"{server_url.rstrip('/')}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=3.0) as resp:
            if resp.status != 200:
                raise RuntimeError(f'{url} returned HTTP {resp.status}')
            data = json.load(resp)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError(f'live-preview server not reachable at {server_url}: {e}')
    expected_project = str(project_path)
    expected_svg_output = str((project_path / 'svg_output').resolve())
    service = data.get('service') if isinstance(data, dict) else None
    legacy_live_preview = (
        service is None
        and isinstance(data, dict)
        and data.get('svg_output') == expected_svg_output
    )
    if (
        not isinstance(data, dict)
        or data.get('project') != expected_project
        or (service != 'live_preview' and not legacy_live_preview)
    ):
        raise RuntimeError(
            f'URL does not belong to this project live preview: {server_url}'
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description='Render project SVGs to PNGs for visual review.',
    )
    parser.add_argument('project_path', help='Path to project directory (contains svg_output/)')
    parser.add_argument(
        '--pages', nargs='+', default=None,
        help='Page tokens to render (default: all SVGs in svg_output/). '
             "Accepts '02', '02_three_steps', or '02_three_steps.svg'; several "
             "pages are space- or comma-separated (--pages 02 04 or --pages 02,04).",
    )
    parser.add_argument(
        '--server-url', default=None,
        help='Explicit live-preview URL (default: discover it from the project lock)',
    )
    parser.add_argument(
        '--lock-timeout', type=float, default=30.0,
        help='Seconds to wait for render lock (default: 30)',
    )
    args = parser.parse_args()

    project_path = Path(args.project_path).resolve()
    if not project_path.is_dir():
        _safe_print(f'project path not found: {project_path}')
        return 2

    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except ImportError:
        _safe_print(
            'playwright not installed. Install with:\n'
            '    pip install playwright\n'
            '    python3 -m playwright install chromium\n'
            '(see skills/ppt-master/requirements.txt)'
        )
        return 3

    try:
        server_url = args.server_url or discover_server_url(project_path)
        check_server(server_url, project_path)
    except RuntimeError as e:
        _safe_print(str(e))
        _safe_print(
            'start it with:\n'
            f'    python3 skills/ppt-master/scripts/svg_editor/server.py {project_path}'
        )
        return 2

    try:
        pages = discover_pages(project_path, args.pages)
    except (FileNotFoundError, ValueError) as e:
        _safe_print(str(e))
        return 2

    preview_dir = project_path / '.preview'
    lock_path = preview_dir / '.render.lock'

    with file_lock(lock_path, timeout=args.lock_timeout):
        try:
            records = render_pages(server_url, pages, preview_dir, reuse=not args.pages)
        except Exception as e:  # noqa: BLE001 — browser launch failure
            _safe_print(f'browser session failed: {type(e).__name__}: {e}')
            _safe_print(
                'try:  python3 -m playwright install chromium'
            )
            return 3

    for rec in records:
        if not rec['ok']:
            _safe_print(f"[FAIL] {rec['page']}: {rec.get('error')}")
        elif rec.get('all_background'):
            _safe_print(f"[WARN] {rec['page']}: PNG rendered but is all-background")

    summary = {
        'project': str(project_path),
        'server_url': server_url,
        'rendered': sum(1 for r in records if r['ok']),
        'reused': sum(1 for r in records if r.get('reused')),
        'failed': sum(1 for r in records if not r['ok']),
        'all_background': sum(1 for r in records if r.get('all_background')),
        'pages': records,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))

    if summary['failed']:
        return 4
    return 0


if __name__ == '__main__':
    sys.exit(main())
