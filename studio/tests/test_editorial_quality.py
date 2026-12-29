from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine_core import editorial
import test_fidelity
from test_fidelity import slide


def cards():
    boxes = "".join(f'<rect x="{x}" y="55" width="91" height="78" rx="6"/>' for x in (9, 113, 217))
    content = ''.join(f'<text x="{x}" y="78">快捷标签</text>' for x in (13, 117, 221))
    return slide().replace(b"</svg>", (boxes + content + "</svg>").encode())


class EditorialQualityTest(unittest.TestCase):
    def test_consecutive_cards_and_slogan_pages_are_rejected(self):
        pages = [("01.svg", slide()), *((f"{p:02}.svg", cards()) for p in range(2, 11))]
        job = {"mode": "dialog", "agentPhase": "produce", "qualityOutline": [{"page": 1}]}
        errors = editorial.diagnostics(job, pages)
        self.assertTrue(any("20%" in msg for msg in errors))
        self.assertTrue(any("相邻" in msg for msg in errors))
        self.assertTrue(any("正文论据" in msg for msg in errors))
        self.assertFalse(editorial.diagnostics(dict(job, mode="beautify"), pages))


class ArtDirectionReviewTest(unittest.TestCase):
    def test_rejected_revision_stays_rejected_until_redrawn(self):
        fixture = test_fidelity.FidelityTest()
        fixture.setUp()
        try:
            job = dict(fixture.job, agentPhase="produce", qualityOutline=[{"page": 1}])
            service = fixture.service(job)
            name = fixture.one.name
            decision = dict.fromkeys(editorial.ART_CHECKS, True)
            fixture.read_image(service, service.render()[0]["image"])
            with self.assertRaisesRegex(ValueError, "四项判断"):
                service.register()
            rejected = service.register(reviews={name: dict(decision, focus=False, issue="缺少视觉焦点")})
            self.assertIn(name, rejected["rework"])
            self.assertIn(name, service.register(reviews={name: decision})["rework"])
            fixture.one.write_bytes(slide("Independent judgement"))
            fixture.read_image(service, service.render()[0]["image"])
            self.assertEqual(service.register(reviews={name: decision}), {"registered": [name]})
        finally:
            fixture.doCleanups()
