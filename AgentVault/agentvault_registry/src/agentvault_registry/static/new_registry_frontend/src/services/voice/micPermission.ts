/**
 * V0677 77-M3: the microphone permission, as the browser states it. A page cannot ask again once a person blocked the
 * microphone, so the row is honest about three states: not asked yet (a button that asks), allowed, and blocked (the
 * steps to change it in this browser). A browser that cannot say (Firefox refuses to answer for the microphone) reads
 * unknown, where asking is the only way to learn, and harmless.
 */
import type { BrowserFamily } from './engines'

export type MicState = 'prompt' | 'granted' | 'denied' | 'unknown'

export interface PermissionDeps {
  permissions?: { query: (d: { name: any }) => Promise<{ state: string }> }
  getUserMedia?: (c: MediaStreamConstraints) => Promise<MediaStream>
}

export async function readMicState(deps: PermissionDeps): Promise<MicState> {
  try {
    if (!deps.permissions) return 'unknown'
    const r = await deps.permissions.query({ name: 'microphone' })
    return r.state === 'prompt' || r.state === 'granted' || r.state === 'denied' ? r.state : 'unknown'
  } catch {
    return 'unknown'
  }
}

/** Ask once (the browser's own prompt), let the microphone go at once, and report what the person decided. */
export async function askMic(deps: PermissionDeps): Promise<MicState> {
  if (!deps.getUserMedia) return 'unknown'
  try {
    const s = await deps.getUserMedia({ audio: true, video: false })
    s.getTracks().forEach(t => t.stop())
    return 'granted'
  } catch (e: any) {
    return e?.name === 'NotAllowedError' || e?.name === 'SecurityError' ? 'denied' : 'unknown'
  }
}

/** The steps to allow a blocked microphone in this browser, as [i18n key, English]. */
export function blockedSteps(family: BrowserFamily, phone: boolean): Array<[string, string]> {
  if (family === 'webkit' && phone) return [
    ['voice.settings.steps.iosSettings', 'Open the Settings app, then Safari (or the browser you use), then Microphone.'],
    ['voice.settings.steps.iosAllow', 'Choose Ask or Allow for this site, then come back to this page.'],
  ]
  if (family === 'webkit') return [
    ['voice.settings.steps.safariMenu', 'In Safari, open Settings for This Website (in the Safari menu).'],
    ['voice.settings.steps.safariAllow', 'Set Microphone to Ask or Allow, then come back to this page.'],
  ]
  if (family === 'firefox') return [
    ['voice.settings.steps.firefoxIcon', 'Click the permissions icon left of the address.'],
    ['voice.settings.steps.firefoxClear', 'Clear the blocked microphone, then come back to this page and allow it when asked.'],
  ]
  return [
    ['voice.settings.steps.chromeIcon', 'Click the site settings icon left of the address.'],
    ['voice.settings.steps.chromeAllow', 'Set Microphone to Allow, then come back to this page.'],
  ]
}
