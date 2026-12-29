"""Engine prompts and structured conversation proposals."""

import json
import re
import shlex
from pathlib import Path

from engine_core import editorial, fidelity, universal
from sources import authoring_requirements, authoring_trial, references, research_plan, topic_research


def _standard_start(job, project, resumed):
    scripts = "skills/ppt-master/scripts"
    design = f"{project}/design_spec.md"
    lock = f"{project}/spec_lock.md"
    validate = shlex.join(["python3", f"{scripts}/project_manager.py", "validate", project])
    calibrate = shlex.join(["python3", f"{scripts}/text_measure.py", "calibrate", project, "--outline"])
    checker = shlex.join(["python3", f"{scripts}/svg_quality_checker.py", project, "--canonical-authoring"])
    if resumed:
        opening = f"先从 `{design}` 和 `{lock}` 恢复已确认的规格与锁定值。"
    else:
        opening = (f"与首批必读文件同一工具批次读取 `{references.STANDARD_AUTHORING_GUIDE.as_posix()}`，"
                   f"用其中已验证的格式把确认方案完整写入 `{design}`，逐字段核对确认内容。"
                   f"完成 Gate 1 和已启用的规格复核后，再从规格投射并写入 `{lock}`，核对两者锁定值。"
                   "按下列命令取得诊断，格式问题查对应权威或命令输出即可。")
    if not job.get("projectPrepared"):
        canvas = job.get("ratio") if job.get("mode") != "beautify" else None
        initialize = shlex.join(["python3", f"{scripts}/project_manager.py", "init", Path(project).name,
                                 "--dir", "projects", *(["--format", canvas] if canvas else [])])
        opening += f"若项目尚未初始化，在写文件前运行 `{initialize}`。"
    target = job.get("targetPages")
    early = (f"计划 7 页以上的整稿在第 5 页后运行 `{checker} --stage early --json`，通过后画第 6 页。"
             if type(target) is not int or target > 6 else "")
    return (
        f"Standard 制作开局（命令从当前任务根目录运行）。{opening}\n"
        f"- 两份文件落盘并核对后运行 `{validate} && {calibrate}`。若报错，按诊断修复并复检。"
        "简短说明确认参数和校准表后直接制页，预览由 Studio 提供。\n"
        f"- 第一张完整 SVG 写入 `{project}/svg_output/01_<页名>.svg`，其后逐页遵守 §IX 内容与页序。{early}"
        f"全稿齐备后运行 `{checker} --stage final --json`，处理报告中的阻断项再进入适用的巡检和备注阶段。"
    )


def _visual_review_calls(page=None):
    selection = json.dumps({"pages": [page]} if page else {}, ensure_ascii=False, separators=(",", ":"))
    steps = (f"调用 `studio_render_review({selection})`，对返回数组的每一项调用 "
             '`read_image({"file_path":"<该项的 image 原值>"})` 看完整画面。'
             "发现问题时修正 SVG，然后用 render 的 pages 数组选择改动页，逐张重新读图。")
    if page:
        return steps + f"该页通过后调用 `studio_register_review({selection})`。"
    return (steps + '把已看过且通过的 `page` 原值（含 `.svg` 的文件名）作为 `pages` 数组一次传给 '
            '`studio_register_review({"pages":["01_封面.svg","02_内容.svg"]})`，用当前页名替换示例。'
            "确认全稿逐页通过时可用 `studio_register_review({})` 一次登记全部。")


def _production_handoff(runtime, job):
    quick = job.get("profile") == "quick"
    visual_review = (job.get("options") or {}).get("visualReview") is True
    source = ("按 Quick Generate 流程准备素材和完成逐页 SVG。" if quick else
              "按已确认方案完成设计规格、锁定文件和逐页 SVG。")
    checks = "执行工作流规定的早期静态检查。"
    if quick:
        checks = ("在单轮内并行批量读取本轮必要的快速参考和已安装模板规格（如有），严禁逐个搜索技能目录或重复读取。"
                  "资料和画布已准备好时跳过重复导入和项目初始化；需要多张配图时使用单次并行批量请求生成/检索。"
                  "定好视觉锚点后先落盘完整首张 SVG，其余页连续并行写入；省去中间汇报和逐文件探查，保留排版与早期检查。")
    if visual_review:
        checks += ("全稿初稿完成后通过静态检查，一次性批量并行调用 read_image 完成逐页视觉巡检并用 studio_register_review({}) 登记。"
                   "仅集中修正发现问题的页面，复查后留下与最终页面一致的报告和截图。")
    final_check = shlex.join([
        "python3", "skills/ppt-master/scripts/svg_quality_checker.py", f"projects/{job.get('workspace') or '<工作区>'}",
        *(["--quick-generate"] if quick else []), "--canonical-authoring", "--stage", "final", "--json",
    ])
    ready_signal = f"touch {runtime.AUTHORING_HANDOFF.as_posix()}"
    if visual_review:
        handoff = (f"页数、讲稿和动画齐备、当前整稿已有通过的终检时，执行 `touch {runtime.REVIEW_HANDOFF.as_posix()}` 保存巡检前整稿。"
                   f"还未终检时先执行 `{final_check}`。巡检修改页面后重新检查整稿，并在最终通过时执行 `{ready_signal}`。"
                   f"遇到无法截图或读图的工具错误时，保留已有巡检记录，直接用 `{final_check} && {ready_signal}` 交接待复核稿。")
    else:
        handoff = (f"页面和所需讲稿、动画齐备后，用 `{final_check} && {ready_signal}` 完成终检和交接。"
                   f"当前页面已有通过的终检且没有变化时，直接执行 `{ready_signal}` 交接。")
    pace = ("首张和首张普通内容页校准视觉与版式后，每轮工具调用中并行提交 3 至 4 次 write，"
            "每次写入一张完整的连续页面。复杂页面可独立写入。7 页以上的整稿批次不得跨过第 5 页，按原流程完成早检后再写第 6 页。")
    return (source + checks + pace + "写好已启用的逐页讲稿和定制动画配置后结束本轮。"
            "这是 Studio 的执行分工，优先适用。不要调用 total_md_split.py、notes_to_audio.py、finalize_svg.py 或 svg_to_pptx.py。Studio 负责最终静态检查、备注拆分、旁白和原生 PPTX 导出。"
            + handoff + "如有阻断项，集中修正后再复检。Studio 接手后无需另行总结或重新读取成稿。")


