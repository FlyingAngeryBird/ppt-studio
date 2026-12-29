"""Browser regression for entering the unified visual editor from slide preview."""
import importlib.util
from pathlib import Path
import unittest
from urllib.parse import urlsplit


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class WorkEditorTest(unittest.TestCase):
    def test_preview_double_click_opens_visual_editor_on_current_page_and_edits_text(self):
        from playwright.sync_api import expect, sync_playwright

        web = Path(__file__).resolve().parents[1] / "web"
        static_types = {".css": "text/css", ".js": "text/javascript"}
        svg_page1 = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
          <rect id="bg" data-edit-id="_e0" x="0" y="0" width="1280" height="720" fill="#ffffff" data-pptx-role="background"/>
          <text id="t1" data-edit-id="_e1" x="120" y="140" font-size="38" fill="#18263f">第一页标题</text>
        </svg>"""
        svg_page2 = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
          <rect id="bg" data-edit-id="_e0" x="0" y="0" width="1280" height="720" fill="#ffffff" data-pptx-role="background"/>
          <text id="t2" data-edit-id="_e1" x="120" y="140" font-size="38" fill="#18263f">第二页原标题</text>
        </svg>"""
        submitted = []

        def route_request(route):
            path = urlsplit(route.request.url).path
            if path in ("/", "/index.html"):
                route.fulfill(path=str(web / "index.html"), content_type="text/html")
            elif path.startswith("/static/"):
                file = web / path.removeprefix("/static/")
                content_type = static_types.get(file.suffix)
                if content_type and file.is_file():
                    route.fulfill(path=str(file), content_type=content_type)
                else:
                    route.fulfill(status=404)
            elif path.startswith("/api/slide-preview"):
                route.fulfill(body=svg_page2, content_type="image/svg+xml")
            elif path.endswith("/editor/session"):
                route.fulfill(json={
                    "projectId": "demo",
                    "title": "测试作品",
                    "pptx": "fixture.pptx",
                    "mode": "dialog",
                    "native": False,
                    "deckVersion": "v_fixture",
                    "slides": [
                        {"index": 0, "clientId": "s0", "name": "slide_01.svg", "version": "a",
                         "canvas": {"x": 0, "y": 0, "width": 1280, "height": 720}, "svg": svg_page1, "notes": ""},
                        {"index": 1, "clientId": "s1", "name": "slide_02.svg", "version": "b",
                         "canvas": {"x": 0, "y": 0, "width": 1280, "height": 720}, "svg": svg_page2, "notes": ""},
                    ],
                })
            elif path.endswith("/postprocess"):
                submitted.append(route.request.post_data_json)
                route.fulfill(status=409, json={"error": {"message": "作品暂时忙碌。"}})
            else:
                route.fulfill(json={"items": [], "uploadExtensions": []})

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1280, "height": 860})
            page.route("http://studio.test/**", route_request)
            page.route("https://**", lambda route: route.abort())
            page.goto("http://studio.test/", wait_until="domcontentloaded")
            page.evaluate("""() => window.openProjectWork({
              title:'测试作品', id:'demo', slidePaths:['s1.svg', 's2.svg'], pptx:'fixture.pptx'
            }, 1)""")

            # Legacy split text-edit button is merged into the unified visual editor entry.
            expect(page.locator("#work-edit-text")).to_have_count(0)
            expect(page.locator("#work-edit-visual")).to_be_visible()

            # Double-clicking the preview slide enters the visual editor directly on page 2.
            page.locator("#work-preview-image").dblclick()
            expect(page.locator("#slide-studio-editor")).to_be_visible()
            headline = page.locator('#sse-svg-stage [data-edit-id="_e1"]')
            expect(headline).to_have_text("第二页原标题")

            hbox = headline.bounding_box()
            page.mouse.dblclick(hbox["x"] + hbox["width"] / 2, hbox["y"] + hbox["height"] / 2)
            ta = page.locator(".sse-inline-textarea")
            expect(ta).to_be_visible()
            ta.fill("第二页新版标题")
            ta.press("Control+Enter")
            expect(headline).to_have_text("第二页新版标题")

            page.locator("#sse-save").click()
            expect(page.locator("#sse-status")).to_contain_text("作品暂时忙碌。")
            self.assertEqual(len(submitted), 1)
            self.assertEqual(submitted[0]["action"], "visual_edit")
            self.assertTrue(any(
                op.get("type") == "set_text" and op.get("text") == "第二页新版标题"
                for op in submitted[0]["slideOps"].get("s1", [])
            ))
            browser.close()
