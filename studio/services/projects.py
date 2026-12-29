"""Project metadata, published versions, previews and post-processing requests."""

import base64
import json
import re
import secrets
import shutil
import sys
import time
import zipfile
import zlib
from pathlib import Path
from urllib.parse import unquote
from xml.etree.ElementTree import ParseError


def _clean_title(runtime, text):
    """去掉 Markdown 标题/加粗等噪声，得到人类可读标题。"""
    s = re.sub(r"^[#>\s\-*`]+", "", (text or "").strip())
    s = re.sub(r"\*\*|__|~~|`", "", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()[:80]


def _pretty_slug(runtime, name):
    """把历史目录 slug 整理成可读标题。"""
    s = re.sub(r"_studio_\d{6}_[a-f0-9]{4}_\d{8}$", "", name or "")
    s = re.sub(r"_(?:ppt169|ppt43|story|xiaohongshu|moments|wechat|banner|a4)?_?\d{8}$", "", s)
    s = re.sub(r"_+", " ", s).strip()
    return runtime._clean_title(s) or name


def _export_label(runtime, filename):
    stem = Path(filename).stem
    tags = []
    if "_narrated" in stem:
        tags.append("旁白配音版")
    if "_native_charts_tables" in stem:
        tags.append("原生可编辑图表版")
    if "_kiosk" in stem:
        tags.append("自动播放版")
    return " · ".join(tags) if tags else "标准 PPTX"


def _embed_preview_images(runtime, target, svg):
    image_dir = (target.parent.parent / "images").resolve()
    allowed_roots = (runtime.PROJECTS, runtime.JOBS, runtime.ROOT)

    def embed_image(match):
        asset = (target.parent / unquote(match[3])).resolve()
        mime = runtime.PREVIEW_IMAGE_MIME.get(asset.suffix.lower())
        if not mime or not asset.is_relative_to(image_dir):
            return match[0]
        if not any(image_dir.is_relative_to(base.resolve()) for base in allowed_roots):
            return match[0]
        try:
            encoded = base64.b64encode(asset.read_bytes()).decode("ascii")
        except OSError:
            return match[0]
        return f"{match[1]}{match[2]}data:{mime};base64,{encoded}{match[2]}"

    return runtime.PREVIEW_IMAGE_REF.sub(embed_image, svg)


def _inline_svg_icons_for_render(runtime, project_dir, svg_text):
    """在无头渲染返回 SVG 前内联 <use data-icon="..."/>，与 svg_editor 渲染保持一致。"""
    if 'data-icon="' not in svg_text:
        return svg_text
    scripts_dir = runtime.PM_ROOT / "skills/ppt-master/scripts"
    finalize_dir = scripts_dir / "svg_finalize"
    if not finalize_dir.is_dir():
        return svg_text
    try:
        for p in (str(scripts_dir), str(finalize_dir)):
            if p not in sys.path:
                sys.path.insert(0, p)
        from embed_icons import (
            collect_svg_ids, extract_paths_from_icon,
            generate_icon_group, parse_use_element, resolve_icon_path,
        )
        from resource_paths import icon_dir_for_project
        icons_dir = icon_dir_for_project(project_dir)
        pat = re.compile(r'<use\s+[^>]*data-icon="[^"]*"[^>]*/>')
        matches = list(pat.finditer(svg_text))
        if not matches:
            return svg_text
        used_ids = collect_svg_ids(svg_text)
        out = svg_text
        for match in reversed(matches):
            try:
                attrs = parse_use_element(match.group(0))
                icon_name = str(attrs.get("icon") or "")
                if not icon_name:
                    continue
                icon_path, _ = resolve_icon_path(icon_name, icons_dir)
                elements, style, base_size = extract_paths_from_icon(
                    icon_path, str(attrs.get("fill", "#000000")), target_dir=project_dir / "svg_output"
                )
                if elements:
                    repl = generate_icon_group(attrs, elements, style, base_size, used_ids=used_ids)
                    out = out[:match.start()] + repl + out[match.end():]
            except Exception:
                continue
        return out
    except Exception:
        return svg_text


def _project_meta(runtime, directory):
    meta = runtime.read_json(Path(directory) / runtime.PROJECT_META)
    return meta if isinstance(meta, dict) else {}


def _write_project_meta(runtime, project, job=None, title=None, current=None, previous_exports=()):
    d = runtime.PROJECTS / project
    if not d.is_dir():
        return {}
    f = d / runtime.PROJECT_META
    tmp = f.with_name(f".{f.name}.{secrets.token_hex(4)}.tmp")
    if not all(runtime.delivery.inside(path, d) for path in (f, tmp)):
        raise ValueError("作品元数据路径无效。")
    meta = runtime._project_meta(d)
    if not meta and f.is_file():
        try:
            if f.stat().st_size > 2:
                shutil.copyfile(f, f.with_suffix(".json.corrupt"))
        except OSError:
            pass
    if job:
        meta.setdefault("job", job.get("id"))
        meta.setdefault("mode", job.get("mode"))
        meta.setdefault("created", job.get("created"))
        if job.get("ownerId"):
            meta.setdefault("ownerId", job["ownerId"])
            meta.setdefault("ownerName", job.get("ownerName") or "")
        if not meta.get("title"):
            source = (job.get("titlePrompt") or job.get("prompt") or "").strip()
            meta["title"] = runtime._clean_title(source.splitlines()[0] if source else "") or project
    if title:
        meta["title"] = title
    if current:
        archived = [entry["path"] for entry in previous_exports if not entry.get("historical")]
        if archived:
            meta["previousExports"] = list(dict.fromkeys([*archived, *runtime._previous_export_paths(meta)]))
        meta["currentDelivery"] = current
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)
    return meta


