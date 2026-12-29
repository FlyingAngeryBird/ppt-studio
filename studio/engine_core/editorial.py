"""Deck-level quality checks for newly confirmed, evidence-led Standard work."""

from collections import Counter
import re

from lxml import etree

from engine_core import page_content
from services import delivery

ART_CHECKS = ("balance", "geometry", "focus", "integration")


def enabled(job):
    return (job.get("mode") in {"dialog", "doc"} and job.get("agentPhase") == "produce"
            and not (job.get("delivery") or job.get("postprocess"))
            and bool(job.get("qualityOutline")))


def _content_geometry(raw, name):
    content = page_content.parse_page(name, raw)
    root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    svg = page_content.SVG
    view = [_number(value) for value in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
    w, h = view[2:] if len(view) == 4 else (_number(root.get(axis)) for axis in ("width", "height"))
    w, h = w or 1280, h or 720
    boxes = Counter()
    connectors = 0
    for node in root.iter():
        if not page_content._present(node):
            continue
        if node.tag == svg + "rect":
            width, height = (_number(node.get(axis)) for axis in ("width", "height"))
            if .13 <= width / w <= .58 and .12 <= height / h <= .74:
                boxes[round(width / w * 20) / 20, round(height / h * 20) / 20] += 1
        if node.tag in {svg + "line", svg + "polyline", svg + "path"} and (
            node.get("marker-end") or node.get("marker-start") or "connector" in node.get("id", "").casefold()
        ):
            connectors += 1

    presets = sum(node.get("data-pptx-authoring") in {"preset", "boolean"} and page_content._present(node)
                  for node in root.iter(svg + "g"))
    fonts = sorted((row["font"] for row in content["text"] if row["text"] not in content["titles"]), reverse=True)
    median_font = fonts[len(fonts) // 2] if fonts else 1
    typography = bool(len(fonts) > 2 and fonts[0] / max(median_font, 1) >= 1.8 and fonts[0] >= h * .065)
    rows = [r["text"] for r in content["text"] if r.get("role") != "caption" and r["text"] not in content["titles"]]
    words = sum(len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9]+", row)) for row in rows)
    carriers = set()
    if content["nativeData"]:
        carriers.add("data")
    if connectors >= 2:
        carriers.add("topology")
    if presets >= 2 and "topology" not in carriers:
        carriers.add("presets")
    if typography:
        carriers.add("hero")
    if content["images"]:
        carriers.add("image")
    return words, any(count >= 3 for count in boxes.values()) and not carriers, carriers


def _number(value):
    return page_content._number(value, 0)


def diagnostics(job, pages):
    """Evaluate the authored shapes/text. The visual review handles perceived balance and clarity."""
    if not enabled(job) or len(pages) < 6:
        return []
    body = [(name, *_content_geometry(raw, name)) for name, raw in pages[1:]]
    issues = []
    cards = [name for name, _, is_card, _ in body if is_card]
    if len(cards) > len(pages) // 5:
        issues.append("同尺寸卡片页超过整稿 20%：" + "、".join(cards))
    for first, second in zip(body, body[1:]):
        if first[2] and second[2]:
            issues.append(f"相邻页面 {first[0]}、{second[0]} 重复等权卡片构图。")
    kinds = set().union(*(row[3] for row in body))
    if len(kinds) < 3 or not (kinds & {"data", "topology", "presets"}):
        issues.append("内页至少需要三种实质构图。用有据可查的数据图表、具名步骤拓扑、非对称主视觉或图文混排。")
    sparse = [name for name, count, _, kinds in body if count < 22 and not kinds & {"data", "hero", "image"}]
    if len(sparse) >= len(body) / 2:
        issues.append("过半内页缺少可阅读的正文论据：" + "、".join(sparse))
    image_usage = (job.get("options") or {}).get("imageUsage", [])
    if set(image_usage) & {"ai", "web"} and "image" not in kinds:
        issues.append("已启用 AI 配图或网络图片，请在关键内页使用内容相关的可核对图片。")
    return issues


def verify(job, project):
    if not enabled(job) or project is None:
        return
    slides = delivery.preview_pages(project / "svg_output")
    if len(slides) < 6:
        return
    if any(not delivery.inside(slide, project) for slide in slides):
        raise ValueError("成稿检查收到工作区以外的页面。")
    from services.production import AuthoringIssue
    if issues := diagnostics(job, [(path.name, path.read_bytes()) for path in slides]):
        raise AuthoringIssue("\n".join(issues))
