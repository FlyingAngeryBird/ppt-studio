"""Layout renderers keyed by communication relationship."""

import re
from contextlib import nullcontext
from xml.etree import ElementTree as ET

from design_system import composition
from design_system.compiler import Box, GAP, HEIGHT, MARGIN, WIDTH, PM_ROOT, Slide, group
from design_system.themes import THEMES, resolve_theme
from design_system.typesetting import FAMILY, editorial_measure

BODY = Box(MARGIN, 221, WIDTH - 2 * MARGIN, 392)


def _module(slide, page, key, box):
    if page.get("composition") == composition.VERSION:
        return group(slide, key, box)
    return nullcontext()


def card(slide, box, block, *, fill=None, badge=None, compact=False):
    t = slide.theme
    slide.panel(box, fill)
    inset = (10 if box.h <= 96 else 13) if compact else 20
    width = box.w - 2 * inset
    x = box.x + inset
    top = box.y + inset
    if badge:
        badge_r = min(8, max(3, t.card_radius - 2))
        slide.rect(Box(x, top, 36, 29), t.secondary, badge_r, stroke=t.rule, stroke_width=0.75)
        slide.text(badge, Box(x, top + 5, 36, 20), t.caption, color=t.primary, bold=True, align="middle", min_size=10.0)
        top += 42
    else:
        slide.rect(Box(x, top - 4, 38, 3.5), "url(#accent)", 1.75)
        top += 6
    floor = box.y + box.h - inset
    heading = block["heading"]
    anchor = block.get("anchor")
    size = 18 if compact else t.subhead
    heading_field = f"模块「{heading}」标题"
    anchor_field = f"模块「{heading}」锚点"
    inline_anchor = (anchor and compact and box.h <= 128 and box.w >= 360
                     and slide.measure.width(anchor, t.caption, True) <= width * .42
                     and slide.measure.width(heading, size, True) <= width * .54)
    if inline_anchor:
        slide.text(anchor, Box(x + width * .58, top + 2, width * .42, 30), t.caption,
                   color=t.accent, bold=True, align="end", field=anchor_field)
    elif anchor:
        anchor_box = Box(x, top, width, 32)
        fitted = slide.fit_text(anchor, anchor_box, t.caption, bold=True, min_size=10.5,
                                max_lines=2, field=anchor_field)
        floor -= fitted[3]
        slide.text(anchor, Box(x, floor, width, fitted[3]), t.caption, color=t.accent,
                   bold=True, fitted=fitted)
        if not compact and box.h >= 220:
            rule_y = floor - 7
            slide.line(x, rule_y, x + width, rule_y, color=t.rule, weight=1)
            floor -= 14
        else:
            floor -= 3 if box.h <= 96 else 5 if compact else 9
    heading_gap = 3 if box.h <= 96 else 4 if compact else 7
    avail_h = max(16.0, floor - top)
    body_min_height = slide.fit_text(block["body"], Box(x, top, width, avail_h), 11.0,
                                     gap=1.20, field=f"模块「{heading}」正文")[3]
    heading_h = floor - top - body_min_height - heading_gap
    if slide.soft and heading_h < 18:
        heading_h = max(18.0, avail_h * 0.34)
    heading_box = Box(x, top, width * .54 if inline_anchor else width, heading_h)
    top += slide.text(heading, heading_box, size, bold=True, balance=True,
                      min_size=14.5, field=heading_field) + heading_gap
    slide.text(block["body"], Box(x, top, width, max(14.0, floor - top)), t.body, color=t.muted, module=heading)



def cards(slide, boxes, blocks, *, numbered=False, compact=False, key="argument"):
    for i, (box, block) in enumerate(zip(boxes, blocks, strict=True), 1):
        with group(slide, f"{key}-{i}", box):
            card(slide, box, block, badge=f"{i:02}" if numbered else None,
                 compact=compact, fill=slide.theme.secondary if i == 1 else None)


def adaptive_columns(slide, boxes, blocks):
    """Align card bottoms using the tallest measured heading, body and anchor stack."""
    t = slide.theme
    needed = []
    for box, block in zip(boxes, blocks, strict=True):
        lines = lambda field, size, bold: len(slide.measure.wrap(block.get(field, ""), size, box.w - 40, bold))
        needed.append(108 + lines("heading", t.subhead, True) * t.subhead * 1.32
                      + lines("body", t.body, False) * t.body * 1.32
                      + lines("anchor", t.caption, True) * t.caption * 1.32)
    height = min(boxes[0].h, max(336, max(needed) + 28))
    return [Box(box.x, box.y + (box.h - height) / 2, box.w, height) for box in boxes]


def header(slide, page, index):
    t = slide.theme
    with group(slide, "page-heading", Box(72, 26, 1136, 185)):
        eyebrow = page.get("eyebrow") or ""
        if eyebrow:
            pill_w = min(460.0, max(124.0, slide.measure.width(eyebrow, 13.5, True) + 42.0))
            slide.rect(Box(130, 27, pill_w, 29), t.secondary, 14.5, stroke=t.rule, stroke_width=0.75)
            slide.circle(146, 41.5, 4, t.accent)
            slide.text(eyebrow, Box(158, 30, pill_w - 34, 24), 13.5, color=t.primary, bold=True, min_size=10.5, field="篇章眉题")
        title_height = slide.text(page.get("title") or "", Box(MARGIN, 66, 1136, 92), t.header, bold=True,
                                  min_size=26, field="主标题", balance=True)
        top = 75 + title_height
        slide.text(page.get("lead") or "", Box(MARGIN, top, 1136, min(55, 206 - top)), 17.5, color=t.muted,
                   min_size=13, field="导语")
        slide.line(MARGIN, 210, WIDTH - MARGIN, 210, color=t.rule, weight=1)
    with group(slide, "page-takeaway", Box(72, 628, 1136, 59)):
        slide.rect(Box(MARGIN, 628, 1136, 59), t.secondary, min(10, max(4, t.card_radius - 2)),
                   stroke=t.rule, stroke_width=1)
        slide.rect(Box(MARGIN, 628, 5, 59), "url(#accent)", 2.5)
        slide.text(page.get("takeaway") or "", Box(95, 638, 1020, 40), 15.5, color=t.ink, bold=True,
                   min_size=12, field="页脚结论")
        slide.rect(Box(1144, 642, 46, 30), t.surface, 15, stroke=t.rule, stroke_width=0.75)
        slide.text(f"{index:02}", Box(1144, 648, 46, 20), 13, color=t.primary, bold=True, align="middle", min_size=10.0)


