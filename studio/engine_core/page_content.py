"""Compact reading copy of the authoring SVG pages for the notes pass."""

import hashlib
import json
import re
import runpy
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

import config

from lxml import etree

from services import delivery

SVG = "{http://www.w3.org/2000/svg}"
NON_RENDERING = {"defs", "clipPath", "mask", "marker", "metadata", "pattern", "symbol", "title", "desc"}
NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
ROLE = re.compile(r"(?:^|[-_ ])(title|subtitle|takeaway|conclusion|metric|kpi|heading|caption)(?:$|[-_ ])", re.I)


def _property(node, name, default=None):
    for elem in (node, *node.iterancestors()):
        style = dict((key.strip(), value.strip()) for part in elem.get("style", "").split(";")
                     if ":" in part for key, value in [part.split(":", 1)])
        if name in style:
            return style[name]
        if name in elem.attrib:
            return elem.get(name)
    return default


def _present(node):
    for elem in (node, *node.iterancestors()):
        if not isinstance(elem.tag, str) or not elem.tag.startswith(SVG):
            return False
        if elem.tag.removeprefix(SVG) in NON_RENDERING:
            return False
        style = dict((key.strip(), value.strip()) for part in elem.get("style", "").split(";")
                     if ":" in part for key, value in [part.split(":", 1)])
        if style.get("display", elem.get("display")) == "none":
            return False
        if _number(style.get("opacity", elem.get("opacity", "1")), 1) == 0:
            return False
    return _property(node, "visibility", "visible") not in {"hidden", "collapse"}


def _number(value, default=None):
    match = NUMBER.match(value or "")
    return float(match[0]) if match else default


