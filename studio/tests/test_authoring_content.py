"""Standard v2 binds exact sources and checks the proposed slide roster."""

import os
import tempfile
import unittest
from xml.etree import ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from _p0_harness import P0Harness
from design_system import blueprint
from engine_core import prompts, universal
from services import delivery
from sources import authoring_content, research_plan, topic_research
from test_blueprint import example_blueprint

NET = "2025年试点的净增网点为18家，观察期覆盖完整年度。"
GROSS = "2025年末另一项抽样显示新增网点为24家，未剔除年内关闭的网点。"
TABLE_COLUMNS = ["组别", "期间", "指标", "数值（家）", "样本范围", "关店处理"]
TABLE_ROWS = [["运营组", "2025年", "年末较年初净增", "18", "原试点区域", "已扣关店"],
              ["调查组", "2025年", "年度新增", "24", "其他区域", "未剔除关店"]]
TABLE_NET = "运营组的全年台账显示，原试点区域年末网点比年初净增18家。"
TABLE_GROSS = "另一调查组对不同范围的门店抽样，在本年度统计到新增24家，未剔除关店记录。"



def draft():
    raw = example_blueprint()
    first, second, third = blueprint.pages_of(raw)
    first.update(title="台账显示试点净增网点18家", notes="年度台账净增网点为18家。")
    second.update(title="另一口径显示新增网点24家", notes="新增网点为24家，未扣关店。")
    third.update(title="先验证分区留存情况再扩张", notes="请在相同范围内核对后决定。")
    third["blocks"][0]["body"] = "净增网点为18家与新增网点为24家来自不同台账，必须同口径复核。"
    return raw


def source_plan():
    return {"turn": "design", "route": "direct", "questions": {"Q1": {}, "Q2": {}}, "budget": 4,
            "evidence": {f"F{i:03}": {"q": f"Q{i}", "excerpt": row, "claim": row, "url": f"https://example.org/{i}"}
                         for i, row in enumerate((NET, GROSS), 1)}}


