"""校验本轮工作区、注册索引和可发布的交付。"""
import hashlib
import json
import math
import os
import posixpath
import re
import shutil
import stat
import zipfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from zlib import error as CompressionError
from urllib.parse import unquote
from xml.etree import ElementTree as ET


_OS_JUNK_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})


def _is_os_junk(name):
    return name in _OS_JUNK_FILES or name.startswith("._")


def inside(path, root):
    """Check that path stays within root without traversing symlinks inside root.

    Allows symlinked ancestor prefixes above root (such as macOS /tmp -> /private/tmp
    or /var -> /private/var) while rejecting symlinked roots, '..' segments, or any
    symlink component at or below root.
    """
    try:
        path = Path(path)
        root = Path(root)
        if ".." in path.parts or root.is_symlink():
            return False
        root_real = root.resolve()
        path_abs = Path(os.path.abspath(path))
        path_real = path.resolve()
        if not path_real.is_relative_to(root_real):
            return False
        # Walk up from the logical path until reaching a directory that resolves to root_real,
        # ensuring no symlink exists at any segment at or below root.
        cur = path_abs
        while True:
            if cur.resolve() == root_real:
                return not cur.is_symlink()
            if cur.is_symlink():
                return False
            parent = cur.parent
            if parent == cur:
                return False
            cur = parent
    except (OSError, RuntimeError, ValueError):
        return False


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def _natural_slide_key(path):
    stem = path.stem
    if match := re.fullmatch(r"slide_(\d+)", stem):
        return (0, int(match.group(1)), stem)
    if match := re.match(r"^(\d+)(?:[_\-\s]|$)", stem):
        return (0, int(match.group(1)), stem)
    return (1, 0, stem)


def preview_pages(directory):
    paths = sorted(directory.glob("*.svg"))
    if all(re.fullmatch(r"slide_\d+", path.stem) for path in paths):
        return sorted(paths, key=lambda path: int(path.stem.split("_")[1]))
    if any(re.match(r"^(?:slide_)?\d+(?:[_\-\s]|$)", path.stem) for path in paths):
        return sorted(paths, key=_natural_slide_key)
    return paths


def is_svg_page(path):
    """Recognize a complete authored page before advertising its live preview."""
    try:
        return svg_has_page_content(ET.parse(path).getroot())
    except (OSError, ET.ParseError):
        return False


def svg_has_page_content(root):
    svg = "{http://www.w3.org/2000/svg}"
    if root.tag != svg + "svg":
        return False
    content = {svg + element for element in (
        "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "image", "text", "use",
    )}
    groups = {svg + element for element in ("g", "a", "switch", "svg")}
    pending = list(root)
    while pending:
        node = pending.pop()
        if node.tag == svg + "text" and not "".join(node.itertext()).strip():
            continue
        if node.tag in content:
            return True
        if node.tag in groups:
            pending.extend(node)
    return False


