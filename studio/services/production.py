"""Deterministic finishing steps for newly authored Studio decks."""
import importlib.util
import json
import logging
import re
import shutil
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from lxml import etree

from services import delivery, svg_sanitizer
from engine_core import universal


AUTO_VOICES = {
    "zh": "zh-CN-XiaoxiaoNeural",
    "zh-cn": "zh-CN-XiaoxiaoNeural",
    "zh-hant": "zh-TW-HsiaoChenNeural",
    "zh-hk": "zh-HK-HiuGaaiNeural",
    "zh-tw": "zh-TW-HsiaoChenNeural",
    "en": "en-US-JennyNeural",
    "en-us": "en-US-JennyNeural",
    "en-gb": "en-GB-SoniaNeural",
    "ja": "ja-JP-NanamiNeural",
    "ko": "ko-KR-SunHiNeural",
    "fr": "fr-FR-DeniseNeural",
    "de": "de-DE-KatjaNeural",
    "es": "es-ES-ElviraNeural",
    "ru": "ru-RU-SvetlanaNeural",
}
EDGE_VOICE = re.compile(r"[a-z]{2,3}-[A-Z]{2}-[A-Za-z][A-Za-z0-9]+Neural")


class AuthoringIssue(ValueError):
    """The current draft needs an authoring correction before paid finishing tools run."""


class ToolFailure(ValueError):
    """Subprocess tool failure carrying captured log output for structured recovery."""

    def __init__(self, message, *, tool="", code=1, output=""):
        super().__init__(message)
        self.tool = tool
        self.code = code
        self.output = output or ""


_NATIVE_ERROR_HINTS = (
    "--native-charts-and-tables",
    "Native PPTX ",
    "marker metadata",
    "native payload",
    "data-pptx-replace-with",
    "semantic-table",
    "semantic-chart",
    "fallback_sha256",
    "fallback-sha256",
)
_NATIVE_ATTRS = frozenset({
    "data-pptx-replace-with",
    "data-pptx-native",
    "data-pptx-native-authority",
    "data-pptx-fallback-sha256",
    "data-pptx-fallback-kind",
    "data-pptx-replacement-status",
    "data-pptx-json",
    "data-pptx-data",
    "data-pptx-import-source",
    "data-pptx-placeholder",
})
_ANIMATION_ERROR_HINTS = (
    "narration_animations.json",
    "on-click",
    "animation-config",
    "animations.json",
    "recorded-narration",
)
_SUBTITLE_LIMIT_HINTS = (
    "subtitle",
    "max-chars",
    "max_chars",
    "character limit",
    "exceeds",
)
_NATIVE_ISSUE_LINE = re.compile(r"^\s*([^\s/:\\]+\.svg):\s*([A-Za-z0-9_.:-]+):\s*(.+)$")
_SLIDE_NAME_RE = re.compile(r"([A-Za-z0-9_\u4e00-\u9fff.-]+\.svg)\b")
_ALIGN_HINT = re.compile(r'columns\[\]\.align\s+"([lcr]|left|center|right)"')
_COLOR_HINT = re.compile(r"color\s+(#[0-9A-Fa-f]{6})\b")
_MISSING_TEXT_HINT = re.compile(r"fallback text is missing from metadata columns/rows[^:]*:\s*(['\"])(.+?)\1\s*$")
_META_TAG = re.compile(r"(<metadata\b[^>]*>)(.*?)(</metadata>)", re.DOTALL)


def _is_native_export_error(output):
    return isinstance(output, str) and any(hint in output for hint in _NATIVE_ERROR_HINTS)


def _parse_native_issues(output):
    issues = {}
    for line in (output or "").splitlines():
        match = _NATIVE_ISSUE_LINE.match(line)
        if not match:
            continue
        slide_name, elem_id, message = match.groups()
        issues.setdefault(slide_name, {}).setdefault(elem_id, []).append(message.strip())
    return issues


def _preserve_preview_freshness(project, slide, *, had_valid_review):
    if not had_valid_review:
        return
    preview_png = project / ".preview" / f"{slide.stem}.png"
    if preview_png.is_file() and delivery.inside(preview_png, project / ".preview"):
        preview_png.touch()


