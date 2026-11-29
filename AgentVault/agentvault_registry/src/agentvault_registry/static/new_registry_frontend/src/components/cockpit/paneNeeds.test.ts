/**
 * V0672 72-OP1 (the desk was missing on the operators; a pane the deployment cannot serve is missing on the whole desk). Each pane declares what it NEEDS from the deployment (`needs`); the desk reads the
 * registry's own config and serves a pane only where every need is met. A pane whose rail is not served is not drawn, not offered and not counted:
 * no broken or empty tile, and never the whole desk.
 *
 * One table, read both ways for every need: unmet -> the pane is absent, met (and absent from an older registry's config) -> present.
 */
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/services/api/client', () => ({ apiClient: { get: vi.fn(), put: vi.fn() } }))

import { PANES, ALL_PANE_IDS, paneServed, type PaneContext, type PaneId } from './paneRegistry'

const admin = (config: Record<string, unknown>): PaneContext => ({ config: config as PaneContext['config'], isAdmin: true })

/** what each need reads in the registry config: a config that does NOT meet it, and one that does */
const NEEDS: Record<string, { unmet: Record<string, unknown>; met: Record<string, unknown> }> = {
  liability: { unmet: { liability_mode: 'off' }, met: { liability_mode: 'enforce' } },
  exchange: { unmet: { exchange_enabled: false }, met: { exchange_enabled: true } },
  fx: { unmet: { fx_enabled: false }, met: { fx_enabled: true } },
  guild: { unmet: { guild_enabled: false }, met: { guild_enabled: true } },
}

/** the panes that read each rail, as the pane's own source reads them */
const EXPECTED: Record<string, PaneId[]> = {
  liability: ['decisions', 'receipts', 'latency', 'telemetry'],
  exchange: ['market', 'bookmini', 'book', 'holdings'],
  fx: ['forex'],
  guild: ['guildboard'],
}

describe('the desk serves a pane only where the deployment meets its needs', () => {
  it('has every pane say what it needs, in words the table knows', () => {
    for (const id of ALL_PANE_IDS) {
      const needs = (PANES[id] as { needs?: string[] }).needs
      expect(Array.isArray(needs), `${id} declares no needs (an empty list says it needs nothing)`).toBe(true)
      for (const n of needs!) expect(Object.keys(NEEDS), `${id} needs "${n}", which this table does not read`).toContain(n)
    }
  })

  it('names, for each need, exactly the panes that read that rail', () => {
    for (const [need, ids] of Object.entries(EXPECTED)) {
      const declared = ALL_PANE_IDS.filter(id => (PANES[id] as { needs?: string[] }).needs?.includes(need))
      expect(declared.sort(), `the panes that need ${need}`).toEqual([...ids].sort())
    }
  })

  for (const [need, cfg] of Object.entries(NEEDS)) {
    it(`leaves out the panes that need ${need} where it is not served, and serves them where it is`, () => {
      for (const id of EXPECTED[need]) {
        expect(paneServed(id, admin(cfg.unmet)), `${id} is drawn where ${need} is not served`).toBe(false)
        expect(paneServed(id, admin(cfg.met)), `${id} is missing where ${need} is served`).toBe(true)
        expect(paneServed(id, admin({})), `${id} is hidden from a config that says nothing (an older registry)`).toBe(true)
      }
    })
  }

  it('leaves a pane that needs nothing alone, whatever the config says', () => {
    const off = admin({ liability_mode: 'off', exchange_enabled: false, fx_enabled: false, guild_enabled: false })
    for (const id of ['agents', 'agentops', 'denials', 'chats', 'orgs', 'webhooks', 'senate', 'quickactions', 'stop'] as PaneId[]) {
      expect(paneServed(id, off), `${id} needs nothing the config can refuse`).toBe(true)
    }
  })

  it('still leaves out an admin pane for a member (the older rule, now absence and not a tile)', () => {
    const member: PaneContext = { config: {} as PaneContext['config'], isAdmin: false }
    expect(paneServed('release', member)).toBe(false)
    expect(paneServed('settlements', member)).toBe(false)
  })
})
