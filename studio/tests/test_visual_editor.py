"""Unit and HTTP integration tests for the Phase 1 visual slide editor."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _p0_harness import P0Harness
from services import delivery, postprocess, visual_editor

# Minimal valid 1x1 PNG bytes
TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

SAMPLE_SLIDE = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
  <defs>
    <clipPath id="img_clip">
      <rect x="700" y="120" width="420" height="280" rx="12"/>
    </clipPath>
  </defs>
  <rect id="bg" x="0" y="0" width="1280" height="720" fill="#FFFFFF" data-pptx-role="background"/>
  <g id="card_a">
    <rect x="80" y="120" width="480" height="220" rx="12" fill="#f4f2f8" stroke="#d0c8e8" stroke-width="2"/>
    <text x="110" y="175" font-size="28" fill="#14131a" font-family="PingFang SC" style="font-size: 28px; fill: #14131a">Original Title</text>
  </g>
  <image x="700" y="120" width="420" height="280" href="../images/old.png" clip-path="url(#img_clip)" preserveAspectRatio="xMidYMid slice"/>
  <g id="chart_box" data-pptx-chart="bar">
    <rect x="80" y="400" width="480" height="220" fill="#eef2ff"/>
    <rect x="120" y="460" width="40" height="120" fill="#6b4ef5"/>
  </g>
</svg>'''


class VisualEditorUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.jobs = self.root / "jobs"
        self.project = self.root / "project"
        (self.project / "svg_output").mkdir(parents=True)
        (self.project / "images").mkdir(parents=True)
        (self.project / "notes").mkdir(parents=True)
        (self.project / "audio").mkdir(parents=True)
        (self.project / "svg_final").mkdir(parents=True)
        (self.project / "svg_final" / "stale.svg").write_text("<svg/>", encoding="utf-8")
        (self.project / "svg_output" / "slide_01_intro.svg").write_bytes(SAMPLE_SLIDE)
        (self.project / "svg_output" / "slide_02_summary.svg").write_bytes(
            SAMPLE_SLIDE.replace(b"Original Title", b"Summary Slide")
        )
        (self.project / "notes" / "slide_01_intro.md").write_text("第一页讲稿", encoding="utf-8")
        (self.project / "notes" / "slide_02_summary.md").write_text("第二页讲稿", encoding="utf-8")
        (self.project / "notes" / "total.md").write_text("## Slide 1\n\n第一页讲稿\n", encoding="utf-8")
        (self.project / "audio" / "slide_01_intro.mp3").write_bytes(b"mp3-1")
        (self.project / "audio" / "slide_02_summary.mp3").write_bytes(b"mp3-2")
        (self.project / "animations.json").write_text(
            json.dumps({"slides": {"slide_01_intro": {"transition": {"effect": "fade"}}, "slide_02_summary": {"transition": {"effect": "push"}}}}),
            encoding="utf-8",
        )
        self.pm_scripts = Path(__file__).resolve().parents[2] / "ppt-master/skills/ppt-master/scripts"

    def test_edit_ops_text_wrap_style_move_resize_image_layer_duplicate_delete(self):
        staged = visual_editor.save_staged_image(self.jobs, "demo", "photo.png", TINY_PNG)
        self.assertTrue(staged["assetToken"].startswith("img_"))

        # Discover deterministic edit ids on slide 1
        tree0 = postprocess.svg_tree(SAMPLE_SLIDE)
        idx = visual_editor.assign_edit_ids(tree0)
        card_g_id = next(k for k, v in idx.items() if v.get("id") == "card_a")
        card_rect_id = next(k for k, v in idx.items() if visual_editor._local(v) == "rect" and v.get("x") == "80" and v.get("y") == "120")
        title_id = next(k for k, v in idx.items() if visual_editor._local(v) == "text")
        image_id = next(k for k, v in idx.items() if visual_editor._local(v) == "image")
        chart_id = next(k for k, v in idx.items() if v.get("id") == "chart_box")

        page_plan = [
            {"op": "keep", "source": "slide_02_summary.svg", "clientId": "p_first"},
            {"op": "keep", "source": "slide_01_intro.svg", "clientId": "p_second"},
            {"op": "duplicate", "source": "slide_01_intro.svg", "clientId": "p_copy"},
        ]
        slide_ops = {
            "p_second": [
                {
                    "type": "set_text",
                    "target": title_id,
                    "text": "这是一段比较长的中文测试标题用于验证自动换行功能是否正常工作",
                    "wrap": True,
                    "maxWidth": 260,
                    "lineHeight": 1.4,
                },
                {
                    "type": "set_style",
                    "target": title_id,
                    "attrs": {"fill": "#6B4EF5", "font-size": 24, "font-weight": "bold"},
                },
                {
                    "type": "set_style",
                    "target": card_rect_id,
                    "attrs": {"fill": "#ffffff", "rx": 20, "opacity": 0.9},
                },
                {"type": "move", "target": card_g_id, "dx": 30, "dy": -15},
                {"type": "move", "target": image_id, "dx": 20, "dy": 10},
                {"type": "resize", "target": image_id, "x": 720, "y": 130, "width": 400, "height": 260},
                {"type": "replace_image", "target": image_id, "assetToken": staged["assetToken"], "fit": "meet"},
                {"type": "duplicate", "target": card_rect_id, "newId": "_dup_card", "dx": 16, "dy": 16},
                {"type": "reorder_layer", "target": card_g_id, "action": "back"},
                {"type": "move", "target": chart_id, "dx": 40, "dy": 0},
                {"type": "delete", "target": "_dup_card"},
            ]
        }

        written = visual_editor.apply_visual_edit_standard(
            self.project, page_plan, slide_ops,
            jobs_dir=self.jobs, pid="demo", scripts_dir=self.pm_scripts,
        )
        self.assertEqual(len(written), 3)
        self.assertFalse((self.project / "svg_final").exists())

        # Verify page reordering & notes/audio/animations sync
        self.assertEqual((self.project / "notes" / f"{written[0].stem}.md").read_text(encoding="utf-8"), "第二页讲稿")
        self.assertEqual((self.project / "notes" / f"{written[1].stem}.md").read_text(encoding="utf-8"), "第一页讲稿")
        self.assertEqual((self.project / "notes" / f"{written[2].stem}.md").read_text(encoding="utf-8"), "第一页讲稿")
        self.assertEqual((self.project / "audio" / f"{written[0].stem}.mp3").read_bytes(), b"mp3-2")
        self.assertEqual((self.project / "audio" / f"{written[2].stem}.mp3").read_bytes(), b"mp3-1")
        anims = json.loads((self.project / "animations.json").read_text(encoding="utf-8"))
        self.assertIn(written[0].stem, anims["slides"])
        self.assertEqual(anims["slides"][written[0].stem]["transition"]["effect"], "push")

        # Verify edited slide 2 contents & clean markers
        edited_bytes = written[1].read_bytes()
        self.assertNotIn(b"data-edit-id", edited_bytes)
        self.assertNotIn(b"data-studio-", edited_bytes)
        tree = postprocess.svg_tree(edited_bytes)

        text_el = tree.find(f".//{visual_editor.SVG}text")
        tspans = list(text_el.findall(visual_editor.SVG + "tspan"))
        self.assertGreaterEqual(len(tspans), 2)
        self.assertEqual(text_el.get("fill"), "#6B4EF5")
        self.assertEqual(text_el.get("font-size"), "24")
        self.assertIsNone(text_el.get("style"))

        img_el = tree.find(f".//{visual_editor.SVG}image")
        self.assertTrue(img_el.get("href", "").startswith("../images/edited_"))
        self.assertEqual(img_el.get("preserveAspectRatio"), "xMidYMid meet")
        self.assertEqual(img_el.get("x"), "720")
        self.assertEqual(img_el.get("width"), "400")
        # Exclusive clipPath rect must have synced with image move + resize
        clip_rect = tree.find(f".//{visual_editor.SVG}clipPath/{visual_editor.SVG}rect")
        self.assertEqual((clip_rect.get("x"), clip_rect.get("y"), clip_rect.get("width"), clip_rect.get("height")),
                         ("720", "130", "400", "260"))
        # Image file exists on disk
        img_name = img_el.get("href").removeprefix("../images/")
        self.assertTrue((self.project / "images" / img_name).is_file())

        # Layer 'back' stays after background rect
        top_visual = [el for el in tree if visual_editor._local(el) not in visual_editor.NON_VISUAL_TAGS]
        self.assertEqual(top_visual[0].get("data-pptx-role"), "background")
        self.assertEqual(top_visual[1].get("id"), "card_a")
        self.assertEqual(top_visual[1].get("transform"), "translate(30 -15)")

        # Protected chart group moved intact
        chart_el = tree.find(f".//*[@id='chart_box']")
        self.assertEqual(chart_el.get("transform"), "translate(40 0)")

    def test_protected_chart_child_modification_and_duplicate_are_blocked(self):
        tree = postprocess.svg_tree(SAMPLE_SLIDE)
        idx = visual_editor.assign_edit_ids(tree)
        chart_id = next(k for k, v in idx.items() if v.get("id") == "chart_box")
        chart_child_id = next(
            k for k, v in idx.items()
            if visual_editor._local(v) == "rect" and v.get("fill") == "#6b4ef5"
        )
        with self.assertRaisesRegex(ValueError, "原生图表/表格内部子元素已保护"):
            visual_editor._apply_slide_ops(
                postprocess.svg_tree(SAMPLE_SLIDE),
                [{"type": "delete", "target": chart_child_id}],
                jobs_dir=self.jobs, pid="demo", project_dir=self.project, scripts_dir=None,
            )
        with self.assertRaisesRegex(ValueError, "暂不支持直接复制"):
            visual_editor._apply_slide_ops(
                postprocess.svg_tree(SAMPLE_SLIDE),
                [{"type": "duplicate", "target": chart_id, "newId": "_dup_chart"}],
                jobs_dir=self.jobs, pid="demo", project_dir=self.project, scripts_dir=None,
            )

    def test_image_upload_rejects_spoofed_bytes_and_bad_tokens(self):
        with self.assertRaisesRegex(ValueError, "仅支持 PNG"):
            visual_editor.save_staged_image(self.jobs, "demo", "fake.png", b"not-a-real-png-at-all")
        with self.assertRaisesRegex(ValueError, "图片标识无效"):
            visual_editor.resolve_staged_image(self.jobs, "demo", "../escape")

    def test_edited_svgs_pass_real_svg_quality_checker_and_pptx_export(self):
        import subprocess
        import zipfile

        python_exe = Path(sys.executable)
        checker = self.pm_scripts / "svg_quality_checker.py"
        exporter = self.pm_scripts / "svg_to_pptx.py"
        if not (checker.is_file() and exporter.is_file()):
            self.skipTest("PPT Master scripts unavailable")

        # Put a real image for the untouched slide too
        (self.project / "images" / "old.png").write_bytes(TINY_PNG)
        staged = visual_editor.save_staged_image(self.jobs, "demo", "new.png", TINY_PNG)
        idx = visual_editor.assign_edit_ids(postprocess.svg_tree(SAMPLE_SLIDE))
        card_g_id = next(k for k, v in idx.items() if v.get("id") == "card_a")
        title_id = next(k for k, v in idx.items() if visual_editor._local(v) == "text")
        image_id = next(k for k, v in idx.items() if visual_editor._local(v) == "image")

        page_plan = [
            {"op": "keep", "source": "slide_01_intro.svg", "clientId": "p1"},
            {"op": "duplicate", "source": "slide_02_summary.svg", "clientId": "p2"},
        ]
        slide_ops = {
            "p1": [
                {"type": "set_text", "target": title_id, "text": "实弹验收多行中文自动折行测试文案", "wrap": True, "maxWidth": 260},
                {"type": "set_style", "target": title_id, "attrs": {"fill": "#5a3ee0", "font-size": 26}},
                {"type": "move", "target": card_g_id, "dx": 20, "dy": 10},
                {"type": "resize", "target": image_id, "x": 700, "y": 140, "width": 400, "height": 260},
                {"type": "replace_image", "target": image_id, "assetToken": staged["assetToken"], "fit": "slice"},
            ]
        }
        visual_editor.apply_visual_edit_standard(
            self.project, page_plan, slide_ops,
            jobs_dir=self.jobs, pid="demo", scripts_dir=self.pm_scripts,
        )
        (self.project / "exports").mkdir(exist_ok=True)
        out_pptx = self.project / "exports" / "real_visual_edit.pptx"
        qc = subprocess.run(
            [str(python_exe), str(checker), str(self.project), "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"],
            capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(qc.returncode, 0, qc.stdout + qc.stderr)
        exp = subprocess.run(
            [str(python_exe), str(exporter), str(self.project), "--quick-generate", "--no-notes", "-o", str(out_pptx)],
            capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
        self.assertTrue(out_pptx.is_file())
        with zipfile.ZipFile(out_pptx) as archive:
            delivery._validate_pptx(archive, expected_pages=2, require_page_content=True)
            slide1_xml = archive.read("ppt/slides/slide1.xml").decode("utf-8")
            self.assertIn("实弹验收", slide1_xml)


class VisualEditorHttpTest(P0Harness):
    def test_editor_session_image_upload_and_visual_edit_postprocess(self):
        work_dir = self.create_deck("demo_work", "原始标题", pages=2)
        self.s._write_project_meta("demo_work", title="演示作品")
        status, work = self.req("/api/projects/demo_work")
        self.assertEqual(status, 200, work)

        # 1. Load multi-slide editor session
        status, session = self.req("/api/projects/demo_work/editor/session?pptx=" + quote(work["pptx"]))
        self.assertEqual(status, 200, session)
        self.assertEqual(len(session["slides"]), 2)
        self.assertFalse(session["native"])
        self.assertIn("data-edit-id=", session["slides"][0]["svg"])

        # Stale pptx rejected with 409
        status, _ = self.req("/api/projects/demo_work/editor/session?pptx=stale.pptx")
        self.assertEqual(status, 409)

        # 2. Upload & fetch staged replacement image
        status, uploaded = self.req("/api/projects/demo_work/editor/images?name=cover.png", "POST", TINY_PNG)
        self.assertEqual(status, 201, uploaded)
        status, blob = self.req(uploaded["url"])
        self.assertEqual(status, 200)
        self.assertEqual(blob, TINY_PNG)

        # Reject invalid image bytes
        status, err = self.req("/api/projects/demo_work/editor/images?name=bad.png", "POST", b"plain-text-not-image")
        self.assertEqual(status, 400, err)

        # 3. Submit visual_edit postprocess job (reordering pages + editing text on slide 0)
        s0, s1 = session["slides"][0], session["slides"][1]
        tree0 = postprocess.svg_tree(s0["svg"].encode("utf-8"))
        text_el = tree0.find(f".//{visual_editor.SVG}text")
        text_eid = text_el.get("data-edit-id")
        self.assertTrue(text_eid)

        payload = {
            "action": "visual_edit",
            "pptx": work["pptx"],
            "deckVersion": session["deckVersion"],
            "pagePlan": [
                {"op": "keep", "source": s1["name"], "clientId": "c0"},
                {"op": "keep", "source": s0["name"], "clientId": "c1"},
            ],
            "slideOps": {
                "c1": [
                    {"type": "set_text", "target": text_eid, "text": "在线精修新标题"},
                    {"type": "set_style", "target": text_eid, "attrs": {"fill": "#6b4ef5", "font-size": 42}},
                ]
            },
        }
        status, created = self.req("/api/projects/demo_work/postprocess", "POST", payload)
        self.assertEqual(status, 201, created)
        self.assertEqual(created["postprocessAction"], "visual_edit")

        # Wait for job completion through P0Harness fake engine (which records queued job)
        job = self.wait(created["id"])
        self.assertEqual(job["state"], "done", job)


class VisualEditorBrowserTest(unittest.TestCase):
    def test_fullscreen_editor_drag_resize_inline_text_undo_duplicate_and_save(self):
        import importlib.util
        from urllib.parse import urlsplit

        if importlib.util.find_spec("playwright") is None:
            self.skipTest("Playwright is optional")
        from playwright.sync_api import expect, sync_playwright

        web = Path(__file__).resolve().parents[1] / "web"
        static_types = {".css": "text/css", ".js": "text/javascript"}
        svg = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
          <rect id="bg" data-edit-id="_e0" x="0" y="0" width="1280" height="720" fill="#FFFFFF" data-pptx-role="background"/>
          <rect id="card" data-edit-id="_e1" x="120" y="180" width="320" height="160" rx="12" fill="#EFEAFF" stroke="#6B4EF5" stroke-width="2"/>
          <text id="headline" data-edit-id="_e2" x="150" y="96" font-size="34" fill="#14131A">原始标题</text>
        </svg>'''
        submitted = []

        def route_request(route):
            path = urlsplit(route.request.url).path
            if path in ("/", "/index.html"):
                route.fulfill(path=str(web / "index.html"), content_type="text/html")
            elif path.startswith("/static/"):
                file = web / path.removeprefix("/static/")
                ctype = static_types.get(file.suffix)
                if ctype and file.is_file():
                    route.fulfill(path=str(file), content_type=ctype)
                else:
                    route.fulfill(status=404)
            elif path.endswith("/editor/session"):
                route.fulfill(json={
                    "projectId": "demo",
                    "title": "测试演示",
                    "pptx": "fixture.pptx",
                    "mode": "dialog",
                    "native": False,
                    "deckVersion": "v_fixture",
                    "slides": [
                        {"index": 0, "clientId": "s0", "name": "slide_01.svg", "version": "a", "canvas": {"x": 0, "y": 0, "width": 1280, "height": 720}, "svg": svg, "notes": "备注一"},
                        {"index": 1, "clientId": "s1", "name": "slide_02.svg", "version": "b", "canvas": {"x": 0, "y": 0, "width": 1280, "height": 720}, "svg": svg.replace("原始标题", "第二页"), "notes": ""},
                    ],
                })
            elif path.endswith("/postprocess"):
                submitted.append(route.request.post_data_json)
                route.fulfill(status=409, json={"error": {"message": "测试拦截提交"}})
            else:
                route.fulfill(json={"items": [], "uploadExtensions": []})

        with sync_playwright() as playwright:
            if not Path(playwright.chromium.executable_path).is_file():
                self.skipTest("Chromium is optional")
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1366, "height": 860})
            page.route("http://studio.test/**", route_request)
            page.route("https://**", lambda route: route.abort())
            page.goto("http://studio.test/", wait_until="domcontentloaded")
            page.evaluate("""() => window.openProjectWork({
              title:'测试演示', id:'demo', slidePaths:['s1.svg', 's2.svg'], pptx:'fixture.pptx'
            })""")
            page.locator("#work-edit-visual").click()
            editor = page.locator("#slide-studio-editor")
            expect(editor).to_be_visible()
            expect(page.locator(".sse-slide-card")).to_have_count(2)

            # 1. Select card rect & verify 8 resize handles
            card = page.locator('#sse-svg-stage [data-edit-id="_e1"]')
            box = card.bounding_box()
            page.mouse.click(box["x"] + box["width"] - 20, box["y"] + box["height"] - 20)
            expect(page.locator(".sse-select-box")).to_be_visible()
            expect(page.locator(".sse-handle")).to_have_count(8)

            # 1b. Floating zoom HUD controls (+, preset 150%, fit reset)
            expect(page.locator("#sse-zoom-hud")).to_be_visible()
            before_w = page.locator("#sse-stage-wrap").bounding_box()["width"]
            page.locator("#sse-zoom-in").click()
            after_w = page.locator("#sse-stage-wrap").bounding_box()["width"]
            self.assertGreater(after_w, before_w)
            page.locator("#sse-zoom-pct").click()
            page.locator('#sse-zoom-menu [data-zoom-preset="1.5"]').click()
            expect(page.locator("#sse-zoom-value")).to_have_text("150%")
            page.locator("#sse-zoom-fit").click()
            expect(page.locator("#sse-zoom-fit")).to_have_class("sse-hud-fit is-active")

            # 1c. Edge-docked rail handle toggles collapse/expand cleanly
            rail_toggle = page.locator("#sse-rail-toggle")
            expect(rail_toggle).to_have_attribute("aria-expanded", "true")
            rail_toggle.click()
            expect(rail_toggle).to_have_attribute("aria-expanded", "false")
            expect(page.locator("#sse-rail")).to_have_class("sse-rail is-collapsed")
            rail_toggle.click()
            expect(rail_toggle).to_have_attribute("aria-expanded", "true")
            expect(page.locator("#sse-rail")).to_have_class("sse-rail")
            box = card.bounding_box()

            # 2. Drag card right & down
            page.mouse.move(box["x"] + box["width"] - 20, box["y"] + box["height"] - 20)
            page.mouse.down()
            page.mouse.move(box["x"] + box["width"] + 40, box["y"] + box["height"] + 20, steps=6)
            page.mouse.up()
            expect(page.locator("#sse-change-badge")).to_be_visible()

            # 3. Resize via SE handle
            se = page.locator(".sse-handle-se").bounding_box()
            page.mouse.move(se["x"] + se["width"] / 2, se["y"] + se["height"] / 2)
            page.mouse.down()
            page.mouse.move(se["x"] + 50, se["y"] + 30, steps=5)
            page.mouse.up()

            # 4. Double-click headline text for inline edit
            headline = page.locator('#sse-svg-stage [data-edit-id="_e2"]')
            hbox = headline.bounding_box()
            page.mouse.dblclick(hbox["x"] + hbox["width"] / 2, hbox["y"] + hbox["height"] / 2)
            ta = page.locator(".sse-inline-textarea")
            expect(ta).to_be_visible()
            ta.fill("在线精修新标题")
            ta.press("Control+Enter")
            expect(ta).to_have_count(0)
            expect(headline).to_have_text("在线精修新标题")

            # 5. Undo & Redo
            page.locator("#sse-undo").click()
            expect(page.locator('#sse-svg-stage [data-edit-id="_e2"]')).to_have_text("原始标题")
            page.locator("#sse-redo").click()
            expect(page.locator('#sse-svg-stage [data-edit-id="_e2"]')).to_have_text("在线精修新标题")

            # 5b. Searchable WYSIWYG font picker (pinyin search, live preview + Esc cancel, commit)
            font_btn = page.locator("#sse-prop-font")
            expect(font_btn).to_be_visible()
            font_btn.click()
            font_pop = page.locator("#sse-font-popover")
            expect(font_pop).to_be_visible()
            search_inp = page.locator("#sse-font-search")
            search_inp.fill("st")
            simsun_opt = font_pop.locator('.sse-font-option[data-font-value="SimSun"]')
            expect(simsun_opt).to_be_visible()
            simsun_opt.hover()
            expect(headline).to_have_attribute("font-family", "SimSun")
            search_inp.press("Escape")
            expect(font_pop).to_be_hidden()
            self.assertNotEqual(headline.get_attribute("font-family"), "SimSun")
            font_btn.click()
            search_inp.fill("宋体")
            font_pop.locator('.sse-font-option[data-font-value="SimSun"]').click()
            expect(font_pop).to_be_hidden()
            expect(headline).to_have_attribute("font-family", "SimSun")
            expect(page.locator("#sse-prop-font .sse-font-trigger-name")).to_have_text("宋体")

            # 5c. Studio color picker (slide document colors, hover preview + Esc cancel, swatch commit)
            color_btn = page.locator("#sse-prop-fill")
            expect(color_btn).to_be_visible()
            color_btn.click()
            color_pop = page.locator("#sse-color-popover")
            expect(color_pop).to_be_visible()
            doc_violet = color_pop.locator('#sse-cp-doc-row .sse-cp-swatch[data-cp-hex="#6B4EF5"]')
            expect(doc_violet).to_be_visible()
            doc_violet.hover()
            expect(headline).to_have_attribute("fill", "#6B4EF5")
            page.keyboard.press("Escape")
            expect(color_pop).to_be_hidden()
            expect(headline).to_have_attribute("fill", "#14131A")
            color_btn.click()
            color_pop.locator('#sse-cp-matrix .sse-cp-swatch[data-cp-hex="#2563EB"]').click()
            expect(color_pop).to_be_hidden()
            expect(headline).to_have_attribute("fill", "#2563EB")
            expect(page.locator('[data-color-hex-for="sse-prop-fill"]')).to_have_value("#2563EB")

            # 6. Duplicate slide 1 in left rail -> 3 slides
            page.locator('.sse-slide-card').first.locator('button[data-act="dup"]').click()
            expect(page.locator(".sse-slide-card")).to_have_count(3)

            # 7. Save & verify EditTransaction payload
            page.locator("#sse-save").click()
            expect(page.locator("#sse-status")).to_have_text("测试拦截提交")
            self.assertEqual(len(submitted), 1)
            tx = submitted[0]
            self.assertEqual(tx["action"], "visual_edit")
            self.assertEqual(len(tx["pagePlan"]), 3)
            self.assertEqual(tx["pagePlan"][1]["op"], "duplicate")
            s0_types = [op["type"] for op in tx["slideOps"]["s0"]]
            self.assertIn("move", s0_types)
            self.assertIn("resize", s0_types)
            self.assertIn("set_text", s0_types)
            self.assertIn("set_style", s0_types)
            browser.close()


if __name__ == "__main__":
    unittest.main()
