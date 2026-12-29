"""Bounded edits for an author's response in the same Studio session."""

import copy
import json

from design_system import blueprint, consistency


class PageCompileIssue(ValueError):
    def __init__(self, page, layout, issue, *, prefix=""):
        super().__init__(f"{prefix}第 {page} 页（{layout}）：{issue}")
        self.page = page


class DataConflict(PageCompileIssue):
    """A correction must preserve the source of the numerical evidence."""


def _shape(deck):
    sections = deck.get("sections") if isinstance(deck, dict) else None
    if not isinstance(sections, list) or not 1 <= len(sections) <= 5:
        return
    sizes = []
    for section in sections:
        rows = section.get("slides") if isinstance(section, dict) else None
        if not isinstance(rows, list) or not 1 <= len(rows) <= 60:
            return
        if not all(isinstance(row, dict) for row in rows):
            return
        sizes.append(len(rows))
    return tuple(sizes) if sum(sizes) <= 60 else None


def structure_context(raw, target):
    """Describe mutually visible page constraints before the single v2 repair."""
    if not (shape := _shape(raw)):
        return "", False
    total = sum(shape)
    chapters = [f"第 {n} 章 {size} 页" for n, size in enumerate(shape, 1)]
    requires_full = bool(target and total != target)
    problems = []
    covers = transitions = number = 0
    previous_layout = None
    for section in raw["sections"]:
        for chapter_position, page in enumerate(section["slides"], 1):
            number += 1
            layout = page.get("layout")
            rules = blueprint.LAYOUTS.get(layout) if isinstance(layout, str) else None
            if not rules:
                continue
            role = rules[1]
            covers += role == "cover"
            transitions += role == "section"
            if role == "cover" and number != 1:
                problems.append(f"第 {number} 页是封面，封面若使用只能位于整稿第 1 页。")
                requires_full = True
            if role == "section" and chapter_position != 1:
                problems.append(f"第 {number} 页是独立章节过渡，但处于该章第 {chapter_position} 张。过渡若使用只能位于章首。")
                requires_full = True
            if layout == previous_layout and layout != "chart":
                problems.append(f"第 {number - 1}–{number} 页连续使用 {layout} 版式。")
                requires_full = True
            previous_layout = layout
            if layout in blueprint.METRIC_LIMITS:
                minimum, maximum = blueprint.METRIC_LIMITS[layout]
                metrics = page.get("metrics")
                count = len(metrics) if isinstance(metrics, list) else int(layout == "case" and isinstance(metrics, dict))
                if not minimum <= count <= maximum:
                    expected = str(minimum) if minimum == maximum else f"{minimum}–{maximum}"
                    problems.append(f"第 {number} 页的 {layout} 版式现有 {count} 项指标，要求 {expected} 项。")
    summary = f"上次蓝图共 {total} 页" + (f"，本轮要求 {target} 页" if target else "")
    summary += f"。{'，'.join(chapters)}。其中封面 {covers} 页、独立章节过渡 {transitions} 页、其余 {total - covers - transitions} 页。"
    if problems:
        summary += " 同轮还需核对：" + " ".join(problems)
    return summary, requires_full


def argument_role_context(issues):
    pages = sorted({issue.page for issue in issues if isinstance(issue, blueprint.InvalidPage)
                    and str(issue).endswith(("的背景或回顾不能登记为主论据。", "需要独立的主论证模块。"))})
    if not pages:
        return ""
    listed = "、".join(str(page) for page in pages)
    return (f" 第 {listed} 页请同时核对两条规则。内容页和结尾页保留至少一个独立的主论证模块，"
            "令其 argumentRole=primary，正文给出推进本页判断的依据。背景和回顾模块的证据角色只用 context。"
            "调整引用时逐条核对它实际支持哪个模块，再填写 primary 或 context。")


def locate(raw, issue, *, facts, target, current=False):
    """Work only on well-indexed drafts. Reserve full repair for global errors."""
    if not isinstance(issue, (PageCompileIssue, blueprint.InvalidPage, blueprint.InvalidReferences)):
        return ()
    shape = _shape(raw)
    issues = issue.issues if isinstance(issue, blueprint.InvalidReferences) else (issue,)
    if not shape or (target and sum(shape) != target) or not all(1 <= row.page <= sum(shape) for row in issues):
        return ()
    pages = blueprint.pages_of(raw)
    found = {row.page: row for row in issues}
    if len(found) > 3:
        return ()
    fact_ids = {row["fact_id"]: row["claim"] for row in facts}
    claims = {key: consistency.clean(value) for key, value in fact_ids.items()}
    # Validate individual pages only. Cross-page rules still run on the assembled deck.
    for n, row in enumerate(pages, 1):
        if n in found:
            continue
        try:
            page, _ = blueprint.slide_blueprint(row, n, "", fact_ids, reject_unknown_evidence=current)
        except ValueError as exc:
            found[n] = blueprint.InvalidPage(n, exc)
        else:
            if problem := consistency.issue(page, claims):
                found[n] = DataConflict(n, page["layout"], problem)
        if len(found) > 3:
            return ()
    if sum(len(json.dumps(pages[n-1], ensure_ascii=False)) for n in found) > 24000:
        return ()
    return tuple(found[n] for n in sorted(found))


