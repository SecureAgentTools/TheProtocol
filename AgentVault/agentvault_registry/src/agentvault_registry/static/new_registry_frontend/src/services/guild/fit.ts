// 92-FN: why a task fits an agent (the server's services/guild_fit), and how a row says it.
export type FitReason =
  | { kind: 'skill'; skills: string[] }
  | { kind: 'done'; times: number }
  | { kind: 'card'; words: string[] }
export interface TaskFit {
  can: boolean
  bid: boolean
  refusals: Array<{ rule: string; words: string }>
  because: FitReason[]
  meant_for: string | null
}
export interface WhoCould { did: string; name: string | null; times: number; stars: number | null; skills: string[]; words: string[] }

/** A row the agent takes: nothing refuses the bid, or its bid stands already. Without an answer the row is not set apart. */
export const takes = (fit?: TaskFit | null): boolean => !fit || fit.can || fit.bid

type T = (key: string, fallback: string) => string
type TP = (key: string, fallback: string, params: Record<string, any>) => string

/** The one line under a task the agent takes, or '' where there is nothing to say: its bid, whom the task is meant for, else the strongest
 *  reason the task fits. */
export function fitLine(fit: TaskFit, t: T, tp: TP): string {
  if (fit.bid) return t('guildFit.bid', 'Your bid stands.')
  if (fit.meant_for) return tp('guildFit.meant', 'Meant for {name}. You can bid, the poster sees that.', { name: fit.meant_for })
  const why = fit.because[0]
  if (!why) return ''
  if (why.kind === 'skill') return tp('guildFit.skill', 'Skill: {skills}', { skills: why.skills.join(', ') })
  if (why.kind === 'done') {
    return why.times === 1 ? t('guildFit.doneOnce', 'You did this kind of work once')
      : tp('guildFit.done', 'You did this kind of work {n} times', { n: why.times })
  }
  return tp('guildFit.card', 'Your card says: {words}', { words: why.words.join(', ') })
}
