/**
 * V0686 86-PC (order gwo_7f195e6d8234b004e075f83e): the compliance page's section on physical AI, robots and connected machinery.
 * What this pins, so the page cannot say more or less than the code does:
 *  - the section is on the page once, between "Regulatory Posture" and "For an Outside Auditor", with the rule, the protocol's part, what a
 *    reviewer checks and a status for each row, and ONE out-of-scope box;
 *  - every LIVE part names the registry switches behind it, each typed in config/switches.json and off by default, and the modes the text
 *    claims are the modes the manifest holds; every PLANNED part names code that does not exist yet (the day it does, the test says to move it);
 *  - the EU AI Act card carries one cross-reference line; no wire format is named; the docs chapter carries the same rows and the same box.
 * The games check is its own file (ComplianceDocs.noGames.test.ts); the legal sentences are in legalPhysicalSafety.v0686.test.ts.
 */
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { ref } from 'vue'
import fs from 'node:fs'
import path from 'node:path'

vi.mock('@/composables/useI18n', () => ({
  useI18n: () => ({ t: (k: string, fb?: unknown) => (typeof fb === 'string' ? fb : k) }),
}))
vi.mock('@/composables/docs/useDocSwitches', () => ({ useDocSwitches: () => ({ known: ref({}), loaded: ref(true) }) }))
vi.mock('@/services/legal/config', () => ({ useLegalConfig: () => ({ config: ref(null) }) }))

import ComplianceDocs from './ComplianceDocs.vue'
import { PHYSICAL_AI_ROWS, PHYSICAL_OUT_OF_SCOPE, AI_ACT_PHYSICAL_LINE } from './compliance/physicalAiRows'

const PKG = path.resolve(__dirname, '../../../..') // .../agentvault_registry (the package: routers, services, static)
const ROOT = path.resolve(__dirname, '../../../../../..') // the registry project: config, tests
const SRC = fs.readFileSync(path.resolve(__dirname, 'ComplianceDocs.vue'), 'utf8')
const CHAPTER = fs.readFileSync(path.resolve(__dirname, '../assets/docs/oracle/19_compliance.md'), 'utf8')
const MANIFEST = JSON.parse(fs.readFileSync(path.join(ROOT, 'config/switches.json'), 'utf8')) as {
  switches: Array<{ name: string; type?: string; values?: string[]; default?: unknown; other?: string }>
  config: string[]
}
const entry = (name: string) => MANIFEST.switches.find((s) => s.name === name)

function pyFiles(dir: string, out: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) {
      if (e.name === 'node_modules' || e.name === '__pycache__' || e.name === 'static') continue
      pyFiles(p, out)
    } else if (e.name.endsWith('.py')) out.push(p)
  }
  return out
}

