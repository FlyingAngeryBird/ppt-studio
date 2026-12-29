import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

export const name = 'studio-topic-research'
export const inject = ['tools']

const RECEIPT = 'studio_record_research'
const WEB_TOOLS = { web_search: 'searching', web_fetch: 'fetching' }
const field = (type, description) => ({ type, description })
const text = description => field('string', description)

function clean(value, limit) {
  if (typeof value !== 'string') return ''
  return value.trim().replace(/\s+/gu, ' ').slice(0, limit)
}

function canonical(value) {
  return clean(value, Number.MAX_SAFE_INTEGER).normalize('NFKC').toLowerCase()
}

function publicURL(value) {
  if (typeof value !== 'string' || value.length > 2000 || /\s/u.test(value)) return ''
  try {
    const url = new URL(value)
    if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password) return ''
    url.hash = ''
    return url.href
  } catch {
    return ''
  }
}

export function createResearchPolicy({ mode, facts = [], queries = [], limits = {}, used = {}, planning = false, direct = false, pending: open = [], candidates = [], reads = [] } = {}) {
  const budget = { searching: limits.searching ?? 4, fetching: limits.fetching ?? 8 }
  const attempts = { searching: used.searching ?? 0, fetching: used.fetching ?? 0 }
  const searches = new Set()
  const activeSearches = new Set()
  const previousSearches = new Set(queries.map(canonical))
  const activeFetches = new Set()
  const retrieved = new Map()
  let identifying = false
  const focuses = new Map()
  const sources = new Map()
  let pending = new Set(open)
  function remember(url, focus) {
    if (!url) return
    if (!sources.has(url)) sources.set(url, new Map())
    sources.get(url).set(canonical(focus.query), focus)
  }
  if (planning && mode === 'research') {
    for (const { url, ...focus } of candidates) {
      if (pending.has(focus.q)) {
        remember(publicURL(url), focus)
        previousSearches.add(canonical(focus.query))
      }
    }
    if (direct) for (const row of reads) {
      const { url, requested, body } = row
      if (publicURL(url) && publicURL(requested) && typeof body === 'string') {
        const page = { finalURL: url, requestURL: requested, content: canonical(body), body }
        retrieved.set(url, page)
        retrieved.set(requested, page)
      }
    }
  }
  const focusFor = call => call.name === 'web_search'
    ? focuses.get(canonical(call.arguments?.queries?.[0])) : Array.from(sources.get(publicURL(call.arguments?.url))?.values() ?? []).find(f => pending.has(f.q))

  function authorize(state) {
    Object.assign(budget, state.limits)
    pending = new Set(state.pending)
    if (state.focus) {
      const key = canonical(state.focus.query)
      if (searches.has(key) || activeSearches.has(key)) throw new Error('Query already executed. Refine it for the remaining gap.')
      focuses.set(key, state.focus)
      if (direct) pending.add(state.focus.q)
    }
    for (const [query, focus] of focuses) if (!pending.has(focus.q)) focuses.delete(query)
  }

  function decide(call) {
    const args = call.arguments ?? {}
    const action = WEB_TOOLS[call.name]
    if (action && planning) {
      if (mode !== 'research' || !focusFor(call)) return 'Register the open question and query, then fetch its search results.'
      if (action === 'searching' && args.queries?.length !== 1) return 'Use separate calls for independent queries.'
    }
    if (action && mode === 'research' && attempts[action] >= budget[action]) {
      return 'The research budget for this turn is exhausted. Use the verified excerpts and call studio_record_research, or mark the remaining gaps unresolved.'
    }
    if (call.name === 'web_search') {
      if (mode === 'identify' && (identifying || args.queries?.length !== 1)) {
        return 'Goal discovery permits one terminology query. Continue clarifying the user’s intent.'
      }
      if (mode === 'research' && args.queries?.some(query => searches.has(canonical(query)) ||
          previousSearches.has(canonical(query)) || activeSearches.has(canonical(query)))) {
        return 'Reuse the retained facts. Search only for a different, currently unresolved factual gap.'
      }
    } else if (call.name === 'web_fetch') {
      const url = publicURL(args.url)
      if (activeFetches.has(url) || retrieved.has(url)) {
        return 'Reuse the completed fetch for this URL in this turn.'
      }
      if (!searches.size && facts.some(fact => publicURL(fact.source_url) === url) &&
          !candidates.some(row => publicURL(row.url) === url)) {
        return 'Reuse the verified excerpt. If a specific new gap needs more, search for that gap before retrieving the source again.'
      }
    }
    return null
  }

  function begin(call) {
    const action = WEB_TOOLS[call.name]
    if (!action) return
    attempts[action] += 1
    if (call.name === 'web_search') {
      if (mode === 'identify') identifying = true
      for (const query of call.arguments?.queries ?? []) activeSearches.add(canonical(query))
    } else {
      activeFetches.add(publicURL(call.arguments?.url))
    }
  }

  function observe(call, result) {
    if (call.name === 'web_search' && Array.isArray(call.arguments?.queries)) {
      for (const query of call.arguments.queries) {
        const key = canonical(query)
        activeSearches.delete(key)
        if (!result.isError) {
          searches.add(key)
          const focus = focuses.get(key)
          if (focus) for (const source of result.meta?.sources ?? []) {
            remember(publicURL(source.url), focus)
          }
        }
      }
    } else if (call.name === 'web_fetch') {
      const requestURL = publicURL(call.arguments?.url)
      activeFetches.delete(requestURL)
      if (result.isError || result.meta?.statusCode < 200 || result.meta?.statusCode >= 300) return
      const finalURL = publicURL(result.meta?.url)
      const rendered = result.content?.filter(block => block.type === 'text').map(block => block.text).join('\n')
      const content = rendered?.split('\n\n').slice(2).join('\n\n')
      if (!finalURL || !content || !Number.isInteger(result.meta?.statusCode)) return
      const page = { finalURL, requestURL, content: canonical(content), body: content }
      retrieved.set(finalURL, page)
      if (requestURL) retrieved.set(requestURL, page)
      return direct ? page : true
    }
  }

  function receipt(args) {
    const { outcome, facts: claims, gaps } = args ?? {}
    if (!['verified', 'sufficient', 'unavailable'].includes(outcome) || !Array.isArray(claims)
        || claims.length > 16 || !Array.isArray(gaps) || gaps.length > 12) {
      throw new Error('Supply a valid outcome, up to 16 facts and up to 12 gap records per call.')
    }
    let basis
    if (outcome === 'sufficient') {
      const { kind, source, excerpt } = args.basis ?? {}
      const reason = clean(args.basis?.reason, 800)
      if (!reason || claims.length || !['provided', 'no_external_facts'].includes(kind)) {
        throw new Error('Sufficiency requires relevant supplied material or a reason the requested scope needs no external facts. Keep facts empty.')
      }
      basis = { kind, reason }
      if (kind === 'no_external_facts') {
        const scope = args.basis.scope
        if (!['internal', 'fictional'].includes(scope) || gaps.length) {
          throw new Error('Classify the work as confined to internal activity or explicitly fictional, without factual gaps.')
        }
        basis.scope = scope
      }
      if (typeof source !== 'string' || !source.trim() || !clean(excerpt, 400)) {
        throw new Error('Give the exact user-material excerpt and its source: conversation or a task-relative prepared input path.')
      }
      basis.source = source.trim().toLowerCase() === 'conversation' ? 'conversation' : source.trim()
      basis.excerpt = clean(excerpt, 400)
    }
    const entries = gaps.map(row => {
      const gap = clean(row?.gap, 240)
      if (!gap || !['covered', 'unresolved'].includes(row?.status)) throw new Error('Each gap needs a description and coverage status.')
      return { gap, status: row.status }
    })
    const checked = claims.map(row => {
      const url = publicURL(row?.source_url)
      const claim = clean(row?.claim, 420)
      const title = clean(row?.source_title, 200)
      const excerpt = clean(row?.excerpt, 400)
      const gap = clean(row?.gap, 240)
      const page = retrieved.get(url)
      const reused = facts.find(fact => publicURL(fact.source_url) === url && canonical(fact.excerpt).includes(canonical(excerpt)))
      if (!claim || !title || excerpt.length < 12 || !entries.some(item => canonical(item.gap) === canonical(gap)) ||
          !(page?.content.includes(canonical(excerpt)) || reused)) {
        throw new Error('Each fact needs a declared gap, claim, source title, URL and exact supporting excerpt from a successful web_fetch or retained evidence.')
      }
      const corrects = clean(row.corrects, 12)
      if (corrects && !facts.some(fact => fact.fact_id === corrects)) throw new Error('The corrected fact ID is missing from retained evidence.')
      return { claim, source_title: title, source_url: page?.finalURL ?? reused.source_url, excerpt, gap,
        dimension: row.dimension, conflict: clean(row.conflict, 400), corrects }
    })
    if (basis?.kind !== 'provided' && entries.some(item => item.status === 'covered' &&
        ![...checked, ...facts].some(fact => canonical(fact.gap) === canonical(item.gap)))) {
      throw new Error('Each covered gap needs at least one supporting fact.')
    }
    const encoded = JSON.stringify({ schema: 'ppt-studio.research-receipt.v1', outcome,
      topic: clean(args.topic, 240), baseline: clean(args.baseline, 800), gaps: entries,
      facts: checked, basis, queries: [...searches].slice(planning ? -1 : -8).map(query => query.slice(0, 180)) })
    if (Buffer.byteLength(encoded) > 7600) throw new Error('The receipt exceeds the event limit. Submit a smaller batch.')
    return encoded
  }

  function accept(validated) {
    facts = validated
  }

  function operation(item) {
    if (!item || typeof item !== 'object' || item.op === 'lookup' || 'web' in item || 'receipt' in item || 'corrects' in item) {
      throw new Error('Supply original evidence fields only.')
    }
    if (item.op !== 'evidence' || !item.source_url) return item
    const page = retrieved.get(publicURL(item.source_url))
    const matches = Array.from(sources.get(page?.requestURL)?.values() ?? [])
      .filter(f => (item.q === f.q || (direct && !item.q)) && (!item.angle || item.angle === f.angle))
      .sort((a, b) => a.angle.localeCompare(b.angle))
    if (!page || !matches.length || !page.content.includes(canonical(item.excerpt))) throw new Error('Fetch the original body before citing it.')
    const gap = item.q || matches[0].q
    const sourceTitle = item.source_title || (direct && new URL(page.finalURL).hostname)
    const checked = receipt({ outcome: 'verified', gaps: [{ gap, status: 'covered' }],
      facts: [{ ...item, source_title: sourceTitle, gap }] })
    return { ...item, q: gap, web: { receipt: checked, angle: matches[0].angle } }
  }

  return { decide, begin, observe, receipt, accept, authorize, operation, focusFor }
}

