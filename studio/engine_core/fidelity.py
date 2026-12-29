"""Task-local rendering, model review evidence, and speaker-note synchronization."""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZipFile

from lxml import etree
from PIL import Image, ImageOps

import config
from engine_core import editorial, icon_assets, page_content, universal
from services import production, reconstruction

PNG = "image/png"
IMAGE_TYPES = {
    ".png": PNG, ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".svg": "image/svg+xml", ".bmp": "image/bmp",
}
TIFF_TYPES = {".tif", ".tiff"}
XLINK = "{http://www.w3.org/1999/xlink}href"
TOKEN = re.compile(r"[a-f0-9]{32}")
CONTENT_PATH = "analysis/page-content.json"
REVIEW_TOOL = "studio_render_review"
REGISTER_TOOL = "studio_register_review"
NOTES_TOOL = "studio_page_content"
SYNC_TOOL = "studio_confirm_notes"
MAX_REQUEST = 64 * 1024
MAX_INPUT = 64 * 1024 * 1024
RENDER_SLOTS = threading.BoundedSemaphore(2)


def _has_unsafe_doctype(root):
    doctype = (root.getroottree().docinfo.doctype or "").strip()
    if not doctype:
        return False
    upper = doctype.upper()
    return "<!ENTITY" in upper or "[" in doctype


def supports_notes(job):
    """Expose notes synchronization when the route may author speaker notes."""
    options = job.get("options") or {}
    return (job.get("mode") in {"dialog", "doc", "beautify", "edit"}
            and not job.get("postprocess")
            and (options.get("narrationAudio") is True or options.get("speakerNotes") is not False))


def _features(job):
    options = job.get("options") or {}
    review = job.get("mode") == "image" or (
        job.get("mode") != "extract" and options.get("visualReview") is True)
    return review, supports_notes(job)


def enabled(job, *, planning=False):
    return not planning and not job.get("exportSource") and (any(_features(job)) or editorial.enabled(job))


def environment(job, temporary):
    review, notes = _features(job)
    return {
        "STUDIO_EDITORIAL_REVIEW": "1" if editorial.enabled(job) else "0",
        "STUDIO_FIDELITY_DIR": str(temporary / "studio-fidelity"),
        "STUDIO_FIDELITY_REVIEW": "1" if review else "0",
        "STUDIO_FIDELITY_NOTES": "1" if notes else "0",
    }


