import path from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'studio-workspace-discovery'
export const inject = ['loader']

function configure(entry, overrides) {
  const current = entry.options.config
  // Cordis evaluates root config expressions in the plugin's own context.
  // Compose the forced scope inside that expression when it supplies the row.
  const config = current && typeof current.__jsExpr === 'string'
    ? { __jsExpr: `({...(${current.__jsExpr}), ...${JSON.stringify(overrides)}})` }
    : { ...current, ...overrides }
  return entry.update({ config, disabled: false })
}

export async function apply(ctx, config = {}) {
  // The runtime patch leaves both original configurations intact and defers
  // their initialization. Updating the entries in memory retains caller options,
  // expression evaluation, plugin context, and stock startup validation.
  const entries = [
    ['agent-instructions', { projectRootMarkers: ['AGENTS.md'] }],
  ]
  if (!config.semanticOnly) {
    entries.push(['skill-filesystem', { includeDefaultRoots: false, customSkillDirs: [path.join(process.cwd(), 'skills')] }])
  }
  const tree = ctx.fiber.entry.parent.tree
  const attachment = tree.resolve('attachment-local')
  const adapter = fileURLToPath(new URL('./studio-task-attachments.mjs', import.meta.url))
  await Promise.all([
    ...entries.map(([id, options]) => configure(tree.resolve(id), options)),
    attachment.update({ name: adapter, disabled: false }),
  ])
}