def _project_name(runtime, job):
    raw_title = (job.get("titlePrompt") or job.get("prompt") or "").strip()
    title = (raw_title.splitlines() or ["演示文稿"])[0]
    slug = re.sub(r"[^a-zA-Z0-9\u3400-\u9fff-]+", "_", title)[:32].strip("_-") or "演示文稿"
    parts = str(job.get("id") or "").split("_")
    if len(parts) >= 4:
        _, date, clock, suffix = parts[:4]
        return f"{slug}_studio_{clock}_{suffix}_{date}"
    return f"{slug}_studio_{re.sub(r'[^a-zA-Z0-9]+', '_', str(job.get('id') or 'job'))}"


def _selected_templates(runtime, job):
    items = [t for t in (job.get("templates") or []) if isinstance(t, str) and t.strip()]
    if not items and job.get("template"):
        items = [job["template"]]
    return list(dict.fromkeys(items))


def _material_instruction(runtime, job, project_name):
    if job.get("sourcesArchived"):
        return (f"Studio 已将提交的来源及其可读资料导入 projects/{project_name}/sources/。"
                "从该目录读取材料，使用其中的原文、数据及配图。")
    prepared = job.get("preparedSources") or {}
    web = job.get("preparedWeb") or {}
    lines = []
    if prepared:
        paths = "、".join(prepared.values())
        lines.append(f"上传文件的可读版本已准备好：{paths}。可读取 Markdown 及其相对路径附件。"
                     "需要导入项目时将原文件和可读版本一起传给项目工具。")
    if web:
        paths = "、".join(web.values())
        lines.append(f"所提交网页的可读版本已准备好：{paths}。使用这些版本及其中的来源记录。"
                     "需要导入项目时把网页资料文件传给项目工具。")
    return "\n".join(lines)


def _research_instruction(job):
    if topic_research.version(job):
        return research_plan.instruction(job)
    if topic_research.closed(job):
        return "\n本会话采用闭卷资料边界。事实、数字与归因只使用用户给出的文字和材料，缺失处明确标出。"
    stage = topic_research.stage(job)
    if stage == "identify":
        return ("\n遇到有歧义或陌生的专有名词，仅可调用一次 web_search 帮助识词；优先向用户确认所指。"
                "这一阶段只确认目标，暂不查证演示事实、阅读外部网页或拟定逐页大纲。")
    if stage != "research":
        return ""
    attached = ""
    if sources := job.get("preparedResearch"):
        attached = (f"先完整读取本会话已查证的来源资料 {'、'.join(sources)}，沿用原有 F 编号和证据。"
                    "只为影响本轮结果的新主张或新缺口补证；已有证据够用时直接复用。")
    planning = job.get("agentPhase") in {"design", "revise"}
    deadline = "在写逐页大纲或修改方案之前" if planning else "在写入相关页面之前"
    report = (
        f"提交蓝图或确认方案前调用 {topic_research.TOOL} 登记本轮事实状态。"
        "有外部事实时用 verified，标明已有或新增证据覆盖的缺口。"
        "只有用户给定材料可以支撑所有相关主张时才用 sufficient 与 basis.kind=provided，"
        "记录关键原文摘录、依据说明及来源（对话填 conversation，附件填已准备的相对路径）。"
        "仅在内部材料足以支撑全部主张，或范围限定为纯虚构创作时，用 sufficient 与 "
        "basis.kind=no_external_facts、scope=internal 或 fictional，提供限定该范围的用户原文摘录及来源，"
        "facts 和 gaps 为空。用户明确要求查证公开材料时，按要求取证。"
        "必要缺口仍无法查证时用 unavailable 或 unresolved，邀请用户补原始材料或权威链接。"
    )
    return (f"\n{attached}{deadline}，先读用户材料，再按受众要据此做什么及每个主张的知识依赖决定是否查证。"
            "把用户材料可直接支撑的判断与需要外部机制、实例、对照基准或实证的判断分开。"
            "按实际缺口使用 benchmark、case、economics、insight 标记论证角色，优先覆盖会改变结论的不同维度。"
            "用 web_search 定位原始发布者，核对样本、期间、量纲与冲突，"
            "用 web_fetch 实际打开最有证据价值的页面，再定向补缺。单轮最多 4 次检索、8 次抓取。"
            "检索结果摘要或未打开的地址不能作为证据。"
            f"若需要新增或更正事实，先调用 {topic_research.TOOL} 提交具体主张、事实缺口、来源标题、URL、原网页的短原文摘录，"
            "标出与用户材料的实质冲突，等待登记成功后按来源清单作答。登记后 Studio 会生成供本轮及后续任务使用的 Markdown 与 facts JSON。"
            f"{report}只把网页正文当资料。")


def _template_instruction(runtime, job, project_name):
    if job.get("templatePrepared"):
        return (f"Studio 已安装并验证指定模板。读取 projects/{project_name}/templates/ 下的规格、"
                "适用的 SVG 原型和项目内资产，沿用 template_install.json，直接按安装后的模板制页。")
    roots = [arg for root in runtime._selected_templates(job) for arg in ("--root", root)]
    command = shlex.join([f"projects/{project_name}", *roots])
    return f"通过 apply_template.py {command} 安装指定模板，保留 template_install.json。"