def _cover_agenda(page):
    raw = page.get("agenda")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:4]:
        if isinstance(item, dict) and str(item.get("title") or "").strip():
            out.append({
                "title": str(item["title"]).strip()[:28],
                "question": str(item.get("question") or "").strip()[:48],
            })
    return out


def cover_text(slide, page, x, y, width, size, *, agenda=None):
    t = slide.theme
    eyebrow = page.get("eyebrow") or ""
    if eyebrow:
        pill_w = min(width, max(140.0, slide.measure.width(eyebrow, 15, True) + 46.0))
        slide.rect(Box(x, y, pill_w, 34), t.secondary, 17, stroke=t.rule, stroke_width=1)
        slide.circle(x + 19, y + 17, 4.5, t.accent)
        slide.text(eyebrow, Box(x + 32, y + 5, pill_w - 44, 24), 15, color=t.primary, bold=True, min_size=11.5, field="篇章眉题")
        y += 58
    y += slide.text(page["title"], Box(x, y, width, 248), size, bold=True, gap=1.18,
                    min_size=32, field="主标题", balance=True) + 18
    slide.rect(Box(x, y, 76, 5), "url(#accent)", 2.5)
    y += 24
    lead_bottom = 524 if agenda else 646
    slide.text(page["lead"], Box(x, y, width, max(64.0, lead_bottom - y)), 21.5, color=t.muted,
               min_size=15, field="导语", balance=True)
    if agenda:
        chips = agenda[:3]
        chip_boxes = Box(x, 548, width, 86).columns(len(chips), 14)
        for i, (cbox, item) in enumerate(zip(chip_boxes, chips, strict=True), 1):
            slide.panel(cbox, t.surface if i > 1 else t.secondary, shadow=False, radius=min(12, max(6, t.card_radius)))
            slide.rect(Box(cbox.x + 14, cbox.y + 14, 28, 22), t.primary if i == 1 else t.tertiary, 6)
            slide.text(f"{i:02}", Box(cbox.x + 14, cbox.y + 16, 28, 18), 11.5,
                       color=t.on_primary if i == 1 else t.primary, bold=True, align="middle", min_size=9.5)
            slide.text(item["title"], Box(cbox.x + 14, cbox.y + 44, cbox.w - 28, 32), 14.5,
                       color=t.ink, bold=True, min_size=11, max_lines=2, field="封面篇章")


def cover_image(slide, page, index, *, reserve_image=False):
    t = slide.theme
    agenda = _cover_agenda(page)
    if not page.get("image") and not reserve_image:
        return cover_hero(slide, page, index)
    slide.rect(Box(MARGIN, 41, 48, 4), "url(#accent)", 2, id="accent-rule", data_pptx_role="decoration")
    with group(slide, "cover-title", Box(MARGIN, 114, 556, 532)):
        cover_text(slide, page, MARGIN, 114, 556, 54, agenda=agenda)
    outer = Box(672, 68, 536, 584)
    with group(slide, "cover-photo", outer):
        slide.panel(outer, t.surface, radius=min(22, max(6, t.card_radius + 6)))
        slide.rect(Box(outer.x + 24, outer.y, outer.w - 48, 5), "url(#accent)", 2.5)
        metric = page.get("hero")
        photo_box = Box(outer.x + 16, outer.y + 18, outer.w - 32, outer.h - 34 - (108 if metric else 0))
        if not reserve_image:
            slide.image(page["image"], photo_box)
        slide.rect(photo_box, "none", 0, stroke=t.rule, stroke_width=0.75)
        if metric:
            slide.text(metric, Box(photo_box.x + 8, photo_box.y + photo_box.h + 12, photo_box.w - 16, 96),
                       60, color=t.primary, bold=True, align="middle", min_size=18, center=True,
                       preferred_lines=1, max_lines=2, field="封面核心数字")


def cover_hero(slide, page, index):
    agenda = _cover_agenda(page)
    slide.rect(Box(MARGIN, 41, 48, 4), "url(#accent)", 2, id="accent-rule", data_pptx_role="decoration")
    with group(slide, "cover-title", Box(MARGIN, 114, 594, 532)):
        cover_text(slide, page, MARGIN, 114, 594, 54)
    height = min(556, 124 + len(agenda) * 104 + (192 if page.get("hero") else 0)) if agenda else 556
    outer = Box(714, (HEIGHT - height) / 2, 494, height)
    with group(slide, "cover-summary", outer):
        _cover_summary(slide, page, agenda, outer)


