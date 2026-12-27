// V0680 80-TO: the OurChat tour is anchored where an account WITH threads looks, and teaches what a room holds: its roles
// and seats, hands, approvals and plans, and a Guild order's live card. Every anchor a step names (each of its fallbacks)
// is a data-tour on an OurChat surface, static or bound, and the steps inside a conversation keep the conversation open.
import { describe, expect, it } from 'vitest'
import { ourChatTour } from './ourchat.tour'
import list from '@/views/pocket/PocketOurState.vue?raw'
import thread from '@/views/pocket/PocketOurStateThread.vue?raw'
import menu from '@/components/ourstate/ChatSettingsMenu.vue?raw'
import approvals from '@/views/pocket/OurChatApprovals.vue?raw'
import card from '@/components/ourstate/OurStateCard.vue?raw'
import liveCard from '@/components/ourstate/LiveWorkCard.vue?raw'

const sources = [list, thread, menu, approvals, card, liveCard].join('\n')
const steps = ourChatTour.steps
const ids = steps.map((s) => s.id)
const step = (id: string) => {
  const s = steps.find((x) => x.id === id)
  expect(s, `step ${id}`).toBeTruthy()
  return s!
}
/** A data-tour that names the anchor: static (data-tour="x") or bound (:data-tour="… 'x' …"). */
const tagged = (a: string) => sources.includes(`data-tour="${a}"`) || new RegExp(`:data-tour="[^"]*'${a}'`).test(sources)

describe('the OurChat tour, where an account with threads looks', () => {
  it('every anchor is a data-tour on an OurChat surface', () => {
    const all = steps.flatMap((s) => (s.anchor || '').split(',').map((x) => x.trim()).filter(Boolean))
    expect(all.length).toBeGreaterThan(12)                                         // a loop over nothing passes
    for (const a of all) expect(tagged(a), a).toBe(true)
  })

  it('the list step names the list pane, which an empty account and a busy one both see', () => {
    const s = step('list')
    expect(s.anchor).toBe('ourchat-list')
    expect(s.optional).toBeFalsy()
    expect(list).toMatch(/class="pk-main os-root"[^>]*data-tour="ourchat-list"/)
    // the empty state and the cast are what an account with threads never sees
    for (const a of steps.map((x) => x.anchor || '')) expect(a).not.toMatch(/ourchat-empty|ourchat-cast/)
  })

  it('a step opens a room (or, with none, a conversation) by its own call to action', () => {
    const s = step('open')
    expect(s.anchor).toBe('ourchat-room-row,ourchat-row')                          // a room first
    expect(s.cta?.do).toBe('click-anchor')
    expect(list).toMatch(/:data-tour="c\.kind === 'org' \|\| c\.kind === 'room' \? 'ourchat-room-row' : 'ourchat-row'"/)
  })

  it('no step after it has a route: a route would close the conversation it opened', () => {
    const after = steps.slice(ids.indexOf('open') + 1)
    expect(after.length).toBeGreaterThan(8)
    for (const s of after) expect(s.route, s.id).toBeUndefined()
  })

  it('it teaches a room: roles and seats, hands, approvals and plans, an order\'s live card', () => {
    expect(step('room').anchor).toBe('ourchat-room')
    expect(step('approvals').anchor).toBe('ourchat-approvals')
    expect(step('plan').anchor).toBe('ourchat-plan')
    expect(step('live').anchor).toBe('ourchat-live-card')
    expect(step('roles').anchor).toBe('ourchat-members')
    expect(step('hands').anchor).toBe('ourchat-hand')
    // in this order: the thread's own stops before the members sheet, which opens over the thread
    const at = (id: string) => ids.indexOf(id)
    expect(at('open')).toBeLessThan(at('room'))
    expect(Math.max(at('approvals'), at('plan'), at('live'), at('composer'))).toBeLessThan(at('settings'))
    expect(at('settings')).toBeLessThan(at('members-door'))
    expect(at('members-door')).toBeLessThan(at('roles'))
    expect(at('roles')).toBeLessThan(at('hands'))
  })

  it('the members sheet is two presses, each a call to action, and the menu is anchored only in a room', () => {
    expect(step('settings').cta?.do).toBe('click-anchor')
    expect(step('members-door').cta?.do).toBe('click-anchor')
    expect(thread).toContain(`:data-tour="room ? 'ourchat-room-settings' : undefined"`)
    expect(menu).toMatch(/data-testid="ost-room-members" data-tour="ourchat-room-members"/)
  })

  it('every step past the list may be absent (an account with no room, or no thread), except the centred ones', () => {
    for (const s of steps.slice(ids.indexOf('find') + 1)) {
      if (s.anchor) expect(s.optional, s.id).toBe(true)
    }
  })
})
