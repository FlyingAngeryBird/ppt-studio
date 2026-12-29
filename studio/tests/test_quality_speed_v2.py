"""Regression tests for 10x Quality & Speed V2 upgrades."""

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PIL import Image

from config import PM_ROOT
from design_system import blueprint
from design_system.layouts import compile_slide
from design_system.themes import STYLE_THEMES, THEMES, resolve_theme
from engine_core import prompts, render_review, universal
from engine_core.workspace import Workspace
import engine
from services import jobs as jobs_service
from test_design_system import load_gallery


class QualitySpeedV2Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gallery = load_gallery()

    def test_all_18_visual_styles_resolve_and_compile_cleanly(self):
        self.assertEqual(len(THEMES), 5)
        self.assertGreaterEqual(len(STYLE_THEMES), 18)
        self.assertEqual(resolve_theme("clarity", "ink-notes").background, "#FAF8F2")
        self.assertEqual(resolve_theme("clarity", "blueprint").background, "#0D1F3C")
        self.assertTrue(resolve_theme("clarity", "chalkboard").dark)
        self.assertTrue(resolve_theme("clarity", "dark-tech").dark)

        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "images"
            assets.mkdir()
            for style_key in STYLE_THEMES:
                for layout in ("cover-hero", "pillars", "table"):
                    page = dict(self.gallery.fixture(layout))
                    svg = compile_slide(page, "clarity", 1, assets, pm_root=PM_ROOT, visual_style=style_key)
                    root = ET.fromstring(svg)
                    self.assertEqual(root.get("viewBox"), "0 0 1280 720")

    def test_cover_hero_uses_structured_agenda_without_bullseye_circles(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "images"
            assets.mkdir()
            page = dict(self.gallery.fixture("cover-hero"))
            page["hero"] = "100分"
            page["agenda"] = [
                {"title": "架构精讲", "question": "核心能效优势如何量化？"},
                {"title": "场景实操", "question": "真机基准与排障如何闭环？"},
                {"title": "三级认证", "question": "百分制如何锚定配额激励？"},
            ]
            svg = compile_slide(page, "clarity", 1, assets, pm_root=PM_ROOT, visual_style="ink-notes")
            root = ET.fromstring(svg)
            # Ensure no oversized bullseye circles remain on cover-hero
            big_circles = [float(el.get("r") or 0) for el in root.iter()
                           if el.tag.endswith("circle") and float(el.get("r") or 0) >= 80]
            self.assertEqual(big_circles, [])
            text = "".join(root.itertext())
            self.assertIn("100分", text)
            self.assertIn("架构精讲", text)
            self.assertIn("三级认证", text)

    def test_table_header_uses_primary_fill_and_aligns_numeric_column_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "images"
            assets.mkdir()
            page = dict(self.gallery.fixture("table"))
            page["table"] = {
                "columns": ["维度", "得分门槛", "说明"],
                "rows": [
                    ["金牌认证", "90 分", "优先配额"],
                    ["标准认证", "75 分", "正式上岗"],
                ],
                "numericColumns": [1],
            }
            theme = resolve_theme("clarity", "ink-notes")
            svg = compile_slide(page, "clarity", 2, assets, pm_root=PM_ROOT, visual_style="ink-notes")
            root = ET.fromstring(svg)
            fills = [el.get("fill") for el in root.iter() if el.tag.endswith("rect")]
            self.assertIn(theme.primary, fills)
            header_node = next(
                (el for el in root.iter() if el.tag.endswith("text") and "".join(el.itertext()).strip() == "得分门槛"),
                None,
            )
            self.assertIsNotNone(header_node)
            self.assertEqual(header_node.get("text-anchor"), "end")
            self.assertEqual(header_node.get("fill"), theme.on_primary)

    def test_long_cover_title_keeps_complete_words_and_balances_the_last_line(self):
        page = self.gallery.fixture("cover-hero")
        page.update(title="区域智慧物流园区日间调度中心 2026 Q3 仓储提效与货位周转改革复盘",
                    agenda=[{"title": "复核口径", "question": "如何把本季度交付进度与实际质量变化分开核对并解释？"}])
        for layout in ("cover-hero", "cover-image"):
            for theme in THEMES:
                with self.subTest(layout=layout, theme=theme):
                    svg = compile_slide(dict(page, layout=layout), theme, 1, PM_ROOT, reserve_image=True)
                    title = ET.fromstring(svg).find(".//{*}g[@id='cover-title']")
                    node = max(title.findall(".//{*}text"), key=lambda n: float(n.get("font-size")))
                    lines = list(node.itertext())
                    self.assertGreaterEqual(len(lines), 3)
                    self.assertEqual("".join("".join(lines).split()), "".join(page["title"].split()))
                    self.assertTrue(any("2026 Q3" in line for line in lines))
                    self.assertGreaterEqual(len(lines[-1]), 4)
                    self.assertTrue(lines[-1].endswith("复盘"))

    def test_balance_uses_whole_tokens_and_respects_punctuation(self):
        from design_system.compiler import Slide

        slide = Slide(THEMES["analytics"], "cover", PM_ROOT, PM_ROOT)
        for source, lines in [
            ("GlobalObservability 2026", ["GlobalObservability", "2026"]),
            ("年度指标 提升年度研发效率，推进关键项目。", ["年度指标", "提升年度研发效率，推进关键项", "目。"]),
            ("季度进度较上期提高 12.8% 后的复核", ["季度进度较上期提高 12.8% 后的复", "核"]),
        ]:
            trial = slide._balance_tail(source, lines, 22, True)
            self.assertEqual(len(trial), len(lines))
            self.assertEqual("".join("".join(trial).split()), "".join(source.split()))
            self.assertTrue(all(s[0] not in "，、。；：" for s in trial))
            self.assertLessEqual(max(slide.measure.width(s, 22, True) for s in trial),
                                 max(slide.measure.width(s, 22, True) for s in lines))
            for token in ("12.8%", "GlobalObservability", "2026"):
                if token in source:
                    self.assertTrue(any(token in line for line in trial))

    def test_cover_keeps_explicit_line_breaks(self):
        page = self.gallery.fixture("cover-hero")
        page.update(title="季度服务质量复核\n我们把重点放在\n人")
        title = ET.fromstring(compile_slide(page, "analytics", 1, PM_ROOT)).find(".//{*}g[@id='cover-title']")
        node = max(title.findall(".//{*}text"), key=lambda n: float(n.get("font-size")))
        self.assertEqual(list(node.itertext()), page["title"].splitlines())

    def test_cover_agenda_appears_once_and_missing_image_uses_the_full_canvas(self):
        cover = self.gallery.fixture("cover-hero")
        cover.pop("hero")
        cover["agenda"] = [{"title": "执行回顾", "question": "有哪些新进展？"}]
        root = ET.fromstring(compile_slide(cover, "analytics", 1, PM_ROOT))
        self.assertEqual("".join(root.itertext()).count("执行回顾"), 1)
        heading = root.find(".//{*}g[@id='cover-title']")
        self.assertIn(cover["title"], "".join(heading.itertext()))
        for tail in heading.findall(".//{*}tspan"):
            self.assertGreater(len(tail.text), 2)
        page = self.gallery.fixture("visual")
        page.pop("image")
        root = ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT))
        self.assertFalse([el for el in root.findall(".//{*}circle") if float(el.get("r")) > 80])
        for block in page["blocks"]:
            self.assertIn(block["heading"], "".join(root.itertext()))
        # Preflight measures the narrower photo layout without opening a file.
        page.update(page=2, image="../missing.jpg")
        deck = {"theme": "analytics", "sections": [{"slides": [page]}]}
        universal.feasible_themes(deck, PM_ROOT, require_current=True, image_usage=["provided"])
        self.assertEqual(page["image"], "../missing.jpg")

    def test_inline_sources_block_inlines_small_and_skips_oversized_or_unsafe(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            src = work / "tmp/sources"
            src.mkdir(parents=True)
            small = src / "brief.md"
            small.write_text("# B70 培训方案\n总分100分，85分金牌。", encoding="utf-8")
            job = {"preparedSources": {"uploads/brief.docx": "tmp/sources/brief.md"}}
            text, inlined = universal.inline_sources_block(job, work, max_chars=2000)
            self.assertTrue(inlined)
            self.assertIn("总分100分", text)
            self.assertIn("无需再调用工具读取文件", text)

            # Oversized source must not be silently truncated
            big = src / "huge.md"
            big.write_text("A" * 3000, encoding="utf-8")
            text_big, inlined_big = universal.inline_sources_block(
                {"preparedSources": {"uploads/huge.docx": "tmp/sources/huge.md"}}, work, max_chars=500,
            )
            self.assertFalse(inlined_big)
            self.assertEqual(text_big, "")

            # Traversal outside work must be rejected
            outside = Path(tmp) / "secret.md"
            outside.write_text("TOP SECRET", encoding="utf-8")
            text_esc, inlined_esc = universal.inline_sources_block(
                {"preparedSources": {"x": "../secret.md"}}, work, max_chars=2000,
            )
            self.assertFalse(inlined_esc)
            self.assertEqual(text_esc, "")

    def test_auto_populate_images_respects_none_and_reuses_generated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "images").mkdir(parents=True)
            deck = {
                "schema": blueprint.SCHEMA,
                "thesis": "英特尔 B70 专项培训考评体系闭环落地",
                "tone": "executive",
                "theme": "editorial",
                "visualStyle": "ink-notes",
                "sections": [{
                    "title": "总览",
                    "question": "核心目标是什么？",
                    "slides": [{
                        "page": 1,
                        "layout": "cover-hero",
                        "hero": "96.5%",
                        "title": "英特尔 B70 产品专项培训方案",
                        "lead": "四周完成架构精讲与三级考核认证。",
                        "imagePrompt": "Minimalist modern semiconductor hardware showcase on warm desk",
                        "blocks": [],
                    }],
                }],
            }
            calls = []

            def fake_run_tool(cmd, *, limit=None):
                calls.append(cmd)
                manifest_idx = cmd.index("--manifest") + 1
                manifest = json.loads(Path(cmd[manifest_idx]).read_text(encoding="utf-8"))
                out_dir = Path(cmd[cmd.index("--output") + 1])
                for item in manifest["items"]:
                    im = Image.new("RGB", (640, 480), (40, 60, 80))
                    im.save(out_dir / item["filename"])
                return 0

            # imageUsage=['none'] is a zero-cost no-op
            count_none = universal.auto_populate_images(
                deck, project, {"options": {"imageUsage": ["none"]}},
                python="python3", scripts=Path("/tmp"), env={"IMAGE_BACKEND": "openai", "OPENAI_API_KEY": "sk-test"},
                run_tool=fake_run_tool, cancel_event=threading.Event(),
            )
            self.assertEqual(count_none, 0)
            self.assertEqual(calls, [])

            # imageUsage=['ai'] invokes manifest once, upgrades cover-hero -> cover-image
            count_ai = universal.auto_populate_images(
                deck, project, {"options": {"imageUsage": ["ai"]}},
                python="python3", scripts=Path("/tmp"), env={"IMAGE_BACKEND": "openai", "OPENAI_API_KEY": "sk-test"},
                run_tool=fake_run_tool, cancel_event=threading.Event(),
            )
            self.assertEqual(count_ai, 1)
            self.assertEqual(len(calls), 1)
            slide1 = deck["sections"][0]["slides"][0]
            self.assertEqual(slide1["layout"], "cover-image")
            self.assertEqual(slide1["hero"], "96.5%")
            normalized, _ = blueprint.slide_blueprint(slide1, 1, "总览", {})
            root = ET.fromstring(compile_slide(normalized, "editorial", 1, project / "images"))
            self.assertIsNotNone(root.find(".//{*}image"))
            self.assertIn("96.5%", [el.text for el in root.findall(".//{*}text")])
            self.assertEqual(slide1["image"], "studio_auto_p01.png")

            # Simulated repair retry reuses existing image without calling image_gen again
            slide1.pop("image", None)
            count_reuse = universal.auto_populate_images(
                deck, project, {"options": {"imageUsage": ["ai"]}},
                python="python3", scripts=Path("/tmp"), env={"IMAGE_BACKEND": "openai", "OPENAI_API_KEY": "sk-test"},
                run_tool=fake_run_tool, cancel_event=threading.Event(),
            )
            self.assertEqual(count_reuse, 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(slide1["image"], "studio_auto_p01.png")

    def test_redo_prompt_inlines_svg_omits_reference_guide_and_public_job_exposes_redo_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            proj = work / "projects" / "demo_deck"
            slides = proj / "svg_output"
            slides.mkdir(parents=True)
            svg1 = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><rect width="1280" height="720" fill="#FAF8F3"/><text x="72" y="120" font-family="Noto Sans SC" fill="#1F2A37">英特尔 B70 封面</text></svg>'
            svg2 = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><rect width="1280" height="720" fill="#FAF8F3"/><text x="72" y="120" font-family="Noto Sans SC" fill="#1F2A37">四大核心支柱</text></svg>'
            (slides / "01_cover-hero.svg").write_text(svg1, encoding="utf-8")
            (slides / "02_pillars.svg").write_text(svg2, encoding="utf-8")
            redo = {"action": "redo", "page": 0, "slide": "01_cover-hero.svg", "instruction": "结构化并配一张主题图", "native": False}
            job = {
                "id": "job_redo_v2",
                "mode": "doc",
                "profile": "quick",
                "workspace": "demo_deck",
                "prompt": redo["instruction"],
                "postprocess": redo,
                "options": {"visualReview": True},
            }
            layout = Workspace(job, work, work / "skills/ppt-master", work / "tmp",
                               "HUGE_REFERENCE_GUIDE_SENTINEL", proj, [])
            task = prompts.compose_task(engine, job, layout, 0, redo)
            self.assertIn("目标页完整 SVG 原文", task)
            self.assertIn("英特尔 B70 封面", task)
            self.assertIn("02_pillars.svg: 四大核心支柱", task)
            self.assertIn("studio_image_gen", task)
            self.assertNotIn("HUGE_REFERENCE_GUIDE_SENTINEL", task)

            class DummyRuntime:
                TERMINAL = {"done", "failed", "cancelled"}
                QUEUE = None
                JOBS_STATE = {}
                @staticmethod
                def title_for(_j): return "单页重做"
                @staticmethod
                def _queue_lane(_j): return "production"
                @staticmethod
                def _job_timings(_j, _now): return {}
                @staticmethod
                def can_retry(_j): return False
                @staticmethod
                def _retry_enabled(_j): return False

            pub = jobs_service.public_job(DummyRuntime(), {**job, "state": "running", "created": 1.0, "updated": 2.0})
            self.assertNotIn("postprocess", pub)
            self.assertEqual(pub["postprocessAction"], "redo")
            self.assertEqual(pub["redoPage"], 0)
            self.assertEqual(pub["redoSlide"], "01_cover-hero.svg")

    def test_concurrent_render_review_renders_multiple_slides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assets = root / "images"
            assets.mkdir()
            svgs = []
            for idx, lay in enumerate(("cover-hero", "pillars", "comparison", "metrics"), 1):
                page = dict(self.gallery.fixture(lay))
                path = root / f"{idx:02}_{lay}.svg"
                path.write_bytes(compile_slide(page, "clarity", idx, assets, pm_root=PM_ROOT, visual_style="ink-notes"))
                svgs.append(path)
            render_review.render(svgs)
            for path in svgs:
                png = path.with_suffix(".png")
                self.assertTrue(png.is_file())
                self.assertGreater(png.stat().st_size, 5000)

    def test_blank_page_retries_off_loop_and_does_not_replace_verified_previews(self):
        from unittest.mock import AsyncMock
        import asyncio
        import io

        page = AsyncMock()
        blank = io.BytesIO()
        Image.new("RGB", (320, 180), "white").save(blank, "PNG")
        page.screenshot.return_value = blank.getvalue()
        check = render_review._is_blank
        threads = []

        def observed(data):
            threads.append(threading.get_ident())
            return check(data)

        with tempfile.TemporaryDirectory() as tmp, patch.object(render_review, "_is_blank", observed):
            path = Path(tmp) / "page.svg"
            preview = path.with_suffix(".png")
            preview.write_bytes(b"previous")
            with self.assertRaisesRegex(ValueError, "全空白"):
                asyncio.run(render_review._render_one(page, path, b"<svg/>"))
            self.assertEqual(threads.count(threading.get_ident()), 0)
            self.assertEqual(len(threads), 2)
            self.assertEqual(page.screenshot.await_count, 2)
            self.assertEqual(preview.read_bytes(), b"previous")
            self.assertFalse(path.with_suffix(".png.tmp").exists())

    def test_render_worker_resets_content_and_viewport_between_slides(self):
        with tempfile.TemporaryDirectory() as tmp:
            slides = []
            cases = [(320, 180, "red"), (160, 260, "blue"), (160, 260, "red")]
            for i, (width, height, color) in enumerate(cases):
                path = Path(tmp) / f"{i}.svg"
                path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">'
                                f'<rect width="120" height="90" fill="{color}"/></svg>')
                slides.append(path)
            with patch.dict(os.environ, {"PPT_STUDIO_RENDER_CONCURRENCY": "1"}):
                render_review.render(slides)
            for path, (width, height, color) in zip(slides, cases, strict=True):
                with Image.open(path.with_suffix(".png")) as image:
                    self.assertEqual(image.size, (width, height))
                    self.assertEqual(image.getpixel((20, 20))[:3], (255, 0, 0) if color == "red" else (0, 0, 255))


if __name__ == "__main__":
    unittest.main()
