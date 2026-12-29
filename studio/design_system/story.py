"""Choose an editorial brief from the user's request, never from external sources."""

import re
import unicodedata

_SPOKEN = re.compile(
    r"现场(?:演讲|演示|汇报|路演|讲解|报告|发言)|上台|演讲[稿版]|口播|(?<!现场)路演|讲台|"
    r"\d+\s*分钟(?:的)?(?:现场|演讲|汇报|讲解|发言|演示|分享)|"
    r"\b(?:live presentation|keynote speech|speaker[- ]led|minute talk)\b", re.I)
_READ = re.compile(
    r"会前(?:发放|阅读|预读|传阅)|(?<!会前)预读|自读|独立阅读|书面报告|阅读[版型稿]|供.{0,8}传阅|"
    r"\b(?:pre[- ]?read|read[- ]ahead|standalone report|self[- ]guided reading)\b", re.I)
_MINUTES = re.compile(r"(?<![\d.~至到\-])([1-9]\d{0,2})\s*(?:分钟|min(?:utes?)?\b)", re.I)
_NEGATED = re.compile(r"(?:不要|无需|不需要|不做|不用于|不适合|不是|并非|避免|without|not)\s*$", re.I)
_OBJECTIVES = (
    (r"决策|决议|审批|批准|拍板|董事会|立项|投委会|预算申请|管理层汇报|board decision",
     "先说需要谁作何决定，再比较备选、收益、代价与停止条件。结尾列具体请求和下一次验证。"),
    (r"招商|销售提案|商业计划|融资|渠道商|经营计划|开店计划|商业可行|business plan|pitch deck",
     "说明客户为何改变、替代方案、单元经济和验证步骤。把目标与预测分开，核对数量、单价、实际运营期和爬坡，缺变量就写待核实。"),
    (r"培训|授课|课程|教学|入门课|工作坊|training|workshop",
     "先给学员要完成的任务，再示范一个完整例子、指出常见误区，最后用可检查的练习验收。"),
    (r"复盘|经营分析|月报|季报|年报|运营分析|retrospective",
     "按基线、变化、解释边界和行动组织。主图点明起止值与差额，控制样本和分母差异，解释需要什么数据才能证实归因。"),
    (r"发布会|品牌故事|产品发布|新品发布|launch event",
     "从受众的真实场景切入，展示一个核心变化和可验证的体验，再给下一步入口。留出视觉停顿，避免页页堆满等权模块。"),
)


def _explicit(pattern, text):
    return any(not _NEGATED.search(text[max(0, match.start() - 12):match.start()])
               for match in pattern.finditer(text))


def brief(job):
    """The current instruction takes precedence over an earlier delivery setting."""
    mode, minutes, objective, explicit = "auto", None, "", False
    for key in ("prompt", "goal", "titlePrompt"):
        text = job.get(key)
        if not isinstance(text, str):
            continue
        text = unicodedata.normalize("NFKC", text[:1200]).lower()
        if not explicit:
            talk, reading = _explicit(_SPOKEN, text), _explicit(_READ, text)
            explicit = talk or reading
            if reading != talk:
                mode = "spoken" if talk else "reading"
                if talk and (m := _MINUTES.search(text)):
                    minutes = int(m[1])
        for pattern, framing in _OBJECTIVES:
            if not objective and re.search(pattern, text, re.I):
                objective = framing
                break
    options = job.get("options") or {}
    if not explicit:
        mode = {"presentation": "spoken", "text": "reading"}.get(options.get("deliveryPurpose"), mode)
    structure = {
        "pyramid": "开篇给出结论，再分解互相独立的支撑理由，每个理由配对应证据。",
        "narrative": "围绕具体人物或事件的处境、矛盾、选择和变化推进，不虚构故事细节。",
        "showcase": "先展示核心成果，再说明典型使用场景和限制，最后邀请体验。",
        "briefing": "先概括发生了什么、影响和紧迫性，再列待决定事项。",
        "instructional": "依次安排学习目标、示范、练习和检查标准。",
    }.get(options.get("narrativeMode"), "")
    return mode, minutes, structure or objective


def instruction(job):
    mode, minutes, objective = brief(job)
    advice = [objective] if objective else []
    if mode == "spoken":
        pace = ""
        pages = job.get("targetPages")
        if minutes and type(pages) is int and pages > 0:
            pace = f"按{minutes}分钟、{pages}页估算平均每页{max(1, round(60 * minutes / pages))}秒，开场和过渡可更短。"
        advice.append(f"现场讲述。{pace}每页一个可复述的判断，留最有说服力的证据。"
                      "中文建议每个 body 22–38 字，heading 4–10 字，anchor 2–14 字。"
                      "启用讲稿时 notes 用 80–130 字讲清取舍、限制与过渡，时长按要求调整。")
    elif mode == "reading":
        advice.append("独立阅读。即使没有讲者，每页也能看懂问题、证据、样本和结论。"
                      "中文建议每个 body 32–55 字，anchor 2–18 字。关键假设和单位在页面可见，精确口径用表。")
    else:
        advice.append("中文建议每个 body 26–50 字，使用短标题和短锚点。")
    advice.append("使用用户要求的语言，篇幅随语种及明确要求调整。数字写明时期、指标、数值和单位。"
                  "不要在标题、正文、锚点和讲稿重复罗列同一组数字。讲稿不引入新事实。"
                  "每章末回答本章问题并引出下一问。复核新增与总量、单项上限与已批总额。")
    return "".join(advice)


def speaker_text(page, mode):
    """Keep a complete authored talk track separate from on-screen supporting material."""
    speech = (page.get("notes") or "").strip()
    if mode != "spoken" or len(speech) < 24:
        return None
    normalized = re.sub(r"\s+", "", speech)
    if any(normalized == re.sub(r"\s+", "", field)
           for field in (page["title"], page["lead"], page.get("takeaway", ""),
                         *(item["body"] for item in page["blocks"]))):
        return None
    return speech if speech.startswith(page["title"]) else page["title"] + "\n\n" + speech


def note_text(page, mode=None):
    """The exact notes text written by the parameterized renderer."""
    if speech := speaker_text(page, mode):
        return speech
    body = [page["title"], page["lead"], *(block["body"] for block in page["blocks"])]
    if page.get("takeaway"):
        body.append(page["takeaway"])
    if page.get("notes"):
        body.append(page["notes"])
    return "\n\n".join(body)
