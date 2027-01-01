/**
 * V0692 92-SP3: the words of a session's row and of the one line, with the registry's times in the reader's locale. The two
 * components share them, so that the line and the section never say different things.
 */
import { appLocale } from '@/services/appLocale'
import type { Plan, RowState, SessionRow, SessionsView, KeeperState } from '@/services/chat/sessionsView'

type T = (key: string, fallback: string) => string
type Tp = (key: string, fallback: string, params: Record<string, any>) => string
export interface Words { t: T; tp: Tp }

/** "12:40" today, "Fri 15:00" on another day. */
export function atTime(ms: number, now: number): string {
  const d = new Date(ms)
  if (!ms || Number.isNaN(d.getTime())) return ''
  const sameDay = d.toDateString() === new Date(now).toDateString()
  return new Intl.DateTimeFormat(appLocale(), sameDay ? { hour: '2-digit', minute: '2-digit' }
    : { weekday: 'short', hour: '2-digit', minute: '2-digit' }).format(d)
}

/** The bar of the plan in words: the share, of which window, when it starts anew, and what stands under it. */
export function planWords(plan: Plan, now: number, w: Words): { pct: string; of: string; anew: string; under: string } {
  const pct = `${Math.round(plan.percent)} %`
  let under = plan.stop !== null ? w.tp('ourstate.sessions.opensUntil', 'opens until {p} %', { p: plan.stop }) : ''
  if (plan.full) {
    under = plan.resetsMs ? w.tp('ourstate.sessions.opensNothing', 'opens nothing until {time}', { time: atTime(plan.resetsMs, now) })
      : w.t('ourstate.sessions.opensNothingNew', 'opens nothing until the plan starts anew')
  }
  return {
    pct: plan.estimate ? w.tp('ourstate.sessions.about', 'about {text}', { text: pct }) : pct,
    of: plan.window === 'five_hours' ? w.t('ourstate.sessions.ofFive', 'of the five hours') : w.t('ourstate.sessions.ofWeek', 'of the week'),
    anew: plan.resetsMs ? w.tp('ourstate.sessions.newAt', 'new {time}', { time: atTime(plan.resetsMs, now) }) : '',
    under,
  }
}

/** "9 min", "1 h 18", "3 d". */
export function lasted(from: number, now: number, w: Words): string {
  const min = Math.max(0, Math.floor((now - from) / 60_000))
  if (min < 60) return w.tp('ourstate.sessions.min', '{m} min', { m: min })
  if (min < 48 * 60) return w.tp('ourstate.sessions.hours', '{h} h {m}', { h: Math.floor(min / 60), m: String(min % 60).padStart(2, '0') })
  return w.tp('ourstate.sessions.days', '{d} d', { d: Math.floor(min / 1440) })
}

/** The word of a mark: what is read out for it. */
export function markWord(state: RowState | KeeperState, w: Words): string {
  switch (state) {
    case 'waits': return w.t('ourstate.sessions.stWaits', 'waits for you')
    case 'held': return w.t('ourstate.sessions.stHeld', 'called')
    case 'opening': return w.t('ourstate.sessions.stOpening', 'opening')
    case 'closing': return w.t('ourstate.sessions.stClosing', 'closing')
    case 'works': return w.t('ourstate.sessions.stWorks', 'works')
    case 'idle': return w.t('ourstate.sessions.stIdle', 'idle')
    case 'old': return w.t('ourstate.sessions.stOld', 'no report')
    case 'stopped': return w.t('ourstate.sessions.stStopped', 'the keeper is stopped')
    default: return w.t('ourstate.sessions.stClosed', 'closed')
  }
}

/** The state beside the name: present tense while the reports come, past when they stopped. */
export function stateText(row: SessionRow, view: SessionsView, now: number, w: Words): string {
  const at = atTime(view.lastMs, now)
  if (row.state !== 'closed' && row.state !== 'held' && view.keeper === 'old') {
    return row.state === 'works' ? w.tp('ourstate.sessions.worked', 'worked at {time}', { time: at })
      : w.tp('ourstate.sessions.wasAt', '{state} at {time}', { state: markWord(row.state, w), time: at })
  }
  if (row.state !== 'closed' && row.state !== 'held' && view.keeper === 'stopped') {
    return w.tp('ourstate.sessions.openAt', 'open at {time}', { time: at })
  }
  if (row.state === 'closed') return markWord('closed', w)
  if (row.state === 'waits') return markWord('waits', w)
  if (row.state === 'held') {
    return w.tp('ourstate.sessions.calledFor', 'called {ago}', { ago: lasted(row.calledMs || row.sinceMs, now, w) })
  }
  return `${markWord(row.state, w)} ${lasted(row.sinceMs, now, w)}`
}

/** Who called it, as a name: the owner, an order, one of the owner's agents, or somebody else. */
export function callerName(by: string | null, names: Map<string, string>, w: Words): string {
  if (!by) return ''
  if (by === 'owner') return w.t('ourstate.sessions.byYou', 'you')
  if (by === 'order') return w.t('ourstate.sessions.byOrder', 'an order')
  return names.get(by) || w.t('ourstate.sessions.byOther', 'somebody else')
}

