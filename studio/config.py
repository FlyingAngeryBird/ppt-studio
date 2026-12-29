"""Resolve Studio runtime paths and the environment inherited by the engine."""

import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import fcntl


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PM_ROOT = ROOT / "ppt-master"

TASK_ENV = frozenset({
    "HOME", "PATH", "TMPDIR", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME",
    "PPT_STUDIO_DSH_HOME", "DSH_HOME", "PPT_STUDIO_DSH_MODULES", "DSH_NODE_EXECUTABLE", "PPT_STUDIO_DSH_NODE",
    "PLAYWRIGHT_BROWSERS_PATH",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "DEEPSEEK_API_KEY", "MOONSHOT_API_KEY", "KIMI_API_KEY",
    "IMAGE_BACKEND", "IMAGE_CONCURRENCY", "IMAGE_SEARCH_CONCURRENCY",
    "OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL", "OPENAI_TTS_MODEL",
    "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_BASE_URL",
    "QWEN_API_KEY", "QWEN_MODEL", "QWEN_BASE_URL", "QWEN_TTS_BASE_URL",
    "DASHSCOPE_API_KEY", "ARK_API_KEY", "VOLCENGINE_API_KEY",
    "VOLCENGINE_MODEL", "VOLCENGINE_BASE_URL", "LAS_API_KEY",
    "ZHIPU_API_KEY", "BIGMODEL_API_KEY", "ZHIPU_MODEL", "ZHIPU_BASE_URL",
    "TENCENT_API_KEY", "TOKENHUB_API_KEY", "TENCENT_MODEL", "TENCENT_BASE_URL",
    "MINIMAX_API_KEY", "MINIMAX_MODEL", "MINIMAX_BASE_URL", "MINIMAX_TTS_BASE_URL",
    "ELEVENLABS_API_KEY", "COSYVOICE_API_KEY", "COSYVOICE_TTS_BASE_URL",
    "PEXELS_API_KEY", "PIXABAY_API_KEY",
})


def _parse_env_value(raw):
    value = raw.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    if " #" in value:
        value = value.split(" #", 1)[0].rstrip()
    elif "\t#" in value:
        value = value.split("\t#", 1)[0].rstrip()
    return value.strip('"').strip("'")


def load_env(path, environ, *, allow=None):
    """Supply missing values from a UTF-8 .env file without shell expansion."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export ") and "=" in line[7:]:
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key, value = key.strip(), _parse_env_value(value)
        if key and value and (allow is None or key in allow) and not environ.get(key):
            environ[key] = value


def load_environment(environ=None):
    """Read process, Studio, then allowlisted PPT Master configuration."""
    values = dict(os.environ if environ is None else environ)
    load_env(HERE / ".env", values)
    load_env(PM_ROOT / ".env", values, allow=TASK_ENV)
    return values


def python_executable(pm_root):
    """Use the installed interpreter for subprocesses and isolated checkouts."""
    if override := load_environment().get("PPT_STUDIO_PYTHON"):
        return Path(override).absolute()
    bundled = Path(pm_root) / ".venv/bin/python"
    return bundled if bundled.is_file() else Path(sys.executable).absolute()


@dataclass(frozen=True)
class Paths:
    DATA_DIR: Path
    DB_PATH: Path
    QUOTA_DB: Path
    JOBS_DIR: Path
    PROJECTS_DIR: Path
    INPUTS_DIR: Path
    TEMPLATES_DIR: Path
    DSH_BIN: Path
    ENGINE_POLICIES_DIR: Path


def resolve_paths(environ=None):
    """Recompute defaults at startup or module reload without caching overrides."""
    values = load_environment(environ)

    def path(variable, default):
        raw = values.get(variable)
        if raw:
            return Path(os.path.expanduser(raw)).absolute()
        return Path(default).absolute()

    data = path("PPT_STUDIO_DATA_DIR", ROOT / "data")
    return Paths(
        DATA_DIR=data,
        DB_PATH=path("PPT_STUDIO_DB", data / "db/studio.db"),
        QUOTA_DB=path("PPT_STUDIO_QUOTA_DB", data / "db/model-quota.sqlite"),
        JOBS_DIR=path("PPT_STUDIO_JOBS_DIR", data / "jobs"),
        PROJECTS_DIR=path("PPT_STUDIO_PROJECTS_DIR", PM_ROOT / "projects"),
        INPUTS_DIR=path("PPT_STUDIO_INPUTS_DIR", PM_ROOT / "inputs"),
        TEMPLATES_DIR=path("PPT_STUDIO_TEMPLATES_DIR", PM_ROOT / "skills/ppt-master/templates"),
        DSH_BIN=path("PPT_STUDIO_DSH", ROOT / "engine/dsh.sh"),
        ENGINE_POLICIES_DIR=ROOT / "engine/policies",
    )


if TYPE_CHECKING:
    DATA_DIR: Path
    DB_PATH: Path
    QUOTA_DB: Path
    JOBS_DIR: Path
    PROJECTS_DIR: Path
    INPUTS_DIR: Path
    TEMPLATES_DIR: Path
    DSH_BIN: Path
    ENGINE_POLICIES_DIR: Path


def __getattr__(name):
    if name in Paths.__dataclass_fields__:
        return getattr(resolve_paths(), name)
    raise AttributeError(name)


def require_migrated_data(paths):
    """Avoid starting an empty default store beside a legacy installation."""
    legacy_paths = (
        (HERE / ".studio.db", paths.DB_PATH, paths.DATA_DIR / "db/studio.db"),
        (HERE / ".model-quota.sqlite", paths.QUOTA_DB, paths.DATA_DIR / "db/model-quota.sqlite"),
        (HERE / ".jobs", paths.JOBS_DIR, paths.DATA_DIR / "jobs"),
    )
    for legacy, destination, default in legacy_paths:
        if destination.resolve() == default.resolve() and legacy.exists() and not destination.exists():
            raise RuntimeError(f"请先迁移 {legacy} 到 {destination}。见 README.md 的运行数据迁移说明。")


@contextmanager
def runtime_lock(jobs_dir):
    """Keep the server and offline maintenance from writing the same jobs tree."""
    jobs_dir.mkdir(parents=True, exist_ok=True)
    lock_path = jobs_dir / ".runtime.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("任务目录正在使用，请先停止 Studio 服务或等待维护结束。") from exc
        yield
