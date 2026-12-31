/**
 * V0691: an error notice stays until it is closed, and at the bottom of a phone it lies over a sheet's buttons (the Send sheet's "press
 * again" among them). While any sheet is open, Pocket's notices are at the top.
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { computed, defineComponent, h as render, ref } from 'vue'
import { readFileSync, readdirSync } from 'node:fs'
import path from 'node:path'
import { sheetOpen, useSheetNotice } from '@/composables/useNoticeFloor'

vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ activeAgent: null }) }))
vi.mock('@/composables/usePocketAgent', () => ({
  usePocketAgent: () => ({ credAgents: computed(() => []), noAgentReason: ref(''), ensureAgentFor: vi.fn(async () => true) }),
}))
vi.mock('@/composables/usePocketLock', () => ({ usePocketLock: () => ({ enabled: ref(false) }) }))
vi.mock('@/composables/usePocketNfc', () => ({
  usePocketNfc: () => ({ supported: ref(false), writing: ref(false), stopScan: () => {} }), buildPayUri: () => 'https://example.test/pay', payRef: () => undefined,
}))
vi.mock('@/composables/useCurrency', () => ({ useCurrency: () => ({ amount: (v: unknown) => String(v) }) }))
vi.mock('@/composables/useFocusTrap', () => ({ useFocusTrap: () => {} }))
vi.mock('@/composables/useFrameManifest', () => ({ currentOwnCurrency: () => 'ECU' }))
vi.mock('@/services/api/teg', () => ({ tegApi: {} }))

import PocketSend from './PocketSend.vue'

const stubs = { Icon: true, ActingContextNotice: true, PayMachineNotice: true, teleport: true, transition: false }
const sheet = (open: boolean) => mount(defineComponent({
  props: { open: Boolean },
  setup(props) { useSheetNotice(() => props.open); return () => render('div') },
}), { props: { open } })

afterEach(() => { expect(sheetOpen.value, 'a test left a sheet open').toBe(false) })

describe("Pocket's notices keep clear of an open sheet", () => {
  it('while the Send sheet is open, and no longer once it is closed or gone', async () => {
    const w = mount(PocketSend, { props: { open: false, mode: 'send', ccy: 'ECU' }, global: { stubs } })
    await flushPromises()
    expect(sheetOpen.value).toBe(false)
    await w.setProps({ open: true })
    expect(sheetOpen.value, 'the Send sheet is open').toBe(true)
    await w.setProps({ open: false })
    expect(sheetOpen.value).toBe(false)
    await w.setProps({ open: true })
    w.unmount()
    expect(sheetOpen.value).toBe(false)
  })

  it('two sheets: the first one closing does not end it for the second', async () => {
    const a = sheet(true)
    const b = sheet(true)
    await a.setProps({ open: false })
    expect(sheetOpen.value).toBe(true)
    const c = sheet(false)
    expect(sheetOpen.value).toBe(true)
    b.unmount()
    expect(sheetOpen.value).toBe(false)
    a.unmount(); c.unmount()
  })

  it('every Pocket sheet says when it is open', () => {
    const src = path.resolve(__dirname, '../..')
    // the lock screen covers the whole screen and is no sheet; the guild's sheets are opened by PocketEarn, which says it for them
    const elsewhere = ['PocketShell.vue', 'PocketBidSheet.vue', 'PocketPostSheet.vue', 'PocketWorkSheet.vue']
    const withSheet = ['views/pocket', 'components/pocket'].flatMap((dir) => (readdirSync(path.join(src, dir), { recursive: true }) as string[])
      .filter((f) => f.endsWith('.vue') && !elsewhere.includes(path.basename(f)))
      .map((f) => path.join(src, dir, f)))
      .filter((f) => /aria-modal|class="ost-sheet"/.test(readFileSync(f, 'utf8')))
    expect(withSheet.length).toBeGreaterThanOrEqual(11)
    expect(withSheet.filter((f) => !/useSheetNotice\(/.test(readFileSync(f, 'utf8'))).map((f) => path.relative(src, f))).toEqual([])
  })
})
