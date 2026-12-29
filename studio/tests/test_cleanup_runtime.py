import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cleanup_runtime


class CleanupRuntimeTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.jobs, self.db = root / "jobs", root / "db.sqlite"
        self.jobs.mkdir()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, state TEXT, data TEXT)")
        overrides = patch.dict("os.environ", {
            "PPT_STUDIO_DB": str(self.db),
            "PPT_STUDIO_JOBS_DIR": str(self.jobs),
        })
        overrides.start()
        self.addCleanup(overrides.stop)

    def job(self, name, state, **fields):
        data = {"id": name, "state": state, **fields}
        folder = self.jobs / name
        (folder / "run").mkdir(parents=True)
        (folder / "run/temp").write_bytes(b"scratch data")
        (folder / "status.json").write_text(json.dumps(data))
        (folder / "engine.log").write_text("historical log")
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute("INSERT INTO jobs VALUES (?, ?, ?)", (name, state, json.dumps(data)))
        return folder

    def invoke(self, option):
        with redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(cleanup_runtime.main([option]), 0)
            return stdout.getvalue()

    def test_dry_run_and_apply_keep_task_history(self):
        folder = self.job("regular", "done")
        (folder / "retry-draft").mkdir()
        (folder / "retry-draft/saved.svg").write_text("draft")
        self.assertIn("Would remove regular/run", self.invoke("--dry-run"))
        self.assertTrue((folder / "run/temp").exists())
        self.assertFalse((self.jobs / ".runtime.lock").exists())
        self.assertIn("Removed regular/run", self.invoke("--apply"))
        self.assertFalse((folder / "run").exists())
        self.assertTrue((folder / "status.json").exists())
        self.assertEqual((folder / "engine.log").read_text(), "historical log")
        self.assertEqual((folder / "retry-draft/saved.svg").read_text(), "draft")
        self.assertIn("0 run/ directories", self.invoke("--apply"))

    def test_failed_checkpoint_and_its_inputs_are_preserved(self):
        folder = self.job("failed", "failed")
        (folder / "export-checkpoint.json").write_text("incomplete receipt")
        (folder / "export-inputs-example").mkdir()
        (folder / "export-inputs-example/page.svg").write_text("saved page")
        self.assertIn("0 run/ directories", self.invoke("--apply"))
        self.assertTrue((folder / "run/temp").exists())
        self.assertEqual((folder / "export-checkpoint.json").read_text(), "incomplete receipt")
        self.assertEqual((folder / "export-inputs-example/page.svg").read_text(), "saved page")

    def test_cross_job_resume_and_unpublished_deliveries_are_protected(self):
        source = self.job("source", "failed")
        active = self.job("active", "running", exportSource="source")
        prepared = self.job("prepared", "done")
        (prepared / "prepared.json").write_text("{}")
        self.assertIn("0 run/ directories", self.invoke("--apply"))
        self.assertTrue(all((folder / "run").exists() for folder in (source, active, prepared)))

    def test_disagreement_and_missing_database_fail_closed(self):
        folder = self.job("cancelled", "cancelled")
        (folder / "status.json").write_text(json.dumps({"id": "cancelled", "state": "running"}))
        self.assertIn("0 run/ directories", self.invoke("--apply"))
        self.db.unlink()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            cleanup_runtime.main(["--apply"])
        self.assertEqual(error.exception.code, 1)
        self.assertTrue((folder / "run").exists())

    def test_apply_refuses_to_run_while_service_has_the_lock(self):
        folder = self.job("regular", "done")
        with cleanup_runtime.config.runtime_lock(self.jobs):
            self.assertIn("Would remove regular/run", self.invoke("--dry-run"))
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                cleanup_runtime.main(["--apply"])
        self.assertEqual(error.exception.code, 1)
        self.assertTrue((folder / "run").exists())
