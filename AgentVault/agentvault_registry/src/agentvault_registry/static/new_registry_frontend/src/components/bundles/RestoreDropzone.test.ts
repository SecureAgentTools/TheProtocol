/**
 * V0688 87-KS: what the dialog says of a bundle that was restored. A new agent comes with its client secret, shown once; one of one's own
 * that was replaced keeps its credentials, so there is no secret of it, and the dialog says where a new one comes from.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { enableAutoUnmount, flushPromises, mount, RouterLinkStub } from '@vue/test-utils'

const h = vi.hoisted(() => ({ restore: vi.fn() }))
vi.mock('@/stores/bundles', () => ({ useBundlesStore: () => ({ restoreFromUpload: h.restore }) }))

import RestoreDropzone from './RestoreDropzone.vue'

const NEW = { did: 'did:theprotocol:frame.example.org:new', name: 'a', client_id: 'agent_0a1b2c3d', client_secret: 'its-secret', replaced: false }
const KEPT = { did: 'did:theprotocol:frame.example.org:kept', name: 'b', client_id: 'agent-0123456789abcdef', client_secret: null, replaced: true }

async function restored(...produced_agents: any[]) {
  h.restore.mockResolvedValueOnce({ success: true, produced_agents, warnings: [], errors: [], install_id: 1 })
  const w = mount(RestoreDropzone, { global: { stubs: { RouterLink: RouterLinkStub } } })
  await w.find('.bdl-dropzone').trigger('drop', { dataTransfer: { files: [new File(['x'], 'a.tpb')] } })
  await flushPromises()
  return w
}

enableAutoUnmount(afterEach)
beforeEach(() => { h.restore.mockReset() })

describe('a bundle that was restored', () => {
  it('shows a new agent with its secret, to be saved now', async () => {
    const w = await restored(NEW)
    expect(w.find('header').text()).toBe('Bundle restored — 1 new agent(s)')
    expect(w.find('.bdl-rv--secret').text()).toBe('its-secret')
    expect(w.text()).toContain('they are shown only once')
    expect(w.text()).not.toContain('unchanged')
  })

  it('says of an agent that was replaced that it keeps its credentials, and where new ones come from', async () => {
    const w = await restored(KEPT)
    expect(w.find('header').text()).toBe('Bundle restored — 0 new agent(s), 1 replaced')
    expect(w.text()).toContain('unchanged. A new client secret comes from resetting them.')
    expect(w.findComponent(RouterLinkStub).props('to')).toEqual({ name: 'my-agents', query: { reset: KEPT.did } })
    expect(w.find('.bdl-rv--secret').exists()).toBe(false)
    expect(w.text()).not.toContain('shown only once')
  })

  it('tells the two apart in one bundle, and takes an older registry\'s answer', async () => {
    const w = await restored(KEPT, NEW)
    expect(w.find('header').text()).toBe('Bundle restored — 1 new agent(s), 1 replaced')
    expect(w.findAll('.bdl-restore-agent').map((a) => [a.text().includes('unchanged'), a.text().includes('its-secret')])).toEqual([[true, false], [false, true]])
    const { replaced, ...older } = NEW
    expect((await restored(older)).find('.bdl-rv--secret').text()).toBe('its-secret')
  })
})
