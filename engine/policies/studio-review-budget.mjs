import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

export const name = 'studio-review-budget'
export const inject = ['tools']

const IMAGE_EXT = /\.(?:png|jpe?g|webp|gif|bmp|tiff?)$/i
const MICRO_ZOOM_HINT = /(?:^|[/_-])(?:micro|zoom|crop)(?:[/_-]|\d*\.)/i
const TEMP_SEGMENT = /(?:^|[/\\])\.?tmp(?:[/\\_-]|$)/i
const SHELL_CHAIN = /(?:&&|\|\||;|\||\n|`|\$\()/
const SVG_CHECKER_RE = /(?:^|[\s/"'=])svg_quality_checker\.py(?=$|[\s"'])/i
const LAYER_CHECK_RE = /(?:^|[\s/"'=])image_layers\.py\b[\s\S]*\bcheck\b/i
const HANDOFF_RE = /studio-authoring-ready|studio-visual-review-started/i

function sha256File(filePath) {
  try {
    const stat = fs.statSync(filePath)
    if (!stat.isFile()) return null
    return createHash('sha256').update(fs.readFileSync(filePath)).digest('hex')
  } catch {
    return null
  }
}

function resolveCandidate(rawPath, ...bases) {
  if (typeof rawPath !== 'string' || !rawPath.trim()) return null
  const cleaned = rawPath.trim().replace(/^['"]|['"]$/g, '')
  if (path.isAbsolute(cleaned)) return path.normalize(cleaned)
  for (const base of bases) {
    if (!base) continue
    const candidate = path.resolve(base, cleaned)
    if (fs.existsSync(candidate)) return candidate
  }
  const fallback = bases.find(Boolean)
  return fallback ? path.resolve(fallback, cleaned) : path.resolve(cleaned)
}

function parseFlagValue(command, flag) {
  const re = new RegExp(`(?:^|\\s)${flag}(?:=|\\s+)(?:"([^"]+)"|'([^']+)'|(\\S+))`)
  const match = re.exec(command)
  return match ? (match[1] ?? match[2] ?? match[3] ?? null) : null
}

function inspectSvgGreenState(projectDir) {
  if (!projectDir) return { green: false, digest: null, svgCount: 0 }
  const svgDir = path.join(projectDir, 'svg_output')
  const reportPath = path.join(projectDir, 'validation', 'svg_quality_report.json')
  try {
    if (!fs.existsSync(svgDir) || !fs.existsSync(reportPath)) {
      return { green: false, digest: null, svgCount: 0 }
    }
    const entries = fs.readdirSync(svgDir)
      .filter((entry) => entry.endsWith('.svg'))
      .sort()
    if (entries.length === 0) {
      return { green: false, digest: null, svgCount: 0 }
    }
    const currentFiles = []
    const combined = createHash('sha256')
    for (const file of entries) {
      const digest = sha256File(path.join(svgDir, file))
      if (!digest) return { green: false, digest: null, svgCount: entries.length }
      currentFiles.push({ file, sha256: digest })
      combined.update(`${file}:${digest}\n`)
    }
    const setDigest = combined.digest('hex')
    const report = JSON.parse(fs.readFileSync(reportPath, 'utf-8'))
    if (report?.schema !== 'ppt-master.svg-quality-report.v1' || report?.stage !== 'final') {
      return { green: false, digest: setDigest, svgCount: entries.length }
    }
    const blocking = report?.categories?.blocking?.count
    if (typeof blocking !== 'number' || blocking !== 0) {
      return { green: false, digest: setDigest, svgCount: entries.length }
    }
    const reported = report?.source_fingerprint?.files
    if (report?.source_fingerprint?.algorithm !== 'sha256'
      || !Array.isArray(reported)
      || reported.length !== currentFiles.length) {
      return { green: false, digest: setDigest, svgCount: entries.length }
    }
    for (let i = 0; i < currentFiles.length; i += 1) {
      if (reported[i]?.file !== currentFiles[i].file || reported[i]?.sha256 !== currentFiles[i].sha256) {
        return { green: false, digest: setDigest, svgCount: entries.length }
      }
    }
    return { green: true, digest: setDigest, svgCount: entries.length }
  } catch {
    return { green: false, digest: null, svgCount: 0 }
  }
}

