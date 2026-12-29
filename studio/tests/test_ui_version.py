"""A preview must serve the same UI assets that passed the release tests."""

import importlib.util
import os
import shutil
import subprocess
from unittest.mock import patch

from _p0_harness import P0Harness, STUDIO


spec = importlib.util.spec_from_file_location("verify_studio_ui", STUDIO.parent / "scripts/verify_studio_ui.py")
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class UIVersionTest(P0Harness):
    def test_compare_real_entry_and_modules_with_a_clean_snapshot(self):
        root = self.root / "candidate"
        web = root / "studio/web"
        shutil.copytree(STUDIO / "web", web)

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Studio", "-c", "user.email=studio@example.invalid",
                            "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)

        git("init", "--quiet")
        git("add", "studio/web")
        git("commit", "-m", "Fixture")
        commit, files = verifier.snapshot(root, "HEAD")
        self.assertIn("js/draft-edits.js", files)
        self.assertIn("js/conversation-progress.js", files)
        port = self.http.server_port
        with patch.object(self.s, "ASSET_VERSION", commit[:8]):
            self.assertEqual(verifier.check_ui(port, commit, files), len(files))
            with patch.dict(os.environ, {"PPT_STUDIO_ASSET_VERSION": commit[:8]}):
                self.assertEqual(verifier.check_ui(port, commit, files), len(files))
                with self.assertRaisesRegex(ValueError, "首页"):
                    verifier.check_ui(port, commit, {**files, "index.html": files["index.html"] + b" "})
                for name in ("js/conversation.js", "styles/production.css"):
                    with self.subTest(name=name), self.assertRaisesRegex(ValueError, name):
                        verifier.check_ui(port, commit, {**files, name: b"stale"})
            with self.assertRaisesRegex(ValueError, "版本"):
                verifier.check_ui(port, "0" * 40 if commit[0] != "0" else "f" * 40, files)
            with self.assertRaisesRegex(ValueError, "进度组件"):
                verifier.check_ui(port, commit, {**files, "index.html": b"<html></html>"})
        (web / "js/local-only.js").write_text("// untracked")
        with self.assertRaisesRegex(ValueError, "未提交"):
            verifier.snapshot(root, commit)
