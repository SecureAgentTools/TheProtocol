import { describe, it, expect } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'

/**
 * V0681 80-F2 (gwo_04aab06be9d3a1446055510f), read from the view's source like the other Discovery tests (the view is not mounted in a unit test).
 *
 * discovery 3: the four figures read "-" on Sandbox Gallery at the tour's steps 3 and 4. Measured there 2026-11-30: the figures' read
 * (GET /federation/network-stats) took 2.1 to 2.4 s, and the page started it only after the encircled agents' read had answered (3.7 s). The read
 * now starts at mount beside the showcase reads, and the figures paint from their own answer, never waiting for the registry strip's two reads.
 *
 * discovery 7: when the chips step fell to its second anchor, 'dsc-filters' was the <aside>, which stretches to the whole results column (3,323 px
 * tall, measured as a guest on Gallery) so its panel can stay sticky; the spotlight lit that column. The anchor is now the sticky panel itself.
 * RED before: the read started after the showcase reads, painted after all three reads, and the anchor was the aside.
 */
const SRC = fs.readFileSync(path.resolve(__dirname, 'Discovery.vue'), 'utf8')
const between = (from: string, to: string) => { const a = SRC.indexOf(from); const b = SRC.indexOf(to, a + from.length); return a < 0 || b < 0 ? '' : SRC.slice(a, b) }

describe('Discovery\'s four figures', () => {
  const mounted = between('onMounted(async () => {', '\n})\n')

  it('start their read at mount, before the showcase reads are awaited', () => {
    expect(mounted).not.toBe('')
    const start = mounted.indexOf('loadNetworkData()')
    const showcases = mounted.indexOf('await Promise.all([loadEncircledAgents(), loadForeignAgents()])')
    expect(start).toBeGreaterThan(-1)
    expect(showcases).toBeGreaterThan(-1)
    expect(start).toBeLessThan(showcases)
  })

  it('paint from their own answer, not after the registry strip\'s reads', () => {
    const body = between('async function loadNetworkData() {', '\n}\n')
    expect(body).toMatch(/fetchNetworkStats\(\)\s*\.then\(\s*\(?s\)?\s*=>\s*\{?\s*networkStats\.value = s/)
  })
})

describe('the filters anchor the chips step can fall back to', () => {
  it('is the sticky panel, not the aside that stretches to the whole results column', () => {
    const tag = SRC.match(/<[a-z]+[^>]*data-tour="dsc-filters"[^>]*>/)?.[0] || ''
    expect(tag).toContain('disc-side-panel')
    expect(tag.startsWith('<aside')).toBe(false)
  })
})
