"""Studio job state, queue transitions, dialogue and recovery metadata."""

import logging
import queue
import sqlite3
import json
import math
import os
import re
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from design_system import blueprint, revisions
from engine_core.events import _normalize_outline_items, _outline_from_blueprint
from services import conversation_materials
from sources import authoring_requirements, authoring_trial, research_plan, topic_research


def _persist_file(runtime, job):
    """兼容旧版：任务状态继续落盘到任务目录中的 status.json。"""
    d = runtime.JOBS / job["id"]
    d.mkdir(parents=True, exist_ok=True)
    pending = d / "status.tmp"
    pending.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(d / "status.json")


def _queue_lane(runtime, job):
    return "planning" if job.get("agentPhase") in runtime.PLANNING else "production"


def _export_recovery(runtime, job):
    for jid in dict.fromkeys((job["id"], job.get("exportSource"))):
        if jid and (receipt := runtime.export_checkpoint.read(runtime.JOBS / jid)):
            return {"exportCheckpoint": jid, "checkpointPages": receipt["pages"],
                    "stage": f"{receipt['pages']} 页已保存 · 导出未完成"}
    return {}


def modes(runtime):
    return {"uploadExtensions": runtime.UPLOAD_EXT, "items": [
        {"mode": mode, "label": label, "requiresSource": bool(ext),
         "extensions": ext.split() or runtime.UPLOAD_EXT, "flow": "direct" if ext else "dialog",
         "acceptsTemplate": mode not in runtime.NO_TEMPLATE_MODES,
         "sourceLayout": mode in runtime.SOURCE_LAYOUT_MODES,
         **({"profiles": ["quick", "standard"], "defaultProfile": runtime.DEFAULT_PROFILES[mode]}
            if mode in runtime.DEFAULT_PROFILES else {}),
         **({"maxSources": 1} if mode in runtime.SINGLE_SOURCE_MODES else {}),
         **({"models": sorted(runtime.engine.VISION_MODELS)} if mode == "image" else {})}
        for mode, (label, ext) in runtime.MODE_RULES.items()]}


def _push_subscriber(subscriber, item):
    try:
        subscriber.put_nowait(item)
    except queue.Full:
        try:
            subscriber.get_nowait()
        except queue.Empty:
            pass
        try:
            subscriber.put_nowait(item)
        except queue.Full:
            pass


def require_storage(runtime):
    if runtime.STORAGE == "sqlite":
        try:
            runtime.store.writable()
            return
        except (OSError, sqlite3.Error) as exc:
            if runtime.store.is_transient_lock_error(exc):
                raise runtime.APIError(503, "storage_busy", "任务存储正忙，请稍后重试。") from exc
            runtime.STORAGE = "degraded"
            runtime.QUEUE.stop()
    raise runtime.APIError(503, "storage_unavailable", "任务存储暂时不可用，当前为只读模式。修复后请重启服务。")


def _quota_account(runtime, model):
    provider = runtime.engine.MODEL_SELECTIONS.get(model, {}).get("provider")
    return runtime.quota.account_key(provider, os.environ)


def _model_quota(runtime, model):
    provider = runtime.engine.MODEL_SELECTIONS.get(model, {}).get("provider")
    if not provider:
        return None
    account = runtime._quota_account(model)
    latest = 0
    if account:
        try:
            latest = runtime.quota.read(runtime.QUOTA_DB, account, time.time()) or 0
        except (sqlite3.Error, OSError):
            logging.warning("无法读取共享额度记录，将使用当前服务的任务状态。")
    with runtime.JOBS_LOCK:
        for job in runtime.JOBS_STATE.values():
            if runtime.engine.MODEL_SELECTIONS.get(job.get("model"), {}).get("provider") != provider:
                continue
            if provider == "ark-agent-plan" and job.get("quotaAccount") != account:
                continue
            error = job.get("error") or {}
            if error.get("code") != "RATE_LIMIT":
                continue
            value = error.get("retryAt")
            if type(value) is not int:
                value = runtime.preflight.account_quota_reset(error)
            latest = max(latest, value or 0)
    return latest if latest > time.time() else None


def _quota_message(runtime, until):
    beijing = timezone(timedelta(hours=8))
    reset = datetime.fromtimestamp(until, beijing).strftime("%m/%d %H:%M:%S")
    return f"模型套餐用量已达上限，请在 {reset}（北京时间）后重试。"


def _persist(runtime, job):
    runtime.store.upsert(job)
    runtime.JOBS_STATE[job["id"]] = job
    try:
        runtime._persist_file(job)
    except OSError:
        logging.exception("任务快照写入失败")


def _persist_submission(runtime, job, kind, previous=None):
    linked = {**previous, "nextTurn": job["id"], "updated": job["created"]} if previous else None
    turns = [job, linked] if linked else [job]
    if job.get("ownerId"):
        now = job["created"]
        runtime.store.record_usage(
            job["ownerId"], job["id"], kind=kind, mode=job["mode"], model=job.get("model") or "",
            state="queued", day_key=runtime.auth.beijing_day_key(now), created=now, jobs=turns,
        )
    elif linked:
        runtime.store.upsert_many(turns)
    else:
        runtime._persist(job)
        return
    for turn in turns:
        runtime.JOBS_STATE[turn["id"]] = turn
        try:
            runtime._persist_file(turn)
        except OSError:
            logging.exception("任务快照写入失败")


def _sync_usage_state(runtime, job):
    if job.get("ownerId"):
        try:
            usage_state = (
                "orphaned"
                if job["state"] == "failed" and (job.get("error") or {}).get("code") == "orphaned"
                else job["state"]
            )
            runtime.store.update_usage_state(job["id"], usage_state, finished=job.get("finishedAt"))
        except sqlite3.Error:
            logging.exception("无法更新任务用量状态 %s", job["id"])


def _publish(runtime, job_id, patch):
    with runtime.JOBS_LOCK:
        current = runtime.JOBS_STATE.get(job_id)
        if current is None:
            return None
        if patch.get("state") == "failed":
            patch = {**patch, **runtime._export_recovery(current)}
        job = {**current, **patch, "updated": time.time()}
        if runtime._is_enterprise_mode():
            for key in ("ownerId", "ownerName"):
                job[key] = current.get(key) or ""
        if patch.get("state") in {"done", "cancelled"}:
            if job.pop("exportCheckpoint", None):
                job.pop("checkpointPages", None)
        terminal_transition = job["state"] in runtime.TERMINAL and current["state"] not in runtime.TERMINAL
        if terminal_transition:
            job["finishedAt"] = job["updated"]
        if job.get("error"):
            job["error"] = {**job["error"], "retryable": job["error"]["code"] in runtime.RETRYABLE}
        runtime._persist(job)
        runtime._sync_usage_state(job)
        snapshot = runtime.public_job(job)
        for subscriber in list(runtime.JOBS_SUBS.get(job_id, ())):
            _push_subscriber(subscriber, snapshot)
    if terminal_transition and job.get("ownerId") and job["state"] in {"done", "failed"}:
        # Some callers also hold JOBS_LOCK while publishing.
        try:
            runtime._submit_notification(job)
        except RuntimeError:
            logging.exception("无法启动任务通知线程")
    return job


