"""Visual slide editor session loader, staged image store and deterministic SVG transaction engine."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import shutil
import sys
import uuid
from pathlib import Path
from urllib.parse import quote, unquote

from lxml import etree

from services import delivery
from services import postprocess

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
SVG = f"{{{SVG_NS}}}"
XLINK_HREF = f"{{{XLINK_NS}}}href"

NON_VISUAL_TAGS = frozenset({
    "defs", "metadata", "title", "desc", "style",
    "clippath", "mask", "lineargradient", "radialgradient",
    "pattern", "filter", "marker", "symbol",
})
VISUAL_TAGS = frozenset({
    "g", "rect", "circle", "ellipse", "line", "polyline",
    "polygon", "path", "image", "text", "tspan", "use", "a",
})
FORBIDDEN_TAGS = frozenset({
    "script", "foreignobject", "iframe", "animate", "set", "animatetransform",
})

EDIT_ID_ATTR = "data-edit-id"
STUDIO_PROTECTED_ATTR = "data-studio-protected"
STUDIO_LOCKED_ATTR = "data-studio-locked"
STUDIO_TEMP_PREFIX = "data-studio-"

STAGING_DIR_NAME = ".editor-staging"
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_OPS_PER_SLIDE = 500
MAX_TOTAL_OPS = 2000
MAX_SLIDES = 200

IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}

ASSET_TOKEN_RE = re.compile(r"^img_[0-9a-f]{24}$")
EDIT_ID_RE = re.compile(r"^(?:_e\d+|_dup_[A-Za-z0-9_-]{1,40})$")
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
FONT_FAMILY_RE = re.compile(r"^[^<>\"';{}\\\r\n\x00]{1,160}$")
NUMBER_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")
TRANSFORM_CMD_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")
URL_REF_RE = re.compile(r"^url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)$")

FONT_WEIGHTS = frozenset({"normal", "bold", "100", "200", "300", "400", "500", "600", "700", "800", "900"})
FONT_STYLES = frozenset({"normal", "italic", "oblique"})
TEXT_ANCHORS = frozenset({"start", "middle", "end"})
TEXT_DECORATIONS = frozenset({"none", "underline", "line-through"})
ASPECT_RATIOS = frozenset({"xMidYMid slice", "xMidYMid meet", "none"})

PROTECTED_ATTR_HINTS = (
    "data-pptx-chart",
    "data-pptx-chart-payload",
    "data-pptx-table",
    "data-pptx-table-payload",
    "data-pptx-native",
    "data-pptx-native-object",
)
PROTECTED_OBJECT_KINDS = frozenset({"chart", "table", "smartart", "diagram"})

TEXT_STYLE_INHERIT_ATTRS = frozenset({
    "fill", "font-size", "font-weight", "font-style", "font-family", "text-anchor", "text-decoration",
})


def _local(elem) -> str:
    if not isinstance(elem.tag, str):
        return ""
    return etree.QName(elem).localname.lower()


def _fmt_num(value: float) -> str:
    """Format finite float into canonical decimal string (no scientific notation, no -0)."""
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise ValueError("坐标或数值无效。")
    rounded = round(float(value), 3)
    if abs(rounded) < 1e-6:
        return "0"
    text = f"{rounded:.3f}".rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _parse_num(raw, default: float = 0.0) -> float:
    if raw is None:
        return default
    text = str(raw).strip()
    if text.endswith("px"):
        text = text[:-2].strip()
    try:
        value = float(text)
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def _require_finite(value, label: str, *, lo: float = -100000.0, hi: float = 100000.0) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"{label}超出允许范围。")
    return float(value)


def _normalize_color(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("颜色值必须为字符串。")
    raw = value.strip()
    lower = raw.lower()
    if lower in {"none", "transparent"}:
        return lower
    if HEX_COLOR_RE.fullmatch(raw):
        if len(raw) == 4:
            return "#" + "".join(ch * 2 for ch in raw[1:]).upper()
        return raw.upper()
    raise ValueError("颜色须为六位十六进制色值、none 或 transparent。")


def _validate_style_attr(key: str, value) -> str:
    if key in {"fill", "stroke"}:
        return _normalize_color(value)
    if key == "font-size":
        num = _require_finite(_parse_num(value) if isinstance(value, str) and NUMBER_RE.fullmatch(value.strip().removesuffix("px")) else value,
                              "字号", lo=1.0, hi=500.0)
        return _fmt_num(num)
    if key == "stroke-width":
        num = _require_finite(_parse_num(value) if isinstance(value, str) and NUMBER_RE.fullmatch(value.strip().removesuffix("px")) else value,
                              "描边宽度", lo=0.0, hi=100.0)
        return _fmt_num(num)
    if key in {"opacity", "fill-opacity", "stroke-opacity"}:
        num = _require_finite(_parse_num(value) if isinstance(value, str) and NUMBER_RE.fullmatch(value.strip()) else value,
                              "透明度", lo=0.0, hi=1.0)
        return _fmt_num(num)
    if key in {"rx", "ry"}:
        num = _require_finite(_parse_num(value) if isinstance(value, str) and NUMBER_RE.fullmatch(value.strip().removesuffix("px")) else value,
                              "圆角半径", lo=0.0, hi=500.0)
        return _fmt_num(num)
    if key == "letter-spacing":
        num = _require_finite(_parse_num(value) if isinstance(value, str) and NUMBER_RE.fullmatch(value.strip().removesuffix("px")) else value,
                              "字间距", lo=-20.0, hi=100.0)
        return _fmt_num(num)
    if not isinstance(value, str):
        raise ValueError(f"属性 {key} 格式无效。")
    raw = value.strip()
    if key == "font-weight":
        if raw.lower() not in FONT_WEIGHTS:
            raise ValueError("字重格式无效。")
        return raw.lower()
    if key == "font-style":
        if raw.lower() not in FONT_STYLES:
            raise ValueError("字体样式无效。")
        return raw.lower()
    if key == "text-anchor":
        if raw.lower() not in TEXT_ANCHORS:
            raise ValueError("对齐方式无效。")
        return raw.lower()
    if key == "text-decoration":
        if raw.lower() not in TEXT_DECORATIONS:
            raise ValueError("文字装饰无效。")
        return raw.lower()
    if key == "font-family":
        if not FONT_FAMILY_RE.fullmatch(raw):
            raise ValueError("字体名称包含不支持的字符。")
        return raw
    if key == "preserveAspectRatio":
        if raw not in ASPECT_RATIOS:
            raise ValueError("图片适配模式无效。")
        return raw
    raise ValueError(f"不支持修改属性：{key}")


def _strip_inline_style(node, attr_names: set[str]) -> None:
    raw = node.get("style")
    if not raw:
        return
    kept = []
    for part in raw.split(";"):
        if ":" not in part:
            continue
        k = part.partition(":")[0].strip().lower()
        if k and k not in attr_names:
            kept.append(part.strip())
    if kept:
        node.set("style", "; ".join(kept))
    else:
        node.attrib.pop("style", None)


def _protected_kind(node) -> str | None:
    for hint in PROTECTED_ATTR_HINTS:
        if node.get(hint) is not None:
            if "chart" in hint:
                return "chart"
            if "table" in hint:
                return "table"
            return "native"
    obj = (node.get("data-pptx-object") or "").strip().lower()
    if obj in PROTECTED_OBJECT_KINDS:
        return obj
    return None


def _is_native_locked(node, native: bool) -> bool:
    if not native:
        return False
    scope = (node.get("data-pptx-shape-scope") or "").strip().lower()
    if scope in {"master", "layout"}:
        return True
    ref = (node.get("data-pptx-source-ref") or "").strip().lower()
    if ref.startswith(("master:", "layout:")):
        return True
    return False


def assign_edit_ids(tree) -> dict[str, etree._Element]:
    """Assign deterministic data-edit-id values to visual SVG nodes in pre-order."""
    mapping: dict[str, etree._Element] = {}
    counter = 0

    def walk(parent):
        nonlocal counter
        for child in parent:
            tag = _local(child)
            if not tag or tag in NON_VISUAL_TAGS:
                continue
            if tag in VISUAL_TAGS:
                eid = f"_e{counter}"
                counter += 1
                child.set(EDIT_ID_ATTR, eid)
                mapping[eid] = child
            walk(child)

    walk(tree)
    return mapping


def strip_editor_markers(tree) -> None:
    """Remove all temporary editor data attributes before saving clean authoring SVG."""
    for node in tree.iter():
        if not isinstance(node.tag, str):
            continue
        for attr in list(node.attrib):
            if attr == EDIT_ID_ATTR or attr.startswith(STUDIO_TEMP_PREFIX):
                node.attrib.pop(attr, None)


def _sanitize_visual_tree(tree, *, native: bool = False) -> None:
    """Remove forbidden elements/attributes and annotate protected/locked subtrees for the editor UI."""
    for node in list(tree.iter()):
        if not isinstance(node.tag, str):
            continue
        qname = etree.QName(node)
        local = qname.localname.lower()
        if qname.namespace != SVG_NS or local in FORBIDDEN_TAGS:
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
            continue
        for key, value in list(node.attrib.items()):
            attr_local = etree.QName(key).localname.lower()
            if attr_local.startswith("on"):
                node.attrib.pop(key, None)
            elif attr_local in {"href", "src"} and value.lstrip().lower().startswith(
                ("javascript:", "vbscript:", "data:text/html")
            ):
                node.attrib.pop(key, None)
        kind = _protected_kind(node)
        if kind:
            node.set(STUDIO_PROTECTED_ATTR, kind)
        if _is_native_locked(node, native):
            node.set(STUDIO_LOCKED_ATTR, "true")


def _inline_icons_preserving_edit_id(runtime, project_dir: Path, svg_text: str) -> str:
    """Inline <use data-icon="..."/> while preserving data-edit-id on the resulting <g>."""
    if 'data-icon="' not in svg_text:
        return svg_text
    scripts_dir = runtime.PM_ROOT / "skills/ppt-master/scripts"
    finalize_dir = scripts_dir / "svg_finalize"
    if not finalize_dir.is_dir():
        return svg_text
    try:
        for p in (str(scripts_dir), str(finalize_dir)):
            if p not in sys.path:
                sys.path.insert(0, p)
        from embed_icons import (
            collect_svg_ids, extract_paths_from_icon,
            generate_icon_group, parse_use_element, resolve_icon_path,
        )
        from resource_paths import icon_dir_for_project

        icons_dir = icon_dir_for_project(project_dir)
        pat = re.compile(r'<use\s+[^>]*data-icon="[^"]*"[^>]*/>')
        matches = list(pat.finditer(svg_text))
        if not matches:
            return svg_text
        used_ids = collect_svg_ids(svg_text)
        edit_id_re = re.compile(r'\bdata-edit-id="([^"]+)"')
        out = svg_text
        for match in reversed(matches):
            raw_tag = match.group(0)
            eid_match = edit_id_re.search(raw_tag)
            try:
                attrs = parse_use_element(raw_tag)
                icon_name = str(attrs.get("icon") or "")
                if not icon_name:
                    continue
                icon_path, _ = resolve_icon_path(icon_name, icons_dir)
                elements, style, base_size = extract_paths_from_icon(
                    icon_path, str(attrs.get("fill", "#000000")), target_dir=project_dir / "svg_output"
                )
                if elements:
                    repl = generate_icon_group(attrs, elements, style, base_size, used_ids=used_ids)
                    if eid_match and "<g" in repl:
                        repl = re.sub(r"<g\b", f'<g {EDIT_ID_ATTR}="{eid_match.group(1)}" data-studio-icon="true"', repl, count=1)
                    out = out[:match.start()] + repl + out[match.end():]
            except Exception:
                continue
        return out
    except Exception:
        return svg_text


def deck_version_digest(slide_paths: list[Path]) -> str:
    """Compute a stable aggregate SHA-256 digest across all current slide files."""
    h = hashlib.sha256()
    for p in slide_paths:
        h.update(p.name.encode("utf-8"))
        h.update(b"\0")
        h.update(delivery.digest(p).encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


def build_editor_session(runtime, pid: str, expected_pptx: str | None = None, actor=None) -> dict:
    """Build a full multi-slide editing session payload for an already published project."""
    work = runtime._work_for_postprocess(pid, actor=actor)
    if expected_pptx is not None and expected_pptx != work["pptx"]:
        raise runtime.APIError(409, "invalid_state", "作品已更新，请重新打开预览。")
    native = work["mode"] == "edit"
    slide_files = [runtime._work_slide(work, i) for i in range(len(work["slidePaths"]))]
    version = deck_version_digest(slide_files)
    notes_data = runtime.project_notes(pid)
    notes_by_index = {item["index"]: item["text"] for item in notes_data.get("items") or []}
    slides = []
    for index, path in enumerate(slide_files):
        raw_bytes = path.read_bytes()
        tree = postprocess.svg_tree(raw_bytes)
        canvas_box = postprocess.canvas(tree)
        assign_edit_ids(tree)
        _sanitize_visual_tree(tree, native=native)
        serialized = etree.tostring(tree, encoding="unicode")
        serialized = _inline_icons_preserving_edit_id(runtime, path.parent.parent, serialized)
        serialized = runtime._embed_preview_images(path, serialized)
        slides.append({
            "index": index,
            "clientId": f"s{index}",
            "name": path.name,
            "version": delivery.digest(path),
            "canvas": {"x": canvas_box[0], "y": canvas_box[1], "width": canvas_box[2], "height": canvas_box[3]},
            "svg": serialized,
            "notes": notes_by_index.get(index, ""),
        })
    return {
        "projectId": work["id"],
        "title": work["title"],
        "pptx": work["pptx"],
        "mode": work["mode"],
        "native": native,
        "deckVersion": version,
        "slides": slides,
    }


def _detect_image_ext(data: bytes) -> str | None:
    if len(data) < 12:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _staging_root(jobs_dir: Path, pid: str) -> Path:
    if not pid or "/" in pid or "\\" in pid or pid.startswith("."):
        raise ValueError("作品标识无效。")
    root = jobs_dir / STAGING_DIR_NAME / pid
    root.mkdir(parents=True, exist_ok=True)
    if not delivery.inside(root, jobs_dir):
        raise ValueError("图片暂存路径无效。")
    return root


def save_staged_image(jobs_dir: Path, pid: str, filename: str, data: bytes) -> dict:
    """Validate and stage an uploaded replacement image outside published project directories."""
    if not data:
        raise ValueError("图片内容为空。")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("单张图片大小不能超过 20MB。")
    detected = _detect_image_ext(data)
    if not detected:
        raise ValueError("仅支持 PNG、JPG 或 WebP 图片。")
    ext = Path(filename or "").suffix.lower()
    if ext and ext not in IMAGE_MIME:
        raise ValueError("仅支持 PNG、JPG 或 WebP 图片。")
    token = f"img_{uuid.uuid4().hex[:24]}"
    folder = _staging_root(jobs_dir, pid)
    dest = folder / f"{token}{detected}"
    if not delivery.inside(dest, folder):
        raise ValueError("图片暂存路径无效。")
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(dest)
    return {
        "assetToken": token,
        "mime": IMAGE_MIME[detected],
        "size": len(data),
        "url": f"/api/projects/{quote(pid, safe='')}/editor/images/{token}",
    }


def resolve_staged_image(jobs_dir: Path, pid: str, token: str) -> tuple[Path, str]:
    """Locate a staged image by validated token."""
    if not isinstance(token, str) or not ASSET_TOKEN_RE.fullmatch(token):
        raise ValueError("图片标识无效。")
    folder = _staging_root(jobs_dir, pid)
    for ext, mime in IMAGE_MIME.items():
        cand = folder / f"{token}{ext}"
        if cand.is_file() and delivery.inside(cand, folder):
            return cand, mime
    raise FileNotFoundError("暂存图片不存在或已过期，请重新上传。")


# ---------------------------------------------------------------------------
# Affine transform helpers (2D 3x3 matrix represented as (a, b, c, d, e, f))
# ---------------------------------------------------------------------------

def _mat_mul(m1: tuple[float, ...], m2: tuple[float, ...]) -> tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _parse_transform(raw: str | None) -> tuple[float, ...]:
    mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not raw or not raw.strip():
        return mat
    for name, args_str in TRANSFORM_CMD_RE.findall(raw):
        cmd = name.lower()
        nums = [float(v) for v in re.split(r"[\s,]+", args_str.strip()) if v]
        if cmd == "translate" and len(nums) >= 1:
            tx = nums[0]
            ty = nums[1] if len(nums) >= 2 else 0.0
            op = (1.0, 0.0, 0.0, 1.0, tx, ty)
        elif cmd == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            op = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif cmd == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            rot = (cos_a, sin_a, -sin_a, cos_a, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                op = _mat_mul(_mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                op = rot
        elif cmd == "matrix" and len(nums) == 6:
            op = tuple(nums)
        else:
            raise ValueError(f"不支持的 SVG 变换：{name}")
        mat = _mat_mul(mat, op)
    return mat


def _format_transform(mat: tuple[float, ...]) -> str | None:
    """Emit canonical SVG transform (translate/scale/rotate) whenever shear is zero for svg_to_pptx compatibility."""
    a, b, c, d, e, f = mat
    eps = 1e-4
    if abs(b) < eps and abs(c) < eps:
        parts = []
        if abs(e) >= eps or abs(f) >= eps:
            parts.append(f"translate({_fmt_num(e)} {_fmt_num(f)})")
        if abs(a - 1.0) >= eps or abs(d - 1.0) >= eps:
            if abs(a - d) < eps:
                parts.append(f"scale({_fmt_num(a)})")
            else:
                parts.append(f"scale({_fmt_num(a)} {_fmt_num(d)})")
        return " ".join(parts) if parts else None
    if abs(a - d) < eps and abs(b + c) < eps:
        scale = math.hypot(a, b)
        if scale > eps:
            deg = math.degrees(math.atan2(b, a))
            parts = []
            if abs(e) >= eps or abs(f) >= eps:
                parts.append(f"translate({_fmt_num(e)} {_fmt_num(f)})")
            if abs(deg) >= 1e-3:
                parts.append(f"rotate({_fmt_num(deg)})")
            if abs(scale - 1.0) >= eps:
                parts.append(f"scale({_fmt_num(scale)})")
            return " ".join(parts) if parts else None
    return f"matrix({_fmt_num(a)} {_fmt_num(b)} {_fmt_num(c)} {_fmt_num(d)} {_fmt_num(e)} {_fmt_num(f)})"


def _apply_matrix_transform(node, left_mat: tuple[float, ...]) -> None:
    current = _parse_transform(node.get("transform"))
    combined = _mat_mul(left_mat, current)
    det = combined[0] * combined[3] - combined[1] * combined[2]
    if not math.isfinite(det) or abs(det) < 1e-4:
        raise ValueError("缩放变换比例过小或退化，无法应用。")
    formatted = _format_transform(combined)
    if formatted is None:
        node.attrib.pop("transform", None)
    else:
        node.set("transform", formatted)


# ---------------------------------------------------------------------------
# Clip-path geometry sync for rounded / framed images
# ---------------------------------------------------------------------------

def _exclusive_clip_shape(tree, node) -> etree._Element | None:
    """Return the single clipPath shape if it is referenced exclusively by node."""
    clip_val = (node.get("clip-path") or "").strip()
    if not clip_val:
        return None
    m = URL_REF_RE.fullmatch(clip_val)
    if not m:
        return None
    clip_id = m.group(1)
    ref_count = sum(1 for el in tree.iter() if isinstance(el.tag, str) and (el.get("clip-path") or "").strip() == clip_val)
    if ref_count != 1:
        return None
    for el in tree.iter(SVG + "clipPath"):
        if el.get("id") == clip_id:
            if (el.get("clipPathUnits") or "").strip() == "objectBoundingBox":
                return None
            shapes = [child for child in el if _local(child) in {"rect", "circle", "ellipse"}]
            if len(shapes) == 1:
                return shapes[0]
    return None


def _clone_clip_paths_for_duplicate(tree, clone, dx: float, dy: float) -> None:
    """Clone referenced <clipPath> elements so duplicated framed images move independently."""
    existing_ids = {el.get("id") for el in tree.iter() if isinstance(el.tag, str) and el.get("id")}
    defs = next((ch for ch in tree if _local(ch) == "defs"), None)
    clip_map: dict[str, str] = {}
    for el in clone.iter():
        if not isinstance(el.tag, str):
            continue
        clip_val = (el.get("clip-path") or "").strip()
        if not clip_val:
            continue
        m = URL_REF_RE.fullmatch(clip_val)
        if not m:
            continue
        old_id = m.group(1)
        if old_id in clip_map:
            el.set("clip-path", f"url(#{clip_map[old_id]})")
            continue
        src_clip = next((c for c in tree.iter(SVG + "clipPath") if c.get("id") == old_id), None)
        if src_clip is None or defs is None:
            continue
        new_id = f"{old_id}_{uuid.uuid4().hex[:6]}"
        while new_id in existing_ids:
            new_id += "x"
        existing_ids.add(new_id)
        clip_copy = copy.deepcopy(src_clip)
        clip_copy.set("id", new_id)
        if (clip_copy.get("clipPathUnits") or "").strip() != "objectBoundingBox":
            for child in clip_copy:
                if not _shift_basic_shape(child, dx, dy):
                    _apply_matrix_transform(child, (1.0, 0.0, 0.0, 1.0, dx, dy))
        defs.append(clip_copy)
        clip_map[old_id] = new_id
        el.set("clip-path", f"url(#{new_id})")


def _shift_basic_shape(node, dx: float, dy: float) -> bool:
    tag = _local(node)
    if node.get("transform"):
        return False
    if tag in {"rect", "image", "use"}:
        node.set("x", _fmt_num(_parse_num(node.get("x"), 0.0) + dx))
        node.set("y", _fmt_num(_parse_num(node.get("y"), 0.0) + dy))
        return True
    if tag in {"circle", "ellipse"}:
        node.set("cx", _fmt_num(_parse_num(node.get("cx"), 0.0) + dx))
        node.set("cy", _fmt_num(_parse_num(node.get("cy"), 0.0) + dy))
        return True
    if tag == "line":
        for k in ("x1", "x2"):
            node.set(k, _fmt_num(_parse_num(node.get(k), 0.0) + dx))
        for k in ("y1", "y2"):
            node.set(k, _fmt_num(_parse_num(node.get(k), 0.0) + dy))
        return True
    if tag == "text":
        if node.get("x") is not None or not any(ch.get("x") is not None for ch in node if _local(ch) == "tspan"):
            node.set("x", _fmt_num(_parse_num(node.get("x"), 0.0) + dx))
        if node.get("y") is not None or not any(ch.get("y") is not None for ch in node if _local(ch) == "tspan"):
            node.set("y", _fmt_num(_parse_num(node.get("y"), 0.0) + dy))
        for child in node:
            if _local(child) == "tspan":
                if child.get("x") is not None:
                    child.set("x", _fmt_num(_parse_num(child.get("x"), 0.0) + dx))
                if child.get("y") is not None:
                    child.set("y", _fmt_num(_parse_num(child.get("y"), 0.0) + dy))
        return True
    return False


# ---------------------------------------------------------------------------
# Text wrapping using PPT Master's text_measure when available
# ---------------------------------------------------------------------------

def _wrap_paragraphs(text: str, *, size: float, max_width: float, family: str, weight: str,
                     scripts_dir: Path | None = None) -> list[str]:
    paragraphs = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if max_width <= 20:
        return [p for p in paragraphs] or [""]
    wrap_fn = None
    if scripts_dir and scripts_dir.is_dir():
        try:
            if str(scripts_dir) not in sys.path:
                sys.path.insert(0, str(scripts_dir))
            from text_measure import wrap_text as _pm_wrap_text
            wrap_fn = _pm_wrap_text
        except Exception:
            wrap_fn = None
    lines: list[str] = []
    for para in paragraphs:
        if not para.strip():
            lines.append("")
            continue
        if wrap_fn is not None:
            try:
                wrapped, _, _ = wrap_fn(para, size=size, max_width=max_width, family=family, weight=weight)
                lines.extend(wrapped)
                continue
            except Exception:
                pass
        # Deterministic fallback width estimator (CJK ≈ 1.0em, Latin ≈ 0.56em)
        cur = ""
        cur_w = 0.0
        for ch in para:
            ch_w = size * (1.0 if ord(ch) > 127 else 0.56)
            if cur and cur_w + ch_w > max_width:
                lines.append(cur)
                cur = ch
                cur_w = ch_w
            else:
                cur += ch
                cur_w += ch_w
        if cur:
            lines.append(cur)
    return lines or [""]


def _extract_line_step(text_node, font_size: float, explicit_ratio: float | None) -> float:
    if explicit_ratio is not None:
        return max(font_size * 0.9, font_size * explicit_ratio)
    tspans = [ch for ch in text_node if _local(ch) == "tspan"]
    if len(tspans) >= 2:
        dy = _parse_num(tspans[1].get("dy"), 0.0)
        if dy > 1.0:
            return dy
        y0 = tspans[0].get("y")
        y1 = tspans[1].get("y")
        if y0 is not None and y1 is not None:
            diff = _parse_num(y1) - _parse_num(y0)
            if diff > 1.0:
                return diff
    return round(font_size * 1.35, 2)


def _apply_set_text(node, op: dict, scripts_dir: Path | None) -> None:
    text = op.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 4000:
        raise ValueError("文字内容须为 1 至 4000 字的非空文本。")
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in text):
        raise ValueError("文字包含不支持的控制字符。")
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "  ")
    wrap = bool(op.get("wrap"))
    max_width = _require_finite(op["maxWidth"], "文本框宽度", lo=20.0, hi=8000.0) if op.get("maxWidth") is not None else 0.0
    line_height = _require_finite(op["lineHeight"], "行距", lo=0.8, hi=4.0) if op.get("lineHeight") is not None else None

    tag = _local(node)
    if tag == "tspan" and "\n" not in normalized and not wrap:
        node.text = normalized
        return
    if tag == "tspan":
        parent = node.getparent()
        if parent is not None and _local(parent) == "text":
            node = parent
            tag = "text"
    if tag != "text":
        raise ValueError("只能对文本元素修改文字内容。")

    size = _parse_num(postprocess.inherited(node, "font-size", "16"), 16.0)
    family = postprocess.inherited(node, "font-family", "PingFang SC")
    weight = postprocess.inherited(node, "font-weight", "normal")
    lines = _wrap_paragraphs(normalized, size=size, max_width=max_width if wrap else 0.0,
                             family=family, weight=weight, scripts_dir=scripts_dir)

    existing_tspans = [ch for ch in node if _local(ch) == "tspan"]
    if len(lines) == 1 and not existing_tspans:
        node.text = lines[0]
        return
    if len(lines) == 1 and len(existing_tspans) == 1:
        node.text = None
        existing_tspans[0].text = lines[0]
        existing_tspans[0].tail = None
        return

    base_x = node.get("x")
    if base_x is None and existing_tspans:
        base_x = existing_tspans[0].get("x") or "0"
    if base_x is None:
        base_x = "0"
    base_y = None
    if node.get("y") is None and existing_tspans:
        base_y = existing_tspans[0].get("y")
    step_dy = _extract_line_step(node, size, line_height)
    template_attrs = {}
    if existing_tspans:
        for k, v in existing_tspans[0].attrib.items():
            if k not in {"x", "y", "dx", "dy", "id", EDIT_ID_ATTR} and not k.startswith(STUDIO_TEMP_PREFIX):
                template_attrs[k] = v

    node.text = None
    for ch in list(node):
        if _local(ch) == "tspan":
            node.remove(ch)

    for idx, line in enumerate(lines):
        tspan = etree.SubElement(node, SVG + "tspan")
        for k, v in template_attrs.items():
            tspan.set(k, v)
        tspan.set("x", str(base_x))
        if idx > 0:
            tspan.set("dy", _fmt_num(step_dy))
        else:
            if base_y is not None:
                tspan.set("y", str(base_y))
            tspan.set("dy", "0")
        tspan.text = line


def _find_image_target(node) -> etree._Element | None:
    if _local(node) == "image":
        return node
    if _local(node) == "g":
        imgs = [el for el in node.iter(SVG + "image")]
        if len(imgs) == 1:
            return imgs[0]
    return None


def _is_protected_descendant(node) -> bool:
    for elem in (node, *node.iterancestors()):
        if _protected_kind(elem) is not None and elem is not node:
            return True
    return False


def _ensure_unique_ids_in_clone(tree, clone) -> None:
    existing = {el.get("id") for el in tree.iter() if isinstance(el.tag, str) and el.get("id")}
    suffix = uuid.uuid4().hex[:6]
    for el in clone.iter():
        if not isinstance(el.tag, str):
            continue
        old_id = el.get("id")
        if old_id and old_id in existing:
            new_id = f"{old_id}_{suffix}"
            while new_id in existing:
                new_id += "x"
            el.set("id", new_id)
            existing.add(new_id)


def _apply_slide_ops(
    tree,
    ops: list[dict],
    *,
    jobs_dir: Path,
    pid: str,
    project_dir: Path,
    scripts_dir: Path | None,
    native: bool = False,
) -> None:
    if not isinstance(ops, list) or len(ops) > MAX_OPS_PER_SLIDE:
        raise ValueError("单页编辑指令数量超出限制。")
    index = assign_edit_ids(tree)
    images_dir = project_dir / "images"

    for op in ops:
        if not isinstance(op, dict):
            raise ValueError("编辑指令格式无效。")
        op_type = op.get("type")
        target_id = op.get("target")
        if not isinstance(target_id, str) or not EDIT_ID_RE.fullmatch(target_id):
            raise ValueError("目标元素标识无效。")
        node = index.get(target_id)
        if node is None:
            raise ValueError(f"找不到目标元素 {target_id}，请刷新后重试。")
        if _is_native_locked(node, native):
            raise ValueError("母版或锁定元素不可直接修改。")
        if _is_protected_descendant(node):
            raise ValueError("原生图表/表格内部子元素已保护，请整体移动或缩放。")

        if op_type == "set_text":
            _apply_set_text(node, op, scripts_dir)

        elif op_type == "set_style":
            attrs = op.get("attrs")
            if not isinstance(attrs, dict) or not attrs or len(attrs) > 20:
                raise ValueError("样式修改参数无效。")
            validated = {k: _validate_style_attr(k, v) for k, v in attrs.items()}
            _strip_inline_style(node, {k.lower() for k in validated})
            for k, v in validated.items():
                node.set(k, v)
            if _local(node) == "text":
                text_keys = {k for k in validated if k in TEXT_STYLE_INHERIT_ATTRS}
                if text_keys:
                    for ch in node:
                        if _local(ch) == "tspan":
                            _strip_inline_style(ch, text_keys)
                            for k in text_keys:
                                if ch.get(k) is not None:
                                    ch.set(k, validated[k])

        elif op_type == "move":
            dx = _require_finite(op.get("dx"), "水平位移", lo=-10000.0, hi=10000.0)
            dy = _require_finite(op.get("dy"), "垂直位移", lo=-10000.0, hi=10000.0)
            if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                continue
            clip_shape = _exclusive_clip_shape(tree, node) if _local(node) == "image" else None
            if _shift_basic_shape(node, dx, dy):
                if clip_shape is not None:
                    _shift_basic_shape(clip_shape, dx, dy)
            else:
                _apply_matrix_transform(node, (1.0, 0.0, 0.0, 1.0, dx, dy))

        elif op_type == "resize":
            tag = _local(node)
            has_direct_box = op.get("x") is not None and op.get("width") is not None and op.get("y") is not None and op.get("height") is not None
            if tag in {"rect", "image"} and has_direct_box and not node.get("transform"):
                x = _require_finite(op.get("x"), "X 坐标", lo=-10000.0, hi=10000.0)
                y = _require_finite(op.get("y"), "Y 坐标", lo=-10000.0, hi=10000.0)
                w = _require_finite(op.get("width"), "宽度", lo=2.0, hi=10000.0)
                h = _require_finite(op.get("height"), "高度", lo=2.0, hi=10000.0)
                node.set("x", _fmt_num(x))
                node.set("y", _fmt_num(y))
                node.set("width", _fmt_num(w))
                node.set("height", _fmt_num(h))
                clip_shape = _exclusive_clip_shape(tree, node) if tag == "image" else None
                if clip_shape is not None:
                    clip_tag = _local(clip_shape)
                    if clip_tag == "rect":
                        clip_shape.set("x", _fmt_num(x))
                        clip_shape.set("y", _fmt_num(y))
                        clip_shape.set("width", _fmt_num(w))
                        clip_shape.set("height", _fmt_num(h))
                    elif clip_tag == "ellipse":
                        clip_shape.set("cx", _fmt_num(x + w / 2.0))
                        clip_shape.set("cy", _fmt_num(y + h / 2.0))
                        clip_shape.set("rx", _fmt_num(w / 2.0))
                        clip_shape.set("ry", _fmt_num(h / 2.0))
                    elif clip_tag == "circle":
                        clip_shape.set("cx", _fmt_num(x + w / 2.0))
                        clip_shape.set("cy", _fmt_num(y + h / 2.0))
                        clip_shape.set("r", _fmt_num(min(w, h) / 2.0))
            elif tag == "ellipse" and has_direct_box and not node.get("transform"):
                x = _require_finite(op.get("x"), "X 坐标", lo=-10000.0, hi=10000.0)
                y = _require_finite(op.get("y"), "Y 坐标", lo=-10000.0, hi=10000.0)
                w = _require_finite(op.get("width"), "宽度", lo=2.0, hi=10000.0)
                h = _require_finite(op.get("height"), "高度", lo=2.0, hi=10000.0)
                node.set("cx", _fmt_num(x + w / 2.0))
                node.set("cy", _fmt_num(y + h / 2.0))
                node.set("rx", _fmt_num(w / 2.0))
                node.set("ry", _fmt_num(h / 2.0))
            elif tag == "circle" and has_direct_box and not node.get("transform"):
                x = _require_finite(op.get("x"), "X 坐标", lo=-10000.0, hi=10000.0)
                y = _require_finite(op.get("y"), "Y 坐标", lo=-10000.0, hi=10000.0)
                w = _require_finite(op.get("width"), "宽度", lo=2.0, hi=10000.0)
                h = _require_finite(op.get("height"), "高度", lo=2.0, hi=10000.0)
                r = min(w, h) / 2.0
                node.set("cx", _fmt_num(x + w / 2.0))
                node.set("cy", _fmt_num(y + h / 2.0))
                node.set("r", _fmt_num(r))
            elif tag == "text" and op.get("fontSize") is not None:
                fs = _require_finite(op.get("fontSize"), "字号", lo=1.0, hi=500.0)
                _strip_inline_style(node, {"font-size"})
                node.set("font-size", _fmt_num(fs))
                for ch in node:
                    if _local(ch) == "tspan":
                        _strip_inline_style(ch, {"font-size"})
                        if ch.get("font-size") is not None:
                            ch.set("font-size", _fmt_num(fs))
                if op.get("dx") is not None or op.get("dy") is not None:
                    dx = _require_finite(op.get("dx", 0.0), "水平位移", lo=-10000.0, hi=10000.0)
                    dy = _require_finite(op.get("dy", 0.0), "垂直位移", lo=-10000.0, hi=10000.0)
                    if not _shift_basic_shape(node, dx, dy):
                        _apply_matrix_transform(node, (1.0, 0.0, 0.0, 1.0, dx, dy))
            else:
                sx = _require_finite(op.get("sx", 1.0), "水平缩放", lo=0.05, hi=20.0)
                sy = _require_finite(op.get("sy", 1.0), "垂直缩放", lo=0.05, hi=20.0)
                ax = _require_finite(op.get("ax", 0.0), "锚点 X", lo=-10000.0, hi=10000.0)
                ay = _require_finite(op.get("ay", 0.0), "锚点 Y", lo=-10000.0, hi=10000.0)
                dx = _require_finite(op.get("dx", 0.0), "水平位移", lo=-10000.0, hi=10000.0)
                dy = _require_finite(op.get("dy", 0.0), "垂直位移", lo=-10000.0, hi=10000.0)
                mat = _mat_mul(
                    (1.0, 0.0, 0.0, 1.0, ax + dx, ay + dy),
                    _mat_mul((sx, 0.0, 0.0, sy, 0.0, 0.0), (1.0, 0.0, 0.0, 1.0, -ax, -ay)),
                )
                _apply_matrix_transform(node, mat)

        elif op_type == "replace_image":
            img_node = _find_image_target(node)
            if img_node is None:
                raise ValueError("所选对象不是图片元素。")
            token = op.get("assetToken")
            fit = op.get("fit") or "slice"
            if fit not in {"slice", "meet"}:
                raise ValueError("图片适配模式无效。")
            staged_path, _ = resolve_staged_image(jobs_dir, pid, token)
            images_dir.mkdir(parents=True, exist_ok=True)
            dest_name = f"edited_{token[-12:]}{staged_path.suffix.lower()}"
            dest = images_dir / dest_name
            if not delivery.inside(dest, images_dir):
                raise ValueError("图片目标路径无效。")
            shutil.copy2(staged_path, dest)
            img_node.attrib.pop(XLINK_HREF, None)
            img_node.set("href", f"../images/{dest_name}")
            img_node.set("preserveAspectRatio", f"xMidYMid {fit}")

        elif op_type == "reorder_layer":
            action = op.get("action")
            if action not in {"front", "back", "forward", "backward"}:
                raise ValueError("图层排序操作无效。")
            parent = node.getparent()
            if parent is None:
                continue
            siblings = [ch for ch in parent if _local(ch) not in NON_VISUAL_TAGS]
            if node not in siblings or len(siblings) < 2:
                continue
            pos = siblings.index(node)
            # Keep back layer above explicit full-canvas background role elements.
            min_idx = 0
            while min_idx < len(siblings) and (siblings[min_idx].get("data-pptx-role") or "").lower() == "background":
                if siblings[min_idx] is node:
                    break
                min_idx += 1
            if action == "front":
                parent.remove(node)
                parent.append(node)
            elif action == "back":
                anchor = siblings[min_idx]
                if anchor is not node:
                    parent.remove(node)
                    parent.insert(list(parent).index(anchor), node)
            elif action == "forward" and pos + 1 < len(siblings):
                nxt = siblings[pos + 1]
                parent.remove(node)
                parent.insert(list(parent).index(nxt) + 1, node)
            elif action == "backward" and pos > min_idx:
                prev = siblings[pos - 1]
                parent.remove(node)
                parent.insert(list(parent).index(prev), node)

        elif op_type == "duplicate":
            if _protected_kind(node) is not None:
                raise ValueError("原生图表或表格暂不支持直接复制。")
            new_id = op.get("newId")
            if not isinstance(new_id, str) or not EDIT_ID_RE.fullmatch(new_id) or new_id in index:
                raise ValueError("复制元素的新标识无效。")
            dx = _require_finite(op.get("dx", 20.0), "水平位移", lo=-10000.0, hi=10000.0)
            dy = _require_finite(op.get("dy", 20.0), "垂直位移", lo=-10000.0, hi=10000.0)
            parent = node.getparent()
            if parent is None:
                raise ValueError("无法复制根画布。")
            clone = copy.deepcopy(node)
            _ensure_unique_ids_in_clone(tree, clone)
            for desc in clone.iter():
                if isinstance(desc.tag, str):
                    desc.attrib.pop(EDIT_ID_ATTR, None)
            clone.set(EDIT_ID_ATTR, new_id)
            _clone_clip_paths_for_duplicate(tree, clone, dx, dy)
            if not _shift_basic_shape(clone, dx, dy):
                _apply_matrix_transform(clone, (1.0, 0.0, 0.0, 1.0, dx, dy))
            parent.insert(list(parent).index(node) + 1, clone)
            index[new_id] = clone

        elif op_type == "delete":
            parent = node.getparent()
            if parent is None:
                raise ValueError("不能删除根画布。")
            parent.remove(node)
            index.pop(target_id, None)

        else:
            raise ValueError(f"不支持的编辑操作：{op_type}")


def validate_transaction(payload: dict, slide_files: list[Path], *, native: bool = False) -> tuple[list[dict], dict[str, list[dict]]]:
    """Validate an incoming EditTransaction payload before submitting a postprocess job."""
    expected_version = deck_version_digest(slide_files)
    if payload.get("deckVersion") != expected_version:
        raise ValueError("作品内容已更新，请重新打开在线编辑。")

    existing_names = {p.name for p in slide_files}
    page_plan = payload.get("pagePlan")
    if page_plan is None:
        page_plan = [{"op": "keep", "source": p.name, "clientId": f"s{i}"} for i, p in enumerate(slide_files)]
    if not isinstance(page_plan, list) or not 1 <= len(page_plan) <= MAX_SLIDES:
        raise ValueError("作品至少需要保留 1 页幻灯片。")

    seen_client_ids = set()
    normalized_plan = []
    for entry in page_plan:
        if not isinstance(entry, dict):
            raise ValueError("页面编排格式无效。")
        op = entry.get("op")
        source = entry.get("source")
        cid = entry.get("clientId")
        if op not in {"keep", "duplicate"}:
            raise ValueError("不支持的页面编排操作。")
        if not isinstance(source, str) or source not in existing_names:
            raise ValueError("页面编排引用了不存在的幻灯片。")
        if not isinstance(cid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", cid) or cid in seen_client_ids:
            raise ValueError("页面编排标识无效或重复。")
        seen_client_ids.add(cid)
        normalized_plan.append({"op": op, "source": source, "clientId": cid})

    slide_ops = payload.get("slideOps") or {}
    if not isinstance(slide_ops, dict):
        raise ValueError("页面编辑指令必须为对象。")
    total_ops = 0
    normalized_ops: dict[str, list[dict]] = {}
    for cid, ops in slide_ops.items():
        if cid not in seen_client_ids:
            raise ValueError("编辑指令指向了已删除或不存在的页面。")
        if not isinstance(ops, list):
            raise ValueError("页面编辑指令须为数组。")
        if ops:
            total_ops += len(ops)
            if len(ops) > MAX_OPS_PER_SLIDE or total_ops > MAX_TOTAL_OPS:
                raise ValueError("单次提交的编辑操作过多，请分批保存。")
            normalized_ops[cid] = ops

    order_changed = [item["source"] for item in normalized_plan] != [p.name for p in slide_files] or any(
        item["op"] == "duplicate" for item in normalized_plan
    )
    if not order_changed and not normalized_ops:
        raise ValueError("尚未对作品做出任何修改。")
    return normalized_plan, normalized_ops


def _extract_slug(filename: str) -> str:
    stem = Path(filename).stem
    m = re.match(r"^slide_\d+(?:_(.+))?$", stem)
    slug = (m.group(1) if m and m.group(1) else stem).strip("_")
    slug = re.sub(r"[^A-Za-z0-9_\u4e00-\u9fff-]", "_", slug)[:48].strip("_")
    return slug or "page"


def _sync_animations_json(project_dir: Path, rename_map: list[tuple[str, str]]) -> None:
    anim_path = project_dir / "animations.json"
    if not anim_path.is_file() or not delivery.inside(anim_path, project_dir):
        return
    try:
        data = json.loads(anim_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    slides_cfg = data.get("slides")
    if isinstance(slides_cfg, dict):
        new_slides = {}
        for old_name, new_name in rename_map:
            old_stem, new_stem = Path(old_name).stem, Path(new_name).stem
            if old_stem in slides_cfg:
                new_slides[new_stem] = copy.deepcopy(slides_cfg[old_stem])
            elif old_name in slides_cfg:
                new_slides[new_stem] = copy.deepcopy(slides_cfg[old_name])
        data["slides"] = new_slides
        anim_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_visual_edit_standard(
    project_dir: Path,
    page_plan: list[dict],
    slide_ops: dict[str, list[dict]],
    *,
    jobs_dir: Path,
    pid: str,
    scripts_dir: Path | None,
) -> list[Path]:
    """Apply page plan and per-slide operations to a copied standard project workspace."""
    svg_dir = project_dir / "svg_output"
    notes_dir = project_dir / "notes"
    audio_dir = project_dir / "audio"

    orig_pages = delivery.preview_pages(svg_dir)
    orig_svgs = {p.name: p.read_bytes() for p in orig_pages}
    orig_index_by_name = {p.name: i for i, p in enumerate(orig_pages)}
    orig_notes = {}
    orig_notes_by_idx = {}
    if notes_dir.is_dir():
        note_files = sorted(
            (p for p in notes_dir.glob("*.md") if p.name != "total.md" and p.is_file()),
            key=lambda item: [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", item.name)],
        )
        for i, p in enumerate(note_files):
            body = p.read_text(encoding="utf-8", errors="replace")
            orig_notes[p.stem] = body
            orig_notes_by_idx[i] = body
    orig_audio: dict[str, list[tuple[str, bytes]]] = {}
    if audio_dir.is_dir():
        for p in audio_dir.iterdir():
            if p.is_file() and p.suffix.lower() in {".mp3", ".wav", ".m4a", ".srt"} and p.name != "total.srt":
                orig_audio.setdefault(p.stem, []).append((p.suffix.lower(), p.read_bytes()))

    # Clear previous svg_output / notes / audio files cleanly before re-materializing in new order.
    for old_svg in svg_dir.glob("*.svg"):
        old_svg.unlink()
    if notes_dir.is_dir():
        for old_note in notes_dir.glob("*.md"):
            if old_note.name != "total.md":
                old_note.unlink()
    if audio_dir.is_dir():
        for old_audio in audio_dir.iterdir():
            if old_audio.is_file() and (
                old_audio.suffix.lower() in {".mp3", ".wav", ".m4a", ".srt"}
                or old_audio.name in {"manifest.json", "total.srt"}
            ):
                old_audio.unlink()

    width = max(2, len(str(len(page_plan))))
    written_paths: list[Path] = []
    rename_map: list[tuple[str, str]] = []
    total_notes_sections: list[str] = []
    any_notes = False

    for idx, item in enumerate(page_plan, start=1):
        src_name = item["source"]
        cid = item["clientId"]
        raw_bytes = orig_svgs.get(src_name)
        if raw_bytes is None:
            raise ValueError(f"找不到源页面 {src_name}。")

        tree = postprocess.svg_tree(raw_bytes)
        ops = slide_ops.get(cid) or []
        if ops:
            _apply_slide_ops(
                tree, ops,
                jobs_dir=jobs_dir, pid=pid, project_dir=project_dir, scripts_dir=scripts_dir, native=False,
            )
        strip_editor_markers(tree)
        if not delivery.svg_has_page_content(tree):
            raise ValueError(f"第 {idx} 页编辑后没有可保留的幻灯片内容，无法保存空白页。")

        slug = _extract_slug(src_name)
        if item["op"] == "duplicate" and not slug.endswith("_copy"):
            slug = f"{slug}_copy"
        new_name = f"slide_{idx:0{width}d}_{slug}.svg"
        new_path = svg_dir / new_name
        if not delivery.inside(new_path, svg_dir):
            raise ValueError("页面输出路径无效。")
        new_path.write_bytes(etree.tostring(tree, encoding="utf-8", xml_declaration=False))
        written_paths.append(new_path)
        rename_map.append((src_name, new_name))

        old_stem, new_stem = Path(src_name).stem, new_path.stem
        src_idx = orig_index_by_name.get(src_name)
        note_text = orig_notes.get(old_stem)
        if note_text is None and src_idx is not None and len(orig_notes_by_idx) == len(orig_pages):
            note_text = orig_notes_by_idx.get(src_idx)
        if note_text is not None and notes_dir.is_dir():
            any_notes = True
            (notes_dir / f"{new_stem}.md").write_text(note_text, encoding="utf-8")
            total_notes_sections.append(f"## Slide {idx}\n\n{note_text.strip()}\n")
        else:
            total_notes_sections.append(f"## Slide {idx}\n\n\n")
        if old_stem in orig_audio and audio_dir.is_dir():
            for ext, blob in orig_audio[old_stem]:
                (audio_dir / f"{new_stem}{ext}").write_bytes(blob)

    if any_notes and notes_dir.is_dir() and (notes_dir / "total.md").is_file():
        (notes_dir / "total.md").write_text("\n".join(total_notes_sections), encoding="utf-8")

    _sync_animations_json(project_dir, rename_map)

    # Invalidate stale quality report and svg_final cache so reexport builds from edited svg_output.
    stale_report = project_dir / "validation/svg_quality_report.json"
    if stale_report.is_file():
        stale_report.unlink()
    stale_final = project_dir / "svg_final"
    if stale_final.is_dir() and delivery.inside(stale_final, project_dir):
        shutil.rmtree(stale_final)

    return written_paths


def _shape_ref_for_node(node) -> str | None:
    for parent in (node, *node.iterancestors(SVG + "g")):
        if ref := parent.get("data-pptx-source-ref"):
            return ref if ref.startswith("slide:") else None
        if parent.get("data-pptx-shape-scope") == "slide" and (shape := parent.get("data-pptx-shape-id")):
            return f"slide:{shape}"
    return None


def _remap_native_ops(preview_tree, authoring_tree, ops: list[dict]) -> list[dict]:
    """Translate preview data-edit-id targets to authoring-svg-flat data-edit-id targets via shape ref & local order."""
    p_index = assign_edit_ids(preview_tree)
    a_index = assign_edit_ids(authoring_tree)

    def group_signatures(idx_map):
        groups: dict[tuple[str, str], list[str]] = {}
        for eid, el in idx_map.items():
            ref = _shape_ref_for_node(el)
            if not ref:
                continue
            groups.setdefault((ref, _local(el)), []).append(eid)
        return groups

    p_groups = group_signatures(p_index)
    a_groups = group_signatures(a_index)
    id_map: dict[str, str] = {}
    for key, p_eids in p_groups.items():
        a_eids = a_groups.get(key)
        if a_eids and len(p_eids) == len(a_eids):
            for pe, ae in zip(p_eids, a_eids):
                id_map[pe] = ae

    remapped = []
    for op in ops:
        target = op.get("target")
        if target in id_map:
            remapped.append({**op, "target": id_map[target]})
        elif isinstance(target, str) and target.startswith("_dup_"):
            remapped.append(dict(op))
        else:
            raise ValueError("所选原稿对象无法在保真工作区中唯一匹配，请刷新后重试。")
    return remapped


def apply_visual_edit_native(
    source_pptx: Path,
    project_dir: Path,
    workspace: Path,
    page_plan: list[dict],
    slide_ops: dict[str, list[dict]],
    *,
    jobs_dir: Path,
    pid: str,
    python: Path,
    scripts_dir: Path,
    run_tool,
) -> Path:
    """Apply multi-page visual edits to a native (round-trip) project while preserving untouched slides."""
    svg_dir = project_dir / "svg_output"
    orig_preview_slides = delivery.preview_pages(svg_dir)
    preview_by_name = {p.name: (idx, p.read_bytes()) for idx, p in enumerate(orig_preview_slides)}

    run_tool([str(python), str(scripts_dir / "pptx_to_svg.py"), str(source_pptx), "-o", str(workspace),
              "--inheritance-mode", "both", "--roundtrip", "--keep-hidden"], "checking")
    authoring_dir = workspace / "authoring-svg-flat"
    authoring_slides = delivery.preview_pages(authoring_dir)
    if len(authoring_slides) != len(orig_preview_slides):
        raise ValueError("原稿页序与预览不一致。")

    order_changed = [item["source"] for item in page_plan] != [p.name for p in orig_preview_slides] or any(
        item["op"] == "duplicate" for item in page_plan
    )
    plan_entries = []
    used_authoring_names = set()

    for out_idx, item in enumerate(page_plan, start=1):
        src_name = item["source"]
        cid = item["clientId"]
        src_zero_idx, preview_bytes = preview_by_name[src_name]
        auth_src = authoring_slides[src_zero_idx]
        ops = slide_ops.get(cid) or []

        if item["op"] == "duplicate" or auth_src.name in used_authoring_names:
            target_auth_name = f"slide_{out_idx:02d}_copy_{cid}.svg"
            target_auth_path = authoring_dir / target_auth_name
            shutil.copy2(auth_src, target_auth_path)
        else:
            target_auth_name = auth_src.name
            target_auth_path = auth_src
        used_authoring_names.add(target_auth_name)

        if ops:
            p_tree = postprocess.svg_tree(preview_bytes)
            a_tree = postprocess.svg_tree(target_auth_path.read_bytes())
            mapped_ops = _remap_native_ops(p_tree, a_tree, ops)
            _apply_slide_ops(
                a_tree, mapped_ops,
                jobs_dir=jobs_dir, pid=pid, project_dir=workspace, scripts_dir=scripts_dir, native=True,
            )
            strip_editor_markers(a_tree)
            target_auth_path.write_bytes(etree.tostring(a_tree, encoding="utf-8", xml_declaration=False))

        plan_entries.append({"source_slide": src_zero_idx + 1, "svg": target_auth_name})

    if order_changed:
        (workspace / "page_plan.json").write_text(
            json.dumps({"schema": "ppt-master.roundtrip-page-plan.v1", "pages": plan_entries},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    run_tool([str(python), str(scripts_dir / "svg_quality_checker.py"), str(workspace), "--roundtrip", "--json"], "checking")
    output = project_dir / "exports" / f"{project_dir.name}.pptx"
    run_tool([str(python), str(scripts_dir / "svg_to_pptx.py"), str(workspace), "--roundtrip", "--native-charts-and-tables",
              "-o", str(output)], "exporting")

    # Refresh preview SVGs from the exported PPTX so published preview matches the real deck 1:1.
    readback = workspace.parent / "native-readback"
    run_tool([str(python), str(scripts_dir / "pptx_to_svg.py"), str(output), "-o", str(readback),
              "--embed-images", "--inheritance-mode", "flat", "--keep-hidden"], "checking",
             limit=max(120, len(page_plan) * 15))
    rebuilt_slides = delivery.preview_pages(readback / "svg")
    if len(rebuilt_slides) != len(page_plan):
        raise ValueError("精修成品的页数与编辑计划不一致。")
    for old_svg in svg_dir.glob("*.svg"):
        old_svg.unlink()
    width = max(2, len(str(len(rebuilt_slides))))
    for idx, src_svg in enumerate(rebuilt_slides, start=1):
        if not delivery.is_svg_page(src_svg):
            raise ValueError(f"第 {idx} 页导回预览后没有可交付的幻灯片内容。")
        shutil.copyfile(src_svg, svg_dir / f"slide_{idx:0{width}d}.svg")
    return output