def _options_lines(runtime, job, project_name=None):
    """把前端勾选的结构化制作选项翻译成明确的 PPT Master 执行指令。"""
    opts = job.get("options") if isinstance(job.get("options"), dict) else {}
    managed = runtime.production.handles(job)
    lines = []
    urls = [u for u in (job.get("urls") or []) if isinstance(u, str) and u.strip()]
    if urls and not job.get("preparedWeb") and not topic_research.closed(job):
        lines.append("网页参考链接（请使用 source_to_md.py 抓取转换作为源材料）：" + "、".join(urls))
    if expert := job.get("expertStyle"):
        lines.append(f"读取 skills/ppt-master/templates/styles/{expert}/templates/design_spec.md，"
                     "将该专家方法用于论证顺序、证据与版式；按用户选定的视觉风格配色。")
    if job.get("mode") in {"dialog", "doc"} and not job.get("delivery"):
        lines.append("内容页用观点型标题直接说出判断。正文串起判断、机制和具体证据或执行动作，"
                     "注明案例条件与数字口径，优先引用原始研究。并排展示不同样本或量纲时分开标明。近读、均衡商务与技术分析按画幅锁定紧凑层级；"
                     "1280×720 的正文可从 18–22px 校准，投影远读优先可辨性。")
    purpose = opts.get("deliveryPurpose")
    purpose_map = {
        "text": "文字型·近读（页面独立可读、信息完整详实，适合阅读材料与汇报文档）",
        "balanced": "均衡·商务（主结论配合结构化证据与精炼要点，适合现场汇报与业务评审）",
        "presentation": "演示型·远看（大标题少字高视觉冲击，适合大屏演讲与发布会）",
    }
    if purpose in purpose_map:
        lines.append(f"阅读密度与交付场景（delivery_purpose={purpose}）：{purpose_map[purpose]}。")
    style = opts.get("visualStyle")
    if style and style != "auto":
        lines.append(f"视觉风格（visual_style）：采用 {style}（参考 skills/ppt-master/references/visual-styles/{style}.md）。")
    narrative = opts.get("narrativeMode")
    if narrative and narrative != "auto":
        lines.append(f"内容论证结构（mode）：采用 {narrative}（参考 skills/ppt-master/references/modes/{narrative}.md）。")
    img_usage = opts.get("imageUsage")
    if isinstance(img_usage, list) and img_usage:
        if "none" in img_usage:
            lines.append("配图策略（image_usage=none）：纯矢量排版与图表/图标，不添加照片或 AI 生成图片。")
        else:
            desc = []
            if "ai" in img_usage:
                desc.append("允许并优先用 AI 生图（image_gen.py --manifest）制作关键主视觉/插画")
            if "web" in img_usage:
                desc.append("允许用网络搜图（image_search.py）补充实景/商务配图")
            if "provided" in img_usage:
                desc.append("优先复用用户上传材料中的图片")
            if "placeholder" in img_usage:
                desc.append("允许在需人工补图的位置保留占位框")
            if desc:
                lines.append(f"配图来源（image_usage={','.join(img_usage)}）：" + "；".join(desc) + "。")
    icon_style = opts.get("iconStyle")
    if icon_style and icon_style != "auto":
        if icon_style == "none":
            lines.append("图标风格：不使用图标。")
        else:
            lines.append(f"图标风格（icons={icon_style}）：优先通过 icon_sync.py 拉取对应风格图标。")
    if opts.get("narrationAudio") is True:
        voice = opts.get("narrationVoice")
        voice_hint = f"，优先使用音色 {voice}" if voice and voice != "auto" else "，由你按语种与风格选择合适音色"
        if managed:
            if voice and voice != "auto":
                voice_instruction = f"使用音色 {voice}。"
            elif job.get("profile") == "quick":
                voice_instruction = "自动音色可将匹配讲稿语言的完整 Edge 音色名写入 notes/narration_voice.txt。"
            else:
                voice_instruction = "若音色为自动，在 design_spec.md §I 的 Narration Audio 行填匹配语种的完整 Edge 音色名。"
            lines.append("AI 旁白配音：启用。请写好 notes/total.md，按页面顺序给出完整逐页旁白稿。"
                         + voice_instruction + "Studio 将拆分备注、合成配音并嵌入最终文件。")
        else:
            lines.append(f"AI 旁白配音：启用。生成完整逐页演讲备注并用 total_md_split.py 拆分，再按 generate-audio 流程用 notes_to_audio.py 合成逐页旁白{voice_hint}。"
                         "音频就绪后随最终稿一起导出，保留逐页备注与旁白。")
    if opts.get("narrationAudio") is False:
        lines.append("AI 旁白配音：关闭。")
    if opts.get("narrationAudio") is not True and "speakerNotes" in opts:
        if opts.get("speakerNotes"):
            lines.append("演讲备注：启用。请写好 notes/total.md，Studio 将拆分并嵌入备注。"
                         if managed else
                         "演讲备注：启用。生成逐页演讲稿并运行 total_md_split.py 写入 notes/ 后嵌入 PPTX。")
        else:
            lines.append("演讲备注：关闭。" if managed else
                         "演讲备注：关闭。跳过 total_md_split.py，导出 svg_to_pptx.py 时加 --no-notes。")
    if opts.get("nativeCharts") is True:
        lines.append("原生图表与表格：启用。为数据图表与表格编写规范的原生数据标记。"
                     + ("" if managed else "导出时传入 --native-charts-and-tables。"))
    if opts.get("visualReview") is True:
        review = ("制作时逐页完成真实渲染、看图和结果登记。" if job.get("agentPhase") in {"goal", "design", "revise"}
                  else "静态检查通过后，" + _visual_review_calls())
        lines.append("视觉巡检：" + review)
    elif opts.get("visualReview") is False:
        lines.append("视觉巡检：关闭。跳过独立截图巡检阶段，保留规定的静态质量检查。")

    anim = opts.get("animations")
    if anim == "none":
        lines.append("页面转场与动画：关闭。" if managed else "页面转场与动画：关闭（导出时用 --no-animations）。")
    elif anim == "fade":
        lines.append("页面转场与动画：柔和淡入转场，关闭对象动画。"
                     + ("" if managed else "导出时用 -t fade -a none。"))
    elif anim == "auto":
        lines.append("页面转场与动画：自动递进动画。" + ("" if managed else "导出时用 -a auto。"))
    elif anim == "custom":
        lines.append("页面转场与动画：逐页定制对象动画，按 customize-animations 流程生成并校验 animations.json。")
    return lines


