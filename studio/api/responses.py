"""Read and serve previews, exports and authorized files."""

from collections import OrderedDict
from hashlib import sha256
import logging
import os
import re
import signal
import sqlite3
import subprocess
import tempfile
import threading
from html import escape
from pathlib import Path
from urllib.parse import quote, unquote

import config

_STREAM_CHUNK = 64 * 1024
_EXPORT_CACHE_LOCK = threading.Lock()
_EXPORT_CACHE: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_EXPORT_CACHE_MAX = 6
_EXPORT_CACHE_BYTES = 96 * 1024 * 1024


def _export_cache_get(key):
    with _EXPORT_CACHE_LOCK:
        data = _EXPORT_CACHE.get(key)
        if data is not None:
            _EXPORT_CACHE.move_to_end(key)
        return data


def _export_cache_put(key, data):
    if len(data) > _EXPORT_CACHE_BYTES:
        return
    with _EXPORT_CACHE_LOCK:
        _EXPORT_CACHE[key] = data
        _EXPORT_CACHE.move_to_end(key)
        size = sum(map(len, _EXPORT_CACHE.values()))
        while len(_EXPORT_CACHE) > _EXPORT_CACHE_MAX or size > _EXPORT_CACHE_BYTES:
            _, removed = _EXPORT_CACHE.popitem(last=False)
            size -= len(removed)


