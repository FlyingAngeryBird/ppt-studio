"""Content-first compositions. A failed strict fit falls back to the proven layout."""

import re

from design_system.compiler import Box, MARGIN, WIDTH, HEIGHT, group


VERSION = "focus-v1"
STAGE = Box(MARGIN, 217, WIDTH - 2 * MARGIN, 390)
_CLAUSE = re.compile(r"(?<![不未暂非无])(?:不?建议(?![书稿函表])|如何|为何|何时|能否|是否|仍需|有望|不宜|应当|预计将)")


def proofing_language(page):
    """Declare the script only when the opening text gives us a strong signal."""
    sample = " ".join(page.get(field) or "" for field in ("title", "lead"))
    kana = len(re.findall("[ぁ-ゖァ-ヶ]", sample))
    hangul = len(re.findall("[가-힣]", sample))
    if kana >= 3 and not hangul:
        return "ja-JP"
    if hangul >= 3 and not kana:
        return "ko-KR"
    if kana or hangul or len(re.findall("[一-鿿]", sample)) < 5:
        return
    simplified = set(sample).intersection("个扩营这项试样结复让记页审发读调简证画质间预议时销长进单门团据计实决线备场态导变标统与过组图开万数为观涨对")
    traditional = set(sample).intersection("個擴營這項試樣結複復讓記頁審發讀調簡證畫質間預議時銷長進單門團據計實決線備場態導變標統與過組圖開萬數為觀漲對")
    if len(simplified) >= 2 and not traditional:
        return "zh-CN"
    if len(traditional) >= 2 and not simplified:
        return "zh-TW"


def _rule(slide, x, y, w, color=None):
    slide.line(x, y, x + w, y, color=color or slide.theme.rule, weight=1.25)


def heading(slide, page, index, *, ending=False):
    t = slide.theme
    spoken = page.get("deliveryMode") == "spoken"
    with group(slide, "page-heading", Box(72, 24, 1136, 178)):
        slide.text(page.get("eyebrow", ""), Box(135, 31, 960, 25), 16, color=t.primary, bold=True,
                   min_size=13, single_line=True, field="篇章")
        slide.text(f"{index:02}", Box(1136, 28, 72, 27), 18, color=t.primary, align="end", bold=True)
        title = slide.text(page["title"], Box(MARGIN, 61, STAGE.w, 93), t.header + (6 if spoken else 2),
                           min_size=32, bold=True, max_lines=2, gap=1.16, field="标题", balance=True)
        y = 73 + title
        slide.text(page["lead"], Box(MARGIN, y, STAGE.w, 198 - y), 22 if spoken else 20,
                   min_size=16, color=t.muted, max_lines=3, gap=1.25, field="导语", balance=True)
    if not ending:
        with group(slide, "page-takeaway", Box(MARGIN, 632, STAGE.w, 66)):
            _rule(slide, MARGIN, 632, STAGE.w)
            slide.rect(Box(MARGIN, 632, 57, 4), t.primary)
            slide.text(page["takeaway"], Box(MARGIN, 644, STAGE.w, 52), 22 if spoken else 20,
                       bold=True, min_size=16, center=True, max_lines=2, balance=True, field="结论")


def _two_lines(slide, text, fit, width, *, headline=False):
    """Use a clause boundary without adding lines, shrinking or rewrapping manual breaks."""
    lines, size, dy, height = fit
    if len(lines) != 2 or len(text.splitlines()) != 1:
        return fit
    if headline:
        cuts = (match.start() for match in _CLAUSE.finditer(text))
    else:
        cuts = (match.end() for match in re.finditer(r"[。！？；](?=[一-鿿A-Za-z0-9])", text))
    candidates = []
    for cut in cuts:
        pair = [text[:cut], text[cut:]]
        if min(map(len, pair)) < 4:
            continue
        a, b = (slide.measure.width(part, size, headline) for part in pair)
        if max(a, b) <= width and min(a, b) >= .55 * max(a, b):
            candidates.append((abs(a - b), pair))
    return (min(candidates)[1], size, dy, height) if candidates else fit


