"""Private research projections through actual HTTP, SSE and Chromium."""

import os
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from _p0_harness import P0Harness
from test_research_planning import ANALYSIS, GOAL, QUESTION


PRIVATE = "仅供核对的试点原文 <img src=x onerror=alert(1)>"
PLAN = {
    "questions": {"Q1": QUESTION, "Q2": {**QUESTION, "question": "推广成本"},
                  "Q3": {**QUESTION, "question": "其他地区", "critical": False}},
    "evidence": {"F001": {"q": "Q1", "source": "试点记录", "url": "https://trial.example/reports/1",
                 "excerpt": PRIVATE, "claim": "小范围试点达到预期", "scope": "到期客户", "period": "本期",
                 "publisher": "试点组", "conflict": "样本口径不同", "retrieved": "2026-12-16"}},
    "analyses": {"Q1": {**ANALYSIS, "refs": ["F001"], "resolution": "仅比较相同样本"}},
    "excluded": {"Q3": "不影响本轮决策"}, "failed": [{"q": "Q2", "action": "fetching"}],
    "focus": {"query": "do-not-expose-this-query"},
}


class ResearchBrowserTest(P0Harness):
    def test_refresh_disconnect_history_and_narrow_screen(self):
        from playwright.sync_api import expect, sync_playwright
        release = threading.Event()
        started = threading.Event()
        def engine(job, emit, cancel):
            common = {"sessionId": "session-" + job["id"], "state": "done"}
            if job["agentPhase"] == "goal":
                emit({**common, "message": "确认试点目标", "approvalReady": True,
                      "researchGoal": GOAL, "proposal": {"kind": "goal", **GOAL}})
            else:
                emit({"state": "running", "researchPlan": {**PLAN, "analyses": {}, "evidence": {}}})
                started.set()
                release.wait(15)
                emit({**common, "researchPlan": PLAN, "message": "请补充推广成本", "approvalReady": False})

        with sync_playwright() as playwright, patch.object(self.s.engine, "run", engine), patch.dict(
                os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "1"}):
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            code, goal = self.req("/api/agent-turns", "POST", {"action": "message", "text": "试点成本评估",
                                  "settings": {"profile": "standard", "options": {"imageUsage": ["none"]}}})
            self.assertEqual(code, 201)
            self.wait(goal["id"])
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1360, "height": 900})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                page.locator(f'.recent-turn[data-conversation-id="{goal["id"]}"]').click()
                decision = page.locator('[data-prop-field="decision"]')
                expect(decision).to_have_value(GOAL["decision"])
                decision.fill("是否增加验证城市")
                expect(page.locator('[data-prop-field="hypothesis"]')).to_have_value(GOAL["hypothesis"])
                page.locator("#creation-start").click()
                self.assertTrue(started.wait(5))
                jid = self.s.JOBS_STATE[goal["id"]]["nextTurn"]
                self.assertEqual(self.s.JOBS_STATE[jid]["researchGoal"]["decision"], "是否增加验证城市")
                panel = page.locator("#creation-research")
                expect(panel).to_contain_text("已分析 0/3")
                page.route("**/research/*", lambda route: route.abort(), times=1)
                page.context.set_offline(True)
                page.wait_for_function("!navigator.onLine")
                release.set()
                self.wait(jid)
                page.context.set_offline(False)
                expect(panel).to_contain_text("1 项待补", timeout=10000)
                expect(panel).to_contain_text("推广成本")
                expect(page.locator("#creation-start")).to_be_hidden()
                page.reload()
                page.set_viewport_size({"width": 375, "height": 800})
                expect(panel).to_contain_text("已分析 1/3")
                question = panel.locator('[data-question="Q1"]')
                question.locator("summary").click()
                expect(question.locator("blockquote")).to_have_text(PRIVATE)
                expect(question.locator("img")).to_have_count(0)
                expect(question.locator("a")).to_have_attribute("href", PLAN["evidence"]["F001"]["url"])
                expect(question).to_contain_text("样本口径不同")
                expect(question).to_contain_text("其他解释")
                expect(panel).to_contain_text("已排除")
                self.assertTrue(panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
                self.assertNotIn(PRIVATE, page.evaluate("() => JSON.stringify(sessionStorage)"))
                page.locator("#creation-input").fill("已补充数据")
                page.locator("#creation-input").press("Enter")
                expect(page.locator(".research-history")).to_have_count(1)
                page.reload()
                history = page.locator(".research-history")
                history.locator("summary").first.click()
                expect(history).to_contain_text("推广成本")
                latest = self.s.JOBS_STATE[jid]["nextTurn"]
                self.assertNotIn(PRIVATE, str(self.s.JOBS_STATE[latest]["context"]))
                self.assertNotIn("researchProgress", str(self.s.JOBS_STATE[latest]["context"]))
                self.assertFalse(errors)
            finally:
                release.set()
                browser.close()

    def test_partial_legacy_summary_agrees_with_eight_question_progress(self):
        from sources.topic_research import SCHEMA
        facts = [{"fact_id": f"F{i + 1:03d}", "source_url": f"https://source{i % 6}.example"} for i in range(14)]
        plan = {"questions": {f"Q{i}": QUESTION for i in range(8)},
                "evidence": {row["fact_id"]: row for row in facts},
                "analyses": {f"Q{i}": ANALYSIS for i in range(4)}}
        job = {"id": "sample", "mode": "dialog", "agentPhase": "design", "state": "done",
               "prompt": "扩大试点", "message": "私有缺口", "created": 0, "updated": 1,
               "research": {"schema": SCHEMA, "facts": facts, "outcome": "verified", "gaps": []}}
        old = self.s.public_job(job)
        self.assertEqual(old["researchSummary"]["outcome"], "verified")
        current = self.s.public_job({**job, "researchVersion": 1, "researchPlan": plan})
        self.assertEqual(current["researchSummary"], {"outcome": "unavailable", "facts": 14,
                                                       "sources": 6, "unresolved": 4})
        self.assertEqual(current["researchProgress"]["pending"], 4)
        self.assertIn("已分析 4/8 个问题，保留 14 条原文，还有 4 项待补", current["message"])
        plan["excluded"] = {"Q7": "非必要论据"}
        self.assertEqual(self.s.public_job({**job, "researchVersion": 1, "researchPlan": plan})
                         ["researchSummary"]["unresolved"], 3)

    def test_http_owner_scope_sse_and_turn_matching(self):
        from test_enterprise_http_e2e import EnterpriseHttpE2ETest
        self.extra_env = None
        EnterpriseHttpE2ETest._restart_with_env(self, {"PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_RESEARCH_PLANNING": "1"})
        self.addCleanup(self.extra_env.stop)
        owner = EnterpriseHttpE2ETest._login_mock(self, "owner")
        other = EnterpriseHttpE2ETest._login_mock(self, "other")

        def engine(job, emit, cancel):
            emit({"sessionId": "sample", "state": "done", "approvalReady": job["agentPhase"] == "goal",
                  "message": "只有记录详情包含分析", **({"researchPlan": PLAN} if job["agentPhase"] == "design" else {})})

        def turn(**payload):
            code, _, result = owner.request("POST", "/api/agent-turns", body=payload)
            self.assertEqual(code, 201)
            jid = result["id"]
            code, _, events = owner.request("GET", f"/api/jobs/{jid}/events")
            self.assertEqual(code, 200)
            self.assertNotIn(PRIVATE, events.decode())
            return jid

        with patch.object(self.s.engine, "run", engine):
            goal = turn(action="message", text="一轮对话", settings={"profile": "standard"})
            jid = turn(action="confirm", previous=goal)
            unrelated = turn(action="message", text="另一轮对话", settings={"profile": "standard"})
            path = f"/api/conversations/{goal}/research/{jid}"
            self.assertEqual(other.request("GET", path)[0], 403)
            self.assertEqual(owner.request("GET", path.replace(goal, unrelated))[0], 404)
            code, headers, detail = owner.request("GET", path)
            self.assertEqual(code, 200)
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(detail["evidence"]["F001"]["excerpt"], PRIVATE)
            self.assertNotIn("do-not-expose-this-query", str(detail))
            for endpoint in ("/api/tasks", "/api/jobs", f"/api/jobs/{jid}", "/api/conversations",
                             f"/api/conversations/{goal}"):
                code, _, data = owner.request("GET", endpoint)
                self.assertEqual(code, 200)
                self.assertNotIn(PRIVATE, str(data))
                self.assertNotIn("researchPlan", str(data))
