#!/usr/bin/env python3
"""引擎适配层：把一次生成本身交给 dsh headless 跑，并把过程翻译成任务状态。

设计要点（为了以后能搬到服务器）：
- 命令通过环境变量覆盖：PPT_STUDIO_DSH（包装脚本路径）。
- 不写死本机绝对路径，全部相对 ROOT 解析。
- 进度来自**文件系统**（已落盘的 SVG 页数），不信模型自报。
"""
import json
import os
import re
import shlex
import shutil
import signal
import stat
import sys
import agent_timing
import config
import delivery
import drafts
import export_checkpoint
import materials
import preflight
import production
import reconstruction
import references
import web_sources
import subprocess
import tempfile
import threading
import time
import zipfile
from functools import lru_cache
from pathlib import Path
from types import MethodType
from urllib.parse import quote


from engine_core import events, isolation, prompts, runner, workspace

_runtime = sys.modules[__name__]


def _bind(function):
    """Bind an implementation to the live facade, including runtime overrides."""
    return MethodType(function, _runtime)


HERE = config.HERE
ROOT = config.ROOT
PM_ROOT = config.PM_ROOT
_paths = config.resolve_paths()
DSH = _paths.DSH_BIN
PROJECTS = _paths.PROJECTS_DIR
TEMPLATES = _paths.TEMPLATES_DIR
JOBS_DIR = _paths.JOBS_DIR
ENGINE_POLICIES_DIR = _paths.ENGINE_POLICIES_DIR
TASK_ENV = config.TASK_ENV
RUNNING = {}           # job_id -> (Popen, cancel_event)
DEFAULT_MODEL = "kimi"
# Both adapters lack medium. Keep thinking enabled without selecting high/max.
SERVER_REASONING_EFFORT = "low"
MODEL_SELECTIONS = {
    DEFAULT_MODEL: {"provider": "ark-agent-plan", "model": "kimi-k3.1-pro", "reasoningEffort": SERVER_REASONING_EFFORT},
    "deepseek": {"provider": "deepseek-official", "model": "deepseek-v4-pro", "reasoningEffort": SERVER_REASONING_EFFORT},
    "deepseek-flash": {"provider": "deepseek-official", "model": "deepseek-flash", "reasoningEffort": SERVER_REASONING_EFFORT},
}
VISION_MODELS = {"kimi", "deepseek-flash"}
RECOVERABLE_PROVIDER_ERRORS = {"EMPTY_RESPONSE", "QUOTA", "RATE_LIMIT", "SERVER", "STREAM_CLOSED", "TIMEOUT", "TRANSPORT"}
AUTHORING_HANDOFF = Path("tmp/studio-authoring-ready")
REVIEW_HANDOFF = Path("tmp/studio-visual-review-started")
VISUAL_REVIEW_IDLE_SECONDS = 180
REVIEW_FALLBACK_FINISH_SECONDS = 300
STUDIO_UI = (
    "浏览器界面、预览和用户确认由 PPT Studio 承载。使用工作流的聊天确认分支或本任务已取得的确认，"
    "不要启动 confirm_ui、spec_review 或 svg_editor 的本机服务，也不要等待本机网页操作。"
    "任务生命周期由 Studio 保存，无需为同一份交付另开长期目标。"
)
PPTX_DELIVERY = (
    '把最终的可编辑 PPTX 保存到指定项目的 exports/。如有多个版本，在 exports/studio-delivery.json '
    '记录主交付文件，格式为 {"pptx":"文件名.pptx"}，文件名与实际导出一致。'
)
IMAGE_DELIVERY = (
    "从项目 sources/ 中按所列顺序读取每个原件。原件用于比对；需要拆分拼图时按页序无损裁切。"
    "用已配置的参考图编辑服务执行 image_gen.py --reference-image，多页去字或独立图层编辑在单次命令中并发执行（如后台 `&` + `wait`），避免逐页串行等待。"
    "在 analysis/reconstruction_inventory.json 保留工作流的观察证据，并用 pages 数组记录页序。"
    '每项包含 page（从 1 开始）、source（sources/ 下的原件路径）、normalized（images/ 下的归一化图片路径）、'
    'source_bbox（按 EXIF 转正后的原图像素 [左,上,右,下]，右下为开区间）、pixel_size（[宽,高]）、'
    'sha256（归一化图片的文件哈希）及 unresolved（仍未解决的问题数组，交付前应为空）。'
    "用 analysis/ocr/<归一化图片文件名去掉后缀>.json 保存逐页审阅过的 OCR 数据。"
    "其中 page_image 使用项目相对路径，page_pixels 记录实际宽高；按工作流把可读文字做成可编辑文本。"
    "按清单顺序写入 svg_output/，文件名使用顺序号加下划线，例如 01_封面.svg、02_正文.svg。"
    "读图审阅优先使用长边 ≤1024px 的轻量预览图（例如 Studio 预生成的 analysis/previews/*.jpg 或同尺寸整页渲染对比图），保留原始高清图用于底图合成与 PPTX 导出。"
    "严格遵守效率与验收标准：静态检查以 `svg_quality_checker.py` 达到 `blocking: 0` 为准，不为 `WARN/advisory` 样式提示返工；"
    "整页渲染对照只排查 4 类可见缺陷（残字/明显涂抹穿帮、文字截断/遮挡、元素明显错位、字色反差不可读），禁止生成大量局部 `*_zoom` 放大切片反复微调 1～3px；"
    "文件未改动时不得重跑 `svg_quality_checker.py` 或 `image_layers.py check`。"
    "全稿通过静态检查后，调用 studio_render_review 获取原图与重建页并排对照，用 read_image 逐页查看，"
    "每次实质修改后重新渲染并查看改动页。只有整页对照通过后才用 studio_register_review 批量登记。"
    "随后立即执行最终检查并在同一条命令末尾运行 "
    f"`touch {AUTHORING_HANDOFF.as_posix()}` 结束本轮，由 Studio 执行原生 PPTX 导出和逐页验收。"
)