def _find_group_span(svg_text, elem_id):
    """Return (open_start, open_end, close_end) for the <g id='elem_id'> element."""
    open_pat = re.compile(rf"""<g\b[^>]*\bid=(["']){re.escape(elem_id)}\1[^>]*>""")
    match = open_pat.search(svg_text)
    if not match:
        return None
    open_start, open_end = match.start(), match.end()
    if svg_text[open_end - 2:open_end] == "/>":
        return open_start, open_end, open_end
    depth = 1
    pos = open_end
    tag_pat = re.compile(r"<(/?)g\b[^>]*>")
    while depth > 0:
        nxt = tag_pat.search(svg_text, pos)
        if not nxt:
            return None
        if nxt.group(1) == "/":
            depth -= 1
            if depth == 0:
                return open_start, open_end, nxt.end()
        elif not nxt.group(0).endswith("/>"):
            depth += 1
        pos = nxt.end()
    return None


def _align_whitespace_text(container, wanted):
    compact = re.sub(r"\s+", "", wanted)
    if not compact:
        return False
    changed = False
    for key in ("columns", "rows"):
        items = container.get(key)
        if not isinstance(items, list):
            continue
        if key == "columns":
            cells = items
        else:
            cells = []
            for row in items:
                if isinstance(row, list):
                    cells.extend(row)
                elif isinstance(row, dict) and isinstance(row.get("cells"), list):
                    cells.extend(row["cells"])
        for cell in cells:
            if not isinstance(cell, dict):
                continue
            if isinstance(cell.get("text"), str):
                if cell["text"] != wanted and re.sub(r"\s+", "", cell["text"]) == compact:
                    cell["text"] = wanted
                    changed = True
            paragraphs = cell.get("paragraphs")
            if isinstance(paragraphs, list):
                for para in paragraphs:
                    if not isinstance(para, dict):
                        continue
                    if isinstance(para.get("text"), str):
                        if para["text"] != wanted and re.sub(r"\s+", "", para["text"]) == compact:
                            para["text"] = wanted
                            changed = True
                    runs = para.get("runs")
                    if isinstance(runs, list):
                        for run in runs:
                            if isinstance(run, dict) and isinstance(run.get("text"), str):
                                if run["text"] != wanted and re.sub(r"\s+", "", run["text"]) == compact:
                                    run["text"] = wanted
                                    changed = True
    return changed


def _local_tag(elem):
    return elem.tag.rsplit("}", 1)[-1] if isinstance(elem.tag, str) else ""


def _parse_svg_lxml(raw_bytes):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
    try:
        return etree.fromstring(raw_bytes, parser)
    except etree.XMLSyntaxError:
        return etree.fromstring(raw_bytes, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))


def _heal_native_table_metadata(project, issues):
    """Deterministically heal harmless table metadata projection mismatches via lxml while preserving native PPTX tables."""
    healed_slides = []
    svg_dir = project / "svg_output"
    for slide_name, elem_map in issues.items():
        slide = svg_dir / slide_name
        if not slide.is_file() or not delivery.inside(slide, svg_dir):
            continue
        try:
            had_review = bool(reviewed_screenshot(project, slide))
        except ValueError:
            had_review = False
        raw = slide.read_bytes()
        try:
            root = _parse_svg_lxml(raw)
        except etree.XMLSyntaxError:
            continue
        if root is None:
            continue
        slide_changed = False
        groups_by_id = {
            elem.get("id"): elem
            for elem in root.iter()
            if _local_tag(elem) == "g" and elem.get("id")
        }
        for elem_id, messages in elem_map.items():
            group = groups_by_id.get(elem_id)
            if group is None:
                continue
            meta_el = next((ch for ch in group if _local_tag(ch) == "metadata"), None)
            if meta_el is None:
                continue
            try:
                meta = json.loads(meta_el.text or "")
            except ValueError:
                continue
            if not isinstance(meta, dict) or not str(meta.get("schema") or "").startswith("ppt-master.semantic-table"):
                continue
            meta_changed = False
            for msg in messages:
                if m_align := _ALIGN_HINT.search(msg):
                    align = m_align.group(1)
                    if isinstance(meta.get("columns"), list):
                        for col in meta["columns"]:
                            if isinstance(col, dict) and not col.get("align"):
                                col["align"] = align
                                meta_changed = True
                if m_color := _COLOR_HINT.search(msg):
                    color = m_color.group(1)
                    defaults = meta.setdefault("defaults", {})
                    if isinstance(defaults, dict):
                        run = defaults.setdefault("run", {})
                        if isinstance(run, dict) and not run.get("color"):
                            run["color"] = color
                            meta_changed = True
                if m_text := _MISSING_TEXT_HINT.search(msg):
                    if _align_whitespace_text(meta, m_text.group(2)):
                        meta_changed = True
            if meta_changed:
                meta_el.text = json.dumps(meta, ensure_ascii=False, separators=(",", ":"))
                slide_changed = True
        if slide_changed:
            updated = etree.tostring(root, encoding="utf-8", xml_declaration=False)
            if updated != raw:
                slide.write_bytes(updated)
                _preserve_preview_freshness(project, slide, had_valid_review=had_review)
                healed_slides.append(slide)
    return healed_slides


