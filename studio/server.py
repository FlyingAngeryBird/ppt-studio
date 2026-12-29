#!/usr/bin/env python3
"""PPT Studio 后端 —— 契约见 API.md。

职责边界：
- 只管「模板 / 作品 / 任务」三类资源，不碰生成逻辑（那在 engine.py）。
- 任务状态写入 SQLite 及任务目录的状态快照，进程重启后可恢复查询。
- 所有路径相对 ROOT 解析，便于整体搬到服务器。
"""
import base64
import csv
import importlib.util
import io
import logging
import sqlite3
import uuid
import json
import math
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from html import escape
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import MethodType
from urllib.parse import parse_qs, quote, unquote, urlparse
from xml.etree.ElementTree import ParseError

import agent_timing
import auth
import config
import delivery
import drafts
import export_checkpoint
import engine
import postprocess
import preflight
import production
import quota
import store
import wecom
from jobqueue import JobQueue


from api import responses, routes
from services import draft_copies, jobs, projects, publication, templates, visual_editor

_runtime = sys.modules[__name__]


def _bind(function):
    """Bind an implementation to the live facade, including runtime overrides."""
    return MethodType(function, _runtime)


HERE = config.HERE
WEB_DIR = HERE / "web"
ROOT = config.ROOT
PM_ROOT = config.PM_ROOT
_paths = config.resolve_paths()
TEMPLATES = _paths.TEMPLATES_DIR
PROJECTS = _paths.PROJECTS_DIR
JOBS = _paths.JOBS_DIR
QUOTA_DB = _paths.QUOTA_DB
INPUTS = _paths.INPUTS_DIR
os.environ.update(config.load_environment())
PROJECT_META = ".studio.json"
PREVIEW_IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".bmp": "image/bmp", ".svg": "image/svg+xml",
}
PREVIEW_IMAGE_REF = re.compile(r"""(\b(?:xlink:)?href=)(["'])((?:\.\./)?images/[^"']+)\2""")

STORAGE = "sqlite"
SHUTTING_DOWN = False
DRAINING = False
DRAIN_REASON = ""


def _compute_asset_version():
    if value := os.environ.get("PPT_STUDIO_ASSET_VERSION"):
        return value
    try:
        value = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, stderr=subprocess.DEVNULL,
            text=True, timeout=2,
        ).strip()
        if value:
            return value
    except (OSError, subprocess.SubprocessError):
        pass
    return str(time.time_ns())


ASSET_VERSION = _compute_asset_version()
_WECOM_CLIENT = None
_WECOM_LOCK = threading.Lock()
_NOTIFY_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="wecom-notify")
_PURGE_STOP = threading.Event()


def _submit_notification(job):
    try:
        _NOTIFY_POOL.submit(_notify_job_terminal, job)
    except RuntimeError:
        threading.Thread(target=_notify_job_terminal, args=(job,), daemon=True).start()


def _on_queue_crash(jid, _exc):
    with JOBS_LOCK:
        job = JOBS_STATE.get(jid)
        if job and job.get("state") not in TERMINAL:
            try:
                _publish(jid, failed("internal", "制作服务遇到内部异常，请重试。"))
            except (sqlite3.Error, OSError):
                logging.exception("队列兜底回调持久化失败 %s", jid)
        CANCEL_EVENTS.pop(jid, None)
        for subscriber in JOBS_SUBS.pop(jid, ()):
            jobs._push_subscriber(subscriber, {"__end__": True})

TERMINAL = {"done", "failed", "cancelled"}
ACTIVE_STATES = {"queued", "preparing", "running", "exporting", "stopping"}

JOBS_STATE = {}          # id -> job dict（数据库的内存热缓存）
JOBS_SUBS = {}           # id -> [queue]
JOBS_LOCK = threading.RLock()
CANCEL_EVENTS = {}       # id -> threading.Event
QUEUE = None             # JobQueue，在 init_runtime() 中创建


def _wecom_client():
    global _WECOM_CLIENT
    with _WECOM_LOCK:
        cfg = wecom.load_wecom_config()
        if _WECOM_CLIENT is None or _WECOM_CLIENT.config != cfg:
            _WECOM_CLIENT = wecom.WeComClient(cfg)
        return _WECOM_CLIENT


def _is_enterprise_mode():
    return auth.auth_mode() != "local"


def _resolve_actor(actor):
    return actor or auth.LOCAL_ACTOR


def _actor_can_access(owner_id, actor):
    actor = _resolve_actor(actor)
    return not _is_enterprise_mode() or actor.is_admin or bool(owner_id and owner_id == actor.userid)


def _owner_in_scope(owner_id, actor, scope):
    actor = _resolve_actor(actor)
    return (not _is_enterprise_mode() or (actor.is_admin and scope == "all")
            or bool(owner_id and owner_id == actor.userid))


