/**
 * V0676 76-SF (the V0675 touched-area run on sbx-alpha, a frame where staking rewards are on): two compliance texts tripped the console suite's critical-wording
 * rule on a frame that shows their rows: the Risk Assessment Framework's row R-AI-04 ("... at extreme locked shares") and the AI System Lifecycle's rate row
 * ("Percentage (float); ..."). "shares" and "float" are AGORA's old securities words: no compliance document may carry either as a noun. Beta, EU and ASIA
 * (rewards off) leave those rows out, so only a frame with the switch on ever showed them.
 */
import { describe, expect, it } from 'vitest'

const RAW = import.meta.glob('./compliance/*.md', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

describe('the compliance documents', () => {
  it('are all read (the test is not reading an empty set)', () => {
    expect(Object.keys(RAW)).toHaveLength(8)
  })
  it('carry neither "shares" nor "float" as a word, the rows gated on a switch included', () => {
    const hits: string[] = []
    for (const [file, text] of Object.entries(RAW)) {
      text.split('\n').forEach((line, i) => {
        for (const m of line.matchAll(/\b(shares|floats?)\b/gi)) {
          const at = m.index ?? 0
          // the suite's own kept sense (e2e/suite/support/wording.ts): "float" as a number type, a value from 0 to 1 ("Float 0.0-1.0", "Float (internal ratio metric)")
          if (/^float\s+\d|^float\s*\((?:internal|number|ratio)/i.test(line.slice(at))) continue
          hits.push(`${file.replace('./compliance/', '')}:${i + 1} "${line.slice(Math.max(0, at - 30), at + 30).trim()}"`)
        }
      })
    }
    expect(hits).toEqual([])
  })
})
