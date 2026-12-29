import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import web_sources


class WebSourcesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.cache = self.root / "cache"

    def work(self, name):
        directory = self.root / name
        (directory / "tmp").mkdir(parents=True)
        return directory

    def prepare(self, job, work, tool):
        return web_sources.prepare(job, work, self.root, self.cache, sys.executable, tool)

    def test_same_conversation_reuses_material_and_archives_downloaded_original(self):
        urls = ["https://example.org/article", "https://example.org/report.pdf"]
        fetched = []

        def capture(command):
            manifest, receipt = map(Path, command[-2:])
            worker = Path(command[1])
            self.assertEqual(worker.parent, manifest.parent)
            self.assertTrue(worker.is_file())
            for row in json.loads(manifest.read_text()):
                fetched.append(row["url"])
                folder = Path(row["folder"])
                self.assertEqual(folder.parent, manifest.parent)
                self.assertFalse(folder.is_relative_to(self.cache))
                folder.mkdir()
                (folder / (row["stem"] + ".md")).write_text("# Stable material\n")
                if row["url"].endswith(".pdf"):
                    (folder / (row["stem"] + ".pdf")).write_bytes(b"source fixture")
            receipt.write_text(json.dumps([True, True]))

        base = {"conversationRoot":"root-1","urls":urls}
        first = self.work("first")
        second = self.work("second")
        mapping, files = self.prepare({**base,"id":"job-1"}, first, capture)
        next_mapping, next_files = self.prepare({**base,"id":"job-2"}, second, capture)
        self.assertEqual(fetched, urls)
        self.assertEqual(mapping, next_mapping)
        self.assertEqual(list(mapping), urls)
        self.assertEqual(sorted(p.suffix for p in files), [".md", ".md", ".pdf"])
        self.assertEqual([p.read_bytes() for p in files], [p.read_bytes() for p in next_files])

    def test_failed_link_blocks_input_and_excludes_query_from_error(self):
        url = "https://example.org/private?test_token=example-fixture"
        job = {"id":"job-1","urls":[url]}

        def fail(command):
            Path(command[-1]).write_text("[false]")

        with self.assertRaises(web_sources.WebSourceReadError) as caught:
            self.prepare(job, self.work("failed"), fail)
        self.assertIn("example.org/private", str(caught.exception))
        self.assertNotIn("example-fixture", str(caught.exception))

    def test_partial_success_is_reusable_but_cancelled_batch_does_not_publish(self):
        job = {"id": "job-1", "conversationRoot": "conversation", "urls": ["https://example.org/first", "https://example.org/second"]}
        expected = []

        def make_outputs(command):
            manifest, result = map(Path, command[-2:])
            rows = json.loads(manifest.read_text())
            expected.append([row["url"] for row in rows])
            folder = Path(rows[0]["folder"])
            folder.mkdir()
            (folder / (rows[0]["stem"] + ".md")).write_text("# Source fixture\n")
            result.write_text(json.dumps([True] + [False] * (len(rows) - 1)))

        def cancel(command):
            make_outputs(command)
            raise InterruptedError()

        with self.assertRaises(InterruptedError):
            self.prepare(job, self.work("cancelled"), cancel)
        self.assertFalse(list(self.cache.rglob("*.md")))
        with self.assertRaisesRegex(web_sources.WebSourceReadError, "example.org/second"):
            self.prepare(job, self.work("partial"), make_outputs)
        self.assertEqual(len(list(self.cache.rglob("*.md"))), 1)
        mapping, _ = self.prepare(job, self.work("retry"), make_outputs)
        self.assertEqual(list(mapping), job["urls"])
        self.assertEqual(expected, [job["urls"], job["urls"], job["urls"][1:]])
