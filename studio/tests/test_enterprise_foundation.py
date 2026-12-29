"""Offline coverage for the enterprise SQLite, WeCom and authentication contracts."""

import os
import sqlite3
import stat
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auth
import store
import wecom
from infra import auth as infra_auth, wecom as infra_wecom


class TemporaryStore(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.db_path = Path(directory) / "studio.db"
        self.enterContext(patch.object(store, "DB_PATH", self.db_path))
        self.addCleanup(self.close_store)

    def close_store(self):
        with store._LOCK:
            if store._CONN_PATH == self.db_path and store._CONN is not None:
                store._CONN.close()
                store._CONN = None
                store._CONN_PATH = None


class EnterpriseStoreTest(TemporaryStore):
    def test_migration_preserves_legacy_rows_and_reopens_idempotently(self):
        with sqlite3.connect(self.db_path) as db:
            db.executescript("""
                CREATE TABLE jobs (
                    id TEXT PRIMARY KEY, data TEXT NOT NULL, state TEXT,
                    agent_phase TEXT, mode TEXT, created REAL, updated REAL
                );
                INSERT INTO jobs VALUES ('old', '{"id":"old"}', 'done', '', '', 1, 1);
                CREATE TABLE uploads (path TEXT PRIMARY KEY, name TEXT NOT NULL);
                INSERT INTO uploads VALUES ('input/old', '历史素材.png');
            """)
        self.assertEqual(store.schema_version(), 2)
        self.assertEqual(store.get("old"), {"id": "old"})
        self.assertEqual(store.uploaded("input/old"), ("历史素材.png",))
        self.assertEqual(store.upload_record("input/old")["ownerId"], "")
        store.register_upload("input/new", "企业素材.png", "alice")
        store.register_upload("input/local", "本地素材.png")
        store.upsert({"id": "enterprise", "ownerId": "alice", "created": 2})
        with sqlite3.connect(self.db_path) as db:
            original = db.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall()
        self.close_store()
        self.assertEqual(store.schema_version(), 2)
        self.assertEqual(store.uploaded("input/new"), ("企业素材.png",))
        self.assertEqual(store.upload_record("input/new"), {
            "path": "input/new", "name": "企业素材.png", "ownerId": "alice",
        })
        self.assertEqual(store.upload_record("input/local")["ownerId"], "")
        self.assertIsNone(store.uploaded("missing"))
        self.assertIsNone(store.upload_record("missing"))
        self.assertEqual(store.get("enterprise")["ownerId"], "alice")
        with sqlite3.connect(self.db_path) as db:
            self.assertEqual(db.execute("SELECT * FROM schema_migrations ORDER BY version").fetchall(), original)
            self.assertEqual([row[:2] for row in original], [
                (1, "001_enterprise_core"), (2, "002_admin_governance"),
            ])
            self.assertEqual(db.execute("SELECT owner_id FROM jobs ORDER BY created").fetchall(), [("",), ("alice",)])
            indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            self.assertTrue({"idx_jobs_owner_created", "idx_uploads_owner"} <= indexes)

    def test_users_and_sessions_preserve_suspension(self):
        store.upsert_user("alice", name="阿丽", department="7", now=10)
        store.upsert_user("alice", name="Alice", avatar="https://example.test/avatar", now=11)
        store.upsert_user("bob", now=12)
        user = store.get_user("alice")
        self.assertEqual((user["first_login"], user["last_login"], user["name"]), (10, 11, "Alice"))
        self.assertEqual([row["userid"] for row in store.list_users()], ["bob", "alice"])
        self.assertTrue(store.set_user_role("alice", "admin"))
        self.assertEqual(store.get_user("alice")["role"], "admin")
        store.create_session("hash", "alice", "csrf", user_agent="test", created=13, expires=15)
        self.assertEqual(store.get_session("hash", now=14, touch=False)["last_seen"], 13)
        self.assertEqual(store.get_session("hash", now=14)["last_seen"], 14)
        self.assertEqual(store.get_session("hash", now=13)["last_seen"], 14)
        self.assertEqual(store.purge_expired_sessions(15), 1)
        self.assertIsNone(store.get_session("hash", now=15))
        store.create_session("hash", "alice", "csrf", created=16, expires=18)
        self.assertEqual(store.delete_user_sessions("alice"), 1)
        self.assertTrue(store.set_user_status("alice", "disabled"))
        store.upsert_user("alice", name="New", now=20)
        self.assertEqual(store.get_user("alice")["status"], "disabled")
        self.assertEqual(store.get_user("alice")["last_login"], 11)
        self.assertFalse(store.set_user_role("alice", "member"))
        with self.assertRaisesRegex(PermissionError, "停用"):
            store.create_session("new-hash", "alice", "csrf", created=20)

    def test_oauth_state_expires_and_is_consumed_once(self):
        store.create_oauth_state("once", "/editor/one", now=100)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: store.consume_oauth_state("once", now=399), range(6)))
        self.assertEqual(results.count("/editor/one"), 1)
        self.assertEqual(results.count(None), 5)
        store.create_oauth_state("expired", now=100)
        self.assertIsNone(store.consume_oauth_state("expired", now=400))

    def test_usage_day_and_explicit_acl_and_audit_records(self):
        midnight = datetime(2026, 1, 2, 16, tzinfo=timezone.utc).timestamp()
        store.record_usage("alice", "old", model="test-model", created=midnight - 1)
        store.record_usage("alice", "new", model="test-model", created=midnight)
        store.record_usage("alice", "new", model="duplicate", created=midnight)
        store.record_usage("alice", "plan", kind="planning", created=midnight)
        store.record_usage("bob", "bob", created=midnight)
        store.update_usage_state("new", "cancelled", finished=midnight + 1)
        self.assertEqual(store.count_user_daily_usage("alice", "2026-01-02"), 1)
        self.assertEqual(store.count_user_daily_usage("alice", "2026-01-03"), 0)
        self.assertEqual(store.count_user_daily_usage("alice", "2026-01-03", kinds=("planning",)), 1)
        self.assertEqual(store.usage_summary("2026-01-03"), {
            "total": 3, "by_day": {"2026-01-03": 3}, "by_user": {"alice": 2, "bob": 1},
            "by_model": {"": 2, "test-model": 1},
        })
        self.assertIsNone(store.get_template_acl("one"))
        store.set_template_acl("one", "alice", "private")
        created = store.get_template_acl("one")["created"]
        store.set_template_acl("one", "alice", "public")
        acl = store.all_template_acls()["one"]
        self.assertEqual((acl["created"], acl["owner_id"], acl["visibility"]), (created, "alice", "public"))
        store.append_audit("", "login", status="denied", ip="192.0.2.1", ts=5)
        store.append_audit("alice", "template.update", target="one", detail="public", ts=5)
        self.assertEqual(store.list_audit(1)[0]["detail"], "public")
        self.assertEqual([row["status"] for row in store.list_audit()], ["ok", "denied"])


