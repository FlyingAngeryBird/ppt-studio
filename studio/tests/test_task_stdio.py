"""The formal worker preserves confined stdio and retains host diagnostics."""

import os
import shutil
import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from _p0_harness import P0Harness


FD_PROBE = """import os, sys
for fd in (0, 1, 2):
    os.fstat(fd)
sys.stderr.write("start-stderr:" + "e" * 150000 + ":end-stderr\\n")
"""


@unittest.skipUnless(sys.platform in {"darwin", "linux"}, "Requires task isolation")
class TaskStdioTest(P0Harness):
    def test_formal_http_queue_keeps_harness_stderr_as_a_pipe(self):
        if not self.s.engine.isolation_status()["available"]:
            self.skipTest("Task isolation unavailable")
        if not (git := shutil.which("git")):
            self.skipTest("Git is required for the nested checkout regression")
        subprocess.run([git, "init", "--quiet", str(self.root)], check=True)
        hidden_config = self.root / ".git/config"
        self.assertTrue(hidden_config.is_file())
        launcher = self.root / "stdio-harness"
        launcher.write_text(
            f"#!{sys.executable}\n" + FD_PROBE + f"hidden_config = {str(hidden_config)!r}\n" + """
import json
from pathlib import Path
sys.stdin.read()
overlays = json.loads(Path(".studio-runtime.json").read_text())
model = next(entry["config"] for entry in overlays if entry.get("id") == "agent-default-model")
assert model["model"] == "deepseek-flash" and model["reasoningEffort"] == "low"
for plugin in ("agent-instructions", "skill-filesystem"):
    assert next(entry for entry in overlays if entry.get("id") == plugin) == {"id": plugin, "disabled": True}
discovery = next(entry for overlay in overlays for entry in overlay.get("insert", ())
                 if entry["id"] == "studio-workspace-discovery")
assert Path(discovery["name"]).is_relative_to(Path.cwd() / ".studio-inputs")
assert Path(discovery["name"]).is_file()
assert Path("AGENTS.md").is_file()
assert Path("skills/ppt-master/SKILL.md").is_file()
try:
    Path(hidden_config).read_bytes()
except PermissionError:
    pass
except FileNotFoundError:
    pass  # The Linux namespace hides the repository.
else:
    raise AssertionError("The confined child could read the parent Git repository")
print(json.dumps({"type": "session", "sessionId": "session-00000000-0000-0000-0000-000000000001"}))
print(json.dumps({"type": "error", "code": "MISSING_CREDENTIAL", "message": "Offline test"}))
""", encoding="utf-8",
        )
        launcher.chmod(0o700)
        self.s.TEMPLATES.mkdir(parents=True)
        with (patch.object(self.s.engine, "run", self.real_engine_run),
              patch.object(self.s.engine, "DSH", launcher),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES)):
            status, posted = self.req("/api/agent-turns", "POST", {
                "action": "message", "text": "制作方案", "settings": {
                    "mode": "dialog", "profile": "standard", "model": "deepseek-flash",
                    "options": {"researchBoundary": "closed", "reasoningEffort": "high"},
                },
            })
            self.assertEqual(status, 201, posted)
            job = self.wait(posted["id"], timeout=15)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["error"]["code"], "MISSING_CREDENTIAL")
        self.assertTrue(job["sessionId"])
        log = self.s.JOBS / job["id"] / "engine.log"
        self.assertEqual(log.read_text(encoding="utf-8"), "start-stderr:" + "e" * 150000 + ":end-stderr\n")

    def test_local_tool_merges_both_streams_into_the_host_log(self):
        if not self.s.engine.isolation_status()["available"]:
            self.skipTest("Task isolation unavailable")
        work = self.root / "local/run"
        (work / "tmp").mkdir(parents=True)
        log = work.parent / "engine.log"
        code = self.s.engine._run_job_tool(
            "local", threading.Event(),
            [sys.executable, "-c", FD_PROBE + "print('local-stdout')\n"],
            work, os.environ, log, timeout=15,
        )
        self.assertEqual(code, 0)
        self.assertEqual(log.read_text(encoding="utf-8"),
                         "start-stderr:" + "e" * 150000 + ":end-stderr\nlocal-stdout\n")
