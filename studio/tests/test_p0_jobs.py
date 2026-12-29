"""P0 jobs integration tests."""

from _p0_harness import P0Harness

import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch


class P0Jobs(P0Harness):
    def test_single_slot_fifo_and_cancel(self):
        self.gate.clear()
        a=self.task("先")
        self.wait(a,("preparing",))
        b=self.task("次")
        c=self.task("取消")
        self.assertEqual(self.wait(b,("queued",))["queuePosition"],1)
        self.assertEqual(self.req(f"/api/jobs/{c}/cancel","POST")[1]["state"],"cancelled")
        self.assertEqual(self.req(f"/api/jobs/{b}","DELETE")[0],409)
        self.assertEqual(self.req(f"/api/jobs/{b}/retry","POST")[0],409)
        self.gate.set()
        self.assertEqual(self.wait(a)["state"],"done")
        self.assertEqual(self.wait(b)["state"],"done")
        self.assertEqual(self.started,[a,b])

    def test_timing_uses_observed_phase_boundaries(self):
        job = {"state":"done", "created":100, "claimedAt":105, "finishedAt":155,
               "milestones":{"agent_started":110, "slide_ready":118, "agent_finished":150}}
        self.assertEqual(self.s._job_timings(job, 500),
                         {"queue":5,"preparation":5,"agent":40,"firstPreview":8,"delivery":5})
        job["milestones"]["all_slides_ready"] = 135
        self.assertEqual(self.s._job_timings(job, 500)["allPagesPreview"], 25)
        self.assertEqual(self.s._job_timings(job, 500)["afterAllPages"], 15)
        self.assertEqual(self.s._job_timings({"state":"done", "created":100, "finishedAt":155}, 500), {})

    def test_preparation_label_follows_active_engine_work(self):
        label = self.s.engine._preparation_label
        activities = [{"code":"converting"}, {"code":"sources_ready"}, {"code":"agent_started"}]
        self.assertEqual(label(activities, {}), "整理需求与准备素材")
        activities.extend(({"code":"reading"}, {"code":"checking"}, {"code":"visual_review"}))
        self.assertEqual(label(activities, {"steps":20}), "正在运行页面巡检 · 已处理 20 步")
        self.assertEqual(label(activities + [{"code":"reading"}], {"steps":21}), "正在读取项目资料 · 已处理 21 步")

    def test_managed_authoring_hands_off_final_check_and_honors_visual_review(self):
        engine = self.s.engine
        job = {"mode":"doc", "profile":"quick", "options":{
            "speakerNotes":True, "narrationAudio":False, "animations":"none", "visualReview":False,
        }}
        self.assertIn("视觉巡检：关闭", "\n".join(engine._options_lines(job, "fixture")))
        self.assertNotIn("逐页视觉巡检", engine._production_handoff(job))
        self.assertIn("最终静态检查", engine._production_handoff(job))
        job["options"]["visualReview"] = True
        self.assertIn("studio_render_review", "\n".join(engine._options_lines(job, "fixture")))
        self.assertIn("逐页视觉巡检", engine._production_handoff(job))

    def test_cancelling_during_authoring_repair_keeps_its_final_timings(self):
        entered = threading.Event()

        def stage_engine(job, emit, cancel):
            emit({"state":"running", "stage":"正在修正当前成稿"})
            entered.set()
            self.assertTrue(cancel.wait(3))
            emit({"state":"cancelled", "milestones":{"repair_started":150, "repair_finished":153},
                  "workTimings":{"repair":2.25},
                  "activity":[{"code":"repairing","at":150}]})

        with patch.object(self.s.engine, "run", side_effect=stage_engine):
            jid = self.task(pages=3)
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.req(f"/api/jobs/{jid}/cancel", "POST")[0], 202)
            result = self.wait(jid)
        self.assertEqual(result["state"], "cancelled")
        self.assertEqual(result["timings"]["repair"], 3)
        self.assertEqual(result["workTimings"]["repair"], 2.25)
        self.assertEqual(result["activity"][0]["code"], "repairing")
        self.assertEqual(self.s._job_timings({"state":"queued", "created":100}, 105), {"queue":5})

    def test_automatic_pages_finish_when_visual_inspection_errors_or_stalls(self):
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        local_engine = self.root / "automatic-pages-engine"
        local_engine.write_text(f'''#!{sys.executable}
import hashlib
import json
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
project = next(Path("projects").iterdir())
slide = project / "svg_output/00.svg"
slide.parent.mkdir(exist_ok=True)
slide.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text y="20">Auto</text></svg>')
report = project / "validation/svg_quality_report.json"
report.parent.mkdir(exist_ok=True)
report.write_text(json.dumps({{
    "schema":"ppt-master.svg-quality-report.v1", "stage":"final", "categories":{{"blocking":{{"count":0}}}},
    "source_fingerprint":{{"algorithm":"sha256", "files":[{{"file":slide.name, "sha256":hashlib.sha256(slide.read_bytes()).hexdigest()}}]}},
}}))
if "巡检失败用例" in prompt or "巡检无响应案例" in prompt:
    Path("tmp/studio-visual-review-started").touch()
else:
    Path("tmp/studio-authoring-ready").touch()
print(json.dumps({{"type":"tool_result", "status":"completed"}}), flush=True)
if "巡检失败用例" in prompt:
    print(json.dumps({{"type":"error", "code":"IMAGE_UNSUPPORTED_MODEL", "message":"fixture: cannot inspect image"}}), flush=True)
    sys.exit(1)
time.sleep(20)
''', encoding="utf-8")
        local_engine.chmod(0o700)

        def finish_deck(_job, project, *_args):
            return self.s.ROOT / self.create_deck(project.name, "Auto", base=project.parent, canvas=(1280, 720))

        with (patch.object(self.s.engine, "run", self.real_engine_run),
              patch.object(self.s.engine, "DSH", local_engine),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES),
              patch.object(self.s.engine, "VISUAL_REVIEW_IDLE_SECONDS", 0.15),
              patch.object(self.s, "_visual_review_ready", return_value=True),
              patch.object(self.s.production, "finish", side_effect=finish_deck)):
            for prompt, visual in (("自动页数", False), ("巡检失败用例", True), ("巡检无响应案例", True)):
                with self.subTest(prompt=prompt):
                    jid = self.task(prompt, ratio="ppt169", model="deepseek-flash", options={
                        "speakerNotes":False, "narrationAudio":False, "animations":"none", "visualReview":visual, "authoring":"freeform"})
                    try:
                        job = self.wait(jid, timeout=8)
                        self.assertEqual(job["state"], "done", job.get("error"))
                        self.assertIsNone(job["targetPages"])
                        self.assertEqual(len(job["pages"]), 1)
                        self.assertIn("download", job["actions"])
                        self.assertEqual(job.get("reviewPendingPages", []), [1] if visual else [])
                        if visual:
                            self.assertIn("visual_review_deferred", [event["code"] for event in job["activity"]])
                            _, artifact = self.req(f"/api/jobs/{jid}/artifacts")
                            self.assertEqual(artifact["reviewPendingPages"], [1])
                            _, work = self.req("/api/projects/" + urllib.parse.quote(job["project"]))
                            self.assertEqual(work["reviewPendingPages"], [1])
                            self.assertEqual(self.req("/api/file?path=" + urllib.parse.quote(artifact["pptx"]))[0], 200)
                        else:
                            self.assertIn("authoring_ready", job["milestones"])
                    except AssertionError as exc:
                        log = self.s.JOBS / jid / "engine.log"
                        self.fail(f"{exc}\n{log.read_text() if log.is_file() else ''}")
                    finally:
                        if jid in self.s.QUEUE.running_ids() and self.s.get_job(jid)["state"] not in self.s.TERMINAL:
                            self.s.request_cancel(jid)

    def test_empty_output_and_duplicate_retry(self):
        jid=self.task("空交付",pages=2)
        self.assertEqual(self.wait(jid)["error"]["code"],"no_artifact")
        with ThreadPoolExecutor() as pool:
            replies=list(pool.map(lambda _:self.req(f"/api/jobs/{jid}/retry","POST"),range(6)))
        self.assertTrue(all(code==201 for code,_ in replies))
        ids={job["id"] for _,job in replies}
        self.assertEqual(len(ids),1)
        retry=self.wait(ids.pop())
        self.assertEqual((retry["prompt"],retry["targetPages"],retry["retryOf"]),("空交付",2,jid))
        self.assertEqual(self.req(f"/api/jobs/{jid}","DELETE")[0],204)
        self.assertEqual(self.req(f"/api/jobs/{jid}")[0],404)

    def test_cancelling_active_local_tool_releases_the_engine(self):
        started = self.root / "local-started"
        log = self.root / "local-tool.log"
        command = [sys.executable, "-c", "import sys, time; from pathlib import Path; "
                   "Path(sys.argv[1]).touch(); time.sleep(30)", str(started)]

        def local_engine(job, emit, cancel):
            emit({"state":"exporting", "stage":"正在根据成品重建逐页预览"})
            with self.assertRaises(InterruptedError):
                self.s.engine._run_job_tool(job["id"], cancel, command, self.root, os.environ, log, timeout=20)

        with patch.object(self.s.engine, "run", side_effect=local_engine):
            jid = self.task()
            deadline = time.monotonic() + 2
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(started.exists())
            process = self.s.engine.RUNNING[jid][0]
            self.assertEqual(self.req(f"/api/jobs/{jid}/cancel", "POST")[0], 202)
            self.assertEqual(self.wait(jid)["state"], "cancelled")
            self.assertIsNotNone(process.returncode)
            self.assertNotIn(jid, self.s.engine.RUNNING)

        with self.assertRaises(subprocess.TimeoutExpired):
            self.s.engine._run_job_tool(jid, threading.Event(), [sys.executable, "-c", "import time; time.sleep(30)"],
                                        self.root, os.environ, log, timeout=.15)
        self.assertNotIn(jid, self.s.engine.RUNNING)

    def test_worker_handoff_publishes_before_cleaning_staging(self):
        def stage_engine(job, emit, cancel):
            emit(self.stage_test_deck(job["id"], 3, job["workspace"]))

        with patch.object(self.s.engine, "run", side_effect=stage_engine):
            jid = self.task(pages=3)
            job = self.wait(jid)
        self.assertEqual(job["state"], "done", job.get("error"))
        self.assertEqual(len(job["pages"]), 3)
        self.assertIn("download", job["actions"])
        self.assertEqual(job["milestones"]["exported"], 101)
        self.assertEqual(job["message"], "已完成检查")
        self.assertTrue((self.s.ROOT / job["artifacts"]["pptx"]).is_file())
        self.assertTrue((self.s.PROJECTS / job["workspace"] / ".studio-delivery").is_file())
        self.assertEqual(self.req("/api/projects")[1]["items"][0]["id"], job["workspace"])
        deadline = time.monotonic() + 3
        while self.s.QUEUE.stats()["running"] and time.monotonic() < deadline:
            time.sleep(.01)
        self.assertFalse((self.s.JOBS / jid / "run").exists())
        self.assertFalse((self.s.JOBS / jid / "prepared.json").exists())

    def test_archive_validation_leaves_status_and_cancellation_available(self):
        staged, verifying, resume = (threading.Event() for _ in range(3))
        original = self.s.delivery.presentation

        def stage_engine(job, emit, cancel):
            result = self.stage_test_deck(job["id"], 3, job["workspace"])
            staged.set()
            emit(result)

        def hold_second_validation(*args, **kwargs):
            if staged.is_set():
                verifying.set()
                self.assertTrue(resume.wait(3))
            return original(*args, **kwargs)

        with patch.object(self.s.engine, "run", side_effect=stage_engine), \
             patch.object(self.s.delivery, "presentation", side_effect=hold_second_validation):
            try:
                jid = self.task(pages=3)
                self.assertTrue(verifying.wait(2))
                self.assertEqual(self.req(f"/api/jobs/{jid}")[0], 200)
                self.assertEqual(self.req(f"/api/jobs/{jid}/cancel", "POST")[0], 202)
            finally:
                resume.set()
            self.assertEqual(self.wait(jid)["state"], "cancelled")
            self.assertEqual(self.req("/api/projects")[1]["items"], [])

    def test_provider_quota_blocks_new_jobs_until_reset(self):
        until = int(time.time()) + 1000
        stamp = time.strftime("%Y-%m-%d %H:%M:%S +0000", time.gmtime(until))

        def rate_limit(job, emit, cancel):
            update = self.s.failed("RATE_LIMIT", f"AccountQuotaExceeded: It will reset at {stamp}.")
            update["error"]["retryAt"] = until
            emit(update)

        with patch.dict(os.environ, {"VOLCENGINE_API_KEY":"credential-before-rotation"}):
            with patch.object(self.s.engine, "run", side_effect=rate_limit):
                job = self.wait(self.task(model="kimi"))
            self.assertNotIn("quotaAccount", job)
            status, result = self.req("/api/jobs", "POST", {"prompt":"应等额度恢复","model":"kimi"})
            self.assertEqual(status, 429)
            self.assertEqual(result["retryAt"], until)
            self.assertEqual(self.req("/api/health")[1]["capabilities"]["model_quota"], {"kimi":until})
            self.assertEqual(self.s.quota.read(self.s.QUOTA_DB, self.s._quota_account("kimi"), until - 1), until)
        with patch.dict(os.environ, {"VOLCENGINE_API_KEY":"different-credential"}):
            self.assertEqual(self.req("/api/health")[1]["capabilities"]["model_quota"], {})
            self.assertEqual(self.wait(self.task(model="kimi"))["state"], "done")
        self.wait(self.task(model="deepseek-flash"))
