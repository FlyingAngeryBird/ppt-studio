"""HTTP and browser module transport contracts for the static frontend."""

from contextlib import closing
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
import subprocess

from _p0_harness import P0Harness, STUDIO


class AssetReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.assets.append(attrs["href"])
        if tag == "script" and attrs.get("type") == "module":
            self.assets.append(attrs["src"])


class StaticAssetsTest(P0Harness):
    def fetch(self, path):
        with closing(HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)) as connection:
            connection.request("GET", path)
            with connection.getresponse() as response:
                return response.status, dict(response.getheaders()), response.read()

    def test_entry_points_and_module_mime_types(self):
        web = STUDIO / "web"
        homepage = None
        for path in ("/", "/index.html"):
            status, headers, body = self.fetch(path)
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"].split(";")[0], "text/html")
            self.assertEqual(headers["Cache-Control"], "no-cache")
            self.assertEqual(body, (web / "index.html").read_bytes())
            homepage = body

        parser = AssetReferences()
        parser.feed(homepage.decode("utf-8"))
        self.assertIn("/static/js/app.js", parser.assets)
        self.assertIn("/static/styles/base.css", parser.assets)
        all_assets = {"/static/" + p.relative_to(web).as_posix()
                      for p in web.rglob("*") if p.suffix in {".css", ".js"}}
        self.assertLessEqual(set(parser.assets), all_assets)
        types = {".css": "text/css", ".js": "text/javascript"}
        for path in sorted(all_assets):
            with self.subTest(path=path):
                status, headers, body = self.fetch(path)
                self.assertEqual(status, 200)
                self.assertEqual(headers["Content-Type"].split(";")[0], types[Path(path).suffix])
                self.assertEqual(headers["Cache-Control"], "no-cache")
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
                self.assertEqual(body, (web / path.removeprefix("/static/")).read_bytes())

    def test_static_rejects_traversal_and_non_asset_suffixes(self):
        for path in ("/static/../server.py", "/static/%2e%2e/server.py",
                     "/static/styles/%2e%2e%2f%2e%2e/server.py", "/static/index.html",
                     "/static/js/missing.js"):
            with self.subTest(path=path):
                status, _, _ = self.fetch(path)
                self.assertIn(status, (403, 404))

    def test_frontend_modules_pass_node_check(self):
        for path in sorted((STUDIO / "web/js").glob("*.js")):
            with self.subTest(module=path.name):
                subprocess.run(["node", "--input-type=module", "--check"], input=path.read_bytes(), check=True)
