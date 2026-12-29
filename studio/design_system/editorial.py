"""Bounded, non-blocking editorial review of a validated presentation.

Only report explicit differences. A shared key is a reason to check scope,
never permission to replace a number or assert the source is wrong.
"""

import re
from collections import defaultdict

from design_system import blueprint, claims, consistency, story, trends

_COUNT = r"(\d{1,6})(家|个|名|人|台|座|所|套)"
_ADDED = re.compile(r"(?:新开|新增|增开|增设|新建|增加|再增)" + _COUNT)
_TOTAL = re.compile(r"(?:(?:扩|增加|增长|提升|增|达|扩大)(?:至|到)|(?:总数|合计|总计|总量)(?:将)?(?:达到|为|是|达|:)?)" + _COUNT)
_AS_TOTAL = re.compile(r"(?<![\d.])" + _COUNT + r"(?:是|为|的)?(?:总数|总量|总规模)")
_CORRECTION = re.compile(r"(?:不是|并非|而非|不等于|不代表|不能写成|别写成|勿写成|误写为|误写成|误解为)[「『“\"‘（(]*$")
_DISAVOWED = re.compile(r"[」』”\"’）)]*(?:的)?(?:说法|表述)?(?:是|有|为)?(?:错|误|不对|不准确)")
_SUBJECT = re.compile(r"(?:^|[。！？；，,\n])\s*(?:本次|汇报)?主题(?:是|为|[:：])\s*([^。！？；，,、\n]{4,28})(?=$|[。！？；，,\n])")
_ORDER_BASE = re.compile(r"分母(?:为|是|用|按|取|[:：])[^。;,\n]{0,15}订单(?:量|数)?(?=$|[。;,、)])")
_PEOPLE = re.compile(r"(?:占比|渗透率|订单比例)[^。;]{0,22}?(?:说明|表明|意味着|证明|可见)[^。;]{0,10}?"
                     r"(?:更多(?:用户|顾客|客户|人)|用的人多了|(?:人数|用户数|顾客数)(?:更多|上升|增加|变多|增长))")
_CONTROL = re.compile(r"无对照组|未设对照|没有对照组|无法识别因果|不能归因|缺少对照组")
_CAUSE = re.compile(r"(?:直接导致|证实了?|证明了?|得益于|完全归功于|主要归因于|直接带动)")
_HEDGE = re.compile(r"未|不|难|无|尚|缺|验证|可能|假设|待|限制|相关|仅凭|对照")
_DECISION = re.compile(r"决策|拍板|批准|审批|决议|决定是否|立项")
_ACTION = re.compile(r"批|否决|暂缓|暂停|建议|同意|继续|申请|复核|试行|启动|决定|选择|请|下一步|暂不")
_FORECAST = re.compile(r"(?:预计|预测|有望|将实现|可实现|必达|确保实现).{0,20}\d")
_QUALIFIER = re.compile(r"测算|估算|前提|假设|根据|缺少|尚未|不足|无法|不能|待核|需要|条件下|情景|若|取决于|不确定|受限")


def _stated(text, *patterns):
    """Do not count a quoted misconception that the author explicitly corrects."""
    for pattern in patterns:
        for match in pattern.finditer(text):
            if _CORRECTION.search(text[max(0, match.start() - 12):match.start()]):
                continue
            if not _DISAVOWED.match(text, match.end()):
                yield match


def _increments(text):
    totals = {m.groups() for m in _stated(text, _TOTAL, _AS_TOTAL)}
    return {m.groups(): m.group() for m in _stated(text, _ADDED) if m.groups() not in totals}


def _missing_subject(job, page):
    if page["layout"] not in ("cover-hero", "cover-image"):
        return False
    text = consistency.clean("".join(page.get(k, "") for k in ("title", "lead", "hero", "eyebrow"))).lower()
    for key in ("prompt", "titlePrompt"):
        value = job.get(key)
        if isinstance(value, str) and (m := _SUBJECT.search(value[:1200])):
            subject = consistency.clean(m[1]).lower()
            return len(subject) >= 4 and not any(subject[i:i + 4] in text for i in range(len(subject) - 3))
    return False


def source_text(job):
    return "\n".join(dict.fromkeys(val[:32000] for key in ("titlePrompt", "prompt", "confirmedMaterial")
                                  if isinstance(val := job.get(key), str) and val))


def source_cues(job):
    """Repeat only bounded quantity or condition cues from the user's own brief."""
    text = source_text(job)
    compact = consistency.clean(text)
    increments = list(_increments(compact).values())
    cues = []
    if increments:
        cues.append("输入中的" + "、".join(increments[:4]) + "指增量。标题、图表和备注沿用原口径，不能写成扩至该总数。")
    if _CONTROL.search(compact):
        cues.append("没有对照组时，列出同时发生的其他变化或待验证的解释。")
    if re.search(r"连续.{1,6}(?:高于|低于|超过|未达|不超过)", compact):
        cues.append("保留原文连续时长、比较方向、临界值、触发动作和复核责任人。")
    if _ORDER_BASE.search(compact):
        cues.append("分母是订单，不能据此推断去重人数增长。")
    return "".join(cues)


