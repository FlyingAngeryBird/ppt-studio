"""Studio 登录会话、请求校验与独立登录页。"""

import hashlib
import hmac
import html
import inspect
import ipaddress
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import unquote, urlsplit


_COOKIE_NAME = "ppt_session"
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]+")
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_CONTROL_PATTERN = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_BEIJING = timezone(timedelta(hours=8))
_SECRET_CACHE_LOCK = threading.Lock()
_SECRET_CACHE: dict[str, tuple[tuple[int, int, int], bytes]] = {}


@dataclass(frozen=True)
class Actor:
    userid: str
    name: str
    department: str
    avatar: str
    role: str
    auth_mode: str
    csrf_token: str = field(default="", repr=False)
    session_hash: str = field(default="", repr=False)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    def to_public_dict(self) -> dict:
        return {
            "userid": self.userid,
            "name": self.name,
            "department": self.department,
            "avatar": self.avatar,
            "role": self.role,
            "isAdmin": self.is_admin,
            "authMode": self.auth_mode,
            "csrfToken": self.csrf_token,
        }


LOCAL_ACTOR = Actor("local", "本地用户", "", "", "admin", "local")


def auth_mode(environ=None) -> str:
    env = os.environ if environ is None else environ
    mode = env.get("PPT_STUDIO_AUTH_MODE", "local").strip().lower()
    if mode not in ("local", "wecom", "mock"):
        raise ValueError("PPT_STUDIO_AUTH_MODE 必须为 local、wecom 或 mock")
    return mode


def admin_userids(environ=None) -> set[str]:
    env = os.environ if environ is None else environ
    return {userid for value in env.get("PPT_STUDIO_ADMINS", "").split(",") if (userid := value.strip())}


def is_env_admin(userid: str, environ=None) -> bool:
    return userid in admin_userids(environ)


def _read_session_secret(path: Path) -> bytes:
    cache_key = str(path.resolve())
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("会话密钥必须保存为普通文件")
        stat_key = (st.st_ino, st.st_mtime_ns, st.st_size)
        with _SECRET_CACHE_LOCK:
            cached = _SECRET_CACHE.get(cache_key)
            if cached is not None and cached[0] == stat_key:
                return cached[1]
    except FileNotFoundError:
        raise
    except OSError:
        stat_key = None

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("会话密钥必须保存为普通文件")
        if stat.S_IMODE(info.st_mode) != 0o600:
            try:
                os.fchmod(file.fileno(), 0o600)
            except PermissionError:
                pass
        encoded = file.read(65)
        if not re.fullmatch(rb"[0-9a-fA-F]{64}", encoded):
            raise ValueError("会话密钥文件必须包含 64 位十六进制字符")
        secret_bytes = bytes.fromhex(encoded.decode("ascii"))
        stat_key = (info.st_ino, info.st_mtime_ns, info.st_size)
    with _SECRET_CACHE_LOCK:
        _SECRET_CACHE[cache_key] = (stat_key, secret_bytes)
    return secret_bytes


def session_secret(db_path, environ=None) -> bytes:
    env = os.environ if environ is None else environ
    configured = env.get("PPT_STUDIO_SESSION_SECRET", "").encode("utf-8")
    if configured:
        if len(configured) < 32:
            raise ValueError("PPT_STUDIO_SESSION_SECRET 必须至少包含 32 字节")
        return configured

    path = Path(db_path).parent / ".session-secret"
    try:
        return _read_session_secret(path)
    except FileNotFoundError:
        pass

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".session-secret-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(secrets.token_hex(32).encode("ascii"))
            file.flush()
            os.fsync(file.fileno())
        try:
            # 发布完整文件，保留其他进程已经发布的密钥。
            os.link(temp_name, path)
        except FileExistsError:
            pass
    finally:
        os.unlink(temp_name)
    return _read_session_secret(path)


def _int_setting(env, name: str, default: int, minimum: int) -> int:
    try:
        raw = env.get(name, "").strip()
        value = int(raw) if raw else default
        if value >= minimum:
            return value
    except ValueError:
        pass
    raise ValueError(f"{name} 必须是大于或等于 {minimum} 的整数")


