"""Deterministic pre-export SVG & notes sanitizer and per-slide fallback renderer.

Repairs malformed XML, illegal XML 1.0 control characters, mismatched image formats,
unsupported SVG constructs, and forbidden matrix() transforms so svg_to_pptx.py
never aborts an entire deck over fixable authoring/editor quirks.

Invariant: valid, clean SVGs are returned byte-for-byte unchanged so visual-review
hashes and svg_quality_report fingerprints stay intact.
"""

from __future__ import annotations

import logging
import math
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

from lxml import etree
from PIL import Image, ImageOps

from services import delivery

SVG_NS = "http://www.w3.org/2000/svg"
SVG = f"{{{SVG_NS}}}"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"

_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_BARE_AMP_RE = re.compile(r"&(?!(?:#\d+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9._-]*);)")
_MATRIX_RE = re.compile(
    r"^\s*matrix\(\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)"
    r"[\s,]+([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*\)\s*$"
)
_GEOM_ATTRS = frozenset({
    "x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry",
    "width", "height", "dx", "dy", "stroke-width", "opacity", "fill-opacity", "stroke-opacity",
})
_NON_CANONICAL_NUM_RE = re.compile(r"^\s*(\+|[+-]?\d+\.(?:$)|[+-]?(?:\d+(?:\.\d*)?|\.\d+)[eE][+-]?\d+)")
_LEN_UNIT_RE = re.compile(r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*(px|pt|em|rem|pc|cm|mm|in)\s*$", re.IGNORECASE)
_UNIT_SCALE = {"px": 1.0, "pt": 4.0 / 3.0, "pc": 16.0, "em": 16.0, "rem": 16.0, "in": 96.0, "cm": 96.0 / 2.54, "mm": 96.0 / 25.4}
_SUPPORTED_IMAGE_FORMATS = {"PNG": ".png", "JPEG": ".jpg"}


def strip_illegal_xml(text: str) -> str:
    """Remove characters forbidden by XML 1.0 (control chars, surrogates, FFFE/FFFF)."""
    if not isinstance(text, str):
        return text
    return _ILLEGAL_XML_RE.sub("", text)


def _fmt_num(val: float) -> str:
    if not math.isfinite(val):
        return "0"
    if abs(val) < 1e-6:
        return "0"
    rounded = round(val, 3)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.3f}".rstrip("0").rstrip(".")


def _local(el) -> str:
    if not isinstance(el.tag, str):
        return ""
    return el.tag.rsplit("}", 1)[-1]


def _canonicalize_matrix(transform: str) -> str | None:
    """Convert pure translate/scale/rotate matrix(...) into canonical SVG transform."""
    match = _MATRIX_RE.match(transform or "")
    if not match:
        return None
    a, b, c, d, e, f = (float(x) for x in match.groups())
    if not all(math.isfinite(v) for v in (a, b, c, d, e, f)):
        return ""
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
        return " ".join(parts)
    # Pure rotation (possibly with uniform scale and translation)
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
            return " ".join(parts)
    return None


def _ensure_safe_local_image(project_dir: Path, rel_href: str) -> tuple[str | None, bool]:
    """Verify local image exists and matches its extension; transcode mismatched/WebP/TIFF to PNG."""
    parsed = urlsplit(rel_href)
    if parsed.scheme or parsed.netloc:
        return None, False
    cleaned = unquote(parsed.path).lstrip("/")
    rel = cleaned.removeprefix("../").removeprefix("./")
    if not rel.startswith("images/"):
        return rel_href, False
    images_dir = project_dir / "images"
    asset = project_dir / rel
    if not asset.is_file() or not delivery.inside(asset, images_dir):
        return None, False
    try:
        with Image.open(asset) as img:
            fmt = (img.format or "").upper()
            ext = asset.suffix.lower()
            ext_matches = (
                (fmt == "PNG" and ext == ".png")
                or (fmt == "JPEG" and ext in {".jpg", ".jpeg"})
            )
            if ext_matches:
                return rel_href, False
            # Transcode mismatched extension or WebP/GIF/BMP/TIFF into a verified PNG sibling.
            safe_name = f"{asset.stem}_sanitized.png"
            target = images_dir / safe_name
            if not target.is_file():
                transposed = ImageOps.exif_transpose(img)
                has_alpha = transposed.mode in {"RGBA", "LA"} or (
                    transposed.mode == "P" and "transparency" in transposed.info
                )
                transposed.convert("RGBA" if has_alpha else "RGB").save(target, format="PNG")
            return f"../images/{safe_name}", True
    except (OSError, ValueError, Image.DecompressionBombError):
        return None, False


