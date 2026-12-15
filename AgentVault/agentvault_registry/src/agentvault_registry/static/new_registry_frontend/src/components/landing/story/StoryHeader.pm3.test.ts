/**
 * V0685 85-PM3 (the console proof of cut 6, the accessibility sweep on the phone Downloads page): the story header's brand link (RouterLink
 * class sh-brand) keeps only the mark at 560 px and under, because the phone rules hid its word with display: none, and a word that is not
 * displayed is not part of a link's name: "link-name" (a link with no discernible text). The word now stays in the tree and is clipped to
 * nothing, the usual pattern for text that is there for a screen reader and not for the eye. The rules are read as text (nothing is laid out).
 * RED on 5072f1975: the word was display: none at 560 px.
 */
import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { decl, styleRules } from '@/test/sfcStyle'

const sfc = fs.readFileSync(path.resolve(__dirname, 'StoryHeader.vue'), 'utf8')
const rules = styleRules(sfc)
const PHONE = '(max-width: 560px)'

describe('the story header\'s brand link on a phone (85-PM3)', () => {
  it('keeps its word in the accessibility tree: not display: none, not visibility: hidden', () => {
    expect(decl(rules, '.sh-name', 'display', PHONE)).not.toBe('none')
    expect(decl(rules, '.sh-name', 'visibility', PHONE)).not.toBe('hidden')
  })

  it('and takes no room of its own there: clipped to a point, out of the flow', () => {
    expect(decl(rules, '.sh-name', 'position', PHONE)).toBe('absolute')
    expect(decl(rules, '.sh-name', 'width', PHONE)).toBe('1px')
    expect(decl(rules, '.sh-name', 'overflow', PHONE)).toBe('hidden')
  })

  it('the link still holds the word in its markup (what a screen reader reads as its name)', () => {
    expect(sfc).toMatch(/<RouterLink[^>]*class="sh-brand"[\s\S]*?<span class="sh-name">THE PROTOCOL<\/span>[\s\S]*?<\/RouterLink>/)
  })

  it('wide screens still show the word as before (control)', () => {
    expect(decl(rules, '.sh-name', 'display')).toBeUndefined()
    expect(decl(rules, '.sh-name', 'letter-spacing')).toBe('0.2em')
  })
})
