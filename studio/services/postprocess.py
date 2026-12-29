"""Versioned slide refinements and browser-rendered delivery formats."""
import base64
import html
import io
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
import zipfile
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

from lxml import etree

import config
from engine_core.workspace import copy_directory, stage_skill
from engine_core import page_content, universal
from services import delivery
from services import original_deck
from services import production

SVG = "{http://www.w3.org/2000/svg}"
SIZE = re.compile(r"(\d+(?:\.\d+)?)(?:px)?")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
HEX_COLOR = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?")
NATIVE_EDIT_WORKSPACE = "native-edit"


def svg_tree(data):
    try:
        tree = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True))
    except etree.XMLSyntaxError as exc:
        raise ValueError("无法读取页面 SVG。") from exc
    doctype = (tree.getroottree().docinfo.doctype or "").strip()
    unsafe_doctype = bool(doctype and ("<!ENTITY" in doctype.upper() or "[" in doctype))
    if tree.tag != SVG + "svg" or unsafe_doctype:
        raise ValueError("页面 SVG 格式无效。")
    return tree


def text_runs(tree):
    return [node for node in tree.iter(SVG + "text", SVG + "tspan")
            if node.text and node.text.strip() and (node.tag == SVG + "text" or
                any(parent.tag == SVG + "text" for parent in node.iterancestors()))]


def inherited(node, attribute, default):
    for elem in (node, *node.iterancestors()):
        styles = dict(part.split(":", 1) for part in (elem.get("style") or "").split(";") if ":" in part)
        for key, value in styles.items():
            if key.strip() == attribute:
                return value.strip()
        if value := elem.get(attribute):
            return value
    return default


def _native_shape(node):
    for parent in node.iterancestors(SVG + "g"):
        if parent.get("data-pptx-object") != "shape":
            continue
        if ref := parent.get("data-pptx-source-ref"):
            return ref if ref.startswith("slide:") else None
        if parent.get("data-pptx-shape-scope") == "slide" and (shape := parent.get("data-pptx-shape-id")):
            return "slide:" + shape
        return None
    return None


def _editable_runs(tree, native):
    nodes = text_runs(tree)
    return [node for node in nodes if _native_shape(node)] if native else nodes


def editable_slide(path, visual_svg, *, native=False):
    tree = svg_tree(path.read_bytes())
    visual = svg_tree(visual_svg.encode())
    for node in list(visual.iter()):
        if not isinstance(node.tag, str):
            continue
        if etree.QName(node).namespace != SVG[1:-1] or etree.QName(node).localname.lower() in {
                "script", "foreignobject", "iframe", "style", "animate", "set"}:
            parent = node.getparent()
            if parent is not None:
                parent.remove(node)
    fields = []
    all_nodes = list(visual.iter(SVG + "text", SVG + "tspan"))
    for index, node in enumerate(_editable_runs(tree, native)):
        size = SIZE.fullmatch(inherited(node, "font-size", "16"))
        fill = inherited(node, "fill", "#000000")
        if HEX_COLOR.fullmatch(fill) and len(fill) == 4:
            fill = "#" + "".join(character * 2 for character in fill[1:])
        fields.append({"index": index, "text": node.text,
                       "size": float(size[1]) if size else None,
                       "color": fill if COLOR.fullmatch(fill) else None})
    # The visual SVG has the same text runs as the authoring SVG after image embedding.
    for node in all_nodes:
        node.attrib.pop("data-studio-text", None)
    for index, node in enumerate(_editable_runs(visual, native)):
        if index < len(fields):
            node.set("data-studio-text", str(index))
    return {"version": delivery.digest(path), "fields": fields,
            "svg": etree.tostring(visual, encoding="unicode")}


