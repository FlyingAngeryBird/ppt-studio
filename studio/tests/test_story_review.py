"""Editorial guidance and review are scoped to a validated draft, never an authorization."""

import copy
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from design_system import blueprint, claims, editorial, story
from engine_core import universal
from test_blueprint import example_blueprint


def quarterly_deck():
    raw = example_blueprint()
    row = raw["sections"][0]["slides"][0]
    row.update(layout="chart", title="第二季度收入环比增长10%",
               chart={"type": "column", "categories": ["第一季度", "第二季度", "第三季度"],
                      "series": [{"name": "收入（万元）", "values": [100, 110, 108]}]},
               lead="第二季度收入110万元，第三季度收入108万元。")
    row["blocks"][0]["body"] = "第二季度收入110万元，样本保持一致，后续还需要进一步分析原因。"
    raw["sections"][1]["slides"][0]["notes"] = "Q2 收入 110 万元。按相同门店和时间窗口复核，再提供给运营团队。"
    raw["thesis"] = "第二季度收入环比增长10%，建议先查明按门店划分的收入差异。"
    return raw


class BriefTest(unittest.TestCase):
    def test_compact_prompt_scopes_contract_for_channel_and_one_page_repair(self):
        job = {"prompt": "5分钟现场汇报，复盘经营变化", "targetPages": 6,
               "options": {"imageUsage": ["none"], "speakerNotes": True}}
        script = universal.protocol(job)
        for phrase in ("金字塔蓝图", "严格 6 页", "50秒", "22–38", "每页必须有 notes", "每个 value",
                       "省略 image", "至少 16", "至少一项主论据"):
            self.assertIn(phrase, script)
        self.assertNotIn("30–70", script)
        self.assertNotIn("已启用自动配图", script)
        repair = universal.protocol(job, repair=True)
        self.assertNotIn("金字塔蓝图", repair)
        self.assertNotIn("所有 slides 合计", repair)
        self.assertIn("当前无外部检索事实 ID", repair)
        for layout in blueprint.LAYOUTS:
            self.assertIn(layout, repair)
        job["prompt"] = "独立阅读的会前预读稿"
        job["options"] = {"imageUsage": ["web"], "speakerNotes": False}
        reading = universal.protocol(job)
        self.assertIn("32–55", reading)
        self.assertIn("已启用自动配图", reading)
        self.assertNotIn("每页必须有 notes", reading)
        job["options"]["narrationAudio"] = True
        self.assertIn("每页必须有 notes", universal.protocol(job))

    def test_cues_repeat_only_limited_quantities_from_the_brief(self):
        text = "计划新增 １８ 家。连续两周高于1.5%时暂停。没有对照组。其他内容不应被转述。"
        cues = editorial.source_cues({"prompt": text})
        for phrase in ("新增18家", "增量", "连续时长", "没有对照组"):
            self.assertIn(phrase, cues)
        self.assertNotIn("其他内容", cues)
        self.assertNotIn("增量", editorial.source_cues({"prompt": "第一版新增18家，后改为扩至18家"}))
        self.assertEqual(editorial.source_cues({"preparedSources": text}), "")

    def test_intent_from_user_not_materials(self):
        self.assertEqual(story.brief({"preparedSources": {"secret": "现场演讲"}})[0], "auto")
        self.assertEqual(story.brief({"prompt": "现场演讲和独立阅读两用", "goal": "阅读版"})[0], "auto")
        self.assertEqual(story.brief({"prompt": "不要现场汇报，改为阅读版", "goal": "演讲稿"})[0], "reading")
        self.assertEqual(story.brief({"prompt": "５分钟现场汇报", "titlePrompt": "会前预读"})[:2], ("spoken", 5))
        self.assertIn("60秒", story.instruction({"titlePrompt": "5分钟现场汇报，经营复盘", "targetPages": 5}))
        self.assertIn("练习", story.instruction({"goal": "给新人做培训"}))
        self.assertIn("停止条件", story.instruction({"prompt": "董事会决策"}))
        self.assertIn("单元经济", story.instruction({"prompt": "开店计划"}))
        self.assertIn("关键假设", universal.protocol({"prompt": "pre-read"}))
        self.assertIn("练习", universal.protocol({"options": {"narrativeMode": "instructional"}}))
        self.assertEqual(story.brief({"options": {"deliveryPurpose": "presentation"}})[0], "spoken")
        self.assertEqual(story.brief({"options": {"deliveryPurpose": "text"}})[0], "reading")
        self.assertEqual(story.brief({"prompt": "阅读版", "options": {"deliveryPurpose": "presentation"}})[0], "reading")
        self.assertNotIn("平均每页", story.instruction({"prompt": "5到10分钟演讲稿"}))

    def test_legacy_notes_and_updated_mode(self):
        raw = quarterly_deck()
        deck = universal.validated(raw, {"prompt": "5分钟现场演讲"})
        page = blueprint.pages_of(deck)[1]
        self.assertEqual(deck["deliveryMode"], "spoken")
        self.assertEqual(universal._note(page, "spoken"), page["title"] + "\n\n" + page["notes"])
        for mode in (None, "reading"):
            self.assertIn(page["blocks"][0]["body"], universal._note(page, mode))
        for short in ("一句话", page["blocks"][0]["body"]):
            self.assertIn(page["lead"], universal._note(dict(page, notes=short), "spoken"))
        self.assertNotIn("deliveryMode", universal.validated(raw, {"prompt": "现场演讲"}, approved=True))
        self.assertEqual(universal.validated(deck, {}, approved=True), deck)