def _headline(slide, text, box):
    """A punctuation break can separate a request from its qualification."""
    if "\n" not in text:
        for match in re.finditer(r"[，：；。！？]", text):
            a, b = text[:match.end()], text[match.end():]
            if min(len(a), len(b)) < 4 or min(len(a), len(b)) < max(len(a), len(b)) * .42:
                continue
            if slide.measure.width(text, 64, True) > box.w and max(slide.measure.width(s, 56, True) for s in (a, b)) <= box.w:
                text = a + "\n" + b
                break
    fit = slide.fit_text(text, box, 64, min_size=42, max_lines=5, bold=True, gap=1.17, field="封面标题")
    lines, size, dy, height = fit
    if len(lines) == 2 and re.fullmatch("[一-鿿A-Za-z0-9]+", text):
        return _two_lines(slide, text, fit, box.w, headline=True)
    if ("\n" in text or len(lines) < 2 or not re.search("[一-鿿]", text)
            or not re.search("[ ，。；：、]", text)):
        return fit
    # Keep the measured type size and line count. Select cuts across all lines,
    # favouring clause boundaries and avoiding isolated conjunctions.
    units = slide.measure.protected_units(text)
    if "".join(units) != text or not 1 < len(units) <= 100:
        return fit
    average = slide.measure.width(text, size, True) / len(lines)
    choices = {0: (0, [])}
    for row in range(len(lines)):
        remaining = len(lines) - row - 1
        next_choices = {}
        for start, (cost, prior) in choices.items():
            for end in range(start + 1, len(units) - remaining + 1):
                value = "".join(units[start:end]).strip()
                width = slide.measure.width(value, size, True)
                if width > box.w:
                    break
                if not value or (not remaining and end != len(units)):
                    continue
                score = cost + ((width - average) / size) ** 2 - .03 * remaining * width / size
                if remaining:
                    following = units[end]
                    if following.startswith(" ") or value.endswith(("，", "。", "；", "：", "、")):
                        score -= 4
                    if value.endswith(("和", "与", "的", "或", "及", "从", "把", "为")):
                        score += 8
                    if re.fullmatch("[一-鿿]+", value) and len(value) % 2:
                        score += 1.5
                if end not in next_choices or score < next_choices[end][0]:
                    next_choices[end] = score, prior + [value]
        choices = next_choices
    if len(units) not in choices:
        return fit
    return choices[len(units)][1], size, dy, height


def cover(slide, page):
    t = slide.theme
    agenda = page.get("agenda") or []
    hero = page.get("hero")
    if not hero and not agenda:
        raise ValueError("保留原封面构图。")
    # The edge-to-edge colour field and ascending lines are decoration, not a data plot.
    slide.rect(Box(760, 0, 520, HEIGHT), t.primary, id="cover-rail", data_pptx_role="decoration")
    for i in range(6):
        slide.node(slide.target, "line", x1=1122 + 23 * i, y1=1, x2=1279, y2=158 - 23 * i,
                   stroke=t.on_primary, stroke_width=2, stroke_opacity=.23, id=f"cover-stripe-{i+1}",
                   data_pptx_role="decoration")
    with group(slide, "cover-title", Box(MARGIN, 64, 622, 592)):
        slide.rect(Box(72, 82, 52, 5), t.primary)
        slide.text(page.get("eyebrow", ""), Box(140, 71, 551, 29), 19, bold=True, color=t.primary,
                   min_size=14, single_line=True, field="封面眉题")
        frame = Box(MARGIN, 0, 622, 302)
        fitted = _headline(slide, page["title"], frame)
        lead_box = Box(0, 0, 598, 160)
        lead = slide.fit_text(page["lead"], lead_box, 24, min_size=18, gap=1.36, field="封面导语")
        lead = _two_lines(slide, page["lead"], lead, lead_box.w)
        y = 375 - (fitted[-1] + 32 + lead[-1]) / 2
        slide.text(page["title"], Box(MARGIN, y, frame.w, frame.h), 64, bold=True, fitted=fitted, balance=True)
        slide.text(page["lead"], Box(MARGIN, y + fitted[-1] + 32, lead_box.w, lead_box.h), 24,
                   fitted=lead, color=t.muted, balance=True)
    with group(slide, "cover-summary", Box(804, 58, 420, 606)):
        y = 66
        if hero:
            box = Box(806, 70 if agenda else 215, 414, 161 if agenda else 275)
            slide.text(hero, box, 88, bold=True, min_size=36, max_lines=2, preferred_lines=1,
                       center=True, color=t.on_primary, field="封面焦点")
            y = 255
        if agenda:
            height = min(140, (668 - y) / len(agenda))
            top = y + (668 - y - height * len(agenda)) / 2
            for i, item in enumerate(agenda):
                row = top + i * height
                slide.node(slide.target, "line", x1=806, x2=1220, y1=row, y2=row, stroke=t.on_primary,
                           stroke_width=1.25, stroke_opacity=.42)
                slide.text(f"{i + 1:02}", Box(806, row + 15, 50, 33), 18, color=t.on_primary, bold=True)
                title_h = slide.text(item["title"], Box(862, row + 12, 358, min(50, height * .4)), 22,
                                     bold=True, color=t.on_primary, max_lines=2, min_size=16, field="目录标题")
                if item.get("question"):
                    slide.text(item["question"], Box(862, row + 19 + title_h, 358, height - title_h - 28), 16,
                               min_size=13.5, color=t.on_primary, gap=1.25, balance=True, field="目录问题")


