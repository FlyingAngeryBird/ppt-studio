"""P0 assets integration tests."""

from _p0_harness import P0Harness, STUDIO

import json
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch


class P0Assets(P0Harness):
    def test_uploaded_pptx_preview_renders_locally_without_creating_a_job(self):
        sample = (STUDIO / "tests/fixtures/minimal.pptx").read_bytes()
        rel = self.upload("原稿.pptx", sample)
        query = "?path=" + urllib.parse.quote(rel, safe="")
        status, info = self.req("/api/uploads/preview" + query)
        self.assertEqual((status, info), (200, {"name":"原稿.pptx", "pageCount":1}))
        status, svg = self.req("/api/uploads/preview/1" + query)
        self.assertEqual(status, 200)
        self.assertIn(b"STUDIO_FIXTURE_TEXT", svg)
        self.assertEqual(self.req("/api/uploads/preview/2" + query)[0], 404)
        self.assertEqual(self.req("/api/jobs")[1]["items"], [])
        sibling = (self.s.PM_ROOT / rel).with_name("unregistered.pptx")
        sibling.write_bytes(sample)
        bad = urllib.parse.quote(str(sibling.relative_to(self.s.PM_ROOT)), safe="")
        self.assertEqual(self.req("/api/uploads/preview?path=" + bad)[0], 404)

    def test_modes(self):
        _,rules=self.req("/api/modes")
        self.assertEqual(len(rules["items"]),6)
        wrong=self.upload("wrong.ppt")
        for rule in rules["items"]:
            if not rule["requiresSource"]:
                continue
            unregistered = "inputs/unregistered"+rule["extensions"][0]
            (self.s.PM_ROOT/unregistered).write_bytes(b"present")
            for sources in ([],[wrong],[unregistered]):
                with self.subTest(mode=rule["mode"],sources=sources):
                    self.assertEqual(self.req("/api/jobs","POST",{"prompt":"试","mode":rule["mode"],"sources":sources})[0],400)
        source=self.upload("a.pptx")
        self.assertEqual(self.wait(self.task(mode="template",sources=[source]))["mode"],"extract")
        self.assertEqual(self.wait(self.task())["state"],"done")

    def test_image_mode_requires_explicit_vision_route(self):
        source = self.upload("page.png")
        payload = {"prompt": "重建这一页", "mode": "image", "model":"deepseek", "sources": [source]}
        status, result = self.req("/api/jobs", "POST", payload)
        self.assertEqual(status, 400)
        self.assertIn("DeepSeek Flash", result["error"]["message"])
        payload["model"] = "deepseek-flash"
        with patch.object(self.s, "_reference_edit_configured", return_value=False):
            status, result = self.req("/api/jobs", "POST", payload)
            self.assertEqual(status, 400)
            self.assertIn("参考图编辑", result["error"]["message"])
        with patch.object(self.s, "_reference_edit_configured", return_value=True):
            status, result = self.req("/api/jobs", "POST", payload)
            self.assertEqual(status, 201)
            self.assertEqual(self.wait(result["id"])["model"], "deepseek-flash")
            status, result = self.req("/api/jobs", "POST", {**payload, "model":"kimi"})
            self.assertEqual(status, 201)
            self.assertEqual(self.wait(result["id"])["model"], "kimi")
        self.assertEqual(self.s.engine.DEFAULT_MODEL, "kimi")

    def test_template_registration(self):
        source=self.upload("业务资料.pptx")
        for prompt in ("无索引","错索引"):
            job=self.wait(self.task(prompt,mode="extract",sources=[source]))
            self.assertEqual(job["error"]["code"],"no_artifact")
        self.assertEqual(self.req("/api/templates")[1]["items"],[])
        job=self.wait(self.task("提取",mode="extract",sources=[source]))
        self.assertEqual(job["state"],"done")
        self.assertIn("open_templates",job["actions"])
        path=job["artifacts"]["templates"][0]
        self.assertEqual(self.req("/api/templates")[1]["items"][0]["path"],path)
        self.assertEqual(self.req("/api/jobs/"+job["id"],"DELETE")[0],204)
        self.assertEqual(self.req("/api/templates")[1]["items"][0]["source"],"local")

    def test_template_availability_tracks_the_verified_bundle(self):
        source = self.upload("参考.pptx")

        def stage_engine(job, emit, cancel):
            base = self.s.JOBS / job["id"] / "run/skills/ppt-master/templates"
            self.register(job["templateId"], base=base)
            folder = base / "local/layouts" / job["templateId"]
            emit({"state":"done", "staged":True,
                  "specHash":self.s.delivery.digest(folder / "templates/design_spec.md"),
                  "templateHash":self.s.delivery.template_signature(folder),
                  "artifacts":{"templates":[str(folder.relative_to(self.s.ROOT))]}})

        with patch.object(self.s.engine, "run", side_effect=stage_engine):
            job = self.wait(self.task("提取并验收", mode="extract", sources=[source]))
        self.assertIn("open_templates", job["actions"])
        item = self.req("/api/templates")[1]["items"][0]
        self.assertTrue(item["installVerified"])
        svg = self.s.ROOT / item["previews"][0]["path"]
        svg.write_bytes(svg.read_bytes() + b"\n")
        self.assertEqual(self.req("/api/templates")[1]["items"], [])
        checked = self.req("/api/jobs/" + job["id"])[1]
        self.assertEqual(checked["deliveryStatus"], "removed")
        self.assertNotIn("open_templates", checked["actions"])

    def test_restart_recovers_template_index_and_planning_response(self):
        self.stop()
        for index, jid in enumerate(("before_template_index", "before_template_commit", "changed_prototype")):
            tid = f"studio_{jid}"
            job = {"id":jid, "created":100+index, "updated":101, "mode":"extract", "prompt":"模板",
                   "state":"exporting", "workspace":None, "templateId":tid}
            base = self.s.JOBS / jid / "run/skills/ppt-master/templates"
            self.register(tid, base=base)
            folder = base / "local/layouts" / tid
            result = {"state":"done", "staged":True, "specHash":self.s.delivery.digest(folder / "templates/design_spec.md"),
                      "artifacts":{"templates":[str(folder.relative_to(self.s.ROOT))]}}
            result["templateHash"] = self.s.delivery.template_signature(folder)
            self.s.delivery.prepared_result(self.s.JOBS, jid, result)
            if index in {0, 2}:
                job["commit"] = self.s._commit_for(job, result)
                target = self.s.TEMPLATES / folder.relative_to(base)
                target.parent.mkdir(parents=True, exist_ok=True)
                folder.rename(target)
                if index == 2:
                    slide = target / "templates/01_content.svg"
                    slide.write_bytes(slide.read_bytes() + b"\n")
            self.s.store.upsert(job)
        jid = "before_planning_commit"
        (self.s.JOBS / jid).mkdir(parents=True)
        self.s.store.upsert({"id":jid, "created":103, "updated":104, "mode":"dialog", "prompt":"方案",
                             "workspace":None, "agentPhase":"goal", "state":"preparing"})
        self.s.delivery.prepared_result(self.s.JOBS, jid, {
            "state":"done", "sessionId":"existing_reply", "message":"可确认的目标", "approvalReady":True,
        })
        self.init()
        self.assertEqual(self.wait(jid)["message"], "可确认的目标")
        ids = {item["id"] for item in self.req("/api/templates")[1]["items"]}
        for jid in ("before_template_index", "before_template_commit"):
            self.assertIn(f"studio_{jid}", ids)
            self.assertIn("open_templates", self.wait(jid)["actions"])
        self.assertNotIn("studio_changed_prototype", ids)
        self.assertEqual(self.wait("changed_prototype")["state"], "failed")
        self.assertEqual(self.started, [])

    def test_catalogs_and_style_preview(self):
        status, cat = self.req("/api/catalogs")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(len(cat["canvas"]), 8)
        style_ids = [item["id"] for grp in cat["visualStyles"] for item in grp["items"]]
        self.assertIn("swiss-minimal", style_ids)
        self.assertIn("capabilities", cat)
        self.assertIn("visual_review", cat["capabilities"])
        self.assertIn("narration", cat["capabilities"])

        status, svg = self.req("/api/style-preview?id=swiss-minimal")
        self.assertEqual(status, 200)
        self.assertIn(b"<svg", svg)
        for bad in ("../etc/passwd", "nonexistent-style-xyz", ""):
            st, _ = self.req("/api/style-preview?id=" + urllib.parse.quote(bad))
            self.assertEqual(st, 404)

    def test_unavailable_production_options_do_not_enter_queue(self):
        caps = {"image_gen":{"ready":False}, "visual_review":True, "narration":{"edge":False}}
        with patch.object(self.s, "_capabilities", return_value=caps):
            status, response = self.req("/api/jobs", "POST", {
                "prompt":"示例", "model":"deepseek", "options":{
                    "imageUsage":["ai"], "visualReview":True, "narrationAudio":True,
                },
            })
            self.assertEqual(status, 422)
            self.assertEqual(response["error"]["code"], "capability_unavailable")
            self.assertEqual(set(response["options"]), {"imageUsage","visualReview","narrationAudio"})
            self.assertEqual(self.s.QUEUE.stats()["pending"], 0)
            self.assertEqual(self.req("/api/tasks")[1]["items"], [])
            self.wait(self.task(model="kimi", options={"visualReview":True}))

    def test_multi_template_composition_and_kind_uniqueness(self):
        layout1 = self.register_kind("layouts", "lay_a", "layout")
        layout2 = self.register_kind("layouts", "lay_b", "layout")
        style1 = self.register_kind("styles", "sty_a", "style")

        # 不同类别组合允许
        jid = self.task("组合模板制作", mode="dialog", profile="quick", templates=[layout1, style1])
        job = self.wait(jid)
        self.assertEqual(job["state"], "done")
        self.assertEqual(job["templates"], [layout1, style1])
        self.assertEqual(job["template"], layout1)
        rendered = self.s.engine._task_text(job)
        self.assertIn(f"--root {layout1}", rendered)
        self.assertIn(f"--root {style1}", rendered)
        prepared = {**job, "projectPrepared":True, "templatePrepared":True}
        self.assertNotIn("apply_template.py", self.s.engine._task_text(prepared, job["workspace"]))
        self.assertIn("沿用 template_install.json", self.s.engine._task_text(prepared, job["workspace"]))
        deep = {**prepared, "agentPhase":"produce", "approved":"两页内容", "goal":"公司内训"}
        self.assertNotIn("apply_template.py", self.s.engine._task_text(deep, job["workspace"]))
        self.assertIn("确认的逐页方案是阶段二的结果", self.s.engine._task_text(deep, job["workspace"]))

        # 同一类别重复选择被拒
        st, err = self.req("/api/jobs", "POST", {"prompt": "重复同类别", "mode": "dialog", "profile": "quick",
                                                 "templates": [layout1, layout2]})
        self.assertEqual(st, 400)
        self.assertIn("最多选择 1 套", err["error"]["message"])

        # delivery.verify_template_use 支持多模板校验
        proj = self.root / "multi_tpl_proj"
        (proj / "templates").mkdir(parents=True)
        (proj / "templates/lay_a_spec.md").write_text("ok")
        (proj / "templates/sty_a_spec.md").write_text("ok")
        p1, p2 = (self.s.PM_ROOT / layout1), (self.s.PM_ROOT / style1)
        receipt = proj / "template_install.json"
        receipt.write_text(json.dumps({
            "installed_specs": ["lay_a_spec.md", "sty_a_spec.md"],
            "files": {f"templates/{name}":self.s.delivery.digest(proj / "templates" / name)
                      for name in ("lay_a_spec.md", "sty_a_spec.md")},
            "roots": [
                {"workspace_root": str(p1), "specs": ["lay_a_spec.md"],
                 "files": {"templates/design_spec.md": self.s.delivery.digest(p1 / "templates/design_spec.md")}},
                {"workspace_root": str(p2), "specs": ["sty_a_spec.md"],
                 "files": {"templates/design_spec.md": self.s.delivery.digest(p2 / "templates/design_spec.md")}},
            ],
        }))
        self.s.delivery.verify_template_use(proj, [p1, p2])
        handoff = self.s.delivery.digest(receipt)
        self.s.delivery.verify_template_use(proj, [p1, p2], receipt_hash=handoff)
        (proj / "templates/sty_a_spec.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "规格、原型或资产"):
            self.s.delivery.verify_template_use(proj, [p1, p2], receipt_hash=handoff)
        receipt.write_text("{}")
        with self.assertRaisesRegex(ValueError, "套用记录在制作过程"):
            self.s.delivery.verify_template_use(proj, [p1, p2], receipt_hash=handoff)
