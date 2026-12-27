// V0677 77-W4: the contract tours walk the work desk, not the retired legacy page. Every anchor a step names (each of its fallbacks) is a data-tour on
// the desk, the contracts' own components (V0689 89-CP) or the templates view, and every route a step opens is the desk's Contracts tab.
import { describe, expect, it } from 'vitest'
import { smartContractsTour } from './smartContracts.tour'
import { contractTemplatesTour } from './contractTemplates.tour'
import desk from '@/views/GuildDesk.vue?raw'
import list from '@/components/contracts/ContractList.vue?raw'
import row from '@/components/contracts/ContractRow.vue?raw'
import pane from '@/components/contracts/ContractsDesk.vue?raw'
import block from '@/components/contracts/ContractBlock.vue?raw'
import templates from '@/components/contracts/TemplatesTab.vue?raw'

const sources = desk + list + row + pane + block + templates
const anchors = (t: { steps: { anchor?: string }[] }) => t.steps.flatMap((s) => (s.anchor || '').split(',').filter(Boolean))

describe('the contract tours walk the work desk', () => {
  it('every anchor is a data-tour on the desk, the contracts list, pane and body, or the templates view', () => {
    const all = [...anchors(smartContractsTour), ...anchors(contractTemplatesTour)]
    expect(all.length).toBeGreaterThan(8)                                           // a loop over nothing passes
    for (const a of all) expect(sources, a).toContain(`data-tour="${a}"`)
    // the row a step presses is the contracts list's own
    expect(row).toContain('data-tour="wd-row"')
  })
  it('every route a step opens is the Contracts tab, never the retired page', () => {
    const routes = [...smartContractsTour.steps, ...contractTemplatesTour.steps].map((s) => s.route).filter(Boolean)
    expect(routes.length).toBeGreaterThan(1)
    for (const r of routes) expect(r).toBe('/guild/contracts')
  })
})
