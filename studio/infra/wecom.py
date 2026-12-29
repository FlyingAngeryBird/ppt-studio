"""企业微信登录、员工资料和应用消息客户端。"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from http.client import HTTPException
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


_LOG = logging.getLogger(__name__)
_API_BASE = "https://qyapi.weixin.qq.com"
_TIMEOUT = 8
_REFRESH_MARGIN = 300
_INVALID_TOKEN = {40014, 42001}
_DIRECTORY_DENIED = {48001, 48002, 48009, 60011, 60021, 84014}
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class WeComError(RuntimeError):
    def __init__(self, code: str, message: str, errcode: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.errcode = errcode


@dataclass(frozen=True)
class WeComConfig:
    corp_id: str = ""
    agent_id: int = 0
    secret: str = field(default="", repr=False)
    base_url: str = ""
    api_base: str = _API_BASE
    notify_enabled: bool = False
    verify_file_name: str = ""
    verify_file_content: str = field(default="", repr=False)


def load_wecom_config(environ=None) -> WeComConfig:
    env = os.environ if environ is None else environ
    try:
        agent_id = int(env.get("WECOM_AGENT_ID", "").strip() or "0")
    except ValueError as exc:
        raise WeComError("not_configured", "WECOM_AGENT_ID 必须是企业微信应用的整数编号") from exc
    notify_default = "1" if env.get("PPT_STUDIO_AUTH_MODE", "").strip().lower() == "wecom" else "0"
    return WeComConfig(
        corp_id=env.get("WECOM_CORP_ID", "").strip(),
        agent_id=agent_id,
        secret=env.get("WECOM_SECRET", "").strip(),
        base_url=env.get("PPT_STUDIO_BASE_URL", "").strip().rstrip("/"),
        api_base=env.get("WECOM_API_BASE", "").strip().rstrip("/") or _API_BASE,
        notify_enabled=env.get("WECOM_NOTIFY_ENABLED", notify_default).strip() == "1",
        verify_file_name=env.get("WECOM_VERIFY_FILE_NAME", "").strip(),
        verify_file_content=env.get("WECOM_VERIFY_FILE_CONTENT", ""),
    )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # 企业微信的凭据位于 URL 查询参数，重定向由配置方明确处理。
        return None


def _urllib_request(method: str, url: str, body_dict: dict | None, timeout: int) -> dict:
    data = json.dumps(body_dict, ensure_ascii=False).encode("utf-8") if body_dict is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
    request = Request(url, data=data, headers=headers, method=method)
    with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE_BYTES + 1)
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise ValueError("WeCom response exceeded size limit")
        return json.loads(raw.decode("utf-8"))


def _valid_base(url: str) -> bool:
    if any(char.isspace() or ord(char) < 32 or char in "\\?#" for char in url):
        return False
    try:
        parsed = urlsplit(url)
        port = parsed.port
        return (
            parsed.scheme in ("http", "https") and bool(parsed.hostname)
            and parsed.username is None and port != 0
        )
    except ValueError:
        return False


class WeComClient:
    def __init__(self, config=None, http_request=None):
        self.config = load_wecom_config() if config is None else config
        self._http_request = _urllib_request if http_request is None else http_request
        self._lock = threading.Lock()
        self._access_token = ""
        self._expires_at = 0.0

    @property
    def configured(self) -> bool:
        return (
            bool(self.config.corp_id and self.config.secret)
            and self.config.agent_id > 0
            and _valid_base(self.config.api_base)
        )

    def _require_configured(self) -> None:
        if not self.configured:
            raise WeComError("not_configured", "企业微信应用尚未正确配置，请联系管理员")

    def callback_url(self) -> str:
        if not _valid_base(self.config.base_url):
            raise WeComError("not_configured", "请配置有效的企业微信登录回调基址 PPT_STUDIO_BASE_URL")
        return f"{self.config.base_url.rstrip('/')}/auth/wecom/callback"

    def oauth_authorize_url(self, state: str) -> str:
        self._require_configured()
        query = urlencode({
            "appid": self.config.corp_id,
            "redirect_uri": self.callback_url(),
            "response_type": "code",
            "scope": "snsapi_base",
            "state": state,
            "agentid": self.config.agent_id,
        })
        return f"https://open.weixin.qq.com/connect/oauth2/authorize?{query}#wechat_redirect"

    def qr_login_url(self, state: str) -> str:
        self._require_configured()
        query = urlencode({
            "login_type": "CorpApp",
            "appid": self.config.corp_id,
            "agentid": self.config.agent_id,
            "redirect_uri": self.callback_url(),
            "state": state,
        })
        return f"https://login.work.weixin.qq.com/wwlogin/sso/login?{query}"

    def _request(self, method: str, path: str, query: dict, body: dict | None = None) -> dict:
        url = f"{self.config.api_base.rstrip('/')}{path}?{urlencode(query)}"
        try:
            result = self._http_request(method, url, body, _TIMEOUT)
        except (OSError, HTTPException):
            raise WeComError("request_failed", "暂时无法连接企业微信，请稍后重试") from None
        except ValueError:
            raise WeComError("invalid_response", "企业微信返回的数据格式无效") from None
        if not isinstance(result, dict) or type(result.get("errcode")) is not int:
            raise WeComError("invalid_response", "企业微信返回的数据格式无效")
        return result

    def _get_access_token(self, *, force_refresh: bool = False, rejected_token: str = "") -> str:
        self._require_configured()
        with self._lock:
            now = time.monotonic()
            if (
                not force_refresh
                and self._access_token
                and self._access_token != rejected_token
                and self._expires_at - now >= _REFRESH_MARGIN
            ):
                return self._access_token
            result = self._request("GET", "/cgi-bin/gettoken", {
                "corpid": self.config.corp_id,
                "corpsecret": self.config.secret,
            })
            if result["errcode"] != 0:
                raise WeComError("token_failed", "获取企业微信访问令牌失败，请联系管理员", result["errcode"])
            token, lifetime = result.get("access_token"), result.get("expires_in")
            if not isinstance(token, str) or not token.strip() or type(lifetime) is not int or lifetime <= 0:
                raise WeComError("invalid_response", "企业微信返回的访问令牌或有效期无效")
            self._access_token = token
            self._expires_at = now + lifetime
            return token

    def get_access_token(self, force_refresh: bool = False) -> str:
        return self._get_access_token(force_refresh=force_refresh)

    def _authed_request(self, method: str, path: str, query: dict, body: dict | None = None) -> dict:
        token = self.get_access_token()
        result = self._request(method, path, {**query, "access_token": token}, body)
        if result["errcode"] in _INVALID_TOKEN:
            # 并发请求时，直接沿用其他线程已经换取的新令牌。
            token = self._get_access_token(rejected_token=token)
            result = self._request(method, path, {**query, "access_token": token}, body)
        return result

    def exchange_code(self, code: str) -> str:
        if not isinstance(code, str) or not code.strip():
            raise WeComError("invalid_code", "缺少企业微信授权码，请重新登录")
        result = self._authed_request("GET", "/cgi-bin/auth/getuserinfo", {"code": code})
        if result["errcode"] != 0:
            raise WeComError("exchange_failed", "企业微信授权验证失败，请重新登录", result["errcode"])
        userid = result.get("userid") or result.get("UserId")
        if not isinstance(userid, str) or not userid.strip():
            raise WeComError("external_user_denied", "仅限本企业内部员工使用企业微信登录")
        return userid.strip()

    def get_user_detail(self, userid: str) -> dict:
        """Return the employee profile in the string fields used by the Studio store."""
        result = self._authed_request("GET", "/cgi-bin/user/get", {"userid": userid})
        status = result.get("status")
        errcode = result["errcode"]
        if (status is not None and status != 1) or errcode == 60111:
            raise WeComError("user_disabled", "该企业微信账号已停用或未激活", errcode or None)
        if errcode in _DIRECTORY_DENIED:
            _LOG.warning("企业微信通讯录读取权限不足，使用基础员工信息（错误码 %s）", errcode)
            return {"userid": userid, "name": userid, "avatar": "", "department": ""}
        if errcode != 0:
            raise WeComError("user_detail_failed", "获取企业微信员工信息失败，请稍后重试", errcode)
        department = result.get("department")
        if isinstance(department, list):
            department = ",".join(str(value) for value in department if type(value) is int)
        name, avatar = result.get("name"), result.get("avatar")
        return {
            "userid": userid,
            "name": name if isinstance(name, str) and name.strip() else userid,
            "avatar": avatar if isinstance(avatar, str) else "",
            "department": department if isinstance(department, str) else "",
        }

    def send_textcard(self, userid, title, description, url, *, btntxt="查看作品") -> dict:
        if not isinstance(userid, str) or not userid.strip() or userid.strip() == "@all" or "|" in userid:
            raise WeComError("invalid_recipient", "企业微信卡片通知必须指定一名员工")
        body = {
            "touser": userid,
            "agentid": self.config.agent_id,
            "msgtype": "textcard",
            "textcard": {"title": title, "description": description, "url": url, "btntxt": btntxt},
        }
        result = self._authed_request("POST", "/cgi-bin/message/send", {}, body)
        if result["errcode"] != 0 or result.get("invaliduser"):
            raise WeComError("send_failed", "企业微信卡片通知发送失败", result["errcode"] or None)
        return result

    def send_textcard_async(self, userid, title, description, url, *, btntxt="查看作品") -> None:
        def send():
            try:
                self.send_textcard(userid, title, description, url, btntxt=btntxt)
            except WeComError as exc:
                _LOG.warning("企业微信异步通知失败（%s，企业微信错误码 %s）", exc.code, exc.errcode)
            except Exception as exc:
                _LOG.warning("企业微信异步通知失败（%s）", type(exc).__name__)

        try:
            threading.Thread(target=send, name="studio-wecom-notify", daemon=True).start()
        except Exception as exc:
            _LOG.warning("无法启动企业微信异步通知（%s）", type(exc).__name__)