class ConfirmedContentTest(unittest.TestCase):
    job = {"id": "design", "agentPhase": "design", "mode": "dialog", "targetPages": 3, "researchVersion": 2,
           "options": {"speakerNotes": True}}

    def test_closed_sample_binds_the_used_attachment_and_rejects_wrong_number(self):
        job = {**self.job, "researchBoundary": "closed", "prompt": "只用提供的资料"}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "report.txt"
            source.write_text(NET + "\n" + GROSS, encoding="utf-8")
            plan = research_plan.handoff(job, {}, {"blueprint": universal.validated(draft(), job)},
                                         materials={"inputs/report.txt": source})
        self.assertEqual([row["refs"] for row in plan["pages"]], [["M001"], ["M002"], ["M001", "M002"]])
        self.assertEqual(plan["evidence"]["M001"]["excerpt"], NET)
        self.assertEqual(plan["evidence"]["M002"]["source"], "inputs/report.txt")
        wrong = draft()
        blueprint.pages_of(wrong)[0]["title"] = "年度台账显示试点净增加了99家"
        with self.assertRaisesRegex(ValueError, "第 1 页.*99家.*资料"):
            research_plan.handoff({**job, "researchPlan": plan}, {}, {"blueprint": universal.validated(wrong, job)})

    def test_optional_attachment_receipt_does_not_require_a_plan_or_analysis(self):
        job = {**self.job, "researchBoundary": "closed", "titlePrompt": NET}
        update = research_plan.checkpoint(job, {"op": "evidence", "source": "conversation",
                                               "claim": NET, "excerpt": NET}, {}, {"searching": 0, "fetching": 0})
        self.assertIn("M001", update["researchPlan"]["evidence"])
        self.assertIsNone(research_plan.status({**job, **update}))

    def test_native_table_header_unit_binds_both_rows_and_rejects_wrong_cells(self):
        job = {**self.job, "researchBoundary": "closed", "prompt": "只用提供的资料"}
        raw = example_blueprint()
        page = blueprint.pages_of(raw)[1]
        page.update(layout="table", title="两种统计口径需要分开核对",
                    table={"columns": TABLE_COLUMNS, "rows": TABLE_ROWS})
        deck = universal.validated(raw, job)
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "trial.txt"
            source.write_text(TABLE_NET + TABLE_GROSS, encoding="utf-8")
            plan = research_plan.handoff(job, {}, {"blueprint": deck}, materials={"inputs/trial.txt": source})
        self.assertEqual(plan["pages"][1]["refs"], ["M001", "M002"])
        self.assertEqual(plan["content"][1]["measures"], [("2025年", "净增", "家", "18"), ("2025年", "新增", "家", "24")])
        previous = {**job, "researchPlan": plan}
        target = blueprint.pages_of(deck)[1]
        target["table"]["rows"][0][3] = "99"
        with self.assertRaisesRegex(ValueError, "第 2 页.*净增99家.*资料"):
            research_plan.handoff(previous, {}, {"blueprint": deck})
        target["table"]["rows"][0][3] = "18"
        target["title"] = "两份源材料称净增网点99家"
        with self.assertRaisesRegex(ValueError, "第 2 页.*净增99家.*资料"):
            research_plan.handoff(previous, {}, {"blueprint": deck})
        self.assertEqual(list(authoring_content.table_measures(
            ["期间", "指标", "数值（家）"], [["2025", "新增与净增", "18"]])), [])
        self.assertEqual(list(authoring_content.table_measures(
            ["指标", "2024年（万元）", "2025年（万元）"], [["收入", "100", "120"]])),
            ["2024年收入100万元", "2025年收入120万元"])

    def test_web_pages_use_only_actual_citations_and_reject_swapped_sources(self):
        plan = source_plan()
        job = {**self.job, "researchPlan": plan, "prompt": "请自动联网查证"}
        rows = blueprint.pages_of(raw := draft())
        rows[0]["blocks"][0]["evidence"] = [{"id": "F001", "role": "primary"}]
        rows[1]["blocks"][0]["evidence"] = [{"id": "F002", "role": "primary"}]
        rows[2]["blocks"][0]["evidence"] = [{"id": ref, "role": "context"} for ref in ("F001", "F002")]
        gate = {**job, "research": {"schema": topic_research.SCHEMA, "facts": [
            {"fact_id": key, "claim": item["claim"]} for key, item in plan["evidence"].items()]}}
        deck = universal.validated(raw, gate)
        result = research_plan.handoff(job, {}, {"blueprint": deck})
        self.assertEqual([row["refs"] for row in result["pages"]], [["F001"], ["F002"], ["F001", "F002"]])
        rows = blueprint.pages_of(deck)
        rows[0]["blocks"][0]["evidence"][0]["id"] = "F002"
        rows[1]["blocks"][0]["evidence"][0]["id"] = "F001"
        with self.assertRaisesRegex(ValueError, "第 1 页.*已核实来源"):
            research_plan.handoff(job, {}, {"blueprint": deck})
        with self.assertRaises(ValueError):
            research_plan.handoff(job, {}, {"blueprint": universal.validated(draft(), self.job)})

    def test_explicit_public_prompt_places_tool_instruction_first_and_reuses_retained_sources(self):
        job = {**self.job, "prompt": "请自动联网调研试点", "goal": "核对年度试点"}
        task = prompts._universal_planning_task(job, "{}", "", research_plan.instruction(job))
        self.assertLess(task.index("第一步实际调用 web_search"), task.index("最终只返回"))
        self.assertEqual(research_plan.opening_instruction({**job, "prompt": "说明试点安排"}), "")
        self.assertEqual(research_plan.opening_instruction({**job, "researchBoundary": "closed"}), "")
        self.assertIn("先复用已核实", research_plan.opening_instruction({**job, "researchPlan": source_plan()}))
        row = {"q": "Q1", "query": "test", "angle": "primary", "url": "https://example.org/report"}
        plan = {**source_plan(), "evidence": {}, "candidates": [row]}
        self.assertIn("读取已有的合法候选", research_plan.opening_instruction({**job, "researchPlan": plan}))
        plan["reads"] = [{"q": "Q1", "url": row["url"], "requested": row["url"], "body": NET}]
        self.assertIn("先用已读原文", research_plan.opening_instruction({**job, "researchPlan": plan}))

    def test_verified_shorthand_gets_role_and_unknown_id_is_rejected(self):
        raw = draft()
        first, second, third = blueprint.pages_of(raw)
        first["blocks"][0]["evidence"] = "F001"
        second["blocks"][0]["evidence"] = [{"id": "F001"}, {"id": "F002"}]
        third["blocks"][0]["evidence"] = {"id": "F002"}
        facts = [{"fact_id": "F001", "claim": NET}, {"fact_id": "F002", "claim": GROSS}]
        result = blueprint.pages_of(blueprint.deck_blueprint(raw, facts=facts, reject_unknown_evidence=True))
        self.assertEqual(result[0]["blocks"][0]["evidence"], [{"id": "F001", "role": "primary"}])
        self.assertEqual(result[1]["blocks"][0]["evidence"], [{"id": "F001", "role": "context"},
                                                            {"id": "F002", "role": "primary"}])
        self.assertEqual(result[2]["blocks"][0]["evidence"], [{"id": "F002", "role": "context"}])
        third["blocks"][0]["evidence"] = "F999"
        with self.assertRaisesRegex(blueprint.InvalidReferences, "未登记事实 F999"):
            blueprint.deck_blueprint(raw, facts=facts, reject_unknown_evidence=True)
        with self.assertRaises(ValueError):
            blueprint.deck_blueprint(raw, facts=facts)

    def test_real_reference_alias_correction_lists_every_unknown_fact(self):
        raw = draft()
        first, second, third = blueprint.pages_of(raw)
        facts = [{"fact_id": f"F{i:03}", "claim": claim} for i, claim in enumerate((NET, GROSS, "另一份确认原文"), 1)]
        first["blocks"][0]["evidence"] = [{"ref": "F003", "role": "primary"}]
        second["blocks"][0]["evidence"] = [{"ref": "F001", "role": "primary"},
                                            {"ref": "F002", "role": "context"}, {"ref": "F004", "role": "context"}]
        second["blocks"][1]["evidence"] = [{"ref": "F005", "role": "context"}]
        third["blocks"][0]["evidence"] = [{"ref": "F006", "role": "context"}]
        gate = {**self.job, "research": {"schema": topic_research.SCHEMA, "facts": facts}}
        with self.assertRaises(blueprint.InvalidReferences) as failure:
            universal.validated(raw, gate)
        issues = universal.repair_scope(raw, failure.exception, gate)
        self.assertEqual([issue.page for issue in issues], [2, 3])
        prompt = universal.page_repair_task(raw, issues, gate)
        for part in ("第 2、3 页", "模块 1引用了未登记事实 F004", "模块 2引用了未登记事实 F005",
                     "未登记事实 F006", "合法事实编号：F001、F002、F003"):
            self.assertIn(part, prompt)
        second["blocks"][0]["evidence"] = [{"ref": "F001", "role": "primary"}, {"ref": "F002", "role": "context"}]
        second["blocks"][1].pop("evidence")
        third["blocks"][0]["evidence"] = [{"id": "F002", "ref": "F002", "role": "context"}]
        deck = universal.validated(raw, gate)
        self.assertEqual(blueprint.pages_of(deck)[0]["blocks"][0]["evidence"], [{"id": "F003", "role": "primary"}])
        third["blocks"][0]["evidence"][0]["id"] = "F001"
        with self.assertRaisesRegex(blueprint.InvalidReferences, "第 3 页.*冲突"):
            universal.validated(raw, gate)
        with self.assertRaises(ValueError):
            blueprint.deck_blueprint(raw, facts=facts)

    def test_failure_message_reports_page_and_type_without_revealing_source_content(self):
        raw = "第 2 页的净增99家与资料不符。F123 中的私人原文是 18 家。"
        message = research_plan.plan_error_message(raw, verified=True)
        self.assertIn("第 2 页的数值或口径", message)
        self.assertIn("可在本对话重试", message)
        for private in ("99家", "F123", "私人原文", "18 家"):
            self.assertNotIn(private, message)