def edit_svg(path, updates, version, *, native=False):
    if delivery.digest(path) != version:
        raise ValueError("此页已更新，请重新打开预览后再编辑。")
    tree = svg_tree(path.read_bytes())
    nodes = _editable_runs(tree, native)
    if not isinstance(updates, list) or not 1 <= len(updates) <= len(nodes):
        raise ValueError("请选择并修改至少一个文本片段。")
    seen = set()
    for update in updates:
        if not isinstance(update, dict):
            raise ValueError("文本编辑参数无效。")
        index = update.get("index")
        if (type(index) is not int or not 0 <= index < len(nodes) or index in seen
                or not set(update) <= {"index", "text", "size", "color"} or len(update) < 2):
            raise ValueError("文本编辑参数无效。")
        seen.add(index)
        node = nodes[index]
        if "text" in update:
            text = update["text"]
            if (not isinstance(text, str) or not text.strip() or len(text) > 2000
                    or any(ord(char) < 32 for char in text)):
                raise ValueError("请输入 1 至 2000 字的单行文字。")
            node.text = text
        for key, attribute in (("size", "font-size"), ("color", "fill")):
            if key not in update:
                continue
            value = update[key]
            if key == "size":
                if type(value) not in {int, float} or not 1 <= value <= 500:
                    raise ValueError("字号须为 1 到 500 px。")
                value = f"{value:g}"
            elif not isinstance(value, str) or not COLOR.fullmatch(value):
                raise ValueError("颜色须为六位十六进制色值。")
            styles = [part for part in node.get("style", "").split(";")
                      if part and part.partition(":")[0].strip() != attribute]
            if styles:
                node.set("style", ";".join(styles))
            else:
                node.attrib.pop("style", None)
            node.set(attribute, value)
    return etree.tostring(tree, encoding="utf-8")


def map_native_updates(preview, authoring, updates):
    def indexed_groups(path):
        groups = defaultdict(list)
        for index, node in enumerate(_editable_runs(svg_tree(path.read_bytes()), True)):
            groups[_native_shape(node)].append((index, node.text))
        return groups

    flat, native = indexed_groups(preview), indexed_groups(authoring)
    positions = {}
    for shape, text in flat.items():
        matches = native[shape]
        if [value for _, value in text] == [value for _, value in matches]:
            positions.update((before, after) for (before, _), (after, _) in zip(text, matches))
    if any(update["index"] not in positions for update in updates):
        raise ValueError("所选文字无法与原稿中的同一文本框匹配，请刷新预览后重试。")
    return [{**update, "index":positions[update["index"]]} for update in updates]


def canvas(tree):
    try:
        if view_box := tree.get("viewBox"):
            values = [float(value) for value in re.split(r"[\s,]+", view_box.strip())]
        else:
            values = [0, 0, *(float(SIZE.fullmatch(tree.get(key, ""))[1]) for key in ("width", "height"))]
        if len(values) != 4 or not all(math.isfinite(v) for v in values) or not all(1 <= v <= 8000 for v in values[2:]):
            raise ValueError
        return tuple(values)
    except (TypeError, ValueError) as exc:
        raise ValueError("页面缺少可导出的 SVG 画布。") from exc


def replacement(source, candidate):
    prior, new = (svg_tree(path.read_bytes()) for path in (source, candidate))
    if canvas(prior) != canvas(new):
        raise ValueError("单页重做须沿用原画布。")
    if not delivery.svg_has_page_content(new):
        raise ValueError("重做页面没有可交付的幻灯片内容。")
    for node in new.iter():
        if not isinstance(node.tag, str):
            continue
        if etree.QName(node).localname.lower() in {"script", "foreignobject", "style", "iframe", "animate", "set"}:
            raise ValueError("重做页面包含不支持的 SVG 元素。")
        for key, value in node.attrib.items():
            attr = etree.QName(key).localname.lower()
            if attr.startswith("on") or (attr in {"href", "src"} and value.lstrip().lower().startswith(
                    ("javascript:", "vbscript:", "data:text/html"))):
                raise ValueError("重做页面包含不支持的交互属性。")
    return etree.tostring(new, encoding="utf-8")


def assets(folder):
    return {str(path.relative_to(folder)): delivery.digest(path)
            for path in folder.rglob("*") if path.is_file() and delivery.inside(path, folder)}


def copy_project(root, job, destination):
    previous = root / job["delivery"]["pptx"]
    source = previous.parent.parent
    if not delivery.inside(previous, root) or not previous.is_file():
        raise ValueError("原版交付已移除。")
    copy_directory(source, destination, excluded=("exports", "live_preview", ".preview", ".review",
                                                   ".studio.json", ".studio-delivery"))
    (destination / "exports").mkdir()
    return previous


def _has_slide_audio(project, slides):
    audio_dir = project / "audio"
    if not audio_dir.is_dir():
        return False
    stems = {slide.stem for slide in slides}
    for item in audio_dir.iterdir():
        if item.is_file() and item.suffix.lower() in {".mp3", ".wav", ".m4a"} and item.stem in stems:
            return True
    return False