async function validateReceipt(directory, receipt) {
  if (!directory) throw new Error('The Studio research validator is unavailable.')
  const token = randomUUID().replaceAll('-', '')
  process.stdout.write(`${JSON.stringify({ type: 'studio_research_receipt', token, receipt })}\n`)
  const deadline = Date.now() + 30000
  while (Date.now() < deadline) {
    try {
      const response = JSON.parse(await readFile(path.join(directory, token + '.json'), 'utf8'))
      if (response.error) throw new Error(response.error)
      return response
    } catch (error) {
      if (error instanceof SyntaxError || error?.code === 'ENOENT' || error?.code === 'EAGAIN') {
        await sleep(50)
        continue
      }
      throw error
    }
  }
  throw new Error('The Studio research validator did not respond.')
}

function registerPlanning(ctx, config, policy) {
  const properties = Object.fromEntries([
    'q', 'route', 'angle', 'query', 'claim', 'excerpt', 'source', 'source_url', 'source_title',
    'publisher', 'scope', 'period', 'conflict', 'kind', 'finding', 'reason', 'limit', 'alternative', 'action', 'resolution',
  ].map(key => [key, text(key)]))
  properties.op = { type: 'string', enum: ['plan', 'focus', 'evidence', 'analyse', 'exclude'] }
  properties.questions = { type: 'array', items: {
    type: 'object', additionalProperties: false, required: ['question', 'impact', 'critical', 'sources'],
    properties: { question: text('Question'), impact: text('Decision affected'), critical: field('boolean', 'Required'),
      sources: { type: 'integer', enum: [1, 2] } },
  } }
  properties.refs = { type: 'array', items: { type: 'string' } }
  ctx.tools.register({
    name: 'studio_plan_research',
    description: config.direct
      ? 'Register exact excerpts supporting claims. Use op=evidence with claim, excerpt and source_url or source.'
      : 'Record ordered research operations. Batch evidence and analyses. Each result is independent.',
    parameters: {
      type: 'object', additionalProperties: false, required: ['items'],
      properties: { items: { type: 'array', minItems: 1, maxItems: 24,
        items: { type: 'object', additionalProperties: false, required: ['op'], properties } } },
    },
    output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
    async execute({ items }) {
      if (!Array.isArray(items) || items.length > 24) throw new Error('Send at most 24 items.')
      const results = []
      for (const item of items) {
        try {
          const payload = JSON.stringify(policy.operation(item))
          if (Buffer.byteLength(payload) > 7600) throw new Error('Shorten this item.')
          const state = await validateReceipt(config.receiptDirectory, payload)
          policy.authorize(state)
          results.push({ accepted: true, ref: state.ref, pending: state.pending })
        } catch (error) {
          results.push({ error: error.message })
        }
      }
      return JSON.stringify(results)
    },
  })
}

