"""The content contract shared by planning, confirmation and deterministic compilation."""

import hashlib
import json
import math
import re
import unicodedata
from difflib import SequenceMatcher

from design_system import consistency
from design_system.layouts import LAYOUTS
from design_system.themes import THEMES

SCHEMA = "ppt-studio.deck-blueprint.v1"
TONES = {"formal": "platinum", "dramatic": "obsidian", "expressive": "editorial",
         "analytical": "analytics", "instructional": "clarity"}
STYLE_THEME = {
    "swiss-minimal": "platinum",
    "soft-rounded": "clarity",
    "glassmorphism": "obsidian",
    "dark-tech": "obsidian",
    "blueprint": "obsidian",
    "editorial": "editorial",
    "photo-editorial": "editorial",
    "data-dashboard": "analytics",
    "data-journalism": "analytics",
    "brutalist": "editorial",
    "memphis": "clarity",
    "zine": "editorial",
    "vintage-poster": "editorial",
    "paper-cut": "editorial",
    "sketch-notes": "editorial",
    "ink-notes": "editorial",
    "chalkboard": "obsidian",
    "ink-wash": "editorial",
    "pixel-art": "obsidian",
}
NATIVE_CHARTS = {"column", "bar", "line", "area", "pie", "doughnut", "waterfall"}
METRIC_LIMITS = {"case": (1, 1), "metrics": (3, 4)}
_REPEAT_THRESHOLD = .84


def eligible(job):
    options = job.get("options") or {}
    return (job.get("mode") in {"dialog", "doc"} and job.get("ratio") in (None, "", "ppt169")
            and not any(job.get(key) for key in ("template", "templates", "postprocess"))
            and options.get("animations") != "custom" and options.get("authoring") != "freeform")


def theme_options():
    return {key: {"label": theme.label, "colors": [theme.background, theme.primary, theme.accent, theme.ink]}
            for key, theme in THEMES.items()}


def theme_for(tone, visual_style=None):
    return visual_style if visual_style in THEMES else STYLE_THEME.get(visual_style, TONES.get(tone, "platinum"))


_TONE_ALIASES = {
    "platinum": "formal", "obsidian": "dramatic", "editorial": "expressive",
    "analytics": "analytical", "clarity": "instructional",
    "business": "formal", "executive": "formal", "corporate": "formal",
    "professional": "formal", "tech": "dramatic", "dark": "dramatic",
    "data": "analytical", "training": "instructional", "education": "instructional",
}
_CHART_TYPE_ALIASES = {
    "donut": ("doughnut", None),
    "column_chart": ("column", None),
    "bar_chart": ("bar", None),
    "line_chart": ("line", None),
    "area_chart": ("area", None),
    "pie_chart": ("pie", None),
    "stacked_bar": ("bar", "stacked"),
    "stacked_column": ("column", "stacked"),
    "clustered_bar": ("bar", "clustered"),
    "clustered_column": ("column", "clustered"),
}


def _strip_controls(text):
    return "".join(char for char in text if unicodedata.category(char) != "Cc" or char in "\t\n\r")


