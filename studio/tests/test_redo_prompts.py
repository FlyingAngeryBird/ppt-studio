"""Single-slide redo prompts for generated and native presentations."""

from pathlib import Path
import json
import unittest

from _p0_harness import STUDIO
import engine
from engine_core.prompts import compose_task
from engine_core.workspace import Workspace


class RedoPromptTest(unittest.TestCase):
    project = "页面复盘 A"
    slide = "02_趋势 图.svg"
    native_slide = "slide_002.svg"
    instruction = "调整标题对齐"

    def compose(self, *, native, visual_review):
        work = STUDIO / "prompt-fixture"
        redo = {"action": "redo", "slide": self.slide, "instruction": self.instruction, "native": native}
        job = {
            "id": "job_redo",
            "mode": "edit" if native else "doc",
            "profile": "quick",
            "workspace": self.project,
            "prompt": self.instruction,
            "postprocess": redo,
            "options": {"visualReview": visual_review},
        }
        layout = Workspace(job, work, work / "skills/ppt-master", work / "tmp", "",
                           work / "projects" / self.project, [])
        native_workspace = work / "native-redo" if native else None
        native_page = native_workspace / "authoring-svg-flat" / self.native_slide if native else None
        task = compose_task(engine, job, layout, 0, redo,
                            native_workspace=native_workspace, native_page=native_page)
        self.assertIn(f"修改意见：{self.instruction}", task)
        return task

    def test_generated_redo_targets_the_requested_slide(self):
        task = self.compose(native=False, visual_review=False)
        self.assertIn(f"只能修改 projects/{self.project}/svg_output/{self.slide}", task)
        self.assertNotIn("studio_render_review", task)

    def test_native_redo_targets_the_roundtrip_page(self):
        task = self.compose(native=True, visual_review=False)
        self.assertIn(f"只能修改 native-redo/authoring-svg-flat/{self.native_slide}", task)
        self.assertIn("保留未改对象的 data-pptx 属性", task)
        self.assertNotIn("studio_render_review", task)

    def test_generated_redo_visual_review_targets_the_same_slide(self):
        task = self.compose(native=False, visual_review=True)
        pages = json.dumps({"pages": [self.slide]}, ensure_ascii=False, separators=(",", ":"))
        self.assertIn(f"studio_render_review({pages})", task)
        self.assertIn('read_image({"file_path":"<该项的 image 原值>"})', task)
        self.assertIn(f"studio_register_review({pages})", task)

    def test_native_redo_visual_review_targets_the_render_mirror(self):
        task = self.compose(native=True, visual_review=True)
        self.assertIn(f"cp native-redo/authoring-svg-flat/{self.native_slide} native-redo/svg_output/{self.native_slide}", task)
        pages = json.dumps({"pages": [self.native_slide]}, separators=(",", ":"))
        self.assertIn(f"studio_render_review({pages})", task)
        self.assertIn(f"studio_register_review({pages})", task)
