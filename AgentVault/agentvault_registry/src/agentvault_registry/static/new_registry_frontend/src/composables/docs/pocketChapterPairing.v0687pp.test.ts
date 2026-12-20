import { describe, expect, it } from 'vitest'

/**
 * V0687 87-PP: chapter 25 (Pocket) says what the page Devices & alerts says about pairing: what pairing is for (the POCKET FRAME app,
 * not in the app stores), that messages and confirmations do not need it, the list of paired phones (the account's own API keys that
 * carry the scope pocket:device, never a key of another kind), taking one away (asked first), and the question about a name that is
 * already paired. BASE (the V0686 cut): the chapter named no list, the page showed the code once and nothing after.
 */
const ORACLE = import.meta.glob('@/assets/docs/oracle/25_pocket.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>
const chapter = Object.values(ORACLE)[0] ?? ''
const flat = chapter.replace(/\s+/g, ' ')

describe('chapter 25 on pairing', () => {
  it('is found, so a reader that reads nothing cannot pass', () => {
    expect(Object.keys(ORACLE)).toHaveLength(1)
    expect(flat.length).toBeGreaterThan(2000)
  })
  it('says what pairing is for and that messages and confirmations do not need it', () => {
    expect(flat).toContain('Pairing is for that app only')
    expect(flat).toContain('not yet published in the app stores')
    expect(flat).toContain('messages and confirmations on a phone do not need it')
    expect(flat).toContain('Notifications on this device')
    expect(flat).toContain('biometric lock')
  })
  it('names the list, what it holds and what it leaves out', () => {
    expect(flat).toContain('**Paired phones**')
    expect(flat).toContain('`pocket:device`')
    expect(flat).toContain('not used yet')
    expect(flat).toMatch(/a key of any other kind/)
  })
  it('says a pairing is taken away there, asked first, and what ends with it', () => {
    expect(flat).toContain('The page asks first and says what ends with it')
    expect(flat).toContain('must be paired again')
  })
  it('says what the same-name question offers, in the page\'s own words', () => {
    expect(flat).toContain('**Pair again and remove the older one**')
    expect(flat).toContain('**Pair again and keep both**')
    expect(flat).toContain('**Cancel**')
    expect(flat).toContain('only after that')
  })
  it('the page\'s own button texts are the ones the chapter names', async () => {
    const page = (await import('@/views/PocketFrame.vue?raw')).default as string
    for (const t of ['Pair again and remove the older one', 'Pair again and keep both', 'Cancel']) expect(page).toContain(t)
  })
})
