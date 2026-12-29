"""The C0 opt-in changes writing prompts while keeping the Standard entry points."""

import os
import sys
from unittest.mock import patch

from _p0_harness import P0Harness
from engine_core import prompts
from sources import authoring_requirements, authoring_trial, research_plan

_SESSION = "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


class AuthoringTrialHTTPTest(P0Harness):
    def open_goal(self, mode="dialog", **extra):
        settings = {"mode": mode, "options": {"imageUsage": ["none"]}, **extra}
        code, job = self.req("/api/agent-turns", "POST", {"action": "message", "text": "仅用附件复核流程", "settings": settings})
        self.assertEqual(code, 201, job)
        self.assertNotIn("authoringTrial", job)
        return self.wait(job["id"])

    def next_turn(self, goal):
        code, job = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
        self.assertEqual(code, 201, job)
        self.assertNotIn("authoringTrial", job)
        return self.wait(job["id"])

    def test_new_standard_v2_dialog_and_doc_inherit_opt_in_after_switch_change(self):
        with patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "1", "PPT_STUDIO_RESEARCH_PLANNING": "2"}):
            goals = [self.open_goal(), self.open_goal("doc", sources=[self.upload("scope.txt", b"Sample")])]
            quick = self.task("只用附件演示", mode="dialog")
        self.assertFalse(authoring_trial.active(self.s.JOBS_STATE[quick]))
        with patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "0", "PPT_STUDIO_RESEARCH_PLANNING": "0"}):
            for origin in goals:
                current = self.next_turn(origin)
                self.assertTrue(authoring_trial.active(self.s.JOBS_STATE[origin["id"]]))
                self.assertTrue(authoring_trial.active(self.s.JOBS_STATE[current["id"]]))

    def test_old_conversation_and_v1_never_acquire_opt_in(self):
        with patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "0", "PPT_STUDIO_RESEARCH_PLANNING": "2"}):
            existing = self.open_goal()
        with patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "1", "PPT_STUDIO_RESEARCH_PLANNING": "2"}):
            followup = self.next_turn(existing)
            self.assertFalse(authoring_trial.active(self.s.JOBS_STATE[followup["id"]]))
        with patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "1", "PPT_STUDIO_RESEARCH_PLANNING": "1"}):
            old = self.open_goal()
            self.assertFalse(authoring_trial.active(self.s.JOBS_STATE[old["id"]]))

    def test_guidance_reaches_both_existing_planning_routes(self):
        trial = {"id": "turn", "authoringTrial": True, "researchVersion": 2, "mode": "dialog", "prompt": "只用附件复核流程",
                 "sources": [], "options": {"imageUsage": ["none"], "authoring": "freeform"}, "agentPhase": "goal"}
        engine = self.s.engine
        for phase in ("goal", "design"):
            job = {**trial, "agentPhase": phase}
            marker = "用户明确要求" if phase == "goal" else "拆开核对同一句里的不同问题"
            with self.subTest(phase=phase):
                freeform = prompts._agent_task(engine, job, None)
                semantic = prompts._universal_planning_task(job, "{}", "", research_plan.instruction(job))
                for task in (freeform, semantic):
                    self.assertIn(marker, task)
                    self.assertNotIn('"decision":"待做决定"', task)
                    if phase == "design":
                        self.assertIn("用户指定的练习、案例、选项等数量", task)
                        self.assertIn("写作说明和自检示例不进页面", task)
                default = {**job, "authoringTrial": False}
                self.assertNotIn(marker, prompts._agent_task(engine, default, None))
                self.assertNotIn(marker, prompts._universal_planning_task(default, "{}", "", research_plan.instruction(default)))

    def test_goal_placeholders_are_exact_and_optional_hypothesis_is_not_filled(self):
        self.assertEqual(research_plan.goal({
            "decision": "待做决定", "hypothesis": "待验证假设", "intent": "是否为客户更换库存流程",
        }, trial=True), {"decision": "是否为客户更换库存流程"})
        self.assertEqual(research_plan.goal({
            "decision": "待做决定：是否换仓", "hypothesis": "待验证假设之后仍有明确内容",
        }, trial=True), {"decision": "待做决定：是否换仓", "hypothesis": "待验证假设之后仍有明确内容"})
        self.assertEqual(research_plan.goal({"decision": "待做决定", "hypothesis": "待验证假设"}),
                         {"decision": "待做决定", "hypothesis": "待验证假设"})
        self.assertEqual(research_plan.goal({
            "decision": "批准库存调整", "hypothesis": "条件" * 200, "intent": {"invalid": True},
        }, trial=True), {"decision": "批准库存调整"})

    def test_prose_goal_detection_respects_explicit_clarification(self):
        response = {"ready": False, "reply": "我确认本轮目标。decision 写换仓，hypothesis 写接货容量。"}
        self.assertTrue(authoring_trial.prose_goal(response))
        self.assertFalse(authoring_trial.prose_goal({**response, "clarification": "scope"}))
        self.assertFalse(authoring_trial.prose_goal({**response, "reply": response["reply"] + "请说明受众。"}))

    def test_mandatory_context_only_from_user_and_scope_survives_switch_off(self):
        job = {"authoringTrial": True, "researchVersion": 2, "agentPhase": "design", "agentAction": "message",
               "prompt": "请说明全国全年业务量和增速、研发与运维协同。不要图片、配音。可选延伸是品牌历史。"}
        rows = authoring_requirements.collect(job, ["全国全年业务量和增速和虚构数字", "品牌历史"])
        self.assertEqual([row["label"] for row in rows], ["全国全年业务量", "增速", "研发与运维协同"])
        saved = {**job, "authoringRequirements": rows}
        changed = authoring_requirements.for_turn(saved, "不需要说明增速。", "message")
        self.assertEqual([row["label"] for row in changed["authoringRequirements"]], ["全国全年业务量", "研发与运维协同"])
        self.assertIn("研发与运维协同", authoring_requirements.instruction({**job, **changed}))
        self.assertEqual(authoring_requirements.instruction({**job, **changed, "authoringTrial": False}), "")