def session_ttl_seconds(environ=None) -> int:
    env = os.environ if environ is None else environ
    return _int_setting(env, "PPT_STUDIO_SESSION_TTL_HOURS", 168, 1) * 3600


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def sign_cookie_value(raw_token: str, secret: bytes) -> str:
    if not _TOKEN_PATTERN.fullmatch(raw_token):
        raise ValueError("会话令牌必须使用 URL 安全字符")
    signature = hmac.new(secret, raw_token.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{raw_token}.{signature}"


def verify_cookie_value(cookie_value: str, secret: bytes) -> str | None:
    raw_token, _, signature = (cookie_value or "").partition(".")
    if not _TOKEN_PATTERN.fullmatch(raw_token) or not _SHA256_PATTERN.fullmatch(signature):
        return None
    expected = sign_cookie_value(raw_token, secret)
    return raw_token if hmac.compare_digest(expected, cookie_value) else None


def parse_cookie(cookie_header: str | list[str] | None, name: str = _COOKIE_NAME) -> str | None:
    """RFC-6265 tolerant cookie parser resilient to corporate/SSO cookies containing spaces or UTF-8."""
    if not cookie_header:
        return None
    raw = "; ".join(cookie_header) if isinstance(cookie_header, (list, tuple)) else str(cookie_header)
    for part in raw.split(";"):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k.strip() != name:
            continue
        val = v.strip()
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = val[1:-1]
        return val
    return None


def format_session_cookie(value: str, *, max_age: int, secure: bool) -> str:
    cookie = SimpleCookie({_COOKIE_NAME: value})
    morsel = cookie[_COOKIE_NAME]
    morsel["path"] = "/"
    morsel["httponly"] = True
    morsel["samesite"] = "Lax"
    morsel["max-age"] = max_age
    morsel["secure"] = secure
    return morsel.OutputString()


def clear_session_cookie(*, secure: bool) -> str:
    return format_session_cookie("", max_age=0, secure=secure)


def sanitize_next(raw_next: str | None) -> str:
    if not isinstance(raw_next, str) or len(raw_next) > 512 or _CONTROL_PATTERN.search(raw_next) or "\\" in raw_next:
        return "/"
    if not raw_next.startswith("/") or raw_next.startswith("//"):
        return "/"
    # 校验编码后的路径边界，保留原查询串和合法百分号编码。
    path = unquote(raw_next.split("?", 1)[0].split("#", 1)[0])
    if path.startswith("//") or _CONTROL_PATTERN.search(path) or "\\" in path:
        return "/"
    return raw_next


def is_wecom_user_agent(user_agent: str | None) -> bool:
    return "wxwork" in (user_agent or "").lower()


def _header_values(headers, name: str) -> list[str]:
    if headers is None:
        return []
    name = name.lower()
    return [value for key, value in headers.items() if key.lower() == name]


def _header(headers, name: str) -> str:
    values = _header_values(headers, name)
    return values[0] if len(values) == 1 else ""


def is_direct_loopback(client_ip: str, headers) -> bool:
    return client_ip in ("127.0.0.1", "::1") and not any(
        _header_values(headers, name)
        for name in ("X-Forwarded-For", "X-Real-IP", "Forwarded", "X-Forwarded-Proto", "X-Forwarded-Host")
    )


def extract_client_ip(remote_ip: str, headers, *, trust_proxy: bool = False) -> str:
    if trust_proxy:
        forwarded = _header(headers, "X-Forwarded-For").split(",", 1)[0].strip()
        if forwarded and "%" not in forwarded:
            try:
                ipaddress.ip_address(forwarded)
            except ValueError:
                pass
            else:
                return forwarded
    return remote_ip


def is_https(base_url: str, headers, *, trust_proxy: bool = False) -> bool:
    origin = _origin(base_url, allow_path=True)
    return bool(origin and origin[0] == "https") or (
        trust_proxy and _header(headers, "X-Forwarded-Proto").strip().lower() == "https"
    )


def _origin(url: str, *, allow_path: bool = False) -> tuple[str, str, int] | None:
    if not url or _CONTROL_PATTERN.search(url) or any(c.isspace() or c == "\\" for c in url):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            return None
        if not allow_path and (parsed.path or "?" in url or "#" in url):
            return None
        port = parsed.port
        if port is None:
            port = 443 if parsed.scheme == "https" else 80
        return parsed.scheme, parsed.hostname, port
    except ValueError:
        return None


def verify_csrf(actor: Actor, headers, *, base_url: str = "", host_header: str = "", trust_proxy: bool = False) -> bool:
    if actor.auth_mode == "local":
        return True
    if actor.auth_mode not in ("wecom", "mock") or not actor.csrf_token:
        return False
    token = _header(headers, "X-CSRF-Token")
    if not hmac.compare_digest(token.encode("utf-8"), actor.csrf_token.encode("utf-8")):
        return False
    return verify_request_origin(headers, base_url=base_url, host_header=host_header, trust_proxy=trust_proxy)


def verify_request_origin(headers, *, base_url: str = "", host_header: str = "", trust_proxy: bool = False) -> bool:
    origins = _header_values(headers, "Origin")
    if not origins:
        return _header(headers, "Sec-Fetch-Site") != "cross-site"
    if len(origins) != 1:
        return False
    if base_url:
        expected = _origin(base_url, allow_path=True)
    else:
        scheme = "https" if is_https("", headers, trust_proxy=trust_proxy) else "http"
        expected = _origin(f"{scheme}://{host_header}")
    return expected is not None and _origin(origins[0]) == expected


def beijing_day_key(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts, _BEIJING).date().isoformat()


def user_limits(mode: str, environ=None) -> dict[str, int]:
    env = os.environ if environ is None else environ
    production, planning = (1, 2) if mode == "wecom" else (0, 0)
    daily = 5 if mode in ("wecom", "mock") else 0
    return {
        "max_concurrent_prod": _int_setting(env, "PPT_STUDIO_USER_MAX_CONCURRENT_PROD", production, 0),
        "max_concurrent_plan": _int_setting(env, "PPT_STUDIO_USER_MAX_CONCURRENT_PLAN", planning, 0),
        "daily_limit": _int_setting(env, "PPT_STUDIO_DAILY_LIMIT", daily, 0),
    }


def _make_actor(user: dict, mode: str, csrf_token: str, token_hash: str, environ) -> Actor:
    role = "admin" if is_env_admin(user["userid"], environ) or user.get("role") == "admin" else "member"
    return Actor(
        user["userid"], user["name"] or user["userid"], user["department"], user["avatar"],
        role, mode, csrf_token, token_hash,
    )


def authenticate_cookie(
    cookie_header, *, db_path, store_module, environ=None, now=None, touch: bool = True, touch_interval: float = 0.0,
) -> Actor | None:
    mode = auth_mode(environ)
    if mode == "local":
        return LOCAL_ACTOR
    cookie = parse_cookie(cookie_header)
    if not cookie or not cookie.startswith(f"{mode}_"):
        return None
    raw_token = verify_cookie_value(cookie, session_secret(db_path, environ))
    if raw_token is None:
        return None
    token_hash = hash_token(raw_token)
    get_session_kwargs = {"now": now, "touch": touch}
    if touch_interval > 0:
        try:
            params = inspect.signature(store_module.get_session).parameters
            if "touch_interval" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
                get_session_kwargs["touch_interval"] = touch_interval
        except (TypeError, ValueError):
            pass
    session = store_module.get_session(token_hash, **get_session_kwargs)
    if not session:
        return None
    user = store_module.get_user(session["userid"])
    if not user or user["status"] != "active":
        return None
    return _make_actor(user, mode, session["csrf_token"], token_hash, environ)


def create_login_session(
    userid, *, name="", department="", avatar="", user_agent="", db_path, store_module,
    environ=None, now=None,
) -> tuple[Actor, str, int]:
    mode = auth_mode(environ)
    if mode == "local":
        raise PermissionError("本地模式无需创建登录会话")
    ttl = session_ttl_seconds(environ)
    secret = session_secret(db_path, environ)
    now = time.time() if now is None else now
    raw_token = f"{mode}_{secrets.token_urlsafe(32)}"
    token_hash = hash_token(raw_token)
    csrf_token = secrets.token_urlsafe(32)
    store_module.upsert_user(
        userid, name=name or userid, department=department, avatar=avatar, role="member", now=now,
    )
    store_module.create_session(
        token_hash, userid, csrf_token, user_agent=user_agent, created=now, expires=now + ttl,
    )
    stored = store_module.get_user(userid) or {
        "userid": userid, "name": name, "department": department, "avatar": avatar,
    }
    actor = _make_actor(stored, mode, csrf_token, token_hash, environ)
    return actor, sign_cookie_value(raw_token, secret), ttl


def render_login_page(*, qr_url="", oauth_url="", error_msg="", mode="wecom", next_path="/") -> str:
    escape = html.escape
    error = f'<p class="error" role="alert">{escape(error_msg)}</p>' if error_msg else ""
    if mode == "mock":
        next_value = escape(sanitize_next(next_path))
        title = "测试登录"
        controls = f"""
<form method="post" action="/auth/mock/login">
  <input type="hidden" name="next" value="{next_value}">
  <label for="userid">员工账号</label>
  <input id="userid" name="userid" autocomplete="username" required>
  <button type="submit">登录测试工作区</button>
</form>"""
    else:
        title = "使用企业微信登录"
        links = []
        for url, label in ((qr_url, "使用企业微信扫码"), (oauth_url, "在企业微信中登录")):
            if not isinstance(url, str) or not url:
                continue
            origin = _origin(url, allow_path=True)
            is_safe_relative = url.startswith("/auth/") and sanitize_next(url) == url
            if (origin and origin[0] == "https") or is_safe_relative:
                links.append(f'<a href="{escape(url)}">{label}</a>')
        controls = "\n".join(links) or "<p>企业微信登录暂不可用，请联系管理员。</p>"

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PPT Studio · {title}</title>
<style>
* {{ box-sizing: border-box; }}
body {{ margin: 0; padding: 24px; min-height: 100vh; display: grid; place-items: center;
  font: 1rem/1.6 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  color: #232044; background: #f5f4fa; }}
main {{ width: min(100%, 28rem); padding: clamp(24px, 7vw, 48px); background: #fff;
  border: 1px solid #ddd9ee; border-block-start: 5px solid #5b43ac; }}
.brand {{ margin: 0; color: #5b43ac; font-weight: 700; }}
h1 {{ margin: 0.25em 0 0.8em; font-size: clamp(1.45rem, 6vw, 2rem); line-height: 1.25; }}
label {{ display: block; font-weight: 600; }}
input, a, button {{ display: block; width: 100%; border-radius: 4px; font: inherit; }}
input {{ margin: 0.25em 0 1em; padding: 0.55em 0.7em; border: 1px solid #827a9c; }}
a, button {{ padding: 0.55em 0.8em; border: 1px solid #5b43ac; background: #5b43ac;
  color: #fff; cursor: pointer; text-align: center; text-decoration: none; font-weight: 650; }}
a + a {{ margin-top: 0.6em; background: #fff; color: #5b43ac; }}
:focus-visible {{ outline: 3px solid #5b43ac; outline-offset: 3px; }}
.error {{ color: #9a243c; overflow-wrap: anywhere; }}
</style>
</head>
<body><main>
<p class="brand">PPT Studio</p>
<h1>{title}</h1>
{error}
{controls}
</main></body>
</html>"""


def security_headers(*, is_html: bool = False) -> list[tuple[str, str]]:
    headers = [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin")]
    if is_html:
        headers.append(("X-Frame-Options", "SAMEORIGIN"))
    return headers
