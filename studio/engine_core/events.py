"""Engine event classification and file-based progress snapshots."""

import json
import logging
import math
import os
import re
import signal
import stat
import threading
import time
from pathlib import Path

from engine_core.fidelity import NOTES_TOOL, REGISTER_TOOL, REVIEW_TOOL, SYNC_TOOL


TOOL_ACTIONS = {REVIEW_TOOL: "visual_review", REGISTER_TOOL: "review_registered",
                NOTES_TOOL: "page_content", SYNC_TOOL: "notes_synced",
                "studio_image_gen": "image_gen", "studio_image_search": "image_search"}
LIVE_ACTIONS = {"visual_review", "checking", "image_review", "review_registered", "page_content", "notes_synced"}


def _valid_page_count(count):
    return type(count) is int and 1 <= count <= 60


_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]+")
_SCAFFOLD_RE = re.compile(r"\[[ \t]*fill\b", re.I)
_LOCK_SPLIT_RE = re.compile(r"[ \t]*(?:[—–|·：]|(?<!\d):(?!(?://|\d)))[ \t]*|[ \t]+-[ \t]+")
_LAYOUT_DISALLOWED_RE = re.compile(r"[,，。.;；?!？！()（）\[\]{}\"'“”‘’]")
_SPEC_SLIDE_RE = re.compile(
    r"^#{3,4}[ \t]*Slide[ \t]+([0-9]+)\b(?:[ \t]*[:：·\-—–][ \t]*(.*)|[ \t]+(.*))?"
)


def _is_scaffold_text(value) -> bool:
    return isinstance(value, str) and bool(_SCAFFOLD_RE.search(value))


