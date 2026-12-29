"""Offline SQLite and in-memory HTTP tests for enterprise administration."""

import csv
import io
import json
import os
import secrets
import sqlite3
from unittest.mock import Mock, patch

from studio.tests import test_enterprise_runtime as runtime_tests
from studio.tests.test_enterprise_foundation import TemporaryStore

import server
import store


class AdminStoreTest(TemporaryStore):
    def test_migration_from_v1_preserves_data_and_reopens_idempotently(self):
        with patch.object(store, "MIGRATIONS", store.MIGRATIONS[:1]):
            store.upsert_user("alice", role="admin")
            self.assertEqual(store.schema_version(), 1)
        self.close_store()
        self.assertEqual(store.schema_version(), 2)
        self.assertEqual(store.get_user("alice")["role"], "admin")
        store.set_system_settings({"dailyLimit": 0, "allowedModels": ["kimi"]})
        store.set_user_override("alice", daily_limit=1000, max_concurrent_prod=20, note="特批",
                                updated_by="manager", now=42)
        with sqlite3.connect(self.db_path) as db:
            migrations = db.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall()
            self.assertEqual([row[:2] for row in migrations], [
                (1, "001_enterprise_core"), (2, "002_admin_governance"),
            ])
            store.MIGRATIONS[1][2](db)
        self.close_store()
        self.assertEqual(store.schema_version(), 2)
        with sqlite3.connect(self.db_path) as db:
            self.assertEqual(db.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall(), migrations)
        self.assertEqual(store.get_system_settings(), {"dailyLimit": 0, "allowedModels": ["kimi"]})
        override = {"userid": "alice", "daily_limit": 1000, "max_concurrent_prod": 20, "note": "特批",
                    "updated_by": "manager", "updated_at": 42}
        self.assertEqual(store.get_user_override("alice"), override)
        self.assertEqual(store.all_user_overrides(), {"alice": override})

    def test_settings_update_is_atomic_and_clear_can_select_keys(self):
        store.set_system_settings({"dailyLimit": 5, "allowAiImage": True})
        with self.assertRaises(TypeError):
            store.set_system_settings({"dailyLimit": 10, "allowAiImage": object()})
        self.assertEqual(store.get_system_settings(), {"dailyLimit": 5, "allowAiImage": True})
        store.set_system_settings({"dailyLimit": 0}, updated_by="manager", now=123)
        with sqlite3.connect(self.db_path) as db:
            self.assertEqual(db.execute(
                "SELECT value_json, updated_by, updated_at FROM system_settings WHERE key='dailyLimit'"
            ).fetchone(), ("0", "manager", 123))
        self.assertEqual(store.clear_system_settings([]), 0)
        self.assertEqual(store.clear_system_settings(["dailyLimit", "missing"]), 1)
        self.assertEqual(store.get_system_settings(), {"allowAiImage": True})
        self.assertEqual(store.clear_system_settings(), 1)
        self.assertEqual(store.get_system_settings(), {})

    def test_override_validation_and_empty_override_removal(self):
        for args in ({"daily_limit": True}, {"daily_limit": -1}, {"daily_limit": 1001},
                     {"max_concurrent_prod": False}, {"max_concurrent_prod": 21},
                     {"max_concurrent_prod": 1.5}, {"note": None}, {"note": "中" * 121}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                store.set_user_override("alice", **args)
        store.set_user_override("alice", daily_limit=0)
        self.assertEqual(store.get_user_override("alice")["daily_limit"], 0)
        store.set_user_override("alice", note="中" * 120)
        self.assertIsNone(store.get_user_override("alice")["daily_limit"])
        store.set_user_override("alice", note=" \t ")
        self.assertIsNone(store.get_user_override("alice"))
        store.set_user_override("bob", max_concurrent_prod=0)
        self.assertTrue(store.delete_user_override("bob"))
        self.assertFalse(store.delete_user_override("bob"))
        self.assertEqual(store.all_user_overrides(), {})


class AdminConsoleTest(TemporaryStore):
    request = runtime_tests.EnterpriseRuntimeTest.request
    api = runtime_tests.EnterpriseRuntimeTest.api
    login_fixture = runtime_tests.EnterpriseRuntimeTest.login_fixture
    create_deck = runtime_tests.EnterpriseRuntimeTest.create_deck

    def setUp(self):
        super().setUp()
        self.s = server
        self.root = self.db_path.parent.resolve()
        self.enterContext(patch.dict(os.environ, {
            "PPT_STUDIO_AUTH_MODE": "mock", "PPT_STUDIO_SESSION_SECRET": secrets.token_hex(32),
            "PPT_STUDIO_ADMINS": "manager, backup",
        }, clear=True))
        self.enterContext(patch.multiple(
            server, ROOT=self.root, PM_ROOT=self.root, JOBS=self.root / "jobs",
            PROJECTS=self.root / "projects", TEMPLATES=self.root / "templates",
            INPUTS=self.root / "uploads", JOBS_STATE={}, JOBS_SUBS={}, CANCEL_EVENTS={},
            DRAINING=False, DRAIN_REASON="", STORAGE="sqlite", QUEUE=server.JobQueue(Mock(), 1, 1),
        ))
        server.PROJECTS.mkdir()
        self.enterContext(patch.object(server, "_model_quota", return_value=None))
        self.enterContext(patch.object(server, "_capabilities", return_value={
            "narration": {"edge": True}, "image_gen": {"ready": True}, "visual_review": False,
        }))
        self.person = {userid: self.login_fixture(userid) for userid in ("alice", "bob", "manager", "backup")}

    def admin_post(self, path, payload):
        return self.api("/api/admin/" + path, "POST", payload, user="manager")

    @staticmethod
    def settings(**changes):
        return {"dailyLimit": 2, "maxConcurrentProd": 1, "maxConcurrentPlan": 2,
                "allowedModels": ["kimi"], "allowAiImage": False, **changes}

    def test_admin_routes_require_role_csrf_and_storage(self):
        for path in ("overview", "users", "settings", "audit?format=csv"):
            with self.subTest(path=path):
                self.assertEqual(self.api("/api/admin/" + path)[0], 401)
                self.assertEqual(self.api("/api/admin/" + path, user="alice")[0], 403)
        for path in ("settings", "users/alice/status", "users/alice/role", "users/alice/override"):
            url = "/api/admin/" + path
            with self.subTest(path=path):
                self.assertEqual(self.api(url, "POST", {}, user="alice")[0], 403)
                code, body = self.api(url, "POST", {}, user="manager", headers={"X-CSRF-Token": ""})
                self.assertEqual((code, body["error"]["code"]), (403, "csrf_failed"))
                with patch.object(server, "STORAGE", "degraded"):
                    self.assertEqual(self.admin_post(path, {})[0], 503)

    def test_roles_persist_across_login_and_env_admin_removal_is_immediate(self):
        self.assertEqual(store.get_user("manager")["role"], "member")
        status, row = self.admin_post("users/alice/role", {"role": "admin"})
        self.assertEqual((status, row["role"], row["isEnvAdmin"]), (200, "admin", False))
        self.assertTrue(self.api("/api/me", user="alice")[1]["isAdmin"])
        _, payload = self.api("/auth/mock/login", "POST", {"userid": "alice"})
        self.assertTrue(payload["isAdmin"])
        self.assertEqual(store.get_user("alice")["role"], "admin")
        with patch.dict(os.environ, {"PPT_STUDIO_ADMINS": "backup"}):
            self.assertFalse(self.api("/api/me", user="manager")[1]["isAdmin"])
            self.assertEqual(self.api("/api/admin/users", user="manager")[0], 403)
            self.assertTrue(self.api("/api/me", user="alice")[1]["isAdmin"])

    def test_status_and_role_guards_and_session_revocation(self):
        for userid in ("manager", "backup"):
            with self.subTest(userid=userid):
                self.assertEqual(self.admin_post(f"users/{userid}/status", {"status": "disabled"})[0], 400)
                self.assertEqual(self.admin_post(f"users/{userid}/role", {"role": "member"})[0], 400)
        for path, payload in (("status", {"status": "disabled"}), ("role", {"role": "admin"}), ("override", {})):
            self.assertEqual(self.admin_post(f"users/missing/{path}", payload)[0], 404)
        second_session = self.login_fixture("alice")
        self.assertEqual(self.admin_post("users/alice/role", {"role": "admin"})[0], 200)
        for field, value in (("role", "member"), ("status", "disabled")):
            self.assertEqual(self.api(f"/api/admin/users/alice/{field}", "POST", {field: value}, user="alice")[0], 400)
        code, row = self.admin_post("users/alice/status", {"status": "disabled"})
        self.assertEqual((code, row["status"]), (200, "disabled"))
        self.assertEqual(store.delete_user_sessions("alice"), 0)
        self.assertEqual(self.api("/api/me", user="alice")[0], 401)
        self.assertEqual(self.api("/api/me", headers=second_session)[0], 401)
        self.assertEqual(self.api("/auth/mock/login", "POST", {"userid": "alice"})[0], 403)
        code, body = self.admin_post("users/alice/role", {"role": "admin"})
        self.assertEqual((code, body["error"]["code"]), (409, "invalid_state"))
        self.assertEqual(self.admin_post("users/alice/role", {"role": "member"})[1]["role"], "member")
        self.assertEqual(self.admin_post("users/alice/status", {"status": "active"})[1]["status"], "active")
        self.assertEqual(self.api("/api/me", user="alice")[0], 401)
        self.assertEqual(self.api("/api/me", headers=self.login_fixture("alice"))[0], 200)

    def test_three_layer_limits_reset_and_enforcement(self):
        env_limits = {"PPT_STUDIO_DAILY_LIMIT": "4", "PPT_STUDIO_USER_MAX_CONCURRENT_PROD": "3",
                      "PPT_STUDIO_USER_MAX_CONCURRENT_PLAN": "1"}
        with patch.dict(os.environ, env_limits):
            def assert_quota(daily, production, planning):
                code, body = self.api("/api/me", user="alice")
                self.assertEqual(code, 200)
                quota = body["quota"]
                self.assertEqual((quota["dailyLimit"], quota["maxConcurrentProduction"],
                                  quota["maxConcurrentPlanning"]), (daily, production, planning))
                return quota

            assert_quota(4, 3, 1)
            status, body = self.admin_post("settings", self.settings(allowedModels=["kimi", "deepseek", "kimi"]))
            self.assertEqual(status, 200)
            self.assertEqual(body["effective"]["allowedModels"], ["kimi", "deepseek"])
            self.assertEqual(body["effective"], body["overrides"])
            self.assertEqual(body["envDefaults"]["dailyLimit"], 4)
            assert_quota(2, 1, 2)
            self.assertEqual(self.admin_post("users/alice/override", {"dailyLimit": 1, "note": "临时"})[0], 200)
            assert_quota(1, 1, 2)
            endpoint = "/api/jobs"
            payload = {"prompt": "A deck", "model": "kimi"}
            code, job = self.api(endpoint, "POST", payload, user="alice")
            self.assertEqual(code, 201, job)
            self.assertEqual(self.api(endpoint, "POST", payload, user="alice")[1]["error"]["code"],
                             "user_concurrency_limit")
            server._publish(job["id"], {"state": "done"})
            self.assertEqual(self.api(endpoint, "POST", payload, user="alice")[1]["error"]["code"],
                             "daily_quota_exceeded")
            self.assertEqual(self.admin_post("users/alice/override", {"dailyLimit": 0, "maxConcurrentProd": 0})[0], 200)
            self.assertIsNone(assert_quota(0, 0, 2)["dailyRemaining"])
            for _ in range(2):
                self.assertEqual(self.api(endpoint, "POST", payload, user="alice")[0], 201)
            code, reset = self.admin_post("settings", {"reset": True})
            self.assertEqual(code, 200)
            self.assertEqual(reset["effective"], reset["envDefaults"])
            self.assertEqual(reset["overrides"], {})
            assert_quota(0, 0, 1)
            self.assertEqual(self.admin_post("users/alice/override", {"note": " "})[0], 200)
            assert_quota(4, 3, 1)
        self.assertEqual(server._env_policy_defaults()["dailyLimit"], 5)

    def test_rejects_invalid_updates_and_sanitizes_stored_models(self):
        for changes in ({"dailyLimit": True}, {"dailyLimit": 1001}, {"maxConcurrentProd": -1},
                        {"maxConcurrentPlan": 1.0}, {"allowedModels": []}, {"allowedModels": "kimi"},
                        {"allowedModels": [["kimi"]]}, {"allowedModels": ["invalid"]}, {"allowAiImage": 1}):
            with self.subTest(changes=changes):
                self.assertEqual(self.admin_post("settings", self.settings(**changes))[0], 400)
        for payload in ({"dailyLimit": False}, {"maxConcurrentProd": True}, {"note": "中" * 121}, {"note": None}):
            with self.subTest(payload=payload):
                self.assertEqual(self.admin_post("users/alice/override", payload)[0], 400)
        self.assertEqual(store.get_system_settings(), {})
        self.assertIsNone(store.get_user_override("alice"))
        store.set_system_settings({"allowedModels": ["invalid", None, ["kimi"], "deepseek", "deepseek"]})
        self.assertEqual(self.api("/api/me", user="alice")[1]["policy"]["allowedModels"], ["deepseek"])
        store.set_system_settings({"allowedModels": ["invalid"]})
        defaults = server._env_policy_defaults()
        self.assertEqual(self.api("/api/me", user="alice")[1]["policy"]["allowedModels"], defaults["allowedModels"])
        with patch.object(store, "get_system_settings", side_effect=sqlite3.OperationalError):
            self.assertEqual(server._effective_settings(), (defaults, {}))
        with patch.object(server, "STORAGE", "degraded"), patch.object(store, "get_system_settings") as get:
            self.assertEqual(server._effective_settings(), (defaults, {}))
            get.assert_not_called()

    def test_policy_on_submission_redo_admin_bypass_and_local_compatibility(self):
        self.assertEqual(self.admin_post("settings", self.settings())[0], 200)
        self.assertEqual(self.api("/api/me", user="alice")[1]["policy"],
                         {"allowedModels": ["kimi"], "allowAiImage": False})
        full_policy = {"allowedModels": [m["id"] for m in server.MODEL_CATALOG], "allowAiImage": True}
        self.assertEqual(self.api("/api/me", user="manager")[1]["policy"], full_policy)
        payload = {"prompt": "Make a deck", "model": "deepseek", "options": {"imageUsage": ["ai"]}}
        code, body = self.api("/api/jobs", "POST", payload, user="alice")
        self.assertEqual((code, body["error"]["code"]), (403, "model_not_allowed"))
        code, body = self.api("/api/jobs", "POST", {**payload, "model": "kimi"}, user="alice")
        self.assertEqual((code, body["error"]["code"]), (403, "capability_restricted"))
        turn = {"action": "message", "text": payload["prompt"], "settings": {"model": "deepseek"}}
        self.assertEqual(self.api("/api/agent-turns", "POST", turn, user="alice")[1]["error"]["code"],
                         "model_not_allowed")
        self.assertEqual(self.api("/api/jobs", "POST", payload, user="manager")[0], 201)
        pptx = self.create_deck("policy-deck", "Policy")
        server._write_project_meta("policy-deck", job={
            "id": "origin", "ownerId": "alice", "ownerName": "Alice", "mode": "dialog", "created": 1,
        })
        redo_url = "/api/projects/policy-deck/postprocess"
        redo = {"pptx": pptx, "action": "redo", "page": 0, "instruction": "Update", "model": "deepseek"}
        code, body = self.api(redo_url, "POST", redo, user="alice")
        self.assertEqual((code, body["error"]["code"]), (403, "model_not_allowed"))
        code, job = self.api(redo_url, "POST", redo, user="manager")
        self.assertEqual(code, 201, job)
        server._publish(job["id"], server.cancelled())
        with patch.dict(os.environ, {"PPT_STUDIO_AUTH_MODE": "local"}):
            self.assertEqual(self.api("/api/me")[1]["policy"], full_policy)
            self.assertEqual(server.create_job(payload)["ownerId"], "")
            self.assertEqual(server.create_postprocess_job("policy-deck", redo)["ownerId"], "")

    def test_users_use_grouped_daily_counts_and_filter_effective_roles(self):
        store.upsert_user("alice", name="Alice", department="市场部")
        self.admin_post("users/alice/override", {"dailyLimit": 6, "maxConcurrentProd": 2, "note": "特批"})
        self.admin_post("users/bob/status", {"status": "disabled"})
        today = server.auth.beijing_day_key()
        store.record_usage("alice", "done", state="done", day_key=today)
        store.record_usage("alice", "cancelled", state="cancelled", day_key=today)
        store.record_usage("bob", "plan", kind="planning", day_key=today)
        store.record_usage("bob", "old", day_key="2000-01-01")
        self.assertEqual(store.count_daily_usage_by_user(today), {"alice": 1})
        self.assertEqual(store.count_daily_usage_by_user(today, kinds=("production", "planning"), exclude_states=()),
                         {"alice": 2, "bob": 1})
        server.JOBS_STATE["active"] = {"ownerId": "alice", "state": "running"}
        with patch.object(store, "count_daily_usage_by_user", wraps=store.count_daily_usage_by_user) as grouped:
            _, data = self.api("/api/admin/users?q=ALI&role=member&status=active", user="manager")
            grouped.assert_called_once()
        self.assertEqual(data["total"], 1)
        row = data["items"][0]
        self.assertEqual(row, {
            "userid": "alice", "name": "Alice", "department": "市场部", "role": "member", "isEnvAdmin": False,
            "status": "active", "firstLogin": row["firstLogin"], "lastLogin": row["lastLogin"],
            "todayUsed": 1, "effectiveDailyLimit": 6, "effectiveMaxConcurrentProd": 2, "activeProduction": 1,
            "override": {"dailyLimit": 6, "maxConcurrentProd": 2, "note": "特批"},
        })
        admins = self.api("/api/admin/users?role=admin", user="manager")[1]["items"]
        self.assertEqual({row["userid"] for row in admins if row["isEnvAdmin"]}, {"manager", "backup"})
        self.assertTrue(all(row["effectiveDailyLimit"] == 0 for row in admins))
        disabled = self.api("/api/admin/users?status=disabled", user="manager")[1]["items"]
        self.assertEqual([row["userid"] for row in disabled], ["bob"])

    def test_overview_fills_days_and_sorts_model_and_user_counts(self):
        for num, (userid, day, model) in enumerate((
            ("alice", "2026-12-08", "kimi"), ("alice", "2026-12-10", "kimi"),
            ("bob", "2026-12-10", "deepseek"), ("bob", "2026-12-07", "deepseek"),
            ("bob", "2026-12-11", "deepseek"),
        )):
            store.record_usage(userid, f"job-{num}", model=model, day_key=day)
        store.set_user_status("bob", "disabled")
        with patch.object(server.auth, "beijing_day_key", return_value="2026-12-10"):
            code, data = self.api("/api/admin/overview?days=3", user="manager")
        self.assertEqual(code, 200)
        self.assertEqual(data["byDay"], [{"day": f"2026-12-{day}", "count": count}
                                         for day, count in (("08", 1), ("09", 0), ("10", 2))])
        self.assertEqual(data["byModel"], [{"model": "kimi", "label": "Kimi K3.1 Pro", "count": 2},
                                           {"model": "deepseek", "label": "DeepSeek V4 Pro", "count": 1}])
        self.assertEqual(data["byUserTop"], [{"userid": "alice", "name": "Alice", "count": 2},
                                             {"userid": "bob", "name": "Bob", "count": 1}])
        self.assertEqual((data["todayCount"], data["periodTotal"], data["activeUsers"], data["totalUsers"],
                          data["disabledUsers"]), (2, 3, 2, 4, 1))
        self.assertEqual(data["storage"], "sqlite")
        self.assertIn("lanes", data["queue"])
        for days in ("0", "91", "1.5", ""):
            self.assertEqual(self.api(f"/api/admin/overview?days={days}", user="manager")[0], 400)

    def test_audit_filters_csv_encoding_and_formula_protection(self):
        events = (
            ("wecom_login", "ok"), ("mock_login", "ok"), ("logout", "ok"),
            ("admin_settings_update", "ok"), ("template_visibility", "ok"), ("administrator", "ok"),
            ("csrf_failed", "error"), ("render_denied", "error"), ("read", "forbidden"), ("write", "denied"),
        )
        for action, status in events:
            store.append_audit("alice", action, status=status, ts=0)
        expected = {
            "all": [action for action, _ in events],
            "auth": ["wecom_login", "mock_login", "logout"],
            "admin": ["admin_settings_update", "template_visibility"],
            "security": ["csrf_failed", "render_denied", "read", "write"],
        }
        for category, actions in expected.items():
            with self.subTest(category=category):
                code, body = self.api(f"/api/admin/audit?limit=20&category={category}", user="manager")
                self.assertEqual(code, 200)
                self.assertEqual([item["action"] for item in body["items"]], list(reversed(actions)))
        self.assertEqual(store.list_audit(1)[0]["action"], "write")
        for args in ("limit=0", "limit=1001", "category=unknown", "format=xml"):
            self.assertEqual(self.api(f"/api/admin/audit?{args}", user="manager")[0], 400)
        store.append_audit("=CMD()", "+1", target=" -1", status="denied", ip="@SUM",
                           detail=" \ttext, \r正文", ts=1)
        store.append_audit("alice", "read", target=" \rleading", status="denied", detail="中文", ts=2)
        code, raw, headers = self.request("/api/admin/audit?category=security&limit=2&format=csv", user="manager")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="ppt-studio-audit.csv"')
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        header, newest, row = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
        self.assertEqual(header, ["时间(北京时间)", "员工账号", "操作", "对象", "结果", "来源IP", "详情"])
        self.assertEqual(newest[3], "' \rleading")
        self.assertEqual(row, ["1970-01-01 08:00:01", "'=CMD()", "'+1", "' -1", "denied", "'@SUM", "' \ttext, \r正文"])

    def test_admin_mutations_record_actor_target_ip_and_details(self):
        self.assertEqual(self.admin_post("users/alice/override", {"dailyLimit": 0, "note": "特批"})[0], 200)
        self.assertEqual(self.admin_post("users/alice/role", {"role": "admin"})[0], 200)
        self.assertEqual(self.admin_post("users/alice/status", {"status": "disabled"})[0], 200)
        self.assertEqual(self.admin_post("settings", self.settings())[0], 200)
        self.assertEqual(self.admin_post("settings", {"reset": True})[0], 200)
        reset, settings, status, role, override = store.list_audit(category="admin")
        for event in (reset, settings, status, role, override):
            self.assertEqual((event["userid"], event["ip"], event["status"]), ("manager", "192.0.2.10", "ok"))
        self.assertEqual((reset["action"], reset["target"], reset["detail"]),
                         ("admin_settings_update", "global", "reset"))
        self.assertEqual(json.loads(settings["detail"]), self.settings())
        self.assertEqual((status["action"], status["target"], status["detail"]),
                         ("admin_user_status", "alice", "disabled"))
        self.assertEqual((role["action"], role["target"], role["detail"]), ("admin_user_role", "alice", "admin"))
        self.assertEqual((override["action"], override["target"]), ("admin_user_override", "alice"))
        self.assertEqual(json.loads(override["detail"]), {"dailyLimit": 0, "maxConcurrentProd": None, "note": "特批"})
