"""Browser E2E checks for creation guidance, starter style hints and 4-slot template assembly."""

import importlib.util
import json
from pathlib import Path
import re
import unittest

from _p0_harness import P0Harness


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class CreateGuidanceBrowserTest(P0Harness):
    def _register_catalog_fixture(self):
        # Register one layout (3:4), one style matching the starter, and one brand.
        layout_dir = self.s.TEMPLATES / "layouts" / "xiaohongshu_post"
        (layout_dir / "templates").mkdir(parents=True, exist_ok=True)
        (layout_dir / "templates/design_spec.md").write_text(
            "---\nkind: layout\nlayout_id: xiaohongshu_post\ncanvas_format: xiaohongshu\n---\n# 小红书图文\n",
            encoding="utf-8",
        )
        (layout_dir / "templates/01_cover.svg").write_text(
            "<svg xmlns='http://www.w3.org/2000/svg' width='900' height='1200'/>",
            encoding="utf-8",
        )
        (layout_dir.parent / "layouts_index.json").write_text(
            json.dumps({"xiaohongshu_post": {"summary": "3:4 竖版页型", "canvas_format": "xiaohongshu", "page_count": 1}}),
            encoding="utf-8",
        )

        style_dir = self.s.TEMPLATES / "styles" / "consulting-decision"
        (style_dir / "templates").mkdir(parents=True, exist_ok=True)
        (style_dir / "templates/design_spec.md").write_text(
            "---\nkind: style\nstyle_id: consulting-decision\n---\n# 方案决策汇报\n",
            encoding="utf-8",
        )
        (style_dir.parent / "styles_index.json").write_text(
            json.dumps({"consulting-decision": {"summary": "结论先行、备选方案对比"}}),
            encoding="utf-8",
        )

        brand_dir = self.s.TEMPLATES / "brands" / "mckinsey"
        (brand_dir / "templates").mkdir(parents=True, exist_ok=True)
        (brand_dir / "templates/design_spec.md").write_text(
            "---\nkind: brand\nbrand_id: mckinsey\nprimary_color: \"#051C2C\"\n---\n# 麦肯锡\n",
            encoding="utf-8",
        )
        (brand_dir.parent / "brands_index.json").write_text(
            json.dumps({"mckinsey": {"summary": "深海军蓝主色", "primary_color": "#051C2C"}}),
            encoding="utf-8",
        )

    def test_creation_guidance_starter_and_four_slot_combo(self):
        from playwright.sync_api import expect, sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")

            self._register_catalog_fixture()
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 860})
                console_errors, page_errors = [], []
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda error: page_errors.append(str(error)))

                base_url = f"http://127.0.0.1:{self.http.server_port}/"
                page.goto(base_url, wait_until="networkidle")

                # 1. First-visit banner + guide dialog + dismiss persistence.
                banner = page.locator("#home-guide-banner")
                expect(banner).to_be_visible()
                page.locator("#home-guide-more").click()
                expect(page.locator("#create-guide-dialog")).to_be_visible()
                page.locator("#create-guide-done").click()
                expect(page.locator("#create-guide-dialog")).to_be_hidden()

                page.locator("#home-guide-dismiss").click()
                expect(banner).to_be_hidden()
                page.reload(wait_until="networkidle")
                expect(banner).to_be_hidden()
                # Header guide button still opens guide dialog anytime.
                page.locator("#open-create-guide").click()
                expect(page.locator("#create-guide-dialog")).to_be_visible()
                page.locator("#create-guide-close").click()

                # 2. Everyday office starter + one-click style recommendation.
                starter = page.locator(".starter-chip", has_text="项目方案汇报")
                expect(starter).to_be_visible()
                starter.click()
                expect(page.locator("#prompt")).to_have_value(re.compile("项目推进方案汇报"))
                suggestion = page.locator("#starter-suggestion")
                expect(suggestion).to_be_visible()
                expect(suggestion).to_contain_text("方案决策汇报")
                suggestion.get_by_role("button", name="一键加上").click()
                expect(suggestion).to_contain_text("已搭配")

                guide = page.locator("#selection-guide")
                expect(guide).to_be_visible()
                expect(guide).to_contain_text("模板定制模式")
                expect(guide).to_contain_text("方案决策汇报")

                # 3. Template gallery 4-slot assembly bar & slot navigation.
                page.locator("#chip-templates").click()
                expect(page.locator("#view-templates")).to_be_visible()
                combo = page.locator("#template-combo")
                expect(combo).to_be_visible()
                expect(combo.locator(".combo-slot")).to_have_count(4)
                expect(combo.locator(".combo-slot").nth(0)).to_contain_text("① 内容打法")
                expect(combo.locator(".combo-slot").nth(1)).to_contain_text("② 页面版式")
                expect(page.locator("#template-filters .template-filter").nth(1)).to_have_attribute("data-kind", "style")
                expect(page.locator("#template-filters .template-filter").nth(2)).to_have_attribute("data-kind", "layout")
                expect(page.locator("#tgrid .template-group h3").nth(0)).to_have_text("内容打法")
                expect(page.locator("#tgrid .template-group h3").nth(1)).to_have_text("页面版式")
                expect(combo).to_contain_text("方案决策汇报")

                # Click empty layout slot to filter to layout category and pick 小红书图文.
                combo.locator('[data-focus-kind="layout"]').click()
                expect(page.locator('#template-filters button[data-kind="layout"]')).to_have_attribute("aria-pressed", "true")
                page.locator("#tgrid .tcard", has_text="小红书图文").click()
                expect(page.locator("#drawer")).to_be_visible()
                page.locator("#drawer-toggle-combo").click()

                # Also click empty brand slot and add 麦肯锡.
                combo.locator('[data-focus-kind="brand"]').click()
                page.locator("#tgrid .tcard", has_text="麦肯锡").click()
                page.locator("#drawer-toggle-combo").click()
                expect(combo).to_contain_text("已选模板组合（3 / 4）")

                combo.locator("#combo-go").click()
                expect(page.locator("#view-home")).to_be_visible()
                expect(guide).to_contain_text("小红书图文")
                expect(guide).to_contain_text("麦肯锡")

                # Params panel displays ratio lock explanation.
                page.locator("#chip-params").click()
                expect(page.locator("#pp-ratio")).to_be_disabled()
                expect(page.locator("#pp-ratio-lock")).to_be_visible()
                expect(page.locator("#pp-ratio-lock")).to_contain_text("小红书图文")
                expect(page.locator("#pp-authoring-lock")).to_be_visible()

                # 4. Visual style + Brand conflict warning & one-click removal.
                page.locator("#chip-style").click()
                expect(page.locator("#style-dialog")).to_be_visible()
                page.locator('#style-grid .scard:not([data-style-id="auto"])').first.click()
                warn = page.locator("#selection-guide .selection-guide-warn")
                expect(warn).to_be_visible()
                expect(warn).to_contain_text("麦肯锡")
                warn.get_by_role("button", name="移除视觉风格").click()
                expect(warn).to_be_hidden()

                self.assertEqual(console_errors, [])
                self.assertEqual(page_errors, [])
            finally:
                browser.close()
