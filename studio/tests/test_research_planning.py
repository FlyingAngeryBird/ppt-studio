"""Research checkpoints, content gates and real Harness round trips against loopback fixtures."""

import copy
import http.server
import ipaddress
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from _p0_harness import P0Harness, STUDIO
from design_system import blueprint
from engine_core import task_proxy
from sources import research_plan as planning
from test_blueprint import example_blueprint
from test_topic_research import receipt

GOAL = {"decision": "是否扩大试点", "hypothesis": "续费可能覆盖成本"}
QUOTE = "试点台账记载本期续费率为 80%。"
QUESTION = {"question": "试点续费率", "impact": "是否扩大验证", "critical": True, "sources": 1}
PLAN = {"op": "plan", "route": "materials", "questions": [QUESTION]}
MATERIAL = {"op": "evidence", "q": "Q1", "source": "conversation", "claim": QUOTE, "excerpt": QUOTE,
            "publisher": "试点团队", "scope": "到期客户数", "period": "本期"}
ANALYSIS = {"op": "analyse", "kind": "inference", "q": "Q1", "refs": ["M001"],
            "finding": "续费表现可支持下一轮试点", "reason": "留存客户有重复支付意愿",
            "alternative": "可能由短期促销推动", "limit": "样本仅覆盖一家试点", "action": "先验证去除折扣后的留存"}
LINK = {"questions": ["Q1"], "notes": "核对促销结束后的结果"}
ANSWER = {"ready": True, "reply": "建议开展有限验证", "story": "先验证留存，再决定是否扩大",
          "pageLinks": [LINK], "proposal": {"kind": "design", "summary": "验证留存",
          "outline": [{"page": 1, "title": "续费表现支持小范围试点", "focus": "限制样本外推",
                       "evidence": "M001 台账记录", "carrier": "数据对照"}]}}


def web(q="Q1", quote=QUOTE, publisher="primary", angle="primary"):
    raw = receipt(quote, gap=q, url=f"https://{publisher}.example/report")
    return {**MATERIAL, "q": q, "claim": quote, "excerpt": quote, "publisher": publisher,
            "web": {"receipt": json.dumps(raw), "angle": angle}}


def register(job, *items):
    for item in items:
        update = planning.checkpoint(job, item, {}, {"searching": 0, "fetching": 0})
        job = {**job, **update}
    return job


def handoff(job, answer=ANSWER):
    return planning.handoff(job, answer, answer["proposal"])


