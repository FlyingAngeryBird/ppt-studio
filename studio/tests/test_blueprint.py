import copy
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from design_system import blueprint


def example_blueprint():
    blocks = [
        {"heading": "定义输入边界", "body": "先登记样本的来源和采集窗口，让复核者能够定位造成偏差的具体输入。",
         "anchor": "样本清单"},
        {"heading": "保留基准样本", "body": "把未调整的样本单独存放，以便在两轮评估中使用相同的参照口径。",
         "anchor": "原始记录"},
        {"heading": "锁定交付责任", "body": "每项变化都指定下一轮的责任人，由该团队复现差异并登记异常条件。",
         "anchor": "对照记录"},
    ]
    comparisons = [
        {"heading": "锁定比较基线", "body": "按每轮开始前的记录建立基准值，让首次采集与后续复核有明确的比较起点。",
         "anchor": "开始前记录"},
        {"heading": "核验证据差距", "body": "发生读数差异时应先排除时间窗口和样本跨度变化，再确认差异能否复现。",
         "anchor": "窗口对照"},
    ]
    actions = [
        {"heading": "按时交接异常", "body": "当天未解决的异常由原复核者登记影响范围，并交给次日负责排查的人员。",
         "anchor": "当日登记"},
        {"heading": "安排双人复核", "body": "重大偏差需要两位复核人分别记录结果，达成一致之后再关闭对应问题。",
         "anchor": "复核确认"},
    ]
    return {
        "schema": blueprint.SCHEMA, "tone": "analytical",
        "thesis": "一致的样本定义让每轮结果可以由其他人复核",
        "sections": [
            {"title": "输入边界", "question": "哪些样本可以作为跨轮比较的依据？", "slides": [
                {"layout": "pillars", "title": "统一来源让跨轮对照可追溯", "lead": "把采集条件与参与团队一起记录。",
                 "takeaway": "先列出能覆盖差异的样本，再安排复核顺序。", "blocks": copy.deepcopy(blocks)}
            ]},
            {"title": "比较方法", "question": "怎样区分实际变化和复核过程带来的偏差？", "slides": [
                {"layout": "comparison", "title": "保留原始记录可以识别复核偏差", "lead": "对照两轮评估的共同条件和差异。",
                 "takeaway": "让参与两轮评估的团队联合检查差异最大的样本。", "blocks": copy.deepcopy(comparisons)}
            ]},
            {"title": "执行复核", "question": "谁负责复现异常并推动下一轮调整？", "slides": [
                {"layout": "actions", "title": "明确责任可缩短异常处理时间", "lead": "为每项变化明确交接的条件和接收团队。",
                 "takeaway": "先以小样本演练交接，再把流程扩到整批记录。", "blocks": copy.deepcopy(actions)}
            ]},
        ],
    }


