"""P0 recovery integration tests."""

from _p0_harness import P0Harness
from engine_core import editorial
from engine_core.fidelity import Fidelity

import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET


class P0Recovery(P0Harness):
    def test_store_and_migration(self):
        store=self.s.store
        job={"id":"old","state":"done","created":1}
        self.s._persist_file(job)
        self.assertEqual(store.import_legacy(self.s.JOBS),1)
        self.assertEqual(store.import_legacy(self.s.JOBS),0)
        self.assertEqual(store.get("old")["deliveryStatus"],"needs_review")
        store.upsert({**job,"state":"failed"})
        self.assertEqual(store.all_jobs()[0]["state"],"failed")
        self.assertTrue(store.delete("old"))
        self.assertEqual(store.import_legacy(self.s.JOBS),0)
        self.assertIsNone(store.get("old"))

    def test_claim_write_failure_has_retriable_terminal_state(self):
        real_upsert = self.s.store.upsert

        def upsert(job):
            if job["state"] == "preparing" and job["title"] == "领取任务失败":
                raise OSError("fixture: cannot persist claim")
            return real_upsert(job)

        with patch.object(self.s.store, "upsert", side_effect=upsert):
            job_id = self.task("领取任务失败")
            failed = self.wait(job_id)
        self.assertEqual(failed["state"], "failed")
        self.assertIn("retry", failed["actions"])
        self.assertNotIn(job_id, self.s.CANCEL_EVENTS)
        response, retry = self.req(f"/api/jobs/{job_id}/retry", "POST")
        self.assertEqual(response, 201)
        self.assertEqual(self.wait(retry["id"])["state"], "done")

    def test_persistent_claim_write_failure_exposes_degraded_storage(self):
        real_upsert = self.s.store.upsert

        def upsert(job):
            if job["state"] != "queued":
                raise OSError("fixture: storage remains unavailable")
            return real_upsert(job)

        with patch.object(self.s.store, "upsert", side_effect=upsert):
            job_id = self.task("任务写入异常")
            failed = self.wait(job_id)
            self.assertEqual(failed["error"]["code"], "storage_unavailable")
            self.assertEqual(self.req("/api/health")[1]["storage"], "degraded")
            self.assertEqual(self.req("/api/jobs", "POST", {"prompt":"新任务"})[0], 503)

    def test_cancel_claim_race(self):
        self.gate.clear()
        with ThreadPoolExecutor() as pool:
            for i in range(5):
                job=self.task(f"竞速{i}")
                req=pool.submit(self.req,f"/api/jobs/{job}/cancel","POST")
                status,data=req.result()
                self.assertEqual(status,202)
                self.gate.set()
                self.assertEqual(self.wait(job)["state"],"cancelled")
                if data["state"]=="cancelled":
                    self.assertNotIn(job,self.started)
                self.gate.clear()

    def test_provider_interruption_can_retry_with_existing_material(self):
        def interrupted(job, emit, cancel):
            if job.get("retryOf"):
                self.run_engine(job, emit, cancel)
            else:
                emit(self.s.failed("QUOTA", "Insufficient Balance"))

        source = self.upload("retry-brief.md", b"Existing source material")
        with patch.object(self.s.engine, "run", side_effect=interrupted):
            jid = self.task("生成交付", mode="doc", model="deepseek-flash", pages=2, sources=[source])
            failed = self.wait(jid)
            self.assertEqual(failed["error"]["code"], "QUOTA")
            self.assertIn("retry", failed["actions"])
            with self.s.JOBS_LOCK:
                saved = self.s.JOBS_STATE[jid]
                self.s._persist({**saved, "error": {**saved["error"], "retryable":False}})
            self.assertTrue(self.req(f"/api/jobs/{jid}")[1]["retryable"])
            status, retried = self.req(f"/api/jobs/{jid}/retry", "POST")
            self.assertEqual(status, 201)
            retry = self.wait(retried["id"])
            self.assertEqual((retry["state"], retry["model"], retry["sources"], retry["targetPages"], retry["retryOf"]),
                             ("done", "deepseek-flash", [source], 2, jid))

    def test_export_retry_after_restart_reuses_all_pages_and_recorded_narration(self):
        import wave
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        executable = self.root / "author"
        executable.write_text(f"#!{sys.executable}\n" + """import json, os, secrets, subprocess, sys, time
from pathlib import Path
sys.stdin.read()
project = next(Path("projects").iterdir())
for folder in ("svg_output", "validation", "notes"):
    (project / folder).mkdir(exist_ok=True)
notes = []
for page in range(1, 13):
    stem = f"{page:02d}_example"
    svg = project / "svg_output" / (stem + ".svg")
    svg.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" lang="en" width="1280" height="720" viewBox="0 0 1280 720"><g id="title"><text x="50" y="120" font-size="28">Page {page}</text></g></svg>')
    notes.append("# " + stem + "\\nThe page " + str(page) + " notes.")
(project / "notes/total.md").write_text("\\n\\n".join(notes))
(project / "animations.json").write_text(json.dumps({"version":1, "defaults":{"transition":{"effect":"fade","duration":0.4},"animation":{"effect":"none"}}, "slides":{}}))
subprocess.run([sys.executable, "skills/ppt-master/scripts/svg_quality_checker.py", str(project), "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"], check=True)
def studio(action, **args):
    directory = Path(os.environ["STUDIO_FIDELITY_DIR"])
    token = secrets.token_hex(16)
    request = directory / "request.pending"
    request.write_text(json.dumps({"token": token, "action": action, **args}))
    request.replace(directory / "request.json")
    response = directory / "response.json"
    for _ in range(100):
        if response.exists():
            answer = json.loads(response.read_text())
            if answer["token"] == token:
                return answer["value"]
        time.sleep(0.05)
    raise RuntimeError("No response from Studio")

snapshot = studio("content")
studio("notes", revision=snapshot["revision"])
print(json.dumps({"type":"final","text":"交付制页文件"}))
""")
        executable.chmod(0o700)
        tools_run = []
        real_tool = self.s.engine._run_job_tool

        def run_tool(jid, event, command, *args, **kwargs):
            script = Path(command[1]).name
            tools_run.append(script)
            if script == "svg_to_pptx.py" and tools_run.count(script) == 1:
                return 1  # Fail after all audio is on disk, before creating the PPTX.
            if script == "notes_to_audio.py":
                project = Path(command[2])
                directory = project / "audio"
                directory.mkdir(exist_ok=True)
                for slide in (project / "svg_output").glob("*.svg"):
                    with wave.open(str(directory / (slide.stem + ".wav")), "wb") as wav:
                        wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                        wav.writeframes(bytes(16000))
                return 0
            return real_tool(jid, event, command, *args, **kwargs)

        with (patch.object(self.s.engine, "run", self.real_engine_run),
              patch.object(self.s.engine, "DSH", executable),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES),
              patch.object(self.s.engine, "_run_job_tool", side_effect=run_tool)):
            jid = self.task("保留全稿重试导出", pages=12, ratio="ppt169", model="deepseek-flash",
                            options={"speakerNotes":True, "narrationAudio":True, "animations":"fade", "authoring":"freeform"})
            failed = self.wait(jid, timeout=30)
            self.assertEqual((failed["state"], failed.get("checkpointPages"), failed.get("exportCheckpoint")),
                             ("failed", 12, jid), failed.get("error"))
            self.assertNotIn("download", failed["actions"])
            self.stop()
            self.init()
            self.assertTrue(self.s.export_checkpoint.read(self.s.JOBS / jid)["packagedInputs"])
            executable.unlink()
            first_calls = len(tools_run)
            with (patch.object(self.s, "_model_quota", return_value=time.time() + 300),
                  patch.object(editorial, "verify") as editorial_check,
                  patch.object(Fidelity, "validate_notes") as notes_check):
                status, retry = self.req(f"/api/jobs/{jid}/retry", "POST")
                self.assertEqual(status, 201, retry)
                finished = self.wait(retry["id"], timeout=30)
            editorial_check.assert_not_called()
            notes_check.assert_not_called()
            log = self.s.JOBS / retry["id"] / "engine.log"
            self.assertEqual(finished["state"], "done", (finished.get("error"),log.read_text()[-1800:]))
            self.assertIn("download", finished["actions"])
            self.assertEqual(tools_run[first_calls:], ["svg_to_pptx.py"])
            with zipfile.ZipFile(self.s.ROOT / finished["artifacts"]["pptx"]) as archive:
                for index in range(1, 13):
                    page = ET.fromstring(archive.read(f"ppt/slides/slide{index}.xml"))
                    self.assertIsNotNone(page.find(".//{*}transition/{*}fade"))
                    self.assertIsNotNone(page.find(".//{*}audio"))
                    self.assertIn(f"ppt/notesSlides/notesSlide{index}.xml", archive.namelist())

    def test_graceful_restart_recovers_partial_production_without_resubmitting(self):
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        first = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><text y="20">keep</text></svg>'
        local_engine = self.root / "local-engine"
        local_engine.write_text(f'''#!{sys.executable}
import json
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
slides = next(Path("projects").iterdir()) / "svg_output"
slides.mkdir(parents=True, exist_ok=True)
first = {first!r}
if "Studio 已恢复上次中断前写好的 1 页" in prompt:
    assert (slides / "00.svg").read_bytes() == first
    assert not (slides / "01.svg").exists()
    print(json.dumps({{"type":"final", "text":"已补齐"}}))
else:
    (slides / "00.svg").write_bytes(first)
    (slides / "01.svg").write_text("<svg><incomplete")
    print(json.dumps({{"type":"tool_result", "status":"completed"}}), flush=True)
    time.sleep(60)
''', encoding="utf-8")
        local_engine.chmod(0o700)

        def finish_deck(_job, project, *_args):
            original = project / "svg_output/00.svg"
            before = original.read_bytes()
            path = self.create_deck(project.name, "本地成品", pages=2, base=project.parent, canvas=(1280, 720))
            original.write_bytes(before)
            return self.s.ROOT / path

        with (patch.object(self.s.engine, "run", self.real_engine_run),
              patch.object(self.s.engine, "DSH", local_engine),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES),
              patch.object(self.s.production, "finish", side_effect=finish_deck)):
            jid = self.task("重启后续做", pages=2, ratio="ppt169", model="deepseek-flash",
                            options={"speakerNotes":False, "narrationAudio":False, "animations":"none",
                                     "authoring":"freeform"})
            try:
                active = self.wait(jid, desired=("running",), timeout=8)
                self.assertEqual(len(active["pages"]), 1)
            except AssertionError as exc:
                log = self.s.JOBS / jid / "engine.log"
                self.fail(f"{exc}\n{log.read_text() if log.is_file() else ''}")
            finally:
                self.s.stop_runtime()
            self.stop()
            self.init()
            recovered = self.wait(jid)
            self.assertEqual((recovered["error"]["code"], recovered["checkpointPages"]), ("orphaned", 1))
            self.assertIn("retry", recovered["actions"])
            self.assertNotIn("download", recovered["actions"])
            self.assertEqual(self.s.QUEUE.running_ids(), [])
            status, retry = self.req(f"/api/jobs/{jid}/retry", "POST")
            self.assertEqual(status, 201)
            finished = self.wait(retry["id"])
            self.assertEqual(finished["state"], "done", finished.get("error"))
            self.assertEqual(finished["resumedPages"], 1)
            self.assertEqual((self.s.ROOT / finished["pages"][0]).read_bytes(), first)
            self.assertIn("download", finished["actions"])

    def test_recover_committed_and_fifo(self):
        self.stop()
        initial={"created":100,"updated":100,"mode":"dialog","prompt":"重启","sources":[],"pages":[],"targetPages":1}
        for offset, tag in enumerate(("first","second")):
            self.s.store.upsert({**initial,"id":tag,"state":"queued","workspace":tag,"project":tag,"created":100+offset})
        good={**initial,"id":"good","state":"exporting","workspace":"good","project":"good"}
        pptx=self.create_deck("good","success")
        good["commit"]=self.s._commit_for(good,{"artifacts":{"pptx":pptx}})
        self.s.store.upsert(good)
        bad={**initial,"id":"bad","state":"exporting","workspace":"bad","project":"bad"}
        pptx=self.create_deck("bad","corrupt")
        bad["commit"]=self.s._commit_for(bad,{"artifacts":{"pptx":pptx}})
        (self.s.ROOT/pptx).write_text("broken")
        self.s.store.upsert(bad)
        self.s.store.upsert({**initial,"id":"legacy","state":"done","pages":20,"artifacts":{"pptx":pptx}})
        self.s.store.upsert({**initial,"id":"revision","state":"running","project":"good","workspace":"old"})
        self.init()
        previous = self.wait("good")
        self.assertIn("download",previous["actions"])
        self.assertEqual(self.s._project_meta(self.s.PROJECTS/"good")["currentDelivery"]["job"],"good")
        self.assertNotIn("download",self.wait("legacy")["actions"])
        self.assertEqual(self.wait("legacy")["pages"],[])
        _, task_view = self.req("/api/tasks")
        self.assertEqual(next(j for j in task_view["items"] if j["id"] == "legacy")["pages"],20)
        self.assertEqual(self.wait("bad")["error"]["code"],"orphaned")
        self.assertEqual(self.wait("revision")["error"]["code"],"orphaned")
        self.assertEqual(self.wait("first")["state"],"done")
        self.assertEqual(self.wait("second")["state"],"done")
        self.assertEqual(self.started,["first","second"])

    def test_restart_recovers_verified_pptx_around_directory_move(self):
        self.stop()
        for index, jid in enumerate(("before_commit", "before_move", "after_move", "tampered", "cancelled_ready")):
            job = {"id":jid, "created":100+index, "updated":101, "mode":"dialog", "prompt":"重启",
                   "sources":[], "state":"exporting", "pages":[], "workspace":jid, "project":jid, "targetPages":3}
            result = self.stage_test_deck(jid, 3)
            if jid in {"before_move", "after_move"}:
                job["commit"] = self.s._commit_for(job, result)
            if jid == "after_move":
                stage = self.s.JOBS / jid / "run/projects" / jid
                (stage / ".studio-delivery").touch()
                stage.rename(self.s.PROJECTS / jid)
            if jid == "tampered":
                # A different, still-valid slide must also fail integrity.
                slide = next((self.s.JOBS / jid / "run/projects" / jid / "svg_output").glob("*.svg"))
                slide.write_bytes(slide.read_bytes() + b"\n")
            if jid == "cancelled_ready":
                job.update(state="stopping", cancelRequested=True)
            self.s.store.upsert(job)
        self.init()
        for jid in ("before_commit", "before_move", "after_move"):
            with self.subTest(jid=jid):
                state = self.wait(jid)
                self.assertEqual(state["state"], "done", state.get("error"))
                self.assertEqual(len(state["pages"]), 3)
                self.assertIn("download", state["actions"])
                self.assertFalse((self.s.JOBS / jid / "run").exists())
                self.assertEqual(self.s._project_meta(self.s.PROJECTS / jid)["currentDelivery"]["job"], jid)
        for jid, state in (("tampered", "failed"), ("cancelled_ready", "cancelled")):
            self.assertEqual(self.wait(jid)["state"], state)
            self.assertFalse((self.s.PROJECTS / jid).exists())
        self.assertEqual(self.started, [])

    def test_storage_read_only(self):
        self.stop()
        status={"id":"old","created":1,"updated":1,"state":"done","mode":"dialog","prompt":"测试"}
        self.s._persist_file(status)
        self.s.store._CONN.close()
        self.s.store._CONN=None
        self.s.store.DB_PATH.write_text("corrupt")
        self.init()
        _,health=self.req("/api/health")
        self.assertEqual(health["storage"],"degraded")
        self.assertEqual(health["queue"]["lanes"]["production"]["maxConcurrent"], 1)
        self.assertEqual(health["queue"]["lanes"]["planning"]["maxConcurrent"], 1)
        self.assertEqual(self.req("/api/jobs/old")[0],200)
        status,body=self.req("/api/jobs","POST",{"prompt":"试"})
        self.assertEqual((status,body["error"]["code"]),(503,"storage_unavailable"))
        self.assertEqual(self.req("/api/uploads?name=blocked.txt","POST",b"data")[0],503)
        self.assertEqual(self.req("/api/projects/missing","DELETE")[0],503)
