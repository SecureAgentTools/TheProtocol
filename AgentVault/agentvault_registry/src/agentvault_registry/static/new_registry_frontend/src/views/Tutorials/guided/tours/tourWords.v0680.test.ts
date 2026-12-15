// V0680 80-TW (79-TR's census, sessionlogs2026/DESIGN_2026-11-29_GUIDED_TOURS.md 1.3): the tours' words name today's console. A step's text is English
// in its tour file (en.json carries only the tour's own chrome); these hold the four texts the census found stale, each against the fact it names.
import { describe, expect, it } from 'vitest'
import { TOURS } from '../tourRegistry'
import en from '@/i18n/locales/en.json'
import forexDesk from '@/views/ForexDesk.vue?raw'
import pocketShell from '@/views/pocket/PocketShell.vue?raw'
import bridge from '@/views/Bridge.vue?raw'
import { STARTER_LAYOUTS } from '@/components/cockpit/paneRegistry'
import { BASIC_CHOICE, barOf } from '@/services/pocket/pocketMenu'

const steps = TOURS.flatMap((t) => t.steps.map((s) => ({ tour: t.id, ...s })))
const words = (s: { title?: string; body?: string }) => `${s.title || ''} ${s.body || ''}`
const step = (tour: string, id: string) => {
  const s = steps.find((x) => x.tour === tour && x.id === id)
  if (!s) throw new Error(`no step ${tour}/${id}`)
  return s
}