def _require_access(owner_id, actor, message="无权访问该资源"):
    if not _actor_can_access(owner_id, actor):
        raise APIError(403, "forbidden", message)


def _require_accepting_jobs():
    if DRAINING:
        raise APIError(503, "service_draining",
                       DRAIN_REASON or "系统正在准备升级维护，请 2 分钟后再提交新任务。")


def _active_user_jobs(userid, lane):
    return sum(j.get("ownerId") == userid and j["state"] not in TERMINAL and _queue_lane(j) == lane
               for j in JOBS_STATE.values())


def _env_policy_defaults():
    limits = auth.user_limits(auth.auth_mode())
    return {
        "dailyLimit": limits["daily_limit"],
        "maxConcurrentProd": limits["max_concurrent_prod"],
        "maxConcurrentPlan": limits["max_concurrent_plan"],
        "allowedModels": [m["id"] for m in MODEL_CATALOG],
        "allowAiImage": True,
    }


def _effective_settings():
    defaults = _env_policy_defaults()
    overrides = {}
    if STORAGE == "sqlite":
        try:
            overrides = store.get_system_settings()
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            pass
    effective = {key: overrides.get(key, value) for key, value in defaults.items()}
    models = effective["allowedModels"]
    valid_models = (
        list(dict.fromkeys(model for model in models if isinstance(model, str) and model in engine.MODEL_SELECTIONS))
        if isinstance(models, list) else []
    )
    effective["allowedModels"] = valid_models or defaults["allowedModels"]
    return effective, overrides


def _merge_user_limits(settings, override):
    return {
        "daily_limit": settings["dailyLimit"] if override.get("daily_limit") is None else override["daily_limit"],
        "max_concurrent_prod": (settings["maxConcurrentProd"] if override.get("max_concurrent_prod") is None
                                else override["max_concurrent_prod"]),
        "max_concurrent_plan": settings["maxConcurrentPlan"],
    }


def _effective_user_limits(actor_or_userid):
    userid = actor_or_userid if isinstance(actor_or_userid, str) else _resolve_actor(actor_or_userid).userid
    settings, _ = _effective_settings()
    override = None
    if STORAGE == "sqlite":
        try:
            override = store.get_user_override(userid)
        except (sqlite3.Error, OSError):
            pass
    return _merge_user_limits(settings, override or {})


def _user_policy_snapshot(actor):
    if not _is_enterprise_mode() or _resolve_actor(actor).is_admin:
        return {"allowedModels": [m["id"] for m in MODEL_CATALOG], "allowAiImage": True}
    effective, _ = _effective_settings()
    return {"allowedModels": list(effective["allowedModels"]), "allowAiImage": bool(effective["allowAiImage"])}


def _check_user_policy(actor, *, model=None, options=None):
    if not _is_enterprise_mode() or _resolve_actor(actor).is_admin:
        return
    policy = _user_policy_snapshot(actor)
    if model is not None and model not in policy["allowedModels"]:
        raise APIError(403, "model_not_allowed", "管理员暂未开放所选模型，请改用其他可用模型。")
    if isinstance(options, dict) and "ai" in (options.get("imageUsage") or []) and not policy["allowAiImage"]:
        raise APIError(403, "capability_restricted", "管理员已关闭 AI 配图功能，请取消勾选 AI 配图后重试。")


def _check_user_quotas(actor, *, lane, counts_daily=True):
    with JOBS_LOCK:
        _require_accepting_jobs()
        actor = _resolve_actor(actor)
        if not _is_enterprise_mode() or actor.is_admin:
            return
        limits = _effective_user_limits(actor)
        maximum = limits["max_concurrent_plan" if lane == "planning" else "max_concurrent_prod"]
        if maximum and _active_user_jobs(actor.userid, lane) >= maximum:
            raise APIError(429, "user_concurrency_limit", "进行中的任务已达个人上限，请等待任务完成。")
        daily = limits["daily_limit"]
        if counts_daily and daily and store.count_user_daily_usage(actor.userid, auth.beijing_day_key()) >= daily:
            raise APIError(429, "daily_quota_exceeded", "今日制作额度已用完，请在北京时间次日重试。")


def _user_quota_snapshot(actor):
    actor = _resolve_actor(actor)
    enterprise = _is_enterprise_mode()
    with JOBS_LOCK:
        limits = _effective_user_limits(actor) if enterprise and not actor.is_admin else {}
        daily = limits.get("daily_limit", 0)
        used = store.count_user_daily_usage(actor.userid, auth.beijing_day_key()) if enterprise else 0
        return {
            "dailyLimit": daily, "dailyUsed": used, "dailyRemaining": max(0, daily - used) if daily else None,
            "activeProduction": _active_user_jobs(actor.userid, "production"),
            "maxConcurrentProduction": limits.get("max_concurrent_prod", 0),
            "activePlanning": _active_user_jobs(actor.userid, "planning"),
            "maxConcurrentPlanning": limits.get("max_concurrent_plan", 0),
        }