class BlueprintTest(unittest.TestCase):
    def test_index_matches_exact_ordered_similarity_and_first_page(self):
        from random import Random

        rng = Random(42)
        values = ["", "！", "AＢＣ", "abc", "一" * 25, "一" * 21 + "二" * 4, "一" * 20 + "二" * 5]
        for _ in range(30):
            base = "".join(rng.choices("成本及风险指标304ABab", k=30))
            values.extend((base, base[::-1], base[:25] + "补充说明", base + "。"))
        index = blueprint._TextIndex()
        accepted = []
        for i, value in enumerate(values):
            page = i // 2 + 1
            prior = next((p for p, v in accepted if p != page and blueprint.repeats(value, v)), None)
            self.assertEqual(index.add(value, page), prior)
            if prior is None:
                accepted.append((page, value))

    def test_sections_themes_and_independent_evidence_roles(self):
        raw = example_blueprint()
        raw["sections"][0]["slides"][0]["blocks"][0]["evidence"] = [{"id": "F001", "role": "primary"}]
        raw["sections"][1]["slides"][0]["blocks"][0]["evidence"] = [{"id": "F001", "role": "context"}]
        deck = blueprint.deck_blueprint(raw, facts=[{"fact_id": "F001", "claim": "24 observations"}],
                                        target=3, visual_style="dark-tech", require_evidence=True)
        self.assertEqual(deck["theme"], "obsidian")
        self.assertEqual([page["page"] for page in blueprint.pages_of(deck)], [1, 2, 3])
        self.assertEqual(blueprint.pages_of(deck)[1]["eyebrow"], "比较方法")
        self.assertEqual(set(blueprint.theme_options()), set(blueprint.THEMES))

    def test_diagnostics_identify_too_short_or_repeated_arguments(self):
        raw = example_blueprint()
        page = raw["sections"][0]["slides"][0]
        page["blocks"][0]["body"] = "工具：调工具"
        with self.assertRaisesRegex(ValueError, "第 1 页模块 1 正文"):
            blueprint.deck_blueprint(raw)
        raw = example_blueprint()
        page = raw["sections"][0]["slides"][0]
        page["takeaway"] = page["title"] + "。"
        with self.assertRaisesRegex(ValueError, "决策启示重复"):
            blueprint.deck_blueprint(raw)

    def test_same_fact_alias_cannot_serve_as_primary_evidence_on_two_pages(self):
        raw = example_blueprint()
        for i, section in enumerate(raw["sections"][:2], 1):
            section["slides"][0]["blocks"][0]["evidence"] = [{"id": f"F00{i}", "role": "primary"}]
        facts = [{"fact_id": f"F00{i}", "claim": "There were 24 observations."} for i in (1, 2)]
        with self.assertRaisesRegex(ValueError, "第 2 页的 F002 已作为第 1 页"):
            blueprint.deck_blueprint(raw, facts=facts)

    def test_duplicate_primary_sentence_rejected_but_one_recap_allowed(self):
        raw = example_blueprint()
        first = raw["sections"][0]["slides"][0]["blocks"][0]
        second = raw["sections"][1]["slides"][0]["blocks"]
        second[0] = copy.deepcopy(first)
        with self.assertRaisesRegex(ValueError, "重复第 1 页的主论证正文"):
            blueprint.deck_blueprint(raw)
        second[0]["argumentRole"] = "recap"
        deck = blueprint.deck_blueprint(raw)
        self.assertEqual(blueprint.pages_of(deck)[1]["blocks"][0]["argumentRole"], "recap")

    def test_adjacent_charts_keep_duplicate_data_guard(self):
        raw = example_blueprint()
        first, second, _ = blueprint.pages_of(raw)
        second["blocks"].append(dict(first["blocks"][0], body="分区域核对销售成本后再将不同渠道的数字纳入成本表。"))
        for page, kind, name, values in ((first, "column", "收入", [100, 110]), (second, "line", "成本", [40, 55])):
            page.update(layout="chart", chart={"type":kind, "categories":["一月", "二月"],
                                               "series":[{"name":name, "values":values}]})
        blueprint.deck_blueprint(raw)
        second["chart"] = first["chart"]
        with self.assertRaisesRegex(ValueError, "核心数据"):
            blueprint.deck_blueprint(raw)

    def test_no_adjacent_duplicates_or_missing_section_boundaries(self):
        raw = example_blueprint()
        raw["sections"][1]["slides"][0]["layout"] = "pillars"
        raw["sections"][1]["slides"][0]["blocks"].append(raw["sections"][0]["slides"][0]["blocks"][2])
        with self.assertRaisesRegex(ValueError, "连续使用同一版式"):
            blueprint.deck_blueprint(raw)
        raw = example_blueprint()
        raw["sections"][0]["slides"] += [page for section in raw["sections"][1:] for page in section["slides"]]
        del raw["sections"][1:]
        with self.assertRaisesRegex(ValueError, "至少组织三个递进篇章"):
            blueprint.deck_blueprint(raw)

    def test_blind_test_hero_forms_and_unused_optional_fields_compile(self):
        from config import PM_ROOT
        from design_system.layouts import compile_slide

        decoration = "用一段超过二十四字的解释作为装饰标签只会干扰用户理解真正的页内要点"
        examples = [
            ("cover-image", None, None), ("cover-image", "", None),
            ("cover-image", decoration, None), ("cover-hero", {"value":"96%"}, "96%"),
            ("section", "03", "03"), ("section", decoration, None),
        ]
        for layout, hero, expected in examples:
            with self.subTest(layout=layout, hero=hero):
                raw = {"layout":layout, "title":"统一样本让结果可以比较", "lead":"本节解释数据如何进入同一复核流程。",
                       "hero":hero, "image":None, "notes":"  "}
                page, _ = blueprint.slide_blueprint(raw, 1, "核对流程", {})
                self.assertEqual(page.get("hero"), expected)
                self.assertTrue({"image", "notes"}.isdisjoint(page))
                svg = compile_slide(page, "analytics", 1, PM_ROOT).decode()
                if expected:
                    self.assertIn(f">{expected}<", svg)
                elif layout == "section":
                    self.assertIn(">01<", svg)
                self.assertNotIn(decoration, svg)
        raw["layout"] = "cover-hero"
        with self.assertRaisesRegex(ValueError, "1–24"):
            blueprint.slide_blueprint(raw, 1, "核对流程", {})

    def test_empty_fact_table_clears_hallucinated_ids_and_keeps_nonempty_strict(self):
        from engine_core import universal
        from sources import topic_research

        deck = example_blueprint()
        block = deck["sections"][0]["slides"][0]["blocks"][0]
        block["evidence"] = [{"id":"F001", "role":"primary"}]
        job = {"mode":"dialog", "researchBoundary":"closed"}
        self.assertEqual(blueprint.pages_of(universal.validated(deck, job))[0]["blocks"][0]["evidence"], [])
        self.assertIn("所有模块的 evidence 必须省略或留空", universal.protocol(job))
        job = {"mode":"dialog", "research":{"schema":topic_research.SCHEMA,
                  "facts":[{"fact_id":"F002", "claim":"一共有十四项记录。"}]}}
        self.assertIn("[F002]", universal.protocol(job))
        with self.assertRaisesRegex(ValueError, "合法事实编号：F002"):
            universal.validated(deck, job)

    def test_recheck_only_edited_page_and_invalidate_on_layout_changes(self):
        from config import PM_ROOT
        from engine_core import universal

        deck = blueprint.deck_blueprint(example_blueprint())
        with patch.object(universal, "_fit_digests", {}) as cache, \
                patch.object(universal, "compile_slide", wraps=universal.compile_slide) as compile_page:
            options = universal.feasible_themes(deck, PM_ROOT)
            self.assertEqual(compile_page.call_count, 15)
            self.assertEqual(universal.feasible_themes(deck, PM_ROOT, require_current=True), options)
            self.assertEqual(compile_page.call_count, 15)
            blueprint.pages_of(deck)[1]["title"] = "分别跟进每轮发现的异常原因"
            self.assertEqual(universal.feasible_themes(deck, PM_ROOT), options)
            self.assertEqual(compile_page.call_count, 20)
            self.assertTrue(all(args[0][2] == 2 for args in compile_page.call_args_list[-5:]))
            universal.feasible_themes(deck, PM_ROOT, image_usage=["ai"])
            self.assertEqual(compile_page.call_count, 35)
            deck["visualStyle"] = "ink-wash"
            universal.feasible_themes(deck, PM_ROOT, image_usage=["ai"])
            self.assertEqual(compile_page.call_count, 50)
            self.assertEqual(len(cache), 10)
            self.assertTrue(all(isinstance(k, bytes) and len(k) == 32 and v is None for k, v in cache.items()))

    def test_fit_skips_off_screen_edits_only(self):
        from config import PM_ROOT
        from engine_core import universal

        deck = universal.validated(example_blueprint(), {})
        row = blueprint.pages_of(deck)[0]
        with patch.object(universal, "_fit_digests", {}), \
                patch.object(universal, "compile_slide", wraps=universal.compile_slide) as compile_page:
            options = universal.feasible_themes(deck, PM_ROOT)
            self.assertEqual(compile_page.call_count, 15)
            row.update(notes="这段说明仅供讲者在现场参考。", imagePrompt="new illustration")
            self.assertEqual(universal.feasible_themes(deck, PM_ROOT), options)
            self.assertEqual(compile_page.call_count, 15)
            row["blocks"][0]["anchor"] = "复核记录"
            self.assertEqual(universal.feasible_themes(deck, PM_ROOT), options)
            self.assertEqual(compile_page.call_count, 20)

    def test_fit_never_reuses_failed_or_skipped_checks_and_bounds_memory(self):
        from config import PM_ROOT
        from engine_core import universal

        deck = blueprint.deck_blueprint(example_blueprint())
        with patch.object(universal, "_fit_digests", {}) as cache, \
                patch.object(universal, "compile_slide", side_effect=OSError("retry")):
            result = universal.feasible_themes(deck, PM_ROOT)
            self.assertIn("retry", result[deck["theme"]]["unavailable"])
            self.assertFalse(cache)
            with self.assertRaises(universal.PageCompileIssue):
                universal.feasible_themes(deck, PM_ROOT, require_current=True)
            with patch.object(universal, "compile_slide") as compile_page, patch.object(universal, "_FIT_LIMIT", 2):
                self.assertEqual(universal.feasible_themes(deck, PM_ROOT), blueprint.theme_options())
                self.assertEqual(compile_page.call_count, 15)
                self.assertEqual(len(cache), 2)

    def test_valid_schema_can_fail_theme_fit_before_confirmation(self):
        from config import PM_ROOT
        from engine_core.universal import feasible_themes

        raw = example_blueprint()
        raw["sections"][0]["slides"][0]["title"] = "逐页核对材料边界与主论点" * 7
        deck = blueprint.deck_blueprint(raw)
        choices = feasible_themes(deck, PM_ROOT)
        self.assertIn("第 1 页", choices[deck["theme"]]["unavailable"])
        self.assertTrue(all("文字区域需要" in option["unavailable"] for option in choices.values()))