def _replace_broken_image(el) -> None:
    """Replace an unresolvable/external <image> with a subtle placeholder rect."""
    parent = el.getparent()
    if parent is None:
        return
    rect = etree.Element(SVG + "rect")
    for attr in ("x", "y", "width", "height", "rx", "ry", "transform", "opacity", "id"):
        if el.get(attr) is not None:
            rect.set(attr, el.get(attr))
    rect.set("fill", "#E5E7EB")
    rect.set("stroke", "#CBD5E1")
    rect.set("stroke-width", "1")
    idx = list(parent).index(el)
    parent.remove(el)
    parent.insert(idx, rect)


def sanitize_svg_bytes(
    raw: bytes,
    *,
    project_dir: Path | None = None,
    aggressive: bool = False,
) -> tuple[bytes, bool, list[str]]:
    """Sanitize one SVG payload. Returns (bytes, changed, warnings)."""
    warnings: list[str] = []
    text = raw.decode("utf-8", errors="replace")
    original_text = text

    if text.startswith("\ufeff"):
        text = text.lstrip("\ufeff")
    cleaned = strip_illegal_xml(text)
    if cleaned != text:
        warnings.append("stripped illegal XML 1.0 control characters")
        text = cleaned

    fixed_amp = _BARE_AMP_RE.sub("&amp;", text)
    if fixed_amp != text:
        warnings.append("escaped bare ampersands in SVG")
        text = fixed_amp

    tree_changed = text != original_text
    try:
        root = etree.fromstring(
            text.encode("utf-8"),
            etree.XMLParser(resolve_entities=False, no_network=True),
        )
    except etree.XMLSyntaxError:
        try:
            root = etree.fromstring(
                text.encode("utf-8"),
                etree.XMLParser(resolve_entities=False, no_network=True, recover=True),
            )
            if root is None or _local(root) != "svg":
                return raw, False, ["unrecoverable SVG XML syntax error"]
            tree_changed = True
            warnings.append("recovered malformed SVG XML structure")
        except etree.XMLSyntaxError:
            return raw, False, ["unrecoverable SVG XML syntax error"]

    if _local(root) != "svg":
        return raw, False, ["root element is not <svg>"]

    # Ensure valid viewBox on root when aggressive or malformed.
    vb = (root.get("viewBox") or "").strip()
    if vb:
        parts = re.split(r"[\s,]+", vb)
        if len(parts) == 4:
            try:
                vx, vy, vw, vh = (float(p) for p in parts)
                if not all(math.isfinite(v) for v in (vx, vy, vw, vh)) or vw <= 0 or vh <= 0:
                    raise ValueError
                if aggressive and (abs(vx) > 1e-6 or abs(vy) > 1e-6):
                    root.set("viewBox", f"0 0 {_fmt_num(vw)} {_fmt_num(vh)}")
                    tree_changed = True
                    warnings.append("normalized non-zero viewBox origin")
            except ValueError:
                root.set("viewBox", "0 0 1280 720")
                tree_changed = True
                warnings.append("repaired invalid viewBox")
    elif aggressive:
        w = (root.get("width") or "1280").strip().removesuffix("px")
        h = (root.get("height") or "720").strip().removesuffix("px")
        try:
            wf, hf = float(w), float(h)
            if not (1 <= wf <= 8000 and 1 <= hf <= 8000):
                wf, hf = 1280.0, 720.0
        except ValueError:
            wf, hf = 1280.0, 720.0
        root.set("viewBox", f"0 0 {_fmt_num(wf)} {_fmt_num(hf)}")
        tree_changed = True

    # Collect valid gradient IDs (with >= 2 stops) if aggressive.
    removed_gradients: dict[str, str] = {}
    if aggressive:
        for el in list(root.iter()):
            tag = _local(el)
            if tag == "mask":
                parent = el.getparent()
                if parent is not None:
                    parent.remove(el)
                    tree_changed = True
                    warnings.append("stripped unsupported <mask>")
            elif tag in {"linearGradient", "radialGradient"}:
                for bad_attr in ("gradientTransform", "spreadMethod"):
                    if bad_attr in el.attrib:
                        el.attrib.pop(bad_attr, None)
                        tree_changed = True
                if el.get("gradientUnits") == "userSpaceOnUse":
                    el.attrib.pop("gradientUnits", None)
                    tree_changed = True
                stops = [ch for ch in el if _local(ch) == "stop"]
                if len(stops) < 2:
                    gid = el.get("id")
                    fallback_color = stops[0].get("stop-color") if stops else "#CBD5E1"
                    if gid:
                        removed_gradients[gid] = fallback_color or "#CBD5E1"
                    parent = el.getparent()
                    if parent is not None:
                        parent.remove(el)
                        tree_changed = True
            elif tag == "filter":
                if el.get("primitiveUnits") == "objectBoundingBox":
                    el.attrib.pop("primitiveUnits", None)
                    tree_changed = True
                for ch in el:
                    if _local(ch) == "feDropShadow" and ch.get("flood-opacity") is None:
                        ch.set("flood-opacity", "0.15")
                        tree_changed = True

    for el in list(root.iter()):
        tag = _local(el)
        if not tag:
            continue

        # 1. Canonicalize transform="matrix(...)" so svg_to_pptx never rejects Visual Editor resizes.
        if (tr := el.get("transform")) and "matrix(" in tr:
            canonical = _canonicalize_matrix(tr)
            if canonical is not None:
                if canonical:
                    el.set("transform", canonical)
                else:
                    el.attrib.pop("transform", None)
                tree_changed = True

        # 2. Deduplicate href + xlink:href on <image> / <feImage>.
        if tag in {"image", "feImage"}:
            if "href" in el.attrib and XLINK_HREF in el.attrib:
                primary = (el.get("href") or "").strip() or (el.get(XLINK_HREF) or "").strip()
                el.attrib.pop(XLINK_HREF, None)
                if primary:
                    el.set("href", primary)
                tree_changed = True
            attr = "href" if "href" in el.attrib else (XLINK_HREF if XLINK_HREF in el.attrib else None)
            href = (el.get(attr) or "").strip() if attr else ""
            if tag == "image" and project_dir is not None and href and not href.startswith(("data:", "#")):
                safe_href, replaced = _ensure_safe_local_image(project_dir, href)
                if safe_href is None:
                    if aggressive:
                        _replace_broken_image(el)
                        tree_changed = True
                        warnings.append(f"replaced unresolvable image {href[:60]}")
                        continue
                elif replaced and attr:
                    el.set(attr, safe_href)
                    tree_changed = True
                    warnings.append(f"transcoded image to verified PNG: {safe_href}")

        # 3. Clamp extreme font-size & letter-spacing.
        if (fs := el.get("font-size")) is not None:
            raw_fs = fs.strip()
            m_unit = _LEN_UNIT_RE.match(raw_fs)
            if m_unit:
                val = float(m_unit.group(1)) * _UNIT_SCALE.get(m_unit.group(2).lower(), 1.0)
                clamped = max(1.5, min(4000.0, val))
                if m_unit.group(2).lower() != "px" or clamped != val:
                    el.set("font-size", _fmt_num(clamped))
                    tree_changed = True
            else:
                try:
                    val = float(raw_fs)
                    if not math.isfinite(val) or val < 1.5 or val > 4000.0:
                        el.set("font-size", _fmt_num(max(1.5, min(4000.0, val if math.isfinite(val) else 14.0))))
                        tree_changed = True
                except ValueError:
                    if aggressive:
                        el.set("font-size", "14")
                        tree_changed = True

        if aggressive and (ls := el.get("letter-spacing")) is not None:
            try:
                val = float(ls.strip().removesuffix("px"))
                if not math.isfinite(val) or val < -2.0 or val > 40.0:
                    el.set("letter-spacing", _fmt_num(max(-2.0, min(40.0, val if math.isfinite(val) else 0.0))))
                    tree_changed = True
            except ValueError:
                el.attrib.pop("letter-spacing", None)
                tree_changed = True

        # 4. Canonicalize non-standard numeric geometry attributes (+10, 1e-5, 10., pt units).
        if aggressive:
            for attr in _GEOM_ATTRS:
                val = el.get(attr)
                if val is None:
                    continue
                if _NON_CANONICAL_NUM_RE.match(val):
                    try:
                        el.set(attr, _fmt_num(float(val.strip())))
                        tree_changed = True
                    except ValueError:
                        pass
                elif m_unit := _LEN_UNIT_RE.match(val):
                    if m_unit.group(2).lower() != "px":
                        px = float(m_unit.group(1)) * _UNIT_SCALE.get(m_unit.group(2).lower(), 1.0)
                        el.set(attr, _fmt_num(px))
                        tree_changed = True
            if "mask" in el.attrib:
                el.attrib.pop("mask", None)
                tree_changed = True
            if tag in {"g", "ellipse", "circle"} and "filter" in el.attrib:
                el.attrib.pop("filter", None)
                tree_changed = True
            for paint_attr in ("fill", "stroke"):
                pval = (el.get(paint_attr) or "").strip()
                if pval.startswith("url(#") and pval.endswith(")"):
                    ref_id = pval[5:-1]
                    if ref_id in removed_gradients:
                        el.set(paint_attr, removed_gradients[ref_id])
                        tree_changed = True
            if tag == "use" and el.get("data-icon") and project_dir is not None:
                icon_name = el.get("data-icon") or ""
                if "/" in icon_name:
                    icon_file = project_dir / "icons" / (icon_name + ".svg")
                    if not icon_file.is_file():
                        parent = el.getparent()
                        if parent is not None:
                            parent.remove(el)
                            tree_changed = True
                            warnings.append(f"removed missing icon reference {icon_name}")

    if not tree_changed:
        return raw, False, warnings

    out = etree.tostring(root, encoding="utf-8", xml_declaration=False)
    return out, True, warnings