def _notify_job_terminal(job):
    if not job.get("ownerId") or job.get("agentPhase") not in (None, "produce") or job["state"] not in {"done", "failed"}:
        return
    try:
        client = _wecom_client()
        cfg = client.config
        if not (cfg.notify_enabled and client.configured and cfg.base_url):
            return
        done = job["state"] == "done"
        works = done and job.get("mode") != "extract"
        client.send_textcard_async(
            job["ownerId"], "PPT Studio 任务已完成" if done else "PPT Studio 任务失败",
            escape(job.get("title") or title_for(job)), f"{cfg.base_url}/#{'works' if works else 'tasks'}",
            btntxt="查看作品" if works else "查看任务",
        )
    except Exception:
        logging.warning("无法发起企业微信任务通知")


def _audit(actor, action, *, target="", status="ok", ip="", detail=""):
    try:
        store.append_audit(actor.userid if actor else "", action, target=target, status=status, ip=ip, detail=detail)
    except (OSError, sqlite3.Error):
        logging.exception("无法写入审计事件 %s", action)


def _require_admin(actor):
    if not _resolve_actor(actor).is_admin:
        raise APIError(403, "forbidden", "仅管理员可执行此操作")


def _set_draining(draining, reason="", *, actor=None, ip=""):
    global DRAINING, DRAIN_REASON
    _require_admin(actor)
    if type(draining) is not bool or not isinstance(reason, str) or len(reason) > 500:
        raise ValueError("维护状态须为布尔值，原因最多 500 字。")
    with JOBS_LOCK:
        DRAIN_REASON = reason.strip() if draining else ""
        DRAINING = draining
        _audit(_resolve_actor(actor), "admin_drain", target=str(draining).lower(), ip=ip, detail=DRAIN_REASON)
        return _admin_status()


def _admin_status():
    with JOBS_LOCK:
        return {"draining": DRAINING, "drainReason": DRAIN_REASON, "storage": STORAGE,
                "queue": QUEUE.stats() if QUEUE else None, "assetVersion": ASSET_VERSION}


def _admin_usage(days=7):
    if type(days) is not int or not 1 <= days <= 365:
        raise ValueError("统计天数须为 1 至 365 的整数。")
    today = datetime.fromisoformat(auth.beijing_day_key()).date()
    since = (today - timedelta(days=days - 1)).isoformat()
    return {"days": days, "since": since, **store.usage_summary(since)}


def _admin_set_template_visibility(tid, visibility, *, actor=None, ip=""):
    _require_admin(actor)
    if visibility not in ("public", "private"):
        raise ValueError("模板可见性必须为 public 或 private。")
    with JOBS_LOCK:
        item = next((t for t in list_templates(actor=_resolve_actor(actor)) if t["id"] == tid), None)
        if item is None:
            raise APIError(404, "not_found", "模板不存在")
        store.set_template_acl(tid, item["ownerId"], visibility)
        _audit(_resolve_actor(actor), "template_visibility", target=tid, ip=ip, detail=visibility)
        return {"id": tid, "visibility": visibility, "ownerId": item["ownerId"]}


def _admin_overview(days=7, *, actor=None):
    _require_admin(actor)
    if type(days) is not int or not 1 <= days <= 90:
        raise ValueError("统计天数须为 1 至 90 的整数。")
    today_key = auth.beijing_day_key()
    today = datetime.fromisoformat(today_key).date()
    since = today - timedelta(days=days - 1)
    usage = store.usage_summary(since.isoformat(), through_day_key=today_key)
    users = {user["userid"]: user for user in store.list_users(limit=None)}
    names = {userid: user["name"] or userid for userid, user in users.items()}
    models = {m["id"]: m["label"] for m in MODEL_CATALOG}
    by_day = usage["by_day"]
    ranked_models = sorted(usage["by_model"].items(), key=lambda item: (-item[1], item[0]))
    ranked_users = sorted(usage["by_user"].items(), key=lambda item: (-item[1], item[0]))
    dates = [(since + timedelta(days=offset)).isoformat() for offset in range(days)]
    return {
        **_admin_status(),
        "days": days, "since": since.isoformat(), "today": today_key,
        "todayCount": by_day.get(today_key, 0), "periodTotal": usage["total"],
        "activeUsers": len(ranked_users), "totalUsers": len(users),
        "disabledUsers": sum(user["status"] == "disabled" for user in users.values()),
        "byDay": [{"day": day, "count": by_day.get(day, 0)} for day in dates],
        "byModel": [{"model": model, "label": models.get(model, model), "count": count}
                    for model, count in ranked_models],
        "byUserTop": [{"userid": userid, "name": names.get(userid, userid), "count": count}
                      for userid, count in ranked_users[:10]],
    }


