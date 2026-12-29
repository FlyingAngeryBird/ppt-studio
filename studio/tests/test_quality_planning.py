import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine_core import prompts
from sources import expert_styles, topic_research


class QualityPlanningTest(unittest.TestCase):
    def test_internal_knowledge_share_requires_external_evidence(self):
        job = {"mode": "dialog", "agentPhase": "design", "titlePrompt": "内部知识分享：管理方法，仅作框架"}
        raw = {"schema": "ppt-studio.research-receipt.v1", "outcome": "sufficient", "facts": [],
               "gaps": [], "queries": [], "basis": {"kind": "no_external_facts", "reason": "内部分享"}}
        with self.assertRaisesRegex(ValueError, "摘录未在"):
            topic_research.merge(job, json.dumps(raw))
        notice = dict(job, titlePrompt="公司放假通知")
        raw["basis"] = {"kind": "no_external_facts", "scope": "internal", "source": "conversation",
                        "excerpt": "公司放假通知", "reason": "只安排内部日程。"}
        self.assertEqual(topic_research.merge(notice, json.dumps(raw))["basis"], raw["basis"])

    def test_expert_methods_match_bundled_distribution(self):
        root = Path(__file__).resolve().parents[2] / "ppt-master/skills/ppt-master/templates/styles"
        self.assertEqual(set(expert_styles.METHODS), set(json.loads((root / "styles_index.json").read_text())))
        job = {"mode": "dialog", "goal": "向管理层进行技术架构评审"}
        self.assertIsNone(expert_styles.recommend(job))
        self.assertEqual(expert_styles.recommend(dict(job, options={"expertStyle": "operating-review"})),
                         "operating-review")
        self.assertIsNone(expert_styles.recommend(dict(job, goal="面向高管的行业科普",
                                                       titlePrompt="面向企业管理层内部知识分享")))
        for mode in ("beautify", "image", "edit", "extract"):
            self.assertIsNone(expert_styles.recommend(dict(job, mode=mode)))
        self.assertIsNone(expert_styles.recommend(dict(job, template="selected")))

    def test_outline_preserves_evidence_and_carrier(self):
        page = {"page": 1, "title": "人工交接决定处理时长", "focus": "排队时间",
                "evidence": "F003 记录实际工单样本", "carrier": "流程图"}
        result = prompts._sanitize_proposal(None, {"outline": [page]}, "design")
        self.assertEqual(result["outline"], [page])
