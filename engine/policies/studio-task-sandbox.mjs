export const name = 'studio-task-sandbox'

export function apply(ctx) {
  if (!['seatbelt', 'bubblewrap'].includes(process.env.STUDIO_TASK_ISOLATION)) {
    throw new Error('PPT Studio must launch Harness inside its task sandbox.')
  }
  // The launcher applies the OS policy to Harness itself. Shell commands and
  // their descendants inherit that policy without trying to create another one.
  ctx.provide('sandbox', Object.freeze({
    confine(argv, _policy, signal) {
      signal?.throwIfAborted()
      return {
        argv,
        enforcement: 'full',
        denialSignatures: ['operation not permitted', 'permission denied'],
        runnerFailureRules: [],
      }
    },
  }))
}
