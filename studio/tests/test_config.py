import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
import engine
import server
import store


class ConfigTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.here = self.root / "studio"
        self.master = self.root / "ppt-master"
        self.here.mkdir()
        self.master.mkdir()
        paths = patch.multiple(config, ROOT=self.root, HERE=self.here, PM_ROOT=self.master)
        paths.start()
        self.addCleanup(paths.stop)

    def test_defaults_keep_public_asset_paths(self):
        paths = config.resolve_paths({})
        self.assertEqual(paths.DB_PATH, self.root / "data/db/studio.db")
        self.assertEqual(paths.QUOTA_DB, self.root / "data/db/model-quota.sqlite")
        self.assertEqual(paths.JOBS_DIR, self.root / "data/jobs")
        self.assertEqual(paths.PROJECTS_DIR, self.master / "projects")
        self.assertEqual(paths.INPUTS_DIR, self.master / "inputs")
        self.assertEqual(paths.TEMPLATES_DIR, self.master / "skills/ppt-master/templates")
        self.assertEqual(paths.ENGINE_POLICIES_DIR, self.root / "engine/policies")

    def test_environment_precedence_and_path_overrides(self):
        tmp = self.root / "custom"
        (self.here / ".env").write_text(f"PPT_STUDIO_DATA_DIR={tmp}\nPEXELS_API_KEY='studio-sample'\n")
        (self.master / ".env").write_text("PPT_STUDIO_JOBS_DIR=wrong\nPEXELS_API_KEY=master-sample\nIMAGE_BACKEND=volcengine\n")
        values = config.load_environment({"PEXELS_API_KEY": "process-sample"})
        self.assertEqual(values["PEXELS_API_KEY"], "process-sample")
        self.assertEqual(values["IMAGE_BACKEND"], "volcengine")
        self.assertNotIn("PPT_STUDIO_JOBS_DIR", values)
        self.assertEqual(config.load_environment({})["PEXELS_API_KEY"], "studio-sample")
        paths = config.resolve_paths({"PPT_STUDIO_DB": str(tmp / "override")})
        self.assertEqual(paths.DB_PATH, tmp / "override")
        self.assertEqual(paths.QUOTA_DB, tmp / "db/model-quota.sqlite")
        self.assertEqual(paths.JOBS_DIR, tmp / "jobs")
        with patch.dict("os.environ", {"PPT_STUDIO_JOBS_DIR": str(tmp / "explicit")}):
            self.assertEqual(config.JOBS_DIR, tmp / "explicit")

    def test_server_and_engine_attributes_remain_assignable(self):
        startup_jobs = config.JOBS_DIR
        with patch.object(server, "JOBS", self.root / "server-jobs"):
            self.assertEqual(server._staged_workspace({"id": "sample"}), self.root / "server-jobs/sample/run")
            self.assertEqual(config.JOBS_DIR, startup_jobs)
        wrapper = self.root / "fake-dsh"
        with patch.object(engine, "DSH", wrapper):
            self.assertFalse(engine.available())
            wrapper.touch()
            wrapper.chmod(0o700)
            self.assertTrue(engine.available())

    def test_default_startup_refuses_to_hide_legacy_data(self):
        legacy = self.here / ".studio.db"
        legacy.touch()
        paths = config.resolve_paths({})
        with self.assertRaisesRegex(RuntimeError, "studio.db"):
            config.require_migrated_data(paths)
        config.require_migrated_data(config.resolve_paths({"PPT_STUDIO_DB": str(legacy)}))
        paths.DB_PATH.parent.mkdir(parents=True)
        legacy.rename(paths.DB_PATH)
        config.require_migrated_data(paths)

    def test_store_assignment_reopens_a_different_database(self):
        first, second = self.root / "first.db", self.root / "second.db"
        with patch.multiple(store, DB_PATH=first, _CONN=None, _CONN_PATH=None):
            try:
                store.upsert({"id": "existing", "state": "done"})
                self.assertEqual(store.count(), 1)
                store.DB_PATH = second
                self.assertEqual(store.count(), 0)
                store.DB_PATH = first
                self.assertEqual(store.count(), 1)
            finally:
                if store._CONN is not None:
                    store._CONN.close()
