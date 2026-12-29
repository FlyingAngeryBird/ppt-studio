"""Static capability checks shared by the Studio catalogs and task admission."""

import re
from collections.abc import Mapping
from datetime import datetime
from urllib.parse import urlsplit


# These providers' credentials are forwarded to PPT Master by Studio's worker.
_IMAGE_KEYS = {
    "openai": ("OPENAI_API_KEY",),
    "gemini": ("GEMINI_API_KEY",),
    "qwen": ("QWEN_API_KEY", "DASHSCOPE_API_KEY"),
    "volcengine": ("ARK_API_KEY", "VOLCENGINE_API_KEY", "LAS_API_KEY"),
    "zhipu": ("ZHIPU_API_KEY", "BIGMODEL_API_KEY"),
    "tencent": ("TENCENT_API_KEY", "TOKENHUB_API_KEY"),
    "minimax": ("MINIMAX_API_KEY",),
}
_IMAGE_ALIASES = {
    "openai-compatible": "openai", "openai_compatible": "openai", "google": "gemini",
    "alibaba": "qwen", "dashscope": "qwen", "ark": "volcengine", "doubao": "volcengine",
    "seedream": "volcengine", "bigmodel": "zhipu", "glm": "zhipu", "glm-image": "zhipu",
    "tokenhub": "tencent", "hunyuan": "tencent", "tencentmaas": "tencent", "minimaxi": "minimax",
}
_ACCOUNT_QUOTA_CODE = "AccountQuotaExceeded"
_ACCOUNT_QUOTA_MARKER = re.compile(r"\bAccountQuotaExceeded\b")
_ACCOUNT_QUOTA_RESET = re.compile(
    r"\bit will reset at\s+([0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\s*[+-][0-9]{2}:?[0-9]{2}|Z))"
    r"(?=$|[\s,.;)\]}\"'])", re.IGNORECASE
)


def account_quota_reset(error: Mapping[str, object] | None) -> int | None:
    """Return the provider's explicit account quota reset timestamp in seconds."""
    if not isinstance(error, Mapping) or not isinstance(message := error.get("message"), str):
        return None
    if error.get("code") != _ACCOUNT_QUOTA_CODE and not _ACCOUNT_QUOTA_MARKER.search(message):
        return None
    match = _ACCOUNT_QUOTA_RESET.search(message)
    if not match:
        return None
    raw = match[1].strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        return int(datetime.fromisoformat(raw.replace(" ", "T", 1).replace(" +", "+").replace(" -", "-")).timestamp())
    except (ValueError, OverflowError, OSError):
        try:
            return int(datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S %z").timestamp())
        except (ValueError, OverflowError, OSError):
            return None


def _has(env, names):
    return any(env.get(name, "").strip() for name in names)


def image_capability(env: Mapping[str, str]) -> dict:
    """Report the configured provider's credentials and reference-edit support."""
    name = env.get("IMAGE_BACKEND", "").strip().lower()
    backend = _IMAGE_ALIASES.get(name, name)
    configured = {provider: _has(env, keys) for provider, keys in _IMAGE_KEYS.items()}
    if backend not in _IMAGE_KEYS:
        return {**configured, "backend": None, "ready": False, "reference_edit": False,
                "reason": "unsupported_backend" if name else "missing_backend"}

    keys = _IMAGE_KEYS[backend]
    reference_edit = backend in {"openai", "gemini", "volcengine"}
    if backend == "volcengine":
        url = env.get("VOLCENGINE_BASE_URL", "").strip()
        try:
            endpoint = urlsplit(url)
        except ValueError:
            return {**configured, "backend": backend, "ready": False, "reference_edit": False,
                    "reason": "invalid_endpoint"}
        host = endpoint.hostname or ""
        if url and (endpoint.scheme not in {"http", "https"} or not host):
            return {**configured, "backend": backend, "ready": False, "reference_edit": False,
                    "reason": "invalid_endpoint"}
        ark_keys = ("ARK_API_KEY", "VOLCENGINE_API_KEY")
        las = ".las." in host or (not url and _has(env, ("LAS_API_KEY",)) and not _has(env, ark_keys))
        if las:
            keys = ("LAS_API_KEY", "VOLCENGINE_API_KEY")
            reference_edit = False
        elif host == "ark.cn-beijing.volces.com" and endpoint.path.rstrip("/") in {
            "/api/plan/v3", "/api/plan/v3/images/generations",
        }:
            keys = ("VOLCENGINE_API_KEY",)
        else:
            keys = ark_keys

    ready = _has(env, keys)
    return {**configured, "backend": backend, "ready": ready, "reference_edit": ready and reference_edit,
            "reason": None if ready else "missing_backend_credentials"}


def option_issues(options: Mapping[str, object], *, image_gen_ready: bool, renderer_ready: bool,
                  model_can_read_images: bool, narration_ready: bool) -> dict[str, str]:
    """Return missing capabilities for explicitly enabled production options."""
    problems = {}
    image_usage = options.get("imageUsage")
    if isinstance(image_usage, list) and "ai" in image_usage and not image_gen_ready:
        problems["imageUsage"] = "AI 生成配图需要先配置所选生图服务的密钥。"
    if options.get("visualReview") is True:
        if not renderer_ready:
            problems["visualReview"] = "视觉巡检需要安装 Playwright 和匹配的 Chromium。"
        elif not model_can_read_images:
            problems["visualReview"] = "视觉巡检需要能读取页面截图的模型，请调整制作模型。"
    if options.get("narrationAudio") is True and not narration_ready:
        problems["narrationAudio"] = "AI 旁白需要配置这条制作流程使用的语音服务。"
    return problems
