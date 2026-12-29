"""Verify and export authored content before the service publishes it."""

import inspect
import json
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

import config
from engine_core import editorial, page_content, universal
from engine_core.fidelity import Fidelity
from services import svg_sanitizer


@dataclass(frozen=True)
class NativeRedo:
    workspace: Path
    source: Path
    page: Path
    previous_digest: str


@dataclass(frozen=True)
class DeliveryInputs:
    checkpoint: dict | None
    required_sources: list
    image_inputs: dict
    template_receipt_hash: str | None
    beautify_baseline: bytes | None
    edit_source_hash: str | None
    native: NativeRedo | None
    fidelity: Fidelity | None = None


def deliver(runtime, layout, inputs, progress, postprocess, *, run_tool, run_headless, finish,
            cancel_event, session_id, provider_failure, final_text, cmd, timeout_minutes):
    job = progress.job
    job_dir = layout.path.parent
    work, skill, temporary = layout.path, layout.skill, layout.temporary
    selected_templates = layout.selected_templates
    find_project = layout.existing_project
    project_name = job.get("workspace")
    redo, export_source = job.get("postprocess"), job.get("exportSource")
    scripts, python = skill / "scripts", config.python_executable(runtime.PM_ROOT)
    checkpoint, required_sources = inputs.checkpoint, inputs.required_sources
    template_receipt_hash, image_inputs = inputs.template_receipt_hash, inputs.image_inputs
    beautify_baseline, edit_source_hash = inputs.beautify_baseline, inputs.edit_source_hash
    native_redo = inputs.native is not None
    if native_redo:
        native_workspace, native_source, native_page, native_before = (
            inputs.native.workspace, inputs.native.source, inputs.native.page, inputs.native.previous_digest
        )
    emit = progress.emit
    review = inputs.fidelity

    def reviewed_screenshot(project, slide):
        if review and review.review:
            return review.screenshot(slide.name)
        if checkpoint:
            path = f".preview/{slide.stem}.png"
            if path not in checkpoint["screenshots"]:
                raise ValueError(f"{slide.name} 尚未通过已保存的视觉巡检。")
        return runtime.production.reviewed_screenshot(project, slide)

    def pending_review(project):
        if review and review.review:
            return review.pending()
        pending = []
        for index, slide in enumerate(runtime.delivery.preview_pages(project / "svg_output"), 1):
            try:
                reviewed_screenshot(project, slide)
            except ValueError:
                pending.append(index)
        return pending

    def verify_handoff(project, *, allow_pending_review=False):
        if not export_source and not universal.enabled(job):
            try:
                editorial.verify(job, project)
            except runtime.production.AuthoringIssue:
                if not allow_pending_review:
                    raise
                logging.warning("Editorial check still reported warnings after repair; proceeding to export")
        if review and not export_source:
            review.validate_notes()
        if (review and review.review and not allow_pending_review
                and not provider_failure and "visual_review_deferred" not in progress.milestones):
            if pending := pending_review(project):
                raise runtime.production.AuthoringIssue(f"第 {', '.join(map(str, pending))} 页须查看当前整页渲染并登记巡检。")

    def _finish_accepts(param_name):
        fn = runtime.production.finish
        side_effect = getattr(fn, "side_effect", None)
        target = side_effect if callable(side_effect) else fn
        try:
            params = inspect.signature(target).parameters
            return param_name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            return False

    def _finish_kwargs(base_args=None):
        kwargs = dict(base_args or {})
        if _finish_accepts("runtime"):
            kwargs["runtime"] = runtime
        return kwargs

    def _public_ref(path):
        return runtime.delivery._public_ref(path, runtime.ROOT)

    def repair_authoring(issue, task, *, stage="正在修正当前成稿"):
        if provider_failure or not isinstance(session_id, str) or not re.fullmatch(
                r"session-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session_id):
            raise issue
        progress.record("repairing")
        progress.stage(stage, "running")
        code, error, message, repaired_session, timed_out = run_headless(task + "\n" + str(issue), session_id)
        if cancel_event.is_set():
            raise InterruptedError()
        if timed_out:
            raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
        if code or error:
            detail = {"code": (error or {}).get("code", "engine_failed"),
                      "message": (error or {}).get("message") or "引擎未能完成本轮成稿修正。"}
            if retry_at := runtime.preflight.account_quota_reset(detail):
                detail.update(code="RATE_LIMIT", retryAt=retry_at)
            finish({"state":"failed", "stage":"修正未完成", "error":detail})
            return None
        if repaired_session != session_id:
            raise ValueError("引擎未能恢复本任务的制作会话。")
        return message or ""

    def save_export_inputs(packaged_inputs):
        project = find_project()
        reviewed = []
        if (job.get("options") or {}).get("visualReview"):
            for slide in sorted((project / "svg_output").glob("*.svg")):
                try:
                    reviewed.append(reviewed_screenshot(project, slide))
                except ValueError:
                    continue  # Keep pending pages pending in the published delivery.
        receipt = runtime.export_checkpoint.save(job_dir, project, packaged_inputs=packaged_inputs,
                                         screenshots=reviewed, sources=required_sources,
                                         original_inventory=beautify_baseline.decode() if beautify_baseline else None)
        emit({"exportCheckpoint": job["id"], "checkpointPages": receipt["pages"]})

    def run_finishing_tool(command, action, *, limit=None, label=None):
        labels = {"checking": "正在校验交付文件", "narration": "正在合成逐页旁白",
                  "exporting": "正在导出可编辑 PPTX"}
        if action == "exporting" and Path(command[1]).name == "svg_to_pptx.py" and (export_source or runtime.production.handles(job)) and not redo:
            save_export_inputs(True)
        progress.record(action)
        progress.stage(label or labels[action], "exporting", 0.97)
        run_tool(command, limit=limit)

    try:
        if job["mode"] == "extract":
            base = skill / "templates"

            def _verify_extract():
                folder, kind = runtime.delivery.template_folder(base, job["templateId"])
                template_hash = runtime.delivery.template_signature(folder)
                run_finishing_tool([str(python), str(scripts / "register_template.py"), job["templateId"],
                                    "--kind", kind], "checking", label="正在登记本次提取的模板")
                registered, _ = runtime.delivery.registered(base, job["templateId"])
                if registered != folder:
                    raise ValueError("模板注册位置与本次工作区不一致。")
                with tempfile.TemporaryDirectory(prefix=".test-template-", dir=temporary) as scratch:
                    install = Path(scratch)
                    run_finishing_tool([str(python), str(scripts / "apply_template.py"), str(install), "--root", str(folder)],
                                       "checking", label="正在试装模板并核对可复用资产")
                    runtime.delivery.verify_template_use(install, [folder])
                if runtime.delivery.template_signature(folder) != template_hash:
                    raise ValueError("模板文件在试装过程中发生了变更。")
                return folder, template_hash

            try:
                folder, template_hash = _verify_extract()
            except ValueError as issue:
                prompt = (
                    f"继续本会话修复模板 {job['templateId']} 的结构与可复用资产问题，确保 register_template 与 apply_template 试装通过：\n"
                )
                repaired = repair_authoring(issue, prompt, stage="正在修正提取的模板资产")
                if repaired is None:
                    return
                folder, template_hash = _verify_extract()
            if cancel_event.is_set():
                return
            finish({"state":"done", "stage":"模板待发布", "staged":True,
                "specHash":runtime.delivery.digest(folder / "templates/design_spec.md"), "templateHash":template_hash, "artifacts":{
                "templates":[_public_ref(folder)]}})
            return
        proj = find_project()
        if proj and required_sources:
            runtime.materials.verify_archive(proj, required_sources)
        if native_redo:
            preview = proj / "svg_output" / redo["slide"]
            if not runtime.delivery.inside(native_page, native_workspace) or not runtime.delivery.inside(preview, proj) or not native_page.is_file():
                raise ValueError("没有生成有效的单页修订。")
            if runtime.delivery.digest(native_page) == native_before:
                raise ValueError("模型没有改动本页，请补充修改意见后重试。")
            published = runtime.ROOT / job["delivery"]["pptx"]
            prior = published.parent.parent / "svg_output" / redo["slide"]
            revised = postprocess.replacement(prior, native_page)
            if (job.get("options") or {}).get("visualReview"):
                rendered = native_workspace / "svg_output" / native_page.name
                if not rendered.is_file() or runtime.delivery.digest(native_page) != runtime.delivery.digest(rendered):
                    raise ValueError("单页重做的最终页面尚未通过视觉巡检。")
                reviewed_screenshot(native_workspace, rendered)
            # Bring only the selected page into a fresh import of the published file.
            shutil.rmtree(proj)
            postprocess.copy_project(runtime.ROOT, job, proj)
            export_workspace = work / "native-export"
            exported = postprocess.prepare_native_page(native_source, export_workspace, redo["page"],
                python, scripts, run_finishing_tool)
            exported.write_bytes(revised)
            output = postprocess.export_native_page(native_source, proj, export_workspace, preview, redo["page"],
                python, scripts, run_finishing_tool)
        elif redo:
            original = runtime.ROOT / job["delivery"]["pptx"]
            slide = redo["slide"]
            source = original.parent.parent / "svg_output" / slide
            candidate = proj / "svg_output" / slide
            if not runtime.delivery.inside(candidate, proj) or not candidate.is_file():
                raise ValueError("没有生成有效的单页修订。")
            revised = postprocess.replacement(source, candidate)
            if runtime.delivery.digest(source) == runtime.delivery.digest(candidate):
                raise ValueError("模型没有改动本页，请补充修改意见后重试。")
            for folder in ("images", "icons"):
                if postprocess.assets(proj / folder) != postprocess.assets(source.parent.parent / folder):
                    raise ValueError("单页重做变更了共享资源，请改用现有资源。")
            if (job.get("options") or {}).get("visualReview"):
                reviewed_screenshot(proj, candidate)
            # Rehydrate the published version, carrying across only the selected page.
            shutil.rmtree(proj)
            postprocess.copy_project(runtime.ROOT, job, proj)
            (proj / "svg_output" / slide).write_bytes(revised)
            output = postprocess.reexport(job, proj, python, scripts, run_finishing_tool)
        elif export_source or runtime.production.handles(job):
            try:
                if runtime.production.has_checked_draft(job, proj, allow_automatic_pages=True):
                    save_export_inputs(bool(checkpoint and checkpoint["packagedInputs"]))
                verify_handoff(proj)
                if runtime.production.handoff_ready(job, proj):
                    save_export_inputs(bool(checkpoint and checkpoint["packagedInputs"]))
                resume_args = {"packaged_inputs": True} if checkpoint and checkpoint["packagedInputs"] else {}
                can_repair_native = (not export_source and not universal.enabled(job)
                                     and not provider_failure and isinstance(session_id, str) and bool(session_id))
                if can_repair_native and _finish_accepts("allow_native_repair"):
                    resume_args["allow_native_repair"] = True
                output = runtime.production.finish(job, proj, scripts, python, run_finishing_tool, **_finish_kwargs(resume_args))
            except runtime.production.AuthoringIssue as issue:
                if universal.enabled(job):
                    raise issue
                if provider_failure:
                    finish({"state":"failed", "stage":"成稿校验未通过", "error":provider_failure})
                    return
                prompt = (
                    f"继续本会话的现有工作区 projects/{project_name}/。Studio 的交付检查发现须修正的内容。"
                    "保留已通过的页面与事实来源，只在必要页面、讲稿和巡检上修正。"
                    "修改后完成静态检查、重渲染复检并登记，更新讲稿后用当前页面摘要同步。"
                    f"完成后运行 `touch {runtime.AUTHORING_HANDOFF.as_posix()}` 并结束。"
                )
                repair_text = repair_authoring(issue, prompt)
                if repair_text is None:
                    return
                verify_handoff(proj, allow_pending_review=True)
                output = runtime.production.finish(job, proj, scripts, python, run_finishing_tool, **_finish_kwargs())
                final_text = repair_text or final_text
            progress.milestone("exported")
        elif job["mode"] == "image":
            if not proj:
                raise ValueError("图片重建未生成可校验的项目。")

            def finish_image(attempt=0):
                svg_sanitizer.sanitize_project(proj, aggressive=False)
                run_finishing_tool([str(python), str(scripts / "svg_quality_checker.py"), str(proj),
                                    "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"],
                                   "checking", label="正在检查重建页面")
                if (attempt == 0 and not provider_failure
                        and "visual_review_deferred" not in progress.milestones):
                    if pending := pending_review(proj):
                        raise ValueError(f"第 {', '.join(map(str, pending))} 页缺少当前整页对比或复核登记。")
                exports_dir = proj / "exports"
                if not runtime.delivery.inside(exports_dir, proj):
                    raise ValueError("图片重建的导出目录无效。")
                if exports_dir.exists():
                    backup = temporary / f"image-authoring-exports-{attempt}"
                    if backup.exists():
                        shutil.rmtree(backup)
                    exports_dir.rename(backup)
                exports_dir.mkdir()
                out = exports_dir / f"{proj.name}.pptx"
                try:
                    run_finishing_tool([str(python), str(scripts / "svg_to_pptx.py"), str(proj), "--quick-generate",
                                        "--no-notes", "--no-animations", "-o", str(out)], "exporting")
                except runtime.production.ToolFailure:
                    changed, _ = svg_sanitizer.sanitize_project(proj, aggressive=True)
                    if not changed:
                        raise
                    if out.exists():
                        out.unlink(missing_ok=True)
                    run_finishing_tool([str(python), str(scripts / "svg_to_pptx.py"), str(proj), "--quick-generate",
                                        "--no-notes", "--no-animations", "-o", str(out)], "exporting")
                checked = runtime.delivery.presentation(runtime.ROOT, project_name, _public_ref(out), proj.parent)
                progress.stage("正在核对原图、页序和可编辑文字", "exporting", 0.99)
                runtime.reconstruction.verify(proj, out, len(checked["slides"]), image_inputs)
                return out, checked

            try:
                output, verified = finish_image(0)
            except ValueError as issue:
                if provider_failure or not isinstance(session_id, str) or not re.fullmatch(
                        r"session-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session_id):
                    raise
                progress.record("repairing")
                progress.stage("正在修正图片重建验收项", "running")
                prompt = (
                    f"继续本会话的现有工作区 projects/{project_name}/。Studio 的图片重建验收发现须修正的问题。"
                    "保留已通过的页面与底图，只针对下面的具体诊断修正对应 SVG 或 analysis/ocr/*.json（若是 OCR 误识别的图形噪声则设 skip: true）。"
                    "修正后执行最终静态检查，用 studio_render_review 重渲染改动页，逐页用 read_image 查看整页对照后"
                    "批量调用 studio_register_review 登记。最后运行 "
                    f"`touch {runtime.AUTHORING_HANDOFF.as_posix()}`，由 Studio 重新导出并验收。\n"
                    + str(issue)
                )
                repair_code, repair_error, repair_text, repaired_session, repair_timeout = run_headless(prompt, session_id)
                if cancel_event.is_set():
                    raise InterruptedError()
                if repair_timeout:
                    raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                if repair_code or repair_error:
                    message = (repair_error or {}).get("message") or "引擎未能完成本轮图片重建修正。"
                    data = {"code": (repair_error or {}).get("code", "engine_failed"), "message": message[:400]}
                    if retry_at := runtime.preflight.account_quota_reset({"code":data["code"], "message":message}):
                        data.update(code="RATE_LIMIT", retryAt=retry_at)
                    finish({"state":"failed", "stage":"修正未完成", "error":data})
                    return
                if repaired_session != session_id:
                    raise ValueError("引擎未能恢复本任务的制作会话。")
                output, verified = finish_image(1)
                final_text = repair_text or final_text
            progress.milestone("exported")
        else:
            try:
                verify_handoff(proj)
            except runtime.production.AuthoringIssue as issue:
                if provider_failure:
                    finish({"state":"failed", "stage":"成稿校验未通过", "error":provider_failure})
                    return
                prompt = (
                    f"继续本会话的工作区 projects/{project_name}/，沿用用户已授权的制稿或改稿范围。"
                    "按下面诊断同步已有讲稿或补齐真实渲染巡检。有效修改必须重新渲染并用 read_image 查看，"
                    "批量登记后继续当前路线规定的静态检查和 PPTX 导出。"
                )
                repair_text = repair_authoring(issue, prompt)
                if repair_text is None:
                    return
                final_text = repair_text or final_text
                verify_handoff(proj, allow_pending_review=True)
            output = runtime.delivery.primary_presentation(proj)
        if job["mode"] in {"edit", "beautify"}:
            def _verify_original(current_output):
                with tempfile.TemporaryDirectory(prefix=".verify-original-", dir=temporary) as scratch:
                    receipt = Path(scratch) / "result.json"
                    reference = edit_source_hash
                    if job["mode"] == "beautify":
                        source_inventory = Path(scratch) / "source.json"
                        source_inventory.write_bytes(beautify_baseline)
                        reference = str(source_inventory)
                    command = [str(python), str(runtime.HERE / "original_deck.py"), job["mode"], str(scripts),
                               str(current_output), str(proj), reference, str(receipt)]
                    if (job.get("options") or {}).get("nativeCharts") is True:
                        command.append("native")
                    try:
                        run_finishing_tool(command, "checking", label="正在核对原稿保留范围与交付内容")
                    except ValueError as exc:
                        if receipt.is_file():
                            message = json.loads(receipt.read_text(encoding="utf-8"))["message"]
                            raise ValueError(message) from exc
                        raise

            try:
                _verify_original(output)
            except ValueError as issue:
                prompt = (
                    f"继续本会话的工作区 projects/{project_name}/。原稿核对发现以下偏差，请严格保留原稿要求范围并修正后重新导出：\n"
                )
                repair_text = repair_authoring(issue, prompt, stage="正在修正原稿核对差异")
                if repair_text is None:
                    return
                final_text = repair_text or final_text
                if export_source or runtime.production.handles(job):
                    output = runtime.production.finish(job, proj, scripts, python, run_finishing_tool, **_finish_kwargs())
                else:
                    output = runtime.delivery.primary_presentation(proj)
                _verify_original(output)
        if job["mode"] == "edit":
            preview = work / "final-preview"
            flat_dir = proj / "authoring-svg-flat"
            slide_estimate = len(list(flat_dir.glob("*.svg"))) if flat_dir.is_dir() else 10
            preview_limit = max(120, slide_estimate * 15)
            try:
                run_finishing_tool([str(config.python_executable(runtime.PM_ROOT)),
                                    str(skill / "scripts/pptx_to_svg.py"), str(output),
                                    "-o", str(preview), "--embed-images", "--inheritance-mode", "flat", "--keep-hidden"],
                                   "checking", limit=preview_limit, label="正在根据成品重建逐页预览")
                previous_preview = proj / "svg_output"
                if previous_preview.exists():
                    previous_preview.rename(preview / "authoring-svg")
                (preview / "svg").rename(previous_preview)
                # Publish notes keyed to the final preview, including imported notes
                # from slides that the round-trip editor left untouched.
                previous_notes = proj / "notes"
                if previous_notes.exists() or previous_notes.is_symlink():
                    previous_notes.rename(preview / "authoring-notes")
                final_notes = preview / "notes"
                if final_notes.is_dir():
                    final_notes.rename(previous_notes)
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                logging.warning("edit post-export preview rebuild failed; falling back to authoring-svg-flat: %s", exc)
                if not runtime.delivery.preview_pages(proj / "svg_output") and flat_dir.is_dir():
                    target_svg = proj / "svg_output"
                    target_svg.mkdir(exist_ok=True)
                    for svg in sorted(flat_dir.glob("*.svg")):
                        shutil.copy2(svg, target_svg / svg.name)
        if job["mode"] != "image":
            verified = runtime.delivery.presentation(runtime.ROOT, project_name, _public_ref(output), proj.parent)
        if job["mode"] in {"dialog", "doc", "beautify"}:
            configured_options = job.get("options") or {}
            runtime.delivery.verify_requested_media(output, speaker_notes=configured_options.get("speakerNotes") is True,
                                            narration=bool(configured_options.get("narrationAudio") or job.get("retainsNarration")))
        if selected_templates and not job.get("delivery"):
            runtime.delivery.verify_template_use(
                proj, selected_templates, receipt_hash=template_receipt_hash,
                allow_relocated=bool(checkpoint or export_source or job.get("resumedPages")),
            )
        if required_sources and "repair_started" in progress.milestones:
            runtime.materials.verify_archive(proj, required_sources)
        try:
            page_content.refresh(proj)
        except Exception as exc:
            logging.warning("Non-fatal page_content.refresh error: %s", exc)
        review_state = {}
        if review and review.review and not redo:
            review_state["reviewPendingPages"] = pending_review(proj)
            review_state["fidelityCounts"] = review.metrics()
        elif review:
            review_state["fidelityCounts"] = review.metrics()
        elif checkpoint and (job.get("options") or {}).get("visualReview"):
            review_state["reviewPendingPages"] = pending_review(proj)
        if cancel_event.is_set():
            return
        finish({"state":"done","stage":"交付待发布","staged":True,"message":final_text[:500], **review_state,
                "hashes":verified["hashes"],
                **({"providerResetAt":provider_failure["retryAt"]} if provider_failure and "retryAt" in provider_failure else {}),
                "artifacts":{"pptx":_public_ref(output)}})
    except subprocess.TimeoutExpired as exc:
        minutes = exc.timeout / 60
        tool_name = Path(exc.cmd[1]).name if isinstance(exc.cmd, (list, tuple)) and len(exc.cmd) > 1 else "交付工具"
        message = (f"任务超过 {timeout_minutes:g} 分钟，已终止。" if minutes == timeout_minutes
                   else f"{tool_name} 超过 {exc.timeout:g} 秒，已终止。")
        finish({"state":"failed", "stage":"超时",
                "error":{"code":"timeout", "message":message}})
    except InterruptedError:
        finish({"state":"cancelled", "stage":"已取消"})
    except (ValueError, OSError, subprocess.SubprocessError, shutil.Error, TypeError, ET.ParseError) as exc:
        finish({"state":"failed","stage":"交付校验失败",
                "error":{"code":"no_artifact","message":str(exc)}})
