import base64
import copy
import unittest
from io import BytesIO
from unittest.mock import patch
from urllib.parse import quote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from test_story_review import quarterly_deck
from design_system import blueprint, revisions
from config import PM_ROOT
from engine_core import draft_preview, universal
import test_p0_universal


def chart_edit(value):
    return {"page": 1, "series": 0, "index": 1, "value": value}


class DraftEditsTest(unittest.TestCase):
    def setUp(self):
        self.deck = universal.validated(quarterly_deck(), {})

    def edited(self, value, **extra):
        return revisions.edit(self.deck, {"chartEdits": [chart_edit(value)], **extra})

    def test_draw_requested_page_only_and_no_preview_for_notes(self):
        before = copy.deepcopy(self.deck)
        changed = self.edited(108)[0]
        result = draft_preview.comparison(self.deck, changed, PM_ROOT, 0)
        self.assertEqual((result["pages"], result["page"]), ([1], 1))
        for key, text in (("before", "增长10%"), ("after", "增长8%")):
            image = ET.fromstring(base64.b64decode(result[key], validate=True))
            self.assertEqual(image.get("viewBox"), "0 0 1280 720")
            self.assertIn(text, "".join(image.itertext()))
            self.assertIsNone(image.find(".//{*}metadata"))
        self.assertEqual(self.deck, before)
        for n in (1.0, True, -1, 2, 100000, {}, "1"):
            with self.assertRaises(ValueError):
                draft_preview.comparison(self.deck, changed, PM_ROOT, n)
        notes = copy.deepcopy(self.deck)
        blueprint.pages_of(notes)[1]["notes"] = "只更新讲稿，不修改画面。"
        with patch.object(universal, "compile_slide", side_effect=AssertionError):
            self.assertEqual(draft_preview.comparison(self.deck, notes, PM_ROOT, 0), {"pages": []})

    def test_drawing_is_optional_and_keeps_images_and_prompts_out(self):
        changed = self.edited(108)[0]
        for deck in (self.deck, changed):
            first = blueprint.pages_of(deck)[0]
            first.update(layout="cover-image", blocks=[], image="omitted-image.png",
                         imagePrompt="omitted-prompt", notes="omitted-notes", hero="本期")
        with patch("design_system.compiler.Slide.image", side_effect=AssertionError):
            result = draft_preview.comparison(self.deck, changed, PM_ROOT, 1)
        self.assertTrue(result["reserved"])
        self.assertNotIn(b"omitted-", base64.b64decode(result["after"]))
        for payload in (b"<svg><script>text</script></svg>", b"<svg onload='alert(1)'/>",
                        b"<svg><image href='test.png'/></svg>", b"bad input", b"x" * 300000):
            with patch.object(universal, "compile_slide", return_value=payload), self.assertLogs(level="WARNING"):
                result = draft_preview.comparison(self.deck, changed, PM_ROOT, 1)
            self.assertTrue(result["unavailable"])
            self.assertNotIn("after", result)
            self.assertNotIn("before", result)

    def test_edit_section_updates_cover_agenda_and_section_pages_only(self):
        raw = quarterly_deck()
        raw["sections"][0]["slides"].insert(0, {"layout": "cover-hero", "title": "先校验数据再决定投入",
                                                "lead": "复核证据后再决定下一步安排。", "hero": "分批复核"})
        raw["sections"][2]["slides"].insert(0, {"layout": "section", "title": "轮到各执行团队复核交接",
                                                "lead": "以下列出负责复核各项差异的人员。"})
        deck = universal.validated(raw, {})
        source = copy.deepcopy(deck)
        edits = [{"page": 4, "field": "section.title", "value": "复核责任与后续安排"},
                 {"page": 4, "field": "section.question", "value": "复核时分别由哪些团队签字？"}]
        draft, changes = revisions.edit(deck, {"textEdits": edits})
        checked = universal.validated(draft, {}, approved=True)
        self.assertEqual(len(changes), 2)
        self.assertEqual(source, deck)
        self.assertEqual(deck["sections"][:2], checked["sections"][:2])
        for slide in checked["sections"][2]["slides"]:
            self.assertEqual(slide["eyebrow"], edits[0]["value"])
        for n in (1, 4, 5):
            pair = draft_preview.comparison(deck, checked, PM_ROOT, n)
            self.assertEqual(pair["pages"], [1, 4, 5])
            preview = "".join(ET.fromstring(base64.b64decode(pair["after"])).itertext())
            self.assertIn(edits[0]["value"], preview)
            if n == 1:
                self.assertIn(edits[1]["value"], preview)
        for item in ({"page": 5}, {"page": 0}, {"page": True}, {"field": "section.slides"},
                     {"field": "sections.0.title"}, {"value": "短"}, {"value": "长" * 46}):
            with self.assertRaises(ValueError):
                revisions.edit(deck, {"textEdits": [{**edits[0], **item}]})
        with self.assertRaises(ValueError):
            revisions.edit(deck, {"textEdits": [edits[1], edits[1]]})
        changed, _ = revisions.edit(deck, {"textEdits": [dict(edits[1], value=deck["sections"][0]["question"])]})
        with self.assertRaisesRegex(ValueError, "同一问题"):
            universal.validated(changed, {}, approved=True)

    def test_chapter_number_links_and_override_follow_the_same_text_policy(self):
        self.deck["sections"][1]["title"] = "第二季度收入110万元"
        updated, changes = self.edited(108)
        self.assertEqual(updated["sections"][1]["title"], "第二季度收入108万元")
        self.assertTrue(any(row["linked"] and row["label"] == "章节名" for row in changes))
        updated, _ = self.edited(108, textEdits=[dict(page=2, field="section.title", value="复查本季原始记录")])
        self.assertEqual(updated["sections"][1]["title"], "复查本季原始记录")

    def test_explicit_dependency_updates_and_input_immutability(self):
        copy_before = copy.deepcopy(self.deck)
        changed, edits = self.edited(108)
        first, second, last = blueprint.pages_of(changed)
        self.assertEqual(first["chart"]["series"][0]["values"], [100, 108, 108])
        self.assertIn("增长8%", first["title"])
        self.assertIn("增长8%", changed["thesis"])
        self.assertIn("Q2 收入 108 万元", second["notes"])
        self.assertEqual(last, blueprint.pages_of(self.deck)[2])
        self.assertEqual(len(edits), 6)
        self.assertEqual(sum(it["linked"] for it in edits), 5)
        self.assertEqual(self.deck, copy_before)
        self.assertEqual(self.edited(108), (changed, edits))

    def test_rates_on_both_sides_and_sign_reversals(self):
        row = blueprint.pages_of(self.deck)[1]
        row["notes"] = "第三季度收入环比下降1.82%。第二季度收入环比增长10.0%。"
        self.assertIn("第三季度收入环比增长20.00%", blueprint.pages_of(self.edited(90)[0])[1]["notes"])
        self.assertIn("第二季度收入环比下降10.0%", blueprint.pages_of(self.edited(90)[0])[1]["notes"])
        self.assertIn("第三季度收入环比持平。", blueprint.pages_of(self.edited(108)[0])[1]["notes"])
        self.deck = self.edited(100)[0]
        self.assertIn("环比持平", self.deck["thesis"])
        self.assertIn("环比增长12%", self.edited(112)[0]["thesis"])
        self.assertIn("收入100.125万元", blueprint.pages_of(self.edited(100.125)[0])[0]["lead"])
        self.assertIn("下降5%", self.edited(95)[0]["thesis"])

    def test_percentage_points_and_half_up(self):
        slide = blueprint.pages_of(self.deck)[0]
        slide["chart"]["series"] = [{"name": "渗透率（%）", "values": [20, 24, 30]}]
        slide["title"] = "第二季度渗透率环比提高4.0个百分点"
        slide["lead"] = "第二季度渗透率环比增长20.0%，继续保留同批观测。"
        slide = blueprint.pages_of(self.edited(21.25)[0])[0]
        self.assertIn("提高1.3个百分点", slide["title"])
        self.assertIn("增长6.3%", slide["lead"])

    def test_invalid_inputs_and_writable_fields(self):
        for values in ({"page": 1.0}, {"page": True}, {"series": False}, {"index": -1}, {"page": 2},
                       {"value": None}, {"value": True}, {"value": ""}, {"value": "3"},
                       {"value": 1e20}, {"value": float("nan")}, {"value": float("inf")}, {"path": "images/x"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                revisions.edit(self.deck, {"chartEdits": [{**chart_edit(108), **values}]})
        for field in ("image", "evidence", "layout", "blocks.0.evidence", "blocks.99.body", "__class__", "title"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.edited(108, textEdits=[{"page": 1, "field": field, "value": "无效的字段内容"}])
        for payload in ({"chartEdits": [chart_edit(108)] * 2}, {}, {"chartEdits": [chart_edit(110)]},
                        {"chartEdits": [chart_edit(118)], "linkText": "yes"}, {"pageTitles": {"0": "无效的标题内容"}},
                        {"textEdits": "xxx"}, {"pageTitles": None}, {"chartEdits": [chart_edit(108)] * 300}):
            with self.assertRaises(ValueError):
                revisions.edit(self.deck, payload)

    def test_ambiguous_or_hypothetical_text_and_opt_out(self):
        page = blueprint.pages_of(self.deck)[1]
        page["notes"] = "若第二季度收入110万元，则按增长10%测算。华东第二季度收入110万元。"
        self.assertEqual(blueprint.pages_of(self.edited(108)[0])[1]["notes"], page["notes"])
        self.assertEqual(revisions.residuals(self.deck, self.edited(108)[0]), [{"page": 2, "label": "讲稿"}])
        self.assertEqual(len(self.edited(108, linkText=False)[1]), 1)
        page["chart"] = copy.deepcopy(blueprint.pages_of(self.deck)[0]["chart"])
        self.assertEqual(len(self.edited(108)[1]), 1)

    def test_zero_base_requires_specific_rewording(self):
        with self.assertRaisesRegex(ValueError, "基数"):
            revisions.edit(self.deck, {"chartEdits": [{**chart_edit(0), "index": 0}]})

    def test_link_explicit_additive_total_only_with_matching_components(self):
        page = blueprint.pages_of(self.deck)[0]
        block = page["blocks"][0]
        block["body"] = "第一季度收入100万元，第二季度收入110万元，两季合计210万元。"
        for old, expected in (("210", "208"), ("220", "220")):
            block["body"] = block["body"].replace("210", old)
            new = blueprint.pages_of(self.edited(108)[0])[0]["blocks"][0]["body"]
            self.assertIn("第二季度收入108万元，两季合计" + expected + "万元", new)

    def test_scoped_text_title_table_and_no_new_raw_blueprint(self):
        page = blueprint.pages_of(self.deck)[1]
        page["table"] = {"rows": [["待核", "20"]]}
        changes = [{"page": 2, "field": "notes", "value": "补充新的核对步骤。"},
                   {"page": 2, "field": "table.0.1", "value": "21"},
                   {"page": 2, "field": "blocks.0.anchor", "value": "抽样记录"}]
        updated, edits = self.edited(108, pageTitles={"1": "第二季度收入环比增长8%"}, textEdits=changes,
                                     blueprint={"schema": "replace"})
        new_page = blueprint.pages_of(updated)[1]
        self.assertEqual(new_page["table"]["rows"][0][1], "21")
        self.assertEqual(new_page["notes"], changes[0]["value"])
        self.assertEqual(new_page["blocks"][0]["anchor"], "抽样记录")
        self.assertEqual(updated["schema"], blueprint.SCHEMA)
        self.assertNotEqual(revisions.digest("one", self.deck, updated, edits),
                            revisions.digest("two", self.deck, updated, edits))


class DraftEditHttpTest(unittest.TestCase):
    def setUp(self):
        self.h = test_p0_universal.UniversalGenerationTest()
        with patch.object(test_p0_universal, "example_blueprint", return_value=quarterly_deck()):
            self.h.setUp()
        self.addCleanup(self.h.tearDown)
        goal = self.h.turn("message", text="闭卷整理季度收入的复核安排")
        status, _ = self.preview(goal, {"chartEdits": [chart_edit(108)]})
        self.assertEqual(status, 400)
        self.source = self.h.turn("confirm", goal["id"])
        self.assertTrue(self.source["approvalReady"], self.source.get("error"))

    def preview(self, source, confirmed):
        return self.h.req("/api/blueprint-preview", "POST", {"previous": source["id"], "confirmed": confirmed})

    def verify_download(self, job, amount):
        status, data = self.h.req("/api/file?path=" + quote(job["artifacts"]["pptx"]))
        self.assertEqual(status, 200)
        with ZipFile(BytesIO(data)) as package:
            self.assertIsNone(package.testzip())
            slide = ET.fromstring(package.read("ppt/slides/slide1.xml"))
            self.assertIn(f"收入环比增长{amount-100}%", "".join(slide.itertext()))
            notes = ET.fromstring(package.read("ppt/notesSlides/notesSlide2.xml"))
            self.assertIn(f"Q2 收入 {amount} 万元", "".join(notes.itertext()))
            chart = next(f for f in package.namelist() if f.startswith("ppt/charts/chart") and f.endswith(".xml"))
            points = ET.fromstring(package.read(chart)).findall(".//{*}numCache/{*}pt/{*}v")
            self.assertEqual([float(x.text) for x in points], [100, amount, 108])
            book = next(f for f in package.namelist() if f.endswith(".xlsx"))
            with ZipFile(BytesIO(package.read(book))) as workbook:
                sheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(float(sheet.find(".//{*}c[@r='B3']/{*}v").text), amount)

    def test_preview_revision_binding_and_download(self):
        h, source = self.h, self.source
        payload = {"chartEdits": [chart_edit(108)], "options": {"theme": "obsidian"}}
        state = h.s.JOBS_STATE
        original = copy.deepcopy(state[source["id"]]["proposal"])
        count = len(state)
        status, result = self.preview(source, payload)
        self.assertEqual(status, 200, result)
        self.assertEqual(len(result["changes"]), 6)
        self.assertEqual(result["review"]["items"], [])
        self.assertEqual(result["residuals"], [])
        self.assertNotIn("layoutPreview", result)
        for requested, expected in ((0, 1), (2, 2), (3, 3)):
            status, pair = h.req("/api/blueprint-preview", "POST",
                                 {"previous": source["id"], "confirmed": payload, "previewPage": requested})
            self.assertEqual(status, 200)
            layout = pair.pop("layoutPreview")
            self.assertEqual(layout["pages"], [1, 2, 3])
            self.assertEqual(layout["page"], expected)
            self.assertNotEqual(layout["before"], layout["after"])
            self.assertEqual(pair, result)
        self.assertEqual(len(state), count)
        self.assertNotIn("nextTurn", state[source["id"]])
        for extra in ({}, {"reviewToken": "stale"},
                      {"reviewToken": result["reviewToken"], "chartEdits": [chart_edit(105)]}):
            status, error = h.req("/api/agent-turns", "POST", {"action": "confirm", "previous": source["id"],
                                                                "confirmed": {**payload, **extra}})
            self.assertEqual(status, 409, error)
        self.assertEqual(len(state), count)
        accepted = h.turn("confirm", source["id"], confirmed={**payload, "reviewToken": result["reviewToken"]})
        job, _ = h.published(accepted["id"])
        self.assertEqual(job["universalAuthoring"]["theme"], "obsidian")
        self.assertEqual(state[source["id"]]["proposal"], original)
        self.assertEqual(self.preview(source, payload)[0], 409)
        self.verify_download(job, 108)

    def test_notes_only_revision_keeps_all_svg_and_updates_downloaded_notes(self):
        h = self.h
        source, folder = h.published(h.turn("confirm", self.source["id"])["id"])
        route = f"/api/jobs/{source['id']}/draft"
        note = "讲述这页时先请团队确认统计窗口，再核对同一批样本，最后说明复核步骤。"
        changes = {"textEdits": [{"page": 2, "field": "notes", "value": note}]}
        status, result = h.req(route, "POST", {"action": "preview", "confirmed": changes})
        self.assertEqual(status, 200, result.get("error"))
        changes["reviewToken"] = result["reviewToken"]
        status, result = h.req(route, "POST", {"action": "copy", "confirmed": changes})
        self.assertEqual(status, 201, result.get("error"))
        job, updated = h.published(result["id"])
        self.assertEqual(job["universalAuthoring"]["compiledPages"], 0)
        self.assertEqual(job["universalAuthoring"]["preservedPages"], 3)
        self.assertEqual(h.slide_bytes(folder), h.slide_bytes(updated))
        for item, expected in ((source, False), (job, True)):
            status, data = h.req("/api/file?path=" + quote(item["artifacts"]["pptx"]))
            self.assertEqual(status, 200)
            with ZipFile(BytesIO(data)) as package:
                body = "".join(ET.fromstring(package.read("ppt/notesSlides/notesSlide2.xml")).itertext())
                self.assertEqual(note in body, expected)
                self.assertEqual("Q2 收入 110 万元" in body, not expected)

    def test_published_copy_from_both_profiles_keeps_original_and_unrelated_page(self):
        h = self.h
        for profile in ("quick", "standard"):
            with self.subTest(profile=profile):
                jid = (h.task("闭卷整理季度收入的复核安排", mode="dialog", profile="quick", pages=3,
                              ratio="ppt169", options={"speakerNotes": True, "imageUsage": ["none"],
                                                      "nativeCharts": True, "animations": "none"})
                       if profile == "quick" else h.turn("confirm", self.source["id"])["id"])
                source, folder = h.published(jid)
                self.assertIn("copy_draft", source["actions"])
                route = f"/api/jobs/{jid}/draft"
                before = (h.s.ROOT / source["artifacts"]["pptx"]).read_bytes()
                last = (folder / "svg_output/03_actions.svg").read_bytes()
                status, draft = h.req(route, "POST", {"action": "open"})
                self.assertEqual(status, 200, draft.get("error"))
                self.assertEqual(draft["blueprint"]["thesis"], quarterly_deck()["thesis"])
                confirmed = {"chartEdits": [chart_edit(108)]}
                status, result = h.req(route, "POST", {"action": "preview", "confirmed": confirmed, "previewPage": 1})
                self.assertEqual(status, 200, result.get("error"))
                self.assertEqual(result["layoutPreview"]["pages"], [1])
                self.assertIn("增长8%", base64.b64decode(result["layoutPreview"]["after"]).decode())
                confirmed["reviewToken"] = result["reviewToken"]
                body = {"action": "copy", "confirmed": confirmed}
                illegal = dict(body, confirmed=dict(confirmed, options={"visualReview": False}))
                self.assertEqual(h.req(route, "POST", illegal)[0], 400)
                status, result = h.req(route, "POST", body)
                self.assertEqual(status, 201, result.get("error"))
                self.assertNotIn("draftCopy", result)
                self.assertEqual(h.req(route, "POST", body)[1]["id"], result["id"])
                new, changed = h.published(result["id"])
                self.assertNotEqual(source["project"], new["project"])
                self.assertNotEqual(folder, changed)
                self.assertNotIn("nextTurn", h.s.JOBS_STATE[jid])
                self.assertGreaterEqual(new["universalAuthoring"]["preservedPages"], 1)
                self.assertEqual((changed / "svg_output/03_actions.svg").read_bytes(), last)
                self.assertEqual((h.s.ROOT / source["artifacts"]["pptx"]).read_bytes(), before)
                self.verify_download(source, 110)
                self.verify_download(new, 108)
                path = folder / "analysis/studio-deck-blueprint.json"
                prior = path.read_bytes()
                path.write_bytes(prior.replace(b"110", b"111"))
                self.assertEqual(h.req(route, "POST", body)[0], 409)
                path.write_bytes(prior)
                (folder / "svg_output/03_actions.svg").write_bytes(last + b"\n")
                self.assertEqual(h.req(route, "POST", {"action": "open"})[0], 409)
