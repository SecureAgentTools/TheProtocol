/**
 * 84-PS, B7 (the Pocket discovery, 83-PD): the agent sheet said "1 agents you can act as" and "1 stored credentials". One agent or
 * one credential is said in the singular, in every locale the console ships: the singular is a text of its own per locale
 * (a template that bakes in the plural cannot be right in languages that inflect the noun).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { setLocale } from '@/i18n'

const h = vi.hoisted(() => ({ agents: null as any }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({ credAgents: h.agents, ensureAgentFor: vi.fn(), noAgentReason: ref(''), sealedLocked: ref(false) }),
}))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null }) }))

import AgentSwitchList from './AgentSwitchList.vue'

const LOCALES_DIR = resolve(__dirname, '../../i18n/locales')
const FILES = readdirSync(LOCALES_DIR).filter((f) => f.endsWith('.json')).sort()
const LOCALES = FILES.map((f) => f.replace('.json', ''))
const bundle = (loc: string) => JSON.parse(readFileSync(resolve(LOCALES_DIR, `${loc}.json`), 'utf-8')).pocket.agentSheet as Record<string, string>

const agent = (i: number, viaSession = false) => ({ did: `did:theprotocol:test:${i}`, name: `Agent ${i}`, registry_url: null, viaSession })
const countText = async () => {
  const w = mount(AgentSwitchList, { global: { stubs: { Icon: true } } })
  await flushPromises()
  return w.find('[data-testid="asl-count"]').text()
}

beforeEach(() => { h.agents = ref([agent(1)]) })
afterEach(async () => { await setLocale('en'); await flushPromises() })

describe('one credential or one agent is said in the singular', () => {
  it('English: "1 stored credential", and the plural stays for two (the control)', async () => {
    expect(await countText()).toBe('1 stored credential')
    h.agents = ref([agent(1), agent(2)])
    expect(await countText()).toBe('2 stored credentials')
  })

  it('English: "1 agent you can act as, 1 through your session", and the plural stays for three', async () => {
    h.agents = ref([agent(1, true)])
    const one = await countText()
    expect(one).toBe('1 agent you can act as, 1 through your session')
    expect(one).not.toMatch(/\bagents\b/)
    h.agents = ref([agent(1, true), agent(2), agent(3)])
    expect(await countText()).toBe('3 agents you can act as, 1 through your session')
  })

  it.each(LOCALES.filter((l) => l !== 'en'))('%s: one credential reads that locale\'s own singular text', async (loc) => {
    await setLocale(loc as any); await flushPromises()
    const text = await countText()
    expect(text).toBe(bundle(loc).storedOne)
    expect(text).not.toMatch(/credential/i)   // never the English singular in another language
  })

  it('de: the singular names the agent ("Zugangsdaten" has no singular, "1 gespeicherte Zugangsdaten" read wrong)', () => {
    const de = bundle('de').storedOne as string
    expect(de).toBe('Zugangsdaten für 1 Agenten gespeichert')
    expect(de).not.toMatch(/1 gespeicherte/)
  })

  it('every locale that carries a plural carries its singular beside it', () => {
    expect(LOCALES).toEqual(['de', 'en', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh'])
    for (const loc of LOCALES) {
      const b = bundle(loc)
      if ('stored' in b) expect(b.storedOne, `${loc}: storedOne`).toBeTruthy()
      if ('actable' in b) expect(b.actableOne, `${loc}: actableOne`).toBeTruthy()
    }
  })
})
