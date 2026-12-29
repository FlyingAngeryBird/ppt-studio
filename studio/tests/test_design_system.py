import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from design_system import composition
from design_system.compiler import upstream
from design_system.layouts import LAYOUTS, compile_slide
from design_system.themes import THEMES
from config import PM_ROOT


def load_gallery():
    source = PM_ROOT.parent / "scripts/verify_design_system_gallery.py"
    spec = importlib.util.spec_from_file_location("verify_design_system_gallery", source)
    gallery = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gallery)
    return gallery


def capacity_fixture(gallery, layout, count):
    page = gallery.fixture(layout)
    page.update(
        title="对照样本的稳定性提高18%，因此可以逐步扩大联合复核并缩短异常回传的周期",
        lead="先对齐采集时点和参与人员，再按新版本保存观察记录。只有保留未调整组和独立复核结果，才能判断此次测得的变化来自执行改进还是样本结构。",
        takeaway="把同一批完整记录交给下一轮负责人，先验明差异是否可以复现，再按影响范围和交接条件分批落实调整并记录最终决定理由。",
    )
    headings = (
        "明确样本采集和处理过程中的各项新要求", "保留原始指标定义和测量条件以便再对照",
        "在开始之前校准异常样本的各项判定标准", "缩短跨组反馈周期并记录责任及完成时间",
        "设定独立复核节点并明确结果保留的边界", "逐一确认项目节奏变化对后续交付的影响",
    )
    bodies = (
        "先把各阶段的输入和输出记录在同一张表内，再结合原始样本核查口径偏差。复核人员应将发现的例外与对应条件一并归档，以便后续能够准确复现观测差异。",
        "比较两轮结果时始终使用同一个基准组，记录测量时段和参与者的变化。若只能取得部分同源记录，则先说明缺项会影响哪些判断，再决定如何分批补齐资料。",
        "把容易造成误判的步骤安排在提交之前检查，明确校准所需的量表与原始文件。再由另一个工作组逐一核对各项差异，保留独立复查人、判定理由及其他约束。",
        "交接时说明哪些情况需要重新执行、哪些可以沿用当前判断，并在每一次反馈中标明责任人。这样的交接记录帮助下一班人员按原定顺序完成同一套检查手续。",
        "按影响范围把样本中的例外分别标记为局部、普遍及待确认。同一条异常应保存各轮独立意见，再用原始记录具体解释此项结论是否能够推广到其他使用场景。",
        "执行调整前根据已有数据预估工作量和处理顺序。实施过程中统计每个阶段的实耗与遗漏情况，以便最终交付时说明究竟改变了什么，以及下一轮还缺些什么。",
    )
    page["blocks"] = [
        {"heading": heading, "body": body, "anchor": f"已复核第{i}组季度样本变化数据18.4% → 24.6% → 31.2%"}
        for i, (heading, body) in enumerate(zip(headings[:count], bodies[:count], strict=True), 1)
    ]
    if layout in {"cover-hero", "flywheel"}:
        page["hero"] = "18.4%→31.2%"
    for metric in page.get("metrics", ()):
        metric.update(value="18.4%→31.2%", label="独立复核样本在各个统计阶段的覆盖率变化记录表")
    if layout == "table":
        page["table"] = {
            "columns": ["复核采集项目", "本期有效记录数量", "上期可比记录数量", "指标变化幅度",
                        "未复核的材料数量", "完成复核周期"],
            "rows": [[f"第{i}组会前采集与交叉复核记录", f"本批次已完成复核并登记共{i + 12}项", f"已登记原始记录{i + 8}条",
                      "18.4%→31.2%", f"需补充的材料{i}件", f"平均耗时{i + 2}.5小时"]
                     for i in range(1, 8)],
        }
    if layout == "chart":
        page["chart"] = {"type": "column", "categories": ["一月", "二月", "三月", "四月", "五月", "六月"],
                         "series": [{"name": "初次复核", "values": [18.4, 20, 24.6, 26, 27, 31.2]},
                                    {"name": "独立复核", "values": [19, 21, 24, 26.5, 27, 30.4]}]}
    return page


