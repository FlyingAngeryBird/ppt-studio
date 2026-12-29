"""Fixed offline load. Exercise queue, browser, read receipts and native download."""

import argparse
import json
import random
import statistics
import sys
import tempfile
import threading
import time
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "studio"), str(ROOT / "studio/tests"), str(ROOT)]
from test_blueprint import example_blueprint
from test_design_system import load_gallery
from test_p0_universal import UniversalGenerationTest


def workload():
    rng = random.Random(1345)
    chars = "输入记录基准可比审核清单一致口径季度指标地区客户线索转化成本运营留存质量标准交付对应样本改善实验进展决策数据跟踪研发投入资本开支回报受众影响维护风险评估降幅创新员工职责边界门店销售收入费用市场部署测试验证实际收益时间情况规模达成偏差业务用户增长分析"

    def sample(n):
        return "".join(rng.choices(chars, k=n))

    gallery = load_gallery()
    deck = example_blueprint()
    for section in deck["sections"]:
        section["slides"] = []
        for layout in ("pillars", "roadmap") * 3:
            page = gallery.fixture(layout)
            page.update(title=sample(22), lead=sample(39), takeaway=sample(30))
            for block in page["blocks"]:
                block.update(heading=sample(11), body=sample(19) + "，" + sample(16) + "，" + sample(23) + "。",
                             anchor=sample(8))
            section["slides"].append(page)
    return deck


def measure():
    harness = UniversalGenerationTest()
    with patch("test_p0_universal.example_blueprint", return_value=workload()):
        harness.setUp()
    try:
        start = time.monotonic()
        task = harness.task("闭卷校准复核", model="deepseek-flash", mode="dialog", ratio="ppt169", pages=18,
                            options={"imageUsage": ["none"], "speakerNotes": True,
                                     "animations": "none", "visualReview": True})
        job = harness.wait(task, timeout=90)
        seconds = round(time.monotonic() - start, 3)
        harness.assertEqual(job["state"], "done", str(job.get("error"))[:250])
        harness.assertEqual(len(job["pages"]), 18)
        harness.assertEqual(job["fidelityCounts"]["registeredPages"], 18)
        path = job["artifacts"]["pptx"]
        status, data = harness.req("/api/file?path=" + quote(path))
        harness.assertEqual(status, 200)
        digest = sha256()
        with ZipFile(BytesIO(data)) as pptx:
            harness.assertIsNone(pptx.testzip())
            for i in range(1, 19):
                for part in (f"ppt/slides/slide{i}.xml", f"ppt/notesSlides/notesSlide{i}.xml"):
                    digest.update("".join(ET.fromstring(pptx.read(part)).itertext()).encode())
        pages = sorted(((harness.s.ROOT / path).parent.parent / ".preview").glob("*.png"))
        harness.assertEqual(len(pages), 18)
        return dict(seconds=seconds, compile=job["universalAuthoring"]["compileSeconds"],
                    text=digest.hexdigest(), images=sha256(b"".join(p.read_bytes() for p in pages)).hexdigest())
    finally:
        harness.tearDown()


def preflight(runs):
    """Measure only the planning step, with the same local deck and no model I/O."""
    from config import PM_ROOT
    from engine_core import universal

    deck = universal.validated(workload(), {"targetPages": 18})
    page = deck["sections"][1]["slides"][1]
    title = page["title"]

    def timed():
        start = time.perf_counter()
        themes = universal.feasible_themes(deck, PM_ROOT, require_current=True)
        elapsed = time.perf_counter() - start
        if len(themes) != 5 or any("unavailable" in entry for entry in themes.values()):
            raise RuntimeError("Expected all five themes to fit")
        return round(elapsed * 1000, 4)

    first = timed()
    repeat = [timed() for _ in range(runs)]
    edited = []
    for i in range(runs):
        page["title"] = "第" + str(i + 1) + "轮" + title[4:]
        edited.append(timed())
    return dict(pages=18, themes=5, firstMs=first, repeatMs=repeat, oneEditMs=edited,
                medianRepeatMs=statistics.median(repeat), medianOneEditMs=statistics.median(edited))


def notes_only(runs):
    """Measure preflight and local compilation, excluding download and model time."""
    from config import PM_ROOT
    from design_system import blueprint
    from engine_core import universal

    deck = universal.validated(workload(), {"targetPages": 18})
    pages = blueprint.pages_of(deck)
    cancel = threading.Event()
    with tempfile.TemporaryDirectory() as tmp:
        project = Path(tmp)

        def snapshot():
            return {s.name: sha256(s.read_bytes()).digest() for s in (project / "svg_output").glob("*.svg")}

        def build():
            start = time.perf_counter()
            themes = universal.feasible_themes(deck, PM_ROOT, require_current=True)
            middle = time.perf_counter()
            info = universal.compile_project(project, deck, pm_root=PM_ROOT, cancel_event=cancel,
                                             notes=True, preserve=True)
            end = time.perf_counter()
            if len(themes) != 5 or any("unavailable" in entry for entry in themes.values()):
                raise RuntimeError("Not all themes validated")
            return {"fitMs": round((middle - start) * 1000, 4), "totalMs": round((end - start) * 1000, 4),
                    "recompiled": info["compiledPages"]}

        build()
        original, rows = snapshot(), []
        if len(original) != len(pages):
            raise RuntimeError("Missing slide")
        for n in range(1, runs + 1):
            for page in pages:
                page["notes"] = f"第{n}轮讲稿。请在第{page['page']}页复核观察结果、样本范围与责任交接时间。"
            rows.append(build())
            notes = (project / "notes/total.md").read_text(encoding="utf-8")
            if snapshot() != original or any(page["notes"] not in notes for page in pages):
                raise RuntimeError("Slides changed or revised speech was lost")
    return {"pages": len(pages), "themes": 5, "runs": rows,
            "medianFitMs": statistics.median(row["fitMs"] for row in rows),
            "medianTotalMs": statistics.median(row["totalMs"] for row in rows)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, choices=range(1, 11), default=3)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--preflight", action="store_true", help="Time theme checks only")
    modes.add_argument("--notes-only", action="store_true", help="Time a notes-only edit and verify every SVG")
    args = parser.parse_args()
    if args.notes_only:
        print(json.dumps(notes_only(args.runs)))
        sys.exit(0)
    if args.preflight:
        print(json.dumps(preflight(args.runs)))
        sys.exit(0)
    results = [measure() for _ in range(args.runs)]
    if len({(r["text"], r["images"]) for r in results}) != 1:
        raise RuntimeError("Non-reproducible text, notes or previews")
    print(json.dumps({"offline": True, "runs": results,
                      "medianSeconds": statistics.median(r["seconds"] for r in results)}))