def _run_job(runtime, jid):
    event = runtime.engine.JobCancellation()
    result = None

    def emit(update):
        nonlocal result
        if update.get("state") in runtime.TERMINAL:
            if account and (reset := update.get("providerResetAt") or runtime.preflight.account_quota_reset(update.get("error"))):
                update = {**update, "quotaAccount":account}
                try:
                    runtime.quota.remember(runtime.QUOTA_DB, account, reset, time.time())
                except (sqlite3.Error, OSError):
                    logging.warning("无法保存共享额度记录，当前服务仍保留本次报错。")
            result = update
        elif not event.is_set():
            with runtime.JOBS_LOCK:
                if not event.is_set():
                    pages = update.get("pages")
                    if pages is not None:
                        pages = [
                            runtime.delivery._public_ref(path, runtime.ROOT) for page in pages
                            if runtime.delivery.inside(path := runtime.ROOT / page, runtime.JOBS / jid / "run" / "projects" / job["workspace"] / "svg_output")
                            and path.is_file()]
                        versions = update.get("previewVersions", {})
                        update = {**update, "pages": pages,
                                  "previewVersions": {path: versions[path] for path in pages if path in versions}}
                    update.pop("project", None)
                    try:
                        runtime._publish(jid, update)
                    except (sqlite3.Error, OSError):
                        logging.warning("非终态进度持久化失败（任务继续运行）：%s", jid)

    try:
        with runtime.JOBS_LOCK:
            job = runtime.JOBS_STATE.get(jid)
            if not job or runtime.SHUTTING_DOWN or job["state"] != "queued" or runtime.STORAGE != "sqlite":
                return
            if not job.get("exportSource") and (not job.get("postprocess") or job["postprocess"]["action"] == "redo") and (
                    until := runtime._model_quota(job.get("model"))):
                patch = runtime.failed("RATE_LIMIT", runtime._quota_message(until))
                patch["error"]["retryAt"] = until
                runtime._publish(jid, patch)
                return
            job = runtime._publish(jid, {"state":"preparing","stage":"准备启动","claimedAt":time.time()})
            runtime.CANCEL_EVENTS[jid] = event
            account = runtime._quota_account(job.get("model")) if job.get("model") else None
        runtime.engine.run(dict(job), emit, event)
        record, delivery_error = None, None
        release = not result or result["state"] == "done"
        if not runtime.SHUTTING_DOWN and not event.is_set() and release:
            # Validate archives and preview files without blocking other requests on JOBS_LOCK.
            try:
                record = runtime._commit_for(job, result or {})
            except (ValueError, OSError) as exc:
                delivery_error = exc
        with runtime.JOBS_LOCK:
            if runtime.SHUTTING_DOWN:
                return
            if event.is_set():
                patch = runtime.cancelled()
                if result:
                    for key in ("engineTiming", "workTimings"):
                        if key in result:
                            patch[key] = result[key]
                if result and result["state"] == "cancelled":
                    for key in ("activity", "milestones"):
                        if key in result:
                            patch[key] = result[key]
                runtime._publish(jid, patch)
            elif release:
                try:
                    if delivery_error is not None:
                        raise delivery_error
                    intent = runtime._release_intent(runtime.JOBS_STATE[jid], result or {}, record)
                    current = runtime._publish(jid, intent)
                    runtime._publish(jid, runtime._complete(current, revalidate=False))
                except (ValueError, OSError) as exc:
                    runtime._publish(jid, runtime.failed("no_artifact", str(exc)))
            else:
                runtime._publish(jid, {**result, "pages":[], "artifacts":{}})
    except Exception:
        logging.exception("任务执行异常 %s", jid)
        if runtime.SHUTTING_DOWN:
            return
        with runtime.JOBS_LOCK:
            try:
                runtime._publish(jid, runtime.cancelled() if event.is_set() else runtime.failed("internal", "制作服务遇到内部错误，请重试。"))
            except (sqlite3.Error, OSError) as persist_exc:
                logging.exception("无法保存任务终态 %s", jid)
                if not runtime.store.is_transient_lock_error(persist_exc):
                    runtime.STORAGE = "degraded"
                    runtime.QUEUE.stop()
                now = time.time()
                patch = runtime.failed("storage_unavailable", "任务状态无法保存。存储恢复后请重新检查任务。")
                if jid in runtime.JOBS_STATE:
                    job = runtime.JOBS_STATE[jid] = {**runtime.JOBS_STATE[jid], **patch, "updated":now, "finishedAt":now}
                    snapshot = runtime.public_job(job)
                    for subscriber in list(runtime.JOBS_SUBS.get(jid, ())):
                        _push_subscriber(subscriber, snapshot)
    finally:
        with runtime.JOBS_LOCK:
            final_state = (runtime.JOBS_STATE.get(jid) or {}).get("state")
            runtime.CANCEL_EVENTS.pop(jid, None)
            for subscriber in runtime.JOBS_SUBS.pop(jid, ()):
                _push_subscriber(subscriber, {"__end__":True})
        if final_state in {"done", "cancelled"}:
            runtime._clear_prepared(jid)


def failed(runtime, code, message):
    return {"state":"failed","stage":"交付失败" if code != "orphaned" else "服务重启，任务中断",
            "progress":1.0,"pages":[],"artifacts":{},"error":{"code":code,"message":message}}


def cancelled(runtime):
    return {"state":"cancelled","stage":"已取消","progress":1.0,"pages":[],"artifacts":{}}


def _normalize_options(runtime, raw):
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("制作选项格式无效。")
    out = {}
    if "theme" in raw:
        from design_system.themes import THEMES
        if not isinstance(raw["theme"], str) or raw["theme"] not in THEMES:
            raise ValueError("视觉主题选择无效。")
        out["theme"] = raw["theme"]
    if "authoring" in raw:
        if raw["authoring"] not in ("universal", "freeform"):
            raise ValueError("生成方式无效。")
        out["authoring"] = raw["authoring"]
    if "expertStyle" in raw:
        from sources.expert_styles import METHODS
        if not isinstance(raw["expertStyle"], str) or raw["expertStyle"] not in METHODS:
            raise ValueError("专家方法选择无效。")
        out["expertStyle"] = raw["expertStyle"]
    if "visualStyle" in raw and raw["visualStyle"] is not None:
        val = str(raw["visualStyle"]).strip()
        if val and val not in runtime._valid_style_ids():
            raise ValueError(f"未知视觉风格：{val}")
        if val:
            out["visualStyle"] = val
    if "deliveryPurpose" in raw and raw["deliveryPurpose"] is not None:
        val = str(raw["deliveryPurpose"]).strip()
        if val not in runtime.VALID_DELIVERY_PURPOSES:
            raise ValueError(f"未知阅读密度：{val}")
        out["deliveryPurpose"] = val
    if "narrativeMode" in raw and raw["narrativeMode"] is not None:
        val = str(raw["narrativeMode"]).strip()
        if val not in runtime.VALID_NARRATIVE_MODES:
            raise ValueError(f"未知内容结构：{val}")
        out["narrativeMode"] = val
    if "imageUsage" in raw and raw["imageUsage"] is not None:
        val = raw["imageUsage"]
        if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
            raise ValueError("配图来源参数无效。")
        cleaned = list(dict.fromkeys(x.strip() for x in val if x.strip()))
        if any(x not in runtime.VALID_IMAGE_USAGE for x in cleaned):
            raise ValueError("包含不支持的配图来源。")
        if "none" in cleaned:
            cleaned = ["none"]
        if cleaned:
            out["imageUsage"] = cleaned
    if "iconStyle" in raw and raw["iconStyle"] is not None:
        val = str(raw["iconStyle"]).strip()
        if val not in runtime.VALID_ICON_STYLES:
            raise ValueError(f"未知图标风格：{val}")
        out["iconStyle"] = val
    for bkey in ("speakerNotes", "nativeCharts", "visualReview", "narrationAudio"):
        if bkey in raw and raw[bkey] is not None:
            if not isinstance(raw[bkey], bool):
                raise ValueError(f"开关参数 {bkey} 须为布尔值。")
            out[bkey] = raw[bkey]
    if out.get("narrationAudio"):
        out["speakerNotes"] = True
    if "narrationVoice" in raw and raw["narrationVoice"] is not None:
        val = str(raw["narrationVoice"]).strip()
        if val and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", val):
            raise ValueError("旁白音色参数无效。")
        if val:
            out["narrationVoice"] = val
    if "animations" in raw and raw["animations"] is not None:
        val = str(raw["animations"]).strip()
        if val not in runtime.VALID_ANIMATIONS:
            raise ValueError(f"未知动画选项：{val}")
        out["animations"] = val
    # Ignore legacy reasoningEffort even when resuming an older conversation.
    if "researchBoundary" in raw and raw["researchBoundary"] is not None:
        boundary = raw["researchBoundary"]
        if boundary not in ("auto", "closed"):
            raise ValueError("未知资料边界。")
        out["researchBoundary"] = boundary
    return out