function canonicalPath(value) {
  if (!value) return ''
  try {
    return fs.realpathSync(value)
  } catch {
    return path.resolve(value)
  }
}

export function createReviewBudgetPolicy(options = {}) {
  const projectDir = canonicalPath(options.projectDir || process.env.STUDIO_REVIEW_PROJECT || '')
  const workDir = canonicalPath(options.workDir || process.env.STUDIO_REVIEW_WORKDIR || process.cwd())
  const configuredPages = Number.parseInt(String(options.pages ?? process.env.STUDIO_REVIEW_PAGES ?? '0'), 10) || 0

  const seenImageDigests = new Map()      // resolvedPath -> sha256
  const passedLayerDigests = new Map()    // resolvedLayerPath -> composite sha256
  const temporaryReads = new Set()       // distinct temporary crops across check stages
  const greenFingerprints = new Set()     // distinct green svg_output digests
  const postGreenReads = new Map()        // greenDigest -> read_image count

  function layerCheckKey(command, callWorkdir) {
    const layerArg = parseFlagValue(command, '--layer')
    if (!layerArg) return null
    const pageArg = parseFlagValue(command, '--page-image')
    const resolvedLayer = resolveCandidate(layerArg, callWorkdir, projectDir, workDir)
    const layerDigest = resolvedLayer ? sha256File(resolvedLayer) : null
    if (!layerDigest) return null
    let pageDigest = ''
    if (pageArg) {
      const resolvedPage = resolveCandidate(pageArg, callWorkdir, projectDir, workDir)
      pageDigest = (resolvedPage && sha256File(resolvedPage)) || ''
    }
    return { key: resolvedLayer, digest: `${layerDigest}:${pageDigest}` }
  }

  function isPageRender(resolved) {
    if (!projectDir) return false
    const real = canonicalPath(resolved)
    if (path.dirname(real) !== path.join(projectDir, '.preview')) return false
    const filename = path.basename(real).replace(/(?:\.comparison)?\.png$/i, '.svg')
    if (filename === path.basename(real)) return false
    return (
      fs.existsSync(path.join(projectDir, 'svg_output', filename))
      || fs.existsSync(path.join(projectDir, 'authoring-svg-flat', filename))
    )
  }

  function preExecute(call) {
    const toolName = call?.name || ''
    const args = call?.arguments || {}

    if (toolName === 'bash' && typeof args.command === 'string') {
      const command = args.command
      if (HANDOFF_RE.test(command) || SHELL_CHAIN.test(command)) {
        return { kind: 'allow' }
      }
      if (SVG_CHECKER_RE.test(command)) {
        const state = inspectSvgGreenState(projectDir)
        if (state.green) {
          greenFingerprints.add(state.digest)
          return {
            kind: 'deny',
            reason:
              'svg_quality_checker.py already passed with blocking: 0 for the exact current svg_output/ files '
              + '(no SVG changed since the last green check). Advisory/WARN style hints do not require rework. '
              + 'Do not re-run the checker on unchanged SVGs; proceed directly to handoff.',
          }
        }
        return { kind: 'allow' }
      }
      if (LAYER_CHECK_RE.test(command)) {
        const info = layerCheckKey(command, args.workdir)
        if (info && passedLayerDigests.get(info.key) === info.digest) {
          return {
            kind: 'deny',
            reason:
              'image_layers.py check already passed for this exact unchanged layer file. '
              + 'Skip redundant re-checking unless you regenerate or edit the layer.',
          }
        }
        return { kind: 'allow' }
      }
      return { kind: 'allow' }
    }

    if (toolName === 'read_image' && typeof args.file_path === 'string') {
      const rawPath = args.file_path
      const resolved = resolveCandidate(rawPath, workDir, projectDir)
      const digest = resolved ? sha256File(resolved) : null
      if (resolved && isPageRender(resolved)) return { kind: 'allow' }
      const isTemporary = TEMP_SEGMENT.test(path.relative(workDir, canonicalPath(resolved || workDir)))
      if (isTemporary && digest && !temporaryReads.has(digest) && temporaryReads.size >= Math.max(4, configuredPages + 2)) {
        return {
          kind: 'deny',
          reason: 'Temporary crop review budget reached. Inspect the complete Studio-rendered comparison and correct visible defects there.',
        }
      }

      // Rule 1 (lossless): never re-read the exact same unchanged image bytes twice in one session.
      if (resolved && digest && seenImageDigests.get(resolved) === digest) {
        return {
          kind: 'deny',
          reason:
            `You already inspected this exact unchanged image (${path.basename(resolved)}) in this session. `
            + 'Reuse your previous visual observation instead of re-reading identical pixels.',
        }
      }

      // Full-page checks keep their own current-render receipt and are exempt from the auxiliary budget.
      const state = inspectSvgGreenState(projectDir)
      if (state.green && state.digest) {
        greenFingerprints.add(state.digest)
        const normalizedPosix = (resolved || rawPath).replace(/\\/g, '/')
        const inProjectImages = projectDir && canonicalPath(resolved || rawPath).startsWith(path.join(projectDir, 'images') + path.sep)
        if (!inProjectImages && MICRO_ZOOM_HINT.test(normalizedPosix)) {
          return {
            kind: 'deny',
            reason:
              'All pages already passed static checks (blocking: 0). '
              + 'Do not inspect micro-zoom crops for pixel-level tweaks; rely on full-page comparison and hand off once visible defects are absent.',
          }
        }
        const pageCount = Math.max(state.svgCount, configuredPages, 1)
        const cycle = greenFingerprints.size
        const budget = cycle <= 1 ? pageCount + 2 : (cycle === 2 ? pageCount : 0)
        const used = postGreenReads.get(state.digest) || 0
        if (used >= budget) {
          return {
            kind: 'deny',
            reason:
              `All ${state.svgCount} page(s) already passed static checks (blocking: 0) and the post-green visual `
              + `inspection budget (${budget} read(s) for green cycle #${cycle}) is exhausted. `
              + 'Stop micro-adjusting and hand off to Studio now (`touch tmp/studio-authoring-ready`).',
          }
        }
      }
      return { kind: 'allow' }
    }

    return { kind: 'allow' }
  }

  function observeResult(exec, result) {
    if (!exec || !result || result.isError) return
    const toolName = exec.name || ''
    const args = exec.arguments || {}

    if (toolName === 'read_image' && typeof args.file_path === 'string') {
      const resolved = resolveCandidate(args.file_path, workDir, projectDir)
      const digest = resolved ? sha256File(resolved) : null
      if (resolved && isPageRender(resolved)) return
      if (resolved && digest && IMAGE_EXT.test(resolved)) {
        seenImageDigests.set(resolved, digest)
        if (TEMP_SEGMENT.test(path.relative(workDir, canonicalPath(resolved)))) temporaryReads.add(digest)
      }
      const state = inspectSvgGreenState(projectDir)
      if (state.green && state.digest) {
        greenFingerprints.add(state.digest)
        postGreenReads.set(state.digest, (postGreenReads.get(state.digest) || 0) + 1)
      }
      return
    }

    if (toolName === 'bash' && typeof args.command === 'string') {
      const command = args.command
      if (LAYER_CHECK_RE.test(command) && !SHELL_CHAIN.test(command)) {
        const info = layerCheckKey(command, args.workdir)
        if (info) passedLayerDigests.set(info.key, info.digest)
      } else if (SVG_CHECKER_RE.test(command)) {
        const state = inspectSvgGreenState(projectDir)
        if (state.green && state.digest) {
          greenFingerprints.add(state.digest)
        }
      }
    }
  }

  return { preExecute, observeResult }
}

export function apply(ctx) {
  const policy = createReviewBudgetPolicy()
  ctx.on('tools/pre-execute', async (call, next) => {
    const decision = policy.preExecute(call)
    if (decision && decision.kind !== 'allow') return decision
    return next()
  }, { prepend: true })
  ctx.on('tools/result', (exec, result) => {
    policy.observeResult(exec, result)
  })
}