def _admin_user_record(user, *, today_counts, overrides, settings):
    userid = user["userid"]
    is_env_admin = auth.is_env_admin(userid)
    is_admin = is_env_admin or user["role"] == "admin"
    override = overrides.get(userid, {})
    limits = _merge_user_limits(settings, override)
    return {
        "userid": userid, "name": user["name"], "department": user["department"],
        "role": "admin" if is_admin else "member", "isEnvAdmin": is_env_admin, "status": user["status"],
        "firstLogin": user["first_login"], "lastLogin": user["last_login"],
        "todayUsed": today_counts.get(userid, 0),
        "effectiveDailyLimit": 0 if is_admin else limits["daily_limit"],
        "effectiveMaxConcurrentProd": 0 if is_admin else limits["max_concurrent_prod"],
        "activeProduction": _active_user_jobs(userid, "production"),
        "override": {"dailyLimit": override.get("daily_limit"),
                     "maxConcurrentProd": override.get("max_concurrent_prod"), "note": override.get("note", "")},
    }


def _admin_users(q="", role="", status="", *, actor=None):
    _require_admin(actor)
    if role not in ("", "admin", "member") or status not in ("", "active", "disabled"):
        raise ValueError("员工角色或状态筛选无效。")
    query = q.strip().casefold()
    with JOBS_LOCK:
        today_counts = store.count_daily_usage_by_user(auth.beijing_day_key())
        overrides = store.all_user_overrides()
        settings, _ = _effective_settings()
        items = [
            _admin_user_record(user, today_counts=today_counts, overrides=overrides, settings=settings)
            for user in store.list_users(limit=None)
            if not query or any(query in text.casefold() for text in (
                user["userid"], user["name"], user["department"],
                (overrides.get(user["userid"]) or {}).get("note", ""),
            ))
        ]
        items = [item for item in items if (not role or item["role"] == role) and
                 (not status or item["status"] == status)]
    return {"items": items, "total": len(items)}


def _admin_find_user(userid):
    user = store.get_user(userid)
    if user is None:
        raise APIError(404, "not_found", "员工不存在。")
    return user


def _admin_updated_user(userid):
    today_counts = {userid: store.count_user_daily_usage(userid, auth.beijing_day_key())}
    overrides = {userid: store.get_user_override(userid) or {}}
    settings, _ = _effective_settings()
    return _admin_user_record(_admin_find_user(userid), today_counts=today_counts, overrides=overrides, settings=settings)


def _admin_set_user_status(userid, status, *, actor=None, ip=""):
    _require_admin(actor)
    actor = _resolve_actor(actor)
    if status not in ("active", "disabled"):
        raise ValueError("员工状态必须为 active 或 disabled。")
    with JOBS_LOCK:
        _admin_find_user(userid)
        if userid == actor.userid or auth.is_env_admin(userid):
            raise ValueError("不可修改自己的账号或保底超管账号的状态。")
        store.set_user_status(userid, status)
        if status == "disabled":
            store.delete_user_sessions(userid)
        _audit(actor, "admin_user_status", target=userid, ip=ip, detail=status)
        return _admin_updated_user(userid)


def _admin_set_user_role(userid, role, *, actor=None, ip=""):
    _require_admin(actor)
    actor = _resolve_actor(actor)
    if role not in ("admin", "member"):
        raise ValueError("员工角色必须为 admin 或 member。")
    with JOBS_LOCK:
        user = _admin_find_user(userid)
        if userid == actor.userid or auth.is_env_admin(userid):
            raise ValueError("不可修改自己的账号或保底超管账号的角色。")
        if user["status"] != "active" and role == "admin":
            raise APIError(409, "invalid_state", "已停用员工不可设为管理员，请先启用账号。")
        if not store.set_user_role(userid, role, allow_disabled_demotion=True):
            raise APIError(409, "invalid_state", "员工状态已变化，请刷新后重试。")
        _audit(actor, "admin_user_role", target=userid, ip=ip, detail=role)
        return _admin_updated_user(userid)


def _admin_set_user_override(userid, payload, *, actor=None, ip=""):
    _require_admin(actor)
    actor = _resolve_actor(actor)
    with JOBS_LOCK:
        _admin_find_user(userid)
        override = {"dailyLimit": payload.get("dailyLimit"), "maxConcurrentProd": payload.get("maxConcurrentProd"),
                    "note": payload.get("note", "")}
        store.set_user_override(userid, daily_limit=override["dailyLimit"],
                                max_concurrent_prod=override["maxConcurrentProd"], note=override["note"],
                                updated_by=actor.userid)
        _audit(actor, "admin_user_override", target=userid, ip=ip, detail=json.dumps(override, ensure_ascii=False))
        return _admin_updated_user(userid)


