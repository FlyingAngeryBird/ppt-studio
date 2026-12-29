"""Link a Standard v2 proposal's actual content and freeze the confirmed page roster."""

import hashlib
import re
from collections import defaultdict
from decimal import Decimal

from design_system import blueprint, consistency
from sources import topic_research

_REF = re.compile(r"(?<![A-Za-z0-9])[FM]\d{3,}(?!\d)")
_NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNIT = r"(?:个百分点|万亿元|亿元|万元|亿美元|万美元|美元|元|万家|家|万人|人|万件|件|万单|单|%)"
_QUANTITY = re.compile(rf"(?<![0-9.,#])({_NUMBER})({_UNIT})(?![/每])")
_PERIOD = r"(?:20\d{2}年|第[一二三四]季度|Q[1-4])"
_METRIC = (r"(?:净新增|净增加|净增|新增|新开|关闭|关店|续费率|留存率|转化率|毛利率|净利率|"
           r"营业收入|销售收入|收入|营收|销售额|净利润|利润|成本|订单量|销量|用户数)")
_METRIC_LABEL = re.compile(_METRIC)
_UNIT_HEADING = re.compile(rf"\(({_UNIT})\)$")
_VALUE_CELL = re.compile(rf"({_NUMBER})({_UNIT})?")
_MEASURE = re.compile(
    rf"(?P<period>{_PERIOD})?"
    rf"(?P<metric>{_METRIC})"
    rf"(?:客户|门店|网点|企业|商户|机构|站点|店铺)?(?:累计|合计|约|为|达|到|至|是|了|:)*"
    rf"(?P<amount>{_NUMBER})(?P<unit>{_UNIT})(?![/每])"
)
_METRIC_ALIASES = {"净新增": "净增", "净增加": "净增", "营收": "收入", "营业收入": "收入", "关店": "关闭"}


def _amount(value):
    return format(Decimal(value.replace(",", "")).normalize(), "f")


def quantities(texts):
    return {(unit, _amount(value)) for text in texts for value, unit in _QUANTITY.findall(consistency.clean(text))}


def measures(texts):
    for text in texts:
        for match in _MEASURE.finditer(consistency.clean(text)):
            period, metric, amount, unit = match.groups()
            yield period or "", _METRIC_ALIASES.get(metric, metric), unit, _amount(amount)


def _values(texts):
    data = defaultdict(set)
    for period, metric, unit, amount in measures(texts):
        data[period, metric, unit].add(amount)
    return data


def _comparable(index, key):
    if key in index:
        return index[key]
    period, metric, unit = key
    candidates = {amount for (source_period, source_metric, source_unit), amounts in index.items()
                  if (not period or not source_period) and (source_metric, source_unit) == (metric, unit)
                  for amount in amounts}
    return candidates if len(candidates) == 1 else set()


def _one_metric(labels):
    found = {_METRIC_ALIASES.get(name, name) for label in labels for name in _METRIC_LABEL.findall(label)}
    return next(iter(found)) if len(found) == 1 else None


def table_measures(columns, rows):
    """Recover unambiguous quantities from a column's unit and one row's indicator."""
    headings = [consistency.clean(text) for text in columns]
    metric_columns = [i for i, title in enumerate(headings) if title in ("指标", "指标名称", "统计指标", "项目", "项目名称")]
    period_columns = [i for i, title in enumerate(headings) if title in ("期间", "统计期间", "时间", "年份", "年度", "季度")]
    for raw in rows:
        if len(raw) != len(headings):
            continue
        row = [consistency.clean(text) for text in raw]
        periods = {row[i] for i in period_columns if re.fullmatch(_PERIOD, row[i])}
        row_period = next(iter(periods)) if len(periods) == 1 else ""
        for i, (title, cell) in enumerate(zip(headings, row, strict=True)):
            if i in period_columns or i in metric_columns or not (value := _VALUE_CELL.fullmatch(cell)):
                continue
            heading_unit = _UNIT_HEADING.search(title)
            amount, unit = value.groups()
            if heading_unit:
                if unit and unit != heading_unit[1]:
                    continue
                unit = heading_unit[1]
            if not unit:
                continue
            column_name = title[:heading_unit.start()] if heading_unit else title
            column_period = column_name if re.fullmatch(_PERIOD, column_name) else ""
            labels = [row[index] for index in metric_columns] if metric_columns else row[max(0, i - 1):i]
            metric = _one_metric([column_name]) or _one_metric(labels)
            if metric:
                yield f"{column_period or row_period}{metric}{amount}{unit}"


def page_text(page):
    visible = [page[key] for key in ("title", "subtitle", "lead", "takeaway", "focus", "evidence", "carrier", "hero")
               if isinstance(page.get(key), str)]
    for block in page.get("blocks", []):
        visible.extend((block["heading"], block["body"]))
    for metric in page.get("metrics", []):
        visible.extend(v for v in metric.values() if isinstance(v, str))
    if table := page.get("table"):
        visible.extend(" ".join(row) for row in [table["columns"], *table["rows"]])
        visible.extend(table_measures(table["columns"], table["rows"]))
    return visible


def _paragraphs(materials):
    saved, seen = [], set()
    for name, snapshot in materials.items():
        if snapshot in seen:
            continue
        seen.add(snapshot)
        raw = snapshot.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        for paragraph in re.split(r"[\r\n]+", topic_research._read_text_resilient(snapshot)[:128_000]):
            for sentence in re.split(r"(?<=[。！？；])", paragraph):
                excerpt = " ".join(sentence.split())
                if len(excerpt) <= 600 and (len(excerpt) >= 8 or any(measures([excerpt]))):
                    saved.append({"source": name, "digest": digest, "excerpt": excerpt})
    return saved[:1200]


