/**
 * V0685 85-PM2 (design 84-PM section 5): the Pocket tour follows the new Home. Home has three moves (the Advanced tile moved to the Menu),
 * Request is inside Receive, Recent activity replaced the accounts list and the pad of quick actions; Needs you names the two new sources.
 * A step whose anchor no screen draws is a tour that stops on nothing, so every step's anchor must still be on a Pocket screen.
 * BASE (85-PM tip): the tour had the 'quickactions' and 'accounts' steps and told the person Advanced was on Home.
 */
import fs from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import { pocketTour } from './tours/pocket.tour'

const SRC = path.resolve(__dirname, '../../..')
function files(dir: string, out: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name)
    if (e.isDirectory()) files(p, out)
    else if (p.endsWith('.vue')) out.push(p)
  }
  return out
}
const anchors = new Set<string>()
for (const f of files(path.join(SRC, 'views')).concat(files(path.join(SRC, 'components')))) {
  for (const m of fs.readFileSync(f, 'utf8').matchAll(/data-tour="([^"]+)"/g)) {
    anchors.add(m[1])
    // a bound anchor (:data-tour="tab.id === 'needs' ? 'pk-attn' : undefined") names its values as string literals
    for (const lit of m[1].matchAll(/'([^']+)'/g)) anchors.add(lit[1])
  }
}
const step = (id: string) => pocketTour.steps.find((s) => s.id === id)

describe('the Pocket tour on the new Home', () => {
  it('has no step for the pad of quick actions or the accounts list, and one for Recent activity on Home\'s section', () => {
    const ids = pocketTour.steps.map((s) => s.id)
    expect(ids).not.toContain('quickactions')
    expect(ids).not.toContain('accounts')
    expect(step('recent')?.anchor).toBe('pk-home-recent')
    const home = fs.readFileSync(path.join(SRC, 'views/pocket/PocketHome.vue'), 'utf8')
    expect(home).not.toContain('pk-home-qa')
    expect(home).toMatch(/data-tour="pk-home-recent"[^>]*data-testid="ph-recent"/)
  })

  it('names the three moves and Request inside Receive, and does not say Advanced is on Home', () => {
    const body = step('actions')!.body
    expect(body).toContain('**Send**')
    expect(body).toContain('**Receive**')
    expect(body).toContain('**Lock**')
    expect(body.toLowerCase()).toContain('ask the registry for units')
    expect(body).not.toContain('**Advanced**')
  })

  it('Needs you names the code change ballots and the workflow steps, and says they open the full console', () => {
    const body = step('needsyou')!.body
    expect(body).toContain('code change ballots')
    expect(body).toContain('workflow steps')
    expect(body).toContain('full console')
  })

  it('every step\'s anchor is drawn by some screen', () => {
    const missing = pocketTour.steps.filter((s) => s.anchor && !anchors.has(s.anchor)).map((s) => `${s.id}:${s.anchor}`)
    expect(missing).toEqual([])
    expect(anchors.size).toBeGreaterThan(20)
  })
})
