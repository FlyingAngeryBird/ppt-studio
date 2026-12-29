export const name = 'studio-ark-quota'
export const inject = ['agents']

const quotaCode = /\bAccountQuotaExceeded\b/
const resetTime = /\bit will reset at\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\s*[+-]\d{2}:?\d{2}|Z))(?=$|[\s,.;)\]}"'])/i

export function apply(ctx) {
  ctx.on('agent/request-error', async ({ provider, failure }, next) => {
    const message = failure?.message
    if (provider === 'ark-agent-plan' && typeof message === 'string'
      && (failure.code === 'AccountQuotaExceeded' || quotaCode.test(message))) {
      const reset = resetTime.exec(message)?.[1]
      // Returning here lets the agent finalize the original error without another provider request.
      if (reset && Date.parse(reset) > Date.now()) return
    }
    return next()
  }, { prepend: true })
}
