import unittest

from test_blueprint import example_blueprint
from engine_core import universal
from sources import topic_research


class ConsistencyTest(unittest.TestCase):
    def setUp(self):
        self.raw = example_blueprint()
        self.page = self.raw["sections"][0]["slides"][0]
        self.page.update(layout="chart", title="第二季度收入环比增长10%",
                         chart={"type": "column", "categories": ["第一季度", "第二季度"],
                                "series": [{"name": "收入（万元）", "values": [100, 110]}]})
        self.block = self.page["blocks"][0]
        self.fact = "第一季度收入100万元，第二季度收入110万元，环比增长10%。"
        self.block.update(body=self.fact, evidence=[{"id": "F001", "role": "primary"}])
        self.job = {"targetPages": 3, "research": {"schema": topic_research.SCHEMA,
                    "facts": [{"fact_id": "F001", "claim": self.fact}]}}
        self.series = self.page["chart"]["series"][0]

    def check(self, message):
        with self.assertRaisesRegex(universal.DataConflict, message) as caught:
            universal.validated(self.raw, self.job)
        self.assertEqual(caught.exception.page, 1)
        self.assertIn("数字冲突", universal.page_repair_task(self.raw, caught.exception, self.job))

    def test_chart_direction_magnitude_and_evidence(self):
        universal.validated(self.raw, self.job)
        self.series["values"][1] = 90
        self.check("标题与图表")
        self.series["values"][1] = 110
        self.page["title"] = "第二季度收入环比增长80%"
        self.check("标题与图表")
        self.page["title"] = "第二季度收入环比增长10%"
        self.block["body"] = self.fact.replace("110", "170")
        self.check("F001")
        self.block["body"] = "第一季度收入为100万元，第二季度收入为110万元，两季合计320万元。"
        self.check("合计有误")
        self.block["body"] = self.block["body"].replace("320", "210")
        universal.validated(self.raw, self.job)

    def test_units_periods_and_precision(self):
        self.series["values"] = [30, 40]
        self.page["title"] = "第二季度收入环比增长33.3%"
        universal.validated(self.raw, self.job)
        self.series.update(name="利润(%)", values=[18.4, 31.2])
        self.page["title"] = "第二季度利润环比提高12.8个百分点"
        universal.validated(self.raw, self.job)
        self.page["title"] = "第二季度利润环比提高12.8%"
        self.check("标题与图表")
        self.page["title"] = "第二季度利润同比提高12.8%"
        universal.validated(self.raw, self.job)
        self.series.update(name="收入(万元)", values=[0, 90])
        self.page["title"] = "第二季度收入环比增长10%"
        universal.validated(self.raw, self.job)
        self.series["values"] = [100, 90]
        self.page["chart"]["categories"] = ["2025年", "2026年"]
        self.page["title"] = "2026年收入同比下降10%"
        universal.validated(self.raw, self.job)
        self.page["title"] = "2026年收入同比增长10%"
        self.check("标题与图表")

    def test_no_guessing_in_distinct_scenarios(self):
        self.block["body"] = "根据压力测试，若第二季度收入达到170万元，则需要重新核算后续回款。"
        universal.validated(self.raw, self.job)
        self.block["body"] = "第一季度收入100万元，第二季度收入110美元，两季合计320万元。"
        universal.validated(self.raw, self.job)
        self.page["title"] = "第二季度收入环比增长50%是下一阶段的计划"
        universal.validated(self.raw, self.job)

    def test_rate_points_and_ambiguous_totals(self):
        self.series.update(name="转化率（%）", values=[18.4, 31.2])
        self.page["title"] = "第二季度转化率环比提高12.8个百分点"
        self.block.update(body="2025年收入100万元，第二季度收入110万元，两年合计320万元。", evidence=[])
        self.job = {"targetPages": 3}
        universal.validated(self.raw, self.job)
        self.page["title"] = "第二季度转化率环比提高12.8%"
        self.check("标题与图表")

    def test_prior_approval_preserved_but_new_plans_and_structural_errors_still_block(self):
        self.series["values"][1] = 90
        self.job["approvedBlueprint"] = self.raw
        self.check("标题与图表")
        with self.assertLogs(level="WARNING") as log:
            universal.validated(self.raw, self.job, approved=True)
        self.assertIn("page 1", log.output[0])
        with self.assertRaises(universal.DataConflict):
            universal.validated(dict(self.raw), self.job, approved=True)
        self.page["title"] = ""
        with self.assertRaises(ValueError):
            universal.validated(self.raw, self.job, approved=True)