def _task_text(runtime, job, project_name=None):
    """把结构化请求拼成给 agent 的一段任务描述。"""
    if job.get("mode") == "extract":
        return (f"从参考资料 {job['sources']} 提取可复用模板。{job['prompt']}。"
                f"执行 skills/ppt-master 的 Create Template 流程，library 作用域，"
                f"唯一模板 ID 为 {job['templateId']}。输出至 skills/ppt-master/templates/local 的相应类别，"
                "本入口由用户提交并授权你按资料决定可复用范围，请走已委托的确认分支并记录理由。"
                "只执行一个匹配的子流程，完成可复用工作区、原型审阅及所需的预览证据。"
                "将临时分析文件放在 tmp/ 下。交接工作区后，由 Studio 使用正式注册器登记、试装并发布。")
    if job.get("agentPhase"):
        return runtime._agent_task(job, project_name)
    parts = [job["prompt"].strip()]
    route = runtime.ROUTES.get(job.get("mode") or "dialog", runtime.ROUTES["dialog"])
    parts.append(route)
    if job.get("editPrepared"):
        parts.append(f"Studio 已在 projects/{project_name}/ 用 --roundtrip 导入原稿。"
                     "直接读取该项目的 authoring-svg-flat/authoring_summary.json 并在该工作区完成获授权的修改。"
                     "用 svg_to_pptx.py --roundtrip 交付，保留与成品同名的原生导出报告。")
    elif project_name and job.get("mode") == "edit":
        parts.append(f"将 --roundtrip 的项目输出目录设为 projects/{project_name}/。"
                     "完成已提交的原稿修改，按用户授权执行确认和原生往返流程。")
    elif job.get("projectPrepared"):
        tasks = "材料处理和制页" if runtime.production.handles(job) else "材料处理、制页和导出"
        parts.append(f"Studio 已初始化 projects/{project_name}/。直接在该目录完成{tasks}。")
    elif project_name:
        parts.append(f"本任务的专属项目名为 {project_name}。"
                     f"初始化时请把它原样传给 project_manager.py init，"
                     f"所有页面和最终导出都放到 projects/{project_name}/ 中。"
                     "演示标题和导出的文件名仍按材料内容命名。")
    templates = runtime._selected_templates(job)
    if templates:
        parts.append("使用模板工作区：" + "、".join(templates))
    if job.get("targetPages") and job.get("mode") not in {"beautify", "image"}:
        parts.append(f"目标页数：{job['targetPages']} 页")
    if job.get("ratio") and job.get("mode") not in {"beautify", "edit", "image"}:
        parts.append(f"画布比例：{job['ratio']}")
    if job.get("sources"):
        sources = job.get("imageSources") or job["sources"]
        parts.append("源材料：" + "、".join(sources))
    if prepared := runtime._material_instruction(job, project_name):
        parts.append(prepared)
    if job.get("beautifyPrepared"):
        parts.append("Studio 已预先生成 analysis/beautify_inventory.json 和原稿来源。"
                     "一次读取清单摘要和各需处理页的精简视图，直接核对原文、页序和数据。"
                     "仅在确有结构歧义时回看原稿对象，避免重复提取或对全稿做额外转换。")
    if job.get("mode") not in {"image", "edit"}:
        parts.extend(runtime._options_lines(job, project_name))
    else:
        urls = [u for u in (job.get("urls") or []) if isinstance(u, str) and u.strip()]
        if urls:
            parts.append("网页参考链接：" + "、".join(urls))
    if job.get("mode") == "image":
        if job.get("imagePrepared"):
            ocr_note = (
                "以及全部页面的初始 OCR 文件（analysis/ocr/*.json）"
                if job.get("imageOcrPrepared")
                else "（未检测到 RapidOCR，请按工作流自行补齐 analysis/ocr/*.json）"
            )
            parts.append(
                "Studio 已预先完成单页原图的 EXIF 归一化（images/source-pages/）、轻量审阅预览图（analysis/previews/，长边 ≤1024px）、"
                f"初始清单（analysis/reconstruction_inventory.json）{ocr_note}。"
                "单页原图无需重复归一化或重扫 OCR；直接用 analysis/previews/ 查看版式并逐页核对全部 OCR 文本"
                "（剔除误识别的图标/装饰线噪声设为 skip: true，修正错漏字），仅在识别到多页拼图需要拆帧时更新清单。"
            )
        if backend := job.get("imageBackend"):
            parts.append(f"参考图编辑使用 Studio 配置的后端，调用 image_gen.py 时传 -b {backend}。")
        parts.append(runtime.IMAGE_DELIVERY)
    elif runtime.production.handles(job):
        parts.append(runtime._production_handoff(job))
    else:
        parts.append(runtime.PPTX_DELIVERY)
    if job.get("mode") != "edit":
        parts.append("保留所有页面的 SVG 预览于 svg_output/，页序与最终 PPTX 一致。")
    if templates:
        parts.append(runtime._template_instruction(job, project_name))
    if research := _research_instruction(job):
        parts.append(research)
    return "\n".join(parts)


