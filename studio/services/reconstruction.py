"""Check the evidence that links uploaded raster pages to editable PPTX slides."""

import hashlib
import json
import os
import re
import shutil
import unicodedata
import zipfile
from itertools import groupby
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps

from services import delivery
from materials import SourceReadError


INVENTORY = "analysis/reconstruction_inventory.json"
PREVIEW_DIR = "analysis/previews"
PREVIEW_MAX_SIDE = 1024
RASTER_PARTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}


def _canvas_for_size(width, height):
    ratio = width / max(height, 1)
    if abs(ratio - (16 / 9)) <= 0.04:
        return [1280, 720]
    if abs(ratio - (4 / 3)) <= 0.04:
        return [1024, 768]
    if width >= height:
        return [1280, max(1, round(1280 * height / max(width, 1)))]
    return [max(1, round(720 * width / max(height, 1))), 720]


def _save_preview(image, target, max_side=PREVIEW_MAX_SIDE):
    preview = image
    if preview.mode in {"RGBA", "LA"} or (preview.mode == "P" and "transparency" in preview.info):
        rgba = preview.convert("RGBA")
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.getchannel("A"))
        preview = flat
    elif preview.mode != "RGB":
        preview = preview.convert("RGB")
    width, height = preview.size
    longest = max(width, height)
    if longest > max_side:
        scale = max_side / longest
        preview = preview.resize((max(1, round(width * scale)), max(1, round(height * scale))), Image.LANCZOS)
    preview.save(target, format="JPEG", quality=86, optimize=True)


def prepare_pages(project, archived, *, preview_max_side=PREVIEW_MAX_SIDE):
    """Deterministically normalize uploaded page images, create lightweight inspection previews, and seed inventory."""
    normalized_dir = project / "images/source-pages"
    preview_dir = project / PREVIEW_DIR
    analysis_dir = project / "analysis"
    normalized_dir.mkdir(parents=True, exist_ok=True)
    preview_dir.mkdir(parents=True, exist_ok=True)
    analysis_dir.mkdir(parents=True, exist_ok=True)

    pages = []
    canvas = [1280, 720]
    for index, rel_source in enumerate(archived, 1):
        source_path = project / rel_source
        stem = source_path.stem
        normalized_path = normalized_dir / f"{stem}.png"
        preview_path = preview_dir / f"{stem}.jpg"
        with Image.open(source_path) as raw:
            transposed = ImageOps.exif_transpose(raw)
            width, height = transposed.size
            if index == 1:
                canvas = _canvas_for_size(width, height)
            has_alpha = transposed.mode in {"RGBA", "LA"} or (
                transposed.mode == "P" and "transparency" in transposed.info
            )
            canonical = transposed.convert("RGBA" if has_alpha else "RGB")
            canonical.save(normalized_path, format="PNG")
            _save_preview(canonical, preview_path, max_side=preview_max_side)
        pages.append({
            "page": index,
            "source": rel_source,
            "normalized": normalized_path.relative_to(project).as_posix(),
            "preview": preview_path.relative_to(project).as_posix(),
            "source_bbox": [0, 0, width, height],
            "pixel_size": [width, height],
            "sha256": delivery.digest(normalized_path),
            "ocr": f"analysis/ocr/{stem}.json",
            "unresolved": [],
        })

    manifest = {
        "canvas": canvas,
        "source_order": list(archived),
        "pages": pages,
        "notes": (
            "Prepared deterministically by PPT Studio from EXIF-transposed originals. "
            "Keep as-is for single-page images; split and update only if a source is a multi-page contact sheet."
        ),
    }
    (project / INVENTORY).write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest


def handoff_ready(project):
    """Return True when image-reconstruction artifacts, text coverage, and final static report are all green."""
    if project is None:
        return False
    try:
        manifest = _json(project, INVENTORY, "analysis")
        frames = manifest.get("pages")
        if not isinstance(frames, list) or not frames or any(not isinstance(f, dict) for f in frames):
            return False
        slides = delivery.preview_pages(project / "svg_output")
        if len(slides) != len(frames):
            return False
        for index, (frame, slide) in enumerate(zip(frames, slides, strict=True), 1):
            if frame.get("page") != index or frame.get("unresolved") != []:
                return False
            normalized = frame.get("normalized")
            if not isinstance(normalized, str):
                return False
            norm_path = _path(project, normalized, "images")
            match = re.match(r"^([0-9]+)_", slide.name)
            if not match or int(match[1]) != index or not slide.is_file() or not delivery.inside(slide, project):
                return False
            with _load_image(norm_path) as canonical:
                required = _reviewed_text(project, frame, canonical)
            if find_missing_text(required, list(_svg_texts(slide))):
                return False
        report = _json(project, "validation/svg_quality_report.json", "validation")
        if report.get("schema") != "ppt-master.svg-quality-report.v1" or report.get("stage") != "final":
            return False
        fingerprint = report.get("source_fingerprint")
        if (not isinstance(fingerprint, dict) or fingerprint.get("algorithm") != "sha256"
                or fingerprint.get("files") != [{"file": s.name, "sha256": delivery.digest(s)} for s in slides]):
            return False
        blocking = (report.get("categories") or {}).get("blocking")
        return isinstance(blocking, dict) and blocking.get("count") == 0
    except (OSError, ET.ParseError, ValueError, KeyError):
        return False


def archive_uploads(project, work, job):
    sources = project / "sources"
    sources.mkdir(exist_ok=True)
    archived = {}
    labels = job.get("sourceNames") or {}
    for index, name in enumerate(job["sources"], 1):
        original = work / name
        target = sources / f"{index:02d}_{original.name}"
        try:
            with Image.open(original) as image:
                image.load()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
            raise SourceReadError(f"无法读取上传的图片「{labels.get(name, original.name)}」。请重新上传可打开的图片。") from exc
        shutil.copy2(original, target)
        archived[target.relative_to(project).as_posix()] = delivery.digest(original)
    return archived


def _path(project, name, folder):
    if not isinstance(name, str) or Path(name).is_absolute():
        raise ValueError("图片重建清单含无效文件路径。")
    path = project / name
    if not delivery.inside(path, project / folder) or not path.is_file():
        raise ValueError("图片重建清单引用了缺失或越界的文件。")
    return path