def _cover_summary(slide, page, agenda, outer):
    t = slide.theme
    slide.rect(outer, t.secondary, min(28, max(8, t.card_radius + 14)), stroke=t.rule, stroke_width=1)
    slide.circle(1176, outer.y + 30, 7, t.accent, fill_opacity=.55)
    slide.circle(1194, outer.y + 50, 4, t.primary, fill_opacity=.45)
    slide.circle(744, outer.y + outer.h - 30, 6, t.primary, fill_opacity=.35)

    inner = Box(744, outer.y + 30, 434, outer.h - 60)
    slide.panel(inner, t.surface, radius=min(22, max(6, t.card_radius + 8)))
    slide.rect(Box(inner.x + 28, inner.y, inner.w - 56, 5), "url(#accent)", 2.5)

    cursor_y = inner.y + 32
    if page.get("hero"):
        kpi_box = Box(inner.x + 26, cursor_y, inner.w - 52, 168 if agenda else 240)
        slide.rect(kpi_box, t.secondary, min(16, max(6, t.card_radius + 2)), stroke=t.rule, stroke_width=0.75)
        slide.rect(Box(kpi_box.x, kpi_box.y + 20, 5, kpi_box.h - 40), "url(#accent)", 2.5)
        slide.text("KEY METRIC · 核心指标", Box(kpi_box.x + 20, kpi_box.y + 16, kpi_box.w - 40, 20),
                   11.5, color=t.accent, bold=True, align="middle", min_size=10, single_line=True)
        slide.text(page["hero"], Box(kpi_box.x + 20, kpi_box.y + 38, kpi_box.w - 40, kpi_box.h - 52),
                   t.hero, color=t.primary, bold=True, align="middle", min_size=24,
                   preferred_lines=1, max_lines=2, center=True, field="封面核心数字")
        cursor_y = kpi_box.y + kpi_box.h + 24

    if agenda:
        available = inner.y + inner.h - 28 - cursor_y - 12 * (len(agenda) - 1)
        row_h = min(84.0, available / len(agenda))
        cursor_y += (available - row_h * len(agenda)) / 2
        for i, item in enumerate(agenda, 1):
            ry = cursor_y + (i - 1) * (row_h + 12)
            rbox = Box(inner.x + 26, ry, inner.w - 52, row_h)
            slide.rect(rbox, t.background, min(12, max(4, t.card_radius)), stroke=t.rule, stroke_width=0.75)
            slide.rect(Box(rbox.x + 14, rbox.y + (rbox.h - 30) / 2, 34, 30),
                       t.primary if i == 1 else t.tertiary, 8)
            slide.text(f"{i:02}", Box(rbox.x + 14, rbox.y + (rbox.h - 20) / 2, 34, 20), 13,
                       color=t.on_primary if i == 1 else t.primary, bold=True, align="middle", min_size=10)
            text_x = rbox.x + 62
            text_w = rbox.w - 78
            if item["question"] and row_h >= 64:
                slide.text(item["title"], Box(text_x, rbox.y + 10, text_w, 24), 16,
                           color=t.ink, bold=True, min_size=12, single_line=True, field="封面目录")
                slide.text(item["question"], Box(text_x, rbox.y + 38, text_w, rbox.h - 46), 12.5,
                           color=t.muted, min_size=10.5, max_lines=2, balance=True, field="封面说明")
            else:
                slide.text(item["title"], Box(text_x, rbox.y + 8, text_w, rbox.h - 16), 16,
                           color=t.ink, bold=True, min_size=12, center=True, max_lines=2, field="封面目录")
    else:
        # Clean abstract architectural motif when compiled standalone without deck sections
        bars_top = cursor_y + 12
        for idx, (ratio, col) in enumerate(((0.86, t.primary), (0.64, t.accent), (0.74, t.tertiary))):
            by = bars_top + idx * 46
            slide.rect(Box(inner.x + 28, by, inner.w - 56, 26), t.background, 8, stroke=t.rule, stroke_width=0.75)
            slide.rect(Box(inner.x + 28, by, (inner.w - 56) * ratio, 26), col, 8, fill_opacity=.85 if idx < 2 else 1.0)


def divider(slide, page, index):
    t = slide.theme
    with _module(slide, page, "chapter-number", Box(0, 0, 380, HEIGHT)):
        slide.rect(Box(0, 0, 380, HEIGHT), t.secondary)
        slide.circle(190, 360, 148, t.tertiary, fill_opacity=.45)
        slide.rect(Box(374, 0, 6, HEIGHT), "url(#accent)")
        label = page.get("hero") or ""
        if not label or slide.measure.width(label, 136, True) > 299:
            label = f"{index:02}"
        slide.text(label, Box(40, 216, 300, 245), 136, color=t.primary, bold=True, align="middle", min_size=64)
    with _module(slide, page, "chapter-summary", Box(438, 186, 740, 482)):
        cover_text(slide, page, 438, 186, 740, 52)


# Only comparable labels and percentage units justify a shared 0–100 scale.
_RATE = re.compile(r"([一-鿿A-Za-z]{2,10})[ :：]*(\d{1,3}(?:\.\d{1,2})?[%％])")


def comparison_rates(blocks):
    labels, rows = None, []
    for block in blocks:
        parts = re.split(r"\s*[；;、|｜]\s*", block.get("anchor", ""))
        if not 1 <= len(parts) <= 2:
            return
        matches = [_RATE.fullmatch(part) for part in parts]
        if not all(matches):
            return
        names = [m[1] for m in matches]
        if len(set(names)) != len(names) or (labels is not None and names != labels):
            return
        labels = names
        values = [(m[2], float(m[2][:-1])) for m in matches]
        if any(number > 100 for _, number in values):
            return
        rows.append(values)
    return labels, rows


def draw_rates(slide, blocks, labels, rows):
    """Try a measured comparison grid. No source content is shortened to fit."""
    t = slide.theme
    columns = Box(697, BODY.y, 510, 32).columns(len(labels), 37)
    bounds = Box(72, 264, 1136, 345).rows(len(blocks), 0)
    prepared = []
    for box, block in zip(bounds, blocks, strict=True):
        heading = Box(133, box.y + 10, 530, 30)
        body = Box(133, box.y + 43, 530, box.h - 50)
        prepared.append((heading, slide.fit_text(block["heading"], heading, 21, bold=True,
                                                  min_size=17, max_lines=1),
                         body, slide.fit_text(block["body"], body, 16, min_size=14, gap=1.24)))
    with group(slide, "comparison-scale", Box(72, 221, 1136, 42)):
        for col, label in zip(columns, labels, strict=True):
            slide.text(label, col, 16, min_size=13, bold=True, color=t.muted, single_line=True, center=True)
        slide.line(72, 259, 1208, 259, color=t.rule, weight=1)
    for i, (box, block, values) in enumerate(zip(bounds, blocks, rows, strict=True)):
        with group(slide, f"argument-{i + 1}", box):
            h, heading, b, body = prepared[i]
            slide.text(f"{i + 1:02}", Box(72, h.y, 55, 30), 21, bold=True, color=t.accent)
            slide.text(block["heading"], h, 21, bold=True, fitted=heading)
            slide.text(block["body"], b, 16, color=t.muted, fitted=body)
            for j, (col, (text, value)) in enumerate(zip(columns, values, strict=True)):
                color = t.primary if j == 0 else t.accent
                top = box.y + (box.h - 64) / 2
                slide.text(text, Box(col.x, top, col.w, 48), 36, color=color, bold=True, single_line=True)
                slide.rect(Box(col.x, top + 54, col.w, 7), t.tertiary, 3)
                if value:
                    width = col.w * value / 100
                    slide.rect(Box(col.x, top + 54, width, 7), color, min(3, width / 2))
            if i + 1 < len(rows):
                slide.line(72, box.y + box.h - 1, 1208, box.y + box.h - 1, color=t.rule, weight=1)


