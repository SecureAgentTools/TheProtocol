import { describe, it, expect } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

/**
 * 84-PS, B10 (part; the Pocket discovery, 83-PD): on a phone an organization's Invitations card touched the Members card under it, and Send's amount
 * box touched the memo box under it (nothing between them in either). The Home accounts heading and More's rows change with the menu redesign and are
 * not in this order. jsdom lays nothing out: this reads the sources, and what the browser draws is the 390 px before/after shots in the hand-in.
 */
const read = (f: string) => readFileSync(resolve(__dirname, f), 'utf8')
const ruleOf = (src: string, selector: string): string => {
  const i = src.indexOf(`${selector} {`)
  expect(i, `a rule for ${selector}`).toBeGreaterThan(-1)
  return src.slice(i, src.indexOf('}', i) + 1)
}
const px = (rule: string, prop: string): number[] => {
  const m = rule.match(new RegExp(`${prop}:\\s*([^;}]+)`))
  expect(m, `${prop} in ${rule}`).toBeTruthy()
  return m![1].trim().split(/\s+/).map((v) => parseFloat(v))
}

describe("an organization's cards do not touch", () => {
  const orgs = read('PocketOrgs.vue')

  it('the Invitations card leaves the same room below it as every other card (a Members card follows it)', () => {
    const sec = ruleOf(orgs, '.po-sec')
    const opi = ruleOf(orgs, '.po-wrap :deep(.opi)')
    const below = (r: string) => px(r, 'margin')[2] ?? px(r, 'margin')[0]
    expect(px(opi, 'margin')).toEqual([0, 0, 18])
    expect(below(opi)).toBeGreaterThan(0)
    expect(below(opi)).toBe(below(sec))
  })

  it('takes the padding of the cards around it, so the headings line up', () => {
    expect(px(ruleOf(orgs, '.po-wrap :deep(.opi)'), 'padding')).toEqual(px(ruleOf(orgs, '.po-sec'), 'padding'))
  })

  it('does not change the shared card for the desktop members tab', () => {
    const shared = read('../../components/organizations/OrgPendingInvitations.vue')
    expect(px(ruleOf(shared, '.opi'), 'margin')).toEqual([18, 0, 0])
  })
})

describe("Send's amount and memo boxes do not touch", () => {
  const send = read('PocketSend.vue')

  it('the memo box is its own class with room above it', () => {
    expect(send).toMatch(/<input v-model\.trim="memo" class="ps-in ps-memo"/)
    expect(px(ruleOf(send, '.ps-memo'), 'margin-top')[0]).toBeGreaterThanOrEqual(0.5)
  })
})
