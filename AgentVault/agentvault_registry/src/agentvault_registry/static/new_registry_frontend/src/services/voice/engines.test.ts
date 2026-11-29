// V0677 77-M1: three engines behind useVoice, private first, the default following the browser as 77-M0 measured it.
import { describe, it, expect } from 'vitest'
import { browserFamily, isPhone, modelFor, engineOffers, defaultEngine, measuredWaitSeconds } from './engines'
import { parseSpeechPack, OFF_PACK } from './speechPack'
import { PACK } from './speechPack.fixture'

const CHROME = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36'
const FIREFOX = 'Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0'
const SAFARI = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15'
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1'
const ANDROID = 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36'
const EDGE = CHROME + ' Edg/131.0'

const pack = parseSpeechPack(PACK)
const noFrame = parseSpeechPack({ ...PACK, mode: 'device', frame: { available: false, registry_name: null } })

describe('the browser and the device', () => {
  it('names the engine family and the phone', () => {
    expect([CHROME, EDGE, ANDROID].map(browserFamily)).toEqual(['chromium', 'chromium', 'chromium'])
    expect(browserFamily(FIREFOX)).toBe('firefox')
    expect([SAFARI, IPHONE].map(browserFamily)).toEqual(['webkit', 'webkit'])
    expect(isPhone(IPHONE, 5)).toBe(true)
    expect(isPhone(ANDROID, 5)).toBe(true)
    expect(isPhone(CHROME, 0)).toBe(false)
  })

  it('takes base only on an isolated desktop Chromium, tiny everywhere else', () => {
    expect(modelFor('chromium', false, true)).toBe('base')
    expect(modelFor('chromium', false, false)).toBe('tiny')
    expect(modelFor('firefox', false, true)).toBe('tiny')
    expect(modelFor('chromium', true, true)).toBe('tiny')
  })

  it('says the wait 77-M0 measured for a five-second take, in seconds', () => {
    expect(measuredWaitSeconds('chromium', 'tiny', false)).toBe(3)
    expect(measuredWaitSeconds('firefox', 'tiny', false)).toBe(24)
    expect(measuredWaitSeconds('webkit', 'tiny', false)).toBe(8)
  })
})

describe('the engines', () => {
  const ctx = (o: any) => ({ pack, family: 'chromium' as const, phone: false, isolated: false, browserEngine: true, ...o })

  it('defaults to the device on a desktop Chromium, never to the browser engine', () => {
    expect(defaultEngine(ctx({}))).toBe('device')
    expect(defaultEngine(ctx({ pack: OFF_PACK }))).toBe(null)
  })

  it('defaults to the frame on Firefox, WebKit and phones where the frame offers it', () => {
    for (const o of [{ family: 'firefox' }, { family: 'webkit' }, { phone: true }]) expect(defaultEngine(ctx(o))).toBe('frame')
  })

  it('has no default there without the frame: the device is offered with its measured wait, never started unannounced', () => {
    expect(defaultEngine(ctx({ family: 'firefox', pack: noFrame }))).toBe(null)
    const device = engineOffers(ctx({ family: 'firefox', pack: noFrame })).find(o => o.id === 'device')!
    expect(device).toMatchObject({ available: true, waitSeconds: 24, audioGoesTo: 'nowhere', model: 'tiny' })
  })

  it('says where the audio goes for each engine, and offers the browser engine only where the browser has one', () => {
    const offers = engineOffers(ctx({}))
    expect(Object.fromEntries(offers.map(o => [o.id, o.audioGoesTo]))).toEqual({ device: 'nowhere', frame: 'registry', browser: 'browser-vendor' })
    expect(offers.find(o => o.id === 'frame')!.registryName).toBe('EU')
    expect(engineOffers(ctx({ browserEngine: false })).find(o => o.id === 'browser')!.available).toBe(false)
  })

  it('offers neither the device nor the frame while the registry keeps voice input off', () => {
    const offers = engineOffers(ctx({ pack: OFF_PACK }))
    expect(offers.filter(o => o.available).map(o => o.id)).toEqual(['browser'])
    expect(engineOffers(ctx({ pack: noFrame })).find(o => o.id === 'frame')!.available).toBe(false)
  })
})
