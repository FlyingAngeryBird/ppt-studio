"""High-confidence checks only: explicit periods, measures and units must agree."""

import re
import unicodedata
from decimal import Decimal, localcontext


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_PERIOD = r"(?:(?:(?:19|20)\d\d年?)?(?:第[一二三四]季度|Q[1-4])|(?:19|20)\d\d年)"
_METRIC = (r"(?:营业收入|销售收入|收入|营收|销售额|净利润|利润|成本|订单量|销量|用户数|毛利率|"
           r"净利率|转化率|留存率|复购率|渗透率|自提渗透率|客单价|投诉率|客诉率|退货率|订单金额)")
_UNIT = r"(?:亿美元|万美元|美元|亿元|万元|元|万人|人|万件|件|万单|单|%)"
_FIELD = re.compile(rf"(?P<period>{_PERIOD})(?P<metric>{_METRIC})(?:为|达到|达|是|:)?"
                    rf"(?P<value>{_NUMBER})(?P<unit>{_UNIT})(?![/每])")
_SERIES = re.compile(rf"({_METRIC})\(({_UNIT})\)")
_CHANGE = re.compile(rf"({_PERIOD})({_METRIC})(环比|同比)(增长|上升|提高|下降|减少|下滑)({_NUMBER})(%|个百分点)")
_TOTAL = re.compile(rf"(两季|两个季度|两年)合计(?:为|达)?({_NUMBER})({_UNIT})")
_QUARTERS = {"第" + n + "季度": i for i, n in enumerate("一二三四", 1)}
_QUARTERS.update({f"Q{i}": i for i in range(1, 5)})


def clean(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def _amount(text):
    return Decimal(text.replace(",", ""))


def _places(value):
    return Decimal(1).scaleb(value.as_tuple().exponent)


def chart_issue(page):
    chart = page.get("chart")
    if not chart or chart["type"] not in {"line", "area", "column", "bar"}:
        return
    title = _CHANGE.fullmatch(clean(page["title"]).rstrip("。"))
    if not title:
        return
    period, metric, basis, movement, number, unit = title.groups()
    labels = [clean(label) for label in chart["categories"]]
    if labels.count(period) != 1 or labels.index(period) == 0:
        return
    index = labels.index(period)
    previous = labels[index - 1]
    if basis == "环比":
        if period not in _QUARTERS or _QUARTERS.get(previous) != _QUARTERS[period] - 1:
            return
    elif not period.endswith("年") or previous != f"{int(period[:-1]) - 1}年":
        return
    matches = [(m[2], s["values"]) for s in chart["series"]
               if (m := _SERIES.fullmatch(clean(s["name"]))) and m[1] == metric]
    if len(matches) != 1:
        return
    scale, values = matches[0]
    before, after = values[index - 1:index + 1]
    if before is None or after is None or (unit == "个百分点" and scale != "%"):
        return
    a, b = Decimal(str(before)), Decimal(str(after))
    if unit == "%" and a <= 0:
        return
    expected = (b - a) if unit == "个百分点" else (b - a) * 100 / a
    stated = _amount(number)
    tolerance = _places(stated) / 2
    if movement in ("下降", "减少", "下滑"):
        stated = -stated
    if abs(expected - stated) > tolerance or expected * stated < 0:
        return (f"标题与图表的{metric}{basis}不符。按{previous}的{a}{scale}和{period}的{b}{scale}，"
                f"变化约为{expected:+.4f}{unit}，标题写作{movement}{number}{unit}。")


def _body_issue(block, claims):
    text = clean(block["body"])
    fields = list(_FIELD.finditer(text))
    if not fields:
        return
    for ref in block["evidence"]:
        if ref["role"] != "primary":
            continue
        source = claims.get(ref["id"], "")
        for field in fields:
            # Do not equate different periods, amounts of different units or
            # scenario-specific figures merely because they share a number.
            if not _plain_context(text, field.start()):
                continue
            key = field["period"], field["metric"], field["unit"]
            values = {_amount(m["value"]) for m in _FIELD.finditer(source)
                      if (m["period"], m["metric"], m["unit"]) == key and _plain_context(source, m.start())}
            if len(values) == 1 and _amount(field["value"]) not in values:
                return (f"正文的{key[0]}{key[1]}为{field['value']}{key[2]}，"
                        f"与引用 {ref['id']} 的{next(iter(values))}{key[2]}不符。")
    if len(fields) == 2 and _plain_context(text, fields[0].start()):
        first, second = fields
        if (first["period"] == second["period"] or first["metric"] != second["metric"]
                or first["unit"] != second["unit"] or first["unit"] == "%" or first["metric"] == "用户数"
                or text[first.end():second.start()] not in (",", "、", "和", "及")):
            return
        total = _TOTAL.fullmatch(text[second.end():].strip(",。;"))
        if not total or total[3] != first["unit"]:
            return
        periods = [m["period"] for m in fields]
        if total[1] == "两年":
            if not all(p.endswith("年") for p in periods):
                return
        elif not all(p in _QUARTERS for p in periods) or _QUARTERS[periods[0]] == _QUARTERS[periods[1]]:
            return
        if not first["metric"].endswith("率") and first["metric"] != "客单价":
            expected = _amount(first["value"]) + _amount(second["value"])
            if abs(expected - _amount(total[2])) > _places(_amount(total[2])) / 2:
                return f"正文合计有误。{first['value']} 加 {second['value']} 为 {expected}{total[3]}。"


def _plain_context(text, start):
    return start == 0 or text[start - 1] in ",。;:、"


def issue(page, claims):
    """Bound arithmetic to validated page fields and primary source receipts."""
    with localcontext() as context:
        context.prec = 600
        if conflict := chart_issue(page):
            return conflict
        for block in page["blocks"]:
            if conflict := _body_issue(block, claims):
                return conflict
