import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = ROOT / "engine" / "policies" / "studio-review-budget.mjs"


class ReviewBudgetPolicyTest(unittest.TestCase):
    def test_hash_dedup_and_post_green_circuit_breaker(self):
        # Use the existing /tmp system alias on macOS and a root name matching the crop pattern.
        with tempfile.TemporaryDirectory(prefix="tmp_", dir="/tmp" if sys.platform == "darwin" else None) as tmp:
            script = f"""
import assert from 'node:assert/strict'
import {{ createHash }} from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import {{ createReviewBudgetPolicy }} from {json.dumps(POLICY.as_uri())}

const root = {json.dumps(tmp)}
const project = path.join(root, 'projects', 'demo')
fs.mkdirSync(path.join(project, 'svg_output'), {{ recursive: true }})
fs.mkdirSync(path.join(project, 'validation'), {{ recursive: true }})
fs.mkdirSync(path.join(project, 'images', 'panels'), {{ recursive: true }})
fs.mkdirSync(path.join(project, 'tmp_crops'), {{ recursive: true }})

const svg1 = path.join(project, 'svg_output', '01_a.svg')
const layer1 = path.join(project, 'images', 'panels', '01_layer.png')
const page1 = path.join(project, 'images', '01_src.png')
const zoom1 = path.join(project, 'tmp_crops', 'p1_bar_zoom.png')
const compare1 = path.join(project, 'tmp_crops', '01_compare.png')
const compare2 = path.join(project, 'tmp_crops', '02_compare.png')
const compare3 = path.join(project, 'tmp_crops', '03_compare.png')
const compare4 = path.join(project, 'tmp_crops', '04_compare.png')

fs.writeFileSync(svg1, '<svg v="1"/>')
fs.writeFileSync(layer1, 'layer-bytes-v1')
fs.writeFileSync(page1, 'page-bytes-v1')
fs.writeFileSync(zoom1, 'zoom-bytes-v1')
fs.writeFileSync(compare1, 'cmp-1')
fs.writeFileSync(compare2, 'cmp-2')
fs.writeFileSync(compare3, 'cmp-3')
fs.writeFileSync(compare4, 'cmp-4')

function writeReport(blocking) {{
  const sha = createHash('sha256').update(fs.readFileSync(svg1)).digest('hex')
  fs.writeFileSync(path.join(project, 'validation', 'svg_quality_report.json'), JSON.stringify({{
    schema: 'ppt-master.svg-quality-report.v1',
    stage: 'final',
    source_fingerprint: {{ algorithm: 'sha256', files: [{{ file: '01_a.svg', sha256: sha }}] }},
    categories: {{ blocking: {{ count: blocking }} }},
  }}))
}}

const policy = createReviewBudgetPolicy({{ projectDir: project, workDir: root, pages: 1 }})

// 1. Before green: checker, layer check, and zoom inspection are all allowed.
assert.equal(policy.preExecute({{ name: 'bash', arguments: {{ command: 'python3 scripts/svg_quality_checker.py .' }} }}).kind, 'allow')
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: zoom1 }} }}).kind, 'allow')

// 2. Idempotent read_image dedup: reading exact same unchanged image twice is denied; modifying it unlocks.
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: page1 }} }}).kind, 'allow')
policy.observeResult({{ name: 'read_image', arguments: {{ file_path: page1 }} }}, {{ isError: false }})
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: page1 }} }}).kind, 'deny')
fs.writeFileSync(page1, 'page-bytes-v2')
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: page1 }} }}).kind, 'allow')

// 3. Idempotent image_layers.py check dedup: unchanged layer denied, regenerated layer allowed.
const layerCmd = {{ name: 'bash', arguments: {{ command: 'python3 scripts/image_layers.py check . --page-image images/01_src.png --layer images/panels/01_layer.png', workdir: project }} }}
assert.equal(policy.preExecute(layerCmd).kind, 'allow')
policy.observeResult(layerCmd, {{ isError: false }})
assert.equal(policy.preExecute(layerCmd).kind, 'deny')
fs.writeFileSync(layer1, 'layer-bytes-v2')
assert.equal(policy.preExecute(layerCmd).kind, 'allow')

// 4. Once blocking === 0: standalone svg_quality_checker is denied, but chained handoff is allowed!
writeReport(0)
assert.equal(policy.preExecute({{ name: 'bash', arguments: {{ command: 'python3 scripts/svg_quality_checker.py . --quick-generate --stage final --json' }} }}).kind, 'deny')
assert.equal(policy.preExecute({{ name: 'bash', arguments: {{ command: 'python3 scripts/svg_quality_checker.py . --stage final --json && touch tmp/studio-authoring-ready' }} }}).kind, 'allow')

// 5. Post-green micro-zoom is denied, while full-page reads up to N+2 (=3) are allowed, then circuit-broken.
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: zoom1 }} }}).kind, 'deny')
for (const img of [compare1, compare2, compare3]) {{
  assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: img }} }}).kind, 'allow')
  policy.observeResult({{ name: 'read_image', arguments: {{ file_path: img }} }}, {{ isError: false }})
}}
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: compare4 }} }}).kind, 'deny')

// 6. Editing an SVG immediately unlocks svg_quality_checker and enables Green #2 verification cycle!
fs.writeFileSync(svg1, '<svg v="2"/>')
assert.equal(policy.preExecute({{ name: 'bash', arguments: {{ command: 'python3 scripts/svg_quality_checker.py . --stage final --json' }} }}).kind, 'allow')
writeReport(0)
assert.equal(policy.preExecute({{ name: 'read_image', arguments: {{ file_path: compare4 }} }}).kind, 'allow')
console.log('ALL_POLICY_ASSERTIONS_PASSED')
"""
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", script],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}")
            self.assertIn("ALL_POLICY_ASSERTIONS_PASSED", proc.stdout)
