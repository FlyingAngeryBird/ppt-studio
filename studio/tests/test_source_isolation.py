"""Document and nested webpage conversion use the formal task isolation runner."""

import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))

import engine
from engine_core import isolation, task_proxy, workspace
from sources import materials, web_sources


class SourceIsolationTest(unittest.TestCase):
    def setUp(self):
        info = isolation.capability()
        if not info["available"]:
            self.skipTest(info["reason"])
        if sys.platform == "darwin":
            check = subprocess.run([str(isolation.SEATBELT), "-p", "(version 1) (allow default)", "/usr/bin/true"],
                                   capture_output=True, text=True)
            if "sandbox_apply: Operation not permitted" in check.stderr:
                self.skipTest("The surrounding process sandbox disallows nested Seatbelt; run from the host")
            self.assertEqual(check.returncode, 0, check.stderr)

    @unittest.skipUnless(sys.platform == "darwin", "The managed proxy uses macOS Seatbelt")
    def test_real_web_converter_fetches_through_proxy_and_rejects_local_redirect(self):
        seen = []
        body = (b"<html><head><title>Studio proxy fixture</title></head><body><article>"
                b"<h1>Captured through the managed proxy</h1><p>A real archived article.</p></article></body></html>")

        class Upstream(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(5)
                target = self.rfile.readline().split()[1]
                while self.rfile.readline() not in {b"", b"\r\n"}:
                    pass
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                path = self.rfile.readline().split()[1]
                while self.rfile.readline() not in {b"", b"\r\n"}:
                    pass
                seen.append((target, path))
                if path == b"/redirect":
                    self.wfile.write(b"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:7897/private\r\n"
                                     b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                else:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n"
                                     + f"Content-Length: {len(body)}\r\n\r\n".encode() + body)

        with tempfile.TemporaryDirectory() as directory, socketserver.ThreadingTCPServer(("127.0.0.1", 0), Upstream) as upstream:
            upstream.daemon_threads = True
            server = threading.Thread(target=upstream.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
            server.start()
            base = Path(directory).resolve()
            port = upstream.server_address[1]
            route = task_proxy.Route(f"http://127.0.0.1:{port}", None, (), False)
            try:
                for name, suffix in (("curl", "article"), ("requests", "article"), ("redirect", "redirect")):
                    with self.subTest(client=name):
                        work = base / name / "run"
                        (work / "tmp").mkdir(parents=True)
                        skill = work / "skills/ppt-master"
                        workspace.stage_skill(engine.PM_ROOT / "skills/ppt-master", skill)
                        scripts = skill / "scripts"
                        if name == "requests":
                            (scripts / "source_to_md/curl_cffi.py").write_text("# Simulate optional curl_cffi missing\n")
                        job = {"id": name, "urls": [f"http://93.184.216.34/{suffix}"],
                               "options": {"imageUsage": ["none"]}}
                        log = work.parent / "engine.log"

                        def run(args):
                            status = engine._run_job_tool(name, threading.Event(), args, work,
                                                          {"PATH": os.environ.get("PATH", os.defpath)}, log, timeout=20)
                            self.assertEqual(status, 0, log.read_text())

                        with patch.object(task_proxy.Route, "from_environment", return_value=route):
                            if name == "redirect":
                                with self.assertRaises(web_sources.WebSourceReadError):
                                    web_sources.prepare(job, work, scripts, base / "cache", sys.executable, run)
                                continue
                            paths, _ = web_sources.prepare(job, work, scripts, base / "cache", sys.executable, run)
                        output = work / paths[job["urls"][0]]
                        self.assertIn("Captured through the managed proxy", output.read_text())
                self.assertEqual(seen, [(b"93.184.216.34:80", b"/article")] * 2
                                 + [(b"93.184.216.34:80", b"/redirect")])
            finally:
                upstream.shutdown()
                server.join()

    def test_nested_converters_cannot_access_host_code_cache_or_global_scratch(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            source_cache = base / ".source-cache"
            web_cache = base / ".web-cache"
            source_cache.mkdir()
            marker = source_cache / "private.txt"
            marker.write_text("host cache fixture")
            outside = base / "outside.txt"
            calls = []

            def task(turn):
                work = base / turn / "run"
                (work / "tmp").mkdir(parents=True)
                (work / "source.docx").write_bytes(b"Original fixture")
                script = work / "source_to_md.py"
                script.write_text(f"denied = {[str(marker), materials.__file__]!r}\n" +
                                  f"outside = {str(outside)!r}\n" + r'''
from pathlib import Path
import os
import sys
import tempfile

source, flag, raw_output, *options = sys.argv[1:]
work = Path.cwd().resolve()
output = Path(raw_output).resolve()
assert flag == '-o' and output.is_relative_to(work / 'tmp')
assert Path(__file__).resolve().is_relative_to(work)
assert Path(tempfile.gettempdir()).resolve() == work / 'tmp'
for path in denied:
    try:
        Path(path).read_bytes()
    except OSError:
        pass
    else:
        raise AssertionError('Converter could read the host cache or source code')
try:
    Path(outside).write_text('unexpected')
except OSError:
    pass
else:
    raise AssertionError('Converter could write to global scratch')
if source.startswith('https://'):
    assert options == ['--no-images']
    assert os.environ['PPT_MASTER_FALLBACK_PUBLIC_DNS'] == '1'
    output.with_suffix('.pdf').write_bytes(b'Archived web original')
    output.write_text('# Offline web source')
else:
    assert Path(source).read_bytes() == b'Original fixture'
    assets = output.with_name(output.stem + '_files')
    assets.mkdir()
    (assets / 'chart.png').write_bytes(b'Source asset fixture')
    output.write_text(f'# Offline document\n![]({assets.name}/chart.png)')
''', encoding="utf-8")

                def run(command):
                    calls.append(Path(command[1]).name)
                    log = work.parent / "engine.log"
                    with patch.dict(os.environ, {"PPT_STUDIO_PYTHON": sys.executable}):
                        status = engine._run_job_tool(turn, threading.Event(), command, work,
                                                      {"PATH": os.environ.get("PATH", os.defpath)}, log, timeout=20)
                    self.assertEqual(status, 0, log.read_text(encoding="utf-8"))

                return work, run

            web_job = {"id": "goal", "conversationRoot": "shared-conversation",
                       "urls": ["https://example.org/static.pdf"], "options": {"imageUsage": ["none"]}}
            for turn in ("goal", "design"):
                work, run = task(turn)
                converted, files = materials.prepare({"sources": ["source.docx"]}, work, work, source_cache, sys.executable, run)
                self.assertEqual((work / converted["source.docx"]).read_text(), "# Offline document\n![](source_files/chart.png)")
                self.assertEqual(files[0].read_bytes(), b"Original fixture")
                self.assertEqual((work / "source_files/chart.png").read_bytes(), b"Source asset fixture")
                web, imports = web_sources.prepare({**web_job, "id": turn}, work, work, web_cache, sys.executable, run)
                self.assertEqual((work / web[web_job["urls"][0]]).read_text(), "# Offline web source")
                self.assertEqual([path.read_bytes() for path in imports if path.suffix == ".pdf"], [b"Archived web original"])

            self.assertEqual(calls, ["source_to_md.py", "web_capture.py"])
            self.assertEqual(marker.read_text(), "host cache fixture")
            self.assertFalse(outside.exists())