def pillars(slide, page, index):
    blocks = page["blocks"]
    rates = comparison_rates(blocks)
    if rates and not slide.soft:
        start = len(slide.target)
        try:
            draw_rates(slide, blocks, *rates)
            return
        except ValueError:
            # Keep the established layout for long text and narrow themes.
            del slide.target[start:]
    cards(slide, adaptive_columns(slide, BODY.columns(len(blocks)), blocks), blocks, numbered=True)


def evidence(slide, page, index):
    blocks = page["blocks"]
    left = Box(MARGIN, BODY.y, 320, BODY.h)
    with group(slide, "leading-claim", left):
        card(slide, left, blocks[0], fill=slide.theme.secondary, badge="01")
    right = Box(left.x + left.w + GAP, BODY.y, BODY.w - left.w - GAP, BODY.h)
    cards(slide, right.rows(3, 12), blocks[1:], compact=True)


def comparison(slide, page, index):
    t = slide.theme
    for i, (box, block) in enumerate(zip(BODY.columns(2, 76), page["blocks"], strict=True)):
        with group(slide, f"comparison-{i}", box):
            card(slide, Box(box.x, box.y + 18, box.w, box.h - 36), block,
                 fill=t.surface if i == 0 else t.secondary, badge=str(i + 1).zfill(2))
    slide.circle(WIDTH / 2, 417, 26, t.surface, stroke=t.primary, stroke_width=2, filter="url(#soft-shadow)")
    slide.text("VS", Box(WIDTH / 2 - 22, 405, 44, 24), 14, color=t.primary, bold=True, align="middle", min_size=11)


def foundation(slide, page, index):
    t = slide.theme
    first, *rest = page["blocks"]
    with group(slide, "top-claim", Box(72, 228, BODY.w, 132)):
        card(slide, Box(MARGIN, 228, BODY.w, 132), first, fill=t.secondary, compact=True)
    cards(slide, Box(MARGIN, 387, BODY.w, 207).columns(len(rest)), rest, compact=True)


def lanes(slide, page, index):
    t = slide.theme
    for lane, box in enumerate(BODY.rows(2, 14)):
        with _module(slide, page, f"process-{lane+1}", box):
            slide.panel(box, t.secondary if lane else t.tertiary, shadow=False)
            boxes = Box(box.x + 15, box.y + 12, box.w - 30, box.h - 24).columns(3, 35)
            cards(slide, boxes, page["blocks"][lane * 3:lane * 3 + 3], compact=True, key=f"lane-{lane}")
            for first, second in zip(boxes, boxes[1:]):
                y = box.y + 44
                slide.line(first.x + first.w + 5, y, second.x - 5, y, arrow=True)


def stack(slide, page, index):
    t = slide.theme
    *layers, guardrail = page["blocks"]
    for i, (box, block) in enumerate(zip(Box(72, 221, 786, 392).rows(len(layers), 10), layers, strict=True)):
        with group(slide, f"layer-{i}", box):
            inset = 12 * (len(layers) - i - 1)
            frame = Box(box.x + inset, box.y, box.w - 2 * inset, box.h)
            slide.panel(frame, (t.surface, t.secondary, t.tertiary)[i % 3], shadow=False)
            heading = block["heading"]
            left = frame.x + 17
            top = frame.y + 4
            floor = frame.y + frame.h - 4
            anchor_field = f"模块「{heading}」锚点"
            avail_h = max(16.0, floor - top)
            anchor_min = slide.fit_text(block["anchor"], Box(left, top, 186, avail_h),
                                        10.5, gap=1.20, bold=True, field=anchor_field)[3]
            heading_h = floor - top - anchor_min - 4
            if slide.soft and heading_h < 16:
                heading_h = max(16.0, avail_h * 0.5)
            top += slide.text(heading, Box(left, top, 186, heading_h), 17,
                              bold=True, min_size=13, field=f"模块「{heading}」标题") + 4
            slide.text(block["anchor"], Box(left, top, 186, max(12.0, floor - top)),
                       t.caption, color=t.accent, bold=True, min_size=10.5, field=anchor_field)
            slide.text(block["body"], Box(frame.x + 210, frame.y + 12, frame.w - 226, frame.h - 20),
                       t.body, color=t.muted, module=heading)
    with group(slide, "guardrail", Box(883, 221, 325, BODY.h)):
        card(slide, Box(883, 221, 325, BODY.h), guardrail, fill=t.tertiary)


def flywheel(slide, page, index):
    t = slide.theme
    places = (Box(72, 238, 394, 167), Box(814, 238, 394, 167),
              Box(814, 433, 394, 167), Box(72, 433, 394, 167))
    with _module(slide, page, "cycle", Box(483, 260, 314, 317)):
        slide.circle(640, 419, 144, "none", stroke=t.rule, stroke_width=12)
        slide.circle(640, 419, 107, t.tertiary)
        for x, y, x2, y2 in ((525, 295, 755, 295), (764, 344, 764, 490),
                              (755, 544, 525, 544), (514, 489, 514, 344)):
            slide.line(x, y, x2, y2, arrow=True)
        center = page.get("hero") or page["eyebrow"].split(" / ", 1)[0]
        slide.text(center, Box(545, 376, 190, 95), 23, color=t.primary, bold=True, align="middle",
                   min_size=14, field="飞轮中心标签")
    cards(slide, places, page["blocks"], compact=True)


