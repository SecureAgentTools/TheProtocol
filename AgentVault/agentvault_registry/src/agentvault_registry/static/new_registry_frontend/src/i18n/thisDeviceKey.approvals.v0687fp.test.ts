import { describe, expect, it } from 'vitest'
import en from './locales/en.json'
import de from './locales/de.json'
import es from './locales/es.json'
import fr from './locales/fr.json'
import pt from './locales/pt.json'
import ru from './locales/ru.json'
import ja from './locales/ja.json'
import ko from './locales/ko.json'
import zh from './locales/zh.json'

/**
 * V0687 87-FP: the sentence a confirmation says when no key of the account answered (thisDeviceKey.not_found) names Approvals as the
 * place to enrol this device, in each language by the word the language gives Approvals in Pocket's menu (pocket.more.approvals). The
 * sign-in approval and the vote have no enrol button of their own, so "here" sent a person looking for one that is not there.
 * BASE (the part A commit 9991cf794): "enrol this device here" (and its translations).
 */
const LOCALES: Record<string, any> = { en, de, es, fr, pt, ru, ja, ko, zh }

describe('thisDeviceKey.not_found names Approvals, in all nine languages', () => {
  for (const [name, bundle] of Object.entries(LOCALES)) {
    it(name, () => {
      const approvals: string = bundle.pocket.more.approvals
      const said: string = bundle.thisDeviceKey.not_found
      expect(approvals.length).toBeGreaterThan(1)
      expect(said, `${name}: names Approvals by its own word, "${approvals}"`).toContain(approvals)
    })
  }
  it('English: in Approvals, not here', () => {
    expect(en.thisDeviceKey.not_found).toContain('enrol this device in Approvals, or confirm on one of your enrolled devices.')
    expect(en.thisDeviceKey.not_found).not.toContain('enrol this device here')
  })
})
