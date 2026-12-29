import { execFile } from 'node:child_process'
import path from 'node:path'
import { promisify } from 'node:util'

export const name = 'studio-image-provider'
export const inject = ['tools']

const runFile = promisify(execFile)
const SENSITIVE = /KEY|PASSWORD|SECRET|TOKEN/i
const MEDIA_CREDENTIALS = new Set([
  'OPENAI_API_KEY', 'GEMINI_API_KEY', 'QWEN_API_KEY', 'DASHSCOPE_API_KEY', 'ARK_API_KEY',
  'VOLCENGINE_API_KEY', 'LAS_API_KEY', 'ZHIPU_API_KEY', 'BIGMODEL_API_KEY', 'TENCENT_API_KEY',
  'TOKENHUB_API_KEY', 'MINIMAX_API_KEY',
])
const SEARCH_CREDENTIALS = new Set(['PEXELS_API_KEY', 'PIXABAY_API_KEY'])

const TOOLS = {
  studio_image_gen: {
    script: 'image_gen.py',
    credentials: MEDIA_CREDENTIALS,
    description: 'Run PPT Master image_gen.py with the configured image provider. Pass one argv array for --manifest, or one per independent --reference-image edit. Requests in a batch run concurrently. Do not include the Python command or script path.',
    options: new Set(['--aspect_ratio', '--image_size', '--output', '-o', '--filename', '-f', '--model', '-m',
      '--backend', '-b', '--manifest', '--concurrency', '--reference-image', '--gif-frames', '--gif-frame-ms', '--render-md']),
    switches: new Set(['--list-backends']),
  },
  studio_image_search: {
    script: 'image_search.py',
    credentials: SEARCH_CREDENTIALS,
    description: 'Run PPT Master image_search.py with the configured image providers. Pass one argv array for a query, --batch, --promote or --from-url. Do not include the Python command or script path.',
    options: new Set(['--query-variant', '--filename', '-o', '--output', '--provider', '--orientation', '--purpose',
      '--slide', '--min-width', '--min-height', '--require-terms', '--manifest', '--batch', '--concurrency',
      '--max-candidates', '--candidate-page', '--promote', '--from-url']),
    switches: new Set(['--strict-no-attribution', '--save-candidates']),
  },
}

function parseRequest(request, tool) {
  if (!Array.isArray(request) || !request.length || request.length > 64 ||
      request.some(value => typeof value !== 'string' || value.includes('\0') || value.length > 6000)) {
    throw new Error('Use a nonempty array of image CLI arguments.')
  }
  let positional = false
  for (let i = 0; i < request.length; i++) {
    const value = request[i]
    const equals = value.indexOf('=')
    const flag = equals < 0 ? value : value.slice(0, equals)
    if (!value.startsWith('-') && !positional) {
      positional = true
      continue
    }
    if (equals < 0 && tool.switches.has(flag)) continue
    if (!tool.options.has(flag)) throw new Error('Unsupported option in image CLI arguments.')
    if (equals < 0 && (++i === request.length || request[i].startsWith('-'))) {
      throw new Error('A value is required after the image CLI option.')
    }
  }
  return request
}

export function apply(ctx) {
  const executable = process.env.STUDIO_IMAGE_PYTHON
  if (!executable) return
  const settings = process.env.STUDIO_IMAGE_TOOLS?.split(',') ?? []
  const available = Object.entries(TOOLS).filter(([id]) => settings.includes(id))
  let active = Promise.resolve()
  for (const [id, tool] of available) {
    const secrets = Object.entries(process.env).filter(([key]) => tool.credentials.has(key))
    const childEnv = Object.fromEntries(Object.entries(process.env).filter(([key]) => !SENSITIVE.test(key)))
    Object.assign(childEnv, Object.fromEntries(secrets))
    const script = path.join(process.cwd(), 'skills', 'ppt-master', 'scripts', tool.script)
    const redact = input => secrets.reduce((output, [, value]) => value ? output.replaceAll(value, '[redacted]') : output, input)
    async function execute({ requests }) {
      if (!Array.isArray(requests) || requests.length < 1 || requests.length > 32) {
        throw new Error('Supply between 1 and 32 independent image CLI requests per batch.')
      }
      const parsed = requests.map(request => parseRequest(request, tool))
      const output = []
      const concurrency = Math.max(1, Math.min(6, Number.parseInt(process.env.IMAGE_CONCURRENCY ?? '4', 10) || 4))
      for (let i = 0; i < parsed.length; i += concurrency) {
        const batch = parsed.slice(i, i + concurrency)
        const completed = await Promise.all(batch.map(async argv => {
          const isManifest = argv.includes('--manifest')
          try {
            const result = await runFile(executable, [script, ...argv], {
              cwd: process.cwd(), env: childEnv, timeout: isManifest ? 600000 : 240000, maxBuffer: 1024 * 1024,
            })
            return { ok: true, output: redact(result.stdout).slice(-7000) }
          } catch (error) {
            const text = [error.stdout, error.stderr].filter(Boolean).join('\n')
            return { ok: false, output: redact(text).slice(-7000) || 'Image provider command did not complete.' }
          }
        }))
        output.push(...completed)
      }
      return JSON.stringify(output)
    }
    ctx.tools.register({
      name: id,
      description: tool.description,
      parameters: {
        type: 'object', additionalProperties: false, required: ['requests'],
        properties: { requests: { type: 'array', minItems: 1, maxItems: 32,
          items: { type: 'array', minItems: 1, maxItems: 64, items: { type: 'string' } } } },
      },
      output: { schema: { type: 'string' }, render: (_args, value) => [{ type: 'text', text: value }] },
      execute: args => {
        const next = active.then(() => execute(args))
        active = next.catch(() => {})
        return next
      },
    })
  }
}
