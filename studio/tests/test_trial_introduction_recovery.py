"""The trial's single guide correction also reports any readable deck shape."""

import os
import sys
from unittest.mock import patch

from _p0_harness import P0Harness
from test_blueprint import example_blueprint


class TrialIntroductionRecoveryTest(P0Harness):
    def replay(self, *, shape="bare", stays_short=False, trial=True):
        complete = example_blueprint()
        short = {**complete, "sections": complete["sections"][:-1]}
        if shape == "bare":
            initial = short
        else:
            initial = {"ready": True, "proposal": {"blueprint": {"sections": "incomplete"}}}
        corrected = {"ready": True, "reply": "逐页对照试点边界、原始记录与责任。",
                     "proposal": {"kind": "design", "blueprint": short if stays_short else complete}}
        script = self.root / "trial-introduction-fixture"
        script.write_text(f"#!{sys.executable}\n" +
                          f"initial, corrected, shape, trial = {initial!r}, {corrected!r}, {shape!r}, {trial!r}\n" + """
import json, sys
from pathlib import Path

task = sys.stdin.read()
session = "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
marker = Path("tmp/test-introduction-attempt")
if "本轮确认制作目标" in task:
    answer = {"ready": True, "reply": "确认试点复核。", "proposal": {"kind": "goal", "decision": "是否调整复核方法",
              "hypothesis": "相同口径便于复核"}}
elif marker.exists():
    assert marker.read_text() == "first"
    marker.write_text("repaired")
    assert sys.argv[sys.argv.index("--session-id") + 1] == session
    assert "缺少非空的 reply" in task
    if trial:
        assert "固定总页数为 3 页" in task
        assert "proposal.kind=design" in task and "ready=false" in task
        assert "保留已有有效页面的内容" in task
        assert ("上次蓝图共 2 页，本轮要求 3 页" in task) == (shape == "bare")
    else:
        assert "固定总页数为 3 页" not in task
        assert "上次蓝图共 2 页，本轮要求 3 页" not in task
    answer = corrected
else:
    marker.write_text("first")
    answer = initial
print(json.dumps({"type": "session", "sessionId": session}))
print(json.dumps({"type": "final", "text": json.dumps(answer)}))
""", encoding="utf-8")
        script.chmod(0o700)
        engine = self.s.engine
        settings = {"mode": "dialog", "pages": 3, "options": {"imageUsage": ["none"], "animations": "none"}}
        with (patch.multiple(engine, run=self.real_engine_run, DSH=script, JOBS_DIR=self.s.JOBS, TEMPLATES=self.s.TEMPLATES),
              patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "2", "PPT_STUDIO_AUTHORING_C01": str(int(trial))})):
            status, goal = self.req("/api/agent-turns", "POST", {
                "action": "message", "text": "只用提供资料，复核试点执行。", "settings": settings,
            })
            self.assertEqual(status, 201, goal)
            goal = self.wait(goal["id"], timeout=20)
            self.assertTrue(goal["approvalReady"], goal)
            status, design = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
            self.assertEqual(status, 201, design)
            return self.wait(design["id"], timeout=20)

    def test_missing_guide_and_short_deck_recover_in_one_same_session_repair(self):
        result = self.replay()
        self.assertTrue(result["approvalReady"], result)
        self.assertEqual(sum(len(section["slides"]) for section in result["proposal"]["blueprint"]["sections"]), 3)

    def test_unreadable_shape_gets_target_but_still_short_remains_retryable(self):
        result = self.replay(shape="unknown", stays_short=True)
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(result["error"]["code"], "plan_invalid")
        self.assertIn("可在本对话重试", result["error"]["message"])
        self.assertIn("retry_in_conversation", result["actions"])
        self.assertNotIn("proposal", result)

    def test_standard_v2_without_c1_keeps_existing_guide_correction(self):
        result = self.replay(trial=False)
        self.assertTrue(result["approvalReady"], result)