def assess(deck, job):
    """No model call, stored source snippets or text copied into diagnostics."""
    pages = blueprint.pages_of(deck)
    source = source_text(job)
    mode = deck.get("deliveryMode", "auto")
    warnings = {}

    def flag(page, code, message, related=None, *, context=""):
        item = {"page": page, "code": code, "message": message}
        if related is not None and related != page:
            item["related"] = related
        warnings.setdefault((page, code, context), item)

    compact = consistency.clean(source)
    added = _increments(compact)
    order_base = _ORDER_BASE.search(compact)
    if pages and _missing_subject(job, pages[0]):
        flag(pages[0]["page"], "cover_subject", "封面未匹配到指定主题中的连续关键词，请确认是否交代了汇报对象和场景。")
    lacks_control = bool(_CONTROL.search(source))
    ledger, supplied = defaultdict(list), defaultdict(set)
    for ref in claims.references(source):
        if not ref.key.basis:
            supplied[ref.key].add(ref.value)
    for page in pages:
        for key, value in trends.chart_values(page.get("chart")).items():
            ledger[key].append((page["page"], "原生图表", value, None))
        for key, value in trends.table_values(page.get("table")).items():
            ledger[key].append((page["page"], "表格", value, None))
        if message := trends.period_gap(page):
            flag(page["page"], "period_count", message)
        if trends.mixed_trend(page):
            flag(page["page"], "mixed_trend", "表格首尾两期的指标有升有降，请核对标题中的同向判断。")
    for number, owner, field, label in claims.text_fields(deck):
        text = owner[field]
        for ref in claims.references(text):
            ledger[ref.key].append((number, label, ref.value, ref))
        if added or order_base:
            normalized = consistency.clean(text)
            if added and any(m.groups() in added for m in _stated(normalized, _TOTAL, _AS_TOTAL)):
                flag(number, "increment_total", f"{label}将新增数量写成了总量，请核对原有基数和新增口径。")
            if order_base and any(not _HEDGE.search(m.group()) for m in _PEOPLE.finditer(normalized)):
                flag(number, "denominator", f"{label}可能由订单占比推断了人数变化，请补充去重人数或限定为订单口径。")
        if lacks_control and _CAUSE.search(text):
            for clause in re.split("[。！？；]", text):
                if _CAUSE.search(clause) and not _HEDGE.search(clause):
                    flag(number, "causality", f"{label}可能把变化归因于单一措施，缺少对照时应写明其他解释。")
                    break

    for number, related, missing in trends.quarter_gaps(pages):
        if missing not in ledger and missing not in supplied:
            name = missing.period + missing.metric
            flag(number, "quarter_basis", f"第 {related} 页表格缺少{name}，请核对标题中环比或同期变化的基期。"
                 "可补齐数据或写明实际比较的两个季度。", related, context=name)

    for key, values in ledger.items():
        name = key.period + key.metric + key.basis + "（" + key.unit + "）"
        first_page, first_label, expected, first_ref = values[0]
        for number, label, amount, ref in values:
            if len(supplied.get(key, ())) == 1 and amount not in supplied[key]:
                flag(number, "source_amount", f"{label}中的{name}与输入数值不同，请核对范围或确认最新修订。", context=name)
            if amount == expected or (ref and ref.agrees(expected)) or (first_ref and first_ref.agrees(amount)):
                continue
            where = f"第 {first_page} 页" if first_page else "整稿"
            flag(number, "linked_amount", f"{label}中的{name}和{where}{first_label}不一致，请核对期间、样本和单位。",
                 first_page, context=name)

    conclusions = {}
    cited = set()
    data_pages = 0
    for page in pages:
        number = page["page"]
        data_pages += int(any(key in page for key in ("table", "chart", "metrics")))
        visible = "\n".join([page["title"], page["lead"], page.get("takeaway", ""),
                           *(s for block in page["blocks"] for s in (block["heading"], block["body"], block["anchor"]))])
        if _FORECAST.search(visible) and not _QUALIFIER.search(visible):
            flag(number, "forecast", "数值预测缺少明确的假设或测算条件，请补充依据或改写为目标。")
        if mode == "spoken" and len(re.findall(r"[\u3400-\u9fff]", visible)) > 300:
            flag(number, "density", "现场页文字较多，可将细节移到讲稿，保留主张和关键证据。")
        if mode == "spoken" and (job.get("options") or {}).get("speakerNotes") and not story.speaker_text(page, mode):
            flag(number, "speaker", "缺少独立的口述说明，建议补充讲者要解释的取舍或过渡。")
        if page.get("takeaway"):
            key = blueprint.comparison_key(page["takeaway"])
            if key in conclusions:
                flag(number, "repeated_conclusion", f"与第 {conclusions[key]} 页结论相同，请区分两页的作用。", conclusions[key])
            conclusions.setdefault(key, number)
        for block in page["blocks"]:
            cited.update(ref["id"] for ref in block["evidence"])
        if page is pages[-1] and _DECISION.search(source) and not _ACTION.search(visible):
            flag(number, "decision", "结尾未找到明确的决策请求，请写明由谁决定什么、何时复核。")

    return {"mode": mode, "pages": len(pages), "sections": len(deck["sections"]), "dataPages": data_pages,
            "citedFacts": len(cited), "count": len(warnings), "items": list(warnings.values())[:30]}
