"""Workers divide declared slots and leave exhausted work to the parent session."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine_core import isolation, page_workers
from test_fidelity import slide


class PageWorkersTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.project = self.root / "projects/deck"
        self.slides = self.project / "svg_output"
        self.slides.mkdir(parents=True)
        for name in ("01_Cover.svg", "02_Anchor.svg"):
            (self.slides / name).write_bytes(slide())
        for name in ("design_spec.md", "spec_lock.md"):
            (self.project / name).write_text("locked")
        self.outline = [{"page": i, "title": f"Slide {i}"} for i in range(1, 11)]
        self.events = []

    def dispatch(self, early_check):
        return page_workers.dispatch(self.outline, parent=self.root, project=self.project, command=[],
                                     env={}, python=sys.executable, resources=[], deadline=time.monotonic() + 500,
                                     cancelled=threading.Event(), early_check=early_check,
                                     on_merge=lambda: self.events.append("preview"))

    def test_waves_reach_early_gate_and_preserve_anchors(self):
        barrier = threading.Barrier(2)
        assignment = []

        def batch(rows, **_):
            slots = [row["page"] for row in rows]
            assignment.append(slots)
            if min(slots) < 6:
                barrier.wait(timeout=2)
            return {slot: (f"{slot:02}_Title.svg", slide(str(slot))) for slot in slots}

        def check():
            self.assertEqual(len(list(self.slides.glob("*.svg"))), 5)
            self.events.append("early")
            return True

        with patch.object(page_workers, "render_batch", side_effect=batch):
            self.assertEqual(self.dispatch(check), list(range(3, 11)))
        self.assertEqual(sorted(assignment), [[3, 4], [5], [6, 7], [8, 9], [10]])
        self.assertEqual((self.slides / "02_Anchor.svg").read_bytes(), slide())
        self.assertEqual(self.events.count("early"), 1)

    def test_provider_failure_does_not_overwrite_anchor_or_start_later_wave(self):
        with patch.object(page_workers, "render_batch", side_effect=OSError("no slot")) as run:
            self.assertEqual(self.dispatch(lambda: self.fail("early gate requires five pages")), [])
            self.assertEqual(run.call_count, 2)
        self.assertEqual(len(list(self.slides.glob("*.svg"))), 2)

    def test_isolated_worker_imports_only_assigned_output(self):
        if not isolation.capability()["available"]:
            self.skipTest("This test requires the platform task sandbox")
        (self.root / ".studio-runtime.json").write_text("[]")
        script = """
from pathlib import Path
import sys
cwd = Path.cwd()
assert sys.stdin.read().endswith(']'), 'Worker did not receive the confirmed roster'
deck = cwd / 'projects/deck/svg_output'
(deck / '02_Anchor.svg').write_text('changed in a private workspace')
(deck / '07_Unassigned.svg').write_bytes(RAW)
(deck / '03_Correct.svg').write_bytes(RAW)
raise SystemExit(9)
""".replace("RAW", repr(slide()))
        slots = page_workers.render_batch(self.outline[2:3], parent=self.root, project=self.project,
                                          command=[sys.executable, "-c", script], env={"PATH": "/bin:/usr/bin"},
                                          python=sys.executable, resources=[], deadline=time.monotonic() + 15,
                                          cancelled=threading.Event(), anchor_names=["01_Cover.svg", "02_Anchor.svg"])
        self.assertEqual(slots, {3: ("03_Correct.svg", slide())})
        self.assertEqual((self.slides / "02_Anchor.svg").read_bytes(), slide())
        self.assertFalse((self.slides / "07_Unassigned.svg").exists())

    def test_dispatch_requires_new_standard_confirmed_contiguous_outline(self):
        job = {"mode": "dialog", "agentPhase": "produce", "qualityOutline": self.outline, "targetPages": 10}
        self.assertEqual(page_workers.roster(job), self.outline)
        self.assertFalse(page_workers.roster(dict(job, mode="image")))
        self.assertFalse(page_workers.roster(dict(job, targetPages=8)))
        self.assertFalse(page_workers.roster(dict(job, qualityOutline=self.outline[:-1])))
