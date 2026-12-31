/**
 * V0667 D5 (order gwo_d238dcda72add8e05b6d657b): the content changes in the platform's Contributions inbox: every organization's, newest first, filtered by state and kind, our checker's record and the applied
 * before and after on each, and the platform's undo of an applied one.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ items: [] as any[], list: vi.fn(), undo: vi.fn(), logo: vi.fn() }))
vi.mock('@/services/api/contentChanges', async () => ({
  ...(await vi.importActual<any>('@/services/api/contentChanges')),
  adminListContentChanges: (...a: any[]) => h.list(...a),
  undoContentChange: (...a: any[]) => h.undo(...a),
  contentChangeLogo: (...a: any[]) => h.logo(...a),
}))

import Queue from './AdminContentQueue.vue'
import { formatDate } from '@/i18n'

const D = (d: string) => formatDate(`${d}T12:00:00Z`)

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)
const ROW = (over: any = {}) => ({ id: 'ct_1', kind: 'branding', target: 'branding', title: 'New look', state: 'applied', content: { tagline: 'Hi' }, checker: { ok: true, rules: ['schema'], bytes: 9 },
  code_distribution: { release_name: 'V0666_lyceum' }, before: { value: null }, after: { value: { tagline: 'Hi' } }, can_undo: true, ballot: { result: { status: 'PASSED' } }, ...over })
const mountIt = async () => { const w = mount(Queue); await flushPromises(); return w }

beforeEach(() => { h.list.mockReset(); h.undo.mockReset(); h.logo.mockReset(); h.list.mockResolvedValue([ROW()]) })

describe('the content queue of the inbox', () => {
  it('lists every organization\'s change with its release, checker record and applied before and after', async () => {
    const w = await mountIt()
    expect(tid(w, 'acq-ct_1').text()).toContain('V0666_lyceum'); expect(tid(w, 'acq-ct_1').text()).toContain('New look')
    expect(tid(w, 'acq-checker').text()).toBe('Our checker passed it: schema (9 bytes).')
    expect(tid(w, 'acq-diff').exists()).toBe(true)
  })
  it('V0691 91-OL2: names the organization of every change, and the release only where there is one', async () => {
    h.list.mockResolvedValue([ROW({ organization: { id: 'org-1', name: 'Halden Analytics' } }),
      ROW({ id: 'ct_2', code_distribution: null, organization_id: 'org-2', organization: { id: 'org-2', name: 'Lamp Makers' } })])
    const w = await mountIt()
    expect(tid(w, 'acq-ct_1').find('[data-testid="acq-org"]').text()).toBe('Halden Analytics')
    expect(tid(w, 'acq-ct_1').find('[data-testid="acq-line"]').text()).toBe('V0666_lyceum')
    expect(tid(w, 'acq-ct_2').find('[data-testid="acq-org"]').text()).toBe('Lamp Makers')
    expect(tid(w, 'acq-ct_2').find('[data-testid="acq-line"]').exists()).toBe(false)
  })

  it('asks the registry for the state and kind chosen, and says so when none is there', async () => {
    const w = await mountIt()
    h.list.mockResolvedValue([])
    await tid(w, 'acq-f-state').setValue('failed'); await tid(w, 'acq-f-kind').setValue('kit'); await flushPromises()
    expect(h.list).toHaveBeenLastCalledWith({ state: 'failed', kind: 'kit' })
    expect(tid(w, 'acq-none').exists()).toBe(true)
  })
  it('undoes an applied change and shows the registry\'s sentence when it refuses', async () => {
    h.undo.mockRejectedValue({ response: { data: { detail: 'the content has been changed by something else since this change: it is not overwritten' } } })
    h.list.mockResolvedValue([ROW({ kind: 'policy_value', target: 'liability.mode', content: { value: 'strict' } })])
    const w = await mountIt()
    await tid(w, 'acq-undo').trigger('click'); await flushPromises()
    expect(h.undo).toHaveBeenCalledWith('ct_1', '', undefined)     // 91-OL3: no parts, only a look change has them
    expect(w.text()).toContain('it is not overwritten')
  })
  it('V0691 91-OL: a look change shows the picture its members voted on, and the registry takes it back only with a reason', async () => {
    const made: string[] = []; const let_go: string[] = []
    const real = { create: URL.createObjectURL, revoke: URL.revokeObjectURL }
    URL.createObjectURL = ((b: Blob) => { made.push(String(b.size)); return `blob:pic-${made.length}` }) as any
    URL.revokeObjectURL = ((u: string) => { let_go.push(u) }) as any
    try {
      h.logo.mockResolvedValue(new Blob(['png!']))
      h.list.mockResolvedValue([ROW({ logo: '/api/v1/content-changes/ct_1/logo', shown: { places: ['page', 'list', 'pocket'], since: '2026-12-27T10:00:00+00:00', until: null } })])
      h.undo.mockResolvedValue(ROW({ state: 'undone', can_undo: false, undone: { admin: true, at: '2026-12-28T09:00:00+00:00', reason: 'Misleading claim.', parts: ['tagline'] },
        parts: ['tagline'], taken_back: { parts: ['tagline'], takes: [{ at: '2026-12-28T09:00:00+00:00', reason: 'Misleading claim.', parts: ['tagline'] }] },
        shown: { places: ['page', 'list', 'pocket'], since: '2026-12-27T10:00:00+00:00', until: '2026-12-28T09:00:00+00:00' } }))
      const w = await mountIt()
      expect(h.logo).toHaveBeenCalledWith('ct_1')
      expect(tid(w, 'acq-pic').attributes('src')).toBe('blob:pic-1')
      expect(tid(w, 'acq-shown').text()).toBe(`Shown on the organization’s page, the list of organizations, Pocket since ${D('2026-12-27')}.`)
      await tid(w, 'acq-undo').trigger('click')
      expect(h.undo).not.toHaveBeenCalled()
      expect(tid(w, 'acq-reason-box').exists()).toBe(true)
      expect(tid(w, 'acq-undo-confirm').attributes('disabled')).toBeDefined()
      await tid(w, 'acq-reason').setValue('   ')
      expect(tid(w, 'acq-undo-confirm').attributes('disabled')).toBeDefined()
      await tid(w, 'acq-reason').setValue('  Misleading claim.  ')
      expect(tid(w, 'acq-undo-confirm').attributes('disabled')).toBeUndefined()
      await tid(w, 'acq-undo-confirm').trigger('click'); await flushPromises()
      expect(h.undo).toHaveBeenCalledWith('ct_1', 'Misleading claim.', undefined)
      expect(tid(w, 'acq-reason-box').exists()).toBe(false)
      expect(tid(w, 'acq-taken-back').text()).toBe(`The registry took this back on ${D('2026-12-28')}. Reason: Misleading claim.`)
      expect(tid(w, 'acq-shown').text()).toBe(`Shown on the organization’s page, the list of organizations, Pocket from ${D('2026-12-27')} to ${D('2026-12-28')}.`)
      w.unmount()
      expect(let_go).toEqual(['blob:pic-1'])
    } finally { URL.createObjectURL = real.create; URL.revokeObjectURL = real.revoke }
  })
  it('V0691 91-OL3: a look of several parts asks which ones, every part left ticked; none ticked takes nothing back', async () => {
    h.list.mockResolvedValue([ROW({ content: { tagline: 'Hi', accent_color: '#F2B84B', logo_sha256: 'ab' }, parts: ['logo', 'tagline', 'accent_color'],
      taken_back: { parts: ['logo'], takes: [{ at: '2026-12-27T10:00:00+00:00', reason: 'Not their mark', parts: ['logo'] }] } })])
    h.undo.mockResolvedValue(ROW({ parts: ['logo', 'tagline', 'accent_color'], taken_back: { parts: ['logo', 'tagline'], takes: [
      { at: '2026-12-27T10:00:00+00:00', reason: 'Not their mark', parts: ['logo'] }, { at: '2026-12-28T10:00:00+00:00', reason: 'Misleading', parts: ['tagline'] }] } }))
    const w = await mountIt()
    expect(tid(w, 'acq-taken-back').text()).toBe(`The registry took the logo back on ${D('2026-12-27')}. Reason: Not their mark`)
    await tid(w, 'acq-undo').trigger('click')
    expect(tid(w, 'acq-part-logo').exists()).toBe(false)
    expect((tid(w, 'acq-part-tagline').element as HTMLInputElement).checked).toBe(true)
    expect((tid(w, 'acq-part-accent_color').element as HTMLInputElement).checked).toBe(true)
    await tid(w, 'acq-reason').setValue('Misleading')
    await tid(w, 'acq-part-tagline').setValue(false); await tid(w, 'acq-part-accent_color').setValue(false)
    expect(tid(w, 'acq-undo-confirm').attributes('disabled')).toBeDefined()
    await tid(w, 'acq-part-tagline').setValue(true)
    await tid(w, 'acq-undo-confirm').trigger('click'); await flushPromises()
    expect(h.undo).toHaveBeenCalledWith('ct_1', 'Misleading', ['tagline'])
    expect(w.findAll('[data-testid="acq-taken-back"]').map((x) => x.text())).toEqual([
      `The registry took the logo back on ${D('2026-12-27')}. Reason: Not their mark`, `The registry took the tagline back on ${D('2026-12-28')}. Reason: Misleading`])
  })
  it('V0691 91-OL3: with one part left there is nothing to choose', async () => {
    h.list.mockResolvedValue([ROW({ parts: ['tagline', 'accent_color'], taken_back: { parts: ['tagline'], takes: [{ at: '2026-12-27', reason: 'x', parts: ['tagline'] }] } })])
    h.undo.mockResolvedValue(ROW())
    const w = await mountIt()
    await tid(w, 'acq-undo').trigger('click')
    expect(tid(w, 'acq-parts').exists()).toBe(false)
    await tid(w, 'acq-reason').setValue('Wrong colour'); await tid(w, 'acq-undo-confirm').trigger('click'); await flushPromises()
    expect(h.undo).toHaveBeenCalledWith('ct_1', 'Wrong colour', undefined)
  })
  it('V0691 91-OL: a picture the registry does not give says so, and a change without one asks for none', async () => {
    h.logo.mockRejectedValue({ response: { status: 404 } })
    h.list.mockResolvedValue([ROW({ logo: '/api/v1/content-changes/ct_1/logo' }), ROW({ id: 'ct_2', title: 'A tagline only' })])
    const w = await mountIt()
    expect(h.logo).toHaveBeenCalledTimes(1)
    expect(tid(w, 'acq-ct_1').find('[data-testid="acq-pic-none"]').text()).toBe('The picture could not be read.')
    expect(tid(w, 'acq-ct_2').find('[data-testid="acq-pic-none"]').exists()).toBe(false)
    expect(tid(w, 'acq-pic').exists()).toBe(false)
  })
  it('says so when the queue cannot be read', async () => {
    h.list.mockRejectedValue(new Error('down'))
    expect(tid(await mountIt(), 'acq-error').exists()).toBe(true)
  })
  it('V0667 D7: a compliance pack says it is a declaration no rail enforces', async () => {
    h.list.mockResolvedValue([ROW({ id: 'ct_p', kind: 'compliance_pack', target: 'eu-retention', content: { rules: { reporting: { interval_days: 90 } } } })])
    const w = await mountIt()
    expect(tid(w, 'acq-pack-note').text()).toBe('A pack records the organization’s own policy values: stored, voted on and carried in the signed report. No rail enforces it in this release.')
  })
})
