// V0677 77-W4: the contract tours walk the work desk, not the retired legacy page. Every anchor a step names (each of its fallbacks) is a data-tour on
// the desk, its detail pane or the templates view, and every route a step opens is the desk's Contracts tab.
import { describe, expect, it } from 'vitest'
import { smartContractsTour } from './smartContracts.tour'
import { contractTemplatesTour } from './contractTemplates.tour'
import desk from '@/views/GuildDesk.vue?raw'
import pane from '@/components/workDesk/WorkDetail.vue?raw'
import templates from '@/components/contracts/TemplatesTab.vue?raw'

const sources = desk + pane + templates
const anchors = (t: { steps: { anchor?: string }[] }) => t.steps.flatMap((s) => (s.anchor || '').split(',').filter(Boolean))

describe('the contract tours walk the work desk', () => {
  it('every anchor is a data-tour on the desk, its pane or the templates view', () => {
    const all = [...anchors(smartContractsTour), ...anchors(contractTemplatesTour)]
    expect(all.length).toBeGreaterThan(8)                                           // a loop over nothing passes
    for (const a of all) {
      // V0681 80-F1: the row a step opens carries a bound anchor (wd-row, or wd-row-test for a row with an agreed test), as the Guild's
      if (a === 'wd-row') expect(sources, a).toContain(`:data-tour="it.test ? 'wd-row-test' : 'wd-row'"`)
      else expect(sources, a).toContain(`data-tour="${a}"`)
    }
  })
  it('every route a step opens is the Contracts tab, never the retired page', () => {
    const routes = [...smartContractsTour.steps, ...contractTemplatesTour.steps].map((s) => s.route).filter(Boolean)
    expect(routes.length).toBeGreaterThan(1)
    for (const r of routes) expect(r).toBe('/guild/contracts')
  })
})