def _story_block(slide, block, box, *, scale=1, reverse=False, center=False):
    """Fit the three actual strings together. Short evidence leaves the body more room."""
    t = slide.theme
    fields = (("heading", 22, 17, True, t.ink), ("body", 18, 15, False, t.muted),
              ("anchor", 16, 13.5, True, t.primary))
    values = [(block[key], start * scale, minimum, bold, t.on_primary if reverse else color)
              for key, start, minimum, bold, color in fields if block.get(key)]
    for step in range(12):
        gap = max(4, min(11, .055 * box.h) - step)
        fitted = []
        for value, start, minimum, bold, color in values:
            size = max(minimum, start - step * 1.25)
            info = slide.fit_text(value, Box(0, 0, box.w, 4096), size, bold=bold, gap=1.26, field="论据")
            fitted.append((value, info, bold, color))
        height = sum(info[-1] for _, info, _, _ in fitted) + (len(fitted) - 1) * gap
        if height <= box.h:
            break
        if all(start - step * 1.25 <= minimum for _, start, minimum, _, _ in values):
            raise ValueError("论据需要更大空间。")
    else:
        raise ValueError("论据需要更大空间。")
    y = box.y + ((box.h - height) / 2 if center else 0)
    for value, info, bold, color in fitted:
        slide.text(value, Box(box.x, y, box.w, info[-1]), info[1], bold=bold, color=color, fitted=info, balance=True)
        y += info[-1] + gap


def table_columns(slide, rows, box, inset, spoken):
    """Keep units on one line when the measured grid fits at full size."""
    count = len(rows[0])
    fallback = box.columns(count, 0), 16
    if any("\n" in cell for row in rows for cell in row):
        return fallback
    preferred = (24 if spoken else 21) if len(rows) <= 5 else (20 if spoken else 18)
    for size in range(preferred, 15, -1):
        # Keep native wrapping safe even when desktop fonts differ slightly.
        required = [
            max(box.w / count * .62,
                2 * inset + 6 + max(slide.measure.width(cell, size, r == 0 or c == 0) * 1.08
                                    for r, cell in enumerate(column)))
            for c, column in enumerate(zip(*rows, strict=True))
        ]
        spare = box.w - sum(required)
        if spare < 0 or 1.4 * size + 8 > box.h / len(rows):
            continue
        left, columns = box.x, []
        for i, need in enumerate(required):
            right = box.x + box.w if i == count - 1 else round(left + need + spare / count, 2)
            columns.append(Box(left, box.y, round(right - left, 2), box.h))
            left = right
        return columns, size
    return fallback


def side_notes(slide, blocks, frame):
    """Editorial rows beside a native object. The chart or table owns the largest area."""
    for i, (block, box) in enumerate(zip(blocks, frame.rows(len(blocks), 0), strict=True)):
        with group(slide, f"insight-{i+1}", box):
            if i:
                _rule(slide, box.x, box.y, box.w)
            _story_block(slide, block, Box(box.x, box.y + 6, box.w, box.h - 12), center=True)