class ConfirmedContentPackageTest(P0Harness):
    def test_native_table_export_ignores_the_saved_confirmed_cell_value(self):
        title = "两种统计口径需要分开核对"
        output = self.create_deck("native-table", title)
        path = self.s.ROOT / output
        approved = [{"title": title, "visible": [("家", "18"), ("家", "24")], "notes": [],
                     "measures": [("2025年", "净增", "家", "18"), ("2025年", "新增", "家", "24")]}]

        def with_table(xml):
            slide = ET.fromstring(xml)
            p = "{" + delivery.PRESENTATION_NS[0] + "}"
            a = "{" + delivery.DRAWING_NS[0] + "}"
            tree = slide.find(f"{p}cSld/{p}spTree")
            frame = ET.SubElement(tree, p + "graphicFrame")
            graphic = ET.SubElement(frame, a + "graphic")
            data = ET.SubElement(graphic, a + "graphicData")
            table = ET.SubElement(data, a + "tbl")
            for values in [TABLE_COLUMNS, *TABLE_ROWS]:
                row = ET.SubElement(table, a + "tr")
                for value in values:
                    cell = ET.SubElement(row, a + "tc")
                    body = ET.SubElement(cell, a + "txBody")
                    paragraph = ET.SubElement(body, a + "p")
                    run = ET.SubElement(paragraph, a + "r")
                    ET.SubElement(run, a + "t").text = value
            return ET.tostring(slide)

        self.mutate_artifact(path, "ppt/slides/slide1.xml", with_table)
        self.mutate_artifact(path, "ppt/slides/slide1.xml", lambda xml: xml.replace(b">18<", b">99<"))
        result = delivery.presentation(self.s.ROOT, "native-table", output, self.s.PROJECTS, confirmed_content=approved)
        self.assertEqual(result["pptx"], output)
        self.assertEqual(len(result["slides"]), 1)


