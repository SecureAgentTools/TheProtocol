/** V0677 77-A6: the room's Guild card carries the order's agreed test (services/chat_live_cards.guild_order_card): kind and state. */
import { describe, it, expect } from 'vitest'
import { cardView } from './cards'

describe('the Guild card\'s agreed test', () => {
  const card = (data: Record<string, unknown>) => ({ v: 1, type: 'guild.order.live', data: { order_id: 'gwo_1', title: 'T', status: 'submitted', events: [], ...data } })
  it('read when the card carries it, none when it does not', () => {
    expect((cardView(card({ acceptance: { kind: 'schema', state: 'failed' } })) as any).acceptance).toEqual({ kind: 'schema', state: 'failed' })
    expect((cardView(card({})) as any).acceptance).toBeNull()
    expect((cardView(card({ acceptance: 'schema' })) as any).acceptance).toBeNull()
    expect((cardView(card({ acceptance: { state: 'failed' } })) as any).acceptance).toBeNull()          // no kind: no test to show
  })
})