def _admin_get_settings(*, actor=None):
    _require_admin(actor)
    effective, overrides = _effective_settings()
    return {
        "effective": effective, "overrides": overrides, "envDefaults": _env_policy_defaults(),
        "allModels": [{"id": m["id"], "label": m["label"]} for m in MODEL_CATALOG],
    }


def _admin_update_settings(payload, *, actor=None, ip=""):
    _require_admin(actor)
    actor = _resolve_actor(actor)
    with JOBS_LOCK:
        if payload.get("reset") is True:
            store.clear_system_settings()
            detail = "reset"
        else:
            values = {}
            for key, maximum in (("dailyLimit", 1000), ("maxConcurrentProd", 20), ("maxConcurrentPlan", 20)):
                value = payload.get(key)
                if type(value) is not int or not 0 <= value <= maximum:
                    raise ValueError(f"{key} 须为 0 至 {maximum} 的整数。")
                values[key] = value
            models = payload.get("allowedModels")
            if not isinstance(models, list) or not models or any(
                not isinstance(model, str) or model not in engine.MODEL_SELECTIONS for model in models
            ):
                raise ValueError("至少选择一个可用模型。")
            allow_ai = payload.get("allowAiImage")
            if type(allow_ai) is not bool:
                raise ValueError("AI 配图开关须为布尔值。")
            values.update(allowedModels=list(dict.fromkeys(models)), allowAiImage=allow_ai)
            store.set_system_settings(values, updated_by=actor.userid)
            detail = json.dumps(values, ensure_ascii=False)
        _audit(actor, "admin_settings_update", target="global", ip=ip, detail=detail)
        return _admin_get_settings(actor=actor)


def _admin_audit(limit=100, category="all", *, actor=None):
    _require_admin(actor)
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("审计查询条数须为 1 至 1000 的整数。")
    return {"items": store.list_audit(limit, category=category)}


def _admin_audit_csv(limit=1000, category="all", *, actor=None) -> bytes:
    items = _admin_audit(limit, category=category, actor=actor)["items"]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("时间(北京时间)", "员工账号", "操作", "对象", "结果", "来源IP", "详情"))
    beijing = timezone(timedelta(hours=8))
    for item in items:
        timestamp = datetime.fromtimestamp(item["ts"], beijing).strftime("%Y-%m-%d %H:%M:%S")
        row = [timestamp]
        for key in ("userid", "action", "target", "status", "ip", "detail"):
            value = item[key]
            # Tabs and carriage returns can themselves trigger spreadsheet interpretation.
            if re.match(r"^[^\S\t\r]*[=+@\t\r-]", value):
                value = "'" + value
            row.append(value)
        writer.writerow(row)
    return output.getvalue().encode("utf-8-sig")


def init_runtime():
    """迁移并恢复任务，再启动独立的策划和制作队列。"""
    global QUEUE, STORAGE, SHUTTING_DOWN, DRAINING, DRAIN_REASON, ASSET_VERSION
    loaded_jobs = []
    recovered = 0
    STORAGE = "sqlite"
    SHUTTING_DOWN = False
    DRAINING = False
    DRAIN_REASON = ""
    _PURGE_STOP.clear()
    ASSET_VERSION = _compute_asset_version()
    QUEUE = JobQueue(_run_job, on_crash=_on_queue_crash)
    try:
        store.writable()
        JOBS.mkdir(parents=True, exist_ok=True)
        PROJECTS.mkdir(parents=True, exist_ok=True)
        store.import_legacy(JOBS)
        try:
            store.purge_expired_sessions()
        except (OSError, sqlite3.Error):
            logging.warning("启动清理过期会话失败，将在后台继续。")
        loaded_jobs = store.all_jobs(limit=-1)
        JOBS_STATE.clear()
        JOBS_STATE.update((j["id"], j) for j in loaded_jobs)
        pending = []
        for job in sorted(loaded_jobs, key=lambda item: item.get("created") or 0):
            try:
                if job.get("state") in TERMINAL:
                    if job["state"] == "failed" and (recovery := _export_recovery(job)):
                        if any(job.get(key) != value for key, value in recovery.items()):
                            job.update(recovery)
                            _persist(job)
                    if (legacy := _verified_legacy_delivery(job)) is not None:
                        job.update(legacy)
                        _persist(job)
                    _sync_usage_state(job)
                    continue
                if job.get("state") == "queued" and not job.get("claimedAt") and "workspace" in job:
                    pending.append(job)
                    continue
                patch = None
                try:
                    if not job.get("cancelRequested"):
                        if not job.get("commit"):
                            result = delivery.prepared_result(JOBS, job["id"])
                            if result is not None:
                                intent = {**job, **_release_intent(job, result), "updated": time.time()}
                                _persist(intent)
                                job.update(intent)
                        if job.get("commit"):
                            patch = _complete(job)
                except (ValueError, OSError, KeyError):
                    patch = None
                if not patch:
                    patch = cancelled() if job.get("cancelRequested") else failed(
                        "orphaned", "服务重启时未找到本任务已核验的交付，可返回重试。")
                    if patch["state"] == "failed":
                        if recovery := _export_recovery(job):
                            patch.update(recovery)
                        elif kept := drafts.saved_pages(JOBS, job["id"]):
                            patch["checkpointPages"] = kept
                if patch.get("error"):
                    patch["error"]["retryable"] = True
                now = time.time()
                job.update(patch, updated=now, finishedAt=now)
                _persist(job)
                _sync_usage_state(job)
                _notify_job_terminal(job)
                if job["state"] in {"done", "cancelled"}:
                    _clear_prepared(job["id"])
                recovered += 1
            except Exception:
                logging.exception("启动恢复任务 %s 时发生异常，已跳过以保障服务可用", job.get("id"))
        for job in pending:
            QUEUE.submit(job["id"], _queue_lane(job))
    except (OSError, sqlite3.Error):
        logging.exception("任务存储不可用")
        STORAGE = "degraded"
        if not loaded_jobs:
            loaded_jobs = [job for path in JOBS.glob("*/status.json")
                           if isinstance(job := read_json(path), dict) and job.get("id") == path.parent.name]
        JOBS_STATE.clear()
        JOBS_STATE.update((j["id"], j) for j in loaded_jobs)
    if STORAGE == "sqlite":
        QUEUE.start()
    return {"jobs": len(loaded_jobs), "recovered": recovered, "queue": QUEUE.stats()}


