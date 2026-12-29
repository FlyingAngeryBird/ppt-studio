import copy
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import PM_ROOT
from design_system import composition
from design_system.compiler import upstream
from design_system.layouts import compile_slide
from design_system.themes import STYLE_THEMES, THEMES
from design_system.typesetting import editorial_measure
from engine_core import universal
from services import delivery
from test_blueprint import example_blueprint
from test_design_system import load_gallery


class CompositionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gallery = load_gallery()

    def test_copy_and_agenda_survive_five_themes_and_all_visual_styles(self):
        layouts = (*composition.RENDERERS, "chart", "table")
        variants = [(theme, None) for theme in THEMES] + [("clarity", style) for style in STYLE_THEMES]
        for theme, style in variants:
            for layout in layouts:
                with self.subTest(layout=layout, theme=theme, style=style):
                    page = self.gallery.fixture(layout)
                    page.update(composition=composition.VERSION, deliveryMode="spoken")
                    page["agenda"] = [{"title": s, "question": "下一步该核对哪些依据？"}
                                      for s in ("输入边界", "核对依据", "结论与行动")]
                    svg = compile_slide(page, theme, 1, PM_ROOT, visual_style=style)
                    root = ET.fromstring(svg)
                    ids = [e.get("id") for e in root.iter() if e.get("id")]
                    self.assertEqual(len(ids), len(set(ids)))
                    visible = "".join("".join(node.itertext()) for node in root.findall(".//{*}text"))
                    whole = "".join(visible.split())
                    fields = [page["title"], page["lead"]]
                    for item in page["blocks"]:
                        fields.extend(item[k] for k in ("heading", "body", "anchor"))
                    if layout == "cover-hero":
                        fields.extend(s["title"] for s in page["agenda"])
                        self.assertIn("cover-rail", ids)
                        self.assertNotIn("KEY METRIC", visible)
                    else:
                        fields.append(page["takeaway"])
                    if layout in ("chart", "table"):
                        self.assertIsNotNone(root.find(f".//{{*}}g[@data-pptx-replace-with='{layout}']"))
                    for text in fields:
                        self.assertIn("".join(text.split()), whole)
                    self.assertNotIn("…", visible)

    def test_quantity_wrap_keeps_amounts_and_units_within_width(self):
        measure = editorial_measure(upstream(PM_ROOT)[0])
        for value in ("4家", "6周", "0.6个百分点", "12分钟", "110万元", "1,200万元", "12 万元",
                      "2026年", "2026 Q3", "2026 年 Q2", "2026年Q1–Q3"):
            width = measure.width(value, 22) + 16
            text = "先用原始记录复核" + value + "后再决定"
            lines = measure.wrap(text, 22, width)
            self.assertTrue(any(value in line for line in lines), (value, lines))
            self.assertTrue(all(measure.width(line, 22) <= width for line in lines))
            self.assertEqual("".join("".join(lines).split()), "".join(text.split()))

    def test_fallback_is_clean_and_historical_approval_is_unchanged(self):
        page = self.gallery.fixture("actions")
        expected = compile_slide(page, "editorial", 3, PM_ROOT)
        with patch.dict(composition.RENDERERS, {"actions": lambda *_: (_ for _ in ()).throw(ValueError("capacity"))}):
            self.assertEqual(compile_slide(dict(page, composition=composition.VERSION), "editorial", 3, PM_ROOT), expected)
        self.assertNotIn("composition", universal.validated(example_blueprint(), {}, approved=True))
        initial = universal.validated(example_blueprint(), {"options": {"deliveryPurpose": "presentation"}})
        self.assertEqual(initial["composition"], composition.VERSION)
        self.assertEqual(universal.validated(initial, {}, approved=True), initial)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            universal.compile_project(root, initial, pm_root=PM_ROOT, cancel_event=threading.Event())
            saved = json.loads((root / universal.MANIFEST).read_text())
            self.assertEqual(initial, saved)
            stats = universal.compile_project(root, dict(initial, deliveryMode="reading"), pm_root=PM_ROOT,
                                              cancel_event=threading.Event(), preserve=True)
            self.assertEqual(stats["preservedPages"], 0)

    def test_picture_digest_detects_same_name_edits_and_invalidates_copy(self):
        raw = example_blueprint()
        page = raw["sections"][0]["slides"][0]
        page.update(layout="visual", image="view.png")
        deck = universal.validated(raw, {})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / "images/view.png"
            image.parent.mkdir()
            Image.new("RGB", (120, 90), "red").save(image)
            svg = root / "svg_output/01_visual.svg"
            def build():
                return universal.compile_project(root, deck, pm_root=PM_ROOT,
                                                 cancel_event=threading.Event(), preserve=True)
            self.assertEqual(build()["compiledPages"], 3)
            before = svg.read_bytes()
            self.assertEqual(build()["preservedPages"], 3)
            self.assertNotIn("imageDigests", deck)
            pptx = root / "sample.pptx"
            pptx.write_bytes(b"receipt fixture")
            slides = delivery.preview_pages(svg.parent)
            stamp = {"draftHash": universal.draft_hash(universal.read_previous(root)),
                     "hashes": [delivery.digest(p) for p in [pptx, *slides]]}
            universal.verify_draft_source(delivery, root, pptx, stamp)
            Image.new("RGB", (120, 90), "blue").save(image)
            with self.assertRaisesRegex(ValueError, "配图"):
                universal.verify_draft_source(delivery, root, pptx, stamp)
            self.assertEqual(build()["preservedPages"], 2)
            self.assertNotEqual(before, svg.read_bytes())
            saved = universal.read_previous(root)
            saved.pop("imageDigests")
            (root / universal.MANIFEST).write_text(json.dumps(saved))
            self.assertEqual(build()["preservedPages"], 2)
            image.rename(root / "missing.png")
            with self.assertRaises(universal.PageCompileIssue):
                build()
            self.assertTrue(svg.is_file())

    def test_explicit_punctuation_and_empty_hero(self):
        page = self.gallery.fixture("cover-hero")
        page.update(composition=composition.VERSION, title="先扩4家，不直接新增18家",
                    agenda=[{"title": "试点和限制", "question": "试点能说明哪些变化？"}])
        page.pop("hero")
        root = ET.fromstring(compile_slide(page, "analytics", 1, PM_ROOT))
        text = root.find(".//{*}g[@id='cover-title']")
        heading = max(text.findall(".//{*}text"), key=lambda e: float(e.get("font-size")))
        self.assertEqual(list(heading.itertext()), ["先扩4家，", "不直接新增18家"])
        self.assertIn("试点能说明哪些变化？", "".join(root.itertext()))

    def test_two_line_covers_without_punctuation_keep_the_subject_and_request_intact(self):
        page = self.gallery.fixture("cover-hero")
        page.update(composition=composition.VERSION)
        pairs = [("同城快取服务试点", "建议先增4家"), ("同城快取服务试点", "建议分批扩店"),
                 ("跨区调度方案", "如何落地"), ("服务质量抽查", "不建议立即取消")]
        for theme in THEMES:
            for subject, clause in pairs:
                with self.subTest(theme=theme, subject=subject, clause=clause):
                    root = ET.fromstring(compile_slide(dict(page, title=subject + clause), theme, 1, PM_ROOT))
                    group = root.find(".//{*}g[@id='cover-title']")
                    heading = max(group.findall(".//{*}text"), key=lambda node: float(node.get("font-size")))
                    self.assertEqual(list(heading.itertext()), [subject, clause])
                    self.assertEqual(float(heading.get("font-size")), 64)

    def test_two_sentence_cover_lead_breaks_at_the_full_stop_unless_manually_wrapped(self):
        page = self.gallery.fixture("cover-hero")
        page.update(composition=composition.VERSION)
        first = "经营委员会会前预读稿。"
        second = "试点门店拣货更快，投诉率也上升了。"
        for expected in ([first, second], [first + "试点门店拣货更快，", "投诉率也上升了。"]):
            lead = ("" if expected[0] == first else "\n").join(expected)
            root = ET.fromstring(compile_slide(dict(page, lead=lead), "analytics", 1, PM_ROOT))
            group = root.find(".//{*}g[@id='cover-title']")
            caption = group.findall(".//{*}text")[-1]
            self.assertEqual(list(caption.itertext()), expected)
            self.assertEqual(float(caption.get("font-size")), 24)

    def test_cover_breaks_keep_quarters_and_explicit_lines(self):
        page = self.gallery.fixture("cover-hero")
        page.update(composition=composition.VERSION)
        def title_lines(text):
            root = ET.fromstring(compile_slide(dict(page, title=text), "analytics", 1, PM_ROOT))
            group = root.find(".//{*}g[@id='cover-title']")
            return list(max(group.findall(".//{*}text"), key=lambda item: float(item.get("font-size"))).itertext())
        title = "华东三甲综合医院日间手术中心 2026 Q3 运营提效与床位周转改革复盘"
        lines = title_lines(title)
        self.assertIn("日间手术中心", lines)
        self.assertTrue(any("2026 Q3" in line for line in lines))
        self.assertEqual("".join("".join(lines).split()), "".join(title.split()))
        self.assertEqual(title_lines("交付前核对\n交付后复盘"), ["交付前核对", "交付后复盘"])

    def test_measured_table_keeps_quantity_labels_whole_in_the_native_grid(self):
        page = self.gallery.fixture("table")
        data = {"columns": ["指标", "2026Q1", "2026Q3", "变化"],
                "rows": [["单均拣货时长（分钟）", "12", "8", "-4分钟"],
                         ["投诉率（%）", "1.2", "1.8", "+0.6个百分点"]],
                "numericColumns": [1, 2]}
        page["table"] = data

        def native(**fields):
            source = dict(page, **fields)
            original = copy.deepcopy(source)
            root = ET.fromstring(compile_slide(source, "analytics", 2, PM_ROOT))
            self.assertEqual(source, original)
            table = root.find(".//{*}g[@data-pptx-replace-with='table']")
            return table, json.loads(table.find("{*}metadata").text)

        legacy, old = native()
        self.assertNotIn("column_widths", old)
        self.assertEqual(old["rows"][0][0]["font_size"], 16)
        for mode in ("spoken", "reading"):
            grid, payload = native(composition=composition.VERSION, deliveryMode=mode)
            widths = payload["column_widths"]
            self.assertAlmostEqual(sum(widths), payload["width"], places=2)
            self.assertGreater(widths[0], widths[1])
            self.assertEqual([float(n.get("width")) for n in grid.findall(".//{*}rect")][:4], widths)
            self.assertTrue(all(cell["font_size"] > 16 for row in payload["rows"] for cell in row))
            self.assertEqual([[cell["text"] for cell in row] for row in payload["rows"]], data["rows"])
            self.assertFalse(grid.findall(".//{*}tspan"))
        long = dict(data, rows=[["按营业门店且同一时间窗内的交付记录口径折算"] * 4])
        _, dense = native(composition=composition.VERSION, deliveryMode="spoken", table=long)
        self.assertEqual([cell["text"] for cell in dense["rows"][0]], long["rows"][0])
        self.assertNotIn("column_widths", dense)

    def test_short_trend_uses_native_label_size_and_keeps_values_and_source(self):
        page = self.gallery.fixture("chart", "line")
        page["chart"]["series"] = page["chart"]["series"][:1]
        def payload():
            root = ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT))
            meta = root.find(".//{*}g[@data-pptx-replace-with='chart']/{*}metadata")
            return json.loads(meta.text)
        self.assertNotIn("line_width", payload()["series"][0])
        page["composition"] = composition.VERSION
        before = copy.deepcopy(page)
        result = payload()
        self.assertEqual(page, before)
        self.assertEqual(result["series"][0]["values"], page["chart"]["series"][0]["values"])
        self.assertEqual(result["series"][0]["line_width"], 4)
        self.assertEqual(result["data_labels"]["font_size"], 18)
        self.assertEqual(result["axes"]["category"]["font_size"], 14)
        page["chart"]["series"][0]["values"][1] = None
        self.assertNotIn("line_width", payload()["series"][0])

    def test_script_evidence_and_proofing_on_first_page_only(self):
        for title, expected in (("验证新的操作记录", "zh-CN"), ("驗證新的操作記錄", "zh-TW"),
                                ("週に一度だけ更新", "ja-JP"), ("기록을 확인합니다", "ko-KR"),
                                ("Sales Q1", None), ("金木水火土", None), ("檔案验证與记录", None)):
            self.assertEqual(composition.proofing_language({"title": title}), expected)
        page = self.gallery.fixture("cover-image")
        page.pop("image")
        page.update(composition=composition.VERSION, hero="4家")
        first = ET.fromstring(compile_slide(page, "editorial", 1, PM_ROOT))
        self.assertIsNotNone(first.find(".//{*}rect[@id='cover-rail']"))
        self.assertEqual(first.get("lang"), "zh-CN")
        self.assertIsNone(ET.fromstring(compile_slide(page, "editorial", 2, PM_ROOT)).get("lang"))

    def test_percentage_comparison_respects_label_order_and_units(self):
        page = self.gallery.fixture("comparison")
        page.update(composition=composition.VERSION)
        page["blocks"][0]["anchor"] = "转化率30%；复购率40%"
        page["blocks"][1]["anchor"] = "转化率34%；复购率36%"
        def render():
            return ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT))
        root = render()
        self.assertIsNotNone(root.find(".//{*}g[@id='comparison-scale']"))
        for rate in ("30%", "40%", "34%", "36%"):
            self.assertIn(rate, "".join(root.itertext()))
        for anchor in ("复购率34%；转化率36%", "转化率34%；复购率36人", "转化率34%；复购率136%"):
            page["blocks"][1]["anchor"] = anchor
            self.assertIsNone(render().find(".//{*}g[@id='comparison-scale']"))
