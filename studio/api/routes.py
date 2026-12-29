"""HTTP routes, SSE and request handling for Studio."""

import importlib.util
import json
import logging
import os
import queue
import re
import secrets
import shutil
import sqlite3
import time
import uuid
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse
from api.responses import PreviewResponses


STATIC_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".woff2": "font/woff2",
}
INDEX_ASSET = re.compile(rb'''((?:href|src)=["'])/static/(styles/[^"'?#]+\.css|js/[^"'?#]+\.js)(?=["'])''')
OAUTH_COOKIE = "ppt_oauth"
OAUTH_TTL = 300
_VISUAL_NEGATIVE_TTL = 60.0
_VISUAL_NEGATIVE_TS = 0.0
_CLIENT_DISCONNECT = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)


def _visual_review_ready(runtime):
    """同时核验 playwright 包和 Chromium 浏览器二进制均已就绪。"""
    global _VISUAL_NEGATIVE_TS
    if runtime._VISUAL_REVIEW_CACHE is True:
        return True
    if importlib.util.find_spec("playwright") is None:
        runtime._VISUAL_REVIEW_CACHE = False
        _VISUAL_NEGATIVE_TS = time.monotonic()
        return False
    if runtime._VISUAL_REVIEW_CACHE is False and (time.monotonic() - _VISUAL_NEGATIVE_TS) < _VISUAL_NEGATIVE_TTL:
        return False
    env_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    roots = [
        Path(env_path) if env_path and env_path != "0" else None,
        Path.home() / "Library/Caches/ms-playwright",
        Path.home() / ".cache/ms-playwright",
        Path(os.environ["LOCALAPPDATA"]) / "ms-playwright" if os.environ.get("LOCALAPPDATA") else None,
    ]
    if env_path == "0":
        spec = importlib.util.find_spec("playwright")
        if spec and spec.submodule_search_locations:
            roots.insert(0, Path(spec.submodule_search_locations[0]) / "driver/package/.local-browsers")
    for base in [r for r in roots if r and r.is_dir()]:
        if any(base.glob("chromium*")):
            runtime._VISUAL_REVIEW_CACHE = True
            return True
    runtime._VISUAL_REVIEW_CACHE = False
    _VISUAL_NEGATIVE_TS = time.monotonic()
    return False


