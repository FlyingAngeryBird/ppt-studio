"""Read comparable, explicitly named quantities without guessing their scope."""

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, localcontext
from itertools import chain
from typing import NamedTuple

from design_system import consistency as rules


class Key(NamedTuple):
    period: str
    metric: str
    unit: str
    basis: str = ""


@dataclass(frozen=True)
class Reference:
    key: Key
    value: Decimal
    start: int
    end: int
    direction: str = ""

    def agrees(self, actual):
        if not self.key.basis or self.direction == "持平":
            return self.value == actual
        return (abs(actual - self.value) <= rules._places(self.value) / 2
                and self.value * actual >= 0)


_QUARTER = re.compile(r"(?:(19\d\d|20\d\d)年?)?(第[一二三四]季度|Q[1-4])")
_EXPLICIT = re.compile(
    rf"(?P<period>{rules._PERIOD})(?P<metric>{rules._METRIC})"
    rf"(?:(?P<basis>同比|环比)(?P<direction>增长|上升|提高|下降|减少|下滑|回落)|(?:达到|为|达|是|:)?)"
    rf"(?P<value>[-+−]?{rules._NUMBER})(?P<unit>个百分点|{rules._UNIT})(?![/每])")
_STABLE = re.compile(rf"(?P<period>{rules._PERIOD})(?P<metric>{rules._METRIC})(?P<basis>同比|环比)(?P<direction>持平)")
_SCENARIO = re.compile(r"假设|预计|目标|预算|预测|上限|下限|计划|假如|若|如果|情景|估算|尚未|并非|不是")
_FALLING = {"下降", "减少", "下滑", "回落"}


def _period(label):
    if m := _QUARTER.fullmatch(label):
        return (m[1] or "") + "Q" + str(rules._QUARTERS[m[2]])
    return label


def references(text):
    """Keep offsets in the original string, including full-width digits and spaces."""
    if not isinstance(text, str) or ("持平" not in text and not any(c.isdigit() for c in text)):
        return
    chars, offsets = [], []
    for i, original in enumerate(text):
        for char in unicodedata.normalize("NFKC", original):
            if char in '\r\n':
                char = ';'
            if not char.isspace():
                chars.append(char)
                offsets.append(i)
    compact = "".join(chars)
    matches = chain(_EXPLICIT.finditer(compact), _STABLE.finditer(compact))
    for m in sorted(matches, key=lambda match: match.start()):
        if not rules._plain_context(compact, m.start()):
            continue
        prefix = re.split("[。;!?]", compact[max(0, m.start() - 64):m.start()])[-1]
        if _SCENARIO.search(prefix):
            continue
        basis, direction = m["basis"] or "", m["direction"] or ""
        if direction == "持平":
            key = Key(_period(m["period"]), m["metric"], "%", basis)
            yield Reference(key, Decimal(0), offsets[m.start("direction")], offsets[m.end() - 1] + 1, direction)
            continue
        if direction and m["value"].startswith(("+", "-", "−")):
            continue
        if (basis and m["unit"] not in ("%", "个百分点")) or (not basis and m["unit"] == "个百分点"):
            continue
        if compact[m.end():m.end() + 3].startswith((
                "左右", "以上", "以下", "至", "到", "~", "–", "-", "起", "的目标", "的计划",
                "目标", "预算", "预测", "以内")):
            continue
        key = Key(_period(m["period"]), m["metric"], m["unit"], basis)
        amount = rules._amount(m["value"].replace("−", "-"))
        if direction in _FALLING:
            amount = amount.copy_negate()
        yield Reference(key, amount, offsets[m.start("direction" if direction else "value")],
                        offsets[m.end("value") - 1] + 1, direction)


def _basis(left, right):
    if left.endswith("年") and right.endswith("年") and int(left[:-1]) + 1 == int(right[:-1]):
        return "同比"
    a, b = _QUARTER.fullmatch(left), _QUARTER.fullmatch(right)
    if not a or not b:
        return ""
    x, y = rules._QUARTERS[a[2]], rules._QUARTERS[b[2]]
    if a[1] == b[1] and x + 1 == y:
        return "环比"
    if a[1] and b[1] and int(a[1]) + 1 == int(b[1]):
        if x == y:
            return "同比"
        if x == 4 and y == 1:
            return "环比"
    return ""


def chart_values(chart):
    """Index only complete, unambiguous native period/metric relationships."""
    if not chart or chart.get("type") not in ("line", "area", "bar", "column"):
        return {}
    labels = [_period(rules.clean(s)) for s in chart["categories"]]
    counts = Counter(labels)
    series = [(m[1], m[2], item["values"]) for item in chart["series"]
              if (m := rules._SERIES.fullmatch(rules.clean(item["name"])))]
    names = Counter(metric for metric, _, _ in series)
    values = {}
    for metric, unit, row in series:
        if names[metric] != 1:
            continue
        for i, (label, raw) in enumerate(zip(labels, row, strict=True)):
            if raw is None or counts[label] != 1 or not re.fullmatch(rules._PERIOD, label):
                continue
            amount = Decimal(str(raw))
            values[Key(label, metric, unit)] = amount
            if not i or row[i - 1] is None or counts[labels[i - 1]] != 1:
                continue
            if not re.fullmatch(rules._PERIOD, labels[i - 1]):
                continue
            basis = _basis(labels[i - 1], label)
            if not basis:
                continue
            before = Decimal(str(row[i - 1]))
            with localcontext() as ctx:
                ctx.prec = 600
                if before > 0:
                    values[Key(label, metric, "%", basis)] = (amount - before) * 100 / before
                if unit == "%":
                    values[Key(label, metric, "个百分点", basis)] = amount - before
    return values


def text_fields(deck):
    """Yield writable presentation fields, never filesystem paths, instructions or evidence IDs."""
    yield 0, deck, "thesis", "整稿主张"
    for section in deck["sections"]:
        number = section["slides"][0]["page"]
        yield number, section, "title", "章节名"
        yield number, section, "question", "章节问题"
        for page in section["slides"]:
            number = page["page"]
            for key, label in (("title", "标题"), ("lead", "导语"), ("takeaway", "结论"), ("notes", "讲稿"),
                               ("hero", "焦点")):
                if page.get(key):
                    yield number, page, key, label
            for block in page["blocks"]:
                for key, label in (("heading", "小标题"), ("body", "正文"), ("anchor", "锚点")):
                    yield number, block, key, label
