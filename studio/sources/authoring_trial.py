"""Opt-in writing guidance for new Standard research v2 conversations."""

import os

from design_system import blueprint
from sources import topic_research


def enabled_at_creation():
    return os.getenv("PPT_STUDIO_AUTHORING_C01") == "1"


def active(job):
    return job.get("authoringTrial") is True and topic_research.version(job) == 2


def instruction(job):
    if not active(job):
        return ""
    if job.get("agentPhase") == "goal":
        return (
            "目标足够明确时，直接用一个 JSON 对象提交 ready=true、简短 reply 和 kind=goal 的 proposal，"
            "含具体 intent 和 decision。有需要核对的假设才写 hypothesis。"
            "mustAnswer 可选，只摘录用户明确要求回答的原话短句，建议和素材背景不列入。"
            "仅在会改变方向的缺口上用 ready=false 并明确追问。\n"
        )
    if job.get("agentPhase") in ("design", "revise"):
        return (
            "在这次回复中按已确认目标选材、写稿和分配页数。优先复用材料与原文，只按授权补查会改变答案的缺口。"
            "拆开核对同一句里的不同问题。用户指定的每个数和口径都要能从台上实际页面读到，写清精确值、对象、期间和单位。"
            "必须用到但未提供的内部实绩标为未知或有条件假设。变量足以改变建议时，算出临界点并比较两侧，注明输入和口径。"
            "给首个行动写清因果依据，并举出不适用的对照或反例。无须量化的稿件用动作、示例或转折推进。"
            "核对用户指定的练习、案例、选项等数量。正文仅写与题目相关的内容，写作说明和自检示例不进页面。"
            "每页增加新的实质信息。提交前逐页查漏，按实际 slides 或大纲项数一遍，"
            "封面和章节页都计入固定总数，页序连续。仍用现有方案格式。\n"
        )
    return ""


def prose_goal(answer):
    """Recognize a completed goal written as prose, while preserving actual clarification."""
    reply = answer.get("reply")
    return (answer.get("ready") is False and not answer.get("proposal") and not answer.get("clarification")
            and isinstance(reply, str) and reply.lstrip().startswith(("我确认本轮目标", "本轮目标已明确"))
            and "decision" in reply.lower() and "hypothesis" in reply.lower()
            and not any(word in reply for word in ("?", "？", "请补充", "需要澄清", "请说明")))


def missing_introduction(job, answer, session_id):
    proposal = answer.get("proposal")
    reply = answer.get("reply")
    return (active(job) and job.get("agentPhase") in ("design", "revise") and bool(session_id)
            and answer.get("ready") is True and (reply is None or isinstance(reply, str) and not reply.strip())
            and not any(answer.get(key) for key in ("resetGoal", "reuseProposal", "clarification"))
            and isinstance(proposal, dict) and proposal.get("kind") == "design"
            and (isinstance(proposal.get("blueprint"), dict) or isinstance(proposal.get("outline"), list)))


def introduction(proposal):
    deck = proposal.get("blueprint")
    pages = blueprint.pages_of(deck) if deck else proposal.get("outline", [])
    titles = "、".join(page["title"][:60] for page in pages[:3])
    return f"已整理 {len(pages)} 页逐页方案。可在方案卡查看{titles}{'等页面' if len(pages) > 3 else ''}。"


def introduction_correction(target):
    instructions = (
        "\n请在同一次回复保留已有有效页面的内容、核实依据和论点，按原要求逐页检查篇幅、结构和页序。"
        "若方案已可确认，只返回一个完整 JSON 对象，提供非空 reply、ready=true、proposal.kind=design"
        "以及 proposal.blueprint 的完整蓝图。若确实需要澄清，按原协议给出问题并保持 ready=false。"
    )
    if target:
        instructions += (f"固定总页数为 {target} 页。逐项数 proposal.blueprint 各章 slides，"
                         "封面和独立章节页计入总数，缺页以有实质内容的页面补齐。")
    return instructions
