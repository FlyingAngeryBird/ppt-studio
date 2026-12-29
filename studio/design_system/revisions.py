"""Private, deterministic draft edits. Only server-selected presentation fields are writable."""

import copy
import hashlib
import json
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext

from design_system import blueprint, claims, consistency as rules

_TEXT = {"lead": ("导语", 8, 130), "takeaway": ("结论", 10, 130), "notes": ("讲稿", 1, 2200),
         "hero": ("焦点", 1, 24)}
_BLOCK = {"heading": ("小标题", 2, 55), "body": ("正文", 16, 260), "anchor": ("锚点", 2, 65)}
_METRIC = {"label": ("指标名称", 2, 50), "value": ("指标值", 1, 14)}
_SECTION = {"section.title": ("章节名", 2, 45), "section.question": ("章节问题", 8, 130)}
_MAX_CHANGES = 256


def _index(n, size, offset=0):
    if type(n) is not int or not offset <= n < size + offset:
        raise ValueError("页码或单元格超出当前方案。")
    return n - offset


def _target(draft, pages, page, field):
    if not isinstance(field, str) or type(page) is not int:
        raise ValueError("无效的文字修改。")
    if page == 0 and field == "thesis":
        return draft, field, ("整稿主张", 10, 220)
    slide = pages[_index(page, len(pages), 1)]
    if field in _SECTION:
        for section in draft["sections"]:
            if section["slides"][0] is slide:
                return section, field.split(".")[1], _SECTION[field]
        raise ValueError("章节修改须指定该章第一页。")
    if field in _TEXT and (field in slide or field == "notes"):
        return slide, field, _TEXT[field]
    if m := re.fullmatch(r"(blocks|metrics)\.(\d{1,2})\.(heading|body|anchor|label|value)", field):
        seq = slide.get(m[1], ())
        schema = _BLOCK if m[1] == "blocks" else _METRIC
        if m[3] in schema:
            return seq[_index(int(m[2]), len(seq))], m[3], schema[m[3]]
    if m := re.fullmatch(r"table\.(\d)\.(\d)", field):
        rows = slide.get("table", {}).get("rows", ())
        row = rows[_index(int(m[1]), len(rows))]
        column = _index(int(m[2]), len(row))
        return row, column, (f"表格第 {int(m[1]) + 1} 行第 {column + 1} 列", 1, 54)
    raise ValueError("只能修改当前方案中的可编辑文字。")


def _chart_index(pages):
    result = defaultdict(list)
    for page in pages:
        for key, value in claims.chart_values(page.get("chart")).items():
            result[key].append((page["page"], value))
    return result


def _replacement(ref, value, raw):
    """Preserve stated precision for changes. Never round a direct chart value."""
    if ref.key.basis:
        direction = ref.direction
        if not value:
            return "持平", True
        if direction == "持平" or (value < 0) != (direction in claims._FALLING):
            direction = "下降" if value < 0 else "增长"
        step = Decimal(1).scaleb(ref.value.as_tuple().exponent)
        rounded = abs(value).quantize(step, rounding=ROUND_HALF_UP)
        if not rounded:
            rounded = abs(value).quantize(Decimal(".001"), rounding=ROUND_HALF_UP)
        if not rounded or len(str(rounded)) > 32:
            raise ValueError("变动幅度不适合用原精度表示，请先调整该段的表述。")
        return direction + format(rounded, "f") + (ref.key.unit if ref.direction == "持平" else ""), False
    places = max(0, -value.normalize().as_tuple().exponent, -ref.value.as_tuple().exponent)
    if places > 18:
        raise ValueError("精度超出可显示范围，请核对数值。")
    separator = "," if "," in raw or "，" in raw else ""
    return format(value, f"{separator}.{places}f"), False


def _total(text, refs, old, new):
    """An explicit two-period total in the same sentence can follow its two inputs."""
    if len(refs) != 2 or any(ref.key.basis for ref in refs):
        return
    a, b = refs
    if (a.key.metric != b.key.metric or a.key.unit != b.key.unit or a.key.period == b.key.period
            or a.key.metric.endswith("率") or a.key.metric in ("用户数", "客单价") or a.key.unit == "%"):
        return
    years = all(ref.key.period.endswith("年") for ref in refs)
    quarters = all("Q" in ref.key.period for ref in refs)
    if not (years or quarters):
        return
    if not re.fullmatch(rf"{a.key.unit}[,、和及]{rules._PERIOD}{a.key.metric}(?:为|达到|达|是|:)?",
                        rules.clean(text[a.end:b.start])):
        return
    after = text[b.end:]
    suffix = re.match(rf"\s*{a.key.unit}\s*[,，;；]?\s*(两年|两季|两个季度)合计(?:为|达)?\s*"
                      rf"({rules._NUMBER})\s*{a.key.unit}(?![/每])(?=[。，,；;！？]|$)", after)
    if not suffix or (suffix[1] == "两年") != years:
        return
    if any(len(index.get(ref.key, ())) != 1 for index in (old, new) for ref in refs):
        return
    if (old[a.key][0][0] != old[b.key][0][0] or any(ref.value != old[ref.key][0][1] for ref in refs)
            or rules._amount(suffix[2]) != a.value + b.value):
        return
    total = sum(new[ref.key][0][1] for ref in refs)
    if total != a.value + b.value:
        original = claims.Reference(a.key, rules._amount(suffix[2]), 0, 0)
        return b.end + suffix.start(2), b.end + suffix.end(2), _replacement(original, total, suffix[2])[0]