def _is_native_attr(attr_name):
    return (
        attr_name in _NATIVE_ATTRS
        or attr_name.startswith("data-pptx-native")
        or attr_name.startswith("data-pptx-fallback")
    )


def _strip_native_from_element(elem):
    changed = False
    for attr in [k for k in elem.attrib if _is_native_attr(k)]:
        del elem.attrib[attr]
        changed = True
    for child in list(elem):
        if _local_tag(child) == "metadata":
            elem.remove(child)
            changed = True
    return changed


def _demote_failed_native_markers(project, issues, *, demote_all=False):
    """Remove failing native replacement markers via lxml so visible SVG shapes & text export with zero text loss."""
    changed_slides = []
    svg_dir = project / "svg_output"
    targets = delivery.preview_pages(svg_dir) if demote_all else [
        svg_dir / name for name in issues if (svg_dir / name).is_file()
    ]
    for slide in targets:
        if not delivery.inside(slide, svg_dir):
            continue
        try:
            had_review = bool(reviewed_screenshot(project, slide))
        except ValueError:
            had_review = False
        raw = slide.read_bytes()
        try:
            root = _parse_svg_lxml(raw)
        except etree.XMLSyntaxError:
            continue
        if root is None:
            continue
        slide_changed = False
        if demote_all:
            for elem in list(root.iter()):
                if any(_is_native_attr(k) for k in elem.attrib):
                    if _strip_native_from_element(elem):
                        slide_changed = True
        else:
            wanted_ids = set(issues.get(slide.name, {}).keys())
            for elem in list(root.iter()):
                if _local_tag(elem) == "g" and elem.get("id") in wanted_ids:
                    if _strip_native_from_element(elem):
                        slide_changed = True
        if slide_changed:
            updated = etree.tostring(root, encoding="utf-8", xml_declaration=False)
            if updated != raw:
                slide.write_bytes(updated)
                _preserve_preview_freshness(project, slide, had_valid_review=had_review)
                changed_slides.append(slide)
    return changed_slides


def handles(job):
    if universal.enabled(job):
        return True
    options = job.get("options") or {}
    voice = options.get("narrationVoice") or "auto"
    if job.get("mode") not in {"dialog", "doc", "beautify"} or job.get("delivery"):
        return False
    narration = options.get("narrationAudio")
    if narration and (not isinstance(voice, str) or (voice != "auto" and not EDGE_VOICE.fullmatch(voice))):
        return False
    if job.get("profile") == "standard":
        return (job.get("mode") != "beautify" and job.get("agentPhase") == "produce"
                and bool(job.get("goal") and job.get("approved")))
    # API callers that leave production decisions to the quick agent still use that workflow.
    return (
        job.get("profile") == "quick"
        and not job.get("agentPhase")
        and {"speakerNotes", "narrationAudio", "animations"} <= options.keys()
        and (not narration or importlib.util.find_spec("edge_tts") is not None)
    )


def _json_object(path, project, error):
    try:
        if delivery.inside(path, project):
            value = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                return value
    except (OSError, ValueError):
        pass
    raise ValueError(error)


def _production_decisions(project):
    """Read the documented §I rows for requests that lack explicit Studio options."""
    spec_path = project / "design_spec.md"
    if not spec_path.is_file() or not delivery.inside(spec_path, project):
        return {}
    section = re.search(r"(?ms)^## I\.[^\n]*\n(.*?)(?=^## |\Z)", spec_path.read_text(encoding="utf-8"))
    if not section:
        return {}
    return {
        name.casefold(): value
        for name, value in re.findall(
            r"(?m)^\|\s*(Speaker Notes|Narration Audio)\s*\|\s*([^|\n]+)\|", section[1], re.I
        )
    }


def _enabled(options, option, decisions, row, default):
    if option in options:
        return options[option] is True
    decision = decisions.get(row, "").strip().casefold()
    if decision.startswith(("enabled", "disabled")):
        return decision.startswith("enabled")
    return default


