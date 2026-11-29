// V0677 77-B3: the Backlog is a fourth tab beside Changes, Propose and Track, there only for a linked, active account on a registry whose backlog answers.
import { describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { ref } from 'vue'

const h = vi.hoisted(() => ({ visible: null as any }))
vi.mock('@/composables/useBacklogTab', () => ({ useBacklogTab: () => ({ visible: h.visible }) }))

import CodeChangesTabs from './CodeChangesTabs.vue'

const stubs = { RouterLink: { props: ['to'], template: '<a :data-to="JSON.stringify(to)"><slot /></a>' } }
const names = (w: any) => w.findAll('a').map((a: any) => JSON.parse(a.attributes('data-to')).name)

describe('the Code changes tab row', () => {
  it('has three tabs without a linked, active account', () => {
    h.visible = ref(false)
    expect(names(mount(CodeChangesTabs, { props: { current: 'code-changes' }, global: { stubs } }))).toEqual(['code-changes', 'code-changes-new', 'code-changes-track'])
  })
  it('gains the Backlog as the fourth', () => {
    h.visible = ref(true)
    const w = mount(CodeChangesTabs, { props: { current: 'code-changes-backlog' }, global: { stubs } })
    expect(names(w)).toEqual(['code-changes', 'code-changes-new', 'code-changes-track', 'code-changes-backlog'])
    expect(w.findAll('a')[3].attributes('aria-current')).toBe('page')
  })
})
