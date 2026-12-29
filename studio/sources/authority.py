"""Select PPT Master's required reads for the Studio route and phase."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class Batch:
    name: str
    when: str
    documents: tuple[str, ...]


ENTRY = ("SKILL.md", "workflows/routing.md")
QUICK = "workflows/profiles/quick-generate.md"
DEFAULT = "workflows/generate-pptx.md"
BEAUTIFY = "workflows/profiles/beautify-pptx.md"
IMAGE = "workflows/profiles/image-to-pptx.md"
NATIVE = "workflows/edit-native-pptx.md"
EXTRACT = "workflows/create-template.md"
OWNERSHIP = "references/artifact-ownership.md"
RESEARCH = "workflows/stages/topic-research.md"
TEMPLATE = "workflows/stages/apply-template-workspace.md"
ANIMATIONS = "references/animations.md"
CUSTOM_MOTION = "workflows/stages/customize-animations.md"
VIDEO = "references/video-design.md"
NOTES = "references/executor-notes.md"
AUDIO = "workflows/stages/generate-audio.md"
NATIVE_DATA = "references/native-data-interface.md"
DESIGN_SPEC = "templates/design_spec_reference.md"
SPEC_LOCK = "templates/spec_lock_reference.md"
CAPABILITIES = (
    "references/modes/_index.md",
    "references/visual-styles/_index.md",
    "references/image-renderings/_index.md",
    "templates/icons/README.md",
    "templates/charts/chart-vocabulary.md",
    "templates/tables/table-vocabulary.md",
)
PLAN_CORE = (
    "references/plan-core.md",
    "references/canvas-formats.md",
)
STRATEGY = ("references/strategist.md", *PLAN_CORE)
AUTHOR = (
    "references/executor-base.md",
    "references/shared-standards-core.md",
    "references/semantic-svg.md",
    "references/preset-shape-vocabulary.md",
)
GEOMETRY = ("references/native-shape-authoring.md", "references/svg-effects.md",
            "references/executor-structure.md", "references/topology-assembly.md")
EXHIBITS = ("references/executor-visualization.md", "references/executor-chart.md", "references/executor-table.md")
IMAGE_LAYOUT = ("references/executor-image.md", "references/image-layout-patterns.md")
REVIEW = ("workflows/stages/visual-review.md", "references/visual-review.md")
KINDS = {"brand": "品牌", "style": "风格", "layout": "版式", "deck": "成套"}
_VIDEO_PURPOSE = re.compile(
    r"\b(?:video|recorded|self-running|unattended|mp4)\b|录播|视频|自动播放|无人值守",
    re.I,
)
_EXPLICIT_VIDEO = re.compile(
    r"(?:生成|制作|导出|录制|交付|输出|转成|转换成).{0,12}(?:视频|录播|MP4)|"
    r"\b(?:create|export|deliver|produce|record|convert|make)\b.{0,25}\b(?:video|mp4)\b",
    re.I,
)
_NEGATED_VIDEO = re.compile(r"(?:不要|无需|禁止|不需要|不制作|不导出).{0,16}(?:视频|录播|MP4)|"
                           r"\b(?:no|not|without|never|don't)\b.{0,25}\b(?:video|mp4|recording)\b", re.I)
_DELIVERY_CONTEXT = re.compile(r"(?im)^\s*(?:-\s*)?(?:使用场景|delivery[_ ]context)\s*[:：]\s*(.+)$")
_LITERAL_SCRIPT = re.compile(r"逐字保留.{0,16}(?:讲稿|旁白)|(?:照读|逐字稿|旁白定稿)|"
                             r"\b(?:final|verbatim|literal)\s+(?:narration|speaker)\s+script\b", re.I)


def _video_delivery(job, options):
    explicit = options.get("deliveryContext") or job.get("deliveryContext")
    goal = job.get("goal") or ""
    confirmed = _DELIVERY_CONTEXT.findall(goal)
    context = explicit or (confirmed[-1] if confirmed else "")
    if context:
        return bool(_VIDEO_PURPOSE.search(context) and not _NEGATED_VIDEO.search(context))
    request = "\n".join(job.get(field) or "" for field in ("prompt", "titlePrompt"))
    return bool(_EXPLICIT_VIDEO.search(request) and not _NEGATED_VIDEO.search(request))


def _details(options, catalog):
    result = []
    for option, folder in (("narrativeMode", "modes"), ("visualStyle", "visual-styles")):
        value = options.get(option)
        if value in (None, "", "auto"):
            continue
        name = f"references/{folder}/{value}.md"
        if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", value) or name not in catalog:
            raise ValueError(f"PPT Master 制作选项没有对应的权威规范：{value}")
        result.append(name)
    return tuple(result)


def _finish(options, *, notes, custom):
    motion = (CUSTOM_MOTION,) if custom else ()
    narration = options.get("narrationAudio") is True
    return (
        *((NOTES,) if notes or narration else ()),
        *motion,
        *((AUDIO,) if narration else ()),
    )


def _extract_batches(job):
    # Without a supplied kind, classification belongs to the current agent.
    # Each child has a separate packet so the selected child is the only read.
    kind = job.get("templateKind")
    if kind is not None and kind not in KINDS:
        raise ValueError("无效的模板提取类别。")
    for child in ((kind,) if kind else KINDS):
        supporting = ("references/template-designer.md", "references/shared-standards-core.md",
                      "references/pptx-structure-interface.md") if child in {"layout", "deck"} else ()
        yield Batch(f"extract-{child}", f"仅在已选定「{KINDS[child]}」模板后，开始该子流程前",
                    (f"workflows/create-template/create-{child}.md", *supporting))


def select(job, catalog, *, research=False, template_kinds=(), existing_motion=False):
    """Describe read order. Dynamic decisions stay at their owning workflow trigger."""
    if job.get("exportSource"):
        return ()
    mode = job.get("mode") or "dialog"
    phase = job.get("agentPhase")
    opts = job.get("options") or {}
    redo = job.get("postprocess") or {}
    if redo and redo.get("action") != "redo":
        return ()
    review = REVIEW if opts.get("visualReview") is True else ()

    if mode == "extract" or mode == "template":
        return (
            Batch("entry", "任务开始前，先确定提取路线", (*ENTRY, EXTRACT, "scripts/docs/template-tools.md")),
            *_extract_batches(job),
        )
    if mode == "edit" or redo.get("native"):
        motion = (ANIMATIONS,) if opts.get("animations") in {"fade", "auto", "custom"} else ()
        data = (NATIVE_DATA,) if opts.get("nativeCharts") is True else ()
        audio = (AUDIO,) if opts.get("narrationAudio") is True and not redo else ()
        return (
            Batch("entry", "进入原生往返工作区前", (*ENTRY, NATIVE)),
            Batch("native-edit", "准备修改页面前", ("references/shared-standards-core.md", *motion, *data)),
            Batch("finish", "页面通过静态检查后", (*audio, *review)),
        )
    if redo:
        return (
            Batch("entry", "准备重做已交付页面前", (*ENTRY, *AUTHOR)),
            Batch("review", "修订页静态检查通过后", review),
        )
    if mode not in {"dialog", "doc", "beautify", "image"}:
        raise ValueError(f"PPT Master 无法为任务模式选择权威规范：{mode}")

    # The Studio goal turn is limited to the communication contract.
    # Detailed planning and downstream inputs start at the design turn.
    preservation = (BEAUTIFY,) if mode == "beautify" else ()
    if phase == "goal":
        return (Batch("goal", "核对沟通目标前", (*ENTRY, *preservation, *STRATEGY)),)
    if phase == "revise":
        return (
            Batch("entry", "检查当前交付并提出改稿方案前", (*ENTRY, *preservation, DEFAULT, OWNERSHIP)),
            Batch("research", "确需补全开放事实时，在拟定改稿方案前", (RESEARCH,) if research else ()),
        )

    quick = mode == "image" or not phase
    profile = (IMAGE,) if mode == "image" else preservation
    workflow = QUICK if quick else DEFAULT
    entry = Batch("entry", "进入本轮工作流前", (*ENTRY, *profile, workflow, OWNERSHIP))
    intake = Batch("research", "本轮发现必须查证的开放事实时，在定稿页纲前", (RESEARCH,) if research else ())
    templates = (
        TEMPLATE,
        *(("references/strategist-template.md",) if not quick else ()),
    ) if template_kinds else ()
    video = _video_delivery(job, opts) and mode != "image"
    literal_script = any(_LITERAL_SCRIPT.search(job.get(field) or "") for field in ("prompt", "goal", "titlePrompt"))
    video_reference = (VIDEO,) if (video or literal_script) and mode != "image" else ()
    planning = (
        *(PLAN_CORE if quick else STRATEGY),
        *(("references/strategist-image.md",) if not quick else ()),
        *CAPABILITIES,
        *templates,
        *video_reference,
        *_details(opts, catalog),
    )
    if phase == "design":
        return (entry, intake, Batch("plan", "整理逐页方案前", planning))

    structured = (
        "references/executor-structured.md", "references/pptx-structure-interface.md",
    ) if set(template_kinds) & {"layout", "deck"} else ()
    data = (NATIVE_DATA,) if opts.get("nativeCharts") is True else ()
    animation = opts.get("animations")
    custom = animation == "custom" or existing_motion or (quick and video and animation not in {"none", "fade"})
    motion = (ANIMATIONS,) if custom or animation == "auto" else ()
    notes = opts.get("speakerNotes", not quick) is True and mode != "image"
    needs_specs = not quick and not job.get("delivery")
    if job.get("delivery"):
        planning = (*templates, *video_reference)

    advanced = ()
    if not quick and mode in {"dialog", "doc"} and not job.get("delivery"):
        advanced = (
            Batch("geometry", "制作拓扑、原生预设或光影时，绘制该类页面前", GEOMETRY),
            Batch("exhibits", "制作图表或表格时，绘制该类页面前", EXHIBITS),
            Batch("image-layout", "制作图文混排时，绘制该类页面前", IMAGE_LAYOUT),
        )

    return (
        entry,
        intake,
        Batch("plan", "确认设计与逐页内容前", planning),
        Batch("write-design", "按已确认方案写设计规格前", (DESIGN_SPEC,) if needs_specs else ()),
        Batch("write-lock", "设计规格通过门禁后，写设计锁定前", (SPEC_LOCK,) if needs_specs else ()),
        Batch("author", "第一张 SVG 或改稿范围内第一张 SVG 前", (*AUTHOR, *structured, *data, *motion)),
        *advanced,
        Batch("finish", "相关页面通过静态门禁后，进入相应交付阶段时",
              (*review, *_finish(opts, notes=notes, custom=custom))),
    )