class ResearchPlanTest(unittest.TestCase):
    job = {"id": "turn", "agentPhase": "design", "mode": "dialog", "researchVersion": 1,
           "titlePrompt": QUOTE, "goal": "扩大试点", "researchGoal": GOAL}

    def test_closed_and_requested_public_evidence(self):
        closed = {**self.job, "researchBoundary": "closed"}
        with self.assertRaises(ValueError):
            register(closed, {**PLAN, "route": "targeted"})
        job = register(closed, PLAN, MATERIAL, ANALYSIS)
        self.assertIsNone(planning.status(job))
        self.assertIsNone(planning.projected(job))
        self.assertTrue(handoff(job)["pages"])
        with self.assertRaises(ValueError):
            register(job, web())
        public = {**self.job, "prompt": "请引用公开来源。"}
        with self.assertRaises(ValueError):
            register(public, PLAN)
        focused = register(public, {**PLAN, "route": "targeted"},
                           {"op": "focus", "q": "Q1", "query": "public evidence", "angle": "primary"},
                           MATERIAL, ANALYSIS)
        self.assertIn("公开", planning.status(focused))

    def test_four_of_eight_preserves_partial_results_and_locks_requirements(self):
        questions = [{**QUESTION, "question": f"决策指标{i}", "critical": i < 7} for i in range(8)]
        plan = {**PLAN, "route": "comprehensive", "questions": questions}
        job = register(self.job, plan)
        self.assertEqual(planning.limits(job["researchPlan"])["searching"], 9)
        for i in range(1, 5):
            job = register(job, web(f"Q{i}", f"试点观测到第{i}项结果为实际留存。", f"office{i}",
                                    "counter" if i == 4 else "primary"),
                           {**ANALYSIS, "q": f"Q{i}", "refs": [f"F{i:03}"]})
        self.assertIn("决策指标4", planning.status(job))
        self.assertEqual(len(job["research"]["facts"]), 4)
        self.assertEqual(len(job["researchPlan"]["analyses"]), 4)
        with self.assertRaises(ValueError):
            register(job, {"op": "exclude", "q": "Q5", "reason": "未查到"})
        with self.assertRaises(ValueError):
            register({**job, "id": "next"}, {**plan, "questions": questions[:4]})
        self.assertEqual(len(register({**job, "id": "next"}, plan)["research"]["facts"]), 4)

    def test_duplicate_conflict_independence_and_cross_question_invalidation(self):
        plan = {**PLAN, "route": "comprehensive", "questions": [QUESTION, {**QUESTION, "question": "成本"}]}
        job = register(self.job, plan, web(), web("Q2", "本期运营费用实际为 5 万元。", "second", "counter"),
                       {**ANALYSIS, "refs": ["F001"]}, {**ANALYSIS, "q": "Q2", "refs": ["F002", "F001"]})
        self.assertIsNone(planning.status(job))
        with self.assertRaises(ValueError):
            register(job, web())
        with self.assertRaises(ValueError):
            register(job, web(quote=QUOTE, publisher="mirror"))
        job = register(job, {**web(quote="本期真实留存客户占比仅 70%。", publisher="audit"), "conflict": "样本范围不同"})
        self.assertEqual(job["researchPlan"]["analyses"], {})
        with self.assertRaises(ValueError):
            register(job, {**ANALYSIS, "refs": ["F001"]})
        with self.assertRaises(ValueError):
            register(job, {**ANALYSIS, "refs": ["F001", "F003"]})
        revised = register(job, {**ANALYSIS, "refs": ["F001", "F003"], "resolution": "分列样本"})
        self.assertIn("Q1", revised["researchPlan"]["analyses"])

    def test_exclusions_and_cover_do_not_weaken_content_evidence(self):
        plan = {**PLAN, "route": "targeted", "questions": [QUESTION,
                {**QUESTION, "question": "竞争者利润", "critical": False}]}
        job = register(self.job, plan, web(), web("Q2", "竞争者利润仍未按季披露。", "peer"),
                       {**ANALYSIS, "refs": ["F001"]}, {"op": "exclude", "q": "Q2", "reason": "口径不可比"})
        facts = planning.projected(job)["facts"]
        self.assertEqual([f["fact_id"] for f in facts], ["F001"])
        raw = example_blueprint()
        for i, section in enumerate(raw["sections"]):
            section["slides"][0]["blocks"][0]["evidence"] = [{"id": "F001", "role": "context" if i else "primary"}]
        raw["sections"][0]["slides"].insert(0, {"layout": "cover-image", "title": "统一记录让复核有共同依据",
                                               "lead": "用实际台账说明后续步骤。"})
        deck = blueprint.deck_blueprint(raw, facts=facts, require_evidence=True)
        answer = {**ANSWER, "proposal": {"kind": "design", "blueprint": deck}, "pageLinks": [LINK] * 4}
        self.assertEqual(len(handoff(job, answer)["pages"]), 4)
        self.assertTrue(handoff(job, {**answer, "story": "对比 Q1 和 Q4 的增速"}))
        projected = {**job, "research": planning.projected(job)}
        fresh = register(projected, web("Q2", "竞品本年度盈利增幅达到 12%。", "fresh"))
        self.assertEqual(fresh["research"]["facts"][-1]["fact_id"], "F003")
        for modified in ({**answer, "story": "竞争者利润 F002"}, {**answer, "story": "F999"},
                         {**answer, "pageLinks": [{**LINK, "notes": "Q2"}] + [LINK] * 3}):
            with self.assertRaises(ValueError):
                handoff(job, modified)
        invalid = copy.deepcopy(answer)
        invalid["proposal"]["blueprint"]["sections"][0]["slides"][1]["blocks"][0]["evidence"] = []
        with self.assertRaises(ValueError):
            handoff(job, invalid)