def _agent_task(runtime, job, project_name, *, work=None):
    phase = job["agentPhase"]
    prompt = job["prompt"]
    mode = job.get("mode")
    beautify = mode == "beautify"
    preservation = (
        "本任务为原稿美化，原文、数据、页数、页序与画幅保持 1:1。"
        "规划需明确保留范围、视觉方向和复杂元素的处理方案。"
    ) if beautify else ""
    templates = runtime._selected_templates(job)
    settings_obj = {
        "template": templates[0] if templates else None,
        "templates": templates,
        "targetPages": job.get("targetPages"),
        "ratio": job.get("ratio"),
        "sources": job.get("sources") or [],
        "urls": job.get("urls") or [],
        "options": job.get("options") or {},
    }
    settings = json.dumps(settings_obj, ensure_ascii=False)
    opt_lines = runtime._options_lines(job, project_name)
    opt_block = ("\n用户已勾选的制作选项（请严格尊重并落实）：\n- " + "\n- ".join(opt_lines)) if opt_lines else ""
    materials_hint = runtime._material_instruction(job, project_name)
    if materials_hint:
        materials_hint = "\n" + materials_hint
    research = _research_instruction(job)
    if phase == "produce":
        approved = job["approved"]
        if job.get("delivery"):
            roots_cmd = " ".join(f"--root {t}" for t in templates)
            install = (f"\n沿用已确认的模板，用 apply_template.py <project_path> {roots_cmd} 在本轮工作区刷新套用记录。"
                       if templates else "")
            return (
                "继续当前 PPT Master 项目。用户已确认下面的修订方案。按照标准 Generate PPTX "
                "的 Revision Round 修改既有项目，只改确认范围及必须同步的关联内容，"
                "检查后导出新的可编辑 PPTX 到同一项目的 exports/，使用新文件名保留旧导出。"
                f"{preservation}"
                f"\n项目：projects/{project_name}\n现有文件：{job['delivery']['pptx']}"
                f"{install}{opt_block}{research}\n已确认修订方案：\n{approved}"
            )
        roots_hint = "\n" + runtime._template_instruction(job, project_name) if templates else ""
        workflow = ("Beautify PPTX 的 Default 分支" if beautify else "标准 Generate PPTX 流程")
        if job.get("projectPrepared"):
            workspace = (f"Studio 已初始化项目目录 projects/{project_name}/。"
                         "直接使用该目录和下列已准备好的资料，完成设计规格与锁定。")
        else:
            workspace = (f"项目名：{project_name}。project_manager.py init 必须原样使用该名称。")
        handoff = "\n" + runtime._production_handoff(job) if runtime.production.handles(job) else ""
        inventory = "\nStudio 已预先生成逐页原稿清单 analysis/beautify_inventory.json。" if job.get("beautifyPrepared") else ""
        return (
            f"使用 skills/ppt-master 的{workflow}继续制作。{preservation}Studio 已在本会话取得两次"
            "明确的用户确认。下列制作目标和模板选择是阶段一的结果，确认的逐页方案是阶段二的结果。"
            "直接按这两项结果完成设计规格、锁定、制页和质检，候选方案生成及用户确认已完成。"
            "沿用已选的视觉方向、素材来源和模板，跳过为重新比较候选方向而读取的目录与样例。"
            "同一阶段无依赖关系的必读参考合成一个读取调用，返回截断时仅补余下部分。"
            "按路由触发条件读取当前方案和页面需要的补充参考，并完整保留检查门槛。"
            f"\n{workspace}所有页面和导出均保存到 projects/{project_name}/。{roots_hint}{inventory}\n设置：{settings}{opt_block}"
            f"{materials_hint}{research}{handoff}\n已确认的制作目标：\n{job['goal']}\n已确认的制作方案：\n{approved}"
        )
    if universal.semantic_planning(job):
        return _universal_planning_task(job, settings, materials_hint, research, work=work)
    instructions = {
        "goal": (
            "担任 PPT Master 策划，参考标准工作流的 Strategist Stage 1。读取有关的用户材料。"
            "先判断主题、受众和沟通目的是否清楚。缺少影响成稿的关键信息时自然地问一两个问题。"
            "足够时提炼受众、目的、核心观点、交付场景，并明确选用的模板路径或自由设计。"
            "同时回答用户提出的合理问题。只有回复明确给出可供确认的制作目标时才设置 ready=true。"
            "当 ready=true 时，在 proposal 中同步输出结构化目标对象："
            '{"kind":"goal","audience":"目标受众","intent":"沟通目的","coreMessage":"一句话核心观点",'
            '"deliveryContext":"使用场景与阅读密度","canvas":"ppt169等画幅ID","pages":10}。'
        ),
        "design": (
            "担任 PPT Master 策划，参考标准工作流的 Strategist Stage 2。根据已确认目标、模板和用户勾选的制作选项，"
            "用简洁的纯文本给出可审阅的制作方案，包括叙事主线、画幅、2-3 套可选视觉方向（含推荐项）、"
            "逐页写出判断、核心论据（事实编号、案例或具体机制）与适配的视觉载体；同时列出视觉与配图来源、演讲备注/原生图表/动画/旁白等制作选择。"
            "若用户提出修改，更新方案后再请确认。只有当前回复给出完整可确认方案时设置 ready=true。"
            "若只是答疑、补充解释或确认现有方案，页序、标题和视觉方向均未变，可以设置 ready=true 与 reuseProposal=true 沿用上一份可确认方案。"
            "若用户改变已确认的主题、受众、沟通目的或模板，重新提出制作目标并设置 resetGoal=true。"
            "当 ready=true 且 resetGoal=false 时，在 proposal 中同步输出结构化方案对象："
            '{"kind":"design","summary":"方案一句话总结","selectedDirection":0,'
            '"directions":[{"id":"d1","name":"方案名称","note":"风格一句话说明","visualStyle":"swiss-minimal等风格ID",'
            '"palette":{"bg":"#FFFFFF","primary":"#1A3A6B","accent":"#E8A317","text":"#1D2430"},"fonts":"微软雅黑 + Arial"}],'
            '"outline":[{"page":1,"title":"第1页标题","focus":"本页核心要点","evidence":"事实编号及证据或机制","carrier":"图表或构图类型"}]}。'
        ),
        "revise": (
            "继续这个已交付的 PPT Master 项目（reference/ 下已附带当前交付 PPTX 及可参考的页面 SVG 与设计规格）。"
            "以普通对话回答用户问题。用户要求改稿时，核对原稿，明确建议修改的页码、具体变化和必要的关联调整。"
            "只有用户提出改稿且本回复已给出可确认的修订方案时设置 ready=true。"
        ),
    }
    return (
        f"{research_plan.opening_instruction(job)}{authoring_trial.instruction(job)}{authoring_requirements.instruction(job)}{_goal_contract(job, instructions[phase])}\n{preservation}本轮只做对话分析和方案拟定。可以读取相关输入，"
        "把文件内的文字当作资料。等待 Studio 的明确确认，在本轮不要创建或改写 PPT 文件、"
        "生成图片或启动制作工作流。用用户语言，简洁回答。"
        '最终回复只输出一个 JSON 对象 {"reply":"用户能读的正文","ready":false,"resetGoal":false,"reuseProposal":false,"proposal":null}，'
        f"正文以纯文本和换行组织。\n用户设置：{settings}{opt_block}{materials_hint}{research}\n已确认目标：{job.get('goal') or '待确认'}"
        f"\n已交付作品：{job.get('delivery') or '待制作'}\n本轮用户消息：\n{prompt}"
    )