def _safe_resolve(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        return None


class PreviewResponses:
    def _stream_file(self, path: Path, content_type: str, *, cache="no-store", headers=()):
        size = path.stat().st_size
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        if cache:
            self.send_header("Cache-Control", cache)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        with path.open("rb") as fh:
            while chunk := fh.read(_STREAM_CHUNK):
                self.wfile.write(chunk)

    def _editor_session(self, pid, query, actor=None):
        try:
            with self.runtime.JOBS_LOCK:
                expected = query.get("pptx", [None])[0]
                return self._json(200, self.runtime.visual_editor.build_editor_session(
                    self.runtime, pid, expected, actor=actor))
        except self.runtime.APIError as exc:
            return self._err(exc.status, exc.code, str(exc))
        except (OSError, ValueError) as exc:
            return self._err(422, "editor_load_failed", str(exc))

    def _editor_image_upload(self, pid, query, actor=None):
        with self.runtime.JOBS_LOCK:
            self.runtime._work_for_postprocess(pid, actor=actor)
        original = (query.get("name") or [""])[0].replace("\x00", "")
        n = self.content_length(self.runtime.visual_editor.MAX_IMAGE_BYTES)
        if not n:
            raise ValueError("图片内容为空。")
        data = self.rfile.read(n)
        if len(data) != n:
            raise ValueError("图片上传不完整，请重试。")
        result = self.runtime.visual_editor.save_staged_image(self.runtime.JOBS, pid, original, data)
        return self._json(201, result)

    def _editor_image_read(self, pid, token, actor=None):
        try:
            with self.runtime.JOBS_LOCK:
                self.runtime._work_for_postprocess(pid, actor=actor)
            path, mime = self.runtime.visual_editor.resolve_staged_image(self.runtime.JOBS, pid, token)
            if not path.is_file():
                return self._err(404, "not_found", "图片不存在")
        except self.runtime.APIError as exc:
            return self._err(exc.status, exc.code, str(exc))
        except (FileNotFoundError, ValueError) as exc:
            return self._err(404, "not_found", str(exc))
        except OSError:
            return self._err(404, "not_found", "图片无法读取")
        try:
            self._stream_file(path, mime, cache="no-store")
        except OSError:
            if not getattr(self, "_headers_sent", False):
                return self._err(404, "not_found", "图片无法读取")

    def _job_source_page(self, jid, index, actor=None):
        """Serve an authenticated job's uploaded/archived source image for side-by-side review."""
        job = self.runtime.get_job(jid, actor=actor)
        if not job:
            return self._err(404, "not_found", "任务不存在")
        sources = job.get("sources") or []
        if not isinstance(sources, list) or not 0 <= index < len(sources):
            return self._err(404, "not_found", "源图片不存在")
        rel = sources[index]
        if not isinstance(rel, str) or "\x00" in rel:
            return self._err(404, "not_found", "源图片路径无效")
        target = _safe_resolve(self.runtime.PM_ROOT / rel)
        if target is None or not target.is_file() or not self.runtime.delivery.inside(target, self.runtime.INPUTS):
            target = None
            pid = job.get("project")
            stem = Path(rel).stem
            if pid and stem:
                candidates = []
                if job.get("state") == "done":
                    proj = self.runtime._resolve_project(pid)
                    if proj:
                        candidates.append(proj)
                draft_proj = self.runtime._resolve_render_job(jid, pid)
                if draft_proj:
                    candidates.append(draft_proj)
                for proj in candidates:
                    sp = _safe_resolve(proj / "images" / "source-pages" / f"{index + 1:02d}_{stem}.png")
                    if sp is not None and sp.is_file() and self.runtime.delivery.inside(sp, proj / "images"):
                        target = sp
                        break
            if target is None:
                return self._err(404, "not_found", "源图片已移除")
        mime = self.runtime.PREVIEW_IMAGE_MIME.get(target.suffix.lower())
        if not mime:
            return self._err(404, "not_found", "非图片资源")
        try:
            self._stream_file(target, mime, cache="no-store")
        except OSError:
            if not getattr(self, "_headers_sent", False):
                return self._err(404, "not_found", "源图片无法读取")

    def _postprocess_read(self, pid, index, kind, query, actor=None):
        try:
            with self.runtime.JOBS_LOCK:
                work = self.runtime._work_for_postprocess(pid, actor=actor)
                if (version := query.get("pptx", [None])[0]) is not None and version != work["pptx"]:
                    raise self.runtime.APIError(409, "invalid_state", "作品已更新，请重新打开预览。")
                if index is not None:
                    slide_path = self.runtime._work_slide(work, int(index))
                    is_native = work["mode"] == "edit"
                else:
                    if not self.runtime._visual_review_ready():
                        raise self.runtime.APIError(422, "capability_unavailable", "导出需要 Playwright 和 Chromium。")
                    slide_paths = [self.runtime._work_slide(work, i) for i in range(len(work["slidePaths"]))]
                    title = work["title"]
                    pptx_ref = work["pptx"]
            if index is not None:
                source = self.runtime._embed_preview_images(slide_path, slide_path.read_text(encoding="utf-8"))
                return self._json(200, self.runtime.postprocess.editable_slide(slide_path, source, native=is_native))

            pages = []
            revision = sha256()
            for path in slide_paths:
                svg = self.runtime._inline_svg_icons_for_render(path.parent.parent, path.read_text(encoding="utf-8"))
                page = self.runtime._embed_preview_images(path, svg)
                # Hash the exact renderer input, including asset bytes and page order.
                revision.update(sha256(page.encode("utf-8")).digest())
                pages.append(page)
            cache_key = pptx_ref, kind, revision.hexdigest()
            data = _export_cache_get(cache_key)
            if data is None:
                if not self.runtime.FORMAT_SLOTS.acquire(timeout=5):
                    raise self.runtime.APIError(429, "busy", "其他格式正在导出，请稍后重试。")
                try:
                    data = _export_cache_get(cache_key)
                    if data is None:
                        data = self.runtime.postprocess.render_format(pages, kind)
                        _export_cache_put(cache_key, data)
                finally:
                    self.runtime.FORMAT_SLOTS.release()
        except self.runtime.APIError as exc:
            return self._err(exc.status, exc.code, str(exc))
        except (OSError, ValueError) as exc:
            return self._err(422, "export_failed", str(exc))
        except Exception:
            logging.exception("预览后处理失败")
            return self._err(500, "export_failed", "渲染未完成，请重试。")
        suffix = ".pdf" if kind == "pdf" else "-PNG.zip"
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf" if kind == "pdf" else "application/zip")
        self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(title + suffix, safe='')}")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _upload_preview(self, rel, index, actor=None):
        source = self.runtime.PM_ROOT / rel
        try:
            if not rel or "\x00" in rel or source.suffix.lower() != ".pptx" or not self.runtime.delivery.inside(source, self.runtime.INPUTS):
                return self._err(404, "not_found", "原稿不存在，请重新上传。")
            if self.runtime._is_enterprise_mode():
                record = self.runtime.store.upload_record(rel)
                if record:
                    self.runtime._require_access(record["ownerId"], actor, "无权访问该上传素材")
                registration = (record["name"],) if record else None
            else:
                registration = self.runtime.store.uploaded(rel)
            if not registration or not source.is_file():
                return self._err(404, "not_found", "原稿不存在，请重新上传。")
            cache = source.parent / (".studio-preview-" + source.name)
            if not self.runtime.delivery.inside(cache, self.runtime.INPUTS):
                return self._err(404, "not_found", "预览目录不可用。")
            if index is None and not cache.is_dir():
                if not self.runtime.UPLOAD_PREVIEW_SLOT.acquire(timeout=5):
                    return self._err(429, "preview_busy", "正在准备另一份原稿，请稍后重试。")
                try:
                    if not cache.is_dir():
                        with tempfile.TemporaryDirectory(prefix=".preview-", dir=source.parent) as scratch:
                            rendered = Path(scratch) / "output"
                            command = [str(config.python_executable(self.runtime.engine.PM_ROOT)),
                                       str(self.runtime.engine.PM_ROOT / "skills/ppt-master/scripts/pptx_to_svg.py"),
                                       str(source), "-o", str(rendered), "--inheritance-mode", "flat", "--embed-images"]
                            proc = subprocess.Popen(
                                command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True,
                            )
                            try:
                                rc = proc.wait(timeout=90)
                            except subprocess.TimeoutExpired:
                                try:
                                    os.killpg(proc.pid, signal.SIGKILL)
                                except (ProcessLookupError, PermissionError, OSError):
                                    pass
                                try:
                                    proc.wait(timeout=5)
                                except subprocess.TimeoutExpired:
                                    pass
                                raise
                            if rc != 0:
                                raise subprocess.CalledProcessError(rc, command)
                            pages = self.runtime.delivery.preview_pages(rendered / "svg")
                            if not pages:
                                return self._err(422, "preview_failed", "这份原稿没有可预览的幻灯片。")
                            (rendered / "svg").rename(cache)
                finally:
                    self.runtime.UPLOAD_PREVIEW_SLOT.release()
            pages = self.runtime.delivery.preview_pages(cache)
            if index is None:
                return self._json(200, {"name":registration[0], "pageCount":len(pages)})
            if not 1 <= index <= len(pages) or not self.runtime.delivery.inside(pages[index - 1], cache):
                return self._err(404, "not_found", "预览页不存在，请重新打开原稿。")
            return self._send_preview_svg(pages[index - 1].read_text(encoding="utf-8"), "no-store", sandbox=True)
        except self.runtime.APIError:
            raise
        except subprocess.TimeoutExpired:
            return self._err(504, "preview_timeout", "生成预览超时，可以重试或继续编辑原稿。")
        except (OSError, subprocess.CalledProcessError, ValueError):
            return self._err(422, "preview_failed", "暂时无法读取这份 PPTX 的预览。")
        except sqlite3.Error:
            return self._err(503, "storage_unavailable", "暂时无法读取上传记录，请稍后重试。")

    def _preview(self, rel, *, project_slide=False, actor=None):
        """模板预览：把 {{TOKEN}} 换成示例文案后返回 SVG，供卡片缩略使用。"""
        if not rel or "\x00" in rel:
            return self._err(404, "not_found", "预览文件不存在")
        raw_target = self.runtime.ROOT / rel
        target = _safe_resolve(raw_target)
        if target is None or target.suffix != ".svg" or not target.is_file():
            return self._err(404, "not_found", "预览文件不存在")
        allowed_roots = (self.runtime.PROJECTS, self.runtime.JOBS, self.runtime.TEMPLATES, self.runtime.ROOT)
        if not any(self.runtime.delivery.inside(raw_target, base) or self.runtime.delivery.inside(target, base)
                   for base in allowed_roots):
            return self._err(404, "not_found", "预览文件不存在")
        if project_slide:
            allowed = (self.runtime._registered_slide(rel, raw_target, actor=actor)
                       or (raw_target != target and self.runtime._registered_slide(rel, target, actor=actor)))
        else:
            allowed = (rel == self.runtime.delivery._public_ref(target, self.runtime.ROOT)
                       and self.runtime._template_preview_available(target, actor=actor))
        if not allowed:
            return self._err(404, "not_found", "预览未登记")
        try:
            svg = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return self._err(404, "not_found", "预览已移除或文件无法读取")
        svg = self.runtime._embed_preview_images(target, svg)

        if project_slide:
            return self._send_preview_svg(svg, "no-cache", sandbox=True)

        samples = self.SAMPLE
        templates_resolved = _safe_resolve(self.runtime.TEMPLATES)
        parts = target.relative_to(templates_resolved).parts if (templates_resolved and target.is_relative_to(templates_resolved)) else ()
        if len(parts) == 4 and parts[2] == "templates":
            kind = {"layouts": "layout", "decks": "deck"}.get(parts[0])
            custom = self.runtime.I18N.get(kind, {}).get(parts[1], {}).get("previewSample", {})
            samples = samples | custom

        def repl(m):
            key = m.group(1)
            if key in samples:
                return escape(samples[key])
            for k, v in samples.items():
                if key.startswith(k):
                    return escape(v)
            return "示例"
        svg = re.sub(r"\{\{([A-Z0-9_]+)\}\}", repl, svg)
        self._send_preview_svg(svg, "max-age=60", sandbox=True)

    def _style_preview(self, sid):
        """返回 PPT Master 内置的 18 套视觉风格 SVG 样张。"""
        if not re.fullmatch(r"[a-z0-9-]+", sid or ""):
            return self._err(404, "not_found", "风格预览不存在")
        target = _safe_resolve(self.runtime.STYLE_PREVIEWS_DIR / f"{sid}.svg")
        if target is None or not self.runtime.delivery.inside(target, self.runtime.STYLE_PREVIEWS_DIR) or not target.is_file():
            return self._err(404, "not_found", "风格预览不存在")
        try:
            svg = target.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return self._err(404, "not_found", "风格预览无法读取")
        self._send_preview_svg(svg, "max-age=300", sandbox=True)

    def _render_host(self, path):
        """无头视觉巡检渲染宿主，兼容 PPT Master visual_review.py --server-url 契约。"""
        draft = re.fullmatch(r"/api/render/jobs/(job_[0-9]{8}_[0-9]{6}_[a-f0-9]{4})/([^/]+)/(.+)", path)
        if draft:
            jid, pid, rest = draft.groups()
            project = self.runtime._resolve_render_job(jid, unquote(pid))
        else:
            published = re.fullmatch(r"/api/render/([^/]+)/(.+)", path)
            if not published:
                return self._err(404, "not_found", "渲染路径无效")
            pid, rest = published.groups()
            project = self.runtime._resolve_project(unquote(pid))
        if not project:
            return self._err(404, "not_found", "项目不存在")
        if rest in {"view/index", "view/index/"}:
            body = b"<!doctype html><html><head><meta charset='utf-8'></head><body></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            if draft:
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        if rest == "view/index/api/health":
            return self._json(200, {
                "service": "live_preview",
                "project": str(project.resolve()),
                "svg_output": str((project / "svg_output").resolve()),
            })
        ms = re.fullmatch(r"view/index/api/slide/([^/]+)", rest)
        if ms:
            name = unquote(ms[1])
            if not name.endswith(".svg") or "/" in name or "\\" in name or name.startswith(".") or "\x00" in name:
                return self._err(404, "not_found", "页面不存在")
            svg_file = _safe_resolve(project / "svg_output" / name)
            if svg_file is None or not svg_file.is_file() or not self.runtime.delivery.inside(svg_file, project / "svg_output"):
                return self._err(404, "not_found", "页面不存在")
            content = svg_file.read_text(encoding="utf-8", errors="replace")
            content = re.sub(r"\bxlink:href=", "href=", content)
            content = self.runtime._inline_svg_icons_for_render(project, content)
            return self._json(200, {"content": content})
        mi = re.fullmatch(r"(?:view/)?images/(.+)", rest)
        if mi:
            rel = unquote(mi[1])
            if "\x00" in rel:
                return self._err(404, "not_found", "图片不存在")
            img_root = _safe_resolve(project / "images")
            asset = _safe_resolve(img_root / rel) if img_root is not None else None
            mime = self.runtime.PREVIEW_IMAGE_MIME.get(asset.suffix.lower()) if asset is not None else None
            if asset is None or not mime or not asset.is_file() or not self.runtime.delivery.inside(asset, img_root):
                return self._err(404, "not_found", "图片不存在")
            try:
                self._stream_file(asset, mime, cache="no-store")
            except OSError:
                if not getattr(self, "_headers_sent", False):
                    return self._err(404, "not_found", "图片无法读取")
            return
        return self._err(404, "not_found", "未知渲染路径")

    def _send_preview_svg(self, svg, cache_control, *, sandbox=False):
        body = svg.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if self.runtime._is_enterprise_mode() else cache_control)
        if sandbox:
            self.send_header("Content-Security-Policy", "sandbox")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, rel, actor=None):
        if not rel or "\x00" in rel:
            return self._err(404, "forbidden", "路径不合法")
        target = _safe_resolve(self.runtime.ROOT / rel)
        if target is None:
            return self._err(403, "forbidden", "路径不合法")
        if (not self.runtime._registered_download(rel, target, actor=actor)
                or not self.runtime._valid_published_pptx(target)):
            return self._err(403 if rel else 404, "forbidden", "路径不合法")
        ctype = ("application/vnd.openxmlformats-officedocument.presentationml.presentation"
                 if target.suffix == ".pptx" else
                 "image/svg+xml" if target.suffix == ".svg" else "application/octet-stream")
        extra_headers = []
        if target.suffix == ".pptx":
            fallback = re.sub(r'[^\x20-\x7e]|["\\]', "_", target.name)
            if not re.search(r"[A-Za-z0-9]", Path(fallback).stem):
                fallback = "presentation.pptx"
            filename = quote(target.name, safe="")
            extra_headers.append(("Content-Disposition",
                                  f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{filename}"))
        cache = "no-store" if self.runtime._is_enterprise_mode() else ""
        try:
            self._stream_file(target, ctype, cache=cache, headers=extra_headers)
        except OSError:
            if not getattr(self, "_headers_sent", False):
                return self._err(404, "not_found", "作品已移除或文件无法读取")
