import { describe, it, expect, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'

/**
 * V0680 80-R3: every form control on admin/jurisdiction has a real name. V0680's console proof failed the axe rule "Form elements
 * must have labels" (critical) on the page: the authority input in each declared act's row had no label at all. A placeholder is not
 * a name here (it disappears once a value is typed), so this check asks for an aria-label, an aria-labelledby, a <label for> or a
 * wrapping <label>. The page is mounted with one declared act and one active authorization, and its revoke row opened, so every
 * control it can show is on the page.
 */
const svc = vi.hoisted(() => ({ getProfile: vi.fn(), listAuthorizations: vi.fn(), listAttestationCandidates: vi.fn() }))
vi.mock('@/services/api/jurisdictionAdmin', () => ({ jurisdictionAdminService: svc }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: {} }))
vi.mock('@/services/agentCredentialsStore', () => ({ agentCredentialsStore: { getCredentials: () => null, getAllCredentials: () => ({}) } }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ agentToken: null, activeAgent: null, availableAgents: [] }) }))

import AdminJurisdiction from './AdminJurisdiction.vue'

export function unnamedControls(root: Element): string[] {
  const out: string[] = []
  for (const el of Array.from(root.querySelectorAll('input, select, textarea'))) {
    if ((el.getAttribute('type') || '') === 'hidden') continue
    const aria = (el.getAttribute('aria-label') || '').trim()
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
      .some(id => (root.ownerDocument?.getElementById(id) || root.querySelector(`[id="${id}"]`))?.textContent?.trim())
    const id = el.getAttribute('id')
    const forLabel = id ? !!root.querySelector(`label[for="${id}"]`)?.textContent?.trim() : false
    const wrapped = !!el.closest('label')?.textContent?.trim()
    if (!aria && !by && !forLabel && !wrapped) {
      out.push(el.getAttribute('data-testid') || `${el.tagName.toLowerCase()}${el.getAttribute('class') ? '.' + el.getAttribute('class') : ''}`)
    }
  }
  return out
}

describe('admin/jurisdiction names every form control', () => {
  it('every control it can show has a label, the declared act rows and the revoke row included', async () => {
    svc.getProfile.mockResolvedValue({ profile: { requires_authorization: { 'exchange.listing': { authority: 'Trade office', scope: 'listing', mode: 'shadow' } } } })
    svc.listAuthorizations.mockResolvedValue({
      authorizations: [{ id: 'a1', action: 'exchange.listing', subject_ref: null, authority: 'Trade office', jurisdiction: 'DE', reference_id: 'REF-1',
                         status: 'active', live: true, valid_from: null, valid_until: null }],
      actions: ['exchange.listing', 'fiat.lane'], display_only_actions: [], action_aliases: {},
    })
    svc.listAttestationCandidates.mockResolvedValue([])
    const w = mount(AdminJurisdiction, { global: { stubs: { Icon: true } } })
    await flushPromises()
    expect(w.find('[data-testid="juri-entry-exchange.listing"]').exists()).toBe(true)
    await w.find('[data-testid="juri-revoke-REF-1"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="juri-revoke-reason"]').exists()).toBe(true)
    expect(unnamedControls(w.element)).toEqual([])
    // the row's label names its act in words, never by its id alone
    const rowInput = w.find('[data-testid="juri-entry-exchange.listing"] input')
    expect(rowInput.attributes('aria-label')).toMatch(/authority/i)
    w.unmount()
  })

  it('CONTROL: the check names a control whose only name is a placeholder', () => {
    const div = document.createElement('div')
    div.innerHTML = '<input data-testid="ph-only" placeholder="authority"><label>ok <input data-testid="wrapped"></label>'
    expect(unnamedControls(div)).toEqual(['ph-only'])
  })
})