def _references(page):
    if "blocks" in page:
        return {ref["id"] for block in page["blocks"] for ref in block["evidence"]}
    return set(_REF.findall(page.get("evidence", "")))


def _matching_sources(text, rows):
    assertions = list(measures(text))
    normalized = [consistency.clean(line) for line in text]
    matched = []
    for row in rows:
        index = _values([row["excerpt"]])
        if any(amount in _comparable(index, (period, metric, unit)) for period, metric, unit, amount in assertions) or any(
                len(line) >= 12 and line.rstrip("。！？；") in consistency.clean(row["excerpt"]) for line in normalized):
            matched.append(row)
    return matched


def citation_candidates(deck, facts):
    """Suggest positions only when a block and retained original use the same wording or quantity."""
    candidates = {row["fact_id"]: [] for row in facts}
    for number, page in enumerate(blueprint.pages_of(deck), 1):
        blocks = page.get("blocks")
        if not isinstance(blocks, list):
            continue
        for position, block in enumerate(blocks, 1):
            if not isinstance(block, dict):
                continue
            text = [block[key] for key in ("heading", "body", "anchor") if isinstance(block.get(key), str)]
            # Match through the same conservative rules used for uploaded material.
            for row in _matching_sources(text, facts):
                locations = candidates[row["fact_id"]]
                if len(locations) < 3:
                    locations.append({"page": number, "block": position})
    return [{"id": row["fact_id"], "claim": topic_research._plain(row["claim"], 180),
             **({"possibleUse": positions} if (positions := candidates[row["fact_id"]]) else {})} for row in facts]


def _validate_values(page, selected, corpus):
    texts = [*page_text(page), page.get("notes") or ""]
    values = _values(row["excerpt"] for row in corpus)
    cited = _values(row["excerpt"] for row in selected)
    public = _values(row["excerpt"] for row in corpus if row.get("url"))
    for period, metric, unit, amount in measures(texts):
        key = period, metric, unit
        supported = _comparable(cited, key)
        candidates = supported or _comparable(values, key)
        if candidates and amount not in candidates:
            raise ValueError(f"第 {page['page']} 页的{period}{metric}{amount}{unit}与资料中的数值不符，请核对口径和出处。")
        if candidates and not supported and _comparable(public, key):
            raise ValueError(f"第 {page['page']} 页的{period}{metric}缺少对应的已核实来源。")


def handoff(job, answer, proposal, plan, *, materials=None):
    proposal = proposal or {}
    deck = proposal.get("blueprint")
    roster = blueprint.pages_of(deck) if deck else proposal.get("outline", [])
    if not roster or (job.get("targetPages") and len(roster) != job["targetPages"]):
        raise ValueError("请提交与已确认页数一致的完整逐页方案。")
    ledger = dict(plan.get("evidence", {}))
    questions = dict(plan.get("questions", {}))
    material_rows = _paragraphs(materials) if materials is not None else plan.get("materials", [
        row for row in ledger.values() if not row.get("url")])
    corpus = [*ledger.values(), *material_rows]
    content, pages = [], []
    for number, page in enumerate(roster, 1):
        if page.get("page") != number or not deck and not all(page.get(k) for k in ("focus", "evidence", "carrier")):
            raise ValueError(f"第 {number} 页缺少方案正文、依据或视觉载体。")
        refs = _references(page)
        if refs - set(ledger) or any(ledger[ref]["q"] in plan.get("excluded", {}) for ref in refs):
            raise ValueError(f"第 {number} 页引用了未核实或已排除的来源。")
        selected = [ledger[ref] for ref in sorted(refs)]
        applicable = _matching_sources(page_text(page), material_rows)
        _validate_values(page, [*selected, *applicable], corpus)
        for row in applicable[:8]:
            ref = next((key for key, item in ledger.items() if not item.get("url")
                        and all(item.get(k) == row[k] for k in ("source", "excerpt"))), None)
            if ref is None:
                ref = f"M{1 + sum(key.startswith('M') for key in ledger):03d}"
                q = f"Q{len(questions) + 1}"
                questions[q] = {"question": f"附件依据 {ref}", "impact": "已在逐页方案使用", "critical": False, "sources": 1}
                ledger[ref] = {**row, "q": q, "claim": row["excerpt"], "scope": "原资料口径",
                               "publisher": "用户附件", "period": "原资料所列"}
            refs.add(ref)
        links = {"page": number, "title": page["title"], "questions": sorted({ledger[ref]["q"] for ref in refs}),
                 "refs": sorted(refs), "visual": page.get("layout") or page.get("carrier"), "notes": page.get("notes") or ""}
        pages.append(links)
        visible = page_text(page)
        content.append({"title": page["title"], "visible": sorted(quantities(visible)),
                        "measures": sorted(set(measures(visible))), "notes": sorted(quantities([links["notes"]]))})
    return {**plan, "turn": job["id"], "route": plan.get("route", "direct"), "budget": plan.get("budget", 4),
            "questions": questions, "evidence": ledger, "materials": material_rows, "pages": pages,
            "story": answer.get("story") or proposal.get("summary") or (deck or {}).get("thesis") or pages[0]["title"],
            "content": content}
