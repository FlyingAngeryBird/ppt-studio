"""Share confirmed provider cooldowns across Studio instances using the same access key."""
import hashlib
import random
import sqlite3
import threading
import time
from contextlib import closing

_CACHE_LOCK = threading.Lock()
_READ_CACHE: dict[tuple[str, str], tuple[int | None, float]] = {}
_CACHE_TTL = 2.0


def account_key(provider, env):
    if provider != "ark-agent-plan":
        return None
    credential = env.get("VOLCENGINE_API_KEY", "").strip()
    if not credential:
        return None
    return hashlib.sha256(f"ppt-studio\0{provider}\0{credential}".encode()).hexdigest()


def read(path, account, now):
    if not path.is_file():
        return None
    cache_key = (str(path.resolve()), account)
    mono = time.monotonic()
    with _CACHE_LOCK:
        cached = _READ_CACHE.get(cache_key)
        if cached is not None and (mono - cached[1]) < _CACHE_TTL:
            reset_at = cached[0]
            return reset_at if (reset_at is not None and reset_at > now) else None
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0.6)) as db:
            row = db.execute("SELECT reset_at FROM cooldowns WHERE account = ?", (account,)).fetchone()
        reset_at = row[0] if row else None
    except sqlite3.OperationalError:
        return None
    with _CACHE_LOCK:
        _READ_CACHE[cache_key] = (reset_at, mono)
    return reset_at if (reset_at is not None and reset_at > now) else None


def remember(path, account, reset_at, now):
    if reset_at <= now:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        try:
            with closing(sqlite3.connect(path, timeout=3, isolation_level=None)) as db:
                db.execute("PRAGMA busy_timeout=3000")
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute("CREATE TABLE IF NOT EXISTS cooldowns (account TEXT PRIMARY KEY, reset_at INTEGER NOT NULL)")
                    db.execute("DELETE FROM cooldowns WHERE reset_at <= ?", (now,))
                    db.execute(
                        "INSERT INTO cooldowns(account, reset_at) VALUES (?, ?) "
                        "ON CONFLICT(account) DO UPDATE SET reset_at = MAX(cooldowns.reset_at, excluded.reset_at)",
                        (account, reset_at),
                    )
                    db.commit()
                except BaseException:
                    if db.in_transaction:
                        db.rollback()
                    raise
            break
        except sqlite3.OperationalError as exc:
            msg = str(exc).lower()
            if ("locked" in msg or "busy" in msg) and attempt < 3:
                time.sleep(0.05 * (2 ** attempt) + random.uniform(0, 0.03))
                continue
            raise
    with _CACHE_LOCK:
        _READ_CACHE.pop((str(path.resolve()), account), None)
