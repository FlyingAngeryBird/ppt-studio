"""One repair prompt covers both compatible argument and evidence constraints."""

import os
import sys
from unittest.mock import patch

from _p0_harness import P0Harness
from design_system import blueprint
from engine_core import repairs
from test_authoring_recovery import SESSION
from test_blueprint import example_blueprint
from test_research_planning import ANALYSIS, GOAL, PLAN, web


class TrialArgumentRepairTest(P0Harness):
    def replay(self, *, corrected, trial=True):
        deck = example_blueprint()
        first = blueprint.pages_of(deck)[0]
        quote = "2025年试点净增网点18家，观察期覆盖完整年度。"
        first["blocks"][0]["body"] = "2025年试点净增网点18家，必须沿用同一统计口径才能继续比较各区域。"
        for block in first["blocks"]:
            block["argumentRole"] = "context"
        first["blocks"][0]["evidence"] = [{"id": "F001", "role": "primary"}]
        items = [{**PLAN, "route": "targeted"}, web(quote=quote), {**ANALYSIS, "refs": ["F001"]}]
        script = self.root / "trial-argument-fixture"
        script.write_text(f"#!{sys.executable}\n" + f"deck, goal, session = {deck!r}, {GOAL!r}, {SESSION!r}\n" +
                          f"items, corrected, trial = {items!r}, {corrected!r}, {trial!r}\n" + """
import json, secrets, sys, time
from pathlib import Path

def emit(**event):
    print(json.dumps(event), flush=True)

task = sys.stdin.read()
emit(type="session", sessionId=session)
marker = Path("tmp/trial-argument-round")
if "本轮确认制作目标" in task:
    answer = {"ready": True, "reply": "确认试点复核。", "proposal": {"kind": "goal", **goal}}
elif marker.exists():
    assert marker.read_text() == "first"
    marker.write_text("repaired")
    assert sys.argv[sys.argv.index("--session-id") + 1] == session
    assert "只修正第 1 页" in task, task
    assert "背景或回顾不能登记为主论据" in task
    assert ("请同时核对两条规则" in task) == trial
    if trial:
        assert "内容页和结尾页保留至少一个独立的主论证模块" in task
        assert "背景和回顾模块的证据角色只用 context" in task
        assert "核对它实际支持哪个模块" in task
    page = deck["sections"][0]["slides"][0]
    rows = page["blocks"]
    rows[0]["evidence"][0]["role"] = "context"
    if corrected:
        rows[1]["argumentRole"] = "primary"
        rows[1]["evidence"] = [{"id": "F001", "role": "primary"}]
        rows[1]["body"] = "以2025年试点净增网点18家为可对照基线，用独立留存窗口复测各区域的变化。"
    answer = {"page": 1, "slide": page}
else:
    marker.write_text("first")
    assert "请同时核对两条规则" not in task
    for item in items:
        token = secrets.token_hex(16)
        emit(type="studio_research_receipt", token=token, receipt=json.dumps(item))
        path = Path(".studio-inputs/research") / (token + ".json")
        for _ in range(300):
            if path.exists():
                result = json.loads(path.read_text())
                assert "error" not in result, result
                break
            time.sleep(.02)
        else:
            raise RuntimeError("missing research receipt")
    answer = {"ready": True, "reply": "统一口径评估试点。", "proposal": {"kind": "design", "blueprint": deck}}
emit(type="final", text=json.dumps(answer))
""", encoding="utf-8")
        script.chmod(0o700)
        engine = self.s.engine
        settings = {"mode": "dialog", "pages": 3, "options": {"imageUsage": ["none"], "animations": "none"}}
        with (patch.multiple(engine, run=self.real_engine_run, DSH=script, JOBS_DIR=self.s.JOBS, TEMPLATES=self.s.TEMPLATES),
              patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "2", "PPT_STUDIO_AUTHORING_C01": str(int(trial))})):
            status, goal = self.req("/api/agent-turns", "POST", {
                "action": "message", "text": "请自动联网查证并复核试点执行。", "settings": settings,
            })
            self.assertEqual(status, 201, goal)
            goal = self.wait(goal["id"], timeout=20)
            self.assertTrue(goal["approvalReady"], goal)
            status, design = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
            self.assertEqual(status, 201, design)
            result = self.wait(design["id"], timeout=20)
        self.assertIn("F001", self.s.JOBS_STATE[result["id"]]["researchPlan"]["evidence"])
        return result

    def test_role_and_support_can_be_fixed_in_one_same_session_repair(self):
        result = self.replay(corrected=True)
        self.assertTrue(result["approvalReady"], result)
        first = blueprint.pages_of(result["proposal"]["blueprint"])[0]
        self.assertEqual(first["blocks"][0]["evidence"], [{"id": "F001", "role": "context"}])
        self.assertEqual(first["blocks"][1]["evidence"], [{"id": "F001", "role": "primary"}])

    def test_changing_reference_but_not_primary_argument_remains_retryable(self):
        result = self.replay(corrected=False)
        self.assertEqual(result["error"]["code"], "plan_invalid", result)
        self.assertIn("retry_in_conversation", result["actions"])
        self.assertNotIn("proposal", result)

    def test_without_trial_keeps_existing_correction_and_other_errors_are_unchanged(self):
        self.assertEqual(repairs.argument_role_context((blueprint.InvalidPage(1, "第 1 页论证模块需有 2 项。"),)), "")
        result = self.replay(corrected=False, trial=False)
        self.assertEqual(result["error"]["code"], "plan_invalid", result)