class DesignSystemTest(unittest.TestCase):
    def test_comparable_rates_switch_layout_only_when_all_labels_and_units_match(self):
        page = load_gallery().fixture("pillars")
        for i, block in enumerate(page["blocks"]):
            block.update(heading=f"方案{i}着重改善回访客户体验", body="客户回访覆盖了全部在营门店，各区域采用相同反馈口径。",
                         anchor=f"营收贡献{45-i}%；毛利率{76+i}%")
        for theme in THEMES:
            svg = ET.fromstring(compile_slide(page, theme, 2, PM_ROOT))
            self.assertIsNotNone(svg.find(".//{*}g[@id='comparison-scale']"))
            self.assertIn("45%", "".join(svg.itertext()))
        for anchor in ("另一业务45%；毛利率76%", "营收贡献-3%；毛利率76%", "营收贡献101%；毛利率76%"):
            page["blocks"][0]["anchor"] = anchor
            svg = ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT))
            self.assertIsNone(svg.find(".//{*}g[@id='comparison-scale']"))
            self.assertIn(anchor, "".join(svg.itertext()))

    def test_long_trends_short_labels_and_gap_markers(self):
        from design_system.blueprint import chart_data
        page = load_gallery().fixture("chart")
        for n in (13, 24):
            labels = [f"{i+1}月" for i in range(n)]
            values = list(range(n))
            values[1] = None
            page["chart"] = chart_data({"type": "line", "categories": labels,
                                        "series": [{"name": "销售额", "values": values}]}, "趋势")
            chart = ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT)).find(".//{*}g[@id='chart-data']")
            self.assertEqual(len(chart.findall("{*}circle")), n - 1)
            self.assertTrue(set(labels).issubset({"".join(t.itertext()) for t in chart.findall("{*}text")}))
        page["chart"]["categories"] = ["过长且无法完整放入两行的分类标签"] * 24
        with self.assertRaisesRegex(ValueError, "缩短标签"):
            compile_slide(page, "analytics", 2, PM_ROOT)

    def test_inline_trend_value_does_not_cover_axis(self):
        page = load_gallery().fixture("chart")
        page["chart"] = {"type":"line", "categories":["2026 Q1", "2026 Q2", "2026 Q3"],
                         "series":[{"name":"占比", "values":[18.4, 24.6, 31.2]}]}
        root = ET.fromstring(compile_slide(page, "analytics", 2, PM_ROOT))
        group = root.find(".//{*}g[@id='chart-data']")
        label = next(t for t in group.findall("{*}text") if t.text == "18.4")
        point = group.find("{*}circle")
        self.assertEqual(label.get("text-anchor"), "start")
        self.assertGreater(float(label.get("x")), float(point.get("cx")))

    def test_wrap_reuses_results_without_sharing_mutable_lines(self):
        meter = upstream(PM_ROOT)[0]
        for value in ("原始数据完整保留用于独立复核", "增长 24%  以上，按季度检查。", "A\n\nB"):
            for width in (18, 100, 440):
                first = meter.wrap(value, 16, width, True)
                expected = list(first)
                first.clear()
                self.assertEqual(meter.wrap(value, 16, width, True), expected)
                if value.isalpha():
                    self.assertEqual("".join(expected), value)
                    for line, following in zip(expected, expected[1:]):
                        self.assertGreater(meter.width(line + following[0], 16, True), width)

    def test_soft_truncation_preserves_graphemes(self):
        meter = upstream(PM_ROOT)[0]
        value = "年度👩‍💻e\u0301" * 16
        clusters = list(meter.clusters(value))
        for width in (36, 82, 120, 164):
            shortened = meter.ellipsize(value, 16, width)
            self.assertIn(shortened, {"".join(clusters[:i]) + "…" for i in range(len(clusters) + 1)})
            self.assertLessEqual(meter.width(shortened, 16), width)

    def test_mixed_lines_use_font_width_and_keep_punctuation(self):
        measure = upstream(PM_ROOT)[0]
        original = "Outline notes 先看可核对的结果，再决定下一轮范围。"
        lines = measure.wrap(original, 15.5, 141)
        self.assertGreater(len(lines), 1)
        self.assertEqual("".join(lines).replace(" ", ""), original.replace(" ", ""))
        self.assertTrue(all(measure.width(line, 15.5) <= 141 for line in lines))
        self.assertTrue(all(line[0] not in "，。" for line in lines))

    def test_realistic_upper_bound_capacity_all_themes_and_layouts(self):
        self._upper_bound_capacity(focus=False)

    def test_current_composition_upper_bound_capacity_all_themes_and_layouts(self):
        self._upper_bound_capacity(focus=True)

    def _upper_bound_capacity(self, *, focus):
        gallery = load_gallery()
        checker = PM_ROOT / "skills/ppt-master/scripts/svg_quality_checker.py"
        results = []
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            gallery.illustration(assets / "scene.jpg")
            for theme in THEMES:
                project = assets / theme
                roster = project / "svg_output"
                roster.mkdir(parents=True)
                index = 0
                for layout, (_, _, (minimum, maximum), _) in LAYOUTS.items():
                    for count in range(minimum, maximum + 1):
                        index += 1
                        with self.subTest(theme=theme, layout=layout, count=count):
                            page = capacity_fixture(gallery, layout, count)
                            if focus:
                                page.update(composition=composition.VERSION, deliveryMode="reading")
                            self.assertEqual([len(page[k]) for k in ("title", "lead", "takeaway")], [36, 65, 56])
                            self.assertTrue(all([len(b[k]) for k in ("heading", "body", "anchor")] == [18, 70, 35]
                                                for b in page["blocks"]))
                            svg = compile_slide(page, theme, index, assets)
                            (roster / f"{index:02}_{layout}_{count}.svg").write_bytes(svg)
                            results.append((theme, layout, count))
                with self.subTest(theme=theme, checker=True):
                    checked = subprocess.run(
                        [sys.executable, str(checker), str(project), "--quick-generate",
                         "--canonical-authoring", "--stage", "final", "--json"],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertEqual(len(results), 150)

    def test_reported_chart_anchors_and_stack_heading_fit_without_content_loss(self):
        gallery = load_gallery()
        for theme, layout, field, value in (
            ("analytics", "chart", "anchor", "Q1—Q3：18.4%→24.6%→31.2%"),
            ("editorial", "chart", "anchor", "目标品类年增速19.4%，高于市场整体10.8个百分点"),
            ("obsidian", "stack", "heading", "车端：模块化耐盐雾电池包"),
        ):
            with self.subTest(theme=theme, layout=layout):
                page = capacity_fixture(gallery, layout, LAYOUTS[layout][2][1])
                page["blocks"][0][field] = value
                root = ET.fromstring(compile_slide(page, theme, 2, PM_ROOT))
                self.assertTrue(any("".join(node.itertext()) == value for node in root.findall(".//{*}text")))
                if layout == "chart":
                    self.assertTrue(root.findall(".//{*}g[@data-pptx-replace-with='chart']"))

    def test_long_tokens_wrap_without_losing_characters(self):
        typesetter = upstream(PM_ROOT)[0]
        for value in ("18.4%→31.2%", "LONGPROJECTCODE/2026-Q4+CJK", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
            with self.subTest(value=value):
                lines = typesetter.wrap(value, 32, 110)
                self.assertEqual("".join(lines), value)
                self.assertTrue(all(typesetter.width(line, 32) <= 110 for line in lines))

    def test_compilation_is_deterministic_across_the_theme_layout_matrix(self):
        gallery = load_gallery()
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            gallery.illustration(assets / "scene.jpg")
            for theme, chart_type in zip(THEMES, gallery.CHART_TYPES, strict=True):
                for index, layout in enumerate(LAYOUTS, 1):
                    with self.subTest(theme=theme, layout=layout):
                        blueprint = gallery.fixture(layout, chart_type)
                        first = compile_slide(blueprint, theme, index, assets)
                        self.assertEqual(first, compile_slide(blueprint, theme, index, assets))
                        root = ET.fromstring(first)
                        self.assertEqual(root.get("viewBox"), "0 0 1280 720")
                        self.assertGreater(len(root.findall(".//{*}text")), 2)
                        self.assertFalse(root.findall(".//{*}foreignObject"))

    def test_dense_or_outside_assets_produce_a_recoverable_error(self):
        gallery = load_gallery()
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp)
            page = gallery.fixture("pillars")
            page["blocks"][0]["body"] *= 100
            with self.assertRaisesRegex(ValueError, "文字区域需要"):
                compile_slide(page, "platinum", 1, assets)
            page = gallery.fixture("cover-image")
            page["image"] = "../asset.jpg"
            with self.assertRaisesRegex(ValueError, "工作区"):
                compile_slide(page, "platinum", 1, assets)


    def test_small_body_overflow_adapts_and_large_overflow_is_localized(self):
        from design_system.compiler import Box, Slide
        from design_system.layouts import card

        slide = Slide(THEMES["analytics"], "content", PM_ROOT, PM_ROOT)
        body = "标记每次交接的具体条件和完成时间，便于下一组人员在当天核对操作结果。"
        block = {"heading":"复核交接", "body":body, "anchor":"交接记录"}
        card(slide, Box(72, 221, 400, 86), block, compact=True)
        lines = list(slide.root.iter("text"))
        prose = lines[-1]
        self.assertLess(float(prose.get("font-size")), slide.theme.body)
        self.assertGreaterEqual(float(prose.get("font-size")), 12)
        self.assertEqual("".join(prose.itertext()), body)
        with self.assertRaisesRegex(ValueError, r"复核交接.*实际.*约 \d+ 字以内"):
            card(slide, Box(72, 221, 400, 86), {**block, "body":body * 6}, compact=True)

    def test_funnel_connectors_clear_the_sloping_edge_and_each_card(self):
        gallery = load_gallery()
        page = gallery.fixture("funnel")
        for theme in THEMES:
            with self.subTest(theme=theme):
                svg = ET.fromstring(compile_slide(page, theme, 17, PM_ROOT))
                links = svg.findall("{*}line")
                trapezoids = svg.findall("{*}polygon")
                self.assertEqual(len(links), 4)
                for index, (link, shape) in enumerate(zip(links, trapezoids, strict=True), 1):
                    (_, _), (top_right, top), (bottom_right, bottom), (_, _) = [
                        tuple(map(float, point.split(","))) for point in shape.get("points").split()
                    ]
                    x1, x2, y1, y2 = map(lambda key: float(link.get(key)), ("x1", "x2", "y1", "y2"))
                    right_edge = top_right + (bottom_right - top_right) * (y1 - top) / (bottom - top)
                    card = svg.find(f"{{*}}g[@id='stage-{index}']/{{*}}rect")
                    self.assertEqual(y1, y2)
                    self.assertLess(right_edge, x1)
                    self.assertLess(x1, x2)
                    self.assertLess(x2, float(card.get("x")))

    def test_chart_long_category_labels_stay_within_chart_bounds(self):
        import subprocess, sys
        gallery = load_gallery()
        page = gallery.fixture("chart")
        page["chart"] = {
            "type": "column",
            "categories": ["传统柴油集卡", "初代充电纯电集卡", "MegaSwap 换电集卡"],
            "series": [{"name": "5年TCO（万元）", "values": [196, 158, 129]}],
        }
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp) / "chart-check"
            (project / "svg_output").mkdir(parents=True)
            svg = compile_slide(page, "obsidian", 5, PM_ROOT)
            (project / "svg_output/05_chart.svg").write_bytes(svg)
            root = ET.fromstring(svg)
            self.assertFalse([el for el in root.iter("{*}text") if (el.get("transform") or "").startswith("rotate(-35 ")])
            result = subprocess.run(
                [sys.executable, str(PM_ROOT / "skills/ppt-master/scripts/svg_quality_checker.py"),
                 str(project), "--quick-generate", "--canonical-authoring", "--stage", "final"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_wrapped_categories_and_area_opacity_survive_native_powerpoint_export(self):
        page = load_gallery().fixture("chart")
        categories = ["第 1 周", "第 2 周", "第 3 周", "第 4 周"]
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "native"
            slides = project / "svg_output"
            slides.mkdir(parents=True)
            for number, kind in enumerate(("line", "area"), 1):
                page["chart"] = {"type": kind, "categories": categories,
                                 "series": [{"name": "差错单", "values": [24, 19, 17, 14]}]}
                (slides / f"{number:02}_{kind}.svg").write_bytes(compile_slide(page, "analytics", number, project))
            output = project / "charts.pptx"
            scripts = PM_ROOT / "skills/ppt-master/scripts"
            checks = subprocess.run([sys.executable, str(scripts / "svg_quality_checker.py"), str(project),
                                     "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(checks.returncode, 0, checks.stdout + checks.stderr)
            result = subprocess.run([sys.executable, str(scripts / "svg_to_pptx.py"), str(project), "--quick-generate",
                                     "--native-charts-and-tables", "--no-notes", "--no-animations", "-o", str(output)],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            with ZipFile(output) as pptx:
                chart_parts = [name for name in pptx.namelist() if name.startswith("ppt/charts/") and name.endswith(".xml")]
                self.assertEqual(len(chart_parts), 2, result.stdout + result.stderr)
                area_charts = 0
                for part in chart_parts:
                    chart = ET.fromstring(pptx.read(part))
                    self.assertTrue(set(categories).issubset(set(chart.itertext())))
                    if chart.find(".//{*}areaChart") is not None:
                        area_charts += 1
                        self.assertTrue(chart.findall(".//{*}alpha[@val='58000']"))
                self.assertEqual(area_charts, 1)
