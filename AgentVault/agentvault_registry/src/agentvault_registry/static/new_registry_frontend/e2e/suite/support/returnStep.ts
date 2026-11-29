/**
 * V0672 72-T3: the recovery sweep's RETURN step, as decisions (pure; unit-tested on bd85's record in src/e2eSuite/recoveryReturnStep.test.ts).
 *
 * After the 502 burst the console re-signs the saved agent by itself with a backoff (lifecycle 60, bounded 25 s). A page that requires an agent, opened before the agent
 * acts, is CANCELLED by the router guard (router/index.ts, the requiresAgent branch: next(false), "Your agent could not sign in just now ... tries again by itself"), and the
 * person stays where they were. The sweep went back after a fixed 2.5 s, swallowed the arrival wait that never completed and read the quiet page as the recovered page
 * (fes-20261122T190153Z-bd85, /forex: kept "You haven't created any API keys yet."). It now reads where the router arrived.
 */

/** Whether the router reached the asked page, or where the fresh load of it landed (a page that replaces itself). */
export function returnArrival(asked: string, freshAt: string, routerAt: string): 'arrived' | 'stayed' {
  if (!routerAt) return 'stayed'
  return routerAt === asked || (!!freshAt && routerAt === freshAt) ? 'arrived' : 'stayed'
}

export type ReturnAction = 'judge' | 'wait-for-agent-and-press-again' | 'not-measured'

/** What the step does next. Arrived: judge the page. Stayed the first time: wait (bounded) for the agent to act, then press again. Stayed after the second press: with the agent acting
 *  the console really cannot move after recovery, a failure kept, so it is judged (never masked); with the agent never acting within the bound the page cannot be reached, which is
 *  NOT MEASURED, named. */
export function returnDecision(a: { arrived: boolean, pressedAgain: boolean, agentActing: boolean }): { action: ReturnAction } {
  if (a.arrived) return { action: 'judge' }
  if (!a.pressedAgain) return { action: 'wait-for-agent-and-press-again' }
  return { action: a.agentActing ? 'judge' : 'not-measured' }
}

export function returnNotMeasuredReason(a: { asked: string, stayedAt: string, waitedMs: number, warning: string }): string {
  const seen = a.warning ? `the console said "${a.warning}"` : 'no warning was read on the screen'
  return `the return to ${a.asked} never arrived: the router stayed at ${a.stayedAt || 'an unreadable position'} (the guard cancelled the navigation of a page that needs an agent, `
    + `and the agent was not acting again after ${Math.round(a.waitedMs / 1000)} s; ${seen}), so the page the console recovered to could not be read`
}
