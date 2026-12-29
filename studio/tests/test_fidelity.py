"""Notes use current SVG content and reviewed receipts require a real render."""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree as ET

from PIL import Image

import config
from engine_core import fidelity, icon_assets, page_content, workspace
from services.production import AuthoringIssue


def slide(label="Retain 12%", *, color="#15564c"):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180">'
            f'<rect x="0" y="0" width="320" height="180" fill="{color}"/>'
            f'<text data-role="title" x="12" y="48" font-size="26" fill="white">{label}</text>'
            '</svg>').encode()


class FidelityTest(unittest.TestCase):
    def test_revision_rechecks_packed_icons_and_linked_assets_without_reencoding(self):
        icons = self.work / "skills/ppt-master/templates/icons"
        icons.mkdir(parents=True)
        packed = icons / "tabler-filled.zip"

        def replace_icon(color):
            with ZipFile(packed, "w") as archive:
                archive.writestr("home.svg", slide(color))

        replace_icon("first")
        asset = self.project / "images/detail.png"
        asset.parent.mkdir()
        Image.new("RGB", (20, 15), "blue").save(asset)
        self.one.write_bytes(slide().replace(b"</svg>",
            b'<use data-icon="tabler-filled/home"/><use data-icon="tabler-filled/home"/>'
            b'<image href="../images/detail.png" width="40" height="30"/></svg>'))
        with patch.object(fidelity, "_icon_archive", wraps=fidelity._icon_archive) as reader:
            service = self.service()
            revision, svg = service._render_page(self.one.name)
            self.assertIn(b"data:image/png", svg)
            render = service._write_review_image(self.one.name, revision, b"preview", None)
            with patch.object(fidelity, "_data_uri", side_effect=AssertionError("redundant encoding")):
                self.assertTrue(service._current(self.one.name, render))
                self.assertEqual(reader.call_count, 1)
                replace_icon("other")
                self.assertFalse(service._current(self.one.name, render))
                replace_icon("first")
                self.assertTrue(service._current(self.one.name, render))
                Image.new("RGB", (20, 15), "red").save(asset)
                self.assertFalse(service._current(self.one.name, render))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.job_dir = Path(temporary.name)
        self.work = self.job_dir / "run"
        self.project = self.work / "projects/deck"
        self.slides = self.project / "svg_output"
        self.slides.mkdir(parents=True)
        self.temp = self.work / "tmp"
        self.temp.mkdir()
        self.one = self.slides / "01_title.svg"
        self.one.write_bytes(slide())
        self.layout = SimpleNamespace(path=self.work, temporary=self.temp, project=self.project)
        self.runtime = SimpleNamespace(HERE=config.HERE, PM_ROOT=config.PM_ROOT)
        self.job = {"mode": "dialog", "profile": "quick",
                    "options": {"visualReview": True, "speakerNotes": True, "animations": "none",
                                "narrationAudio": False}}

    def service(self, job=None, image_inputs=None):
        return fidelity.for_job(self.runtime, self.layout, job or self.job, image_inputs=image_inputs)

    def test_parallel_screen_capture_is_private_and_requires_read_before_registration(self):
        service = self.service()
        with patch.dict(os.environ, {"PPT_STUDIO_PARALLEL_PREVIEW": "1"}), \
                patch.object(fidelity, "_render", return_value=[b"current"]) as renderer:
            with service.preparing(threading.Event()) as job:
                job.result(timeout=3)
                self.assertFalse((self.project / ".preview").exists())
                self.assertFalse(service.renders)
                self.assertFalse(service.approved)
                result = service.render(prepared=job)
                self.assertEqual(renderer.call_count, 1)
        self.assertEqual(service.metrics()["renderedPages"], 1)
        self.assertEqual(service.pending(), [1])
        self.read_image(service, result[0]["image"])
        self.assertEqual(service._dispatch({"action": "register"})["registered"], [self.one.name])

    def test_failed_check_discards_private_batch_and_cancels_waiting_renderer(self):
        service = self.service()
        entered, stopped = threading.Event(), threading.Event()

        def render(*args, **kwargs):
            entered.set()
            for _ in range(150):
                if kwargs["stopped"]():
                    stopped.set()
                    raise InterruptedError()
                stopped.wait(.01)
            raise AssertionError("Failed check did not cancel preview.")

        with patch.dict(os.environ, {"PPT_STUDIO_PARALLEL_PREVIEW": "1"}), patch.object(fidelity, "_render", render):
            with self.assertRaisesRegex(ValueError, "blocked"):
                with service.preparing(threading.Event()):
                    self.assertTrue(entered.wait(2))
                    raise ValueError("blocked")
        self.assertTrue(stopped.is_set())
        self.assertFalse((self.project / ".preview").exists())
        self.assertFalse(service.renders)
        self.assertFalse(list(self.job_dir.glob(".review-render-*")))

    def test_staging_invalidates_changed_input_while_keeping_other_previews(self):
        for change in ("image", "slide"):
            service = self.service()
            second = self.slides / "02_result.svg"
            second.write_bytes(slide("Second"))
            asset = self.project / "images/detail.png"
            asset.parent.mkdir(exist_ok=True)
            Image.new("RGB", (8, 8), "red").save(asset)
            self.one.write_bytes(slide().replace(b"</svg>", b'<image href="../images/detail.png"/></svg>'))
            with self.subTest(change=change), patch.dict(os.environ, {"PPT_STUDIO_PARALLEL_PREVIEW": "1"}), \
                    patch.object(fidelity, "_render", side_effect=[[b"old", b"stable"], [b"fresh"]]) as renderer:
                with service.preparing(threading.Event()) as job:
                    job.result(timeout=3)
                    if change == "image":
                        Image.new("RGB", (8, 8), "blue").save(asset)
                    else:
                        self.one.write_bytes(slide("Updated"))
                    result = service.render(prepared=job)
                self.assertEqual([len(call.args[2]) for call in renderer.call_args_list], [2, 1])
                self.assertEqual([p["page"] for p in result], [self.one.name, second.name])
                self.assertEqual([(self.work / p["image"]).read_bytes() for p in result], [b"fresh", b"stable"])
                self.assertFalse(service.approved)

    def test_disabled_cancelled_and_failed_preparation_remain_isolated(self):
        service = self.service()
        cancel = threading.Event()
        with patch.dict(os.environ, {"PPT_STUDIO_PARALLEL_PREVIEW": "0"}), service.preparing(cancel) as batch:
            self.assertIsNone(batch)
        with patch.dict(os.environ, {"PPT_STUDIO_PARALLEL_PREVIEW": "1"}), \
                patch.object(fidelity, "_render", side_effect=[ValueError("staged"), [b"serial"]]):
            with service.preparing(cancel) as job:
                result = service.render(prepared=job)
            self.assertEqual((self.work / result[0]["image"]).read_bytes(), b"serial")
        cancel.set()
        with self.service().preparing(cancel) as batch:
            self.assertIsNone(batch)
        with patch.object(fidelity, "RENDER_SLOTS", threading.BoundedSemaphore(0)):
            with self.assertRaises(InterruptedError), fidelity._render_slot(cancel.is_set):
                self.fail("cancelled capture started")

    def read_image(self, session, image, *, completed=True):
        session.observe({"type": "tool_call", "callId": "read", "tool": "read_image", "input": {"file_path": image}})
        session.observe({"type": "tool_result", "callId": "read", "status": "completed" if completed else "error"})

    def test_mailbox_can_arrive_between_reads_and_rechecks_earlier_pages(self):
        second = self.slides / "02_result.svg"
        second.write_bytes(slide("Result"))
        for tamper in (False, True):
            session = self.service()
            with self.subTest(tamper=tamper), session.running(), ThreadPoolExecutor(1) as pool:
                for page in (self.one, second):
                    revision, _ = session._render_page(page.name)
                    session.renders[page.name] = session._write_review_image(page.name, revision, b"preview", None)
                self.read_image(session, str(session.renders[self.one.name].inspect))
                self.assertFalse(session.pending_reads)
                waiting = threading.Event()
                wait = session.read_changed.wait

                def signal_wait(timeout):
                    waiting.set()
                    return wait(timeout)

                with patch.object(session.read_changed, "wait", signal_wait):
                    receipt = pool.submit(session._dispatch, {"action": "register"})
                    self.assertTrue(waiting.wait(timeout=2))
                    if tamper:
                        self.one.write_bytes(slide("Changed"))
                    self.read_image(session, str(session.renders[second.name].inspect))
                    if tamper:
                        with self.assertRaisesRegex(ValueError, "01_title"):
                            receipt.result(timeout=2)
                        self.assertFalse(session.approved)
                    else:
                        self.assertEqual(receipt.result(timeout=2)["registered"], [self.one.name, second.name])

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
    def test_partial_render_preserves_good_pages_and_can_retry_failed_page(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
        bad = self.slides / "02_blank.svg"
        bad.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 320 180"/>')
        third = self.slides / "03_result.svg"
        third.write_bytes(slide("Result 45"))
        session = self.service()
        with self.assertRaisesRegex(ValueError, "全空白"):
            session.render()
        with self.assertLogs(level="WARNING"), patch.dict(os.environ, {"PPT_STUDIO_RENDER_CONCURRENCY": "1"}):
            renders = session.render(allow_partial=True)
        self.assertEqual([row["page"] for row in renders], [self.one.name, third.name])
        for row in renders:
            self.read_image(session, row["image"])
        self.assertEqual(session.register([self.one.name, third.name])["registered"], [self.one.name, third.name])
        self.assertEqual(session.pending(), [2])
        bad.write_bytes(slide("Recovered"))
        renders = session.render()
        self.read_image(session, renders[1]["image"])
        session.register([bad.name])
        self.assertEqual(session.pending(), [])
        self.assertEqual(session.metrics()["renderedPages"], 3)
        self.assertEqual(session.metrics()["reusedRenders"], 2)

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
    def test_format_renderer_reports_undecodable_slide_by_number(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
        names = ["valid.svg", "broken.svg"]
        (self.temp / names[0]).write_bytes(slide())
        (self.temp / names[1]).write_bytes(b"<svg broken")
        spec = self.temp / "format.json"
        output = self.temp / "deck.pdf"
        spec.write_text(json.dumps({"width": 320, "height": 180, "kind": "pdf", "slides": names,
                                    "output": str(output)}))
        result = subprocess.run([sys.executable, str(config.HERE / "engine_core/render_export.py"), str(spec)],
                                capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("第 2 页的 SVG 无法渲染", result.stderr)
        self.assertFalse(output.exists())

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
    def test_packed_icon_renders_and_project_local_icon_is_preferred(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
        source = config.PM_ROOT / "skills/ppt-master"
        skill = self.work / "skills/ppt-master"
        workspace.stage_skill(source, skill)
        library = skill / "templates/icons"
        library.mkdir(parents=True)
        icon_assets.stage(source / "templates/icons", library, "tabler-filled")
        name = "tabler-filled/home"
        published = source / "templates/icons" / f"{name}.svg"
        project_relative = self.project.relative_to(self.work)
        self.assertEqual(fidelity._icon_asset(self.work, project_relative, name), published.read_bytes())
        self.one.write_bytes(slide().replace(b"</svg>",
            b'<use data-icon="tabler-filled/home" x="200" y="40" width="48" height="48" fill="#ffffff"/></svg>'))
        session = self.service()
        results = session.render()
        screenshot = results[0]["image"]
        self.read_image(session, screenshot)
        self.assertEqual(session.register(), {"registered": [self.one.name]})
        with Image.open(self.work / screenshot) as before:
            original_pixels = before.tobytes()
        local = self.project / "icons" / f"{name}.svg"
        local.parent.mkdir(parents=True)
        local.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
                          b'<rect x="1" y="1" width="22" height="22" fill="currentColor"/></svg>')
        self.assertEqual(fidelity._icon_asset(self.work, project_relative, name), local.read_bytes())
        self.assertEqual(session.pending([self.one]), [1])
        session.render()
        with Image.open(self.work / screenshot) as after:
            self.assertNotEqual(after.tobytes(), original_pixels)

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "Playwright is optional")
    def test_real_chromium_receipts_reject_missing_tampered_stale_and_unread(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")

        second = self.slides / "02_result.svg"
        second.write_bytes(slide("Result 45", color="#134d91"))
        session = self.service()
        with self.assertRaisesRegex(ValueError, "查看"):
            session.register()
        results = session.render()
        self.assertEqual(session.render(), results)
        paths = [item["image"] for item in results]
        for path in paths:
            with Image.open(self.work / path) as image:
                self.assertEqual(image.size, (320, 180))
        self.read_image(session, paths[0])
        self.read_image(session, paths[1], completed=False)
        with self.assertRaisesRegex(ValueError, "02_result"):
            session.register()
        self.assertFalse((self.project / ".review").exists())
        self.read_image(session, paths[1])
        self.assertEqual(session.register(), {"registered": [self.one.name, second.name]})
        self.assertEqual(session.pending([self.one, second]), [])
        (self.work / paths[1]).write_bytes((self.work / paths[0]).read_bytes())
        self.assertEqual(session.pending([self.one, second]), [2])
        second.write_bytes(slide("Result 57", color="#4b387d"))
        with self.assertRaisesRegex(ValueError, "02_result"):
            session.register([second.name])
        session.render([second.name])
        with self.assertRaisesRegex(ValueError, "02_result"):
            session.register([second.name])
        self.read_image(session, paths[1])
        session.register([second.name])
        self.assertEqual(session.pending([self.one, second]), [])
        self.assertEqual(session.metrics()["renderedPages"], 3)
        self.assertEqual(session.metrics()["reusedRenders"], 2)

    def test_notes_read_current_content_and_invalidate_after_effective_edit(self):
        session = self.service()
        source = self.project / "notes/total.md"
        source.parent.mkdir()
        source.write_text("# 01_title\nRetain 12%\n", encoding="utf-8")
        with session.running():
            token = "3" * 32
            (self.temp / "studio-fidelity/request.json").write_text(json.dumps({"token": token, "action": "content"}))
            import time
            response = self.temp / "studio-fidelity/response.json"
            deadline = time.monotonic() + 3
            while not response.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            result = json.loads(response.read_text())["value"]
        content = json.loads(Path(result["path"]).read_text())
        self.assertEqual(content["pages"][0]["titles"], ["Retain 12%"])
        session.confirm_notes(result["revision"])
        session.validate_notes()
        source.write_text("# 01_title\nRetain 13%\n")
        with self.assertRaises(AuthoringIssue):
            session.validate_notes()
        self.one.write_bytes(slide("Retain 13%"))
        with self.assertRaises(ValueError):
            session.confirm_notes(result["revision"])
        session.confirm_notes(session.content()["revision"])
        session.validate_notes()

    def test_unmanaged_and_native_notes_require_evidence_only_for_new_authorship(self):
        direct = self.service({"mode": "beautify", "profile": "quick"})
        self.assertTrue(direct.notes)
        direct.validate_notes()
        notes = self.project / "notes"
        notes.mkdir()
        total = notes / "total.md"
        total.write_text("# 01_title\nRetain 12%\n")
        with self.assertRaises(AuthoringIssue):
            direct.validate_notes()
        split = notes / "01_title.md"
        split.write_text("Retain 12%\n")
        direct.confirm_notes(direct.content()["revision"])
        direct.validate_notes()
        split.write_text("Retain 13%\n")
        with self.assertRaises(AuthoringIssue):
            direct.validate_notes()

        total.unlink()
        split.unlink()
        authoring = self.project / "authoring-svg-flat"
        authoring.mkdir()
        native_page = authoring / "slide_01.svg"
        native_page.write_bytes(slide())
        note = notes / "slide_01.md"
        note.write_text("Original notes\n")
        edit = self.service({"mode": "edit"})
        native_page.write_bytes(slide(color="#164a91").replace(b'y="48"', b'y="65"'))
        edit.validate_notes()
        edit.confirm_notes(edit.content()["revision"])
        native_page.write_bytes(slide("Amended page"))
        with self.assertRaises(AuthoringIssue):
            edit.validate_notes()
        note.write_text("Amended notes\n")
        with self.assertRaises(AuthoringIssue):
            edit.validate_notes()
        result = edit.content()
        self.assertEqual(json.loads(Path(result["path"]).read_text())["pages"][0]["page"], "slide_01.svg")
        edit.confirm_notes(result["revision"])
        edit.validate_notes()

    def test_revised_deck_retains_notes_only_when_covering_the_same_data_and_order(self):
        notes = self.project / "notes"
        notes.mkdir()
        (notes / "01_title.md").write_text("The observed value is 12 percent.")
        cover = self.slides / "00_cover.svg"
        cover.write_bytes(slide("Cover"))
        self.one.write_bytes(slide().replace(b"</svg>", b"""
            <g id="trend" data-pptx-replace-with="chart" data-pptx-native-authority="json">
              <metadata type="application/json">{"name":"trend","type":"column","x":4,"y":65,"width":70,"height":65,
                 "categories":["May"],"series":[{"name":"Observed","values":[12]}]}</metadata>
              <rect width="15" height="26"/>
            </g></svg>"""))
        session = self.service({"mode": "dialog", "profile": "standard", "agentPhase": "produce",
                                "delivery": {"pptx": "previous.pptx"}})
        session.validate_notes()
        session.confirm_notes(session.content()["revision"])
        self.one.write_bytes(self.one.read_bytes().replace(b'height="26"', b'height="29"'))
        session.validate_notes()
        self.one.write_bytes(self.one.read_bytes().replace(b'"values":[12]', b'"values":[18]'))
        with self.assertRaises(AuthoringIssue):
            session.validate_notes()
        session.confirm_notes(session.content()["revision"])
        session.validate_notes()
        cover.rename(self.slides / "02_cover.svg")
        with self.assertRaises(AuthoringIssue):
            session.validate_notes()

    def test_swapping_values_between_metric_labels_requires_new_notes_confirmation(self):
        notes = self.project / "notes"
        notes.mkdir()
        (notes / "01_title.md").write_text("覆盖 30，返工 3。", encoding="utf-8")
        raw = (f'<svg xmlns="{page_content.SVG[1:-1]}" viewBox="0 0 320 180">'
               '<g id="coverage"><text x="8" y="30">覆盖</text><text x="8" y="70">30</text></g>'
               '<g id="rework"><text x="180" y="30">返工</text><text x="180" y="70">3</text></g></svg>')
        self.one.write_text(raw, encoding="utf-8")
        session = self.service({"mode": "doc", "profile": "standard", "agentPhase": "produce",
                                "delivery": {"pptx": "prior.pptx"}})
        session.validate_notes()
        moved = raw.replace('y="70"', 'y="80"').replace('x="180"', 'x="165"')
        self.one.write_text(moved, encoding="utf-8")
        session.validate_notes()
        swapped = moved.replace(">30</text>", ">swap</text>").replace(">3</text>", ">30</text>").replace(">swap</text>", ">3</text>")
        self.one.write_text(swapped, encoding="utf-8")
        with self.assertRaises(AuthoringIssue):
            session.validate_notes()

    def test_bad_asset_path_and_symlink_are_rejected(self):
        outside = self.job_dir / "external.svg"
        outside.write_bytes(slide())
        self.one.unlink()
        self.one.symlink_to(outside)
        session = self.service()
        with self.assertRaises(OSError):
            session.render()
        self.one.unlink()
        self.one.write_bytes(slide().replace(b"</svg>", b'<image href="../images/../../external.png"/></svg>'))
        with self.assertRaises(ValueError):
            session.render()

    def test_image_repair_rechecks_entire_comparison_and_protects_original(self):
        relative = "sources/01_original.png"
        original = self.project / relative
        original.parent.mkdir(parents=True)
        Image.new("RGB", (320, 180), "navy").save(original)
        analysis = self.project / "analysis"
        analysis.mkdir()
        (analysis / "reconstruction_inventory.json").write_text(json.dumps({
            "pages": [{"page": 1, "source": relative, "source_bbox": [0, 0, 320, 180]}]}))
        session = self.service({"mode": "image"}, {relative: fidelity._sha(original.read_bytes())})
        buffer = io.BytesIO()
        Image.new("RGB", (320, 180), "white").save(buffer, "PNG")
        with patch.object(fidelity, "_render", return_value=[buffer.getvalue()]):
            image = session.render()[0]["image"]
            with Image.open(self.work / image) as merged:
                self.assertEqual(merged.getpixel((5, 5)), (0, 0, 128))
                self.assertEqual(merged.getpixel((340, 5)), (255, 255, 255))
            self.read_image(session, image.replace(".comparison.png", ".png"))
            with self.assertRaises(ValueError):
                session.register()
            self.read_image(session, image)
            session.register()
            self.one.write_bytes(slide("Changed text"))
            with self.assertRaises(ValueError):
                session.register()
            session.render()
            with self.assertRaises(ValueError):
                session.register()
            self.read_image(session, image)
            session.register()
            self.one.write_bytes(slide("A second correction"))
            Image.new("RGB", (320, 180), "black").save(original)
            with self.assertRaisesRegex(ValueError, "原图已变更"):
                session.render()


class NativePageContentTest(unittest.TestCase):
    def test_chart_without_value_labels_and_json_first_table(self):
        svg = ET.fromstring(f'''<svg xmlns="{page_content.SVG[1:-1]}" viewBox="0 0 320 180">
          <text id="page-title" x="5" y="25" font-size="24">A<tspan>nnual</tspan> figures</text>
          <defs><text>Ignore definition</text></defs>
          <g style="display:none"><text>Ignore hidden number 999</text></g>
          <g id="annual-chart" data-pptx-replace-with="chart">
            <metadata type="application/json">{{"name":"annual-chart","type":"column",
              "categories":["2024","2025"],"series":[{{"name":"Units","values":[70,93]}}]}}</metadata>
            <rect x="30" y="70" width="30" height="70"/><rect x="90" y="47" width="30" height="93"/>
          </g>
          <g id="data-table" data-pptx-replace-with="table" data-pptx-native-authority="json">
            <metadata type="application/json">{{"schema":"ppt-master.semantic-table.v2","name":"data-table",
              "x":132,"y":47,"width":160,"height":95,"columns":["Year","Total"],
              "rows":[["2026",{{"paragraphs":[{{"text":"105"}},{{"runs":[{{"text":"units"}}]}}]}}]]}}</metadata>
            <text>Table preview</text>
          </g>
        </svg>''')
        chart = svg.find(f"{page_content.SVG}g[@id='annual-chart']")
        chart.set("data-pptx-fallback-sha256", page_content._native_fingerprint()(chart, document_root=svg))
        snapshot = page_content.parse_page("01.svg", ET.tostring(svg))
        self.assertEqual(snapshot["titles"], ["Annual figures"])
        self.assertEqual([row["text"] for row in snapshot["text"]], ["Annual figures", "Table preview"])
        self.assertEqual(snapshot["nativeData"][0]["data"]["series"][0]["values"], [70, 93])
        self.assertEqual(snapshot["nativeData"][1]["authority"], "json")
        self.assertEqual(snapshot["nativeData"][1]["data"]["rows"][0][1], {"paragraphs": ["105", "units"]})
        chart.findall(f"{page_content.SVG}rect")[1].set("height", "50")
        stale = page_content.parse_page("01.svg", ET.tostring(svg))
        self.assertNotEqual(snapshot["svg"], stale["svg"])
        self.assertEqual([item["id"] for item in stale["nativeData"]], ["data-table"])
