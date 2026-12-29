"""Planned page totals stay independent of the pages already drawn."""

import importlib.util
import json
import queue
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from _p0_harness import P0Harness
from engine_core import agent_timing
from engine_core.events import RunProgress, _detect_planned_outline, _detect_planned_pages, _normalize_outline_items
from services.jobs import public_job


def design_outline(count):
    slides = "".join(f"#### Slide {page:02d}\n" for page in range(1, count + 1))
    return f"## IX. Content Outline\n{slides}## X. Notes\n#### Slide 99\n"


class PlannedPagesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        (self.project / "analysis").mkdir()
        self.blueprint = self.project / "analysis/studio-deck-blueprint.json"
        self.lock = self.project / "spec_lock.md"
        self.spec = self.project / "design_spec.md"

    def test_blueprint_counts_all_sections_before_markdown_or_legacy_pages(self):
        self.spec.write_text(design_outline(8), encoding="utf-8")
        self.lock.write_text("## page_rhythm\n- P01: anchor\n", encoding="utf-8")
        self.blueprint.write_text(json.dumps({
            "sections": [{"slides": [{}, {}]}, {"slides": [{}, {}, {}]}],
            "pages": [{}],
        }), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 5)

    def test_blueprint_supports_top_level_pages(self):
        self.blueprint.write_text(json.dumps({"pages": [{}, {}, {}]}), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 3)

    def test_lock_counts_distinct_filled_pages_within_page_rhythm(self):
        self.spec.write_text(design_outline(8), encoding="utf-8")
        self.lock.write_text(
            "## page_rhythm\n- P01: anchor\n- P1: anchor\n- P02: [fill]\n- P03:  \n"
            "- P05: detail\n## pptx_structure\n- P06: flat\n", encoding="utf-8",
        )
        self.assertEqual(_detect_planned_pages(self.project), 2)

    def test_lock_ignores_empty_and_scaffold_entries(self):
        self.lock.write_text("## page_rhythm\n- P01: [fill]\n- P02:", encoding="utf-8")
        self.assertIsNone(_detect_planned_pages(self.project))

    def test_design_spec_prefers_outline_over_page_count_table(self):
        self.spec.write_text("## I. Project\n| Page Count | 12 |\n" + design_outline(8), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 8)

    def test_design_spec_ignores_scaffold_entries(self):
        self.spec.write_text(
            "## I. Project\n| Page Count | 12 [fill in] |\n"
            "## IX. Content Outline\n#### Slide 01 [fill]\n### Slide 02 · [fill]\n", encoding="utf-8",
        )
        self.assertIsNone(_detect_planned_pages(self.project))

    def test_design_spec_uses_overview_table_when_outline_is_absent(self):
        self.spec.write_text("## I. Project\n| Page Count | 12 |", encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 12)

    def test_missing_corrupt_and_out_of_range_plans(self):
        self.assertIsNone(_detect_planned_pages(None))
        self.assertIsNone(_detect_planned_pages(self.project))
        for content in ('{"sections":[', '{"sections":[null]}', '{"pages":[]}', json.dumps({"pages": [{}] * 99})):
            with self.subTest(content=content[:40]):
                self.blueprint.write_text(content, encoding="utf-8")
                self.assertIsNone(_detect_planned_pages(self.project))
        for count in (0, 99):
            with self.subTest(page_count=count):
                self.spec.write_text(f"## I. Project\n| Page Count | {count} |\n", encoding="utf-8")
                self.assertIsNone(_detect_planned_pages(self.project))
        self.spec.write_text(design_outline(8), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 8)

    def test_watcher_publishes_late_plan_even_when_preview_pages_are_unchanged(self):
        versions = {f"page-{index}.svg": "v1" for index in range(3)}
        runtime = SimpleNamespace(agent_timing=agent_timing, _slide_snapshot=Mock(return_value=versions))
        job = {"targetPages": None}
        patches = []
        progress = RunProgress(runtime, job, patches.append, time.time(), time.monotonic())
        proc = Mock()
        proc.poll.side_effect = [None, None, None, 0]

        def find_project():
            if len(patches) == 1:
                self.spec.write_text(design_outline(10), encoding="utf-8")
            return self.project

        with patch.object(progress.wake, "wait"):
            progress.watch(proc, threading.Event(), threading.Event(), False, lambda **_: False,
                           threading.Event(), lambda: float("inf"), find_project, False, None)

        first, planned, unchanged = patches
        self.assertEqual(first["pages"], list(versions))
        self.assertEqual(first["progress"], 0.408)
        self.assertTrue(first["stage"].startswith("已生成 3 页"))
        self.assertNotIn("plannedPages", first)
        self.assertNotIn("all_slides_ready", first["milestones"])
        self.assertEqual(planned["plannedPages"], 10)
        self.assertEqual(planned["progress"], 0.355)
        self.assertTrue(planned["stage"].startswith("已生成 3/10 页"))
        self.assertNotIn("pages", planned)
        self.assertNotIn("plannedPages", unchanged)
        self.assertNotIn("targetPages", planned)
        self.assertIsNone(job["targetPages"])
        progress.record("slide_ready", pages=10)
        self.assertIn("all_slides_ready", progress.milestones)

    def test_public_job_uses_outline_only_when_no_plan_or_fixed_target_exists(self):
        runtime = SimpleNamespace(
            title_for=lambda job: "测试", TERMINAL={"done"}, _queue_lane=lambda job: "production",
            QUEUE=None, _job_timings=lambda job, now: {}, can_retry=lambda job: False,
        )
        job = {"state": "running", "targetPages": None, "qualityOutline": [{}, {}, {}]}
        self.assertEqual(public_job(runtime, job)["plannedPages"], 3)
        self.assertIsNone(public_job(runtime, job)["targetPages"])
        self.assertEqual(public_job(runtime, {**job, "plannedPages": 10})["plannedPages"], 10)
        self.assertNotIn("plannedPages", public_job(runtime, {**job, "targetPages": 8}))
        self.assertNotIn("plannedOutline", public_job(runtime, job))

    def test_detect_planned_outline_from_blueprint_sections_and_pages(self):
        self.spec.write_text("## IX. Content Outline\n#### Slide 01: Spec Title\n", encoding="utf-8")
        self.lock.write_text("## page_rhythm\n- P01: cover — Lock Title\n", encoding="utf-8")
        self.blueprint.write_text(json.dumps({
            "thesis": "Internal thesis that must not leak",
            "sections": [
                {"title": "Section A", "slides": [
                    {"title": "  Q3   Growth\nOverview  ", "layout": "cover-hero", "body": "Long prose body", "notes": "Speaker note"},
                    {"title": "Market Drivers", "type": "pillars", "evidence": [{"id": "F001"}]},
                ]},
                {"title": "Section B", "slides": [
                    {"title": "Action Plan", "layout": "actions", "takeaway": "Secret takeaway"},
                ]},
            ],
            "pages": [{"title": "Legacy ignored", "layout": "cover"}],
        }), encoding="utf-8")
        outline = _detect_planned_outline(self.project)
        self.assertEqual(outline, [
            {"page": 1, "title": "Q3 Growth Overview", "layout": "cover-hero"},
            {"page": 2, "title": "Market Drivers", "layout": "pillars"},
            {"page": 3, "title": "Action Plan", "layout": "actions"},
        ])
        for item in outline:
            self.assertEqual(set(item), {"page", "title", "layout"})

        self.blueprint.write_text(json.dumps({
            "pages": [
                {"title": "Top Level Cover", "layout": "cover"},
                {"title": "Comparison View", "type": "comparison"},
            ],
        }), encoding="utf-8")
        self.assertEqual(_detect_planned_outline(self.project), [
            {"page": 1, "title": "Top Level Cover", "layout": "cover"},
            {"page": 2, "title": "Comparison View", "layout": "comparison"},
        ])

    def test_detect_planned_outline_empty_blueprint_returns_none_while_pages_still_count(self):
        self.blueprint.write_text(json.dumps({
            "sections": [{"slides": [{}, {}]}],
        }), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 2)
        self.assertIsNone(_detect_planned_outline(self.project))
        self.assertIsNone(_detect_planned_outline(None))
        for content in ('{"sections":[', '{"sections":[null]}', '{"pages":[]}', json.dumps({"pages": [{"title": "Slide"}] * 61})):
            with self.subTest(content=content[:40]):
                self.blueprint.write_text(content, encoding="utf-8")
                self.assertIsNone(_detect_planned_outline(self.project))

    def test_detect_planned_outline_from_spec_lock(self):
        self.spec.write_text("## IX. Content Outline\n#### Slide 01: Fallback Spec\n", encoding="utf-8")
        self.lock.write_text(
            "## page_rhythm\n"
            "- P10: actions - 下一步行动清单\n"
            "- P01: cover — 年度业务复盘\n"
            "- P1: duplicate — should be ignored\n"
            "- P02: two-column | 收入与利润对比\n"
            "- P03: [fill]\n"
            "- P04: [fill in]\n"
            "- P05:   \n"
            "- P06: timeline – 季度推进节奏\n"
            "- P07: data_chart · 核心指标走势\n"
            "- P08: metrics: 关键增长数据\n"
            "- P09: anchor\n"
            "- P11: 16:9 宽屏架构总览\n"
            "- P12: very-long-non-layout-heading-exceeding-24-chars — Subtitle\n"
            "- P13: 这是一段非常长且超过二十四个字符的完整句子标题示例内容 — 补充说明\n"
            "## pptx_structure\n"
            "- P99: flat\n",
            encoding="utf-8",
        )
        self.assertEqual(_detect_planned_outline(self.project), [
            {"page": 1, "title": "年度业务复盘", "layout": "cover"},
            {"page": 2, "title": "收入与利润对比", "layout": "two-column"},
            {"page": 6, "title": "季度推进节奏", "layout": "timeline"},
            {"page": 7, "title": "核心指标走势", "layout": "data_chart"},
            {"page": 8, "title": "关键增长数据", "layout": "metrics"},
            {"page": 9, "title": "anchor", "layout": ""},
            {"page": 10, "title": "下一步行动清单", "layout": "actions"},
            {"page": 11, "title": "16:9 宽屏架构总览", "layout": ""},
            {"page": 12, "title": "very-long-non-layout-heading-exceeding-24-chars", "layout": ""},
            {"page": 13, "title": "这是一段非常长且超过二十四个字符的完整句子标题示例内容 — 补充说明", "layout": ""},
        ])

    def test_detect_planned_outline_from_design_spec(self):
        self.spec.write_text(design_outline(8), encoding="utf-8")
        self.assertEqual(_detect_planned_pages(self.project), 8)
        self.assertIsNone(_detect_planned_outline(self.project))

        self.spec.write_text(
            "## IX. Content Outline\n"
            "### Part 1: 概览\n"
            "#### Slide 10 — 总结与行动\n"
            "#### Slide 01: 执行摘要\n"
            "### Slide 02 · 市场机会\n"
            "#### Slide 03 - 核心方案\n"
            "#### Slide 04: [fill]\n"
            "### Slide 05 · [fill in]\n"
            "#### Slide 06 – 风险与应对\n"
            "## X. Notes\n"
            "#### Slide 99: Ignored Outside Section\n",
            encoding="utf-8",
        )
        self.assertEqual(_detect_planned_outline(self.project), [
            {"page": 1, "title": "执行摘要", "layout": ""},
            {"page": 2, "title": "市场机会", "layout": ""},
            {"page": 3, "title": "核心方案", "layout": ""},
            {"page": 6, "title": "风险与应对", "layout": ""},
            {"page": 10, "title": "总结与行动", "layout": ""},
        ])

    def test_normalize_outline_items_truncates_filters_scaffolds_and_validates(self):
        long_title = "T" * 70
        long_layout = "L" * 40
        normalized = _normalize_outline_items([
            {"title": f"  {long_title}\n extra  ", "layout": f" {long_layout} ", "body": "no prose"},
            {"title": "[fill]", "layout": "cover"},
            {"title": "Prefix " + ("x" * 50) + " [fill in]", "layout": "pillars"},
            {"title": "Real Title", "layout": "[FILL]"},
            {"heading": "Second\tSlide", "type": "grid"},
            {"topic": "Third Slide"},
        ])
        self.assertEqual(normalized, [
            {"page": 1, "title": "T" * 48, "layout": "L" * 24},
            {"page": 2, "title": "Second Slide", "layout": "grid"},
            {"page": 3, "title": "Third Slide", "layout": ""},
        ])
        self.assertIsNone(_normalize_outline_items(None))
        self.assertIsNone(_normalize_outline_items([]))
        self.assertIsNone(_normalize_outline_items("not-a-list"))
        self.assertIsNone(_normalize_outline_items([{}, {"title": "   ", "layout": ""}]))
        self.assertIsNone(_normalize_outline_items([{"title": "[fill]"}, {"title": "[fill in]"}]))
        self.assertIsNone(_normalize_outline_items([{"title": f"S{i}"} for i in range(61)]))

    def test_watcher_emits_planned_outline_for_auto_and_fixed_target_and_deduplicates(self):
        versions = {f"page-{index}.svg": "v1" for index in range(2)}
        first_blueprint = {"sections": [{"slides": [
            {"title": "封面总览", "layout": "cover"},
            {"title": "核心指标", "layout": "metrics"},
            {"title": "行动路线", "layout": "actions"},
        ]}]}
        updated_blueprint = {"sections": [{"slides": [
            {"title": "封面总览（更新）", "layout": "cover"},
            {"title": "核心指标", "layout": "metrics"},
            {"title": "行动路线", "layout": "actions"},
        ]}]}

        # 1) Auto-pages (targetPages=None): emits both plannedPages and plannedOutline, skips duplicate, re-emits on update
        runtime = SimpleNamespace(agent_timing=agent_timing, _slide_snapshot=Mock(return_value=versions))
        patches = []
        progress = RunProgress(runtime, {"targetPages": None}, patches.append, time.time(), time.monotonic())
        proc = Mock()
        proc.poll.side_effect = [None, None, None, None, 0]

        def find_auto_project():
            if len(patches) == 1:
                self.blueprint.write_text(json.dumps(first_blueprint), encoding="utf-8")
            elif len(patches) == 3:
                self.blueprint.write_text(json.dumps(updated_blueprint), encoding="utf-8")
            return self.project

        with patch.object(progress.wake, "wait"):
            progress.watch(proc, threading.Event(), threading.Event(), False, lambda **_: False,
                           threading.Event(), lambda: float("inf"), find_auto_project, False, None)

        tick1, tick2, tick3, tick4 = patches
        self.assertNotIn("plannedOutline", tick1)
        self.assertEqual(tick2["plannedPages"], 3)
        self.assertEqual(tick2["plannedOutline"], [
            {"page": 1, "title": "封面总览", "layout": "cover"},
            {"page": 2, "title": "核心指标", "layout": "metrics"},
            {"page": 3, "title": "行动路线", "layout": "actions"},
        ])
        self.assertNotIn("plannedOutline", tick3)
        self.assertNotIn("plannedPages", tick3)
        self.assertEqual(tick4["plannedOutline"][0]["title"], "封面总览（更新）")
        self.assertNotIn("plannedPages", tick4)

        # 2) Fixed targetPages > 0: still emits plannedOutline without emitting plannedPages
        fixed_patches = []
        fixed_progress = RunProgress(runtime, {"targetPages": 3}, fixed_patches.append, time.time(), time.monotonic())
        fixed_proc = Mock()
        fixed_proc.poll.side_effect = [None, None, 0]
        self.blueprint.write_text(json.dumps(first_blueprint), encoding="utf-8")
        with patch.object(fixed_progress.wake, "wait"):
            fixed_progress.watch(fixed_proc, threading.Event(), threading.Event(), False, lambda **_: False,
                                 threading.Event(), lambda: float("inf"), lambda: self.project, False, None)

        f1, f2 = fixed_patches
        self.assertNotIn("plannedPages", f1)
        self.assertEqual(f1["plannedOutline"], [
            {"page": 1, "title": "封面总览", "layout": "cover"},
            {"page": 2, "title": "核心指标", "layout": "metrics"},
            {"page": 3, "title": "行动路线", "layout": "actions"},
        ])
        self.assertNotIn("plannedOutline", f2)

        # 3) Pre-populated job["plannedOutline"] avoids redundant emit when disk outline matches
        pre_patches = []
        pre_progress = RunProgress(
            runtime, {"targetPages": 3, "plannedOutline": f1["plannedOutline"]},
            pre_patches.append, time.time(), time.monotonic(),
        )
        pre_proc = Mock()
        pre_proc.poll.side_effect = [None, 0]
        with patch.object(pre_progress.wake, "wait"):
            pre_progress.watch(pre_proc, threading.Event(), threading.Event(), False, lambda **_: False,
                               threading.Event(), lambda: float("inf"), lambda: self.project, False, None)
        self.assertNotIn("plannedOutline", pre_patches[0])

    def test_public_job_derives_and_preserves_planned_outline_without_leaking_blueprint(self):
        runtime = SimpleNamespace(
            title_for=lambda job: "测试", TERMINAL={"done"}, _queue_lane=lambda job: "production",
            QUEUE=None, _job_timings=lambda job, now: {}, can_retry=lambda job: False,
        )

        # From approvedBlueprint (sections), keeping approvedBlueprint private
        bp_sections = {
            "thesis": "Private thesis",
            "sections": [
                {"title": "S1", "slides": [{"title": "  Intro\nSlide ", "layout": "cover-hero", "body": "Long prose"}]},
                {"title": "S2", "slides": [{"title": "A" * 60, "type": "B" * 30, "notes": "Private notes"}]},
            ],
        }
        job_bp = {"state": "running", "targetPages": 2, "approvedBlueprint": bp_sections}
        pub_bp = public_job(runtime, job_bp)
        self.assertNotIn("approvedBlueprint", pub_bp)
        self.assertEqual(pub_bp["plannedOutline"], [
            {"page": 1, "title": "Intro Slide", "layout": "cover-hero"},
            {"page": 2, "title": "A" * 48, "layout": "B" * 24},
        ])

        # From approvedBlueprint (top-level pages)
        job_pages_bp = {"state": "running", "approvedBlueprint": {"pages": [{"title": "Single", "layout": "hero"}]}}
        pub_pages_bp = public_job(runtime, job_pages_bp)
        self.assertNotIn("approvedBlueprint", pub_pages_bp)
        self.assertEqual(pub_pages_bp["plannedOutline"], [{"page": 1, "title": "Single", "layout": "hero"}])

        # From qualityOutline (dicts with title/heading/topic & layout/type)
        job_qo_dicts = {
            "state": "running",
            "qualityOutline": [
                {"page": 1, "title": "封面", "layout": "cover", "evidence": "F001 secret"},
                {"page": 2, "heading": "增长分析", "type": "chart"},
                {"page": 3, "topic": "下一步计划"},
            ],
        }
        self.assertEqual(public_job(runtime, job_qo_dicts)["plannedOutline"], [
            {"page": 1, "title": "封面", "layout": "cover"},
            {"page": 2, "title": "增长分析", "layout": "chart"},
            {"page": 3, "title": "下一步计划", "layout": ""},
        ])

        # From qualityOutline (list of strings)
        job_qo_strings = {"state": "running", "qualityOutline": ["封面总览", "[fill]", "核心结论"]}
        self.assertEqual(public_job(runtime, job_qo_strings)["plannedOutline"], [
            {"page": 1, "title": "封面总览", "layout": ""},
            {"page": 2, "title": "核心结论", "layout": ""},
        ])

        # Preserves explicit job["plannedOutline"] over approvedBlueprint/qualityOutline
        explicit = [{"page": 1, "title": "Live Disk Outline", "layout": "pillars"}]
        job_explicit = {
            "state": "running",
            "plannedOutline": explicit,
            "approvedBlueprint": bp_sections,
            "qualityOutline": ["Fallback"],
        }
        pub_explicit = public_job(runtime, job_explicit)
        self.assertEqual(pub_explicit["plannedOutline"], explicit)
        self.assertNotIn("approvedBlueprint", pub_explicit)

        # Malformed or empty inputs never raise and emit no invalid plannedOutline
        for bad_job in (
            {"state": "running", "approvedBlueprint": "corrupt", "qualityOutline": 123},
            {"state": "running", "approvedBlueprint": {"sections": [None]}, "qualityOutline": [None, 42]},
            {"state": "running", "approvedBlueprint": {"sections": [{"slides": [{}, {}]}]}},
            {"state": "running", "plannedOutline": [], "qualityOutline": [{"title": "[fill in]"}]},
            {"state": "running", "qualityOutline": [{"title": f"Slide {i}"} for i in range(61)]},
        ):
            with self.subTest(bad_job=bad_job):
                pub = public_job(runtime, bad_job)
                self.assertNotIn("approvedBlueprint", pub)
                self.assertNotIn("plannedOutline", pub)


@unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
class PlannedPagesBrowserTest(P0Harness):
    def test_production_tracks_unknown_planned_and_final_totals(self):
        from playwright.sync_api import expect, sync_playwright

        commands = queue.Queue()
        sample_outline = [
            {"page": 1, "title": "项目总览与核心结论", "layout": "cover-hero"},
            {"page": 2, "title": "Q3 营收指标看板", "layout": "metrics"},
            {"page": 3, "title": "业务结构拆解", "layout": "pillars"},
            {"page": 4, "title": "渠道转化漏斗分析", "layout": "chart"},
            {"page": 5, "title": "方案对比与取舍", "layout": "comparison"},
            {"page": 6, "title": "系统架构演进", "layout": "stack"},
            {"page": 7, "title": "客户实证案例", "layout": "case"},
            {"page": 8, "title": "季度推进路线图", "layout": "roadmap"},
            {"page": 9, "title": "风险与护栏机制", "layout": "table"},
            {"page": 10, "title": "下一步行动决议", "layout": "actions"},
        ]

        def engine(job, emit, cancel):
            project = self.s.JOBS / job["id"] / "run/projects" / job["workspace"]
            emit({"state": "running", "milestones": {"agent_started": time.time()}})
            while not cancel.is_set():
                try:
                    command = commands.get(timeout=0.1)
                except queue.Empty:
                    continue
                if command == "preview":
                    self.create_deck(job["workspace"], "测试", pages=3, base=project.parent)
                    pages = [str(path.relative_to(self.s.ROOT)) for path in sorted(project.glob("svg_output/*.svg"))]
                    emit({"state": "running", "pages": pages, "milestones": {"checking": time.time()}})
                elif command == "plan":
                    emit({"state": "running", "plannedPages": 10, "plannedOutline": sample_outline})
                elif command == "finish":
                    deck = self.create_deck(job["workspace"], "测试", pages=10)
                    emit({"state": "done", "artifacts": {"pptx": deck}})
                    return
                else:
                    return

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            with patch.object(self.s.engine, "run", side_effect=engine):
                browser = playwright.chromium.launch()
                try:
                    task = self.task("自动规划页数", profile="quick")
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                    page.evaluate("async id => (await import('/static/js/production.js')).openProduction(id)", task)
                    detail = page.locator("#production-detail")
                    badge = page.locator("#production-stage-page")
                    percentage = page.locator("#production-progress-pct")
                    milestones = page.locator("#production-milestones")
                    next_page = page.locator("#production-stage-next")
                    prev_page = page.locator("#production-stage-prev")
                    board = page.locator("#production-live-board")
                    dock = page.locator("#production-live-dock")
                    lightbox = page.locator("#production-lightbox-title")

                    # Act 1: Living Drafting Canvas shows real title, zero duplicate progress telemetry
                    expect(board).to_be_visible()
                    expect(board).to_have_attribute("data-scene", "distill")
                    expect(board).to_have_attribute("data-planned-count", "0")
                    expect(board.locator(".sdc-art-title")).to_contain_text("自动规划页数")
                    expect(board.locator(".sdc-sb-card")).to_have_count(0)
                    expect(board).not_to_contain_text("%")

                    commands.put("preview")
                    expect(detail).to_contain_text("已生成 3 页 · 总页数自动规划中")
                    expect(detail).not_to_contain_text("共 3 页 · 已完成 3 页")
                    expect(badge).to_have_text("第 3 页（已生成 3 页）")
                    expect(page.locator("#production-page")).to_have_text("第 3 页（已生成 3 页）")
                    expect(next_page).to_be_disabled()
                    self.assertLess(int(percentage.inner_text().rstrip("%")), 70)
                    expect(milestones).not_to_contain_text("3/3")
                    expect(milestones.locator('[aria-current="step"]')).to_have_text("逐页绘制 已出 3 页")
                    # Latest slide stays unobstructed (no dark bottom progress bar)
                    expect(dock).to_be_hidden()
                    # Stepping back to an earlier page shows non-intrusive top-right arrival toast
                    prev_page.click()
                    expect(badge).to_have_text("第 2 页（已生成 3 页）")
                    expect(dock).to_be_visible()
                    expect(dock).to_contain_text("第 3 页已生成")
                    dock.locator("[data-jump-latest]").click()
                    expect(badge).to_have_text("第 3 页（已生成 3 页）")
                    expect(dock).to_be_hidden()

                    page.locator("#production-zoom").click()
                    expect(lightbox).to_have_text("第 3 页 · 成品稿")

                    commands.put("plan")
                    expect(detail).to_contain_text("计划共 10 页 · 已完成 3 页")
                    expect(badge).to_have_text("第 3 / 10 页")
                    expect(lightbox).to_have_text("第 3 / 10 页 · 成品稿")
                    expect(milestones).to_contain_text("逐页绘制 3/10")
                    expect(next_page).to_be_enabled()
                    expect(dock).to_be_hidden()
                    _, job = self.req(f"/api/jobs/{task}")
                    self.assertIsNone(job["targetPages"])
                    self.assertEqual(job["plannedPages"], 10)
                    self.assertEqual(len(job["plannedOutline"]), 10)

                    # Clicking unrendered slot 4 shows Act 3 precision drafting tailored to Page 4
                    page.locator("#production-lb-close").click()
                    next_page.click()
                    expect(board).to_be_visible()
                    expect(board).to_have_attribute("data-scene", "drafting")
                    expect(board).to_have_attribute("data-planned-count", "10")
                    expect(board.locator(".sdc-draft-pill")).to_have_text("P04")
                    expect(board.locator(".sdc-draft-title")).to_contain_text("渠道转化漏斗分析")

                    prev_page.click()
                    commands.put("finish")
                    expect(detail).to_have_text("共 10 页")
                    expect(percentage).to_have_text("100%")
                finally:
                    commands.put("stop")
                    browser.close()

    def test_stage_canvas_evolves_across_acts_and_honors_dark_style(self):
        from playwright.sync_api import expect, sync_playwright

        commands = queue.Queue()
        outline_10 = [
            {"page": i, "title": f"第 {i} 页主题观点", "layout": ["cover-hero", "metrics", "chart", "comparison", "pillars", "roadmap", "visual", "table", "case", "actions"][i - 1]}
            for i in range(1, 11)
        ]

        def engine(job, emit, cancel):
            emit({"state": "preparing", "milestones": {"agent_started": time.time()}, "activity": [{"code": "reading", "at": time.time()}]})
            while not cancel.is_set():
                try:
                    command = commands.get(timeout=0.1)
                except queue.Empty:
                    continue
                if command == "storyboard":
                    emit({
                        "state": "preparing",
                        "plannedPages": 10,
                        "plannedOutline": outline_10,
                        "milestones": {"agent_started": time.time(), "outline_ready": time.time()},
                        "activity": [{"code": "outline_ready", "at": time.time()}],
                    })
                elif command == "drafting":
                    emit({
                        "state": "running",
                        "milestones": {"agent_started": time.time(), "outline_ready": time.time(), "designing": time.time()},
                        "activity": [{"code": "image_gen", "at": time.time()}],
                    })
                else:
                    return

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            with patch.object(self.s.engine, "run", side_effect=engine):
                browser = playwright.chromium.launch()
                try:
                    task = self.task("深蓝工程架构复盘", profile="quick", options={"visualStyle": "blueprint"})
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{self.http.server_port}/")
                    page.evaluate("async id => (await import('/static/js/production.js')).openProduction(id)", task)
                    board = page.locator("#production-live-board")

                    # Act 1: Distill with dark blueprint palette
                    expect(board).to_be_visible()
                    expect(board).to_have_attribute("data-scene", "distill")
                    expect(board).to_have_class(re.compile(r"\bis-dark\b"))
                    expect(board.locator(".sdc-art-tag")).to_contain_text("工程蓝图")
                    expect(board.locator(".sdc-art-title")).to_contain_text("深蓝工程架构复盘")

                    # Act 2: Storyboard with real titles & overflow tile
                    commands.put("storyboard")
                    expect(board).to_have_attribute("data-scene", "storyboard")
                    expect(board.locator(".sdc-sb-card")).to_have_count(8)
                    expect(board.locator(".sdc-sb-card.is-more")).to_contain_text("+3 页")
                    expect(board.locator(".sdc-sb-title").first).to_have_text("第 1 页主题观点")

                    # Act 3: Precision drafting in AI image mode
                    commands.put("drafting")
                    expect(board).to_have_attribute("data-scene", "drafting")
                    expect(board.locator(".sdc-draft-zone-head")).to_contain_text("AI 配图渲染中")
                    expect(board.locator(".sdc-whisper-text")).to_contain_text("绘制主题配图")
                finally:
                    commands.put("stop")
                    browser.close()
