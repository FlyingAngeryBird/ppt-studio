"""Offline protocol test of workspace discovery, Bash and read_image in the installed Harness."""

import base64
import hashlib
import http.server
import ipaddress
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

STUDIO = Path(__file__).resolve().parents[1]
if str(STUDIO) not in sys.path:
    sys.path.insert(0, str(STUDIO))

from engine_core import isolation, task_proxy


ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "engine/policies/studio-workspace-discovery.mjs"
TASK_MARKER = "studio-fixture-staged-instructions"
CUSTOM_MARKER = "studio-fixture-caller-instructions"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAFElEQVR4nGMUMgljwAaYsIoOWgkAf2wArPWKXc8AAAAASUVORK5CYII=")


@unittest.skipUnless(sys.platform == "darwin", "The offline fixture uses the macOS network fence")
class HarnessDiscoveryTest(unittest.TestCase):
    def test_installed_harness_discovers_instructions_runs_bash_and_reads_an_image_inside_the_fence(self):
        modules = Path(os.environ.get("PPT_STUDIO_DSH_MODULES") or ROOT / "engine/node_modules").resolve()
        if not (modules / "@deepseek-ai/dsh/lib/bin.js").is_file():
            self.skipTest("Set PPT_STUDIO_DSH_MODULES to the installed Harness dependencies")
        seen = []
        calls = [
            ("bash", {"command": "printf 'offline-bash-ok' > tmp/harness-bash.txt && cat tmp/harness-bash.txt",
                      "description": "Run a task-local Bash command"}),
            ("read_image", {"file_path": "tmp/large.png"}),
            ("read_image", {"file_path": "tmp/sample.png"}),
        ]

        class Completion(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                payload_text = json.dumps(payload)
                seen.append((TASK_MARKER in payload_text, CUSTOM_MARKER in payload_text))
                index = len(seen) - 1
                if index < len(calls):
                    tool, arguments = calls[index]
                    result = {"role": "assistant", "tool_calls": [{"index": 0, "id": f"call-{index}",
                              "type": "function", "function": {"name": tool,
                              "arguments": json.dumps(arguments)}}]}
                    reason = "tool_calls"
                else:
                    self.server.tool_results = [message for message in payload["messages"]
                                                if message.get("role") == "tool"]
                    self.server.image_input = "data:image/png;base64," in payload_text
                    result = {"role": "assistant", "content": "Fixture complete"}
                    reason = "stop"
                messages = [{"delta": result, "finish_reason": None}, {"delta": {}, "finish_reason": reason}]
                chunks = [{"id": "local-discovery", "object": "chat.completion.chunk", "model": "stub",
                           "choices": [{"index": 0, **message}]} for message in messages]
                data = ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
                        + "data: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        with tempfile.TemporaryDirectory() as directory:
            outer = Path(directory).resolve()
            work = outer / "run"
            work.mkdir()
            (outer / ".git").mkdir()
            (work / "AGENTS.md").write_text(TASK_MARKER, encoding="utf-8")
            (work / "OVERRIDE.md").write_text(CUSTOM_MARKER, encoding="utf-8")
            (work / "skills").mkdir()
            (work / "tmp").mkdir()
            (work / "tmp/sample.png").write_bytes(PNG)
            (work / "tmp/large.png").write_bytes(PNG + bytes(1024))
            home = work / "home"
            home.mkdir()
            (home / "cordis.patch.yml").write_text(
                "- id: agent-instructions\n"
                "  config: !!js \"({maxBytes: 32000, instructionFileCandidates: ['AGENTS.md', 'OVERRIDE.md']})\"\n"
                "- id: skill-filesystem\n"
                "  config: {watch: false}\n"
                "- id: attachment-local\n"
                "  config: !!js '({maxImageBytes: 1024})'\n",
                encoding="utf-8",
            )
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Completion)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                runtime_patch = work / ".studio-runtime.json"
                overlays = [
                    {"id": "session-title-llm", "disabled": True},
                    {"id": "agent-instructions", "disabled": True},
                    {"id": "skill-filesystem", "disabled": True},
                    {"id": "sandbox", "disabled": True},
                    {"id": "attachment-local", "disabled": True},
                    {"insert": [{"id": "studio-workspace-discovery", "name": str(POLICY)},
                                {"id": "studio-task-sandbox", "name": str(POLICY.with_name("studio-task-sandbox.mjs"))}]},
                    {"id": "llm-pi-ai", "config": {"providers": {"local-fixture": {
                        "apiKeyEnv": "PPT_DISCOVERY_FIXTURE", "api": "openai-completions",
                        "baseURL": f"http://fixture.studio.example:{server.server_port}/v1",
                        "models": [{"id": "stub", "name": "Stub", "input": ["text", "image"],
                                    "contextWindow": 32768, "maxTokens": 2048}],
                    }}}},
                    {"id": "agent-default-model", "config": {"provider": "local-fixture", "model": "stub"}},
                ]
                runtime = SimpleNamespace(ROOT=ROOT, DSH=ROOT / "engine/dsh.sh", ENGINE_POLICIES_DIR=POLICY.parent)
                attachments = POLICY.with_name("studio-task-attachments.mjs")
                launcher = isolation.stage_runtime_policies(runtime, work, overlays, supporting=(attachments,))
                runtime_patch.write_text(json.dumps(overlays), encoding="utf-8")
                env = {key: os.environ[key] for key in ("PATH", "LANG", "HOME") if key in os.environ}
                env.update(PPT_STUDIO_DSH_HOME=str(home), PPT_STUDIO_DSH_MODULES=str(modules),
                           PPT_DISCOVERY_FIXTURE="local-protocol-stub")
                resources = isolation.harness_configuration(runtime, work, env)
                env = isolation.child_environment(work, env, python=sys.executable)
                public = ipaddress.ip_address("93.184.216.34")

                def resolve(host, port, _fallback):
                    self.assertEqual((host, port), ("fixture.studio.example", server.server_port))
                    return (public,)

                def dial(proxy, target, port):
                    self.assertEqual((proxy, target, port), (None, public, server.server_port))
                    return socket.create_connection(("127.0.0.1", port), timeout=4)

                with (patch.object(task_proxy.Route, "from_environment", return_value=task_proxy.Route(None, None, (), False)),
                      patch.object(task_proxy, "_public_addresses", side_effect=resolve),
                      patch.object(task_proxy, "_connect", side_effect=dial)):
                    proc = isolation.spawn([
                        str(launcher), "headless", "--patch", str(runtime_patch), "--json",
                        "--permission-mode", "workspace-write", "--approval-policy", "never", "-",
                    ], work, env, python=sys.executable, extra_read=resources, agent=True,
                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    try:
                        _, stderr = proc.communicate("Offline startup and instruction discovery sample.", timeout=25)
                        self.assertEqual(proc.returncode, 0, stderr[-1600:])
                    finally:
                        isolation.terminate(proc)
                self.assertNotIn("entry did not activate", stderr)
                self.assertNotIn("ValidationError", stderr)
                self.assertNotIn("maxBytes missing", stderr)
                self.assertEqual(seen, [(True, True)] * 4, stderr[-1600:])
                expected = json.dumps(server.tool_results)
                self.assertIn("offline-bash-ok", expected)
                self.assertIn("exceeds the 1024-byte limit", expected)
                self.assertTrue(server.image_input, expected[:2500])
                attachment, = Path(env["DSH_HOME"]).glob("attachments/v1/objects/*/*")
                self.assertEqual(attachment.stat().st_nlink, 1)
                self.assertEqual(attachment.name, hashlib.sha256(attachment.read_bytes()).hexdigest())
                self.assertEqual((work / "tmp/harness-bash.txt").read_text(), "offline-bash-ok")
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
