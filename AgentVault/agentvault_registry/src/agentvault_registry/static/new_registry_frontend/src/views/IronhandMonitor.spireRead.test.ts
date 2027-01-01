import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0692 92-CN point 1 (orders_v0692/DESIGN_92CN): an entry on the identity server is there, missing, or was not looked at.
 * A page over a server that was not read says so: no verdict, no counts, no red dot.
 */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn(), delete: vi.fn() } }))

import IronhandMonitor from './IronhandMonitor.vue'

const agent = (name: string, there: boolean | null) => ({ did: `did:theprotocol:${name}`, name, spiffe_id: `spiffe://x/agent/${name}`,
  mtls_enabled: true, enrolled_at: '2026-12-01T00:00:00+00:00', spire_entry_exists: there, status: 'active' })
const answer = (summary: Record<string, unknown>, enrolled: unknown[]) => ({ data: {
  summary: { db_enrolled: enrolled.length, db_revoked: 0, service_entries: 0, operator_entries: 0, ...summary }, enrolled, revoked: [], orphans: [], services: [], operators: [] } })
const unread = { spire_read: false, total_spire_entries: null, agent_entries: null, service_entries: null, operator_entries: null, orphan_entries: null, missing_entries: null }

async function page(data: unknown) {
  h.get.mockResolvedValue(data)
  const w = mount(IronhandMonitor, { global: { stubs: { Icon: true, ConfirmActionModal: true } } })
  await flushPromises()
  return w
}
const dots = (w: Awaited<ReturnType<typeof page>>) => w.findAll('tbody tr .ih-dot').map((d) => [d.classes().filter((c) => c !== 'ih-dot'), d.attributes('title')])

describe('the IRONHAND monitor over a server that was or was not read', () => {
  beforeEach(() => { h.get.mockReset() })

  it('not read: says so, gives no verdict and no counts, and no agent is red', async () => {
    const w = await page(answer(unread, [agent('a', null), agent('b', null)]))
    const banner = w.find('.ih-integrity')
    expect(banner.text()).toContain('Not checked')
    expect(banner.text()).toContain('was not read')
    expect(banner.text()).not.toMatch(/integrity ok|breach|orphans|missing &|\d+ missing/i)
    expect(banner.classes()).toContain('ih-integrity-unknown')
    expect(dots(w)).toEqual([[['ih-dot-unknown'], 'SPIRE entry not checked'], [['ih-dot-unknown'], 'SPIRE entry not checked']])
    const stat = (label: string) => w.findAll('.ih-stat').find((s) => s.find('.ih-stat-label').text() === label)!.find('.ih-stat-value').text()
    expect([stat('Orphans'), stat('Missing')]).toEqual(['—', '—'])
    expect(stat('SPIRE Entries')).toMatch(/^—\s*\/\s*—$/)
    w.unmount()
  })

  it('read: there, missing and not looked at are three different dots, and a missing one is a breach', async () => {
    const w = await page(answer({ spire_read: true, total_spire_entries: 2, agent_entries: 1, orphan_entries: 0, missing_entries: 1 },
      [agent('a', true), agent('b', false), agent('c', null)]))
    expect(dots(w)).toEqual([[['ih-dot-ok'], 'SPIRE entry confirmed'], [['ih-dot-bad'], 'SPIRE entry missing'], [['ih-dot-unknown'], 'SPIRE entry not checked']])
    expect(w.find('.ih-integrity').text()).toContain('Integrity breach')
    w.unmount()
  })

  it('read and nothing missing: integrity ok', async () => {
    const w = await page(answer({ spire_read: true, total_spire_entries: 1, agent_entries: 1, orphan_entries: 0, missing_entries: 0 }, [agent('a', true)]))
    expect(w.find('.ih-integrity').text()).toContain('Integrity ok')
    expect(w.find('.ih-integrity').classes()).toContain('ih-integrity-ok')
    w.unmount()
  })
})
