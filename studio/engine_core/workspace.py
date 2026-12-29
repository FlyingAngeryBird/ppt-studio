"""Per-task workspace preparation."""

from dataclasses import dataclass
from pathlib import Path

import json
import os
import runpy
import shutil
import stat
import subprocess
from uuid import uuid4

import config
from engine_core import icon_assets, narration_proxy, universal
from sources import expert_styles, topic_research, web_transport


_TEMPLATE_KINDS = {"brands": "brand", "styles": "style", "layouts": "layout", "decks": "deck"}
_OS_JUNK_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})
_PROJECT_CACHES = frozenset({"exports", "live_preview", ".preview", ".review", ".studio.json", ".studio-delivery"})
_SKILL_EXCLUDED = frozenset({"templates", "tests", "__pycache__", ".DS_Store", "Thumbs.db"})


def _is_os_junk(name):
    return name in _OS_JUNK_FILES or name.startswith("._")


def _ensure_owner_writable(path):
    try:
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            if (mode & 0o700) != 0o700:
                os.chmod(path, mode | 0o700)
        elif stat.S_ISREG(mode) and not (mode & 0o200):
            os.chmod(path, mode | 0o200)
    except OSError:
        pass


def copy_directory(source, target, *, excluded=(), ignore_symlinks=False):
    """Copy a portable tree without preserving or following any links."""
    if not stat.S_ISDIR(source.lstat().st_mode):
        raise ValueError("任务资源目录无效。")

    def inspect(directory, names):
        ignored = set()
        for name in names:
            if name in excluded or _is_os_junk(name) or name == ".env" or name.startswith(".env."):
                ignored.add(name)
                continue
            mode = (Path(directory) / name).lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                if ignore_symlinks and stat.S_ISLNK(mode):
                    ignored.add(name)
                    continue
                raise ValueError(f"任务资源包含链接或不支持的文件类型：{name}")
        return ignored

    def _copy_writable(src, dst, *, follow_symlinks=True):
        out = shutil.copyfile(src, dst, follow_symlinks=follow_symlinks)
        try:
            mode = os.stat(src).st_mode
            os.chmod(dst, (mode & 0o777) | 0o200)
        except OSError:
            pass
        return out

    shutil.copytree(source, target, copy_function=_copy_writable, ignore=inspect)
    _ensure_owner_writable(target)
    for item in target.rglob("*"):
        if item.is_dir():
            _ensure_owner_writable(item)


def verify_attribution(skill):
    """Run the official guard against the assembled distribution's own files."""
    guard = skill / "scripts/attribution_guard.py"
    if not guard.is_file() or guard.is_symlink():
        raise ValueError("任务工作区缺少 PPT Master 官方归属守卫。")
    try:
        entry = runpy.run_path(str(guard), run_name=f"_studio_attribution_{uuid4().hex}")["main"]
        if entry([]) != 0:
            raise ValueError("PPT Master 官方归属守卫未通过。")
    except (OSError, KeyError, SyntaxError, SystemExit) as exc:
        raise ValueError("PPT Master 官方归属守卫未通过，请使用完整的正式分发。") from exc


def stage_skill(source, target):
    copy_directory(source, target, excluded=_SKILL_EXCLUDED)
    verify_attribution(target)
    narration_proxy.stage(target / "scripts")
    web_transport.stage(target / "scripts")


