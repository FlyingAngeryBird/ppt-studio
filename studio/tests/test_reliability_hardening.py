"""Fault-injection and zero-midway-failure regression tests across Waves 1-4."""

from __future__ import annotations

import errno
import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from lxml import etree
from PIL import Image

import config
from design_system import layouts as ds_layouts
from engine_core import runner, universal, workspace
from infra import auth, jobqueue, preflight, store as store_mod
from services import delivery, postprocess, production, publication, reconstruction, svg_sanitizer, visual_editor


def _png_bytes(color=(30, 80, 180), size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _webp_bytes(color=(180, 40, 60), size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="WEBP")
    return buf.getvalue()


class Wave1PathAndPromotionHardeningTests(unittest.TestCase):
    def test_delivery_inside_allows_symlinked_ancestor_but_rejects_internal_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_root = base / "real_data"
            real_root.mkdir()
            sub = real_root / "templates" / "demo"
            sub.mkdir(parents=True)
            asset = sub / "cover.svg"
            asset.write_text("<svg/>", encoding="utf-8")

            # Simulate macOS /tmp -> /private/tmp: symlink sits ABOVE root
            ancestor_link = base / "alias_data"
            ancestor_link.symlink_to(real_root)
            via_alias_root = ancestor_link / "templates"
            via_alias_file = via_alias_root / "demo" / "cover.svg"

            self.assertTrue(delivery.inside(via_alias_file, via_alias_root))
            self.assertTrue(delivery.inside(asset, via_alias_root))
            self.assertTrue(delivery.inside(via_alias_file, real_root / "templates"))

            # Symlink INSIDE root pointing outside must still be rejected
            outside = base / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            evil_link = sub / "evil.svg"
            evil_link.symlink_to(outside)
            self.assertFalse(delivery.inside(evil_link, via_alias_root))

            # Symlink INSIDE root pointing back inside root must also be rejected
            loop_link = sub / "loop.svg"
            loop_link.symlink_to(asset)
            self.assertFalse(delivery.inside(loop_link, via_alias_root))

            # '..' escape must still be rejected
            self.assertFalse(delivery.inside(via_alias_root / ".." / "secret.txt", via_alias_root))

            # Symlinked root itself must still be rejected
            self.assertFalse(delivery.inside(ancestor_link / "templates" / "demo" / "cover.svg", ancestor_link))

    def test_config_resolve_paths_works_under_symlinked_data_dir_ancestor(self):
        with tempfile.TemporaryDirectory() as tmp:
            real_base = Path(tmp) / "real"
            real_base.mkdir()
            alias_base = Path(tmp) / "alias"
            alias_base.symlink_to(real_base)
            # Simulates PPT_STUDIO_DATA_DIR=/tmp/ppt-enterprise-demo on macOS
            data_dir = alias_base / "ppt-enterprise-demo"
            (data_dir / "jobs" / "j1" / "run").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"PPT_STUDIO_DATA_DIR": str(data_dir)}, clear=False):
                paths = config.resolve_paths()
            self.assertEqual(paths.DATA_DIR.resolve(), (real_base / "ppt-enterprise-demo").resolve())
            self.assertTrue(delivery.inside(paths.JOBS_DIR / "j1" / "run", paths.JOBS_DIR))

    def test_prepare_workspace_tolerates_symlinked_ancestor_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_data = base / "real_data"
            real_data.mkdir()
            alias_data = base / "alias_data"
            alias_data.symlink_to(real_data)

            # Build a minimal template inside the real data dir, referenced through alias
            tpl_dir = alias_data / "templates" / "layouts" / "demo_tpl"
            (tpl_dir / "templates").mkdir(parents=True)
            (tpl_dir / "templates" / "design_spec.md").write_text("# Spec\n", encoding="utf-8")
            (tpl_dir / "templates" / "slide_01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                '<rect width="1280" height="720" fill="#ffffff"/></svg>',
                encoding="utf-8",
            )
            # Also plant OS junk file (.DS_Store) to verify copy_directory ignores it
            (tpl_dir / "templates" / ".DS_Store").write_bytes(b"junk")

            dest = alias_data / "jobs" / "job_20261210_154100_67e6" / "run" / "skills" / "ppt-master" / "templates" / "layouts" / "demo_tpl"
            workspace.copy_directory(tpl_dir, dest)
            self.assertTrue((dest / "templates" / "design_spec.md").is_file())
            self.assertFalse((dest / "templates" / ".DS_Store").exists())
            # Must pass portable asset digest verification under symlinked ancestor
            sig = delivery.template_signature(dest)
            self.assertTrue(sig)

    def test_move_dir_atomic_falls_back_cleanly_on_exdev(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "staged_project"
            (src / "svg_output").mkdir(parents=True)
            (src / "svg_output" / "slide_01.svg").write_text("<svg/>", encoding="utf-8")
            dst = base / "published_project"

            real_rename = Path.rename
            calls = {"count": 0}

            def flaky_rename(self_path, target):
                calls["count"] += 1
                if self_path == src:
                    raise OSError(errno.EXDEV, "Cross-device link")
                return real_rename(self_path, target)

            with mock.patch.object(Path, "rename", flaky_rename):
                publication.move_dir_atomic(src, dst)

            self.assertFalse(src.exists())
            self.assertTrue((dst / "svg_output" / "slide_01.svg").is_file())
            self.assertGreaterEqual(calls["count"], 2)


class Wave2EngineRetryAndCompilerHardeningTests(unittest.TestCase):
    def test_transient_failure_classifier_retries_hiccups_and_stops_on_billing_or_quota(self):
        rt = types.SimpleNamespace(preflight=preflight)

        # Transient hiccups -> must retry
        for err in (
            {"code": "STREAM_CLOSED", "message": "connection reset by peer"},
            {"code": "EMPTY_RESPONSE", "message": "empty completion"},
            {"code": "SERVER", "message": "502 Bad Gateway"},
            {"code": "TIMEOUT", "message": "request timed out"},
            {"code": "TRANSPORT", "message": "EOF"},
            {"code": "RATE_LIMIT", "message": "429 Too Many Requests"},
            {"code": "UNKNOWN", "message": "failed to flush on a closed handle"},
        ):
            self.assertTrue(runner._is_transient_failure(rt, err), f"Expected retryable: {err}")

        # Genuine unrecoverable external causes -> must NOT retry
        for err in (
            {"code": "MISSING_CREDENTIAL", "message": "API key missing"},
            {"code": "AUTH", "message": "invalid_api_key"},
            {"code": "QUOTA", "message": "Insufficient Balance"},
            {"code": "SERVER", "message": "AccountOverdueError: account is overdue"},
            {"code": "RATE_LIMIT", "message": "您的套餐用量已达上限，请于 2026-12-10 23:00:00 后重试"},
            {"code": "RATE_LIMIT", "message": "quota limit reached", "retryAt": time.time() + 3600},
            {"code": "AccountQuotaExceeded", "message": "AccountQuotaExceeded: it will reset at 2026-12-10T23:00:00Z"},
        ):
            self.assertFalse(runner._is_transient_failure(rt, err), f"Expected fatal: {err}")

    def test_universal_extract_json_object_handles_prose_and_markdown_fences(self):
        raw = '好的，以下是完整规划：\n```json\n{"slides": [{"title": "A & B"}], "theme": "modern"}\n```\n请查收。'
        parsed = universal.extract_json_object(raw)
        self.assertEqual(parsed["theme"], "modern")
        self.assertEqual(parsed["slides"][0]["title"], "A & B")

    def test_design_system_layouts_soft_fallback_prevents_dense_text_crash(self):
        very_long_body = "这是一段用于压测的极长业务说明文本，包含大量连续细节和数据指标。" * 18
        page = {
            "page": 1,
            "layout": "pillars",
            "eyebrow": "架构压测",
            "title": "高密度业务方案与极端长度标题测试验证" * 2,
            "lead": "即使单页内容远超建议字数，编译器也应优雅压缩而不是直接抛出失败。",
            "blocks": [
                {"heading": f"模块 {i}", "body": very_long_body, "anchor": f"重点 {i}", "evidence": []}
                for i in range(1, 5)
            ],
            "takeaway": "通过自动字号缩放和软降级保障零中途失败。",
        }
        theme_key = next(iter(ds_layouts.THEMES))
        with tempfile.TemporaryDirectory() as tmp:
            svg_out = ds_layouts.compile_slide(page, theme_key, 1, Path(tmp), pm_root=config.PM_ROOT, soft=True)
        svg_bytes = svg_out if isinstance(svg_out, bytes) else svg_out.encode("utf-8")
        root = etree.fromstring(svg_bytes)
        self.assertEqual(root.tag, "{http://www.w3.org/2000/svg}svg")


class Wave3SanitizerExportAndEditorHardeningTests(unittest.TestCase):
    def test_svg_sanitizer_keeps_clean_svg_byte_identical(self):
        clean = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720">'
            b'<rect x="0" y="0" width="1280" height="720" fill="#ffffff"/>'
            b'<text x="80" y="120" font-size="36" fill="#111827">Clean Slide</text>'
            b'</svg>\n'
        )
        out, changed, warnings = svg_sanitizer.sanitize_svg_bytes(clean, aggressive=False)
        self.assertFalse(changed)
        self.assertEqual(out, clean)
        self.assertEqual(warnings, [])

    def test_svg_sanitizer_repairs_xml_control_chars_bare_amp_matrix_and_mismatched_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            (proj / "svg_output").mkdir(parents=True)
            (proj / "images").mkdir(parents=True)
            # Save a WebP payload under a .png filename (common web download corruption)
            fake_png = proj / "images" / "photo.png"
            fake_png.write_bytes(_webp_bytes())

            dirty = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                '<defs><linearGradient id="g1" gradientTransform="rotate(45)">'
                '<stop offset="0%" stop-color="#2563EB"/><stop offset="100%" stop-color="#1E40AF"/>'
                '</linearGradient></defs>'
                '<g transform="matrix(1 0 0 1 12 24)" mask="url(#m1)">'
                '<rect x="0" y="0" width="100" height="60" fill="url(#g1)"/>'
                '<text x="20" y="40" font-size="24">R&D \x07 Report</text>'
                '<image x="10" y="10" width="64" height="48" href="../images/photo.png"/>'
                '</g></svg>'
            ).encode("utf-8")

            out1, changed1, _ = svg_sanitizer.sanitize_svg_bytes(dirty, project_dir=proj, aggressive=False)
            self.assertTrue(changed1)
            text1 = out1.decode("utf-8")
            self.assertNotIn("\x07", text1)
            self.assertIn("R&amp;D", text1)
            self.assertIn('transform="translate(12 24)"', text1)
            self.assertIn("../images/photo_sanitized.png", text1)
            # Mismatched WebP-named-.png must be transcoded into a verified PNG sibling
            sanitized_png = proj / "images" / "photo_sanitized.png"
            self.assertTrue(sanitized_png.is_file())
            with Image.open(sanitized_png) as img:
                self.assertEqual(img.format, "PNG")
            etree.fromstring(out1)

            # Pass 2 (aggressive) also strips mask and gradientTransform
            out2, changed2, _ = svg_sanitizer.sanitize_svg_bytes(out1, project_dir=proj, aggressive=True)
            self.assertTrue(changed2)
            text2 = out2.decode("utf-8")
            self.assertNotIn("mask=", text2)
            self.assertNotIn("gradientTransform=", text2)
            etree.fromstring(out2)

    def test_production_lxml_heal_and_demote_handle_amp_and_extended_native_attrs(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "proj"
            svg_dir = proj / "svg_output"
            svg_dir.mkdir(parents=True)
            meta_json = json.dumps({
                "schema": "ppt-master.semantic-table.v2",
                "columns": [{"width": 200}],
                "rows": [{"cells": [{"paragraphs": [{"runs": [{"text": "R & D"}]}]}]}],
            })
            svg_path = svg_dir / "slide_01.svg"
            svg_path.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                '<g id="tbl_1" data-pptx-native="table" data-pptx-native-authority="strict" '
                'data-pptx-fallback-strategy="vector">'
                f'<metadata>{meta_json.replace("&", "&amp;")}</metadata>'
                '<rect x="40" y="80" width="400" height="200" fill="#fff"/>'
                '<text x="60" y="120" font-size="18">R&amp;D</text>'
                '</g></svg>',
                encoding="utf-8",
            )
            issues = {
                "slide_01.svg": {
                    "tbl_1": [
                        "fallback text is missing from metadata columns/rows: 'R&D'",
                        "default text color #1F2937 missing",
                    ]
                }
            }
            healed = production._heal_native_table_metadata(proj, issues)
            self.assertEqual([p.name for p in healed], ["slide_01.svg"])
            root = etree.fromstring(svg_path.read_bytes())
            meta_el = root.xpath("//*[local-name()='metadata']")[0]
            reloaded = json.loads(meta_el.text)
            self.assertEqual(reloaded["rows"][0]["cells"][0]["paragraphs"][0]["runs"][0]["text"], "R&D")
            self.assertEqual(reloaded["defaults"]["run"]["color"], "#1F2937")

            # Now demote: all data-pptx-native* & data-pptx-fallback* attrs + metadata removed cleanly
            demoted = production._demote_failed_native_markers(proj, issues)
            self.assertEqual([p.name for p in demoted], ["slide_01.svg"])
            root2 = etree.fromstring(svg_path.read_bytes())
            g = root2.xpath("//*[@id='tbl_1']")[0]
            self.assertFalse(any(k.startswith("data-pptx-native") or k.startswith("data-pptx-fallback") for k in g.attrib))
            self.assertEqual(root2.xpath("//*[local-name()='metadata']"), [])

    def test_visual_editor_affine_resize_canonical_transform_and_clippath_duplicate(self):
        svg_src = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
            '<defs><clipPath id="clip_avatar"><rect x="100" y="100" width="80" height="80" rx="40"/></clipPath></defs>'
            '<circle id="c1" cx="300" cy="200" r="40" fill="#2563EB"/>'
            '<image id="img1" x="100" y="100" width="80" height="80" '
            'href="../images/a.png" clip-path="url(#clip_avatar)"/>'
            '</svg>'
        )
        tree = etree.fromstring(svg_src.encode("utf-8"))
        id_map = visual_editor.assign_edit_ids(tree)
        circle_id = next(eid for eid, node in id_map.items() if node.get("id") == "c1")
        image_id = next(eid for eid, node in id_map.items() if node.get("id") == "img1")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ops = [
                {"type": "resize", "target": circle_id, "sx": 1.5, "sy": 1.5, "ax": 260, "ay": 160, "dx": 0, "dy": 0},
                {"type": "duplicate", "target": image_id, "newId": "_dup_1", "dx": 30, "dy": 20},
            ]
            visual_editor._apply_slide_ops(
                tree, ops, jobs_dir=base, pid="p1", project_dir=base, scripts_dir=None, native=False
            )
            circle = tree.xpath("//*[@id='c1']")[0]
            tf = circle.get("transform") or ""
            self.assertNotIn("matrix(", tf)
            self.assertIn("scale(", tf)

            dup = tree.xpath("//*[@data-edit-id='_dup_1']")[0]
            dup_clip = dup.get("clip-path") or ""
            self.assertNotEqual(dup_clip, "url(#clip_avatar)")
            self.assertTrue(dup_clip.startswith("url(#clip_avatar_"))
            new_clip_id = dup_clip[len("url(#"):-1]
            self.assertEqual(len(tree.xpath(f"//*[local-name()='clipPath' and @id='{new_clip_id}']")), 1)

    def test_reconstruction_normalizes_commas_and_case(self):
        missing = reconstruction.find_missing_text(
            ["Revenue reached 1,234,500 USD", "Q4 AI Platform"],
            ["REVENUE REACHED 1234500 usd", "q4 ai platform"],
        )
        self.assertEqual(missing, [])

    def test_postprocess_visual_edit_passes_force_quick_to_reexport(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "proj"
            (project / "svg_output").mkdir(parents=True)
            (project / "svg_output" / "slide_01.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                '<rect width="1280" height="720" fill="#ffffff"/></svg>',
                encoding="utf-8",
            )
            (project / "spec_lock.md").write_text("# standard deck lock\n", encoding="utf-8")
            observed = {}

            def fake_finish(job, proj, python, scripts, run_tool, **kwargs):
                observed["profile"] = job.get("profile")
                return proj / "proj.pptx"

            with mock.patch.object(production, "finish", side_effect=fake_finish):
                postprocess.reexport(
                    {"profile": "standard", "options": {}},
                    project,
                    "python3",
                    Path(tmp),
                    lambda *a, **kw: None,
                    force_quick=True,
                )
            self.assertEqual(observed["profile"], "quick")


class Wave4BackendResilienceHardeningTests(unittest.TestCase):
    def test_store_retries_transient_sqlite_busy_and_excludes_orphaned_usage(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "studio.db"
            with mock.patch.object(store_mod, "DB_PATH", db_path):
                store_mod.all_jobs()

                real_connect = store_mod._connect
                attempts = {"n": 0}

                class BusyTwiceConn:
                    def __init__(self, inner):
                        self._inner = inner

                    def execute(self, sql, *args, **kwargs):
                        if sql == "BEGIN IMMEDIATE" and attempts["n"] < 2:
                            attempts["n"] += 1
                            raise sqlite3.OperationalError("database is locked")
                        return self._inner.execute(sql, *args, **kwargs)

                    def __getattr__(self, name):
                        return getattr(self._inner, name)

                    def __enter__(self):
                        return self

                    def __exit__(self, *exc):
                        return self._inner.__exit__(*exc)

                with mock.patch.object(store_mod, "_connect", side_effect=lambda: BusyTwiceConn(real_connect())):
                    store_mod.upsert({
                        "id": "job_20261210_120000_aaaa", "state": "queued", "created": 100.0, "updated": 100.0
                    })

                self.assertEqual(attempts["n"], 2)
                loaded = store_mod.get("job_20261210_120000_aaaa")
                self.assertIsNotNone(loaded)
                self.assertEqual(loaded["state"], "queued")

                # Orphaned usage rows must NOT consume daily employee quota
                store_mod.record_usage("u1", "job_1", mode="dialog", model="kimi", state="done", day_key="2026-12-10", created=10.0)
                store_mod.record_usage("u1", "job_2", mode="dialog", model="kimi", state="orphaned", day_key="2026-12-10", created=11.0)
                store_mod.record_usage("u1", "job_3", mode="dialog", model="kimi", state="running", day_key="2026-12-10", created=12.0)
                self.assertEqual(store_mod.count_user_daily_usage("u1", "2026-12-10"), 2)

    def test_jobqueue_invokes_on_crash_and_keeps_dispatcher_alive(self):
        crashed = []
        done = threading.Event()
        ran = []

        def runner_fn(jid):
            if jid == "bad_job":
                raise RuntimeError("simulated uncaught bug")
            ran.append(jid)
            done.set()

        q = jobqueue.JobQueue(runner_fn, max_concurrent=1, on_crash=lambda jid, exc: crashed.append((jid, str(exc))))
        q.start()
        try:
            self.assertTrue(q.submit("bad_job"))
            self.assertTrue(q.submit("good_job"))
            self.assertTrue(done.wait(timeout=5.0))
            self.assertEqual(ran, ["good_job"])
            self.assertEqual(crashed, [("bad_job", "simulated uncaught bug")])
            self.assertTrue(q.stats()["alive"])
        finally:
            q.stop()

    def test_auth_parse_cookie_tolerates_corporate_utf8_and_spaces(self):
        header = f"corp_tag=部门 名称; bad token=1; {auth._COOKIE_NAME}=abc.def; trailing=ok"
        self.assertEqual(auth.parse_cookie(header), "abc.def")

    def test_enterprise_source_page_auth_and_json_500_safety_net(self):
        import server

        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            with mock.patch.dict(
                os.environ,
                {
                    "PPT_STUDIO_DATA_DIR": str(data_dir),
                    "PPT_STUDIO_AUTH_MODE": "mock",
                    "PPT_STUDIO_ADMINS": "admin_u",
                },
                clear=False,
            ):
                server.init_runtime()
                httpd = server.StudioHTTPServer(("127.0.0.1", 0), server.Handler)
                port = httpd.server_port
                thread = threading.Thread(target=httpd.serve_forever, daemon=True)
                thread.start()
                try:
                    def login_cookie(userid):
                        req = urllib.request.Request(
                            f"http://127.0.0.1:{port}/auth/mock/login",
                            data=json.dumps({"userid": userid, "name": userid}).encode("utf-8"),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=5) as resp:
                            cookie = resp.headers.get("Set-Cookie", "").split(";", 1)[0]
                        return cookie

                    owner_cookie = login_cookie("alice")
                    other_cookie = login_cookie("bob")

                    # 1. /api/me must expose engine.available
                    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/me", headers={"Cookie": owner_cookie})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        me = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("engine", me)
                    self.assertIn("available", me["engine"])

                    # 2. Seed an image-mode job owned by alice with a valid upload
                    img_path = server.INPUTS / "alice_slide.png"
                    img_path.parent.mkdir(parents=True, exist_ok=True)
                    png = _png_bytes()
                    img_path.write_bytes(png)
                    rel = os.path.relpath(img_path, server.PM_ROOT)
                    jid = "job_20261210_160000_beef"
                    job = {
                        "id": jid,
                        "mode": "image",
                        "state": "running",
                        "ownerId": "alice",
                        "sources": [rel],
                        "created": time.time(),
                        "updated": time.time(),
                    }
                    with server.JOBS_LOCK:
                        server.JOBS_STATE[jid] = job
                        server.store.upsert(job)

                    # Owner gets 200 + PNG bytes
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/jobs/{jid}/source-page/0",
                        headers={"Cookie": owner_cookie},
                    )
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        self.assertEqual(resp.status, 200)
                        self.assertEqual(resp.read(), png)

                    # Another employee gets 403
                    req_other = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/jobs/{jid}/source-page/0",
                        headers={"Cookie": other_cookie},
                    )
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        urllib.request.urlopen(req_other, timeout=5)
                    self.assertEqual(ctx.exception.code, 403)

                    # 3. Unhandled internal error on a route returns JSON 500 instead of dropping socket
                    with mock.patch.object(server, "list_projects", side_effect=RuntimeError("boom")):
                        req_boom = urllib.request.Request(
                            f"http://127.0.0.1:{port}/api/projects",
                            headers={"Cookie": owner_cookie},
                        )
                        with self.assertRaises(urllib.error.HTTPError) as ctx500:
                            urllib.request.urlopen(req_boom, timeout=5)
                        self.assertEqual(ctx500.exception.code, 500)
                        payload = json.loads(ctx500.exception.read().decode("utf-8"))
                        self.assertEqual(payload["error"]["code"], "internal")
                finally:
                    httpd.shutdown()
                    httpd.server_close()
                    server.stop_runtime()


if __name__ == "__main__":
    unittest.main()