def _validate_urls(runtime, raw):
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 10:
        raise ValueError("网页链接最多支持 10 条。")
    urls = []
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("网页链接格式无效。")
        url = item.strip()
        if not url:
            continue
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or len(url) > 2000 or any(c.isspace() for c in url):
            raise ValueError(f"无效的网页链接：{url[:60]}")
        if url not in urls:
            urls.append(url)
    return urls


def _source_names(runtime, mode, paths, urls=None, actor=None):
    if not isinstance(paths, list) or any(not isinstance(p, str) for p in paths):
        raise ValueError("材料参数无效，请重新上传。")
    label, extensions = runtime.MODE_RULES[mode]
    has_urls = bool(urls) and mode == "doc"
    if extensions and not paths and not has_urls:
        raise ValueError(f"「{label}」需要上传 {extensions}。")
    if mode in runtime.SINGLE_SOURCE_MODES and len(paths) != 1:
        raise ValueError(f"「{label}」需要一份原稿 PPTX。")
    allowed = extensions.split() or runtime.UPLOAD_EXT
    names = {}
    actor = runtime._resolve_actor(actor)
    for rel in paths:
        path = runtime.PM_ROOT / rel
        if runtime._is_enterprise_mode() and not actor.is_admin:
            record = runtime.store.upload_record(rel) if rel.strip() else None
            runtime._require_access(record and record["ownerId"], actor, "无权使用他人上传的素材文件。")
            entry = (record["name"],) if record else None
        else:
            entry = runtime.store.uploaded(rel)
        if not runtime.delivery.inside(path, runtime.INPUTS) or not path.is_file() or Path(rel).is_absolute():
            label = f"「{entry[0]}」" if entry else ""
            raise ValueError(f"材料{label}不存在或路径无效，请重新上传。")
        if not entry and not any(rel in (j.get("sources") or []) for j in runtime.JOBS_STATE.values() if not j.get("workspace") and not j.get("sourceNames")):
            raise ValueError("材料未经登记，请重新上传。")
        name = entry[0] if entry else path.name
        if path.suffix.lower() not in allowed:
            raise ValueError(f"「{label}」不支持材料 {name}。")
        names[rel] = name
    return names


def _new_job_id(runtime):
    jid = "job_" + time.strftime("%Y%m%d_%H%M%S") + "_" + os.urandom(2).hex()
    while jid in runtime.JOBS_STATE or (runtime.JOBS / jid).exists():
        jid = jid[:-4] + os.urandom(2).hex()
    return jid


