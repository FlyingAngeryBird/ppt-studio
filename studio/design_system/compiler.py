"""Compile semantic slide blueprints to canonical, flat, editable SVG."""

import base64
import io
import json
import re
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageOps

from config import PM_ROOT
from design_system.themes import THEMES
from design_system.typesetting import FAMILY, Typesetter

WIDTH, HEIGHT = 1280, 720
MARGIN = 72
GAP = 22
_ILLEGAL_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_safe(value):
    return _ILLEGAL_XML.sub("", value) if isinstance(value, str) else value


@lru_cache(maxsize=4)
def upstream(pm_root):
    scripts = str(pm_root / "skills/ppt-master/scripts")
    if scripts not in sys.path:
        sys.path.append(scripts)
    import text_measure
    from compact_svg_styles import compact_svg_style_tree
    from pptx_to_svg.normalized_chart_svg import SeriesVisualStyle, render_normalized_chart_svg
    from svg_to_pptx.native_objects import stamp_native_fallback_baseline

    return (Typesetter(text_measure.measure_text, text_measure._protected_units, text_measure.split_project_text_clusters),
            SeriesVisualStyle, render_normalized_chart_svg, stamp_native_fallback_baseline, compact_svg_style_tree)


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float

    def bounds(self, precision=3):
        return " ".join(f"{value:.{precision}f}".rstrip("0").rstrip(".")
                        for value in (self.x, self.y, self.w, self.h))

    def columns(self, count, gap=GAP):
        width = (self.w - gap * (count - 1)) / count
        return [Box(self.x + i * (width + gap), self.y, width, self.h) for i in range(count)]

    def rows(self, count, gap=GAP):
        height = (self.h - gap * (count - 1)) / count
        return [Box(self.x, self.y + i * (height + gap), self.w, height) for i in range(count)]


@contextmanager
def group(slide, key, box):
    previous = slide.target
    slide.target = slide.node(previous, "g", id=key, data_pptx_bounds=box.bounds(slide.group_precision))
    try:
        yield
    finally:
        slide.target = previous


def attributes(values):
    return {k.replace("_", "-"): _xml_safe(str(round(v, 3) if isinstance(v, float) else v))
            for k, v in values.items() if v is not None}


def image_source(assets, filename):
    """Use the same bounded project-local source for hashing and rendering."""
    cleaned = str(filename).strip().removeprefix("./").removeprefix("../").removeprefix("images/")
    source = assets / cleaned
    if (assets.is_symlink() or not source.resolve().is_relative_to(assets.resolve()) or
            source.is_symlink() or not source.is_file() or source.stat().st_size > 20_000_000):
        raise ValueError("配图必须是工作区内的普通图片文件。")
    return source