class ClaimTest(unittest.TestCase):
    def test_offsets_aliases_and_precision(self):
        s = "第二季度收入 １,１００.５０ 万元；2026年Q3投诉率环比下降0.6个百分点。"
        a, b = list(claims.references(s))
        self.assertEqual(a.value, Decimal("1100.50"))
        self.assertEqual(a.key, ("Q2", "收入", "万元", ""))
        self.assertEqual(s[a.start:a.end], "１,１００.５０")
        self.assertEqual(b.key, ("2026Q3", "投诉率", "个百分点", "环比"))
        self.assertEqual(s[b.start:b.end], "下降0.6")
        self.assertTrue(b.agrees(Decimal("-0.64")))
        self.assertFalse(b.agrees(Decimal("-0.66")))
        self.assertFalse(b.agrees(Decimal("0.6")))

    def test_do_not_guess_missing_scope_or_units(self):
        s = ("华东第二季度收入110万元，预计第二季度收入110万元；目标：Q2收入110万元。"
             "Q2收入110万元至130万元。Q2收入110万元/家。Q2收入110万元以上。"
             "第二季度收入110，Q2利润增长20%，Q2收入110万元的目标。")
        self.assertEqual(list(claims.references(s)), [])
        self.assertEqual(len(list(claims.references("原始口径\nQ2收入110万元"))), 1)

    def test_series_change_and_repeated_periods(self):
        sample = {"type": "line", "categories": ["2025 Q4", "2026年第一季度", "2026 Q2"],
                  "series": [{"name": "投诉率（%）", "values": [1, 1.5, 1.2]}]}
        v = claims.chart_values(sample)
        self.assertEqual(v[("2026Q1", "投诉率", "个百分点", "环比")], Decimal("0.5"))
        self.assertEqual(v[("2026Q2", "投诉率", "%", "环比")], Decimal("-20"))
        self.assertEqual(claims.chart_values(dict(sample, series=sample["series"] * 2)), {})
        self.assertEqual(claims.chart_values(dict(sample, type="pie")), {})
        for labels in (["Q1", "Q3", "Q3"], ["Q1", "Q3", "月份"], ["Q1", "Q2", "第二季度"]):
            self.assertFalse(any(k.basis for k in claims.chart_values(dict(sample, categories=labels))))
        for values in ([None, 9], [0, 11], [-5, 3]):
            chart = {"type": "line", "categories": ["2024年", "2025年"], "series": [{"name": "收入(元)", "values": values}]}
            self.assertFalse(any(k.basis for k in claims.chart_values(chart)))