def stop_runtime():
    """Stop active workers and give them time to save completed authoring pages."""
    global SHUTTING_DOWN
    with JOBS_LOCK:
        SHUTTING_DOWN = True
        _PURGE_STOP.set()
        if QUEUE is not None:
            QUEUE.stop()
        for jid, event in list(CANCEL_EVENTS.items()):
            event.for_restart = not (JOBS_STATE.get(jid) or {}).get("cancelRequested")
            event.set()
            engine.cancel(jid)
        for subs in list(JOBS_SUBS.values()):
            for subscriber in list(subs):
                jobs._push_subscriber(subscriber, {"__end__": True})
    if QUEUE is not None and not QUEUE.wait_for_running(timeout=10):
        logging.warning("服务停止时仍有制作任务正在清理。")


def read_json(p):
    try:
        return json.loads(Path(p).read_text(encoding="utf-8"))
    except Exception:
        return {}


I18N = read_json(HERE / "template_i18n.json")


_VISUAL_REVIEW_CACHE = None
FORMAT_SLOTS = threading.BoundedSemaphore(1)
UPLOAD_PREVIEW_SLOT = threading.BoundedSemaphore(1)


CATALOG_PATH = PM_ROOT / "skills/ppt-master/scripts/confirm_ui/static/catalogs.json"
STYLE_PREVIEWS_DIR = PM_ROOT / "skills/ppt-master/scripts/confirm_ui/static/style_previews"
FALLBACK_CANVAS = [
    {"id": "ppt169", "label": "PPT 16:9", "dim": "1280×720", "use": "现代投影 / 在线演示"},
    {"id": "ppt43", "label": "PPT 4:3", "dim": "1024×768", "use": "传统投影"},
    {"id": "story", "label": "竖屏 9:16", "dim": "1080×1920", "use": "短视频 / 竖屏封面"},
    {"id": "xiaohongshu", "label": "小红书 3:4", "dim": "1242×1660", "use": "知识分享 / 种草封面"},
    {"id": "moments", "label": "社交方图 1:1", "dim": "1080×1080", "use": "社交媒体方图"},
    {"id": "wechat", "label": "公众号头图 2.35:1", "dim": "900×383", "use": "微信公众号文章封面"},
    {"id": "banner", "label": "横幅 16:9", "dim": "1920×1080", "use": "网页横幅 / 大屏"},
    {"id": "a4", "label": "A4 1:1.41", "dim": "1240×1754", "use": "打印 / 文档导出"},
]
ANIMATION_OPTIONS = [
    {"id": "fade", "label": "柔和淡入", "desc": "默认柔和切页转场，克制稳重"},
    {"id": "none", "label": "无动画", "desc": "纯静态页面，适合打印和快速翻阅"},
    {"id": "auto", "label": "自动递进", "desc": "逐块依次显现，适合现场演示"},
    {"id": "custom", "label": "逐页定制", "desc": "生成 animations.json 精细编排对象动效"},
]
VOICE_OPTIONS = [
    {"id": "auto", "label": "AI 自动选音色", "desc": "按演示语种与调性推荐"},
    {"id": "zh-CN-XiaoxiaoNeural", "label": "晓晓 · 亲和女声", "desc": "通用汇报 / 培训 / 产品介绍"},
    {"id": "zh-CN-YunjianNeural", "label": "云健 · 沉稳男声", "desc": "管理层汇报 / 投研 / 咨询"},
    {"id": "zh-CN-YunxiNeural", "label": "云希 · 清晰男声", "desc": "技术分享 / 课程讲解"},
    {"id": "zh-CN-YunyangNeural", "label": "云扬 · 播音男声", "desc": "发布会 / 正式宣讲"},
    {"id": "en-US-JennyNeural", "label": "Jenny · English Female", "desc": "英文商务演示"},
    {"id": "en-US-GuyNeural", "label": "Guy · English Male", "desc": "英文高管汇报"},
]
MODEL_CATALOG = [
    {"id": "kimi", "label": "Kimi K3.1 Pro", "desc": "长文档、整稿排版和页面巡检", "vision": True, "reasoning": True},
    {"id": "deepseek", "label": "DeepSeek V4 Pro", "desc": "深度逻辑与技术内容", "vision": False, "reasoning": False},
    {"id": "deepseek-flash", "label": "DeepSeek Flash", "desc": "支持读图，适用于图片转 PPT", "vision": True, "reasoning": False},
]


