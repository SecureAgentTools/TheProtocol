import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { TOURS, getTour } from './tourRegistry'

/**
 * V0680 80-TA: the auditor's tour (Settings, Audit access). What it promises:
 * - it is offered only where the registry serves audit grants, off while the config is unknown (as Settings reads it);
 * - every panel anchor it names exists in the panel, so a step dangles only where the data is absent, never by a typo;
 * - it presses nothing but the tab: a read is the auditor's act, and every read is written to the owner's log;
 * - the steps that need a live grant held are optional, so an account without one walks the explanations only.
 */
const read = (rel: string) => readFileSync(path.resolve(__dirname, rel), 'utf-8')
const tour = getTour('auditor')!
const anchorsOf = (a?: string) => (a ? a.split(',').map((x) => x.trim()).filter(Boolean) : [])

describe('the auditor tour', () => {
  it('is registered once, and offered only where audit grants are served (off while the config is unknown)', () => {
    expect(TOURS.filter((t) => t.id === 'auditor').length).toBe(1)
    expect(tour.requiresRegistryFlag).toBe('audit_grants_enabled')
    expect(tour.requireAdmin).toBeFalsy()
    expect(read('../TutorialHub.vue')).toMatch(/\n\s*audit_grants_enabled: false,/)
  })

  it('names only anchors the panel and the tab strip carry', () => {
    const panel = read('../../../components/settings/AuditAccessPanel.vue')
    const settings = read('../../Settings.vue')
    const named = tour.steps.flatMap((s) => anchorsOf(s.anchor))
    const aud = named.filter((a) => a.startsWith('aud-'))
    expect(aud.length).toBeGreaterThanOrEqual(6)
    for (const a of aud) expect(panel, a).toContain(`data-tour="${a}"`)
    expect(named.filter((a) => !a.startsWith('aud-'))).toEqual(['set-tab-audit'])
    expect(settings).toContain("key: 'audit', label: t('settingsView.tabs.audit', 'Audit access')")
    expect(settings).toContain(`:data-tour="'set-tab-' + tab.key"`)
  })

  it('presses nothing but the tab', () => {
    const pressing = tour.steps.filter((s) => s.cta)
    expect(pressing.map((s) => [s.id, s.anchor, s.cta!.do])).toEqual([['open', 'set-tab-audit', 'click-anchor']])
    expect(tour.steps.some((s) => s.live)).toBe(false)
  })

  it('keeps the steps that need a live grant held optional', () => {
    const optional = tour.steps.filter((s) => s.optional).map((s) => s.id)
    expect(optional).toEqual(['reads', 'openings', 'return'])
    const held = tour.steps.find((s) => s.id === 'held')!
    expect(anchorsOf(held.anchor)).toEqual(['aud-held-grant', 'aud-held'])   // falls back to the heading when nothing is held
  })

  it('says what the page and chapter 45 say', () => {
    const words = tour.steps.map((s) => `${s.title} ${s.body}`).join(' ')
    expect(words).toContain('30 days')
    expect(words).toContain('before it is answered')
    expect(words).toContain('X25519')
    expect(words).toContain('python -m theprotocol.registry.audit_evidence bundle.json <pubkey>')
    expect(words).not.toMatch(/—/)
  })
})
