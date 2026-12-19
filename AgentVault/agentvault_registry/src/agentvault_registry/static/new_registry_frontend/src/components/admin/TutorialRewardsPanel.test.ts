/**
 * V0686 86-TR: the console page where an admin reads and sets the tutorial rewards of this registry.
 * Every row pays 0 until set. The page says, beside the amounts, that a finished tutorial is the browser's report
 * (POST /achievements/record), that the registry does not check it, and that an amount above 0 is paid once per account to
 * whoever records it. A bad amount never leaves the page; a change sends only what changed.
 * RED on V0684's tree: the panel and its service do not exist.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ list: vi.fn(), set: vi.fn(), showError: vi.fn(), showSuccess: vi.fn() }))
vi.mock('@/services/api/achievementRewardsAdmin', async (orig) => {
  const real = await orig<typeof import('@/services/api/achievementRewardsAdmin')>()
  return { ...real, achievementRewardsAdminService: { list: (...a: unknown[]) => h.list(...a), set: (...a: unknown[]) => h.set(...a) } }
})
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ localCurrency: ref('ECU') }) }))
vi.mock('@/stores/ui', () => ({ useUIStore: () => ({ showError: h.showError, showSuccess: h.showSuccess }) }))

import TutorialRewardsPanel from './TutorialRewardsPanel.vue'
import { amountProblem } from '@/services/api/achievementRewardsAdmin'

const TRACKS = ['federation', 'disputes_trust', 'smart_contracts', 'organizations']
const row = (type: string, name: string, payout = 0, enabled = true) => ({
  achievement_type: type, achievement_name: name, description: null, payout_avt: payout, enabled,
})
const catalog = () => ({
  rewards: [
    ...TRACKS.map((k) => row(`tutorial_${k}`, `Tutorial: ${k}`)),
    row('all_tutorials_complete', 'All tutorials complete'),
  ],
  max_payout: '1000', max_decimals: 4,
})

let w: VueWrapper | null = null
async function panel() {
  w = mount(TutorialRewardsPanel)
  for (let i = 0; i < 4; i++) await flushPromises()
  return w
}
const amount = (type: string) => w!.find(`[data-testid="trp-amount-${type}"]`)
const save = (type: string) => w!.find(`[data-testid="trp-save-${type}"]`)
async function type(type_: string, text: string) {
  await amount(type_).setValue(text)
  await flushPromises()
}

describe('amountProblem: the bounds the route enforces, read before anything is sent', () => {
  it.each([['0'], ['1'], ['2.5'], ['0.0001'], ['1000'], ['1000.0000'], [' 7 ']])('takes %s', (s) => {
    expect(amountProblem(s, '1000', 4)).toBeNull()
  })
  it.each([[''], ['  '], ['-1'], ['+1'], ['1e-5'], ['1,5'], ['abc'], ['0.00001'], ['1000.0001'], ['1001'], ['.5'], ['5.'], ['NaN'], ['Infinity']])('refuses %j', (s) => {
    expect(amountProblem(s, '1000', 4)).toBeTruthy()
  })
})

describe('amountProblem: what it says', () => {
  it('an empty amount is asked for, not called a bad number', () => {
    expect(amountProblem('', '1000', 4)).toMatch(/^Enter an amount/)
    expect(amountProblem('x', '1000', 4)).toMatch(/plain number/)
  })
})

describe('the tutorial rewards page', () => {
  beforeEach(() => { h.list.mockReset(); h.set.mockReset(); h.showError.mockReset(); h.showSuccess.mockReset(); h.list.mockResolvedValue(catalog()) })
  afterEach(() => { w?.unmount(); w = null })

  it('says, beside the amounts, that a finished tutorial is the browser\'s report and what an amount above 0 means', async () => {
    await panel()
    const note = w!.find('[data-testid="trp-browser-report"]').text()
    expect(note).toMatch(/browser's report/)
    expect(note).toContain('POST /achievements/record')
    expect(note).toMatch(/registry does not check it/)
    expect(note).toMatch(/amount above 0 is therefore paid once per account to whoever records it/)
    expect(note).toMatch(/registration is open, any amount above 0 is a faucet/)
    expect(w!.find('[data-testid="trp-path"]').text()).toMatch(/through the funding waterfall/)
  })

  it('lists every row at 0 with its switch on, the row for finishing all first', async () => {
    await panel()
    const rows = w!.findAll('tbody tr')
    expect(rows.length).toBe(5)
    expect(rows[0].attributes('data-testid')).toBe('trp-row-all_tutorials_complete')
    for (const k of TRACKS) {
      expect((amount(`tutorial_${k}`).element as HTMLInputElement).value).toBe('0')
      expect((w!.find(`[data-testid="trp-enabled-tutorial_${k}"]`).element as HTMLInputElement).checked).toBe(true)
    }
  })

  it('names the frame\'s unit and the bounds the route holds', async () => {
    await panel()
    const text = w!.find('[data-testid="trp-bounds"]').text()
    expect(text).toContain('ECU')
    expect(text).toContain('1000')
    expect(text).toContain('4 decimal places')
  })

  it('Save is off until something changed', async () => {
    await panel()
    expect(save('tutorial_federation').attributes('disabled')).toBeDefined()
    await type('tutorial_federation', '2.5')
    expect(save('tutorial_federation').attributes('disabled')).toBeUndefined()
    await type('tutorial_federation', '0')
    expect(save('tutorial_federation').attributes('disabled')).toBeDefined()
  })

  it.each([['-1'], ['1e-5'], ['1000.01'], ['0.00001'], ['x'], ['']])('an amount of %j shows its problem and cannot be saved', async (bad) => {
    await panel()
    await type('tutorial_federation', bad)
    expect(w!.find('[data-testid="trp-problem-tutorial_federation"]').exists()).toBe(true)
    expect(save('tutorial_federation').attributes('disabled')).toBeDefined()
    await save('tutorial_federation').trigger('click')
    expect(h.set).not.toHaveBeenCalled()
  })

  it('a change sends the amount as typed and nothing else, then shows what the registry answered', async () => {
    h.set.mockResolvedValue({ status: 'updated', reward: row('tutorial_federation', 'Tutorial: federation', 2.5), previous: row('tutorial_federation', 'Tutorial: federation') })
    await panel()
    await type('tutorial_federation', '2.5')
    await save('tutorial_federation').trigger('click')
    await flushPromises()
    expect(h.set).toHaveBeenCalledTimes(1)
    expect(h.set).toHaveBeenCalledWith('tutorial_federation', { payout_avt: '2.5' })
    expect((amount('tutorial_federation').element as HTMLInputElement).value).toBe('2.5')
    expect(save('tutorial_federation').attributes('disabled')).toBeDefined()
    expect(h.showSuccess).toHaveBeenCalledTimes(1)
    expect(String(h.showSuccess.mock.calls[0][1])).toContain('2.5')
    expect(h.showError).not.toHaveBeenCalled()
  })

  it('the switch alone sends the switch alone', async () => {
    h.set.mockResolvedValue({ status: 'updated', reward: row('tutorial_federation', 'Tutorial: federation', 0, false) })
    await panel()
    await w!.find('[data-testid="trp-enabled-tutorial_federation"]').setValue(false)
    await save('tutorial_federation').trigger('click')
    await flushPromises()
    expect(h.set).toHaveBeenCalledWith('tutorial_federation', { enabled: false })
  })

  it('both changed send both', async () => {
    h.set.mockResolvedValue({ status: 'updated', reward: row('tutorial_federation', 'Tutorial: federation', 1, false) })
    await panel()
    await type('tutorial_federation', '1')
    await w!.find('[data-testid="trp-enabled-tutorial_federation"]').setValue(false)
    await save('tutorial_federation').trigger('click')
    await flushPromises()
    expect(h.set).toHaveBeenCalledWith('tutorial_federation', { payout_avt: '1', enabled: false })
  })

  it('a refused change shows the registry\'s reason and keeps the typed amount', async () => {
    h.set.mockRejectedValue({ response: { data: { detail: 'payout_avt must be at most 1000' } } })
    await panel()
    await type('tutorial_federation', '999')
    await save('tutorial_federation').trigger('click')
    await flushPromises()
    expect(h.showError).toHaveBeenCalledTimes(1)
    expect(String(h.showError.mock.calls[0][1])).toContain('at most 1000')
    expect((amount('tutorial_federation').element as HTMLInputElement).value).toBe('999')
    expect(h.showSuccess).not.toHaveBeenCalled()
  })

  it('a read that fails says so and offers a retry, and shows no amounts', async () => {
    h.list.mockRejectedValueOnce({ response: { data: { detail: 'Not authorized' } } })
    await panel()
    expect(w!.find('[data-testid="trp-error"]').text()).toContain('Not authorized')
    expect(w!.findAll('tbody tr').length).toBe(0)
    h.list.mockResolvedValue(catalog())
    await w!.find('[data-testid="trp-retry"]').trigger('click')
    for (let i = 0; i < 3; i++) await flushPromises()
    expect(w!.findAll('tbody tr').length).toBe(5)
  })
})
