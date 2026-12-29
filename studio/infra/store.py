#!/usr/bin/env python3
"""任务持久化：SQLite 作为任务的单一真相源。

设计要点：
- 一行一个任务，``data`` 存完整 JSON，字段与任务目录的 ``<id>/status.json`` 一致；
- 单进程多线程下用一把 RLock 串行化写入，WAL 模式保证崩溃可恢复；
- 首次启动把任务目录中的历史状态快照导入，老记录不丢。
"""
import json
import math
import random
import sqlite3
import threading
import time
from collections.abc import Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import config

from .auth import beijing_day_key

HERE = config.HERE
DB_PATH = config.resolve_paths().DB_PATH

_LOCK = threading.RLock()
_CONN = None
_CONN_PATH = None


def is_transient_lock_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.OperationalError):
        return False
    msg = str(exc).lower()
    return "locked" in msg or "busy" in msg


@contextmanager
def _write_tx(retries: int = 5):
    """Run an atomic BEGIN IMMEDIATE write transaction with jittered retry on SQLITE_BUSY/LOCKED."""
    with _LOCK:
        conn = _connect()
        attempt = 0
        while True:
            try:
                conn.execute("BEGIN IMMEDIATE")
                break
            except sqlite3.OperationalError as exc:
                if not is_transient_lock_error(exc) or attempt >= retries:
                    raise
                time.sleep(0.03 * (2 ** attempt) + random.uniform(0, 0.03))
                attempt += 1
        try:
            yield conn
            conn.commit()
        except BaseException:
            try:
                if conn.in_transaction:
                    conn.rollback()
            except sqlite3.Error:
                pass
            raise