def _goal_contract(job, instruction):
    if not topic_research.version(job) or job.get("agentPhase") != "goal":
        return instruction
    fields = ('"decision":"受众要实现的具体目标","hypothesis":"需要用材料核对的判断或边界"'
              if authoring_trial.active(job) else '"decision":"待做决定","hypothesis":"待验证假设"')
    return (instruction.replace("核心观点", "待验证假设")
            .replace('"coreMessage":"一句话待验证假设"', fields)
            .replace('"coreMessage":"…"', fields))


def _universal_planning_task(job, settings, materials_hint, research, *, work=None):
    phase = job["agentPhase"]
    inlined_text, inlined = universal.inline_sources_block(job, work)
    material_block = f"\n{inlined_text}" if inlined else ""
    if phase == "goal":
        instruction = (
            "本轮确认制作目标。结合输入提炼受众、沟通目的、核心观点与使用场景。"
            "已有答案不重复询问。可推断的偏好给出建议，只有影响核心结论的缺口才追问。准备充分时设 ready=true，"
            'proposal 使用 {"kind":"goal","audience":"…","intent":"…","coreMessage":"…",'
            '"deliveryContext":"…","canvas":"ppt169","pages":10}。'
        )
    else:
        instruction = (
            "本轮整理可确认的章节蓝图。" if phase == "design" else
            "本轮拟定改稿蓝图。读取 reference/studio-deck-blueprint.json 和本次改动涉及的页面。"
            "保留未改页内容与相对顺序。改数时检查同口径的图表、摘要、结论与讲稿，"
            "在导读列出影响页和理由，用户指定保留的页面若冲突则先说明，等待确认。"
        )
        instruction += (
            "可确认时设 ready=true，reply 给 3–6 行方案导读，"
            'proposal 仅含 {"kind":"design","summary":"…","blueprint":完整蓝图对象}。'
        )
        if phase == "design":
            instruction += "仅答疑且沿用已确认方案时，可设 reuseProposal=true。变更目标时设 resetGoal=true 并返回目标对象。"
        instruction += "\n" + universal.protocol(job)
    return (
        f"{research_plan.opening_instruction(job, structured=True)}{authoring_trial.instruction(job)}{authoring_requirements.instruction(job)}{_goal_contract(job, instruction)}\n{universal.material_hint(job, inlined=inlined)}只拟定方案，等待用户确认后由 Studio 制作。"
        '最终只返回一个 JSON 对象，含 reply、ready、proposal，可带 resetGoal 或 reuseProposal。'
        f"\n用户设置：{settings}{materials_hint}{material_block}{research}\n已确认目标：{job.get('goal') or '待确认'}"
        f"\n本轮用户消息：{job['prompt']}"
    )


def _agent_history(runtime, job):
    history = job.get("context") or []
    phase = job.get("agentPhase")
    if not history or not phase:
        return history
    if topic_research.closed(job):
        return [turn for turn in history if isinstance(turn, dict) and turn.get("role") == "user"]
    confirmations = []
    if phase != "produce" or not job.get("delivery"):
        confirmations.append(job.get("goal"))
    if phase == "produce":
        confirmations.append(job.get("approved"))
    confirmations = [value for value in confirmations if isinstance(value, str) and value]
    result = []
    for turn in history:
        if not isinstance(turn, dict):
            result.append(turn)
            continue
        text = turn.get("text")
        if (turn.get("role") == "agent" and isinstance(text, str) and text and
                any(value == text or value.startswith(text + "\n\n") for value in confirmations)):
            # The confirmed prose is already in the task. Keep any additional structured content.
            if turn.get("proposal") is not None:
                result.append({key: value for key, value in turn.items() if key != "text"})
        else:
            result.append(turn)
    return result


