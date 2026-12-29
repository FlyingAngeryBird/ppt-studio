import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine_core.events import DraftStream


class DraftStreamTest(unittest.TestCase):
    def test_chunk_boundaries_and_nested_data(self):
        slide = {"layout": "table", "title": "标题含 } 和 [ 及转义\\" + '"', "lead": "正文",
                 "blocks": [{"evidence": [{"id": "x"}]}], "table": {"rows": [["a", "}"]]}}
        deck = {"thesis": '"slides": [{"layout":1}]', "sections": [{"slides": [slide] * 2}, {"slides": [slide]}]}
        for encoded in (True, False):
            text = json.dumps({"proposal": {"blueprint": deck}}, ensure_ascii=encoded)
            for size in (1, 2, 30, 130, len(text)):
                stream = DraftStream()
                counts = [n for i in range(0, len(text), size) if (n := stream.feed(text[i:i+size]))]
                self.assertEqual(counts[-1], 3)
                self.assertEqual(sorted(set(counts)), counts)
                if size == 1:
                    self.assertEqual(counts, [1, 2, 3])

    def test_incomplete_malformed_or_large_drafts_never_create_page_claims(self):
        for text in ('{"slides":[{"title":"incomplete","blocks":[{}]}', '{"slides": [{}]}',
                     '{"slides":[{"layout":"abc","title":"A","lead":3}]}', '{"slides": [false]}',
                     json.dumps({"body": '{"slides": [{"layout":"b","title":"t","lead":"x"}]}'}),
                     '{"slides":[{"layout":"b","title":"x","lead":"ok","rows":' + '[' * 5000 + '}'):
            stream = DraftStream()
            stream.feed(text)
            self.assertEqual(stream.received, 0)
        stream = DraftStream()
        stream.feed("x" * 300000)
        self.assertIsNone(stream.feed('{"slides":[{"layout":"b","title":"t","lead":"x"}]}'))
        self.assertEqual(stream.received, 0)
        stream = DraftStream()
        self.assertEqual(stream.feed(json.dumps({"slides": [{"layout":"chart","title":"t","lead":"x"}] * 90})), 60)


class DraftProgressBrowserTest(unittest.TestCase):
    def test_reopening_job_cannot_mistake_text_for_ready_slides(self):
        import os
        from playwright.sync_api import expect, sync_playwright
        import test_p0_universal

        h = test_p0_universal.UniversalGenerationTest()
        h.setUp()
        self.addCleanup(h.tearDown)
        with sync_playwright() as api:
            browser = api.chromium.launch()
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            url = f"http://127.0.0.1:{h.http.server_port}"
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(url + "/") else r.abort())
            page.goto(url, wait_until="domcontentloaded")
            task = h.task("闭卷分段草稿回放", mode="dialog", ratio="ppt169", pages=3,
                          options={"imageUsage": ["none"], "speakerNotes": True, "animations": "none"})
            for index in range(2):
                if index:
                    page.reload(wait_until="domcontentloaded")
                page.evaluate("async id => (await import('/static/js/production.js')).openProduction(id)", task)
                expect(page.locator("#production-stage")).to_contain_text("已接收 1 页草稿，待校验", timeout=9000)
                expect(page.locator("#production-detail")).to_contain_text("已完成 0 页")
                expect(page.locator("#production-progress-pct")).to_have_text("22%")
                expect(page.locator("#production-detail")).not_to_contain_text("已接收")
            if dest := os.environ.get("STUDIO_EDIT_SCREENSHOTS"):
                page.screenshot(path=Path(dest) / "draft-received.png")
            for gate in h.root.rglob("resume-draft-stream"):
                gate.write_text("continue")
            h.published(task)
            expect(page.locator("#production-progress-pct")).to_have_text("100%", timeout=12000)
            browser.close()
