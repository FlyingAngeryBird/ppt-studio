"""Regression tests for versioned slide refinements."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import delivery
import postprocess


SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">
  <g fill="#456" font-size="26"><text y="28"><tspan>Current</tspan>
     <tspan style="font-size: 29px; fill:#112233; font-weight:bold">Draft</tspan></text></g>
  <rect x="100" width="20" height="30"/>
</svg>'''


class PostprocessTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "01.svg"
        self.path.write_bytes(SVG)

    def test_edit_preserves_other_runs_and_svg_geometry(self):
        fields = postprocess.editable_slide(self.path, SVG.decode())
        self.assertEqual(fields["fields"], [
            {"index":0, "text":"Current", "size":26.0, "color":"#445566"},
            {"index":1, "text":"Draft", "size":29.0, "color":"#112233"},
        ])
        self.assertIn('data-studio-text="1"', fields["svg"])
        edited = postprocess.edit_svg(self.path, [
            {"index":1, "text":"Ready & reviewed", "size":32, "color":"#663399"}
        ], fields["version"])
        tree = postprocess.svg_tree(edited)
        first, changed = postprocess.text_runs(tree)
        self.assertEqual(first.text, "Current")
        self.assertEqual(changed.text, "Ready & reviewed")
        self.assertEqual(changed.get("font-size"), "32")
        self.assertEqual(changed.get("fill"), "#663399")
        self.assertEqual(changed.get("style").strip(), "font-weight:bold")
        self.assertEqual(tree.find(postprocess.SVG + "rect").get("x"), "100")
        self.assertEqual(self.path.read_bytes(), SVG)

    def test_stale_or_invalid_properties_are_rejected(self):
        version = delivery.digest(self.path)
        self.path.write_bytes(SVG.replace(b"Draft", b"Newer"))
        with self.assertRaisesRegex(ValueError, "此页已更新"):
            postprocess.edit_svg(self.path, [{"index":1, "text":"Old"}], version)
        version = delivery.digest(self.path)
        for patch in ({"size":float("nan")}, {"color":"url(#pattern)"}, {"text":"\x00"},
                      {"transform":"translate(10)"}, {"index":True, "text":"X"}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                postprocess.edit_svg(self.path, [{"index":1, **patch}], version)

    def test_replacement_must_keep_canvas_and_static_svg(self):
        candidate = self.path.with_name("candidate.svg")
        for svg in (SVG.replace(b"1280", b"1234"),
                    SVG.replace(b"</svg>", b"<script>alert(1)</script></svg>"),
                    SVG.replace(b"<rect", b'<rect onload="alert(1)"')):
            candidate.write_bytes(svg)
            with self.assertRaises(ValueError):
                postprocess.replacement(self.path, candidate)
        candidate.write_bytes(SVG.replace(b"Draft", b"New"))
        self.assertIn(b"New", postprocess.replacement(self.path, candidate))

    def test_replacement_rejects_blank_content(self):
        candidate = self.path.with_name("candidate.svg")
        candidate.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720">'
                             '<defs><rect width="10" height="10"/></defs><g><text> </text></g></svg>')
        with self.assertRaisesRegex(ValueError, "没有可交付的幻灯片内容"):
            postprocess.replacement(self.path, candidate)
        self.assertEqual(self.path.read_bytes(), SVG)

    def test_native_text_mapping_ignores_master_and_uses_shape_identity(self):
        flat = '<svg xmlns="http://www.w3.org/2000/svg">' + (
            '<g data-pptx-object="shape" data-pptx-shape-scope="master" data-pptx-shape-id="2"><text>Brand</text></g>'
            '<g data-pptx-object="shape" data-pptx-shape-scope="slide" data-pptx-shape-id="2"><text>Title</text></g>'
            '<g data-pptx-object="shape" data-pptx-shape-scope="slide" data-pptx-shape-id="3"><text>Body</text></g>'
        ) + '</svg>'
        authoring = self.path.with_name("native.svg")
        native = '<svg xmlns="http://www.w3.org/2000/svg">' + (
            '<g data-pptx-object="shape" data-pptx-source-ref="slide:3"><text>Body</text></g>'
            '<g data-pptx-object="shape" data-pptx-source-ref="slide:2"><text>Title</text></g>'
        ) + '</svg>'
        self.path.write_text(flat, encoding="utf-8")
        authoring.write_text(native, encoding="utf-8")
        fields = postprocess.editable_slide(self.path, flat, native=True)["fields"]
        self.assertEqual([field["text"] for field in fields], ["Title", "Body"])
        updates = [{"index":0, "text":"Revised title"}]
        self.assertEqual(postprocess.map_native_updates(self.path, authoring, updates),
                         [{"index":1, "text":"Revised title"}])
        authoring.write_text(native.replace("Title", "Unmatched"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "无法与原稿"):
            postprocess.map_native_updates(self.path, authoring, updates)
