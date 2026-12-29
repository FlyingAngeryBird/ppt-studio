"""Conversation attachments follow the live turn contract through publication and reload."""

import importlib.util
import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from _p0_harness import P0Harness


class ConversationMaterialsTest(P0Harness):
    def turn(self, action="message", **fields):
        status, job = self.req("/api/agent-turns", "POST", {"action": action, **fields})
        self.assertEqual(status, 201, job)
        return self.wait(job["id"])

    def test_replace_restarts_aim_and_export_reads_only_updated_inputs(self):
        original = self.upload("wrong.txt", b"OBSOLETE_SOURCE_ONLY")
        replacement = self.upload("current.txt", b"CURRENT_SOURCE_ONLY")
        template = self.register_kind("brands", "sample", "brand")
        goal = self.turn(text="旧材料的独立指令", settings={"mode": "doc", "sources": [original], "ratio": "ppt169",
                                                             "templates": [template], "pages": 2,
                                                             "options": {"imageUsage": ["none"], "animations": "none"}})
        old_plan = self.turn("confirm", previous=goal["id"])
        payload = {"action": "message", "previous": old_plan["id"],
                   "settings": {"sources": [original], "pages": 5},
                   "materials": {"id": "replace-once", "edits": [{"from": original, "to": replacement}]}}
        status, update = self.req("/api/agent-turns", "POST", payload)
        self.assertEqual(status, 201, update)
        same = self.req("/api/agent-turns", "POST", payload)[1]
        self.assertEqual(same["id"], update["id"])
        conflict, error = self.req("/api/agent-turns", "POST", {**payload, "materials": {**payload["materials"], "id": "another"}})
        self.assertEqual((conflict, error["error"]["code"]), (409, "conversation_advanced"))
        self.assertEqual(update["agentPhase"], "goal")
        self.assertEqual(update["sources"], [replacement])
        self.assertEqual(update["templates"], [template])
        self.assertEqual((update["ratio"], update["targetPages"]), ("ppt169", 2))
        self.assertEqual(update["options"], old_plan["options"])
        self.assertEqual(self.s.JOBS_STATE[update["id"]]["context"], [])

        self.wait(update["id"])
        design = self.turn("confirm", previous=update["id"])
        output = self.turn("confirm", previous=design["id"])
        self.assertIn("download", output["actions"])
        with ZipFile(self.s.ROOT / output["artifacts"]["pptx"]) as pptx:
            payload = pptx.read("ppt/slides/slide1.xml")
            self.assertIn(b"CURRENT_SOURCE_ONLY", payload)
            self.assertNotIn(b"OBSOLETE_SOURCE_ONLY", payload)
        for job in (design, output):
            raw = self.s.JOBS_STATE[job["id"]]
            self.assertTrue(all(turn["jobId"] not in {old_plan["id"], goal["id"]} for turn in raw["context"]))
            self.assertTrue(all("materialChanges" not in turn for turn in raw["context"]))
        _, saved = self.req(f"/api/conversations/{goal['id']}")
        self.assertEqual(saved["settings"]["sourceNames"], {replacement: "current.txt"})
        change = next(turn["materialChanges"] for turn in saved["turns"] if "materialChanges" in turn)
        self.assertEqual(change["entries"], [{"action": "replace", "previousName": "wrong.txt", "name": "current.txt"}])
        self.assertEqual(self.s.JOBS_STATE[goal["id"]]["sources"], [original])

    def test_append_replans_and_new_material_draft_preserves_existing_delivery(self):
        first = self.upload("brief.txt")
        added = self.upload("appendix.txt")
        goal = self.turn(text="同一主题", settings={"sources": [first]})
        design = self.turn("confirm", previous=goal["id"])
        output = self.turn("confirm", previous=design["id"])
        update = self.turn(previous=output["id"], materials={"id": "append", "edits": [{"from": None, "to": added}]})
        self.assertEqual(update["sources"], [first, added])
        self.assertEqual(update["agentPhase"], "design")
        self.assertEqual(update["goal"], design["goal"])
        self.assertIsNone(update["approved"])
        self.assertIsNone(update.get("delivery"))
        self.assertEqual(self.req(f"/api/conversations/{goal['id']}")[1]["output"]["id"], output["id"])
        self.assertTrue((self.s.ROOT / output["artifacts"]["pptx"]).is_file())

        missing = {"id": "missing", "edits": [{"from": first, "to": "inputs/invalid-not-registered.txt"}]}
        self.assertEqual(self.req("/api/agent-turns", "POST", {"action": "message", "previous": update["id"], "materials": missing})[0], 400)
        remove = self.turn(previous=update["id"], materials={"id": "remove", "edits": [{"from": first, "to": None}]})
        self.assertEqual((remove["sources"], remove["agentPhase"]), ([added], "goal"))


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class ConversationMaterialsBrowserTest(P0Harness):
    def goal(self):
        status, job = self.req("/api/agent-turns", "POST", {"action": "message", "text": "复盘仓储流程",
                                 "settings": {"sources": [self.upload("传错的材料.txt")]}})
        self.assertEqual(status, 201, job)
        return self.wait(job["id"])

    def open_thread(self, page, goal):
        page.goto(f"http://127.0.0.1:{self.http.server_port}/")
        page.locator(f'.recent-turn[data-conversation-id="{goal["id"]}"]').click()

    def test_upload_failure_replacement_and_reload_at_mobile_width(self):
        from playwright.sync_api import expect, sync_playwright

        goal = self.goal()
        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            self.open_thread(page, goal)
            materials = page.locator("#creation-materials")
            expect(materials).to_contain_text("传错的材料.txt")

            with page.expect_file_chooser() as chooser:
                materials.get_by_role("button", name="替换 传错的材料.txt").click()
            chooser.value.set_files({"name": "上传失败.unsupported", "mimeType": "text/plain", "buffer": b"fixture"})
            expect(page.locator("#creation-material-retry")).to_be_visible()
            expect(materials).to_contain_text("传错的材料.txt")

            with page.expect_file_chooser() as chooser:
                materials.get_by_role("button", name="替换 传错的材料.txt").click()
            chooser.value.set_files({"name": "正确的仓储材料.txt", "mimeType": "text/plain", "buffer": b"Updated source"})
            expect(materials).to_contain_text("待替换")
            expect(page.locator("#creation-start")).to_be_hidden()
            page.reload()
            expect(materials).to_contain_text("待替换")
            if output := os.getenv("STUDIO_MATERIALS_SCREENSHOTS"):
                page.screenshot(path=str(Path(output) / "conversation-materials-desktop.png"))
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_function("document.querySelector('#sidebar').getBoundingClientRect().right <= 1")
            expect(page.locator("#creation-material-add")).to_be_visible()
            expect(page.locator("#creation-send")).to_have_text("替换并继续")
            self.assertTrue(page.locator("#creation-composer").evaluate("node => node.scrollWidth <= node.clientWidth"))
            if output := os.getenv("STUDIO_MATERIALS_SCREENSHOTS"):
                page.screenshot(path=str(Path(output) / "conversation-materials-mobile.png"))
            page.locator("#creation-send").click()
            expect(page.locator("#creation-turns")).to_contain_text("传错的材料.txt 已替换为 正确的仓储材料.txt")
            expect(materials).to_contain_text("正确的仓储材料.txt")
            expect(materials).not_to_contain_text("待替换")
            page.reload()
            expect(materials).not_to_contain_text("传错的材料.txt")
            expect(materials).to_contain_text("正确的仓储材料.txt")
            transfer = page.evaluate_handle("""() => {
              const data = new DataTransfer();
              data.items.add(new File(['Supplement'], '补充.txt', {type: 'text/plain'}));
              return data;
            }""")
            page.locator("#creation-composer").dispatch_event("drop", {"dataTransfer": transfer})
            expect(materials).to_contain_text("待添加")
            page.locator("#creation-send").click()
            expect(page.locator("#creation-turns")).to_contain_text("已添加 补充.txt")
            materials.get_by_role("button", name="移除 补充.txt").click()
            expect(materials).to_contain_text("待移除")
            page.locator("#creation-send").click()
            expect(page.locator("#creation-turns")).to_contain_text("已移除 补充.txt")
            expect(materials).not_to_contain_text("补充.txt")
            self.assertEqual(errors, [])

    def test_waiting_and_stopping_during_production_apply_the_staged_files_once(self):
        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            for stop in (False, True):
                with self.subTest(stop=stop):
                    release = threading.Event()

                    def engine(job, emit, cancel):
                        if job.get("agentPhase") == "produce":
                            for _ in range(200):
                                if cancel.is_set() or release.wait(.05):
                                    break
                        self.run_engine(job, emit, cancel)

                    with patch.object(self.s.engine, "run", side_effect=engine):
                        page = browser.new_page()
                        errors = []
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        try:
                            goal = self.goal()
                            _, plan = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
                            self.wait(plan["id"])
                            _, production = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": plan["id"]})
                            self.open_thread(page, goal)
                            materials = page.locator("#creation-materials")
                            with page.expect_file_chooser() as chooser:
                                materials.get_by_role("button", name="替换 传错的材料.txt").click()
                            chooser.value.set_files({"name": "下一轮资料.txt", "mimeType": "text/plain", "buffer": b"New"})
                            try:
                                expect(materials).to_contain_text("待替换")
                            except AssertionError as error:
                                self.fail(f"{error}\n{errors}\n{page.locator('#creation-material-status').text_content()}")
                            if stop:
                                page.get_by_role("button", name="停止制作并继续").click()
                            else:
                                page.get_by_role("button", name="本轮结束后继续").click()
                                expect(page.locator("#creation-material-status")).to_contain_text("本轮结束后")
                                self.assertEqual(self.req(f"/api/jobs/{production['id']}")[1]["sources"], goal["sources"])
                                release.set()
                            expect(page.locator(".material-history")).to_have_count(1)
                            expect(materials).not_to_contain_text("待替换")
                            job = self.wait(production["id"])
                            self.assertEqual(job["state"], "cancelled" if stop else "done")
                            _, saved = self.req(f"/api/conversations/{goal['id']}")
                            self.assertEqual(list(saved["settings"]["sourceNames"].values()), ["下一轮资料.txt"])
                            self.assertEqual(saved["output"] is not None, not stop)
                        finally:
                            release.set()
                            page.close()
