"""C2 controls for source versions, comparable scopes, and conditional cost formulas."""

from decimal import Decimal
import unittest

from sources import research_plan


class ReasoningBaselineTest(unittest.TestCase):
    job = {"id": "design", "authoringTrial": True, "mode": "dialog", "agentPhase": "design", "researchVersion": 2}

    def outline(self, focus, evidence, *, title="核对原资料并保持统计范围"):
        return {"outline": [{"page": 1, "title": title, "focus": focus,
                             "evidence": evidence, "carrier": "数值与口径对照"}]}

    def test_preliminary_and_final_versions_are_preserved_but_c1_does_not_select_final(self):
        texts = ("2025年全国全年业务量初步统计1560.4亿件，同比增长10%。",
                 "2025年全国全年业务量最终统计1572.6亿件，同比增长10.5%。")
        ledger = {f"F{i:03}": {"claim": text, "excerpt": text, "q": f"Q{i}", "url": f"https://example.org/{name}"}
                  for i, (name, text) in enumerate(zip(("briefing", "annual-report"), texts), 1)}
        job = {**self.job, "agentAction": "message", "prompt": "请说明2025年全国全年业务量和增速。",
               "researchPlan": {"evidence": ledger}}
        for i, text in enumerate(texts, 1):
            trial = research_plan.handoff(job, {}, self.outline(text, f"F{i:03}"))
            self.assertEqual(trial["evidence"], ledger)
            self.assertEqual(trial["pages"][0]["refs"], [f"F{i:03}"])
        # The C2 acceptance oracle chooses the final statement for the same
        # reporting period and measurement, and identifies prior figures as preliminary.
        self.assertIn("最终", texts[1])
        self.assertIn("1572.6亿件", texts[1])

    def test_same_number_with_different_scope_does_not_cover_requested_value(self):
        subject = "2025年全国全年业务量400件，同比增长12%。"
        other = "2025年同城全年业务量400件，同比增长12%。"
        ledger = {"F001": {"claim": subject, "excerpt": subject, "q": "Q1", "url": "https://example.org/national"},
                  "F002": {"claim": other, "excerpt": other, "q": "Q2", "url": "https://example.org/local"}}
        job = {**self.job, "agentAction": "message", "prompt": "请说明2025年全国全年业务量和增速。",
               "researchPlan": {"evidence": ledger}}
        wrong = research_plan.handoff(job, {}, self.outline(other, "F002"))
        good = research_plan.handoff(job, {}, self.outline(subject, "F001"))
        self.assertTrue(all(row["status"] != "written" and row["sourceFound"] for row in wrong["coverage"]))
        self.assertTrue(all(row["status"] == "written" for row in good["coverage"]))

    def test_present_formula_is_not_yet_validated_against_cash_direction(self):
        fixed, alternative, variable, rental = map(Decimal, ("14", "0.90", "0.60", "0.20"))
        # Income to the entity making the decision reduces its net cost.
        threshold = fixed / (alternative - variable + rental)
        self.assertEqual(threshold, Decimal(28))
        self.assertGreater(fixed / 27 + variable - rental, alternative)
        self.assertLess(fixed / 29 + variable - rental, alternative)
        reversed_threshold = fixed / (alternative - variable - rental)
        self.assertEqual(reversed_threshold, Decimal(140))
        # Current handoff accepts either formula. This is a C2 negative control,
        # not evidence that C1 can verify the economic direction of a calculation.
        for sign, figure in (("-", threshold), ("+", reversed_threshold)):
            focus = f"净成本 = 固定投入 ÷ 周转次数 + 变动支出 {sign} 本方租金收入，持平需{figure}次。"
            proposal = self.outline(focus, "内部试算参数")
            self.assertTrue(research_plan.handoff(self.job, {}, proposal)["pages"])
