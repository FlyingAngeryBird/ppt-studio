"""Browser views consume action updates on the existing job event stream."""

import importlib.util
import os
import queue
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from _p0_harness import P0Harness


def capture(page, name):
    if directory := os.environ.get("STUDIO_PROGRESS_SCREENSHOTS"):
        page.evaluate("() => Promise.all(document.getAnimations().filter(a => a instanceof CSSTransition).map(a => a.finished.catch(() => {})))")
        page.screenshot(path=Path(directory) / f"{name}.png", full_page=True)


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class LiveJobActivityTest(P0Harness):
    def test_research_and_repair_actions_update_conversation_and_task(self):
        from playwright.sync_api import expect, sync_playwright

        inbox = queue.Queue()
        outstanding = {}
        outline_sent = threading.Event()

        def engine(job, emit, cancel):
            if job.get("agentPhase") == "goal":
                return self.run_engine(job, emit, cancel)
            commands = queue.Queue()
            outstanding[job["id"]] = commands
            inbox.put(job["id"])
            activity = []
            while not cancel.is_set():
                try:
                    code = commands.get(timeout=0.1)
                except queue.Empty:
                    continue
                if code is None:
                    return self.run_engine(job, emit, cancel)
                activity.append({"code": code, "count": 1, "at": time.time()})
                emit({"state": "running", "stage": "执行当前步骤", "activity": list(activity)})
                if code == "outline":
                    outline_sent.set()

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            try:
                version = os.environ.get("STUDIO_PROGRESS_TEST_REVISION", "bca8241")
                with (patch.object(self.s.engine, "run", side_effect=engine),
                      patch.object(self.s, "ASSET_VERSION", version),
                      patch.dict(os.environ, {"PPT_STUDIO_ASSET_VERSION": version})):
                    status, goal = self.req("/api/agent-turns", "POST", {
                        "action": "message", "text": "海风行业怎么介绍", "settings": {"profile": "standard"},
                    })
                    self.assertEqual(status, 201, goal)
                    self.assertEqual(self.wait(goal["id"])["state"], "done")
                    status, design = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
                    self.assertEqual(status, 201)
                    self.assertEqual(inbox.get(timeout=3), design["id"])
                    page = browser.new_page(viewport={"width": 1360, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                    page.locator(f'.recent-turn[data-conversation-id="{goal["id"]}"]').click(timeout=5000)
                    expect(page.locator(".side-foot")).to_have_text("Studio v2 · " + version[:8])
                    panel = page.locator('#view-conversation .process-panel')
                    trail = page.locator('#process-live-trail')
                    thinking = page.locator('#creation-live-thinking')
                    expect(panel).to_have_attribute("data-busy", "true")
                    expect(trail).to_be_visible()
                    expect(trail.locator(".plt-step")).to_have_count(4)
                    expect(thinking).to_be_visible()
                    expect(thinking.locator(".thinking-blueprint")).to_be_visible()
                    thinking.locator('[data-focus-composer]').click()
                    expect(page.locator('#creation-input')).to_be_focused()
                    page.locator("#creation-input").fill("保留这条未发送的要求")
                    for code, label in [("searching", "检索公开资料"), ("fetching", "读取网页来源"),
                                        ("research_ready", "已保存资料调研记录")]:
                        outstanding[design["id"]].put(code)
                        expect(page.locator("#process-detail")).to_contain_text(label)
                    expect(trail.locator(".plt-step.is-active")).to_contain_text("构思视觉方向")
                    expect(trail.locator('[aria-current="step"]')).to_have_count(1)
                    expect(page.locator("#creation-input")).to_be_focused()
                    expect(page.locator("#creation-input")).to_have_value("保留这条未发送的要求")
                    self.assertGreater(trail.evaluate("el => el.getAnimations({subtree:true}).length"), 0)
                    capture(page, "design")
                    page.reload()
                    expect(trail.locator(".plt-step.is-active")).to_contain_text("构思视觉方向")
                    expect(thinking.locator(".thinking-blueprint")).to_be_visible()
                    # Drop the event stream, change the task while offline, then recover the snapshot.
                    page.context.set_offline(True)
                    page.wait_for_function("!navigator.onLine")
                    outstanding[design["id"]].put("outline")
                    self.assertTrue(outline_sent.wait(3))
                    page.context.set_offline(False)
                    expect(trail.locator(".plt-step.is-active")).to_contain_text("编排逐页方案")
                    outstanding[design["id"]].put(None)
                    self.assertEqual(self.wait(design["id"])["state"], "done")
                    expect(trail).to_be_hidden()
                    expect(thinking).to_be_hidden()
                    expect(panel).to_have_attribute("data-busy", "false")
                    expect(panel).to_have_attribute("data-state", "awaiting")

                    task = self.task("测试巡检进展", profile="quick")
                    self.assertEqual(inbox.get(timeout=3), task)
                    page.locator('.nav-item[data-view="tasks"]').click()
                    row = page.locator(f'.task-row[data-job="{task}"]')
                    expect(row).to_be_visible()
                    page.evaluate('''async id => {
                        const app = document.querySelector('script[type=module]').src;
                        (await import(new URL('tasks.js', app))).trackJob(id);
                    }''', task)
                    for code, label in [("visual_review", "视觉渲染巡检"), ("image_review", "查看图片"),
                                        ("repair_started", "开始修正成稿"), ("review_registered", "登记已审阅页面")]:
                        outstanding[task].put(code)
                        expect(row.locator(".task-state")).to_contain_text(label)
                    outstanding[task].put(None)
                    self.assertEqual(self.wait(task)["state"], "done")
                    self.assertEqual(errors, [])
            finally:
                for commands in outstanding.values():
                    commands.put(None)
                browser.close()

    def test_waiting_card_motion_and_progress_through_production_and_revision(self):
        from playwright.sync_api import expect, sync_playwright

        inbox = queue.Queue()
        advance = queue.Queue()

        def engine(job, emit, cancel):
            if job["agentPhase"] == "design":
                return self.run_engine(job, emit, cancel)
            inbox.put(job["agentPhase"])
            while not cancel.is_set():
                try:
                    action = advance.get(timeout=.1)
                except queue.Empty:
                    continue
                if action is None:
                    return self.run_engine(job, emit, cancel)
                emit({"state": "running", "stage": "正在处理", "activity": [action]})

        def turn(previous=None, text=""):
            request = {"action": "message" if text else "confirm", "text": text,
                       "settings": {"profile": "standard"}}
            if previous:
                request["previous"] = previous
            status, job = self.req("/api/agent-turns", "POST", request)
            self.assertEqual(status, 201)
            return job["id"]

        with sync_playwright() as pw, patch.object(self.s.engine, "run", side_effect=engine):
            if not Path(pw.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                card = page.locator("#creation-live-thinking")
                progress = page.locator("#process-live-trail")
                active = progress.locator(".plt-step.is-active")
                detail = page.locator("#process-detail")

                def open_phase(phase, job_id):
                    self.assertEqual(inbox.get(timeout=3), phase)
                    page.evaluate('''async id => {
                        const app = document.querySelector('script[type=module]').src;
                        await (await import(new URL('conversation.js', app))).openConversation(id);
                    }''', job_id)
                    expect(progress).to_be_visible()
                    expect(active).to_have_count(1)

                goal = turn(text="整理团队季度复盘材料")
                open_phase("goal", goal)
                advance.put({"code": "reading"})
                expect(card.locator(".thinking-goal-grid")).to_be_visible()
                expect(card.locator(".thinking-line")).to_contain_text("材料")
                expect(active).to_contain_text("理解主题资料")
                for width in (320, 390, 768, 1280):
                    page.set_viewport_size({"width": width, "height": 844 if width < 1000 else 720})
                    self.assertTrue(page.locator("#view-conversation").evaluate("""root =>
                      ['.process-panel', '.plt-steps', '.thread-messages', '.thinking-card', '.thread-composer']
                        .every(s => { const el = root.querySelector(s); return el.scrollWidth <= el.clientWidth + 1; })"""), width)
                    if width == 390:
                        capture(page, "goal-mobile")
                self.assertEqual(page.locator("#view-conversation").evaluate("""root =>
                  root.getAnimations({subtree:true}).filter(a => a.effect.getTiming().iterations === Infinity).length"""), 0)
                button = card.locator("[data-focus-composer]")
                button.focus()
                advance.put({"code": "writing"})
                expect(active).to_contain_text("整理目标确认卡")
                expect(button).to_be_focused()
                button.press("Enter")
                expect(page.locator("#creation-input")).to_be_focused()
                advance.put(None)
                self.assertEqual(self.wait(goal)["state"], "done")
                expect(card).to_be_hidden()
                design = turn(goal)
                self.assertEqual(self.wait(design)["state"], "done")
                produce = turn(design)
                open_phase("produce", produce)
                expect(card).to_be_hidden()
                advance.put({"code": "draft_received", "received": 2})
                expect(detail).to_contain_text("已接收 2 页草稿，待校验")
                expect(active).to_contain_text("接收逐页草稿")
                expect(page.locator("#creation-stage-page")).not_to_contain_text("第 2 页")
                advance.put({"code": "designing"})
                expect(active).to_contain_text("逐页绘制页面")
                advance.put({"code": "checking"})
                expect(active).to_contain_text("版式视觉巡检")
                advance.put({"code": "exporting"})
                expect(active).to_contain_text("封装原生 PPTX")
                advance.put(None)
                self.assertEqual(self.wait(produce)["state"], "done")
                expect(progress).to_be_hidden()
                revise = turn(produce, "请修改封面标题")
                open_phase("revise", revise)
                expect(card.locator(".thinking-blueprint")).to_be_visible()
                expect(active).to_contain_text("理解修改要求")
                expect(page.locator(".process-steps .current")).to_have_text("修订方案")
                advance.put(None)
                self.assertEqual(self.wait(revise)["state"], "done")
                expect(progress).to_be_hidden()
                expect(card).to_be_hidden()
                self.assertEqual(errors, [])
            finally:
                advance.put(None)
                browser.close()
