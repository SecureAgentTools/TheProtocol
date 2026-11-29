import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0667 D8 (order gwo_589b1792026bd84e1da4e798): the compliance page has one section about who may change the platform's code and an
 * organization's own release lines, and its roadmap names what is NOT built (the compliance packs and the per-release report) as not done.
 * Plain: nothing is promised that the release does not have.
 */
const SRC = fs.readFileSync(path.resolve(__dirname, 'ComplianceDocs.vue'), 'utf8')

function section(): string {
  const m = SRC.match(/<section class="cp-sec" id="code-changes">[\s\S]*?<\/section>/)
  expect(m, 'the page has no <section class="cp-sec" id="code-changes">').toBeTruthy()
  return m![0]
}

describe('the compliance page: who may change the code, and release lines', () => {
  it('the section sits after "What\'s Implemented" and before the lifecycle, once', () => {
    expect((SRC.match(/id="code-changes"/g) || []).length).toBe(1)
    const impl = SRC.indexOf("What's Implemented")
    const here = SRC.indexOf('id="code-changes"')
    const life = SRC.indexOf('AI Component Lifecycle')
    expect(here).toBeGreaterThan(impl)
    expect(life).toBeGreaterThan(here)
  })

  it('it says what every change goes through, in the order it happens', () => {
    const s = section().replace(/\s+/g, ' ').toLowerCase()
    const order = ['signed checker', 'independent review', 'ballot', 'veto window', 'record']
    let at = -1
    for (const w of order) {
      const i = s.indexOf(w, at + 1)
      expect(i, w).toBeGreaterThan(at)
      at = i
    }
    for (const w of ['release line', 'open paths', 'policy backstop', 'maintainer']) expect(s, w).toContain(w)
  })

  it('it links to chapter 40 and to the code changes chapter', () => {
    const s = section()
    expect(s).toContain('/docs/40')
    expect(s).toContain('/docs/06')
  })

  it('it never speaks of a payout, and names no unbuilt feature as present', () => {
    const s = section().toLowerCase()
    expect(s).not.toMatch(/payout|stake|token|apy/)
    for (const w of ['compliance pack', 'lean', 'scoped channel']) expect(s, w).not.toContain(w)
  })

  // V0676 76-CR (order gwo_4eb2e86450961c2b60e75c05): the roadmap tells what is built today and what is switched on, in journal 56's own words. The packs
  // act at the rails since V0673; audit grants and regulator certificates are built since V0674, the narrow regulator permission since V0675; each is switched
  // off on the production frames for now. A public authority on the network and Rosa Regulator on production are not done. The old items (packs as
  // declarations that no rail reads, their enforcement "planned, not built") said the opposite of the release.
  const items = (): Array<{ done: boolean; text: string }> => {
    const block = SRC.match(/const roadmap: Array<\{ text: string; done: boolean \}> = \[([\s\S]*?)\n\]/)
    expect(block, 'the page has no roadmap array').toBeTruthy()
    return [...block![1].matchAll(/\{ done: (true|false), text: '((?:[^'\\]|\\.)*)' \}/g)].map((m) => ({ done: m[1] === 'true', text: m[2].replace(/\\'/g, "'") }))
  }
  const one = (re: RegExp) => {
    const hit = items().filter((i) => re.test(i.text))
    expect(hit.length, `one roadmap item matching ${re}`).toBe(1)
    return hit[0]
  }

  it('the roadmap reads its own items (its control: it finds the eleven it holds)', () => {
    expect(items().length).toBeGreaterThanOrEqual(11)
  })

  it('built and present: packs at the rails since V0673, audit grants and regulator certificates since V0674, the narrow permission since V0675', () => {
    const packs = one(/compliance packs/i)
    expect(packs.done).toBe(true)
    for (const w of ['V0673', 'enforce', 'shadow', 'rails']) expect(packs.text, w).toContain(w)
    const grants = one(/^audit grants/i)
    expect(grants.done).toBe(true)
    expect(grants.text).toContain('V0674')
    const certs = one(/^regulator certificates/i)
    expect(certs.done).toBe(true)
    for (const w of ['V0674', 'V0675', 'public page']) expect(certs.text, w).toContain(w)
    // V0679 79-CP: each says what production runs today, in words that do not rot ("for now" is gone)
    expect(packs.text).toMatch(/switched off on every production registry/)
    expect(grants.text).toMatch(/Rosa Regulator/)
    expect(grants.text).toMatch(/off on EU, ASIA and their four operators/)
    expect(certs.text).toMatch(/Rosa Regulator holds the regulator role/)
    expect(certs.text).toMatch(/EU and ASIA receive them in shadow/)
    expect(certs.text).toMatch(/marked demonstration/)
    expect(certs.text).toMatch(/operators do not receive them/)
  })

  it('not done, and shown as not done: a public authority on the network', () => {
    expect(one(/public authority on the network/i).done).toBe(false)
  })

  // V0679 79-CP (the Commander, 2026-11-28 21:16Z: "it still says rosa isnt on prod. it is now."): Rosa on production is done, with what she is
  it('done: Rosa Regulator on production, a demonstration whose first certificate covers nothing', () => {
    const rosa = one(/^Rosa Regulator/)
    expect(rosa.done).toBe(true)
    for (const w of ['production', 'demonstration', 'EU and ASIA', 'Switzerland', 'two-person', 'ASIA', 'covers no regulated act']) expect(rosa.text, w).toContain(w)
    expect(rosa.text).not.toMatch(/\bnext\b/)
  })

  it('no item promises by a date that rots: no "for now", no "next"', () => {
    for (const i of items()) expect(i.text, i.text.slice(0, 50)).not.toMatch(/for now|: next$/i)
  })

  it('no item still says the packs are unbuilt or unread', () => {
    for (const i of items()) {
      expect(i.text, i.text.slice(0, 50)).not.toMatch(/no rail reads|planned, not built|as declarations/i)
    }
  })

  it('the roadmap never speaks of a payout or a unit of value', () => {
    for (const i of items()) expect(i.text.toLowerCase(), i.text.slice(0, 50)).not.toMatch(/payout|stake|token|apy|\bavt\b/)
  })

  it('the section names the signed per-release report an auditor checks offline', () => {
    const s = section().replace(/\s+/g, ' ').toLowerCase()
    expect(s).toContain('signed per-release report')
    expect(s).toContain('offline')
  })

  // V0679 79-CP: what an outside auditor can use, each linked to its docs (the console's own doc routes; the supply standard on the docs site)
  it('names what an outside auditor can use, each linked to its docs, and points to the auditor guide', () => {
    const m = SRC.match(/<section class="cp-sec" id="auditor">[\s\S]*?<\/section>/)
    expect(m, 'the page has no <section class="cp-sec" id="auditor">').toBeTruthy()
    const s = m![0]
    const text = s.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').toLowerCase()
    for (const w of ['audit grant', 'supply auditor', 'certificate', "regulator's public page", 'offline']) expect(text, w).toContain(w)
    for (const href of ['/docs/42', '/docs/43', '/docs/44', '/docs/45', 'https://docs.theprotocol.cloud/reference/supply-audit-standard', 'https://auditor.theprotocol.cloud']) {
      expect(s, href).toContain(href)
    }
    expect(SRC.indexOf('id="auditor"')).toBeLessThan(SRC.indexOf("What's Next"))
    expect(text).not.toMatch(/payout|stake|token|apy/)
  })
})