def roadmap(slide, page, index):
    t = slide.theme
    boxes = Box(72, 320, 1136, 267).columns(len(page["blocks"]), 13)
    for i, box in enumerate(boxes, 1):
        x, w, y = box.x, box.w, 253
        points = f"{x},{y} {x+w-17},{y} {x+w},{y+25} {x+w-17},{y+50} {x},{y+50} {x+16},{y+25}"
        slide.node(slide.target, "polygon", points=points, fill=t.tertiary if i % 2 else t.secondary)
        slide.text(f"{i:02}", Box(x, y + 12, w, 29), 21, color=t.primary, bold=True, align="middle", min_size=12)
    cards(slide, boxes, page["blocks"], compact=True)


def waterfall_preview(slide, payload, frame):
    t = slide.theme
    values = payload["series"][0]["values"]
    totals = set(payload.get("subtotals", []))
    spans = []
    current = 0
    for i, value in enumerate(values):
        start = 0 if i in totals else current
        current = start + value
        spans.append((start, current))
    lower = min(0, *(min(pair) for pair in spans))
    upper = max(0, *(max(pair) for pair in spans))
    spread = upper - lower or 1
    y = lambda value: frame.y + (upper - value) / spread * frame.h
    slots = frame.columns(len(values), 0)
    preview = ET.Element("g")
    previous, slide.target = slide.target, preview
    try:
        slide.line(frame.x, y(0), frame.x + frame.w, y(0), color=t.muted, weight=1.5)
        for i, (box, (start, end)) in enumerate(zip(slots, spans, strict=True)):
            inset = box.w * .2
            color = t.primary if i in totals else t.positive if end >= start else t.negative
            slide.rect(Box(box.x + inset, min(y(start), y(end)), box.w - 2 * inset,
                           max(1.5, abs(y(start) - y(end)))), color)
            if i + 1 < len(slots):
                slide.line(box.x + box.w - inset, y(end), slots[i + 1].x + inset, y(end),
                           color=t.rule, weight=1.3)
    finally:
        slide.target = previous
    return preview


def chart_values(slide, payload, box, *, signed):
    t = slide.theme
    is_total = set(payload.get("subtotals", []))
    colors = payload["style"].get("colors", [])
    values = payload["series"][0]["values"]
    with group(slide, "chart-value-labels", box):
        slide.line(box.x, box.y, box.x + box.w, box.y, color=t.rule)
        columns = min(6, len(values))
        rows = (len(values) + columns - 1) // columns
        slots = [slot for row in box.rows(rows, 3) for slot in row.columns(columns, 9)]
        for i, (slot, category, value) in enumerate(zip(slots, payload["categories"], values)):
            number = f"{value:+g}" if signed and i not in is_total else f"{value:g}"
            ink = (t.primary if i in is_total else t.positive if value >= 0 else t.negative) if signed else colors[i % len(colors)]
            slide.text(number, Box(slot.x, slot.y + 4, slot.w, 22), 17, color=ink, bold=True, align="middle",
                       min_size=10.5, single_line=True, field=f"图表第 {i + 1} 项数值")
            label = category + (" · Σ" if signed and i in is_total else "")
            slide.text(label, Box(slot.x, slot.y + 25, slot.w, slot.h - 25), 12,
                       color=t.muted, align="middle", min_size=10.5, field=f"图表第 {i + 1} 项类别")


