import { randomUUID } from 'node:crypto'
import fs from 'node:fs/promises'
import path from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

export const name = 'studio-fidelity'
export const inject = ['tools']

const OUTPUT = {
  schema: { type: 'string' },
  render: (_args, value) => [{ type: 'text', text: value }],
}

const PAGES = {
  type: 'object',
  additionalProperties: false,
  properties: {
    pages: {
      type: 'array',
      items: { type: 'string' },
      description: 'Exact current SVG filenames including .svg, such as 01_Cover.svg. Use names without directories. Omit pages to select the complete current deck.',
    },
  },
}

export function apply(ctx) {
  const directory = process.env.STUDIO_FIDELITY_DIR
  if (!directory) return
  let pending = Promise.resolve()

  function submit(action, args) {
    const request = async () => {
      const token = randomUUID().replaceAll('-', '')
      const normalizedArgs = { ...(args || {}) }
      if (Array.isArray(normalizedArgs.pages) && normalizedArgs.pages.length === 0) {
        delete normalizedArgs.pages
      }
      const pendingPath = path.join(directory, token + '.json')
      await fs.writeFile(pendingPath, JSON.stringify({ ...normalizedArgs, action, token }), { flag: 'wx', mode: 0o600 })
      await fs.rename(pendingPath, path.join(directory, 'request.json'))
      const tokenResponse = path.join(directory, `response-${token}.json`)
      const legacyResponse = path.join(directory, 'response.json')
      const deadline = Date.now() + 180000
      while (Date.now() < deadline) {
        for (const candidate of [tokenResponse, legacyResponse]) {
          try {
            const response = JSON.parse(await fs.readFile(candidate, 'utf8'))
            if (response && response.token === token) {
              if (candidate === tokenResponse) {
                await fs.rm(tokenResponse, { force: true }).catch(() => {})
              }
              if (response.error) throw new Error(response.error)
              return JSON.stringify(response.value)
            }
          } catch (error) {
            if (error instanceof SyntaxError || error?.code === 'ENOENT' || error?.code === 'EAGAIN') continue
            throw error
          }
        }
        await sleep(100)
      }
      throw new Error('The Studio tool did not finish in time.')
    }
    const next = pending.then(request)
    pending = next.catch(() => {})
    return next
  }

  function register(tool, description, action, parameters) {
    ctx.tools.register({
      name: tool,
      description,
      parameters,
      output: OUTPUT,
      execute: args => submit(action, args),
    })
  }

  const editorial = process.env.STUDIO_EDITORIAL_REVIEW === '1'
  const criteria = Object.fromEntries(['balance', 'geometry', 'focus', 'integration']
    .map(key => [key, { type: 'boolean' }]))
  const artReview = {
    type: 'object',
    additionalProperties: {
      type: 'object', required: Object.keys(criteria), additionalProperties: false,
      properties: { ...criteria, issue: { type: 'string' } },
    },
    description: 'Map each requested SVG filename to four visual checks and an issue for any failed check.',
  }
  if (editorial) {
    register('studio_check_composition', 'Scan the full current SVG deck for repetitive composition and thin evidence.',
      'composition', { type: 'object', additionalProperties: false, properties: {} })
  }
  if (process.env.STUDIO_FIDELITY_REVIEW === '1') {
    register('studio_render_review',
      'Render current SVG pages with Chromium. Returns an array of {page, image}. For each result call read_image with {file_path: image}, using the exact returned image path. Render and read each changed page again before registration. Reconstruction images compare the original on the left with the current page on the right.',
      'render', PAGES)
    register('studio_register_review',
      'Batch register whole pages after successful read_image and visual approval of their current renders. Pass {pages: [...]} with their returned page values (SVG filenames, not PNG paths), or {} once the complete current deck has passed. Unread, missing, or stale renders are rejected.',
      'register', editorial ? { ...PAGES, required: ['reviews'], properties: { ...PAGES.properties, reviews: artReview } } : PAGES)
  }
  if (process.env.STUDIO_FIDELITY_NOTES === '1') {
    register('studio_page_content',
      'Extract a compact reading copy of the current SVG pages including visible text roles and approved chart/table data. Read the returned path when writing notes. Repeat after editing pages.',
      'content', { type: 'object', properties: {}, additionalProperties: false })
    register('studio_confirm_notes',
      'Bind the current authored speaker notes to the exact revision returned by studio_page_content.',
      'notes', {
        type: 'object',
        properties: { revision: { type: 'string' } },
        required: ['revision'],
        additionalProperties: false,
      })
  }
}