class WeComTest(unittest.TestCase):
    def setUp(self):
        self.config = wecom.WeComConfig(
            corp_id="corp", agent_id=100001, secret="synthetic-secret",
            base_url="https://studio.example.test", api_base="https://api.example.test",
        )

    def test_compatibility_entry_and_dynamic_configuration(self):
        self.assertIs(wecom, infra_wecom)
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(wecom.WeComClient().configured)
            with patch.dict(os.environ, {
                "WECOM_CORP_ID": "corp", "WECOM_AGENT_ID": "100001", "WECOM_SECRET": "synthetic-secret",
                "PPT_STUDIO_BASE_URL": self.config.base_url + "/", "PPT_STUDIO_AUTH_MODE": "wecom",
                "WECOM_API_BASE": self.config.api_base + "/",
            }):
                client = wecom.WeComClient()
                self.assertTrue(client.configured)
                self.assertTrue(client.config.notify_enabled)
                self.assertEqual(client.config.api_base, self.config.api_base)
                self.assertEqual(client.callback_url(), self.config.base_url + "/auth/wecom/callback")
            self.assertFalse(wecom.load_wecom_config().notify_enabled)
        self.assertFalse(wecom.load_wecom_config({
            "PPT_STUDIO_AUTH_MODE": "wecom", "WECOM_NOTIFY_ENABLED": "0",
        }).notify_enabled)
        with self.assertRaisesRegex(wecom.WeComError, "整数编号"):
            wecom.load_wecom_config({"WECOM_AGENT_ID": "not-a-number"})
        with self.assertRaisesRegex(wecom.WeComError, "未正确配置"):
            wecom.WeComClient(wecom.WeComConfig()).get_access_token()
        self.assertNotIn(self.config.secret, repr(self.config))

    def test_login_urls_preserve_encoded_state_and_callback(self):
        client = wecom.WeComClient(self.config)
        state = "测试 & #"
        oauth = urlsplit(client.oauth_authorize_url(state))
        qr = urlsplit(client.qr_login_url(state))
        self.assertEqual((oauth.hostname, oauth.path, oauth.fragment), (
            "open.weixin.qq.com", "/connect/oauth2/authorize", "wechat_redirect",
        ))
        self.assertEqual((qr.hostname, qr.path), ("login.work.weixin.qq.com", "/wwlogin/sso/login"))
        common = {
            "appid": ["corp"], "agentid": ["100001"], "redirect_uri": [client.callback_url()], "state": [state],
        }
        self.assertEqual(parse_qs(oauth.query), {**common, "response_type": ["code"], "scope": ["snsapi_base"]})
        self.assertEqual(parse_qs(qr.query), {**common, "login_type": ["CorpApp"]})

    def test_default_http_transport_encodes_post_and_sets_timeout(self):
        response = Mock()
        response.read.return_value = b'{"errcode": 0}'
        with patch.object(wecom, "build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value = response
            result = wecom._urllib_request("POST", "https://api.example.test", {"title": "完成"}, 8)
        self.assertEqual(result, {"errcode": 0})
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/json; charset=utf-8")
        self.assertIn("完成".encode(), request.data)
        self.assertEqual(build.return_value.open.call_args.kwargs, {"timeout": 8})
        self.assertIsNone(build.call_args.args[0].redirect_request(None, None, 302, "", {}, "https://other.test"))

    def test_token_refresh_window_force_refresh_and_request_contract(self):
        def token(value):
            return {"errcode": 0, "access_token": value, "expires_in": 7200}

        request = Mock(side_effect=[token("first"), token("second"), token("third")])
        client = wecom.WeComClient(self.config, request)
        with patch.object(wecom.time, "monotonic", side_effect=[0, 6900, 6901, 6902]):
            self.assertEqual(client.get_access_token(), "first")
            self.assertEqual(client.get_access_token(), "first")
            self.assertEqual(client.get_access_token(), "second")
            self.assertEqual(client.get_access_token(force_refresh=True), "third")
        self.assertEqual(request.call_count, 3)
        method, url, body, timeout = request.call_args.args
        self.assertEqual((method, urlsplit(url).path, body, timeout), ("GET", "/cgi-bin/gettoken", None, 8))
        self.assertEqual(parse_qs(urlsplit(url).query), {"corpid": ["corp"], "corpsecret": [self.config.secret]})

    def test_token_refresh_is_shared_between_concurrent_callers(self):
        request = Mock(return_value={"errcode": 0, "access_token": "shared", "expires_in": 7200})
        client = wecom.WeComClient(self.config, request)
        barrier = threading.Barrier(8)

        def get_token(_):
            barrier.wait(timeout=5)
            return client.get_access_token()

        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(set(pool.map(get_token, range(8))), {"shared"})
        request.assert_called_once()

    def test_transport_and_invalid_responses_fail_closed(self):
        for result, expected_code in (
            (OSError("private"), "request_failed"),
            ({"access_token": "missing-errcode"}, "invalid_response"),
            ({"errcode": 0, "access_token": "no-expiry"}, "invalid_response"),
            ({"errcode": 40001, "errmsg": "private"}, "token_failed"),
        ):
            with self.subTest(code=expected_code):
                request = Mock(side_effect=[result])
                with self.assertRaises(wecom.WeComError) as error:
                    wecom.WeComClient(self.config, request).get_access_token()
                self.assertEqual(error.exception.code, expected_code)
                self.assertNotIn("private", str(error.exception))

    def authenticated_client(self, *responses):
        request = Mock(side_effect=[
            {"errcode": 0, "access_token": "initial", "expires_in": 7200}, *responses,
        ])
        return wecom.WeComClient(self.config, request), request

    def test_exchange_requires_success_and_internal_userid(self):
        client, request = self.authenticated_client({"errcode": 0, "userid": "alice"})
        self.assertEqual(client.exchange_code("test & code"), "alice")
        method, url, body, timeout = request.call_args.args
        self.assertEqual((method, urlsplit(url).path, body, timeout), ("GET", "/cgi-bin/auth/getuserinfo", None, 8))
        self.assertEqual(parse_qs(urlsplit(url).query)["code"], ["test & code"])
        for payload in ({"openid": "external"}, {"userid": ""}, {"userid": "  "}, {"userid": 1}):
            with self.subTest(payload=payload):
                client, _ = self.authenticated_client({"errcode": 0, **payload})
                with self.assertRaisesRegex(wecom.WeComError, "仅限本企业内部员工") as error:
                    client.exchange_code("code")
                self.assertEqual(error.exception.code, "external_user_denied")
        client, _ = self.authenticated_client({"errcode": 0, "UserId": "legacy_bob"})
        self.assertEqual(client.exchange_code("code-legacy"), "legacy_bob")
        client, _ = self.authenticated_client({"errcode": 40029, "userid": "alice"})
        with self.assertRaises(wecom.WeComError) as error:
            client.exchange_code("bad")
        self.assertEqual(error.exception.errcode, 40029)

    def test_directory_profile_and_only_permission_errors_degrade(self):
        client, request = self.authenticated_client(
            {"errcode": 0, "status": 1, "name": "阿丽", "department": [2, 4], "avatar": "https://avatar.test"},
            {"errcode": 48002},
            {"errcode": 42001},
            {"errcode": 0, "access_token": "tok-refreshed", "expires_in": 7200},
            {"errcode": 0, "status": 1, "name": "重试成功", "department": [3], "avatar": ""},
            {"errcode": 50001},
        )
        self.assertEqual(client.get_user_detail("alice"), {
            "userid": "alice", "name": "阿丽", "department": "2,4", "avatar": "https://avatar.test",
        })
        self.assertEqual(urlsplit(request.call_args.args[1]).path, "/cgi-bin/user/get")
        with self.assertLogs("infra.wecom", level="WARNING"):
            self.assertEqual(client.get_user_detail("alice"), {
                "userid": "alice", "name": "alice", "department": "", "avatar": "",
            })
        self.assertEqual(client.get_user_detail("alice")["name"], "重试成功")
        with self.assertRaises(wecom.WeComError) as error:
            client.get_user_detail("alice")
        self.assertEqual(error.exception.errcode, 50001)

    def test_disabled_and_departed_employees_are_denied(self):
        for payload in (
            {"errcode": 0, "status": 2}, {"errcode": 0, "status": 4},
            {"errcode": 0, "status": 5}, {"errcode": 48002, "status": 5}, {"errcode": 60111},
        ):
            with self.subTest(payload=payload):
                client, _ = self.authenticated_client(payload)
                with self.assertRaisesRegex(wecom.WeComError, "已停用或未激活") as error:
                    client.get_user_detail("alice")
                self.assertEqual(error.exception.code, "user_disabled")
        client, _ = self.authenticated_client({"errcode": 0, "status": None})
        self.assertEqual(client.get_user_detail("alice")["name"], "alice")

    def test_card_payload_and_retries_each_invalid_token_code_once(self):
        for errcode, final_result in ((40014, {"errcode": 0}), (42001, {"errcode": 42001})):
            with self.subTest(errcode=errcode):
                client, request = self.authenticated_client(
                    {"errcode": errcode}, {"errcode": 0, "access_token": "new", "expires_in": 7200},
                    final_result,
                )
                if final_result["errcode"] == 0:
                    self.assertEqual(client.send_textcard("alice", "完成", "任务已完成", "https://studio.example.test"),
                                     final_result)
                else:
                    with self.assertRaises(wecom.WeComError) as error:
                        client.send_textcard("alice", "完成", "任务已完成", "https://studio.example.test")
                    self.assertEqual(error.exception.errcode, 42001)
                self.assertEqual(request.call_count, 4)
                for index, token in ((1, "initial"), (3, "new")):
                    method, url, body, timeout = request.call_args_list[index].args
                    self.assertEqual((method, urlsplit(url).path, timeout), ("POST", "/cgi-bin/message/send", 8))
                    self.assertEqual(parse_qs(urlsplit(url).query), {"access_token": [token]})
                    self.assertEqual(body, {
                        "touser": "alice", "agentid": 100001, "msgtype": "textcard",
                        "textcard": {
                            "title": "完成", "description": "任务已完成", "url": "https://studio.example.test",
                            "btntxt": "查看作品",
                        },
                    })
        client, request = self.authenticated_client({"errcode": 0, "invaliduser": "alice"})
        with self.assertRaises(wecom.WeComError):
            client.send_textcard("alice", "完成", "任务已完成", "https://studio.example.test")
        self.assertEqual(request.call_count, 2)

    def test_async_card_uses_daemon_and_contains_error(self):
        client = wecom.WeComClient(self.config)
        threads = []

        def capture_thread(*args, **kwargs):
            thread = real_thread(*args, **kwargs)
            threads.append(thread)
            return thread

        real_thread = threading.Thread
        with patch.object(wecom.threading, "Thread", side_effect=capture_thread):
            with patch.object(client, "send_textcard", side_effect=RuntimeError("sensitive message")) as send:
                with self.assertLogs("infra.wecom", level="WARNING") as log:
                    self.assertIsNone(client.send_textcard_async("alice", "完成", "说明", "/work", btntxt="打开"))
                    threads[0].join(timeout=5)
        self.assertTrue(threads[0].daemon)
        self.assertFalse(threads[0].is_alive())
        send.assert_called_once_with("alice", "完成", "说明", "/work", btntxt="打开")
        self.assertNotIn("sensitive message", log.output[0])


class EnterpriseAuthTest(TemporaryStore):
    ENV = {"PPT_STUDIO_AUTH_MODE": "mock"}

    def test_compatibility_entry_dynamic_settings_and_beijing_limits(self):
        self.assertIs(auth, infra_auth)
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(auth.auth_mode(), "local")
            with patch.dict(os.environ, {
                "PPT_STUDIO_AUTH_MODE": "wecom", "PPT_STUDIO_ADMINS": " alice,bob,alice ",
            }):
                self.assertEqual(auth.auth_mode(), "wecom")
                self.assertEqual(auth.admin_userids(), {"alice", "bob"})
            self.assertEqual(auth.admin_userids(), set())
        with self.assertRaisesRegex(ValueError, "认证|AUTH_MODE"):
            auth.auth_mode({"PPT_STUDIO_AUTH_MODE": "invalid"})
        self.assertEqual(auth.session_ttl_seconds({}), 7 * 86400)
        self.assertEqual(auth.session_ttl_seconds({"PPT_STUDIO_SESSION_TTL_HOURS": "2"}), 7200)
        with self.assertRaises(ValueError):
            auth.session_ttl_seconds({"PPT_STUDIO_SESSION_TTL_HOURS": "0"})
        self.assertEqual(auth.beijing_day_key(0), "1970-01-01")
        self.assertEqual(auth.beijing_day_key(16 * 3600), "1970-01-02")
        self.assertEqual(auth.user_limits("local", {}), {
            "max_concurrent_prod": 0, "max_concurrent_plan": 0, "daily_limit": 0,
        })
        for mode in ("wecom", "mock"):
            self.assertEqual(auth.user_limits(mode, {})["daily_limit"], 5)
            self.assertEqual(auth.user_limits(mode, {"PPT_STUDIO_DAILY_LIMIT": "0"})["daily_limit"], 0)
        self.assertEqual(auth.user_limits("wecom", {"PPT_STUDIO_DAILY_LIMIT": "7"}), {
            "max_concurrent_prod": 1, "max_concurrent_plan": 2, "daily_limit": 7,
        })

    def test_session_secret_is_atomic_private_and_override_takes_precedence(self):
        secret_path = self.db_path.parent / ".session-secret"
        configured = "a" * 32
        self.assertEqual(auth.session_secret(self.db_path, {"PPT_STUDIO_SESSION_SECRET": configured}), configured.encode())
        self.assertFalse(secret_path.exists())
        with self.assertRaisesRegex(ValueError, "32 字节"):
            auth.session_secret(self.db_path, {"PPT_STUDIO_SESSION_SECRET": "short"})
        barrier = threading.Barrier(8)

        def get_secret(_):
            barrier.wait(timeout=5)
            return auth.session_secret(self.db_path, {})

        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = set(pool.map(get_secret, range(8)))
        key = keys.pop()
        self.assertFalse(keys)
        self.assertEqual(len(key), 32)
        self.assertEqual(secret_path.read_text(), key.hex())
        self.assertEqual(stat.S_IMODE(secret_path.stat().st_mode), 0o600)
        self.assertEqual(list(self.db_path.parent.iterdir()), [secret_path])
        secret_path.write_text("corrupted", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "十六进制"):
            auth.session_secret(self.db_path, {})

    def test_session_cookie_signature_tampering_and_flags(self):
        secret = b"a" * 32
        value = auth.sign_cookie_value("raw-token", secret)
        with patch.object(auth.hmac, "compare_digest", wraps=auth.hmac.compare_digest) as compare:
            self.assertEqual(auth.verify_cookie_value(value, secret), "raw-token")
            self.assertIsNone(auth.verify_cookie_value(value.replace("raw-token", "new-token"), secret))
            self.assertIsNone(auth.verify_cookie_value(value, b"b" * 32))
            self.assertEqual(compare.call_count, 3)
        for invalid in ("", "raw-token", value + ".extra", value[:-1] + "é", value.replace("raw-token", "会话")):
            self.assertIsNone(auth.verify_cookie_value(invalid, secret))
        cookie = auth.format_session_cookie(value, max_age=3600, secure=True)
        self.assertEqual(auth.parse_cookie(f"other=example; {cookie.split(';', 1)[0]}"), value)
        self.assertIsNone(auth.parse_cookie("other=example"))
        self.assertEqual(auth.parse_cookie("custom=x", "custom"), "x")
        for flag in ("HttpOnly", "Path=/", "SameSite=Lax", "Max-Age=3600", "Secure"):
            self.assertIn(flag, cookie)
        cleared = auth.clear_session_cookie(secure=False)
        self.assertIn("Max-Age=0", cleared)
        self.assertNotIn("Secure", cleared)
        self.assertEqual(auth.parse_cookie(cleared.split(";", 1)[0]), "")

    def test_safe_redirect_paths(self):
        for value in (None, "", "https://evil.test", "//evil.test", "/\\evil.test",
                      "/\nevil.test", "/\x7fevil.test", "/%2Fevil.test", "/%5Cevil.test", "/%0Devil.test"):
            with self.subTest(value=value):
                self.assertEqual(auth.sanitize_next(value), "/")
        for value in ("/", "/work?id=1#slide", "/%E6%B5%8B%E8%AF%95", "/?url=https%3A%2F%2Fexample.test"):
            self.assertEqual(auth.sanitize_next(value), value)

    def test_loopback_proxy_https_and_wecom_user_agent(self):
        for loopback in ("127.0.0.1", "::1"):
            self.assertTrue(auth.is_direct_loopback(loopback, {}))
            self.assertFalse(auth.is_direct_loopback(loopback, {"x-forwarded-for": ""}))
        for address in ("127.0.0.2", "::ffff:127.0.0.1", "192.0.2.10"):
            self.assertFalse(auth.is_direct_loopback(address, {}))
        headers = {"x-forwarded-for": "192.0.2.10, 127.0.0.1", "x-forwarded-proto": "https"}
        self.assertEqual(auth.extract_client_ip("127.0.0.1", headers), "127.0.0.1")
        self.assertEqual(auth.extract_client_ip("127.0.0.1", headers, trust_proxy=True), "192.0.2.10")
        self.assertEqual(auth.extract_client_ip("127.0.0.1", {"X-Forwarded-For": "bad, 192.0.2.10"},
                                               trust_proxy=True), "127.0.0.1")
        self.assertFalse(auth.is_https("", headers))
        self.assertTrue(auth.is_https("", headers, trust_proxy=True))
        self.assertFalse(auth.is_https("", {"X-Forwarded-Proto": "https, http"}, trust_proxy=True))
        self.assertTrue(auth.is_https("https://studio.example.test", {}))
        self.assertTrue(auth.is_wecom_user_agent("Mozilla/5.0 WXWork/4.0"))
        self.assertFalse(auth.is_wecom_user_agent("MicroMessenger"))

    def test_csrf_matches_token_and_exact_origin(self):
        self.assertTrue(auth.verify_csrf(auth.LOCAL_ACTOR, {"Origin": "null"}))
        url = "https://studio.example.test"
        for mode in ("wecom", "mock"):
            actor = auth.Actor("alice", "阿丽", "", "", "member", mode, csrf_token="csrf")
            headers = {"x-csrf-token": "csrf"}
            self.assertFalse(auth.verify_csrf(actor, {}, base_url=url))
            self.assertFalse(auth.verify_csrf(actor, {"X-CSRF-Token": "é"}, base_url=url))
            self.assertTrue(auth.verify_csrf(actor, headers, base_url=url))
            with patch.object(auth.hmac, "compare_digest", wraps=auth.hmac.compare_digest) as compare:
                self.assertTrue(auth.verify_csrf(actor, {**headers, "origin": url + ":443"}, base_url=url))
                compare.assert_called_once()
            self.assertTrue(auth.verify_csrf(actor, {**headers, "Origin": "http://localhost:7900"},
                                             host_header="localhost:7900"))
            for origin in ("", "null", "http://studio.example.test", url + ".evil.test",
                           url + ":444", url + "/path", url + "?", "https://user@studio.example.test"):
                with self.subTest(mode=mode, origin=origin):
                    self.assertFalse(auth.verify_csrf(actor, {**headers, "Origin": origin}, base_url=url))
            self.assertFalse(auth.verify_csrf(actor, {**headers, "Origin": url}))
            repeated = Message()
            repeated["X-CSRF-Token"] = "csrf"
            repeated["Origin"] = url
            repeated["Origin"] = "https://evil.test"
            self.assertFalse(auth.verify_csrf(actor, repeated, base_url=url))
        empty = auth.Actor("alice", "", "", "", "member", "mock")
        self.assertFalse(auth.verify_csrf(empty, {}))

    def test_login_session_lifecycle_revocation_and_dynamic_admin(self):
        kwargs = {"db_path": self.db_path, "store_module": store}
        self.assertIs(auth.authenticate_cookie("", **kwargs, environ={}), auth.LOCAL_ACTOR)
        self.assertIsNone(auth.authenticate_cookie("", **kwargs, environ=self.ENV))
        self.assertFalse((self.db_path.parent / ".session-secret").exists())
        env = {**self.ENV, "PPT_STUDIO_ADMINS": "alice", "PPT_STUDIO_SESSION_TTL_HOURS": "1"}
        actor, value, ttl = auth.create_login_session(
            "alice", name="阿丽", department="7", avatar="picture", user_agent="test",
            **kwargs, environ=env, now=100,
        )
        self.assertTrue(actor.is_admin)
        self.assertEqual(ttl, 3600)
        raw = auth.verify_cookie_value(value, auth.session_secret(self.db_path, env))
        self.assertEqual(actor.session_hash, auth.hash_token(raw))
        self.assertNotIn("session_hash", actor.to_public_dict())
        self.assertNotIn(actor.session_hash, actor.to_public_dict().values())
        self.assertEqual(actor.to_public_dict()["csrfToken"], actor.csrf_token)
        self.assertIsNone(store.get_session(raw, now=101))
        entry = store.get_session(actor.session_hash, now=101)
        self.assertEqual((entry["user_agent"], entry["expires"]), ("test", 3700))

        def authenticate(environ=env, now=101, cookie_value=value):
            return auth.authenticate_cookie(f"ppt_session={cookie_value}", **kwargs, environ=environ, now=now)

        self.assertEqual(authenticate(), actor)
        self.assertEqual(authenticate(self.ENV).role, "member")
        self.assertIsNone(authenticate({"PPT_STUDIO_AUTH_MODE": "wecom"}))
        self.assertIsNone(authenticate(cookie_value=value.replace(raw, raw + "x")))
        self.assertIsNotNone(authenticate(now=3699))
        self.assertIsNone(authenticate(now=3700))

        actor, value, _ = auth.create_login_session("alice", **kwargs, environ=env, now=3800)
        self.assertTrue(store.delete_session(actor.session_hash))
        self.assertIsNone(authenticate(now=3801, cookie_value=value))
        actor, value, _ = auth.create_login_session("alice", **kwargs, environ=env, now=3801)
        store.set_user_status("alice", "disabled")
        self.assertIsNone(authenticate(now=3802, cookie_value=value))
        with self.assertRaisesRegex(PermissionError, "停用"):
            auth.create_login_session("alice", **kwargs, environ=env, now=3802)

    def test_login_html_escapes_inputs_and_only_mock_has_form(self):
        page = auth.render_login_page(
            qr_url='https://login.work.weixin.qq.com/test?x="&y=2',
            oauth_url="javascript:alert(1)", error_msg="<script>alert(1)</script>",
        )
        self.assertIn('x=&quot;&amp;y=2', page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>", page)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("<form", page)
        self.assertNotIn("<link", page)
        mock = auth.render_login_page(mode="mock", next_path='/work?x="&y=1')
        self.assertIn('action="/auth/mock/login"', mock)
        self.assertIn('name="next" value="/work?x=&quot;&amp;y=1"', mock)
        self.assertIn('name="next" value="/"', auth.render_login_page(mode="mock", next_path="//other.test"))
        self.assertEqual(dict(auth.security_headers()), {
            "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
        })
        self.assertEqual(dict(auth.security_headers(is_html=True))["X-Frame-Options"], "SAMEORIGIN")
