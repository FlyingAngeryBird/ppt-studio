"""Compile, check, render and export the entire Studio visual system offline."""

import argparse
from io import BytesIO
import json
import math
import re
import subprocess
import sys
import time
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "studio"))

from config import PM_ROOT
from design_system import composition
from design_system.layouts import LAYOUTS, compile_slide
from design_system.themes import THEMES
from engine_core.render_review import render

SCRIPTS = PM_ROOT / "skills/ppt-master/scripts"
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "cx": "http://schemas.microsoft.com/office/drawing/2014/chartex",
}
CHART_TYPES = ("column", "bar", "line", "waterfall", "doughnut")


def illustration(path):
    width, height = 1200, 830
    image = Image.new("RGB", (width, height), "#C6D5E7")
    draw = ImageDraw.Draw(image)
    for y in range(height):
        gradient = y / height
        draw.line((0, y, width, y), fill=tuple(round(a + (b-a) * gradient)
                   for a, b in zip((182, 202, 228), (51, 64, 100))))
    draw.ellipse((695, 98, 996, 399), fill="#FFE3B1")
    for i, shade in enumerate(("#8294AD", "#5B7D96", "#3D607B", "#294962", "#22364E")):
        y = 477 + 66 * i
        line = [(x, y - 60 * math.sin(x / (175 - 15 * i) + i) - 32 * math.sin(x / 86 + i))
                for x in range(0, width + 15, 12)]
        draw.polygon([*line, (width, height), (0, height)], fill=shade)
    draw.line([(x, 667 + 45 * math.sin(x / 160)) for x in range(0, width + 15, 12)],
              fill="#EFC68F", width=6)
    image.save(path, quality=92)


def fixture(layout, chart_type="column", *, cross_zero=False):
    label, role, (_, count), _ = LAYOUTS[layout]
    heads = ("统一口径", "保留对照", "提前校准", "缩短反馈", "界定边界", "复核变化")
    prose = ("先用同一份记录校准输入与输出，再将判断依据和异常样本同时留档，"
             "让不同团队看到一致的变化趋势。")
    short = "沿用同一组样本记录差异，把发现交回负责校准的人。"
    english = ("Keep the source rows and evaluation criteria together so that another reviewer can "
               "reproduce the comparison before acting on it.")
    blocks = [{"heading": head, "body": prose if i % 2 == 0 else short,
               "anchor": ("复核记录　A-07", "Baseline · 24 samples", "以样本为准")[i % 3]}
              for i, head in enumerate(heads[:count])]
    if layout in {"pillars", "comparison", "case", "metrics"}:
        blocks[-1]["body"] = english
    if layout in {"stack", "funnel"}:
        blocks = [{"heading": head, "body": short, "anchor": f"样本 {i+1:02}"}
                  for i, head in enumerate(heads[:count])]
    page = {
        "layout": layout, "eyebrow": f"验证册 / {label}",
        "title": "同一口径让结果能够复核", "lead": "将样本、判断依据和后续动作放在同一条线上。",
        "takeaway": "把对照记录交给下一轮负责人，先复现差异再决定调整范围。",
        "blocks": blocks,
    }
    if role in {"cover", "section"}:
        page["title"] = "让每次变化都有清晰的出处"
        page["lead"] = "用统一样本、独立对照和明确的反馈节奏建立可追溯的决策。"
    if layout == "section":
        page["hero"] = "03"
    if layout == "cover-hero":
        page["hero"] = "96%"
    if layout in {"cover-image", "visual"}:
        page["image"] = "scene.jpg"
    if layout == "metrics":
        page["metrics"] = [{"value": a, "label": b} for a, b in
                           (("96%", "有效样本覆盖"), ("24", "独立对照样本"),
                            ("4.8 h", "复核周期"), ("+12", "补充记录"))]
    if layout == "case":
        page["metrics"] = [{"value": "+24%", "label": "同一组样本复核通过率变化"}]
    if layout == "chart":
        categories = ["A", "B", "C", "D"]
        series = [{"name": "Baseline", "values": [24, 34, 32, 48]},
                  {"name": "Revised", "values": [32, 44, 52, 63]}]
        if chart_type in {"doughnut", "waterfall"}:
            series = series[:1]
        if chart_type == "waterfall":
            series[0]["values"] = [-12, 29, -8, 9] if cross_zero else [24, 14, -6, 32]
        page["chart"] = {"type": chart_type, "categories": categories, "series": series,
                         "show_legend": chart_type not in {"waterfall"}, "legend_position": "b"}
        if chart_type == "waterfall":
            page["chart"]["subtotals"] = [0, 3]
        if chart_type == "bar":
            page["chart"]["grouping"] = "stacked"
    if layout == "table":
        page["table"] = {"columns": ["项目", "原样本", "复核样本", "差异"],
                         "rows": [["输入记录", "32", "48", "+16"], ["有效对照", "20", "34", "+14"],
                                  ["复核动作", "48", "59", "+11"], ["闭环归档", "65%", "82%", "+17 pp"]],
                         "numericColumns": [1, 2, 3]}
    return page