def _coerce_text(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return f"{value:g}" if isinstance(value, float) else str(value)
    return value


def plain(value, label, minimum, maximum, *, coerce=False):
    if coerce:
        value = _coerce_text(value)
    if not isinstance(value, str):
        raise ValueError(f"{label} 必须为文本。")
    value = " ".join(_strip_controls(value).split())
    if not minimum <= len(value) <= maximum:
        raise ValueError(f"{label} 需为 {minimum}–{maximum} 字符。")
    return value


def list_items(value, label, minimum, maximum):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise ValueError(f"{label} 需有 {minimum}–{maximum} 项。")
    return value


def comparison_key(value):
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


def repeats(first, second):
    return _similar_keys(comparison_key(first), comparison_key(second))


def _similar_keys(a, b):
    return bool(a and b and (a == b or (min(len(a), len(b)) >= 6
                                        and SequenceMatcher(None, a, b, autojunk=False).ratio() >= _REPEAT_THRESHOLD)))


class _TextIndex:
    """A deck-local multiset intersection bounds the matching blocks of SequenceMatcher."""

    def __init__(self):
        self.positions = {}
        self.entries = []

    def add(self, text, page):
        key = comparison_key(text)
        if not key:
            return None
        # Give the nth occurrence of each character its own bit. The intersection
        # counts the most characters that could match even if order were ignored.
        seen = {}
        mask = 0
        for char in key:
            count = seen.get(char, 0)
            bit = self.positions.setdefault((char, count), len(self.positions))
            mask |= 1 << bit
            seen[char] = count + 1
        for prior, prior_mask, number in self.entries:
            if number == page:
                continue
            if 2 * (mask & prior_mask).bit_count() / (len(key) + len(prior)) < _REPEAT_THRESHOLD:
                continue
            if _similar_keys(key, prior):
                return number
        self.entries.append((key, mask, page))
        return None


def prose(value, label):
    value = plain(value, label, 16, 260)
    cjk = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", value))
    words = len(re.findall(r"\b[\w]+\b", value))
    if len(comparison_key(value)) < 16 or (cjk < 10 and words < 7):
        raise ValueError(f"{label} 需说明因果、方法或差异，补写完整句。")
    parts = [part for part in re.split(r"[:：；;。]", value) if part.strip()]
    if len(parts) > 1 and all(len(comparison_key(part)) < 8 for part in parts):
        raise ValueError(f"{label} 由简短标签组成，补写完整句。")
    return value


def numeric(value, label):
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").rstrip("%")
        try:
            value = float(cleaned) if "." in cleaned or "e" in cleaned.lower() else int(cleaned)
        except ValueError:
            pass
    if type(value) not in (int, float) or abs(value) > 1e18 or not math.isfinite(value):
        raise ValueError(f"{label} 必须为有限数值。")
    return value


def chart_data(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} 缺少受支持的原生图表类型。")
    raw_kind = str(value.get("type") or "").strip().lower()
    inferred_grouping = None
    if raw_kind in _CHART_TYPE_ALIASES:
        raw_kind, inferred_grouping = _CHART_TYPE_ALIASES[raw_kind]
    if raw_kind not in tuple(NATIVE_CHARTS):
        raise ValueError(f"{label} 缺少受支持的原生图表类型。")
    kind = raw_kind
    limit = 24 if kind in {"line", "area", "column"} else 12
    categories = [plain(item, label, 1, 30, coerce=True)
                  for item in list_items(value.get("categories"), label, 2, limit)]
    if len(set(categories)) != len(categories):
        seen = {}
        deduped = []
        for item in categories:
            seen[item] = seen.get(item, 0) + 1
            deduped.append(item if seen[item] == 1 else f"{item}({seen[item]})"[:30])
        categories = deduped
    single = kind in {"pie", "doughnut", "waterfall"}
    series = []
    for item in list_items(value.get("series"), label, 1, 1 if single else 4):
        if not isinstance(item, dict):
            raise ValueError(f"{label} 的系列无效。")
        values = list_items(item.get("values"), label, len(categories), len(categories))
        points = [None if val is None and kind in {"line", "area"} else numeric(val, label) for val in values]
        if all(val is None for val in points):
            raise ValueError(f"{label} 至少需要一个有效数据点。")
        series.append({"name": plain(item.get("name"), label, 1, 36, coerce=True), "values": points})
    if kind in {"pie", "doughnut"} and (min(series[0]["values"]) < 0 or not sum(series[0]["values"])):
        raise ValueError(f"{label} 的饼环数据需为非负值，且至少一项为正。")
    result = {"type": kind, "categories": categories, "series": series, "show_legend": kind != "waterfall"}
    grouping = value.get("grouping") or inferred_grouping
    if kind in {"bar", "column", "line", "area"} and grouping in ("standard", "clustered", "stacked"):
        result["grouping"] = grouping
    if kind == "waterfall":
        raw_totals = value.get("subtotals")
        totals = list_items([] if raw_totals is None else raw_totals, label, 0, len(categories))
        if any(type(item) is not int or not 0 <= item < len(categories) for item in totals):
            raise ValueError(f"{label} 的小计位置无效。")
        result["subtotals"] = sorted(set(totals))
    return result


def table_data(value, label):
    if not isinstance(value, dict):
        raise ValueError(f"{label} 缺少表格数据。")
    columns = [plain(item, label, 1, 30, coerce=True) for item in list_items(value.get("columns"), label, 2, 6)]
    rows = [[plain("—" if item is None or (isinstance(item, str) and not item.strip()) else item, label, 1, 54, coerce=True)
             for item in list_items(row, label, len(columns), len(columns))]
            for row in list_items(value.get("rows"), label, 1, 7)]
    raw_num = value.get("numericColumns")
    numeric_columns = list_items([] if raw_num is None else raw_num, label, 0, len(columns))
    if any(type(v) is not int or not 0 <= v < len(columns) for v in numeric_columns):
        raise ValueError(f"{label} 包含无效数值列编号。")
    return {"columns": columns, "rows": rows, "numericColumns": sorted(set(numeric_columns))}


def _reference_key(reference):
    if isinstance(reference, str):
        return reference.strip(), False
    if not isinstance(reference, dict):
        return None, False
    primary, alias = (reference.get(key) for key in ("id", "ref"))
    primary = primary.strip() if isinstance(primary, str) else None
    alias = alias.strip() if isinstance(alias, str) else None
    conflict = "id" in reference and "ref" in reference and primary != alias
    return (primary if "id" in reference else alias), conflict


def has_primary_reference(deck, known_ids):
    for page in pages_of(deck):
        blocks = page.get("blocks")
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if not isinstance(block, dict) or block.get("argumentRole", "primary") != "primary":
                continue
            refs = block.get("evidence")
            if isinstance(refs, (str, dict)):
                refs = [refs]
            if not isinstance(refs, list):
                continue
            for ref in refs:
                key, conflict = _reference_key(ref)
                role = ref.get("role") if isinstance(ref, dict) else None
                if not conflict and key in known_ids and role in (None, "", "primary"):
                    return True
    return False


def _current_reference(reference, fact_ids, argument_role, main_facts, primary):
    key, conflict = _reference_key(reference)
    if conflict or key not in fact_ids:
        return reference
    role = reference.get("role") if isinstance(reference, dict) else None
    if role not in (None, ""):
        return {"id": key, "role": role}
    claim = comparison_key(fact_ids[key])
    already_primary = claim in main_facts or any(comparison_key(fact_ids[ref]) == claim for ref in primary)
    return {"id": key, "role": "primary" if argument_role == "primary" and not already_primary else "context"}


def slide_blueprint(raw, index, section, fact_ids, *, reject_unknown_evidence=False, main_facts=()):
    label = f"第 {index} 页"
    if not isinstance(raw, dict) or raw.get("layout") not in tuple(LAYOUTS):
        raise ValueError(f"{label} 缺少有效版式。")
    layout = raw["layout"]
    _, role, (minimum, maximum), _ = LAYOUTS[layout]
    page = {"layout": layout, "page": index, "eyebrow": section,
            "title": plain(raw.get("title"), f"{label}主标题", 6, 100),
            "lead": plain(raw.get("lead"), f"{label}导语", 8, 130)}
    if repeats(page["title"], page["lead"]):
        raise ValueError(f"{label}导语重复主标题，补充其逻辑或边界。")
    for key, limit in (("image", 240), ("imagePrompt", 240), ("notes", 2200)):
        value = raw.get(key)
        if value is not None and (not isinstance(value, str) or value.strip()):
            page[key] = plain(value, f"{label} {key}", 1, limit)
    hero = raw.get("hero")
    if isinstance(hero, dict):
        hero = hero.get("value")
    hero = _coerce_text(hero)
    if layout in {"cover-hero", "flywheel"}:
        if hero is not None and (not isinstance(hero, str) or hero.strip()):
            page["hero"] = plain(hero, f"{label} hero", 1, 24)
    elif layout == "cover-image" and isinstance(hero, str) and 1 <= len(hero.strip()) <= 24:
        page["hero"] = hero.strip()
    elif layout == "section" and isinstance(hero, str) and 1 <= len(hero.strip()) <= 4:
        page["hero"] = hero.strip()
    raw_blocks = raw.get("blocks")
    blocks = list_items([] if raw_blocks is None else raw_blocks, f"{label}论证模块", minimum, maximum)
    page["blocks"] = []
    primary = []
    for position, item in enumerate(blocks, 1):
        stem = f"{label}模块 {position}"
        if not isinstance(item, dict):
            raise ValueError(f"{stem} 格式错误。")
        heading = plain(item.get("heading"), f"{stem}标题", 2, 55, coerce=True)
        body = prose(item.get("body"), f"{stem} 正文")
        anchor = plain(item.get("anchor"), f"{stem}锚点", 2, 65, coerce=True)
        if repeats(heading, body) or any(repeats(body, prior["body"]) for prior in page["blocks"]):
            raise ValueError(f"{stem}重复标题或其他论证，请补充独立证据。")
        evidence = []
        argument_role = item.get("argumentRole")
        if argument_role is None:
            argument_role = "primary"
        if argument_role not in ("primary", "context", "recap"):
            raise ValueError(f"{stem}论证角色无效。")
        raw_evidence = item.get("evidence")
        if reject_unknown_evidence and isinstance(raw_evidence, (str, dict)):
            raw_evidence = [raw_evidence]
        references = list_items([] if raw_evidence is None else raw_evidence, f"{stem}事实", 0, 6) if fact_ids or reject_unknown_evidence else []
        for reference in references:
            if reject_unknown_evidence:
                key, conflict = _reference_key(reference)
                if conflict or key not in fact_ids:
                    raise ValueError(f"{stem}引用了未核实事实或给出了相互矛盾的编号。")
                reference = _current_reference(reference, fact_ids, argument_role, main_facts, primary)
            if (not isinstance(reference, dict) or reference.get("id") not in tuple(fact_ids)
                    or reference.get("role") not in ("primary", "context")):
                allowed = "、".join(fact_ids)
                raise ValueError(f"{stem}引用了未核实事实或缺少论证角色。合法事实编号：{allowed}。")
            evidence.append({"id": reference["id"], "role": reference["role"]})
            if reference["role"] == "primary":
                if argument_role != "primary":
                    raise ValueError(f"{stem}的背景或回顾不能登记为主论据。")
                primary.append(reference["id"])
        page["blocks"].append({"heading": heading, "body": body, "anchor": anchor,
                               "evidence": evidence, "argumentRole": argument_role})
    if role in {"content", "ending"}:
        if not any(block["argumentRole"] == "primary" for block in page["blocks"]):
            raise ValueError(f"{label}需要独立的主论证模块。")
        if sum(block["argumentRole"] == "recap" for block in page["blocks"]) > 1:
            raise ValueError(f"{label}只保留一段必要回顾。")
        page["takeaway"] = plain(raw.get("takeaway"), f"{label}决策启示", 10, 130)
        if len(comparison_key(page["title"])) < 6:
            raise ValueError(f"{label}主标题须给出一个具体判断。")
        if any(repeats(page["takeaway"], text) for text in (page["title"], page["lead"])):
            raise ValueError(f"{label}决策启示重复标题或导语，请写清下一步决策。")
    if layout == "chart":
        page["chart"] = chart_data(raw.get("chart"), f"{label}图表")
    elif layout == "table":
        page["table"] = table_data(raw.get("table"), f"{label}表格")
    elif layout in METRIC_LIMITS:
        minimum, maximum = METRIC_LIMITS[layout]
        raw_metrics = raw.get("metrics")
        if layout == "case" and isinstance(raw_metrics, dict):
            raw_metrics = [raw_metrics]
        page["metrics"] = []
        for metric in list_items(raw_metrics, f"{label}指标", minimum, maximum):
            if not isinstance(metric, dict):
                raise ValueError(f"{label}指标格式无效。")
            page["metrics"].append({"value": plain(metric.get("value"), f"{label}指标数值", 1, 14, coerce=True),
                                    "label": plain(metric.get("label"), f"{label}指标名称", 2, 50, coerce=True)})
    return page, primary


class InvalidPage(ValueError):
    """A specific slide can be corrected without replacing the other sections."""

    def __init__(self, page, problem):
        super().__init__(str(problem))
        self.page = page


class InvalidReferences(ValueError):
    def __init__(self, issues):
        self.issues = issues
        super().__init__("\n".join(str(issue) for issue in issues))


def _reference_issues(sections, fact_ids):
    issues, number = [], 0
    allowed = "、".join(fact_ids) or "无"
    for section in sections:
        if not isinstance(section, dict) or not isinstance(section.get("slides"), list):
            continue
        for page in section["slides"][:60]:
            number += 1
            if number > 60:
                return issues
            if not isinstance(page, dict) or not isinstance(page.get("blocks"), list):
                continue
            messages = []
            for position, item in enumerate(page["blocks"][:12], 1):
                refs = item.get("evidence") if isinstance(item, dict) else None
                refs = [refs] if isinstance(refs, (str, dict)) else refs
                if not isinstance(refs, list):
                    continue
                unknown, ambiguous, malformed = set(), False, False
                for ref in refs[:6]:
                    key, conflict = _reference_key(ref)
                    if conflict:
                        ambiguous = True
                    elif key not in fact_ids:
                        if key and re.fullmatch(r"F[0-9]{3,8}", key):
                            unknown.add(key)
                        else:
                            malformed = True
                if unknown:
                    messages.append(f"模块 {position}引用了未登记事实 {'、'.join(sorted(unknown))}")
                if ambiguous or malformed:
                    messages.append(f"模块 {position}的引用编号{'有冲突' if ambiguous else '无效'}")
            if messages:
                issues.append(InvalidPage(number, f"第 {number} 页：" + "；".join(messages) + f"。合法事实编号：{allowed}。"))
    return issues


def deck_blueprint(raw, *, facts=(), target=None, visual_style=None, require_evidence=False, reject_unknown_evidence=False):
    if not isinstance(raw, dict):
        raise ValueError("需提交金字塔篇章蓝图。")
    schema = raw.get("schema")
    if schema is not None and str(schema).strip() != SCHEMA:
        raise ValueError("需提交金字塔篇章蓝图。")
    if schema is None and not isinstance(raw.get("sections"), list):
        raise ValueError("需提交金字塔篇章蓝图。")
    thesis = plain(raw.get("thesis"), "整稿主论断", 10, 220)
    sections = list_items(raw.get("sections"), "篇章", 1, 5)
    raw_tone = str(raw.get("tone") or "").strip().lower()
    tone = raw_tone if raw_tone in tuple(TONES) else _TONE_ALIASES.get(raw_tone)
    if tone not in tuple(TONES):
        raise ValueError("需明确演示的视觉调性。")
    fact_ids = {row["fact_id"]: row["claim"] for row in facts}
    if reject_unknown_evidence and (issues := _reference_issues(sections, fact_ids)):
        raise InvalidReferences(issues)
    deck = {"schema": SCHEMA, "thesis": thesis, "tone": tone, "theme": theme_for(tone, visual_style), "sections": []}
    if visual_style and visual_style in STYLE_THEME:
        deck["visualStyle"] = visual_style
    previous_layout = None
    seen_questions, main_facts, main_data = [], {}, {}
    seen_titles, arguments = _TextIndex(), _TextIndex()
    index, count_content = 0, 0
    for section in sections:
        if not isinstance(section, dict):
            raise ValueError("篇章格式无效。")
        name = plain(section.get("title"), "篇章标题", 2, 45)
        question = plain(section.get("question"), f"{name}的核心问题", 8, 130)
        if any(repeats(question, prior) for prior in seen_questions):
            raise ValueError(f"篇章「{name}」与前章解决同一问题。")
        seen_questions.append(question)
        pages = []
        for raw_page in list_items(section.get("slides"), f"{name}的页面", 1, 60):
            index += 1
            if index > 60:
                raise ValueError("蓝图超过 60 页，请精简至 60 页以内。")
            try:
                page, primary = slide_blueprint(raw_page, index, name, fact_ids, reject_unknown_evidence=reject_unknown_evidence,
                                                main_facts=main_facts)
            except ValueError as exc:
                raise InvalidPage(index, exc) from exc
            if previous_layout == page["layout"] and page["layout"] != "chart":
                raise InvalidPage(index, f"第 {index-1}–{index} 页连续使用同一版式。")
            role = LAYOUTS[page["layout"]][1]
            if (role == "cover" and index != 1) or (role == "section" and pages):
                raise InvalidPage(index, f"第 {index} 页的开场或章节过渡位置不正确。")
            if role in {"content", "ending"}:
                count_content += 1
            if seen_titles.add(page["title"], index):
                raise InvalidPage(index, f"第 {index} 页标题与其他页的主论点重复。")
            for block in page["blocks"]:
                if block["argumentRole"] != "primary":
                    continue
                if prior_page := arguments.add(block["body"], index):
                    raise InvalidPage(index, f"第 {index} 页「{block['heading']}」重复第 {prior_page} 页的主论证正文。")
            for fact in primary:
                claim = comparison_key(fact_ids[fact])
                if claim in main_facts and main_facts[claim] != index:
                    raise ValueError(f"第 {index} 页的 {fact} 已作为第 {main_facts[claim]} 页的主论据。")
                main_facts[claim] = index
            data = page.get("chart") or page.get("table") or page.get("metrics")
            if data:
                if "chart" in page:
                    data = (data["categories"], [item["values"] for item in data["series"]])
                elif "table" in page:
                    data = data["rows"]
                identity = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                if identity in main_data:
                    raise ValueError(f"第 {index} 页重复使用第 {main_data[identity]} 页的核心数据。")
                main_data[identity] = index
            pages.append(page)
            previous_layout = page["layout"]
        deck["sections"].append({"title": name, "question": question, "slides": pages})
    if not 1 <= index <= 60 or target and index != target:
        raise ValueError(f"蓝图共 {index} 页，任务要求 {target or '1–60'} 页。")
    if count_content >= 3 and len(sections) < 3:
        raise ValueError("至少组织三个递进篇章，分别解决不同问题。")
    if require_evidence and fact_ids and not main_facts:
        if reject_unknown_evidence:
            raise ValueError("已核实的公开原文尚未关联到实际使用的页面。")
        raise ValueError("请将本轮核实的事实以主论据角色映射到具体页面。")
    return deck


def with_page_titles(deck, edits):
    """Apply only title changes to a private copy of the server-side proposal."""
    if not isinstance(deck, dict) or not isinstance(edits, dict) or not 1 <= len(edits) <= 60:
        raise ValueError("请在当前逐页方案中修改标题。")
    pages = pages_of(deck)
    if not set(edits).issubset({str(i) for i in range(1, len(pages) + 1)}):
        raise ValueError("要修改的页面不在此方案中。")
    titles = _TextIndex()
    sections = []
    for section in deck["sections"]:
        slides = []
        for page in section["slides"]:
            number = page["page"]
            if str(number) in edits:
                title = plain(edits[str(number)], f"第 {number} 页标题", 6, 100)
                if (len(comparison_key(title)) < 6 or repeats(title, page["lead"])
                        or (page.get("takeaway") and repeats(title, page["takeaway"]))):
                    raise ValueError(f"请为第 {number} 页填写与导语、结论不同的具体标题。")
                page = dict(page, title=title)
                if conflict := consistency.chart_issue(page):
                    raise ValueError(f"第 {number} 页{conflict}")
            if prior := titles.add(page["title"], number):
                raise ValueError(f"第 {number} 页标题与第 {prior} 页重复。")
            slides.append(page)
        sections.append(dict(section, slides=slides))
    return dict(deck, sections=sections)


def pages_of(deck):
    return [page for section in deck["sections"] for page in section["slides"]]


DECK_PROTOCOL = """
金字塔蓝图返回一个 JSON 对象，字段为 schema="ppt-studio.deck-blueprint.v1"、thesis（主张 10–220 字）、tone（formal/dramatic/expressive/analytical/instructional）、sections 数组。
每章含 title（2–45 字）、question（8–130 字）、slides 数组。内容页与行动页合计达到三页须有 3–5 章，每章回答不同的问题，整稿页数包含封面和过渡页。
"""


PAGE_PROTOCOL = """
每页含 layout、title（具体结论，建议 8–24 字）、lead（补充依据，建议 12–35 字）。封面只放首张，section 只放章首，两者省略 blocks 与 takeaway。
其余页含 takeaway（可执行的下一步，建议 12–32 字，勿重复标题或导语）和 blocks 数组。每个 block 含 heading（短语）、body（完整因果、方法或差异，至少 16 个有效文字）、anchor（关键数据、场景或证据，至少 2 字）。禁止重复主论点、整段正文和核心数据。
相邻页更换版式，连续 chart 除外。hero 可用于两种封面和 flywheel，限 1–12 字的核心数字或短词。section 可用短章号。省略无关字段。
按版式增加下列字段。所有数值及类别与材料一致。
chart={type,categories,series:[{name,values}],grouping?,subtotals?}，系列名标单位，values 与类别等长。column、line、area 接收 2–24 类，bar、pie、doughnut、waterfall 接收 2–12 类，后三种仅一组数据。超过 12 类用短标签。
table={columns,rows,numericColumns?}，2–6 列，1–7 行，行列对齐，数值列下标从 0 起。metrics 与 case 另有 metrics=[{label,value}]，分别 3–4 项和 1 项，每个 value 最多 14 个字符。
同口径百分比可在 pillars 或 comparison 的 anchor 中依同一顺序写「营收贡献45%；毛利率76%」。
各版式需要的 blocks 个数如下。
""" + "\n".join(f"{name} {label} {lo if lo == hi else f'{lo}–{hi}'}"
                 for name, (label, _, (lo, hi), _) in LAYOUTS.items())


PROTOCOL = DECK_PROTOCOL + PAGE_PROTOCOL
