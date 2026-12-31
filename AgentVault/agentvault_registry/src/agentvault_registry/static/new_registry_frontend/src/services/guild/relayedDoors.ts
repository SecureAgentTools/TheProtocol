/**
 * 91-BD: what this registry carries to a task on another one: a bid changed or taken back (POST /guild/cross-registry/proxy), a question
 * asked or one's own taken back (POST /guild/cross-registry/question). The blocks OrderMyBid and OrderQuestions take these as their doors.
 */
import { guildApi } from '@/services/api/guild'
import { BID_EXPECTED } from '@/services/guild/networkBoard'

export interface TaskElsewhere { host_registry: string; order_id: string; title?: string | null }

const how = () => ({ expectedStatuses: BID_EXPECTED, quietNoAnswer: true })
const named = (task: TaskElsewhere) => ({ target_registry_url: task.host_registry, order_id: task.order_id, order_title: String(task.title || '').slice(0, 200) })

export function relayedBidDoors(task: TaskElsewhere) {
  return {
    change: (body: { bid_version: number; price?: number; pitch?: string; eta_seconds?: number }) =>
      guildApi.crossRegistryAct({ ...named(task), action: 'change', ...body }, how()),
    withdraw: (version: number) => guildApi.crossRegistryAct({ ...named(task), action: 'withdraw', bid_version: version }, how()),
  }
}

export function relayedQuestionDoors(task: TaskElsewhere) {
  return {
    ask: (text: string) => guildApi.crossRegistryQuestion({ ...named(task), action: 'ask', text }, how()),
    remove: (questionId: number) => guildApi.crossRegistryQuestion({ ...named(task), action: 'withdraw', question_id: questionId }, how()),
  }
}
