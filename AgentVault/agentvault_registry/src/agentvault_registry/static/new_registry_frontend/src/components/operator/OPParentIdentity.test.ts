import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/** V0691 91-PA: the operator's page at its parent: the parent's identity of today, its check code, the download. */
const h = vi.hoisted(() => ({ get: vi.fn() }))
vi.mock('@/services/api/client', () => ({ apiClient: { get: h.get, post: vi.fn() } }))

import OPParentIdentity from './OPParentIdentity.vue'

const CODE = '9278 26E0 6E03 DC59 1F7A B384 0D2C 55E9 AA61 7C40 28D5 F319 63BE 9057 E1C2 4B0A'
const PEM = '-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n'
const at = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the parent\'s identity on the operator\'s page', () => {
  beforeEach(() => { h.get.mockReset() })

  it('shows the check code and the end, and saves the file as trust-bundle.crt', async () => {
    h.get.mockResolvedValue({ data: PEM, headers: { 'x-trust-check-code': CODE, 'x-trust-ends-at': '2027-01-12T00:00:00+00:00' } })
    const w = mount(OPParentIdentity)
    await flushPromises()
    expect(h.get.mock.calls[0][0]).toBe('/operators/my-trust-bundle')
    expect(at(w, 'op-parent-identity-code').findAll('span').map((s: any) => s.text()).join(' ')).toBe(CODE)
    expect(w.text()).toContain('January 12')

    const made: Blob[] = []
    const create = vi.fn((b: Blob) => { made.push(b); return 'blob:x' })
    Object.assign(URL, { createObjectURL: create, revokeObjectURL: vi.fn() })
    const clicked: string[] = []
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) { clicked.push(this.download) })
    await at(w, 'op-parent-identity-download').trigger('click')
    expect(clicked).toEqual(['trust-bundle.crt'])
    expect(await made[0].text()).toBe(PEM)
    click.mockRestore()
  })

  it('says when it could not be read, and offers no download', async () => {
    h.get.mockRejectedValue(Object.assign(new Error('503'), { response: { status: 503 } }))
    const w = mount(OPParentIdentity)
    await flushPromises()
    expect(at(w, 'op-parent-identity-unread').exists()).toBe(true)
    expect(at(w, 'op-parent-identity-download').exists()).toBe(false)
  })
})
