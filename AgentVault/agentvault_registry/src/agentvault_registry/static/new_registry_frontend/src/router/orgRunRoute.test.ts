// V0677 77-WF4: an organization's run has its own page, signed in, at /organization/runs/<wid> (the RUNS tab links it by name).
import { describe, expect, it } from 'vitest'
import router from './index'

describe("an organization's run's page", () => {
  it('answers at its address by name, and asks for a sign-in', () => {
    const r = router.resolve({ name: 'org-run', params: { wid: 'wf_0123' } })
    expect(r.path).toBe('/organization/runs/wf_0123')
    expect(r.meta.requiresAuth).toBe(true)
    expect(router.resolve('/organization/runs/wf_9').name).toBe('org-run')
    expect(router.resolve('/organization').name).toBe('organization')     // the organization page keeps its address
  })
})
