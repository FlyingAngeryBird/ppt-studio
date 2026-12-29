export const name = 'studio-production-handoff'
export const inject = ['tools']

const finishingScript = /(?:^|[\s/"'=])(?:total_md_split|notes_to_audio|finalize_svg|svg_to_pptx|narration_sync)\.py(?=$|[\s"';|&)])/i

export function apply(ctx) {
  ctx.on('tools/pre-execute', async (call, next) => {
    const command = call.arguments?.command
    if (typeof command === 'string' && finishingScript.test(command)) {
      return {
        kind: 'deny',
        reason: 'PPT Studio handles notes splitting, narration, finalization and PPTX export. Finish the turn once the SVG draft, requested notes and any visual review records are ready.',
      }
    }
    return next()
  }, { prepend: true })
}