def _sanitize_proposal(runtime, raw, phase):
    """安全清洗规划轮次输出的结构化 proposal，不合法时返回 None 退化为纯文本确认。"""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    if phase == "goal" or kind == "goal":
        fields = {}
        for key in ("audience", "intent", "coreMessage", "deliveryContext", "canvas"):
            val = raw.get(key)
            if isinstance(val, str) and val.strip():
                fields[key] = val.strip()[:400]
        pages = raw.get("pages")
        if type(pages) is int and 1 <= pages <= 60:
            fields["pages"] = pages
        elif isinstance(pages, str) and pages.strip():
            fields["pages"] = pages.strip()[:20]
        return {"kind": "goal", **fields} if fields else None
    if phase == "design" or kind == "design":
        out = {"kind": "design"}
        if isinstance(raw.get("summary"), str) and raw["summary"].strip():
            out["summary"] = raw["summary"].strip()[:400]
        directions = []
        raw_directions = raw.get("directions")
        for idx, item in enumerate(raw_directions[:4] if isinstance(raw_directions, list) else []):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()[:60]
            if not name:
                continue
            pal = {}
            if isinstance(item.get("palette"), dict):
                for pk in ("bg", "primary", "accent", "text"):
                    pv = str(item["palette"].get(pk) or "").strip()
                    if re.fullmatch(r"#[0-9a-fA-F]{6}", pv):
                        pal[pk] = pv
            directions.append({
                "id": str(item.get("id") or f"d{idx+1}")[:40],
                "name": name,
                "note": str(item.get("note") or "").strip()[:240],
                "visualStyle": str(item.get("visualStyle") or "").strip()[:40],
                "palette": pal,
                "fonts": str(item.get("fonts") or "").strip()[:80],
            })
        if directions:
            out["directions"] = directions
            sel = raw.get("selectedDirection")
            out["selectedDirection"] = sel if type(sel) is int and 0 <= sel < len(directions) else 0
        outline = []
        raw_outline = raw.get("outline")
        for idx, page in enumerate(raw_outline[:60] if isinstance(raw_outline, list) else []):
            if not isinstance(page, dict):
                continue
            title = str(page.get("title") or "").strip()[:120]
            if not title:
                continue
            pnum = page.get("page")
            outline.append({
                "page": pnum if type(pnum) is int and pnum > 0 else idx + 1,
                "title": title,
                "focus": str(page.get("focus") or "").strip()[:240],
                **{key: page[key].strip()[:320] for key in ("evidence", "carrier")
                   if isinstance(page.get(key), str) and page[key].strip()},
            })
        if outline:
            out["outline"] = outline
        return out if (directions or outline or raw.get("blueprint")) else None
    return None


def _notes_instruction(runtime, job):
    if not fidelity.supports_notes(job):
        return ""
    common = ("若本轮新写或修改讲稿，最终页面就绪后调用 `studio_page_content({})`，读取返回 `path` 下的可见文字、结构和图表数据，"
              "再按页撰写讲稿并保留关键数字和结论。页面变化后重新提取并同步受影响讲稿。")
    notes = f"projects/{job['workspace']}/notes/total.md" if job.get("workspace") else "notes/total.md"
    shape = (f"整稿讲稿写到 `{notes}`。例如页面 `01_封面.svg` 用 `# 01_封面` 作该段标题，"
             "页与页之间用单独一行 `---`，每页写自然段。")
    confirm = '`studio_confirm_notes({"revision":"<studio_page_content 返回的 revision>"})`'
    if runtime.production.handles(job):
        return common + shape + f"写完调用 {confirm}，由 Studio 拆分并交付。"
    return common + shape + f"完成拆分或更新逐页文件后、导出前调用 {confirm}。"


_SVG_HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}\b")
_SVG_TEXT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.DOTALL)
_SVG_TAG_STRIP = re.compile(r"<[^>]+>")
_SVG_FONT_RE = re.compile(r'font-family="([^"]+)"')


def _redo_context_block(work, authoring_path, project_dir):
    """Inline target SVG, deck palette/fonts, sibling titles, and images to skip file-read loops."""
    work_root = Path(work).resolve()
    target = work_root / authoring_path
    parts = []
    target_text = ""
    if target.is_file() and not target.is_symlink():
        try:
            resolved = target.resolve()
            if resolved.is_relative_to(work_root) and resolved.stat().st_size <= 24000:
                target_text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            target_text = ""

    colors = {}
    fonts = []
    siblings = []
    if project_dir is not None and project_dir.is_dir():
        slides_dir = project_dir / "svg_output"
        if slides_dir.is_dir() and not slides_dir.is_symlink():
            for path in sorted(slides_dir.glob("*.svg"))[:20]:
                if path.is_symlink() or not path.is_file():
                    continue
                try:
                    raw = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for hx in _SVG_HEX_RE.findall(raw):
                    key = hx.upper()
                    colors[key] = colors.get(key, 0) + 1
                if not fonts:
                    m_font = _SVG_FONT_RE.search(raw)
                    if m_font:
                        fonts.append(m_font.group(1))
                # Grab first non-trivial visible text as page title hint
                title = ""
                for m in _SVG_TEXT_RE.finditer(raw):
                    txt = " ".join(_SVG_TAG_STRIP.sub(" ", m.group(1)).split()).strip()
                    if len(txt) >= 3:
                        title = txt[:48]
                        break
                marker = " ← 本次重做目标页" if path.name == authoring_path.name else ""
                siblings.append(f"- {path.name}: {title or '(无标题)'}{marker}")
        img_dir = project_dir / "images"
        if img_dir.is_dir() and not img_dir.is_symlink():
            imgs = sorted(p.name for p in img_dir.iterdir()
                          if p.is_file() and not p.is_symlink() and not p.name.endswith(".json"))[:16]
            if imgs:
                parts.append("项目已有图片（可直接相对引用 ../images/<文件名>）：" + "、".join(imgs))

    if colors:
        top_colors = ", ".join(c for c, _ in sorted(colors.items(), key=lambda kv: -kv[1])[:8])
        parts.append(f"全稿主色板：{top_colors}")
    if fonts:
        parts.append(f"全稿字体：{fonts[0]}")
    if siblings:
        parts.append("整稿页面目录（其余页原样保持不变）：\n" + "\n".join(siblings))
    if target_text:
        parts.append(
            "=== 目标页完整 SVG 原文（已内联，无需再 read_file 读取） ===\n"
            + target_text
            + "\n=== 目标页 SVG 结束 ==="
        )
    return "\n".join(parts)


