"""End-to-end HTTP socket security, WeCom OAuth, IDOR, CSRF, quota and drain tests."""

import http.client
import importlib
import json
import os
import tempfile
import threading
import time
import unittest
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlsplit

from _p0_harness import P0Harness


class _NoRedirectClient:
    """Minimal raw HTTP/1.1 test client with cookie jar and zero auto-redirects."""

    def __init__(self, port: int):
        self.port = port
        self.cookies: dict[str, str] = {}
        self.csrf_token: str = ""

    def request(self, method: str, path: str, *, body=None, headers=None, use_csrf=True):
        req_headers = {"Host": f"127.0.0.1:{self.port}"}
        if self.cookies:
            req_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if use_csrf and self.csrf_token and method.upper() not in ("GET", "HEAD", "OPTIONS"):
            req_headers["X-CSRF-Token"] = self.csrf_token
        payload = body
        if isinstance(body, dict):
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        if headers:
            req_headers.update(headers)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path, body=payload, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = resp.getheaders()
            for k, v in resp_headers:
                if k.lower() == "set-cookie":
                    jar = SimpleCookie()
                    jar.load(v)
                    for name, morsel in jar.items():
                        if morsel["max-age"] == "0" or morsel.value == "":
                            self.cookies.pop(name, None)
                        else:
                            self.cookies[name] = morsel.value
            ctype = resp.getheader("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if "application/json" in ctype and raw else raw
            return resp.status, dict(resp_headers), parsed
        finally:
            conn.close()


class EnterpriseHttpE2ETest(P0Harness):
    """Runs against a real ThreadingHTTPServer TCP socket in enterprise modes."""

    def setUp(self):
        super().setUp()
        self.extra_env = None

    def tearDown(self):
        if self.extra_env is not None:
            self.extra_env.stop()
        super().tearDown()

    def _restart_with_env(self, overrides: dict[str, str]):
        self.stop()
        if self.extra_env is not None:
            self.extra_env.stop()
        self.extra_env = patch.dict(os.environ, overrides)
        self.extra_env.start()
        self.s.init_runtime()
        self.http = self.s.ThreadingHTTPServer(("127.0.0.1", 0), self.s.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.03})
        self.thread.start()

    def _login_mock(self, userid: str, *, name: str = "", department: str = "") -> _NoRedirectClient:
        client = _NoRedirectClient(self.http.server_port)
        status, _, data = client.request(
            "POST", "/auth/mock/login",
            body={"userid": userid, "name": name or userid, "department": department},
            use_csrf=False,
        )
        self.assertEqual(status, 200, data)
        client.csrf_token = data["csrfToken"]
        return client

    def test_wecom_oauth_login_external_rejection_and_verify_file(self):
        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "wecom",
            "PPT_STUDIO_BASE_URL": "https://ppt.corp.example",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_ASSET_VERSION": "v1.2.3-test",
            "WECOM_CORP_ID": "ww_corp_01",
            "WECOM_AGENT_ID": "1000002",
            "WECOM_SECRET": "top_secret_value",
            "WECOM_VERIFY_FILE_NAME": "WW_verify_abc123.txt",
            "WECOM_VERIFY_FILE_CONTENT": "verify-token-xyz",
        })
        anon = _NoRedirectClient(self.http.server_port)

        # 1. Domain verify file accessible without auth
        st, hdrs, body = anon.request("GET", "/WW_verify_abc123.txt")
        self.assertEqual(st, 200)
        self.assertEqual(body, b"verify-token-xyz")
        self.assertIn("text/plain", hdrs.get("Content-Type", ""))

        # 2. Unauthenticated gates: browser -> /login, WeCom UA -> /auth/wecom/login, API & static -> 401
        st, hdrs, _ = anon.request("GET", "/")
        self.assertEqual(st, 302)
        self.assertTrue(hdrs["Location"].startswith("/login"))

        st, hdrs, _ = anon.request("GET", "/", headers={"User-Agent": "Mozilla/5.0 wxwork/4.1"})
        self.assertEqual(st, 302)
        self.assertTrue(hdrs["Location"].startswith("/auth/wecom/login"))

        st, _, data = anon.request("GET", "/api/projects")
        self.assertEqual(st, 401)
        self.assertEqual(data["error"]["code"], "unauthorized")

        st, _, _ = anon.request("GET", "/static/js/app.js")
        self.assertEqual(st, 401)

        # 3. Real WeCom OAuth callback over HTTP with mocked WeCom transport
        def fake_wecom_http(method, url, body_dict, timeout):
            parsed = urlsplit(url)
            q = parse_qs(parsed.query)
            if parsed.path == "/cgi-bin/gettoken":
                return {"errcode": 0, "access_token": "tok_live_1", "expires_in": 7200}
            if parsed.path == "/cgi-bin/auth/getuserinfo":
                code = q["code"][0]
                if code == "external_code":
                    return {"errcode": 0, "openid": "ext_openid_only"}
                return {"errcode": 0, "userid": "alice"}
            if parsed.path == "/cgi-bin/user/get":
                return {"errcode": 0, "status": 1, "name": "爱丽丝", "department": [10], "avatar": ""}
            raise AssertionError(f"unexpected url: {url}")

        with patch.object(self.s.wecom, "_urllib_request", side_effect=fake_wecom_http):
            # Start login -> get state + ppt_oauth browser cookie
            st, hdrs, _ = anon.request("GET", "/auth/wecom/login?mode=qr&next=%2F%23works")
            self.assertEqual(st, 302)
            state = parse_qs(urlsplit(hdrs["Location"]).query)["state"][0]

            # External non-employee code must be rejected with 403 and no session cookie
            ext_client = _NoRedirectClient(self.http.server_port)
            ext_client.cookies.update(anon.cookies)
            st, _, _ = ext_client.request("GET", f"/auth/wecom/callback?code=external_code&state={state}")
            self.assertEqual(st, 403)
            self.assertNotIn("ppt_session", ext_client.cookies)

            # Re-initiate for valid internal employee
            st, hdrs, _ = anon.request("GET", "/auth/wecom/login?mode=oauth&next=%2F%23works")
            self.assertEqual(st, 302)
            state = parse_qs(urlsplit(hdrs["Location"]).query)["state"][0]

            st, hdrs, _ = anon.request("GET", f"/auth/wecom/callback?code=valid_emp&state={state}")
            self.assertEqual(st, 302)
            self.assertEqual(hdrs["Location"], "/#works")
            self.assertIn("ppt_session", anon.cookies)

            # Authenticated GET /api/me includes capabilities, quota, storage, csrfToken
            st, _, me = anon.request("GET", "/api/me")
            self.assertEqual(st, 200, me)
            self.assertEqual(me["userid"], "alice")
            self.assertEqual(me["name"], "爱丽丝")
            self.assertFalse(me["isAdmin"])
            self.assertEqual(me["storage"], "sqlite")
            self.assertIn("capabilities", me)
            self.assertEqual(me["quota"]["dailyLimit"], 5)
            self.assertEqual(me["assetVersion"], "v1.2.3-test")

            # Authenticated GET / injects /static/v/v1.2.3-test/ and Cache-Control: no-store
            st, hdrs, html_body = anon.request("GET", "/")
            self.assertEqual(st, 200)
            self.assertEqual(hdrs.get("Cache-Control"), "no-store")
            self.assertIn(b"/static/v/v1.2.3-test/js/app.js", html_body)
            st, _, js_body = anon.request("GET", "/static/v/v1.2.3-test/js/app.js")
            self.assertEqual(st, 200)
            self.assertIn(b"mountCreate", js_body)

    def test_cross_tenant_idor_csrf_loopback_and_drain_over_real_http(self):
        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_CONCURRENCY": "2",
            "PPT_STUDIO_PLAN_CONCURRENCY": "2",
            "PPT_STUDIO_USER_MAX_CONCURRENT_PROD": "1",
            "PPT_STUDIO_DAILY_LIMIT": "2",
        })
        alice = self._login_mock("alice", name="Alice", department="市场部")
        bob = self._login_mock("bob", name="Bob", department="研发部")
        boss = self._login_mock("boss", name="Boss", department="管理层")

        # 1. Alice uploads a file and generates a PPTX deck
        st, _, up = alice.request(
            "POST", "/api/uploads?name=secret.md",
            body=b"# Q4 Revenue\nConfidential",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(st, 201, up)
        upload_rel = up["path"]

        st, _, created = alice.request("POST", "/api/jobs", body={"prompt": "机密季度汇报", "mode": "doc", "sources": [upload_rel]})
        self.assertEqual(st, 201, created)
        jid = created["id"]

        # Wait for Alice's job to finish via real HTTP polling
        deadline = time.monotonic() + 5
        job = None
        while time.monotonic() < deadline:
            st, _, job = alice.request("GET", f"/api/jobs/{jid}")
            if st == 200 and job["state"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(job["state"], "done")
        pid = job["project"]
        pid_enc = quote(pid, safe="")
        pptx_rel = job["artifacts"]["pptx"]
        slide_rel = job["pages"][0]

        # 2. Bob attempts full IDOR attack matrix against Alice's assets
        st, _, bob_projects = bob.request("GET", "/api/projects")
        self.assertEqual(st, 200)
        self.assertEqual(bob_projects["items"], [])

        st, _, bob_tasks = bob.request("GET", "/api/tasks")
        self.assertEqual(st, 200)
        self.assertEqual(bob_tasks["items"], [])

        for method, path, body in (
            ("GET", f"/api/jobs/{jid}", None),
            ("GET", f"/api/jobs/{jid}/artifacts", None),
            ("GET", f"/api/jobs/{jid}/events", None),
            ("GET", f"/api/projects/{pid_enc}", None),
            ("GET", f"/api/projects/{pid_enc}/notes", None),
            ("GET", f"/api/projects/{pid_enc}/editor/session", None),
            ("GET", f"/api/file?path={quote(pptx_rel, safe='')}", None),
            ("POST", f"/api/projects/{pid_enc}/rename", {"title": "被篡改"}),
            ("DELETE", f"/api/projects/{pid_enc}", None),
            ("POST", "/api/jobs", {"prompt": "盗用同事附件", "mode": "doc", "sources": [upload_rel]}),
        ):
            st, _, err = bob.request(method, path, body=body)
            self.assertEqual(st, 403, f"Expected 403 for Bob {method} {path}, got {st}: {err}")

        # Bob cannot view Alice's slide preview either (returns 404 unregistered for Bob)
        st, _, _ = bob.request("GET", f"/api/slide-preview?path={quote(slide_rel, safe='')}")
        self.assertIn(st, (403, 404))

        # 3. CSRF enforcement on write endpoints
        st, _, err = bob.request("POST", "/api/jobs", body={"prompt": "no csrf"}, use_csrf=False)
        self.assertEqual(st, 403)
        self.assertEqual(err["error"]["code"], "csrf_failed")

        # 4. Internal loopback protection for /api/render/* and /api/health
        st, _, _ = bob.request("GET", f"/api/render/{pid_enc}/view/index/api/health", headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(st, 403)
        st, _, _ = bob.request("GET", f"/api/render/{pid_enc}/view/index/api/health", headers={"X-Real-IP": "203.0.113.9"})
        self.assertEqual(st, 403)
        st, _, _ = bob.request("GET", "/api/health", headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(st, 403)
        st, _, health = boss.request("GET", "/api/health", headers={"X-Forwarded-For": "203.0.113.9"})
        self.assertEqual(st, 200, health)
        self.assertTrue(health["ok"])

        # 5. Admin-only endpoints & graceful drain mode
        st, _, _ = alice.request("GET", "/api/admin/status")
        self.assertEqual(st, 403)
        st, _, _ = alice.request("POST", "/api/admin/drain", body={"draining": True})
        self.assertEqual(st, 403)

        st, _, status_data = boss.request("POST", "/api/admin/drain", body={"draining": True, "reason": "发版维护"})
        self.assertEqual(st, 200, status_data)
        self.assertTrue(status_data["draining"])

        st, _, err = bob.request("POST", "/api/jobs", body={"prompt": "排空期新建"})
        self.assertEqual(st, 503)
        self.assertEqual(err["error"]["code"], "service_draining")

        st, _, _ = boss.request("POST", "/api/admin/drain", body={"draining": False})
        self.assertEqual(st, 200)

        st, _, audit = boss.request("GET", "/api/admin/audit?limit=50")
        self.assertEqual(st, 200, audit)
        self.assertGreater(len(audit["items"]), 0)

        st, _, usage = boss.request("GET", "/api/admin/usage?days=7")
        self.assertEqual(st, 200, usage)
        self.assertGreaterEqual(usage["by_user"].get("alice", 0), 1)

        # 6. Logout revokes session immediately
        st, _, _ = alice.request("POST", "/auth/logout")
        self.assertEqual(st, 204)
        st, _, _ = alice.request("GET", "/api/me")
        self.assertEqual(st, 401)

    def test_enterprise_browser_es_modules_and_ui_interactions(self):
        """Real Chromium E2E: versioned /static/v/<ver>/ ES modules boot with 0 errors and all buttons work."""
        from playwright.sync_api import sync_playwright

        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_ASSET_VERSION": "v1.2.0-browser",
        })
        base = f"http://127.0.0.1:{self.http.server_port}"
        page_errors = []
        console_errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)

                # Unauthenticated / redirects to /login
                page.goto(base + "/", wait_until="networkidle")
                self.assertIn("/login", page.url)

                # Log in via mock login form as regular employee alice
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_load_state("networkidle")

                # Verify versioned module script, user bar, quota pill, and ZERO JS errors
                self.assertEqual(page_errors, [], f"Uncaught page errors: {page_errors}")
                self.assertEqual(console_errors, [], f"Console errors: {console_errors}")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                self.assertIn("alice", page.text_content("#user-badge"))
                self.assertIn("今日剩余 5/5", page.text_content("#user-quota"))

                # Click sidebar views and confirm real view switching works
                page.click(".nav-item[data-view='templates']")
                page.wait_for_selector("#view-templates:not([hidden])", timeout=5000)
                self.assertEqual(page.text_content("#crumb"), "模板广场")

                page.click(".nav-item[data-view='tasks']")
                page.wait_for_selector("#view-tasks:not([hidden])", timeout=5000)
                self.assertEqual(page.text_content("#crumb"), "我的任务")

                page.click(".nav-item[data-view='works']")
                page.wait_for_selector("#view-works:not([hidden])", timeout=5000)
                self.assertEqual(page.text_content("#crumb"), "我的作品")

                page.click(".nav-item[data-view='home']")
                page.wait_for_selector("#view-home:not([hidden])", timeout=5000)

                # Click help button -> modal opens
                page.click("#help-button")
                self.assertTrue(page.evaluate("document.querySelector('#help-dialog').open"))
                page.click("#help-close")

                # Click logout -> redirects back to /login
                page.click("#logout-button")
                page.wait_for_url("**/login**", timeout=5000)
                self.assertEqual(page_errors, [])
            finally:
                browser.close()

    def test_enterprise_direct_templates_hash_syncs_badges_and_admin_toggle(self):
        """Direct /#templates entry still renders enterprise visibility badges even if /api/me resolves after /api/templates."""
        from playwright.sync_api import expect, sync_playwright

        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_DAILY_LIMIT": "10",
            "PPT_STUDIO_ASSET_VERSION": "v1.2.1-templates",
        })
        alice = self._login_mock("alice", name="Alice")
        st, _, up = alice.request(
            "POST", "/api/uploads?name=ref.pptx", body=b"fixture-pptx",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(st, 201, up)
        st, _, created = alice.request("POST", "/api/jobs", body={"prompt": "提取私有模板", "mode": "extract", "sources": [up["path"]]})
        self.assertEqual(st, 201, created)
        deadline = time.monotonic() + 5
        job = None
        while time.monotonic() < deadline:
            st, _, job = alice.request("GET", f"/api/jobs/{created['id']}")
            if st == 200 and job["state"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(job["state"], "done")

        base = f"http://127.0.0.1:{self.http.server_port}"
        page_errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                # Log in as alice first
                page.goto(base + "/login", wait_until="networkidle")
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)

                # Force /api/me to arrive AFTER /api/templates on direct /#templates entry
                delayed_once = {"done": False}
                def slow_me(route):
                    if not delayed_once["done"]:
                        delayed_once["done"] = True
                        time.sleep(0.25)
                    route.continue_()

                page.route("**/api/me", slow_me)
                page.goto(base + "/#templates", wait_until="networkidle")
                expect(page.locator("#view-templates")).to_be_visible()
                badge = page.locator("#tgrid .local-template").first
                expect(badge).to_have_text("仅自己可见", timeout=5000)
                page.locator("#tgrid .tcard").first.click()
                expect(page.locator("#drawer")).to_be_visible()
                expect(page.locator("#drawer .facts")).to_contain_text("仅自己可见")
                expect(page.locator("#drawer-toggle-visibility")).to_have_count(0)
                page.locator("#drawer .x").click()

                # Switch to admin boss and verify direct /#templates + toggle visibility
                page.click("#logout-button")
                page.wait_for_url("**/login**", timeout=5000)
                page.fill("#userid", "boss")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)

                delayed_once["done"] = False
                page.goto(base + "/#templates", wait_until="networkidle")
                expect(page.locator("#tgrid .local-template").first).to_have_text("仅自己可见", timeout=5000)
                page.locator("#tgrid .tcard").first.click()
                toggle = page.locator("#drawer-toggle-visibility")
                expect(toggle).to_have_text("设为全公司共享")
                toggle.click()
                expect(page.locator("#tgrid .local-template").first).to_have_text("企业共享", timeout=5000)
                self.assertEqual(page_errors, [])
            finally:
                browser.close()

    def test_enterprise_logout_and_account_switch_clear_browser_caches(self):
        """Explicit logout and direct same-browser account switch both wipe user-scoped local/sessionStorage."""
        from playwright.sync_api import expect, sync_playwright

        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_DAILY_LIMIT": "10",
            "PPT_STUDIO_ASSET_VERSION": "v1.2.1-cache",
        })
        base = f"http://127.0.0.1:{self.http.server_port}"
        page_errors = []
        read_storage = """() => ({
          lastJob: localStorage.getItem('lastJob'),
          tracked: localStorage.getItem('ppt-studio-tracked-v1'),
          failure: localStorage.getItem('ppt-studio-live-failure-v1'),
          sessionUser: localStorage.getItem('ppt-studio-session-user-v1'),
          conv: sessionStorage.getItem('pptStudioAgentConversation'),
          queues: sessionStorage.getItem('pptStudioConversationQueues'),
        })"""
        seed_storage = """(tag) => {
          localStorage.setItem('lastJob', 'job_20261210_110000_' + tag);
          localStorage.setItem('ppt-studio-tracked-v1', JSON.stringify({ ['job_20261210_110000_' + tag]: { terminal: true } }));
          localStorage.setItem('ppt-studio-live-failure-v1', JSON.stringify({ id: 'job_20261210_110000_' + tag, title: 'Secret ' + tag }));
          sessionStorage.setItem('pptStudioAgentConversation', JSON.stringify({
            conversationId: 'job_20261210_110000_' + tag,
            turns: [{ role: 'user', text: 'Confidential ' + tag }],
            settings: { mode: 'dialog' },
            job: { id: 'job_20261210_110000_' + tag, state: 'done', agentPhase: 'goal' },
            queued: [],
          }));
          sessionStorage.setItem('pptStudioConversationQueues', JSON.stringify({ ['job_' + tag]: { messages: ['pending'] } }));
        }"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.on("pageerror", lambda err: page_errors.append(str(err)))

                # 1. Explicit logout clears all user-scoped caches and drops previous hash from /login URL
                page.goto(base + "/login", wait_until="networkidle")
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                expect(page.locator("#user-badge")).to_contain_text("alice")

                page.evaluate(seed_storage, "aaaa")
                page.evaluate("() => { history.replaceState(null, '', '/#production/job_20261210_110000_aaaa'); }")
                page.click("#logout-button")
                page.wait_for_url("**/login**", timeout=5000)
                parsed = urlsplit(page.url)
                self.assertEqual(parsed.path, "/login")
                self.assertEqual(parsed.query, "")

                after_logout = page.evaluate(read_storage)
                self.assertEqual(after_logout, {
                    "lastJob": None, "tracked": None, "failure": None,
                    "sessionUser": None, "conv": None, "queues": None,
                })

                # 2. Implicit account switch (Bob -> direct /login as Alice without clicking logout)
                page.fill("#userid", "bob")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                expect(page.locator("#user-badge")).to_contain_text("bob")
                self.assertEqual(page.evaluate(read_storage)["sessionUser"], "mock:bob")

                page.evaluate(seed_storage, "bbbb")
                page.goto(base + "/login", wait_until="networkidle")
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                expect(page.locator("#user-badge")).to_contain_text("alice")

                after_switch = page.evaluate(read_storage)
                self.assertEqual(after_switch, {
                    "lastJob": None, "tracked": None, "failure": None,
                    "sessionUser": "mock:alice", "conv": None, "queues": None,
                })
                self.assertEqual(page_errors, [])
            finally:
                browser.close()

    def test_enterprise_admin_console_full_browser_workflow(self):
        """Real Chromium E2E covering all 4 Admin Console tabs, hot policy sync, quota override, kickout & CSV."""
        from playwright.sync_api import expect, sync_playwright

        self._restart_with_env({
            "PPT_STUDIO_AUTH_MODE": "mock",
            "PPT_STUDIO_ADMINS": "boss",
            "PPT_STUDIO_DAILY_LIMIT": "10",
            "PPT_STUDIO_ASSET_VERSION": "v1.2.2-admin",
        })
        alice = self._login_mock("alice", name="爱丽丝", department="市场部")
        bob = self._login_mock("bob", name="鲍勃", department="研发部")
        boss_http = self._login_mock("boss", name="总管", department="管理层")

        # Seed one local template owned by alice so Tab 4 template governance has a live item
        st, _, up = alice.request(
            "POST", "/api/uploads?name=corp.pptx", body=b"fixture-pptx",
            headers={"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(st, 201, up)
        st, _, created = alice.request("POST", "/api/jobs", body={"prompt": "提取市场部模板", "mode": "extract", "sources": [up["path"]]})
        self.assertEqual(st, 201, created)
        deadline = time.monotonic() + 5
        job = None
        while time.monotonic() < deadline:
            st, _, job = alice.request("GET", f"/api/jobs/{created['id']}")
            if st == 200 and job["state"] == "done":
                break
            time.sleep(0.02)
        self.assertEqual(job["state"], "done")

        base = f"http://127.0.0.1:{self.http.server_port}"
        page_errors = []
        console_errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1366, "height": 860})
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("dialog", lambda d: d.accept())

                # 1. Regular member alice: admin nav hidden, direct /#admin bounces back to home without errors
                page.goto(base + "/login", wait_until="networkidle")
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                expect(page.locator("#nav-admin")).to_be_hidden()
                page.goto(base + "/#admin", wait_until="networkidle")
                expect(page.locator("#view-home")).to_be_visible(timeout=5000)
                expect(page.locator("#view-admin")).to_be_hidden()

                # 2. Switch to admin boss and open Admin Console
                page.click("#logout-button")
                page.wait_for_url("**/login**", timeout=5000)
                page.fill("#userid", "boss")
                page.click("button[type='submit']")
                page.wait_for_selector("#nav-admin:not([hidden])", timeout=5000)
                page.click("#nav-admin")
                expect(page.locator("#view-admin")).to_be_visible(timeout=5000)
                self.assertEqual(page.text_content("#crumb"), "管理后台")

                # Tab 1: Overview & Drain toggle
                expect(page.locator(".admin-kpi-strip")).to_be_visible(timeout=5000)
                expect(page.locator("#admin-overview-body")).to_contain_text("今日制作量")
                page.fill("#admin-drain-reason", "今晚发版维护 2 分钟")
                page.click("#admin-drain-toggle")
                expect(page.locator("#drain-banner")).to_be_visible(timeout=5000)
                expect(page.locator("#drain-banner")).to_contain_text("今晚发版维护 2 分钟")
                expect(page.locator("#admin-state-pill")).to_contain_text("排空维护中")
                page.click("#admin-drain-toggle")
                expect(page.locator("#drain-banner")).to_be_hidden(timeout=5000)
                expect(page.locator("#admin-state-pill")).to_contain_text("运行正常")

                # Tab 2: Users, personal quota override for alice, disable bob (instant kickout)
                page.click('[data-admin-tab="users"]')
                expect(page.locator("#admin-users-table")).to_contain_text("alice", timeout=5000)
                expect(page.locator("#admin-users-table")).to_contain_text("保底超管")
                page.click('[data-user-quota="alice"]')
                expect(page.locator("#admin-quota-dialog")).to_be_visible(timeout=5000)
                page.click('input[name="admin-quota-mode"][value="custom"]')
                page.fill("#admin-quota-custom", "25")
                page.fill("#admin-quota-note", "发布会冲刺")
                page.click("#admin-quota-save")
                expect(page.locator("#admin-quota-dialog")).to_be_hidden(timeout=5000)
                expect(page.locator("#admin-users-table")).to_contain_text("/ 25", timeout=5000)
                expect(page.locator("#admin-users-table")).to_contain_text("特批")

                # Disable bob -> bob's active HTTP session immediately receives 401
                page.click('[data-user-status="bob"]')
                expect(page.locator("#admin-users-table")).to_contain_text("已停用", timeout=5000)
                st_bob, _, _ = bob.request("GET", "/api/me")
                self.assertEqual(st_bob, 401)

                # Tab 3: Hot global policy (allow only kimi + disable AI image)
                page.click('[data-admin-tab="policy"]')
                expect(page.locator("#admin-policy-form")).to_be_visible(timeout=5000)
                page.uncheck('input[name="admin-allowed-model"][value="deepseek"]')
                page.uncheck('input[name="admin-allowed-model"][value="deepseek-flash"]')
                page.uncheck("#pol-ai-image")
                page.click("#admin-policy-save")
                expect(page.locator("#toast")).to_contain_text("已保存全局策略", timeout=5000)

                # Tab 4: Templates visibility + Audit filters + CSV download contract
                page.click('[data-admin-tab="governance"]')
                expect(page.locator("#admin-templates-list")).to_contain_text("仅私有", timeout=5000)
                page.locator("#admin-templates-list [data-tpl-vis]").first.click()
                expect(page.locator("#admin-templates-list")).to_contain_text("全公司共享", timeout=5000)
                page.click('[data-audit-cat="admin"]')
                expect(page.locator("#admin-audit-table")).to_contain_text("修改全局策略", timeout=5000)

                st_csv, hdr_csv, raw_csv = boss_http.request("GET", "/api/admin/audit?limit=50&category=admin&format=csv")
                self.assertEqual(st_csv, 200)
                self.assertIn("text/csv", hdr_csv.get("Content-Type", ""))
                self.assertTrue(raw_csv.startswith(b"\xef\xbb\xbf"))
                self.assertIn("admin_settings_update", raw_csv.decode("utf-8-sig"))

                # 3. Switch back to alice -> personal quota 25, disabled models & disabled AI image reflected live
                page.click("#logout-button")
                page.wait_for_url("**/login**", timeout=5000)
                page.fill("#userid", "alice")
                page.click("button[type='submit']")
                page.wait_for_selector("#user-bar:not([hidden])", timeout=5000)
                expect(page.locator("#user-quota")).to_contain_text("/25", timeout=5000)
                page.click("#chip-params")
                self.assertTrue(page.eval_on_selector('#pp-model option[value="deepseek"]', "el => el.disabled"))
                self.assertFalse(page.eval_on_selector('#pp-model option[value="kimi"]', "el => el.disabled"))
                self.assertEqual(page.get_attribute('[data-cap="ai"]', "aria-disabled"), "true")

                # Backend enforces the exact same policy against forged HTTP requests
                alice2 = self._login_mock("alice", name="爱丽丝", department="市场部")
                st_m, _, err_m = alice2.request("POST", "/api/jobs", body={"prompt": "test", "model": "deepseek"})
                self.assertEqual((st_m, err_m["error"]["code"]), (403, "model_not_allowed"))
                st_ai, _, err_ai = alice2.request(
                    "POST", "/api/jobs", body={"prompt": "test", "model": "kimi", "options": {"imageUsage": ["ai"]}},
                )
                self.assertEqual((st_ai, err_ai["error"]["code"]), (403, "capability_restricted"))

                self.assertEqual(page_errors, [], f"Uncaught page errors: {page_errors}")
                self.assertEqual(console_errors, [], f"Console errors: {console_errors}")
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
