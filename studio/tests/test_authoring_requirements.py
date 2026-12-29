"""Check the trial's advisory coverage against user wording and visible page content."""

import unittest

from sources import authoring_requirements, research_plan


class RequirementCoverageTest(unittest.TestCase):
    job = {"id": "design", "mode": "dialog", "agentPhase": "design", "researchVersion": 2,
           "authoringTrial": True, "agentAction": "message", "prompt": "请说明全国全年业务量和增速。"}

    def results(self, visible, *, sources=(), prompt=None, **fields):
        job = self.job if prompt is None else {**self.job, "prompt": prompt}
        quote = {"page": 1, "title": "规模与结构概况", "focus": visible, "carrier": "数据摘要",
                 "evidence": "F001 原文", **fields}
        plan = {"evidence": {f"F{i:03}": {"excerpt": excerpt} for i, excerpt in enumerate(sources, 1)},
                "pages": [{"page": 1, "refs": ["F001"]}]}
        return authoring_requirements.assess(job, {"outline": [quote]}, plan)

    def test_annual_amount_and_rate_are_independent_of_notes_and_references(self):
        source = "全国全年业务量1750.8亿件，同比增长21.5%。"
        rows = self.results("全国全年业务量持续扩大，同比增长21.5%。日均业务量4亿件。",
                            sources=[source], notes=source, evidence=source)
        self.assertEqual([(row["status"], row["sourceFound"], row["pages"]) for row in rows],
                         [("missing", True, [1]), ("written", True, [1])])
        self.assertEqual(authoring_requirements.public_review(rows), {"count": 1, "items": [
            {"number": 1, "kind": "总量或规模", "status": "missing", "pages": [1], "sourceFound": True},
        ]})
        rows = self.results(source, sources=[source])
        self.assertEqual([row["status"] for row in rows], ["written", "written"])

    def test_unknown_in_adjacent_clause_does_not_mask_verified_growth(self):
        rows = self.results("同比增速21.5%，全国全年总量待核。", sources=["全国全年业务量1750.8亿件，同比增长21.5%。"])
        self.assertEqual([row["status"] for row in rows], ["review", "written"])

    def test_distinct_object_or_time_and_repeated_question_are_not_completed(self):
        for visible, text in (
            ("2025年全国外运总量400件，同比增长40%。", "请说明本地同种材料的采购总量和增速"),
            ("全国同城日均业务量400件，同比增长40%。", self.job["prompt"]),
            ("全国2025年3月业务量400件，同比增长40%。", self.job["prompt"]),
        ):
            with self.subTest(visible=visible):
                rows = self.results(visible, prompt=text)
                self.assertTrue(all(row["status"] != "written" for row in rows))
        rows = self.results("下一步请说明周转如何改变结论才有意义。", prompt="请说明周转如何改变结论")
        self.assertEqual(rows[0]["status"], "review")

    def test_native_table_uses_one_row_at_a_time(self):
        rows = self.results("原生表格", table={
            "columns": ["范围", "时间", "指标", "数值（亿件）"],
            "rows": [["全国", "2025年", "业务量", "1750.8"], ["同城", "日均", "业务量", "4"]],
        })
        self.assertEqual([row["status"] for row in rows], ["written", "missing"])

    def test_no_advice_or_raw_data_is_added_to_legacy_work(self):
        proposal = {"outline": [{"page": 1, "title": "试点位置", "focus": "同城退货步骤",
                                 "evidence": "负责人登记", "carrier": "流程"}]}
        ordinary = research_plan.handoff({**self.job, "authoringTrial": False}, {}, proposal)
        self.assertNotIn("coverage", ordinary)
        trial = research_plan.handoff(self.job, {}, proposal)
        self.assertNotIn("全国全年业务量", str(authoring_requirements.public_review(trial["coverage"])))