def _active_delivery_dir(runtime, d, meta):
    pointer = meta.get("currentDelivery")
    if isinstance(pointer, dict) and isinstance(pointer.get("pptx"), str) and pointer["pptx"]:
        pptx = runtime.ROOT / pointer["pptx"]
        if pptx.is_file() and runtime.delivery.inside(pptx, runtime.PROJECTS):
            return pptx.parent.parent
    return d


def _checked_pptx_archive(runtime, path, file_version):
    try:
        with zipfile.ZipFile(path) as archive:
            runtime.delivery._validate_pptx(archive)
    except (OSError, ValueError, RuntimeError, zlib.error, zipfile.BadZipFile, ParseError):
        return False
    return True


def _valid_published_pptx(runtime, path):
    if path.suffix.lower() != ".pptx" or path.name.startswith("."):
        return False
    try:
        if not path.is_file() or not runtime.delivery.inside(path, runtime.PROJECTS):
            return False
        stat = path.stat()
    except (OSError, RuntimeError):
        return False
    # A replacement or content edit invalidates a previous integrity result.
    version = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    return runtime._checked_pptx_archive(path, version)


def _previous_export_paths(runtime, meta):
    paths = meta.get("previousExports")
    return [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []


def _export_entry(runtime, path, primary_rel):
    rel = runtime.delivery._public_ref(path, runtime.ROOT)
    return {"path":rel, "name":path.name, "label":runtime._export_label(path.name), "primary":rel == primary_rel}


def _project_exports(runtime, delivery_dir, primary_rel):
    exp_dir = delivery_dir / "exports"
    if not exp_dir.is_dir():
        return []
    items = [runtime._export_entry(path, primary_rel) for path in exp_dir.glob("*.pptx") if runtime._valid_published_pptx(path)]
    items.sort(key=lambda item: (not item["primary"], item["name"]))
    return items


def _project_notes_count(runtime, delivery_dir):
    notes_dir = delivery_dir / "notes"
    if not notes_dir.is_dir():
        return 0
    return sum(
        1 for p in notes_dir.glob("*.md")
        if p.is_file() and p.name != "total.md" and runtime.delivery.inside(p, delivery_dir) and p.stat().st_size > 0
    )


def project_notes(runtime, pid, actor=None):
    d = runtime._resolve_project(pid, actor=actor)
    if not d:
        raise runtime.APIError(404, "not_found", "作品不存在")
    meta = runtime._project_meta(d)
    record = runtime._project_record(d)
    delivery_dir = runtime._active_delivery_dir(d, meta)
    return runtime._delivery_notes(pid, delivery_dir, record["slidePaths"])


def _delivery_notes(runtime, pid, delivery_dir, slides):
    notes_dir = delivery_dir / "notes"
    items = []
    for idx, slide_rel in enumerate(slides):
        stem = Path(slide_rel).stem
        text = ""
        if notes_dir.is_dir():
            cand = notes_dir / f"{stem}.md"
            if cand.is_file() and runtime.delivery.inside(cand, delivery_dir):
                text = cand.read_text(encoding="utf-8", errors="replace").strip()
        items.append({"index": idx, "slide": stem, "text": text})
    total_text = ""
    if notes_dir.is_dir():
        total_file = notes_dir / "total.md"
        if total_file.is_file() and runtime.delivery.inside(total_file, delivery_dir):
            total_text = total_file.read_text(encoding="utf-8", errors="replace").strip()
    return {"id": pid, "items": items, "hasNotes": any(it["text"] for it in items) or bool(total_text), "total": total_text}


def _project_record(runtime, d, meta=None):
    if meta is None:
        meta = runtime._project_meta(d)
    raw_pointer = meta.get("currentDelivery")
    pointer = raw_pointer if isinstance(raw_pointer, dict) and isinstance(raw_pointer.get("slides"), list) and isinstance(raw_pointer.get("pptx"), str) else None
    if pointer:
        slide_paths = [p for p in pointer["slides"] if isinstance(p, str) and (runtime.ROOT/p).is_file() and runtime.delivery.inside(runtime.ROOT/p, runtime.PROJECTS)]
        pptx = runtime.ROOT/pointer["pptx"]
        ppts = [pptx] if runtime._valid_published_pptx(pptx) else []
    else:
        slide_paths = [runtime.delivery._public_ref(path, runtime.ROOT) for path in runtime.delivery.preview_pages(d / "svg_output")
                       if path.is_file() and runtime.delivery.inside(path, d)]
        ppts = [path for path in sorted((d / "exports").glob("*.pptx")) if runtime._valid_published_pptx(path)]
    title = meta.get("title") or ""
    if not title:
        for source in sorted((d / "sources").glob("*.md")):
            if not source.is_file() or not runtime.delivery.inside(source, d):
                continue
            with source.open(encoding="utf-8", errors="replace") as source_file:
                heading = next((line for line in source_file if line.startswith("# ")), "")
            cleaned = runtime._clean_title(heading[2:])
            if cleaned:
                title = cleaned
                break
        if not title:
            title = runtime._pretty_slug(d.name)
    primary_pptx = runtime.delivery._public_ref(ppts[-1], runtime.ROOT) if ppts else None
    delivery_dir = runtime._active_delivery_dir(d, meta)
    exports_list = runtime._project_exports(delivery_dir, primary_pptx) if primary_pptx else []
    pending_review = (pointer or {}).get("reviewPendingPages", [])
    if pending_review:
        for entry in exports_list:
            entry["label"] = "待复核稿 · " + entry["label"]
    current_exports = {item["path"] for item in exports_list}
    for rel in runtime._previous_export_paths(meta):
        path = runtime.ROOT / rel
        if rel in current_exports or not runtime._valid_published_pptx(path):
            continue
        item = runtime._export_entry(path, None)
        exports_list.append({**item, "label":"历史版本 · " + item["label"], "historical":True})
    return {
        "id": d.name,
        "ownerId": meta.get("ownerId") or "",
        "ownerName": meta.get("ownerName") or "",
        "title": title,
        "slides": len(slide_paths),
        "slidePaths": slide_paths,
        "pptx": primary_pptx,
        "pptxName": ppts[-1].name if ppts else None,
        "exports": exports_list,
        "notesCount": runtime._project_notes_count(delivery_dir),
        "cover": slide_paths[0] if slide_paths else None,
        "created": float(meta.get("created") or d.stat().st_mtime),
        "studio": bool(meta.get("job")),
        "job": meta.get("job"),
        "mode": meta.get("mode"),
        "hasPptx": bool(ppts),
        "model": runtime.JOBS_STATE.get(meta.get("job"), {}).get("model"),
        "visualReview": bool(runtime.JOBS_STATE.get(meta.get("job"), {}).get("options", {}).get("visualReview")),
        "reviewPendingPages": pending_review,
    }


def list_projects(runtime, *, jobs=None, slide=None, actor=None, scope="mine", directory=None):
    if not runtime.PROJECTS.is_dir():
        return []
    out = []
    if jobs is None:
        jobs = tuple(runtime.JOBS_STATE.copy().values())
    staging = {j.get("workspace") for j in jobs
               if j.get("workspace") and (j.get("state") != "done" or j.get("project") != j.get("workspace"))}
    failed_drafts = {j.get("workspace") or j.get("project") for j in jobs if j["state"] in {"failed", "cancelled"}}
    completed = {j.get("workspace") or j.get("project") for j in jobs if j["state"] == "done"}
    failed_drafts.difference_update(completed)
    slide_rel = runtime.delivery._public_ref(slide, runtime.ROOT) if slide is not None else None
    candidates = runtime.PROJECTS.iterdir() if directory is None else (directory,)
    for d in candidates:
        if not d.is_dir() or d.name.startswith(".") or d.name in staging or not runtime.delivery.inside(d, runtime.PROJECTS):
            continue
        meta = runtime._project_meta(d)
        if not runtime._owner_in_scope(meta.get("ownerId"), actor, scope):
            continue
        raw_pointer = meta.get("currentDelivery")
        pointer = raw_pointer if isinstance(raw_pointer, dict) and isinstance(raw_pointer.get("slides"), list) else None
        if (d / ".studio-delivery").exists() and not pointer:
            continue
        if not (d / "svg_output").is_dir() and not (d / "exports").is_dir():
            continue
        try:
            if slide is not None:
                if pointer:
                    if slide_rel not in pointer["slides"]:
                        continue
                elif slide.parent != d / "svg_output":
                    continue
            record = runtime._project_record(d, meta)
            if record["hasPptx"] or (record["slidePaths"] and d.name not in failed_drafts):
                out.append(record)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    out.sort(key=lambda p: p["created"], reverse=True)
    return out


def _work_for_postprocess(runtime, pid, actor=None):
    directory = runtime._resolve_project(pid, actor=actor)
    items = runtime.list_projects(actor=actor, scope="all", directory=directory) if directory else []
    if not items:
        raise runtime.APIError(404, "not_found", "作品不存在。")
    record = items[0]
    if not record["hasPptx"] or not record["slidePaths"]:
        raise runtime.APIError(409, "invalid_state", "作品暂无完整交付。")
    return record


def _work_slide(runtime, work, index):
    if type(index) is not int or not 0 <= index < len(work["slidePaths"]):
        raise runtime.APIError(404, "not_found", "页面不存在。")
    path = runtime.ROOT / work["slidePaths"][index]
    if not runtime.delivery.inside(path, runtime.PROJECTS) or not path.is_file():
        raise runtime.APIError(404, "not_found", "页面不存在。")
    return path


def create_postprocess_job(runtime, pid, payload, actor=None):
    with runtime.JOBS_LOCK:
        actor = runtime._resolve_actor(actor)
        runtime._require_accepting_jobs()
        work = runtime._work_for_postprocess(pid, actor=actor)
        if payload.get("pptx") != work["pptx"]:
            raise runtime.APIError(409, "invalid_state", "作品已更新，请重新打开预览。")
        action = payload.get("action")
        if action not in ("text", "visual_edit", "redo", "narration"):
            raise ValueError("请选择有效的后处理操作。")
        runtime._check_user_quotas(actor, lane="production", counts_daily=action == "redo")
        if runtime._is_enterprise_mode():
            runtime.require_storage()
        if any(pid in (job.get("project"), (job.get("delivery") or {}).get("project"))
               and job["state"] not in runtime.TERMINAL for job in runtime.JOBS_STATE.values()):
            raise runtime.APIError(409, "invalid_state", "作品已有进行中的修改，请等待完成。")
        directory = runtime._resolve_project(pid)
        current = (runtime._project_meta(directory).get("currentDelivery") or {}).get("job")
        previous = runtime.JOBS_STATE.get(current or work["job"], {})
        model = payload.get("model") or previous.get("model") or runtime.engine.DEFAULT_MODEL
        options = dict(previous.get("options") or {})
        task = {"action":action}
        target_pages = work["slides"]
        review_pending = list(work["reviewPendingPages"])
        if action not in ("narration", "visual_edit"):
            slide = runtime._work_slide(work, payload.get("page"))
            task.update(slide=slide.name, page=payload["page"], native=work["mode"] == "edit")
            if task["native"] and (number := re.fullmatch(r"slide_(\d+)\.svg", slide.name)):
                task["page"] = int(number[1]) - 1
            if (options.get("visualReview") is True and action == "redo"
                    and (model not in runtime.engine.VISION_MODELS or not runtime._visual_review_ready())):
                raise runtime.APIError(422, "capability_unavailable", "此作品的单页重做需要读图模型与 Chromium 巡检。")
        if action == "text":
            task.update(updates=payload.get("updates"), version=payload.get("version"))
            runtime.postprocess.edit_svg(slide, task["updates"], task["version"], native=task["native"])
        elif action == "visual_edit":
            slide_files = [runtime._work_slide(work, i) for i in range(len(work["slidePaths"]))]
            native = work["mode"] == "edit"
            page_plan, slide_ops = runtime.visual_editor.validate_transaction(payload, slide_files, native=native)
            task.update(native=native, deckVersion=payload.get("deckVersion"), pagePlan=page_plan, slideOps=slide_ops)
            target_pages = len(page_plan)
            if review_pending:
                old_index_by_name = {p.name: idx + 1 for idx, p in enumerate(slide_files)}
                pending_set = set(review_pending)
                review_pending = [
                    new_idx for new_idx, item in enumerate(page_plan, start=1)
                    if old_index_by_name.get(item["source"]) in pending_set
                ]
        elif action == "redo":
            prompt = payload.get("instruction")
            if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000:
                raise ValueError("请输入 1 至 2000 字的单页修改意见。")
            if model not in runtime.engine.MODEL_SELECTIONS:
                raise ValueError("请选择可用的制作模型。")
            runtime._check_user_policy(actor, model=model)
            if until := runtime._model_quota(model):
                raise runtime.APIError(429, "RATE_LIMIT", runtime._quota_message(until), retryAt=until)
            task["instruction"] = prompt.strip()
        elif not runtime._capabilities()["narration"]["edge"]:
            raise runtime.APIError(422, "capability_unavailable", "AI 旁白服务尚未就绪。")
        jid = runtime._new_job_id()
        now = time.time()
        title = {"text":"单页轻编辑", "visual_edit":"在线可视化精修", "redo":"单页 AI 重做", "narration":"补配 AI 旁白"}[action] + " · " + work["title"]
        job = {"id":jid, "project":pid, "title":title, "prompt":title, "mode":"dialog", "profile":"quick",
               "state":"queued", "stage":"排队中", "progress":0, "created":now, "updated":now,
               "model":model if action == "redo" else None, "sources":[], "targetPages":target_pages,
               "options":options, "postprocess":task, "delivery":{"pptx":work["pptx"], "project":pid},
               "retainsNarration": bool(previous.get("retainsNarration") or options.get("narrationAudio") or
                                        (previous.get("postprocess") or {}).get("action") == "narration"),
               "reviewPendingPages": review_pending,
               "pages":[], "artifacts":{}, "error":None}
        job["workspace"] = runtime.engine._project_name(job)
        enterprise = runtime._is_enterprise_mode()
        job.update(ownerId=actor.userid if enterprise else "", ownerName=actor.name if enterprise else "")
        runtime._persist_submission(job, "production" if action == "redo" else "postprocess")
        if not runtime.QUEUE.submit(jid, runtime._queue_lane(job)):
            runtime.JOBS_STATE.pop(jid, None)
            try:
                runtime.store.delete(jid)
            except Exception:
                pass
            raise runtime.APIError(503, "queue_unavailable", "任务队列当前繁忙或正在重启，请稍后重试。")
        return runtime.public_job(job)


def _listed_asset(runtime, jobs, rel, target, actor, *, slide):
    """Try the containing work first. A revised delivery may be owned by another directory."""
    def matches(directory):
        records = runtime.list_projects(jobs=jobs, directory=directory, slide=target if slide else None,
                                        actor=actor, scope="all")
        if slide:
            return any(rel in record["slidePaths"] for record in records)
        return any(rel == record["pptx"] or any(rel == item["path"] for item in record["exports"])
                   for record in records)

    try:
        parts = target.resolve().relative_to(runtime.PROJECTS.resolve()).parts
    except (OSError, RuntimeError, ValueError):
        return False
    if len(parts) < 2:
        return False
    # Directory membership is only a hint. Apply the same visibility and roster checks
    # as the catalog, including staging, failed drafts, owners and historical exports.
    return matches(runtime.PROJECTS / parts[0]) or matches(None)


def _registered_download(runtime, rel, target, actor=None):
    with runtime.JOBS_LOCK:
        jobs = tuple(runtime.JOBS_STATE.values())
        for job in jobs:
            if (job["state"] == "done" and (job.get("artifacts") or {}).get("pptx") == rel
                    and runtime._actor_can_access(job.get("ownerId"), actor)
                    and runtime.public_job(job)["artifacts"].get("pptx") == rel):
                return True
        return _listed_asset(runtime, jobs, rel, target, actor, slide=False)


def _registered_slide(runtime, rel, target, actor=None):
    with runtime.JOBS_LOCK:
        jobs = tuple(runtime.JOBS_STATE.values())
        for job in jobs:
            pages = job.get("pages")
            if (isinstance(pages, list) and rel in pages and runtime._actor_can_access(job.get("ownerId"), actor)
                    and rel in runtime.public_job(job)["pages"]):
                return True
        return _listed_asset(runtime, jobs, rel, target, actor, slide=True)


def _resolve_project(runtime, pid, actor=None):
    if not pid or "/" in pid or "\\" in pid or pid.startswith("."):
        return None
    d = runtime.PROJECTS / pid
    if not d.is_dir() or not runtime.delivery.inside(d, runtime.PROJECTS):
        return None
    if runtime._is_enterprise_mode():
        runtime._require_access(runtime._project_meta(d).get("ownerId"), actor, "无权访问该作品")
    return d


def _resolve_render_job(runtime, jid, workspace):
    if not workspace or workspace.startswith(".") or "/" in workspace or "\\" in workspace:
        return None
    with runtime.JOBS_LOCK:
        job = runtime.JOBS_STATE.get(jid)
        if (not job or job.get("workspace") != workspace
                or job["state"] not in {"preparing", "running", "exporting"}
                or (job.get("options") or {}).get("visualReview") is not True):
            return None
    run = runtime.JOBS / jid / "run"
    refinement = job.get("postprocess") or {}
    project = (run / runtime.postprocess.NATIVE_EDIT_WORKSPACE if refinement.get("native") and refinement.get("action") == "redo"
               else run / "projects" / workspace)
    if not project.is_dir() or not runtime.delivery.inside(project, runtime.JOBS):
        return None
    if any(not runtime.delivery.inside(project / name, project) for name in ("svg_output", "images", "icons")):
        return None
    return project


def rename_project(runtime, pid, title, actor=None):
    with runtime.JOBS_LOCK:
        d = runtime._resolve_project(pid, actor=actor)
        if runtime._is_enterprise_mode() and (
            not d or not runtime.list_projects(actor=actor, scope="all", directory=d)
        ):
            raise runtime.APIError(404, "not_found", "作品不存在")
        title = runtime._clean_title(title)
        if not title:
            raise ValueError("标题不能为空")
        if not d:
            raise ValueError("作品不存在")
        runtime._write_project_meta(pid, title=title)
        return runtime._project_record(d)


def delete_project(runtime, pid, actor=None, *, ip=""):
    with runtime.JOBS_LOCK:
        d = runtime._resolve_project(pid, actor=actor)
        if not d or not runtime.list_projects(actor=actor, scope="all", directory=d):
            raise runtime.APIError(404,"not_found","作品不存在")
        for job in runtime.JOBS_STATE.values():
            if job["state"] not in runtime.TERMINAL and pid in (job.get("project"), (job.get("delivery") or {}).get("project")):
                raise runtime.APIError(409,"invalid_state","有任务正在使用这个作品，请先取消。")
        meta = runtime._project_meta(d)
        extra_workspaces = {
            j.get("workspace") for j in runtime.JOBS_STATE.values()
            if j.get("project") == pid and j.get("workspace") and j.get("workspace") != pid
        }
        pointer = meta.get("currentDelivery")
        ref_paths = []
        if isinstance(pointer, dict) and isinstance(pointer.get("pptx"), str):
            ref_paths.append(pointer["pptx"])
        ref_paths.extend(runtime._previous_export_paths(meta))
        for rel in ref_paths:
            try:
                cand = (runtime.ROOT / rel).parent.parent
                if cand.name and cand.name != pid and runtime.delivery.inside(cand, runtime.PROJECTS):
                    extra_workspaces.add(cand.name)
            except (OSError, ValueError):
                continue
        shutil.rmtree(d)
        for ws in extra_workspaces:
            wd = runtime.PROJECTS / ws
            if (wd.is_dir() and runtime.delivery.inside(wd, runtime.PROJECTS)
                    and (wd / ".studio-delivery").exists() and not any(
                        j.get("project") == ws for j in runtime.JOBS_STATE.values() if j.get("project") != pid
                    )):
                shutil.rmtree(wd, ignore_errors=True)
        staging_dir = runtime.JOBS / ".editor-staging" / pid
        if staging_dir.is_dir() and runtime.delivery.inside(staging_dir, runtime.JOBS):
            shutil.rmtree(staging_dir, ignore_errors=True)
        if runtime._is_enterprise_mode():
            runtime._audit(runtime._resolve_actor(actor), "project_delete", target=pid, ip=ip)
        return True