def _sequence(slide, blocks, frame, *, scale=1):
    t = slide.theme
    for i, (block, box) in enumerate(zip(blocks, frame.rows(len(blocks), 0), strict=True)):
        with group(slide, f"step-{i+1}", box):
            if i:
                _rule(slide, box.x, box.y, box.w)
            slide.text(f"{i+1:02}", Box(box.x, box.y + 14, 58, 45), 29, bold=True, color=t.primary)
            _story_block(slide, block, Box(box.x + 64, box.y + 10, box.w - 64, box.h - 20),
                         scale=scale, center=True)


def _feature(slide, box):
    slide.rect(box, slide.theme.primary)
    slide.rect(Box(box.x + 30, box.y + 30, 58, 4), slide.theme.on_primary)


def evidence(slide, page):
    left = Box(MARGIN, STAGE.y, 393, STAGE.h)
    with group(slide, "leading-claim", left):
        _feature(slide, left)
        _story_block(slide, page["blocks"][0], Box(102, 271, 333, 306), scale=1.28, reverse=True, center=True)
    _sequence(slide, page["blocks"][1:], Box(504, 211, 704, 402))


def closing(slide, page):
    t = slide.theme
    left = Box(MARGIN, 217, 412, 436)
    with group(slide, "page-takeaway", left):
        _feature(slide, left)
        slide.text(page["takeaway"], Box(102, 268, 352, 344), 36, bold=True, min_size=22, color=t.on_primary,
                   center=True, gap=1.32, balance=True, field="决策请求")
    _sequence(slide, page["blocks"], Box(526, 205, 682, 460), scale=1.12)


def roadmap(slide, page):
    t = slide.theme
    blocks = page["blocks"]
    columns = STAGE.columns(len(blocks), 26)
    y = STAGE.y + 42
    for i, (block, col) in enumerate(zip(blocks, columns, strict=True)):
        last = i == len(columns) - 1
        region = Box(col.x, col.y, col.w if last else col.w + 26, col.h)
        with group(slide, f"milestone-{i+1}", region):
            slide.line(col.x + 48, y, col.x + region.w - (5 if last else 0), y,
                       color=t.primary, weight=2, arrow=last)
            slide.circle(col.x + 24, y, 24, t.primary)
            slide.text(f"{i+1:02}", Box(col.x, y - 18, 48, 36), 19, bold=True, align="middle",
                       color=t.on_primary, center=True)
            _story_block(slide, block, Box(col.x, y + 55, col.w, 283), scale=1.08)


def comparison(slide, page):
    t = slide.theme
    for i, (block, box) in enumerate(zip(page["blocks"], STAGE.columns(2, 36), strict=True)):
        with group(slide, f"comparison-{i}", box):
            slide.rect(Box(box.x, box.y, box.w, 5), t.primary if i == 0 else t.accent)
            slide.text(f"0{i+1}", Box(box.x, box.y + 20, 124, 60), 42, color=t.primary if i == 0 else t.ink, bold=True)
            _story_block(slide, block, Box(box.x, box.y + 94, box.w - 12, box.h - 94), scale=1.35)


def metrics(slide, page):
    t = slide.theme
    values = page["metrics"]
    boxes = [Box(72, 212, 373, 157), *Box(472, 212, 736, 157).columns(len(values) - 1, 26)]
    for i, (item, box) in enumerate(zip(values, boxes, strict=True)):
        with group(slide, f"metric-{i}", box):
            if not i:
                slide.rect(box, t.primary)
            slide.text(item["value"], Box(box.x + 18, 225, box.w - 36, 76), 61 if not i else 49,
                       color=t.on_primary if not i else t.primary, bold=True, single_line=True,
                       center=True, min_size=26, field="指标数值")
            slide.text(item["label"], Box(box.x + 18, 303, box.w - 36, 56), 18, bold=True,
                       color=t.on_primary if not i else t.muted, min_size=14.5, balance=True, field="指标名称")
    for i, (block, box) in enumerate(zip(page["blocks"], Box(72, 397, 1136, 210).columns(2, 42), strict=True)):
        with group(slide, f"argument-{i+1}", box):
            _rule(slide, box.x, box.y, box.w)
            _story_block(slide, block, Box(box.x, box.y + 18, box.w, 192), scale=1.08)


RENDERERS = {"cover-hero": cover, "comparison": comparison, "evidence": evidence,
             "roadmap": roadmap, "actions": closing, "metrics": metrics}