def _text(node):
    if not _present(node):
        return ""
    parts = [node.text or ""]
    for child in node:
        if child.tag in {SVG + "tspan", SVG + "textPath", SVG + "a"}:
            if child.get("dy") not in {None, "0"}:
                parts.append(" ")
            parts.append(_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def _declared_role(node):
    for elem in (node, *node.iterancestors()):
        for key in ("data-role", "data-pptx-slot", "id"):
            if match := ROLE.search(elem.get(key, "")):
                return match[1].lower()
    return None


@lru_cache(maxsize=1)
def _native_fingerprint():
    source = config.PM_ROOT / "skills/ppt-master/scripts/pptx_shapes/semantic_hash.py"
    return runpy.run_path(str(source))["svg_native_fallback_fingerprint"]


def _data_fields(value, keys):
    return {key: value[key] for key in keys if key in value}


def _chart(payload):
    result = _data_fields(payload, ("type", "title", "subtitle", "category_numeric", "categories",
                                    "values", "levels", "subtotals", "subtotal_indices", "axis_titles",
                                    "caption", "source", "note", "of_pie_type"))
    if isinstance(payload.get("series"), list):
        result["series"] = [_data_fields(series, ("name", "type", "axis", "categories", "values",
                                                   "x", "y", "size", "sizes", "points"))
                            for series in payload["series"] if isinstance(series, dict)]
    if isinstance(payload.get("plots"), list):
        result["plots"] = [dict(_chart(plot), **_data_fields(plot, ("axis",)))
                           for plot in payload["plots"] if isinstance(plot, dict)]
    return result


def _paragraph_text(paragraph):
    if isinstance(paragraph, str):
        return paragraph
    if not isinstance(paragraph, dict):
        return ""
    if isinstance(paragraph.get("text"), str):
        return paragraph["text"]
    runs = paragraph.get("runs")
    return "".join(str(run.get("text", "")) for run in runs if isinstance(run, dict)) if isinstance(runs, list) else ""


def _cell(cell):
    if not isinstance(cell, dict):
        return cell
    if cell.get("merge_continuation"):
        return None
    result = _data_fields(cell, ("text", "row_span", "col_span"))
    if isinstance(cell.get("paragraphs"), list):
        result["paragraphs"] = [_paragraph_text(paragraph) for paragraph in cell["paragraphs"]]
    return result


def _table(payload):
    if payload.get("schema") != "ppt-master.semantic-table.v2":
        return None
    result = {}
    if isinstance(payload.get("columns"), list):
        result["columns"] = [_cell(cell) for cell in payload["columns"]]
    if isinstance(payload.get("rows"), list):
        result["rows"] = [[_cell(cell) for cell in row] for row in payload["rows"] if isinstance(row, list)]
    return result


def _native_data(raw):
    if b"data-pptx-replace-with" not in raw:
        return []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    records = []
    for element in root.iter(SVG + "g"):
        kind = element.get("data-pptx-replace-with")
        if kind not in {"chart", "table"}:
            continue
        metadata = [item for item in element.findall(SVG + "metadata") if item.get("type") == "application/json"]
        if len(metadata) != 1:
            continue
        try:
            payload = json.loads(metadata[0].text or "", parse_constant=lambda _: None)
        except ValueError:
            continue
        if not isinstance(payload, dict) or not element.get("id") or payload.get("name") != element.get("id"):
            continue
        authority = element.get("data-pptx-native-authority")
        if authority == "json":
            if not all(type(payload.get(key)) in {int, float} for key in ("x", "y", "width", "height")):
                continue
        elif (authority is not None or
              element.get("data-pptx-fallback-sha256") != _native_fingerprint()(element, document_root=root)):
            continue
        data = _chart(payload) if kind == "chart" else _table(payload)
        if data:
            records.append({"id": element.get("id"), "kind": kind,
                            "authority": "json" if authority == "json" else "svg-synchronized", "data": data})
    return records


def parse_page(name: str, raw: bytes) -> dict:
    """Read authored visible text and native data projected from its authority."""
    try:
        root = etree.fromstring(raw, etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"{name} 的 SVG 无法读取。") from exc
    doctype = (root.getroottree().docinfo.doctype or "").strip()
    unsafe_doctype = bool(doctype and ("<!ENTITY" in doctype.upper() or "[" in doctype))
    if root.tag != SVG + "svg" or unsafe_doctype:
        raise ValueError(f"{name} 的 SVG 格式无效。")
    box = [_number(piece) for piece in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
    height = box[3] if len(box) == 4 else _number(root.get("height"))
    rows = []
    titles = []
    for node in root.iter(SVG + "text"):
        text = " ".join(_text(node).split())
        if not text:
            continue
        x, y = (_number(_property(node, axis)) for axis in ("x", "y"))
        size = _number(_property(node, "font-size", "16"), 16)
        role = _declared_role(node)
        row = {"text": text, "at": [x, y], "font": size}
        if role:
            row["role"] = role
        rows.append(row)
        if role in {"title", "heading"}:
            titles.append(text)
    if not titles and rows:
        candidates = [row for row in rows if row["at"][1] is not None
                      and (height is None or row["at"][1] <= height * 0.35)] or rows
        titles = [max(candidates, key=lambda row: row["font"])["text"]]
    return {"page": name, "svg": hashlib.sha256(raw).hexdigest(), "titles": titles,
            "text": rows, "images": sum(_present(node) for node in root.iter(SVG + "image")),
            "groups": sum(_present(node) for node in root.iter(SVG + "g")), "nativeData": _native_data(raw)}


def snapshot(project: Path) -> tuple[dict, str]:
    """Extract the current roster and a digest that changes with any authored page."""
    slides = delivery.preview_pages(project / "svg_output")
    if not slides or any(not delivery.inside(slide, project) for slide in slides):
        raise ValueError("没有找到可提取的 SVG 页面。")
    return build_snapshot([parse_page(slide.name, slide.read_bytes()) for slide in slides])


def build_snapshot(pages: list[dict]) -> tuple[dict, str]:
    if not pages:
        raise ValueError("没有找到可提取的 SVG 页面。")
    record = {"schema": "studio.page-content.v1", "pages": pages}
    key = hashlib.sha256(json.dumps([(p["page"], p["svg"]) for p in pages]).encode()).hexdigest()
    return record, key


def notes_semantics(record: dict, filenames) -> str:
    """Fingerprint page order and content covered by retained speaker notes."""
    whole_deck = "total.md" in filenames
    covered = {Path(name).stem for name in filenames}
    pages = []
    for page in record["pages"]:
        fields = {"page": page["page"]}
        if whole_deck or Path(page["page"]).stem in covered:
            fields["text"] = [(row.get("role"), row["text"]) for row in page["text"]]
            fields["native"] = sorted(
                ((item["id"], item["kind"], item["data"]) for item in page["nativeData"]),
                key=lambda item: (item[0], item[1]),
            )
        pages.append(fields)
    return hashlib.sha256(json.dumps(pages, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def refresh(project: Path) -> None:
    """Update the saved summary after authoring or a published page edit."""
    record, _ = snapshot(project)
    output = project / "analysis/page-content.json"
    pending = output.with_suffix(".tmp")
    if not delivery.inside(output, project) or not delivery.inside(pending, project):
        raise ValueError("页面文字摘要路径不属于本次工作区。")
    output.parent.mkdir(exist_ok=True)
    pending.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    pending.replace(output)
