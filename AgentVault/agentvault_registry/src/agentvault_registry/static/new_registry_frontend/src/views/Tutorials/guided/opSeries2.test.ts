import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { TOURS, getTour } from './tourRegistry'

/**
 * V0680 80-TP: the operator series, part 2 (the admin areas that had no tour). What it promises:
 * - every admin page the census found untoured (except the regulator's two, the regulator tracks') is visited by one of its tours;
 * - each stop's anchor is in the view its route mounts (read from the router), so a step dangles only on a broken page;
 * - the tours are the operator's (admin-locked), and they press nothing and call nothing.
 */
const read = (rel: string) => readFileSync(path.resolve(__dirname, rel), 'utf-8')
const IDS = ['op-policy', 'op-delivery', 'op-testing', 'op-members', 'op-markets']
const tours = IDS.map((id) => getTour(id)!)
const router = read('../../../router/index.ts')
const viewOf = (route: string) => {
  const m = router.match(new RegExp(`path:\\s*'/?${route.replace(/^\//, '').replace(/[-/]/g, (c) => '\\' + c)}'[^}]*?import\\('@/views/([A-Za-z]+)(?:\\.vue)?'\\)`, 's'))
  return m ? m[1] : null
}

describe('the operator series, part 2', () => {
  it('registers the five tours once each, admin-locked, after part 1', () => {
    for (const id of IDS) expect(TOURS.filter((t) => t.id === id).length, id).toBe(1)
    expect(tours.every((t) => t.requireAdmin)).toBe(true)
    const order = TOURS.map((t) => t.id)
    expect(order.indexOf('op-policy')).toBeGreaterThan(order.indexOf('op-assistant'))
    expect(IDS.map((id) => order.indexOf(id))).toEqual([...IDS.map((id) => order.indexOf(id))].sort((a, b) => a - b))
  })

  it('visits every admin page the census found untoured', () => {
    const visited = new Set(tours.flatMap((t) => t.steps.map((s) => s.route).filter(Boolean)))
    const untoured = ['/admin/agora', '/admin/attestation-analytics', '/admin/attestations', '/admin/bridge', '/admin/broadcasts',
      '/admin/canaries', '/admin/chat-delivery', '/admin/chatdesk', '/admin/cicd', '/admin/console-suite', '/admin/contributions',
      '/admin/email', '/admin/emission-policy', '/admin/evals', '/admin/fiat-ops', '/admin/flare-art', '/admin/marketplace',
      '/admin/mcp-tester', '/admin/opa', '/admin/registry-card', '/admin/release-channel', '/admin/webhooks-cluster']
    expect(untoured.filter((r) => !visited.has(r))).toEqual([])
  })

  it('anchors each stop in the view its route mounts', () => {
    for (const t of tours) {
      for (const s of t.steps.filter((x) => x.route)) {
        const view = viewOf(s.route!)
        expect(view, `${t.id}.${s.id}: no view for ${s.route}`).toBeTruthy()
        expect(read(`../../${view}.vue`), `${t.id}.${s.id}: ${s.anchor} in ${view}.vue`).toContain(`data-tour="${s.anchor}"`)
      }
    }
  })

  it('presses nothing and calls nothing', () => {
    expect(tours.flatMap((t) => t.steps.filter((s) => s.cta || s.live).map((s) => `${t.id}.${s.id}`))).toEqual([])
  })

  it('says what the pages say about who decides', () => {
    const words = (id: string) => getTour(id)!.steps.map((s) => s.body).join(' ')
    expect(words('op-policy')).toContain('never updates itself')
    expect(words('op-delivery')).toContain('They move real units')
    expect(words('op-testing')).toContain('only against a sandbox frame')
    for (const t of tours) expect(t.steps.map((s) => `${s.title} ${s.body}`).join(' '), t.id).not.toMatch(/—|\{unit\}|\bAVT\b/)
  })
})
