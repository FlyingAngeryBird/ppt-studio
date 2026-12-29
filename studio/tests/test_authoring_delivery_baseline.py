"""Publish native files with title, number, chart and workbook variants."""

import io
import os
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile

from _p0_harness import P0Harness
from design_system import blueprint
from engine_core import universal
from sources import authoring_content
from test_blueprint import example_blueprint


class AuthoringDeliveryBaselineTest(P0Harness):
    def fixture(self):
        raw = example_blueprint()
        first, second, third = blueprint.pages_of(raw)
        first.update(title="2024 年经营回顾支持继续试点", lead="复核后成本降幅30%，可连续使用50次以上。")
        first["blocks"][0]["body"] = "试点台账净增18家，其中周转循环28次才进入下一个对照区间。"
        first["blocks"][1]["body"] = "复核再次确认净增18家，单日能力是2000+副/日。"
        first["blocks"][2]["body"] = "毛收益 = 服务收入 - 清洗费用，再另行核对各项固定投入。"
        second.update(layout="chart", chart={"type": "column", "categories": ["上期", "本期"],
                      "series": [{"name": "片区占比（%）", "values": [14.6, 15.8]}]})
        second["blocks"][0]["body"] = "通过独立汇总得到1750.8亿件业务量，保持同一统计边界。"
        second["blocks"].append({"heading": "相同片区", "body": "采样沿用原片区和比较日期，遇到缺失记录时排除对应观察点。",
                                 "anchor": "观测清单"})
        third.update(layout="metrics", metrics=[{"label": "业务总量", "value": "1750.8亿件"},
                     {"label": "观察地区", "value": "东区"}, {"label": "业务周期", "value": "全年"}])
        return raw

    def export(self):
        raw = self.fixture()
        engine = self.s.engine
        session = "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

        def run(job, emit, cancel):
            base = {"state": "done", "sessionId": session, "approvalReady": True}
            if job["agentPhase"] == "goal":
                goal = {"decision": "复核同一统计范围", "hypothesis": "历史数据可对照"}
                emit({**base, "message": "确认复核目标", "researchGoal": goal, "proposal": {"kind": "goal", **goal}})
            elif job["agentPhase"] == "design":
                proposal = {"kind": "design", "blueprint": universal.validated(raw, job)}
                plan = authoring_content.handoff(job, {}, proposal, {})
                emit({**base, "message": "确认逐页方案", "researchPlan": plan, "proposal": proposal})
            else:
                self.real_engine_run(job, emit, cancel)

        def turn(action, **payload):
            status, started = self.req("/api/agent-turns", "POST", {"action": action, **payload})
            self.assertEqual(status, 201, started)
            return self.wait(started["id"], timeout=35)

        with (patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "2"}), patch.object(engine, "run", run),
              patch.object(engine, "JOBS_DIR", self.s.JOBS), patch.object(engine, "TEMPLATES", self.s.TEMPLATES)):
            goal = turn("message", text="制作合成的闭卷数字复核样板。", settings={"mode": "dialog", "pages": 3,
                        "options": {"imageUsage": ["none"], "animations": "none", "speakerNotes": True, "visualReview": False}})
            plan = turn("confirm", previous=goal["id"])
            result = turn("confirm", previous=plan["id"])
        self.assertIn("download", result["actions"], result)
        stored = self.s.JOBS_STATE[result["id"]]
        return stored, result["artifacts"]["pptx"]

    def changed(self, original, part, transform):
        generated = io.BytesIO()
        with ZipFile(io.BytesIO(original)) as base, ZipFile(generated, mode="w") as altered:
            self.assertIn(part, base.namelist())
            for name in base.namelist():
                previous = base.read(name)
                after = transform(previous) if name == part else previous
                if name == part:
                    self.assertNotEqual(after, previous)
                altered.writestr(name, after)
        return generated

    def replace(self, old, new, occurrences=1):
        def change(data):
            slide = ElementTree.fromstring(data)
            runs = [node for node in slide.findall(".//{*}t") if node.text and old in node.text]
            self.assertEqual(sum(node.text.count(old) for node in runs), occurrences)
            for node in runs:
                node.text = node.text.replace(old, new)
            return ElementTree.tostring(slide)
        return change

    def test_publish_accepts_a_native_file_with_content_changes(self):
        job, output = self.export()
        path = self.s.ROOT / output
        original = path.read_bytes()

        def verify(blob):
            path.write_bytes(blob.getvalue())
            record = self.s._commit_for(job, {"artifacts": {"pptx": output}})
            self.assertEqual(record["pptx"], output)
            self.assertEqual(len(record["slides"]), 3)
            self.assertEqual(record["hashes"][0], self.s.delivery.digest(path))

        verify(io.BytesIO(original))
        slide1, slide2, slide3 = (f"ppt/slides/slide{i}.xml" for i in range(1, 4))
        for part, old, new, count in (
            (slide1, "30%", "30.0%", 1),
            (slide1, "30%", "30 %", 1),
            (slide1, "2024", "2014", 1),
            (slide1, "30%", "80%", 1),
            (slide1, "净增18家", "净增99家", 2),
            (slide1, "50次以上", "5次以上", 1),
            (slide1, "2000", "200", 1),
            (slide1, "循环28次", "循环82次", 1),
            (slide1, "- 清洗费用", "+ 清洗费用", 1),
            (slide2, "1750.8亿件", "2750.8亿件", 1),
            (slide3, "1750.8亿件", "2750.8亿件", 1),
        ):
            with self.subTest(part=part, old=old, new=new):
                verify(self.changed(original, part, self.replace(old, new, count)))

        def cache_only(data):
            chart = ElementTree.fromstring(data)
            points = chart.findall(".//{*}numCache/{*}pt/{*}v")
            self.assertEqual([float(point.text) for point in points], [14.6, 15.8])
            points[0].text = "84.6"
            return ElementTree.tostring(chart)

        def sheet_only(data):
            def cell_only(xml):
                sheet = ElementTree.fromstring(xml)
                cell = sheet.find(".//{*}c[@r='B2']/{*}v")
                self.assertIsNotNone(cell)
                self.assertEqual(float(cell.text), 14.6)
                cell.text = "84.6"
                return ElementTree.tostring(sheet)

            return self.changed(data, "xl/worksheets/sheet1.xml", cell_only).getvalue()

        with ZipFile(io.BytesIO(original)) as base:
            chart = next(name for name in base.namelist() if name.startswith("ppt/charts/chart") and name.endswith(".xml"))
            workbook = next(name for name in base.namelist() if name.endswith(".xlsx"))
            changed = self.changed(original, chart, cache_only)
            with ZipFile(changed) as altered:
                self.assertEqual(altered.read(workbook), base.read(workbook))
            with self.subTest(part=chart, change="chart cache"):
                verify(changed)
            changed = self.changed(original, workbook, sheet_only)
            with ZipFile(changed) as altered:
                self.assertEqual(altered.read(chart), base.read(chart))
            with self.subTest(part=workbook, change="worksheet cell"):
                verify(changed)
