"""Exercise release.sh with local Git and SQLite, without a real system service."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "deploy/release.sh"


def health(running=0, pending=0, *, draining=True):
    return json.dumps({"ok": True, "storage": "sqlite", "draining": draining,
                       "queue": {"alive": True, "running": running, "pending": pending}})


@unittest.skipUnless(all(shutil.which(tool) for tool in ("bash", "git", "sqlite3")), "release CLI tools required")
class ReleaseDrainTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = self.root / "app"
        self.app.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {
            "HOME": str(self.root), "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
            "APP_DIR": str(self.app), "APP_USER": "fixture", "SERVICE_NAME": "fixture",
            "BACKUP_ROOT": str(self.root / "snapshots"), "PYTHON": sys.executable,
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0",
        }
        self.git("init", "-q")
        self.git("remote", "add", "origin", ".")
        for version in ("original", "candidate"):
            (self.app / "version").write_text(version)
            self.git("add", "version")
            self.git("-c", "user.name=Fixture", "-c", "user.email=test@example.invalid", "commit", "-qm", version)
            self.git("tag", version)
        self.git("checkout", "-q", "--detach", "original")
        self.db = self.app / "data/db"
        self.db.mkdir(parents=True)
        for filename in ("studio.db", "model-quota.sqlite"):
            with sqlite3.connect(self.db / filename) as conn:
                conn.execute("CREATE TABLE receipt AS SELECT ? AS value", (filename,))
            conn.close()
        self.stub("id", "echo 0")
        self.stub("su", 'test "$1 $2 $3" = "- fixture -c" && exec bash -c "$4"')
        self.stub("sleep", 'echo wait >> "$HOME/trace"')
        self.stub("systemctl", '''
echo "$*" >> "$HOME/trace"
case "$1 $2" in
  "show --property=ActiveState") echo active ;;
  "show --property=MainPID") echo 412 ;;
  "kill --kill-whom=main") test "$3" = --signal=USR1 && test "$4" = fixture && test -z "$FAIL_SIGNAL" ;;
  "restart fixture") cat "$APP_DIR/version" >> "$HOME/trace" ;;
  *) exit 1 ;;
esac''')
        self.env["FAIL_SIGNAL"] = ""
        self.stub("curl", '''
read -r line < "$HOME/responses" || exit 1
tail -n +2 "$HOME/responses" > "$HOME/remaining"
mv "$HOME/remaining" "$HOME/responses"
test "$line" != offline || exit 7
echo "$line"''')
        python = self.app / "ppt-master/.venv/bin/python"
        python.parent.mkdir(parents=True)
        self.stub(python, 'exec "$PYTHON" "$@"')

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        path.chmod(0o700)

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.app, env=self.env, text=True).strip()

    def release(self, *responses, timeout=600, success=False):
        (self.root / "responses").write_text("\n".join(responses) + "\n")
        trace = self.root / "trace"
        trace.write_text("")
        result = subprocess.run(["bash", str(SCRIPT), "candidate"], cwd=self.app, capture_output=True,
                                env={**self.env, "DRAIN_TIMEOUT": str(timeout)}, timeout=30, text=True)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "candidate" if success else "original"))
        return trace.read_text().splitlines()

    def test_no_signal_if_initial_probe_fails(self):
        trace = self.release("offline")
        self.assertFalse(any(line.startswith("kill ") for line in trace))
        self.assertNotIn("restart fixture", trace)

    def test_unknown_queue_never_allows_checkout(self):
        for response in ("offline", "{", "{}", health(False), health(-1), health(pending="0"),
                         health(draining=False), health().replace('"draining": true, ', ''),
                         health().replace('"pending": 0', '"different": 0'),
                         health().replace('"alive": true', '"alive": false')):
            with self.subTest(response=response):
                trace = self.release(health(draining=False), response, health(), health(draining=False))
                self.assertNotIn("restart fixture", trace)
                self.assertFalse((self.root / "snapshots").exists())

    def test_timeout_or_late_job_preserves_active_version(self):
        for response in (health(pending=1), health(1)):
            self.assertNotIn("restart fixture", self.release(health(), response, timeout=0))
        self.assertNotIn("restart fixture", self.release(health(), health(), health(pending=1)))

    def test_upgrade_from_existing_health_format(self):
        old = json.loads(health())
        del old["draining"]
        self.release(*(3 * [json.dumps(old)]), health(draining=False), success=True)

    def test_real_checkout_and_readable_backups_after_both_lanes_empty(self):
        trace = self.release(health(draining=False), health(1, 2), health(pending=1), health(), health(),
                             health(draining=False), success=True)
        self.assertEqual(trace.count("wait"), 2)
        self.assertEqual(trace[-2:], ["restart fixture", "candidate"])
        snapshot, = (self.root / "snapshots").iterdir()
        self.assertEqual((snapshot / "previous_ref.txt").read_text().strip(), self.git("rev-parse", "original"))
        for name in ("studio.db", "model-quota.sqlite"):
            with sqlite3.connect((snapshot / name).as_uri() + "?mode=ro", uri=True) as db:
                self.assertEqual(db.execute("SELECT value FROM receipt").fetchone(), (name,))
            db.close()

    def test_failed_health_reverts_then_verifies_original_commit(self):
        trace = self.release(health(), health(), health(), *(["offline"] * 20), health(draining=False))
        self.assertEqual(trace.count("restart fixture"), 2)
        self.assertEqual(trace[-2:], ["restart fixture", "original"])
        self.assertEqual((self.root / "responses").read_text(), "")

    def test_failed_signal_stops_before_checkout(self):
        self.env["FAIL_SIGNAL"] = "yes"
        self.assertNotIn("restart fixture", self.release(health(), health(), health()))

    def test_invalid_backup_stops_release(self):
        (self.db / "studio.db").write_bytes(b"invalid sqlite file")
        self.assertNotIn("restart fixture", self.release(health(), health(), health()))