class TakeawaysBrowserTest(P0Harness):
    def test_automatic_sources_show_used_pages_after_refresh(self):
        from playwright.sync_api import expect, sync_playwright

        def engine(job, emit, cancel):
            common = {"sessionId": "session-fixture", "state": "done", "approvalReady": True}
            if job["agentPhase"] == "goal":
                goal = {"decision": "是否扩大试点", "hypothesis": "结果仅覆盖一期"}
                emit({**common, "message": "确认试点目标", "researchGoal": goal, "proposal": {"kind": "goal", **goal}})
            else:
                evidence = {"M001": {"q": "Q1", "source": "conversation", "excerpt": NET, "claim": NET},
                            "M002": {"q": "Q2", "source": "conversation", "excerpt": GROSS, "claim": GROSS}}
                questions = {key: {"question": f"试点原文 {key}", "impact": "对照统计口径", "critical": False,
                                   "sources": 1} for key in ("Q1", "Q2")}
                plan = {"turn": job["id"], "route": "direct", "questions": questions, "evidence": evidence,
                        "pages": [{"page": 1, "title": "比较试点统计范围", "questions": list(questions),
                                   "refs": list(evidence), "notes": ""}]}
                emit({**common, "message": "比较试点统计范围", "researchPlan": plan})

        with sync_playwright() as playwright, patch.object(self.s.engine, "run", engine), patch.dict(
                os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "2"}):
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            code, goal = self.req("/api/agent-turns", "POST", {"action": "message", "text": "只用提供的资料",
                                                            "settings": {"mode": "dialog"}})
            self.assertEqual(code, 201)
            self.wait(goal["id"])
            code, design = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
            self.assertEqual(code, 201)
            result = self.wait(design["id"])
            self.assertEqual(result["researchProgress"]["usedPages"], 1)
            self.assertNotIn(NET, str(result))
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 390, "height": 800})
                page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                shortcut = page.locator("#continue-creation")
                expect(shortcut).to_have_attribute("data-conversation-id", goal["id"])
                shortcut.click(timeout=5000)
                panel = page.locator("#creation-research")
                expect(panel).to_contain_text("引用资料 · 2 条原文 · 已用于 1 页")
                expect(panel).not_to_contain_text("已分析")
                page.reload()
                panel.locator("summary").first.click()
                expect(panel).to_contain_text("已将引用资料关联到 1 页")
                expect(panel).to_contain_text("已引用")
            finally:
                browser.close()