class ReviewTest(unittest.TestCase):
    def test_distinguish_increment_total_and_explicit_correction(self):
        deck = universal.validated(quarterly_deck(), {})
        page = blueprint.pages_of(deck)[1]
        job = {"prompt": "拟新增 １８ 家。并非扩至18家。"}

        def reports(text):
            page["notes"] = text
            return [i["page"] for i in editorial.assess(deck, job)["items"] if i["code"] == "increment_total"]

        for text in ("拟扩至18家。", "暂不批18家总量。", "总数将达到18家。", "单独按总计18家评估。",
                     "18家不是总量。另一个地区拟扩至18家。", "18家是总规模。"):
            self.assertEqual(reports(text), [2], text)
        for text in ("18家是新增、不是扩至18家。", "新增18家，并非总计18家。", "新增18家，不是扩至18家的方案。",
                     "不要把增量误写为『扩至18家』。", "18家是新增，非总量。", "扩至30家，新增18家。",
                     "18家总量说法有误。", "扩至18家是错误表述。", "由18家扩至20家。", "总计118家。"):
            self.assertEqual(reports(text), [], text)
        job["prompt"] = "新增18家。第二个城市扩至18家。"
        self.assertFalse(reports("该市扩至18家。"))
        self.assertNotIn("指增量", editorial.source_cues(job))

    def test_missing_explicit_subject_is_advisory_and_preserves_privacy(self):
        deck = universal.validated(quarterly_deck(), {})
        cover = blueprint.pages_of(deck)[0]
        cover.update(layout="cover-hero", title="建议限制本期扩张规模")
        job = {"prompt": "主题是蓝山便利店运营复盘，受众为管理层。"}
        result = editorial.assess(deck, job)
        self.assertIn(("cover_subject", 1), {(r["code"], r["page"]) for r in result["items"]})
        self.assertNotIn("蓝山", json.dumps(result, ensure_ascii=False))
        for text in ("", "讨论库房，主题是一个非常长的、涉及多种详细条件和要求的多章节复杂分析课题。"):
            self.assertEqual(editorial.assess(deck, {"prompt": text})["items"], [])
        cover["lead"] = "蓝山便利店运营复盘，先查明风险再做扩店决策。"
        self.assertFalse(editorial.assess(deck, job)["items"])

    def test_order_share_cannot_establish_customer_growth(self):
        deck = universal.validated(quarterly_deck(), {})
        page = blueprint.pages_of(deck)[1]
        job = {"prompt": "自提订单占比的分母为各期全部已核销订单。"}

        def reports(text):
            page["notes"] = text
            return {r["code"] for r in editorial.assess(deck, job)["items"]}

        for text in ("订单占比提高，说明更多顾客使用自提。", "自提渗透率上升，说明用的人多了。"):
            self.assertIn("denominator", reports(text))
        for text in ("订单占比提高，尚不能说明更多顾客使用自提。", "自提订单占比提高，顾客人数待核实。",
                     "目前已有更多顾客使用自提。", "订单占比提高，说明订单结构发生了变化。"):
            self.assertNotIn("denominator", reports(text))
        job["prompt"] = "分母为全部已核销顾客人数。"
        self.assertNotIn("denominator", reports("订单占比提高，说明更多顾客使用自提。"))

    def test_cross_page_change_in_notes_and_source_only_reported_no_mutation(self):
        deck = universal.validated(quarterly_deck(), {})
        self.assertEqual(editorial.assess(deck, {})["items"], [])
        page = blueprint.pages_of(deck)[1]
        page["notes"] = "第二季度收入环比增长15%，请财务在会议后给出对照表。Q2收入130万元。"
        before = copy.deepcopy(deck)
        review = editorial.assess(deck, {"prompt": "Q2收入110万元。保密说明不得复制。"})
        self.assertEqual(before, deck)
        self.assertEqual(review["dataPages"], 1)
        self.assertEqual(review["pages"], 3)
        self.assertEqual(len([a for a in review["items"] if a["code"] == "linked_amount"
                              and a["page"] == 2 and a["related"] == 1]), 2)
        self.assertIn("source_amount", {a["code"] for a in review["items"]})
        self.assertNotIn("保密", json.dumps(review, ensure_ascii=False))

    def test_different_values_ambiguous_source_and_scope(self):
        deck = universal.validated(quarterly_deck(), {})
        job = {"titlePrompt": "第一季度收入100万元，第二季度收入110万元。第二季度收入120万元。"}
        self.assertEqual(editorial.assess(deck, job)["count"], 0)
        page = blueprint.pages_of(deck)[1]
        for s in ("Q1收入100万元", "Q2净利润150万元", "华南Q2收入120万元", "Q2收入120美元", "2024年Q2收入120万元"):
            page["notes"] = s
            self.assertEqual(editorial.assess(deck, job)["items"], [])

    def test_editing_findings_are_specific_and_advisory(self):
        deck = universal.validated(quarterly_deck(), {})
        a, b, c = blueprint.pages_of(deck)
        a["title"] = "本季度不直接扩至18家"
        b["notes"] = "排班调整直接导致投诉上升。"
        b["takeaway"] = c["takeaway"] = "预计全年实现600万元收入。"
        job = {"prompt": "经营决策。新增18家门店。没有对照组。"}
        codes = {item["code"] for item in editorial.assess(deck, job)["items"]}
        self.assertTrue({"increment_total", "causality", "forecast", "repeated_conclusion"} <= codes)
        b["notes"] = "没有对照组，不能证明排班调整直接导致投诉上升。"
        job["prompt"] += "另一地区扩至18家。"
        self.assertFalse({"increment_total", "causality"} & {a["code"] for a in editorial.assess(deck, job)["items"]})

    def test_bounded_and_fail_soft_report(self):
        deck = universal.validated(quarterly_deck(), {"prompt": "现场汇报"})
        page = blueprint.pages_of(deck)[1]
        page["notes"] = ""
        deck["sections"][0]["slides"] = [dict(page, page=i) for i in range(1, 59)]
        result = editorial.assess(deck, {"options": {"speakerNotes": True}})
        self.assertEqual(len(result["items"]), 30)
        self.assertGreater(result["count"], 30)
        with self.assertLogs(level="WARNING"), patch.object(editorial, "assess", side_effect=ValueError("secret")):
            self.assertEqual(universal.review_summary(deck, {}), {"unavailable": True})
