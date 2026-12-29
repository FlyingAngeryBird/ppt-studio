"""Harness tool execution and task orchestration."""

import config
from design_system import blueprint
from engine_core import events, fidelity, finalize, isolation, prompts, repairs, universal, workspace
from contextlib import nullcontext
from engine_core import page_workers
from sources import authoring_requirements, authoring_trial, expert_styles, research_plan, topic_research

import json
import logging
import os
import random
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path


TRANSIENT_ERROR_CODES = frozenset({"STREAM_CLOSED", "EMPTY_RESPONSE", "SERVER", "TIMEOUT", "TRANSPORT", "RATE_LIMIT"})
TRANSIENT_RETRY_DELAYS = (2.0, 6.0)
_BILLING_OR_AUTH_HINT = re.compile(
    r"AccountOverdueError|AccountQuotaExceeded|Insufficient\s*Balance|MISSING_CREDENTIAL|invalid_api_key|authentication|套餐用量已达上限|余额不足|欠费",
    re.IGNORECASE,
)
_SESSION_CLOSE_HINT = re.compile(r"flush on a closed handle|session handle|SessionHandleClosed", re.IGNORECASE)
_OFFLINE_TOOLS = frozenset({
    "project_manager.py", "svg_quality_checker.py", "svg_to_pptx.py", "pptx_to_svg.py",
    "total_md_split.py", "finalize_svg.py", "beautify_inventory.py", "pptx_intake.py",
    "apply_template.py", "register_template.py", "original_deck.py", "narration_sync.py",
    "image_ocr.py",
})


def _is_transient_failure(runtime, error):
    if not isinstance(error, dict):
        return False
    code = str(error.get("code") or "")
    msg = str(error.get("message") or "")
    if code in {"MISSING_CREDENTIAL", "AUTH", "QUOTA"} or _BILLING_OR_AUTH_HINT.search(msg):
        return False
    if error.get("retryAt") is not None:
        return False
    if runtime.preflight.account_quota_reset({"code": code, "message": msg}):
        return False
    if code in TRANSIENT_ERROR_CODES:
        return True
    if _SESSION_CLOSE_HINT.search(msg):
        return True
    return False


def _drain_output(stream, target):
    """Log from the host so confined programs inherit pipes for standard I/O."""
    def copy():
        try:
            with stream:
                shutil.copyfileobj(stream, target)
            target.flush()
        except (OSError, ValueError):
            pass

    reader = threading.Thread(target=copy, daemon=True)
    reader.start()
    return reader


def _write_stdin_async(pipe, text):
    def writer():
        try:
            with pipe:
                pipe.write(text)
        except (OSError, ValueError):
            pass

    thread = threading.Thread(target=writer, daemon=True)
    thread.start()
    return thread


def _terminate_gracefully(proc, grace=2.5):
    try:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.terminate()
                except OSError:
                    pass
            try:
                proc.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass
    finally:
        isolation.terminate(proc)


def _run_job_tool(runtime, jid, cancel_event, command, work, env, log_path, *, timeout):
    if cancel_event.is_set():
        raise InterruptedError()
    python = config.python_executable(runtime.PM_ROOT)
    env = isolation.child_environment(work, env, python=python)
    script_name = Path(command[1]).name if len(command) > 1 else ""
    needs_network = script_name not in _OFFLINE_TOOLS
    with log_path.open("a", encoding="utf-8") as tool_log:
        tool = isolation.spawn(command, work, env, python=python, extract=True, network=needs_network,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, encoding="utf-8", errors="replace")
        reader = None
        try:
            reader = _drain_output(tool.stdout, tool_log)
            runtime.RUNNING[jid] = (tool, cancel_event)
            if cancel_event.is_set():
                runtime.cancel(jid)
            code = tool.wait(timeout=timeout)
        finally:
            isolation.terminate(tool)
            if reader is not None:
                reader.join(timeout=5)
            runtime.RUNNING.pop(jid, None)
    if cancel_event.is_set():
        raise InterruptedError()
    return code


