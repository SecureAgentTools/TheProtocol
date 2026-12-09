import { describe, expect, it } from 'vitest'
import fs from 'node:fs'
import path from 'node:path'
import { tourMarkdown } from './tourText'

/**
 * V0681 80-F5 jurisdiction 2, 3, 5, 10 (gwo_3abe8d3868ab42cb8dac77a9): the tour coach printed single-asterisk emphasis literally ("*you*
 * permits", "what it *would* have parked"); it rendered **bold** only. The coach's text renderer is one module now and renders *emphasis* too,
 * wherever the coach renders text, and never inside a code span. RED before: the module did not exist and the coach printed the asterisks.
 */
describe('the coach\'s text', () => {
  it('renders single-asterisk emphasis', () => {
    expect(tourMarkdown('what *you* permits')).toBe('<p>what <em>you</em> permits</p>')
    expect(tourMarkdown('what it *would* have parked')).toContain('<em>would</em>')
  })
  it('keeps bold, and both on one line', () => {
    expect(tourMarkdown('**bold** and *soft*')).toBe('<p><strong>bold</strong> and <em>soft</em></p>')
  })
  it('keeps bold around a code span, as before', () => {
    expect(tourMarkdown('gated on the **`contract.template.publish`** permission')).toBe(
      '<p>gated on the <strong><code>contract.template.publish</code></strong> permission</p>')
  })
  it('leaves a code span and a lone asterisk as they are', () => {
    expect(tourMarkdown('run `a*b*c` now')).toBe('<p>run <code>a*b*c</code> now</p>')
    expect(tourMarkdown('5 * 3 = 15')).toBe('<p>5 * 3 = 15</p>')
  })
  it('still escapes, links and makes paragraphs', () => {
    expect(tourMarkdown('<b>x</b>\n\n[docs](https://docs.theprotocol.cloud)')).toBe(
      '<p>&lt;b&gt;x&lt;/b&gt;</p><p><a href="https://docs.theprotocol.cloud" target="_blank" rel="noopener">docs</a></p>')
  })
  it('is what the coach renders', () => {
    const src = fs.readFileSync(path.resolve(__dirname, '../views/Tutorials/guided/GuidedTour.vue'), 'utf8')
    expect(src).toMatch(/import \{[^}]*tourMarkdown[^}]*\} from '@\/services\/tourText'/)
    expect(src).not.toContain("replace(/\\*\\*([^*]+)\\*\\*/g")
  })
})

// Every step of every tour, rendered: no asterisk is left in the words a person reads (code spans aside).
describe('every tour step, rendered', () => {
  it('prints no literal emphasis asterisk', async () => {
    const dir = path.resolve(__dirname, '../views/Tutorials/guided/tours')
    const left: string[] = []
    for (const f of fs.readdirSync(dir).filter((x) => x.endsWith('.tour.ts'))) {
      const mod: any = await import(/* @vite-ignore */ path.join(dir, f))
      for (const tour of Object.values(mod).filter((v: any) => v && Array.isArray(v.steps)) as any[]) {
        for (const s of tour.steps) {
          const html = tourMarkdown(String(s.body || '')).replace(/<code>[\s\S]*?<\/code>/g, '')
          if (/\*[^\s*][^*]*\*/.test(html)) left.push(`${tour.id || f}:${s.id}`)
        }
      }
    }
    expect(left).toEqual([])
  })
})