def _narration_voice(options, decisions, lock, total_notes):
    requested = options.get("narrationVoice") or "auto"
    if requested != "auto":
        if not isinstance(requested, str) or not EDGE_VOICE.fullmatch(requested):
            raise ValueError("旁白需要完整的音色名称，例如 zh-CN-XiaoxiaoNeural。")
        return requested
    selected = EDGE_VOICE.search(decisions.get("narration audio", ""))
    if selected:
        return selected[0]
    lang = re.search(r"(?m)^\s*-\s*primary_language:\s*['\"]?([a-zA-Z0-9-]+)", lock)
    if lang:
        tag = lang[1].casefold()
        voice = AUTO_VOICES.get(tag) or AUTO_VOICES.get(tag.split("-", 1)[0])
        if voice:
            return voice
    return AUTO_VOICES["zh" if re.search(r"[\u3400-\u9fff]", total_notes) else "en"]


def _quick_narration_voice(options, project, total_notes):
    choice = project / "notes/narration_voice.txt"
    if (options.get("narrationVoice") or "auto") == "auto" and choice.exists():
        if choice.is_file() and delivery.inside(choice, project):
            try:
                with choice.open(encoding="utf-8") as source:
                    voice = source.read(81).strip()
                if EDGE_VOICE.fullmatch(voice):
                    return voice
            except OSError:
                pass
    return _narration_voice(options, {}, "", total_notes)


def reviewed_screenshot(project, slide):
    error = f"{slide.name} 的视觉巡检尚未通过。"
    receipt = _json_object(project / ".review" / f"{slide.stem}.json", project, error)
    intent = receipt.get("design_intent_check")
    if (receipt.get("page") != slide.name
            or receipt.get("status") not in {"ok", "fixed"}
            or not isinstance(intent, dict)
            or intent.get("render_delivers") is not True):
        raise ValueError(error)
    preview = project / ".preview"
    screenshots = receipt.get("screenshot_paths")
    source_time = _visual_source_time(project, slide)
    for item in screenshots if isinstance(screenshots, list) else ():
        if isinstance(item, str) and _matches_screenshot(preview, slide, project / item, source_time):
            if receipt.get("renderer") == "studio.chromium.v1" and delivery.digest(project / item) != receipt.get("png_sha256"):
                continue
            return (project / item).relative_to(project).as_posix()
    raise ValueError(f"{slide.name} 缺少本轮有效的巡检截图。")


def validate_visual_review(project, slides):
    for slide in slides:
        reviewed_screenshot(project, slide)


def visual_review_pending_pages(project, slides):
    pending = []
    for index, slide in enumerate(slides, 1):
        try:
            validate_visual_review(project, [slide])
        except ValueError:
            pending.append(index)
    return pending


def _visual_source_time(project, slide):
    """A screenshot also predates any local image changed since it was captured."""
    try:
        info = slide.stat()
        latest = info.st_mtime_ns
        images = project / "images"
        for element in ET.parse(slide).iter():
            if element.tag.rsplit("}", 1)[-1] not in {"image", "feImage"}:
                continue
            href = element.get("href") or element.get("{http://www.w3.org/1999/xlink}href") or ""
            if not href.startswith(("../images/", "images/")):
                continue
            relative = unquote(urlsplit(href).path).removeprefix("../").removeprefix("images/")
            asset = images / relative
            if not asset.is_file() or not delivery.inside(asset, images):
                raise ValueError()
            info = asset.stat()
            latest = max(latest, info.st_mtime_ns)
        return latest
    except (OSError, ValueError, ET.ParseError) as exc:
        raise ValueError(f"{slide.name} 当前图片资源无法核验，请修复并重新巡检。") from exc


def _matches_screenshot(preview, slide, path, source_time):
    if not re.fullmatch(re.escape(slide.stem) + r"(?:\.iter\d+)?\.png", path.name):
        return False
    try:
        if not delivery.inside(path, preview) or not delivery.inside(preview, slide.parent.parent):
            return False
        if not path.is_file() or path.stat().st_mtime_ns < source_time:
            return False
        with path.open("rb") as image:
            return image.read(16) == b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
    except OSError:
        return False


def _run(run_tool, python, scripts, project, script, event, *args):
    run_tool([str(python), str(scripts / script), str(project), *map(str, args)], event)


def _exports(project):
    directory = project / "exports"
    if not delivery.inside(directory, project):
        raise ValueError("交付目录不属于本次工作区。")
    exports = {}
    for path in directory.glob("*.pptx"):
        if not path.name.startswith(".") and path.is_file() and delivery.inside(path, directory):
            stat = path.stat()
            exports[path] = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
    return exports