def chart(slide, page, index, *, editorial=False):
    t = slide.theme
    box = Box(72, 221, 714, 392)
    if editorial:
        slide.rect(box, t.surface, id="chart-paper", data_pptx_role="decoration")
    else:
        slide.panel(box)
    payload = dict(page["chart"], name="chart-data", x=97, y=240, width=662, height=349)
    payload["style"] = {"colors": [t.primary, t.accent, t.data_third or t.positive, t.negative],
                        "axis_color": t.muted, "grid_color": t.rule, "text_color": t.muted}
    kind = payload["type"]
    colors = payload["style"]["colors"]
    summary = kind in {"pie", "doughnut", "waterfall"}
    if summary:
        rows = 1 if len(payload["categories"]) <= 6 else 2
        strip = Box(97, 600 - rows * 48, 662, rows * 48)
        payload["height"] = strip.y - 246
        payload["show_legend"] = False
    if kind == "waterfall":
        frame = Box(112, 252, 631, payload["height"] - 22)
        fallbacks = waterfall_preview(slide, payload, frame)
        payload["style"] = {}
    else:
        count = len(payload["categories"]) if summary else len(payload["series"])
        featured = False
        if kind == "line" and (len(payload["categories"]) <= 8 or
                               any(None in row["values"] for row in payload["series"])):
            payload["line_style"] = "lineMarker"
            if (len(payload["series"]) == 1 and len(payload["categories"]) <= 8
                    and all(v is None or (len(str(v)) <= 5 and round(v, 2) == v)
                            for v in payload["series"][0]["values"])):
                payload["data_labels"] = {"show_value": True, "bold": True, "color": t.primary}
                if (editorial and len(payload["categories"]) <= 6
                        and all(slide.measure.width(label, 14) <= 78 for label in payload["categories"])
                        and all(v is not None for v in payload["series"][0]["values"])):
                    featured = True
                    payload["data_labels"]["font_size"] = 18
                    payload["series"] = [dict(payload["series"][0], line_width=4, marker_size=12)]
        styles = [slide.series_style(fill=colors[i % len(colors)], stroke=colors[i % len(colors)],
                                     marker_fill=colors[i % len(colors)], marker_stroke=t.surface,
                                     marker_size=12 if featured else 9, marker_stroke_width=2,
                                     stroke_width=4 if featured else 2.5)
                  for i in range(count)]
        snippet = slide.chart_svg(payload, styles)
        if not snippet:
            raise ValueError(f"缺少图表预览实现：{kind}")
        fallbacks = ET.fromstring(f"<g>{snippet}</g>")
        if kind == "area":
            area = fallbacks.find("polygon")
            if area is not None and (opacity := area.get("fill-opacity")) is not None:
                payload["series"] = [{**series, "fill_opacity": float(opacity)} for series in payload["series"]]
        ticks = []
        for i, item in enumerate(list(fallbacks)):
            if item.tag == "text" and summary and (item.text or "").endswith("%"):
                fallbacks.remove(item)
                continue
            if item.tag == "text" and item.get("fill") in {"#444444", "#555555", "#666666", "#333333"}:
                if item.get("fill") == "#666666" and re.fullmatch(r"-?\d+(?:\.\d+)?", item.text or ""):
                    ticks.append(float(item.text))
                item.set("fill", t.muted)
            if item.tag == "text":
                if "data_labels" in payload and item.get("font-weight") == "600":
                    # Align short series values above the markers, clear of both axes.
                    y = float(item.get("y"))
                    if featured:
                        y = y - 10 if y >= payload["y"] + 29 else y + 32
                    else:
                        y = y - 7 if y >= payload["y"] + 22 else y + 24
                    item.set("y", str(round(y, 2)))
                    item.set("font-size", "18" if featured else "13")
                    x = float(item.get("x"))
                    if x < payload["x"] + 70:
                        item.set("text-anchor", "start")
                        item.set("x", str(x + 6))
                    elif x > payload["x"] + payload["width"] - 24:
                        item.set("text-anchor", "end")
                    continue
                transform = item.get("transform") or ""
                label = (item.text or "").strip()
                cx = float(item.get("x") or 0)
                cy = float(item.get("y") or 0)
                anchor = (item.get("text-anchor") or "").strip()
                is_rotated = transform.startswith("rotate(-35 ")
                is_bar_cat = kind == "bar" and anchor == "end" and label in payload["categories"]
                is_unrotated_cat = (kind in {"column", "line", "area"} and not is_rotated
                                    and anchor == "middle" and label in payload["categories"])
                if is_rotated or is_bar_cat or is_unrotated_cat:
                    if featured:
                        half = slide.measure.width(label, 14) / 2
                        mid = max(payload["x"] + 3 + half,
                                  min(cx, payload["x"] + payload["width"] - 3 - half))
                        item.attrib.pop("transform", None)
                        item.set("x", str(round(mid, 2)))
                        item.set("font-size", "14")
                        item.set("text-anchor", "middle")
                        continue
                    if is_bar_cat:
                        avail_w = max(36.0, cx - (payload["x"] + 2.0))
                    else:
                        n = len(payload["categories"])
                        if n <= 8 and kind in {"line", "area"} and label == payload["categories"][-1]:
                            label_width = slide.measure.width(label, 11.0, False)
                            if label_width <= min(75, (payload["width"] - 90) / n - 4):
                                item.set("x", str(round(min(cx, payload["x"] + payload["width"]
                                                           - 2 - label_width / 2), 2)))
                                continue
                        slot_w = ((payload["width"] - 90.0) / n - 3 if n > 12 else
                                  max(56.0, (payload["width"] - 72.0) / max(n, 1) - 8.0))
                        avail_w = min(slot_w, 2.0 * max(16.0, min(cx - (payload["x"] + 2),
                                                                  (payload["x"] + payload["width"] - 2) - cx)))
                    if is_rotated or slide.measure.width(label, 11.0, False) > avail_w:
                        size = 11.0
                        lines = [label]
                        for candidate in (11.0, 10.0, 9.0):
                            wrapped = slide.measure.wrap(label, candidate, avail_w, False)
                            size, lines = candidate, wrapped
                            if len(wrapped) <= 2:
                                break
                        if len(lines) > 2:
                            if len(payload["categories"]) > 12:
                                raise ValueError("长序列标签无法完整展示，请缩短标签或分图，保留原始数据。")
                            second = "".join(lines[1:])
                            lines = [lines[0], slide.measure.ellipsize(second, size, avail_w)]
                        item.attrib.pop("transform", None)
                        item.set("text-anchor", "end" if is_bar_cat else "middle")
                        item.set("font-size", f"{size:g}")
                        item.set("font-family", FAMILY)
                        bottom_limit = payload["y"] + payload["height"] - 3.0
                        x_attr = item.get("x") or f"{cx:.2f}"
                        if len(lines) == 1:
                            item.set("y", f"{min(cy, bottom_limit):.2f}")
                            item.text = lines[0]
                        else:
                            dy = size * 1.18
                            item.set("y", f"{min(cy - (dy / 2 if is_bar_cat else 0), bottom_limit - dy):.2f}")
                            item.text = None
                            # Preserve the original separator in the SVG text and the native category.
                            first, second = lines
                            separator = (label[len(first):-len(second)]
                                         if label.startswith(first) and label.endswith(second) else "")
                            for row_idx, part in enumerate(lines):
                                span = ET.SubElement(item, "tspan", x=x_attr, dy="0" if row_idx == 0 else f"{dy:.2f}")
                                span.text = part + (separator if row_idx == 0 and separator.isspace() else "")
            if item.tag == "line" and item.get("stroke") in {"#D9D9D9", "#808080"}:
                grid = item.get("stroke") == "#D9D9D9"
                item.set("stroke", t.rule if grid else t.muted)
                item.set("id", f"chart-{'grid' if grid else 'axis'}-{i}")
        ticks = sorted(set(ticks))
        if len(ticks) > 1 and not payload.get("axes"):
            payload["axes"] = {"value": {"minimum": ticks[0], "maximum": ticks[-1],
                                         "major_unit": round(ticks[1] - ticks[0], 10)}}
        if kind == "bar":
            payload.setdefault("axes", {}).setdefault("category", {})["reverse"] = False
        if featured:
            payload.setdefault("axes", {}).setdefault("category", {})["font_size"] = 14
        if summary:
            for key in ("axis_color", "grid_color"):
                payload["style"].pop(key)
    slide.native("chart", payload, fallbacks)
    if summary:
        chart_values(slide, payload, strip, signed=kind == "waterfall")
    if editorial:
        composition.side_notes(slide, page["blocks"], Box(813, 213, 395, 408))
    else:
        cards(slide, Box(807, 221, 401, 392).rows(3, 12), page["blocks"], compact=True, key="insight")