/** Why a called session does not open yet, in one short line for its row. */
export function heldRow(row: SessionRow, resetsMs: number | null, now: number, w: Words): string {
  switch (row.held) {
    case 'places': return w.t('ourstate.sessions.rowPlaces', 'waits for a place')
    case 'agent': return w.t('ourstate.sessions.rowAgent', 'waits for its other session')
    case 'folder': return w.t('ourstate.sessions.rowFolder', 'waits for its folder')
    case 'window': return w.t('ourstate.sessions.rowWindow', 'it is open in a window')
    case 'hours': return w.t('ourstate.sessions.rowHours', 'waits for its hours')
    case 'starts': return w.t('ourstate.sessions.rowStarts', 'waits, many starts this hour')
    case 'rings': return w.t('ourstate.sessions.rowRings', 'paused after many calls')
    case 'usage': return resetsMs ? w.tp('ourstate.sessions.rowUsageAt', 'waits until {time}', { time: atTime(resetsMs, now) })
      : w.t('ourstate.sessions.rowUsage', 'waits for the new plan')
    case 'unread': return w.t('ourstate.sessions.rowUnread', 'waits for the plan to be read')
    default: return w.t('ourstate.sessions.rowPlaces', 'waits for a place')
  }
}

/** The same reason as a sentence, for the notice on top. */
export function heldSay(row: SessionRow, resetsMs: number | null, now: number, w: Words): string {
  switch (row.held) {
    case 'places': return w.t('ourstate.sessions.sayPlaces', 'As many sessions are open as the limit allows. It opens when a place is free.')
    case 'agent': return w.t('ourstate.sessions.sayAgent', 'Its agent already runs a session. It opens when that one ends.')
    case 'folder': return w.t('ourstate.sessions.sayFolder', 'Its folder is in use. It opens when the folder is free.')
    case 'window': return w.t('ourstate.sessions.sayWindow', 'It is open in a window, by hand. The keeper leaves it alone.')
    case 'hours': return w.t('ourstate.sessions.sayHours', 'It opens only at its set hours.')
    case 'starts': return w.t('ourstate.sessions.sayStarts', 'Too many sessions were started this hour. It opens later.')
    case 'rings': return w.t('ourstate.sessions.sayRings', 'It was called again and again while no order moved. A line of yours opens it.')
    case 'usage': return resetsMs
      ? w.tp('ourstate.sessions.sayUsageAt', 'The plan is used up to the mark. It opens at {time}.', { time: atTime(resetsMs, now) })
      : w.t('ourstate.sessions.sayUsage', 'The plan is used up to the mark. It opens when the plan starts anew.')
    case 'unread': return w.t('ourstate.sessions.sayUnread', 'How much of the plan is used could not be read. It opens when it can.')
    default: return ''
  }
}

/** The plan in the one line: "week 61 %", "five hours 88 %", or what the mark holds back. */
export function planText(view: SessionsView, now: number, w: Words): string {
  const p = view.plan
  if (!p) return ''
  if (p.full) {
    return p.resetsMs ? w.tp('ourstate.sessions.opensNothing', 'opens nothing until {time}', { time: atTime(p.resetsMs, now) })
      : w.t('ourstate.sessions.opensNothingNew', 'opens nothing until the plan starts anew')
  }
  const pct = Math.round(p.percent)
  const text = p.window === 'five_hours' ? w.tp('ourstate.sessions.lineFive', 'five hours {p} %', { p: pct })
    : w.tp('ourstate.sessions.lineWeek', 'week {p} %', { p: pct })
  return p.estimate ? w.tp('ourstate.sessions.about', 'about {text}', { text }) : text
}

/** The one line under the title. */
export function lineText(view: SessionsView, now: number, w: Words): string {
  if (view.keeper === 'stopped') return markWord('stopped', w)
  if (view.keeper === 'old') return w.tp('ourstate.sessions.noReportSince', 'no report since {time}', { time: atTime(view.lastMs, now) })
  const waits = view.rows.filter((r) => r.state === 'waits')
  if (waits.length === 1) return w.tp('ourstate.sessions.waitsForYou', '{name} waits for you', { name: waits[0].title })
  if (waits.length > 1) return w.tp('ourstate.sessions.waitForYou', '{n} wait for you', { n: waits.length })
  if (view.held) return w.tp('ourstate.sessions.heldTitle', '{name} is called and does not open yet', { name: view.held.title })
  const count = (s: RowState) => view.rows.filter((r) => r.state === s).length
  const parts: string[] = []
  if (count('works')) parts.push(w.tp('ourstate.sessions.nWork', '{n} at work', { n: count('works') }))
  if (count('idle')) parts.push(w.tp('ourstate.sessions.nIdle', '{n} idle', { n: count('idle') }))
  if (count('opening')) parts.push(w.tp('ourstate.sessions.nOpening', '{n} opening', { n: count('opening') }))
  if (count('closing')) parts.push(w.tp('ourstate.sessions.nClosing', '{n} closing', { n: count('closing') }))
  const what = parts.join(', ') || w.t('ourstate.sessions.noneOpen', 'none open')
  return [what, planText(view, now, w)].filter(Boolean).join(' · ')
}
