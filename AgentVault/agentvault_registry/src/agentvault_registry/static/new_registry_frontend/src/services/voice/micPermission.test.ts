// V0677 77-M3: the microphone permission's three states, read from the browser; a browser that cannot say reads unknown.
import { describe, it, expect, vi } from 'vitest'
import { readMicState, askMic, blockedSteps } from './micPermission'

const perms = (state: string) => ({ query: vi.fn(async () => ({ state })) })

describe('the microphone permission', () => {
  it('reads not asked, allowed and blocked from the browser', async () => {
    expect(await readMicState({ permissions: perms('prompt') })).toBe('prompt')
    expect(await readMicState({ permissions: perms('granted') })).toBe('granted')
    expect(await readMicState({ permissions: perms('denied') })).toBe('denied')
  })

  it('reads unknown where the browser cannot say (Firefox refuses the query)', async () => {
    expect(await readMicState({ permissions: { query: vi.fn(async () => { throw new TypeError('microphone') }) } })).toBe('unknown')
    expect(await readMicState({})).toBe('unknown')
  })

  it('asks once and lets the microphone go at once', async () => {
    const stop = vi.fn()
    const getUserMedia = vi.fn(async () => ({ getTracks: () => [{ stop }] }) as any)
    expect(await askMic({ getUserMedia })).toBe('granted')
    expect(getUserMedia).toHaveBeenCalledWith({ audio: true, video: false })
    expect(stop).toHaveBeenCalled()
    const refused = vi.fn(async () => { throw Object.assign(new Error('no'), { name: 'NotAllowedError' }) })
    expect(await askMic({ getUserMedia: refused })).toBe('denied')
  })

  it('names the steps to allow a blocked microphone in this browser', () => {
    expect(blockedSteps('chromium', false).length).toBeGreaterThan(1)
    expect(blockedSteps('webkit', true).map(s => s[1]).join(' ')).toMatch(/Settings/)
    expect(blockedSteps('firefox', false).map(s => s[1]).join(' ')).toMatch(/address/)
  })
})
