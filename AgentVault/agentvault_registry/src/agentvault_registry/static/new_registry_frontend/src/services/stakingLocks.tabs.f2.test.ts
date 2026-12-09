import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { stakingTabIds } from './stakingLocks'

/**
 * V0681 80-F2 staking 7 (gwo_04aab06be9d3a1446055510f): on Sandbox Gallery a member without the admin flag saw an "Admin Controls" tab with a
 * lock, a door they cannot open. The Locks page's tabs are now one rule: the admin tab only for someone who can open it, the payout tabs only
 * where the registry pays out on locked units. RED before: the rule did not exist and the page listed the admin tab for everyone.
 */
describe('the Locks page\'s tabs', () => {
  it('leave out the admin tab for someone who cannot open it', () => {
    expect(stakingTabIds({ ratesOn: true, isAdmin: false })).toEqual(['positions', 'auto-compound', 'reward-history', 'analytics'])
  })
  it('show it to an administrator', () => {
    expect(stakingTabIds({ ratesOn: true, isAdmin: true })).toContain('admin')
  })
  it('leave out the payout tabs where payouts on locked units are off', () => {
    expect(stakingTabIds({ ratesOn: false, isAdmin: false })).toEqual(['positions', 'analytics'])
    expect(stakingTabIds({ ratesOn: false, isAdmin: true })).toEqual(['positions', 'analytics', 'admin'])
  })
  it('are the tabs the page draws', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/StakingView.vue'), 'utf8')
    expect(src).toMatch(/stakingTabIds\(\{\s*ratesOn: ratesOn\.value,\s*isAdmin: isAdmin\.value\s*\}\)/)
  })
})

/**
 * staking 5: the fourth figure was labelled "Portfolio Value" over a count of locked units, a money word over a count. It is now "Locked in
 * total" in English and a count word in every language the console ships. RED before: the key did not exist.
 */
const LOCALES = ['en', 'de', 'es', 'fr', 'ja', 'ko', 'pt', 'ru', 'zh']
const bundle = (l: string) => JSON.parse(fs.readFileSync(path.resolve(__dirname, `../i18n/locales/${l}.json`), 'utf8'))
describe('the Locks page\'s fourth figure', () => {
  it('reads "Locked in total" in English, and the page asks for that key', () => {
    expect(bundle('en').stakingView.stats.lockedTotal).toBe('Locked in total')
    const src = fs.readFileSync(path.resolve(__dirname, '../views/StakingView.vue'), 'utf8')
    expect(src).toContain("t('stakingView.stats.lockedTotal')")
    expect(src).not.toContain('stakingView.stats.portfolioValue')
  })
  it('has its word in every bundle, and none says value', () => {
    for (const l of LOCALES) {
      const v = bundle(l).stakingView?.stats?.lockedTotal
      expect(typeof v === 'string' && v.length > 0, l).toBe(true)
      expect(/value|wert|valeur|valor|valore|стоимост|価値|가치|价值/i.test(v), `${l}: ${v}`).toBe(false)
    }
  })
})
