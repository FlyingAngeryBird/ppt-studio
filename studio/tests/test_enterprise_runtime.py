"""Exercise enterprise HTTP and service boundaries without opening sockets."""

import io
import json
import os
import secrets
import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPResponse
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlencode, urlsplit
from unittest.mock import Mock, patch

from studio.tests._p0_harness import P0Harness
from studio.tests.test_enterprise_foundation import TemporaryStore

import server


class MemoryConnection:
    def __init__(self, request):
        self.request = request
        self.response = io.BytesIO()

    def makefile(self, _mode, _buffering=-1):
        return io.BytesIO(self.request)

    def sendall(self, data):
        self.response.write(data)


class EnterpriseRuntimeTest(TemporaryStore):
    create_deck = P0Harness.create_deck
    register_kind = P0Harness.register_kind

    def setUp(self):
        super().setUp()
        self.s = server
        self.root = self.db_path.parent.resolve()
        self.env = {
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_SESSION_SECRET": secrets.token_hex(32),
            "PPT_STUDIO_ADMINS": "manager",
            "PPT_STUDIO_USER_MAX_CONCURRENT_PROD": "0",
            "PPT_STUDIO_USER_MAX_CONCURRENT_PLAN": "0",
            "PPT_STUDIO_DAILY_LIMIT": "0",
        }
        self.enterContext(patch.dict(os.environ, self.env, clear=True))
        self.enterContext(patch.multiple(
            server, ROOT=self.root, PM_ROOT=self.root, JOBS=self.root / "jobs",
            PROJECTS=self.root / "projects", TEMPLATES=self.root / "templates",
            INPUTS=self.root / "uploads", JOBS_STATE={}, JOBS_SUBS={}, CANCEL_EVENTS={},
            DRAINING=False, DRAIN_REASON="", SHUTTING_DOWN=False, STORAGE="sqlite",
            _WECOM_CLIENT=None, QUEUE=server.JobQueue(Mock(), 1, 1),
        ))
        server.PROJECTS.mkdir()
        self.enterContext(patch.object(server, "_model_quota", return_value=None))
        self.notify_terminal = server._notify_job_terminal
        self.notify = self.enterContext(patch.object(server, "_notify_job_terminal"))
        self.person = {name: self.login_fixture(name) for name in ("alice", "bob", "manager")}

    def login_fixture(self, name):
        actor, value, _ = server.auth.create_login_session(
            name, name=name.title(), db_path=self.db_path, store_module=server.store,
        )
        return {"Cookie": f"ppt_session={value}", "X-CSRF-Token": actor.csrf_token}

    def request(self, path, method="GET", data=None, *, user=None, headers=None, remote="192.0.2.10"):
        request_headers = {"Host": "studio.example.test", "Connection": "close"}
        if user:
            request_headers.update(self.person[user])
        if isinstance(data, dict):
            request_headers["Content-Type"] = "application/json"
            data = json.dumps(data).encode()
        if headers:
            request_headers.update(headers)
        data = data or b""
        request_headers["Content-Length"] = str(len(data))
        request = f"{method} {path} HTTP/1.1\r\n"
        request += "".join(f"{key}: {value}\r\n" for key, value in request_headers.items())
        connection = MemoryConnection((request + "\r\n").encode("ascii") + data)
        server.Handler(connection, (remote, 12345), object())
        response = HTTPResponse(MemoryConnection(connection.response.getvalue()), method=method)
        response.begin()
        body = response.read()
        if response.headers.get_content_type() == "application/json":
            body = json.loads(body)
        return response.status, body, response.headers

    def api(self, path, method="GET", data=None, **kwargs):
        code, body, _ = self.request(path, method, data, **kwargs)
        return code, body

    def submit(self, user="alice", **kwargs):
        code, body = self.api("/api/jobs", "POST", {"prompt": "Make a deck", **kwargs}, user=user)
        self.assertEqual(code, 201, body)
        return body["id"]

    @staticmethod
    def cookie(headers, name):
        cookies = SimpleCookie()
        for header in headers.get_all("Set-Cookie", []):
            cookies.load(header)
        return cookies[name]

    def test_gates_local_compatibility_and_webview_asset_version(self):
        self.assertEqual(self.request("/")[2]["Location"], "/login?next=%2F")
        self.assertEqual(self.api("/api/jobs")[1]["error"]["loginUrl"], "/login")
        self.assertEqual(self.api("/static/js/app.js")[0], 401)
        with patch.object(server, "ASSET_VERSION", "release + 2"):
            for path in ("/", "/index.html"):
                status, body, headers = self.request(path, user="alice")
                self.assertEqual(status, 200)
                self.assertIn(b"/static/v/release%20%2B%202/js/app.js", body)
                self.assertIn(b"/static/v/release%20%2B%202/styles/base.css", body)
                self.assertEqual(len(body), int(headers["Content-Length"]))
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["X-Frame-Options"], "SAMEORIGIN")
            self.assertEqual(self.api("/static/v/release%20%2B%202/js/app.js", user="alice")[0], 200)
            self.assertEqual(self.api("/static/v/release%20%2B%202/js/create.js", user="alice")[0], 200)
            self.assertEqual(self.api("/static/v/../js/app.js", user="alice")[0], 403)
            with patch.dict(os.environ, {"PPT_STUDIO_AUTH_MODE": "local"}):
                self.assertEqual(self.api("/auth/mock/login", "POST", {"userid": "alice"})[0], 404)
                _, body, headers = self.request("/")
                self.assertEqual(body, (server.WEB_DIR / "index.html").read_bytes())
                self.assertEqual(headers["Cache-Control"], "no-cache")
                self.assertEqual(server.create_job({"prompt": "local"})["ownerId"], "")

    def test_mock_login_csrf_logout_and_internal_routes(self):
        status, body, headers = self.request("/auth/mock/login", "POST", {"userid": "alice"})
        self.assertEqual(status, 200)
        cookie = self.cookie(headers, "ppt_session")
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(self.api("/api/me", headers={"Cookie": f"ppt_session={cookie.value}"})[1]["userid"], "alice")
        form = {"Content-Type": "application/x-www-form-urlencoded"}
        status, _, headers = self.request("/auth/mock/login", "POST", b"userid=bob&next=%2F%2Fevil.test", headers=form)
        self.assertEqual((status, headers["Location"]), (302, "/"))
        self.assertEqual(self.api("/auth/mock/login", "POST", {"userid": "alice"},
                                  headers={"Origin": "https://cross-origin.test"})[0], 403)
        self.assertEqual(self.api("/api/jobs", "POST", {"prompt": "x"})[0], 401)
        code, body = self.api("/api/jobs", "POST", {"prompt": "x"}, user="alice", headers={"X-CSRF-Token": ""})
        self.assertEqual((code, body["error"]["code"]), (403, "csrf_failed"))
        self.assertEqual(self.api("/auth/logout", "POST", user="alice", headers={"X-CSRF-Token": ""})[0], 403)
        self.assertEqual(self.api("/api/health", user="alice")[0], 403)
        with patch.object(server.Handler, "_health", autospec=True,
                          side_effect=lambda handler: handler._json(200, {"ok": True})) as health:
            self.assertEqual(self.api("/api/health", user="manager")[0], 200)
            self.assertEqual(self.api("/api/health", remote="127.0.0.1", headers={"Host": "localhost"})[0], 200)
            self.assertEqual(health.call_count, 2)
        path = "/api/render/unknown/view/index"
        self.assertEqual(self.api(path, user="manager")[0], 403)
        self.assertEqual(self.api(path, remote="127.0.0.1", headers={"Host": "localhost", "X-Forwarded-For": ""})[0], 403)
        self.assertEqual(self.api(path, remote="127.0.0.1")[0], 403)
        self.assertEqual(self.api(path, remote="127.0.0.1", headers={"Host": "127.0.0.1:7900"})[0], 404)
        status, _, headers = self.request("/auth/logout", "POST", user="alice")
        self.assertEqual((status, self.cookie(headers, "ppt_session")["max-age"]), (204, "0"))
        self.assertEqual(self.api("/api/me", user="alice")[0], 401)
        actions = [entry["action"] for entry in server.store.list_audit()]
        self.assertTrue({"mock_login", "logout", "csrf_failed", "render_denied"} <= set(actions))

    def test_wecom_login_is_browser_bound_one_time_and_fail_closed(self):
        settings = {
            "PPT_STUDIO_AUTH_MODE": "wecom", "PPT_STUDIO_BASE_URL": "https://studio.example.test",
            "WECOM_CORP_ID": "corp-fixture", "WECOM_AGENT_ID": "1001", "WECOM_SECRET": secrets.token_hex(16),
            "WECOM_VERIFY_FILE_NAME": "WW_verify_fixture.txt", "WECOM_VERIFY_FILE_CONTENT": "fixture proof",
        }
        with patch.dict(os.environ, settings):
            self.assertEqual(self.api("/WW_verify_fixture.txt"), (200, b"fixture proof"))
            self.assertEqual(self.api("/api/me", user="alice")[0], 401)
            ua = {"User-Agent": "WXWork/4.0"}
            self.assertIn("/auth/wecom/login?", self.request("/", headers=ua)[2]["Location"])
            self.assertEqual(self.request("/login", headers=ua)[0], 302)
            with patch.object(server.store, "create_oauth_state", wraps=server.store.create_oauth_state) as save:
                status, body = self.api("/login?error", headers=ua)
                self.assertEqual(status, 200)
                self.assertIn(b"mode=qr", body)
                save.assert_not_called()
            client = server._wecom_client()
            self.assertIs(client, server._wecom_client())
            with patch.dict(os.environ, {"WECOM_AGENT_ID": "1002"}):
                self.assertIsNot(client, server._wecom_client())
            client = server._wecom_client()

            def begin(mode, next_path="/#works"):
                status, _, headers = self.request(
                    "/auth/wecom/login?" + urlencode({"mode": mode, "next": next_path}), headers=ua)
                self.assertEqual(status, 302)
                cookie = self.cookie(headers, "ppt_oauth")
                self.assertTrue(cookie["secure"])
                location = urlsplit(headers["Location"])
                state = parse_qs(location.query)["state"][0]
                return location.hostname, f"/auth/wecom/callback?code=test-code&state={state}", {
                    "Cookie": f"ppt_oauth={cookie.value}",
                }

            host, callback, browser = begin("qr")
            self.assertEqual(host, "login.work.weixin.qq.com")
            with (patch.object(client, "exchange_code", return_value="employee") as exchange,
                  patch.object(client, "get_user_detail", return_value={"name": "Employee", "department": "2", "avatar": ""})):
                self.assertEqual(self.api(callback)[0], 400)
                exchange.assert_not_called()
                status, _, headers = self.request(callback, headers=browser)
                self.assertEqual((status, headers["Location"]), (302, "/#works"))
                cookie = self.cookie(headers, "ppt_session")
                self.assertTrue(cookie["secure"])
                self.assertEqual(self.api("/api/me", headers={"Cookie": f"ppt_session={cookie.value}"})[1]["name"], "Employee")
                self.assertEqual(self.api(callback, headers=browser)[0], 400)
                exchange.assert_called_once_with("test-code")
            host, callback, browser = begin("oauth", "//evil.test")
            self.assertEqual(host, "open.weixin.qq.com")
            with patch.object(client, "exchange_code", side_effect=server.wecom.WeComError("external_user_denied", "Internal only")):
                status, body, headers = self.request(callback, headers=browser)
                self.assertEqual(status, 403)
                self.assertIn(b"Internal only", body)
                self.assertIsNone(headers.get("Set-Cookie"))

    def test_job_lists_details_sse_cancel_retry_delete_and_dialog(self):
        alice = self.submit()
        bob = self.submit("bob")
        legacy = dict(server.JOBS_STATE[bob], id="job_legacy", ownerId="")
        server.JOBS_STATE["job_legacy"] = legacy
        for route in ("/api/jobs", "/api/tasks"):
            for user, scope, job_ids in (
                ("alice", "all", {alice}), ("manager", "mine", set()), ("manager", "all", {alice, bob, "job_legacy"}),
            ):
                code, payload = self.api(f"{route}?scope={scope}", user=user)
                self.assertEqual(code, 200)
                self.assertEqual({job["id"] for job in payload["items"]}, job_ids)
                if "counts" in payload:
                    self.assertEqual(payload["counts"]["all"], len(job_ids))
        for suffix in ("", "/artifacts", "/events"):
            self.assertEqual(self.api(f"/api/jobs/{alice}{suffix}", user="bob")[0], 403)
        for action in ("cancel", "retry"):
            self.assertEqual(self.api(f"/api/jobs/{alice}/{action}", "POST", user="bob")[0], 403)
        self.assertEqual(self.api(f"/api/jobs/{alice}", "DELETE", user="bob")[0], 403)
        self.assertEqual(self.api("/api/jobs/job_legacy", user="alice")[0], 403)
        self.assertEqual(self.api("/api/jobs/unknown", user="bob")[0], 404)
        self.assertEqual(self.api(f"/api/jobs/{alice}/cancel", "POST", user="alice")[0], 202)
        self.assertIn(b'"state": "cancelled"', self.api(f"/api/jobs/{alice}/events", user="alice")[1])
        code, body = self.api(f"/api/jobs/{alice}/retry", "POST", user="alice")
        self.assertEqual(code, 201)
        self.assertEqual(server.store.get(body["id"])["ownerId"], "alice")
        self.assertEqual(self.api(f"/api/jobs/{alice}", "DELETE", user="alice")[0], 204)
        self.assertEqual(server.store.list_audit()[0]["action"], "job_delete")

        code, job = self.api("/api/agent-turns", "POST", {"action": "message", "text": "Plan", "settings": {}}, user="alice")
        self.assertEqual(code, 201)
        jid = job["id"]
        self.assertEqual(self.api("/api/conversations?scope=all", user="bob")[1]["items"], [])
        edits = {"previous": jid, "confirmed": {"chartEdits": [{"page": 1, "series": 0, "index": 0, "value": 1}]}}
        for extra in ({}, {"previewPage": 1}):
            self.assertEqual(self.api("/api/blueprint-preview", "POST", {**edits, **extra}, user="bob")[0], 403)
            for action in ("open", "preview", "copy"):
                self.assertEqual(self.api(f"/api/jobs/{jid}/draft", "POST", {"action": action, **extra}, user="bob")[0], 403)
        self.assertEqual(self.api("/api/blueprint-preview", "POST", edits, user="alice",
                                  headers={"X-CSRF-Token": ""})[0], 403)
        self.assertEqual(self.api("/api/conversations?scope=all", user="manager")[1]["items"][0]["id"], jid)
        self.assertEqual(self.api(f"/api/conversations/{jid}", user="bob")[0], 403)
        followup = {"previous": jid, "action": "message", "text": "Refine"}
        self.assertEqual(self.api("/api/agent-turns", "POST", followup, user="bob")[0], 403)
        server._publish(jid, {"state": "done", "message": "Ready", "sessionId": "test-session"})
        code, turn = self.api("/api/agent-turns", "POST", followup, user="alice")
        self.assertEqual(code, 201, turn)
        self.assertEqual(turn["ownerId"], "alice")
        self.assertEqual(server.store.get(jid)["nextTurn"], turn["id"])

    def test_upload_ownership_in_preview_and_submissions(self):
        code, upload = self.api("/api/uploads?name=private.pptx", "POST", b"fixture", user="alice")
        self.assertEqual(code, 201)
        rel = upload["path"]
        self.assertEqual(server.store.upload_record(rel)["ownerId"], "alice")
        source = server.PM_ROOT / rel
        cache = source.parent / (".studio-preview-" + source.name)
        cache.mkdir()
        (cache / "slide_1.svg").write_text("<svg/>")
        for suffix in ("", "/1"):
            path = "/api/uploads/preview" + suffix + "?" + urlencode({"path": rel})
            self.assertEqual(self.api(path, user="alice")[0], 200)
            self.assertEqual(self.api(path, user="bob")[0], 403)
            self.assertEqual(self.api(path, user="manager")[0], 200)
        payload = {"prompt": "Refine", "mode": "edit", "sources": [rel], "ownerId": "alice"}
        self.assertEqual(self.api("/api/jobs", "POST", payload, user="bob")[0], 403)
        self.assertEqual(self.api("/api/jobs", "POST", payload, user="alice")[0], 201)
        payload["sources"] = ["uploads/unregistered.pptx"]
        self.assertEqual(self.api("/api/jobs", "POST", payload, user="bob")[0], 403)

    def test_project_and_editor_boundaries_and_postprocess_ledger(self):
        pptx = self.create_deck("alice-deck", "Private slide")
        job = {"id": "origin", "ownerId": "alice", "ownerName": "Alice", "mode": "dialog", "created": 1}
        server._write_project_meta("alice-deck", job=job)
        self.create_deck("legacy-deck", "Legacy")
        project = "/api/projects/alice-deck"
        for suffix in ("", "/notes", "/slides/0/text", "/export/pdf", "/export/png", "/editor/session", "/editor/images/token"):
            self.assertEqual(self.api(project + suffix, user="bob")[0], 403, suffix)
        for suffix, data in (("/postprocess", {}), ("/editor/images?name=image.png", b"x"), ("/rename", {"title": "x"})):
            self.assertEqual(self.api(project + suffix, "POST", data, user="bob")[0], 403)
        self.assertEqual(self.api(project, "DELETE", user="bob")[0], 403)
        self.assertEqual(self.api("/api/projects/legacy-deck", user="alice")[0], 403)
        self.assertEqual(self.api("/api/projects?scope=all", user="bob")[1]["items"], [])
        self.assertEqual(len(self.api("/api/projects?scope=all", user="manager")[1]["items"]), 2)
        _, work = self.api(project, user="alice")
        self.assertEqual(work["ownerId"], "alice")
        self.assertEqual(self.api(project + "/editor/session", user="alice")[0], 200)
        for path, rel in (("/api/file", pptx), ("/api/slide-preview", work["slidePaths"][0])):
            url = path + "?" + urlencode({"path": rel})
            self.assertEqual(self.request(url, user="alice")[2]["Cache-Control"], "no-store")
            self.assertIn(self.api(url, user="bob")[0], (403, 404))

        with patch.dict(os.environ, {"PPT_STUDIO_DAILY_LIMIT": "1", "PPT_STUDIO_USER_MAX_CONCURRENT_PROD": "1"}):
            jobid = self.submit()
            payload = {"pptx": pptx, "action": "narration"}
            with patch.object(server, "_capabilities", return_value={"narration": {"edge": True}}):
                status, body = self.api(project + "/postprocess", "POST", payload, user="alice")
                self.assertEqual((status, body["error"]["code"]), (429, "user_concurrency_limit"))
                server._publish(jobid, {"state": "failed"})
                status, body = self.api(project + "/postprocess", "POST", payload, user="alice")
                self.assertEqual(status, 201, body)
                self.assertEqual(body["ownerName"], "Alice")
                self.assertEqual(server.store.count_user_daily_usage("alice", server.auth.beijing_day_key(),
                                                                      kinds=("postprocess",)), 1)
                server._publish(body["id"], server.cancelled())
            redo = {"pptx": pptx, "action": "redo", "page": 0, "instruction": "Update"}
            status, body = self.api(project + "/postprocess", "POST", redo, user="alice")
            self.assertEqual((status, body["error"]["code"]), (429, "daily_quota_exceeded"))
        self.assertEqual(self.api(project, "DELETE", user="alice")[0], 204)
        self.assertEqual(server.store.list_audit()[0]["action"], "project_delete")

    def test_extracted_template_defaults_private_and_admin_visibility(self):
        jid = self.submit(mode="extract", sources=[self.upload_image()])
        job = server.JOBS_STATE[jid]
        tid = job["templateId"]
        rel = self.register_kind("decks", tid, "deck")
        spec = server.PM_ROOT / rel / "templates/design_spec.md"
        spec.write_text(f"---\nkind: deck\ndeck_id: {tid}\n---\n")
        result = {"artifacts": {"templates": [rel]}}
        record = server._commit_for(job, result)
        server._publish(jid, server._complete({**job, "commit": record}) | {"commit": record})
        owner_catalog = self.api("/api/templates", user="alice")[1]["items"]
        self.assertEqual([(t["id"], t["visibility"], t["ownerId"]) for t in owner_catalog], [(tid, "private", "alice")])
        self.assertEqual(self.api("/api/templates", user="bob")[1]["items"], [])
        preview = "/api/preview?" + urlencode({"path": owner_catalog[0]["cover"]})
        self.assertEqual(self.api(preview, user="alice")[0], 200)
        self.assertEqual(self.api(preview, user="bob")[0], 404)
        self.assertEqual(self.api("/api/jobs", "POST", {"prompt": "Apply template", "template": rel}, user="bob")[0], 403)
        visibility = f"/api/admin/templates/{tid}/visibility"
        self.assertEqual(self.api(visibility, "POST", {"visibility": "public"}, user="alice")[0], 403)
        self.assertEqual(self.api(visibility, "POST", {"visibility": "public"}, user="manager")[0], 200)
        self.assertEqual(self.api(preview, user="bob")[0], 200)
        self.assertEqual(self.api("/api/jobs", "POST", {"prompt": "Apply template", "template": rel}, user="bob")[0], 201)
        server._complete({**job, "commit": record})
        self.assertEqual(server.store.get_template_acl(tid)["visibility"], "public")

    def test_staged_project_cannot_supply_ownership_or_delivery_metadata(self):
        jid = self.submit()
        job = server.JOBS_STATE[jid]
        base = server._staged_workspace(job) / "projects"
        pptx = self.create_deck(job["workspace"], "Queued slide", base=base)
        hashes = server.delivery.presentation(server.ROOT, job["workspace"], pptx, base)["hashes"]
        release = server._release_intent(job, {"staged": True, "artifacts": {"pptx": pptx}, "hashes": hashes})
        meta = base / job["workspace"] / server.PROJECT_META
        meta.write_text(json.dumps({"ownerId": "bob", "previousExports": ["projects/elsewhere/result.pptx"]}))
        with self.assertRaisesRegex(ValueError, "服务端保留"):
            server._complete({**job, **release})
        self.assertEqual(self.api("/api/projects", user="bob")[1]["items"], [])
        meta.unlink()
        (meta.parent / ".studio-delivery").touch()  # The host may have written it before a restart.
        server._publish(jid, release)
        completed = server._complete(server.JOBS_STATE[jid])
        server._publish(jid, {**completed, "ownerId": "bob", "ownerName": "Bob"})
        self.assertEqual(server.store.get(jid)["ownerId"], "alice")
        self.assertEqual(self.api("/api/projects", user="alice")[1]["items"][0]["ownerId"], "alice")
        self.assertEqual(self.api("/api/projects", user="bob")[1]["items"], [])

    def upload_image(self):
        code, body = self.api("/api/uploads?name=fixture.png", "POST", b"fixture", user="alice")
        self.assertEqual(code, 201)
        return body["path"]

    def test_default_daily_five_is_per_member_and_resets(self):
        os.environ.pop("PPT_STUDIO_DAILY_LIMIT")
        jobs = [self.submit() for _ in range(5)]
        quota = self.api("/api/me", user="alice")[1]["quota"]
        self.assertEqual((quota["dailyUsed"], quota["dailyLimit"], quota["dailyRemaining"]), (5, 5, 0))
        status, body = self.api("/api/jobs", "POST", {"prompt": "Sixth"}, user="alice")
        self.assertEqual((status, body["error"]["code"]), (429, "daily_quota_exceeded"))
        self.submit(user="bob")
        self.assertEqual(self.api("/api/me", user="bob")[1]["quota"]["dailyRemaining"], 4)
        self.assertEqual(self.api(f"/api/jobs/{jobs[0]}/cancel", "POST", user="alice")[0], 202)
        self.submit()
        with patch.object(server.auth, "beijing_day_key", return_value="2099-01-01"):
            self.assertEqual(self.api("/api/me", user="alice")[1]["quota"]["dailyRemaining"], 5)
            self.submit()

    def test_concurrent_quota_and_drain_keep_existing_queue(self):
        with patch.dict(os.environ, {"PPT_STUDIO_USER_MAX_CONCURRENT_PROD": "1",
                                     "PPT_STUDIO_USER_MAX_CONCURRENT_PLAN": "1", "PPT_STUDIO_DAILY_LIMIT": "1"}):
            actor = server.auth.Actor("alice", "Alice", "", "", "member", "mock")
            start = threading.Barrier(2)

            def submit():
                start.wait(timeout=2)
                try:
                    return server.create_job({"prompt": "Concurrent"}, actor=actor)["id"]
                except server.APIError as exc:
                    return exc.code

            with ThreadPoolExecutor(max_workers=2) as pool:
                submitted = [pool.submit(submit) for _ in range(2)]
                accepted = [result.result(timeout=3) for result in submitted]
            self.assertIn("user_concurrency_limit", accepted)
            jid = next(value for value in accepted if value.startswith("job_"))
            plan = {"action": "message", "text": "Plan", "settings": {}}
            self.assertEqual(self.api("/api/agent-turns", "POST", plan, user="alice")[0], 201)
            self.assertEqual(self.api("/api/agent-turns", "POST", plan, user="alice")[1]["error"]["code"], "user_concurrency_limit")
            self.assertEqual(self.api("/api/admin/status", user="alice")[0], 403)
            status, snapshot = self.api("/api/admin/drain", "POST", {"draining": True, "reason": "Deploy"}, user="manager")
            self.assertEqual(status, 200)
            self.assertEqual(snapshot["queue"]["pending"], 2)
            health = self.api("/api/health", remote="127.0.0.1", headers={"Host": "localhost"})[1]
            self.assertTrue(health["draining"])
            self.assertEqual(health["queue"]["pending"], 2)
            self.assertNotIn("drainReason", health)
            for user in ("alice", "manager"):
                status, body = self.api("/api/jobs", "POST", {"prompt": "During deploy"}, user=user)
                self.assertEqual((status, body["error"]["code"], body["error"]["message"]), (503, "service_draining", "Deploy"))
            self.assertEqual(self.api("/api/agent-turns", "POST", plan, user="alice")[0], 503)
            self.assertEqual(self.api("/api/projects/unknown/postprocess", "POST", {}, user="alice")[0], 503)
            self.assertEqual(self.api(f"/api/jobs/{jid}/cancel", "POST", user="alice")[0], 202)
            self.assertEqual(self.api("/api/admin/drain", "POST", {"draining": False}, user="manager")[0], 200)
            new = self.submit()
            server._publish(new, {"state": "failed"})
            self.assertEqual(self.api("/api/jobs", "POST", {"prompt": "Exhausted"}, user="alice")[1]["error"]["code"],
                             "daily_quota_exceeded")
            quota = self.api("/api/me", user="alice")[1]["quota"]
            self.assertEqual((quota["activePlanning"], quota["activeProduction"], quota["dailyRemaining"]), (1, 0, 0))
            self.assertEqual(self.api("/api/admin/usage?days=1", user="manager")[1]["total"], 3)
            self.assertEqual(self.api("/api/admin/audit?limit=1", user="manager")[1]["items"][0]["action"], "admin_drain")

    def test_submission_rolls_back_when_usage_write_fails(self):
        server.store.writable()
        with sqlite3.connect(self.db_path) as db:
            db.execute("""CREATE TRIGGER reject_usage BEFORE INSERT ON usage_ledger
                          BEGIN SELECT RAISE(ABORT, 'fixture'); END""")
        with self.assertLogs(level="ERROR"):
            status, body = self.api("/api/jobs", "POST", {"prompt": "Test rollback"}, user="alice")
        self.assertEqual((status, body["error"]["code"]), (503, "storage_unavailable"))
        self.assertEqual(server.store.count(), 0)
        self.assertEqual(server.JOBS_STATE, {})
        self.assertEqual(server.QUEUE.stats()["pending"], 0)

    def test_queue_limits_and_terminal_notification_routes(self):
        with patch.dict(os.environ, {"PPT_STUDIO_CONCURRENCY": "3", "PPT_STUDIO_PLAN_CONCURRENCY": "4"}):
            server.DRAINING, server.DRAIN_REASON = True, "Deploy"
            with patch.object(server.JobQueue, "start") as start:
                status = server.init_runtime()
                start.assert_called_once()
            self.assertEqual((server.DRAINING, server.DRAIN_REASON), (False, ""))
            lanes = status["queue"]["lanes"]
            self.assertEqual((lanes["production"]["maxConcurrent"], lanes["planning"]["maxConcurrent"]), (3, 4))
            self.assertEqual(server.JobQueue(Mock(), 0, -1).stats()["maxConcurrent"], 2)

        signal = threading.Event()
        jobid = self.submit()
        self.notify.side_effect = lambda job: signal.set()
        server._publish(jobid, {"state": "failed"})
        self.assertTrue(signal.wait(timeout=2))
        server._publish(jobid, {"stage": "Updated"})
        self.notify.assert_called_once()
        cfg = server.wecom.WeComConfig(base_url="https://studio.example.test", notify_enabled=True)
        client = Mock(config=cfg, configured=True)
        with patch.object(server, "_wecom_client", return_value=client):
            for state, phase in (("done", "produce"), ("failed", None), ("done", "goal"), ("cancelled", None)):
                self.notify_terminal({"state": state, "agentPhase": phase, "ownerId": "alice", "title": "A & B"})
        self.assertEqual([call.args[3] for call in client.send_textcard_async.call_args_list],
                         ["https://studio.example.test/#works", "https://studio.example.test/#tasks"])

    def test_drain_allows_accepted_jobs_to_fill_both_lanes(self):
        started, released = threading.Event(), threading.Event()
        observed = set()
        observed_lock = threading.Lock()

        def runner(job_id):
            with observed_lock:
                observed.add(job_id)
                if len(observed) == 4:
                    started.set()
            released.wait(timeout=3)

        with patch.object(server, "QUEUE", server.JobQueue(runner, 2, 2)):
            production = {self.submit(), self.submit()}
            planning = set()
            for _ in range(2):
                code, turn = self.api("/api/agent-turns", "POST",
                                      {"action": "message", "text": "Plan", "settings": {}}, user="alice")
                self.assertEqual(code, 201)
                planning.add(turn["id"])
            self.assertEqual(self.api("/api/admin/drain", "POST", {"draining": True}, user="manager")[0], 200)
            server.QUEUE.start()
            try:
                self.assertTrue(started.wait(timeout=2))
                self.assertEqual(observed, production | planning)
                self.assertEqual(server.QUEUE.stats()["running"], 4)
            finally:
                released.set()
                server.QUEUE.stop()
                self.assertTrue(server.QUEUE.wait_for_running(timeout=2))


if __name__ == "__main__":
    unittest.main()
