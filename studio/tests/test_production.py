"""Regression tests for handing confirmed slide sources to Studio's exporter."""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import production


VALID_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI"
    "/lTCFmwAAAABJRU5ErkJggg=="
)


class ProductionTest(unittest.TestCase):
    def fixture(self, count):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        project = Path(temporary.name).resolve()
        for directory in ("svg_output", "notes", ".review", ".preview", "validation", "exports"):
            (project / directory).mkdir()
        names = [f"{index:02d}_制作" for index in range(1, count + 1)]
        for stem in names:
            (project / f"svg_output/{stem}.svg").write_text("<svg/>", encoding="utf-8")
        (project / "spec_lock.md").write_text("## communication\n- primary_language: zh-CN\n", encoding="utf-8")
        (project / "design_spec.md").write_text(
            "## I. Production\n| Narration Audio | enabled — zh-CN-YunxiNeural |\n",
            encoding="utf-8",
        )
        (project / "notes/total.md").write_text(
            "\n---\n".join(f"# {stem}\n逐页讲稿。" for stem in names),
            encoding="utf-8",
        )
        report = {
            "schema": "ppt-master.svg-quality-report.v1",
            "stage": "final",
            "categories": {"blocking": {"count": 0}},
            "files": [{"warnings": ["Image export can use --image-sizing display"]}],
            "source_fingerprint": {
                "algorithm": "sha256",
                "files": [{"file": f"{stem}.svg", "sha256": production.delivery.digest(project / f"svg_output/{stem}.svg")}
                          for stem in names],
            },
        }
        (project / "validation/svg_quality_report.json").write_text(json.dumps(report))
        return project, names

    def add_visual_receipts(self, project, names):
        for name in names:
            screenshot = f".preview/{name}.png"
            (project / screenshot).write_bytes(VALID_PNG)
            (project / f".review/{name}.json").write_text(json.dumps({
                "page": f"{name}.svg",
                "status": "ok",
                "screenshot_paths": [screenshot],
                "design_intent_check": {"render_delivers": True},
            }))

    def runner(self, project, names, calls):
        def run(command, event):
            script = Path(command[1]).name
            args = command[3:]
            calls.append((script, event, args))
            if script == "total_md_split.py":
                for name in names:
                    (project / f"notes/{name}.md").write_text("本页讲稿。", encoding="utf-8")
            elif script == "notes_to_audio.py":
                (project / "audio").mkdir()
                for name in names:
                    (project / f"audio/{name}.srt").write_text("Test cue")
            elif script == "svg_to_pptx.py":
                (project / "exports/final.pptx").write_bytes(b"managed export")
                (project / "validation/final.report.json").write_text(json.dumps({
                    "schema": "ppt-master.pptx-postflight-report.v1",
                    "status": "passed",
                }))
        return run

    @staticmethod
    def job(count, **options):
        return {
            "agentPhase": "produce", "profile": "standard", "mode": "dialog",
            "goal": "已确认目标", "approved": "已确认方案", "targetPages": count,
            "options": options,
        }

    def test_handoff_eligibility_preserves_other_routes(self):
        job = self.job(3, narrationAudio=True, narrationVoice="zh-CN-YunxiNeural")
        self.assertTrue(production.handles(job))
        self.assertTrue(production.handles({**job, "mode": "doc"}))
        for overrides in (
            {"agentPhase": "design"}, {"profile": "quick"}, {"mode": "edit"},
            {"mode": "beautify"}, {"approved": None}, {"delivery": {"pptx": "old.pptx"}},
            {"options": {"narrationAudio": True, "narrationVoice": "voice_cloned"}},
        ):
            with self.subTest(overrides=overrides):
                self.assertFalse(production.handles({**job, **overrides}))

    def test_checked_draft_requires_exact_roster_and_current_passed_report(self):
        project, names = self.fixture(2)
        job = self.job(2, speakerNotes=True)
        self.assertTrue(production.has_checked_draft(job, project))
        self.assertFalse(production.has_checked_draft({**job, "targetPages":3}, project))
        self.assertFalse(production.has_checked_draft({**job, "targetPages":None}, project))
        self.assertTrue(production.handoff_ready({**job, "targetPages":None}, project))

        path = project / "validation/svg_quality_report.json"
        report = json.loads(path.read_text())
        report["categories"]["blocking"]["count"] = 1
        path.write_text(json.dumps(report))
        self.assertFalse(production.has_checked_draft(job, project))

        report["categories"]["blocking"]["count"] = 0
        path.write_text(json.dumps(report))
        (project / f"svg_output/{names[0]}.svg").write_text("<svg><text>修订</text></svg>")
        self.assertFalse(production.has_checked_draft(job, project))
        self.assertFalse(production.handoff_ready({**job, "targetPages":None}, project))

    def test_explicit_handoff_requires_enabled_authoring_sources(self):
        project, names = self.fixture(2)
        job = self.job(2, speakerNotes=True, narrationAudio=False, visualReview=True)
        slides = sorted((project / "svg_output").glob("*.svg"))
        self.assertTrue(production.handoff_ready(job, project))
        self.assertEqual(production.visual_review_pending_pages(project, slides), [1, 2])
        self.add_visual_receipts(project, names)
        self.assertTrue(production.handoff_ready(job, project))
        self.assertEqual(production.visual_review_pending_pages(project, slides), [])

        notes = project / "notes/total.md"
        notes.write_text("\n", encoding="utf-8")
        self.assertFalse(production.handoff_ready(job, project))
        self.assertTrue(production.handoff_ready({**job, "options": {"speakerNotes": False,
                        "narrationAudio": False, "visualReview": True}}, project))

    def test_single_narrated_export_with_real_receipts_for_3_10_20_pages(self):
        for count in (3, 10, 20):
            with self.subTest(count=count):
                project, names = self.fixture(count)
                self.add_visual_receipts(project, names)
                job = self.job(count, visualReview=True, narrationAudio=True, narrationVoice="auto",
                               animations="auto", nativeCharts=True)
                (project / "exports/old.pptx").write_bytes(b"staged copy")
                (project / "exports/studio-delivery.json").write_text('{"pptx":"old.pptx"}')
                calls = []
                output = production.finish(job, project, project, sys.executable,
                                           self.runner(project, names, calls))
                self.assertEqual(output, project / "exports/final.pptx")
                self.assertEqual([call[0] for call in calls], [
                    "total_md_split.py", "finalize_svg.py", "notes_to_audio.py",
                    "svg_to_pptx.py", "narration_sync.py",
                ])
                self.assertEqual(calls[2][2], ["--voice", "zh-CN-YunxiNeural"])
                self.assertEqual(calls[3][2], [
                    "--native-charts-and-tables", "--image-sizing", "display",
                    "-a", "auto", "--recorded-narration", "audio",
                ])
                self.assertEqual(calls[4][2], [str(project), "--pptx", str(output), "--force"])
                self.assertEqual(json.loads((output.parent / "studio-delivery.json").read_text()),
                                 {"pptx": "final.pptx"})

    def test_explicit_notes_and_animation_opt_out(self):
        project, names = self.fixture(3)
        calls = []
        job = self.job(3, speakerNotes=False, narrationAudio=False, animations="none")
        production.finish(job, project, project, sys.executable, self.runner(project, names, calls))
        self.assertEqual([call[0] for call in calls], ["finalize_svg.py", "svg_to_pptx.py"])
        self.assertIn("--no-animations", calls[-1][2])
        self.assertIn("--no-notes", calls[-1][2])

    def test_quick_studio_options_use_lockless_export_with_speaker_notes(self):
        project, names = self.fixture(3)
        (project / "spec_lock.md").unlink()
        (project / "design_spec.md").unlink()
        calls = []
        job = {"profile": "quick", "mode": "doc", "targetPages": 3,
               "options": {"speakerNotes": True, "narrationAudio": False, "animations": "none"}}
        self.assertTrue(production.handles(job))
        self.assertFalse(production.handles({**job, "options": {"speakerNotes": True}}))
        output = production.finish(job, project, project, sys.executable, self.runner(project, names, calls))
        self.assertEqual(output, project / "exports/final.pptx")
        self.assertEqual([call[0] for call in calls], ["total_md_split.py", "svg_to_pptx.py"])
        self.assertEqual(calls[-1][2], ["--quick-generate", "--image-sizing", "display",
                                        "--no-animations", "--with-notes"])

    def test_quick_passes_automatic_narration_voice_and_verifies_fresh_visuals(self):
        project, names = self.fixture(3)
        self.add_visual_receipts(project, names)
        (project / "notes/narration_voice.txt").write_text("ja-JP-NanamiNeural")
        job = {"profile": "quick", "mode": "dialog", "targetPages": 3,
               "options": {"speakerNotes": True, "narrationAudio": True, "animations": "fade", "visualReview": True}}
        with patch.object(production.importlib.util, "find_spec", return_value=None):
            self.assertFalse(production.handles(job))
        with patch.object(production.importlib.util, "find_spec", return_value=object()):
            self.assertTrue(production.handles(job))
        calls = []
        production.finish(job, project, project, sys.executable, self.runner(project, names, calls))
        self.assertEqual([call[0] for call in calls], [
            "total_md_split.py", "notes_to_audio.py", "svg_to_pptx.py", "narration_sync.py",
        ])
        self.assertEqual(calls[1][2], ["--voice", "ja-JP-NanamiNeural"])
        self.assertIn("--with-notes", calls[2][2])

    def test_stale_quality_report_does_not_start_narration_tools(self):
        project, names = self.fixture(3)
        slide = project / f"svg_output/{names[0]}.svg"
        slide.write_text("<svg><title>updated</title></svg>")
        report_path = project / "validation/svg_quality_report.json"
        calls = []

        def fail_check(command, event):
            calls.append(Path(command[1]).name)
            report = json.loads(report_path.read_text())
            report["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
            report["categories"]["blocking"] = {"count": 1, "issues": [{"file": slide.name, "message": "marker missing"}]}
            report_path.write_text(json.dumps(report))
            raise ValueError("checker failed")

        with self.assertRaisesRegex(production.AuthoringIssue, "marker missing"):
            production.finish(self.job(3, narrationAudio=True), project, project, sys.executable, fail_check)
        self.assertEqual(calls, ["svg_quality_checker.py"])

    def test_valid_stale_pages_receive_one_current_check_before_export(self):
        project, names = self.fixture(3)
        slide = project / f"svg_output/{names[0]}.svg"
        slide.write_text("<svg><title>updated</title></svg>")
        report_path = project / "validation/svg_quality_report.json"
        calls = []
        normal_runner = self.runner(project, names, calls)

        def revalidate(command, event):
            if Path(command[1]).name == "svg_quality_checker.py":
                calls.append((Path(command[1]).name, event, command[3:]))
                report = json.loads(report_path.read_text())
                report["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
                report_path.write_text(json.dumps(report))
            else:
                normal_runner(command, event)

        job = {"profile": "quick", "mode": "dialog", "targetPages": 3,
               "options": {"speakerNotes": False, "narrationAudio": False, "animations": "none"}}
        production.finish(job, project, project, sys.executable, revalidate)
        self.assertEqual([call[0] for call in calls], ["svg_quality_checker.py", "svg_to_pptx.py"])
        self.assertEqual(calls[0][2], ["--quick-generate", "--canonical-authoring", "--stage", "final", "--json"])

    def test_visual_receipt_expires_when_referenced_bitmap_changes(self):
        project, names = self.fixture(1)
        slide = project / f"svg_output/{names[0]}.svg"
        (project / "images").mkdir()
        asset = project / "images/photo.png"
        asset.write_bytes(VALID_PNG)
        slide.write_text('<svg><image href="../images/photo.png"/></svg>')
        self.add_visual_receipts(project, names)
        production.validate_visual_review(project, [slide])
        capture = project / f".preview/{names[0]}.png"
        changed = capture.stat().st_mtime_ns + 1_000_000
        os.utime(asset, ns=(changed, changed))
        with self.assertRaisesRegex(ValueError, "缺少本轮有效的巡检截图"):
            production.validate_visual_review(project, [slide])

    def test_page_count_blocks_export_but_an_incomplete_visual_review_does_not(self):
        project, names = self.fixture(3)
        self.add_visual_receipts(project, names[:2])
        calls = []
        runner = self.runner(project, names, calls)
        with self.assertRaisesRegex(ValueError, "任务要求 10 页"):
            production.finish(self.job(10), project, project, sys.executable, runner)
        self.assertEqual(calls, [])
        output = production.finish(self.job(3, visualReview=True, narrationAudio=False), project, project,
                                   sys.executable, runner)
        self.assertEqual(output, project / "exports/final.pptx")
        self.assertEqual(production.visual_review_pending_pages(project, sorted((project / "svg_output").glob("*.svg"))), [3])

    def test_tool_failure_propagates_without_exporting(self):
        project, names = self.fixture(3)
        calls = []
        runner = self.runner(project, names, calls)

        def cancel(command, event):
            if Path(command[1]).name == "notes_to_audio.py":
                raise InterruptedError("cancelled")
            runner(command, event)

        with self.assertRaises(InterruptedError):
            production.finish(self.job(3), project, project, sys.executable, cancel)
        self.assertFalse(list((project / "exports").glob("*.pptx")))

    def test_native_table_metadata_auto_heals_align_color_and_whitespace_without_losing_native(self):
        project, names = self.fixture(1)
        slide = project / f"svg_output/{names[0]}.svg"
        raw_meta = {
            "schema": "ppt-master.semantic-table.v2",
            "columns": [{"text": "等级", "bold": True}],
            "rows": [[{"text": "掌握基础 AI 认知与 B70 核心常识"}]],
            "defaults": {"cell": {"font_size": 17}},
        }
        slide.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            f'<g id="grade-table" data-pptx-replace-with="table" data-pptx-fallback-sha256="abc123">'
            f'<metadata type="application/json">{json.dumps(raw_meta, ensure_ascii=False)}</metadata>'
            '<text>掌握基础 AI 认知与<tspan>B70 核心常识</tspan></text>'
            '</g></svg>',
            encoding="utf-8",
        )
        report_path = project / "validation/svg_quality_report.json"
        report = json.loads(report_path.read_text())
        report["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
        report_path.write_text(json.dumps(report))
        self.add_visual_receipts(project, names)

        calls = []
        base_runner = self.runner(project, names, calls)
        export_attempts = [0]

        def healing_runner(command, event):
            script = Path(command[1]).name
            if script == "svg_quality_checker.py":
                calls.append((script, event, command[3:]))
                rep = json.loads(report_path.read_text())
                rep["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
                report_path.write_text(json.dumps(rep))
                return
            if script == "svg_to_pptx.py":
                export_attempts[0] += 1
                if export_attempts[0] == 1:
                    calls.append((script, event, command[3:]))
                    raise production.ToolFailure(
                        "svg_to_pptx.py 未能完成，请查看任务日志。",
                        tool="svg_to_pptx.py",
                        code=1,
                        output=(
                            "Error: --native-charts-and-tables stopped because visible SVG-first fallback details are not projected by marker metadata:\n"
                            f"  {slide.name}: grade-table: Native PPTX table fallback text is missing from metadata columns/rows and will disappear with --native-charts-and-tables: '掌握基础 AI 认知与B70 核心常识'\n"
                            f"  {slide.name}: grade-table: Native PPTX table header style not projected from fallback: columns[].align \"l\"\n"
                            f"  {slide.name}: grade-table: Native PPTX table body text color #202724 is not projected to cell color, defaults.run.color, or style.body_text\n"
                        ),
                    )
            base_runner(command, event)

        job = {"profile": "quick", "mode": "dialog", "targetPages": 1,
               "options": {"speakerNotes": False, "narrationAudio": False, "nativeCharts": True, "animations": "none"}}
        output = production.finish(job, project, project, sys.executable, healing_runner, allow_native_repair=True)
        self.assertEqual(output, project / "exports/final.pptx")
        healed_svg = slide.read_text(encoding="utf-8")
        self.assertIn('data-pptx-replace-with="table"', healed_svg)
        self.assertIn('"align":"l"', healed_svg)
        self.assertIn('"color":"#202724"', healed_svg)
        self.assertIn("掌握基础 AI 认知与B70 核心常识", healed_svg)
        # Visual receipt remains valid because no visible pixels changed.
        self.assertEqual(production.visual_review_pending_pages(project, [slide]), [])

    def test_native_export_triggers_ai_repair_when_unhealable_and_demotes_marker_as_closed_loop_fallback(self):
        project, names = self.fixture(1)
        slide = project / f"svg_output/{names[0]}.svg"
        slide.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            '<g id="bad-chart" data-pptx-replace-with="chart" data-pptx-fallback-sha256="xyz">'
            '<metadata type="application/json">{"schema":"ppt-master.semantic-chart.v2"}</metadata>'
            '<text>不可丢弃的图例文字</text></g>'
            '<g id="good-table" data-pptx-replace-with="table" data-pptx-fallback-sha256="ok">'
            '<metadata type="application/json">{"schema":"ppt-master.semantic-table.v2"}</metadata>'
            '<text>保留的原生表格</text></g></svg>',
            encoding="utf-8",
        )
        report_path = project / "validation/svg_quality_report.json"
        report = json.loads(report_path.read_text())
        report["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
        report_path.write_text(json.dumps(report))

        diag = (
            "Error: --native-charts-and-tables stopped because visible SVG-first fallback details are not projected by marker metadata:\n"
            f"  {slide.name}: bad-chart: Native PPTX chart series values missing completely\n"
        )
        calls = []
        base_runner = self.runner(project, names, calls)

        def failing_chart_runner(command, event):
            script = Path(command[1]).name
            if script == "svg_quality_checker.py":
                rep = json.loads(report_path.read_text())
                rep["source_fingerprint"]["files"][0]["sha256"] = production.delivery.digest(slide)
                report_path.write_text(json.dumps(rep))
                return
            if script == "svg_to_pptx.py" and 'id="bad-chart" data-pptx-replace-with="chart"' in slide.read_text(encoding="utf-8"):
                raise production.ToolFailure("svg_to_pptx.py 未能完成，请查看任务日志。", tool=script, code=1, output=diag)
            base_runner(command, event)

        job = {"profile": "quick", "mode": "dialog", "targetPages": 1,
               "options": {"speakerNotes": False, "narrationAudio": False, "nativeCharts": True, "animations": "none"}}

        # Stage 2: With allow_native_repair=True, raises AuthoringIssue carrying exact diagnostics for live AI repair.
        with self.assertRaisesRegex(production.AuthoringIssue, "bad-chart"):
            production.finish(job, project, project, sys.executable, failing_chart_runner, allow_native_repair=True)

        # Stage 3: With allow_native_repair=False (post-repair or export retry), surgically demotes ONLY bad-chart and exports!
        output = production.finish(job, project, project, sys.executable, failing_chart_runner, allow_native_repair=False)
        self.assertEqual(output, project / "exports/final.pptx")
        final_svg = slide.read_text(encoding="utf-8")
        self.assertNotIn('id="bad-chart" data-pptx-replace-with', final_svg)
        self.assertIn("不可丢弃的图例文字", final_svg)
        # Sibling valid native table remains untouched and native-ready!
        self.assertIn('id="good-table" data-pptx-replace-with="table"', final_svg)

    def test_verify_template_use_allows_relocated_retry_job_root_only_with_matching_suffix_and_digest(self):
        project, _ = self.fixture(1)
        outer = tempfile.TemporaryDirectory()
        self.addCleanup(outer.cleanup)
        base = Path(outer.name).resolve()
        old_root = base / "jobs/job_old/run/skills/ppt-master/templates/styles/consulting-decision"
        new_root = base / "jobs/job_new/run/skills/ppt-master/templates/styles/consulting-decision"
        other_root = base / "jobs/job_new/run/skills/ppt-master/templates/styles/other-style"
        spec_bytes = b"# Consulting Decision Spec\n"
        for root in (old_root, new_root, other_root):
            (root / "templates").mkdir(parents=True)
            (root / "templates/design_spec.md").write_bytes(spec_bytes)
        spec_hash = production.delivery.digest(new_root / "templates/design_spec.md")
        installed_dir = project / "templates"
        installed_dir.mkdir(exist_ok=True)
        installed_spec = installed_dir / "design_spec.style.consulting-decision.md"
        installed_spec.write_bytes(spec_bytes)
        receipt = project / "template_install.json"
        receipt.write_text(json.dumps({
            "schema_version": 1,
            "roots": [{
                "workspace_root": str(old_root),
                "specs": [{"kind": "style", "id": "consulting-decision", "path": "templates/design_spec.md"}],
                "files": {"templates/design_spec.md": spec_hash},
            }],
            "installed_specs": [installed_spec.name],
            "files": {f"templates/{installed_spec.name}": spec_hash},
        }), encoding="utf-8")

        # Strict mode rejects relocated root.
        with self.assertRaisesRegex(ValueError, "套用记录没有指向指定模板"):
            production.delivery.verify_template_use(project, [new_root])
        # Relocated retry mode accepts matching suffix + SHA-256 digest.
        verified = production.delivery.verify_template_use(
            project, [new_root], receipt_hash=production.delivery.digest(receipt), allow_relocated=True
        )
        self.assertEqual(verified, receipt)
        # Relocated retry mode still rejects a different template suffix or modified spec bytes.
        with self.assertRaisesRegex(ValueError, "套用记录没有指向指定模板"):
            production.delivery.verify_template_use(project, [other_root], allow_relocated=True)
        (new_root / "templates/design_spec.md").write_bytes(b"# Tampered\n")
        with self.assertRaisesRegex(ValueError, "模板规格与指定模板不一致"):
            production.delivery.verify_template_use(project, [new_root], allow_relocated=True)