def _copy_file(source, target):
    if not stat.S_ISREG(source.lstat().st_mode):
        raise ValueError(f"任务资源不是普通文件：{source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)
    _ensure_owner_writable(target)


def _index(base, category):
    base_real = Path(base).resolve()
    path = base_real / f"{category}_index.json"
    if not path.exists() and not path.is_symlink():
        return {}
    if path.is_symlink() or path.resolve() != path or not path.is_file():
        raise ValueError("模板索引路径无效。")
    index = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(index, dict):
        raise ValueError("模板索引格式无效。")
    return index


def _selected_template(runtime, raw, target, kinds, *, spec_only):
    library = runtime.TEMPLATES.resolve()
    source = Path(os.path.abspath(runtime.PM_ROOT / raw))
    root = Path(os.path.abspath(runtime.TEMPLATES))
    relative = source.relative_to(root)
    if source.resolve() != library / relative:
        raise ValueError("模板目录包含不可移植的路径。")
    local = bool(relative.parts and relative.parts[0] == "local")
    group = relative.parts[1:] if local else relative.parts
    if len(group) != 2 or group[0] not in _TEMPLATE_KINDS:
        raise ValueError("所选模板缺少有效的库和类别归属。")
    category, tid = group
    kind = _TEMPLATE_KINDS[category]
    if kind in kinds:
        raise ValueError("同一类别只能装配一套模板。")
    kinds.add(kind)
    source = library / relative
    entry = _index(source.parent, category).get(tid)
    if local and tid in _index(library / category, category):
        raise ValueError("本地模板 ID 与内置模板冲突。")
    signature = runtime.delivery.template_signature(source)
    if not runtime.delivery._registered_entry(source, source / "templates/design_spec.md", entry, tid, kind):
        raise ValueError("所选模板的索引、规格或原型与登记记录不符。")
    if local and tid.startswith("studio_"):
        marker = source / ".studio-published"
        if not stat.S_ISREG(marker.lstat().st_mode):
            raise ValueError("所选模板缺少有效发布记录。")
        receipt = marker.read_text(encoding="utf-8")
        if receipt:
            published = json.loads(receipt)
            if not isinstance(published, dict) or published.get("templateHash") != signature:
                raise ValueError("所选模板文件已与试装完成的模板不符。")

    destination = target / relative
    if spec_only:
        _copy_file(source / "templates/design_spec.md", destination / "templates/design_spec.md")
    else:
        for name in ("templates", "images", "icons"):
            if (source / name).is_dir():
                copy_directory(source / name, destination / name)
        if runtime.delivery.template_signature(destination) != signature:
            raise ValueError("所选模板在装配过程中发生变化。")
    index_target = destination.parent / f"{category}_index.json"
    index_target.write_text(json.dumps({tid: entry}, ensure_ascii=False, indent=2), encoding="utf-8")
    return destination


def _stage_template_resources(runtime, job, source, target, selected, *, planning, export_source, existing_motion):
    """Stage selected roots and shared suppliers used by this run."""
    target.mkdir()
    phase = job.get("agentPhase")
    paths, kinds = [], set()
    for raw in selected:
        paths.append(_selected_template(runtime, raw, target, kinds, spec_only=phase == "goal"))
    mode = job.get("mode") or "dialog"
    options = job.get("options") or {}
    create_template = mode in {"extract", "template"}
    edit = job.get("postprocess") or {}
    parametric = universal.enabled(job) or universal.semantic_planning(job)
    use_design = (not parametric and mode in {"dialog", "doc", "beautify"} and phase not in {"goal", "revise"})
    use_prototypes = use_design and not planning and not edit
    icon_guide = ""
    if use_design and not export_source:
        for name in ("README.md", "design_spec_reference.md", "spec_lock_reference.md"):
            _copy_file(source / name, target / name)
    if not export_source and (use_design or mode == "image"):
        for name, vocab in (("charts", "chart-vocabulary.md"), ("tables", "table-vocabulary.md")):
            if use_prototypes:
                copy_directory(source / name, target / name, excluded={".DS_Store"})
            else:
                _copy_file(source / name / vocab, target / name / vocab)
        if use_prototypes:
            _copy_file(source / "VISUALIZATION_TEMPLATE_AUTHORING.md", target / "VISUALIZATION_TEMPLATE_AUTHORING.md")
    if not planning:
        for name in ("scaffolds", "schemas"):
            copy_directory(source / name, target / name, excluded={".DS_Store"})

    if not (parametric or export_source or create_template) and phase not in {"goal", "revise"}:
        for file in ("README.md", "THIRD_PARTY_NOTICES.md"):
            _copy_file(source / "icons" / file, target / "icons" / file)
    if not (parametric or planning or export_source or edit or mode == "image" or create_template):
        icon_style = options.get("iconStyle")
        if icon_style not in {"none", "emoji"}:
            icon_assets.stage(source / "icons", target / "icons", icon_style)
            icon_guide = icon_assets.GUIDE
    if not (planning or export_source) and (options.get("animations") == "custom" or existing_motion):
        copy_directory(source / "sounds", target / "sounds", excluded={".DS_Store"})
    if create_template:
        tid = job["templateId"]
        if not isinstance(tid, str) or not tid or Path(tid).name != tid or tid in {".", ".."}:
            raise ValueError("本次提取的模板 ID 无效。")
        for category in _TEMPLATE_KINDS:
            for base in (runtime.TEMPLATES, runtime.TEMPLATES / "local"):
                group = runtime.TEMPLATES.resolve() / base.relative_to(runtime.TEMPLATES) / category
                if tid in _index(group, category) or (group / tid).exists():
                    raise ValueError("本次提取的模板 ID 已被使用。")
            (target / "local" / category).mkdir(parents=True)
    return paths, kinds, icon_guide

def _prepare_new_project(runtime, job, work, project, skill, run_tool):
    mode = job.get("mode")
    image_route = mode == "image"
    parametric = universal.enabled(job)
    quick = parametric or image_route or (job.get("profile") == "quick" and not job.get("agentPhase"))
    canvas = "ppt169" if parametric else None if mode in {"image", "beautify"} else job.get("ratio")
    source_canvas = mode in {"image", "beautify"} or (mode == "doc" and not runtime._selected_templates(job))
    if ((not quick and job.get("agentPhase") != "produce") or mode not in {"dialog", "doc", "image", "beautify"}
            or job.get("delivery") or (not canvas and not source_canvas) or project is None or project.exists()):
        return False
    staging = work / "tmp" / "project-init"
    command = [str(config.python_executable(runtime.PM_ROOT)), str(skill / "scripts/project_manager.py"),
               "init", project.name, "--dir", str(staging)]
    if canvas:
        command.extend(("--format", canvas))
    if quick:
        command.append("--quick-generate")
    try:
        run_tool(command, limit=45)
        project.parent.mkdir(parents=True, exist_ok=True)
        (staging / project.name).rename(project)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        from engine_core.isolation import IsolationUnavailable
        if isinstance(exc, IsolationUnavailable):
            raise
        return False
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return True


@dataclass(frozen=True)
class Workspace:
    job: dict
    path: Path
    skill: Path
    temporary: Path
    reference_guide: str
    project: Path | None
    selected_templates: list[Path]

    def existing_project(self):
        return self.project if self.project and self.project.is_dir() else None


def prepare_workspace(runtime, job, *, phase, redo, export_source, postprocess):
    project_name = job.get("workspace")
    job_id = job["id"]
    if Path(job_id).name != job_id or job_id in {".", ".."}:
        raise ValueError("任务工作区 ID 无效。")
    work = runtime.JOBS_DIR / job_id / "run"
    if work.resolve() != runtime.JOBS_DIR.resolve() / job_id / "run":
        raise ValueError("任务工作区包含不可移植的路径。")
    if work.exists() and not work.is_symlink():
        stale = work.with_name(f".stale-run-{uuid4().hex[:8]}")
        try:
            work.rename(stale)
        except OSError:
            stale = work
        shutil.rmtree(stale, ignore_errors=True)
    work.mkdir(parents=True)
    skill = work / "skills/ppt-master"
    source_skill = runtime.PM_ROOT / "skills/ppt-master"
    stage_skill(source_skill, skill)
    semantic = universal.enabled(job) or universal.semantic_planning(job)
    if semantic:
        (work / "AGENTS.md").write_text(
            "# Studio 蓝图工作区\n\n按任务要求回复语义蓝图、处理指定素材或查看实际渲染。"
            "Studio 负责排版、检查和导出。只读任务正文明确列出的资料。\n", encoding="utf-8",
        )
    else:
        _copy_file(runtime.PM_ROOT / "AGENTS.md", work / "AGENTS.md")
        if runtime.production.handles(job):
            with (work / "AGENTS.md").open("a", encoding="utf-8") as agent_rules:
                agent_rules.write(f"\n\n## PPT Studio 交付接口\n\n{runtime._production_handoff(job)}\n")
        copy_directory(runtime.PM_ROOT / "docs/rules", work / "docs/rules")
    temporary = work / "tmp"
    temporary.mkdir()
    for source in ([] if export_source else job["sources"]):
        relative = Path(source)
        source_path = runtime.PM_ROOT / relative
        inputs = getattr(runtime, "INPUTS", config.resolve_paths().INPUTS_DIR)
        if (relative.is_absolute() or ".." in relative.parts
                or source_path.resolve() != runtime.PM_ROOT.resolve() / relative
                or not runtime.delivery.inside(source_path, inputs)):
            raise ValueError("上传材料不属于本任务的来源目录。")
        _copy_file(source_path, work / relative)
    if project_name and (Path(project_name).name != project_name or project_name in {".", ".."}):
        raise ValueError("任务项目目录名无效。")
    project_path = work / "projects" / project_name if project_name else None
    if redo:
        postprocess.copy_project(runtime.ROOT, job, project_path)
    if phase in {"produce", "revise"} and job.get("delivery"):
        original = runtime.ROOT / job["delivery"]["pptx"]
        if not original.is_file() or not runtime.delivery.inside(original, runtime.PROJECTS):
            raise ValueError("上一版交付已移除。")
        source_project = original.parent.parent
        copied = work / "reference" / original.name
        if phase == "produce" and not export_source:
            # Render caches can contain links to the retired workspace of the earlier task.
            excluded = _PROJECT_CACHES
            if topic_research.closed(job):
                evidence = topic_research.source_paths(job, Path("sources"))
                excluded = excluded | {path.name for path in evidence}
            copy_directory(source_project, project_path, excluded=excluded, ignore_symlinks=True)
        _copy_file(original, copied)
        if phase == "produce" and not export_source and job.get("draftCopy"):
            universal.verify_draft_source(runtime.delivery, project_path, copied, job["draftCopy"])
        if phase == "revise":
            for extra_name in ("design_spec.md", "spec_lock.md"):
                extra_file = source_project / extra_name
                if extra_file.is_file() and runtime.delivery.inside(extra_file, source_project):
                    _copy_file(extra_file, work / "reference" / extra_name)
            if universal.plan_enabled(job):
                if universal.read_previous(source_project) is None:
                    raise ValueError("上一版的章节蓝图缺失或无法校验。")
                _copy_file(source_project / universal.MANIFEST, work / "reference" / universal.MANIFEST.name)
            svg_dir = source_project / "svg_output"
            if svg_dir.is_dir() and runtime.delivery.inside(svg_dir, source_project):
                copy_directory(svg_dir, work / "reference" / "svg_output")
        job = dict(job, delivery=dict(job["delivery"], pptx=str(copied.relative_to(work))))
    existing_motion = bool(project_path and (project_path / "animations.json").is_file())
    selected_templates, kinds, icon_guide = _stage_template_resources(
        runtime, job, source_skill / "templates", skill / "templates", runtime._selected_templates(job),
        planning=phase in {"goal", "design", "revise"}, export_source=export_source, existing_motion=existing_motion,
    )
    expert = expert_styles.recommend(job)
    if expert:
        relative = Path("templates/styles") / expert / "templates/design_spec.md"
        _copy_file(source_skill / relative, skill / relative)
        job = dict(job, expertStyle=expert)
    mapped_templates = [str(root.relative_to(work)) for root in selected_templates]
    if mapped_templates:
        job = dict(job, template=mapped_templates[0], templates=mapped_templates)
    reference_guide = "" if semantic else runtime.references.prepare(
        job, skill, work, research=topic_research.stage(job) == "research", template_kinds=kinds,
        existing_motion=existing_motion,
        inline_entry=(job.get("mode") in {"dialog", "doc"} and phase in {None, "design", "produce"}
                      and not redo and not job.get("delivery")),
    )
    reference_guide = "\n\n".join(filter(None, (reference_guide, icon_guide)))
    return Workspace(job, work, skill, temporary, reference_guide, project_path, selected_templates)
