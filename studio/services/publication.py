"""Validate, promote and recover staged delivery records."""

import errno
import json
import logging
import os
import secrets
import shutil
from pathlib import Path


def move_dir_atomic(source: Path, target: Path) -> None:
    """Atomically promote a staged directory, falling back cleanly across filesystems (EXDEV)."""
    try:
        source.rename(target)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    staging = target.parent / f".{target.name}.{secrets.token_hex(4)}.promoting"
    try:
        shutil.copytree(source, staging, symlinks=False)
        staging.rename(target)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(source, ignore_errors=True)


def _staged_workspace(runtime, job):
    return runtime.JOBS / job["id"] / "run"


def _commit_for(runtime, job, result):
    staged = result.get("staged") is True
    if job.get("agentPhase") in runtime.PLANNING:
        if not result.get("sessionId") or not str(result.get("message") or "").strip():
            raise ValueError("本轮没有收到有效回复或会话标识。")
        reply = {k: result.get(k) for k in ("sessionId","message","approvalReady","resetGoal")}
        if result.get("proposal") is not None:
            reply["proposal"] = result.get("proposal")
            if result.get("proposalSource") is not None:
                reply["proposalSource"] = result["proposalSource"]
        for key in ("research", "researchPlan", "researchGoal", "authoringRequirements"):
            if result.get(key) is not None:
                reply[key] = result[key]
        record = {"type": "reply", "reply": reply}
    elif job["mode"] == "extract":
        base = runtime._staged_workspace(job) / "skills/ppt-master/templates" if staged else runtime.TEMPLATES
        folder, item = runtime.delivery.registered(base, job["templateId"])
        expected = runtime.delivery._public_ref(folder, runtime.ROOT) if staged else os.path.relpath(folder, runtime.PM_ROOT)
        if (result.get("artifacts") or {}).get("templates") != [expected]:
            raise ValueError("模板没有登记到本任务。")
        path = os.path.relpath(runtime.TEMPLATES / folder.relative_to(base), runtime.PM_ROOT)
        record = {"type": "template", "path": path, "entry": item, "templateId": job["templateId"]}
        if staged:
            spec_hash = runtime.delivery.digest(folder / "templates/design_spec.md")
            if spec_hash != result.get("specHash"):
                raise ValueError("待发布模板的规格已变更。")
            record.update(staged=True, specHash=spec_hash)
            if template_hash := result.get("templateHash"):
                if template_hash != runtime.delivery.template_signature(folder):
                    raise ValueError("待发布模板的原型或资产与试装记录不一致。")
                record["templateHash"] = template_hash
    else:
        base = runtime._staged_workspace(job) / "projects" if staged else runtime.PROJECTS
        new_presentation = job["mode"] in {"dialog", "doc"} and (not job.get("delivery") or bool(job.get("draftCopy")))
        native_data = new_presentation and (job.get("options") or {}).get("nativeCharts") is True
        record = runtime.delivery.presentation(runtime.ROOT, job["workspace"],
                                       (result.get("artifacts") or {}).get("pptx"), base,
                                       expected_canvas=runtime._requested_canvas(job), require_page_content=new_presentation,
                                       verify_native_data=native_data)
        target = job.get("targetPages")
        if new_presentation and type(target) is int and target > 0:
            actual = len(record["slides"])
            if actual != target:
                raise ValueError(f"交付包含 {actual} 页，任务要求 {target} 页。")
        if job.get("postprocess"):
            pending = job.get("reviewPendingPages", [])
        elif staged and isinstance(result.get("reviewPendingPages"), list):
            pending = result["reviewPendingPages"]
            if any(type(index) is not int or not 1 <= index <= len(record["slides"]) for index in pending):
                raise ValueError("待复核页码超出当前交付。")
        elif (job.get("options") or {}).get("visualReview") and job["mode"] in {"dialog", "doc", "beautify"}:
            pending = runtime.production.visual_review_pending_pages(base / job["workspace"], [runtime.ROOT / page for page in record["slides"]])
        else:
            pending = []
        if pending:
            record["reviewPendingPages"] = pending
        if staged:
            if record["hashes"] != result.get("hashes"):
                raise ValueError("待发布的 PPTX 或预览与引擎交接记录不一致。")
            target = runtime.PROJECTS / job["workspace"]
            if not runtime.delivery.inside(target, runtime.PROJECTS):
                raise ValueError("发布目录不属于本次任务。")
            origin = base / job["workspace"]
            origin_resolved = origin.resolve()
            def published(path):
                src = runtime.ROOT / path
                try:
                    rel = src.relative_to(origin)
                except ValueError:
                    rel = src.resolve().relative_to(origin_resolved)
                return runtime.delivery._public_ref(target / rel, runtime.ROOT)
            record.update(staged=True, pptx=published(record["pptx"]),
                          slides=[published(path) for path in record["slides"]])
    return {**record, "job": job["id"], "workspace": job["workspace"]}


