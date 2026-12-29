#!/usr/bin/env python3
"""
PPT Master - Project Manager Startup Tests

Verify that project creation does not load PowerPoint conversion dependencies.
Exercise both page-context commands in clean interpreter processes.

Usage:
    python3 -m unittest tests.test_project_startup

Examples:
    python3 -m unittest tests.test_project_startup.ProjectStartupTests

Dependencies:
    Same as the public project_manager.py entry point.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1]


class ProjectStartupTests(unittest.TestCase):
    def test_creation_loads_no_page_projection_or_workbook_writer(self) -> None:
        check = """
import sys
from project_manager import main
status = main(sys.argv[1:])
for name in ("project_management.page_context", "svg_to_pptx.native_objects.workbook"):
    if name in sys.modules:
        raise RuntimeError(f"{name} loaded during init")
raise SystemExit(status)
"""
        with tempfile.TemporaryDirectory() as tmp:
            for quick in (False, True):
                with self.subTest(quick=quick):
                    name = ("quick" if quick else "standard") + "_ppt169_20260101"
                    args = ["init", name, "--dir", tmp, "--format", "ppt169"]
                    if quick:
                        args.append("--quick-generate")
                    run = subprocess.run(
                        [sys.executable, "-c", check, *args],
                        cwd=SCRIPTS, text=True, capture_output=True, timeout=30,
                    )
                    self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                    folder = Path(tmp) / name
                    self.assertTrue((folder / "svg_output").is_dir())
                    self.assertEqual((folder / "README.md").exists(), not quick)

    def test_page_context_commands_still_load_projection(self) -> None:
        command = [sys.executable, str(SCRIPTS / "project_manager.py")]
        with tempfile.TemporaryDirectory() as tmp:
            report = subprocess.run(
                [*command, "page-context-report", tmp],
                text=True, capture_output=True, timeout=30,
            )
            self.assertEqual(report.returncode, 0, report.stdout + report.stderr)
            self.assertEqual(json.loads(report.stdout)["schema"], "ppt-master.page-context-usage-report.v2")
            context = subprocess.run(
                [*command, "page-context", tmp, "P01"],
                text=True, capture_output=True, timeout=30,
            )
            self.assertNotEqual(context.returncode, 0)
            self.assertIn("required artifact not found: spec_lock.md", context.stdout + context.stderr)
