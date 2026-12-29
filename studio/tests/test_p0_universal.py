"""Release integration through Studio's HTTP queue with offline protocol replies."""

import copy
import json
import os
import shutil
import sys
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from _p0_harness import P0Harness
from test_blueprint import example_blueprint


class UniversalGenerationTest(P0Harness):
    def setUp(self):
        super().setUp()
        self.engine = self.s.engine
        deck = example_blueprint()
        changed = copy.deepcopy(deck)
        changed["sections"][1]["slides"][0]["title"] = "保留区间对照才能发现复核偏差"
        script = self.root / "semantic-fixture"
        script.write_text(f"#!{sys.executable}\nDECK, REVISED = {deck!r}, {changed!r}\n" + r'''
import json
import sys
from pathlib import Path

def emit(kind, **values):
    print(json.dumps({"type":kind, **values}), flush=True)

task = sys.stdin.read()
emit("session", sessionId="session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
if "本轮确认制作目标" in task:
    answer = {"reply":"确认目标","ready":True}
elif "Studio 已完成全部页面编译和静态质检" in task:
    import os
    import secrets
    import time

    def studio_register(**values):
        folder = Path(os.environ["STUDIO_FIDELITY_DIR"])
        token = secrets.token_hex(16)
        request = folder / "request.pending"
        request.write_text(json.dumps({"token": token, "action": "register", **values}))
        request.replace(folder / "request.json")
        response = folder / "response.json"
        for _ in range(300):
            if response.is_file():
                result = json.loads(response.read_text())
                if result["token"] == token:
                    return result
            time.sleep(.05)
        raise RuntimeError("No response from Studio")

    assert sys.argv[sys.argv.index("--permission-mode") + 1] == "read-only"
    renders = json.loads(task.rsplit("\n", 1)[1])
    for row in renders:
        screenshot = Path(row["image"])
        slide = screenshot.parent.parent / "svg_output" / row["page"]
        try:
            slide.write_bytes(b"attempted review modification")
        except PermissionError:
            pass
        else:
            raise AssertionError("The review process was able to overwrite a slide")

    emit("tool_call", callId="too-early", tool="studio_register_review", input={})
    assert "error" in studio_register()
    emit("tool_result", callId="too-early", status="error")
    for index, row in enumerate(renders):
        call = f"read-{index}"
        emit("tool_call", callId=call, tool="read_image", input={"file_path": row["image"]})
        assert Path(row["image"]).read_bytes().startswith(b"\x89PNG")
        emit("tool_result", callId=call, status="completed")
    emit("tool_call", callId="approved", tool="studio_register_review", input={})
    assert set(studio_register()["value"]["registered"]) == {row["page"] for row in renders}
    emit("tool_result", callId="approved", status="completed")
    time.sleep(90)  # A completed review must release delivery without a model wrap-up turn.
    raise AssertionError("The completed review process was not released")
elif "分段草稿回放" in task:
    import time
    answer = DECK
    text = json.dumps(answer)
    slide = json.dumps(answer["sections"][0]["slides"][0])
    end = text.index(slide) + len(slide)
    emit("status", phase="step_start")
    emit("thinking", text="not for publication")
    emit("text", text=text[:end-1])
    emit("text", text=text[end-1:end])
    gate = Path("tmp/resume-draft-stream")
    gate.touch()
    for _ in range(500):
        if gate.read_text():
            break
        time.sleep(.05)
    emit("text", text=text[end:])
    emit("status", phase="step_end")
elif "闭卷数字冲突测试" in task or "页的数字冲突" in task:
    page = DECK["sections"][0]["slides"][0]
    repair = "页的数字冲突" in task
    page.update(layout="chart", title="第二季度收入环比增长10%",
                chart={"type":"column", "categories":["第一季度","第二季度"],
                       "series":[{"name":"收入（万元）","values":[100,110 if repair else 90]}]})
    answer = {"page":1,"slide":page} if repair else DECK
elif "修复错页夹具" in task or Path("tmp/wrong-index").exists():
    state = Path("tmp/wrong-index")
    attempt = int(state.read_text()) + 1 if state.exists() else 0
    state.write_text(str(attempt))
    if not attempt:
        DECK["sections"][1]["slides"][0]["blocks"][0]["body"] = "太短"
        answer = DECK
    else:
        assert "只修正第 2 页" in task
        assert ("上次修复没有应用" in task) == (attempt == 2)
        answer = {"page": attempt, "slide": DECK["sections"][1]["slides"][0]}
elif "双页修复夹具" in task or Path("tmp/two-pages").exists():
    state = Path("tmp/two-pages")
    if state.exists():
        assert "只修正第 1、2 页" in task and '"repairs"' in task
        assert DECK["sections"][2]["slides"][0]["title"] not in task
        mode = state.read_text()
        DECK["sections"][2]["slides"][0]["title"] = "未请求的其他页修改不能进入成稿"
        DECK["tone"] = "dramatic"
    else:
        mode = "plan" if "本轮整理可确认的章节蓝图" in task else "quick"
        state.write_text(mode)
        DECK["sections"][0]["slides"][0]["blocks"].pop()
        DECK["sections"][1]["slides"][0]["blocks"][0]["body"] = "太短"
    answer = ({"reply": "初始导读" if DECK["tone"] != "dramatic" else "误改导读",
               "ready": True, "proposal": {"kind": "design", "blueprint": DECK}} if mode == "plan" else DECK)
elif "快制双次纠错夹具" in task or Path("tmp/quick-repairs.json").is_file():
    state = Path("tmp/quick-repairs.json")
    attempt = int(state.read_text()) + 1 if state.exists() else 0
    state.write_text(str(attempt))
    if attempt:
        assert sys.argv[sys.argv.index("--session-id") + 1] == "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    if attempt == 0:
        emit("final", text="{ bad json")
        sys.exit(0)
    if attempt == 1:
        DECK["sections"][0]["slides"][0]["blocks"].pop()
    answer = DECK
elif "局部快制纠错夹具" in task or Path("tmp/quick-page-fit").exists():
    page = DECK["sections"][0]["slides"][0]
    if Path("tmp/quick-page-fit").exists():
        assert "只回传 JSON 对象" in task
        answer = {"page": 1, "slide": page}
    else:
        Path("tmp/quick-page-fit").touch()
        page["title"] = "逐页核对材料边界与主论点" * 7
        answer = DECK
elif any(hint in task for hint in ("本轮整理可确认的章节蓝图", "本轮拟定改稿蓝图", "只修正下面的问题", "只修正第")):
    assert "Strategist Stage" not in task
    assert '"directions"' not in task and '"outline"' not in task
    assert not list(Path("tmp").glob("reference-batches/*"))
    state_file = Path("tmp/rc2-plan-fixture.json")
    revised = (Path("reference") / "studio-deck-blueprint.json").exists()
    if state_file.exists():
        initial, attempt = json.loads(state_file.read_text())
        attempt += 1
        session = sys.argv[sys.argv.index("--session-id") + 1]
        assert session == "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    else:
        initial, attempt = task, 0
        assert "--session-id" not in sys.argv
    state_file.write_text(json.dumps([initial, attempt]))
    if "预算夹具" in initial:
        patch = json.loads(Path(".studio-runtime.json").read_text())
        research = next(plugin["config"] for row in patch for plugin in row.get("insert", [])
                        if plugin.get("id") == "studio-topic-research")
        if attempt == 0:
            assert research["used"] == {}
            for action, count in (("searching",4), ("fetching",8)):
                for _ in range(count):
                    emit("studio_research_action", action=action)
            emit("tool_call", tool="studio_record_research", callId="local-verified")
            receipt = {"schema":"ppt-studio.research-receipt.v1","outcome":"sufficient","queries":[],
                       "facts":[],"gaps":[],"basis":{"kind":"provided","source":"Conversation",
                       "excerpt":"台账显示样本共计24项","reason":"该台账覆盖全部话题。"}}
            emit("tool_result", callId="local-verified", status="completed", result=json.dumps(receipt))
        else:
            assert research["used"] == {"searching":4, "fetching":8}, research["used"]
            assert research["limits"] == research["used"]
            assert "当前无外部检索事实 ID" in task
    if attempt and "纠错阻塞夹具" in initial:
        import time
        time.sleep(25)
    deck = REVISED if revised else DECK
    current = initial.split("已记录的对话上下文", 1)[0] if revised else initial
    if "异页改稿夹具" in current:
        if not attempt:
            deck = DECK
            deck["sections"][0]["slides"][0]["title"] = "逐页核对材料边界与主论点" * 7
        else:
            assert "proposal.blueprint" in task and "只修正第" not in task
            deck = REVISED
    elif ("超长标题夹具" in current or "纠错阻塞夹具" in current
        or attempt == 0 and ("可修复夹具" in current or "预算夹具" in initial or "局部方案纠错夹具" in initial)):
        page = deck["sections"][0]["slides"][0]
        page["title"] = "逐页核对材料边界与主论点" * 7
    elif attempt == 1 and not revised and "双次可修复夹具" in initial:
        deck["sections"][0]["slides"][0]["blocks"][0]["body"] = "三字句"
    if attempt == 1 and "局部方案纠错夹具" in initial:
        assert "只回传 JSON 对象" in task
        answer = {"page": 1, "slide": deck["sections"][0]["slides"][0]}
    else:
        answer = {"reply":"确认蓝图","ready":True,"proposal":{"kind":"design","blueprint":deck}}
else:
    assert "最终答复只输出整稿的 JSON 蓝图对象" in task
    assert ".studio-inputs/standard-authoring.md" not in task
    assert not list(Path("tmp").glob("reference-batches/*"))
    assert "revision round" not in task.lower()
    answer = DECK
emit("final", text=json.dumps(answer))
''', encoding="utf-8")
        script.chmod(0o700)
        self.engine_patches = ExitStack()
        for name, value in {"DSH": script, "JOBS_DIR": self.s.JOBS, "PROJECTS": self.s.PROJECTS,
                            "TEMPLATES": self.s.TEMPLATES, "run": self.real_engine_run}.items():
            self.engine_patches.enter_context(patch.object(self.engine, name, value))
        self.engine_patches.enter_context(patch.dict(os.environ, {"PPT_STUDIO_PYTHON": sys.executable}))

    def tearDown(self):
        self.engine_patches.close()
        super().tearDown()

    def published(self, job_id):
        job = self.wait(job_id, timeout=40)
        self.assertEqual(job["state"], "done", job)
        self.assertIn("download", job["actions"], job)
        self.assertEqual(job["universalAuthoring"]["compiledPages"] + job["universalAuthoring"]["preservedPages"], 3)
        project = (self.s.ROOT / job["artifacts"]["pptx"]).parent.parent
        self.assertEqual(len(list((project / ".preview").glob("*.png"))), 3)
        self.assertTrue((project / "analysis/studio-deck-blueprint.json").is_file())
        if directory := os.environ.get("STUDIO_UNIVERSAL_TIMINGS"):
            record = {"mode":job["mode"], "profile":job["profile"], "job":job["id"],
                      "compiler":job["universalAuthoring"], "observed":job.get("timings")}
            with (Path(directory) / f"{self._testMethodName}.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps(record, ensure_ascii=False) + "\n")
        return job, project

    def turn(self, action, previous=None, text=None, confirmed=None, *, wait=True):
        options = {"imageUsage":["none"], "speakerNotes":True, "animations":"none"}
        body = {"action":action, "previous":previous, "text":text, "confirmed":confirmed}
        if not previous:
            body["settings"] = {"mode":"dialog", "model":"deepseek-flash", "profile":"standard",
                                "pages":3, "ratio":"ppt169", "options":options}
        status, result = self.req("/api/agent-turns", "POST", body)
        self.assertEqual(status, 201, result)
        return self.wait(result["id"], timeout=40) if wait else result

    def test_streamed_draft_count_is_distinct_from_preview_delivery_and_cancel(self):
        def first_page():
            jid = self.task("闭卷分段草稿回放", mode="dialog", ratio="ppt169", pages=3,
                            options={"imageUsage": ["none"], "speakerNotes": True, "animations": "none"})
            start = time.monotonic()
            while time.monotonic() - start < 8:
                _, job = self.req("/api/jobs/" + jid)
                if "已接收 1 页草稿" in job["stage"]:
                    break
                time.sleep(.04)
            self.assertIn("已接收 1 页草稿，待校验", job["stage"])
            self.assertEqual(job["activity"][-1]["received"], 1)
            self.assertFalse(job.get("pages"))
            self.assertNotIn("slide_ready", job["milestones"])
            self.assertNotIn("not for publication", str(job))
            self.assertNotIn("统一来源让跨轮对照可追溯", str(job))
            return jid

        jid = first_page()
        self.assertEqual(self.req(f"/api/jobs/{jid}/cancel", "POST")[0], 202)
        self.assertEqual(self.wait(jid, timeout=8)["state"], "cancelled")
        active = first_page()
        for gate in self.root.rglob("resume-draft-stream"):
            gate.write_text("continue")
        job, _ = self.published(active)
        self.assertIn("firstDraftPage", job["timings"])
        self.assertGreater(job["milestones"]["agent_finished"], job["milestones"]["draft_received"])
        self.assertEqual(len(job["pages"]), 3)

    def test_quick_dialog_uses_host_compiler_and_native_notes(self):
        job_id = self.task("闭卷校准复核", mode="dialog", ratio="ppt169", pages=3,
                           options={"imageUsage":["none"], "speakerNotes":True, "animations":"none"})
        job, project = self.published(job_id)
        self.assertEqual(job["universalAuthoring"]["theme"], "analytics")
        self.assertEqual(job["universalAuthoring"]["review"]["pages"], 3)
        with ZipFile(self.s.ROOT / job["artifacts"]["pptx"]) as pptx:
            slides = ET.fromstring(pptx.read("ppt/slides/slide1.xml"))
            self.assertIn("统一来源让跨轮对照可追溯", "".join(slides.itertext()))
            self.assertIn("ppt/notesSlides/notesSlide1.xml", pptx.namelist())
        self.assertFalse((project / "spec_lock.md").exists())

    def test_checked_compiled_slides_are_read_only_and_delivery_does_not_wait_for_wrap_up(self):
        options = {"imageUsage": ["none"], "speakerNotes": True, "animations": "none"}
        baseline_id = self.task("闭卷复核交接", model="deepseek-flash", ratio="ppt169", pages=3, options=options)
        _, baseline = self.published(baseline_id)
        review_id = self.task("闭卷复核交接", model="deepseek-flash", ratio="ppt169", pages=3,
                              options={**options, "visualReview": True})
        job, reviewed = self.published(review_id)
        self.assertEqual(job["fidelityCounts"]["registeredPages"], 3)
        self.assertFalse(job.get("reviewPendingPages"))
        for directory, pattern in (("svg_output", "*.svg"), (".preview", "*.png"), ("notes", "*.md")):
            snapshot = lambda project: {path.name: path.read_bytes() for path in (project / directory).glob(pattern)}
            self.assertEqual(snapshot(baseline), snapshot(reviewed), directory)

    def test_deep_confirmation_and_revision_keep_untouched_svg_bytes(self):
        goal = self.turn("message", text="闭卷整理复核安排，供会前阅读")
        design = self.turn("confirm", goal["id"])
        self.assertTrue(design["approvalReady"], design)
        self.assertEqual(design["proposal"]["review"]["mode"], "reading")
        produced = self.turn("confirm", design["id"], confirmed={"options":{"theme":"obsidian"}})
        job, project = self.published(produced["id"])
        self.assertEqual(job["universalAuthoring"]["review"]["mode"], "reading")
        self.assertEqual(job["universalAuthoring"]["theme"], "obsidian")
        before = (project / "svg_output/01_pillars.svg").read_bytes()
        revise = self.turn("message", job["id"], text="只修改第二页标题，沿用闭卷。")
        self.assertTrue(revise["approvalReady"], revise)
        produced = self.turn("confirm", revise["id"])
        job, revised = self.published(produced["id"])
        self.assertEqual(job["universalAuthoring"]["preservedPages"], 2)
        self.assertEqual((revised / "svg_output/01_pillars.svg").read_bytes(), before)
        self.assertIn("保留区间对照才能发现复核偏差", (revised / "svg_output/02_comparison.svg").read_text())

    def test_custom_confirmed_title_reaches_pptx_and_notes(self):
        goal = self.turn("message", text="闭卷整理复核安排")
        design = self.turn("confirm", goal["id"])
        title = "核对原始记录能追溯每批样本"
        result = self.turn("confirm", design["id"], confirmed={"pageTitles":{"1":title}})
        job, _ = self.published(result["id"])
        with ZipFile(self.s.ROOT / job["artifacts"]["pptx"]) as pptx:
            for part in ("slides/slide1", "notesSlides/notesSlide1"):
                text = "".join(ET.fromstring(pptx.read(f"ppt/{part}.xml")).itertext())
                self.assertIn(title, text)
                self.assertNotIn("统一来源让跨轮对照可追溯", text)

    def test_numeric_conflict_repaired_before_export_without_visual_review(self):
        task = self.task("闭卷数字冲突测试", mode="dialog", ratio="ppt169", pages=3,
                         options={"imageUsage":["none"], "visualReview":False, "animations":"none"})
        result, _ = self.published(task)
        self.assertEqual(self.repair_count(result), 1)
        with ZipFile(self.s.ROOT / result["artifacts"]["pptx"]) as archive:
            charts = [p for p in archive.namelist() if p.startswith("ppt/charts/chart") and p.endswith(".xml")]
            self.assertEqual(len(charts), 1)
            self.assertTrue(any(p.startswith("ppt/embeddings/") and p.endswith(".xlsx") for p in archive.namelist()))
            chart = ET.fromstring(archive.read(charts[0]))
            self.assertEqual([float(v.text) for v in chart.findall(".//{*}val//{*}pt/{*}v")], [100, 110])

    def test_quick_repairs_twice_before_native_delivery(self):
        job = self.task("闭卷快制双次纠错夹具", mode="dialog", ratio="ppt169", pages=3,
                        options={"imageUsage": ["none"], "animations": "none"})
        result, _ = self.published(job)
        self.assertEqual(self.repair_count(result), 2)

    def test_invalid_page_reply_retries_only_the_original_page(self):
        job = self.task("闭卷修复错页夹具", mode="dialog", ratio="ppt169", pages=3,
                        options={"imageUsage": ["none"], "animations": "none"})
        result, project = self.published(job)
        self.assertEqual(self.repair_count(result), 2)
        deck = json.loads((project / "analysis/studio-deck-blueprint.json").read_text())
        for after, before in zip(deck["sections"], example_blueprint()["sections"], strict=True):
            self.assertEqual(after["slides"][0]["title"], before["slides"][0]["title"])

    def test_batched_repair_ignores_unsolicited_full_deck_changes(self):
        job = self.task("闭卷双页修复夹具", mode="dialog", ratio="ppt169", pages=3,
                        options={"imageUsage": ["none"], "animations": "none"})
        result, project = self.published(job)
        self.assertEqual(self.repair_count(result), 1)
        delivered = json.loads((project / "analysis/studio-deck-blueprint.json").read_text())
        goal = self.turn("message", text="闭卷双页修复夹具")
        design = self.turn("confirm", goal["id"])
        self.assertTrue(design["approvalReady"], design)
        self.assertEqual(design["message"], "初始导读")
        self.assertEqual(self.repair_count(design), 1)
        for deck in (delivered, design["proposal"]["blueprint"]):
            self.assertEqual(deck["tone"], "analytical")
            self.assertEqual(deck["sections"][2]["slides"][0]["title"],
                             example_blueprint()["sections"][2]["slides"][0]["title"])

    def test_one_page_repair_delivers_the_complete_original_roster_in_both_profiles(self):
        options = {"imageUsage": ["none"], "speakerNotes": True, "animations": "none"}
        reference_id = self.task("闭卷对照", ratio="ppt169", pages=3, options=options)
        _, reference = self.published(reference_id)
        expected = self.slide_bytes(reference)

        quick_id = self.task("闭卷局部快制纠错夹具", ratio="ppt169", pages=3, options=options)
        quick, quick_project = self.published(quick_id)
        self.assertEqual(self.repair_count(quick), 1)
        self.assertEqual(self.slide_bytes(quick_project), expected)

        goal = self.turn("message", text="闭卷局部方案纠错夹具")
        design = self.turn("confirm", goal["id"])
        self.assertTrue(design["approvalReady"], design)
        self.assertEqual(self.repair_count(design), 1)
        produced = self.turn("confirm", design["id"])
        _, standard_project = self.published(produced["id"])
        self.assertEqual(self.slide_bytes(standard_project), expected)

    @staticmethod
    def slide_bytes(project):
        return {path.name: path.read_bytes() for path in (project / "svg_output").glob("*.svg")}

    def test_oversized_title_blocks_the_http_confirmation(self):
        goal = self.turn("message", text="闭卷超长标题夹具")
        design = self.turn("confirm", goal["id"])
        self.assertFalse(design["approvalReady"], design)
        self.assertIn("第 1 页", design["message"])
        self.assertIn("文字区域需要", design["message"])
        self.assertEqual(self.repair_count(design), 2)
        status, _ = self.req("/api/agent-turns", "POST", {"action":"confirm", "previous":design["id"]})
        self.assertEqual(status, 400)

    @staticmethod
    def repair_count(job):
        return sum(item["code"] == "repair_started" for item in job.get("activity", []))

    def test_plan_repairs_twice_and_revision_repairs_once_in_the_same_session(self):
        goal = self.turn("message", text="闭卷双次可修复夹具")
        design = self.turn("confirm", goal["id"])
        self.assertTrue(design["approvalReady"], design)
        self.assertEqual(self.repair_count(design), 2)
        self.assertEqual(design["sessionId"], "session-aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        delivery = self.turn("confirm", design["id"])
        self.published(delivery["id"])
        revise = self.turn("message", delivery["id"], text="仅调整第二页。闭卷可修复夹具")
        self.assertTrue(revise["approvalReady"], revise)
        self.assertEqual(self.repair_count(revise), 1)
        self.assertIn("保留区间对照", revise["proposal"]["blueprint"]["sections"][1]["slides"][0]["title"])

    def test_followup_keeps_a_requested_change_outside_the_invalid_page_through_export(self):
        goal = self.turn("message", text="闭卷复核内部记录")
        first = self.turn("confirm", goal["id"])
        self.assertTrue(first["approvalReady"], first)
        changed = self.turn("message", first["id"], text="闭卷异页改稿夹具，仅调整第二页标题。")
        self.assertTrue(changed.get("approvalReady"), changed)
        self.assertEqual(self.repair_count(changed), 1)
        before = first["proposal"]["blueprint"]["sections"]
        after = changed["proposal"]["blueprint"]["sections"]
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[2], before[2])
        expected = "保留区间对照才能发现复核偏差"
        self.assertEqual(after[1]["slides"][0]["title"], expected)
        delivery = self.turn("confirm", changed["id"])
        job, _ = self.published(delivery["id"])
        with ZipFile(self.s.ROOT / job["artifacts"]["pptx"]) as package:
            slide = ET.fromstring(package.read("ppt/slides/slide2.xml"))
            text = "".join(slide.itertext())
            self.assertIn(expected, text)
            self.assertNotIn(before[1]["slides"][0]["title"], text)

    def test_search_budget_survives_standard_plan_repair(self):
        goal = self.turn("message", text="预算夹具：台账显示样本共计24项，需要梳理既有记录。")
        result = self.turn("confirm", goal["id"])
        self.assertTrue(result["approvalReady"], result)
        self.assertEqual(self.repair_count(result), 1)
        self.assertEqual(result["researchSummary"]["outcome"], "sufficient")
        self.assertEqual(result["researchSummary"]["facts"], 0)

    def test_cancellation_during_same_session_repair(self):
        goal = self.turn("message", text="闭卷纠错阻塞夹具")
        design = self.turn("confirm", goal["id"], wait=False)
        jid = design["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            _, current = self.req(f"/api/jobs/{jid}")
            if self.repair_count(current):
                break
            time.sleep(.025)
        else:
            self.fail("没有进入同会话纠错")
        self.assertEqual(self.req(f"/api/jobs/{jid}/cancel", "POST")[0], 202)
        result = self.wait(jid, timeout=15)
        self.assertEqual(result["state"], "cancelled")
        self.assertFalse(result.get("approvalReady"))

    def test_repair_respects_the_original_planning_deadline(self):
        goal = self.turn("message", text="闭卷纠错阻塞夹具")
        with patch.dict(os.environ, {"PPT_STUDIO_PLAN_TIMEOUT_MIN":"0.08"}):
            result = self.turn("confirm", goal["id"])
        self.assertEqual(result["state"], "failed", result)
        self.assertEqual(result["error"]["code"], "timeout")
        self.assertEqual(self.repair_count(result), 1)
        self.assertFalse(result.get("approvalReady"))

    def test_export_retry_keeps_compiled_svg_without_reauthoring(self):
        run_tool = self.engine._run_job_tool
        exporters = []

        def interrupt_export(jid, event, command, *args, **kwargs):
            if Path(command[1]).name == "svg_to_pptx.py":
                exporters.append(command)
                if len(exporters) == 1:
                    return 1
            return run_tool(jid, event, command, *args, **kwargs)

        with patch.object(self.engine, "_run_job_tool", side_effect=interrupt_export):
            job_id = self.task("闭卷保留编译稿", mode="dialog", ratio="ppt169", pages=3,
                               options={"imageUsage":["none"]})
            failed = self.wait(job_id, timeout=40)
            self.assertEqual(failed.get("exportCheckpoint"), job_id, failed)
            self.engine.DSH.unlink()
            status, retry = self.req(f"/api/jobs/{job_id}/retry", "POST")
            self.assertEqual(status, 201, retry)
            result = self.wait(retry["id"], timeout=40)
        self.assertEqual(len(exporters), 2)
        self.assertIn("download", result["actions"], result)
        self.assertEqual(result.get("resumedPages"), 3)

    def test_uploaded_document_and_web_capture_reach_offline_native_delivery(self):
        real_master = self.engine.PM_ROOT
        shutil.copytree(real_master / "skills/ppt-master", self.s.PM_ROOT / "skills/ppt-master",
                        ignore=shutil.ignore_patterns("__pycache__", "tests", "local"))
        shutil.copytree(real_master / "docs/rules", self.s.PM_ROOT / "docs/rules")
        shutil.copyfile(real_master / "AGENTS.md", self.s.PM_ROOT / "AGENTS.md")
        local = self.upload("源材料.md", b"# Test notes\nThe independent baseline has 24 samples.\n")

        def recorded_capture(job, work, scripts, cache, python, run_tool):
            captured = work / "tmp/recorded-page.md"
            captured.write_text("# Test source\nSecond baseline has 28 samples.", encoding="utf-8")
            return {job["urls"][0]: captured.relative_to(work).as_posix()}, [captured]

        with (patch.object(self.engine, "PM_ROOT", self.s.PM_ROOT),
              patch.dict(os.environ, {"PPT_STUDIO_INPUTS_DIR": str(self.s.INPUTS)}),
              patch.object(self.engine.web_sources, "prepare", side_effect=recorded_capture)):
            job_id = self.task("闭卷整理文档和已提交网页", mode="doc", ratio="ppt169", pages=3, sources=[local],
                               urls=["https://fixture.invalid/recorded"], options={"imageUsage":["none"]})
            _, project = self.published(job_id)
        names = [path.name for path in (project / "sources").iterdir()]
        self.assertIn("recorded-page.md", names)
        self.assertIn(Path(local).name, names)
