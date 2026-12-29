import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import materials


class MaterialsTest(unittest.TestCase):
    def test_parallel_jobs_can_reuse_one_atomically_published_conversion(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "source_to_md.py").touch()
            job = {"sources":["inputs/a/report.docx"]}
            cache = root / "cache"
            ready = threading.Barrier(2)

            def convert(command):
                source, output = Path(command[2]), Path(command[-1])
                work = source.parents[2]
                self.assertTrue(output.is_relative_to(work / "tmp"))
                self.assertFalse(output.is_relative_to(cache))
                output.write_text("同一份资料")
                ready.wait(timeout=3)

            def prepare(name):
                work = root / name
                path = work / job["sources"][0]
                path.parent.mkdir(parents=True)
                path.write_bytes(b"same upload")
                views, _ = materials.prepare(job, work, scripts, cache, sys.executable, convert)
                return (work / views[job["sources"][0]]).read_text()

            with ThreadPoolExecutor(max_workers=2) as workers:
                self.assertEqual(list(workers.map(prepare, ["planning", "production"])), ["同一份资料"] * 2)
            self.assertEqual(len(list(cache.iterdir())), 1)

    def test_reuses_each_conversion_without_merging_same_named_sources(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            scripts = root / "scripts"
            scripts.mkdir()
            (scripts / "source_to_md.py").touch()
            job = {"sources":["inputs/a/report.docx", "inputs/b/report.docx"]}
            calls = []

            def convert(command):
                source, output = Path(command[2]), Path(command[-1])
                calls.append(source.name)
                assets = output.with_name(f"{output.stem}_files")
                assets.mkdir()
                (assets / "figure.png").write_bytes(b"image")
                output.write_text(f"{source.read_text()}\n![]({assets.name}/figure.png)")

            for turn in ("goal", "design", "produce"):
                work = root / turn
                for index, name in enumerate(job["sources"]):
                    source = work / name
                    source.parent.mkdir(parents=True)
                    source.write_text(f"source {index}")
                prepared, imports = materials.prepare(job, work, scripts, root / "cache", sys.executable, convert)
                self.assertEqual([path.name for path in imports], ["report.docx","report.md","report_2.docx","report_2.md"])
                for index, relative in enumerate(prepared.values()):
                    path = work / relative
                    self.assertIn(f"source {index}", path.read_text())
                    self.assertIn(f"{path.stem}_files/figure.png", path.read_text())
                    self.assertTrue((path.parent / f"{path.stem}_files/figure.png").is_file())

            self.assertEqual(calls, ["report.docx", "report_2.docx"])

    def test_cancelled_conversion_keeps_unpublished_output_out_of_the_cache(self):
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch).resolve()
            work = root / "task"
            work.mkdir()
            (work / "source.docx").write_bytes(b"original")
            (work / "source_to_md.py").touch()
            cache = root / "cache"
            job = {"sources": ["source.docx"]}

            def cancelled(command):
                Path(command[-1]).write_text("Unpublished partial conversion")
                raise InterruptedError()

            with self.assertRaises(InterruptedError):
                materials.prepare(job, work, work, cache, sys.executable, cancelled)
            self.assertEqual(list(cache.iterdir()), [])
            self.assertEqual(list((work / "tmp").iterdir()), [])

            def convert(command):
                Path(command[-1]).write_text("Completed conversion")

            views, _ = materials.prepare(job, work, work, cache, sys.executable, convert)
            self.assertEqual((work / views["source.docx"]).read_text(), "Completed conversion")

    def test_archive_requires_both_sources_even_if_labels_match(self):
        with tempfile.TemporaryDirectory() as scratch:
            project = Path(scratch).resolve()
            sources = project / "sources"
            sources.mkdir()
            a = sources / "report.docx"
            b = sources / "report_2.docx"
            a.write_bytes(b"one")
            b.write_bytes(b"two")
            files = [("report.docx", materials.digest(path)) for path in (a, b)]
            materials.verify_archive(project, files)
            b.unlink()
            with self.assertRaisesRegex(materials.SourceReadError, "report.docx"):
                materials.verify_archive(project, files)