class Slide:
    def __init__(self, theme, role, pm_root, assets, *, soft=False, group_precision=3):
        self.theme = theme
        self.soft = soft
        self.group_precision = group_precision
        self.measure, self.series_style, self.chart_svg, self.stamp, self.compact = upstream(Path(pm_root))
        self.assets = Path(assets)
        self.root = ET.Element("svg", {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": f"0 0 {WIDTH} {HEIGHT}",
            "width": str(WIDTH), "height": str(HEIGHT),
            "data-pptx-page-role": role,
            "font-family": FAMILY,
        })
        self.defs = self.node(self.root, "defs")
        self.target = self.root
        self.gradient("atmosphere", "radialGradient", ((theme.atmosphere, 1), (theme.background, 1)),
                      cx="78%", cy="13%", r="83%")
        self.gradient("accent", "linearGradient", ((theme.primary, 1), (theme.accent, 1)))
        self.gradient("scrim", "linearGradient", ((theme.background, 1), (theme.background, 0)))
        shadow = self.node(self.defs, "filter", id="soft-shadow", x="-15%", y="-30%", width="135%", height="170%")
        self.node(shadow, "feDropShadow", dx=0, dy=4, stdDeviation=8,
                  flood_color="#000000" if theme.dark else theme.ink,
                  flood_opacity=.28 if theme.dark else .09)
        marker = self.node(self.defs, "marker", id="arrow", viewBox="0 0 10 10",
                           refX=8, refY=5, markerWidth=5, markerHeight=5, orient="auto")
        self.node(marker, "polygon", points="0,0 10,5 0,10", fill=theme.primary)
        self.rect(Box(0, 0, WIDTH, HEIGHT), "url(#atmosphere)", id="canvas", data_pptx_role="background")
        if role != "cover":
            self.rect(Box(MARGIN, 41, 45, 4), "url(#accent)", 2, id="accent-rule", data_pptx_role="decoration")

    @staticmethod
    def node(parent, tag, **attrs):
        return ET.SubElement(parent, tag, attributes(attrs))

    def gradient(self, key, kind, stops, **attrs):
        gradient = self.node(self.defs, kind, id=key, **attrs)
        for i, (color, opacity) in enumerate(stops):
            self.node(gradient, "stop", offset=f"{i / (len(stops) - 1):.2f}", stop_color=color,
                      stop_opacity=opacity)

    def rect(self, box, fill, radius=0, **attrs):
        return self.node(self.target, "rect", x=box.x, y=box.y, width=box.w, height=box.h,
                         fill=fill, rx=radius or None, **attrs)

    def line(self, x, y, end_x, end_y, *, arrow=False, color=None, weight=2):
        native = {"data_pptx_object": "connector", "data_pptx_prst": "straightConnector1", "fill": "none"} if arrow else {}
        return self.node(self.target, "line", x1=x, y1=y, x2=end_x, y2=end_y,
                         stroke=color or self.theme.primary, stroke_width=weight,
                         marker_end="url(#arrow)" if arrow else None, **native)

    def circle(self, x, y, radius, fill, **attrs):
        return self.node(self.target, "circle", cx=x, cy=y, r=radius, fill=fill, **attrs)

    def fit_text(self, content, box, size, *, bold=False, gap=1.32, min_size=None,
                 max_lines=None, field="文字"):
        content = _xml_safe(str(content))
        safe_w = max(8.0, float(box.w))
        safe_h = max(10.0, float(box.h))
        minimum = size if min_size is None else min(size, min_size)
        if self.soft:
            minimum = min(minimum, 8.5)
        while True:
            lines = self.measure.wrap(content, size, safe_w, bold) or [""]
            dy = size * gap
            height = size * 1.18 + (len(lines) - 1) * dy
            width = max(self.measure.width(line, size, bold) for line in lines)
            if (height <= safe_h + .01 and width <= safe_w + .01
                    and (max_lines is None or len(lines) <= max_lines)):
                return lines, size, dy, height
            if size <= minimum + 1e-6:
                break
            size = max(minimum, size - 1.5)
            gap = max(min(gap, 1.16 if self.soft else 1.20), gap - .06)
        if self.soft:
            dy = size * max(1.10, min(gap, 1.18))
            allowed = max(1, int((safe_h - size * 1.18) // dy) + 1) if safe_h > size * 1.18 else 1
            if max_lines is not None:
                allowed = min(allowed, max(1, max_lines))
            trimmed = list(lines[:allowed])
            if len(lines) > allowed:
                tail = (trimmed[-1] + " " + "".join(lines[allowed:])).strip()
                trimmed[-1] = self.measure.ellipsize(tail, size, safe_w, bold)
            for idx, line in enumerate(trimmed):
                if self.measure.width(line, size, bold) > safe_w:
                    trimmed[idx] = self.measure.ellipsize(line, size, safe_w, bold)
            final_h = size * 1.18 + (len(trimmed) - 1) * dy
            return trimmed, size, dy, final_h
        fit = min(1, max(0, box.h) / height, max(0, box.w) / max(1, width),
                  (max_lines or len(lines)) / len(lines))
        target = max(1, min(len(content) - 1, int(len(content) * fit)))
        raise ValueError(f"{field} {len(content)} 字，文字区域需要 {height:.0f}px，实际 {box.h:.0f}px"
                         f"（宽 {width:.0f}/{box.w:.0f}px，{len(lines)} 行）。请精简至约 {target} 字以内。")

    def _balance_tail(self, content, lines, size, bold):
        """Rebalance the last two lines without splitting words or increasing the frame."""
        if len(lines) < 2 or len(content.splitlines()) != 1 or "…" in lines[-1]:
            return lines
        left, right = lines[-2:]
        limit = self.measure.width(left, size, bold)
        if self.measure.width(right, size, bold) >= limit * .55:
            return lines
        # Use the source to distinguish a space between words from a soft CJK break.
        tail = next((s for s in (left + right, left + " " + right) if content.endswith(s)), None)
        if not tail:
            return lines
        units = self.measure.protected_units(tail)
        if "".join(units) != tail:
            return lines
        # The two candidates either side of equal width minimize the wider line.
        lo, hi = 1, len(units) - 1
        best, best_width = lines, limit
        while lo <= hi:
            mid = (lo + hi) // 2
            a, b = "".join(units[:mid]), "".join(units[mid:]).lstrip(" ")
            wa = self.measure.width(a, size, bold)
            wb = self.measure.width(b, size, bold)
            widest = max(wa, wb)
            if a and b and widest < limit:
                # At similar widths prefer the end of a phrase.
                score = widest - (size * .5 if a.endswith(("，", "、", "。", "；", "：")) else 0)
                if score < best_width:
                    best_width, best = score, lines[:-2] + [a, b]
            if wa < wb:
                lo = mid + 1
            else:
                hi = mid - 1
        return best

    def text(self, content, box, size, *, color=None, bold=False, align="start", gap=1.32,
             module=None, field="文字", min_size=None, single_line=False, max_lines=None,
             preferred_lines=None, center=False, fitted=None, balance=False):
        if module is not None:
            field = f"模块「{module}」正文"
            if min_size is None:
                min_size = 11.0
        if fitted is None:
            limit = 1 if single_line else max_lines
            if preferred_lines is not None:
                try:
                    fitted = self.fit_text(content, box, size, bold=bold, gap=gap, min_size=min_size,
                                           max_lines=preferred_lines, field=field)
                except ValueError:
                    pass
            if fitted is None:
                fitted = self.fit_text(content, box, size, bold=bold, gap=gap, min_size=min_size,
                                       max_lines=limit, field=field)
        lines, size, dy, height = fitted
        if balance:
            lines = self._balance_tail(_xml_safe(str(content)), lines, size, bold)
        x = box.x if align == "start" else box.x + box.w / (2 if align == "middle" else 1)
        y = box.y + size + ((box.h - height) / 2 if center else 0)
        node = self.node(self.target, "text", x=x, y=y, fill=color or self.theme.ink,
                         font_family=FAMILY, font_size=size, text_anchor=align,
                         font_weight="bold" if bold else None)
        node.text = _xml_safe(lines[0])
        for line in lines[1:]:
            self.node(node, "tspan", x=x, dy=dy).text = _xml_safe(line)
        return height

    def panel(self, box, fill=None, *, stripe=False, shadow=True, border=True, radius=None):
        theme = self.theme
        r = theme.card_radius if radius is None else radius
        attrs = {}
        if shadow:
            attrs["filter"] = "url(#soft-shadow)"
        if border:
            attrs["stroke"] = theme.rule
            attrs["stroke_width"] = 1
        self.rect(box, fill or theme.surface, r, **attrs)
        if stripe:
            self.rect(Box(box.x + 19, box.y + 16, 36, 4), "url(#accent)", 2)

    def image(self, filename, box):
        source = image_source(self.assets, filename)
        try:
            with Image.open(source) as image:
                if image.width * image.height > 24_000_000:
                    raise ValueError("配图尺寸超出安全上限。")
                bounded = ImageOps.fit(ImageOps.exif_transpose(image).convert("RGB"),
                                       (max(1, round(box.w * 1.5)), max(1, round(box.h * 1.5))))
                stream = io.BytesIO()
                bounded.save(stream, format="JPEG", quality=90)
        except (OSError, Image.DecompressionBombError, ValueError) as exc:
            if isinstance(exc, ValueError):
                raise
            raise ValueError("配图无法读取或格式不受支持。") from exc
        href = "data:image/jpeg;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
        self.node(self.target, "image", x=box.x, y=box.y, width=box.w, height=box.h,
                  href=href, preserveAspectRatio="none")

    def native(self, kind, payload, fallbacks):
        frame = Box(*(payload[key] for key in ("x", "y", "width", "height")))
        marker = self.node(self.target, "g", id=payload["name"], data_pptx_replace_with=kind,
                           data_pptx_bounds=frame.bounds())
        self.node(marker, "metadata", type="application/json").text = _xml_safe(json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"),
        ))
        marker.extend(fallbacks)
        return marker

    def bytes(self):
        # Namespace the tree on reparse, including markers, before hashing their visible fallback.
        root = ET.fromstring(ET.tostring(self.root))
        self.compact(root)
        for element in root.iter():
            if element.get("data-pptx-replace-with"):
                self.stamp(element, document_root=root)
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        return ET.tostring(root, encoding="utf-8")