def prepared_result(jobs, jid, result=None):
    """Persist the verified handoff outside the engine's run directory."""
    folder = jobs / jid
    path = folder / "prepared.json"
    if not inside(path, jobs):
        raise ValueError("任务交接路径无效。")
    if result is not None:
        temporary = folder / "prepared.tmp"
        if not inside(temporary, jobs):
            raise ValueError("任务交接临时路径无效。")
        temporary.write_text(json.dumps({"job":jid, "result":result}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
        return result
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("job") != jid
            or not isinstance(data.get("result"), dict) or data["result"].get("state") != "done"):
        raise ValueError("任务交接记录无效。")
    return data["result"]


def clear_prepared(jobs, jid):
    folder = jobs / jid
    if inside(folder, jobs) and folder != jobs:
        shutil.rmtree(folder / "run", ignore_errors=True)
        (folder / "prepared.json").unlink(missing_ok=True)


# OOXML 的过渡版和严谨版使用不同的文档命名空间。
PRESENTATION_NS = ("http://schemas.openxmlformats.org/presentationml/2006/main",
                   "http://purl.oclc.org/ooxml/presentationml/main")
DOCUMENT_RELS = ("http://schemas.openxmlformats.org/officeDocument/2006/relationships",
                 "http://purl.oclc.org/ooxml/officeDocument/relationships")
PACKAGE_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"
PRESENTATION_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"
SLIDE_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
NOTES_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"
DRAWING_NS = ("http://schemas.openxmlformats.org/drawingml/2006/main",
              "http://purl.oclc.org/ooxml/drawingml/main")
CHART_NS = ("http://schemas.openxmlformats.org/drawingml/2006/chart",
            "http://purl.oclc.org/ooxml/drawingml/chart")
CHARTEX_NS = "http://schemas.microsoft.com/office/drawing/2014/chartex"
CHART_TYPES = {uri: "application/vnd.openxmlformats-officedocument.drawingml.chart+xml" for uri in CHART_NS}
CHART_TYPES[CHARTEX_NS] = "application/vnd.ms-office.chartex+xml"
CHART_REL_TYPES = {f"{uri}/chart" for uri in DOCUMENT_RELS} | {
    "http://schemas.microsoft.com/office/2014/relationships/chartEx",
}
MEDIA_REL = "http://schemas.microsoft.com/office/2007/relationships/media"
MEDIA_TAG = "{http://schemas.microsoft.com/office/powerpoint/2010/main}media"
AUDIO_TYPES = {
    "mp3": {"audio/mpeg", "audio/mp3"},
    "wav": {"audio/wav", "audio/wave", "audio/x-wav"},
    "m4a": {"audio/mp4", "audio/x-m4a"},
}


def _part_target(source, target):
    path = unquote(target or "")
    if not path or any(char in path for char in "\\:?#") or path.startswith("//"):
        return None
    resolved = posixpath.normpath(path.lstrip("/") if path.startswith("/") else
                                  posixpath.join(posixpath.dirname(source), path))
    return None if resolved in {".", ".."} or resolved.startswith("../") else resolved


def _relationships(archive, name):
    root = ET.fromstring(archive.read(name))
    if root.tag != f"{{{PACKAGE_RELS}}}Relationships":
        raise ValueError("PPTX 关系部件的根节点错误。")
    items = {}
    for element in root.findall(f"{{{PACKAGE_RELS}}}Relationship"):
        rid = element.get("Id")
        if not rid or rid in items:
            raise ValueError("PPTX 关系部件包含缺失或重复的关系 ID。")
        items[rid] = element
    return items


def _content_types(archive):
    content = ET.fromstring(archive.read("[Content_Types].xml"))
    if content.tag != f"{{{CONTENT_TYPES}}}Types":
        raise ValueError("PPTX 内容类型清单的根节点错误。")
    declarations = content.findall(f"{{{CONTENT_TYPES}}}Override")
    overrides = {item.get("PartName"):item.get("ContentType") for item in declarations}
    if len(overrides) != len(declarations):
        raise ValueError("PPTX 内容类型清单包含重复声明。")
    defaults = {item.get("Extension", "").lower(): item.get("ContentType")
                for item in content.findall(f"{{{CONTENT_TYPES}}}Default")}
    return overrides, defaults


def _slide_parts(archive, names, overrides, expected_pages=None):
    manifest = "ppt/presentation.xml"
    presentation = ET.fromstring(archive.read(manifest))
    namespace = next((ns for ns in PRESENTATION_NS if presentation.tag == f"{{{ns}}}presentation"), None)
    if namespace is None:
        raise ValueError("PPTX 演示文稿清单的根节点错误。")
    ns = {"p":namespace}
    lists = presentation.findall("p:sldIdLst", ns)
    roster = lists[0].findall("p:sldId", ns) if len(lists) == 1 else []
    if not roster or (expected_pages is not None and len(roster) != expected_pages):
        raise ValueError("PPTX 演示文稿清单的页数与预览不一致。")
    rels = _relationships(archive, "ppt/_rels/presentation.xml.rels")
    assigned = set()
    slide_ids = set()
    for slide in roster:
        raw_id = slide.get("id", "")
        slide_id = int(raw_id) if re.fullmatch(r"[0-9]{1,10}", raw_id) else 0
        if not 256 <= slide_id < 2147483648 or slide_id in slide_ids:
            raise ValueError("PPTX 演示文稿清单包含无效或重复的幻灯片 ID。")
        slide_ids.add(slide_id)
        rid = next((slide.get(f"{{{uri}}}id") for uri in DOCUMENT_RELS
                    if slide.get(f"{{{uri}}}id")), None)
        rel = rels.get(rid)
        if (rel is None or rel.get("TargetMode", "Internal") != "Internal"
                or rel.get("Type") not in {f"{uri}/slide" for uri in DOCUMENT_RELS}):
            raise ValueError("PPTX 演示文稿清单存在无效的幻灯片关系。")
        target = _part_target(manifest, rel.get("Target"))
        if (target not in names or target in assigned
                or overrides.get("/"+target) != SLIDE_TYPE):
            raise ValueError("PPTX 幻灯片关系指向缺失、重复或类型错误的部件。")
        node = ET.fromstring(archive.read(target))
        if node.tag != f"{{{namespace}}}sld" or node.find("p:cSld/p:spTree", ns) is None:
            raise ValueError("PPTX 幻灯片部件缺少有效的页面根节点和形状树。")
        assigned.add(target)
        yield target, node


def _validate_pptx(archive, expected_pages=None, *, require_page_content=False, inspect_native_data=False):
    files = archive.namelist()
    names = set(files)
    if len(names) != len(files) or archive.testzip():
        raise ValueError("PPTX 压缩包损坏或包含重名部件。")
    manifest = "ppt/presentation.xml"
    required = {"[Content_Types].xml", "_rels/.rels", manifest, "ppt/_rels/presentation.xml.rels"}
    if not required <= names:
        raise ValueError("PPTX 缺少必要部件。")
    overrides, _ = _content_types(archive)
    package_rels = _relationships(archive, "_rels/.rels")
    main = [rel for rel in package_rels.values() if rel.get("Type") in
            {f"{namespace}/officeDocument" for namespace in DOCUMENT_RELS}]
    if (len(main) != 1 or main[0].get("TargetMode", "Internal") != "Internal"
            or _part_target("", main[0].get("Target")) != manifest
            or overrides.get("/"+manifest) != PRESENTATION_TYPE):
        raise ValueError("PPTX 包关系未指向有效的演示文稿清单。")
    native_data = []
    for index, (part, slide) in enumerate(_slide_parts(archive, names, overrides, expected_pages), 1):
        if require_page_content:
            ns = slide.tag.partition("}")[0] + "}"
            shapes = {ns + tag for tag in ("sp", "pic", "graphicFrame", "cxnSp", "contentPart")}
            if not any(element.tag in shapes for element in slide.iter()):
                raise ValueError(f"成品 PPTX 的第 {index} 页没有幻灯片对象。")
        if inspect_native_data:
            native_data.append(_native_data_objects(archive, part, slide, names, overrides))
    return native_data


def _local_part(relationship, owner, names, types):
    if (relationship is None or relationship.get("Type") not in types
            or relationship.get("TargetMode", "Internal") != "Internal"):
        return None
    target = _part_target(owner, relationship.get("Target"))
    return target if target in names else None


def _has_native_chart(archive, frame, part, rels, names, overrides):
    for uri, content_type in CHART_TYPES.items():
        for chart in frame.iter(f"{{{uri}}}chart"):
            rid = next((chart.get(f"{{{rel_ns}}}id") for rel_ns in DOCUMENT_RELS
                        if chart.get(f"{{{rel_ns}}}id")), None)
            target = _local_part(rels.get(rid), part, names, CHART_REL_TYPES)
            if not target or overrides.get("/" + target) != content_type:
                continue
            root = ET.fromstring(archive.read(target))
            if root.tag == f"{{{uri}}}chartSpace" and root.find(f"{{{uri}}}chart") is not None:
                return True
    return False


def _native_data_objects(archive, part, slide, names, overrides):
    counts = Counter()
    parent, leaf = posixpath.split(part)
    relation = posixpath.join(parent, "_rels", leaf + ".rels")
    rels = _relationships(archive, relation) if relation in names else {}
    ns = slide.tag.partition("}")[0] + "}"
    for frame in slide.iter(ns + "graphicFrame"):
        if any(table.find(f"{{{uri}}}tr") is not None
               for uri in DRAWING_NS for table in frame.iter(f"{{{uri}}}tbl")):
            counts["table"] += 1
        if _has_native_chart(archive, frame, part, rels, names, overrides):
            counts["chart"] += 1
    return counts


def _has_speaker_notes(archive, owner, rels, names, overrides):
    rel_types = {f"{uri}/notesSlide" for uri in DOCUMENT_RELS}
    note_relationships = [rel for rel in rels.values() if rel.get("Type") in rel_types]
    if len(note_relationships) != 1:
        return False
    target = _local_part(note_relationships[0], owner, names, rel_types)
    if not target or overrides.get("/" + target) != NOTES_TYPE:
        return False
    notes = ET.fromstring(archive.read(target))
    namespace = next((ns for ns in PRESENTATION_NS if notes.tag == f"{{{ns}}}notes"), None)
    if not namespace:
        return False
    ns = {"p": namespace}
    text_tags = {f"{{{uri}}}t" for uri in DRAWING_NS}
    for shape in notes.findall("p:cSld/p:spTree//p:sp", ns):
        placeholder = shape.find("p:nvSpPr/p:nvPr/p:ph", ns)
        if placeholder is not None and placeholder.get("type") in {"dt", "ftr", "hdr", "sldImg", "sldNum"}:
            continue
        properties = shape.find("p:nvSpPr/p:cNvPr", ns)
        if properties is not None and properties.get("hidden") in {"true", "1"}:
            continue
        body = shape.find("p:txBody", ns)
        if body is not None and any((text.text or "").strip() for text in body.iter()
                                    if text.tag in text_tags):
            return True
    return False


def _audio_header_matches(archive, target, extension):
    size = archive.getinfo(target).file_size
    if size <= 12:
        return False
    with archive.open(target) as stream:
        head = stream.read(12)
        if extension == "wav":
            return head[:4] in {b"RIFF", b"RF64"} and head[8:12] == b"WAVE"
        if extension == "m4a":
            return head[4:8] == b"ftyp"
        if head.startswith(b"ID3"):
            # Skip the ID3 metadata and verify a frame, not just the tag header.
            tag_bytes = head[6:10]
            if any(value & 0x80 for value in tag_bytes):
                return False
            offset = 10 + sum(value << shift for value, shift in zip(tag_bytes, (21, 14, 7, 0)))
            if head[3] == 4 and head[5] & 0x10:
                offset += 10
            if offset + 4 > size:
                return False
            stream.seek(offset)
            head = stream.read(4096)
            for idx in range(max(0, len(head) - 3)):
                if head[idx] == 0xFF and head[idx + 1] & 0xE6 == 0xE2:
                    return True
            return False
        return len(head) >= 4 and head[0] == 0xFF and head[1] & 0xE6 == 0xE2


def _has_narration(archive, owner, slide, rels, names, overrides, defaults):
    audio_rel_types = {f"{uri}/audio" for uri in DOCUMENT_RELS}
    audio_tags = {f"{{{uri}}}{tag}" for uri in DRAWING_NS for tag in ("audioFile", "wavAudioFile")}
    for shape in slide.iter():
        if shape.tag != MEDIA_TAG and shape.tag not in audio_tags:
            continue
        types = {MEDIA_REL} if shape.tag == MEDIA_TAG else audio_rel_types
        for uri in DOCUMENT_RELS:
            rid = shape.get(f"{{{uri}}}embed") or shape.get(f"{{{uri}}}link")
            target = _local_part(rels.get(rid), owner, names, types)
            if not target:
                continue
            extension = posixpath.splitext(target)[1].lstrip(".").lower()
            content_type = overrides.get("/" + target, defaults.get(extension))
            if content_type in AUDIO_TYPES.get(extension, ()) and _audio_header_matches(archive, target, extension):
                return True
    return False


def verify_requested_media(output, *, speaker_notes=False, narration=False):
    """Verify requested notes and narration on every page of a structurally valid PPTX."""
    if not speaker_notes and not narration:
        return
    try:
        with zipfile.ZipFile(output) as archive:
            names = set(archive.namelist())
            overrides, defaults = _content_types(archive)
            for index, (part, slide) in enumerate(_slide_parts(archive, names, overrides), 1):
                parent, leaf = posixpath.split(part)
                relation_name = posixpath.join(parent, "_rels", leaf + ".rels")
                rels = _relationships(archive, relation_name) if relation_name in names else {}
                if speaker_notes and not _has_speaker_notes(archive, part, rels, names, overrides):
                    raise ValueError(f"PPTX 第 {index} 页缺少可读的演讲备注。")
                if narration and not _has_narration(archive, part, slide, rels, names, overrides, defaults):
                    raise ValueError(f"PPTX 第 {index} 页缺少内嵌旁白音频。")
    except (OSError, KeyError, ET.ParseError, zipfile.BadZipFile, RuntimeError, CompressionError) as exc:
        raise ValueError("PPTX 的演讲备注或旁白关系无法读取。") from exc


def _matching_aspect(actual, expected):
    width, height = actual
    return (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0
            and math.isclose(width / height, expected[0] / expected[1], rel_tol=0.01))


def _pptx_canvas(archive):
    presentation_xml = ET.fromstring(archive.read("ppt/presentation.xml"))
    namespace = presentation_xml.tag.partition("}")[0].removeprefix("{")
    node = presentation_xml.find(f"{{{namespace}}}sldSz")
    if node is None:
        raise ValueError("PPTX 缺少可核验的画幅。")
    try:
        return float(int(node.get("cx", ""))), float(int(node.get("cy", "")))
    except (ValueError, OverflowError) as exc:
        raise ValueError("PPTX 的画幅格式无效。") from exc


def _svg_canvas(root):
    try:
        if box := (root.get("viewBox") or "").strip():
            parts = re.split(r"[\s,]+", box)
            if len(parts) == 4:
                _, _, width, height = map(float, parts)
                return width, height
        return tuple(float((root.get(key) or "").strip().removesuffix("px")) for key in ("width", "height"))
    except ValueError:
        return 0.0, 0.0


def _public_ref(path, root):
    path_real = Path(path).resolve()
    root_real = Path(root).resolve()
    if path_real.is_relative_to(root_real):
        return str(path_real.relative_to(root_real))
    return str(path_real)


def presentation(root, workspace, output, base, *, expected_canvas=None, require_page_content=False,
                 verify_native_data=False, confirmed_content=None, verify_confirmed_notes=False, approved_blueprint=None):
    # Older callers can still supply the confirmed-content options. They are ignored at delivery.
    directory = base / workspace
    raw_output = Path(output) if output else Path("")
    ppt = raw_output if raw_output.is_absolute() else root / raw_output
    if (not inside(directory, base) or not inside(ppt, directory)
            or ppt.resolve().parent != (directory / 'exports').resolve() or ppt.suffix.lower() != '.pptx'):
        raise ValueError('本次工作区没有可下载的 PPTX。')
    slides = preview_pages(directory / 'svg_output')
    if not slides or any(not inside(p, directory) for p in slides):
        raise ValueError('本次工作区缺少可预览页面。')
    try:
        with zipfile.ZipFile(ppt) as archive:
            native_data = _validate_pptx(archive, len(slides), require_page_content=require_page_content,
                                         inspect_native_data=verify_native_data)
            actual_canvas = _pptx_canvas(archive) if expected_canvas is not None else None
            if actual_canvas is not None and not _matching_aspect(actual_canvas, expected_canvas):
                raise ValueError("成品 PPTX 的画幅与所选比例不一致。")
        for index, p in enumerate(slides, 1):
            svg = ET.parse(p).getroot()
            if svg.tag.split('}')[-1] != 'svg':
                raise ValueError('预览页格式错误。')
            if require_page_content and not svg_has_page_content(svg):
                raise ValueError(f"第 {index} 页没有可交付的幻灯片内容。")
            if actual_canvas is not None and not _matching_aspect(_svg_canvas(svg), actual_canvas):
                raise ValueError(f"第 {index} 页预览的画幅与成品 PPTX 不一致。")
            if verify_native_data:
                declared = Counter((group.get("data-pptx-replace-with") or group.get("data-pptx-native") or "").strip().lower()
                                   for group in svg.iter("{http://www.w3.org/2000/svg}g"))
                for kind, label in (("chart", "图表"), ("table", "表格")):
                    if declared[kind] > native_data[index - 1][kind]:
                        raise ValueError(f"成品 PPTX 的第 {index} 页缺少已声明的原生{label}。")
    except (OSError, ET.ParseError, zipfile.BadZipFile, RuntimeError, NotImplementedError, CompressionError) as exc:
        raise ValueError('PPTX 或预览页无法打开。') from exc
    return {'type':'pptx', 'workspace':workspace, 'pptx':output,
            'slides':[_public_ref(p, root) for p in slides],
            'hashes':[digest(p) for p in [ppt, *slides]]}


def primary_presentation(project):
    """Resolve the primary file from this task's exports."""
    if not project:
        raise ValueError("本次任务尚未生成项目。")
    directory = project / "exports"
    candidates = {p.name: p for p in directory.glob("*.pptx")
                  if not p.name.startswith(".") and p.is_file() and inside(p, directory)}
    if not candidates:
        raise ValueError("本次任务尚未导出 PPTX。")
    receipt = directory / "studio-delivery.json"
    if receipt.exists():
        if not inside(receipt, directory):
            raise ValueError("交付清单路径无效。")
        try:
            result = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError("无法读取交付清单。") from exc
        name = result.get("pptx") if isinstance(result, dict) else None
        if not isinstance(name, str) or name not in candidates:
            raise ValueError("交付清单未指向本次导出的 PPTX。")
        return candidates[name]
    if len(candidates) == 1:
        return next(iter(candidates.values()))

    # PPT Master's enhanced exports add stable suffixes to the base name.
    editions = {}
    for path in candidates.values():
        stem = path.stem
        kiosk = stem.endswith("_kiosk")
        stem = stem.removesuffix("_kiosk")
        narrated = stem.endswith("_narrated")
        stem = stem.removesuffix("_narrated")
        native = stem.endswith("_native_charts_tables")
        stem = re.sub(r"_\d{8}_\d{6}$", "", stem.removesuffix("_native_charts_tables"))
        editions.setdefault(stem, []).append(((narrated, native, kiosk), path))
    if len(editions) == 1:
        ranked = sorted(next(iter(editions.values())), reverse=True)
        if ranked[0][0] > ranked[1][0]:
            return ranked[0][1]

    # Re-exporting unchanged slides under a different filename can change only
    # the container timestamps. Treat those copies as the same presentation.
    signatures = [_package_signature(path) for path in candidates.values()]
    if signatures[0] is not None and all(signature == signatures[0] for signature in signatures):
        return min(candidates.values(), key=lambda path: (len(path.name), path.name))
    raise ValueError("本次任务导出了多份 PPTX，请在交付清单中指定主文件。")


def _package_signature(path):
    timestamp_names = {"{http://purl.org/dc/terms/}created", "{http://purl.org/dc/terms/}modified"}
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if not names or len(names) != len(set(names)):
                return None
            parts = []
            for name in sorted(names):
                with archive.open(name) as part:
                    if name != "docProps/core.xml":
                        parts.append((name, hashlib.file_digest(part, "sha256").digest()))
                        continue
                    properties = ET.parse(part).getroot()
                    for element in list(properties):
                        if element.tag in timestamp_names:
                            properties.remove(element)
                    parts.append((name, hashlib.sha256(ET.tostring(properties)).digest()))
            return parts
    except (OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile, ET.ParseError):
        return None


def _registered_entry(folder, spec, entry, tid, kind):
    if not isinstance(entry, dict) or not isinstance(entry.get("summary"), str) or not entry["summary"].strip():
        return False
    sections = spec.read_text(encoding="utf-8").split("---", 2)
    if len(sections) != 3 or sections[0]:
        return False
    header = sections[1]
    if (not re.search(rf"^{kind}_id:\s*[\"']?{re.escape(tid)}[\"']?\s*$", header, re.M)
            or not re.search(rf"^kind:\s*[\"']?{kind}[\"']?\s*$", header, re.M)):
        return False
    if kind in {"layout", "deck"}:
        return bool(entry.get("canvas_format") and entry.get("page_count") and any(
            path.is_file() and inside(path, folder) for path in spec.parent.glob("*.svg")))
    if kind == "brand":
        return bool(re.fullmatch(r"#[a-fA-F0-9]{6}", str(entry.get("primary_color") or "")))
    return isinstance(entry.get("keywords"), list) and bool(entry["keywords"])


def template_folder(base, tid):
    candidates = []
    for kind in ("layout", "deck", "brand", "style"):
        folder = base / "local" / (kind + "s") / tid
        spec = folder / "templates/design_spec.md"
        if spec.is_file() and inside(spec, base):
            candidates.append((folder, kind))
    if len(candidates) != 1:
        raise ValueError("本次提取须生成一个有效类别的模板工作区。")
    return candidates[0]


@lru_cache(maxsize=2048)
def _template_file_digest(path, fingerprint):
    return digest(path)


def template_signature(folder):
    """Bind verification to the specifications, prototypes and installable assets."""
    if not (folder / "templates/design_spec.md").is_file():
        raise ValueError("缺少模板设计规格。")
    signature = hashlib.sha256()
    for name in ("templates", "images", "icons"):
        source = folder / name
        if source.is_symlink() or (source.exists() and not source.is_dir()):
            raise ValueError("模板包含不可移植的资产路径。")
        for path in sorted(source.rglob("*")):
            if _is_os_junk(path.name):
                continue
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or not inside(path, folder):
                raise ValueError("模板包含不可移植的资产路径。")
            fingerprint = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            name = path.relative_to(folder).as_posix().encode()
            content = _template_file_digest(path, fingerprint).encode()
            signature.update(name + b"\0" + content + b"\n")
    return signature.hexdigest()


def registered(base, tid):
    for kind in ("layout", "deck", "brand", "style"):
        group = base / "local" / (kind + "s")
        folder = group / tid
        spec = folder / "templates/design_spec.md"
        index = group / (kind + "s_index.json")
        if not all(p.is_file() and inside(p, base) for p in (spec, index)):
            continue
        entries = json.loads(index.read_text(encoding="utf-8"))
        item = entries.get(tid) if isinstance(entries, dict) else None
        if _registered_entry(folder, spec, item, tid, kind):
            return folder, item
    raise ValueError("模板注册未完成，缺少本次 ID 的有效规格或索引条目。")


def _template_root_matches(recorded, item, *, allow_relocated=False):
    if recorded == str(item):
        return True
    if not allow_relocated or not isinstance(recorded, str):
        return False
    marker = "/skills/ppt-master/templates/"
    current = str(item)
    return (marker in recorded and marker in current
            and recorded.split(marker, 1)[1] == current.split(marker, 1)[1])


def verify_template_use(project, selected, *, receipt_hash=None, allow_relocated=False):
    receipt = project / "template_install.json"
    if not receipt.is_file() or not inside(receipt, project):
        raise ValueError("工作区没有指定模板的套用记录。")
    if receipt_hash is not None and digest(receipt) != receipt_hash:
        raise ValueError("模板套用记录在制作过程中发生了变更。")
    data = json.loads(receipt.read_text(encoding="utf-8"))
    roots = data.get("roots") if isinstance(data, dict) else None
    if not isinstance(roots, list) or any(not isinstance(root, dict) for root in roots):
        raise ValueError("模板套用记录缺少有效的模板根目录。")
    targets = list(selected) if isinstance(selected, (list, tuple)) else [selected]
    source_spec = "templates/design_spec.md"
    for item in targets:
        chosen = next(
            (root for root in roots if _template_root_matches(root.get("workspace_root"), item, allow_relocated=allow_relocated)),
            None,
        )
        if not chosen or not chosen.get("specs") or not (item / source_spec).is_file():
            raise ValueError("套用记录没有指向指定模板。")
        if chosen.get("files", {}).get(source_spec) != digest(item / source_spec):
            raise ValueError("套用记录的模板规格与指定模板不一致。")
    names = data.get("installed_specs") or []
    if not isinstance(names, list) or not names or not all(
            isinstance(name, str) and (project / "templates" / name).is_file()
            and inside(project / "templates" / name, project / "templates") for name in names):
        raise ValueError("工作区缺少套用记录列出的模板规格。")
    if receipt_hash is not None:
        files = data.get("files")
        if not isinstance(files, dict) or not files:
            raise ValueError("模板套用记录缺少已安装文件清单。")
        for name, expected in files.items():
            path = project / name
            if not inside(path, project) or not path.is_file() or digest(path) != expected:
                raise ValueError("已安装的模板规格、原型或资产在制作过程中发生了变更。")
    return receipt
