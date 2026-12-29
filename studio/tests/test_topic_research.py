import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDIO))
from sources import topic_research as research


def receipt(claim="The first measurement is 12.5%.", *, gap="Measurement", url="https://example.org/report"):
    return {"schema": "ppt-studio.research-receipt.v1", "outcome": "verified", "topic": "Measurement",
            "baseline": "The user gave only a topic.", "queries": ["measurement original report"],
            "gaps": [{"gap": gap, "status": "covered"}],
            "facts": [{"claim": claim, "source_url": url, "source_title": "Measurement Report",
                       "excerpt": claim, "gap": gap}]}


def sufficient(basis=None, *, gaps=()):
    return {**receipt(), "outcome": "sufficient", "facts": [], "gaps": list(gaps), "queries": [], "basis": basis}


class TopicResearchTest(unittest.TestCase):
    job = {"id": "job_fixture", "mode": "dialog", "agentPhase": "design", "titlePrompt": "Measurement"}

    def test_topic_plan_needs_evidence_and_closed_plan_uses_current_corpus(self):
        job = self.job
        self.assertEqual(research.stage({**job, "agentPhase": "goal"}), "identify")
        self.assertEqual(research.stage(job), "research")
        self.assertIsNone(research.stage({**job, "mode": "beautify"}))
        self.assertIn("尚未完成", research.plan_status(job, replied=True, reset_goal=False))
        self.assertIsNone(research.plan_status(job, replied=True, reset_goal=True))
        for brief in ("Measurement", "Detailed scope and background.\n" * 30):
            for sources in ([], ["brief.txt"]):
                basisless = {**job, "titlePrompt": brief, "sources": sources}
                with self.assertRaisesRegex(ValueError, "缺少依据说明"):
                    research.merge(basisless, json.dumps(sufficient()))
        closed = {**job, "titlePrompt": "闭卷制作报告", "research": research.merge(job, json.dumps(receipt()))}
        self.assertIsNone(research.stage(closed))
        self.assertIsNone(research.inherited(closed))
        self.assertIsNone(research.plan_status(closed, replied=True, reset_goal=False))

    def test_sufficient_requires_supplied_excerpt_or_an_explicit_no_external_facts_basis(self):
        quote = "The pilot passed at 12.5%."
        provided = {"kind": "provided", "source": "conversation", "excerpt": quote, "reason": "Only report the supplied pilot figure."}
        story = {"kind": "no_external_facts", "scope": "fictional", "source": "conversation",
                 "excerpt": "Draft a fictional storyboard", "reason": "Fictional storyboard for a made-up team, without factual claims."}

        def status(job, payload, **kwargs):
            try:
                data = research.merge(job, json.dumps(payload), **kwargs)
            except ValueError as exc:
                return str(exc)
            return research.plan_status({**job, "research": data, "researchRecorded": True}, replied=True, reset_goal=False)

        self.assertIsNone(status({**self.job, "titlePrompt": quote}, sufficient(provided)))
        self.assertIsNone(status({**self.job, "confirmedMaterial": quote}, sufficient(provided)))
        self.assertIsNone(status({**self.job, "titlePrompt": "Draft a fictional storyboard"}, sufficient(story)))
        self.assertIn("摘录未在", status({**self.job, "context": [{"role": "agent", "text": quote}]}, sufficient(provided)))
        self.assertIn("摘录未在", status({**self.job, "agentAction": "confirm", "prompt": quote}, sufficient(provided)))
        self.assertIn("缺少", status(self.job, sufficient({**story, "reason": ""})))

        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            source = work / "intake doc.md"
            source.write_text(f"## Result\n{quote}\n", encoding="utf-8")
            payload = sufficient({**provided, "source": source.name})
            prepared = {**self.job, "preparedSources": {"source.docx": source.name}}
            self.assertIsNone(status(prepared, payload, work=work))
            self.assertIn("摘录未在", status(self.job, payload, work=work))
            source.write_text("No data in this file.", encoding="utf-8")
            self.assertIn("摘录未在", status(prepared, payload, work=work))

    def test_declaring_internal_scope_cannot_bypass_requested_public_evidence(self):
        briefing = "请比较三个方案的实测成本和行业基准，须引用公开材料。"
        bad = {"kind": "no_external_facts", "scope": "internal", "reason": "内部分享"}
        job = {**self.job, "titlePrompt": briefing}
        for fake_basis in (bad, {**bad, "source": "conversation", "excerpt": briefing}):
            with self.assertRaisesRegex(ValueError, "用户要求公开证据"):
                research.merge(job, json.dumps(sufficient(fake_basis)))
        internal = {"kind": "no_external_facts", "scope": "internal", "reason": "仅整理已给的日程信息。",
                    "source": "conversation", "excerpt": "仅安排内部日程"}
        self.assertEqual(research.merge({**self.job, "titlePrompt": "请仅安排内部日程。"},
                                       json.dumps(sufficient(internal)))["basis"], internal)

    def test_direct_public_citation_is_required_unless_negated(self):
        quote = "实际登记了十二份问卷，复核后全部留作对照依据。"
        basis = {"kind": "provided", "source": "conversation", "excerpt": quote, "reason": "使用已提交的记录。"}
        payload = json.dumps(sufficient(basis))
        for instruction in (
            "引用公开来源。",
            "不用网搜，但引用公开来源。",
            "请汇总，并为关键判断引用公开来源。",
            "Cite public sources.",
        ):
            with self.subTest(instruction=instruction):
                job = {**self.job, "titlePrompt": quote + instruction}
                self.assertTrue(research.requests_public_evidence(job))
                self.assertEqual(research.stage(job), "research")
                with self.assertRaisesRegex(ValueError, "用户要求公开证据"):
                    research.merge(job, payload)
        for instruction in (
            "不引用公开来源。",
            "请勿引用公开来源。",
            "请先汇总，无需再引用公开来源。",
            "请不要引用公开来源。",
            "Please do not cite public sources.",
            "Do not use external evidence.",
        ):
            with self.subTest(instruction=instruction):
                job = {**self.job, "titlePrompt": quote + instruction}
                self.assertFalse(research.requests_public_evidence(job))
                self.assertEqual(research.merge(job, payload)["basis"], basis)

    def test_quick_internal_corpus_normalizes_without_altering_measurements(self):
        user_input = "内部台账：A 组变动为「－１．５％」 ，单元用量＋２．５ ｍ²。"
        job = {"id":"job_fixture", "mode":"dialog", "prompt":user_input}
        reference = {"kind":"provided", "source":" Conversation ", "reason":"复核给定台账。",
                     "excerpt":'A 组变动为 "-1.5%"， 单元用量+2.5 m²。'}
        for basis in (reference, {**reference, "kind":"no_external_facts", "scope":"internal"}):
            data = research.merge(job, json.dumps(sufficient(basis)))
            self.assertEqual(data["basis"]["source"], "conversation")
            self.assertIsNone(research.decision_status({**job, "research":data, "researchRecorded":True}))
        for changed in ("1.5%", "+1.5%", "-15%", "-1.5 m²", "+2.5 m2", "+2.5 m³"):
            with self.subTest(excerpt=changed), self.assertRaisesRegex(ValueError, "摘录未在"):
                research.merge(job, json.dumps(sufficient({**reference, "excerpt":changed})))

    def test_qualitative_and_multilingual_statements_remain_valid_material(self):
        for quote in (
            "班组已取消周一晨会，改由夜班负责人将交接说明发送给白班。",
            "本周共有十二名员工完成培训，三名员工因轮班将在下周补课。",
            "Retour terrain : les équipes ont fusionné les deux contrôles.",
        ):
            with self.subTest(quote=quote):
                job = {**self.job, "titlePrompt":quote}
                basis = {"kind":"provided", "source":"Conversation", "reason":"归纳已提交情况。", "excerpt":quote}
                data = research.merge(job, json.dumps(sufficient(basis)))
                self.assertEqual(data["basis"]["excerpt"], quote)
                self.assertIsNone(research.decision_status({**job, "research":data, "researchRecorded":True}))

    def test_topic_request_alone_cannot_be_cited_as_internal_support(self):
        request = "请分析本季度内部运营瓶颈并提出复盘建议。"
        job = {**self.job, "titlePrompt":request}
        basis = {"kind":"no_external_facts", "scope":"internal", "source":"conversation",
                 "reason":"假定为内部讨论。"}
        for excerpt in ("内", "内部运营瓶颈", request):
            with self.subTest(excerpt=excerpt), self.assertRaisesRegex(ValueError, "可核对"):
                research.merge(job, json.dumps(sufficient({**basis, "excerpt":excerpt})))

    def test_late_excerpt_from_large_submitted_material_is_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            name = "complete.txt"
            quote = "最终记录为 -41.2 小时。"
            (work / name).write_text("A" * (8 * 1024 * 1024 + 1) + "\n" + quote, encoding="utf-8")
            job = {**self.job, "sources":[name]}
            basis = {"kind":"provided", "source":name, "reason":"引用文档末段。", "excerpt":quote}
            self.assertEqual(research.merge(job, json.dumps(sufficient(basis)), work=work)["basis"], basis)

    def test_submitted_file_snapshot_rejects_author_created_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            path = work / "sample.md"
            path.write_text("单元延误 2.5 小时。", encoding="utf-8")
            job = {**self.job, "sources":[path.name]}
            snapshot = research.material_snapshot(job, work)
            path.write_text("单元延误 25 小时。", encoding="utf-8")
            basis = {"kind":"provided", "source":path.name, "reason":"用户上传材料。",
                     "excerpt":"单元延误 25 小时。"}
            with self.assertRaisesRegex(ValueError, "摘录未在"):
                research.merge(job, json.dumps(sufficient(basis)), materials=snapshot)
            basis["excerpt"] = "单元延误 2.5 小时。"
            self.assertEqual(research.merge(job, json.dumps(sufficient(basis)), materials=snapshot)["basis"], basis)

    def test_verified_coverage_must_be_current_and_unresolved_gaps_need_a_resolution(self):
        inherited = research.merge(self.job, json.dumps(receipt()))
        previous = {**self.job, "research": inherited, "researchRecorded": True}
        self.assertIsNone(research.plan_status(previous, replied=True, reset_goal=False))
        self.assertIn("尚未完成", research.plan_status({**previous, "researchRecorded": False}, replied=True, reset_goal=False))

        reuse = {**receipt(), "facts": [], "queries": []}
        verified = research.merge(previous, json.dumps(reuse))
        self.assertIsNone(research.plan_status({**previous, "research": verified}, replied=True, reset_goal=False))
        stale = research.merge(previous, json.dumps({**reuse, "gaps": []}))
        self.assertIn("缺少", research.plan_status({**previous, "research": stale}, replied=True, reset_goal=False))
        gaps = [{"gap": "Later measurement", "status": "unresolved"}]
        unresolved = research.merge(previous, json.dumps({**reuse, "gaps": reuse["gaps"] + gaps}))
        self.assertIn("未能查证", research.plan_status({**previous, "research": unresolved}, replied=True, reset_goal=False))

        quote = "The later measurement is 18%."
        updated = {**previous, "research": unresolved, "confirmedMaterial": quote}
        resolution = sufficient({"kind": "provided", "source": "conversation", "excerpt": quote,
                                 "reason": "User supplied the later measurement."},
                                gaps=[{"gap": "Later measurement", "status": "covered"}])
        supplied = research.merge(updated, json.dumps(resolution))
        self.assertIsNone(research.plan_status({**updated, "research": supplied}, replied=True, reset_goal=False))
        self.assertEqual([fact["fact_id"] for fact in supplied["facts"]], ["F001"])

    def test_facts_use_stable_ids_and_create_a_url_free_markdown_pair(self):
        job = self.job
        first = research.merge(job, json.dumps(receipt()), today="2026-12-07")
        job = {**job, "research": first}
        self.assertEqual(research.merge(job, json.dumps(receipt()))["facts"], first["facts"])
        second = receipt("The second measurement is 30%.", gap="Later measurement")
        merged = research.merge(job, json.dumps(second), today="2026-12-07")
        job = {**job, "research": merged}
        self.assertEqual([fact["fact_id"] for fact in merged["facts"]], ["F001", "F002"])
        correction = receipt("The first measurement is 13.5%.")
        correction["facts"][0]["corrects"] = "F001"
        corrected = research.merge(job, json.dumps(correction), today="2026-12-08")
        self.assertEqual(corrected["facts"][0]["fact_id"], "F001")
        self.assertEqual(corrected["facts"][0]["retrieved_at"], "2026-12-08")
        self.assertEqual(merged["facts"][0]["claim"], "The first measurement is 12.5%.")

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            job = {**job, "research": corrected, "conversationRoot": "scopeA"}
            files = research.materialize(job, root / "sources", root)
            md, provenance = files
            self.assertTrue(md.read_text().startswith("## Research Brief\n"))
            self.assertIn("[F002] The second measurement is 30%.", md.read_text())
            self.assertNotIn("https://", md.read_text())
            self.assertEqual(json.loads(provenance.read_text())["facts"], corrected["facts"])
            self.assertEqual(research.materialize({**job, "id": "retry"}, root / "sources", root), files)
            self.assertNotEqual(research.source_paths({**job, "conversationRoot": "scopeB"}, md.parent), tuple(files))
            alias = root / "alias"
            alias.symlink_to(md.parent, target_is_directory=True)
            with self.assertRaises(OSError):
                research.materialize(job, alias, root)

    def test_invalid_fact_and_unavailable_research_do_not_create_an_approved_plan(self):
        with self.assertRaisesRegex(ValueError, "已抓取来源"):
            research.merge(self.job, json.dumps(receipt(url="file:///tmp/internal")))
        blocked = {**receipt(), "outcome": "unavailable", "facts": [],
                   "gaps": [{"gap": "Measurement", "status": "unresolved"}], "queries": []}
        data = research.merge(self.job, json.dumps(blocked))
        job = {**self.job, "research": data, "researchRecorded": True}
        self.assertIn("未能查证", research.plan_status(job, replied=True, reset_goal=False))

    def test_research_policy_honors_prior_invocations_and_counts_failed_attempts(self):
        policy = (STUDIO.parent / "engine/policies/studio-topic-research.mjs").as_uri()
        code = """
import assert from 'node:assert/strict'
const {createResearchPolicy} = await import(process.argv[1])
const p = createResearchPolicy({mode:'research', used:{searching:3, fetching:7}})
for (const [name, args] of [['web_search', {queries:['fresh gap']}],
                            ['web_fetch', {url:'https://offline.invalid/one'}]]) {
  const call = {name, arguments:args}
  assert.equal(p.decide(call), null)
  p.begin(call)
  p.observe(call, {isError:true})
  assert.match(p.decide(call), /budget.*exhausted/)
}
assert.equal(p.decide({name:'studio_record_research'}), null)
"""
        result = subprocess.run(["node", "--input-type=module", "-e", code, policy], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(shutil.which("node"), "Node.js is needed for Harness policy tests")
    def test_policy_accepts_only_successful_fetch_or_retained_excerpt(self):
        policy = (STUDIO.parent / "engine/policies/studio-topic-research.mjs").as_uri()
        code = r'''
import assert from 'node:assert/strict'
const { createResearchPolicy, apply } = await import(process.argv[1])
const url = 'https://example.org/report'
const excerpt = 'The first measurement was 12.5 percent.'
const args = { outcome: 'verified', topic: 'Report', baseline: 'No material',
  gaps: [{ gap: 'Measure', status: 'covered' }],
  facts: [{ gap: 'Measure', claim: 'The first measurement is 12.5%.', source_title: 'Report', source_url: url, excerpt }] }
const p = createResearchPolicy({ mode: 'research' })
const find = { name: 'web_search', arguments: { queries: ['First measurement primary sources'] } }
const fetch = { name: 'web_fetch', arguments: { url } }
const done = { isError: false, meta: { url, statusCode: 200 },
  content: [{ type: 'text', text: `Fetched ${url} (HTTP 200)\n\nExternal web content follows.\n\n${excerpt}` }] }
assert.throws(() => p.receipt(args), /exact supporting excerpt/)
p.begin(find)
p.observe(find, { isError: false })
assert.match(p.decide(find), /Reuse/)
p.begin(fetch)
p.observe(fetch, { isError: true, ...{ meta: done.meta, content: done.content } })
assert.throws(() => p.receipt(args), /exact supporting excerpt/)
p.begin(fetch)
p.observe(fetch, done)
assert.match(p.decide(fetch), /Reuse/)
assert.deepEqual(JSON.parse(p.receipt(args)).queries, ['first measurement primary sources'])

const next = createResearchPolicy({ mode: 'research', facts: [{ ...args.facts[0], fact_id: 'F001' }], queries: find.arguments.queries })
assert.match(next.decide(find), /Reuse/)
assert.match(next.decide(fetch), /new gap/)
assert.ok(next.receipt(args))
const incremental = { name: 'web_search', arguments: { queries: ['Second measurement primary sources'] } }
assert.equal(next.decide(incremental), null)
next.observe(incremental, { isError: false })
assert.equal(next.decide(fetch), null)
assert.throws(() => p.receipt({ ...args, outcome: 'sufficient', facts: [], gaps:[] }), /Sufficiency requires/)
const supplied = p.receipt({ ...args, outcome: 'sufficient', facts: [], gaps: args.gaps,
  basis: { kind:'provided', source:'conversation', excerpt, reason:'Only the supplied sample is in scope.' } })
assert.equal(JSON.parse(supplied).basis.kind, 'provided')

const registered = []
const hooks = new Map()
const ctx = { on(name, handler) { hooks.set(name, handler) }, tools: { register(tool) { registered.push(tool) } } }
apply(ctx, { mode: 'identify' })
assert.equal(registered.length, 0)
assert.equal(await hooks.get('tools/pre-execute')(find, () => true), true)
assert.equal((await hooks.get('tools/pre-execute')(incremental, () => true)).kind, 'deny')
apply(ctx, { mode: 'research' })
assert.equal(registered[0].name, 'studio_record_research')
'''
        result = subprocess.run(["node", "--input-type=module", "-e", code, policy],
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"type": "studio_research_action", "action": "searching"})