def reexport(job, project, python, scripts, run_tool, *, force_quick=False, runtime=None):
    options = dict(job.get("options") or {})
    if universal.read_previous(project):
        options.setdefault("nativeCharts", True)
    slides = delivery.preview_pages(project / "svg_output")
    existing_notes = bool(slides) and all((project / "notes" / f"{p.stem}.md").is_file() for p in slides)
    if not existing_notes and not (project / "notes/total.md").is_file():
        options["speakerNotes"] = False
    if job.get("retainsNarration"):
        options["narrationAudio"] = False
    options["visualReview"] = False
    reuse_audio = bool(job.get("retainsNarration", False)) and _has_slide_audio(project, slides)
    profile = "quick" if (force_quick or not (project / "spec_lock.md").is_file()) else "standard"
    return production.finish({**job, "options":options, "profile":profile},
                             project, scripts, python, run_tool, keep_split_notes=existing_notes,
                             reuse_audio=reuse_audio, runtime=runtime)


def prepare_native_page(source, workspace, page, python, scripts, run_tool):
    run_tool([str(python), str(scripts / "pptx_to_svg.py"), str(source), "-o", str(workspace),
              "--inheritance-mode", "both", "--roundtrip", "--keep-hidden"], "checking")
    slides = delivery.preview_pages(workspace / "authoring-svg-flat")
    if not 0 <= page < len(slides):
        raise ValueError("原稿页序与预览不一致。")
    return slides[page]


def export_native_page(source, project, workspace, preview, page, python, scripts, run_tool):
    run_tool([str(python), str(scripts / "svg_quality_checker.py"), str(workspace), "--roundtrip", "--json"], "checking")
    output = project / "exports" / f"{project.name}.pptx"
    run_tool([str(python), str(scripts / "svg_to_pptx.py"), str(workspace), "--roundtrip", "--native-charts-and-tables",
              "-o", str(output)], "exporting")
    original_deck.verify_untouched_slides(source, output, page)
    readback = workspace.parent / "native-readback"
    run_tool([str(python), str(scripts / "pptx_to_svg.py"), str(output), "-o", str(readback),
              "--embed-images", "--inheritance-mode", "flat", "--keep-hidden"], "checking")
    slides = delivery.preview_pages(readback / "svg")
    if len(slides) != len(list((project / "svg_output").glob("*.svg"))):
        raise ValueError("精修成品的页数与原稿预览不一致。")
    if not delivery.is_svg_page(slides[page]):
        raise ValueError("精修页面导回预览后没有可交付的幻灯片内容。")
    shutil.copyfile(slides[page], preview)
    return output


def add_narration(source, project, scratch, python, scripts, run_tool):
    imported = scratch / "narration"
    run_tool([str(python), str(scripts / "pptx_to_svg.py"), str(source), "-o", str(imported),
              "--inheritance-mode", "both", "--roundtrip", "--keep-hidden"], "checking")
    pages = delivery.preview_pages(imported / "authoring-svg-flat")
    slides = delivery.preview_pages(project / "svg_output")
    if len(pages) != len(slides):
        raise ValueError("原稿页序与预览不一致。")
    notes = imported / "notes"
    notes.mkdir(exist_ok=True)
    archived = project / "notes"
    archived.mkdir(exist_ok=True)
    speech = []
    for index, (page, slide) in enumerate(zip(pages, slides), 1):
        original_note = archived / f"{slide.stem}.md"
        native_note = notes / f"{page.stem}.md"
        candidates = [note.read_text(encoding="utf-8", errors="replace").strip() for note in (original_note, native_note)
                      if note.is_file()]
        text = next((value for value in candidates if value), "")
        if not text:
            node = svg_tree(slide.read_bytes())
            lines = [" ".join("".join(elem.itertext()).split()) for elem in node.iter(SVG + "text")]
            text = "。".join(dict.fromkeys(line for line in lines if line)) or f"第 {index} 页。"
        native_note.write_text(text + "\n", encoding="utf-8")
        if not candidates or not candidates[0]:
            original_note.write_text(text + "\n", encoding="utf-8")
        speech.append(text)
    voice = production._quick_narration_voice({}, project, "\n".join(speech))
    tts_args = ["--voice", voice]
    delays = (1.5, 3.5)
    for attempt in range(len(delays) + 1):
        try:
            run_tool([str(python), str(scripts / "notes_to_audio.py"), str(imported), *tts_args], "narration")
            break
        except (production.ToolFailure, ValueError) as exc:
            out = getattr(exc, "output", "") or str(exc)
            if any(hint in out.lower() for hint in production._SUBTITLE_LIMIT_HINTS) and "--subtitle-max-chars" not in tts_args:
                tts_args = [*tts_args, "--subtitle-max-chars", "80"]
            if attempt >= len(delays):
                raise
            time.sleep(delays[attempt])
    output = project / "exports" / (source.stem.removesuffix("_narrated") + "_narrated.pptx")
    run_tool([str(python), str(scripts / "svg_to_pptx.py"), str(imported), "--roundtrip",
              "--narration-audio-dir", str(imported / "audio"), "-o", str(output)], "exporting")
    delivery.verify_requested_media(output, speaker_notes=True, narration=True)
    # Keep the silent version as a download option and retain narration for future text edits.
    silent = project / "exports" / source.name
    if silent != output:
        shutil.copy2(source, silent)
    audio = project / "audio"
    if audio.exists():
        shutil.rmtree(audio)
    audio.mkdir()
    for page, slide in zip(pages, slides):
        for track in (imported / "audio").glob(f"{page.stem}.*"):
            if track.suffix.lower() in {".mp3", ".wav", ".m4a", ".srt"}:
                shutil.copy2(track, audio / f"{slide.stem}{track.suffix.lower()}")
    return output


