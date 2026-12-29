"""Offline replay of a public-source request mistakenly blocked during goal confirmation."""

import os
import sys
import unittest
from unittest.mock import patch

from _p0_harness import P0Harness
from sources import research_plan as planning
from test_research_planning import ANALYSIS, MATERIAL, PLAN, QUOTE, register


MULTILINE = ("本轮不联网，也没有收到任何来源文件，我无法在这里核对数据。请您选一个：\n"
             "1）把原始发布和来源发我（链接或文件均可）；\n"
             "2）允许制作阶段按公开资料检索，之后再验证假设。")


class ResearchGoalPolicyTest(unittest.TestCase):
    def test_affirmative_negative_and_contradictory_boundaries(self):
        for message in ("请自主联网研究", "请自主联网调研这个课题", "请在网上查资料", "请给出公开来源", "请联网查证"):
            with self.subTest(message=message):
                self.assertEqual(planning.goal_policy({"prompt": message}), "public")
        for message in ("不需要联网", "不要自主联网调研", "无需联网查证", "请勿在网上查资料", "闭卷", "不用网搜"):
            with self.subTest(message=message):
                job = {"prompt": message, "titlePrompt": QUOTE, "researchBoundary": "closed", "agentPhase": "design",
                       "researchVersion": 1, "id": "sample", "mode": "dialog"}
                self.assertEqual(planning.goal_policy(job), "materials")
                self.assertIsNone(planning.status(register(job, PLAN, MATERIAL, ANALYSIS)))
        for message in ("不要联网，但必须引用公开来源", "闭卷，请自主联网研究", "请联网查证，但不要联网"):
            self.assertEqual(planning.goal_policy({"prompt": message}), "conflict")

    def test_unclassified_replies_require_an_actual_request(self):
        job = {"prompt": "请自主联网研究"}
        for reply in (MULTILINE, "请把相关链接\n发给我。", "是否同意在下一阶段\n检索公开资料？",
                      "请提供\n原始来源，否则无法核对。"):
            with self.subTest(reply=reply):
                self.assertTrue(planning.redundant_request(job, {"ready": False, "reply": reply}))
        for reply in ("本轮不联网。\n请确认汇报的受众是谁？", "暂时无法联网，需要决定的是扩大还是暂停？",
                      "本轮不允许联网，请问受众是谁？", "已授权公开检索，请确认方案的决策人。",
                      "后续将检索公开资料。请问这份报告面向谁？", "请提供报告的目标受众和决策场景。"):
            self.assertFalse(planning.redundant_request(job, {"reply": reply}))
        for kind in ("audience", "decision", "scope"):
            self.assertFalse(planning.redundant_request(job, {"clarification": kind, "reply": MULTILINE}))
        self.assertFalse(planning.redundant_request(job, {"ready": True, "reply": MULTILINE}))
        self.assertTrue(planning.redundant_request(job, {"clarification": "sources", "reply": "需澄清。"}))

    def test_preserve_real_questions(self):
        job = {"prompt": "请自主联网研究"}
        self.assertFalse(planning.redundant_request(job, {"reply": "这份报告的受众是谁？"}))
        self.assertFalse(planning.redundant_request(job, {"reply": "请提供决策部门的内部数据。", "clarification": "scope"}))
        self.assertFalse(planning.redundant_request({"prompt": "不需要联网"}, {"reply": "请提供来源。"}))
        self.assertTrue(planning.redundant_request(job, {"reply": "本轮无法联网，请提供链接或允许我检索。"}))


class ResearchGoalReplayTest(P0Harness):
    def test_both_authoring_paths_correct_once_and_keep_valid_clarification(self):
        script = self.root / "offline-goal"
        script.write_text(f"#!{sys.executable}\nmultiline = {MULTILINE!r}\n" + r'''
import json, sys
from pathlib import Path
task = sys.stdin.read()
session = 'session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
config = json.loads(Path('.studio-runtime.json').read_text())
web = next(row['config'] for row in config if row.get('id') == 'tool-web')
assert not web['search'] and not web['fetch']
assert 'nextResearch=' in task
if '--session-id' in sys.argv:
    assert sys.argv[sys.argv.index('--session-id')+1] == session
    assert 'nextResearch=public' in task
    answer = {'reply':'明确试点是否值得扩大，先验证可持续性。', 'ready':True, 'proposal':{
              'kind':'goal', 'decision':'是否扩大试点', 'hypothesis':'留存可能受活动补贴影响'}}
    if Path('tmp/repeat').exists():
        answer = {'reply':multiline, 'ready':False}
elif '多行回放' in task:
    if '再次拒绝' in task:
        Path('tmp/repeat').touch()
    answer = {'reply':multiline, 'ready':False}
elif '缺受众标记' in task:
    answer = {'reply':'报告受众是谁？', 'ready':False, 'clarification':'audience'}
elif 'nextResearch=conflict' in task:
    answer = {'reply':'误判为已就绪', 'ready':True}
else:
    answer = {'reply':'本轮无法联网，请提供原始来源或再次授权联网。','ready':False}
print(json.dumps({'type':'session','sessionId':session}))
print(json.dumps({'type':'final','text':json.dumps(answer)}))
''', encoding="utf-8")
        script.chmod(0o700)
        engine = self.s.engine
        def send(text, authoring="auto", previous=None):
            settings = {"mode": "dialog", "profile": "standard", "ratio": "ppt169", "model": "deepseek-flash",
                        "options": {"imageUsage": ["none"], **({"authoring": authoring} if authoring != "auto" else {})}}
            code, job = self.req("/api/agent-turns", "POST", {"action": "message", "previous": previous,
                                 "settings": settings, "text": text})
            self.assertEqual(code, 201)
            return self.wait(job["id"], timeout=10)
        with (patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "1", "PPT_STUDIO_PYTHON": sys.executable}),
              patch.object(engine, "run", self.real_engine_run), patch.object(engine, "DSH", script),
              patch.object(engine, "JOBS_DIR", self.s.JOBS), patch.object(engine, "TEMPLATES", self.s.TEMPLATES)):
            for authoring in ("auto", "freeform"):
                job = send("请自主联网研究，为负责人准备四页材料，判断是否扩大试点。", authoring)
                self.assertTrue(job.get("approvalReady"), job.get("error"))
                self.assertEqual(sum(1 for i in job["activity"] if i["code"] == "repair_started"), 1)
                self.assertNotIn("researchSummary", job)
                replay = send("请自主联网研究。多行回放", authoring)
                self.assertTrue(replay.get("approvalReady"), replay.get("error"))
                self.assertEqual(sum(i["code"] == "repair_started" for i in replay["activity"]), 1)
            rejected = send("请自主联网研究。多行回放，再次拒绝")
            self.assertFalse(rejected["approvalReady"])
            self.assertEqual(rejected["message"], MULTILINE)
            self.assertEqual(sum(i["code"] == "repair_started" for i in rejected["activity"]), 1)
            missing = send("请在网上查资料，缺受众标记。")
            self.assertFalse(missing["approvalReady"])
            self.assertEqual(missing["message"], "报告受众是谁？")
            conflict = send("闭卷，请自主联网调研这个课题")
            self.assertFalse(conflict["approvalReady"])
            self.assertIn("闭卷", conflict["message"])
            resolved = send("请自主联网研究。", previous=conflict["id"])
            self.assertTrue(resolved["approvalReady"])