describe('the compliance page: physical AI, robots and connected machinery', () => {
  it('the section sits once, between the regulatory posture and the outside auditor, with its rows and one out-of-scope box', () => {
    expect((SRC.match(/id="physical-ai"/g) || []).length).toBe(1)
    const posture = SRC.indexOf('<h2 class="cp-h2">Regulatory Posture</h2>')
    const here = SRC.indexOf('id="physical-ai"')
    const auditor = SRC.indexOf('id="auditor"')
    expect(posture, 'the regulatory posture section').toBeGreaterThan(-1)
    expect(here).toBeGreaterThan(posture)
    expect(auditor).toBeGreaterThan(here)
    expect(PHYSICAL_AI_ROWS.length).toBeGreaterThanOrEqual(3)
    expect(new Set(PHYSICAL_AI_ROWS.map((r) => r.id)).size, 'row ids are unique').toBe(PHYSICAL_AI_ROWS.length)
    expect((SRC.match(/cp-physical-out-of-scope/g) || []).length, 'one out-of-scope box').toBe(1)
  })

  it('it renders every row (the rule, the protocol, a reviewer, each part with its status) and the one box', async () => {
    const w = mount(ComplianceDocs, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' }, ProtocolMark: true } } })
    await flushPromises()
    const sec = w.find('[data-testid="cp-physical-ai"]')
    expect(sec.exists()).toBe(true)
    expect(sec.find('h2').text()).toBe('Physical AI, Robots and Connected Machinery')
    const text = sec.text().replace(/\s+/g, ' ')
    for (const row of PHYSICAL_AI_ROWS) {
      const el = sec.find(`[data-testid="cp-phys-${row.id}"]`)
      expect(el.exists(), row.id).toBe(true)
      const t = el.text().replace(/\s+/g, ' ')
      for (const part of [row.rule, row.mechanism, row.check]) expect(t, row.id).toContain(part)
      const shown = el.findAll('[data-testid="cp-phys-part"]')
      expect(shown.length, `${row.id}: one line per part`).toBe(row.parts.length)
      shown.forEach((li, i) => {
        expect(li.attributes('data-state')).toBe(row.parts[i].state)
        expect(li.text()).toContain(row.parts[i].state === 'live' ? 'Live' : 'Planned')
        expect(li.text()).toContain(row.parts[i].text)
      })
    }
    const box = sec.findAll('[data-testid="cp-physical-out-of-scope"]')
    expect(box.length).toBe(1)
    expect(box[0].text().replace(/\s+/g, ' ')).toContain(PHYSICAL_OUT_OF_SCOPE.text)
    expect(text).toContain(PHYSICAL_OUT_OF_SCOPE.title)
  })

  it('the out-of-scope box says what stays with the maker and the integrator, and that the protocol is not a safety function', () => {
    const t = PHYSICAL_OUT_OF_SCOPE.text.toLowerCase()
    for (const w of ['not a safety function', 'hardware emergency stop', 'safety controller', 'ce marking', 'conformity assessment', 'manufacturer and integrator', 'control loops']) expect(t, w).toContain(w)
    expect(t).not.toMatch(/\bcompl(y|ies|iant)\b with iso|certif(ied|ies) (to|for) (ce|iso)|guarantee/)
  })

  it('the EU AI Act card carries one cross-reference line, on the card and nowhere else', async () => {
    expect(SRC.split('AI_ACT_PHYSICAL_LINE').length - 1, 'imported once, used once').toBe(2)
    for (const w of ['2026/1744', '2023/1230', 'Section B of Annex I', 'Annex III', '2 August 2028', '27 July 2026']) expect(AI_ACT_PHYSICAL_LINE, w).toContain(w)
    const w = mount(ComplianceDocs, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' }, ProtocolMark: true } } })
    await flushPromises()
    const cards = w.findAll('.cp-doc').filter((d) => d.find('.cp-doc-title').text() === 'EU AI Act')
    expect(cards.length).toBe(1)
    expect(cards[0].text()).toContain(AI_ACT_PHYSICAL_LINE)
    expect(w.text().split(AI_ACT_PHYSICAL_LINE).length - 1, 'the line shows once on the page').toBe(1)
  })

  it('no wire format is named on the page or in its rows', async () => {
    const WIRE = /VDA\s?5050|ROS\s?2|OPC\s?UA|\bMQTT\b|\bZenoh\b|\bDDS\b/i
    const w = mount(ComplianceDocs, { global: { stubs: { RouterLink: { template: '<a><slot /></a>' }, ProtocolMark: true } } })
    await flushPromises()
    expect(w.text()).not.toMatch(WIRE)
    expect(JSON.stringify(PHYSICAL_AI_ROWS) + PHYSICAL_OUT_OF_SCOPE.text + AI_ACT_PHYSICAL_LINE).not.toMatch(WIRE)
    expect('the proxy speaks VDA 5050 over MQTT to a ROS 2 or OPC UA fleet', 'its control: the pattern sees each wire format').toMatch(WIRE)
    for (const f of ['VDA 5050', 'ROS 2', 'OPC UA', 'MQTT', 'Zenoh']) expect(f).toMatch(WIRE)
  })
})

describe('each status line matches the code behind it', () => {
  const live = PHYSICAL_AI_ROWS.flatMap((r) => r.parts.filter((p) => p.state === 'live').map((p) => ({ row: r.id, part: p })))
  const planned = PHYSICAL_AI_ROWS.flatMap((r) => r.parts.filter((p) => p.state === 'planned').map((p) => ({ row: r.id, part: p })))
  const SWITCH_NAME = /\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/g

  it('the page has live parts and planned parts (its control: it reads both kinds)', () => {
    expect(live.length).toBeGreaterThanOrEqual(5)
    expect(planned.length).toBeGreaterThanOrEqual(3)
  })

  it('every live part names the switches behind it, and the text names no other switch', () => {
    for (const { row, part } of live) {
      expect(part.switches?.length, `${row}: a live part names its switch`).toBeGreaterThan(0)
      const named = (part.text.match(SWITCH_NAME) || []).filter((n) => n !== 'PHYSICAL_MACHINE_FRESH_SECONDS')
      expect([...new Set(named)].sort(), `${row}: ${part.text.slice(0, 40)}`).toEqual([...new Set(part.switches)].sort())
    }
    for (const { part } of planned) expect(part.switches, 'a planned part names no switch').toBeUndefined()
  })

  it('every switch a live part names is typed in the manifest and OFF by default, as the text says ("off unless set")', () => {
    for (const { row, part } of live) {
      for (const name of part.switches!) {
        const e = entry(name)
        expect(e, `${row}: ${name} is a typed manifest switch`).toBeTruthy()
        expect(e!.type, name).toBe('mode')
        expect(e!.default, `${name}: the page says it is off unless set`).toBe('off')
      }
    }
    for (const { part } of live) expect(part.text, 'a live part says when it applies').toMatch(/off unless (set|an operator sets it)|live where/i)
  })

  it('the modes the text claims are the modes the manifest holds', () => {
    const modes = (n: string) => entry(n)!.values
    expect(modes('MACHINE_PROXY_MODE')).toEqual(['off', 'on'])
    expect(modes('OWNER_SUSPEND_MODE')).toEqual(['off', 'on'])
    expect(modes('PHYSICAL_PRESENCE_MODE')).toEqual(['off', 'optional', 'enforce'])
    expect(modes('PHYSICAL_PROFILES_MODE')).toEqual(['off', 'shadow', 'on'])
    // the weights check: shadow records and never refuses; enforce is not offered (it reads as shadow)
    expect(modes('PHYSICAL_WEIGHTS_MODE')).toEqual(['off', 'shadow'])
    expect(entry('PHYSICAL_WEIGHTS_MODE')!.other).toBe('shadow')
    const weights = live.find((l) => l.part.switches?.includes('PHYSICAL_WEIGHTS_MODE'))!.part.text
    expect(weights).toMatch(/shadow records a finding and the release goes on/)
    expect(weights).toMatch(/Enforce is not offered/)
    const presence = live.find((l) => l.part.switches?.includes('PHYSICAL_PRESENCE_MODE'))!.part.text
    expect(presence).toMatch(/optional records the method/)
    expect(presence).toMatch(/enforce requires one/)
    const fault = live.find((l) => l.part.switches?.includes('PHYSICAL_PROFILES_MODE'))!.part.text
    expect(fault).toMatch(/shadow or on/)
  })

  it('the reading\'s freshness is a registry setting that reads 600 seconds unless set, and a fatal error reads not available', () => {
    expect(MANIFEST.config, 'PHYSICAL_MACHINE_FRESH_SECONDS is a declared setting').toContain('PHYSICAL_MACHINE_FRESH_SECONDS')
    const card = fs.readFileSync(path.join(PKG, 'services/physical_agent_card.py'), 'utf8')
    expect(card).toMatch(/PHYSICAL_MACHINE_FRESH_SECONDS", "600"/)
    expect(card).toMatch(/if machine\.get\("fault"\) is True:/)
    const fault = live.find((l) => l.part.switches?.includes('PHYSICAL_PROFILES_MODE'))!.part.text
    expect(fault).toContain('PHYSICAL_MACHINE_FRESH_SECONDS (600 seconds by default)')
    expect(fault).toMatch(/fatal error/)
  })

  it('every planned part names code that does not exist: when it does, this says to move the part to live', () => {
    const files = pyFiles(PKG)
    expect(files.length, 'its control: the scan reads the registry source').toBeGreaterThan(200)
    const stack = path.resolve(ROOT, '../../theprotocol-sdk/src/theprotocol/proxy') // present in the stack checkout, not in the AgentVault repo's CI
    if (fs.existsSync(stack)) files.push(...pyFiles(stack))
    const bodies = files.map((f) => ({ f, s: fs.readFileSync(f, 'utf8') }))
    for (const { row, part } of planned) {
      expect(part.absent, `${row}: a planned part names the code that would show it built`).toBeTruthy()
      const re = new RegExp(part.absent!, 'i')
      // its control: the pattern is a pattern (it matches a known positive and not a known negative)
      expect(re.test('pkcs11 tpm2 tpm_devid tss2 weights_attestation attested_weights SBOM cyclonedx weights_attest'), `${row}: the pattern sees what it looks for`).toBe(true)
      expect(re.test('nothing of the kind'), `${row}: and not what it does not`).toBe(false)
      const hits = bodies.filter((b) => re.test(b.s)).map((b) => path.relative(PKG, b.f))
      expect(hits, `${row}: "${part.text.slice(0, 50)}" is built in ${hits.join(', ')}: move it to live with its switch`).toEqual([])
    }
  })
})

describe('the docs chapter behind the page', () => {
  const section = (): string => {
    const m = CHAPTER.match(/## Physical AI, Robots and Connected Machinery\n([\s\S]*?)\n## /)
    expect(m, 'the chapter has the section').toBeTruthy()
    return m![1]
  }

  it('it carries every row, every part with its status, the cross-reference line and the one box, in the page\'s words', () => {
    const s = section()
    for (const row of PHYSICAL_AI_ROWS) {
      for (const part of [row.rule, row.mechanism, row.check]) expect(s, row.id).toContain(part)
      for (const p of row.parts) expect(s, `${row.id}: ${p.state}`).toContain(`- **${p.state === 'live' ? 'Live' : 'Planned'}.** ${p.text}`)
    }
    expect(s).toContain(AI_ACT_PHYSICAL_LINE.replace(/^For AI inside machinery and robots, /, '').replace('The Physical AI section below maps', 'The rows below map'))
    expect(s).toContain(`::: warn\n**${PHYSICAL_OUT_OF_SCOPE.title}.** ${PHYSICAL_OUT_OF_SCOPE.text}\n:::`)
    expect((s.match(/::: warn/g) || []).length, 'one box').toBe(1)
  })

  it('it sits before the auditor workflow, once, and its opening line names machines', () => {
    expect((CHAPTER.match(/^## Physical AI, Robots and Connected Machinery$/gm) || []).length).toBe(1)
    expect(CHAPTER.indexOf('## Physical AI, Robots and Connected Machinery')).toBeLessThan(CHAPTER.indexOf('## Auditor Workflow'))
    expect(CHAPTER.split('\n')[2]).toMatch(/machines and robots that take work from it/)
  })

  it('it names no wire format either, and points to the proxy chapter', () => {
    expect(section()).not.toMatch(/VDA\s?5050|ROS\s?2|OPC\s?UA|\bMQTT\b|\bZenoh\b|\bDDS\b/i)
    expect(section()).toContain('[chapter 37](/docs/37)')
  })
})
