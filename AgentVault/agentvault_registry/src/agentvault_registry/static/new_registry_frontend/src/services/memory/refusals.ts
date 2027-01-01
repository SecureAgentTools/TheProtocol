/**
 * V0692 92-M4: a refusal of the memory in the page's language, by its code; an unknown code keeps the registry's own sentence.
 */
import { serverRefusal } from '@/services/api/refusal'
import type { PlainT } from './types'

const WORDS: Record<string, [string, string]> = {
  memory_off: ['memory.refusal.off', 'A memory is not offered on this registry.'],
  sign_in: ['memory.refusal.signIn', 'A memory is read and decided signed in, never with an API key.'],
  changed_since: ['memory.refusal.changed', 'It changed since you read it. Nothing happened; the page shows the new text.'],
  not_waiting: ['memory.refusal.notWaiting', 'This proposal does not wait any more.'],
  no_entry: ['memory.refusal.noEntry', 'There is no such entry.'],
  no_lane: ['memory.refusal.noLane', 'There is no such lane.'],
  gone: ['memory.refusal.gone', 'That entry is closed already.'],
  memory_full: ['memory.refusal.full', 'This account holds as many entries as it may. Erase or take back some first.'],
  over_the_ceiling: ['memory.refusal.ceiling', 'With this rule an agent would load more rules than a session takes. Nothing happened.'],
  lane_exists: ['memory.refusal.laneExists', 'There is a lane with that name already.'],
  lane_name: ['memory.refusal.laneName', 'A name starts with a letter or digit and holds letters, digits, spaces and _ . / : - (120 at most).'],
  too_many_lanes: ['memory.refusal.tooManyLanes', 'This account has as many lanes as it may.'],
  writes_today: ['memory.refusal.writes', 'Enough was written today. It works again tomorrow.'],
}

export function refusalWords(e: any, t: PlainT): string {
  const code = serverRefusal(e)?.error
  const known = typeof code === 'string' ? WORDS[code] : undefined
  if (known) return t(known[0], known[1])
  const said = e?.response?.data?.detail
  if (typeof said === 'string' && said.trim()) return said
  return t('memory.refusal.other', 'The registry did not answer as expected. Nothing was changed.')
}

export const codeOf = (e: any): string => String(serverRefusal(e)?.error || '')
