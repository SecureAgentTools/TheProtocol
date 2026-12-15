// V0685 85-LA1 (design 5.2; C1-C10, C13, C14, C20, C26, C51): the landing page states no number it types. Every stat slot is bound to a source:
// the stack-health answer (frames included), the store's stats and emission policy, the supply audit, the registry's own card (fees), and the
// counts the generator reads from the shipped documentation (src/data/landingAtlas.generated.json `docs`). Read from the page's own source,
// because the page is too large to mount and a landing page is not driven by a browser (the counters themselves are tested in
// services/landing/liveCounts.v0685la1.test.ts). RED on the previous tip: a typed 700+, 17, 26, ~300, 1200+, 40+, 0.5% and 5.0% in the slots.
import { describe, expect, it } from 'vitest'
import source from './LandingPage.vue?raw'
import atlas from '@/data/landingAtlas.generated.json'
import { BLUEPRINTS } from '@/data/blueprints'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'
import es from '@/i18n/locales/es.json'
import fr from '@/i18n/locales/fr.json'
import ja from '@/i18n/locales/ja.json'
import ko from '@/i18n/locales/ko.json'
import pt from '@/i18n/locales/pt.json'
import ru from '@/i18n/locales/ru.json'
import zh from '@/i18n/locales/zh.json'

const BUNDLES: Record<string, any> = { en, de, es, fr, ja, ko, pt, ru, zh }

