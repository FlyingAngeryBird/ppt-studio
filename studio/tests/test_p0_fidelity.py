"""The direct authoring route gates publication on current notes and rendered review."""

import importlib.util
import io
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

from _p0_harness import P0Harness


AUTHOR = '''import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

prompt = sys.stdin.read()
project = next(Path("projects").iterdir())
slide = project / "svg_output/01_title.svg"
slide.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                 '<rect width="1280" height="720" fill="#f4f6f8"/>'
                 '<text x="55" y="140" font-size="38" fill="#15314a">Metric 12%</text></svg>')
notes = project / "notes"
notes.mkdir(exist_ok=True)
(notes / "01_title.md").write_text("The measurement is twelve percent.\\n")
scripts = Path("skills/ppt-master/scripts")

def studio(action, **args):
    directory = Path(os.environ["STUDIO_FIDELITY_DIR"])
    token = secrets.token_hex(16)
    request = directory / "request.pending"
    request.write_text(json.dumps({"token": token, "action": action, **args}))
    request.replace(directory / "request.json")
    response = directory / "response.json"
    for _ in range(300):
        if response.exists():
            answer = json.loads(response.read_text())
            if answer["token"] == token:
                return answer["value"]
        time.sleep(0.05)
    raise RuntimeError("No response from Studio")

def event(**fields):
    print(json.dumps(fields), flush=True)

subprocess.run([sys.executable, str(scripts / "svg_quality_checker.py"), str(project),
                "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"], check=True)
if "跳过备注同步" not in prompt:
    material = studio("content")
    studio("notes", revision=material["revision"])
if "跳过视觉复核" not in prompt:
    image = studio("render")[0]["image"]
    event(type="tool_call", callId="picture", tool="read_image", input={"file_path": image})
    assert Path(image).read_bytes().startswith(b"\\x89PNG")
    event(type="tool_result", callId="picture", status="completed")
    time.sleep(0.2)  # Let the session observer receive the tool result before registering it.
    studio("register")
subprocess.run([sys.executable, str(scripts / "svg_to_pptx.py"), str(project), "--quick-generate",
                "--with-notes", "--no-animations"], check=True)
event(type="final", text="Artifact fixture complete")
'''


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class DirectFidelityTest(P0Harness):
    def test_old_http_options_still_gate_notes_and_visual_review(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
        executable = self.root / "fixture-author"
        executable.write_text(f"#!{sys.executable}\n" + AUTHOR, encoding="utf-8")
        executable.chmod(0o700)
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        with (patch.object(self.s.engine, "run", self.real_engine_run),
              patch.object(self.s.engine, "DSH", executable),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES)):
            expected = [("跳过备注同步", "讲稿与最终页面未同步"),
                        ("跳过视觉复核", "须查看当前整页渲染"), ("核对实际交付", None)]
            for title, reason in expected:
                with self.subTest(title=title):
                    jid = self.task(title, pages=1, ratio="ppt169", model="deepseek-flash",
                                    options={"visualReview": True, "speakerNotes": True, "iconStyle": "none", "authoring":"freeform"})
                    result = self.wait(jid, timeout=35)
                    if reason:
                        self.assertEqual(result["state"], "failed", result)
                        self.assertIn(reason, result["error"]["message"])
                        self.assertNotIn("download", result["actions"])
                    else:
                        log = self.s.JOBS / jid / "engine.log"
                        self.assertEqual(result["state"], "done", (result.get("error"), log.read_text()[-1600:]))
                        self.assertIn("download", result["actions"])
                        self.assertEqual(result["fidelityCounts"]["registeredPages"], 1)
                        self.assertFalse(result.get("reviewPendingPages"))
                        path = "/api/projects/" + quote(result["project"], safe="") + "/export/"
                        status, pdf = self.req(path + "pdf")
                        self.assertEqual(status, 200)
                        self.assertTrue(pdf.startswith(b"%PDF"))
                        status, png = self.req(path + "png")
                        self.assertEqual(status, 200)
                        with zipfile.ZipFile(io.BytesIO(png)) as archive:
                            self.assertTrue(archive.read("slide-001.png").startswith(b"\x89PNG"))
                        project_path = path.removesuffix("/export/")
                        status, edit = self.req(project_path + "/slides/0/text")
                        self.assertEqual(status, 200)
                        status, submitted = self.req(project_path + "/postprocess", "POST", {
                            "action": "text", "page": 0, "pptx": result["artifacts"]["pptx"], "version": edit["version"],
                            "updates": [{"index": 0, "text": "Metric 13%"}],
                        })
                        self.assertEqual(status, 201, submitted)
                        edited = self.wait(submitted["id"], timeout=35)
                        if edited["state"] != "done":
                            log = self.s.JOBS / edited["id"] / "engine.log"
                            self.fail((edited, log.read_text()[-1800:] if log.is_file() else ""))
                        _, current = self.req(project_path + "/slides/0/text")
                        self.assertEqual(current["fields"][0]["text"], "Metric 13%")
                        _, preserved = self.req(project_path + "/notes")
                        self.assertIn("twelve percent", preserved["items"][0]["text"])