describe("the guided tours' words name today's console (V0680 80-TW)", () => {
  it('reads the whole registry (a check over no steps passes)', () => {
    expect(TOURS.length).toBeGreaterThan(30)
    expect(steps.length).toBeGreaterThan(350)
  })

  it('no step names the network retired on 2026-09-07 (its A, B and C frames, their triangle)', () => {
    const retired = /A↔B↔C|\*\*A\*\*, \*\*B\*\*, \*\*C\*\*|\btriangle\b|\bFrame [ABC]\b|\bframes? A, B(,| and) C\b/
    expect(steps.filter((s) => retired.test(words(s))).map((s) => `${s.tour}/${s.id}`)).toEqual([])
  })

  it("the Forex steps name the rate panel as the page titles it, and promise no loop's retained share", () => {
    expect(forexDesk).toContain('<span class="sk-card-title">Live FX</span>')
    expect(step('token-economics', 'rate').body).toContain('**Live FX**')
    expect(words(step('token-economics', 'rate'))).not.toMatch(/98\.5|retained/)
  })

  it('the federation step counts no frames by letter: the page says how many', () => {
    expect(step('federation', 'frames').body).not.toMatch(/\(\*\*A\*\*|\bA, B, C\b/)
  })

  it('the attestations step names the schedule button as the page labels it', () => {
    const label = (en as any).agentAttestationsView.schedules.addBtn as string
    expect(label).toBe('ADD / UPDATE')
    expect(step('attestations', 'create').body).toContain(`**${label}**`)
    expect(step('attestations', 'create').body).not.toContain('Add schedule')
  })

  it('the English tours carry no German example', () => {
    const german = /\b(Technik|und|für|Mitarbeiter|Abteilung)\b/
    expect(steps.filter((s) => german.test(words(s))).map((s) => `${s.tour}/${s.id}`)).toEqual([])
  })
})

describe("part 2: what the full read found, each step against the fact it names (V0680 80-TW)", () => {
  it("pocket: the tab bar the tour names is the menu's own Basic bar, and Approvals is a door under Needs you", () => {
    // V0685 85-PM: the bar is built from the person's choice (Basic: Home, Needs you, Chat, Menu); the tour names Basic's four
    const basic = BASIC_CHOICE
    const bar = barOf(basic, { desk: false }).map((m) => m.label)
    expect(bar).toEqual(['Home', 'Needs you', 'Chat', 'Menu'])
    expect(step('pocket', 'tabbar').body).toContain('**Home**, **Needs you**, **Chat** and **Menu**')
    expect(words(step('pocket', 'outro'))).toContain('the leash under **Needs you**')
    expect(words(step('pocket', 'outro'))).not.toMatch(/More/)
    // the shell draws its bar from the choice, not from a list of six
    expect(pocketShell).toContain('menu.bar')
    expect(pocketShell).not.toContain("path: '/pocket/more'")
  })

  it("cockpit-desk: the starters the tour counts are the registry's own", () => {
    expect(STARTER_LAYOUTS.length).toBe(8)
    const body = step('cockpit-desk', 'layouts').body
    for (const l of STARTER_LAYOUTS) expect(body).toContain(l.name)
    expect(body).not.toMatch(/four starters/i)
  })

  it("the light bridge: the stage's star cap the tour states is the stage's own", () => {
    const cap = Number((/const STAR_CAP = (\d+)/.exec(bridge) || [])[1])
    expect(cap).toBe(1000)
    expect(step('mission-control-lite', 'exact').body).toContain('1,000')
    expect(step('mission-control-lite', 'exact').body).not.toContain('240')
  })

  it("the guild: a row's states are the desk's own words", () => {
    const body = step('guild', 'board').body
    for (const w of ['open', 'agreed', 'delivered', 'settled']) expect(body).toContain(`**${w}**`)
    expect(body).not.toMatch(/handed in|\*\*paid\*\*/)
  })

  it('a tour that sends you to another names it by its title, in every tour', () => {
    const titles = new Set(TOURS.map((t) => t.title))
    const sep = String.raw`(?:,?\s+(?:or|and)\s+|,\s*)`
    const list = new RegExp(String.raw`(?:[Tt]ake|Next:)\s+(?:the\s+)?((?:\*\*[^*]+\*\*${sep}?)+)`, 'g')
    const refs: string[] = []
    for (const s of steps) {
      const body = s.body || ''
      for (const m of body.matchAll(/\*\*([^*]+)\*\* tour/g)) refs.push(`${s.tour}/${s.id}: ${m[1]}`)
      for (const m of body.matchAll(list)) for (const n of m[1].matchAll(/\*\*([^*]+)\*\*/g)) refs.push(`${s.tour}/${s.id}: ${n[1]}`)
    }
    expect(refs.length).toBeGreaterThan(10)
    expect(refs.filter((r) => !titles.has(r.split(': ').slice(1).join(': ')))).toEqual([])
  })

  it("mission control's vitals count no frames the network does not have, and name the sandbox line as the page prints it", () => {
    expect(bridge).toContain("'sandbox probes excluded (off by design)'")
    const body = step('mission-control', 'vitals').body
    expect(body).not.toMatch(/three sovereign frames|five things down/)
    expect(body).toContain('**off by design**')
  })

  it("federation: the filters and tabs the tour names are the page's own labels", () => {
    const fed = (en as any).federationView
    const filters = step('federation', 'filters').body
    for (const k of ['frames', 'direct', 'discovered', 'cloudOps']) expect(filters).toContain(`**${fed.filters[k]}**`)
    const tabs = step('federation', 'tabs').body
    for (const k of ['tiers', 'network', 'operations', 'directory']) expect(tabs).toContain(`**${fed.tabs[k]}**`)
  })

  it("the Senate step names every tab the Senate can show", () => {
    const body = step('governance', 'open-gov').body
    const tabs = (en as any).senateView.tabs
    for (const w of [tabs.governance, tabs.federation, tabs.staking, (en as any).commons.tab]) expect(body).toContain(`**${w}**`)
  })

  it("the compliance step claims no fleet's mode: the page says which one this frame runs", () => {
    const body = step('op-federation', 'compliance').body
    expect(body).not.toMatch(/Today the fleet/)
    expect(body).toContain('**observing**')
    expect(body).toContain('**enforcing**')
  })

  it("discovery: the four tiles the step reads out are the page's four", () => {
    const stats = (en as any).discoveryView.stats
    expect(stats.networkTvl).toBe('Units locked')
    const body = step('discovery', 'stats').body
    expect(body.toLowerCase()).toContain('**units are locked**')
    expect(body).not.toMatch(/total value/)
  })

  it("buttons the tours name read as the page labels them", () => {
    expect(step('first-steps', 'agents').body).toContain('**REQUEST {unit}**')
    expect(step('first-steps', 'agents').body).not.toContain('Request funds')
    const quick = (en as any).backerView.form.quickBack as string
    expect(quick).toBe('Quick back (no account)')
    expect(step('fiat-onramp', 'mode').body).toContain(`**${quick}**`)
  })
})

