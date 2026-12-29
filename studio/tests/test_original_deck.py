import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
sys.path.insert(0, str(STUDIO.parent / "ppt-master/skills/ppt-master/scripts"))

from beautify_inventory import build_inventory
from pptx_ooxml.analyzer import analyze_pptx

from original_deck import _data_signature, verify_beautify


class OriginalDeckTest(unittest.TestCase):
    def test_beautify_cannot_add_visible_text_to_frozen_baseline(self):
        original = STUDIO / "tests/fixtures/minimal.pptx"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            baseline = root / "frozen.json"
            baseline.write_text(json.dumps(build_inventory(analyze_pptx(original), {})))
            verify_beautify(original, baseline, True)
            changed = root / "changed.pptx"
            with zipfile.ZipFile(original) as source, zipfile.ZipFile(changed, "w") as output:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "ppt/slides/slide1.xml":
                        data = data.replace(b"STUDIO_FIXTURE_TEXT", b"STUDIO_FIXTURE_TEXT NEW MESSAGE")
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, "新增、遗漏或换页"):
                verify_beautify(changed, baseline, True)

    def test_chart_series_and_table_rows_cannot_reassign_numeric_values(self):
        source = {"charts":[{"categories":["Q1","Q2"],"series":[{"name":"Budget","values":[12,24]}]}],
                  "tables":[{"cells":[["Q1","12"],["Q2","24"]]}]}
        swapped_chart = {**source, "charts":[{"categories":["Q1","Q2"],
                         "series":[{"name":"Budget","values":[24,12]}]}]}
        swapped_rows = {**source, "tables":[{"cells":[["Q2","24"],["Q1","12"]]}]}
        self.assertNotEqual(_data_signature(source), _data_signature(swapped_chart))
        self.assertNotEqual(_data_signature(source), _data_signature(swapped_rows))
