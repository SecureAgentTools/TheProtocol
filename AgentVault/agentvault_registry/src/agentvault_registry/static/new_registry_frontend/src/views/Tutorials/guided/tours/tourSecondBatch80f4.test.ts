/**
 * V0681 80-F4: the tours' second batch from the screenshot run (80-SR's fix list, Gallery on v0680/cut2), and two class guards over
 * every tour: no history in a tour's permanent text, and no "cent" for units that have no monetary value.
 * RED before: each item below read as the fix list found it.
 */
import { describe, expect, it } from 'vitest'
import { TOURS } from '../tourRegistry'
import { agentLifecycleTour } from './agentLifecycle.tour'
import { settingsTour } from './settings.tour'
import { webhooksTour } from './webhooks.tour'
import { contractTemplatesTour } from './contractTemplates.tour'
import { opAssistantTour } from './opAssistant.tour'
import { eventLedgerTour } from './eventLedger.tour'
import { fxDeskTour } from './fxDesk.tour'
import myAgents from '@/views/MyAgents.vue?raw'
import webhookModal from '@/components/webhooks/WebhookModal.vue?raw'
import templatesTab from '@/components/contracts/TemplatesTab.vue?raw'
import forensics from '@/views/LedgerForensics.vue?raw'

type T = { steps: any[] }
const step = (t: T, id: string) => t.steps.find((s) => s.id === id)
const at = (t: T, id: string) => t.steps.findIndex((s) => s.id === id)
const opens = (s: any) => s?.cta?.do === 'click-anchor'

describe('the tours\' second batch (80-F4)', () => {
  it('agent-lifecycle 5: the List toggle is pressed, then the table is shown', () => {
    const list = step(agentLifecycleTour, 'list')
    expect(list.anchor).toBe('mya-view-list')
    expect(opens(list)).toBe(true)
    expect(myAgents).toMatch(/@click="viewMode = 'list'" title="List" data-tour="mya-view-list"/)
    const table = step(agentLifecycleTour, 'table')
    expect(at(agentLifecycleTour, 'table')).toBe(at(agentLifecycleTour, 'list') + 1)
    expect(table.anchor).toBe('mya-table')                                         // never the heading while it speaks of the table
    expect(table.optional).toBe(true)
  })

  it('settings 1, 13: what a member does, and what an administrator does', () => {
    const intro = step(settingsTour, 'intro').body
    expect(intro).not.toMatch(/creates one of each/)
    expect(intro).toMatch(/Any member can create an API key/)
    expect(intro).toMatch(/Invitation codes are an administrator's/)
    const outro = step(settingsTour, 'outro')
    expect(outro.title).not.toMatch(/Both credentials/)
    expect(outro.body).toMatch(/an administrator can also let a person in/)
  })

  it('webhooks 5: the list as it is now; 6-7: the form is closed before the list and its deliveries', () => {
    expect(step(webhooksTour, 'events').body).not.toMatch(/used to be|drifted|22 of the/)
    const close = step(webhooksTour, 'close')
    expect(close.anchor).toBe('wh-cancel')
    expect(opens(close)).toBe(true)
    expect(close.optional).toBe(true)
    expect(at(webhooksTour, 'close')).toBeGreaterThan(at(webhooksTour, 'events'))
    expect(at(webhooksTour, 'close')).toBe(at(webhooksTour, 'list') - 1)
    expect(webhookModal).toMatch(/class="nc-btn nc-btn-ghost" data-tour="wh-cancel">\s*CANCEL/)
  })

  it('contract-templates 4: 5 %, never basis points', () => {
    const create = step(contractTemplatesTour, 'create').body
    expect(create).not.toMatch(/basis points/)
    expect(create).toMatch(/capped at 5 %/)
  })

  it('contract-templates 5-9: every step between the form and the outro points at what it speaks of', () => {
    const from = at(contractTemplatesTour, 'permission')
    const to = at(contractTemplatesTour, 'outro')
    const middle = contractTemplatesTour.steps.slice(from, to)
    expect(middle.map((s) => s.id)).toEqual(['permission', 'close', 'details', 'version', 'publish', 'fork'])
    for (const s of middle) expect(s.anchor, s.id).toBeTruthy()                   // none centred over the dimmed form
    expect(step(contractTemplatesTour, 'permission').anchor).toBe('tpl-create-submit')
    expect(opens(step(contractTemplatesTour, 'close'))).toBe(true)
    expect(opens(step(contractTemplatesTour, 'details'))).toBe(true)
    for (const id of ['close', 'details', 'version', 'publish', 'fork']) expect(step(contractTemplatesTour, id).optional, id).toBe(true)
    for (const a of ['tpl-create-cancel', 'tpl-details', 'tpl-versions', 'tpl-publish', 'tpl-fork']) expect(templatesTab, a).toContain(`data-tour="${a}"`)
    expect(step(contractTemplatesTour, 'library').body).not.toMatch(/Until recently|is the fix/)
  })

  it('op-assistant 2-3: the API Keys tab is opened by its own press, as settings\' is', () => {
    expect(opens(step(opAssistantTour, 'api-tab'))).toBe(true)
    expect(opens(step(settingsTour, 'api-tab'))).toBe(true)
  })

  it('event-ledger 11-13: each tab step opens its tab, and its text is read over that tab', () => {
    for (const key of ['stuck', 'trace', 'policy']) {
      const tab = step(eventLedgerTour, key)
      const panel = step(eventLedgerTour, `${key}-panel`)
      expect(tab.anchor, key).toBe(`forensics-tab-${key}`)
      expect(opens(tab), key).toBe(true)
      expect(at(eventLedgerTour, `${key}-panel`), key).toBe(at(eventLedgerTour, key) + 1)
      expect(panel.anchor, key).toBe('forensics-panel')
      expect(opens(panel), key).toBe(false)
      expect(panel.body.length, key).toBeGreaterThan(tab.body.length)              // the explanation sits over the open tab
    }
    expect(forensics).toContain('data-tour="forensics-panel"')
  })

  it('op-fx-desk 2-3, event-ledger 9: no history and no frozen count', () => {
    expect(step(fxDeskTour, 'keepers').body).not.toMatch(/Until recently|answered 401/)
    expect(step(fxDeskTour, 'parked').body).not.toMatch(/\b44\b|We found/)
    expect(step(eventLedgerTour, 'tabs').body).not.toMatch(/tens of millions/)
    expect(forensics).not.toMatch(/\d+M events/)
  })

  it('no tour tells its own history in its permanent text', () => {
    const told = TOURS.flatMap((t) => t.steps.filter((s) => /Until recently|used to be|[Ww]e found|is the fix|literally told/.test(`${s.title} ${s.body}`)).map((s) => `${t.id}.${s.id}`))
    expect(told).toEqual([])
  })

  it('no tour calls a unit a cent (80-F1 fixed token economics; agora said it too)', () => {
    const cents = TOURS.flatMap((t) => t.steps.filter((s) => /\bcents?\b/i.test(`${s.title} ${s.body}`)).map((s) => `${t.id}.${s.id}`))
    expect(cents).toEqual([])
  })
})
