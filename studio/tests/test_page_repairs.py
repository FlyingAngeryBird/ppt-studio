import copy
import json
import unittest

from design_system import blueprint
from engine_core import repairs, universal
from test_blueprint import example_blueprint


class PageRepairTest(unittest.TestCase):
    def setUp(self):
        self.raw = example_blueprint()
        self.rows = blueprint.pages_of(self.raw)

    def test_local_messages_and_joint_repair(self):
        source = copy.deepcopy(self.raw)
        rows = blueprint.pages_of(source)
        rows[0]["blocks"].pop()
        rows[1]["blocks"][0]["body"] = "少字"
        with self.assertRaises(blueprint.InvalidPage) as caught:
            universal.validated(source, {})
        issues = universal.repair_scope(source, caught.exception, {})
        self.assertEqual([item.page for item in issues], [1, 2])
        prompt = universal.page_repair_task(source, issues, {})
        self.assertIn("只修正第 1、2 页", prompt)
        self.assertIn("当前无外部检索事实 ID", prompt)
        self.assertNotIn(rows[2]["title"], prompt)
        answer = {"repairs": [{"page": i, "slide": self.rows[i-1]} for i in (2, 1)]}
        before = copy.deepcopy(source)
        result = universal.repaired_deck(json.dumps(answer), source, issues)
        self.assertEqual(source, before)
        self.assertEqual(result, self.raw)
        universal.validated(result, {})
        blueprint.pages_of(result)[2].clear()
        self.assertEqual(source, before)

    def test_full_reply_is_only_a_source_of_requested_pages(self):
        changed = copy.deepcopy(self.raw)
        changed["tone"] = "dramatic"
        changed["sections"][0]["question"] = "这份额外变动不能进入其他章节"
        first, second, third = blueprint.pages_of(changed)
        first["notes"] = third["notes"] = "未请求的修改"
        second["notes"] = "收到修复"
        for result in (changed, {"blueprint": changed},
                       {"reply": "越权替换", "proposal": {"blueprint": changed}, "resetGoal": True}):
            deck = universal.repaired_deck(json.dumps(result), self.raw, 2)
            self.assertEqual(deck["sections"][0], self.raw["sections"][0])
            self.assertEqual(deck["sections"][2], self.raw["sections"][2])
            self.assertEqual(deck["tone"], self.raw["tone"])
            self.assertEqual(blueprint.pages_of(deck)[1], second)

    def test_missing_sections_or_global_issues_use_full_validation(self):
        issue = blueprint.InvalidPage(1, "试验")
        for last in (None, 3, {}, {"slides": "错误"}, {"slides": [None]}, {"slides": []}):
            raw = copy.deepcopy(self.raw)
            raw["sections"][-1] = last
            self.assertFalse(universal.repair_scope(raw, issue, {}))
        self.assertFalse(universal.repair_scope(self.raw, ValueError("全局"), {}))
        self.assertFalse(universal.repair_scope(self.raw, issue, {"targetPages": 8}))
        self.rows[0]["extra"] = "字" * 25000
        self.assertFalse(universal.repair_scope(self.raw, issue, {}))

    def test_user_revisions_revalidate_the_complete_proposal_but_first_drafts_stay_local(self):
        issue = blueprint.InvalidPage(1, "字段过长")
        goal = {"role": "agent", "phase": "goal", "proposal": {"kind": "goal"}}
        design = {"role": "agent", "phase": "design", "proposal": {"kind": "design"}}
        first = {"agentPhase": "design", "context": [goal]}
        for job in ({}, first, {**first, "context": [goal, {"role": "user", "phase": "design"}]}):
            self.assertEqual(universal.repair_scope(self.raw, issue, job), (issue,))
        for job in ({"agentPhase": "revise"}, {**first, "context": [goal, design, {"role": "user"}]}):
            self.assertEqual(universal.repair_scope(self.raw, issue, job), ())
            prompt = universal.repair_task(job, issue, planning=True)
            self.assertIn("用户本轮要求", prompt)
            self.assertIn("proposal.blueprint", prompt)

    def test_mixed_numeric_and_schema_issues(self):
        self.rows[0].update(layout="chart", title="第二季度收入环比增长10%",
                            chart={"type": "line", "categories": ["第一季度", "第二季度"],
                                   "series": [{"name": "收入（万元）", "values": [100, 90]}]})
        self.rows[2]["takeaway"] = "过短"
        with self.assertRaises(blueprint.InvalidPage) as caught:
            universal.validated(self.raw, {})
        issues = universal.repair_scope(self.raw, caught.exception, {})
        self.assertEqual([item.page for item in issues], [1, 3])
        self.assertIsInstance(issues[0], universal.DataConflict)
        self.assertIn("数字冲突", universal.page_repair_task(self.raw, issues, {}))

    def test_no_missing_duplicate_extra_boolean_or_renumbered_pages(self):
        patch = {"page": 1, "slide": self.rows[0]}
        for candidate in ({"page": True, "slide": {}}, {"page": 2, "slide": {}},
                          {"page": 1, "slide": {"page": 2}},
                          {"page": 1, "slide": []}, {"sections": self.raw["sections"][1:]},
                          {"repairs": []}, {"repairs": [patch, patch]}, {"proposal": {}}):
            with self.assertRaises(ValueError):
                repairs.splice(candidate, self.raw, (1,))
        with self.assertRaises(ValueError):
            repairs.splice({"repairs": [patch, patch]}, self.raw, (1, 2))
        with self.assertRaises(ValueError):
            repairs.splice(patch, self.raw, (0,))

    def test_repair_cannot_erase_data_object(self):
        for layout, key in (("table", "table"), ("chart", "chart"), ("case", "metrics"), ("metrics", "metrics")):
            self.rows[0].update(layout=layout, **{key: ["存在的原始记录"]})
            for slide in ({"layout": layout}, {"layout": "pillars", key: ["占位"]}):
                with self.assertRaisesRegex(ValueError, "不能删除"):
                    repairs.splice({"page": 1, "slide": slide}, self.raw, (1,))

    def test_missing_optional_content_is_carried_over_without_mutating_reply(self):
        original = self.rows[0]
        original.update(layout="visual", notes="保留这页讲稿", image="intro.jpg", imagePrompt="subject",
                        hero="X" * 25)
        reply = {"page": 1, "slide": {"layout": "visual", "notes": " "}}
        repaired = blueprint.pages_of(repairs.splice(reply, self.raw, (1,)))[0]
        self.assertEqual(repaired["notes"], original["notes"])
        self.assertEqual(repaired["image"], original["image"])
        self.assertEqual(repaired["imagePrompt"], original["imagePrompt"])
        self.assertNotIn("hero", repaired)
        self.assertNotIn("image", reply["slide"])
        reply["slide"].update(layout="pillars", notes="新的讲稿")
        repaired = blueprint.pages_of(repairs.splice(reply, self.raw, (1,)))[0]
        self.assertNotIn("image", repaired)
        self.assertEqual(repaired["notes"], "新的讲稿")