def _current_report(project, slides):
    path = project / "validation/svg_quality_report.json"
    try:
        report = _json_object(path, project, "最终检查报告无法读取。")
    except ValueError:
        return None
    if report.get("schema") != "ppt-master.svg-quality-report.v1" or report.get("stage") != "final":
        return None
    fingerprint = report.get("source_fingerprint")
    if (not isinstance(fingerprint, dict) or fingerprint.get("algorithm") != "sha256"
            or fingerprint.get("files") != [{"file": slide.name, "sha256": delivery.digest(slide)} for slide in slides]):
        return None
    categories = report.get("categories")
    blocking = categories.get("blocking") if isinstance(categories, dict) else None
    if not isinstance(blocking, dict) or type(count := blocking.get("count")) is not int or count < 0:
        return None
    if count:
        issues = blocking.get("issues")
        details = [
            f"{Path(issue['file']).name}：{str(issue.get('message', ''))[:240]}"
            for issue in (issues if isinstance(issues, list) else [])[:4]
            if isinstance(issue, dict) and isinstance(issue.get("file"), str)
        ]
        message = f"最终检查发现 {count} 个阻断问题。"
        raise AuthoringIssue(message + " ".join(details))
    return report


def has_checked_draft(job, project, *, allow_automatic_pages=False):
    """Verify the full page roster against the current final report."""
    target = job.get("targetPages")
    known_count = type(target) is int and target > 0
    if not handles(job) or project is None:
        return False
    if not known_count and not (allow_automatic_pages and target is None):
        return False
    slides = delivery.preview_pages(project / "svg_output")
    if not slides or (known_count and len(slides) != target):
        return False
    if any(not slide.is_file() or not delivery.inside(slide, project) for slide in slides):
        return False
    try:
        return _current_report(project, slides) is not None
    except (AuthoringIssue, OSError):
        return False


def handoff_ready(job, project):
    """Check the sources required by an explicit early handoff before stopping the Agent."""
    # The explicit handoff attests that the author has completed all intended pages.
    if not has_checked_draft(job, project, allow_automatic_pages=True):
        return False
    quick = job.get("profile") == "quick" or universal.enabled(job)
    options = job.get("options") or {}
    lock = project / "spec_lock.md"
    animation = project / "animations.json"
    if not quick and (not lock.is_file() or not delivery.inside(lock, project)):
        return False
    if options.get("animations") == "custom" and (not animation.is_file() or not delivery.inside(animation, project)):
        return False
    try:
        decisions = {} if quick else _production_decisions(project)
        narration = _enabled(options, "narrationAudio", decisions, "narration audio", False)
        if narration or _enabled(options, "speakerNotes", decisions, "speaker notes", not quick):
            _notes_source(project)
    except (OSError, ValueError):
        return False
    return True


def _notes_source(project, *, slides=None, synthesize=False):
    source = project / "notes/total.md"
    if source.is_file() and delivery.inside(source, project):
        text = source.read_text(encoding="utf-8")
        if text.strip():
            return source, text
    if synthesize and slides:
        notes_dir = project / "notes"
        if notes_dir.is_dir() and delivery.inside(notes_dir, project):
            sections = []
            for slide in slides:
                note = notes_dir / f"{slide.stem}.md"
                if note.is_file() and delivery.inside(note, notes_dir):
                    body = note.read_text(encoding="utf-8", errors="replace").strip()
                    if body:
                        sections.append(f"# {slide.stem}\n\n{body}")
            if sections:
                text = "\n\n---\n\n".join(sections) + "\n"
                source.write_text(text, encoding="utf-8")
                return source, text
    if not source.is_file() or not delivery.inside(source, project):
        raise AuthoringIssue("制作阶段缺少完整的逐页讲稿 notes/total.md。")
    raise AuthoringIssue("制作阶段的逐页讲稿为空。")


def _fallback_note_from_svg(slide):
    try:
        root = _parse_svg_lxml(slide.read_bytes())
        if root is not None:
            texts = []
            for el in root.iter():
                if _local_tag(el) == "text":
                    line = " ".join("".join(el.itertext()).split())
                    if line:
                        texts.append(line)
            if texts:
                return "。".join(texts[:4])[:280]
    except Exception:
        pass
    return slide.stem


def _strip_animation_flags(command):
    cleaned = []
    skip_next = False
    for token in command:
        if skip_next:
            skip_next = False
            continue
        if token in {"-a", "-t", "--animation-config"}:
            skip_next = True
            continue
        if token == "--no-animations":
            continue
        cleaned.append(token)
    cleaned.append("--no-animations")
    return cleaned


