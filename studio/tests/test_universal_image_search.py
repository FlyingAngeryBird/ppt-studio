"""The host batches web acquisition without losing the original single-search fallback."""

import json
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from engine_core import universal


class UniversalImageSearchTest(unittest.TestCase):
    def test_two_queries_use_one_batch_and_retry_only_missing_output_on_failure(self):
        for partial_failure in (False, True):
            with self.subTest(partial_failure=partial_failure), tempfile.TemporaryDirectory() as directory:
                project = Path(directory)
                filenames = ["studio_web_p01.jpg", "studio_web_p02.jpg"]
                pages = [
                    {"page": 1, "layout": "cover-hero", "title": "半导体培训", "imagePrompt": "hardware",
                     "hero": "42%"},
                    {"page": 2, "layout": "visual", "title": "货运分拨", "imagePrompt": "parcel sorting"},
                ]
                calls = []

                def run_tool(command, *, limit):
                    calls.append(command)
                    output = Path(command[command.index("-o") + 1])
                    if "--batch" in command:
                        queries = Path(command[command.index("--batch") + 1])
                        items = json.loads(queries.read_text())["items"]
                        self.assertEqual([item["filename"] for item in items], filenames)
                        self.assertEqual(command[command.index("--concurrency") + 1], "2")
                        for item in items:
                            self.assertEqual((item["orientation"], item["min_width"], item["min_height"]),
                                             ("landscape", 900, 600))
                        (output / filenames[0]).write_bytes(b"a" * 2048)
                        if partial_failure:
                            raise subprocess.TimeoutExpired(command, limit)
                        (output / filenames[1]).write_bytes(b"b" * 2048)
                    else:
                        self.assertEqual(command[command.index("--filename") + 1], filenames[1])
                        (output / filenames[1]).write_bytes(b"b" * 2048)

                count = universal.auto_populate_images(
                    {"sections": [{"slides": pages}]}, project, {"options": {"imageUsage": ["web"]}},
                    python="python", scripts=project, env={}, run_tool=run_tool, cancel_event=threading.Event(),
                )
                self.assertEqual(count, 2)
                self.assertEqual(len(calls), 2 if partial_failure else 1)
                self.assertEqual([page["image"] for page in pages], filenames)
                self.assertEqual(pages[0]["layout"], "cover-image")
                self.assertEqual(pages[0]["hero"], "42%")
                self.assertFalse(list(project.glob(".studio-image-search-*")))
