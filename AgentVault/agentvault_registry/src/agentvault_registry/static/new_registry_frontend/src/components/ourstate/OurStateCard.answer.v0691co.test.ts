import { describe, it, expect, vi, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

/**
 * V0691 91-CO (C17): a service's answer with parts inside is a table two levels deep, and the whole answer is one press
 * further, as text to copy. Before, every part was a line of raw code.
 */
vi.mock('@/services/api/client', () => {
  const no = () => vi.fn().mockRejectedValue(Object.assign(new Error('404'), { response: { status: 404 } }))
  const c = { get: no(), post: no(), put: no(), delete: no() }
  return { default: c, apiClient: c }
})

import OurStateCard from './OurStateCard.vue'
import { payloadRows } from '@/services/chat/payloadRows'

const ANSWER = { note: 'all fine', terms: { fee: '2', unit: 'ECU', history: [1, 2, 3] }, checks: ['roof', 'walls'], empty: {}, gone: null }
const card = () => ({ v: 1, type: 'service.result', data: { ok: true, stage: 'done', summary: 'checked',
  result: { artifacts: [{ data: { data: ANSWER } }] } } })
let w: any = null
const at = (id: string) => w.find(`[data-testid="${id}"]`)
async function open() {
  setActivePinia(createPinia())
  w = mount(OurStateCard, { props: { card: card() as any }, global: { stubs: { Icon: true } } })
  await at('osc-payload-toggle').trigger('click')
  return w
}
afterEach(() => { w?.unmount(); w = null; vi.unstubAllGlobals() })

describe('an answer with parts', () => {
  it('is a table two levels deep, with no raw code in it', async () => {
    await open()
    const table = at('osc-payload')
    expect(table.text()).not.toContain('{"')
    expect(table.text()).not.toContain('[')
    const inner = table.findAll('.osc-payload-in')
    expect(inner).toHaveLength(2)
    expect(inner[0].findAll('dt').map((x: any) => x.text())).toEqual(['fee', 'unit', 'history'])
    expect(inner[0].findAll('dd').map((x: any) => x.text())).toEqual(['2', 'ECU', '3 parts inside'])
    expect(inner[1].findAll('dd').map((x: any) => x.text())).toEqual(['roof', 'walls'])
    expect(at('osc-payload-whole').exists()).toBe(false)
  })

  it('shows the whole answer as text on a press, and copies it', async () => {
    const write = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: write } })
    await open()
    await at('osc-whole-toggle').trigger('click')
    expect(JSON.parse(at('osc-payload-whole').text())).toEqual(ANSWER)
    await at('osc-payload-copy').trigger('click'); await flushPromises()
    expect(write).toHaveBeenCalledWith(JSON.stringify(ANSWER, null, 2))
    expect(at('osc-payload-copy').text()).toBe('Copied')
  })

  it('says to select the text where the browser gives no copy', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: vi.fn().mockRejectedValue(new Error('no')) } })
    await open()
    await at('osc-whole-toggle').trigger('click')
    await at('osc-payload-copy').trigger('click'); await flushPromises()
    expect(w.text()).toContain('Select the text above to copy it.')
  })

  it('a long part shows its first rows and how many are left', () => {
    const rows = payloadRows({ list: Array.from({ length: 25 }, (_, i) => i) }, (n) => `${n}`)
    expect(rows[0].rows).toHaveLength(20)
    expect(rows[0].more).toBe(5)
  })
})