def upstream(project, script, *options):
    subprocess.run([sys.executable, str(SCRIPTS / script), str(project), *map(str, options)],
                   check=True)


def inspect_package(path, layouts, charts=(), *, focus=False):
    result = {}
    with ZipFile(path) as package:
        members = package.namelist()
        slides = [name for name in members if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        if len(slides) != len(layouts):
            raise ValueError(f"PPTX 页数错误：{len(slides)}")
        for index, layout in enumerate(layouts, 1):
            root = ET.fromstring(package.read(f"ppt/slides/slide{index}.xml"))
            counts = {key: len(root.findall(f".//{tag}", NS)) for key, tag in
                      (("text", "p:txBody"), ("shape", "p:sp"), ("connector", "p:cxnSp"),
                       ("picture", "p:pic"), ("table", "a:tbl"), ("chart", "c:chart"))}
            counts["chart"] += len(root.findall(".//cx:chart", NS))
            if not counts["text"] or counts["shape"] <= counts["text"]:
                raise ValueError(f"{layout} 缺少原生文本或独立形状：{counts}")
            expected = {"cover-image": "picture", "visual": "picture", "chart": "chart",
                        "table": "table", "lanes": "connector", "flywheel": "connector"}
            if layout in expected and not counts[expected[layout]]:
                raise ValueError(f"{layout} 缺少 {expected[layout]}：{counts}")
            if focus:
                groups = {e.get("name") for e in root.findall(".//p:grpSp/p:nvGrpSpPr/p:cNvPr", NS)}
                required = {"section": {"chapter-number", "chapter-summary"},
                            "lanes": {"process-1", "process-2"}, "flywheel": {"cycle"},
                            "funnel": {f"funnel-{i}" for i in range(1, 5)},
                            "case": {"case-result"}, "visual": {"illustration"}}
                if missing := required.get(layout, set()) - groups:
                    raise ValueError(f"{layout} 缺少原生可编辑分组 {sorted(missing)}")
                if index == 1 and not root.findall(".//a:rPr[@lang='zh-CN']", NS):
                    raise ValueError("中文图集缺少校对语言")
            result[layout] = counts
        workbook_paths = [name for name in members if name.startswith("ppt/embeddings/") and name.endswith(".xlsx")]
        if len(workbook_paths) != layouts.count("chart"):
            raise ValueError("原生图表的内嵌工作簿数量错误。")
        chart_parts = [name for name in members if re.fullmatch(r"ppt/charts/chart(?:Ex)?\d+\.xml", name)]
        actual_data = []
        for name in chart_parts:
            xml = ET.fromstring(package.read(name))
            relation = f"ppt/charts/_rels/{Path(name).name}.rels"
            relations = ET.fromstring(package.read(relation))
            linked = next(row.get("Target") for row in relations if row.get("Target", "").endswith(".xlsx"))
            embedded = "ppt/embeddings/" + Path(linked).name
            with ZipFile(BytesIO(package.read(embedded))) as workbook:
                sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                strings = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
                values = ["".join(cell.itertext()) for cell in strings.findall("{*}si")]
            rows = []
            for row in sheet.findall(".//{*}row"):
                cells = []
                for cell in row.findall("{*}c"):
                    value = cell.findtext("{*}v")
                    cells.append(values[int(value)] if cell.get("t") == "s" else float(value))
                rows.append(cells)
            if len(rows) < 2:
                raise ValueError(f"内嵌工作簿缺少数据：{embedded}")
            chart_data = {"rows": rows[1:]}
            if "chartEx" in name:
                chart_data["subtotals"] = [int(point.get("val")) for point in xml.findall(".//cx:subtotals/cx:idx", NS)]
                chart_data["cache"] = [float(point.text) for point in xml.findall(".//cx:numDim/cx:lvl/cx:pt", NS)]
            actual_data.append(chart_data)
        for expected in charts:
            rows = [[category, *(item["values"][i] for item in expected["series"])]
                    for i, category in enumerate(expected["categories"])]
            seen = next((item for item in actual_data if item["rows"] == rows), None)
            if seen is None or "subtotals" in expected and (seen.get("subtotals") != expected["subtotals"]
                    or seen.get("cache") != [row[1] for row in rows]):
                raise ValueError(f"内嵌工作簿或图表缓存与输入不一致：{expected['type']}")
        if actual_data:
            result["workbookData"] = actual_data
        result["workbooks"] = len(workbook_paths)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="A new directory for offline evidence")
    parser.add_argument("--compile-only", action="store_true")
    parser.add_argument("--focus", action="store_true", help="Exercise current Studio compositions")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    illustration(output / "scene.jpg")
    timings, paths, package_objects = {}, [], {}
    for theme, chart_type in zip(THEMES, CHART_TYPES, strict=True):
        project = output / theme
        slides = project / "svg_output"
        slides.mkdir(parents=True)
        start = time.perf_counter()
        for index, layout in enumerate(LAYOUTS, 1):
            path = slides / f"{index:02}_{layout}.svg"
            try:
                page = fixture(layout, chart_type)
                if args.focus:
                    page.update(composition=composition.VERSION, deliveryMode="spoken")
                path.write_bytes(compile_slide(page, theme, index, output))
            except (KeyError, ValueError) as exc:
                raise ValueError(f"{theme}/{layout}: {exc}") from exc
            paths.append(path)
        timings[theme] = time.perf_counter() - start
    (output / "compile-seconds.json").write_text(json.dumps(timings, indent=2) + "\n", encoding="utf-8")
    if args.compile_only:
        return
    extra = output / "waterfall-cross-zero"
    extra_slide = extra / "svg_output/01_chart.svg"
    extra_slide.parent.mkdir(parents=True)
    crossing = fixture("chart", "waterfall", cross_zero=True)
    if args.focus:
        crossing["composition"] = composition.VERSION
    extra_slide.write_bytes(compile_slide(crossing, "analytics", 1, output))
    paths.append(extra_slide)
    for theme, chart_type in zip(THEMES, CHART_TYPES, strict=True):
        project = output / theme
        upstream(project, "svg_quality_checker.py", "--quick-generate", "--canonical-authoring", "--stage", "final", "--json")
        package = project / "native.pptx"
        upstream(project, "svg_to_pptx.py", "--quick-generate", "--native-charts-and-tables",
                 "--no-notes", "--no-animations", "-o", package)
        package_objects[theme] = inspect_package(package, list(LAYOUTS), [fixture("chart", chart_type)["chart"]],
                                                 focus=args.focus)
    upstream(extra, "svg_quality_checker.py", "--quick-generate", "--canonical-authoring", "--stage", "final", "--json")
    package = extra / "native.pptx"
    upstream(extra, "svg_to_pptx.py", "--quick-generate", "--native-charts-and-tables",
             "--no-notes", "--no-animations", "-o", package)
    package_objects[extra.name] = inspect_package(package, ["chart"], [crossing["chart"]], focus=args.focus)
    (output / "native-objects.json").write_text(json.dumps(package_objects, indent=2) + "\n", encoding="utf-8")
    render(paths)


if __name__ == "__main__":
    main()
