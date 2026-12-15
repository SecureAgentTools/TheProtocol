import fs from 'node:fs'
import path from 'node:path'
import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import en from '@/i18n/locales/en.json'
import de from '@/i18n/locales/de.json'

// V0685 85-LB4: the story footer says where the frame is hosted, beside the copyright, in the reader's language, and the
// line is still there when a bundle lacks the string (the English default). RED on 107b0913f: the footer had the
// copyright alone.

const state = vi.hoisted(() => ({ bundle: null as Record<string, unknown> | null }))

function pick(o: unknown, key: string): string | undefined {
  let cur: any = o
  for (const p of key.split('.')) cur = cur?.[p]
  return typeof cur === 'string' ? cur : undefined
}

vi.mock('@/composables/useI18n', () => ({ useI18n: () => ({
  t: (k: string, f?: string) => pick(state.bundle, k) ?? f ?? k,
  tp: (k: string, f: string) => pick(state.bundle, k) ?? f,
  locale: 'en',
  availableLocales: { en: 'English', de: 'Deutsch' },
}) }))

import StoryFooter from './StoryFooter.vue'

async function mountFooter() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: '/:p(.*)*', component: { render: () => null } }] })
  await router.push('/')
  const w = mount(StoryFooter as any, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return w
}

beforeEach(() => { state.bundle = en as unknown as Record<string, unknown> })

describe('85-LB4: the story footer states where the frame is hosted', () => {
  it('shows the copyright and "Hosted in Germany (Hetzner)" in the bottom row', async () => {
    const w = await mountFooter()
    const row = w.find('.sfoot-bottom')
    expect(row.exists()).toBe(true)
    expect(w.find('[data-testid=story-footer-hosting]').text()).toBe('Hosted in Germany (Hetzner)')
    expect(w.find('[data-testid=story-footer-copyright]').text()).toBe((en as any).landingPage.footer.copyright)
    expect(row.text()).toContain('Hetzner')
    w.unmount()
  })

  it('reads the German line from the German bundle', async () => {
    state.bundle = de as unknown as Record<string, unknown>
    const w = await mountFooter()
    expect(w.find('[data-testid=story-footer-hosting]').text()).toBe((de as any).landingStory.footer.hosting)
    expect(w.find('[data-testid=story-footer-hosting]').text()).not.toBe('Hosted in Germany (Hetzner)')
    w.unmount()
  })

  it('keeps the English line when the bundle has no such string', async () => {
    state.bundle = {}
    const w = await mountFooter()
    expect(w.find('[data-testid=story-footer-hosting]').text()).toBe('Hosted in Germany (Hetzner)')
    w.unmount()
  })

  it('the two lines wrap rather than overflow on a narrow screen (the row is a wrapping flex box)', () => {
    const src = fs.readFileSync(path.join(__dirname, 'StoryFooter.vue'), 'utf8')
    expect(src).toMatch(/\.sfoot-bottom\s*\{[^}]*display:\s*flex[^}]*flex-wrap:\s*wrap/)
  })
})