def _capabilities(runtime):
    """告诉运维/前端：外部服务配没配上（只报有无，不泄露值）。"""
    def has(*names):
        return any(bool(os.environ.get(n)) for n in names)
    image_gen = runtime.preflight.image_capability(os.environ)
    return {
        "image_gen": image_gen,
        "image_search": {
            "pexels": has("PEXELS_API_KEY"),
            "pixabay": has("PIXABAY_API_KEY"),
            "fallback": True,
        },
        "visual_review": runtime._visual_review_ready(),
        "visual_review_models": sorted(runtime.engine.VISION_MODELS),
        "ocr": (importlib.util.find_spec("rapidocr") is not None
                and importlib.util.find_spec("onnxruntime") is not None),
        "model_quota": {model: until for model in runtime.engine.MODEL_SELECTIONS if (until := runtime._model_quota(model))},
        "narration": {
            "edge": importlib.util.find_spec("edge_tts") is not None,
            "elevenlabs": has("ELEVENLABS_API_KEY"),
            "minimax": has("MINIMAX_API_KEY"),
            "qwen": has("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
            "cosyvoice": has("COSYVOICE_API_KEY", "DASHSCOPE_API_KEY"),
            "openai": has("OPENAI_API_KEY"),
        },
        "pandoc": bool(shutil.which("pandoc")),
    }


class StudioHandler(PreviewResponses, BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        self._headers_sent = False
        super().setup()
        if hasattr(self.connection, "settimeout"):
            try:
                self.connection.settimeout(60)
            except OSError:
                pass

    def handle_one_request(self):
        self._headers_sent = False
        return super().handle_one_request()

    def end_headers(self):
        super().end_headers()
        self._headers_sent = True

    def log_message(self, *a):
        pass

    def send_response(self, code, message=None):
        super().send_response(code, message)
        for name, value in self.runtime.auth.security_headers(is_html=True):
            self.send_header(name, value)

    def _body(self, code, body, content_type, *, cache="no-store", headers=()):
        if getattr(self, "_headers_sent", False):
            return None
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, code, obj, *, headers=()):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        return self._body(code, body, "application/json; charset=utf-8", headers=headers)

    def _err(self, code, c, msg):
        return self._json(code, {"error": {"code": c, "message": msg}})

    def _send_web_file(self, file, content_type, *, index=False):
        try:
            data = file.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            return self._err(404, "not_found", "文件不存在")
        if index:
            version = quote(self.runtime.ASSET_VERSION, safe="").encode("ascii")
            data = INDEX_ASSET.sub(lambda m: m[1] + b"/static/v/" + version + b"/" + m[2], data)
        return self._body(200, data, content_type, cache="no-store" if index else "no-cache")

    def _static(self, resource):
        raw_parts = resource.split("/")
        if len(raw_parts) >= 3 and raw_parts[0] == "v":
            ver = unquote(raw_parts[1])
            if ver in {"", ".", ".."} or "/" in ver or "\\" in ver or "\x00" in ver:
                return self._err(403, "forbidden", "无权访问文件")
            resource = "/".join(raw_parts[2:])
        decoded = unquote(resource)
        parts = decoded.split("/")
        if any(part in {"", ".", ".."} for part in parts) or "\\" in decoded or "\x00" in decoded:
            return self._err(403, "forbidden", "无权访问文件")
        root = self.runtime.WEB_DIR
        target = root.joinpath(*parts)
        if not self.runtime.delivery.inside(target, root):
            return self._err(403, "forbidden", "无权访问文件")
        content_type = STATIC_TYPES.get(target.suffix.lower())
        if not content_type or not target.is_file():
            return self._err(404, "not_found", "文件不存在")
        return self._send_web_file(target, content_type)

    def _redirect(self, location, *, headers=()):
        location = quote(location, safe="!#$&'()*+,/:;=?@[]%")
        return self._body(302, b"", "text/plain; charset=utf-8", headers=(("Location", location), *headers))

    def _origin_settings(self):
        return {"base_url": os.environ.get("PPT_STUDIO_BASE_URL", "").strip(),
                "host_header": self.headers.get("Host", ""),
                "trust_proxy": os.environ.get("PPT_STUDIO_TRUST_PROXY", "").strip() == "1"}

    def _client_ip(self):
        return self.runtime.auth.extract_client_ip(
            self.client_address[0], self.headers, trust_proxy=self._origin_settings()["trust_proxy"],
        )

    def _secure_cookie(self):
        settings = self._origin_settings()
        return self.runtime.auth.is_https(settings["base_url"], self.headers, trust_proxy=settings["trust_proxy"])

    def _cookie_header(self):
        if hasattr(self.headers, "get_all"):
            values = self.headers.get_all("Cookie")
            if values:
                return "; ".join(values)
        return self.headers.get("Cookie", "")

    def _request_actor(self, *, touch=True):
        return self.runtime.auth.authenticate_cookie(
            self._cookie_header(), db_path=self.runtime.store.DB_PATH, store_module=self.runtime.store,
            touch=touch, touch_interval=60.0 if touch else 0.0,
        )

    def _unauthorized(self):
        return self._json(401, {"error": {"code": "unauthorized", "message": "请先登录", "loginUrl": "/login"}})

    def _verify_csrf(self, actor, path):
        if self.runtime.auth.verify_csrf(actor, self.headers, **self._origin_settings()):
            return
        self.runtime._audit(actor, "csrf_failed", target=path, status="forbidden", ip=self._client_ip())
        raise self.runtime.APIError(403, "csrf_failed", "请求的安全令牌无效，请刷新页面后重试。")

    def _wecom_ua(self):
        return self.runtime.auth.is_wecom_user_agent(self.headers.get("User-Agent"))

    def _login_page(self, mode, next_path="/", *, status=200, error=""):
        qr_url = "/auth/wecom/login?" + urlencode({"mode": "qr", "next": next_path})
        oauth_url = "/auth/wecom/login?" + urlencode({"mode": "oauth", "next": next_path}) if mode == "wecom" else ""
        page = self.runtime.auth.render_login_page(
            mode=mode, qr_url=qr_url, oauth_url=oauth_url, next_path=next_path, error_msg=error,
        )
        return self._body(status, page.encode("utf-8"), "text/html; charset=utf-8")

    def _oauth_cookie(self, value, max_age):
        cookie = SimpleCookie({OAUTH_COOKIE: value})[OAUTH_COOKIE]
        cookie["path"] = "/auth/wecom"
        cookie["httponly"] = True
        cookie["samesite"] = "Lax"
        cookie["max-age"] = max_age
        cookie["secure"] = self._secure_cookie()
        return ("Set-Cookie", cookie.OutputString())

    def _session(self, userid, **profile):
        actor, token, ttl = self.runtime.auth.create_login_session(
            userid, **profile, user_agent=self.headers.get("User-Agent", "")[:1024],
            db_path=self.runtime.store.DB_PATH, store_module=self.runtime.store,
        )
        cookie = self.runtime.auth.format_session_cookie(token, max_age=ttl, secure=self._secure_cookie())
        return actor, ("Set-Cookie", cookie)

    def _wecom_login(self, query, next_path):
        mode = query.get("mode", [""])[0]
        try:
            if mode not in {"", "qr", "oauth"}:
                raise ValueError("登录方式无效，请重新选择。")
            client = self.runtime._wecom_client()
            state, browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            if mode == "oauth" or (not mode and self._wecom_ua()):
                location = client.oauth_authorize_url(state)
            else:
                location = client.qr_login_url(state)
            key = self.runtime.auth.hash_token(f"{state}.{browser}")
            self.runtime.store.create_oauth_state(key, next_path, ttl_seconds=OAUTH_TTL)
            return self._redirect(location, headers=(self._oauth_cookie(browser, OAUTH_TTL),))
        except (ValueError, self.runtime.wecom.WeComError) as exc:
            return self._login_page("wecom", next_path, status=400, error=str(exc))

    def _wecom_callback(self, query):
        next_path = "/"
        userid = ""
        status = 400
        detail = ""
        try:
            states, codes = query.get("state", []), query.get("code", [])
            browser = self.runtime.auth.parse_cookie(self._cookie_header(), OAUTH_COOKIE)
            if len(states) != 1 or not browser or not re.fullmatch(r"[\w-]{43}", states[0], re.ASCII):
                raise ValueError("登录请求已失效，请重新发起企业微信登录。")
            key = self.runtime.auth.hash_token(f"{states[0]}.{browser}")
            redirect_to = self.runtime.store.consume_oauth_state(key)
            if redirect_to is None:
                raise ValueError("登录请求已失效，请重新发起企业微信登录。")
            next_path = self.runtime.auth.sanitize_next(redirect_to)
            if len(codes) != 1:
                raise ValueError("缺少企业微信授权码，请重新登录。")
            client = self.runtime._wecom_client()
            userid = client.exchange_code(codes[0])
            profile = client.get_user_detail(userid)
            actor, cookie = self._session(userid, name=profile["name"], department=profile["department"],
                                          avatar=profile["avatar"])
        except PermissionError as exc:
            status, error, detail = 403, str(exc), "permission_denied"
        except self.runtime.wecom.WeComError as exc:
            status = 403 if exc.code in {"user_disabled", "external_user_denied"} else 400
            error = str(exc)
            detail = f"{exc.code}:{exc.errcode}" if exc.errcode is not None else exc.code
        except ValueError as exc:
            error, detail = str(exc), "invalid_request"
        else:
            self.runtime._audit(actor, "wecom_login", target=userid, ip=self._client_ip())
            return self._redirect(next_path, headers=(cookie, self._oauth_cookie("", 0)))
        self.runtime._audit(None, "wecom_login", target=userid, status="denied", ip=self._client_ip(), detail=detail)
        return self._login_page("wecom", next_path, status=status, error=error)

    def _read_exact_body(self, maximum):
        n = self.content_length(maximum)
        raw = self.rfile.read(n) if n else b""
        if len(raw) != n:
            raise ValueError("请求体传输不完整，请重试。")
        return raw

    def _mock_login(self):
        if not self.runtime.auth.verify_request_origin(self.headers, **self._origin_settings()):
            return self._err(403, "forbidden", "只允许从本站登录。")
        raw = self._read_exact_body(16 * 1024)
        form = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() == "application/x-www-form-urlencoded"
        if form:
            payload = {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
        else:
            payload = json.loads(raw or b"{}")
        if not isinstance(payload, dict):
            raise ValueError("登录信息须为对象。")
        userid = payload.get("userid")
        if not isinstance(userid, str) or not re.fullmatch(r"[\w.@-]{1,128}", userid.strip()):
            raise ValueError("请输入有效的测试员工账号。")
        profile = {key: payload.get(key, "") for key in ("name", "department", "avatar")}
        if any(not isinstance(value, str) or len(value) > 512 for value in profile.values()):
            raise ValueError("测试员工资料无效。")
        next_path = self.runtime.auth.sanitize_next(payload.get("next"))
        try:
            actor, cookie = self._session(userid.strip(), **profile)
        except PermissionError as exc:
            self.runtime._audit(None, "mock_login", target=userid.strip(), status="denied", ip=self._client_ip())
            if form:
                return self._login_page("mock", next_path, status=403, error=str(exc))
            return self._err(403, "forbidden", str(exc))
        self.runtime._audit(actor, "mock_login", ip=self._client_ip())
        if form:
            return self._redirect(next_path, headers=(cookie,))
        return self._json(200, actor.to_public_dict(), headers=(cookie,))

    def _logout(self, actor):
        if self.runtime._is_enterprise_mode():
            if actor is None:
                return self._unauthorized()
            self._verify_csrf(actor, "/auth/logout")
            self.runtime.store.delete_session(actor.session_hash)
            self.runtime._audit(actor, "logout", ip=self._client_ip())
        cookie = self.runtime.auth.clear_session_cookie(secure=self._secure_cookie())
        return self._body(204, b"", "text/plain", headers=(("Set-Cookie", cookie),))

    def _direct_loopback(self):
        if not self.runtime.auth.is_direct_loopback(self.client_address[0], self.headers):
            return False
        # Browser requests with a non-loopback Host must not reach internal render endpoints.
        host = self.headers.get("Host")
        return not host or bool(re.fullmatch(r"(?:localhost|127\.0\.0\.1|\[::1\])(?::[0-9]+)?", host, re.I))

    def do_GET(self):
        try:
            u = urlparse(self.path)
            keep_blanks = u.path in {
                "/login", "/auth/wecom/login", "/auth/wecom/callback", "/api/admin/overview", "/api/admin/audit",
            }
            return self._read(u.path, parse_qs(u.query, keep_blank_values=keep_blanks))
        except self.runtime.APIError as exc:
            return self._json(exc.status, {"error": {"code": exc.code, "message": str(exc)}, **exc.details})
        except _CLIENT_DISCONNECT:
            return None
        except (sqlite3.Error, OSError):
            logging.exception("请求数据读取失败")
            return self._err(503, "storage_unavailable", "服务暂时无法读取数据，请稍后重试。")
        except ValueError as exc:
            return self._err(400, "bad_request", str(exc))
        except Exception:
            logging.exception("GET 请求处理发生未预期异常：%s", self.path)
            return self._err(500, "internal", "服务内部异常，请稍后重试。")

    def _read(self, p, q):
        mode = self.runtime.auth.auth_mode()
        enterprise = mode != "local"
        verify_name = os.environ.get("WECOM_VERIFY_FILE_NAME", "").strip()
        if verify_name and not any(part in verify_name for part in ("/", "\\", "..")) and p == "/" + verify_name:
            content = os.environ.get("WECOM_VERIFY_FILE_CONTENT", "").encode("utf-8")
            return self._body(200, content, "text/plain; charset=utf-8")
        if p.startswith("/api/render/"):
            if not self._direct_loopback():
                self.runtime._audit(None, "render_denied", target=p, status="forbidden", ip=self._client_ip())
                return self._err(403, "forbidden", "渲染接口仅允许本机直连")
            return self._render_host(p)
        if p == "/login":
            next_path = self.runtime.auth.sanitize_next(q.get("next", [""])[0])
            if mode == "local":
                return self._redirect(next_path)
            if mode == "wecom" and self._wecom_ua() and "error" not in q:
                return self._redirect("/auth/wecom/login?" + urlencode({"next": next_path}))
            return self._login_page(mode, next_path, error="登录未完成，请重试。" if "error" in q else "")
        if p in {"/auth/wecom/login", "/auth/wecom/callback"}:
            if mode != "wecom":
                return self._err(404, "not_found", "未知路径")
            if p.endswith("/callback"):
                return self._wecom_callback(q)
            return self._wecom_login(q, self.runtime.auth.sanitize_next(q.get("next", [""])[0]))
        if p == "/api/health":
            if enterprise and not self._direct_loopback():
                actor = self._request_actor()
                if not actor or not actor.is_admin:
                    return self._err(403, "forbidden", "仅管理员可远程访问健康接口")
            return self._health()

        lightweight = (
            p.startswith("/static/")
            or p in {"/api/preview", "/api/slide-preview", "/api/style-preview"}
            or p.endswith("/events")
            or "/editor/images/" in p
            or "/source-page/" in p
        )
        actor = self._request_actor(touch=not lightweight)
        if enterprise and actor is None:
            if p in ("/", "/index.html"):
                login = "/auth/wecom/login" if mode == "wecom" and self._wecom_ua() else "/login"
                return self._redirect(login + "?" + urlencode({"next": self.runtime.auth.sanitize_next(self.path)}))
            if p.startswith(("/api/", "/static/")):
                return self._unauthorized()
            return self._err(404, "not_found", "未知路径")

        if p == "/api/me":
            iso = self.runtime.engine.isolation_status()
            return self._json(200, {
                **actor.to_public_dict(),
                "quota": self.runtime._user_quota_snapshot(actor),
                "policy": self.runtime._user_policy_snapshot(actor),
                "draining": self.runtime.DRAINING,
                "drainReason": self.runtime.DRAIN_REASON,
                "storage": self.runtime.STORAGE,
                "engine": {"available": self.runtime.engine.available() and iso["available"]},
                "capabilities": self.runtime._capabilities(),
                "assetVersion": self.runtime.ASSET_VERSION,
            })
        if p.startswith("/api/admin/"):
            self.runtime._require_admin(actor)
            if p == "/api/admin/status":
                return self._json(200, self.runtime._admin_status())
            if p == "/api/admin/usage":
                return self._json(200, self.runtime._admin_usage(int(q.get("days", ["7"])[0])))
            if p == "/api/admin/overview":
                return self._json(200, self.runtime._admin_overview(int(q.get("days", ["7"])[0]), actor=actor))
            if p == "/api/admin/users":
                return self._json(200, self.runtime._admin_users(
                    q=q.get("q", [""])[0], role=q.get("role", [""])[0], status=q.get("status", [""])[0], actor=actor,
                ))
            if p == "/api/admin/settings":
                return self._json(200, self.runtime._admin_get_settings(actor=actor))
            if p == "/api/admin/audit":
                limit = int(q.get("limit", ["100"])[0] or "100")
                category = q.get("category", ["all"])[0]
                export_format = q.get("format", ["json"])[0]
                if export_format == "csv":
                    return self._body(
                        200, self.runtime._admin_audit_csv(limit, category=category, actor=actor),
                        "text/csv; charset=utf-8",
                        headers=(("Content-Disposition", 'attachment; filename="ppt-studio-audit.csv"'),),
                    )
                if export_format == "json":
                    return self._json(200, self.runtime._admin_audit(limit, category=category, actor=actor))
                raise ValueError("不支持的导出格式。")
            return self._err(404, "not_found", "未知路径")
        return self._read_resource(p, q, actor)

    def _health(self):
        isolation = self.runtime.engine.isolation_status()
        # Take the queue snapshot under the same lock as job admission.
        status = self.runtime._admin_status()
        return self._json(200, {"ok": True, "version": "0.3", "storage": status["storage"],
                                "queue": status["queue"], "draining": status["draining"],
                                "engine": {"name": "dsh", "available": self.runtime.engine.available() and isolation["available"],
                                           "isolation": isolation},
                                "capabilities": self.runtime._capabilities()})

    def _read_resource(self, p, q, actor):
        if p in ("/", "/index.html"):
            versioned = self.runtime._is_enterprise_mode() or bool(os.environ.get("PPT_STUDIO_ASSET_VERSION"))
            return self._send_web_file(self.runtime.WEB_DIR / "index.html", "text/html; charset=utf-8", index=versioned)
        if p.startswith("/static/"):
            return self._static(p.removeprefix("/static/"))
        if p == "/api/uploads/preview" or (upload_page := re.fullmatch(r"/api/uploads/preview/(\d{1,6})", p)):
            index = None if p == "/api/uploads/preview" else int(upload_page[1])
            return self._upload_preview(q.get("path", [""])[0], index, actor=actor)
        scope = q.get("scope", ["mine"])[0]
        def limit(default):
            try:
                return max(1, min(200, int(q.get("limit", [default])[0])))
            except ValueError:
                return default
        if p == "/api/design-spec":
            tid = q.get("id", [""])[0]
            brand = next((item for item in self.runtime.list_templates(actor=actor)
                          if item["kind"] == "brand" and item["id"] == tid), None)
            if brand:
                folder = self.runtime.PM_ROOT / brand["path"]
                spec = folder / "templates" / "design_spec.md"
                if self.runtime.delivery.inside(spec, folder) and spec.is_file():
                    return self._json(200, {"source": spec.read_text(encoding="utf-8", errors="replace")})
            return self._err(404, "not_found", "设计规范不存在")
        if p == "/api/modes":
            return self._json(200, self.runtime.modes())
        if p == "/api/catalogs":
            return self._json(200, self.runtime._catalogs())
        if p == "/api/style-preview":
            return self._style_preview((q.get("id") or [""])[0])
        if p == "/api/tasks":
            return self._json(200, self.runtime.task_list(q.get("state", ["all"])[0], q.get("mode", ["all"])[0],
                                                         limit(50), actor=actor, scope=scope))
        m = re.fullmatch(r"/api/conversations/([A-Za-z0-9_]+)/research/([A-Za-z0-9_]+)", p)
        if m:
            return self._json(200, self.runtime.conversation_research(m[1], m[2], actor=actor))
        if p == "/api/conversations":
            return self._json(200, {"items":self.runtime.conversation_list(limit(20), actor=actor, scope=scope)})
        m = re.fullmatch(r"/api/conversations/([A-Za-z0-9_]+)",p)
        if m:
            return self._json(200, self.runtime.conversation_detail(m[1], actor=actor))
        if p == "/api/templates":
            with self.runtime.JOBS_LOCK:
                items = self.runtime.list_templates(actor=actor)
            return self._json(200, {"items":items})
        if p == "/api/jobs":
            active = q.get("active", ["0"])[0] in ("1", "true")
            with self.runtime.JOBS_LOCK:
                items = [self.runtime.public_job(j) for j in self.runtime.JOBS_STATE.values()
                         if not j.get("hidden") and self.runtime._owner_in_scope(j.get("ownerId"), actor, scope)]
            items = [j for j in items if j.get("agentPhase") in (None, "produce")]
            if active:
                items = [j for j in items if j["state"] not in self.runtime.TERMINAL]
            items.sort(key=lambda j: j["created"], reverse=True)
            return self._json(200, {"items": items})
        if p == "/api/projects":
            with self.runtime.JOBS_LOCK:
                items = self.runtime.list_projects(actor=actor, scope=scope)
            return self._json(200, {"items":items})
        m = re.fullmatch(r"/api/projects/([^/]+)/editor/session", p)
        if m:
            return self._editor_session(unquote(m[1]), q, actor=actor)
        m = re.fullmatch(r"/api/projects/([^/]+)/editor/images/([A-Za-z0-9_]+)", p)
        if m:
            return self._editor_image_read(unquote(m[1]), m[2], actor=actor)
        m = re.fullmatch(r"/api/projects/([^/]+)/(?:slides/(\d+)/text|export/(pdf|png))", p)
        if m:
            return self._postprocess_read(unquote(m[1]), m[2], m[3], q, actor=actor)
        m = re.fullmatch(r"/api/projects/([^/]+)", p)
        if m:
            with self.runtime.JOBS_LOCK:
                return self._json(200, self.runtime._work_for_postprocess(unquote(m[1]), actor=actor))
        m = re.fullmatch(r"/api/projects/([^/]+)/notes", p)
        if m:
            with self.runtime.JOBS_LOCK:
                return self._json(200, self.runtime.project_notes(unquote(m[1]), actor=actor))
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)", p)
        if m:
            j = self.runtime.get_job(m.group(1), actor=actor)
            return self._json(200, j) if j else self._err(404, "not_found", "任务不存在")
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)/artifacts", p)
        if m:
            a = self.runtime.job_artifacts(m.group(1), actor=actor)
            return self._json(200, a) if a else self._err(404, "not_found", "任务不存在")
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)/events", p)
        if m:
            return self._sse(m.group(1), actor=actor)
        m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)/source-page/(\d{1,4})", p)
        if m:
            return self._job_source_page(m.group(1), int(m.group(2)), actor=actor)
        if p in {"/api/preview", "/api/slide-preview"}:
            return self._preview((q.get("path") or [""])[0], project_slide=p == "/api/slide-preview", actor=actor)
        if p == "/api/file":
            return self._file((q.get("path") or [""])[0], actor=actor)
        return self._err(404, "not_found", "未知路径")

    def _sse(self, jid, actor=None):
        q = queue.Queue(maxsize=64)
        with self.runtime.JOBS_LOCK:
            snapshot = self.runtime.get_job(jid, actor=actor)
            if not snapshot:
                return self._err(404, "not_found", "任务不存在")
            self.runtime.JOBS_SUBS.setdefault(jid, []).append(q)
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store" if self.runtime._is_enterprise_mode() else "no-cache")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()

            def send(obj):
                self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()

            send(snapshot)
            if snapshot.get("state") in self.runtime.TERMINAL:
                return
            while not self.runtime.SHUTTING_DOWN:
                try:
                    ev = q.get(timeout=20)
                except queue.Empty:
                    self.wfile.write(b"event: ping\ndata: {}\n\n")
                    self.wfile.flush()
                    continue
                if ev.get("__end__"):
                    return
                send(ev)
                if ev.get("state") in self.runtime.TERMINAL:
                    return
        except (*_CLIENT_DISCONNECT, OSError):
            pass
        finally:
            with self.runtime.JOBS_LOCK:
                subs = self.runtime.JOBS_SUBS.get(jid)
                if subs is not None:
                    if q in subs:
                        subs.remove(q)
                    if not subs:
                        self.runtime.JOBS_SUBS.pop(jid, None)

    def _upload(self, q, actor=None):
        """原始字节上传：POST /api/uploads?name=xxx.docx，body 为文件内容。"""
        original = (q.get("name") or [""])[0].replace("\x00", "")
        ext = Path(original).suffix.lower()
        if ext not in self.runtime.UPLOAD_EXT:
            raise self.runtime.APIError(400,"unsupported_type",f"不支持的文件类型：{original or '未提供文件名'}")
        n = self.content_length(200 * 1024 * 1024)
        if not n:
            raise ValueError("文件为空。")
        name = re.sub(r"[^\w.-]", "_", Path(original).stem)[:100].lstrip(".") or "材料"
        directory = self.runtime.INPUTS / uuid.uuid4().hex
        directory.mkdir(parents=True)
        dest = directory / (name + ext)
        try:
            with dest.open("xb") as f:
                remaining = n
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024,remaining))
                    if not chunk:
                        raise ValueError("文件上传不完整，请重试。")
                    f.write(chunk)
                    remaining -= len(chunk)
            rel = str(dest.relative_to(self.runtime.PM_ROOT))
            owner = self.runtime._resolve_actor(actor).userid if self.runtime._is_enterprise_mode() else ""
            self.runtime.store.register_upload(rel, original, owner_id=owner)
        except Exception:
            shutil.rmtree(directory)
            raise
        return self._json(201, {"path":rel,"name":original,"size":n})

    SAMPLE = {
        "TITLE": "年度经营分析", "SUBTITLE": "2026 年第三季度 · 管理层汇报", "DATE": "2026.12",
        "PAGE_TITLE": "本期核心结论", "CONTENT_AREA": "要点一\n要点二\n要点三",
        "KEY_MESSAGE": "一句话结论", "SOURCE": "来源：内部数据",
        "CHAPTER_NUM": "01", "CHAPTER_TITLE": "第一章", "CHAPTER_DESC": "章节说明",
        "CLOSING_MESSAGE": "谢谢", "CONTACT_LINE": "联系人 · 部门",
        "FOOTER_NOTE": "内部资料 · 请勿外传", "PAGE_NUM": "01",
        "KPI_1": "128", "KPI_2": "35%", "KPI_3": "4.2x", "KPI_4": "96%",
        "LEFT_CONTENT": "左侧要点\n支持论据", "RIGHT_CONTENT": "右侧要点\n对比结论",
        "STEP_1": "第一步", "STEP_2": "第二步", "STEP_3": "第三步", "STEP_4": "第四步",
        "BLOCK_1": "模块一", "BLOCK_2": "模块二", "BLOCK_3": "模块三",
        "X_AXIS": "横轴", "Y_AXIS": "纵轴",
        "QUADRANT_1": "象限一", "QUADRANT_2": "象限二", "QUADRANT_3": "象限三", "QUADRANT_4": "象限四",
    }

    def content_length(self, maximum):
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            raise self.runtime.APIError(411, "length_required", "暂不支持分块传输编码，请携带 Content-Length。")
        raw_len = self.headers.get("Content-Length")
        n = int(raw_len) if raw_len else 0
        if not 0 <= n <= maximum:
            raise ValueError("请求内容超出大小限制。")
        return n

    def do_POST(self):
        self.do_write()

    def do_DELETE(self):
        self.do_write()

    def do_write(self):
        self.close_connection = True
        try:
            u = urlparse(self.path)
            if u.path == "/auth/mock/login" and self.command == "POST":
                if self.runtime.auth.auth_mode() != "mock":
                    return self._err(404, "not_found", "未知路径")
                return self._mock_login()
            if u.path == "/auth/logout" and self.command == "POST":
                return self._logout(self._request_actor())
            if not u.path.startswith("/api/"):
                return self._err(404, "not_found", "未知路径")
            if u.path.startswith("/api/render/") and not self._direct_loopback():
                self.runtime._audit(None, "render_denied", target=u.path, status="forbidden", ip=self._client_ip())
                return self._err(403, "forbidden", "渲染接口仅允许本机直连")
            actor = self._request_actor()
            if actor is None:
                return self._unauthorized()
            if self.runtime._is_enterprise_mode():
                self._verify_csrf(actor, u.path)
            if u.path.startswith("/api/admin/"):
                self.runtime._require_admin(actor)
            else:
                self.runtime.require_storage()
            if u.path == "/api/uploads" and self.command == "POST":
                return self._upload(parse_qs(u.query), actor=actor)
            m_img = re.fullmatch(r"/api/projects/([^/]+)/editor/images", u.path) if self.command == "POST" else None
            if m_img:
                return self._editor_image_upload(unquote(m_img[1]), parse_qs(u.query), actor=actor)
            max_body = 2 * 1024 * 1024 if re.fullmatch(r"/api/projects/[^/]+/postprocess", u.path) else 256 * 1024
            raw_body = self._read_exact_body(max_body)
            payload = json.loads(raw_body or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("请求内容须为 JSON 对象。")
            if self.command == "POST" and u.path == "/api/blueprint-preview":
                return self._json(200, self.runtime.preview_blueprint(payload, actor=actor))
            if self.command == "POST" and (match := re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)/draft", u.path)):
                result = self.runtime.draft_copy(match[1], payload, actor=actor)
                return self._json(201 if payload.get("action") == "copy" else 200, result)
            with self.runtime.JOBS_LOCK:
                if self.command == "POST":
                    if u.path == "/api/admin/drain":
                        return self._json(200, self.runtime._set_draining(
                            payload.get("draining"), payload.get("reason", ""), actor=actor, ip=self._client_ip()))
                    if u.path == "/api/admin/settings":
                        self.runtime.require_storage()
                        return self._json(200, self.runtime._admin_update_settings(
                            payload, actor=actor, ip=self._client_ip()))
                    employee = re.fullmatch(r"/api/admin/users/([^/]+)/(status|role|override)", u.path)
                    if employee:
                        self.runtime.require_storage()
                        userid, field = unquote(employee[1]), employee[2]
                        if field == "override":
                            record = self.runtime._admin_set_user_override(
                                userid, payload, actor=actor, ip=self._client_ip())
                        elif field == "role":
                            record = self.runtime._admin_set_user_role(
                                userid, payload.get("role"), actor=actor, ip=self._client_ip())
                        else:
                            record = self.runtime._admin_set_user_status(
                                userid, payload.get("status"), actor=actor, ip=self._client_ip())
                        return self._json(200, record)
                    visibility = re.fullmatch(r"/api/admin/templates/([^/]+)/visibility", u.path)
                    if visibility:
                        return self._json(200, self.runtime._admin_set_template_visibility(
                            unquote(visibility[1]), payload.get("visibility"), actor=actor, ip=self._client_ip()))
                    job = None
                    if u.path == "/api/jobs":
                        job = self.runtime.create_job(payload, actor=actor)
                    if u.path == "/api/agent-turns":
                        return self._json(201,self.runtime.create_agent_turn(payload, actor=actor))
                    m = re.fullmatch(r"/api/jobs/([A-Za-z0-9_]+)/(retry|cancel)",u.path)
                    if m and m[2] == "cancel":
                        return self._json(202,self.runtime.request_cancel(m[1], actor=actor))
                    if m and m[2] == "retry":
                        job = self.runtime.retry_job(m[1], actor=actor)
                    if job:
                        jid = job["id"]
                        return self._json(201, {"id":jid,"state":job["state"],"poll":f"/api/jobs/{jid}",
                                               "events":f"/api/jobs/{jid}/events"})
                    m = re.fullmatch(r"/api/projects/([^/]+)/postprocess", u.path)
                    if m:
                        return self._json(201, self.runtime.create_postprocess_job(unquote(m[1]), payload, actor=actor))
                    m = re.fullmatch(r"/api/projects/([^/]+)/rename",u.path)
                    if m:
                        pid = unquote(m[1])
                        if not self.runtime._is_enterprise_mode() and pid not in {p["id"] for p in self.runtime.list_projects()}:
                            return self._err(404,"not_found","作品不存在")
                        title = payload.get("title")
                        if not isinstance(title,str):
                            raise ValueError("标题不能为空")
                        return self._json(200,self.runtime.rename_project(pid, title, actor=actor))
                else:
                    m = re.fullmatch(r"/api/(jobs|projects)/([^/]+)",u.path)
                    if m:
                        remove = self.runtime.remove_job if m[1] == "jobs" else self.runtime.delete_project
                        remove(unquote(m[2]), actor=actor, ip=self._client_ip())
                        self.send_response(204)
                        return self.end_headers()
            return self._err(404,"not_found","未知路径")
        except self.runtime.APIError as exc:
            return self._json(exc.status, {"error":{"code":exc.code,"message":str(exc)},**exc.details})
        except _CLIENT_DISCONNECT:
            return None
        except (TypeError, ValueError) as exc:
            return self._err(400,"bad_request",str(exc))
        except sqlite3.Error:
            logging.exception("任务存储写入失败")
            return self._err(503,"storage_unavailable","任务存储暂时无法写入。")
        except OSError:
            logging.exception("文件写入失败")
            return self._err(500,"internal","文件操作失败。")
        except Exception:
            logging.exception("写请求处理发生未预期异常：%s %s", self.command, self.path)
            return self._err(500,"internal","服务内部异常，请稍后重试。")
