"""Replay a saved pre-fix confirmation through retry and PPTX notes readback."""

import io
import os
from urllib.parse import quote
from zipfile import ZipFile
from unittest.mock import patch

from _p0_harness import P0Harness
from design_system import blueprint, story
from engine_core import universal
from sources import authoring_content
from test_blueprint import example_blueprint


class ConfirmedNotesHTTPTest(P0Harness):
    def test_old_failed_confirmation_retries_and_downloads_changed_notes(self):
        raw = example_blueprint()
        page = blueprint.pages_of(raw)[0]
        page["title"] = "另付0.30元会改变旧试算的成本排序"
        page["notes"] = "这张表只比较单次包装成本，先核对是否另付0.30元的额外支出。"
        page["blocks"][0]["body"] = "单箱固定投入38.5875元分摊到实际使用次数，再按当前口径核实回收费用。"
        defined = {"decision": "是否调整试算", "hypothesis": "实际使用次数可能改变成本排序"}
        engine = self.s.engine
        production = []
        real_finish = self.s.production.finish
        notes_part = "ppt/notesSlides/notesSlide1.xml"

        def export_with_changed_notes(*args, **kwargs):
            output = real_finish(*args, **kwargs)

            def change(data):
                self.assertIn(b"38.5875", data)
                return data.replace(b"38.5875", b"99.5875")

            self.mutate_artifact(output, notes_part, change)
            return output

        def run(job, emit, cancel):
            base = {"state": "done", "sessionId": "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", "approvalReady": True}
            if job["agentPhase"] == "goal":
                emit({**base, "message": "确认试算目标", "researchGoal": defined, "proposal": {"kind": "goal", **defined}})
            elif job["agentPhase"] == "design":
                deck = universal.validated(raw, job)
                proposal = {"kind": "design", "blueprint": deck}
                plan = authoring_content.handoff(job, {}, proposal, {})
                emit({**base, "message": "确认逐页试算", "researchPlan": plan, "proposal": proposal})
            else:
                production.append(job["id"])
                if len(production) == 1:
                    emit({"state": "failed", "stage": "导出失败", "error": {"code": "no_artifact", "message": "旧核对误拒讲稿"}})
                else:
                    self.real_engine_run(job, emit, cancel)

        def turn(action, **body):
            status, job = self.req("/api/agent-turns", "POST", {"action": action, **body})
            self.assertEqual(status, 201, job)
            return self.wait(job["id"], timeout=25)

        with (patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "2"}), patch.object(engine, "run", run),
              patch.object(engine, "JOBS_DIR", self.s.JOBS), patch.object(engine, "TEMPLATES", self.s.TEMPLATES),
              patch.object(self.s.production, "finish", side_effect=export_with_changed_notes)):
            goal = turn("message", text="做内部试算样板，不联网。", settings={"mode": "dialog", "pages": 3,
                "options": {"imageUsage": ["none"], "animations": "none", "speakerNotes": True, "visualReview": False}})
            proposal = turn("confirm", previous=goal["id"])
            old = turn("confirm", previous=proposal["id"])
            self.assertEqual(old["state"], "failed")
            saved = self.s.JOBS_STATE[old["id"]]
            self.assertEqual(saved["researchPlan"]["content"][0]["notes"], [("元", "0.3")])
            self.assertEqual(old["error"]["code"], "no_artifact")
            result = turn("retry", previous=old["id"])
        self.assertEqual(result["conversation"], goal["id"])
        self.assertIn("download", result["actions"], result)
        self.assertEqual(len(production), 2)
        status, downloaded = self.req("/api/file?path=" + quote(result["artifacts"]["pptx"]))
        self.assertEqual(status, 200)
        with ZipFile(io.BytesIO(downloaded)) as archive:
            self.assertIn(b"99.5875", archive.read(notes_part))

    def test_note_contract_uses_renderer_for_spoken_reading_and_auto(self):
        deck = blueprint.deck_blueprint(example_blueprint())
        first = blueprint.pages_of(deck)[0]
        first["title"] = "试点台账在本季新增24家"
        first["notes"] = "说明按当前口径读取台账，内部报告中记载了 **18** 家同一统计范围的试点。"
        for mode in (None, "reading", "spoken"):
            with self.subTest(mode=mode):
                rendered = story.note_text(first, mode)
                self.assertTrue(rendered.startswith(first["title"]))
                self.assertIn(first["notes"], rendered)
                if mode == "spoken":
                    self.assertNotIn(first["lead"], rendered)
                else:
                    self.assertIn(first["lead"], rendered)
                self.assertEqual(universal._note(first, mode), rendered)