def run(runtime, job, emit, cancel_event):
    """执行一个任务。emit(dict) 会把状态推给上层。"""
    redo = job.get("postprocess")
    if redo:
        try:
            import postprocess
        except ModuleNotFoundError as exc:
            if exc.name != "postprocess":
                raise
            emit({"state":"failed", "stage":"后处理不可用",
                  "error":{"code":"engine_unavailable", "message":"后处理组件未安装。"}})
            return
        if redo["action"] != "redo":
            return postprocess.run_local(job, emit, cancel_event, runtime.ROOT, runtime.JOBS_DIR, runtime.PM_ROOT, runtime._run_job_tool)
    started = time.time()
    started_monotonic = time.monotonic()
    export_source = job.get("exportSource")
    checkpoint = None
    phase = job.get("agentPhase")
    planning = phase in {"goal", "design", "revise"}
    if topic_research.local_only(job):
        job = dict(job, urls=[])
    if topic_research.closed(job) and "web" in (job.get("options", {}).get("imageUsage") or []):
        options = dict(job["options"], imageUsage=[kind for kind in job["options"]["imageUsage"] if kind != "web"] or ["none"])
        job = dict(job, options=options)
    parameterized = universal.enabled(job)
    if parameterized:
        job = dict(job, options=universal.options_for(job))
    approved_deck = job.get("approvedBlueprint") if parameterized and not export_source else None
    skip_authoring = bool(approved_deck)
    revising = phase == "produce" and bool(job.get("delivery"))
    plan_budget = "12" if phase in {"design", "revise"} and topic_research.stage(job) == "research" else "5"
    try:
        timeout_minutes = float(os.getenv("PPT_STUDIO_PLAN_TIMEOUT_MIN", plan_budget) if planning
                                else os.getenv("PPT_STUDIO_JOB_TIMEOUT_MIN", "45"))
    except ValueError:
        timeout_minutes = float(plan_budget) if planning else 45.0
    deadline = started_monotonic + timeout_minutes * 60
    project_name = job.get("workspace")
    job_id = job.get("id")
    run_path = runtime.JOBS_DIR / job_id / "run" if (isinstance(job_id, str) and job_id not in {"", ".", ".."}
                                                      and Path(job_id).name == job_id) else None
    owns_run = run_path is not None and not run_path.exists() and not run_path.is_symlink()
    try:
        layout = workspace.prepare_workspace(runtime, job, phase=phase, redo=redo,
                                             export_source=export_source, postprocess=postprocess if redo else None)
    except (OSError, ValueError, shutil.Error) as exc:
        if owns_run and runtime.delivery.inside(run_path, runtime.JOBS_DIR):
            shutil.rmtree(run_path, ignore_errors=True)
        emit({"state":"failed", "stage":"任务工作区准备失败",
              "error":{"code":"no_artifact", "message":str(exc)}})
        return
    job, work, skill = layout.job, layout.path, layout.skill
    temporary = layout.temporary
    project_path, selected_templates = layout.project, layout.selected_templates
    template_receipt_hash = None
    required_sources = []
    image_inputs = {}
    beautify_baseline = None
    edit_source_hash = None

    find_project = layout.existing_project

    job_dir = runtime.JOBS_DIR / job["id"]
    job_dir.mkdir(parents=True, exist_ok=True)
    log_path = job_dir / "engine.log"

    progress = events.RunProgress(runtime, job, emit, started, started_monotonic)
    prepared = False
    draft_fingerprint = None
    planned = topic_research.version(job)
    researching = research_plan.active(job)
    research_mode = topic_research.stage(job)
    allow_web = bool(research_mode) and (not planned or researching)
    research_attempts = {"searching": 0, "fetching": 0}
    research_inputs = []
    research_archived = False
    imports = []

    def sync_research_sources():
        nonlocal job, research_archived
        if research_mode != "research" or not topic_research.inherited(job):
            return
        paths = topic_research.materialize(job, temporary / "research", work)
        research_inputs[:] = paths
        project = find_project() if not planning else None
        if project and paths:
            paths = topic_research.materialize(job, project / "sources", work)
            names = {path.name for path in paths}
            required_sources[:] = [(name, digest) for name, digest in required_sources if name not in names]
            required_sources.extend((path.name, digest) for path, digest in paths.items())
            research_archived = True
        job = dict(job, preparedResearch=[str(path.relative_to(work)) for path in paths])

    def refresh_draft_fingerprint():
        nonlocal draft_fingerprint
        try:
            draft_fingerprint = runtime.drafts.fingerprint(job, work, [*imports, *research_inputs], selected_templates)
        except (OSError, ValueError):
            draft_fingerprint = None

    def finish(patch):
        nonlocal prepared
        terminal = {"done": "completed", "failed": "failed", "cancelled": "cancelled"}
        if patch["state"] == "failed" and draft_fingerprint and not cancel_event.is_set():
            try:
                if kept := runtime.drafts.save(find_project(), job_dir, draft_fingerprint):
                    patch["checkpointPages"] = kept
            except (OSError, ValueError, shutil.Error):
                pass
        progress.record(terminal[patch["state"]])
        patch["activity"] = progress.activity_snapshot()
        progress.attach_timing(patch, finished=True)
        patch.setdefault("progress", 1.0)
        if patch["state"] == "done":
            if planning and (research := topic_research.inherited(job)):
                patch["research"] = research
            runtime.delivery.prepared_result(runtime.JOBS_DIR, job["id"], patch)
            prepared = True
        emit(patch)

    def clean_work():
        if draft_fingerprint and getattr(cancel_event, "for_restart", False):
            try:
                runtime.drafts.save(find_project(), job_dir, draft_fingerprint)
            except (OSError, ValueError, shutil.Error):
                pass
        shutil.rmtree(work, ignore_errors=True)
        try:
            for stale_render in job_dir.glob(".review-render-*"):
                if stale_render.is_dir() and not stale_render.is_symlink():
                    shutil.rmtree(stale_render, ignore_errors=True)
        except OSError:
            pass

    progress.record("starting")
    progress.record("workspace_ready")
    if redo:
        initial_versions = runtime._slide_snapshot(find_project())
        if initial_versions:
            progress.seen = initial_versions
            page_num = (redo.get("page") or 0) + 1
            progress.stage(f"已载入原稿，准备重做第 {page_num} 页", "running", 0.12, {
                "pages": list(initial_versions), "previewVersions": initial_versions,
                "targetPages": max(len(initial_versions), int(job.get("targetPages") or 0)),
            })
    progress.stage("启动引擎", "preparing", 0.02)

    needs_engine = not export_source and (not skip_authoring or job["options"].get("visualReview") is True)
    if needs_engine and not runtime.available():
        finish({"state": "failed", "stage": "引擎不可用", "progress": 1.0,
              "error": {"code": "engine_unavailable", "message": f"未找到引擎：{runtime.DSH}"}})
        return

    cmd = [str(runtime.DSH), "headless"]
    model = job.get("model") or runtime.DEFAULT_MODEL
    if model not in runtime.MODEL_SELECTIONS:
        model = runtime.DEFAULT_MODEL
    model_cfg = dict(runtime.MODEL_SELECTIONS[model])
    # Studio already derives task and conversation titles from the first user message.
    overlays = [{"id":"session-title-llm", "disabled":True}]
    # Cordis replaces complete config objects. Defer these two plugins so
    # the task policy can apply its root constraints to the composed settings.
    discovery_policy = runtime.ENGINE_POLICIES_DIR / "studio-workspace-discovery.mjs"
    overlays.extend([
        {"id": "agent-instructions", "disabled": True},
        {"id": "skill-filesystem", "disabled": True},
        {"insert": [{"id": "studio-workspace-discovery", "name": str(discovery_policy),
                     "config": {"semanticOnly": parameterized or universal.semantic_planning(job)}}]},
    ])
    # Harness descendants already inherit the outer task policy. Keep the
    # in-process permission preset and avoid trying to nest a second sandbox.
    inherited_policy = runtime.ENGINE_POLICIES_DIR / "studio-task-sandbox.mjs"
    overlays.append({"id":"sandbox", "disabled":True})
    overlays.append({"insert":[{"id":"studio-task-sandbox", "name":str(inherited_policy)}]})
    attachments = runtime.ENGINE_POLICIES_DIR / "studio-task-attachments.mjs"
    overlays.append({"id": "attachment-local", "disabled": True})
    # Keep evidence and visual checks in the job's own request and timeout budget.
    overlays.extend({"id":plugin, "disabled":True} for plugin in
                    ("tool-subagent", "tool-subagent-fork", "tool-subagent-control", "tool-agent-team"))
    if researching and allow_web:
        overlays.append({"id": "web-deepseek-api", "config": {"sendOriginalQuestion": False}})
    if research_mode or topic_research.closed(job) or planning or planned:
        overlays.append({"id": "tool-web", "config": {"search": allow_web,
                         "fetch": allow_web and research_mode == "research", "searchMaxQueries": 1 if planned or research_mode == "identify" else 2,
                         "searchMaxResults": 4 if research_mode == "identify" else 10}})
    research_plugin = None
    if researching or (research_mode and not planned):
        research_plugin = {"id": "studio-topic-research", "name": str(runtime.ENGINE_POLICIES_DIR / "studio-topic-research.mjs"),
                           "config": topic_research.policy_config(job)}
        if researching:
            research_plugin["config"]["planning"] = True
        overlays.append({"insert": [research_plugin]})
    if runtime.production.handles(job) or redo or job.get("mode") == "image":
        handoff_policy = runtime.ENGINE_POLICIES_DIR / "studio-production-handoff.mjs"
        overlays.append({"insert":[{"id":"studio-production-handoff", "name":str(handoff_policy)}]})
    if not planning and project_path is not None and (runtime.production.handles(job) or redo or job.get("mode") == "image"):
        budget_policy = runtime.ENGINE_POLICIES_DIR / "studio-review-budget.mjs"
        overlays.append({"insert":[{"id":"studio-review-budget", "name":str(budget_policy)}]})
    fidelity_tools = fidelity.enabled(job, planning=planning)
    if fidelity_tools:
        policy = runtime.ENGINE_POLICIES_DIR / "studio-fidelity.mjs"
        overlays.append({"insert": [{"id": "studio-fidelity", "name": str(policy)}]})
    image_tools = []
    image_usage = (job.get("options") or {}).get("imageUsage")
    allow_redo_images = bool(redo and (image_usage is None or "none" not in image_usage))
    if not planning and not parameterized and not export_source and not skip_authoring:
        if job["mode"] == "image" or image_usage is None or "ai" in image_usage or allow_redo_images:
            image_tools.append("studio_image_gen")
        if (job["mode"] != "image" and not topic_research.closed(job)
                and (image_usage is None or "web" in image_usage or allow_redo_images)):
            image_tools.append("studio_image_search")
    if image_tools:
        policy = runtime.ENGINE_POLICIES_DIR / "studio-image-provider.mjs"
        overlays.append({"insert": [{"id": "studio-image-provider", "name": str(policy)}]})
    if model_cfg["provider"] == "ark-agent-plan":
        quota_policy = runtime.ENGINE_POLICIES_DIR / "studio-ark-quota.mjs"
        overlays.append({"insert":[{"id":"studio-ark-quota", "name":str(quota_policy)}]})
    # Always override provider defaults, including Kimi and persisted retry options.
    overlays.append({"id": "agent-default-model", "config": model_cfg})
    runtime_patch = work / ".studio-runtime.json"
    cmd.extend(["--patch", str(runtime_patch)])
    cmd += ["--json",
           "--permission-mode", "read-only" if planning else "workspace-write",
           "--approval-policy", "never"]
    python = config.python_executable(runtime.PM_ROOT)
    env = {key: value for key, value in config.load_environment().items() if key in runtime.TASK_ENV}
    try:
        launch_resources = []
        if not export_source:
            launcher = isolation.stage_runtime_policies(runtime, work, overlays, supporting=(attachments,))
            cmd[0] = str(launcher)
            launch_resources = isolation.harness_configuration(runtime, work, env)
            if not launcher.is_relative_to(work):
                launch_resources.append(launcher)
            runtime_patch.write_text(json.dumps(overlays), encoding="utf-8")
        env = isolation.child_environment(work, env, python=python)
    except (OSError, ValueError) as exc:
        finish({"state":"failed", "stage":"任务隔离环境准备失败",
                "error":{"code":"engine_unavailable", "message":str(exc)}})
        shutil.rmtree(work, ignore_errors=True)
        return
    env["PPT_MASTER_DISABLE_LOCAL_UI"] = "1"
    if fidelity_tools:
        env.update(fidelity.environment(job, temporary))
    if image_tools:
        env.update(STUDIO_IMAGE_PYTHON=str(python), STUDIO_IMAGE_TOOLS=",".join(image_tools))
    env["STUDIO_REVIEW_WORKDIR"] = str(work)
    if project_path is not None:
        env["STUDIO_REVIEW_PROJECT"] = str(project_path)
    if job.get("targetPages"):
        env["STUDIO_REVIEW_PAGES"] = str(job["targetPages"])
    staged_verifier = work / ".studio-verifier" / "original_deck.py"

    def run_tool(command, *, limit=None):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, timeout_minutes * 60)
        name = Path(command[1]).name
        if Path(command[1]) == runtime.HERE / "original_deck.py":
            command = [command[0], str(staged_verifier), *command[2:]]
        step_limited = limit is not None and limit < remaining
        log_offset = log_path.stat().st_size if log_path.is_file() else 0
        try:
            code = runtime._run_job_tool(job["id"], cancel_event, command, work, env, log_path,
                                 timeout=limit if step_limited else remaining)
        except subprocess.TimeoutExpired:
            if step_limited:
                raise
            raise subprocess.TimeoutExpired(command, timeout_minutes * 60) from None
        if code:
            output = ""
            try:
                if log_path.is_file():
                    with log_path.open("rb") as fh:
                        end = fh.seek(0, os.SEEK_END)
                        start = max(min(log_offset, end), end - 65536)
                        fh.seek(start)
                        output = fh.read(end - start).decode("utf-8", errors="replace")
            except OSError:
                pass
            raise runtime.production.ToolFailure(f"{name} 未能完成，请查看任务日志。", tool=name, code=code, output=output)

    preparation = "上传资料"
    scripts = skill / "scripts"
    native_redo = bool(redo and redo.get("native"))
    if native_redo:
        native_workspace = work / postprocess.NATIVE_EDIT_WORKSPACE
        env["STUDIO_REVIEW_PROJECT"] = str(native_workspace)
    try:
        if job["mode"] in {"edit", "beautify"}:
            for relative in ("original_deck.py", "services/__init__.py", "services/original_deck.py",
                             "services/delivery.py"):
                target = staged_verifier.parent / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(runtime.HERE / relative, target)
        if native_redo:
            preparation = "原稿页面"
            progress.stage("正在打开原生页面", "preparing", 0.03)
            original = runtime.ROOT / job["delivery"]["pptx"]
            native_source = work / ".studio-inputs" / original.name
            native_source.parent.mkdir(exist_ok=True)
            shutil.copyfile(original, native_source)
            native_page = postprocess.prepare_native_page(native_source, native_workspace, redo["page"],
                python, scripts, lambda command, _action: run_tool(command))
            native_before = runtime.delivery.digest(native_page)
            if (job.get("options") or {}).get("visualReview") is True:
                (native_workspace / "svg_output").mkdir()
        local_sources = job["sources"] if not job.get("delivery") and job["mode"] in {"dialog", "doc", "beautify"} else []
        if local_sources and not export_source:
            progress.record("converting")
            progress.stage("正在准备上传资料", "preparing", 0.03)
            readable, imports = runtime.materials.prepare(job, work, scripts, runtime.JOBS_DIR / ".source-cache", python, run_tool)
            if readable:
                job = dict(job, preparedSources=readable)
            if job["mode"] in {"doc", "beautify"} and not planning:
                labels = job.get("sourceNames") or {}
                required_sources = [(labels.get(name, Path(name).name), runtime.delivery.digest(work / name))
                                    for name in dict.fromkeys(local_sources)]
        if (not export_source and job.get("urls") and job["mode"] in {"dialog", "doc"} and not job.get("delivery")
                and not (planned and topic_research.closed(job))):
            preparation = "网页资料"

            def capture_web(command):
                progress.record("fetching")
                progress.stage("正在读取提交的网页资料", "preparing", 0.035)
                run_tool(command)

            progress.stage("正在准备提交的网页资料", "preparing", 0.035)
            readable_web, web_imports = runtime.web_sources.prepare(job, work, scripts, runtime.JOBS_DIR / ".web-cache",
                                                                    python, capture_web)
            job = dict(job, preparedWeb=readable_web)
            imports.extend(web_imports)
            if not planning:
                required_sources.extend((path.name, runtime.delivery.digest(path)) for path in web_imports)
        if local_sources or job.get("preparedWeb"):
            progress.milestone("sources_ready")
        preparation = "来源资料"
        if not export_source:
            sync_research_sources()
        resumed = 0
        if export_source:
            checkpoint = runtime.export_checkpoint.restore(runtime.JOBS_DIR / export_source, project_path)
            resumed = checkpoint["pages"]
            required_sources = checkpoint["sources"]
            if baseline := checkpoint.get("originalInventory"):
                beautify_baseline = baseline.encode("utf-8")
        elif runtime.production.handles(job):
            refresh_draft_fingerprint()
            if draft_fingerprint and job.get("retryOf") and project_path is not None and not project_path.exists():
                resumed = runtime.drafts.restore(runtime.JOBS_DIR, job["retryOf"], project_path, draft_fingerprint)
        if resumed:
            job = dict(job, projectPrepared=True, resumedPages=resumed)
            progress.record("draft_restored", pages=resumed)
            action = "继续导出" if export_source else "继续制作"
            progress.stage(f"已恢复 {resumed} 页，{action}", "preparing", 0.04, {"resumedPages":resumed})
        elif runtime._prepare_new_project(job, work, project_path, skill, run_tool):
            job = dict(job, projectPrepared=True)
        if job["mode"] == "edit":
            preparation = "编辑原稿"
            progress.record("converting")
            progress.stage("正在导入可编辑原稿", "preparing", 0.04)
            original = work / job["sources"][0]
            edit_source_hash = runtime.delivery.digest(original)
            run_tool([str(python), str(scripts / "pptx_to_svg.py"), str(original), "-o", str(project_path),
                      "--inheritance-mode", "both", "--roundtrip"])
            job = dict(job, editPrepared=True)
            progress.milestone("sources_ready")
        if job["mode"] == "image":
            preparation = "上传图片"
            if not job.get("projectPrepared"):
                raise ValueError("图片重建工作区未能初始化。")
            progress.record("converting")
            progress.stage("正在核对上传图片并提取文字", "preparing", 0.03)
            image_inputs = runtime.reconstruction.archive_uploads(project_path, work, job)
            prepared_manifest = runtime.reconstruction.prepare_pages(project_path, image_inputs)
            canvas_w, canvas_h = prepared_manifest["canvas"]
            normalized_pages = [page["normalized"] for page in prepared_manifest["pages"]]
            ocr_prepared = False
            try:
                run_tool([str(python), str(scripts / "image_ocr.py"), "scan", str(project_path),
                          *normalized_pages, "--canvas", f"{canvas_w}x{canvas_h}"], limit=120)
                ocr_prepared = all((project_path / page["ocr"]).is_file() for page in prepared_manifest["pages"])
            except (ValueError, OSError, subprocess.TimeoutExpired):
                ocr_prepared = False
            env["STUDIO_REVIEW_PAGES"] = str(len(prepared_manifest["pages"]))
            job = dict(job, imageSources=list(image_inputs), imagePrepared=True, imageOcrPrepared=ocr_prepared,
                       imageBackend=runtime.preflight.image_capability(env)["backend"])
            progress.milestone("sources_ready")
        if required_sources and job.get("projectPrepared"):
            if not resumed and imports:
                progress.stage("正在将来源资料导入项目", "preparing", 0.035)
                run_tool([str(python), str(scripts / "project_manager.py"), "import-sources", str(project_path),
                          *map(str, imports), "--copy"])
            runtime.materials.verify_archive(project_path, required_sources)
            job = dict(job, sourcesArchived=True)
        if not export_source:
            sync_research_sources()
        if job["mode"] == "beautify" and not planning and not export_source:
            preparation = "美化原稿"
            if revising:
                analysis = temporary / "beautify-reference"
                original = work / job["sources"][0]
                run_tool([str(python), str(scripts / "pptx_intake.py"), str(original), "-o", str(analysis)])
            else:
                if not job.get("sourcesArchived"):
                    raise ValueError("美化原稿未能导入项目。")
                analysis = project_path / "analysis"
            library = analysis / f"{Path(job['sources'][0]).stem}.slide_library.json"
            inventory = analysis / "beautify_inventory.json"
            command = [str(python), str(scripts / "beautify_inventory.py"), str(library), "-o", str(inventory)]
            image_manifest = project_path / "images/image_manifest.json"
            if image_manifest.is_file():
                command.extend(("--images", str(image_manifest)))
            run_tool(command)
            beautify_baseline = inventory.read_bytes()
            if not revising:
                parsed_baseline = json.loads(beautify_baseline)
                roster = (parsed_baseline.get("slides") if isinstance(parsed_baseline, dict) else None) or []
                job = dict(job, beautifyPrepared=True, targetPages=len(roster) or None)
                progress.stage("已确认原稿页数", "preparing", 0.04, {"targetPages":job["targetPages"]})
        if job.get("projectPrepared") and selected_templates:
            preparation = "指定模板"
            progress.record("template")
            progress.stage("正在应用已确认模板", "preparing", 0.04)
            command = [str(python), str(scripts / "apply_template.py"), str(project_path)]
            for root in selected_templates:
                command.extend(("--root", str(root)))
            if not resumed:
                run_tool(command)
            receipt = runtime.delivery.verify_template_use(project_path, selected_templates, allow_relocated=resumed)
            template_receipt_hash = runtime.delivery.digest(receipt)
            job = dict(job, templatePrepared=True)
            progress.milestone("template_ready")
    except InterruptedError:
        cancel_event.set()
    except subprocess.TimeoutExpired:
        finish({"state":"failed", "stage":"超时", "error":{
            "code":"timeout", "message":f"任务在准备{preparation}时超过 {timeout_minutes:g} 分钟，已终止。"}})
        shutil.rmtree(work, ignore_errors=True)
        return
    except (OSError, ValueError, shutil.Error) as exc:
        if isinstance(exc, runtime.web_sources.WebSourceReadError):
            issue = {"code":"source_web_unavailable", "message":str(exc)}
        elif isinstance(exc, runtime.materials.SourceReadError):
            issue = {"code":"source_unreadable", "message":str(exc)}
        else:
            issue = {"code":"no_artifact", "message":f"{preparation}未通过校验。{exc}"}
        finish({"state":"failed", "stage":f"{preparation}准备失败", "error":issue})
        clean_work()
        return
    if cancel_event.is_set():
        finish({"state":"cancelled", "stage":"已取消"})
        clean_work()
        return
    if time.monotonic() >= deadline:
        finish({"state":"failed", "stage":"超时",
                "error":{"code":"timeout", "message":f"任务超过 {timeout_minutes:g} 分钟，已终止。"}})
        clean_work()
        return
    try:
        materials = topic_research.material_snapshot(job, work) if research_mode == "research" or researching else {}
    except OSError as exc:
        finish({"state":"failed", "stage":"事实材料准备失败",
                "error":{"code":"source_unreadable", "message":str(exc)}})
        clean_work()
        return

    def register_research(receipt):
        nonlocal job
        data = topic_research.merge(job, receipt, materials=materials)
        job = dict(job, research=data, researchRecorded=True)
        job.pop("researchRejected", None)
        sync_research_sources()
        if draft_fingerprint is not None:
            refresh_draft_fingerprint()
        progress.job = job
        if data["facts"]:
            progress.milestone("research_ready")
        progress.stage("已核对本轮事实资料", "preparing" if planning else "running", extra={"research": data})
        return data["facts"]

    def research_response(receipt):
        nonlocal job
        try:
            if researching:
                operation = json.loads(receipt)
                update = research_plan.checkpoint(job, operation, materials, research_attempts)
                job = {**job, **update}
                plan = update["researchPlan"]
                op = "focus" if operation["op"] == "lookup" else operation["op"]
                if op == "evidence":
                    progress.milestone("research_ready")
                label = {"plan": "已拆分研究问题", "focus": "正在定向查证", "evidence": "已核实原文",
                         "analyse": "已核对判断与限制", "exclude": "已明确排除项"}[op]
                progress.stage(label, "preparing", extra=update)
                open_questions = plan["questions"] if plan["route"] == "direct" else research_plan.pending(plan)
                return {"pending": list(open_questions), "route": plan["route"], "limits": research_plan.limits(plan),
                        "focus": plan.get("focus") if op == "focus" else None,
                        "ref": next(reversed(plan["evidence"])) if op == "evidence" else None}
            return {"facts": register_research(receipt)}
        except (ValueError, OSError) as issue:
            job = {**job, "researchRejected": str(issue)}
            return {"error": str(issue)}

    progress.job = job
    try:
        review = fidelity.for_job(runtime, layout, job, native_workspace if native_redo else None, image_inputs)
    except (OSError, ValueError) as exc:
        finish({"state": "failed", "stage": "巡检准备失败", "error": {"code": "no_artifact", "message": str(exc)}})
        clean_work()
        return
    review_handoff = work / runtime.REVIEW_HANDOFF

    def review_draft_ready():
        return ((job.get("options") or {}).get("visualReview") is True
                and review_handoff.is_file() and runtime.delivery.inside(review_handoff, temporary)
                and runtime.production.handoff_ready(job, find_project()))

    parallel_outline = page_workers.roster(job) if not resumed and not parameterized else []
    anchors_ready = False
    anchor_signal = work / page_workers.ANCHORS

    def _run_headless_once(task, resume=None, *, continuation=False, compiled_review=False):
        nonlocal deadline, job, anchors_ready
        if time.monotonic() >= deadline:
            raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
        if cancel_event.is_set():
            raise InterruptedError()
        if (resume or researching) and research_plugin:
            research_plugin["config"] = topic_research.policy_config(job, used=research_attempts)
            if researching:
                research_plugin["config"].update(planning=True, direct=planned == 2, **research_plan.policy_state(job))
            runtime_patch.write_text(json.dumps(overlays), encoding="utf-8")
        command = [*cmd, "--session-id", resume, "-"] if resume else [*cmd, "-"]
        if compiled_review:
            command[command.index("--permission-mode") + 1] = "read-only"
        stop_watch = threading.Event()
        timed_out = threading.Event()
        session, error, final_text = resume, None, ""
        final_completed = False
        assistant_chunks = []
        track_draft = (not resume and not compiled_review and not continuation
                       and (parameterized or universal.plan_enabled(job)))
        stream = events.DraftStream() if track_draft else None
        handoff = work / runtime.AUTHORING_HANDOFF
        managed = runtime.production.handles(job)
        image_handoff = job.get("mode") == "image" and not planning
        if managed or image_handoff:
            handoff.unlink(missing_ok=True)
            if managed:
                review_handoff.unlink(missing_ok=True)
        accepted = False
        graceful_handoff = False
        defer_review = threading.Event()
        last_review_progress = time.monotonic()
        research_calls = set()
        registration_calls = set()

        def review_is_idle(*, force):
            if not force and time.monotonic() - last_review_progress < runtime.VISUAL_REVIEW_IDLE_SECONDS:
                return False
            if not review_draft_ready():
                return False
            defer_review.set()
            return True

        with (review.running() if review else nullcontext()), log_path.open("a", encoding="utf-8") as log_file:
            proc = isolation.spawn(command, work, env, python=python, extra_read=launch_resources,
                                   plan=planning or compiled_review, extract=job["mode"] in {"extract", "template"}, agent=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, encoding="utf-8", errors="replace", bufsize=1)
            stderr_reader = None
            stdin_writer = None
            watcher = None
            try:
                stderr_reader = _drain_output(proc.stderr, log_file)
                runtime.RUNNING[job["id"]] = (proc, cancel_event)
                progress.agent_ended = None
                progress.record("agent_continued" if continuation else "repair_started" if resume else "agent_started")
                watcher = threading.Thread(
                    target=progress.watch,
                    args=(proc, stop_watch, timed_out, bool(resume and not continuation), review_is_idle,
                          cancel_event, lambda: deadline, find_project, revising, redo),
                    daemon=True,
                )
                watcher.start()
                if cancel_event.is_set():
                    runtime.cancel(job["id"])
                stdin_writer = _write_stdin_async(proc.stdin, task)
                with proc.stdout as stdout:
                    for event in events.iter_events(stdout):
                        if review:
                            review.observe(event)
                        progress.timing.observe(event, time.monotonic())
                        kind = event.get("type")
                        if kind in {"thinking", "text", "tool_call", "tool_result"}:
                            last_review_progress = time.monotonic()
                        if track_draft and kind == "status" and event.get("phase") == "step_start":
                            stream = events.DraftStream()
                            progress.record("drafting")
                        if kind == "text":
                            chunk = event.get("text")
                            if isinstance(chunk, str) and chunk:
                                assistant_chunks.append(chunk)
                                if stream and (count := stream.feed(chunk)):
                                    progress.record("draft_received", received=count)
                        if kind == "session":
                            session = event.get("sessionId") or session
                            if phase and session and not resume:
                                emit({"sessionId": session})
                        elif kind == "studio_research_action" and research_mode:
                            action = event.get("action")
                            if action in research_attempts:
                                research_attempts[action] += 1
                                progress.record(action)
                                progress.stage(runtime.PREPARATION_ACTIONS[action], "preparing" if planning else "running")
                        elif kind == "studio_research_observed" and researching:
                            plan = job.get("researchPlan", {})
                            observed = research_plan.observe(plan, event, retain_candidates=planned == 2)
                            if allow_web and observed is not plan:
                                job = dict(job, researchPlan=observed)
                                emit({"researchPlan": observed})
                        elif kind == topic_research.RECEIPT_EVENT and research_plugin:
                            token, receipt = event.get("token"), event.get("receipt")
                            if (isinstance(token, str) and re.fullmatch(r"[a-f0-9]{32}", token)
                                    and isinstance(receipt, str) and not cancel_event.is_set() and not timed_out.is_set()):
                                if len(receipt.encode()) > 7600:
                                    response = {"error": "事实取证回执超过大小限制，请分批提交。"}
                                else:
                                    response = research_response(receipt)
                                destination = topic_research.RECEIPT_DIRECTORY / f"{token}.json"
                                fidelity._write(work, destination, json.dumps(response, ensure_ascii=False).encode())
                        elif kind == "tool_call":
                            if (compiled_review and event.get("tool") == fidelity.REGISTER_TOOL
                                    and isinstance(event.get("callId"), str)):
                                registration_calls.add(event["callId"])
                            if research_mode and not planned and event.get("tool") == topic_research.TOOL and isinstance(event.get("callId"), str):
                                research_calls.add(event["callId"])
                            action = "waiting_agent" if event.get("tool") == "wait_agent" else runtime._tool_activity(event)
                            if action and not (research_mode and event.get("tool") in {"web_search", "web_fetch"}):
                                progress.record(action)
                                if action in events.LIVE_ACTIONS:
                                    progress.stage(runtime.PREPARATION_ACTIONS[action], "preparing" if planning else "running")
                        elif kind == "tool_result":
                            call = event.get("callId")
                            if isinstance(call, str) and call in registration_calls:
                                registration_calls.remove(call)
                                if (event.get("status") == "completed" and not error and not cancel_event.is_set()
                                        and not timed_out.is_set() and not review.pending()):
                                    accepted = graceful_handoff = True
                                    break
                            if isinstance(call, str) and call in research_calls:
                                research_calls.discard(call)
                                receipt = event.get("result")
                                if (event.get("status") == "completed" and isinstance(receipt, str)
                                        and "ppt-studio.research-receipt.v1" in receipt
                                        and not cancel_event.is_set()):
                                    research_response(receipt)
                            progress.wake.set()
                            if (parallel_outline and not resume and not anchors_ready and session and not error
                                    and not cancel_event.is_set() and not timed_out.is_set()
                                    and event.get("status") == "completed" and anchor_signal.is_file()
                                    and runtime.delivery.inside(anchor_signal, temporary)):
                                anchors = page_workers.anchors(find_project())
                                if anchors and (not review or not review.review or not review.pending(anchors)):
                                    anchors_ready = accepted = graceful_handoff = True
                                    progress.record("anchors_ready")
                                    break
                            if ((managed or image_handoff) and not error and not cancel_event.is_set()
                                    and not timed_out.is_set()
                                    and event.get("status") == "completed" and handoff.is_file()
                                    and runtime.delivery.inside(handoff, temporary)
                                    and ((managed and runtime.production.handoff_ready(job, find_project()))
                                         or (image_handoff and runtime.reconstruction.handoff_ready(find_project())))):
                                accepted = graceful_handoff = True
                                progress.record("authoring_ready")
                                break
                        elif kind == "final":
                            final_text = event.get("text") or ""
                            reason = event.get("reason") or {}
                            if reason.get("kind") == "error":
                                error = reason.get("error") or {"code": "engine_failed", "message": "未知错误"}
                            else:
                                final_completed = True
                        elif kind == "error":
                            if not final_completed:
                                error = {"code": event.get("code") or "engine_failed",
                                         "message": event.get("message") or "引擎报错"}
                code = 0 if accepted else proc.wait()
                if not final_text and assistant_chunks:
                    final_text = "".join(assistant_chunks)
                # Recover completed output when Harness crashes only during post-turn session flush.
                if (error and _SESSION_CLOSE_HINT.search(str(error.get("message") or ""))
                        and (final_completed or final_text.strip()
                             or runtime.production.has_checked_draft(job, find_project(), allow_automatic_pages=True))):
                    logging.warning("Recovered completed turn from post-turn flush error on job %s", job["id"])
                    code, error = 0, None
                if final_completed and code != 0 and not error:
                    code = 0
                if defer_review.is_set():
                    code, error = 0, None
                    deadline = max(deadline, time.monotonic() + runtime.REVIEW_FALLBACK_FINISH_SECONDS)
                    progress.record("visual_review_deferred")
            finally:
                if graceful_handoff:
                    _terminate_gracefully(proc, grace=2.5)
                else:
                    isolation.terminate(proc)
                if stdin_writer is not None:
                    stdin_writer.join(timeout=2)
                if stderr_reader is not None:
                    stderr_reader.join(timeout=5)
                progress.agent_ended = time.monotonic()
                progress.timing.end_run(progress.agent_ended)
                stop_watch.set()
                progress.wake.set()
                if watcher is not None:
                    watcher.join(timeout=5)
                versions = {} if revising else runtime._slide_snapshot(find_project())
                if versions and versions != progress.seen:
                    if redo:
                        page_num = (redo.get("page") or 0) + 1
                        progress.seen = versions
                        progress.stage(f"第 {page_num} 页重绘完成，准备重新导出", "running",
                                       extra={"pages": list(versions), "previewVersions": versions})
                    else:
                        if len(versions) != len(progress.seen):
                            progress.record("slide_ready", pages=len(versions))
                        progress.seen = versions
                        progress.stage(f"已生成 {len(versions)} 页", "running",
                              extra={"pages": list(versions), "previewVersions": versions})
                runtime.RUNNING.pop(job["id"], None)
                if not (anchors_ready and not resume):
                    progress.record("repair_finished" if resume and not continuation else "agent_finished")
        return code, error, final_text, session, timed_out.is_set()

    def run_headless(task, resume=None, *, continuation=False, compiled_review=False):
        current_resume = resume
        for retry_idx in range(len(TRANSIENT_RETRY_DELAYS) + 1):
            code, error, text, sess, was_timeout = _run_headless_once(
                task, current_resume, continuation=continuation, compiled_review=compiled_review,
            )
            if cancel_event.is_set() or was_timeout or (code == 0 and not error):
                return code, error, text, sess, was_timeout
            # Fallback to fresh session if resuming an old session failed due to session-handle corruption.
            if current_resume and _SESSION_CLOSE_HINT.search(str((error or {}).get("message") or "")):
                current_resume = None
            if retry_idx >= len(TRANSIENT_RETRY_DELAYS) or not _is_transient_failure(runtime, error):
                return code, error, text, sess, was_timeout
            delay = TRANSIENT_RETRY_DELAYS[retry_idx] * (0.85 + 0.3 * random.random())
            if time.monotonic() + delay + 25 >= deadline:
                return code, error, text, sess, was_timeout
            progress.stage(f"模型接口短暂波动，正在自动恢复重试（第 {retry_idx + 1}/{len(TRANSIENT_RETRY_DELAYS)} 次）",
                           "preparing" if planning else "running")
            if cancel_event.wait(delay):
                raise InterruptedError()
            if sess and not _SESSION_CLOSE_HINT.search(str((error or {}).get("message") or "")):
                current_resume = sess
        return code, error, text, sess, was_timeout

    if skip_authoring or export_source:
        task = ""
    elif parameterized:
        task = universal.task(job, project_path, prompts._research_instruction(job), work=work)
    else:
        task = prompts.compose_task(
            runtime, job, layout, resumed, redo, native_page=native_page if native_redo else None,
            native_workspace=native_workspace if native_redo else None,
        )
    if parallel_outline:
        task += ("\n制作分两轮。当前轮按流程冻结设计规格与 spec_lock，备齐整稿需要的共享素材，"
                 "只写封面 01_*.svg 和首张核心标杆 02_*.svg。"
                 "若开启巡检，对这两页完成当前版渲染、读图、四项判断登记。"
                 f"然后运行 touch {page_workers.ANCHORS} 并结束本轮。"
                 "Studio 会先对锚点运行 SVG 静态检查，通过后分派后续页，再请你验收、补齐和交付。")
    if "studio_image_gen" in image_tools:
        task += ("\n调用 image_gen.py 相关操作时，用 studio_image_gen 工具。requests 中填写 CLI 参数数组，"
                 "省略 Python 和脚本路径。多页参考图编辑或互不依赖的图层编辑，每项填一个数组，在同一请求中并行执行。"
                 "生成清单使用一个带 --manifest 的数组。")
    if "studio_image_search" in image_tools:
        task += ("\n调用 image_search.py 相关操作时，用 studio_image_search 工具。requests 中填写 CLI 参数数组，"
                 "省略 Python 和脚本路径。继续按原流程完成分批检索、视觉筛选和素材登记。")
    try:
        if export_source or skip_authoring:
            code, error, final_text, session_id, timed_out = 0, None, "", None, False
            progress.record("authoring_ready")
        else:
            code, error, final_text, session_id, timed_out = run_headless(task)
            if (planned == 1 and researching and allow_web and not (code or error or timed_out) and session_id
                    and not cancel_event.is_set() and time.monotonic() < deadline):
                plan = job.get("researchPlan", {})
                gaps = research_plan.pending(plan)
                if (plan.get("turn") == job["id"] and plan.get("route") == "comprehensive" and gaps
                        and all(research_attempts[k] < v for k, v in research_plan.limits(plan).items())):
                    progress.stage("正在补查未解决的问题", "preparing")
                    followup = ("沿用已登记的证据，仅补查以下缺口。如已经查无原文，保留现有分析并追问，"
                                "非关键项明确排除。按原约定返回完整 JSON。\n" + json.dumps(gaps, ensure_ascii=False))
                    code, error, final_text, session_id, timed_out = run_headless(followup, session_id, continuation=True)
            if anchors_ready and not error:
                def check_early():
                    try:
                        run_tool([str(python), str(scripts / "svg_quality_checker.py"), str(project_path),
                                  "--canonical-authoring", "--stage", "early", "--json"], limit=90)
                        return True
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        return False

                def share_preview():
                    versions = runtime._slide_snapshot(project_path)
                    progress.record("slide_ready", pages=len(versions))
                    progress.stage(f"已生成 {len(versions)} 页", "running",
                                   extra={"pages": list(versions), "previewVersions": versions})

                progress.record("parallel_started")
                progress.stage("正在并行绘制内页", "running")
                try:
                    run_tool([str(python), str(scripts / "project_manager.py"), "validate", str(project_path)], limit=90)
                    merged = page_workers.dispatch(
                        parallel_outline, parent=work, project=project_path,
                        command=cmd, env=env, python=python, resources=launch_resources,
                        deadline=deadline, cancelled=cancel_event, early_check=check_early, on_merge=share_preview,
                    ) if check_early() else []
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    merged = []
                progress.record("parallel_finished", pages=merged)
                progress.stage("正在核对汇合页面与成稿", "running",
                               extra={"parallelAuthoring": {"merged": len(merged), "scheduled": len(parallel_outline) - 2}})
                if cancel_event.is_set():
                    raise InterruptedError()
                followup = (
                    f"Studio 已汇合并行作者的 SVG 页：{merged}。检查现有页序、构图、事实、字体、配色和共享资源。"
                    "读取 validation/svg_quality_early_report.json 的现有诊断并修正阻断项。"
                    "保留通过的成稿，补画缺页。七页及以上若尚无通过的第 5 页早检，先补齐到第 5 页并通过早检再继续。"
                    "完成全稿静态门禁、逐页审美巡检、最终讲稿同步和原先约定的交接。"
                )
                code, error, final_text, session_id, timed_out = run_headless(followup, session_id, continuation=True)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        detail = ({"code": "timeout", "message": f"任务超过 {timeout_minutes:g} 分钟，已终止。"}
                  if isinstance(exc, subprocess.TimeoutExpired)
                  else {"code": "engine_failed", "message": str(exc)})
        finish({"state": "failed", "stage": "引擎启动失败", "error": detail})
        clean_work()
        return
    except InterruptedError:
        finish({"state": "cancelled", "stage": "已取消"})
        clean_work()
        return
    try:
        if log_path.is_file():
            with log_path.open("rb") as fh:
                end = fh.seek(0, os.SEEK_END)
                fh.seek(max(0, end - 32768))
                lines = fh.read().decode("utf-8", errors="ignore").strip().splitlines()
        else:
            lines = []
        diagnostic = next((line.strip() for line in reversed(lines) if "error:" in line.lower()), "")
        if not diagnostic and lines:
            diagnostic = lines[-1].strip()
    except OSError:
        diagnostic = ""

    provider_failure = None
    try:
        if cancel_event.is_set():
            finish({"state": "cancelled", "stage": "已取消", "progress": 1.0})
            return

        if timed_out:
            # Salvage an already checked draft on disk instead of discarding completed slides.
            if not planning and runtime.production.has_checked_draft(job, find_project(), allow_automatic_pages=True):
                deadline = max(deadline, time.monotonic() + runtime.REVIEW_FALLBACK_FINISH_SECONDS)
                progress.record("visual_review_deferred")
                code, error, timed_out = 0, None, False
            else:
                finish({"state": "failed", "stage": "超时", "progress": 1.0,
                      "error": {"code": "timeout", "message": f"任务超过 {timeout_minutes:g} 分钟，已终止。"}})
                return
        if code != 0 or error:
            msg = (error or {}).get("message") or diagnostic or "引擎异常退出"
            data = {"code": (error or {}).get("code", "engine_failed"), "message": msg[:400]}
            if retry_at := runtime.preflight.account_quota_reset({"code":data["code"], "message":msg}):
                data["code"] = "RATE_LIMIT"
                data["retryAt"] = retry_at
            review_staged = review_draft_ready()
            has_draft = runtime.production.has_checked_draft(job, find_project(), allow_automatic_pages=True)
            if not review_staged and not (has_draft and (data["code"] in runtime.RECOVERABLE_PROVIDER_ERRORS | {"engine_failed"})):
                finish({"state": "failed", "stage": "失败", "progress": 1.0, "error": data})
                return
            provider_failure = data
            deadline = max(deadline, time.monotonic() + runtime.REVIEW_FALLBACK_FINISH_SECONDS)
            if review_staged:
                progress.record("visual_review_deferred")
        elif not planning:
            # Guarantee dedicated finishing/export grace budget so finishing tools never starve after authoring.
            deadline = max(deadline, time.monotonic() + runtime.REVIEW_FALLBACK_FINISH_SECONDS)

        if planning:
            semantic = universal.plan_enabled(job)
            pending_plan_repair = None
            attempt = continuations = 0
            last_research_progress = None
            recovering = planned == 2 and researching
            repair_limit = 1 if recovering else 2
            while True:
                text = final_text.strip()
                answer = universal.extract_json_object(text)
                body = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text, flags=re.IGNORECASE)
                issue = "方案响应必须是 JSON 对象。" if semantic and ("{" in body) and not isinstance(answer, dict) else None
                if pending_plan_repair:
                    prior, raw_deck, problems = pending_plan_repair
                    try:
                        repaired = universal.repaired_deck(text, raw_deck, problems)
                    except ValueError as exc:
                        issue = str(exc)
                        answer = {"reply": issue, "ready": False}
                    else:
                        answer = {**prior, "proposal": {**prior["proposal"], "blueprint": repaired}}
                        pending_plan_repair = None
                        issue = None
                if not isinstance(answer, dict):
                    answer = {"reply": text, "ready": False}
                reply = answer.get("reply")
                guide_missing = issue is None and authoring_trial.missing_introduction(job, answer, session_id)
                repair_introduction = False
                if not guide_missing and (not isinstance(reply, str) or not reply.strip() or not session_id):
                    if not semantic or not text or not session_id:
                        finish({"state": "failed", "stage": "没有收到 Agent 回复", "progress": 1.0,
                                "error": {"code": "empty_reply", "message": "没有收到 Agent 回复，请重试。"}})
                        return
                    issue = reply = "方案响应缺少非空的 reply 导读。"
                    repair_introduction = (authoring_trial.active(job) and phase in ("design", "revise")
                                           and not any(answer.get(key) for key in ("clarification", "resetGoal", "reuseProposal")))
                reset_goal = answer.get("resetGoal") is True and phase == "design"
                proposal = runtime._sanitize_proposal(answer.get("proposal"), "goal" if reset_goal else phase)
                ready = issue is None and answer.get("ready") is True
                proposal_source = None
                if ready and not reset_goal and not proposal and answer.get("reuseProposal") is True:
                    previous = topic_research.reusable_proposal(job)
                    if previous:
                        proposal = previous["proposal"]
                        proposal_source = previous.get("proposalSource") or previous["jobId"]
                    else:
                        ready = False
                gate_job = job
                research_patch = {}
                retry_goal = None
                continuation = None
                if planned and phase == "goal":
                    if research_plan.goal_policy(job) == "conflict":
                        reply = "你同时提出闭卷和公开查证要求。请确认本次只用已给材料，还是允许在目标确认后联网查证？"
                        ready, proposal, issue = False, None, None
                    elif authoring_trial.active(job) and ready and answer.get("clarification"):
                        ready, proposal = False, None
                    elif not attempt and research_plan.redundant_request(job, answer):
                        retry_goal = "scope"
                        issue = "请重新核对目标阶段的资料要求。"
                    elif not attempt and authoring_trial.active(job) and authoring_trial.prose_goal(answer):
                        retry_goal = "format"
                        issue = "上次目标只有导读，请按结构化目标协议提交。"
                if planned and (phase == "goal" or reset_goal) and ready:
                    try:
                        trial = authoring_trial.active(job)
                        raw_goal = answer.get("proposal")
                        research_patch["researchGoal"] = research_plan.goal(raw_goal, trial=trial)
                        proposal = {**(proposal or {}), "kind": "goal", **research_patch["researchGoal"]}
                        proposal.pop("coreMessage", None)
                        if trial:
                            if "hypothesis" not in research_patch["researchGoal"]:
                                proposal.pop("hypothesis", None)
                            research_patch["authoringRequirements"] = authoring_requirements.collect(
                                job, raw_goal.get("mustAnswer"), replace=reset_goal)
                    except ValueError:
                        ready, proposal = False, None
                        if trial:
                            if phase == "goal" and not attempt and not answer.get("clarification"):
                                retry_goal = "format"
                                issue = "目标对象缺少明确的沟通目的或决定。"
                            reply = "请说明本次演示希望帮助受众做什么。"
                        else:
                            reply = "请说明受众需要做的决定，以及本次要验证的假设。"
                if researching and not reset_goal:
                    if research_plan.reusable(job, answer, proposal_source):
                        plan = job["researchPlan"]
                        answer = {**answer, "story": plan["story"], "pageLinks": plan["pages"]}
                        missing = None
                    else:
                        missing = research_plan.status(job)
                    if recovering:
                        if cancel_event.is_set():
                            raise InterruptedError()
                        if time.monotonic() >= deadline:
                            raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                    if missing:
                        plan = job.get("researchPlan", {})
                        if recovering and not research_plan.clarification(job, answer) and (
                                ready or proposal or job.get("agentAction") != "message"
                                or plan.get("turn") == job["id"] or research_plan.public_required(job)):
                            research_progress = research_plan.advancement(plan)
                            if continuations < 2 and research_progress != last_research_progress:
                                continuation = research_plan.continuation(job, missing, research_attempts)
                                last_research_progress = research_progress
                            if not continuation:
                                if plan.get("turn") == job["id"]:
                                    message = "部分问题仍缺少原文或分析。已保留研究进度，可在本对话重试。"
                                elif allow_web and research_plan.public_required(job):
                                    message = "未能启动联网查证。已保留目标，可在本对话重试。"
                                else:
                                    message = "未能核对本次资料。已保留目标，可在本对话重试。"
                                finish({"state": "failed", "stage": "研究未完成", "sessionId": session_id,
                                        "approvalReady": False,
                                        "error": {"code": "research_stalled", "message": message}})
                                return
                        ready, proposal = False, None
                        if not (recovering and research_plan.clarification(job, answer)) and (
                                research_plan.pending(plan) or answer.get("ready") is True):
                            reply = missing
                    elif ready:
                        data = topic_research.inherited(job) if recovering else research_plan.projected(job)
                        gate_job = dict(job, research=data, researchRecorded=True)
                    elif recovering and not research_plan.clarification(job, answer) and issue is None:
                        issue = "研究已核对，请提交可确认的完整制作方案及逐页依据。"
                if not recovering and (status := topic_research.plan_status(gate_job, replied=ready or bool(proposal), reset_goal=reset_goal)):
                    if ready:
                        issue = status
                    reply, ready, proposal = status, False, None
                raw_proposal = answer.get("proposal")
                raw_deck = raw_proposal.get("blueprint") if isinstance(raw_proposal, dict) else None
                local_issues = ()
                structure = ""
                citations = ""
                if ready and not reset_goal and (semantic
                        or phase == "design" and raw_deck is not None and blueprint.eligible(job)):
                    try:
                        if proposal_source and raw_deck is None and proposal:
                            raw_deck = proposal.get("blueprint")
                        deck = universal.validated(raw_deck, gate_job)
                        themes = universal.feasible_themes(deck, runtime.PM_ROOT, require_current=True,
                                                           image_usage=image_usage)
                    except ValueError as exc:
                        issue = reply = str(exc)
                        if not proposal_source and attempt < repair_limit:
                            needs_full_repair = False
                            if recovering:
                                structure, needs_full_repair = repairs.structure_context(raw_deck, job.get("targetPages"))
                                citations = universal.citation_repair_task(raw_deck, gate_job)
                            if not needs_full_repair:
                                local_issues = universal.repair_scope(raw_deck, exc, job)
                            if authoring_trial.active(job):
                                structure += repairs.argument_role_context((exc, *local_issues))
                        ready, proposal = False, None
                    else:
                        proposal = {**(proposal or {}), "kind": "design", "blueprint": deck,
                                    "review": universal.review_summary(deck, job),
                                    "themes": themes, "layouts": {key: val[0] for key, val in blueprint.LAYOUTS.items()}}
                if cancel_event.is_set():
                    raise InterruptedError()
                if time.monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                if researching and ready and not reset_goal:
                    try:
                        research_patch["researchPlan"] = research_plan.handoff(job, answer, proposal, materials=materials)
                    except ValueError as exc:
                        issue = str(exc)
                if guide_missing and not issue:
                    if ready and proposal and research_patch.get("researchPlan"):
                        reply = authoring_trial.introduction(proposal)
                    elif not reply:
                        issue = reply = "方案响应缺少非空的 reply 导读。"
                if not (continuation or retry_goal or (semantic or researching) and issue and attempt < repair_limit):
                    if issue and recovering:
                        verified = bool(job.get("researchPlan", {}).get("evidence"))
                        finish({"state": "failed", "stage": "方案未通过核对", "sessionId": session_id,
                                "approvalReady": False, "error": {"code": "plan_invalid",
                                    "message": research_plan.plan_error_message(issue, verified=verified)}})
                        return
                    if issue:
                        reply, ready, proposal = issue, False, None
                    break
                if continuation:
                    continuations += 1
                    progress.stage("正在补查未解决的问题", "preparing")
                else:
                    attempt += 1
                    status = {"scope": "正在核对研究范围", "format": "正在整理制作目标"}
                    progress.stage(status.get(retry_goal, f"正在修正方案（第 {attempt}/{repair_limit} 次）"), "running")
                if local_issues:
                    pending_plan_repair = (answer, raw_deck, local_issues)
                if continuation:
                    correction = continuation
                elif retry_goal == "scope":
                    correction = ("请重新核对上一条回复。用户已要求自主联网，请勿再次请求授权或索要公开资料。"
                                  "若仍缺受众或决策信息，保留必要追问。按原目标 JSON 协议作答。"
                                  + research_plan.goal_instruction(job))
                elif retry_goal == "format":
                    correction = (f"{issue}请按本轮需求只返回一个 JSON 对象，包含简短 reply、ready 和 proposal。"
                                  "目标足够明确时令 ready=true，proposal.kind=goal，写明具体 intent 和 decision。"
                                  "若仍缺影响方向的内容，设 ready=false 并给出实际追问。"
                                  + research_plan.goal_instruction(job))
                elif pending_plan_repair:
                    _, original, problems = pending_plan_repair
                    correction = universal.page_repair_task(original, problems, job)
                    if not local_issues:
                        correction += f"\n上次修复没有应用。{issue}"
                else:
                    correction = (universal.repair_task(job, issue, planning=True) if semantic else
                                  f"沿用本轮资料，修正：{issue}。按原自由方案格式输出完整 JSON。")
                    if repair_introduction:
                        target = job.get("targetPages")
                        correction += authoring_trial.introduction_correction(target)
                        candidate = answer if raw_deck is None and answer.get("schema") == blueprint.SCHEMA else raw_deck
                        structure, _ = repairs.structure_context(candidate, target)
                if structure:
                    correction += "\n请在同一次修正中处理所有已发现的结构问题。" + structure
                if citations:
                    correction += citations
                code, error, final_text, repaired_session, timed_out = run_headless(
                    correction, session_id, continuation=bool(continuation))
                if cancel_event.is_set():
                    raise InterruptedError()
                if timed_out:
                    raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                if code or error or repaired_session != session_id:
                    detail = error or {"code": "engine_failed", "message": "本轮会话中断，请重试。"}
                    if retry_at := runtime.preflight.account_quota_reset(detail):
                        detail = {**detail, "code": "RATE_LIMIT", "retryAt": retry_at}
                    finish({"state": "failed", "stage": "研究未完成" if continuation else "方案纠错未完成", "error": detail})
                    return
            patch = {"state": "done", "stage": "已回复", "progress": 1.0, "sessionId": session_id,
                     "message": reply[:24000], "approvalReady": ready,
                     "resetGoal": reset_goal, **research_patch}
            if proposal and proposal.get("kind") == "design" and job.get("expertStyle"):
                proposal = {**proposal, "expertStyle": job["expertStyle"],
                            "expertStyles": {key: label for key, (label,) in expert_styles.METHODS.items()}}
            if proposal:
                patch["proposal"] = proposal
                if proposal_source:
                    patch["proposalSource"] = proposal_source
            finish(patch)
            return

        if parameterized and not export_source:
            project = find_project()
            if project is None or review is None:
                raise ValueError("参数化制作工作区或渲染器尚未准备。")
            pending_page_repair = None
            for attempt in range(3):
                raw = None
                try:
                    if approved_deck:
                        raw = approved_deck
                    else:
                        state = topic_research.decision_status(job)
                        if state:
                            raise ValueError(state)
                        if pending_page_repair:
                            original, problems = pending_page_repair
                            raw = universal.repaired_deck(final_text, original, problems)
                            pending_page_repair = None
                        else:
                            raw = universal.final_json(final_text)
                    deck = universal.validated(raw, job, approved=bool(approved_deck))
                    universal.assign_images(deck, project, job)
                    if not job.get("draftCopy"):
                        universal.auto_populate_images(
                            deck, project, job, python=python, scripts=scripts, env=env,
                            run_tool=run_tool, cancel_event=cancel_event, progress=progress,
                            revising=revising,
                        )
                    notes = bool(job["options"].get("speakerNotes") or job["options"].get("narrationAudio"))
                    stats = universal.compile_project(
                        project, deck, pm_root=runtime.PM_ROOT, cancel_event=cancel_event,
                        notes=notes, preserve=revising, soft_fallback=(attempt == 2 or bool(approved_deck)),
                    )
                except (ValueError, OSError) as issue:
                    if attempt == 2 or approved_deck or not session_id:
                        raise
                    if cancel_event.is_set():
                        raise InterruptedError()
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                    local_issues = universal.repair_scope(raw, issue, job)
                    if local_issues:
                        pending_page_repair = (raw, local_issues)
                    if pending_page_repair:
                        original, problems = pending_page_repair
                        correction = universal.page_repair_task(original, problems, job)
                        if not local_issues:
                            correction += f"\n上次修复没有应用。{issue}"
                    else:
                        correction = universal.repair_task(job, issue)
                    code, error, final_text, repaired_session, timed_out = run_headless(correction, session_id)
                    if cancel_event.is_set():
                        raise InterruptedError()
                    if timed_out:
                        raise subprocess.TimeoutExpired(cmd, timeout_minutes * 60)
                    if code or error or repaired_session != session_id:
                        detail = error or {"code": "engine_failed", "message": "蓝图修正中断。"}
                        if retry_at := runtime.preflight.account_quota_reset(detail):
                            detail = {**detail, "code": "RATE_LIMIT", "retryAt": retry_at}
                            finish({"state": "failed", "stage": "蓝图修正未完成", "error": detail})
                            return
                        raise ValueError(detail.get("message") or "蓝图修正中断。")
                else:
                    break
            report = universal.review_summary(deck, job)
            job = dict(job, targetPages=len(blueprint.pages_of(deck)), universalAuthoring={**stats, "review": report})
            progress.job = job
            progress.record("universal_compiled", **stats)
            versions = runtime._slide_snapshot(project)
            progress.stage("已完成参数化编译", "running", 0.82, {
                "targetPages": job["targetPages"], "universalAuthoring": job["universalAuthoring"],
                "pages": list(versions), "previewVersions": versions,
            })
            with review.preparing(cancel_event) as prepared:
                if prepared is not None:
                    progress.record("compiled_render_started")
                try:
                    run_tool([str(python), str(scripts / "svg_quality_checker.py"), str(project),
                              "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"])
                except runtime.production.ToolFailure:
                    # Re-compile with soft fitting on unexpected checker block, then re-check once.
                    stats = universal.compile_project(
                        project, deck, pm_root=runtime.PM_ROOT, cancel_event=cancel_event,
                        notes=notes, preserve=False, soft_fallback=True,
                    )
                    run_tool([str(python), str(scripts / "svg_quality_checker.py"), str(project),
                              "--quick-generate", "--canonical-authoring", "--stage", "final", "--json"])
                if cancel_event.is_set():
                    raise InterruptedError()
                if prepared is None:
                    progress.record("compiled_render_started")
                progress.stage("正在渲染成稿并检查当前页面", "running", 0.9)
                try:
                    renders = review.render(allow_partial=True, prepared=prepared)
                except InterruptedError:
                    if cancel_event.is_set():
                        raise
                    renders = []
                except Exception as render_exc:
                    if review.review:
                        logging.warning("Universal visual review render degraded to pending: %s", render_exc)
                    else:
                        logging.warning("Best-effort universal preview render skipped: %s", render_exc)
                    renders = []
                finally:
                    progress.record("compiled_render_finished")
            if cancel_event.is_set():
                raise InterruptedError()
            if notes:
                review.confirm_notes(review.content()["revision"])
            if review.review and not renders:
                progress.record("visual_review_deferred")
            if review.review and renders:
                progress.record("compiled_review_started")
                review_criteria = ("逐页核对文字裁切或遮挡、字色对比、图表标签可读性和构图。"
                                   "只将已读且通过的 SVG 文件名作为 pages 数组传给 studio_register_review。")
                if len(renders) == job["targetPages"]:
                    review_criteria += "全稿均通过时可用 studio_register_review({}) 一次登记全部。"
                code, error, _, session_id, timed_out = run_headless(
                    "Studio 已完成全部页面编译和静态质检。请在单轮工具调用中一次性并行对下列全部截图调用 read_image，"
                    + review_criteria + "登记后结束。本轮工作区为只读。\n" + json.dumps(renders, ensure_ascii=False),
                    session_id, compiled_review=True,
                )
                pending = review.pending()
                if (pending and not (timed_out or code or error or cancel_event.is_set()) and session_id
                        and time.monotonic() + 45 < deadline):
                    pending_renders = [renders[index - 1] for index in
                                       review.pending([Path(row["page"]) for row in renders])]
                    if pending_renders:
                        run_headless(
                            "以下页面尚未登记，请并行 read_image 查看当前截图。" + review_criteria + "\n"
                            + json.dumps(pending_renders, ensure_ascii=False), session_id, compiled_review=True,
                        )
                        pending = review.pending()
                if pending:
                    logging.warning("Universal visual review deferred with pending pages: %s", pending)
                    progress.record("visual_review_deferred")
                progress.record("compiled_review_finished")
            final_text = deck["thesis"]

        if not export_source and not research_archived:
            sync_research_sources()
        inputs = finalize.DeliveryInputs(
            checkpoint=checkpoint, required_sources=required_sources, image_inputs=image_inputs,
            template_receipt_hash=template_receipt_hash, beautify_baseline=beautify_baseline,
            edit_source_hash=edit_source_hash, fidelity=review,
            native=finalize.NativeRedo(native_workspace, native_source, native_page, native_before)
            if native_redo else None,
        )
        finalize.deliver(runtime, layout, inputs, progress, postprocess if redo else None,
                         run_tool=run_tool, run_headless=run_headless, finish=finish,
                         cancel_event=cancel_event, session_id=session_id, provider_failure=provider_failure,
                         final_text=final_text, cmd=cmd, timeout_minutes=timeout_minutes)
    except InterruptedError:
        finish({"state":"cancelled", "stage":"已取消"})
    except subprocess.TimeoutExpired:
        finish({"state":"failed", "stage":"超时", "error":{
            "code":"timeout", "message":f"任务超过 {timeout_minutes:g} 分钟，已终止。"}})
    except (ValueError, OSError, subprocess.SubprocessError) as issue:
        stage_label = "参数化制作未完成" if parameterized else "制作交付未完成"
        finish({"state":"failed", "stage":stage_label,
                "error":{"code":"no_artifact", "message":str(issue)}})
    except Exception as issue:
        logging.exception("Unexpected error in engine runner for job %s", job.get("id"))
        finish({"state":"failed", "stage":"制作流程异常",
                "error":{"code":"engine_failed", "message":f"内部执行异常：{str(issue)[:300]}"}})
    finally:
        if not prepared:
            clean_work()


def cancel(runtime, job_id):
    """真正终止：置取消标记 + 杀掉进程，避免取消后还在烧 token。"""
    item = runtime.RUNNING.get(job_id)
    if not item:
        return False
    proc, ev = item
    ev.set()
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            pass
    return True
