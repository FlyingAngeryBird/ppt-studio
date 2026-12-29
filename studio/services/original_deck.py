"""Release checks for Studio's existing PowerPoint workflows."""

import json
import math
import sys
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from services import delivery


def read_object(path, project):
    if not path.is_file() or not delivery.inside(path, project):
        raise ValueError("缺少本次任务的原稿交付记录。")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("原稿交付记录格式无效。")
    return data


def _slide_roster(archive):
    overrides, _ = delivery._content_types(archive)
    return list(delivery._slide_parts(archive, set(archive.namelist()), overrides))


def _visual_tree(slide):
    namespace = slide.tag.split("}", 1)[0] + "}"
    return ET.tostring(slide.find(f"{namespace}cSld/{namespace}spTree"))


def verify_untouched_slides(source, output, changed):
    with zipfile.ZipFile(source) as baseline, zipfile.ZipFile(output) as exported:
        old, new = _slide_roster(baseline), _slide_roster(exported)
        original_parts, exported_parts = set(baseline.namelist()), set(exported.namelist())
        if len(old) != len(new) or not 0 <= changed < len(old):
            raise ValueError("单页精修改变了原稿页数。")
        for index, ((original, _), (result, _)) in enumerate(zip(old, new)):
            if index == changed:
                continue
            part = Path(original)
            rels = (part.parent / "_rels" / (part.name + ".rels")).as_posix()
            if (original != result or baseline.read(original) != exported.read(result)
                    or (rels in original_parts and (rels not in exported_parts or baseline.read(rels) != exported.read(rels)))):
                raise ValueError(f"单页精修改变了第 {index + 1} 页的原生内容。")
        for part in original_parts:
            if part.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")) and not part.endswith("/"):
                if part not in exported_parts or baseline.read(part) != exported.read(part):
                    raise ValueError("单页精修改变了原稿的母版、版式或主题。")


def verify_edit(project, output, source_hash):
    from authoring_roundtrip import roundtrip_source_fingerprint
    from pptx_delivery_check import audit_pptx_delivery

    baseline = project / "sources/source.pptx"
    manifest = read_object(project / "analysis/roundtrip_manifest.json", project)
    source = manifest.get("source") or {}
    if (manifest.get("schema") != "ppt-master.roundtrip-workspace.v1" or source.get("sha256") != source_hash
            or not delivery.inside(baseline, project) or not baseline.is_file() or delivery.digest(baseline) != source_hash):
        raise ValueError("编辑所用的原生底稿与上传原稿不一致。")
    report = read_object(project / "validation" / f"{output.stem}.report.json", project)
    origin = report.get("source") or {}
    artifact = report.get("output") or {}
    authoring = origin.get("authoring_roundtrip") or {}
    artifact_path = artifact.get("path")
    same_output = False
    if isinstance(artifact_path, str) and artifact_path:
        try:
            same_output = artifact_path == str(output) or Path(artifact_path).resolve() == output.resolve()
        except OSError:
            same_output = artifact_path == str(output)
    if (report.get("schema") != "ppt-master.pptx-postflight-report.v1"
            or report.get("status") not in {"passed", "passed-with-warnings"}
            or authoring.get("schema") != "ppt-master.authoring-roundtrip-materialization.v1"
            or not same_output or artifact.get("bytes") != output.stat().st_size
            or origin.get("fingerprint") != roundtrip_source_fingerprint(project)):
        raise ValueError("成品缺少与当前原稿编辑工作区对应的原生往返导出记录。")
    with zipfile.ZipFile(baseline) as original_package, zipfile.ZipFile(output) as final_package:
        original, exported = _slide_roster(original_package), _slide_roster(final_package)
        summary = authoring.get("export_summary") or {}
        counts = [summary.get(key) for key in ("passthrough", "cloned_passthrough", "patched", "rebuilt")]
        if (summary.get("output_pages") != len(exported) or any(type(n) is not int or n < 0 for n in counts)
                or sum(counts) != len(exported)):
            raise ValueError("编辑稿的实际页数或保留记录与往返导出不一致。")
        passthrough = authoring.get("source_slide_passthrough") or {}
        kept = passthrough.get("slides")
        if (not isinstance(kept, list) or any(type(n) is not int or not 1 <= n <= len(exported) for n in kept)
                or not len(kept) == len(set(kept)) == passthrough.get("count")):
            raise ValueError("编辑稿缺少有效的未改动页面记录。")
        if authoring.get("page_plan") is None:
            if len(original) != len(exported):
                raise ValueError("原稿编辑未提交调整页序方案，成品页数却发生了变化。")
            for index in kept:
                if _visual_tree(original[index - 1][1]) != _visual_tree(exported[index - 1][1]):
                    raise ValueError(f"记录为保留的第 {index} 页与原稿的形状内容不一致。")
    if audit_pptx_delivery(output)["status"] == "failed":
        raise ValueError("编辑稿中的 PowerPoint 结构或内部关系没有通过交付检查。")


def _norm_value(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return round(float(val), 4)
    return val


def _data_signature(slide):
    charts = []
    for chart in slide.get("charts", []):
        series = [
            (str(item.get("name", "")), tuple(_norm_value(v) for v in item.get("values", [])))
            for item in chart.get("series", [])
        ]
        charts.append((tuple(map(str, chart.get("categories", []))), tuple(series)))
    tables = [tuple(tuple("".join(cell.split()) for cell in row) for row in table.get("cells", []))
              for table in slide.get("tables", [])]
    return Counter(charts), Counter(tables)


def verify_beautify(output, baseline_path, check_native):
    from beautify_inventory import _compact, _frozen_strings, build_inventory
    from pptx_ooxml.analyzer import analyze_pptx

    baseline = read_object(baseline_path, baseline_path.parent)
    actual = build_inventory(analyze_pptx(output), {})
    before, after = baseline.get("slides", []), actual["slides"]
    if not before or len(before) != len(after):
        raise ValueError("美化稿的页数与上传原稿不一致。")
    source_canvas, final_canvas = baseline.get("canvas_px") or {}, actual.get("canvas_px") or {}
    source_width, source_height = source_canvas.get("width"), source_canvas.get("height")
    final_width, final_height = final_canvas.get("width"), final_canvas.get("height")
    dimensions = (source_width, source_height, final_width, final_height)
    if (any(not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value) or value <= 0
            for value in dimensions)
            or not math.isclose(source_width / source_height, final_width / final_height, rel_tol=0.015)):
        raise ValueError("美化稿的画幅与上传原稿不一致。")
    for index, (source, exported) in enumerate(zip(before, after), 1):
        frozen = [_compact(value) for value in _frozen_strings(source)]
        rendered = _compact("\n".join(_frozen_strings(exported)))
        if any(value not in rendered for value in frozen) or Counter("".join(frozen)) != Counter(rendered):
            raise ValueError(f"美化稿第 {index} 页存在新增、遗漏或换页的原文。")
        if check_native and _data_signature(source) != _data_signature(exported):
            raise ValueError(f"美化稿第 {index} 页的原生图表数据或表格内容与原稿不一致。")


def main():
    mode, scripts, product, project_path, original, result_path, *options = sys.argv[1:]
    sys.path.insert(0, scripts)
    output, project = Path(product), Path(project_path)
    try:
        if mode == "edit":
            verify_edit(project, output, original)
        elif mode == "beautify":
            verify_beautify(output, Path(original), "native" in options)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        Path(result_path).write_text(json.dumps({"message":str(exc)}, ensure_ascii=False), encoding="utf-8")
        raise SystemExit(1) from None
