"""Open the extracted template from its finished task, through the real UI."""

import importlib.util
from pathlib import Path
import unittest

from _p0_harness import P0Harness


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class TaskTemplateBrowserTest(P0Harness):
    def test_completed_extraction_opens_its_template_drawer(self):
        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")

            self.register("other_layout")
            source = self.upload("参考材料.pptx")
            job = self.wait(self.task("提取任务回归", mode="extract", sources=[source]))
            self.assertEqual(job["state"], "done")
            self.assertIn("open_templates", job["actions"])
            path = job["artifacts"]["templates"][0]
            templates = self.req("/api/templates")[1]["items"]
            self.assertEqual(len(templates), 2)
            expected = next(template for template in templates if template["path"] == path)

            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                console_errors, page_errors = [], []
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda error: page_errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{self.http.server_port}/", wait_until="domcontentloaded")
                page.locator('.nav-item[data-view="tasks"]').click()
                row = page.locator(f'.task-row[data-job="{job["id"]}"]')
                row.get_by_role("button", name="查看模板").click()

                expect(page.locator("#view-templates")).to_be_visible()
                expect(page.locator("#drawer")).to_be_visible(timeout=3500)
                expect(page.locator("#template-title")).to_have_text(expected["nameZh"])
                page.wait_for_load_state("networkidle")
                self.assertEqual(console_errors, [])
                self.assertEqual(page_errors, [])
            finally:
                browser.close()