MODE_RULES = {
    "dialog": ("对话制稿", ""),
    "doc": ("文档转 PPT", ".docx .doc .pdf .md .txt .xlsx .xls .csv .rtf .html"),
    "image": ("图片转 PPT", ".png .jpg .jpeg .webp .bmp .gif"),
    "beautify": ("旧稿美化", ".pptx"),
    "edit": ("编辑原稿", ".pptx"),
    "extract": ("提取模板", ".pptx .pdf .png .jpg .jpeg .webp .docx .doc"),
}
DEFAULT_PROFILES = {"dialog": "standard", "doc": "quick", "beautify": "quick"}
SINGLE_SOURCE_MODES = {"beautify", "edit"}
SOURCE_LAYOUT_MODES = {"image", "edit", "beautify"}
NO_TEMPLATE_MODES = {"image", "edit", "extract"}
UPLOAD_EXT = sorted({ext for _, extensions in MODE_RULES.values() for ext in extensions.split()} | {".ppt"})
PLANNING = {"goal", "design", "revise"}
RETRYABLE = {"research_stalled", "plan_invalid", "timeout", "engine_failed", "internal", "orphaned", "no_artifact", "RATE_LIMIT", "empty_reply",
             "source_web_unavailable", "QUOTA", "SERVER", "STREAM_CLOSED", "TIMEOUT", "TRANSPORT"}


class APIError(ValueError):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status, self.code, self.details = status, code, details


VALID_DELIVERY_PURPOSES = {"text", "balanced", "presentation"}
VALID_NARRATIVE_MODES = {"auto", "pyramid", "narrative", "instructional", "showcase", "briefing"}
VALID_IMAGE_USAGE = {"ai", "web", "provided", "placeholder", "none"}
VALID_ICON_STYLES = {"auto", "chunk-filled", "tabler-filled", "tabler-outline", "phosphor-duotone", "emoji", "none"}
VALID_ANIMATIONS = {"none", "fade", "auto", "custom"}


_persist_file = _bind(jobs._persist_file)
_queue_lane = _bind(jobs._queue_lane)
_export_recovery = _bind(jobs._export_recovery)
_reference_edit_configured = _bind(jobs._reference_edit_configured)
modes = _bind(jobs.modes)
require_storage = _bind(jobs.require_storage)
_quota_account = _bind(jobs._quota_account)
_model_quota = _bind(jobs._model_quota)
_quota_message = _bind(jobs._quota_message)
_persist = _bind(jobs._persist)
_persist_submission = _bind(jobs._persist_submission)
_sync_usage_state = _bind(jobs._sync_usage_state)
_publish = _bind(jobs._publish)
_run_job = _bind(jobs._run_job)
failed = _bind(jobs.failed)
cancelled = _bind(jobs.cancelled)
_normalize_options = _bind(jobs._normalize_options)
_validate_urls = _bind(jobs._validate_urls)
_source_names = _bind(jobs._source_names)
_new_job_id = _bind(jobs._new_job_id)
create_job = _bind(jobs.create_job)
_get = _bind(jobs._get)
get_job = _bind(jobs.get_job)
request_cancel = _bind(jobs.request_cancel)
retry_job = _bind(jobs.retry_job)
remove_job = _bind(jobs.remove_job)
title_for = _bind(jobs.title_for)
can_retry = _bind(jobs.can_retry)
_root_id = _bind(jobs._root_id)
_job_timings = _bind(jobs._job_timings)
public_job = _bind(jobs.public_job)
task_list = _bind(jobs.task_list)
settings_for = _bind(jobs.settings_for)
conversations = _bind(jobs.conversations)
conversation_detail = _bind(jobs.conversation_detail)
conversation_research = _bind(jobs.conversation_research)
conversation_list = _bind(jobs.conversation_list)
job_artifacts = _bind(jobs.job_artifacts)
_apply_confirmed_card = _bind(jobs._apply_confirmed_card)
create_agent_turn = _bind(jobs.create_agent_turn)
preview_blueprint = _bind(jobs.preview_blueprint)
draft_copy = _bind(draft_copies.draft_copy)