def metrics(slide, page, index):
    t = slide.theme
    blocks = page["blocks"]
    for i, (box, metric) in enumerate(zip(Box(72, 221, 1136, 156).columns(len(page["metrics"])),
                                          page["metrics"], strict=True)):
        with group(slide, f"metric-{i}", box):
            slide.panel(box, t.secondary if i == 0 else None)
            slide.rect(Box(box.x + 20, box.y, 48, 4), "url(#accent)", 2)
            slide.text(metric["value"], Box(box.x + 21, box.y + 14, box.w - 42, 76), 52,
                       color=t.primary, bold=True, min_size=22, single_line=True, field="指标值")
            slide.text(metric["label"], Box(box.x + 22, box.y + 92, box.w - 44, 48), 17,
                       color=t.muted, bold=True, min_size=12.5, field="指标标签")
    cards(slide, Box(72, 395, 1136, 211).columns(len(blocks)), blocks)


def quadrant(slide, page, index):
    t = slide.theme
    blocks = page["blocks"]
    rows = Box(72, 222, 781, 390).rows(2, 9)
    boxes = [box for row in rows for box in row.columns(2, 9)]
    for i, (box, block) in enumerate(zip(boxes, blocks[:4], strict=True)):
        with group(slide, f"quadrant-{i+1}", box):
            card(slide, box, block, fill=t.secondary if i == 1 else t.surface, compact=True)
    with group(slide, "evaluation-rule", Box(874, 222, 334, 390)):
        card(slide, Box(874, 222, 334, 390), blocks[4], fill=t.tertiary, badge="05")


def table(slide, page, index, *, editorial=False):
    t = slide.theme
    data = page["table"]
    box = Box(72, 221, 735, 392)
    if not editorial:
        slide.panel(Box(box.x - 1, box.y - 1, box.w + 2, box.h + 2), t.surface, radius=min(10, t.card_radius))
    rows = [data["columns"], *data["rows"]]
    numeric_columns = set(data.get("numericColumns", []))
    cells = []
    frame = ET.Element("g")
    inset = 8 if len(rows[0]) >= 5 else 12
    widths, font = (composition.table_columns(slide, rows, box, inset, page.get("deliveryMode") == "spoken")
                    if editorial else (box.columns(len(rows[0]), 0), 16))
    geometry = {"column_widths": [col.w for col in widths]} if any(col.w != widths[0].w for col in widths) else {}
    for r, (row, band) in enumerate(zip(rows, box.rows(len(rows), 0), strict=True)):
        line = []
        for c, (value, col) in enumerate(zip(row, widths, strict=True)):
            fill = t.primary if r == 0 else (t.secondary if r % 2 == 0 else t.surface)
            color = t.on_primary if r == 0 else (t.primary if c == 0 else t.ink)
            bold = c == 0 or r == 0
            align = "end" if c in numeric_columns else "start"
            bounds = Box(col.x, band.y, col.w, band.h)
            prev, slide.target = slide.target, frame
            try:
                slide.rect(bounds, fill, stroke=t.rule if r > 0 else None, stroke_width=0.5 if r > 0 else None)
                text_box = Box(col.x + inset, band.y + 4, col.w - 2 * inset, band.h - 8)
                # Allow for PowerPoint's native table line boxes (1.4 em).
                measure_box = Box(text_box.x, text_box.y, text_box.w, text_box.h * 1.18 / 1.4)
                fitted = slide.fit_text(value, measure_box, font, bold=bold, gap=1.18, min_size=10.5,
                                        field=f"表格第 {r + 1} 行第 {c + 1} 列")
                slide.text(value, text_box, font, bold=bold, color=color, align=align,
                           fitted=fitted, center=True)
            finally:
                slide.target = prev
            line.append({"text": value, "fill": fill, "color": color, "font_size": fitted[1],
                         "bold": bold, "padding": {"left": inset, "right": inset, "top": 4, "bottom": 4},
                         "align": "r" if align == "end" else "l",
                         "valign": "middle"})
        cells.append(line)
    slide.native("table", {"schema": "ppt-master.semantic-table.v2", "name": "table-data",
                           "x": box.x, "y": box.y, "width": box.w, "height": box.h,
                           "columns": cells[0], "rows": cells[1:], **geometry}, frame)
    if editorial:
        composition.side_notes(slide, page["blocks"], Box(835, 213, 373, 408))
    else:
        cards(slide, Box(829, 221, 379, 392).rows(len(page["blocks"]), 12), page["blocks"],
              compact=True, key="insight")


def case_study(slide, page, index):
    t = slide.theme
    with _module(slide, page, "case-result", Box(72, 221, 1136, 102)):
        slide.panel(Box(72, 221, 1136, 102), t.secondary)
        slide.rect(Box(72, 221, 6, 102), "url(#accent)", 3)
        metric = page["metrics"][0]
        slide.text(metric["value"], Box(96, 228, 268, 90), 59, color=t.primary, bold=True,
                   min_size=22, single_line=True, field="指标值")
        slide.line(374, 241, 374, 303, color=t.rule, weight=1.5)
        slide.text(metric["label"], Box(392, 248, 766, 57), 21, color=t.muted, bold=True,
                   min_size=12.5, field="指标标签")
    cards(slide, Box(72, 343, 1136, 263).columns(4, 16), page["blocks"], numbered=True)


def funnel(slide, page, index):
    t = slide.theme
    steps = page["blocks"]
    card_x = 571
    for i, (box, block) in enumerate(zip(Box(72, 221, 652, 392).rows(len(steps), 9), steps, strict=True)):
        half = 246 - i * (140 / max(1, len(steps) - 1))
        mid = 316
        x, w = mid - half, 2 * half
        points = f"{x},{box.y+9} {x+w},{box.y+9} {x+w-18},{box.y+box.h-9} {x+18},{box.y+box.h-9}"
        with _module(slide, page, f"funnel-{i+1}", Box(70, box.y, 1138, box.h)):
            slide.node(slide.target, "polygon", points=points, fill=(t.tertiary, t.secondary, t.surface)[i % 3])
            slide.text(block["heading"], Box(x + 21, box.y + 13, w - 42, box.h - 26), 19,
                       color=t.primary, bold=True, align="middle", min_size=13, center=True,
                       field=f"模块「{block['heading']}」标题")
            y = box.y + box.h / 2
            right_edge = x + w - 9
            slide.line(right_edge + 3, y, card_x - 6, y, color=t.rule)
            frame = Box(card_x, box.y, 637, box.h)
            with group(slide, f"stage-{i+1}", frame):
                data = {**block, "heading": f"{i+1:02}  {block['heading']}"}
                card(slide, frame, data, compact=True)