def _clean_outline_text(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(_CONTROL_RE.sub("", value).split())[:limit].rstrip()


def _normalize_outline_items(raw_items) -> list[dict] | None:
    """Normalize lightweight slide outline items to {page, title, layout} or return None."""
    if not isinstance(raw_items, list) or not raw_items:
        return None
    items = []
    for entry in raw_items:
        if isinstance(entry, dict):
            raw_title = ""
            for key in ("title", "heading", "topic"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    raw_title = value
                    break
            raw_layout = ""
            for key in ("layout", "type"):
                value = entry.get(key)
                if isinstance(value, str) and value.strip():
                    raw_layout = value
                    break
            if _is_scaffold_text(raw_title) or _is_scaffold_text(raw_layout):
                continue
            raw_page = entry.get("page")
            page = raw_page if type(raw_page) is int and raw_page >= 1 else len(items) + 1
            items.append({
                "page": page,
                "title": _clean_outline_text(raw_title, 48),
                "layout": _clean_outline_text(raw_layout, 24),
            })
        elif isinstance(entry, str):
            if _is_scaffold_text(entry):
                continue
            items.append({
                "page": len(items) + 1,
                "title": _clean_outline_text(entry, 48),
                "layout": "",
            })
    if not _valid_page_count(len(items)):
        return None
    if not any(item["title"] or item["layout"] for item in items):
        return None
    return items


def _outline_from_blueprint(blueprint) -> list[dict] | None:
    if not isinstance(blueprint, dict):
        return None
    sections = blueprint.get("sections")
    raw_slides = None
    if isinstance(sections, list) and all(
        isinstance(section, dict) and isinstance(section.get("slides"), list) for section in sections
    ):
        raw_slides = [slide for section in sections for slide in section["slides"]]
    elif "sections" not in blueprint and isinstance(blueprint.get("pages"), list):
        raw_slides = blueprint["pages"]
    if not isinstance(raw_slides, list):
        return None
    dict_slides = [slide for slide in raw_slides if isinstance(slide, dict)]
    if len(dict_slides) != len(raw_slides):
        raw_slides = dict_slides
    return _normalize_outline_items(raw_slides)


def _split_lock_entry(value: str) -> tuple[str, str]:
    text = " ".join(_CONTROL_RE.sub("", value).split())
    parts = _LOCK_SPLIT_RE.split(text, maxsplit=1)
    if len(parts) == 2:
        left, right = parts[0].strip(), parts[1].strip()
        visual_len = sum(2 if ord(ch) > 127 else 1 for ch in left)
        if (
            left
            and right
            and len(left) <= 24
            and visual_len <= 24
            and len(left.split()) <= 3
            and not left.isdigit()
            and not _LAYOUT_DISALLOWED_RE.search(left)
        ):
            return left, right
    return "", text


def _outline_from_lock(lock: str) -> list[dict] | None:
    rhythm = _markdown_section(lock, "page_rhythm")
    if not rhythm:
        return None
    by_page = {}
    for page_str, value in re.findall(r"^[ \t]*-[ \t]+P([0-9]+):([^\n]*)", rhythm, re.M):
        if not value.strip() or _is_scaffold_text(value):
            continue
        digits = page_str.lstrip("0")
        if not digits:
            continue
        page_num = int(digits)
        if page_num in by_page:
            continue
        layout, title = _split_lock_entry(value)
        by_page[page_num] = {"page": page_num, "title": title, "layout": layout}
    if not by_page:
        return None
    return _normalize_outline_items([by_page[num] for num in sorted(by_page)])


def _outline_from_spec(spec: str) -> list[dict] | None:
    outline = _markdown_section(spec, r"IX\.[^\n]*")
    if not outline:
        return None
    by_page = {}
    for line in outline.splitlines():
        if _is_scaffold_text(line):
            continue
        match = _SPEC_SLIDE_RE.match(line)
        if not match:
            continue
        digits = match[1].lstrip("0")
        if not digits:
            continue
        page_num = int(digits)
        if page_num in by_page:
            continue
        raw_title = match[2] if match[2] is not None else (match[3] or "")
        by_page[page_num] = {"page": page_num, "title": raw_title, "layout": ""}
    if not by_page:
        return None
    return _normalize_outline_items([by_page[num] for num in sorted(by_page)])


def _detect_planned_outline(project: Path | None) -> list[dict] | None:
    """Read lightweight planned slide titles and layouts in blueprint, lock, and design-spec order."""
    if project is None:
        return None

    try:
        blueprint = json.loads((project / "analysis/studio-deck-blueprint.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        blueprint = None
    if (outline := _outline_from_blueprint(blueprint)) is not None:
        return outline

    try:
        lock = (project / "spec_lock.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        lock = ""
    if (outline := _outline_from_lock(lock)) is not None:
        return outline

    try:
        spec = (project / "design_spec.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    return _outline_from_spec(spec)


def _markdown_section(text, heading):
    match = re.search(rf"^##[ \t]+{heading}[ \t]*\n(.*?)(?=^##[ \t]+|\Z)", text, re.M | re.S)
    return match[1] if match else ""


def _detect_planned_pages(project: Path | None) -> int | None:
    """Read the first usable page plan in blueprint, lock, and design-spec order."""
    if project is None:
        return None

    try:
        blueprint = json.loads((project / "analysis/studio-deck-blueprint.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        blueprint = None
    if isinstance(blueprint, dict):
        sections = blueprint.get("sections")
        count = 0
        if isinstance(sections, list) and all(
            isinstance(section, dict) and isinstance(section.get("slides"), list) for section in sections
        ):
            count = sum(len(section["slides"]) for section in sections)
        elif "sections" not in blueprint and isinstance(blueprint.get("pages"), list):
            count = len(blueprint["pages"])
        if _valid_page_count(count):
            return count

    try:
        lock = (project / "spec_lock.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        lock = ""
    rhythm = _markdown_section(lock, "page_rhythm")
    count = len({page.lstrip("0") for page, value in re.findall(r"^[ \t]*-[ \t]+P([0-9]+):([^\n]*)", rhythm, re.M)
                 if value.strip() and "[fill]" not in value.lower()})
    if _valid_page_count(count):
        return count

    try:
        spec = (project / "design_spec.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    outline = _markdown_section(spec, r"IX\.[^\n]*")
    count = sum("[fill]" not in line.lower() for line in outline.splitlines()
                if re.match(r"^#{3,4}[ \t]*Slide[ \t]+\d+\b", line))
    if _valid_page_count(count):
        return count

    overview = _markdown_section(spec, r"I\.[^\n]*")
    for line in overview.splitlines():
        if "[fill" not in line.lower():
            match = re.match(r"^\|[ \t]*Page Count[ \t]*\|[ \t]*([0-9]+)", line)
            if match:
                digits = match[1].lstrip("0")
                count = int(digits) if 0 < len(digits) <= 2 else 0
                if _valid_page_count(count):
                    return count
    return None


def _svg_version(runtime, info):
    return (info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size)


def _stable_preview(runtime, path, version):
    try:
        return runtime.delivery.is_svg_page(path) and runtime._svg_version(path.lstat()) == version
    except OSError:
        return False


def _slide_snapshot(runtime, project):
    if project is None:
        return {}
    slides = project / "svg_output"
    if not runtime.delivery.inside(slides, project):
        return {}
    versions = {}
    for path in runtime.delivery.preview_pages(slides):
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        version = runtime._svg_version(info)
        if stat.S_ISREG(info.st_mode) and info.st_size and runtime._stable_preview(path, version):
            versions[runtime.delivery._public_ref(path, runtime.ROOT)] = "-".join(f"{value:x}" for value in version)
    return versions


class DraftStream:
    """Count complete page objects in a streamed proposal, never publish their content."""

    _START = re.compile(r'(?<!\\)"slides"\s*:\s*\[')
    _DECODER = json.JSONDecoder()

    def __init__(self):
        self.received = 0
        self._parts = []
        self._inside = False
        self._size = self._attempts = 0

    def feed(self, chunk):
        # Only advisory. Bound both speculative parsing and incomplete input.
        # A later final event remains the authoritative reply.
        if self._parts is None:
            return
        self._size += len(chunk)
        if self._size > 256 * 1024 or self._attempts >= 1024:
            self._parts = None
            return
        self._parts.append(chunk)
        if "}" not in chunk:
            return
        self._attempts += 1
        text = "".join(self._parts)
        pos, previous = 0, self.received
        while self.received < 60:
            if not self._inside:
                start = self._START.search(text, pos)
                if not start:
                    break
                self._inside = True
                pos = start.end()
            while pos < len(text) and text[pos] in " \t\r\n,":
                pos += 1
            if pos == len(text):
                break
            if text[pos] == "]":
                self._inside = False
                pos += 1
                continue
            if text[pos] != "{":
                self._parts = None
                return
            try:
                slide, end = self._DECODER.raw_decode(text, pos)
            except (ValueError, RecursionError):
                break
            if not all(isinstance(slide.get(k), str) and slide[k].strip() for k in ("layout", "title", "lead")):
                self._parts = None
                return
            self.received += 1
            pos = end
        self._parts = [text[pos:]] if self.received < 60 else None
        self._size = len(text) - pos
        if self.received > previous:
            return self.received


def _preparation_label(runtime, activities, measured):
    if measured.get("waitingForDelegate"):
        return "正在等待协作结果"
    action = next((a for a in reversed(activities) if a["code"] in runtime.PREPARATION_ACTIONS),
                  {"code": "agent_started"})
    if action["code"] == "draft_received" and _valid_page_count(action.get("received")):
        return f"已接收 {action['received']} 页草稿，待校验"
    label = runtime.PREPARATION_ACTIONS[action["code"]]
    if steps := measured.get("steps"):
        label += f" · 已处理 {steps} 步"
    return label


def _tool_activity(runtime, event):
    """Map known tool actions to labels without copying tool input or output into the job."""
    tool = event.get("tool") or event.get("name") or ""
    if isinstance(tool, dict):
        tool = tool.get("name", "")
    if not isinstance(tool, str):
        return None
    if tool in TOOL_ACTIONS:
        return TOOL_ACTIONS[tool]
    name = re.sub(r"[^a-z0-9]", "", tool.lower())
    inputs = event.get("input", {})
    if not isinstance(inputs, dict):
        return None
    if "search" in name and "web" in name:
        return "searching"
    if "fetch" in name and ("web" in name or "url" in name):
        return "fetching"
    command = inputs.get("command")
    if isinstance(command, str):
        for quoted, single, bare in runtime.PYTHON_SCRIPT.findall(command):
            activity = runtime.SCRIPT_ACTIONS.get(Path(quoted or single or bare).name)
            if activity:
                return activity
        if runtime.WEB_REQUEST.search(command):
            return "fetching"
    if name in {"readimage", "viewimage"}:
        return "image_review"
    if name in {"read", "readfile"}:
        return "reading"
    if name in {"write", "writefile", "edit", "editfile", "multiedit", "applypatch"}:
        path = inputs.get("filePath") or inputs.get("file_path") or inputs.get("path") or ""
        if not isinstance(path, str) or not path:
            return None
        lower = path.lower()
        if lower.endswith(".svg") and "svg_output/" in lower:
            return "designing"
        if lower.endswith((".md", ".json")) and any(x in Path(lower).stem for x in ("outline", "提纲", "大纲")):
            return "outline"
        if lower.endswith((".md", ".json")):
            return "writing"
    return None


def iter_events(stream):
    """Skip non-JSON diagnostics and yield structured Harness events."""
    for line in stream:
        try:
            event = json.loads(line)
        except ValueError:
            idx = line.find('{"type":')
            if idx <= 0:
                continue
            try:
                event = json.loads(line[idx:])
            except ValueError:
                continue
        if isinstance(event, dict):
            yield event


class RunProgress:
    '''Activity and timing shared by one job's engine process and watcher.'''

    def __init__(self, runtime, job, emit, started, started_monotonic):
        self.runtime = runtime
        self.job = job
        self.emit = emit
        outline = job.get("qualityOutline")
        counts = (job.get("targetPages"), job.get("plannedPages"), len(outline) if isinstance(outline, list) else 0)
        self.planned_pages = next((count for count in counts if _valid_page_count(count)), 0)
        self.planned_outline = _normalize_outline_items(job.get("plannedOutline"))
        self.started_monotonic = started_monotonic
        self.activity = []
        self.milestones = {"starting": started}
        self.monotonic_marks = {"starting": started_monotonic}
        self.timing = runtime.agent_timing.AgentTiming()
        self.agent_ended = None
        self.activity_lock = threading.Lock()
        self.wake = threading.Event()
        self.once = set()
        self.seen = {}

    def record(self, action, **details):
        with self.activity_lock:
            entry = {"code": action, "at": time.time(), **details}
            if action in {"starting", "workspace_ready", "agent_started", "research_ready", "sources_ready", "template_ready", "outline_ready",
                          "draft_received", "designing", "slide_ready", "checking", "visual_review", "visual_review_deferred", "narration",
                          "compiled_render_started", "compiled_render_finished", "compiled_review_started", "compiled_review_finished",
                          "anchors_ready", "parallel_started", "parallel_finished", "authoring_ready", "agent_finished", "repair_started", "repair_finished", "exporting", "exported",
                          "completed", "failed", "cancelled"}:
                self.milestones.setdefault(action, entry["at"])
                self.monotonic_marks.setdefault(action, time.monotonic())
            effective_target = self.job.get("targetPages") or self.planned_pages
            if action == "slide_ready" and type(effective_target) is int and 0 < effective_target <= details.get("pages", 0):
                self.milestones.setdefault("all_slides_ready", entry["at"])
                self.monotonic_marks.setdefault("all_slides_ready", time.monotonic())
            if self.activity and self.activity[-1]["code"] == action:
                if action not in {"slide_ready", "draft_received"}:
                    entry["count"] = self.activity[-1].get("count", 1) + 1
                self.activity[-1] = entry
            else:
                self.activity.append(entry)
                del self.activity[:-12]
        self.wake.set()

    def milestone(self, action):
        with self.activity_lock:
            if action in self.once:
                return
            self.once.add(action)
        self.record(action)

    def activity_snapshot(self):
        with self.activity_lock:
            return list(self.activity)

    def attach_timing(self, patch, *, finished=False):
        now = time.monotonic()
        if measured := self.timing.snapshot(self.agent_ended or now, finished=finished or self.agent_ended is not None):
            patch["engineTiming"] = measured
        with self.activity_lock:
            patch["milestones"] = dict(self.milestones)
            patch["workTimings"] = self.runtime.agent_timing.phase_intervals(
                self.monotonic_marks, self.started_monotonic, finished=now if finished else None,
                live=None if finished else now)

    def stage(self, text, state="running", progress=None, extra=None):
        elapsed = int(time.monotonic() - self.started_monotonic)
        patch = {"state": state,
                 "stage": f"{text} · 已运行 {elapsed // 60}分{elapsed % 60}秒",
                 "activity": self.activity_snapshot()}
        self.attach_timing(patch)
        if progress is not None:
            patch["progress"] = progress
        if extra:
            patch.update(extra)
        self.emit(patch)


    def watch(self, proc, stop_watch, timed_out, repairing, review_is_idle,
              cancel_event, get_deadline, find_project, revising, redo):
        runtime = self.runtime
        while proc.poll() is None and not cancel_event.is_set() and not stop_watch.is_set():
            try:
                target = max(0, int(self.job.get("targetPages") or 0))
            except (TypeError, ValueError, OverflowError):
                target = 0
            expired = time.monotonic() >= get_deadline()
            try:
                deferred = review_is_idle(force=expired)
            except Exception:
                deferred = False
            if deferred or expired:
                if not deferred:
                    timed_out.set()
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    try:
                        proc.kill()
                    except OSError:
                        pass
                return
            try:
                proj = find_project()
                extra = {}
                if proj:
                    if target == 0 and (detected := _detect_planned_pages(proj)) is not None and detected != self.planned_pages:
                        self.planned_pages = detected
                        extra["plannedPages"] = detected
                    if (detected_outline := _detect_planned_outline(proj)) and detected_outline != self.planned_outline:
                        self.planned_outline = detected_outline
                        extra["plannedOutline"] = detected_outline
                    if "template_ready" not in self.once and (proj / "template_install.json").is_file():
                        self.milestone("template_ready")
                    sources = proj / "sources"
                    if "research_ready" not in self.once and (any(sources.glob("*.facts.json")) or any(sources.glob("*research*.md"))):
                        self.milestone("research_ready")
                    if "outline_ready" not in self.once:
                        candidates = list(proj.glob("*.md")) + list(sources.glob("*.md"))
                        if any(any(k in p.stem.lower() for k in ("outline", "提纲", "大纲")) for p in candidates):
                            self.milestone("outline_ready")
                versions = {} if revising else runtime._slide_snapshot(proj)
                n = len(versions)
                measured = self.timing.snapshot(time.monotonic())
                if versions != self.seen:
                    if not redo and n and n != len(self.seen):
                        self.record("slide_ready", pages=n)
                    self.seen = versions
                    extra.update(pages=list(versions), previewVersions=versions)
                if repairing:
                    self.stage("正在修正当前成稿", "running", extra=extra)
                elif redo:
                    page_num = (redo.get("page") or 0) + 1
                    last_action = next((entry["code"] for entry in reversed(self.activity_snapshot())
                                        if entry["code"] in {"image_gen", "image_search", "designing", "checking",
                                                             "visual_review", "image_review", "exporting"}), None)
                    if last_action in {"visual_review", "image_review"}:
                        self.stage(f"正在巡检第 {page_num} 页重绘效果", "exporting", 0.84, extra)
                    elif last_action in {"checking", "exporting"}:
                        label = f"正在检查第 {page_num} 页版式" if last_action == "checking" else "正在重新封装 PPTX"
                        self.stage(label, "exporting", 0.92, extra)
                    elif last_action in {"image_gen", "image_search"}:
                        self.stage(f"正在为第 {page_num} 页生成主题配图", "running", 0.36, extra)
                    elif last_action == "designing":
                        self.stage(f"正在重绘第 {page_num} 页", "running", 0.62, extra)
                    else:
                        self.stage(f"正在定向重做第 {page_num} 页", "running", 0.24, extra)
                elif n or (proj and revising):
                    if "exported" not in self.once and proj and any((proj / "exports").glob("*.pptx")):
                        self.milestone("exported")
                    last_action = next((entry["code"] for entry in reversed(self.activity_snapshot())
                                        if entry["code"] in {"slide_ready", "designing", "checking", "visual_review",
                                                             "image_review", "narration", "exporting"}), None)
                    effective_target = target or self.planned_pages
                    if effective_target:
                        progress = round(min(0.94, 0.1 + 0.85 * n / effective_target), 3)
                        label = f"已生成 {n}/{effective_target} 页"
                    else:
                        progress = round(min(0.82, 0.14 + 0.68 * (1 - math.exp(-n / 6))), 3)
                        label = f"已生成 {n} 页"
                    partial = bool(effective_target and n < effective_target and not revising)
                    if measured.get("waitingForDelegate"):
                        self.stage("正在等待协作结果", "running", 0.94 if effective_target and n >= effective_target else None, extra)
                    elif partial and last_action in {"checking", "visual_review", "image_review", "narration", "exporting"}:
                        self.stage(f"{runtime.PREPARATION_ACTIONS[last_action]} · {label}", "running", progress, extra)
                    elif last_action == "narration":
                        self.stage("正在合成逐页旁白", "exporting", 0.97, extra)
                    elif last_action in {"visual_review", "image_review"}:
                        self.stage("正在巡检页面", "exporting", 0.96, extra)
                    elif "exported" in self.once:
                        self.stage("已生成 PPTX，正在收尾", "exporting", 0.98, extra)
                    elif last_action in {"checking", "exporting"}:
                        label = "正在检查页面" if last_action == "checking" else "正在导出 PPTX"
                        self.stage(label, "exporting", 0.95, extra)
                    elif revising:
                        self.stage("正在修改已确认的内容", "running", extra=extra)
                    else:
                        self.stage(label, "running", progress, extra)
                else:
                    ready = bool(self.once.intersection({"research_ready", "sources_ready", "template_ready", "outline_ready"}))
                    self.stage(runtime._preparation_label(self.activity_snapshot(), measured), "preparing", 0.07 if ready else 0.02, extra)
            except Exception:
                logging.debug("progress watcher tick failed", exc_info=True)
            self.wake.wait(1.25)
            self.wake.clear()
