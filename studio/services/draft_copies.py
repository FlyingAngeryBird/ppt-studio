"""Save a separately verified Studio production from an immutable published source."""

from design_system import blueprint
from engine_core import universal
from services import jobs


def _source(runtime, jid, actor):
    with runtime.JOBS_LOCK:
        source = dict(runtime._get(jid, actor=actor))
        entry = source.get("commit") or {}
        info = source.get("universalAuthoring") or {}
        pptx = (source.get("artifacts") or {}).get("pptx")
        if (source["state"] != "done" or source.get("deliveryStatus") != "verified"
                or not info.get("draftHash") or not blueprint.eligible(source)
                or not pptx or entry.get("pptx") != pptx or entry.get("type") != "pptx"
                or entry.get("job") != jid or source.get("workspace") != entry.get("workspace")):
            raise ValueError("此版本没有可验证的逐页方案，请使用原有修订入口。")
        project = runtime._resolve_project(source.get("project"), actor=actor)
        if not project:
            raise runtime.APIError(404, "not_found", "作品不存在。")
        stamp = {"draftHash": info["draftHash"], "hashes": entry.get("hashes")}
    path = runtime.ROOT / pptx
    workspace = runtime.PROJECTS / entry["workspace"]
    try:
        if (not runtime.delivery.inside(workspace, runtime.PROJECTS)
                or not runtime.delivery.inside(path, workspace)
                or path.resolve().parent != (workspace / "exports").resolve()):
            raise ValueError
        deck = universal.verify_draft_source(runtime.delivery, workspace, path, stamp)
    except (OSError, ValueError):
        raise runtime.APIError(409, "source_changed", "作品已变化或移除，请从完整的交付版本重新开始。") from None
    return source, deck, stamp


def draft_copy(runtime, jid, payload, actor=None):
    operation = payload.get("action")
    if operation not in ("open", "preview", "copy"):
        raise ValueError("请选择打开、预览或另存修订版。")
    source, original, stamp = _source(runtime, jid, actor)
    if operation == "open":
        return {"blueprint": original, "review": source["universalAuthoring"].get("review"),
                "layouts": {key: val[0] for key, val in blueprint.LAYOUTS.items()}}
    confirmed = payload.get("confirmed")
    if not isinstance(confirmed, dict) or set(confirmed) - {"pageTitles", "chartEdits", "textEdits", "linkText", "reviewToken"}:
        raise ValueError("另存版本仅支持核对后的文字和数据修改。")
    if operation == "preview":
        return jobs.preview_edits(runtime, source, original, confirmed, preview_page=payload.get("previewPage"))
    runtime._require_accepting_jobs()
    edited = jobs._confirmed_edits(runtime, source, original, confirmed)
    source_stamp = {**stamp, "source": jid, "receipt": confirmed["reviewToken"]}
    agent = {key: source[key] for key in ("research", "researchBoundary", "confirmedKnowledgeScope",
                                          "confirmedMaterial", "goal") if key in source}
    # Keep the old PPTX solely as input. No project pointer or nextTurn on the original is updated.
    agent.update(agentPhase="produce", agentAction="confirm", approvedBlueprint=edited, universalRevision=True,
                 delivery={"pptx": source["artifacts"]["pptx"]}, draftCopy=source_stamp,
                 titlePrompt=source.get("titlePrompt") or source["prompt"])
    settings = {**runtime.settings_for(source), "profile": "standard",
                "prompt": "按已核对的逐页修改另存一份修订稿，保留原作。"}
    with runtime.JOBS_LOCK:
        latest = runtime._get(jid, actor=actor)
        if latest.get("commit") != source["commit"] or not runtime._resolve_project(source["project"], actor=actor):
            raise runtime.APIError(409, "source_changed", "作品已变化，请重新预览。")
        owner = runtime._resolve_actor(actor).userid if runtime._is_enterprise_mode() else ""
        for job in runtime.JOBS_STATE.values():
            if (job.get("ownerId") == owner and job.get("draftCopy") == source_stamp
                    and job["state"] not in ("cancelled", "failed")):
                return runtime.public_job(job)
        return runtime.create_job(settings, agent=agent, actor=actor)
