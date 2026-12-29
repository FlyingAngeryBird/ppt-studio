"""Verify model switches and the actual quick creation request without a paid call."""
import importlib.util
from pathlib import Path
import unittest

from _p0_harness import P0Harness


class ServerReasoningTest(P0Harness):
    def test_all_production_models_have_explicit_effort(self):
        for model in ("kimi", "deepseek", "deepseek-flash"):
            with self.subTest(model=model):
                self.assertEqual(self.s.engine.MODEL_SELECTIONS[model]["reasoningEffort"], "low")

    def test_legacy_options_are_ignored(self):
        for value in ("off", "low", "medium", "high", "max", None):
            opts = self.s._normalize_options({"reasoningEffort": value, "speakerNotes": True})
            self.assertNotIn("reasoningEffort", opts)
            self.assertTrue(opts["speakerNotes"])


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class ReasoningControlsTest(P0Harness):
    def test_model_switch_never_submits_effort(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                page.set_default_timeout(4000)
                page.goto(f"http://127.0.0.1:{self.http.server_port}/", wait_until="networkidle")
                page.locator('input[name="production-profile"][value="quick"]').check()
                page.locator("#chip-params").click()
                self.assertEqual(page.locator("#pp-reasoning").count(), 0)
                page.route("**/api/jobs", lambda route: route.fulfill(
                    status=400, json={"error": "offline test"}))
                for model in ("deepseek-flash", "deepseek", "kimi"):
                    page.select_option("#pp-model", model)
                    page.fill("#prompt", "制作一份项目进展汇报")
                    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/jobs")) as req:
                        page.click("#send")
                    data = req.value.post_data_json
                    self.assertEqual(data["model"], model)
                    self.assertNotIn("reasoningEffort", data["options"])
            finally:
                browser.close()
