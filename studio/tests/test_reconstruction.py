import json
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))

import delivery
import reconstruction


class ReconstructionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        for path in ("sources", "images", "analysis/ocr", "svg_output"):
            (self.root / path).mkdir(parents=True)
        self.source = self.root / "sources/01_page.png"
        self.image = self.root / "images/page.png"
        Image.new("RGB", (40, 20), "red").save(self.source)
        shutil.copy2(self.source, self.image)
        self.pptx = self.root / "rendered.pptx"
        shutil.copy2(STUDIO / "tests/fixtures/minimal.pptx", self.pptx)
        self.inputs = {"sources/01_page.png":delivery.digest(self.source)}
        self.frame = {"source":"sources/01_page.png", "normalized":"images/page.png", "page":1,
                      "sha256":delivery.digest(self.image), "pixel_size":[40,20], "source_bbox":[0,0,40,20],
                      "unresolved":[]}
        (self.root / "svg_output/01_page.svg").touch()
        self.write_evidence()

    def write_evidence(self, text="STUDIO_FIXTURE_TEXT"):
        (self.root / reconstruction.INVENTORY).write_text(json.dumps({"pages":[self.frame]}))
        (self.root / "analysis/ocr/page.json").write_text(json.dumps({
            "page_image":"images/page.png", "page_pixels":[40,20], "blocks":[{"lines":[{"text":text}]}],
        }))

    def verify(self):
        reconstruction.verify(self.root, self.pptx, 1, self.inputs)

    def test_matches_native_text_and_rejects_visible_wording_that_is_missing(self):
        self.verify()
        self.write_evidence("源图上的数字 57")
        with self.assertRaisesRegex(ValueError, "可编辑文本"):
            self.verify()

    def test_original_screenshot_is_rejected_even_if_editable_text_is_also_present(self):
        with zipfile.ZipFile(self.pptx, "a") as package:
            package.write(self.image, "ppt/media/reference.png")
        with self.assertRaisesRegex(ValueError, "整页原图"):
            self.verify()

    def test_missing_upload_and_altered_crop_are_rejected(self):
        self.inputs["sources/02_page.png"] = self.inputs["sources/01_page.png"]
        with self.assertRaisesRegex(ValueError, "漏掉了上传"):
            self.verify()
        self.inputs.pop("sources/02_page.png")
        Image.new("RGB", (40, 20), "blue").save(self.image)
        self.frame["sha256"] = delivery.digest(self.image)
        self.write_evidence()
        with self.assertRaisesRegex(ValueError, "归一化图与原图页框不符"):
            self.verify()

    def test_prepare_pages_normalizes_and_creates_downscaled_preview(self):
        project = self.root / "prepared"
        (project / "sources").mkdir(parents=True)
        big_source = project / "sources/01_slide.png"
        Image.new("RGB", (1920, 1080), (20, 40, 80)).save(big_source)
        archived = {"sources/01_slide.png": delivery.digest(big_source)}

        manifest = reconstruction.prepare_pages(project, archived, preview_max_side=1024)
        self.assertEqual(manifest["canvas"], [1280, 720])
        self.assertEqual(len(manifest["pages"]), 1)
        page = manifest["pages"][0]
        self.assertEqual(page["pixel_size"], [1920, 1080])
        self.assertEqual(page["normalized"], "images/source-pages/01_slide.png")
        self.assertEqual(page["preview"], "analysis/previews/01_slide.jpg")
        with Image.open(project / page["normalized"]) as norm:
            self.assertEqual(norm.size, (1920, 1080))
        with Image.open(project / page["preview"]) as prev:
            self.assertEqual(max(prev.size), 1024)
            self.assertEqual(prev.size, (1024, 576))
        self.assertTrue((project / reconstruction.INVENTORY).is_file())

    def test_handoff_ready_requires_clean_matching_final_report(self):
        self.assertFalse(reconstruction.handoff_ready(self.root))
        validation = self.root / "validation"
        validation.mkdir(exist_ok=True)
        svg = self.root / "svg_output/01_page.svg"
        svg.write_text("<svg/>", encoding="utf-8")
        report_path = validation / "svg_quality_report.json"

        def write_report(blocking_count, sha=None):
            report_path.write_text(json.dumps({
                "schema": "ppt-master.svg-quality-report.v1",
                "stage": "final",
                "source_fingerprint": {
                    "algorithm": "sha256",
                    "files": [{"file": svg.name, "sha256": sha or delivery.digest(svg)}],
                },
                "categories": {"blocking": {"count": blocking_count}},
            }), encoding="utf-8")

        write_report(1)
        self.assertFalse(reconstruction.handoff_ready(self.root))
        write_report(0, sha="stale-hash")
        self.assertFalse(reconstruction.handoff_ready(self.root))
        # Even with blocking == 0 and matching hash, missing required OCR text blocks handoff.
        write_report(0)
        self.assertFalse(reconstruction.handoff_ready(self.root))
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>STUDIO_FIXTURE_TEXT</text></svg>', encoding="utf-8")
        write_report(0)
        self.assertTrue(reconstruction.handoff_ready(self.root))

    def test_find_missing_text_handles_typography_and_split_boxes_strictly(self):
        editable = [
            "大模型 Agent 技术路线",
            "2022—2023 工具调用",
            "资料：ReAct论文（2022）；OpenAI Function Calling（2023）",
            "01",
            "任务规划",
            "03",
            "多智能体",
            "规划 · 记忆 · 协作",
            "主Agent / 编排器",
            "总收入 570 亿元",
        ]
        ocr_lines = [
            "大模型Agent技术路线",
            "2022-2023",
            "2022-2023 工具调用",
            "资料：ReAct论文(2022)；OpenAI Function Calling(2023)",
            "01任务规划",
            "03|多智能体",
            "规划·记忆·协作主Agent/编排器",
        ]
        self.assertEqual(reconstruction.find_missing_text(ocr_lines, editable), [])
        # Genuine missing words and wrong numeric boundaries are still rejected.
        missing = reconstruction.find_missing_text(["安全控制", "总收入 57 亿元"], editable)
        self.assertEqual(missing, ["安全控制", "总收入 57 亿元"])