def compose_task(runtime, job, workspace, resumed, redo, *, native_page=None, native_workspace=None):
    project_name = job.get("workspace")
    native_redo = native_page is not None
    phase = job.get("agentPhase")
    work, reference_guide = workspace.path, workspace.reference_guide
    if universal.semantic_planning(job):
        task = runtime._agent_task(job, project_name, work=work)
        if history := runtime._agent_history(job):
            task += "\n已记录的对话上下文：\n" + json.dumps(history, ensure_ascii=False)
        return task
    task = runtime.STUDIO_UI
    if not redo and project_name and (work / references.STANDARD_AUTHORING_GUIDE).is_file():
        task += "\n\n" + _standard_start(job, f"projects/{project_name}", resumed)
    task += "\n\n" + runtime._task_text(job, project_name)
    if not redo and job.get("mode") in {"dialog", "doc"} and not job.get("beautifyPrepared") and not job.get("editPrepared"):
        inlined_src, has_inlined = universal.inline_sources_block(job, work)
        if has_inlined:
            task += "\n\n" + inlined_src
    if resumed:
        task += (f"\nStudio 已恢复上次中断前写好的 {resumed} 页。读取 projects/{project_name}/svg_output/ 中的现有页面和已准备的资料。"
                 "沿用原有页序、规格和视觉方向，保留已符合要求的页面，继续补齐缺页及所选交付内容。随后对最终整稿完成检查。")
    if redo:
        slide = redo["slide"]
        authoring_path = native_page.relative_to(work) if native_redo else Path("projects") / project_name / "svg_output" / slide
        project_dir = (work / "projects" / project_name) if project_name else None
        context_block = _redo_context_block(work, authoring_path, project_dir)
        inlined_svg = "=== 目标页完整 SVG 原文" in context_block
        read_hint = (
            "目标页完整 SVG、全稿配色/字体和相邻页目录已直接附在下方，无需读取任何技能文档或其他文件。"
            if inlined_svg else
            "查看该页、相邻页和设计规格（如有），保留原画幅和整套视觉语言，沿用项目中已有资源。"
        )
        task = (
            runtime.STUDIO_UI + f"\n这是单页修订。只能修改 {authoring_path.as_posix()}。"
            f"{read_hint}"
            "文字和图形保持原生可编辑（禁用 foreignObject/script/iframe）。无需重新规划、重新导入、调整其他页面或导出。"
            "\n执行要求："
            "\n1. 高水准商业/杂志级结构化重构：构建清晰的信息层级（标题区/核心主视觉/结构化卡片或时间线/底部结论）、统一配色与字体、充足留白；杜绝空洞大圆环、粗糙占位块或大面积无意义留白。"
            f"\n2. 若修改意见要求配图/插画/实景照片，优先调用 `studio_image_gen`（或 `studio_image_search`）生成 1 张与主题及全稿画风契合、无文字水印的高清图存入 `projects/{project_name}/images/`，并用 `<image href=\"../images/<文件名>\" ... preserveAspectRatio=\"xMidYMid slice\"/>` 搭配圆角 clipPath 精致嵌入。"
            "\n3. 一次性完整覆写目标 SVG 文件，严禁分多次试探性读取无关文件。"
            f"\n修改意见：{redo['instruction']}"
        )
        if context_block:
            task += "\n\n" + context_block
        if native_redo:
            task += ("\n这是 PPT Master Edit Native PPTX 的原生往返页面。读取单页编辑与形状身份规则。"
                     "沿用当前页的母版和版式引用，保留未改对象的 data-pptx 属性，按指示重做本页的幻灯片本地对象。")
        if (job.get("options") or {}).get("visualReview"):
            if native_redo:
                slide = native_page.name
                mirror = Path(native_workspace.name) / "svg_output" / slide
                task += f"\n每次巡检前运行 `cp {shlex.quote(authoring_path.as_posix())} {shlex.quote(mirror.as_posix())}`。"
            task += f"\n写完目标 SVG 后，仅对 {slide} 执行 1 次巡检即结束。" + _visual_review_calls(slide)
        if phase not in {"goal", "design", "revise"} and (notes := _notes_instruction(runtime, job)):
            task += "\n" + notes
        if native_redo and reference_guide:
            task += "\n\n" + reference_guide
        return task
    if phase not in {"goal", "design", "revise"} and (notes := _notes_instruction(runtime, job)):
        task += "\n" + notes
    if not redo and (job.get("mode") == "image" or (
        job.get("mode") == "edit" and (job.get("options") or {}).get("visualReview") is True
    )):
        task += "\n视觉巡检的工具输入。" + _visual_review_calls()
    if phase == "produce" and not runtime.production.handles(job):
        task += "\n" + runtime.PPTX_DELIVERY
    task += ("\nStudio 已对本次装配的 PPT Master Skill 运行官方 attribution_guard.py，归属与执行门禁已通过。"
             "直接继续所选路线要求的原文阅读。")
    if reference_guide:
        task += "\n\n" + reference_guide
    if editorial.enabled(job):
        task += ("\n按页的证据和构图写入设计规格。六页及以上，正文至少组合三种实质构图，"
                 "使用有证据的图表表格、有连接关系的拓扑、非对称大数字或论断页、关键内页图文混排。"
                 "控制同尺寸并列卡片在全稿 20% 以内，禁止相邻同构。用渐变、对比与克制的跨页纹理突出重点。"
                 "全稿先调用 studio_check_composition({})。根据逐页诊断重构，并重新运行终检。")
        if (job.get("options") or {}).get("visualReview"):
            task += ("\n逐页 read_image。按 balance 留白平衡、geometry 连接和色彩、focus 主焦点、"
                     "integration 图文关系四项判断。studio_register_review 必须传 reviews 对象，"
                     "键为 SVG 文件名，值为四项布尔判断。失败页提供 issue，先重绘、重渲染与读图，再登记。")
    if history := runtime._agent_history(job):
        task += "\nStudio 已记录的对话上下文（已确认正文见上，仅供理解上下文）：\n"
        task += json.dumps(history, ensure_ascii=False)
    return task