export function apply(ctx, config) {
  const policy = createResearchPolicy(config)
  ctx.on('tools/pre-execute', async (call, next) => {
    const queries = call.arguments?.queries
    if (config.direct && config.mode === 'research' && call.name === 'web_search' &&
        Array.isArray(queries) && queries.length === 1 && !policy.focusFor(call)) {
      try {
        const state = await validateReceipt(config.receiptDirectory, JSON.stringify({ op: 'lookup', query: queries[0] }))
        policy.authorize(state)
      } catch (error) {
        return { kind: 'deny', reason: error.message }
      }
    }
    const reason = policy.decide(call)
    if (reason) return { kind: 'deny', reason }
    const action = WEB_TOOLS[call.name]
    if (action) {
      policy.begin(call)
      process.stdout.write(`${JSON.stringify({ type: 'studio_research_action', action })}\n`)
    }
    return next()
  }, { prepend: true })
  ctx.on('tools/result', (call, result) => {
    const ok = policy.observe(call, result)
    const focus = policy.focusFor(call)
    if (config.planning && focus && WEB_TOOLS[call.name]) {
      const success = call.name === 'web_fetch' ? Boolean(ok) : !result.isError
      process.stdout.write(JSON.stringify({ type: 'studio_research_observed', action: WEB_TOOLS[call.name],
        query: focus.query, urls: call.name === 'web_search'
          ? (result.meta?.sources ?? []).slice(0, 10).map(row => publicURL(row.url)).filter(Boolean) : [],
        angle: focus.angle, q: focus.q, success,
        read: config.direct && call.name === 'web_fetch' && ok
          ? { url: ok.finalURL, requested: ok.requestURL, body: ok.body.slice(0, 24000) } : undefined }) + '\n')
    }
  })
  if (config.planning) return registerPlanning(ctx, config, policy)
  if (config.mode !== 'research') return

  ctx.tools.register({
    name: RECEIPT,
    description: 'Record the research decision and factual evidence before using it in the PPT outline or slides.',
    parameters: {
      type: 'object', additionalProperties: false, required: ['outcome', 'topic', 'baseline', 'gaps', 'facts'],
      properties: {
        outcome: { type: 'string', enum: ['verified', 'sufficient', 'unavailable'], description: 'Verified evidence, adequate existing material, or a critical unresolved gap.' },
        topic: text('Presentation research topic'),
        baseline: text('Relevant supplied or retained facts used as the baseline'),
        basis: {
          type: 'object', additionalProperties: false, required: ['kind', 'reason'],
          description: 'Required with sufficient. Use provided for actual user material or no_external_facts when the requested scope needs no external claim.',
          properties: {
            kind: { type: 'string', enum: ['provided', 'no_external_facts'] },
            scope: { type: 'string', enum: ['internal', 'fictional'], description: 'Required with no_external_facts. Classify the communication scope without using topic terms.' },
            source: text('conversation or the task-relative path of the actual readable user material'),
            excerpt: text('An exact user-material excerpt supporting the scope'),
            reason: text('Why the source covers the requested scope, or why the scope needs no external facts'),
          },
        },
        gaps: {
          type: 'array', items: {
            type: 'object', additionalProperties: false, required: ['gap', 'status'],
            properties: { gap: text('Specific gap requiring evidence'), status: { type: 'string', enum: ['covered', 'unresolved'] } },
          },
        },
        facts: {
          type: 'array', items: {
            type: 'object', additionalProperties: false, required: ['claim', 'source_title', 'source_url', 'excerpt', 'gap'],
            properties: {
              claim: text('One concrete, presentation-ready claim'),
              source_title: text('Authoritative page title'),
              source_url: text('URL of the fetched source'),
              excerpt: text('Exact text visible in that successful fetch or retained excerpt'),
              gap: text('Matching declared gap'),
              dimension: { type: 'string', enum: ['benchmark', 'case', 'economics', 'insight'] },
              conflict: text('Material conflict with the user-provided baseline, if any'),
              corrects: text('Stable F-number to correct in place, if any'),
            },
          },
        },
      },
    },
    output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
    async execute(args) {
      const { facts } = await validateReceipt(config.receiptDirectory, policy.receipt(args))
      policy.accept(facts)
      const factIds = facts.map(fact => fact.fact_id)
      return JSON.stringify({ status: 'registered', outcome: args.outcome, factIds })
    },
  })
}
