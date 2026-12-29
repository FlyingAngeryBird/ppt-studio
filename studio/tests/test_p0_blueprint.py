"""The theme picker and chapter tree use the approved conversation proposal."""

import os
import sys
from contextlib import ExitStack
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from _p0_harness import P0Harness
from test_blueprint import example_blueprint


class BlueprintConversationTest(P0Harness):
    def test_chapters_render_and_theme_reaches_confirmed_job(self):
        script = self.root / "blueprint-fixture"
        deck = example_blueprint()
        deck["sections"][0]["slides"][0].update(layout="chart", chart={
            "type":"line", "categories":["第一季度", "第二季度"],
            "series":[{"name":"收入（万元）", "values":[100, 110]}]})
        script.write_text(f"#!{sys.executable}\nDECK = {deck!r}\n" + r'''
import json
import sys

request = sys.stdin.read()
session = {"type":"session","sessionId":"session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
print(json.dumps(session), flush=True)
if "本轮确认制作目标" in request:
    answer = {"reply":"目标已整理。","ready":True}
else:
    assert "金字塔蓝图" in request
    answer = {"reply":"篇章计划。","ready":True,"proposal":{"kind":"design","blueprint":DECK}}
print(json.dumps({"type":"final","text":json.dumps(answer)}), flush=True)
''', encoding="utf-8")
        script.chmod(0o700)
        produced = []

        def run(job, emit, cancel):
            if job.get("agentPhase") == "produce":
                produced.append(job)
                self.run_engine(job, emit, cancel)
            else:
                self.real_engine_run(job, emit, cancel)

        with ExitStack() as stack:
            for name, item in {"DSH":script, "JOBS_DIR":self.s.JOBS, "run":run}.items():
                stack.enter_context(patch.object(self.s.engine, name, item))
            response, goal = self.req("/api/agent-turns", "POST", {
                "action": "message", "text": "闭卷整理复核安排",
                "settings": {"mode":"dialog", "profile":"standard", "ratio":"ppt169", "pages":3,
                             "model":"deepseek-flash", "options":{"speakerNotes":False}},
            })
            self.assertEqual(response, 201, goal)
            self.wait(goal["id"], timeout=15)
            response, design = self.req("/api/agent-turns", "POST", {"action":"confirm", "previous":goal["id"]})
            self.assertEqual(response, 201, design)
            design = self.wait(design["id"], timeout=15)
            self.assertTrue(design["approvalReady"], design)
            self.assertEqual(design["proposal"]["blueprint"]["theme"], "analytics")
            for edits in ({"99":"修改不存在的页面"}, {"1":"短"}, {"1":"第二季度收入环比下降10%"},
                          {"1":deck["sections"][1]["slides"][0]["title"]}):
                status, _ = self.req("/api/agent-turns", "POST", {"action":"confirm", "previous":design["id"],
                                                                  "confirmed":{"pageTitles":edits}})
                self.assertEqual(status, 400)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch()
                page = browser.new_page(viewport={"width":1440, "height":1000})
                url = f"http://127.0.0.1:{self.http.server_port}"
                page.route("**/*", lambda route: route.continue_()
                           if route.request.url.startswith(url + "/") else route.abort())
                page.goto(url, wait_until="domcontentloaded")
                page.evaluate("""async id => {
                  const conversation = await import('/static/js/conversation.js');
                  await conversation.openConversation(id);
                }""", design["id"])
                card = page.locator("#proposal-card")
                expect(card.locator("h3")).to_have_text(["输入边界", "比较方法", "执行复核"])
                expect(card.locator("[data-blueprint-theme]")).to_have_count(5)
                card.locator('button[data-blueprint-theme="obsidian"]').click()
                expect(card.locator('button[data-blueprint-theme="obsidian"]')).to_have_attribute("aria-pressed", "true")
                card.locator(".blueprint-section details").first.locator("summary").click()
                expect(card.locator(".blueprint-section").first.get_by_text("定义输入边界")).to_be_visible()
                expect(card.get_by_role("columnheader", name="收入（万元）")).to_be_visible()
                expect(card.get_by_role("cell", name="110", exact=True)).to_be_visible()
                title = card.get_by_role("textbox", name="第1页标题")
                title.fill("这是刷新前尚未确认的内容")
                page.reload(wait_until="domcontentloaded")
                page.evaluate("async id => (await import('/static/js/conversation.js')).openConversation(id)",
                              design["id"])
                card.locator(".blueprint-section details").first.locator("summary").click()
                expect(title).to_have_value(deck["sections"][0]["slides"][0]["title"])
                title.fill("将标题还原到初始内容")
                card.locator("[data-restore-title]").first.click()
                expect(title).to_have_value(deck["sections"][0]["slides"][0]["title"])
                title.fill("第二季度收入环比增长10%")
                card.locator('button[data-blueprint-theme="editorial"]').click()
                expect(title).to_have_value("第二季度收入环比增长10%")
                card.locator('button[data-blueprint-theme="obsidian"]').click()
                page.set_viewport_size({"width":390, "height":844})
                expect(title).to_be_visible()
                self.assertLessEqual(card.evaluate("c => c.scrollWidth - c.clientWidth"), 2)
                page.set_viewport_size({"width":1440, "height":1000})
                if evidence := os.environ.get("STUDIO_BLUEPRINT_SCREENSHOT"):
                    card.screenshot(path=evidence)
                with page.expect_response(lambda reply: reply.url.endswith("/api/agent-turns") and reply.status == 201) as next_turn:
                    page.get_by_role("button", name="确认方案并开始制作").click()
                accepted = next_turn.value.json()
                self.wait(accepted["id"], timeout=15)
                browser.close()
        self.assertEqual(produced[0]["options"]["theme"], "obsidian")
        self.assertEqual(produced[0]["approvedBlueprint"]["sections"][0]["slides"][0]["title"], "第二季度收入环比增长10%")
        self.assertEqual(self.s.JOBS_STATE[design["id"]]["proposal"]["blueprint"]["sections"][0]["slides"][0]["title"],
                         deck["sections"][0]["slides"][0]["title"])
        self.assertEqual(produced[0]["approvedBlueprint"]["thesis"], example_blueprint()["thesis"])