def request(raw, issues):
    pages = blueprint.pages_of(raw)
    if len(issues) == 1:
        number = issues[0].page
        prefix = f"只修正第 {number} 页的"
        reply = f'{{"page":{number},"slide":修正后的完整单页对象}}'
    else:
        numbers = "、".join(str(issue.page) for issue in issues)
        prefix = f"只修正第 {numbers} 页的"
        items = ",".join(f'{{"page":{issue.page},"slide":完整单页对象}}' for issue in issues)
        reply = '{"repairs":[' + items + ']}'
    if any(isinstance(issue, DataConflict) for issue in issues):
        policy = "数字冲突及列出的问题。依据原材料重算标题、图表、正文和讲稿，禁止凭空改数。"
    elif any(isinstance(issue, blueprint.InvalidPage) for issue in issues):
        policy = "内容或字段问题。按逐页说明补齐字段，正文写明方法或差异。"
    else:
        policy = "排版问题。优先选能容纳原内容的版式。"
    originals = []
    for issue in issues:
        n = issue.page
        adjacent = [pages[i].get("layout") for i in (n-2, n) if 0 <= i < len(pages)]
        originals.append({"page": n, "issue": str(issue), "adjacentLayouts": adjacent, "slide": pages[n-1]})
    return (prefix + policy + "保留原论点、原生图表、指标、讲稿要点和事实引用。Studio 保留其他页和篇章并复核整稿。"
            f"只回传 JSON 对象 {reply}。\n"
            + json.dumps(originals, ensure_ascii=False, separators=(",", ":")))


def splice(result, original, numbers):
    """Accept a full reply as a carrier only. Never replace another page or the deck."""
    shape = _shape(original)
    if (not shape or not numbers or any(type(n) is not int or not 1 <= n <= sum(shape) for n in numbers)
            or len(set(numbers)) != len(numbers)):
        raise ValueError("修复页超出原蓝图范围。")
    if isinstance(result.get("proposal"), dict):
        result = result["proposal"].get("blueprint")
    if not isinstance(result, dict):
        raise ValueError("请按指定页码提供完整的单页对象。")
    if "sections" in result:
        if _shape(result) != shape:
            raise ValueError("修复回复更改了原篇章页数，请仅返回指定页。")
        pages = blueprint.pages_of(result)
        items = [{"page": n, "slide": pages[n-1]} for n in numbers]
    else:
        items = result.get("repairs", [result])
    if not isinstance(items, list) or len(items) != len(numbers):
        raise ValueError("修复回复的页面数量与请求不一致。")
    changes = {}
    prior = blueprint.pages_of(original)
    for item in items:
        n = item.get("page") if isinstance(item, dict) else None
        if type(n) is not int or n not in numbers or n in changes:
            raise ValueError("修复回复的页码不在请求内或重复。")
        slide = item.get("slide")
        if not isinstance(slide, dict) or ("page" in slide and (type(slide["page"]) is not int or slide["page"] != n)):
            raise ValueError(f"第 {n} 页修复回复缺少完整单页对象或页码不符。")
        source = prior[n-1]
        field = "metrics" if source.get("layout") == "case" else source.get("layout")
        if field in ("chart", "table", "metrics") and source.get(field):
            if not slide.get(field) or slide.get("layout") != source["layout"]:
                raise ValueError(f"第 {n} 页修复不能删除原生图表、表格或指标。")
        # A focused response may omit unchanged optional prose and artwork.
        # Keep valid source fields without reintroducing malformed values.
        replacement = dict(slide)
        for key, limit in (("notes", 2200), ("hero", 24), ("image", 240), ("imagePrompt", 240)):
            value = source.get(key)
            if key != "notes" and source.get("layout") != slide.get("layout"):
                continue
            if (isinstance(value, str) and 0 < len(value.strip()) <= limit
                    and not str(replacement.get(key) or "").strip()):
                replacement[key] = value
        changes[n] = replacement
    draft = copy.deepcopy(original)
    index = 0
    for section in draft["sections"]:
        for offset in range(len(section["slides"])):
            index += 1
            if index in changes:
                section["slides"][offset] = copy.deepcopy(changes[index])
    return draft
