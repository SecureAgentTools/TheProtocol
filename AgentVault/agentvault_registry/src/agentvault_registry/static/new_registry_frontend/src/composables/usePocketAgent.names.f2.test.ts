import { beforeEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'

/**
 * V0681 80-F2 pocket 13 (gwo_04aab06be9d3a1446055510f): Pocket's "Working as" showed a bare DID ("did:theproto...83abd7") for an agent whose
 * credential was saved in this browser without a name, while the account's own list carried the name: a saved entry hid the account's row for the
 * same agent. The saved entry now takes its name from the account's row (or the acting agent) when it carries none. RED before: no name.
 */
const h = vi.hoisted(() => ({ auth: null as any, stored: {} as Record<string, any> }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => h.auth }))
vi.mock('@/services/agentCredentialsStore', () => ({
  agentCredentialsStore: { getAllCredentials: () => h.stored, isSealedLocked: () => false },
}))
vi.mock('@/services/credentialVault', () => ({ credentialVault: { onChange: () => {} } }))

import { usePocketAgent } from './usePocketAgent'

const DID = 'did:theprotocol:sandbox-g.theprotocol.cloud:0b6d5e6c-0000-4000-8000-0000083abd7'

function store(rows: any[], active: any = null) {
  h.auth = reactive({
    availableAgents: rows, activeAgent: active, agentToken: null,
    canActAs: (a: any) => !!a && a.status !== 'revoked' && (!!a.owned || !!(a.client_id && a.client_secret)),
    authenticateAsAgent: vi.fn(async () => true),
  })
}

describe('a credential saved here without a name', () => {
  beforeEach(() => { h.stored = { [DID]: { did: DID, client_id: 'cid', client_secret: 'sec' } }; localStorage.clear() })

  it('takes the name the account\'s own list gives the agent', () => {
    store([{ did: DID, name: 'Lantern Wallet (demo)', owned: true, status: 'active' }])
    const [a] = usePocketAgent().credAgents.value
    expect(a.name).toBe('Lantern Wallet (demo)')
    expect(a.client_secret).toBe('sec')        // still the saved secret, not the session
  })

  it('takes the acting agent\'s name when the list does not carry it', () => {
    store([], { did: DID, name: 'Lantern Wallet (demo)' })
    expect(usePocketAgent().credAgents.value[0].name).toBe('Lantern Wallet (demo)')
  })

  it('keeps the saved name when it has one (control)', () => {
    h.stored[DID].name = 'wallet as saved'
    store([{ did: DID, name: 'Lantern Wallet (demo)', owned: true, status: 'active' }])
    expect(usePocketAgent().credAgents.value[0].name).toBe('wallet as saved')
  })
})
