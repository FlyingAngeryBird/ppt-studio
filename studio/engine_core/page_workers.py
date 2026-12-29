"""Run bounded fresh authoring sessions and accept only their assigned SVG slots."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from engine_core import editorial, fidelity, isolation, page_content, workspace

ANCHORS = "tmp/studio-anchors-ready"
SLOT = re.compile(r"^(\d{2})_[^/]+\.svg$")
WORKERS = 2
PAGES_PER_WORKER = 2


def roster(job):
    outline = job.get("qualityOutline") or []
    count = job.get("targetPages") or len(outline)
    if (editorial.enabled(job) and not job.get("exportSource") and type(count) is int and 6 <= count <= 60
            and [row.get("page") for row in outline] == list(range(1, count + 1))):
        return outline
    return []


def anchors(project):
    if project is None:
        return []
    names = sorted((project / "svg_output").glob("*.svg"))
    if len(names) != 2 or any(not path.name.startswith(f"{i:02}_") for i, path in enumerate(names, 1)):
        return []
    try:
        for name in ("design_spec.md", "spec_lock.md"):
            if not fidelity._read(project, name).strip():
                return []
        for page in names:
            if not page_content.parse_page(page.name, fidelity._read(project, Path("svg_output") / page.name))["text"]:
                return []
    except (OSError, ValueError):
        return []
    return names


def _copy_inputs(parent, child, project):
    for name in ("skills", ".studio-inputs"):
        source = parent / name
        if source.is_dir():
            workspace.copy_directory(source, child / name, excluded={"__pycache__"})
    (child / "AGENTS.md").write_text(
        "# PPT Studio 制页\n\n"
        "当前任务只执行 PPT Master 的 SVG 制页阶段。上游归属已在父任务副本验证。"
        "沿用其标准制作的设计规格、执行锁及共享资源。只绘制任务分配的 SVG 页码。"
        "各页使用原生可编辑对象，按内容读取相应的权威原文批次。"
        "全稿门禁、备注、动画、视觉巡检和导出由主会话执行。\n", encoding="utf-8",
    )
    rel = project.relative_to(parent)
    (child / rel).parent.mkdir()
    workspace.copy_directory(project, child / rel,
                             excluded=workspace._PROJECT_CACHES | {"validation", "analysis", "notes", "svg_final"})
    (child / "tmp").mkdir()
    references = parent / "tmp/reference-batches"
    if references.is_dir():
        workspace.copy_directory(references, child / "tmp/reference-batches")
    home = child / "tmp/.dsh-home"
    home.mkdir()
    for name in ("cordis.patch.yml", "profiles/headless/cordis.patch.yml", "profiles/headless/cordis.yml",
                 "profiles/headless/package.json"):
        source = parent / "tmp/.dsh-home" / name
        if source.is_file():
            target = home / name
            target.parent.mkdir(parents=True, exist_ok=True)
            workspace._copy_file(source, target)


def _worker_prompt(project, anchors, rows):
    return (
        "你负责已定稿方案中的指定 SVG 页面。只写下列页码的新 SVG，"
        "命名为两位页码_标题.svg，写入现有 svg_output/。保留锚点、共享资源与规格。"
        "以当前 spec_lock.md、design_spec.md、锚点、项目 sources/ 为准，写清机制与证据。"
        "先读取 tmp/reference-batches/author-*，按构图选读 geometry-*、exhibits-*、image-layout-*，"
        "连同对应原型与脚本；涉及表格也可参考 .studio-inputs/table_patterns.md。保持原生可编辑，勿创建新图片。"
        "不得产出讲稿、导出、创建其他页或改写已有文件。写完即结束。"
        f"\n项目目录 {project.as_posix()}。锚点页 {'、'.join(anchors)}。\n"
        + json.dumps(rows, ensure_ascii=False)
    )


def render_batch(rows, *, parent, project, command, env, python, resources, deadline, cancelled, anchor_names):
    """Workers share the parent route and budget but get independent kernel sandboxes."""
    if cancelled.is_set() or time.monotonic() >= deadline:
        return {}
    with tempfile.TemporaryDirectory(prefix="page-worker-", dir=parent.parent) as folder:
        child = Path(folder)
        _copy_inputs(parent, child, project)

        child_real = child.resolve()
        parent_prefixes = tuple(dict.fromkeys((str(parent), str(parent.resolve()))))

        def rebase(value):
            for prefix in parent_prefixes:
                if value == prefix:
                    return str(child_real)
                if value.startswith(prefix + "/"):
                    return str(child_real) + value[len(prefix):]
            return value

        patch = [entry for entry in json.loads((parent / ".studio-runtime.json").read_text())
                 if entry.get("id") != "tool-web"]
        patch.append({"id": "tool-web", "disabled": True})
        removed = {"studio-fidelity", "studio-topic-research", "studio-image-provider", "studio-review-budget"}
        for entry in patch:
            if "insert" in entry:
                entry["insert"] = [dict(item, name=rebase(item["name"])) for item in entry["insert"]
                                   if item.get("id") not in removed]
        (child / ".studio-runtime.json").write_text(json.dumps(patch), encoding="utf-8")
        run_env = {key: rebase(value) for key, value in env.items()
                   if not key.startswith(("STUDIO_FIDELITY", "STUDIO_EDITORIAL", "STUDIO_IMAGE", "STUDIO_REVIEW"))}
        if cancelled.is_set() or time.monotonic() >= deadline:
            return {}
        proc = isolation.spawn([*map(rebase, command), "-"], child, run_env, python=python,
                               extra_read=[item for item in resources if not item.is_relative_to(parent)],
                               agent=True, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               encoding="utf-8")
        try:
            prompt = _worker_prompt(project.relative_to(parent), anchor_names, rows)
            while not cancelled.is_set() and deadline > time.monotonic():
                try:
                    proc.communicate(prompt, timeout=min(1, max(.01, deadline - time.monotonic())))
                    break
                except subprocess.TimeoutExpired:
                    prompt = None
        finally:
            isolation.terminate(proc)

        # A timed-out worker can still have completed an earlier assigned SVG;
        # parsing and the parent gates decide whether it can be reused.
        if cancelled.is_set():
            return {}
        output = {}
        relative = project.relative_to(parent) / "svg_output"
        allowed = {row["page"] for row in rows}
        duplicates = set()
        for item in sorted((child / relative).glob("*.svg")):
            match = SLOT.fullmatch(item.name)
            if match and (index := int(match[1])) in allowed:
                if index in output or index in duplicates:
                    output.pop(index, None)
                    duplicates.add(index)
                    continue
                try:
                    raw = fidelity._read(child, relative / item.name, 4 * 1024 * 1024)
                    if not page_content.parse_page(item.name, raw)["text"]:
                        continue
                except (OSError, ValueError):
                    continue
                output[index] = (item.name, raw)
        return output


def dispatch(outline, *, parent, project, command, env, python, resources, deadline, cancelled, early_check, on_merge):
    initial = anchors(project)
    if not initial:
        return []
    merged = []
    for wave_index, wave in enumerate((outline[2:5], outline[5:])):
        batches = [wave[i:i + PAGES_PER_WORKER] for i in range(0, len(wave), PAGES_PER_WORKER)]
        if not batches or cancelled.is_set():
            break
        until = min(deadline - 180, time.monotonic() + 420)
        if until <= time.monotonic():
            break
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = [pool.submit(render_batch, batch, parent=parent, project=project,
                                   command=command, env=env, python=python, resources=resources, deadline=until,
                                   cancelled=cancelled, anchor_names=[path.name for path in initial]) for batch in batches]
            for future in as_completed(futures):
                try:
                    pages = future.result()
                    if cancelled.is_set():
                        break
                    for index, (name, raw) in pages.items():
                        fidelity._write(project, Path("svg_output") / name, raw)
                        merged.append(index)
                    if pages:
                        on_merge()
                except (OSError, ValueError, subprocess.SubprocessError):
                    # The parent session completes failed slots in the ordinary serial route.
                    continue
        if wave_index == 0 and not set(range(3, 6)).issubset(merged):
            break
        if wave_index == 0 and len(outline) > 6 and not early_check():
            break
    return sorted(merged)