def sanitize_notes(project_dir: Path) -> list[str]:
    """Strip illegal XML 1.0 control characters from notes/total.md and notes/*.md."""
    warnings: list[str] = []
    notes_dir = project_dir / "notes"
    if not notes_dir.is_dir() or not delivery.inside(notes_dir, project_dir):
        return warnings
    for path in sorted(notes_dir.glob("*.md")):
        if not path.is_file() or not delivery.inside(path, notes_dir):
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        cleaned = strip_illegal_xml(raw)
        if cleaned != raw:
            path.write_text(cleaned, encoding="utf-8")
            warnings.append(f"cleaned control characters in notes/{path.name}")
    return warnings


def sanitize_project(
    project_dir: Path,
    *,
    aggressive: bool = False,
    preserve_preview_fn=None,
) -> tuple[list[Path], list[str]]:
    """Sanitize all slides and notes in a project workspace."""
    changed_slides: list[Path] = []
    all_warnings: list[str] = []
    all_warnings.extend(sanitize_notes(project_dir))
    svg_dir = project_dir / "svg_output"
    if not svg_dir.is_dir() or not delivery.inside(svg_dir, project_dir):
        return changed_slides, all_warnings
    for slide in delivery.preview_pages(svg_dir):
        if not slide.is_file() or not delivery.inside(slide, svg_dir):
            continue
        raw = slide.read_bytes()
        sanitized, changed, warns = sanitize_svg_bytes(raw, project_dir=project_dir, aggressive=aggressive)
        all_warnings.extend(f"{slide.name}: {w}" for w in warns)
        if changed and sanitized != raw:
            slide.write_bytes(sanitized)
            changed_slides.append(slide)
            if preserve_preview_fn is not None:
                preserve_preview_fn(slide)
    return changed_slides, all_warnings