def create_job(runtime, payload, agent=None, retry_of=None, previous=None, actor=None):
    with runtime.JOBS_LOCK:
        actor = runtime._resolve_actor(actor)
        phase = (agent or {}).get("agentPhase")
        lane = "planning" if phase in runtime.PLANNING else "production"
        runtime._check_user_quotas(actor, lane=lane, counts_daily=lane == "production")
        runtime.require_storage()
        prompt = payload.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
            raise ValueError("请输入有效的制作需求。")
        mode = payload.get("mode") or "dialog"
        mode = "extract" if mode == "template" else mode
        if not isinstance(mode, str) or mode not in runtime.MODE_RULES:
            raise ValueError("未知制作模式。")
        requested_profile = payload.get("profile")
        profile = ("standard" if agent else "quick") if mode in runtime.DEFAULT_PROFILES else None
        if agent and profile is None:
            raise ValueError("这个创作入口使用专用工作流，请直接提交。")
        if requested_profile is not None:
            if profile is None or requested_profile not in ("quick", "standard"):
                raise ValueError("这个创作入口不支持所选制作流程。")
            if requested_profile != profile:
                raise ValueError("深度制作须在对话中确认目标和方案，快速制作请直接提交。")
        model = payload.get("model", runtime.engine.DEFAULT_MODEL)
        if not isinstance(model, str) or model not in runtime.engine.MODEL_SELECTIONS:
            raise ValueError("请选择可用的制作模型。")
        prior = runtime.JOBS_STATE.get(retry_of) or {}
        if previous or prior:
            for source in (previous, prior):
                if source:
                    runtime._require_access(source.get("ownerId"), actor, "无权访问该任务")
        export_source = prior.get("exportCheckpoint")
        if not export_source and (until := runtime._model_quota(model)):
            raise runtime.APIError(429, "RATE_LIMIT", runtime._quota_message(until), retryAt=until)
        urls = runtime._validate_urls(payload.get("urls"))
        sources = payload.get("sources") if payload.get("sources") is not None else []
        if export_source and runtime._is_enterprise_mode() and not actor.is_admin:
            runtime._get(export_source, actor=actor)
            if not isinstance(sources, list) or any(not isinstance(rel, str) for rel in sources):
                raise ValueError("材料参数无效，请重新上传。")
            for rel in sources:
                record = runtime.store.upload_record(rel) if rel.strip() else None
                runtime._require_access(record and record["ownerId"], actor, "无权使用他人上传的素材文件。")
        names = prior["sourceNames"] if export_source else runtime._source_names(mode, sources, urls=urls, actor=actor)
        templates = runtime._validate_templates(payload, mode, actor=actor)
        template = templates[0] if templates else None
        options = runtime._normalize_options(payload.get("options"))
        if not export_source:
            runtime._check_user_policy(actor, model=model, options=options)
        predecessor = previous or prior
        route = {"mode":mode, "templates":templates, "ratio":payload.get("ratio"), "options":options}
        blueprint_engine = blueprint.eligible(route) and (not predecessor or predecessor.get("blueprintEngine") == 1)
        if not export_source and mode in runtime.DEFAULT_PROFILES and phase not in runtime.PLANNING and (
                "ai" in options.get("imageUsage", []) or options.get("visualReview") or options.get("narrationAudio")):
            caps = runtime._capabilities()
            managed = runtime.production.handles({**route, **(agent or {}), "profile":profile,
                                                  "blueprintEngine": 1 if blueprint_engine else None})
            narration_ready = caps["narration"]["edge"] if managed else any(caps["narration"].values())
            issues = runtime.preflight.option_issues(options, image_gen_ready=caps["image_gen"]["ready"],
                                             renderer_ready=caps["visual_review"],
                                             model_can_read_images=model in runtime.engine.VISION_MODELS,
                                             narration_ready=narration_ready)
            if issues:
                raise runtime.APIError(422, "capability_unavailable", " ".join(issues.values()), options=issues)
        if mode == "image":
            if model not in runtime.engine.VISION_MODELS:
                raise ValueError("图片转 PPT 需要支持读图的模型，可选择 Kimi K3.1 Pro 或 DeepSeek Flash。")
            if not runtime._reference_edit_configured():
                raise ValueError("图片转 PPT 需要已配置的参考图编辑服务。")
        pages = payload.get("pages")
        if pages is not None and (type(pages) is not int or not 1 <= pages <= 60):
            raise ValueError("页数须为 1 至 60 的整数。")
        ratio = payload.get("ratio")
        if ratio and (not isinstance(ratio,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,30}", ratio)):
            raise ValueError("画幅参数无效。")
        jid = runtime._new_job_id()
        now = time.time()
        job = {"id":jid,"state":"queued","stage":"排队中","progress":0.0,"created":now,"updated":now,
               "mode":mode,"profile":profile,"model":model,"prompt":prompt.strip(),
               "template":template,"templates":templates,"targetPages":pages,"ratio":ratio,
               "sources":sources,"sourceNames":names,"urls":urls,"options":options,
               "project":None,"artifacts":{},"error":None,"pages":[],
               "retryOf":retry_of,"finishedAt":None,"commit":None,"deliveryStatus":None, **(agent or {})}
        enterprise = runtime._is_enterprise_mode()
        job.update(ownerId=actor.userid if enterprise else "", ownerName=actor.name if enterprise else "")
        if export_source:
            job["exportSource"] = export_source
        if blueprint_engine:
            job["blueprintEngine"] = 1
        job["title"] = runtime.title_for(job)
        job["workspace"] = None if mode == "extract" or job.get("agentPhase") in runtime.PLANNING else runtime.engine._project_name(job)
        if job.get("agentPhase"):
            if (not previous and (version := research_plan.opening(mode))
                    and (version == 1 or phase == "goal" and profile == "standard")):
                job["researchVersion"] = version
                if version == 2 and authoring_trial.enabled_at_creation():
                    job["authoringTrial"] = True
            elif previous and authoring_trial.active(previous):
                job["authoringTrial"] = True
            job["conversationRoot"] = (runtime._root_id(previous) if previous else jid)
            if job.pop("newResearchBoundary", False) or job.get("materialChanges"):
                job["materialRevision"] = jid
        if (topic_research.version(job) == 2 and job.get("agentAction") == "retry"
                and research_plan.active(job) and job.get("researchPlan")):
            job["researchPlan"] = {**job["researchPlan"], "turn": job["id"]}
        if topic_research.version(job) and research_plan.asks_closed(job["prompt"]):
            job["researchBoundary"] = "closed"
        if topic_research.closed(job):
            job["researchBoundary"] = "closed"
            job.pop("research", None)
            if topic_research.local_only(job):
                job["localOnlyResearch"] = True
        elif retry_of and not agent and (research := topic_research.inherited(prior)):
            job["research"] = research
            job["researchScope"] = prior.get("researchScope", retry_of)
        if job["workspace"]:
            job["project"] = (job.get("delivery") or {}).get("project") or job["workspace"]
        if mode == "extract":
            tid = "studio_" + jid[4:]
            while any(tid in runtime._template_indexes(sub) or (runtime.TEMPLATES / "local" / sub / tid).exists()
                      for sub in ("layouts","decks","styles","brands")):
                tid += "_" + os.urandom(2).hex()
            job["templateId"] = tid
        runtime._persist_submission(job, lane, previous)
        if not runtime.QUEUE.submit(jid, runtime._queue_lane(job)):
            runtime.JOBS_STATE.pop(jid, None)
            if previous is not None:
                runtime.JOBS_STATE[previous["id"]] = previous
                try:
                    runtime.store.upsert(previous)
                except Exception:
                    pass
            try:
                runtime.store.delete(jid)
            except Exception:
                pass
            raise runtime.APIError(503, "queue_unavailable", "任务队列当前繁忙或正在重启，请稍后重试。")
        return runtime.public_job(job)


def _get(runtime, jid, actor=None):
    if jid not in runtime.JOBS_STATE:
        raise runtime.APIError(404, "not_found", "任务不存在")
    job = runtime.JOBS_STATE[jid]
    runtime._require_access(job.get("ownerId"), actor, "无权访问该任务")
    return job


def get_job(runtime, jid, actor=None):
    with runtime.JOBS_LOCK:
        job = runtime.JOBS_STATE.get(jid)
        if job:
            runtime._require_access(job.get("ownerId"), actor, "无权访问该任务")
            return runtime.public_job(job)
        return None


def request_cancel(runtime, jid, actor=None):
    with runtime.JOBS_LOCK:
        j = runtime._get(jid, actor=actor)
        runtime.require_storage()
        if j["state"] in runtime.TERMINAL or j.get("commit"):
            raise runtime.APIError(409,"invalid_state","任务已结束或正在发布。")
        if j["state"] == "stopping":
            return {"id":jid,"state":"stopping"}
        if j["state"] == "queued":
            runtime._publish(jid, runtime.cancelled())
            runtime.QUEUE.discard(jid)
            return {"id":jid,"state":"cancelled"}
        ev = runtime.CANCEL_EVENTS.get(jid)
        if ev is None and (not runtime.QUEUE or jid not in runtime.QUEUE.running_ids()):
            runtime._publish(jid, runtime.cancelled())
            return {"id":jid,"state":"cancelled"}
        runtime._publish(jid, {"state":"stopping","stage":"正在取消","cancelRequested":True})
        if ev is not None:
            ev.set()
        runtime.engine.cancel(jid)
        return {"id":jid,"state":"stopping"}


def retry_job(runtime, jid, actor=None):
    with runtime.JOBS_LOCK:
        job = runtime._get(jid, actor=actor)
        runtime.require_storage()
        if job.get("agentPhase"):
            raise runtime.APIError(400,"bad_request","请在原对话中继续制作。",conversation=runtime._root_id(job))
        if not runtime.can_retry(job):
            raise runtime.APIError(409,"invalid_state","此任务当前不可重试。")
        for retry in runtime.JOBS_STATE.values():
            if retry.get("retryOf") == jid:
                runtime._require_access(retry.get("ownerId"), actor, "无权访问该任务")
                return runtime.public_job(retry)
        if (previous_retry := runtime.store.retry_id(jid)):
            raise runtime.APIError(409,"invalid_state",f"已创建重试任务 {previous_retry}，其记录已删除。")
        return runtime.create_job(runtime.settings_for(job) | {"prompt":job["prompt"]}, retry_of=jid, actor=actor)


def remove_job(runtime, jid, actor=None, *, ip=""):
    cleanup_dirs = []
    with runtime.JOBS_LOCK:
        job = runtime._get(jid, actor=actor)
        runtime.require_storage()
        if job["state"] not in runtime.TERMINAL:
            raise runtime.APIError(409,"invalid_state","进行中的任务无法删除。")
        if job.get("agentPhase"):
            if job["agentPhase"] != "produce":
                raise runtime.APIError(409,"invalid_state","规划轮次由对话保留。")
            runtime._publish(jid, {"hidden":True})
        else:
            workspace = job.get("workspace")
            if workspace and job["state"] != "done":
                directory = runtime.PROJECTS / workspace
                if directory.is_dir() and runtime.delivery.inside(directory, runtime.PROJECTS) and (directory / ".studio-delivery").is_file():
                    cleanup_dirs.append(directory)
            runtime.store.delete(jid, job.get("retryOf"))
            runtime.JOBS_STATE.pop(jid, None)
            job_dir = runtime.JOBS / jid
            if job_dir.is_dir() and runtime.delivery.inside(job_dir, runtime.JOBS):
                cleanup_dirs.append(job_dir)
        if runtime._is_enterprise_mode():
            runtime._audit(runtime._resolve_actor(actor), "job_delete", target=jid, ip=ip)
    for target in cleanup_dirs:
        shutil.rmtree(target, ignore_errors=True)


def title_for(runtime, job):
    return runtime._clean_title((job.get("titlePrompt") or job.get("prompt") or "").split("\n",1)[0]) or "演示文稿"


def can_retry(runtime, job):
    error = job.get("error") or {}
    return not job.get("postprocess") and (job["state"] == "cancelled" or (job["state"] == "failed" and
        (error.get("code") in runtime.RETRYABLE or error.get("retryable") is True)))


def _root_id(runtime, job):
    seen = {job["id"]}
    while not job.get("conversationRoot"):
        prev = next((j for j in runtime.JOBS_STATE.values() if j.get("nextTurn") == job["id"] and j["id"] not in seen), None)
        if not prev:
            break
        job = prev
        seen.add(job["id"])
    return job.get("conversationRoot") or job["id"]


def _job_timings(runtime, job, now):
    """Return observed wall-clock intervals in seconds."""
    claimed = job.get("claimedAt")
    live = now if job["state"] not in runtime.TERMINAL else None
    durations = runtime.agent_timing.phase_intervals(job.get("milestones") or {}, claimed,
                                            finished=job.get("finishedAt"), live=live)
    queued_at = job.get("created")
    queue_end = claimed or (now if job["state"] == "queued" else None)
    if (all(type(value) in (int, float) and math.isfinite(value) for value in (queued_at, queue_end))
            and queue_end >= queued_at):
        durations["queue"] = round(queue_end - queued_at, 3)
    return durations


def public_job(runtime, job):
    private = {"commit", "context", "quotaAccount", "postprocess", "research", "researchScope", "agentAction",
               "confirmedMaterial", "confirmedKnowledgeScope", "proposalSource", "approvedBlueprint",
               "materialRevision", "draftCopy", "researchPlan", "researchVersion", "researchGoal", "localOnlyResearch",
               "authoringTrial", "authoringRequirements"}
    out = {k:v for k,v in job.items() if k not in private}
    outline = job.get("qualityOutline")
    if "plannedPages" not in out and not out.get("targetPages") and isinstance(outline, list) and outline:
        out["plannedPages"] = len(outline)
    planned_outline = _normalize_outline_items(out.get("plannedOutline"))
    if not planned_outline:
        planned_outline = _outline_from_blueprint(job.get("approvedBlueprint"))
    if not planned_outline:
        planned_outline = _normalize_outline_items(outline)
    if planned_outline:
        out["plannedOutline"] = planned_outline
    else:
        out.pop("plannedOutline", None)
    if research := topic_research.inherited(job):
        out["researchSummary"] = {"facts": len(research["facts"]),
                                  "sources": len({row["source_url"] for row in research["facts"]}),
                                  "unresolved": sum(row["status"] == "unresolved" for row in research.get("gaps", [])),
                                  "outcome": research.get("outcome")}
    if research_plan.active(job) and (plan := job.get("researchPlan")) and not job.get("resetGoal"):
        if authoring_trial.active(job) and job.get("approvalReady") and (coverage := authoring_requirements.public_review(plan.get("coverage"))):
            out["planCoverage"] = coverage
        automatic = topic_research.version(job) == 2 and plan.get("route") in ("direct", "materials") and not plan.get("analyses")
        gaps = {} if automatic and plan.get("pages") else research_plan.pending(plan)
        out["researchProgress"] = {"questions": len(plan["questions"]), "analyses": len(plan.get("analyses", {})),
                                   "excerpts": len(plan.get("evidence", {})), "pending": len(gaps),
                                   "excluded": len(plan.get("excluded", {})), "failed": len(plan.get("failed", ()))}
        if automatic:
            out["researchProgress"]["usedPages"] = sum(bool(page["refs"]) for page in plan.get("pages", []))
        if gaps:
            if "researchSummary" in out:
                out["researchSummary"].update(unresolved=len(gaps), outcome="unavailable")
            if not automatic and job.get("message") and not job.get("approvalReady"):
                counts = out["researchProgress"]
                out["message"] = (f"已分析 {counts['analyses']}/{counts['questions']} 个问题，保留 {counts['excerpts']} 条原文，"
                                  f"还有 {counts['pending']} 项待补。请查看研究记录并补充原始资料或统计口径。")
    out.setdefault("title", runtime.title_for(job))
    if job.get("postprocess"):
        out["postprocessAction"] = job["postprocess"]["action"]
        if type(job["postprocess"].get("page")) is int:
            out["redoPage"] = job["postprocess"]["page"]
        if isinstance(job["postprocess"].get("slide"), str):
            out["redoSlide"] = job["postprocess"]["slide"]
    out.setdefault("finishedAt", job.get("updated") if job["state"] in runtime.TERMINAL else None)
    out["queueLane"] = runtime._queue_lane(job)
    out["queuePosition"] = max(1, runtime.QUEUE.position(job["id"])) if runtime.QUEUE and job["state"] == "queued" else 0
    out["timings"] = runtime._job_timings(job, time.time())
    if parallel := job.get("parallelAuthoring"):
        out["parallelAuthoring"] = parallel
    out["artifacts"] = dict(job.get("artifacts") or {})
    raw_pages = job.get("pages")
    out["pages"] = raw_pages if isinstance(raw_pages, list) else []
    out["pageCount"] = max(0,raw_pages) if type(raw_pages) is int else len(out["pages"])
    out.setdefault("deliveryStatus", None)
    actions = []
    if job.get("agentPhase"):
        out["conversation"] = runtime._root_id(job)
        actions.append("open_conversation")
    if job["state"] not in runtime.TERMINAL and not job.get("cancelRequested") and not job.get("commit"):
        actions.append("cancel")
    if job["state"] in runtime.TERMINAL and job.get("agentPhase") in (None, "produce") and not job.get("hidden"):
        actions.append("remove")
    if runtime.can_retry(job):
        actions.append("retry_in_conversation" if job.get("agentPhase") else "retry")
    if job["state"] == "done":
        if job.get("project") and not runtime._resolve_project(job["project"]):
            out["deliveryStatus"] = "removed" if job.get("commit") else "needs_review"
        elif not job.get("commit"):
            out["deliveryStatus"] = "needs_review"
        if out["deliveryStatus"] == "verified":
            pptx = out["artifacts"].get("pptx")
            if pptx:
                if runtime._valid_published_pptx(runtime.ROOT / pptx):
                    actions.append("download")
                    if (job.get("universalAuthoring") or {}).get("draftHash") and blueprint.eligible(job):
                        actions.append("copy_draft")
                else:
                    out["deliveryStatus"] = "removed"
            if out["deliveryStatus"] == "verified" and job.get("pages"):
                out["pages"] = [p for p in job["pages"] if (runtime.ROOT / p).is_file() and runtime.delivery.inside(runtime.ROOT / p, runtime.PROJECTS)]
                if out["pages"]:
                    actions.append("preview")
            if paths := out["artifacts"].get("templates"):
                try:
                    folder, _ = runtime.delivery.registered(runtime.TEMPLATES, job["templateId"])
                    available = (paths == [os.path.relpath(folder, runtime.PM_ROOT)]
                                 and runtime._studio_template_status(folder, job["commit"].get("templateHash"))[0])
                except (OSError, ValueError, KeyError):
                    available = False
                if available:
                    actions.append("open_templates")
                else:
                    out["deliveryStatus"] = "removed"
        else:
            out["artifacts"], out["pages"] = {}, []
        if out["deliveryStatus"] == "removed":
            out["artifacts"], out["pages"] = {}, []
    if job.get("previewVersions"):
        versions = job["previewVersions"]
        out["previewVersions"] = {path: versions[path] for path in out["pages"] if path in versions}
    out["actions"] = actions
    out["retryable"] = runtime.can_retry(job)
    if out.get("error"):
        out["error"] = {**out["error"], "retryable":out["retryable"]}
    return out


def task_list(runtime, state, mode, limit, actor=None, scope="mine"):
    with runtime.JOBS_LOCK:
        items = [runtime.public_job(j) for j in runtime.JOBS_STATE.values()
                 if not j.get("hidden") and j.get("agentPhase") in (None, "produce")
                 and runtime._owner_in_scope(j.get("ownerId"), actor, scope)
                 and (mode in ("", "all") or j["mode"] == ("extract" if mode == "template" else mode))]
    counts = {s:0 for s in ("all","active","done","failed","cancelled","unavailable")}
    filtered = []
    for item in sorted(items, key=lambda j:j["created"], reverse=True):
        category = item["state"] if item["state"] in runtime.TERMINAL else "active"
        if category == "done" and item["deliveryStatus"] != "verified":
            category = "unavailable"
        counts["all"] += 1
        counts[category] += 1
        if state in ("all", category):
            filtered.append({**item, "phase":item.get("agentPhase"), "pages":item["pageCount"],
                             "modeLabel":runtime.MODE_RULES.get(item["mode"], (item["mode"],))[0],
                             "pptx":item["artifacts"].get("pptx")})
    return {"items":filtered[:limit], "counts":counts}


def settings_for(runtime, job):
    mode = job.get("mode")
    profile = job.get("profile")
    if profile is None and mode in runtime.DEFAULT_PROFILES:
        profile = "standard" if job.get("agentPhase") else "quick"
    templates = list(job.get("templates") or ([job["template"]] if job.get("template") else []))
    return {"mode":mode,"profile":profile,"model":job.get("model",runtime.engine.DEFAULT_MODEL),
            "sources":job.get("sources") or [],"template":templates[0] if templates else None,
            "templates":templates,"urls":job.get("urls") or [],"options":dict(job.get("options") or {}),
            "pages":job.get("targetPages"),"ratio":job.get("ratio"),"sourceNames":job.get("sourceNames", {})}


def conversations(runtime, actor=None, scope="mine"):
    groups = {}
    for job in sorted(runtime.JOBS_STATE.values(), key=lambda j:j["created"]):
        if job.get("agentPhase") and runtime._owner_in_scope(job.get("ownerId"), actor, scope):
            groups.setdefault(runtime._root_id(job), []).append(job)
    return groups


def conversation_detail(runtime, jid, actor=None):
    with runtime.JOBS_LOCK:
        job = runtime._get(jid, actor=actor)
        if not job.get("agentPhase"):
            raise runtime.APIError(404,"not_found","对话不存在")
        rid = runtime._root_id(job)
        chain = runtime.conversations(actor=actor, scope="all")[rid]
        turns, output = [], None
        for item in chain:
            view = runtime.public_job(item)
            base = {"jobId":view["id"],"phase":view["agentPhase"],"state":view["state"]}
            if not view.get("retryOf"):
                user_turn = {**base,"role":"user","text":view["prompt"]}
                if changes := view.get("materialChanges"):
                    user_turn["materialChanges"] = changes
                turns.append(user_turn)
            if view.get("message") and view["state"] == "done":
                agent_turn = {**base,"role":"agent","text":view["message"],"ready":bool(view.get("approvalReady"))}
                if view.get("researchProgress"):
                    agent_turn["researchProgress"] = view["researchProgress"]
                if view.get("reviewPendingPages"):
                    agent_turn["reviewPendingPages"] = view["reviewPendingPages"]
                if view.get("proposal") is not None:
                    agent_turn["proposal"] = view["proposal"]
                turns.append(agent_turn)
            if view.get("deliveryStatus") == "verified" and view["agentPhase"] == "produce":
                output = view
        return {"id":rid,"title":runtime.title_for(chain[0]),"settings":runtime.settings_for(chain[-1]),
                "turns":turns,"latest":runtime.public_job(chain[-1]),"output":output}


def conversation_research(runtime, rid, jid, actor=None):
    """Read one turn only. Never attach this projection to jobs, SSE, or model history."""
    with runtime.JOBS_LOCK:
        root = runtime._get(rid, actor=actor)
        job = runtime._get(jid, actor=actor)
        plan = job.get("researchPlan")
        if (runtime._root_id(root) != rid or runtime._root_id(job) != rid or root.get("ownerId") != job.get("ownerId")
                or not research_plan.active(job) or not plan or job.get("resetGoal")):
            raise runtime.APIError(404, "not_found", "未找到本轮研究记录。")
        rows = {}
        for ref, row in plan.get("evidence", {}).items():
            entry = {key: row[key] for key in ("q", "claim", "excerpt", "publisher", "scope", "period", "conflict",
                                               "angle", "retrieved") if key in row}
            url = row.get("url") or row.get("submittedUrl")
            if topic_research._public_url(url):
                entry["url"] = url
            source = row["source"]
            entry["source"] = (source if row.get("url") else "对话材料" if source == "conversation" else
                               (job.get("sourceNames") or {}).get(source) or Path(source).name)
            rows[ref] = entry
        automatic = topic_research.version(job) == 2 and plan.get("route") in ("direct", "materials") and not plan.get("analyses")
        gaps = {} if automatic and plan.get("pages") else research_plan.pending(plan)
        detail = {"jobId": jid, "evidence": rows, "pending": list(gaps),
                  **{key: plan[key] for key in ("questions", "analyses", "excluded", "story", "pages", "failed")
                     if key in plan}}
        if authoring_trial.active(job) and job.get("approvalReady") and plan.get("coverage"):
            detail["requirements"] = [{key: item[key] for key in ("label", "status", "pages", "sourceRefs", "sourceFound") if key in item}
                                      for item in plan["coverage"]]
        return detail


def conversation_list(runtime, limit, actor=None, scope="mine"):
    with runtime.JOBS_LOCK:
        items = []
        for rid, chain in runtime.conversations(actor=actor, scope=scope).items():
            latest = chain[-1]
            j = runtime.public_job(latest)
            retryable = {"retryable": True} if (topic_research.version(latest) == 2 and j["state"] == "failed"
                                                 and "retry_in_conversation" in j["actions"]) else {}
            items.append({"id":rid,"title":runtime.title_for(chain[0]),"turns":len(chain),"state":j["state"],
                          "phase":j["agentPhase"],"approvalReady":bool(j.get("approvalReady")),
                          "updated":j["updated"],"project":j.get("project"),"pptx":j["artifacts"].get("pptx"), **retryable})
    return sorted(items,key=lambda j:j["updated"],reverse=True)[:limit]


def job_artifacts(runtime, jid, actor=None):
    job = runtime.get_job(jid, actor=actor)
    if not job:
        return None
    pptx = job["artifacts"].get("pptx")
    slides = job.get("pages") or []
    exports_list = []
    notes = None
    if pptx and (runtime.ROOT / pptx).is_file() and runtime.delivery.inside(runtime.ROOT / pptx, runtime.PROJECTS):
        delivery_dir = (runtime.ROOT / pptx).parent.parent
        exports_list = runtime._project_exports(delivery_dir, pptx)
        if slides and job.get("deliveryStatus") == "verified":
            try:
                notes = runtime._delivery_notes(job.get("project") or delivery_dir.name, delivery_dir, slides)
            except OSError:
                logging.warning("无法读取任务 %s 的演讲备注", jid)
    pending = job.get("reviewPendingPages", [])
    if pending:
        for entry in exports_list:
            entry["label"] = "待复核稿 · " + entry["label"]
    return {**job["artifacts"],"pptx":pptx,"pptxName":Path(pptx).name if pptx else None,
            "exports":exports_list,"slides":slides,"cover":slides[0] if slides else None,"notes":notes,
            "reviewPendingPages":pending}


def _apply_confirmed_card(runtime, confirmed, next_settings, base_text, is_goal):
    """把用户在确认卡片里点选/微调的结构化项合并进设置和确认文案。"""
    if not isinstance(confirmed, dict):
        return next_settings, base_text, None
    notes = []
    if isinstance(confirmed.get("options"), dict):
        merged_opts = {**(next_settings.get("options") or {}), **confirmed["options"]}
        next_settings["options"] = runtime._normalize_options(merged_opts)
    if confirmed.get("ratio"):
        next_settings["ratio"] = confirmed["ratio"]
    if confirmed.get("pages") is not None:
        raw_p = confirmed.get("pages")
        if isinstance(raw_p, int) and 1 <= raw_p <= 60:
            next_settings["pages"] = raw_p
    if "templates" in confirmed and isinstance(confirmed["templates"], list):
        next_settings["templates"] = confirmed["templates"]
        next_settings["template"] = confirmed["templates"][0] if confirmed["templates"] else None
    if is_goal:
        labels = [("audience", "受众"), ("intent", "沟通目的"), ("coreMessage", "核心观点"),
                  ("deliveryContext", "使用场景")]
        for k, zh in labels:
            v = str(confirmed.get(k) or "").strip()
            if v:
                notes.append(f"- {zh}：{v[:400]}")
        if confirmed.get("canvas"):
            next_settings["ratio"] = str(confirmed["canvas"]).strip()
            notes.append(f"- 画布比例：{next_settings['ratio']}")
        if confirmed.get("pages"):
            notes.append(f"- 页数：{confirmed['pages']}")
    else:
        direction = confirmed.get("direction")
        if isinstance(direction, dict) and direction.get("name"):
            parts = [f"选定视觉方向：{str(direction['name'])[:60]}"]
            if direction.get("visualStyle"):
                parts.append(f"风格 {str(direction['visualStyle'])[:40]}")
                opts = dict(next_settings.get("options") or {})
                if str(direction["visualStyle"]).strip() in runtime._valid_style_ids():
                    opts["visualStyle"] = str(direction["visualStyle"]).strip()
                    next_settings["options"] = opts
            if direction.get("note"):
                parts.append(str(direction["note"])[:240])
            if direction.get("fonts"):
                parts.append(f"字体 {str(direction['fonts'])[:80]}")
            if isinstance(direction.get("palette"), dict) and direction["palette"]:
                parts.append("配色 " + json.dumps(direction["palette"], ensure_ascii=False))
            notes.append("- " + "；".join(parts))
        if isinstance(confirmed.get("extraNote"), str) and confirmed["extraNote"].strip():
            notes.append(f"- 补充要求：{confirmed['extraNote'].strip()[:400]}")
    if not notes:
        return next_settings, base_text, None
    supplement = "\n\n【用户在确认卡中锁定/调整的参数】\n" + "\n".join(notes)
    user_summary = base_text + "\n" + "\n".join(notes)
    return next_settings, user_summary, supplement


def _proposal_origin(runtime, previous, actor):
    origin = runtime.JOBS_STATE.get(previous.get("proposalSource"))
    if (origin and origin.get("message") and runtime._root_id(origin) == runtime._root_id(previous)
            and runtime._actor_can_access(origin.get("ownerId"), actor)):
        return origin
    return previous


def _draft_edits(previous, deck, confirmed):
    from engine_core import universal

    edited, changes = revisions.edit(deck, confirmed)
    options = previous.get("options") or {}
    chosen = confirmed.get("options")
    if chosen is not None and not isinstance(chosen, dict):
        raise ValueError("请检查方案选项。")
    if chosen and "theme" in chosen:
        if chosen["theme"] not in tuple(blueprint.THEMES):
            raise ValueError("主题已不可用，请重新选择。")
        options = {**options, "theme": chosen["theme"]}
    checked = universal.validated(edited, {**previous, "options": options}, approved=True)
    result = {}
    if topic_research.version(previous) == 2:
        plan = research_plan.handoff(previous, {}, {"blueprint": checked})
        if authoring_trial.active(previous) and (coverage := authoring_requirements.public_review(plan.get("coverage"))):
            result["planCoverage"] = coverage
    token = revisions.digest(previous["id"], deck, checked, changes)
    return checked, {**result, "changes": changes, "reviewToken": token}


def _confirmed_edits(runtime, previous, deck, confirmed):
    checked, receipt = _draft_edits(previous, deck, confirmed)
    if confirmed.get("reviewToken") != receipt["reviewToken"]:
        raise runtime.APIError(409, "preview_changed", "方案或修改内容已变化，请重新预览修改。")
    return checked


def preview_blueprint(runtime, payload, actor=None):
    """Read only the current, accessible plan. Do not reserve quota or queue a turn."""
    jid = payload.get("previous")
    confirmed = payload.get("confirmed")
    if not isinstance(jid, str) or not isinstance(confirmed, dict):
        raise ValueError("请打开要修改的方案。")
    with runtime.JOBS_LOCK:
        previous = runtime._get(jid, actor=actor)
        if previous.get("nextTurn"):
            raise runtime.APIError(409, "conversation_advanced", "对话已更新，请重新打开最新方案。")
        if (previous["state"] != "done" or previous.get("agentPhase") not in ("design", "revise")
                or previous.get("resetGoal") or not previous.get("approvalReady")):
            raise ValueError("请先等 Agent 给出可确认的逐页方案。")
        origin = _proposal_origin(runtime, previous, actor)
        deck = (origin.get("proposal") or {}).get("blueprint")
        snapshot = dict(previous)
    return preview_edits(runtime, snapshot, deck, confirmed, preview_page=payload.get("previewPage"))


def preview_edits(runtime, snapshot, deck, confirmed, *, preview_page=None):
    from engine_core import draft_preview, universal

    checked, result = _draft_edits(snapshot, deck, confirmed)
    options = (snapshot.get("options") or {}) | (confirmed.get("options") or {})
    usage = options.get("imageUsage")
    if usage is not None and (not isinstance(usage, list) or not all(isinstance(v, str) for v in usage)):
        raise ValueError("请检查配图选项。")
    universal.feasible_themes(checked, runtime.PM_ROOT, require_current=True, image_usage=usage)
    result["review"] = universal.review_summary(checked, {**snapshot, "options": options})
    result["residuals"] = revisions.residuals(deck, checked)
    if preview_page is not None:
        result["layoutPreview"] = draft_preview.comparison(
            deck, checked, runtime.PM_ROOT, preview_page,
            before_usage=(snapshot.get("options") or {}).get("imageUsage"), after_usage=usage)
    return result


def create_agent_turn(runtime, payload, actor=None):
    """沿已保存的对话上下文推进目标、方案、制作与修订。"""
    runtime._require_accepting_jobs()
    action = payload.get("action")
    text = payload.get("text")
    previous_id = payload.get("previous")
    materials = payload.get("materials")
    if action not in {"message", "confirm", "retry"}:
        raise ValueError("无效的对话操作。")
    material_request = None
    if materials is not None:
        if action != "message" or previous_id is None:
            raise ValueError("请在现有制作对话中更新资料。")
        material_request = conversation_materials.request_id(materials)
        if text is None:
            text = ""
    if action == "message" and (not isinstance(text, str) or (not text.strip() and not material_request) or len(text) > 32000):
        raise ValueError("请输入有效的对话内容。")
    if previous_id is None:
        if action != "message":
            raise ValueError("请先发送制作需求。")
        settings = payload.get("settings")
        if not isinstance(settings, dict):
            raise ValueError("缺少制作设置。")
        return runtime.create_job({**settings, "prompt": text},
                          agent={"agentPhase": "goal", "titlePrompt": text, "agentAction": action}, actor=actor)
    if not isinstance(previous_id, str) or not re.fullmatch(r"job_[0-9]{8}_[0-9]{6}_[a-f0-9]{4}", previous_id):
        raise ValueError("无效的对话记录。")

    with runtime.JOBS_LOCK:
        previous = runtime.JOBS_STATE.get(previous_id)
        if not previous:
            if runtime._is_enterprise_mode():
                raise runtime.APIError(404, "not_found", "对话不存在")
            raise ValueError("对话记录已找不到，请新建对话。")
        runtime._require_access(previous.get("ownerId"), actor, "无权访问该任务")
        if not previous.get("agentPhase"):
            raise ValueError("对话记录已找不到，请新建对话。")
        if previous["state"] not in runtime.TERMINAL:
            raise ValueError("Agent 正在处理上一条消息。")
        if previous.get("nextTurn"):
            next_turn = runtime.get_job(previous["nextTurn"], actor=actor)
            if next_turn:
                if material_request and (next_turn.get("materialChanges") or {}).get("id") != material_request:
                    raise runtime.APIError(409, "conversation_advanced", "对话已更新，请核对当前资料后再提交。")
                return next_turn
        phase = previous["agentPhase"]
        goal = previous.get("goal")
        approved = previous.get("approved")
        delivery = previous.get("delivery")
        universal_revision = previous.get("universalRevision")
        confirmed_material = ""
        knowledge_scope = previous.get("confirmedKnowledgeScope")
        quality_outline = previous.get("qualityOutline")
        approved_blueprint = previous.get("approvedBlueprint")
        next_settings = runtime.settings_for(previous)
        if payload.get("model") is not None:
            next_settings["model"] = payload["model"]
        if phase == "produce" and "download" in runtime.public_job(previous)["actions"]:
            delivery = {"project": previous["project"], "pptx": previous["artifacts"]["pptx"]}
            universal_revision = previous.get("universalAuthoring") is not None
        material_state = {}
        discard_prior = False
        title_prompt = previous.get("titlePrompt")
        if material_request:
            if previous["mode"] not in runtime.DEFAULT_PROFILES:
                raise ValueError("当前制作方式无法在对话中更新资料。")
            sources, changes, discard_prior = conversation_materials.apply(runtime, previous, next_settings, materials, actor)
            next_settings["sources"] = sources
            material_state["materialChanges"] = {"id": material_request, "entries": changes}
            material_prompt = text.strip()
            if not text.strip():
                text = "请根据更新后的资料重新确认制作目标。" if discard_prior else "请结合新增资料继续当前制作需求。"
            # A material update begins a new draft in the same conversation. The prior work stays downloadable.
            delivery = universal_revision = approved = approved_blueprint = quality_outline = None
            if discard_prior:
                goal = knowledge_scope = None
                title_prompt = material_prompt or next((Path(item["name"]).stem for item in changes
                                                      if item["action"] != "remove"), "更新资料后的演示稿")
            phase = "design" if goal else "goal"
        elif action == "confirm":
            if previous["state"] != "done" or not previous.get("approvalReady") or phase == "produce":
                raise ValueError("请先等 Agent 给出可确认的方案。")
            confirmed = payload.get("confirmed")
            if isinstance(confirmed, dict):
                key = "coreMessage" if phase == "goal" or previous.get("resetGoal") else "extraNote"
                if isinstance(confirmed.get(key), str):
                    confirmed_material = confirmed[key].strip()[:400]
                    if key == "coreMessage" and topic_research.version(previous):
                        confirmed_material = ""
            if phase == "goal" or previous.get("resetGoal"):
                selected_scope = confirmed.get("knowledgeScope") if isinstance(confirmed, dict) else None
                knowledge_scope = selected_scope if selected_scope in ("internal", "fictional") else None
                phase, goal = "design", previous["message"]
                text = "我确认了制作目标和模板选择，请提出完整的制作方案。"
                next_settings, text, supplement = runtime._apply_confirmed_card(confirmed, next_settings, text, is_goal=True)
                if supplement:
                    goal = goal + supplement
            else:
                origin = _proposal_origin(runtime, previous, actor)
                phase, approved = "produce", origin["message"]
                origin_proposal = origin.get("proposal") or {}
                approved_blueprint = origin_proposal.get("blueprint")
                if isinstance(confirmed, dict) and {"chartEdits", "textEdits", "reviewToken"}.intersection(confirmed):
                    approved_blueprint = _confirmed_edits(runtime, previous, approved_blueprint, confirmed)
                elif isinstance(confirmed, dict) and "pageTitles" in confirmed:
                    approved_blueprint = blueprint.with_page_titles(approved_blueprint, confirmed["pageTitles"])
                outline = origin_proposal.get("outline") or []
                quality_outline = outline if outline and all(row.get("carrier") and row.get("evidence") for row in outline) else None
                text = "我确认了这份修订方案，请修改。" if delivery else "我确认了这份制作方案，请开始制作。"
                next_settings, text, supplement = runtime._apply_confirmed_card(confirmed, next_settings, text, is_goal=False)
                themes = origin_proposal.get("themes") or {}
                if approved_blueprint and (theme := (next_settings.get("options") or {}).get("theme")):
                    if reason := (themes.get(theme) or {}).get("unavailable"):
                        raise ValueError(reason)
                if supplement:
                    approved = approved + supplement
        elif action == "retry":
            if not runtime.can_retry(previous):
                raise ValueError("当前任务不需要重试。")
            text = previous["prompt"]
        elif phase == "produce":
            phase = "revise" if delivery else "design"
        elif previous.get("resetGoal"):
            phase = "goal"

        next_research = {}
        boundary = {"options": next_settings.get("options"), "prompt": text,
                    "researchBoundary": previous.get("researchBoundary"),
                    "localOnlyResearch": topic_research.local_only(previous)}
        planned = topic_research.version(previous)
        if planned and research_plan.asks_closed(text):
            boundary["researchBoundary"] = "closed"
        resolving = (planned and phase == "goal" and action == "message" and not material_request
                     and research_plan.goal_policy(previous) == "conflict"
                     and (research_plan.asks_closed(text) or research_plan.public_required({"prompt": text})))
        if resolving:
            title_prompt = text
            boundary.pop("researchBoundary", None)
            boundary.pop("localOnlyResearch", None)
            if research_plan.asks_closed(text):
                boundary["researchBoundary"] = "closed"
        tightening = planned and ((topic_research.closed(boundary) and not topic_research.closed(previous))
                                  or (topic_research.local_only(boundary) and not topic_research.local_only(previous)))
        if topic_research.closed(boundary):
            next_research["researchBoundary"] = "closed"
            if topic_research.local_only(boundary):
                next_research["localOnlyResearch"] = True
            if not topic_research.closed(previous) and phase == "produce":
                phase, approved = ("revise" if delivery else "design"), None
                approved_blueprint = None
                text = "请按闭卷要求重新制定逐页方案，只使用我已提交的材料。"
        elif not material_request and (research := topic_research.inherited(previous)):
            next_research["research"] = research
        if tightening:
            phase, goal, delivery, universal_revision = "goal", None, None, None
            approved = approved_blueprint = quality_outline = knowledge_scope = None
            title_prompt = text
            next_settings["urls"] = []
            next_research["newResearchBoundary"] = True
        if planned:
            next_research["researchVersion"] = planned
            next_research.update(authoring_requirements.for_turn(previous, text, action))
            if not (discard_prior or tightening or previous.get("resetGoal") and action != "confirm"):
                if previous.get("researchGoal"):
                    next_research["researchGoal"] = previous["researchGoal"]
                    if phase == "design" and action == "confirm" and isinstance(confirmed, dict):
                        updates = {k: confirmed[k] for k in ("decision", "hypothesis") if k in confirmed}
                        if not updates and confirmed.get("coreMessage"):
                            updates["hypothesis"] = confirmed["coreMessage"]
                        trial = authoring_trial.active(previous)
                        if trial and "intent" in confirmed:
                            updates["intent"] = confirmed["intent"]
                        next_research["researchGoal"] = research_plan.goal({**previous["researchGoal"], **updates}, trial=trial)
                if previous.get("researchPlan") and not previous.get("resetGoal"):
                    next_research["researchPlan"] = previous["researchPlan"]
                    if phase == "produce":
                        if action == "confirm":
                            plan = previous["researchPlan"]
                            proposal = dict(origin_proposal)
                            if approved_blueprint:
                                proposal["blueprint"] = approved_blueprint
                            next_research["researchPlan"] = research_plan.handoff(previous, {
                                "pageLinks": plan.get("pages"), "story": plan.get("story"), "reply": approved,
                            }, proposal)
                        if not previous["researchPlan"].get("pages"):
                            raise ValueError("请先完成逐页依据核对。")
                        if admitted := research_plan.projected(previous):
                            next_research["research"] = admitted
                    elif data := topic_research.inherited(previous):
                        next_research["research"] = data
            if previous.get("resetGoal") or tightening or discard_prior:
                next_research.pop("research", None)
        revision = previous.get("materialRevision")
        turns = runtime.conversation_detail(previous_id, actor=actor)["turns"]
        context = conversation_materials.since_revision(turns, revision)[-16:]
        if resolving:
            # Keep the brief in context, but do not reinterpret a resolved conflict as a fresh source request.
            next_research["newResearchBoundary"] = True
            context = [{**turn, "supersededBoundary": True} for turn in context if turn.get("role") == "user"]
        elif tightening:
            context = []
        elif material_request:
            context = ([] if discard_prior else [turn for turn in context if turn["role"] == "user"
                       and runtime.JOBS_STATE[turn["jobId"]].get("agentAction") == "message"])
        elif revision:
            material_state["materialRevision"] = revision
        for turn in context:
            turn.pop("materialChanges", None)
            turn.pop("researchProgress", None)
            source_job = runtime.JOBS_STATE[turn["jobId"]]
            if turn["role"] == "user":
                for key in ("agentAction", "confirmedMaterial"):
                    if key in source_job:
                        turn[key] = source_job[key]
            elif turn.get("proposal"):
                turn["closedResearch"] = topic_research.closed(source_job)
                if source_job.get("proposalSource"):
                    turn["proposalSource"] = source_job["proposalSource"]
        next_turn = runtime.create_job({**next_settings, "prompt": text},
            retry_of=previous_id if action == "retry" else None, previous=previous, actor=actor, agent={"agentPhase": phase,
                  "sessionId": None if material_request or tightening else previous.get("sessionId"), "titlePrompt": title_prompt,
                  "agentAction": action, "confirmedMaterial": confirmed_material or (None if material_request or tightening else previous.get("confirmedMaterial")),
                  "confirmedKnowledgeScope": knowledge_scope,
                  "delivery": delivery, "universalRevision": universal_revision, "goal": goal, "approved": approved, "approvedBlueprint": approved_blueprint, "qualityOutline": quality_outline, "context":context, **next_research, **material_state})
        return next_turn


def _reference_edit_configured(runtime):
    return runtime.preflight.image_capability(os.environ)["reference_edit"]
