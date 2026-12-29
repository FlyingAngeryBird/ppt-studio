"""Conservative checks for time series displayed by a chart or a table.

The interpretations here are for review only. A suggested match never grants
permission to rewrite a chart, a table or a claim.
"""

import re
from collections import Counter, defaultdict

from design_system import claims, consistency as rules

_QUARTER = re.compile(r"(?:(19\d\d|20\d\d)年?)?(?:第?([一二三四])季度|Q([1-4]))")
_YEAR = re.compile(r"(19\d\d|20\d\d)年")
_VALUE = re.compile(rf"([+−-]?{rules._NUMBER})(%?)")
_NUMBER = r"([两二三四五六七八九]|[1-9]\d?)"
_RUN = re.compile(rf"(?:{_NUMBER}个?季(?:度)?连(?:续)?[升增降涨跌]|"
                  rf"连续{_NUMBER}个?季(?:度)?(?:上升|增长|下降|下跌|提高|回落)|"
                  rf"连[升增降涨跌]{_NUMBER}个?季)")
_TOGETHER = re.compile(rf"(?:{_NUMBER}项(?:指标|数据)?|各项指标|所有指标|全部指标)(?:变化|走势|趋势)?"
                       r"(?:方向一致|同向|(?:均|全部|都)(?:上升|增长|提高|下降|下滑|回落))")
_UNCERTAIN = re.compile(r"未|无|难|不|非|能否|是否|待核|假设|有望|预计|若|目标|预测|[？?]")
_MOVEMENT = (rf"(?:回落|增长|上升|抬头|提高|下降|减少|下滑|持平)"
             rf"(?:{rules._NUMBER}(?:%|个百分点))?")
_COMPARISON = re.compile(
    rf"(?P<period>{_QUARTER.pattern})(?P<metric>{rules._METRIC})环比{_MOVEMENT}"
    rf"(?:,(?P<other>{rules._METRIC})同期{_MOVEMENT})?。?")


def _assertions(text):
    for clause in re.split(r"[,;。]", rules.clean(text)):
        if clause and not _UNCERTAIN.search(clause):
            yield clause


def _count(text):
    return int(text) if text.isdigit() else "零一二三四五六七八九".index(text.replace("两", "二"))


def _periods(labels):
    """Canonical keys and a sortable index. Reject duplicated, mixed or reversed axes."""
    periods, positions = [], []
    kind = None
    for label in labels:
        text = rules.clean(label)
        if m := _QUARTER.fullmatch(text):
            current = "dated" if m[1] else "quarter"
            q = "一二三四".index(m[2]) + 1 if m[2] else int(m[3])
            periods.append(f"{m[1] or ''}Q{q}")
            positions.append(int(m[1] or 0) * 4 + q)
        elif m := _YEAR.fullmatch(text):
            current = "year"
            periods.append(text)
            positions.append(int(m[1]))
        else:
            return
        if kind and (current != kind or positions[-1] <= positions[-2]):
            return
        kind = current
    if periods:
        return periods, positions


def _table_axis(table):
    if not table or rules.clean(table["columns"][0]) not in ("指标", "指标(口径)", "指标(单位)", "项目"):
        return
    return _periods(table["columns"][1:])


def _number(text, unit):
    match = _VALUE.fullmatch(rules.clean(text))
    if match and (not match[2] or unit == "%"):
        return rules._amount(match[1].replace("−", "-"))


def _table_series(table):
    axis = _table_axis(table)
    if not axis:
        return
    rows = [(name[1], name[2], cells[1:]) for cells in table["rows"]
            if (name := rules._SERIES.fullmatch(rules.clean(cells[0])))]
    counts = Counter(metric for metric, _, _ in rows)
    for metric, unit, cells in rows:
        if counts[metric] == 1:
            yield axis, metric, unit, cells


def table_values(table):
    return {claims.Key(period, metric, unit): amount for axis, metric, unit, cells in _table_series(table)
            for period, text in zip(axis[0], cells, strict=True) if (amount := _number(text, unit)) is not None}


def quarter_gaps(pages):
    """Link explicit quarterly comparisons to a uniquely identified missing base cell."""
    requests = defaultdict(set)
    for page in pages:
        if "环比" not in page["title"]:
            continue
        if match := _COMPARISON.fullmatch(rules.clean(page["title"])):
            period = _periods([match["period"]])[0][0]
            for metric in (match["metric"], match["other"]):
                if metric:
                    requests[period, metric].add(page["page"])
    if not requests:
        return
    gaps = defaultdict(list)
    for page in pages:
        for (periods, index), metric, unit, cells in _table_series(page.get("table")):
            for i in range(1, len(periods)):
                target = periods[i], metric
                if (target in requests and index[i] == index[i-1] + 1
                        and rules.clean(cells[i-1]) in ("未提供", "未披露", "未公布", "暂无数据", "缺失")
                        and _number(cells[i], unit) is not None):
                    gaps[target].append((page["page"], claims.Key(periods[i-1], metric, unit)))
    for target, matches in gaps.items():
        if len(matches) == 1:
            table_page, missing = matches[0]
            for number in sorted(requests[target]):
                yield number, table_page, missing


def mixed_trend(page):
    """A common direction requires all comparable endpoints to agree."""
    table = page.get("table")
    if not table:
        return False
    match = next((m for s in _assertions(page["title"]) if (m := _TOGETHER.search(s))), None)
    rows = table["rows"]
    if (not match or len(rows) < 2 or len(table["columns"]) < 3 or not _table_axis(table)
            or (match[1] and _count(match[1]) != len(rows))):
        return False
    directions = set()
    for row in rows:
        unit = "%" if rules.clean(row[0]).endswith("(%)") else ""
        a, b = _number(row[1], unit), _number(row[-1], unit)
        if a is None or b is None:
            return False
        if a != b:
            directions.add(a > b)
    return len(directions) == 2


def chart_values(chart):
    """Allow short Chinese quarter labels in diagnostics, away from the edit path."""
    if not chart or not (axis := _periods(chart["categories"])) or "Q" not in axis[0][0]:
        return claims.chart_values(chart)
    series = [dict(item, name=rules.clean(item["name"]).removeprefix("季度")) for item in chart["series"]]
    return claims.chart_values(dict(chart, categories=axis[0], series=series))


def period_gap(page):
    chart = page.get("chart")
    if not chart or chart["type"] not in ("column", "bar", "area", "line") or len(chart["series"]) != 1:
        return
    series = chart["series"][0]
    metric = rules._SERIES.fullmatch(rules.clean(series["name"]).removeprefix("季度"))
    if not metric:
        return
    run = next((m for s in _assertions(page["title"]) if metric[1] in s and (m := _RUN.search(s))), None)
    if not run or _count(next(n for n in run.groups() if n)) < len(chart["categories"]):
        return
    axis = _periods(chart["categories"])
    if (axis and "Q" in axis[0][0] and None not in series["values"]
            and axis[1][-1] - axis[1][0] == len(axis[1]) - 1):
        n = len(axis[1])
        return f"图中 {n} 个季度只能展示 {n - 1} 次环比变化，请核对标题的连升或连降次数，或补充更早基期。"