def run_local(job, emit, cancelled, root, jobs, pm, runner):
    work = jobs / job["id"] / "run"
    work.mkdir(parents=True, exist_ok=True)
    project = work / "projects" / job["workspace"]
    skill = work / "skills/ppt-master"
    scripts = skill / "scripts"
    python = config.python_executable(pm)
    started = time.time()
    activity = [{"code":"starting", "at":started}]
    marks = {"starting": started}
    mini_runtime = SimpleNamespace(HERE=config.HERE, PM_ROOT=pm)

    def run_tool(command, event, **kwargs):
        now = time.time()
        activity.append({"code":event, "at":now})
        marks.setdefault(event, now)
        labels = {"checking":"正在检查页面", "narration":"正在合成逐页旁白", "exporting":"正在封装 PPTX"}
        emit({"state":"exporting", "stage":labels[event], "activity":list(activity[-12:]), "milestones":dict(marks)})
        env = {key: value for key, value in config.load_environment().items() if key in config.TASK_ENV}
        env["PPT_MASTER_DISABLE_LOCAL_UI"] = "1"
        log_path = work.parent / "engine.log"
        before_size = log_path.stat().st_size if log_path.is_file() else 0
        rc = runner(job["id"], cancelled, command, work, env, log_path,
                    timeout=kwargs.get("limit") or 300)
        if rc:
            captured = ""
            try:
                if log_path.is_file():
                    with log_path.open("rb") as lf:
                        end_size = lf.seek(0, os.SEEK_END)
                        new_len = max(0, end_size - before_size)
                        start = before_size if new_len <= 65536 else end_size - 65536
                        lf.seek(start)
                        captured = lf.read(65536).decode("utf-8", errors="replace")
            except OSError:
                pass
            tool_name = Path(command[1]).name if len(command) > 1 else Path(command[0]).name
            raise production.ToolFailure(f"{labels[event]}失败，请查看任务日志。", tool=tool_name, code=rc, output=captured)

    try:
        original = copy_project(root, job, project)
        stage_skill(pm / "skills/ppt-master", skill)
        source = work / ".studio-inputs" / original.name
        source.parent.mkdir()
        shutil.copyfile(original, source)
        task = job["postprocess"]
        if task["action"] == "text":
            slide = project / "svg_output" / task["slide"]
            if not delivery.inside(slide, project):
                raise ValueError("编辑页面不属于本次工作区。")
            edited = edit_svg(slide, task["updates"], task["version"], native=bool(task.get("native")))
            if task.get("native"):
                workspace = work / NATIVE_EDIT_WORKSPACE
                page = task["page"]
                native = prepare_native_page(source, workspace, page, python, scripts, run_tool)
                updates = map_native_updates(slide, native, task["updates"])
                native.write_bytes(edit_svg(native, updates, delivery.digest(native), native=True))
                output = export_native_page(source, project, workspace, slide, page, python, scripts, run_tool)
            else:
                slide.write_bytes(edited)
                output = reexport(job, project, python, scripts, run_tool, runtime=mini_runtime)
            delivery.verify_requested_media(output, narration=job.get("retainsNarration", False))
        elif task["action"] == "visual_edit":
            from services import visual_editor

            pid = (job.get("delivery") or {}).get("project") or job.get("project") or ""
            page_plan = task["pagePlan"]
            slide_ops = task["slideOps"]
            if task.get("native"):
                workspace = work / NATIVE_EDIT_WORKSPACE
                output = visual_editor.apply_visual_edit_native(
                    source, project, workspace, page_plan, slide_ops,
                    jobs_dir=jobs, pid=pid, python=python, scripts_dir=scripts, run_tool=run_tool,
                )
            else:
                visual_editor.apply_visual_edit_standard(
                    project, page_plan, slide_ops,
                    jobs_dir=jobs, pid=pid, scripts_dir=scripts,
                )
                output = reexport(job, project, python, scripts, run_tool, force_quick=True, runtime=mini_runtime)
            slides_after = delivery.preview_pages(project / "svg_output")
            has_audio = bool(job.get("retainsNarration", False)) and _has_slide_audio(project, slides_after)
            delivery.verify_requested_media(output, narration=has_audio)
        else:
            output = add_narration(source, project, work, python, scripts, run_tool)
        if cancelled.is_set():
            raise InterruptedError
        try:
            page_content.refresh(project)
        except Exception as exc:
            logging.warning("Non-fatal page_content.refresh error in postprocess: %s", exc)
        record = delivery.presentation(root, job["workspace"], delivery._public_ref(output, root), project.parent)
        patch = {"state":"done", "stage":"交付待发布", "staged":True, "hashes":record["hashes"],
                 "artifacts":{"pptx":record["pptx"]}, "milestones":marks}
        delivery.prepared_result(jobs, job["id"], patch)
        emit(patch)
    except InterruptedError:
        emit({"state":"cancelled", "stage":"已取消"})
    except subprocess.TimeoutExpired:
        emit({"state":"failed", "stage":"超时", "error":{"code":"timeout", "message":"后处理超时，请重试。"}})
    except Exception as exc:
        emit({"state":"failed", "stage":"后处理未完成", "error":{"code":"no_artifact", "message":str(exc)}})