def available():
    return DSH.exists() and os.access(DSH, os.X_OK)


def isolation_status():
    return isolation.capability()


ROUTES = {
    "dialog":   "使用 skills/ppt-master 的 Generate PPTX（Quick 模式），根据本次需求制作，无需再确认。",
    "doc":      "使用 skills/ppt-master 的 Generate PPTX（Quick 模式），从给出的文档材料生成，不要向我确认。",
    "edit":     "使用 skills/ppt-master 的 Edit Native PPTX 流程：保留原 pptx 的设计，未改动的页逐字节保留，只修改我指定的页。",
    "beautify": "使用 skills/ppt-master 的 Beautify PPTX 的 Quick 分支，保持原文、页数与页序 1:1，只重新设计视觉，完成冻结内容核对。",
    "image":    "使用 skills/ppt-master 的 Image to PPTX 配置：把页面图片重建为分层可编辑的 PPTX。",
    "extract":  "使用 skills/ppt-master 的 Create Template 流程：从参考 pptx 提炼一套可复用模板工作区。",
    "template": "使用 skills/ppt-master 的 Create Template 流程：从参考 pptx 提炼一套可复用模板工作区。",
}


SCRIPT_ACTIONS = {
    "source_to_md.py": "converting",
    "apply_template.py": "template",
    "image_search.py": "image_search",
    "image_gen.py": "image_gen",
    "image_ocr.py": "ocr",
    "image_layers.py": "image_layers",
    "svg_quality_checker.py": "checking",
    "visual_review.py": "visual_review",
    "notes_to_audio.py": "narration",
    "svg_to_pptx.py": "exporting",
}
PYTHON_SCRIPT = re.compile(
    r"""(?:^|[\s/])python(?:3(?:\.\d+)?)?["']?\s+(?:-\w+\s+)*(?:"([^"]+\.py)"|'([^']+\.py)'|([^\s"';&|]+\.py))"""
)
WEB_REQUEST = re.compile(r"(?:^|[;&|\n])\s*(?:curl|wget)\s[^\n]*https?://", re.I)

PREPARATION_ACTIONS = {
    "agent_started":"整理需求与准备素材", "reading":"正在读取项目资料",
    "drafting":"正在构思和撰写逐页内容", "draft_received":"正在接收逐页草稿",
    "searching":"正在检索资料", "fetching":"正在读取网页资料",
    "converting":"正在转换参考资料", "template":"正在应用模板",
    "image_search":"正在检索配图", "image_gen":"正在生成配图", "outline":"正在整理提纲",
    "outline_ready":"正在准备幻灯片内容", "writing":"正在准备幻灯片内容",
    "research_ready":"正在整理制作规格", "template_ready":"正在整理制作规格",
    "draft_restored":"已恢复上次制作的页面",
    "designing":"正在绘制首批页面", "checking":"正在检查制作文件",
    "visual_review":"正在运行页面巡检", "image_review":"正在核对图片素材",
    "review_registered":"正在登记已审阅页面", "page_content":"正在提取当前页可见内容",
    "notes_synced":"正在核对逐页讲稿",
    "exporting":"正在导出 PPTX", "narration":"正在合成逐页旁白",
}


class JobCancellation(threading.Event):
    for_restart = False


_production_handoff = _bind(prompts._production_handoff)
_project_name = _bind(prompts._project_name)
_selected_templates = _bind(prompts._selected_templates)
_material_instruction = _bind(prompts._material_instruction)
_template_instruction = _bind(prompts._template_instruction)
_options_lines = _bind(prompts._options_lines)
_task_text = _bind(prompts._task_text)
_agent_task = _bind(prompts._agent_task)
_agent_history = _bind(prompts._agent_history)
_sanitize_proposal = _bind(prompts._sanitize_proposal)

_svg_version = _bind(events._svg_version)
_stable_preview = lru_cache(maxsize=512)(_bind(events._stable_preview))
_slide_snapshot = _bind(events._slide_snapshot)
_preparation_label = _bind(events._preparation_label)
_tool_activity = _bind(events._tool_activity)

_run_job_tool = _bind(runner._run_job_tool)
run = _bind(runner.run)
cancel = _bind(runner.cancel)

_prepare_new_project = _bind(workspace._prepare_new_project)
