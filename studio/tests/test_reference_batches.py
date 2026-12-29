import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sources import authority, references


BUNDLED = Path(__file__).resolve().parents[2] / "ppt-master/skills/ppt-master"


class ReferenceBatchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        (self.work / "tmp").mkdir()
        self.skill = self.work / "skills/ppt-master"
        self.role = {"mode": "dialog", "profile": "standard"}

    def select(self, job, **kwargs):
        batches = authority.select(job, references._catalog(), **kwargs)
        return {batch.name: batch.documents for batch in batches if batch.documents}

    def stage_documents(self, job, **kwargs):
        names = {name for group in self.select(job, **kwargs).values() for name in group}
        for name in names:
            target = self.skill / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(BUNDLED / name, target)
        return names

    def test_standard_turns_only_load_the_current_phase(self):
        goal = self.select({**self.role, "agentPhase": "goal"}, research=True)
        self.assertEqual(set(goal), {"goal"})
        self.assertNotIn(authority.QUICK, goal["goal"])
        design = self.select({**self.role, "agentPhase": "design"}, research=True, template_kinds=("brand",))
        self.assertEqual(set(design), {"entry", "research", "plan"})
        self.assertIn(authority.DEFAULT, design["entry"])
        self.assertIn(authority.RESEARCH, design["research"])
        self.assertIn("references/strategist-template.md", design["plan"])
        closed = self.select({**self.role, "agentPhase": "design"})
        self.assertNotIn("research", closed)
        self.assertNotIn(authority.TEMPLATE, closed["plan"])
        produce = self.select({**self.role, "agentPhase": "produce"})
        self.assertIn("references/executor-base.md", produce["author"])
        self.assertIn(authority.NOTES, produce["finish"])
        revise = self.select({**self.role, "agentPhase": "revise"}, research=True)
        self.assertEqual(set(revise), {"entry", "research"})

    def test_profiles_and_postprocess_stay_with_their_own_route(self):
        image = self.select({"mode": "image", "profile": "quick"})
        self.assertIn(authority.IMAGE, image["entry"])
        self.assertIn(authority.QUICK, image["entry"])
        self.assertNotIn(authority.DEFAULT, image["entry"])
        beautify = self.select({"mode": "beautify", "profile": "quick"})
        self.assertIn(authority.QUICK, beautify["entry"])
        self.assertIn(authority.BEAUTIFY, beautify["entry"])
        native = self.select({"mode": "edit"})
        self.assertIn(authority.NATIVE, native["entry"])
        self.assertNotIn(authority.QUICK, native["entry"])
        self.assertNotIn("plan", native)
        extract = self.select({"mode": "extract", "templateKind": "style"})
        self.assertIn(authority.EXTRACT, extract["entry"])
        self.assertEqual(set(extract), {"entry", "extract-style"})
        self.assertEqual(self.select({"mode": "dialog", "exportSource": "older"}), {})
        redo = self.select({"mode": "edit", "postprocess": {"action": "redo", "native": True}})
        self.assertIn(authority.NATIVE, redo["entry"])
        self.assertEqual(self.select({"mode": "edit", "postprocess": {"action": "light-edit"}}), {})

    def test_optional_documents_follow_effective_options_and_template_structure(self):
        base = {"mode": "doc", "profile": "quick"}
        disabled = self.select({**base, "prompt": "输出演示文稿，无需导出视频", "options": {
            "animations": "none", "speakerNotes": False, "visualReview": False,
        }})
        self.assertNotIn("finish", disabled)
        self.assertNotIn(authority.ANIMATIONS, disabled["author"])
        self.assertNotIn(authority.VIDEO, disabled["plan"])
        enabled = self.select({**base, "prompt": "制作视频", "options": {
            "animations": "custom", "visualReview": True, "narrationAudio": True,
            "nativeCharts": True, "narrativeMode": "pyramid", "visualStyle": "swiss-minimal",
        }}, template_kinds=("layout",))
        self.assertIn(authority.VIDEO, enabled["plan"])
        self.assertIn(authority.ANIMATIONS, enabled["author"])
        self.assertIn(authority.NATIVE_DATA, enabled["author"])
        self.assertIn("references/visual-styles/swiss-minimal.md", enabled["plan"])
        self.assertIn("references/modes/pyramid.md", enabled["plan"])
        self.assertNotIn("references/visual-styles/memphis.md", enabled["plan"])
        self.assertIn("references/executor-structured.md", enabled["author"])
        self.assertTrue(set((*authority.REVIEW, authority.AUDIO, authority.NOTES, authority.CUSTOM_MOTION))
                        <= set(enabled["finish"]))
        with self.assertRaises(ValueError):
            self.select({**base, "options": {"visualStyle": "../executor-base"}})

    def test_all_documents_reassemble_verbatim_across_native_read_windows(self):
        job = {"mode": "doc", "profile": "quick", "options": {"animations": "custom"}}
        names = self.stage_documents(job, research=True)
        guide = references.prepare(job, self.skill, self.work, research=True)
        folder = self.work / "tmp/reference-batches"
        self.assertIn("author-02.md", guide)
        actual = {}
        for path in sorted(folder.glob("*.md")):
            packet = path.read_bytes()
            self.assertLessEqual(len(packet), references.MAX_PACKET_BYTES)
            self.assertLessEqual(packet.count(b"\n") + 1, references.MAX_PACKET_LINES)
            self.assertLessEqual(
                max(len(line.encode("utf-16-le")) // 2 for line in packet.decode("utf-8").splitlines()),
                references.MAX_SOURCE_LINE,
            )
            for item in packet.split(b"\n\n---\nSource: skills/ppt-master/")[1:]:
                heading, content = item.split(b"\n\n", 1)
                name = re.split(rb", lines? ", heading)[0].decode()
                actual[name] = actual.get(name, b"") + content
        self.assertEqual(actual, {name: (BUNDLED / name).read_bytes() for name in names})

    def test_added_table_patterns_keep_registered_prototypes_as_authority(self):
        job = {**self.role, "agentPhase": "produce"}
        self.stage_documents(job)
        guide = references.prepare(job, self.skill, self.work)
        self.assertIn(references.TABLE_PATTERNS.as_posix(), guide)
        pattern = (self.work / references.TABLE_PATTERNS).read_text()
        self.assertIn("table/metric_table", pattern)
        self.assertIn("table/hierarchical_table", pattern)

    def test_inline_entry_preserves_complete_source_and_later_stage_reads(self):
        for phase in (None, "design", "produce"):
            with self.subTest(phase=phase):
                job = {**self.role, "agentPhase": phase}
                self.stage_documents(job)
                guide = references.prepare(job, self.skill, self.work, inline_entry=True)
                entry = self.select(job)["entry"]
                expected = "".join(f"\n\n---\nSource: skills/ppt-master/{name}\n\n" + (BUNDLED / name).read_text()
                                   for name in entry)
                self.assertIn("=== 已校验的入口原文 ===" + expected + "\n=== 入口原文结束 ===", guide)
                self.assertNotIn("reference-batches/entry-", guide)
                self.assertIn("reference-batches/plan-", guide)
                self.assertTrue((self.work / "tmp/reference-batches/entry-01.md").exists())

        with patch.object(references, "MAX_INLINE_ENTRY_BYTES", 10):
            guide = references.prepare(job, self.skill, self.work, inline_entry=True)
        self.assertNotIn("=== 已校验的入口原文 ===", guide)
        self.assertIn("reference-batches/entry-01.md", guide)

    def test_missing_changed_or_linked_required_documents_fail_before_packets(self):
        job = {**self.role, "agentPhase": "goal"}
        self.stage_documents(job)
        name = authority.PLAN_CORE[0]
        file = self.skill / name
        file.unlink()
        with self.assertRaisesRegex(ValueError, "缺失或归属无效"):
            references.prepare(job, self.skill, self.work)
        file.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "完整性校验失败"):
            references.prepare(job, self.skill, self.work)
        file.unlink()
        file.symlink_to(BUNDLED / name)
        with self.assertRaisesRegex(ValueError, "缺失或归属无效"):
            references.prepare(job, self.skill, self.work)
        self.assertFalse((self.work / "tmp/reference-batches").exists())