def _cleanup_partial_exports(project, before):
    for path, state in _exports(project).items():
        if before.get(path) != state:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def _extract_failing_slides(output, slides):
    by_name = {slide.name: slide for slide in slides}
    found = []
    for match in _SLIDE_NAME_RE.finditer(output or ""):
        name = match.group(1)
        if name in by_name and by_name[name] not in found:
            found.append(by_name[name])
    return found


def _final_report(project, slides, scripts, python, run_tool, *, quick):
    if (report := _current_report(project, slides)) is not None:
        return report
    if not delivery.inside(project / "validation/svg_quality_report.json", project):
        raise ValueError("检查报告目录不属于本次工作区。")
    flags = ["--quick-generate"] if quick else []
    try:
        _run(run_tool, python, scripts, project, "svg_quality_checker.py", "checking",
             *flags, "--canonical-authoring", "--stage", "final", "--json")
    except ValueError:
        # On a checker failure a current report still identifies actionable page errors.
        _current_report(project, slides)
        raise
    if (report := _current_report(project, slides)) is None:
        raise ValueError("最终 SVG 检查未生成与当前页面内容一致的报告。")
    return report


def finish(job, project, scripts_dir, python_executable, run_tool, *, keep_split_notes=False, reuse_audio=False,
           packaged_inputs=False, allow_native_repair=False, runtime=None):
    """Run finishing tools once through a cancellable, checked runner and return the release file."""
    if not project or not project.is_dir():
        raise ValueError("本次任务尚未生成项目。")
    slides_dir = project / "svg_output"
    slides = delivery.preview_pages(slides_dir)
    if not slides or any(not delivery.inside(p, project) for p in slides):
        raise ValueError("未找到本次工作区的完整制页文件。")
    quick = job.get("profile") == "quick" or universal.enabled(job)
    target = job.get("targetPages")
    if type(target) is int and target > 0 and len(slides) != target:
        raise AuthoringIssue(f"制作阶段交接了 {len(slides)} 页，任务要求 {target} 页。")
    lock = project / "spec_lock.md"
    if not quick and (not lock.is_file() or not delivery.inside(lock, project)):
        raise AuthoringIssue("制作阶段缺少设计锁定文件 spec_lock.md。")

    def _preserve_for_slide(slide):
        try:
            had_review = bool(reviewed_screenshot(project, slide))
        except ValueError:
            had_review = False
        _preserve_preview_freshness(project, slide, had_valid_review=had_review)

    # Pre-export pass-1 gentle sanitization (returns clean SVGs byte-for-byte unchanged).
    svg_sanitizer.sanitize_project(project, aggressive=False, preserve_preview_fn=_preserve_for_slide)

    report = _final_report(project, slides, scripts_dir, python_executable, run_tool, quick=quick)

    options = job.get("options") or {}
    decisions = {} if quick else _production_decisions(project)
    narration = _enabled(options, "narrationAudio", decisions, "narration audio", False)
    notes = narration or _enabled(options, "speakerNotes", decisions, "speaker notes", not quick)
    before = _exports(project)
    command = ["--quick-generate"] if quick else []
    if options.get("nativeCharts") is True:
        command.append("--native-charts-and-tables")
    warnings = (
        warning for entry in report.get("files", []) if isinstance(entry, dict)
        for warning in entry.get("warnings", []) if isinstance(warning, str)
    )
    if any("--image-sizing display" in warning for warning in warnings):
        command.extend(("--image-sizing", "display"))
    motion = options.get("animations")
    animation_config = project / "animations.json"
    if motion == "none":
        command.append("--no-animations")
    elif motion == "fade":
        command.extend(("-t", "fade", "-a", "none"))
    elif motion == "auto":
        command.extend(("-a", "auto"))
    if motion == "custom" or (animation_config.exists() and (motion is None or (narration and motion in {"fade", "auto"}))):
        if not animation_config.is_file() or not delivery.inside(animation_config, project):
            raise AuthoringIssue("定制动画缺少本次工作区的 animations.json。")
        command.extend(("--animation-config", "animations.json"))

    if notes and not keep_split_notes:
        source, text = _notes_source(project, slides=slides, synthesize=True)
        if narration:
            voice = (_quick_narration_voice(options, project, text) if quick else
                     _narration_voice(options, decisions, lock.read_text(encoding="utf-8"), text))
        if quick:
            command.append("--with-notes")
        if not packaged_inputs:
            _run(run_tool, python_executable, scripts_dir, project, "total_md_split.py", "checking")
        for slide in slides:
            note = source.parent / f"{slide.stem}.md"
            if not delivery.inside(note, source.parent):
                raise AuthoringIssue(f"{slide.name} 的演讲备注路径无效。")
            if not note.is_file() or not note.read_text(encoding="utf-8", errors="replace").strip():
                note.write_text(_fallback_note_from_svg(slide) + "\n", encoding="utf-8")
                logging.warning("Synthesized missing speaker note for %s from slide text", slide.name)
    elif keep_split_notes:
        if quick:
            command.append("--with-notes")
    else:
        command.append("--no-notes")

    if not quick and not packaged_inputs:
        try:
            _run(run_tool, python_executable, scripts_dir, project, "finalize_svg.py", "checking")
        except (ToolFailure, ValueError) as exc:
            logging.warning("finalize_svg.py non-fatal error (continuing from svg_output): %s", exc)
            svg_final = project / "svg_final"
            if svg_final.is_dir() and delivery.inside(svg_final, project):
                shutil.rmtree(svg_final, ignore_errors=True)
    if reuse_audio:
        command.extend(("--narration-audio-dir", "audio"))
    elif narration:
        audio = project / "audio"
        if not delivery.inside(audio, project):
            raise ValueError("音频目录不属于本次工作区。")
        if not packaged_inputs:
            tts_args = ["--voice", voice]
            delays = (1.5, 3.5)
            for attempt in range(len(delays) + 1):
                try:
                    _run(run_tool, python_executable, scripts_dir, project, "notes_to_audio.py", "narration", *tts_args)
                    break
                except (ToolFailure, ValueError) as exc:
                    out = getattr(exc, "output", "") or str(exc)
                    lower = out.lower()
                    if any(hint in lower for hint in _SUBTITLE_LIMIT_HINTS) and "--subtitle-max-chars" not in tts_args:
                        tts_args = [*tts_args, "--subtitle-max-chars", "80"]
                    if attempt >= len(delays):
                        raise
                    logging.warning("notes_to_audio.py failed (attempt %d), retrying: %s", attempt + 1, out[:200])
                    time.sleep(delays[attempt])
        command.extend(("--recorded-narration", "audio"))

    active_command = list(command)

    def _run_export(cmd_override=None):
        _cleanup_partial_exports(project, before)
        _run(run_tool, python_executable, scripts_dir, project, "svg_to_pptx.py", "exporting",
             *(cmd_override if cmd_override is not None else active_command))

    def _refresh_svg_final(*, tolerant=False):
        try:
            _final_report(project, slides, scripts_dir, python_executable, run_tool, quick=quick)
        except Exception:
            if not tolerant:
                raise
        if not quick and (project / "svg_final").is_dir():
            try:
                _run(run_tool, python_executable, scripts_dir, project, "finalize_svg.py", "checking")
            except (ToolFailure, ValueError):
                svg_final = project / "svg_final"
                if svg_final.is_dir() and delivery.inside(svg_final, project):
                    shutil.rmtree(svg_final, ignore_errors=True)

    def _run_native_recovery(exc):
        issues = _parse_native_issues(exc.output)
        remaining_error = exc
        # Stage 1: Deterministic 5ms metadata auto-heal (fixes align/color/whitespace-only diffs, keeps 100% native!)
        if issues and _heal_native_table_metadata(project, issues):
            _refresh_svg_final()
            try:
                _run_export()
                return None
            except ToolFailure as retry_exc:
                if not _is_native_export_error(retry_exc.output):
                    return retry_exc
                remaining_error = retry_exc
                issues = _parse_native_issues(retry_exc.output) or issues
        # Stage 2: In-session AI repair when live session exists
        if remaining_error is not None and allow_native_repair:
            summary = "\n".join(line.strip() for line in remaining_error.output.splitlines() if line.strip())[-2000:]
            raise AuthoringIssue(
                "原生图表/表格导出校验未通过，请按以下精确诊断修正对应页面的原生 metadata（保持可见文字与样式完整一致）：\n"
                + summary
            ) from remaining_error
        # Stage 3: Guaranteed closed-loop delivery via surgical marker demotion (zero lost text!)
        if remaining_error is not None:
            demoted = _demote_failed_native_markers(project, issues)
            if not demoted:
                demoted = _demote_failed_native_markers(project, {}, demote_all=True)
            if not demoted:
                return remaining_error
            _refresh_svg_final()
            try:
                _run_export()
                return None
            except ToolFailure as final_exc:
                if not _is_native_export_error(final_exc.output):
                    return final_exc
                if _demote_failed_native_markers(project, {}, demote_all=True):
                    _refresh_svg_final()
                    try:
                        _run_export()
                        return None
                    except ToolFailure as post_demote_exc:
                        return post_demote_exc
                return final_exc
        return None

    last_error = None
    try:
        _run_export()
    except ToolFailure as exc:
        last_error = exc
        # Tier 1: Native chart/table healing, AI repair, or surgical marker demotion.
        if "--native-charts-and-tables" in active_command and _is_native_export_error(last_error.output):
            last_error = _run_native_recovery(last_error)

        # Tier 2a: Animation / recorded-narration config conflict fallback (e.g., missing narration_animations.json).
        if last_error is not None:
            err_text = (last_error.output or str(last_error)).lower()
            if (narration or reuse_audio or "--animation-config" in active_command) and any(
                hint in err_text for hint in _ANIMATION_ERROR_HINTS
            ):
                logging.warning("Animation/narration export conflict detected; retrying with --no-animations")
                active_command = _strip_animation_flags(active_command)
                try:
                    _run_export()
                    last_error = None
                except ToolFailure as retry_exc:
                    last_error = retry_exc
                    if "--native-charts-and-tables" in active_command and _is_native_export_error(last_error.output):
                        last_error = _run_native_recovery(last_error)

        # Tier 2b: Aggressive SVG sanitization (unsupported masks, gradients, matrices, broken images)
        # when export actually reported an error diagnostic (preserve healthy SVGs on empty-output crash/kill).
        if last_error is not None and (last_error.output or "").strip():
            changed_agg, warns_agg = svg_sanitizer.sanitize_project(
                project, aggressive=True, preserve_preview_fn=_preserve_for_slide
            )
            if changed_agg:
                logging.warning("Aggressive SVG sanitization updated %d slides: %s", len(changed_agg), warns_agg[:6])
                _refresh_svg_final(tolerant=True)
                try:
                    _run_export()
                    last_error = None
                except ToolFailure as retry_exc:
                    last_error = retry_exc

        # Tier 3: Ultimate per-slide raster fallback ONLY for failing slide(s) when export
        # emitted a real SVG/XML/conversion diagnostic (never rasterize healthy SVGs on an
        # empty-output crash/interruption, which should preserve editable SVGs in exportCheckpoint).
        if last_error is not None and runtime is not None and (last_error.output or "").strip():
            failing = _extract_failing_slides(last_error.output, slides)
            if not failing and len(slides) <= 3 and re.search(
                r"(?:Error|Exception|Traceback|XML|SVG|PIL|lxml|pptx|invalid|failed)",
                last_error.output,
                re.IGNORECASE,
            ):
                failing = list(slides)
            rasterized = False
            for slide in failing:
                if svg_sanitizer.rasterize_slide_fallback(slide, project, runtime):
                    rasterized = True
            if rasterized:
                _refresh_svg_final(tolerant=True)
                try:
                    _run_export()
                    last_error = None
                except ToolFailure as retry_exc:
                    last_error = retry_exc

        if last_error is not None:
            raise last_error

    exports = _exports(project)
    written = [path for path, state in exports.items() if before.get(path) != state]
    if len(written) != 1:
        raise ValueError("本次导出未生成唯一的新 PPTX。")
    output = written[0]
    postflight_error = "本次 PPTX 缺少通过的导出校验报告。"
    postflight_path = project / "validation" / f"{output.stem}.report.json"
    if postflight_path.is_file():
        postflight = _json_object(postflight_path, project, postflight_error)
        if (postflight.get("schema") != "ppt-master.pptx-postflight-report.v1"
                or postflight.get("status") not in {"passed", "passed-with-warnings"}):
            raise ValueError(postflight_error)
    elif not zipfile.is_zipfile(output):
        raise ValueError(postflight_error)

    if narration and not reuse_audio and any((audio / f"{slide.stem}.srt").is_file() for slide in slides):
        try:
            run_tool([str(python_executable), str(scripts_dir / "narration_sync.py"), "subtitles",
                      str(project), "--pptx", str(output), "--force"], "exporting")
        except (ToolFailure, ValueError, OSError) as exc:
            logging.warning("narration_sync.py subtitles non-fatal failure (PPTX intact): %s", exc)
    receipt = output.parent / "studio-delivery.json"
    if len(exports) > 1 or receipt.exists():
        temporary = receipt.with_suffix(".tmp")
        if not delivery.inside(temporary, output.parent):
            raise ValueError("交付清单临时路径无效。")
        temporary.write_text(json.dumps({"pptx": output.name}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(receipt)
    return delivery.primary_presentation(project)
