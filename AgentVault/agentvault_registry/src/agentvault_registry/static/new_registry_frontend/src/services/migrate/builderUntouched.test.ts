/**
 * V0681 80-F1 (migrate 9): the builder's checks wait for the person's first edit. The screenshot run met two red rules ("name fails
 * the schema's pattern rule", "title fails minLength") on the untouched draft. RED before: there was no notion of an untouched draft.
 */
import { describe, expect, it } from 'vitest'
import { isUntouched, skeleton, buildKit } from './builder'
import view from '@/views/MigrateBuilderView.vue?raw'

describe('the migrate builder reads an untouched draft as untouched (80-F1)', () => {
  it('a fresh skeleton is untouched, whatever its kinds, and its checks would be red', () => {
    for (const [a, b] of [['file', 'sql'], ['sql', 'file']] as const) {
      const s = skeleton(a, b)
      expect(isUntouched(s), `${a} -> ${b}`).toBe(true)
      expect(buildKit(s).check.ok).toBe(false)                                       // what the panel listed in red
    }
  })

  it('any edit, or a pasted sample aside, decides', () => {
    const s = skeleton('file', 'sql')
    s.sample.text = 'id,name\n1,a'
    expect(isUntouched(s)).toBe(true)                                                // the sample is not the template
    s.name = 'orders-to-pg'
    expect(isUntouched(s)).toBe(false)
    const t = skeleton('file', 'sql')
    t.mapping.fields[0].target = 'order_id'
    expect(isUntouched(t)).toBe(false)
  })

  it('the panel waits on an untouched draft and lists the checks once there is one', () => {
    expect(view).toMatch(/const untouched = computed\(\(\) => isUntouched\(s\)\)/)
    expect(view).toMatch(/<p v-if="untouched" class="mb-note" data-testid="mb-checks-waiting">/)
    expect(view).toMatch(/<p v-else-if="kit\.check\.ok" class="mb-ok">/)
    // the phone's status bar too: it asks for the first edit, in no red
    expect(view).toMatch(/const checks = untouched\.value \? t\('migrate\.build\.barWait'/)
    expect(view).toMatch(/:class="\{ ok: kit\.check\.ok && !pv\.fieldProblems\.length, wait: untouched \}"/)
  })
})