def _json(project, name, folder):
    data = json.loads(_path(project, name, folder).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("图片重建清单格式错误。")
    return data


def _pixels(image):
    rgba = image if image.mode == "RGBA" else image.convert("RGBA")
    return rgba.size, hashlib.sha256(rgba.tobytes()).digest()


def _load_image(path):
    with Image.open(path) as image:
        return ImageOps.exif_transpose(image).convert("RGBA")


def _frame_box(value, size):
    if not isinstance(value, list) or len(value) != 4 or any(type(n) is not int for n in value):
        raise ValueError("图片重建的页框必须以原图像素坐标登记。")
    left, top, right, bottom = value
    if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
        raise ValueError("图片重建的页框超出了原图边界。")
    return left, top, right, bottom


def _intersects(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _text(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def _canonical_text(value):
    """Normalize typographic punctuation variants and letter casing while preserving CJK/letters/digits."""
    text = unicodedata.normalize("NFKC", value).casefold()
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"[—–―−~～]+", "-", text)
    text = re.sub(r"[·・•‧]+", "·", text)
    text = (text.replace("“", '"').replace("”", '"')
            .replace("‘", "'").replace("’", "'")
            .replace("。", "."))
    return " ".join(text.split())


def _space_relaxed(canonical):
    """Remove spaces next to CJK characters or punctuation without fusing adjacent ASCII words/numbers."""
    return re.sub(
        r"(?<=[^\x00-\x7f])\s+|\s+(?=[^\x00-\x7f])|(?<=[.,;:!?()/\-·|\"'])\s+|\s+(?=[.,;:!?()/\-·|\"'])",
        "",
        canonical,
    )


def _digit_bounded(fragment):
    start = r"(?<!\d)" if fragment and fragment[0].isdecimal() else ""
    end = r"(?!\d)" if fragment and fragment[-1].isdecimal() else ""
    return re.compile(start + re.escape(fragment) + end)


def _covers_line(line, canonical_paragraphs, relaxed_paragraphs, relaxed_page):
    canonical = _canonical_text(line)
    if not canonical:
        return True
    pattern = _digit_bounded(canonical)
    if any(pattern.search(paragraph) for paragraph in canonical_paragraphs):
        return True
    relaxed = _space_relaxed(canonical)
    relaxed_pattern = _digit_bounded(relaxed)
    if any(relaxed_pattern.search(paragraph) for paragraph in relaxed_paragraphs) or relaxed_pattern.search(relaxed_page):
        return True
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+", canonical)
    return bool(tokens) and all(_digit_bounded(token).search(relaxed_page) for token in tokens)


def find_missing_text(required, editable):
    """Return required OCR lines not covered by editable native text on the page."""
    canonical_paragraphs = [_canonical_text(item) for item in editable if item]
    relaxed_paragraphs = [_space_relaxed(item) for item in canonical_paragraphs]
    relaxed_page = _space_relaxed(" ".join(canonical_paragraphs))
    return [
        line for line in required
        if not _covers_line(line, canonical_paragraphs, relaxed_paragraphs, relaxed_page)
    ]


def _svg_texts(svg_path):
    root = ET.parse(svg_path).getroot()
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        if tag != "text":
            continue
        if element.get("display") == "none" or element.get("visibility") == "hidden":
            continue
        if text := _text("".join(element.itertext())):
            yield text


def _reviewed_text(project, frame, normalized):
    name = f"analysis/ocr/{Path(frame['normalized']).stem}.json"
    ocr = _json(project, name, "analysis/ocr")
    blocks = ocr.get("blocks")
    if (ocr.get("page_image") != frame["normalized"] or ocr.get("page_pixels") != list(normalized.size)
            or not isinstance(blocks, list)):
        raise ValueError("文字核对记录与对应的归一化图片不一致。")
    reviewed = []
    for block in blocks:
        if not isinstance(block, dict):
            raise ValueError("图片重建缺少有效的逐行文字记录。")
        if block.get("skip") is True:
            continue
        lines = block.get("lines")
        if not isinstance(lines, list) or not lines:
            raise ValueError("图片重建缺少有效的逐行文字记录。")
        for line in lines:
            text = line.get("text") if isinstance(line, dict) else None
            if not isinstance(text, str):
                raise ValueError("图片重建存在未核对的文字。")
            value = _text(text)
            if not value:
                continue
            reviewed.append(value)
    return reviewed


def _frames(project, inputs):
    manifest = _json(project, INVENTORY, "analysis")
    frames = manifest.get("pages")
    if not isinstance(frames, list) or not frames or any(not isinstance(frame, dict) for frame in frames):
        raise ValueError("缺少图片重建的逐页清单。")
    if any(type(frame.get("page")) is not int or frame["page"] != index
           or not isinstance(frame.get("source"), str) for index, frame in enumerate(frames, 1)):
        raise ValueError("图片重建清单的页序或原图路径无效。")
    groups = [(name, list(group)) for name, group in groupby(frames, key=lambda frame: frame["source"])]
    if [name for name, _ in groups] != list(inputs):
        raise ValueError("图片重建漏掉了上传文件，或更改了上传文件顺序。")
    references = set()
    pages = []
    paths = set()
    for name, group in groups:
        path = _path(project, name, "sources")
        if delivery.digest(path) != inputs[name]:
            raise ValueError("图片重建的原始上传文件已变更。")
        boxes = []
        with _load_image(path) as original:
            references.add(_pixels(original))
            for frame in group:
                index = frame["page"]
                if frame.get("unresolved") != []:
                    raise ValueError(f"图片第 {index} 页还有未确认的内容。")
                box = _frame_box(frame.get("source_bbox"), original.size)
                if any(_intersects(box, other) for other in boxes):
                    raise ValueError("同一原图中的重建页框重复或重叠。")
                boxes.append(box)
                page = _path(project, frame.get("normalized"), "images")
                with _load_image(page) as canonical, original.crop(box) as crop:
                    key = _pixels(canonical)
                    if (page in paths or frame.get("sha256") != delivery.digest(page)
                            or frame.get("pixel_size") != list(canonical.size) or key != _pixels(crop)):
                        raise ValueError(f"图片第 {index} 页的归一化图与原图页框不符。")
                    paths.add(page)
                    references.add(key)
                    pages.append(_reviewed_text(project, frame, canonical))
    return pages, references


def _native_paragraphs(slide, archive=None, slide_part=None):
    namespace = slide.tag.split("}", 1)[0] + "}"
    for shape in slide.iter(namespace + "sp"):
        props = shape.find(f"{namespace}nvSpPr/{namespace}cNvPr")
        if props is not None and props.get("hidden") in {"true", "1"}:
            continue
        body = shape.find(namespace + "txBody")
        if body is None:
            continue
        for drawing in delivery.DRAWING_NS:
            for paragraph in body.findall(f"{{{drawing}}}p"):
                yield _text("".join(node.text or "" for node in paragraph.iter(f"{{{drawing}}}t")))
    # Native tables (<p:graphicFrame> -> <a:tbl> -> <a:tc> -> <a:txBody>).
    for frame in slide.iter(namespace + "graphicFrame"):
        props = frame.find(f"{namespace}nvGraphicFramePr/{namespace}cNvPr")
        if props is not None and props.get("hidden") in {"true", "1"}:
            continue
        for drawing in delivery.DRAWING_NS:
            for table in frame.iter(f"{{{drawing}}}tbl"):
                for paragraph in table.iter(f"{{{drawing}}}p"):
                    text = _text("".join(node.text or "" for node in paragraph.iter(f"{{{drawing}}}t")))
                    if text:
                        yield text
    # Linked native charts (ppt/charts/chart*.xml).
    if archive is not None and slide_part:
        part_path = Path(slide_part)
        rels_name = (part_path.parent / "_rels" / (part_path.name + ".rels")).as_posix()
        if rels_name in archive.namelist():
            try:
                rels_root = ET.fromstring(archive.read(rels_name))
                for rel in rels_root:
                    target = rel.get("Target") or ""
                    if "charts/" not in target:
                        continue
                    chart_part = Path(os.path.normpath((part_path.parent / target).as_posix())).as_posix().lstrip("/")
                    if chart_part in archive.namelist():
                        chart_root = ET.fromstring(archive.read(chart_part))
                        for node in chart_root.iter():
                            tag = node.tag.rsplit("}", 1)[-1]
                            if tag in {"v", "t"} and node.text and (val := _text(node.text)):
                                yield val
            except (KeyError, ET.ParseError, OSError):
                pass


def verify(project, output, page_count, inputs):
    """Reject missing pages, non-editable OCR text and packaged source screenshots."""
    try:
        pages, references = _frames(project, inputs)
        if len(pages) != page_count:
            raise ValueError("归一化图片页数与 PPTX 页数不一致。")
        previews = delivery.preview_pages(project / "svg_output")
        for index, preview in enumerate(previews, 1):
            number = re.match(r"^([0-9]+)_", preview.name)
            if not number or int(number[1]) != index:
                raise ValueError("重建页面的 SVG 编号与原图页序不一致。")
        sizes = {size for size, _ in references}
        with zipfile.ZipFile(output) as archive:
            names = set(archive.namelist())
            overrides, _ = delivery._content_types(archive)
            slides = delivery._slide_parts(archive, names, overrides, page_count)
            for index, (required, (part_name, slide)) in enumerate(zip(pages, slides, strict=True), 1):
                editable = list(_native_paragraphs(slide, archive, part_name))
                missing = find_missing_text(required, editable)
                if missing:
                    sample = "；".join(item[:40] for item in missing[:3])
                    raise ValueError(
                        f"PPTX 第 {index} 页缺少与原图文字一致的可编辑文本（未匹配：{sample}），或成品页序不符。"
                    )
            if any(pages):
                for part in names:
                    if not part.startswith("ppt/media/") or Path(part).suffix.lower() not in RASTER_PARTS:
                        continue
                    with archive.open(part) as stream, Image.open(stream) as embedded:
                        if embedded.size in sizes or embedded.size[::-1] in sizes:
                            with ImageOps.exif_transpose(embedded) as displayed:
                                if _pixels(displayed) in references:
                                    raise ValueError("PPTX 包含未经重建的整页原图，请交付独立图层和可编辑内容。")
    except (OSError, ET.ParseError, zipfile.BadZipFile, KeyError, Image.DecompressionBombError) as exc:
        raise ValueError("图片重建的清单、文字记录或 PPTX 无法读取。") from exc
