"""Check narration's exact CLI and library caller across the managed task boundary."""

import ipaddress
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))

from engine_core import isolation, narration_proxy, task_proxy, workspace


class NarrationProxyTest(unittest.TestCase):
    def test_only_the_managed_websocket_uses_an_explicit_proxy(self):
        calls = []

        class ClientSession:
            def ws_connect(self, url, **options):
                calls.append((url, options))

        connect = ClientSession.ws_connect

        def official():
            ClientSession().ws_connect("wss://openai.fixture/rt", headers={"Keep": "unchanged"})
            ClientSession().ws_connect("wss://edge.fixture/speech", proxy=None, compress=15)
            return 23

        broker = "http://127.0.0.1:44123"
        with (patch.object(narration_proxy, "_upstream", return_value=SimpleNamespace(main=official)),
              patch.dict(sys.modules, {"aiohttp": SimpleNamespace(ClientSession=ClientSession)})):
            with patch.dict(os.environ, {"https_proxy": broker}, clear=True):
                self.assertEqual(narration_proxy.main(), 23)
            with patch.dict(os.environ, {"https_proxy": broker, "STUDIO_TASK_HTTP_PROXY": "1"}, clear=True):
                self.assertEqual(narration_proxy.main(), 23)
            with patch.dict(os.environ, {"https_proxy": "http://remote.fixture:44123", "STUDIO_TASK_HTTP_PROXY": "1"}, clear=True):
                with self.assertRaisesRegex(ValueError, "managed narration proxy"):
                    narration_proxy.main()

        self.assertIs(ClientSession.ws_connect, connect)
        self.assertEqual(calls, [
            ("wss://openai.fixture/rt", {"headers": {"Keep": "unchanged"}}),
            ("wss://edge.fixture/speech", {"proxy": None, "compress": 15}),
            ("wss://openai.fixture/rt", {"headers": {"Keep": "unchanged"}, "proxy": broker}),
            ("wss://edge.fixture/speech", {"proxy": broker, "compress": 15}),
        ])

    def test_linux_staging_leaves_the_official_entrypoint_untouched(self):
        with tempfile.TemporaryDirectory() as folder:
            scripts = Path(folder)
            official = scripts / "notes_to_audio.py"
            official.write_bytes(b"stock narration entrypoint\n")
            with patch.object(narration_proxy.sys, "platform", "linux"):
                narration_proxy.stage(scripts)
            self.assertEqual(list(scripts.iterdir()), [official])
            self.assertEqual(official.read_bytes(), b"stock narration entrypoint\n")

    @unittest.skipUnless(sys.platform == "darwin", "Requires macOS Seatbelt")
    def test_actual_openai_and_edge_tools_send_tls_through_the_task_proxy(self):
        if not find_spec("aiohttp") or not find_spec("edge_tts"):
            self.skipTest("PPT Master narration dependencies are not installed")
        if subprocess.run([str(isolation.SEATBELT), "-p", "(version 1) (allow default)", "/usr/bin/true"],
                          capture_output=True).returncode:
            self.skipTest("The surrounding process sandbox disallows nested Seatbelt")

        class Upstream(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(5)
                first = self.rfile.readline().split()
                while self.rfile.readline() not in {b"\r\n", b""}:
                    pass
                if not first or first[0] != b"CONNECT":
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                header = self.rfile.read(5)
                if len(header) == 5 and header[0] == 22:
                    trace.append((first[1], self.rfile.read(int.from_bytes(header[3:5], "big"))))

        trace = []
        source_skill = STUDIO.parent / "ppt-master/skills/ppt-master"
        with (socketserver.ThreadingTCPServer(("127.0.0.1", 0), Upstream) as upstream,
              tempfile.TemporaryDirectory() as folder):
            upstream.daemon_threads = True
            worker = threading.Thread(target=upstream.serve_forever, kwargs={"poll_interval": .02}, daemon=True)
            worker.start()
            work = Path(folder).resolve()
            skill = work / "skills/ppt-master"
            workspace.stage_skill(source_skill, skill)
            scripts = skill / "scripts"
            original = source_skill / "scripts/notes_to_audio.py"
            stock = scripts / f"{narration_proxy.UPSTREAM}.py"
            self.assertEqual(stock.read_bytes(), original.read_bytes())
            project = work / "project"
            (project / "notes").mkdir(parents=True)
            (project / "notes/01.md").write_text("An isolated narration fixture.\n")
            public = ipaddress.ip_address("93.184.216.34")
            proxy = f"http://127.0.0.1:{upstream.server_address[1]}"
            route = task_proxy.Route(proxy, proxy, (), False)
            env = isolation.child_environment(work, {"PATH": os.environ.get("PATH", os.defpath),
                                                     "OPENAI_API_KEY": "synthetic-local-fixture"}, python=sys.executable)
            try:
                with (patch.object(task_proxy.Route, "from_environment", return_value=route),
                      patch.object(task_proxy, "_public_addresses", return_value=(public,)) as resolve):
                    for options in (("--provider", "openai", "--voice-id", "marin"), ("--voice", "en-US-GuyNeural")):
                        process = isolation.spawn([sys.executable, str(scripts / "notes_to_audio.py"), str(project), *options],
                                                   work, env, python=sys.executable,
                                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                   text=True)
                        try:
                            stdout, stderr = process.communicate(timeout=20)
                            # The fixture receives the real ClientHello and deliberately ends the tunnel before audio.
                            self.assertNotEqual(process.returncode, 0, stdout)
                            self.assertNotIn("Operation not permitted", stderr)
                        finally:
                            isolation.terminate(process)
                    hosts = {call.args[0] for call in resolve.call_args_list}
                self.assertIn("api.openai.com", hosts)
                self.assertIn("speech.platform.bing.com", hosts)
                self.assertTrue(any(b"api.openai.com" in packet for _, packet in trace))
                self.assertTrue(any(b"speech.platform.bing.com" in packet for _, packet in trace))
                self.assertEqual({destination for destination, _ in trace}, {b"93.184.216.34:443"})
                self.assertFalse((project / "audio/manifest.json").exists())
            finally:
                upstream.shutdown()
                worker.join()
