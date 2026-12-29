import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises, RouterLinkStub } from '@vue/test-utils'

/**
 * 90-KL: a permission's name on the mandate card is data, printed as it is in every language: each place that shows one says so
 * to a browser's translation (translate="no"). The console suite's check for raw translation keys reads the same mark, so it
 * needs no list of names of its own.
 */
const h = vi.hoisted(() => ({ api: {} as Record<string, ReturnType<typeof vi.fn>> }))
vi.mock('@/services/api/liability', () => ({ liabilityApi: new Proxy({}, { get: (_t, k: string) => (h.api[k] ??= vi.fn()) }) }))
vi.mock('@/services/api/agents', () => ({ agentApi: { getMyAgents: vi.fn().mockResolvedValue([]) } }))

import CockpitCard from './CockpitCard.vue'

const NAMES = ['contracts.engage', 'a2a.pay', 'teg.transfer']
const mandate = { id: 'm1', agent_did: 'did:theprotocol:m1', status: 'signed', tier: 'standard', scope: ['contracts.engage'],
  issued_at: '2026-10-14T00:00:00Z', content_hash: 'ab'.repeat(32), resolved: { valid: true, effective_scope: ['a2a.pay'], reasons: [] } }

/** Every text on the card that is one of the names, and whether it sits under translate="no". */
function namesShown(root: Element): [string, boolean][] {
  const out: [string, boolean][] = []
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = (n.textContent || '').trim()
    if (NAMES.includes(t)) out.push([t, !!n.parentElement?.closest('[translate="no"]')])
  }
  return out
}

describe('the names of permissions on the Cockpit Card', () => {
  it('are marked as not to be translated, wherever one stands', async () => {
    h.api.delegatable = vi.fn().mockResolvedValue({ mode: 'enforce', delegatable: ['contracts.engage', 'a2a.pay'],
      non_delegatable: ['teg.transfer'], presence: { totp_enrolled: true } })
    h.api.myMandates = vi.fn().mockResolvedValue({ mandates: [mandate] })
    h.api.pendingChallenges = vi.fn().mockResolvedValue({ challenges: [{ id: 'ch1', action_type: 'contracts.engage', action_ref: 'r-1',
      challenge_hash: 'cd'.repeat(32), expires_at: '2026-10-15T05:00:00Z', methods: ['device'], facts: {} }] })
    h.api.mandate = vi.fn().mockResolvedValue({ mandate, events: [], evidence: [] })
    const w = mount(CockpitCard, { global: { stubs: { Icon: true, ReadFailedNotice: true, RouterLink: RouterLinkStub } },
      attachTo: document.body })
    await flushPromises()
    await w.findAll('button').find((b) => b.text().includes('did:theprotocol:m1'))!.trigger('click')
    await flushPromises()
    const shown = namesShown(w.element as Element)
    expect(shown.map(([t]) => t).sort(), 'the card shows the prompt, the two chips, the never list, the effective and the declared scope')
      .toEqual(['a2a.pay', 'a2a.pay', 'contracts.engage', 'contracts.engage', 'contracts.engage', 'teg.transfer'])
    expect(shown.filter(([, marked]) => !marked)).toEqual([])
    w.unmount()
  })
})