const template = source.slice(source.indexOf('<template>'), source.lastIndexOf('</template>'))
const script = source.slice(source.indexOf('<script setup'), source.indexOf('</script>'))
const block = (from: string, to: string) => {
  const a = script.indexOf(from)
  expect(a, `${from} is in the page`).toBeGreaterThan(-1)
  const b = script.indexOf(to, a)
  expect(b, `${to} follows it`).toBeGreaterThan(a)
  return script.slice(a, b)
}
/** the value expression of each `{ val|value: <expr>, label: ... }` row of an array literal */
const slotExprs = (code: string) => [...code.matchAll(/\{\s*(?:val|value):\s*(.+?),\s*label:/g)].map((m) => m[1]!.trim())

describe('the hero\'s four stats and the stack grid hold sources, not numbers', () => {
  const hero = block('const heroStats = computed', 'const lpFleetCount')
  const stack = block('const stack = computed', 'const mcpN = computed')

  it('the hero stats are the four live slots, in order', () => {
    expect(slotExprs(hero)).toEqual(['nums.value.servicesLive', 'nums.value.eventsOnLedger', 'nums.value.agents', 'nums.value.registries'])
  })
  it('the stack grid is the documented routes, the event types, the registries live and the drift: four rows', () => {
    expect(slotExprs(stack)).toEqual(['formatCount(atlas.docs.apiRoutes, loc.value)', 'nums.value.eventTypes', 'nums.value.registries', 'nums.value.supplyDrift'])
  })
  it('no slot carries a literal digit or a quoted string', () => {
    for (const e of [...slotExprs(hero), ...slotExprs(stack)]) {
      expect(e, e).not.toMatch(/\d/)
      expect(e, e).not.toMatch(/['"`]/)
    }
    // the control: the old typed slots are what this pattern flags
    for (const typed of ["'~300'", "'40+'", "Number(1200).toLocaleString(appLocale()) + '+'", "'Δ 0.0'", "String(operatorServices.value.length)"]) expect(typed).toMatch(/\d|['"`]|operatorServices/)
  })
  it('the host-scoped and unmeasured numbers are gone from the grid', () => {
    for (const label of ['dockerContainers', 'postgresDbs', 'coreServices', 'kafkaTopics', 'alertRules', 'securityLayers']) expect(stack, label).not.toContain(label)
  })
})

describe('the hero lead and the status line are counted from the stack-health answer, frames included', () => {
  it('the lead\'s count is the digits slot; the English count words and the typed census are gone', () => {
    expect(template).toContain('{ count: lpFleetCount }')
    expect(script).toMatch(/const lpFleetCount = computed\(\(\) => nums\.value\.registries\)/)
    for (const gone of ['LP_COUNT_WORDS', 'LP_FLEET_LAST_CENSUS', 'lpFleetWord', 'LP_RENAMED_OPS']) expect(source, gone).not.toContain(gone)
  })
  it('the answer is kept whole, so the frames are counted (the operators alone were)', () => {
    expect(script).toMatch(/stackAnswer\.value = data\b/)
    expect(script).not.toMatch(/operatorServices|allServices|healthyCount/)
    expect(script).toContain("import { landingNumbers, servicesUp, formatCount, formatPercent, feeRates, NOT_READ } from '@/services/landing/liveCounts'")
  })
  it('the "components responding" line counts the same probes as the hero', () => {
    expect(script).toMatch(/const lpUp = computed\(\(\) => servicesUp\(stackAnswer\.value\)\)/)
    expect(script).toMatch(/up: formatCount\(lpUp\.value\?\.up, appLocale\(\)\), total: formatCount\(lpUp\.value\?\.total, appLocale\(\)\)/)
  })
  it('the dev fallback probes become the same shape, so one reading feeds every count', () => {
    expect(script).toMatch(/stackAnswer\.value = \{ services: services\.value\.map/)
  })
  it('the core service seeds are not named for the retired frame', () => {
    expect(script).not.toMatch(/'Registry A'|'TEG Layer A'|'OPA Engine'/)
  })
})

describe('the events counter and the drift are read from this registry', () => {
  it('the page fetches the emission policy and the supply audit from its own origin, and the stats it already fetched', () => {
    expect(script).toContain("readJson('/api/v1/agents/locations/emission-policies')")
    expect(script).toContain("readJson('/api/v1/public/supply-invariant')")
    expect(script).toMatch(/fetch\(`\$\{window\.location\.origin\}\$\{path\}`/)
  })
  it('the stats count only once the store answered: the events slot reads the dash before, never 0', () => {
    expect(script).toMatch(/ledgerRead\.value \? ledgerStats\.value : null/)
    expect(script).toMatch(/ledgerStats\.value = await res\.json\(\); ledgerRead\.value = true/)
  })
  it('both are asked once on mount, before the first poll', () => {
    const mounted = script.slice(script.indexOf('  fetchStats()\n'), script.indexOf('setTimeout(() => { globeLoaded.value = true }'))
    expect(mounted).toContain('void fetchPolicies()')
    expect(mounted).toContain('void fetchSupply()')
  })
  it('the supply audit and the policy are asked again on the poll (the policy only until it has answered)', () => {
    expect(script).toMatch(/void fetchSupply\(\); if \(!policiesAnswer\.value\) void fetchPolicies\(\)/)
  })
  it('the events rule lives in ledgerEvents.ts, not in the page: no list of event names in the page', () => {
    const code = script.split('\n').filter((l) => !/^\s*(\*|\/\/|\/\*)/.test(l)).join('\n')
    expect(code).not.toMatch(/AgentHeartbeat|skip_in_projection/)
    // the store's total is never a slot: only the per-type counts are summed, and only in ledgerEvents.ts
    expect(code).not.toMatch(/\.total_events|Number\([^)]*total_events/)
  })
})

describe('the MCP section and the ships list state the counted numbers', () => {
  const mcpAt = template.indexOf('<section class="mcpc">')
  const mcp = template.slice(mcpAt, template.indexOf('</section>', mcpAt))
  const slots = [...mcp.matchAll(/<span class="(mcpc-num|mcpc-tier-n|mcpc-endpoint-count)">([^<]*)<\/span>/g)].map((m) => [m[1]!, m[2]!.trim()] as const)

  it('the section has its stat tiles, five tier counts and the endpoint counts to check', () => {
    expect(slots.filter(([c]) => c === 'mcpc-num')).toHaveLength(4)
    expect(slots.filter(([c]) => c === 'mcpc-tier-n')).toHaveLength(4)
    expect(slots.filter(([c]) => c === 'mcpc-endpoint-count').length).toBeGreaterThanOrEqual(3)
  })
  it('no stat slot types a number; the two tiles that count the section\'s own design are the only digits', () => {
    // "4 AUTH TIERS" counts the tier cards below it and "0 GLUE CODE" is the claim the tile makes: neither is a measurement of the system
    const designDigits = slots.filter(([c, v]) => c === 'mcpc-num' && /^\d+$/.test(v)).map(([, v]) => v)
    expect(designDigits.sort()).toEqual(['0', '4'])
    for (const [c, v] of slots) if (!(c === 'mcpc-num' && /^\d+$/.test(v))) expect(v, `${c}: ${v}`).not.toMatch(/\d/)
    // the control: the previous slots are what the pattern catches
    for (const old of ['700+', '17', '100+', '200+', '300+', '400+ tools', '26 buckets']) expect(old).toMatch(/\d/)
  })
  it('each slot is a counted number: the total, the core, the tier\'s own count, the buckets', () => {
    const vals = slots.map(([, v]) => v)
    for (const v of ['{{ mcpN.total }}', '{{ mcpN.core }}', '{{ mcpN.none }}', '{{ mcpN.pub }}', '{{ mcpN.agent }}', '{{ mcpN.dev }}', '{{ mcpN.core }} tools', '{{ mcpN.buckets }} buckets', '{{ mcpN.total }} tools']) expect(vals, v).toContain(v)
  })
  it('each MCP count is bound to the generator\'s number of its own name', () => {
    const m = /const mcpN = computed\(\(\) => \{[\s\S]*?return \{([^}]*)\}/.exec(script)
    expect(m, 'the mcpN computed').toBeTruthy()
    const pairs = [...m![1]!.matchAll(/(\w+): f\(d\.(\w+)\)/g)].map((x) => `${x[1]}=${x[2]}`).sort()
    expect(pairs).toEqual(['agent=mcpTierAgent', 'buckets=mcpBuckets', 'core=mcpCore', 'dev=mcpTierDeveloper', 'none=mcpTierNone', 'pub=mcpTierPublic', 'total=mcpTools'])
  })
  it('the administrators\' server states no count: no admin tier number and no admin endpoint number', () => {
    const adminTier = mcp.slice(mcp.indexOf('data-tier="admin"'), mcp.indexOf('<!-- Context modes'))
    expect(adminTier).not.toContain('mcpc-tier-count')
    const adminEndpoint = mcp.slice(mcp.indexOf('mcpc-endpoint-admin'), mcp.indexOf('</button>', mcp.indexOf('mcpc-endpoint-admin')))
    expect(adminEndpoint).not.toContain('mcpc-endpoint-count')
  })
  it('the lead and the mode heading say the counted total in words around it, not "over 700" or "700+"', () => {
    expect(mcp).toContain('<strong>{{ mcpN.total }} MCP tools</strong>')
    expect(mcp).toContain("{{ mcpN.total }} TOOLS WON'T FIT YOUR CONTEXT")
    expect(mcp).not.toMatch(/700\+|over 700|400\+|300\+|100\+|200\+/)
  })
  it('the ships list takes the counted tools and chapters as parameters', () => {
    expect(script).toContain("t('landingPage.ships.s4', { n: mcpN.value.total })")
    expect(script).toContain("t('landingPage.ships.s9', { n: formatCount(atlas.docs.operatorChapters, loc.value) })")
  })
})

describe('the fees are the frame\'s own', () => {
  it('the rows, the flow step, the clamp and the example are built from the card\'s bounds; no typed 0.5% or 5.0%', () => {
    const fee = block('const feeText = computed', 'const feeFlowSteps')
    expect(fee).toContain('formatPercent(cardFeeRates.value?.base, loc.value)')
    expect(fee).toContain('formatPercent(cardFeeRates.value?.max, loc.value)')
    expect(fee).not.toMatch(/'0\.5%'|'5\.0%'/)
    expect(script).toContain("cardFeeRates.value ? t('landingPage.fee.flow.s2', { min: feeText.value.min, max: feeText.value.max }) : t('landingPage.fee.flow.s2Plain')")
    expect(script).toContain('cardFeeRates.value = feeRates(c)')
  })
  it('the clamp and the example are left out until the card has been read', () => {
    expect(template).toContain('<div v-if="cardFeeRates" class="fee-clamp">')
    expect(template).toContain('<div v-if="cardFeeRates" class="fee-example">')
  })
})

describe('the counts the generator wrote are what the shipped documentation says', () => {
  const docs = (atlas as any).docs
  const ops = Object.keys(import.meta.glob('/src/assets/docs/operator/*.md')).filter((f) => /\/\d{2}_[^/]+\.md$/.test(f))
  it('the numbers are all present, positive whole numbers', () => {
    for (const k of ['mcpTools', 'mcpGroups', 'mcpCore', 'mcpTierNone', 'mcpTierPublic', 'mcpTierAgent', 'mcpTierDeveloper', 'apiRoutes', 'apiGroups', 'operatorChapters']) {
      expect(Number.isInteger(docs[k]) && docs[k] > 0, k).toBe(true)
    }
  })
  it('the tiers add up to the tools', () => {
    expect(docs.mcpTierNone + docs.mcpTierPublic + docs.mcpTierAgent + docs.mcpTierDeveloper).toBe(docs.mcpTools)
  })
  it('the operator chapters are the numbered chapter files', () => {
    expect(docs.operatorChapters).toBe(ops.length)
  })
  it('the blueprint count is still the data\'s (LA5), not a literal', () => {
    expect((atlas as any).stats.blueprints).toBe(BLUEPRINTS.length)
  })
})

describe('the strings that carry a counted number take it as a parameter, in all nine bundles', () => {
  for (const [loc, b] of Object.entries(BUNDLES)) {
    const lp = b.landingPage
    it(`${loc}: the ships list, the fee flow step, the clamp and the example hold slots, not digits`, () => {
      expect(lp.ships.s4, `${loc} s4`).toContain('{n}')
      expect(lp.ships.s9, `${loc} s9`).toContain('{n}')
      expect(lp.fee.flow.s2, `${loc} s2`).toMatch(/\{min\}.*\{max\}/)
      expect(lp.fee.flow.s2Plain, `${loc} s2Plain`).toBeTruthy()
      expect(lp.fee.flow.s2Plain, `${loc} s2Plain`).not.toMatch(/[{}\d]/)
      expect(lp.sectionB.feeClamp, `${loc} clamp`).toMatch(/\{min\}.*\{max\}/)
      for (const slot of ['{amount}', '{fee}', '{max}', '{unit}']) expect(lp.sectionB.feeExample, `${loc} example ${slot}`).toContain(slot)
      for (const text of [lp.ships.s4, lp.ships.s9, lp.fee.flow.s2, lp.sectionB.feeClamp, lp.sectionB.feeExample]) {
        expect(text, `${loc}: ${text}`).not.toMatch(/\d/)
      }
    })
  }
  it('the stack grid\'s unread labels are gone from every bundle', () => {
    for (const [loc, b] of Object.entries(BUNDLES)) {
      for (const k of ['alertRules', 'coreServices', 'dockerContainers', 'kafkaTopics', 'postgresDbs', 'securityLayers']) expect(b.landingPage.stack, `${loc}.${k}`).not.toHaveProperty(k)
      expect(Object.keys(b.landingPage.stack).sort(), loc).toEqual(['apiEndpoints', 'eventTypes', 'federatedRegistries', 'supplyDrift'])
    }
  })
})
