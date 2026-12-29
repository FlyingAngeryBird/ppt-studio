"""Numerical checks are hints for an editor. Ambiguous scopes stay unlinked."""

import copy
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from design_system import blueprint, claims, editorial, trends
from engine_core import universal
from test_story_review import quarterly_deck


def table():
    return {"columns": ["指标（口径）", "一季度", "二季度", "三季度"],
            "rows": [["收入（万元）", "100", "110", "108"], ["自提渗透率（%）", "18", "24", "30"],
                     ["单均拣货时长（分钟）", "12", "未提供", "8"], ["投诉率（%）", "1.2", "未提供", "1.8"]],
            "numericColumns": [1, 2, 3]}


class DataReviewTest(unittest.TestCase):
    def setUp(self):
        self.deck = universal.validated(quarterly_deck(), {})
        self.chart, self.grid, _ = blueprint.pages_of(self.deck)
        self.grid.update(layout="table", table=table())

    def codes(self, job=None):
        return [item["code"] for item in editorial.assess(self.deck, job or {})["items"]]

    def test_only_count_real_period_changes(self):
        self.chart["chart"]["categories"] = ["2025Q4", "2026年第一季度", "2026年Q2"]
        self.chart["chart"]["series"][0].update(name="自提渗透率（%）", values=[18, 24, 30])
        for title in ("自提渗透率三季连升，投诉率抬头", "自提渗透率连续3个季度上升", "自提渗透率连升三季"):
            self.chart["title"] = title
            self.assertIn("period_count", self.codes(), title)
        for title in ("自提渗透率三季逐步上升", "自提渗透率连续两季上升", "客单价连续三季上升",
                      "尚不能证明自提渗透率三季连升", "自提渗透率第三季度环比上升"):
            self.chart["title"] = title
            self.assertNotIn("period_count", self.codes(), title)
        self.chart["title"] = "自提渗透率三季连升"
        for labels in (["Q1", "Q1", "Q2"], ["Q1", "Q3", "Q4"], ["华东", "华南", "华北"]):
            self.chart["chart"]["categories"] = labels
            self.assertNotIn("period_count", self.codes())

    def test_direction_of_multiple_metrics_uses_only_comparable_endpoints(self):
        self.grid["title"] = "四项变化同向，但不能归因于单一举措"
        self.assertIn("mixed_trend", self.codes())
        cases = ("四项变化并不同向", "两项指标同向", "四项指标变化方向各异", "四项指标是否同向？")
        for title in cases:
            self.grid["title"] = title
            self.assertNotIn("mixed_trend", self.codes(), title)
        self.grid["title"] = "各项指标均上升"
        self.assertIn("mixed_trend", self.codes())
        for value in ("19", "未提供", "<8", "8–10", "约8", "8%"):
            self.grid["table"]["rows"][2][-1] = value
            self.assertNotIn("mixed_trend", self.codes(), value)
        self.grid["table"]["rows"][2][-1] = "8"
        self.grid["table"]["columns"][-1] = "当前目标"
        self.assertNotIn("mixed_trend", self.codes())

    def test_compare_table_against_native_chart_and_text_without_mutation(self):
        self.assertNotIn("linked_amount", self.codes())
        self.grid["table"]["rows"][0][2] = "115"
        original = copy.deepcopy(self.deck)
        issues = editorial.assess(self.deck, {"prompt": "第二季度收入110万元。"})["items"]
        self.assertTrue(any(r["page"] == 2 and r.get("related") == 1 and r["code"] == "linked_amount" for r in issues))
        self.assertTrue(any(r["page"] == 2 and r["code"] == "source_amount" for r in issues))
        self.assertEqual(self.deck, original)

    def test_missing_quarter_in_another_table_is_a_hint_not_an_edit(self):
        for title in ("三季度收入环比回落，投诉率同期抬头", "第三季度投诉率环比上升",
                      "Q3 投诉率环比增长 0.6 个百分点"):
            with self.subTest(title=title):
                self.chart["title"] = title
                before = copy.deepcopy(self.deck)
                warnings = [i for i in editorial.assess(self.deck, {})["items"] if i["code"] == "quarter_basis"]
                self.assertEqual(len(warnings), 1)
                self.assertEqual((warnings[0]["page"], warnings[0]["related"]), (1, 2))
                self.assertIn("Q2", warnings[0]["message"])
                self.assertIn("投诉率", warnings[0]["message"])
                self.assertEqual(self.deck, before)

    def test_missing_basis_stays_silent_for_unrelated_or_ambiguous_comparisons(self):
        for title in ("一季度至三季度投诉率上升", "三季度收入环比回落，投诉率比一季度上升",
                      "三季度投诉率同比上升", "三季度投诉率环比未增长", "三季度投诉率环比上升吗？",
                      "三季度收入回落，投诉率同期上升", "三季度客诉率环比下降", "2026Q3投诉率环比增长",
                      "三季度收入环比回落，预计投诉率也会上升", "三季度投诉率环比增长的目标难以达到"):
            self.chart["title"] = title
            self.assertNotIn("quarter_basis", self.codes(), title)
        self.chart["title"] = "三季度投诉率环比上升"
        self.assertNotIn("quarter_basis", self.codes({"prompt": "第二季度投诉率1.6%。"}))
        for value in ("0", "1.7", "1.4–1.6", "约1.5", "—"):
            self.grid["table"]["rows"][-1][2] = value
            self.assertNotIn("quarter_basis", self.codes(), value)
        self.grid["table"] = table()
        self.grid["table"]["rows"].append(self.grid["table"]["rows"][-1].copy())
        self.assertNotIn("quarter_basis", self.codes())

    def test_missing_comparison_rejects_ambiguous_tables_and_missing_endpoints(self):
        self.chart["title"] = "三季度投诉率环比上升"
        self.grid["table"]["rows"][-1][-1] = "未提供"
        self.assertNotIn("quarter_basis", self.codes())
        self.grid["table"] = table()
        third = blueprint.pages_of(self.deck)[2]
        third.update(layout="table", table=table())
        self.assertNotIn("quarter_basis", self.codes())
        third["table"]["rows"][-1][2] = "1.5"
        self.assertNotIn("quarter_basis", self.codes())

    def test_missing_comparison_uses_adjacent_quarters_and_checks_available_chart_data(self):
        self.chart["title"] = "2026年第一季度投诉率环比下降"
        self.grid["table"]["columns"][1:] = ["2025Q3", "2025Q4", "2026Q1"]
        self.assertIn("quarter_basis", self.codes())
        self.grid["table"]["columns"][2] = "2025Q2"
        self.assertNotIn("quarter_basis", self.codes())
        self.grid["table"]["columns"][1:] = ["2025Q2", "2025Q3", "2026Q1"]
        self.assertNotIn("quarter_basis", self.codes())
        self.grid["table"] = table()
        self.chart["title"] = "三季度投诉率环比上升"
        self.chart["chart"]["series"] = [{"name": "投诉率（%）", "values": [1.2, 1.4, 1.8]}]
        self.assertNotIn("quarter_basis", self.codes())

    def test_refuse_missing_units_ambiguous_and_mixed_axes(self):
        grid = table()
        original = copy.deepcopy(grid)
        self.assertEqual(trends.table_values(grid)[claims.Key("Q2", "收入", "万元")], Decimal("110"))
        self.assertEqual(grid, original)
        self.assertNotIn(claims.Key("Q2", "投诉率", "%"), trends.table_values(grid))
        for v in ("~110", "110元", "约110", "110–115", "11万", "110%", "—", "未提供", "1,10"):
            grid["rows"][0][2] = v
            self.assertNotIn(claims.Key("Q2", "收入", "万元"), trends.table_values(grid), v)
        for name in ("收入", "华东收入（万元）", "目标收入（万元）", "收入同比（%）"):
            grid = table()
            grid["rows"][0][0] = name
            self.assertNotIn(claims.Key("Q2", "收入", "万元"), trends.table_values(grid), name)
        grid = table()
        grid["rows"].append(["收入（元）", "1", "2", "3"])
        self.assertNotIn(claims.Key("Q2", "收入", "万元"), trends.table_values(grid))
        for columns in (["指标", "一季度", "Q1", "第二季度"], ["指标", "一季度", "二季度", "华南"],
                        ["指标", "2025年", "2026Q1", "2026Q2"], ["指标", "Q1", "2026Q2", "Q3"],
                        ["情景", "第一季度", "第二季度", "第三季度"]):
            self.assertEqual(trends.table_values(dict(table(), columns=columns)), {})
        self.assertEqual(trends.table_values(None), {})
