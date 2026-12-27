// V0689 89-CP: a template shows its terms and its own form before it is used (a version with a required field answered an error before), and a
// paid one is bought by its own button before its terms are read.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({ getTemplate: vi.fn(), getTemplateVersion: vi.fn(), purchaseTemplate: vi.fn(), instantiateTemplate: vi.fn() }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: api }))

import TemplateUse from './TemplateUse.vue'

const TEMPLATE = { id: 'tpl_1', title: 'Survey', summary: 'A survey of one thing.', current_version_id: 'v2', pricing_model: 'free' } as any
const VERSION = {
  terms: { language: 'en', subject: '' }, suggested_amount: '100', milestones: [{ title: 'Draft', amount_pct: 40, due_days: 3 }, { amount_pct: 60 }],
  terms_schema: { type: 'object', required: ['subject'], properties: { subject: { type: 'string', title: 'Subject' } } },
}
const mountIt = () => mount(TemplateUse, { props: { template: TEMPLATE, ccy: 'ECU', price: '5 ECU once' }, global: { stubs: { Icon: true, teleport: true } } })
const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

beforeEach(() => {
  vi.clearAllMocks()
  api.getTemplate.mockResolvedValue({ current_version_id: 'v2', versions: [{ id: 'v1', version: 1, published_at: 'x' }, { id: 'v2', version: 2, published_at: 'y' }] })
  api.getTemplateVersion.mockResolvedValue(VERSION)
  api.instantiateTemplate.mockResolvedValue({ id: 'ctr_1', total_amount: '100', currency: 'ECU' })
})

describe('using a template', () => {
  it('shows what is agreed and what is asked, and offers only once the required field is filled', async () => {
    const w = mountIt(); await flushPromises()
    expect(api.getTemplateVersion).toHaveBeenCalledWith('tpl_1', 2)
    expect(tid(w, 'tpl-use-agreed').text()).toContain('Language')
    expect(tid(w, 'tpl-use-agreed').text()).toContain('Draft: 40 % of the sum, within 3 days')
    expect(tid(w, 'tpl-use-agreed').text()).toContain('Part 2: 60 % of the sum')
    expect((tid(w, 'tpl-use-sum').element as HTMLInputElement).value).toBe('100')            // a whole sum keeps its zeros
    expect(tid(w, 'tpl-use-hint').text()).toContain('Subject')
    expect(tid(w, 'tpl-use-offer').attributes('disabled')).toBeDefined()
    await tid(w, 'tpl-f-subject').setValue('Bridges')
    expect(tid(w, 'tpl-use-offer').attributes('disabled')).toBeUndefined()
    await w.find('form').trigger('submit'); await flushPromises()
    expect(api.instantiateTemplate).toHaveBeenCalledWith('tpl_1', { version: 2, total_amount: '100', terms_overrides: { subject: 'Bridges' } })
    expect(w.emitted('minted')).toBeTruthy()
  })

  it('asks for a sum that has one reading, and sends nothing before', async () => {
    const w = mountIt(); await flushPromises()
    await tid(w, 'tpl-f-subject').setValue('Bridges')
    await tid(w, 'tpl-use-sum').setValue('1.000')
    expect(tid(w, 'tpl-use-hint').text()).toBe('Write 1000 or 1.')
    expect(tid(w, 'tpl-use-offer').attributes('disabled')).toBeDefined()
    await tid(w, 'tpl-use-sum').setValue('1000')
    expect(tid(w, 'tpl-use-offer').attributes('disabled')).toBeUndefined()
  })

  it('a paid template is bought by its own button first; nothing is bought on opening', async () => {
    api.getTemplateVersion.mockRejectedValueOnce({ response: { status: 402, data: { detail: 'Buy it first' } } })
    const w = mountIt(); await flushPromises()
    expect(tid(w, 'tpl-use-buy').text()).toBe('Buy it for 5 ECU once')
    expect(api.purchaseTemplate).not.toHaveBeenCalled()
    await tid(w, 'tpl-use-buy').trigger('click'); await flushPromises()
    expect(api.purchaseTemplate).toHaveBeenCalledWith('tpl_1')
    expect(tid(w, 'tpl-use-fields').exists()).toBe(true)
    expect(api.instantiateTemplate).not.toHaveBeenCalled()
  })

  it('a lost answer to the offer says it may have been made', async () => {
    api.instantiateTemplate.mockRejectedValue(new Error('timeout'))
    const w = mountIt(); await flushPromises()
    await tid(w, 'tpl-f-subject').setValue('Bridges')
    await w.find('form').trigger('submit'); await flushPromises()
    expect(tid(w, 'tpl-use-said').text()).toContain('may have been made')
    expect(w.emitted('minted')).toBeFalsy()
  })
})
