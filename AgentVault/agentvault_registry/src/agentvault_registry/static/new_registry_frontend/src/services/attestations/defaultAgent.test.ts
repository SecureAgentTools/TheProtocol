/**
 * V0681 80-F1 (attestations 4): the attestations page opens on the agent the person acts as. On Gallery it opened on the cooperative's
 * treasury (the list's first) while the person acted as the wallet. RED before: the page took the list's first agent.
 */
import { describe, expect, it } from 'vitest'
import { defaultAgentDid } from './defaultAgent'
import view from '@/views/AgentAttestations.vue?raw'

const list = [{ did: 'did:x:treasury' }, { did: 'did:x:wallet' }]

describe('the attestations page opens on the acting agent (80-F1)', () => {
  it('the acting agent, when it is one of the person\'s', () => {
    expect(defaultAgentDid(list, 'did:x:wallet')).toBe('did:x:wallet')
  })

  it('else the list\'s first, as before; else none', () => {
    expect(defaultAgentDid(list, 'did:x:someone-elses')).toBe('did:x:treasury')
    expect(defaultAgentDid(list, null)).toBe('did:x:treasury')
    expect(defaultAgentDid([], 'did:x:wallet')).toBe('')
  })

  it('the page asks it, with the acting agent only while its token holds', () => {
    expect(view).toContain('selectedDid.value = defaultAgentDid(myAgentList.value, auth.agentToken ? auth.activeAgent?.did : null)')
    expect(view).not.toContain('selectedDid.value = myAgentList.value[0].did')
  })
})
