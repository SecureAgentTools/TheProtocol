import { describe, expect, it } from 'vitest'

// V0675 75-RO: the Regulator page (the regulator frame's own) and the Certificates page (the held list) ask for the narrow 'regulator' permission,
// which platform admin also passes (usePermissions.hasAdminFlag). RED before: both asked for 'platform', so an official needed platform admin.
import router from './index'

describe('the regulator pages ask for the regulator permission', () => {
  it.each(['/admin/regulator', '/admin/certificates'])('%s', (path) => {
    const meta = router.resolve(path).meta
    expect(meta.requiresAdminFlag).toBe('regulator')
    expect(meta.requiresRole).toBe('admin')
  })
})
