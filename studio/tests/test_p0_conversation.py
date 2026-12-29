"""P0 conversation integration tests."""

from _p0_harness import P0Harness

import threading
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch


class P0Conversation(P0Harness):
    def test_planning_can_finish_while_production_is_busy(self):
        release_production = threading.Event()
        release_planning = threading.Event()

        def engine(job, emit, cancel):
            if job["prompt"] == "长稿占用制作队列":
                release_production.wait(4)
            if job["prompt"] == "首个策划占用策划队列":
                release_planning.wait(4)
            self.run_engine(job, emit, cancel)

        def plan(text):
            status, result = self.req("/api/agent-turns", "POST", {"action":"message", "text":text,
                                     "settings":{"mode":"dialog", "profile":"standard"}})
            self.assertEqual(status, 201, result)
            return result["id"]

        with patch.object(self.s.engine, "run", side_effect=engine):
            try:
                first = self.task("长稿占用制作队列", pages=20)
                self.wait(first, ("preparing",))
                second = self.task("下一份制作稿")
                goal = plan("首个策划占用策划队列")
                self.wait(goal, ("preparing",))
                later = plan("下一轮策划")
                abandon = plan("取消这一轮策划")
                self.assertEqual(self.wait(second, ("queued",))["queuePosition"], 1)
                self.assertEqual(self.wait(later, ("queued",))["queuePosition"], 1)
                self.assertEqual(self.wait(abandon, ("queued",))["queuePosition"], 2)
                self.assertEqual(self.req("/api/health")[1]["queue"]["running"], 2)
                self.assertEqual(self.req(f"/api/jobs/{abandon}/cancel", "POST")[1]["state"], "cancelled")
                release_planning.set()
                self.assertEqual(self.wait(goal)["queueLane"], "planning")
                self.assertEqual(self.wait(later)["state"], "done")
                self.assertEqual(self.req(f"/api/jobs/{first}")[1]["state"], "preparing")
                self.assertEqual(self.req(f"/api/jobs/{second}")[1]["state"], "queued")
            finally:
                release_planning.set()
                release_production.set()
            self.assertEqual(self.wait(first)["state"], "done")
            self.assertEqual(self.wait(second)["state"], "done")
        self.assertEqual([jid for jid in self.started if jid in {first,second}], [first,second])

    def test_failed_production_resumes_in_original_conversation(self):
        self.fail_next_produce = True
        def turn(action,previous=None):
            status, response = self.req("/api/agent-turns","POST",
                {"action":action,"previous":previous,"text":"对话续做","settings":{"pages":2}})
            self.assertEqual(status,201)
            return self.wait(response["id"])
        goal = turn("message")
        design = turn("confirm",goal["id"])
        failed = turn("confirm",design["id"])
        self.assertIn("retry_in_conversation",failed["actions"])
        self.assertEqual(self.req("/api/jobs/"+failed["id"]+"/retry","POST")[1]["conversation"],goal["id"])
        _, recovered = self.req("/api/conversations/"+goal["id"])
        self.assertEqual(recovered["latest"]["id"],failed["id"])
        retry = turn("retry",failed["id"])
        self.assertEqual(retry["state"],"done")
        self.assertEqual(retry["conversationRoot"],goal["id"])
        self.assertEqual(retry["approved"],failed["approved"])
        self.assertNotEqual(retry["workspace"],failed["workspace"])

    def test_conversation_project_and_retry(self):
        def turn(action,previous=None, text=None):
            settings = {"model":"deepseek"} if previous is None else {}
            status,job=self.req("/api/agent-turns","POST",{"action":action,"text":text,"previous":previous,"settings":settings})
            self.assertEqual(status,201,job)
            return self.wait(job["id"])
        goal=turn("message",text="# __标题__")
        design=turn("confirm",goal["id"])
        produce=turn("confirm",design["id"])
        _,data=self.req("/api/conversations/"+design["id"])
        self.assertEqual(data["id"],goal["id"])
        self.assertEqual(data["settings"]["model"],"deepseek")
        self.assertEqual([job["model"] for job in (goal, design, produce)],["deepseek"] * 3)
        self.assertEqual([t["phase"] for t in data["turns"][::2]],["goal","design","produce"])
        self.assertEqual(data["latest"]["id"],produce["id"])
        self.assertEqual(self.req("/api/conversations")[1]["items"][0]["turns"],3)
        _,tasks=self.req("/api/tasks")
        self.assertEqual([j["id"] for j in tasks["items"]],[produce["id"]])
        pid=produce["project"]
        path="/api/projects/"+urllib.parse.quote(pid)
        self.assertEqual(self.s._project_meta(self.s.PROJECTS/pid)["title"],"标题")
        status,renamed=self.req(path+"/rename","POST",{"title":"新标题"})
        self.assertEqual((status,renamed["title"]),(200,"新标题"))
        self.gate.clear()
        status,revise=self.req("/api/agent-turns","POST",{"action":"message","text":"请改第三页","previous":produce["id"]})
        self.assertEqual(status,201)
        self.assertEqual(revise["model"],"deepseek")
        self.assertEqual(self.req(path,"DELETE")[0],409)
        self.gate.set()
        self.wait(revise["id"])
        self.assertEqual(self.req("/api/jobs/"+produce["id"],"DELETE")[0],204)
        self.assertEqual(self.req("/api/tasks")[1]["items"],[])
        self.assertEqual(self.req(path,"DELETE")[0],204)
        self.assertEqual(self.req("/api/conversations/"+goal["id"])[0],200)
        self.assertNotIn("download",self.req("/api/jobs/"+produce["id"])[1]["actions"])

    def test_quick_and_standard_profiles_follow_separate_workflows(self):
        rules = {item["mode"]: item for item in self.req("/api/modes")[1]["items"]}
        self.assertEqual(rules["dialog"]["defaultProfile"], "standard")
        self.assertEqual(rules["doc"]["defaultProfile"], "quick")
        self.assertNotIn("profiles", rules["edit"])

        doc = self.upload("brief.txt", b"source for standard production")
        original_file = self.create_deck("original", "原稿内容")
        original = self.upload("original.pptx", (self.s.ROOT / original_file).read_bytes())
        for mode, source in (("doc", doc), ("beautify", original)):
            with self.subTest(mode=mode):
                settings = {"mode": mode, "model": "deepseek", "sources": [source]}
                direct = self.wait(self.task("快速制作", **settings, profile="quick"))
                self.assertEqual(direct["profile"], "quick")
                self.assertNotIn("agentPhase", direct)
                self.assertIn("Quick", self.s.engine._task_text(direct, direct["workspace"]))

                status, _ = self.req("/api/jobs", "POST", {**settings, "profile": "standard", "prompt": "深度制作"})
                self.assertEqual(status, 400)
                status, goal = self.req("/api/agent-turns", "POST", {
                    "action": "message", "text": "深度制作",
                    "settings": {**settings, "profile": "standard"},
                })
                self.assertEqual(status, 201, goal)
                goal = self.wait(goal["id"])
                status, design = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": goal["id"]})
                self.assertEqual(status, 201, design)
                design = self.wait(design["id"])
                self.assertIsNone(design["workspace"])
                status, produce = self.req("/api/agent-turns", "POST", {"action": "confirm", "previous": design["id"]})
                self.assertEqual(status, 201, produce)
                produce = self.wait(produce["id"])
                self.assertEqual(produce["state"], "done")
                self.assertEqual([job["agentPhase"] for job in (goal, design, produce)], ["goal", "design", "produce"])
                for stage in (goal, design, produce):
                    self.assertEqual((stage["mode"], stage["model"], stage["profile"], stage["sources"]),
                                     (mode, "deepseek", "standard", [source]))
                workflow = "Beautify PPTX 的 Default 分支" if mode == "beautify" else "标准 Generate PPTX"
                self.assertIn(workflow, self.s.engine._task_text(produce, produce["workspace"]))

    def test_options_urls_validation_and_prompt_rendering(self):
        # doc 模式仅凭网页链接即可提交，且开启旁白时自动强制开启演讲备注
        opts = {
            "visualStyle": "swiss-minimal",
            "deliveryPurpose": "presentation",
            "narrativeMode": "pyramid",
            "imageUsage": ["ai", "web"],
            "iconStyle": "tabler-outline",
            "speakerNotes": False,
            "nativeCharts": True,
            "visualReview": True,
            "animations": "auto",
            "narrationAudio": True,
            "narrationVoice": "zh-CN-YunjianNeural",
            "reasoningEffort": "high",
        }
        with patch.object(self.s, "_capabilities", return_value={**self.s._capabilities(),
                "image_gen":{"ready":True}, "visual_review":True, "narration":{"edge":True}}):
            jid = self.task("把这篇文章做成管理层汇报", mode="doc", profile="quick",
                            urls=["https://example.com/report"], options=opts)
        job = self.wait(jid)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["urls"], ["https://example.com/report"])
        self.assertTrue(job["options"]["speakerNotes"])
        self.assertEqual(job["options"]["visualStyle"], "swiss-minimal")

        rendered = self.s.engine._task_text(job)
        self.assertIn("swiss-minimal", rendered)
        self.assertIn("presentation", rendered)
        self.assertIn("pyramid", rendered)
        self.assertIn("visual-review", rendered)
        self.assertIn("Studio 将拆分备注、合成配音并嵌入最终文件", rendered)
        self.assertIn("不要调用 total_md_split.py、notes_to_audio.py", rendered)
        self.assertIn("zh-CN-YunjianNeural", rendered)
        self.assertIn("https://example.com/report", rendered)

        # 非法 URL 或非法风格返回 400
        st, _ = self.req("/api/jobs", "POST", {"prompt": "test", "mode": "dialog", "profile": "quick",
                                               "urls": ["ftp://bad.example/file"]})
        self.assertEqual(st, 400)
        st, _ = self.req("/api/jobs", "POST", {"prompt": "test", "mode": "dialog", "profile": "quick",
                                               "options": {"visualStyle": "no-such-style"}})
        self.assertEqual(st, 400)

    def test_agent_proposal_and_confirmed_card_overrides(self):
        orig_run = self.run_engine

        def run_with_proposal(job, emit, cancel):
            phase = job.get("agentPhase")
            if phase == "goal":
                emit({
                    "state": "done", "sessionId": "sess_prop", "message": "目标已梳理",
                    "approvalReady": True,
                    "proposal": {
                        "kind": "goal", "audience": "技术负责人", "intent": "架构评审",
                        "coreMessage": "采用模块化设计", "deliveryContext": "会议室投影",
                        "canvas": "ppt169", "pages": 8,
                    },
                })
                return
            if phase == "design":
                emit({
                    "state": "done", "sessionId": "sess_prop", "message": "方案已给出",
                    "approvalReady": True,
                    "proposal": {
                        "kind": "design", "summary": "两套视觉方向可选", "selectedDirection": 0,
                        "directions": [
                            {"id": "d1", "name": "瑞士极简", "visualStyle": "swiss-minimal", "note": "克制清晰",
                             "palette": {"bg": "#FFFFFF", "primary": "#1A3A6B", "accent": "#E8A317", "text": "#1D2430"}},
                            {"id": "d2", "name": "深邃科技", "visualStyle": "dark-tech", "note": "未来感强"},
                        ],
                        "outline": [{"page": 1, "title": "封面", "focus": "核心主张"}],
                    },
                })
                return
            orig_run(job, emit, cancel)

        with patch.object(self.s.engine, "run", run_with_proposal):
            st, turn1 = self.req("/api/agent-turns", "POST", {
                "action": "message", "text": "做一份架构评审 PPT",
                "settings": {"mode": "dialog", "profile": "standard", "model": "kimi", "ratio": "ppt169"},
            })
            self.assertEqual(st, 201, turn1)
            done1 = self.wait(turn1["id"])
            self.assertEqual(done1["proposal"]["kind"], "goal")

            st, conv = self.req("/api/conversations/" + turn1["id"])
            self.assertEqual(st, 200)
            self.assertEqual(conv["latest"]["proposal"]["audience"], "技术负责人")

            # 在目标确认卡里修改受众、画布和页数
            st, turn2 = self.req("/api/agent-turns", "POST", {
                "action": "confirm", "previous": turn1["id"],
                "confirmed": {"audience": "CTO 与研发总监", "canvas": "ppt43", "pages": 12},
            })
            self.assertEqual(st, 201, turn2)
            done2 = self.wait(turn2["id"])
            self.assertEqual(done2["ratio"], "ppt43")
            self.assertEqual(done2["targetPages"], 12)
            self.assertIn("CTO 与研发总监", done2["prompt"])
            self.assertEqual(done2["proposal"]["kind"], "design")

            # 在方案确认卡里选择第二套视觉方向并开启旁白
            with patch.object(self.s, "_capabilities", return_value={**self.s._capabilities(),
                    "image_gen":{"ready":True}, "visual_review":True, "narration":{"edge":True}}):
                st, turn3 = self.req("/api/agent-turns", "POST", {
                    "action": "confirm", "previous": turn2["id"],
                    "confirmed": {
                        "direction": {"id": "d2", "name": "深邃科技", "visualStyle": "dark-tech"},
                        "options": {"narrationAudio": True, "animations": "auto"},
                    },
                })
            self.assertEqual(st, 201, turn3)
            done3 = self.wait(turn3["id"])
            self.assertEqual(done3["state"], "done")
            self.assertEqual(done3["options"]["visualStyle"], "dark-tech")
            self.assertTrue(done3["options"]["narrationAudio"])
            self.assertTrue(done3["options"]["speakerNotes"])
            job = self.s.JOBS_STATE[done3["id"]]
            prompt = self.s.engine._task_text(job, job["workspace"])
            self.assertIn("目标已梳理", prompt)
            self.assertIn("方案已给出", prompt)
            history = self.s.engine._agent_history(job)
            self.assertIn("做一份架构评审 PPT", [turn.get("text") for turn in history])
            preserved = [turn for turn in history if turn["role"] == "agent"]
            self.assertEqual([turn["proposal"]["kind"] for turn in preserved], ["goal", "design"])
            self.assertTrue(all("text" not in turn for turn in preserved))

            revision = {**job, "delivery":{"pptx":done3["artifacts"]["pptx"]}}
            self.assertIn("目标已梳理", [turn.get("text") for turn in self.s.engine._agent_history(revision)])
            _, original = self.req("/api/conversations/" + turn1["id"])
            self.assertIn("方案已给出", [turn["text"] for turn in original["turns"]])
