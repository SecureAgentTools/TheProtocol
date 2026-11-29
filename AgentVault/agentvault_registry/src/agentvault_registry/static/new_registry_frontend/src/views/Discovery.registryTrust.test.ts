import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0675 (backlog order gwo_fcb41c3d6e9179c566e57c87): Discovery hands the unmeasured chip to the rule (services/registryTrustChip) and names THIS registry by its
 * card's display name, never a cloud operator's container label. The view is too large to mount (Discovery.quantum.test.ts says why), so this reads the SFC.
 */
const src = fs.readFileSync(path.resolve(__dirname, 'Discovery.vue'), 'utf8')
const script = src.slice(src.indexOf('<script'), src.lastIndexOf('</script>'))
const trustFn = script.slice(script.indexOf('function registryTrustOf('), script.indexOf('function peerChipCount('))

describe('Discovery\'s registry-trust chip', () => {
  it('hands the unmeasured state to the rule, with this registry\'s display name', () => {
    expect(trustFn).toMatch(/unmeasuredChip\(/)
    expect(trustFn).toMatch(/tr\.state === 'unmeasured'/)
    expect(script).toMatch(/import \{[^}]*unmeasuredChip[^}]*\} from '@\/services\/registryTrustChip'/)
  })
  it('no longer prints the service\'s own "Unmeasured, n settled interactions" sentence for that state', () => {
    const afterUnmeasured = trustFn.slice(trustFn.indexOf("tr.state === 'unmeasured'"), trustFn.indexOf("tr.state === 'unmeasured'") + 220)
    expect(afterUnmeasured).toMatch(/return unmeasuredChip\(/)
  })
  it('names this registry by its card\'s display name (an operator\'s container label is never shown)', () => {
    const fn = script.slice(script.indexOf('const localRegistryName = computed('), script.indexOf('const localRegistryName = computed(') + 400)
    expect(fn).toMatch(/registryDisplayName\(/)
    expect(script).toMatch(/import \{ registryDisplayName \} from '@\/services\/registryName'/)
  })
})
