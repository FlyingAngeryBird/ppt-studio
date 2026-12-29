import io
import json
from contextlib import redirect_stderr
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import engine
from engine_core import icon_assets, prompts, workspace
from sources.references import STANDARD_AUTHORING_GUIDE


class TaskWorkspaceTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.jobs = self.root / "jobs"
        self.library = self.root / "templates"
        self.job = {"id": "fixture", "workspace": "deck", "mode": "dialog",
                    "profile": "quick", "sources": [], "options": {"iconStyle": "none"}}

    def prepare(self, job, library=None):
        with patch.multiple(engine, TEMPLATES=library or self.library, JOBS_DIR=self.jobs):
            return workspace.prepare_workspace(
                engine, job, phase=job.get("agentPhase"), redo=None, export_source=job.get("exportSource"),
                postprocess=None,
            )

    def copy_selected(self, category, tid, local=False):
        base = self.library / "local" if local else self.library
        source = engine.PM_ROOT / "skills/ppt-master/templates" / category
        target = base / category
        shutil.copytree(source / tid, target / tid)
        index = f"{category}_index.json"
        # Preserve the full authoritative index in the source fixture.
        shutil.copy2(source / index, target / index)
        return os.path.relpath(target / tid, engine.PM_ROOT)

    def test_official_guard_runs_on_the_assembled_distribution(self):
        layout = self.prepare(self.job)
        workspace.verify_attribution(layout.skill)
        (layout.skill / "SPONSORS.md").unlink()
        with redirect_stderr(io.StringIO()), self.assertRaisesRegex(ValueError, "官方归属守卫未通过"):
            workspace.verify_attribution(layout.skill)
        (layout.skill / "scripts/attribution_guard.py").unlink()
        with self.assertRaisesRegex(ValueError, "缺少 PPT Master 官方归属守卫"):
            workspace.verify_attribution(layout.skill)

    def test_missing_attribution_stops_before_engine_launch(self):
        import threading

        copy = workspace.copy_directory

        def stage_missing(source, target, **kwargs):
            copy(source, target, **kwargs)
            if target.name == "ppt-master":
                (target / "LICENSE").unlink()

        output = []
        with (patch.multiple(engine, TEMPLATES=self.library, JOBS_DIR=self.jobs),
              patch.object(workspace, "copy_directory", side_effect=stage_missing),
              patch.object(engine, "available") as launch, redirect_stderr(io.StringIO())):
            engine.run(self.job, output.append, threading.Event())
        launch.assert_not_called()
        self.assertEqual(output[-1]["stage"], "任务工作区准备失败")
        self.assertIn("归属守卫未通过", output[-1]["error"]["message"])

    def test_exact_template_roots_install_with_filtered_library_receipts(self):
        selected = [
            self.copy_selected("layouts", "presentation_core"),
            self.copy_selected("styles", "academic-research"),
        ]
        shutil.copytree(engine.PM_ROOT / "skills/ppt-master/templates/layouts/editorial_bleed",
                        self.library / "layouts/editorial_bleed")
        layout = self.prepare(dict(self.job, templates=selected))
        staged_library = layout.skill / "templates"
        self.assertFalse((staged_library / "layouts/editorial_bleed").exists())
        self.assertFalse((staged_library / "icons/tabler-outline").exists())
        self.assertFalse((staged_library / "sounds").exists())
        self.assertTrue((staged_library / "charts/column_chart.svg").is_file())
        self.assertEqual(set(json.loads((staged_library / "layouts/layouts_index.json").read_text())),
                         {"presentation_core"})
        self.assertEqual(layout.job["templates"], [p.relative_to(layout.path).as_posix()
                                                   for p in layout.selected_templates])
        layout.project.mkdir(parents=True)
        command = ["apply_template.py", str(layout.project)]
        for root in layout.selected_templates:
            command.extend(("--root", str(root)))
        self.run_script(layout, *command)
        receipt = engine.delivery.verify_template_use(layout.project, layout.selected_templates)
        data = json.loads(receipt.read_text())
        self.assertEqual([item["source"] for item in data["roots"]], ["library", "library"])

    def test_design_without_selected_templates_stages_no_prototypes_icons_or_sounds(self):
        layout = self.prepare(dict(self.job, profile="standard", agentPhase="design"))
        resources = layout.skill / "templates"
        self.assertFalse((resources / "layouts").exists())
        self.assertFalse((resources / "scaffolds").exists())
        self.assertFalse((resources / "charts/column_chart.svg").exists())
        self.assertTrue((resources / "charts/chart-vocabulary.md").exists())
        self.assertTrue((resources / "icons/README.md").exists())
        self.assertIn("research-01.md", layout.reference_guide)
        self.assertNotIn("author-01.md", layout.reference_guide)
        self.assertFalse((layout.path / STANDARD_AUTHORING_GUIDE).exists())

    def test_standard_opening_examples_and_commands_run_with_the_staged_tools(self):
        project_name = "周报复盘 A_20261207"
        job = dict(self.job, workspace=project_name, profile="standard", agentPhase="produce", ratio="ppt169",
                   targetPages=1, prompt="制作一页周报", goal="比较完成量和返工量", approved="保留两个已确认的数字",
                   options={"iconStyle": "none", "speakerNotes": True, "visualReview": True})
        layout = self.prepare(job)
        task = prompts.compose_task(engine, layout.job, layout, 0, None)
        self.assertIn(f"`{STANDARD_AUTHORING_GUIDE.as_posix()}`", task)
        self.assertIn(f"projects/{project_name}/svg_output/01_", task)
        self.assertIn(f"projects/{project_name}/notes/total.md", task)
        self.assertIn("write-design-01.md", task)
        self.assertIn("write-lock-01.md", task)
        self.assertIn("--stage final --json", task)
        self.assertNotIn("--stage early --json", task.split("=== 已校验的入口原文 ===", 1)[0])
        self.assertIn('read_image({"file_path":"<该项的 image 原值>"})', task)
        self.assertIn('studio_register_review({"pages":["01_封面.svg","02_内容.svg"]})', task)
        self.assertIn("studio_register_review({})", task)

        def run(command):
            _, *args = shlex.split(command)
            return subprocess.run([sys.executable, *args], cwd=layout.path, text=True, capture_output=True)

        commands = re.findall(r"`(python3 [^`]+)`", task)
        initialize = next(command for command in commands if "project_manager.py init " in command)
        result = run(initialize)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        guide = (layout.path / STANDARD_AUTHORING_GUIDE).read_text(encoding="utf-8")
        design, lock = re.findall(r"```markdown\n(.*?)```", guide, re.S)
        design_file = layout.project / "design_spec.md"
        design_file.write_text(design, encoding="utf-8")
        (layout.project / "spec_lock.md").write_text(lock, encoding="utf-8")
        checks = next(command for command in commands if "project_manager.py validate " in command)
        validate, calibrate = checks.split(" && ")
        for check in (validate, calibrate):
            result = run(check)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((layout.project / "validation/text_calibration.json").is_file())

        design_file.write_text(re.sub(r"(?m)^- \*\*Relationships\*\*:.*\n", "", design), encoding="utf-8")
        rejected = run(validate)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Relationships", rejected.stdout + rejected.stderr)
        design_file.write_text(design, encoding="utf-8")

        final = next(command for command in commands if command.endswith("--stage final --json"))
        self.assertNotEqual(run(final).returncode, 0)
        (layout.project / "svg_output/01_周报.svg").write_text('''
<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720" data-pptx-page-role="cover">
  <rect id="background" width="1280" height="720" fill="#FFFFFF"/>
  <g id="headline" data-pptx-bounds="64 100 1152 88">
    <text x="64" y="163" font-family="Microsoft YaHei, Arial, sans-serif" font-size="48" fill="#17365D">完成 30 件，返工 3 件</text>
  </g>
  <g id="action" data-pptx-bounds="64 225 1152 54">
    <text x="64" y="261" font-family="Microsoft YaHei, Arial, sans-serif" font-size="26" fill="#192536">下周优先复查返工</text>
  </g>
</svg>
'''.strip(), encoding="utf-8")
        checked = run(final)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        report = json.loads((layout.project / "validation/svg_quality_report.json").read_text())
        self.assertEqual(report["categories"]["blocking"]["count"], 0)
        notes = layout.project / "notes"
        (notes / "total.md").write_text("# 01_周报\n\n本周完成三十件，返工三件。\n", encoding="utf-8")
        self.run_script(layout, "total_md_split.py", str(layout.project))
        self.assertIn("本周完成三十件", (notes / "01_周报.md").read_text(encoding="utf-8"))

    def test_standard_opening_resumes_approved_specs_and_keeps_early_gate(self):
        job = dict(self.job, profile="standard", agentPhase="produce", targetPages=8, projectPrepared=True,
                   prompt="继续生成", goal="已确认目标", approved="已确认八页方案")
        layout = self.prepare(job)
        task = prompts.compose_task(engine, layout.job, layout, 3, None)
        self.assertIn("恢复已确认的规格与锁定值", task)
        self.assertIn("第 5 页后运行", task)
        self.assertIn("--stage early --json", task)
        self.assertNotIn("project_manager.py init", task.split("=== 已校验的入口原文 ===", 1)[0])
        self.assertNotIn(f"`{STANDARD_AUTHORING_GUIDE.as_posix()}`", task)
        quick = self.prepare(dict(self.job, id="quick", prompt="快速制作"))
        self.assertFalse((quick.path / STANDARD_AUTHORING_GUIDE).exists())

    def test_goal_stages_only_selected_template_spec(self):
        raw = self.copy_selected("layouts", "presentation_core")
        layout = self.prepare(dict(self.job, profile="standard", agentPhase="goal", templates=[raw]))
        root = layout.selected_templates[0]
        self.assertTrue((root / "templates/design_spec.md").is_file())
        self.assertEqual(list((root / "templates").glob("*.svg")), [])
        self.assertNotIn("research-01.md", layout.reference_guide)

    def test_only_requested_stylistic_library_and_brand_icons_are_staged(self):
        layout = self.prepare(dict(self.job, options={"iconStyle": "tabler-filled"}))
        icons = layout.skill / "templates/icons"
        self.assertFalse((icons / "tabler-outline").exists())
        self.assertEqual({p.name for p in icons.glob("*.zip")}, {"tabler-filled.zip", "simple-icons.zip"})
        self.assertFalse(list(icons.rglob("*.svg")))
        layout.project.mkdir(parents=True)
        self.run_script(layout, "icon_sync.py", str(layout.project), "tabler-filled/home", "simple-icons/github")
        bundled = engine.PM_ROOT / "skills/ppt-master"
        for icon in ("tabler-filled/home.svg", "simple-icons/github.svg"):
            packed = layout.project / "icons" / icon
            original = bundled / "templates/icons" / icon
            self.assertEqual(packed.read_bytes(), original.read_bytes())
            self.assertNotEqual(packed.stat().st_ino, original.stat().st_ino)
        self.assertEqual((layout.skill / "scripts/_studio_ppt_master_icon_sync.py").read_bytes(),
                         (bundled / "scripts/icon_sync.py").read_bytes())
        self.assertEqual(list(layout.temporary.glob("studio-icons-*")), [])
        results = self.run_script(layout, "icon_sync.py", "--find", "tabler-filled", "home")
        self.assertIn("tabler-filled/home", results.stdout.splitlines())
        missing = self.run_script(layout, "icon_sync.py", str(layout.project), "tabler-filled/absent-fixture",
                                  expected=1)
        self.assertIn("[MISSING]", missing.stderr)
        self.assertIn("--find", missing.stderr)
        mixed = self.run_script(layout, "icon_sync.py", str(layout.project), "tabler-filled/home",
                                "tabler-outline/home", expected=1)
        self.assertIn("mixed stylistic", mixed.stderr)

    def test_quick_and_native_auto_share_verified_pack_cache(self):
        icon_assets._verified_pack.cache_clear()
        self.addCleanup(icon_assets._verified_pack.cache_clear)
        quick = self.prepare(dict(self.job, options={"iconStyle": "auto"}))
        native = self.prepare(dict(self.job, id="native", mode="edit", profile=None, options={}))
        for layout in (quick, native):
            icons = layout.skill / "templates/icons"
            self.assertEqual({p.stem for p in icons.glob("*.zip")}, icon_assets.SOURCE_DIGESTS.keys())
            self.assertFalse(list(icons.rglob("*.svg")))
            self.assertIn("icon_sync.py --find", layout.reference_guide)
        cache = icon_assets._verified_pack.cache_info()
        self.assertEqual(cache.misses, len(icon_assets.SOURCE_DIGESTS))
        self.assertEqual(cache.hits, len(icon_assets.SOURCE_DIGESTS))
        with ZipFile(native.skill / "templates/icons/tabler-outline.zip") as pack:
            self.assertEqual(len(pack.namelist()), 5138)
            self.assertIn("home.svg", pack.namelist())

    def test_public_pack_rejects_changed_source_and_links(self):
        library = self.root / "tabler-filled"
        library.mkdir()
        icon = library / "home.svg"
        icon.write_bytes(b"<svg/>")
        with self.assertRaisesRegex(ValueError, "完整性校验失败"):
            icon_assets._verified_pack(library, icon_assets.SOURCE_DIGESTS["tabler-filled"])
        outside = self.root / "private.svg"
        icon.rename(outside)
        icon.symlink_to(outside)
        with self.assertRaises(OSError):
            icon_assets._verified_pack(library, icon_assets.SOURCE_DIGESTS["tabler-filled"])

    def test_selected_template_with_linked_asset_or_wrong_registration_fails(self):
        raw = self.copy_selected("styles", "academic-research")
        root = self.library / "styles/academic-research"
        archived = self.root / "unrelated.svg"
        archived.write_text("<svg/>", encoding="utf-8")
        link = root / "templates/link.svg"
        link.symlink_to(archived)
        with self.assertRaises(ValueError):
            self.prepare(dict(self.job, templates=[raw]))
        self.assertFalse((self.jobs / "fixture/run/skills/ppt-master/templates/styles/academic-research").exists())
        link.unlink()
        index = root.parent / "styles_index.json"
        index.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "登记记录"):
            self.prepare(dict(self.job, id="unregistered", templates=[raw]))

    def test_extraction_registers_and_trial_installs_without_copying_catalog(self):
        self.copy_selected("styles", "academic-research")
        layout = self.prepare(dict(self.job, mode="extract", workspace=None, templateId="studio_fixture"))
        base = layout.skill / "templates"
        self.assertFalse((base / "styles").exists())
        self.assertFalse((base / "local/styles/styles_index.json").exists())
        root = base / "local/styles/studio_fixture"
        spec = root / "templates/design_spec.md"
        spec.parent.mkdir(parents=True)
        original = self.library / "styles/academic-research/templates/design_spec.md"
        spec.write_text(original.read_text().replace("style_id: academic-research", "style_id: studio_fixture"),
                        encoding="utf-8")
        self.run_script(layout, "register_template.py", "studio_fixture", "--kind", "style")
        registered, entry = engine.delivery.registered(base, "studio_fixture")
        self.assertEqual(registered, root)
        self.assertTrue(entry["summary"])
        install = layout.temporary / "trial"
        install.mkdir()
        self.run_script(layout, "apply_template.py", str(install), "--root", str(registered))
        engine.delivery.verify_template_use(install, [registered])

    def test_source_reference_cannot_copy_from_outside_task_material_roots(self):
        outside = self.root / "external.docx"
        outside.write_bytes(b"unrelated")
        for index, path in enumerate((str(outside), "../unrelated.docx", "AGENTS.md")):
            with self.assertRaisesRegex(ValueError, "来源目录"):
                self.prepare(dict(self.job, id=f"bad_source_{index}", sources=[path]))

    def run_script(self, layout, script, *args, expected=0):
        result = subprocess.run([sys.executable, str(layout.skill / "scripts" / script), *args],
                                cwd=layout.path, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result