def visual(slide, page, index, *, reserve_image=False):
    if not page.get("image") and not reserve_image:
        return pillars(slide, page, index)
    with _module(slide, page, "illustration", Box(72, 221, 743, 392)):
        if not reserve_image:
            slide.image(page["image"], Box(72, 221, 743, 392))
        slide.rect(Box(555, 221, 260, 392), "url(#scrim)", transform="rotate(180 685 417)")
    cards(slide, Box(828, 221, 380, 392).rows(len(page["blocks"]), 12), page["blocks"],
          compact=True, key="caption")


def actions(slide, page, index):
    t = slide.theme
    for i, (box, block) in enumerate(zip(BODY.rows(len(page["blocks"]), 11), page["blocks"], strict=True)):
        with group(slide, f"decision-{i+1}", box):
            slide.panel(box)
            slide.rect(Box(88, box.y + 21, 52, 43), t.secondary, 8)
            slide.text(f"{i+1:02}", Box(88, box.y + 30, 52, 29), 19,
                       color=t.primary, bold=True, align="middle", min_size=12)
            inner = Box(159, box.y + 15, 984, box.h - 16)
            heading = slide.text(block["heading"], inner, 20, bold=True, min_size=14.5,
                                 field=f"模块「{block['heading']}」标题")
            top = box.y + 20 + heading
            slide.text(block["body"], Box(159, top, 742, box.y + box.h - top - 8), t.body,
                       color=t.muted, module=block["heading"])
            if block.get("anchor"):
                slide.text(block["anchor"], Box(925, top, 248, box.y + box.h - top - 8),
                           t.caption, color=t.accent, bold=True, align="end", min_size=10.5,
                           field=f"模块「{block['heading']}」锚点")


# id: visible label, role, number of argument blocks, renderer
LAYOUTS = {
    "cover-image": ("消融图文封面", "cover", (0, 0), cover_image),
    "cover-hero": ("聚光命题封面", "cover", (0, 0), cover_hero),
    "section": ("篇章分水岭", "section", (0, 0), divider),
    "pillars": ("多柱深度论证", "content", (3, 4), pillars),
    "evidence": ("主论断与证据流", "content", (4, 4), evidence),
    "comparison": ("双维方案对照", "content", (2, 2), comparison),
    "foundation": ("主张与支撑底座", "content", (3, 5), foundation),
    "lanes": ("双泳道流程", "content", (6, 6), lanes),
    "stack": ("架构栈与护栏", "content", (4, 6), stack),
    "flywheel": ("闭环飞轮", "content", (4, 4), flywheel),
    "roadmap": ("阶段路线图", "content", (3, 5), roadmap),
    "chart": ("原生图表与洞察", "content", (3, 3), chart),
    "metrics": ("指标看板与归因", "content", (2, 2), metrics),
    "quadrant": ("象限评估矩阵", "content", (5, 5), quadrant),
    "table": ("原生表格与结论", "content", (2, 3), table),
    "case": ("四维实证案例", "content", (4, 4), case_study),
    "funnel": ("漏斗阶梯拆解", "content", (3, 4), funnel),
    "visual": ("大画幅图文展示", "content", (2, 3), visual),
    "actions": ("行动决议计分卡", "ending", (2, 3), actions),
}


def compile_slide(page, theme, index, assets, *, pm_root=None, soft=False, visual_style=None,
                  reserve_image=False):
    layout_key = page.get("layout")
    if layout_key not in LAYOUTS:
        raise ValueError(f"不支持的版式：{layout_key}")
    _, role, (minimum, maximum), renderer = LAYOUTS[layout_key]
    count = len(page.get("blocks", ()))
    if not minimum <= count <= maximum:
        raise ValueError(f"{layout_key} 需要 {minimum}–{maximum} 个论证模块，当前有 {count} 个。")
    resolved_theme = resolve_theme(theme, visual_style or page.get("visualStyle"))
    focus = page.get("composition") == composition.VERSION
    language = composition.proofing_language(page) if focus and index == 1 else None
    image_cover = layout_key == "cover-image" and not (page.get("image") or reserve_image)
    if focus and (layout_key in composition.RENDERERS or layout_key in ("chart", "table") or image_cover):
        # A rejected composition must not leave shapes, IDs or soft-truncated strings behind.
        trial = Slide(resolved_theme, role, pm_root or PM_ROOT, assets, group_precision=2)
        trial.measure = editorial_measure(trial.measure)
        try:
            if role != "cover":
                composition.heading(trial, page, index, ending=role == "ending")
            if layout_key in ("chart", "table"):
                renderer(trial, page, index, editorial=True)
            elif image_cover:
                composition.cover(trial, page)
            elif layout_key == "comparison" and (rates := comparison_rates(page["blocks"])):
                draw_rates(trial, page["blocks"], *rates)
            else:
                composition.RENDERERS[layout_key](trial, page)
        except ValueError:
            # Preserve the historical fallback's original group coordinates.
            focus = False
        else:
            if language:
                trial.root.set("lang", language)
            return trial.bytes()
    slide = Slide(resolved_theme, role, pm_root or PM_ROOT, assets, soft=soft,
                  group_precision=2 if focus else 3)
    if language:
        slide.root.set("lang", language)
    if role in {"content", "ending"}:
        header(slide, page, index)
    if reserve_image and layout_key in {"cover-image", "visual"}:
        renderer(slide, page, index, reserve_image=True)
    else:
        renderer(slide, page, index)
    return slide.bytes()
