"""Media requests are verified against actual PPTX page relationships."""
import io
import sys
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
import delivery


def _relationship(root, rid, kind, target, **attributes):
    ET.SubElement(root, f"{{{delivery.PACKAGE_RELS}}}Relationship", {
        "Id": rid, "Type": f"{delivery.DOCUMENT_RELS[0]}/{kind}", "Target": target, **attributes,
    })


def _wav():
    audio = io.BytesIO()
    with wave.open(audio, "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x01\x00" * 80)
    return audio.getvalue()


class DeliveryMediaTest(unittest.TestCase):
    def package(self, *, missing_note=False, issue=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        output = Path(temporary.name) / "media-test.pptx"
        with zipfile.ZipFile(STUDIO / "tests/fixtures/minimal.pptx") as source:
            parts = {name: source.read(name) for name in source.namelist()}
        manifest_path = "ppt/presentation.xml"
        manifest_rels = "ppt/_rels/presentation.xml.rels"
        content_path = "[Content_Types].xml"
        manifest = ET.fromstring(parts[manifest_path])
        manifest_relationships = ET.fromstring(parts[manifest_rels])
        content = ET.fromstring(parts[content_path])
        presentation_ns = delivery.PRESENTATION_NS[0]
        drawing_ns = delivery.DRAWING_NS[0]
        doc_rels = delivery.DOCUMENT_RELS[0]
        types_ns = delivery.CONTENT_TYPES
        roster = manifest.find(f"{{{presentation_ns}}}sldIdLst")
        slide1 = parts["ppt/slides/slide1.xml"]
        slide1_relationships = parts["ppt/slides/_rels/slide1.xml.rels"]
        # Make slide2 the first page so errors cannot use a filename as the page number.
        roster.insert(0, ET.Element(f"{{{presentation_ns}}}sldId", {
            "id": "257", f"{{{doc_rels}}}id": "rIdSecondPart",
        }))
        _relationship(manifest_relationships, "rIdSecondPart", "slide", "slides/slide2.xml")
        ET.SubElement(content, f"{{{types_ns}}}Override", {
            "PartName": "/ppt/slides/slide2.xml", "ContentType": delivery.SLIDE_TYPE,
        })
        ET.SubElement(content, f"{{{types_ns}}}Default", {"Extension": "wav", "ContentType": "audio/wav"})
        for i in (1, 2):
            slide = ET.fromstring(slide1)
            if i != 1 or issue != "unreferenced":
                ET.SubElement(slide, f"{{{drawing_ns}}}audioFile", {f"{{{doc_rels}}}link": "rIdAudio"})
            parts[f"ppt/slides/slide{i}.xml"] = ET.tostring(slide)
            rel_path = f"ppt/slides/_rels/slide{i}.xml.rels"
            rels = ET.fromstring(slide1_relationships)
            _relationship(rels, "rIdNote", "notesSlide", f"../notesSlides/notesSlide{i}.xml")
            if i == 1 and issue == "external":
                _relationship(rels, "rIdAudio", "audio", "https://example.com/narration.wav", TargetMode="External")
            else:
                _relationship(rels, "rIdAudio", "audio", f"../media/audio{i}.wav")
            parts[rel_path] = ET.tostring(rels)
            body = "" if i == 1 and missing_note else f"Speaker notes for slide part {i}"
            parts[f"ppt/notesSlides/notesSlide{i}.xml"] = (
                f'<p:notes xmlns:p="{presentation_ns}" xmlns:a="{drawing_ns}">'
                f'<p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>{body}</a:t></a:r></a:p>'
                "</p:txBody></p:sp></p:spTree></p:cSld></p:notes>"
            )
            ET.SubElement(content, f"{{{types_ns}}}Override", {
                "PartName": f"/ppt/notesSlides/notesSlide{i}.xml", "ContentType": delivery.NOTES_TYPE,
            })
            if i != 1 or issue != "missing":
                parts[f"ppt/media/audio{i}.wav"] = b"not audio bytes" if i == 1 and issue == "fake" else _wav()
        parts[manifest_path] = ET.tostring(manifest)
        parts[manifest_rels] = ET.tostring(manifest_relationships)
        parts[content_path] = ET.tostring(content)
        with zipfile.ZipFile(output, "w") as archive:
            for name, data in parts.items():
                archive.writestr(name, data)
        return output

    def test_media_package_and_manifest_order(self):
        valid = self.package()
        with zipfile.ZipFile(valid) as archive:
            delivery._validate_pptx(archive, 2)
        delivery.verify_requested_media(valid, speaker_notes=True, narration=True)
        with self.assertRaisesRegex(ValueError, "第 2 页缺少可读的演讲备注"):
            delivery.verify_requested_media(self.package(missing_note=True), speaker_notes=True)

    def test_missing_phantom_external_or_mislabeled_audio_is_rejected(self):
        for problem in ("missing", "unreferenced", "external", "fake"):
            with self.subTest(problem=problem):
                with self.assertRaisesRegex(ValueError, "第 2 页缺少内嵌旁白音频"):
                    delivery.verify_requested_media(self.package(issue=problem), narration=True)
