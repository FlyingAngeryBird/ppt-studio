"""P0 works integration tests."""

from _p0_harness import P0Harness, STUDIO

import json
from collections import OrderedDict
import threading
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET


class P0Works(P0Harness):
    def test_download_and_preview_only_read_the_requested_work(self):
        ref = self.create_deck("target", "Requested", pages=2)
        self.create_deck("other", "Unrelated")
        slide = str(Path(ref).parent.parent / "svg_output/01.svg")
        with patch.object(self.s, "_project_meta", wraps=self.s._project_meta) as read:
            for endpoint, path in (("file", ref), ("slide-preview", slide)):
                url = "/api/" + endpoint + "?path=" + urllib.parse.quote(path)
                self.assertEqual(self.req(url), (200, (self.s.ROOT / path).read_bytes()))
            self.assertEqual([c.args[0].name for c in read.call_args_list], ["target", "target"])

    def test_download_and_preview_follow_cross_directory_delivery_without_job(self):
        self.create_deck("original", "Before")
        new = self.create_deck("revision", "After")
        slide = str(Path(new).parent.parent / "svg_output/00.svg")
        (self.s.PROJECTS / "revision/.studio-delivery").touch()
        urls = ["/api/" + endpoint + "?path=" + urllib.parse.quote(path)
                for endpoint, path in (("file", new), ("slide-preview", slide))]
        self.assertEqual([self.req(url)[0] for url in urls], [403, 404])
        self.s._write_project_meta("original", current={"pptx": new, "slides": [slide]})
        self.assertEqual([self.req(url)[0] for url in urls], [200, 200])

    def test_job_download_uses_only_the_matching_verified_job(self):
        job = self.wait(self.task(pages=2))
        path = job["artifacts"]["pptx"]
        with patch.object(self.s, "list_projects", side_effect=AssertionError("unrelated library scan")):
            self.assertEqual(self.req("/api/file?path=" + urllib.parse.quote(path)),
                             (200, (self.s.ROOT / path).read_bytes()))

    def test_single_work_uses_listing_rules_without_reading_the_library(self):
        self.create_deck("complete", "Current work")
        self.create_deck("unrelated", "Other work")
        self.create_deck("in-progress", "Draft")
        with patch.dict(self.s.JOBS_STATE, {"active": {"workspace": "in-progress", "state": "running"}}):
            status, catalog = self.req("/api/projects")
            self.assertEqual(status, 200)
            records = {item["id"]: item for item in catalog["items"]}
            self.assertEqual(set(records), {"complete", "unrelated"})
            with patch.object(self.s, "_project_record", wraps=self.s._project_record) as read:
                self.assertEqual(self.req("/api/projects/complete"), (200, records["complete"]))
                self.assertEqual(self.req("/api/projects/in-progress")[0], 404)
                self.assertEqual([call.args[0].name for call in read.call_args_list], ["complete"])

    def test_format_export_cache_tracks_changed_linked_images(self):
        from api import responses
        from PIL import Image

        self.create_deck("assets", "Photo")
        project = self.s.PROJECTS / "assets"
        asset = project / "images/photo.png"
        asset.parent.mkdir()
        path = project / "svg_output/00.svg"
        path.write_text(path.read_text().replace("</svg>", '<image href="../images/photo.png"/></svg>'))
        url = "/api/projects/assets/export/png"
        with (patch.object(responses, "_EXPORT_CACHE", OrderedDict()),
              patch.object(self.s, "_visual_review_ready", return_value=True),
              patch.object(self.s.postprocess, "render_format", side_effect=[b"red", b"blue"]) as render):
            Image.new("RGB", (2, 2), "red").save(asset)
            self.assertEqual(self.req(url), (200, b"red"))
            self.assertEqual(self.req(url), (200, b"red"))
            Image.new("RGB", (2, 2), "blue").save(asset)
            self.assertEqual(self.req(url), (200, b"blue"))
            self.assertEqual(render.call_count, 2)
            first, second = (call.args[0][0] for call in render.call_args_list)
            self.assertIn("data:image/png;base64,", first)
            self.assertNotEqual(first, second)

    def test_legacy_empty_projects_are_hidden_without_removal(self):
        empty = self.s.PROJECTS / "legacy-empty"
        partial = self.s.PROJECTS / "legacy-preview"
        download_only = self.s.PROJECTS / "legacy-pptx"
        (empty / "exports").mkdir(parents=True)
        (empty / "svg_output").mkdir()
        note = empty / "原始记录.txt"
        note.write_text("旧项目资料")
        (partial / "svg_output").mkdir(parents=True)
        page = partial / "svg_output/01.svg"
        page.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
        (download_only / "exports").mkdir(parents=True)
        source = STUDIO / "tests/fixtures/minimal.pptx"
        (download_only / "exports/01.pptx").write_bytes(source.read_bytes())
        status, data = self.req("/api/projects")
        self.assertEqual(status,200)
        projects = {p["id"]:p for p in data["items"]}
        self.assertEqual(set(projects),{partial.name,download_only.name})
        self.assertTrue(projects[partial.name]["slidePaths"])
        self.assertTrue(projects[download_only.name]["hasPptx"])
        self.assertTrue(note.is_file())

    def test_same_name_and_foreign_pptx(self):
        self.assertEqual(self.req("/api/uploads?name=x.exe","POST",b"x")[0],400)
        a=self.upload("同名.txt",b"alpha")
        b=self.upload("同名.txt",b"beta")
        self.assertNotEqual(a,b)
        first=self.task("一样",mode="doc",sources=[a],pages=2)
        second=self.task("一样",mode="doc",sources=[b],pages=20)
        for jid,text,count in ((first,b"alpha",2),(second,b"beta",20)):
            self.assertEqual(self.wait(jid)["state"],"done")
            _,artifact=self.req(f"/api/jobs/{jid}/artifacts")
            self.assertEqual(len(artifact["slides"]),count)
            self.assertIn(text,self.req("/api/slide-preview?path="+urllib.parse.quote(artifact["slides"][0]))[1])
            self.other=artifact["pptx"]
            download=self.req("/api/file?path="+urllib.parse.quote(self.other))
            self.assertEqual(download[0],200)
            import io
            with zipfile.ZipFile(io.BytesIO(download[1])) as archive:
                self.assertIn(text,archive.read("ppt/slides/slide1.xml"))
        self.assertEqual(self.wait(self.task("错挂"))["error"]["code"],"no_artifact")
        self.assertEqual(self.req("/api/file?path=studio/server.py")[0],403)
        self.assertEqual(self.req("/api/preview?path="+urllib.parse.quote(artifact["slides"][0]))[0],404)

    def test_nearby_document_and_beautification(self):
        text = self.upload("brief.txt", b"short source")
        reference_path = self.create_deck("reference","long source", pages=20)
        reference = self.s.ROOT/reference_path
        original = self.upload("original.pptx", reference.read_bytes())
        self.gate.clear()
        a = self.task("短文档",mode="doc",sources=[text],pages=2)
        self.wait(a,("preparing",))
        b = self.task("长原稿",mode="beautify",sources=[original],pages=20)
        self.assertEqual(self.wait(b,("queued",))["queuePosition"],1)
        self.gate.set()
        first, second = self.wait(a), self.wait(b)
        self.assertNotEqual(first["workspace"],second["workspace"])
        self.assertEqual([len(first["pages"]),len(second["pages"])],[2,20])
        self.assertIn(b"short source",(self.s.ROOT/first["pages"][0]).read_bytes())
        self.assertIn(b"long source",(self.s.ROOT/second["pages"][0]).read_bytes())

    def test_quick_document_rejects_fewer_pages_than_requested(self):
        def incomplete(job, emit, cancel):
            result = self.create_deck(job["workspace"], "只生成了一页", pages=1)
            emit({"state": "done", "artifacts": {"pptx": result}})

        with patch.object(self.s.engine, "run", incomplete):
            jid = self.task("请制作 20 页", mode="doc", urls=["https://example.com/brief"], pages=20)
            job = self.wait(jid)
        self.assertEqual(job["state"], "failed")
        self.assertEqual(job["error"]["code"], "no_artifact")
        self.assertIn("交付包含 1 页，任务要求 20 页", job["error"]["message"])
        self.assertNotIn("download", job["actions"])
        self.assertIsNone(self.req("/api/jobs/" + jid + "/artifacts")[1]["pptx"])

    def test_requested_canvas_rejects_mismatching_pptx_or_preview_before_publication(self):
        for canvas, preview_height, expected in (
            ((1280, 720), None, "成品 PPTX 的画幅"),
            ((1024, 768), 576, "第 1 页预览的画幅"),
            ((1024, 768), None, None),
        ):
            with self.subTest(canvas=canvas, preview_height=preview_height):
                def render(job, emit, cancel):
                    file = self.create_deck(job["workspace"], "画幅校验", canvas=canvas)
                    if preview_height is not None:
                        preview = (self.s.ROOT / file).parent.parent / "svg_output/00.svg"
                        svg = preview.read_text().replace("height='768'", f"height='{preview_height}'")
                        preview.write_text(svg)
                    emit({"state":"done","artifacts":{"pptx":file}})

                with patch.object(self.s.engine, "run", render):
                    jid = self.task("请提交 4:3 简报", pages=1, ratio="ppt43")
                    result = self.wait(jid)
                if expected:
                    self.assertEqual(result["state"], "failed")
                    self.assertIn(expected, result["error"]["message"])
                    self.assertNotIn("download", result["actions"])
                else:
                    self.assertEqual(result["state"], "done")
                    self.assertIn("download", result["actions"])

    def test_new_presentation_rejects_empty_svg_or_pptx_slide(self):
        def produce(job, emit, _cancel):
            path = self.create_deck(job["workspace"], "占位测试", pages=2, canvas=(1280, 720))
            if job["prompt"] == "输出空预览":
                preview = self.s.ROOT / path
                (preview.parent.parent / "svg_output/01.svg").write_text(
                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720"><g><text> </text></g></svg>')
            else:
                def remove_content(body):
                    slide = ET.fromstring(body)
                    shapes = slide.find(".//{*}spTree")
                    for child in list(shapes):
                        if child.tag.rsplit("}", 1)[-1] not in {"nvGrpSpPr", "grpSpPr"}:
                            shapes.remove(child)
                    return ET.tostring(slide)

                self.mutate_artifact(path, "ppt/slides/slide2.xml", remove_content)
            emit({"state":"done", "artifacts":{"pptx":path}})

        with patch.object(self.s.engine, "run", side_effect=produce):
            for prompt, error in (("输出空预览", "第 2 页没有可交付的幻灯片内容"),
                                  ("输出空成品", "第 2 页没有幻灯片对象")):
                with self.subTest(prompt=prompt):
                    job = self.wait(self.task(prompt, pages=2, ratio="ppt169"))
                    self.assertEqual(job["state"], "failed")
                    self.assertIn(error, job["error"]["message"])
                    self.assertNotIn("download", job["actions"])

    def test_native_data_option_checks_declared_charts_and_tables_before_publication(self):
        def produce(job, emit, _cancel):
            path = self.create_deck(job["workspace"], "数据", canvas=(1280, 720))
            kind = job["prompt"]
            if kind in {"chart", "table"}:
                preview = (self.s.ROOT / path).parent.parent / "svg_output/00.svg"
                source = preview.read_text()
                preview.write_text(source.replace("</svg>", f'<g data-pptx-replace-with="{kind}"></g></svg>'))
            emit({"state":"done", "artifacts":{"pptx":path}})

        with patch.object(self.s.engine, "run", side_effect=produce):
            for kind, label in (("chart", "图表"), ("table", "表格")):
                with self.subTest(kind=kind):
                    job = self.wait(self.task(kind, pages=1, options={"nativeCharts":True}))
                    self.assertEqual(job["state"], "failed")
                    self.assertIn(f"第 1 页缺少已声明的原生{label}", job["error"]["message"])
                    self.assertNotIn("download", job["actions"])
            self.assertEqual(self.wait(self.task("纯文字", pages=1, options={"nativeCharts":True}))["state"], "done")
            self.assertEqual(self.wait(self.task("chart", pages=1, options={"nativeCharts":False}))["state"], "done")

    def test_historical_task_requires_matching_delivery_to_be_listed_complete(self):
        self.stop()
        pptx = self.create_deck("historical_project", "历史成品", pages=2)
        historical = {"state":"done", "mode":"dialog", "created":1, "updated":1,
                      "prompt":"历史成品", "project":"historical_project", "pages":2}
        self.s.store.upsert({**historical, "id":"legacy_valid", "artifacts":{"pptx":pptx}})
        self.s.store.upsert({**historical, "id":"legacy_wrong_count", "pages":3, "artifacts":{"pptx":pptx}})
        self.s.store.upsert({**historical, "id":"legacy_no_file", "artifacts":{}})
        self.init()

        recorded = self.req("/api/tasks?state=done")[1]
        self.assertEqual([item["id"] for item in recorded["items"]], ["legacy_valid"])
        self.assertEqual(recorded["counts"]["unavailable"], 2)
        restored = self.req("/api/jobs/legacy_valid/artifacts")[1]
        self.assertEqual(restored["pptx"], pptx)
        self.assertEqual(len(restored["slides"]), 2)
        self.assertEqual(self.req("/api/file?path=" + urllib.parse.quote(pptx))[0], 200)
        self.assertIn("preview", self.req("/api/jobs/legacy_valid")[1]["actions"])
        self.assertNotIn("download", self.req("/api/jobs/legacy_wrong_count")[1]["actions"])
        self.assertIsNotNone(self.s.store.get("legacy_no_file"))

    def test_postprocess_publishes_new_version_and_rejects_stale_client(self):
        initial = self.wait(self.task(pages=2))
        pid = initial["project"]
        url = "/api/projects/" + urllib.parse.quote(pid)
        status, original = self.req(url)
        self.assertEqual(status, 200)
        status, field = self.req(url + "/slides/0/text")
        self.assertEqual(status, 200)
        self.assertTrue(field["fields"][0]["text"])

        def stage_engine(job, emit, cancel):
            self.assertEqual(job["postprocess"]["action"], "text")
            self.assertEqual(job["postprocess"]["slide"], "00.svg")
            emit(self.stage_test_deck(job["id"], 2, job["workspace"]))

        payload = {"action":"text", "pptx":original["pptx"], "page":0,
                   "version":field["version"], "updates":[{"index":0,"text":"更新文字"}]}
        with patch.object(self.s.engine, "run", side_effect=stage_engine):
            status, job = self.req(url + "/postprocess", "POST", payload)
            self.assertEqual(status, 201, job)
            finished = self.wait(job["id"])
        self.assertEqual(finished["state"], "done", finished.get("error"))
        status, latest = self.req(url)
        self.assertEqual(status, 200)
        self.assertNotEqual(latest["pptx"], original["pptx"])
        self.assertEqual(self.req(url + "/postprocess", "POST", payload)[0], 409)
        self.assertEqual(self.req("/api/file?path=" + urllib.parse.quote(original["pptx"]))[0], 200)

    def test_invalid_manifest_has_no_preview_or_download(self):
        task = self.wait(self.task("坏清单"))
        self.assertEqual(task["state"],"failed")
        self.assertEqual(task["error"]["code"],"no_artifact")
        self.assertNotIn("download",task["actions"])
        self.assertEqual(self.req(f"/api/jobs/{task['id']}/artifacts")[1]["slides"],[])
        self.assertEqual(self.req("/api/projects")[1]["items"],[])

    def test_looks_like_pptx_but_invalid_roster(self):
        variants = [
            ("ppt/presentation.xml", lambda body:b"<root/>"),
            ("ppt/presentation.xml", lambda body:body.replace(b"rIdStudio1",b"missing")),
            ("ppt/_rels/presentation.xml.rels", lambda body:body.replace(b"slides/slide2.xml",b"slides/slide1.xml")),
            ("ppt/_rels/presentation.xml.rels", lambda body:body.replace(b"slides/slide1.xml",b"slides/does-not-exist.xml")),
            ("ppt/slides/slide1.xml", lambda body:b"<root/>"),
        ]
        for part, alter in variants:
            with self.subTest(part=part):
                path=self.create_deck("mutant","测试",pages=2)
                self.mutate_artifact(path,part,alter)
                with self.assertRaises(ValueError):
                    self.s.delivery.presentation(self.s.ROOT,"mutant",path,self.s.PROJECTS)

    def test_delivery_adapter(self):
        path=self.create_deck("mine","reference")
        self.assertEqual(self.s.delivery.presentation(self.s.ROOT,"mine",path,self.s.PROJECTS)["type"],"pptx")
        other=self.create_deck("other","other")
        with self.assertRaises(ValueError):
            self.s.delivery.presentation(self.s.ROOT,"mine",other,self.s.PROJECTS)
        (self.s.ROOT/path).write_bytes(b"empty")
        with self.assertRaises(ValueError):
            self.s.delivery.presentation(self.s.ROOT,"mine",path,self.s.PROJECTS)
        self.register("unindexed",index=False)
        with self.assertRaises(ValueError):
            self.s.delivery.registered(self.s.TEMPLATES,"unindexed")

    def test_primary_presentation_with_multiple_editions(self):
        project = self.root / "project"
        exports = project / "exports"
        exports.mkdir(parents=True)
        base = exports / "report_20261203_100000.pptx"
        narrated = exports / "report_20261203_100500_narrated.pptx"
        base.touch()
        narrated.touch()
        choose = self.s.delivery.primary_presentation
        self.assertEqual(choose(project), narrated)
        (exports / "unrelated.pptx").touch()
        with self.assertRaises(ValueError):
            choose(project)
        receipt = exports / "studio-delivery.json"
        receipt.write_text(json.dumps({"pptx": base.name}), encoding="utf-8")
        self.assertEqual(choose(project), base)
        receipt.write_text(json.dumps({"pptx": "../other.pptx"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            choose(project)

    def test_primary_presentation_deduplicates_timestamp_only_reexports(self):
        project = self.root / "project"
        exports = project / "exports"
        exports.mkdir(parents=True)
        for name, timestamp in (("report.pptx", "12:00:00"), ("alternative.pptx", "12:01:00")):
            with zipfile.ZipFile(exports / name, "w") as archive:
                archive.writestr("ppt/slides/slide1.xml", "<slide/>")
                archive.writestr("docProps/core.xml",
                                 f'<props xmlns:d="http://purl.org/dc/terms/"><d:modified>2026-12-03T{timestamp}Z</d:modified></props>')
        self.assertEqual(self.s.delivery.primary_presentation(project), exports / "report.pptx")

    def test_project_notes_pretty_slug_and_multi_exports(self):
        slug = "q4_strategy_review_studio_220501_ab12_20261203"
        primary_rel = self.create_deck(slug, "季度复盘", pages=2)
        project_dir = self.s.PROJECTS / slug
        # 新增旁白增强版导出文件
        narrated_path = project_dir / "exports/结果_narrated.pptx"
        narrated_path.write_bytes((self.s.ROOT / primary_rel).read_bytes())
        # 新增演讲备注
        notes_dir = project_dir / "notes"
        notes_dir.mkdir(exist_ok=True)
        (notes_dir / "00.md").write_text("各位好，欢迎参加 Q4 战略复盘。", encoding="utf-8")
        (notes_dir / "01.md").write_text("第二页聚焦关键业绩指标。", encoding="utf-8")

        st, listed = self.req("/api/projects")
        self.assertEqual(st, 200)
        rec = next(p for p in listed["items"] if p["id"] == slug)
        self.assertEqual(rec["title"], "q4 strategy review")
        self.assertEqual(rec["notesCount"], 2)
        self.assertEqual(len(rec["exports"]), 2)
        labels = {e["label"] for e in rec["exports"]}
        self.assertIn("旁白配音版", labels)
        self.assertIn("标准 PPTX", labels)

        # 读取备注接口
        st, notes = self.req(f"/api/projects/{slug}/notes")
        self.assertEqual(st, 200)
        self.assertTrue(notes["hasNotes"])
        self.assertEqual(notes["items"][0]["text"], "各位好，欢迎参加 Q4 战略复盘。")
        self.assertEqual(notes["items"][1]["text"], "第二页聚焦关键业绩指标。")

        # 两个版本的导出 PPTX 均允许下载
        for exp in rec["exports"]:
            st, body = self.req("/api/file?path=" + urllib.parse.quote(exp["path"]))
            self.assertEqual(st, 200)
            self.assertTrue(body.startswith(b"PK"))

    def test_edit_of_legacy_work_keeps_previous_downloads_without_a_job_record(self):
        slug = "legacy_work"
        old_pptx = self.create_deck(slug, "原始版本", pages=2)
        original = (self.s.ROOT / old_pptx).read_bytes()
        path = "/api/projects/" + slug
        status, edit = self.req(path + "/slides/0/text")
        self.assertEqual(status, 200)
        status, submitted = self.req(path + "/postprocess", "POST", {
            "action": "text", "page": 0, "pptx": old_pptx, "version": edit["version"],
            "updates": [{"index": 0, "text": "更新后的文字"}],
        })
        self.assertEqual(status, 201, submitted)
        published = self.wait(submitted["id"], desired=("done",))
        new_pptx = published["artifacts"]["pptx"]
        self.assertNotEqual(old_pptx, new_pptx)

        self.stop()
        self.init()
        status, work = self.req(path)
        self.assertEqual(status, 200)
        self.assertEqual(work["pptx"], new_pptx)
        self.assertEqual([entry["path"] for entry in work["exports"]], [new_pptx, old_pptx])
        self.assertTrue(work["exports"][1]["historical"])
        self.assertEqual(self.req("/api/file?path=" + urllib.parse.quote(old_pptx)), (200, original))

    def test_revision_staging_excludes_retired_render_caches(self):
        original_path = self.create_deck("prior", "原稿")
        original = self.s.ROOT / original_path
        project = original.parent.parent
        (project / ".preview").mkdir()
        (project / ".preview/images").symlink_to(self.root / "retired-job/images")
        (project / ".review").mkdir()
        (project / ".review/01.json").write_text('{}', encoding="utf-8")
        (project / "notes").mkdir()
        (project / "notes/total.md").write_text("前一版的讲稿", encoding="utf-8")
        self.s.TEMPLATES.mkdir(parents=True, exist_ok=True)
        run_dir = self.s.JOBS / "revision-fixture" / "run"
        with (patch.object(self.s.engine, "PROJECTS", self.s.PROJECTS),
              patch.object(self.s.engine, "JOBS_DIR", self.s.JOBS),
              patch.object(self.s.engine, "TEMPLATES", self.s.TEMPLATES),
              patch.object(self.s.engine, "available", return_value=False) as available):
            self.real_engine_run({"id":"revision-fixture", "agentPhase":"produce", "workspace":"next",
                                  "profile":"standard", "mode":"dialog", "sources":[],
                                  "delivery":{"pptx":original_path}}, lambda _: None, threading.Event())

        available.assert_called_once()
        draft = run_dir / "projects/next"
        self.assertTrue((draft / "svg_output/00.svg").is_file())
        self.assertEqual((draft / "notes/total.md").read_text(encoding="utf-8"), "前一版的讲稿")
        self.assertEqual((run_dir / "reference" / original.name).read_bytes(), original.read_bytes())
        self.assertFalse((draft / ".preview").exists())
        self.assertFalse((draft / ".review").exists())
        self.assertTrue((project / ".preview/images").is_symlink())

    def test_task_artifact_notes_follow_the_published_version(self):
        def turn(action, previous=None, text=None):
            status, submitted = self.req("/api/agent-turns", "POST", {
                "action": action, "previous": previous, "text": text, "settings": {"pages": 2},
            })
            self.assertEqual(status, 201, submitted)
            return self.wait(submitted["id"], desired=("done",))

        def artifacts(job):
            status, result = self.req(f"/api/jobs/{job['id']}/artifacts")
            self.assertEqual(status, 200)
            return result

        def write_notes(job, prefix):
            directory = (self.s.ROOT / job["artifacts"]["pptx"]).parent.parent / "notes"
            directory.mkdir(exist_ok=True)
            for index, slide in enumerate(job["pages"]):
                (directory / f"{Path(slide).stem}.md").write_text(f"{prefix}第 {index + 1} 页", encoding="utf-8")

        goal = turn("message", text="有备注的版本测试")
        design = turn("confirm", goal["id"])
        first = turn("confirm", design["id"])
        self.assertFalse(artifacts(first)["notes"]["hasNotes"])
        write_notes(first, "初稿")

        revision = turn("message", first["id"], "更新两页")
        latest = turn("confirm", revision["id"])
        write_notes(latest, "修订")
        self.assertEqual(first["project"], latest["project"])
        self.assertNotEqual(first["workspace"], latest["workspace"])

        for job, prefix in ((first, "初稿"), (latest, "修订")):
            result = artifacts(job)
            self.assertEqual(result["slides"], job["pages"])
            self.assertEqual(result["notes"]["id"], job["project"])
            self.assertEqual(
                [item["text"] for item in result["notes"]["items"]],
                [f"{prefix}第 1 页", f"{prefix}第 2 页"],
            )
        path = "/api/projects/" + urllib.parse.quote(first["project"]) + "/notes"
        self.assertEqual(self.req(path)[1]["items"], artifacts(latest)["notes"]["items"])

        legacy = {
            "id": "unverified_legacy", "mode": "dialog", "prompt": "旧记录",
            "created": 1, "updated": 1, "state": "done",
            "project": first["project"], "artifacts": first["artifacts"], "pages": first["pages"],
        }
        with self.s.JOBS_LOCK:
            self.s._persist(legacy)
        result = artifacts(legacy)
        self.assertIsNone(result["pptx"])
        self.assertIsNone(result["notes"])

    def test_corrupted_published_versions_are_not_advertised_or_downloaded(self):
        job = self.wait(self.task("公开版本校验", pages=2))
        primary = self.s.ROOT / job["artifacts"]["pptx"]
        alternate = primary.parent / "另一版本.pptx"
        alternate.write_bytes(primary.read_bytes())
        project_path = "/api/projects/" + urllib.parse.quote(job["project"])

        def download(path):
            return self.req("/api/file?path=" + urllib.parse.quote(str(path.relative_to(self.s.ROOT))))[0]

        self.assertEqual(download(alternate), 200)
        alternate.write_bytes(b"broken alternate")
        project = self.req("/api/projects")[1]["items"][0]
        self.assertEqual([item["name"] for item in project["exports"]], [primary.name])
        self.assertEqual(download(alternate), 403)
        self.assertEqual(download(primary), 200)

        primary.write_bytes(b"broken primary")
        job_path = "/api/jobs/" + job["id"]
        stale = self.req(job_path)[1]
        self.assertNotIn("download", stale["actions"])
        self.assertIsNone(self.req(job_path + "/artifacts")[1]["pptx"])
        self.assertFalse(self.req("/api/projects")[1]["items"][0]["hasPptx"])
        self.assertEqual(self.req(project_path + "/notes")[0], 200)
        self.assertEqual(download(primary), 403)

    def test_failed_legacy_partial_is_hidden_while_manual_preview_remains(self):
        partial_project = "failed_studio_000000_ab12_20261204"
        intentional = "preview_only"
        for slug in [partial_project, intentional]:
            preview = self.s.PROJECTS / slug / "svg_output"
            preview.mkdir(parents=True)
            (preview / "00.svg").write_text("<svg/>")
        with self.s.JOBS_LOCK:
            self.s._persist({
                "id": "old_failure", "created": 1, "updated": 1, "state": "failed",
                "mode": "dialog", "project": partial_project, "prompt": "旧失败任务",
            })
        records = self.req("/api/projects")[1]["items"]
        self.assertEqual([item["id"] for item in records], [intentional])
        self.assertFalse(records[0]["hasPptx"])
        self.assertTrue((self.s.PROJECTS / partial_project / "svg_output/00.svg").is_file())

    def test_headless_render_host_contract_for_visual_review(self):
        slug = "render_host_demo"
        self.create_deck(slug, "渲染宿主测试", pages=1)
        project_dir = self.s.PROJECTS / slug
        (project_dir / "images").mkdir(exist_ok=True)
        (project_dir / "images/sample.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        st, html = self.req(f"/api/render/{slug}/view/index")
        self.assertEqual(st, 200)
        self.assertIn(b"<!doctype html>", html)

        st, health = self.req(f"/api/render/{slug}/view/index/api/health")
        self.assertEqual(st, 200)
        self.assertEqual(health["service"], "live_preview")
        self.assertEqual(health["project"], str(project_dir.resolve()))

        st, slide = self.req(f"/api/render/{slug}/view/index/api/slide/00.svg")
        self.assertEqual(st, 200)
        self.assertIn("<svg", slide["content"])

        st, img = self.req(f"/api/render/{slug}/images/sample.png")
        self.assertEqual(st, 200)
        self.assertTrue(img.startswith(b"\x89PNG"))

        # 非法遍历路径被拒
        st, _ = self.req(f"/api/render/{slug}/view/index/api/slide/..%2Fsecret.svg")
        self.assertEqual(st, 404)

    def test_visual_review_renders_only_the_active_job_workspace(self):
        self.gate.clear()
        jid = self.task("草稿巡检", profile="quick", options={"visualReview":True})
        self.wait(jid, desired=("preparing",))
        with self.s.JOBS_LOCK:
            job = dict(self.s.JOBS_STATE[jid])
        workspace = job["workspace"]
        draft = self.s.JOBS / jid / "run" / "projects" / workspace
        (draft / "svg_output").mkdir(parents=True)
        (draft / "images").mkdir()
        page = draft / "svg_output/01.svg"
        page.write_text('<svg xmlns="http://www.w3.org/2000/svg"><title>草稿</title></svg>', encoding="utf-8")
        (draft / "images/draft.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        external = self.root / "private.svg"
        external.write_text("<svg/>", encoding="utf-8")
        (draft / "svg_output/linked.svg").symlink_to(external)
        slug = urllib.parse.quote(workspace, safe="")
        base = f"/api/render/jobs/{jid}/{slug}"
        other_job = jid[:-1] + ("1" if jid.endswith("0") else "0")
        option_text = "\n".join(self.s.engine._options_lines(job, workspace))
        self.assertIn("studio_render_review", option_text)
        self.assertIn("studio_register_review", option_text)

        status, health = self.req(base + "/view/index/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["project"], str(draft))
        self.assertEqual(health["svg_output"], str(draft / "svg_output"))
        status, slide = self.req(base + "/view/index/api/slide/01.svg")
        self.assertEqual(status, 200)
        self.assertIn("<title>草稿</title>", slide["content"])
        self.assertEqual(self.req(base + "/images/draft.png"), (200, b"\x89PNG\r\n\x1a\n"))
        for path in (
            f"/api/render/{slug}/view/index/api/health",
            f"/api/render/jobs/{jid}/wrong-workspace/view/index/api/health",
            f"/api/render/jobs/{other_job}/{slug}/view/index/api/health",
            base + "/view/index/api/slide/linked.svg",
            base + "/view/index/api/slide/..%2Fprivate.svg",
        ):
            with self.subTest(path=path):
                self.assertEqual(self.req(path)[0], 404)

        self.gate.set()
        self.wait(jid)
        self.assertEqual(self.req(base + "/view/index/api/health")[0], 404)

    def test_live_previews_track_svg_rewrites_without_scanning_the_library(self):
        wrote_page, rewrite, wrote_update, finish = (threading.Event() for _ in range(4))
        first = b'<svg xmlns="http://www.w3.org/2000/svg"><title>draft</title><rect width="20" height="20"/></svg>'
        revised = first.replace(b"draft", b"fixed")

        def stage_engine(job, emit, cancel):
            draft = self.s.JOBS / job["id"] / "run" / "projects" / job["workspace"]
            svg = draft / "svg_output"
            svg.mkdir(parents=True)
            page = svg / "01.svg"
            page.write_bytes(first)
            (svg / "02.svg").write_bytes(first[:-6])
            (svg / "03.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><title>placeholder</title></svg>')
            versions = self.s.engine._slide_snapshot(draft)
            emit({"state":"running", "pages":list(versions), "previewVersions":versions})
            wrote_page.set()
            if rewrite.wait(3):
                page.write_bytes(revised)
                (svg / "02.svg").write_bytes(first.replace(b"draft", b"slide two"))
                (svg / "03.svg").write_bytes(first.replace(b"draft", b"slide three"))
                versions = self.s.engine._slide_snapshot(draft)
                emit({"state":"running", "pages":list(versions), "previewVersions":versions})
                wrote_update.set()
            finish.wait(3)
            emit({"state":"failed", "error":{"code":"internal", "message":"test fixture"}})

        with patch.object(self.s.engine, "run", side_effect=stage_engine):
            jid = self.task(pages=3)
            try:
                self.assertTrue(wrote_page.wait(2))
                job = self.req(f"/api/jobs/{jid}")[1]
                self.assertEqual(len(job["pages"]), 1)
                rel = job["pages"][0]
                read = "/api/slide-preview?path=" + urllib.parse.quote(rel)
                with patch.object(self.s, "list_projects", side_effect=AssertionError("unrelated library scan")):
                    self.assertEqual(self.req(read), (200, first))
                    rewrite.set()
                    self.assertTrue(wrote_update.wait(2))
                    edited = self.req(f"/api/jobs/{jid}")[1]
                    self.assertEqual(edited["pages"][0], rel)
                    self.assertEqual([Path(p).name for p in edited["pages"]], ["01.svg", "02.svg", "03.svg"])
                    self.assertNotEqual(edited["previewVersions"][rel], job["previewVersions"][rel])
                    self.assertEqual(self.req(read), (200, revised))
            finally:
                finish.set()
            self.assertEqual(self.wait(jid)["state"], "failed")
            self.assertEqual(self.req(read)[0], 404)
