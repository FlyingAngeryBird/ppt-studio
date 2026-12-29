import { randomUUID } from 'node:crypto'
import { mkdir, open, rename, rm } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const modulesDir = process.env.PPT_STUDIO_DSH_MODULES || path.resolve(import.meta.dirname, '..', 'node_modules')
const require = createRequire(path.join(modulesDir, '..', 'package.json'))
const { LocalAttachmentStore, prepareImageFile } = await import(
  pathToFileURL(require.resolve('@deepseek-ai/dsh-attachment-local')).href
)

export default class StudioTaskAttachments extends LocalAttachmentStore {
  constructor(ctx, config) {
    super(ctx, { ...config, dshHome: process.env.DSH_HOME })
    this.preparations = new Set()
  }

  async prepare(input) {
    const limit = Math.max(1, Number(this.imageCompressionConcurrency) || 4)
    while (this.preparations.size >= limit) {
      await Promise.race(this.preparations)
    }
    const prepared = prepareImageFile(input, this.imageLimits, this.normalizationPolicy)
    const pending = prepared.catch(() => {})
    this.preparations.add(pending)
    try {
      return await prepared
    } finally {
      this.preparations.delete(pending)
    }
  }

  async saveImages(inputs) {
    this.validateImageBatch(inputs)
    const prepared = await Promise.all(inputs.map(input => this.prepare(input)))
    const references = []
    for (const image of prepared) references.push(await this.publish(image))
    return references
  }

  async saveImage(input) {
    return this.publish(await this.prepare(input))
  }

  async publish({ data, ref }) {
    const target = this.imageHostPath(ref)
    const folder = path.dirname(target)
    await mkdir(folder, { recursive: true, mode: 0o700 })
    // The session is task-local and disposable on host restart. Keep atomic
    // visibility and the upstream digest without syncing ancestor directories
    // beyond the task or creating a second link to the same inode.
    const temporary = path.join(folder, `${randomUUID()}.tmp`)
    try {
      const file = await open(temporary, 'wx', 0o400)
      try {
        await file.writeFile(data)
        await file.sync()
      } finally {
        await file.close()
      }
      await rename(temporary, target)
    } finally {
      await rm(temporary, { force: true }).catch(() => {})
    }
    return ref
  }
}