class ResearchPlanningHTTPTest(P0Harness):
    @unittest.skipUnless(sys.platform == "darwin", "Uses the macOS task proxy")
    def test_installed_harness_batch_failure_recovery_and_freeform_confirmation(self):
        queries, fetched, messages = [], [], []
        step = 0
        route = {**PLAN, "route": "targeted"}

        class Completion(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def send(self, data, kind):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                fetched.append(self.path)
                self.send(QUOTE.encode(), "text/plain; charset=utf-8")

            def do_POST(self):
                nonlocal step
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/search/messages":
                    queries.append(self.path)
                    result = {"content": [{"type": "web_search_tool_result", "content": [
                        {"type": "web_search_result", "title": "Metrics", "url": url, "snippet": "summary only"}]}]}
                    self.send(json.dumps(result).encode(), "application/json")
                    return
                messages.append([m["content"] for m in request["messages"] if m["role"] == "tool"])
                step += 1
                response = {"role": "assistant"}
                def call(name, args):
                    response["tool_calls"] = [{"index": 0, "id": f"op-{step}", "type": "function",
                                               "function": {"name": name, "arguments": json.dumps(args)}}]
                if step == 1:
                    response["content"] = json.dumps({"reply": "决定是否扩大试点", "ready": True,
                                                      "proposal": {"kind": "goal", **GOAL, "intent": "评估"}})
                elif step == 2:
                    call("studio_plan_research", {"items": [route, {"op": "focus", "q": "Q1",
                         "query": "retention benchmark", "angle": "primary"}]})
                elif step == 3:
                    call("web_search", {"queries": ["retention benchmark"]})
                elif step == 4:
                    call("web_fetch", {"url": url})
                elif step == 5:
                    item = {**MATERIAL, "source_url": url, "source_title": "Metrics"}
                    call("studio_plan_research", {"items": [{**item, "excerpt": "summary only"}, item,
                                                          {**ANALYSIS, "refs": ["F001"]}]})
                else:
                    response["content"] = json.dumps(ANSWER, ensure_ascii=False).replace("M001", "F001")
                reason = "tool_calls" if "tool_calls" in response else "stop"
                data = "".join("data: " + json.dumps({"id": "offline", "object": "chat.completion.chunk",
                               "model": "stub", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
                               + "\n\n" for delta, finish in ((response, None), ({}, reason)))
                self.send((data + "data: [DONE]\n\n").encode(), "text/event-stream")

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Completion)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_port
        base = f"http://fixture.studio.example:{port}"
        url = base + "/report"
        public = ipaddress.ip_address("93.184.216.34")

        def resolve(host, target_port, *_args):
            self.assertEqual((host, target_port), ("fixture.studio.example", port))
            return (public,)

        def dial(proxy, address, target_port):
            self.assertEqual((proxy, address, target_port), (None, public, port))
            return socket.create_connection(("127.0.0.1", port), timeout=4)

        home = self.root / "fixture-home"
        home.mkdir()
        provider = {"apiKeyEnv": "DEEPSEEK_API_KEY", "api": "openai-completions", "baseURL": base + "/v1",
                    "models": [{"id": "stub", "name": "Stub", "input": ["text"], "contextWindow": 65536, "maxTokens": 8192}]}
        (home / "cordis.patch.yml").write_text(json.dumps([
            {"id": "llm-pi-ai", "config": {"providers": {"local-study": provider}}},
            {"id": "agent-default-model", "config": {"provider": "local-study", "model": "stub"}},
            {"id": "web", "config": {"searchProvider": "deepseek-official", "fetchProvider": "http"}},
            {"id": "web-search-deepseek", "config": {"baseURL": base + "/search"}},
        ]), encoding="utf-8")
        env = {"PPT_STUDIO_DSH_HOME": str(home), "PPT_STUDIO_PYTHON": sys.executable,
               "DEEPSEEK_API_KEY": "offline-protocol-placeholder", "PPT_STUDIO_RESEARCH_PLANNING": "1"}
        engine = self.s.engine
        models = {**engine.MODEL_SELECTIONS, "deepseek-flash": {"provider": "local-study", "model": "stub"}}
        with (patch.object(engine, "run", self.real_engine_run), patch.object(engine, "JOBS_DIR", self.s.JOBS),
              patch.object(engine, "TEMPLATES", self.s.TEMPLATES), patch.object(engine, "MODEL_SELECTIONS", models),
              patch.dict(os.environ, env),
              patch.object(task_proxy.Route, "from_environment", return_value=task_proxy.Route(None, None, (), False)),
              patch.object(task_proxy, "_public_addresses", side_effect=resolve),
              patch.object(task_proxy, "_connect", side_effect=dial)):
            code, goal = self.req("/api/agent-turns", "POST", {"action": "message", "text": "请引用公开来源评估续费",
                "settings": {"mode": "dialog", "profile": "standard", "ratio": "ppt169", "model": "deepseek-flash",
                             "options": {"authoring": "freeform", "imageUsage": ["none"]}}})
            self.assertEqual(code, 201)
            self.assertTrue(self.wait(goal["id"], timeout=30).get("approvalReady"))
            code, item = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
            self.assertEqual(code, 201)
            result = self.wait(item["id"], timeout=40)
            self.assertTrue(result.get("approvalReady"), (result.get("message"), result.get("state"), messages[-1:]))
            self.assertEqual((len(queries), fetched, step), (1, ["/report"], 6))
            self.assertIn("Fetch the original", str(messages[-1]))
            self.assertEqual(result["researchSummary"]["facts"], 1)
            self.assertNotIn("researchPlan", result)
            self.assertEqual(self.s.JOBS_STATE[item["id"]]["researchPlan"]["pages"][0]["refs"], ["F001"])

    def test_partial_plan_supplement_reuse_and_confirmation(self):
        second = "试点本期推广成本为 12 万元。"
        plan = {**PLAN, "questions": [QUESTION, {**QUESTION, "question": "推广成本"}]}
        deck = example_blueprint()
        answer = {**ANSWER, "proposal": {"kind": "design", "blueprint": deck},
                  "pageLinks": [{**LINK, "questions": ["Q1", "Q2"]}] * 3}
        script = self.root / "local-planning"
        items = [plan, MATERIAL, ANALYSIS]
        supplement = [plan, {**MATERIAL, "q": "Q2", "claim": second, "excerpt": second},
                      {**ANALYSIS, "q": "Q2", "refs": ["M002"], "finding": "需要验证推广效率"}]
        script.write_text(f"#!{sys.executable}\n" +
                          f"answer, items, supplement, goal = {answer!r}, {items!r}, {supplement!r}, {GOAL!r}\n" + r'''
import json, sys, secrets, time
from pathlib import Path
task = sys.stdin.read()
def emit(**event):
    print(json.dumps(event), flush=True)
emit(type="session", sessionId="session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
config = json.loads(Path(".studio-runtime.json").read_text())
private = [o for o in config if o.get("id") == "web-deepseek-api"]
if "本轮确认制作目标" in task:
    assert not private and "coreMessage" not in task
    answer = {"reply":"确认试点目的","ready":True,"proposal":{"kind":"goal", **goal}}
elif "为什么按这三页安排" in task:
    answer = {"reply":"按决策需要分成三页","ready":True,"reuseProposal":True}
else:
    assert private[0]["config"]["sendOriginalQuestion"] is False
    assert "studio_record_research" not in task
    for item in (supplement if "12 万元" in task else items):
        token = secrets.token_hex(16)
        emit(type="studio_research_receipt", token=token, receipt=json.dumps(item))
        path = Path(".studio-inputs/research") / (token + ".json")
        for _ in range(300):
            if path.exists():
                break
            time.sleep(.02)
        if "error" in json.loads(path.read_text()):
            raise ValueError("checkpoint rejected")
emit(type="final", text=json.dumps(answer))
''', encoding="utf-8")
        script.chmod(0o700)
        def turn(action="message", expected=201, **values):
            code, result = self.req("/api/agent-turns", "POST", {"action": action, **values})
            self.assertEqual(code, expected)
            if expected == 201:
                return self.wait(result["id"], timeout=15)
        engine = self.s.engine
        with (patch.dict(os.environ, {"PPT_STUDIO_RESEARCH_PLANNING": "1", "PPT_STUDIO_PYTHON": sys.executable}),
              patch.object(engine, "run", self.real_engine_run), patch.object(engine, "DSH", script),
              patch.object(engine, "JOBS_DIR", self.s.JOBS), patch.object(engine, "TEMPLATES", self.s.TEMPLATES)):
            goal = turn(text=QUOTE, settings={"mode": "dialog", "profile": "standard", "ratio": "ppt169",
                       "model": "deepseek-flash", "options": {"imageUsage": ["none"]}})
            self.assertTrue(goal.get("approvalReady"), goal.get("error"))
            initial = turn("confirm", previous=goal["id"])
            self.assertFalse(initial["approvalReady"])
            self.assertNotIn("推广成本", initial["message"])
            status, detail = self.req(f"/api/conversations/{goal['id']}/research/{initial['id']}")
            self.assertEqual(status, 200)
            self.assertEqual(detail["questions"]["Q2"]["question"], "推广成本")
            turn("confirm", previous=initial["id"], expected=400)
            self.assertIn("M001", self.s.JOBS_STATE[initial["id"]]["researchPlan"]["evidence"])
            work = self.s.JOBS / initial["id"] / "run"
            deadline = time.monotonic() + 3
            while work.exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertFalse(work.exists())
            final = turn(text=second, previous=initial["id"])
            self.assertTrue(final.get("approvalReady"), (final.get("message"), final.get("error")))
            saved = self.s.JOBS_STATE[final["id"]]["researchPlan"]
            self.assertEqual(set(saved["evidence"]), {"M001", "M002"})
            follow = turn(text="为什么按这三页安排？请沿用原方案。", previous=final["id"])
            self.assertTrue(follow.get("approvalReady"), follow.get("message"))
            self.assertEqual(follow["proposal"], final["proposal"])
            self.assertEqual(self.s.JOBS_STATE[follow["id"]]["researchPlan"], saved)
            turn("confirm", previous=follow["id"], confirmed={"extraNote": "尝试引用 F333"}, expected=400)
            with patch.object(engine, "run", self.run_engine):
                output = turn("confirm", previous=follow["id"])
                self.assertEqual(output["state"], "done")
                reset = turn(text="改成闭卷，只允许用户提供的材料。", previous=output["id"])
                raw = self.s.JOBS_STATE[reset["id"]]
                self.assertEqual(raw["context"], [])
                self.assertNotIn("researchPlan", raw)
                self.assertIsNone(raw["delivery"])


class PlanningPolicyTest(unittest.TestCase):
    def test_shared_results_associate_each_question_and_only_observed_angles(self):
        policy = (STUDIO.parent / "engine/policies/studio-topic-research.mjs").as_uri()
        code = r'''
import assert from 'node:assert/strict'
const {createResearchPolicy} = await import(process.argv[1])
for (const order of [[1,2], [2,1]]) {
  const p = createResearchPolicy({mode:'research', planning:true})
  const urls = ['https://one.example/result', 'https://two.example/result']
  const search = i => ({name:'web_search', arguments:{queries:['trial ' + i]}})
  const fetch = url => ({name:'web_fetch', arguments:{url}})
  assert.ok(p.decide(search(1)))
  assert.ok(p.decide(fetch(urls[0])))
  for (const i of [1,2]) {
    const focus = {q:'Q'+i, query:'trial '+i, angle:i === 1 ? 'primary' : 'counter'}
    p.authorize({focus, pending:['Q1','Q2']})
    assert.equal(p.decide(search(i)), null)
    p.begin(search(i))
  }
  for (const i of order) p.observe(search(i), {meta:{sources:urls.map(url => ({url}))}})
  const excerpt = 'These are the measured results in the trial.'
  for (const url of urls) {
    assert.equal(p.decide(fetch(url)), null)
    p.begin(fetch(url))
    p.observe(fetch(url), {meta:{url,statusCode:200},content:[{type:'text',text:'#\n\nnotice\n\n'+excerpt}]})
    const row = {op:'evidence', q:'Q1', claim:excerpt, excerpt, source_title:'Study', source_url:url}
    assert.equal(p.operation(row).web.angle, 'primary')
    assert.equal(p.operation({...row, q:'Q2'}).web.angle, 'counter')
    for (const bad of [{angle:'counter'}, {q:'Q3'}, {excerpt:'summary only'}, {web:{}}, {receipt:'fake'}])
      assert.throws(() => p.operation({...row,...bad}))
  }
}
'''
        subprocess.run(["node", "--input-type=module", "-e", code, policy], check=True)