_visual_review_ready = _bind(routes._visual_review_ready)
_capabilities = _bind(routes._capabilities)

_canvas_catalog = _bind(templates._canvas_catalog)
_requested_canvas = _bind(templates._requested_canvas)
_catalogs = _bind(templates._catalogs)
_frontmatter = _bind(templates._frontmatter)
_dominant_color = _bind(templates._dominant_color)
_template_indexes = _bind(templates._template_indexes)
_keywords = _bind(templates._keywords)
_studio_template_status = _bind(templates._studio_template_status)
_template_preview_available = _bind(templates._template_preview_available)
_template_permissions = _bind(templates._template_permissions)
list_templates = _bind(templates.list_templates)
_template_destination = _bind(templates._template_destination)
_promote_template = _bind(templates._promote_template)
_valid_style_ids = _bind(templates._valid_style_ids)
_validate_templates = _bind(templates._validate_templates)

_clean_title = _bind(projects._clean_title)
_pretty_slug = _bind(projects._pretty_slug)
_export_label = _bind(projects._export_label)
_embed_preview_images = _bind(projects._embed_preview_images)
_inline_svg_icons_for_render = _bind(projects._inline_svg_icons_for_render)
_project_meta = _bind(projects._project_meta)
_write_project_meta = _bind(projects._write_project_meta)
_active_delivery_dir = _bind(projects._active_delivery_dir)
_checked_pptx_archive = lru_cache(maxsize=256)(_bind(projects._checked_pptx_archive))
_valid_published_pptx = _bind(projects._valid_published_pptx)
_previous_export_paths = _bind(projects._previous_export_paths)
_export_entry = _bind(projects._export_entry)
_project_exports = _bind(projects._project_exports)
_project_notes_count = _bind(projects._project_notes_count)
project_notes = _bind(projects.project_notes)
_delivery_notes = _bind(projects._delivery_notes)
_project_record = _bind(projects._project_record)
list_projects = _bind(projects.list_projects)
_work_for_postprocess = _bind(projects._work_for_postprocess)
_work_slide = _bind(projects._work_slide)
create_postprocess_job = _bind(projects.create_postprocess_job)
_registered_slide = _bind(projects._registered_slide)
_registered_download = _bind(projects._registered_download)
_resolve_project = _bind(projects._resolve_project)
_resolve_render_job = _bind(projects._resolve_render_job)
rename_project = _bind(projects.rename_project)
delete_project = _bind(projects.delete_project)

_staged_workspace = _bind(publication._staged_workspace)
_commit_for = _bind(publication._commit_for)
_verified_legacy_delivery = _bind(publication._verified_legacy_delivery)
_promote_presentation = _bind(publication._promote_presentation)
_complete = _bind(publication._complete)
_release_intent = _bind(publication._release_intent)
_clear_prepared = _bind(publication._clear_prepared)


class Handler(routes.StudioHandler):
    runtime = _runtime


class StudioHTTPServer(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True
    allow_reuse_address = True


def _session_purge_loop():
    while not _PURGE_STOP.wait(3600):
        if STORAGE == "sqlite" and not SHUTTING_DOWN:
            try:
                store.purge_expired_sessions()
            except (OSError, sqlite3.Error):
                logging.warning("定时清理过期会话失败")


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 7900
    os.environ["PPT_STUDIO_PORT"] = str(port)
    stats = init_runtime()
    host = os.environ.get("PPT_STUDIO_HOST") or "127.0.0.1"
    srv = StudioHTTPServer((host, port), Handler)
    threading.Thread(target=_session_purge_loop, name="session-purge", daemon=True).start()
    print(f"PPT Studio API on http://{host}:{port}  {STORAGE}  {stats}", flush=True)
    def stop_service(_sig, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop_service)
    if hasattr(signal, "SIGUSR1"):
        def drain_service(_sig, _frame):
            global DRAINING
            DRAINING = True

        signal.signal(signal.SIGUSR1, drain_service)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop_runtime()
        srv.server_close()


if __name__ == "__main__":
    config.require_migrated_data(_paths)
    with config.runtime_lock(JOBS):
        main()
