"""An installed Harness receives RC2 receipt errors over a loopback model protocol."""

import copy
import http.server
import ipaddress
import json
import os
import shutil
import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from _p0_harness import P0Harness
from engine_core import task_proxy
from test_blueprint import example_blueprint


class ResearchProtocolTest(P0Harness):
    @unittest.skipUnless(sys.platform == "darwin", "The fixture uses the macOS task proxy")
    def test_installed_harness_corrects_invalid_basis_before_native_quick_export(self):
        # Reconstructed from the archived symptoms. No original model payload was retained.
        material = "以下是已复核的内部台账：A 组变动为「－１．５％」，共计 24 条记录。"
        deck = example_blueprint()
        cover = {"layout":"cover-image","title":"统一记录让复核有共同依据",
                 "lead":"用实际台账说明后续步骤。","image":None,"notes":None,
                 "hero":"这是一整句不参与当前图文封面排版的多余装饰性说明文字"}
        deck["sections"][0]["slides"].insert(0, cover)
        deck["sections"][0]["slides"][1]["blocks"][0]["evidence"] = [{"id":"F001","role":"primary"}]
        deck["sections"][1]["slides"][0]["hero"] = None
        basis = {"kind":"no_external_facts","scope":"internal","source":"Conversation","reason":"仅复核已提供台账。"}
        valid = {**basis, "excerpt":'A 组变动为 "-1.5%"， 共计 24 条记录。'}
        invalid = {**valid,"excerpt":valid["excerpt"].replace("-1.5%", "+1.5%")}
        seen, plan_requests, revise_requests, search_requests = [], [], [], []
        evidence = {}
        stage = "quick"
        valid_plan = example_blueprint()
        revised_plan = copy.deepcopy(valid_plan)
        revised_title = "保留区间对照才能发现复核偏差"
        revised_plan["sections"][1]["slides"][0]["title"] = revised_title
        invalid_plan = copy.deepcopy(valid_plan)
        invalid_plan["sections"][0]["slides"][0]["title"] = "逐页核对材料边界与主论点" * 7

        def tool_calls(specs):
            return {"role":"assistant","tool_calls":[{"index":i,"id":call_id,"type":"function",
                    "function":{"name":name,"arguments":json.dumps(args)}}
                    for i, (call_id, name, args) in enumerate(specs)]}

        def receipt_args(answer):
            return {"outcome":"sufficient","topic":"台账复核","baseline":"既有记录",
                    "gaps":[],"facts":[],"basis":answer}

        def plan_reply(plan):
            return {"role":"assistant","content":json.dumps({"reply":"章与页的复核方案。","ready":True,
                    "proposal":{"kind":"design","blueprint":plan}}, ensure_ascii=False)}

        class Completion(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/search/messages":
                    search_requests.append(request["messages"][0]["content"][0]["text"])
                    data = b'{"error":{"message":"offline search reply"}}'
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                tools = [item for item in request.get("messages", []) if item.get("role") == "tool"]
                if stage == "quick":
                    seen.append(request)
                    i = len(seen)
                    if i <= 2:
                        arguments = receipt_args(invalid if i == 1 else valid)
                        response = tool_calls([(f"receipt-{i}","studio_record_research",arguments)])
                    else:
                        evidence.update(toolReplies=tools)
                        response = {"role":"assistant","content":json.dumps(deck, ensure_ascii=False)}
                elif stage == "plan":
                    plan_requests.append(request)
                    i = len(plan_requests)
                    if i == 1:
                        response = {"role":"assistant","content":json.dumps({"reply":"确认目标","ready":True})}
                    elif i == 2:
                        response = tool_calls([(f"search-{j}","web_search",{"queries":[f"offline query {j}"]})
                                               for j in range(1,5)])
                    elif i == 3:
                        response = tool_calls([("plan-receipt","studio_record_research",receipt_args(valid))])
                    elif i == 4:
                        response = plan_reply(invalid_plan)
                    elif i == 5:
                        response = tool_calls([("denied-search","web_search",{"queries":["offline query 5"]})])
                    else:
                        evidence.update(planToolReplies=tools)
                        response = plan_reply(valid_plan)
                else:
                    revise_requests.append(request)
                    i = len(revise_requests)
                    if i == 1:
                        response = tool_calls([("revise-receipt","studio_record_research",receipt_args(valid))])
                    else:
                        response = plan_reply(invalid_plan if i == 2 else revised_plan)
                reason = "tool_calls" if "tool_calls" in response else "stop"
                chunks = [
                    {"id":f"offline-rc2-{i}","object":"chat.completion.chunk","model":"stub","choices":[{"index":0,
                        "delta":delta,"finish_reason":finish}]}
                    for delta, finish in ((response,None), ({},reason))
                ]
                data = ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type","text/event-stream")
                self.send_header("Content-Length",str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Completion)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        port = server.server_port
        public = ipaddress.ip_address("93.184.216.34")

        def resolve(host, target_port, _fallback):
            if (host, target_port) != ("fixture.studio.example", port):
                raise AssertionError(f"Unexpected offline fixture route: {host}")
            return (public,)

        def dial(proxy, address, target_port):
            if (proxy, address, target_port) != (None, public, port):
                raise AssertionError("Only the local protocol fixture is authorized.")
            return socket.create_connection(("127.0.0.1", port), timeout=4)

        try:
            home = self.root / "fixture-home"
            home.mkdir()
            provider = {"apiKeyEnv":"DEEPSEEK_API_KEY","api":"openai-completions",
                        "baseURL":f"http://fixture.studio.example:{port}/v1",
                        "models":[{"id":"stub","name":"Stub","input":["text"],"contextWindow":32768,"maxTokens":8192}]}
            (home / "cordis.patch.yml").write_text(json.dumps([
                {"id":"llm-pi-ai","config":{"providers":{"local-rc2":provider}}},
                {"id":"agent-default-model","config":{"provider":"local-rc2","model":"stub"}},
                {"id":"web","config":{"searchProvider":"deepseek-official"}},
                {"id":"web-search-deepseek","config":{"baseURL":f"http://fixture.studio.example:{port}/search"}},
            ]), encoding="utf-8")
            env = {"PPT_STUDIO_DSH_HOME":str(home), "PPT_STUDIO_PYTHON":sys.executable,
                   "DEEPSEEK_API_KEY":"offline-protocol-placeholder"}
            engine = self.s.engine
            models = {**engine.MODEL_SELECTIONS, "deepseek-flash":{"provider":"local-rc2","model":"stub"}}
            with (patch.object(engine, "run", self.real_engine_run),
                  patch.object(engine, "DSH", engine.ROOT / "engine/dsh.sh"),
                  patch.object(engine, "JOBS_DIR", self.s.JOBS), patch.object(engine, "PROJECTS", self.s.PROJECTS),
                  patch.object(engine, "TEMPLATES", self.s.TEMPLATES),
                  patch.object(engine, "MODEL_SELECTIONS", models),
                  patch.dict(os.environ, env),
                  patch.object(task_proxy.Route, "from_environment", return_value=task_proxy.Route(None,None,(),False)),
                  patch.object(task_proxy, "_public_addresses", side_effect=resolve),
                  patch.object(task_proxy, "_connect", side_effect=dial)):
                jid = self.task(material, mode="dialog", model="deepseek-flash", ratio="ppt169", pages=4,
                                options={"imageUsage":["none"], "speakerNotes":True, "animations":"none"})
                job = self.wait(jid, timeout=55)
                stage = "plan"
                code, goal = self.req("/api/agent-turns", "POST", {"action":"message","text":material,
                    "settings":{"mode":"dialog","profile":"standard","ratio":"ppt169","pages":3,
                                "model":"deepseek-flash","options":{"imageUsage":["none"]}}})
                self.assertEqual(code, 201, goal)
                self.assertTrue(self.wait(goal["id"], timeout=45)["approvalReady"])
                code, design = self.req("/api/agent-turns", "POST", {"action":"confirm","previous":goal["id"]})
                self.assertEqual(code, 201, design)
                planned = self.wait(design["id"], timeout=55)
                self.assertTrue(planned["approvalReady"], planned)
                code, production = self.req("/api/agent-turns", "POST", {"action":"confirm","previous":design["id"]})
                self.assertEqual(code, 201, production)
                produced = self.wait(production["id"], timeout=55)
                self.assertIn("download", produced["actions"], produced)
                stage = "revise"
                code, revision = self.req("/api/agent-turns", "POST", {"action":"message","previous":production["id"],
                    "text":"用最初的台账修订区间对照页标题，其余不变。"})
                self.assertEqual(code, 201, revision)
                revised = self.wait(revision["id"], timeout=55)

            log = self.s.JOBS / jid / "engine.log"
            self.assertIn("download", job["actions"], (job, log.read_text()[-2000:]))
            self.assertEqual(len(seen), 3)
            self.assertTrue(planned["approvalReady"], planned)
            self.assertEqual(len(plan_requests), 6)
            self.assertTrue(revised["approvalReady"], revised)
            self.assertEqual(len(revise_requests), 3)
            self.assertEqual(sum(item["code"] == "repair_started" for item in revised["activity"]), 1)
            self.assertIn("当前主题无法完整排版", json.dumps(revise_requests[2]["messages"], ensure_ascii=False))
            self.assertEqual(revised["proposal"]["blueprint"]["sections"][1]["slides"][0]["title"], revised_title)
            self.assertEqual(len(search_requests), 4)
            self.assertEqual(sum(item["code"] == "repair_started" for item in planned["activity"]), 1)
            self.assertIn("research budget for this turn is exhausted", json.dumps(evidence["planToolReplies"]))
            self.assertIn("当前主题无法完整排版", json.dumps(plan_requests[4]["messages"], ensure_ascii=False))
            first = json.dumps(seen[0]["messages"], ensure_ascii=False)
            self.assertIn("本轮无本地上传材料文件", first)
            self.assertNotIn("Strategist Stage", first)
            self.assertNotIn("Mandatory Attribution", first)
            replies_to_model = [message for message in seen[1]["messages"] if message.get("role") == "tool"]
            self.assertIn("摘录未在实际用户材料中", json.dumps(replies_to_model, ensure_ascii=False))
            self.assertNotIn('"registered"', json.dumps(replies_to_model, ensure_ascii=False))
            self.assertIn("registered", json.dumps(evidence["toolReplies"]))
            self.assertIn("factIds", json.dumps(evidence["toolReplies"]))
            self.assertEqual(job["researchSummary"]["outcome"], "sufficient")
            self.assertEqual(job["researchSummary"]["facts"], 0)
            self.assertEqual(job["universalAuthoring"]["compiledPages"], 4)
            pptx = self.s.ROOT / job["artifacts"]["pptx"]
            project = pptx.parent.parent
            manifest = json.loads((project / "analysis/studio-deck-blueprint.json").read_text())
            first_argument = manifest["sections"][0]["slides"][1]["blocks"][0]
            self.assertEqual(first_argument["evidence"], [])
            with ZipFile(pptx) as package:
                slide = ET.fromstring(package.read("ppt/slides/slide2.xml"))
                self.assertIn("统一来源让跨轮对照可追溯", "".join(slide.itertext()))
                self.assertTrue(slide.findall(".//{*}txBody"))
                self.assertIn("ppt/notesSlides/notesSlide2.xml", package.namelist())
            self.assertEqual(len(list((project / ".preview").glob("*.png"))), 4)
            if output := os.environ.get("STUDIO_RC2_PROTOCOL_EVIDENCE"):
                destination = Path(output)
                destination.mkdir(parents=True, exist_ok=True)
                quick = destination / "quick-native"
                quick.mkdir(exist_ok=True)
                shutil.copy2(pptx, quick / "native.pptx")
                for preview in sorted((project / ".preview").glob("*.png")):
                    shutil.copy2(preview, quick / preview.name)
                (destination / "quick-protocol-fixture.json").write_text(json.dumps({
                    "reconstructed":True,"exchanges":len(seen),"toolReplies":evidence["toolReplies"],
                    "compiled":job["universalAuthoring"],"research":job["researchSummary"],"chromiumPages":4,
                    "standard":{"exchanges":len(plan_requests),"searchesAtProvider":len(search_requests),
                                "approvalReady":planned["approvalReady"],"toolReplies":evidence["planToolReplies"],
                                "revision":{"exchanges":len(revise_requests), "approvalReady":revised["approvalReady"],
                                            "changedTitle":revised_title}},
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
