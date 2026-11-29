// V0670 70-V5 (session-lead: "yes to the rooms' member counts ... through the same rule"): one member reads "1 member", never "1 members".
import { describe, it, expect } from 'vitest'
import { memberCountText } from './memberCount'

const t = (_k: string, fb: string) => fb
const tp = (_k: string, fb: string, p: Record<string, unknown>) => fb.replace('{n}', String(p.n))

describe('memberCountText', () => {
  it('uses the singular for one, and the plural for none and for many', () => {
    expect(memberCountText(1, t, tp, 'ourstate.rooms.memberCount')).toBe('1 member')
    expect(memberCountText(0, t, tp, 'ourstate.rooms.memberCount')).toBe('0 members')
    expect(memberCountText(7, t, tp, 'ourstate.rooms.memberCount')).toBe('7 members')
  })
  it('asks the singular for its own key, the plural key plus One', () => {
    const asked: string[] = []
    memberCountText(1, (k, fb) => { asked.push(k); return fb }, tp, 'ourstate.side.memberCount')
    expect(asked).toEqual(['ourstate.side.memberCountOne'])
  })
})