def rasterize_slide_fallback(slide_path: Path, project_dir: Path, runtime=None) -> bool:
    """Tier-3 guaranteed fallback: render a single failing SVG to a crisp PNG slide."""
    try:
        from engine_core import fidelity
        work = project_dir.parent.parent
        rel_proj = project_dir.relative_to(work)
        _, inlined_svg = fidelity._render_input(work, rel_proj, slide_path.name)
        with tempfile.TemporaryDirectory(prefix=".slide-fallback-", dir=project_dir) as scratch:
            png_bytes = fidelity._render(runtime, Path(scratch), [inlined_svg])[0]
        width, height = 1280, 720
        try:
            root = etree.fromstring(slide_path.read_bytes(), etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
            if vb := (root.get("viewBox") or "").strip():
                parts = re.split(r"[\s,]+", vb)
                if len(parts) == 4:
                    width, height = max(1, round(float(parts[2]))), max(1, round(float(parts[3])))
        except Exception:
            pass
        images_dir = project_dir / "images"
        images_dir.mkdir(exist_ok=True)
        png_name = f"_studio_fallback_{slide_path.stem}.png"
        (images_dir / png_name).write_bytes(png_bytes)
        fallback_svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}">'
            f'<image x="0" y="0" width="{width}" height="{height}" '
            f'href="../images/{png_name}" preserveAspectRatio="none"/>'
            f'</svg>\n'
        )
        slide_path.write_text(fallback_svg, encoding="utf-8")
        logging.warning("Tier-3 raster fallback applied to slide %s", slide_path.name)
        return True
    except Exception:
        logging.warning("Tier-3 raster fallback failed for %s", slide_path.name, exc_info=True)
        return False
