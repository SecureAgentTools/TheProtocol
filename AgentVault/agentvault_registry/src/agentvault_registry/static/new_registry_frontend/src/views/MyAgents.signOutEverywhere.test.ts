import { describe, it, expect, beforeEach } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { setActivePinia, createPinia } from 'pinia'
import { useSessionHub } from '@/stores/sessions'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

/**
 * V0689 89-SO: sign an agent out everywhere from the fleet card. The view is too large to mount here
 * (MyAgents.fleetUnread.test.ts), so this reads its script and template, the way MyAgents.addKeysSaved.test.ts does; the
 * cached tokens the console holds are asked of the real session hub.
 */
const src = readFileSync(path.resolve(__dirname, 'MyAgents.vue'), 'utf-8')
const bundles = { en, de, es, fr, ja, ko, pt, ru, zh } as Record<string, any>

describe('the sign-out-everywhere button on the agent card', () => {
  it('sits beside reset keys and opens a confirm, never the act itself', () => {
    expect(src).toMatch(/@click="confirmResetCredentials\(agent\)"[\s\S]{0,200}?<\/button>\s*\n\s*<button[^>]*@click="agentToSignOut = agent"/)
    expect(src).toMatch(/<ConfirmActionModal[\s\S]*?:show="!!agentToSignOut"[\s\S]*?@confirm="executeSignOutEverywhere"[\s\S]*?@close="agentToSignOut = null"/)
  })

  it('asks the one route, drops the cached tokens and signs in again as the agent it was acting as', () => {
    const body = src.match(/async function executeSignOutEverywhere\(\) \{([\s\S]*?)\n\}/)?.[1] ?? ''
    expect(body).toContain('`/onboard/agents/${encodeURIComponent(agent.did)}/sign-out-everywhere`')
    expect(body).toContain('forgetAgentToken(agent.did)')
    expect(body).toContain('authenticateAsAgent(authStore.activeAgent)')
    expect(body).toMatch(/!\(await authStore\.authenticateAsAgent\(authStore\.activeAgent\)\.catch\(\(\) => false\)\)\) authStore\.clearActiveAgent\(\)/)
    expect(body).not.toMatch(/password/i)
  })

  it('escapes the agent name it puts into the confirm window', () => {
    expect(src).toMatch(/signOutModal\.body'[\s\S]*?\{ target: escapeHtml\(/)
  })

  it('has its words in all nine bundles, with the same placeholders', () => {
    for (const [lang, b] of Object.entries(bundles)) {
      const m = b.myAgentsView
      for (const value of [m.card.signOut, m.card.signOutHint, m.signOutModal.title, m.signOutModal.body, m.signOutModal.confirm,
        m.signOutModal.busy, m.toasts.signedOut, m.toasts.signedOutBody, m.errors.signOutFailed]) {
        expect(typeof value === 'string' && value.length > 0, lang).toBe(true)
        expect(value, lang).not.toContain('\u2014')
      }
      expect(m.signOutModal.body, lang).toContain('{target}')
      expect(m.toasts.signedOutBody, lang).toContain('{name}')
      if (lang !== 'en') expect(m.signOutModal.body, lang).not.toBe((en as any).myAgentsView.signOutModal.body)
    }
  })
})

describe('the session hub drops one agent\'s cached tokens', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('removes that agent on every registry and leaves the others', () => {
    const hub = useSessionHub() as any
    hub.sessions.home = { agentTokens: { a: 't1', b: 't2' }, agentVia: { a: 'owner', b: 'owner' } }
    hub.sessions.other = { agentTokens: { a: 't3' }, agentVia: { a: 'secret' } }
    hub.forgetAgentToken('a')
    expect(hub.sessions.home.agentTokens).toEqual({ b: 't2' })
    expect(hub.sessions.home.agentVia).toEqual({ b: 'owner' })
    expect(hub.sessions.other.agentTokens).toEqual({})
  })
})