class TrialGoalRunnerTest(P0Harness):
    def goal_with_responses(self, first, second, text="请只用附件，给运营组制定改仓决策方案。"):
        script = self.root / "trial-goal-fixture"
        script.write_text(f"#!{sys.executable}\n" + f"first, second, session = {first!r}, {second!r}, {_SESSION!r}\n" + """
import json, sys

task = sys.stdin.read()
repair = "--session-id" in sys.argv
if repair:
    assert sys.argv[sys.argv.index("--session-id") + 1] == session
    assert "目标" in task and "JSON 对象" in task
    assert second is not None
print(json.dumps({"type": "session", "sessionId": session}))
print(json.dumps({"type": "final", "text": json.dumps(second if repair else first)}))
""", encoding="utf-8")
        script.chmod(0o700)
        engine = self.s.engine
        overrides = {"run": self.real_engine_run, "DSH": script, "JOBS_DIR": self.s.JOBS, "TEMPLATES": self.s.TEMPLATES}
        with (patch.multiple(engine, **overrides),
              patch.dict(os.environ, {"PPT_STUDIO_AUTHORING_C01": "1", "PPT_STUDIO_RESEARCH_PLANNING": "2"})):
            status, job = self.req("/api/agent-turns", "POST", {"action": "message", "text": text,
                                   "settings": {"mode": "dialog", "options": {"authoring": "freeform", "imageUsage": ["none"]}}})
            self.assertEqual(status, 201, job)
            return self.wait(job["id"], timeout=18)

    def test_optional_malformed_goal_fields_do_not_consume_repair(self):
        first = {"ready": True, "reply": "确认改仓范围。", "proposal": {
            "kind": "goal", "decision": "选择合适的区域仓", "hypothesis": "条件" * 180, "intent": ["杂项"],
        }}
        result = self.goal_with_responses(first, None)
        self.assertTrue(result["approvalReady"], result)
        self.assertEqual(result["proposal"]["decision"], "选择合适的区域仓")
        self.assertNotIn("hypothesis", result["proposal"])

    def test_invalid_ready_goal_uses_one_existing_same_session_correction(self):
        initial = {"ready": True, "reply": "确认制作目标。", "proposal": {"kind": "goal", "decision": "待做决定"}}
        corrected = {"ready": True, "reply": "比较两种仓储安排。", "proposal": {"kind": "goal", "intent": "选择经济的仓储安排"}}
        final = self.goal_with_responses(initial, corrected)
        self.assertTrue(final["approvalReady"], final)
        self.assertEqual(final["proposal"]["decision"], "选择经济的仓储安排")
        still_invalid = self.goal_with_responses(initial, initial)
        self.assertFalse(still_invalid["approvalReady"], still_invalid)

    def test_goal_scope_conflict_and_model_clarification_never_approve(self):
        first = {"ready": True, "reply": "请说明听众。", "clarification": "audience",
                 "proposal": {"kind": "goal", "decision": "选择合适的区域仓"}}
        unclear = self.goal_with_responses(first, None)
        self.assertFalse(unclear["approvalReady"], unclear)
        conflicting = self.goal_with_responses(first, None, "只用附件，另请联网查证后制定仓储安排。")
        self.assertFalse(conflicting["approvalReady"], conflicting)
        self.assertIn("只用已给材料", conflicting["message"])