def render_format(svg_pages, kind):
    if not svg_pages:
        raise ValueError("没有可导出的幻灯片页面。")
    boxes = [canvas(svg_tree(svg.encode())) for svg in svg_pages]
    width, height = boxes[0][2:]
    if any(not (math.isclose(box[2], width, rel_tol=0.01) and math.isclose(box[3], height, rel_tol=0.01))
           for box in boxes):
        raise ValueError("导出要求所有页面尺寸一致。")
    with tempfile.TemporaryDirectory(prefix="studio-export-") as scratch_str:
        scratch = Path(scratch_str)
        slide_names = []
        for idx, svg in enumerate(svg_pages, 1):
            name = f"slide-{idx:03d}.svg"
            (scratch / name).write_text(svg, encoding="utf-8")
            slide_names.append(name)
        output_file = scratch / ("deck.pdf" if kind == "pdf" else "deck.zip")
        spec_file = scratch / "spec.json"
        spec_file.write_text(json.dumps({
            "width": width,
            "height": height,
            "kind": kind,
            "slides": slide_names,
            "output": str(output_file),
        }), encoding="utf-8")
        browser_cache = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
        if not browser_cache:
            browser_cache = str(Path.home() / ("Library/Caches/ms-playwright" if os.uname().sysname == "Darwin"
                                               else ".cache/ms-playwright"))
        passthrough = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "FONTCONFIG_PATH", "FONTCONFIG_FILE",
                       "XDG_DATA_DIRS", "PLAYWRIGHT_NODEJS_PATH")
        env = {key: os.environ[key] for key in passthrough if key in os.environ}
        env.update(TMPDIR=str(scratch), HOME=str(scratch), XDG_CACHE_HOME=str(scratch),
                   PLAYWRIGHT_BROWSERS_PATH=os.path.abspath(browser_cache) if browser_cache != "0" else "0")
        renderer = config.HERE / "engine_core/render_export.py"
        timeout = max(120, len(svg_pages) * 15)
        proc = subprocess.Popen(
            [str(config.python_executable(config.PM_ROOT)), str(renderer), str(spec_file)],
            cwd=scratch, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        )
        try:
            _, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise ValueError(f"导出渲染超时（{timeout}s），请稍后重试。") from exc
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            raise
        if proc.returncode or not output_file.is_file():
            detail = (stderr.strip().splitlines() or ["导出渲染失败。"])[-1][:300]
            raise ValueError(detail)
        return output_file.read_bytes()
