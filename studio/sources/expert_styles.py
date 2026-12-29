"""Route new presentations to one of the bundled editorial methods."""

METHODS = {
    "incident-postmortem": ("事故复盘",),
    "operating-review": ("经营复盘",),
    "technical-deepdive": ("技术架构",),
    "academic-research": ("学术研究",),
    "workshop-teaching": ("实操培训",),
    "product-launch": ("产品发布",),
    "solution-proposal": ("客户方案",),
    "investor-pitch": ("融资路演",),
    "creative-pitch": ("创意提案",),
    "duty-manual": ("作业手册",),
    "science-explainer": ("科学科普",),
    "narrative-keynote": ("主题演讲",),
    "mbb-consulting": ("战略咨询",),
    "consulting-decision": ("管理决策",),
}


def recommend(job):
    if (job.get("mode") not in {"dialog", "doc"} or job.get("agentPhase") in {"goal", "revise"}
            or any(job.get(k) for k in ("delivery", "postprocess", "exportSource", "templates", "template"))):
        return None
    selected = (job.get("options") or {}).get("expertStyle")
    if selected in METHODS:
        return selected
    return None
