import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drafts


class DraftTest(unittest.TestCase):
    def test_draft_restores_only_complete_pages_for_the_same_request(self):
        with tempfile.TemporaryDirectory() as scratch:
            jobs = Path(scratch).resolve()
            old_job = jobs / "job_20261204_103000_0001"
            original = old_job / "run/project"
            slides = original / "svg_output"
            slides.mkdir(parents=True)
            first_page = '<svg xmlns="http://www.w3.org/2000/svg"><text>保留</text></svg>'.encode()
            (slides / "01.svg").write_bytes(first_page)
            (slides / "02.svg").write_text("<svg><incomplete", encoding="utf-8")
            (original / ".preview").mkdir()
            (original / "exports").mkdir()

            self.assertEqual(drafts.save(original, old_job, "same-request"), 1)
            destination = jobs / "another-job/project"
            self.assertEqual(drafts.restore(jobs, old_job.name, destination, "changed-request"), 0)
            self.assertFalse(destination.exists())
            self.assertEqual(drafts.restore(jobs, old_job.name, destination, "same-request"), 1)
            self.assertEqual((destination / "svg_output/01.svg").read_bytes(), first_page)
            self.assertFalse((destination / "svg_output/02.svg").exists())
            self.assertFalse((destination / ".preview").exists())
            self.assertFalse((destination / "exports").exists())

            archived = old_job / drafts.DRAFT_NAME / "project/svg_output/01.svg"
            archived.write_bytes(first_page.replace("保留".encode(), "修改".encode()))
            changed_destination = jobs / "changed-draft/project"
            self.assertEqual(drafts.restore(jobs, old_job.name, changed_destination, "same-request"), 0)
            self.assertFalse(changed_destination.exists())