def _verified_legacy_delivery(runtime, job):
    """Recover a historical job using its recorded project, PPTX, and page roster."""
    if (job["state"] != "done" or job.get("commit") or job.get("mode") == "extract"
            or job.get("agentPhase") not in (None, "produce")):
        return None
    project = job.get("project")
    pptx = (job.get("artifacts") or {}).get("pptx")
    if (not isinstance(project, str) or not runtime._resolve_project(project)
            or job.get("workspace") not in (None, project) or not isinstance(pptx, str) or not pptx):
        return None
    try:
        record = runtime.delivery.presentation(runtime.ROOT, project, pptx, runtime.PROJECTS)
    except (OSError, ValueError):
        return None
    pages = record["slides"]
    previous_pages = job.get("pages")
    if type(previous_pages) is int:
        matches = previous_pages == len(pages)
    elif isinstance(previous_pages, list):
        matches = previous_pages == pages
    else:
        matches = False
    target = job.get("targetPages")
    if not matches or (type(target) is int and target > 0 and len(pages) != target):
        return None
    return {"commit":{**record, "job":job["id"]}, "workspace":project, "deliveryStatus":"verified",
            "pages":pages, "artifacts":{"pptx":pptx}}


def _promote_presentation(runtime, job, record, revalidate):
    workspace = job["workspace"]
    directory = runtime.PROJECTS / workspace
    if not runtime.delivery.inside(directory, runtime.PROJECTS):
        raise ValueError("发布目录不属于本次任务。")
    if directory.exists():
        if not (directory / ".studio-delivery").is_file():
            raise ValueError("发布目录已有其他作品。")
        committed = {key:value for key, value in record.items() if key != "staged"}
        recheck = {"artifacts":{"pptx":record["pptx"]}}
        if "reviewPendingPages" in record:
            recheck["reviewPendingPages"] = record["reviewPendingPages"]
        if runtime._commit_for(job, recheck) != committed:
            raise ValueError("已登记的 PPTX 或预览完整性检查失败。")
    else:
        source = runtime._staged_workspace(job) / "projects" / workspace
        if not source.is_dir() or not runtime.delivery.inside(source, runtime.JOBS):
            raise ValueError("本次任务的交付工作区不存在。")
        if revalidate:
            output = source / "exports" / Path(record["pptx"]).name
            recheck = {"staged":True, "hashes":record["hashes"],
                       "artifacts":{"pptx":runtime.delivery._public_ref(output, runtime.ROOT)}}
            if "reviewPendingPages" in record:
                recheck["reviewPendingPages"] = record["reviewPendingPages"]
            if runtime._commit_for(job, recheck) != record:
                raise ValueError("待发布的 PPTX 或预览完整性检查失败。")
        marker = source / ".studio-delivery"
        if not runtime.delivery.inside(marker, source):
            raise ValueError("作品发布标识路径无效。")
        if job.get("ownerId"):
            meta = source / runtime.PROJECT_META
            if any(path.exists() or path.is_symlink() for path in (meta, meta.with_suffix(".tmp"))):
                raise ValueError("待发布工作区包含服务端保留的项目元数据。")
        marker.touch()
        move_dir_atomic(source, directory)


