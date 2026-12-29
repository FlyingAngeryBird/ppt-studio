"""Real draft preview, undo, mobile layout and native download without a network model."""

import os
from pathlib import Path
import unittest

from playwright.sync_api import expect, sync_playwright

import test_draft_edits


class DraftEditorBrowserTest(unittest.TestCase):
    def setUp(self):
        self.http = test_draft_edits.DraftEditHttpTest()
        self.http.setUp()
        self.addCleanup(self.http.doCleanups)

    def test_out_of_order_drawings_and_failed_page_switch(self):
        with sync_playwright() as browser_tool:
            browser = browser_tool.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844})
            url = f"http://127.0.0.1:{self.http.h.http.server_port}"
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(url + "/") else route.abort())
            page.goto(url, wait_until="domcontentloaded")
            result = page.evaluate("""async () => {
              const {mountComparison} = await import('/static/js/draft-compare.js');
              const preview = document.body.appendChild(document.createElement('section'));
              const svg = btoa('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>');
              const drawing = page => ({page, pages:[1,2,3], before:svg, after:svg});
              const pending = {};
              const data = {layoutPreview:drawing(1), loadDrawing:n => new Promise((ok,fail) => pending[n]={ok,fail})};
              mountComparison(preview, data);
              const pick = preview.querySelector('select');
              const request = n => { pick.value = String(n); return pick.onchange(); };
              const slow = request(2);
              const fast = request(3);
              pending[3].ok(drawing(3));
              await fast;
              pending[2].ok(drawing(2));
              await slow;
              const displayed = () => preview.querySelector('img').alt;
              const active = displayed();
              const failure = request(1);
              pending[1].fail(new Error('internal detail'));
              await failure;
              const status = preview.querySelector('[role=status]').textContent;
              const selection = pick.value;
              const orphan = request(1);
              preview.remove();
              pending[1].ok(drawing(1));
              await orphan;
              return [active, displayed(), selection, status, data.layoutPreview.page];
            }""")
            self.assertEqual(result[:3], ["第 3 页修改后版面", "第 3 页修改后版面", "3"])
            self.assertIn("无法切换页面", result[3])
            self.assertNotIn("internal", result[3])
            self.assertEqual(result[4], 3)
            browser.close()

    def test_sections_and_page_changes_reset_independently_and_reach_export(self):
        from xml.etree import ElementTree as ET
        from zipfile import ZipFile

        h, source = self.http.h, self.http.source
        with sync_playwright() as browser_tool:
            browser = browser_tool.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844})
            url = f"http://127.0.0.1:{h.http.server_port}"
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort())
            page.goto(url, wait_until="domcontentloaded")
            page.evaluate("async id => (await import('/static/js/conversation.js')).openConversation(id)", source["id"])
            card = page.locator("#proposal-card")
            chapter = card.locator(".blueprint-section").first
            chapter.get_by_role("button", name="编辑章节").click()
            name = chapter.get_by_role("textbox", name="第 1 页 章节名")
            question = chapter.get_by_role("textbox", name="第 1 页 章节问题")
            name.fill("同店收入复核")
            chapter.locator("summary").first.click()
            chapter.get_by_role("button", name="编辑数据与正文").click()
            cell = chapter.get_by_role("textbox", name="第 1 页 第二季度 收入（万元）")
            cell.fill("108")
            chapter.get_by_role("button", name="还原本章标题与问题").click()
            expect(cell).to_have_value("108")
            chapter.get_by_role("button", name="编辑章节").click()
            expect(name).to_have_value("输入边界")
            name.fill("季度收入与样本口径")
            question.fill("本季度收入是否按相同门店统计？")
            chapter.get_by_role("button", name="还原本页数据与正文").click()
            expect(name).to_have_value("季度收入与样本口径")
            expect(question).to_have_value("本季度收入是否按相同门店统计？")
            card.locator('[data-blueprint-theme="obsidian"]').click()
            expect(name).to_have_value("季度收入与样本口径")
            self.assertLessEqual(card.evaluate("el => el.scrollWidth-el.clientWidth"), 2)
            if dest := os.environ.get("STUDIO_EDIT_SCREENSHOTS"):
                chapter.screenshot(path=Path(dest) / "chapter.png")
            page.locator("#creation-start").click()
            expect(card.locator(".draft-changes")).to_contain_text("2 处变化")
            with page.expect_response(lambda r: r.url.endswith("/api/agent-turns") and r.status == 201) as accepted:
                card.get_by_role("button", name="按此预览制作").click()
            published, _ = h.published(accepted.value.json()["id"])
            with ZipFile(h.s.ROOT / published["artifacts"]["pptx"]) as package:
                slide = ET.fromstring(package.read("ppt/slides/slide1.xml"))
                visible = "".join(slide.itertext())
                self.assertIn("季度收入与样本口径", visible)
                self.assertIn("增长10%", visible)
            browser.close()

    def test_undo_preview_and_export(self):
        h, source = self.http.h, self.http.source
        with sync_playwright() as browser_tool:
            browser = browser_tool.chromium.launch()
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            url = f"http://127.0.0.1:{h.http.server_port}"
            page.route("**/*", lambda route: route.continue_()
                       if route.request.url.startswith(url + "/") else route.abort())
            page.goto(url, wait_until="domcontentloaded")
            open_thread = "async id => (await import('/static/js/conversation.js')).openConversation(id)"
            page.evaluate(open_thread, source["id"])
            card = page.locator("#proposal-card")
            primary = page.locator("#creation-start")
            visible = card.locator(".blueprint-section").first
            edit = visible.get_by_role("button", name="编辑数据与正文")
            cell = visible.get_by_role("textbox", name="第 1 页 第二季度 收入（万元）")
            visible.locator("summary").first.click()
            edit.click()
            expect(cell).to_have_value("110")
            cell.fill("invalid")
            expect(primary).to_have_text("预览修改")
            primary.click()
            expect(card.get_by_role("alert")).to_contain_text("有效数字")
            cell.fill("108")
            title = card.get_by_role("textbox", name="第1页标题")
            title.fill("第二季度收入环比增长10%")
            card.get_by_role("button", name="撤销全部修改").click()
            expect(primary).to_have_text("确认方案并开始制作")
            visible.locator("summary").first.click()
            edit.click()
            expect(cell).to_have_value("110")
            cell.fill("108")
            page.reload(wait_until="domcontentloaded")
            page.evaluate(open_thread, source["id"])
            visible.locator("summary").first.click()
            edit.click()
            expect(cell).to_have_value("110")
            cell.fill("108")
            card.locator('[data-blueprint-theme="obsidian"]').click()
            expect(cell).to_have_value("108")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_function("() => document.querySelector('.sidebar').getBoundingClientRect().right <= 0")
            cell.click()
            expect(cell).to_be_focused()
            self.assertTrue(cell.evaluate("""el => {
              const r = el.getBoundingClientRect();
              return document.elementFromPoint(r.left+r.width/2,r.top+r.height/2) === el;
            }"""))
            self.assertLessEqual(card.evaluate("el => el.scrollWidth - el.clientWidth"), 2)
            if dest := os.environ.get("STUDIO_EDIT_SCREENSHOTS"):
                cell.scroll_into_view_if_needed()
                page.screenshot(path=Path(dest) / "mobile-edit.png")
            primary.click()
            summary = card.locator(".draft-changes")
            expect(summary).to_contain_text("6 处变化")
            expect(summary.locator("ins").nth(1)).to_contain_text("8%")
            expect(summary).to_contain_text("第 2 页 · 讲稿")
            compare = summary.get_by_role("region", name="页面对照")
            image = compare.get_by_role("img", name="第 1 页修改后版面")
            expect(image).to_be_visible()
            image.evaluate("img => img.decode()")
            self.assertEqual(image.evaluate("img => img.naturalWidth"), 1280)
            after = image.get_attribute("src")
            self.assertTrue(after.startswith("data:image/svg+xml;base64,"))
            compare.get_by_role("button", name="修改前").click()
            before = compare.get_by_role("img", name="第 1 页修改前版面")
            self.assertNotEqual(before.get_attribute("src"), after)
            compare.get_by_role("button", name="修改后").click()
            self.assertEqual(image.get_attribute("src"), after)
            select = compare.get_by_label("切换对照页")
            select.select_option("2")
            expect(compare.get_by_role("img", name="第 2 页修改后版面")).to_be_visible()
            select.select_option("1")
            expect(image).to_be_visible()
            compare.get_by_role("button", name="放大查看").click()
            expanded = page.get_by_role("dialog", name="放大页面对照")
            expect(expanded).to_be_visible()
            expanded.get_by_role("button", name="修改前").click()
            expect(before).to_be_visible()
            page.keyboard.press("Escape")
            expect(expanded).not_to_be_visible()
            expect(compare.get_by_role("button", name="放大查看")).to_be_focused()
            compare.get_by_role("button", name="修改后").click()
            self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 2)
            if dest:
                summary.screenshot(path=Path(dest) / "mobile-review.png")
            page.set_viewport_size({"width": 1360, "height": 900})
            expect(primary).to_have_text("确认修改并制作")
            cell.fill("109")
            expect(primary).to_have_text("预览修改")
            expect(summary).to_have_count(0)
            cell.fill("108")
            visible.get_by_role("textbox", name="第 1 页 讲稿补充").fill("按同批样本核实。<div>保持原样</div>")
            primary.click()
            expect(summary).to_contain_text("7 处变化")
            expect(summary).to_contain_text("<div>保持原样</div>")
            expect(summary.locator("ins div")).to_have_count(0)
            image.evaluate("img => img.decode()")
            self.assertGreater(summary.get_by_label("改动清单").bounding_box()["x"], image.bounding_box()["x"] + 300)
            if dest:
                compare.screenshot(path=Path(dest) / "comparison.png")
            compare.get_by_role("button", name="放大查看").click()
            if dest:
                expanded.screenshot(path=Path(dest) / "zoom.png")
            expanded.get_by_role("button", name="收起对照").click()
            if dest:
                summary.scroll_into_view_if_needed()
                page.screenshot(path=Path(dest) / "desktop-review.png")
            with page.expect_response(lambda r: r.url.endswith("/api/agent-turns") and r.status == 201) as accepted:
                summary.get_by_role("button", name="按此预览制作").click()
            job, _ = h.published(accepted.value.json()["id"])
            self.http.verify_download(job, 108)
            self.assertEqual(job["universalAuthoring"]["theme"], "obsidian")
            expect(page.locator("#creation-copy-draft")).to_be_visible(timeout=15000)
            page.locator("#creation-copy-draft").click()
            dialog = page.get_by_role("dialog", name="修改后另存")
            dialog.get_by_role("button", name="取消").click()
            expect(dialog).to_have_count(0)
            page.evaluate("async id => (await import('/static/js/production.js')).openProduction(id)", job["id"])
            page.locator("#production-copy-draft").click(timeout=15000)
            dialog.locator(".blueprint-section summary").first.click()
            dialog.get_by_role("button", name="编辑数据与正文").click()
            dialog.get_by_role("textbox", name="第 1 页 第二季度 收入（万元）").fill("109")
            dialog.get_by_role("button", name="预览修改").click()
            expect(dialog.locator(".draft-changes")).to_contain_text("9%")
            expect(dialog.locator(".draft-changes")).not_to_contain_text("仍出现原值")
            expect(dialog.get_by_label("切换对照页")).to_be_disabled()
            dialog.get_by_role("button", name="放大查看").click()
            expect(expanded).to_be_visible()
            page.keyboard.press("Escape")
            expect(expanded).not_to_be_visible()
            expect(dialog).to_be_visible()
            self.assertGreater(dialog.bounding_box()["x"], 200)
            if dest:
                page.screenshot(path=Path(dest) / "save-copy.png")
            with page.expect_response(lambda r: r.url.endswith("/draft") and r.status == 201) as saved:
                dialog.get_by_role("button", name="确认另存修订版").click()
            new, _ = h.published(saved.value.json()["id"])
            self.http.verify_download(new, 109)
            self.http.verify_download(job, 108)
            self.assertEqual(errors, [])
            browser.close()
