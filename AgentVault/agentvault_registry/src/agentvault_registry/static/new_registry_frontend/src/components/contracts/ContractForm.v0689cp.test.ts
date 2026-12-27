// V0689 89-CP: a part's sum that can be read as two is asked again on the page, and nothing can be sent before.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const api = vi.hoisted(() => ({ create: vi.fn(), get: vi.fn() }))
vi.mock('@/services/api/contractsV2', () => ({ contractsV2Api: api }))
vi.mock('vue-router', async (orig) => ({ ...(await orig<Record<string, unknown>>()), useRoute: () => ({ query: {} }), useRouter: () => ({ push: vi.fn() }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ user: { id: 1 }, availableAgents: [] }) }))
vi.mock('@/composables/useContract', async () => {
  const { ref } = await import('vue')
  return { useContractViewer: () => ref({ acting: 'did:theprotocol:a', actingName: 'Mara', mine: {} }) }
})
vi.mock('@/composables/useCurrency', async () => {
  const { ref } = await import('vue')
  return { useCurrency: () => ({ localCurrency: ref('ECU') }) }
})

import ContractForm from './ContractForm.vue'
import source from './ContractForm.vue?raw'

const tid = (w: any, id: string) => w.find(`[data-testid="${id}"]`)

describe('the sum of a part', () => {
  it('that can be read as two is named under its field, and the offer waits', async () => {
    const w = mount(ContractForm, { global: { stubs: { RouterLink: true, ContractBlock: true } } })
    await flushPromises()
    await tid(w, 'cf-title').setValue('Survey')
    await tid(w, 'cf-part-amount-0').setValue('1.000')
    expect(tid(w, 'cf-part-unclear-0').text()).toBe('Write 1000 or 1.')
    expect(tid(w, 'cf-send').attributes('disabled')).toBeDefined()
    expect(tid(w, 'cf-draft').attributes('disabled')).toBeDefined()
    await tid(w, 'cf-part-amount-0').setValue('1000')
    expect(tid(w, 'cf-part-unclear-0').exists()).toBe(false)
    expect(tid(w, 'cf-send').attributes('disabled')).toBeUndefined()
    expect(api.create).not.toHaveBeenCalled()
  })
})

describe('the row of a part at phone width', () => {
  // left to the next free cell, the sum fell into the column of the remove button, a sliver
  it('gives every field its own column', () => {
    const narrow = source.slice(source.indexOf('@media (max-width: 560px)'))
    for (const [name, column] of [['cf-part-amount', 2], ['cf-part-day', 3]] as const) {
      expect(source).toContain(`class="cf-field ${name}"`)
      expect(narrow).toContain(`.${name} { grid-column: ${column}; }`)
    }
    expect(narrow).toContain('.cf-x { grid-column: 4; grid-row: 1; }')
  })
})

describe('the row of a part when its sum is refused', () => {
  it('holds its fields at the top, so that the message under one lifts no other', () => {
    expect(source).toMatch(/\.cf-part \{ display: grid;[^}]*align-items: start; \}/)
    expect(source).toContain('.cf-part input { height: 34px;')
    expect(source).toMatch(/\.cf-n, \.cf-x \{ height: 34px; margin-top: calc\(1\.3rem \+ 4px\);/)
  })
})