def _complete(runtime, job, *, revalidate=True):
    record = job["commit"]
    if record.get("job") != job["id"] or record.get("workspace") != job.get("workspace"):
        raise ValueError("交付记录与任务不一致。")
    patch = {"state":"done","progress":1.0,"stage":"完成","deliveryStatus":"verified","error":None}
    if record["type"] == "pptx":
        pid = job["project"]
        directory = runtime._resolve_project(pid)
        previous = runtime._project_record(directory) if directory and job.get("delivery") else None
        if job.get("postprocess"):
            current = previous["pptx"] if previous else None
            if current not in {job["delivery"]["pptx"], record["pptx"]}:
                raise ValueError("作品在处理期间已发布新版本，请在最新版本重新操作。")
        if record.get("staged"):
            runtime._promote_presentation(job, record, revalidate)
        elif revalidate:
            recheck = {"artifacts":{"pptx":record["pptx"]}}
            if "reviewPendingPages" in record:
                recheck["reviewPendingPages"] = record["reviewPendingPages"]
            if runtime._commit_for(job, recheck) != record:
                raise ValueError("已登记的 PPTX 或预览完整性检查失败。")
        directory = runtime._resolve_project(pid)
        if not directory:
            raise ValueError("作品目录不存在。")
        meta = runtime._project_meta(directory)
        raw_pointer = meta.get("currentDelivery")
        pointer = raw_pointer if isinstance(raw_pointer, dict) else {}
        if pointer.get("created", 0) <= job["created"]:
            previous_exports = previous["exports"] if previous and previous["pptx"] != record["pptx"] else ()
            runtime._write_project_meta(pid, job=job, current={
                "job":job["id"],"pptx":record["pptx"],"slides":record["slides"],"created":job["created"],
                "reviewPendingPages":record.get("reviewPendingPages", [])},
                previous_exports=previous_exports)
        patch.update(artifacts={"pptx":record["pptx"]}, pages=record["slides"], previewVersions={})
        if pending := record.get("reviewPendingPages"):
            patch.update(stage="已导出 · 待复核", reviewPendingPages=pending,
                         message="PPTX 已生成，可下载待复核稿。")
    elif record["type"] == "template":
        committed = record
        marker = runtime._template_destination(record["path"]) / ".studio-published"
        if not runtime.delivery.inside(marker, runtime.TEMPLATES):
            raise ValueError("模板发布标识路径无效。")
        if record.get("staged"):
            runtime._promote_template(job, record)
            committed = {key:value for key,value in record.items() if key not in {"staged", "specHash", "templateHash"}}
        if runtime._commit_for(job, {"artifacts":{"templates":[record["path"]]}}) != committed:
            raise ValueError("已登记模板索引检查失败。")
        if owner := job.get("ownerId"):
            # The ACL must exist before we write the marker that exposes this template.
            acl = runtime.store.get_template_acl(job["templateId"]) if marker.is_file() else None
            if not acl or acl["owner_id"] != owner:
                runtime.store.set_template_acl(job["templateId"], owner, "private")
        if template_hash := record.get("templateHash"):
            pending = marker.with_name(f".studio-published.{secrets.token_hex(4)}.tmp")
            if not runtime.delivery.inside(pending, runtime.TEMPLATES):
                raise ValueError("模板发布记录临时路径无效。")
            pending.write_text(json.dumps({"templateHash":template_hash}), encoding="utf-8")
            pending.replace(marker)
        else:
            marker.touch()
        patch.update(artifacts={"templates":[record["path"]]}, stage="模板已入库")
    elif record["type"] == "reply":
        if runtime._commit_for(job, record["reply"]) != record:
            raise ValueError("已登记回复检查失败。")
        patch.update(record["reply"], stage="已回复")
    else:
        raise ValueError("未知交付类型。")
    return patch


def _release_intent(runtime, job, result, record=None):
    if record is None:
        record = runtime._commit_for(job, result)
    patch = {"commit":record, "state":"exporting", "stage":"发布交付",
             "activity":result.get("activity", []),
             "milestones":result.get("milestones", job.get("milestones", {}))}
    for key in ("engineTiming", "workTimings", "fidelityCounts"):
        if key in result:
            patch[key] = result[key]
    if record["type"] == "pptx":
        patch["message"] = result.get("message")
    return patch


def _clear_prepared(runtime, jid):
    try:
        runtime.delivery.clear_prepared(runtime.JOBS, jid)
        runtime.export_checkpoint.clear(runtime.JOBS / jid)
    except (OSError, RuntimeError):
        logging.exception("无法清理任务工作区 %s", jid)
