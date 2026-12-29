"""Conversation, live activity and source-archive checks through Studio's HTTP routes."""

import json
import os
import sys
import urllib.request
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from _p0_harness import P0Harness
from test_topic_research import receipt, sufficient


class TopicResearchIntegrationTest(P0Harness):
    def test_confirmable_proposal_tracks_registered_basis_and_survives_followup(self):
        quote = "试点修复率 87%，以此编制汇报。"
        confirmed = "确认指标：正式修复率 92%。"
        fabricated = "未确认草案写成修复率 99%。"

        def supplied(excerpt):
            return sufficient({"kind": "provided", "source": "conversation", "excerpt": excerpt,
                               "reason": "方案只解释给定的试点数据与行动。"})

        samples = {
            "provided": supplied(quote),
            "confirmed": supplied(confirmed),
            "fabricated": supplied(fabricated),
            "fictional": sufficient({"kind": "no_external_facts", "scope": "fictional", "source": "conversation",
                                    "excerpt": "虚构团队练习，只需故事板。", "reason": "虚构团队练习只要故事板，不引用现实事实。"}),
            "unresolved": {**receipt(), "facts": [], "gaps": [{"gap": "市场规模", "status": "unresolved"}]},
        }
        script = self.root / "basis-fixture"
        script.write_text(f"#!{sys.executable}\n" + f"samples = {samples!r}\n" + r'''
import json
import sys

def emit(**event):
    print(json.dumps(event), flush=True)

task = sys.stdin.read()
emit(type='session', sessionId='session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee')
if 'Strategist Stage 1' in task:
    reply = '未确认草案写成修复率 99%。' if '模型猜测标记' in task else '目标待确认。'
    answer = {'reply': reply, 'ready': True}
else:
    answer = {'reply': '基于材料的逐页安排。', 'ready': True, 'proposal': {'kind': 'design', 'summary': '报告初稿',
              'directions': [{'id': 'd1', 'name': '方向一'}], 'outline': [{'page': 1, 'title': '结果与后续'}]}}
    if '模型猜测标记' in task:
        result = samples['fabricated']
    elif '正式修复率 92%' in task:
        result = samples['confirmed']
    elif '虚构团队练习' in task:
        result = samples['fictional']
    elif '真缺口标记' in task:
        result = samples['unresolved']
    else:
        result = samples['provided']
    if '无回执标记' in task:
        answer['research'] = result  # A final answer cannot stand in for the registered tool result.
    else:
        emit(type='tool_call', tool='studio_record_research', callId='research')
        emit(type='tool_result', callId='research', status='completed', result=json.dumps(result))
    if '为什么按现有结构组织' in task:
        answer = {'reply': '因为它先交代结果，再引出下一步。', 'ready': True, 'reuseProposal': True}
emit(type='final', text=json.dumps(answer))
''', encoding="utf-8")
        script.chmod(0o700)
        self.s.TEMPLATES.mkdir(parents=True)
        produced = []

        def run(job, emit, cancellation):
            if job.get("agentPhase") == "produce":
                produced.append(job)
                self.run_engine(job, emit, cancellation)
            else:
                self.real_engine_run(job, emit, cancellation)

        def turn(action, *, previous=None, text=None, confirmed_fields=None, status=201):
            payload = {"action": action, "previous": previous, "text": text, "confirmed": confirmed_fields}
            if previous is None:
                payload["settings"] = {"mode": "dialog", "profile": "standard", "ratio": "ppt169",
                                       "model": "deepseek-flash", "options": {"speakerNotes": False, "authoring": "freeform"}}
            response, job = self.req("/api/agent-turns", "POST", payload)
            self.assertEqual(response, status, job)
            return self.wait(job["id"], timeout=15) if status == 201 else job

        with ExitStack() as stack:
            for attr, value in {"run": run, "DSH": script, "JOBS_DIR": self.s.JOBS, "TEMPLATES": self.s.TEMPLATES}.items():
                stack.enter_context(patch.object(self.s.engine, attr, value))
            stack.enter_context(patch.dict(os.environ, {"PPT_STUDIO_PYTHON": sys.executable}))
            goal = turn("message", text=quote)
            design = turn("confirm", previous=goal["id"])
            self.assertTrue(design["approvalReady"], design)
            self.assertEqual(design["researchSummary"]["facts"], 0)
            followup = turn("message", previous=design["id"], text="为什么按现有结构组织？")
            self.assertTrue(followup["approvalReady"], followup)
            self.assertEqual(followup["proposal"], design["proposal"])
            _, conversation = self.req(f"/api/conversations/{goal['id']}")
            self.assertEqual(conversation["latest"]["proposal"], design["proposal"])
            self.assertIn("因为它先交代结果", conversation["turns"][-1]["text"])
            production = turn("confirm", previous=followup["id"])
            self.assertEqual(production["state"], "done")
            self.assertEqual(produced[0]["approved"], design["message"])

            declared = turn("message", text="整理待确认数据并安排汇报。")
            supplied_card = turn("confirm", previous=declared["id"], confirmed_fields={"coreMessage": confirmed})
            self.assertTrue(supplied_card["approvalReady"], supplied_card)
            fictional = turn("message", text="虚构团队练习，只需故事板。")
            self.assertTrue(turn("confirm", previous=fictional["id"])["approvalReady"])

            for rejected in ("模型猜测标记", "真缺口标记", "无回执标记\n" + "补充描述，不给实际事实。" * 32):
                with self.subTest(rejected=rejected[:10]):
                    start = turn("message", text=rejected)
                    refused = turn("confirm", previous=start["id"])
                    self.assertFalse(refused["approvalReady"], refused)
                    self.assertNotIn("proposal", refused)
                    turn("confirm", previous=refused["id"], status=400)

    def test_design_persists_facts_and_produce_retry_reuses_both_sources(self):
        first = receipt()
        second = receipt("The second measurement is 21%.", gap="Second measurement", url="https://example.org/new")
        second["queries"] = ["second measurement authority"]
        unavailable = {**first, "outcome": "unavailable", "facts": [], "queries": [],
                       "gaps": [{"gap": "Measurement", "status": "unresolved"}]}
        script = self.root / "fixture-harness"
        script.write_text(f"#!{sys.executable}\n" + f"samples = {repr([first, second, unavailable])}\n" + r'''
import json
import sys
import time
from pathlib import Path

def emit(**event):
    print(json.dumps(event), flush=True)

task = sys.stdin.read()
patch = json.loads(Path('.studio-runtime.json').read_text())
tools = next(row['config'] for row in patch if row.get('id') == 'tool-web')
closed = '本会话采用闭卷资料边界' in task
session = 'session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
emit(type='session', sessionId=session)
if 'Strategist Stage 1' in task:
    assert tools['fetch'] is False and tools['search'] is not closed
    if not closed:
        emit(type='studio_research_action', action='searching')
    emit(type='final', text=json.dumps({'reply': 'Goal', 'ready': True}))
elif 'Strategist Stage 2' in task:
    answer = {'reply': 'Outline', 'ready': True, 'proposal': {'kind': 'design', 'summary': 'Outline',
              'directions': [{'id': 'd1', 'name': 'Direction'}], 'outline': [{'page': 1, 'title': 'Measured result'}]}}
    assert tools['fetch'] is not closed and tools['search'] is not closed
    if not closed:
        time.sleep(.1)
        emit(type='studio_research_action', action='searching')
        emit(type='studio_research_action', action='fetching')
        existing = list(Path('tmp/research').glob('*.facts.json'))
        if existing:
            assert json.loads(existing[0].read_text())['facts'][0]['fact_id'] == 'F001'
        nested = 'no external source' in task
        result = samples[2] if nested else samples[1] if existing else samples[0]
        emit(type='tool_call', tool='studio_record_research', callId='research')
        emit(type='tool_result', callId='research', status='completed', result=json.dumps(result))
    emit(type='final', text=json.dumps(answer))
else:
    book = list(Path('projects').glob('*/sources/*.facts.json'))
    if not book:
        book = list(Path('tmp/research').glob('*.facts.json'))
    assert len(book) == 1
    assert [row['fact_id'] for row in json.loads(book[0].read_text())['facts']] == ['F001', 'F002']
    if not Path('projects').exists() or not any(Path('projects').iterdir()):
        raise AssertionError('Fixture expects Studio to initialize the project.')
    emit(type='final', text='Ready to finish')
''', encoding="utf-8")
        script.chmod(0o700)
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        archives = []

        def finish_deck(_job, project, *_args, **_kwargs):
            manifest, = (project / "sources").glob("*.facts.json")
            archive = json.loads(manifest.read_text())
            archives.append(archive)
            if len(archives) == 1:
                raise ValueError("fixture: export interrupted")
            return self.s.ROOT / self.create_deck(project.name, "Measured result", base=project.parent,
                                                 canvas=(1280, 720))

        def turn(action, previous=None, text=None, settings=None):
            payload = {"action": action, "previous": previous, "text": text}
            if not previous:
                payload["settings"] = {"mode": "dialog", "profile": "standard", "ratio": "ppt169",
                                       "model": "deepseek-flash", "options": {"speakerNotes": False, "authoring": "freeform"}, **(settings or {})}
            status, result = self.req("/api/agent-turns", "POST", payload)
            self.assertEqual(status, 201, result)
            return result["id"]

        def history(jid):
            url = f"http://127.0.0.1:{self.http.server_port}/api/jobs/{jid}/events"
            with urllib.request.urlopen(url, timeout=8) as stream:
                snapshots = [json.loads(line[6:]) for line in stream if line.startswith(b"data: ")]
            self.assertTrue(snapshots)
            return snapshots

        engine = self.s.engine
        engine_tool = engine._run_job_tool

        def run_tool(jid, cancelled, command, *args, **kwargs):
            if not Path(command[0]).exists():
                command = [sys.executable, *command[1:]]
            return engine_tool(jid, cancelled, command, *args, **kwargs)

        with ExitStack() as stack:
            for attr, value in {"run": self.real_engine_run, "DSH": script, "JOBS_DIR": self.s.JOBS,
                                "TEMPLATES": self.s.TEMPLATES, "_run_job_tool": run_tool}.items():
                stack.enter_context(patch.object(engine, attr, value))
            stack.enter_context(patch.object(self.s.production, "finish", side_effect=finish_deck))
            stack.enter_context(patch.dict(os.environ, {"PPT_STUDIO_PYTHON": sys.executable}))
            goal = turn("message", text="First measurement")
            self.assertEqual(self.wait(goal, timeout=12)["state"], "done")
            self.assertFalse(self.s.JOBS_STATE[goal].get("research"))
            design = turn("confirm", goal)
            updates = history(design)
            self.assertTrue(any("正在检索资料" in row["stage"] for row in updates), updates)
            self.assertTrue(any("正在读取网页资料" in row["stage"] for row in updates), updates)
            self.assertEqual(updates[-1]["researchSummary"]["facts"], 1)
            self.assertTrue(updates[-1]["approvalReady"])
            self.assertIsNone(updates[-1]["workspace"])
            self.assertEqual(updates[-1]["artifacts"], {})

            modified = turn("message", design, text="Add the second measurement")
            self.assertEqual(self.wait(modified, timeout=12)["researchSummary"]["facts"], 2)
            _, detail = self.req(f"/api/conversations/{goal}")
            self.assertEqual(detail["latest"]["id"], modified)
            persisted = {row["id"]: row for row in self.s.store.all_jobs(limit=-1)}
            self.assertEqual(len(persisted[modified]["research"]["facts"]), 2)
            self.assertNotIn("research", detail["latest"])

            produce = turn("confirm", modified)
            self.assertEqual(self.wait(produce, timeout=15)["state"], "failed")
            retry = turn("retry", produce)
            self.assertEqual(self.wait(retry, timeout=15)["state"], "done")
            self.assertEqual(archives[0], archives[1])
            self.assertEqual([row["source_url"] for row in archives[1]["facts"]],
                             ["https://example.org/report", "https://example.org/new"])

            held = turn("message", text="no external source available for this topic")
            self.assertEqual(self.wait(held, timeout=12)["state"], "done")
            fail = self.wait(turn("confirm", held), timeout=12)
            self.assertFalse(fail["approvalReady"])
            self.assertEqual(fail["researchSummary"]["facts"], 0)
            self.assertNotIn("proposal", fail)

            narrowed = self.wait(turn("message", fail["id"], text="这轮闭卷，只用用户提供的原文。"), timeout=12)
            self.assertTrue(narrowed["approvalReady"])
            self.assertEqual(narrowed["researchBoundary"], "closed")
            self.assertNotIn("researchSummary", narrowed)
            self.assertFalse({"searching", "fetching"} & {row["code"] for row in narrowed["activity"]})

            closed = turn("message", text="闭卷制作，材料里的数值为 12%", settings={"options": {"researchBoundary": "closed", "authoring": "freeform"}})
            self.assertEqual(self.wait(closed, timeout=12)["state"], "done")
            result = self.wait(turn("confirm", closed), timeout=12)
            self.assertTrue(result["approvalReady"])
            self.assertNotIn("researchSummary", result)
            self.assertFalse({"searching", "fetching"} & {row["code"] for row in result["activity"]})