def _enterprise_core(conn: sqlite3.Connection) -> None:
    """Expand the original schema without rewriting existing job or upload data."""
    if "owner_id" not in {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}:
        conn.execute("ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
    if "owner_id" not in {row[1] for row in conn.execute("PRAGMA table_info(uploads)")}:
        conn.execute("ALTER TABLE uploads ADD COLUMN owner_id TEXT NOT NULL DEFAULT ''")
    statements = (
        "CREATE INDEX IF NOT EXISTS idx_jobs_owner_created ON jobs(owner_id, created DESC)",
        "CREATE INDEX IF NOT EXISTS idx_uploads_owner ON uploads(owner_id)",
        """CREATE TABLE IF NOT EXISTS users (
               userid TEXT PRIMARY KEY NOT NULL,
               name TEXT NOT NULL, department TEXT NOT NULL, avatar TEXT NOT NULL,
               role TEXT NOT NULL CHECK(role IN ('member', 'admin')),
               status TEXT NOT NULL CHECK(status IN ('active', 'disabled')),
               first_login REAL NOT NULL, last_login REAL NOT NULL, updated REAL NOT NULL
           )""",
        """CREATE TABLE IF NOT EXISTS sessions (
               token_hash TEXT PRIMARY KEY NOT NULL, userid TEXT NOT NULL,
               csrf_token TEXT NOT NULL, user_agent TEXT NOT NULL,
               created REAL NOT NULL, expires REAL NOT NULL, last_seen REAL NOT NULL
           )""",
        "CREATE INDEX IF NOT EXISTS idx_sessions_userid ON sessions(userid)",
        "CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires)",
        """CREATE TABLE IF NOT EXISTS oauth_states (
               state TEXT PRIMARY KEY NOT NULL, redirect_to TEXT NOT NULL,
               created REAL NOT NULL, expires REAL NOT NULL
           )""",
        "CREATE INDEX IF NOT EXISTS idx_oauth_states_expires ON oauth_states(expires)",
        """CREATE TABLE IF NOT EXISTS usage_ledger (
               id INTEGER PRIMARY KEY AUTOINCREMENT, userid TEXT NOT NULL,
               job_id TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, mode TEXT NOT NULL,
               model TEXT NOT NULL, state TEXT NOT NULL, day_key TEXT NOT NULL,
               created REAL NOT NULL, finished REAL
           )""",
        "CREATE INDEX IF NOT EXISTS idx_usage_user_day ON usage_ledger(userid, day_key, kind, state)",
        "CREATE INDEX IF NOT EXISTS idx_usage_day ON usage_ledger(day_key)",
        """CREATE TABLE IF NOT EXISTS template_acl (
               template_id TEXT PRIMARY KEY NOT NULL, owner_id TEXT NOT NULL,
               visibility TEXT NOT NULL CHECK(visibility IN ('public', 'private')),
               created REAL NOT NULL, updated REAL NOT NULL
           )""",
        "CREATE INDEX IF NOT EXISTS idx_template_acl_owner ON template_acl(owner_id)",
        """CREATE TABLE IF NOT EXISTS audit_logs (
               id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, userid TEXT NOT NULL,
               action TEXT NOT NULL, target TEXT NOT NULL, status TEXT NOT NULL,
               ip TEXT NOT NULL, detail TEXT NOT NULL
           )""",
        "CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_logs(ts DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS idx_audit_user_ts ON audit_logs(userid, ts DESC)",
    )
    for statement in statements:
        conn.execute(statement)


def _admin_governance(conn: sqlite3.Connection) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS system_settings (
               key TEXT PRIMARY KEY NOT NULL, value_json TEXT NOT NULL,
               updated_by TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS user_overrides (
               userid TEXT PRIMARY KEY NOT NULL, daily_limit INTEGER, max_concurrent_prod INTEGER,
               note TEXT NOT NULL DEFAULT '', updated_by TEXT NOT NULL DEFAULT '', updated_at REAL NOT NULL
           )"""
    )


MIGRATIONS = (
    (1, "001_enterprise_core", _enterprise_core),
    (2, "002_admin_governance", _admin_governance),
)


def _migrate(conn: sqlite3.Connection) -> None:
    """Apply ordered migrations inside the caller's SQLite write transaction."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)"
    )
    applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
    for version, name, migration in MIGRATIONS:
        if version not in applied:
            migration(conn)
            conn.execute("INSERT INTO schema_migrations VALUES (?, ?, ?)", (version, name, time.time()))


def _connect():
    """Open and migrate the configured database while the caller holds _LOCK."""
    global _CONN, _CONN_PATH
    db_path = Path(DB_PATH).absolute()
    if _CONN is not None and _CONN_PATH != db_path:
        _CONN.close()
        _CONN = None
    if _CONN is None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout=15000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS jobs (
                           id          TEXT PRIMARY KEY,
                           data        TEXT NOT NULL,
                           state       TEXT,
                           agent_phase TEXT,
                           mode        TEXT,
                           created     REAL,
                           updated     REAL
                       )"""
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created DESC)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state)")
                conn.execute("CREATE TABLE IF NOT EXISTS removed (id TEXT PRIMARY KEY)")
                conn.execute("CREATE TABLE IF NOT EXISTS uploads (path TEXT PRIMARY KEY, name TEXT NOT NULL)")
                conn.execute("CREATE TABLE IF NOT EXISTS removed_retries (original TEXT PRIMARY KEY, retry TEXT)")
                _migrate(conn)
                conn.commit()
            except BaseException:
                if conn.in_transaction:
                    conn.rollback()
                raise
        except Exception:
            conn.close()
            raise
        _CONN = conn
        _CONN_PATH = db_path
    return _CONN


def upsert_many(jobs):
    with _write_tx() as conn:
        for job in jobs:
            _upsert_row(job, conn=conn)


def upsert(job):
    upsert_many([job])


def _upsert_row(job, *, conn=None):
    """写入或更新一个任务（整体 JSON 覆盖）。"""
    if not job or not job.get("id"):
        return
    data = json.dumps(job, ensure_ascii=False)
    with _LOCK:
        active = conn or _connect()
        active.execute(
            "INSERT INTO jobs(id, data, state, agent_phase, mode, created, updated, owner_id)"
            " VALUES(?,?,?,?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET"
            "   data=excluded.data, state=excluded.state, agent_phase=excluded.agent_phase,"
            "   mode=excluded.mode, updated=excluded.updated, owner_id=excluded.owner_id",
            (
                job["id"], data, job.get("state"), job.get("agentPhase"), job.get("mode"),
                float(job.get("created") or 0), float(job.get("updated") or 0),
                str(job.get("ownerId") or ""),
            ),
        )


def get(job_id):
    with _LOCK:
        row = _connect().execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return None
    try:
        parsed = json.loads(row[0])
        return parsed if isinstance(parsed, dict) and isinstance(parsed.get("id"), str) else None
    except ValueError:
        return None


def all_jobs(limit=500):
    with _LOCK:
        rows = _connect().execute(
            "SELECT data FROM jobs ORDER BY created DESC LIMIT ?", (int(limit),)
        ).fetchall()
    jobs = []
    for (data,) in rows:
        try:
            parsed = json.loads(data)
            if isinstance(parsed, dict) and isinstance(parsed.get("id"), str):
                jobs.append(parsed)
        except ValueError:
            continue
    return jobs


def delete(job_id, retry_of=None):
    with _write_tx() as conn:
        conn.execute("INSERT OR IGNORE INTO removed VALUES(?)", (job_id,))
        if retry_of:
            conn.execute("INSERT OR REPLACE INTO removed_retries VALUES(?,?)", (retry_of, job_id))
        cur = conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        return cur.rowcount > 0


def count():
    with _LOCK:
        return _connect().execute("SELECT COUNT(*) FROM jobs").fetchone()[0]


def import_legacy(jobs_dir):
    """把旧版 ``.jobs/*/status.json`` 导入数据库；已存在的跳过。返回导入条数。"""
    jobs_dir = Path(jobs_dir)
    if not jobs_dir.is_dir():
        return 0
    imported = 0
    with _LOCK:
        existing = {row[0] for row in _connect().execute("SELECT id FROM jobs UNION SELECT id FROM removed")}
    for path in sorted(jobs_dir.glob("*/status.json")):
        try:
            job = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(job, dict) or job.get("id") != path.parent.name or job["id"] in existing:
            continue
        job.setdefault("id", path.parent.name)
        if job.get("state") == "done" and not job.get("commit"):
            job["deliveryStatus"] = "needs_review"
        upsert(job)
        imported += 1
    return imported

def register_upload(path: str, name: str, owner_id: str = "") -> None:
    """Register an uploaded path with its optional enterprise owner."""
    _text(owner_id, "上传归属", allow_empty=True)
    with _write_tx() as conn:
        conn.execute("INSERT INTO uploads(path, name, owner_id) VALUES (?, ?, ?)", (path, name, owner_id))


def uploaded(path):
    with _LOCK:
        return _connect().execute("SELECT name FROM uploads WHERE path=?", (path,)).fetchone()


def upload_record(path: str) -> dict | None:
    """Return the registered path, filename and ownerId for an upload."""
    _text(path, "上传路径")
    with _LOCK:
        row = _connect().execute("SELECT path, name, owner_id FROM uploads WHERE path=?", (path,)).fetchone()
    return {"path": row[0], "name": row[1], "ownerId": row[2]} if row else None


def writable():
    with _write_tx() as conn:
        conn.execute("DELETE FROM removed WHERE 0")

def retry_id(original):
    with _LOCK:
        row = _connect().execute("SELECT retry FROM removed_retries WHERE original=?", (original,)).fetchone()
        return row[0] if row else None


def _text(value: str, label: str, *, allow_empty: bool = False) -> None:
    if not isinstance(value, str):
        raise TypeError(f"{label}必须为字符串")
    if not allow_empty and not value.strip():
        raise ValueError(f"{label}不能为空")


def _timestamp(value: float | None) -> float:
    if value is None:
        return time.time()
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("时间戳必须为数字")
    if not math.isfinite(value):
        raise ValueError("时间戳必须为有限值")
    return float(value)


def _limit(value: int) -> int:
    if type(value) is not int:
        raise TypeError("查询上限必须为整数")
    if not 0 <= value <= 2**63 - 1:
        raise ValueError("查询上限超出有效范围")
    return value


def _records(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> sqlite3.Cursor:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return cursor.execute(sql, params)


def schema_version() -> int:
    """Return the highest applied migration version for the configured database."""
    with _LOCK:
        return _connect().execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def upsert_user(
    userid: str, *, name: str = "", department: str = "", avatar: str = "",
    role: str = "member", status: str = "active", now: float | None = None,
) -> None:
    """Synchronize a login profile while preserving first login, delegated roles and suspensions."""
    _text(userid, "员工账号")
    _text(name, "姓名", allow_empty=True)
    _text(department, "部门", allow_empty=True)
    _text(avatar, "头像", allow_empty=True)
    if role not in ("member", "admin"):
        raise ValueError("员工角色必须为 member 或 admin")
    if status not in ("active", "disabled"):
        raise ValueError("员工状态必须为 active 或 disabled")
    ts = _timestamp(now)
    with _write_tx() as conn:
        conn.execute(
            """INSERT INTO users(userid, name, department, avatar, role, status, first_login, last_login, updated)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(userid) DO UPDATE SET
                   name=excluded.name, department=excluded.department, avatar=excluded.avatar,
                   status=excluded.status, last_login=excluded.last_login, updated=excluded.updated
               WHERE users.status='active'""",
            (userid, name, department, avatar, role, status, ts, ts, ts),
        )


def get_user(userid: str) -> dict | None:
    """Return an employee record with the users table's field names."""
    _text(userid, "员工账号")
    with _LOCK:
        row = _records(_connect(), "SELECT * FROM users WHERE userid=?", (userid,)).fetchone()
    return dict(row) if row else None


def list_users(limit: int | None = 500) -> list[dict]:
    """List employees by most recent login, with a stable tie-breaking order."""
    with _LOCK:
        return [
            dict(row) for row in _records(
                _connect(), "SELECT * FROM users ORDER BY last_login DESC, userid LIMIT ?",
                (-1 if limit is None else _limit(limit),),
            )
        ]


def set_user_status(userid: str, status: str) -> bool:
    """Explicitly enable or disable an existing employee and report whether it exists."""
    _text(userid, "员工账号")
    if status not in ("active", "disabled"):
        raise ValueError("员工状态必须为 active 或 disabled")
    with _write_tx() as conn:
        return conn.execute(
            "UPDATE users SET status=?, updated=? WHERE userid=?", (status, time.time(), userid)
        ).rowcount > 0


def set_user_role(userid: str, role: str, *, allow_disabled_demotion: bool = False) -> bool:
    """Change an employee's role. Only an explicit demotion can affect a suspended account."""
    _text(userid, "员工账号")
    if role not in ("member", "admin"):
        raise ValueError("员工角色必须为 member 或 admin")
    with _write_tx() as conn:
        return conn.execute(
            "UPDATE users SET role=?, updated=? WHERE userid=? AND (status='active' OR ?)",
            (role, time.time(), userid, allow_disabled_demotion and role == "member"),
        ).rowcount > 0


def get_system_settings() -> dict[str, Any]:
    with _LOCK:
        return {key: json.loads(value) for key, value in _connect().execute(
            "SELECT key, value_json FROM system_settings"
        )}


def set_system_settings(values: dict[str, Any], *, updated_by: str = "", now: float | None = None) -> None:
    _text(updated_by, "更新人", allow_empty=True)
    timestamp = _timestamp(now)
    with _write_tx() as conn:
        conn.executemany(
            """INSERT INTO system_settings(key, value_json, updated_by, updated_at) VALUES (?, ?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
                   updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
            ((key, json.dumps(value, ensure_ascii=False, allow_nan=False), updated_by, timestamp)
             for key, value in values.items()),
        )


def clear_system_settings(keys: Sequence[str] | None = None) -> int:
    with _write_tx() as conn:
        if keys is None:
            return conn.execute("DELETE FROM system_settings").rowcount
        return conn.executemany("DELETE FROM system_settings WHERE key=?", ((key,) for key in keys)).rowcount


def get_user_override(userid: str) -> dict | None:
    _text(userid, "员工账号")
    with _LOCK:
        row = _records(_connect(), "SELECT * FROM user_overrides WHERE userid=?", (userid,)).fetchone()
    return dict(row) if row else None


def all_user_overrides() -> dict[str, dict]:
    with _LOCK:
        return {row["userid"]: dict(row) for row in _records(_connect(), "SELECT * FROM user_overrides")}


def set_user_override(
    userid: str, *, daily_limit: int | None = None, max_concurrent_prod: int | None = None,
    note: str = "", updated_by: str = "", now: float | None = None,
) -> None:
    _text(userid, "员工账号")
    _text(updated_by, "更新人", allow_empty=True)
    for value, maximum, label in (
        (daily_limit, 1000, "每日制作额度"), (max_concurrent_prod, 20, "制作并发上限"),
    ):
        if value is not None and (type(value) is not int or not 0 <= value <= maximum):
            raise ValueError(f"{label}须为空或 0 至 {maximum} 的整数。")
    if not isinstance(note, str) or len(note) > 120:
        raise ValueError("特批备注须为最多 120 字的字符串。")
    if daily_limit is None and max_concurrent_prod is None and not note.strip():
        delete_user_override(userid)
        return
    with _write_tx() as conn:
        conn.execute(
            """INSERT INTO user_overrides(userid, daily_limit, max_concurrent_prod, note, updated_by, updated_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(userid) DO UPDATE SET
                   daily_limit=excluded.daily_limit, max_concurrent_prod=excluded.max_concurrent_prod,
                   note=excluded.note, updated_by=excluded.updated_by, updated_at=excluded.updated_at""",
            (userid, daily_limit, max_concurrent_prod, note, updated_by, _timestamp(now)),
        )


def delete_user_override(userid: str) -> bool:
    _text(userid, "员工账号")
    with _write_tx() as conn:
        return conn.execute("DELETE FROM user_overrides WHERE userid=?", (userid,)).rowcount > 0


def create_session(
    token_hash: str, userid: str, csrf_token: str, *, user_agent: str = "",
    created: float | None = None, expires: float | None = None,
) -> None:
    """Store a session for an active employee, using a seven-day default expiry."""
    _text(token_hash, "会话令牌摘要")
    _text(userid, "员工账号")
    _text(csrf_token, "CSRF 令牌")
    _text(user_agent, "客户端标识", allow_empty=True)
    created = _timestamp(created)
    expires = created + 7 * 86400 if expires is None else _timestamp(expires)
    with _write_tx() as conn:
        cursor = conn.execute(
            """INSERT INTO sessions(token_hash, userid, csrf_token, user_agent, created, expires, last_seen)
               SELECT ?, userid, ?, ?, ?, ?, ? FROM users WHERE userid=? AND status='active'""",
            (token_hash, csrf_token, user_agent, created, expires, created, userid),
        )
        if not cursor.rowcount:
            raise PermissionError("该员工账号不存在或已停用")


def get_session(token_hash: str, *, now: float | None = None, touch: bool = True, touch_interval: float = 0.0) -> dict | None:
    """Read a nonexpired session and optionally record its latest observation."""
    _text(token_hash, "会话令牌摘要")
    if type(touch) is not bool:
        raise TypeError("是否更新会话访问时间必须为布尔值")
    ts = _timestamp(now)
    with _LOCK:
        row = _records(_connect(), "SELECT * FROM sessions WHERE token_hash=?", (token_hash,)).fetchone()
        if row is None:
            return None
        if row["expires"] <= ts:
            with _write_tx() as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash=? AND expires<=?", (token_hash, ts))
            return None
        session = dict(row)
        should_touch = (
            touch
            and ts > row["last_seen"]
            and (touch_interval <= 0 or (ts - row["last_seen"]) >= touch_interval)
        )
        if should_touch:
            with _write_tx() as conn:
                changed = conn.execute(
                    "UPDATE sessions SET last_seen=MAX(last_seen, ?) WHERE token_hash=? AND expires>?",
                    (ts, token_hash, ts),
                )
                if not changed.rowcount:
                    return None
                updated_row = conn.execute(
                    "SELECT last_seen FROM sessions WHERE token_hash=?", (token_hash,)
                ).fetchone()
                if updated_row is not None:
                    session["last_seen"] = updated_row[0]
        return session


def delete_session(token_hash: str) -> bool:
    """Revoke one hashed session token and report whether it existed."""
    _text(token_hash, "会话令牌摘要")
    with _write_tx() as conn:
        return conn.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,)).rowcount > 0


def delete_user_sessions(userid: str) -> int:
    """Revoke every session belonging to an employee and return the number removed."""
    _text(userid, "员工账号")
    with _write_tx() as conn:
        return conn.execute("DELETE FROM sessions WHERE userid=?", (userid,)).rowcount


def purge_expired_sessions(now: float | None = None) -> int:
    """Delete sessions at or beyond their fixed expiration."""
    ts = _timestamp(now)
    with _write_tx() as conn:
        return conn.execute("DELETE FROM sessions WHERE expires<=?", (ts,)).rowcount


def create_oauth_state(state: str, redirect_to: str = "/", *, ttl_seconds: int = 300, now: float | None = None) -> None:
    """Persist an OAuth challenge and its expiry for one subsequent callback."""
    _text(state, "OAuth state")
    _text(redirect_to, "登录返回路径")
    if type(ttl_seconds) is not int or ttl_seconds <= 0:
        raise ValueError("OAuth state 有效期必须为正整数秒")
    ts = _timestamp(now)
    with _write_tx() as conn:
        conn.execute("DELETE FROM oauth_states WHERE expires<=?", (ts,))
        conn.execute(
            "INSERT INTO oauth_states(state, redirect_to, created, expires) VALUES (?, ?, ?, ?)",
            (state, redirect_to, ts, ts + ttl_seconds),
        )


def consume_oauth_state(state: str, *, now: float | None = None) -> str | None:
    """Purge expired challenges and atomically consume the requested state once."""
    _text(state, "OAuth state")
    ts = _timestamp(now)
    with _write_tx() as conn:
        conn.execute("DELETE FROM oauth_states WHERE expires<=?", (ts,))
        row = conn.execute("SELECT redirect_to FROM oauth_states WHERE state=?", (state,)).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM oauth_states WHERE state=?", (state,))
        return row[0]


def record_usage(
    userid: str, job_id: str, *, kind: str = "production", mode: str = "", model: str = "",
    state: str = "queued", day_key: str = "", created: float | None = None,
    jobs: Sequence[dict] = (),
) -> None:
    """Record usage and optionally commit the submitted job and its predecessor together."""
    _text(userid, "员工账号")
    _text(job_id, "任务编号")
    _text(kind, "用量类别")
    _text(mode, "任务模式", allow_empty=True)
    _text(model, "模型", allow_empty=True)
    _text(state, "任务状态")
    _text(day_key, "统计日期", allow_empty=True)
    ts = _timestamp(created)
    with _write_tx() as conn:
        for job in jobs:
            _upsert_row(job, conn=conn)
        conn.execute(
            """INSERT INTO usage_ledger(userid, job_id, kind, mode, model, state, day_key, created)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(job_id) DO NOTHING""",
            (userid, job_id, kind, mode, model, state, day_key or beijing_day_key(ts), ts),
        )


def update_usage_state(job_id: str, state: str, *, finished: float | None = None) -> None:
    """Update a ledger entry's state and record the completion time if available."""
    _text(job_id, "任务编号")
    _text(state, "任务状态")
    if finished is not None or state in ("done", "failed", "cancelled", "orphaned"):
        finished = _timestamp(finished)
    with _write_tx() as conn:
        conn.execute(
            "UPDATE usage_ledger SET state=?, finished=? WHERE job_id=?", (state, finished, job_id)
        )


def _daily_usage_filter(day_key: str, kinds: Sequence[str], exclude_states: Sequence[str]) -> str:
    _text(day_key, "统计日期")
    for values in (kinds, exclude_states):
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise TypeError("用量类别和排除状态必须为字符串序列")
        for value in values:
            _text(value, "用量类别或排除状态")
    sql = f"day_key=? AND kind IN ({', '.join('?' for _ in kinds)})"
    if exclude_states:
        sql += f" AND state NOT IN ({', '.join('?' for _ in exclude_states)})"
    return sql


def count_user_daily_usage(
    userid: str, day_key: str, *, kinds: Sequence[str] = ("production",),
    exclude_states: Sequence[str] = ("cancelled", "orphaned"),
) -> int:
    """Count matching job kinds for the employee and date, excluding specified states."""
    _text(userid, "员工账号")
    filters = _daily_usage_filter(day_key, kinds, exclude_states)
    if not kinds:
        return 0
    with _LOCK:
        return _connect().execute(
            f"SELECT COUNT(*) FROM usage_ledger WHERE userid=? AND {filters}",
            (userid, day_key, *kinds, *exclude_states),
        ).fetchone()[0]


def count_daily_usage_by_user(
    day_key: str, *, kinds: Sequence[str] = ("production",), exclude_states: Sequence[str] = ("cancelled", "orphaned"),
) -> dict[str, int]:
    filters = _daily_usage_filter(day_key, kinds, exclude_states)
    if not kinds:
        return {}
    with _LOCK:
        return dict(_connect().execute(
            f"SELECT userid, COUNT(*) FROM usage_ledger WHERE {filters} GROUP BY userid",
            (day_key, *kinds, *exclude_states),
        ))


def usage_summary(since_day_key: str, *, through_day_key: str | None = None) -> dict:
    """Return ledger counts as by_day, by_user and by_model maps plus a total."""
    _text(since_day_key, "统计起始日期")
    filters = "day_key>=?"
    params = (since_day_key,)
    if through_day_key is not None:
        _text(through_day_key, "统计截止日期")
        filters += " AND day_key<=?"
        params += (through_day_key,)
    with _LOCK:
        rows = _connect().execute(
            f"""WITH recent AS (SELECT day_key, userid, model FROM usage_ledger WHERE {filters})
               SELECT 'by_day' AS dimension, day_key AS label, COUNT(*) FROM recent GROUP BY day_key
               UNION ALL SELECT 'by_user', userid, COUNT(*) FROM recent GROUP BY userid
               UNION ALL SELECT 'by_model', model, COUNT(*) FROM recent GROUP BY model
               ORDER BY dimension, label""",
            params,
        ).fetchall()
    summary = {"by_day": {}, "by_user": {}, "by_model": {}}
    for dimension, label, count_value in rows:
        summary[dimension][label] = count_value
    return {"total": sum(summary["by_day"].values()), **summary}


def get_template_acl(template_id: str) -> dict | None:
    """Return stored ownership and visibility for a template, if registered."""
    _text(template_id, "模板编号")
    with _LOCK:
        row = _records(_connect(), "SELECT * FROM template_acl WHERE template_id=?", (template_id,)).fetchone()
    return dict(row) if row else None


def all_template_acls() -> dict[str, dict]:
    """Return all stored template ACLs keyed by template ID."""
    with _LOCK:
        return {row["template_id"]: dict(row) for row in _records(_connect(), "SELECT * FROM template_acl")}


def set_template_acl(template_id: str, owner_id: str, visibility: str) -> None:
    """Register or update template ownership and public/private visibility."""
    _text(template_id, "模板编号")
    _text(owner_id, "模板归属", allow_empty=True)
    if visibility not in ("public", "private"):
        raise ValueError("模板可见性必须为 public 或 private")
    ts = time.time()
    with _write_tx() as conn:
        conn.execute(
            """INSERT INTO template_acl(template_id, owner_id, visibility, created, updated)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(template_id) DO UPDATE SET
                   owner_id=excluded.owner_id, visibility=excluded.visibility, updated=excluded.updated""",
            (template_id, owner_id, visibility, ts, ts),
        )


def append_audit(
    userid: str, action: str, *, target: str = "", status: str = "ok", ip: str = "",
    detail: str = "", ts: float | None = None,
) -> None:
    """Append an audit event. The user ID may be empty for unauthenticated events."""
    _text(userid, "员工账号", allow_empty=True)
    _text(action, "审计操作")
    _text(target, "审计对象", allow_empty=True)
    _text(status, "审计结果")
    _text(ip, "客户端 IP", allow_empty=True)
    _text(detail, "审计详情", allow_empty=True)
    with _write_tx() as conn:
        conn.execute(
            "INSERT INTO audit_logs(ts, userid, action, target, status, ip, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (_timestamp(ts), userid, action, target, status, ip, detail),
        )


def list_audit(limit: int = 100, *, category: str = "all") -> list[dict]:
    """List the latest audit events, ordering equal timestamps by insertion."""
    filters = {
        "all": "",
        "auth": "WHERE action IN ('wecom_login', 'mock_login', 'logout')",
        "admin": r"WHERE action LIKE 'admin\_%' ESCAPE '\' OR action = 'template_visibility'",
        "security": "WHERE status IN ('forbidden', 'denied') OR action IN ('csrf_failed', 'render_denied')",
    }
    if not isinstance(category, str) or category not in filters:
        raise ValueError("审计日志分类无效。")
    with _LOCK:
        return [
            dict(row) for row in _records(
                _connect(), f"SELECT * FROM audit_logs {filters[category]} ORDER BY ts DESC, id DESC LIMIT ?",
                (_limit(limit),),
            )
        ]