def _sha(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def _directory(root, relative=Path(), *, create=False):
    """Open each component relative to the preceding directory without following links."""
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("文件路径必须位于当前任务工作区。")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    descriptor = os.open(root, flags)
    try:
        for part in relative.parts:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            following = os.open(part, flags, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        yield descriptor
    finally:
        os.close(descriptor)


def _read(root, relative, limit=MAX_INPUT):
    relative = Path(relative)
    with _directory(root, relative.parent) as folder:
        descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        with os.fdopen(descriptor, "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
                raise ValueError("巡检文件类型或大小无效。")
            data = source.read(limit + 1)
            if len(data) > limit:
                raise ValueError("巡检文件超过允许大小。")
            return data


def _write(root, relative, data):
    relative = Path(relative)
    with _directory(root, relative.parent, create=True) as folder:
        pending = f".{relative.name}.{secrets.token_hex(4)}.studio-pending"
        descriptor = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=folder)
        try:
            with os.fdopen(descriptor, "wb") as output:
                output.write(data)
            os.rename(pending, relative.name, src_dir_fd=folder, dst_dir_fd=folder)
        finally:
            try:
                os.unlink(pending, dir_fd=folder)
            except FileNotFoundError:
                pass


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _icon_archive(data):
    return ZipFile(BytesIO(data))


def _icon_asset(work, project, name, *, open_archive=None):
    relative = Path(name + ".svg")
    try:
        return _read(work, project / "icons" / relative)
    except FileNotFoundError:
        catalog = Path("skills/ppt-master/templates/icons")
    try:
        return _read(work, catalog / relative)
    except FileNotFoundError:
        library = relative.parent.as_posix()
        if library not in icon_assets.SOURCE_DIGESTS:
            raise
    path = catalog / f"{library}.zip"
    try:
        if open_archive is not None:
            return open_archive(path).read(relative.name)
        with _icon_archive(_read(work, path)) as archive:
            return archive.read(relative.name)
    except KeyError as exc:
        raise FileNotFoundError(f"图标不存在：{name}") from exc
    except BadZipFile as exc:
        raise ValueError(f"图标库压缩包无效：{library}") from exc


def _inline_icon(work, project, element, *, open_archive, inline):
    # Follow the package's project/local icon precedence. Symbol geometry is
    # embedded as an SVG image for Chromium, retaining the authored tint.
    icon_name = element.get("data-icon")
    if not re.fullmatch(r"[\w-]+/[\w-]+", icon_name):
        raise ValueError("SVG 图标引用无效。")
    raw = _icon_asset(work, project, icon_name, open_archive=open_archive)
    if not inline:
        return _sha(raw)
    icon = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    if icon.tag != page_content.SVG + "svg" or _has_unsafe_doctype(icon):
        raise ValueError("图标 SVG 无效。")
    fill = element.get("fill", "#000000")
    style = etree.SubElement(icon, page_content.SVG + "style")
    # The supplied primitives retain their own attributes. currentColor is
    # resolved through the use element's color for monochrome library icons.
    if re.fullmatch(r"#[a-fA-F0-9]{3,8}|[a-zA-Z]+", fill):
        icon.set("color", fill)
        style.text = f"svg{{color:{fill}}}"
        for node in icon.iter():
            if node.get("fill") not in {None, "none", "transparent"}:
                node.set("fill", fill)
            if node.get("stroke") not in {None, "none", "transparent"}:
                node.set("stroke", fill)
    element.tag = page_content.SVG + "image"
    element.attrib.pop(XLINK, None)
    element.set("href", _data_uri(IMAGE_TYPES[".svg"], etree.tostring(icon)))
    return _sha(raw)


def _data_uri(mime, data):
    return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


def _render_input(work, project, name, *, folder="svg_output", check_revision=None, archive_cache=None):
    """Build render bytes or recheck the exact same input hashes without re-encoding assets."""
    raw = _read(work, project / folder / name)
    hashes = [_sha(raw)]
    inline = check_revision is None
    if not inline and _sha(_json(hashes)) == check_revision:
        # The original render had no external inputs and its SVG is byte-identical.
        return check_revision, None
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    if root.tag != page_content.SVG + "svg" or _has_unsafe_doctype(root):
        raise ValueError("SVG 格式无效。")
    archives = {}

    def open_archive(path):
        if path not in archives:
            # Reread the task file every pass. Only reuse an index for identical bytes.
            data = _read(work, path)
            if len(data) > 4 * 1024 * 1024:
                return _icon_archive(data)
            archives[path] = (archive_cache or _icon_archive)(data)
        return archives[path]

    for element in root.iter():
        if element.tag == page_content.SVG + "use" and element.get("data-icon"):
            hashes.append(_inline_icon(work, project, element, open_archive=open_archive, inline=inline))
            continue
        if element.tag not in {page_content.SVG + kind for kind in ("image", "feImage", "use")}:
            continue
        href = element.get("href")
        attr = "href" if href else (XLINK if element.get(XLINK) else ("href" if "href" in element.attrib else XLINK))
        href = element.get(attr, "")
        if href.startswith(("#", "data:")):
            continue
        if not href:
            if element.tag in {page_content.SVG + "image", page_content.SVG + "feImage"}:
                raise ValueError("页面图片缺少有效引用。")
            continue
        parsed = urlsplit(href)
        relative = unquote(parsed.path)
        while relative.startswith("./"):
            relative = relative[2:]
        if relative.startswith("../"):
            relative = relative[3:]
        while relative.startswith("./"):
            relative = relative[2:]
        if parsed.scheme or parsed.netloc or not relative.startswith("images/"):
            raise ValueError("巡检只接受本项目图片。")
        asset = Path(relative)
        suffix = asset.suffix.lower()
        mime = IMAGE_TYPES.get(suffix)
        if not mime and suffix not in TIFF_TYPES:
            raise ValueError("巡检图片格式无效。")
        data = _read(work, project / asset)
        hashes.append(_sha(data))
        if not inline:
            continue
        if suffix in TIFF_TYPES:
            with Image.open(BytesIO(data)) as photo:
                buf = BytesIO()
                photo.convert("RGBA").save(buf, "PNG")
                data = buf.getvalue()
            mime = PNG
        element.set(attr, _data_uri(mime, data))
    return _sha(_json(hashes)), etree.tostring(root) if inline else None


@contextmanager
def _render_slot(stopped):
    while not RENDER_SLOTS.acquire(timeout=.2):
        if stopped and stopped():
            raise InterruptedError()
    try:
        if stopped and stopped():
            raise InterruptedError()
        yield
    finally:
        RENDER_SLOTS.release()


def _render(runtime, scratch, items, *, allow_partial=False, stopped=None):
    """Render in one offline Chromium process with task-specific temp directories."""
    if not items:
        return []
    paths = []
    for index, svg in enumerate(items):
        path = scratch / f"input-{index}.svg"
        path.write_bytes(svg)
        paths.append(path)
    browser_cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not browser_cache:
        browser_cache = str(Path.home() / ("Library/Caches/ms-playwright" if os.uname().sysname == "Darwin"
                                           else ".cache/ms-playwright"))
    passthrough = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "FONTCONFIG_PATH", "FONTCONFIG_FILE",
                   "XDG_DATA_DIRS", "PLAYWRIGHT_NODEJS_PATH", "PPT_STUDIO_RENDER_CONCURRENCY")
    env = {key: os.environ[key] for key in passthrough if key in os.environ}
    env.update(TMPDIR=str(scratch), HOME=str(scratch), XDG_CACHE_HOME=str(scratch),
               PLAYWRIGHT_BROWSERS_PATH=os.path.abspath(browser_cache) if browser_cache != "0" else "0")
    renderer = runtime.HERE / "engine_core/render_review.py"
    timeout = max(90, len(items) * 20)
    with _render_slot(stopped):
        proc = subprocess.Popen(
            [str(config.python_executable(runtime.PM_ROOT)), str(renderer), *map(str, paths)],
            cwd=scratch, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        try:
            end = time.monotonic() + timeout
            while True:
                if stopped and stopped():
                    raise InterruptedError()
                try:
                    _, stderr = proc.communicate(timeout=.2 if stopped else timeout)
                    break
                except subprocess.TimeoutExpired as exc:
                    if not stopped or time.monotonic() >= end:
                        raise ValueError(f"Chromium 巡检渲染超时（{timeout}s）。") from exc
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise
    rendered = [path.read_bytes() if path.is_file() else None
                for path in (source.with_suffix(".png") for source in paths)]
    if proc.returncode or any(item is None for item in rendered):
        detail = (stderr.strip().splitlines() or ["Chromium 巡检渲染未完成。"])[-1][:300]
        if not allow_partial:
            raise ValueError(detail)
        logging.warning("Chromium 部分页面渲染失败：%s", detail)
    return rendered


def _comparison(original, rendered):
    with Image.open(BytesIO(original)) as before, Image.open(BytesIO(rendered)) as after:
        images = [image.convert("RGB") for image in (before, after)]
        for image in images:
            image.thumbnail((1000, 562))
    width = max(image.width for image in images)
    height = max(image.height for image in images)
    comparison = Image.new("RGB", (width * 2 + 12, height), "#111827")
    comparison.paste(images[0], (0, 0))
    comparison.paste(images[1], (width + 12, 0))
    buffer = BytesIO()
    comparison.save(buffer, "PNG")
    return buffer.getvalue()


@dataclass(frozen=True)
class Render:
    revision: str
    screenshot: Path
    screenshot_hash: str
    inspect: Path
    inspect_hash: str
    original_revision: str | None


class Fidelity:
    def __init__(self, runtime, layout, job, native_workspace, image_inputs):
        self.runtime = runtime
        self.work = layout.path
        self.temporary = layout.temporary
        self.project = (native_workspace or layout.project).relative_to(self.work)
        self.native_edit = job.get("mode") == "edit" and native_workspace is None
        self.svg_folder = "authoring-svg-flat" if self.native_edit else "svg_output"
        self.mailbox = (self.temporary / "studio-fidelity").relative_to(self.work)
        self.image_inputs = dict(image_inputs or {})
        self.image = job.get("mode") == "image"
        self.review, self.notes = _features(job)
        self.job = job
        self.art_rejections = {}
        options = job.get("options") or {}
        self.explicit_notes = options.get("narrationAudio") is True or options.get("speakerNotes") is True
        self.baseline_notes = self._notes_snapshot() if self.notes else {}
        self.baseline_note_semantics = None
        if self.baseline_notes:
            try:
                record, _ = self._content()
                self.baseline_note_semantics = page_content.notes_semantics(record, self.baseline_notes)
            except (OSError, ValueError):
                # Legacy notes without a verifiable page roster need a fresh confirmation.
                pass
        self.guard = threading.RLock()
        self.read_changed = threading.Condition(self.guard)
        self.renders = {}
        self._icon_archives = lru_cache(maxsize=2)(_icon_archive)
        self.reads = set()
        self.pending_reads = {}
        self.approved = {}
        self.render_count = 0
        self.reused_count = 0
        self.snapshot_digests = set()
        self.notes_key = None
        self.thread = None

    @contextmanager
    def running(self):
        self.start()
        try:
            yield
        finally:
            self.stop()

    def start(self):
        with _directory(self.work, self.mailbox, create=True):
            pass
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def stop(self):
        if self.thread:
            self.stopped.set()
            self.thread.join(timeout=10)
            self.thread = None

    def _serve(self):
        while not self.stopped.wait(0.05):
            try:
                raw = _read(self.work, self.mailbox / "request.json", MAX_REQUEST)
                request = json.loads(raw)
                token = request.get("token") if isinstance(request, dict) else None
                if not isinstance(token, str) or not TOKEN.fullmatch(token) or token == getattr(self, "last_token", None):
                    continue
            except (OSError, ValueError, TypeError):
                continue
            self.last_token = token
            try:
                value = self._dispatch(request)
                response = {"token": token, "value": value}
            except (OSError, ValueError, subprocess.SubprocessError, etree.XMLSyntaxError,
                    Image.DecompressionBombError) as exc:
                response = {"token": token, "error": str(exc)[:400]}
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                response = {"token": token, "error": f"巡检内部异常：{str(exc)[:320]}"}
            encoded = _json(response)
            for target in (self.mailbox / f"response-{token}.json", self.mailbox / "response.json"):
                try:
                    _write(self.work, target, encoded)
                except (OSError, ValueError):
                    continue

    def _dispatch(self, request):
        action = request.get("action")
        if action == "render" and self.review:
            return self.render(request.get("pages"))
        if action == "register" and self.review:
            return self.register(request.get("pages"), request.get("reviews"))
        if action == "composition" and editorial.enabled(self.job):
            names = self._selected(None)
            pages = [(name, _read(self.work, self.project / self.svg_folder / name)) for name in names]
            return {"issues": editorial.diagnostics(self.job, pages)}
        if action == "content" and self.notes:
            return self.content()
        if action == "notes" and self.notes:
            return self.confirm_notes(request.get("revision"))
        raise ValueError("此任务没有启用该工具。")

    def _pages(self):
        with _directory(self.work, self.project / self.svg_folder) as folder:
            names = sorted(
                (name for name in os.listdir(folder) if name.endswith(".svg") and not name.startswith(".")),
                key=lambda item: [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", item)],
            )
        if not self.native_edit:
            return names
        try:
            plan = json.loads(_read(self.work, self.project / "page_plan.json"))
        except FileNotFoundError:
            return names
        by_source = {int(match[1]): name for name in names if (match := re.fullmatch(r"slide_(\d+)\.svg", name))}
        rows = plan.get("pages") if isinstance(plan, dict) else None
        if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
            raise ValueError("原稿页序计划无效。")
        result = [row.get("svg") or by_source.get(row.get("source_slide")) for row in rows]
        if any(not isinstance(name, str) or name not in names for name in result):
            raise ValueError("原稿页序计划引用了不存在的页面。")
        return result

    def _render_page(self, name, *, check_revision=None):
        return _render_input(self.work, self.project, name, folder=self.svg_folder,
                             check_revision=check_revision, archive_cache=self._icon_archives)

    def _selected(self, requested):
        pages = self._pages()
        if not pages:
            raise ValueError("没有找到当前工作区的 SVG 页面。")
        if requested is None or (isinstance(requested, list) and not requested):
            return pages
        if (not isinstance(requested, list) or len(requested) > len(pages)
                or any(not isinstance(name, str) or name not in pages for name in requested)):
            raise ValueError("请提供当前工作区的完整 SVG 文件名。")
        return list(dict.fromkeys(requested))

    def _original(self, name, *, pixels=False):
        if not self.image:
            return None, None
        match = re.match(r"^(\d+)_", name)
        index = int(match[1]) if match else 0
        manifest = json.loads(_read(self.work, self.project / reconstruction.INVENTORY))
        frames = manifest.get("pages")
        if not isinstance(frames, list) or not 1 <= index <= len(frames) or not isinstance(frames[index - 1], dict):
            raise ValueError("重建页面与原图编号不符。")
        frame = frames[index - 1]
        source = frame.get("source")
        if frame.get("page") != index or not isinstance(source, str) or source not in self.image_inputs:
            raise ValueError("重建页面未引用本任务的原始图片。")
        raw = _read(self.work, self.project / source)
        if _sha(raw) != self.image_inputs[source]:
            raise ValueError("用于整页对比的原图已变更。")
        box = frame.get("source_bbox")
        revision = _sha(_json([source, self.image_inputs[source], box]))
        if not pixels:
            return revision, None
        with Image.open(BytesIO(raw)) as photo:
            original = ImageOps.exif_transpose(photo)
            crop = original.crop(reconstruction._frame_box(box, original.size))
            buffer = BytesIO()
            crop.save(buffer, "PNG")
        return revision, buffer.getvalue()

    def _current(self, name, render):
        try:
            if self._render_page(name, check_revision=render.revision)[0] != render.revision:
                return False
            screenshot_hash = _sha(_read(self.work, render.screenshot))
            inspect_hash = (screenshot_hash if render.inspect == render.screenshot
                            else _sha(_read(self.work, render.inspect)))
            return (screenshot_hash == render.screenshot_hash and inspect_hash == render.inspect_hash
                    and self._original(name)[0] == render.original_revision)
        except (OSError, ValueError, etree.XMLSyntaxError):
            return False

    def _write_review_image(self, name, revision, data, original_revision):
        screenshot = self.project / ".preview" / (Path(name).stem + ".png")
        _write(self.work, screenshot, data)
        screenshot_hash = _sha(data)
        inspect, inspect_hash = screenshot, screenshot_hash
        if self.image:
            current_original, original = self._original(name, pixels=True)
            if current_original != original_revision:
                raise ValueError(f"{name} 对应的原图页框在渲染时发生变更，请重试。")
            preview = _comparison(original, data)
            inspect = self.project / ".preview" / (Path(name).stem + ".comparison.png")
            _write(self.work, inspect, preview)
            inspect_hash = _sha(preview)
        return Render(revision, screenshot, screenshot_hash, inspect, inspect_hash, original_revision)

    def _capture(self, names, *, allow_partial, staged=None, stopped=None):
        """Prepare unapproved image bytes without changing any visible or review state."""
        todo, images = [], {}
        for name in names:
            if stopped and stopped():
                raise InterruptedError()
            try:
                cached = staged.get(name) if staged else None
                if cached and self._render_page(name, check_revision=cached[0])[0] == cached[0]:
                    images[name] = cached
                    continue
                revision, svg = self._render_page(name)
                todo.append((name, revision, svg, self._original(name)[0]))
            except (OSError, ValueError, etree.XMLSyntaxError) as exc:
                if not allow_partial:
                    raise
                logging.warning("%s 无法准备巡检渲染：%s", name, exc)
        if todo:
            # This directory belongs to the job, outside the model's run root.
            with tempfile.TemporaryDirectory(prefix=".review-render-", dir=self.work.parent) as scratch:
                kwargs = {"stopped": stopped} if stopped else {}
                output = _render(self.runtime, Path(scratch), [svg for _, _, svg, _ in todo],
                                 allow_partial=allow_partial, **kwargs)
            for (name, revision, _, original_revision), png in zip(todo, output, strict=True):
                if png is not None:
                    images[name] = (revision, png, original_revision)
        return images

    @contextmanager
    def preparing(self, cancel_event):
        """Overlap the parameterized SVG checker with a private, discardable render."""
        if (self.native_edit or self.image or self.renders or cancel_event.is_set()
                or os.environ.get("PPT_STUDIO_PARALLEL_PREVIEW") == "0"):
            yield None
            return
        abort = threading.Event()

        def prepare():
            def stopped():
                return abort.is_set() or cancel_event.is_set()
            return self._capture(self._selected(None), allow_partial=True, stopped=stopped)

        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-preview") as pool:
            try:
                pending = pool.submit(prepare)
            except RuntimeError:
                # A constrained runtime can still use the synchronous path.
                pending = None
            try:
                yield pending
            finally:
                abort.set()

    def render(self, requested=None, *, allow_partial=False, prepared=None):
        staged = None
        if prepared is not None:
            try:
                staged = prepared.result()
            except InterruptedError:
                raise
            except Exception as exc:
                logging.warning("并行预览不可用，按当前页面重新渲染：%s", exc)
        with self.guard:
            names = self._selected(requested)
            todo, ready = [], set()
            for name in names:
                current = self.renders.get(name)
                if current and self._current(name, current):
                    self.reused_count += 1
                    ready.add(name)
                else:
                    todo.append(name)
            images = self._capture(todo, allow_partial=allow_partial, staged=staged)
            for name, (revision, png, original_revision) in images.items():
                try:
                    if self._render_page(name, check_revision=revision)[0] != revision:
                        raise ValueError(f"{name} 在渲染期间发生变更，请重试。")
                    result = self._write_review_image(name, revision, png, original_revision)
                except (OSError, ValueError, etree.XMLSyntaxError) as exc:
                    if not allow_partial:
                        raise
                    logging.warning("%s 无法保存巡检图：%s", name, exc)
                    continue
                self.renders[name] = result
                self.render_count += 1
                ready.add(name)
            return [{"page": name, "image": self.renders[name].inspect.as_posix()}
                    for name in names if name in ready]

    def observe(self, event):
        if not self.review:
            return
        kind, call = event.get("type"), event.get("callId")
        if (not isinstance(call, str) or (kind == "tool_call" and event.get("tool") != "read_image")
                or (kind == "tool_result" and call not in self.pending_reads)
                or kind not in {"tool_call", "tool_result"}):
            return
        with self.guard:
            if kind == "tool_call" and event.get("tool") == "read_image":
                payload = event.get("input")
                path = None
                if isinstance(payload, dict):
                    for key in ("file_path", "filePath", "path"):
                        if isinstance(payload.get(key), str) and payload[key].strip():
                            path = payload[key].strip()
                            break
                if not isinstance(path, str):
                    return
                candidates = set()
                for base in (self.work, self.work / self.project):
                    raw_path = Path(os.path.abspath(base / path))
                    candidates.add(raw_path)
                    try:
                        candidates.add(raw_path.resolve())
                    except OSError:
                        pass
                # _read rejects symlink components within work. Only the root may
                # have a different spelling (e.g. macOS /tmp and /private/tmp).
                roots = {self.work, self.work.resolve()}
                relative = {p.relative_to(root) for root in roots for p in candidates if p.is_relative_to(root)}
                for name, render in self.renders.items():
                    if render.inspect in relative and self._current(name, render):
                        self.pending_reads[call] = (name, render)
                        break
            elif kind == "tool_result" and (pending := self.pending_reads.pop(call, None)):
                name, render = pending
                if event.get("status") == "completed" and self._current(name, render):
                    self.reads.add((name, render.revision, render.inspect_hash))
                self.read_changed.notify_all()

    def register(self, requested=None, reviews=None):
        with self.guard:
            names = self._selected(requested)
            # Mailbox requests can overtake stdout between two read_image calls.
            # Wait for receipts without rehashing the deck on every notification.
            if (self.thread or self.pending_reads) and all(name in self.renders for name in names):
                expected = {(name, self.renders[name].revision, self.renders[name].inspect_hash) for name in names}
                self.read_changed.wait_for(lambda: expected <= self.reads, timeout=0.5)
            # The wait released the lock. Revalidate every page against current files.
            rejected = [name for name in names if not self._reviewable(name)]
            if rejected:
                raise ValueError("需要查看当前整页渲染后再登记：" + "、".join(rejected))
            art = editorial.enabled(self.job)
            if art and (not isinstance(reviews, dict) or set(reviews) != set(names) or any(
                not isinstance(item, dict) or any(type(item.get(key)) is not bool for key in editorial.ART_CHECKS)
                for item in reviews.values()
            )):
                raise ValueError("请为登记的每一页提供 balance、geometry、focus、integration 四项判断。")
            denied = {}
            accepted = []
            for name in names:
                render = self.renders[name]
                if art and not all(reviews[name][key] for key in editorial.ART_CHECKS):
                    issue = reviews[name].get("issue")
                    if not isinstance(issue, str) or not issue.strip():
                        raise ValueError("请说明审美退回原因。")
                    self.art_rejections[name] = render.revision
                    self.approved.pop(name, None)
                    with _directory(self.work, self.project / ".review", create=True) as directory:
                        try:
                            os.unlink(Path(name).stem + ".json", dir_fd=directory)
                        except FileNotFoundError:
                            pass
                    denied[name] = issue[:240]
                    continue
                if art and self.art_rejections.get(name) == render.revision:
                    denied[name] = "先调整构图，再重渲染和读图。"
                    continue
                accepted.append(name)
                record = {"page": name, "status": "ok", "design_intent_check": {"render_delivers": True},
                          "screenshot_paths": [render.screenshot.relative_to(self.project).as_posix()],
                          "renderer": "studio.chromium.v1", "svg_inputs": render.revision,
                          "png_sha256": render.screenshot_hash}
                if art:
                    record["artDirection"] = {key: reviews[name][key] for key in editorial.ART_CHECKS}
                _write(self.work, self.project / ".review" / (Path(name).stem + ".json"), _json(record))
                self.approved[name] = render
            return {"registered": accepted, **({"rework": denied} if denied else {})}

    def _reviewable(self, name):
        render = self.renders.get(name)
        return (render is not None and (name, render.revision, render.inspect_hash) in self.reads
                and self._current(name, render))

    def screenshot(self, name):
        with self.guard:
            approved = self.approved.get(name)
            if approved is None or self.renders.get(name) != approved or not self._reviewable(name):
                raise ValueError(f"{name} 缺少真实渲染且已复核的截图。")
            return approved.screenshot.relative_to(self.project).as_posix()

    def metrics(self):
        return {"renderedPages": self.render_count, "reusedRenders": self.reused_count,
                "registeredPages": len(self.approved), "pageContentVersions": len(self.snapshot_digests)}

    def pending(self, slides=None):
        pending = []
        names = [slide.name for slide in slides] if slides is not None else self._pages()
        for index, name in enumerate(names, 1):
            try:
                self.screenshot(name)
            except ValueError:
                pending.append(index)
        return pending

    def _content(self):
        records = [page_content.parse_page(name, _read(self.work, self.project / self.svg_folder / name))
                   for name in self._pages()]
        return page_content.build_snapshot(records)

    def content(self):
        with self.guard:
            record, key = self._content()
            _write(self.work, self.project / CONTENT_PATH, _json(record))
            self.snapshot_digests.add(key)
            return {"path": str(self.work / self.project / CONTENT_PATH), "revision": key, "pages": len(record["pages"])}

    def _notes_snapshot(self):
        folder = self.project / "notes"
        try:
            with _directory(self.work, folder) as descriptor:
                names = sorted(name for name in os.listdir(descriptor) if name.endswith(".md") and not name.startswith("."))
            return {name: _sha(data) for name in names if (data := _read(self.work, folder / name)).strip()}
        except FileNotFoundError:
            return {}

    def confirm_notes(self, key):
        with self.guard:
            _, current = self._content()
            if not isinstance(key, str) or key != current or key not in self.snapshot_digests:
                raise ValueError("页面已变更，请重新提取页面文字并同步讲稿。")
            files = self._notes_snapshot()
            if not files:
                raise ValueError("未找到逐页讲稿。")
            self.notes_key = key, files
            return {"pages_revision": key, "note_files": len(files)}

    def validate_notes(self):
        if not self.notes:
            return
        try:
            current_files = self._notes_snapshot()
            if not current_files and not self.baseline_notes and not self.explicit_notes:
                return
            record, key = self._content()
            if (current_files == self.baseline_notes and self.baseline_note_semantics is not None
                    and page_content.notes_semantics(record, current_files) == self.baseline_note_semantics):
                return
        except (OSError, ValueError) as exc:
            raise production.AuthoringIssue("请提取当前页面文字并同步逐页讲稿。") from exc
        if self.notes_key != (key, current_files):
            raise production.AuthoringIssue("逐页讲稿与最终页面未同步。请使用 studio_page_content 和 studio_confirm_notes 核对。")


def for_job(runtime, layout, job, native_workspace=None, image_inputs=None):
    if ((layout.project is None and native_workspace is None) or
            not (universal.enabled(job) and not job.get("exportSource")
                 or enabled(job, planning=job.get("agentPhase") in {"goal", "design", "revise"}))):
        return None
    return Fidelity(runtime, layout, job, native_workspace, image_inputs)