def _linked_text(text, old, new, label):
    replacements = []
    refs = list(claims.references(text))
    for ref in refs:
        before, after = old.get(ref.key, ()), new.get(ref.key, ())
        if len(before) != 1 or before == after or not ref.agrees(before[0][1]):
            continue
        if len(after) != 1 or before[0][0] != after[0][0]:
            raise ValueError(f"{label}所需的计算基数缺失或无法使用，请先改写相关文字。")
        raw = text[ref.start:ref.end]
        replacement, remove_unit = _replacement(ref, after[0][1], raw)
        end = ref.end
        if remove_unit:
            suffix = re.match(r"\s*(?:[%％]|个百分点)", text[end:])
            if not suffix:
                raise ValueError(f"请手动核对{label}中的持平口径。")
            end += suffix.end()
        replacements.append((ref.start, end, replacement))
    if total := _total(text, refs, old, new):
        replacements.append(total)
    for start, end, value in reversed(replacements):
        text = text[:start] + value + text[end:]
    return text


def edit(deck, confirmed):
    if not isinstance(deck, dict) or not isinstance(confirmed, dict):
        raise ValueError("请打开有效的逐页方案。")
    charts, texts = confirmed.get("chartEdits", []), confirmed.get("textEdits", [])
    titles, link = confirmed.get("pageTitles", {}), confirmed.get("linkText", True)
    if (not isinstance(charts, list) or not isinstance(texts, list) or not isinstance(titles, dict)
            or type(link) is not bool or not 1 <= len(charts) + len(texts) + len(titles) <= _MAX_CHANGES):
        raise ValueError("请一次修改 1–256 个有效字段。")
    draft = copy.deepcopy(deck)
    pages = blueprint.pages_of(draft)
    touched, changes = set(), {}

    def change(page, parent, key, label, value, *, linked=False):
        identity = id(parent), key
        if not linked:
            if identity in touched:
                raise ValueError("请勿重复修改同一项。")
            touched.add(identity)
        current = parent[key] if isinstance(parent, list) else parent.get(key)
        if value == current:
            return
        initial = changes[identity]["before"] if identity in changes else current
        parent[key] = value
        if initial == value:
            changes.pop(identity, None)
        else:
            changes[identity] = {"page": page, "label": label, "before": initial, "after": value, "linked": linked}

    for item in charts:
        if not isinstance(item, dict) or set(item) != {"page", "series", "index", "value"}:
            raise ValueError("图表修改必须指定页面、系列、分类和数值。")
        n = item["page"]
        page = pages[_index(n, len(pages), 1)]
        chart = page.get("chart")
        if not chart:
            raise ValueError(f"第 {n} 页没有可编辑的原生图表。")
        series = chart["series"][_index(item["series"], len(chart["series"]))]
        i = _index(item["index"], len(chart["categories"]))
        value = item["value"]
        if type(value) not in (int, float):
            raise ValueError("图表值须为有限数字。")
        value = blueprint.numeric(value, "图表值")
        change(n, series["values"], i, f"{series['name']} · {chart['categories'][i]}", value)

    for item in texts:
        if not isinstance(item, dict) or set(item) != {"page", "field", "value"}:
            raise ValueError("文字修改必须指定页面、字段和内容。")
        n = item["page"]
        parent, key, (label, minimum, maximum) = _target(draft, pages, n, item["field"])
        change(n, parent, key, label, blueprint.plain(item["value"], label, minimum, maximum))
    for num, value in titles.items():
        if not isinstance(num, str) or not re.fullmatch(r"[1-9][0-9]?", num):
            raise ValueError("页码无效。")
        n = int(num)
        page = pages[_index(n, len(pages), 1)]
        change(n, page, "title", "标题", blueprint.plain(value, "标题", 6, 100))

    if charts and link:
        old = _chart_index(blueprint.pages_of(deck))
        new = _chart_index(pages)
        with localcontext() as ctx:
            ctx.prec = 600
            for n, owner, key, label in claims.text_fields(draft):
                text = _linked_text(owner[key], old, new, f"第 {n} 页{label}" if n else label)
                change(n, owner, key, label, text, linked=True)
    for section in draft["sections"]:
        if (id(section), "title") in changes:
            for page in section["slides"]:
                page["eyebrow"] = section["title"]
    if titles:
        draft = blueprint.with_page_titles(draft, {n: pages[int(n) - 1]["title"] for n in titles})
    if not changes or len(changes) > _MAX_CHANGES:
        raise ValueError("没有实际改动，或改动超过 256 项，请调整后重试。")
    return draft, list(changes.values())


def residuals(original, draft):
    """Locate old bare values for manual checks, with no inference about their meaning."""
    previous = _chart_index(blueprint.pages_of(original))
    current = _chart_index(blueprint.pages_of(draft))
    changed = defaultdict(set)
    for key, rows in previous.items():
        if not key.basis and rows != current.get(key):
            changed[key.unit].update(item[1] for item in rows if item not in current.get(key, ()))
    result = []
    if not changed:
        return result
    for page, owner, key, label in claims.text_fields(draft):
        text = rules.clean(owner[key])
        verified = {ref.start for ref in claims.references(text) if not ref.key.basis
                    and len(current.get(ref.key, ())) == 1 and ref.value == current[ref.key][0][1]}
        for match in re.finditer(rf"(?<![\d.])([-+−]?{rules._NUMBER})({rules._UNIT})", text):
            if match.start() in verified:
                continue
            amount, unit = match.groups()
            if unit in changed and rules._amount(amount.replace("−", "-")) in changed[unit]:
                result.append({"page": page, "label": label})
                break
        if len(result) >= 30:
            break
    return result


def digest(job_id, original, draft, changes):
    """Bind confirmation to a specific before/after pair, independently of access checks."""
    payload = json.dumps([job_id, original, draft, changes], ensure_ascii=True, allow_nan=False,
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("ascii")).hexdigest()
